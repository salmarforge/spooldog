// Tag filter chips (above Home and search results), the tag line on cards and in the viewer, and the eye that
// shows hidden items again (remembered in this browser). Page text for these lives in TEXT.

import { state } from './api.js';

export const TEXT = {
  chipsLabel: 'Filter by tag',
  clearTags: 'Clear tags',
  eyeOff: 'Show hidden items',
  eyeOn: 'Hide hidden items again',
  eyeShown: 'Hidden items are shown, dimmed.',
  eyeGone: 'Hidden items are out of sight again.',
  hiddenBadge: 'Hidden',
  unhide: 'Unhide',
  shownAgain: (name) => `Shown again: ${name}`,
  manyShown: (n) => `${n} shown again`,
  viaFolder: (folder) => `${folder} is shown again, with everything in it.`,
  tagsTitle: (list) => `Tags: ${list.join(', ')}`,
  tagMatches: (tags) => `Tagged ${tags.map((t) => `“${t}”`).join(' and ')}`,
  noTagMatch: 'Nothing has all of these tags',
  noTagMatchText: 'Take a tag off to see more.',
};

const EYE_KEY = 'prints.showHidden';
try { state.showHidden = localStorage.getItem(EYE_KEY) === '1'; } catch { state.showHidden = false; }
state.tagSel = state.tagSel || [];

export function setShowHidden(on) {
  state.showHidden = !!on;
  try { localStorage.setItem(EYE_KEY, on ? '1' : '0'); } catch { /* private mode */ }
}

// '&hidden=1' (or '?hidden=1') while the eye is on.
export const hidQ = (sep = '&') => (state.showHidden ? `${sep}hidden=1` : '');

const low = (t) => String(t).toLowerCase();

export function hasAllTags(tagged, sel) {
  if (!sel.length) return true;
  const have = new Set((tagged || []).map(low));
  return sel.every((t) => have.has(low(t)));
}

// The search words for the chosen chips ("tag:word" per word; the exact match is checked on the page).
export const tagQuery = (sel) => sel.flatMap((t) => low(t).split(/\s+/).filter(Boolean).map((w) => 'tag:' + w));

// [{tag, count}] from the items on screen, most used first.
export function tally(items) {
  const m = new Map();
  for (const x of items) {
    for (const t of x.tagged || []) {
      const c = m.get(low(t));
      if (c) c.count++;
      else m.set(low(t), { tag: t, count: 1 });
    }
  }
  return [...m.values()].sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
}

export function toggleTag(t) {
  const k = low(t);
  const i = state.tagSel.findIndex((x) => low(x) === k);
  if (i >= 0) state.tagSel.splice(i, 1);
  else state.tagSel.push(t);
}

// A row of tag chips: the chosen ones first (pressed), then the rest by count.
export function chipRow(list, onToggle, onClear) {
  const sel = state.tagSel;
  const chosen = new Set(sel.map(low));
  const rest = list.filter((x) => x.count > 0 && !chosen.has(low(x.tag)));
  if (!sel.length && !rest.length) return null;
  const row = document.createElement('div');
  row.className = 'tagrow';
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', TEXT.chipsLabel);
  const mk = (tag, count, on) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fchip' + (on ? ' on' : '');
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    const t = document.createElement('span');
    t.textContent = tag;
    b.append(t);
    if (count != null) {
      const n = document.createElement('small');
      n.textContent = count;
      b.append(n);
    }
    b.onclick = () => onToggle(tag);
    return b;
  };
  for (const t of sel) {
    const x = list.find((y) => low(y.tag) === low(t));
    row.append(mk(t, x ? x.count : null, true));
  }
  for (const x of rest) row.append(mk(x.tag, x.count, false));
  if (sel.length) {
    const c = document.createElement('button');
    c.type = 'button';
    c.className = 'fchip clr';
    c.textContent = TEXT.clearTags;
    c.onclick = onClear;
    row.append(c);
  }
  return row;
}

