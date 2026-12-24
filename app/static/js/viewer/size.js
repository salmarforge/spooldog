// Model viewer: bed layout, size and base.

import * as THREE from 'three';
import { toast } from '../ui.js';
import { $, bed, mm } from '../utils.js';
import { updateXray, updateCut } from './cut.js';
import { measureReset, disposeTree, makeRef, frameAll, syncGridFade, REFS } from './scene.js';
import { V, measure, canAR, isAndroid, scaledSize, xray, cut, later } from './state.js';

export function layout(reframe, view) {
  if (!V.models.length) return;
  if (measure.a) measureReset();
  if ((canAR || isAndroid) && V.openPane) import('./ar.js').then((m) => m.arPrefetch());
  const sizes = V.models.map(scaledSize);
  const maxDim = Math.max(...sizes.map((s) => Math.max(s.x, s.y, s.z)));
  const gap = Math.max(8, maxDim * 0.12);
  let x = 0;
  V.models.forEach((md, i) => {
    const s = sizes[i];
    if (i > 0) x += sizes[i - 1].x / 2 + gap + s.x / 2;
    md.root.scale.setScalar(md.scale / 100);
    md.root.position.set(x, 0, 0);
  });

  if (V.refObj) { V.scene.remove(V.refObj); disposeTree(V.refObj); V.refObj = null; }
  if (V.refKey !== 'none') {
    V.refObj = makeRef(V.refKey);
    const rb = new THREE.Box3().setFromObject(V.refObj);
    const rs = new THREE.Vector3();
    rb.getSize(rs);
    V.refObj.position.x = -(sizes[0].x / 2 + gap + rs.x / 2);
    V.scene.add(V.refObj);
  }

  const all = new THREE.Box3();
  for (const md of V.models) all.expandByObject(md.root);
  if (V.refObj) all.expandByObject(V.refObj);
  const ext = Math.max(all.max.x - all.min.x, all.max.y - all.min.y) * 1.3 + 20;
  const step = ext > 2000 ? Math.max(100, 10 ** Math.ceil(Math.log10(ext / 500))) : 10;      // never thousands of lines
  const cells = Math.max(2, Math.ceil(ext / step));
  if (V.plate) { V.scene.remove(V.plate); disposeTree(V.plate); }
  V.plate = new THREE.GridHelper(cells * step, cells, 0x5c6472, 0x303642);
  V.plate.rotation.x = Math.PI / 2;
  // A hair under the lowest thing on the bed: a model with features level with the bed (flush letters) would
  // otherwise z-fight with the grid lines across them.
  V.plate.position.set((all.min.x + all.max.x) / 2, (all.min.y + all.max.y) / 2, all.min.z - Math.max(0.05, maxDim / 200));
  for (const m of [].concat(V.plate.material)) m.transparent = true;
  V.gridBelow = null;
  V.plate.visible = !V.openView?.noGrid && $('tGrid').classList.contains('on');
  V.scene.add(V.plate);

  if (V.bedBox) { V.scene.remove(V.bedBox); disposeTree(V.bedBox); }
  const a = V.models[V.active];
  const as = sizes[V.active];
  const [bx, by, bz] = bed();
  const flat = (as.x <= bx && as.y <= by) || (as.x <= by && as.y <= bx);      // as it lies, or turned a quarter
  const fits = flat && as.z <= bz;
  const bedText = bx === by && by === bz ? `${bx} mm` : `${bx} × ${by} × ${bz} mm`;
  V.bedBox = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.BoxGeometry(bx, by, bz)),
    new THREE.LineBasicMaterial({ color: fits ? 0x5bc47c : 0xe4605a, transparent: true, opacity: 0.85 }),
  );
  V.bedBox.position.set(a.root.position.x, 0, bz / 2);
  V.bedBox.visible = $('tBed').classList.contains('on');
  V.scene.add(V.bedBox);

  $('fit').textContent = fits
    ? `Fits the printer bed (${bedText})`
    : (as.z > bz ? `Too tall for the printer (${bz} mm)` : `Too big for the printer bed (${bx} × ${by} mm)`);
  $('fit').className = fits ? 'ok' : 'bad';
  updateInfo();
  if (xray.on) updateXray();
  else if (cut.on) updateCut();
  if (reframe) frameAll(false, view && view.dir);
  syncGridFade();
}

function updateInfo() {
  const md = V.models[V.active];
  if (!md) return;
  const s = scaledSize(md);
  const sc = md.scale !== 100 ? ` at ${md.scale} %` : '';
  $('vinfo').textContent = `${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm${sc}`;
  $('dims').textContent = `${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm`;
  if (document.activeElement !== $('heightNum')) $('heightNum').value = mm(s.z);
  if (document.activeElement !== $('scaleNum')) $('scaleNum').value = md.scale;
  $('scale').value = Math.min(400, md.scale);
  later.renderPills();
}

