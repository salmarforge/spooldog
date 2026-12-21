// 3D Three.js viewer, camera framing, colour/size/refs/queue panels, measure tool,
// compare picker, AR Quick Look export, and slice estimates.

import * as THREE from 'three';
import { OrbitControls } from '/vendor/OrbitControls.js';

import {
  $, enc, bed, cfg, inLib, inSource, isMinis, DEFAULT_COLOUR, parentOf, baseName, stem,
  dirHash, viewHash, srcHash, thumbUrl, fmtSize, fmtMin, fmtEst, mm, usable, swatchBg, colourWithFinish,
  hexDist, qDescribe, isPack, hasSlicer, loadSettings, slicerDocUrl, profileCatalog,
  layerBounds, defaultLayerFor, profileMath,
} from './utils.js';
import {
  state, hooks, RECENT_KEY, go, back, qpost, uploadOne, loadQueue,
  loadFilaments, remember, forget,
} from './api.js';
import {
  ask, sure, toast, toastAction, card, section, svgIcon, emptyState, openPhoto, logPhotos,
} from './ui.js';
import { PREP_HELP, askHelp, askName, sendBox, askBox, logView, printPhotos, stockLine } from './queue.js';
import { openSaveTo, updateStar } from './sheets.js';
import { headName, groupBy } from './filaments.js';
import { openOrcaModal, aiPresetTipText } from './orca-modal.js';
import { ORCA_FIELDS } from './orca-schema.js';
import { openConvertSheet } from './convert.js';
import { askDelete, trashFile, offerUndo } from './filedelete.js';
import { canMove, openMove } from './move.js';

const canvas = $('c');
let renderer, scene, camera, controls, plate, bedBox, refObj = null, running = false;
let models = [];
let active = 0;
let loadToken = 0;
let unloadedPath = '';   // the file that would not load, for Delete this file
let refKey = 'none';
let lastSingle = null;
let pendingQueueItem = null;
let openPane = null;
let selSlotIdx = 0;
let colourBuild = 0;
let tQueueBusy = false;
let draftClose = null;
let openView = null;     // the camera preset this model opened at (null = the usual top-isometric angle)
let gridBelow = null;    // true while the camera looks up from under the bed grid

export const getActiveModel = () => (models[active] && !models[active].draft ? models[active] : null);
export const hasOpenPanel = () => !!openPane;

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
// What openViewer({view: …}) can start at. "under" is the usual angle turned upside down, for a model whose
// interesting face is the one that sits on the bed (a face-down nameplate's flush letters).
const OPEN_VIEWS = {
  under: { dir: [-0.55, -1, -0.55], note: 'Looking at the underside — the face that prints against the bed' },
  // straight at a QR code on the back of a nameplate, without grid lines across it
  codeUnder: { dir: [0, -0.001, -1], note: 'Looking straight at the back', noGrid: true },
  codeTop: { dir: [0, -0.001, 1], note: 'Looking straight at the back', noGrid: true },
};
const CUT_AXES = ['x', 'y', 'z'];
const XRAY_EDGES_MAX_FACES = 80000;

const cut = {
  on: false,
  axis: 'z',
  frac: 0.5,
  flip: false,
  plane: new THREE.Plane(new THREE.Vector3(0, 0, -1), 0),
  cap: null,
  backMat: null,
  frontMat: null,
  capMat: null,
};
const xray = { on: false };

function makeXrayRimMat(planes) {
  return new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color(0x9ec5fe) },
      uOpacity: { value: 0.42 },
    },
    vertexShader: `
      #include <clipping_planes_pars_vertex>
      varying vec3 vNormalView;
      varying vec3 vViewPos;
      void main() {
        vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
        vNormalView = normalize(normalMatrix * normal);
        vViewPos = -mvPosition.xyz;
        gl_Position = projectionMatrix * mvPosition;
        #include <clipping_planes_vertex>
      }
    `,
    fragmentShader: `
      #include <clipping_planes_pars_fragment>
      uniform vec3 uColor;
      uniform float uOpacity;
      varying vec3 vNormalView;
      varying vec3 vViewPos;
      void main() {
        #include <clipping_planes_fragment>
        vec3 n = normalize(vNormalView);
        vec3 v = normalize(vViewPos);
        float fresnel = pow(1.0 - abs(dot(n, v)), 2.2);
        gl_FragColor = vec4(uColor, fresnel * uOpacity);
      }
    `,
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    blending: THREE.AdditiveBlending,
    clipping: true,
    clippingPlanes: planes,
  });
}

function initCutScene() {
  if (cut.cap) return;
  cut.backMat = new THREE.MeshBasicMaterial({
    side: THREE.BackSide,
    colorWrite: false,
    depthWrite: false,
    depthTest: false,
    stencilWrite: true,
    stencilRef: 0,
    stencilFunc: THREE.AlwaysStencilFunc,
    stencilFail: THREE.IncrementWrapStencilOp,
    stencilZFail: THREE.IncrementWrapStencilOp,
    stencilZPass: THREE.IncrementWrapStencilOp,
    clippingPlanes: [cut.plane],
  });
  cut.frontMat = new THREE.MeshBasicMaterial({
    side: THREE.FrontSide,
    colorWrite: false,
    depthWrite: false,
    depthTest: false,
    stencilWrite: true,
    stencilRef: 0,
    stencilFunc: THREE.AlwaysStencilFunc,
    stencilFail: THREE.DecrementWrapStencilOp,
    stencilZFail: THREE.DecrementWrapStencilOp,
    stencilZPass: THREE.DecrementWrapStencilOp,
    clippingPlanes: [cut.plane],
  });
  cut.capMat = new THREE.MeshStandardMaterial({
    color: 0xe58a3c,
    roughness: 0.65,
    metalness: 0.05,
    side: THREE.DoubleSide,
    stencilWrite: true,
    stencilRef: 0,
    stencilFunc: THREE.NotEqualStencilFunc,
    stencilFail: THREE.KeepStencilOp,
    stencilZFail: THREE.KeepStencilOp,
    stencilZPass: THREE.KeepStencilOp,
    polygonOffset: true,
    polygonOffsetFactor: -1,
    polygonOffsetUnits: -1,
  });
  cut.cap = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), cut.capMat);
  cut.cap.renderOrder = 3;
  cut.cap.frustumCulled = false;
  cut.cap.visible = false;
  scene.add(cut.cap);
}

function ensureCutMeshes(md) {
  if (md.cutBack) return;
  initCutScene();
  md.cutBack = new THREE.Mesh(md.mesh.geometry, cut.backMat);
  md.cutBack.position.copy(md.mesh.position);
  md.cutBack.renderOrder = 1;
  md.cutBack.visible = false;
  md.cutFront = new THREE.Mesh(md.mesh.geometry, cut.frontMat);
  md.cutFront.position.copy(md.mesh.position);
  md.cutFront.renderOrder = 2;
  md.cutFront.visible = false;
  md.root.add(md.cutBack, md.cutFront);
}

function ensureXrayOverlays(md) {
  if (!md.xrayRim) {
    md.xrayRim = new THREE.Mesh(md.mesh.geometry, makeXrayRimMat([]));
    md.xrayRim.position.copy(md.mesh.position);
    md.xrayRim.renderOrder = 4;
    md.xrayRim.visible = false;
    md.root.add(md.xrayRim);
  }
  if (!md.xrayEdges && md.n <= XRAY_EDGES_MAX_FACES) {
    const egeo = new THREE.EdgesGeometry(md.mesh.geometry, 30);
    const emat = new THREE.LineBasicMaterial({ color: 0xdbeafe, transparent: true, opacity: 0.28, depthWrite: false });
    md.xrayEdges = new THREE.LineSegments(egeo, emat);
    md.xrayEdges.position.copy(md.mesh.position);
    md.xrayEdges.renderOrder = 4;
    md.xrayEdges.visible = false;
    md.root.add(md.xrayEdges);
  }
}

function syncToolButtons() {
  const spinOn = !!(controls && controls.autoRotate);
  $('tSpin').classList.toggle('on', spinOn);
  $('tMeasure').classList.toggle('on', measure.on);
  $('tCut').classList.toggle('on', cut.on);
  $('tXray').classList.toggle('on', xray.on);
  $('tMore').classList.toggle('on', spinOn || measure.on || cut.on || xray.on);
  const hideChips = !!openPane && !isSideDrawer();
  const showCutChip = cut.on && openPane !== 'cut' && !hideChips;
  const showXrayChip = xray.on && !hideChips;
  $('chipCut').hidden = !showCutChip;
  $('chipXray').hidden = !showXrayChip;
  $('vchips').hidden = !showCutChip && !showXrayChip;
}

function cutBounds(md) {
  const s = scaledSize(md);
  const rx = md.root.position.x;
  if (cut.axis === 'x') return { lo: rx - s.x / 2, hi: rx + s.x / 2, len: Math.max(s.x, 1e-4) };
  if (cut.axis === 'y') return { lo: -s.y / 2, hi: s.y / 2, len: Math.max(s.y, 1e-4) };
  return { lo: 0, hi: s.z, len: Math.max(s.z, 1e-4) };
}

function updateCut() {
  for (const md of models) {
    for (const m of md.mesh.material) m.clippingPlanes = [];
    if (md.cutBack) md.cutBack.visible = false;
    if (md.cutFront) md.cutFront.visible = false;
    if (md.xrayRim) md.xrayRim.material.clippingPlanes = [];
    if (md.xrayEdges) md.xrayEdges.material.clippingPlanes = [];
  }
  if (cut.cap) cut.cap.visible = false;
  if (!cut.on || !models[active]) {
    syncToolButtons();
    return;
  }
  const md = models[active];
  ensureCutMeshes(md);
  const { lo, len } = cutBounds(md);
  const posMm = cut.frac * len;
  const val = lo + posMm;
  const sign = cut.flip ? 1 : -1;
  cut.plane.normal.set(cut.axis === 'x' ? sign : 0, cut.axis === 'y' ? sign : 0, cut.axis === 'z' ? sign : 0);
  cut.plane.constant = -sign * val;

  const planes = [cut.plane];
  for (const m of md.mesh.material) m.clippingPlanes = planes;
  if (md.xrayRim) md.xrayRim.material.clippingPlanes = planes;
  if (md.xrayEdges) md.xrayEdges.material.clippingPlanes = planes;
  md.cutBack.visible = true;
  md.cutFront.visible = true;

  const s = scaledSize(md);
  const span = Math.max(s.x, s.y, s.z) * 2.2;
  cut.cap.position.set(md.root.position.x, 0, s.z / 2);
  cut.cap.position[cut.axis] = val;
  cut.cap.rotation.set(cut.axis === 'y' ? Math.PI / 2 : 0, cut.axis === 'x' ? Math.PI / 2 : 0, 0);
  cut.cap.scale.set(span, span, 1);
  cut.capMat.transparent = xray.on;
  cut.capMat.opacity = xray.on ? 0.55 : 1.0;
  cut.capMat.depthWrite = !xray.on;
  cut.capMat.depthTest = !xray.on;
  cut.capMat.needsUpdate = true;
  cut.cap.visible = true;

  for (const a of CUT_AXES) $('cut' + a.toUpperCase()).classList.toggle('on', cut.axis === a);
  $('cutFlip').classList.toggle('on', cut.flip);
  $('cutFlip').setAttribute('aria-pressed', String(cut.flip));
  if (document.activeElement !== $('cutRange')) $('cutRange').value = Math.round(cut.frac * 1000);
  const posStr = `${mm(posMm)} / ${mm(len)} mm`;
  $('cutPos').textContent = posStr;
  $('chipCut').textContent = `Cut ${cut.axis.toUpperCase()} · ${mm(posMm)} mm`;
  syncToolButtons();
}

