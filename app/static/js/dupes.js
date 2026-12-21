// Duplicates sheet (#dupes): find exact copies and identical-mesh models in the main library,
// pause/resume analysis, mark groups as not duplicates, move extra copies to the trash, and undo.

import { $, baseName, viewHash, thumbUrl, fmtSize } from './utils.js';
import { state, back, forget } from './api.js';
import { sure, toast, toastAction, svgIcon, emptyState, errorState } from './ui.js';

const POLL_MS = 900;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

let latest = null;
let pollTimer = 0;
let bulkBusy = false;
const rowErrors = new Map(); // path -> plain-text 409 changed message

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
  const files = Array.isArray(g.files) ? g.files : [];
  const n = files.length;
  const copies = `${n} ${n === 1 ? 'copy' : 'copies'}`;
  const sizes = files.map((f) => Number(f.bytes)).filter((b) => Number.isFinite(b) && b >= 0);
  const sameSize = sizes.length > 0 && sizes.every((b) => b === sizes[0]);
  const bytes = Number.isFinite(Number(g.bytes)) ? Number(g.bytes) : (sizes[0] || 0);
  if (sameSize || g.tier === 'exact') {
    return `${copies}, ${fmtSize(bytes)} each`;
  }
  return `${copies}, up to ${fmtSize(bytes)}`;
}

