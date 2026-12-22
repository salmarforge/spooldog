// Duplicates sheet (#dupes): find duplicate models, folders and packs in the library and extra folders,
// review uncertain matches one by one, hide packs beside their own folder, bulk dismiss,
// move extra copies or sides to the trash, and undo.

import { changeVersions } from './versions.js';
import { $, baseName, parentOf, dirHash, viewHash, thumbUrl, fmtSize } from './utils.js';
import { state, back, forget } from './api.js';
import { sure, toast, toastAction, svgIcon, emptyState, errorState } from './ui.js';

const POLL_MS = 900;
const HIDE_BESIDE_KEY = 'spooldog.dupes.hideBeside';
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const IMG_EXT_RE = /\.(png|jpe?g|webp|gif|bmp|svg)$/i;
const VID_EXT_RE = /\.(mp4|mov|webm|mkv|avi)$/i;
const DEFAULT_LABELS = {
  exact: 'Exact copies',
  mesh: 'Same model, another file',
  moved: 'Same triangles, moved',
  shape: 'Same shape',
  folder: 'Same models in two folders',
  'pack-folder': 'A pack and its unpacked folder',
  overlap: 'A pack inside a bigger bundle',
  filler: 'One file in many folders',
};

let latest = null;
let pollTimer = 0;
let bulkBusy = false;
const rowErrors = new Map(); // path -> plain-text 409 changed message
const skippedReview = new Set(); // group ids skipped in this session
const selectedIds = new Set(); // group ids ticked for bulk Not duplicates
const expandedFillers = new Set(); // filler group ids expanded to show all rows

function readHideBeside() {
  try { return localStorage.getItem(HIDE_BESIDE_KEY) === '1'; } catch { return false; }
}

function writeHideBeside(on) {
  try { localStorage.setItem(HIDE_BESIDE_KEY, on ? '1' : '0'); } catch { /* ignore */ }
}

let hideBeside = readHideBeside();

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') e.className = v;
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.filter((k) => k != null && k !== false));
  return e;
}

