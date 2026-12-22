// A page left open, or the installed app brought back, picks up a new release: it loads itself again at a moment
// when that loses nothing, and otherwise says so with a Reload button.

import { $, isTyping } from './utils.js';
import { toastAction } from './ui.js';

const mine = document.querySelector('meta[name="app-release"]')?.content || '';
const TRIED = 'reloadedFor';
const SAID = 'The site was updated.';
let newest = '';
let told = false;
let asked = 0;
let writes = 0;         // uploads and saves on their way
let here = location.hash;

function countWrites() {
  const get = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    if (!opts?.method || opts.method === 'GET') return get(url, opts);
    writes++;
    return get(url, opts).finally(() => { writes--; });
  };
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (body) {
    writes++;
    this.addEventListener('loadend', () => { writes--; }, { once: true });
    return send.call(this, body);
  };
}

// Setup, the nameplate, Duplicates and an opened file hold what is not in the address
const holds = (hash) => /^#(s|np|dupes|open)\b/.test(hash);

function quiet() {
  return !writes && !isTyping() && ($('toast').hidden || $('toast').textContent.startsWith(SAID)) && !document.body.classList.contains('selecting')
    && !document.querySelector('dialog[open], .orca-backdrop') && !holds(location.hash);
}

// Once per release, so a site that keeps answering with another one cannot keep the page reloading.
function reload() {
  try {
    if (sessionStorage.getItem(TRIED) === newest) return false;
    sessionStorage.setItem(TRIED, newest);
  } catch { return false; }
  location.reload();
  return true;
}

function tell() {
  if (told || !$('toast').hidden) return;
  told = true;
  toastAction(SAID, 'Reload', () => location.reload(), 3600000);
}

// `safe`: this is a moment to reload by itself (a page was just asked for, or the app just came back).
export function noticeRelease(release, safe = false) {
  if (!mine || !release) return;
  if (release === mine) { newest = ''; return; }
  newest = release;
  if (!(safe && quiet() && reload())) tell();
}

async function ask(safe) {
  if (newest) { noticeRelease(newest, safe); return; }
  if (Date.now() - asked < 30000) return;
  asked = Date.now();
  try {
    const r = await fetch('/release', { cache: 'no-store' });
    const text = (await r.text()).trim();
    if (r.ok && /^[0-9a-f]{12}$/.test(text)) noticeRelease(text, safe);
  } catch { /* no connection: asked again later */ }
}

// Home and folders, with no search open: what the address and the remembered spot bring back whole
const atRest = () => $('viewer').hidden && $('searchBar').hidden && !/^#(?!\/)/.test(location.hash);

export function initRelease() {
  if (!mine) return;
  countWrites();
  window.addEventListener('hashchange', () => {
    const from = here;
    here = location.hash;
    if (!holds(from)) ask(true);
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) ask(atRest()); });
  setInterval(() => { if (!document.hidden) ask(false); }, 600000);
}
