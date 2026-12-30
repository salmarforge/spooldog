// Closed bodies out of flat outlines: plates with soft edges and cuts, and letters. Corners are shared between the
// walls and the faces, so a body has no gaps.

import { crossesItself, reversed, triangulate } from './poly.js';

export class Mesh {
  constructor() {
    this.pos = [];
    this.tri = [];
  }

  get empty() { return !this.tri.length; }

  // A level of points at height z; gives the first one's number.
  level(c, z) {
    const at = this.pos.length / 3;
    for (let i = 0; i < c.length; i += 2) this.pos.push(c[i], c[i + 1], z);
    return at;
  }

  wall(low, high, n) {
    for (let i = 0; i < n; i++) {
      const j = (i + 1) % n;
      this.tri.push(high + i, low + i, low + j, high + i, low + j, high + j);
    }
  }

  // A flat face over the given levels: up, or turned over to face down.
  face(contours, starts, up) {
    const ids = contours.flatMap((c, k) => Array.from({ length: c.length / 2 }, (_, i) => starts[k] + i));
    const t = triangulate(contours[0], contours.slice(1));
    for (let i = 0; i < t.length; i += 3) this.tri.push(ids[t[i]], ids[t[up ? i + 1 : i + 2]], ids[t[up ? i + 2 : i + 1]]);
  }

  // Straight up from z0 to z1.
  extrude({ outer, holes }, z0, z1) {
    const all = [outer, ...holes];
    const low = all.map((c) => this.level(c, z0)), high = all.map((c) => this.level(c, z1));
    all.forEach((c, k) => this.wall(low[k], high[k], c.length / 2));
    this.face(all, low, false);
    this.face(all, high, true);
    return this;
  }

  // The outer wall follows rings [[z, inset], …]; holes go straight through.
  loft(outer, holes, rings) {
    const levels = rings.map(([, d]) => inset(outer, d));
    const at = rings.map(([z], k) => this.level(levels[k], z));
    for (let k = 1; k < at.length; k++) this.wall(at[k - 1], at[k], outer.length / 2);
    const z0 = rings[0][0], z1 = rings[rings.length - 1][0];
    const low = holes.map((h) => this.level(h, z0)), high = holes.map((h) => this.level(h, z1));
    holes.forEach((h, k) => this.wall(low[k], high[k], h.length / 2));
    this.face([levels[0], ...holes], [at[0], ...low], false);
    this.face([levels[levels.length - 1], ...holes], [at[at.length - 1], ...high], true);
    return this;
  }

  // A plate with holes through it and cuts { groups, z0, z1 } in its faces, in one band between each two depths.
  plate(outer, through, cuts, rings) {
    const z0 = rings[0][0], z1 = rings[rings.length - 1][0];
    const stops = [...new Set([z0, z1, ...cuts.flatMap((c) => [c.z0, c.z1])])].sort((a, b) => a - b).filter((z) => z >= z0 && z <= z1);
    for (let k = 1; k < stops.length; k++) {
      const [a, b] = [stops[k - 1], stops[k]];
      const here = cuts.filter((c) => c.z0 < b - 1e-9 && c.z1 > a + 1e-9);
      this.loft(outer, [...through, ...here.flatMap((c) => c.groups.map((g) => reversed(g.outer)))], between(rings, a, b));
    }
    for (const c of cuts) for (const g of c.groups) for (const h of g.holes) this.extrude({ outer: reversed(h), holes: [] }, c.z0, c.z1);
    return this;
  }

  // Turned over left to right, as a rotation, for printing face down.
  over(top) {
    for (let i = 0; i < this.pos.length; i += 3) { this.pos[i] = -this.pos[i]; this.pos[i + 2] = top - this.pos[i + 2]; }
    return this;
  }

  volume() {
    const { pos: p, tri: t } = this;
    let v = 0;
    for (let i = 0; i < t.length; i += 3) {
      const a = 3 * t[i], b = 3 * t[i + 1], c = 3 * t[i + 2];
      v += p[a] * (p[b + 1] * p[c + 2] - p[b + 2] * p[c + 1]) - p[a + 1] * (p[b] * p[c + 2] - p[b + 2] * p[c])
        + p[a + 2] * (p[b] * p[c + 1] - p[b + 1] * p[c]);
    }
    return v / 6;
  }
}

// Up the outer wall: [[z, inset], …] for a square, bevelled or rounded edge of e mm.
export function profile(edge, e, z0, z1, bottom, top) {
  if (edge === 'square' || !(e > 0)) return [[z0, 0], [z1, 0]];
  const steps = edge === 'bevel' ? [[0, e], [e, 0]]
    : Array.from({ length: 6 }, (_, k) => [e * (1 - Math.cos(Math.PI / 10 * k)), e * (1 - Math.sin(Math.PI / 10 * k))]);
  steps[steps.length - 1] = [e, 0];
  return [...(bottom ? steps.map(([dz, d]) => [z0 + dz, d]) : [[z0, 0]]),
    ...(top ? steps.slice().reverse().map(([dz, d]) => [z1 - dz, d]) : [[z1, 0]])];
}

