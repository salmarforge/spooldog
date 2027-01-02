// Card menu (long-press on a phone, right-click or the menu key on a desktop), multi-select with a bar at the
// bottom, the tag editor, and Hide with Undo. Cards are found by their data-path (files, folders, packs, files in
// a pack); a collection's heading carries data-coll.

import { openVersionsSheet } from './versions.js';
import { showLayers } from './gcodesheet.js';
import { $, dirHash, baseName, ARCH_RE, isCad } from './utils.js';
import { itemsFor, pickOutcome } from './planner.js';
import { state, sheetOpen, tagsOf, allTags, changeTags, setHidden, hiddenList, loadColl, qpost, loadQueue, go } from './api.js';
import { toast, toastAction, svgIcon } from './ui.js';
import { leaveCloses } from './backcloses.js';
import { TEXT, setShowHidden } from './filters.js';
import { showDir, runSearch, canDeleteFolder, deleteFolder } from './browse.js';
import { openCollections, moveColl, openSaveTo } from './collections.js';
import { downloadFileList } from './backup.js';
import { rescanFolder } from './scan.js';
import { CTEXT, openCreditEditor, initCredits } from './credits.js';
import { addToCatalog, takeOut, canTakeOut, queuePicked, onCatalogPage } from './catalogs.js';
import { canMove, openMove } from './move.js';
import { openPictureSheet, initOwnPictures } from './ownpic.js';
import { aiOn, suggestFor, descriptionBox } from './aisuggest.js';

const CARD_SEL = 'a.card[data-path], a.card[data-gcode], [data-coll]';
const LONG_MS = 480;

// ------------------------------------------------------------------ What a card stands for
function itemOf(el) {
  if (el.dataset.coll) return { coll: el.dataset.coll, name: el.dataset.name || 'Collection', el };
  const n = el.querySelector('.name');
  return { path: el.dataset.path, name: (n && n.textContent) || baseName(el.dataset.path), el };
}

function cardAt(t) {
  const el = t && t.closest ? t.closest(CARD_SEL) : null;
  if (!el || el.closest('#picker, #saveTo, #viewer, #cmenu')) return null;
  return el;
}


// ------------------------------------------------------------------ Refreshing what is on screen
export function refresh() {
  state.recentFiles = null;
  state.catRows = null;       // the catalog view shows tags and leaves hidden ones out
  viewerTags();
  if (!$('coll').hidden) { const y = $('coll').scrollTop; openCollections().then(() => { $('coll').scrollTop = y; }); return; }
  if (!$('viewer').hidden || sheetOpen()) return;
  if (state.searchMode) { runSearch(); return; }
  if (state.current === null) return;
  const y = window.scrollY;
  const here = state.current;
  state.current = null;
  showDir(here).then(() => window.scrollTo(0, y));
}

// ------------------------------------------------------------------ Hide with Undo
async function hide(items) {
  const paths = items.filter((i) => i.path).map((i) => i.path);
  const colls = items.filter((i) => i.coll).map((i) => i.coll);
  if (!paths.length && !colls.length) return;
  try { await setHidden(true, paths, colls); } catch (e) { toast(e.message, 5000); return; }
  state.hiddenPaths = state.hiddenPaths || new Set();
  for (const p of paths) state.hiddenPaths.add(p);
  for (const i of items) i.el && i.el.classList.add('gone');
  setTimeout(refresh, 180);
  const n = items.length;
  toastAction(n === 1 ? `Hidden: ${items[0].name}` : `${n} hidden`, 'Undo', async () => {
    try { await setHidden(false, paths, colls); } catch (e) { toast(e.message, 5000); return; }
    for (const p of paths) state.hiddenPaths.delete(p);
    refresh();
    toast(n === 1 ? 'It is back.' : 'They are back.');
  }, 7000);
}

// ------------------------------------------------------------------ Unhide (with the eye on)
// The path that hides p: p itself or the nearest folder above it on the hidden list.
function hiddenBy(p) {
  const h = state.hiddenPaths || new Set();
  const parts = p.split('/');
  for (let i = parts.length; i > 0; i--) {
    const a = parts.slice(0, i).join('/');
    if (h.has(a)) return a;
  }
  return p;
}

