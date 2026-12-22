// Model viewer: the menu, camera views and keys.

import { openSaveTo, updateStar } from '../sheets.js';
import { toast } from '../ui.js';
import { $ } from '../utils.js';
import { setCut, setXray, cycleCut } from './cut.js';
import { arHide, openPanel } from './panels.js';
import { setSpin, frameAll, setMeasure, setMenuOpen } from './scene.js';
import { V, hasOpenPanel, measure, cut, xray, canvas } from './state.js';

// ------------------------------------------------------------------ Section cut, X-ray & camera views
const CAMERA_VIEWS = {
  1: ['Front', [0, -1, 0]],
  2: ['Back', [0, 1, 0]],
  3: ['Left', [-1, 0, 0]],
  4: ['Right', [1, 0, 0]],
  5: ['Top', [0, -0.001, 1]],
  6: ['Bottom', [0, -0.001, -1]],
  7: ['Isometric', [-1, -1, 1]],
};

export function setKeysOpen(open) {
  $('vkeys').hidden = !open;
}

function setCameraView(n) {
  const v = CAMERA_VIEWS[n];
  if (!v || !V.models.length) return;
  setSpin(false);
  frameAll(false, v[1]);
  toast(`${v[0]} view`, 1100);
}

function resetView() {
  if (!V.models.length) return;
  setSpin(false);
  setMeasure(false);
  setCut(false);
  setXray(false);
  frameAll(false, V.openView?.dir);
}

export function handleViewerEscape() {
  if (!$('vkeys').hidden) { setKeysOpen(false); return true; }
  if (!$('vmenu').hidden) { setMenuOpen(false); return true; }
  if (!$('arbar').hidden) { arHide(); return true; }
  if (hasOpenPanel()) { openPanel(null); return true; }
  if (measure.on) { setMeasure(false); return true; }
  if (cut.on) { setCut(false); return true; }
  if (xray.on) { setXray(false); return true; }
  return false;
}

export function handleViewerKey(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return false;
  if (e.key === '?') { e.preventDefault(); setKeysOpen($('vkeys').hidden); return true; }
  if (!$('vkeys').hidden) return false;
  const k = e.key.toLowerCase();
  if (k === 'm') { e.preventDefault(); setMeasure(!measure.on); return true; }
  if (k === 'c') { e.preventDefault(); cycleCut(); return true; }
  if (k === 'x') { e.preventDefault(); setXray(!xray.on); return true; }
  if (k === 's') { e.preventDefault(); if (V.controls) setSpin(!V.controls.autoRotate); return true; }
  if (k === 'r') { e.preventDefault(); resetView(); return true; }
  if (k === 'f') { e.preventDefault(); if (V.models.length) frameAll(true); return true; }
  if (k >= '1' && k <= '7') { e.preventDefault(); setCameraView(Number(k)); return true; }
  return false;
}

export function wire() {
  $('tReset').onclick = () => resetView();
  $('tSpin').onclick = () => setSpin(!V.controls.autoRotate);
  $('tMeasure').onclick = () => setMeasure(!measure.on);
  $('tKeys').onclick = () => setKeysOpen(true);
  $('vkeysClose').onclick = () => setKeysOpen(false);
  $('vkeys').onclick = (e) => { if (e.target === $('vkeys')) setKeysOpen(false); };
  for (const b of document.querySelectorAll('#vmenu .vmenu-views button')) {
    b.onclick = () => setCameraView(Number(b.dataset.view));
  }
  $('tMore').onclick = (e) => { e.stopPropagation(); setMenuOpen($('vmenu').hidden); };
  $('vmenu').addEventListener('click', () => { setTimeout(() => setMenuOpen(false), 100); });
  canvas.addEventListener('pointerdown', () => setMenuOpen(false));

  $('tStar').onclick = () => {
    const md = V.models[V.active];
    if (md) openSaveTo(md.path, () => updateStar(md.path));
  };

  $('tOrig').onclick = () => setMenuOpen(false);
  $('pkclose').onclick = () => { $('picker').hidden = true; history.back(); };
  window.addEventListener('popstate', () => { $('picker').hidden = true; });
  // Measure pointer tap detection
  let downAt = null;
  canvas.addEventListener('pointerdown', (e) => { downAt = { x: e.clientX, y: e.clientY, t: performance.now() }; });
  canvas.addEventListener('pointerup', (e) => {
    if (!measure.on || !downAt || !V.models.length) return;
    if (Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) > 8 || performance.now() - downAt.t > 500) return;
    import('./measure.js').then((m) => m.tapMeasure(e.clientX, e.clientY));
  });
}
