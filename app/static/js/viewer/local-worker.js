// Reads an STL, OBJ or 3MF opened from the device, off the page's thread. The server never sees the file.

const MAX_TRIANGLES = 4_000_000;

class Refused extends Error {}
const tooBig = () => new Refused('This model is too big to open here. Add it to your library to see it.');
const damaged = () => new Refused('This file could not be read. It may be damaged.');

function check(triangles) {
  if (triangles > MAX_TRIANGLES) throw tooBig();
}

// ------------------------------------------------------------------ STL
function readStl(buf) {
  const dv = new DataView(buf);
  const n = buf.byteLength >= 84 ? dv.getUint32(80, true) : 0;
  const binary = buf.byteLength >= 84 && (buf.byteLength === 84 + n * 50 || !/^\s*solid[\s\S]*?facet/.test(new TextDecoder().decode(buf.slice(0, 1024))));
  if (binary) {
    check(n);
    if (buf.byteLength < 84 + n * 50) throw damaged();
    const pos = new Float32Array(n * 9);
    for (let t = 0; t < n; t++) {
      for (let i = 0; i < 9; i++) pos[t * 9 + i] = dv.getFloat32(84 + t * 50 + 12 + i * 4, true);
    }
    return pos;
  }
  const out = [];
  const re = /vertex\s+(\S+)\s+(\S+)\s+(\S+)/g;
  const text = new TextDecoder().decode(buf);
  for (let m; (m = re.exec(text));) {
    out.push(+m[1], +m[2], +m[3]);
    if (out.length > MAX_TRIANGLES * 9) throw tooBig();
  }
  return Float32Array.from(out.slice(0, out.length - (out.length % 9)));
}

// ------------------------------------------------------------------ OBJ
function readObj(buf) {
  const v = [];
  const out = [];
  for (const line of new TextDecoder().decode(buf).split('\n')) {
    const p = line.trim().split(/\s+/);
    if (p[0] === 'v') v.push([+p[1], -p[3], +p[2]]);      // OBJ is usually Y-up, print files are Z-up
    else if (p[0] === 'f') {
      const ids = p.slice(1).map((s) => { const i = parseInt(s, 10); return v[i < 0 ? v.length + i : i - 1]; });
      if (ids.some((x) => !x)) throw damaged();
      for (let i = 1; i + 1 < ids.length; i++) out.push(...ids[0], ...ids[i], ...ids[i + 1]);
      if (out.length > MAX_TRIANGLES * 9) throw tooBig();
    }
  }
  return Float32Array.from(out);
}

// ------------------------------------------------------------------ 3MF: a zip of XML files
const MAX_PART = 400 * 1024 * 1024;

