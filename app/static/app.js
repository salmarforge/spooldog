// Entry point, hash router, global keyboard shortcuts, and bootstrap.

import { $, parentOf, dirHash, isTyping, cfg, loadSettings, loadExtraSources, hasPrinter } from './js/utils.js';
import { openSetup, initSetup } from './js/setup.js';
import { startScanWatch } from './js/scan.js';
import { openWhatsNew, initWhatsNew } from './js/whatsnew.js';
import { openApprovals, initApprovals, paintApprovalsCount } from './js/approvals.js';
import { openHelp, initHelp } from './js/help.js';           // Help: the guide and shortcuts
import { initLocal, openedFile, showLocal } from './js/viewer/local.js';  // files opened from the device
import { openNameplate, initNameplate } from './js/nameplate.js'; // the Nameplate sheet
import { openDuplicates, initDuplicates } from './js/dupes.js'; // the Duplicates sheet
import { initDetails } from './js/details.js';               // the details panel on wide screens
import {
  state, hooks, sheetOpen, go, back, loadQueue, loadFilaments, loadColl, restoreSpot, seen, watchDemoChanges, DEMO_MESSAGE,
} from './js/api.js';
import {
  toast, closePhoto, dismissPhoto, stepPhoto, initPhotoLightbox, initHeadMenu, applyBadges, qBadge,
  initKeyboard, escapeLayer,
} from './js/ui.js';
import { openQueue, nowTick } from './js/queue.js';
import { openCollections, initCollections } from './js/collections.js';
import { openHistory, initHistory } from './js/history.js';
import { openPrinter, renderPrinter, renderStrip, pollPrinter, initPrinter } from './js/printer.js';
import { openCatalog, saveCatalogScroll, initLibCatalog } from './js/libcatalog.js';
import { initCare } from './js/care.js';
import { openFilaments, refreshFilaments, initFilaments } from './js/filaments.js';
import { openSpoolPage } from './js/spoollabel.js';
import { crumbs, showDir, runSearch, bumpListToken, refreshHomeQueue, initBrowse } from './js/browse.js';
import { initTags, openQueueItem } from './js/tags.js';
import { initVersions } from './js/versions.js';
import { creditActive } from './js/credits.js';
import { initRelease } from './js/release.js';
import { openCatalogPage, initCatalogs } from './js/catalogs.js';
import { initOutcomeMenu } from './js/planner.js';
import {
  openViewer, closeViewer, openPanel, hasOpenPanel, stepModel,
  addRefs, addVersion, getActiveModel, handleViewerKey, handleViewerEscape, initViewer,
} from './js/viewer.js';

// Wire cross-module hooks
hooks.onQueueLoaded = () => { qBadge(); applyBadges($('list')); refreshHomeQueue(); };
hooks.route = route;
hooks.queueItem = openQueueItem;
hooks.showDir = showDir;
hooks.openViewer = openViewer;
hooks.closeViewer = closeViewer;
hooks.openQueue = openQueue;
hooks.openHistory = openHistory;
hooks.openFilaments = openFilaments;
hooks.openCollections = openCollections;
hooks.openCatalog = openCatalog;
hooks.openPrinter = openPrinter;
hooks.renderPrinter = renderPrinter;
hooks.renderStrip = renderStrip;
hooks.nowTick = nowTick;
hooks.toast = toast;
watchDemoChanges();                     // a change this copy cannot save is answered with the demo's own sentence
hooks.showSearch = () => { $('searchBar').hidden = false; state.searchMode = true; setTab('search'); };

