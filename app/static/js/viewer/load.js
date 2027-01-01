// Model viewer: fetching meshes, building models and freeing them.

import * as THREE from 'three';
import { state } from '../api.js';
import { $, fmtSize, enc, baseName, isMinis, isCad } from '../utils.js';
import { clearMarks } from './marks.js';
import { V } from './state.js';

// ------------------------------------------------------------------ Mesh binary decode & fetch
export function decode(buf) {
  const dv = new DataView(buf);
  if (dv.getUint32(0, true) !== 0x48534d50 || dv.getUint32(4, true) !== 2) throw new Error('bad mesh data');
  const hl = dv.getUint32(8, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 12, hl)));
  const n = head.n;
  const lo = head.lo;
  const sc = head.scale;
  const q = new Uint16Array(buf, 12 + hl, n * 9);
  const pos = new Float32Array(n * 9);
  for (let i = 0; i < n * 9; i += 3) {
    pos[i] = lo[0] + q[i] * sc[0];
    pos[i + 1] = lo[1] + q[i + 1] * sc[1];
    pos[i + 2] = lo[2] + q[i + 2] * sc[2];
  }
  return { ...head, pos };
}

async function fetchWithProgress(url, token, maxBytes = Infinity, tooBig = '') {
  const r = await fetch(url);
  if (!r.ok) {
    let m = r.status;
    let code = '';
    try { const j = await r.json(); m = j.error; code = j.code || ''; } catch { /* ignore */ }
    const err = new Error(m);
    err.code = code;
    throw err;
  }
  const len = +r.headers.get('content-length') || 0;
  const reader = r.body.getReader();
  if (len > maxBytes) { reader.cancel(); throw new Error(tooBig); }
  const chunks = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (token !== V.loadToken) { reader.cancel(); return null; }
    chunks.push(value);
    got += value.length;
    if (got > maxBytes) { reader.cancel(); throw new Error(tooBig); }
    if (len) $('vbar').firstChild.style.width = (100 * got / len).toFixed(0) + '%';
    $('vmsg').textContent = len ? `Loading… ${fmtSize(got)} of ${fmtSize(len)}` : `Loading… ${fmtSize(got)}`;
  }
  const out = new Uint8Array(got);
  let o = 0;
  for (const c of chunks) { out.set(c, o); o += c.length; }
  return out.buffer;
}

function readLocal(buf, name) {
  return new Promise((resolve, reject) => {
    const w = new Worker(new URL('./local-worker.js', import.meta.url), { type: 'module' });
    w.onmessage = ({ data }) => { w.terminate(); if (data.error) reject(new Error(data.error)); else resolve(data.model); };
    w.onerror = () => { w.terminate(); reject(new Error('This browser could not read the file.')); };
    w.postMessage({ buf, name }, [buf]);
  });
}

