// The tag beside the nameplate form: one 3D view that turns with mouse or finger and follows every change at once.
// A worker (tag/worker.js) builds the tag; the same bodies are saved and downloaded. Under it the size, the
// filament's weight and price, and advice.

import { fmtCost } from './utils.js';

const DENSITY = { PLA: 1.24, PETG: 1.27, TPU: 1.21, ABS: 1.04, ASA: 1.07 };   // g per cm³
const FACE = [-0.13, -0.3, 1];     // where the view starts: a little from below and the left, so the letters show their height
const FAR = 330;

const node = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
};

// One builder for the page: asks go in order, and an answer finds its asker by number.
function builder() {
  let worker = null, last = 0;
  const waiting = new Map();
  const fail = () => {
    for (const w of waiting.values()) w({ done: true, error: 'This browser could not build the tag. Reload the page and try again.' });
    waiting.clear();
    worker = null;
  };
  return (job, hear) => {
    if (!worker) {
      worker = new Worker(new URL('./tag/worker.js', import.meta.url), { type: 'module' });
      worker.onmessage = ({ data }) => {
        const w = waiting.get(data.id);
        if (data.done) waiting.delete(data.id);
        if (w) w(data);
      };
      worker.onerror = fail;
    }
    const id = ++last;
    waiting.set(id, hear);
    worker.postMessage({ id, ...job });
  };
}

