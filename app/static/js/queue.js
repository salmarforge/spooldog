// Print queue sheet: lists with due dates and totals, copies done, drag-to-reorder, sorting, Send to printer, Ask <agent>, and print log photos.

import { pictureOffer } from './ownpic.js';
import {
  $, enc, STATUSES, STATUS_TEXT, parentOf, dirHash, srcHash, thumbUrl, swatchBg, colourWithFinish,
  fmtMin, fmtEst, costBits, doneAt, qDescribe, isPack, multiColour, isTyping, stripText, hasPrinter, hasSlicer, canSend, cfg,
} from './utils.js';
import {
  state, hooks, qpost, loadQueue, nowPrintingId, addList, changeList, deleteList, moveToList, copyDone,
  paintStale, notSaved, NO_ANSWER,
} from './api.js';
import { ask, sure, toast, toastAction, svgIcon, emptyState, errorState, skeletonRows, openPhoto, logPhotos } from './ui.js';
import {
  PRIOS, prioNames, prioOf, prioRank, prioritySelect, toggleWont, outcomeBadge, pickOutcome, listCsvLink, listPdfLink,
} from './planner.js';
import { printAgain, lastTime } from './again.js';
import { checkBox, want } from './printcheck.js';
import { wishCard } from './wishes.js';

// One tap is one action: a write is busy until its answer has been drawn. aria-disabled, not disabled, so
// keyboard focus stays where it is.
const busy = new Set();
function hold() {
  for (const el of $('queueBody').querySelectorAll('[data-write]')) {
    if (busy.has(el.dataset.write)) { el.setAttribute('aria-disabled', 'true'); el.setAttribute('aria-busy', 'true'); }
    else { el.removeAttribute('aria-disabled'); el.removeAttribute('aria-busy'); }
  }
}
async function once(key, fn) {
  if (busy.has(key)) return;
  busy.add(key);
  hold();
  try { await fn(); } finally { busy.delete(key); hold(); }
}
function writes(el, key, event, fn = el[event]) {
  el.dataset.write = key;
  el[event] = () => once(key, fn);
}

export const PREP_HELP = {
  send: 'Prints the model as it is, in one colour. Ready on the printer in a few minutes.',
  both: 'Neither one starts the print. The job waits on the printer until you start it there.',
};

const estMin = (it) => (it.estimate && it.estimate.minutes ? it.estimate.minutes * (it.copies || 1) : null);
const estG = (it) => (it.estimate && it.estimate.grams ? it.estimate.grams * (it.copies || 1) : null);
const byNum = (f, dir) => (a, b) => {
  const x = f(a);
  const y = f(b);
  if (x == null || y == null) return (x == null) - (y == null);
  return dir * (x - y);
};

const QSORTS = {
  mine: { label: 'My order' },
  prio: { label: 'Priority', cmp: (a, b) => prioRank(a) - prioRank(b) },
  short: { label: 'Shortest print first', cmp: byNum(estMin, 1) },
  long: { label: 'Longest print first', cmp: byNum(estMin, -1) },
  least: { label: 'Least filament first', cmp: byNum(estG, 1) },
  most: { label: 'Most filament first', cmp: byNum(estG, -1) },
  newest: { label: 'Newest first', cmp: (a, b) => (b.added || '').localeCompare(a.added || '') },
  name: { label: 'Name', cmp: (a, b) => (a.title || '').localeCompare(b.title || '') },
};

function qSort() {
  const m = localStorage.getItem('qsort');
  return QSORTS[m] ? m : 'mine';
}

// Which items to show: all, one priority, or the parked ones (Won't print). Only changes what is shown.
function qFilter() {
  const f = localStorage.getItem('qfilter') || '';
  return PRIOS.includes(f) || f === 'wont' ? f : '';
}
const passes = (it, f) => !f || (f === 'wont' ? !!it.wont_print : prioOf(it) === f && !it.wont_print);

function filterSel() {
  const l = document.createElement('label');
  l.textContent = 'Show ';
  const sel = document.createElement('select');
  sel.setAttribute('aria-label', 'Show only one priority');
  const names = prioNames();
  for (const [k, v] of [['', 'All priorities'], ...PRIOS.map((p) => [p, names[p] + ' only']), ['wont', 'Won’t print']]) {
    const o = document.createElement('option');
    o.value = k;
    o.textContent = v;
    o.selected = k === qFilter();
    sel.append(o);
  }
  sel.onchange = () => { localStorage.setItem('qfilter', sel.value); sel.blur(); openQueue(); };
  l.append(sel);
  return l;
}

function sortBar() {
  const w = document.createElement('div');
  w.className = 'qsortbar';
  const l = document.createElement('label');
  l.textContent = 'Sort by ';
  const sel = document.createElement('select');
  sel.setAttribute('aria-label', 'Sort queue by');
  for (const [k, v] of Object.entries(QSORTS)) {
    const o = document.createElement('option');
    o.value = k;
    o.textContent = v.label;
    o.selected = k === qSort();
    sel.append(o);
  }
  sel.onchange = () => { localStorage.setItem('qsort', sel.value); sel.blur(); openQueue(); };
  l.append(sel);
  w.append(l, filterSel());
  const h = document.createElement('small');
  h.textContent = qSort() === 'mine' && !qFilter()
    ? 'Drag ⠿ to change the order.'
    : 'This only changes how the list is shown. Choose My order and All priorities to rearrange it.';
  w.append(h);
  return w;
}

export function logView(log) {
  const d = document.createElement('div');
  d.className = 'qlog';
  const set = logPhotos({ log });
  for (const l of log) {
    const row = document.createElement('div');
    if (l.photo) {
      const a = document.createElement('a');
      a.href = '/photo/' + l.photo;
      a.onclick = (e) => { e.preventDefault(); openPhoto('/photo/' + l.photo, set); };
      const im = document.createElement('img');
      im.src = '/photo/' + l.photo;
      im.alt = l.note || 'Photo of the print';
      im.loading = 'lazy';
      a.append(im);
      row.append(a);
    }
    const t = document.createElement('span');
    t.textContent = `${l.t.slice(0, 10)}${l.note ? ' · ' + l.note : ''}`;
    row.append(t);
    d.append(row);
  }
  return d;
}

