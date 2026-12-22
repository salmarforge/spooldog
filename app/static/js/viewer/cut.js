// Model viewer: section cut and X-ray.

import * as THREE from 'three';
import { $, mm } from '../utils.js';
import { syncToolButtons, measureReset } from './scene.js';
import { cut, V, scaledSize, xray, CUT_AXES, measure, later } from './state.js';

const XRAY_EDGES_MAX_FACES = 80000;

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
  V.scene.add(cut.cap);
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

function cutBounds(md) {
  const s = scaledSize(md);
  const rx = md.root.position.x;
  if (cut.axis === 'x') return { lo: rx - s.x / 2, hi: rx + s.x / 2, len: Math.max(s.x, 1e-4) };
  if (cut.axis === 'y') return { lo: -s.y / 2, hi: s.y / 2, len: Math.max(s.y, 1e-4) };
  return { lo: 0, hi: s.z, len: Math.max(s.z, 1e-4) };
}

export function updateCut() {
  for (const md of V.models) {
    for (const m of md.mesh.material) m.clippingPlanes = [];
    if (md.cutBack) md.cutBack.visible = false;
    if (md.cutFront) md.cutFront.visible = false;
    if (md.xrayRim) md.xrayRim.material.clippingPlanes = [];
    if (md.xrayEdges) md.xrayEdges.material.clippingPlanes = [];
  }
  if (cut.cap) cut.cap.visible = false;
  if (!cut.on || !V.models[V.active]) {
    syncToolButtons();
    return;
  }
  const md = V.models[V.active];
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

  for (const a of CUT_AXES) {
    const b = $('cut' + a.toUpperCase());
    b.setAttribute('aria-pressed', String(b.classList.toggle('on', cut.axis === a)));
  }
  $('cutFlip').classList.toggle('on', cut.flip);
  $('cutFlip').setAttribute('aria-pressed', String(cut.flip));
  if (document.activeElement !== $('cutRange')) $('cutRange').value = Math.round(cut.frac * 1000);
  const posStr = `${mm(posMm)} / ${mm(len)} mm`;
  $('cutPos').textContent = posStr;
  $('chipCut').textContent = `Cut ${cut.axis.toUpperCase()} · ${mm(posMm)} mm`;
  syncToolButtons();
}

export function setCut(on, opts = {}) {
  if (opts.axis) cut.axis = opts.axis;
  if (opts.frac !== undefined) cut.frac = Math.max(0, Math.min(1, opts.frac));
  if (opts.flip !== undefined) cut.flip = !!opts.flip;
  cut.on = !!on && !!V.models.length;
  if (measure.a) measureReset();
  updateCut();
  if (!cut.on && V.openPane === 'cut') later.openPanel(null);
}

export function cycleCut() {
  if (!V.models.length) return;
  if (!cut.on) {
    setCut(true, { axis: 'x', frac: 0.5, flip: false });
    if (V.openPane !== 'cut') later.openPanel('cut');
    return;
  }
  const next = CUT_AXES[(CUT_AXES.indexOf(cut.axis) + 1) % CUT_AXES.length];
  setCut(true, { axis: next });
  if (V.openPane !== 'cut') later.openPanel('cut');
}

export function updateXray() {
  for (const md of V.models) {
    const on = xray.on && md === V.models[V.active];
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

export function setXray(on) {
  xray.on = !!on && !!V.models.length;
  updateXray();
}

export function wire() {
  $('tCut').onclick = () => {
    if (!V.models.length) return;
    if (!cut.on) {
      setCut(true, { axis: cut.axis || 'z', frac: 0.5, flip: false });
      if (V.openPane !== 'cut') later.openPanel('cut');
    } else if (V.openPane !== 'cut') {
      later.openPanel('cut');
    } else {
      setCut(false);
    }
  };
  $('tXray').onclick = () => setXray(!xray.on);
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
  $('chipCut').onclick = () => later.openPanel('cut');
  $('chipXray').onclick = () => setXray(false);
}
