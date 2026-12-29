// The nameplate form's letter fields: font (or your own file), raised, flush or cut in, spacing, first letter,
// curve, the outline behind, and the text on the back.

const BACK_LINES = 4;
const STYLES = [['raised', 'Raised'], ['flush', 'Flush'], ['cut', 'Cut in']];
const STYLE_HINT = {
  raised: 'The letters stand on the plate.',
  flush: 'Printed face down: the letters come out flat and level with the plate.',
  cut: 'The letters are cut into the face. A second head can print their floor in the letter colour.',
};

export const LETTER_DEFAULTS = {
  font: 'atkinson', ownName: '', spacing: 0, first: 100, curve: false,
  outline: false, outlineW: 1.2, outlineColour: '#E0A030',
  cut_in: false, back: Array(BACK_LINES).fill(''), backStyle: 'cut', backSize: 4,
};

let fonts = null;   // GET /api/nameplate/fonts, once

export async function loadFonts() {
  if (fonts) return;
  try {
    const j = await (await fetch('/api/nameplate/fonts')).json();
    fonts = Array.isArray(j.fonts) ? j.fonts : null;
  } catch { /* asked again next time the form is drawn */ }
}

const styleOf = (form) => (form.face_down ? 'flush' : form.cut_in ? 'cut' : 'raised');

// What these fields add to the spec; anything left as it was is not sent.
export function letterSpec(form) {
  const out = {};
  if (form.font !== LETTER_DEFAULTS.font) out.font = form.font;
  if (form.spacing) out.spacing_mm = form.spacing;
  if (form.first > 100) out.first_scale = form.first / 100;
  if (form.curve && form.shape === 'circle') out.curve = true;
  if (form.cut_in) out.cut_in = true;
  if (form.outline && styleOf(form) === 'raised') out.outline = { w_mm: Number(form.outlineW) || 1.2, colour: form.outlineColour };
  const lines = form.back.map((t) => t.trim()).filter(Boolean);
  if (lines.length) out.back = { lines, style: form.backStyle, size_mm: Number(form.backSize) || 4 };
  return out;
}

