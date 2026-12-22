// Shared application state, API requests, and persistence helpers.

import { $, enc, dirHash, usable } from './utils.js';

export const SPOT_KEY = 'prints.spot';
export const RECENT_KEY = 'prints.recent';

export const state = {
  // Navigation
  current: null,
  lastList: null,
  searchMode: false,
  openedInApp: false,
  scrollPos: new Map(),

  // Server data caches
  queueData: null,
  filaments: null,
  collData: null,
  printerData: null,
  printerHist: null,
  uploadsData: null,
  recentFiles: null,
  catRows: null,
  catByPath: new Map(),
  catLoading: null,
  refsCache: new Map(),
  write: 'ok',

  // Viewer preferences
  figureGrey: { colour: 'Grey', hex: '#8E9093', finish: 'plain', material: 'PLA', brand: 'Creality PLA' },
};

// Callbacks wired by app.js to avoid circular imports
export const hooks = {
  onQueueLoaded: () => {},
  route: () => {},
  showDir: async () => {},
  openViewer: async () => {},
  closeViewer: () => {},
  openQueue: async () => {},
  openHistory: async () => {},
  openFilaments: async () => {},
  openCollections: async () => {},
  openCatalog: async () => {},
  openPrinter: () => {},
  renderPrinter: () => {},
  renderStrip: () => {},
  nowTick: () => {},
  updateStar: async () => {},
  toast: () => {},
  showSearch: () => {},
  catalogRows: (d) => (Array.isArray(d.rows) ? d.rows : null),     // catalogs.js lays what changed over the rows
};

export function sheetOpen() {
  return ['fil', 'queue', 'coll', 'saveTo', 'printer', 'kcat', 'catp', 'more', 'hist', 'setup', 'np', 'dupes'].some((id) => !$(id).hidden);
}

export function go(hash) {
  state.openedInApp = true;
  location.hash = hash;
}

export function back(fallback) {
  if (state.openedInApp && history.length > 1) history.back();
  else location.hash = fallback;
}

export function nowPrintingId() {
  const d = state.printerData;
  return d && (d.state === 'printing' || d.state === 'paused') && d.queue_id ? d.queue_id : '';
}

export async function qpost(url, body, method = 'POST') {
  const r = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON error */ }
  if (!r.ok) throw new Error(j.message || j.error || `Request failed (${r.status})`);
  return j;
}

export function uploadOne(file, onprog, versionOf, into) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open(
      'POST',
      '/api/upload?name=' + enc(file.name)
        + (versionOf ? '&version_of=' + enc(versionOf) : '')
        + (into ? '&into=' + enc(into) : ''),
    );
    x.upload.onprogress = (e) => { if (e.lengthComputable) onprog(e.loaded / e.total); };
    x.onload = () => {
      let j = {};
      try { j = JSON.parse(x.responseText); } catch { /* not JSON */ }
      if (x.status < 300) res(j);
      else rej(new Error(j.message || j.error || `Upload failed (${x.status})`));
    };
    x.onerror = () => rej(new Error('connection lost'));
    x.send(file);
  });
}

function pickFigureGrey(list) {
  const greys = list.filter((f) => /^gr[ae]y$/i.test(f.colour || '') && (f.material || '').toUpperCase() === 'PLA');
  const g = greys.find((f) => (f.finish || 'plain') === 'plain') || greys[0];
  if (g) state.figureGrey = g;
}

export async function loadFilaments(force) {
  if (state.filaments && !force) return state.filaments;
  try {
    const r = await fetch('/api/filaments');
    if (!r.ok) throw new Error(r.status);
    state.filaments = await r.json();
  } catch {
    return { filaments: [], printer: { error: 'offline' }, error: true };
  }
  pickFigureGrey((state.filaments.filaments || []).filter(usable));
  return state.filaments;
}

export async function loadQueue() {
  try {
    const r = await fetch('/api/queue');
    const j = await r.json();
    if (!r.ok || !Array.isArray(j.items)) throw new Error(j.error || r.status);
    state.queueData = j;
  } catch {
    if (!state.queueData) state.queueData = { items: [], error: true };
    else hooks.toast('Could not refresh the queue (showing the last saved list).');
  }
  hooks.onQueueLoaded();
  return state.queueData;
}

// Queue lists ({id, name, due, totals}); due is '' / 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM'
export const addList = (name, due = '') => qpost('/api/queue/lists', { name, due });
export const changeList = (id, fields) => qpost('/api/queue/lists/' + id, fields);     // name, due, move: up/down
export const deleteList = (id) => qpost('/api/queue/lists/' + id, null, 'DELETE');     // only an empty list
export const moveToList = (qid, list) => qpost('/api/queue/' + qid, { list });
export const copyDone = (qid, step = 1) => qpost('/api/queue/' + qid, { done: step });  // +1 / -1 copies printed
// One print's outcome by hand: 'printed' | 'failed' | 'cancelled'; relabel changes the last one instead of adding
export const setOutcome = (qid, outcome, relabel = false) =>
  qpost('/api/queue/' + qid, relabel ? { outcome, relabel: true } : { outcome }, 'PATCH');
