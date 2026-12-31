// A nameplate or pet tag from the form's settings, all in the browser: where everything goes, then the bodies.
// What this makes is drawn, saved and downloaded; nothing else builds a tag.
//
// It is always built face up, back at z = 0. Flush letters print face down: that turn is made when the file is written.

import { box, contoursOf, dense, hull, mapGroups, mirrored, moved, reversed } from './poly.js';
import { bar, fieldOf, levelContours } from './field.js';
import { placeInlay } from './inlay.js';
import { centred, grown, joined, missingIn, picture, setLines, solidLetters } from './letters.js';
import { DRAWN, drawn, plainOutline, plainRoom, tabSpots, towards, unit, withTabs } from './shapes.js';
import { Mesh, profile, softest } from './solid.js';

const HOLE_GAP = 2;           // between a hole and the letters
const MIN_LETTER = 4;
const SLOT = { w: 14, h: 4, wall: 3 };
const SCREW = { d: 4, wall: 3 };
const BACK_MM = 0.6;          // how deep the lettering and the code on the back are
const FLOOR_MM = 0.4;         // the coloured layer at the bottom of cut-in letters
const BASE_MM = 0.8;          // the least plate left under that layer
export const POCKETS = {
  magnet_6x2: { label: '6 × 2 mm magnet', w: 6, h: 6, t: 2, count: 2 },
  magnet_8x2: { label: '8 × 2 mm magnet', w: 8, h: 8, t: 2, count: 2 },
  magnet_10x3: { label: '10 × 3 mm magnet', w: 10, h: 10, t: 3, count: 2 },
  block_20x10: { label: '20 × 10 mm block magnet', w: 20, h: 10, t: 3, count: 2, square: true },
  nfc_25: { label: '25 mm NFC tag', w: 25, h: 25, t: 1, count: 1 },
};

class Refused extends Error {}
const refuse = (message) => { throw new Refused(message); };
const num = (v, or) => (v === undefined || v === null || v === '' || !Number.isFinite(Number(v)) ? or : Number(v));

const circle = (x, y, r) => {
  const n = Math.max(24, Math.ceil(Math.PI / Math.acos(1 - 0.012 / r)));
  return Array.from({ length: 2 * n }, (_, i) => (i % 2 ? y + r * Math.sin(Math.PI * (i - 1) / n) : x + r * Math.cos(Math.PI * i / n)));
};
const stadium = (x, y, w, h) => moved(plainOutline('pill', w, h, 0), 1, x, y);

// ------------------------------------------------------------------ Where everything goes

// The hole or holes: how big, how much plate round them, where.
function holesOf(spec, edge, rim) {
  const fixing = spec.fixing || (spec.hole ? 'keyring' : 'none');
  const least = Math.max(edge ? edge + 0.5 : 0, rim ? rim + 0.3 : 0);
  if (fixing === 'none') return null;
  if (fixing === 'slot') return { pos: 'top', r: SLOT.h / 2, half: (SLOT.w - SLOT.h) / 2, wall: Math.max(SLOT.wall, least) };
  if (fixing === 'screws') return { pos: 'sides', r: SCREW.d / 2, half: 0, wall: Math.max(SCREW.wall, least) };
  const ring = spec.ring || { pos: 'left', d_mm: spec.hole && spec.hole.d_mm, edge_mm: spec.hole && spec.hole.wall_mm };
  if (ring.pos === 'none') return null;
  let pos = ring.pos || 'auto';
  if (pos === 'auto') pos = DRAWN[spec.shape] ? 'top' : 'left';
  return { pos, r: num(ring.d_mm, 5) / 2, half: 0, wall: Math.max(num(ring.edge_mm, 3), least) };
}

// The largest scale up to `most` at which every point has `pad` round it, with the name's middle at dx, dy.
function scaleAt(points, fits, dx, dy, most, better) {
  const ok = (k) => {
    for (let i = 0; i < points.length; i += 2) if (!fits(points[i] * k + dx, points[i + 1] * k + dy)) return false;
    return true;
  };
  if (!ok(better)) return 0;
  if (ok(most)) return most;
  let lo = better, hi = most;
  for (let n = 0; n < 9; n++) {
    const mid = (lo + hi) / 2;
    if (ok(mid)) lo = mid; else hi = mid;
  }
  return lo;
}

