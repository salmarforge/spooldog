// The nameplate page's own reading of a names list: node --test tests/nameplate-read.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source = (p) => readFileSync(new URL(`../app/static/js/${p}`, import.meta.url), 'utf8');
// nameplate.js needs a page to load, so the one function is taken out of it
const decodeNames = new Function(`${source('nameplate.js').match(/^function decodeNames[\s\S]*?^}/m)[0]}; return decodeNames;`)();

test('a file that is not text is refused', () => {
  const sheet = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x14, 0, 0, 0, 0xc3, 0x9f]);
  assert.equal(decodeNames(sheet.buffer), null);
});

test('ordinary lists are still read', () => {
  const read = (bytes) => decodeNames(new Uint8Array(bytes).buffer);
  assert.equal(read(Buffer.from('Sam;Blue\r\nJo\tCoach\n')), 'Sam;Blue\r\nJo\tCoach\n');
  assert.equal(read(Buffer.from('\ufeffZoë\n', 'utf16le')), 'Zoë\n');
  assert.equal(read([0x5a, 0x6f, 0xeb]), 'Zoë');     // windows-1252
});

test('a preview is not asked whether it can be printed', () => {
  assert.match(source('viewer/open.js'), /viewerCanLine\(isDraft \? '' : path, plate\)/);
});

test('a row’s own back comes after | or from columns headed Back', async () => {
  const { splitRows } = await import(`data:text/javascript,${encodeURIComponent(source('nameplate-many.js'))}`);
  assert.deepEqual(splitRows([['Biscuit | 555-0142', 'I’m chipped'], ['Bo']]).rows,
    [{ lines: ['Biscuit'], back: ['555-0142', 'I’m chipped'] }, { lines: ['Bo'], back: [] }]);
  assert.deepEqual(splitRows([['Name', 'Back', 'Line 2'], ['Biscuit', '555-0142', 'Cat']]),
    { headed: true, rows: [{ lines: ['Biscuit', 'Cat'], back: ['555-0142'] }] });
});
