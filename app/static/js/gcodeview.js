// The Layers view of a sliced G-code file: the print in 3D up to the layer the slider picks.

import * as THREE from 'three';
import { OrbitControls } from '/vendor/OrbitControls.js';
import { KIND } from './gcodeparse.js';
import { stylesheet } from './stylesheet.js';

// What a phone can draw and keep: about 25 bytes and 8 triangles a line.
const PHONE = { limit: 600000, maxBytes: 500e6 };
const DESKTOP = { limit: 1800000, maxBytes: 1500e6 };

const KINDS = [      // in the legend's order
  [KIND.support, 'Support', '#ff2fa8'],
  [KIND.supportTop, 'Support interface', '#ffb3e0'],
  [KIND.first, 'First layer', '#35d3ff'],
  [KIND.outer, 'Outer wall', '#ff9f43'],
  [KIND.inner, 'Inner wall', '#f2d65c'],
  [KIND.overhang, 'Overhang', '#4d7dff'],
  [KIND.sparse, 'Infill', '#b0554a'],
  [KIND.solid, 'Solid infill', '#9b72cf'],
  [KIND.surface, 'Top and bottom', '#e5534b'],
  [KIND.bridge, 'Bridge', '#6fb7c9'],
  [KIND.gap, 'Gap fill', '#e8e8e8'],
  [KIND.skirt, 'Skirt and brim', '#8c95a4'],
  [KIND.tower, 'Prime tower', '#a3b86c'],
  [KIND.other, 'Other', '#c3c9d4'],
];
const SPARE_TOOLS = ['#e5534b', '#4d7dff', '#f2d65c', '#22b573', '#c78bff', '#ff9f43', '#35d3ff', '#e8e8e8'];

const VERT = `
attribute vec3 aStart, aEnd;
attribute float aMeta;
uniform vec3 uKind[16], uTool[16];
uniform float uShow[16];
uniform float uWidth, uHeight, uFrom, uCurrent, uByTool, uFocus;
varying vec3 vColour;
void main() {
  int meta = int(aMeta + 0.5);
  int kind = meta & 15;
  float id = float(gl_InstanceID);
  if (uShow[kind] < 0.5 || id < uFrom) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec3 d = aEnd - aStart;
  float len = length(d);
  vec3 dir = len > 0.0 ? d / len : vec3(1.0, 0.0, 0.0);
  vec3 side = cross(dir, vec3(0.0, 0.0, 1.0));
  side = length(side) > 0.001 ? normalize(side) : vec3(1.0, 0.0, 0.0);
  vec3 up = cross(side, dir);
  vec3 p = mix(aStart, aEnd, position.x) + dir * (position.x - 0.5) * uWidth * 0.6
    + side * position.y * uWidth * 0.55 + up * position.z * uHeight * 0.6;
  vec3 n = normalize(side * position.y + up * position.z);
  vec3 key = normalize((vec4(0.4, 0.6, 0.7, 0.0) * viewMatrix).xyz);
  float light = 0.62 + 0.3 * max(dot(n, key), 0.0) + 0.18 * n.z;
  vec3 colour = uByTool > 0.5 ? uTool[meta >> 4] : uKind[kind];
  if (uFocus > 0.5 && kind != ${KIND.support} && kind != ${KIND.supportTop}) colour = vec3(0.2, 0.22, 0.26) + colour * 0.08;
  vColour = colour * light * (id >= uCurrent ? 1.18 : 0.78);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
}`;
const FRAG = `
varying vec3 vColour;
void main() { gl_FragColor = vec4(vColour, 1.0); }`;

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const btn = (cls, text, label) => {
  const b = el('button', cls, text);
  b.type = 'button';
  if (label) { b.setAttribute('aria-label', label); b.title = label; }
  return b;
};
const rgb = (hex) => new THREE.Vector3(...[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255));

const styles = () => stylesheet(import.meta.resolve ? import.meta.resolve('/gcodeview.css') : '/gcodeview.css');

