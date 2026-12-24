// node tests/firstpages.test.mjs: the welcome's words, and Setup, its dialogs and the shortcuts box.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const said = { matches: () => false, textContent: '', hidden: true, classList: { add() {}, remove() {}, toggle() {} }, replaceChildren() {}, append() {} };
const node = () => {
  const e = new EventTarget();
  return Object.assign(e, { children: [], hidden: false, append(...k) { e.children.push(...k); }, setAttribute() {}, focus() {},
    remove() { e.gone = true; }, showModal() {}, close() { e.dispatchEvent(new Event('close')); e.onclose?.(); } });
};
let body = node();
globalThis.window = Object.assign(new EventTarget(), { matchMedia: () => ({ matches: false, addEventListener() {} }) });
globalThis.location = { hash: '', origin: '' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.IntersectionObserver = globalThis.ResizeObserver = class { observe() {} unobserve() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = Object.assign(new EventTarget(), {
  title: '', body, createElement: node, getElementById: () => said, querySelector: () => null, querySelectorAll: () => [],
});

const { nowCategories, useFoldersLabel } = await import('../app/static/js/welcome.js');
assert.equal(nowCategories(1), '1 folder is now a category.');
assert.equal(nowCategories(3), '3 folders are now categories.');
assert.equal(useFoldersLabel(1), 'Use this folder as a category');

// a question asked over a page goes, unanswered, when that page goes
const { dialog } = await import('../app/static/js/ui.js');
const answer = dialog({ title: 'Delete this backup?' });
window.dispatchEvent(new Event('hashchange'));
assert.equal(await answer, null);
assert.ok(body.children.at(-1).gone);
assert.match(readFileSync(new URL('../app/static/js/backup.js', import.meta.url), 'utf8'), /leaveCloses\(d\);\n\s+d\.showModal/);

// the shortcuts box goes with its page
const { initHelp } = await import('../app/static/js/help.js');
let onDoc;
document.addEventListener = (type, fn) => { if (type === 'keydown') onDoc = fn; };
document.getElementById = (id) => (id === 'viewer' ? { hidden: true } : said);
globalThis.matchMedia = () => ({ matches: true, addEventListener() {} });
initHelp(() => {});
onDoc({ key: '?', preventDefault() {}, stopImmediatePropagation() {}, target: {} });
const box = body.children.at(-1);
assert.equal(box.hidden, false);
window.dispatchEvent(new Event('hashchange'));
assert.equal(box.hidden, true);

// Setup does not save a row the server would leave out
const { unfinished } = await import('../app/static/js/setup.js');
assert.equal(unfinished([{ name: 'Draft' }], 'name', 'x'), false);
assert.equal(unfinished([{ name: 'Draft' }, { name: '' }], 'name', 'x'), true);
assert.match(readFileSync(new URL('../app/static/js/setup.js', import.meta.url), 'utf8'), /power\.validity\.badInput/);
console.log('first pages: ok');
