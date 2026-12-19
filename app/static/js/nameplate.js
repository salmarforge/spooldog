// The Nameplate sheet (#np): up to three lines of text on a two-colour plate. Preview builds a draft on the
// server and shows it in the viewer; Save to library writes it into the library and opens it like any model.
// The fields live in this module, so they are still there after the viewer, or after leaving and coming back.

import { $, viewHash, usable, swatchBg } from './utils.js';
import { loadFilaments, go, back, hooks } from './api.js';
import { toast } from './ui.js';
import { groupBy } from './sheets.js';

const MIN_MM = 4;
const MAX_MM = 40;
const HOLE = { d_mm: 4, wall_mm: 3 };
// Used when no spools are set up: the server's own two plain colours.
const PLAIN = [
  { hex: '#2B2B2E', colour: 'Dark grey' },
  { hex: '#F0F0EA', colour: 'Off-white' },
];

const form = {
  lines: [{ text: '', size: 14 }, { text: '', size: 9 }, { text: '', size: 7 }],
  shape: 'rounded',
  hole: false,
  colour_change: true,
  plate: null,   // { hex, colour, ... }
  text: null,
};
let draft = null;      // { key, spec: JSON string it was built from, size_mm, warnings }
let busy = false;
let built = false;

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

function spec() {
  return {
    lines: form.lines.filter((l) => l.text.trim()).map((l) => ({ text: l.text.trim(), size_mm: l.size })),
    shape: form.shape,
    hole: form.hole ? { ...HOLE } : null,
    colour_change: form.colour_change,
    colours: { plate: form.plate ? form.plate.hex : PLAIN[0].hex, text: form.text ? form.text.hex : PLAIN[1].hex },
  };
}

const plateName = () => form.lines.map((l) => l.text.trim()).find(Boolean) || 'Nameplate';

// "Skipped unsupported character 'X'" from the server becomes one plain sentence.
function plainWarnings(list) {
  const skipped = [];
  const other = [];
  for (const w of list || []) {
    const m = /^Skipped unsupported character '(.+)'$/.exec(w);
    if (m) { if (!skipped.includes(m[1])) skipped.push(m[1]); } else other.push(w);
  }
  const out = [];
  if (skipped.length) {
    out.push(`${skipped.length === 1 ? 'This letter is' : 'These letters are'} not in the lettering and ${skipped.length === 1 ? 'was' : 'were'} left out: ${skipped.join(' ')}`);
  }
  return out.concat(other);
}

function say(kind, lines) {
  const box = $('npMsg');
  box.innerHTML = '';
  box.className = 'np-msg' + (kind ? ' ' + kind : '');
  for (const t of [].concat(lines || []).filter(Boolean)) box.append(el('p', { textContent: t }));
}

function setBusy(on, label) {
  busy = on;
  $('npPreview').disabled = on;
  $('npSave').disabled = on;
  $('npPreview').textContent = on && label === 'preview' ? 'Building…' : 'Preview';
  $('npSave').textContent = on && label === 'save' ? 'Saving…' : 'Save to library';
}

async function postJson(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  return { r, j };
}

// Build (or reuse) the draft for what is in the fields now. Returns the draft or null after saying why.
async function build() {
  const s = spec();
  if (!s.lines.length) {
    say('bad', 'Type some text first.');
    $('npL0').focus();
    return null;
  }
  // always ask the server: it reuses a draft it still has, and rebuilds one it has pruned
  const key = JSON.stringify(s);
  let res;
  try {
    res = await postJson('/api/nameplate/preview', s);
  } catch {
    say('bad', 'Could not reach the server. Check the connection and try again.');
    return null;
  }
  const { r, j } = res;
  if (!r.ok || !j.key) {
    say('bad', j.message || j.error || `The plate could not be made (${r.status}).`);
    return null;
  }
  draft = { key: j.key, spec: key, size_mm: j.size_mm, warnings: plainWarnings(j.warnings) };
  return draft;
}

function sizeLine(d) {
  const s = d && d.size_mm;
  return s && s.length >= 2 ? `The plate is ${Math.round(s[0])} × ${Math.round(s[1])} mm.` : '';
}

async function preview() {
  if (busy) return;
  setBusy(true, 'preview');
  say('', 'Building the plate…');
  const d = await build();
  setBusy(false);
  if (!d) return;
  say(d.warnings.length ? 'warn' : 'ok', [...d.warnings, sizeLine(d)]);
  if (d.warnings.length) toast(d.warnings[0], 6000);
  // the viewer's draft mode: its back button closes it and comes back here with the fields kept
  hooks.openViewer(plateName() + '.3mf', {
    draft: d.key,
    onClose: () => { if (!$('np').hidden) $('npPreview').focus(); },
  });
}