// ------------------------------------------------------------------ Size & Base Detection
const BASES = [25, 28, 32, 40, 50, 60];

function baseOf(md) {
  if (md.base !== undefined) return md.base;
  const pos = md.mesh.geometry.attributes.position.array;
  const bb = md.mesh.geometry.boundingBox;
  const zc = bb.min.z + Math.max(0.6, (bb.max.z - bb.min.z) * 0.01);
  let x0 = Infinity;
  let x1 = -Infinity;
  let y0 = Infinity;
  let y1 = -Infinity;
  let n = 0;
  for (let i = 0; i < pos.length; i += 3) {
    if (pos[i + 2] > zc) continue;
    n++;
    const x = pos[i];
    const y = pos[i + 1];
    if (x < x0) x0 = x;
    if (x > x1) x1 = x;
    if (y < y0) y0 = y;
    if (y > y1) y1 = y;
  }
  md.base = null;
  if (n < 30) return null;
  const dx = x1 - x0;
  const dy = y1 - y0;
  const fx = md.size.x;
  const fy = md.size.y;
  if (Math.min(dx, dy) < 12 || Math.max(dx, dy) > 160 || dx < 0.6 * fx || dy < 0.6 * fy) return null;
  md.base = { dx, dy, round: Math.abs(dx - dy) / Math.max(dx, dy) < 0.06 };
  return md.base;
}

function buildBaseRow() {
  const row = $('baseRow');
  const md = V.models[V.active];
  row.innerHTML = '';
  const b = md && baseOf(md);
  row.hidden = !b;
  if (!b) return;
  const f = md.scale / 100;
  const big = Math.max(b.dx, b.dy);
  const l = document.createElement('span');
  l.className = 'lbl';
  l.textContent = b.round ? `Base ${mm(big * f)} mm` : `Base ${mm(b.dx * f)} × ${mm(b.dy * f)} mm`;
  row.append(l);
  const q = document.createElement('div');
  q.className = 'bases';
  for (const d of BASES) {
    const bt = document.createElement('button');
    bt.type = 'button';
    bt.className = 'mini' + (Math.abs(big * f - d) < 0.6 ? ' on' : '');
    bt.textContent = d + ' mm';
    bt.onclick = () => setScale(d / big * 100, true);
    q.append(bt);
  }
  row.append(q);
}

export function buildSizePane() {
  const q = $('quick');
  q.innerHTML = '';
  for (const v of [25, 50, 75, 100, 150, 200]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'mini' + (V.models[V.active] && V.models[V.active].scale === v ? ' on' : '');
    b.textContent = v + '%';
    b.onclick = () => setScale(v, true);
    q.append(b);
  }
  buildBaseRow();
  const r = $('refs');
  r.innerHTML = '';
  for (const [k, v] of Object.entries(REFS)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'mini' + (k === V.refKey ? ' on' : '');
    b.textContent = v.label;
    b.title = v.note || '';
    b.onclick = () => { V.refKey = k; layout(true); buildSizePane(); if (v.note) toast(v.note); };
    r.append(b);
  }
  const cb = document.createElement('button');
  cb.type = 'button';
  cb.className = 'mini' + (V.models.length > 1 ? ' on' : '');
  cb.textContent = V.models.length > 1 ? 'Another model ✓' : 'Another model…';
  cb.onclick = () => { if (V.models.length) import('./compare.js').then((m) => m.openPicker()); };
  r.append(cb);
  updateInfo();
}

function setScale(v, reframe) {
  const md = V.models[V.active];
  if (!md) return;
  md.scale = Math.round(Math.max(1, Math.min(2000, v)) * 10) / 10;
  layout(reframe);
  if (!reframe) return;
  buildSizePane();
  // a typed number that was held to the limits: the box being typed in says what was used too
  $('scaleNum').value = md.scale;
  $('heightNum').value = mm(scaledSize(md).z);
}

export function wire() {

  $('scale').addEventListener('input', () => setScale(+$('scale').value, false));
  $('scale').addEventListener('change', () => setScale(+$('scale').value, true));
  $('scaleNum').addEventListener('change', () => setScale(+$('scaleNum').value || 100, true));
  $('heightNum').addEventListener('change', () => {
    const md = V.models[V.active];
    const h = +$('heightNum').value;
    if (md && h > 0) setScale(h / md.size.z * 100, true);
  });
  $('tBed').onclick = () => {
    const on = $('tBed').classList.toggle('on');
    $('tBed').setAttribute('aria-pressed', String(on));
    if (V.bedBox) { V.bedBox.visible = on; frameAll(true); }
  };
  $('tGrid').onclick = () => {
    const on = $('tGrid').classList.toggle('on');
    $('tGrid').setAttribute('aria-pressed', String(on));
    if (V.plate) V.plate.visible = on;
  };
}
