// The nameplate form's plate fields: shape, size, ring hole, thickness, padding, raised border and outer edge.

import { shapePicker } from './nameplate-pickers.js';

export const SHAPES = [
  ['paw', 'Paw'], ['bone', 'Bone'], ['heart', 'Heart'], ['fish', 'Fish'], ['cat', 'Cat’s head'], ['circle', 'Circle'],
  ['rounded', 'Rounded corners'], ['oval', 'Oval'], ['pill', 'Pill'], ['rect', 'Rectangle'], ['letters', 'Follows the letters'],
];
// Pet sizes go by tag height; the width follows the name.
const SIZES = [
  ['fit', 'Fits the text'],
  ['cat', 'Cat or small dog tag (20 to 25 mm tall)', 22],
  ['medium', 'Medium dog tag (about 35 mm tall)', 35],
  ['large', 'Large dog tag (35 to 45 mm tall)', 40],
  ['own', 'My own width and height'],
];
const TAG_SIZES = [['cat', 'Cat'], ['medium', 'Medium'], ['large', 'Large']];
const RING = [['auto', 'Where it fits best'], ['left', 'Left'], ['top', 'Top middle'], ['corners', 'Two top corners'], ['sides', 'Both sides'], ['none', 'No hole']];
const PLAIN = { plateMm: 2, marginMm: 4, cornerMm: 3 };

export const SHAPE_DEFAULTS = {
  size: 'fit', w: '', h: '', ringPos: 'auto', ringD: 5, ringEdge: 3, ...PLAIN,
  inlay: false, caps: false, border: false, borderW: 1.2, borderH: 1, borderColour: 'text', edge: 'square',
};

// What these fields add to the spec; anything left as it was is not sent.
export function shapeSpec(form) {
  const out = { shape: form.shape, ...(form.inlay && form.shape !== 'letters' ? { inlay: true } : {}) };
  for (const [key, name] of [['plateMm', 'plate_mm'], ['marginMm', 'margin_mm'], ['cornerMm', 'corner_mm']]) {
    if (form[key] !== '' && Number(form[key]) !== PLAIN[key]) out[name] = Number(form[key]);
  }
  if (form.size !== 'fit') {
    const size = {};
    if (form.size === 'own' && form.w !== '') size.w_mm = Number(form.w);
    if (form.h !== '') size.h_mm = Number(form.h);
    if (form.size === 'own') size.whole = true;      // the ring tab counts too
    if (size.w_mm || size.h_mm) out.size = size;
  }
  if (form.fixing === 'keyring') {
    out.ring = { pos: form.ringPos, d_mm: Number(form.ringD) || 5, edge_mm: Number(form.ringEdge) || 3 };
    out.hole = { d_mm: out.ring.d_mm, wall_mm: out.ring.edge_mm };
  } else out.hole = null;
  if (form.border) out.border = { w_mm: Number(form.borderW) || 1.2, h_mm: Number(form.borderH) || 1, colour: form.borderColour };
  if (form.edge !== 'square') out.edge = form.edge;
  return out;
}

// el and segmented come from the form, so these fields look and work like the rest of it.
export function shapeFields(form, { el, segmented }) {
  const select = (id, label, key, options, onPick) => {
    const s = el('select', { id, class: 'np-select' });
    for (const [v, text] of options) s.append(el('option', { value: v, textContent: text, selected: v === form[key] }));
    s.onchange = () => { form[key] = s.value; if (onPick) onPick(); };
    return el('div', {}, el('label', { class: 'np-lab', htmlFor: id, textContent: label }), s);
  };
  const num = (id, label, key, min, max, step) => {
    const i = el('input', { id, type: 'number', min, max, step, inputMode: 'decimal', value: form[key] });
    i.oninput = () => { form[key] = i.value; };
    return el('label', { class: 'np-num', htmlFor: id }, el('span', { textContent: label }), i);
  };
  const nums = (...kids) => el('div', { class: 'np-nums' }, ...kids);

  const own = nums(num('npW', 'Width, mm', 'w', 8, 300, 1));
  const height = nums(num('npH', 'Height, mm', 'h', 8, 300, 1));
  const paintSize = () => {
    own.hidden = form.size !== 'own';
    height.hidden = form.size === 'fit';
  };
  const shapes = shapePicker(SHAPES, () => form.shape, (v) => { form.shape = v; });
  let tags = null;     // the three tag sizes in sight
  const size = select('npSizeSel', 'Size', 'size', SIZES, () => {
    const preset = SIZES.find(([v]) => v === form.size)[2];
    if (preset) {
      // a pet tag: its height, and no sharp edge against the neck
      Object.assign(form, { h: preset, edge: form.edge === 'square' ? 'round' : form.edge });
      height.querySelector('input').value = preset;
      edge.querySelector('[data-v="' + form.edge + '"]').click();
    }
    paintSize();
    paintTags();
  });
  paintSize();
  const pickSize = (v) => {
    const s = size.querySelector('select');
    s.value = v;
    s.onchange();
  };
  const paintTags = () => {
    if (!tags) return;
    for (const b of tags.children) {
      const on = b.dataset.v === form.size;
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on || (b === tags.firstChild && !TAG_SIZES.some(([v]) => v === form.size)) ? 0 : -1;
    }
  };

  const borderMore = el('div', {},
    nums(num('npBorderW', 'Border width, mm', 'borderW', 0.8, 5, 0.2), num('npBorderH', 'Border height, mm', 'borderH', 0.4, 3, 0.2)),
    el('div', { class: 'np-lab', textContent: 'Border colour' }),
    segmented('Border colour', [['text', 'Letter colour'], ['plate', 'Plate colour']], () => form.borderColour, (v) => { form.borderColour = v; }));
  borderMore.hidden = !form.border;
  const cb = el('input', { type: 'checkbox', id: 'npBorder', checked: form.border });
  cb.onchange = () => { form.border = cb.checked; borderMore.hidden = !cb.checked; };

  const edge = el('div', {}, el('div', { class: 'np-lab', textContent: 'Outer edge' }),
    segmented('Outer edge', [['square', 'Square'], ['round', 'Rounded'], ['bevel', 'Bevelled']], () => form.edge, (v) => { form.edge = v; }));

  const ring = el('div', {},
    select('npRingPos', 'Ring hole', 'ringPos', RING),
    nums(num('npRingD', 'Hole across, mm', 'ringD', 2, 15, 0.5), num('npRingEdge', 'From the edge, mm', 'ringEdge', 1, 20, 0.5)));

  const tick = (id, label, key) => {
    const c = el('input', { type: 'checkbox', id, checked: form[key] });
    c.onchange = () => { form[key] = c.checked; };
    return el('label', { class: 'np-check', htmlFor: id }, c, el('span', {}, el('b', { textContent: label })));
  };
  tags = segmented('Size', TAG_SIZES, () => form.size, pickSize);
  paintTags();
  return {
    shapes,
    tags,
    sizing: el('div', {}, size, own, height, tick('npInlay', 'Rim and inner field', 'inlay'), tick('npCaps', 'Name in capitals', 'caps')),
    ring,
    body: el('div', {},
      nums(num('npPlateMm', 'Thickness, mm', 'plateMm', 1, 20, 0.2), num('npMargin', 'Padding, mm', 'marginMm', 0, 30, 0.5),
        num('npCorner', 'Corner radius, mm', 'cornerMm', 0, 40, 0.5)),
      edge,
      el('label', { class: 'np-check', htmlFor: 'npBorder' }, cb, el('span', {}, el('b', { textContent: 'Raised border' }))),
      borderMore),
  };
}
