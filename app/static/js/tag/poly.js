// Flat outlines for the tag builder. A contour is one plain array [x0, y0, x1, y1, …] in mm; a group is
// { outer, holes } with the outer counter-clockwise and the holes clockwise.

export function area(c) {
  let a = 0;
  for (let i = 0, j = c.length - 2; i < c.length; j = i, i += 2) a += c[j] * c[i + 1] - c[i] * c[j + 1];
  return a / 2;
}

export function reversed(c) {
  const out = [];
  for (let i = c.length - 2; i >= 0; i -= 2) out.push(c[i], c[i + 1]);
  return out;
}

export function box(contours) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const c of contours) {
    for (let i = 0; i < c.length; i += 2) {
      if (c[i] < x0) x0 = c[i];
      if (c[i] > x1) x1 = c[i];
      if (c[i + 1] < y0) y0 = c[i + 1];
      if (c[i + 1] > y1) y1 = c[i + 1];
    }
  }
  return { x0, y0, x1, y1, w: x1 - x0, h: y1 - y0 };
}

export const moved = (c, k, dx, dy) => c.map((v, i) => v * k + (i % 2 ? dy : dx));
export const mapGroups = (groups, f) => groups.map((g) => ({ outer: f(g.outer), holes: g.holes.map(f) }));
export const contoursOf = (groups) => groups.flatMap((g) => [g.outer, ...g.holes]);
// Left to right swapped, and turned round so an outer stays counter-clockwise.
export const mirrored = (c) => reversed(c.map((v, i) => (i % 2 ? v : -v)));

export function inside(x, y, c) {
  let odd = false;
  for (let i = 0, j = c.length - 2; i < c.length; j = i, i += 2) {
    if ((c[i + 1] > y) !== (c[j + 1] > y) && x < c[i] + (y - c[i + 1]) * (c[j] - c[i]) / (c[j + 1] - c[i + 1])) odd = !odd;
  }
  return odd;
}

// Douglas-Peucker on a closed contour, then without points closer together than `least`.
export function simplify(c, tol, least = 0) {
  const n = c.length / 2;
  if (n > 6) {
    let far = 0, most = -1;
    for (let i = 1; i < n; i++) {
      const d = (c[2 * i] - c[0]) ** 2 + (c[2 * i + 1] - c[1]) ** 2;
      if (d > most) { most = d; far = i; }
    }
    const keep = new Uint8Array(n + 1);
    keep[0] = keep[far] = 1;
    const stack = [0, far, far, n];
    while (stack.length) {
      const j = stack.pop();
      const i = stack.pop();
      const ax = c[2 * i], ay = c[2 * i + 1];
      const dx = c[2 * (j % n)] - ax, dy = c[2 * (j % n) + 1] - ay;
      const len = Math.hypot(dx, dy) || 1;
      let at = -1, worst = tol * len;
      for (let k = i + 1; k < j; k++) {
        const d = Math.abs((c[2 * k] - ax) * dy - (c[2 * k + 1] - ay) * dx);
        if (d > worst) { worst = d; at = k; }
      }
      if (at > 0) { keep[at] = 1; stack.push(i, at, at, j); }
    }
    const out = [];
    for (let i = 0; i < n; i++) if (keep[i]) out.push(c[2 * i], c[2 * i + 1]);
    if (out.length >= 6) c = out;
  }
  const out = [c[0], c[1]];
  const near = (x, y, i) => Math.hypot(x - out[i], y - out[i + 1]) <= least;
  for (let i = 2; i < c.length; i += 2) if (!near(c[i], c[i + 1], out.length - 2)) out.push(c[i], c[i + 1]);
  while (out.length > 6 && near(out[0], out[1], out.length - 2)) out.length -= 2;
  return out;
}

export function hull(points) {
  const p = [];
  for (let i = 0; i < points.length; i += 2) p.push([points[i], points[i + 1]]);
  p.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const half = (list) => {
    const out = [];
    for (const q of list) {
      while (out.length > 1) {
        const [a, b] = out.slice(-2);
        if ((b[0] - a[0]) * (q[1] - a[1]) - (b[1] - a[1]) * (q[0] - a[0]) > 0) break;
        out.pop();
      }
      out.push(q);
    }
    out.pop();
    return out;
  };
  return [...half(p), ...half(p.reverse())].flat();
}

