// Help: the guide's pages (docs/, read through /docs/) shown inside the site like the What's new view, and the
// keyboard shortcuts (desktop only): the list in Help, and "?" on the library for the keys of that screen.
// Markdown is turned into elements with textContent only, never innerHTML, so a page can not add markup.

import { $, isTyping } from './utils.js';

// The guide's pages, in the order of the documentation website's menu.
export const GUIDE = [
  ['first-run', 'First ten minutes', 'The demo, your own folder, Setup and the first print'],
  ['index', 'About Spooldog', 'What it does, and starting it with Docker'],
  ['viewer', 'The 3D view and AR', 'Colours, size, looking inside, sliced files and STEP'],
  ['library', 'The library', 'Finding, tags, moving, collections, duplicates'],
  ['queue', 'The print queue', 'What to print next, checks before it, and wishes'],
  ['filaments', 'Filaments', 'What is left, cost, labels and Spoolman'],
  ['printing', 'While it prints', 'Camera, messages, time-lapse and printer care'],
  ['nameplates', 'Nameplates', 'One name or a whole list, in two colours'],
  ['converter', 'Convert a project', 'A 3MF made for another printer'],
  ['assistants', 'AI and assistants', 'Suggested tags, and letting an assistant ask for changes'],
  ['setup', 'Setup, backup and updating', 'What to set first, and how to keep it safe'],
  ['configuration', 'Install and configure', 'Settings, folders and the read-only libraries'],
  ['demo', 'The look-only demo', 'A demo copy the public can open, where nothing a visitor does is saved'],
  ['printers', 'Printers and cameras', 'Which printers it reads and how'],
  ['slicer', 'Slicers and profiles', 'Estimates and Send to printer through the slicer helper'],
  ['security', 'Security', 'What the site lets in and keeps out'],
  ['development', 'How it is built', 'For people who want to change the code'],
];
const ONLINE = 'https://spooldog.com/';

// The keys each screen really binds (app.js, details.js; the viewer's from its own list in the page).
const LIBRARY_KEYS = [
  [['/'], 'Search'],
  [['Ctrl', 'F'], 'Search (⌘ F on a Mac)'],
  [['Tab'], 'Move to the next control (with Shift, the one before)'],
  [['Enter', 'Space'], 'Press the button or link'],
  [['←', '→', '↑', '↓'], 'Move between cards'],
  [['Enter'], 'Open the card (Space shows a model’s details on a wide screen)'],
  [['Shift', 'F10'], 'The card’s menu (or the Menu key)'],
  [['Esc'], 'Close the menu, box, page, search bar or details panel'],
  [['?'], 'Show these shortcuts'],
];
const PANEL_KEYS = [
  [['Enter'], 'Open the model in the viewer'],
  [['←', '→'], 'Previous or next model (when no card has the focus)'],
  [['Esc'], 'Close the panel'],
];

const desktop = () => matchMedia('(min-width: 900px) and (hover: hover)').matches;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

