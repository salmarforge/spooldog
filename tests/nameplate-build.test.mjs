// The tag the page builds, for every shape, font and choice: node --test tests/nameplate-build.test.mjs
// The letters and the code come from the server's own functions, and what is built goes back through its check.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from '../app/static/js/tag/build.js';
import { pack, pressIn, openScad } from '../app/static/js/tag/files.js';

const app = fileURLToPath(new URL('../app', import.meta.url));
const dir = mkdtempSync(join(tmpdir(), 'spooldog-tag-'));
const python = (code) => execFileSync('python3', ['-s', '-c', code], {
  env: { ...process.env, PYTHONPATH: `${app}/lib:${app}`, PRINTS_CACHE: dir, PRINTS_DATA: dir }, maxBuffer: 1e8, stdio: ['ignore', 'pipe', 'ignore'],
}).toString().trim().split('\n').pop();      // the last line: the log comes before it
const { sheets, grid, icon, smile } = JSON.parse(python(`
import json, plateicons, platettf, platefonts as pf, nameplate as npl
print(json.dumps({"sheets": {k: pf.api_glyphs(k, False, platettf.DEFAULT_FONT)[1] for k in pf.FONTS},
                  "grid": npl.api_qr("https://example.com/tag")[1]["grid"], "icon": npl._flat_groups(plateicons.ICONS["heart"]), "smile": npl._flat_groups(plateicons.ICONS["smile"])}))`));

const SHAPES = ['rounded', 'oval', 'pill', 'circle', 'rect', 'bone', 'paw', 'heart', 'fish', 'cat', 'letters'];
const base = { plate_mm: 2, text_mm: 1.5, margin_mm: 2, fixing: 'keyring', ring: { pos: 'auto', d_mm: 5, edge_mm: 3 }, edge: 'round', lines: [{ text: 'Biscuit', size_mm: 9 }] };
const make = (spec, font = 'archivo') => build({ ...base, ...spec }, { font: sheets[font], backFont: sheets.atkinson, nozzle: 0.4, qr: spec.qr ? grid : null, icon: spec.icon ? icon : null });

function closed(m) {
  const n = m.pos.length / 3, edges = new Set();
  for (let i = 0; i < m.tri.length; i += 3) {
    for (let k = 0; k < 3; k++) {
      const a = m.tri[i + k], b = m.tri[i + (k + 1) % 3], key = a * n + b;
      if (a === b || edges.has(key)) return false;
      edges.add(key);
    }
  }
  for (const k of edges) if (!edges.has((k % n) * n + Math.floor(k / n))) return false;
  return m.volume() > 0;
}
function sound(t, label) {
  assert.ok(t.ok, `${label}: ${t.error} ${t.detail || ''}`);
  for (const [part, m] of Object.entries(t.bodies)) assert.ok(m.empty || closed(m), `${label}: ${part} is not closed`);
  assert.ok(!t.bodies.plate.empty && !t.bodies.text.empty, label);
  return t;
}
const gap = (a, b) => {
  let d = Infinity;
  for (let i = 0; i < a.length; i += 2) {
    for (let j = 0; j < b.length; j += 2) {
      const k = (j + 2) % b.length, dx = b[k] - b[j], dy = b[k + 1] - b[j + 1];
      const t = Math.min(1, Math.max(0, ((a[i] - b[j]) * dx + (a[i + 1] - b[j + 1]) * dy) / (dx * dx + dy * dy)));
      d = Math.min(d, Math.hypot(a[i] - b[j] - t * dx, a[i + 1] - b[j + 1] - t * dy));
    }
  }
  return d;
};

test('every shape is closed in every font, sized by the name or by the user', () => {
  for (const font of Object.keys(sheets)) {
    for (const shape of SHAPES) {
      for (const text of ['Bo', 'Sir Barksalot']) {
        for (const size of [undefined, { h_mm: 22 }]) sound(make({ shape, size, lines: [{ text, size_mm: 9 }] }, font), `${font} ${shape} ${text}`);
      }
    }
  }
});

