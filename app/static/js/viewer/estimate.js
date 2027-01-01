// Model viewer: print estimates, profiles and presets.

import { qpost } from '../api.js';
import { openConvertSheet } from '../convert.js';
import { aiPresetTipText, openOrcaModal } from '../orca-modal.js';
import { ORCA_FIELDS } from '../orca-schema.js';
import { ask, toast } from '../ui.js';
import {
  profileCatalog, $, layerBounds, profileMath, slicerDocUrl, isMinis, isPack, fmtMin, fmtEst,
  defaultLayerFor, loadSettings, enc, hasSlicer,
} from '../utils.js';
import { V } from './state.js';

// ------------------------------------------------------------------ Viewer Queue Pane, Estimates & Model History
const estimates = new Map();
let estLastModel = '';
let estDraft = null;   // full OrcaSlicer draft (quick 5 fields + any advanced modal overrides)

function isSavedPreset(id) {
  return (profileCatalog().presets || []).some((p) => p.id === id);
}

function findProfile(id) {
  const cat = profileCatalog();
  return cat.presets.find((p) => p.id === id)
    || cat.universal.find((p) => p.id === id)
    || cat.universal.find((p) => p.id === 'everyday')
    || cat.universal[0];
}

function ratioForProfile(p) {
  const cat = profileCatalog();
  if (p && p.layer_ratio) return p.layer_ratio;
  const base = p && p.base ? cat.universal.find((u) => u.id === p.base) : null;
  return (base && base.layer_ratio) || 0.5;
}

function cloneProfileDraft(p) {
  const out = Object.assign({}, p || {});
  out.extra = Object.assign({}, (p && p.extra) || {});
  return out;
}

function populateProfiles(preferred) {
  const sel = $('estProfile');
  if (!sel) return;
  const cat = profileCatalog();
  const prev = preferred || sel.value || 'everyday';
  sel.innerHTML = '';
  const ug = document.createElement('optgroup');
  ug.label = 'Universal profiles';
  for (const p of cat.universal) {
    const o = document.createElement('option');
    o.value = p.id;
    o.textContent = `${p.name} (${p.layer_height.toFixed(2)} mm · ${p.walls}w · ${p.infill}%${p.supports !== 'off' ? ' · ' + p.supports : ''})`;
    ug.append(o);
  }
  sel.append(ug);
  if (cat.presets && cat.presets.length) {
    const pg = document.createElement('optgroup');
    pg.label = 'Saved presets';
    for (const p of cat.presets) {
      const o = document.createElement('option');
      o.value = p.id;
      o.textContent = `${p.name} (${p.nozzle} mm / ${p.layer_height.toFixed(2)} mm)`;
      pg.append(o);
    }
    sel.append(pg);
  }
  const has = Array.from(sel.options).some((o) => o.value === prev);
  sel.value = has ? prev : 'everyday';
}

function countAdvancedOverrides(draft, base) {
  if (!draft || !base) return 0;
  const quick = new Set(['nozzle', 'layer_height', 'infill', 'walls', 'supports']);
  let n = 0;
  for (const f of ORCA_FIELDS) {
    if (f.pkey && quick.has(f.pkey)) continue;
    const cur = f.pkey ? draft[f.pkey] : (draft.extra && draft.extra[f.key]);
    const orig = f.pkey ? base[f.pkey] : (base.extra && base.extra[f.key]);
    const s1 = cur == null ? '' : String(cur);
    const s2 = orig == null ? '' : String(orig);
    if (s1 !== s2) n++;
  }
  const known = new Set(ORCA_FIELDS.map((f) => f.key));
  for (const k of new Set([...Object.keys(draft.extra || {}), ...Object.keys(base.extra || {})])) {
    if (known.has(k)) continue;
    if (String((draft.extra || {})[k] ?? '') !== String((base.extra || {})[k] ?? '')) n++;
  }
  return n;
}