// A rounded, square, pill or oval plate: holes inside at the ends, the name in the middle of what is left.
function placePlain(job) {
  const { shape, points, area: tb, hole, pad, corner, size } = job;
  const need = hole ? hole.r + hole.wall : 0;
  const inTop = hole && hole.pos === 'top', inCorners = hole && hole.pos === 'corners';
  const ends = hole && !inTop ? (hole.pos === 'left' ? 1 : 2) : 0;
  const least = hole ? 2 * (need + (inTop ? hole.half : 0)) + 0.1 : 6;
  const lie = (w, h, k) => {
    if (w < tb.w * k || h < tb.h * k || w < 6 || h < 6 || (hole && (Math.min(w, h) < 2 * need || w < least))) return null;
    const room = plainRoom(shape, w, h, corner);
    const spots = [];
    for (const [dx, dy] of hole ? towards(hole.pos) : []) {
      if (inTop) {
        let y = h / 2 - need;
        while (y > -h / 2 && !(room(hole.half, y, need) && room(-hole.half, y, need))) y -= 0.1;
        spots.push([0, y]);
      } else if (inCorners) {
        // in from the corner: straight on a plate with corners, towards the middle on an oval
        let t = 0;
        const far = Math.min(w, h) / 2 - need, over = shape === 'oval' ? (w / 2 - need) / far : 1;
        const at = () => [Math.sign(dx) * (w / 2 - need - t * over), h / 2 - need - t];
        while (t < far && !room(...at(), need)) t += 0.1;
        if (t >= far) return null;
        spots.push(at());
      } else {
        let x = w / 2 - need;
        while (x > 0 && !room(x, 0, need)) x -= 0.1;
        spots.push([dx * x, dy * x]);
      }
    }
    let x0 = -w / 2 + pad, x1 = w / 2 - pad, y1 = h / 2 - pad;
    const gap = hole ? hole.r + Math.max(HOLE_GAP, Math.min(pad, 3)) : 0;
    if (ends && !inCorners) x0 = spots[0][0] + gap;
    if (ends === 2 && !inCorners) x1 = spots[1][0] - gap;
    if (inCorners && tb.w * k > spots[1][0] - spots[0][0] - 2 * gap) y1 = spots[0][1] - gap;
    if (inTop) y1 = spots[0][1] - gap;
    if (spots.length > 1 && spots[1][0] - spots[0][0] < 2 * (hole.r + hole.half) + HOLE_GAP) return null;     // two holes, not one
    if (x1 - x0 < tb.w * k - 1e-6 || y1 + h / 2 - pad < tb.h * k - 1e-6) return null;
    // beside a hole the name is centred between the hole and the edge, or as near to that as a round end allows
    const mid = (x0 + x1) / 2, dy = (y1 - h / 2 + pad) / 2;
    const free = (x, y) => room(x, y, pad) && spots.every(([a, b]) => Math.hypot(Math.max(Math.abs(x - a) - hole.half, 0), y - b) >= hole.r + HOLE_GAP - 1e-6);
    for (const share of [0, 0.25, 0.5, 0.75, 1]) {
      const dx = mid + share * (x0 + tb.w * k / 2 - mid);
      if (scaleAt(points, free, dx, dy, k, k)) return { w, h, k, dx, dy, spots };
    }
    return null;
  };
  const narrowest = (test, lo, hi) => {        // the smallest that fits; bigger always fits too
    let found = test(hi);
    if (!found) return null;
    for (let n = 0; n < 22 && hi - lo > 0.02; n++) {
      const mid = (lo + hi) / 2, made = test(mid);
      if (made) { hi = mid; found = made; } else lo = mid;
    }
    return found;
  };
  if (size && size.w && size.h) {
    for (let k = 1; k > 0.04; k *= 0.97) { const f = lie(size.w, size.h, k); if (f) return f; }
    return null;
  }
  if (size) {
    for (let k = 1; k > 0.04; k *= 0.95) {
      const f = size.h ? narrowest((w) => lie(w, size.h, k), 6, 400) : narrowest((h) => lie(size.w, h, k), 6, 300);
      if (f) return f;
    }
    return null;
  }
  let best = null;
  const flat = Math.max(tb.h + 2 * pad, 2 * need, 6);
  for (const more of shape === 'oval' ? [1.1, 1.25, 1.4, 1.6, 1.9] : shape === 'pill' ? [1, 1.12, 1.3] : [1]) {
    const h0 = (flat + (inTop ? 2 * hole.r + hole.wall + 1 : 0)) * more;
    for (let h = h0; h < h0 * 1.6; h *= 1.06) {
      const f = narrowest((w) => lie(w, h, 1), 6, 500);
      if (!f) continue;
      if (!best || f.w * f.h < best.w * best.h * 0.97) best = f;
      break;
    }
  }
  return best;
}

// A drawn shape: the ring hole in a tab outside it, the name where the shape has room for it.
const outlines = new Map();
function drawnPlate(shape, aspect, h, hole) {
  const key = [shape, aspect, h.toFixed(3), hole ? [hole.pos, hole.r, hole.half, hole.wall] : ''].join('/');
  if (outlines.has(key)) return outlines.get(key);
  let outer = drawn(shape, aspect, h), spots = [];
  if (hole) {
    const at = tabSpots(shape, aspect, h, hole);
    outer = withTabs(outer, at, hole.r + hole.wall, hole.half);
    spots = at.map((s) => [s.x, s.y]);
  }
  const made = { outer, spots };
  outlines.set(key, made);
  if (outlines.size > 60) outlines.delete(outlines.keys().next().value);
  return made;
}

// The toes of a shape h mm high, made smaller where they come within `clear` of its edge; with one too small to print, none.
function marksOff(shape, aspect, h, clear) {
  const { marks, field } = unit(shape, aspect);
  const put = marks.map((m) => moved(m, h, 0, 0)).map((m) => {
    if (!clear) return m;
    const b = box([m]), x = (b.x0 + b.x1) / 2, y = (b.y0 + b.y1) / 2;
    for (let k = 1; k * b.w >= 1; k -= 0.04) {
      const c = moved(m, k, x * (1 - k), y * (1 - k));
      let ok = true;
      for (let i = 0; ok && i < c.length; i += 2) ok = field.at(c[i] / h, c[i + 1] / h) * h <= -clear;
      if (ok) return c;
    }
    return null;
  });
  return put.every(Boolean) ? put : [];
}

