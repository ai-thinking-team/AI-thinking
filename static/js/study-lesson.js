// The Narrated lesson: one slide per section, spoken sentence by sentence with speechSynthesis.
// The narration is cut into cues. Each cue is one utterance and one caption, and points appear
// on the slide with the cue that talks about them. Without a voice the same cues run on a timer.
(() => {
  const { t, h, icon, calm } = window.Study;
  const synth = window.speechSynthesis;
  const CJK = /[\u3040-\u30ff\u3400-\u9fff]/g;
  const LONGEST_CUE = 160; // Chrome stops some voices after about 15 seconds of one utterance.
  const byId = (id) => document.getElementById(id);

  const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
  // Seconds a cue takes at normal speed: about 14 letters or 6.5 Japanese characters a second.
  const estimate = (text) => {
    const wide = (text.match(CJK) || []).length;
    return Math.max(1.4, wide / 6.5 + (text.length - wide) / 14) + 0.35;
  };

  const splitSentences = (text, language) => {
    const sentences = window.Intl?.Segmenter
      ? [...new Intl.Segmenter(language, { granularity: 'sentence' }).segment(text)].map((part) => part.segment)
      : text.match(/[^.!?。！？]+(?:[.!?。！？]+(?=\s|$|[^\d])|$)/g) || [text];
    return sentences.flatMap((sentence) => {
      const parts = [];
      let part = '';
      (sentence.match(/[^,;:、；：]+[,;:、；：]*/g) || [sentence]).forEach((piece) => {
        if (part && part.length + piece.length > LONGEST_CUE) { parts.push(part); part = ''; }
        part += piece;
      });
      return [...parts, part];
    }).map((part) => part.trim()).filter((part) => /[\p{L}\p{N}]/u.test(part));
  };

  const plain = (text) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
  const vocabulary = (text) => {
    const words = text.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
    // Japanese has no spaces, so compare pairs of characters instead of words.
    return new Set(words.flatMap((word) => (word.match(CJK) ? [...word].slice(1).map((letter, i) => word[i] + letter) : [word])));
  };

  // For each item to reveal, the cue it belongs to: the best word overlap that keeps the order.
  const align = (items, cues) => {
    if (!items.length || !cues.length) return items.map(() => 0);
    const cueWords = cues.map(vocabulary);
    const score = items.map((item, i) => {
      const words = [...vocabulary(item)];
      return cueWords.map((spoken, j) => words.filter((word) => spoken.has(word)).length / (words.length || 1)
        + 0.25 * (1 - Math.abs(i / items.length - j / cues.length)));
    });
    const best = score.map((row) => row.slice());
    const from = score.map((row) => row.map(() => 0));
    const strict = cues.length >= items.length ? 1 : 0; // One new item per cue when there are enough cues.
    for (let i = 1; i < items.length; i += 1) {
      for (let j = 0, top = -1; j < cues.length; j += 1) {
        const previous = j - strict;
        if (previous >= 0 && (top < 0 || best[i - 1][previous] > best[i - 1][top])) top = previous;
        best[i][j] = top < 0 ? -Infinity : score[i][j] + best[i - 1][top];
        from[i][j] = top;
      }
    }
    const result = [];
    let at = best[items.length - 1].reduce((top, value, j, row) => (value > row[top] ? j : top), 0);
    for (let i = items.length - 1; i >= 0; i -= 1) { result[i] = Math.max(0, at); at = from[i][Math.max(0, at)]; }
    return result;
  };

  window.Study.createLesson = ({ speechTag, total }) => {
    const player = byId('player');
    const slidesBox = byId('player-slides');
    const caption = byId('player-caption');
    const status = byId('player-status');
    const seek = byId('player-seek');
    const time = byId('player-time');
    const startButton = byId('player-start');
    const playButton = byId('player-play');
    const voiceButton = byId('player-voice');
    const captionsButton = byId('player-captions');
    const fullscreenButton = byId('player-fullscreen');
    const speedSelect = byId('player-speed');

    let slides = []; // {number, title, tag, element, items: [elements]}
    let cues = [];   // {text, slide, start, duration, reveal: how many items are visible}
    let length = 0;
    let index = 0;
    let elapsed = 0;
    let playing = false;
    let waiting = false; // Reached the end of what has been written so far.
    let allReady = false;
    let voices = []; // Every voice of the device, once known.
    let voiceBroken = false;
    let captionsOn = true;
    let timer = null;
    let lastTick = 0;
    let utterance = null;
    let spoken = { started: false, asked: 0 };

    const speed = () => Number(speedSelect.value);
    const voiceWanted = () => voiceButton.getAttribute('aria-pressed') === 'true';
    const speaking = () => Boolean(voice()) && !voiceBroken && voiceWanted();

    // ---- Voice ----
    // A section written without AI stays in the document's own language, so each slide has its own.
    const currentTag = () => slides[cues[index]?.slide]?.tag || speechTag;
    const voice = () => {
      const tag = (name) => name.replace('_', '-').toLowerCase();
      const wanted = tag(currentTag());
      const base = wanted.split('-')[0];
      const same = voices.filter((item) => tag(item.lang) === wanted);
      const pool = same.length ? same : voices.filter((item) => tag(item.lang).split('-')[0] === base);
      return pool.find((item) => item.default) || pool[0] || null;
    };
    const findVoices = () => {
      voices = synth ? synth.getVoices() : [];
      return voices.length > 0;
    };
    // The list arrives late in most browsers, so ask for it as soon as the view opens.
    let voicesAsked = false; // Some devices have no voices at all: wait for the list once, not on every click.
    const voicesReady = () => new Promise((resolve) => {
      if (!synth || findVoices() || voicesAsked) { resolve(); return; }
      const done = () => { voicesAsked = true; findVoices(); resolve(); };
      synth.addEventListener?.('voiceschanged', done, { once: true });
      setTimeout(done, 1500);
    });
    const languageName = () => {
      try { return new Intl.DisplayNames([document.documentElement.lang], { type: 'language' }).of(currentTag().split('-')[0]); } catch (error) { return currentTag(); }
    };
    const voiceStatus = () => {
      if (!voiceWanted()) return t('voiceOff');
      if (voiceBroken) return t('voiceFailed');
      if (!voice()) return t('noVoice', { language: languageName() });
      return '';
    };
    const say = (text) => { if (status.textContent !== text) status.textContent = text; };

    const silence = () => {
      utterance = null;
      synth?.cancel();
    };
    const speak = () => {
      const interrupting = Boolean(synth && (synth.speaking || synth.pending));
      silence();
      if (!speaking() || !cues[index]) return;
      // Kept in a variable: Chrome can lose the end event of an utterance nobody refers to.
      const mine = new SpeechSynthesisUtterance(cues[index].text);
      utterance = mine;
      mine.voice = voice();
      mine.lang = mine.voice.lang.replace('_', '-');
      mine.rate = speed();
      mine.onstart = () => { if (utterance === mine) spoken.started = true; };
      mine.onend = () => { if (utterance === mine && playing) advance(); };
      mine.onerror = () => { if (utterance === mine && playing) loseVoice(); };
      spoken = { started: false, asked: performance.now() };
      // Some browsers drop an utterance that directly follows cancel().
      if (interrupting) setTimeout(() => { if (utterance === mine) synth.speak(mine); }, 80);
      else synth.speak(mine);
    };
    const loseVoice = () => {
      voiceBroken = true;
      silence();
      captionsShown();
      say(voiceStatus());
    };

    // ---- Drawing ----
    const captionsShown = () => {
      // Without a voice the captions are the narration, so they cannot be turned off.
      const silent = !speaking();
      caption.hidden = !captionsOn && !silent;
      captionsButton.setAttribute('aria-pressed', String(!caption.hidden));
      captionsButton.disabled = silent;
      voiceButton.disabled = !voice();
    };
    const position = () => (cues[index] ? cues[index].start + Math.min(elapsed, cues[index].duration) : 0);
    const showTime = () => {
      const now = position();
      seek.value = now;
      seek.style.setProperty('--played', `${length ? (now / length) * 100 : 0}%`);
      time.textContent = `${clock(now)} / ${clock(length)}`;
      const slide = slides[cues[index]?.slide];
      if (slide) seek.setAttribute('aria-valuetext', t('seekText', { now: clock(now), total: clock(length), number: slide.number, title: slide.title }));
    };
    const showCue = () => {
      const cue = cues[index];
      if (!cue) return;
      slides.forEach((slide, i) => slide.element.classList.toggle('is-active', i === cue.slide));
      slides[cue.slide].items.forEach((item, i) => {
        item.classList.toggle('is-shown', i < cue.reveal);
        item.classList.toggle('is-current', i === cue.reveal - 1);
      });
      // On small screens a long slide scrolls inside the player to the point being explained.
      const current = slides[cue.slide].items[cue.reveal - 1];
      const bottom = current ? current.offsetTop + current.offsetHeight + 16 : 0;
      slidesBox.scrollTo({ top: Math.max(0, bottom - slidesBox.clientHeight), behavior: calm() ? 'auto' : 'smooth' });
      caption.textContent = cue.text;
      caption.lang = currentTag();
      showTime();
    };
    const showPlaying = () => {
      const name = t(playing ? 'pause' : 'play');
      playButton.replaceChildren(icon(playing ? 'pause' : 'play'));
      playButton.setAttribute('aria-label', name);
      playButton.title = name;
      player.classList.toggle('is-playing', playing);
    };

    // ---- Playing ----
    const stopTimer = () => { clearInterval(timer); timer = null; };
    const pause = (message) => {
      playing = false;
      waiting = false;
      stopTimer();
      silence();
      showPlaying();
      if (message !== undefined) say(message);
    };
    const goTo = (cue, offset = 0) => {
      const before = currentTag();
      index = Math.min(Math.max(cue, 0), cues.length - 1);
      elapsed = offset;
      showCue();
      if (currentTag() !== before) { captionsShown(); say(voiceStatus()); }
      if (playing) speak();
    };
    const advance = () => {
      if (index + 1 < cues.length) { goTo(index + 1); return; }
      elapsed = cues[index].duration;
      showTime();
      if (allReady) { pause(t('lessonEnd')); return; }
      waiting = true;
      stopTimer();
      silence();
      say(t('nextPartPending'));
    };
    const tick = () => {
      const now = performance.now();
      const passed = (now - lastTick) / 1000;
      lastTick = now;
      const cue = cues[index];
      if (!speaking()) {
        elapsed += passed * speed();
        if (elapsed >= cue.duration) { advance(); return; }
      } else if (spoken.started) {
        // The voice decides when a cue ends; the clock only follows it.
        elapsed = Math.min(elapsed + passed * speed(), cue.duration);
        const late = (now - spoken.asked) / 1000 > (cue.duration / speed()) * 2 + 5;
        if (late && !synth.speaking) { advance(); return; }
      } else if ((now - spoken.asked) / 1000 > 5) {
        loseVoice();
      }
      showTime();
    };
    const run = () => {
      playing = true;
      waiting = false;
      if (index === cues.length - 1 && elapsed >= cues[index].duration) { index = 0; elapsed = 0; }
      startButton.hidden = true;
      captionsShown();
      showCue();
      showPlaying();
      say(voiceStatus());
      // A sentence always restarts from its beginning: pausing speech is unreliable on phones.
      if (speaking()) { elapsed = 0; speak(); }
      lastTick = performance.now();
      stopTimer();
      timer = setInterval(tick, 100);
    };
    const play = () => {
      if (!cues.length || playing) return;
      // Phones only allow speech directly inside a click, so wait only if the list is still empty.
      if (!synth || findVoices() || voicesAsked) run();
      else voicesReady().then(() => { if (!playing && !player.closest('[hidden]')) run(); });
    };
    const toggle = () => (playing ? pause('') : play());

    const seekTo = (seconds) => {
      let cue = cues.findIndex((item) => seconds < item.start + item.duration);
      if (cue < 0) cue = cues.length - 1;
      startButton.hidden = true;
      goTo(cue, Math.max(0, seconds - cues[cue].start));
      if (!playing) say(voiceStatus());
    };
    const step = (change) => {
      if (!cues.length) return;
      const slide = Math.min(Math.max(cues[index].slide + change, 0), slides.length - 1);
      startButton.hidden = true;
      goTo(cues.findIndex((cue) => cue.slide === slide));
      if (!playing) say(`${t('part', { number: slides[slide].number, total })}: ${slides[slide].title}`);
    };

    // ---- Content ----
    const buildSlide = (section) => {
      const items = section.points.map((point) => h('li', { text: point }));
      const tag = section.speechTag || speechTag;
      const example = section.example && h('div', { class: 'st-slide-example' }, h('strong', {}, icon('example'), t('example')), h('p', { text: section.example, lang: tag }));
      const element = h('section', { class: 'st-slide' },
        h('p', { class: 'st-slide-count', text: t('part', { number: section.number, total }) }),
        h('h2', { text: section.title, lang: tag }),
        h('ul', { lang: tag }, items),
        example || null);
      return { number: section.number, title: section.title, tag, element, items: example ? [...items, example] : items };
    };
    const buildCues = (section, slide) => {
      const items = [...section.points, ...(section.example ? [section.example] : [])];
      const sentences = splitSentences(section.narration || '', section.speechTag || speechTag);
      // The title is spoken first. Drop it from the narration if that starts with it too.
      if (sentences.length && plain(sentences[0]) === plain(section.title)) sentences.shift();
      const texts = sentences.length ? sentences : items;
      const at = sentences.length ? align(items, sentences) : items.map((item, i) => i);
      return [
        { text: section.title, slide, reveal: 0 },
        ...texts.map((text, i) => ({
          text,
          slide,
          // Everything is on the slide by the last sentence.
          reveal: i === texts.length - 1 ? items.length : at.filter((cue) => cue <= i).length,
        })),
      ];
    };
    const setSections = (sections) => {
      const ready = sections.filter((section) => section.status === 'ready');
      const current = cues[index] && { number: slides[cues[index].slide].number, offset: index - cues.findIndex((cue) => cue.slide === cues[index].slide) };
      allReady = ready.length === sections.length;
      slides = ready.map(buildSlide);
      cues = ready.flatMap(buildCues);
      length = 0;
      cues.forEach((cue) => { cue.start = length; cue.duration = estimate(cue.text); length += cue.duration; });
      slidesBox.replaceChildren(...slides.map((slide) => slide.element));
      player.classList.toggle('is-empty', !cues.length);
      seek.max = length;
      if (!cues.length) { byId('player-start-label').textContent = t('nothingReady'); startButton.disabled = true; return; }
      startButton.disabled = false;
      byId('player-start-label').textContent = t('playLesson', { time: clock(length) });
      if (current) index = Math.max(0, cues.findIndex((cue) => slides[cue.slide].number === current.number)) + current.offset;
      showCue();
      if (waiting && index + 1 < cues.length) { index += 1; elapsed = 0; run(); }
      else if (waiting && allReady) pause(t('lessonEnd'));
    };

    // ---- Controls ----
    startButton.addEventListener('click', () => {
      play();
      playButton.focus({ preventScroll: true });
      player.scrollIntoView({ block: 'nearest', behavior: calm() ? 'auto' : 'smooth' });
    });
    playButton.addEventListener('click', toggle);
    byId('player-stage').addEventListener('click', (event) => {
      if (!startButton.contains(event.target) && startButton.hidden && !window.getSelection().toString()) toggle();
    });
    byId('player-previous').addEventListener('click', () => step(-1));
    byId('player-next').addEventListener('click', () => step(1));
    seek.addEventListener('input', () => { if (cues.length) seekTo(Number(seek.value)); });
    seek.addEventListener('keydown', (event) => {
      const change = { ArrowRight: 5, ArrowUp: 5, ArrowLeft: -5, ArrowDown: -5 }[event.key];
      if (!change || !cues.length) return;
      event.preventDefault();
      seekTo(Math.min(Math.max(position() + change, 0), length));
    });
    speedSelect.addEventListener('change', () => { if (playing && speaking()) { elapsed = 0; speak(); } });
    voiceButton.addEventListener('click', () => {
      voiceButton.setAttribute('aria-pressed', String(!voiceWanted()));
      voiceBroken = false;
      captionsShown();
      say(voiceStatus());
      if (playing) { if (speaking()) elapsed = 0; speak(); }
    });
    captionsButton.addEventListener('click', () => { captionsOn = !captionsOn; captionsShown(); });

    const fullscreenElement = () => document.fullscreenElement || document.webkitFullscreenElement;
    fullscreenButton.hidden = !(document.fullscreenEnabled || document.webkitFullscreenEnabled);
    fullscreenButton.addEventListener('click', () => {
      if (fullscreenElement()) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
      else (player.requestFullscreen || player.webkitRequestFullscreen).call(player);
    });
    ['fullscreenchange', 'webkitfullscreenchange'].forEach((name) => document.addEventListener(name, () => {
      fullscreenButton.setAttribute('aria-pressed', String(Boolean(fullscreenElement())));
    }));

    // Nothing keeps talking after the learner has left.
    const leave = () => { if (playing) pause(''); else silence(); };
    window.addEventListener('pagehide', leave);
    document.addEventListener('visibilitychange', () => { if (document.hidden) leave(); });

    showPlaying();
    const prepare = () => voicesReady().then(() => {
      captionsShown();
      if (!playing && !status.textContent) say(voiceStatus());
    });
    return { setSections, prepare, leave };
  };
})();