export async function loadModel(path, token, draftKey = '', local = null, plate = null) {
  $('vload').hidden = false;
  $('vbar').hidden = false;
  $('vloadAct').hidden = true;
  $('vloadAct').innerHTML = '';
  $('vbar').firstChild.style.width = '0';
  $('vmsg').textContent = 'Preparing…';
  const cad = (!draftKey || !!local) && isCad(path);
  let m;
  if (cad) {
    const mod = await import('./cad.js');
    m = local ? await mod.readLocalCad(local) : await mod.readCad(path, token, fetchWithProgress);
    if (!m || token !== V.loadToken) return null;
  } else if (local) {
    $('vmsg').textContent = 'Reading the file…';
    if (local.size > 300 * 1024 * 1024) throw new Error('This file is too big to open here. Add it to your library to see it.');
    m = await readLocal(await local.arrayBuffer(), local.name);
    if (token !== V.loadToken) return null;
  } else {
    const url = draftKey
      ? ('/api/nameplate/mesh?key=' + enc(draftKey))
      : ('/mesh?r=3&path=' + enc(path) + (plate ? '&plate=' + plate : ''));
    const buf = await fetchWithProgress(url, token);
    if (!buf || token !== V.loadToken) return null;
    $('vmsg').textContent = 'Building 3D view…';
    await new Promise((r) => setTimeout(r, 0));
    m = decode(buf);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(m.pos, 3));
  geo.computeVertexNormals();
  geo.computeBoundingBox();
  const mats = [];
  m.groups.forEach((g, i) => {
    geo.addGroup(g.start * 3, g.count * 3, i);
    mats.push(new THREE.MeshStandardMaterial({ side: THREE.DoubleSide }));
  });
  const mesh = new THREE.Mesh(geo, mats);
  const bb = geo.boundingBox;
  const size = new THREE.Vector3();
  const c = new THREE.Vector3();
  bb.getSize(size);
  bb.getCenter(c);
  mesh.position.set(-c.x, -c.y, -bb.min.z);
  const root = new THREE.Group();
  root.add(mesh);
  const model = {
    path: draftKey ? '' : path,
    draft: draftKey || '',
    plate,
    name: draftKey ? (path || 'Nameplate.3mf') : baseName(path),
    root,
    mesh,
    groups: m.groups,
    cad,
    partial: !!m.partial,
    cut: !!m.cut,
    size,
    n: m.n,
    total: m.total,
    scale: 100,
    colours: new Map(),
    painted: m.groups.length > 1 || m.groups.some((g) => g.hex),
    slot: m.groups[0].slot,
  };
  if (!model.painted && !draftKey) {
    if (isMinis(path)) model.colours.set(model.groups[0].slot, state.figureGrey);
    else if (V.lastSingle) model.colours.set(model.groups[0].slot, V.lastSingle);
  }
  return model;
}

export function disposeModel(md) {
  V.scene.remove(md.root);
  clearMarks(md);
  if (md.xrayEdges) {
    md.xrayEdges.geometry.dispose();
    md.xrayEdges.material.dispose();
  }
  if (md.xrayRim) md.xrayRim.material.dispose();
  md.mesh.geometry.dispose();
  for (const m of md.mesh.material) m.dispose();
}

export function applyQueueItem(md, qi) {
  md.scale = qi.scale || 100;
  md.colours.clear();
  const slots = new Set(md.groups.map((g) => g.slot));
  const cols = (qi.colours || []).filter((c) => c && c.hex);
  for (const c of cols) {
    const slot = Number(c.slot) || 0;
    if (slots.has(slot)) md.colours.set(slot, c);
  }
  // An unpainted single-part file has slot 0; a single-colour queue item may carry slot 1.
  if (!md.colours.size && !md.painted && md.groups.length === 1 && cols.length === 1) {
    md.colours.set(md.groups[0].slot, cols[0]);
  }
  $('qnote').value = qi.note || '';
  $('qcopies').value = qi.copies || 1;
}

// ------------------------------------------------------------------ Prev/next & mesh prefetch
export function siblings() { return (state.lastList && state.lastList.models) ? state.lastList.models.map((m) => m.path) : []; }

export function updatePrevNext(path) {
  const s = siblings();
  const i = s.indexOf(path);
  $('vprev').hidden = i <= 0;
  $('vnext').hidden = i < 0 || i >= s.length - 1;
}

const prefetched = new Set();
export function prefetchMesh(p) {
  if (!p || isCad(p) || prefetched.has(p) || prefetched.size > 60) return;
  prefetched.add(p);
  fetch('/mesh?r=3&path=' + enc(p)).then((r) => (r.ok ? r.arrayBuffer() : null)).catch(() => prefetched.delete(p));
}

export function wire() {

  // Prefetch mesh on pointerdown over model cards
  document.addEventListener('pointerdown', (e) => {
    const a = e.target.closest && e.target.closest('a.card[data-kind="model"]');
    if (a) prefetchMesh(a.dataset.path);
  }, { passive: true });
}
