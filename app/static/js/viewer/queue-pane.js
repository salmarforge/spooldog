// Model viewer: the Queue pane and print history.

import { state, loadQueue, qpost, go } from '../api.js';
import { logView, stockLine, askName, printPhotos, sendBox, PREP_HELP, askBox, askHelp } from '../queue.js';
import { toastAction, toast, dialog } from '../ui.js';
import { $, enc, qDescribe, stem, mm, swatchBg, colourWithFinish, isPack } from '../utils.js';
import { queueColours, applyColours, nameColours } from './colours.js';
import { showEstimate, estFor } from './estimate.js';
import { applyQueueItem } from './load.js';
import { showCheck } from './marks.js';
import { samePrint, queuedPrint } from './plates.js';
import { layout } from './size.js';
import { V, scaledSize, later } from './state.js';

let tQueueBusy = false;

async function buildHistory(md) {
  const box = $('qhist');
  box.innerHTML = '';
  if (!md || md.draft) return;
  let items = [];
  try { items = (await (await fetch('/api/history?path=' + enc(md.path))).json()).items; } catch { return; }
  // one plate shown: its own prints and those of the whole file
  items = items.filter((it) => (it.status === 'printed' || (it.log && it.log.length)) && (!md.plate || !it.plate || it.plate === md.plate));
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
      it.plate ? `Plate ${it.plate}` : '',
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
  t.textContent = stem(md.path) + (md.plate ? `, plate ${md.plate}` : '');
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

  const qi = V.pendingQueueItem && samePrint(V.pendingQueueItem, md) ? V.pendingQueueItem : null;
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

function queueBody(md, copies, note) {
  const s = scaledSize(md);
  const body = { path: md.path, plate: md.plate || undefined, scale: md.scale, size: [s.x, s.y, s.z], colours: queueColours(md), copies, note };
  const est = estFor(md);
  if (est && est.state === 'ready') body.estimate = { grams: est.grams, minutes: est.minutes, profile: est.profile, colours: est.colours };
  return body;
}

// With All shown on a project of several plates: 'each', 'whole', or null when closed without choosing.
async function askPlates(n) {
  let whole = false;
  const b = Object.assign(document.createElement('button'), { type: 'button', className: 'mini', textContent: 'The whole project as one print' });
  b.onclick = () => { whole = true; b.closest('dialog').close(); };
  const each = await dialog({ title: 'Queue this project', body: b, ok: `Each plate: ${n} prints` });
  return each ? 'each' : whole ? 'whole' : null;
}

// One queue item per plate that is not waiting there already.
async function queuePlates(md, copies, note) {
  const all = queueColours(md);
  await loadQueue();
  let added = 0;
  for (const p of V.plates) {
    if (queuedPrint({ path: md.path, plate: p.n })) continue;
    const slots = new Set(p.colours.map((c) => c.slot));
    await qpost('/api/queue', {
      path: md.path, plate: p.n, scale: md.scale, size: p.size.map((v) => Math.round(v * md.scale) / 100),
      colours: md.painted ? all.filter((c) => slots.has(c.slot)) : all, copies, note,
    });
    added++;
  }
  await loadQueue();
  if (!added) toast('Every plate is in the queue already.');
  else toastAction(`Added ${added} ${added === 1 ? 'plate' : 'plates'} to the print queue.`, 'See', () => go('#queue'));
}

export function wire() {

  $('tQueue').onclick = async () => {
    const md = V.models[V.active];
    if (!md || V.openPane === 'queue') { later.openPanel('queue'); return; }
    const queued = V.pendingQueueItem && samePrint(V.pendingQueueItem, md);
    const already = !!queuedPrint(md);
    if (!queued && already) {
      V.pendingQueueItem = queuedPrint(md);
      applyQueueItem(md, V.pendingQueueItem);
      applyColours(md);
      layout(false);
    }
    if (queued || already) { later.openPanel('queue'); return; }
    if (tQueueBusy) return;
    tQueueBusy = true;
    await nameColours(md);
    try {
      const how = !md.plate && V.plates.length > 1 ? await askPlates(V.plates.length) : 'whole';
      if (how === 'each') await queuePlates(md, 1, '');
      else if (how) {
        V.pendingQueueItem = await qpost('/api/queue', queueBody(md, 1, ''));
        await loadQueue();
        toastAction(`Added to the print queue (${md.scale} %).`, 'Edit', () => later.openPanel('queue'));
      }
    } catch (e) { toast('Could not add: ' + e.message); }
    tQueueBusy = false;
  };

  $('qadd').onclick = async () => {
    const md = V.models[V.active];
    if (!md || $('qadd').disabled) return;
    $('qadd').disabled = true;
    await nameColours(md);
    const body = queueBody(md, +$('qcopies').value || 1, $('qnote').value.trim());
    try {
      const qi = V.pendingQueueItem && samePrint(V.pendingQueueItem, md) ? V.pendingQueueItem : null;
      const how = !qi && !md.plate && V.plates.length > 1 ? await askPlates(V.plates.length) : 'whole';
      if (qi && !body.estimate && qi.scale !== md.scale) body.estimate = {};
      if (qi) { V.pendingQueueItem = await qpost('/api/queue/' + qi.id, body); toast('Queue item saved.'); }
      else if (how === 'each') await queuePlates(md, body.copies, body.note);
      else if (how) { V.pendingQueueItem = await qpost('/api/queue', body); toast('Added to the print queue.'); }
      if (how) {
        await loadQueue();
        later.openPanel(null);
      }
    } catch (e) { toast('Could not save: ' + e.message); }
    $('qadd').disabled = false;
  };
}
