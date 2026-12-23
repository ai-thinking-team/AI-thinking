// Split workspace on the Coding exercise page: code editor and draggable divider.
// Without this script the page still works, with a plain textarea.
(() => {
  const textarea = document.querySelector('textarea[name$="source_code"]');
  if (textarea && window.CodeMirror) {
    const label = document.querySelector(`label[for="${textarea.id}"]`);
    const editor = CodeMirror.fromTextArea(textarea, {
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