// ------------------------------------------------------------------ Routing
function parseHash() {
  const raw = location.hash.slice(1);
  if (raw === 'k' || raw.startsWith('k?')) return { cat: new URLSearchParams(raw.slice(2)) };
  let h = raw;
  try { h = decodeURIComponent(raw); } catch { /* a bare % in a typed or cut-off address: read it as it stands */ }
  if (h.startsWith('m/')) {
    const plate = /\?plate=(\d+)$/.exec(raw);      // a "?" in a file's name is written %3F, so this is not part of it
    return plate ? { view: h.slice(2, -plate[0].length), plate: +plate[1] } : { view: h.slice(2) };
  }
  if (h.startsWith('q/')) return { qitem: h.slice(2) };
  if (h.startsWith('g/')) return { catp: h.slice(2) };
  if (h === 'f') return { fil: true };
  if (h.startsWith('l/')) return { spool: h.slice(2) };     // what a label's code opens
  if (h === 'queue') return { queue: true };
  if (h === 'c' || h.startsWith('c/')) return { coll: true };
  if (h === 'k' || h.startsWith('k?')) return { cat: new URLSearchParams(h.slice(2)) };
  if (h === 'p') return { printer: true };
  if (h === 'h') return { hist: true };
  if (h === 'more') return { more: true };
  if (h === 's') return { setup: true };
  if (h === 'new') return { news: true };
  if (h === 'help' || h.startsWith('help/')) return { help: h.slice(5) };     // Help
  if (h === 'a') return { approvals: true };
  if (h === 'np') return { np: true };
  if (h === 'open') return { local: true };
  if (h === 'dupes') return { dupes: true };
  return { dir: h.replace(/^\/+/, '').replace(/\/+$/, '') };
}

function setTab(t) {
  $('searchBtn').setAttribute('aria-expanded', String(!$('searchBar').hidden));
  if ((state.searchMode || !$('searchBar').hidden) && t === 'browse') t = 'search';
  const map = [
    ['browse', 'tabBrowse'],
    ['search', 'searchBtn'],
    ['queue', 'tabQueue'],
    ['hist', 'tabHist'],
    ['printer', 'tabPrinter'],
    ['fil', 'tabFil'],
    ['coll', 'tabColl'],
    ['cat', 'tabCat'],
    ['setup', 'tabSetup'],
    ['news', 'tabNew'],
    ['approvals', 'tabAp'],
    ['help', 'tabHelp'],
  ];
  for (const [k, id] of map) {
    const el = $(id);
    const active = k === t;
    el.classList.toggle('on', active);
    if (active) el.setAttribute('aria-current', 'page');
    else el.removeAttribute('aria-current');
  }
  const moreOn = ['more', 'printer', 'fil', 'coll', 'cat', 'setup', 'news', 'approvals', 'help'].includes(t);
  $('tabMore').classList.toggle('on', moreOn);
  if (moreOn) $('tabMore').setAttribute('aria-current', 'page');
  else $('tabMore').removeAttribute('aria-current');
}

let routed = false;
let keepSearch = false;
let searchStash = null;
let lastDir = '';

