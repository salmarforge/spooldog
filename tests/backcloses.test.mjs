// node tests/backcloses.test.mjs: Back closes a preview and stays on the page under it.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { backCloses, leaveCloses } from '../app/static/js/backcloses.js';

const steps = [null];
globalThis.window = new EventTarget();
globalThis.history = {
  get state() { return steps.at(-1); },
  pushState(s) { steps.push(s); },
  back() { steps.pop(); window.dispatchEvent(new Event('popstate')); },
};
let closes = 0;
let done;
const open = () => { done = backCloses(() => { closes++; done(); }); };

open();
assert.equal(steps.length, 2);
history.back();                        // Back: closed once, and still on the page
assert.deepEqual([closes, steps.length], [1, 1]);

open();
done();                                // its own button: the extra step goes too, and nothing is closed twice
assert.deepEqual([closes, steps.length], [1, 1]);

open();
history.pushState(null);               // a picker opened over the preview, closed with Back: the preview stays
history.back();
assert.deepEqual([closes, steps.length], [1, 2]);
history.back();
assert.deepEqual([closes, steps.length], [2, 1]);
const sheet = new EventTarget();
let shut = 0;
sheet.close = () => { shut++; sheet.dispatchEvent(new Event('close')); };
leaveCloses(sheet);
window.dispatchEvent(new Event('hashchange'));      // the page under the sheet went away
window.dispatchEvent(new Event('hashchange'));
assert.equal(shut, 1);

// the label sheet goes with its page
assert.match(readFileSync(new URL('../app/static/js/spoollabel.js', import.meta.url), 'utf8'), /showModal\(\);\n  leaveCloses\(d\);/);
for (const f of ['headspool', 'ownpic', 'packfiles']) {
  const s = readFileSync(new URL(`../app/static/js/${f}.js`, import.meta.url), 'utf8');
  assert.equal(s.match(/leaveCloses\(d\);/g)?.length, s.match(/d\.showModal\(\);/g).length, f);
}
// the slicer settings close with Back, and Escape in a box asked over them leaves them open
const orca = readFileSync(new URL('../app/static/js/orca-modal.js', import.meta.url), 'utf8');
assert.match(orca, /backCloses\(\(\) => close\(\)\)/);
assert.match(orca, /forgetBack\(\);/);
assert.match(orca, /e\.key === 'Escape' && !document\.querySelector\('dialog\[open\]'\)/);
console.log('back closes: ok');
