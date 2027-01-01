// The Nameplate sheet (#np): up to three lines of text on a two-colour plate. The tag is built in the
// browser (js/tag/) and stands beside the form in 3D; Save to library writes that same tag into the library.
// The fields live in this module, so they are still there after the viewer, or after leaving and coming back.
// "Many names" swaps the line fields for a list (pasted, or read from a CSV file in the browser): one nameplate per
// row, the same shape, sizes and colours for all, laid out on as many plates of the chosen printer as they need.

import { $, viewHash, usable, swatchBg } from './utils.js';
import { loadFilaments, go, back, hooks } from './api.js';
import { toast } from './ui.js';
import { backCloses } from './backcloses.js';
import { groupBy } from './filaments.js';
import { SHAPE_DEFAULTS, SHAPES, shapeSpec, shapeFields } from './nameplate-shape.js';
import { LETTER_DEFAULTS, loadFonts, letterSpec, letterCards, backSpec } from './nameplate-letters.js';
import { KINDS, kindOf, applyKind, savedStyle, saveStyle, useStyle, keepForm } from './nameplate-kinds.js';
import { splitRows } from './nameplate-many.js';
import { createLive } from './nameplate-live.js';
import { initFiles, offerFiles, addToQueue } from './nameplate-files.js';

const MIN_MM = 4;
const MAX_MM = 40;
const MAX_NAMES = 200;   // the server's limit per batch
const MAX_BOLDEN = 0.5;  // the server's cap on extra letter thickness
const HANG = [
  ['none', 'None'],
  ['keyring', 'Ring hole'],
  ['screws', 'Two screw holes'],
  ['slot', 'Lanyard slot'],
];
const HANG_HINT = {
  none: 'No hole: glue it, stick it, or stand it up.',
  keyring: 'A hole for a split ring, with at least 3 mm of plate round it.',
  screws: 'Two 4 mm holes, one at each end, for screwing it onto a door or a desk.',
  slot: 'A 14 × 4 mm slot above the name, for a lanyard or a badge strap.',
};
// Used when no spools are set up: the server's own two plain colours.
const PLAIN = [
  { hex: '#2B2B2E', colour: 'Dark grey' },
  { hex: '#F0F0EA', colour: 'Off-white' },
];
// Ready pairs: the base with its rim and name, then the inner field.
const PAIRS = [['Blue', '#1F55C4', 'White', '#F4F4F0'], ['Red', '#C9222E', 'White', '#F4F4F0'], ['Black', '#1C1C1E', 'Yellow', '#FFD21F'],
  ['Green', '#17703F', 'White', '#F4F4F0'], ['Pink', '#D4327A', 'White', '#F4F4F0'], ['White', '#F4F4F0', 'Black', '#1C1C1E']]
  .map(([a, x, b, y]) => ({ label: `${a} and ${b.toLowerCase()}`, plate: { colour: a, hex: x, ready: true }, text: { colour: b, hex: y, ready: true } }));
// Pocket sizes cut open on the back of the plate, matching the server's presets.
const POCKET_SIZES = [
  ['magnet_6x2', 'Two 6 × 2 mm magnets'],
  ['magnet_8x2', 'Two 8 × 2 mm magnets'],
  ['magnet_10x3', 'Two 10 × 3 mm magnets'],
  ['block_20x10', 'Two 20 × 10 mm block magnets'],
  ['nfc_25', 'One 25 mm NFC tag'],
];
const POCKET_MAX = 2;   // the server's cap on pocket sizes per plate
const POCKET_HINT = 'Recesses cut open on the back of the plate, clear of the name, the holes and the code. '
  + 'With a set size the plate stays that big; otherwise it grows when a pocket needs room.';
const POCKET_FULL_HINT = 'Two pocket sizes is the most one plate carries. Untick one to swap it.';

const form = {
  lines: [{ text: '', size: 14 }, { text: '', size: 9 }, { text: '', size: 7 }],
  shape: 'rounded',
  ...SHAPE_DEFAULTS,
  ...LETTER_DEFAULTS,
  back: [...LETTER_DEFAULTS.back],
  fixing: 'none',   // how the plate hangs: none | keyring | screws | slot
  colour_change: true,
  face_down: false,   // letters on the bed, plate printed on top of them
  plate: null,   // { hex, colour, ... }
  text: null,
  many: false,    // "Many names" mode
  names: '',      // the list as typed or read from a file
  printer: '',    // printer id for the plate size in "Many names"; '' = the app's default
  bolden: 0,      // extra letter thickness in mm, 0..MAX_BOLDEN
  icon: null,     // { kind: 'builtin', name } or { kind: 'svg', svg }
  icon_side: 'none',   // none | left | right
  icon_scale: 0.8,     // icon height as a fraction of the text height
  icon_logo_name: '',  // shown name for an uploaded SVG, not sent
  qr: '',       // text or link for a QR code on the back of the plate
  pockets: [],  // pocket preset ids cut open on the back, at most POCKET_MAX
  kind: 'pet',  // what is being made (KINDS)
  textMm: 1,    // how far the letters stand above the plate
};
applyKind(form, 'pet');
keepForm(form);
let live = null;
let moreOpen = false;
let draft = null;      // { key, spec: JSON string it was built from, size_mm, warnings, count, plates, stroke_mm, nozzle_mm }
let busy = false;
let built = false;
let printers = null;   // GET /api/nameplate/printers, once
let iconChoices = null; // GET /api/nameplate/icons, once

const ICON_MAX_CHARS = 60000;   // the server's SVG text limit
const QR_MAX_CHARS = 100;       // the server's QR text limit

const hexOk = (h) => /^#[0-9a-f]{6}$/i.test(h || '');
const lum = (h) => {
  const n = parseInt(h.slice(1), 16);
  return 0.2126 * (n >> 16) + 0.7152 * ((n >> 8) & 255) + 0.0722 * (n & 255);
};

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') e.className = v;
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.filter((k) => k != null));
  return e;
}

