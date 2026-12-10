// Creator and licence: the edit sheet (one file, many, a folder, a pack or a catalog), the small licence badge
// (cards, the 3D view, anywhere else), and the filter chips for creator, licence and "may be sold".
//
// A subject is {path, name} (a library path) or {catalog, name} (a catalog id). To use the pieces elsewhere:
//   openCreditEditor([{ path, name }], { onChange })      the sheet for one or many paths
//   openCreditEditor([{ catalog: id, name }], { onChange })  the sheet for a catalog
//   creditBadge(credit, { creator: true })                 a badge from the compact value the server sends as "credit"
//   loadCredit({ path }) / loadCredit({ catalog })         -> {own, shown, found, badge}

import { $, enc, baseName } from './utils.js';
import { state } from './api.js';
import { toast, toastAction } from './ui.js';

export const CTEXT = {
  title: 'Creator and licence',
  menu: 'Creator and licence…',
  creator: 'Creator',
  licence: 'Licence',
  source: 'Source link',
  sell: 'Prints may be sold',
  sellYes: 'Prints may be sold',
  sellNo: 'Not for selling',
  sellUnknown: 'Selling: not known',
  chipYes: 'May be sold',
  chipNo: 'Not for selling',
  chipsLabel: 'Filter by creator and licence',
  clear: 'Clear',
  leave: 'Leave as it is',
  notSet: 'Not set',
  follow: 'Follow the licence',
  yes: 'Yes',
  no: 'No',
  otherText: 'What the licence says, in a few words',
  linkBad: 'The link must start with http:// or https://.',
  suggested: 'Suggested from the file, not checked by anyone yet',
  none: 'Nothing fits',
  noneText: 'Take a filter off to see more.',
};