async function unhide(items) {
  const paths = [...new Set(items.filter((i) => i.path).map((i) => hiddenBy(i.path)))];
  const colls = items.filter((i) => i.coll).map((i) => i.coll);
  if (!paths.length && !colls.length) return;
  try { await setHidden(false, paths, colls); } catch (e) { toast(e.message, 5000); return; }
  for (const p of paths) state.hiddenPaths && state.hiddenPaths.delete(p);
  if (colls.length) await loadColl();
  refresh();
  const via = paths.find((p) => !items.some((i) => i.path === p));
  const msg = via && items.length === 1 ? TEXT.viaFolder(baseName(via))
    : items.length === 1 ? TEXT.shownAgain(items[0].name) : TEXT.manyShown(items.length);
  toastAction(msg, 'Undo', async () => {
    try { await setHidden(true, paths, colls); } catch (e) { toast(e.message, 5000); return; }
    for (const p of paths) state.hiddenPaths && state.hiddenPaths.add(p);
    if (colls.length) await loadColl();
    refresh();
  }, 7000);
}

function setEye(on, say) {
  setShowHidden(on);
  const b = $('eyeBtn');
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.classList.toggle('on', on);
  b.title = on ? TEXT.eyeOn : TEXT.eyeOff;
  b.setAttribute('aria-label', b.title);
  document.body.classList.toggle('showhid', on);
  if (!say) return;
  toast(on ? TEXT.eyeShown : TEXT.eyeGone);
  loadColl().then(refresh);
}

// ------------------------------------------------------------------ The viewer's tag line
let vtagTok = 0;
let activeModel = () => null;
function viewerTags() {
  const box = $('vtags');
  if (!box) return;
  const m = !$('viewer').hidden && activeModel();
  const t = ++vtagTok;
  if (!m) { box.innerHTML = ''; return; }
  tagsOf(m.path).then((info) => {
    if (t !== vtagTok) return;
    box.innerHTML = '';
    const mine = [...(info.own || []), ...(info.inherited || []).map((x) => x.tag)];
    for (const x of mine) box.append(chip(x, 'vt'));
    for (const x of info.rule || []) box.append(chip(x, 'vt rule'));
    box.title = mine.length || (info.rule || []).length ? TEXT.tagsTitle([...mine, ...(info.rule || [])]) : '';
  }).catch(() => { if (t === vtagTok) box.innerHTML = ''; });
}

// ------------------------------------------------------------------ The card menu
let menu = null;
let menuFor = null;
let menuBack = null;

function closeMenu(focusBack) {
  if (!menu || menu.hidden) return;
  menu.hidden = true;
  if (focusBack && menuBack && menuBack.isConnected) menuBack.focus();
  menuFor = null;
  menuBack = null;
}

function menuItem(label, icon, fn, cls) {
  const b = document.createElement('button');
  b.type = 'button';
  b.setAttribute('role', 'menuitem');
  if (cls) b.className = cls;
  const i = document.createElement('i');
  i.append(svgIcon(icon, 18));
  b.append(i, label);
  b.onclick = () => { closeMenu(false); fn(); };
  return b;
}