// The list as rows of 1–3 lines: one row per text line; a comma or a tab starts the next line of the same plate.
// Quotes work as in a CSV file ("Smith, Jr", or a quote doubled inside quotes).
export function parseNames(text) {
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  let atStart = true;   // at the start of a cell: a quote here opens a quoted cell
  const endRow = () => {
    row.push(cell);
    const cells = row.map((c) => c.trim());
    while (cells.length && !cells[cells.length - 1]) cells.pop();
    if (cells.some(Boolean)) rows.push(cells);
    row = [];
    cell = '';
    atStart = true;
  };
  const t = String(text || '').replace(/^\ufeff/, '');
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (quoted) {
      if (c === '"' && t[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c;
    } else if (c === '"' && atStart && !cell.trim()) {
      quoted = true; cell = ''; atStart = false;
    } else if (c === ',' || c === '\t') {
      row.push(cell); cell = ''; atStart = true;
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && t[i + 1] === '\n') i++;
      endRow();
    } else {
      cell += c;
      if (c !== ' ') atStart = false;
    }
  }
  endRow();
  return rows;
}

// The rows to make, without a spreadsheet's heading row ("Name", "Names", "First name" as its first cell).
const HEADING = /^(first[ _]?)?names?$/i;
// A spreadsheet's CSV: UTF-8, UTF-16 or, from an older Excel, Windows letters; and many countries' Excel puts ; between cells.
function decodeNames(buf) {
  const b = new Uint8Array(buf);
  let text;
  if (b[0] === 0xff && b[1] === 0xfe) text = new TextDecoder('utf-16le').decode(b);
  else {
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(b); } catch { text = new TextDecoder('windows-1252').decode(b); }
  }
  if (/[\x00-\x08\x0e-\x19\x1b-\x1f]/.test(text)) return null;     // a spreadsheet or picture, not text
  return /[,\t]/.test(text) ? text : text.replace(/;/g, ',');
}

const manyRows = () => splitRows(parseNames(form.names));
const nameRows = () => manyRows().rows.map((r) => r.lines);
// What is wrong with the list, in plain words, or '' when it can be sent.
function namesProblem(rows) {
  if (!rows.length) return 'Add some names first: one nameplate per line.';
  if (rows.length > MAX_NAMES) return `That is ${rows.length} names; one batch takes at most ${MAX_NAMES}. Split the list and make two batches.`;
  const long = rows.findIndex((r) => r.length > 3);
  if (long >= 0) return `Name ${long + 1} (${rows[long][0] || '…'}) has more than three parts. A nameplate has at most three lines: use at most two commas per name.`;
  return '';
}

function iconSpec() {
  if (form.icon_side === 'none' || !form.icon) return null;
  const base = { side: form.icon_side, scale: form.icon_scale };
  if (form.icon.kind === 'builtin') return { kind: 'builtin', name: form.icon.name, ...base };
  if (form.icon.kind === 'svg' && form.icon.svg) return { kind: 'svg', svg: form.icon.svg, ...base };
  return null;
}

// One tag's settings, with these lines on the front and this back.
function tagSpec(lines, back) {
  const icon = iconSpec();
  const qr = form.qr.trim();
  const printer = (printers || []).find((p) => (form.many && form.printer ? p.id === form.printer : p.default)) || {};
  const spec = {
    lines: form.caps ? lines.map((l) => ({ ...l, text: l.text.toUpperCase() })) : lines,
    ...(Number(form.textMm) && Number(form.textMm) !== 1 ? { text_mm: Number(form.textMm) } : {}),
    ...shapeSpec(form),
    fixing: form.fixing,
    face_down: form.face_down,
    colour_change: form.face_down || form.cut_in ? false : form.colour_change,
    colours: { plate: form.plate ? form.plate.hex : PLAIN[0].hex, text: form.text ? form.text.hex : PLAIN[1].hex },
    ...(printer.nozzle_mm ? { nozzle_mm: printer.nozzle_mm } : {}),
    ...(icon ? { icon } : {}),
    ...(qr ? { qr } : {}),
    ...(form.pockets.length ? { pockets: form.pockets.slice() } : {}),
    ...(form.bolden > 0 ? { bolden_mm: form.bolden } : {}),
    ...letterSpec(form),
    ...(back ? { back } : {}),
  };
  // rim, name and base print in the first colour, the inner field in the second
  if (spec.inlay && !spec.face_down && !spec.cut_in) {
    spec.outline = { colour: spec.colours.text };
    spec.colours = { plate: spec.colours.plate, text: spec.colours.plate };
  }
  return spec;
}

const typedLines = () => form.lines.filter((l) => l.text.trim()).map((l) => ({ text: l.text.trim(), size_mm: l.size }));
// A row of the list: its lines in the sizes set for each, and its own back when it has one.
const rowSpec = (row) => tagSpec(
  row.lines.slice(0, 3).map((text, i) => ({ text: text.trim(), size_mm: form.lines[i].size })).filter((l) => l.text),
  row.back.length ? backSpec(form, row.back) : null);

// What the live preview draws: the plate typed, the first of many names, or the kind's made-up example.
function previewSpec() {
  const rows = form.many ? manyRows().rows : [];
  if (rows.length) return { spec: rowSpec(rows[0]), caption: `Showing the first of ${rows.length} ${rows.length === 1 ? 'name' : 'names'}.` };
  const lines = form.many ? [] : typedLines();
  if (lines.length) return { spec: tagSpec(lines), caption: '' };
  return { spec: tagSpec([{ text: kindOf(form).sample, size_mm: form.lines[0].size }]), caption: '' };
}

const sampleName = () => (form.many ? (nameRows()[0] || [])[0] : form.lines[0].text.trim()) || kindOf(form).sample;

const liveWarnings = (j) => [tooBig(j.size_mm), ...j.warnings, thinLine(j)].filter(Boolean);

// A tag the printer's bed cannot take either way round.
function tooBig(size) {
  const p = (printers || []).find((x) => x.default);
  if (!p || !p.bed_known) return '';
  const [w, h] = size, [bw, bh] = p.bed_mm.map((v) => v - 10);
  if ((w <= bw && h <= bh) || (h <= bw && w <= bh)) return '';
  return `Too big to print: the plate can be at most ${Math.round(bw)} × ${Math.round(bh)} mm on this printer. Use smaller letters or more lines.`;
}