function placeDrawn(job) {
  const { shape, points, hole, pad, size } = job;
  const def = DRAWN[shape];
  // the best place and scale on a shape h mm high
  const best = (aspect, h, most, least = 0.04) => {
    const u = unit(shape, aspect).field;
    const spots = hole ? tabSpots(shape, aspect, h, hole) : [];
    const { toes } = unit(shape, aspect);
    const fits = (x, y) => u.at(x / h, y / h) * h <= -pad
      && spots.every((s) => Math.hypot(Math.max(Math.abs(x - s.x) - hole.half, 0), y - s.y) >= hole.r + HOLE_GAP)
      && (!toes || toes.at(x / h, y / h) * h >= 1);
    let found = null;
    const tries = [];
    for (let i = -14; i <= 14; i++) for (const j of shape === 'fish' ? [0, 1, 2, 3, 4, 5] : [0]) tries.push([j * 0.03 * aspect, def.text + i * 0.02]);
    tries.sort((a, b) => Math.abs(a[1] - def.text) + a[0] - Math.abs(b[1] - def.text) - b[0]);
    for (const [ox, oy] of tries) {
      // away from its best place a name has to gain something by it
      const worth = 1 - 0.7 * Math.abs(oy - def.text) - 0.4 * ox;
      const k = scaleAt(points, fits, ox * h, oy * h, most, found ? Math.min(most, found.k * found.worth / worth * 1.012) : least);
      if (k) found = { k, worth, dx: ox * h, dy: oy * h };
      if (k === most) break;
    }
    return found;
  };
  const finish = (aspect, h, f) => {
    const p = drawnPlate(shape, aspect, h, hole), b = box([p.outer]);
    const cx = (b.x0 + b.x1) / 2, cy = (b.y0 + b.y1) / 2;
    return { k: f.k, dx: f.dx - cx, dy: f.dy - cy, w: b.w, h: b.h, outer: moved(p.outer, 1, -cx, -cy), spots: p.spots.map(([x, y]) => [x - cx, y - cy]),
      marks: marksOff(shape, aspect, h, job.rim).map((m) => moved(m, 1, -cx, -cy)) };
  };
  if (!size) {
    let win = null;
    for (const aspect of def.aspects) {
      let lo = 6, hi = 400;
      if (win) hi = Math.sqrt(win.h * win.h * win.aspect * 0.93 / aspect);     // stretched only for a clearly smaller plate
      if (!best(aspect, hi, 1, 1)) continue;
      while (hi / lo > 1.008) {
        const mid = Math.sqrt(lo * hi);
        if (best(aspect, mid, 1, 1)) hi = mid; else lo = mid;
      }
      win = { aspect, h: hi };
    }
    return win && finish(win.aspect, win.h, best(win.aspect, win.h, 1, 1));
  }
  let win = null;
  for (const aspect of size.w && size.h ? [Math.min(Math.max(size.w / size.h, def.aspects[0] * 0.8), def.aspects[def.aspects.length - 1])] : def.aspects) {
    const h = size.h && size.w ? Math.min(size.h, size.w / aspect) : size.h || size.w / aspect;
    const f = best(aspect, h, 1);
    if (f && (!win || f.k > win.f.k * 1.06)) win = { aspect, h, f };
  }
  if (!win) return null;
  if (!size.whole) return finish(win.aspect, win.h, win.f);
  // a size the user gave is the size of the whole tag, ring tab and all
  let h = win.h, made = null;
  for (let n = 0; n < 6; n++) {
    const f = best(win.aspect, h, 1);
    if (!f) return null;
    made = finish(win.aspect, h, f);
    const over = Math.max(size.h ? made.h / size.h : 0, size.w ? made.w / size.w : 0);
    if (Math.abs(over - 1) < 0.004) break;
    h = Math.max(4, h / over ** 1.3);
  }
  return made;
}

// The outline that follows the letters, with a tab for each hole held on to the nearest letter.
function placeLetters(job, groups) {
  const { hole, size } = job;
  const make = (k, pad) => {
    const outers = groups.map((g) => moved(g.outer, k, 0, 0));
    const b = box(outers);
    const step = Math.max(0.2, Math.max(b.w, b.h) / 300);
    const round = 2;
    const spots = [];
    const f = fieldOf(outers, { step, band: pad + 1, pad: pad + round + (hole ? 2 * (hole.r + hole.wall) + hole.half + 3 : 1) });
    f.each((v) => v - pad);
    if (hole) {
      const pts = outers.flatMap((c) => dense(c, 0.8));
      const bars = [];
      for (const [dx, dy] of towards(hole.pos)) {
        const x = Math.sign(dx) * (b.w / 2 + (dy > 0 ? 0.75 : 1) * (hole.r + HOLE_GAP)), y = dy > 0 ? b.h / 2 + (hole.r + HOLE_GAP) * (dx ? 0.75 : 1) : 0;
        let near = 0;
        for (let i = 2; i < pts.length; i += 2) if (Math.hypot(pts[i] - x, pts[i + 1] - y) < Math.hypot(pts[near] - x, pts[near + 1] - y)) near = i;
        spots.push([x, y]);
        bars.push(bar(x, y, pts[near], pts[near + 1], hole.r + hole.wall), bar(x - hole.half, y, x + hole.half, y, hole.r + hole.wall));
      }
      f.each((v, x, y) => bars.reduce((a, d) => Math.min(a, d(x, y)), v));
    }
    // grown by `round` and shrunk again: narrow gaps close, inner corners go soft
    const all = levelContours(f, 0, { tol: 0.02 }).filter((c, i) => i === 0 || !job.solid);
    const wide = levelContours(fieldOf(all, { step, band: round + 3 * step, pad: round + 1 }), round, { tol: 0.02 });
    if (wide.filter((c) => c.length && !isHole(c)).length !== 1) return null;
    const back = levelContours(fieldOf([wide[0]], { step, band: round + 3 * step, pad: 1 }), -round, { tol: 0.012, least: 0.12, smallest: 1 });
    if (back.length !== 1) return null;
    const a = box(back), cx = (a.x0 + a.x1) / 2, cy = (a.y0 + a.y1) / 2;
    return { w: a.w, h: a.h, k, dx: -cx, dy: -cy, outer: moved(back[0], 1, -cx, -cy), spots: spots.map(([x, y]) => [x - cx, y - cy]) };
  };
  const whole = (k) => {
    for (let pad = job.pad, n = 0; n < 16; n++, pad += 0.6) { const m = make(k, pad); if (m) return m; }
    return null;
  };
  let made = whole(1);
  if (!size || !made) return made;
  for (let n = 0, k = 1; n < 8 && made; n++) {
    const over = Math.max(size.w ? made.w / size.w : 0, size.h ? made.h / size.h : 0);
    if (over <= 1.002) return made;
    k *= Math.max(0.3, 1 / over ** 1.25);
    if (k < 0.05) return null;
    made = whole(k);
  }
  return made;
}
const isHole = (c) => { let a = 0; for (let i = 0, j = c.length - 2; i < c.length; j = i, i += 2) a += c[j] * c[i + 1] - c[i] * c[j + 1]; return a < 0; };

