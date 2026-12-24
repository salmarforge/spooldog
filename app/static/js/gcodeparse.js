// Reads sliced G-code a chunk at a time into flat buffers for the Layers view. No DOM: runs in a worker and in tests.

// Ids fit in 4 bits: a segment's kind and tool share one byte.
export const KIND = {
  other: 0, outer: 1, inner: 2, overhang: 3, sparse: 4, solid: 5, surface: 6, bridge: 7,
  gap: 8, skirt: 9, support: 10, supportTop: 11, first: 12, tower: 13,
};

// OrcaSlicer, Bambu Studio, PrusaSlicer and Cura names; the first match wins.
const KIND_NAMES = [
  [/support.*interface|support-interface/, KIND.supportTop],
  [/support/, KIND.support],
  [/overhang/, KIND.overhang],
  [/outer wall|external perimeter|wall-outer/, KIND.outer],
  [/inner wall|perimeter|wall-inner/, KIND.inner],
  [/sparse|internal infill|^fill$/, KIND.sparse],
  [/top|bottom|ironing|^skin$/, KIND.surface],
  [/bridge/, KIND.bridge],
  [/solid/, KIND.solid],
  [/gap/, KIND.gap],
  [/skirt|brim/, KIND.skirt],
  [/tower/, KIND.tower],
];

// What is left out, in order, when a file holds more lines than the limit. Then short moves are joined.
const DROPS = [[KIND.sparse], [KIND.solid, KIND.inner, KIND.gap]];
const JOINS = [0.6, 1.5, 3, 6];

export class TooBig extends Error {}

class Floats {
  constructor(width, limit) {
    this.width = width;
    this.limit = limit;
    this.n = 0;
    this.cap = Math.min(limit, 1 << 14);
    this.a = new Float32Array(this.cap * width);
  }

  grow() {
    this.cap = Math.min(this.limit, this.cap * 2);
    const a = new Float32Array(this.cap * this.width);
    a.set(this.a.subarray(0, this.n * this.width));
    this.a = a;
  }
}

export class GcodeParser {
  constructor({ limit = 1500000 } = {}) {
    this.limit = limit;
    this.x = 0; this.y = 0; this.z = 0; this.e = 0;
    this.absXYZ = true;
    this.absE = true;
    this.tool = 0;
    this.kind = KIND.other;
    this.skip = false;
    this.hasTypes = false;
    this.marked = false;          // the file marks its layers
    this.colours = [];
    this.lineWidth = 0;
    this.nozzle = 0;
    this.rest = null;
    this.started = false;
    this.dropped = new Set();
    this.level = 0;
    this.join = 0;
    this.reset();
  }

  reset() {
    this.seg = new Floats(6, this.limit);
    this.meta = new Uint8Array(this.seg.cap);
    this.travel = new Floats(6, this.limit);
    this.travelCut = false;
    this.layerStart = [];
    this.travelStart = [];
    this.layerZ = [];
    this.layerH = [];
    this.pending = false;
    this.pendingZ = null;
    this.pendingH = null;
  }

  feed(chunk) {
    let buf = chunk;
    if (this.rest) {
      buf = new Uint8Array(this.rest.length + chunk.length);
      buf.set(this.rest);
      buf.set(chunk, this.rest.length);
      this.rest = null;
    }
    if (!this.started && buf.length >= 4) {
      this.started = true;
      if (buf[0] === 71 && buf[1] === 67 && buf[2] === 68 && buf[3] === 69) {
        throw new TooBig('This is a binary G-code file, which the layer view cannot read.');
      }
    }
    let from = 0;
    for (;;) {
      const nl = buf.indexOf(10, from);
      if (nl < 0) break;
      this.line(buf, from, nl);
      from = nl + 1;
    }
    if (from < buf.length) this.rest = buf.slice(from);
  }