function updateEstMath() {
  const out = $('estMath');
  if (!out) return;
  const n = Number($('estNozzle').value) || 0.4;
  const [lo, hi] = layerBounds(n);
  const inp = $('estLayer');
  inp.min = String(lo);
  inp.max = String(hi);
  const m = profileMath(n, Number(inp.value));
  const fl = (estDraft && estDraft.first_layer_height != null) ? estDraft.first_layer_height : m.initHeight;
  const tz = (estDraft && estDraft.support_top_z != null) ? estDraft.support_top_z : m.supportZ;
  out.textContent = `Auto line widths: ${m.lineWidth} mm · outer ${m.outerWall} mm · first layer ${fl} mm / ${m.initWidth} mm · support Z ${tz} mm`;
  const p = findProfile($('estProfile').value);
  const adv = countAdvancedOverrides(estDraft, p);
  $('estMoreBtn').textContent = adv ? `All OrcaSlicer settings… (${adv})` : 'All OrcaSlicer settings…';
  const tip = $('estTip');
  if (tip) {
    tip.textContent = '';
    const l1 = document.createElement('span');
    l1.append('Slices through your connected ', Object.assign(document.createElement('b'), { textContent: 'OrcaSlicer' }), ' (local or web server) · ', docAnchor('Setup guide'));
    const l2 = document.createElement('span');
    l2.textContent = aiPresetTipText();
    tip.append(l1, l2);
  }
}

function syncQuickInputsFromDraft() {
  if (!estDraft) return;
  $('estNozzle').value = String(estDraft.nozzle || 0.4);
  $('estLayer').value = Number(estDraft.layer_height || 0.2).toFixed(2);
  $('estInfill').value = String(estDraft.infill ?? 15);
  $('estWalls').value = String(estDraft.walls ?? 2);
  $('estSupports').value = estDraft.supports || 'off';
  const pn = $('estPresetNote');
  if (estDraft.notes) { pn.textContent = estDraft.notes; pn.hidden = false; } else { pn.textContent = ''; pn.hidden = true; }
  $('estUpdatePreset').hidden = !isSavedPreset($('estProfile').value);
  updateEstMath();
}

function syncTuneFromProfile() {
  const p = findProfile($('estProfile').value);
  if (!p) return;
  estDraft = cloneProfileDraft(p);
  syncQuickInputsFromDraft();
}

function readQuickIntoDraft() {
  const p = findProfile($('estProfile').value) || {};
  if (!estDraft) estDraft = cloneProfileDraft(p);
  const nozzle = Number($('estNozzle').value) || 0.4;
  const [lo, hi] = layerBounds(nozzle);
  estDraft.nozzle = nozzle;
  estDraft.layer_height = Math.round(Math.max(lo, Math.min(hi, Number($('estLayer').value) || p.layer_height || 0.2)) * 100) / 100;
  estDraft.infill = Math.max(0, Math.min(100, Math.round(Number($('estInfill').value) || 0)));
  estDraft.walls = Math.max(1, Math.min(12, Math.round(Number($('estWalls').value) || 1)));
  estDraft.supports = $('estSupports').value || 'off';
  return estDraft;
}

function currentTune() {
  const p = findProfile($('estProfile').value);
  if (!p) return null;
  const d = readQuickIntoDraft();
  const base = cloneProfileDraft(p);
  const out = {};
  if (Math.abs((d.nozzle || 0.4) - (base.nozzle || 0.4)) > 1e-4) out.nozzle = d.nozzle;
  if (Math.abs((d.layer_height || 0.2) - (base.layer_height || 0.2)) > 1e-4) out.layer_height = d.layer_height;
  for (const f of ORCA_FIELDS) {
    if (!f.pkey || f.pkey === 'layer_height') continue;
    const cur = d[f.pkey];
    const orig = base[f.pkey];
    const s1 = cur == null ? '' : String(cur);
    const s2 = orig == null ? '' : String(orig);
    if (s1 !== s2) out[f.pkey] = cur == null ? null : cur;
  }
  const exDiff = {};
  for (const k of new Set([...Object.keys(d.extra || {}), ...Object.keys(base.extra || {})])) {
    const v1 = (d.extra || {})[k];
    const v2 = (base.extra || {})[k];
    if (String(v1 ?? '') !== String(v2 ?? '')) exDiff[k] = v1 == null ? '' : String(v1);
  }
  if (Object.keys(exDiff).length) out.extra = d.extra || {};
  return Object.keys(out).length ? out : null;
}

