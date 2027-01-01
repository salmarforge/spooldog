// Directory browsing, breadcrumbs, Home rows, search, uploads & drag-and-drop.

import { cardForDrop, lightCard, dropOnCard } from './ownpic.js';
import { openLocal, OPENS, localShown } from './viewer/local.js';
import {
  $, enc, ROOT_NAME, cfg, inLib, inSource, noteHomeSources, catLib, inCatLib, ARCH_RE, UP_RE, parentOf, projName, baseName, stem,
  dirHash, viewHash, thumbUrl, fmtSize, fmtEst, qDescribe, printedAt,
} from './utils.js';
import {
  state, hooks, RECENT_KEY, sheetOpen, go, qpost, uploadOne, loadQueue,
  loadColl, loadCatalog, forget, saveSpot, allTags, nowPrintingId,
} from './api.js';
import {
  TEXT, hidQ, hasAllTags, tagQuery, tally, toggleTag, chipRow,
  tb, tbGridOn, tbNarrowed, tbQuery, toolbar, counterText, matchCounts,
} from './filters.js';
import { canLine, canNote } from './canprint.js';
import {
  CTEXT, creditActive, clearCredit, creditQuery, creditMatch, creditTitle, creditChipsFor, creditCards,
} from './credits.js';
import {
  ask, sure, toast, toastAction, card, fileCard, resultCard, section,
  svgIcon, emptyState, errorState, skeletonGrid, openPhoto, dropPhoto, photoCount, dismissPhoto, applyBadges, logPhotos, badgeState,
} from './ui.js';
import { askDelete, trashFile, offerUndo } from './filedelete.js';
import { canMove, openMove } from './move.js';
import { showWelcome } from './welcome.js';
import { toPrint } from './toprint.js';
import { uploadedMessage } from './uploadmsg.js';
import { gcodeLine, openGcode } from './gcodesheet.js';
import { catalogParts, catalogResult, scopeChip, scopeQ, catScope } from './catalogs.js';
import { saveSmart, collSelect } from './collections.js';
import { readmeBox, fileRows } from './packfiles.js';
import { similarSection } from './similar.js';
import { loadPicture } from './pictures.js';
import { filedToast, refreshApprovals } from './approvals.js';

let listToken = 0;
let searchTimer = null;

export function bumpListToken() {
  listToken++;
}

export function canDeleteFolder(path) {
  if (!path || path.startsWith('@')) return false;
  const parts = path.split('/');
  if (parts.length < 2) return false;
  if (inSource(path) || inLib(path) || (cfg.protected || []).some((l) => l.path === path || l.path.startsWith(path + '/'))) return false;
  if (parts.some((p) => ARCH_RE.test(p) || p.startsWith('.'))) return false;
  return true;
}

function currentFolderTarget(path = state.current) {
  const p = path || '';
  if (!canDeleteFolder(p)) return '';
  const parts = p.split('/');
  const up = state.lastList && state.lastList.path === p ? state.lastList.up : undefined;
  if (parts.length === 3 && up === parts[0]) return `${parts[0]}/${parts[1]}`;
  return p;
}

// The same limits as the 3D view; anything else the server refuses with its own reason.
const canDeletePicture = (p) => state.write !== 'readonly' && !inSource(p) && !inLib(p) && !p.split('/').slice(0, -1).some((s) => ARCH_RE.test(s));

let deletingPicture = false;

async function deletePicture(path, goNext) {
  if (deletingPicture) return;
  deletingPicture = true;
  try {
    if (!await askDelete(path)) return;
    const r = await trashFile(path);
    if (!r) return;
    const putBack = dropPhoto(path);
    if (!goNext || !photoCount()) dismissPhoto();
    const refresh = async () => {
      if (state.searchMode) runSearch();
      else if (state.current === parentOf(path)) await showDir(state.current, { silent: true });
    };
    await refresh();
    offerUndo(r, async () => { putBack(); await refresh(); });
  } finally { deletingPicture = false; }
}

export async function deleteFolder(path) {
  if (!canDeleteFolder(path)) return;
  const printed = state.queueData && state.queueData.items.some((i) => i.path && i.path.startsWith(path + '/') && i.status === 'printed');
  if (!await sure({
    title: 'Delete this folder?',
    quote: baseName(path),
    text: 'Everything inside this folder moves to the library’s .trash folder for 30 days and can be brought back from there, then it is gone for good.'
      + (printed ? ' Entries under Printed stay, but will no longer open the models.' : ''),
    ok: 'Delete folder',
    danger: true,
  })) return;
  try {
    const r = await qpost('/api/delete', { path });
    const up = parentOf(path);
    state.refsCache.clear();
    state.recentFiles = null;
    state.catRows = null;
    forget(path);
    const inside = state.current === path || (state.current || '').startsWith(path + '/');
    if (inside && !state.searchMode) {
      history.replaceState(null, '', dirHash(up));
      state.current = null;
      hooks.route();
    } else if (state.searchMode) {
      runSearch();
    } else if (state.current !== null) {
      const y = window.scrollY;
      const here = state.current;
      state.current = null;
      showDir(here).then(() => window.scrollTo(0, y));
    }
    toastAction(`Deleted ${baseName(path)}.`, 'Undo', async () => {
      try {
        await qpost('/api/delete', { undo: true, trash: r.trash, was: r.was });
        state.recentFiles = null;
        state.catRows = null;
        toast('Folder put back.');
        if (!sheetOpen() && $('viewer').hidden) {
          if (state.searchMode) runSearch();
          else if (state.current === up) { state.current = null; showDir(up); }
        }
      } catch (e) { toast(e.message, 6000); }
    }, 10000);
  } catch (e) { toast(e.message, 7000); }
}

// Show the end of the path, but never cut off the start of the last name.
function showLastCrumb() {
  const c = $('crumbs');
  if (c.lastChild) c.scrollLeft = c.lastChild.offsetLeft - c.offsetLeft;
}

export function crumbs(path, gone) {
  const c = $('crumbs');
  c.innerHTML = '';
  const parts = path ? path.split('/') : [];
  // A project's `source` folder is the project to the reader: end the path on its name.
  if (parts.length > 2 && /^source$/i.test(parts[parts.length - 1])) parts.pop();
  const add = (label, p) => {
    if (c.childNodes.length) {
      const s = document.createElement('span');
      s.textContent = '›';
      s.setAttribute('aria-hidden', 'true');
      c.append(s);
    }
    const a = document.createElement('a');
    a.textContent = a.title = label;
    a.href = dirHash(p);
    c.append(a);
  };
  add(parts.length ? 'Home' : ROOT_NAME, '');
  parts.forEach((p, i) => add(p, parts.slice(0, i + 1).join('/')));
  requestAnimationFrame(showLastCrumb);
  $('back').hidden = !path;
  const ro = inSource(path);
  const locked = state.write === 'readonly';
  $('roTag').hidden = !ro;
  $('addBtn').hidden = ro || locked;
  const target = gone ? '' : currentFolderTarget(path);
  $('renBtn').hidden = locked || !(target && target.split('/').length === 2);
  $('delBtn').hidden = locked || !target;
  $('moveBtn').hidden = !target || !canMove(target);
  $('delBtn').title = target ? `Delete folder “${baseName(target)}”` : 'Delete this folder';
  $('delBtn').setAttribute('aria-label', $('delBtn').title);
}

let rootEmpty = false;

function notHere(e) {
  return emptyState({
    icon: 'folder',
    title: e.gone ? 'The drive or share is not there' : 'That folder is not here',
    text: e.gone ? e.message : 'It may have been moved or renamed.',
    actionLabel: 'Go to Home',
    onAction: () => go('#/'),
  });
}

