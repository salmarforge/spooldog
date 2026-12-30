// A name as outlines: letters from a font's sheet (GET /api/nameplate/glyphs) set in lines, spaced, joined, curved.

import { area, reversed, box, contoursOf, crossesItself, dense, group, inside, moved, overlap, simplify } from './poly.js';
import { fieldOf, levelContours } from './field.js';

const JOIN_MM = 0.15;        // how far script letters swell, so that ones that only touch become one
const TOUCH = 0.02;          // of the letter height: closer than this is touching
const CURVE_ANGLE = 2.4;     // the widest arc a curved name takes, in radians
const ready = new WeakMap();

// A letter's contours with the outer ones counter-clockwise, and what the builder asks of it more than once.
function glyph(sheet, ch) {
  let made = ready.get(sheet);
  if (!made) ready.set(sheet, made = new Map());
  let g = made.get(ch);
  if (g) return g;
  const [adv, ...raw] = sheet.glyphs[ch];
  const big = raw.reduce((a, c) => (Math.abs(area(c)) > Math.abs(a) ? area(c) : a), 0);
  const contours = (big < 0 ? raw.map(reversed) : raw).map((c) => simplify(c, sheet.cap * 0.001, sheet.cap * 0.004)).filter((c) => c.length >= 6);
  g = { adv, contours, tangled: overlap(contours) };
  made.set(ch, g);
  return g;
}

// The thinnest stroke of a letter in font units: the shortest way across, between edges that face each other.
function strokeOf(sheet, ch) {
  const g = glyph(sheet, ch);
  if (g.stroke !== undefined) return g.stroke;
  const parts = g.contours.map((c) => simplify(c, sheet.cap * 0.008));
  const edges = [];
  parts.forEach((c, n) => {
    for (let i = 0; i < c.length; i += 2) {
      const j = (i + 2) % c.length, dx = c[j] - c[i], dy = c[j + 1] - c[i + 1], len = Math.hypot(dx, dy) || 1;
      edges.push({ n, i, of: c.length, ax: c[i], ay: c[i + 1], bx: c[j], by: c[j + 1], ux: dx / len, uy: dy / len, len });
    }
  });
  const foot = (x, y, e) => {
    const t = Math.min(1, Math.max(0, ((x - e.ax) * e.ux + (y - e.ay) * e.uy) / e.len));
    return [e.ax + t * (e.bx - e.ax), e.ay + t * (e.by - e.ay)];
  };
  const solid = (x, y) => parts.reduce((w, c) => w + (inside(x, y, c) ? (area(c) > 0 ? 1 : -1) : 0), 0) > 0;
  const clear = (x, y, d) => edges.every((e) => { const [fx, fy] = foot(x, y, e); return Math.hypot(fx - x, fy - y) >= d; });
  let best = Infinity;
  for (let a = 0; a < edges.length; a++) {
    for (let b = a + 1; b < edges.length; b++) {
      const e = edges[a], f = edges[b];
      if (e.ux * f.ux + e.uy * f.uy > -0.1) continue;
      const apart = (f.i - e.i) / 2, all = e.of / 2;
      if (e.n === f.n && (apart <= 1 || apart >= all - 1)) continue;
      for (const [x, y, to] of [[e.ax, e.ay, f], [e.bx, e.by, f], [f.ax, f.ay, e], [f.bx, f.by, e]]) {
        const [fx, fy] = foot(x, y, to), d = Math.hypot(fx - x, fy - y);
        if (d >= best || d < 1e-6) continue;
        const mx = (x + fx) / 2, my = (y + fy) / 2;
        if (solid(mx, my) && clear(mx, my, 0.45 * d)) best = d;
      }
    }
  }
  g.stroke = best;
  return best;
}

export const missingIn = (sheet, text) => [...new Set([...text].filter((c) => c.trim() && !sheet.glyphs[c]))];

// How far a joined letter has to move left to touch the one before it.
function closing(before, now, most, touch) {
  const a = before.map((c) => dense(c, touch)).flat(), b = now.map((c) => dense(c, touch)).flat();
  let gap = Infinity;
  for (let i = 0; i < b.length; i += 2) {
    for (let j = 0; j < a.length; j += 2) {
      if (Math.abs(a[j + 1] - b[i + 1]) < touch && b[i] - a[j] < gap) gap = b[i] - a[j];
    }
  }
  return gap > 0 && gap < most ? gap + touch : 0;
}

