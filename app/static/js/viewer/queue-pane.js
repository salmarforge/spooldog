// Model viewer: the Queue pane and print history.

import { state, loadQueue, qpost } from '../api.js';
import { logView, stockLine, askName, printPhotos, sendBox, PREP_HELP, askBox, askHelp } from '../queue.js';
import { toastAction, toast } from '../ui.js';
import { $, enc, qDescribe, stem, mm, swatchBg, colourWithFinish, isPack } from '../utils.js';
import { queueColours, applyColours, nameColours } from './colours.js';
import { showEstimate, estFor } from './estimate.js';
import { applyQueueItem } from './load.js';
import { showCheck } from './marks.js';
import { layout } from './size.js';
import { V, scaledSize, later } from './state.js';

let tQueueBusy = false;

async function buildHistory(md) {
  const box = $('qhist');
  box.innerHTML = '';
  if (!md || md.draft) return;
  let items = [];
  try { items = (await (await fetch('/api/history?path=' + enc(md.path))).json()).items; } catch { return; }
  items = items.filter((it) => it.status === 'printed' || (it.log && it.log.length));
  if (!items.length || V.models[V.active] !== md) return;
  const h = document.createElement('div');
  h.className = 'lbl';
  h.textContent = items.some((it) => it.status !== 'printed') ? 'Print log' : 'Printed before';
  box.append(h);
  for (const it of items) {
    const r = document.createElement('div');
    r.className = 'qhist-item';
    const s = document.createElement('small');
    s.textContent = [
      (it.history || []).filter((x) => x.status === 'printed').map((x) => x.t.slice(0, 10)).pop() || it.added.slice(0, 10),
      qDescribe(it) || '100 %',
      (it.colours || []).map((c) => c.colour).join(', '),
    ].filter(Boolean).join(' · ');
    r.append(s);
    if (it.log && it.log.length) r.append(logView(it.log));
    box.append(r);
  }
}

export function buildQueuePane() {
  const md = V.models[V.active];
  if (!md) return;
  nameColours(md).then((news) => { if (news && V.models[V.active] === md && !$('pQueue').hidden) buildQueuePane(); });
  const s = scaledSize(md);
  const sum = $('qsummary');
  sum.innerHTML = '';
  const t = document.createElement('b');
  t.textContent = stem(md.path);
  const d = document.createElement('small');
  d.textContent = `${md.scale} % · ${mm(s.x)} × ${mm(s.y)} × ${mm(s.z)} mm`;
  const cs = document.createElement('div');
  cs.className = 'qcols';
  const cols = queueColours(md);
  if (!cols.length) {
    const l = document.createElement('span');
    l.textContent = 'No colour chosen yet. Pick one under Colour, or it prints in whatever is on head 1.';
    cs.append(l);
  }
  for (const c of cols) {
    const w = document.createElement('span');
    w.className = 'qc';
    const i = document.createElement('i');
    i.style.background = swatchBg(c.hex);
    const l = document.createElement('span');
    l.textContent = (md.painted ? c.slot + ': ' : '') + colourWithFinish(c.colour, c.finish);
    w.append(i, l);
    cs.append(w);
  }
  sum.append(t, d, cs);
  // the print check's places are on the whole model
  if (md.plate) $('qcheck').innerHTML = '';
  else showCheck($('qcheck'), md);
  if (md.plate) sum.append(Object.assign(document.createElement('small'), { textContent: `Plate ${md.plate} is shown. The queue takes the whole file.` }));

  const qi = V.pendingQueueItem && V.pendingQueueItem.path === md.path ? V.pendingQueueItem : null;
  // Filament for the list it is on (or goes to: the first list), as the Queue page shows it. Nothing without spools.
  const lists = (state.queueData && state.queueData.lists) || [];
  const lst = (qi && lists.find((l) => l.id === qi.list)) || lists[0];
  const sl = stockLine(lst);
  if (sl) {
    if (lists.length > 1) sl.prepend(Object.assign(document.createElement('small'), { textContent: lst.name + ':' }));
    sum.append(sl);
  }
  $('qadd').textContent = qi ? 'Save changes to the queue item' : 'Add to print queue';
  const w = $('qstatusWrap');
  w.innerHTML = '';
  const prep = $('qprep');
  prep.innerHTML = '';
  $('qnote').placeholder = qi
    ? (askName() ? `Note (optional), e.g. which plate or when you need it. Ask ${askName()} reads it; Send to printer does not.` : 'Note (optional), e.g. which plate or when you need it. Send to printer does not read it.')
    : 'Note (optional), e.g. which plate or when you need it';

  if (!qi) {
    const f = document.createElement('small');
    f.className = 'pfoot';
    f.textContent = 'Adding it only puts it on your list. After that you can send it to the printer from here or from the Queue.';
    prep.append(f);
  } else {
    const sl = document.createElement('span');
    sl.className = 'lbl';
    sl.textContent = 'In the queue:';
    const st = document.createElement('span');
    st.className = 'qstatus s-' + qi.status;
    st.textContent = { queued: 'Queued', sliced: 'Sliced', uploaded: 'On the printer', printed: 'Printed' }[qi.status];
    w.append(sl, st);

    const refresh = async () => {
      if (V.models[V.active] !== md) return;
      const qd = await loadQueue();
      if (V.models[V.active] !== md) return;
      V.pendingQueueItem = qd.items.find((x) => x.id === qi.id) || qi;
      if (V.models[V.active] === md && !$('pQueue').hidden) buildQueuePane();
    };
    prep.append(printPhotos(qi, { after: () => { refresh(); buildHistory(md); } }));
    if (qi.status !== 'printed') {
      const h = document.createElement('h3');
      h.textContent = 'Get it ready to print';
      prep.append(h);
      const line = (box, help) => {
        const r = document.createElement('div');
        r.className = 'prow2';
        const desc = document.createElement('small');
        desc.textContent = help;
        r.append(box, desc);
        prep.append(r);
      };
      const sb = sendBox(qi, refresh);
      if (sb) line(sb, isPack(qi) ? '' : PREP_HELP.send);
      if (!isPack(qi) && askName()) line(askBox(qi, refresh), askHelp());
      const f = document.createElement('small');
      f.className = 'pfoot';
      f.textContent = PREP_HELP.both;
      prep.append(f);
    }
    clearTimeout(buildQueuePane.t);
    if (qi.sending || (qi.ask && (qi.ask.state === 'waiting' || qi.ask.state === 'working'))) {
      buildQueuePane.t = setTimeout(refresh, 5000);
    }
  }
  showEstimate(md);
  buildHistory(md);
}

