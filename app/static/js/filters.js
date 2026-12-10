// Tag filter chips (above Home and search results), the tag line on cards and in the viewer, and the eye that
// shows hidden items again (remembered in this browser). Page text for these lives in TEXT.

import { state } from './api.js';

export const TEXT = {
  chipsLabel: 'Filter by tag',
  clearTags: 'Clear tags',
  eyeOff: 'Show hidden items',
  eyeOn: 'Hide hidden items again',
  eyeShown: 'Hidden items are shown, dimmed.',
  eyeGone: 'Hidden items are out of sight again.',
  hiddenBadge: 'Hidden',
  unhide: 'Unhide',
  shownAgain: (name) => `Shown again: ${name}`,
  manyShown: (n) => `${n} shown again`,
  viaFolder: (folder) => `${folder} is shown again, with everything in it.`,
  tagsTitle: (list) => `Tags: ${list.join(', ')}`,
  tagMatches: (tags) => `Tagged ${tags.map((t) => `“${t}”`).join(' and ')}`,
  noTagMatch: 'Nothing has all of these tags',
  noTagMatchText: 'Take a tag off to see more.',
};

const EYE_KEY = 'prints.showHidden';
try { state.showHidden = localStorage.getItem(EYE_KEY) === '1'; } catch { state.showHidden = false; }
state.tagSel = state.tagSel || [];

export function setShowHidden(on) {
  state.showHidden = !!on;
  try { localStorage.setItem(EYE_KEY, on ? '1' : '0'); } catch { /* private mode */ }
}

// '&hidden=1' (or '?hidden=1') while the eye is on.
export const hidQ = (sep = '&') => (state.showHidden ? `${sep}hidden=1` : '');

const low = (t) => String(t).toLowerCase();

export function hasAllTags(tagged, sel) {
  if (!sel.length) return true;
  const have = new Set((tagged || []).map(low));
  return sel.every((t) => have.has(low(t)));
}

// The search words for the chosen chips ("tag:word" per word; the exact match is checked on the page).
export const tagQuery = (sel) => sel.flatMap((t) => low(t).split(/\s+/).filter(Boolean).map((w) => 'tag:' + w));

// [{tag, count}] from the items on screen, most used first.
export function tally(items) {
  const m = new Map();
  for (const x of items) {
    for (const t of x.tagged || []) {
      const c = m.get(low(t));
      if (c) c.count++;
      else m.set(low(t), { tag: t, count: 1 });
    }
  }
  return [...m.values()].sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
}

export function toggleTag(t) {
  const k = low(t);
  const i = state.tagSel.findIndex((x) => low(x) === k);
  if (i >= 0) state.tagSel.splice(i, 1);
  else state.tagSel.push(t);
}

// A row of tag chips: the chosen ones first (pressed), then the rest by count.
export function chipRow(list, onToggle, onClear) {
  const sel = state.tagSel;
  const chosen = new Set(sel.map(low));
  const rest = list.filter((x) => x.count > 0 && !chosen.has(low(x.tag)));
  if (!sel.length && !rest.length) return null;
  const row = document.createElement('div');
  row.className = 'tagrow';
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', TEXT.chipsLabel);
  const mk = (tag, count, on) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fchip' + (on ? ' on' : '');
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    const t = document.createElement('span');
    t.textContent = tag;
    b.append(t);
    if (count != null) {
      const n = document.createElement('small');
      n.textContent = count;
      b.append(n);
    }
    b.onclick = () => onToggle(tag);
    return b;
  };
  for (const t of sel) {
    const x = list.find((y) => low(y.tag) === low(t));
    row.append(mk(t, x ? x.count : null, true));
  }
  for (const x of rest) row.append(mk(x.tag, x.count, false));
  if (sel.length) {
    const c = document.createElement('button');
    c.type = 'button';
    c.className = 'fchip clr';
    c.textContent = TEXT.clearTags;
    c.onclick = onClear;
    row.append(c);
  }
  return row;
}
