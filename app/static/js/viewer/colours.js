// Model viewer: colours per filament.

import * as THREE from 'three';
import { state, loadFilaments, request } from '../api.js';
import { groupBy, headName } from '../filaments.js';
import { usable, DEFAULT_COLOUR, $, swatchBg } from '../utils.js';
import { xray, V, cut } from './state.js';

let colourBuild = 0;

// ------------------------------------------------------------------ Colours per filament
// The server says which spool a file colour is, by the rule "Can I print this" uses.
let named = new Map();
let namedFrom = null;
const spoolFor = (hex) => named.get(hex) || null;

// With one plate shown, what goes to the queue is still the whole file: every plate's filaments.
function fileGroups(md) {
  if (!md.plate) return md.groups;
  const all = new Map(V.plates.flatMap((p) => p.colours).map((c) => [c.slot, { slot: c.slot, hex: c.hex || null }]));
  for (const g of md.groups) all.set(g.slot, g);
  return [...all.values()].sort((a, b) => a.slot - b.slot);
}

export async function nameColours(md) {
  await loadFilaments();
  if (state.filaments !== namedFrom) { named = new Map(); namedFrom = state.filaments; }
  const ask = [...new Set(fileGroups(md).map((g) => g.hex).filter((h) => h && !named.has(h)))];
  if (!ask.length) return false;
  try {
    const r = await request('/api/filaments/match?hex=' + encodeURIComponent(ask.join(',')));
    if (!r.ok) return false;
    const { matches } = await r.json();
    ask.forEach((h, i) => named.set(h, matches[i]));
  } catch { return false; }
  return true;
}

function fileOpt(g) {
  const f = g.hex ? spoolFor(g.hex) : null;
  return { colour: f ? f.colour : 'file colour', hex: g.hex, finish: 'plain', file: true, spool: f };
}

function slotLabel(md, g, i) {
  if (!md.painted) return 'Model';
  if (g.name) return g.name;
  const c = md.colours.get(g.slot) || (g.hex ? fileOpt(g) : null);
  const nm = c && c.colour !== 'file colour' ? c.colour : '';
  return (g.slot ? `${g.slot}` : `Part ${i + 1}`) + (nm ? ` · ${nm}` : (g.slot ? ` · Filament ${g.slot}` : ''));
}

export function effective(md, g) {
  const c = md.colours.get(g.slot);
  if (c) return c;
  if (g.hex) return fileOpt(g);
  return DEFAULT_COLOUR;
}

export function applyColours(md) {
  const geo = md.mesh.geometry;
  md.groups.forEach((g, i) => {
    const opt = effective(md, g);
    const mat = md.mesh.material[i];
    const finish = (opt.finish || '').toLowerCase();
    mat.roughness = finish.includes('matte') ? 0.95 : finish.includes('silk') ? 0.3 : 0.6;
    mat.metalness = finish.includes('silk') ? 0.35 : finish.includes('matte') ? 0 : 0.05;
    if (opt.hex === 'rainbow') {
      if (!geo.attributes.color) geo.setAttribute('color', new THREE.BufferAttribute(new Float32Array(geo.attributes.position.count * 3), 3));
      const pos = geo.attributes.position.array;
      const col = geo.attributes.color.array;
      const bb = geo.boundingBox;
      const h = (bb.max.z - bb.min.z) || 1;
      const c = new THREE.Color();
      for (let v = g.start * 3; v < (g.start + g.count) * 3; v++) {
        c.setHSL(((pos[v * 3 + 2] - bb.min.z) / h * 0.85) % 1, 0.75, 0.5, THREE.SRGBColorSpace);
        col[v * 3] = c.r;
        col[v * 3 + 1] = c.g;
        col[v * 3 + 2] = c.b;
      }
      geo.attributes.color.needsUpdate = true;
      mat.vertexColors = true;
      mat.color.setHex(0xffffff);
    } else {
      mat.vertexColors = false;
      mat.color.setStyle(opt.hex);
    }
    const isXray = xray.on && md === V.models[V.active];
    mat.transparent = isXray;
    mat.opacity = isXray ? 0.22 : 1.0;
    mat.depthWrite = !isXray;
    mat.clippingPlanes = cut.on && md === V.models[V.active] ? [cut.plane] : [];
    mat.needsUpdate = true;
  });
  const first = effective(md, md.groups[0]);
  $('swatch').style.background = md.groups.length > 1
    ? 'conic-gradient(' + md.groups.slice(0, 6).map((g, i, a) => `${effective(md, g).hex === 'rainbow' ? '#e93' : effective(md, g).hex} ${i / a.length * 100}% ${(i + 1) / a.length * 100}%`).join(',') + ')'
    : swatchBg(first.hex);
}

