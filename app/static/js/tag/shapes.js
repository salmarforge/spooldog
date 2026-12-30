// The outlines a tag or plate can have, as data and distances. Every shape is drawn here once: the view, the saved
// file and the downloads all start from it.
//
// Two kinds. A plain shape (rounded, rect, pill, oval) is made in any width and height and keeps its ring hole inside,
// at the end. A drawn shape (circle, bone, paw, …) grows a round tab for the hole, so nothing is punched through it.

import { box, moved } from './poly.js';
import { bar, fieldOf, levelContours, melt } from './field.js';

const ellipse = (cx, cy, rx, ry, turnBy = 0) => {
  const out = [], c = Math.cos(turnBy), s = Math.sin(turnBy);
  for (let k = 0; k < 72; k++) {
    const x = rx * Math.cos(2 * Math.PI * k / 72), y = ry * Math.sin(2 * Math.PI * k / 72);
    out.push(cx + x * c - y * s, cy + x * s + y * c);
  }
  return out;
};
const heart = () => {
  const out = [];
  for (let k = 0; k < 160; k++) {
    const t = -2 * Math.PI * k / 160;
    out.push(16 * Math.sin(t) ** 3, 13 * Math.cos(t) - 5 * Math.cos(2 * t) - 2 * Math.cos(3 * t) - Math.cos(4 * t));
  }
  return out;
};

// parts: outlines melted into one, with corners of `soft` between them; round: how blunt every point is at least.
// Units are the shape's own. aspects: how far it may be stretched, its own proportion first. text: where the name sits
// best, as a share of the height above the middle. sink: how far the ring hole may sit into the outline, as a share of
// the height; its tab stays round it all the same. marks: what stands on the shape in the letters' colour, like toes.
export const DRAWN = {
  circle: { parts: [ellipse(0, 0, 50, 50)], aspects: [1], text: -0.04, sink: 0.07 },
  bone: {
    parts: [[-72, -30, 72, -30, 72, 30, -72, 30], ellipse(-74, 25, 30, 30), ellipse(74, 25, 30, 30), ellipse(-74, -25, 30, 30), ellipse(74, -25, 30, 30)],
    soft: 16, aspects: [1.9, 2.2, 2.6, 3.1, 3.7], text: -0.02, sink: 0.05,
  },
  paw: {
    parts: [ellipse(0, -21, 47, 37), ellipse(-49, 11, 17, 23, 0.42), ellipse(-22, 38, 18, 25, 0.14), ellipse(22, 38, 18, 25, -0.14), ellipse(49, 11, 17, 23, -0.42)],
    soft: 6, aspects: [1.1, 1.24, 1.38], text: -0.24, sink: 0.01,
    marks: [ellipse(-50, 12, 10.5, 15.5, 0.42), ellipse(-22.5, 37, 11, 16.5, 0.14), ellipse(22.5, 37, 11, 16.5, -0.14), ellipse(50, 12, 10.5, 15.5, -0.42)],
  },
  heart: { parts: [heart()], soft: 1, round: 1.8, aspects: [1.08, 1.2], text: 0.1 },
  fish: {
    parts: [ellipse(14, 0, 66, 40), [-34, 0, -78, 36, -70, 0, -78, -36]],
    soft: 14, round: 6, aspects: [1.75, 2.1, 2.5, 3], text: 0, sink: 0.05,
  },
  cat: {
    parts: [ellipse(0, -6, 60, 45), [-57, 0, -52, 56, -12, 34], [57, 0, 12, 34, 52, 56]],
    soft: 8, round: 6, aspects: [1.18, 1.32, 1.5], text: -0.1, sink: 0.06,
  },
};
export const PLAIN_SHAPES = ['rounded', 'rect', 'pill', 'oval'];

const kept = new Map();
function keep(key, make) {
  if (kept.has(key)) return kept.get(key);
  const v = make();
  kept.set(key, v);
  if (kept.size > 80) kept.delete(kept.keys().next().value);
  return v;
}