const plateName = () => (form.many ? `Batch of ${draft && draft.count ? draft.count : 'nameplates'}`
  : form.lines.map((l) => l.text.trim()).find(Boolean) || 'Nameplate');

function plainWarnings(list) {
  const out = [];
  for (const w of list || []) {
    const bed = /^No printer bed size found in profiles; using (.+)\.$/.exec(w);
    out.push(bed ? `The printer's bed size is not known, so the plates are laid out for ${bed[1]}.` : w);
  }
  return out;
}

// Thin lettering, measured against the nozzle.
function thinLine(d) {
  if (!d || !d.thin_strokes) return '';
  const mm = (v) => (Number.isFinite(Number(v)) ? `${Number(v).toFixed(2)} mm` : '');
  const stroke = mm(d.stroke_mm);
  const nozzle = mm(d.nozzle_mm);
  const tooThin = nozzle ? `thinner than a ${nozzle} nozzle prints cleanly` : 'thinner than your nozzle prints cleanly';
  if (form.many && d.count > 1) {
    const total = d.count || d.thin_count;
    const thinnest = stroke ? `; the thinnest is ${stroke}` : '';
    return `${d.thin_count} of ${total} nameplates have letter strokes ${tooThin}${thinnest}. Make the text bigger.`;
  }
  return `The thinnest letter stroke is ${stroke || 'very thin'}, ${tooThin}. Make the text bigger.`;
}

function say(kind, lines) {
  if (live) live.schedule();
  const box = $('npMsg');
  box.innerHTML = '';
  box.className = 'np-msg' + (kind ? ' ' + kind : '');
  for (const t of [].concat(lines || []).filter(Boolean)) box.append(el('p', { textContent: t }));
}

function setBusy(on, label) {
  busy = on;
  $('npPreview').disabled = on;
  for (const id of ['npSave', 'npPrint', 'npDownload']) if ($(id)) $(id).disabled = on;   // npPrint comes with the form
  $('npPreview').textContent = on && label === 'preview' ? 'Building…' : 'Show all plates';
  $('npSave').textContent = on && label === 'save' ? 'Saving…' : 'Save';
}

async function postJson(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  return { r, j };
}

// Why there is nothing to make yet, said and pointed at; '' when there is.
function notReady() {
  const problem = form.many ? namesProblem(nameRows()) : typedLines().length ? '' : 'Type some text first.';
  if (!problem) return false;
  say('bad', problem);
  const box = $(form.many ? 'npNames' : 'npL0');
  if (box) box.focus();
  return true;
}

// The tags as the view shows them, built here and kept on the server under a key. Null after saying why not.
async function build() {
  if (notReady()) return null;
  const rows = form.many ? manyRows().rows : null;
  const specs = rows ? rows.map((r) => ({ name: r.lines.find((t) => t.trim()).trim(), spec: rowSpec(r) })) : [{ name: plateName(), spec: tagSpec(typedLines()) }];
  const first = specs[0].spec;
  const header = {
    many: !!rows, colours: { ...first.colours, outline: first.outline ? first.outline.colour : '' },
    colour_change: first.colour_change, ...(rows && form.printer ? { printer: form.printer } : {}),
  };
  const made = await live.make({ job: 'pack', specs, header });
  if (made.error) { say('bad', made.error); return null; }
  let r;
  let j;
  try {
    r = await fetch('/api/nameplate/draft', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: made.body });
    j = await r.json().catch(() => ({}));
  } catch {
    say('bad', 'Could not reach the server. Check the connection and try again.');
    return null;
  }
  if (!r.ok || !j.key) {
    say('bad', j.message || j.error || `The plate could not be made (${r.status}).`);
    return null;
  }
  const thin = made.notes.filter((n) => n.thin_strokes);
  const worst = thin.sort((a, b) => a.stroke_mm - b.stroke_mm)[0];
  draft = {
    key: j.key, size_mm: made.notes[0].size_mm, count: j.count, plates: j.plates, pockets: made.notes[0].pockets,
    too_big: rows ? '' : tooBig(made.notes[0].size_mm),
  };
  draft.warnings = [...new Set([draft.too_big, ...plainWarnings(j.warnings), ...made.notes.flatMap((n) => n.warnings),
    worst ? thinLine({ ...worst, thin_count: thin.length, count: made.notes.length }) : ''])].filter(Boolean);
  return draft;
}

function sizeLine(d) {
  if (form.many) {
    if (!d.count) return '';
    const n = `${d.count} ${d.count === 1 ? 'nameplate' : 'nameplates'}`;
    return `${n} on ${d.plates} ${d.plates === 1 ? 'plate' : 'plates'}.`;
  }
  const s = d && d.size_mm;
  return s && s.length >= 2 ? `The plate is ${Math.round(s[0])} × ${Math.round(s[1])} mm.` : '';
}

// What sits in the back of the plate, from the pockets that were placed.
function pocketLine(d) {
  const ps = d && d.pockets;
  if (!ps || !ps.length) return '';
  const WORDS = { 1: 'one', 2: 'two', 3: 'three', 4: 'four' };
  const said = (p) => {
    const n = p.count || (p.centers_mm ? p.centers_mm.length : 1);
    const name = /magnet$/.test(p.label || '') ? `${p.label}s` : (p.label || 'pocket');
    return `${WORDS[n] || n} ${name}`;
  };
  return `On the back: ${ps.map(said).join(' and ')}.`;
}

// Every name laid out on the printer's plates, in the viewer. One tag needs none of this: it is in the view already.
async function preview() {
  if (busy || !form.many) return;
  setBusy(true, 'preview');
  say('', 'Laying out the nameplates… a long list can take a little while.');
  const d = await build();
  setBusy(false);
  if (!d) return;
  say(d.warnings.length ? 'warn' : 'ok', [...d.warnings, pocketLine(d), sizeLine(d)]);
  if (d.warnings.length) toast(d.warnings[0], 6000);
  // the browser's (or the phone's) Back closes the viewer, not the whole form
  const closed = backCloses(() => { if (!$('viewer').hidden) $('vclose').click(); });
  hooks.openViewer(plateName() + '.3mf', {
    draft: d.key,
    view: form.face_down ? 'under' : '',
    onClose: () => {
      closed();
      if (!$('np').hidden) $('npPreview').focus();
    },
  });
}

