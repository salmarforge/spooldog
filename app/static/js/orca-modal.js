// Full-screen OrcaSlicer settings modal (Quality, Strength, Speed, Support, Multimaterial, Others)
// with live search, auto-calculated math indicators (✦), per-field revert (↺), custom Orca keys,
// preset notes, and direct Save / Update preset actions.

import { ORCA_TABS, ORCA_FIELDS, ORCA_BY_KEY } from './orca-schema.js';
import {
  cfg, enc, loadSettings, slicerDocUrl, profileCatalog, layerBounds, defaultLayerFor, usedLayer, profileMath,
} from './utils.js';
import { state, qpost } from './api.js';
import { ask, toast } from './ui.js';
import { backCloses } from './backcloses.js';

let modalEl = null;

function agentSummary() {
  const liveAgents = (state.queueData && Array.isArray(state.queueData.agents)) ? state.queueData.agents : null;
  const askAgents = (cfg.agents || []).filter((a) => (a.perms || []).includes('ask'));
  if (!askAgents.length) return { kind: 'none', name: '' };
  const first = askAgents[0];
  const alive = liveAgents ? liveAgents.some((a) => a.id === first.id && a.alive) : false;
  return { kind: alive ? 'online' : 'offline', name: first.name || 'your assistant' };
}

export function aiPresetTipText() {
  const ag = agentSummary();
  if (ag.kind === 'online') {
    return `Rather not tune by hand? Ask ${ag.name} below—it reads your print photos and notes and can build or refine OrcaSlicer presets for you automatically.`;
  }
  if (ag.kind === 'offline') {
    return `Rather not tune by hand? ${ag.name} can build and tune OrcaSlicer presets from your print photos and notes once its helper is running.`;
  }
  return 'Rather not tune by hand? Connect an AI assistant (such as Claude) under Setup → Agents to build and refine OrcaSlicer presets from your print photos and notes.';
}

function parseExtraText(raw) {
  const out = {};
  for (const line of String(raw || '').split(/\r?\n/)) {
    const t = line.trim();
    if (!t || t.startsWith('#')) continue;
    const i = t.indexOf('=');
    if (i <= 0) continue;
    const k = t.slice(0, i).trim();
    const v = t.slice(i + 1).trim();
    if (/^[a-z0-9_]{1,64}$/.test(k) && v !== '') out[k] = v;
  }
  return out;
}

function formatExtraText(obj) {
  if (!obj || typeof obj !== 'object') return '';
  return Object.entries(obj)
    .filter(([k]) => !ORCA_BY_KEY[k])
    .map(([k, v]) => `${k}=${v}`)
    .join('\n');
}

function isSaved(id) {
  return (profileCatalog().presets || []).some((p) => p.id === id);
}

function baseRatio(profile) {
  const cat = profileCatalog();
  if (profile && profile.layer_ratio) return profile.layer_ratio;
  const u = profile && profile.base ? cat.universal.find((x) => x.id === profile.base) : null;
  return (u && u.layer_ratio) || 0.5;
}

// Read current value for a schema field from a draft state object
function getFieldVal(draft, f) {
  if (f.pkey) return draft[f.pkey];
  return draft.extra && Object.prototype.hasOwnProperty.call(draft.extra, f.key) ? draft.extra[f.key] : '';
}

function setFieldVal(draft, f, val) {
  if (f.pkey) {
    if (val === '' || val === null || val === undefined) delete draft[f.pkey];
    else draft[f.pkey] = val;
    return;
  }
  if (!draft.extra) draft.extra = {};
  if (val === '' || val === null || val === undefined) delete draft.extra[f.key];
  else draft.extra[f.key] = String(val);
}

function fieldChanged(draft, base, f) {
  const cur = getFieldVal(draft, f);
  const orig = getFieldVal(base, f);
  if (f.type === 'checkbox') {
    const b1 = cur === true || cur === '1';
    const b2 = orig === true || orig === '1';
    return b1 !== b2;
  }
  const s1 = cur == null ? '' : String(cur);
  const s2 = orig == null ? '' : String(orig);
  return s1 !== s2;
}

