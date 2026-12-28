// node tests/boxes.test.mjs: messages, boxes and pictures shared by every page, with long names and no server.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const el = () => ({
  hidden: false, textContent: '', innerHTML: '', className: '', dataset: {}, style: {}, kids: [],
  classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
  append(...k) { this.kids.push(...k); }, replaceChildren(...k) { this.kids = k; },
  setAttribute() {}, removeAttribute() {}, addEventListener() {}, matches: () => false,
  querySelector: () => null, querySelectorAll: () => [],
});
const els = {};
globalThis.document = {
  title: '', body: el(), documentElement: el(), createElement: el, createElementNS: el, addEventListener() {},
  getElementById: (id) => (els[id] ||= el()), querySelector: () => null, querySelectorAll: () => [],
};
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.location = { hash: '' };
globalThis.history = { state: null, pushState() {} };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };

const ui = await import('../app/static/js/ui.js');

// no server: said plainly, not in the browser's words
ui.toast('Failed to fetch', 1);
assert.equal(els.toast.kids.at(-1).textContent, 'The server did not answer');
assert.equal(ui.errorState('Could not open this: Failed to fetch').kids[0].textContent, 'Could not open this: the server did not answer');
ui.toast('Upload failed', 1);
assert.equal(els.toast.kids.at(-1).textContent, 'Upload failed');

// a picture that does not load says so, with its note once
ui.openPhoto('a.jpg', [{ p: 'a.jpg', note: 'First layer lifted' }]);
els.photoImg.onerror();
assert.equal(els.photoImg.hidden, true);
assert.equal(els.pcap.textContent, 'This picture could not be loaded · First layer lifted');

// pages that could not be read do not report something else
const { openApprovals } = await import('../app/static/js/approvals.js');
await openApprovals();
assert.equal(els.apList.kids[0].kids[0].textContent, 'Could not load approvals right now.');
const { loadCatalog } = await import('../app/static/js/api.js');
assert.equal(await loadCatalog(true), false);

// long names wrap, and a message is as wide as its words up to its limit
const css = readFileSync(new URL('../app/static/css/10-dialogs-desktop.css', import.meta.url), 'utf8');
const rule = (name) => css.slice(css.indexOf(`\n${name} {`)).split('}')[0];
for (const name of ['#toast', '#pcap']) {
  assert.match(rule(name), /width: max-content/);
  assert.match(rule(name), /overflow-wrap: anywhere/);
}
assert.match(rule('dialog.dlg h3, dialog.dlg p'), /overflow-wrap: anywhere/);
assert.match(readFileSync(new URL('../app/static/css/01-base.css', import.meta.url), 'utf8'), /\.err \{[^}]*overflow-wrap: anywhere/);
console.log('boxes: ok');
process.exit(0);