async function save(queue = false) {
  if (busy) return;
  setBusy(true, 'save');
  say('', 'Saving…');
  const d = await build();
  if (!d) { setBusy(false); return; }
  let res;
  try {
    res = await postJson('/api/nameplate/save', form.many ? { key: d.key } : { key: d.key, name: plateName() });
  } catch {
    setBusy(false);
    say('bad', 'Could not reach the server. Check the connection and try again.');
    return;
  }
  setBusy(false);
  const { r, j } = res;
  if (!r.ok || !j.path) {
    // a read-only library sends a plain message beside its code; show the words, never the code
    say('bad', j.message || (j.error && j.error !== 'read_only' ? j.error : '') || `The plate could not be saved (${r.status}).`);
    return;
  }
  say(d.too_big ? 'warn' : 'ok', [d.too_big, `Saved as ${j.path}.`]);
  if (d.too_big) toast(`Saved. ${d.too_big}`, 8000);
  else if (!queue) toast(form.many ? 'Nameplates saved to the library' : 'Nameplate saved to the library');
  if (queue) await addToQueue(j.path, j.swaps);
  else go(viewHash(j.path));
}

// ------------------------------------------------------------------ Fields
const LINE_LABELS = ['First line', 'Second line', 'Third line'];

function stepper(i) {
  const l = form.lines[i];
  const label = LINE_LABELS[i];
  const val = el('output', { class: 'np-size', textContent: `${l.size} mm` });
  const step = (d) => {
    l.size = Math.min(MAX_MM, Math.max(MIN_MM, l.size + d));
    val.textContent = `${l.size} mm`;
    dn.disabled = l.size <= MIN_MM;
    up.disabled = l.size >= MAX_MM;
  };
  const dn = el('button', { type: 'button', class: 'mini np-step', textContent: '−', 'aria-label': `Smaller letters on the ${label.toLowerCase()}` });
  const up = el('button', { type: 'button', class: 'mini np-step', textContent: '+', 'aria-label': `Bigger letters on the ${label.toLowerCase()}` });
  dn.onclick = () => step(-1);
  up.onclick = () => step(1);
  step(0);
  return el('div', { class: 'np-stepper', role: 'group', 'aria-label': `Letter height, ${label.toLowerCase()}` },
    el('span', { class: 'np-steplab', textContent: form.many ? `${label}, letter height` : 'Letter height' }), dn, val, up);
}

// The name, and a line more when it is asked for.
function nameBlock() {
  const used = form.lines.reduce((n, l, i) => (l.text.trim() ? i + 1 : n), 1);
  const inputs = form.lines.map((l, i) => {
    const input = el('input', {
      id: 'npL' + i, type: 'text', value: l.text, maxLength: 60, autocomplete: 'off', enterKeyHint: 'done', hidden: i >= used,
      placeholder: i ? LINE_LABELS[i] : form.kind === 'pet' ? 'Pet’s name' : 'Name', 'aria-label': i ? LINE_LABELS[i] : 'Name',
    });
    input.oninput = () => { l.text = input.value; };
    input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); input.blur(); } };
    return input;
  });
  const add = el('button', { type: 'button', class: 'mini np-add', textContent: '+ Line', 'aria-label': 'Add a line', hidden: used >= inputs.length });
  add.onclick = () => {
    const next = inputs.find((x) => x.hidden);
    next.hidden = false;
    add.hidden = !inputs.some((x) => x.hidden);
    next.focus();
  };
  return el('div', { class: 'np-field' }, el('div', { class: 'np-stack' }, ...inputs), add);
}

// Thicker letters, in whole tenths up to the 0.5 mm the server allows.
const boldenText = (v) => (v > 0 ? `+${v.toFixed(1)} mm` : 'Off');

function boldenRow() {
  const val = el('output', { class: 'np-size', textContent: boldenText(form.bolden) });
  const rng = el('input', {
    type: 'range', id: 'npBolden', min: '0', max: String(Math.round(MAX_BOLDEN * 10)), step: '1',
    value: String(Math.round(form.bolden * 10)), 'aria-describedby': 'npBoldenNote',
  });
  rng.oninput = () => { form.bolden = Number(rng.value) / 10; val.textContent = boldenText(form.bolden); };
  return el('div', { class: 'np-bolden' },
    el('label', { class: 'np-lab', htmlFor: 'npBolden', textContent: 'Letter boldness' }),
    el('div', { class: 'np-range' }, rng, val),
    el('small', { id: 'npBoldenNote', textContent: 'Thicker letters, for small text or a fine nozzle. Off keeps the letters as drawn.' }));
}

// "12 names", or what is wrong with the list, under the box as it is typed
function countLine(out) {
  const rows = nameRows();
  const problem = rows.length ? namesProblem(rows) : '';
  out.classList.toggle('bad', !!problem);
  const head = manyRows().headed ? ' (the heading row is left out)' : '';
  out.textContent = problem || (rows.length ? `${rows.length} ${rows.length === 1 ? 'name' : 'names'}${head}` : 'No names yet');
}

function printerLabel(p) {
  const bits = [];
  if (p.bed_known && p.bed_mm) bits.push(`bed ${Math.round(p.bed_mm[0])} × ${Math.round(p.bed_mm[1])} mm`);
  if (Number.isFinite(Number(p.nozzle_mm))) bits.push(`nozzle ${Number(p.nozzle_mm)} mm`);
  return (p.printer || p.id) + (bits.length ? ` (${bits.join(', ')})` : '');
}

async function loadPrinters() {
  if (printers) return printers;
  try {
    const r = await fetch('/api/nameplate/printers');
    const j = await r.json();
    printers = Array.isArray(j.printers) ? j.printers : [];
  } catch {
    return [];   // try again next time the list is shown
  }
  return printers;
}

async function loadIconChoices() {
  if (iconChoices) return iconChoices;
  try {
    const r = await fetch('/api/nameplate/icons');
    const j = await r.json();
    iconChoices = Array.isArray(j.icons) ? j.icons : [];
  } catch {
    return [];   // try again next time the picker is shown
  }
  return iconChoices;
}