function openMenu(el, x, y) {
  const it = itemOf(el);
  if (!menu) {
    menu = document.createElement('div');
    menu.id = 'cmenu';
    menu.setAttribute('role', 'menu');
    menu.hidden = true;
    document.body.append(menu);
    menu.addEventListener('keydown', (e) => {
      const items = [...menu.querySelectorAll('[role=menuitem]')];
      const i = items.indexOf(document.activeElement);
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
      else if (e.key === 'Tab') closeMenu(false);
    });
  }
  menu.innerHTML = '';
  const h = document.createElement('div');
  h.className = 'cm-name';
  h.textContent = it.name;
  menu.append(h);
  if (el.dataset.gcode) menu.append(menuItem('Layers', 'layers', () => showLayers({ path: el.dataset.gcode, name: it.name })));
  if (it.path) {
    menu.append(menuItem('Tags…', 'tag', () => openTagEditor([it])));
    menu.append(menuItem(CTEXT.menu, 'licence', () => openCreditEditor([it], { onChange: refresh })));
    if (el.dataset.kind === 'model' && aiOn()) menu.append(menuItem('Suggest tags', 'tag', () => suggestFor(it.path)));
    menu.append(menuItem(selecting ? (sel.has(it.path) ? 'Unselect' : 'Select') : 'Select', 'check', () => {
      if (!selecting) startSelect();
      toggle(it);
    }));
    const queued = itemsFor(it.path);
    if (queued.length) menu.append(menuItem('Mark print outcome…', 'check', () => pickOutcome(queued)));
  }
  if (it.path && el.dataset.kind === 'dir') {
    menu.append(menuItem('Rescan this folder', 'refresh', () => rescanFolder(it.path)));
    menu.append(menuItem('File list (CSV)', 'down', () => downloadFileList(it.path)));
  }
  if (it.path && /^(model|dir)$/.test(el.dataset.kind || '') && !it.path.startsWith('@')) {
    menu.append(menuItem('Change picture…', 'camera', () => openPictureSheet(it.path, it.name)));
  }
  if (it.path && el.dataset.kind === 'model') menu.append(menuItem('Made from…', 'layers', () => openVersionsSheet(it.path, it.name)));
  const file = it.path || el.dataset.gcode;
  if (canMove(file)) menu.append(menuItem('Move to…', 'folder', () => openMove([file], { folders: el.dataset.kind === 'dir' && !ARCH_RE.test(file) ? 1 : 0 })));
  if (it.path && canTakeOut(el)) menu.append(menuItem('Take out of this catalog', 'close', () => takeOut([it.path])));
  else if (it.path && /^(model|picture)$/.test(el.dataset.kind || '') && !IN_PACK.test(it.path) && !isCad(it.path)) menu.append(menuItem('Add to catalog…', 'layers', () => addToCatalog([it])));
  if (it.path && el.dataset.kind === 'model') {     // as the viewer's star and Queue, without opening the model
    menu.append(menuItem('Add to a collection…', 'star', () => openSaveTo(it.path, () => {})));
    const open = openQueueItem(it.path);
    if (!isCad(it.path)) {
      if (open) menu.append(menuItem('Open in the queue', 'queue', () => go('#q/' + open.id)));
      if (!open || open.plate) menu.append(menuItem('Add to the queue', 'queue', () => queueOne(it)));     // one plate waiting is not the whole file
    }
  }
  if (it.coll && it.coll !== 'fav') menu.append(menuItem('Move into…', 'folder', () => moveColl(it.coll)));
  if (el.dataset.gcode) { /* Layers only */ } else if (el.dataset.hidden) menu.append(menuItem(TEXT.unhide, 'eye', () => unhide([it])));
  else menu.append(menuItem(it.coll ? 'Hide this collection' : 'Hide', 'hide', () => hide([it])));
  if (it.path && el.dataset.kind === 'dir' && canDeleteFolder(it.path)) {
    menu.append(menuItem('Delete folder…', 'trash', () => deleteFolder(it.path), 'danger-item'));
  }
  menuFor = el;
  menuBack = el;
  menu.setAttribute('aria-label', `Options for ${it.name}`);
  menu.hidden = false;
  const r = el.getBoundingClientRect();
  if (!x && !y) { x = r.left + 12; y = r.top + Math.min(r.height, 60); }   // opened from the keyboard
  const mw = menu.offsetWidth;
  const mh = menu.offsetHeight;
  const vw = document.documentElement.clientWidth;
  const vh = window.innerHeight;
  menu.style.left = Math.max(8, Math.min(x, vw - mw - 8)) + 'px';
  menu.style.top = Math.max(8, Math.min(y, vh - mh - 8)) + 'px';
  menu.querySelector('[role=menuitem]').focus({ preventScroll: true });
}

const IN_PACK = /\.(zip|7z|rar|tar|tgz|tar\.gz)\//i;      // a file inside a pack: the pack is its catalog
// The whole file's item before a plate's.
export const openQueueItem = (path) => {
  const open = ((state.queueData && state.queueData.items) || []).filter((i) => i.path === path && i.status !== 'printed');
  return open.find((i) => !i.plate) || open[0];
};

