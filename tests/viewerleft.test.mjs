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

const src = (n) => readFileSync(new URL('../app/static/js/viewer/' + n, import.meta.url), 'utf8');
assert.match(css, /#viewer\.nomodel :is\(#vtools,/);                      // a file that will not draw has no tools
assert.match(src('open.js'), /classList\.add\('nomodel'\)[^\n]*\n\s*openPanel\(null\)/);   // nor the last file's panel
assert.match(src('open.js'), /later\.followActive = [\s\S]{0,700}viewerCanLine\(md\.path\)/);
assert.match(src('compare.js'), /later\.followActive\(\)/);
assert.match(src('panels.js'), /later\.followActive\(\)/);             // the spool line follows the picked model
console.log('broken file and compare: ok');
// Back on a file that is not in the library, the library model's tools and name go again.
assert.match(src('open.js'), /setDraftChrome\(!!md\.draft\);\s*if \(md\.draft\) \{[\s\S]{0,200}localChrome\(V\.localFile\);\s*showFile\(draftFile\./);
assert.match(src('delete.js'), /V\.models\[V\.active\]\.draft\) return;/);
assert.match(src('menu.js'), /document\.addEventListener\('pointerdown'[\s\S]{0,120}#vmenu, #tMore[^\n]*setMenuOpen\(false\)/);   // the menu does not stay open
console.log('menu closes: ok');

finger('pointerdown', true, 10); finger('pointerup', true, 10);          // left over: nothing
const before = taps;
view.dispatchEvent(Object.assign(new Event('pointerdown'), { isPrimary: true, button: 2, clientX: 10, clientY: 0 }));
view.dispatchEvent(Object.assign(new Event('pointerup'), { isPrimary: true, button: 2, clientX: 10, clientY: 0 }));
assert.equal(taps, before);                                              // a right click places no point
assert.match(src('open.js'), /if \(!V\.path\) return;[\s\S]{0,80}s\.indexOf\(V\.path\)/);   // stepping does not wait for the load
assert.match(src('open.js'), /back\(dirHash\(parentOf\(V\.path\)\)\)/);          // nor does closing to the folder
assert.match(src('open.js'), /setXray\(false\);\s*setMeasure\(false\);\s*setKeysOpen\(false\);\s*for/);   // measure is not carried on
assert.match(src('menu.js'), /if \(!\$\('vkeys'\)\.hidden\) return true;/);
assert.match(src('compare.js'), /if \(\$\('pkq'\)\.value\.trim\(\) !== q\) return;/);
console.log('step, measure, keys and search: ok');