export function openLayers(item) {
  const styled = styles();
  const limits = matchMedia('(pointer: coarse)').matches && Math.min(screen.width, screen.height) < 900 ? PHONE : DESKTOP;

  const d = el('dialog', 'gview');
  d.setAttribute('aria-label', `Layers of ${item.name}`);
  const top = el('div', 'gv-top');
  const back = btn('gv-back', '‹', 'Close the layer view');
  top.append(back, el('div', 'gv-title', item.name));
  const stage = el('div', 'gv-stage');
  const canvas = el('canvas');
  const status = el('p', 'gv-status', 'Reading…');
  status.setAttribute('role', 'status');
  stage.append(canvas, status);
  const panel = el('div', 'gv-panel');
  panel.hidden = true;
  d.append(top, stage, panel);
  document.body.append(d);
  d.showModal();

  let worker = new Worker(new URL('./gcodeworker.js', import.meta.url), { type: 'module' });
  let free = () => {};
  let closed = false;

  // The phone's Back button closes the view, not the page behind it.
  history.pushState({ gview: true }, '');
  const onPop = () => d.close();
  window.addEventListener('popstate', onPop);
  window.addEventListener('hashchange', onPop);
  d.onclose = () => {
    closed = true;
    window.removeEventListener('popstate', onPop);
    window.removeEventListener('hashchange', onPop);
    if (history.state && history.state.gview) history.back();
    if (worker) worker.terminate();
    worker = null;
    free();
    free = () => {};
    d.remove();
  };
  back.onclick = () => d.close();

  const fail = (text) => { status.textContent = text; status.hidden = false; };
  worker.onerror = () => fail('This file could not be shown on this device.');
  worker.onmessage = async ({ data }) => {
    if (data.progress != null) { status.textContent = `Reading… ${Math.round(data.progress * 100)}%`; return; }
    worker.terminate();
    worker = null;
    await styled;      // the first view is framed to the canvas, which has its size only then
    if (closed) return;
    if (data.error) fail(data.error);
    else if (!data.result.count) fail('No printed lines were found in this file.');
    else {
      try {
        status.hidden = true;
        free = show(d, canvas, panel, data.result);
      } catch {
        fail('This device could not draw the print in 3D.');
      }
    }
  };
  const own = item.file ? URL.createObjectURL(item.file) : '';
  if (own) d.addEventListener('close', () => URL.revokeObjectURL(own));
  worker.postMessage({ url: own || '/raw?path=' + encodeURIComponent(item.path), ...limits });
}

function note(r) {
  const out = [];
  if (r.dropped.length || r.joined) {
    const left = [r.dropped.includes(KIND.sparse) && 'infill', r.dropped.includes(KIND.inner) && 'inner walls'].filter(Boolean);
    out.push(`A big print, shown coarser${left.length ? `: ${left.join(' and ')} left out` : ''}${r.joined ? ', curves simplified' : ''}.`);
  }
  if (!r.hasTypes) out.push('This file does not say what each line is, so supports cannot be told apart.');
  return out.join(' ');
}

