// Model viewer: scene, camera, framing, reference objects and the measure switch.

import * as THREE from 'three';
import { OrbitControls } from '/vendor/OrbitControls.js';
import { $ } from '../utils.js';
import { V, measure, cut, xray, isSideDrawer, canvas } from './state.js';

export function syncToolButtons() {
  const spinOn = !!(V.controls && V.controls.autoRotate);
  for (const [id, on] of [['tSpin', spinOn], ['tMeasure', measure.on], ['tCut', cut.on], ['tXray', xray.on]]) {
    $(id).setAttribute('role', 'menuitemcheckbox');
    $(id).setAttribute('aria-checked', String(!!on));
  }
  $('tSpin').classList.toggle('on', spinOn);
  $('tMeasure').classList.toggle('on', measure.on);
  $('tCut').classList.toggle('on', cut.on);
  $('tXray').classList.toggle('on', xray.on);
  $('tMore').classList.toggle('on', spinOn || measure.on || cut.on || xray.on);
  const hideChips = !!V.openPane && !isSideDrawer();
  const showCutChip = cut.on && V.openPane !== 'cut' && !hideChips;
  const showXrayChip = xray.on && !hideChips;
  $('chipCut').hidden = !showCutChip;
  $('chipXray').hidden = !showXrayChip;
  $('vchips').hidden = !showCutChip && !showXrayChip;
}

// ------------------------------------------------------------------ WebGL scene & responsive framing
export function initGL() {
  if (V.renderer) return;
  V.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, stencil: true });
  V.renderer.localClippingEnabled = true;
  V.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  V.scene = new THREE.Scene();
  V.camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
  V.camera.up.set(0, 0, 1);
  V.scene.add(new THREE.HemisphereLight(0xffffff, 0x3a3f47, 1.6));
  const light = new THREE.DirectionalLight(0xffffff, 1.6);
  V.camera.add(light);
  light.position.set(-0.6, 1, 0.4);
  const fill = new THREE.DirectionalLight(0xffffff, 0.45);
  fill.position.set(1, -1, 2);
  V.scene.add(fill);
  V.scene.add(V.camera);
  V.controls = new OrbitControls(V.camera, canvas);
  V.controls.enableDamping = true;
  V.controls.dampingFactor = 0.12;
  V.controls.rotateSpeed = 0.9;
  V.controls.autoRotateSpeed = 2.5;
  V.controls.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN };
  V.controls.addEventListener('start', () => { if (V.controls.autoRotate) setSpin(false); });
  window.addEventListener('resize', resize);
}

function hiddenTop() {
  if (!canvas.clientHeight) return 0;
  const top = canvas.getBoundingClientRect().top;
  let cut = 0;
  for (const id of ['vtop', 'vpills', 'vplates']) {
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
  if (offX || offY) V.camera.setViewOffset(w, h, offX, offY, w, h);
  else V.camera.clearViewOffset();
  return {
    freeH: Math.max(0.3, (h - cutT - cutB) / h),
    freeW: Math.max(0.35, (w - cutR) / w),
  };
}

export function resize() {
  if (!V.renderer) return;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return;
  V.renderer.setSize(w, h, false);
  V.camera.aspect = w / h;
  applyViewOffset(w, h);
  V.camera.updateProjectionMatrix();
}

export function loop() {
  if (!V.running) return;
  V.controls.update();
  syncGridFade();
  V.renderer.render(V.scene, V.camera);
  if (measure.a && measure.b) measure.place();
  requestAnimationFrame(loop);
}

export function setSpin(on) {
  if (V.controls) V.controls.autoRotate = on;
  syncToolButtons();
}

export function setMenuOpen(open) {
  $('vmenu').hidden = !open;
  $('tMore').setAttribute('aria-expanded', String(open));
}

export function disposeTree(o) {
  o.traverse((n) => {
    if (n.geometry) n.geometry.dispose();
    for (const m of [].concat(n.material || [])) { if (m.map) m.map.dispose(); m.dispose(); }
  });
}

// Seen from under the bed, the grid lies right on top of anything level with the bed (flush letters), so it
// fades back when the camera is down there.
export function syncGridFade() {
  if (!V.plate) return;
  const below = V.camera.position.z < V.plate.position.z;
  if (below === V.gridBelow) return;
  V.gridBelow = below;
  for (const m of [].concat(V.plate.material)) m.opacity = below ? 0.25 : 1;
}

export function frameAll(keepDir, customDir) {
  const box = new THREE.Box3();
  for (const md of V.models) box.expandByObject(md.root);
  if (V.refObj) box.expandByObject(V.refObj);
  if (V.bedBox && V.bedBox.visible) box.expandByObject(V.bedBox);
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
    const d = V.camera.position.clone().sub(V.controls.target);
    if (d.lengthSq() > 0) dir = d.normalize();
  }
  const right = new THREE.Vector3().crossVectors(V.camera.up, dir);
  if (right.lengthSq() < 1e-6) right.set(1, 0, 0);
  else right.normalize();
  const up = new THREE.Vector3().crossVectors(dir, right).normalize();

  const h = canvas.clientHeight || 1;
  const w = canvas.clientWidth || 1;
  const { freeH, freeW } = applyViewOffset(w, h);
  const fill = 0.82;
  const tanV = Math.tan(V.camera.fov * Math.PI / 360);
  const maxTanY = tanV * freeH * fill;
  const maxTanX = tanV * V.camera.aspect * freeW * fill;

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

  V.camera.position.copy(centre).addScaledVector(dir, dist);
  V.camera.near = dist / 500;
  V.camera.far = dist * 50;
  V.camera.updateProjectionMatrix();
  V.controls.target.copy(centre);
  V.controls.update();
}

export const REFS = {
  none: { label: 'Nothing' },
  mini: { label: '28 mm mini', note: 'Heroic-scale figure on a 32 mm base, about 38 mm tall.' },
  quarter: { label: 'US quarter', note: '24.3 mm coin, standing on edge.' },
  aa: { label: 'AA battery', note: '14.5 × 50.5 mm.' },
  card: { label: 'Credit card', note: '85.6 × 54 mm, standing up.' },
  can: { label: 'Soda can', note: '66 × 122 mm.' },
  person: { label: 'Person', note: '175 cm tall.' },
};

export function makeRef(key) {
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
export const ray = new THREE.Raycaster();

export function measureReset() {
  for (const o of measure.objs) {
    if (V.scene) V.scene.remove(o);
    if (o.geometry) o.geometry.dispose();
  }
  measure.objs = [];
  measure.a = measure.b = null;
  $('mlabel').hidden = true;
  $('mhint').textContent = 'Tap two points on the model to measure';
}

export function setMeasure(on) {
  measure.on = on;
  syncToolButtons();
  $('mhint').hidden = !on;
  if (on) setSpin(false);
  else measureReset();
}
