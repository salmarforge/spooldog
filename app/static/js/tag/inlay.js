// The designed tag: a raised rim, an inner field (on a paw, five pads) in the second colour, the name as large as
// that leaves room for, and a ring tab outside the shape. Pill, rectangle, oval and rounded keep the hole at the end.

import { box, moved, simplify } from './poly.js';
import { bar, fieldOf, levelContours } from './field.js';
import { DRAWN, drawn, plainOutline, plainRoom, towards, withTabs } from './shapes.js';

const LEAST_CAP = 4;          // capital letters, mm
const FIT_CAP = 6;            // and what a tag that fits itself to the name aims for

const ellipse = (cx, cy, rx, ry, turnBy = 0) => {
  const out = [], c = Math.cos(turnBy), s = Math.sin(turnBy);
  for (let k = 0; k < 64; k++) {
    const x = rx * Math.cos(2 * Math.PI * k / 64), y = ry * Math.sin(2 * Math.PI * k / 64);
    out.push(cx + x * c - y * s, cy + x * s + y * c);
  }
  return out;
};

// The paw's pads, the big one first: a dome on two lobes, and four toes round its top.
let pads = null;
function pawPads() {
  if (pads) return pads;
  const parts = [ellipse(0, -16, 30, 23), ellipse(-23, -27, 21, 18), ellipse(23, -27, 21, 18)];
  const f = fieldOf(parts, { step: 0.5, band: 12, pad: 14 });
  const each = parts.map((p) => fieldOf([p], { step: 0.5, band: 20 }));
  f.each((_, x, y) => each.map((e) => Math.min(e.at(x, y), 20)).reduce((a, b) => {
    const h = Math.max(9 - Math.abs(a - b), 0);
    return Math.min(a, b) - h * h / 36;
  }));
  const main = levelContours(f, 0, { tol: 0.05, least: 0.3, smallest: 1 })[0];
  pads = [main, ellipse(-41, 7, 11, 14.5, 0.38), ellipse(-16, 29, 12, 16, 0.12), ellipse(16, 29, 12, 16, -0.12), ellipse(41, 7, 11, 14.5, -0.38)];
  return pads;
}

const largest = (f, level, tol = 0.012) => levelContours(f, level, { tol, least: 0.1, smallest: 1 })[0] || null;
const stepFor = (w, h) => Math.max(0.14, Math.max(w, h) / 240);

// The paw's pads and the base round them, drawn once 40 mm high for each margin and scaled from there.
const paws = new Map();
function paw(aspect, share) {
  const key = `${aspect}/${share}`;
  if (paws.has(key)) return paws.get(key);
  const h = 40, m = share * h, all = box(pawPads()), sy = (h - 2 * m) / all.h, sx = sy * aspect;
  const put = pawPads().map((c) => c.map((v, i) => (i % 2 ? (v - (all.y0 + all.y1) / 2) * sy : (v - (all.x0 + all.x1) / 2) * sx)));
  // grown past the margin and shrunk back, so that the notches between the toes end softly
  const soft = h * 0.05, step = stepFor(h * aspect, h);
  const wide = largest(fieldOf(put.map((c) => simplify(c, 0.04)), { step, band: m + soft + 3 * step, pad: m + soft + 1 }), m + soft);
  const made = { outline: largest(fieldOf([wide], { step, band: soft + 3 * step, pad: 1 }), -soft), pads: put };
  paws.set(key, made);
  return made;
}

// The shape without its tab, h mm high; on a paw also its pads.
function bodyOf(shape, aspect, h, corner, m) {
  if (shape === 'paw') {
    const share = Math.round(Math.min(0.3, m / h) * 200) / 200, u = paw(aspect, share);
    return { outline: moved(u.outline, h / 40, 0, 0), pads: u.pads.map((c) => moved(c, h / 40, 0, 0)) };
  }
  if (DRAWN[shape]) return { outline: drawn(shape, aspect, h) };
  return { outline: plainOutline(shape, h * aspect, h, corner) };
}