async function route() {
  if (routed) state.openedInApp = true;
  routed = true;
  closePhoto();
  const r = parseHash();
  saveCatalogScroll();
  for (const id of ['fil', 'queue', 'picker', 'coll', 'saveTo', 'printer', 'kcat', 'catp', 'more', 'hist', 'setup', 'whatsnew', 'approvals', 'help', 'np', 'dupes']) $(id).hidden = true;
  setTab(r.queue ? 'queue' : r.hist ? 'hist' : r.printer ? 'printer' : r.fil || r.spool !== undefined ? 'fil' : r.coll ? 'coll' : r.cat || r.catp !== undefined ? 'cat' : r.setup || r.dupes ? 'setup' : r.news ? 'news' : r.approvals ? 'approvals' : r.help !== undefined ? 'help' : r.more ? 'more' : 'browse');

  if (r.more) {
    closeViewer();
    if (matchMedia('(min-width: 900px)').matches) { location.replace('#/'); return; }     // the rail shows it all there
    $('more').hidden = false;
    return;
  }
  if (r.local) {
    if (!openedFile()) { location.replace('#/'); return; }      // a reload: the file is gone
    if (state.current === null) await showDir('');
    showLocal();
    return;
  }
  if (r.np) { closeViewer(); openNameplate(); return; }
  if (r.dupes) { closeViewer(); openDuplicates(); return; }
  if (r.setup) { closeViewer(); openSetup(); return; }
  if (r.news) { closeViewer(); openWhatsNew(); return; }
  if (r.approvals) { closeViewer(); openApprovals(); return; }
  if (r.help !== undefined) { closeViewer(); openHelp(r.help); return; }      // Help
  if (r.cat) { closeViewer(); openCatalog(r.cat); return; }
  if (r.catp !== undefined) { closeViewer(); openCatalogPage(r.catp); return; }
  if (r.fil) { closeViewer(); openFilaments(); return; }
  if (r.spool !== undefined) { closeViewer(); openSpoolPage(r.spool); return; }
  if (r.coll) { closeViewer(); openCollections(); return; }
  if (r.printer && !hasPrinter()) { location.hash = '#/'; return; }
  if (r.printer) { closeViewer(); openPrinter(); return; }
  if (r.hist) { closeViewer(); openHistory(); return; }
  if (r.queue) { closeViewer(); openQueue(); return; }

  if (r.qitem) {
    const h0 = location.hash;
    const item = (await loadQueue()).items.find((i) => i.id === r.qitem);
    if (location.hash !== h0) return;
    if (!item) { location.hash = '#queue'; return; }
    if (/\.(jpe?g|png|webp|gif)$/i.test(item.path)) {      // queued before pictures were refused: no 3D view of one
      toast('This is a picture, not a model.', 4000);
      location.replace('#queue');
      return;
    }
    if (state.current === null) await showDir(parentOf(item.path));
    if (location.hash !== h0) return;
    openViewer(item.path, { queueItem: item, plate: item.plate });
    return;
  }
  if (r.view !== undefined) {
    const h0 = location.hash;
    if (state.current === null && !state.searchMode) await showDir(parentOf(r.view));
    if (location.hash !== h0) return;
    openViewer(r.view, { plate: r.plate });
    return;
  }

  closeViewer();
  closePhoto();
  if (state.searchMode && r.dir === state.current) return;
  if (state.searchMode && ($('q').value.trim() || state.tagSel.length || creditActive())) {
    searchStash = { q: $('q').value, tags: [...state.tagSel], credit: { ...state.creditSel }, from: state.current, to: r.dir || '',
      y: window.scrollY, n: document.querySelectorAll('#list .grid.paged > *').length };
  } else if (searchStash && r.dir === searchStash.from && (lastDir || '').startsWith(searchStash.to)) {
    const { q, tags, credit, y, n } = searchStash;
    searchStash = null;
    lastDir = r.dir;
    state.current = r.dir;
    crumbs(state.current);
    $('searchBar').hidden = false;
    setTab('search');
    $('q').value = q;
    $('qClear').hidden = !q;
    state.tagSel = tags;
    state.creditSel = credit || {};
    keepSearch = false;
    await runSearch({ y, n });
    return;
  } else if (searchStash && !(r.dir || '').startsWith(searchStash.to)) {
    searchStash = null;
  }

  $('q').value = '';
  $('qClear').hidden = true;
  state.tagSel = [];
  state.creditSel = {};
  state.searchMode = false;
  if (keepSearch) {
    keepSearch = false;
    setTab('search');
  } else {
    $('searchBar').hidden = true;
    setTab('browse');
  }
  lastDir = r.dir;
  if (r.dir !== state.current || state.listStale) { state.listStale = false; await showDir(r.dir); }
  else bumpListToken();
}

// ------------------------------------------------------------------ Top-level nav & keyboard shortcuts
$('tabBrowse').onclick = (e) => {
  e.preventDefault();
  const hadResults = state.searchMode;
  const barOpen = !$('searchBar').hidden;
  const fromSheet = sheetOpen();
  const target = fromSheet ? dirHash(state.current || '') : '#/';
  if (hadResults || barOpen) {
    state.searchMode = false;
    state.tagSel = [];
    state.creditSel = {};
    $('q').value = '';
    $('qClear').hidden = true;
    $('searchBar').hidden = true;
    searchStash = null;
  }
  const sameHash = location.hash === target || (target === '#/' && (!location.hash || location.hash === '#'));
  if (sameHash) {
    setTab('browse');
    if (hadResults && !fromSheet) {
      const d = state.current || '';
      state.current = null;
      showDir(d);
    }
  } else {
    go(target);
  }
};

$('searchBtn').onclick = () => {
  if (sheetOpen()) {
    keepSearch = true;
    $('searchBar').hidden = false;
    setTab('search');
    go(dirHash(state.current || ''));
    $('q').focus();
    window.scrollTo(0, 0);
    return;
  }
  const bar = $('searchBar');
  bar.hidden = !bar.hidden;
  if (!bar.hidden) {
    setTab('search');
    $('q').focus();
    window.scrollTo(0, 0);
  } else {
    const hadResults = state.searchMode;
    state.searchMode = false;
    state.tagSel = [];
    state.creditSel = {};
    $('q').value = '';
    $('qClear').hidden = true;
    setTab('browse');
    if (hadResults) {
      const d = state.current;
      state.current = null;
      showDir(d);
    }
  }
};

