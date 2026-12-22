// The viewer's front door. The viewer and the 3D library (viewer/main.js) are loaded when the first model opens,
// or quietly beforehand; until then this answers for them, so the rest of the site need not know.

import { $, baseName, dirHash, parentOf } from './utils.js';
import { back } from './api.js';

let real = null;        // viewer/main.js, once it is here and wired
let loading = null;
let wanted = 0;         // the open that still counts while the viewer is on its way

function load() {
  if (!loading) {
    const list = $('viewerModules');
    for (const href of list ? JSON.parse(list.textContent) : []) {      // side by side, not one level after another
      const l = document.createElement('link');
      l.rel = 'modulepreload';
      l.href = href;
      document.head.append(l);
    }
    loading = import('./viewer/main.js').then((m) => {
      m.initViewer();
      real = m;
      return m;
    });
  }
  return loading;
}

// A phone on mobile data or a browser asked to save data gets the viewer only when a model is opened.
function metered() {
  const c = navigator.connection;
  return !!c && (c.saveData || c.type === 'cellular' || /2g/.test(c.effectiveType));
}

function loadWhenIdle() {
  if (metered()) return;
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 200));
  setTimeout(() => idle(() => { load().catch(() => {}); }), 2000);      // the first page's pictures go first
}

export function initViewer() {
  if (/^#(m|q)\//.test(location.hash)) load().catch(() => {});      // the page was opened on a model
  else if (document.readyState === 'complete') loadWhenIdle();
  else window.addEventListener('load', loadWhenIdle, { once: true });
  // a finger on a model card: start now, the tap follows
  document.addEventListener('pointerdown', (e) => {
    if (!real && e.target.closest && e.target.closest('a.card[data-kind="model"]')) load().catch(() => {});
  }, { passive: true });
}

export async function openViewer(path, opts = {}) {
  if (real) return real.openViewer(path, opts);
  const mine = ++wanted;
  $('viewer').hidden = false;
  $('vtitle').textContent = opts.draft ? (path || 'Nameplate.3mf') : baseName(path);
  $('vmsg').textContent = 'Loading…';
  $('vclose').onclick = () => {      // replaced by the viewer's own once it is here
    if (!opts.draft) { back(dirHash(parentOf(path))); return; }
    closeViewer();
    if (typeof opts.onClose === 'function') opts.onClose();
  };
  let m;
  try {
    m = await load();
  } catch {
    if (mine !== wanted) return undefined;
    // a browser does not ask twice for a module that failed, so trying again means loading the page again
    $('vmsg').textContent = 'The viewer did not load.';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'mini sendb';
    retry.textContent = 'Try again';
    retry.onclick = () => location.reload();
    $('vloadAct').replaceChildren(retry);
    $('vloadAct').hidden = false;
    return undefined;
  }
  return mine === wanted ? m.openViewer(path, opts) : undefined;
}

export function closeViewer() {
  wanted++;
  if (real) real.closeViewer();
  else $('viewer').hidden = true;
}

export const getActiveModel = () => (real ? real.getActiveModel() : null);
export const shownModel = () => (real ? real.shownModel() : '');
export const hasOpenPanel = () => !!real && real.hasOpenPanel();
export const handleViewerEscape = () => !!real && real.handleViewerEscape();
export const handleViewerKey = (e) => !!real && real.handleViewerKey(e);
export const stepModel = (d) => { if (real) real.stepModel(d); };
export const openPanel = (name) => { if (real) real.openPanel(name); };
export const addRefs = (files) => (real ? real.addRefs(files) : undefined);
export const addVersion = (file) => (real ? real.addVersion(file) : undefined);