const estKey = (md) => `${md.path}|${md.plate || ''}|${md.scale}|${$('estProfile').value}|${JSON.stringify(currentTune() || '')}`;
export const estFor = (md) => estimates.get(estKey(md));

function docAnchor(label = 'How to set up a slicer', url = slicerDocUrl()) {
  const a = document.createElement('a');
  a.className = 'doclink';
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener';
  a.textContent = label;
  return a;
}

export function showEstimate(md) {
  if (md && estLastModel !== md.path) {
    estLastModel = md.path;
    populateProfiles(isMinis(md.path) ? 'fine' : 'everyday');
    syncTuneFromProfile();
  } else {
    populateProfiles($('estProfile').value);
    if (!estDraft) syncTuneFromProfile();
    else updateEstMath();
  }
  const e = estFor(md);
  const hidePick = !!(e && e.profile === 'project');
  $('estProfile').hidden = hidePick;
  $('estTuneBtn').hidden = hidePick;
  $('convertBtn').hidden = !(md && !md.draft && /\.3mf$/i.test(md.path) && !isPack(md));
  if (hidePick) {
    $('estTune').hidden = true;
    $('estTuneBtn').setAttribute('aria-expanded', 'false');
  }
  writeEstimate($('estOut'), e);
}

function writeEstimate(out, e) {
  out.classList.remove('est-err');
  if (!e) { out.textContent = ''; return; }
  if (e.state === 'unconfigured' || e.state === 'error' || e.state === 'unavailable') out.classList.add('est-err');
  out.textContent = '';
  if (e.state === 'unconfigured') {
    out.append(
      (e.error || 'No slicer helper is set up on this install.') + ' Connect OrcaSlicer (local or self-hosted web server) to estimate unsliced models — ',
      docAnchor('How to set up a slicer', e.doc || slicerDocUrl()),
      '.',
    );
    return;
  }
  if (e.state === 'pending') out.append(`Working out the estimate in OrcaSlicer… ${e.queued_ahead ? e.queued_ahead + ' ahead of it · ' : ''}about a minute.`);
  else if (e.state === 'ready' && e.profile === 'project') {
    const parts = (e.per_g || []).map((g, i) => (g > 0 ? `head ${i + 1}: ${Math.round(g)} g` : '')).filter(Boolean).join(', ');
    const detail = [parts, e.changes != null ? `${e.changes} colour changes` : ''].filter(Boolean).join('; ');
    out.append(`≈ ${Math.round(e.grams)} g · ${fmtMin(e.minutes)} for this multicolour print as it is saved${detail ? ` (${detail})` : ''}. Estimate only: nothing is sent to the printer.`);
  } else if (e.state === 'ready' && e.plate && e.profile === 'file') {
    out.append(`≈ ${fmtEst(e)} for plate ${e.plate}, as it was sliced in the file. Estimate only: nothing is sent to the printer.`);
  } else if (e.state === 'ready') {
    const fb = e.fallback ? ' (sliced from the mesh using the chosen profile)' : '';
    out.append(`≈ ${fmtEst(e)} ${e.plate ? `for plate ${e.plate}` : 'per copy'}, printed in one colour${fb}. Estimate only: nothing is sent to the printer.`);
  } else if (e.state === 'unavailable') {
    out.append(
      'The OrcaSlicer helper is not answering right now, so there is no estimate. Check that it is running (',
      docAnchor('Slicer setup guide', e.doc || slicerDocUrl()),
      ').',
    );
  } else out.append('Could not work out the estimate: ' + (e.error || 'unknown'));
}