// The photos of one print as a row of thumbnails with their notes. Null when it has none yet.
export function photoStrip(it) {
  const pics = (it.log || []).filter((l) => l.photo);
  if (!pics.length) return null;
  const w = document.createElement('div');
  w.className = 'pstrip';
  const set = logPhotos(it);
  for (const l of pics) {
    const f = document.createElement('figure');
    const a = document.createElement('a');
    a.href = '/photo/' + l.photo;
    a.onclick = (e) => { e.preventDefault(); openPhoto('/photo/' + l.photo, set); };
    const im = document.createElement('img');
    im.src = '/photo/' + l.photo;
    im.alt = l.note || 'Photo of the print';
    im.loading = 'lazy';
    a.append(im);
    const c = document.createElement('figcaption');
    c.textContent = l.t.slice(5) + (l.note ? ' · ' + l.note : '');
    c.title = l.note || '';
    f.append(a, c);
    w.append(f);
  }
  return w;
}

export function addPhotosBtn(it, after) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'mini addph';
  b.append(svgIcon('camera', 16), document.createTextNode('Add photos'));
  b.title = 'Add your own photos to this print';
  b.onclick = () => addPhoto(it, after);
  return b;
}

// Everything about the photos of one print in one block: the photos so far, a button to add more, and any
// extra links. Used wherever the print shows up before it is done (Printing now, the Printer page, the viewer).
export function printPhotos(it, { links = [], after } = {}) {
  const box = document.createElement('div');
  box.className = 'pphotos';
  const n = (it.log || []).filter((l) => l.photo).length;
  const h = document.createElement('small');
  h.className = 'pphotos-h';
  h.textContent = n ? `Photos of this print · ${n}` : 'No photos of this print yet. The camera adds one when it pauses and when it finishes.';
  box.append(h);
  const strip = photoStrip(it);
  if (strip) box.append(strip);
  const acts = document.createElement('div');
  acts.className = 'qnowacts';
  acts.append(addPhotosBtn(it, after), ...links);
  box.append(acts);
  const offer = pictureOffer(it);
  if (offer) box.append(offer);
  return box;
}

export function addPhoto(it, after) {
  const inp = $('photoIn');
  inp.value = '';
  inp.onchange = () => once(`${it.id}:photo`, async () => {
    const fs = [...inp.files];
    const n = fs.length;
    if (!n) return;
    const note = await ask({
      title: n > 1 ? `Add a note to these ${n} photos?` : 'Add a note to this photo?',
      text: n > 1 ? 'Optional. The same note goes on each of them.' : 'Optional.',
      placeholder: 'For example: supports left marks on the cloak',
      ok: n > 1 ? `Add ${n} photos` : 'Add photo',
      cancel: 'No note',
      optional: true,
    }) || '';
    let ok = 0;
    let err = '';
    const bad = () => (n - ok === 1 ? 'One failed' : `${n - ok} failed`);
    for (const [i, f] of fs.entries()) {
      toast(n > 1 ? `Uploading photo ${i + 1} of ${n}…` : 'Uploading photo…', 60000);
      try {
        const r = await fetch(`/api/queue/${it.id}/photo?note=${enc(note)}`, {
          method: 'POST',
          body: f,
          headers: { 'Content-Type': f.type || 'image/jpeg' },
        });
        if (!r.ok) {
          const j = await r.json().catch(() => ({}));
          throw new Error(j.error || r.status);
        }
        ok++;
      } catch (e) { err = e instanceof TypeError ? NO_ANSWER : e.message; }
    }
    toast(
      err ? `${ok} of ${n} saved. ${bad()}: ${err}` : (n > 1 ? `${n} photos saved to the print log.` : 'Photo saved to the print log.'),
      err ? 7000 : 2800,
    );
    if (!$('queue').hidden) await openQueue();
    if (!$('hist').hidden) hooks.openHistory(true);
    if (!$('printer').hidden) { await loadQueue(); hooks.renderPrinter(); }
    if (after) after();
  });
  inp.click();
}

export function sendBox(it, after) {
  if (!hasPrinter() || !canSend()) return null;         // no printer, or slicer cannot send: nothing to offer
  const box = document.createElement('div');
  box.className = 'qsend';
  if (it.sending) {
    const m = Math.max(0, Math.round((Date.now() / 1000 - it.sending.t0) / 60));
    box.innerHTML = '<span class="spin"></span><span></span>';
    box.lastChild.textContent = `Preparing it for head ${it.sending.head} and putting it on the printer… ${m ? m + ' min' : ''}`;
    return box;
  }
  if (multiColour(it)) return null;
  if (isPack(it)) {
    const s = document.createElement('small');
    s.textContent = 'This is a pack of several models. Open it and add the one you want.';
    box.append(s);
    return box;
  }
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'mini sendb';
  b.append(svgIcon(it.status === 'uploaded' ? 'refresh' : 'send', 15));
  b.append(document.createTextNode(it.status === 'uploaded' ? 'Send again' : 'Send to printer'));
  writes(b, `${it.id}:send`, 'onclick', async () => {
    if (it.status === 'uploaded' && !await sure({
      title: 'Send it again?',
      text: 'It is already on the printer. This prepares it again and replaces that copy. It does not start the print.',
      ok: 'Send again',
    })) return;
    if (it.note && it.note.trim() && !await sure({
      title: 'This item has a note',
      quote: it.note.trim().slice(0, 200),
      text: 'Send to printer prepares the model as it is and does not read notes.' + (askName() ? ` If the note asks for a change, cancel and use Ask ${askName()}.` : ''),
      ok: 'Send as it is',
    })) return;
    b.disabled = true;
    b.textContent = 'Starting…';
    try {
      await qpost('/api/queue/' + it.id + '/send', {});
      toast('Preparing it now. It will be on the printer in a minute or two, not started.', 4500);
    } catch (e) {
      toast(e.message, 6000);
    }
    await loadQueue();
    await after();
  });
  box.append(b);
  if (cfg.slicer && cfg.slicer.trial) {
    const s = document.createElement('small');
    s.className = 'sendtrial';
    s.textContent = 'Test site: Send only slices the model. Nothing reaches the printer.';
    box.append(s);
  }
  return box;
}