// ------------------------------------------------------------------ The back

const grownBox = (b, by) => ({ x0: b.x0 - by, y0: b.y0 - by, x1: b.x1 + by, y1: b.y1 + by });
const touch = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
const around = (x, y, w, h) => ({ x0: x - w / 2, y0: y - h / 2, x1: x + w / 2, y1: y + h / 2 });

// The place nearest the middle where a block of w × h stays on the plate and off everything taken.
// `want` is where the user put it: that place, or the nearest one with room.
function spot(field, plate, taken, w, h, clear, want = null) {
  const mx = (plate.x0 + plate.x1) / 2, my = (plate.y0 + plate.y1) / 2;
  const rim = [];
  const parts = Math.max(12, Math.ceil(Math.max(w, h) / 2));       // close enough that a heart's notch cannot slip between
  for (let i = 0; i <= parts; i++) for (const s of [-1, 1]) { rim.push([(i / parts - 0.5) * w, s * h / 2], [s * w / 2, (i / parts - 0.5) * h]); }
  const fits = (x, y) => {
    const me = around(x, y, w, h);
    return !taken.some((t) => touch(me, t)) && rim.every(([a, b]) => field.at(x + a, y + b) <= -clear);
  };
  if (want && fits(...want)) return want;
  const tries = [[0, 0]];
  const nx = Math.floor((plate.w - w) / 2 / 0.8), ny = Math.floor((plate.h - h) / 2 / 0.8);
  if (nx < 0 || ny < 0) return null;
  for (let i = -nx; i <= nx; i++) for (let j = -ny; j <= ny; j++) if (i || j) tries.push([i * 0.8, j * 0.8]);
  const gx = want ? want[0] - mx : 0, gy = want ? want[1] - my : 0;
  const far = ([x, y]) => (x - gx) ** 2 + (y - gy) ** 2;
  tries.sort((a, b) => far(a) - far(b));
  const found = tries.find(([dx, dy]) => fits(mx + dx, my + dy));
  if (!found) return null;
  let at = [mx + found[0], my + found[1]];
  // from the grid on towards the wish, so that a dragged text slides along an edge instead of hopping
  if (want) {
    for (let part = 0.5; part > 0.05; part /= 2) {
      for (const step of [[1, 1], [1, 0], [0, 1]]) {
        const next = [at[0] + (want[0] - at[0]) * part * step[0], at[1] + (want[1] - at[1]) * part * step[1]];
        if (fits(...next)) { at = next; break; }
      }
    }
  }
  return at;
}

// The light squares of a code as boxes that fill its recess again, so that only the dark ones sink in.
function codeBoxes(grid, x, y, side) {
  const n = grid.length + 4, m = side / n, out = [];
  const light = Array.from({ length: n }, (_, r) => Array.from({ length: n }, (__, c) => !(grid[r - 2] && grid[r - 2][c - 2])));
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (!light[r][c]) continue;
      let c1 = c, r1 = r + 1;
      while (c1 < n && light[r][c1]) c1++;
      while (r1 < n && light[r1].slice(c, c1).every(Boolean)) r1++;
      for (let i = r; i < r1; i++) light[i].fill(false, c, c1);
      // seen from behind, so left and right are swapped
      const x0 = x - (c1 - n / 2) * m, x1 = x - (c - n / 2) * m, y0 = y + (n / 2 - r1) * m, y1 = y + (n / 2 - r) * m;
      out.push({ outer: [x0, y0, x1, y0, x1, y1, x0, y1], holes: [] });
    }
  }
  return out;
}

