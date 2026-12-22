// The STEP reader on the demo's two-part file: node tests/stepread.test.mjs
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import { readStep } from '../app/static/js/viewer/step-worker.js';

const text = readFileSync(new URL('../app/static/demo_stand.step', import.meta.url), 'utf8');
const m = readStep(text);
assert.deepStrictEqual(m.groups.map((g) => [g.name, g.slot]), [['base', 1], ['peg', 2]]);
assert.strictEqual(new Set(m.groups.map((g) => g.hex)).size, 2);
assert.strictEqual(m.partial, false);
const size = [0, 1, 2].map((a) => {
  const v = m.pos.filter((_, i) => i % 3 === a);
  return Math.round(v.reduce((x, y) => Math.max(x, y)) - v.reduce((x, y) => Math.min(x, y)));
});
assert.deepStrictEqual(size, [60, 30, 20]);
assert.throws(() => readStep(text.slice(0, text.length / 2)));
console.log(`ok: ${m.n} triangles, ${m.groups.length} parts, ${size.join(' x ')} mm`);
