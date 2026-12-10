// A colour picker in the site's own style: a hex box you can type or paste into, a live swatch,
// a shade square with a hue slider, and one-tap swatches. Replaces the browser's own dialog.

const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

// "#abc", "abc", "AABBCC", " #aabbcc " -> "#AABBCC"; anything else -> null
export function parseHex(s) {
  const m = /^\s*#?([0-9a-f]{3}|[0-9a-f]{6})\s*$/i.exec(s || '');
  if (!m) return null;
  let h = m[1];
  if (h.length === 3) h = h.replace(/./g, (c) => c + c);
  return '#' + h.toUpperCase();
}

function hexToHsv(hex) {
  const n = parseInt(hex.slice(1), 16);
  const r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), d = mx - Math.min(r, g, b);
  let h = 0;
  if (d) {
    if (mx === r) h = ((g - b) / d) % 6;
    else if (mx === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h = (h * 60 + 360) % 360;
  }
  return { h, s: mx ? d / mx : 0, v: mx };
}

function hsvToHex({ h, s, v }) {
  const f = (n) => {
    const k = (n + h / 60) % 6;
    return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))));
  };
  return '#' + [f(5), f(3), f(1)].map((x) => x.toString(16).padStart(2, '0')).join('').toUpperCase();
}

// swatches: [{hex, label}] offered as one-tap choices. Returns { el, value, set(hex), onchange }.
export function colorPicker(initial, swatches = []) {
  const api = { el: document.createElement('div'), onchange: null };
  api.el.className = 'cpick';
  let hsv = hexToHsv(parseHex(initial) || '#808080');
  let hex = hsvToHex(hsv);

  const top = document.createElement('div');
  top.className = 'cpick-top';
  const sw = document.createElement('i');
  sw.className = 'cpick-sw';
  const box = document.createElement('input');
  box.type = 'text';
  box.className = 'cpick-hex';
  box.maxLength = 9;
  box.spellcheck = false;
  box.autocomplete = 'off';
  box.autocapitalize = 'off';
  box.placeholder = '#RRGGBB';
  box.setAttribute('aria-label', 'Colour as a hex code');
  top.append(sw, box);

  const sv = document.createElement('div');
  sv.className = 'cpick-sv';
  sv.tabIndex = 0;
  sv.setAttribute('role', 'slider');
  sv.setAttribute('aria-label', 'Shade: left and right for strength, up and down for brightness');
  const dot = document.createElement('b');
  sv.append(dot);

  const hue = document.createElement('input');
  hue.type = 'range';
  hue.min = 0;
  hue.max = 360;
  hue.className = 'cpick-hue';
  hue.setAttribute('aria-label', 'Hue');

  const paint = (from) => {
    hex = hsvToHex(hsv);
    sw.style.background = hex;
    sv.style.setProperty('--h', Math.round(hsv.h));
    dot.style.left = hsv.s * 100 + '%';
    dot.style.top = (1 - hsv.v) * 100 + '%';
    dot.style.background = hex;
    if (from !== 'hue') hue.value = Math.round(hsv.h);
    if (from !== 'box') { box.value = hex; box.classList.remove('bad'); }
    if (from && api.onchange) api.onchange(hex);
  };

  const fromPointer = (e) => {
    const r = sv.getBoundingClientRect();
    hsv.s = clamp((e.clientX - r.left) / r.width, 0, 1);
    hsv.v = 1 - clamp((e.clientY - r.top) / r.height, 0, 1);
    paint('sv');
  };
  sv.onpointerdown = (e) => { sv.setPointerCapture(e.pointerId); fromPointer(e); };
  sv.onpointermove = (e) => { if (sv.hasPointerCapture(e.pointerId)) fromPointer(e); };
  sv.onkeydown = (e) => {
    const step = e.shiftKey ? 0.1 : 0.02;
    const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[e.key];
    if (!d) return;
    e.preventDefault();
    hsv.s = clamp(hsv.s + d[0], 0, 1);
    hsv.v = clamp(hsv.v + d[1], 0, 1);
    paint('sv');
  };
  hue.oninput = () => { hsv.h = +hue.value; paint('hue'); };
  const typed = () => {
    const p = parseHex(box.value);
    box.classList.toggle('bad', !p && box.value.trim() !== '');
    if (!p) return;
    const keepHue = hsv.h;
    hsv = hexToHsv(p);
    if (!hsv.s || !hsv.v) hsv.h = keepHue;   // greys and black have no hue of their own: keep the slider where it was
    paint('box');
  };
  box.oninput = typed;
  box.onblur = () => { box.value = hex; box.classList.remove('bad'); };
  box.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); box.blur(); } };

  api.el.append(top, sv, hue);
  if (swatches.length) {
    const row = document.createElement('div');
    row.className = 'cpick-row';
    const seen = new Set();
    for (const s of swatches) {
      const p = parseHex(s.hex);
      if (!p || seen.has(p)) continue;
      seen.add(p);
      const b = document.createElement('button');
      b.type = 'button';
      b.style.background = p;
      b.title = s.label ? `${s.label} ${p}` : p;
      b.setAttribute('aria-label', b.title);
      b.onclick = () => api.set(p, true);
      row.append(b);
    }
    api.el.append(row);
  }

  api.set = (v, tell) => {
    const p = parseHex(v);
    if (!p) return;
    hsv = hexToHsv(p);
    paint(tell ? 'set' : null);
  };
  Object.defineProperty(api, 'value', { get: () => hex });
  api.disable = (off) => { api.el.classList.toggle('off', !!off); box.disabled = hue.disabled = !!off; };
  paint(null);
  return api;
}
