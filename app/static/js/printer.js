// The printer page, its status strip and the camera (read-only).

import { $, baseName, stem, fmtMin, isTyping, busyPrinter, stripText, hasPrinter } from './utils.js';
import { state, hooks, loadQueue, nowPrintingId, back, request, mark, paintStale, seen } from './api.js';
import { svgIcon, emptyState, skeletonRows, applyBadges, qBadge, badgeState } from './ui.js';
import { printPhotos } from './queue.js';
import { loadTimelapses, timelapsePanel } from './timelapse.js';
import { careLine, carePanel, loadCare } from './care.js';
import { noticeRelease } from './release.js';
import { whenText } from './when.js';

// ================================================================== Printer & Live Camera (read-only)
let printerT = 0;
let lastQv = 0;
let polling = false;    // a second caller must not start a second chain of timers

export async function pollPrinter() {
  if (polling) return;
  clearTimeout(printerT);
  if (!hasPrinter()) return;
  if (!document.hidden) {
    polling = true;
    try {
      const r = await request('/api/printer');
      if (!r.ok) throw new Error(r.status);
      state.printerData = await r.json();
      mark('printer', true);
    } catch { mark('printer', false); }
    polling = false;
    renderStrip();
    careLine();
    if (!$('printer').hidden) {
      renderPrinter();
      loadCare();
      if (state.printerHist && state.printerHist.error && state.printerData && state.printerData.state !== 'offline') loadPrinterHist();
    }
    if (state.printerData) noticeRelease(state.printerData.av);
    qBadge();
    if (!$('queue').hidden) {
      if (nowPrintingId() !== (hooks.openQueue.nowId || '')) hooks.openQueue();
      else hooks.nowTick();
    }
    if (state.printerData && state.printerData.qv && state.printerData.qv !== lastQv) {
      const first = !lastQv;
      lastQv = state.printerData.qv;
      if (!first) {
        if (!$('queue').hidden && !isTyping()) hooks.openQueue();
        else loadQueue();
      }
    }
    const pf = busyPrinter(state.printerData) ? baseName(state.printerData.file || '') : '';
    if (pf !== badgeState.pf) {
      badgeState.pf = pf;
      applyBadges($('list'));
    }
  }
  printerT = setTimeout(pollPrinter, $('printer').hidden ? 20000 : 10000);
}

// Read out quietly when the print's state changes and at each quarter, not on every poll.
let said = '';
function announcePrint(d, busy) {
  const q = busy ? Math.floor((d.progress || 0) * 4) * 25 : 0;
  const key = busy ? `${d.state} ${q}` : '';
  if (key === said) return;
  const was = said;
  said = key;
  $('printSay').textContent = busy ? `${stripText(d).title}${q ? `, over ${q} percent` : ''}` : was ? 'The printer is no longer printing.' : '';
}

export function renderStrip() {
  const d = state.printerData;
  const s = $('pstrip');
  const isBusy = busyPrinter(d);
  s.hidden = !isBusy;

  const dot = $('pdot');
  if (dot) {
    dot.hidden = !isBusy;
    dot.classList.toggle('paused', !!(d && d.state === 'paused'));
  }

  announcePrint(d, isBusy);
  if (!isBusy) return;
  const t = stripText(d);
  $('pstripTitle').textContent = t.title;
  $('pstripSub').textContent = t.sub;
  $('pstripBar').style.width = ((d.progress || 0) * 100) + '%';
  const shot = $('pstripCam');      // shown only once a picture arrives: a printer with no camera gets no broken one
  shot.onload = () => { shot.hidden = false; };
  shot.onerror = () => { shot.hidden = true; };
  shot.src = '/api/printer/cam?t=' + Math.floor(Date.now() / 20000);
  s.classList.toggle('paused', d.state === 'paused');
}

async function loadPrinterHist() {
  try {
    const r = await request('/api/printer/history');
    if (r.ok) {
      const j = await r.json();
      // a list that could not be read keeps the one on screen
      if (j.error && state.printerHist && state.printerHist.jobs.length) j.jobs = state.printerHist.jobs;
      state.printerHist = j;
    }
  }
  catch { /* keep last */ }
  if (!$('printer').hidden) renderPrinter();
}

export function openPrinter() {
  $('printer').hidden = false;
  renderPrinter();
  pollPrinter();
  loadPrinterHist();
  loadCare();
  loadTimelapses().then(() => { if (!$('printer').hidden) renderPrinter(); });
}

const cam = { box: null, img: null, note: null, live: null, url: '', busy: false, fails: 0, last: 0, size: 0 };

function camBox() {
  if (!cam.box) {
    cam.box = document.createElement('div');
    cam.box.className = 'pcamwrap';
    cam.img = document.createElement('img');
    cam.img.className = 'pcam';
    cam.img.alt = 'Printer camera';
    cam.img.hidden = true;
    cam.note = document.createElement('div');
    cam.note.className = 'empty';
    cam.note.textContent = 'Loading the camera…';
    cam.live = document.createElement('span');
    cam.live.className = 'pcamlive';
    cam.live.hidden = true;
    cam.box.append(cam.img, cam.note, cam.live);
    setInterval(camTick, 1500);
    document.addEventListener('visibilitychange', camTick);
  }
  camTick();
  return cam.box;
}