function setCut(on, opts = {}) {
  if (opts.axis) cut.axis = opts.axis;
  if (opts.frac !== undefined) cut.frac = Math.max(0, Math.min(1, opts.frac));
  if (opts.flip !== undefined) cut.flip = !!opts.flip;
  cut.on = !!on && !!models.length;
  if (measure.a) measureReset();
  updateCut();
  if (!cut.on && openPane === 'cut') openPanel(null);
}

function cycleCut() {
  if (!models.length) return;
  if (!cut.on) {
    setCut(true, { axis: 'x', frac: 0.5, flip: false });
    if (openPane !== 'cut') openPanel('cut');
    return;
  }
  const next = CUT_AXES[(CUT_AXES.indexOf(cut.axis) + 1) % CUT_AXES.length];
  setCut(true, { axis: next });
  if (openPane !== 'cut') openPanel('cut');
}

function updateXray() {
  for (const md of models) {
    const on = xray.on && md === models[active];
    for (const mat of md.mesh.material) {
      mat.transparent = on;
      mat.opacity = on ? 0.22 : 1.0;
      mat.depthWrite = !on;
      mat.needsUpdate = true;
    }
    if (on) {
      ensureXrayOverlays(md);
      md.xrayRim.visible = true;
      if (md.xrayEdges) md.xrayEdges.visible = true;
    } else {
      if (md.xrayRim) md.xrayRim.visible = false;
      if (md.xrayEdges) md.xrayEdges.visible = false;
    }
  }
  if (cut.on) updateCut();
  else syncToolButtons();
}

function setXray(on) {
  xray.on = !!on && !!models.length;
  updateXray();
}

function setKeysOpen(open) {
  $('vkeys').hidden = !open;
}

function setCameraView(n) {
  const v = CAMERA_VIEWS[n];
  if (!v || !models.length) return;
  setSpin(false);
  frameAll(false, v[1]);
  toast(`${v[0]} view`, 1100);
}

function resetView() {
  if (!models.length) return;
  setSpin(false);
  setMeasure(false);
  setCut(false);
  setXray(false);
  frameAll(false, openView?.dir);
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
  if (k === 's') { e.preventDefault(); if (controls) setSpin(!controls.autoRotate); return true; }
  if (k === 'r') { e.preventDefault(); resetView(); return true; }
  if (k === 'f') { e.preventDefault(); if (models.length) frameAll(true); return true; }
  if (k >= '1' && k <= '7') { e.preventDefault(); setCameraView(Number(k)); return true; }
  return false;
}

// ------------------------------------------------------------------ WebGL scene & responsive framing
function initGL() {
  if (renderer) return;
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, stencil: true });
  renderer.localClippingEnabled = true;
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
  camera.up.set(0, 0, 1);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x3a3f47, 1.6));
  const light = new THREE.DirectionalLight(0xffffff, 1.6);
  camera.add(light);
  light.position.set(-0.6, 1, 0.4);
  const fill = new THREE.DirectionalLight(0xffffff, 0.45);
  fill.position.set(1, -1, 2);
  scene.add(fill);
  scene.add(camera);
  controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.rotateSpeed = 0.9;
  controls.autoRotateSpeed = 2.5;
  controls.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN };
  controls.addEventListener('start', () => { if (controls.autoRotate) setSpin(false); });
  window.addEventListener('resize', resize);
}

const isSideDrawer = () => window.innerWidth >= 900;

function hiddenTop() {
  if (!canvas.clientHeight) return 0;
  const top = canvas.getBoundingClientRect().top;
  let cut = 0;
  for (const id of ['vtop', 'vpills']) {
    const el = $(id);
    if (el && !el.hidden) cut = Math.max(cut, el.getBoundingClientRect().bottom - top);
  }
  return Math.max(0, cut);
}

function hiddenBelow() {
  if (!canvas.clientHeight) return 0;
  const bottom = canvas.getBoundingClientRect().bottom;
  let cut = 0;
  const tools = $('vtools');
  if (tools && !tools.hidden) cut = Math.max(cut, bottom - tools.getBoundingClientRect().top);
  const p = $('panel');
  if (p && !p.hidden && !isSideDrawer()) cut = Math.max(cut, bottom - p.getBoundingClientRect().top);
  return Math.max(0, cut);
}

function hiddenRight() {
  const p = $('panel');
  if (p.hidden || !isSideDrawer() || !canvas.clientWidth) return 0;
  return Math.max(0, canvas.getBoundingClientRect().right - p.getBoundingClientRect().left);
}

function applyViewOffset(w, h) {
  const cutT = hiddenTop();
  const cutB = hiddenBelow();
  const cutR = hiddenRight();
  const offX = cutR / 2;
  const offY = (cutB - cutT) / 2;
  if (offX || offY) camera.setViewOffset(w, h, offX, offY, w, h);
  else camera.clearViewOffset();
  return {
    freeH: Math.max(0.3, (h - cutT - cutB) / h),
    freeW: Math.max(0.35, (w - cutR) / w),
  };
}

export function resize() {
  if (!renderer) return;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  applyViewOffset(w, h);
  camera.updateProjectionMatrix();
}

function loop() {
  if (!running) return;
  controls.update();
  syncGridFade();
  renderer.render(scene, camera);
  if (measure.a && measure.b) placeMeasureLabel();
  requestAnimationFrame(loop);
}

function setSpin(on) {
  if (controls) controls.autoRotate = on;
  syncToolButtons();
}

function setMenuOpen(open) {
  $('vmenu').hidden = !open;
  $('tMore').setAttribute('aria-expanded', String(open));
}

// ------------------------------------------------------------------ Mesh binary decode & fetch
function decode(buf) {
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

async function fetchWithProgress(url, token) {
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
  const chunks = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (token !== loadToken) { reader.cancel(); return null; }
    chunks.push(value);
    got += value.length;
    if (len) $('vbar').firstChild.style.width = (100 * got / len).toFixed(0) + '%';
    $('vmsg').textContent = len ? `Loading… ${fmtSize(got)} of ${fmtSize(len)}` : `Loading… ${fmtSize(got)}`;
  }
  const out = new Uint8Array(got);
  let o = 0;
  for (const c of chunks) { out.set(c, o); o += c.length; }
  return out.buffer;
}

async function loadModel(path, token, draftKey = '') {
  $('vload').hidden = false;
  $('vbar').hidden = false;
  $('vloadAct').hidden = true;
  $('vloadAct').innerHTML = '';
  $('vbar').firstChild.style.width = '0';
  $('vmsg').textContent = 'Preparing…';
  const url = draftKey
    ? ('/api/nameplate/mesh?key=' + enc(draftKey))
    : ('/mesh?r=2&path=' + enc(path));
  const buf = await fetchWithProgress(url, token);
  if (!buf || token !== loadToken) return null;
  $('vmsg').textContent = 'Building 3D view…';
  await new Promise((r) => setTimeout(r, 0));
  const m = decode(buf);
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
    name: draftKey ? (path || 'Nameplate.3mf') : baseName(path),
    root,
    mesh,
    groups: m.groups,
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
    else if (lastSingle) model.colours.set(model.groups[0].slot, lastSingle);
  }
  return model;
}

function disposeModel(md) {
  scene.remove(md.root);
  if (md.xrayEdges) {
    md.xrayEdges.geometry.dispose();
    md.xrayEdges.material.dispose();
  }
  if (md.xrayRim) md.xrayRim.material.dispose();
  md.mesh.geometry.dispose();
  for (const m of md.mesh.material) m.dispose();
}

function disposeTree(o) {
  o.traverse((n) => {
    if (n.geometry) n.geometry.dispose();
    for (const m of [].concat(n.material || [])) { if (m.map) m.map.dispose(); m.dispose(); }
  });
}

