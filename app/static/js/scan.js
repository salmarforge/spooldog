// Library scanning: Setup's status card (pause/resume, watching note, since restart), the Scan issues sheet,
// and "Rescan this folder" from a folder's menu.

import { $, baseName, parentOf, dirHash } from './utils.js';
import { go } from './api.js';
import { toast } from './ui.js';

async function scanReq(url, body) {
  const opts = body === undefined
    ? {}
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(url, opts);
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON */ }
  if (!r.ok) {
    const err = new Error(j.message || j.error || `Request failed (${r.status})`);
    err.status = r.status;
    err.code = j.error || '';
    throw err;
  }
  return j;
}

function fmtHM(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function fmtSecs(s) {
  if (s === null || s === undefined || Number.isNaN(Number(s))) return '';
  const n = Number(s);
  if (n < 90) return `${Math.max(1, Math.round(n))} s`;
  return `${Math.round(n / 60)} min`;
}

export function scanStateText(d) {
  if (!d) return '';
  if (d.state === 'paused') {
    return d.phase ? 'Paused (finishing the current pass…)' : 'Paused';
  }
  if (d.state === 'scanning') {
    if (d.phase === 'pictures') return 'Making model pictures…';
    if (d.path) return `Reading ${d.path}…`;
    return 'Reading the library…';
  }
  const hm = fmtHM(d.last_done);
  const took = fmtSecs(d.last_took_s);
  if (hm && took) return `Up to date, last read ${hm}, took ${took}`;
  if (hm) return `Up to date, last read ${hm}`;
  return 'Up to date';
}

// ------------------------------------------------------------------ Scan issues sheet
export function openScanIssues(onChanged = () => {}) {
  const d = document.createElement('dialog');
  d.className = 'dlg sc-dlg';
  d.setAttribute('aria-label', 'Scan issues');

  const form = document.createElement('form');
  form.method = 'dialog';

  const h = document.createElement('h3');
  h.textContent = 'Scan issues';

  const intro = document.createElement('p');
  intro.className = 'sc-intro';
  intro.textContent = 'Files the scan could not read. Tap a row to open its folder; fixed or removed files drop off on the next scan.';

  const list = document.createElement('div');
  list.className = 'sc-list';
  list.setAttribute('aria-live', 'polite');

  const btns = document.createElement('div');
  btns.className = 'dbtns';
  const close = document.createElement('button');
  close.type = 'submit';
  close.textContent = 'Close';

  const ignAll = document.createElement('button');
  ignAll.type = 'button';
  ignAll.className = 'go';
  ignAll.textContent = 'Ignore all';
  ignAll.hidden = true;

  btns.append(close, ignAll);
  form.append(h, intro, list, btns);
  d.append(form);
  document.body.append(d);

  function render(items) {
    list.innerHTML = '';
    ignAll.hidden = !items.length;
    if (!items.length) {
      const p = document.createElement('p');
      p.className = 'sc-empty';
      p.textContent = 'No files the scan could not read.';
      list.append(p);
      return;
    }
    for (const it of items) {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'sc-row';
      const folder = parentOf(it.path);
      const name = document.createElement('b');
      name.className = 'sc-name';
      name.textContent = baseName(it.path) || it.path;
      const dir = document.createElement('small');
      dir.className = 'sc-dir';
      dir.textContent = folder || 'Library root';
      const reason = document.createElement('span');
      reason.className = 'sc-reason';
      reason.textContent = it.reason || 'Could not be read.';
      row.append(name, dir, reason);
      row.onclick = () => {
        d.close();
        go(dirHash(folder));
      };
      list.append(row);
    }
  }

  async function load() {
    list.innerHTML = '';
    const p = document.createElement('p');
    p.className = 'sc-empty';
    p.textContent = 'Loading…';
    list.append(p);
    try {
      const r = await scanReq('/api/scan/issues');
      render(Array.isArray(r.items) ? r.items : []);
    } catch (e) {
      list.innerHTML = '';
      const err = document.createElement('p');
      err.className = 'sc-empty';
      err.textContent = 'Could not load scan issues: ' + e.message;
      list.append(err);
    }
  }

  ignAll.onclick = async () => {
    ignAll.disabled = true;
    try {
      await scanReq('/api/scan/issues/ignore', { all: true });
      render([]);
      onChanged();
      toast('Scan issues ignored');
    } catch (e) {
      toast(e.message, 6000);
    } finally {
      ignAll.disabled = false;
    }
  };

  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => d.remove();
  d.showModal();
  close.focus();
  load();
}

// ------------------------------------------------------------------ Setup card
export function scanCard({ el, section }) {
  const s = section('Library scanning',
    'How the site keeps up with new and changed files in your library.');
  const body = el('div', {}, el('p', { class: 'sline' }, 'Loading…'));
  s.append(body);

  let pollTimer = 0;

  function schedulePoll(st) {
    clearTimeout(pollTimer);
    if (st && st.state === 'scanning') {
      pollTimer = setTimeout(() => {
        if (s.isConnected && !$('setup').hidden) load();
      }, 2500);
    }
  }

  function fill(d) {
    body.innerHTML = '';
    const st = d.state || 'idle';
    const statusLine = el('p', { class: 'sline sc-state', role: 'status' },
      el('i', { class: 'sc-dot ' + st, 'aria-hidden': 'true' }),
      el('span', {}, scanStateText(d)));
    body.append(statusLine);
    if (d.watch_note) body.append(el('p', { class: 'sline sc-note' }, d.watch_note));
    if (d.since_start) body.append(el('p', { class: 'snote sc-since' }, d.since_start));

    const paused = st === 'paused';
    const toggle = el('button', {
      type: 'button',
      class: paused ? 'mini sendb' : 'mini',
      textContent: paused ? 'Resume' : 'Pause scanning',
    });
    toggle.onclick = async () => {
      toggle.disabled = true;
      try {
        const next = await scanReq(paused ? '/api/scan/resume' : '/api/scan/pause', {});
        fill(next);
        toast(next.state === 'paused' ? 'Scanning paused' : 'Scanning resumed');
      } catch (e) {
        toast(e.message, 6000);
        toggle.disabled = false;
      }
    };

    const acts = [toggle];
    const n = Number(d.issues) || 0;
    if (n > 0) {
      const iss = el('button', {
        type: 'button',
        class: 'mini sc-issbtn',
        textContent: `Scan issues (${n})`,
      });
      iss.onclick = () => openScanIssues(() => load());
      acts.push(iss);
    }
    body.append(el('div', { class: 'sacts' }, ...acts));
    schedulePoll(d);
  }

  async function load() {
    try {
      const d = await scanReq('/api/scan');
      if (s.isConnected) fill(d);
    } catch (e) {
      if (!s.isConnected) return;
      body.innerHTML = '';
      body.append(el('p', { class: 'sline' }, 'Could not read scan status: ' + e.message));
    }
  }

  load();
  return s;
}

// ------------------------------------------------------------------ Rescan one folder
export async function rescanFolder(path) {
  let before = null;
  try { before = (await scanReq('/api/scan')).last_done || null; } catch { /* ignore */ }
  try {
    await scanReq('/api/scan/rescan', { path: path || '' });
  } catch (e) {
    toast(e.message, 6000);
    return;
  }
  toast('Reading this folder again…', 6500);
  // Poll briefly so the user sees the updated status once the pass finishes.
  let tries = 0;
  const check = async () => {
    tries += 1;
    try {
      const d = await scanReq('/api/scan');
      if (d.state === 'paused') { toast(scanStateText(d), 4500); return; }
      if (d.state === 'idle' && (d.last_done !== before || tries >= 5)) {
        toast(scanStateText(d), 4500);
        return;
      }
      if (tries < 12) setTimeout(check, 2000);
    } catch { /* stop polling quietly */ }
  };
  setTimeout(check, 2000);
}