// Agents that take requests from the Ask button (Setup, Agents). The button reads "Ask <name>".
export const askAgents = () => (state.queueData && state.queueData.agents) || [];
export const askName = () => { const l = askAgents(); return l.length ? (l.find((a) => a.alive) || l[0]).name : ''; };
export const askHelp = () => `For anything that needs changing first: several colours, a base, extra parts, another size. You type what you want and ${askName()} prepares it.`;

export function askBox(it, after = () => openQueue()) {
  const box = document.createElement('div');
  box.className = 'qask';
  const a = it.ask || {};
  const who = a.name || askName() || 'The agent';
  const busy = a.state === 'waiting' || a.state === 'working';
  if (a.state) {
    const st = document.createElement('div');
    st.className = 'askst s-' + a.state;
    if (busy) {
      const sp = document.createElement('i');
      sp.className = 'spin';
      st.append(sp);
    }
    const t = document.createElement('span');
    t.textContent = a.state === 'waiting' ? `Waiting for ${who} to pick it up…`
      : a.state === 'working' ? `${who} is working on it (usually 3 to 10 minutes). You can leave this page.`
      : a.state === 'done' ? `${who} (${(a.t1 || '').slice(5)}): ${a.msg}`
      : `${who} couldn’t do it: ${a.msg}`;
    st.append(t);
    box.append(st);
    if (a.state === 'waiting') {
      const c = document.createElement('button');
      c.type = 'button';
      c.className = 'mini';
      c.textContent = 'Cancel request';
      writes(c, `${it.id}:ask`, 'onclick', async () => {
        try { await qpost('/api/queue/' + it.id + '/ask', { cancel: true }); }
        catch (e) { toast(e.message); }
        await after();
      });
      box.append(c);
    }
  }
  const all = askAgents();
  const live = all.filter((x) => x.alive);
  if (!busy && all.length) {
    const multi = multiColour(it);
    // one button per helper that is running; when none is, one greyed-out button says so
    for (const ag of (live.length ? live : all.slice(0, 1))) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini ' + (multi ? 'sendb' : 'askb');
      b.append(svgIcon('sparkle', 14));
      const label = a.state
        ? `Ask ${ag.name} again`
        : multi
          ? (it.status === 'uploaded' ? `Ask ${ag.name} to change it` : `Ask ${ag.name} to prepare it`)
          : `Ask ${ag.name}`;
      b.append(document.createTextNode(ag.alive ? label : `${label} (not available right now)`));
      if (!ag.alive) b.disabled = true;
      writes(b, `${it.id}:ask`, 'onclick', async () => {
        const text = await ask({
          title: `Ask ${ag.name}`,
          text: `Say what you want for this print. ${ag.name} prepares it and puts it on the printer. It does not start the print.`,
          placeholder: 'For example: add a 32 mm base, 3 copies on one plate, make the cloak red',
          value: it.note || (multi ? 'Prepare it as it is, with the colours in the file.' : ''),
          ok: `Send to ${ag.name}`,
          lines: 4,
        });
        if (text === null || !text.trim()) return;
        try {
          await qpost('/api/queue/' + it.id + '/ask', { text: text.trim(), agent: ag.id });
          toast(`${ag.name} has it. The result shows up on this item when it is done.`, 4500);
        } catch (e) {
          toast(e.message, 6000);
        }
        await after();
      });
      box.append(b);
    }
    if (multi && !a.state && it.status !== 'uploaded') {
      const sm = document.createElement('small');
      sm.className = 'qwhy';
      sm.textContent = 'It has several colours, which Send to printer can’t do.';
      box.append(sm);
    }
  }
  return box;
}

function prepLegend() {
  const p = document.createElement('details');
  p.className = 'qlegend';
  p.innerHTML = '<summary>What do the two buttons do?</summary><p><b>Send to printer</b> — <span></span></p><p><b class="askname"></b> — <span></span></p><p><span></span></p>';
  const sp = p.querySelectorAll('span');
  sp[0].textContent = PREP_HELP.send;
  sp[1].textContent = askHelp();
  p.querySelector('.askname').textContent = `Ask ${askName()}`;
  if (!askName()) p.children[2].remove();
  sp[2].textContent = PREP_HELP.both;
  return p;
}

// ---------- Lists: a header per list with its due date, copies done, time and grams left, ready by and late

const pad2 = (n) => String(n).padStart(2, '0');
const hhmm = (d) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
const wday = (d) => d.toLocaleDateString(undefined, { weekday: 'short' });
const dmon = (d) => d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });

// Ready by as "Sat 14:20" on the viewer's clock, like "done about"; more than six days away also with its day and month.
export function readyText(t) {
  const d = new Date(t.ready_by * 1000);
  const far = t.ready_by * 1000 - Date.now() > 6 * 864e5;
  return `${wday(d)}${far ? ' ' + dmon(d) : ''} ${hhmm(d)}`;
}

// 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM' as "Thu 24 Dec" / "Thu 24 Dec, 18:00"
export function dueText(due) {
  const [ds, t] = due.split(' ');
  const [y, m, dd] = ds.split('-').map(Number);
  const d = new Date(y, m - 1, dd);
  return `${wday(d)} ${dmon(d)}${t ? ', ' + t : ''}`;
}

// Late on the viewer's clock, the one "ready by" is shown on; a bare due date means the end of that day.
export function isLate(lst) {
  const t = lst.totals;
  if (!lst.due || !t || t.copies_done >= t.copies) return false;
  const [ds, at] = lst.due.split(' ');
  return t.ready_by * 1000 > new Date(`${ds}T${at || '23:59:59'}`).getTime();
}

const listOf = (it) => it.list || ((openQueue.lists || [])[0] || {}).id;