function applyQueueItem(md, qi) {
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

function setDraftChrome(isDraft) {
  for (const id of ['tStar', 'tRefs', 'tAR', 'tQueue', 'tTags', 'tCredit', 'vtags']) {
    const el = $(id);
    if (el) el.hidden = isDraft;
  }
  if (isDraft) {
    for (const id of ['vdlAll', 'tOrig', 'tAddVer', 'tMove', 'tDelete', 'tDeleteNext', 'tOutcome', 'convertBtn', 'vprev', 'vnext', 'vcredit']) {
      const el = $(id);
      if (el) el.hidden = true;
    }
    $('vtags').innerHTML = '';
    if (openPane === 'refs' || openPane === 'queue') openPanel(null);
  }
}

// ------------------------------------------------------------------ Open / close viewer
export async function openViewer(path, opts = {}) {
  initGL();
  $('viewer').hidden = false;
  resize();
  if (!running) { running = true; loop(); }
  const draftKey = opts.draft || '';
  const isDraft = !!draftKey;
  if (models[0] && (isDraft ? models[0].draft === draftKey : (!models[0].draft && models[0].path === path)) && !opts.queueItem) return;
  draftClose = isDraft ? (typeof opts.onClose === 'function' ? opts.onClose : true) : null;
  openView = OPEN_VIEWS[opts.view] || null;
  pendingQueueItem = isDraft ? null : (opts.queueItem || null);
  const qLoad = !isDraft && !pendingQueueItem && !state.queueData ? loadQueue() : null;
  const token = ++loadToken;
  setCut(false);
  setXray(false);
  setKeysOpen(false);
  for (const md of models) disposeModel(md);
  models = [];
  active = 0;
  $('vpills').hidden = true;
  setDraftChrome(isDraft);
  const displayName = isDraft ? (path || 'Nameplate.3mf') : baseName(path);
  const dlName = isDraft ? (/\.3mf$/i.test(displayName) ? displayName : displayName + '.3mf') : displayName;
  $('vtitle').textContent = displayName;
  $('vdl').href = isDraft
    ? ('/api/nameplate/draft?key=' + enc(draftKey) + '&name=' + enc(dlName))
    : ('/raw?path=' + enc(path));
  $('vdl').setAttribute('download', dlName);
  $('vdlAll').hidden = true;
  $('tAddVer').hidden = true;
  $('tDelete').hidden = $('tDeleteNext').hidden = true;
  $('tMove').hidden = isDraft || !canMove(path);
  unloadedPath = '';
  if (!isDraft) {
    $('vdlAll').href = '/api/bundle?path=' + enc(path);
    const job = ((state.queueData && state.queueData.items) || []).find((it) => it.path === path && it.source);
    $('tOrig').hidden = !job;
    if (job) $('tOrig').href = srcHash(job.source);
    updatePrevNext(path);
    remember(path);
  } else {
    $('tOrig').hidden = true;
  }
  $('vinfo').textContent = '';

  let md;
  try {
    md = await loadModel(path, token, draftKey);
  } catch (e) {
    const gone = e.code === 'not_found' || /not found/i.test(e.message);
    if (!isDraft && gone) forget(path);
    if (token === loadToken) {
      $('vbar').hidden = true;
      $('vmsg').textContent = !isDraft && gone
        ? 'This file is not there any more. It may have been moved or renamed.'
        : 'Could not load this model: ' + e.message;
      const act = $('vloadAct');
      act.innerHTML = '';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'mini sendb';
      retry.textContent = 'Try again';
      retry.onclick = () => openViewer(path, opts);
      const backBtn = document.createElement('button');
      backBtn.type = 'button';
      backBtn.className = 'mini';
      backBtn.textContent = 'Go back';
      backBtn.onclick = () => $('vclose').click();
      act.append(retry, backBtn);
      act.hidden = false;
      if (!isDraft) offerDelete(path, token);
    }
    return;
  }
  if (qLoad) await qLoad;
  if (!md || token !== loadToken) return;
  if (!isDraft) {
    if (!pendingQueueItem) {
      pendingQueueItem = ((state.queueData && state.queueData.items) || [])
        .find((i) => i.path === path && i.status !== 'printed') || null;
    }
    if (pendingQueueItem) {
      applyQueueItem(md, pendingQueueItem);
    } else {
      $('qnote').value = '';
      $('qcopies').value = 1;
    }
  }
  models = [md];
  scene.add(md.root);
  applyColours(md);
  layout(true, openView);
  if (openView && openView.note) toast(openView.note, 2600);
  $('vload').hidden = true;
  refreshPanels();
  measureReset();
  if (!isDraft) updateStar(md.path);
  arHide();

  if (!isDraft) {
    const sib = siblings();
    const si = sib.indexOf(path);
    if (si >= 0 && sib[si + 1]) {
      setTimeout(() => { if (models[0] && models[0].path === path) prefetchMesh(sib[si + 1]); }, 1500);
    }
  }
}

export function closeViewer() {
  if ($('viewer').hidden) return;
  $('viewer').hidden = true;
  running = false;
  loadToken++;
  draftClose = null;
  openView = null;
  setDraftChrome(false);
  setSpin(false);
  setCut(false);
  setXray(false);
  setKeysOpen(false);
  openPanel(null);
  for (const md of models) disposeModel(md);
  models = [];
  pendingQueueItem = null;
  $('vpills').hidden = true;
  setMenuOpen(false);
  setMeasure(false);
  arHide();
}

// ------------------------------------------------------------------ Layout, bed, references
function scaledSize(md) { return md.size.clone().multiplyScalar(md.scale / 100); }

function layout(reframe, view) {
  if (!models.length) return;
  if (measure.a) measureReset();
  arPrefetch();
  const sizes = models.map(scaledSize);
  const maxDim = Math.max(...sizes.map((s) => Math.max(s.x, s.y, s.z)));
  const gap = Math.max(8, maxDim * 0.12);
  let x = 0;
  models.forEach((md, i) => {
    const s = sizes[i];
    if (i > 0) x += sizes[i - 1].x / 2 + gap + s.x / 2;
    md.root.scale.setScalar(md.scale / 100);
    md.root.position.set(x, 0, 0);
  });

  if (refObj) { scene.remove(refObj); disposeTree(refObj); refObj = null; }
  if (refKey !== 'none') {
    refObj = makeRef(refKey);
    const rb = new THREE.Box3().setFromObject(refObj);
    const rs = new THREE.Vector3();
    rb.getSize(rs);
    refObj.position.x = -(sizes[0].x / 2 + gap + rs.x / 2);
    scene.add(refObj);
  }

  const all = new THREE.Box3();
  for (const md of models) all.expandByObject(md.root);
  if (refObj) all.expandByObject(refObj);
  const ext = Math.max(all.max.x - all.min.x, all.max.y - all.min.y) * 1.3 + 20;
  const step = ext > 2000 ? 100 : 10;
  const cells = Math.max(2, Math.ceil(ext / step));
  if (plate) { scene.remove(plate); disposeTree(plate); }
  plate = new THREE.GridHelper(cells * step, cells, 0x5c6472, 0x303642);
  plate.rotation.x = Math.PI / 2;
  // A hair under the lowest thing on the bed: a model with features level with the bed (flush letters) would
  // otherwise z-fight with the grid lines across them.
  plate.position.set((all.min.x + all.max.x) / 2, (all.min.y + all.max.y) / 2, all.min.z - Math.max(0.05, maxDim / 200));
  for (const m of [].concat(plate.material)) m.transparent = true;
  gridBelow = null;
  plate.visible = !openView?.noGrid && $('tGrid').classList.contains('on');
  scene.add(plate);

  if (bedBox) { scene.remove(bedBox); disposeTree(bedBox); }
  const a = models[active];
  const as = sizes[active];
  const [bx, by, bz] = bed();
  const flat = (as.x <= bx && as.y <= by) || (as.x <= by && as.y <= bx);      // as it lies, or turned a quarter
  const fits = flat && as.z <= bz;
  const bedText = bx === by && by === bz ? `${bx} mm` : `${bx} × ${by} × ${bz} mm`;
  bedBox = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.BoxGeometry(bx, by, bz)),
    new THREE.LineBasicMaterial({ color: fits ? 0x5bc47c : 0xe4605a, transparent: true, opacity: 0.85 }),
  );
  bedBox.position.set(a.root.position.x, 0, bz / 2);
  bedBox.visible = $('tBed').classList.contains('on');
  scene.add(bedBox);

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

// Seen from under the bed, the grid lies right on top of anything level with the bed (flush letters), so it
// fades back when the camera is down there.
function syncGridFade() {
  if (!plate) return;
  const below = camera.position.z < plate.position.z;
  if (below === gridBelow) return;
  gridBelow = below;
  for (const m of [].concat(plate.material)) m.opacity = below ? 0.25 : 1;
}

function frameAll(keepDir, customDir) {
  const box = new THREE.Box3();
  for (const md of models) box.expandByObject(md.root);
  if (refObj) box.expandByObject(refObj);
  if (bedBox && bedBox.visible) box.expandByObject(bedBox);
  const size = new THREE.Vector3();
  const centre = new THREE.Vector3();
  box.getSize(size);
  box.getCenter(centre);
  const half = size.clone().multiplyScalar(0.5);
  if (half.lengthSq() === 0) half.set(1, 1, 1);

  let dir = customDir
    ? new THREE.Vector3(...customDir).normalize()
    : new THREE.Vector3(-0.55, -1, 0.55).normalize();
  if (keepDir && !customDir) {
    const d = camera.position.clone().sub(controls.target);
    if (d.lengthSq() > 0) dir = d.normalize();
  }
  const right = new THREE.Vector3().crossVectors(camera.up, dir);
  if (right.lengthSq() < 1e-6) right.set(1, 0, 0);
  else right.normalize();
  const up = new THREE.Vector3().crossVectors(dir, right).normalize();

  const h = canvas.clientHeight || 1;
  const w = canvas.clientWidth || 1;
  const { freeH, freeW } = applyViewOffset(w, h);
  const fill = 0.82;
  const tanV = Math.tan(camera.fov * Math.PI / 360);
  const maxTanY = tanV * freeH * fill;
  const maxTanX = tanV * camera.aspect * freeW * fill;

  let dist = 0;
  for (const sx of [-1, 1]) {
    for (const sy of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const vx = sx * half.x;
        const vy = sy * half.y;
        const vz = sz * half.z;
        const cx = vx * right.x + vy * right.y + vz * right.z;
        const cy = vx * up.x + vy * up.y + vz * up.z;
        const cz = vx * dir.x + vy * dir.y + vz * dir.z;
        dist = Math.max(dist, cz + Math.abs(cx) / maxTanX, cz + Math.abs(cy) / maxTanY);
      }
    }
  }
  dist = Math.max(dist, 1);

  camera.position.copy(centre).addScaledVector(dir, dist);
  camera.near = dist / 500;
  camera.far = dist * 50;
  camera.updateProjectionMatrix();
  controls.target.copy(centre);
  controls.update();
}

const REFS = {
  none: { label: 'Nothing' },
  mini: { label: '28 mm mini', note: 'Heroic-scale figure on a 32 mm base, about 38 mm tall.' },
  quarter: { label: 'US quarter', note: '24.3 mm coin, standing on edge.' },
  aa: { label: 'AA battery', note: '14.5 × 50.5 mm.' },
  card: { label: 'Credit card', note: '85.6 × 54 mm, standing up.' },
  can: { label: 'Soda can', note: '66 × 122 mm.' },
  person: { label: 'Person', note: '175 cm tall.' },
};

function makeRef(key) {
  const g = new THREE.Group();
  const mat = (hex, rough = 0.6, metal = 0) => new THREE.MeshStandardMaterial({ color: hex, roughness: rough, metalness: metal });
  const up = (geo) => { geo.rotateX(Math.PI / 2); return geo; };
  const add = (geo, m, z) => { const o = new THREE.Mesh(geo, m); o.position.z = z; g.add(o); return o; };
  if (key === 'mini') {
    const m = mat(0x9fb6cf);
    add(up(new THREE.CylinderGeometry(15, 16, 3.5, 48)), mat(0x2b2f36), 1.75);
    add(up(new THREE.CapsuleGeometry(5.2, 16, 6, 16)), m, 3.5 + 13.2);
    add(new THREE.SphereGeometry(4, 24, 16), m, 34);
  } else if (key === 'quarter') {
    add(new THREE.CylinderGeometry(12.13, 12.13, 1.75, 48), mat(0xc9ccd1, 0.35, 0.8), 12.13);
  } else if (key === 'aa') {
    add(up(new THREE.CylinderGeometry(7.25, 7.25, 47, 32)), mat(0x2a6bc9, 0.4), 23.5);
    add(up(new THREE.CylinderGeometry(2.75, 2.75, 3.5, 24)), mat(0xc9ccd1, 0.3, 0.8), 48.75);
  } else if (key === 'card') {
    add(new THREE.BoxGeometry(85.6, 0.76, 53.98), mat(0x3f6fb5, 0.45), 26.99);
  } else if (key === 'can') {
    add(up(new THREE.CylinderGeometry(33, 33, 122, 48)), mat(0xc0392b, 0.35, 0.4), 61);
  } else if (key === 'person') {
    const m = mat(0x9fb6cf);
    add(up(new THREE.CapsuleGeometry(170, 1180, 8, 24)), m, 760);
    add(new THREE.SphereGeometry(110, 24, 16), m, 1640);
  }
  return g;
}

function updateInfo() {
  const md = models[active];
  if (!md) return;
  const s = scaledSize(md);
  const sc = md.scale !== 100 ? ` at ${md.scale} %` : '';
  $('vinfo').textContent = `${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm${sc}`;
  $('dims').textContent = `${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm`;
  if (document.activeElement !== $('heightNum')) $('heightNum').value = mm(s.z);
  if (document.activeElement !== $('scaleNum')) $('scaleNum').value = md.scale;
  $('scale').value = Math.min(400, md.scale);
  renderPills();
}

// ------------------------------------------------------------------ Colours per filament
function spoolFor(hex) {
  const list = ((state.filaments && state.filaments.filaments) || []).filter(usable);
  let best = null;
  let d = 1e9;
  for (const f of list) { const dd = hexDist(f.hex, hex); if (dd < d) { d = dd; best = f; } }
  return best && d < 60 ? best : null;
}

function fileOpt(g) {
  const f = g.hex ? spoolFor(g.hex) : null;
  return { colour: f ? f.colour : 'file colour', hex: g.hex, finish: 'plain', file: true, spool: f };
}

function slotLabel(md, g, i) {
  if (!md.painted) return 'Model';
  const c = md.colours.get(g.slot) || (g.hex ? fileOpt(g) : null);
  const nm = c && c.colour !== 'file colour' ? c.colour : '';
  return (g.slot ? `${g.slot}` : `Part ${i + 1}`) + (nm ? ` · ${nm}` : (g.slot ? ` · Filament ${g.slot}` : ''));
}

function effective(md, g) {
  const c = md.colours.get(g.slot);
  if (c) return c;
  if (g.hex) return fileOpt(g);
  return DEFAULT_COLOUR;
}

