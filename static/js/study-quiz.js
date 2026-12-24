// Question player: one question at a time, feedback after each answer, then a result per section.
(() => {
  const { readJson, t, h, icon, post } = window.Study;
  const data = readJson('quiz-data');
  const root = document.getElementById('quiz');
  const live = document.getElementById('quiz-live');
  const contentLanguage = document.querySelector('.st-sources').lang;
  const { questions } = data;
  const only = new URLSearchParams(window.location.search).get('section'); // Questions of one section.
  const results = new Map(); // question id → 'correct' | 'partly' | 'wrong'
  const ICONS = { correct: 'check', partly: 'partly', wrong: 'wrong', self_check: 'compare' };
  const TITLES = { correct: 'correct', partly: 'partly', wrong: 'wrong', self_check: 'selfCheck' };
  const PASS = 0.8;
  const sectionTitle = (number) => data.sections.find((section) => section.number === number)?.title || '';
  const readUrl = (number) => `${data.documentUrl}#section-${number}`;
  const text = (tag, value, props = {}) => h(tag, { ...props, text: value, lang: contentLanguage });

  const show = (element, focus) => {
    root.replaceChildren(element);
    if (!focus) return;
    window.scrollTo(0, 0);
    element.querySelector('[data-focus]')?.focus({ preventScroll: true });
  };

  // ---- One question ----
  const ask = (index, focus = true) => {
    const question = questions[index];
    const isChoice = question.type === 'choice';
    let busy = false;
    let answered = false;

    const error = h('div', { class: 'st-answer-error', role: 'alert' });
    const feedback = h('div', { class: 'st-feedback-slot' });
    const next = h('button', {
      type: 'button', text: t(index + 1 < questions.length ? 'next' : 'finish'), onclick: () => goOn(),
    });
    const goOn = () => { if (index + 1 < questions.length) ask(index + 1); else finish(); };

    // `retry` repeats the request that failed; nothing the learner entered is lost.
    const send = async (body, retry) => {
      if (busy) return null;
      busy = true;
      error.replaceChildren();
      card.setAttribute('aria-busy', 'true');
      live.textContent = t('checking');
      try {
        return await post(data.answerUrl, { question: question.id, ...body });
      } catch (problem) {
        const again = h('button', { type: 'button', text: t('tryAgain'), onclick: () => retry() });
        error.replaceChildren(h('p', { text: `${t('failed')} ${problem.message}` }), again);
        again.focus();
        return null;
      } finally {
        busy = false;
        card.removeAttribute('aria-busy');
        live.textContent = '';
      }
    };

    const explain = (reply) => {
      const points = reply.key_points || [];
      // Some model answers are just the key points in a row: show those once.
      const repeated = points.length > 0 && points.every((point) => reply.reference.includes(point));
      const showReference = reply.reference && !(repeated && points.length > 1);
      return [
        reply.explanation && text('p', reply.explanation),
        showReference && h('div', { class: 'st-feedback-part' }, h('h3', { text: t(isChoice ? 'rightChoice' : 'reference') }), text('p', reply.reference)),
        points.length > 0 && !(repeated && points.length === 1) && h('div', { class: 'st-feedback-part' }, h('h3', { text: t('keyPoints') }),
          h('ul', { lang: contentLanguage }, points.map((point) => h('li', { text: point })))),
      ];
    };
    const showFeedback = (result, reply, extra) => {
      const heading = h('h2', { tabindex: '-1' }, icon(ICONS[result]), t(TITLES[result]));
      feedback.replaceChildren(h('section', { class: `st-feedback is-${result}` }, heading, extra?.before, ...explain(reply), extra?.after));
      heading.focus({ preventScroll: true });
      feedback.scrollIntoView({ block: 'nearest' });
    };
    const settle = (result, reply) => {
      results.set(question.id, result);
      showFeedback(result, reply, {
        after: h('div', { class: 'st-feedback-actions' }, next,
          result !== 'correct' && h('a', { href: readUrl(question.section), class: 'st-secondary-link', text: t('readAgain') })),
      });
    };
    const selfCheck = (reply) => {
      const rate = async (rating) => {
        const verdict = await send({ self_rating: rating }, () => rate(rating));
        if (verdict) settle(verdict.result, reply);
      };
      showFeedback('self_check', reply, {
        before: h('p', { text: t('selfCheckHelp') }),
        after: h('div', { class: 'st-feedback-actions' },
          h('button', { type: 'button', onclick: () => rate('correct') }, icon('check'), t('gotIt')),
          h('button', { type: 'button', class: 'st-not-yet', onclick: () => rate('wrong') }, icon('wrong'), t('notYet'))),
      });
    };

    // ---- Ways to answer ----
    const choices = question.choices.map((choice, position) => h('button', { type: 'button', class: 'st-choice', onclick: () => choose(position) },
      h('span', { class: 'st-choice-key', 'aria-hidden': 'true', text: position + 1 }), text('span', choice), h('span', { class: 'st-choice-mark' })));
    const mark = (button, name, label) => {
      button.classList.add(`is-${name}`);
      button.lastElementChild.replaceChildren(icon(ICONS[name]), label);
    };
    const choose = async (position) => {
      if (busy || answered) return;
      choices.forEach((button, i) => button.classList.toggle('is-chosen', i === position));
      const reply = await send({ answer: question.choices[position] }, () => choose(position));
      if (!reply) return;
      answered = true;
      choices.forEach((button) => { button.disabled = true; });
      const right = reply.result === 'correct' ? position : question.choices.indexOf(reply.reference);
      if (right >= 0) mark(choices[right], 'correct', t('rightChoice'));
      if (right !== position) mark(choices[position], 'wrong', t('yourAnswer'));
      // The right choice is already marked above, so the panel does not repeat it.
      settle(reply.result, right >= 0 ? { ...reply, reference: '' } : reply);
    };

    const box = h('textarea', { id: 'answer', rows: '4', lang: contentLanguage, 'aria-describedby': 'answer-hint' });
    const submit = h('button', { type: 'submit', text: t('submit') });
    const sendText = async () => {
      if (busy || answered) return;
      if (!box.value.trim()) {
        error.replaceChildren(h('p', { text: t('empty') }));
        box.focus();
        return;
      }
      const reply = await send({ answer: box.value.trim() }, sendText);
      if (!reply) return;
      answered = true;
      box.readOnly = true;
      submit.hidden = true;
      if (reply.result === 'self_check') selfCheck(reply); else settle(reply.result, reply);
    };
    box.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); sendText(); }
    });

    const card = h('article', { class: 'st-question' },
      h('p', { class: 'st-question-section' }, text('span', `${question.section}. ${sectionTitle(question.section)}`)),
      text('h2', question.prompt, { id: 'prompt', tabindex: '-1', 'data-focus': true }),
      isChoice
        ? [h('div', { class: 'st-choices', role: 'group', 'aria-labelledby': 'prompt' }, choices),
          h('p', { class: 'st-help st-key-help', text: t('choiceKeys', { first: 1, last: choices.length }) })]
        : h('form', { class: 'st-short', novalidate: true, onsubmit: (event) => { event.preventDefault(); sendText(); } },
          h('label', { for: 'answer', text: t('yourAnswer') }), box, h('p', { class: 'st-help', id: 'answer-hint', text: t('shortHint') }), submit),
      error,
      feedback);

    onKey = (event) => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || event.target.closest('textarea, input, select')) return;
      if (isChoice && !answered && choices[Number(event.key) - 1]) { event.preventDefault(); choose(Number(event.key) - 1); }
      // Enter moves on from the feedback without reaching for the button.
      if (event.key === 'Enter' && next.isConnected && !event.target.closest('a, button')) { event.preventDefault(); goOn(); }
    };
    const done = index / questions.length;
    show(h('div', {},
      h('div', { class: 'st-quiz-top' },
        h('p', { text: t('position', { number: index + 1, total: questions.length }) }),
        h('div', { class: 'st-bar', 'aria-hidden': 'true' }, h('span', { style: `width: ${done * 100}%` }))),
      index === 0 && h('p', { class: 'st-memory', text: t('fromMemory') }),
      card), focus);
  };

  // ---- Result ----
  const finish = () => {
    onKey = null;
    const count = (list, result) => list.filter((question) => results.get(question.id) === result).length;
    const score = (list) => {
      const values = { correct: count(list, 'correct'), partly: count(list, 'partly'), total: list.length };
      return t(values.partly ? 'scorePartly' : 'score', values);
    };
    const rows = data.sections
      .map((section) => ({ ...section, questions: questions.filter((question) => question.section === section.number) }))
      .filter((section) => section.questions.length)
      .map((section) => ({ ...section, share: count(section.questions, 'correct') / section.questions.length }))
      .map((section) => ({ ...section, weak: section.share < PASS }))
      .sort((a, b) => (b.weak - a.weak) || (a.weak ? a.share - b.share : 0) || a.number - b.number);
    const missed = questions.length - count(questions, 'correct');
    const weak = rows.some((row) => row.weak);

    show(h('section', { class: 'st-result' },
      h('h2', { tabindex: '-1', 'data-focus': true }, `${t('result')}: ${score(questions)}`),
      h('p', { text: t(weak ? 'someWeak' : 'allRight') }),
      h('h3', { text: t('bySection') }),
      h('ol', { class: 'st-result-list' }, rows.map((row) => h('li', { class: row.weak ? 'is-weak' : 'is-solid' },
        h('span', { class: 'st-result-state' }, icon(row.weak ? 'read' : 'check'), t(row.weak ? 'weak' : 'solid')),
        text('strong', `${row.number}. ${row.title}`),
        h('span', { class: 'st-result-score', text: score(row.questions) }),
        row.weak && h('a', { href: readUrl(row.number), text: t('readAgain') })))),
      h('div', { class: 'st-feedback-actions' },
        missed > 0 && h('a', { class: 'button-link', href: data.retryUrl + (only ? `&section=${only}` : ''), text: t('retryWrong') }),
        h('a', { class: missed > 0 ? 'st-secondary-link' : 'button-link', href: data.documentUrl, text: t('backToSummary') }))), true);
  };

  let onKey = null;
  document.addEventListener('keydown', (event) => onKey?.(event));

  if (questions.length) { ask(0, false); return; }
  const retrying = new URLSearchParams(window.location.search).has('retry');
  show(h('section', { class: 'st-result' },
    h('h2', { text: t(retrying ? 'nothingLeftTitle' : 'noQuestionsTitle') }),
    h('p', { text: t(retrying ? 'nothingLeft' : 'noQuestions') }),
    h('div', { class: 'st-feedback-actions' },
      h('a', { class: 'button-link', href: data.documentUrl, text: t('backToSummary') }),
      retrying && h('a', { class: 'st-secondary-link', href: window.location.pathname, text: t('answerAll') }))), false);
})();
