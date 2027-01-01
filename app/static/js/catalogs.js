// Catalogs: the files of one multi-part print as one card with a page of its own. A pack is a catalog by itself,
// a folder can be followed by one, and one can be made by hand from selected files. This file has the cards, the
// catalog page, the folder suggestion, the dialogs that make and change catalogs, and what the catalog view and
// the search need. Files on disk are never touched: the server keeps catalogs in its data folder.

import {
  $, enc, cfg, ARCH_RE, parentOf, baseName, stem, dirHash, viewHash, thumbUrl, fmtSize, STATUS_TEXT,
} from './utils.js';
import { state, hooks, go, back, sheetOpen, loadQueue, loadColl } from './api.js';
import {
  card, svgIcon, toast, toastAction, ask, sure, section, emptyState, errorState, skeletonGrid, openPhoto,
  applyBadges,
} from './ui.js';
import { leaveCloses } from './backcloses.js';
import { loadPicture } from './pictures.js';
import { hidQ } from './filters.js';
import { showDir, runSearch } from './browse.js';
import { openTagEditor, startSelect } from './tags.js';
import { openSaveTo } from './collections.js';
import { photoStrip } from './queue.js';
import { OUTCOME_TEXT } from './planner.js';
import { creditBadge, openCreditEditor } from './credits.js';

export const TEXT = {
  catalogs: 'Catalogs',
  only: 'Catalogs only',
  parts: (n) => `${n} part${n === 1 ? '' : 's'}`,
  kind: { pack: 'Pack', folder: 'Folder', hand: 'Made by hand' },
  suggestTitle: 'These files may be one printable model',
  suggestText: (n) => `3D files in this folder: ${n}. As a catalog they show as one card with its own page. Nothing is moved or renamed.`,
  review: 'Review files',
  notCatalog: 'Not a catalog',
  needTwo: 'A catalog needs at least two 3D files.',
};

const MODEL_RE = /\.(stl|3mf|obj|amf)$/i;
const ATTACH_RE = /\.(jpe?g|png|webp|gif|pdf|mp4|mov|webm|mkv|avi|m4v)$/i;
const SCOPE_KEY = 'prints.catScope';

export const isCatId = (p) => /^@catalog\/[0-9a-f]{8}$/.test(p || '');
export const catHash = (id) => '#g/' + enc(id).replace(/%2F/g, '/');