export async function showDir(path, opts = {}) {
  const silent = opts.silent === true;        // a live refresh: keep what is on screen until the new listing is ready
  if (path && tbGridOn(false)) return showGrid(path, opts);
  if (state.current !== null) state.scrollPos.set(state.current, window.scrollY);
  const main = $('list');
  const t = ++listToken;
  const skelT = silent ? 0 : setTimeout(() => {
    if (t === listToken) {
      main.innerHTML = '';
      main.append(skeletonGrid(8));
    }
  }, 120);

  let data;
  try {
    const r = await fetch('/api/list?path=' + enc(path) + hidQ());
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      const er = new Error(j.error || r.status);
      er.notFound = r.status === 404;
      er.gone = j.code === 'source_gone';
      throw er;
    }
    data = await r.json();
  } catch (e) {
    clearTimeout(skelT);
    if (t !== listToken) return;
    main.innerHTML = '';
    if (e.notFound) {
      main.append(notHere(e));
    } else {
      main.append(errorState(`Could not open this: ${e.message}`, () => showDir(path)));
    }
    state.current = path;
    crumbs(path, e.notFound);
    return;
  }
  clearTimeout(skelT);
  if (t !== listToken) return;
  if (data.path !== path) history.replaceState(null, '', dirHash(data.path));
  if (data.path === '') noteHomeSources(data.folders);
  state.current = data.path;
  state.lastList = data;
  crumbs(state.current);
  renderList(data);
  window.scrollTo(0, state.scrollPos.get(state.current) || 0);
  saveSpot();
}

const packSection = (archives) => section('Packs', archives.map((z) => card({
  href: dirHash(z.path),
  thumb: thumbUrl(z.path, z.v),
  name: z._title || z.name.replace(ARCH_RE, ''),
  path: z.path,
  kind: 'dir',
  sub: z._title ? [z._tags, fmtSize(z.size)].filter(Boolean).join(' · ') : fmtSize(z.size),
  badge: z.kind || 'ZIP',
  icon: 'pack',
  tagged: z.tagged,
  hidden: z.hidden,
})));

const pictureSection = (pictures) => section('Pictures', pictures.map((p) => card({
  thumb: thumbUrl(p.path, p.v),
  name: p.name,
  icon: 'image',
  onclick: () => openPhoto(p.path, pictures.map((x) => ({ p: x.path, note: x.name })),
    canDeletePicture(p.path) ? deletePicture : null),
  path: p.path,
  kind: 'picture',
  tagged: p.tagged,
  hidden: p.hidden,
})));

// What a sorted or flat folder shows besides its models. A listing that skipped down into an only folder is
// left to that folder's card, when there is one.
export function gridRest(path, plain, data, flat) {
  if (!plain || (plain.path !== path && data.folders.length)) plain = { folders: [], archives: [], pictures: [], files: [] };
  const shown = new Set(data.folders.map((f) => f.path));
  return {
    folders: flat ? [] : plain.folders.filter((f) => !shown.has(f.path)),
    archives: plain.archives.filter((z) => !shown.has(z.path)),
    pictures: plain.pictures,
    files: plain.files,
  };
}

// Folders without models come from another listing: they take their place by name, not at the end.
export function folderRows(counted, others) {
  const key = (f) => f.name.toLowerCase();
  return [...counted, ...others].sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0));
}

export function renderList(data) {
  const main = $('list');
  main.innerHTML = '';
  const p40 = data.path || '';
  if (p40 !== '') {
    const { count } = libToolbar(main, false);
    fillCount(count, tbQuery({ path: p40, limit: 1 }), false, true);
  }
  if (p40 === '') {
    const top = document.createElement('div');
    top.id = 'homeTop';
    const chips = document.createElement('div');
    chips.id = 'homeTags';
    const hq = document.createElement('div');
    hq.id = 'homeQueue';
    main.append(top, chips, hq);
    allTags().then((d) => {
      if (!chips.isConnected) return;
      const row = chipRow(d.tags || [], (t) => { toggleTag(t); hooks.showSearch(); runSearch(); }, () => {});
      if (row) chips.append(row);
    }).catch(() => {});
  }
  if (p40 && !p40.includes('/') && !(data.folders || []).length && (data.models || []).length) {
    const n = document.createElement('p');
    n.className = 'snote';
    n.textContent = 'The models in this folder sit directly in it; there are no project folders below.';
    main.append(n);
  }
  const LIB = catLib();
  if (LIB && (p40 === parentOf(LIB) || inCatLib(p40)) && p40 !== '') {
    const b = document.createElement('a');
    b.className = 'kbanner';
    b.href = '#k?s=lib';
    const fac = p40.startsWith(LIB + '/') ? p40.slice(LIB.length + 1).split('/')[0] : '';
    const top = (cfg.catalog.folders || {})[fac];
    if (fac && top) b.href = '#k?s=lib&f=' + enc(top);
    const ico = document.createElement('span');
    ico.className = 'kb-ico';
    ico.append(svgIcon('shield', 20));
    const txt = document.createElement('div');
    txt.className = 'kb-txt';
    txt.innerHTML = '<b></b><small>Browse and filter everything in this library</small>';
    txt.querySelector('b').textContent = `Catalogs in ${cfg.catalog.label}`;
    const arr = document.createElement('span');
    arr.className = 'kb-arr';
    arr.append(svgIcon('chevRight', 20));
    b.append(ico, txt, arr);
    main.append(b);
  }

  if (LIB && p40.startsWith(LIB + '/') && state.catRows) {
    for (const z of data.archives) {
      const r = state.catByPath.get(z.path);
      if (r) { z._title = r[1]; z._tags = [r[4], r[5]].filter(Boolean).join(' · '); }
    }
  } else if (LIB && p40.startsWith(LIB + '/') && !state.catRows) {
    loadCatalog().then((rows) => { if (rows && state.current === p40 && !state.searchMode) renderList(data); });
  }

  const folders = p40 === ''
    ? [...data.folders].sort((a, b) => (a.name === 'Archive') - (b.name === 'Archive'))
    : data.folders;

  const cat = catalogParts(data);       // folders, packs and files that show as one catalog card each
  if (cat.banner) main.append(cat.banner);
  const readme = readmeBox(data);       // inside a pack: its readme on top, folded
  if (readme) main.append(readme);

  const parts = [
    section('Catalogs', cat.cards),
    section(p40 === '' ? 'Categories' : 'Folders', folders.filter(cat.keep).map((f) => {
      const c = card({
        href: dirHash(f.path),
        thumb: thumbUrl(f.path, f.v),
        name: f.name,
        icon: 'folder',
        path: f.path,
        kind: 'dir',
        tagged: f.tagged,
        hidden: f.hidden,
      });
      if (p40 === '' && f.name === 'Archive') c.classList.add('dim');
      return c;
    }), p40 === '' ? 'grid cats' : 'grid'),
    section('Models', data.models.filter(cat.keep).map((m) => card({
      href: viewHash(m.path),
      thumb: thumbUrl(m.path, m.v),
      name: m.name,
      sub: `${m.name.split('.').pop().toUpperCase()} · ${fmtSize(m.size)}`,
      icon: 'model',
      path: m.path,
      kind: 'model',
      tagged: m.tagged,
      hidden: m.hidden,
    }))),
    section('Print files', (data.gcode || []).map((g) => card({
      thumb: thumbUrl(g.path, g.v),
      name: g.name,
      sub: gcodeLine(g.facts) || `G-code · ${fmtSize(g.size)}`,
      badge: 'GCODE',
      icon: 'model',
      onclick: () => openGcode(g),
      gcode: g.path,
      tagged: g.tagged,
      hidden: g.hidden,
    }))),
    packSection(data.archives.filter(cat.keep)),
    pictureSection(data.pictures),
  ].filter(Boolean);

  for (const p of parts) main.append(p);
  if (p40 === '') { renderHomeRows(main, data.files || []); showWelcome(main, data.models.length + (data.archives?.length ?? 0)); }
  applyBadges(main);
  creditCards(main, [...folders, ...data.models, ...data.archives]);

  if (p40 !== '' && data.files.length) main.append(section('Other files', fileRows(data.files), 'files'));
  similarSection(main, data);

  rootEmpty = p40 === '' && !parts.length && !data.files.length;
  if (rootEmpty) {
    main.append(emptyState({
      icon: 'folder',
      title: 'No models yet',
      text: 'Add a few model files to get started, or point Spooldog at a folder of them in Setup.',
      actionLabel: state.write === 'readonly' ? '' : 'Add models',
      onAction: () => $('addBtn').click(),
      secondLabel: 'Open Setup',
      onSecond: () => go('#s'),
    }));
  } else if (!parts.length && !data.files.length) {
    main.append(emptyState({
      icon: 'folder',
      title: 'This folder is empty',
      text: inSource(p40)
        ? 'This folder is only read by Spooldog.'
        : 'Drop STL, 3MF, OBJ or zip files here, or use the + button (Add files) in the top right.',
    }));
  }
}

