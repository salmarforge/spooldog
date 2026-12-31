// What leaves the browser: the bodies packed for the server, press-in parts as a ZIP, and OpenSCAD.

import { reversed } from './poly.js';
import { grown } from './letters.js';
import { Mesh } from './solid.js';

const BACK_MM = 0.6;

// Bodies as the server reads them: the length of a JSON header, the header, then each body's corners (float32) and
// triangles (uint32), in the order of the header.
export function pack(models, header) {
  const items = [], chunks = [];
  for (const { model, name } of models) {
    const bodies = [];
    for (const part of ['plate', 'text', 'outline']) {
      const m = model.bodies[part];
      if (m.empty) continue;
      if (model.face_down) m.over(model.top_mm);
      bodies.push({ part, corners: m.pos.length / 3, triangles: m.tri.length / 3 });
      chunks.push(new Float32Array(m.pos), new Uint32Array(m.tri));
    }
    items.push({ name, bodies, size_mm: model.size_mm, plate_mm: model.plate_mm, outline_top_mm: model.outline_top_mm });
  }
  const head = new TextEncoder().encode(JSON.stringify({ ...header, items }));
  const room = (head.length + 3) & ~3;
  const out = new Uint8Array(4 + room + chunks.reduce((n, c) => n + c.byteLength, 0)).fill(32, 4, 4 + room);
  new DataView(out.buffer).setUint32(0, room, true);
  out.set(head, 4);
  let at = 4 + room;
  for (const c of chunks) { out.set(new Uint8Array(c.buffer), at); at += c.byteLength; }
  return out.buffer;
}

function stl(mesh) {
  const { pos: p, tri: t } = mesh, n = t.length / 3;
  const out = new DataView(new ArrayBuffer(84 + 50 * n));
  out.setUint32(80, n, true);
  for (let f = 0, at = 84; f < n; f++, at += 50) {
    const [a, b, c] = [3 * t[3 * f], 3 * t[3 * f + 1], 3 * t[3 * f + 2]];
    const u = [0, 1, 2].map((k) => p[b + k] - p[a + k]), v = [0, 1, 2].map((k) => p[c + k] - p[a + k]);
    const x = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]], l = Math.hypot(...x) || 1;
    for (let k = 0; k < 3; k++) {
      out.setFloat32(at + 4 * k, x[k] / l, true);
      [a, b, c].forEach((q, m) => out.setFloat32(at + 12 + 12 * m + 4 * k, p[q + k], true));
    }
  }
  return new Uint8Array(out.buffer);
}

function crc(bytes) {
  let c = -1;
  for (const b of bytes) {
    c ^= b;
    for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (c & 1 ? 0xEDB88320 : 0);
  }
  return ~c >>> 0;
}

// A ZIP that only holds its files, without squeezing them.
export function zip(files) {
  const parts = [], index = [];
  let at = 0;
  for (const [name, bytes] of files) {
    const n = new TextEncoder().encode(name), sum = crc(bytes);
    const fields = (sig, extra) => {
      const h = new DataView(new ArrayBuffer(sig === 0x04034b50 ? 30 : 46));
      let o = 4;
      h.setUint32(0, sig, true);
      if (extra) { h.setUint16(4, 20, true); o = 6; }
      [[20, 2], [0x800, 2], [0, 2], [0, 2], [0x21, 2], [sum, 4], [bytes.length, 4], [bytes.length, 4], [n.length, 2], [0, 2]]
        .forEach(([v, s]) => { if (s === 2) h.setUint16(o, v, true); else h.setUint32(o, v, true); o += s; });
      if (extra) h.setUint32(42, at, true);
      return new Uint8Array(h.buffer);
    };
    parts.push(fields(0x04034b50, false), n, bytes);
    index.push(fields(0x02014b50, true), n);
    at += 30 + n.length + bytes.length;
  }
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, index.reduce((s, b) => s + b.length, 0), true);
  end.setUint32(16, at, true);
  return new Blob([...parts, ...index, end.buffer], { type: 'application/zip' });
}