// ------------------------------------------------------------------ Talking to the server
async function call(url, opts) {
  const r = await fetch(url, opts);
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) {
    const e = new Error(j.error || `Request failed (${r.status})`);
    e.code = j.code;
    e.status = r.status;
    throw e;
  }
  return j;
}
const cget = (url) => call(url);
const cpost = (body) => call('/api/catalogs', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function btn(label, cls, fn, icon) {
  const b = el('button', cls || 'mini');
  b.type = 'button';
  if (icon) b.append(svgIcon(icon, 15));
  b.append(label);
  b.onclick = fn;
  return b;
}

// What is on screen is redrawn after a change: the catalog page, the catalog view, search results or the folder.
function refresh() {
  state.catRows = null;
  if (!$('catp').hidden && pageId) { openCatalogPage(pageId); return; }
  if (!$('kcat').hidden) { hooks.route(); return; }
  if (!$('viewer').hidden || sheetOpen()) return;
  if (state.searchMode) { runSearch(); return; }
  if (state.current === null) return;
  const y = window.scrollY;
  const here = state.current;
  state.current = null;
  showDir(here).then(() => window.scrollTo(0, y));
}

// A change that went through: say so, with Undo when the server kept one.
function done(msg, r, after = refresh) {
  after();
  countCatalogs();
  if (!r || !r.undo) { toast(msg); return; }
  toastAction(msg, 'Undo', async () => {
    try { await cpost({ op: 'undo', undo: r.undo }); } catch (e) { toast(e.message, 5000); return; }
    after(true);
    countCatalogs();
    toast('Undone.');
  }, 7000);
}

// ------------------------------------------------------------------ Covers and cards
// The pictures a cover is made of: an uploaded one, one of its files, a collage of its first parts, or (a pack
// left alone) the pack's own picture.
function coverSources(s) {
  const cv = s.cover || {};
  if (cv.type === 'upload') return ['/api/catalogs/cover?id=' + enc(s.id) + '&v=' + enc(cv.v || '')];
  if (cv.type === 'file' && cv.path) return [thumbUrl(cv.path, '')];
  if (cv.type === 'collage' || s.kind !== 'pack') return (s.thumbs || []).slice(0, 4).map((p) => thumbUrl(p, ''));
  return [thumbUrl(s.id, s.v || '')];
}

function fillCover(box, s) {
  const srcs = coverSources(s);
  for (const im of [...box.querySelectorAll('img')]) im.remove();
  box.classList.toggle('collage', srcs.length > 1);
  box.dataset.n = srcs.length;
  const first = box.firstChild;
  for (const src of srcs) {
    const im = document.createElement('img');
    im.decoding = 'async';
    im.alt = '';
    im.onload = () => im.classList.add('ok');
    im.onerror = () => im.remove();
    loadPicture(im, src);
    box.insertBefore(im, first);
  }
}

// One card for a catalog. s: {id, kind, name, subtitle, parts, thumbs, cover, tagged, hidden}.
export function catalogCard(s, { sub, part } = {}) {
  const line = part ? `Part: ${part}` : (sub || s.subtitle || TEXT.kind[s.kind] || '');
  const a = card({
    href: catHash(s.id),
    name: s.name,
    sub: line,
    badge: TEXT.parts(s.parts),
    icon: 'pack',
    path: s.id,
    kind: 'dir',
    tagged: s.tagged,
    hidden: s.hidden,
  });
  a.classList.add('catalog');
  a.dataset.catalog = s.kind;
  if (part) a.title = `${s.name}: matched the part ${part}`;
  if (s.members) a._parts = new Set(s.members);       // queue badges for parts queued on their own
  fillCover(a.querySelector('.img'), s);
  return a;
}

// A row of the catalog view as a card ([id, name, subtitle, group, subgroup, type, flag, look, size, parts, kind]).
export function rowCard(r, sub, words) {
  let part;
  if (words && words.length && r._members) {         // say which part a search word found
    const own = `${r[1]} ${r[2]} ${r[3]} ${r[4]} ${r[5]} ${(r._tagged || []).join(' ')}`.toLowerCase();
    const w = words.find((x) => !own.includes(x));
    const hit = w && r._members.find((m) => baseName(m).toLowerCase().includes(w));
    if (hit) part = baseName(hit);
  }
  return catalogCard({ ...(r._s || {}), id: r[0], kind: r[10], name: r[1], subtitle: r[2], parts: r[9], tagged: r._tagged, hidden: r._hidden }, { sub, part });
}

// A folder listing: which of its cards are catalogs, and the banner above the grid.
// -> {cards, keep(item), banner}. keep() is false for a folder, pack or model that a catalog card stands for.
export function catalogParts(data) {
  const cards = [];
  for (const f of data.folders || []) if (f.catalog) cards.push(catalogCard(f.catalog));
  for (const s of data.catalogs || []) cards.push(catalogCard(s));
  for (const z of data.archives || []) {
    if (z.catalog) cards.push(catalogCard({ ...z.catalog, v: z.v, tagged: z.tagged, hidden: z.hidden }, { sub: z.catalog.subtitle || `${z.kind || 'ZIP'} · ${fmtSize(z.size)}` }));
  }
  const shown = new Set((data.catalogs || []).map((s) => s.id));
  const keep = (x) => !x.catalog || (typeof x.catalog === 'string' && !shown.has(x.catalog));
  let banner = null;
  if (data.catalog) banner = hereBanner(data);
  else if (data.suggest) banner = suggestBanner(data);
  return { cards, keep, banner };
}

function hereBanner(data) {
  const s = data.catalog;
  const b = el('a', 'kbanner');
  b.href = catHash(s.id);
  const ico = el('span', 'kb-ico');
  ico.append(svgIcon('layers', 20));
  const txt = el('div', 'kb-txt');
  txt.append(el('b', '', `Catalog: ${s.name}`),
    el('small', '', data.in_zip ? 'This pack is one catalog. Open its page for parts, notes and the queue.'
      : 'This folder is one catalog. 3D files added here join it.'));
  const arr = el('span', 'kb-arr');
  arr.append(svgIcon('chevRight', 20));
  b.append(ico, txt, arr);
  return b;
}

function suggestBanner(data) {
  const box = el('div', 'cbanner');
  box.setAttribute('role', 'region');
  box.setAttribute('aria-label', TEXT.suggestTitle);
  const ico = el('span', 'kb-ico');
  ico.append(svgIcon('layers', 20));
  const txt = el('div', 'kb-txt');
  txt.append(el('b', '', TEXT.suggestTitle), el('small', '', TEXT.suggestText(data.suggest)));
  const acts = el('div', 'cb-acts');
  acts.append(
    btn(TEXT.review, 'mini sendb', () => reviewFolder(data.path)),
    btn(TEXT.notCatalog, 'mini', async () => {
      try {
        const r = await cpost({ op: 'dismiss', folder: data.path });
        box.remove();
        done('Left as single files. It will ask again when new files arrive.', r);
      } catch (e) { toast(e.message, 5000); }
    }),
  );
  box.append(ico, txt, acts);
  return box;
}

// A search result that is a catalog (a folder or hand-made one, or a pack that is one); null for anything else.
export function catalogResult(x) {
  if (!x.catalog) return null;
  return catalogCard({ ...x.catalog, v: x.v, tagged: x.tagged, hidden: x.hidden }, { part: x.part });
}

// The "Catalogs only" scope of the library's search, remembered in this browser.
export const catScope = () => { try { return localStorage.getItem(SCOPE_KEY) === '1'; } catch { return false; } };
export const scopeQ = () => (catScope() ? '&scope=catalogs' : '');
export function scopeChip(onChange) {
  const on = catScope();
  const b = el('button', 'fchip scope' + (on ? ' on' : ''));
  b.type = 'button';
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.append(svgIcon('layers', 14), el('span', '', TEXT.only));
  b.title = on ? 'Showing catalogs only. Tap to show single files too.' : 'Show only catalogs (multi-part models)';
  b.onclick = () => {
    try { localStorage.setItem(SCOPE_KEY, on ? '0' : '1'); } catch { /* private mode */ }
    onChange();
  };
  return b;
}

// A collection's item that may be a catalog: a card at once, filled in when the server answers. Null for a path
// that cannot be one (a single model).
export function collectionCard(p) {
  if (!isCatId(p) && !ARCH_RE.test(p)) return null;
  const a = catalogCard({ id: p, kind: isCatId(p) ? 'hand' : 'pack', name: isCatId(p) ? 'Catalog' : stem(p), subtitle: '', parts: 0 });
  a.querySelector('.badge').hidden = true;
  cget('/api/catalogs/cards?id=' + enc(p)).then((d) => {
    const s = (d.cards || [])[0];
    if (!s) {
      if (isCatId(p)) { a.classList.add('dim'); a.querySelector('.sub').textContent = 'No longer a catalog'; }
      else a.href = dirHash(p);
      return;
    }
    a.querySelector('.name').textContent = s.name;
    a.querySelector('.sub').textContent = s.subtitle || TEXT.kind[s.kind];
    a.querySelector('.badge').textContent = TEXT.parts(s.parts);
    a.querySelector('.badge').hidden = false;
    fillCover(a.querySelector('.img'), s);
  }).catch(() => {});
  return a;
}

// How many catalogs the library has (the Catalogs tab shows when there is one, also without catalog rules).
export async function countCatalogs() {
  try {
    const d = await cget('/api/catalogs/cards');
    state.catalogCount = (d.count || 0);
    state.catalogList = d.cards || [];
  } catch { /* keep what we had */ }
  hooks.catalogsCounted && hooks.catalogsCounted();
  return state.catalogCount || 0;
}

// ------------------------------------------------------------------ The catalog view's rows
// GET /api/catalogs -> the rows the view draws: what the index pass made, with what changes in between laid over
// it (names and tags set by hand, hidden ones, the folder and hand-made catalogs, files now inside a catalog).
export function mergeView(d) {
  if (!Array.isArray(d.rows)) return null;
  const lv = d.live || {};
  const packs = lv.packs || {};
  const fixes = lv.fixes || {};
  const tagged = lv.tagged || {};
  const members = lv.members || {};
  const hidden = new Set(lv.hidden || []);
  const rows = [];
  for (const r of d.rows) {
    const id = r[0];
    if (members[id]) continue;                     // a single file that is now part of a catalog
    if (hidden.has(id)) {
      if (!state.showHidden) continue;
      r._hidden = true;
    }
    const o = packs[id];
    if (o) {
      if (o.name) r[1] = o.name;
      if (o.cover) r._s = { cover: o.cover };
      if (o.notes) r[11] = o.notes;
    }
    const f = fixes[id];
    if (f) {
      if ('group' in f) { r[3] = f.group; r[7] = 0; }
      if ('subgroup' in f) r[4] = f.subgroup;
      if ('type' in f) r[5] = f.type;
    }
    if (tagged[id]) r._tagged = tagged[id];
    rows.push(r);
  }
  for (const s of lv.stored || []) {
    const r = s.row;
    r._s = { thumbs: s.thumbs, cover: s.cover, folder: s.folder || '' };
    r._members = s.members;
    r._tagged = s.tagged;
    r._hidden = s.hidden;
    r[11] = s.text || '';
    rows.push(r);
  }
  if ((lv.stored || []).length) rows.sort((a, b) => a[1].toLowerCase().localeCompare(b[1].toLowerCase()));
  state.catView = { rules: !!d.rules, catalogs: rows.reduce((n, r) => n + (r[10] ? 1 : 0), 0) };
  return rows;
}

// ------------------------------------------------------------------ Dialogs
function mkDialog(title, cls) {
  const d = el('dialog', 'dlg ' + (cls || ''));
  d.setAttribute('aria-label', title);
  const f = el('form');
  f.method = 'dialog';
  f.append(el('h3', '', title));
  d.append(f);
  document.body.append(d);
  leaveCloses(d);
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  return { d, f };
}

function fileRow(x, checked, onChange) {
  const r = el('label', 'cfrow' + (x.taken ? ' off' : ''));
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.checked = checked && !x.taken;
  cb.disabled = !!x.taken;
  cb.onchange = onChange;
  const im = document.createElement('img');
  im.alt = '';
  if (x.kind === 'pdf' || x.kind === 'video') im.hidden = true;
  else { im.onerror = () => { im.hidden = true; }; loadPicture(im, thumbUrl(x.path, x.v || '')); }
  const t = el('span');
  t.append(el('b', '', x.name), el('small', '', x.taken ? `Already in the catalog “${x.taken}”`
    : [x.kind === 'part' ? '' : (x.kind === 'pdf' ? 'PDF' : x.kind === 'video' ? 'Video' : 'Picture'), x.where, x.size != null ? fmtSize(x.size) : ''].filter(Boolean).join(' · ')));
  r.append(cb, im, t);
  r._cb = cb;
  r._x = x;
  return r;
}

// Name a catalog and tick its files. -> {name, picked: [file], left: [file]} or null.
function filesDialog({ title, text, name, nameHint, files, ok }) {
  return new Promise((res) => {
    const { d, f } = mkDialog(title, 'catdlg');
    if (text) f.append(el('p', '', text));
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.autocomplete = 'off';
    inp.maxLength = 80;
    inp.value = name || '';
    inp.placeholder = 'Name of the catalog';
    inp.setAttribute('aria-label', 'Name of the catalog');
    f.append(inp);
    if (nameHint) f.append(el('small', 'cd-hint', nameHint));
    const list = el('div', 'cflist');
    const rows = files.map((x) => fileRow(x, true, () => sync()));
    const parts = rows.filter((r) => r._x.kind === 'part');
    const rest = rows.filter((r) => r._x.kind !== 'part');
    if (parts.length) list.append(el('small', 'cf-h', '3D files (the parts)'), ...parts);
    if (rest.length) list.append(el('small', 'cf-h', 'Pictures, PDFs and videos (attachments)'), ...rest);
    f.append(list);
    const note = el('small', 'cd-note');
    note.setAttribute('aria-live', 'polite');
    f.append(note);
    const row = el('div', 'dbtns');
    const no = btn('Cancel', '', () => d.close());
    const yes = el('button', 'go', ok || 'Make catalog');
    yes.type = 'submit';
    row.append(no, yes);
    f.append(row);
    let out = null;
    function sync() {
      const n = parts.filter((r) => r._cb.checked).length;
      note.textContent = n < 2 ? TEXT.needTwo : `${TEXT.parts(n)}${n < parts.length ? `, ${parts.length - n} left out` : ''}`;
      note.classList.toggle('warn', n < 2);
      yes.disabled = n < 2 || !inp.value.trim();
    }
    inp.oninput = sync;
    sync();
    f.onsubmit = (e) => {
      e.preventDefault();
      if (yes.disabled) return;
      out = {
        name: inp.value.trim(),
        picked: rows.filter((r) => r._cb.checked).map((r) => r._x),
        left: rows.filter((r) => !r._cb.checked && !r._x.taken).map((r) => r._x),
      };
      d.close();
    };
    d.onclose = () => { d.remove(); res(out); };
    d.showModal();
    if (matchMedia('(hover: hover) and (pointer: fine)').matches) { inp.focus(); inp.select(); }
  });
}

// "Review files": a catalog named after the folder that follows it.
export async function reviewFolder(folder) {
  let sg;
  try { sg = await cget('/api/catalogs/suggest?path=' + enc(folder)); } catch (e) { toast(e.message, 5000); return; }
  const out = await filesDialog({
    title: 'One catalog for this folder',
    text: 'The catalog follows the folder: 3D files added here later join it. Untick what should stay out.',
    name: sg.name,
    nameHint: 'Named after the folder. You can change it.',
    files: sg.files,
    ok: 'Make catalog',
  });
  if (!out) return;
  try {
    const r = await cpost({ op: 'create', kind: 'folder', folder, name: out.name === sg.name ? '' : out.name, exclude: out.left.map((x) => x.path) });
    done(`Catalog made: ${out.name}`, r);
  } catch (e) { toast(e.message, 6000); }
}

// "New catalog…" from selected files (they may lie in different folders).
async function newCatalog(paths) {
  const files = paths.map((p) => ({ path: p, name: baseName(p), kind: MODEL_RE.test(p) ? 'part' : (/\.pdf$/i.test(p) ? 'pdf' : 'picture'), where: baseName(parentOf(p)) }));
  let name = '';
  try { name = (await cget('/api/catalogs/suggest?' + paths.filter((p) => MODEL_RE.test(p)).map((p) => 'files=' + enc(p)).join('&'))).name || ''; } catch { /* type one */ }
  const out = await filesDialog({
    title: 'New catalog',
    text: 'One card for these files. They stay where they are; untick what should be left out.',
    name,
    files,
    ok: 'Make catalog',
  });
  if (!out) return;
  try {
    const r = await cpost({ op: 'create', kind: 'hand', name: out.name, files: out.picked.map((x) => x.path) });
    done(`Catalog made: ${out.name}`, r);
  } catch (e) { toast(e.message, 6000); }
}

async function addTo(s, paths) {
  const send = (convert) => cpost({ op: 'add', id: s.id, files: paths, ...(convert ? { convert: true } : {}) });
  let r;
  try { r = await send(false); } catch (e) {
    if (e.code !== 'needs_convert') { toast(e.message, 6000); return; }
    const yes = await sure({
      title: 'Convert and add?',
      text: `“${s.name}” follows its folder. With files from somewhere else it becomes a catalog made by hand: it keeps all its files, but new files in the folder no longer join it by themselves.`,
      ok: 'Convert and add',
    });
    if (!yes) return;
    try { r = await send(true); } catch (e2) { toast(e2.message, 6000); return; }
  }
  done(`Added ${paths.length === 1 ? baseName(paths[0]) : paths.length + ' files'} to ${s.name}`, r);
}

// "Add to catalog": a new one, or one made from a folder or by hand before. items: [{path, name}].
export async function addToCatalog(items) {
  const paths = [...new Set(items.map((i) => i.path).filter((p) => p && !isCatId(p) && (MODEL_RE.test(p) || ATTACH_RE.test(p))))];
  if (paths.some((p) => /\.(zip|7z|rar|tar|tgz|tar\.gz)\//i.test(p))) {
    toast('Files inside a pack stay with their pack: the pack is their catalog.', 5000);
    return;
  }
  if (!paths.length) { toast('Select 3D files (and their pictures) to put in a catalog.', 4500); return; }
  let list = [];
  try { list = (await cget('/api/catalogs/cards')).cards || []; } catch { /* only a new one, then */ }
  const n3d = paths.filter((p) => MODEL_RE.test(p)).length;
  if (!list.length) {
    if (n3d < 2) { toast(TEXT.needTwo + ' Select one more.', 4500); return; }
    newCatalog(paths);
    return;
  }
  const { d, f } = mkDialog('Add to catalog', 'catdlg');
  f.append(el('p', '', paths.length === 1 ? baseName(paths[0]) : `${paths.length} files selected`));
  const box = el('div', 'cflist');
  const pick = (label, small, fn, icon) => {
    const b = el('button', 'cfrow pick');
    b.type = 'button';
    const i = el('i');
    i.append(svgIcon(icon, 18));
    const t = el('span');
    t.append(el('b', '', label), el('small', '', small));
    b.append(i, t);
    b.onclick = () => { d.close(); fn(); };
    return b;
  };
  const nw = pick('New catalog…', n3d < 2 ? TEXT.needTwo : 'Name it and choose its files', () => newCatalog(paths), 'plus');
  nw.disabled = n3d < 2;
  box.append(nw);
  for (const s of list) box.append(pick(s.name, `${TEXT.parts(s.parts)} · ${TEXT.kind[s.kind]}`, () => addTo(s, paths), 'layers'));
  f.append(box);
  const row = el('div', 'dbtns');
  row.append(btn('Cancel', '', () => d.close()));
  f.append(row);
  d.onclose = () => d.remove();
  d.showModal();
}

// Take files out of a folder or hand-made catalog (the card menu on its page).
export async function takeOut(paths) {
  const c = page;
  if (!c || c.pack) return;
  const left = c.parts.filter((p) => !paths.includes(p.path)).length;
  if (left < 2 && !(await sure({
    title: 'Dissolve this catalog?',
    text: `With fewer than two 3D files left, “${c.name}” is no catalog any more. Only the grouping goes: the files stay where they are.`,
    ok: 'Take out and dissolve',
  }))) return;
  try {
    const r = await cpost({ op: 'remove', id: c.id, files: paths });
    if (r.dissolved) leavePage(c, `Catalog dissolved: ${c.name}`, r);
    else done(paths.length === 1 ? `Taken out: ${baseName(paths[0])}` : `${paths.length} files taken out`, r);
  } catch (e) { toast(e.message, 6000); }
}

// True for a part card on the page of a catalog that can lose parts (the card menu asks).
export const canTakeOut = (cardEl) => !!(page && !page.pack && !$('catp').hidden && cardEl.closest('#gParts'));

// ------------------------------------------------------------------ The catalog page
let pageId = null;
let page = null;
let pageTop = 0;

function leavePage(c, msg, r) {
  const home = dirHash((c.where || [''])[0] || '');
  pageId = null;
  page = null;
  back(home);
  state.catRows = null;
  countCatalogs();
  setTimeout(() => {
    toastAction(msg, 'Undo', async () => {
      try { await cpost({ op: 'undo', undo: r.undo }); } catch (e) { toast(e.message, 5000); return; }
      countCatalogs();
      go(catHash(c.id));
    }, 8000);
    if ($('catp').hidden && $('viewer').hidden && !sheetOpen() && state.current !== null && !state.searchMode) {
      const here = state.current;
      state.current = null;
      showDir(here);
    }
  }, 250);
}

export async function openCatalogPage(id) {
  const sheet = $('catp');
  sheet.hidden = false;
  const body = $('gBody');
  const same = pageId === id && page;
  const top = same ? pageTop : 0;
  if (!same) {
    page = null;
    body.innerHTML = '';
    body.append(skeletonGrid(6));
    $('gTitle').textContent = 'Catalog';
  }
  pageId = id;
  let c;
  try { c = await cget('/api/catalogs/one?id=' + enc(id) + hidQ()); } catch (e) {
    if (pageId !== id || sheet.hidden) return;
    body.innerHTML = '';
    page = null;
    body.append(e.status === 404
      ? emptyState({
        icon: 'pack',
        title: 'That catalog is not here',
        text: 'It may have been dissolved, or its files were moved. The files themselves are where they were.',
        actionLabel: 'Go to the library',
        onAction: () => go('#/'),
      })
      : errorState(`Could not open this catalog (${e.message}).`, () => openCatalogPage(id)));
    return;
  }
  if (pageId !== id || sheet.hidden) return;
  page = c;
  if (!state.collData) await loadColl();
  renderPage(c);
  sheet.scrollTop = top;
  pageTop = top;
}

function isFav(id) {
  const fav = ((state.collData && state.collData.collections) || []).find((x) => x.id === 'fav');
  return !!(fav && fav.items.includes(id));
}

function collCount(id) {
  return ((state.collData && state.collData.collections) || []).filter((x) => x.id !== 'fav' && x.items.includes(id)).length;
}

async function setField(c, body, msg) {
  try {
    const r = await cpost({ id: c.id, ...body });
    done(msg, r);
  } catch (e) { toast(e.message, 6000); }
}

function queueState(it) {
  if (it.status !== 'printed' && it.outcome && OUTCOME_TEXT[it.outcome] && it.outcome !== 'printed') return `Last print: ${OUTCOME_TEXT[it.outcome]}`;
  const h = (it.history || []).filter((x) => x.status === 'printed').pop();
  return (STATUS_TEXT[it.status] || it.status) + (it.status === 'printed' && h ? ' ' + h.t.slice(0, 10) : '');
}

async function queueParts(c, parts) {
  let n = 0;
  const failed = [];
  for (const p of parts) {
    try {
      await call('/api/queue', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: p.path, source: c.id, title: `${c.name} · ${stem(p.name)}` }),
      });
      n++;
    } catch (e) { failed.push(`${p.name}: ${e.message}`); }
  }
  await loadQueue();
  if (failed.length) toast('Not added: ' + failed.join('; '), 8000);
  else toastAction(n === 1 ? `Added to the print queue: ${parts[0].name}` : `Added ${n} parts to the print queue, one item each.`, 'Open queue', () => go('#queue'));
  if (!$('catp').hidden && pageId === c.id) openCatalogPage(c.id);
}