document.addEventListener('keydown', (e) => {
  if (document.querySelector('dialog[open], .orca-backdrop')) return;

  if (e.key === 'Escape' && !e.defaultPrevented) {
    if (!$('photo').hidden) { dismissPhoto(); return; }
    if (!$('saveTo').hidden) { $('saveTo').hidden = true; return; }
    if (!$('picker').hidden) { $('pkclose').click(); return; }
    if (!$('viewer').hidden) {
      if (handleViewerEscape()) return;
      $('vclose').click();
      return;
    }
    if (escapeLayer()) return;
    if (!$('searchBar').hidden) $('searchBtn').click();
    return;
  }

  if (isTyping()) return;

  if (!$('photo').hidden) {
    if (e.key === 'ArrowLeft') stepPhoto(-1);
    if (e.key === 'ArrowRight') stepPhoto(1);
    return;
  }

  const findKey = (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'f';
  if ((e.key === '/' || findKey) && $('viewer').hidden && !sheetOpen()) {
    e.preventDefault();
    if ($('searchBar').hidden) $('searchBtn').click();
    else $('q').focus();
    return;
  }

  if (!$('viewer').hidden && $('picker').hidden && $('saveTo').hidden) {
    if (handleViewerKey(e)) return;
    if (e.key === 'ArrowLeft') stepModel(-1);
    if (e.key === 'ArrowRight') stepModel(1);
  }
});

window.addEventListener('hashchange', route);

// ------------------------------------------------------------------ Bootstrap
initRelease();
initKeyboard();
initPhotoLightbox();
initHeadMenu();
$('qclose').onclick = () => back('#/');
initHistory();
initCollections();
initPrinter();
initLibCatalog();
initCare();
initFilaments();
initViewer();
initBrowse({
  onViewerDropRefs: (pics) => addRefs(pics),
  onViewerAddVersion: (file) => addVersion(file),
  getActiveViewerModel: getActiveModel,
});
initTags({ getActiveModel });
initVersions(getActiveModel);
initOutcomeMenu(getActiveModel);
initCatalogs();
initDetails();       // after initTags: the card menu's click handler comes first

// This install's setup decides what the page shows (catalog, categories), so it loads before the first page.
function applySettings() {
  const c = cfg.catalog;
  for (const id of ['tabCat', 'moreCat']) $(id).hidden = !c && !state.catalogCount;     // rules, or at least one catalog
  for (const id of ['tabPrinter', 'morePrinter']) $(id).hidden = !hasPrinter();
  $('demoTag').hidden = !cfg.demo;
  if (cfg.demoReadOnly) $('demoTag').title = DEMO_MESSAGE;      // the mark also says what the demo will not do
  $('kTitle').textContent = 'Catalogs';
  paintApprovalsCount();
}
hooks.catalogsCounted = applySettings;
initWhatsNew(back);
initApprovals(back);
initHelp(back);
initNameplate();
initDuplicates();
initSetup(() => { applySettings(); loadQueue(); });

function loadWrite() {
  return fetch('/api/firstrun').then((r) => (r.ok ? r.json() : null))
    .then((d) => { state.write = (d && d.write) || 'ok'; })
    .catch(() => {});
}

Promise.all([loadSettings(), loadExtraSources(), loadWrite()]).then(() => {
  applySettings();
  loadQueue();
  loadFilaments();
  loadColl();
  restoreSpot();
  route();
  initLocal();
  startScanWatch();
  if (hasPrinter()) pollPrinter();
});

// Read again when the connection is back or the page is looked at again, without pulling a form away.
function catchUp() {
  if (document.hidden || isTyping() || document.querySelector('dialog[open]')) return;
  if (!$('queue').hidden) openQueue();
  else if (seen.queue.lost) loadQueue();
  if (!$('fil').hidden) refreshFilaments();
  else if (seen.filaments.lost) loadFilaments(true);
}
// 'offline' too: the read fails at once, so the line shows without anyone tapping.
for (const e of ['online', 'offline']) window.addEventListener(e, () => { catchUp(); if (hasPrinter()) pollPrinter(); });
document.addEventListener('visibilitychange', catchUp);      // the printer has its own
setInterval(() => { if (seen.queue.lost || seen.filaments.lost) catchUp(); }, 15000);   // a weak signal fires no event
