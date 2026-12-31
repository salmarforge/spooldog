// "What are you making?": each kind's starting values. Also the user's own saved style.

import { SHAPE_DEFAULTS } from './nameplate-shape.js';
import { LETTER_DEFAULTS } from './nameplate-letters.js';

const BASE = { textMm: 1, bolden: 0, face_down: false, colour_change: true, icon_side: 'none', pockets: [] };

export const KINDS = [
  { id: 'pet', label: 'Pet tag', sample: 'Biscuit', sizes: [9, 7, 6],
    set: { shape: 'paw', inlay: true, caps: true, fixing: 'keyring', size: 'medium', h: 35, textMm: 0.8, marginMm: 2, edge: 'round' } },
  { id: 'keychain', label: 'Keychain', sample: 'Sam', sizes: [10, 7, 6],
    set: { shape: 'rounded', fixing: 'keyring', plateMm: 3, edge: 'round' } },
  { id: 'door', label: 'Desk or door plate', sample: 'Sam Rivers', sizes: [18, 10, 8],
    set: { shape: 'rounded', fixing: 'screws', plateMm: 3, textMm: 1.2, border: true } },
  { id: 'badge', label: 'Badge', sample: 'Alex Moreno', sizes: [10, 7, 6],
    set: { shape: 'rounded', fixing: 'slot' } },
  { id: 'label', label: 'Label', sample: 'Screws M3', sizes: [8, 6, 5],
    set: { shape: 'rect', fixing: 'none', plateMm: 1.6, textMm: 0.8, marginMm: 3 } },
];

export const kindOf = (form) => KINDS.find((k) => k.id === form.kind) || KINDS[0];

// The kind's values over the plain ones; the words, names and colours typed or picked stay.
export function applyKind(form, id) {
  form.kind = id;
  const kind = kindOf(form);
  Object.assign(form, SHAPE_DEFAULTS, { ...LETTER_DEFAULTS, back: form.back }, BASE, { pockets: [], icon: null }, kind.set);
  form.lines.forEach((l, i) => { l.size = kind.sizes[i]; });
  dropSpoolLink(form);
}

// A spool's link is no pet's.
function dropSpoolLink(form) {
  if (form.kind === 'pet' && form.qr && form.qr === form.spoolQr) form.qr = '';
}

const KEEP = 'nameplateForm';

// What is typed and picked outlives a reload of the page, or a phone dropping it while another app is in front.
export function keepForm(form, win = window) {
  try { Object.assign(form, JSON.parse(win.sessionStorage.getItem(KEEP))); } catch { /* starts empty */ }
  const keep = () => { try { win.sessionStorage.setItem(KEEP, JSON.stringify(form)); } catch { /* not kept */ } };
  win.addEventListener('pagehide', keep);
  win.addEventListener('visibilitychange', keep);
}

const KEY = 'nameplateStyle';
const STYLE_KEYS = [...Object.keys(SHAPE_DEFAULTS), ...Object.keys(LETTER_DEFAULTS).filter((k) => k !== 'back'),
  ...Object.keys(BASE), 'kind', 'shape', 'fixing', 'icon', 'icon_scale', 'icon_logo_name', 'plate', 'text'];

export function savedStyle() {
  try { return JSON.parse(localStorage.getItem(KEY)); } catch { return null; }
}

export function saveStyle(form) {
  const style = { sizes: form.lines.map((l) => l.size) };
  for (const k of STYLE_KEYS) style[k] = form[k];
  try { localStorage.setItem(KEY, JSON.stringify(style)); return true; } catch { return false; }
}

export function useStyle(form) {
  const style = savedStyle();
  if (!style) return false;
  Object.assign(form, { inlay: false, caps: false });     // a style saved without them had neither
  for (const k of STYLE_KEYS) if (style[k] !== undefined) form[k] = style[k];
  form.lines.forEach((l, i) => { if (style.sizes && style.sizes[i]) l.size = style.sizes[i]; });
  dropSpoolLink(form);
  return true;
}