function applyColours(md) {
  const geo = md.mesh.geometry;
  md.groups.forEach((g, i) => {
    const opt = effective(md, g);
    const mat = md.mesh.material[i];
    const finish = (opt.finish || '').toLowerCase();
    mat.roughness = finish.includes('matte') ? 0.95 : finish.includes('silk') ? 0.3 : 0.6;
    mat.metalness = finish.includes('silk') ? 0.35 : finish.includes('matte') ? 0 : 0.05;
    if (opt.hex === 'rainbow') {
      if (!geo.attributes.color) geo.setAttribute('color', new THREE.BufferAttribute(new Float32Array(geo.attributes.position.count * 3), 3));
      const pos = geo.attributes.position.array;
      const col = geo.attributes.color.array;
      const bb = geo.boundingBox;
      const h = (bb.max.z - bb.min.z) || 1;
      const c = new THREE.Color();
      for (let v = g.start * 3; v < (g.start + g.count) * 3; v++) {
        c.setHSL(((pos[v * 3 + 2] - bb.min.z) / h * 0.85) % 1, 0.75, 0.5, THREE.SRGBColorSpace);
        col[v * 3] = c.r;
        col[v * 3 + 1] = c.g;
        col[v * 3 + 2] = c.b;
      }
      geo.attributes.color.needsUpdate = true;
      mat.vertexColors = true;
      mat.color.setHex(0xffffff);
    } else {
      mat.vertexColors = false;
      mat.color.setStyle(opt.hex);
    }
    const isXray = xray.on && md === models[active];
    mat.transparent = isXray;
    mat.opacity = isXray ? 0.22 : 1.0;
    mat.depthWrite = !isXray;
    mat.clippingPlanes = cut.on && md === models[active] ? [cut.plane] : [];
    mat.needsUpdate = true;
  });
  const first = effective(md, md.groups[0]);
  $('swatch').style.background = md.groups.length > 1
    ? 'conic-gradient(' + md.groups.slice(0, 6).map((g, i, a) => `${effective(md, g).hex === 'rainbow' ? '#e93' : effective(md, g).hex} ${i / a.length * 100}% ${(i + 1) / a.length * 100}%`).join(',') + ')'
    : swatchBg(first.hex);
}

function chip(opt, label, onpick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'chip';
  b._opt = opt;
  const s = document.createElement('i');
  s.style.background = swatchBg(opt.hex);
  const t = document.createElement('span');
  t.textContent = label;
  b.append(s, t);
  b.onclick = () => onpick(opt);
  return b;
}

const sameOpt = (a, b) => a && b && (a.hex || '').toLowerCase() === (b.hex || '').toLowerCase() && (a.brand || '') === (b.brand || '') && (a.finish || '') === (b.finish || '') && !!a.file === !!b.file;

async function buildColourPane() {
  const bt = ++colourBuild;
  const md = models[active];
  if (!md) return;
  if (selSlotIdx >= md.groups.length) selSlotIdx = 0;
  const tabs = $('slotTabs');
  tabs.innerHTML = '';
  if (md.groups.length > 1) {
    md.groups.forEach((g, i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab' + (i === selSlotIdx ? ' on' : '');
      const s = document.createElement('i');
      s.style.background = swatchBg(effective(md, g).hex);
      b.append(s, document.createTextNode(slotLabel(md, g, i)));
      b.onclick = () => { selSlotIdx = i; buildColourPane(); };
      tabs.append(b);
    });
    const reset = document.createElement('button');
    reset.type = 'button';
    reset.className = 'tab';
    reset.textContent = 'File colours';
    reset.onclick = () => { md.colours.clear(); applyColours(md); buildColourPane(); };
    tabs.append(reset);
  }
  const g = md.groups[selSlotIdx];
  const cur = effective(md, g);
  $('cname').textContent = (md.groups.length > 1 ? slotLabel(md, g, selSlotIdx) + ': ' : '')
    + [cur.colour, cur.finish, cur.brand].filter(Boolean).join(' · ');

  const pick = (opt) => {
    if (opt.file) md.colours.delete(g.slot);
    else md.colours.set(g.slot, opt);
    if (!md.painted) lastSingle = opt.file ? null : opt;
    applyColours(md);
    buildColourPane();
  };

  const data = await loadFilaments();
  if (bt !== colourBuild) return;
  const row = $('crow');
  row.innerHTML = '';
  if (g.hex) row.append(chip(fileOpt(g), 'File', pick));
  const list = (data.filaments || []).filter(usable);
  const heads = (data.printer && data.printer.heads) || [];
  const grp = (t) => { const d = document.createElement('div'); d.className = 'cgrp'; d.textContent = t; row.append(d); };
  for (const [k, fs] of groupBy(list)) {
    grp(k);
    for (const f of fs) row.append(chip(f, f.colour, pick));
  }
  if (heads.length) {
    grp('In printer');
    for (const h of heads) {
      const f = headName(h, list);
      row.append(chip(f, `${h.head} · ${f.matched ? f.colour : 'loaded'}`, pick));
    }
  }
  if (!list.length) {
    row.append(chip(DEFAULT_COLOUR, 'Grey', pick));
    const hint = document.createElement('a');
    hint.className = 'chint';
    hint.href = '#f';
    hint.textContent = 'Add your spools under Filaments to try this model in colours you own.';
    row.append(hint);
  }
  for (const el of row.querySelectorAll('.chip')) el.classList.toggle('on', sameOpt(el._opt, cur));
  const on = row.querySelector('.chip.on');
  if (on) row.scrollLeft = on.offsetLeft - row.clientWidth / 2 + on.offsetWidth / 2;
}

// ------------------------------------------------------------------ Panels & Reference Photos
const PANES = {
  colour: ['pColour', 'tColour'],
  size: ['pSize', 'tSize'],
  cut: ['pCut', null],
  refs: ['pRefs', 'tRefs'],
  queue: ['pQueue', 'tQueue'],
};

export function openPanel(name) {
  if (models[active] && models[active].draft && (name === 'refs' || name === 'queue')) return;
  openPane = openPane === name ? null : name;
  if (openPane) arHide();      // the AR sheet sits where the panel opens
  for (const [k, [pane, btn]] of Object.entries(PANES)) {
    $(pane).hidden = k !== openPane;
    if (btn) {
      $(btn).classList.toggle('on', k === openPane);
      $(btn).setAttribute('aria-expanded', String(k === openPane));
    }
  }
  $('panel').hidden = !openPane;
  $('vinfo').hidden = !!openPane && !isSideDrawer();
  syncToolButtons();
  refreshPanels();
  resize();
  if (models.length) frameAll(true);
}

function refreshPanels() {
  if (openPane === 'colour') buildColourPane();
  if (openPane === 'size') buildSizePane();
  if (openPane === 'cut') updateCut();
  if (openPane === 'queue') buildQueuePane();
  if (openPane === 'refs') buildRefsPane();
  refsBadge();
}

async function loadRefs(md, fresh) {
  if (!fresh && state.refsCache.has(md.path)) return state.refsCache.get(md.path);
  let r = { dir: null, items: [], can_add: false };
  try {
    const res = await fetch('/api/refs?path=' + enc(md.path));
    const j = await res.json();
    if (!res.ok || !Array.isArray(j.items)) return r;
    r = j;
  } catch { return r; }
  state.refsCache.set(md.path, r);
  return r;
}

async function refsBadge() {
  const md = models[active];
  if (!md || md.draft) return;
  const r = await loadRefs(md);
  if (models[active] === md) {
    $('vtitle').textContent = baseName(md.path);
    $('vdl').href = '/raw?path=' + enc(md.path);
    $('vdl').setAttribute('download', baseName(md.path));
    $('vdlAll').href = '/api/bundle?path=' + enc(md.path);
    $('tRefs').textContent = photosLabel(md, r);
    $('vdlAll').hidden = !r.items.length;
    const ro = inSource(md.path);
    $('tAddVer').hidden = !r.can_add || ro;
    $('tDelete').hidden = $('tDeleteNext').hidden = !canDelete(md.path, r);
  }
}

const canDelete = (path, r) => r.can_add && !/\.(zip|7z|rar|tar|tgz|tar\.gz)\//i.test(path) && !inLib(path) && !inSource(path);

// A file that would not load can still be deleted; a missing one gets no can_add from the server.
async function offerDelete(path, token) {
  const r = await loadRefs({ path }, true);
  if (token !== loadToken || !canDelete(path, r)) return;
  unloadedPath = path;
  $('tDelete').hidden = $('tDeleteNext').hidden = false;
}

// Photos taken of this exact file when it was printed (the camera's and the user's own), newest print first.
function printPics(md) {
  const items = ((state.queueData && state.queueData.items) || []).filter((it) => it.path === md.path || it.source === md.path);
  return items.reverse().flatMap((it) => logPhotos(it));
}
const photosLabel = (md, r) => { const n = r.items.length + printPics(md).length; return n ? `Photos · ${n}` : 'Photos'; };

function buildPrintPics(md) {
  const box = $('printPics');
  box.innerHTML = '';
  const set = printPics(md);
  if (!set.length) return;
  const h = document.createElement('div');
  h.className = 'refs-h';
  h.textContent = `Photos of the print · ${set.length}`;
  const g = document.createElement('div');
  g.className = 'refs-row';
  for (const x of set) {
    const w = document.createElement('div');
    w.className = 'refit';
    const im = document.createElement('img');
    im.loading = 'lazy';
    im.src = x.p;
    im.alt = x.note || 'Photo of the print';
    im.title = [x.t, x.note].filter(Boolean).join(' · ');
    im.onclick = () => openPhoto(x.p, set);
    w.append(im);
    g.append(w);
  }
  box.append(h, g);
}

async function buildRefsPane(fresh) {
  const md = models[active];
  if (!md) return;
  const r = await loadRefs(md, fresh);
  if (models[active] !== md) return;
  buildPrintPics(md);
  const refSet = r.items.map((it) => ({ p: it.path, note: it.name }));
  $('tRefs').textContent = photosLabel(md, r);
  $('vdlAll').hidden = !r.items.length;
  $('refsHead').textContent = r.items.length ? 'Reference photos for this project' : 'No reference photos yet';
  const ro = inSource(md.path);
  const g = $('refsGrid');
  g.innerHTML = '';
  for (const it of r.items) {
    const w = document.createElement('div');
    w.className = 'refit';
    const im = document.createElement('img');
    im.loading = 'lazy';
    im.src = thumbUrl(it.path, it.v);
    im.alt = it.name;
    im.title = it.name;
    im.onclick = () => openPhoto(it.path, refSet);
    w.append(im);
    if (r.can_add && !ro) {
      const x = document.createElement('button');
      x.type = 'button';
      x.title = 'Remove this photo';
      x.setAttribute('aria-label', 'Remove this photo');
      x.append(svgIcon('close', 12));
      x.onclick = async () => {
        if (!await sure({
          title: 'Remove this photo?',
          text: `“${it.name}” is deleted from this project’s reference photos.`,
          ok: 'Remove',
          danger: true,
        })) return;
        try { await qpost('/api/refs?path=' + enc(md.path) + '&file=' + enc(it.path), null, 'DELETE'); }
        catch (e) { toast(e.message, 5000); }
        state.refsCache.clear();
        buildRefsPane(true);
      };
      w.append(x);
    }
    g.append(w);
  }
  $('refsAdd').hidden = !r.can_add || ro;
  $('refsHint').textContent = ro
    ? 'This folder is only read by Spooldog, so reference photos can’t be added here.'
    : !r.dir
      ? 'This file is not in a project folder yet, so photos can’t be attached to it.'
      : `Pictures of how it should look: box art or a painted example. Every version of this model shares them${askName() ? `, and Ask ${askName()} looks at them` : ''}. You can also drop or paste pictures here. Kept in ${r.dir}.`;
}

