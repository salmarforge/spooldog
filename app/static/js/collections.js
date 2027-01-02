// The Collections page, the "Add to collection" sheet and the collection pickers.

import { $, enc, projName, baseName, stem, viewHash, thumbUrl } from './utils.js';
import { state, qpost, loadColl, back, seen } from './api.js';
import {
  ask, sure, dialog, toast, toastAction, card, svgIcon, emptyState, errorState, skeletonGrid, applyBadges,
} from './ui.js';
import { collectionCard } from './catalogs.js';

// ================================================================== Collections
// A collection can sit inside another (parent), and a smart collection fills itself from a rule (the library
// toolbar's filters); the server sends its models and a count for each. The page shows one level at a time:
// #c is the top level, #c/<id> one collection with its own collections above its models, breadcrumbs back up.
const collList = () => (state.collData && state.collData.collections) || [];
const isSmart = (c) => !!(c && c.smart && typeof c.smart === 'object');
const collById = (id) => collList().find((c) => c.id === id);
const upOf = (c) => (c && c.parent && c.parent !== c.id && collById(c.parent) ? c.parent : null);
const kidsOf = (id) => collList().filter((c) => upOf(c) === id);
const collCount = (c) => (typeof c.count === 'number' ? c.count : (c.items || []).length);
const collHash = (id) => (id ? '#c/' + enc(id) : '#c');
const collIcon = (c) => (c.id === 'fav' ? 'star' : isSmart(c) ? 'smart' : 'folder');

// The top level down to c.
function chainOf(c) {
  const out = [];
  const seen = new Set();
  while (c && !seen.has(c.id)) { seen.add(c.id); out.unshift(c); c = collById(upOf(c)); }
  return out;
}

