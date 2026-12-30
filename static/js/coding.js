// The exercise page: language of the exercise, code editor, Run and Submit, and the help that follows.
// judge.js runs the programs; the server compares what they print and keeps every submission.
(() => {
  const config = JSON.parse(document.getElementById('config').textContent);
  const { text, languages } = config;
  const form = document.getElementById('program');
  const picker = form.elements.language;
  const ownInput = document.getElementById('own-input');
  const output = document.getElementById('run-output');

  // A browser can refuse to store anything; then drafts last as long as the page.
  const store = {
    get(name) { try { return localStorage.getItem(`trellis-${name}`); } catch { return null; } },
    set(name, value) { try { localStorage.setItem(`trellis-${name}`, value); } catch { /* not kept */ } },
    remove(name) { try { localStorage.removeItem(`trellis-${name}`); } catch { /* nothing there */ } },
  };
  const element = (tag, content, properties = {}) => {
    const item = Object.assign(document.createElement(tag), properties);
    item.append(...[content].flat());
    return item;
  };
  const fill = (template, values) => template.replace(/\{(\w+)\}/g, (_match, name) => values[name]);

  // ---- Language of the exercise ----

  const statementButtons = document.querySelectorAll('[data-statement-language]');
  statementButtons.forEach((button) => button.addEventListener('click', () => {
    document.cookie = `trellis_statement=${button.lang}; path=/; max-age=31536000; samesite=lax`;
    document.querySelectorAll('[data-statement]').forEach((item) => { item.hidden = item.lang !== button.lang; });
    statementButtons.forEach((item) => item.setAttribute('aria-pressed', item === button));
    document.title = `${document.querySelector(`h1[lang="${button.lang}"]`).textContent} | Trellis`;
  }));

  document.querySelectorAll('[data-copy]').forEach((button) => {
    if (!navigator.clipboard) return;
    const label = button.textContent;
    button.hidden = false;
    button.addEventListener('click', async () => {
      await navigator.clipboard.writeText(button.closest('figure').querySelector('pre').textContent);
      button.textContent = text.copied;
      setTimeout(() => { button.textContent = label; }, 1500);
    });
  });

  // ---- Problem and history tabs ----

  const tabs = [...document.querySelectorAll('.ide-tabs [role="tab"]')];
  const select = (tab) => tabs.forEach((item) => {
    const selected = item === tab;
    item.setAttribute('aria-selected', selected);
    item.tabIndex = selected ? 0 : -1;
    document.getElementById(item.getAttribute('aria-controls')).hidden = !selected;
  });
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const other = tabs[1 - index];
      select(other);
      other.focus();
    });
  });
  select(tabs[0]);

  // ---- Editor ----

  const editor = CodeMirror.fromTextArea(form.elements.source, {
    lineNumbers: true, indentUnit: 4, matchBrackets: true, autoCloseBrackets: true,
  });
  const keys = {
    Tab: (cm) => (cm.somethingSelected() ? cm.indentSelection('add') : cm.execCommand('insertSoftTab')),
    'Shift-Tab': 'indentLess',
    'Ctrl-/': 'toggleComment',
    'Cmd-/': 'toggleComment',
    // Lets keyboard users leave the editor: Esc, then Tab moves on.
    Esc: (cm) => cm.setOption('extraKeys', { Tab: false, 'Shift-Tab': false }),
  };
  editor.setOption('extraKeys', keys);
  editor.on('blur', () => editor.setOption('extraKeys', keys));
  editor.getInputField().setAttribute('aria-label', form.querySelector('label[for="source"]').textContent);

  const judge = new Judge(config.judge);
  const prepared = new Set();
  // Every account has its own drafts, because learners share computers.
  const draft = (account = config.account) => ['draft', account, config.id, picker.value].filter(Boolean).join('-');
  // What was written before logging in moves to the account, unless it has a draft already.
  const adoptDraft = () => {
    const written = config.account && store.get(draft()) === null && store.get(draft(null));
    if (!written) return;
    store.set(draft(), written);
    store.remove(draft(null));
  };
  const open = () => {
    const language = languages[picker.value];
    adoptDraft();
    editor.setOption('mode', language.mode);
    editor.setValue(store.get(draft()) ?? config.programs[picker.value] ?? language.template);
    editor.clearHistory();
    document.getElementById('time-limit').textContent = `${language.seconds} s`;
    const wideNumbers = document.getElementById('wide-numbers');
    if (wideNumbers) wideNumbers.hidden = !['c', 'cpp'].includes(picker.value);
  };
  picker.addEventListener('change', () => { store.set('language', picker.value); open(); });
  editor.on('change', (_editor, change) => {
    if (change.origin === 'setValue') return;
    store.set(draft(), editor.getValue());
    // The learner is at work, so get ready to run it. Once is enough: Run tries again.
    if (!prepared.has(picker.value)) judge.prepare(picker.value);
    prepared.add(picker.value);
  });
  document.getElementById('start-over').addEventListener('click', () => {
    editor.replaceRange(languages[picker.value].template, { line: 0, ch: 0 }, { line: editor.lineCount() });
    editor.focus();
  });
  picker.value = config.open?.language ?? [store.get('language'), config.latest, 'python'].find((code) => code in languages);
  if (config.open) store.set(draft(), config.open.source);
  open();

  // ---- Run and Submit ----

  const say = (...content) => { output.hidden = false; output.replaceChildren(...content); };
  const buttons = [document.getElementById('run'), document.getElementById('submit')];
  const ready = new Set();

  const run = async (inputs) => {
    const code = picker.value;
    const { name, download, seconds } = languages[code];
    const result = await judge.run({ language: code, source: editor.getValue(), inputs, seconds }, (step, value) => {
      if (step === 'compiling') say(element('p', text.compiling));
      else if (step === 'running') say(element('p', fill(text.running, { number: value, total: inputs.length })));
      else if (download && !ready.has(code)) {
        const part = value ? ` ${Math.round(100 * value)}%` : '';
        say(element('p', fill(text.loading, { language: name, size: download }) + part));
      }
    }).catch((error) => {
      console.error(error);
      throw new Error(fill(text.noTool, { language: name }));
    });
    ready.add(code);
    return result;
  };

  const work = async (task) => {
    if (buttons[0].disabled) return;
    if (!editor.getValue().trim()) { say(element('p', text.empty)); return; }
    buttons.forEach((button) => { button.disabled = true; });
    document.getElementById('result').hidden = true;
    try {
      await task();
    } catch (error) {
      say(element('p', error.message));
    }
    buttons.forEach((button) => { button.disabled = false; });
  };

  // The same comparison as in judging.py.
  const words = (printed) => JSON.stringify(
    printed.split('\n').filter((line) => line.trim()).map((line) => line.trim().split(/\s+/)),
  );

  const describe = (result, sample, title) => {
    const right = result.status === 'ok' && sample && words(result.output) === words(sample[1]);
    const verdict = right ? '✓' : `✗ ${text.verdicts[result.status === 'ok' ? 'wrong' : result.status]}`;
    const time = result.time == null ? '' : ` · ${Math.round(result.time)} ms`;
    const rows = [
      sample && [text.input, sample[0]],
      sample && [text.expected, sample[1]],
      result.status !== 'skipped' && [text.printed, result.output || text.nothing],
      result.error && [text.verdicts[result.status], result.error],
      result.log && [text.log, result.log],
    ].filter(Boolean);
    return element('section', [
      element('h3', `${title}: ${!sample && result.status === 'ok' ? text.verdicts.ok : verdict}${time}`, {
        className: right || (!sample && result.status === 'ok') ? 'is-right' : 'is-wrong',
      }),
      element('table', rows.map(([label, value]) => element('tr', [
        element('th', label, { scope: 'row' }), element('td', element('pre', value.slice(0, 5000))),
      ])), { className: 'ide-compare' }),
    ]);
  };

  document.getElementById('run').addEventListener('click', () => work(async () => {
    const own = ownInput.value.trim() ? [ownInput.value] : [];
    const { errors, cases } = await run([...config.samples.map(([input]) => input), ...own]);
    if (errors) {
      say(element('p', element('strong', text.compileError)), element('pre', errors));
    } else {
      const right = config.samples.every(([, expected], index) => (
        cases[index].status === 'ok' && words(cases[index].output) === words(expected)
      ));
      say(
        element('p', element('strong', right ? `✓ ${text.samplesPass}` : `✗ ${text.samplesFail}`)),
        ...cases.map((result, index) => describe(
          result, config.samples[index],
          index < config.samples.length ? `${text.example} ${index + 1}` : text.ownInput,
        )),
      );
    }
    output.scrollIntoView({ block: 'nearest' });
  }));

  // Only the complete output of a program that ended by itself can be right.
  const brief = ({ errors, cases }) => (errors ? { errors } : {
    cases: cases.map((item) => ({
      ...item, log: item.log?.slice(0, 2000), output: item.status === 'ok' ? item.output : item.output?.slice(0, 2000),
    })),
  });

  // Sends a form and shows the parts of the page that the server sends back.
  const send = async (url, body) => {
    const response = await fetch(url, { method: 'POST', body }).catch(() => null);
    if (!response?.ok) throw new Error(text.notSaved);
    const answer = new DOMParser().parseFromString(await response.text(), 'text/html');
    answer.querySelectorAll('[data-part]').forEach((part) => {
      const old = document.getElementById(part.id);
      // The history stays behind its tab.
      part.hidden = part.id === 'history' && old.hidden;
      old.replaceWith(part);
      window.showLocalTimes(part);
    });
  };

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    work(async () => {
      const body = new FormData(form);
      body.set('source', editor.getValue());
      if (config.hidden) {
        body.set('results', JSON.stringify(brief(await run([...config.samples.map(([input]) => input), ...config.hidden]))));
      }
      say(element('p', text.saving));
      await send(form.action, body);
      output.hidden = true;
      const result = document.getElementById('result');
      result.focus({ preventScroll: true });
      result.scrollIntoView({ block: 'nearest' });
    });
  });

  document.addEventListener('submit', async (event) => {
    if (!event.target.matches('form[data-help]')) return;
    event.preventDefault();
    const button = event.target.querySelector('button[type="submit"]');
    const label = button.textContent;
    button.disabled = true;
    button.textContent = text.waiting;
    try {
      await send(event.target.action, new FormData(event.target));
      document.getElementById('help').scrollIntoView({ block: 'nearest' });
    } catch (error) {
      button.disabled = false;
      button.textContent = label;
      event.target.querySelector('[role="alert"]')?.remove();
      event.target.append(element('p', error.message, { role: 'alert' }));
    }
  });

  // ---- Draggable divider ----

  const split = document.querySelector('.ide-split');
  const splitter = document.querySelector('.ide-splitter');
  let percent = 42;
  const setPercent = (value) => {
    percent = Math.min(70, Math.max(25, value));
    split.style.setProperty('--ide-left', `${percent}%`);
    splitter.setAttribute('aria-valuenow', Math.round(percent));
  };
  const keepPercent = () => store.set('coding-split', percent);
  setPercent(Number(store.get('coding-split')) || 42);
  splitter.addEventListener('pointerdown', (event) => {
    event.preventDefault();
    splitter.setPointerCapture(event.pointerId);
    splitter.classList.add('is-dragging');
  });
  splitter.addEventListener('pointermove', (event) => {
    if (!splitter.hasPointerCapture(event.pointerId)) return;
    const box = split.getBoundingClientRect();
    setPercent(((event.clientX - box.left) / box.width) * 100);
  });
  splitter.addEventListener('lostpointercapture', () => {
    splitter.classList.remove('is-dragging');
    keepPercent();
  });
  splitter.addEventListener('keydown', (event) => {
    const step = { ArrowLeft: -3, ArrowRight: 3 }[event.key];
    if (!step) return;
    event.preventDefault();
    setPercent(percent + step);
    keepPercent();
  });
})();
