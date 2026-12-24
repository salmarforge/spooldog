// The details panel on wide screens (1100 px and up): one click on a model card in the library grid shows its
// details beside the grid (picture, size in mm, format, tags, creator and licence, catalog, queue and printed
// history, and the card menu's actions); a double-click opens the viewer. Narrower screens keep tap-to-open.
// Reads only the routes the viewer and the card menu already use: /mesh (its header has the size), /api/tags,
// /api/credits, /api/catalogs/of and /cards, /api/history.

import { $, enc, baseName, parentOf, dirHash, viewHash, thumbUrl, mm, STATUS_TEXT, isTyping, isCad, fmtSize } from './utils.js';
import { go } from './api.js';
import { svgIcon } from './ui.js';
import { showCanLine } from './canprint.js';
import { versionsBlock } from './versions.js';
import { openTagEditor } from './tags.js';
import { descriptionBox } from './aisuggest.js';
import { CTEXT, openCreditEditor } from './credits.js';
import { addToCatalog } from './catalogs.js';
import { itemsFor, pickOutcome } from './planner.js';

const CARD = '#list .grid a.card[data-kind="model"]';
const onHome = () => /^#?\/?$/.test(location.hash);      // Home keeps tap-to-open everywhere
const WIDE = matchMedia('(min-width: 1100px)');
const OUTCOME = { printed: 'Printed', failed: 'Failed', cancelled: 'Cancelled' };

let panel = null;
let cur = null;            // the card shown
let token = 0;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

// The size in mm from the mesh's header (the same address as the viewer's, so a double-click finds it ready).
async function sizeOf(path) {
  const r = await fetch('/mesh?r=2&path=' + enc(path));
  if (!r.ok) throw new Error(r.status);
  const buf = await r.arrayBuffer();
  const dv = new DataView(buf);
  if (dv.getUint32(0, true) !== 0x48534d50) throw new Error('not a mesh');
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 12, dv.getUint32(8, true))));
  const s = head.scale.map((v) => v * 65535);
  return { x: s[0], y: s[1], z: s[2], colours: (head.groups || []).filter((g) => g.slot).length, faces: head.total };
}

// A card's second line may be its folder, so the format comes from the name and only a size is read from the line.
export function factsOf(path, sub, size) {
  const fmt = path.slice(path.lastIndexOf('.') + 1).toUpperCase();
  const read = /(?:^| · )([\d.,]+ (?:B|KB|MB|GB))$/.exec(sub);
  return [fmt, size ? fmtSize(Number(size)) : read ? read[1] : ''];
}

function row(label, value) {
  const r = el('div', 'dp-row');
  r.append(el('span', 'dp-k', label));
  const v = el('span', 'dp-v');
  if (value instanceof Node) v.append(value); else v.textContent = value;
  r.append(v);
  return r;
}

function block(title) {
  const s = el('section', 'dp-sec');
  s.append(el('h3', '', title));
  const body = el('div', 'dp-body');
  body.append(el('span', 'dp-wait', '…'));
  s.append(body);
  return [s, body];
}

function fill(body, nodes) {
  body.innerHTML = '';
  if (!nodes.length) { body.append(el('span', 'dp-none', 'None')); return; }
  body.append(...nodes);
}

function action(label, icon, fn, cls) {
  const b = el('button', 'dp-act' + (cls ? ' ' + cls : ''));
  b.type = 'button';
  b.append(svgIcon(icon, 16), label);
  b.onclick = fn;
  return b;
}

function ensurePanel() {
  if (panel) return panel;
  panel = el('aside');
  panel.id = 'dpanel';
  panel.hidden = true;
  panel.setAttribute('aria-label', 'Details');
  document.body.append(panel);
  return panel;
}

function itemOf(card) {
  const n = card.querySelector('.name');
  return { path: card.dataset.path, name: (n && n.textContent) || baseName(card.dataset.path), el: card };
}

export function closeDetails() {
  if (!cur && (!panel || panel.hidden)) return;
  token++;
  if (cur) cur.classList.remove('dsel');
  cur = null;
  if (panel) panel.hidden = true;
  document.body.classList.remove('dp-on');
}

