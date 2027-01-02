// Production planner on the page: print outcomes (Printed, Failed, Cancelled), priorities, Won't print,
// the History by day and the CSV and PDF download links. The server keeps it all in the queue; this only shows and asks.

import { $, cfg, printPic, fmtMin, fmtCost, costBits } from './utils.js';
import {
  state, loadQueue, setOutcome, setPriority, setWontPrint, loadHistory, historyCsvUrl, listCsvUrl,
  historyPdfUrl, listPdfUrl,
  notSaved,
} from './api.js';
import { printAgain } from './again.js';
import { toast, toastAction, svgIcon, emptyState, skeletonRows, openPhoto, errorState } from './ui.js';
import { loadTimelapses, timelapseButton, takeLapse } from './timelapse.js';
import { clockText } from './when.js';

// ---------- Priorities: urgent, high, normal, low; their names can be changed in Setup

export const PRIOS = ['urgent', 'high', 'normal', 'low'];
const DEFAULT_NAMES = { urgent: 'Urgent', high: 'High', normal: 'Normal', low: 'Low' };

export function prioNames() {
  const l = cfg.priorities || (state.queueData && state.queueData.priorities) || [];
  const out = { ...DEFAULT_NAMES };
  for (const p of l) if (p && p.id in out && p.name) out[p.id] = p.name;
  return out;
}
export const prioOf = (it) => (PRIOS.includes(it.priority) ? it.priority : 'normal');
export const prioRank = (it) => PRIOS.indexOf(prioOf(it));

// A small menu on a queue item. after() redraws.
export function prioritySelect(it, after) {
  const names = prioNames();
  const sel = document.createElement('select');
  sel.className = 'qprio p-' + prioOf(it);
  sel.setAttribute('aria-label', `Priority for ${it.title}`);
  sel.title = 'Priority';
  for (const p of PRIOS) {
    const o = document.createElement('option');
    o.value = p;
    o.textContent = names[p];
    o.selected = p === prioOf(it);
    sel.append(o);
  }
  sel.onchange = async () => {
    try { await setPriority(it.id, sel.value); } catch (e) { toast(notSaved(e)); }
    await after();
  };
  return sel;
}

// Won't print: parks the item (greyed, out of the totals and ready-by) or brings it back, with Undo.
export async function toggleWont(it, after) {
  const on = !it.wont_print;
  try { await setWontPrint(it.id, on); } catch (e) { toast(notSaved(e)); await after(); return; }
  await after();
  toastAction(on ? `“${it.title}” is parked: it won’t print and is left out of the totals.` : `“${it.title}” is back in the queue.`,
    'Undo', async () => {
      try { await setWontPrint(it.id, !on); } catch (e) { toast(notSaved(e)); }
      after();
    });
}

// ---------- Outcomes

export const OUTCOME_TEXT = { printed: 'Printed', failed: 'Failed', cancelled: 'Cancelled' };

// "Last print: Cancelled" on an item; null when it has no outcome yet.
export function outcomeBadge(it) {
  if (!it.outcome || !OUTCOME_TEXT[it.outcome]) return null;
  const s = document.createElement('span');
  s.className = 'qout o-' + it.outcome;
  s.textContent = 'Last print: ' + OUTCOME_TEXT[it.outcome];
  return s;
}

// The queue items for a library path: the file itself, its original, or anything inside a folder. Ones still
// to print come first.
export function itemsFor(path) {
  const items = (state.queueData && state.queueData.items) || [];
  const under = (p) => p && (p === path || p.startsWith(path + '/'));
  return items.filter((it) => under(it.path) || under(it.source))
    .sort((a, b) => (a.status === 'printed') - (b.status === 'printed'));
}

