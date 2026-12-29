// Shared helpers for the Study notes pages. Document and AI text always goes in through textContent.
window.Study = (() => {
  const readJson = (id) => JSON.parse(document.getElementById(id)?.textContent || '{}');
  const strings = readJson('study-strings');

  // t('progress', {ready: 1, total: 8}) fills the {placeholders} of a translated string.
  const t = (key, values = {}) => (strings[key] || key).replace(/\{(\w+)\}/g, (match, name) => values[name] ?? match);

  const h = (tag, props = {}, ...children) => {
    const element = document.createElement(tag);
    Object.entries(props).forEach(([name, value]) => {
      if (value === undefined || value === null || value === false) return;
      if (name === 'text') element.textContent = value;
      else if (name.startsWith('on')) element.addEventListener(name.slice(2), value);
      else element.setAttribute(name, value === true ? '' : value);
    });
    element.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
    return element;
  };

  const SVG = 'http://www.w3.org/2000/svg';
  const svg = (tag, attributes = {}, ...children) => {
    const element = document.createElementNS(SVG, tag);
    Object.entries(attributes).forEach(([name, value]) => element.setAttribute(name, value));
    element.append(...children);
    return element;
  };
  const icon = (name) => svg('svg', { class: 'st-icon', 'aria-hidden': 'true' }, svg('use', { href: `#i-${name}` }));

  const post = async (url, body = {}, timeout = 100000) => {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), timeout);
    let response;
    let data = null;
    try {
      response = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json',
          'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
        },
        body: JSON.stringify(body),
        signal: abort.signal,
      });
      data = await response.json();
    } catch (error) { /* offline, timed out, or an HTML error page: reported below */ }
    clearTimeout(timer);
    if (response?.ok && data?.ok) return data;
    throw new Error((data && data.error) || t('connectionError'));
  };

  const calm = () => document.documentElement.dataset.reduceMotion === 'on'
    || window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  return { readJson, t, h, svg, icon, post, calm };
})();
