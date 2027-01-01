// "Convert for my printer" sheet: inspects a saved Orca-family or PrusaSlicer 3MF project,
// lets the user pick the target printer and spool per colour, and saves a
// converted copy beside the original.

import { baseName, swatchBg, colourWithFinish, viewHash } from './utils.js';
import { keepPicks, pickSpool } from './convertpick.js';
import { leaveCloses } from './backcloses.js';
import { convertInspect, convertProject, go } from './api.js';

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

function projectSummary(project) {
  const slicer = (project && project.slicer) || '';
  const printer = (project && project.printer) || '';
  const plates = Array.isArray(project && project.plates) ? project.plates.length : 0;
  const plateWord = `${plates} ${plates === 1 ? 'plate' : 'plates'}`;
  if (slicer && printer) return `Made in ${slicer} for ${printer}, ${plateWord}`;
  if (slicer) return `Made in ${slicer}, ${plateWord}`;
  if (printer) return `Made for ${printer}, ${plateWord}`;
  return plateWord;
}

function targetLabel(t) {
  if (!t) return 'Default printer';
  const p = String(t.printer || t.id || '').trim();
  const nz = t.nozzle != null && t.nozzle !== '' ? `${t.nozzle} mm` : '';
  if (nz && p && !p.includes(String(t.nozzle))) return `${p} (${nz})`;
  return p || nz || 'Default printer';
}

function choicesForMaterial(choices, material) {
  if (!choices || typeof choices !== 'object') return [];
  if (Array.isArray(choices[material])) return choices[material];
  const up = String(material || '').trim().toUpperCase();
  for (const [k, v] of Object.entries(choices)) {
    if (k.trim().toUpperCase() === up && Array.isArray(v)) return v;
  }
  return [];
}

function splitProfileWarning(reason, profileOk) {
  const text = String(reason || '').trim();
  if (profileOk !== false) return { base: text, warning: '' };
  if (!text) return { base: '', warning: '' };
  const body = text.replace(/[.!?]+$/, '');
  const m = body.match(/^([\s\S]*[.!?])\s+([^\s][\s\S]*)$/);
  if (m) {
    const trailing = text.slice(body.length);
    return { base: m[1].trim(), warning: (m[2].trim() + trailing).trim() };
  }
  return { base: '', warning: text };
}