// ------------------------------------------------------------------ The library toolbar
// Counter, search, printed, sort, flat view, layouts and a Filters menu above folder and search views (never Home).
// The layout is remembered in this browser, like the eye; the rest lasts until the page is reloaded.
export const SORTS = [['name', 'Name A-Z'], ['name_desc', 'Name Z-A'], ['added', 'Newest added'], ['modified', 'Recently changed'], ['size', 'Largest']];
export const PRINTED = [['any', 'Any'], ['printed', 'Printed'], ['never', 'Never printed'], ['failed', 'Failed']];
export const CAN = [['any', 'Any'], ['loaded', 'With what’s loaded'], ['shelf', 'With spools I have'], ['missing', 'Missing something']];
export const LAYOUTS = [['l', 'Large'], ['m', 'Medium'], ['c', 'Compact'], ['list', 'List']];
export const FORMATS = ['stl', '3mf', 'obj', 'amf', 'gcode'];
const LAYOUT_KEY = 'prints.layout';
const pick = (key, list, dflt) => {
  try { const v = localStorage.getItem(key); return list.some(([k]) => k === v) ? v : dflt; } catch { return dflt; }
};
export const tb = {
  sort: 'name',
  layout: pick(LAYOUT_KEY, LAYOUTS, 'm'),
  printed: 'any',
  can: 'any',
  flat: false,
  formats: [],
  source: '',
};
const keep = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } };

// Narrowing filters (the counter then shows what they leave); sort and layout only reorder or redraw.
export const tbNarrowed = (search) => tb.printed !== 'any' || tb.can !== 'any' || tb.formats.length > 0 || (search && !!tb.source);
// The paged listing replaces the folder view (or the search's own results) when anything differs from them.
export const tbGridOn = (search) => tbNarrowed(search) || (!search && tb.flat) || tb.sort !== 'name';

export function applyLayout() {
  const l = document.getElementById('list');
  for (const [k] of LAYOUTS) l.classList.toggle('lay-' + k, tb.layout === k);
}
applyLayout();

// The query for /api/library/grid from the toolbar (path, q and tags are the caller's).
export function tbQuery({ path = '', flat = tb.flat, q = '', tags = [], search = false, offset = 0, limit = 120 } = {}) {
  const u = new URLSearchParams();
  if (path) u.set('path', path);
  if (flat) u.set('flat', '1');
  if (tb.sort !== 'name') u.set('sort', tb.sort);
  if (tb.printed !== 'any') u.set('printed', tb.printed);
  if (tb.formats.length) u.set('format', tb.formats.join(','));
  if (search && tb.source) u.set('source', tb.source);
  if (tb.can !== 'any') u.set('can', tb.can);
  if (tags.length) u.set('tag', tags.join(','));
  if (q) u.set('q', q);
  if (state.showHidden) u.set('hidden', '1');
  if (offset) u.set('offset', String(offset));
  u.set('limit', String(limit));
  return '/api/library/grid?' + u.toString();
}

function fmtBytes(n) {
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  let x = n || 0;
  while (x >= 1000 && i < u.length - 1) { x /= 1000; i++; }
  return `${x >= 100 || i === 0 ? Math.round(x) : x.toFixed(1)} ${u[i]}`;
}

// "4 models, 2 folders": what a search's heading counts.
export function matchCounts(models, gcode = 0, folders = 0, packs = 0) {
  return [[models, 'model'], [gcode, 'G-code file'], [folders, 'folder'], [packs, 'pack']]
    .filter(([n]) => n)
    .map(([n, one]) => `${n.toLocaleString('en-US')} ${one}${n === 1 ? '' : 's'}`)
    .join(', ');
}

// "85,293 models · 2.1 TB"; the word "models" folds away on a narrow phone.
export function counterText(el, models, bytes, narrowed, folder) {
  el.innerHTML = '';
  const n = document.createElement('b');
  n.textContent = Number(models || 0).toLocaleString('en-US');
  const w = document.createElement('span');
  w.className = 'lt-w';
  w.textContent = models === 1 ? ' model' : ' models';
  el.append(n, w, ` · ${fmtBytes(bytes)}`);
  el.title = narrowed ? 'Models that match the filters, and their size'
    : folder ? 'Models in this folder, and their size' : 'Models in the library, and their size';
}

const ICONS = {
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
  flat: '<path d="M12 3.5l8.5 4.25L12 12 3.5 7.75z"/><path d="M3.5 12L12 16.25 20.5 12"/><path d="M3.5 16.25L12 20.5l8.5-4.25"/>',
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  l: '<rect x="4" y="4" width="16" height="16" rx="2"/>',
  m: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  c: '<path d="M4 4h4v4H4zM10 4h4v4h-4zM16 4h4v4h-4zM4 10h4v4H4zM10 10h4v4h-4zM16 10h4v4h-4zM4 16h4v4H4zM10 16h4v4h-4zM16 16h4v4h-4z"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.5" cy="6" r="1"/><circle cx="4.5" cy="12" r="1"/><circle cx="4.5" cy="18" r="1"/>',
};
const ico = (k) => {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('width', '18');
  s.setAttribute('height', '18');
  s.setAttribute('fill', 'none');
  s.setAttribute('stroke', 'currentColor');
  s.setAttribute('stroke-width', '1.8');
  s.setAttribute('stroke-linecap', 'round');
  s.setAttribute('stroke-linejoin', 'round');
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = ICONS[k];
  return s;
};

