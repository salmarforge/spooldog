// Walks through every page, sheet and main dialog of a copy of Spooldog, the way a person would, and lists
// what cannot be reached, is covered or cut off, loses its place, or does not react. It only reports: exit 0.
//
//     node tests/walk/walk.mjs
//
// It starts its own server on a made-up library and its own stand-in printer, and stops both. Needs
// playwright (or playwright-core) and the packages in requirements.txt. Settings, all optional:
//   WALK_PLAYWRIGHT  path to playwright's index.mjs          WALK_BROWSER  ws:// address of a running browser
//   WALK_HOST        name the browser reaches this machine by (127.0.0.1)
//   WALK_OUT         result file (tests/walk/out/walk.json); pictures go in pictures/ beside it
//   WALK_COMMIT      the commit under test (asked of git)     WALK_LOCK     lock file to hold while running
//   PYTHONPATH       is kept, with app/lib added
import { spawn, spawnSync, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, '../..');
const env = process.env;

if (env.WALK_LOCK && !env.WALK_LOCKED) {
  const r = spawnSync('flock', [env.WALK_LOCK, process.execPath, ...process.argv.slice(1)], { stdio: 'inherit', env: { ...env, WALK_LOCKED: '1' } });
  process.exit(r.status ?? 1);
}

const started = Date.now();
const DEADLINE = started + 165_000;
const SIZES = [
  { name: '390x800', width: 390, height: 800, phone: true },
  { name: '1100x700', width: 1100, height: 700 },
  { name: '1563x1000', width: 1563, height: 1000 },
];
const LONG = 'Extra long name for a replacement bracket that holds the second shelf above the workbench';
const enc = (s) => s.split('/').map(encodeURIComponent).join('/');
const PAGES = [
  ['home', '#/'], ['category', '#/Workshop'], ['long-folder', `#/${enc(`Workshop/${LONG}`)}`],
  ['many-files', `#/${enc('Workshop/Many Parts/source')}`], ['pack', `#/${enc('Kitchen/Cookie Cutters')}`],
  ['library', `#/${enc('Tabletop Minis/Warband Library')}`],
  ['model', `#m/${enc('Toys & Games/Maple Dragon/source/dragon.stl')}`],
  ['model-long-name', `#m/${enc(`Workshop/${LONG}/source/${LONG} 01.stl`)}`],
  ['model-plates', `#m/${enc('Workshop/Plated Project/source/four_plates.3mf')}`],
  ['queue', '#queue'], ['queue-item', '#q/beef0000'], ['history', '#h'], ['printer', '#p'], ['filaments', '#f'],
  ['collections', '#c'], ['catalogs', '#k'], ['catalog', '#g/@catalog/d3c00001'], ['nameplate', '#np'], ['duplicates', '#dupes'],
  ['setup', '#s'], ['approvals', '#a'], ['whatsnew', '#new'], ['help', '#help'], ['more', '#more'],
];
// pages that fetch again by themselves: their place and what was typed must survive it
const REFRESHING = new Set(['printer', 'queue', 'approvals', 'history']);

const out = path.resolve(env.WALK_OUT || path.join(here, 'out', 'walk.json'));
const pictures = path.join(path.dirname(out), 'pictures');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'walk-'));
const found = new Map();
const skipped = [];
let server; let printer; let browser;

// ---------------------------------------------------------------- the copy under test
const freePort = () => new Promise((res) => { const s = net.createServer().listen(0, () => { const { port } = s.address(); s.close(() => res(port)); }); });