function renderPage(c) {
  $('gTitle').textContent = c.name;
  const body = $('gBody');
  body.innerHTML = '';
  const sum = { id: c.id, kind: c.kind, cover: c.cover, thumbs: c.parts.slice(0, 4).map((p) => p.path), v: c.v };

  // ---- Head: cover, name, what it is, the actions
  const head = el('div', 'ghead');
  const cov = el('button', 'gcover img');
  cov.type = 'button';
  cov.title = 'Change the cover';
  cov.setAttribute('aria-label', 'Change the cover');
  const ph = el('div', 'ph');
  ph.append(svgIcon('pack', 34));
  cov.append(ph);
  fillCover(cov, sum);
  cov.onclick = () => coverDialog(c);
  const info = el('div', 'ginfo');
  const nm = el('div', 'gname');
  nm.append(el('h1', '', c.name));
  const pen = el('button', 'icon small');
  pen.type = 'button';
  pen.title = 'Rename this catalog';
  pen.setAttribute('aria-label', 'Rename this catalog');
  pen.append(svgIcon('edit', 17));
  pen.onclick = async () => {
    const n = await ask({
      title: 'Name of the catalog',
      text: c.kind === 'hand' ? '' : 'Leave it empty to go back to the automatic name.',
      value: c.name,
      ok: 'Save',
      optional: c.kind !== 'hand',
    });
    if (n === null || n === c.name) return;
    setField(c, { op: 'rename', name: n }, n ? `Renamed to ${n}` : 'Back to the automatic name');
  };
  nm.append(pen);
  info.append(nm);
  if (c.subtitle) info.append(el('div', 'gsub', c.subtitle));
  const meta = el('div', 'gmeta');
  meta.append(el('span', 'gkind', TEXT.parts(c.parts.length)));
  if (c.attachments.length) meta.append(el('span', '', `${c.attachments.length} attachment${c.attachments.length === 1 ? '' : 's'}`));
  const what = el('span');
  if (c.pack) {
    what.append('Pack: ');
    const a = el('a', '', baseName(c.id));
    a.href = dirHash(c.id);
    a.title = 'Browse the folders inside this pack';
    what.append(a);
  } else if (c.follows) {
    what.append('Follows the folder ');
    const a = el('a', '', baseName(c.follows.replace(/\/source$/i, '')));
    a.href = dirHash(c.follows);
    a.title = `Open ${c.follows}`;
    what.append(a);
  } else {
    what.append('Made by hand');
  }
  meta.append(what);
  const cb = creditBadge(c.badge, { creator: true });       // creator and licence: its own, or what its parts show
  if (cb) meta.append(cb);
  info.append(meta);

  const acts = el('div', 'gacts');
  const fav = isFav(c.id);
  const star = btn(fav ? 'Favourite' : 'Favourite', 'mini' + (fav ? ' on' : ''), async () => {
    try {
      state.collData = await call('/api/collections/fav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(fav ? { remove: c.id } : { add: c.id }),
      });
      toast(fav ? 'Taken off Favourites.' : 'Added to Favourites.');
      renderPage(c);
    } catch (e) { toast(e.message, 5000); }
  }, 'star');
  star.setAttribute('aria-pressed', fav ? 'true' : 'false');
  const nc = collCount(c.id);
  acts.append(
    star,
    btn(nc ? `Collections · ${nc}` : 'Collections…', 'mini', () => openSaveTo(c.id, () => { if (page === c) renderPage(c); })),
    btn('Tags…', 'mini', () => editTags(c), 'tag'),
    btn('Cover…', 'mini', () => coverDialog(c), 'image'),
  );
  if (c.credit) {
    const subject = c.credit.catalog ? { catalog: c.credit.catalog, name: c.name } : { path: c.credit.path, name: c.name };
    acts.append(btn('Creator…', 'mini', () => openCreditEditor([subject], { onChange: () => refresh() }), 'licence'));
  }
  info.append(acts);
  head.append(cov, info);
  body.append(head);

  // ---- Tags: the person's own, then the rules' (each of those can be corrected here)
  const chips = el('div', 'tchips gtags');
  for (const t of c.tags.own || []) {
    const ch = el('span', 'tchip');
    ch.append(el('span', 'tchip-t', t));
    chips.append(ch);
  }
  const L = (cfg.catalog && cfg.catalog.labels) || { group: 'Group', subgroup: 'Subgroup', type: 'Type' };
  if (c.ruled) {
    for (const role of ['group', 'subgroup', 'type']) {
      const v = c.rule[role];
      if (!v && role !== 'group' && !c.rule.look) continue;
      const label = role === 'subgroup' ? ((L.subgroup_in || {})[c.rule.group] || L.subgroup) : L[role];
      const b = el('button', 'tchip rule fix' + (role === 'group' && c.rule.look ? ' look' : ''));
      b.type = 'button';
      b.title = `${label}: from the catalog rules. Tap to set it by hand.`;
      b.append(el('small', '', label), el('span', 'tchip-t', v || 'not set'), svgIcon('edit', 12));
      b.onclick = async () => {
        const n = await ask({
          title: label,
          text: 'What you set here wins over the catalog rules for this catalog. Leave it empty to go back to the rules.',
          value: v || '',
          ok: 'Save',
          optional: true,
        });
        if (n === null || n === (v || '')) return;
        setField(c, { op: 'fix', [role]: n || null }, n ? `${label}: ${n}` : `${label}: back to the rules`);
      };
      chips.append(b);
    }
    if (c.rule.flag) chips.append(el('span', 'tchip rule', (cfg.catalog && cfg.catalog.flag) || 'Presupported'));
  }
  if (chips.childNodes.length) body.append(chips);
  if (c.ruled && c.rule.look) {
    body.append(el('p', 'snote gl', `Needs a look: the catalog rules could not tell its ${L.group.toLowerCase()}. Tap the ${L.group.toLowerCase()} chip to set it.`));
  }

  // ---- Notes
  const notes = el('div', 'gnotes');
  if (c.notes) {
    notes.append(el('p', '', c.notes));
    notes.append(btn('Edit notes', 'mini', () => editNotes(c), 'edit'));
  } else {
    notes.append(btn('Add notes', 'mini', () => editNotes(c), 'edit'));
  }
  body.append(notes);

  // ---- Parts
  const ph2 = el('h2', 'gh2');
  ph2.append(el('span', '', `Parts · ${c.parts.length}`));
  const all = btn(`Add all to queue`, 'mini sendb', async () => {
    if (c.parts.length > 12 && !(await sure({
      title: `Add ${c.parts.length} parts to the queue?`,
      text: 'Each part becomes one queue item.',
      ok: 'Add all',
    }))) return;
    all.disabled = true;
    queueParts(c, c.parts);
  }, 'queue');
  all.title = 'One queue item per part';
  const pickB = btn('Pick parts', 'mini', () => startSelect(), 'check');
  pickB.title = 'Tick the parts to add to the queue, tag or hide';
  const pa = el('span', 'gh2-acts');
  pa.append(pickB, all);
  ph2.append(pa);
  body.append(ph2);
  const many = new Set(c.parts.map((p) => (c.pack ? p.dir : parentOf(p.path)))).size > 1;
  const grid = el('div', 'grid');
  grid.id = 'gParts';
  for (const p of c.parts) {
    const where = c.pack ? p.dir : baseName(parentOf(p.path));
    const a = card({
      href: viewHash(p.path),
      thumb: thumbUrl(p.path, p.v),
      name: p.name,
      sub: [p.name.split('.').pop().toUpperCase(), fmtSize(p.size), many ? where : ''].filter(Boolean).join(' · '),
      icon: 'model',
      path: p.path,
      kind: 'model',
      hidden: p.hidden,
    });
    a.addEventListener('click', () => { state.lastList = { path: null, models: c.parts }; });   // the viewer's arrows walk the parts
    const q = el('button', 'cdel cq');
    q.type = 'button';
    q.title = 'Add this part to the print queue';
    q.setAttribute('aria-label', `Add ${p.name} to the print queue`);
    q.append(svgIcon('plus', 15));
    q.onclick = (e) => { e.preventDefault(); e.stopPropagation(); q.disabled = true; queueParts(c, [p]); };
    a.append(q);
    grid.append(a);
  }
  body.append(grid);
  applyBadges(grid);

  // ---- Attachments
  if (c.attachments.length) {
    const pics = c.attachments.filter((x) => x.kind === 'picture');
    const set = pics.map((x) => ({ p: x.path, note: x.name }));
    const s = section('Attachments', pics.map((x) => card({
      thumb: thumbUrl(x.path, x.v),
      name: x.name,
      icon: 'image',
      onclick: () => openPhoto(x.path, set),
    })));
    const rest = c.attachments.filter((x) => x.kind !== 'picture');
    if (s) {
      s.querySelector('h2').textContent = `Attachments · ${c.attachments.length}`;
      body.append(s);
    } else {
      body.append(el('h2', '', `Attachments · ${c.attachments.length}`));
    }
    if (rest.length) {
      const fl = el('div', 'files');
      for (const x of rest) {
        const a = el('a');
        a.href = '/raw?path=' + enc(x.path);
        a.append(el('span', '', x.name), el('small', '', `${x.kind === 'pdf' ? 'PDF' : 'Video'} · ${fmtSize(x.size)}`));
        fl.append(a);
      }
      body.append(fl);
    }
  }

  // ---- Queue and print history, with the photos of the prints
  const hist = c.history || [];
  if (hist.length) {
    body.append(el('h2', '', `Queue and print history · ${hist.length}`));
    const box = el('div', 'ghist');
    const sorted = [...hist].sort((a, b) => (a.status === 'printed') - (b.status === 'printed') || String(b.added).localeCompare(String(a.added)));
    for (const it of sorted) {
      const row = el('div', 'ghrow');
      const top = el('a', 'ghtop');
      top.href = '#q/' + it.id;
      const im = document.createElement('img');
      im.alt = '';
      im.loading = 'lazy';
      im.onerror = () => { im.style.visibility = 'hidden'; };
      im.src = thumbUrl(it.path, it.v || '');
      const t = el('span');
      const copies = it.copies > 1 ? ` · ${it.copies_done || 0}/${it.copies} copies` : '';
      t.append(el('b', '', it.title || baseName(it.path)), el('small', '', `${queueState(it)}${copies} · ${baseName(it.path)}`));
      top.append(im, t);
      const st = el('span', 'qb-in ' + (it.status === 'printed' ? 'b-done' : it.status === 'uploaded' ? 'b-up' : 'b-q'), it.status === 'printed' ? 'Printed ✓' : (STATUS_TEXT[it.status] || it.status));
      top.append(st);
      row.append(top);
      const strip = photoStrip(it);
      if (strip) row.append(strip);
      box.append(row);
    }
    body.append(box);
  }

  // ---- Foot: where the files are, and dissolving
  const foot = el('div', 'gfoot');
  const where = (c.where || []).filter((w) => w !== undefined);
  if (where.length) {
    const p = el('p', 'snote');
    p.append(c.pack ? 'The pack is in ' : where.length > 1 ? 'Its files are in ' : 'Its files are in ');
    where.slice(0, 4).forEach((w, i) => {
      if (i) p.append(', ');
      const a = el('a', '', w ? baseName(w.replace(/\/source$/i, '')) || w : 'the library');
      a.href = dirHash(w);
      a.title = w;
      p.append(a);
    });
    if (where.length > 4) p.append(` and ${where.length - 4} more folders`);
    p.append('. Nothing is moved or renamed: a catalog is only a grouping.');
    foot.append(p);
  }
  if (!c.pack) {
    foot.append(btn('Dissolve this catalog', 'mini danger-btn', async () => {
      try {
        const r = await cpost({ op: 'dissolve', id: c.id });
        leavePage(c, `Catalog dissolved: ${c.name}. The files are where they were.`, r);
      } catch (e) { toast(e.message, 6000); }
    }));
  }
  body.append(foot);
}