// Where the holes go: outside a drawn shape, in from the edge of a plain one.
function spotsOf(shape, outline, hole, corner) {
  const b = box([outline]), isDrawn = !!DRAWN[shape], need = hole.r + hole.wall;
  const step = stepFor(b.w, b.h), clear = hole.r + 0.5;
  const field = isDrawn ? fieldOf([outline], { step, band: clear + 2, pad: clear + 4 }) : null;
  const cx = (b.x0 + b.x1) / 2, cy = (b.y0 + b.y1) / 2;
  return towards(hole.pos).map(([dx, dy]) => {
    if (!isDrawn) {
      // in from the edge or corner until the plate is all round it: a pill and an oval have no corner there
      const room = plainRoom(shape, b.w, b.h, corner);
      const fromTop = hole.pos === 'top' || hole.pos === 'corners', spare = hole.pos === 'corners' ? 0.5 : 0;
      let x = hole.pos === 'top' ? 0 : b.w / 2 - need - spare - hole.half, y = fromTop ? b.h / 2 - need - spare : 0;
      while ((x > 0 || y > 0) && !(room(x + hole.half, y, need) && room(x - hole.half, y, need))) {
        if (hole.pos !== 'top') x -= 0.1;
        if (fromTop) y -= 0.1;
      }
      return { x: cx + Math.sign(dx) * x, y: cy + y };
    }
    // in from outside until the hole nearly touches the shape
    let t = Math.hypot(b.w, b.h) / 2 + clear + 2;
    const along = hole.half ? [-1, -0.5, 0, 0.5, 1] : [0];      // all along a slot: a heart's lobes stand up beside its middle
    while (t > 0 && along.every((s) => field.at(cx + dx * t + s * hole.half, cy + dy * t) > clear)) t -= 0.1;
    const x = cx + dx * t, y = cy + dy * t;
    let inside = t;
    while (inside > 0 && field.at(cx + dx * inside, cy + dy * inside) > -2) inside -= 0.2;
    return { x, y, inX: cx + dx * inside, inY: cy + dy * inside };
  });
}

// Everything of a tag h mm high that the name has no part in, centred on 0, 0; null when it is too small for itself.
const kept = new Map();
function frame(shape, aspect, h, job) {
  const { hole, corner, pad } = job;
  const key = [shape, aspect.toFixed(3), h.toFixed(2), corner, pad, hole ? [hole.pos, hole.r, hole.half, hole.wall] : ''].join('/');
  if (kept.has(key)) return kept.get(key);
  const made = draw();
  kept.set(key, made);
  if (kept.size > 120) kept.delete(kept.keys().next().value);
  return made;

  function draw() {
    const rim = Math.min(2.6, Math.max(1.2, h * 0.055)), gap = Math.min(1.1, Math.max(0.6, h * 0.025));
    // a tab on top takes about this much of the height
    let body = null, spots = [], outer = null, tall = hole && hole.pos === 'top' && DRAWN[shape] ? h - 2 * hole.r - 2 : h;
    for (let n = 0; n < 4; n++) {
      if (tall < 8) return null;
      body = bodyOf(shape, aspect, tall, corner, rim + gap);
      spots = hole ? spotsOf(shape, body.outline, hole, corner) : [];
      // how tall it will be with the tabs, without drawing them yet
      const o = box([body.outline]), reach = hole && DRAWN[shape] ? hole.r + hole.wall : 0;
      const over = Math.max(o.y1, ...(reach ? spots.map((p) => p.y + reach) : [])) - o.y0 - h;       // a size is the size of the whole tag, ring tab and all
      if (Math.abs(over) < 0.15) break;
      tall -= over;
    }
    outer = hole && DRAWN[shape] ? withTabs(body.outline, spots, hole.r + hole.wall, hole.half) : body.outline;
    const b = box([body.outline]), step = stepFor(b.w, b.h);
    const f = fieldOf([body.outline], { step, band: rim + gap + 2 * step, pad: 1 });
    if (spots.length > 1 && Math.abs(spots[1].x - spots[0].x) < 2 * (hole.r + hole.half) + 2) return null;
    // a hole inside the shape gets the rim round it too, all the way out to the edge so that no sliver of field is behind it
    if (hole && !DRAWN[shape]) {
      const out = towards(hole.pos), far = b.w + b.h;
      const holes = spots.flatMap((s, i) => [bar(s.x - hole.half, s.y, s.x + hole.half, s.y, hole.r), bar(s.x, s.y, s.x + out[i][0] * far, s.y + out[i][1] * far, hole.r)]);
      f.each((v, x, y) => holes.reduce((a, d) => Math.max(a, -d(x, y)), v));
    }
    const inner = largest(f, -rim);
    const fields = body.pads || [largest(f, -rim - gap)];
    if (!inner || !fields[0]) return null;
    const area = fields[0], a = box([area]);
    const room = fieldOf([area], { step: stepFor(a.w, a.h), band: pad + 1, pad: 1 });
    // on a plain plate the name is centred in what the hole leaves
    if (hole && !DRAWN[shape] && hole.pos !== 'top' && hole.pos !== 'corners') {
      let { x0, x1 } = a;
      for (const s of spots) {
        const edge = hole.r + hole.half + rim + gap;
        if (s.x < 0) x0 = Math.max(x0, s.x + edge); else x1 = Math.min(x1, s.x - edge);
      }
      Object.assign(a, { x0, x1, w: x1 - x0 });
    }
    const all = box([outer]), cx = (all.x0 + all.x1) / 2, cy = (all.y0 + all.y1) / 2;
    const centre = (c) => moved(c, 1, -cx, -cy);
    return {
      w: all.w, h: all.h, rim, gap, room, area: a, cx, cy,
      outer: centre(outer), inner: centre(inner), fields: fields.map(centre), spots: spots.map((s) => [s.x - cx, s.y - cy]),
    };
  }
}

