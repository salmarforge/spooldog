// node tests/toprint.test.mjs
import assert from 'node:assert/strict';
import { toPrint } from '../app/static/js/toprint.js';

const items = [{ id: 1, status: 'queued' }, { id: 2, status: 'sliced' }, { id: 3, status: 'uploaded' },
  { id: 4, status: 'printed' }, { id: 5, status: 'queued', wont_print: true }];
assert.deepEqual(toPrint(items).map((i) => i.id), [1, 2, 3]);
assert.deepEqual(toPrint(undefined), []);
console.log('toprint: ok');