// priority: 'urgent' | 'high' | 'normal' | 'low' (names in queueData.priorities); wontPrint parks an item
export const setPriority = (qid, priority) => qpost('/api/queue/' + qid, { priority });
export const setWontPrint = (qid, on) => qpost('/api/queue/' + qid, { wont_print: !!on });
// History: {days: [{date, rows: [{time, title, outcome, copies, minutes, grams, photo}], printed, failed, cancelled, minutes, grams}]}
const span = (from, to) => '?from=' + encodeURIComponent(from || '') + '&to=' + encodeURIComponent(to || '');
export const loadHistory = (from = '', to = '') => qget('/api/queue/history' + span(from, to));
// Download links (CSV files)
export const historyCsvUrl = (from = '', to = '') => '/api/queue/history.csv' + span(from, to);
export const listCsvUrl = (id) => '/api/queue/lists/' + id + '.csv';

export async function loadColl() {
  try {
    const r = await fetch('/api/collections' + (state.showHidden ? '?hidden=1' : ''));
    if (!r.ok) throw new Error(r.status);
    state.collData = await r.json();
  } catch {
    if (!state.collData) state.collData = { collections: [], error: true };
  }
  return state.collData;
}

export function loadCatalog(fresh) {
  if (state.catRows && !fresh) return Promise.resolve(state.catRows);
  if (!state.catLoading) {
    state.catLoading = fetch('/api/catalogs' + (state.showHidden ? '?hidden=1' : ''))
      .then((r) => r.json())
      .then((d) => {
        state.catLoading = null;
        const rows = hooks.catalogRows(d);
        if (!rows) return null;
        state.catRows = rows;
        state.catByPath = new Map(state.catRows.map((r) => [r[0], r]));
        return state.catRows;
      })
      .catch(() => {
        state.catLoading = null;
        return null;
      });
  }
  return state.catLoading;
}

// Tags and the hidden list (kept on the server, also for read-only libraries).
// A path is a library path: file, folder, pack, or a file inside a pack.
async function qget(url) {
  const r = await fetch(url);
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON error */ }
  if (!r.ok) throw new Error(j.message || j.error || `Request failed (${r.status})`);
  return j;
}

// -> {path, own: [tag], inherited: [{tag, from}], rule: [tag], hidden, hiddenBy?}
export const tagsOf = (path) => qget('/api/tags?path=' + enc(path));
// -> {tags: [{tag, count}], orphaned: [{path, tags, since}]}  (counts leave hidden items out)
export const allTags = () => qget('/api/tags');
// add/remove on many paths at once -> {items: [{path, own}]}
export const changeTags = (paths, add = [], remove = []) => qpost('/api/tags', { paths, add, remove });
// -> {paths, collections, orphaned}
export const hiddenList = () => qget('/api/hidden');
export const setHidden = (hide, paths = [], collections = []) => qpost('/api/hidden', { paths, collections, hide });

// 3MF project converter: inspect a saved project and write a converted copy for a target printer.
async function convertPost(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON error */ }
  if (!r.ok) {
    const err = new Error(j.message || j.error || `Request failed (${r.status})`);
    err.status = r.status;
    err.code = j.error || '';
    throw err;
  }
  return j;
}
export const convertInspect = (path, target) =>
  convertPost('/api/convert/inspect', target ? { path, target } : { path });
export const convertProject = (path, target, mapping) =>
  convertPost('/api/convert', { path, target, mapping });

export function remember(path) {
  try {
    const r = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((p) => p !== path);
    r.unshift(path);
    localStorage.setItem(RECENT_KEY, JSON.stringify(r.slice(0, 20)));
  } catch { /* private mode */ }
}

export function forget(path, to) {
  try {
    const r = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    const out = to === undefined
      ? r.filter((p) => p !== path && !p.startsWith(path + '/'))
      : r.map((p) => (p === path || p.startsWith(path + '/') ? to + p.slice(path.length) : p));
    localStorage.setItem(RECENT_KEY, JSON.stringify(out));
  } catch { /* private mode */ }
}

export function saveSpot() {
  if (state.searchMode || state.current === null || !$('viewer').hidden || sheetOpen()) return;
  try {
    localStorage.setItem(SPOT_KEY, JSON.stringify({ path: state.current, y: Math.round(window.scrollY), t: Date.now() }));
  } catch { /* private mode */ }
}

export function restoreSpot() {
  if (location.hash && location.hash !== '#' && location.hash !== '#/') return;
  try {
    const s = JSON.parse(localStorage.getItem(SPOT_KEY) || 'null');
    if (!s || !s.path || Date.now() - s.t > 3 * 86400e3) return;
    state.scrollPos.set(s.path, s.y || 0);
    history.replaceState(null, '', dirHash(s.path));
  } catch { /* ignore */ }
}