function chip(opt, label, onpick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'chip';
  b._opt = opt;
  const s = document.createElement('i');
  s.style.background = swatchBg(opt.hex);
  const t = document.createElement('span');
  t.textContent = label;
  b.append(s, t);
  b.onclick = () => onpick(opt);
  return b;
}

const sameOpt = (a, b) => a && b && (a.hex || '').toLowerCase() === (b.hex || '').toLowerCase() && (a.brand || '') === (b.brand || '') && (a.finish || '') === (b.finish || '') && !!a.file === !!b.file;

export async function buildColourPane() {
  const bt = ++colourBuild;
  const md = V.models[V.active];
  if (!md) return;
  if (V.selSlotIdx >= md.groups.length) V.selSlotIdx = 0;
  nameColours(md).then((news) => { if (news && bt === colourBuild) buildColourPane(); });
  const tabs = $('slotTabs');
  tabs.innerHTML = '';
  if (md.groups.length > 1) {
    md.groups.forEach((g, i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab' + (i === V.selSlotIdx ? ' on' : '');
      const s = document.createElement('i');
      s.style.background = swatchBg(effective(md, g).hex);
      b.append(s, document.createTextNode(slotLabel(md, g, i)));
      b.onclick = () => { V.selSlotIdx = i; buildColourPane(); };
      tabs.append(b);
    });
    const reset = document.createElement('button');
    reset.type = 'button';
    reset.className = 'tab';
    reset.textContent = 'File colours';
    reset.onclick = () => { md.colours.clear(); applyColours(md); buildColourPane(); };
    tabs.append(reset);
  }
  const g = md.groups[V.selSlotIdx];
  const cur = effective(md, g);
  $('cname').textContent = (md.groups.length > 1 ? slotLabel(md, g, V.selSlotIdx) + ': ' : '')
    + [cur.colour, cur.finish, cur.brand].filter(Boolean).join(' · ');

  const pick = (opt) => {
    if (opt.file) md.colours.delete(g.slot);
    else md.colours.set(g.slot, opt);
    if (!md.painted) V.lastSingle = opt.file ? null : opt;
    applyColours(md);
    buildColourPane();
  };

  const data = await loadFilaments();
  if (bt !== colourBuild) return;
  const row = $('crow');
  row.innerHTML = '';
  if (g.hex) row.append(chip(fileOpt(g), 'File', pick));
  const list = (data.filaments || []).filter(usable);
  const heads = (data.printer && data.printer.heads) || [];
  const grp = (t) => { const d = document.createElement('div'); d.className = 'cgrp'; d.textContent = t; row.append(d); };
  for (const [k, fs] of groupBy(list)) {
    grp(k);
    for (const f of fs) row.append(chip(f, f.colour, pick));
  }
  if (heads.length) {
    grp('In printer');
    for (const h of heads) {
      const f = headName(h, list);
      row.append(chip(f, `${h.head} · ${f.matched ? f.colour : 'loaded'}`, pick));
    }
  }
  if (!list.length) {
    row.append(chip(DEFAULT_COLOUR, 'Grey', pick));
    const hint = document.createElement('a');
    hint.className = 'chint';
    hint.href = '#f';
    hint.textContent = 'Add your spools under Filaments to try this model in colours you own.';
    row.append(hint);
  }
  for (const el of row.querySelectorAll('.chip')) el.setAttribute('aria-pressed', String(el.classList.toggle('on', sameOpt(el._opt, cur))));
  const on = row.querySelector('.chip.on');
  if (on) row.scrollLeft = on.offsetLeft - row.clientWidth / 2 + on.offsetWidth / 2;
}

export function queueColours(md) {
  const out = [];
  for (const g of fileGroups(md)) {
    const c = md.colours.get(g.slot);
    if (c) out.push({ slot: g.slot, hex: c.hex, colour: c.colour, finish: c.finish || '', brand: c.brand || '', material: c.material || '' });
    else if (md.painted && g.hex) {
      const f = spoolFor(g.hex);
      out.push({ slot: g.slot, hex: g.hex, colour: f ? f.colour : 'file colour', finish: f ? f.finish || '' : '', brand: f ? f.brand || '' : '', material: f ? f.material || '' : '' });
    }
  }
  return out;
}
