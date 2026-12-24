// The converter's spool choice, and the layer view's stylesheet: node --test tests/convertpick.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { keepPicks, pickSpool } from '../app/static/js/convertpick.js';
import { stylesheet } from '../app/static/js/stylesheet.js';

const spools = [{ id: 'a', hex: '#111111' }, { id: 'b', hex: '#222222' }];
const row = (slot) => ({ slot, origHex: '#FF0000', spool: spools[0], hex: '#111111', reason: 'closest colour' });

test('what the user picked outlives a new proposal', () => {
  const picks = new Map([[1, 'b'], [2, ''], [3, 'gone']]);
  const rows = [1, 2, 3, 4].map(row);
  for (const r of rows) keepPicks(picks, r, spools);
  assert.deepEqual(rows.map((r) => r.hex), ['#222222', '#FF0000', '#111111', '#111111']);
  assert.equal(rows[1].spool, null);
  assert.equal(rows[3].reason, 'closest colour');
  assert.equal(pickSpool(row(1), 'gone', spools), false);
});

test('a stylesheet is added once and waited for', async () => {
  const added = [];
  globalThis.document = { createElement: () => ({}), head: { append: (l) => added.push(l) } };
  let ready = false;
  const first = stylesheet('/x.css').then(() => { ready = true; });
  const second = stylesheet('/x.css');
  await new Promise((r) => setTimeout(r));
  assert.equal(ready, false);
  added[0].onload();
  await Promise.all([first, second]);
  assert.equal(added.length, 1);
});
