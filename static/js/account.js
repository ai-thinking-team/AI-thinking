// "Show password" on the account forms. Hidden without JavaScript.
(() => {
  const box = document.getElementById('show-password');
  const fields = [...box.form.querySelectorAll('input[type="password"]')];
  const apply = () => fields.forEach((field) => { field.type = box.checked ? 'text' : 'password'; });
  box.closest('label').hidden = false;
  box.addEventListener('change', apply);
  apply();
  // Send it as a password field, so that browsers never keep it as ordinary text.
  box.form.addEventListener('submit', () => fields.forEach((field) => { field.type = 'password'; }));
})();