export function openConvertSheet(path, plate = null) {
  const d = el('dialog', 'dlg cvt-dlg');
  d.setAttribute('aria-label', 'Convert for my printer');

  const form = el('form');
  form.method = 'dialog';

  const head = el('div', 'cvt-head');
  head.append(el('h3', null, 'Convert for my printer'));
  const xBtn = el('button', 'icon small cvt-x');
  xBtn.type = 'button';
  xBtn.setAttribute('aria-label', 'Close');
  xBtn.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>';
  xBtn.onclick = () => d.close();
  head.append(xBtn);
  form.append(head);

  const body = el('div', 'cvt-body');
  form.append(body);

  const foot = el('div', 'dbtns cvt-foot');
  form.append(foot);

  d.append(form);
  document.body.append(d);

  let reqId = 0;
  let busy = false;
  let currentData = null;
  let currentTarget = '';
  let chosenPlates = plate ? [plate] : null;     // opened from one plate: only that one is ticked
  let rows = [];
  const picks = new Map();      // colour number -> the spool id the user chose ('' keeps the original)

  const renderFoot = (primaryBtn) => {
    foot.innerHTML = '';
    const closeBtn = el('button', null, 'Close');
    closeBtn.type = 'button';
    closeBtn.onclick = () => d.close();
    foot.append(closeBtn);
    if (primaryBtn) foot.append(primaryBtn);
  };

  const renderLoading = (msg = 'Reading project…') => {
    body.innerHTML = '';
    const st = el('p', 'cvt-status', msg);
    st.setAttribute('role', 'status');
    body.append(st);
    renderFoot(null);
  };

  const renderFatalError = (msg) => {
    body.innerHTML = '';
    const err = el('p', 'cvt-err', msg || 'Could not inspect this project.');
    err.setAttribute('role', 'alert');
    body.append(err);
    renderFoot(null);
  };

  const renderInspect = (data) => {
    currentData = data;
    currentTarget = data.target || '';
    const project = data.project || {};
    const origBySlot = new Map((project.colours || []).map((c) => [Number(c.slot), c]));
    rows = (data.mapping || []).map((m) => {
      const slot = Number(m.slot);
      const orig = origBySlot.get(slot);
      const origHex = (orig && orig.hex) || m.hex || '#b0b6be';
      const material = m.material || (orig && orig.material) || 'PLA';
      const finish = String(m.finish || (orig && orig.finish) || '').trim();
      const spool = m.spool ? { ...m.spool } : null;
      const used = orig && typeof orig.used === 'boolean'
        ? orig.used
        : (typeof m.used === 'boolean' ? m.used : true);
      const profile_ok = m.profile_ok !== false;
      const split = splitProfileWarning(m.reason || '', profile_ok);
      return {
        slot,
        target_slot: Number(m.target_slot || slot),
        origHex,
        material,
        finish,
        spool,
        used,
        profile_ok,
        hex: (spool && spool.hex) || m.hex || origHex,
        reason: split.base,
        warning: split.warning,
      };
    });

    body.innerHTML = '';

    // Top line: "Made in <slicer> for <printer>, <n> plates"
    body.append(el('p', 'cvt-top', projectSummary(project)));

    // Target printer (picker when there are several targets)
    const targets = Array.isArray(data.targets) ? data.targets : [];
    const targetWrap = el('div', 'cvt-target');
    let targetSelect = null;
    if (targets.length > 1) {
      const lbl = el('label', 'cvt-target-lbl');
      lbl.append(el('span', null, 'Target printer'));
      targetSelect = el('select', 'cvt-select');
      targetSelect.setAttribute('aria-label', 'Target printer');
      for (const t of targets) {
        const opt = document.createElement('option');
        opt.value = t.id;
        opt.textContent = targetLabel(t);
        if (t.id === currentTarget) opt.selected = true;
        targetSelect.append(opt);
      }
      targetSelect.onchange = () => {
        if (busy) return;
        loadInspect(targetSelect.value);
      };
      lbl.append(targetSelect);
      targetWrap.append(lbl);
    } else if (targets.length === 1) {
      targetWrap.append(el('span', 'cvt-target-k', 'Target printer'));
      targetWrap.append(el('b', 'cvt-target-v', targetLabel(targets[0])));
    } else if (currentTarget) {
      targetWrap.append(el('span', 'cvt-target-k', 'Target printer'));
      targetWrap.append(el('b', 'cvt-target-v', currentTarget));
    }
    if (targetWrap.childNodes.length) body.append(targetWrap);

    // Which plates to bring along, when there are several
    const plates = Array.isArray(project.plates) ? project.plates : [];
    const plateBoxes = [];
    if (plates.length > 1) {
      const set = el('fieldset', 'cvt-plates');
      set.append(el('legend', null, 'Plates to bring along'));
      const picked = new Set(project.selected_plates || plates.map((p) => p.n));
      for (const plate of plates) {
        const lbl = el('label', 'cvt-plate');
        const box = el('input');
        box.type = 'checkbox';
        box.value = String(plate.n);
        box.checked = picked.has(plate.n);
        box.onchange = () => {
          if (busy) return;
          const now = plateBoxes.filter((b) => b.checked).map((b) => Number(b.value));
          if (!now.length) {
            box.checked = true;
            return;
          }
          chosenPlates = now.length === plates.length ? null : now;
          loadInspect(currentTarget);
        };
        const text = el('span');
        text.append(el('b', null, `Plate ${plate.n}`), el('small', null, (plate.objects || []).join(', ')));
        lbl.append(box, text);
        plateBoxes.push(box);
        set.append(lbl);
      }
      body.append(set);
    }

    // Server note (e.g. project has more colours than the printer has heads)
    const noteText = String(data.note || '').trim();
    const noteBox = el('p', 'cvt-warn cvt-note', noteText);
    noteBox.setAttribute('role', 'note');
    noteBox.hidden = !noteText;
    body.append(noteBox);

    const rowSpoolLabel = (r) => {
      if (!r.spool) return 'Original colour';
      return colourWithFinish(r.spool.name, r.spool.finish);
    };

    // Inline error and status areas
    const errBox = el('p', 'cvt-err');
    errBox.setAttribute('role', 'alert');
    errBox.hidden = true;

    const runBox = el('p', 'cvt-status');
    runBox.setAttribute('role', 'status');
    runBox.setAttribute('aria-live', 'polite');
    runBox.hidden = true;

    const resultBox = el('div', 'cvt-result');
    resultBox.hidden = true;

    // Colour rows: used colours first, unused slots folded read-only below
    const usedRows = rows.filter((r) => r.used);
    const unusedRows = rows.filter((r) => !r.used);
    const list = el('div', 'cvt-rows');
    const rowSelects = [];
    for (const row of usedRows) {
      const item = el('div', row.warning ? 'cvt-row is-warn' : 'cvt-row');

      const pair = el('div', 'cvt-pair');

      const origSide = el('div', 'cvt-orig');
      const origSw = el('i', 'cvt-sw');
      origSw.style.background = swatchBg(row.origHex);
      const origMeta = el('div', 'cvt-meta');
      origMeta.append(el('b', null, `Colour ${row.slot}`),
        el('small', null, row.finish ? `${row.finish} ${row.material}` : row.material));
      origSide.append(origSw, origMeta);

      const arrow = el('span', 'cvt-arrow', '→');
      arrow.setAttribute('aria-hidden', 'true');

      const chosenSide = el('div', 'cvt-chosen');
      const chosenSw = el('i', 'cvt-sw');
      chosenSw.style.background = swatchBg(row.hex);
      const chosenTxt = el('div', 'cvt-chosen-txt');
      const chosenName = el('b', null, rowSpoolLabel(row));
      const chosenReason = el('small', 'cvt-reason', row.reason);
      chosenReason.hidden = !row.reason;
      chosenTxt.append(chosenName, chosenReason);
      chosenSide.append(chosenSw, chosenTxt);

      pair.append(origSide, arrow, chosenSide);
      item.append(pair);

      if (row.warning) {
        const warn = el('p', 'cvt-warn', row.warning);
        warn.setAttribute('role', 'note');
        item.append(warn);
      }

      // Spool picker: same-material spools from choices + "Keep the original colour"
      const pick = el('select', 'cvt-pick');
      pick.setAttribute('aria-label', `Spool for colour ${row.slot} (${row.material})`);

      const opts = [...choicesForMaterial(data.choices, row.material)];
      if (row.spool && !opts.some((s) => String(s.id) === String(row.spool.id))) {
        opts.unshift(row.spool);
      }
      keepPicks(picks, row, opts);
      for (const sp of opts) {
        const opt = document.createElement('option');
        opt.value = String(sp.id);
        const label = colourWithFinish(sp.name, sp.finish);
        opt.textContent = sp.open === false ? `${label} (sealed)` : label;
        pick.append(opt);
      }
      const keepOpt = document.createElement('option');
      keepOpt.value = '';
      keepOpt.textContent = 'Keep the original colour';
      pick.append(keepOpt);

      pick.value = row.spool ? String(row.spool.id) : '';
      pick.onchange = () => {
        errBox.hidden = true;
        picks.set(row.slot, pick.value);
        pickSpool(row, pick.value, opts);
        showChosen();
      };
      const showChosen = () => {
        chosenSw.style.background = swatchBg(row.hex);
        chosenName.textContent = rowSpoolLabel(row);
        chosenReason.textContent = row.reason;
        chosenReason.hidden = !row.reason;
      };
      showChosen();
      rowSelects.push(pick);
      item.append(pick);
      list.append(item);
    }
    if (usedRows.length) {
      body.append(list);
    } else if (!unusedRows.length) {
      body.append(el('p', 'cvt-empty', 'No filament colours listed in this project.'));
    }

    if (unusedRows.length) {
      const det = el('details', 'cvt-unused');
      det.append(el('summary', null, `Not used by any object (${unusedRows.length})`));
      const ul = el('div', 'cvt-unused-list');
      for (const row of unusedRows) {
        const uRow = el('div', 'cvt-unused-row');
        const sw = el('i', 'cvt-sw');
        sw.style.background = swatchBg(row.origHex);
        uRow.append(sw, el('b', null, `Colour ${row.slot}`), el('small', null, row.material));
        ul.append(uRow);
      }
      det.append(ul);
      det.ontoggle = () => { if (det.open) det.scrollIntoView({ block: 'nearest' }); };
      body.append(det);
    }

    body.append(errBox, runBox, resultBox);

    if (data.writable === false) {
      body.append(el('p', 'cvt-ro', 'This folder is read-only, so the copy cannot be saved beside the original.'));
      renderFoot(null);
      return;
    }

    const convertBtn = el('button', 'go', 'Convert');
    convertBtn.type = 'button';
    const setDisabled = (on) => {
      busy = on;
      convertBtn.disabled = on;
      if (targetSelect) targetSelect.disabled = on;
      for (const s of [...rowSelects, ...plateBoxes]) s.disabled = on;
    };

    convertBtn.onclick = async () => {
      if (busy) return;
      errBox.hidden = true;
      resultBox.hidden = true;
      runBox.textContent = 'Converting project…';
      runBox.hidden = false;
      convertBtn.textContent = 'Converting…';
      setDisabled(true);

      const payloadMapping = rows.map((r) => ({
        slot: r.slot,
        target_slot: r.target_slot,
        spool_id: r.spool ? r.spool.id : null,
        hex: r.hex,
        material: r.material,
      }));

      try {
        const res = await convertProject(path, currentTarget, payloadMapping, chosenPlates);
        if (!d.open) return;
        runBox.hidden = true;
        const resNote = String((res && (res.note || (res.report && res.report.note))) || '').trim();
        if (resNote) {
          noteBox.textContent = resNote;
          noteBox.hidden = false;
        }
        showResult(res, resultBox);
        const openBtn = el('button', 'go', 'Open the copy');
        openBtn.type = 'button';
        openBtn.onclick = () => {
          d.close();
          go(viewHash(res.path));
        };
        renderFoot(openBtn);
        setDisabled(false);
        // Keep pickers disabled after conversion so the saved summary stays clear
        if (targetSelect) targetSelect.disabled = true;
        for (const s of [...rowSelects, ...plateBoxes]) s.disabled = true;
        openBtn.focus();
      } catch (err) {
        if (!d.open) return;
        runBox.hidden = true;
        setDisabled(false);
        convertBtn.textContent = 'Convert';
        if (err.status === 409 || err.code === 'read_only') {
          body.append(el('p', 'cvt-ro', err.message || 'This folder is read-only, so the copy cannot be saved beside the original.'));
          renderFoot(null);
        } else {
          errBox.textContent = err.message || 'Could not convert this project.';
          errBox.hidden = false;
        }
      }
    };

    renderFoot(convertBtn);
  };

  const showResult = (res, box) => {
    box.innerHTML = '';
    const fileName = baseName(res.path || '');
    box.append(el('b', 'cvt-saved', `Saved as ${fileName}`));

    const report = (res && res.report) || {};
    const kept = report.kept && typeof report.kept === 'object' ? Object.keys(report.kept).length : 0;
    const keptLine = kept === 1 ? '1 setting kept' : `${kept} settings kept`;
    box.append(el('p', 'cvt-kept', keptLine));

    const groups = Array.isArray(report.left_out) ? report.left_out : [];
    const count = groups.reduce((n, g) => n + g.items.length, 0);
    const det = el('details', 'cvt-skipped');
    det.append(el('summary', null, count ? `Not carried over (${count})` : 'Everything was carried over'));
    for (const group of groups) {
      det.append(el('h4', 'cvt-skip-title', group.title), el('p', 'cvt-skip-why', group.why));
      const ul = el('ul', 'cvt-skip-list');
      for (const item of group.items) {
        const li = el('li', null, item.value ? `${item.name}: ${item.value}` : item.name);
        if (item.object) li.append(el('span', 'cvt-skip-on', ` (only on ${item.object})`));
        ul.append(li);
      }
      det.append(ul);
    }
    det.ontoggle = () => { if (det.open) det.scrollIntoView({ block: 'nearest' }); };
    box.append(det);
    box.hidden = false;
    box.scrollIntoView({ block: 'nearest' });
  };

  const loadInspect = async (target) => {
    const myReq = ++reqId;
    if (!currentData) {
      renderLoading('Reading project…');
    } else {
      // Updating for a newly picked target printer
      busy = true;
      for (const ctrl of body.querySelectorAll('select, input')) ctrl.disabled = true;
      for (const btn of foot.querySelectorAll('button.go')) btn.disabled = true;
    }
    try {
      const data = await convertInspect(path, target, chosenPlates);
      if (myReq !== reqId || !d.open) return;
      busy = false;
      const at = body.scrollTop;
      renderInspect(data);
      body.scrollTop = at;
    } catch (err) {
      if (myReq !== reqId || !d.open) return;
      busy = false;
      renderFatalError(err.message || 'Could not inspect this project.');
    }
  };

  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d && !busy) d.close(); };
  d.oncancel = (e) => { if (busy) e.preventDefault(); };
  d.onclose = () => { reqId++; d.remove(); };

  d.showModal();
  leaveCloses(d);
  loadInspect();
}