test('a hole keeps its wall and stays off the letters, wherever it is', () => {
  for (const shape of SHAPES) {
    for (const pos of ['auto', 'left', 'top', 'corners', 'sides']) {
      const t = sound(make({ shape, ring: { pos, d_mm: 5, edge_mm: 3 }, border: { w_mm: 1.2, h_mm: 1 } }), `${shape} ${pos}`);
      const { outer, through, letters } = t.flat;
      assert.equal(through.length, ['corners', 'sides'].includes(pos) ? 2 : 1);
      for (const h of through) {
        assert.ok(gap(h, outer) > 2.7, `${shape} ${pos}: wall ${gap(h, outer)}`);
        for (const g of letters) assert.ok(gap(h, g.outer) > 0.9, `${shape} ${pos}: letters ${gap(h, g.outer)}`);
      }
    }
    for (const fixing of ['none', 'screws', 'slot']) sound(make({ shape, fixing }), `${shape} ${fixing}`);
  }
});

test('letter styles, the back, pictures and pockets build closed on every shape', () => {
  const back = { lines: ['555-0142', 'I’m chipped'], size_mm: 4, style: 'cut' };
  for (const shape of SHAPES) {
    const lines = [{ text: 'Biscuit', size_mm: 9 }, { text: 'Smith', size_mm: 7 }];
    for (const [label, spec] of Object.entries({
      flush: { face_down: true }, cut: { cut_in: true, plate_mm: 3 }, outline: { outline: { w_mm: 1.2 } }, bold: { bolden_mm: 0.4 },
      spaced: { spacing_mm: -0.8, first_scale: 1.5 }, icon: { icon: { side: 'left', scale: 0.8 } }, back: { back },
      flushBack: { face_down: true, back: { ...back, style: 'flush' } }, code: { qr: 'x' }, pockets: { pockets: ['magnet_6x2'] },
    })) sound(make({ shape, lines, ...spec }), `${shape} ${label}`);
  }
  assert.match(make({ qr: 'x', shape: 'bone', size: { h_mm: 22 } }).problem, /no room for a QR code.*Fits the text/);
  assert.match(make({ lines: [{ text: 'Bi一', size_mm: 9 }] }).error, /has no letter 一/);
});

test('a size of the user’s own is the size of the whole tag', () => {
  for (const shape of ['bone', 'paw', 'heart', 'pill', 'rounded']) {
    const [w, h] = make({ shape, size: { w_mm: 60, h_mm: 40, whole: true } }).size_mm;
    assert.ok(w < 60.5 && h < 40.5 && (w > 59 || h > 39), `${shape} ${w} × ${h}`);
  }
});

test('the server takes what is built, and the file has the size of the view', () => {
  const sizes = [];
  const files = SHAPES.flatMap((shape) => [false, true].map((down) => {
    const t = make({ shape, face_down: down, back: { lines: ['555-0142'], size_mm: 4, style: 'cut' } }, 'pacifico');
    sizes.push(t.size_mm);
    const file = join(dir, `${shape}-${down}.bin`);
    writeFileSync(file, new Uint8Array(pack([{ name: 'Biscuit', model: t }], { many: false, colours: {} })));
    return file;
  }));
  const got = JSON.parse(python(`
import json, meshio, nameplate as npl
out = []
for f in ${JSON.stringify(files)}:
    status, r = npl.api_draft(open(f, "rb").read())
    assert status == 200, (f, r)
    t = meshio.read_mesh(open(npl.draft_path(r["key"]), "rb").read(), ".3mf")[0].reshape(-1, 3)
    out.append([float(v) for v in t.max(axis=0) - t.min(axis=0)] + [float(t[:, 2].min())])
print(json.dumps(out))`));
  got.forEach((g, i) => sizes[i].forEach((v, k) => assert.ok(Math.abs(v - g[k]) < 0.02 && Math.abs(g[3]) < 0.01, `${files[i]} ${v} ${g[k]}`)));
});

