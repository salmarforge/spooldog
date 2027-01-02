// A spool's own prints (with their print-log photos) in its form, and "Fix the colour from a photo":
// tap the spot of a print photo that shows the real colour, compare old and new, save.

import { enc, printPic } from './utils.js';
import { openPhoto } from './ui.js';

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const btn = (cls, text, on) => {
  const b = el('button', cls, text);
  b.type = 'button';
  b.onclick = on;
  return b;
};
const swatch = (hex) => {
  const i = el('i', 'spsw');
  i.style.background = hex;
  return i;
};
const toHex = (r, g, b) => '#' + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('').toUpperCase();

// The average colour of the pixels within r of (x, y) in a canvas (image pixels).
export function averageAt(ctx, x, y, r) {
  const { width: w, height: h } = ctx.canvas;
  const x0 = Math.max(0, Math.round(x - r));
  const y0 = Math.max(0, Math.round(y - r));
  const x1 = Math.min(w, Math.round(x + r) + 1);
  const y1 = Math.min(h, Math.round(y + r) + 1);
  if (x1 <= x0 || y1 <= y0) return null;
  const d = ctx.getImageData(x0, y0, x1 - x0, y1 - y0).data;
  let R = 0, G = 0, B = 0, n = 0;
  for (let i = 0; i < d.length; i += 4) {
    R += d[i]; G += d[i + 1]; B += d[i + 2]; n++;
  }
  return toHex(R / n, G / n, B / n);
}

