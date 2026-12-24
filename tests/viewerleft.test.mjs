// node tests/viewerleft.test.mjs: what one view leaves for the next, and compare on a narrow screen.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';

const stubs = {
  three: 'export class Vector3 {} export class Plane {} export class Raycaster {}',
  '/vendor/OrbitControls.js': 'export class OrbitControls {}',
};
registerHooks({
  resolve: (spec, ctx, next) => (spec in stubs
    ? { url: 'data:text/javascript,' + encodeURIComponent(stubs[spec]), shortCircuit: true }
    : next(spec, ctx)),
});
const els = {};
const el = () => ({ hidden: false, textContent: '', classList: { toggle() {} }, setAttribute() {} });
globalThis.document = { title: '', querySelector: () => null, getElementById: (id) => (els[id] ||= el()), createElement: el };
globalThis.window = { innerWidth: 390 };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });

const { setMeasure, measureReset } = await import('../app/static/js/viewer/scene.js');
setMeasure(true);
els.mhint.textContent = 'Tap again to start a new measurement';
measureReset();                  // a cut, another model or a removed one drops the measurement
assert.equal(els.mhint.textContent, 'Tap two points on the model to measure');

const css = readFileSync(new URL('../app/static/css/09-viewer.css', import.meta.url), 'utf8');
assert.match(css, /\n\.pill \{\s*flex: 0 1 auto;\s*min-width: 0;/);      // names give way
assert.match(css, /\n\.pill\.x \{ flex: none;/);                          // the ✕ does not
console.log('viewer left-overs: ok');

const { onTap } = await import('../app/static/js/viewer/tap.js');
const view = new EventTarget();
let taps = 0;
onTap(view, () => { taps++; });
const finger = (type, isPrimary, x) => view.dispatchEvent(Object.assign(new Event(type), { isPrimary, clientX: x, clientY: 0 }));
finger('pointerdown', true, 10); finger('pointerup', true, 12);
assert.equal(taps, 1);
finger('pointerdown', true, 10); finger('pointerdown', false, 80);      // a zoom with one finger resting
finger('pointerup', true, 10); finger('pointerup', false, 80);
assert.equal(taps, 1);
console.log('two fingers: ok');

// a file that fails to load shows no tool that needs its model
const openJs = readFileSync(new URL('../app/static/js/viewer/open.js', import.meta.url), 'utf8');
assert.match(openJs, /openPanel\(null\); \$\('viewer'\)\.classList\.add\('broken'\)/);
assert.match(openJs, /classList\.remove\('gone', 'broken'\)/);
assert.match(css, /#viewer\.broken :is\(#tColour, #tSize, #tAR, #tQueue\) \{ display: none; \}/);
console.log('broken file: ok');
