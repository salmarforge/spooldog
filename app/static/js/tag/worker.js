// Builds tags beside the page, so typing, sliders and the 3D view stay smooth. Fonts and icons load once.

import { build } from './build.js';
import { ahead } from './shapes.js';
import { drawable, Mesh } from './solid.js';
import { openScad, pack, pressIn } from './files.js';

const kept = new Map();       // what the server gave, by address; a failed one is asked again
function get(url, options) {
  const key = url + (options ? options.body : '');
  if (!kept.has(key)) {
    const asked = fetch(url, options).then(async (r) => {
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw Object.assign(new Error(j.message || j.error || `The server said ${r.status}.`), { said: true });
      return j;
    });
    kept.set(key, asked);
    asked.catch(() => kept.delete(key));
  }
  return kept.get(key);
}

const sheets = new Map();
async function sheet(id, text) {
  const url = '/api/nameplate/glyphs?id=' + encodeURIComponent(id);
  if (!sheets.has(id)) sheets.set(id, await get(url));
  const have = sheets.get(id);
  if (!have.whole && [...text].some((c) => c.trim() && !have.glyphs[c])) {       // letters past the usual ones
    const more = await get(url + '&more=1');
    sheets.set(id, { ...have, whole: true, glyphs: { ...more.glyphs, ...have.glyphs }, kern: { ...more.kern, ...have.kern } });
  }
  return sheets.get(id);
}

const logos = new Map();
async function icon(spec) {
  const i = spec.icon;
  if (!i || i.side === 'none') return null;
  if (i.kind === 'svg') {
    if (!logos.has(i.svg)) logos.set(i.svg, (await get('/api/nameplate/icon', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ svg: i.svg }) })).groups);
    return logos.get(i.svg);
  }
  const found = (await get('/api/nameplate/icons')).icons.find((x) => x.name === i.name);
  return found ? found.groups : null;
}

const codes = new Map();
async function code(text) {
  if (!codes.has(text)) codes.set(text, (await get('/api/nameplate/qr?text=' + encodeURIComponent(text))).grid);
  return codes.get(text);
}

// All a tag needs. A code that is still on its way does not hold up the rest: the tag comes without it first.
async function needs(spec, wait) {
  const words = (spec.lines || []).map((l) => l.text).join('');
  const back = spec.back ? spec.back.lines.join('') : '';
  const [font, backFont, groups] = await Promise.all([sheet(spec.font || 'atkinson', words), back ? sheet('atkinson', back) : null, icon(spec)]);
  const qr = spec.qr ? codes.get(spec.qr) || (wait ? await code(spec.qr) : null) : null;
  return { font, backFont, icon: groups, qr };
}

// The bottoms of the cuts in the back, a hair in front of the real ones: the view gives them their own shade, because a
// shallow cut seen straight on does not show.
function floors({ cuts }) {
  const m = new Mesh();
  for (const c of cuts) if (c.z0 === 0 && !c.flush) for (const g of c.groups) { const all = [g.outer, ...g.holes]; m.face(all, all.map((o) => m.level(o, c.z1 - 0.01)), false); }
  return m;
}

const facts = ({ bodies, flat, ...rest }) => ({ ...rest, cm3: Object.fromEntries(Object.entries(bodies).map(([k, m]) => [k, m.volume() / 1000])) });

function show(id, spec, res, more) {
  const began = performance.now();
  const model = build(spec, res);
  if (!model.ok) {
    if (model.detail) console.warn(model.detail);
    return postMessage({ id, done: !more, error: model.error });
  }
  const parts = [];
  for (const [role, mesh] of [...Object.entries(model.bodies), ['floor', floors(model.flat)]]) if (!mesh.empty) parts.push({ role, ...drawable(mesh) });
  const buffers = parts.flatMap((p) => [p.pos.buffer, p.nor.buffer]);
  return postMessage({ id, done: !more, parts, facts: facts(model), ms: performance.now() - began }, buffers);
}

// A tag seen from the front, as SVG paths: the plate, the fields and the name.
function thumb({ outer, through, fields, letters }) {
  const d = (list) => list.map((c) => {
    let path = '';
    for (let i = 0; i < c.length; i += 2) path += `${i ? 'L' : 'M'}${c[i].toFixed(1)} ${(-c[i + 1]).toFixed(1)}`;
    return path + 'Z';
  }).join('');
  let x = Infinity, y = Infinity, right = -Infinity, low = -Infinity;
  for (let i = 0; i < outer.length; i += 2) {
    x = Math.min(x, outer[i]); right = Math.max(right, outer[i]); y = Math.min(y, -outer[i + 1]); low = Math.max(low, -outer[i + 1]);
  }
  return {
    box: [x, y, right - x, low - y].map((v) => v.toFixed(1)).join(' '),
    plate: d([outer, ...through]), field: d(fields || []), name: d(letters.flatMap((g) => [g.outer, ...g.holes])), inlay: !!fields,
  };
}

async function answer({ id, job, spec, specs, header, tol, colours }) {
  if (job === 'thumbs') {
    for (const s of specs) {
      const model = build(s, await needs(s, true));
      if (model.ok) postMessage({ id, shape: s.shape, thumb: thumb(model.flat) });
    }
    return void postMessage({ id, done: true });
  }
  if (job === 'show') {
    const res = await needs(spec, false);
    const later = !!spec.qr && !res.qr;
    show(id, spec, res, later);
    if (later) show(id, spec, { ...res, qr: await code(spec.qr) }, false);
    return;
  }
  if (job === 'pack') {
    const models = [], notes = [];
    for (const { name, spec: s } of specs) {
      const model = build(s, await needs(s, true));
      const wrong = model.ok ? model.problem : model.error;
      if (wrong) return void postMessage({ id, done: true, error: specs.length > 1 ? `${name}: ${wrong}` : wrong });
      notes.push(facts(model));
      models.push({ name, model });
    }
    const body = pack(models, header);
    return void postMessage({ id, done: true, body, notes }, [body]);
  }
  // press-in parts are a flat plate and loose letters: no rim and no inner field
  const made = job === 'parts' ? { ...spec, inlay: false, border: undefined, outline: undefined } : spec;
  const model = build(made, await needs(made, true));
  if (!model.ok || model.problem) return void postMessage({ id, done: true, error: model.error || model.problem });
  const paint = job === 'parts' && model.flat.cuts.some((c) => c.flush);
  postMessage({ id, done: true, paint, file: job === 'parts' ? pressIn(model, tol) : openScad(model, colours, spec.outline && spec.outline.colour) });
}

let idle = 0;
const prepare = () => { idle = ahead() ? setTimeout(prepare, 30) : -1; };      // between two changes, so that no first pick of a shape waits

onmessage = async ({ data }) => {
  try { await answer(data); } catch (e) {
    const plain = e.said || /^(The plate|Press-in|This shape)/.test(e.message);
    if (!plain) console.warn(e);
    postMessage({ id: data.id, done: true, error: plain ? e.message : 'Could not reach the server. The preview tries again with your next change.', again: !plain });
  }
  if (!idle) idle = setTimeout(prepare, 100);
};
