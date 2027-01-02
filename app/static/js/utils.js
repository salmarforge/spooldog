// Shared constants and pure formatting/path/colour helpers.

import { whenText } from './when.js';

export const $ = (id) => document.getElementById(id);
export const enc = (p) => encodeURIComponent(p);

export const ROOT_NAME = document.querySelector('.brand-name')?.textContent.trim() || document.title; // the site name the server put in the page (PRINTS_SITE_NAME)
// The printer's build volume in mm, [x, y, z]: set with PRINTS_BED, 270 mm cube when not set.
export const bed = () => (cfg.printer && Array.isArray(cfg.printer.bed) && cfg.printer.bed.length === 3 ? cfg.printer.bed : [270, 270, 270]);

// This install's setup (GET /api/settings): categories, read-only libraries, the catalog and agents.
export const cfg = { categories: [], protected: [], catalog: null, agents: [], folders: [], filing: [], perms: {} };
// False only when the server says no printer is set up; an older server (no field) counts as set up.
export const hasPrinter = () => !(cfg.printer && cfg.printer.configured === false);
// False only when the server says no slicer backend (estimates for unsliced models) is set up.
export const hasSlicer = () => !(cfg.slicer && cfg.slicer.configured === false);
// False when no slicer is set up or when the configured slicer is estimates-only.
export const canSend = () => hasSlicer() && !(cfg.slicer && cfg.slicer.send === false);
export const slicerDocUrl = () => (cfg && cfg.slicer_doc) || 'https://spooldog.com/slicer/';