function cloneDraft(src) {
  const out = Object.assign({}, src);
  out.extra = Object.assign({}, (src && src.extra) || {});
  return out;
}

function buildSavePayload(draft, baseProfile, name, existingId = '') {
  const body = Object.assign({}, draft, {
    name,
    base: (baseProfile && (baseProfile.base || baseProfile.id)) || 'everyday',
  });
  if (existingId) body.id = existingId;
  else delete body.id;
  delete body.description;
  delete body.layer_ratio;
  // Explicitly send null for cleared optional numeric structured keys so PATCH removes them
  for (const f of ORCA_FIELDS) {
    if (f.pkey && f.type === 'number' && !['layer_height', 'walls', 'infill', 'top_layers', 'bottom_layers', 'support_threshold'].includes(f.pkey)) {
      if (body[f.pkey] === undefined || body[f.pkey] === '') body[f.pkey] = null;
    }
  }
  body.notes = String(draft.notes || '').trim();
  body.extra = Object.assign({}, draft.extra || {});
  return body;
}

/**
 * Open the full-screen OrcaSlicer settings modal.
 * @param {object} opts
 *   - profile: base profile or saved preset object
 *   - values: current tuned values object (merged over profile)
 *   - onApply(draft): called when user clicks "Apply" (closes modal and updates caller)
 *   - onSaved(presetId): called after saving/updating a preset via /api/presets
 */
