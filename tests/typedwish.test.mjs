// node tests/typedwish.test.mjs: a tag typed but not added is kept by Done; the wish page copes without a connection.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL('../app/static/' + p, import.meta.url), 'utf8');

const tags = src('js/tags.js');
assert.match(tags, /document\.activeElement === inp && !inp\.value\.trim\(\)\) return;\n\s+if \(addTypedTag && !\(await addTypedTag\(\)\)\) return;/);
assert.match(tags, /addTypedTag = addTyped;/);

const wish = src('wish/wish.js');
assert.match(wish, /catch \{\n\s+throw new Error\('No connection/);
assert.match(wish, /if \(failed\) load\(true\)/);
assert.match(wish, /addEventListener\('online', again\)/);
console.log('typed tag and wish page: ok');
