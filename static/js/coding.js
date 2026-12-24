// Coding exercise page: code editor, Run/Submit and the draggable divider.
// Without this script the page still works, with a plain textarea.

// Python in a worker. Resolves to {testId: rawJson}, or rejects when Python cannot start.
class PythonRunner {
  static CASE_TIMEOUT = 5000;
  static LOAD_TIMEOUT = 60000;

  constructor(config) {
    this.config = config;
    this.runs = 0;
  }

  load() {
    this.ready ??= new Promise((resolve, reject) => {
      const fail = (error) => {
        clearTimeout(timer);
        this.stop();
        reject(error);
      };
      const timer = setTimeout(() => fail(new Error('timeout')), PythonRunner.LOAD_TIMEOUT);
      this.worker = new Worker(this.config.workerUrl, { type: 'module' });
      this.worker.onerror = fail;
      this.worker.onmessage = ({ data }) => {
        if (data.type !== 'ready') { fail(new Error(data.message)); return; }
        clearTimeout(timer);
        resolve();
      };
      this.worker.postMessage({ type: 'load', url: this.config.pythonUrl });
    });
    return this.ready;
  }

  stop() {
    this.worker?.terminate();
    this.worker = null;
    this.ready = null;
  }

  async run(source, cases) {
    await this.load();
    const run = ++this.runs;
    const outcomes = {};
    return new Promise((resolve) => {
      let timer;
      const waitForNext = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          const stuck = cases.find((item) => !(item.id in outcomes));
          if (stuck) outcomes[stuck.id] = '{"kind": "timeout"}';
          this.stop();
          resolve(outcomes);
        }, PythonRunner.CASE_TIMEOUT);
      };
      this.worker.onmessage = ({ data }) => {
        if (data.run !== run) return;
        if (data.type === 'case') { outcomes[data.id] = data.outcome; waitForNext(); return; }
        clearTimeout(timer);
        resolve(outcomes);
      };
      waitForNext();
      this.worker.postMessage({
        run,
        source,
        cases: cases.map((item) => ({
          id: item.id,
          function: item.function,
          args: JSON.stringify(item.args),
          expected: JSON.stringify(item.expected),
        })),
      });
    });
  }
}

function runAndSubmit(textarea, editor) {
  const read = (id) => JSON.parse(document.getElementById(id)?.textContent || '{}');
  const config = read('run-config');
  const text = read('run-strings');
  const form = document.querySelector('[data-code-form]');
  const runButton = document.getElementById('run-code');
  const output = document.getElementById('run-output');

  const setBusy = (target, label) => {
    target.setAttribute('aria-busy', 'true');
    target.querySelectorAll('button').forEach((button) => { button.disabled = true; });
    if (label) target.querySelector('button[type="submit"]').textContent = label;
  };
  document.querySelectorAll('form[data-busy]:not([data-code-form])').forEach((item) => {
    item.addEventListener('submit', () => setBusy(item, text.submitting));
  });
  if (!form || !config.cases) return;

  const python = 'Worker' in window ? new PythonRunner(config) : null;
  const say = (message) => {
    output.hidden = false;
    output.replaceChildren(Object.assign(document.createElement('p'), { textContent: message }));
  };
  // Start the download as soon as the learner begins working, not on every page view.
  const warmUp = () => python?.load().catch(() => {});
  (editor || textarea).on?.('focus', warmUp);
  textarea.addEventListener('focus', warmUp, { once: true });

  const execute = async (cases) => {
    if (!python) throw new Error('no worker');
    say(text.loading);
    await python.load();
    say(text.running);
    return python.run(textarea.value, cases);
  };

  const report = (item, raw) => {
    const outcome = JSON.parse(raw);
    const lines = [];
    const rows = [[text.input, item.input], [text.expected, item.output]];
    if (outcome.kind === 'ok') {
      lines.push(outcome.matches ? `✓ ${text.exampleOk}` : `✗ ${text.exampleWrong}`);
      rows.push([text.result, outcome.shown]);
    } else if (outcome.kind === 'timeout') lines.push(`✗ ${text.timeout}`);
    else if (outcome.kind === 'missing_function') lines.push(`✗ ${text.missing} ${item.function}`);
    else lines.push(`✗ ${outcome.error_type || 'SyntaxError'}: ${outcome.message}`);

    say(lines.join(' '));
    const table = document.createElement('table');
    table.className = 'ide-tests';
    rows.forEach(([label, value]) => {
      const row = table.insertRow();
      row.append(Object.assign(document.createElement('th'), { scope: 'row', textContent: label }));
      const code = Object.assign(document.createElement('code'), { textContent: value });
      row.insertCell().append(code);
    });
    output.append(table);
    if (outcome.printed) {
      output.append(
        Object.assign(document.createElement('p'), { textContent: `${text.printed}:` }),
        Object.assign(document.createElement('pre'), { textContent: outcome.printed }),
      );
    }
    output.scrollIntoView({ block: 'nearest' });
  };

  const { example } = config;
  if (python && example) {
    runButton.hidden = false;
    runButton.addEventListener('click', async () => {
      runButton.disabled = true;
      try {
        const outcomes = await execute([example]);
        report(example, outcomes[example.id]);
      } catch (error) {
        say(text.unavailable);
      }
      runButton.disabled = false;
    });
  }

  form.addEventListener('submit', async (event) => {
    if (!config.gradeInBrowser || !textarea.value.trim()) { setBusy(form, text.submitting); return; }
    event.preventDefault();
    if (form.getAttribute('aria-busy')) return;
    setBusy(form, text.submitting);
    let results = '';
    try {
      const outcomes = await execute(config.cases);
      results = `{${Object.entries(outcomes).map(([id, raw]) => `${JSON.stringify(id)}: ${raw}`).join(', ')}}`;
    } catch (error) { /* Saved without a verdict; the server says so. */ }
    form.elements.browser_results.value = results;
    form.submit();
  });
}

