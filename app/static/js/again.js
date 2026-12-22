// Print again: one small sheet (size, copies, today's spools, how it came out last time) used by the queue,
// the Printed page and the History list; and the "Last time" line on the new queue card.

import { colourWithFinish, swatchBg, fmtMin, qDescribe } from './utils.js';
import { qpost, loadQueue, go } from './api.js';
import { dialog, toast, toastAction, openPhoto } from './ui.js';
import { OUTCOME_TEXT } from './planner.js';

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

const shortDay = (s) => new Date(s + 'T12:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

// zoom: the photo opens large when tapped (not inside a dialog, which would cover the lightbox).
export function lastTime(last, zoom = false) {
  const box = el('div', 'alast');
  if (last.photo) {
    const im = el('img');
    im.src = '/photo/' + last.photo;
    im.alt = 'Photo of last time';
    if (zoom) {
      const b = el('button', 'alast-pic');
      b.type = 'button';
      b.setAttribute('aria-label', 'Show the photo of last time');
      b.onclick = () => openPhoto(im.src, [{ p: '/photo/' + last.photo, note: last.note, t: last.date || '' }]);
      b.append(im);
      box.append(b);
    } else box.append(im);
  }
  const txt = el('div');
  txt.append(el('b', '', 'Last time'));
  const bits = [
    OUTCOME_TEXT[last.outcome], last.date && shortDay(last.date),
    last.minutes ? fmtMin(last.minutes) : '', last.grams ? `${Math.round(last.grams)} g` : '',
  ].filter(Boolean);
  txt.append(el('small', last.outcome === 'failed' ? 'bad' : '', bits.join(' · ') || 'Nothing was recorded.'));
  if (last.note) txt.append(el('span', '', last.note));
  box.append(txt);
  return box;
}

function sheetBody(a) {
  const body = el('div', 'agn');
  body.append(el('p', 'oname', a.title));
  const size = qDescribe({ scale: a.scale, size: a.size });
  body.append(el('small', 'agn-dim', 'Size: ' + (size || 'as in the file')));

  const lab = el('label', 'agn-copies', 'Copies');
  const minus = el('button', 'mini', '−');
  const plus = el('button', 'mini', '+');
  const inp = el('input');
  inp.type = 'number';
  inp.min = 1;
  inp.max = 100;
  inp.inputMode = 'numeric';
  inp.value = a.copies;
  const count = () => Math.max(1, Math.min(100, Math.round(+inp.value) || 1));
  const step = el('span', 'agn-step');
  step.append(minus, inp, plus);
  lab.append(step);
  body.append(lab);
  minus.type = plus.type = 'button';
  minus.setAttribute('aria-label', 'One copy less');
  plus.setAttribute('aria-label', 'One copy more');

  const warns = el('div', 'agn-warn');
  warns.setAttribute('role', 'status');
  const cols = el('div', 'qcols');
  for (const c of a.colours) {
    const row = el('span', 'qc');
    const sw = el('i');
    sw.style.background = swatchBg(c.hex);
    const left = c.spool && c.spool.left_g != null ? `, ${c.spool.left_g} g left` : '';
    const now = c.spool ? ` · spool: ${c.spool.colour || c.spool.hex}${left}` : c.used_up ? ' · spool used up' : '';
    row.append(sw, el('span', '', colourWithFinish(c.colour, c.finish) + now));
    cols.append(row);
  }
  if (a.colours.length) body.append(cols);
  const sync = () => {
    const n = count();
    const need = a.grams ? a.grams * n : 0;
    const out = a.colours.filter((c) => c.used_up).map((c) => `The ${c.colour || c.hex} spool is used up.`);
    const one = new Set(a.colours.map((c) => c.hex)).size === 1 && a.colours[0].spool;
    if (one && one.left_g != null && need > one.left_g) out.push(`Not enough on the spool: needs about ${Math.round(need)} g, about ${one.left_g} g left.`);
    warns.textContent = out.join(' ');
    warns.hidden = !out.length;
    est.textContent = [a.minutes ? fmtMin(a.minutes * n) : '', need ? `${Math.round(need)} g` : ''].filter(Boolean).join(' · ');
    est.hidden = !est.textContent;
  };
  const est = el('small', 'agn-dim');
  minus.onclick = () => { inp.value = Math.max(1, count() - 1); sync(); };
  plus.onclick = () => { inp.value = Math.min(100, count() + 1); sync(); };
  inp.oninput = sync;
  inp.onchange = () => { inp.value = count(); sync(); };
  body.append(est, warns);
  if (a.note) body.append(el('div', 'qnote', a.note));
  body.append(lastTime(a.last));
  if (a.waiting) body.append(el('small', 'agn-dim', 'The old one stays in the queue too.'));
  sync();
  return { body, count };
}

let opening = false;    // a double tap must not open two sheets

// after() redraws the screen it was called from, once something was queued.
export async function printAgain(id, after = () => {}) {
  if (opening) return;
  opening = true;
  try {
    const r = await fetch(`/api/queue/${id}/again`);
    const a = await r.json();
    if (!r.ok) throw new Error(a.message || a.error || 'That did not work.');
    if (a.missing) { toast(a.missing, 7000); return; }
    const { body, count } = sheetBody(a);
    const copies = await dialog({ title: 'Print again', body, ok: 'Queue it', read: count });
    if (!copies) return;
    const res = await qpost(`/api/queue/${id}/reprint`, { copies });
    await loadQueue();
    await after();
    const text = res.status === 'uploaded'
      ? 'Queued again. The job is still on the printer, so you can start it there.'
      : 'Queued again.';
    toastAction(text, 'Open it', () => go('#q/' + res.id));
  } catch (e) {
    toast(e.message, 6000);
  } finally {
    opening = false;
  }
}
