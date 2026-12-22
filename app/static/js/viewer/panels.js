// Model viewer: the side panel, compare pills and the toolbar buttons.

import { updateStar } from '../sheets.js';
import { sure, toast } from '../ui.js';
import { buildSimilarPane } from '../similar.js';
import { $, stem, mm } from '../utils.js';
import { buildColourPane } from './colours.js';
import { updateCut } from './cut.js';
import { disposeModel } from './load.js';
import { buildRefsPane, refsBadge } from './photos.js';
import { buildQueuePane } from './queue-pane.js';
import { syncToolButtons, resize, frameAll } from './scene.js';
import { buildSizePane, layout } from './size.js';
import { V, isSideDrawer, scaledSize, later } from './state.js';

// ------------------------------------------------------------------ Panels & Reference Photos
const PANES = {
  colour: ['pColour', 'tColour'],
  size: ['pSize', 'tSize'],
  cut: ['pCut', null],
  refs: ['pRefs', 'tRefs'],
  queue: ['pQueue', 'tQueue'],
  similar: ['pSimilar', 'tSimilar'],
};

export function openPanel(name) {
  if (V.models[V.active] && V.models[V.active].draft && (name === 'refs' || name === 'queue' || name === 'similar')) return;
  V.openPane = V.openPane === name ? null : name;
  if (V.openPane) arHide();      // the AR sheet sits where the panel opens
  for (const [k, [pane, btn]] of Object.entries(PANES)) {
    $(pane).hidden = k !== V.openPane;
    if (btn) {
      $(btn).classList.toggle('on', k === V.openPane);
      $(btn).setAttribute('aria-expanded', String(k === V.openPane));
    }
  }
  $('panel').hidden = !V.openPane;
  $('vinfo').hidden = !!V.openPane && !isSideDrawer();
  syncToolButtons();
  refreshPanels();
  resize();
  if (V.models.length) frameAll(true);
}

export function refreshPanels() {
  if (V.openPane === 'colour') buildColourPane();
  if (V.openPane === 'size') buildSizePane();
  if (V.openPane === 'cut') updateCut();
  if (V.openPane === 'queue') buildQueuePane();
  if (V.openPane === 'refs') buildRefsPane();
  if (V.openPane === 'similar' && V.models[V.active]) buildSimilarPane(V.models[V.active].path);
  refsBadge();
}

// ------------------------------------------------------------------ Compare & Picker
function renderPills() {
  const p = $('vpills');
  p.hidden = V.models.length < 2;
  if (V.models.length < 2) return;
  p.innerHTML = '';
  V.models.forEach((md, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'pill' + (i === V.active ? ' on' : '');
    const s = scaledSize(md);
    b.textContent = `${'AB'[i]}: ${stem(md.name || md.path)} · ${mm(s.z)} mm`;
    b.onclick = () => { V.active = i; V.selSlotIdx = 0; layout(false); refreshPanels(); if (!md.draft) updateStar(md.path); };
    p.append(b);
  });
  const x = document.createElement('button');
  x.type = 'button';
  x.className = 'pill x';
  x.textContent = '✕';
  x.title = 'Stop comparing';
  x.setAttribute('aria-label', 'Remove second model');
  x.onclick = () => {
    const b = V.models.pop();
    disposeModel(b);
    V.active = 0;
    layout(true);
    refreshPanels();
    if (V.models[0] && !V.models[0].draft) updateStar(V.models[0].path);
  };
  p.append(x);
}

export function arHide() {
  $('arbar').hidden = true;
  clearInterval(V.arJob && V.arJob.timer);
  V.arJob = null;
}

later.openPanel = openPanel;
later.renderPills = renderPills;

export function wire() {
  $('tColour').onclick = () => openPanel('colour');
  $('tSize').onclick = () => openPanel('size');
  $('tSimilar').onclick = () => openPanel('similar');
  $('tRefs').onclick = () => openPanel('refs');
  $('tAR').onclick = () => {
    if (!V.localFile) { import('./ar.js').then((m) => m.startAR()); return; }
    if ($('tKeep').hidden) { toast('AR works for STL, 3MF and OBJ files.', 4000); return; }
    sure({
      title: 'Add to the library first?',
      text: 'AR is made by your Spooldog server from a file in the library.',
      ok: 'Add and show in AR',
    }).then((yes) => { if (yes) import('./local.js').then((m) => m.keep({ ar: true })); });
  };
  $('arcancel').onclick = arHide;
  $('argo').addEventListener('message', (e) => {
    if (e.data === '_apple_ar_quicklook_button_tapped') { arHide(); openPanel('queue'); $('qadd').click(); }
  });
}