async function call(url, body) {
  const r = await fetch(url, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
  return j;
}

// -> {licences: [{id, label, short, sell, note}], creators: [{creator, count}], used: [{licence, label, short, count}], sell: {yes, no, unknown}}
let summaryCache = null;
export function creditSummary(force) {
  if (!summaryCache || force) summaryCache = call('/api/credits').catch((e) => { summaryCache = null; throw e; });
  return summaryCache;
}
// -> {path | catalog, own, shown: {creator?, licence?, source?, sell}, found, badge}
export const loadCredit = ({ path, catalog }) => call('/api/credits?' + [path ? 'path=' + enc(path) : '', catalog ? 'catalog=' + enc(catalog) : ''].filter(Boolean).join('&'));
const subjectBody = (subjects) => ({
  paths: subjects.filter((s) => s.path).map((s) => s.path),
  catalogs: subjects.filter((s) => s.catalog).map((s) => s.catalog),
});

// ------------------------------------------------------------------ The badge
const sellText = (s) => (s === 'yes' ? CTEXT.sellYes : s === 'no' ? CTEXT.sellNo : CTEXT.sellUnknown);

// c: the compact value {creator?, licence?, short?, sell, auto?}. With {creator: true} the creator's name follows the badge.
export function creditBadge(c, opt = {}) {
  if (!c || (!c.licence && !c.creator && (c.sell || 'unknown') === 'unknown')) return null;
  const box = document.createElement(opt.tag || 'span');
  box.className = 'lcred' + (c.auto ? ' auto' : '');
  const said = [];
  if (c.licence || c.sell !== 'unknown') {
    const b = document.createElement('span');
    b.className = 'lbadge s-' + (c.sell || 'unknown');
    b.textContent = c.short || (c.sell === 'yes' ? CTEXT.chipYes : CTEXT.chipNo);
    box.append(b);
    if (c.short) said.push(`${CTEXT.licence}: ${c.short}`);
    said.push(sellText(c.sell));
  }
  if (c.creator) {
    said.unshift(`${CTEXT.creator}: ${c.creator}`);
    if (opt.creator) {
      const w = document.createElement('span');
      w.className = 'lby';
      w.textContent = c.creator;
      box.append(w);
    }
  }
  if (!box.childNodes.length) return null;
  if (c.auto) said.push(CTEXT.suggested);
  box.title = said.join(' · ');
  return box;
}

// Give the cards under root their badge line. items: anything with {path, credit} (a listing's or a search's rows).
export function creditCards(root, items) {
  const by = new Map();
  for (const x of items || []) if (x && x.credit && x.path) by.set(x.path, x.credit);
  if (!by.size) return;
  for (const a of root.querySelectorAll('a.card[data-path]')) {
    const c = by.get(a.dataset.path);
    if (!c || a.querySelector('.lcred')) continue;
    const b = creditBadge(c, { creator: true, tag: 'div' });
    if (b) a.append(b);
  }
}

// ------------------------------------------------------------------ Filters (one creator, one licence, sold or not)
state.creditSel = state.creditSel || {};
const low = (t) => String(t || '').toLowerCase();

export const creditActive = () => !!(state.creditSel.creator || state.creditSel.licence || state.creditSel.sell);
export function clearCredit() { state.creditSel = {}; }

// The search words for what is chosen (the exact creator is checked on the page, like tags).
export function creditQuery() {
  const s = state.creditSel;
  const out = [];
  if (s.creator) for (const w of low(s.creator).split(/\s+/).filter(Boolean)) out.push('creator:' + w);
  if (s.licence) out.push('licence:' + s.licence);
  if (s.sell) out.push('sell:' + s.sell);
  return out;
}

export function creditMatch(x) {
  const s = state.creditSel;
  if (!creditActive()) return true;
  const c = x.credit;
  if (!c) return false;
  return (!s.creator || low(c.creator) === low(s.creator)) && (!s.licence || c.licence === s.licence) && (!s.sell || c.sell === s.sell);
}

let licNames = {};
creditSummary().then((d) => { for (const l of d.licences || []) licNames[l.id] = l; }).catch(() => {});
const licShort = (id) => (licNames[id] ? licNames[id].short : id);

// "By Cog Works · CC BY · may be sold": the heading of a filtered list.
export function creditTitle() {
  const s = state.creditSel;
  return [s.creator ? `By ${s.creator}` : '', s.licence ? licShort(s.licence) : '',
    s.sell === 'yes' ? CTEXT.chipYes : s.sell === 'no' ? CTEXT.chipNo : ''].filter(Boolean).join(' · ') || 'Matches';
}

function toggle(key, val) {
  if (low(state.creditSel[key]) === low(val)) delete state.creditSel[key];
  else state.creditSel[key] = val;
}

// One row of chips. sum: {creators: [{creator, count}], used: [{licence, short, count}], sell: {yes, no}}.
export function creditChips(sum, onChange, maxCreators = 6) {
  const s = state.creditSel;
  const row = document.createElement('div');
  row.className = 'tagrow credrow';
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', CTEXT.chipsLabel);
  const mk = (label, count, on, fn, cls) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fchip' + (on ? ' on' : '') + (cls ? ' ' + cls : '');
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    const t = document.createElement('span');
    t.textContent = label;
    b.append(t);
    if (count != null) {
      const n = document.createElement('small');
      n.textContent = count;
      b.append(n);
    }
    b.onclick = () => { fn(); onChange(); };
    return b;
  };
  const sell = sum.sell || {};
  for (const [k, label] of [['yes', CTEXT.chipYes], ['no', CTEXT.chipNo]]) {
    if (sell[k] || s.sell === k) row.append(mk(label, sell[k] || null, s.sell === k, () => toggle('sell', k), 'sell-' + k));
  }
  const who = (sum.creators || []).filter((x) => x.count > 0);
  const chosen = s.creator && !who.some((x) => low(x.creator) === low(s.creator)) ? [{ creator: s.creator, count: null }] : [];
  const list = [...chosen, ...who.filter((x) => low(x.creator) === low(s.creator)), ...who.filter((x) => low(x.creator) !== low(s.creator)).slice(0, maxCreators)];
  for (const x of list) row.append(mk(x.creator, x.count, low(x.creator) === low(s.creator), () => toggle('creator', x.creator), 'who'));
  const used = sum.used || [];
  if (s.licence && !used.some((x) => x.licence === s.licence)) row.append(mk(licShort(s.licence), null, true, () => toggle('licence', s.licence)));
  for (const x of used) row.append(mk(x.short || x.label, x.count, s.licence === x.licence, () => toggle('licence', x.licence)));
  if (creditActive()) row.append(mk(CTEXT.clear, null, false, clearCredit, 'clr'));
  return row.childNodes.length ? row : null;
}