async function unzip(buf) {
  const dv = new DataView(buf);
  let end = buf.byteLength - 22;
  while (end >= 0 && dv.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw damaged();
  const entries = new Map();
  let at = dv.getUint32(end + 16, true);
  for (let i = dv.getUint16(end + 10, true); i > 0; i--) {
    if (dv.getUint32(at, true) !== 0x02014b50) throw damaged();
    const nameLength = dv.getUint16(at + 28, true);
    const name = new TextDecoder().decode(new Uint8Array(buf, at + 46, nameLength));
    entries.set(name, { method: dv.getUint16(at + 10, true), packed: dv.getUint32(at + 20, true), size: dv.getUint32(at + 24, true), local: dv.getUint32(at + 42, true) });
    at += 46 + nameLength + dv.getUint16(at + 30, true) + dv.getUint16(at + 32, true);
  }
  return async (name) => {
    const e = entries.get(name.replace(/^\//, ''));
    if (!e) return null;
    if (e.size > MAX_PART) throw tooBig();
    const start = e.local + 30 + dv.getUint16(e.local + 26, true) + dv.getUint16(e.local + 28, true);
    let bytes = new Uint8Array(buf, start, e.packed);
    if (e.method === 8) {
      const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
      bytes = new Uint8Array(await new Response(stream).arrayBuffer());
    } else if (e.method !== 0) throw damaged();
    return new TextDecoder().decode(bytes);
  };
}

const attrs = (s) => Object.fromEntries([...s.matchAll(/([\w:.-]+)\s*=\s*"([^"]*)"/g)].map((m) => [m[1].replace(/^\w+:/, ''), m[2]]));
const UNITS = { micron: 0.001, millimeter: 1, centimeter: 10, inch: 25.4, foot: 304.8, meter: 1000 };
const IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0];
const matrix = (s) => { const m = (s || '').trim().split(/\s+/).map(Number); return m.length === 12 && m.every(Number.isFinite) ? m : IDENTITY; };

// 3MF's row vectors: p' = p · M, then the last row moves it. a is applied first.
function combine(a, b) {
  const out = [];
  for (let r = 0; r < 4; r++) {
    for (let c = 0; c < 3; c++) {
      out.push(a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c] + (r === 3 ? b[9 + c] : 0));
    }
  }
  return out;
}

function parseModel(xml) {
  const objects = new Map();
  for (const m of xml.matchAll(/<(?:\w+:)?object\b([^>]*)>([\s\S]*?)<\/(?:\w+:)?object>/g)) {
    const [, head, body] = m;
    const verts = [];
    for (const x of body.matchAll(/<(?:\w+:)?vertex\b([^>]*?)\/?>/g)) { const a = attrs(x[1]); verts.push(+a.x, +a.y, +a.z); }
    const tris = [];
    for (const x of body.matchAll(/<(?:\w+:)?triangle\s([^>]*?)\/?>/g)) { const a = attrs(x[1]); tris.push(+a.v1, +a.v2, +a.v3); }
    const parts = [...body.matchAll(/<(?:\w+:)?component\b([^>]*?)\/?>/g)].map((x) => attrs(x[1]));
    objects.set(attrs(head).id, { verts, tris, parts });
  }
  const items = [...xml.matchAll(/<(?:\w+:)?item\b([^>]*?)\/?>/g)].map((x) => attrs(x[1])).filter((a) => a.printable !== '0');
  const unit = /<(?:\w+:)?model\b[^>]*\bunit="(\w+)"/.exec(xml);
  return { objects, items, unit: UNITS[unit && unit[1]] || 1 };
}

async function read3mf(buf) {
  const file = await unzip(buf);
  const rels = await file('_rels/.rels');
  const target = rels && /Target="([^"]+\.model)"/i.exec(rels);
  const root = target ? target[1] : '3D/3dmodel.model';
  const models = new Map();
  const load = async (path) => {
    const key = path.replace(/^\//, '');
    if (!models.has(key)) {
      const xml = await file(key);
      if (xml === null) throw damaged();
      models.set(key, parseModel(xml));
    }
    return models.get(key);
  };
  const top = await load(root);
  const out = [];
  let count = 0;
  const place = async (path, id, m, depth) => {
    if (depth > 8) throw damaged();
    const o = (await load(path)).objects.get(id);
    if (!o) return;
    count += o.tris.length / 3;
    check(count);
    for (const i of o.tris) {
      const x = o.verts[i * 3], y = o.verts[i * 3 + 1], z = o.verts[i * 3 + 2];
      for (let c = 0; c < 3; c++) out.push((x * m[c] + y * m[3 + c] + z * m[6 + c] + m[9 + c]) * top.unit);
    }
    for (const part of o.parts) await place(part.path || path, part.objectid, combine(matrix(part.transform), m), depth + 1);
  };
  for (const item of top.items) await place(item.path || root, item.objectid, matrix(item.transform), 0);
  return Float32Array.from(out);
}

export async function readModel(buf, name) {
  const ext = name.toLowerCase().split('.').pop();
  const pos = ext === 'stl' ? readStl(buf) : ext === 'obj' ? readObj(buf) : await read3mf(buf);
  const n = pos.length / 9;
  if (!n) throw new Refused('There is no model in this file.');
  if (!pos.every(Number.isFinite)) throw damaged();
  return { pos, groups: [{ start: 0, count: n, slot: 0, hex: null, name: '' }], n, total: n };
}

if (typeof self !== 'undefined' && self.postMessage) {
  self.onmessage = async ({ data: { buf, name } }) => {
    try {
      const model = await readModel(buf, name);
      self.postMessage({ model }, [model.pos.buffer]);
    } catch (e) {
      self.postMessage({ error: (e instanceof Refused ? e : damaged()).message });
    }
  };
}