// How did a print end? One dialog: pick the item (when several), then Printed, Failed or Cancelled. With an
// earlier outcome it can also change that one instead of adding a print. Resolves true when something was saved.
export function pickOutcome(items, after = () => {}) {
  items = [].concat(items).filter(Boolean);
  if (!items.length) return Promise.resolve(false);
  return new Promise((done) => {
    const d = document.createElement('dialog');
    d.className = 'dlg odlg';
    const f = document.createElement('form');
    f.method = 'dialog';
    const h = document.createElement('h3');
    h.textContent = 'How did the print end?';
    f.append(h);
    let it = items[0];
    let pick = null;
    if (items.length > 1) {
      const l = document.createElement('label');
      l.className = 'opick';
      l.textContent = 'Which one ';
      pick = document.createElement('select');
      items.forEach((x, i) => {
        const o = document.createElement('option');
        o.value = i;
        o.textContent = x.title + (x.copies > 1 ? ` (${Math.min(x.copies_done || 0, x.copies)} of ${x.copies} done)` : '');
        pick.append(o);
      });
      l.append(pick);
      f.append(l);
    } else {
      const p = document.createElement('p');
      p.className = 'oname';
      p.textContent = it.title + (it.copies > 1 ? ` · ${Math.min(it.copies_done || 0, it.copies)} of ${it.copies} done` : '');
      f.append(p);
    }
    const help = document.createElement('p');
    help.textContent = 'Only Printed counts as a copy done. Failed and Cancelled are kept in the history.';
    f.append(help);
    const relab = document.createElement('label');
    relab.className = 'orelab';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    const rs = document.createElement('span');
    relab.append(cb, rs);
    f.append(relab);
    const sync = () => {
      it = pick ? items[+pick.value] : items[0];
      relab.hidden = !it.outcome;
      if (!it.outcome) cb.checked = false;
      rs.textContent = `Correct the last one (${(OUTCOME_TEXT[it.outcome] || '').toLowerCase()}) instead of adding a print`;
    };
    if (pick) pick.onchange = sync;
    sync();
    const row = document.createElement('div');
    row.className = 'obtns';
    let out = false;
    for (const o of ['printed', 'failed', 'cancelled']) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini o-' + o;
      b.textContent = OUTCOME_TEXT[o];
      b.onclick = async () => {
        row.querySelectorAll('button').forEach((x) => { x.disabled = true; });
        try {
          await setOutcome(it.id, o, cb.checked);
          toast(o === 'printed' ? `${it.title}: marked printed, one copy done.` : `${it.title}: marked ${OUTCOME_TEXT[o].toLowerCase()}. Not counted as done.`, 3500);
          out = true;
        } catch (e) { toast(notSaved(e), 5000); }
        d.close();
      };
      row.append(b);
    }
    f.append(row);
    const btns = document.createElement('div');
    btns.className = 'dbtns';
    const no = document.createElement('button');
    no.type = 'button';
    no.textContent = 'Cancel';
    no.onclick = () => d.close();
    btns.append(no);
    f.append(btns);
    d.append(f);
    d.onclick = (e) => { if (e.target === d) d.close(); };
    d.onclose = async () => {
      d.remove();
      if (out) { await loadQueue(); await after(); }
      done(out);
    };
    document.body.append(d);
    d.showModal();
    row.querySelector('button').focus();
  });
}

// The viewer's ⋯ menu entry (the menu is in the page; the viewer only says which model is open).
export function initOutcomeMenu(getActiveModel) {
  const b = $('tOutcome');
  if (!b) return;
  const sync = () => {
    const m = getActiveModel();
    b.hidden = !(m && itemsFor(m.path).length);
  };
  $('tMore').addEventListener('click', sync, true);
  b.onclick = async () => {
    const m = getActiveModel();
    if (!m) return;
    await loadQueue();
    pickOutcome(itemsFor(m.path));
  };
}

// ---------- Download links (CSV and PDF)

function csvLink(href, label) {
  const a = document.createElement('a');
  a.className = 'mini csvl';
  a.href = href;
  a.download = '';
  a.append(svgIcon('down', 14), document.createTextNode(label));
  return a;
}
export const listCsvLink = (lst) => {
  const a = csvLink(listCsvUrl(lst.id), 'CSV');
  a.title = `Download “${lst.name}” as a spreadsheet (CSV)`;
  a.setAttribute('aria-label', a.title);
  return a;
};
export const listPdfLink = (lst) => {
  const a = csvLink(listPdfUrl(lst.id), 'PDF');
  a.title = `Download “${lst.name}” as a sheet to print (PDF)`;
  a.setAttribute('aria-label', a.title);
  return a;
};

// ---------- History by day

const day = (s) => {
  const [y, m, d] = s.split('-').map(Number);
  const dt = new Date(y, m - 1, d);
  const today = new Date();
  const yest = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  if (dt.toDateString() === today.toDateString()) return 'Today';
  if (dt.toDateString() === yest.toDateString()) return 'Yesterday';
  return dt.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: y === today.getFullYear() ? undefined : 'numeric' });
};

