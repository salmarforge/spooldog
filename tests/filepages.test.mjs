// node tests/filepages.test.mjs: a file that is gone, the details panel's picture, a second upload of one name.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL('../app/static/' + p, import.meta.url), 'utf8');

// the 3D view of a missing file offers nothing to queue, size or star, and the next file gets the buttons back
const open = src('js/viewer/open.js');
assert.match(open, /classList\.remove\('gone'\)/);
assert.match(open, /gone\) \{ openPanel\(null\); \$\('viewer'\)\.classList\.add\('gone'\); \}/);
assert.match(src('css/09-viewer.css'), /#viewer\.gone #vtools, #viewer\.gone #tStar \{ display: none; \}/);

// a tall details panel scrolls instead of squashing its picture
assert.match(src('details.css'), /#dpanel > \* \{ flex-shrink: 0; \}/);

// the message names the file as it was saved, not as it was picked
const browse = src('js/browse.js');
assert.match(browse, /saved\.push\(r\.name \|\| f\.name\)/);
assert.match(browse, /name: saved\[0\], skipped/);
console.log('file pages: ok');