test('a designed tag keeps its rim, its readable letters and its ring hole outside the field', () => {
  const colours = { plate: '#1F55C4', text: '#1F55C4', outline: '#F4F4F0' };
  for (const shape of SHAPES.filter((s) => s !== 'letters')) {
    for (const text of ['PIP', 'BARTHOLOMEW']) {
      const t = sound(make({ shape, inlay: true, text_mm: 0.8, size: { h_mm: 32 }, lines: [{ text, size_mm: 9 }] }), `${shape} ${text}`);
      assert.ok(t.letter_mm >= 3.95, `${shape} ${text}: letters ${t.letter_mm}`);
      assert.ok(!t.bodies.outline.empty && t.outline_top_mm > t.plate_mm, shape);
      const { through: [hole], inner, fields, letters } = t.flat;
      assert.ok(gap(hole, t.flat.outer) > 2.7, `${shape}: wall ${gap(hole, t.flat.outer)}`);
      assert.ok(gap(hole, inner) > 0.3, `${shape}: the hole cuts the rim's inner edge`);
      for (const g of letters) assert.ok(gap(g.outer, fields[0]) > 0.3 && gap(hole, g.outer) > 1, `${shape} ${text}: letters`);
    }
    for (const spec of [{ back: { lines: ['555-0142'], size_mm: 4, style: 'cut' } }, { pockets: ['magnet_6x2'] }, { qr: 'x' }, { icon: { side: 'above', scale: 0.8 } }]) {
      sound(make({ shape, inlay: true, ...spec }), `${shape} ${Object.keys(spec)}`);
    }
  }
  const two = make({ shape: 'circle', inlay: true, size: { h_mm: 32 }, lines: [{ text: 'SIR BARKSALOT', size_mm: 9 }] });
  const one = make({ shape: 'circle', inlay: true, size: { h_mm: 32 }, lines: [{ text: 'SIRXBARKSALOT', size_mm: 9 }] });
  assert.ok(two.size_mm[1] < one.size_mm[1], 'two lines make a smaller tag');
  const paw = make({ shape: 'paw', inlay: true, text_mm: 0.8 });
  const file = join(dir, 'paw-inlay.bin');
  writeFileSync(file, new Uint8Array(pack([{ name: 'Pip', model: paw }], { many: false, colours })));
  assert.deepEqual(JSON.parse(python(`
import json, nameplate as npl
status, r = npl.api_draft(open(${JSON.stringify(file)}, "rb").read())
assert status == 200, r
print(json.dumps(npl._swaps_in(npl.draft_path(r["key"]))))`)), [paw.plate_mm, paw.outline_top_mm].map((v) => Math.round(v * 100) / 100));
});

test('text on the back goes where it is put, or to the nearest place with room', () => {
  const at = (put, extra = {}) => {
    const t = make({ shape: 'paw', inlay: true, back: { lines: ['555'], size_mm: 4, style: 'cut', ...(put ? { at: put } : {}) }, ...extra });
    assert.ok(t.ok && !t.problem, t.problem || t.error);
    sound(t, `back at ${put}`);
    return t.back_text;
  };
  const free = at(null), low = at([0, -0.4]), [, y0, , h] = low.plate;
  assert.ok(Math.abs(low.y - (y0 + h / 2 - 0.2 * h)) < 0.01, 'just where it was put');
  assert.ok(at([0.2, -0.4]).x < low.x - 1, 'right as seen from behind is left from the front');
  for (const put of [[1, 1], [-1, 1], [0, 1], [1, -1]]) {
    const t = at(put);
    assert.equal(t.w, free.w, 'it keeps its size');
  }
  assert.ok(at([0, 1]).y > free.y - 0.01, 'up against the ring hole, no further');
});