function show(d, canvas, panel, r) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
  camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.rotateSpeed = 0.9;
  controls.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN };

  const toolColour = Array.from({ length: 16 }, (_, t) => r.colours[t] || SPARE_TOOLS[t % SPARE_TOOLS.length]);
  const kindColour = Array.from({ length: 16 }, (_, k) => (KINDS.find((x) => x[0] === k) || KINDS[KINDS.length - 1])[2]);
  const uniforms = {
    uKind: { value: kindColour.map(rgb) },
    uTool: { value: toolColour.map(rgb) },
    uShow: { value: new Array(16).fill(1) },
    uWidth: { value: r.width },
    uHeight: { value: r.height },
    uFrom: { value: 0 },
    uCurrent: { value: 0 },
    uByTool: { value: 0 },
    uFocus: { value: 0 },
  };

  // One bead with a diamond cross section, drawn once for every line.
  const geo = new THREE.InstancedBufferGeometry();
  const ring = [[1, 0], [0, 1], [-1, 0], [0, -1]];
  geo.setAttribute('position', new THREE.Float32BufferAttribute([0, 1].flatMap((t) => ring.flatMap(([s, u]) => [t, s, u])), 3));
  geo.setIndex([0, 1, 2, 3].flatMap((i) => { const j = (i + 1) % 4; return [i, i + 4, j + 4, i, j + 4, j]; }));
  const ends = new THREE.InstancedInterleavedBuffer(r.pos, 6);
  geo.setAttribute('aStart', new THREE.InterleavedBufferAttribute(ends, 3, 0));
  geo.setAttribute('aEnd', new THREE.InterleavedBufferAttribute(ends, 3, 3));
  geo.setAttribute('aMeta', new THREE.InstancedBufferAttribute(r.meta, 1));
  const material = new THREE.ShaderMaterial({ uniforms, vertexShader: VERT, fragmentShader: FRAG, side: THREE.DoubleSide });
  const lines = new THREE.Mesh(geo, material);
  lines.frustumCulled = false;
  scene.add(lines);

  const [x0, y0] = r.min, [x1, y1, z1] = r.max;
  const centre = new THREE.Vector3((x0 + x1) / 2, (y0 + y1) / 2, z1 / 2);
  const step = 10;
  const cells = Math.max(2, Math.ceil((Math.max(x1 - x0, y1 - y0) * 1.3 + 20) / step));
  const grid = new THREE.GridHelper(cells * step, cells, 0x5c6472, 0x303642);
  grid.rotation.x = Math.PI / 2;
  grid.position.set(centre.x, centre.y, -0.05);
  scene.add(grid);

  let travel = null;
  let layer = r.layers - 1;
  let only = false;
  let frame = 0;
  const draw = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const moving = controls.update();
      renderer.render(scene, camera);
      if (moving) draw();
    });
  };
  controls.addEventListener('change', draw);

  const radius = Math.max(5, Math.hypot(x1 - x0, y1 - y0, z1) / 2);
  const look = (dx, dy, dz) => {
    const half = THREE.MathUtils.degToRad(camera.fov / 2);
    const dist = (radius * 1.05) / Math.sin(Math.min(half, Math.atan(Math.tan(half) * camera.aspect)));
    controls.target.copy(centre);
    camera.position.copy(centre).addScaledVector(new THREE.Vector3(dx, dy, dz).normalize(), dist);
    controls.update();
    draw();
  };
  const fromAbove = () => look(0, -0.001, 1);

  // ---------------------------------------------------------------- the panel
  const legend = el('div', 'gv-legend');
  const chip = (name, colour, on, onclick) => {
    const b = btn('gv-chip', name);
    if (colour) { const i = el('i'); i.style.background = colour; b.prepend(i); }
    b.setAttribute('aria-pressed', String(on));
    b.onclick = () => {
      const now = b.getAttribute('aria-pressed') !== 'true';
      b.setAttribute('aria-pressed', String(now));
      onclick(now);
      draw();
    };
    return b;
  };
  const hasSupport = r.kinds[KIND.support] + r.kinds[KIND.supportTop] > 0;
  const fillLegend = () => {
    legend.replaceChildren();
    if (uniforms.uByTool.value) {
      // Filament colours carry no kind: every kind is shown.
      uniforms.uShow.value.fill(1);
      for (const t of r.tools) {
        const s = el('span', 'gv-chip gv-key', `Filament ${t + 1}`);
        const i = el('i');
        i.style.background = toolColour[t];
        s.prepend(i);
        legend.append(s);
      }
    } else {
      for (const [k, name, colour] of KINDS) {
        if (r.kinds[k]) legend.append(chip(name, colour, uniforms.uShow.value[k] > 0, (on) => { uniforms.uShow.value[k] = on ? 1 : 0; }));
      }
    }
    if (r.travel.length) legend.append(chip('Travel', '#5c8f7a', !!travel && travel.visible, setTravel));
  };

  function setTravel(on) {
    if (on && !travel) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(r.travel, 3));
      travel = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x5c8f7a, transparent: true, opacity: 0.6 }));
      travel.frustumCulled = false;
      scene.add(travel);
    }
    if (travel) travel.visible = on;
    apply();
  }

  const line = el('div', 'gv-line');
  line.setAttribute('aria-live', 'polite');
  const slider = el('input');
  slider.type = 'range';
  slider.min = '1';
  slider.max = String(r.layers);
  slider.setAttribute('aria-label', 'Layer');
  const minus = btn('gv-step', '−', 'One layer down');
  const plus = btn('gv-step', '+', 'One layer up');
  const slide = el('div', 'gv-slide');
  slide.append(minus, slider, plus);

  const apply = () => {
    const from = r.layerStart[layer];
    geo.instanceCount = r.layerStart[layer + 1];
    uniforms.uCurrent.value = from;
    uniforms.uFrom.value = only ? from : 0;
    if (travel) {
      const a = only ? r.travelStart[layer] : 0;
      travel.geometry.setDrawRange(a * 2, (r.travelStart[layer + 1] - a) * 2);
    }
    slider.value = String(layer + 1);
    line.textContent = `Layer ${layer + 1} of ${r.layers} · ${r.layerZ[layer].toFixed(2)} mm`;
    draw();
  };
  const go = (n) => { layer = Math.max(0, Math.min(r.layers - 1, n)); apply(); };
  slider.oninput = () => go(Number(slider.value) - 1);
  minus.onclick = () => go(layer - 1);
  plus.onclick = () => go(layer + 1);
  d.onkeydown = (e) => {
    const by = { ArrowUp: 1, ArrowRight: 1, '+': 1, '=': 1, ArrowDown: -1, ArrowLeft: -1, '-': -1, PageUp: 10, PageDown: -10, Home: -r.layers, End: r.layers }[e.key];
    if (!by || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    go(layer + by);
  };

  const tools = el('div', 'gv-tools');
  const onlyBtn = chip('Only this layer', '', false, (on) => {
    only = on;
    apply();
    if (on) fromAbove();
  });
  const first = btn('gv-chip', 'Check first layer');
  first.onclick = () => {
    only = true;
    onlyBtn.setAttribute('aria-pressed', 'true');
    go(0);
    fromAbove();
  };
  const fit = btn('gv-chip', 'Reset view');
  fit.onclick = () => look(0.5, -0.8, 0.55);
  tools.append(onlyBtn, first);
  if (hasSupport) tools.append(chip('Highlight supports', '', false, (on) => { uniforms.uFocus.value = on ? 1 : 0; }));
  if (r.tools.length > 1) {
    const by = btn('gv-chip', 'Colour: by type');
    by.onclick = () => {
      uniforms.uByTool.value = uniforms.uByTool.value ? 0 : 1;
      by.textContent = uniforms.uByTool.value ? 'Colour: by filament' : 'Colour: by type';
      fillLegend();
      draw();
    };
    tools.append(by);
  }
  tools.append(fit);

  panel.replaceChildren();
  const said = note(r) + (r.travelCut ? ' Travel moves are left out.' : '');
  if (said.trim()) panel.append(el('p', 'gv-note', said.trim()));
  panel.append(legend, line, slide, tools);
  fillLegend();
  panel.hidden = false;

  const size = new ResizeObserver(() => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    draw();
  });
  size.observe(canvas);
  camera.aspect = (canvas.clientWidth || 1) / (canvas.clientHeight || 1);
  camera.updateProjectionMatrix();
  apply();
  look(0.5, -0.8, 0.55);
  slider.focus({ preventScroll: true });

  return () => {
    cancelAnimationFrame(frame);
    size.disconnect();
    controls.dispose();
    for (const o of [lines, grid, travel]) {
      if (!o) continue;
      o.geometry.dispose();
      o.material.dispose();
    }
    renderer.dispose();
    renderer.forceContextLoss();
    d.onkeydown = null;
  };
}