// The largest scale of the name on this tag, and where it goes. Off-centre only when that gains something.
function fit(g, points, pad, stay) {
  const a = g.area, mx = (a.x0 + a.x1) / 2, my = (a.y0 + a.y1) / 2;
  const ok = (k, x, y) => {
    for (let i = 0; i < points.length; i += 2) if (g.room.at(points[i] * k + x, points[i + 1] * k + y) > -pad) return false;
    return true;
  };
  const tries = [];
  for (let i = -10; i <= 10; i++) for (const j of [0, -1, 1, -2, 2]) tries.push([j * 0.04, i * 0.025]);
  tries.sort((p, q) => Math.abs(p[0]) + Math.abs(p[1]) - Math.abs(q[0]) - Math.abs(q[1]));
  let best = null;
  for (const [ox, oy] of tries) {
    const x = mx + ox * a.w, y = my + oy * a.h, worth = 1 - 0.25 * Math.abs(ox) - stay * Math.abs(oy);
    const least = best ? best.score / worth * 1.01 : 0.02;
    if (!ok(least, x, y)) continue;
    let lo = least, hi = 60;
    while (hi / lo > 1.006) {
      const mid = Math.sqrt(lo * hi);
      if (ok(mid, x, y)) lo = mid; else hi = mid;
    }
    best = { k: lo, score: lo * worth, dx: x - g.cx, dy: y - g.cy };
  }
  return best;
}

function aspectsOf(shape, size) {
  if (size && size.w && size.h) return [size.w / size.h];
  if (shape === 'circle') return [1];
  if (shape === 'paw') return [1, 1.12, 1.26, 1.4];
  if (DRAWN[shape]) return DRAWN[shape].aspects;
  return shape === 'oval' ? [1.4, 1.65, 1.9] : [1.6, 1.9, 2.2, 2.5];
}

// layouts: the ways to set the name, each { made, points, cap } with cap the smallest capital height at scale 1.
// tall: exactly this high instead, for what goes on the back. Gives the placed tag, or null.
export function placeInlay(job, layouts, tall = 0) {
  const { shape, pad } = job;
  let { size } = job;
  // the best aspect and layout on a tag h mm high: the plainest one unless another has clearly bigger letters
  const at = (h) => {
    let win = null;
    for (const aspect of aspectsOf(shape, size)) {
      const g = frame(shape, aspect, size && size.w && !size.h ? size.w / aspect : h, job);
      if (!g) continue;
      for (const layout of layouts) {
        const f = fit(g, layout.points, pad, DRAWN[shape] || shape === 'paw' ? 0.25 : 1.5);
        const cap = f ? f.k * layout.cap : 0, worth = Math.min(cap, g.h * 0.22) / aspect ** 0.6;
        if (f && (!win || worth > win.worth * 1.03)) win = { g, f, layout, cap, worth };
      }
    }
    return win;
  };
  const asked = size;
  const aim = size ? LEAST_CAP : FIT_CAP;
  const first = (size ? size.h || size.w / aspectsOf(shape, size)[0] : tall || 32);
  // heights go in steps, so that the outlines made for one keystroke serve the next
  const rung = (n) => Math.min(250, first * 1.07 ** n);
  let n = 0, win = at(first), low = size ? 0 : -5;
  const enough = (w) => !!w && w.cap >= aim - 0.02;
  if (!enough(win)) {
    for (let tries = 0; tries < 8 && !enough(win) && rung(n) < 250; tries++) {
      n += win ? Math.max(1, Math.ceil(Math.log(aim / win.cap) / Math.log(1.07) - 0.3)) : 5;
      size = sized(rung(n));
      win = at(rung(n));
    }
    // and not a step further than the letters need
    while (enough(win) && n > 0) {
      size = sized(rung(n - 1));
      const less = at(rung(n - 1));
      if (!enough(less)) break;
      n--;
      win = less;
    }
  } else if (!asked && !tall) {
    n = Math.max(low, Math.floor(Math.log(aim / win.cap) / Math.log(1.07)));
    if (n < 0) {
      const less = at(rung(n));
      if (enough(less)) win = less;
    }
  }
  function sized(h) {
    return asked && asked.w ? { h, w: asked.h ? h * asked.w / asked.h : 0 } : asked;
  }
  if (!win) return null;
  const { g, f, layout } = win;
  return { w: g.w, h: g.h, k: f.k, dx: f.dx, dy: f.dy, outer: g.outer, spots: g.spots, inner: g.inner, fields: g.fields, made: layout.made,
    grown: !!asked && (g.h > (asked.h || Infinity) + 0.8 || g.w > (asked.w || Infinity) + 0.8) };
}