test('a long name in a script font, and tight spots on a designed tag, do not fold over themselves', () => {
  const name = [{ text: 'Bartholomew Maximust', size_mm: 9 }];
  sound(make({ shape: 'rect', lines: name, size: { h_mm: 22 }, ring: { pos: 'corners', d_mm: 5, edge_mm: 3 } }, 'pacifico'), 'script name');
  const two = [{ text: 'Biscuit', size_mm: 9 }, { text: '555 0142', size_mm: 7 }];
  for (const shape of ['fish', 'pill', 'oval', 'rect', 'rounded']) {
    sound(make({ shape, inlay: true, text_mm: 0.8, lines: two, size: { h_mm: 22 }, ring: { pos: 'left', d_mm: 5, edge_mm: 3 } }), `${shape} ring left`);
  }
});

test('two corner holes stay two holes, and on the plate', () => {
  for (const shape of ['rect', 'rounded', 'pill', 'oval']) {
    for (const spec of [{ cut_in: true, plate_mm: 3, size: { h_mm: 35 } }, { inlay: true, size: { h_mm: 35 } }]) {
      const t = sound(make({ shape, lines: [{ text: 'I', size_mm: 9 }], ring: { pos: 'corners', d_mm: 5, edge_mm: 3 }, ...spec }), `${shape} corners`);
      const [a, b] = t.flat.through;
      assert.ok(gap(a, b) > 1, `${shape}: holes ${gap(a, b)}`);
      for (const h of t.flat.through) assert.ok(gap(h, t.flat.outer) > 2.7, `${shape}: wall ${gap(h, t.flat.outer)}`);
    }
  }
  const wide = make({ shape: 'oval', inlay: true, size: { w_mm: 300, h_mm: 20, whole: true }, ring: { pos: 'sides', d_mm: 5, edge_mm: 3 } });
  for (const h of sound(wide, 'wide oval').flat.through) assert.ok(gap(h, wide.flat.outer) > 2.7, `wide oval: wall ${gap(h, wide.flat.outer)}`);
});

// whether two outlines cross or one lies on the other
const meet = (a, b) => gap(a, b) < 0.05 || gap(b, a) < 0.05;

test('a strap slot and the letters keep off the toes and lobes', () => {
  for (const shape of ['paw', 'heart']) sound(make({ shape, inlay: true, fixing: 'slot' }, 'pacifico'), `${shape} designed slot`);
  const slot = sound(make({ shape: 'paw', fixing: 'slot' }, 'lobster'), 'paw slot');
  const lines = [{ text: 'Sir Reginald', size_mm: 9 }, { text: 'of the Elms', size_mm: 7 }, { text: 'Ñ É ß Ø', size_mm: 6 }];
  const cut = sound(make({ shape: 'paw', lines, cut_in: true, plate_mm: 3 }, 'alfa'), 'paw three lines');
  for (const t of [slot, cut]) {
    const all = [...t.flat.letters.map((g) => g.outer), ...t.flat.through];
    all.forEach((a, i) => all.slice(i + 1).forEach((b) => assert.ok(!meet(a, b), 'outlines meet')));
  }
});

test('a picture whose holes run into each other, and a back full of letters', () => {
  const t = build({ ...base, shape: 'rounded', icon: { side: 'below', scale: 0.8 } }, { font: sheets.archivo, icon: smile, nozzle: 0.4 });
  sound(t, 'smile');
  const back = { lines: ['Please call my family', '+00 555 01 42 42', 'My name is Bølle', 'Thank you'], size_mm: 4, style: 'cut' };
  sound(make({ shape: 'heart', back, border: { w_mm: 1.2, h_mm: 1 }, ring: { pos: 'sides', d_mm: 5, edge_mm: 3 } }, 'lobster'), 'long back');
});

