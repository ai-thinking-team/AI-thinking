// Shows <time data-local> in the reader's own time zone; without this script they stay in UTC.
(() => {
  const format = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: 'short', timeStyle: 'medium' });
  document.querySelectorAll('time[data-local]').forEach((item) => {
    item.textContent = format.format(new Date(item.dateTime));
  });
})();