// ------------------------------------------------------------------ Markdown, the parts the guide uses
// **bold**, `code`, [link](to) and ![picture](src); a link to another page of the guide stays in Help.
function inline(text, page) {
  const frag = document.createDocumentFragment();
  const re = /(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)|`([^`]+)`|\*\*([^*]+)\*\*/g;
  let at = 0;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > at) frag.append(text.slice(at, m.index));
    at = re.lastIndex;
    if (m[4] != null) { frag.append(el('code', '', m[4])); continue; }
    if (m[5] != null) { frag.append(el('b', '', m[5])); continue; }
    if (m[1]) {
      const im = el('img');
      im.alt = m[2];
      im.loading = 'lazy';
      im.src = /^https?:/.test(m[3]) ? m[3] : '/docs/' + m[3].replace(/^\.\//, '');
      frag.append(im);
      continue;
    }
    frag.append(link(m[2], m[3], page));
  }
  if (at < text.length) frag.append(text.slice(at));
  return frag;
}

// Where a link to the guide goes in Help, with the heading it names; '' for any other link.
export function partHref(to, page) {
  const m = /^(?:([\w-]+)\.md)?(?:#(.*))?$/.exec(to);
  return m && to ? '#help/' + (m[1] || page) + (m[2] ? '/' + m[2] : '') : '';
}

function link(label, to, page) {
  const a = el('a', '', label);
  const inGuide = partHref(to, page);
  if (inGuide) a.href = inGuide;
  else if (/^https?:|^mailto:/.test(to)) { a.href = to; a.target = '_blank'; a.rel = 'noopener'; }
  else a.href = ONLINE + to.replace(/^\.\//, '');
  // the same link again, after scrolling away: the address does not change, so nothing else would answer it
  if (inGuide) a.addEventListener('click', () => { if (a.hash === location.hash) openHelp(a.hash.slice(6)); });
  return a;
}

// A heading's name in a link, the way the documentation website makes it: "Setup page" is #setup-page.
export const slug = (text) => text.normalize('NFKD').replace(/[^\w\s-]/g, '').trim().toLowerCase().replace(/[-\s]+/g, '-');

const cells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());

export function renderMarkdown(text, page = 'index') {
  const out = document.createDocumentFragment();
  let lines = String(text || '').replace(/\r/g, '').split('\n');
  if (lines[0] === '---') {                         // front matter
    const end = lines.indexOf('---', 1);
    if (end > 0) lines = lines.slice(end + 1);
  }
  let para = [];
  let list = null;
  const flush = () => {
    if (para.length) { const p = el('p'); p.append(inline(para.join(' '), page)); out.append(p); }
    para = [];
    list = null;
  };
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const line = raw.replace(/\s*\{[:.#][^}]*\}\s*$/, '').replace(/\{\s*[.#][^}]*\}/g, '');  // attribute lists
    const t = line.trim();
    if (/^```/.test(t)) {                         // a code block, as it is
      flush();
      const code = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
      const pre = el('pre');
      pre.append(el('code', '', code.join('\n')));
      out.append(pre);
      continue;
    }
    if (!t) { flush(); continue; }
    if (/^<\/?[a-z][^>]*>$/i.test(t)) { flush(); continue; }      // the website's layout tags
    const h = /^(#{1,4})\s+(.+)$/.exec(t);
    if (h) {
      flush();
      const e = el('h' + Math.min(6, h[1].length + 1));
      e.append(inline(h[2], page));
      e.dataset.part = slug(e.textContent);
      out.append(e);
      continue;
    }
    if (t.startsWith('|') && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])) {
      flush();
      const tbl = el('table');
      const hr = el('tr');
      for (const c of cells(t)) { const th = el('th'); th.append(inline(c, page)); hr.append(th); }
      tbl.append(hr);
      for (i += 2; i < lines.length && lines[i].trim().startsWith('|'); i++) {
        const tr = el('tr');
        for (const c of cells(lines[i])) { const td = el('td'); td.append(inline(c, page)); tr.append(td); }
        tbl.append(tr);
      }
      i--;
      const wrap = el('div', 'help-table');
      wrap.append(tbl);
      out.append(wrap);
      continue;
    }
    const li = /^([-*]|\d+\.)\s+(.+)$/.exec(t);
    if (li) {
      const tag = li[1].endsWith('.') ? 'ol' : 'ul';
      if (para.length) flush();
      if (!list || list.tagName.toLowerCase() !== tag) {
        list = el(tag);
        out.append(list);
      }
      const item = el('li');
      item.append(inline(li[2], page));
      list.append(item);
      continue;
    }
    if (list && /^\s+\S/.test(raw)) {              // a list item that goes on over the next line
      list.lastElementChild.append(' ', inline(t, page));
      continue;
    }
    list = null;
    para.push(t);
  }
  flush();
  return out;
}

// ------------------------------------------------------------------ Shortcuts
function keyRows(rows) {
  const g = el('div', 'vkeys-grid');
  for (const [keys, what] of rows) {
    const r = el('div');
    keys.forEach((k, n) => {
      if (k.sep) { r.append(k.sep); return; }
      if (n && !keys[n - 1].sep) r.append(' ');
      r.append(el('kbd', '', k));
    });
    r.append(el('span', '', what));
    g.append(r);
  }
  return g;
}

// The viewer's keys, read from its own list in the page so they always match what it binds.
function viewerRows() {
  return [...document.querySelectorAll('#vkeys .vkeys-grid > div')].map((d) => [
    [...d.childNodes].filter((n) => n.nodeName === 'KBD' || (n.nodeType === 3 && n.textContent.trim()))
      .map((n) => (n.nodeName === 'KBD' ? n.textContent : { sep: n.textContent.trim() })),
    d.querySelector('span')?.textContent || '']);
}

function shortcutsBlock(from) {
  const box = el('section', 'help-keys');
  box.append(el('h2', '', 'Keyboard shortcuts'));
  const groups = [
    ['library', 'Library', LIBRARY_KEYS],
    ['panel', 'Details panel (wide screens)', PANEL_KEYS],
    ['viewer', 'Viewer', viewerRows()],
  ];
  if (from === 'viewer') groups.unshift(groups.splice(2, 1)[0]);
  for (const [, title, rows] of groups) {
    box.append(el('h3', '', title));
    box.append(keyRows(rows));
  }
  return box;
}