// The facts of a list's (or all lists') totals as short phrases: "4 of 9 done", "3 h 20 m · 120 g left", ...
function totalBits(t) {
  if (!t.copies) return ['nothing on it yet'];
  const bits = [`${t.copies_done} of ${t.copies} done`];
  if (t.copies_done >= t.copies) return [...bits, 'all done'];
  const noEst = t.no_estimate || [];
  if (t.minutes_left) {
    bits.push(`${fmtMin(t.minutes_left)}${t.grams_left ? ` · ${Math.round(t.grams_left)} g` : ''} left`);
    bits.push(`ready by ${readyText(t)}`);
  }
  if (noEst.length && (t.minutes_left || hasSlicer())) bits.push(t.minutes_left ? `+ ${noEst.length} without an estimate` : 'no estimate yet');
  return bits;
}

function totalLine(t, cls) {
  const d = document.createElement('div');
  d.className = cls;
  for (const [k, b] of totalBits(t).entries()) {
    const s = document.createElement('span');
    s.textContent = b;
    if (b.startsWith('ready by')) s.className = 'qready';
    if (k) d.append(document.createTextNode(' · '));
    d.append(s);
  }
  const noEst = t.no_estimate || [];
  if (noEst.length) d.title = 'Without an estimate: ' + noEst.map((x) => x.title).join(', ');
  return d;
}

function overallLine(t, lists) {
  const w = document.createElement('div');
  w.className = 'qoverall';
  const b = document.createElement('b');
  b.textContent = 'All lists';
  w.append(b, totalLine(t, 'qlt'));
  const late = lists.filter(isLate).length;
  if (late) {
    const s = document.createElement('span');
    s.className = 'qlatebadge';
    s.textContent = late === 1 ? '1 list late' : `${late} lists late`;
    w.append(s);
  }
  return w;
}

// Filament for what is left on a list against the spools: a green "Enough" or one amber line per shortage.
// Null when no spool has its grams left known, or when everything on the list is done. The viewer shows it too.
export function stockLine(lst) {
  const st = lst && lst.stock;
  const t = lst && lst.totals;
  if (!st || !Array.isArray(st.lines) || !st.lines.length || (t && t.copies && t.copies_done >= t.copies)) return null;
  const w = document.createElement('div');
  w.className = 'qstock ' + (st.ok ? 'ok' : 'short');
  w.title = 'Filament for the prints left on this list, against your spools';
  for (const line of st.ok ? ['Enough filament'] : st.lines) {
    const s = document.createElement('span');
    s.textContent = line;
    w.append(s);
  }
  return w;
}

function listHeader(lst, count, only) {
  const t = lst.totals;
  const h = document.createElement('div');
  h.className = 'qlist' + (isLate(lst) ? ' late' : '');
  h.dataset.list = lst.id;
  const top = document.createElement('div');
  top.className = 'qlh';
  const n = document.createElement('h2');
  n.textContent = lst.name;
  top.append(n);
  if (lst.due) {
    const d = document.createElement('span');
    d.className = 'qdue';
    d.textContent = 'due ' + dueText(lst.due);
    top.append(d);
  }
  if (lst.id) {
    const e = document.createElement('button');
    e.type = 'button';
    e.className = 'mini qledit';
    e.append(svgIcon('edit', 14), document.createTextNode('Edit'));
    e.title = 'Name, due date, delete';
    e.setAttribute('aria-label', `Edit list ${lst.name}: name, due date`);
    writes(e, `list:${lst.id}`, 'onclick', () => editList(lst, count, only));
    top.append(e, listCsvLink(lst), listPdfLink(lst));
  }
  h.append(top);
  if (t) h.append(totalLine(t, 'qlt'));
  if (lst.cost) {
    const c = document.createElement('div');
    c.className = 'qlt';
    c.textContent = `Cost: ${costBits(lst.cost).join(' · ')}`;
    h.append(c);
  }
  const sl = stockLine(lst);
  if (sl) h.append(sl);
  if (isLate(lst)) {
    const w = document.createElement('div');
    w.className = 'qlate';
    w.setAttribute('role', 'status');
    w.textContent = `Late: at this pace it is ready ${readyText(t)}, after its due date (${dueText(lst.due)}).`;
    h.append(w);
  }
  return h;
}

// A small form for a list: name and an optional due date (and time). Resolves {name, due}, {del: true} or null.
function listDialog({ title, lst = {}, canDelete = false, deleteWhy = '' }) {
  return new Promise((done) => {
    const d = document.createElement('dialog');
    d.className = 'dlg qldlg';
    const f = document.createElement('form');
    f.method = 'dialog';
    const h = document.createElement('h3');
    h.textContent = title;
    const nl = document.createElement('label');
    nl.textContent = 'Name';
    const name = document.createElement('input');
    name.type = 'text';
    name.autocomplete = 'off';
    name.value = lst.name || '';
    name.placeholder = 'For example: Christmas market';
    nl.append(name);
    const [ds, ts] = (lst.due || '').split(' ');
    const dl = document.createElement('label');
    dl.textContent = 'Due (optional)';
    const row = document.createElement('div');
    row.className = 'qldue';
    const date = document.createElement('input');
    date.type = 'date';
    date.value = ds || '';
    date.setAttribute('aria-label', 'Due date');
    const time = document.createElement('input');
    time.type = 'time';
    time.value = ts || '';
    time.setAttribute('aria-label', 'Due time (optional)');
    const clr = document.createElement('button');
    clr.type = 'button';
    clr.className = 'mini';
    clr.textContent = 'No due date';
    clr.onclick = () => { date.value = ''; time.value = ''; };
    row.append(date, time, clr);
    dl.append(row);
    const p = document.createElement('p');
    p.textContent = 'With a due date the queue shows when the list will be ready and warns you when that is too late. Without a time it means the end of that day.';
    f.append(h, nl, dl, p);
    let out = null;
    if (canDelete || deleteWhy) {
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'mini danger-btn';
      del.textContent = 'Delete this list';
      del.disabled = !canDelete;
      del.onclick = () => { out = { del: true }; d.close(); };
      f.append(del);
      if (deleteWhy) {
        const s = document.createElement('small');
        s.className = 'qwhy';
        s.textContent = deleteWhy;
        f.append(s);
      }
    }
    const btns = document.createElement('div');
    btns.className = 'dbtns';
    const no = document.createElement('button');
    no.type = 'button';
    no.textContent = 'Cancel';
    no.onclick = () => d.close();
    const yes = document.createElement('button');
    yes.type = 'submit';
    yes.className = 'go';
    yes.textContent = lst.id ? 'Save' : 'Make list';
    const sync = () => { yes.disabled = !name.value.trim(); };
    name.oninput = sync;
    sync();
    btns.append(no, yes);
    f.append(btns);
    f.onsubmit = (e) => {
      e.preventDefault();
      out = { name: name.value.trim(), due: date.value ? date.value + (time.value ? ' ' + time.value : '') : '' };
      d.close();
    };
    d.append(f);
    d.onclose = () => { d.remove(); done(out); };
    document.body.append(d);
    d.showModal();
    name.focus();
  });
}

