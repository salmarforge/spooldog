// Reads a STEP file off the page's thread and hands back the triangles grouped by part and colour.

import { importStep, estimateStepSize } from '../../vendor/meshstep/dist/index.js';

const MAX_GROUPS = 48;              // each group is a draw call and a colour tab
export const MAX_TRIANGLES = 2_000_000;

// The library's defaults are for printing (0.01 mm) and far too fine for a large part: follow the model's size.
function detail(diag) {
  if (!diag) return { surfaceDeviation: 0.05, maxEdge: 5, normalDeviation: 15 };
  return { surfaceDeviation: Math.max(0.005, diag / 4000), maxEdge: Math.max(1, diag / 60), normalDeviation: 15 };
}

const hexOf = (rgb) => '#' + rgb.map((v) => Math.round(Math.max(0, Math.min(1, v)) * 255).toString(16).padStart(2, '0')).join('');

function partNames(node, out = new Map()) {
  for (const b of node.bodies) out.set(b.id, b.name || node.name);
  for (const c of node.children) partNames(c, out);
  return out;
}

export function readStep(text, onProgress) {
  const res = importStep(text, { ...detail(estimateStepSize(text)?.diag), onProgress });
  const { positions, indices } = res.mesh;
  const count = indices.length / 3;
  if (!count) throw new Error('damaged');
  if (count > MAX_TRIANGLES) throw new Error('too big');

  const names = partNames(res.structure);
  const colourOf = (t) => {
    const c = res.colors;
    return c ? c.faceColor.get(res.faceOfTri[t]) ?? c.solidColor.get(res.solidOfTri[t]) ?? -1 : -1;
  };
  const byPart = new Set();
  for (let t = 0; t < count; t++) byPart.add(`${res.solidOfTri[t]}/${colourOf(t)}`);
  const merged = byPart.size > MAX_GROUPS;

  const buckets = new Map();
  for (let t = 0; t < count; t++) {
    const col = colourOf(t);
    const key = merged ? String(col) : `${res.solidOfTri[t]}/${col}`;
    let b = buckets.get(key);
    if (!b) buckets.set(key, b = { col, name: merged ? '' : names.get(res.solidOfTri[t]) || '', tris: [] });
    b.tris.push(t);
  }

  const pos = new Float32Array(count * 9);
  const groups = [];
  let start = 0;
  for (const b of buckets.values()) {
    b.tris.forEach((t, i) => {
      for (let k = 0; k < 3; k++) {
        const v = indices[t * 3 + k] * 3;
        pos.set([positions[v], positions[v + 1], positions[v + 2]], (start + i) * 9 + k * 3);
      }
    });
    groups.push({
      start,
      count: b.tris.length,
      slot: buckets.size > 1 ? groups.length + 1 : 0,
      hex: b.col < 0 ? null : hexOf(res.colors.palette[b.col]),
      name: b.name,
    });
    start += b.tris.length;
  }
  return { pos, groups, n: count, total: count, partial: !res.diagnostics.ok };
}

if (typeof self !== 'undefined' && self.postMessage) {
  self.onmessage = (e) => {
    let last = 0;
    try {
      const out = readStep(new TextDecoder().decode(e.data), (p) => {
        const now = performance.now();
        if (now - last < 120 || !p.total) return;
        last = now;
        self.postMessage({ progress: p.done / p.total });
      });
      self.postMessage({ model: out }, [out.pos.buffer]);
    } catch (err) {
      self.postMessage({ error: err.message === 'too big' || err instanceof RangeError ? 'too big' : 'damaged' });
    }
  };
}
