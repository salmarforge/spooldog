// The "What's new" view: shows /whatsnew.md (`## <date>` headings, then `- ` lines, newest first).
// Plain text only; the person's last seen date is kept in localStorage.

import { $ } from './utils.js';

const KEY = 'whatsnewSeen';
let entries = null;   // [{ date, items: [] }], newest first; null until loaded
let sessionSeen = ''; // remembered date when localStorage refuses (private mode)

export function parseWhatsNew(text) {
  const out = [];
  let cur = null;
  for (const raw of String(text || '').split(/\r?\n/)) {
    const line = raw.trim();
    const h = /^##\s+(.+)$/.exec(line);
    if (h) { cur = { date: h[1].trim(), items: [] }; out.push(cur); continue; }
    const li = /^[-*]\s+(.+)$/.exec(line);
    if (li && cur) cur.items.push(li[1].trim());
  }
  return out.filter((e) => e.items.length);
}

function seen() {
  if (sessionSeen) return sessionSeen;
  try { return localStorage.getItem(KEY) || ''; } catch (e) { return ''; }
}

function rememberNewest() {
  if (!entries || !entries.length) return;
  let saved = '';
  try { saved = localStorage.getItem(KEY) || ''; } catch (e) { saved = ''; }
  if (saved) return;
  sessionSeen = entries[0].date;
  try { localStorage.setItem(KEY, sessionSeen); } catch (e) { /* private mode */ }
}

function paintDots() {
  const unread = !!(entries && entries.length && entries[0].date !== seen());
  for (const id of ['tabMoreDot', 'moreNewDot', 'tabNewDot']) { const d = $(id); if (d) d.hidden = !unread; }
}

async function load() {
  try {
    const r = await fetch('/whatsnew.md', { cache: 'no-cache' });
    const ct = r.headers.get('content-type') || '';
    entries = r.ok && !/html/i.test(ct) ? parseWhatsNew(await r.text()) : [];
  } catch (e) { entries = []; }
}

function render() {
  const body = $('newBody');
  body.innerHTML = '';
  if (!entries || !entries.length) {
    const p = document.createElement('p');
    p.className = 'fnote';
    p.textContent = 'Nothing new yet';
    body.append(p);
    return;
  }
  for (const e of entries) {
    const sec = document.createElement('section');
    sec.className = 'newday';
    const h = document.createElement('h2');
    h.textContent = e.date;
    const ul = document.createElement('ul');
    for (const t of e.items) { const li = document.createElement('li'); li.textContent = t; ul.append(li); }
    sec.append(h, ul);
    body.append(sec);
  }
}

export async function openWhatsNew() {
  $('whatsnew').hidden = false;
  if (!entries) await load();
  render();
  if (entries.length) { sessionSeen = entries[0].date; try { localStorage.setItem(KEY, sessionSeen); } catch (e) { /* private mode */ } }
  paintDots();
}

export async function initWhatsNew(back) {
  $('nclose').onclick = () => back('#/');
  await load();
  rememberNewest();
  paintDots();
}
