// Similar models: the closest by shape (/api/similar), in the viewer and at the end of a project's page.

import { $, enc, viewHash, thumbUrl, fmtSize, stem } from './utils.js';
import { card } from './ui.js';
import { hidQ } from './filters.js';

const SHAPED = /\.(stl|obj|3mf|amf)$/i;
const NOTES = {
  never: 'Shapes are compared once the library has been checked for duplicates.',
  unread: 'This file’s shape is not known yet. Check the library for duplicates again.',
  none: 'Nothing else in the library to compare with.',
  failed: 'Could not look for similar models.',
};

export const hasShape = (path) => SHAPED.test(path);

async function fetchSimilar(path) {
  try {
    const r = await fetch('/api/similar?path=' + enc(path) + hidQ());
    if (!r.ok) throw new Error(r.status);
    return await r.json();
  } catch {
    return { state: 'failed', items: [] };
  }
}

const simCard = (m) => {
  const c = card({ href: viewHash(m.path), thumb: thumbUrl(m.path, m.v), name: stem(m.name), sub: fmtSize(m.size), icon: 'model' });
  c.title = m.path;
  return c;
};

// The viewer's pane.
let shown = '';
export async function buildSimilarPane(path) {
  const box = $('simRow');
  if (shown === path && box.querySelector('.card')) return;
  shown = path;
  box.textContent = 'Looking…';
  const d = await fetchSimilar(path);
  if (shown !== path) return;
  box.textContent = '';
  if (d.items.length) { box.append(...d.items.map(simCard)); box.scrollLeft = 0; return; }
  const p = document.createElement('p');
  p.className = 'snote';
  p.textContent = NOTES[d.state === 'ok' ? 'none' : d.state];
  box.append(p);
  if (d.state === 'never' || d.state === 'unread') {
    const a = document.createElement('a');
    a.className = 'mini';
    a.href = '#dupes';
    a.textContent = 'Open Duplicates';
    box.append(a);
  }
  shown = '';      // asked again next time
}

// A row at the end of a project's page, for its largest model. Nothing is added when there is nothing to show.
export async function similarSection(main, data) {
  const path = data.path || '';
  const models = (data.models || []).filter((m) => hasShape(m.path));
  if (!path.includes('/') || !models.length) return;
  const mark = main.firstElementChild;       // gone once the page is drawn again
  const d = await fetchSimilar(models.reduce((a, b) => (b.size > a.size ? b : a)).path);
  const here = new Set(models.map((m) => m.path));
  const items = d.items.filter((m) => !here.has(m.path));
  if (!items.length || !mark || mark.parentNode !== main) return;
  const sec = document.createElement('div');
  sec.className = 'home-sec';
  sec.innerHTML = '<div class="home-head"><h2>Similar models</h2></div><div class="hrow-wrap"><div class="hrow home-grid"></div></div>';
  sec.querySelector('.hrow').append(...items.map(simCard));
  main.append(sec);
}
