// Languages section: time zone cookie, listen buttons, the hub's word picker and
// the practice player. Learner text always goes in through text nodes, never as HTML.
(() => {
  'use strict';

  // The server uses this to decide when "today" starts for the learner.
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (/^[\w+\-/]+$/.test(zone || '')) {
      document.cookie = `trellis_tz=${zone}; path=/; max-age=31536000; SameSite=Lax`;
    }
  } catch (error) { /* The server falls back to its own time zone. */ }

  /* ---- Speech ---- */

  const speech = (() => {
    const synth = window.speechSynthesis;
    const watchers = [];
    let tag = '';
    let voice = null;
    let current = null; // Chrome drops `onend` when the utterance is garbage collected.

    const tagOf = (item) => item.lang.replace('_', '-').toLowerCase();
    // Cantonese voices are listed under zh, but these decks teach Mandarin.
    const speaks = (item, wanted) => {
      const have = tagOf(item);
      if (/^zh-(hk|mo)|^yue/.test(have)) return false;
      const base = have.split('-')[0];
      return (base === 'cmn' ? 'zh' : base) === wanted.split('-')[0];
    };
    const pickVoice = () => {
      const wanted = tag.toLowerCase();
      const usable = (synth.getVoices() || []).filter((item) => speaks(item, wanted));
      voice = usable.find((item) => tagOf(item) === wanted && item.default)
        || usable.find((item) => tagOf(item) === wanted)
        || usable[0]
        || null;
      watchers.forEach((watcher) => watcher(Boolean(voice)));
    };

    return {
      start(speechTag) {
        tag = speechTag || '';
        if (!synth || !window.SpeechSynthesisUtterance || !tag) return;
        pickVoice();
        // Most browsers fill the list in later.
        if (synth.addEventListener) synth.addEventListener('voiceschanged', pickVoice);
        else synth.onvoiceschanged = pickVoice;
        window.addEventListener('pagehide', () => synth.cancel());
      },
      get ready() { return Boolean(voice); },
      watch(watcher) {
        watchers.push(watcher);
        watcher(Boolean(voice));
      },
      speak(text, { slow = false, onError } = {}) {
        if (!voice) return;
        if (synth.speaking || synth.pending) synth.cancel();
        current = new SpeechSynthesisUtterance(text.replace(/\s*[/／]\s*/g, ', '));
        current.voice = voice;
        current.lang = voice.lang;
        current.rate = slow ? 0.55 : 0.9;
        current.onerror = (event) => {
          if (event.error !== 'interrupted' && event.error !== 'canceled' && onError) onError();
        };
        synth.speak(current);
      },
      stop() { if (synth) synth.cancel(); },
    };
  })();

  const practiceRoot = document.getElementById('practice');
  const scope = document.querySelector('[data-speech-tag]');
  if (scope) speech.start(scope.dataset.speechTag);

  // Buttons stay hidden until a voice for this language turns up, which can be
  // a moment after the page, or never.
  speech.watch((available) => {
    document.querySelectorAll('.listen-button').forEach((button) => { button.hidden = !available; });
  });
  document.querySelectorAll('[data-speak]').forEach((button) => {
    button.addEventListener('click', () => speech.speak(button.dataset.speak));
  });

  document.querySelectorAll('form[data-confirm]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  /* ---- Hub: choose which words the practice modes use ---- */

  const sourceSelect = document.getElementById('practice-source');
  if (sourceSelect) {
    const update = () => document.querySelectorAll('[data-practice-link]').forEach((link) => {
      link.search = sourceSelect.value;
    });
    sourceSelect.addEventListener('change', update);
    // Browsers restore the select after Back, without a change event.
    window.addEventListener('pageshow', update);
    update();
  }

  /* ---- Practice player ---- */

  const stage = document.getElementById('practice-stage');
  if (!practiceRoot || !stage) return;

  const readJson = (id) => JSON.parse(document.getElementById(id).textContent);
  const data = readJson('practice-data');
  const strings = readJson('practice-strings');
  const mode = data.mode;
  const readingLang = practiceRoot.dataset.readingLang;
  const live = document.getElementById('practice-live');
  const saveBox = document.getElementById('practice-save');
  const track = document.getElementById('practice-track');
  const count = document.getElementById('practice-count');

  const say = (key, values = {}) => strings[key].replace(/\{(\w+)\}/g, (match, name) => (name in values ? values[name] : match));

  const el = (tag, attributes, ...children) => {
    const node = document.createElement(tag);
    Object.entries(attributes || {}).forEach(([name, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
      else node.setAttribute(name, value === true ? '' : value);
    });
    node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  };

  const icon = (name) => document.getElementById(`icon-${name}`).content.firstElementChild.cloneNode(true);

  const shuffle = (items) => {
    const result = items.slice();
    for (let i = result.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [result[i], result[j]] = [result[j], result[i]];
    }
    return result;
  };

  const announce = (text) => {
    // Emptying first makes a repeated message count as a change.
    live.textContent = '';
    window.setTimeout(() => { live.textContent = text; }, 50);
  };

  /* Saving. Reviews go out one at a time, so the server sees them in order. */

  const unsaved = [];
  let saving = Promise.resolve();
  let waitingSaves = 0;

  const post = async (review) => {
    const abort = new AbortController();
    const timer = window.setTimeout(() => abort.abort(), 10000);
    try {
      const response = await fetch(data.reviewUrl, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        signal: abort.signal,
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': practiceRoot.querySelector('[name="csrfmiddlewaretoken"]').value,
        },
        body: JSON.stringify(review),
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error('review rejected');
      return result;
    } finally {
      window.clearTimeout(timer);
    }
  };
  const pause = (ms) => new Promise((resolve) => { window.setTimeout(resolve, ms); });

  const showUnsaved = () => {
    if (!unsaved.length) { saveBox.replaceChildren(); return; }
    saveBox.replaceChildren(
      el('span', {}, say('notSaved', { count: unsaved.length })),
      el('button', {
        type: 'button',
        class: 'quiet-button',
        onclick: () => {
          const waiting = unsaved.splice(0);
          saveBox.replaceChildren(el('span', {}, say('savingAgain')));
          waiting.forEach((review) => save(review));
          saving = saving.then(() => { if (!unsaved.length) announce(say('savedNow')); showUnsaved(); });
          stage.querySelector('[tabindex="-1"]')?.focus({ preventScroll: true });
        },
      }, say('saveAgain')),
    );
  };

  function save(review, onSaved) {
    waitingSaves += 1;
    saving = saving
      .then(() => post(review).catch(() => pause(1500).then(() => post(review))))
      .then((result) => { if (onSaved) onSaved(result); }, () => { unsaved.push(review); showUnsaved(); })
      .then(() => { waitingSaves -= 1; });
  }

  // Leaving right after the last answer would show the hub without it.
  const leaveWhenSaved = (event) => {
    if (!waitingSaves || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const { href } = event.currentTarget;
    Promise.race([saving, pause(2000)]).then(() => window.location.assign(href));
  };

  // Quiz, cram and listening count only the first answer to each word.
  const answeredBefore = new Set();
  const saveFirstAnswer = (card, right) => {
    if (answeredBefore.has(card.key)) return;
    answeredBefore.add(card.key);
    save({ card: card.key, rating: right ? 'good' : 'again' });
  };

  /* Building blocks */

  const term = (tag, card, attributes = {}) => el(tag, {
    class: 'term', lang: data.code, style: `--len: ${[...card.term].length}`, ...attributes,
  }, card.term);

  // Words written only in kana would show the same text twice.
  const readingText = (card, tag = 'span', className = 'reading') => (card.reading && card.reading !== card.term
    ? el(tag, { class: className, lang: readingLang }, card.reading) : null);

  const reading = (card) => el('p', { class: 'reading' },
    readingText(card, 'span', ''),
    card.roman && [' ', el('span', { class: 'roman', lang: `${data.code}-Latn` }, card.roman)]);

  const listenButton = (text, { small = false, slow = false } = {}) => {
    const label = slow ? say('listenSlowly') : say('listen');
    return el('button', {
      type: 'button',
      class: `listen-button${small ? ' is-small' : ''}`,
      'aria-label': small ? `${label}: ${text}` : null,
      hidden: !speech.ready,
      onclick: () => speech.speak(text, { slow }),
    }, icon('speaker'), small ? null : el('span', {}, label));
  };

  const why = (card) => (card.why ? el('div', { class: 'why' },
    el('h3', {}, card.key.startsWith('note-') ? say('yourNote') : say('whyTitle')),
    el('p', {}, card.why)) : null);

  const parts = (card) => (card.parts.length ? el('div', { class: 'parts' },
    el('h3', {}, say('partsTitle')),
    el('dl', {}, card.parts.map((part) => el('div', {}, el('dt', { lang: data.code }, part.text), el('dd', {}, part.meaning))))) : null);

  const example = (card) => (card.example.text ? el('div', { class: 'example' },
    el('h3', {}, say('exampleTitle')),
    el('p', { class: 'example-text' }, el('span', { lang: data.code }, card.example.text), ' ', listenButton(card.example.text, { small: true })),
    card.example.reading && el('p', { class: 'example-reading', lang: readingLang }, card.example.reading),
    el('p', {}, card.example.meaning)) : null);

  const button = (label, onclick, className = '') => el('button', { type: 'button', class: className, onclick }, label);

  // Small screens: a card that does not fit goes to the top, under the sticky navbar.
  const bringIntoView = () => {
    const { top, bottom } = stage.getBoundingClientRect();
    const navbar = document.querySelector('.navbar')?.offsetHeight || 0;
    if (bottom <= window.innerHeight && top >= navbar) return;
    const target = saveBox.hasChildNodes() ? saveBox : stage;
    target.style.scrollMarginTop = `${navbar + 8}px`;
    target.scrollIntoView({ block: 'start' });
  };

  let firstScreen = true;
  // Replaces the stage. Focus follows to the new heading, except on page load.
  const show = (...nodes) => {
    stage.replaceChildren(...nodes.flat().filter(Boolean));
    if (!firstScreen) {
      stage.querySelector('[tabindex="-1"]')?.focus({ preventScroll: true });
      bringIntoView();
    }
    firstScreen = false;
  };

  const setProgress = (done, total, text) => {
    track.hidden = false;
    track.firstElementChild.style.width = `${total ? (done / total) * 100 : 0}%`;
    count.textContent = text;
  };

  /* Wrong answers. A choice that could also be right would be unfair, so any
     word sharing a term, a reading or one of its meanings is left out. */

  const plain = (text) => (text || '').normalize('NFKC').toLowerCase().replace(/[\p{P}\p{S}]+/gu, ' ').replace(/\s+/g, ' ').trim();
  const meaningsOf = (text) => {
    const outside = text.replace(/[(（][^)）]*[)）]/g, ' ');
    return new Set((plain(outside) ? outside : text)
      .split(/[,;/、；，·]| hoặc | or /)
      .map((item) => plain(item).replace(/^(to|a|an|the) /, ''))
      .filter(Boolean));
  };
  const profile = (word) => ({
    word, term: plain(word.term), reading: plain(word.reading), meanings: meaningsOf(word.meaning),
  });
  const pool = data.pool.map(profile);
  const clash = (a, b) => a.term === b.term
    || (a.reading && a.reading === b.reading)
    || [...a.meanings].some((meaning) => b.meanings.has(meaning));

  const choicesFor = (card) => {
    const chosen = [profile(card)];
    for (const candidate of shuffle(pool)) {
      if (chosen.length === 4) break;
      if (!chosen.some((other) => clash(other, candidate))) chosen.push(candidate);
    }
    return shuffle(chosen.map((item, index) => ({ word: item.word, right: index === 0 })));
  };

  /* Keyboard: each screen says what its keys do. */

  let keys = {};
  document.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.repeat || event.isComposing) return;
    if (event.target.closest('input, textarea, select')) return;
    // Space on a button or link already does what that control says.
    if (event.key === ' ' && event.target.closest('button, a, summary')) return;
    // The physical digit row also works on layouts that type letters there.
    const digit = /^(?:Digit|Numpad)([1-9])$/.exec(event.code);
    const action = keys[digit ? digit[1] : event.key];
    if (!action) return;
    event.preventDefault();
    action();
  });

  /* One set of choices. onAnswer(right, choice) runs once. */

  const choiceList = (card, showTerms, onAnswer) => {
    const options = choicesFor(card);
    let answered = false;
    keys = {};
    const list = el('ol', { class: 'choices', 'aria-label': say('choices') });
    const buttons = options.map((option, index) => {
      const answer = () => {
        if (answered) return;
        answered = true;
        buttons.forEach((item, position) => {
          item.setAttribute('aria-disabled', 'true');
          const { right } = options[position];
          if (!right && item !== choice) return;
          item.classList.add(right ? 'is-right' : 'is-wrong');
          item.append(el('span', { class: 'choice-mark' }, el('span', { 'aria-hidden': 'true' }, right ? '✓ ' : '✕ '), say(right ? 'rightAnswer' : 'yourAnswer')));
        });
        onAnswer(option.right);
      };
      const choice = el('button', { type: 'button', class: 'choice', onclick: answer },
        el('kbd', { 'aria-hidden': 'true' }, String(index + 1)),
        showTerms
          ? el('span', { class: 'choice-text' }, el('span', { lang: data.code }, option.word.term), ' ', readingText(option.word, 'small'))
          : el('span', { class: 'choice-text' }, option.word.meaning));
      keys[String(index + 1)] = answer;
      return choice;
    });
    list.append(...buttons.map((item) => el('li', {}, item)));
    return list;
  };

  const verdict = (card, right, note) => {
    announce(right ? say('correct') : say('wrongAnnounce', { term: card.term, meaning: card.meaning }));
    return el('div', { class: `feedback ${right ? 'is-right' : 'is-wrong'}` },
      el('p', { class: 'verdict' }, el('span', { 'aria-hidden': 'true' }, right ? '✓' : '✕'), ' ', say(right ? 'correct' : 'notQuite')),
      note && el('p', { class: 'verdict-note' }, note),
      el('p', { class: 'answer-line' }, el('strong', { lang: data.code }, card.term), ' ',
        readingText(card), ' ', el('span', {}, card.meaning), ' ',
        listenButton(card.term, { small: true })),
      why(card));
  };

  /* A round: a queue of words, with the ones that went wrong kept for the end. */

  const round = (cards) => {
    const queue = cards.slice();
    const missed = new Map();
    let done = 0;
    return {
      cards,
      missed,
      get card() { return queue[0]; },
      get left() { return queue.length; },
      get done() { return done; },
      get right() { return cards.length - missed.size; },
      // `again` puts the word back a few places later instead of finishing it.
      next(right, again) {
        const card = queue.shift();
        if (!right) missed.set(card.key, card);
        if (again) queue.splice(Math.min(3, queue.length), 0, card);
        else done += 1;
      },
    };
  };

  const missedList = (cards) => (cards.length ? el('section', { class: 'missed' },
    el('h3', {}, say('missedTitle')),
    el('ul', {}, cards.map((card) => el('li', {},
      el('p', { class: 'answer-line' }, el('strong', { lang: data.code }, card.term), ' ',
        readingText(card), ' ', el('span', {}, card.meaning), ' ',
        listenButton(card.term, { small: true })),
      card.why && el('p', { class: 'missed-why' }, el('b', {}, `${card.key.startsWith('note-') ? say('yourNote') : say('whyTitle')} `), card.why))))) : null);

  const finish = ({ title, detail, missed, again }) => {
    keys = {};
    speech.stop();
    track.hidden = true;
    count.textContent = '';
    const otherModes = document.getElementById('practice-more');
    show(
      el('section', { class: 'result' },
        el('h2', { tabindex: '-1' }, title),
        el('p', {}, detail),
        el('div', { class: 'result-actions' },
          again && button(again.label, again.start),
          el('a', { class: `finish-link${again ? '' : ' is-primary'}`, href: data.backUrl, onclick: leaveWhenSaved }, say('finish')))),
      missedList(missed),
      otherModes && otherModes.content.cloneNode(true),
    );
  };

  /* Flashcards */

  const flashcards = (cards) => {
    const deck = round(cards);
    let savedNote = '';

    const front = () => {
      const card = deck.card;
      setProgress(deck.done, cards.length, say('wordsLeft', { count: deck.left }));
      keys = { ' ': back };
      show(
        el('article', { class: 'card-face is-front', onclick: (event) => { if (!event.target.closest('button')) back(); } },
          card.is_new && el('p', { class: 'new-tag' }, say('newWord')),
          term('h2', card, { tabindex: '-1' }),
          listenButton(card.term)),
        el('div', { class: 'player-actions' }, button(say('showAnswer'), back, 'is-wide'), el('p', { class: 'key-help' }, say('flipHelp'))),
        savedNote && el('p', { class: 'saved-note' }, savedNote),
      );
    };

    const back = () => {
      const card = deck.card;
      const ratings = [['again', 'rateAgain'], ['hard', 'rateHard'], ['good', 'rateGood'], ['easy', 'rateEasy']];
      let rated = false;
      const rate = (rating) => {
        if (rated) return;
        rated = true;
        savedNote = '';
        save({ card: card.key, rating }, (result) => {
          // Extra practice of a lesson leaves the schedule alone, so there is no new date to show.
          if (!result.intervalDays || !['today', 'due'].includes(data.source)) return;
          savedNote = say(result.intervalDays === 1 ? 'nextTomorrow' : 'nextReview', { term: card.term, days: result.intervalDays });
          const note = stage.querySelector('.saved-note');
          if (note) note.textContent = savedNote;
          else if (stage.querySelector('.is-front')) stage.append(el('p', { class: 'saved-note' }, savedNote));
        });
        deck.next(rating !== 'again', rating === 'again');
        if (deck.left) front();
        else {
          finish({
            title: say('sessionDone'),
            detail: say('sessionDetail', { count: cards.length, missed: deck.missed.size }),
            missed: [...deck.missed.values()],
          });
        }
      };
      keys = { ' ': front };
      ratings.forEach(([rating], index) => { keys[String(index + 1)] = () => rate(rating); });
      show(
        el('article', { class: 'card-face is-back' },
          term('h2', card),
          reading(card),
          el('p', { class: 'meaning', tabindex: '-1' }, card.meaning),
          listenButton(card.term),
          why(card), example(card), parts(card)),
        el('div', { class: 'player-actions', role: 'group', 'aria-label': say('rateLabel') },
          el('p', { class: 'rate-question' }, say('rateLabel')),
          el('div', { class: 'ratings' }, ratings.map(([rating, label], index) => button([el('kbd', { 'aria-hidden': 'true' }, String(index + 1)), ' ', say(label)], () => rate(rating), `rating is-${rating}`)))),
      );
    };
    front();
  };

  /* Quiz, cram and listening share the ask, answer, explain, next loop. */

  const questions = (cards, { typed = false } = {}) => {
    const deck = round(shuffle(cards));
    let asked = 0;

    const ask = () => {
      const card = deck.card;
      const listening = mode === 'listen';
      const showTerms = !listening && !typed && asked % 2 === 1;
      asked += 1;
      setProgress(deck.done, cards.length, mode === 'cram'
        ? say('wordsLeft', { count: deck.left })
        : say('questionOf', { current: deck.done + 1, total: cards.length }));

      const answered = (right, note) => {
        saveFirstAnswer(card, right);
        deck.next(right, mode === 'cram' && !right);
        const advance = button(say(deck.left ? 'next' : 'seeResult'), deck.left ? ask : end, 'is-wide');
        const feedback = verdict(card, right, note);
        stage.querySelector('.player-form')?.remove();
        stage.append(feedback, el('div', { class: 'player-actions' }, advance));
        advance.focus({ preventScroll: true });
        feedback.scrollIntoView({ block: 'nearest' });
      };

      let prompt;
      if (listening) {
        prompt = el('div', { class: 'prompt' },
          el('h2', { class: 'instruction', tabindex: '-1' }, say('askListen')),
          el('div', { class: 'listen-row' }, listenButton(card.term), listenButton(card.term, { slow: true })));
      } else if (typed || showTerms) {
        prompt = el('div', { class: 'prompt' },
          el('p', { class: 'instruction' }, say(typed ? 'askType' : 'askTerm')),
          el('h2', { class: 'prompt-meaning', tabindex: '-1' }, card.meaning));
      } else {
        prompt = el('div', { class: 'prompt' },
          el('p', { class: 'instruction' }, say('askMeaning')),
          term('h2', card, { tabindex: '-1' }), reading(card), listenButton(card.term));
      }
      show(prompt, typed ? typeForm(card, answered) : choiceList(card, showTerms, answered));
      if (typed) stage.querySelector('input').focus();
      if (listening) {
        speech.speak(card.term, { onError: () => {
          if (deck.card !== card || stage.querySelector('.audio-problem')) return;
          stage.querySelector('.prompt')?.append(el('p', { class: 'audio-problem', role: 'status' }, say('audioProblem')));
        } });
      }
    };

    const end = () => {
      const missed = [...deck.missed.values()];
      const again = missed.length && mode !== 'cram'
        ? { label: say('repeatMissed'), start: () => questions(missed, { typed }) }
        : null;
      finish({
        title: say(missed.length ? 'roundDone' : 'roundPerfect'),
        detail: mode === 'cram'
          ? say('cramDetail', { total: cards.length, first: deck.right })
          : say('scoreDetail', { right: deck.right, total: cards.length }),
        missed,
        again,
      });
    };
    ask();
  };

  /* Typed answers: spelling must match, but accents, tone marks and long
     vowels are hard to type, so a word without them counts with a reminder. */

  const squash = (text) => plain(text).replace(/\s+/g, '');
  const withoutAccents = (text) => squash(text).normalize('NFD').replace(/\p{M}/gu, '').replace(/ß/g, 'ss').replace(/œ/g, 'oe').replace(/æ/g, 'ae');
  const hiragana = (text) => squash(text).replace(/[ァ-ヶ]/g, (letter) => String.fromCharCode(letter.charCodeAt(0) - 0x60));
  const romaji = (text) => withoutAccents(text).replace(/ou/g, 'o').replace(/([aiueo])\1/g, '$1');
  const pinyin = (text) => withoutAccents(text).replace(/v/g, 'u').replace(/[1-5]/g, '');
  const spellings = (text) => [text, text.replace(/[(（][^)）]*[)）]/g, ''), ...text.split(/[/／]/)].filter((item) => squash(item));

  const checkTyped = (card, typed) => {
    const same = (texts, normalise) => texts.some((text) => text && normalise(text) === normalise(typed));
    if (same(spellings(card.term), squash)) return { right: true };
    const byReading = {
      ja: () => same(spellings(card.reading || ''), hiragana) || same(spellings(card.term), hiragana) || same(spellings(card.roman || ''), romaji),
      zh: () => same(spellings(card.reading || ''), pinyin),
      ko: () => same(spellings(card.reading || ''), withoutAccents),
    }[data.code];
    if (byReading) return { right: byReading() };
    return same(spellings(card.term), withoutAccents) ? { right: true, note: say('mindAccents') } : { right: false };
  };

  const typeForm = (card, answered) => {
    keys = {};
    const input = el('input', {
      type: 'text', id: 'typed-answer', lang: data.code, autocomplete: 'off', autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false', 'aria-describedby': 'typed-help',
    });
    return el('form', {
      class: 'player-form',
      onsubmit: (event) => {
        event.preventDefault();
        if (!input.value.trim()) { input.focus(); return; }
        const { right, note } = checkTyped(card, input.value);
        answered(right, right ? note : say('youTyped', { answer: input.value.trim() }));
      },
    },
    el('label', { for: 'typed-answer' }, say('typeLabel')),
    input,
    el('p', { id: 'typed-help', class: 'field-help' }, say('typeHelp')),
    el('div', { class: 'form-actions' }, el('button', { type: 'submit' }, say('check')), button(say('dontKnow'), () => answered(false), 'quiet-button')));
  };

  /* Speed round: one minute, nothing is saved to the review schedule. */

  const speed = (cards) => {
    const LIMIT = 60000;
    const bestKey = `trellis-speed-${data.code}-${data.source}${window.location.search}`;
    let best = 0;
    try { best = Number(window.localStorage.getItem(bestKey)) || 0; } catch (error) { /* storage blocked */ }

    const play = () => {
      const missed = new Map();
      let score = 0;
      let answers = 0;
      let left = LIMIT;
      let last = performance.now();
      let order = [];
      let warned = false;
      let pendingNext = 0;

      // Time in a background tab does not count, however rarely its timer ran.
      const resume = () => { last = performance.now(); };
      document.addEventListener('visibilitychange', resume);

      const status = () => setProgress(left, LIMIT, say('speedStatus', { seconds: Math.ceil(left / 1000), score }));
      const timer = window.setInterval(() => {
        const now = performance.now();
        if (!document.hidden) left = Math.max(0, left - (now - last));
        last = now;
        status();
        if (left <= 10000 && !warned) { warned = true; announce(say('tenSeconds')); }
        if (!left) end();
      }, 200);

      const ask = () => {
        if (!order.length) order = shuffle(cards);
        const card = order.pop();
        const prompt = el('div', { class: 'prompt' },
          el('p', { class: 'instruction' }, say('askMeaning')),
          term('h2', card, { tabindex: '-1' }), reading(card));
        show(prompt, choiceList(card, false, (right) => {
          answers += 1;
          if (right) score += 1;
          else missed.set(card.key || card.term, card);
          status();
          announce(right ? say('correct') : say('wrongAnnounce', { term: card.term, meaning: card.meaning }));
          pendingNext = window.setTimeout(ask, right ? 350 : 1400);
        }));
      };

      const end = () => {
        window.clearInterval(timer);
        window.clearTimeout(pendingNext);
        document.removeEventListener('visibilitychange', resume);
        const record = score > best;
        if (record) {
          best = score;
          try { window.localStorage.setItem(bestKey, String(score)); } catch (error) { /* storage blocked */ }
        }
        finish({
          title: say('speedScore', { score }),
          detail: `${say('speedDetail', { right: score, total: answers })} ${say(record ? 'newBest' : 'bestScore', { best })}`,
          missed: [...missed.values()],
          again: { label: say('playAgain'), start: play },
        });
      };
      status();
      ask();
    };

    startScreen(say('speedIntro'), [button(say('start'), play)], best ? say('bestScore', { best }) : say('speedNote'));
  };

  /* Start screens, for the modes that need a decision or a user gesture first. */

  const startScreen = (text, actions, note) => {
    keys = {};
    count.textContent = '';
    track.hidden = true;
    show(el('section', { class: 'start' },
      el('h2', { tabindex: '-1' }, text),
      note && el('p', {}, note),
      el('div', { class: 'result-actions' }, actions)));
  };

  const listening = (cards) => {
    let started = false;
    let offered = null;
    const offer = (available) => {
      if (started || offered === available) return;
      offered = available;
      if (available) {
        startScreen(say('listenIntro'), [button(say('start'), () => { started = true; questions(cards); })], say('listenNote'));
      } else {
        startScreen(say('noVoiceTitle'), [el('a', { class: 'finish-link is-primary', href: practiceRoot.dataset.quizUrl + window.location.search }, say('quizInstead'))], say('noVoice'));
      }
    };
    if (speech.ready) { speech.watch(offer); return; }
    // The voice list often arrives a moment after the page.
    startScreen(say('checkingAudio'), []);
    window.setTimeout(() => speech.watch(offer), 1200);
  };

  // A speed round needs no due words, so with none left it uses the whole course.
  const cards = data.cards.length ? data.cards : data.pool.map((word, index) => ({
    key: `pool-${index}`, roman: '', why: '', parts: [], example: { text: '' }, ...word,
  }));

  if (mode === 'quiz') questions(cards);
  else if (mode === 'listen') listening(cards);
  else if (mode === 'speed') speed(cards);
  else if (mode === 'cram') {
    startScreen(say('cramIntro'), [
      button(say('cramChoose'), () => questions(cards)),
      button(say('cramType'), () => questions(cards, { typed: true }), 'quiet-button'),
    ], say('cramNote'));
  } else flashcards(cards);
})();
