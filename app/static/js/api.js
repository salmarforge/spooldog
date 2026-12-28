// Shared application state, API requests, and persistence helpers.

import { $, cfg, enc, dirHash, usable } from './utils.js';
import { whenText } from './when.js';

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

// A read that hears nothing for this long is dropped and tried once more. A write is sent once only.
const READ_MS = 15000;
const WRITE_MS = 60000;
const LONG_WRITE_MS = 600000;      // a backup, a restore or a model test answers only when it is done
export const NO_ANSWER = 'No answer. Check before you try again';

// fetch that always ends. The time limit is on silence, so a big list still arrives on a slow line.
export async function request(url, opts = {}, writeMs = WRITE_MS) {
  const read = !opts.method || opts.method === 'GET';
  for (let tries = read ? 2 : 1; ; tries--) {
    const stop = new AbortController();
    let timer = 0;
    const wait = () => { clearTimeout(timer); timer = setTimeout(() => stop.abort(), read ? READ_MS : writeMs); };
    try {
      wait();
      const r = await fetch(url, { ...opts, signal: stop.signal });
      const parts = [];
      const from = r.body && r.body.getReader();
      for (let c; from && !(c = await from.read()).done;) { parts.push(c.value); wait(); }
      const empty = [204, 205, 304].includes(r.status);
      return new Response(empty ? null : new Blob(parts), { status: r.status, headers: r.headers });
    } catch {
      if (tries > 1) continue;
      const err = new Error(read ? 'No connection' : NO_ANSWER);
      err.unknown = !read;
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }
}

// What to say when a write failed: "Not saved" only when the server said so.
export const notSaved = (e) => (e.demo || e.unknown ? e.message : 'Not saved: ' + e.message);

// The look-only demo (SPOOLDOG_DEMO_READONLY) answers every change with one plain sentence. It is said as a
// notice, whatever part of the site asked for the change, and only once for the same attempt.
export const DEMO_MESSAGE = 'This is the public demo: nothing is saved here.';
const DEMO_CODE = 'demo_readonly';
let demoSaid = 0;

function demoRefused(j, status) {
  if (status !== 403 || !j || j.code !== DEMO_CODE) return false;
  const now = Date.now();
  if (now - demoSaid > 2000) {
    demoSaid = now;
    hooks.toast(j.error || DEMO_MESSAGE);
  }
  return true;
}

function demoError(j) {
  const e = new Error(j.error || DEMO_MESSAGE);
  e.demo = true;
  e.code = DEMO_CODE;
  return e;
}

export function watchDemoChanges() {
  const real = window.fetch.bind(window);
  window.fetch = async (url, opts) => {
    const method = (((opts && opts.method) || (url && url.method)) || 'GET').toUpperCase();
    const write = method !== 'GET' && method !== 'HEAD';
    const refused = (j) => new Response(JSON.stringify(j), { status: 403, headers: { 'Content-Type': 'application/json' } });
    if (!write) return real(url, opts);
    if (cfg.demoReadOnly) {                       // this copy saves nothing: nothing is sent at all
      const j = { error: DEMO_MESSAGE, code: DEMO_CODE };
      demoRefused(j, 403);
      return refused(j);
    }
    const r = await real(url, opts);
    if (r.status !== 403) return r;
    const j = await r.clone().json().catch(() => ({}));
    return demoRefused(j, r.status) ? refused(j) : r;
  };
}

// Queue, Printer and Filaments keep what was last read; each says since when if reading fails.
export const seen = {
  queue: { at: 0, lost: false, body: 'queueBody' },
  printer: { at: 0, lost: false, body: 'printerBody' },
  filaments: { at: 0, lost: false, body: 'filBody' },
};

export function mark(key, ok) {
  const s = seen[key];
  s.lost = !ok;
  if (ok) s.at = Date.now();
  paintStale(key);
}

export function paintStale(key) {
  const s = seen[key];
  const body = $(s.body);
  let line = body.querySelector(':scope > .stale');
  if (!s.lost) { if (line) line.remove(); return; }
  const text = s.at
    ? `No connection, shown as of ${whenText(new Date(s.at))}`
    : 'No connection';
  if (!line) {
    line = document.createElement('p');
    line.className = 'stale';
    body.prepend(line);
  }
  line.textContent = text;
}

export async function qpost(url, body, method = 'POST') {
  const r = await request(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  }, url.startsWith('/api/queue') ? WRITE_MS : LONG_WRITE_MS);
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON error */ }
  if (!r.ok) throw demoRefused(j, r.status) ? demoError(j) : new Error(j.message || j.error || `Request failed (${r.status})`);
  return j;
}

export function uploadOne(file, onprog, versionOf, into) {
  return new Promise((res, rej) => {
    if (cfg.demoReadOnly) {             // nothing is sent, so nothing of the file leaves the browser
      const j = { error: DEMO_MESSAGE, code: DEMO_CODE };
      demoRefused(j, 403);
      rej(demoError(j));
      return;
    }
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
      else rej(demoRefused(j, x.status) ? demoError(j) : new Error(j.message || j.error || `Upload failed (${x.status})`));
    };
    x.onerror = () => rej(new Error(NO_ANSWER));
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
    const r = await request('/api/filaments');
    if (!r.ok) throw new Error(r.status);
    state.filaments = await r.json();
    mark('filaments', true);
  } catch {
    mark('filaments', false);
    return state.filaments || { filaments: [], printer: { error: 'offline' }, error: true };
  }
  pickFigureGrey((state.filaments.filaments || []).filter(usable));
  return state.filaments;
}

let asked = 0;
let answered = 0;       // on a slow line an older answer can arrive after a newer one

export async function loadQueue() {
  const n = ++asked;
  try {
    const r = await request('/api/queue');
    const j = await r.json();
    if (!r.ok || !Array.isArray(j.items)) throw new Error(j.error || r.status);
    if (n < answered) return state.queueData;
    answered = n;
    state.queueData = j;
    mark('queue', true);
  } catch {
    if (n < answered) return state.queueData;
    if (!state.queueData) state.queueData = { items: [], error: true };
    mark('queue', false);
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
// Download links (CSV files, and PDF sheets to print)
export const historyCsvUrl = (from = '', to = '') => '/api/queue/history.csv' + span(from, to);
export const listCsvUrl = (id) => '/api/queue/lists/' + id + '.csv';
export const historyPdfUrl = (from = '', to = '') => '/api/queue/history.pdf' + span(from, to);
export const listPdfUrl = (id) => '/api/queue/lists/' + id + '.pdf';

export async function loadColl() {
  try {
    const r = await request('/api/collections' + (state.showHidden ? '?hidden=1' : ''));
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
    state.catLoading = request('/api/catalogs' + (state.showHidden ? '?hidden=1' : ''))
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
        return false;      // no answer, unlike null: still being indexed
      });
  }
  return state.catLoading;
}

// Tags and the hidden list (kept on the server, also for read-only libraries).
// A path is a library path: file, folder, pack, or a file inside a pack.
async function qget(url) {
  const r = await request(url);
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
export const convertInspect = (path, target, plates) =>
  convertPost('/api/convert/inspect', { path, ...(target ? { target } : {}), ...(plates ? { plates } : {}) });
export const convertProject = (path, target, mapping, plates) =>
  convertPost('/api/convert', { path, target, mapping, ...(plates ? { plates } : {}) });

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