// ------------------------------------------------------------------ Home rows & uploads
function homeHead(title, count, linkLabel, linkHref) {
  const wrap = document.createElement('div');
  wrap.className = 'home-head';
  const h = document.createElement('h2');
  h.textContent = count ? `${title} · ${count}` : title;
  wrap.append(h);
  if (linkLabel && linkHref) {
    const a = document.createElement('a');
    a.className = 'home-more';
    a.href = linkHref;
    a.textContent = linkLabel;
    wrap.append(a);
  }
  return wrap;
}

function hrow(title, nodes, opts = {}) {
  if (!nodes.length) return null;
  const sec = document.createElement('div');
  sec.className = 'home-sec';
  sec.append(homeHead(title, opts.count ?? nodes.length, opts.linkLabel, opts.linkHref));
  const wrap = document.createElement('div');
  wrap.className = 'hrow-wrap';
  const g = document.createElement('div');
  g.className = 'hrow home-grid';
  g.append(...nodes);
  wrap.append(g);
  sec.append(wrap);
  return sec;
}

const HQ_RANK = { printing: 4, uploaded: 3, sliced: 2, queued: 1 };
const HQ_BADGE = {
  printing: ['Printing', 'b-print'],
  uploaded: ['On printer', 'b-up'],
  sliced: ['Sliced', 'b-q'],
  queued: ['Queued', 'b-q'],
};

function renderHomeQueue() {
  const host = $('homeQueue');
  if (!host || !host.isConnected) return;
  host.innerHTML = '';
  const items = (state.queueData && state.queueData.items) || [];
  const now = nowPrintingId();
  const active = toPrint(items);
  if (!active.length) return;

  const stOf = (it) => ((it.id === now || (badgeState.pf && it.gcode && baseName(it.gcode) === badgeState.pf)) ? 'printing' : it.status);
  const sorted = [...active].sort((a, b) => (HQ_RANK[stOf(b)] || 0) - (HQ_RANK[stOf(a)] || 0));
  host.append(homeHead('Up next', active.length, 'Open queue →', '#queue'));

  const wrap = document.createElement('div');
  wrap.className = 'hrow-wrap';
  const row = document.createElement('div');
  row.className = 'hq-row';
  for (const it of sorted.slice(0, 6)) {
    const st = stOf(it);
    const [btxt, bcls] = HQ_BADGE[st] || [st, 'b-q'];
    const a = document.createElement('a');
    a.className = 'hq-card' + (st === 'printing' ? ' is-printing' : '');
    a.href = '#q/' + it.id;

    const img = document.createElement('div');
    img.className = 'hq-img';
    const im = document.createElement('img');
    im.decoding = 'async';
    im.alt = '';
    im.onload = () => im.classList.add('ok');
    im.onerror = () => im.remove();
    loadPicture(im, thumbUrl(it.path, ''));
    const ph = document.createElement('div');
    ph.className = 'ph';
    ph.append(svgIcon('model', 22));
    img.append(im, ph);

    const mid = document.createElement('div');
    mid.className = 'hq-mid';
    const nm = document.createElement('b');
    nm.textContent = stem(it.path);
    const meta = document.createElement('div');
    meta.className = 'hq-meta';
    const badge = document.createElement('span');
    badge.className = 'hq-st ' + bcls;
    badge.textContent = btxt;
    const sub = document.createElement('small');
    const bits = [];
    const desc = qDescribe(it);
    if (desc) bits.push(desc);
    const est = fmtEst(it.estimate);
    if (est) bits.push(est);
    if (!bits.length) bits.push(projName(it.path));
    sub.textContent = bits.join(' · ');
    meta.append(badge, sub);
    mid.append(nm, meta);

    a.append(img, mid);
    row.append(a);
  }
  wrap.append(row);
  host.append(wrap);
}

function printedCards() {
  const items = (state.queueData && state.queueData.items) || [];
  const done = items.filter((it) => it.status === 'printed' && !isHiddenPath(it.path));
  if (!done.length) return [];
  done.sort((a, b) => printedAt(b).localeCompare(printedAt(a)));
  const seen = new Set();
  const out = [];
  for (const it of done) {
    if (seen.has(it.path)) continue;
    seen.add(it.path);
    const pics = logPhotos(it);
    const thumb = pics.length ? pics[pics.length - 1].p : thumbUrl(it.path, '');
    const when = printedAt(it).slice(5, 10).replace('-', '/');
    const sub = [when ? `Printed ${when}` : 'Printed', projName(it.path)].filter(Boolean).join(' · ');
    out.push(card({
      href: '#q/' + it.id,
      thumb,
      name: stem(it.path),
      sub,
      icon: 'model',
      path: it.path,
      kind: 'model',
    }));
    if (out.length >= 7) break;
  }
  return out;
}

function rootFilesBox(files) {
  if (!files || !files.length) return null;
  const det = document.createElement('details');
  det.className = 'filedbox rootfiles';
  const sum = document.createElement('summary');
  sum.textContent = `Other files in this folder · ${files.length}`;
  det.append(sum);
  const box = document.createElement('div');
  box.className = 'files';
  for (const f of files) {
    const a = document.createElement('a');
    a.href = '/raw?path=' + enc(f.path);
    const sp = document.createElement('span');
    sp.textContent = f.name;
    const sm = document.createElement('small');
    sm.textContent = fmtSize(f.size);
    a.append(sp, sm);
    box.append(a);
  }
  det.append(box);
  return det;
}

let homeFillFn = null;
export function refreshHomeQueue() {
  if (state.current === '' && !state.searchMode) {
    renderHomeQueue();
    if (homeFillFn) homeFillFn();
  }
}

// "Always put files like this here?": offered once after someone picks a place for a waiting upload.
// Yes saves a learned rule from the words left as chips; No (or Yes) closes it.
let filingOffer = null;
// The collection picked on a waiting upload's row, by path: the list redraws when uploads change, keep the choice.
const collPick = new Map();

// "Also add to [collection]" under a row; hidden while there are no collections to pick.
function collLine(sel) {
  const line = document.createElement('label');
  line.className = 'upcollrow';
  line.hidden = true;
  line.append(Object.assign(document.createElement('span'), { textContent: 'Also add to' }), sel);
  sel.onready = (n) => { line.hidden = !n; };
  return line;
}