// The same row from the rows of a search (so the counts are what is on screen).
export function creditChipsFor(rows, onChange) {
  const who = new Map();
  const lic = new Map();
  const sell = { yes: 0, no: 0 };
  for (const x of rows) {
    const c = x.credit;
    if (!c || x.kind === 'folder') continue;
    if (c.creator) {
      const k = low(c.creator);
      const e = who.get(k) || { creator: c.creator, count: 0 };
      e.count++;
      who.set(k, e);
    }
    if (c.licence) {
      const e = lic.get(c.licence) || { licence: c.licence, short: c.short, count: 0 };
      e.count++;
      lic.set(c.licence, e);
    }
    if (c.sell === 'yes' || c.sell === 'no') sell[c.sell]++;
  }
  return creditChips({
    creators: [...who.values()].sort((a, b) => b.count - a.count || a.creator.localeCompare(b.creator)),
    used: [...lic.values()].sort((a, b) => b.count - a.count),
    sell,
  }, onChange);
}

// Home: chips for the whole library, under the tag chips. onPick opens the filtered list.
export function homeCredits(box, onPick) {
  creditSummary(true).then((d) => {
    if (!box.isConnected) return;
    const row = creditChips(d, onPick, 5);
    if (row) box.append(row);
  }).catch(() => {});
}

// ------------------------------------------------------------------ The edit sheet
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

function field(label, control, id) {
  const w = el('div', 'cr-field');
  const l = el('label', '', label);
  l.htmlFor = id;
  control.id = id;
  const hint = el('small', 'cr-hint');
  w.append(l, control, hint);
  return { w, hint };
}