const iconLabel = (name) => {
  const c = (iconChoices || []).find((x) => x.name === name);
  return (c && c.label) || String(name || '').replace(/_/g, ' ') || 'Icon';
};

// The printer the plates are laid out for: a picker when there are several, its name when there is one.
function printerRow() {
  const wrap = el('div', { class: 'np-printer' });
  loadPrinters().then((list) => {
    if (!list.length) return;
    if (!list.some((p) => p.id === form.printer)) form.printer = (list.find((p) => p.default) || list[0]).id;
    if (list.length === 1) {
      wrap.append(el('div', { class: 'np-lab', textContent: 'Plates for' }), el('div', { class: 'np-pname', textContent: printerLabel(list[0]) }));
      return;
    }
    const sel = el('select', { id: 'npPrinter', class: 'np-select' });
    for (const p of list) sel.append(el('option', { value: p.id, textContent: printerLabel(p), selected: p.id === form.printer }));
    sel.onchange = () => { form.printer = sel.value; };
    wrap.append(el('label', { class: 'np-lab', htmlFor: 'npPrinter', textContent: 'Plates for this printer' }), sel);
  });
  return wrap;
}

function namesBlock() {
  const box = el('textarea', {
    id: 'npNames', class: 'np-names', value: form.names, rows: 10, spellcheck: false, autocomplete: 'off',
    placeholder: 'Sam Rivers\nAlex Moreno, Team Blue\nJo Park, Coach, Since 2019',
  });
  const out = el('p', { class: 'np-count', id: 'npCount', 'aria-live': 'polite' });
  box.oninput = () => { form.names = box.value; countLine(out); };
  box.onkeydown = (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); preview(); } };
  countLine(out);

  // read in the browser
  const file = el('input', { type: 'file', id: 'npFile', accept: '.csv,.txt,.tsv,text/csv,text/plain', hidden: true });
  file.onchange = async () => {
    const f = file.files && file.files[0];
    file.value = '';
    if (!f) return;
    if (f.size > 512 * 1024) { say('bad', `${f.name} is too big for a list of names.`); return; }
    let text;
    try { text = decodeNames(await f.arrayBuffer()); } catch { say('bad', `${f.name} could not be read.`); return; }
    if (text === null) { say('bad', `${f.name} is not a text file. Save the spreadsheet as CSV and choose that file.`); return; }
    form.names = text.replace(/\r\n?/g, '\n').replace(/\n+$/, '');
    box.value = form.names;
    countLine(out);
    const n = nameRows().length;
    say('', `Read ${n} ${n === 1 ? 'name' : 'names'} from ${f.name}. Check the list.`);
  };
  const pick = el('button', { type: 'button', class: 'mini np-file', textContent: 'Choose CSV file' });
  pick.onclick = () => file.click();

  return el('div', { class: 'np-many' },
    el('label', { class: 'np-lab', htmlFor: 'npNames', textContent: 'Names' }),
    el('p', { class: 'np-hint', textContent: 'One nameplate per line. A comma or a tab starts the next line on the same plate, up to three lines. Put | before words for the back, such as Biscuit | 555-0142. A CSV file works too, with columns headed Name and Back.' }),
    box, out,
    el('div', { class: 'np-filerow' }, pick, file),
    printerRow());
}

// "Many names" swaps the name field for the list.
function manyTick() {
  const cb = el('input', { type: 'checkbox', id: 'npMany', checked: form.many });
  cb.onchange = () => {
    form.many = cb.checked;
    draft = null;
    say('', '');
    redraw(form.many ? 'npNames' : 'npL0');
  };
  return el('label', { class: 'np-check', htmlFor: 'npMany' }, cb, el('span', {}, el('b', { textContent: 'Many names at once' })));
}

function segmented(name, options, get, set) {
  const g = el('div', { class: 'np-seg', role: 'radiogroup', 'aria-label': name });
  const paint = () => {
    for (const b of g.children) {
      const on = b.dataset.v === String(get());
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    }
  };
  for (const [v, label] of options) {
    const b = el('button', { type: 'button', class: 'mini', role: 'radio', textContent: label });
    b.dataset.v = String(v);
    b.onclick = () => { set(v); paint(); };
    b.onkeydown = (e) => {
      const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
      if (!d) return;
      e.preventDefault();
      const i = (options.findIndex(([x]) => x === get()) + d + options.length) % options.length;
      set(options[i][0]);
      paint();
      g.children[i].focus();
    };
    g.append(b);
  }
  paint();
  return g;
}

function sameColour(a, b) {
  return a && b && a.hex.toUpperCase() === b.hex.toUpperCase() && (a.brand || '') === (b.brand || '') && (a.finish || '') === (b.finish || '');
}

function colourRow(id, label, which, options) {
  const row = el('div', { class: 'np-chips', id, role: 'radiogroup', 'aria-label': label });
  const name = el('div', { class: 'np-cname' });
  const paint = () => {
    for (const b of row.querySelectorAll('.chip')) {
      const on = sameColour(b._opt, form[which]);
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    }
    const f = form[which];
    name.textContent = f ? [f.colour, f.finish && !/^plain$/i.test(f.finish) ? f.finish : '', f.brand].filter(Boolean).join(' · ') : '';
  };
  const chip = (f) => {
    const b = el('button', { type: 'button', class: 'chip', role: 'radio', title: f.colour || f.hex },
      el('i', { style: `background:${swatchBg(f.hex)}` }), el('span', { textContent: f.colour || f.hex }));
    b._opt = f;
    b.onclick = () => { form[which] = f; paint(); };
    return b;
  };
  if (options !== PLAIN) {
    for (const [k, fs] of groupBy(options)) {
      row.append(el('div', { class: 'np-cg' }, el('div', { class: 'np-cgrp', textContent: k || 'Spools' }),
        el('div', { class: 'np-cgchips' }, ...fs.map(chip))));
    }
  } else {
    for (const f of options) row.append(chip(f));
  }
  paint();
  return el('div', { class: 'np-colour' }, el('div', { class: 'np-lab', textContent: label }), name, row);
}