function offerCard() {
  const o = filingOffer;
  const box = document.createElement('div');
  box.className = 'uprow upoffer';
  const q = document.createElement('p');
  q.textContent = 'Always put files like this here?';
  const sub = document.createElement('small');
  sub.textContent = 'Files with these words in the name. Tap a word to leave it out.';
  const words = document.createElement('div');
  words.className = 'krow upchips';
  const close = () => { filingOffer = null; box.remove(); };
  const yes = document.createElement('button');
  const drawWords = () => {
    words.innerHTML = '';
    for (const w of o.words) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini on';
      b.title = `Leave out “${w}”`;
      b.append(w, svgIcon('close', 12));
      b.onclick = () => { o.words = o.words.filter((x) => x !== w); drawWords(); };
      words.append(b);
    }
    yes.disabled = !o.words.length;
  };
  const place = document.createElement('select');
  place.className = 'upplace';
  place.setAttribute('aria-label', 'Where they go');
  for (const [v, label] of [['', o.short], ...(o.project ? [['p', `${o.short} › ${o.project}`]] : [])]) {
    const op = document.createElement('option');
    op.value = v;
    op.textContent = label;
    place.append(op);
  }
  place.value = o.place || '';
  place.onchange = () => { o.place = place.value; };     // the list redraws when uploads change: keep the choice
  const coll = collSelect(o.collection || '', { onChange: (v) => { o.collection = v; } });
  const acts = document.createElement('div');
  acts.className = 'krow upchips';
  yes.type = 'button';
  yes.className = 'mini sendb';
  yes.textContent = 'Yes';
  yes.onclick = async () => {
    try {
      const collection = coll.picked();
      const cname = coll.pickedName();
      await qpost('/api/filing/learned', { words: o.words, to: o.to, project: place.value ? o.project : '', collection });
      close();
      toast(`Next time files with ${o.words.join(', ')} in the name go there${cname ? ` and into ${cname}` : ''} by themselves. Setup › Filing lists it.`, 6000);
    } catch (err) { toast(err.message, 4000); }
  };
  const no = document.createElement('button');
  no.type = 'button';
  no.className = 'mini';
  no.textContent = 'No';
  no.onclick = close;
  acts.append(place, yes, no);
  drawWords();
  box.append(q, sub, words, acts, collLine(coll));
  return box;
}

// Where AI would file an upload nobody could place; the same proposal as on the Approvals page.
function aiLine(ai, d) {
  const box = document.createElement('div');
  box.className = 'upai';
  const short = (d.short || {})[ai.category] || ai.category;
  const where = ai.project ? `${short} › ${ai.project}` : ai.new ? `a new project “${ai.new}” in ${short}` : `the ${short} library`;
  const text = document.createElement('p');
  text.className = 'upwhy';
  const b = document.createElement('b');
  b.textContent = `AI suggests ${where}`;
  text.append(b, document.createElement('br'), ai.why);
  const acts = document.createElement('div');
  acts.className = 'krow';
  for (const yes of [true, false]) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'mini' + (yes ? ' sendb' : '');
    btn.textContent = yes ? 'Approve' : 'Deny';
    btn.onclick = async () => {
      for (const x of acts.children) x.disabled = true;
      try {
        const r = await qpost(`/api/proposals/${ai.id}/${yes ? 'approve' : 'deny'}`, {});
        if (r.state === 'approved') filedToast(r, refreshUploads);
        else if (r.state === 'failed') toast(r.message, 5000);
      } catch (err) { toast(err.message, 4000); }
      refreshApprovals();
      refreshUploads();
    };
    acts.append(btn);
  }
  box.append(text, acts);
  return box;
}

function uploadRow(p, d, soon) {
  const s = p.suggest;
  const row = document.createElement('div');
  row.className = 'uprow' + (!soon && d.writable ? ' needs-pick' : '');
  const a = document.createElement('a');
  a.href = ARCH_RE.test(p.path) ? dirHash(p.path) : viewHash(p.path);
  a.innerHTML = '<img alt=""><span><b></b><small></small></span>';
  const im = a.querySelector('img');
  im.src = thumbUrl(p.path, p.v);
  im.onerror = () => im.remove();
  let name = s.name || stem(p.path);
  a.querySelector('b').textContent = name;
  const dest = s.category ? ((d.inboxes || []).includes(s.category) ? `${s.category} library` : `${s.category} › ${s.project || name}`) : '';
  const why = dest && !p.ignored ? (s.why || '').trim() : '';
  if (why) a.title = why;
  a.querySelector('small').textContent = soon
    ? `Filing itself within about 3 minutes → ${dest}`
    : !d.writable
      ? (dest ? `Goes to ${dest} (filing is off for now)` : `${p.path} · ${fmtSize(p.size)}`)
      : (dest && !p.ignored ? `Suggested: ${dest} · ${p.path}`
        : (d.categories.length ? `${p.path} · ${fmtSize(p.size)} · choose where it goes` : `${p.path} · ${fmtSize(p.size)} · sits directly in the library folder`));
  row.append(a);
  // The reason, as plain text under the row (a tooltip never shows on a phone).
  const whyLine = why ? Object.assign(document.createElement('p'), { className: 'upwhy', textContent: why }) : null;

  if (d.writable) {
    const chips = document.createElement('div');
    chips.className = 'krow upchips';
    // "Also add to" a collection, with the suggested one already picked; sent with the place in one go.
    const sugColl = s.collection && !p.ignored ? s.collection : '';
    const coll = collSelect(collPick.has(p.path) ? collPick.get(p.path) : sugColl,
      { onChange: (v) => collPick.set(p.path, v) });
    const ren = document.createElement('button');
    ren.type = 'button';
    ren.className = 'mini';
    ren.title = 'Change the name this project is filed under';
    ren.append(svgIcon('edit', 13));
    ren.append(document.createTextNode('Name'));
    let renamed = false;
    ren.onclick = async () => {
      const n = await ask({ title: 'Project name', value: name, ok: 'Save' });
      if (n && n.trim()) { name = n.trim(); renamed = true; a.querySelector('b').textContent = name; }
    };
    // The suggested place comes first, so it is in view on a phone; the other places follow in Setup's order.
    const sug = dest && !p.ignored && d.categories.includes(s.category) ? s.category : '';
    for (const c of sug ? [sug, ...d.categories.filter((x) => x !== sug)] : d.categories) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini' + (c === s.category ? ' on' : '');
      b.textContent = (d.short || {})[c] || c;
      b.onclick = async () => {
        try {
          const into = c === s.category && s.project && !renamed ? s.project : '';
          const rule = c === s.category && s.rule && s.rule !== 'words' && s.rule !== 'library' ? s.rule : '';
          const collection = coll.picked();
          const cname = coll.pickedName();
          const e = await qpost('/api/uploads/file', { path: p.path, category: c, name, into, rule, collection });
          collPick.delete(p.path);
          filingOffer = c !== s.category && (s.words || []).length ? {
            words: [...s.words], to: c, short: (d.short || {})[c] || c,
            project: (d.inboxes || []).includes(c) ? '' : e.project.split('/').slice(1).join('/'),
            collection: e.collection || '',
          } : null;
          toastAction(`Filed in ${e.category}${e.collection && cname ? ` and added to ${cname}` : ''}.`, 'Undo', async () => {
            try { await qpost('/api/uploads/undo', { id: e.id }); refreshUploads(); }
            catch (err) { toast(err.message, 4000); }
          });
          refreshUploads();
        } catch (err) { toast(err.message, 4000); }
      };
      chips.append(b);
    }
    chips.append(ren);
    row.append(chips, collLine(coll));
  }
  if (whyLine) row.append(whyLine);
  if (p.ai && d.writable) row.append(aiLine(p.ai, d));
  return row;
}