// Points along a contour no further apart than `step`.
export function dense(c, step) {
  const out = [];
  for (let i = 0; i < c.length; i += 2) {
    const j = (i + 2) % c.length;
    const n = Math.max(1, Math.ceil(Math.hypot(c[j] - c[i], c[j + 1] - c[i + 1]) / step));
    for (let k = 0; k < n; k++) out.push(c[i] + (c[j] - c[i]) * k / n, c[i + 1] + (c[j + 1] - c[i + 1]) * k / n);
  }
  return out;
}

const turn = (ax, ay, bx, by, cx, cy) => (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);

function edgesCross(a, b) {
  const same = a === b;
  for (let i = 0; i < a.length; i += 2) {
    const i2 = (i + 2) % a.length;
    const ax = a[i], ay = a[i + 1], bx = a[i2], by = a[i2 + 1];
    const lx = Math.min(ax, bx), hx = Math.max(ax, bx), ly = Math.min(ay, by), hy = Math.max(ay, by);
    for (let j = same ? i + 4 : 0; j < b.length; j += 2) {
      const j2 = (j + 2) % b.length;
      if (same && j2 === i) continue;
      const cx = b[j], cy = b[j + 1], dx = b[j2], dy = b[j2 + 1];
      if (Math.max(cx, dx) < lx || Math.min(cx, dx) > hx || Math.max(cy, dy) < ly || Math.min(cy, dy) > hy) continue;
      if (turn(ax, ay, bx, by, cx, cy) * turn(ax, ay, bx, by, dx, dy) <= 0
        && turn(cx, cy, dx, dy, ax, ay) * turn(cx, cy, dx, dy, bx, by) <= 0) return true;
    }
  }
  return false;
}

export const crossesItself = (c) => edgesCross(c, c);

// Contours that wind the same way and share ground have to be joined before they can be built.
export function overlap(contours) {
  const boxes = contours.map((c) => box([c]));
  const signs = contours.map((c) => area(c) > 0);
  for (let i = 0; i < contours.length; i++) {
    if (edgesCross(contours[i], contours[i])) return true;
    for (let j = i + 1; j < contours.length; j++) {
      const a = boxes[i], b = boxes[j];
      if (a.x0 > b.x1 || b.x0 > a.x1 || a.y0 > b.y1 || b.y0 > a.y1) continue;
      if (edgesCross(contours[i], contours[j])) return true;
      if (signs[i] === signs[j] && (inside(contours[i][0], contours[i][1], contours[j]) || inside(contours[j][0], contours[j][1], contours[i]))) return true;
    }
  }
  return false;
}

// Contours that do not overlap, as groups: each clockwise one is a hole in the smallest outer round it.
export function group(contours) {
  const outers = [], holes = [];
  for (const c of contours) (area(c) > 0 ? outers : holes).push(c);
  const groups = outers.map((outer) => ({ outer, holes: [] }));
  const sizes = outers.map(area);
  for (const h of holes) {
    let best = -1;
    outers.forEach((o, i) => { if ((best < 0 || sizes[i] < sizes[best]) && inside(h[0], h[1], o)) best = i; });
    if (best >= 0) groups[best].holes.push(h);
  }
  return groups;
}

// ------------------------------------------------------------------ Triangles

// The triangles of a face with holes, as indices into outer followed by each hole. Every corner is used, also the
// ones on a straight line, so that walls built on the same corners close up without gaps.
export function triangulate(outer, holes) {
  const p = holes.length ? [].concat(outer, ...holes) : outer;
  const want = Math.abs(area(outer)) - holes.reduce((s, h) => s + Math.abs(area(h)), 0);
  for (let attempt = 0; attempt < 12; attempt++) {
    const tris = clip(p, outer.length / 2, holes, attempt);
    let got = 0;
    for (let i = 0; i < tris.length; i += 3) {
      const [a, b, c] = [2 * tris[i], 2 * tris[i + 1], 2 * tris[i + 2]];
      got += Math.abs(turn(p[a], p[a + 1], p[b], p[b + 1], p[c], p[c + 1])) / 2;
    }
    if (Math.abs(got - want) < 0.0005 * want + 0.005) return tris;
  }
  throw new Error('This shape could not be built. Change the size or the text a little.');
}

