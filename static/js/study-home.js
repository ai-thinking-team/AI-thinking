// Upload area: drag and drop, the list of chosen files, and size checks before uploading.
// Without this script the plain file input still works and the server checks everything.
(() => {
  const { t, h } = window.Study;
  const form = document.getElementById('upload-form');
  const area = document.getElementById('drop-area');
  const input = document.getElementById('id_files');
  const list = document.getElementById('chosen-files');
  const error = document.getElementById('files-error');
  const submit = document.getElementById('upload-submit');
  const { maxFiles, maxFileMb, maxTotalMb, accepted } = form.dataset;
  const types = accepted.split(',').map((type) => type.trim().toLowerCase()).filter(Boolean);
  const MB = 1024 * 1024;
  form.classList.add('is-enhanced');

  const problem = (files) => {
    if (!files.length) return t('noFile');
    if (files.length > Number(maxFiles)) return t('tooMany', { max: maxFiles });
    const wrong = files.find((file) => !types.some((type) => file.name.toLowerCase().endsWith(type)));
    if (wrong) return t('wrongType', { name: wrong.name, types: types.join(', ') });
    const big = files.find((file) => file.size > maxFileMb * MB);
    if (big) return t('tooBig', { name: big.name, max: maxFileMb });
    if (files.reduce((sum, file) => sum + file.size, 0) > maxTotalMb * MB) return t('tooBigTogether', { max: maxTotalMb });
    return '';
  };
  const size = (bytes) => (bytes >= MB ? `${(bytes / MB).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

  const show = () => {
    const files = [...input.files];
    list.hidden = !files.length;
    list.replaceChildren(...files.map((file) => h('li', {}, h('span', { text: file.name }), h('small', { text: size(file.size) }))));
    error.textContent = files.length ? problem(files) : '';
    area.classList.toggle('has-error', Boolean(error.textContent));
    return error.textContent;
  };
  input.addEventListener('change', show);

  // Counts nested dragenter/dragleave pairs, so moving over a child does not end the highlight.
  let depth = 0;
  const highlight = (change) => {
    depth = change ? Math.max(0, depth + change) : 0;
    area.classList.toggle('is-over', depth > 0);
  };
  area.addEventListener('dragenter', (event) => { event.preventDefault(); highlight(1); });
  area.addEventListener('dragleave', () => highlight(-1));
  area.addEventListener('dragover', (event) => event.preventDefault());
  area.addEventListener('drop', (event) => {
    event.preventDefault();
    highlight(0);
    if (!event.dataTransfer.files.length) return;
    input.files = event.dataTransfer.files;
    show();
  });

  const label = submit.textContent;
  form.addEventListener('submit', (event) => {
    error.textContent = problem([...input.files]);
    if (error.textContent) {
      event.preventDefault();
      area.classList.add('has-error');
      input.focus();
      return;
    }
    submit.disabled = true;
    submit.textContent = t('uploading');
    form.setAttribute('aria-busy', 'true');
  });
  // The browser may restore the page as it was left when the learner goes back.
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted && !input.files.length) return;
    submit.disabled = false;
    submit.textContent = label;
    form.removeAttribute('aria-busy');
    show();
  });
})();