// Pockets beside, under or over the name, never under it: the floor of a pocket is thin.
function placePockets(ids, field, plate, name, taken) {
  const kinds = ids.map((id) => ({ id, ...POCKETS[id] })).map((p) => ({ ...p, w: p.w + 0.4, h: p.h + 0.4, depth: p.t + 0.4 }));
  const spots = [];
  const busy = [...taken.map((t) => grownBox(t, 0)), grownBox(name, 1.5)];
  const mx = (name.x0 + name.x1) / 2, my = (name.y0 + name.y1) / 2;
  const free = (x, y, p) => {
    const me = around(x, y, p.w, p.h);
    if (busy.some((t) => touch(me, t))) return false;
    for (const a of [-0.5, -0.25, 0, 0.25, 0.5]) for (const b of [-0.5, -0.25, 0, 0.25, 0.5]) if (field.at(x + a * p.w, y + b * p.h) > -1.5) return false;
    return true;
  };
  for (const p of kinds) {
    let found = null;
    const tries = [];
    if (p.count === 2) {
      const beside = name.w / 2 + 1.6 + p.w / 2;
      for (let t = 0; t < plate.w / 2; t += 0.5) tries.push([[mx - beside - t, my], [mx + beside + t, my]]);
      for (const s of [-1, 1]) {
        for (let t = 0; t < plate.h; t += 0.5) {
          const y = my + s * (name.h / 2 + 1.6 + p.h / 2 + t);
          for (const off of [name.w / 3, p.w / 2 + 1]) if (off >= p.w / 2 + 1) tries.push([[mx - off, y], [mx + off, y]]);
          const x = mx + s * (name.w / 2 + 1.6 + p.w / 2 + t);
          tries.push([[x, my - p.h / 2 - 1], [x, my + p.h / 2 + 1]]);
        }
      }
    } else {
      for (let t = 0; t < Math.max(plate.w, plate.h); t += 0.5) {
        for (const s of [-1, 1]) tries.push([[mx, my + s * (name.h / 2 + 1.6 + p.h / 2 + t)]], [[mx + s * (name.w / 2 + 1.6 + p.w / 2 + t), my]]);
      }
    }
    for (const at of tries) if (at.every(([x, y]) => free(x, y, p))) { found = at; break; }
    if (!found) return null;
    for (const [x, y] of found) busy.push(grownBox(around(x, y, p.w, p.h), 1));
    spots.push({ ...p, at: found });
  }
  return spots;
}

// ------------------------------------------------------------------ The whole tag

function read(spec) {
  const shape = spec.shape || 'rounded';
  const flush = !!spec.face_down, cut = !!spec.cut_in && !flush;
  const inlay = !!spec.inlay && shape !== 'letters' && !flush && !cut;
  const rim = spec.border && !inlay ? { w: num(spec.border.w_mm, 1.2), h: num(spec.border.h_mm, 1), text: spec.border.colour !== 'plate' } : null;
  if (rim && flush) refuse('A raised border needs the letters on top. Untick Flush letters or the border.');
  if (rim && cut) refuse('Cut-in letters and a raised border cannot be combined.');
  const plate = Math.min(50, Math.max(0.4, num(spec.plate_mm, 2))), raise = Math.min(20, Math.max(0.2, num(spec.text_mm, 1)));
  const edge = spec.edge && spec.edge !== 'square' ? Math.min(1, plate * 0.45) : 0;
  const size = spec.size && (num(spec.size.w_mm, 0) || num(spec.size.h_mm, 0))
    ? { w: num(spec.size.w_mm, 0), h: num(spec.size.h_mm, 0), whole: !!spec.size.whole } : null;
  return { shape, inlay, flush, cut, rim, plate, raise, edge, size, corner: num(spec.corner_mm, 3), outline: !inlay && !flush && !cut && spec.outline ? num(spec.outline.w_mm, 1.2) : 0 };
}

function lettering(spec, res, set) {
  const sheet = res.font;
  const lines = (spec.lines || []).map((l) => ({ text: String(l.text || '').trim(), size: num(l.size_mm, 12) })).filter((l) => l.text);
  if (!lines.length) refuse('Type some text first.');
  const missing = missingIn(sheet, lines.map((l) => l.text).join(''));
  if (missing.length) refuse(`${sheet.name} has no letter ${missing.join(' ')}. Pick another font or change the text.`);
  const made = setLines(lines, sheet, { spacing: num(spec.spacing_mm, 0), first: num(spec.first_scale, 1), curve: !!spec.curve && set.shape === 'circle' });
  if (!made.contours.length) refuse('None of these letters are in the lettering. Try plain letters or numbers.');
  made.sizes = lines.map((l) => l.size);
  made.icon = [];
  const icon = spec.icon;
  if (icon && icon.side !== 'none' && res.icon) {
    const shapes = contoursOf(res.icon), b = box(shapes), t = made.box;
    const k = Math.max(0.5, t.h * num(icon.scale, 0.8)) / b.h, w = b.w * k, h = b.h * k, gap = Math.max(1, num(spec.margin_mm, 4) / 2);
    const x = icon.side === 'left' ? t.x0 - gap - w / 2 : icon.side === 'right' ? t.x1 + gap + w / 2 : 0;
    const y = icon.side === 'above' ? t.y1 + gap + h / 2 : icon.side === 'below' ? t.y0 - gap - h / 2 : 0;
    const put = shapes.map((c) => moved(c, k, x - k * (b.x0 + b.x1) / 2, y - k * (b.y0 + b.y1) / 2));
    const from = made.contours.length;
    made.contours.push(...put);
    centred(made);
    made.icon = made.contours.splice(from);
  }
  return { ...made, lines };
}

