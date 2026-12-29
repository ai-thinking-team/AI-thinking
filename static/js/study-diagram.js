// The Diagram view: a mind map drawn as SVG, title → sections → points.
// Wide screens put sections on both sides of a trunk, narrow ones stack them.
// The SVG is hidden from screen readers, which get the same content as a nested list.
(() => {
  const { t, h, svg, calm } = window.Study;
  // All of these carry white text at 4.5:1 or better.
  const BRANCHES = ['#0f766e', '#1d5fbf', '#a9480a', '#6d44c4', '#a3266f', '#5a6610', '#b3372f', '#475569'];
  const FONT = "Inter, system-ui, 'Segoe UI', sans-serif";
  const INK = '#1c1917';
  const TRUNK = '#a8a29e';
  const context = document.createElement('canvas').getContext('2d');

  // Words, but every CJK character on its own because those scripts wrap anywhere.
  const tokens = (text) => text.match(/[\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]|[^\s\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]+|\s+/g) || [];
  const NO_LINE_START = /^[、。，．・：；？！」』）】ー々ぁぃぅぇぉっゃゅょァィゥェォッャュョ]/;

  const wrap = (text, font, width) => {
    context.font = font;
    const measure = (value) => context.measureText(value).width;
    const lines = [];
    let line = '';
    const push = () => { if (line.trim()) lines.push(line.trim()); line = ''; };
    tokens(text).forEach((token) => {
      if (measure(line + token) <= width) { line += token; return; }
      // Such a character takes the one before it along to the next line.
      const along = NO_LINE_START.test(token) && line.length > 1 ? line.slice(-1) : '';
      if (along) line = line.slice(0, -1);
      push();
      if (!token.trim()) return;
      line = along + token;
      while (measure(line) > width) {
        // A single word wider than the box: cut it where it fits.
        let cut = line.length - 1;
        while (cut > 1 && measure(line.slice(0, cut)) > width) cut -= 1;
        lines.push(line.slice(0, cut));
        line = line.slice(cut);
      }
    });
    push();
    return { lines, width: Math.max(0, ...lines.map(measure)) };
  };

  // One block of wrapped text with its size, ready to be placed.
  const block = (text, { size, weight, width, padX = 0, padY = 0 }) => {
    const wrapped = wrap(text, `${weight} ${size}px ${FONT}`, width - padX * 2);
    const lineHeight = size * 1.4;
    return {
      ...wrapped, size, weight, padX, padY, lineHeight,
      width: wrapped.width + padX * 2,
      height: wrapped.lines.length * lineHeight + padY * 2,
    };
  };

  const drawText = (item, x, y, fill, name) => svg('text', {
    class: name, fill, 'font-family': FONT, 'font-size': item.size, 'font-weight': item.weight,
  }, ...item.lines.map((line, index) => {
    const span = svg('tspan', { x: x + item.padX, y: y + item.padY + item.lineHeight * (index + 0.74) });
    span.textContent = line;
    return span;
  }));
  const drawBox = (x, y, item, fill, width = item.width) => svg('rect', { x, y, width, height: item.height, rx: 8 * (item.size / 15), fill });

  // Returns {width, height, element}; u is the size of one pixel at normal text size.
  const draw = (title, sections, available, u) => {
    const wide = available >= 940 * u;
    const width = Math.max(wide ? 940 * u : 200 * u, Math.min(available, 1240 * u));
    const margin = (wide ? 12 : 2) * u;
    const links = svg('g', { fill: 'none', 'stroke-linecap': 'round' });
    const nodes = svg('g');
    const line = (d, color, thickness, name) => links.append(svg('path', { d, stroke: color, 'stroke-width': thickness * u, class: name }));

    const root = block(title, { size: 17 * u, weight: 700, width: wide ? 420 * u : width - margin * 2, padX: 18 * u, padY: 12 * u });
    const rootX = wide ? (width - root.width) / 2 : margin;
    const top = margin + root.height;
    const centre = width / 2;

    const sectionWidth = 200 * u;
    const trunkGap = 34 * u;
    const pointGap = 34 * u;
    const between = 26 * u;
    const pointWidth = wide ? centre - trunkGap - sectionWidth - pointGap - 14 * u - margin : width - margin * 2 - 56 * u;
    const cursor = { left: top + 30 * u, right: top + 30 * u, stack: top + 22 * u };
    let trunkEnd = top;

    sections.forEach((section, index) => {
      const color = BRANCHES[index % BRANCHES.length];
      const head = block(`${section.number}. ${section.title}`, {
        size: 14.5 * u, weight: 600, padX: 12 * u, padY: 9 * u, width: wide ? sectionWidth : width - margin * 2 - 26 * u,
      });
      const points = section.points.map((point) => block(point, { size: 14 * u, weight: 400, width: pointWidth }));
      const gap = 11 * u;
      const pointsHeight = points.reduce((sum, item) => sum + item.height, 0) + gap * Math.max(0, points.length - 1);
      const group = svg('g', { class: 'st-map-section', 'data-number': section.number, style: `--branch: ${color}` });
      const place = (item, x, y) => group.append(drawText(item, x, y, INK, 'st-map-point'));

      if (wide) {
        const side = cursor.right < cursor.left ? 'right' : 'left';
        const sign = side === 'right' ? 1 : -1;
        const height = Math.max(head.height, pointsHeight);
        const middle = cursor[side] + height / 2;
        const inner = centre + sign * trunkGap;
        const outer = inner + sign * sectionWidth;
        const elbow = Math.max(top, middle - trunkGap);
        line(`M${centre} ${elbow} Q${centre} ${middle} ${inner} ${middle}`, color, 3, 'st-map-link');
        group.append(drawBox(side === 'right' ? inner : outer, middle - head.height / 2, head, color, sectionWidth));
        group.append(drawText(head, side === 'right' ? inner : outer, middle - head.height / 2, '#ffffff', 'st-map-head'));
        const dotX = outer + sign * pointGap;
        let y = middle - pointsHeight / 2;
        points.forEach((item) => {
          const at = y + item.height / 2;
          const bend = outer + sign * pointGap * 0.5;
          line(`M${outer} ${middle} C${bend} ${middle} ${bend} ${at} ${dotX} ${at}`, color, 1.75, 'st-map-link');
          group.append(svg('circle', { cx: dotX, cy: at, r: 3.5 * u, fill: color, class: 'st-map-dot' }));
          place(item, side === 'right' ? dotX + 12 * u : dotX - 12 * u - item.width, y);
          y += item.height + gap;
        });
        cursor[side] += height + between;
        trunkEnd = Math.max(trunkEnd, elbow);
      } else {
        const trunkX = margin + 10 * u;
        const x = margin + 26 * u;
        const y = cursor.stack;
        const middle = y + head.height / 2;
        line(`M${trunkX} ${middle - 12 * u} Q${trunkX} ${middle} ${x} ${middle}`, color, 3, 'st-map-link');
        group.append(drawBox(x, y, head, color));
        group.append(drawText(head, x, y, '#ffffff', 'st-map-head'));
        const branchX = x + 10 * u;
        let pointY = y + head.height + 10 * u;
        points.forEach((item) => {
          const at = pointY + item.lineHeight * 0.5;
          line(`M${branchX} ${y + head.height} V${at - 7 * u} Q${branchX} ${at} ${branchX + 8 * u} ${at}`, color, 1.75, 'st-map-link');
          group.append(svg('circle', { cx: branchX + 9 * u, cy: at, r: 3 * u, fill: color, class: 'st-map-dot' }));
          place(item, branchX + 18 * u, pointY);
          pointY += item.height + gap;
        });
        cursor.stack = pointY + 10 * u;
        trunkEnd = middle - 12 * u;
      }
      nodes.append(group);
    });

    const trunkX = wide ? centre : margin + 10 * u;
    links.prepend(svg('path', { d: `M${trunkX} ${top} V${trunkEnd}`, stroke: TRUNK, 'stroke-width': 3 * u, class: 'st-map-trunk' }));
    nodes.append(drawBox(rootX, margin, root, INK), drawText(root, rootX, margin, '#ffffff', 'st-map-head'));
    nodes.lastChild.previousSibling.setAttribute('class', 'st-map-root');
    const height = Math.max(cursor.left, cursor.right, cursor.stack) + margin;
    const element = svg('svg', { xmlns: 'http://www.w3.org/2000/svg', viewBox: `0 0 ${width} ${height}`, width, height }, links, nodes);
    return { width, height, element };
  };

  window.Study.createDiagram = ({ title, language, openSection }) => {
    const viewport = document.getElementById('map');
    const zoomText = document.getElementById('zoom-reset');
    const picture = h('div', { class: 'st-map-picture', 'aria-hidden': 'true' });
    const outline = h('div', { class: 'st-visually-hidden' });
    let sections = [];
    let zoom = 1;
    let drawn = null;
    let drawnFor = '';

    const applyZoom = (value) => {
      // What is in the middle of the frame stays there.
      const middleX = (viewport.scrollLeft + viewport.clientWidth / 2) / viewport.scrollWidth;
      const middleY = (viewport.scrollTop + viewport.clientHeight / 2) / viewport.scrollHeight;
      const before = zoom;
      zoom = Math.min(3, Math.max(0.5, value));
      zoomText.textContent = `${Math.round(zoom * 100)}%`;
      viewport.classList.toggle('is-zoomed', zoom > 1);
      // Lets the arrow keys scroll the enlarged map.
      viewport.tabIndex = zoom > 1 ? 0 : -1;
      if (!drawn) return;
      drawn.element.setAttribute('width', drawn.width * zoom);
      drawn.element.setAttribute('height', drawn.height * zoom);
      if (before === zoom) return;
      const top = before > 1 ? middleY * viewport.scrollHeight - viewport.clientHeight / 2 : 0;
      viewport.scrollTo(middleX * viewport.scrollWidth - viewport.clientWidth / 2, top);
    };

    const unit = () => parseFloat(getComputedStyle(document.documentElement).fontSize) / 16;
    const redraw = (force = false) => {
      const available = viewport.clientWidth;
      if (!available || !sections.length) return;
      const key = `${available}/${unit()}`;
      if (!force && key === drawnFor) return;
      drawnFor = key;
      drawn = draw(title, sections, available, unit());
      picture.replaceChildren(drawn.element);
      applyZoom(zoom);
    };

    const groupOf = (number) => picture.querySelector(`[data-number="${number}"]`);
    const setSections = (next) => {
      sections = next.filter((section) => section.status === 'ready');
      if (!sections.length) {
        viewport.replaceChildren(h('p', { class: 'st-none', text: t('nothingReady') }));
        return;
      }
      if (!picture.isConnected) viewport.replaceChildren(picture, outline);
      outline.replaceChildren(h('p', { text: title, lang: language }), h('ul', {}, sections.map((section) => h('li', { lang: section.speechTag },
        h('a', {
          href: `#section-${section.number}`,
          text: `${section.number}. ${section.title}`,
          onclick: (event) => { event.preventDefault(); openSection(section.number); },
          // Keyboard users see the ring on the drawn section.
          onfocus: () => {
            const group = groupOf(section.number);
            group?.classList.add('is-focused');
            group?.scrollIntoView({ block: 'nearest', behavior: calm() ? 'auto' : 'smooth' });
          },
          onblur: () => groupOf(section.number)?.classList.remove('is-focused'),
        }),
        h('ul', {}, section.points.map((point) => h('li', { text: point })))))));
      redraw(true);
    };

    // Drag to move around when the map is larger than its frame. A drag is not a click.
    let drag = null;
    viewport.addEventListener('pointerdown', (event) => {
      if (event.pointerType !== 'mouse' || event.button !== 0) return;
      drag = { x: event.clientX, y: event.clientY, left: viewport.scrollLeft, top: viewport.scrollTop, moved: false };
    });
    window.addEventListener('pointermove', (event) => {
      if (!drag) return;
      const [dx, dy] = [event.clientX - drag.x, event.clientY - drag.y];
      if (Math.abs(dx) + Math.abs(dy) > 5) drag.moved = true;
      if (drag.moved) viewport.scrollTo(drag.left - dx, drag.top - dy);
    });
    window.addEventListener('pointerup', () => { setTimeout(() => { drag = null; }); });
    picture.addEventListener('click', (event) => {
      const group = event.target.closest('.st-map-section');
      if (group && !drag?.moved) openSection(Number(group.dataset.number));
    });

    document.getElementById('zoom-in').addEventListener('click', () => applyZoom(zoom + 0.25));
    document.getElementById('zoom-out').addEventListener('click', () => applyZoom(zoom - 0.25));
    zoomText.addEventListener('click', () => applyZoom(1));
    document.getElementById('map-download').addEventListener('click', () => {
      if (!sections.length) return;
      // Always the wide light version, so the file does not depend on the screen or theme.
      const { width, height, element } = draw(title, sections, 1240, 1);
      element.prepend(svg('rect', { width, height, fill: '#ffffff' }));
      element.querySelectorAll('[class], [style]').forEach((node) => { node.removeAttribute('class'); node.removeAttribute('style'); });
      const file = new Blob([`<?xml version="1.0" encoding="UTF-8"?>\n${new XMLSerializer().serializeToString(element)}`], { type: 'image/svg+xml' });
      const link = h('a', { href: URL.createObjectURL(file), download: `${title.replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 80) || 'diagram'}.svg` });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });

    new ResizeObserver(() => redraw()).observe(viewport);
    // The web font can arrive after the first drawing and changes every measured width.
    document.fonts?.ready.then(() => redraw(true));
    applyZoom(1);
    return { setSections };
  };
})();