const DEFAULT_UNIVERSAL = [
  { id: 'draft', name: 'Draft', description: 'Fast test prints with thicker layers and light infill', layer_ratio: 0.70, nozzle: 0.4, layer_height: 0.28, infill: 10, infill_pattern: 'grid', walls: 2, top_layers: 3, bottom_layers: 3, supports: 'off', support_style: 'default', support_threshold: 30, support_on_build_plate_only: false, wall_generator: 'classic', wall_order: 'inner wall/outer wall', seam_position: 'aligned', ironing: 'no ironing', brim: 'auto_brim' },
  { id: 'everyday', name: 'Everyday', description: 'Balanced speed and strength for daily prints', layer_ratio: 0.50, nozzle: 0.4, layer_height: 0.20, infill: 15, infill_pattern: 'gyroid', walls: 2, top_layers: 4, bottom_layers: 3, supports: 'off', support_style: 'default', support_threshold: 30, support_on_build_plate_only: false, wall_generator: 'classic', wall_order: 'inner wall/outer wall', seam_position: 'aligned', ironing: 'no ironing', brim: 'auto_brim' },
  { id: 'strong', name: 'Strong', description: 'Four walls, 25% infill and thicker shells for functional parts', layer_ratio: 0.50, nozzle: 0.4, layer_height: 0.20, infill: 25, infill_pattern: 'gyroid', walls: 4, top_layers: 6, bottom_layers: 5, supports: 'off', support_style: 'default', support_threshold: 30, support_on_build_plate_only: false, wall_generator: 'classic', wall_order: 'inner wall/outer wall', seam_position: 'aligned', ironing: 'no ironing', brim: 'auto_brim' },
  { id: 'fine', name: 'Fine detail', description: 'Thin layers, extra shells and organic tree supports for figures and detail', layer_ratio: 0.30, nozzle: 0.4, layer_height: 0.12, infill: 15, infill_pattern: 'gyroid', walls: 3, top_layers: 5, bottom_layers: 4, supports: 'tree', support_style: 'tree_organic', support_threshold: 30, support_on_build_plate_only: false, wall_generator: 'arachne', wall_order: 'inner wall/outer wall', seam_position: 'back', ironing: 'no ironing', brim: 'no_brim' },
];
export const profileCatalog = () => (cfg && cfg.profiles && cfg.profiles.universal ? cfg.profiles : {
  universal: DEFAULT_UNIVERSAL,
  presets: [],
  choices: { nozzles: [0.2, 0.4, 0.6, 0.8], supports: ['off', 'tree', 'normal'] },
});
export function layerBounds(nozzle) {
  const n = Math.max(0.15, Math.min(2.0, Number(nozzle) || 0.4));
  const lo = Math.max(0.04, Math.round(0.20 * n * 100) / 100);
  const hi = Math.max(lo, Math.round(0.75 * n * 100) / 100);
  return [lo, hi];
}
// The layer height that is used for a typed one: the nearest the nozzle can print, as the server does it.
export function usedLayer(v, nozzle) {
  const [lo, hi] = layerBounds(nozzle);
  return Math.round(Math.max(lo, Math.min(hi, v)) * 100) / 100;
}
export function defaultLayerFor(nozzle, ratio = 0.5) {
  const [lo, hi] = layerBounds(nozzle);
  const snapped = Math.round(((Number(nozzle) || 0.4) * ratio) / 0.02) * 0.02;
  return Math.round(Math.max(lo, Math.min(hi, snapped)) * 100) / 100;
}
export function profileMath(nozzle, layerHeight) {
  const n = Math.max(0.15, Math.min(2.0, Number(nozzle) || 0.4));
  const [lo, hi] = layerBounds(n);
  const lh = Math.round(Math.max(lo, Math.min(hi, Number(layerHeight) || defaultLayerFor(n, 0.5))) * 100) / 100;
  const r3 = (x) => Number(x.toFixed(3)).toString();
  const initH = Math.round(Math.max(lh, Math.min(hi, Math.max(lo, 0.5 * n))) * 100) / 100;
  return {
    layerHeight: r3(lh),
    initHeight: r3(initH),
    lineWidth: r3(1.125 * n),
    outerWall: r3(1.0 * n),
    initWidth: r3(1.25 * n),
    supportZ: r3(lh),
  };
}
export async function loadSettings() {
  try {
    const r = await fetch('/api/settings');
    if (r.ok) Object.assign(cfg, await r.json());
  } catch (e) { /* the page still works with the defaults */ }
  return cfg;
}
const under = (p, dir) => p === dir || p.startsWith(dir + '/');
// inside a folder the site never changes
export const inLib = (p) => cfg.protected.some((l) => under(p || '', l.path));
// switched-on extra sources (Setup > Sources): always read-only; first path segment is the source name
let extraSources = new Set();
export function setExtraSources(list) {
  extraSources = new Set(
    (Array.isArray(list) ? list : [])
      .filter((s) => s && !s.main && s.on !== false && s.name)
      .map((s) => s.name),
  );
}
export function noteHomeSources(folders) {
  if (!Array.isArray(folders)) return;
  for (const f of folders) {
    if (f && f.source && f.name) extraSources.add(f.name);
  }
}
export async function loadExtraSources() {
  try {
    const r = await fetch('/api/sources');
    if (!r.ok) return;
    const d = await r.json();
    if (d && Array.isArray(d.sources)) setExtraSources(d.sources);
  } catch { /* older server or offline */ }
}
export function inSource(p) {
  if (!p) return false;
  const first = String(p).replace(/^\/+/, '').split('/')[0];
  return !!first && extraSources.has(first);
}
// a category for figures: fine profile, grey by default
export const isMinis = (p) => { const c = cfg.categories.find((x) => x.name === (p || '').split('/')[0]); return !!(c && c.minis); };
// the folder that has a catalog, or ''
export const catLib = () => (cfg.catalog ? cfg.catalog.path : '');
export const inCatLib = (p) => !!cfg.catalog && under(p || '', cfg.catalog.path);
export const ARCH_RE = /\.(zip|7z|rar|tar|tgz|tar\.gz)$/i;
export const isCad = (path) => /\.(step|stp)$/i.test(path || '');
export const UP_RE = /\.(stl|3mf|obj|amf|zip|7z|rar|tar|tgz|tar\.gz)$/i;

export const STATUSES = ['queued', 'sliced', 'uploaded', 'printed'];
export const STATUS_TEXT = {
  queued: 'Queued',
  sliced: 'Sliced',
  uploaded: 'On the printer',
  printed: 'Printed',
};

