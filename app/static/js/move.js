// "Move to…": the sheet, the move with its Undo, and bringing the page up to date afterwards.
import { $, cfg, inSource, inLib, parentOf, baseName, dirHash, viewHash, enc, ARCH_RE } from './utils.js';
import { state, hooks, sheetOpen, qpost, loadQueue, loadColl, forget } from './api.js';
import { toast, toastAction } from './ui.js';
import { showDir, runSearch } from './browse.js';
import { openViewer, shownModel } from './viewer.js';
import { folderPick, shownPath } from './folderpick.js';

// The server has the last word; this only keeps the button away where it can never work.
export function canMove(path) {
  if (state.write === 'readonly' || !path || path.startsWith('@')) return false;
  const parts = path.split('/');
  if (parts.length < 2 || inSource(path) || inLib(path)) return false;
  if ((cfg.protected || []).some((l) => l.path.startsWith(path + '/'))) return false;
  return !parts.slice(0, -1).some((p) => ARCH_RE.test(p)) && !parts.some((p) => p.startsWith('.'));
}

// A project's `source` folder is the project to the reader.
const projectFolder = (p) => p.replace(/^([^/]+\/[^/]+)\/source$/i, '$1');

function what(paths, folders) {
  if (paths.length === 1) return baseName(paths[0]);
  const n = paths.length;
  if (!folders) return `${n} files`;
  return folders === n ? `${n} folders` : `${n} items`;
}

// paths: what to move. folders: how many of them are folders (for the wording). done: after a move.
export function openMove(paths, { folders = 0, done } = {}) {
  paths = paths.filter(canMove);
  if (!paths.length) return;
  const name = what(paths, folders);
  const verb = paths.length === 1 ? 'goes' : 'go';

  const d = document.createElement('dialog');
  d.className = 'dlg movedlg';
  d.setAttribute('aria-label', 'Move to');
  const f = document.createElement('form');
  const top = document.createElement('div');
  top.className = 'mvtop';
  const h = document.createElement('h3');
  h.textContent = `Move ${name}`;
  const x = document.createElement('button');
  x.type = 'button';
  x.className = 'icon';
  x.setAttribute('aria-label', 'Close');
  x.textContent = '✕';
  x.onclick = () => d.close();
  top.append(h, x);

  const newIn = document.createElement('input');
  newIn.type = 'text';
  newIn.placeholder = 'Name of the new folder';
  newIn.setAttribute('aria-label', 'Name of the new folder');
  newIn.maxLength = 80;
  newIn.hidden = true;
  const line = document.createElement('p');
  line.className = 'mvline';
  line.setAttribute('aria-live', 'polite');
  const err = document.createElement('p');
  err.className = 'mverr';
  err.setAttribute('role', 'alert');
  err.hidden = true;

  const btns = document.createElement('div');
  btns.className = 'dbtns';
  const mk = document.createElement('button');
  mk.type = 'button';
  mk.textContent = 'New folder here';
  const go = document.createElement('button');
  go.type = 'submit';
  go.className = 'go';
  go.textContent = 'Move';
  btns.append(mk, go);

  let to = '';
  let busy = false;
  const sync = () => {
    const fresh = !newIn.hidden;
    const n = newIn.value.trim();
    if (!to) line.textContent = 'Pick a folder.';
    else if (fresh) line.textContent = n ? `${name} ${verb} to ${shownPath(to)} / ${n}` : `Name the new folder in ${shownPath(to)}.`;
    else line.textContent = `${name} ${verb} to ${shownPath(to)}`;
    mk.disabled = !to;
    mk.textContent = fresh ? 'No new folder' : 'New folder here';
    go.disabled = busy || !to || (fresh ? !n : here(to));
  };
  const here = (p) => paths.every((m) => projectFolder(parentOf(m)) === p || parentOf(m) === p);
  const pick = folderPick({
    forPath: paths[0],
    moving: paths,
    here,
    onPick: (p) => { to = p; err.hidden = true; sync(); },
  });
  newIn.oninput = () => { err.hidden = true; sync(); };
  mk.onclick = () => {
    newIn.hidden = !newIn.hidden;
    newIn.value = '';
    err.hidden = true;
    sync();
    if (!newIn.hidden) newIn.focus();
  };

  f.onsubmit = async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    busy = true;
    sync();
    const body = { paths, to };
    if (!newIn.hidden) body.new = newIn.value.trim();
    try {
      const r = await qpost('/api/move', body);
      d.close();
      if (done) done();
      await follow(r.moved);
      const dest = projectFolder(parentOf(r.moved[0].to));
      toastAction(`${name} moved to ${shownPath(dest)}.`, 'Undo', () => undo(r.undo), 10000);
    } catch (er) {
      busy = false;
      sync();
      err.textContent = er.message;
      err.hidden = false;
    }
  };

  f.append(top, pick.el, newIn, line, err, btns);
  d.append(f);
  document.body.append(d);
  const away = () => d.close();
  window.addEventListener('hashchange', away);
  d.onclose = () => { window.removeEventListener('hashchange', away); d.remove(); };
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  sync();
  d.showModal();
  // No keyboard over the list on a touch screen until the search field is tapped.
  if (matchMedia('(pointer: fine)').matches) pick.search.focus();
  else x.focus();
}

async function undo(id) {
  try {
    const r = await qpost('/api/move', { undo: id });
    await follow(r.moved, projectFolder(parentOf(r.moved[0].to)));
    toast('Put back.');
  } catch (e) { toast(e.message, 7000); }
}

// moved: [{from, to}]. No reload: forget what was read, then show the same place (or where it went).
async function follow(moved, back) {
  const fix = (p) => {
    const m = moved.find((x) => p === x.from || p.startsWith(x.from + '/'));
    return m ? m.to + p.slice(m.from.length) : p;
  };
  for (const m of moved) forget(m.from, m.to);
  state.refsCache.clear();
  state.recentFiles = null;
  state.catRows = null;
  state.collData = null;
  await Promise.all([loadQueue(), loadColl()]);

  if (!$('viewer').hidden) {
    const shown = shownModel();
    const now = shown && fix(shown);
    state.listStale = true;
    if (state.searchMode) runSearch();
    if (now && now !== shown) {
      try {
        const r = await fetch('/api/list?path=' + enc(parentOf(now)));
        if (r.ok) state.lastList = await r.json();
      } catch { /* the arrows stay as they were */ }
      history.replaceState(null, '', viewHash(now));
      openViewer(now);
    }
    return;
  }
  if (sheetOpen() || !$('coll').hidden) { hooks.route(); return; }
  if (state.searchMode) { runSearch(); return; }
  if (state.current === null) return;
  const y = window.scrollY;
  let here = fix(state.current);
  // Undo takes a folder that the move made away again.
  if (back && (await fetch('/api/list?path=' + enc(here)).catch(() => null))?.status === 404) here = back;
  if (here !== state.current) history.replaceState(null, '', dirHash(here));
  state.current = null;
  await showDir(here);
  window.scrollTo(0, y);
}