// A drawn shape one unit high and `aspect` wide, round 0, 0, with its distance field.
export function unit(name, aspect) {
  return keep(`${name}/${aspect}`, () => {
    const d = DRAWN[name];
    const all = box(d.parts), step = Math.max(all.w, all.h) / 170;
    const lo = [all.x0 - 1, all.y0 - 1, all.x1 + 1, all.y0 - 1, all.x1 + 1, all.y1 + 1, all.x0 - 1, all.y1 + 1];
    const frame = fieldOf([lo], { step, band: step, pad: 14 * step });
    const fields = d.parts.map((p) => fieldOf([p], { step, band: 30 * step }));
    const at = (f, x, y) => Math.min(f.at(x, y), 30 * step);
    frame.each((_, x, y) => fields.map((f) => at(f, x, y)).reduce((a, b) => (d.soft ? melt(a, b, d.soft) : Math.min(a, b))));
    let loop = levelContours(frame, 0, { tol: step / 50, least: step / 4, smallest: 1 })[0];
    if (d.round) {      // smaller by `round`, then bigger again: every point ends in a curve
      const core = levelContours(fieldOf([loop], { step, band: d.round + 3 * step }), -d.round, { tol: step / 40, least: 0, smallest: 1 })[0];
      loop = levelContours(fieldOf([core], { step, band: d.round + 3 * step }), d.round, { tol: step / 40, least: step / 4, smallest: 1 })[0];
    }
    const b = box([loop]);
    const even = (o) => o.map((v, i) => (i % 2 ? (v - (b.y0 + b.y1) / 2) / b.h : (v - (b.x0 + b.x1) / 2) / b.w * aspect));
    const c = even(loop), marks = (d.marks || []).map(even);
    const toes = marks.length ? fieldOf(marks, { step: Math.max(aspect, 1) / 240, band: 0.2, pad: 0.2 }) : null;
    return { contour: c, marks, toes, field: fieldOf([c], { step: Math.max(aspect, 1) / 120, band: 0.4, pad: 0.4 }) };
  });
}

// ------------------------------------------------------------------ Plain shapes

const corners = (shape, w, h, r) => (shape === 'pill' ? Math.min(w, h) / 2 : shape === 'rect' ? 0 : Math.min(r, w / 2, h / 2));

// Whether a point has `room` mm of plate round it.
export function plainRoom(shape, w, h, corner) {
  if (shape === 'oval') {
    return (x, y, room) => Math.hypot(x / w * 2, y / h * 2) <= 1
      && toEllipse(x, y, w / 2, h / 2) >= room - 1e-9;
  }
  const r = corners(shape, w, h, corner);
  return (x, y, room) => {
    const qx = Math.abs(x) - w / 2 + r, qy = Math.abs(y) - h / 2 + r;
    return Math.min(Math.max(qx, qy), 0) + Math.hypot(Math.max(qx, 0), Math.max(qy, 0)) - r <= -room + 1e-9;
  };
}

// How far a point inside an ellipse is from it: walks to the nearest point by the ellipse's own curvature.
function toEllipse(x, y, a, b) {
  const px = Math.abs(x), py = Math.abs(y);
  let tx = 0.7071, ty = 0.7071;
  for (let n = 0; n < 5; n++) {
    const ex = (a * a - b * b) * tx ** 3 / a, ey = (b * b - a * a) * ty ** 3 / b;
    const r = Math.hypot(a * tx - ex, b * ty - ey), q = Math.hypot(px - ex, py - ey) || 1e-9;
    tx = Math.min(1, Math.max(0, ((px - ex) * r / q + ex) / a));
    ty = Math.min(1, Math.max(0, ((py - ey) * r / q + ey) / b));
    const l = Math.hypot(tx, ty) || 1;
    tx /= l;
    ty /= l;
  }
  return Math.hypot(a * tx - px, b * ty - py);
}