async function queueOne(it) {
  try {
    const q = await qpost('/api/queue', { path: it.path });
    await loadQueue();
    toastAction(`Added to the print queue: ${it.name}`, 'Open', () => go('#q/' + q.id));
  } catch (e) { toast('Could not add: ' + e.message, 5000); }
}

// ------------------------------------------------------------------ Multi-select
let selecting = false;
const sel = new Map();      // path -> item
let mo = null;

function markCards() {
  for (const a of document.querySelectorAll('a.card[data-path]')) {
    if (a.closest('#picker, #saveTo, #viewer')) continue;
    const on = sel.has(a.dataset.path);
    a.classList.toggle('sel', on);
    a.setAttribute('role', 'checkbox');
    a.setAttribute('aria-checked', on ? 'true' : 'false');
  }
}

function unmarkCards() {
  for (const a of document.querySelectorAll('a.card[data-path]')) {
    a.classList.remove('sel');
    a.removeAttribute('role');
    a.removeAttribute('aria-checked');
  }
}

// A new search keeps what was ticked: say how much of it is no longer on the page.
export function selText(picked, shown) {
  if (!picked.length) return 'Tap cards to select';
  const on = new Set(shown);
  const away = picked.filter((p) => !on.has(p)).length;
  return `${picked.length} selected${away ? `, ${away} not shown` : ''}`;
}

function renderBar() {
  const n = sel.size;
  $('selCount').textContent = selText([...sel.keys()], [...document.querySelectorAll('#list a.card[data-path], #collBody a.card[data-path]')].map((a) => a.dataset.path));
  $('selTags').disabled = $('selCredit').disabled = $('selHide').disabled = $('selCat').disabled = $('selQueue').disabled = !n;
  $('selQueue').hidden = !onCatalogPage();     // parts ticked on a catalog's page go to the queue
  $('selCat').hidden = onCatalogPage();
  const hid = [...sel.values()].filter((i) => i.el && i.el.dataset.hidden);
  // Hide for what is shown, Unhide for what is hidden (both when the selection is mixed).
  $('selUnhide').hidden = !state.showHidden || !hid.length;
  $('selHide').hidden = n > 0 && hid.length === n;
  $('selMove').disabled = !n;
  $('selMove').hidden = [...sel.keys()].some((p) => !canMove(p));
}

export function startSelect() {
  if (selecting) return;
  selecting = true;
  sel.clear();
  document.body.classList.add('selecting');
  $('selbar').hidden = false;
  $('selBtn').setAttribute('aria-pressed', 'true');
  markCards();
  renderBar();
  mo = new MutationObserver(() => { if (selecting) { markCards(); renderBar(); } });
  for (const id of ['list', 'collBody']) mo.observe($(id), { childList: true, subtree: true });
}

export function endSelect() {
  if (!selecting) return;
  selecting = false;
  sel.clear();
  if (mo) { mo.disconnect(); mo = null; }
  document.body.classList.remove('selecting');
  $('selbar').hidden = true;
  $('selBtn').setAttribute('aria-pressed', 'false');
  unmarkCards();
}

function toggle(it) {
  if (sel.has(it.path)) sel.delete(it.path);
  else sel.set(it.path, it);
  markCards();
  renderBar();
}

// ------------------------------------------------------------------ The tag editor
async function eachLimited(list, n, fn) {
  const out = new Array(list.length);
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, list.length) }, async () => {
    while (i < list.length) { const k = i++; out[k] = await fn(list[k]); }
  }));
  return out;
}

function chip(text, cls) {
  const c = document.createElement('span');
  c.className = 'tchip' + (cls ? ' ' + cls : '');
  const t = document.createElement('span');
  t.className = 'tchip-t';
  t.textContent = text;
  c.append(t);
  return c;
}

function chipBtn(label, icon, fn) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'tchip-x';
  b.setAttribute('aria-label', label);
  b.title = label;
  b.append(svgIcon(icon, 13));
  b.onclick = fn;
  return b;
}