// The server only knows UTC.
function localTimes() {
  const format = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: 'short', timeStyle: 'medium' });
  document.querySelectorAll('time[data-local]').forEach((item) => {
    item.textContent = format.format(new Date(item.dateTime));
  });
}

// Without this script the submissions simply follow the problem.
function problemTabs() {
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
      const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const next = tabs[(index + step + tabs.length) % tabs.length];
      select(next);
      next.focus();
    });
  });
  if (tabs.length) select(tabs[0]);
}

(() => {
  const textarea = document.querySelector('textarea[name="source_code"]');
  let editor;
  if (textarea && window.CodeMirror) {
    const label = document.querySelector(`label[for="${textarea.id}"]`);
    editor = CodeMirror.fromTextArea(textarea, {
      mode: 'python',
      lineNumbers: true,
      indentUnit: 4,
      matchBrackets: true,
      autoCloseBrackets: true,
      extraKeys: {},
    });
    const tabIndents = {
      Tab: (cm) => (cm.somethingSelected() ? cm.indentSelection('add') : cm.execCommand('insertSoftTab')),
      'Shift-Tab': 'indentLess',
      'Ctrl-/': 'toggleComment',
      'Cmd-/': 'toggleComment',
      // Lets keyboard users leave the editor: Esc, then Tab moves focus on.
      Esc: (cm) => cm.setOption('extraKeys', { Tab: false, 'Shift-Tab': false }),
    };
    editor.setOption('extraKeys', tabIndents);
    editor.on('blur', () => editor.setOption('extraKeys', tabIndents));
    editor.on('change', () => editor.save());

    // The textarea is hidden now: a `required` hidden control would block
    // submitting with no visible message, so the server reports it instead.
    textarea.required = false;
    const input = editor.getInputField();
    if (label) input.setAttribute('aria-label', label.textContent.trim());
    if (textarea.getAttribute('aria-invalid')) {
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-describedby', textarea.getAttribute('aria-describedby'));
    }
    document.querySelectorAll(`label[for="${textarea.id}"], a[href="#${textarea.id}"]`).forEach((element) => {
      element.addEventListener('click', (event) => {
        event.preventDefault();
        editor.focus();
      });
    });
    const help = document.getElementById('ide-editor-help');
    if (help) {
      help.hidden = false;
      editor.getWrapperElement().after(help);
    }
  }

  runAndSubmit(textarea, editor);
  localTimes();
  problemTabs();
  document.querySelector('[data-error-summary]')?.focus();

  const split = document.querySelector('.ide-split');
  const splitter = document.querySelector('.ide-splitter');
  if (!split || !splitter) return;
  const KEY = 'trellis-coding-split';
  const MIN = 25;
  const MAX = 70;
  let percent = 42;
  const setPercent = (value) => {
    percent = Math.min(MAX, Math.max(MIN, value));
    split.style.setProperty('--ide-left', `${percent}%`);
    splitter.setAttribute('aria-valuenow', Math.round(percent));
  };
  const save = () => {
    try { localStorage.setItem(KEY, String(percent)); } catch (error) { /* storage blocked */ }
  };
  try { setPercent(Number(localStorage.getItem(KEY)) || 42); } catch (error) { setPercent(42); }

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
    save();
  });
  splitter.addEventListener('keydown', (event) => {
    const step = { ArrowLeft: -3, ArrowRight: 3 }[event.key];
    if (!step) return;
    event.preventDefault();
    setPercent(percent + step);
    save();
  });
})();
