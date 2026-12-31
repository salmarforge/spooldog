// The nameplate form's own memory, run with `node tests/nameplate-form.test.mjs`.
import assert from 'node:assert/strict';
import { applyKind, keepForm, saveStyle, useStyle } from '../app/static/js/nameplate-kinds.js';

const lines = () => [{ text: '' }, { text: '' }, { text: '' }];

// what was typed is there again after a reload
const store = new Map();
const page = () => {
  const heard = {};
  return { heard, addEventListener: (type, f) => { heard[type] = f; },
    sessionStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) } };
};
const first = { names: '' };
const win = page();
keepForm(first, win);
first.names = 'Biscuit';
win.heard.pagehide();
const again = { names: '' };
keepForm(again, page());
assert.equal(again.names, 'Biscuit');

// a spool tag's link does not follow onto a pet tag; a link typed by hand does
const form = { lines: lines(), qr: 'https://example.com/spool', spoolQr: 'https://example.com/spool' };
applyKind(form, 'pet');
assert.equal(form.qr, '');
form.qr = 'call me';
applyKind(form, 'pet');
assert.equal(form.qr, 'call me');

// nor does a saved pet style keep it
const kept = new Map();
globalThis.localStorage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v) };
applyKind(form, 'pet');
saveStyle(form);
Object.assign(form, { kind: 'keychain', qr: 'https://example.com/spool' });
useStyle(form);
assert.equal(form.qr, '');

console.log('ok');
