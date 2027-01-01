// The catalog page of a read-only library.

import { $, cfg, inCatLib, parentOf, dirHash, viewHash, thumbUrl, fmtSize } from './utils.js';
import { state, loadCatalog, back } from './api.js';
import { card, section, svgIcon, emptyState, errorState, skeletonGrid, applyBadges } from './ui.js';
import { suggestCatalog, libraryHasFolders } from './setup.js';
import { rowCard, isCatId, TEXT as CAT } from './catalogs.js';

// ================================================================== Catalog of a read-only library
// The filters' labels, orders and the folder-to-group map come with the settings (cfg.catalog), from the
// install's catalog definition.
const kMeta = () => cfg.catalog || {};
const kLast = (g) => (kMeta().last || []).includes(g);
const hasSubLib = () => !!(cfg.catalog && cfg.catalog.path);
const rowPath = (r) => (isCatId(r[0]) ? ((r._s && r._s.folder) || (r._members && r._members[0]) || '') : r[0]);
const inRuledLib = (r) => hasSubLib() && inCatLib(rowPath(r));
const rowCategory = (r) => {
  const p = rowPath(r);
  if (!p || !p.includes('/')) return 'Other';
  return p.split('/')[0];
};

let kState = { s: '', f: '', g: '', u: '', q: '', x: '', c: '' };
let kShown = 0;
let kList = [];
let kObs = null;
let kHash = null;
let kSaved = null;

export function saveCatalogScroll() {
  if (!$('kcat').hidden && typeof kHash === 'string') {
    kSaved = { hash: kHash, shown: kShown, top: $('kcat').scrollTop };
  }
}

export async function openCatalog(params) {
  $('kcat').hidden = false;
  kHash = location.hash;
  const f = params.get('f') || '';
  const g = params.get('g') || '';
  const u = params.get('u') || '';
  const q = params.get('q') || '';
  const x = params.get('x') || '';
  const c = params.get('c') || '';
  const rawS = params.get('s') || '';
  const s = rawS || (hasSubLib() && (f || g || u || x) ? 'lib' : '');
  kState = { s, f, g, u, q, x, c };
  $('kq').value = kState.q;
  if (!cfg.catalog && !state.catalogCount) {      // no rules and no catalog yet: offer the starter instead of leaving
    $('kScope').hidden = true;
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').hidden = true;
    $('kTitle').textContent = 'Catalogs';
    $('kcount').textContent = '';
    $('kBody').innerHTML = '';
    const guide = document.createElement('code');
    guide.textContent = 'docs/catalog.example.json';
    const es = emptyState({
      icon: 'shield',
      title: 'No catalogs yet',
      text: 'A catalog shows a model made of several files as one card. Packs with two or more 3D files become one by themselves. You can also add filters by group, suggested from your folders. Nothing in your library is moved or renamed.',
      actionLabel: 'Suggest catalog rules from my folders',
      onAction: async () => { if (await suggestCatalog()) openCatalog(params); },
    });
    const more = document.createElement('p');
    more.className = 'snote';
    more.append('To write the filter rules yourself, start from ', guide, '.');
    es.append(more);
    $('kBody').append(es);
    libraryHasFolders().then((ok) => {
      if (ok) return;
      const b = es.querySelector('button');
      if (b) b.replaceWith(Object.assign(document.createElement('p'), { className: 'snote', textContent: 'Add a folder of models first.' }));
    });
    return;
  }
  if (!state.catRows) {
    $('kBody').innerHTML = '';
    $('kBody').append(skeletonGrid(12));
  }
  const got = await loadCatalog(true);
  if (got === false && !state.catRows) {
    $('kBody').innerHTML = '';
    $('kBody').append(errorState('Could not load the catalogs right now.', () => openCatalog(params)));
    return;
  }
  if (!got && !state.catRows) {
    $('kBody').innerHTML = '';
    $('kBody').append(emptyState({
      icon: 'shield',
      title: 'Indexing the library…',
      text: 'First start takes about a minute. This page refreshes automatically when ready.',
    }));
    setTimeout(() => { if (!$('kcat').hidden && !state.catRows) openCatalog(params); }, 5000);
    return;
  }
  renderCatalog();
  if (kSaved && kSaved.hash === location.hash) {
    while (kShown < kSaved.shown && kShown < kList.length) kMore();
    $('kcat').scrollTop = kSaved.top;
  }
  kSaved = null;
}