export const RAINBOW_BG = 'conic-gradient(#e33, #e93, #ee3, #3c5, #39e, #73e, #e3a, #e33)';
export const DEFAULT_COLOUR = { colour: 'Preview grey', hex: '#B9BFC7', finish: 'plain' };

export const parentOf = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '');
// The project a file belongs to: its folder, or the one above a `source` folder.
export const projName = (p) => parentOf(p).replace(/\/source$/i, '').split('/').pop() || ROOT_NAME;
export const baseName = (p) => p.split('/').pop();
export const stem = (p) => baseName(p).replace(/\.[^.]+$/, '');
// Pictures changed on this page get a new address, so no card goes on showing the old one.
// Covers are cut around their models now: THUMB_REV moves the address once, so a cover a browser kept for a year
// (immutable) is not shown as the speck it used to be.
const THUMB_REV = '2';
const changed = new Map();
export const thumbUrl = (p, v) =>
  `/thumb?path=${enc(p)}&v=${enc(v || '')}&r=${THUMB_REV}${changed.has(p) ? '&n=' + changed.get(p) : ''}`;
// A print of one plate shows that plate's picture, or the file's when the plate has none. `gone` runs if neither loads.
export function printPic(im, { path, v, plate }, gone) {
  const whole = () => { im.onerror = gone; im.src = thumbUrl(path, v); };
  if (!plate) return whole();
  im.onerror = whole;
  im.src = `/api/plates/picture?path=${enc(path)}&plate=${plate}&v=${enc(v || '')}`;
}
export function freshThumb(path) {
  const stamp = Date.now();
  const hit = new Set(path.split('/').map((_, i, parts) => parts.slice(0, i + 1).join('/')));   // folder covers too
  for (const p of hit) changed.set(p, stamp);
  for (const im of document.querySelectorAll('img[src*="/thumb?"]')) {
    const u = new URL(im.src);
    if (!hit.has(u.searchParams.get('path'))) continue;
    u.searchParams.set('n', stamp);
    im.src = u.pathname + u.search;
  }
}
export const dirHash = (p) => '#/' + enc(p).replace(/%2F/g, '/');
export const viewHash = (p) => '#m/' + enc(p).replace(/%2F/g, '/');
// a job's original: the place in the library that holds it (the pack itself, or the model's folder), so its neighbours show
export const srcHash = (p) => (/^@catalog\//.test(p) ? '#g/' + p : dirHash(/\.(zip|7z|rar|tar|tgz|tar\.gz)$/i.test(p) ? p : parentOf(p)));

export const mm = (v) => (v >= 100 ? v.toFixed(0) : v.toFixed(1));
export const usable = (f) => !f.out;
// hex2: the second colour of a dual-colour spool (the swatch is split in two).
export const swatchBg = (hex, hex2) => (hex === 'rainbow' ? RAINBOW_BG : hex2 ? `linear-gradient(135deg, ${hex} 50%, ${hex2} 50%)` : hex);
// Append a non-plain finish to a colour name unless the name already contains it as a whole word.
export function colourWithFinish(colour, finish) {
  const name = String(colour || '').trim();
  const fin = String(finish || '').trim();
  if (!fin || fin.toLowerCase() === 'plain') return name;
  if (!name) return fin;
  const esc = fin.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`\\b${esc}\\b`, 'i').test(name) ? name : `${name} ${fin}`;
}
export const isTyping = () => !!document.activeElement && ['SELECT', 'INPUT', 'TEXTAREA'].includes(document.activeElement.tagName);