function pairRow() {
  const row = el('div', { class: 'np-pairs', role: 'group', 'aria-label': 'Colours' });
  for (const p of PAIRS) {
    const on = sameColour(p.plate, form.plate) && sameColour(p.text, form.text);
    const b = el('button', { type: 'button', class: 'np-pair' + (on ? ' on' : ''), title: p.label, 'aria-label': p.label, 'aria-pressed': String(on) },
      el('i', { style: `background:linear-gradient(135deg, ${p.plate.hex} 50%, ${p.text.hex} 50%)` }));
    b.onclick = () => { Object.assign(form, { plate: p.plate, text: p.text }); redraw(); live.schedule(); };
    row.append(b);
  }
  return row;
}

// Small pictures of the designs, drawn once by the builder itself; the chosen colours paint them.
const thumbs = {};
let thumbsAsked = false;
function paintThumbs(box) {
  box.style.setProperty('--np-a', form.plate.hex);
  box.style.setProperty('--np-b', form.text.hex);
  if (!form.inlay) return;       // a plain plate keeps the outlines
  for (const b of box.children) {
    const t = thumbs[b.dataset.v];
    if (t) {
      b.innerHTML = `<svg viewBox="${t.box}" fill-rule="evenodd" aria-hidden="true"><path class="a" d="${t.plate}"/>`
        + `<path class="b" d="${t.field}"/><path class="${t.inlay ? 'a' : 'b'}" d="${t.name}"/></svg>`;
    }
  }
}

function askThumbs() {
  if (thumbsAsked) return;
  thumbsAsked = true;
  const specs = SHAPES.map(([shape]) => ({
    lines: [{ text: 'MAX', size_mm: 9 }], shape, inlay: shape !== 'letters', size: { h_mm: 35 }, margin_mm: 2, text_mm: 0.8, edge: 'round',
    ring: { pos: 'auto', d_mm: 5, edge_mm: 3 }, hole: { d_mm: 5, wall_mm: 3 },
  }));
  live.ask({ job: 'thumbs', specs }, (got) => {
    if (got.error) thumbsAsked = false;
    if (!got.thumb) return;
    thumbs[got.shape] = got.thumb;
    const box = $('npBody').querySelector('.np-shapes');
    if (box) paintThumbs(box);
  });
}

function iconCard() {
  const card = el('section', { class: 'np-card' });
  const fill = () => {
    card.innerHTML = '';
    const hint = el('p', { class: 'np-hint', textContent: 'Add a small icon beside, above or below the name, or upload a simple SVG logo with filled shapes.' });
    const sideSeg = segmented('Icon side', [['none', 'No icon'], ['left', 'Left'], ['right', 'Right'], ['above', 'Above'], ['below', 'Below']], () => form.icon_side, (v) => {
      form.icon_side = v;
      if (v !== 'none' && !form.icon && iconChoices && iconChoices.length) form.icon = { kind: 'builtin', name: iconChoices[0].name };
      fill();
    });

    const logoName = el('div', { class: 'np-logo' });
    const builtinRow = el('div', { class: 'np-icons', role: 'radiogroup', 'aria-label': 'Built-in icon' });
    for (const c of iconChoices || []) {
      const b = el('button', { type: 'button', class: 'mini np-icon', role: 'radio', title: c.label, 'aria-label': c.label });
      if (c.svg) b.innerHTML = c.svg;
      else b.textContent = c.label;
      b.dataset.v = 'builtin:' + c.name;
      b.onclick = () => {
        form.icon = { kind: 'builtin', name: c.name };
        form.icon_logo_name = '';
        if (form.icon_side === 'none') form.icon_side = form.inlay ? 'above' : 'right';
        fill();
      };
      builtinRow.append(b);
    }

    const size = el('input', {
      type: 'range', id: 'npIconSize', min: '20', max: '100', step: '5',
      value: String(Math.round(form.icon_scale * 100)), 'aria-describedby': 'npIconSizeNote',
    });
    const sizeOut = el('output', { class: 'np-size', textContent: `${Math.round(form.icon_scale * 100)}%` });
    size.oninput = () => {
      form.icon_scale = Number(size.value) / 100;
      sizeOut.textContent = `${Math.round(form.icon_scale * 100)}%`;
    };
    const sizeRow = el('div', { class: 'np-range' }, size, sizeOut);
    const sizeNote = el('small', { id: 'npIconSizeNote', textContent: 'Icon height as a share of the letter height.' });

    const file = el('input', { type: 'file', id: 'npSvg', accept: '.svg,image/svg+xml,text/plain', hidden: true });
    file.onchange = async () => {
      const f = file.files && file.files[0];
      file.value = '';
      if (!f) return;
      if (f.size > 256 * 1024) { say('bad', `${f.name} is too big for a nameplate logo.`); return; }
      let text;
      try { text = await f.text(); } catch { say('bad', `${f.name} could not be read.`); return; }
      const clean = text.replace(/^\ufeff/, '').trim();
      if (clean.length > ICON_MAX_CHARS) {
        say('bad', `${f.name} has too much detail. Save it as a simpler SVG and try again.`);
        return;
      }
      if (!/<svg\b/i.test(clean.slice(0, 8000))) {
        say('bad', `${f.name} is not an SVG logo.`);
        return;
      }
      form.icon = { kind: 'svg', svg: clean };
      form.icon_logo_name = f.name;
      if (form.icon_side === 'none') form.icon_side = 'right';
      say('', `${f.name} is ready.`);
      fill();
    };
    const pick = el('button', { type: 'button', class: 'mini np-file', textContent: 'Choose SVG logo' });
    pick.onclick = () => file.click();

    card.append(
      el('h3', { textContent: 'Icon' }),
      hint,
      sideSeg,
      logoName,
      builtinRow,
      sizeRow,
      sizeNote,
      el('div', { class: 'np-filerow' }, pick, file),
    );

    const hasSide = form.icon_side !== 'none';
    const hasIcon = hasSide && !!form.icon;
    builtinRow.hidden = !hasSide;
    sizeRow.hidden = !hasSide;
    sizeNote.hidden = !hasSide;
    pick.hidden = !hasSide;
    logoName.textContent = hasIcon
      ? (form.icon.kind === 'svg' ? (form.icon_logo_name || 'SVG logo') : iconLabel(form.icon.name))
      : (hasSide ? 'Pick an icon or choose an SVG logo.' : '');
    for (const b of builtinRow.querySelectorAll('.np-icon')) {
      const on = hasIcon && form.icon.kind === 'builtin' && b.dataset.v === 'builtin:' + form.icon.name;
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    }
  };
  fill();
  return card;
}

