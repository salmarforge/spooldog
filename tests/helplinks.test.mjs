// node tests/helplinks.test.mjs: a link in the guide to a heading names a heading that is there.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
globalThis.document ??= { title: '', querySelector: () => null, getElementById: () => null };
globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {} });
const { slug, partHref } = await import('../app/static/js/help.js');

assert.equal(slug('Can I print this now?'), 'can-i-print-this-now');
assert.equal(slug('5. Install it as an app'), '5-install-it-as-an-app');
assert.equal(partHref('configuration.md#the-wish-page', 'queue'), '#help/configuration/the-wish-page');
assert.equal(partHref('#quickstart', 'index'), '#help/index/quickstart');
assert.equal(partHref('queue.md', 'index'), '#help/queue');
assert.equal(partHref('https://example.org/', 'index'), '');

const docs = new URL('../docs/', import.meta.url);
const pages = readdirSync(docs).filter((f) => f.endsWith('.md')).map((f) => f.slice(0, -3));
const text = Object.fromEntries(pages.map((p) => [p, readFileSync(new URL(p + '.md', docs), 'utf8')]));
const heads = Object.fromEntries(pages.map((p) => [p, [...text[p].matchAll(/^#{1,4}\s+(.+)$/gm)].map((m) => slug(m[1].replace(/[`*]/g, '')))]));
let n = 0;
for (const p of pages) {
  for (const [, to] of text[p].matchAll(/\]\(([^)\s]*#[^)\s]+)\)/g)) {
    const [, page, part] = partHref(to, p).split('/');
    if (!part) continue;
    assert.ok(heads[page]?.includes(part), `${p}.md links to ${to}`);
    n++;
  }
}
assert.ok(n > 5);
console.log('help links: ok');