export function wire() {

  $('tQueue').onclick = async () => {
    const md = V.models[V.active];
    if (!md || V.openPane === 'queue') { later.openPanel('queue'); return; }
    const queued = V.pendingQueueItem && V.pendingQueueItem.path === md.path;
    const already = state.queueData && state.queueData.items.some((i) => i.path === md.path && i.status !== 'printed');
    if (!queued && already) {
      V.pendingQueueItem = state.queueData.items.find((i) => i.path === md.path && i.status !== 'printed');
      applyQueueItem(md, V.pendingQueueItem);
      applyColours(md);
      layout(false);
    }
    if (queued || already) { later.openPanel('queue'); return; }
    if (tQueueBusy) return;
    tQueueBusy = true;
    await nameColours(md);
    const s = scaledSize(md);
    const body = { path: md.path, scale: md.scale, size: md.plate ? undefined : [s.x, s.y, s.z], colours: queueColours(md), copies: 1, note: '' };
    const est = estFor(md);
    if (!md.plate && est && est.state === 'ready') body.estimate = { grams: est.grams, minutes: est.minutes, profile: est.profile, colours: est.colours };
    try {
      V.pendingQueueItem = await qpost('/api/queue', body);
      await loadQueue();
      toastAction(`Added to the print queue (${md.scale} %).`, 'Edit', () => later.openPanel('queue'));
    } catch (e) { toast('Could not add: ' + e.message); }
    tQueueBusy = false;
  };

  $('qadd').onclick = async () => {
    const md = V.models[V.active];
    if (!md || $('qadd').disabled) return;
    $('qadd').disabled = true;
    await nameColours(md);
    const s = scaledSize(md);
    const body = {
      path: md.path,
      scale: md.scale,
      size: md.plate ? undefined : [s.x, s.y, s.z],
      colours: queueColours(md),
      copies: +$('qcopies').value || 1,
      note: $('qnote').value.trim(),
    };
    const est = estFor(md);
    if (!md.plate && est && est.state === 'ready') body.estimate = { grams: est.grams, minutes: est.minutes, profile: est.profile, colours: est.colours };
    try {
      const qi = V.pendingQueueItem && V.pendingQueueItem.path === md.path ? V.pendingQueueItem : null;
      if (qi && !body.estimate && qi.scale !== md.scale) body.estimate = {};
      if (qi) { V.pendingQueueItem = await qpost('/api/queue/' + qi.id, body); toast('Queue item saved.'); }
      else { V.pendingQueueItem = await qpost('/api/queue', body); toast('Added to the print queue.'); }
      await loadQueue();
      later.openPanel(null);
    } catch (e) { toast('Could not save: ' + e.message); }
    $('qadd').disabled = false;
  };
}