function uploadRows(which) {
  const d = state.uploadsData;
  if (!d) return null;
  const frag = document.createDocumentFragment();
  const todo = d.pending.filter((p) => !(d.auto && d.writable && p.suggest.category && p.suggest.sure && (p.suggest.name || (d.inboxes || []).includes(p.suggest.category)) && !p.ignored));
  const soon = d.pending.filter((p) => !todo.includes(p));
  if (which === 'pending' && filingOffer) frag.append(offerCard());
  if (which === 'pending' && d.pending.length) {
    const h = document.createElement('h2');
    h.textContent = `New uploads · ${d.pending.length}`;
    frag.insertBefore(h, frag.firstChild);
    if (d.writable && !d.categories.length) {
      const n = document.createElement('p');
      n.className = 'snote';
      n.append('These models sit directly in your library folder. Folders become categories: ');
      const a = document.createElement('a');
      a.href = '#s';
      a.textContent = 'set them up in Setup';
      n.append(a, '.');
      frag.append(n);
    }
    const list = document.createElement('div');
    list.className = 'uplist';
    for (const p of [...soon, ...todo]) list.append(uploadRow(p, d, soon.includes(p)));
    frag.append(list);
  }
  const filed = (d.filed || []).filter((e) => !e.undone);
  if (which === 'filed' && filed.length) {
    const det = document.createElement('details');
    det.className = 'filedbox';
    det.open = localStorage.getItem('prints.filedOpen') === '1';
    det.ontoggle = () => localStorage.setItem('prints.filedOpen', det.open ? '1' : '0');
    const h = document.createElement('summary');
    h.textContent = `Filed for you this week · ${filed.length}`;
    det.append(h);
    const list = document.createElement('div');
    list.className = 'uplist';
    for (const e of filed.slice(0, 6)) {
      const row = document.createElement('div');
      row.className = 'uprow filed';
      const a = document.createElement('a');
      a.href = dirHash(parentOf(e.dst).replace(/\/source$/, ''));
      a.innerHTML = '<img alt=""><span><b></b><small></small></span>';
      const im = a.querySelector('img');
      im.src = thumbUrl(e.dst, e.t);
      im.onerror = () => {
        const ph = document.createElement('i');
        ph.className = 'noimg';
        ph.append(svgIcon('model', 22));
        im.replaceWith(ph);
      };
      a.querySelector('b').textContent = (d.inboxes || []).includes(e.category) ? baseName(e.dst) : e.project.split('/').pop();
      a.querySelector('small').textContent = `${e.category}${e.collection_name ? ` · in ${e.collection_name}` : ''} · was ${e.src}`;
      if ((e.why || '').trim()) {
        const w = document.createElement('small');
        w.className = 'why';
        w.textContent = e.why.trim();
        a.querySelector('span').append(w);
      }
      const u = document.createElement('button');
      u.type = 'button';
      u.className = 'mini';
      u.textContent = 'Undo';
      u.onclick = async () => {
        try { await qpost('/api/uploads/undo', { id: e.id }); toast('Moved back to the top folder.'); refreshUploads(); }
        catch (err) { toast(err.message, 4000); }
      };
      row.append(a, u);
      list.append(row);
    }
    det.append(list);
    frag.append(det);
  }
  return frag.childNodes.length ? frag : null;
}

// Hidden items (or items in a hidden folder) stay out of the Recently opened row, which lives in this browser.
const isHiddenPath = (p) => {
  const h = state.hiddenPaths;
  if (!h || !h.size) return false;
  const parts = p.split('/');
  return parts.some((_, i) => h.has(parts.slice(0, i + 1).join('/')));
};


function renderHomeRows(main, rootFiles = []) {
  const box = document.createElement('div');
  box.id = 'homeRows';
  main.append(box);
  const fill = () => {
    if (!box.isConnected) return;
    box.innerHTML = '';
    const top = $('homeTop');
    if (top) {
      top.innerHTML = '';
      const up = uploadRows('pending');
      if (up) top.append(up);
    }
    renderHomeQueue();

    if (state.recentFiles) {
      const week = Date.now() / 1000 - 7 * 86400;
      const fresh = state.recentFiles.filter((x) => x.t > week);
      const list = (fresh.length ? fresh : state.recentFiles).slice(0, 14);
      const rNew = hrow(
        fresh.length ? 'New this week' : 'Newest files',
        list.map((x) => fileCard(x.path, x.v, projName(x.path))),
        { count: fresh.length || list.length },
      );
      if (rNew) box.append(rNew);
    }

    const done = printedCards();
    if (done.length) {
      const totalDone = ((state.queueData && state.queueData.items) || []).filter((i) => i.status === 'printed').length;
      const rDone = hrow('Recently printed', done, { count: totalDone, linkLabel: 'View all →', linkHref: '#h' });
      if (rDone) box.append(rDone);
    }

    let rec = [];
    try { rec = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((p) => !isHiddenPath(p)).slice(0, 7); } catch { /* ignore */ }
    const rOpen = hrow('Recently opened', rec.map((p) => fileCard(p, '', projName(p))));
    if (rOpen) box.append(rOpen);

    const foot = document.createElement('div');
    foot.className = 'home-foot';
    const filed = uploadRows('filed');
    if (filed) foot.append(filed);
    const rf = rootFilesBox(rootFiles);
    if (rf) foot.append(rf);
    if (foot.childNodes.length) box.append(foot);

    applyBadges(box);
  };
  homeFillFn = fill;
  fill();
  fetch('/api/uploads').then((r) => r.json()).then((d) => { state.uploadsData = d; if (box.isConnected) fill(); }).catch(() => {});
  if (!state.recentFiles) {
    fetch('/api/recent').then((r) => r.json()).then((d) => { state.recentFiles = d.items || []; if (box.isConnected) fill(); }).catch(() => {});
  }
}

export function refreshUploads() {
  state.recentFiles = null;
  loadQueue();
  loadColl();
  if (state.current === '' && !state.searchMode && $('viewer').hidden) {
    const y = window.scrollY;
    showDir('').then(() => window.scrollTo(0, y));
  }
}

// ------------------------------------------------------------------ The library toolbar and its paged listing
// Folder and search views carry the toolbar (Home does not). With the toolbar at its plain settings they show what
// they always did; a filter, another sort or flat view switches them to /api/library/grid, a page at a time.

function libToolbar(main, search) {
  const t = toolbar({
    search,
    sources,
    onChange: () => {
      if (state.searchMode) { runSearch(); return; }
      const d = state.current || '';
      state.scrollPos.delete(d);
      state.current = null;
      showDir(d);
    },
    onSearch: () => $('searchBtn').click(),
    // Save as smart collection: the filters in use (in a search also its words, tags and folder).
    rule: () => ({
      tags: search ? [...state.tagSel] : [],
      formats: [...tb.formats],
      path: search ? '' : state.current || '',
      source: search ? tb.source : '',
      printed: tb.printed,
      q: search ? $('q').value.trim() : '',
    }),
    onSaveSmart: saveSmart,
  });
  main.append(t.bar);
  return t;
}