export async function openTagEditor(items) {
  items = items.filter((i) => i.path);
  if (!items.length) return;
  const paths = items.map((i) => i.path);
  const many = paths.length > 1;

  const d = document.createElement('dialog');
  d.className = 'dlg tagdlg';
  d.setAttribute('aria-label', 'Tags');
  const f = document.createElement('form');
  f.method = 'dialog';
  const head = document.createElement('div');
  head.className = 'td-head';
  const h = document.createElement('h3');
  h.textContent = 'Tags';
  const who = document.createElement('small');
  who.textContent = many ? `${paths.length} selected` : items[0].name;
  head.append(h, who);
  const ownBox = document.createElement('div');
  ownBox.className = 'tchips';
  ownBox.setAttribute('aria-live', 'polite');
  const addRow = document.createElement('div');
  addRow.className = 'td-add';
  const inp = document.createElement('input');
  inp.type = 'text';
  inp.autocomplete = 'off';
  inp.enterKeyHint = 'done';
  inp.maxLength = 40;
  inp.placeholder = many ? 'Add a tag to all of them' : 'Add a tag';
  inp.setAttribute('aria-label', inp.placeholder);
  const addB = document.createElement('button');
  addB.type = 'button';
  addB.className = 'mini';
  addB.textContent = 'Add';
  addRow.append(inp, addB);
  const sugg = document.createElement('div');
  sugg.className = 'tsugg';
  const more = document.createElement('div');
  more.className = 'td-more';
  const descSlot = document.createElement('div');
  let desc = null;
  const row = document.createElement('div');
  row.className = 'dbtns';
  const done = document.createElement('button');
  done.type = 'submit';
  done.className = 'go';
  done.textContent = 'Done';
  row.append(done);
  f.append(head, ownBox, addRow, sugg, more, descSlot, row);
  d.append(f);
  document.body.append(d);
  leaveCloses(d);
  inp.disabled = addB.disabled = true;      // until the tags are loaded
  let addTypedTag = null;
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (inp.disabled) return;
    // Enter in the input adds (see onkeydown) and never closes; Done keeps what was typed but not yet added
    if (document.activeElement === inp && !inp.value.trim()) return;
    if (addTypedTag && !(await addTypedTag())) return;
    if (desc && desc.editing() && !(await desc.flush())) return;
    d.close();
  };
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => {
    if (e.target !== d || downOn !== d) return;
    // a tap beside the box keeps what was typed, as Done does
    if (!inp.disabled && (inp.value.trim() || (desc && desc.editing()))) { inp.blur(); f.requestSubmit(); } else d.close();
  };
  d.onclose = () => { d.remove(); if (changed) refresh(); };
  d.showModal();
  ownBox.textContent = 'Loading…';

  // own: path -> [tag]; the rest only for one path
  const own = new Map();
  let info = null;
  let used = [];
  try {
    const [infos, all] = await Promise.all([
      eachLimited(paths, 6, (p) => tagsOf(p)),
      allTags().catch(() => ({ tags: [] })),
    ]);
    infos.forEach((r, k) => own.set(paths[k], r.own || []));
    info = many ? null : infos[0];
    used = all.tags || [];
  } catch (e) {
    ownBox.textContent = `Could not load the tags (${e.message}).`;
    return;
  }

  const counts = () => {
    const m = new Map();
    for (const list of own.values()) {
      for (const t of list) {
        const k = t.toLowerCase();
        const c = m.get(k) || { tag: t, n: 0 };
        c.n++;
        m.set(k, c);
      }
    }
    return [...m.values()].sort((a, b) => b.n - a.n || a.tag.localeCompare(b.tag));
  };

  let changed = false;
  async function change(add, remove) {
    changed = true;
    try {
      const r = await changeTags(paths, add, remove);
      for (const x of r.items || []) own.set(x.path, x.own || []);
      if (r.message) toast(r.message, 6000);
      for (const t of add) {
        if (!used.some((u) => u.tag.toLowerCase() === t.toLowerCase())) used.push({ tag: t, count: 1 });
      }
    } catch (e) { toast(e.message, 5000); return false; } finally { draw(); }
    return true;
  }

  function drawSugg() {
    sugg.innerHTML = '';
    const have = new Set(counts().filter((c) => c.n === paths.length).map((c) => c.tag.toLowerCase()));
    for (const x of (info && info.inherited) || []) have.add(x.tag.toLowerCase());
    const q = inp.value.trim().toLowerCase();
    const list = used
      .filter((u) => !have.has(u.tag.toLowerCase()) && (!q || u.tag.toLowerCase().includes(q)))
      .sort((a, b) => (q ? (b.tag.toLowerCase().startsWith(q) - a.tag.toLowerCase().startsWith(q)) : 0) || b.count - a.count)
      .slice(0, 8);
    if (!list.length) return;
    const l = document.createElement('small');
    l.textContent = q ? 'Matching tags' : 'Used before';
    sugg.append(l);
    for (const u of list) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tchip tsug';
      b.textContent = '+ ' + u.tag;
      b.onclick = () => { inp.value = ''; change([u.tag], []); inp.focus(); };
      sugg.append(b);
    }
  }

  function draw() {
    ownBox.innerHTML = '';
    const cs = counts();
    if (!cs.length) {
      const e = document.createElement('small');
      e.className = 'td-none';
      e.textContent = many ? 'None of them has its own tags yet.' : 'No tags of its own yet.';
      ownBox.append(e);
    }
    for (const c of cs) {
      const all = c.n === paths.length;
      const ch = chip(c.tag, all ? '' : 'part');
      if (!all) {
        const s = document.createElement('small');
        s.textContent = `${c.n} of ${paths.length}`;
        ch.append(s);
        ch.append(chipBtn(`Add “${c.tag}” to all`, 'plus', () => change([c.tag], [])));
      }
      ch.append(chipBtn(many ? `Remove “${c.tag}” from all` : `Remove “${c.tag}”`, 'close', () => change([], [c.tag])));
      ownBox.append(ch);
    }
    drawSugg();
  }

  function drawMore() {
    more.innerHTML = '';
    if (!info) return;
    if ((info.inherited || []).length) {
      const s = document.createElement('div');
      s.className = 'td-sec';
      const l = document.createElement('small');
      l.textContent = 'From its folders (change them on the folder)';
      s.append(l);
      const box = document.createElement('div');
      box.className = 'tchips';
      for (const x of info.inherited) {
        const ch = chip(x.tag, 'inh');
        const a = document.createElement('a');
        a.href = dirHash(x.from);
        a.textContent = `from ${baseName(x.from)}`;
        a.title = `Open ${x.from}`;
        a.onclick = () => { endSelect(); d.close(); };
        ch.append(a);
        box.append(ch);
      }
      s.append(box);
      more.append(s);
    }
    if ((info.rule || []).length) {
      const s = document.createElement('div');
      s.className = 'td-sec';
      const l = document.createElement('small');
      l.textContent = 'From the catalog';
      s.append(l);
      const box = document.createElement('div');
      box.className = 'tchips';
      for (const t of info.rule) box.append(chip(t, 'rule'));
      s.append(box);
      more.append(s);
    }
    if (info.hidden) {
      const p = document.createElement('p');
      p.textContent = info.hiddenBy ? `Hidden, because ${baseName(info.hiddenBy)} is hidden.` : 'This one is hidden.';
      more.append(p);
    }
  }

  const addTyped = async () => {
    const typed = inp.value;
    const ts = typed.split(',').map((t) => t.trim()).filter(Boolean);
    if (!ts.length) return true;
    inp.value = '';
    const ok = await change(ts, []);
    if (!ok && !inp.value) inp.value = typed;
    return ok;
  };
  addTypedTag = addTyped;
  addB.onclick = () => { addTyped(); inp.focus(); };
  inp.onkeydown = (e) => {
    if (e.key === 'Enter' && inp.value.trim()) { e.preventDefault(); addTyped(); }
  };
  inp.oninput = drawSugg;
  inp.disabled = addB.disabled = false;
  draw();
  drawMore();
  if (info) {
    desc = descriptionBox(paths[0], info.description || '');
    descSlot.append(desc.node);
  }
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) inp.focus();
}