export async function addRefs(files) {
  const md = models[active];
  const pics = [...files].filter((f) => /^image\//.test(f.type) || /\.(jpe?g|png|webp|gif|heic)$/i.test(f.name));
  if (!md || !pics.length || inSource(md.path)) return;
  let done = 0;
  const failed = [];
  for (const f of pics) {
    toast(`Adding photo ${done + 1} of ${pics.length}…`, 60000);
    try {
      const r = await fetch('/api/refs?path=' + enc(md.path) + '&name=' + enc(f.name || 'pasted picture'), { method: 'POST', body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || 'not saved');
      done++;
    } catch (e) { failed.push(`${f.name}: ${e.message}`); }
  }
  toast(
    failed.length ? 'Not added: ' + failed.join('; ') : `Added ${done} reference photo${done === 1 ? '' : 's'}.`,
    failed.length ? 8000 : 3000,
  );
  state.refsCache.clear();
  if (models[active] === md) {
    if (openPane !== 'refs') openPanel('refs');
    else buildRefsPane(true);
  }
}

export async function addVersion(file) {
  const md = models[active];
  if (!md || !file || inSource(md.path)) return;
  try {
    const r = await uploadOne(file, (p) => toast(`Adding ${file.name}… ${Math.round(p * 100)} %`, 60000), md.path);
    if (state.current === parentOf(r.path)) hooks.showDir(state.current);
    toastAction(`Added ${r.name} to this project. It shares the project’s reference photos.`, 'Open it', () => go(viewHash(r.path)), 8000);
  } catch (e) { toast('Not added: ' + e.message, 8000); }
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
  const md = models[active];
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

function buildSizePane() {
  const q = $('quick');
  q.innerHTML = '';
  for (const v of [25, 50, 75, 100, 150, 200]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'mini' + (models[active] && models[active].scale === v ? ' on' : '');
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
    b.className = 'mini' + (k === refKey ? ' on' : '');
    b.textContent = v.label;
    b.title = v.note || '';
    b.onclick = () => { refKey = k; layout(true); buildSizePane(); if (v.note) toast(v.note); };
    r.append(b);
  }
  const cb = document.createElement('button');
  cb.type = 'button';
  cb.className = 'mini' + (models.length > 1 ? ' on' : '');
  cb.textContent = models.length > 1 ? 'Another model ✓' : 'Another model…';
  cb.onclick = () => { if (models.length) openPicker(); };
  r.append(cb);
  updateInfo();
}

function setScale(v, reframe) {
  const md = models[active];
  if (!md) return;
  md.scale = Math.round(Math.max(1, Math.min(2000, v)) * 10) / 10;
  layout(reframe);
  if (reframe) buildSizePane();
}

// ------------------------------------------------------------------ Compare & Picker
function renderPills() {
  const p = $('vpills');
  p.hidden = models.length < 2;
  if (models.length < 2) return;
  p.innerHTML = '';
  models.forEach((md, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'pill' + (i === active ? ' on' : '');
    const s = scaledSize(md);
    b.textContent = `${'AB'[i]}: ${stem(md.name || md.path)} · ${mm(s.z)} mm`;
    b.onclick = () => { active = i; selSlotIdx = 0; layout(false); refreshPanels(); if (!md.draft) updateStar(md.path); };
    p.append(b);
  });
  const x = document.createElement('button');
  x.type = 'button';
  x.className = 'pill x';
  x.textContent = '✕';
  x.title = 'Stop comparing';
  x.setAttribute('aria-label', 'Remove second model');
  x.onclick = () => {
    const b = models.pop();
    disposeModel(b);
    active = 0;
    layout(true);
    refreshPanels();
    if (models[0] && !models[0].draft) updateStar(models[0].path);
  };
  p.append(x);
}

async function addCompare(path) {
  $('picker').hidden = true;
  history.back();
  const token = loadToken;
  let md;
  try { md = await loadModel(path, token); }
  catch (e) { toast('Could not load: ' + e.message); $('vload').hidden = true; return; }
  if (!md || token !== loadToken) return;
  if (models[1]) disposeModel(models.pop());
  models.push(md);
  scene.add(md.root);
  applyColours(md);
  active = 1;
  layout(true);
  $('vload').hidden = true;
  refreshPanels();
  updateStar(md.path);
}

function pickerCard(path, v, sub) {
  return card({ thumb: thumbUrl(path, v), name: baseName(path), sub, icon: 'model', onclick: () => addCompare(path) });
}

function openPicker() {
  $('picker').hidden = false;
  $('pkq').value = '';
  history.pushState(null, '', location.hash);
  renderPickerHome();
  $('pkq').focus();
}

function renderPickerHome() {
  const body = $('pkBody');
  body.innerHTML = '';
  const here = models[0] ? models[0].path : '';
  const sib = (state.lastList && state.lastList.models ? state.lastList.models : []).filter((m) => m.path !== here);
  const s1 = section('In this folder', sib.map((m) => pickerCard(m.path, m.v, fmtSize(m.size))));
  if (s1) body.append(s1);
  let recent = [];
  try { recent = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((p) => p !== here && !sib.some((m) => m.path === p)); } catch { /* ignore */ }
  const s2 = section('Recently opened', recent.map((p) => pickerCard(p, '', parentOf(p))));
  if (s2) body.append(s2);
  if (!s1 && !s2) {
    body.append(emptyState({ icon: 'search', title: 'Compare models side by side', text: 'Search for another model to place next to this one.' }));
  }
}

// ------------------------------------------------------------------ Measure Tool
const measure = { on: false, a: null, b: null, objs: [] };
const ray = new THREE.Raycaster();

function measureReset() {
  for (const o of measure.objs) {
    if (scene) scene.remove(o);
    if (o.geometry) o.geometry.dispose();
  }
  measure.objs = [];
  measure.a = measure.b = null;
  $('mlabel').hidden = true;
}

function setMeasure(on) {
  measure.on = on;
  syncToolButtons();
  $('mhint').hidden = !on;
  if (on) {
    setSpin(false);
    $('mhint').textContent = 'Tap two points on the model to measure';
  } else measureReset();
}

function pickPoint(clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(
    new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1),
    camera,
  );
  const cutMd = cut.on ? models[active] : null;
  const targets = models.map((m) => m.mesh).concat(refObj ? [refObj] : []);
  const rawHits = ray.intersectObjects(targets, true);
  let best = null;
  const cutHits = [];
  for (const h of rawHits) {
    const isCut = cutMd && h.object === cutMd.mesh;
    if (isCut) {
      if (cut.plane.distanceToPoint(h.point) < -1e-4) continue;
      cutHits.push(h);
    }
    if (!best || h.distance < best.distance) best = h;
  }
  if (cutMd) {
    const capPt = new THREE.Vector3();
    if (ray.ray.intersectPlane(cut.plane, capPt)) {
      const capDist = ray.ray.origin.distanceTo(capPt);
      const rx = cutMd.root.position.x;
      const s = scaledSize(cutMd);
      const eps = 1e-2;
      const inBox = capPt.x >= rx - s.x / 2 - eps && capPt.x <= rx + s.x / 2 + eps
        && capPt.y >= -s.y / 2 - eps && capPt.y <= s.y / 2 + eps
        && capPt.z >= -eps && capPt.z <= s.z + eps;
      if (inBox && (!best || capDist < best.distance + 1e-3)) {
        let winding = 0;
        for (const h of cutHits) {
          if (h.distance <= capDist - 1e-4 || !h.face) continue;
          const d = h.face.normal.dot(ray.ray.direction);
          if (d > 1e-6) winding += 1;
          else if (d < -1e-6) winding -= 1;
        }
        if (winding !== 0) best = { distance: capDist, point: capPt };
      }
    }
  }
  return best;
}

function dot(p) {
  const r = Math.max(0.4, camera.position.distanceTo(p) / 160);
  const m = new THREE.Mesh(
    new THREE.SphereGeometry(r, 16, 12),
    new THREE.MeshBasicMaterial({ color: 0x22b573, depthTest: false }),
  );
  m.renderOrder = 10;
  m.position.copy(p);
  scene.add(m);
  measure.objs.push(m);
}

function placeMeasureLabel() {
  const mid = measure.a.clone().add(measure.b).multiplyScalar(0.5).project(camera);
  const r = canvas.getBoundingClientRect();
  const l = $('mlabel');
  l.style.left = ((mid.x + 1) / 2 * r.width) + 'px';
  l.style.top = ((1 - mid.y) / 2 * r.height) + 'px';
}

// ------------------------------------------------------------------ AR (Quick Look & Android Scene Viewer)
const canAR = (() => {
  const a = document.createElement('a');
  return !!(a.relList && a.relList.supports && a.relList.supports('ar'));
})();
const isAndroid = /Android/i.test(navigator.userAgent);
let arJob = null;
let arPrefetchT = 0;

function arColours(md) {
  return md.groups.map((g) => {
    const e = effective(md, g);
    return `${g.slot}:${e.hex}:${(e.finish || 'plain').replace(/[:;]/g, '')}`;
  }).join(';');
}

function arSpec() {
  const spec = { items: models.map((md) => ({ path: md.path, scale: md.scale, c: arColours(md), x: md.root.position.x })), ref: null };
  if (refObj && refKey !== 'none') spec.ref = { key: refKey, x: refObj.position.x };
  return spec;
}

function arLabel() {
  const md = models[0];
  const s = scaledSize(md);
  const sub = models.length > 1
    ? models.map((m) => `${mm(scaledSize(m).z)} mm`).join(' vs ')
    : `${mm(s.z)} mm tall · ${md.scale} %`;
  return { title: stem(md.path), sub: sub + (refObj && refKey !== 'none' ? ` · next to ${REFS[refKey].label}` : '') };
}

function arHide() {
  $('arbar').hidden = true;
  clearInterval(arJob && arJob.timer);
  arJob = null;
}

async function arPrepare(quiet) {
  if (!models.length) return null;
  const spec = arSpec();
  const faces = models.reduce((a, m) => a + (m.total || m.n), 0);
  let r;
  try { r = await qpost('/api/ar', spec); }
  catch (e) { if (!quiet) toast('AR failed: ' + e.message); return null; }
  return { ...r, faces, t0: performance.now() };
}

async function startAR() {
  if (!models.length) return;
  clearInterval(arJob && arJob.timer);
  $('arbar').hidden = false;
  $('argo').hidden = true;
  $('argoAndroid').hidden = true;
  $('ardlUsdz').hidden = true;
  $('ardlGlb').hidden = true;
  $('arprog').style.width = '4%';
  $('armsg').textContent = 'Preparing AR at real size…';
  const job = await arPrepare(false);
  if (!job) { arHide(); return; }
  arJob = job;
  const expect = 1.5 + job.faces / 160000;
  const tick = async () => {
    if (arJob !== job) return;
    if (job.state !== 'ready') {
      try {
        const r = await fetch('/api/ar?key=' + job.key);
        const st = await r.json();
        job.state = r.ok ? st.state : 'error';
        job.error = st.error;
      } catch { /* retry */ }
    }
    const el = (performance.now() - job.t0) / 1000;
    if (job.state === 'error') { clearInterval(job.timer); $('armsg').textContent = 'AR failed: ' + (job.error || 'unknown'); return; }
    if (job.state === 'ready') { clearInterval(job.timer); if (!job.done) { job.done = true; arReady(job, el < 1.2); } return; }
    $('arprog').style.width = Math.min(95, 5 + 90 * (1 - Math.exp(-el / expect))) + '%';
    $('armsg').textContent = `Preparing AR at real size… ${el.toFixed(0)} s`;
  };
  job.timer = setInterval(tick, 500);
  tick();
}

function arReady(job, auto) {
  const { title, sub } = arLabel();
  const usdzUrl = `/ar/${job.key}.usdz`;
  const glbUrl = `/ar/${job.key}.glb`;
  $('arprog').style.width = '100%';
  if (canAR) {
    const frag = `#allowsContentScaling=0&checkoutTitle=${enc(title)}&checkoutSubtitle=${enc(sub)}&callToAction=${enc('Add to queue')}`;
    const a = $('argo');
    a.href = usdzUrl + frag;
    a.hidden = false;
    $('armsg').textContent = 'AR is ready: real size, your colours' + (models.length > 1 || refObj ? ', side by side.' : '.');
    if (auto) a.click();
    return;
  }
  if (isAndroid) {
    const glbAbs = new URL(glbUrl, location.href).href;
    const fallback = location.href;
    const a = $('argoAndroid');
    a.href = `intent://arvr.google.com/scene-viewer/1.0?file=${enc(glbAbs)}&mode=ar_preferred&resizable=false&title=${enc(title)}`
      + `#Intent;scheme=https;package=com.google.ar.core;action=android.intent.action.VIEW;S.browser_fallback_url=${enc(fallback)};end;`;
    a.hidden = false;
    $('armsg').textContent = 'AR is ready: real size, your colours' + (models.length > 1 || refObj ? ', side by side.' : '.');
    if (auto) a.click();
    return;
  }
  const name = stem(models[0].path);
  const u = $('ardlUsdz');
  const g = $('ardlGlb');
  u.href = usdzUrl;
  u.setAttribute('download', name + '.usdz');
  u.title = 'Download AR file for iPhone or iPad';
  u.hidden = false;
  g.href = glbUrl;
  g.setAttribute('download', name + '.glb');
  g.title = 'Download AR file for Android';
  g.hidden = false;
  $('armsg').textContent = 'AR opens on an iPhone, iPad or Android phone. You can download either file here:';
}

function arPrefetch() {
  if ((!canAR && !isAndroid) || !models.length || !openPane || (models[active] && models[active].draft)) return;
  clearTimeout(arPrefetchT);
  arPrefetchT = setTimeout(() => arPrepare(true), 2500);
}

// ------------------------------------------------------------------ Viewer Queue Pane, Estimates & Model History
const estimates = new Map();
let estLastModel = '';
let estDraft = null;   // full OrcaSlicer draft (quick 5 fields + any advanced modal overrides)

function isSavedPreset(id) {
  return (profileCatalog().presets || []).some((p) => p.id === id);
}

function findProfile(id) {
  const cat = profileCatalog();
  return cat.presets.find((p) => p.id === id)
    || cat.universal.find((p) => p.id === id)
    || cat.universal.find((p) => p.id === 'everyday')
    || cat.universal[0];
}

function ratioForProfile(p) {
  const cat = profileCatalog();
  if (p && p.layer_ratio) return p.layer_ratio;
  const base = p && p.base ? cat.universal.find((u) => u.id === p.base) : null;
  return (base && base.layer_ratio) || 0.5;
}

function cloneProfileDraft(p) {
  const out = Object.assign({}, p || {});
  out.extra = Object.assign({}, (p && p.extra) || {});
  return out;
}

function populateProfiles(preferred) {
  const sel = $('estProfile');
  if (!sel) return;
  const cat = profileCatalog();
  const prev = preferred || sel.value || 'everyday';
  sel.innerHTML = '';
  const ug = document.createElement('optgroup');
  ug.label = 'Universal profiles';
  for (const p of cat.universal) {
    const o = document.createElement('option');
    o.value = p.id;
    o.textContent = `${p.name} (${p.layer_height.toFixed(2)} mm · ${p.walls}w · ${p.infill}%${p.supports !== 'off' ? ' · ' + p.supports : ''})`;
    ug.append(o);
  }
  sel.append(ug);
  if (cat.presets && cat.presets.length) {
    const pg = document.createElement('optgroup');
    pg.label = 'Saved presets';
    for (const p of cat.presets) {
      const o = document.createElement('option');
      o.value = p.id;
      o.textContent = `${p.name} (${p.nozzle} mm / ${p.layer_height.toFixed(2)} mm)`;
      pg.append(o);
    }
    sel.append(pg);
  }
  const has = Array.from(sel.options).some((o) => o.value === prev);
  sel.value = has ? prev : 'everyday';
}

function countAdvancedOverrides(draft, base) {
  if (!draft || !base) return 0;
  const quick = new Set(['nozzle', 'layer_height', 'infill', 'walls', 'supports']);
  let n = 0;
  for (const f of ORCA_FIELDS) {
    if (f.pkey && quick.has(f.pkey)) continue;
    const cur = f.pkey ? draft[f.pkey] : (draft.extra && draft.extra[f.key]);
    const orig = f.pkey ? base[f.pkey] : (base.extra && base.extra[f.key]);
    const s1 = cur == null ? '' : String(cur);
    const s2 = orig == null ? '' : String(orig);
    if (s1 !== s2) n++;
  }
  const known = new Set(ORCA_FIELDS.map((f) => f.key));
  for (const k of new Set([...Object.keys(draft.extra || {}), ...Object.keys(base.extra || {})])) {
    if (known.has(k)) continue;
    if (String((draft.extra || {})[k] ?? '') !== String((base.extra || {})[k] ?? '')) n++;
  }
  return n;
}

function updateEstMath() {
  const out = $('estMath');
  if (!out) return;
  const n = Number($('estNozzle').value) || 0.4;
  const [lo, hi] = layerBounds(n);
  const inp = $('estLayer');
  inp.min = String(lo);
  inp.max = String(hi);
  const m = profileMath(n, Number(inp.value));
  const fl = (estDraft && estDraft.first_layer_height != null) ? estDraft.first_layer_height : m.initHeight;
  const tz = (estDraft && estDraft.support_top_z != null) ? estDraft.support_top_z : m.supportZ;
  out.textContent = `Auto line widths: ${m.lineWidth} mm · outer ${m.outerWall} mm · first layer ${fl} mm / ${m.initWidth} mm · support Z ${tz} mm`;
  const p = findProfile($('estProfile').value);
  const adv = countAdvancedOverrides(estDraft, p);
  $('estMoreBtn').textContent = adv ? `All OrcaSlicer settings… (${adv})` : 'All OrcaSlicer settings…';
  const tip = $('estTip');
  if (tip) {
    tip.textContent = '';
    const l1 = document.createElement('span');
    l1.append('Slices through your connected ', Object.assign(document.createElement('b'), { textContent: 'OrcaSlicer' }), ' (local or web server) · ', docAnchor('Setup guide'));
    const l2 = document.createElement('span');
    l2.textContent = aiPresetTipText();
    tip.append(l1, l2);
  }
}

function syncQuickInputsFromDraft() {
  if (!estDraft) return;
  $('estNozzle').value = String(estDraft.nozzle || 0.4);
  $('estLayer').value = Number(estDraft.layer_height || 0.2).toFixed(2);
  $('estInfill').value = String(estDraft.infill ?? 15);
  $('estWalls').value = String(estDraft.walls ?? 2);
  $('estSupports').value = estDraft.supports || 'off';
  const pn = $('estPresetNote');
  if (estDraft.notes) { pn.textContent = estDraft.notes; pn.hidden = false; } else { pn.textContent = ''; pn.hidden = true; }
  $('estUpdatePreset').hidden = !isSavedPreset($('estProfile').value);
  updateEstMath();
}

function syncTuneFromProfile() {
  const p = findProfile($('estProfile').value);
  if (!p) return;
  estDraft = cloneProfileDraft(p);
  syncQuickInputsFromDraft();
}

function readQuickIntoDraft() {
  const p = findProfile($('estProfile').value) || {};
  if (!estDraft) estDraft = cloneProfileDraft(p);
  const nozzle = Number($('estNozzle').value) || 0.4;
  const [lo, hi] = layerBounds(nozzle);
  estDraft.nozzle = nozzle;
  estDraft.layer_height = Math.round(Math.max(lo, Math.min(hi, Number($('estLayer').value) || p.layer_height || 0.2)) * 100) / 100;
  estDraft.infill = Math.max(0, Math.min(100, Math.round(Number($('estInfill').value) || 0)));
  estDraft.walls = Math.max(1, Math.min(12, Math.round(Number($('estWalls').value) || 1)));
  estDraft.supports = $('estSupports').value || 'off';
  return estDraft;
}

function currentTune() {
  const p = findProfile($('estProfile').value);
  if (!p) return null;
  const d = readQuickIntoDraft();
  const base = cloneProfileDraft(p);
  const out = {};
  if (Math.abs((d.nozzle || 0.4) - (base.nozzle || 0.4)) > 1e-4) out.nozzle = d.nozzle;
  if (Math.abs((d.layer_height || 0.2) - (base.layer_height || 0.2)) > 1e-4) out.layer_height = d.layer_height;
  for (const f of ORCA_FIELDS) {
    if (!f.pkey || f.pkey === 'layer_height') continue;
    const cur = d[f.pkey];
    const orig = base[f.pkey];
    const s1 = cur == null ? '' : String(cur);
    const s2 = orig == null ? '' : String(orig);
    if (s1 !== s2) out[f.pkey] = cur == null ? null : cur;
  }
  const exDiff = {};
  for (const k of new Set([...Object.keys(d.extra || {}), ...Object.keys(base.extra || {})])) {
    const v1 = (d.extra || {})[k];
    const v2 = (base.extra || {})[k];
    if (String(v1 ?? '') !== String(v2 ?? '')) exDiff[k] = v1 == null ? '' : String(v1);
  }
  if (Object.keys(exDiff).length) out.extra = d.extra || {};
  return Object.keys(out).length ? out : null;
}

const estKey = (md) => `${md.path}|${md.scale}|${$('estProfile').value}|${JSON.stringify(currentTune() || '')}`;
const estFor = (md) => estimates.get(estKey(md));

function docAnchor(label = 'How to set up a slicer', url = slicerDocUrl()) {
  const a = document.createElement('a');
  a.className = 'doclink';
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener';
  a.textContent = label;
  return a;
}

function showEstimate(md) {
  if (md && estLastModel !== md.path) {
    estLastModel = md.path;
    populateProfiles(isMinis(md.path) ? 'fine' : 'everyday');
    syncTuneFromProfile();
  } else {
    populateProfiles($('estProfile').value);
    if (!estDraft) syncTuneFromProfile();
    else updateEstMath();
  }
  const e = estFor(md);
  const hidePick = !!(e && e.profile === 'project');
  $('estProfile').hidden = hidePick;
  $('estTuneBtn').hidden = hidePick;
  $('convertBtn').hidden = !(md && !md.draft && /\.3mf$/i.test(md.path) && !isPack(md));
  if (hidePick) {
    $('estTune').hidden = true;
    $('estTuneBtn').setAttribute('aria-expanded', 'false');
  }
  writeEstimate($('estOut'), e);
}

function writeEstimate(out, e) {
  out.classList.remove('est-err');
  if (!e) { out.textContent = ''; return; }
  if (e.state === 'unconfigured' || e.state === 'error' || e.state === 'unavailable') out.classList.add('est-err');
  out.textContent = '';
  if (e.state === 'unconfigured') {
    out.append(
      (e.error || 'No slicer helper is set up on this install.') + ' Connect OrcaSlicer (local or self-hosted web server) to estimate unsliced models — ',
      docAnchor('How to set up a slicer', e.doc || slicerDocUrl()),
      '.',
    );
    return;
  }
  if (e.state === 'pending') out.append(`Working out the estimate in OrcaSlicer… ${e.queued_ahead ? e.queued_ahead + ' ahead of it · ' : ''}about a minute.`);
  else if (e.state === 'ready' && e.profile === 'project') {
    const parts = (e.per_g || []).map((g, i) => (g > 0 ? `head ${i + 1}: ${Math.round(g)} g` : '')).filter(Boolean).join(', ');
    const detail = [parts, e.changes != null ? `${e.changes} colour changes` : ''].filter(Boolean).join('; ');
    out.append(`≈ ${Math.round(e.grams)} g · ${fmtMin(e.minutes)} for this multicolour print as it is saved${detail ? ` (${detail})` : ''}. Estimate only: nothing is sent to the printer.`);
  } else if (e.state === 'ready') {
    const fb = e.fallback ? ' (sliced from the mesh using the chosen profile)' : '';
    out.append(`≈ ${fmtEst(e)} per copy, printed in one colour${fb}. Estimate only: nothing is sent to the printer.`);
  } else if (e.state === 'unavailable') {
    out.append(
      'The OrcaSlicer helper is not answering right now, so there is no estimate. Check that it is running (',
      docAnchor('Slicer setup guide', e.doc || slicerDocUrl()),
      ').',
    );
  } else out.append('Could not work out the estimate: ' + (e.error || 'unknown'));
}

function queueColours(md) {
  const out = [];
  for (const g of md.groups) {
    const c = md.colours.get(g.slot);
    if (c) out.push({ slot: g.slot, hex: c.hex, colour: c.colour, finish: c.finish || '', brand: c.brand || '', material: c.material || '' });
    else if (md.painted && g.hex) {
      const f = spoolFor(g.hex);
      out.push({ slot: g.slot, hex: g.hex, colour: f ? f.colour : 'file colour', finish: f ? f.finish || '' : '', brand: f ? f.brand || '' : '', material: f ? f.material || '' : '' });
    }
  }
  return out;
}

async function buildHistory(md) {
  const box = $('qhist');
  box.innerHTML = '';
  if (!md || md.draft) return;
  let items = [];
  try { items = (await (await fetch('/api/history?path=' + enc(md.path))).json()).items; } catch { return; }
  items = items.filter((it) => it.status === 'printed' || (it.log && it.log.length));
  if (!items.length || models[active] !== md) return;
  const h = document.createElement('div');
  h.className = 'lbl';
  h.textContent = items.some((it) => it.status !== 'printed') ? 'Print log' : 'Printed before';
  box.append(h);
  for (const it of items) {
    const r = document.createElement('div');
    r.className = 'qhist-item';
    const s = document.createElement('small');
    s.textContent = [
      (it.history || []).filter((x) => x.status === 'printed').map((x) => x.t.slice(0, 10)).pop() || it.added.slice(0, 10),
      qDescribe(it) || '100 %',
      (it.colours || []).map((c) => c.colour).join(', '),
    ].filter(Boolean).join(' · ');
    r.append(s);
    if (it.log && it.log.length) r.append(logView(it.log));
    box.append(r);
  }
}

function buildQueuePane() {
  const md = models[active];
  if (!md) return;
  const s = scaledSize(md);
  const sum = $('qsummary');
  sum.innerHTML = '';
  const t = document.createElement('b');
  t.textContent = stem(md.path);
  const d = document.createElement('small');
  d.textContent = `${md.scale} % · ${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm`;
  const cs = document.createElement('div');
  cs.className = 'qcols';
  const cols = queueColours(md);
  if (!cols.length) {
    const l = document.createElement('span');
    l.textContent = 'No colour chosen yet. Pick one under Colour, or it prints in whatever is on head 1.';
    cs.append(l);
  }
  for (const c of cols) {
    const w = document.createElement('span');
    w.className = 'qc';
    const i = document.createElement('i');
    i.style.background = swatchBg(c.hex);
    const l = document.createElement('span');
    l.textContent = (md.painted ? c.slot + ': ' : '') + colourWithFinish(c.colour, c.finish);
    w.append(i, l);
    cs.append(w);
  }
  sum.append(t, d, cs);

  const qi = pendingQueueItem && pendingQueueItem.path === md.path ? pendingQueueItem : null;
  // Filament for the list it is on (or goes to: the first list), as the Queue page shows it. Nothing without spools.
  const lists = (state.queueData && state.queueData.lists) || [];
  const lst = (qi && lists.find((l) => l.id === qi.list)) || lists[0];
  const sl = stockLine(lst);
  if (sl) {
    if (lists.length > 1) sl.prepend(Object.assign(document.createElement('small'), { textContent: lst.name + ':' }));
    sum.append(sl);
  }
  $('qadd').textContent = qi ? 'Save changes to the queue item' : 'Add to print queue';
  const w = $('qstatusWrap');
  w.innerHTML = '';
  const prep = $('qprep');
  prep.innerHTML = '';
  $('qnote').placeholder = qi
    ? (askName() ? `Note (optional), e.g. which plate or when you need it. Ask ${askName()} reads it; Send to printer does not.` : 'Note (optional), e.g. which plate or when you need it. Send to printer does not read it.')
    : 'Note (optional), e.g. which plate or when you need it';

  if (!qi) {
    const f = document.createElement('small');
    f.className = 'pfoot';
    f.textContent = 'Adding it only puts it on your list. After that you can send it to the printer from here or from the Queue.';
    prep.append(f);
  } else {
    const sl = document.createElement('span');
    sl.className = 'lbl';
    sl.textContent = 'In the queue:';
    const st = document.createElement('span');
    st.className = 'qstatus s-' + qi.status;
    st.textContent = { queued: 'Queued', sliced: 'Sliced', uploaded: 'On the printer', printed: 'Printed' }[qi.status];
    w.append(sl, st);

    const refresh = async () => {
      if (models[active] !== md) return;
      const qd = await loadQueue();
      if (models[active] !== md) return;
      pendingQueueItem = qd.items.find((x) => x.id === qi.id) || qi;
      if (models[active] === md && !$('pQueue').hidden) buildQueuePane();
    };
    prep.append(printPhotos(qi, { after: () => { refresh(); buildHistory(md); } }));
    if (qi.status !== 'printed') {
      const h = document.createElement('h3');
      h.textContent = 'Get it ready to print';
      prep.append(h);
      const line = (box, help) => {
        const r = document.createElement('div');
        r.className = 'prow2';
        const desc = document.createElement('small');
        desc.textContent = help;
        r.append(box, desc);
        prep.append(r);
      };
      const sb = sendBox(qi, refresh);
      if (sb) line(sb, isPack(qi) ? '' : PREP_HELP.send);
      if (!isPack(qi) && askName()) line(askBox(qi, refresh), askHelp());
      const f = document.createElement('small');
      f.className = 'pfoot';
      f.textContent = PREP_HELP.both;
      prep.append(f);
    }
    clearTimeout(buildQueuePane.t);
    if (qi.sending || (qi.ask && (qi.ask.state === 'waiting' || qi.ask.state === 'working'))) {
      buildQueuePane.t = setTimeout(refresh, 5000);
    }
  }
  showEstimate(md);
  buildHistory(md);
}

// The library file on screen, '' for a draft or when nothing is open.
export const shownModel = () => (models[active] ? (models[active].draft ? '' : models[active].path) : unloadedPath);

// ------------------------------------------------------------------ Delete
let deleting = false;

async function deleteShown(goNext) {
  setMenuOpen(false);
  const path = models[active] ? models[active].path : unloadedPath;
  if (!path || deleting) return;
  deleting = true;
  try {
    const printed = state.queueData && state.queueData.items.some((i) => i.path === path && i.status === 'printed');
    if (!await askDelete(path, printed ? 'You printed this version: its entry under Printed stays, but will no longer open the model. ' : '')) return;
    const dir = parentOf(path);
    if (goNext && !siblings().includes(path)) await listFolder(dir);
    const r = await trashFile(path);
    if (!r) return;
    forget(path);
    const list = state.lastList;
    const at = list && list.models ? list.models.findIndex((m) => m.path === path) : -1;
    const entry = at >= 0 ? list.models.splice(at, 1)[0] : null;
    const next = goNext && entry ? (list.models[at] || list.models[at - 1]) : null;
    if (next) {
      // the grid behind still shows the file: have it read again on the way back
      if (state.searchMode) showCard(path, false);
      else state.current = null;
      history.replaceState(null, '', viewHash(next.path));
      openViewer(next.path);
    } else {
      history.replaceState(null, '', dirHash(dir));
      closeViewer();
      state.current = null;
      hooks.route();
    }
    offerUndo(r, () => {
      if (entry) {
        list.models.splice(at, 0, entry);
        if (!$('viewer').hidden && models[0] && !models[0].draft) updatePrevNext(models[0].path);
      }
      showCard(path, true);
      if ($('viewer').hidden) {
        if (state.current === dir) return hooks.showDir(dir);
      } else if (!state.searchMode) state.current = null;
    });
  } finally { deleting = false; }
}

function showCard(path, on) {
  const card = document.querySelector(`#list [data-path="${CSS.escape(path)}"]`);
  if (card) card.style.display = on ? '' : 'none';
}

// Opened from a link or the queue, the arrows have no list: read the file's own folder.
async function listFolder(dir) {
  try {
    const r = await fetch('/api/list?path=' + enc(dir));
    if (r.ok) state.lastList = await r.json();
  } catch { /* the delete still works, the view just closes */ }
}

// ------------------------------------------------------------------ Prev/next & mesh prefetch
function siblings() { return (state.lastList && state.lastList.models) ? state.lastList.models.map((m) => m.path) : []; }

function updatePrevNext(path) {
  const s = siblings();
  const i = s.indexOf(path);
  $('vprev').hidden = i <= 0;
  $('vnext').hidden = i < 0 || i >= s.length - 1;
}

export function stepModel(d) {
  if (!models[0] || models[0].draft) return;
  const s = siblings();
  const i = s.indexOf(models[0].path);
  if (i < 0 || !s[i + d]) return;
  history.replaceState(null, '', viewHash(s[i + d]));
  openViewer(s[i + d]);
}

const prefetched = new Set();
export function prefetchMesh(p) {
  if (!p || prefetched.has(p) || prefetched.size > 60) return;
  prefetched.add(p);
  fetch('/mesh?r=2&path=' + enc(p)).then((r) => (r.ok ? r.arrayBuffer() : null)).catch(() => prefetched.delete(p));
}

// ------------------------------------------------------------------ Event wiring
export function initViewer() {
  $('vclose').onclick = () => {
    if (draftClose) {
      const cb = typeof draftClose === 'function' ? draftClose : null;
      closeViewer();
      if (cb) cb();
      return;
    }
    back(dirHash(parentOf(models[0] ? models[0].path : '')));
  };
  $('vprev').onclick = () => stepModel(-1);
  $('vnext').onclick = () => stepModel(1);
  $('tReset').onclick = () => resetView();
  $('tSpin').onclick = () => setSpin(!controls.autoRotate);
  $('tMeasure').onclick = () => setMeasure(!measure.on);
  $('tCut').onclick = () => {
    if (!models.length) return;
    if (!cut.on) {
      setCut(true, { axis: cut.axis || 'z', frac: 0.5, flip: false });
      if (openPane !== 'cut') openPanel('cut');
    } else if (openPane !== 'cut') {
      openPanel('cut');
    } else {
      setCut(false);
    }
  };
  $('tXray').onclick = () => setXray(!xray.on);
  $('tKeys').onclick = () => setKeysOpen(true);
  $('vkeysClose').onclick = () => setKeysOpen(false);
  $('vkeys').onclick = (e) => { if (e.target === $('vkeys')) setKeysOpen(false); };
  for (const b of document.querySelectorAll('#vmenu .vmenu-views button')) {
    b.onclick = () => setCameraView(Number(b.dataset.view));
  }
  for (const a of CUT_AXES) {
    $('cut' + a.toUpperCase()).onclick = () => setCut(true, { axis: a });
  }
  $('cutFlip').onclick = () => setCut(true, { flip: !cut.flip });
  $('cutOff').onclick = () => setCut(false);
  $('cutRange').addEventListener('input', () => {
    cut.frac = Number($('cutRange').value) / 1000;
    if (!cut.on) cut.on = true;
    if (measure.a) measureReset();
    updateCut();
  });
  $('chipCut').onclick = () => openPanel('cut');
  $('chipXray').onclick = () => setXray(false);
  $('tMore').onclick = (e) => { e.stopPropagation(); setMenuOpen($('vmenu').hidden); };
  $('vmenu').addEventListener('click', () => { setTimeout(() => setMenuOpen(false), 100); });
  canvas.addEventListener('pointerdown', () => setMenuOpen(false));

  $('tStar').onclick = () => {
    const md = models[active];
    if (md) openSaveTo(md.path, () => updateStar(md.path));
  };
  $('tColour').onclick = () => openPanel('colour');
  $('tSize').onclick = () => openPanel('size');
  $('tRefs').onclick = () => openPanel('refs');
  $('tAR').onclick = () => startAR();
  $('arcancel').onclick = arHide;
  $('argo').addEventListener('message', (e) => {
    if (e.data === '_apple_ar_quicklook_button_tapped') { arHide(); openPanel('queue'); $('qadd').click(); }
  });

  $('tQueue').onclick = async () => {
    const md = models[active];
    if (!md || openPane === 'queue') { openPanel('queue'); return; }
    const queued = pendingQueueItem && pendingQueueItem.path === md.path;
    const already = state.queueData && state.queueData.items.some((i) => i.path === md.path && i.status !== 'printed');
    if (!queued && already) {
      pendingQueueItem = state.queueData.items.find((i) => i.path === md.path && i.status !== 'printed');
      applyQueueItem(md, pendingQueueItem);
      applyColours(md);
      layout(false);
    }
    if (queued || already) { openPanel('queue'); return; }
    if (tQueueBusy) return;
    tQueueBusy = true;
    const s = scaledSize(md);
    const body = { path: md.path, scale: md.scale, size: [s.x, s.y, s.z], colours: queueColours(md), copies: 1, note: '' };
    const est = estFor(md);
    if (est && est.state === 'ready') body.estimate = { grams: est.grams, minutes: est.minutes, profile: est.profile, colours: est.colours };
    try {
      pendingQueueItem = await qpost('/api/queue', body);
      await loadQueue();
      toastAction(`Added to the print queue (${md.scale} %).`, 'Edit', () => openPanel('queue'));
    } catch (e) { toast('Could not add: ' + e.message); }
    tQueueBusy = false;
  };

  $('qadd').onclick = async () => {
    const md = models[active];
    if (!md || $('qadd').disabled) return;
    $('qadd').disabled = true;
    const s = scaledSize(md);
    const body = {
      path: md.path,
      scale: md.scale,
      size: [s.x, s.y, s.z],
      colours: queueColours(md),
      copies: +$('qcopies').value || 1,
      note: $('qnote').value.trim(),
    };
    const est = estFor(md);
    if (est && est.state === 'ready') body.estimate = { grams: est.grams, minutes: est.minutes, profile: est.profile, colours: est.colours };
    try {
      const qi = pendingQueueItem && pendingQueueItem.path === md.path ? pendingQueueItem : null;
      if (qi && !body.estimate && qi.scale !== md.scale) body.estimate = {};
      if (qi) { pendingQueueItem = await qpost('/api/queue/' + qi.id, body); toast('Queue item saved.'); }
      else { pendingQueueItem = await qpost('/api/queue', body); toast('Added to the print queue.'); }
      await loadQueue();
      openPanel(null);
    } catch (e) { toast('Could not save: ' + e.message); }
    $('qadd').disabled = false;
  };

  $('estProfile').onchange = () => {
    syncTuneFromProfile();
    if (models[active]) showEstimate(models[active]);
  };
  $('estTuneBtn').onclick = () => {
    const open = $('estTune').hidden;
    $('estTune').hidden = !open;
    $('estTuneBtn').setAttribute('aria-expanded', String(open));
    if (open) updateEstMath();
  };
  $('estMoreBtn').onclick = () => {
    const p = findProfile($('estProfile').value);
    const cur = readQuickIntoDraft();
    openOrcaModal({
      profile: p,
      values: cur,
      onApply: (next) => {
        estDraft = next;
        syncQuickInputsFromDraft();
        if (models[active]) showEstimate(models[active]);
      },
      onSaved: (newId) => {
        populateProfiles(newId);
        syncTuneFromProfile();
        if (models[active]) showEstimate(models[active]);
      },
    });
  };
  $('estNozzle').onchange = () => {
    const p = findProfile($('estProfile').value);
    const n = Number($('estNozzle').value) || 0.4;
    $('estLayer').value = defaultLayerFor(n, ratioForProfile(p)).toFixed(2);
    readQuickIntoDraft();
    updateEstMath();
    if (models[active]) showEstimate(models[active]);
  };
  for (const id of ['estLayer', 'estInfill', 'estWalls', 'estSupports']) {
    $(id).addEventListener('change', () => {
      readQuickIntoDraft();
      updateEstMath();
      if (models[active]) showEstimate(models[active]);
    });
  }
  $('estResetTune').onclick = () => {
    syncTuneFromProfile();
    if (models[active]) showEstimate(models[active]);
  };
  const savePresetPayload = (name, existingId = '') => {
    const p = findProfile($('estProfile').value);
    const d = readQuickIntoDraft();
    const base = (p && (p.base || p.id)) || 'everyday';
    const body = Object.assign({}, d, { name, base });
    if (existingId) body.id = existingId;
    else delete body.id;
    delete body.description;
    delete body.layer_ratio;
    body.notes = String(d.notes || '').trim();
    body.extra = Object.assign({}, d.extra || {});
    return body;
  };
  $('estSavePreset').onclick = async () => {
    const name = await ask({
      title: 'Save OrcaSlicer preset',
      placeholder: 'Name, e.g. Minis 0.08 (0.2 nozzle)',
      ok: 'Save preset',
    });
    if (!name || !name.trim()) return;
    try {
      const r = await qpost('/api/presets', savePresetPayload(name.trim()));
      await loadSettings();
      populateProfiles(r.preset && r.preset.id);
      syncTuneFromProfile();
      toast(`Saved preset “${name.trim()}”.`);
      if (models[active]) showEstimate(models[active]);
    } catch (e) { toast('Could not save preset: ' + e.message); }
  };
  $('estUpdatePreset').onclick = async () => {
    const p = findProfile($('estProfile').value);
    if (!p || !isSavedPreset(p.id)) return;
    try {
      await qpost('/api/presets/' + enc(p.id), savePresetPayload(p.name, p.id));
      await loadSettings();
      populateProfiles(p.id);
      syncTuneFromProfile();
      toast(`Updated preset “${p.name}”.`);
      if (models[active]) showEstimate(models[active]);
    } catch (e) { toast('Could not update preset: ' + e.message); }
  };
  const runEstimate = async () => {
    const md = models[active];
    if (!md) return;
    const k = estKey(md);
    if (!hasSlicer()) {
      estimates.set(k, { state: 'unconfigured', error: 'No slicer helper is set up on this install.', doc: slicerDocUrl() });
      showEstimate(md);
      return;
    }
    const prev = estimates.get(k);
    if (prev && prev.state === 'pending') return;
    const profile = $('estProfile').value;
    const tune = currentTune();
    estimates.set(k, { state: 'pending' });
    showEstimate(md);
    try {
      const payload = { path: md.path, scale: md.scale, profile, retry: !!(prev && prev.state === 'error') };
      if (tune) payload.tune = tune;
      let r = await qpost('/api/estimate', payload);
      while (r.state === 'pending') {
        estimates.set(k, r);
        if (models[active] === md) showEstimate(md);
        await new Promise((res) => setTimeout(res, 3000));
        r = await (await fetch('/api/estimate?id=' + r.id)).json();
      }
      estimates.set(k, r);
    } catch (e) { estimates.set(k, { state: 'error', error: e.message }); }
    if (models[active] === md) showEstimate(md);
  };
  $('estBtn').onclick = () => runEstimate();
  $('convertBtn').onclick = () => { const md = models[active]; if (md) openConvertSheet(md.path); };

  $('scale').addEventListener('input', () => setScale(+$('scale').value, false));
  $('scale').addEventListener('change', () => setScale(+$('scale').value, true));
  $('scaleNum').addEventListener('change', () => setScale(+$('scaleNum').value || 100, true));
  $('heightNum').addEventListener('change', () => {
    const md = models[active];
    const h = +$('heightNum').value;
    if (md && h > 0) setScale(h / md.size.z * 100, true);
  });
  $('tBed').onclick = () => {
    const on = $('tBed').classList.toggle('on');
    $('tBed').setAttribute('aria-pressed', String(on));
    if (bedBox) { bedBox.visible = on; frameAll(true); }
  };
  $('tGrid').onclick = () => {
    const on = $('tGrid').classList.toggle('on');
    $('tGrid').setAttribute('aria-pressed', String(on));
    if (plate) plate.visible = on;
  };

  $('tMove').onclick = () => { setMenuOpen(false); openMove([shownModel()]); };
  $('tDelete').onclick = () => deleteShown(false);
  $('tDeleteNext').onclick = () => deleteShown(true);

  $('tOrig').onclick = () => setMenuOpen(false);
  $('tAddVer').onclick = () => { setMenuOpen(false); $('verIn').value = ''; $('verIn').click(); };
  $('verIn').onchange = () => { if ($('verIn').files.length) addVersion($('verIn').files[0]); };
  $('refsAdd').onclick = () => { $('refsIn').value = ''; $('refsIn').click(); };
  $('refsIn').onchange = () => { if ($('refsIn').files.length) addRefs($('refsIn').files); };
  window.addEventListener('paste', (e) => {
    const md = models[active];
    if ($('viewer').hidden || openPane !== 'refs' || !e.clipboardData || (md && inSource(md.path))) return;
    const pics = [...e.clipboardData.files].filter((f) => /^image\//.test(f.type));
    if (pics.length) { e.preventDefault(); addRefs(pics); }
  });

  // Measure pointer tap detection
  let downAt = null;
  canvas.addEventListener('pointerdown', (e) => { downAt = { x: e.clientX, y: e.clientY, t: performance.now() }; });
  canvas.addEventListener('pointerup', (e) => {
    if (!measure.on || !downAt || !models.length) return;
    if (Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) > 8 || performance.now() - downAt.t > 500) return;
    const hit = pickPoint(e.clientX, e.clientY);
    if (!hit) return;
    if (measure.b) measureReset();
    if (!measure.a) {
      measure.a = hit.point.clone();
      dot(measure.a);
      $('mhint').textContent = 'Now tap the second point';
      return;
    }
    measure.b = hit.point.clone();
    dot(measure.b);
    const g = new THREE.BufferGeometry().setFromPoints([measure.a, measure.b]);
    const line = new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0x22b573, depthTest: false }));
    line.renderOrder = 10;
    scene.add(line);
    measure.objs.push(line);
    const d = measure.a.distanceTo(measure.b);
    const v = measure.b.clone().sub(measure.a);
    $('mlabel').innerHTML = `<b>${d.toFixed(1)} mm</b><small>x ${Math.abs(v.x).toFixed(1)} · y ${Math.abs(v.y).toFixed(1)} · z ${Math.abs(v.z).toFixed(1)}</small>`;
    $('mlabel').hidden = false;
    $('mhint').textContent = 'Tap again to start a new measurement';
  });

  // Compare picker search & close
  let pkTimer = null;
  $('pkq').addEventListener('input', () => {
    clearTimeout(pkTimer);
    pkTimer = setTimeout(async () => {
      const q = $('pkq').value.trim();
      if (!q) { renderPickerHome(); return; }
      const body = $('pkBody');
      try {
        const data = await (await fetch('/api/search?q=' + enc(q))).json();
        body.innerHTML = '';
        const s = section('Matches', (data.results || []).filter((x) => x.kind === 'model').map((x) => pickerCard(x.path, x.v, parentOf(x.path))));
        if (s) body.append(s);
        else body.append(emptyState({ icon: 'search', title: 'No models found', text: `Nothing matched “${q}”.` }));
      } catch {
        toast('Search failed. Try again.');
      }
    }, 250);
  });
  $('pkclose').onclick = () => { $('picker').hidden = true; history.back(); };
  window.addEventListener('popstate', () => { $('picker').hidden = true; });

  // Prefetch mesh on pointerdown over model cards
  document.addEventListener('pointerdown', (e) => {
    const a = e.target.closest && e.target.closest('a.card[data-kind="model"]');
    if (a) prefetchMesh(a.dataset.path);
  }, { passive: true });
}