async function save() {
  if (busy) return;
  setBusy(true, 'save');
  say('', 'Saving…');
  const d = await build();
  if (!d) { setBusy(false); return; }
  let res;
  try {
    res = await postJson('/api/nameplate/save', { key: d.key, name: plateName() });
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
  say('ok', `Saved as ${j.path}.`);
  toast('Nameplate saved to the library');
  go(viewHash(j.path));
}

// ------------------------------------------------------------------ Fields
function lineRow(i) {
  const l = form.lines[i];
  const label = ['First line', 'Second line', 'Third line'][i];
  const input = el('input', {
    id: 'npL' + i, type: 'text', value: l.text, maxLength: 60, autocomplete: 'off',
    placeholder: i === 0 ? 'Your name' : 'Optional', enterKeyHint: 'done',
  });
  input.oninput = () => { l.text = input.value; };
  input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); preview(); } };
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
  return el('div', { class: 'np-line' },
    el('label', { class: 'np-lab', htmlFor: 'npL' + i, textContent: label }),
    input,
    el('div', { class: 'np-stepper', role: 'group', 'aria-label': `Letter height, ${label.toLowerCase()}` },
      el('span', { class: 'np-steplab', textContent: 'Letter height' }), dn, val, up));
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

async function render() {
  const body = $('npBody');
  const data = await loadFilaments();
  if ($('np').hidden) return;
  const spools = ((data && data.filaments) || []).filter(usable).filter((f) => hexOk(f.hex));
  const options = spools.length ? spools : PLAIN;
  // keep a pick that still exists; otherwise dark plate and light letters, so the letters can be read
  const has = (f) => f && options.some((o) => sameColour(o, f));
  const byLum = [...options].sort((a, b) => lum(a.hex) - lum(b.hex));
  if (!has(form.plate)) form.plate = byLum[0];
  if (!has(form.text)) form.text = byLum[byLum.length - 1];

  const text = el('section', { class: 'np-card' }, el('h3', { textContent: 'Text' }),
    el('p', { class: 'np-hint', textContent: 'Up to three lines. Empty lines are left out.' }),
    lineRow(0), lineRow(1), lineRow(2));

  const plate = el('section', { class: 'np-card' }, el('h3', { textContent: 'Plate' }),
    el('div', { class: 'np-lab', textContent: 'Shape' }),
    segmented('Plate shape', [['rounded', 'Rounded corners'], ['oval', 'Oval']], () => form.shape, (v) => { form.shape = v; }),
    (() => {
      const cb = el('input', { type: 'checkbox', id: 'npHole', checked: form.hole });
      cb.onchange = () => { form.hole = cb.checked; };
      return el('label', { class: 'np-check', htmlFor: 'npHole' }, cb,
        el('span', {}, el('b', { textContent: 'Keyring hole' }), el('small', { textContent: 'A small loop on the left end' })));
    })());

  const colours = el('section', { class: 'np-card' }, el('h3', { textContent: 'Colours' }),
    spools.length ? null : el('p', { class: 'np-hint' }, 'No spools set up yet, so here are two plain colours. ',
      el('a', { href: '#f', textContent: 'Add your spools under Filaments' }), ' to pick from what you own.'),
    colourRow('npPlateCol', 'Plate colour', 'plate', options),
    colourRow('npTextCol', 'Letter colour', 'text', options),
    (() => {
      const cb = el('input', { type: 'checkbox', id: 'npColourChange', checked: form.colour_change });
      cb.onchange = () => { form.colour_change = cb.checked; };
      return el('label', { class: 'np-check', htmlFor: 'npColourChange' }, cb,
        el('span', {}, el('b', { textContent: 'Swap filament where the letters start (one-head printers)' })));
    })());

  body.innerHTML = '';
  body.append(el('div', { class: 'np-grid' }, text, el('div', { class: 'np-side' }, plate, colours)));
  built = true;
}

export async function openNameplate() {
  $('np').hidden = false;
  if (!built) await render();
  else render();
}

export function initNameplate() {
  $('npclose').onclick = () => back('#/');
  $('npPreview').onclick = preview;
  $('npSave').onclick = save;
  $('plateBtn').onclick = () => go('#np');
}