export function kSet(patch) {
  Object.assign(kState, patch);
  const ps = new URLSearchParams(Object.entries(kState).filter(([, v]) => v));
  history.replaceState(null, '', '#k' + (ps.toString() ? '?' + ps : ''));
  kHash = location.hash;
  renderCatalog();
  $('kcat').scrollTo(0, 0);
}

// With a mouse the chip rows wrap (css/08-collections-catalog.css). A row that would take more than three lines shows two and a
// "+N more" chip; "Fewer" folds it again. A row whose chosen chip would be folded away stays open.
const KMOUSE = matchMedia('(hover: hover) and (pointer: fine)');
const kOpen = new Set();
function kFold(box) {
  if (!box) return;
  box.querySelector(':scope > .kmore')?.remove();
  const items = [...box.children].filter((x) => !x.classList.contains('klbl'));
  for (const x of items) x.hidden = false;
  if (box.hidden || !KMOUSE.matches || items.length < 8) return;
  const lineOf = () => {     // line number of each shown item, in order (items on one line differ by a few px)
    let n = -1, top = -1e9;
    return (x) => { if (x.offsetTop > top + 8) { n++; top = x.offsetTop; } return n; };
  };
  const at = lineOf();
  const line = items.map(at);
  if (line[line.length - 1] < 3) return;
  const chosen = items.findIndex((x) => x.matches('.on') || x.querySelector('.on'));
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'kchip kmore';
  if (line[chosen] > 1 && !kOpen.has(box.id)) return;
  if (kOpen.has(box.id)) {
    more.textContent = 'Fewer';
    more.onclick = () => { kOpen.delete(box.id); kFold(box); };
    box.append(more);
    return;
  }
  more.onclick = () => { kOpen.add(box.id); kFold(box); };
  let shown = line.filter((l) => l <= 1).length;
  items.forEach((x, i) => { x.hidden = i >= shown; });
  box.append(more);
  const fits = () => { const a = lineOf(); let l = 0; for (const x of [...items.slice(0, shown), more]) l = a(x); return l <= 1; };
  do {
    more.textContent = `+${items.length - shown} more`;
    if (fits() || shown <= 1) break;
    items[--shown].hidden = true;
  } while (true);
}
addEventListener('resize', () => {
  clearTimeout(kFold.t);
  kFold.t = setTimeout(() => ['kScope', 'kFac', 'kGrp', 'kUnit'].forEach((id) => kFold($(id))), 150);
});

function kChips(box, label, counts, cur, key, order) {
  box.innerHTML = '';
  const add = (text, val, n) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'kchip' + (cur === val ? ' on' : '');
    b.textContent = text;
    if (n !== undefined) {
      const s = document.createElement('small');
      s.textContent = n;
      b.append(s);
    }
    b.onclick = () => kSet({
      [key]: cur === val ? '' : val,
      ...(key === 'f' ? { g: '', u: '' } : {}),
      ...(key === 'g' ? { u: '' } : {}),
    });
    box.append(b);
  };
  const l = document.createElement('span');
  l.className = 'klbl';
  l.textContent = label;
  box.append(l);
  add('All', '');
  const keys = [...counts.keys()];
  keys.sort(order || ((a, b) => counts.get(b) - counts.get(a)));
  for (const k of keys) add(k, k, counts.get(k));
}