// ------------------------------------------------------------------ Wiring
export function initTags({ getActiveModel }) {
  hiddenList().then((h) => { state.hiddenPaths = new Set(h.paths || []); }).catch(() => {});
  activeModel = getActiveModel;
  initCredits({ getActiveModel, refresh });
  initOwnPictures(getActiveModel);
  setEye(state.showHidden, false);
  $('eyeBtn').onclick = () => setEye(!state.showHidden, true);
  new MutationObserver(viewerTags).observe($('vtitle'), { childList: true, characterData: true, subtree: true });

  // Long-press with a finger.
  let lp = null;
  let swallow = false;
  const cancel = () => { if (lp) { clearTimeout(lp.t); lp = null; } };
  document.addEventListener('pointerdown', (e) => {
    swallow = false;
    if (menu && !menu.hidden && !menu.contains(e.target)) closeMenu(false);
    if (e.pointerType === 'mouse') return;
    const el = cardAt(e.target);
    cancel();
    if (!el) return;
    const x = e.clientX;
    const y = e.clientY;
    lp = {
      x, y,
      t: setTimeout(() => {
        lp = null;
        swallow = true;
        if (navigator.vibrate) navigator.vibrate(8);
        if (menuFor !== el) openMenu(el, x, y);
      }, LONG_MS),
    };
  }, { passive: true });
  document.addEventListener('pointermove', (e) => {
    if (lp && Math.hypot(e.clientX - lp.x, e.clientY - lp.y) > 10) cancel();
  }, { passive: true });
  document.addEventListener('pointerup', cancel, { passive: true });
  document.addEventListener('pointercancel', cancel, { passive: true });

  // Right-click, the menu key, and Android's own long-press.
  document.addEventListener('contextmenu', (e) => {
    const el = cardAt(e.target);
    if (!el) return;
    e.preventDefault();
    if (lp) { cancel(); swallow = true; }
    if (menuFor === el && menu && !menu.hidden) return;
    openMenu(el, e.clientX, e.clientY);
  });

  // A tap after a long-press does nothing; while selecting, a tap on a card selects it.
  document.addEventListener('click', (e) => {
    if (swallow) {
      swallow = false;
      if (cardAt(e.target)) { e.preventDefault(); e.stopPropagation(); return; }
    }
    if (!selecting) return;
    const el = cardAt(e.target);
    if (!el || !el.dataset.path) return;
    e.preventDefault();
    e.stopPropagation();
    toggle(itemOf(el));
  }, true);

  window.addEventListener('scroll', () => closeMenu(false), { passive: true, capture: true });
  window.addEventListener('resize', () => closeMenu(false));
  window.addEventListener('hashchange', () => { closeMenu(false); endSelect(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && selecting && !document.querySelector('dialog[open]') && (!menu || menu.hidden)) endSelect();
  });

  $('selBtn').onclick = () => {
    if (selecting) { endSelect(); return; }
    startSelect();
    if (!document.querySelector('#list a.card[data-path]')) toast('Nothing to select here.');
  };
  $('selCancel').onclick = endSelect;
  $('selMove').onclick = () => {
    const folders = [...sel.values()].filter((i) => i.el && i.el.dataset.kind === 'dir' && !ARCH_RE.test(i.path)).length;
    openMove([...sel.keys()], { folders, done: endSelect });
  };
  $('selTags').onclick = () => openTagEditor([...sel.values()]);
  $('selCredit').onclick = () => openCreditEditor([...sel.values()], { onChange: refresh });
  $('selCat').onclick = () => { const items = [...sel.values()]; endSelect(); addToCatalog(items); };
  $('selQueue').onclick = () => { const items = [...sel.values()]; endSelect(); queuePicked(items); };
  $('selUnhide').onclick = () => {
    const items = [...sel.values()].filter((i) => i.el && i.el.dataset.hidden);
    endSelect();
    unhide(items);
  };
  $('selHide').onclick = async () => {
    const items = [...sel.values()].map((i) => ({ ...i, el: document.querySelector(`a.card[data-path="${CSS.escape(i.path)}"]`) }));
    endSelect();
    hide(items);
  };

  $('tTags').onclick = () => {
    const m = getActiveModel();
    if (m) openTagEditor([{ path: m.path, name: baseName(m.path).replace(/\.[^.]+$/, '') }]);
  };
}
