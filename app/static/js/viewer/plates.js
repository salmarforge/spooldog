// Model viewer: choosing one plate of a project that has several.

import { state } from '../api.js';
import { toast } from '../ui.js';
import { $, enc, viewHash } from '../utils.js';
import { viewerCanLine } from '../canprint.js';
import { applyColours } from './colours.js';
import { loadModel, disposeModel } from './load.js';
import { refreshPanels, arHide } from './panels.js';
import { resize, frameAll, measureReset } from './scene.js';
import { layout } from './size.js';
import { V } from './state.js';

export const plateHash = (path, n) => viewHash(path) + (n ? '?plate=' + n : '');

// Is this queue item the print of what is shown? One plate and the whole file are different prints.
export const samePrint = (item, md) => item.path === md.path && (item.plate || null) === (md.plate || null);

export const queuedPrint = (md) =>
  ((state.queueData && state.queueData.items) || []).find((i) => samePrint(i, md) && i.status !== 'printed') || null;

// The queue item goes with the plate: its note, copies and colours come up with it. Colours chosen for other plates stay.
function followQueue(md) {
  const had = V.pendingQueueItem;
  const item = V.pendingQueueItem = queuedPrint(md);
  if (item) {
    md.scale = item.scale || 100;
    md.colours = new Map(md.colours);
    for (const c of item.colours || []) if (c.hex && md.groups.some((g) => g.slot === c.slot)) md.colours.set(c.slot, c);
  } else if (had && md.scale === (had.scale || 100)) md.scale = 100;      // the other plate's queued size stays with it
  if (item || had) {
    $('qnote').value = (item && item.note) || '';
    $('qcopies').value = (item && item.copies) || 1;
  }
}

// [] for a file without plates, and when the list cannot be had: the model is then shown whole, as ever.
export async function fetchPlates(path) {
  if (!/\.3mf$/i.test(path)) return [];
  try {
    const r = await fetch('/api/plates?path=' + enc(path));
    return r.ok ? (await r.json()).plates || [] : [];
  } catch { return []; }
}

function mark(n) {
  for (const b of $('vplates').children) {
    const on = b.dataset.plate === String(n || '');
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', String(on));
    if (on) b.parentElement.scrollLeft = b.offsetLeft - (b.parentElement.clientWidth - b.offsetWidth) / 2;
  }
}

export function hidePlates() {
  V.plates = [];
  $('vplates').hidden = true;
  $('vplates').innerHTML = '';
}

export function showPlates(list, n) {
  hidePlates();
  if (list.length < 2) return;
  V.plates = list;
  const row = $('vplates');
  for (const p of [null, ...list]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.plate = p ? p.n : '';
    if (p && p.picture) {
      const im = document.createElement('img');
      im.src = p.picture;
      im.alt = '';
      b.append(im);
    }
    b.append(p ? String(p.n) : 'All');
    b.title = p ? `Plate ${p.n}${p.name ? ': ' + p.name : ''}` : 'All plates';
    b.setAttribute('aria-label', b.title);
    b.onclick = () => choosePlate(p ? p.n : null);
    row.append(b);
  }
  row.hidden = false;
  mark(n);
}

// The camera frames what is left under the row, whose height depends on how it wraps.
function watchHeight() {
  new ResizeObserver(() => {
    const h = $('vplates').offsetHeight;
    $('viewer').style.setProperty('--plates-h', h ? h + 4 + 'px' : '0px');
    resize();
    if (V.models.length) frameAll(true);
  }).observe($('vplates'));
}

export async function choosePlate(n) {
  const old = V.models[0];
  if (!old || V.models.length > 1 || !V.plates.length) return;
  if (n && !V.plates.some((p) => p.n === n)) return;
  const token = ++V.loadToken;
  mark(n);
  // a queue item's address too: a reload or a shared link must show this plate, not the item's
  if (/^#[mq]\//.test(location.hash)) history.replaceState(null, '', plateHash(old.path, n));
  if ((old.plate || null) === n) { $('vload').hidden = true; return; }
  let md;
  try {
    md = await loadModel(old.path, token, '', null, n);
  } catch (e) {
    if (token !== V.loadToken) return;
    $('vload').hidden = true;
    mark(old.plate);
    if (location.hash.startsWith('#m/')) history.replaceState(null, '', plateHash(old.path, old.plate));
    toast('Could not load that plate: ' + e.message, 5000);
    return;
  }
  if (!md || token !== V.loadToken) return;
  md.colours = old.colours;
  md.scale = old.scale;
  followQueue(md);
  disposeModel(old);
  V.models = [md];
  V.selSlotIdx = 0;
  V.scene.add(md.root);
  applyColours(md);
  layout(true);
  $('vload').hidden = true;
  measureReset();
  arHide();
  refreshPanels();
  viewerCanLine(md.path, n);
}

export function wire() { watchHeight(); }