export function createLive(read) {
  const view = node('div', 'np-view');
  const canvas = node('canvas');
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', 'The tag in 3D. Drag to turn it.');
  const over = node('button', 'mini np-over', 'Turn over');
  over.type = 'button';
  const middle = node('button', 'mini np-over np-middle', 'Centre the text');
  middle.type = 'button';
  middle.hidden = true;
  const note = node('p', 'np-view-note', 'Building the preview…');
  view.append(canvas, over, middle, note);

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
  const notes = node('div', 'np-notes');
  notes.append(which, warnings);

  const ask = builder();
  let inches = false;
  try { inches = localStorage.getItem('nameplateUnit') === 'in'; } catch { /* mm */ }
  let shown = null;     // the facts of the tag in the view
  let colours = {};
  let asked = '';       // the spec last sent, so an unchanged form asks nothing
  let busy = false;
  let queued = false;
  let gl = null;

  const paintFacts = () => {
    const s = shown && shown.size_mm;
    const n = (v) => (inches ? (v / 25.4).toFixed(2) : String(Math.round(v * 10) / 10));
    size.textContent = s ? `${n(s[0])} × ${n(s[1])} × ${n(s[2])} ${inches ? 'in' : 'mm'}` : '';
    const { spools, many } = read.facts();
    let total = 0;
    let cost = 0;
    let priced = true;
    for (const [role, cm3] of Object.entries(shown ? shown.cm3 : {})) {
      if (!cm3) continue;
      // on a designed tag the letters are the plate's colour and the inner field is the second
      const spool = spools[role === 'plate' || (role === 'text' && shown.inlay) ? 0 : 1];     // else an outline counts as the letters'
      const g = cm3 * (DENSITY[String((spool && spool.material) || '').toUpperCase()] || DENSITY.PLA);
      total += g;
      if (spool && spool.per_g != null) cost += g * spool.per_g;
      else priced = false;
    }
    grams.textContent = total ? `${total.toFixed(1)} g${many ? ' each' : ''}` : '';
    price.textContent = total && priced ? `about ${fmtCost(cost)}` : '';
  };
  size.onclick = () => {
    inches = !inches;
    try { localStorage.setItem('nameplateUnit', inches ? 'in' : 'mm'); } catch { /* for this visit only */ }
    paintFacts();
  };

  // ---- the view
  const loading = (async () => {
    const [THREE, { OrbitControls }] = await Promise.all([import('three'), import('../vendor/OrbitControls.js')]);
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(20, 1, 20, 2000);
    camera.position.set(...FACE).setLength(FAR);
    const controls = new OrbitControls(camera, canvas);
    Object.assign(controls, { enablePan: false, enableDamping: true, dampingFactor: 0.12, minDistance: FAR / 4, maxDistance: FAR * 1.6, rotateSpeed: 0.6 });
    // the lights go with the eye, so the back is lit like the front
    const rig = new THREE.Group();
    const sky = new THREE.HemisphereLight(0xffffff, 0x8a8f99, 1.35);
    const sun = new THREE.DirectionalLight(0xffffff, 2.1);
    sun.position.set(-90, 130, 40);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    Object.assign(sun.shadow.camera, { left: -62, right: 62, top: 62, bottom: -62, near: 10, far: 700 });
    sun.shadow.bias = -0.0006;
    sun.shadow.normalBias = 0.12;
    sun.shadow.radius = 3;
    sun.target.position.set(0, 0, -FAR);
    const fill = new THREE.DirectionalLight(0xffffff, 0.5);
    fill.position.set(120, -20, 60);
    fill.target.position.set(0, 0, -FAR);
    rig.add(sun, sun.target, fill, fill.target);
    camera.add(rig);
    scene.add(sky, camera);
    const tag = new THREE.Group();
    scene.add(tag);
    const paint = (dark) => new THREE.MeshStandardMaterial({ roughness: 0.62, metalness: 0, envMapIntensity: 0, ...(dark ? { color: '#444' } : {}) });
    gl = { THREE, renderer, scene, camera, controls, tag, scale: 0, want: 0, spin: null, mats: { plate: paint(), text: paint(), outline: paint(), floor: paint(true) } };
    dragText();
    controls.addEventListener('change', draw);
    controls.addEventListener('start', () => { gl.spin = null; });
    new ResizeObserver(resize).observe(view);
    resize();
  })().catch(() => { over.hidden = true; note.textContent = 'This browser cannot draw the 3D preview. Size and weight are still shown.'; });

  let frame = 0;
  function draw() {
    if (!frame && gl) frame = requestAnimationFrame(paintFrame);
  }

  function paintFrame() {
    frame = 0;
    if (!gl.tag.children.length || !view.clientWidth) return;
    // a tag that grows or shrinks eases to its new size on screen instead of jumping
    if (gl.scale !== gl.want) {
      const next = gl.scale + (gl.want - gl.scale) * 0.3;
      gl.scale = !gl.scale || Math.abs(next / gl.want - 1) < 0.002 ? gl.want : next;
      gl.tag.scale.setScalar(gl.scale);
      draw();
    }
    if (gl.spin) turn();
    gl.controls.update();
    middle.hidden = !(gl.camera.position.z < 0 && shown && shown.back_text && read.placed());
    gl.renderer.render(gl.scene, gl.camera);
  }

  function resize() {
    const w = view.clientWidth, h = view.clientHeight;
    if (!w || !h) return;
    gl.renderer.setSize(w, h, false);
    gl.camera.aspect = w / h;
    gl.camera.updateProjectionMatrix();
    fit();
    // at once: a canvas is empty after its size changes
    cancelAnimationFrame(frame);
    gl.scale = gl.want;
    gl.tag.scale.setScalar(gl.scale || 1);
    paintFrame();
  }

  function fit() {
    if (!shown) return;
    const high = 2 * FAR * Math.tan(Math.PI / 18) * 0.84;
    gl.want = Math.min(high / shown.size_mm[1], high * gl.camera.aspect / shown.size_mm[0], 14);
  }

  // Over to the other side, round the upright axis.
  over.onclick = () => {
    if (!gl) return;
    const { x, y, z } = gl.camera.position;
    const from = Math.atan2(x, z);
    const back = z < 0;
    gl.spin = { from, to: back ? Math.atan2(FACE[0], FACE[2]) : Math.PI + Math.atan2(FACE[0], FACE[2]), flat: Math.hypot(x, z), y, at: performance.now() };
    if (gl.spin.to - from > Math.PI) gl.spin.from += 2 * Math.PI;
    draw();
  };
  function turn() {
    const s = gl.spin, t = Math.min(1, (performance.now() - s.at) / 450), e = t * t * (3 - 2 * t);
    const a = s.from + (s.to - s.from) * e;
    gl.camera.position.set(Math.sin(a) * s.flat, s.y, Math.cos(a) * s.flat);
    if (t === 1) gl.spin = null;
    draw();
  }

  // ---- the text on the back goes where it is dragged; the builder keeps it on the tag and off the hole
  function dragText() {
    const { THREE, camera, controls } = gl;
    const ray = new THREE.Raycaster(), plane = new THREE.Plane(new THREE.Vector3(0, 0, 1)), hit = new THREE.Vector3();
    let held = null;
    // the pointer on the tag's back, in the tag's mm; null when the front is showing
    const point = (e) => {
      if (camera.position.z >= 0 || !shown || !gl.scale) return null;
      const r = canvas.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2((e.clientX - r.left) / r.width * 2 - 1, 1 - (e.clientY - r.top) / r.height * 2), camera);
      plane.constant = shown.size_mm[2] / 2 * gl.scale;
      return ray.ray.intersectPlane(plane, hit) && { x: hit.x / gl.scale, y: hit.y / gl.scale };
    };
    const onText = (e) => {
      const p = point(e), t = p && shown.back_text;
      if (!t) return null;
      const slack = (e.pointerType === 'touch' ? 12 : 4) / (canvas.clientHeight / (2 * FAR * Math.tan(Math.PI / 18))) / gl.scale;
      return Math.abs(p.x - t.x) <= t.w / 2 + slack && Math.abs(p.y - t.y) <= t.h / 2 + slack ? { x: p.x - t.x, y: p.y - t.y, id: e.pointerId } : null;
    };
    // before the turning takes the pointer
    canvas.addEventListener('pointerdown', (e) => {
      if (held || e.button || !e.isPrimary) return;
      held = onText(e);
      if (!held) return;
      gl.spin = null;
      controls.enabled = false;
      canvas.setPointerCapture(e.pointerId);
      e.stopImmediatePropagation();
    }, true);
    canvas.addEventListener('pointermove', (e) => {
      if (!held) {
        if (e.pointerType === 'mouse' && !e.buttons) canvas.classList.toggle('np-move', !!onText(e));
        return;
      }
      if (e.pointerId !== held.id) return;
      const p = point(e), t = shown && shown.back_text;
      if (!p || !t) return;
      const [x0, y0, w, h] = t.plate;
      let x = p.x - held.x - (x0 + w / 2);
      if (Math.abs(x) < 0.5) x = 0;             // the middle is easy to find again
      const side = (v) => Math.round(Math.max(-1, Math.min(1, v)) * 1000) / 1000;
      read.placeBack([side(-x * 2 / w) || 0, side((p.y - held.y - (y0 + h / 2)) * 2 / h) || 0]);
      schedule();
    });
    const drop = (e) => {
      if (!held || e.pointerId !== held.id) return;
      held = null;
      controls.enabled = true;
    };
    canvas.addEventListener('pointerup', drop);
    canvas.addEventListener('pointercancel', drop);
  }
  middle.onclick = () => { read.placeBack(null); schedule(); };

  function paintColours() {
    if (!gl) return;
    const m = gl.mats;
    m.plate.color.set(colours.plate);
    m.floor.color.set(colours.plate);
    // the bottom of a cut is in its own shade; on a dark plate only a lighter one shows
    const { r, g, b } = m.floor.color;
    if (0.2 * r + 0.7 * g + 0.1 * b > 0.12) m.floor.color.multiplyScalar(0.42);
    else m.floor.color.lerp(new gl.THREE.Color('#fff'), 0.45);
    m.text.color.set(colours.text);
    m.outline.color.set(colours.outline || colours.text);
    draw();
  }

  function swap(parts) {
    const { THREE, tag, mats } = gl;
    for (const old of tag.children) old.geometry.dispose();
    tag.clear();
    for (const p of parts) {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(p.pos, 3));
      geo.setAttribute('normal', new THREE.BufferAttribute(p.nor, 3));
      const mesh = new THREE.Mesh(geo, mats[p.role]);
      mesh.position.z = -shown.size_mm[2] / 2;
      mesh.castShadow = mesh.receiveShadow = true;
      tag.add(mesh);
    }
    fit();
    draw();
  }

  const say = (text) => {
    note.textContent = text;
    note.hidden = !text;
  };

  // ---- following the form. Only the newest state is built: what was typed meanwhile goes in one step.
  function run() {
    queued = false;
    if (!el.isConnected) return;
    const job = read.spec();
    which.textContent = job.caption;
    which.hidden = !job.caption;
    colours = { ...job.spec.colours, outline: job.spec.outline && job.spec.outline.colour };
    paintColours();
    paintFacts();
    const { colours: _c, outline, ...rest } = job.spec;      // a colour changes no shape
    const key = JSON.stringify({ ...rest, outline: outline && outline.w_mm });
    if (busy || key === asked) return;
    busy = true;
    asked = key;
    const sent = performance.now();
    ask({ job: 'show', spec: job.spec }, async (got) => {
      if (key !== asked) return;        // the code for the back of a tag that has changed since
      if (got.error) {
        say(got.error);
        warnings.replaceChildren();
        if (got.again) asked = '';
      } else {
        await loading;
        shown = got.facts;
        if (gl) { swap(got.parts); say(''); }
        const told = [shown.problem, ...read.warnings(shown)].filter(Boolean);
        if (told.join() !== warnings.dataset.told) {
          warnings.dataset.told = told.join();
          warnings.replaceChildren(...told.map((t) => node('li', '', t)));
        }
        paintFacts();
        Object.assign(view.dataset, { built: got.ms.toFixed(1), took: (performance.now() - sent).toFixed(1) });
      }
      busy = false;
      if (!got.again) run();
    });
  }

  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(run);
  }

  // The finished tag or tags for the server, or a file made here: { body, notes }, { file } or { error }.
  const make = (job) => new Promise((resolve) => { ask(job, resolve); });

  return { el, notes, schedule, paintFacts, make, ask };
}
