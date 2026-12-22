// Library scanning: Setup's status card (pause/resume, watching note, since restart), the Sources card
// (extra read-only folders), the Scan issues sheet, and "Rescan this folder" from a folder's menu.

import { $, cfg, baseName, parentOf, dirHash, enc, setExtraSources } from './utils.js';
import { state, hooks, go } from './api.js';
import { ask, sure, toast } from './ui.js';

let refreshScanCard = null;
let refreshSourcesCard = null;

async function scanReq(url, body, method) {
  const opts = {};
  if (method) opts.method = method;
  else if (body !== undefined) opts.method = 'POST';
  if (body !== undefined) {
    opts.headers = { 'Content-Type': 'application/json' };
    opts.body = JSON.stringify(body);
  }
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

function fmtFiles(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return '';
  const num = Number(n);
  return `${num.toLocaleString()} ${num === 1 ? 'file' : 'files'}`;
}

export function scanStateText(d) {
  if (!d) return '';
  if (d.state === 'paused') {
    return d.phase ? 'Paused (finishing the current pass…)' : 'Paused';
  }
  if (d.state === 'scanning') {
    const src = d.source ? String(d.source) : '';
    if (d.phase === 'pictures') return src ? `Making model pictures (${src})…` : 'Making model pictures…';
    if (d.path) {
      if (src && !d.path.startsWith(src + '/') && d.path !== src) return `Reading ${src}: ${d.path}…`;
      return `Reading ${d.path}…`;
    }
    if (src) return `Reading ${src}…`;
    return 'Reading the library…';
  }
  const hm = fmtHM(d.last_done);
  const took = fmtSecs(d.last_took_s);
  if (hm && took) return `Up to date, last read ${hm}, took ${took}`;
  if (hm) return `Up to date, last read ${hm}`;
  return 'Up to date';
}

export function sourceStateInfo(src) {
  const st = (src && src.state) || (src && src.on === false ? 'off' : 'ok');
  if (st === 'reading') return { cls: 'scanning', text: 'Reading now' };
  if (st === 'waiting') return { cls: 'waiting', text: (src && src.message) || 'Waiting for the main library' };
  if (st === 'off') return { cls: 'off', text: 'Switched off' };
  if (st === 'missing') return { cls: 'missing', text: (src && src.message) || "Can't reach this folder right now." };
  const hm = fmtHM(src && src.last_read);
  return { cls: 'idle', text: hm ? `Up to date, last read ${hm}` : 'Up to date' };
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
export function scanCard({ el, section, save }) {
  const s = section('Library scanning',
    'How the site keeps up with new and changed files in your library.');
  const body = el('div', {}, el('p', { class: 'sline' }, 'Loading…'));
  s.append(body);

  if (typeof save === 'function') {
    const fastShape = el('input', { type: 'checkbox', checked: cfg.dupes_fast_shape !== false });
    fastShape.onchange = async () => {
      const on = fastShape.checked;
      await save(
        { dupes_fast_shape: on },
        on ? 'Quick shape check for big 3MF projects is on' : 'Quick shape check for big 3MF projects is off',
      );
      if (typeof cfg.dupes_fast_shape === 'boolean') fastShape.checked = cfg.dupes_fast_shape;
    };
    s.append(el('label', { class: 'scheck sc-dupes-opt' }, fastShape, 'Quick shape check for big 3MF projects'));

    const drawAll = el('input', { type: 'checkbox', checked: cfg.thumbs_all === true });
    drawAll.onchange = async () => {
      const on = drawAll.checked;
      await save({ thumbs_all: on }, on ? 'All pictures will be drawn after a scan' : 'Pictures are drawn as you browse');
      if (typeof cfg.thumbs_all === 'boolean') drawAll.checked = cfg.thumbs_all;
      load();
    };
    s.append(el('label', { class: 'scheck sc-dupes-opt' }, drawAll, 'Draw all pictures after a scan'));
  }

  let pollTimer = 0;
  let lastState = '';

  function schedulePoll(st) {
    clearTimeout(pollTimer);
    if (st && (st.state === 'scanning' || st.pictures)) {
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
    const left = d.pictures && d.pictures.left;
    if (left) body.append(el('p', { class: 'sline sc-note' }, `Drawing pictures: ${left} left`));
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
        if (refreshSourcesCard) refreshSourcesCard();
        toast(next.state === 'paused' ? 'Scanning paused' : 'Scanning resumed');
      } catch (e) {
        toast(e.message, 6000);
        toggle.disabled = false;
      }
    };

    const findDupes = el('button', {
      type: 'button',
      class: 'mini',
      textContent: 'Find duplicates',
    });
    findDupes.onclick = () => go('#dupes');

    const acts = [toggle, findDupes];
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
    noteScanStatus(d);
    if (lastState === 'scanning' && st !== 'scanning' && refreshSourcesCard) {
      refreshSourcesCard();
    }
    lastState = st;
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

  refreshScanCard = () => { if (s.isConnected && !$('setup').hidden) load(); };
  load();
  return s;
}

// ------------------------------------------------------------------ Sources card
function invalidateLibrary(onChange) {
  state.listStale = true;
  state.catRows = null;
  state.catByPath = new Map();
  state.uploadsData = null;
  if (typeof onChange === 'function') onChange();
}

export function sourcesCard({ el, section, onChange }) {
  const s = section('Sources',
    'Folders Spooldog reads models from. Extra sources are read-only and appear as top-level folders in the library.');
  const listWrap = el('div', { class: 'sc-sources' }, el('p', { class: 'sline' }, 'Loading…'));

  // Add a folder form
  const addForm = el('form', { class: 'sc-add' });
  const nameIn = el('input', { type: 'text', placeholder: 'Second drive', autocomplete: 'off' });
  const pathIn = el('input', { type: 'text', placeholder: '/mnt/second', autocomplete: 'off' });
  const errLine = el('p', { class: 'sc-err', role: 'alert', hidden: true });
  const addBtn = el('button', { type: 'submit', class: 'mini sendb', textContent: 'Add' });

  const nameField = el('label', { class: 'sfield' }, el('span', {}, 'Name'), nameIn);
  const pathField = el('label', { class: 'sfield sc-add-path' },
    el('span', {}, 'Path'),
    pathIn,
    el('small', {}, "A folder inside Spooldog's container, e.g. a drive you mounted as /mnt/second."));

  const clearErr = () => { errLine.textContent = ''; errLine.hidden = true; };
  nameIn.oninput = clearErr;
  pathIn.oninput = clearErr;

  addForm.append(
    el('h4', { class: 'sc-subhead' }, 'Add a folder'),
    el('div', { class: 'sc-add-fields' }, nameField, pathField),
    errLine,
    el('div', { class: 'sacts' }, addBtn),
  );

  s.append(listWrap, addForm);

  let pollTimer = 0;
  let openMenu = null;

  function closeMenu() {
    if (!openMenu) return;
    openMenu.menu.hidden = true;
    openMenu.btn.setAttribute('aria-expanded', 'false');
    openMenu = null;
  }

  const onDocClick = (e) => {
    if (!s.isConnected) {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onDocKey);
      return;
    }
    if (openMenu && !openMenu.wrap.contains(e.target)) closeMenu();
  };
  const onDocKey = (e) => {
    if (!s.isConnected) {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onDocKey);
      return;
    }
    if (e.key === 'Escape' && openMenu) {
      const btn = openMenu.btn;
      closeMenu();
      btn.focus();
    }
  };
  document.addEventListener('click', onDocClick);
  document.addEventListener('keydown', onDocKey);

  function schedulePoll(sources) {
    clearTimeout(pollTimer);
    const busy = (sources || []).some((x) => x.state === 'reading' || x.state === 'waiting');
    if (busy) {
      pollTimer = setTimeout(() => {
        if (s.isConnected && !$('setup').hidden) load();
      }, 2500);
    }
  }

  async function doRename(src) {
    const nextName = await ask({
      title: 'Rename source',
      text: 'This changes the folder name shown in Spooldog. Nothing on the drive is renamed.',
      value: src.name,
      ok: 'Rename',
      mustChange: true,
    });
    if (nextName === null || !nextName.trim() || nextName.trim() === src.name) return;
    try {
      const r = await scanReq('/api/sources/' + enc(src.id), { name: nextName.trim() }, 'PATCH');
      const updated = (r && r.source) || {};
      invalidateLibrary(onChange);
      toast(`Renamed to ${updated.name || nextName.trim()}`);
      await load();
      if (refreshScanCard) refreshScanCard();
    } catch (e) {
      toast(e.message, 6000);
    }
  }

  async function doRemove(src) {
    const ok = await sure({
      title: `Remove ${src.name}?`,
      text: "Spooldog forgets this folder's files and pictures. Nothing on the drive is deleted.",
      ok: 'Remove',
      danger: true,
    });
    if (!ok) return;
    try {
      const r = await scanReq('/api/sources/' + enc(src.id), undefined, 'DELETE');
      const n = Number(r && r.files_forgotten) || 0;
      invalidateLibrary(onChange);
      toast(n > 0
        ? `Removed ${src.name} (${n.toLocaleString()} ${n === 1 ? 'file' : 'files'} forgotten)`
        : `Removed ${src.name}`, 4500);
      await load();
      if (refreshScanCard) refreshScanCard();
    } catch (e) {
      toast(e.message, 6000);
    }
  }

  function renderRow(src) {
    const isMain = !!src.main;
    const isOff = !isMain && (src.on === false || src.state === 'off');
    const st = sourceStateInfo(src);
    const filesTxt = (typeof src.files === 'number' && !isOff) ? fmtFiles(src.files) : '';

    const headKids = [el('b', { class: 'sc-src-name' }, src.name || 'Library')];
    if (isMain) headKids.push(el('span', { class: 'sc-src-badge' }, 'Main library'));
    if (filesTxt) headKids.push(el('span', { class: 'sc-src-count' }, filesTxt));

    const info = el('div', { class: 'sc-src-info' },
      el('div', { class: 'sc-src-head' }, ...headKids),
      el('div', { class: 'sc-src-path' }, src.path || ''),
      el('div', { class: 'sc-src-state ' + st.cls },
        el('i', { class: 'sc-dot ' + st.cls, 'aria-hidden': 'true' }),
        el('span', {}, st.text)),
    );

    const row = el('div', { class: 'sc-src-row' + (isOff ? ' off' : '') }, info);

    if (!isMain) {
      const cb = el('input', {
        type: 'checkbox',
        role: 'switch',
        checked: src.on !== false,
        'aria-label': `Use ${src.name || 'source'}`,
      });
      const sw = el('label', { class: 'sc-switch' }, cb, el('span', { class: 'sc-track', 'aria-hidden': 'true' }));
      cb.onchange = async () => {
        const want = cb.checked;
        cb.disabled = true;
        try {
          await scanReq('/api/sources/' + enc(src.id), { on: want }, 'PATCH');
          invalidateLibrary(onChange);
          toast(want ? `${src.name} switched on` : `${src.name} switched off`);
          await load();
          if (refreshScanCard) refreshScanCard();
        } catch (e) {
          cb.checked = !want;
          cb.disabled = false;
          toast(e.message, 6000);
        }
      };

      const menuBtn = el('button', {
        type: 'button',
        class: 'mini sc-menubtn',
        textContent: '⋯',
        'aria-label': `More options for ${src.name || 'source'}`,
        'aria-haspopup': 'menu',
        'aria-expanded': 'false',
      });
      const renameItem = el('button', { type: 'button', role: 'menuitem', class: 'sc-mitem', textContent: 'Rename' });
      const removeItem = el('button', { type: 'button', role: 'menuitem', class: 'sc-mitem danger', textContent: 'Remove' });
      const menu = el('div', { class: 'sc-menu', role: 'menu', hidden: true }, renameItem, removeItem);
      const menuWrap = el('div', { class: 'sc-menu-wrap' }, menuBtn, menu);

      menuBtn.onclick = (e) => {
        e.stopPropagation();
        const wasOpen = openMenu && openMenu.menu === menu;
        closeMenu();
        if (!wasOpen) {
          menu.hidden = false;
          menuBtn.setAttribute('aria-expanded', 'true');
          openMenu = { wrap: menuWrap, btn: menuBtn, menu };
        }
      };
      renameItem.onclick = () => { closeMenu(); doRename(src); };
      removeItem.onclick = () => { closeMenu(); doRemove(src); };

      row.append(el('div', { class: 'sc-src-ctrl' }, sw, menuWrap));
    }

    return row;
  }

  function fill(sources) {
    closeMenu();
    listWrap.innerHTML = '';
    const items = Array.isArray(sources) ? sources : [];
    // Keep main library first, then extra sources in server order.
    const ordered = [...items.filter((x) => x.main), ...items.filter((x) => !x.main)];
    if (!ordered.length) {
      listWrap.append(el('p', { class: 'snote' }, 'No sources configured.'));
    } else {
      for (const src of ordered) listWrap.append(renderRow(src));
    }
    schedulePoll(ordered);
  }

  addForm.onsubmit = async (e) => {
    e.preventDefault();
    clearErr();
    const name = nameIn.value.trim();
    const path = pathIn.value.trim();
    addBtn.disabled = true;
    try {
      const r = await scanReq('/api/sources', { name, path }, 'POST');
      const added = (r && r.source) || {};
      nameIn.value = '';
      pathIn.value = '';
      invalidateLibrary(onChange);
      toast(`Added ${added.name || name}`);
      await load();
      if (refreshScanCard) refreshScanCard();
    } catch (err) {
      errLine.textContent = err.message;
      errLine.hidden = false;
    } finally {
      addBtn.disabled = false;
    }
  };

  async function load() {
    try {
      const d = await scanReq('/api/sources');
      if (!s.isConnected) return;
      if (!d || !Array.isArray(d.sources)) {
        s.hidden = true;
        return;
      }
      s.hidden = false;
      setExtraSources(d.sources);
      fill(d.sources);
    } catch (e) {
      if (!s.isConnected) return;
      if (e.status === 404) {
        s.hidden = true;
        return;
      }
      listWrap.innerHTML = '';
      listWrap.append(el('p', { class: 'sline' }, 'Could not load sources: ' + e.message));
    }
  }

  refreshSourcesCard = () => { if (s.isConnected && !$('setup').hidden) load(); };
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
        noteScanStatus(d);
        toast(scanStateText(d), 4500);
        return;
      }
      if (tries < 12) setTimeout(check, 2000);
    } catch { /* stop polling quietly */ }
  };
  setTimeout(check, 2000);
}