let libCount = null;          // the whole library's numbers, drawn at once while they are fetched again
const folderSum = (d, k) => (d.folders || []).reduce((s, f) => s + (f[k] || 0), 0);
function fillCount(el, url, narrowed, folder) {
  if (!narrowed && !folder && libCount) counterText(el, libCount.models, libCount.bytes, false);
  fetch(url).then((r) => (r.ok ? r.json() : Promise.reject())).then((d) => {
    libCount = d.library;
    if (el.isConnected) {
      const m = folder ? d.total + folderSum(d, 'models') : narrowed ? d.total : d.library.models;
      const b = folder ? d.bytes + folderSum(d, 'bytes') : narrowed ? d.bytes : d.library.bytes;
      counterText(el, m, b, narrowed, folder);
    }
  }).catch(() => { if (el.isConnected && !libCount) el.textContent = ''; });
}

// The search's Folder filter: the library's top folders and its read-only libraries, loaded once.
let sources = [];
let sourcesP = null;
function loadSources() {
  if (!sourcesP) {
    sourcesP = fetch('/api/library/grid?limit=1').then((r) => r.json()).then((d) => {
      libCount = d.library;
      const top = (d.folders || []).filter((f) => f.name !== 'Archive').map((f) => [f.path, f.name]);
      const libs = (cfg.protected || []).filter((l) => !top.some(([p]) => p === l.path)).map((l) => [l.path, l.label]);
      sources = [...top, ...libs];
    }).catch(() => { sourcesP = null; });
  }
  return sourcesP;
}

function gridCard(m) {
  const sub = `${m.format.toUpperCase()} · ${fmtSize(m.size)}`;
  const c = m.format === 'gcode'
    ? card({ thumb: m.thumb, name: m.name, sub, badge: 'GCODE', icon: 'model', gcode: m.path, onclick: () => openGcode({ path: m.path, name: baseName(m.path), size: m.size }), tagged: m.tags, hidden: m.hidden })
    : card({ href: viewHash(m.path), thumb: m.thumb, name: m.name, sub, icon: 'model', path: m.path, kind: 'model', tagged: m.tags, hidden: m.hidden });
  c.title = m.path;
  if (m.printed === 'failed') c.classList.add('pfail');
  if (m.can) c.append(canLine(m.can, true));
  return c;
}

// A grid of the first page, and the next page fetched as the end comes near (never all at once).
function pagedModels(main, data, urlAt, title, listPath) {
  const models = data.items.filter((m) => m.format !== 'gcode');
  state.lastList = { path: listPath, models };
  if (!data.items.length) return;
  const h = document.createElement('h2');
  h.textContent = `${title} · ${listPath === null ? matchCounts(data.total) : data.total.toLocaleString('en-US')}`;
  const g = document.createElement('div');
  g.className = 'grid paged';
  g.append(...data.items.map(gridCard));
  main.append(h, g);
  let next = data.next;
  if (next == null) return;
  const sen = document.createElement('div');
  sen.className = 'lt-next';
  sen.textContent = 'Loading more…';
  main.append(sen);
  let busy = false;
  const io = new IntersectionObserver(async (ents) => {
    if (!sen.isConnected) { io.disconnect(); return; }
    if (busy || next == null || !ents.some((e) => e.isIntersecting)) return;
    busy = true;
    try {
      const r = await fetch(urlAt(next));
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (!sen.isConnected) return;
      const frag = document.createDocumentFragment();
      frag.append(...d.items.map(gridCard));
      applyBadges(frag);
      g.append(frag);
      models.push(...d.items.filter((m) => m.format !== 'gcode'));
      next = d.next;
      sen.textContent = 'Loading more…';
      if (next == null) { io.disconnect(); sen.remove(); return; }
      io.unobserve(sen);          // observing again checks at once whether the end is still near
      io.observe(sen);
    } catch {
      sen.textContent = 'Could not load more. Scroll up and down to try again.';
    } finally {
      busy = false;
    }
  }, { rootMargin: '1500px 0px' });
  io.observe(sen);
}

function clearFilters() {
  tb.printed = 'any';
  tb.can = 'any';
  tb.formats = [];
  tb.source = '';
}

function noMatch(main, redo) {
  main.append(emptyState({
    icon: 'search',
    title: 'Nothing matches these filters',
    text: 'Take a filter off to see more.',
    actionLabel: 'Clear filters',
    onAction: () => { clearFilters(); redo(); },
  }));
}

async function showGrid(path, opts = {}) {
  if (state.current !== null) state.scrollPos.set(state.current, window.scrollY);
  const main = $('list');
  const t = ++listToken;
  const skelT = opts.silent === true ? 0 : setTimeout(() => {
    if (t === listToken) { main.innerHTML = ''; main.append(skeletonGrid(8)); }
  }, 120);
  const urlAt = (offset) => tbQuery({ path, offset });
  let data;
  let up;
  const listing = () => fetch('/api/list?path=' + enc(path) + hidQ()).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  try {
    const get = async () => {
      const r = await fetch(urlAt(0));
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        const er = new Error(j.error || r.status);
        er.notFound = r.status === 404;
        er.gone = j.code === 'source_gone';
        throw er;
      }
      return r.json();
    };
    data = await get();
    // A project opens on its source folder, as the plain folder view does; back then goes to the category.
    const f0 = data.folders[0];
    if (!tb.flat && !data.items.length && data.folders.length === 1 && /^source$/i.test(f0.name)
        && (await listing())?.path === f0.path) {
      up = parentOf(path);
      path = f0.path;
      data = await get();
      if (t === listToken) history.replaceState(null, '', dirHash(path));
    } else if (!tb.flat && /^[^/]+\/[^/]+\/source$/i.test(path)) {
      // Reached by its own address (reload, refresh): still the project's page if `source` is all the project holds.
      const r = await fetch(tbQuery({ path: parentOf(path), offset: 0 }));
      const d = r.ok ? await r.json() : null;
      if (d && !d.items.length && d.folders.length === 1) up = parentOf(parentOf(path));
    }
  } catch (e) {
    clearTimeout(skelT);
    if (t !== listToken) return;
    main.innerHTML = '';
    if (e.notFound) {
      main.append(notHere(e));
    } else {
      main.append(errorState(`Could not open this: ${e.message}`, () => showDir(path)));
    }
    state.current = path;
    crumbs(path, e.notFound);
    return;
  }
  // Sorting and flat view list models only: what else the folder holds stays with them.
  const plain = !tbNarrowed(false) && (!tb.flat || !data.total) ? await listing() : null;
  clearTimeout(skelT);
  if (t !== listToken) return;
  state.current = path;
  crumbs(path);
  main.innerHTML = '';
  const { count } = libToolbar(main, false);
  const narrowed = tbNarrowed(false) || tb.flat;
  counterText(count, data.total + folderSum(data, 'models'), data.bytes + folderSum(data, 'bytes'), narrowed, !narrowed);
  libCount = data.library;
  const rest = gridRest(path, plain, data, tb.flat);
  const fs = section('Folders', folderRows(data.folders, rest.folders).map((f) => card({
    href: dirHash(f.path),
    thumb: thumbUrl(f.path, f.v || ''),
    name: f.name,
    sub: f.models === undefined ? '' : `${f.models.toLocaleString('en-US')} model${f.models === 1 ? '' : 's'}`,
    icon: 'folder',
    path: f.path,
    kind: 'dir',
    tagged: f.tagged,
    hidden: f.hidden,
  })));
  if (fs) main.append(fs);
  canNote(main, data, () => showDir(path, { silent: true }));
  pagedModels(main, data, urlAt, tb.flat ? 'Every model in this folder' : 'Models', path);
  const others = [
    packSection(rest.archives),
    pictureSection(rest.pictures),
    rest.files.length ? section('Other files', fileRows(rest.files), 'files') : null,
  ].filter(Boolean);
  main.append(...others);
  if (up !== undefined) {
    state.lastList.up = up;
    crumbs(path);      // the header's rename and delete act on the project, not on `source`
  }
  if (!data.total && !fs && !others.length) {
    if (tbNarrowed(false)) { if (!data.checking) noMatch(main, () => showDir(path)); }
    else main.append(emptyState({ icon: 'folder', title: 'No models here', text: 'There are no model files under this folder.' }));
  }
  applyBadges(main);
  window.scrollTo(0, state.scrollPos.get(path) || 0);
  saveSpot();
}