// The section under a saved spool's form. f: the spool row. ctl: { current(which) → hex now in the form,
// fix(which, hex) → put the new colour in and save }. Returns the element; it fills itself in.
export function spoolPrints(f, ctl) {
  const box = el('section', 'spprints');
  box.append(el('h3', null, 'Printed with this spool'));
  const body = el('div');
  body.append(el('p', 'fnote spquiet', 'Looking up prints…'));
  box.append(body);

  fetch(`/api/filaments/prints?line=${enc(f.line)}&hex=${enc(f.hex)}`)
    .then((r) => (r.ok ? r.json() : { prints: [] }))
    .catch(() => ({ prints: [] }))
    .then(({ prints = [] }) => show(prints));

  function show(prints) {
    body.innerHTML = '';
    if (!prints.length) {
      body.append(el('p', 'fnote spquiet', 'Nothing printed with this spool yet.'));
      return;
    }
    const photos = prints.filter((p) => p.photo).map((p) => ({ p: p.photo, note: p.title, t: p.date }));
    const strip = el('div', 'spstrip');
    for (const p of prints) {
      const tile = el(p.photo ? 'button' : 'a', 'sptile');
      const im = el('img');
      im.loading = 'lazy';
      im.alt = p.photo ? `Photo of ${p.title}` : p.title;
      const gone = () => im.classList.add('gone');
      if (p.photo) { im.onerror = gone; im.src = p.photo; }
      else printPic(im, p, gone);
      if (p.photo) {
        tile.type = 'button';
        tile.onclick = () => openPhoto(p.photo, photos);
      } else {
        tile.href = '#q/' + p.id;
        tile.classList.add('nophoto');
      }
      const cap = el('span', 'spcap');
      cap.append(el('b', null, p.title), el('small', null, (p.date || '').slice(0, 10) + (p.photo ? '' : ' · no photo')));
      tile.append(im, cap);
      strip.append(tile);
    }
    body.append(strip);
    if (f.hex === 'rainbow') return;
    if (!photos.length) {
      body.append(el('p', 'fnote spquiet', 'Add a photo to a print in Printed history to fix this colour from it.'));
      return;
    }
    const open = btn('mini spfixbtn', 'Fix the colour from a photo', () => fixer(photos));
    body.append(open);
    ctl.offer = () => { open.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); fixer(photos); };
    if (ctl.onPhotos) ctl.onPhotos();
  }

  // The fixer replaces the strip until it is saved or cancelled.
  function fixer(photos, which, photo) {
    if (f.hex2 && !which) return askWhich(photos);
    which = which || 'hex';
    if (!photo && photos.length === 1) photo = photos[0];
    if (!photo) return askPhoto(photos, which);
    const pane = panel('Tap the spot that shows the real colour');
    const hint = el('p', 'fnote spquiet', 'Pick a part in plain light, away from shine and shadow. Arrow keys move the mark.');
    const stage = el('div', 'spstage');
    const cv = el('canvas', 'spcanvas');
    cv.tabIndex = 0;
    cv.setAttribute('role', 'img');
    cv.setAttribute('aria-label', `${photo.note}: tap the real colour`);
    stage.append(cv);
    const old = ctl.current(which);
    const cmp = el('div', 'spcmp');
    const oldS = el('div', 'spside');
    oldS.append(swatch(old), el('span', null, 'Now'), el('code', null, old));
    const newSw = swatch('transparent');
    const newCode = el('code', null, '—');
    const newS = el('div', 'spside');
    newS.append(newSw, el('span', null, 'From the photo'), newCode);
    cmp.append(oldS, newS);
    const save = btn('wide', 'Save this colour', () => { if (picked) { close(); ctl.fix(which, picked); } });
    save.disabled = true;
    const acts = el('div', 'spacts');
    acts.append(save);
    if (photos.length > 1) acts.append(btn('mini', 'Another photo', () => askPhoto(photos, which)));
    acts.append(btn('mini', 'Cancel', close));
    pane.append(hint, stage, cmp, acts);

    let picked = null;
    let at = null;
    const src = el('canvas');
    const img = new Image();
    img.onload = () => {
      src.width = img.naturalWidth;
      src.height = img.naturalHeight;
      src.getContext('2d', { willReadFrequently: true }).drawImage(img, 0, 0);
      draw();
    };
    img.onerror = () => { hint.textContent = 'This photo could not be opened.'; };
    img.src = photo.p;
    const radius = () => Math.max(2, Math.round(Math.min(src.width, src.height) / 160));
    function draw() {
      if (!src.width) return;
      // the whole photo, the swatches and Save fit on one screen
      const w = Math.round(Math.min(stage.clientWidth || 520, window.innerHeight * 0.5 * src.width / src.height));
      const h = Math.round(w * src.height / src.width);
      const dpr = window.devicePixelRatio || 1;
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
      cv.style.width = w + 'px';
      cv.style.height = h + 'px';
      const c = cv.getContext('2d');
      c.drawImage(src, 0, 0, cv.width, cv.height);
      if (!at) return;
      const k = cv.width / src.width;
      const x = at.x * k;
      const y = at.y * k;
      const r = Math.max(9 * dpr, radius() * k + 4 * dpr);
      c.lineWidth = 2.5 * dpr;
      c.strokeStyle = '#000';
      c.beginPath(); c.arc(x, y, r + 2 * dpr, 0, 7); c.stroke();
      c.strokeStyle = '#fff';
      c.beginPath(); c.arc(x, y, r, 0, 7); c.stroke();
    }
    function probe(x, y) {
      at = { x: Math.max(0, Math.min(src.width - 1, x)), y: Math.max(0, Math.min(src.height - 1, y)) };
      picked = averageAt(src.getContext('2d', { willReadFrequently: true }), at.x, at.y, radius());
      if (!picked) return;
      newSw.style.background = picked;
      newCode.textContent = picked;
      save.disabled = false;
      draw();
    }
    cv.onclick = (e) => {
      if (!src.width) return;
      const b = cv.getBoundingClientRect();
      probe((e.clientX - b.left) * src.width / b.width, (e.clientY - b.top) * src.height / b.height);
    };
    cv.onkeydown = (e) => {
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (!d || !src.width) return;
      e.preventDefault();
      const step = src.width / (e.shiftKey ? 10 : 40);
      const p = at || { x: src.width / 2, y: src.height / 2 };
      probe(p.x + (at ? d[0] * step : 0), p.y + (at ? d[1] * step : 0));
    };
    const ro = new ResizeObserver(draw);
    ro.observe(stage);
    pane.addEventListener('spclose', () => ro.disconnect());
  }

  function askWhich(photos) {
    const pane = panel('Which of its two colours does the photo show?');
    const row = el('div', 'spacts');
    for (const [k, label] of [['hex', 'First colour'], ['hex2', 'Second colour']]) {
      const b = btn('mini', null, () => fixer(photos, k));
      b.append(swatch(ctl.current(k)), label);
      row.append(b);
    }
    row.append(btn('mini', 'Cancel', close));
    pane.append(row);
  }

  function askPhoto(photos, which) {
    const pane = panel('Pick a photo that shows this colour well');
    const strip = el('div', 'spstrip');
    for (const p of photos) {
      const b = btn('sptile', null, () => fixer(photos, which, p));
      const im = el('img');
      im.loading = 'lazy';
      im.alt = `Photo of ${p.note}`;
      im.src = p.p;
      const cap = el('span', 'spcap');
      cap.append(el('b', null, p.note), el('small', null, (p.t || '').slice(0, 10)));
      b.append(im, cap);
      strip.append(b);
    }
    const acts = el('div', 'spacts');
    acts.append(btn('mini', 'Cancel', close));
    pane.append(strip, acts);
  }

  let pane = null;
  function panel(title) {
    close(true);
    pane = el('div', 'spfix');
    pane.append(el('h4', null, title));
    body.hidden = true;
    box.append(pane);
    pane.scrollIntoView({ block: 'nearest' });
    return pane;
  }
  function close(keep) {
    if (pane) {
      pane.dispatchEvent(new Event('spclose'));
      pane.remove();
      pane = null;
    }
    if (keep !== true) body.hidden = false;
  }

  return box;
}