function recommendedDeletes(groups) {
  const out = [];
  for (const g of groups || []) {
    // a folder or pack card keeps a whole side, not one of its files: never fold it into this list
    if (!g || !g.keep || g.sides) continue;
    for (const f of g.files || []) {
      if (f && f.path && f.path !== g.keep && f.deletable) out.push(f);
    }
  }
  return out;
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

async function dismissGroup(group, btn) {
  if (btn) btn.disabled = true;
  try {
    await dupesReq('/api/dupes/dismiss', { ids: [group.id] });
    await load({ quiet: true });
    toastAction('Marked as not duplicates.', 'Undo', async () => {
      try {
        await dupesReq('/api/dupes/undismiss', { ids: [group.id] });
        await load({ quiet: true });
        toast('Group shown again.');
      } catch (e) {
        toast(e.message, 6000);
      }
    }, 8000);
  } catch (e) {
    toast(e.message, 6000);
    if (btn) btn.disabled = false;
  }
}

async function trashOne(file, btn) {
  if (btn) btn.disabled = true;
  rowErrors.delete(file.path);
  try {
    const r = await dupesReq('/api/delete', { path: file.path, mtime: file.mtime });
    invalidateLibrary([file.path]);
    await load({ quiet: true });
    toastAction(`Moved ${baseName(file.path)} to the trash.`, 'Undo', async () => {
      try {
        await dupesReq('/api/delete', { undo: true, trash: r.trash, was: r.was });
        invalidateLibrary();
        await load({ quiet: true });
        toast('File put back.');
      } catch (e) {
        toast(e.message, 6000);
      }
    }, 10000);
  } catch (e) {
    if (e.status === 409 && e.code === 'changed') {
      rowErrors.set(file.path, e.message);
      if (latest) render(latest);
      return;
    }
    toast(e.message, 6000);
    if (btn) btn.disabled = false;
  }
}

async function keepRecommended(toTrash, btn) {
  if (bulkBusy || !toTrash.length) return;
  const n = toTrash.length;
  const totalBytes = toTrash.reduce((sum, f) => sum + (Number(f.bytes) || 0), 0);
  const ok = await sure({
    title: 'Keep recommended?',
    text: `Move ${n} ${n === 1 ? 'file' : 'files'} (${fmtSize(totalBytes)}) to the trash? You can undo this for 30 days.`,
    ok: 'Move to trash',
    danger: true,
  });
  if (!ok) return;

  bulkBusy = true;
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Moving…';
  }
  const moved = [];
  let otherErr = null;
  try {
    for (const f of toTrash) {
      try {
        const r = await dupesReq('/api/delete', { path: f.path, mtime: f.mtime });
        rowErrors.delete(f.path);
        moved.push({ trash: r.trash, was: r.was, path: f.path, bytes: Number(f.bytes) || 0 });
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
      const label = `Moved ${moved.length} ${moved.length === 1 ? 'file' : 'files'} (${fmtSize(movedBytes)}) to the trash.`;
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
        else toast(`Put ${restored} ${restored === 1 ? 'file' : 'files'} back.`);
      }, 10000);
    } else if (otherErr) {
      toast(otherErr, 6000);
    }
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

function renderFileRow(g, f) {
  const thumbWrap = el('a', {
    class: 'dup-thumb',
    href: viewHash(f.path),
    'aria-label': `Open ${baseName(f.path)}`,
  });
  const img = el('img', {
    src: thumbUrl(f.path, f.mtime || ''),
    alt: '',
    loading: 'lazy',
  });
  img.onerror = () => {
    thumbWrap.innerHTML = '';
    thumbWrap.classList.add('fallback');
    thumbWrap.append(svgIcon('model', 22));
  };
  thumbWrap.append(img);

  const metaBits = [fmtSize(f.bytes), fmtDateTime(f.mtime)].filter(Boolean);
  const errMsg = rowErrors.get(f.path);
  const info = el('div', { class: 'dup-info' },
    el('a', { class: 'dup-path', href: viewHash(f.path) }, f.path),
    el('div', { class: 'dup-meta' }, metaBits.join(' · ')),
    errMsg ? el('p', { class: 'dup-row-err', role: 'alert' }, errMsg) : null);

  let act;
  if (g.keep && g.keep === f.path) {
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

  return el('div', { class: 'dup-row' + (g.keep === f.path ? ' is-keep' : '') },
    thumbWrap,
    info,
    el('div', { class: 'dup-act' }, act));
}

function renderGroupCard(g) {
  const dismissBtn = el('button', {
    type: 'button',
    class: 'mini dup-dismiss',
    textContent: 'Not duplicates',
  });
  dismissBtn.onclick = () => dismissGroup(g, dismissBtn);

  const head = el('div', { class: 'dup-card-head' },
    el('div', { class: 'dup-card-title' },
      el('b', { class: 'dup-label' }, g.label || (g.tier === 'mesh' ? 'Same model, another file' : 'Exact copies')),
      el('span', { class: 'dup-meta-head' }, fmtGroupMeta(g))),
    dismissBtn);

  const whyNone = !g.keep && g.why
    ? el('p', { class: 'dup-group-why' }, g.why)
    : null;

  const files = el('div', { class: 'dup-files' },
    ...(g.files || []).map((f) => renderFileRow(g, f)));

  return el('article', { class: 'dup-card', 'data-group-id': g.id || '' }, head, whyNone, files);
}

function render(d) {
  latest = d;
  const body = $('dupesBody');
  if (!body) return;
  body.innerHTML = '';

  const groups = Array.isArray(d.groups) ? d.groups : [];
  // Drop stale per-row errors for files no longer listed.
  const listed = new Set();
  for (const g of groups) {
    for (const f of g.files || []) listed.add(f.path);
  }
  for (const p of [...rowErrors.keys()]) {
    if (!listed.has(p)) rowErrors.delete(p);
  }

  body.append(renderTop(d));

  const toTrash = recommendedDeletes(groups);
  if (toTrash.length > 0) {
    const totalBytes = toTrash.reduce((sum, f) => sum + (Number(f.bytes) || 0), 0);
    const keepBtn = el('button', {
      type: 'button',
      class: 'mini sendb dup-keepall-btn',
      textContent: 'Keep recommended',
      disabled: bulkBusy,
    });
    keepBtn.onclick = () => keepRecommended(toTrash, keepBtn);
    body.append(el('div', { class: 'dup-keepall' },
      el('div', { class: 'dup-keepall-text' },
        el('b', {}, `${toTrash.length} extra ${toTrash.length === 1 ? 'copy' : 'copies'} (${fmtSize(totalBytes)})`),
        el('small', {}, 'Moves the extra copies to the trash and keeps the suggested one in each group.')),
      keepBtn));
  }

  if (groups.length > 0) {
    const list = el('div', { class: 'dup-list' }, ...groups.map(renderGroupCard));
    body.append(list);
  } else if (d.state === 'done') {
    const dismissed = Number(d.dismissed) || 0;
    body.append(emptyState({
      icon: 'check',
      title: 'No duplicates found',
      text: dismissed > 0
        ? `Nothing left to review (${dismissed} ${dismissed === 1 ? 'group' : 'groups'} marked as not duplicates).`
        : 'Every model in the main library looks unique.',
    }));
  } else if (d.state === 'never') {
    body.append(emptyState({
      icon: 'model',
      title: 'Find duplicate models',
      text: 'Analyze checks the main library for exact copies and the same model saved as another file. Nothing is moved or deleted until you ask.',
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