// As typed, or a single line of several words broken in two; the picture sits by the letters at their own scale.
function layouts(spec, res) {
  const sheet = res.font;
  const typed = (spec.lines || []).map((l) => ({ text: String(l.text || '').trim(), size: num(l.size_mm, 12) })).filter((l) => l.text);
  if (!typed.length) refuse('Type some text first.');
  const missing = missingIn(sheet, typed.map((l) => l.text).join(''));
  if (missing.length) refuse(`${sheet.name} has no letter ${missing.join(' ')}. Pick another font or change the text.`);
  const ways = [typed.length === 1 ? [{ text: typed[0].text, size: 10 }] : typed];
  const words = typed[0].text.split(/\s+/);
  if (typed.length === 1) for (let i = 1; i < words.length; i++) ways.push([words.slice(0, i), words.slice(i)].map((w) => ({ text: w.join(' '), size: 10 })));
  return ways.map((lines) => {
    const made = setLines(lines, sheet, { spacing: num(spec.spacing_mm, 0), first: num(spec.first_scale, 1) });
    if (!made.contours.length) refuse('None of these letters are in the lettering. Try plain letters or numbers.');
    made.sizes = lines.map((l) => l.size);
    made.icon = [];
    const icon = spec.icon;
    if (icon && icon.side !== 'none' && res.icon) {
      const shapes = contoursOf(res.icon), b = box(shapes), t = made.box, size = lines[0].size;
      const k = size * num(icon.scale, 0.8) / b.h, w = b.w * k, h = b.h * k, gap = 0.25 * size;
      const x = icon.side === 'left' ? t.x0 - gap - w / 2 : icon.side === 'right' ? t.x1 + gap + w / 2 : 0;
      const y = icon.side === 'above' ? t.y1 + gap + h / 2 : icon.side === 'below' ? t.y0 - gap - h / 2 : 0;
      const from = made.contours.length;
      made.contours.push(...shapes.map((c) => moved(c, k, x - k * (b.x0 + b.x1) / 2, y - k * (b.y0 + b.y1) / 2)));
      centred(made);
      made.icon = made.contours.splice(from);
    }
    const points = [...made.contours, ...made.icon].flatMap((c) => dense(c, 1.6));
    return { made: { ...made, lines }, points, cap: Math.min(...made.sizes) };
  });
}

// Strokes too thin for the nozzle are thickened here, so nobody is asked to do it.
function printable(spec, res) {
  const made = assemble(spec, res);
  if (!made.thin_strokes || Number(spec.bolden_mm) > 0) return made;
  const bolden_mm = Math.min(0.5, Math.ceil((made.nozzle_mm * 1.15 - made.stroke_mm) * 10) / 20);
  try { return assemble({ ...spec, bolden_mm }, res); } catch { return made; }
}

export function build(spec, res) {
  try {
    return printable(spec, res);
  } catch (e) {
    return { ok: false, error: e instanceof Refused || /could not be built/.test(e.message) ? e.message : 'This tag could not be built. Change the text or the size a little.', detail: String(e.stack || e) };
  }
}

