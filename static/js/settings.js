// Settings dialog in the navigation bar. Preferences live in localStorage and are
// applied on every page by the inline script in templates/base.html.
(() => {
  const dialog = document.getElementById('settings-dialog');
  const openButton = document.getElementById('settings-open');
  if (!dialog || !openButton || !window.trellisPrefs) return;

  const prefs = window.trellisPrefs;

  dialog.querySelectorAll('[data-pref]').forEach((input) => {
    const saved = prefs.get(input.dataset.pref);
    input.checked = input.type === 'checkbox' ? saved === 'on' : saved === input.value;
    input.addEventListener('change', () => {
      const value = input.type === 'checkbox' ? (input.checked ? 'on' : 'off') : input.value;
      prefs.set(input.dataset.pref, value);
    });
  });

  openButton.hidden = false;
  openButton.addEventListener('click', () => dialog.showModal());
  document.getElementById('settings-close').addEventListener('click', () => dialog.close());
  // The dialog has no padding of its own, so a click landing on it is a click on the backdrop.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
})();
