// node tests/pictures.test.mjs: small pictures take turns, so the next page never waits for a free connection; and
// what else a page does when the reader leaves it halfway.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL('../app/static/' + p, import.meta.url), 'utf8');

let tell;
const watched = new Set();
globalThis.IntersectionObserver = class {
  constructor(fn) { tell = (ims, isIntersecting = true) => fn(ims.map((target) => ({ target, isIntersecting }))); }
  observe(im) { watched.add(im); }
  unobserve(im) { watched.delete(im); }
};
const picture = () => Object.assign(new EventTarget(), {
  isConnected: true, src: '', removeAttribute() { this.src = ''; },
});
const { loadPicture } = await import('../app/static/js/pictures.js');
const asked = (list) => list.map((im) => (im.src ? 1 : 0)).join('');

const old = Array.from({ length: 6 }, picture);
old.forEach((im, i) => loadPicture(im, '/thumb?' + i));
assert.equal(asked(old), '000000');              // nothing before it is near the screen
tell(old.slice(0, 5));
assert.equal(asked(old), '111000');              // three at once; the rest of the connections stay free
old[0].dispatchEvent(new Event('load'));
assert.equal(asked(old), '111100');
old[1].dispatchEvent(new Event('error'));        // one that cannot be drawn makes room too
assert.equal(asked(old), '111110');
tell([old[5]]);
tell([old[5]], false);                           // scrolled past before its turn: not asked for
old[2].dispatchEvent(new Event('load'));
assert.equal(asked(old), '111110');

// another page: what the old one still waits for is given up, and the new page's pictures start at once
for (const im of old) im.isConnected = false;
const fresh = Array.from({ length: 4 }, picture);
fresh.forEach((im, i) => loadPicture(im, '/thumb?n' + i));
tell(fresh);
assert.equal(asked(fresh), '1110');
assert.equal(asked(old), '111000');
assert.ok(watched.has(old[3]));                  // put back on the page (Undo), it loads after all

// the library's cards use it
for (const f of ['js/ui.js', 'js/catalogs.js', 'js/browse.js']) assert.match(src(f), /loadPicture\(im, /);

// a next page that fails is asked for again by scrolling, not in a tight loop
const paged = src('js/browse.js').match(/function pagedModels[\s\S]*?\n\}/)[0];
assert.ok(paged.indexOf('io.unobserve(sen)') < paged.indexOf('} catch {'));

// Setup keeps what was typed when it is opened again, unless its lists were changed elsewhere
assert.match(src('js/setup.js'), /render\(lists\(\) === drawn \? 'none' : 'all'\)/);
// a backup made by hand holds what is ticked
assert.match(src('js/backup.js'), /backup\/now', \{ pictures: pics\.checked, timelapses: lapses\.checked \}/);
// the history's rows add up to their day
assert.match(src('js/planner.js'), /fmtMin\(r\.minutes \* r\.copies\)[\s\S]{0,80}r\.grams \* r\.copies/);
console.log('pictures: ok');