let keysDlg = null;
function openLibraryKeys() {
  if (!keysDlg) {
    keysDlg = el('div', 'help-dlg');
    keysDlg.id = 'libkeys';
    keysDlg.setAttribute('role', 'dialog');
    keysDlg.setAttribute('aria-modal', 'true');
    keysDlg.setAttribute('aria-label', 'Keyboard shortcuts');
    keysDlg.addEventListener('click', (e) => { if (e.target === keysDlg) closeLibraryKeys(); });
    document.body.append(keysDlg);
  }
  keysDlg.innerHTML = '';
  const card = el('div', 'vkeys-card');
  const head = el('div', 'vkeys-head');
  head.append(el('b', '', 'Keyboard shortcuts'));
  const x = el('button', 'icon small', '×');
  x.type = 'button';
  x.setAttribute('aria-label', 'Close shortcuts');
  x.onclick = closeLibraryKeys;
  head.append(x);
  const more = el('a', 'help-more', 'Viewer keys and the guide in Help');
  more.href = '#help';
  more.onclick = closeLibraryKeys;
  card.append(head, keyRows(LIBRARY_KEYS), el('div', 'help-sub', 'With the details panel open'), keyRows(PANEL_KEYS), more);
  keysDlg.append(card);
  keysDlg.hidden = false;
  x.focus();
}
function closeLibraryKeys() { if (keysDlg) keysDlg.hidden = true; }

// ------------------------------------------------------------------ The Help sheet
const pages = new Map();
let from = 'library';

async function loadPage(name) {
  if (pages.has(name)) return pages.get(name);
  const r = await fetch('/docs/' + encodeURIComponent(name) + '.md', { cache: 'no-cache' });
  const ct = r.headers.get('content-type') || '';
  if (!r.ok || /html/i.test(ct)) throw new Error(r.status === 404 ? 'not in this install' : String(r.status));
  const t = await r.text();
  pages.set(name, t);
  return t;
}

function onlineNote(body, name) {
  const p = el('p', 'fnote');
  p.append('The guide is not part of this install. Read it on the website: ');
  const a = el('a', '', 'spooldog.com');
  a.href = ONLINE + (name && name !== 'index' ? name + '/' : '');
  a.target = '_blank';
  a.rel = 'noopener';
  p.append(a);
  body.append(p);
}

// page is a page of the guide, or a page and one of its headings: queue/can-i-print-this-now
// To the heading a link names. The pictures above it have no height until they are here, so they are fetched at once
// and the heading is brought back into place after them, unless the reader has moved on by then.
async function scrollToPart(head, art, to) {
  const box = $('help');
  const above = [...art.querySelectorAll('img')].filter((im) => head.compareDocumentPosition(im) & Node.DOCUMENT_POSITION_PRECEDING);
  let moved = false;
  const stop = () => { moved = true; };
  for (const ev of ['wheel', 'touchstart', 'pointerdown', 'keydown']) box.addEventListener(ev, stop, { once: true, passive: true });
  for (const im of above) im.loading = 'eager';
  head.scrollIntoView();
  await Promise.all(above.map((im) => im.decode().catch(() => {})));
  if (!moved && head.isConnected && location.hash === '#help/' + to) head.scrollIntoView();
}

export async function openHelp(to) {
  const [page, part] = String(to || '').split('/');
  $('help').hidden = false;
  const body = $('helpBody');
  const title = $('helpTitle');
  body.innerHTML = '';
  body.classList.toggle('help-page', !!page);
  const hit = GUIDE.find((g) => g[0] === page);
  if (!hit) {
    title.textContent = 'Help';
    if (desktop()) body.append(shortcutsBlock(from));
    const sec = el('section', 'help-list');
    sec.append(el('h2', '', 'Guide'));
    const list = el('div', 'mlist');
    for (const [name, label, note] of GUIDE) {
      const a = el('a');
      a.href = '#help/' + name;
      a.append(el('b', '', label), el('small', '', note));
      list.append(a);
    }
    sec.append(list);
    body.append(sec);
    return;
  }
  title.textContent = hit[1];
  let text;
  try { text = await loadPage(page); } catch (e) {
    if (location.hash === '#help/' + to) onlineNote(body, page);
    return;
  }
  if (location.hash !== '#help/' + to) return;
  const art = el('article', 'help-doc');
  art.append(renderMarkdown(text, page));
  body.append(art);
  $('help').scrollTop = 0;
  const head = part && [...art.querySelectorAll('[data-part]')].find((e) => e.dataset.part === part);
  if (head) await scrollToPart(head, art, to);
}

export function initHelp(back) {
  $('helpclose').onclick = () => back(/^#help\/./.test(location.hash) ? '#help' : '#/');
  // Remember which screen Help was opened from, to list its keys first.
  // (The router runs before this listener, so on the way into Help this still holds the screen before it.)
  window.addEventListener('hashchange', () => {
    if (!/^#help/.test(location.hash)) from = /^#(m|q)\//.test(location.hash) ? 'viewer' : 'library';
  });
  document.addEventListener('keydown', (e) => {
    if (keysDlg && !keysDlg.hidden && e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closeLibraryKeys(); return; }
    if (e.key !== '?' || e.ctrlKey || e.metaKey || e.altKey || isTyping() || !desktop()) return;
    if (!$('viewer').hidden || document.querySelector('dialog[open]') || [...document.querySelectorAll('section.sheet')].some((s) => !s.hidden)) return;
    e.preventDefault();
    if (keysDlg && !keysDlg.hidden) closeLibraryKeys();
    else openLibraryKeys();
  }, true);
}