function editTags(c) {
  openTagEditor([{ path: c.id, name: c.name }]);
  const d = document.querySelector('dialog.tagdlg[open]');
  if (d) d.addEventListener('close', () => { state.catRows = null; if (pageId === c.id && !$('catp').hidden) openCatalogPage(c.id); });
}

async function editNotes(c) {
  const n = await ask({ title: 'Notes', value: c.notes || '', lines: 6, ok: 'Save', optional: true, placeholder: 'Print settings, what to glue, where it came from…' });
  if (n === null || n === (c.notes || '')) return;
  setField(c, { op: 'notes', notes: n }, n ? 'Notes saved.' : 'Notes removed.');
}

function coverDialog(c) {
  const { d, f } = mkDialog('Cover', 'catdlg');
  const cur = (c.cover || {}).type || 'auto';
  f.append(el('p', '', 'What the card shows. An uploaded picture is kept with the site’s own data, not next to your files.'));
  const row1 = el('div', 'cv-opts');
  const set = (cover, msg) => { d.close(); setField(c, { op: 'cover', cover }, msg); };
  row1.append(
    btn(c.pack ? 'Automatic' : 'Automatic (collage)', 'mini' + (cur === 'auto' ? ' on' : ''), () => set({ type: 'auto' }, 'Cover: automatic')),
  );
  if (c.pack) row1.append(btn('Collage of its parts', 'mini' + (cur === 'collage' ? ' on' : ''), () => set({ type: 'collage' }, 'Cover: collage')));
  const up = document.createElement('input');
  up.type = 'file';
  up.accept = 'image/*';
  up.hidden = true;
  up.onchange = async () => {
    const file = up.files[0];
    if (!file) return;
    d.close();
    try {
      const r = await call('/api/catalogs/cover?id=' + enc(c.id), { method: 'POST', body: file });
      done('Cover: your picture', r);
    } catch (e) { toast(e.message, 6000); }
  };
  row1.append(btn('Upload a picture…', 'mini' + (cur === 'upload' ? ' on' : ''), () => up.click(), 'image'), up);
  f.append(row1);
  f.append(el('small', 'cf-h', 'Or one of its files'));
  const grid = el('div', 'cv-grid');
  const files = [...c.attachments.filter((x) => x.kind === 'picture'), ...c.parts].slice(0, 60);
  for (const x of files) {
    const b = el('button', 'cv-pick' + (cur === 'file' && c.cover.path === x.path ? ' on' : ''));
    b.type = 'button';
    b.title = x.name;
    b.setAttribute('aria-label', `Use ${x.name} as the cover`);
    const im = document.createElement('img');
    im.alt = '';
    loadPicture(im, thumbUrl(x.path, x.v));
    b.append(im);
    b.onclick = () => set({ type: 'file', path: x.path }, `Cover: ${x.name}`);
    grid.append(b);
  }
  f.append(grid);
  const row = el('div', 'dbtns');
  row.append(btn('Close', '', () => d.close()));
  f.append(row);
  d.onclose = () => d.remove();
  d.showModal();
}

// The parts ticked on the catalog page (Pick parts) go to the queue, one item each.
export function queuePicked(items) {
  const c = page;
  if (!c) return;
  const want = new Set(items.map((i) => i.path));
  const parts = c.parts.filter((p) => want.has(p.path));
  if (parts.length) queueParts(c, parts);
}

export const onCatalogPage = () => !$('catp').hidden && !!page;

// ------------------------------------------------------------------ Wiring
export function initCatalogs() {
  $('gclose').onclick = () => back(dirHash(((page && page.where) || [''])[0] || ''));
  $('catp').addEventListener('scroll', () => { if (!$('catp').hidden) pageTop = $('catp').scrollTop; }, { passive: true });
  hooks.catalogRows = mergeView;
  countCatalogs();
}