async function newList() {
  const r = await listDialog({ title: 'New list' });
  if (!r) return null;
  try { return await addList(r.name, r.due); } catch (e) { toast(e.message, 5000); return null; }
}

async function editList(lst, count, only) {
  const r = await listDialog({
    title: 'Edit list',
    lst,
    canDelete: !count && !only,
    deleteWhy: only ? '' : count ? 'Only an empty list can be deleted: move or remove what is on it first.' : '',
  });
  if (!r) return;
  try {
    if (r.del) {
      await deleteList(lst.id);
      toast(`List “${lst.name}” deleted.`);
    } else {
      await changeList(lst.id, { name: r.name, due: r.due || null });
    }
  } catch (e) { toast(e.message, 5000); }
  await openQueue();
}

function newListBtn() {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'mini qnewlist';
  b.textContent = '+ New list';
  b.title = 'A list of its own, for example for a market or a gift, with a due date';
  writes(b, 'newlist', 'onclick', async () => { if (await newList()) await openQueue(); });
  return b;
}

// The list an item is on, as a menu: works with a finger, no dragging. Only when there is more than one list.
function listPicker(it) {
  const lists = openQueue.lists || [];
  const w = document.createElement('label');
  w.className = 'qlpick';
  w.textContent = 'List ';
  const sel = document.createElement('select');
  sel.setAttribute('aria-label', `List for ${it.title}`);
  for (const l of lists) {
    const o = document.createElement('option');
    o.value = l.id;
    o.textContent = l.name;
    o.selected = l.id === listOf(it);
    sel.append(o);
  }
  const o = document.createElement('option');
  o.value = '+';
  o.textContent = 'New list…';
  sel.append(o);
  writes(sel, `${it.id}:list`, 'onchange', async () => {
    let to = sel.value;
    let name = (lists.find((l) => l.id === to) || {}).name;
    if (to === '+') {
      const l = await newList();
      if (!l) { sel.value = listOf(it); return; }
      to = l.id;
      name = l.name;
    }
    try {
      await moveToList(it.id, to);
      toast(`Moved to ${name}.`);
    } catch (e) { toast(e.message, 5000); }
    await openQueue();
  });
  w.append(sel);
  return w;
}

// "2 of 5 done" with +1 as a copy comes off the plate, and − to take one back.
function doneBox(it) {
  const c = it.copies || 1;
  const n = Math.min(it.copies_done || 0, c);
  const w = document.createElement('div');
  w.className = 'qdone';
  const minus = document.createElement('button');
  minus.type = 'button';
  minus.textContent = '−';
  minus.title = 'One copy fewer done';
  minus.setAttribute('aria-label', `One copy fewer done of ${it.title}`);
  minus.disabled = n <= 0;
  const s = document.createElement('span');
  s.textContent = `${n} of ${c} done`;
  const plus = document.createElement('button');
  plus.type = 'button';
  plus.className = 'qplus';
  plus.textContent = '+1';
  plus.title = 'A copy came off the plate';
  plus.setAttribute('aria-label', `A copy of ${it.title} is done`);
  plus.disabled = n >= c;
  const key = `${it.id}:done`;
  const step = async (k) => {
    try { await copyDone(it.id, k); } catch (e) { toast(notSaved(e)); await openQueue(); return false; }
    await openQueue();
    return true;
  };
  const undo = () => once(key, () => step(-1));
  writes(minus, key, 'onclick', () => step(-1));
  writes(plus, key, 'onclick', async () => {
    if (!await step(1)) return;
    if (n + 1 < c) { toastAction(`${n + 1} of ${c} done.`, 'Undo', undo); return; }
    const yes = await sure({
      title: c > 1 ? `All ${c} copies are done` : 'It is done',
      text: 'Mark it printed? It moves to Printed, where you can add photos.',
      ok: 'Mark printed',
      cancel: 'Not yet',
    });
    if (!yes) { toastAction(`${c} of ${c} done.`, 'Undo', undo); return; }
    try { await qpost('/api/queue/' + it.id, { status: 'printed' }); toast('Marked printed. It is under Printed now.', 3500); }
    catch (e) { toast(notSaved(e)); }
    await openQueue();
  });
  w.append(minus, s, plus);
  return w;
}