export function plainOutline(shape, w, h, corner, edge = 0) {
  if (shape === 'oval') {
    const n = Math.max(64, Math.ceil(Math.PI / Math.acos(1 - 0.008 / (Math.max(w, h) / 2)) / 4) * 4), out = [];
    for (let k = 0; k < n; k++) out.push(w / 2 * Math.cos(2 * Math.PI * k / n), h / 2 * Math.sin(2 * Math.PI * k / n));
    return out;
  }
  const r = shape === 'rounded' ? Math.min(Math.max(corner, edge ? edge + 0.4 : 0), w / 2, h / 2) : corners(shape, w, h, corner);
  if (r < 0.05) return [w / 2, h / 2, -w / 2, h / 2, -w / 2, -h / 2, w / 2, -h / 2];
  const n = Math.max(4, Math.ceil(Math.PI / 4 / Math.acos(1 - 0.008 / Math.max(r, 0.1)))), out = [];
  const put = (x, y) => { if (!out.length || Math.hypot(x - out[out.length - 2], y - out[out.length - 1]) > 0.02) out.push(x, y); };
  for (const [sx, sy, from] of [[1, 1, 0], [-1, 1, 1], [-1, -1, 2], [1, -1, 3]]) {
    for (let k = 0; k <= n; k++) {
      const a = (from + k / n) * Math.PI / 2;
      put(sx * (w / 2 - r) + r * Math.cos(a), sy * (h / 2 - r) + r * Math.sin(a));
    }
  }
  if (Math.hypot(out[0] - out[out.length - 2], out[1] - out[out.length - 1]) <= 0.02) out.length -= 2;
  return out;
}

// ------------------------------------------------------------------ Tabs for ring holes

const TOWARDS = { left: [[-1, 0]], top: [[0, 1]], sides: [[-1, 0], [1, 0]], corners: [[-0.6, 0.8], [0.6, 0.8]] };
export const towards = (pos) => TOWARDS[pos] || [];

// Where the holes of a drawn shape h mm high sit, just outside its outline or a little sunk into it: { x, y, inX, inY }
// with a point inside for the tab to hold on to.
export function tabSpots(name, aspect, h, hole) {
  const field = unit(name, aspect).field, clear = hole.r + 0.8 - (DRAWN[name].sink || 0) * h;
  const at = (x, y) => field.at(x / h, y / h) * h;
  return towards(hole.pos).map(([dx, dy]) => {
    let t = h * Math.max(aspect, 1);
    while (t > 0 && at(dx * t, dy * t) > 0) t -= 0.1;
    const edge = t;
    const { toes } = unit(name, aspect), room = Math.min(hole.r + 0.6, 0.19 * h);
    // all along a slot, not only at its middle: the lobes of a heart and the toes of a paw stand up beside it
    const along = hole.half ? [-1, -0.5, 0, 0.5, 1] : [0];
    const near = () => along.some((s) => at(dx * t + s * hole.half, dy * t) < clear
      || (s && toes && toes.at((dx * t + s * hole.half) / h, dy * t / h) * h < room));
    while (t < edge + 40 && near()) t += 0.1;
    if (clear < 0) while (t > edge / 2 && at(dx * t, dy * t) > clear) t -= 0.1;
    return { x: dx * t, y: dy * t, inX: dx * Math.max(0, edge - 3), inY: dy * Math.max(0, edge - 3) };
  });
}

// The outline with a tab of radius r round each spot, grown smoothly out of it. half: half the length of a slot.
export function withTabs(contour, spots, r, half = 0) {
  const b = box([contour]);
  const step = Math.max(0.16, Math.max(b.w, b.h) / 420);
  const f = fieldOf([contour], { step, band: 2.6, pad: 2 * r + half + 9 });
  const bars = spots.flatMap((s) => [bar(s.x, s.y, s.inX, s.inY, r * 0.92), bar(s.x - half, s.y, s.x + half, s.y, r)]);
  f.each((v, x, y) => bars.reduce((a, d) => melt(a, d(x, y), 2), v));
  return levelContours(f, 0, { tol: 0.01, least: 0.12, smallest: 1 })[0];
}

// The slow part of a drawn shape, made before anybody picks it: one per call, false when all are there.
export function ahead() {
  for (const name of Object.keys(DRAWN)) for (const a of DRAWN[name].aspects) if (!kept.has(`${name}/${a}`)) { unit(name, a); return true; }
  return false;
}

export const drawn = (name, aspect, h) => moved(unit(name, aspect).contour, h, 0, 0);
