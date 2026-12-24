// The document page: writes the summary section by section, then shows it as text,
// a diagram and a narrated lesson. study-diagram.js and study-lesson.js draw the last two.
(() => {
  const { readJson, t, h, icon, post, calm } = window.Study;
  const byId = (id) => document.getElementById(id);
  const data = readJson('study-data');
  const quiz = readJson('quiz-summary');
  const sections = data.sections;
  const isPending = (section) => section.status !== 'ready';
  const wait = (milliseconds) => new Promise((resolve) => { setTimeout(resolve, milliseconds); });

  // ---- Text view ----
  const notes = byId('notes');
  const contents = byId('contents-list');
  const quizUrlFor = (number) => `${data.quizUrl}?section=${number}`;

  const buildNote = (section, mixed) => {
    const title = h('h2', { id: `section-${section.number}-title`, tabindex: '-1' },
      h('span', { class: 'st-number', text: section.number }), h('span', { text: section.title, lang: section.speechTag }));
    if (isPending(section)) {
      return h('article', { class: 'st-note is-pending', id: `section-${section.number}` }, title, h('p', { text: t('pending') }));
    }
    return h('article', { class: 'st-note', id: `section-${section.number}`, 'aria-labelledby': `section-${section.number}-title` },
      title,
      mixed && section.source === 'basic' && h('p', { class: 'st-tag', text: t('withoutAi') }),
      h('h3', { text: t('keyPoints') }),
      h('ul', { class: 'st-points', lang: section.speechTag }, section.points.map((point) => h('li', { text: point }))),
      section.example && h('div', { class: 'st-example' },
        h('h3', {}, icon('example'), t('example')), h('p', { text: section.example, lang: section.speechTag })),
      section.terms.length > 0 && [
        h('h3', { text: t('keyTerms') }),
        h('dl', { class: 'st-terms', lang: section.speechTag },
          section.terms.map((item) => h('div', {}, h('dt', { text: item.term }), h('dd', { text: item.definition })))),
      ],
      section.question_count > 0 && h('p', { class: 'st-note-foot' },
        h('a', { href: quizUrlFor(section.number), text: t('sectionQuestions', { count: section.question_count }) })));
  };

  const showNotes = () => {
    const ready = sections.filter((section) => !isPending(section));
    const basic = ready.filter((section) => section.source === 'basic').length;
    const mixed = basic > 0 && basic < ready.length;
    byId('origin').hidden = !ready.length;
    byId('origin').textContent = t(mixed ? 'originMixed' : basic ? 'originBasic' : 'originAi');
    // Rebuild only what changed, so reading, selection and focus are left alone.
    sections.forEach((section, index) => {
      const state = `${section.status}/${mixed}`;
      const old = notes.children[index];
      if (old?.dataset.state === state) return;
      const note = buildNote(section, mixed);
      note.dataset.state = state;
      if (old) old.replaceWith(note); else notes.append(note);
    });
    contents.replaceChildren(...sections.map((section) => h('li', { class: isPending(section) && 'is-pending' },
      isPending(section) ? h('span', { text: section.title }) : h('a', { href: `#section-${section.number}`, text: section.title }))));
  };

  // ---- Views (tabs), each reachable by its hash ----
  const tabs = [...document.querySelectorAll('.st-tab')];
  let view = '';
  const openView = (name) => {
    if (name === view) return;
    view = name;
    tabs.forEach((tab) => {
      const chosen = tab.dataset.view === name;
      tab.setAttribute('aria-selected', String(chosen));
      tab.tabIndex = chosen ? 0 : -1;
      byId(tab.getAttribute('aria-controls')).hidden = !chosen;
    });
    if (name === 'lesson') lesson.prepare(); else lesson.leave();
  };
  const openSection = (number, move = true) => {
    openView('text');
    const title = byId(`section-${number}-title`);
    if (!title) return;
    title.closest('article').scrollIntoView({ behavior: move && !calm() ? 'smooth' : 'auto' });
    title.focus({ preventScroll: true });
  };
  const followHash = () => {
    const hash = window.location.hash.slice(1);
    const section = hash.match(/^section-(\d+)$/);
    if (section) openSection(Number(section[1]), false);
    else openView(tabs.some((tab) => tab.dataset.view === hash) ? hash : view || 'text');
  };
  const goToSection = (number) => {
    const hash = `#section-${number}`;
    if (window.location.hash !== hash) window.history.pushState(null, '', hash);
    openSection(number);
  };

  const diagram = window.Study.createDiagram({ title: data.title, language: data.language, openSection: goToSection });
  const lesson = window.Study.createLesson({ speechTag: data.speechTag, total: sections.length });

  const chooseTab = (tab) => {
    openView(tab.dataset.view);
    window.history.replaceState(null, '', `#${tab.dataset.view}`);
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => chooseTab(tab));
    tab.addEventListener('keydown', (event) => {
      const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[(next + tabs.length) % tabs.length];
      target.focus();
      chooseTab(target);
    });
  });
  contents.addEventListener('click', (event) => {
    const link = event.target.closest('a');
    if (!link) return;
    event.preventDefault();
    goToSection(Number(link.hash.replace('#section-', '')));
  });
  window.addEventListener('popstate', followHash);
  byId('print').addEventListener('click', () => window.print());
  byId('contents').open = window.matchMedia('(min-width: 900px)').matches;

  // ---- Questions ----
  const showCheck = () => {
    const total = sections.reduce((sum, section) => sum + (isPending(section) ? 0 : section.question_count), 0);
    byId('check').hidden = total === 0;
    const facts = [quiz.answered ? t('checkSome', { total, answered: quiz.answered, correct: quiz.correct }) : t('checkNone', { total })];
    if (sections.some(isPending)) facts.push(t('checkPartial'));
    byId('check-facts').textContent = facts.join('. ');
    byId('check-retry').hidden = !quiz.answered || quiz.correct >= total;
  };

  const showAll = () => {
    byId('views').hidden = false;
    showNotes();
    showCheck();
    diagram.setSections(sections);
    lesson.setSections(sections);
  };

  // ---- Writing the summary, one section per request ----
  const progress = byId('generation');
  const failed = byId('generation-failed');
  const showProgress = (detail) => {
    const ready = sections.filter((section) => !isPending(section)).length;
    const total = sections.length;
    const next = sections.find(isPending);
    progress.hidden = false;
    progress.classList.toggle('is-done', !next);
    failed.hidden = true;
    byId('generation-title').textContent = next ? t('progress', { ready, total }) : t('progressDone', { total });
    byId('generation-detail').textContent = detail || (next ? t(ready ? 'progressNow' : 'progressFirst', { title: next.title }) : '');
    byId('generation-bar').setAttribute('aria-valuemax', total);
    byId('generation-bar').setAttribute('aria-valuenow', ready);
    byId('generation-bar').firstElementChild.style.width = `${(ready / total) * 100}%`;
  };
  const showFailure = (message) => {
    byId('generation-detail').textContent = '';
    byId('generation-error').textContent = `${t('progressFailed', { number: sections.find(isPending).number })} ${message}`;
    failed.hidden = false;
    progress.classList.remove('is-busy');
  };

  // Sections written by a request this page did not wait for (another tab, or before a
  // reload) are only on the server, so read them from a fresh copy of the page.
  const refresh = async () => {
    try {
      const page = new DOMParser().parseFromString(await (await fetch(window.location.pathname)).text(), 'text/html');
      JSON.parse(page.getElementById('study-data').textContent).sections.forEach((fresh, index) => {
        if (sections[index] && isPending(sections[index])) sections[index] = fresh;
      });
      showAll();
    } catch (error) { /* offline: the caller sees that sections are still missing */ }
  };

  // An overloaded AI often answers again within a minute. The page waits this many seconds in
  // all; after that, sections the AI cannot write use the document's own sentences.
  let patience = 240;
  let stopWaiting = () => {};
  const skip = byId('generation-skip');
  const waitForAi = async (seconds) => {
    patience -= seconds;
    showProgress(t('progressBusy', { seconds }));
    skip.hidden = false;
    await Promise.race([wait(seconds * 1000), new Promise((resolve) => { stopWaiting = resolve; })]);
    skip.hidden = true;
  };
  const focusProgress = () => {
    byId('generation-title').tabIndex = -1;
    byId('generation-title').focus();
  };
  skip.addEventListener('click', () => {
    patience = 0;
    stopWaiting();
    focusProgress();
  });

  const write = async () => {
    showProgress();
    progress.classList.add('is-busy');
    let mistakes = 0;
    let waits = 0;
    while (sections.some(isPending)) {
      let result;
      try {
        result = await post(data.generateUrl, { patient: patience > 0 });
        mistakes = 0;
      } catch (error) {
        mistakes += 1;
        if (mistakes > 1) { showFailure(error.message); return; }
        await wait(2000);
        continue;
      }
      if (result.busy) {
        waits = 0;
        await waitForAi(result.busy);
        showProgress();
        continue;
      }
      if (result.section) {
        sections[sections.findIndex((section) => section.number === result.section.number)] = result.section;
        waits = 0;
        showAll();
      } else {
        waits += 1;
        // An unfinished request gives up its section after three minutes.
        if (waits > 40) { showFailure(''); return; }
        if (result.remaining > 0) { showProgress(t('progressWaiting')); await wait(5000); }
      }
      if (!result.section || result.remaining === 0) await refresh();
      showProgress();
    }
    progress.classList.remove('is-busy');
  };
  byId('generation-retry').addEventListener('click', () => {
    focusProgress();
    write();
  });

  showAll();
  followHash();
  if (sections.some(isPending)) write();
})();
