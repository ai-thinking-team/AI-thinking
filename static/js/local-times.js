// The server only knows UTC.
window.showLocalTimes = (root) => {
  const format = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: 'short', timeStyle: 'medium' });
  root.querySelectorAll('time[data-local]').forEach((item) => {
    item.textContent = format.format(new Date(item.dateTime));
  });
};
window.showLocalTimes(document);