  line(b, i, end) {
    while (i < end && (b[i] === 32 || b[i] === 9)) i++;
    const c = b[i] | 32;
    if (b[i] === 59) { if (end - i < 600) this.comment(String.fromCharCode.apply(null, b.subarray(i + 1, end)).trim()); return; }
    if (c !== 103 && c !== 109 && c !== 116) return;        // g, m, t
    let j = i + 1;
    let code = 0;
    const digits = j;
    while (j < end && b[j] >= 48 && b[j] <= 57) code = code * 10 + b[j++] - 48;
    if (j === digits) return;
    if (c === 116) { if (code < 16) this.tool = code; return; }
    if (c === 109) { if (code === 82) this.absE = true; else if (code === 83) this.absE = false; return; }
    if (code > 3 && code !== 90 && code !== 91 && code !== 92) return;
    if (code === 90) { this.absXYZ = true; return; }
    if (code === 91) { this.absXYZ = false; return; }

    let X = NaN, Y = NaN, Z = NaN, E = NaN, I = NaN, J = NaN, R = NaN;
    while (j < end) {
      const l = b[j++] | 32;
      if (l === 59) break;                                  // ';' | 32 is ';'
      if (l < 97 || l > 122) continue;
      let sign = 1, v = 0, scale = 0;
      if (b[j] === 45) { sign = -1; j++; } else if (b[j] === 43) j++;
      const at = j;
      for (; j < end; j++) {
        const d = b[j] - 48;
        if (d >= 0 && d <= 9) { v = v * 10 + d; if (scale) scale *= 10; } else if (b[j] === 46 && !scale) scale = 1;
        else break;
      }
      if (j === at) continue;
      v = sign * (scale ? v / scale : v);
      if (l === 120) X = v; else if (l === 121) Y = v; else if (l === 122) Z = v; else if (l === 101) E = v;
      else if (l === 105) I = v; else if (l === 106) J = v; else if (l === 114) R = v;
    }

    if (code === 92) {
      if (X === X) this.x = X;
      if (Y === Y) this.y = Y;
      if (Z === Z) this.z = Z;
      if (E === E) this.e = E;
      return;
    }
    const rel = !this.absXYZ;
    const nx = X === X ? (rel ? this.x + X : X) : this.x;
    const ny = Y === Y ? (rel ? this.y + Y : Y) : this.y;
    const nz = Z === Z ? (rel ? this.z + Z : Z) : this.z;
    let de = 0;
    if (E === E) {
      if (rel || !this.absE) { de = E; this.e += E; } else { de = E - this.e; this.e = E; }
    }
    if (code < 2) this.move(nx, ny, nz, de);
    else this.arc(code === 2, nx, ny, nz, de, I, J, R);
  }

  arc(clockwise, nx, ny, nz, de, I, J, R) {
    const x0 = this.x, y0 = this.y, z0 = this.z;
    let cx, cy;
    if (I === I || J === J) {
      cx = x0 + (I || 0);
      cy = y0 + (J || 0);
    } else {
      const dx = nx - x0, dy = ny - y0, d = Math.hypot(dx, dy);
      if (!(R === R) || !d) { this.move(nx, ny, nz, de); return; }
      const h = Math.sqrt(Math.max(0, R * R - (d * d) / 4)) * (clockwise === R > 0 ? -1 : 1);
      cx = x0 + dx / 2 - (dy / d) * h;
      cy = y0 + dy / 2 + (dx / d) * h;
    }
    const r = Math.hypot(x0 - cx, y0 - cy);
    const a0 = Math.atan2(y0 - cy, x0 - cx);
    let sweep = Math.atan2(ny - cy, nx - cx) - a0;
    if (clockwise && sweep >= -1e-6) sweep -= 2 * Math.PI;
    if (!clockwise && sweep <= 1e-6) sweep += 2 * Math.PI;
    const turn = Math.abs(sweep);
    const steps = Math.max(1, Math.ceil(Math.min(turn / (Math.PI / 18), (r * turn) / 0.3)));
    for (let k = 1; k <= steps; k++) {
      const a = a0 + (sweep * k) / steps;
      const last = k === steps;
      this.move(last ? nx : cx + r * Math.cos(a), last ? ny : cy + r * Math.sin(a), z0 + ((nz - z0) * k) / steps, de / steps);
    }
  }

  move(nx, ny, nz, de) {
    const { x, y, z } = this;
    this.x = nx; this.y = ny; this.z = nz;
    if (nx === x && ny === y && nz === z) return;
    if (de > 0 && (nx !== x || ny !== y)) {
      if (!this.skip) this.extrude(x, y, z, nx, ny, nz);
    } else this.hop(x, y, z, nx, ny, nz);
  }

