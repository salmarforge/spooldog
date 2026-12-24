// node tests/sizeboxes.test.mjs: a typed size past the limits shows what was used, also in the box being typed in.
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

const three = ['Vector2', 'Vector3', 'Plane', 'Raycaster', 'Box3', 'Group', 'Mesh', 'GridHelper', 'LineSegments',
  'EdgesGeometry', 'BoxGeometry', 'PlaneGeometry', 'BufferGeometry', 'BufferAttribute', 'LineBasicMaterial',
  'MeshBasicMaterial', 'MeshStandardMaterial', 'ShaderMaterial', 'Color', 'Sphere', 'Line', 'SphereGeometry'];
// anything asked of a three.js object answers with another one
const stub = `const any = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => 0 : typeof k === 'symbol' ? undefined : (Object.hasOwn(t, k) ? t[k] : (t[k] = any()))), construct: () => any(), apply: () => any() });`
  + three.map((n) => `export const ${n} = any();`).join('');
registerHooks({
  resolve: (spec, ctx, next) => {
    const s = spec === 'three' ? stub : spec.endsWith('OrbitControls.js') ? 'export class OrbitControls {}' : '';
    return s ? { url: 'data:text/javascript,' + encodeURIComponent(s), shortCircuit: true } : next(spec, ctx);
  },
});
const els = {};
const el = () => ({
  value: '', on: {}, style: {}, classList: { toggle() {}, contains: () => false, add() {}, remove() {} },
  setAttribute() {}, append() {}, addEventListener(type, fn) { this.on[type] = fn; },
});
globalThis.document = { title: '', querySelector: () => null, getElementById: (id) => (els[id] ||= el()), createElement: el };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.window = { innerWidth: 1366, matchMedia: globalThis.matchMedia, addEventListener() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });

const { wire } = await import('../app/static/js/viewer/size.js');
const { V, later } = await import('../app/static/js/viewer/state.js');
later.renderPills = () => {};
const vec = (x, y, z) => ({ x, y, z, clone: () => vec(x, y, z), multiplyScalar: (f) => vec(x * f, y * f, z * f) });
const md = { scale: 100, size: vec(40, 36, 30), root: { scale: { setScalar() {} }, position: { set() {}, x: 0 } }, mesh: {
  geometry: { boundingBox: { min: { z: 0 }, max: { z: 30 } }, attributes: { position: { array: [] } } } } };
V.models = [md];
V.scene = { add() {}, remove() {} };
const other = () => new Proxy(function () {}, { get: (t, k) => (typeof k === 'symbol' ? () => 1 : (t[k] ||= other())), apply: () => other() });
V.camera = other();
V.controls = other();
wire();
const type = (id, value) => {
  const box = document.getElementById(id);
  box.value = value;
  document.activeElement = box;
  box.on.change();
};

type('scaleNum', '5000');
assert.equal(els.scaleNum.value, 2000);
type('heightNum', '0.01');
assert.equal(els.heightNum.value, '0.3');
type('scaleNum', '0');
assert.equal(els.scaleNum.value, 100);
console.log('size boxes: ok');