// ------------------------------------------------------------------ Live folder refresh after a finished scan pass
let lastScanDone;               // undefined until the first check; string|null after
let watchTimer = 0;
let watchStopped = false;
let pendingPass = false;        // a pass that finished while the page was busy with something else
const SCAN_WATCH_MS = 10000;    // never asked more often than this, and only while a listing is open

// A listing is open when the page is showing a folder or Home (not search results, which are the person's own query).
function listingOpen() {
  return state.current !== null && !state.searchMode;
}

// What a silent re-render would disturb: the 3D view, any sheet (Queue, Setup, Collections…), an open picture,
// the card menu, the details panel beside the grid, or the shortcut list. Multi-select is not one of them — the
// selected cards are re-marked as the listing changes (tags.js watches #list).
function listingBusy() {
  return !$('viewer').hidden
    || !!document.querySelector('section.sheet:not([hidden])')
    || !!document.querySelector('dialog[open], #photo:not([hidden]), #cmenu:not([hidden]), #dpanel:not([hidden]), #libkeys:not([hidden])');
}

// Re-draw what is on screen, keeping the scroll position; the listing itself keeps its place (browse.js restores it).
function refreshOpenListing() {
  if (!pendingPass || !listingOpen() || listingBusy()) return false;
  pendingPass = false;
  const here = state.current;
  const y = window.scrollY;
  hooks.showDir(here, { silent: true }).then(() => {
    if (state.current === here && !state.searchMode && $('viewer').hidden) window.scrollTo(0, y);
  }).catch(() => {});
  return true;
}

export function noteScanStatus(d) {
  if (!d || typeof d !== 'object') return;
  const done = d.last_done || null;
  if (lastScanDone === undefined) {
    lastScanDone = done;
    return;
  }
  if (done && done !== lastScanDone) {
    lastScanDone = done;
    state.recentFiles = null;
    pendingPass = true;
  }
  if (pendingPass && !refreshOpenListing()) state.listStale = true;   // …or when you get back to the listing
}

export function startScanWatch() {
  if (watchTimer || watchStopped) return;
  const tick = () => {
    watchTimer = 0;
    if (watchStopped) return;
    if (!document.hidden) {
      if (pendingPass) refreshOpenListing();          // the pass finished while something was open; try again
      if (listingOpen() && !listingBusy()) {
        scanReq('/api/scan').then(noteScanStatus).catch((e) => {
          if (e && e.status === 404) watchStopped = true;
        });
      }
    }
    watchTimer = setTimeout(tick, SCAN_WATCH_MS);
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !watchStopped) {
      clearTimeout(watchTimer);
      tick();
    }
  });
  tick();
}