test('nothing reaches the edge: letters without padding, a big pocket, text on the back', () => {
  const inside = (t, outlines, least, label) => { for (const c of outlines) assert.ok(gap(c, t.flat.outer) > least, `${label}: ${gap(c, t.flat.outer)}`); };
  const bare = sound(make({ shape: 'rect', margin_mm: 0 }), 'no padding');
  inside(bare, bare.flat.letters.map((g) => g.outer), 0.4, 'no padding');
  pressIn(bare, 0.15);
  const nfc = sound(make({ shape: 'fish', pockets: ['nfc_25'], ring: { pos: 'corners', d_mm: 5, edge_mm: 3 } }, 'atkinson'), 'nfc');
  inside(nfc, nfc.flat.cuts.flatMap((c) => c.groups.map((g) => g.outer)), 1, 'pocket');
  const back = { lines: ['Please call my family', '+00 555 01 42 42', 'My name is Bølle', 'Thank you'], size_mm: 4, style: 'cut' };
  const heart = sound(make({ shape: 'heart', back, border: { w_mm: 1.2, h_mm: 1 }, ring: { pos: 'sides', d_mm: 5, edge_mm: 3 } }, 'lobster'), 'back');
  inside(heart, heart.flat.cuts.flatMap((c) => c.groups.map((g) => g.outer)), 0.6, 'back text');
});

test('a designed tag that fits its text grows once for a code or a pocket, and quickly', () => {
  for (const shape of SHAPES.filter((s) => s !== 'letters')) {
    for (const spec of [{ qr: 'x' }, { pockets: ['nfc_25'] }]) {
      make({ shape, inlay: true });
      const from = performance.now(), t = sound(make({ shape, inlay: true, ...spec }), `${shape} ${Object.keys(spec)}`);
      assert.equal(t.problem, '', shape);
      assert.ok(t.size_mm[1] < 80, `${shape}: ${t.size_mm}`);
      assert.ok(performance.now() - from < 2500, `${shape}: ${performance.now() - from} ms`);
    }
  }
});

test('the toes of a small paw stay off its border', () => {
  for (const size of [{ w_mm: 22, whole: true }, { h_mm: 22, whole: true }, { h_mm: 30, whole: true }, undefined]) {
    for (const w_mm of [0.8, 1.2, 3]) {
      const t = sound(make({ shape: 'paw', size, lines: [{ text: 'I', size_mm: 9 }], border: { w_mm, h_mm: 1 } }), `paw ${w_mm}`);
      for (const g of t.flat.letters) assert.ok(gap(g.outer, t.flat.ring[0]) > 0.4, `border ${w_mm}: ${gap(g.outer, t.flat.ring[0])}`);
      if (size && size.w_mm && w_mm === 1.2) assert.equal(t.flat.letters.length, 5, 'and are still there');
    }
  }
});

test('press-in parts and OpenSCAD', async () => {
  const tag = make({ shape: 'heart' });
  const bytes = Buffer.from(await pressIn(tag, 0.15).arrayBuffer());
  const file = join(dir, 'parts.zip');
  writeFileSync(file, bytes);
  assert.deepEqual(JSON.parse(python(`import json, zipfile; z = zipfile.ZipFile(${JSON.stringify(file)}); assert z.testzip() is None; print(json.dumps(z.namelist()))`)),
    ['plate.stl', 'letters.stl', 'README.txt']);
  const flushBack = async (style) => pressIn(make({ back: { lines: ['555'], size_mm: 4, style } }), 0.15).text();
  assert.match(await flushBack('flush'), /fill with paint/);
  assert.doesNotMatch(await flushBack('cut'), /fill with paint/);
  assert.throws(() => pressIn(make({ border: { w_mm: 1.2, h_mm: 1 } }), 0.15), /raised border/);
  assert.throws(() => pressIn(make({ plate_mm: 1.2 }), 0.15), /too thin/);
  const scad = await openScad(tag, { plate: '#112233', text: '#FFEEDD' }, null).text();
  for (const c of '{}[]()') assert.ok(scad.includes(c));
  assert.equal(scad.split('{').length, scad.split('}').length);
  assert.match(scad, /module letters\(\)/);
  const designed = await openScad(make({ shape: 'paw', inlay: true }), { plate: '#112233', text: '#112233' }, '#FFEEDD').text();
  assert.match(designed, /module field\(\)[\s\S]*module rim\(\)/);
});

test('the page keeps no second builder', () => {
  const live = readFileSync(new URL('../app/static/js/nameplate-live.js', import.meta.url), 'utf8');
  assert.doesNotMatch(live, /fetch\(/);
});
