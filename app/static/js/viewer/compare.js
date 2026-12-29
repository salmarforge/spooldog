// Model viewer: the second model and its picker (loaded when first opened).

import { state, RECENT_KEY } from '../api.js';
import { toast, card, section, emptyState } from '../ui.js';
import { $, thumbUrl, baseName, fmtSize, parentOf, enc } from '../utils.js';
import { applyColours } from './colours.js';
import { loadModel, disposeModel } from './load.js';
import { refreshPanels } from './panels.js';
import { layout } from './size.js';
import { V, later } from './state.js';

async function addCompare(path) {
  $('picker').hidden = true;
  history.back();
  const token = V.loadToken;
  let md;
  try { md = await loadModel(path, token); }
  catch (e) {
    if (token !== V.loadToken) return;      // stepped on: the loading bar is the new model's
    toast('Could not load: ' + e.message);
    $('vload').hidden = true;
    return;
  }
  if (!md || token !== V.loadToken) return;
  if (V.models[1]) disposeModel(V.models.pop());
  V.models.push(md);
  V.scene.add(md.root);
  applyColours(md);
  V.active = 1;
  layout(true);
  $('vload').hidden = true;
  refreshPanels();
  later.followActive();
}

function pickerCard(path, v, sub) {
  return card({ thumb: thumbUrl(path, v), name: baseName(path), sub, icon: 'model', onclick: () => addCompare(path) });
}

export function openPicker() {
  $('picker').hidden = false;
  $('pkq').value = '';
  history.pushState(null, '', location.hash);
  renderPickerHome();
  $('pkq').focus();
}

function renderPickerHome() {
  const body = $('pkBody');
  body.innerHTML = '';
  const here = V.models[0] ? V.models[0].path : '';
  const sib = (state.lastList && state.lastList.models ? state.lastList.models : []).filter((m) => m.path !== here);
  const s1 = section('In this folder', sib.map((m) => pickerCard(m.path, m.v, fmtSize(m.size))));
  if (s1) body.append(s1);
  let recent = [];
  try { recent = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((p) => p !== here && !sib.some((m) => m.path === p)); } catch { /* ignore */ }
  const s2 = section('Recently opened', recent.map((p) => pickerCard(p, '', parentOf(p))));
  if (s2) body.append(s2);
  if (!s1 && !s2) {
    body.append(emptyState({ icon: 'search', title: 'Compare models side by side', text: 'Search for another model to place next to this one.' }));
  }
}

// Compare picker search & close
let pkTimer = null;
$('pkq').addEventListener('input', () => {
  clearTimeout(pkTimer);
  pkTimer = setTimeout(async () => {
    const q = $('pkq').value.trim();
    if (!q) { renderPickerHome(); return; }
    const body = $('pkBody');
    try {
      const data = await (await fetch('/api/search?q=' + enc(q))).json();
      if ($('pkq').value.trim() !== q) return;      // an answer to what is no longer typed
      body.innerHTML = '';
      const s = section('Matches', (data.results || []).filter((x) => x.kind === 'model').map((x) => pickerCard(x.path, x.v, parentOf(x.path))));
      if (s) body.append(s);
      else body.append(emptyState({ icon: 'search', title: 'No models found', text: `Nothing matched “${q}”.` }));
    } catch {
      toast('Search failed. Try again.');
    }
  }, 250);
});
