// node tests/pagesback.test.mjs: Back over the spool form and the file dialogs, a tagged search, touch buttons.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL('../app/static/' + p, import.meta.url), 'utf8');

// the spool form and the shopping list each hold a Back step, and the list gives it up
const fil = src('js/filaments.js');
assert.match(fil, /function listHead\(\) \{\n\s+if \(leaveView\) \{ leaveView\(\); leaveView = null; \}/);
assert.equal(fil.match(/^ {2}holdBack\(\);$/gm).length, 2);
// and a step left behind for another page is not spent on the same list twice
assert.match(fil, /if \(!leaveView && history\.state && history\.state\.backCloses\) history\.back\(\);/);

// dialogs about the page under them go with it
assert.match(src('js/tags.js'), /leaveCloses\(d\);\n\s+inp\.disabled/);
assert.match(src('js/credits.js'), /leaveCloses\(d\);\n\s+cancel\.onclick/);
assert.match(src('js/catalogs.js'), /function mkDialog[\s\S]{0,400}leaveCloses\(d\);/);

// with words typed, an empty search is not blamed on the tags
assert.match(src('js/browse.js'), /\} else if \(sel\.length && !q\) \{/);

// on touch: the card's round button stays round, a filter chip's words stay in the middle
const touch = src('css/16-tablet.css');
assert.match(touch, /\.cdel \{ min-height: 28px; \}/);
assert.match(touch, /\.kchip \{ flex-wrap: wrap; align-content: center; \}/);
// a print log that could not be read says so, keeps what it had and is asked for again
const printer = src('js/printer.js');
assert.match(printer, /if \(j\.error && state\.printerHist && state\.printerHist\.jobs\.length\) j\.jobs = state\.printerHist\.jobs;/);
assert.match(printer, /title: 'Print log not read'/);
assert.match(printer, /state\.printerData\.state !== 'offline'\) loadPrinterHist\(\);/);
// the print queue's close button goes back to the library
assert.match(src('app.js'), /\$\('qclose'\)\.onclick = \(\) => back\('#\/'\);/);
// a collection's Close and Delete go up without leaving the level just left behind them
const coll = src('js/collections.js');
assert.match(coll, /if \(up\) goUp\(up\); else back\('#\/'\);/);
assert.match(coll, /goUp\(collHash\(upOf\(c\)\)\);/);
console.log('pages back: ok');