// Search through the listing: the words and tags, with the toolbar's filters and sort.
async function searchGrid(q, sel, t, back) {
  const main = $('list');
  const skelT = setTimeout(() => {
    if (t === listToken && state.searchMode) { main.innerHTML = ''; main.append(skeletonGrid(8)); }
  }, 150);
  const qq = [q, ...creditQuery()].filter(Boolean).join(' ');
  const urlAt = (offset) => tbQuery({ flat: true, q: qq, tags: sel, search: true, offset });
  let data;
  try {
    const r = await fetch(urlAt(0));
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
  } catch (e) {
    clearTimeout(skelT);
    if (t !== listToken || !state.searchMode) return;
    main.innerHTML = '';
    main.append(errorState(`Search failed (${e.message}).`, () => runSearch()));
    return;
  }
  const first = data.items.slice();
  // coming back: fetch as far as the list had got, so the old place exists again
  while (back && data.next != null && data.items.length < back.n) {
    const d = await fetch(urlAt(data.next)).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (!d) break;
    data.items.push(...d.items);
    data.next = d.next;
  }
  clearTimeout(skelT);
  if (t !== listToken || !state.searchMode) return;
  const redo = () => runSearch();
  main.innerHTML = '';
  libToolbar(main, true);
  const row = chipRow(tally(first.map((x) => ({ tagged: x.tags }))), (tg) => { toggleTag(tg); redo(); }, () => { state.tagSel.length = 0; redo(); });
  if (row) main.append(row);
  canNote(main, data, redo);
  pagedModels(main, data, urlAt, !q && sel.length ? TEXT.tagMatches(sel) : !q && creditActive() ? creditTitle() : 'Matches', null);
  if (!data.total && !data.checking) noMatch(main, redo);
  applyBadges(main);
  window.scrollTo(0, back?.y || 0);
}

// ------------------------------------------------------------------ Search
export async function runSearch(back) {
  const q = $('q').value.trim();
  const sel = state.tagSel;
  $('qClear').hidden = !q;
  if (!q && !sel.length && !creditActive()) {
    if (state.searchMode) {
      state.searchMode = false;
      const d = state.current;
      state.current = null;
      showDir(d);
    }
    return;
  }
  state.searchMode = true;
  // they act on the folder behind the results; leaving the search lists it again, which brings them back
  for (const id of ['renBtn', 'moveBtn', 'delBtn']) $(id).hidden = true;
  const t = ++listToken;
  const main = $('list');
  await loadSources();
  if (t !== listToken) return;
  if (tbGridOn(true)) { await searchGrid(q, sel, t, back); return; }
  const skelT = setTimeout(() => {
    if (t === listToken && state.searchMode) {
      main.innerHTML = '';
      main.append(skeletonGrid(8));
    }
  }, 150);

  let data;
  try {
    const r = await fetch('/api/search?q=' + enc([q, ...tagQuery(sel), ...creditQuery()].filter(Boolean).join(' ')) + hidQ() + scopeQ());
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
  } catch (e) {
    clearTimeout(skelT);
    if (t !== listToken || !state.searchMode) return;
    main.innerHTML = '';
    main.append(errorState(`Search failed (${e.message}).`, () => runSearch()));
    return;
  }
  clearTimeout(skelT);
  if (t !== listToken || !state.searchMode) return;

  const res = (data.results || []).filter((x) => hasAllTags(x.tagged, sel) && creditMatch(x));
  main.innerHTML = '';
  const redo = () => runSearch();
  if (data.indexed) libToolbar(main, true);
  const row = data.indexed ? chipRow(tally(res), (t) => { toggleTag(t); redo(); }, () => { state.tagSel.length = 0; redo(); }) : null;
  if (data.indexed) main.append(scopeChip(redo));
  if (row) main.append(row);
  const crow = data.indexed ? creditChipsFor(res, redo) : null;
  if (crow) main.append(crow);
  if (!data.indexed && rootEmpty) {
    main.append(emptyState({
      icon: 'search',
      title: 'Nothing to search yet',
      text: 'Add some models and they will show up here.',
      actionLabel: state.write === 'readonly' ? '' : 'Add models',
      onAction: () => $('addBtn').click(),
    }));
    return;
  }
  if (!data.indexed) {
    main.append(emptyState({
      icon: 'search',
      title: 'Still indexing the library',
      text: 'First start takes about a minute. Try searching again shortly.',
      actionLabel: 'Try again',
      onAction: () => runSearch(),
    }));
    return;
  }
  state.lastList = { path: null, models: res.filter((x) => x.kind === 'model') };
  const title = !q && sel.length ? TEXT.tagMatches(sel) : !q && creditActive() ? creditTitle() : 'Matches';
  const s = section((data.results || []).length >= 200 ? 'First 200 matches' : title, res.map((x) => catalogResult(x) || resultCard(x)));
  if (s) {
    const of = (...kinds) => res.filter((x) => kinds.includes(x.kind)).length;
    const h = s.querySelector('h2');
    h.textContent = h.textContent.replace(/[\d,]+$/, matchCounts(of('model'), of('gcode'), of('folder'), of('archive', 'catalog')));
    main.append(s);
    creditCards(main, res);
  } else if (creditActive()) {
    main.append(emptyState({
      icon: 'search',
      title: CTEXT.none,
      text: CTEXT.noneText,
      actionLabel: CTEXT.clear,
      onAction: () => { clearCredit(); redo(); },
    }));
  } else if (sel.length && !q) {
    main.append(emptyState({
      icon: 'tag',
      title: TEXT.noTagMatch,
      text: TEXT.noTagMatchText,
      actionLabel: TEXT.clearTags,
      onAction: () => { state.tagSel.length = 0; redo(); },
    }));
  } else {
    main.append(emptyState({
      icon: 'search',
      title: catScope() ? 'No matching catalogs' : 'No matching prints',
      text: catScope() ? `No catalog${sel.length ? ' with these tags' : ''} matched “${q}”. Turn off Catalogs only to search single files too.`
        : `Nothing${sel.length ? ' with these tags' : ''} matched “${q}”. Try shorter words${cfg.catalog ? ` or check the ${cfg.catalog.label} catalogs` : ''}.`,
      actionLabel: 'Clear search',
      onAction: () => { $('q').value = ''; $('qClear').hidden = true; runSearch(); $('q').focus(); },
    }));
  }
  applyBadges(main);
  window.scrollTo(0, back?.y || 0);
}

// ------------------------------------------------------------------ File uploads & drag-and-drop
export function hereProject() {
  if (!$('viewer').hidden || sheetOpen() || state.searchMode || !state.current) return '';
  const parts = state.current.split('/');
  if (parts.length < 2 || inSource(state.current) || inLib(state.current) || /\.(zip|7z|rar|tar|tgz|tar\.gz)(\/|$)/i.test(state.current)) return '';
  return state.current;
}