function renderScopeBar(allByQ, subLib) {
  const box = $('kScope');
  box.innerHTML = '';
  const items = [];
  if (subLib) {
    const libN = allByQ.filter(inRuledLib).length;
    items.push({ id: 'lib', label: cfg.catalog.label || 'Library', count: libN });
  }
  const cats = new Map();
  for (const r of allByQ) {
    if (subLib && inRuledLib(r)) continue;
    const c = rowCategory(r);
    cats.set(c, (cats.get(c) || 0) + 1);
  }
  const catNames = [...cats.keys()].sort((a, b) => ((a === 'Other') - (b === 'Other')) || (cats.get(b) - cats.get(a)) || a.localeCompare(b));
  for (const name of catNames) items.push({ id: name, label: name, count: cats.get(name) });
  if (kState.s && !items.some((x) => x.id === kState.s)) {
    items.push({ id: kState.s, label: kState.s === 'lib' ? (cfg.catalog.label || 'Library') : kState.s, count: 0 });
  }
  const show = subLib || (!cfg.catalog && catNames.length > 1);
  box.hidden = !show;
  if (!show) return;

  const mk = (label, val, n) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'kchip' + (kState.s === val ? ' on' : '');
    b.textContent = label;
    if (n !== undefined) {
      const s = document.createElement('small');
      s.textContent = n;
      b.append(s);
    }
    b.onclick = () => kSet({ s: val, f: '', g: '', u: '', x: '', c: '' });
    box.append(b);
  };
  mk('All catalogs', '');
  for (const it of items) mk(it.label, it.id, it.count);
  kFold(box);
}

