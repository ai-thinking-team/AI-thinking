// The server only knows UTC.
(() => {
  const format = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: 'short', timeStyle: 'medium' });
  document.querySelectorAll('time[data-local]').forEach((item) => {
    item.textContent = format.format(new Date(item.dateTime));
  });
})();