const okLink = (v) => {
  if (!v) return true;
  if (/[\s<>"'`\\]/.test(v)) return false;
  try { const u = new URL(v); return (u.protocol === 'http:' || u.protocol === 'https:') && !!u.hostname && !u.username; } catch { return false; }
};

function whereFrom(x) {
  if (!x || x.via === 'own') return '';
  const n = x.from ? baseName(x.from) : '';
  if (x.via === 'folder') return `From the folder “${n}”`;
  if (x.via === 'catalog') return 'From its catalog';
  if (x.via === 'file') return x.from && x.from !== curPath ? `Found in “${n}”` : 'Found in the file';
  if (x.via === 'name') return x.from && x.from !== curPath ? `From the name of “${n}”` : 'From the file name';
  if (x.via === 'readme') return `From a readme in “${n}”`;
  return '';
}
let curPath = '';
let seq = 0;

export async function openCreditEditor(subjects, opt = {}) {
  subjects = (subjects || []).filter((s) => s && (s.path || s.catalog));
  if (!subjects.length) return;
  const many = subjects.length > 1;
  const one = many ? null : subjects[0];
  curPath = one && one.path ? one.path : '';
  const uid = 'cr' + (++seq);

  const d = el('dialog', 'dlg tagdlg creddlg');
  d.setAttribute('aria-label', CTEXT.title);
  const f = el('form');
  f.method = 'dialog';
  f.noValidate = true;
  const head = el('div', 'td-head');
  head.append(el('h3', '', CTEXT.title), el('small', '', many ? `${subjects.length} selected` : one.name || baseName(one.path || '') || 'Catalog'));
  const body = el('div', 'cr-body');
  body.textContent = 'Loading…';
  const row = el('div', 'dbtns');
  const cancel = el('button', '', 'Cancel');
  cancel.type = 'button';
  const save = el('button', 'go', 'Save');
  save.type = 'submit';
  save.disabled = true;
  row.append(cancel, save);
  f.append(head, body, row);
  d.append(f);
  document.body.append(d);
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => d.remove();
  cancel.onclick = () => d.close();
  f.onsubmit = (e) => e.preventDefault();
  d.showModal();

  let sum;
  let info = null;
  try {
    [sum, info] = await Promise.all([creditSummary(true), many ? null : loadCredit(one)]);
  } catch (e) {
    body.textContent = `Could not load this (${e.message}).`;
    return;
  }
  const own = (info && info.own) || {};
  const shown = (info && info.shown) || {};
  const lics = sum.licences || [];
  const lic = (id) => lics.find((l) => l.id === id);

  // Creator
  const who = el('input');
  who.type = 'text';
  who.autocomplete = 'off';
  who.maxLength = 80;
  who.value = own.creator || '';
  who.placeholder = many ? CTEXT.leave : (shown.creator && shown.creator.via !== 'own' ? shown.creator.value : 'Who made it');
  const fWho = field(CTEXT.creator, who, uid + 'w');
  const sugg = el('div', 'tsugg');
  fWho.w.append(sugg);

  // Licence
  const sel = el('select');
  const opt0 = el('option', '', many ? CTEXT.leave : (shown.licence && shown.licence.via !== 'own' ? `${shown.licence.label} (not set here)` : CTEXT.notSet));
  opt0.value = '';
  sel.append(opt0);
  for (const l of lics) {
    const o = el('option', '', l.label);
    o.value = l.id;
    sel.append(o);
  }
  sel.value = own.licence || '';
  const fLic = field(CTEXT.licence, sel, uid + 'l');
  const other = el('input');
  other.type = 'text';
  other.maxLength = 120;
  other.placeholder = CTEXT.otherText;
  other.setAttribute('aria-label', CTEXT.otherText);
  other.value = own.licenceText || '';
  fLic.w.insertBefore(other, fLic.hint);

  // Source link
  const link = el('input');
  link.type = 'url';
  link.inputMode = 'url';
  link.autocomplete = 'off';
  link.autocapitalize = 'off';
  link.spellcheck = false;
  link.maxLength = 500;
  link.value = own.source || '';
  link.placeholder = many ? CTEXT.leave : (shown.source && shown.source.via !== 'own' ? shown.source.value : 'https://…');
  const fLink = field(CTEXT.source, link, uid + 's');
  const open = el('a', 'cr-open', 'Open the link');
  open.target = '_blank';
  open.rel = 'noopener noreferrer nofollow';
  fLink.w.append(open);

  // Prints may be sold
  const sellBox = el('div', 'cr-seg');
  sellBox.setAttribute('role', 'radiogroup');
  sellBox.setAttribute('aria-label', CTEXT.sell);
  let sellVal = many ? 'leave' : (own.sell || '');
  const sellOpts = [...(many ? [['leave', CTEXT.leave]] : []), ['', CTEXT.follow], ['yes', CTEXT.yes], ['no', CTEXT.no]];
  const sellBtns = sellOpts.map(([v, label]) => {
    const b = el('button', '', label);
    b.type = 'button';
    b.setAttribute('role', 'radio');
    b.onclick = () => { sellVal = v; draw(); };
    sellBox.append(b);
    return [v, b];
  });
  const fSell = el('div', 'cr-field');
  const sellHint = el('small', 'cr-hint');
  fSell.append(el('label', '', CTEXT.sell), sellBox, sellHint);

  // What the file itself says, one tap to take it over
  const found = (info && info.found) || {};
  const offer = el('div', 'cr-found');
  const canUse = () => !many && ((found.creator && !who.value.trim()) || (found.licence && !sel.value) || (found.source && !link.value.trim()));
  if (!many && (found.creator || found.licence || found.source)) {
    const parts = [found.creator, found.licence ? (found.licenceText || (lic(found.licence) || {}).label) : '', found.source ? 'a link' : ''].filter(Boolean);
    const viaText = { file: 'The file says', name: 'The file name says', readme: 'Its readme says' }[Object.values(info.foundVia || {})[0]] || 'The file says';
    offer.append(el('span', '', `${viaText}: ${parts.join(' · ')}`));
    const use = el('button', 'mini', 'Use this');
    use.type = 'button';
    use.onclick = () => {
      if (found.creator && !who.value.trim()) who.value = found.creator;
      if (found.licence && !sel.value) { sel.value = found.licence; other.value = found.licenceText || ''; }
      if (found.source && !link.value.trim()) link.value = found.source;
      draw();
    };
    offer.append(use);
  }
  let keepBtn = null;
  if (many && subjects.every((s) => s.path)) {
    offer.append(el('span', '', 'Or take over what each file says about itself, where nothing is set yet.'));
    keepBtn = el('button', 'mini', 'Keep what the files say');
    keepBtn.type = 'button';
    offer.append(keepBtn);
  }

  body.textContent = '';
  body.append(fWho.w, fLic.w, fLink.w, fSell, offer);

  // What Save would send: only what changed (one subject) or what was filled in (many).
  function changes() {
    const out = {};
    const w = who.value.trim().replace(/\s+/g, ' ');
    const l = sel.value;
    const t = l === 'other' ? other.value.trim() : '';
    const s = link.value.trim();
    if (many) {
      if (w) out.creator = w;
      if (l) { out.licence = l; out.licenceText = t; }
      if (s) out.source = s;
      if (sellVal !== 'leave') out.sell = sellVal;
      return out;
    }
    if (w !== (own.creator || '')) out.creator = w;
    if (l !== (own.licence || '') || t !== (own.licenceText || '')) { out.licence = l; out.licenceText = t; }
    if (s !== (own.source || '')) out.source = s;
    if (sellVal !== (own.sell || '')) out.sell = sellVal;
    return out;
  }

  function drawSugg() {
    sugg.innerHTML = '';
    const q = low(who.value.trim());
    const list = (sum.creators || [])
      .filter((u) => low(u.creator) !== q && (!q || low(u.creator).includes(q)))
      .sort((a, b) => (q ? (low(b.creator).startsWith(q) - low(a.creator).startsWith(q)) : 0) || b.count - a.count)
      .slice(0, 6);
    if (!list.length) return;
    sugg.append(el('small', '', q ? 'Matching creators' : 'Used before'));
    for (const u of list) {
      const b = el('button', 'tchip tsug', u.creator);
      b.type = 'button';
      b.onclick = () => { who.value = u.creator; draw(); };
      sugg.append(b);
    }
  }

  function draw() {
    const l = lic(sel.value);
    other.hidden = sel.value !== 'other';
    fWho.hint.textContent = !many && !who.value.trim() ? whereFrom(shown.creator) : '';
    fLic.hint.textContent = l ? l.note : (!many && shown.licence ? whereFrom(shown.licence) : '');
    const linkOk = okLink(link.value.trim());
    fLink.hint.textContent = linkOk ? (!many && !link.value.trim() ? whereFrom(shown.source) : '') : CTEXT.linkBad;
    fLink.hint.classList.toggle('bad', !linkOk);
    const href = linkOk ? (link.value.trim() || (!many && shown.source ? shown.source.value : '')) : '';
    open.hidden = !href || !okLink(href);
    if (!open.hidden) open.href = href;
    // what the licence alone says: the one picked here, else the one this subject shows
    const base = l ? l.sell : (!many && shown.licence && !sel.value ? (lic(shown.licence.value) || {}).sell : null);
    for (const [v, b] of sellBtns) {
      const on = v === sellVal;
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
      if (v === '') b.textContent = base === 'yes' ? `${CTEXT.follow}: yes` : base === 'no' ? `${CTEXT.follow}: no` : CTEXT.follow;
    }
    sellHint.textContent = sellVal === 'yes' && base === 'no' ? 'You say yes although the licence says no, for example because the creator allowed it.'
      : sellVal === 'no' && base === 'yes' ? 'You say no although the licence would allow it.'
        : sellVal === '' && !base ? 'Not known until a licence is set.' : '';
    offer.hidden = !offer.childNodes.length || (!many && !canUse());
    save.disabled = !linkOk || !Object.keys(changes()).length;
    drawSugg();
  }

  async function send(bodyJson, count) {
    save.disabled = true;
    let r;
    try { r = await call('/api/credits', bodyJson); } catch (e) { toast(e.message, 5000); draw(); return; }
    summaryCache = null;
    d.close();
    if (opt.onChange) opt.onChange(r);
    const n = count || subjects.length;
    toastAction(n === 1 ? `Saved for ${subjects[0].name || 'this one'}.` : `Saved for ${n}.`, 'Undo', async () => {
      try { await call('/api/credits', { restore: r.before }); } catch (e) { toast(e.message, 5000); return; }
      summaryCache = null;
      if (opt.onChange) opt.onChange(null);
      toast(n === 1 ? 'It is as it was.' : 'They are as they were.');
    }, 7000);
  }

  f.onsubmit = (e) => {
    e.preventDefault();
    const set = changes();
    if (save.disabled || !Object.keys(set).length) return;
    send({ ...subjectBody(subjects), set });
  };
  if (keepBtn) keepBtn.onclick = () => send({ paths: subjects.map((s) => s.path), keep: true });
  for (const x of [who, other, link]) x.oninput = draw;
  sel.onchange = () => { draw(); if (sel.value === 'other') other.focus(); };
  sellBox.onkeydown = (e) => {
    const i = sellOpts.findIndex(([v]) => v === sellVal);
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    sellVal = sellOpts[(i + step + sellOpts.length) % sellOpts.length][0];
    draw();
    sellBtns.find(([v]) => v === sellVal)[1].focus();
  };
  draw();
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) who.focus();
}

// ------------------------------------------------------------------ The 3D view's badge
let vTok = 0;
let activeModel = () => null;
let afterChange = () => {};

function viewerBadge() {
  const box = $('vcredit');
  if (!box) return;
  const m = !$('viewer').hidden && activeModel();
  const t = ++vTok;
  if (!m) { box.hidden = true; box.innerHTML = ''; return; }
  loadCredit({ path: m.path }).then((info) => {
    if (t !== vTok) return;
    box.innerHTML = '';
    const b = creditBadge(info.badge, { creator: true });
    box.hidden = !b;
    if (!b) return;
    box.title = b.title + ' · tap to change';
    box.setAttribute('aria-label', b.title);
    b.removeAttribute('title');
    box.append(b);
  }).catch(() => { if (t === vTok) { box.hidden = true; box.innerHTML = ''; } });
}

const editActive = () => {
  const m = activeModel();
  if (m) openCreditEditor([{ path: m.path, name: baseName(m.path).replace(/\.[^.]+$/, '') }], { onChange: afterChange });
};

// getActiveModel: the model the 3D view shows; refresh: redraw the list behind after a change.
export function initCredits({ getActiveModel, refresh }) {
  activeModel = getActiveModel;
  afterChange = () => { viewerBadge(); if (refresh) refresh(); };
  const box = document.createElement('button');
  box.id = 'vcredit';
  box.type = 'button';
  box.hidden = true;
  box.onclick = editActive;
  $('vtags').after(box);
  new MutationObserver(viewerBadge).observe($('vtitle'), { childList: true, characterData: true, subtree: true });
  if ($('tCredit')) $('tCredit').onclick = editActive;
}
