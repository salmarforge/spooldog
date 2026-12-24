// Sliced G-code files: the line a card shows ("2 h 14 m · 38 g · 0.2 mm · printer") and a small sheet with the
// slicer's picture and the file's facts, and the way into the Layers view (gcodeview.js, loaded when asked).

import { enc, thumbUrl, fmtSize, fmtMin } from './utils.js';
import { toast } from './ui.js';
import { leaveCloses } from './backcloses.js';

export function gcodeLine(f) {
  if (!f) return '';
  return [
    f.time ? fmtMin(f.time / 60) : '',
    f.grams ? `${Math.round(f.grams)} g` : '',
    f.layer ? `${f.layer} mm` : '',
    f.printer || '',
  ].filter(Boolean).join(' · ');
}

function row(dl, label, value) {
  if (!value) return;
  const dt = document.createElement('dt');
  dt.textContent = label;
  const dd = document.createElement('dd');
  if (typeof value === 'string') dd.textContent = value;
  else dd.append(value);
  dl.append(dt, dd);
}

export const showLayers = (item) => import('./gcodeview.js').then((m) => m.openLayers(item))
  .catch(() => toast('Could not open the layer view.'));

export async function openGcode(item) {
  let f = item.facts;
  if (!f) {
    try {
      const r = await fetch('/api/gcode?path=' + enc(item.path));
      if (r.ok) f = (await r.json()).facts;
    } catch { /* the sheet shows what it has */ }
  }
  f = f || {};
  const d = document.createElement('dialog');
  d.className = 'dlg gsheet';
  const form = document.createElement('form');
  form.method = 'dialog';
  const h = document.createElement('h3');
  h.textContent = item.name;

  const pic = document.createElement('div');
  pic.className = 'gs-pic';
  if (f.picture) {
    const im = document.createElement('img');
    im.src = thumbUrl(item.path, item.v);
    im.alt = '';
    pic.append(im);
  } else {
    pic.textContent = 'No picture in this file';
  }

  const dl = document.createElement('dl');
  dl.className = 'gs-facts';
  row(dl, 'Print time', f.time ? fmtMin(f.time / 60) : '');
  if (f.filaments && f.filaments.length) {
    const box = document.createElement('div');
    box.className = 'gs-fils';
    for (const x of f.filaments) {
      const s = document.createElement('span');
      s.className = 'gs-fil';
      const dot = document.createElement('i');
      if (x.colour) dot.style.background = x.colour;
      s.append(dot, [x.type, x.g != null ? `${x.g.toFixed(1)} g` : '', x.mm != null ? `${(x.mm / 1000).toFixed(2)} m` : '']
        .filter(Boolean).join(' · '));
      box.append(s);
    }
    row(dl, f.filaments.length > 1 ? 'Filaments' : 'Filament', box);
  } else {
    row(dl, 'Filament', f.grams ? `${f.grams} g` : '');
  }
  row(dl, 'Layer height', f.layer ? `${f.layer} mm` : '');
  row(dl, 'Nozzle', f.nozzle ? `${f.nozzle} mm` : '');
  row(dl, 'Printer', f.printer || '');
  row(dl, 'Sliced with', f.slicer || '');
  row(dl, 'File size', item.size ? fmtSize(item.size) : '');
  const silent = !f.time && !f.grams && !(f.filaments || []).some((x) => x.g != null || x.mm != null);

  const btns = document.createElement('div');
  btns.className = 'dbtns';
  const close = document.createElement('button');
  close.type = 'submit';
  close.textContent = 'Close';
  const dlw = document.createElement('a');
  dlw.className = 'gs-dl';
  dlw.href = '/raw?path=' + enc(item.path);
  dlw.textContent = 'Download';
  const layers = document.createElement('button');
  layers.type = 'button';
  layers.className = 'go';
  layers.textContent = 'Layers';
  layers.onclick = () => { d.close(); showLayers(item); };
  btns.append(close, dlw, layers);
  form.append(h, pic, dl, btns);
  if (silent) {
    const p = document.createElement('p');
    p.textContent = 'This file does not say how long it prints or how much filament it uses.';
    btns.before(p);
  }
  d.append(form);
  document.body.append(d);
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => d.remove();
  d.showModal();
  leaveCloses(d);
  close.focus();
}