let qDragging = false;
function gripFor(r, it) {
  const g = document.createElement('button');
  g.type = 'button';
  g.className = 'qgrip';
  g.textContent = '⠿';
  g.title = 'Drag to change the order';
  g.setAttribute('aria-label', 'Drag to change the order');
  g.dataset.write = `${it.id}:move`;
  g.onpointerdown = (e) => {
    if (e.button || busy.has(`${it.id}:move`)) return;
    e.preventDefault();
    g.setPointerCapture(e.pointerId);
    qDragging = true;
    r.classList.add('dragging');
    const sc = $('queueBody');
    let target = null;
    let after = false;
    let ly = e.clientY;
    const rows = () => [...sc.querySelectorAll(`.qrow[data-id][data-list="${r.dataset.list}"]`)];     // within its own list
    const clear = () => rows().forEach((x) => x.classList.remove('dropbefore', 'dropafter'));
    const place = () => {
      clear();
      target = null;
      for (const x of rows()) {
        const b = x.getBoundingClientRect();
        if (ly < b.bottom || x === rows().at(-1)) {
          target = x;
          after = ly > b.top + b.height / 2;
          break;
        }
      }
      if (target && target !== r) target.classList.add(after ? 'dropafter' : 'dropbefore');
    };
    const pane = $('queue');
    const timer = setInterval(() => {
      const d = ly < 120 ? -14 : ly > innerHeight - 130 ? 14 : 0;
      if (d) { pane.scrollTop += d; place(); }
    }, 30);
    g.onpointermove = (ev) => { ly = ev.clientY; place(); };
    const end = async (_ev, cancel) => {
      clearInterval(timer);
      g.onpointermove = g.onpointerup = g.onpointercancel = g.onlostpointercapture = null;
      r.classList.remove('dragging');
      clear();
      qDragging = false;
      if (cancel || !target || target === r) return;
      const all = rows();
      let ref = after ? all[all.indexOf(target) + 1] : target;
      if (ref === r) ref = all[all.indexOf(r) + 1];
      await once(`${it.id}:move`, async () => {
        try { await qpost('/api/queue/' + it.id, { move: { before: ref ? ref.dataset.id : '' } }); }
        catch (err) { toast(err.message); }
        await openQueue();
      });
    };
    g.onpointerup = (ev) => end(ev, false);
    g.onpointercancel = (ev) => end(ev, true);
    g.onlostpointercapture = (ev) => { if (qDragging && g.onpointerup) end(ev, true); };
  };
  return g;
}

export function nowTick() {
  const d = state.printerData;
  const sub = $('qnowSub');
  if (!sub || !d) return;
  sub.textContent = stripText(d).sub;
  $('qnowBar').style.width = ((d.progress || 0) * 100) + '%';
}

function nowRow(it) {
  const r = document.createElement('div');
  r.className = 'qrow qnow';
  const a = document.createElement('a');
  a.href = '#q/' + it.id;
  a.className = 'qthumb';
  a.tabIndex = -1;                       // the title beside it is the same link
  const im = document.createElement('img');
  im.loading = 'lazy';
  im.alt = it.title;
  im.src = thumbUrl(it.path, it.v);
  im.onerror = () => im.remove();
  a.append(im);

  const mid = document.createElement('div');
  mid.className = 'qmid';
  const t = document.createElement('a');
  t.href = '#q/' + it.id;
  t.className = 'qtitle';
  t.textContent = it.title;
  const cols = document.createElement('small');
  cols.textContent = [qDescribe(it), (it.colours || []).map((c) => c.colour).filter(Boolean).join(', ')].filter(Boolean).join(' · ');
  const sub = document.createElement('small');
  sub.id = 'qnowSub';
  const bar = document.createElement('div');
  bar.className = 'pbar';
  bar.innerHTML = '<i id="qnowBar"></i>';
  const w = document.createElement('a');
  w.href = '#p';
  w.className = 'mini askb qwatch';
  w.textContent = 'Watch it on the camera ›';
  mid.append(t, cols, sub, bar);
  if ((it.copies || 1) > 1) mid.append(doneBox(it));
  if (it.last_time) mid.append(lastTime(it.last_time, true));
  mid.append(printPhotos(it, { links: [w] }));
  const notes = (it.log || []).filter((l) => !l.photo);
  if (notes.length) {
    const dt = document.createElement('details');
    dt.className = 'qmore';
    const sm = document.createElement('summary');
    sm.textContent = `Notes · ${notes.length}`;
    dt.append(sm, logView(notes));
    mid.append(dt);
  }
  r.append(a, mid);
  setTimeout(nowTick, 0);
  return r;
}