function standInPrinter(camera) {
  const now = () => Math.floor(Date.now() / 1000);
  const jobs = Array.from({ length: 40 }, (_, i) => ({
    filename: i % 3 ? `part_${String(i).padStart(2, '0')}_PLA_1h20m.gcode` : `${LONG.replaceAll(' ', '_')}_${i}.gcode`,
    status: ['completed', 'completed', 'cancelled', 'error'][i % 4], start_time: now() - (i + 2) * 40000,
    end_time: now() - (i + 2) * 40000 + 5000, print_duration: 4800, filament_used: 12000,
  }));
  const status = {
    print_stats: { state: 'printing', filename: `${LONG}.gcode`, print_duration: 3000, total_duration: 3200, filament_used: 4000, info: { current_layer: 120, total_layer: 300 } },
    display_status: { progress: 0.4 }, virtual_sdcard: { progress: 0.4 }, toolhead: { position: [10, 10, 24, 0] },
    print_task_config: { filament_vendor: ['Acme', 'Acme', 'Brightline', 'Brightline'], filament_type: ['PLA', 'PETG', 'PLA', 'PLA'], filament_sub_type: ['', '', 'Silk', ''], filament_color_rgba: ['1F2124FF', '2F6B3AFF', 'C0392BFF', 'E8A33DFF'], filament_exist: [true, true, true, false] },
    extruder: { nozzle_diameter: 0.4 }, extruder1: { nozzle_diameter: 0.4 }, extruder2: { nozzle_diameter: 0.4 }, extruder3: { nozzle_diameter: 0.4 },
  };
  const jpg = fs.readFileSync(camera);
  return http.createServer((q, r) => {
    if (q.method !== 'GET') { r.writeHead(405); return r.end(); }
    const json = (o) => { r.writeHead(200, { 'Content-Type': 'application/json' }); r.end(JSON.stringify(o)); };
    if (q.url.startsWith('/printer/objects/query')) return json({ result: { status } });
    if (q.url.startsWith('/server/history/list')) return json({ result: { jobs } });
    if (q.url.startsWith('/server/webcams/list')) return json({ result: { webcams: [] } });
    if (q.url.startsWith('/server/files/camera/')) { r.writeHead(200, { 'Content-Type': 'image/jpeg' }); return r.end(jpg); }
    r.writeHead(404); r.end();
  });
}

async function startCopy() {
  const pyEnv = { ...env, PYTHONPATH: [path.join(repo, 'app/lib'), path.join(repo, 'app'), env.PYTHONPATH].filter(Boolean).join(path.delimiter) };
  const made = JSON.parse(execFileSync('python3', ['-s', path.join(here, 'make_walk_library.py'), path.join(tmp, 'lib')], { env: pyEnv }).toString().trim().split('\n').pop());
  printer = standInPrinter(made.camera);
  await new Promise((res) => printer.listen(0, '127.0.0.1', res));
  const port = await freePort();
  // nothing of the caller's own site settings reaches the copy
  for (const k of Object.keys(pyEnv)) if (/^(PRINTS_|SPOOLDOG_)/.test(k)) delete pyEnv[k];
  const log = fs.openSync(path.join(tmp, 'server.log'), 'w');
  server = spawn('python3', ['-s', 'server.py'], {
    cwd: path.join(repo, 'app'), stdio: ['ignore', log, log],
    env: { ...pyEnv, PRINTS_ROOT: made.root, PRINTS_DATA: made.data, PRINTS_CACHE: path.join(tmp, 'cache'), PRINTS_PORT: String(port), PRINTS_WISH_PORT: '', PRINTS_FILER: '1', PRINTS_SEND: 'dry', PRINTS_PRINTER_URL: `http://127.0.0.1:${printer.address().port}` },
  });
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(`http://127.0.0.1:${port}/`)).ok) return port; } catch { /* not up yet */ }
    await new Promise((res) => setTimeout(res, 200));
  }
  throw new Error('the copy did not start:\n' + fs.readFileSync(path.join(tmp, 'server.log'), 'utf8').slice(-2000));
}

