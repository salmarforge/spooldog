// Files opened from the device (double-click on an installed site, a drop, a share): shown without uploading.

import { hooks, go, back, uploadOne } from '../api.js';
import { toast } from '../ui.js';
import { showLayers } from '../gcodesheet.js';
import { $, viewHash, isCad } from '../utils.js';
import { openViewer } from '../viewer.js';      // the front door: the 3D library loads on demand

export const OPENS = /\.(stl|3mf|obj|step|stp|gcode|gco|g)$/i;
const KEEPS = /\.(stl|3mf|obj)$/i;       // what the library takes as an upload
const SHARED = 'spooldog-shared';        // the cache sw.js leaves a shared file in
const opened = { files: [], i: 0 };

export function openLocal(files) {
  const good = [...files].filter((f) => OPENS.test(f.name));
  if (!good.length) { toast('Spooldog opens STL, 3MF, OBJ, STEP and G-code files.', 5000); return; }
  if (/\.(gcode|gco|g)$/i.test(good[0].name)) { showLayers({ name: good[0].name, file: good[0] }); return; }
  opened.files = good.filter((f) => !/\.(gcode|gco|g)$/i.test(f.name));
  opened.i = 0;
  if (location.hash === '#open') hooks.route();
  else go('#open');
}

export const openedFile = () => opened.files[opened.i] || null;

// An opened file is on screen, also while the viewer is still loading
export const localShown = () => !$('viewer').hidden && location.hash === '#open';

export function showLocal() {
  const file = openedFile();
  openViewer(file.name, { local: file, onClose: () => back('#/') });
}

export function stepLocal(d) {
  if (!opened.files[opened.i + d]) return;
  opened.i += d;
  showLocal();
}

// The viewer's own dressing for a file that is not in the library (after the draft chrome hid the rest).
export function localChrome(file) {
  $('tKeep').hidden = !file || !KEEPS.test(file.name);
  if (!file) return;
  $('tAR').hidden = isCad(file.name);
  $('tPic').hidden = true;
  $('vcad').hidden = false;
  $('vcad').textContent = 'Opened from this device, nothing uploaded.'
    + (isCad(file.name) ? ' To keep a STEP file, copy it into your library folder.' : '');
  $('vprev').hidden = opened.i <= 0;
  $('vnext').hidden = opened.i >= opened.files.length - 1;
}

export async function keep({ ar = false } = {}) {
  const file = openedFile();
  if (!file || $('tKeep').disabled) return;
  $('tKeep').disabled = true;
  try {
    const r = await uploadOne(file, (p) => toast(`Adding ${file.name}… ${Math.round(p * 100)} %`, 60000));
    const path = r.path || r.name;
    toast('Added to your library, under New uploads.', 4000);
    // the viewer may have moved on while a big file was going up
    if (!localShown() || openedFile() !== file) return;
    history.replaceState(null, '', viewHash(path));
    await openViewer(path);
    if (ar) (await import('./ar.js')).startAR();
  } catch (e) {
    toast('Not added: ' + e.message, 8000);
  } finally {
    $('tKeep').disabled = false;
  }
}

async function takeShared() {
  const q = new URLSearchParams(location.search);
  if (!q.has('shared')) return;
  history.replaceState(null, '', '/' + location.hash);
  if (!('caches' in window)) return;
  const cache = await caches.open(SHARED);
  const files = [];
  for (const req of await cache.keys()) {
    const res = await cache.match(req);
    files.push(new File([await res.blob()], decodeURIComponent(res.headers.get('X-Name') || 'model.stl')));
    await cache.delete(req);
  }
  if (files.length) openLocal(files);
  else toast('Nothing Spooldog can open was shared.', 5000);
}

export function initLocal() {
  $('tKeep').onclick = () => keep();
  if (window.isSecureContext && navigator.serviceWorker) navigator.serviceWorker.register('/sw.js').catch(() => {});
  if (window.launchQueue) {
    window.launchQueue.setConsumer(async (params) => {
      if (!params.files || !params.files.length) return;
      try { openLocal(await Promise.all(params.files.map((h) => h.getFile()))); } catch { toast('That file could not be read.', 5000); }
    });
  }
  takeShared();
}