  newLayer(z, h) {
    const n = this.layerZ.length;
    const below = n ? this.layerZ[n - 1] : 0;
    let height = h || z - below;
    if (!(height > 0.01 && height < 2)) height = n ? this.layerH[n - 1] : 0.2;
    this.layerStart.push(this.seg.n);
    this.travelStart.push(this.travel.n);
    this.layerZ.push(z);
    this.layerH.push(height);
    this.pending = false;
  }

  extrude(x0, y0, z0, x1, y1, z1) {
    const n = this.layerZ.length;
    if (this.marked) {
      if (this.pending || !n) this.newLayer(this.pendingZ ?? z1, this.pendingH);
    } else if (!n || Math.abs(z1 - this.layerZ[n - 1]) >= 0.04) this.newLayer(z1, null);

    let kind = this.kind;
    if (this.layerZ.length === 1 && kind !== KIND.support && kind !== KIND.supportTop && kind !== KIND.skirt && kind !== KIND.tower) kind = KIND.first;
    if (this.dropped.has(kind)) return;
    const half = this.layerH[this.layerH.length - 1] / 2;
    const meta = kind | (this.tool << 4);
    if (this.join && this.extend(this.seg.n, meta, x0, y0, z0 - half, x1, y1, z1 - half)) return;
    if (this.seg.n === this.seg.cap) {
      if (this.seg.cap < this.limit) {
        this.seg.grow();
        const m = new Uint8Array(this.seg.cap);
        m.set(this.meta);
        this.meta = m;
      } else {
        this.coarsen();
        if (this.dropped.has(kind)) return;
      }
    }
    const a = this.seg.a, o = this.seg.n * 6;
    a[o] = x0; a[o + 1] = y0; a[o + 2] = z0 - half;
    a[o + 3] = x1; a[o + 4] = y1; a[o + 5] = z1 - half;
    this.meta[this.seg.n++] = meta;
  }

  // Joins a move onto the line before it while that line is still shorter than the join length.
  extend(n, meta, x0, y0, z0, x1, y1, z1) {
    if (n <= this.layerStart[this.layerStart.length - 1] || this.meta[n - 1] !== meta) return false;
    const a = this.seg.a, o = (n - 1) * 6;
    const f = Math.fround;
    if (a[o + 3] !== f(x0) || a[o + 4] !== f(y0) || a[o + 5] !== f(z0)) return false;
    if (Math.hypot(a[o + 3] - a[o], a[o + 4] - a[o + 1]) >= this.join) return false;
    if (this.folds(o, x1, y1)) return false;
    a[o + 3] = x1; a[o + 4] = y1; a[o + 5] = z1;
    return true;
  }

  // A tiny loop would fold to a dot: a line still this short only grows while it heads away from its start.
  folds(o, x, y) {
    const a = this.seg.a;
    const d = Math.hypot(x - a[o], y - a[o + 1]);
    return d < this.join / 4 && d <= Math.hypot(a[o + 3] - a[o], a[o + 4] - a[o + 1]);
  }

  coarsen() {
    while (this.seg.n > this.limit * 0.8) {
      if (this.level < DROPS.length) for (const k of DROPS[this.level]) this.dropped.add(k);
      else if (this.level - DROPS.length < JOINS.length) this.join = JOINS[this.level - DROPS.length];
      else throw new TooBig('This print has too many lines to show on this device. Try it on a computer, or download the file.');
      this.level++;
      this.compact();
    }
  }

  compact() {
    const a = this.seg.a, meta = this.meta, starts = this.layerStart;
    const old = starts.slice();
    const total = this.seg.n;
    let n = 0;
    for (let layer = 0; layer < old.length; layer++) {
      starts[layer] = n;
      const end = layer + 1 < old.length ? old[layer + 1] : total;
      for (let i = old[layer]; i < end; i++) {
        const m = meta[i];
        if (this.dropped.has(m & 15)) continue;
        const o = i * 6;
        if (this.join && n > starts[layer] && meta[n - 1] === m) {
          const p = (n - 1) * 6;
          if (a[p + 3] === a[o] && a[p + 4] === a[o + 1] && a[p + 5] === a[o + 2]
              && Math.hypot(a[p + 3] - a[p], a[p + 4] - a[p + 1]) < this.join
              && !this.folds(p, a[o + 3], a[o + 4])) {
            a[p + 3] = a[o + 3]; a[p + 4] = a[o + 4]; a[p + 5] = a[o + 5];
            continue;
          }
        }
        a.copyWithin(n * 6, o, o + 6);
        meta[n++] = m;
      }
    }
    this.seg.n = n;
  }