function clip(p, nOuter, holes, attempt) {
  const X = (i) => p[2 * i], Y = (i) => p[2 * i + 1];
  let poly = Array.from({ length: nOuter }, (_, i) => i);
  let at = nOuter;
  const waiting = holes.map((h) => {
    const ids = Array.from({ length: h.length / 2 }, (_, i) => at + i);
    at += ids.length;
    let left = 0;
    for (let i = 1; i < ids.length; i++) if (X(ids[i]) < X(ids[left])) left = i;
    return { ids, left, x: X(ids[left]) };
  }).sort((a, b) => a.x - b.x);
  // From left to right: a hole's leftmost corner joins the nearest corner it can see to its left. Nothing that still
  // waits lies there, so only the outline so far can be in the way.
  for (const { ids, left } of waiting) {
    const m = ids[left], mx = X(m), my = Y(m);
    const near = [];
    for (let i = 0; i < poly.length; i++) if (X(poly[i]) <= mx) near.push([(X(poly[i]) - mx) ** 2 + (Y(poly[i]) - my) ** 2, i]);
    near.sort((a, b) => a[0] - b[0]);
    let skip = attempt * 3, join = -1;
    for (const [, i] of near) {
      if (!sees(poly, i, mx, my)) continue;
      join = i;
      if (skip-- <= 0) break;
    }
    if (join < 0) return [];
    poly = [...poly.slice(0, join + 1), ...ids.slice(left), ...ids.slice(0, left + 1), ...poly.slice(join)];
  }

  function sees(ring, i, x, y) {
    const n = ring.length, a = ring[(i + n - 1) % n], b = ring[i], c = ring[(i + 1) % n];
    const bx = X(b), by = Y(b);
    const l = turn(X(a), Y(a), bx, by, x, y) > 0, r = turn(bx, by, X(c), Y(c), x, y) > 0;
    if (turn(X(a), Y(a), bx, by, X(c), Y(c)) >= 0 ? !(l && r) : !(l || r)) return false;
    for (let k = 0; k < n; k++) {
      const u = ring[k], v = ring[(k + 1) % n];
      const ux = X(u), uy = Y(u), vx = X(v), vy = Y(v);
      if ((ux === bx && uy === by) || (vx === bx && vy === by)) continue;
      if (turn(ux, uy, vx, vy, x, y) * turn(ux, uy, vx, vy, bx, by) <= 0 && turn(x, y, bx, by, ux, uy) * turn(x, y, bx, by, vx, vy) <= 0) return false;
    }
    return true;
  }

  const n = poly.length;
  const prev = new Int32Array(n), next = new Int32Array(n), blunt = new Uint8Array(n);
  const px = new Float64Array(n), py = new Float64Array(n);
  for (let i = 0; i < n; i++) { prev[i] = (i + n - 1) % n; next[i] = (i + 1) % n; px[i] = X(poly[i]); py[i] = Y(poly[i]); }
  const corner = (i) => turn(px[prev[i]], py[prev[i]], px[i], py[i], px[next[i]], py[next[i]]);
  for (let i = 0; i < n; i++) blunt[i] = corner(i) <= 1e-9 ? 1 : 0;
  const tris = [];
  const ear = (i) => {
    const a = prev[i], c = next[i];
    const ax = px[a], ay = py[a], bx = px[i], by = py[i], cx = px[c], cy = py[c];
    const lx = Math.min(ax, bx, cx), hx = Math.max(ax, bx, cx), ly = Math.min(ay, by, cy), hy = Math.max(ay, by, cy);
    for (let k = next[c]; k !== a; k = next[k]) {
      if (!blunt[k]) continue;
      const x = px[k], y = py[k];
      if (x < lx || x > hx || y < ly || y > hy) continue;
      if ((x === ax && y === ay) || (x === bx && y === by) || (x === cx && y === cy)) continue;
      if (turn(ax, ay, bx, by, x, y) >= -1e-10 && turn(bx, by, cx, cy, x, y) >= -1e-10 && turn(cx, cy, ax, ay, x, y) >= -1e-10) return false;
    }
    return true;
  };
  const cut = (i) => {
    const a = prev[i], c = next[i];
    tris.push(poly[a], poly[i], poly[c]);
    next[a] = c;
    prev[c] = a;
    if (blunt[a]) blunt[a] = corner(a) <= 1e-9 ? 1 : 0;
    if (blunt[c]) blunt[c] = corner(c) <= 1e-9 ? 1 : 0;
    return c;
  };
  let left = n, i = 0, misses = 0;
  while (left > 3) {
    if (!blunt[i] && ear(i)) {
      i = next[cut(i)];      // passing one corner over keeps the triangles from fanning out of one point
      left--;
      misses = 0;
    } else {
      i = next[i];
      if (++misses > left) {   // only straight corners are left to take
        let flat = i;
        for (let k = next[i]; k !== i; k = next[k]) if (Math.abs(corner(k)) < Math.abs(corner(flat))) flat = k;
        i = cut(flat);
        left--;
        misses = 0;
      }
    }
  }
  tris.push(poly[prev[i]], poly[i], poly[next[i]]);
  return tris;
}