function queueRow(it, i, n) {
  const r = document.createElement('div');
  r.className = 'qrow' + (it.status === 'printed' ? ' dim' : '') + (it.wont_print ? ' wont' : '');
  if (it.status !== 'printed') { r.dataset.id = it.id; r.dataset.list = listOf(it); }
  r.setAttribute('role', 'group');
  r.setAttribute('aria-label', it.title);
  if (i >= 0 && n > 1) r.append(gripFor(r, it));

  const a = document.createElement('a');
  a.href = '#q/' + it.id;
  a.className = 'qthumb';
  a.tabIndex = -1;                       // the title beside it is the same link
  const im = document.createElement('img');
  im.loading = 'lazy';
  im.alt = it.title;
  im.src = thumbUrl(it.path, it.v);
  im.onerror = () => im.remove();
  a.append(im);

  const mid = document.createElement('div');
  mid.className = 'qmid';
  const t = document.createElement('a');
  t.href = '#q/' + it.id;
  t.className = 'qtitle';
  t.textContent = it.title;

  const sub = document.createElement('small');
  sub.textContent = qDescribe(it) ? qDescribe(it) + ' · ' : '';
  const fl = document.createElement('a');
  fl.className = 'qfolder';
  fl.href = dirHash(parentOf(it.path));
  fl.title = 'Open the project folder';
  fl.append(svgIcon('folder', 13));
  fl.append(document.createTextNode(parentOf(it.path).replace(/\.(zip|7z|rar|tar|tgz|tar\.gz)(\/.*)?$/i, (m) => m.split('/')[0]) || 'New uploads'));
  sub.append(fl);
  if (it.source) {
    const o = document.createElement('a');
    o.className = 'qfolder';
    o.href = srcHash(it.source);
    o.title = 'Show where the original is in the library: ' + it.source;
    o.append(svgIcon('folder', 13));
    o.append(document.createTextNode('Original'));
    sub.append(document.createTextNode(' · '), o);
  }
  mid.append(t, sub);
  const flags = document.createElement('div');
  flags.className = 'qflags';
  if (it.wont_print) {
    const w = document.createElement('span');
    w.className = 'qwont';
    w.textContent = 'Won’t print · left out of the totals';
    flags.append(w);
  }
  const ob = outcomeBadge(it);
  if (ob) flags.append(ob);
  if (flags.childNodes.length) mid.append(flags);
  if (it.status !== 'printed' && (openQueue.lists || []).length > 1) mid.append(listPicker(it));

  if (it.colours && it.colours.length) {
    const cs = document.createElement('div');
    cs.className = 'qcols';
    for (const c of it.colours) {
      const w = document.createElement('span');
      w.className = 'qc';
      const s = document.createElement('i');
      s.style.background = swatchBg(c.hex);
      const l = document.createElement('span');
      l.textContent = (c.slot ? c.slot + ': ' : '') + colourWithFinish(c.colour, c.finish);
      w.append(s, l);
      cs.append(w);
    }
    mid.append(cs);
  }
  if (it.note) {
    const nn = document.createElement('div');
    nn.className = 'qnote clamp';
    nn.textContent = it.note;
    nn.title = 'Tap to read all of it';
    nn.onclick = () => nn.classList.toggle('clamp');
    mid.append(nn);
  }
  if (it.last_time) mid.append(lastTime(it.last_time, true));
  if (it.info) {
    const nn = document.createElement('div');
    nn.className = 'qinfo clamp';
    nn.textContent = (/^job:/i.test(it.info) ? '' : 'Job: ') + it.info;
    nn.title = 'Tap to read all of it';
    nn.onclick = () => nn.classList.toggle('clamp');
    mid.append(nn);
  }
  if (it.estimate && it.estimate.grams) {
    const nn = document.createElement('div');
    nn.className = 'qinfo';
    nn.textContent = `Estimate: ${fmtEst(it.estimate)}`
      + (it.status !== 'printed' && it.estimate.minutes ? ` · if it starts now, done about ${doneAt(it.estimate.minutes * (it.copies || 1))}` : '')
      + (it.copies > 1 ? ` each · ${Math.round(it.estimate.grams * it.copies)} g · ${fmtMin(it.estimate.minutes * it.copies)} for ${it.copies}` : '');
    mid.append(nn);
  }
  if (it.cost) {
    const nn = document.createElement('div');
    nn.className = 'qinfo';
    nn.textContent = `Cost: ${costBits(it.cost).join(' · ')}`;
    mid.append(nn);
  }
  if (it.spool_warn) {      // the server's plain sentence: the estimate needs more than the spool has left
    const nn = document.createElement('div');
    nn.className = 'qinfo';
    nn.style.color = 'var(--danger)';
    nn.textContent = 'Spool: ' + it.spool_warn;
    mid.append(nn);
  }
  if (it.log && it.log.length) {
    const dt = document.createElement('details');
    dt.className = 'qmore';
    const sm = document.createElement('summary');
    sm.textContent = `Log · ${it.log.length}`;
    dt.append(sm, logView(it.log));
    mid.append(dt);
  }
  if (it.status !== 'printed' && !it.wont_print) {
    mid.append(checkBox(it.path, it.scale, {
      version: it.v,
      onTap: (n) => { want(it.path, n.kind); location.hash = '#q/' + it.id; },
    }));
    const actions = document.createElement('div');
    actions.className = 'qactions';
    const sb = sendBox(it, () => openQueue());
    if (sb) actions.append(sb);
    if (!isPack(it)) actions.append(askBox(it));
    if (actions.childNodes.length) mid.append(actions);
  }

  const side = document.createElement('div');
  side.className = 'qside';
  const st = document.createElement('select');
  st.className = 'qstatus s-' + it.status;
  st.setAttribute('aria-label', `Status for ${it.title}`);
  for (const s of STATUSES) {
    const o = document.createElement('option');
    o.value = s;
    o.textContent = STATUS_TEXT[s];
    o.selected = s === it.status;
    st.append(o);
  }
  writes(st, `${it.id}:status`, 'onchange', async () => {
    try { await qpost('/api/queue/' + it.id, { status: st.value }); }
    catch (e) { toast(notSaved(e)); await openQueue(); return; }
    if (st.value === 'printed') {
      const note = await ask({
        title: 'How did it come out?',
        text: 'Optional. A short note is kept with this print.',
        placeholder: 'For example: too small, try 110 %',
        ok: 'Save note',
        cancel: 'Skip',
        optional: true,
        lines: 2,
      });
      let lost = false;
      if (note) { try { await qpost('/api/queue/' + it.id, { log: note }); } catch { lost = true; } }
      await openQueue();
      toast(lost ? 'Marked printed, but the note was not saved.' : 'Marked printed. It is under Printed now; add photos there anytime.', 4500);
      return;
    }
    await openQueue();
  });
  side.append(st);
  if (it.status !== 'printed') {
    const prio = prioritySelect(it, () => openQueue());
    writes(prio, `${it.id}:prio`, 'onchange');
    side.append(prio, doneBox(it));
  }
  if (!it.wont_print) {
    const ob2 = document.createElement('button');
    ob2.type = 'button';
    ob2.className = 'mini qoutb';
    ob2.textContent = 'How did it end?';
    ob2.title = 'Mark how a print of this ended: Printed, Failed or Cancelled';
    writes(ob2, `${it.id}:outcome`, 'onclick', () => pickOutcome(it, () => openQueue()));
    side.append(ob2);
  }

  const btns = document.createElement('div');
  btns.className = 'qbtns';
  const mk = (icoName, label, key, fn, dis, srText) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.title = label;
    b.setAttribute('aria-label', label);
    b.disabled = !!dis;
    b.append(svgIcon(icoName, 15));
    if (srText) {
      const sr = document.createElement('span');
      sr.className = 'sr-only';
      sr.textContent = srText;
      b.append(sr);
    }
    if (key) writes(b, `${it.id}:${key}`, 'onclick', fn);
    else b.onclick = fn;
    btns.append(b);
  };
  if (i >= 0) {       // up and down within its own list
    mk('chevUp', 'Move up', 'move', async () => {
      try { await qpost('/api/queue/' + it.id, { move: 'up' }); } catch (e) { toast(e.message); }
      await openQueue();
    }, i === 0);
    mk('chevDown', 'Move down', 'move', async () => {
      try { await qpost('/api/queue/' + it.id, { move: 'down' }); } catch (e) { toast(e.message); }
      await openQueue();
    }, i === n - 1);
  }
  if (it.status === 'printed' || it.outcome === 'failed' || it.outcome === 'cancelled') {
    mk('refresh', 'Print again', 'again', () => printAgain(it.id, () => openQueue()));
  }
  if (it.status !== 'printed') {
    mk(it.wont_print ? 'eye' : 'hide', it.wont_print ? 'Print it after all' : 'Won’t print (park it)', 'park', () => toggleWont(it, () => openQueue()));
  }
  mk('camera', 'Add print photos', '', () => addPhoto(it), false, '📷');
  mk('close', 'Remove from queue', 'remove', async () => {
    if (await sure({
      title: 'Remove from the queue?',
      text: `“${it.title}” leaves the queue. The model file stays where it is.`,
      ok: 'Remove',
      danger: true,
    })) {
      try { await qpost('/api/queue/' + it.id, null, 'DELETE'); } catch (e) { toast(e.message); }
      await openQueue();
    }
  });
  side.append(btns);
  r.append(a, mid, side);
  const offer = pictureOffer(it);
  if (offer) r.append(offer);
  return r;
}