// A plate with a recess, and loose letters that press into it.
export function pressIn(model, tol) {
  const f = model.flat;
  if (f.rim) throw new Error('Press-in parts come without a raised border. Turn the border off.');
  const depth = Math.min(1, f.thick - 1);
  if (depth < 0.4) throw new Error('The plate is too thin for a recess. Make it at least 1.4 mm.');
  const plate = new Mesh().plate(f.outer, f.through, [...f.cuts.filter((c) => c.z1 < f.thick - depth),
    { groups: tol ? grown(f.letters, tol) : f.letters, z0: f.thick - depth, z1: f.thick }], [[0, 0], [f.thick, 0]]);
  for (const g of f.fills) plate.extrude(g, 0, BACK_MM);
  const loose = new Mesh();
  for (const g of f.letters) loose.extrude(g, 0, depth + f.raise);
  return zip([['plate.stl', stl(plate)], ['letters.stl', stl(loose)], ['README.txt', new TextEncoder().encode(
    'Print plate.stl in one colour and letters.stl in another, both as they lie.\n'
    + `Press the letters into the recess. It is ${depth} mm deep and ${tol} mm wider than each letter.\n`
    + 'If they are too tight, download again with a larger tolerance.\n'
    + (f.cuts.some((c) => c.flush) ? 'The text on the back has no loose letters, they would be too thin to press in: it is cut into the plate, to fill with paint.\n' : ''))]]);
}

const g2 = (v) => String(Math.round(v * 1000) / 1000);
function polygon(contours) {
  const pts = [], paths = [];
  for (const c of contours) {
    paths.push(`[${Array.from({ length: c.length / 2 }, (_, i) => pts.length + i).join(',')}]`);
    for (let i = 0; i < c.length; i += 2) pts.push(`[${g2(c[i])},${g2(c[i + 1])}]`);
  }
  return `polygon(points=[${pts.join(',')}], paths=[${paths.join(',')}]);`;
}

// The outlines as modules and the thicknesses as variables.
export function openScad(model, colours, outlineColour) {
  const f = model.flat;
  const shape = (g) => polygon([g.outer, ...g.holes]);
  const module = (name, groups) => `module ${name}() {\n${groups.map((g) => `  ${shape(g)}\n`).join('')}}\n`;
  const deckLetters = f.cuts.find((c) => c.z1 >= f.deck);      // cut in or flush: the letters open the front
  const rise = f.outlineTop ? f.outlineTop - f.deck : 0;
  const out = ['// Nameplate. Edit the thicknesses and render.\n', `plate_mm = ${g2(f.deck)};\ntext_mm = ${g2(f.raise)};\n`,
    module('plate_outline', [{ outer: f.outer, holes: f.through }]), module('letters', f.letters)];
  const backCuts = f.cuts.filter((c) => c !== deckLetters);
  out.push(`color("${colours.plate}") {\n  difference() {\n    linear_extrude(plate_mm) plate_outline();\n`,
    ...backCuts.map((c) => `    translate([0,0,-0.01]) linear_extrude(${g2(c.z1 + 0.01)}) {\n${c.groups.map((g) => `      ${shape(g)}\n`).join('')}    }\n`),
    deckLetters ? `    translate([0,0,${g2(deckLetters.z0)}]) linear_extrude(plate_mm) letters();\n` : '', '  }\n');
  if (f.fills.length) out.push(`  linear_extrude(${BACK_MM}) {\n${f.fills.map((g) => `    ${shape(g)}\n`).join('')}  }\n`);
  out.push('}\n');
  for (const c of backCuts) if (c.flush) out.push(`color("${colours.text}") linear_extrude(${BACK_MM}) {\n${c.groups.map((g) => `  ${shape(g)}\n`).join('')}}\n`);
  if (f.inner) {
    out.push(module('field', f.fields.map((outer) => ({ outer, holes: [] }))),
      `color("${outlineColour}") translate([0,0,plate_mm]) linear_extrude(${g2(rise)}) field();\n`,
      module('rim', [{ outer: f.outer, holes: [reversed(f.inner), ...f.through] }]),
      `color("${colours.text}") translate([0,0,plate_mm]) linear_extrude(${g2(rise)}+text_mm) rim();\n`);
  }
  if (f.behind) out.push(module('outline', f.behind), `color("${outlineColour}") translate([0,0,plate_mm]) linear_extrude(${g2(rise)}) outline();\n`);
  if (f.rim) {
    out.push(module('border', [{ outer: f.outer, holes: f.ring.map(reversed) }]),
      `color("${f.rim.text ? colours.text : colours.plate}") translate([0,0,plate_mm]) linear_extrude(${g2(f.rim.h)}) border();\n`);
  }
  if (f.flush || f.cut) {
    const [a, b] = f.cut ? [deckLetters.z0, 0.4] : [deckLetters.z0, f.raise];
    out.push(`color("${colours.text}") translate([0,0,${g2(a)}]) linear_extrude(${g2(b)}) letters();\n`);
  } else out.push(`color("${colours.text}") translate([0,0,plate_mm+${g2(rise)}]) linear_extrude(text_mm) letters();\n`);
  return new Blob(out, { type: 'application/octet-stream' });
}