function assemble(spec, res) {
  const set = read(spec), warnings = [];
  const { plate, raise, rim, flush, cut } = set;
  const nozzle = num(spec.nozzle_mm, 0) || num(res.nozzle, 0) || 0.4;
  const ways = set.inlay ? layouts(spec, res) : null;
  let made = ways ? ways[0].made : lettering(spec, res, set);
  const bolden = Math.min(0.5, Math.max(0, num(spec.bolden_mm, 0)));
  const all = [...made.contours, ...made.icon];
  let whole = box(all);
  const convex = !DRAWN[set.shape];
  const points = convex ? hull(all.flat()) : all.flatMap((c) => dense(c, 1.2));
  if (made.anchor) points.push(...made.anchor);
  const hole = holesOf(spec, set.edge, rim && rim.w);
  const pad = Math.max(num(spec.margin_mm, 4), 0.6, set.edge ? set.edge + 0.5 : 0, rim ? rim.w + 0.8 : 0) + set.outline + bolden;
  const job = { shape: set.shape, points, area: whole, hole, pad, corner: set.corner, size: set.size,
    // what stands on a drawn shape, like toes, stays off the border, or with its outline on the plate
    rim: (rim ? rim.w + 0.5 : set.outline ? set.edge + 0.3 : 0) + set.outline + bolden };

  if (set.inlay) job.pad = Math.min(5, Math.max(0.5, num(spec.margin_mm, 2) * 0.48)) + bolden;

  const pockets = (spec.pockets || []).filter((id) => POCKETS[id]);
  const code = spec.qr && res.qr ? res.qr : null;
  const behind = (spec.back && spec.back.lines ? spec.back.lines : []).map((t) => String(t).trim()).filter(Boolean);
  const outlineLetters = set.shape === 'letters' ? made.contours.concat(made.icon) : null;
  const letterGroups = outlineLetters ? joined(outlineLetters, 0.01) : null;

  let place = null, back = null, problem = '';
  const none = () => refuse(set.size ? 'The name does not fit on a plate this size. Make it bigger, or use less padding.' : 'This shape cannot take that name. Try another shape.');
  const laid = (p) => { made = p.made; whole = box([...made.contours, ...made.icon]); return backSide(p); };
  if (set.inlay) {
    place = placeInlay(job, ways) || none();
    back = laid(place);
    problem = back.problem;
    if (!back.ok && !set.size) roomBehind();
  }

  // A designed tag that fits itself to the name grows until the code and the pockets fit too. Drawing one is slow, so
  // the height is worked out on the outline there is, made bigger, and only the tags that come out of that are drawn.
  function roomBehind() {
    const most = code || pockets.length ? 160 : place.h * 1.35, high = (n) => 32 * 1.035 ** n;      // in steps, as the outlines are kept
    let low = Math.floor(Math.log(place.h / 32) / Math.log(1.035)), good = null, p = place;
    const top = Math.floor(Math.log(most / 32) / Math.log(1.035));
    const fits = (n) => {
      const s = high(n) / p.h, big = { ...p, k: p.k * s, dx: p.dx * s, dy: p.dy * s, outer: moved(p.outer, s, 0, 0), spots: p.spots.map(([x, y]) => [x * s, y * s]) };
      return laid(big).ok;
    };
    for (let tries = 0; tries < 6; tries++) {
      let lo = low, hi = good === null ? top : good;      // lo has no room, hi has or is the last
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (fits(mid)) hi = mid; else lo = mid; }
      if (hi === good || hi <= low) break;
      const next = placeInlay(job, ways, high(hi));
      if (!next) break;
      const b = laid(next);
      if (b.ok) { good = hi; place = next; back = b; problem = ''; } else low = hi;
      p = next;
    }
  }

  // a plate that fits itself to the name grows until the code and the pockets fit too
  for (let more = 0; !set.inlay && more < 26; more += more < 4 ? 1 : 2) {
    job.pad = pad + more;
    const p = set.shape === 'letters' ? placeLetters(job, letterGroups) : convex ? placePlain(job) : placeDrawn(job);
    if (!p) {
      if (place) break;
      none();
    }
    if (!p.outer) p.outer = plainOutline(set.shape, p.w, p.h, set.corner, set.edge);
    const b = backSide(p);
    if (!place || b.ok) { place = p; back = b; problem = b.problem; }
    if (b.ok || set.size || (!code && !pockets.length && more > 8)) break;
  }

  function backSide(p) {
    const cuts = [], fills = [], busy = [];
    if (!code && !pockets.length && !behind.length) return { ok: true, cuts, fills, problem: '' };
    const plateBox = box([p.outer]);
    const field = fieldOf([p.outer], { step: Math.max(0.25, Math.max(plateBox.w, plateBox.h) / 260), band: 3, pad: 1 });
    for (const [x, y] of p.spots) busy.push(grownBox(around(x, y, 2 * (hole.r + hole.half), 2 * hole.r), 1.2));
    const base = plate - (cut ? raise + FLOOR_MM : 0);
    let thick = plate;
    const out = { ok: true, cuts, fills, busy, pockets: null, thick, problem: '' };
    const fail = (t) => { out.ok = false; out.problem = out.problem || t; };
    if (code) {
      const side = (code.length + 4) * 1.2, at = spot(field, plateBox, busy, side, side, 1.5);
      if (plate <= BACK_MM + 0.4) fail('The plate is too thin for a QR code on the back.');
      else if (!at) fail(`There is no room for a QR code on the back of this plate. ${set.size ? 'Under More, set Size to “Fits the text”.' : 'Use a shorter link or note, or another shape.'}`);
      else {
        const b = around(at[0], at[1], side, side);
        cuts.push({ groups: [{ outer: [b.x0, b.y0, b.x1, b.y0, b.x1, b.y1, b.x0, b.y1], holes: [] }], z0: 0, z1: BACK_MM });
        fills.push(...codeBoxes(code, at[0], at[1], side));
        busy.push(grownBox(b, 1.5));
      }
    }
    if (pockets.length) {
      // under raised letters on a designed tag a pocket may go anywhere: the base keeps its floor
      const n = set.inlay ? { x0: 0, x1: 0, y0: 0, y1: 0, w: 0, h: 0 } : whole, name = { x0: n.x0 * p.k + p.dx, x1: n.x1 * p.k + p.dx, y0: n.y0 * p.k + p.dy, y1: n.y1 * p.k + p.dy, w: n.w * p.k, h: n.h * p.k };
      const at = placePockets(pockets, field, plateBox, name, busy);
      if (!at) fail('There is no room for these pockets on the back of this plate. Pick a smaller pocket or only one size.');
      else {
        const floor = Math.max(1.2, 3 * nozzle), deep = Math.max(...at.map((q) => q.depth));
        out.thick = thick = Math.max(plate, Math.ceil((deep + floor + (plate - base)) * 10 - 1e-6) / 10);
        for (const q of at) {
          for (const [x, y] of q.at) {
            cuts.push({ groups: [{ outer: q.square ? moved(plainOutline('rounded', q.w, q.h, 1.5), 1, x, y) : circle(x, y, q.w / 2), holes: [] }], z0: 0, z1: q.depth });
            busy.push(grownBox(around(x, y, q.w, q.h), 1.2));
          }
        }
        out.pockets = at.map((q) => ({ preset: q.id, label: q.label, count: q.at.length, centers_mm: q.at }));
      }
    }
    if (behind.length) {
      const sheet = res.backFont;
      const missing = missingIn(sheet, behind.join(''));
      if (missing.length) { fail(`The lettering on the back has no ${missing.join(' ')}. Change that line.`); return out; }
      if (base < BACK_MM + 0.4 - 1e-6) { fail('The plate is too thin for text on the back.'); return out; }
      const want = num(spec.back.size_mm, 4);
      // where the user dragged it: from the middle, in half widths and heights, as seen from behind
      const put = Array.isArray(spec.back.at) && spec.back.at.every(Number.isFinite) ? spec.back.at : null;
      const wish = put && [(plateBox.x0 + plateBox.x1) / 2 - put[0] * plateBox.w / 2, (plateBox.y0 + plateBox.y1) / 2 + put[1] * plateBox.h / 2];
      let size = want, at = null, set2 = null;
      while (true) {
        set2 = setLines(behind.map((text) => ({ text, size })), sheet);
        at = set2.box && spot(field, plateBox, busy, set2.box.w, set2.box.h, 1.2, wish);
        if (at || size <= 3) break;
        size = Math.max(3, size - 0.5);
      }
      if (!at) fail('The text on the back does not fit. Use fewer or shorter lines, or a bigger tag.');
      else {
        out.backSize = size;
        out.text = { x: at[0], y: at[1], w: set2.box.w, h: set2.box.h, plate: [plateBox.x0, plateBox.y0, plateBox.w, plateBox.h] };
        const letters = mapGroups(solidLetters(set2), mirrored).map((g) => ({ outer: moved(g.outer, 1, ...at), holes: g.holes.map((h) => moved(h, 1, ...at)) }));
        cuts.push({ groups: letters, z0: 0, z1: BACK_MM, letters: true, flush: spec.back.style === 'flush' });
      }
    }
    return out;
  }

  const { k, dx, dy, outer, spots } = place;
  if (place.made) { made = place.made; whole = box([...made.contours, ...made.icon]); }
  const smallest = Math.min(...made.sizes) * k;
  if (smallest < MIN_LETTER - 0.05) warnings.push(`The letters are only ${smallest.toFixed(1)} mm tall, too small to print clearly. Use a bigger tag, a shorter name or less padding.`);
  if (hole && num(spec.ring && spec.ring.edge_mm, 3) < 2.85) warnings.push(`Only ${num(spec.ring.edge_mm, 3)} mm of material round the ring hole; a ring can tear it out. Use 3 mm or more.`);

  const lay = (contours) => contours.map((c) => moved(c, k, dx, dy));
  const letters = [...solidLetters({ ...made, contours: lay(made.contours) }, bolden),
    ...(made.icon.length ? picture(lay(made.icon), bolden) : []),
    ...(place.marks || []).map((outer) => ({ outer, holes: [] }))];
  const through = spots.map(([x, y]) => reversed(hole.half ? stadium(x, y, 2 * (hole.half + hole.r), 2 * hole.r) : circle(x, y, hole.r)));

  // ---- bodies
  const thick = back.thick || plate;
  const edgeMm = set.edge ? softest(outer, set.edge) : 0;
  const inner = set.inlay ? place.inner : null, field = set.inlay ? Math.min(0.6, Math.max(0.4, raise)) : 0;
  const bodies = { plate: new Mesh(), text: new Mesh(), outline: new Mesh() };
  const cuts = back.cuts.slice();
  let deck = thick, top;                       // deck: the plate's upper face
  if (flush) {
    deck = thick + raise;
    cuts.push({ groups: letters, z0: thick, z1: deck });
    top = deck;
  } else if (cut) {
    const depth = Math.min(raise, 0.6, thick - FLOOR_MM - BASE_MM);
    if (depth < 0.39) refuse('The plate is too thin for cut-in letters. Make it at least 2 mm.');
    cuts.push({ groups: letters, z0: deck - depth - FLOOR_MM, z1: deck });
    top = deck;
    set.depth = depth;
  } else top = deck + field + raise;
  const rings = profile(spec.edge || 'square', edgeMm, 0, deck, true, !rim && !inner);
  bodies.plate.plate(outer, through, cuts, rings);
  for (const g of back.fills) bodies.plate.extrude(g, 0, BACK_MM);
  for (const c of cuts) if (c.flush) for (const g of c.groups) bodies.text.extrude(g, c.z0, c.z1);

  let outlineTop = 0, ring = null, behindLetters = null;
  if (flush) for (const g of letters) bodies.text.extrude(g, thick, deck);
  else if (cut) for (const g of letters) bodies.text.extrude(g, deck - set.depth - FLOOR_MM, deck - set.depth);
  else {
    let from = deck;
    if (inner) {
      // the field prints in the second colour; the rim round it and the name go back to the first
      for (const c of place.fields) bodies.outline.loft(c, [], profile('round', Math.min(softest(c, 0.3), field * 0.6), deck, deck + field, false, true));
      from = outlineTop = deck + field;
      bodies.text.loft(outer, [reversed(inner), ...through], profile(spec.edge || 'square', Math.min(edgeMm, 0.8), deck, top, false, true));
    } else if (set.outline) {
      const rise = Math.max(0.4, Math.round(60 * raise) / 100);
      behindLetters = grown(letters, set.outline);
      for (const g of behindLetters) bodies.outline.extrude(g, deck, deck + rise);
      from = outlineTop = deck + rise;
    }
    top = from + raise;
    for (const g of letters) bodies.text.extrude(g, from, top);
  }
  if (rim) {
    const b = box([outer]);
    const f = fieldOf([outer], { step: Math.max(0.15, Math.max(b.w, b.h) / 400), band: rim.w + 1.5, pad: 0.6 });
    ring = levelContours(f, -rim.w, { tol: 0.01, least: 0.1, smallest: 1 });
    if (!ring.length) refuse('The border is too wide for this plate.');
    // holes lie inside the field the border runs round: they keep more plate round them than the border is wide
    const e = Math.min(edgeMm, rim.h * 0.9, rim.w * 0.6);
    bodies[rim.text ? 'text' : 'plate'].loft(outer, ring.map(reversed), profile(spec.edge || 'square', e, deck, deck + rim.h, false, true));
    top = Math.max(top, deck + rim.h);
  }

  const stroke = made.stroke * k + 2 * (bolden + (made.script ? 0.15 : 0));
  const b = box([outer]);
  return {
    ok: true, problem, warnings, bodies,
    size_mm: [b.w, b.h, top], plate_mm: deck, outline_top_mm: outlineTop, face_down: flush, top_mm: top,
    inlay: !!inner, letter_mm: smallest, stroke_mm: stroke, nozzle_mm: nozzle, thin_strokes: stroke < nozzle * 1.1,
    pockets: back.pockets || null, back_text: back.text || null,
    flat: { inner, fields: inner ? place.fields : null, outer, through, letters, cuts, fills: back.fills, ring, behind: behindLetters, thick, deck, raise, rim, depth: set.depth || 0, cut, flush, outlineTop },
  };
}