const detKey = (d) => ((d.closest('.qrow') || {}).dataset || {}).id + '|' + d.className;

export async function openQueue() {
  if (qDragging || location.hash !== '#queue') return;
  $('queue').hidden = false;
  const body = $('queueBody');
  const firstLoad = !state.queueData;
  if (firstLoad) { body.innerHTML = ''; body.append(skeletonRows(4)); }
  else if (!body.childElementCount) drawQueue(state.queueData);      // the last list while the new one loads
  const data = await loadQueue();
  const wishes = await wishCard(openQueue);
  if (qDragging || location.hash !== '#queue') return;
  drawQueue(data, wishes);
}

function drawQueue(data, wishes = null) {
  const body = $('queueBody');
  if (data.error) {          // never read: an empty queue would be a lie
    body.innerHTML = '';
    body.append(errorState('The queue has not been read yet.', () => openQueue()));
    paintStale('queue');
    return;
  }
  const wasOpen = new Set([...body.querySelectorAll('details[open]')].map(detKey));
  body.innerHTML = '';
  const nowId = nowPrintingId();
  openQueue.nowId = nowId;
  const now = nowId ? data.items.find((i) => i.id === nowId) : null;
  const todo = data.items.filter((i) => i.status !== 'printed' && i !== now);
  const done = data.items.filter((i) => i.status === 'printed');
  // an older server has no lists: everything is one list without a header button
  const lists = data.lists && data.lists.length ? data.lists : [{ id: '', name: 'To print', due: null, totals: null }];
  openQueue.lists = data.lists && data.lists.length ? lists : [];

  const h2 = (t) => { const h = document.createElement('h2'); h.textContent = t; return h; };
  if (wishes) body.append(wishes);
  if (now) {
    body.append(h2(state.printerData.state === 'paused' ? 'Paused on the printer' : 'Printing now'));
    body.append(nowRow(now));
  }

  if (lists.length > 1 && data.totals) body.append(overallLine(data.totals, lists));
  if (todo.length && hasPrinter() && hasSlicer()) body.append(prepLegend());
  if (!todo.length && lists.length === 1) {
    if (lists[0].id) body.append(listHeader(lists[0], 0, true));
    body.append(emptyState({
      icon: 'queue',
      title: now ? 'Nothing else queued' : 'Your print queue is empty',
      text: 'Open any 3D model and tap Queue to add it to your list.',
      actionLabel: 'Browse models',
      onAction: () => { location.hash = '#/'; },
    }));
  }
  if (todo.length > 1 || qFilter()) body.append(sortBar());
  const mode = qSort();
  const filt = qFilter();
  const manual = mode === 'mine' && !filt;
  const kept = todo.filter((it) => passes(it, filt));
  const shown = mode === 'mine' ? kept : [...kept].sort(QSORTS[mode].cmp);
  if (todo.length || lists.length > 1) {
    for (const lst of lists) {
      const mine = shown.filter((it) => !lst.id || listOf(it) === lst.id);
      const count = data.items.filter((it) => !lst.id || listOf(it) === lst.id).length;
      const sec = document.createElement('section');
      sec.className = 'qlistsec';
      sec.append(listHeader(lst, count, lists.length === 1));
      mine.forEach((it, i) => sec.append(queueRow(it, manual ? i : -1, mine.length)));
      if (!mine.length) {
        const e = document.createElement('p');
        e.className = 'qlempty';
        e.textContent = filt && todo.some((it) => !lst.id || listOf(it) === lst.id) ? 'Nothing here with this filter.'
          : now && listOf(now) === lst.id ? 'Its print is on the printer now (above).'
          : count ? 'Everything on this list is printed.'
            : 'Nothing on this list yet. Use the List menu on an item to move it here.';
        sec.append(e);
      }
      body.append(sec);
    }
  }
  if (openQueue.lists.length) body.append(newListBtn());

  if (done.length) {
    const a = document.createElement('a');
    a.href = '#h';
    a.className = 'histlink';
    a.innerHTML = `<span>Printed · ${done.length} — view models with their photos</span>`;
    a.append(svgIcon('chevRight', 18));
    body.append(a);
  }
  for (const d of body.querySelectorAll('details')) if (wasOpen.has(detKey(d))) d.open = true;
  paintStale('queue');
  hold();

  clearTimeout(openQueue.t);
  if (data.items.some((x) => x.sending || (x.ask && (x.ask.state === 'waiting' || x.ask.state === 'working')))) {
    const again = () => {
      if ($('queue').hidden) return;
      if (isTyping() || document.querySelector('dialog[open]')) openQueue.t = setTimeout(again, 5000);
      else openQueue();
    };
    openQueue.t = setTimeout(again, 5000);
  }
}