function showDetails(card) {
  const p = ensurePanel();
  if (cur) cur.classList.remove('dsel');
  cur = card;
  card.classList.add('dsel');
  const t = ++token;
  const it = itemOf(card);
  const path = it.path;
  p.innerHTML = '';

  const head = el('div', 'dp-head');
  const x = el('button', 'icon small');
  x.type = 'button';
  x.setAttribute('aria-label', 'Close details');
  x.title = 'Close (Esc)';
  x.append(svgIcon('close', 18));
  x.onclick = closeDetails;
  const name = el('h2', 'dp-name', it.name);
  head.append(name, x);

  const pic = el('a', 'dp-pic');
  pic.href = viewHash(path);
  pic.title = 'Open in the viewer';
  const im = el('img');
  im.alt = '';
  const shown = card.querySelector('.img img');
  im.src = (shown && shown.src) || thumbUrl(path, '');
  im.onerror = () => { im.remove(); pic.append(svgIcon('model', 48)); };
  pic.append(im);

  const where = el('a', 'dp-where', parentOf(path) || 'Top of the library');
  where.href = dirHash(parentOf(path));

  const acts = el('div', 'dp-acts');
  acts.append(action('Open in viewer', 'model', () => go(viewHash(path)), 'primary'));
  acts.append(action('Tags…', 'tag', () => openTagEditor([it])));
  acts.append(action(CTEXT.menu, 'licence', () => openCreditEditor([it], { onChange: () => showDetails(card) })));
  const cad = isCad(path);
  if (!cad) acts.append(action('Add to catalog…', 'layers', () => addToCatalog([it])));
  const queued = itemsFor(path);
  if (queued.length) acts.append(action('Mark print outcome…', 'check', () => pickOutcome(queued)));
  const more = action('More…', 'queue', () => {
    const r = more.getBoundingClientRect();     // the card menu itself (Select, Hide…), opened beside this button
    card.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: r.left, clientY: r.bottom + 4 }));
  });
  more.setAttribute('aria-haspopup', 'menu');
  acts.append(more);

  const facts = el('section', 'dp-sec');
  facts.append(el('h3', '', 'Facts'));
  const sub = card.querySelector('.sub');
  const [fmt, bytes] = factsOf(path, sub ? sub.textContent : '', card.dataset.size);
  const sizeV = el('span', cad ? 'dp-none' : 'dp-wait', cad ? 'Shown in the viewer' : 'Measuring…');
  facts.append(row('Format', fmt), row('File size', bytes || '—'), row('Size', sizeV));
  const colRow = row('Colours', '');
  colRow.hidden = true;
  facts.append(colRow);
  if (cad) facts.append(el('p', 'dp-none', 'Export it as 3MF or STL from your CAD program to print it.'));

  const [tagS, tagB] = block('Tags');
  const [credS, credB] = block('Creator and licence');
  const [catS, catB] = block('Catalog');
  const [histS, histB] = block('Queue and printed');

  const can = el('div');
  if (!cad) showCanLine(can, path, () => t === token);
  const descSlot = el('div');

  const [madeS, madeB] = block('Versions');
  versionsBlock(madeB, path, () => t === token);

  p.append(head, pic, where, can, descSlot, acts, facts, madeS, tagS, credS, catS, histS);
  p.hidden = false;
  p.scrollTop = 0;
  document.body.classList.add('dp-on');

  const live = () => t === token;
  if (!cad) sizeOf(path).then((s) => {
    if (!live()) return;
    sizeV.className = '';
    sizeV.textContent = `${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm`;
    if (s.colours > 1) { colRow.hidden = false; colRow.lastChild.textContent = `${s.colours} in the file`; }
  }).catch(() => { if (live()) { sizeV.className = 'dp-none'; sizeV.textContent = 'Not known until it opens in the viewer'; } });

  getJSON('/api/tags?path=' + enc(path)).then((d) => {
    if (!live()) return;
    descSlot.append(descriptionBox(path, d.description || '').node);
    const chip = (tag, from) => {
      const c = el('span', 'dp-chip' + (from ? ' inh' : ''), tag);
      if (from) c.title = 'From the folder ' + from;
      return c;
    };
    fill(tagB, [...(d.own || []).map((x) => chip(x)), ...(d.inherited || []).map((x) => chip(x.tag, x.from)),
      ...(d.rule || []).map((x) => chip(x, 'catalog rules'))]);
  }).catch(() => live() && fill(tagB, [el('span', 'dp-none', 'Could not load')]));

  getJSON('/api/credits?path=' + enc(path)).then((d) => {
    if (!live()) return;
    const s = d.shown || {};
    const out = [];
    if (s.creator) out.push(row(CTEXT.creator, s.creator.value));
    if (s.licence) out.push(row(CTEXT.licence, s.licence.label));
    if (s.source) {
      const v = String(s.source.value);
      let n = v;
      if (/^https?:\/\//.test(v)) { n = el('a', '', v.replace(/^https?:\/\/(www\.)?/, '').slice(0, 40)); n.href = v; n.target = '_blank'; n.rel = 'noopener noreferrer'; }
      out.push(row(CTEXT.source, n));
    }
    fill(credB, out);
  }).catch(() => live() && fill(credB, [el('span', 'dp-none', 'Could not load')]));

  getJSON('/api/catalogs/of?path=' + enc(path)).then(async (d) => {
    if (!live()) return;
    if (!d.catalog) { fill(catB, [el('span', 'dp-none', 'Not in a catalog')]); return; }
    let label = 'Open its catalog';
    try {
      const c = ((await getJSON('/api/catalogs/cards?id=' + enc(d.catalog))).cards || [])[0];
      if (c && c.name) label = c.name + (c.parts ? ` · ${c.parts} part${c.parts === 1 ? '' : 's'}` : '');
    } catch { /* the link still works */ }
    if (!live()) return;
    const a = el('a', '', label);
    a.href = '#g/' + d.catalog;
    fill(catB, [a]);
  }).catch(() => live() && fill(catB, [el('span', 'dp-none', 'Could not load')]));

  getJSON('/api/history?path=' + enc(path)).then((d) => {
    if (!live()) return;
    const out = [];
    for (const q of d.items || []) {
      const line = el('div', 'dp-hist');
      const a = el('a', '', STATUS_TEXT[q.status] || q.status || 'In the queue');
      a.href = '#q/' + q.id;
      line.append(a);
      if (q.copies > 1) line.append(` · ${q.copies} copies`);
      if (q.added) line.append(el('small', '', ' added ' + String(q.added).slice(0, 10)));
      out.push(line);
      for (const e of (q.log || []).filter((x) => x.outcome)) {
        const o = el('div', 'dp-out o-' + e.outcome, `${OUTCOME[e.outcome] || e.outcome} ${String(e.t || '').slice(0, 10)}`);
        out.push(o);
      }
    }
    fill(histB, out.length ? out : [el('span', 'dp-none', 'Not queued or printed yet')]);
  }).catch(() => live() && fill(histB, [el('span', 'dp-none', 'Could not load')]));
}