function monthHead(m, cost) {
  const h = document.createElement('div');
  h.className = 'hdayh hmonth';
  const t = document.createElement('h2');
  t.textContent = new Date(+m.slice(0, 4), +m.slice(5) - 1, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
  const s = document.createElement('small');
  s.textContent = `Cost: ${costBits(cost).join(' · ')}`;
  if (cost.power) s.textContent += ` · ${fmtCost(cost.power)} of it electricity`;
  h.append(t, s);
  return h;
}

function dayHead(dd) {
  const h = document.createElement('div');
  h.className = 'hdayh';
  const t = document.createElement('h2');
  t.textContent = day(dd.date);
  const bits = [];
  if (dd.printed) bits.push(`${dd.printed} printed`);
  if (dd.failed) bits.push(`${dd.failed} failed`);
  if (dd.cancelled) bits.push(`${dd.cancelled} cancelled`);
  if (dd.minutes) bits.push(fmtMin(dd.minutes));
  if (dd.grams) bits.push(`${Math.round(dd.grams)} g`);
  const s = document.createElement('small');
  s.textContent = bits.join(' · ');
  h.append(t, s);
  return h;
}

// Time, grams and cost are of all copies together, so the rows add up to the day's line.
function dayRow(r, set, lapse) {
  const row = document.createElement('div');
  row.className = 'hdrow o-' + r.outcome;
  const pic = document.createElement(r.photo ? 'button' : 'a');
  pic.className = 'hdpic';
  const im = document.createElement('img');
  im.loading = 'lazy';
  im.alt = r.photo ? 'Photo of the print' : '';
  if (r.photo) { im.onerror = () => im.remove(); im.src = '/photo/' + r.photo; }
  else printPic(im, r, () => im.remove());
  pic.append(im);
  if (r.photo) {
    pic.type = 'button';
    pic.setAttribute('aria-label', `Photo of ${r.title}`);
    pic.onclick = () => openPhoto('/photo/' + r.photo, set);
  } else {
    pic.href = '#q/' + r.id;
    pic.setAttribute('aria-label', r.title);
  }
  const mid = document.createElement('div');
  mid.className = 'hdmid';
  const t = document.createElement('a');
  t.href = '#q/' + r.id;
  t.className = 'hdtitle';
  t.textContent = r.title;
  const s = document.createElement('small');
  s.textContent = [r.time && clockText(`2000-01-01 ${r.time}`), r.copies > 1 ? `${r.copies} copies` : '', r.minutes ? fmtMin(r.minutes * r.copies) : '', r.grams ? `${Math.round(r.grams * r.copies)} g` : '', r.cost_all != null ? fmtCost(r.cost_all) : ''].filter(Boolean).join(' · ');
  mid.append(t, s);
  const b = document.createElement('span');
  b.className = 'qout o-' + r.outcome;
  b.textContent = OUTCOME_TEXT[r.outcome] || r.outcome;
  const again = document.createElement('button');
  again.type = 'button';
  again.className = 'mini hdagain';
  again.append(svgIcon('refresh', 16));
  again.title = 'Print again';
  again.setAttribute('aria-label', `Print ${r.title} again`);
  again.onclick = () => printAgain(r.id);
  row.append(pic, mid, b);
  if (lapse) row.append(timelapseButton(lapse));
  row.append(again);
  return row;
}

export async function renderDays(body) {
  if (!body.childNodes.length) body.append(skeletonRows(3));
  let data;
  let lapses;
  try { [data, lapses] = await Promise.all([loadHistory(), loadTimelapses()]); } catch (e) {
    body.innerHTML = '';
    body.append(errorState(e.message, () => renderDays(body)));
    return;
  }
  if (location.hash !== '#h') return;
  body.innerHTML = '';
  const days = data.days || [];
  if (!days.length) {
    body.append(emptyState({
      icon: 'check',
      title: 'No prints in the history yet',
      text: 'Each print that ends, printed, failed or cancelled, shows up here on its day.',
    }));
    return;
  }
  const top = document.createElement('div');
  top.className = 'hdtop';
  const a = csvLink(historyCsvUrl(), 'Download as CSV');
  a.title = 'Every print in the history as a spreadsheet (CSV)';
  const b = csvLink(historyPdfUrl(), 'Last 30 days as PDF');
  b.title = 'The prints of the last 30 days as a sheet to print (PDF)';
  top.append(a, b);
  body.append(top);
  const set = days.flatMap((dd) => dd.rows.filter((r) => r.photo).map((r) => ({ p: '/photo/' + r.photo, note: r.title, t: `${dd.date} ${r.time}` })));
  let month = '';
  for (const dd of days) {
    const m = dd.date.slice(0, 7);
    const cost = m !== month && (data.months || {})[m];
    month = m;
    if (cost) body.append(monthHead(m, cost));
    const sec = document.createElement('section');
    sec.className = 'hday';
    sec.append(dayHead(dd));
    for (const r of [...dd.rows].reverse()) sec.append(dayRow(r, set, takeLapse(lapses, r.id, `${dd.date} ${r.time}`)));
    body.append(sec);
  }
}

// ---------- Setup: the names of the four priorities

export function priorityCard({ el, section, save, render }) {
  const s = section('Queue priorities',
    'Every queue item has one of four priorities; the queue can sort and filter by them. Give them your own names. Leave a name empty to go back to the standard one.');
  const names = prioNames();
  const inputs = {};
  const grid = el('div', { class: 'sprios' });
  for (const p of PRIOS) {
    inputs[p] = el('input', { type: 'text', value: names[p], placeholder: DEFAULT_NAMES[p], autocomplete: 'off', maxLength: 24 });
    grid.append(el('label', { class: 'sfield' }, el('span', {}, DEFAULT_NAMES[p]), inputs[p]));
  }
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save names' });
  b.onclick = async () => {
    const body = {};
    for (const p of PRIOS) body[p] = inputs[p].value.trim();
    if (await save({ priorityNames: body }, 'Priority names saved')) {
      if (state.queueData) state.queueData.priorities = cfg.priorities;
      render();
    }
  };
  s.append(grid, el('div', { class: 'sacts' }, b));
  return s;
}
