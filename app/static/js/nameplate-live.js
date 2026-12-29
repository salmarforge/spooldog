// The preview beside the nameplate form: front and back in 3D, redrawn a moment after every change, with the size,
// the filament's weight and price, and advice. The old picture stays until the new one is ready.

import { fmtCost } from './utils.js';

const WAIT_MS = 350;
const DENSITY = { PLA: 1.24, PETG: 1.27, TPU: 1.21, ABS: 1.04, ASA: 1.07 };   // g per cm³
const PET_ADVICE = [
  'Print it in PETG or TPU: PLA goes soft in a hot car.',
  'A cat needs a breakaway collar.',
  'Keep a cat’s tag under about 5 g.',
];

const node = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
};

export function createLive(read) {
  const view = node('div', 'np-view');
  const canvas = node('canvas');
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', 'Preview of the front and the back');
  const front = node('span', 'np-side-lab np-front', 'Front');
  const back = node('span', 'np-side-lab np-backlab', 'Back');
  const note = node('p', 'np-view-note', 'Building the preview…');
  view.append(canvas, front, back, note);

  const size = node('button', 'np-fact np-unit');
  size.type = 'button';
  size.title = 'Switch between mm and inches';
  const grams = node('span', 'np-fact');
  const price = node('span', 'np-fact');
  const facts = node('div', 'np-facts');
  facts.append(size, grams, price);
  const el = node('div', 'np-live');
  el.append(view, facts);

  const which = node('p', 'np-hint np-which');
  const warnings = node('ul', 'np-warns');
  warnings.setAttribute('aria-live', 'polite');
  const advice = node('ul', 'np-advice');
  const notes = node('div', 'np-notes');
  notes.append(which, warnings, advice);

  let inches = false;
  try { inches = localStorage.getItem('nameplateUnit') === 'in'; } catch { /* mm */ }
  let shown = null;     // { size_mm, parts, job }
  let asked = '';       // the spec last sent, so an unchanged form asks nothing
  let timer = 0;
  let busy = false;
  let gl = null;        // { THREE, renderer, scene, camera, mesh }
  let glTried = false;

  const paintFacts = () => {
    const s = shown && shown.size_mm;
    const n = (v) => (inches ? (v / 25.4).toFixed(2) : String(Math.round(v * 10) / 10));
    size.textContent = s ? `${n(s[0])} × ${n(s[1])} × ${n(s[2])} ${inches ? 'in' : 'mm'}` : '';
    const { spools, many, pet, cat } = read.facts();
    let total = 0;
    let cost = 0;
    let priced = true;
    for (const p of (shown ? shown.parts : [])) {
      // a colour with no spool of its own (an outline, the floor of cut letters) is counted as the letter spool
      const spool = spools.find((f) => f && f.hex.toUpperCase() === String(p.hex).toUpperCase()) || spools[1];
      const g = p.cm3 * (DENSITY[String((spool && spool.material) || '').toUpperCase()] || DENSITY.PLA);
      total += g;
      if (spool && spool.per_g != null) cost += g * spool.per_g;
      else priced = false;
    }
    grams.textContent = total ? `${total.toFixed(1)} g${many ? ' each' : ''}` : '';
    price.textContent = total && priced ? `about ${fmtCost(cost)}` : '';
    advice.replaceChildren(...(pet ? PET_ADVICE.map((t) => node('li', '', t)) : []));
    const wide = pet && s ? Math.round(s[0]) : 0;
    if (wide > 70) {
      advice.prepend(node('li', 'np-heavy', `This tag is ${wide} mm wide. For a smaller one, put the name on two lines `
        + 'or choose My own width and height.'));
    }
    if (pet && cat && total > 5) advice.prepend(node('li', 'np-heavy', `This one is ${total.toFixed(1)} g, heavy for a cat.`));
  };
  size.onclick = () => {
    inches = !inches;
    try { localStorage.setItem('nameplateUnit', inches ? 'in' : 'mm'); } catch { /* for this visit only */ }
    paintFacts();
  };

  async function initGL() {
    if (glTried) return;
    glTried = true;
    try {
      const THREE = await import('three');
      const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
      renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
      const scene = new THREE.Scene();
      const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 10000);
      const hemi = new THREE.HemisphereLight(0xffffff, 0x3a3f47, 1.6);
      hemi.position.set(0, 0, 1);
      const sun = new THREE.DirectionalLight(0xffffff, 1.4);
      sun.position.set(-0.6, 0.8, 0.5);
      camera.add(sun);
      scene.add(hemi, camera);
      gl = { THREE, renderer, scene, camera, mesh: null };
      new ResizeObserver(() => draw()).observe(view);
    } catch {
      note.textContent = 'This browser cannot draw the 3D preview. Size and weight are still shown.';
    }
  }

  function draw() {
    if (!gl || !gl.mesh) return;
    const w = view.clientWidth;
    const h = view.clientHeight;
    if (!w || !h) return;
    const { renderer, scene, camera, mesh } = gl;
    renderer.setSize(w, h, false);
    const side = w / h > 1.6;            // front and back beside each other, or one above the other
    view.classList.toggle('stacked', !side);
    const vw = side ? w / 2 : w;
    const vh = side ? h : h / 2;
    const bb = mesh.geometry.boundingBox;
    const sx = bb.max.x - bb.min.x;
    const sy = bb.max.y - bb.min.y;
    const mm = Math.max(sx / vw, sy / vh) * 1.14;      // mm per pixel
    camera.left = -vw * mm / 2;
    camera.right = vw * mm / 2;
    camera.top = vh * mm / 2;
    camera.bottom = -vh * mm / 2;
    camera.updateProjectionMatrix();
    renderer.setScissorTest(true);
    const up = shown && shown.faceDown ? -1 : 1;      // face down: the front is the underside
    [up, -up].forEach((z, i) => {
      const x = side ? i * vw : 0;
      const y = side ? 0 : (1 - i) * vh;
      renderer.setViewport(x, y, vw, vh);
      renderer.setScissor(x, y, vw, vh);
      camera.position.set(0, -60, 220 * z);      // turned over left to right
      camera.up.set(0, 1, 0);
      camera.lookAt(0, 0, 0);
      camera.updateMatrixWorld();
      renderer.render(scene, camera);
    });
  }

  // Each colour's volume, measured from a point of its own so that flat patches (the QR preview) add nothing.
  function volumes(m) {
    const p = m.pos;
    return m.groups.map((g) => {
      const at = g.start * 9;
      const [ox, oy, oz] = [p[at], p[at + 1], p[at + 2]];
      let v = 0;
      for (let i = at; i < at + g.count * 9; i += 9) {
        const ax = p[i] - ox, ay = p[i + 1] - oy, az = p[i + 2] - oz;
        const bx = p[i + 3] - ox, by = p[i + 4] - oy, bz = p[i + 5] - oz;
        const cx = p[i + 6] - ox, cy = p[i + 7] - oy, cz = p[i + 8] - oz;
        v += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx);
      }
      return { hex: g.hex, cm3: Math.abs(v) / 6000 };
    });
  }

  function swap(m) {
    if (!gl) return;
    const { THREE, scene } = gl;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(m.pos, 3));
    geo.computeVertexNormals();
    geo.computeBoundingBox();
    const mats = m.groups.map((g, i) => {
      geo.addGroup(g.start * 3, g.count * 3, i);
      return new THREE.MeshStandardMaterial({ color: g.hex || '#888888', side: THREE.DoubleSide, flatShading: true, roughness: 0.8 });
    });
    const mesh = new THREE.Mesh(geo, mats);
    const centre = geo.boundingBox.getCenter(new THREE.Vector3());
    mesh.position.copy(centre).negate();
    if (gl.mesh) {
      scene.remove(gl.mesh);
      gl.mesh.geometry.dispose();
      gl.mesh.material.forEach((x) => x.dispose());
    }
    scene.add(mesh);
    gl.mesh = mesh;
  }

  const say = (text) => {
    note.textContent = text;
    note.hidden = !text;
    view.classList.toggle('old', !!text && !!shown);
  };

  async function run() {
    if (busy || !el.isConnected) return;
    const job = read.spec();
    const body = JSON.stringify(job.spec);
    which.textContent = job.caption;
    which.hidden = !job.caption;
    if (body === asked) { paintFacts(); return; }
    busy = true;
    asked = body;
    let again = 0;
    try {
      await initGL();
      const r = await fetch('/api/nameplate/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body });
      const j = await r.json().catch(() => ({}));
      if (r.status === 429) {
        asked = '';
        again = 2000;
      } else if (!r.ok || !j.key) {
        say(j.message || j.error || 'This plate could not be made.');
        warnings.replaceChildren();
      } else {
        const mesh = await fetch('/api/nameplate/mesh?key=' + encodeURIComponent(j.key));
        if (!mesh.ok) throw new Error(mesh.status);
        const { decode } = await import('./viewer/load.js');
        const m = decode(await mesh.arrayBuffer());
        shown = { size_mm: j.size_mm, parts: volumes(m), faceDown: !!job.spec.face_down };
        swap(m);
        draw();
        if (gl) say('');
        warnings.replaceChildren(...read.warnings(j).map((t) => node('li', '', t)));
        paintFacts();
      }
    } catch {
      asked = '';
      say('Could not reach the server. The preview tries again with your next change.');
    }
    busy = false;
    if (again) schedule(again);
    else if (JSON.stringify(read.spec().spec) !== asked && asked) schedule(0);
  }

  function schedule(ms = WAIT_MS) {
    clearTimeout(timer);
    timer = setTimeout(run, ms);
  }

  return { el, notes, schedule, paintFacts };
}