function step(dir) {
  const cards = [...document.querySelectorAll(CARD)];
  const i = cards.indexOf(cur);
  const next = cards[i + dir];
  if (next) { showDetails(next); next.scrollIntoView({ block: 'nearest' }); next.focus({ preventScroll: true }); }
}

export function initDetails() {
  // After the card menu's own click handler (it runs first and may take the click for selecting).
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || !WIDE.matches) return;
    const card = e.target.closest && e.target.closest(CARD);
    if (!card || onHome()) return;
    e.preventDefault();
    if (e.detail > 1) return;           // the second click of a double-click
    showDetails(card);
  }, true);
  document.addEventListener('dblclick', (e) => {
    if (!WIDE.matches) return;
    const card = e.target.closest && e.target.closest(CARD);
    if (!card || onHome()) return;
    e.preventDefault();
    go(viewHash(card.dataset.path));
  });
  document.addEventListener('keydown', (e) => {
    if (!cur || !panel || panel.hidden || e.ctrlKey || e.metaKey || e.altKey) return;
    if (document.querySelector('dialog[open], #cmenu:not([hidden]), #libkeys:not([hidden])') || !$('viewer').hidden || isTyping()) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closeDetails(); return; }
    if (e.key === 'Enter' && !(document.activeElement && document.activeElement.closest('#dpanel button, #dpanel a'))) {
      e.preventDefault();
      go(viewHash(cur.dataset.path));
      return;
    }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); step(e.key === 'ArrowLeft' ? -1 : 1); }
  }, true);
  window.addEventListener('hashchange', closeDetails);
  WIDE.addEventListener('change', () => { if (!WIDE.matches) closeDetails(); });
  // A grid drawn again (sort, filter, next folder) drops the shown card: close with it.
  new MutationObserver(() => { if (cur && !cur.isConnected) closeDetails(); })
    .observe($('list'), { childList: true, subtree: false });
}
