// node tests/dupesbuttons.test.mjs: after files go to the trash, the redrawn page's buttons work again.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const js = readFileSync(new URL('../app/static/js/dupes.js', import.meta.url), 'utf8');
const trash = js.slice(js.indexOf('async function trashBatch'), js.indexOf('async function trashOne'));
assert.match(trash, /bulkBusy = false;[^\n]*\n\s*await load\(/);      // not busy any more when it redraws
console.log('duplicates buttons: ok');