// Every collection in tree order, with its depth (for the pickers).
function treeList() {
  const out = [];
  const seen = new Set();
  const walk = (id, depth) => {
    for (const c of kidsOf(id)) {
      if (seen.has(c.id)) continue;
      seen.add(c.id);
      out.push({ c, depth });
      walk(c.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

function underOf(c) {         // c and everything inside it
  const out = new Set([c.id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const x of collList()) if (!out.has(x.id) && out.has(upOf(x))) { out.add(x.id); grew = true; }
  }
  return out;
}

// What the collections inside c hold, all levels down (a model in two of them counts twice).
function insideCount(c) {
  let n = 0;
  for (const id of underOf(c)) if (id !== c.id) n += collCount(collById(id));
  return n;
}
const modelsText = (n) => `${n} model${n === 1 ? '' : 's'}`;

const PRINTED_RULE = { printed: 'printed', never: 'never printed', failed: 'failed' };
// "tag: dragon · never printed"
function ruleText(r) {
  const out = [];
  if (r.tags && r.tags.length) out.push((r.tags.length > 1 ? 'tags: ' : 'tag: ') + r.tags.join(', '));
  if (r.formats && r.formats.length) out.push('format: ' + r.formats.map((f) => f.toUpperCase()).join(', '));
  if (r.path) out.push('folder: ' + r.path);
  if (r.source) out.push('in: ' + r.source);
  if (PRINTED_RULE[r.printed]) out.push(PRINTED_RULE[r.printed]);
  if (r.q) out.push(`“${r.q}”`);
  return out.join(' · ');
}

// "Also add to a collection" pickers (filing sheet, Setup's rules): every collection a file can be added to, in
// tree order, hidden ones too (a rule that names one must not lose it on Save). Smart ones fill themselves and
// are left out. Read again after half a minute, so a collection made meanwhile shows up.
let pickList = null;
let pickAt = 0;
function pickColls() {
  if (!pickList || Date.now() - pickAt > 30000) {
    pickAt = Date.now();
    pickList = fetch('/api/collections?hidden=1').then((r) => (r.ok ? r.json() : { collections: [] })).then((d) => {
      const all = d.collections || [];
      const ids = new Set(all.map((c) => c.id));
      const up = (c) => (c.parent && c.parent !== c.id && ids.has(c.parent) ? c.parent : null);
      const out = [];
      const seen = new Set();
      const walk = (id, depth) => {
        for (const c of all) {
          if (up(c) !== id || seen.has(c.id)) continue;
          seen.add(c.id);
          if (!isSmart(c)) out.push({ id: c.id, name: c.name || 'Untitled', depth });
          walk(c.id, depth + 1);
        }
      };
      walk(null, 0);
      return out;
    }).catch(() => { pickList = null; return []; });
  }
  return pickList;
}

// A <select> of those collections with "No collection" first. It fills in a moment and stays hidden when there
// are none; until then .picked() answers `value`. A collection that is gone (deleted, or smart now) shows as none.
export function collSelect(value, { label = 'Also add to a collection', onChange } = {}) {
  const s = document.createElement('select');
  s.className = 'upplace upcoll';
  s.setAttribute('aria-label', label);
  s.title = label;
  s.append(new Option('No collection', ''));
  s.hidden = true;
  let ready = false;
  pickColls().then((list) => {
    for (const c of list) s.append(new Option(' '.repeat(c.depth) + c.name, c.id));
    s.value = list.some((c) => c.id === value) ? value : '';
    s.hidden = !list.length;
    ready = true;
    if (s.onready) s.onready(list.length);
  });
  s.picked = () => (ready ? s.value : value || '');
  s.pickedName = () => (ready && s.value ? s.selectedOptions[0].textContent.trim() : '');
  if (onChange) s.onchange = () => onChange(s.value);
  return s;
}

function inAnyColl(path) {
  return collList().some((c) => !isSmart(c) && c.items.includes(path));
}

export async function updateStar(activeModelPath) {
  if (!state.collData) await loadColl();
  const on = !!(activeModelPath && inAnyColl(activeModelPath));
  $('tStar').innerHTML = on ? '&#9733;' : '&#9734;';
  $('tStar').classList.toggle('on', on);
  $('tStar').setAttribute('aria-pressed', String(on));
}

// Add to collection: every collection a model can be added to (smart ones fill themselves and are left out).
export async function openSaveTo(modelPath, onChanged) {
  if (!modelPath) return;
  await loadColl();
  $('saveTo').hidden = false;
  const body = $('saveBody');
  body.innerHTML = '';

  const listWrap = document.createElement('div');
  listWrap.className = 'save-list';
  for (const { c, depth } of treeList()) {
    if (isSmart(c)) continue;
    const r = document.createElement('label');
    r.className = 'crow2';
    if (depth) r.style.paddingLeft = `${14 + depth * 22}px`;
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = c.items.includes(modelPath);
    cb.onchange = async () => {
      try {
        state.collData = await qpost('/api/collections/' + c.id, cb.checked ? { add: modelPath } : { remove: modelPath });
        const now = (state.collData.collections || []).find((x) => x.id === c.id);
        n.textContent = now ? now.items.length : Math.max(0, Number(n.textContent) + (cb.checked ? 1 : -1));
        onChanged();
      } catch (e) {
        cb.checked = !cb.checked;
        toast('Could not update collection: ' + e.message, 5000);
      }
    };
    const t = document.createElement('span');
    t.textContent = c.name;
    const n = document.createElement('small');
    n.textContent = c.items.length;
    r.append(cb, t, n);
    listWrap.append(r);
  }
  body.append(listWrap);

  const f = document.createElement('form');
  f.className = 'newcoll';
  const inp = document.createElement('input');
  inp.type = 'text';
  inp.placeholder = 'New collection, e.g. Knights army';
  inp.id = 'newCollName';
  inp.setAttribute('aria-label', 'New collection name');
  const b = document.createElement('button');
  b.type = 'submit';
  b.className = 'mini sendb';
  b.textContent = 'Add';
  f.append(inp, b);
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (!inp.value.trim()) return;
    b.disabled = true;
    try {
      state.collData = await qpost('/api/collections', { name: inp.value.trim() });
      const nc = state.collData.collections[state.collData.collections.length - 1];
      state.collData = await qpost('/api/collections/' + nc.id, { add: modelPath });
      onChanged();
      openSaveTo(modelPath, onChanged);
    } catch (er) {
      toast('Could not create collection: ' + er.message, 5000);
      b.disabled = false;
    }
  };
  body.append(f);
}

// ------------------------------------------------------------------ Asking for a name, a place, a rule
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function checkRow(text, on) {
  const l = el('label', 'dchk');
  const cb = el('input');
  cb.type = 'checkbox';
  cb.checked = on;
  l.append(cb, el('span', '', text));
  return { node: l, cb };
}

// The rule's fields: tags, printed, format, folder and words (the library toolbar's filters).
function ruleForm(r) {
  const box = el('div', 'rform');
  const field = (label, input) => {
    const l = el('label', 'rfield');
    l.append(el('span', '', label), input);
    box.append(l);
    return input;
  };
  const text = (v, ph) => Object.assign(el('input'), { type: 'text', value: v || '', placeholder: ph, autocomplete: 'off' });
  const tags = field('Tags', text((r.tags || []).join(', '), 'e.g. dragon, terrain'));
  const printed = field('Printed', el('select'));
  for (const [k, t] of [['any', 'Any'], ['printed', 'Printed'], ['never', 'Never printed'], ['failed', 'Failed']]) {
    printed.append(Object.assign(el('option', '', t), { value: k }));
  }
  printed.value = r.printed || 'any';
  const fmts = el('div', 'rfmts');
  fmts.setAttribute('role', 'group');
  fmts.setAttribute('aria-label', 'Format');
  for (const f of ['stl', '3mf', 'obj', 'amf', 'gcode']) {
    const { node, cb } = checkRow(f.toUpperCase(), (r.formats || []).includes(f));
    cb.value = f;
    fmts.append(node);
  }
  const fl = el('div', 'rfield');
  fl.append(el('span', '', 'Format'), fmts);
  box.append(fl);
  const path = field('Folder', text(r.path, 'everywhere'));
  const source = r.source ? field('Library folder', text(r.source, '')) : null;
  const q = field('Words', text(r.q, 'words in the name'));
  return {
    node: box,
    read: () => ({
      tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean),
      formats: [...fmts.querySelectorAll('input:checked')].map((x) => x.value),
      path: path.value.trim().replace(/^\/+|\/+$/g, ''),
      source: source ? source.value.trim() : '',
      printed: printed.value,
      q: q.value.trim(),
    }),
  };
}

async function reloadColl() {
  const y = $('coll').scrollTop;
  await openCollections();
  $('coll').scrollTop = y;
}

async function newColl(here) {
  const inside = here && !isSmart(here) ? checkRow(`Inside “${here.name}”`, true) : null;
  const got = await dialog({
    title: 'New collection',
    input: true,
    placeholder: 'e.g. Terrain',
    ok: 'Create',
    body: inside && inside.node,
    read: (name) => ({ name, parent: inside && inside.cb.checked ? here.id : null }),
  });
  if (!got) return;
  try {
    await qpost('/api/collections', got.parent ? got : { name: got.name });
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

// Move into…: the top level or any collection that would not put c inside itself.
export async function moveColl(id) {
  await loadColl();
  const c = collById(id);
  if (!c || c.id === 'fav') return;
  const skip = underOf(c);
  const now = upOf(c) || '';
  const list = el('div', 'mvlist');
  list.setAttribute('role', 'radiogroup');
  list.setAttribute('aria-label', 'Move into');
  const opt = (value, name, depth, icon) => {
    const l = el('label', 'mvrow');
    if (depth) l.style.paddingLeft = `${12 + depth * 20}px`;
    const r = el('input');
    r.type = 'radio';
    r.name = 'mvto';
    r.value = value;
    r.checked = value === now;
    l.append(r, svgIcon(icon, 16), el('span', '', name));
    if (value === now) l.append(el('small', '', 'now'));
    list.append(l);
  };
  opt('', 'Top level', 0, 'up');
  for (const { c: x, depth } of treeList()) if (!skip.has(x.id)) opt(x.id, x.name, depth + 1, collIcon(x));
  const to = await dialog({
    title: `Move “${c.name}” into…`,
    body: list,
    ok: 'Move',
    read: () => { const r = list.querySelector('input:checked'); return { to: r ? r.value : now }; },
  });
  if (!to || to.to === now) return;
  try {
    await qpost('/api/collections/' + c.id, { parent: to.to || null });
    const where = to.to ? collById(to.to).name : 'the top level';
    toast(`Moved “${c.name}” into ${where}`);
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

async function editRule(c) {
  const form = ruleForm(c.smart);
  const r = await dialog({ title: `Rule for “${c.name}”`, body: form.node, ok: 'Save', read: () => form.read() });
  if (!r) return;
  try {
    await qpost('/api/collections/' + c.id, { smart: r });
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

// A first name from the rule: "Dragon, never printed".
function smartName(r) {
  const first = (r.tags && r.tags[0]) || r.q || (r.path && baseName(r.path)) || (r.formats && r.formats[0] && r.formats[0].toUpperCase()) || '';
  const head = first ? first[0].toUpperCase() + first.slice(1) : 'Models';
  return PRINTED_RULE[r.printed] ? `${head}, ${PRINTED_RULE[r.printed]}` : head;
}

// Save as smart collection (library toolbar): the filters in use, to check and name.
export async function saveSmart(rule) {
  const form = ruleForm(rule);
  const got = await dialog({
    title: 'Save as smart collection',
    text: 'It fills itself from this rule, also with models added later.',
    input: true,
    value: smartName(rule),
    placeholder: 'Name',
    ok: 'Save',
    body: form.node,
    read: (name) => ({ name, smart: form.read() }),
  });
  if (!got) return;
  try {
    state.collData = await qpost('/api/collections', got);
    const nc = state.collData.collections[state.collData.collections.length - 1];
    toastAction(`Saved “${nc.name}”`, 'Open', () => { location.hash = collHash(nc.id); });
    // Once it is open the toast has done its job; it would only sit over the name.
    const t = $('toast');
    const said = t.textContent;
    const off = () => {
      if (t.hidden || t.textContent !== said) { window.removeEventListener('hashchange', off); return; }
      if (location.hash !== collHash(nc.id)) return;
      t.hidden = true;
      window.removeEventListener('hashchange', off);
    };
    window.addEventListener('hashchange', off);
  } catch (er) { toast(er.message, 5000); }
}

// ------------------------------------------------------------------ The page
let collSeq = 0;
let collHere = null;
// The sheet's back arrow: up one level, then out.
export const collBack = () => (collHere ? collHash(upOf(collHere)) : null);

// Going up is the step back when the collection was opened from there, else it takes this one's place: neither Close
// nor Back then returns to the level just left, or to a deleted collection.
function goUp(hash) {
  if (history.state && history.state.from === hash) history.back();
  else {
    // Not location.replace: the entry keeps its state, so the one the page loaded on is still known as the first.
    const oldURL = location.href;
    history.replaceState(history.state, '', hash);
    window.dispatchEvent(new HashChangeEvent('hashchange', { oldURL, newURL: location.href }));
  }
}

function collCrumbs(here) {
  const nav = $('ccrumbs');
  nav.innerHTML = '';
  const chain = here ? chainOf(here) : [];
  const add = (label, href, last) => {
    if (nav.childNodes.length) { const s = el('span', 'sep', '›'); s.setAttribute('aria-hidden', 'true'); nav.append(s); }
    const a = el(last ? 'span' : 'a', last ? 'cur' : '', label);
    if (last) a.setAttribute('aria-current', 'page');
    else a.href = href;
    nav.append(a);
  };
  add('Collections', '#c', !chain.length);
  chain.forEach((c, i) => add(c.name, collHash(c.id), i === chain.length - 1));
  requestAnimationFrame(() => { nav.scrollLeft = nav.scrollWidth; });
}

function collRow(c) {
  const a = el('a', 'crow');
  a.href = collHash(c.id);
  a.dataset.coll = c.id;
  a.dataset.name = c.name;
  if (c.hidden) { a.dataset.hidden = '1'; a.classList.add('hid'); }
  const ic = el('span', 'cico' + (isSmart(c) ? ' smart' : c.id === 'fav' ? ' fav' : ''));
  ic.append(svgIcon(collIcon(c), 18));
  const txt = el('span', 'ctxt');
  txt.append(el('span', 'cname', c.name));
  const kids = kidsOf(c.id).length;
  const sub = [isSmart(c) ? ruleText(c.smart) : '', kids ? `${kids} collection${kids > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ');
  if (sub) txt.append(el('small', '', sub));
  const inside = insideCount(c);
  const n = el('span', 'ccount', inside ? `${collCount(c)} · ${inside} inside` : String(collCount(c)));
  n.title = modelsText(collCount(c)) + (inside ? `, ${inside} more in the collections inside` : '');
  a.append(ic, txt, n, svgIcon('chevRight', 16));
  return a;
}

function mini(text, onClick, cls = '') {
  const b = el('button', 'mini ' + cls, text);
  b.type = 'button';
  b.onclick = onClick;
  return b;
}

function collHead(c, body) {
  const h = el('div', 'chead2');
  const top = el('h2', 'chead');
  top.dataset.coll = c.id;
  top.dataset.name = c.name;
  if (c.hidden) { top.dataset.hidden = '1'; top.classList.add('hid'); }
  top.tabIndex = 0;
  const ic = el('span', 'cico' + (isSmart(c) ? ' smart' : c.id === 'fav' ? ' fav' : ''));
  ic.append(svgIcon(collIcon(c), 20));
  const inside = insideCount(c);
  top.append(ic, el('span', 'cname', c.name), el('small', 'ccount', modelsText(collCount(c)) + (inside ? ` · ${inside} inside` : '')));
  h.append(top);
  if (isSmart(c)) {
    const r = el('p', 'crule');
    r.append(svgIcon('smart', 14), el('span', '', ruleText(c.smart) || 'No rule'), mini('Edit rule', () => editRule(c)));
    h.append(r);
  }
  const acts = el('div', 'cacts');
  if (!isSmart(c)) acts.append(mini('New collection', () => newColl(c), 'sendb'));   // nothing goes inside a smart one
  if (c.id !== 'fav') {
    acts.append(mini('Rename', async () => {
      const n = await ask({ title: 'Rename collection', value: c.name, ok: 'Rename', mustChange: true });
      if (n && n.trim()) {
        try { await qpost('/api/collections/' + c.id, { name: n }); reloadColl(); }
        catch (er) { toast(er.message, 5000); }
      }
    }));
    acts.append(mini('Move into…', () => moveColl(c.id)));
    acts.append(mini('Delete', async () => {
      const kids = kidsOf(c.id).length;
      const up = collById(upOf(c));
      const where = up ? `“${up.name}”` : 'the top level';
      if (await sure({
        title: 'Delete this collection?',
        text: `“${c.name}” is removed. ${kids ? `Its ${kids === 1 ? 'collection moves' : `${kids} collections move`} up to ${where}. ` : ''}The models stay where they are.`,
        ok: 'Delete',
        danger: true,
      })) {
        try {
          await qpost('/api/collections/' + c.id, { delete: true });
          if (location.hash === collHash(c.id)) goUp(collHash(upOf(c)));
          else reloadColl();
        } catch (er) { toast(er.message, 5000); }
      }
    }, 'danger-btn'));
  }
  h.append(acts);
  body.append(h);
}

function collModels(c, body) {
  const g = el('div', 'grid');
  const smart = isSmart(c);
  for (const p of c.items) {
    const cd = collectionCard(p) || card({
      href: viewHash(p),
      thumb: thumbUrl(p),
      name: stem(p),
      sub: projName(p),
      icon: 'model',
      path: p,
      kind: 'model',
    });
    if (!smart) {
      const x = el('button', 'cdel');
      x.type = 'button';
      x.setAttribute('aria-label', 'Remove from this collection');
      x.title = 'Remove from this collection';
      x.append(svgIcon('close', 13));
      x.onclick = async (e) => {
        e.preventDefault();
        e.stopPropagation();
        try { state.collData = await qpost('/api/collections/' + c.id, { remove: p }); }
        catch (er) { toast(er.message); return; }
        await reloadColl();
        toastAction('Removed from ' + c.name, 'Undo', async () => {
          try { await qpost('/api/collections/' + c.id, { add: p }); } catch (er) { toast(er.message); }
          openCollections();
        });
      };
      cd.append(x);
    }
    g.append(cd);
  }
  body.append(g);
  if (smart && collCount(c) > c.items.length) {
    body.append(el('p', 'cmore', `Showing the first ${c.items.length} of ${collCount(c)}. Make the rule narrower to see the rest here.`));
  }
}

// The eye in the sheet's header is the top bar's eye (that one is covered here): same setting, same toast.
function collEye() {
  const b = $('ceye');
  const on = !!state.showHidden;
  b.classList.toggle('on', on);
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.title = on ? 'Hide hidden collections again' : 'Show hidden collections';
  b.setAttribute('aria-label', b.title);
  b.onclick = () => $('eyeBtn').click();
}

export async function openCollections() {
  const m = /^#c(?:\/(.+))?$/.exec(location.hash);
  if (!m) return;
  const id = m[1] ? decodeURIComponent(m[1]) : null;
  const t = ++collSeq;
  $('coll').hidden = false;
  collEye();
  const body = $('collBody');
  body.innerHTML = '';
  body.append(skeletonGrid(6));
  await loadColl();
  if (t !== collSeq || !/^#c(\/|$)/.test(location.hash)) return;
  body.innerHTML = '';

  if (state.collData.error) {
    collHere = null;
    collCrumbs(null);
    body.append(errorState('Could not load collections right now.', () => openCollections()));
    return;
  }

  const here = id ? collById(id) : null;
  collHere = here;
  collCrumbs(here);
  if (id && !here) {
    body.append(emptyState({
      icon: 'star',
      title: 'This collection is not here',
      text: 'It was deleted, or it is hidden (the eye at the top right shows hidden ones).',
      actionLabel: 'All collections',
      onAction: () => { location.hash = '#c'; },
    }));
    return;
  }

  if (here) collHead(here, body);
  else {
    const acts = el('div', 'cacts top');
    acts.append(mini('New collection', () => newColl(null), 'sendb'));
    body.append(acts);
  }

  const kids = kidsOf(here ? here.id : null);
  if (kids.length) {
    const list = el('div', 'clist');
    list.setAttribute('aria-label', here ? `Collections in ${here.name}` : 'Collections');
    for (const k of kids) list.append(collRow(k));
    body.append(list);
  }
  if (!here) {
    if (!collList().some(isSmart)) {
      body.append(el('p', 'cmore', 'Tip: filter the library (tags, printed, format…) and pick “Save as smart collection” in Filters. It keeps itself up to date.'));
    }
    return;
  }

  if (here.items.length) collModels(here, body);
  else if (isSmart(here)) {
    body.append(emptyState({
      icon: 'star',
      title: 'Nothing matches this rule yet',
      text: 'Models that match show up here as soon as they are in the library.',
      actionLabel: 'Edit rule',
      onAction: () => editRule(here),
    }));
  } else if (!kids.length) {
    body.append(emptyState({
      icon: 'star',
      title: `${here.name} is empty`,
      text: 'Open any model and tap the star button to save it here.',
    }));
  }
  applyBadges(body);
}

export function initCollections() {
  // Marked before any move, so a return to this entry is never taken for a newly opened one.
  if (!history.state) history.replaceState({ first: true }, '');
  $('cclose').onclick = () => { const up = collBack(); if (up) goUp(up); else if (history.state && history.state.first) location.hash = '#/'; else back('#/'); };
  window.addEventListener('hashchange', (e) => {
    if (location.hash.startsWith('#c/') && !history.state) history.replaceState({ from: new URL(e.oldURL).hash }, '');
  });
  $('stclose').onclick = () => { $('saveTo').hidden = true; };
  $('mclose').onclick = () => back('#/');
}
