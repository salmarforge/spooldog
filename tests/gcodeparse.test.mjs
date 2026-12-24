// The Layers view's parser on a tiny file: node --test tests/gcodeparse.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { GcodeParser, KIND, TooBig } from '../app/static/js/gcodeparse.js';

const read = (text, opts, size = 7) => {
  const p = new GcodeParser(opts);
  const bytes = new TextEncoder().encode(text);
  for (let i = 0; i < bytes.length; i += size) p.feed(bytes.subarray(i, i + size));   // lines cut across chunks
  return p.finish();
};
const kinds = (r) => [...r.meta].map((m) => m & 15);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-4, `${a} is not ${b}`);

const TINY = `; thumbnail begin 1x1
M83
;TYPE:Custom
G1 X100 E5 ; priming
;LAYER_CHANGE
;Z:0.2
;HEIGHT:0.2
G1 Z0.6
G1 X0 Y0
G1 Z0.2
;TYPE:Outer wall
G1 X10 E1
;TYPE:Support
G1 Y10 E1
;LAYER_CHANGE
;Z:0.4
;HEIGHT:0.2
G1 Z0.4
T1
; FEATURE: Sparse infill
G1 X0 E1
M82
G92 E0
G1 Y0 E1
G1 X5 E0.5
; filament_colour = #FF0000;#00FF00
`;

test('layers, kinds, tools, travel and both ways of counting extrusion', () => {
  const r = read(TINY);
  assert.equal(r.layers, 2);
  assert.deepEqual([...r.layerStart], [0, 2, 4]);      // the move back with less filament is travel
  assert.deepEqual(kinds(r), [KIND.first, KIND.support, KIND.sparse, KIND.sparse]);
  assert.deepEqual(r.tools, [0, 1]);
  assert.deepEqual(r.colours, ['#FF0000', '#00FF00']);
  near(r.layerZ[1], 0.4);
  near(r.pos[2], 0.1);                                  // drawn in the middle of its layer
  assert.equal(r.max[0], 10);                           // the priming line is not part of the print
  assert.ok(r.travel.length > 0);
});

test('arcs, relative moves and layers by height when nothing is marked', () => {
  const r = read('G1 X10 Y0 Z0.3\nG3 X-10 Y0 I-10 J0 E2\nG91\nG1 Z0.3\nG1 X5 E1\n');
  assert.equal(r.layers, 2);
  assert.equal(r.hasTypes, false);
  assert.ok(r.layerStart[1] > 10);
  near(r.max[1], 10);
  near(r.pos[r.count * 6 - 3], -5);
});

test('a print past the limit loses infill first, then says it is too big', () => {
  let text = 'M83\n;LAYER_CHANGE\nG1 Z0.2\nG1 X1 E1\n;LAYER_CHANGE\nG1 Z0.4\n;TYPE:Outer wall\n';
  for (let i = 0; i < 40; i++) text += `G1 X${i * 10} Y${i % 2} E1\n`;
  text += ';TYPE:Sparse infill\n';
  for (let i = 0; i < 80; i++) text += `G1 X${i * 10} Y${5 + (i % 2)} E1\n`;
  const r = read(text, { limit: 100 }, 999);
  assert.deepEqual(r.dropped, [KIND.sparse]);
  assert.ok(r.count > 0 && r.count <= 100);
  assert.throws(() => read(text, { limit: 10 }, 999), TooBig);
  assert.throws(() => read('GCDE\u0001\u0000'), TooBig);
});

test('a print of very short lines is joined until it fits, without joining across a break', () => {
  const at = (i) => { const a = i / 200; return `X${(10 * Math.cos(a)).toFixed(4)} Y${(10 * Math.sin(a)).toFixed(4)}`; };   // 0.05 mm each
  let text = `M83\n;LAYER_CHANGE\nG1 Z0.2\n;TYPE:Outer wall\nG1 ${at(0)}\n`;
  for (let i = 1; i <= 400; i++) text += `G1 ${at(i)} E0.01\n`;
  text += `G1 ${at(500)}\n`;                       // travel
  for (let i = 501; i <= 700; i++) text += `G1 ${at(i)} E0.01\n`;
  text += 'T1\n';
  for (let i = 701; i <= 900; i++) text += `G1 ${at(i)} E0.01\n`;
  const r = read(text, { limit: 200 }, 999);
  assert.ok(r.count <= 200, `${r.count} lines`);
  let length = 0;
  for (let i = 0; i < r.count; i++) {
    const [x0, y0, , x1, y1] = r.pos.subarray(i * 6, i * 6 + 5);
    length += Math.hypot(x1 - x0, y1 - y0);
    assert.ok(10 - Math.hypot((x0 + x1) / 2, (y0 + y1) / 2) < 0.05, 'a line cuts inside the curve');
  }
  assert.ok(Math.abs(length - 40) < 0.1, `${length} mm drawn of 40`);           // 800 lines of 0.05, the travel not drawn
  assert.equal([...r.meta].filter((m) => m >> 4 === 1).length > 0, true);
});

test('a tiny loop is not folded to a dot', () => {
  let text = 'M83\n;LAYER_CHANGE\nG1 Z0.2\n;TYPE:Outer wall\n';
  for (let n = 0; n < 20; n++) {
    text += `G1 X${n} Y0\nG1 X${n}.05 Y0 E0.01\nG1 X${n}.05 Y0.05 E0.01\nG1 X${n} Y0.05 E0.01\nG1 X${n} Y0 E0.01\n`;
  }
  const r = read(text, { limit: 70 }, 999);
  for (let i = 0; i < r.count; i++) {
    assert.ok(Math.hypot(r.pos[i * 6 + 3] - r.pos[i * 6], r.pos[i * 6 + 4] - r.pos[i * 6 + 1]) > 0.04);
  }
});