// ---------------------------------------------------------------- findings
// the same thing under another name (a list row, a number) is one finding
const plain = (kind, s) => {
  const text = String(s);
  return (kind === 'error' || !/^[\w-]*[.#]\S+ "/.test(text) ? text : text.slice(0, text.indexOf(' "'))).replace(/\d+/g, '#').slice(0, 120);
};
async function report(page, size, where, kind, element, what) {
  const key = `${kind}|${plain(kind, element)}`;
  let f = found.get(key);
  if (!f) {
    f = { key, kind, page: where, size: size.name, element, what, sizes: new Set(), pages: new Set(), picture: '' };
    found.set(key, f);
    const file = path.join(pictures, `${String(found.size).padStart(3, '0')}-${kind}-${where}-${size.name}.png`.replace(/[^\w.-]+/g, '_'));
    try { await page.screenshot({ path: file, timeout: 5000 }); f.picture = file; } catch { /* the finding stands without one */ }
  }
  f.sizes.add(size.name);
  f.pages.add(where);
}

// Runs in the page: what cannot be reached, is covered, cut off, sideways or too small.
function inspect(phone) {
  const W = document.documentElement.clientWidth; const H = window.innerHeight;
  const res = [];
  const name = (el) => {
    const own = el.id ? `#${el.id}` : el.tagName.toLowerCase() + [...el.classList].slice(0, 3).map((c) => '.' + c).join('');
    const text = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('placeholder') || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    return text ? `${own} "${text}"` : own;
  };
  const add = (kind, el, what) => res.push({ kind, element: name(el), what });
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return false;
    return !el.closest('[inert], [aria-hidden="true"], .sr-only');
  };
  // an open dialog or sheet is what a person is looking at; what lies behind it is not checked
  const dialog = [...document.querySelectorAll('dialog[open]')].pop()
    || [...document.querySelectorAll('[role="dialog"]')].filter(shown).pop();
  const sheet = [...document.querySelectorAll('section.sheet:not([hidden]), #viewer:not([hidden]), #photo:not([hidden])')].pop();
  const roots = dialog ? [dialog] : sheet ? [sheet, document.getElementById('tabs')].filter(Boolean) : [document.body];
  const all = roots.flatMap((r) => [r, ...r.querySelectorAll('*')]);
  const scrolls = (v) => v === 'auto' || v === 'scroll';

  if (document.documentElement.scrollWidth > W + 2) add('sideways-page', document.body, `the page scrolls sideways by ${document.documentElement.scrollWidth - W}px`);

  for (const el of all) {
    if (!shown(el)) continue;
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    // a column that stays put but is taller than the screen: its lower part only comes when the neighbour ends
    if ((s.position === 'sticky' || s.position === 'fixed') && !scrolls(s.overflowY)) {
      const top = parseFloat(s.top) || 0;
      if (el.offsetHeight + top > H + 8 && el.querySelector('button, a[href], input, select, img, video')
        && ![...el.children].some((c) => scrolls(getComputedStyle(c).overflowY))) {
        add('unreachable', el, `${s.position} and ${el.offsetHeight}px tall on a ${H}px screen, with no scrolling of its own`);
      }
    }
    if (!phone && scrolls(s.overflowX) && el.scrollWidth > el.clientWidth + 8 && el.querySelector('button, a[href], input, select, [role="option"], [role="radio"]') && !el.querySelector('table')) {
      add('sideways-row', el, `needs sideways scrolling with a mouse: ${el.scrollWidth - el.clientWidth}px is out of sight`);
    }
  }

  const controls = all.filter((el) => el.matches('button, a[href], input, select, textarea, summary, [role="button"]') && !el.disabled && shown(el));
  for (const el of controls.slice(0, 250)) {
    const r = el.getBoundingClientRect();
    // what the element is clipped by, and whether anything on the way up can scroll it into sight
    let sx = false; let sy = false; let clipped = null; let fixed = false;
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p); const b = p.getBoundingClientRect();
      if (scrolls(s.overflowX)) sx = true;
      if (scrolls(s.overflowY)) sy = true;
      if (!clipped && !sx && /hidden|clip/.test(s.overflowX) && (r.left >= b.right - 4 || r.right <= b.left + 4)) clipped = p;
      if (!clipped && !sy && /hidden|clip/.test(s.overflowY) && (r.top >= b.bottom - 4 || r.bottom <= b.top + 4)) clipped = p;
      if (s.position === 'fixed') { fixed = true; break; }
    }
    if (getComputedStyle(el).position === 'fixed') fixed = true;
    const parked = r.right <= 0 || r.bottom <= 0;                   // skip links and closed drawers
    if (parked) continue;
    if (clipped) { add('unreachable', el, `cut away by ${name(clipped).slice(0, 60)}, which does not scroll`); continue; }
    if (!sx && (r.right > W + 4 || r.left < -4)) { add('off-screen', el, `sticks out of the screen sideways (${Math.round(r.left)} to ${Math.round(r.right)} of ${W})`); continue; }
    if (!sy && fixed && (r.bottom > H + 4 || r.top < -4)) { add('unreachable', el, 'below or above the screen in a fixed panel that does not scroll'); continue; }
    if (el.matches('button, [role="button"]') && el.innerText.trim()) {
      const s = getComputedStyle(el);
      if (s.overflow !== 'visible' && s.textOverflow !== 'ellipsis' && !el.querySelector('*') && (el.scrollWidth > el.clientWidth + 3 || el.scrollHeight > el.clientHeight + 4)) add('cut-off', el, 'its text does not fit');
    }
    if (phone && !el.matches('input[type="checkbox"], input[type="radio"], input[type="file"]')) {
      const inline = el.matches('a') && getComputedStyle(el).display === 'inline';
      const wideText = el.matches('a, button') && r.width >= 100 && r.height >= 18;     // a line of text is easy enough to hit
      if (!inline && !wideText && (r.width < 28 || r.height < 28)) add('small-target', el, `${Math.round(r.width)}x${Math.round(r.height)}px to tap`);
    }
  }

  // covered: bring each into the middle of the screen first, as a person would, then see what is on top
  const saved = all.filter((e) => e.scrollTop || e.scrollLeft).map((e) => [e, e.scrollTop, e.scrollLeft]);
  const winAt = window.scrollY;
  const movers = all.map((e) => [e, e.scrollTop, e.scrollLeft]);
  for (const el of controls.slice(0, 120)) {
    el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
    const r = el.getBoundingClientRect();
    // only the part its own rows and panels let through counts
    let { left, right, top: upper, bottom } = r;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const c = getComputedStyle(p);
      if (c.overflowX === 'visible' && c.overflowY === 'visible') continue;
      const b = p.getBoundingClientRect();
      left = Math.max(left, b.left); right = Math.min(right, b.right); upper = Math.max(upper, b.top); bottom = Math.min(bottom, b.bottom);
    }
    if (right - left < 4 || bottom - upper < 4) continue;
    const x = (left + right) / 2; const y = (upper + bottom) / 2;
    if (x < 0 || y < 0 || x >= W || y >= H) continue;
    const top = document.elementFromPoint(x, y);
    if (!top || el === top || el.contains(top) || top.contains(el)) continue;
    const label = top.closest('label');
    if (label && (label.control === el || label.contains(el))) continue;
    if (top.closest('.toast, #toast')) continue;
    if (getComputedStyle(el).opacity === '0' || el.matches('input[type="file"]')) continue;
    add('covered', el, `under ${name(top).slice(0, 60)}`);
  }
  for (const [e, t, l] of movers) if (e.scrollTop !== t || e.scrollLeft !== l) { e.scrollTop = t; e.scrollLeft = l; }
  for (const [e, t, l] of saved) { e.scrollTop = t; e.scrollLeft = l; }
  window.scrollTo(0, winAt);
  return res;
}