export function openOrcaModal({ profile, values, onApply, onSaved }) {
  if (modalEl) modalEl.remove();

  const base = cloneDraft(profile || {});
  const draft = cloneDraft(Object.assign({}, base, values || {}, {
    extra: Object.assign({}, base.extra || {}, (values && values.extra) || {}),
  }));
  if (Number(draft.layer_height) > 0) draft.layer_height = usedLayer(Number(draft.layer_height), draft.nozzle || 0.4);
  let activeTab = 'quality';
  let query = '';
  let customExtraText = formatExtraText(draft.extra);

  const backdrop = document.createElement('div');
  backdrop.className = 'orca-backdrop';
  backdrop.setAttribute('role', 'dialog');
  backdrop.setAttribute('aria-modal', 'true');
  backdrop.setAttribute('aria-label', 'All OrcaSlicer settings');

  const win = document.createElement('div');
  win.className = 'orca-win';
  backdrop.append(win);

  const forgetBack = backCloses(() => close());
  const close = () => {
    forgetBack();
    window.removeEventListener('keydown', onKey);
    backdrop.remove();
    modalEl = null;
  };
  // Escape in a box asked over these settings closes that box only
  const onKey = (e) => { if (e.key === 'Escape' && !document.querySelector('dialog[open]')) close(); };
  window.addEventListener('keydown', onKey);
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(); });

  // ---- Header
  const head = document.createElement('div');
  head.className = 'orca-head';

  const titleWrap = document.createElement('div');
  titleWrap.className = 'orca-title';
  const h2 = document.createElement('h2');
  const titleSpark = document.createElement('span');
  titleSpark.className = 'orca-spark';
  titleSpark.textContent = ' ✦';
  const nozzleSel = document.createElement('select');
  nozzleSel.className = 'orca-nozzle';
  nozzleSel.setAttribute('aria-label', 'Nozzle diameter');
  for (const n of ((profileCatalog().choices && profileCatalog().choices.nozzles) || [0.2, 0.4, 0.6, 0.8])) {
    const o = document.createElement('option');
    o.value = String(n);
    o.textContent = `${n} mm nozzle`;
    nozzleSel.append(o);
  }
  nozzleSel.value = String(draft.nozzle || 0.4);
  nozzleSel.onchange = () => {
    const n = Number(nozzleSel.value) || 0.4;
    draft.nozzle = n;
    draft.layer_height = defaultLayerFor(n, baseRatio(base));
    renderBody();
  };
  titleWrap.append(h2, nozzleSel);

  const acts = document.createElement('div');
  acts.className = 'orca-acts';

  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'mini sendb';
  applyBtn.textContent = 'Apply for estimate';
  applyBtn.onclick = () => {
    mergeCustomExtra();
    if (onApply) onApply(cloneDraft(draft));
    close();
  };

  const updateBtn = document.createElement('button');
  updateBtn.type = 'button';
  updateBtn.className = 'mini';
  updateBtn.textContent = 'Update preset';
  updateBtn.hidden = !isSaved(base.id);
  updateBtn.onclick = async () => {
    mergeCustomExtra();
    try {
      const r = await qpost('/api/presets/' + enc(base.id), buildSavePayload(draft, base, base.name, base.id));
      await loadSettings();
      toast(`Updated preset “${base.name}”.`);
      if (onSaved) onSaved(r.preset && r.preset.id);
      if (onApply) onApply(cloneDraft(r.preset || draft));
      close();
    } catch (e) { toast('Could not update preset: ' + e.message); }
  };

  const saveAsBtn = document.createElement('button');
  saveAsBtn.type = 'button';
  saveAsBtn.className = 'mini';
  saveAsBtn.textContent = 'Save as preset';
  saveAsBtn.onclick = async () => {
    mergeCustomExtra();
    const name = await ask({
      title: 'Save OrcaSlicer preset',
      placeholder: 'Name, e.g. Minis 0.08 (0.2 nozzle)',
      ok: 'Save preset',
    });
    if (!name || !name.trim()) return;
    try {
      const r = await qpost('/api/presets', buildSavePayload(draft, base, name.trim()));
      await loadSettings();
      toast(`Saved preset “${name.trim()}”.`);
      if (onSaved) onSaved(r.preset && r.preset.id);
      if (onApply) onApply(cloneDraft(r.preset || draft));
      close();
    } catch (e) { toast('Could not save preset: ' + e.message); }
  };

  const revertBtn = document.createElement('button');
  revertBtn.type = 'button';
  revertBtn.className = 'mini';
  revertBtn.textContent = 'Revert';
  revertBtn.onclick = () => {
    const fresh = cloneDraft(base);
    for (const k of Object.keys(draft)) delete draft[k];
    Object.assign(draft, fresh);
    nozzleSel.value = String(draft.nozzle || 0.4);
    customExtraText = formatExtraText(draft.extra);
    renderBody();
  };

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'mini';
  closeBtn.textContent = 'Close';
  closeBtn.onclick = close;

  acts.append(applyBtn, updateBtn, saveAsBtn, revertBtn, closeBtn);
  head.append(titleWrap, acts);

  // ---- Info banner (OrcaSlicer routing + AI assistant tip)
  const banner = document.createElement('div');
  banner.className = 'orca-banner';
  const orcaLine = document.createElement('p');
  const docA = document.createElement('a');
  docA.className = 'doclink';
  docA.href = slicerDocUrl();
  docA.target = '_blank';
  docA.rel = 'noopener';
  docA.textContent = 'How to connect OrcaSlicer';
  orcaLine.append(
    'Slices through your connected ',
    Object.assign(document.createElement('b'), { textContent: 'OrcaSlicer' }),
    ' (local install or self-hosted container/web server). Auto-calculated values are marked ✦. ',
    docA,
    '.',
  );
  const aiLine = document.createElement('p');
  aiLine.className = 'orca-ai';
  aiLine.textContent = aiPresetTipText();
  banner.append(orcaLine, aiLine);

  // ---- Tabs + Search bar
  const nav = document.createElement('div');
  nav.className = 'orca-nav';
  const tabsWrap = document.createElement('div');
  tabsWrap.className = 'orca-tabs';
  tabsWrap.setAttribute('role', 'tablist');
  const searchInp = document.createElement('input');
  searchInp.type = 'search';
  searchInp.className = 'orca-search';
  searchInp.placeholder = 'Filter OrcaSlicer settings (e.g. scarf, tree, bridge, ironing)…';
  searchInp.setAttribute('aria-label', 'Filter OrcaSlicer settings');
  searchInp.oninput = () => {
    query = searchInp.value.trim().toLowerCase();
    renderBody();
  };
  nav.append(tabsWrap, searchInp);

  const body = document.createElement('div');
  body.className = 'orca-body';

  win.append(head, banner, nav, body);
  document.body.append(backdrop);
  modalEl = backdrop;

  function mergeCustomExtra() {
    const kept = {};
    for (const [k, v] of Object.entries(draft.extra || {})) {
      if (ORCA_BY_KEY[k]) kept[k] = v;
    }
    draft.extra = Object.assign(kept, parseExtraText(customExtraText));
  }

  function updateHeaderAndTabs() {
    const anyChanged = ORCA_FIELDS.some((f) => fieldChanged(draft, base, f))
      || Math.abs((draft.nozzle || 0.4) - (base.nozzle || 0.4)) > 1e-4
      || (draft.notes || '') !== (base.notes || '')
      || customExtraText !== formatExtraText(base.extra);
    h2.textContent = base.name || 'Print profile';
    if (anyChanged) h2.append(titleSpark);
    revertBtn.disabled = !anyChanged;

    tabsWrap.innerHTML = '';
    for (const tab of ORCA_TABS) {
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', String(!query && activeTab === tab.id));
      const count = tab.sections.reduce((acc, sec) =>
        acc + sec.fields.filter((f) => fieldChanged(draft, base, f)).length, 0);
      b.textContent = count ? `${tab.label} (${count})` : tab.label;
      b.onclick = () => {
        activeTab = tab.id;
        if (query) { query = ''; searchInp.value = ''; }
        renderBody();
      };
      tabsWrap.append(b);
    }
  }

  function renderField(f, math) {
    const row = document.createElement('div');
    row.className = 'orca-row';
    const mod = fieldChanged(draft, base, f);
    if (mod) row.classList.add('mod');

    const lbl = document.createElement('label');
    lbl.className = 'orca-lbl';
    lbl.textContent = f.label;
    if (f.auto) {
      const sp = document.createElement('span');
      sp.className = 'orca-auto';
      sp.title = 'Automatically calculated from nozzle diameter and layer height unless overridden';
      sp.textContent = ' ✦';
      lbl.append(sp);
    }
    lbl.title = `OrcaSlicer key: ${f.key}`;

    const ctrlWrap = document.createElement('div');
    ctrlWrap.className = 'orca-ctrl';
    const cur = getFieldVal(draft, f);

    let inp;
    if (f.type === 'checkbox') {
      inp = document.createElement('input');
      inp.type = 'checkbox';
      inp.checked = cur === true || cur === '1';
      inp.onchange = () => {
        setFieldVal(draft, f, f.pkey ? inp.checked : (inp.checked ? '1' : '0'));
        renderBody();
      };
    } else if (f.type === 'select') {
      inp = document.createElement('select');
      for (const [val, text] of f.options) {
        const o = document.createElement('option');
        o.value = val;
        o.textContent = text;
        inp.append(o);
      }
      inp.value = cur != null ? String(cur) : (f.options[0] ? f.options[0][0] : '');
      inp.onchange = () => {
        setFieldVal(draft, f, inp.value);
        renderBody();
      };
    } else {
      inp = document.createElement('input');
      inp.type = f.type === 'number' ? 'number' : 'text';
      if (f.step) inp.step = f.step;
      if (f.key === 'layer_height') {
        const [lo, hi] = layerBounds(draft.nozzle || 0.4);
        inp.min = String(lo);
        inp.max = String(hi);
      } else {
        if (f.min != null) inp.min = String(f.min);
        if (f.max != null) inp.max = String(f.max);
      }
      inp.placeholder = f.auto ? `auto (${math[f.auto]})` : (f.placeholder || 'Orca default');
      inp.value = cur != null && cur !== '' ? String(cur) : '';
      inp.onchange = () => {
        const raw = inp.value.trim();
        if (raw === '') {
          setFieldVal(draft, f, '');
        } else if (f.type === 'number') {
          const num = Number(raw);
          if (f.key === 'layer_height' && num > 0) {
            const used = usedLayer(num, draft.nozzle || 0.4);
            if (used !== num) {
              const [lo, hi] = layerBounds(draft.nozzle || 0.4);
              toast(`A ${draft.nozzle || 0.4} mm nozzle prints layers of ${lo} to ${hi} mm, so ${used} mm is used.`, 6000);
            }
            setFieldVal(draft, f, used);
          } else if (Number.isFinite(num)) setFieldVal(draft, f, f.pkey ? num : String(num));
        } else {
          setFieldVal(draft, f, raw);
        }
        renderBody();
      };
    }
    lbl.append();
    ctrlWrap.append(inp);

    if (f.unit) {
      const u = document.createElement('span');
      u.className = 'orca-unit';
      u.textContent = f.unit;
      ctrlWrap.append(u);
    }

    const rst = document.createElement('button');
    rst.type = 'button';
    rst.className = 'orca-rst';
    rst.title = 'Revert to profile default';
    rst.textContent = '↺';
    rst.style.visibility = mod ? 'visible' : 'hidden';
    rst.onclick = () => {
      const orig = getFieldVal(base, f);
      setFieldVal(draft, f, orig == null ? '' : orig);
      renderBody();
    };
    ctrlWrap.append(rst);

    row.append(lbl, ctrlWrap);
    return row;
  }

  function renderBody() {
    updateHeaderAndTabs();
    const math = profileMath(draft.nozzle || 0.4, draft.layer_height);
    body.innerHTML = '';

    const tabsToShow = query ? ORCA_TABS : ORCA_TABS.filter((t) => t.id === activeTab);
    const grid = document.createElement('div');
    grid.className = 'orca-cols';
    let shown = 0;

    for (const tab of tabsToShow) {
      for (const sec of tab.sections) {
        const fields = query
          ? sec.fields.filter((f) =>
              f.label.toLowerCase().includes(query)
              || f.key.toLowerCase().includes(query)
              || sec.title.toLowerCase().includes(query)
              || tab.label.toLowerCase().includes(query))
          : sec.fields;
        if (!fields.length) continue;
        shown += fields.length;
        const det = document.createElement('details');
        det.className = 'orca-sec';
        det.open = true;
        const sum = document.createElement('summary');
        sum.textContent = query ? `${tab.label} · ${sec.title}` : sec.title;
        det.append(sum);
        for (const f of fields) det.append(renderField(f, math));
        grid.append(det);
      }
    }

    if (shown) body.append(grid);
    else if (query) {
      const empty = document.createElement('p');
      empty.className = 'orca-empty';
      empty.textContent = `No built-in OrcaSlicer fields match “${query}”. You can still add any Orca key under Others → Custom OrcaSlicer keys.`;
      body.append(empty);
    }

    if (activeTab === 'others' && !query) {
      const extraWrap = document.createElement('div');
      extraWrap.className = 'orca-extra-wrap';

      const exSec = document.createElement('details');
      exSec.className = 'orca-sec';
      exSec.open = true;
      exSec.append(Object.assign(document.createElement('summary'), { textContent: 'Custom OrcaSlicer keys & preset notes' }));

      const exLbl = document.createElement('label');
      exLbl.className = 'est-wide';
      exLbl.append('Any other OrcaSlicer key (', Object.assign(document.createElement('code'), { textContent: 'key=value' }), ', one per line)');
      const exTa = document.createElement('textarea');
      exTa.rows = 3;
      exTa.placeholder = 'bridge_angle=45\npost_process=';
      exTa.value = customExtraText;
      exTa.oninput = () => { customExtraText = exTa.value; updateHeaderAndTabs(); };
      exLbl.append(exTa);

      const nLbl = document.createElement('label');
      nLbl.className = 'est-wide';
      nLbl.textContent = 'Preset notes (kept with this preset and readable by AI assistants)';
      const nTa = document.createElement('textarea');
      nTa.rows = 3;
      nTa.placeholder = 'e.g. Tuned from print photos: slowed outer wall to 45 mm/s and widened top support Z to 0.24 mm';
      nTa.value = draft.notes || '';
      nTa.oninput = () => { draft.notes = nTa.value; updateHeaderAndTabs(); };
      nLbl.append(nTa);

      exSec.append(exLbl, nLbl);
      extraWrap.append(exSec);
      body.append(extraWrap);
    }
  }

  renderBody();
}