// The preview stays put while the form beside it is drawn again.
function skeleton() {
  const body = $('npBody');
  if (live) return body.querySelector('.np-form');
  live = createLive({
    placeBack: (at) => { form.backAt = at; },
    placed: () => !!form.backAt,
    spec: previewSpec,
    warnings: liveWarnings,
    facts: () => ({ spools: [form.plate, form.text], many: form.many }),
  });
  const formBox = el('div', { class: 'np-form' });
  body.replaceChildren(el('div', { class: 'np-wrap' }, formBox, el('div', { class: 'np-preview' }, live.el, live.notes)));
  for (const type of ['input', 'change', 'click', 'keyup']) formBox.addEventListener(type, () => live.schedule());
  return formBox;
}

async function render() {
  const [data] = await Promise.all([loadFilaments(), loadIconChoices(), loadFonts(), loadPrinters()]);
  if ($('np').hidden) return;
  const spools = ((data && data.filaments) || []).filter(usable).filter((f) => hexOk(f.hex));
  const options = spools.length ? spools : PLAIN;
  // keep a pick that still exists; otherwise dark plate and light letters, so the letters can be read
  const has = (f) => f && (f.ready || options.some((o) => sameColour(o, f)));
  if (form.inlay && !form.plate && !form.text) Object.assign(form, { plate: PAIRS[0].plate, text: PAIRS[0].text });
  const byLum = [...options].sort((a, b) => lum(a.hex) - lum(b.hex));
  if (!has(form.plate)) form.plate = byLum[0];
  if (!has(form.text)) {
    const [dark, light] = [byLum[0], byLum[byLum.length - 1]];
    form.text = Math.abs(lum(light.hex) - lum(form.plate.hex)) >= Math.abs(lum(dark.hex) - lum(form.plate.hex)) ? light : dark;
  }

  const formBox = skeleton();
  $('npPreview').hidden = !form.many;
  offerFiles(form.many);

  const qrInput = el('input', {
    id: 'npQr', type: 'text', value: form.qr, maxLength: QR_MAX_CHARS, autocomplete: 'off',
    placeholder: 'A link or a short note', enterKeyHint: 'done',
  });
  qrInput.oninput = () => { form.qr = qrInput.value; };
  qrInput.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); qrInput.blur(); } };
  const qrRow = el('div', { class: 'np-line' },
    el('label', { class: 'np-lab', htmlFor: 'npQr', textContent: 'QR on the back (optional)' }),
    qrInput);
  const qrHint = el('p', {
    class: 'np-hint',
    textContent: 'A link or a short note cut into the back of the plate. With “Fits the text” as the size, the plate grows to make room; a set size has to be big enough. Leave it empty for no code.',
  });

  const pocketRows = el('div', {});
  const pocketHint = el('p', { class: 'np-hint' });
  const pocketBoxes = [];
  const paintPockets = () => {
    const full = form.pockets.length >= POCKET_MAX;
    for (const [id, cb] of pocketBoxes) {
      const on = form.pockets.includes(id);
      cb.checked = on;
      cb.disabled = !on && full;
    }
    pocketHint.textContent = full ? POCKET_FULL_HINT : POCKET_HINT;
  };
  for (const [id, label] of POCKET_SIZES) {
    const cb = el('input', { type: 'checkbox', id: 'npPocket' + id, checked: form.pockets.includes(id) });
    cb.onchange = () => {
      const at = form.pockets.indexOf(id);
      if (cb.checked && at < 0) form.pockets.push(id);
      else if (!cb.checked && at >= 0) form.pockets.splice(at, 1);
      paintPockets();
    };
    pocketBoxes.push([id, cb]);
    pocketRows.append(el('label', { class: 'np-check', htmlFor: 'npPocket' + id }, cb,
      el('span', {}, el('b', { textContent: label }))));
  }
  paintPockets();

  const fields = shapeFields(form, { el, segmented });
  fields.ring.hidden = form.fixing !== 'keyring';
  const card = (title, ...kids) => el('section', { class: 'np-card' }, el('h3', { textContent: title }), ...kids);
  const shape = card('Shape and size', fields.sizing);
  const hint = el('p', { class: 'np-hint', textContent: HANG_HINT[form.fixing] });
  const seg = segmented('Hang it with', HANG, () => form.fixing, (v) => {
    form.fixing = v;
    hint.textContent = HANG_HINT[v];
    fields.ring.hidden = v !== 'keyring';
  });
  seg.classList.add('np-hang');
  const hang = card('Hang it with', seg, hint, fields.ring);
  const textMm = el('input', { id: 'npTextMm', type: 'number', min: 0.4, max: 5, step: 0.1, value: form.textMm, inputMode: 'decimal' });
  textMm.oninput = () => { form.textMm = textMm.value; };
  const body3 = card('Plate', fields.body,
    el('div', { class: 'np-nums' }, el('label', { class: 'np-num', htmlFor: 'npTextMm' }, el('span', { textContent: 'Letters stand out, mm' }), textMm)),
    boldenRow());
  const qr = card('QR code', qrRow, qrHint);
  const pockets = card('Pockets on the back', pocketRows, pocketHint);

  const swapCb = el('input', { type: 'checkbox', id: 'npColourChange', checked: form.colour_change });
  swapCb.onchange = () => { form.colour_change = swapCb.checked; };
  const swapLabel = el('label', { class: 'np-check', htmlFor: 'npColourChange' }, swapCb,
    el('span', {}, el('b', { textContent: 'Swap filament where the letters start (one-head printers)' })));
  const swapNote = el('p', { class: 'np-hint' });
  const paintSwap = () => {
    swapLabel.hidden = form.face_down || form.cut_in;
    swapNote.hidden = !swapLabel.hidden;
    swapNote.textContent = form.cut_in ? 'Cut-in letters have no filament swap to make.'
      : 'Face down prints both colours in the first layers, so there is no filament swap to make.';
  };
  paintSwap();

  const lettering = letterCards(form, { el, segmented, say, onStyle: paintSwap, sample: sampleName });
  fields.shapes.addEventListener('click', lettering.paintStyle);   // the curve is for round tags only
  shape.addEventListener('change', (e) => { if (e.target.id === 'npInlay') redraw('npInlay'); });   // the colours change their names

  const name = form.many ? namesBlock() : nameBlock();
  name.addEventListener('input', () => lettering.paintWords());   // the fonts show the name typed

  const colours = card('Colours',
    spools.length ? null : el('p', { class: 'np-hint' }, 'No spools set up yet, so here are two plain colours. ',
      el('a', { href: '#f', textContent: 'Add your spools under Filaments' }), ' to pick from what you own.'),
    colourRow('npPlateCol', form.inlay ? 'Base, rim and name' : 'Plate colour', 'plate', options),
    colourRow('npTextCol', form.inlay ? 'Inner field' : 'Letter colour', 'text', options),
    swapLabel,
    swapNote);

  const queue = el('button', { type: 'button', id: 'npPrint', class: 'mini np-file', textContent: 'Save and queue', onclick: () => save(true) });
  const heights = form.inlay ? null : card('Letter height', stepper(0), stepper(1), stepper(2));
  const more = el('details', { class: 'np-more', open: moreOpen },
    el('summary', { textContent: 'More' }),
    el('div', { class: 'np-filerow' }, queue), manyTick(),
    shape, hang, colours, heights, lettering.back, iconCard(),
    card('Lettering and fonts', lettering.ownFont), lettering.letters, body3, qr, pockets, styleCard());
  more.ontoggle = () => { moreOpen = more.open; };

  const row = (label, node) => el('div', { class: 'np-row' }, el('div', { class: 'np-lab', textContent: label }), node);
  const main = el('div', { class: 'np-main' },
    row('Name', name),
    row('Shape', fields.shapes),
    form.kind === 'pet' ? row('Size', fields.tags) : null,
    row('Colours', pairRow()),
    row('Font', lettering.font),
    form.many ? null : row('Back', lettering.backLines));

  const kind = $('npKind');
  kind.replaceChildren(...KINDS.map((k) => el('option', { value: k.id, textContent: k.label, selected: k.id === form.kind })));
  kind.onchange = () => { applyKind(form, kind.value); redraw('npKind'); };

  const fontsAt = formBox.querySelector('.np-fonts');
  const scrolled = fontsAt ? fontsAt.scrollLeft : 0;
  formBox.replaceChildren(main, more);
  lettering.font.firstElementChild.scrollLeft = scrolled;
  paintThumbs(fields.shapes);
  formBox.onclick = () => paintThumbs(fields.shapes);
  const first = !built;
  built = true;
  live.paintFacts();
  live.schedule(0);
  setTimeout(askThumbs, 200);     // after the tag itself
  if (first && matchMedia('(pointer: fine)').matches) $('npL0')?.focus({ preventScroll: true });
}