function between(rings, a, b) {
  const at = (z) => {
    for (let k = 1; k < rings.length; k++) {
      const [za, da] = rings[k - 1], [zb, db] = rings[k];
      if (z <= zb) return zb === za ? db : da + (db - da) * (z - za) / (zb - za);
    }
    return rings[rings.length - 1][1];
  };
  return [[a, at(a)], ...rings.filter(([z]) => z > a + 1e-6 && z < b - 1e-6), [b, at(b)]];
}

// Smaller by d all round, corner for corner, so that rings at different insets fit together.
export function inset(c, d) {
  if (!(d > 0)) return c;
  const n = c.length, out = [];
  for (let i = 0; i < n; i += 2) {
    const a = (i + n - 2) % n, b = (i + 2) % n;
    let ux = c[i] - c[a], uy = c[i + 1] - c[a + 1], vx = c[b] - c[i], vy = c[b + 1] - c[i + 1];
    const ul = Math.hypot(ux, uy) || 1, vl = Math.hypot(vx, vy) || 1;
    ux /= ul; uy /= ul; vx /= vl; vy /= vl;
    const bx = uy + vy, by = -ux - vx, k = 2 * d / Math.max(bx * bx + by * by, 1);
    out.push(c[i] - bx * k, c[i + 1] - by * k);
  }
  return out;
}

// The softest edge this outline takes without folding over on itself, at most e.
export function softest(c, e) {
  for (let k = 0; k < 6; k++, e *= 0.7) {
    const s = inset(c, e);
    let ok = true;
    for (let i = 0; i < c.length && ok; i += 2) {
      const j = (i + 2) % c.length;
      ok = (c[j] - c[i]) * (s[j] - s[i]) + (c[j + 1] - c[i + 1]) * (s[j + 1] - s[i + 1]) > 0;
    }
    if (ok && !crossesItself(s)) return e;
  }
  return 0;
}

// For drawing: each triangle's own three corners, with one smooth normal where the surface bends less than `crease`.
export function drawable(mesh, crease = 0.8) {
  const { pos: p, tri: t } = mesh, n = t.length / 3;
  const face = new Float32Array(n * 3), size = new Float32Array(n);
  const count = new Int32Array(p.length / 3 + 1);
  for (let f = 0; f < n; f++) {
    const a = 3 * t[3 * f], b = 3 * t[3 * f + 1], c = 3 * t[3 * f + 2];
    const ux = p[b] - p[a], uy = p[b + 1] - p[a + 1], uz = p[b + 2] - p[a + 2];
    const vx = p[c] - p[a], vy = p[c + 1] - p[a + 1], vz = p[c + 2] - p[a + 2];
    const x = uy * vz - uz * vy, y = uz * vx - ux * vz, z = ux * vy - uy * vx, l = Math.hypot(x, y, z);
    size[f] = l;
    if (l > 1e-12) { face[3 * f] = x / l; face[3 * f + 1] = y / l; face[3 * f + 2] = z / l; }
    for (let k = 0; k < 3; k++) count[t[3 * f + k] + 1]++;
  }
  for (let i = 1; i < count.length; i++) count[i] += count[i - 1];
  const used = new Int32Array(t.length), fill = count.slice();
  for (let i = 0; i < t.length; i++) used[fill[t[i]]++] = (i / 3) | 0;
  const pos = new Float32Array(t.length * 3), nor = new Float32Array(t.length * 3);
  const least = Math.cos(crease);
  for (let i = 0; i < t.length; i++) {
    const f = (i / 3) | 0, v = t[i], fx = face[3 * f], fy = face[3 * f + 1], fz = face[3 * f + 2];
    let x = 0, y = 0, z = 0;
    for (let k = count[v]; k < count[v + 1]; k++) {
      const g = used[k];
      if (face[3 * g] * fx + face[3 * g + 1] * fy + face[3 * g + 2] * fz < least) continue;
      x += face[3 * g] * size[g]; y += face[3 * g + 1] * size[g]; z += face[3 * g + 2] * size[g];
    }
    const l = Math.hypot(x, y, z) || 1;
    for (let k = 0; k < 3; k++) pos[3 * i + k] = p[3 * v + k];
    nor[3 * i] = x / l; nor[3 * i + 1] = y / l; nor[3 * i + 2] = z / l;
  }
  return { pos, nor };
}