export function fmtSize(n) {
  if (n == null) return '';
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
  if (n < 1073741824) return (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
  return (n / 1073741824).toFixed(1) + ' GB';
}

export function fmtMin(m) {
  m = Math.round(m);
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} m` : `${m} m`;
}

// An amount of money with the sign or word typed in Setup: "$4.20", "4.20 kr", or just "4.20".
export function fmtCost(n) {
  const c = cfg.currency || '';
  return /\p{L}$/u.test(c) ? `${n.toFixed(2)} ${c}` : c + n.toFixed(2);
}

// The server's cost of an item, a list or a month as short phrases; nothing when it sent none.
export function costBits(c) {
  if (!c) return [];
  const bits = [];
  const left = c.unknown + (c.to_print_unknown || 0);
  if (c.printed) bits.push(`${fmtCost(c.printed)} on prints`);
  if (c.failed) bits.push(`${fmtCost(c.failed)} on failed or cancelled`);
  if (c.to_print != null) bits.push(`about ${fmtCost(c.to_print)} still to print`);
  if (!bits.length) bits.push(fmtCost(0));
  if (left) bits.push(`${left} without a known cost not counted`);
  return bits;
}

export function fmtEst(e) {
  if (!e || typeof e !== 'object') return '';
  const bits = [];
  if (typeof e.grams === 'number' && Number.isFinite(e.grams) && e.grams > 0) bits.push(`${Math.round(e.grams)} g`);
  if (typeof e.minutes === 'number' && Number.isFinite(e.minutes) && e.minutes > 0) bits.push(fmtMin(e.minutes));
  if (!bits.length) return '';
  return bits.join(' · ')
    + (e.profile === 'minis' ? ' (fine, for figures)' : e.profile === 'minis02' ? ' (0.2 mm nozzle, 0.08 mm)' : e.profile === 'project' ? ` (${e.colours || 'multi'}-colour project)` : '');
}

export const doneAt = (min) => whenText(new Date(Date.now() + min * 60000));

export function supportTag(p) {
  const t = (p || '').split('/').slice(-2).join(' ');
  if (/(un|non)[ _-]?supported|no[ _-]?supports?\b|without[ _-]supports?/i.test(t)) return 'Unsupported';
  if (/pre[ _-]?supported|presup|\bsupported\b|with[ _-]supports?/i.test(t)) return 'Supported';
  return '';
}

// **bold** and `code`, read the same in What's new and Help.
export function marked(text) {
  const frag = document.createDocumentFragment();
  text.split(/(`[^`]+`|\*\*.+?\*\*)/).forEach((s, i) => {
    if (!s) return;
    if (!(i % 2)) { frag.append(s); return; }
    const code = s[0] === '`';
    const e = document.createElement(code ? 'code' : 'b');
    e.append(code ? s.slice(1, -1) : marked(s.slice(2, -2)));
    frag.append(e);
  });
  return frag;
}

export function hexDist(a, b) {
  const parse = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  if (!/^#[0-9a-f]{6}$/i.test(a || '') || !/^#[0-9a-f]{6}$/i.test(b || '')) return 1e9;
  const x = parse(a);
  const y = parse(b);
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
}

export function qDescribe(it) {
  const bits = [];
  if (it.scale && it.scale !== 100) bits.push(`${it.scale} %`);
  if (it.size && it.size.length === 3) bits.push(`${mm(it.size[2])} mm tall`);
  if (it.copies > 1) bits.push(`${it.copies} copies`);
  return bits.join(' · ');
}

export const isPack = (it) => ARCH_RE.test(it.path);

export function multiColour(it) {
  return new Set(
    (it.colours || []).map((c) => (c.hex || '').toUpperCase()).filter((h) => h && h !== 'RAINBOW'),
  ).size > 1;
}

export const busyPrinter = (d) => !!(d && (d.state === 'printing' || d.state === 'paused'));

export function stripText(d) {
  const name = d.title || stem(d.file || '').replace(/_+/g, ' ') || 'a job';
  const bits = [`${Math.round((d.progress || 0) * 100)} %`];
  if (d.layer && d.layers) bits.push(`layer ${d.layer}/${d.layers}`);
  if (d.left) bits.push(`${fmtMin(d.left / 60)} left`);
  return { title: (d.state === 'paused' ? 'Paused: ' : 'Printing: ') + name, sub: bits.join(' · ') };
}

export const printedAt = (it) => {
  const h = (it.history || []).filter((x) => x.status === 'printed').pop();
  return (h && h.t) || it.updated || it.added || '';
};
