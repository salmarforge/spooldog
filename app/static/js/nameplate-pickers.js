// Pictures to pick from: every font in its own letters with the name typed, and every shape drawn small.

const SHAPE_PATHS = {
  rounded: '<rect x="3" y="7" width="34" height="18" rx="4"/>',
  oval: '<ellipse cx="20" cy="16" rx="17" ry="10"/>',
  pill: '<rect x="2" y="8" width="36" height="16" rx="8"/>',
  circle: '<circle cx="20" cy="16" r="13"/>',
  rect: '<rect x="3" y="7" width="34" height="18"/>',
  bone: '<path d="M11 12h18c0-7 10-6 8 1 3 1 3 5 0 6 2 7-8 8-8 1H11c0 7-10 6-8-1-3-1-3-5 0-6C1 6 11 5 11 12z"/>',
  paw: '<ellipse cx="20" cy="22" rx="11" ry="8"/><circle cx="7" cy="14" r="4"/><circle cx="15" cy="7" r="4"/><circle cx="25" cy="7" r="4"/><circle cx="33" cy="14" r="4"/>',
  heart: '<path d="M20 29C2 17 6 4 14 5c3 0 5 2 6 5 1-3 3-5 6-5 8-1 12 12-6 24z"/>',
  fish: '<path d="M3 16C10 4 25 5 30 14l8-7v18l-8-7C25 27 10 28 3 16z"/>',
  cat: '<path d="M7 16L6 3l10 6h8l10-6-1 13c3 8-4 14-13 14S4 24 7 16z"/>',
  letters: '<text x="20" y="24" text-anchor="middle" font-size="22" font-weight="800" stroke="currentColor" stroke-width="5" stroke-linejoin="round">Ab</text>',
};

// The arrow keys move within a group of pictures, as they do in any set of radio buttons.
function radios(box, values, get, set) {
  const paint = () => {
    for (const b of box.children) {
      const on = b.dataset.v === get();
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    }
  };
  [...box.children].forEach((b, i) => {
    b.onclick = () => { set(values[i]); paint(); };
    b.onkeydown = (e) => {
      const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
      if (!d) return;
      e.preventDefault();
      const next = box.children[(i + d + values.length) % values.length];
      next.click();
      next.focus();
    };
  });
  paint();
}

function choice(cls, value, label) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.setAttribute('role', 'radio');
  b.setAttribute('aria-label', label);
  b.title = label;
  b.dataset.v = value;
  return b;
}

function group(cls, label) {
  const box = document.createElement('div');
  box.className = cls;
  box.setAttribute('role', 'radiogroup');
  box.setAttribute('aria-label', label);
  return box;
}

export function shapePicker(shapes, get, set) {
  const box = group('np-shapes', 'Shape');
  for (const [id, label] of shapes) {
    const b = choice('mini np-shape', id, label);
    b.innerHTML = `<svg viewBox="0 0 40 32" aria-hidden="true">${SHAPE_PATHS[id] || ''}</svg>`;
    box.append(b);
  }
  radios(box, shapes.map(([id]) => id), get, set);
  return box;
}

const loaded = new Map();

function loadFace(id) {
  if (!loaded.has(id)) {
    const face = new FontFace('np-' + id.replace(':', '-'), `url(/api/nameplate/fontfile?id=${encodeURIComponent(id)})`);
    document.fonts.add(face);
    loaded.set(id, face.load().catch(() => { loaded.delete(id); }));
  }
}

export function fontPicker(fonts, sample, get, set) {
  const box = group('np-fonts', 'Font');
  for (const f of fonts) {
    loadFace(f.id);
    const b = choice('mini np-font', f.id, f.name);
    const word = document.createElement('span');
    word.className = 'np-fontword';
    word.style.fontFamily = `"np-${f.id.replace(':', '-')}", sans-serif`;
    word.textContent = sample;
    const name = document.createElement('small');
    name.textContent = f.name;
    b.append(word, name);
    box.append(b);
  }
  radios(box, fonts.map((f) => f.id), get, set);
  return box;
}