function line(text, sheet, size, { spacing = 0, first = 1 }, out) {
  let pen = 0, prev = '', before = null;
  const contours = [];
  [...text].forEach((ch, i) => {
    const scale = size * (i === 0 ? first : 1) / sheet.cap;
    if (ch === ' ' || !sheet.glyphs[ch]) {
      pen += (sheet.space || sheet.cap * 0.4) * scale + spacing;
      prev = '';
      before = null;
      return;
    }
    const g = glyph(sheet, ch);
    pen += ((sheet.kern && sheet.kern[prev + ch]) || 0) * scale;
    let made = g.contours.map((c) => moved(c, scale, pen, 0));
    if (sheet.script && spacing <= 0 && before && before.length && made.length) {
      const shift = closing(before, made, size * 0.6, size * TOUCH);
      if (shift) { made = made.map((c) => moved(c, 1, -shift, 0)); pen -= shift; }
    }
    contours.push(...made);
    out.tangled = out.tangled || g.tangled;
    if (made.length) out.stroke = Math.min(out.stroke, strokeOf(sheet, ch) * scale);
    before = made;
    pen += g.adv * scale + spacing;
    prev = ch;
  });
  return contours;
}

// The lines under each other, centred on 0, 0: { contours, box, stroke, tangled, script, anchor }.
export function setLines(lines, sheet, { spacing = 0, first = 1, curve = false } = {}) {
  const out = { contours: [], stroke: Infinity, tangled: false, script: !!sheet.script, anchor: null };
  let bottom = null, last = 0;
  lines.forEach(({ text, size }, n) => {
    let made = line(text, sheet, size, { spacing, first: n === 0 ? first : 1 }, out);
    if (!made.length) return;
    if (n === 0 && curve) made = arc(made, size, out);
    const b = box(made);
    const dy = bottom === null ? -b.y1 : bottom - 0.35 * Math.min(size, last) - b.y1;
    bottom = b.y0 + dy;
    last = size;
    out.contours.push(...made.map((c) => moved(c, 1, -(b.x0 + b.x1) / 2, dy)));
  });
  if (!out.contours.length) return out;
  return centred(out);
}

export function centred(out) {
  const b = box(out.contours);
  const cx = (b.x0 + b.x1) / 2, cy = (b.y0 + b.y1) / 2;
  out.contours = out.contours.map((c) => moved(c, 1, -cx, -cy));
  out.box = box(out.contours);
  if (out.radius) out.anchor = [0, out.box.y1 - 2 * out.radius];
  return out;
}

// The line bent over the top of a circle.
function arc(contours, size, out) {
  const b = box(contours), mid = (b.x0 + b.x1) / 2, radius = Math.max(b.w / CURVE_ANGLE, 2 * size);
  out.radius = radius + size / 2;
  return contours.map((c) => {
    const d = dense(c, 0.5), bent = [];
    for (let i = 0; i < d.length; i += 2) {
      const at = (d[i] - mid) / radius;
      bent.push((radius + d[i + 1]) * Math.sin(at), (radius + d[i + 1]) * Math.cos(at) - radius);
    }
    return bent;
  });
}

// Contours as clean groups without overlaps, swelled by `grow` mm.
export function joined(contours, grow = 0) {
  const b = box(contours), band = Math.abs(grow) + 0.3;
  const step = Math.max(0.06, Math.sqrt((b.w + 2 * band) * (b.h + 2 * band) / 260000));
  return group(levelContours(fieldOf(contours, { step, band: grow + 3 * step }), grow, { tol: 0.01, least: 0.04, smallest: 0.08 }));
}

// Letters at their final size, ready to build: as drawn when that is sound, joined when they touch or are swelled.
export function solidLetters(made, bolden = 0) {
  const grow = bolden + (made.script ? JOIN_MM : 0);
  const contours = made.contours.map((c) => simplify(c, 0.008, 0.02)).filter((c) => c.length >= 6 && Math.abs(area(c)) > 1e-3);
  if (!grow && !made.tangled && !overlap(contours)) return group(contours);
  return joined(contours, grow);
}

// A picture as groups. Its holes may run into each other, like eyes into a mouth: those are made one first.
export function picture(contours, bolden = 0) {
  const holes = contours.filter((c) => area(c) < 0).map(reversed);
  const whole = overlap(holes) ? [...contours.filter((c) => area(c) > 0), ...joined(holes).map((g) => reversed(g.outer))] : contours;
  return bolden ? joined(whole, bolden) : group(whole);
}

export const grown = (groups, mm) => joined(contoursOf(groups), mm);
export { crossesItself };