  hop(x0, y0, z0, x1, y1, z1) {
    const t = this.travel;
    if (this.travelCut || !this.layerZ.length) return;
    if (t.n === t.cap) {
      if (t.cap === this.limit) {        // too many to hold: none at all, rather than half a print's
        this.travelCut = true;
        t.n = 0;
        t.a = new Float32Array(0);
        this.travelStart.fill(0);
        return;
      }
      t.grow();
    }
    const o = t.n++ * 6;
    t.a[o] = x0; t.a[o + 1] = y0; t.a[o + 2] = z0;
    t.a[o + 3] = x1; t.a[o + 4] = y1; t.a[o + 5] = z1;
  }

  comment(s) {
    let m;
    if (s === 'LAYER_CHANGE' || s === 'CHANGE_LAYER' || /^LAYER:-?\d+$/.test(s)) {
      // What came before the first layer is the printer priming its nozzle, not the print.
      if (!this.marked) { this.reset(); this.marked = true; }
      this.pending = true;
      this.pendingZ = null;
      this.pendingH = null;
    } else if ((m = /^(?:TYPE|FEATURE):\s*(.+)$/.exec(s))) {
      const name = m[1].trim().toLowerCase();
      this.skip = name === 'custom';
      this.hasTypes = this.hasTypes || !this.skip;
      const hit = KIND_NAMES.find(([re]) => re.test(name));
      this.kind = hit ? hit[1] : KIND.other;
    } else if ((m = /^(?:Z|Z_HEIGHT):\s*([\d.]+)$/.exec(s))) {
      if (this.pending) this.pendingZ = Number(m[1]);
    } else if ((m = /^(?:HEIGHT|LAYER_HEIGHT):\s*([\d.]+)$/.exec(s))) {
      if (this.pending) this.pendingH = Number(m[1]);
    } else if ((m = /^filament_colou?r\s*=\s*(.+)$/.exec(s))) {
      this.colours = m[1].split(';').map((c) => (/^"?(#[0-9a-f]{6})/i.exec(c.trim()) || [])[1] || '');
    } else if ((m = /^line_width\s*=\s*([\d.]+)$/.exec(s))) {
      this.lineWidth = Number(m[1]);
    } else if ((m = /^nozzle_diameter\s*=\s*([\d.]+)/.exec(s))) {
      this.nozzle = Number(m[1]);
    }
  }

  finish() {
    if (this.rest) { this.line(this.rest, 0, this.rest.length); this.rest = null; }
    const count = this.seg.n;
    const layers = this.layerZ.length;
    const pos = this.seg.a.slice(0, count * 6);
    const meta = this.meta.slice(0, count);
    const travel = this.travel.a.slice(0, this.travel.n * 6);
    const kinds = new Array(16).fill(0);
    const tools = new Set();
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < count; i++) {
      kinds[meta[i] & 15]++;
      tools.add(meta[i] >> 4);
      for (let k = 0; k < 6; k++) {
        const v = pos[i * 6 + k], d = k % 3;
        if (v < min[d]) min[d] = v;
        if (v > max[d]) max[d] = v;
      }
    }
    const heights = this.layerH.slice().sort((a, b) => a - b);
    return {
      count, pos, meta, travel,
      travelCut: this.travelCut,
      layerStart: Uint32Array.from([...this.layerStart, count]),
      travelStart: Uint32Array.from([...this.travelStart, this.travel.n]),
      layerZ: Float32Array.from(this.layerZ),
      layers, kinds, min, max,
      tools: [...tools].sort((a, b) => a - b),
      colours: this.colours,
      width: this.lineWidth || (this.nozzle ? this.nozzle * 1.05 : 0.45),
      height: heights[heights.length >> 1] || 0.2,
      hasTypes: this.hasTypes,
      dropped: [...this.dropped],
      joined: this.join,
    };
  }
}