export function wire() {

  $('estProfile').onchange = () => {
    syncTuneFromProfile();
    if (V.models[V.active]) showEstimate(V.models[V.active]);
  };
  $('estTuneBtn').onclick = () => {
    const open = $('estTune').hidden;
    $('estTune').hidden = !open;
    $('estTuneBtn').setAttribute('aria-expanded', String(open));
    if (open) updateEstMath();
  };
  $('estMoreBtn').onclick = () => {
    const p = findProfile($('estProfile').value);
    const cur = readQuickIntoDraft();
    openOrcaModal({
      profile: p,
      values: cur,
      onApply: (next) => {
        estDraft = next;
        syncQuickInputsFromDraft();
        if (V.models[V.active]) showEstimate(V.models[V.active]);
      },
      onSaved: (newId) => {
        populateProfiles(newId);
        syncTuneFromProfile();
        if (V.models[V.active]) showEstimate(V.models[V.active]);
      },
    });
  };
  $('estNozzle').onchange = () => {
    const p = findProfile($('estProfile').value);
    const n = Number($('estNozzle').value) || 0.4;
    $('estLayer').value = defaultLayerFor(n, ratioForProfile(p)).toFixed(2);
    readQuickIntoDraft();
    updateEstMath();
    if (V.models[V.active]) showEstimate(V.models[V.active]);
  };
  for (const id of ['estLayer', 'estInfill', 'estWalls', 'estSupports']) {
    $(id).addEventListener('change', () => {
      readQuickIntoDraft();
      updateEstMath();
      if (V.models[V.active]) showEstimate(V.models[V.active]);
    });
  }
  $('estResetTune').onclick = () => {
    syncTuneFromProfile();
    if (V.models[V.active]) showEstimate(V.models[V.active]);
  };
  const savePresetPayload = (name, existingId = '') => {
    const p = findProfile($('estProfile').value);
    const d = readQuickIntoDraft();
    const base = (p && (p.base || p.id)) || 'everyday';
    const body = Object.assign({}, d, { name, base });
    if (existingId) body.id = existingId;
    else delete body.id;
    delete body.description;
    delete body.layer_ratio;
    body.notes = String(d.notes || '').trim();
    body.extra = Object.assign({}, d.extra || {});
    return body;
  };
  $('estSavePreset').onclick = async () => {
    const name = await ask({
      title: 'Save OrcaSlicer preset',
      placeholder: 'Name, e.g. Minis 0.08 (0.2 nozzle)',
      ok: 'Save preset',
    });
    if (!name || !name.trim()) return;
    try {
      const r = await qpost('/api/presets', savePresetPayload(name.trim()));
      await loadSettings();
      populateProfiles(r.preset && r.preset.id);
      syncTuneFromProfile();
      toast(`Saved preset “${name.trim()}”.`);
      if (V.models[V.active]) showEstimate(V.models[V.active]);
    } catch (e) { toast('Could not save preset: ' + e.message); }
  };
  $('estUpdatePreset').onclick = async () => {
    const p = findProfile($('estProfile').value);
    if (!p || !isSavedPreset(p.id)) return;
    try {
      await qpost('/api/presets/' + enc(p.id), savePresetPayload(p.name, p.id));
      await loadSettings();
      populateProfiles(p.id);
      syncTuneFromProfile();
      toast(`Updated preset “${p.name}”.`);
      if (V.models[V.active]) showEstimate(V.models[V.active]);
    } catch (e) { toast('Could not update preset: ' + e.message); }
  };
  const runEstimate = async () => {
    const md = V.models[V.active];
    if (!md) return;
    const k = estKey(md);
    if (!hasSlicer()) {
      estimates.set(k, { state: 'unconfigured', error: 'No slicer helper is set up on this install.', doc: slicerDocUrl() });
      showEstimate(md);
      return;
    }
    const prev = estimates.get(k);
    if (prev && prev.state === 'pending') return;
    const profile = $('estProfile').value;
    const tune = currentTune();
    estimates.set(k, { state: 'pending' });
    showEstimate(md);
    try {
      const payload = { path: md.path, scale: md.scale, profile, retry: !!(prev && prev.state === 'error') };
      if (tune) payload.tune = tune;
      if (md.plate) payload.plate = md.plate;
      const of = md.plate ? `&path=${enc(md.path)}&plate=${md.plate}` : '';
      let r = await qpost('/api/estimate', payload);
      while (r.state === 'pending') {
        estimates.set(k, r);
        if (V.models[V.active] === md) showEstimate(md);
        await new Promise((res) => setTimeout(res, 3000));
        r = await (await fetch('/api/estimate?id=' + r.id + of)).json();
      }
      estimates.set(k, r);
    } catch (e) { estimates.set(k, { state: 'error', error: e.message }); }
    if (V.models[V.active] === md) showEstimate(md);
  };
  $('estBtn').onclick = () => runEstimate();
  $('convertBtn').onclick = () => { const md = V.models[V.active]; if (md) openConvertSheet(md.path, md.plate); };
}