function renderCatalog() {
  const rows = state.catRows || [];
  const subLib = hasSubLib();
  const L = kMeta().labels || { group: 'Group', subgroup: 'Subgroup', type: 'Type', subgroup_in: {} };

  const words = kState.q.toLowerCase().split(/\s+/).filter(Boolean);
  // jobs made from a library model are found under their own title too ("Knight Captain")
  const alias = new Map();
  for (const it of ((state.queueData && state.queueData.items) || [])) {
    for (let p = it.source || ''; p; p = parentOf(p)) alias.set(p, `${alias.get(p) || ''} ${it.title}`.toLowerCase());
  }
  const textOf = (r) => (r._t || (r._t = `${r[1]} ${r[2]} ${r[3]} ${r[4]} ${r[5]} ${r[0]} ${r[11] || ''} ${(r._tagged || []).join(' ')}`.toLowerCase())) + (alias.get(r[0]) || '');

  const allByQ = words.length ? rows.filter((r) => words.every((w) => textOf(r).includes(w))) : rows;
  renderScopeBar(allByQ, subLib);

  const scopeLabel = kState.s === 'lib' && subLib ? (cfg.catalog.label || 'Library') : kState.s;
  $('kTitle').textContent = scopeLabel ? `Catalogs · ${scopeLabel}` : 'Catalogs';

  const libRows = subLib ? rows.filter(inRuledLib) : [];
  const otherRows = subLib ? rows.filter((r) => !inRuledLib(r)) : rows;
  const isOverview = subLib && !kState.s && !kState.q;

  if (kObs) { kObs.disconnect(); kObs = null; }

  if (isOverview) {
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').hidden = true;
    $('kReset').hidden = true;
    $('kcount').textContent = rows.length.toLocaleString();
    const body = $('kBody');
    body.innerHTML = '';

    const b = document.createElement('a');
    b.className = 'kbanner';
    b.href = '#k?s=lib';
    const ico = document.createElement('span');
    ico.className = 'kb-ico';
    ico.append(svgIcon('shield', 20));
    const txt = document.createElement('div');
    txt.className = 'kb-txt';
    const bTitle = document.createElement('b');
    bTitle.textContent = cfg.catalog.label || 'Library';
    const bSub = document.createElement('small');
    const filterWords = [L.group, L.subgroup, L.type].filter(Boolean).join(', ');
    bSub.textContent = `${libRows.length.toLocaleString()} item${libRows.length === 1 ? '' : 's'} · Browse and filter by ${filterWords}`;
    txt.append(bTitle, bSub);
    const arr = document.createElement('span');
    arr.className = 'kb-arr';
    arr.append(svgIcon('chevRight', 20));
    b.append(ico, txt, arr);
    body.append(b);

    const yourCats = otherRows.filter((r) => r[10] === 'folder' || r[10] === 'hand');
    if (yourCats.length) {
      const sec = section('Your catalogs', yourCats.map((r) => rowCard(r, [rowCategory(r), r[2]].filter(Boolean).join(' · '))));
      if (sec) body.append(sec);
    }

    const otherPacks = otherRows.filter((r) => r[10] === 'pack');
    kList = otherPacks;
    kShown = 0;
    if (otherPacks.length) {
      const h = document.createElement('h2');
      h.textContent = `Packs · ${otherPacks.length}`;
      body.append(h);
      const g = document.createElement('div');
      g.className = 'grid';
      g.id = 'kGrid';
      body.append(g);
      kMore();
      const sentinel = document.createElement('div');
      sentinel.className = 'ksentinel';
      body.append(sentinel);
      kObs = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) kMore(); }, { root: $('kcat'), rootMargin: '600px' });
      kObs.observe(sentinel);
    }

    if (!yourCats.length && !otherPacks.length) {
      const note = document.createElement('p');
      note.className = 'fnote';
      note.textContent = 'Multi-part packs in other folders, and any folder or selection of files you turn into a catalog, will appear here too.';
      body.append(note);
    }
    applyBadges(body);
    return;
  }

  const hasFilter = Boolean(kState.f || kState.g || kState.u || kState.q || kState.x || kState.c);
  $('kReset').hidden = !hasFilter;

  const pool = kState.s === 'lib' && subLib
    ? libRows
    : kState.s
      ? otherRows.filter((r) => rowCategory(r) === kState.s)
      : rows;
  const singles = pool.some((r) => !r[10]);        // the rules also list single files; "Catalogs only" leaves them out
  const scoped = kState.c && singles ? pool.filter((r) => r[10]) : pool;
  const byQ = words.length ? scoped.filter((r) => words.every((w) => textOf(r).includes(w))) : scoped;
  const useRules = (subLib && kState.s === 'lib') || (!!cfg.catalog && !cfg.catalog.path);

  if (useRules) {
    const byX = kState.x === 'look' ? byQ.filter((r) => r[7]) : kState.x === 'sup' ? byQ.filter((r) => r[6]) : byQ;

    const fc = new Map();
    for (const r of byX) if (r[3]) fc.set(r[3], (fc.get(r[3]) || 0) + 1);
    $('kFac').hidden = !fc.size && !kState.f;
    kChips($('kFac'), L.group, fc, kState.f, 'f', (a, b) => (kLast(a) - kLast(b)) || (fc.get(b) - fc.get(a)));
    kFold($('kFac'));

    const byF = kState.f ? byX.filter((r) => r[3] === kState.f) : byX;
    const gc = new Map();
    for (const r of byF) if (r[4]) gc.set(r[4], (gc.get(r[4]) || 0) + 1);
    $('kGrp').hidden = !kState.f || !gc.size;
    const glabel = (L.subgroup_in || {})[kState.f] || L.subgroup;
    if (kState.f && gc.size) { kChips($('kGrp'), glabel, gc, kState.g, 'g'); kFold($('kGrp')); }

    const byG = kState.g ? byF.filter((r) => r[4] === kState.g) : byF;
    const uc = new Map();
    for (const r of byG) { const u = r[5] || 'Other'; uc.set(u, (uc.get(u) || 0) + 1); }
    const order = kMeta().order || [];
    $('kUnit').hidden = false;
    kChips($('kUnit'), L.type, uc, kState.u, 'u', (a, b) => ((order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99)) || (uc.get(b) - uc.get(a)));
    if (uc.size === 1 && uc.has('Other')) $('kUnit').querySelectorAll('.klbl, .kchip').forEach((x) => x.remove());

    const ex = document.createElement('span');
    ex.className = 'kx';
    if (singles) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.c ? ' on' : '');
      b.textContent = CAT.only;
      b.title = 'Leave out single files: show only catalogs (multi-part models)';
      b.onclick = () => kSet({ c: kState.c ? '' : '1' });
      ex.append(b);
    }
    for (const [v, t] of [['sup', kMeta().flag || 'Presupported'], ['look', 'Needs a look']]) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.x === v ? ' on' : '');
      b.textContent = t;
      b.onclick = () => kSet({ x: kState.x === v ? '' : v });
      ex.append(b);
    }
    $('kUnit').append(ex);
    $('kUnit').hidden = !$('kUnit').querySelector('.kchip');
    kFold($('kUnit'));
    kList = kState.u ? byG.filter((r) => (r[5] || 'Other') === kState.u) : byG;
  } else {
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').innerHTML = '';
    if (singles) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.c ? ' on' : '');
      b.textContent = CAT.only;
      b.title = 'Leave out single files: show only catalogs (multi-part models)';
      b.onclick = () => kSet({ c: kState.c ? '' : '1' });
      $('kUnit').append(b);
      $('kUnit').hidden = false;
    } else {
      $('kUnit').hidden = true;
    }
    kList = byQ;
  }

  $('kcount').textContent = kList.length.toLocaleString();
  const body = $('kBody');
  body.innerHTML = '';
  if (!kList.length) {
    body.append(emptyState({
      icon: 'search',
      title: kState.x === 'look' && !kState.q ? 'Nothing needs a look' : 'No matching catalogs',
      text: kState.x === 'look' && !kState.q ? 'The catalog rules could tag everything here.' : 'Try clearing a filter or using fewer search words.',
      actionLabel: hasFilter ? 'Clear filters' : undefined,
      onAction: hasFilter ? () => { $('kq').value = ''; kSet({ f: '', g: '', u: '', q: '', x: '', c: '' }); } : undefined,
    }));
    return;
  }

  const g = document.createElement('div');
  g.className = 'grid';
  g.id = 'kGrid';
  body.append(g);
  kShown = 0;
  kMore();

  const sentinel = document.createElement('div');
  sentinel.className = 'ksentinel';
  body.append(sentinel);
  kObs = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) kMore(); }, { root: $('kcat'), rootMargin: '600px' });
  kObs.observe(sentinel);

  const note = document.createElement('p');
  note.className = 'fnote';
  note.textContent = useRules
    ? 'Names and tags are worked out from the folder and file names; the files themselves stay where they are. A wrong name or tag is corrected on the catalog’s own page (for a single file, in that folder’s _catalog-fixes.json).'
    : 'A catalog is one card for a model made of several files. The files themselves stay where they are.';
  body.append(note);
}

