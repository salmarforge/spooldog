// What the page says after an upload: node --test tests/uploadmsg.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { uploadedMessage, saysEmptyWrongly } from '../app/static/js/uploadmsg.js';

test('two files agree in number, and no place is offered before there is a category', () => {
  assert.equal(uploadedMessage({ count: 2 }), 'Added 2 files. They are under New uploads on Home. To sort them, add a category in Setup.');
});

test('with categories the reader picks a place', () => {
  assert.equal(uploadedMessage({ count: 1, name: 'cup.stl', categories: 1 }), 'Added cup.stl. It is under New uploads: pick where it goes there.');
  assert.match(uploadedMessage({ count: 3, categories: 2, skipped: 1 }), /^Added 3 files \(1 skipped: not a model\)\. They are .*: pick where they go there\.$/);
});

test('a site that files by itself says so', () => {
  assert.match(uploadedMessage({ count: 2, filer: true }), /when their places are clear, are filed within about 3 minutes\.$/);
});

test('no "your library is empty" beside models that are listed', () => {
  assert.equal(saysEmptyWrongly({ models: 0, loose: 0 }, 2), true);
  assert.equal(saysEmptyWrongly({ models: 0, loose: 0 }, 0), false);
  assert.equal(saysEmptyWrongly({ models: 2, loose: 2 }, 2), false);
  assert.equal(saysEmptyWrongly({ models: 0, loose: 0, indexing: true }, 3), false);
});
