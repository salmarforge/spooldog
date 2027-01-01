// "Can I print this now?": the line on a model (loaded, on the shelf, or what is missing) in the filtered grid,
// the details panel and the viewer.

import { $, enc, isCad } from './utils.js';

// The line itself; short on a card, where the whole sentence is its tooltip too.
export function canLine(can, card) {
  const d = document.createElement('div');
  d.className = `canline can-${can.state}` + (card ? ' can-card' : '') + (can.big ? ' can-big' : '');
  if (can.state === 'missing') {
    for (const hex of can.lack) {
      const dot = document.createElement('i');
      dot.className = 'can-dot';
      dot.style.background = hex;
      d.append(dot);
    }
  }
  d.append(can.text);
  d.title = can.text;
  return d;
}

// While models are still being read, say so and offer to look again.
export function canNote(main, data, redo) {
  if (!data.checking) return;
  const p = document.createElement('p');
  p.className = 'can-note';
  p.setAttribute('role', 'status');
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'fchip';
  b.textContent = 'Check again';
  b.onclick = redo;
  p.append(`Still checking ${data.checking.toLocaleString('en-US')} model${data.checking === 1 ? '' : 's'}. `, b);
  main.append(p);
}

export async function showCanLine(into, path, live, plate = null) {
  into.textContent = '';
  if (!path || isCad(path)) return;
  try {
    // Each answer waits a few seconds on the server while the model is read.
    for (let tries = 0; tries < 5; tries++) {
      const r = await fetch('/api/canprint?path=' + enc(path) + (plate ? '&plate=' + plate : ''));
      if (!r.ok || !live()) break;
      const d = await r.json();
      if (!live()) return;
      if (d.can) into.replaceChildren(canLine(d.can));
      else if (d.checking) into.replaceChildren(note('Still checking...'));
      else into.textContent = '';
      if (!d.checking) return;
      await new Promise((done) => setTimeout(done, 2000));
      if (!live()) return;
    }
  } catch { /* no line is better than a wrong one */ }
  if (live() && into.querySelector('.can-checking')) into.textContent = '';
}

function note(text) {
  const d = document.createElement('div');
  d.className = 'canline can-checking';
  d.setAttribute('role', 'status');
  d.textContent = text;
  return d;
}

let shown = 0;
export function viewerCanLine(path, plate) {
  const t = ++shown;
  showCanLine($('vcan'), path, () => t === shown, plate);
}
