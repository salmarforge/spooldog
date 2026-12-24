// The layer height the settings show is the one that is used: node tests/usedlayer.test.mjs
import assert from 'node:assert/strict';

globalThis.document = { querySelector: () => null, title: '' };
const { usedLayer } = await import('../app/static/js/utils.js');

assert.equal(usedLayer(9, 0.4), 0.3);
assert.equal(usedLayer(0.01, 0.4), 0.08);
assert.equal(usedLayer(0.2, 0.4), 0.2);
assert.equal(usedLayer(0.2, 0.2), 0.15);
console.log('usedlayer: ok');