async function addRefsHere(pics, dir) {
  let done = 0;
  const failed = [];
  for (const f of pics) {
    try {
      const r = await fetch('/api/refs?path=' + enc(dir) + '&name=' + enc(f.name || 'picture'), { method: 'POST', body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || 'not saved');
      done++;
    } catch (e) { failed.push(`${f.name}: ${e.message}`); }
  }
  toast(
    failed.length ? 'Not added: ' + failed.join('; ') : `Added ${done} reference photo${done === 1 ? '' : 's'} to this project.`,
    failed.length ? 8000 : 3500,
  );
  state.refsCache.clear();
  if (state.current === dir) showDir(dir);
}

export async function uploadFiles(files) {
  const here = hereProject();
  const pics = here ? [...files].filter((f) => /^image\//.test(f.type)) : [];
  if (pics.length) await addRefsHere(pics, here);
  const good = [...files].filter((f) => UP_RE.test(f.name) && !pics.includes(f));
  const skipped = files.length - good.length - pics.length;
  if (!good.length) {
    if (!pics.length) toast('Only STL, 3MF, OBJ, AMF, ZIP, 7Z, RAR and TAR files can be added.', 4000);
    return;
  }
  let done = 0;
  const failed = [];
  const saved = [];     // the server renames a second file of the same name
  for (const f of good) {
    const label = good.length > 1 ? `${done + 1}/${good.length} ` : '';
    try {
      const r = await uploadOne(f, (p) => toast(`Adding ${label}${f.name}… ${Math.round(p * 100)} %`, 60000), '', here);
      saved.push(r.name || f.name);
      done++;
    } catch (e) { failed.push(`${f.name}: ${e.message}`); }
  }
  if (here) {
    toast(
      failed.length ? 'Not added: ' + failed.join('; ') : `Added ${done === 1 ? saved[0] : done + ' files'} to this folder (${baseName(here)}).`,
      failed.length ? 8000 : 5000,
    );
    if (done && state.current === here) showDir(here);
    return;
  }
  if (failed.length) toast('Not added: ' + failed.join('; '), 8000);
  else toast(uploadedMessage({
    count: done, name: saved[0], skipped, filer: cfg.filer && cfg.filing_mode !== 'ask',
    categories: cfg.categories.length || (state.uploadsData?.categories?.length ?? 0),
  }), 6000);
  if (done) {
    if ($('viewer').hidden && !sheetOpen() && state.current !== '') go('#/');
    else refreshUploads();
  }
}

export function initBrowse({ onViewerDropRefs, onViewerAddVersion, getActiveViewerModel }) {
  new ResizeObserver(showLastCrumb).observe($('crumbs'));     // the Demo and Only read tags narrow it later
  $('renBtn').onclick = async () => {
    const path = currentFolderTarget();
    if (!path) return;
    const old = baseName(path);
    const name = await ask({
      title: 'Rename project',
      text: 'Everything in the folder stays together. Queue items, collections and reference photos follow.',
      value: old,
      ok: 'Rename',
      mustChange: true,
    });
    if (name === null || !name.trim() || name.trim() === old) return;
    try {
      const r = await qpost('/api/rename-project', { path, name: name.trim() });
      state.refsCache.clear();
      forget(path, r.path);
      toast('Renamed to ' + baseName(r.path));
      history.replaceState(null, '', dirHash(r.path));
      state.current = null;
      hooks.route();
      loadQueue();
    } catch (e) { toast(e.message, 7000); }
  };

  $('moveBtn').onclick = () => {
    const path = currentFolderTarget();
    if (path) openMove([path], { folders: 1 });
  };

  $('delBtn').onclick = () => {
    const path = currentFolderTarget();
    if (path) deleteFolder(path);
  };

  $('q').addEventListener('input', () => {
    $('qClear').hidden = !$('q').value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runSearch, 250);
  });
  $('qClear').onclick = () => {
    $('q').value = '';
    $('qClear').hidden = true;
    runSearch();
    $('q').focus();
  };

  $('back').onclick = () => {
    if (state.searchMode) { $('searchBtn').click(); return; }
    const up = state.lastList && state.lastList.path === state.current && typeof state.lastList.up === 'string'
      ? state.lastList.up
      : parentOf(state.current || '');
    go(dirHash(up));
  };

  $('addBtn').onclick = () => { $('fileIn').value = ''; $('fileIn').click(); };
  $('fileIn').onchange = () => { if ($('fileIn').files.length) uploadFiles($('fileIn').files); };

  let dragDepth = 0;
  const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  const dropBlocked = () => {
    if (!$('viewer').hidden) {
      const md = getActiveViewerModel();
      return !!(md && inSource(md.path));
    }
    return !sheetOpen() && !state.searchMode && inSource(state.current);
  };
  window.addEventListener('dragenter', (e) => {
    if (!hasFiles(e) || dropBlocked()) return;
    e.preventDefault();
    dragDepth++;
    const proj = hereProject();
    $('dropMsg').textContent = proj
      ? `Drop files to add them to this folder (${baseName(proj)}). Pictures become its reference photos.`
      : localShown()
        ? 'Drop one model to look at it instead, or several files or a zip to add them.'
        : $('viewer').hidden
        ? 'Drop one model to look at it, or several files or a zip to add them.'
        : 'Drop pictures to add them as reference photos, or a model file to add a new version of this project.';
    $('drop').hidden = false;
  });
  window.addEventListener('dragover', (e) => {
    if (!hasFiles(e)) return;
    const card = cardForDrop(e);      // one picture over a card sets that card's picture
    lightCard(card);
    $('drop').hidden = !!card || dropBlocked();
    if (card || !dropBlocked()) e.preventDefault();
  });
  window.addEventListener('dragleave', (e) => {
    if (!hasFiles(e)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) $('drop').hidden = true;
    if (!e.relatedTarget) lightCard(null);
  });
  window.addEventListener('drop', async (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    $('drop').hidden = true;
    const card = cardForDrop(e);
    if (card) { dropOnCard(card, e.dataTransfer.files[0]); return; }
    lightCard(null);
    if (dropBlocked()) return;
    const fs = [...e.dataTransfer.files];
    const pics = fs.filter((f) => /^image\//.test(f.type));
    const local = localShown();      // an opened file is not a project
    if (pics.length && local) {
      toast('Add the model to your library first, then add pictures to it.', 5000);
      if (pics.length === fs.length) return;
    } else if (pics.length && !$('viewer').hidden) {
      onViewerDropRefs(pics);
      if (pics.length === fs.length) return;
    }
    const rest = fs.filter((f) => !pics.includes(f) || $('viewer').hidden);
    const md = getActiveViewerModel();
    const rr = md && state.refsCache.get(md.path);
    if (!$('viewer').hidden && !local && rr && rr.can_add && rest.length === 1 && /\.(stl|3mf|obj|amf)$/i.test(rest[0].name)) {
      const v = await sure({
        title: 'Add as a new version?',
        text: `“${rest[0].name}” can join this project (${baseName(rr.dir.replace(/\/references$/, ''))}) and share its reference photos, or be added as a separate upload.`,
        ok: 'New version',
        cancel: 'Separate upload',
      });
      if (v === null) return;
      if (v) { onViewerAddVersion(rest[0]); return; }
    }
    // One model or G-code file dropped on the library is looked at first; "Add to library" is in the viewer.
    if (rest.length === 1 && (local || fs.length === 1) && OPENS.test(rest[0].name) && !hereProject() && ($('viewer').hidden || local)) {
      openLocal(rest);
      return;
    }
    uploadFiles(rest);
  });

  let spotTimer = 0;
  window.addEventListener('scroll', () => {
    clearTimeout(spotTimer);
    spotTimer = setTimeout(saveSpot, 400);
  }, { passive: true });
}