// el and segmented come from the form, so these fields look and work like the rest of it.
export function letterCards(form, { el, segmented, say, onStyle }) {
  const lab = (text, id) => el('label', { class: 'np-lab', htmlFor: id, textContent: text });

  const select = el('select', { id: 'npFont', class: 'np-select' });
  const paintFonts = () => {
    select.innerHTML = '';
    const groups = new Map();
    for (const f of fonts || [{ id: 'atkinson', name: 'Atkinson Hyperlegible', kind: 'Plain' }]) {
      if (!groups.has(f.kind)) groups.set(f.kind, el('optgroup', { label: f.kind }));
      groups.get(f.kind).append(el('option', { value: f.id, textContent: f.name }));
    }
    select.append(...groups.values());
    if (form.font.startsWith('own:')) select.append(el('option', { value: form.font, textContent: form.ownName || 'Your font' }));
    select.value = form.font;
  };
  select.onchange = () => { form.font = select.value; };
  paintFonts();

  const file = el('input', { type: 'file', id: 'npFontFile', accept: '.ttf,.otf,font/ttf,font/otf', hidden: true });
  file.onchange = async () => {
    const f = file.files && file.files[0];
    file.value = '';
    if (!f) return;
    if (f.size > 2000000) { say('bad', `${f.name} is too big. A font file can be at most 2 MB.`); return; }
    say('', `Reading ${f.name}…`);
    try {
      const r = await fetch('/api/nameplate/font', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.id) { say('bad', j.message || j.error || `${f.name} could not be used.`); return; }
      Object.assign(form, { font: j.id, ownName: f.name });
      paintFonts();
      say('', `${f.name} is ready. Preview to see it.`);
    } catch {
      say('bad', 'Could not reach the server. Check the connection and try again.');
    }
  };
  const pick = el('button', { type: 'button', class: 'mini np-file', textContent: 'Use your own font file' });
  pick.onclick = () => file.click();

  const slider = (id, text, key, min, max, step, shown, hint) => {
    const out = el('output', { class: 'np-size', textContent: shown(form[key]) });
    const rng = el('input', { type: 'range', id, min, max, step, value: String(form[key]) });
    rng.oninput = () => { form[key] = Number(rng.value); out.textContent = shown(form[key]); };
    return el('div', { class: 'np-bolden' }, lab(text, id), el('div', { class: 'np-range' }, rng, out), hint && el('small', { textContent: hint }));
  };
  const check = (id, key, text, after) => {
    const cb = el('input', { type: 'checkbox', id, checked: form[key] });
    cb.onchange = () => { form[key] = cb.checked; if (after) after(); };
    return el('label', { class: 'np-check', htmlFor: id }, cb, el('span', {}, el('b', { textContent: text })));
  };

  const curve = check('npCurve', 'curve', 'Curve the first line along the top');

  const width = el('input', { id: 'npOutlineW', type: 'number', min: 0.5, max: 3, step: 0.1, value: form.outlineW, inputMode: 'decimal' });
  width.oninput = () => { form.outlineW = width.value; };
  const colour = el('input', { id: 'npOutlineColour', type: 'color', value: form.outlineColour.toLowerCase() });
  colour.oninput = () => { form.outlineColour = colour.value.toUpperCase(); };
  const outlineMore = el('div', {},
    el('div', { class: 'np-nums' },
      el('label', { class: 'np-num', htmlFor: 'npOutlineW' }, el('span', { textContent: 'Outline width, mm' }), width),
      el('label', { class: 'np-num', htmlFor: 'npOutlineColour' }, el('span', { textContent: 'Outline colour' }), colour)),
    el('p', { class: 'np-hint', textContent: 'A third colour: two filament swaps on a one-head printer.' }));
  const outline = el('div', {}, check('npOutline', 'outline', 'Outline behind the letters', () => { outlineMore.hidden = !form.outline; }), outlineMore);

  const styleHint = el('p', { class: 'np-hint', textContent: STYLE_HINT[styleOf(form)] });
  const paintStyle = () => {
    styleHint.textContent = STYLE_HINT[styleOf(form)];
    outline.hidden = styleOf(form) !== 'raised';
    outlineMore.hidden = !form.outline;
    curve.hidden = form.shape !== 'circle';
  };
  const style = segmented('Letters are', STYLES, () => styleOf(form), (v) => {
    form.face_down = v === 'flush';
    form.cut_in = v === 'cut';
    paintStyle();
    onStyle();
  });
  paintStyle();

  const letters = el('section', { class: 'np-card' }, el('h3', { textContent: 'Lettering' }),
    lab('Font', 'npFont'), select, el('div', { class: 'np-filerow' }, pick, file),
    el('div', { class: 'np-lab', textContent: 'Letters are' }), style, styleHint,
    slider('npSpacing', 'Space between letters', 'spacing', -1, 5, 0.25, (v) => `${v > 0 ? '+' : ''}${v} mm`),
    slider('npFirst', 'Size of the first letter', 'first', 100, 200, 10, (v) => `${v}%`),
    curve, outline);

  const inputs = form.back.map((text, i) => {
    const input = el('input', {
      id: 'npBack' + i, type: 'text', value: text, maxLength: 40, autocomplete: 'off',
      placeholder: ['555-0142', 'I’m chipped', '', ''][i], 'aria-label': `Back, line ${i + 1}`,
    });
    input.oninput = () => { form.back[i] = input.value; };
    return el('div', { class: 'np-line' }, input);
  });
  const size = el('input', { id: 'npBackSize', type: 'number', min: 3, max: 10, step: 0.5, value: form.backSize, inputMode: 'decimal' });
  size.oninput = () => { form.backSize = size.value; };
  const back = el('section', { class: 'np-card' }, el('h3', { textContent: 'Text on the back' }),
    el('p', { class: 'np-hint', textContent: 'Up to four lines, such as a phone number. It reads right when the tag is turned over.' }),
    ...inputs,
    el('div', { class: 'np-nums' }, el('label', { class: 'np-num', htmlFor: 'npBackSize' }, el('span', { textContent: 'Letter height, mm' }), size)),
    el('div', { class: 'np-lab', textContent: 'Back letters are' }),
    segmented('Back letters are', [['cut', 'Cut in'], ['flush', 'Flush, two heads']], () => form.backStyle, (v) => { form.backStyle = v; }));

  return { letters, back, paintStyle };
}