function kMore() {
  const g = $('kGrid');
  if (!g) return;
  const next = kList.slice(kShown, kShown + 90);
  const words = kState.q.toLowerCase().split(/\s+/).filter(Boolean);
  for (const r of next) {
    const isArch = /\.(zip|7z|rar|tar|tgz|tar\.gz)$/i.test(r[0]);
    const cat = !r[3] && !r[4] && !r[5] && !kState.s ? rowCategory(r) : '';
    const sub = [kState.g ? '' : r[4], kState.u ? '' : r[5], cat, r[2]].filter(Boolean).join(' · ') || fmtSize(r[8]);
    if (r[10]) { g.append(rowCard(r, [kState.g ? '' : r[4], kState.u ? '' : r[5], cat, r[2]].filter(Boolean).join(' · '), words)); continue; }
    g.append(card({
      href: isArch ? dirHash(r[0]) : viewHash(r[0]),
      thumb: thumbUrl(r[0]),
      name: r[1],
      sub,
      badge: isArch ? r[0].split('.').pop().toUpperCase() : (r[6] ? 'SUP' : ''),
      icon: isArch ? 'pack' : 'model',
      path: r[0],
      kind: isArch ? 'dir' : 'model',
    }));
  }
  applyBadges(g);
  kShown += next.length;
}

export function initLibCatalog() {
  $('kclose').onclick = () => back('#/');
  $('kReset').onclick = () => { $('kq').value = ''; kSet({ f: '', g: '', u: '', q: '', x: '', c: '' }); };
  let kTimer = 0;
  $('kq').addEventListener('input', () => {
    clearTimeout(kTimer);
    kTimer = setTimeout(() => {
      const q = $('kq').value.trim();
      kSet(q || kState.s ? { q } : { q: '', c: '' });
    }, 200);
  });
}