async function check(page, size, where) {
  const res = await page.evaluate(inspect, !!size.phone);
  for (const r of res) await report(page, size, where, r.kind, r.element, r.what);
}

// Which buttons to try: one of each kind on the screen, marked so they can be found again.
function buttonsToTry() {
  const seen = new Set(); const list = [];
  const top = [...document.querySelectorAll('dialog[open]')].pop()
    || [...document.querySelectorAll('section.sheet:not([hidden]), #viewer:not([hidden])')].pop() || document.body;
  for (const el of top.querySelectorAll('button, summary, [role="button"]')) {
    const r = el.getBoundingClientRect();
    if (el.disabled || r.width < 2 || !el.checkVisibility() || el.closest('#tabs, [inert]')) continue;
    // already chosen, or leaving the page: a tap that changes nothing there is right
    if (el.matches('.on, .active, [aria-pressed="true"], [aria-selected="true"], [aria-checked="true"], [aria-current]')) continue;
    // closing is not a reaction to look for; deleting would change what the other screens are looking at
    if (/close|back|cancel|delete|remove|dissolve|forget|restore/i.test(el.getAttribute('aria-label') || el.innerText || '')) continue;
    if (el.type === 'submit') continue;
    const sig = el.id || `${el.className}|${(el.getAttribute('aria-label') || el.innerText || '').replace(/\d+/g, '#').slice(0, 14)}`;
    const kind = el.id ? el.id : String(el.className) || sig;
    if (seen.has(sig) || (!el.id && [...seen].filter((s) => s.startsWith(kind + '|')).length >= 2)) continue;
    seen.add(sig);
    el.dataset.walk = String(list.length);
    const label = (el.getAttribute('aria-label') || el.innerText || el.title || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    list.push({ n: list.length, name: `${el.id ? '#' + el.id : el.tagName.toLowerCase() + '.' + String(el.className).split(' ')[0]} "${label}"`, sig });
  }
  return list;
}

// ---------------------------------------------------------------- one page
async function settle(page) {
  await page.waitForLoadState('networkidle', { timeout: 2500 }).catch(() => {});
  await page.waitForTimeout(150);
}

async function walkPage(ctx, base, size, where, hash, tried) {
  const page = await ctx.newPage();
  page.setDefaultTimeout(5000);
  let now = where; let busy = 0;
  const problem = (element, what) => report(page, size, now, 'error', element, what);
  const short = (u) => u.replace(base, '').replace(/\?.*$/, '');
  page.on('pageerror', (e) => problem(String(e.message).slice(0, 100), `page error: ${String(e.message).slice(0, 200)}`));
  page.on('request', () => { busy++; });
  page.on('requestfailed', (r) => { if (!/ERR_ABORTED/.test(r.failure()?.errorText || '')) problem(short(r.url()), `request failed (${r.failure()?.errorText})`); });
  page.on('response', (r) => { if (r.status() >= 400 && r.status() !== 409) problem(`${r.status()} ${short(r.url())}`, `the server answered ${r.status()}`); });
  page.on('dialog', (d) => { busy++; d.dismiss().catch(() => {}); });
  page.on('filechooser', () => { busy++; });
  page.on('download', () => { busy++; });
  page.on('popup', (p) => { busy++; p.close().catch(() => {}); });
  const load = async () => {
    await page.goto('about:blank');
    await page.goto(`${base}/${hash}`, { waitUntil: 'load', timeout: 15000 });
    await settle(page);
  };
  try {
    if (REFRESHING.has(where)) await page.clock.install();
    await load();
    await check(page, size, where);
    if (REFRESHING.has(where)) await checkRefresh(page, base, size, where);

    await load();
    const buttons = await page.evaluate(buttonsToTry);
    let clicks = 0; let dirty = false;
    for (const b of buttons) {
      // the same button on another page is the same button
      if (tried.has(b.sig) || clicks >= 10) continue;
      if (Date.now() > DEADLINE) { skipped.push(`${where} at ${size.name}: taps`); break; }
      tried.add(b.sig); clicks++;
      if (dirty) { await load(); await page.evaluate(buttonsToTry); dirty = false; }
      const el = page.locator(`[data-walk="${b.n}"]`);
      if (!(await el.count())) continue;
      await el.evaluate((e) => e.scrollIntoView({ block: 'center', behavior: 'instant' }));
      await page.evaluate(() => {
        window.__walk = 0;
        window.__walkSeen?.disconnect();
        window.__walkSeen = new MutationObserver(() => { window.__walk++; });
        window.__walkSeen.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
        for (const t of ['scroll', 'focusin', 'hashchange', 'change']) addEventListener(t, () => { window.__walk++; }, { capture: true, once: true });
      });
      await page.waitForTimeout(100);
      const quiet = await page.evaluate(() => { const n = window.__walk; window.__walk = 0; return n === 0; });
      busy = 0;
      now = `${where} > ${b.name}`;
      try { await el.click({ timeout: 1000 }); } catch { now = where; dirty = true; continue; }   // covered ones are reported by inspect
      dirty = true;
      let reacted = false;
      for (let t = 0; t < 10 && !reacted; t++) {
        await page.waitForTimeout(100);
        reacted = busy > 0 || await page.evaluate(() => window.__walk > 0).catch(() => true);
      }
      if (!reacted && quiet) await report(page, size, now, 'no-reaction', `${b.name}`, 'nothing happened within a second of tapping it');
      else {
        await page.waitForTimeout(250);
        const opened = await page.evaluate(() => !!document.querySelector('dialog[open], [role="dialog"]:not([hidden]), section.sheet:not([hidden])'));
        if (opened) await check(page, size, now);
      }
      now = where;
    }
  } catch (e) {
    skipped.push(`${where} at ${size.name}: ${String(e.message).split('\n')[0]}`);
  } finally {
    await page.close().catch(() => {});
  }
}

// Scroll down and type, let the page fetch again, and see that both are still there.
async function checkRefresh(page, base, size, where) {
  const before = await page.evaluate(() => {
    const top = [...document.querySelectorAll('section.sheet:not([hidden])')].pop() || document.body;
    const boxes = [document.scrollingElement, ...top.querySelectorAll('*')].filter((e) => e.scrollHeight > e.clientHeight + 60
      && (e === document.scrollingElement || /auto|scroll/.test(getComputedStyle(e).overflowY)));
    const key = (e) => e.id ? '#' + e.id : e.tagName.toLowerCase() + (e.className ? '.' + String(e.className).trim().split(/\s+/)[0] : '');
    const input = [...top.querySelectorAll('input[type="search"], input[type="text"], input:not([type]), textarea')].find((i) => i.checkVisibility() && !i.readOnly);
    if (input) { input.focus({ preventScroll: true }); input.value = 'br'; input.dataset.walkTyped = '1'; }
    return { typed: input ? key(input) : '', at: boxes.map((e) => { e.scrollTop = 120; return [key(e), e.scrollTop]; }).filter(([, t]) => t > 0) };
  });
  // a change made elsewhere, so that the queue has something to redraw for
  await page.request.post(`${base}/api/queue/beef0001`, { data: { log: `walk ${size.name}` } });
  for (let i = 0; i < 2; i++) { await page.clock.fastForward(31_000); await settle(page); }
  const after = await page.evaluate((b) => {
    const get = (k) => k === 'html' ? document.scrollingElement : document.querySelector(k);
    return {
      lost: b.at.filter(([k, t]) => { const e = get(k); return !e || Math.abs(e.scrollTop - t) > 40; }).map(([k]) => k),
      typed: !b.typed || [...document.querySelectorAll('input, textarea')].some((i) => i.value === 'br'),
    };
  }, before);
  for (const k of after.lost) await report(page, size, where, 'lost-place', `${where} ${k}`, 'the scroll position is lost when the page refreshes itself');
  if (!after.typed) await report(page, size, where, 'lost-text', `${where} ${before.typed}`, 'typed text is lost when the page refreshes itself');
}

// ---------------------------------------------------------------- result
function commit() {
  if (env.WALK_COMMIT) return env.WALK_COMMIT;
  try { return execFileSync('git', ['-C', repo, 'rev-parse', '--short', 'HEAD']).toString().trim(); } catch { return 'unknown'; }
}

function write() {
  let old = { findings: [] };
  try { old = JSON.parse(fs.readFileSync(out, 'utf8')); } catch { /* first run */ }
  const before = new Set(old.findings.map((f) => f.key));
  const known = JSON.parse(fs.readFileSync(path.join(here, 'known.json'), 'utf8'));
  const accepted = (f) => known.some((k) => (!k.kind || k.kind === f.kind) && new RegExp(k.element).test(f.element) && (!k.page || new RegExp(k.page).test(f.page)));
  const order = ['error', 'unreachable', 'lost-text', 'lost-place', 'sideways-page', 'covered', 'off-screen', 'no-reaction', 'sideways-row', 'cut-off', 'small-target'];
  const all = [...found.values()].filter((f) => !accepted(f))
    .map((f) => ({ key: f.key, commit: commit(), kind: f.kind, page: f.page, size: [...f.sizes].join(' '), what: `${f.element}: ${f.what}`, also: [...f.pages].slice(1, 6), picture: f.picture, new: !before.has(f.key) }))
    .sort((a, b) => b.new - a.new || order.indexOf(a.kind) - order.indexOf(b.kind));
  const seconds = Math.round((Date.now() - started) / 1000);
  fs.writeFileSync(out, JSON.stringify({ commit: commit(), when: new Date().toISOString(), seconds, skipped, findings: all }, null, 1) + '\n');
  for (const f of all) console.log(`${f.new ? 'NEW ' : '    '}${f.kind} | ${f.page} | ${f.size} | ${f.what}`);
  console.log(`${all.length} findings (${all.filter((f) => f.new).length} new), ${skipped.length} parts skipped, ${seconds}s, commit ${commit()}\n${out}`);
  for (const s of skipped.slice(0, 12)) console.log(`skipped: ${s}`);
}

// ---------------------------------------------------------------- run
const stop = () => { server?.kill(); printer?.close(); printer?.closeAllConnections(); fs.rmSync(tmp, { recursive: true, force: true }); };
for (const s of ['SIGINT', 'SIGTERM']) process.on(s, () => { stop(); process.exit(1); });
const hardStop = setTimeout(() => { console.log('walk: stopped at the time limit'); write(); stop(); process.exit(0); }, 175_000);

try {
  fs.rmSync(pictures, { recursive: true, force: true });
  fs.mkdirSync(pictures, { recursive: true });
  const port = await startCopy();
  let pw;
  if (env.WALK_PLAYWRIGHT) pw = await import(env.WALK_PLAYWRIGHT);
  else pw = await import('playwright').catch(() => import('playwright-core'));
  browser = env.WALK_BROWSER ? await pw.chromium.connect(env.WALK_BROWSER, { timeout: 20000 }) : await pw.chromium.launch();
  const base = `http://${env.WALK_HOST || '127.0.0.1'}:${port}`;

  await Promise.all(SIZES.map(async (size) => {
    const ctx = await browser.newContext({ viewport: { width: size.width, height: size.height }, hasTouch: !!size.phone, isMobile: !!size.phone, serviceWorkers: 'block', reducedMotion: 'reduce' });
    const queue = PAGES.filter(([n]) => n !== 'more' || size.phone);
    const tried = new Set();
    const worker = async () => {
      for (let p = queue.shift(); p; p = queue.shift()) {
        if (Date.now() > DEADLINE) { skipped.push(`${p[0]} at ${size.name}`); continue; }
        await walkPage(ctx, base, size, p[0], p[1], tried);
      }
    };
    await Promise.all([worker(), worker()]);
    await ctx.close();
  }));
  write();
} catch (e) {
  console.log(`walk: could not run: ${e.message}`);
} finally {
  clearTimeout(hardStop);
  await browser?.close().catch(() => {});
  stop();
}