function selectBox(label, list, value, onPick) {
  const s = document.createElement('select');
  s.className = 'lt-sel';
  s.setAttribute('aria-label', label);
  s.title = label;
  for (const [k, t] of list) {
    const o = document.createElement('option');
    o.value = k;
    o.textContent = t;
    s.append(o);
  }
  s.value = value;
  s.onchange = () => { onPick(s.value); s.blur(); };
  return s;
}

function chipGroup(label, list, isOn, onTap, dataKey = '') {
  const g = document.createElement('div');
  g.className = 'lt-chips';
  g.setAttribute('role', 'group');
  g.setAttribute('aria-label', label);
  for (const [k, t] of list) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fchip' + (isOn(k) ? ' on' : '');
    b.setAttribute('aria-pressed', isOn(k) ? 'true' : 'false');
    b.textContent = t;
    if (dataKey) b.dataset[dataKey] = k;
    b.onclick = () => onTap(k);
    g.append(b);
  }
  return g;
}

let closeMenu = null;
const PHONE = window.matchMedia('(max-width: 640px)');

// ctx: { search: bool, sources: [[value, label]] (search only), onChange(), onSearch() }
export function toolbar(ctx) {
  if (closeMenu) closeMenu();
  const bar = document.createElement('div');
  bar.id = 'ltools';
  bar.setAttribute('role', 'toolbar');
  bar.setAttribute('aria-label', 'Library view');
  const changed = () => { if (closeMenu) closeMenu(); ctx.onChange(); };

  const count = document.createElement('span');
  count.className = 'lt-count';
  count.setAttribute('aria-live', 'polite');
  if (!ctx.search) count.innerHTML = '<b>…</b>';   // a search counts in its heading

  const sb = document.createElement('button');
  sb.type = 'button';
  sb.className = 'lt-btn lt-search';
  sb.setAttribute('aria-label', 'Search the library');
  sb.title = 'Search (/ or Ctrl+F)';
  const sl = document.createElement('span');
  sl.className = 'lt-lbl';
  sl.textContent = 'Search';
  const kb = document.createElement('kbd');
  kb.className = 'lt-kbd';
  kb.textContent = '/';
  sb.append(ico('search'), sl, kb);
  sb.onclick = () => ctx.onSearch();
  sb.hidden = !!ctx.search;           // the search box is open right above

  const printed = selectBox('Printed', PRINTED.map(([k, t]) => [k, k === 'any' ? 'Printed: any' : t]), tb.printed, (v) => { tb.printed = v; changed(); });
  const sort = selectBox('Sort', SORTS, tb.sort, (v) => { tb.sort = v; changed(); });

  const flat = document.createElement('button');
  flat.type = 'button';
  flat.className = 'lt-btn lt-flat' + (tb.flat ? ' on' : '');
  flat.setAttribute('aria-pressed', tb.flat ? 'true' : 'false');
  flat.title = tb.flat ? 'Flat view is on: every model under this folder. Tap to bring the folders back.' : 'Flat view: every model under this folder as one grid';
  const fl = document.createElement('span');
  fl.className = 'lt-lbl';
  fl.textContent = 'Flat view';
  flat.append(ico('flat'), fl);
  flat.onclick = () => { tb.flat = !tb.flat; changed(); };
  flat.hidden = !!ctx.search;          // search results are one list already

  const lays = document.createElement('div');
  lays.className = 'lt-seg';
  lays.setAttribute('role', 'group');
  lays.setAttribute('aria-label', 'Layout');
  for (const [k, t] of LAYOUTS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'lt-btn' + (tb.layout === k ? ' on' : '');
    b.setAttribute('aria-pressed', tb.layout === k ? 'true' : 'false');
    b.setAttribute('aria-label', `${t} layout`);
    b.title = `${t}${k === 'm' ? ' (default)' : ''}`;
    b.append(ico(k));
    b.onclick = () => {          // the cards stay; only the page's layout class changes
      tb.layout = k;
      keep(LAYOUT_KEY, k);
      applyLayout();
      for (const x of bar.querySelectorAll('[data-lay]')) {
        const on = x.dataset.lay === k;
        x.classList.toggle('on', on);
        x.setAttribute('aria-pressed', on ? 'true' : 'false');
      }
    };
    b.dataset.lay = k;
    lays.append(b);
  }

  // The Filters menu: format and folder always; on a phone also printed and layout, so the bar stays one row.
  const fb = document.createElement('button');
  fb.type = 'button';
  fb.className = 'lt-btn lt-fbtn';
  fb.setAttribute('aria-haspopup', 'true');
  fb.setAttribute('aria-expanded', 'false');
  const nOn = (tb.can !== 'any' ? 1 : 0) + tb.formats.length + (ctx.search && tb.source ? 1 : 0) + (PHONE.matches && tb.printed !== 'any' ? 1 : 0);
  const fbl = document.createElement('span');
  fbl.className = 'lt-lbl';
  fbl.textContent = 'Filters';
  fb.append(ico('filter'), fbl);
  if (nOn) {
    const d = document.createElement('i');
    d.className = 'lt-dot';
    d.textContent = nOn;
    fb.append(d);
    fb.classList.add('on');
  }
  fb.setAttribute('aria-label', nOn ? `Filters, ${nOn} on` : 'Filters');
  fb.title = 'Can I print it, format and folder filters';

  const menu = document.createElement('div');
  menu.className = 'lt-menu';
  menu.hidden = true;
  menu.setAttribute('role', 'dialog');
  menu.setAttribute('aria-label', 'Filters');
  const head = (t) => Object.assign(document.createElement('h3'), { textContent: t });
  const phoneBox = document.createElement('div');
  phoneBox.className = 'lt-phonebox';
  phoneBox.append(
    head('Printed'),
    chipGroup('Printed', PRINTED, (k) => tb.printed === k, (k) => { tb.printed = k; changed(); }),
    head('Layout'),
    chipGroup('Layout', LAYOUTS, (k) => tb.layout === k, (k) => { lays.children[LAYOUTS.findIndex(([x]) => x === k)].click(); }, 'lay'),
  );
  menu.append(head('Can I print it now?'), chipGroup('Can I print it now?', CAN, (k) => tb.can === k, (k) => { tb.can = k; changed(); }), phoneBox, head('Format'), chipGroup('Format', FORMATS.map((f) => [f, f.toUpperCase()]), (k) => tb.formats.includes(k), (k) => {
    tb.formats = tb.formats.includes(k) ? tb.formats.filter((x) => x !== k) : [...tb.formats, k];
    changed();
  }));
  if (ctx.search && (ctx.sources || []).length) {
    menu.append(head('Folder'), chipGroup('Folder', [['', 'All'], ...ctx.sources], (k) => tb.source === k, (k) => { tb.source = k; changed(); }));
  }
  if (nOn || tb.printed !== 'any') {
    const clr = document.createElement('button');
    clr.type = 'button';
    clr.className = 'fchip clr lt-clr';
    clr.textContent = 'Clear filters';
    clr.onclick = () => { tb.printed = 'any'; tb.can = 'any'; tb.formats = []; tb.source = ''; changed(); };
    menu.append(clr);
  }
  const rule = ctx.rule ? ctx.rule() : null;
  if (rule && (rule.tags.length || rule.formats.length || rule.path || rule.source || rule.q || rule.printed !== 'any')) {
    const sv = document.createElement('button');
    sv.type = 'button';
    sv.className = 'lt-smart';
    sv.textContent = 'Save as smart collection…';
    sv.title = 'A collection that fills itself from these filters';
    sv.onclick = () => { close(); ctx.onSaveSmart(ctx.rule()); };
    menu.append(sv);
  }

  const wrap = document.createElement('div');
  wrap.className = 'lt-fwrap';
  wrap.append(fb, menu);
  const outside = (e) => { if (!wrap.contains(e.target)) close(); };
  const esc = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); fb.focus(); } };
  const close = () => {
    menu.hidden = true;
    fb.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside, true);
    document.removeEventListener('keydown', esc, true);
    if (closeMenu === close) closeMenu = null;
  };
  fb.onclick = () => {
    if (!menu.hidden) { close(); return; }
    closeMenu = close;
    menu.hidden = false;
    fb.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', esc, true);
    const first = [...menu.querySelectorAll('button')].find((b) => b.offsetParent);
    if (first && !PHONE.matches) first.focus();
  };

  const inl = document.createElement('div');
  inl.className = 'lt-inline';
  inl.append(printed, lays);
  bar.append(count, sb, sort, flat, inl, wrap);
  return { bar, count };
}
