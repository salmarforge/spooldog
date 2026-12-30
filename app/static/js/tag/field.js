// Distance fields: how far each point of a grid is from an outline, negative inside. They join letters that overlap,
// grow and shrink outlines, melt a ring tab into a shape, and say whether a letter fits.

import { area, crossesItself, simplify } from './poly.js';

const FAR = 1e9;

export class Field {
  constructor(x0, y0, step, nx, ny, fill) {
    Object.assign(this, { x0, y0, step, nx, ny });
    this.v = new Float32Array(nx * ny).fill(fill);
  }

  // Between the grid's points; anything off the grid is far outside.
  at(x, y) {
    const fx = (x - this.x0) / this.step, fy = (y - this.y0) / this.step;
    if (!(fx >= 0 && fy >= 0 && fx < this.nx - 1 && fy < this.ny - 1)) return FAR;
    const i = fx | 0, j = fy | 0, tx = fx - i, ty = fy - j, o = j * this.nx + i, v = this.v;
    return (v[o] * (1 - tx) + v[o + 1] * tx) * (1 - ty) + (v[o + this.nx] * (1 - tx) + v[o + this.nx + 1] * tx) * ty;
  }

  // Every point's value replaced by f(value, x, y).
  each(f) {
    for (let j = 0, o = 0; j < this.ny; j++) {
      const y = this.y0 + j * this.step;
      for (let i = 0; i < this.nx; i++, o++) this.v[o] = f(this.v[o], this.x0 + i * this.step, y);
    }
    return this;
  }
}

// The field of filled contours (nonzero winding). Distances are right up to `band` and stop there.
export function fieldOf(contours, { step, band, pad = band }) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const c of contours) {
    for (let i = 0; i < c.length; i += 2) {
      x0 = Math.min(x0, c[i]); x1 = Math.max(x1, c[i]); y0 = Math.min(y0, c[i + 1]); y1 = Math.max(y1, c[i + 1]);
    }
  }
  const margin = pad + 2 * step;
  // off round numbers, so that no grid line runs along a straight edge
  x0 -= margin + step * 0.137;
  y0 -= margin + step * 0.171;
  const nx = Math.ceil((x1 + margin - x0) / step) + 1, ny = Math.ceil((y1 + margin - y0) / step) + 1;
  const f = new Field(x0, y0, step, nx, ny, band * band);
  const v = f.v;
  const wind = new Int16Array((nx + 1) * ny);
  for (const c of contours) {
    for (let i = 0; i < c.length; i += 2) {
      const k = (i + 2) % c.length;
      const ax = c[i], ay = c[i + 1], bx = c[k], by = c[k + 1];
      const dx = bx - ax, dy = by - ay, inv = 1 / Math.max(dx * dx + dy * dy, 1e-18);
      const i0 = Math.max(0, Math.ceil((Math.min(ax, bx) - band - x0) / step)), i1 = Math.min(nx - 1, Math.floor((Math.max(ax, bx) + band - x0) / step));
      const j0 = Math.max(0, Math.ceil((Math.min(ay, by) - band - y0) / step)), j1 = Math.min(ny - 1, Math.floor((Math.max(ay, by) + band - y0) / step));
      for (let j = j0; j <= j1; j++) {
        const ry = y0 + j * step - ay;
        for (let g = i0, o = j * nx + i0; g <= i1; g++, o++) {
          const rx = x0 + g * step - ax;
          let t = (rx * dx + ry * dy) * inv;
          t = t < 0 ? 0 : t > 1 ? 1 : t;
          const ex = rx - t * dx, ey = ry - t * dy, d = ex * ex + ey * ey;
          if (d < v[o]) v[o] = d;
        }
      }
      if (dy !== 0) {
        const from = Math.ceil((Math.min(ay, by) - y0) / step), to = Math.ceil((Math.max(ay, by) - y0) / step);
        for (let j = from; j < to; j++) {
          const x = ax + (y0 + j * step - ay) * dx / dy;
          wind[j * (nx + 1) + Math.max(0, Math.ceil((x - x0) / step))] += dy > 0 ? 1 : -1;
        }
      }
    }
  }
  for (let j = 0, o = 0; j < ny; j++) {
    for (let i = 0, w = 0; i < nx; i++, o++) {
      w += wind[j * (nx + 1) + i];
      v[o] = w ? -Math.sqrt(v[o]) : Math.sqrt(v[o]);
    }
  }
  return f;
}

// A round-ended bar from a to b, for joining to a field.
export function bar(ax, ay, bx, by, r) {
  const dx = bx - ax, dy = by - ay, inv = 1 / Math.max(dx * dx + dy * dy, 1e-12);
  return (x, y) => {
    const t = Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) * inv));
    return Math.hypot(x - ax - t * dx, y - ay - t * dy) - r;
  };
}

// Both shapes in one, with the corner between them filled to a soft curve of about k mm.
export function melt(a, b, k) {
  const h = Math.max(k - Math.abs(a - b), 0);
  return Math.min(a, b) - h * h / (4 * k);
}

// Marching squares: the closed contours where the field is `level`, counter-clockwise round what is below it.
export function levelContours(f, level = 0, { tol = 0.012, least = 0.05, smallest = 0.05 } = {}) {
  const { nx, ny, v, x0, y0, step } = f;
  // an edge of the grid is 2 * point (to the right) or 2 * point + 1 (upwards)
  const link = new Int32Array(2 * nx * ny).fill(-1);
  const starts = [];
  const low = (o) => v[o] < level;
  for (let j = 0; j < ny - 1; j++) {
    for (let i = 0, o = j * nx; i < nx - 1; i++, o++) {
      const code = (low(o) ? 1 : 0) | (low(o + 1) ? 2 : 0) | (low(o + nx + 1) ? 4 : 0) | (low(o + nx) ? 8 : 0);
      if (code === 0 || code === 15) continue;
      const edge = [2 * o, 2 * (o + 1) + 1, 2 * (o + nx), 2 * o + 1];
      for (let k = 0; k < 4; k++) {
        if (!(code >> k & 1) || (code >> ((k + 1) & 3) & 1)) continue;     // not where a walk round the cell leaves the inside
        let m = (k + 1) & 3;
        while ((code >> m & 1) || !(code >> ((m + 1) & 3) & 1)) m = (m + 1) & 3;
        link[edge[k]] = edge[m];
        starts.push(edge[k]);
      }
    }
  }
  const loops = [];
  for (const s of starts) {
    if (link[s] < 0) continue;
    const loop = [];
    let e = s, closed = false;
    while (link[e] >= 0) {
      const o = e >> 1, up = e & 1, q = o + (up ? nx : 1);
      const t = (level - v[o]) / (v[q] - v[o]);
      loop.push(x0 + (o % nx + (up ? 0 : t)) * step, y0 + (((o / nx) | 0) + (up ? t : 0)) * step);
      const to = link[e];
      link[e] = -1;
      e = to;
      closed = e === s;
    }
    if (!closed) continue;
    let c = simplify(loop, tol, least);
    if (crossesItself(c)) c = simplify(loop, tol / 8);      // dropping points folded a narrow notch over itself
    if (c.length >= 6 && Math.abs(area(c)) > smallest) loops.push(c);
  }
  return loops.sort((a, b) => Math.abs(area(b)) - Math.abs(area(a)));
}