async function dupesReq(url, body, method) {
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

function fileBytes(f) {
  if (!f) return 0;
  if (Number.isFinite(Number(f.bytes))) return Number(f.bytes);
  if (Number.isFinite(Number(f.size))) return Number(f.size);
  return 0;
}

function isCertain(g) {
  if (!g) return false;
  if (typeof g.certain === 'boolean') return g.certain;
  return g.tier === 'exact' || g.tier === 'mesh' || g.tier === 'folder' || g.tier === 'pack-folder';
}

function isReviewTier(g) {
  return !!g && (g.tier === 'moved' || g.tier === 'shape');
}

function isSideGroup(g) {
  return !!g && Array.isArray(g.sides) && g.sides.length > 0;
}

function isBesidePack(g) {
  return !!g && g.tier === 'pack-folder' && g.beside === true;
}

function groupLabel(g) {
  return (g && g.label) || DEFAULT_LABELS[g && g.tier] || 'Duplicates';
}

function fmtDateTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const yr = d.getFullYear() !== now.getFullYear() ? ` ${d.getFullYear()}` : '';
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${yr}, ${hh}:${mm}`;
}

function fmtGroupMeta(g) {
  if (isSideGroup(g)) {
    const bytes = Number(g.bytes);
    return Number.isFinite(bytes) && bytes > 0 ? fmtSize(bytes) : '';
  }
  const files = Array.isArray(g.files) ? g.files : [];
  const n = (g.tier === 'filler' && Number.isFinite(Number(g.count))) ? Number(g.count) : files.length;
  const copies = `${n} ${n === 1 ? 'copy' : 'copies'}`;
  const sizes = files.map(fileBytes).filter((b) => Number.isFinite(b) && b >= 0);
  const sameSize = sizes.length > 0 && sizes.every((b) => b === sizes[0]);
  const bytes = Number.isFinite(Number(g.bytes)) ? Number(g.bytes) : (sizes[0] || 0);
  if (sameSize || g.tier === 'exact' || g.tier === 'filler') {
    return `${copies}, ${fmtSize(bytes)} each`;
  }
  return `${copies}, up to ${fmtSize(bytes)}`;
}

function formatOnlyHereItems(onlyHere) {
  const list = (Array.isArray(onlyHere) ? onlyHere : [])
    .map((x) => (typeof x === 'string' ? x : (x && x.path) || ''))
    .filter(Boolean);
  if (!list.length) return '';
  const named = [];
  let pics = 0;
  let vids = 0;
  for (const p of list) {
    const name = baseName(p);
    if (IMG_EXT_RE.test(name)) pics += 1;
    else if (VID_EXT_RE.test(name)) vids += 1;
    else named.push(name);
  }
  const parts = [];
  if (named.length <= 3) {
    parts.push(...named);
  } else {
    parts.push(...named.slice(0, 3), `${named.length - 3} more`);
  }
  if (pics === 1) parts.push('1 picture');
  else if (pics > 1) parts.push(`${pics} pictures`);
  if (vids === 1) parts.push('1 video');
  else if (vids > 1) parts.push(`${vids} videos`);
  return parts.join(', ');
}

function formatOnlyHere(onlyHere, kind) {
  const summary = formatOnlyHereItems(onlyHere);
  if (!summary) return '';
  return `${kind === 'pack' ? 'Only in this pack' : 'Only in this folder'}: ${summary}`;
}

function sideFiles(g, side) {
  if (Array.isArray(side.files) && side.files.length) {
    return side.files.filter((f) => f && f.path);
  }
  const files = Array.isArray(g.files) ? g.files : [];
  if (side.kind === 'pack') {
    const exact = files.find((f) => f && f.path === side.path);
    if (exact) return [exact];
    if (side.path) {
      return [{
        path: side.path,
        bytes: fileBytes(side),
        mtime: side.mtime || null,
        in_pack: false,
        deletable: !!side.deletable,
        why_not: side.why_not || null,
      }];
    }
    return [];
  }
  const otherPaths = new Set(
    (g.sides || []).filter((o) => o && o !== side && o.path).map((o) => o.path)
  );
  return files.filter((f) => {
    if (!f || !f.path || f.in_pack) return false;
    if (otherPaths.has(f.path)) return false;
    return parentOf(f.path) === (side.path || '');
  });
}

function sideDeletableFiles(g, side) {
  if (!side || !side.deletable) return [];
  return sideFiles(g, side).filter((f) => f && f.path && !f.in_pack && f.deletable !== false);
}

function sideTotalBytes(g, side) {
  if (Number.isFinite(Number(side.bytes))) return Number(side.bytes);
  if (Number.isFinite(Number(side.size))) return Number(side.size);
  const files = sideFiles(g, side);
  return files.reduce((sum, f) => sum + fileBytes(f), 0);
}

function recommendedPlan(groups) {
  const seen = new Set();
  const files = [];
  const packOnlyHereNotes = [];
  const folderOnlyHereNotes = [];
  for (const g of groups || []) {
    // kept in a folder that is only read (a backup, a drive that can be away): only one by one, by hand
    if (!isCertain(g) || !g.keep || g.keep_source) continue;
    if (isSideGroup(g)) {
      for (const s of g.sides) {
        if (!s || s.path === g.keep || !s.deletable) continue;
        const sf = sideDeletableFiles(g, s);
        let addedAny = false;
        for (const f of sf) {
          if (!seen.has(f.path)) {
            seen.add(f.path);
            files.push(f);
            addedAny = true;
          }
        }
        if (addedAny && Array.isArray(s.only_here) && s.only_here.length > 0) {
          const note = `${baseName(s.path)}: ${formatOnlyHereItems(s.only_here)}`;
          if (s.kind === 'pack') packOnlyHereNotes.push(note);
          else folderOnlyHereNotes.push(note);
        }
      }
    } else {
      for (const f of g.files || []) {
        if (f && f.path && f.path !== g.keep && f.deletable && !seen.has(f.path)) {
          seen.add(f.path);
          files.push(f);
        }
      }
    }
  }
  return { files, packOnlyHereNotes, folderOnlyHereNotes };
}

function invalidateLibrary(paths = []) {
  state.listStale = true;
  state.recentFiles = null;
  state.catRows = null;
  state.catByPath = new Map();
  state.refsCache.clear();
  for (const p of paths) {
    if (p) forget(p);
  }
}

function stopPoll() {
  clearTimeout(pollTimer);
  pollTimer = 0;
}

function schedulePoll(d) {
  stopPoll();
  if (d && d.state === 'running' && !$('dupes').hidden) {
    pollTimer = setTimeout(() => {
      if (!$('dupes').hidden) load({ quiet: true });
    }, POLL_MS);
  }
}

function stateLineText(d) {
  const st = (d && d.state) || 'never';
  const done = Number(d && d.done) || 0;
  const total = Number(d && d.total) || 0;
  if (st === 'running') {
    return total > 0
      ? `Read ${done.toLocaleString()} of ${total.toLocaleString()} files`
      : 'Looking for duplicates…';
  }
  if (st === 'paused') {
    return total > 0
      ? `Paused · Read ${done.toLocaleString()} of ${total.toLocaleString()} files`
      : 'Paused';
  }
  if (st === 'done') {
    const when = fmtDateTime(d.finished);
    return when ? `Last looked ${when}` : 'Finished';
  }
  if (st === 'failed') {
    return 'Could not finish looking for duplicates';
  }
  return 'Not looked yet';
}

function dotClass(st) {
  if (st === 'running') return 'scanning';
  if (st === 'paused') return 'paused';
  if (st === 'done') return 'idle';
  if (st === 'failed') return 'missing';
  return 'off';
}

async function startAnalyze(btn) {
  if (btn) btn.disabled = true;
  rowErrors.clear();
  skippedReview.clear();
  selectedIds.clear();
  try {
    await dupesReq('/api/dupes/analyze', {});
    await load({ quiet: true });
  } catch (e) {
    if (e.status === 409) {
      toast(e.message, 5000);
      await load({ quiet: true });
    } else {
      toast(e.message, 6000);
      if (btn) btn.disabled = false;
    }
  }
}

async function pauseAnalyze(btn) {
  if (btn) btn.disabled = true;
  try {
    await dupesReq('/api/dupes/pause', {});
    await load({ quiet: true });
  } catch (e) {
    toast(e.message, 6000);
    if (btn) btn.disabled = false;
  }
}

async function resumeAnalyze(btn) {
  if (btn) btn.disabled = true;
  rowErrors.clear();
  try {
    await dupesReq('/api/dupes/resume', {});
    await load({ quiet: true });
  } catch (e) {
    toast(e.message, 6000);
    if (btn) btn.disabled = false;
  }
}

async function dismissGroups(ids, btn) {
  const list = [...new Set((ids || []).filter(Boolean))];
  if (!list.length) return;
  if (btn) btn.disabled = true;
  try {
    await dupesReq('/api/dupes/dismiss', { ids: list });
    for (const id of list) {
      selectedIds.delete(id);
      skippedReview.delete(id);
    }
    await load({ quiet: true });
    const msg = list.length === 1
      ? 'Marked as not duplicates.'
      : `Marked ${list.length} groups as not duplicates.`;
    toastAction(msg, 'Undo', async () => {
      try {
        await dupesReq('/api/dupes/undismiss', { ids: list });
        await load({ quiet: true });
        toast(list.length === 1 ? 'Group shown again.' : `${list.length} groups shown again.`);
      } catch (e) {
        toast(e.message, 6000);
      }
    }, 8000);
  } catch (e) {
    toast(e.message, 6000);
    if (btn) btn.disabled = false;
  }
}

async function trashBatch(files, { labelForToast, btn } = {}) {
  if (!files.length) return false;
  const origText = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Moving…';
  }
  const moved = [];
  let otherErr = null;
  for (const f of files) {
    try {
      const r = await dupesReq('/api/delete', { path: f.path, mtime: f.mtime });
      rowErrors.delete(f.path);
      moved.push({ trash: r.trash, was: r.was, path: f.path, bytes: fileBytes(f) });
    } catch (e) {
      if (e.status === 409 && e.code === 'changed') {
        rowErrors.set(f.path, e.message);
      } else if (!otherErr) {
        otherErr = e.message;
      }
    }
  }
  if (moved.length) invalidateLibrary(moved.map((m) => m.path));
  await load({ quiet: true });
  if (moved.length) {
    const movedBytes = moved.reduce((sum, m) => sum + m.bytes, 0);
    const label = typeof labelForToast === 'function'
      ? labelForToast(moved, movedBytes)
      : `Moved ${moved.length} ${moved.length === 1 ? 'file' : 'files'} (${fmtSize(movedBytes)}) to the trash.`;
    toastAction(label, 'Undo', async () => {
      let restored = 0;
      let undoErr = null;
      for (const m of [...moved].reverse()) {
        try {
          await dupesReq('/api/delete', { undo: true, trash: m.trash, was: m.was });
          restored += 1;
        } catch (e) {
          if (!undoErr) undoErr = e.message;
        }
      }
      invalidateLibrary();
      await load({ quiet: true });
      if (undoErr) toast(undoErr, 6000);
      else toast(restored === 1 ? 'File put back.' : `Put ${restored} files back.`);
    }, 10000);
    return true;
  }
  if (otherErr) toast(otherErr, 6000);
  if (btn && btn.isConnected) {
    btn.disabled = false;
    btn.textContent = origText;
  }
  return false;
}

async function trashOne(file, btn) {
  if (btn) btn.disabled = true;
  rowErrors.delete(file.path);
  await trashBatch([file], {
    btn,
    labelForToast: () => `Moved ${baseName(file.path)} to the trash.`,
  });
}

async function keepOneInReview(group, keepFile, btn) {
  if (bulkBusy) return;
  const others = (group.files || []).filter((f) => f && f.path && f.path !== keepFile.path && f.deletable);
  if (!others.length) return;
  if (others.length > 1) {
    const totalBytes = others.reduce((sum, f) => sum + fileBytes(f), 0);
    const ok = await sure({
      title: `Keep ${baseName(keepFile.path)}?`,
      text: `Move the other ${others.length} copies (${fmtSize(totalBytes)}) to the trash? You can undo this for 30 days.`,
      ok: 'Move to trash',
      danger: true,
    });
    if (!ok) return;
  }
  bulkBusy = true;
  try {
    await trashBatch(others, {
      btn,
      labelForToast: (moved) => (moved.length === 1
        ? `Kept ${baseName(keepFile.path)}, moved ${baseName(moved[0].path)} to the trash.`
        : `Kept ${baseName(keepFile.path)}, moved ${moved.length} copies to the trash.`),
    });
  } finally {
    bulkBusy = false;
  }
}

async function trashSide(group, side, btn) {
  if (bulkBusy) return;
  const files = sideDeletableFiles(group, side);
  if (!files.length) return;
  const totalBytes = files.reduce((sum, f) => sum + fileBytes(f), 0);
  const isPack = side.kind === 'pack';
  const bits = [];
  if (isPack) {
    bits.push(`Move the pack ${baseName(side.path)} (${fmtSize(totalBytes)}) to the trash?`);
  } else {
    const n = files.length;
    bits.push(`Move ${n} ${n === 1 ? 'model file' : 'model files'} (${fmtSize(totalBytes)}) from ${side.path} to the trash?`);
  }
  if (side.loses) {
    bits.push(`Deleting this loses: ${side.loses}.`);
  }
  if (Array.isArray(side.only_here) && side.only_here.length > 0) {
    const extra = formatOnlyHere(side.only_here, side.kind);
    bits.push(isPack
      ? `${extra} — those files are not in the other copy and will go to the trash with the pack.`
      : `${extra} — those extra files are not in the other copy and will be left in the folder.`);
  }
  bits.push('You can undo this for 30 days.');

  const ok = await sure({
    title: isPack ? 'Move pack to trash?' : 'Move folder models to trash?',
    text: bits.join(' '),
    ok: 'Move to trash',
    danger: true,
  });
  if (!ok) return;

  bulkBusy = true;
  try {
    await trashBatch(files, {
      btn,
      labelForToast: (moved, movedBytes) => (isPack
        ? `Moved ${baseName(side.path)} to the trash.`
        : `Moved ${moved.length} ${moved.length === 1 ? 'model file' : 'model files'} (${fmtSize(movedBytes)}) from ${baseName(side.path)} to the trash.`),
    });
  } finally {
    bulkBusy = false;
  }
}

async function keepRecommended(plan, btn) {
  const toTrash = plan.files;
  if (bulkBusy || !toTrash.length) return;
  const n = toTrash.length;
  const totalBytes = toTrash.reduce((sum, f) => sum + fileBytes(f), 0);
  const bits = [
    `Move ${n} ${n === 1 ? 'file' : 'files'} (${fmtSize(totalBytes)}) to the trash?`,
  ];
  if (plan.packOnlyHereNotes.length > 0) {
    bits.push(`Some packs also contain extra files not in the kept copy (${plan.packOnlyHereNotes.slice(0, 3).join('; ')}) — those will go to the trash with the pack.`);
  }
  if (plan.folderOnlyHereNotes.length > 0) {
    bits.push(`Only the duplicate model files are moved from folders; extra files (${plan.folderOnlyHereNotes.slice(0, 3).join('; ')}) will be left in place.`);
  }
  bits.push('You can undo this for 30 days.');
  const ok = await sure({
    title: 'Keep recommended?',
    text: bits.join(' '),
    ok: 'Move to trash',
    danger: true,
  });
  if (!ok) return;

  bulkBusy = true;
  try {
    await trashBatch(toTrash, { btn });
  } finally {
    bulkBusy = false;
  }
}

function renderTop(d) {
  const st = (d && d.state) || 'never';
  const done = Number(d && d.done) || 0;
  const total = Number(d && d.total) || 0;

  const statusLine = el('div', { class: 'dup-state', role: 'status' },
    el('i', { class: 'sc-dot ' + dotClass(st), 'aria-hidden': 'true' }),
    el('span', {}, stateLineText(d)));

  let bar = null;
  if (st === 'running' || (st === 'paused' && total > 0)) {
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    const fill = el('i', { class: total === 0 && st === 'running' ? 'indet' : '' });
    if (total > 0) fill.style.width = `${pct}%`;
    bar = el('div', {
      class: 'dup-bar',
      role: 'progressbar',
      'aria-valuemin': '0',
      'aria-valuemax': String(total || 100),
      'aria-valuenow': String(done),
    }, fill);
  }

  const msg = d && d.message
    ? el('p', { class: 'dup-msg' + (st === 'failed' ? ' err' : ''), role: st === 'failed' ? 'alert' : 'status' }, d.message)
    : null;

  const acts = [];
  if (st === 'running') {
    const pauseBtn = el('button', { type: 'button', class: 'mini', textContent: 'Pause' });
    pauseBtn.onclick = () => pauseAnalyze(pauseBtn);
    acts.push(pauseBtn);
  } else if (st === 'paused') {
    const resumeBtn = el('button', { type: 'button', class: 'mini sendb', textContent: 'Resume' });
    resumeBtn.onclick = () => resumeAnalyze(resumeBtn);
    acts.push(resumeBtn);
  } else {
    const hasRun = st === 'done' || st === 'failed' || !!(d && d.finished);
    const runBtn = el('button', {
      type: 'button',
      class: 'mini sendb',
      textContent: hasRun ? 'Analyze again' : 'Analyze',
    });
    runBtn.onclick = () => startAnalyze(runBtn);
    acts.push(runBtn);
  }

  return el('section', { class: 'dup-top' },
    el('div', { class: 'dup-top-main' },
      el('div', { class: 'dup-top-info' }, statusLine, bar, msg),
      el('div', { class: 'dup-top-acts' }, ...acts)));
}

function renderThumb(path, mtime, cls = 'dup-thumb', iconSize = 22) {
  const thumbWrap = el('a', {
    class: cls,
    href: viewHash(path),
    'aria-label': `Open ${baseName(path)}`,
  });
  const img = el('img', {
    src: thumbUrl(path, mtime || ''),
    alt: '',
    loading: 'lazy',
  });
  img.onerror = () => {
    thumbWrap.innerHTML = '';
    thumbWrap.classList.add('fallback');
    thumbWrap.append(svgIcon('model', iconSize));
  };
  thumbWrap.append(img);
  return thumbWrap;
}

function renderNeedsReview(reviewGroups) {
  if (!reviewGroups.length) return null;
  const remaining = reviewGroups.filter((g) => !skippedReview.has(g.id));
  const skippedCount = reviewGroups.length - remaining.length;

  const head = el('div', { class: 'dup-sec-head' },
    el('div', { class: 'dup-sec-title' },
      el('h3', {}, 'Needs review'),
      el('span', { class: 'dup-sec-count' },
        remaining.length > 0
          ? `1 of ${remaining.length}${skippedCount > 0 ? ` · ${skippedCount} skipped` : ''}`
          : `${skippedCount} skipped`)),
    el('p', { class: 'dup-sec-sub' },
      'These look similar but are not exact copies. Pick which one to keep, or skip for later.'));

  if (!remaining.length) {
    const resetBtn = el('button', { type: 'button', class: 'mini', textContent: 'Review skipped again' });
    resetBtn.onclick = () => {
      skippedReview.clear();
      if (latest) render(latest);
    };
    return el('section', { class: 'dup-review-sec', 'aria-label': 'Needs review' },
      head,
      el('div', { class: 'dup-review-done' },
        el('span', {}, `All ${skippedCount} skipped for now.`),
        resetBtn));
  }

  const g = remaining[0];
  const files = Array.isArray(g.files) ? g.files : [];
  const cardHead = el('div', { class: 'dup-card-head' },
    el('div', { class: 'dup-card-title' },
      el('b', { class: 'dup-label' }, groupLabel(g)),
      g.how ? el('span', { class: 'dup-how-pill' }, g.how) : null));

  const copies = el('div', { class: 'dup-compare' }, ...files.map((f) => {
    const folder = parentOf(f.path);
    const metaBits = [fmtSize(fileBytes(f)), fmtDateTime(f.mtime)].filter(Boolean);
    const errMsg = rowErrors.get(f.path);
    const others = files.filter((x) => x && x.path !== f.path);
    const deletableOthers = others.filter((x) => x.deletable);

    let act;
    if (deletableOthers.length > 0) {
      const keepBtn = el('button', {
        type: 'button',
        class: 'mini sendb dup-keepthis',
        textContent: 'Keep this one',
        disabled: bulkBusy,
      });
      keepBtn.onclick = () => keepOneInReview(g, f, keepBtn);
      act = keepBtn;
    } else {
      const reason = (others[0] && others[0].why_not) || 'The other copy cannot be moved to the trash';
      act = el('span', { class: 'dup-whynot' }, reason);
    }

    return el('div', { class: 'dup-copy', 'data-path': f.path },
      renderThumb(f.path, f.mtime, 'dup-copy-thumb', 32),
      el('div', { class: 'dup-copy-body' },
        el('a', { class: 'dup-copy-name', href: viewHash(f.path) }, baseName(f.path)),
        el('div', { class: 'dup-copy-folder' }, folder || 'Library'),
        el('div', { class: 'dup-meta' }, metaBits.join(' · ')),
        errMsg ? el('p', { class: 'dup-row-err', role: 'alert' }, errMsg) : null),
      el('div', { class: 'dup-copy-act' }, act));
  }));

  const notDupBtn = el('button', {
    type: 'button',
    class: 'mini dup-dismiss',
    textContent: 'Not duplicates',
  });
  notDupBtn.onclick = () => dismissGroups([g.id], notDupBtn);

  const skipBtn = el('button', {
    type: 'button',
    class: 'mini dup-skip',
    textContent: 'Skip',
  });
  skipBtn.onclick = () => {
    skippedReview.add(g.id);
    if (latest) render(latest);
  };

  // The oldest is taken for the original; the toast's Undo and "Made from..." put a wrong guess right.
  const [first, ...rest] = [...files].sort((a, b) => String(a.mtime).localeCompare(String(b.mtime), undefined, { numeric: true })
    || a.path.length - b.path.length);
  const linkBtn = el('button', { type: 'button', class: 'mini dup-link', textContent: 'Link as versions' });
  linkBtn.onclick = async () => {
    linkBtn.disabled = true;
    const done = await changeVersions({ paths: rest.map((f) => f.path), of: first.path },
      `Linked: the newer one is made from ${baseName(first.path)}.`);
    if (!done) { linkBtn.disabled = false; return; }
    skippedReview.add(g.id);
    if (latest) render(latest);
  };

  const foot = el('div', { class: 'dup-review-foot' }, rest.length ? linkBtn : null, notDupBtn, skipBtn);

  return el('section', { class: 'dup-review-sec', 'aria-label': 'Needs review' },
    head,
    el('article', { class: 'dup-card dup-review-card', 'data-group-id': g.id || '' },
      cardHead,
      copies,
      foot));
}

function renderCardHead(g, onSelectChange) {
  const pick = el('input', {
    type: 'checkbox',
    class: 'dup-pick',
    checked: selectedIds.has(g.id),
    'aria-label': `Select ${groupLabel(g)}`,
  });
  pick.onchange = () => {
    if (pick.checked) selectedIds.add(g.id);
    else selectedIds.delete(g.id);
    if (onSelectChange) onSelectChange();
  };

  const dismissBtn = el('button', {
    type: 'button',
    class: 'mini dup-dismiss',
    textContent: 'Not duplicates',
  });
  dismissBtn.onclick = () => dismissGroups([g.id], dismissBtn);

  const meta = fmtGroupMeta(g);
  return el('div', { class: 'dup-card-head' },
    el('div', { class: 'dup-card-title' },
      pick,
      el('b', { class: 'dup-label' }, groupLabel(g)),
      meta ? el('span', { class: 'dup-meta-head' }, meta) : null),
    dismissBtn);
}

function renderSideCard(g, onSelectChange) {
  const certain = isCertain(g);
  const head = renderCardHead(g, onSelectChange);
  const whyNone = (!g.keep && g.why && g.tier !== 'overlap')
    ? el('p', { class: 'dup-group-why' }, g.why)
    : null;

  const sidesWrap = el('div', { class: 'dup-sides' }, ...(g.sides || []).map((s) => {
    const isKeep = certain && !!g.keep && g.keep === s.path;
    const isPack = s.kind === 'pack';
    const models = Number(s.models) || 0;
    const totalBytes = sideTotalBytes(g, s);
    const metaBits = [`${models} ${models === 1 ? 'model' : 'models'}`];
    if (totalBytes > 0) metaBits.push(fmtSize(totalBytes));

    const onlyHereText = formatOnlyHere(s.only_here, s.kind);
    const losesText = s.loses
      ? (/^(deleting|loses)\b/i.test(String(s.loses).trim()) ? String(s.loses).trim() : `Deleting this loses: ${s.loses}`)
      : '';
    const sideErrs = sideFiles(g, s).map((f) => rowErrors.get(f.path)).filter(Boolean);
    const deletableFiles = sideDeletableFiles(g, s);

    let act;
    if (isKeep) {
      act = el('div', { class: 'dup-keep dup-keep-side' },
        el('span', { class: 'dup-keep-badge' }, 'Keep'),
        g.why ? el('small', { class: 'dup-keep-why' }, g.why) : null);
    } else if (s.deletable && deletableFiles.length > 0) {
      const trashBtn = el('button', {
        type: 'button',
        class: 'mini danger-btn dup-trash-side',
        textContent: isPack ? 'Move pack to trash' : 'Move models to trash',
        disabled: bulkBusy,
      });
      trashBtn.onclick = () => trashSide(g, s, trashBtn);
      act = trashBtn;
    } else {
      act = el('span', { class: 'dup-whynot' }, s.why_not || 'Cannot be moved to the trash');
    }

    return el('div', { class: 'dup-side' + (isKeep ? ' is-keep' : ''), 'data-side-path': s.path || '' },
      el('div', { class: 'dup-side-head' },
        el('span', { class: 'dup-kind-badge' },
          svgIcon(isPack ? 'pack' : 'folder', 14),
          el('span', {}, isPack ? 'Pack' : 'Folder')),
        el('a', { class: 'dup-path', href: dirHash(s.path || '') }, s.path || '')),
      el('div', { class: 'dup-meta' }, metaBits.join(' · ')),
      onlyHereText ? el('p', { class: 'dup-only-here' }, onlyHereText) : null,
      losesText ? el('p', { class: 'dup-loses' }, losesText) : null,
      ...sideErrs.map((msg) => el('p', { class: 'dup-row-err', role: 'alert' }, msg)),
      el('div', { class: 'dup-side-act' }, act));
  }));

  return el('article', {
    class: 'dup-card dup-side-card',
    'data-group-id': g.id || '',
    'data-tier': g.tier || '',
  }, head, whyNone, sidesWrap);
}

function renderFileRow(g, f) {
  const certain = isCertain(g);
  const isKeep = certain && !!g.keep && g.keep === f.path;
  const metaBits = [fmtSize(fileBytes(f)), fmtDateTime(f.mtime)].filter(Boolean);
  const errMsg = rowErrors.get(f.path);
  const info = el('div', { class: 'dup-info' },
    el('a', { class: 'dup-path', href: viewHash(f.path) }, f.path),
    el('div', { class: 'dup-meta' }, metaBits.join(' · ')),
    errMsg ? el('p', { class: 'dup-row-err', role: 'alert' }, errMsg) : null);

  let act;
  if (isKeep) {
    act = el('div', { class: 'dup-keep' },
      el('span', { class: 'dup-keep-badge' }, 'Keep'),
      g.why ? el('small', { class: 'dup-keep-why' }, g.why) : null);
  } else if (f.deletable) {
    const trashBtn = el('button', {
      type: 'button',
      class: 'mini danger-btn dup-trash',
      textContent: 'Move to trash',
    });
    trashBtn.onclick = () => trashOne(f, trashBtn);
    act = trashBtn;
  } else {
    act = el('span', { class: 'dup-whynot' }, f.why_not || 'Cannot be moved to the trash');
  }

  return el('div', { class: 'dup-row' + (isKeep ? ' is-keep' : '') },
    renderThumb(f.path, f.mtime),
    info,
    el('div', { class: 'dup-act' }, act));
}

function renderGroupCard(g, onSelectChange) {
  if (isSideGroup(g)) return renderSideCard(g, onSelectChange);

  const head = renderCardHead(g, onSelectChange);
  const whyNone = (!g.keep || !isCertain(g)) && g.why
    ? el('p', { class: 'dup-group-why' }, g.why)
    : null;

  const allFiles = Array.isArray(g.files) ? g.files : [];
  const isFillerCollapsed = g.tier === 'filler' && allFiles.length > 6 && !expandedFillers.has(g.id);
  const shownFiles = isFillerCollapsed ? allFiles.slice(0, 5) : allFiles;

  const files = el('div', { class: 'dup-files' },
    ...shownFiles.map((f) => renderFileRow(g, f)));

  let moreBtn = null;
  if (g.tier === 'filler' && allFiles.length > 6) {
    const toggle = el('button', {
      type: 'button',
      class: 'mini dup-more-btn',
      textContent: isFillerCollapsed ? `Show all ${allFiles.length} copies` : 'Show fewer',
    });
    toggle.onclick = () => {
      if (expandedFillers.has(g.id)) expandedFillers.delete(g.id);
      else expandedFillers.add(g.id);
      if (latest) render(latest);
    };
    moreBtn = el('div', { class: 'dup-more-wrap' }, toggle);
  }

  return el('article', {
    class: 'dup-card',
    'data-group-id': g.id || '',
    'data-tier': g.tier || '',
  }, head, whyNone, files, moreBtn);
}

function renderToolbar({ besideCount, hiddenBeside }) {
  const bar = el('div', { class: 'dup-toolbar' });

  if (besideCount > 0 || hideBeside) {
    const cb = el('input', {
      type: 'checkbox',
      class: 'dup-hide-cb',
      checked: hideBeside,
    });
    cb.onchange = () => {
      hideBeside = cb.checked;
      writeHideBeside(hideBeside);
      if (latest) render(latest);
    };
    const countText = hideBeside && hiddenBeside > 0
      ? `${hiddenBeside} hidden`
      : (besideCount > 0 ? `${besideCount}` : '');
    const hideLabel = el('label', { class: 'dup-hide-toggle' },
      cb,
      el('span', {}, 'Hide packs beside their own folder'),
      countText ? el('span', { class: 'dup-hide-count' }, countText) : null);
    bar.append(hideLabel);
  }

  const bulkWrap = el('div', { class: 'dup-bulk', hidden: selectedIds.size === 0 });
  const bulkCount = el('span', { class: 'dup-bulk-count' });
  const bulkBtn = el('button', {
    type: 'button',
    class: 'mini sendb dup-bulk-dismiss',
    textContent: 'Not duplicates',
  });
  bulkBtn.onclick = () => dismissGroups([...selectedIds], bulkBtn);
  const clearBtn = el('button', {
    type: 'button',
    class: 'mini dup-bulk-clear',
    textContent: 'Clear',
  });
  clearBtn.onclick = () => {
    selectedIds.clear();
    if (latest) render(latest);
  };
  bulkWrap.append(bulkCount, bulkBtn, clearBtn);
  bar.append(bulkWrap);

  const hasControls = besideCount > 0 || hideBeside;
  function syncBulk() {
    const n = selectedIds.size;
    bulkWrap.hidden = n === 0;
    bar.hidden = !hasControls && n === 0;
    bulkCount.textContent = `${n} selected`;
    bulkBtn.textContent = n > 0 ? `Not duplicates (${n})` : 'Not duplicates';
  }
  syncBulk();

  return { bar, syncBulk, hasControls };
}

function render(d) {
  latest = d;
  const body = $('dupesBody');
  if (!body) return;
  body.innerHTML = '';

  const groups = Array.isArray(d.groups) ? d.groups : [];
  // Drop stale per-row errors, skipped review ids and selections for groups no longer listed.
  const listedPaths = new Set();
  const listedIds = new Set();
  for (const g of groups) {
    if (g && g.id) listedIds.add(g.id);
    for (const f of g.files || []) if (f && f.path) listedPaths.add(f.path);
    for (const s of g.sides || []) {
      if (s && s.path) listedPaths.add(s.path);
      for (const f of s.files || []) if (f && f.path) listedPaths.add(f.path);
    }
  }
  for (const p of [...rowErrors.keys()]) if (!listedPaths.has(p)) rowErrors.delete(p);
  for (const id of [...skippedReview]) if (!listedIds.has(id)) skippedReview.delete(id);

  body.append(renderTop(d));

  const reviewGroups = groups.filter(isReviewTier);
  const mainGroups = groups.filter((g) => !isReviewTier(g));
  const besideCount = mainGroups.filter(isBesidePack).length;
  const visibleMain = hideBeside ? mainGroups.filter((g) => !isBesidePack(g)) : mainGroups;
  const hiddenBeside = mainGroups.length - visibleMain.length;

  const visibleMainIds = new Set(visibleMain.map((g) => g.id).filter(Boolean));
  for (const id of [...selectedIds]) if (!visibleMainIds.has(id)) selectedIds.delete(id);

  const plan = recommendedPlan(visibleMain);
  const byHand = visibleMain.some((g) => isCertain(g) && g.keep_source);
  if (plan.files.length > 0) {
    const totalBytes = plan.files.reduce((sum, f) => sum + fileBytes(f), 0);
    const keepBtn = el('button', {
      type: 'button',
      class: 'mini sendb dup-keepall-btn',
      textContent: 'Keep recommended',
      disabled: bulkBusy,
    });
    keepBtn.onclick = () => keepRecommended(plan, keepBtn);
    body.append(el('div', { class: 'dup-keepall' },
      el('div', { class: 'dup-keepall-text' },
        el('b', {}, `${plan.files.length} extra ${plan.files.length === 1 ? 'copy' : 'copies'} (${fmtSize(totalBytes)})`),
        el('small', {}, 'Moves the extra copies from clear matches to the trash and keeps the suggested one in each group.'
          + (byHand ? ' Where the suggested copy is in a folder that is only read, you decide one by one.' : ''))),
      keepBtn));
  }

  const reviewSection = renderNeedsReview(reviewGroups);
  if (reviewSection) body.append(reviewSection);

  if (mainGroups.length > 0) {
    const { bar, syncBulk } = renderToolbar({ besideCount, hiddenBeside });
    body.append(bar);
    if (visibleMain.length > 0) {
      const list = el('div', { class: 'dup-list' }, ...visibleMain.map((g) => renderGroupCard(g, syncBulk)));
      body.append(list);
    } else if (hiddenBeside > 0) {
      body.append(el('p', { class: 'dup-foot' },
        `All ${hiddenBeside} ${hiddenBeside === 1 ? 'group is' : 'groups are'} hidden by the switch above.`));
    }
  } else if (groups.length === 0 && d.state === 'done') {
    const dismissed = Number(d.dismissed) || 0;
    body.append(emptyState({
      icon: 'check',
      title: 'No duplicates found',
      text: dismissed > 0
        ? `Nothing left to review (${dismissed} ${dismissed === 1 ? 'group' : 'groups'} marked as not duplicates).`
        : 'Every model in your library looks unique.',
    }));
  } else if (groups.length === 0 && d.state === 'never') {
    body.append(emptyState({
      icon: 'model',
      title: 'Find duplicate models',
      text: 'Analyze checks your library and any extra folders for exact copies, the same shape saved differently, similar shapes, and duplicate folders or packs. Nothing is moved or deleted until you ask.',
    }));
  }

  const dismissed = Number(d.dismissed) || 0;
  if (groups.length > 0 && dismissed > 0) {
    body.append(el('p', { class: 'dup-foot' },
      `${dismissed} ${dismissed === 1 ? 'group' : 'groups'} marked as not duplicates.`));
  }

  const skipped = Array.isArray(d.skipped) ? d.skipped : [];
  if (skipped.length > 0) {
    const det = el('details', { class: 'dup-skipped' },
      el('summary', {}, `${skipped.length} ${skipped.length === 1 ? 'file' : 'files'} could not be read`),
      el('ul', {}, ...skipped.map((s) => el('li', {},
        el('code', {}, s.path || s.file || ''),
        s.reason ? ` — ${s.reason}` : ''))));
    body.append(det);
  }

  schedulePoll(d);
}

async function load({ quiet = false } = {}) {
  const body = $('dupesBody');
  if (!body) return;
  if (!quiet && !latest) {
    body.innerHTML = '';
    body.append(el('p', { class: 'sline' }, 'Loading…'));
  }
  try {
    const d = await dupesReq('/api/dupes');
    if ($('dupes').hidden) return;
    render(d);
  } catch (e) {
    if ($('dupes').hidden) return;
    stopPoll();
    body.innerHTML = '';
    body.append(errorState('Could not load duplicates: ' + e.message, () => load()));
  }
}

export async function openDuplicates() {
  $('dupes').hidden = false;
  await load();
}

export function initDuplicates() {
  $('dupesClose').onclick = () => {
    stopPoll();
    back('#s');
  };
}
