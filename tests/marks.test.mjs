// node tests/marks.test.mjs: What's new and Help read `code` and **bold** alike.
import assert from 'node:assert/strict';

const node = (tag) => ({
  tag, kids: [], append(...k) { this.kids.push(...k); }, addEventListener() {},
  set textContent(t) { this.kids = [t]; },
});
globalThis.document = { title: '', querySelector: () => null, getElementById: () => null, createElement: node, createDocumentFragment: () => node('') };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
const { marked } = await import('../app/static/js/utils.js');
const { inline } = await import('../app/static/js/help.js');

const html = (n) => (typeof n === 'string' ? n : n.tag ? `<${n.tag}>${n.kids.map(html).join('')}</${n.tag}>` : n.kids.map(html).join(''));

assert.equal(html(marked('**Set `PORT`** to a `free * one`.')), '<b>Set <code>PORT</code></b> to a <code>free * one</code>.');
assert.equal(html(inline('See [the `ask` helper](assistants.md).', 'index')), 'See <a>the <code>ask</code> helper</a>.');
console.log('marks: ok');