async function camTick() {
  if (cam.busy || $('printer').hidden || document.hidden || !cam.box || !cam.box.isConnected) return;
  cam.busy = true;
  try {
    const r = await request('/api/printer/cam?t=' + Date.now(), { cache: 'no-store' });
    if (!r.ok) throw new Error('no frame');
    const blob = await r.blob();
    if (blob.size !== cam.size) { cam.size = blob.size; cam.last = Date.now(); }
    const url = URL.createObjectURL(blob);
    const probe = new Image();
    probe.src = url;
    try { await probe.decode(); } catch (e) { URL.revokeObjectURL(url); throw e; }
    const old = cam.url;
    cam.url = url;
    cam.img.src = url;
    cam.img.hidden = false;
    cam.note.hidden = true;
    if (old) setTimeout(() => URL.revokeObjectURL(old), 1000);
    cam.fails = 0;
  } catch {
    cam.fails++;
    if (cam.fails > 3 && !cam.url) {
      cam.note.textContent = 'No camera picture right now.';
      cam.note.hidden = false;
    }
  }
  cam.live.hidden = !cam.url;
  const stale = Date.now() - cam.last > 8000;
  cam.live.textContent = stale ? 'not updating' : 'live';
  cam.live.classList.toggle('stale', stale);
  cam.busy = false;
}

function printLog() {
  const box = document.createElement('div');
  box.className = 'plog';
  const h = document.createElement('h2');
  h.textContent = 'Print log';
  box.append(h);
  const jobs = (state.printerHist && state.printerHist.jobs) || [];
  if (!jobs.length) {
    const hist = state.printerHist;
    box.append(!hist ? skeletonRows(4) : emptyState(hist.error
      ? { icon: 'queue', title: 'Print log not read', text: 'The printer did not answer. Its list shows here when it does.' }
      : { icon: 'queue', title: 'No recent jobs', text: 'Completed and cancelled prints from the printer appear here.' }));
    return box;
  }
  const WORD = {
    completed: 'Done',
    cancelled: 'Cancelled',
    error: 'Failed',
    in_progress: 'Printing',
    klippy_shutdown: 'Stopped',
    interrupted: 'Stopped',
  };
  const list = document.createElement('div');
  list.className = 'plog-list';
  for (const j of jobs) {
    const row = document.createElement(j.queue_id ? 'a' : 'div');
    row.className = 'prow st-' + j.status;
    if (j.queue_id) row.href = '#q/' + j.queue_id;
    const dot = document.createElement('span');
    dot.className = 'pstatus-dot';
    const txt = document.createElement('div');
    txt.className = 'prow-txt';
    const when = whenText(j.start);
    const b = document.createElement('b');
    b.textContent = j.title || stem(j.file).replace(/_+/g, ' ');
    const sm = document.createElement('small');
    sm.textContent = [when, WORD[j.status] || j.status, j.seconds ? fmtMin(j.seconds / 60) : '', j.filament_m ? j.filament_m + ' m' : '']
      .filter(Boolean).join(' · ');
    txt.append(b, sm);
    row.append(dot, txt);
    if (j.queue_id) row.append(svgIcon('chevRight', 16));
    list.append(row);
  }
  box.append(list);
  return box;
}

export function renderPrinter() {
  const d = state.printerData || {};
  const body = $('printerBody');
  const held = carePanel().contains(document.activeElement) ? document.activeElement : null;
  const old = body.querySelector('.printer-left');
  const at = old ? old.scrollTop : 0;       // on a wide screen this side scrolls by itself; keep its place
  body.innerHTML = '';

  const grid = document.createElement('div');
  grid.className = 'printer-grid';

  const left = document.createElement('div');
  left.className = 'printer-left';
  left.append(camBox());

  const info = document.createElement('div');
  info.className = 'pinfo';
  if (busyPrinter(d)) {
    const t = stripText(d);
    info.innerHTML = `<b></b><small></small><div class="pbar"><i style="width:${(d.progress || 0) * 100}%"></i></div><small></small>`;
    info.children[0].textContent = t.title;
    info.children[1].textContent = t.sub;
    info.children[3].textContent = `File ${d.file || '?'} · running ${fmtMin((d.elapsed || 0) / 60)}${d.filament_m ? ` · ${d.filament_m} m filament so far` : ''}`;
    if (d.queue_id) {
      const link = (href, text) => {
        const a = document.createElement('a');
        a.href = href;
        a.className = 'mini';
        a.textContent = text;
        return a;
      };
      const links = [link('#q/' + d.queue_id, 'Open the model ›'), link('#queue', 'See it in the queue ›')];
      const it = state.queueData && state.queueData.items.find((x) => x.id === d.queue_id);
      if (it) info.append(printPhotos(it, { links }));       // photos so far and Add photos, right under the camera
      else { const acts = document.createElement('div'); acts.className = 'qnowacts'; acts.append(...links); info.append(acts); }
    }
  } else {
    const b = document.createElement('b');
    const sm = document.createElement('small');
    if (!state.printerData) {
      b.textContent = seen.printer.lost ? 'Not read yet' : 'Reading the printer…';
      sm.textContent = 'Checking again automatically.';
    } else if (d.state === 'offline' || !d.state) {
      b.textContent = 'Printer not reachable';
      sm.textContent = 'The printer may be switched off or offline.';
    } else if (d.state === 'standby' || d.state === 'complete') {
      b.textContent = 'Idle · Ready to print';
      sm.textContent = 'No job is running on the printer right now.';
    } else {
      b.textContent = `Status: ${d.state}`;
      sm.textContent = 'Checking again automatically.';
    }
    info.append(b, sm);
  }
  left.append(info, carePanel(), timelapsePanel(busyPrinter(d) ? d.file : ''));

  const p = document.createElement('p');
  p.className = 'fnote';
  p.textContent = 'This page only shows the printer. It never starts, pauses or stops a print.';
  left.append(p);

  grid.append(left, printLog());
  body.append(grid);
  if (at) left.scrollTop = at;
  if (held) held.focus({ preventScroll: true });
  paintStale('printer');
}

export function initPrinter() {
  $('prclose').onclick = () => back('#/');
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollPrinter(); });
}