// Draw the form again after many values changed at once, and keep the keyboard where it was.
async function redraw(focusId) {
  await render();
  const b = $(focusId);
  if (b) b.focus({ preventScroll: true });
}

function styleCard() {
  const button = (id, label, onclick) => el('button', { type: 'button', id, class: 'mini', textContent: label, onclick });
  return el('div', { class: 'np-styles' },
    button('npStyleSave', 'Save as my style', () => {
      if (!saveStyle(form)) { say('bad', 'This browser would not keep the style.'); return; }
      toast('Saved as your style');
      redraw('npStyleUse');
    }),
    savedStyle() ? button('npStyleUse', 'Use my style', () => { useStyle(form); redraw('npStyleUse'); }) : null,
    button('npStyleReset', 'Reset to default', () => { applyKind(form, form.kind); redraw('npStyleReset'); }));
}

// A spool's two-colour tag: its name on a plate of its own colour, the label's code on the back.
export function tagForSpool(spool, url) {
  const texts = [spool.colour, [spool.material, spool.finish === 'plain' ? '' : spool.finish].filter(Boolean).join(' '), spool.brand];
  applyKind(form, 'keychain');
  form.lines = [10, 7, 6].map((size, i) => ({ text: String(texts[i] || '').slice(0, 40), size }));
  Object.assign(form, { ...SHAPE_DEFAULTS, ...LETTER_DEFAULTS, back: [...LETTER_DEFAULTS.back], plateMm: 2, edge: 'square', shape: 'rounded', many: false, fixing: 'keyring', icon_side: 'none', qr: url, spoolQr: url, pockets: [], plate: hexOk(spool.hex) ? spool : null, text: null });
  draft = null;
  go('#np');
}

export async function openNameplate() {
  $('np').hidden = false;
  if (!built) await render();
  else render();
}

export function initNameplate() {
  $('npclose').onclick = () => back('#/');
  $('npPreview').onclick = preview;
  $('npSave').onclick = () => save();
  const working = async (make) => {
    if (busy) return null;
    setBusy(true, 'file');
    say('', 'Making the file…');
    try { return await make(); } finally { setBusy(false); }
  };
  initFiles(() => working(async () => {
    const d = await build();
    if (!d) return null;
    say(d.warnings.length ? 'warn' : '', d.warnings);
    return { key: d.key, name: form.many ? '' : plateName() };
  }), (kind, tol) => working(async () => {
    if (form.many) { say('bad', 'This file is made for one nameplate at a time. Turn off Many names.'); return null; }
    if (notReady()) return null;
    const spec = tagSpec(typedLines());
    const made = await live.make({ job: kind, spec, tol, colours: spec.colours });
    say(made.error ? 'bad' : '', made.error);
    return made.error ? null : { file: made.file, paint: made.paint, name: plateName().replace(/[\\/:*?"<>|]+/g, '-') };
  }), (message) => say('bad', message));
  $('plateBtn').onclick = () => go('#np');
}
