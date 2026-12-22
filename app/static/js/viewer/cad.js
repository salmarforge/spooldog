// Model viewer: STEP files. The worker that reads them is loaded only when one is opened.

import * as THREE from 'three';
import { $, cfg, DEFAULT_COLOUR, enc, thumbUrl } from '../utils.js';
import { V } from './state.js';

const MAX_BYTES = 15 * 1024 * 1024;     // reading takes about 70 times the file's size in memory
const MAX_SECONDS = 90;
const MESSAGES = {
  'too big': 'This CAD file is too big to show in the browser. Export it as 3MF or STL from your CAD program.',
  damaged: 'The file could not be read. It may be damaged.',
};

function read(buf) {
  return new Promise((resolve, reject) => {
    const w = new Worker(new URL('./step-worker.js', import.meta.url), { type: 'module' });
    const done = (fn, v) => {
      clearTimeout(timer);
      w.terminate();
      V.stopCad = null;
      fn(v);
    };
    const timer = setTimeout(() => done(reject, new Error(MESSAGES['too big'])), MAX_SECONDS * 1000);
    V.stopCad = () => done(resolve, null);
    w.onmessage = (e) => {
      const d = e.data;
      if (d.progress !== undefined) {
        $('vbar').firstChild.style.width = (100 * d.progress).toFixed(0) + '%';
      } else if (d.error) done(reject, new Error(MESSAGES[d.error]));
      else done(resolve, d.model);
    };
    w.onerror = () => done(reject, new Error('This browser could not start the CAD reader.'));
    w.postMessage(buf, [buf]);
  });
}

export async function readCad(path, token, fetchWithProgress) {
  const buf = await fetchWithProgress('/raw?path=' + enc(path), token, MAX_BYTES, MESSAGES['too big']);
  if (!buf || token !== V.loadToken) return null;
  $('vmsg').textContent = 'Reading the CAD file…';
  $('vbar').firstChild.style.width = '0';
  return read(buf);
}

export async function readLocalCad(file) {
  if (file.size > MAX_BYTES) throw new Error(MESSAGES['too big']);
  $('vmsg').textContent = 'Reading the CAD file…';
  return read(await file.arrayBuffer());
}

// The card's picture: drawn once, from the file's own colours, and kept by the server.
export async function sendPicture(md) {
  if (cfg.demoReadOnly) return;         // the look-only demo keeps nothing
  const url = thumbUrl(md.path, '');
  const have = await fetch(url);
  if (have.status !== 204 || !V.models.includes(md)) return;
  const size = 320;
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  const materials = md.groups.map((g) => new THREE.MeshStandardMaterial({
    color: g.hex || DEFAULT_COLOUR.hex, roughness: 0.6, metalness: 0.05, side: THREE.DoubleSide,
  }));
  try {
    renderer.setSize(size, size, false);
    const scene = new THREE.Scene();
    scene.add(new THREE.HemisphereLight(0xffffff, 0x3a3f47, 1.6));
    const light = new THREE.DirectionalLight(0xffffff, 1.6);
    light.position.set(-1, -0.6, 1.4);
    const mesh = new THREE.Mesh(md.mesh.geometry, materials);
    scene.add(light, mesh);
    const sphere = new THREE.Box3().setFromObject(mesh).getBoundingSphere(new THREE.Sphere());
    const camera = new THREE.PerspectiveCamera(30, 1, sphere.radius / 100, sphere.radius * 20);
    camera.up.set(0, 0, 1);
    const dir = new THREE.Vector3(-0.55, -1, 0.55).normalize();
    camera.position.copy(sphere.center).addScaledVector(dir, sphere.radius / Math.sin(THREE.MathUtils.degToRad(15)));
    camera.lookAt(sphere.center);
    renderer.render(scene, camera);
    const blob = await new Promise((r) => renderer.domElement.toBlob(r, 'image/png'));
    const sent = await fetch('/api/thumb/drawn?path=' + enc(md.path), { method: 'POST', body: blob });
    if (sent.ok) showPicture(md.path, url);
  } finally {
    for (const m of materials) m.dispose();
    renderer.dispose();
    renderer.forceContextLoss();
  }
}

// Cards already on the page asked before there was a picture.
function showPicture(path, url) {
  for (const box of document.querySelectorAll(`a.card[data-path="${CSS.escape(path)}"] .img`)) {
    for (const old of box.querySelectorAll('img')) old.remove();
    const im = document.createElement('img');
    im.alt = '';
    im.className = 'ok';
    im.src = url + '&drawn=1';
    box.prepend(im);
  }
}
