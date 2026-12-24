// The Filaments sheet: the spools on the printer's heads, the spool list, the shopping list and the spool form.

import { $, cfg, hexDist, swatchBg, usable, hasPrinter } from './utils.js';
import { state, qpost, loadFilaments, back, paintStale } from './api.js';
import { dialog, sure, toast, toastAction, svgIcon, emptyState, errorState, skeletonRows } from './ui.js';
import { backCloses } from './backcloses.js';
import { colorPicker } from './colorpick.js';
import { spoolPrints } from './spoolprints.js';
import { labelDialog } from './spoollabel.js';
import { wireHeadCard } from './headspool.js';
import { MAKERS, SPOOL_SIZES, splitBrand, makerColours } from './filament-data.js';
import { filamentSearch, listFinish } from './filamentlist.js';

// ================================================================== Filaments helpers & sheet
// The same spool in two lists: Spoolman spools by their id, this site's own list by its line.
export function sameSpool(a, b) {
  if (!a || !b) return false;
  if (a.spoolman_id != null || b.spoolman_id != null) return a.spoolman_id === b.spoolman_id;
  return a.line != null && a.line === b.line;
}

// Which spool is on a head. The server decides (it also takes the grams off that spool after a print) and says
// when it is not sure; `match: null` means no spool of that material is close, so the printer's own preset
// shows. Only an older server without `match` falls back to the nearest colour here.
export function headName(h, list) {
  if (h && 'match' in h) {
    const m = h.match;
    if (m && m.spool) {
      const pick = (s) => list.find((x) => sameSpool(x, s)) || s;
      return {
        ...pick(m.spool),
        matched: true,
        sure: m.sure !== false,
        chosen: !!m.chosen,
        asked: !!m.asked,
        why: m.why || '',
        alts: (m.alts || []).map((a) => pick(a.spool || a)),
      };
    }
  } else {
    let best = null;
    let d = 1e9;
    for (const f of list) {
      if ((f.material || '').toUpperCase() !== (h.type || '').toUpperCase()) continue;
      const dd = hexDist(f.hex, h.hex) + (h.sub && (f.finish || '').toLowerCase().includes(h.sub.toLowerCase()) ? -15 : 0);
      if (dd < d) { d = dd; best = f; }
    }
    if (best && d < 60) return { ...best, matched: true, sure: true, why: '', alts: [] };
  }
  return {
    colour: h.hex,
    brand: [h.vendor, h.type, h.sub].filter(Boolean).join(' '),
    finish: /silk/i.test(h.sub) ? 'silk' : 'plain',
    hex: h.hex,
    material: h.type,
  };
}

// Short names for "matte Black or high speed Black": finish (when not plain) and colour, with the brand added
// only where two names would otherwise read the same.
export function spoolShortNames(spools) {
  const base = (s) => [s.finish && !/^plain$/i.test(s.finish) ? s.finish : '', s.colour].filter(Boolean).join(' ');
  const names = spools.map(base);
  return names.map((n, i) => (names.indexOf(n) !== names.lastIndexOf(n) && spools[i].brand ? `${spools[i].brand} ${n}` : n));
}

export function groupBy(list) {
  const g = new Map();
  for (const f of list) {
    const k = `${f.material} ${f.finish}`.trim();
    if (!g.has(k)) g.set(k, []);
    g.get(k).push(f);
  }
  return g;
}

// How a change names its spool: by Spoolman's id, or by the line and what stood there.
const spoolRef = (f) => (f.spoolman_id != null
  ? { spoolman_id: f.spoolman_id }
  : { line: f.line, was: { colour: f.colour, hex: f.hex } });

// Weighing needs a server that knows the empty spool's weight; an older one leaves it out of its rows.
const canWeigh = () => ((state.filaments && state.filaments.filaments) || []).some((x) => 'empty_hint' in x);

const rowOf = (f) => ({
  colour: f.colour, hex: f.hex, hex2: f.hex2 || '', material: f.material, finish: f.finish, brand: f.brand,
  spool: f.spool, status: f.status, notes: f.notes, left_g: f.left_g ?? '',
});

const dayOf = (iso) => {
  const [y, m, d] = String(iso).split('-').map(Number);
  return new Date(y, m - 1, d);
};
const daysBetween = (a, b) => Math.round((b - a) / 86400000);
export function dayText(iso) {
  const d = dayOf(iso);
  const now = new Date();
  const ago = daysBetween(d, new Date(now.getFullYear(), now.getMonth(), now.getDate()));
  if (ago === 0) return 'today';
  if (ago === 1) return 'yesterday';
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' });
}

// How far the count was from the scale: drift is weighed minus counted.
const driftText = (g) => (g ? `The count was ${Math.abs(g)} g ${g < 0 ? 'high' : 'low'}.` : 'The count was spot on.');

const weighedText = (f) => (f.weighed ? `Weighed ${dayText(f.weighed.on)}` : '');

async function change(payload) {
  try {
    state.filaments = await qpost('/api/filaments', payload);
  } catch (e) {
    toast(e.message, 5000);
    return null;
  }
  return state.filaments;
}

// What #filBody shows: 'list', 'form', 'shopping' or 'spool'. An answer that comes late redraws only the list.
const onList = () => $('filBody').dataset.view === 'list';

// `from` is what was on screen when a change was started: it goes back to the list unless something else was opened.
function showList(from) {
  if (!onList() && $('filBody').firstChild !== from) return;
  const y = $('fil').scrollTop;
  openFilaments(state.filaments);
  $('fil').scrollTop = y;
}

const setStatus = (f, status) => change({ op: 'save', ...spoolRef(f), row: { ...rowOf(f), status } });

async function markUsedUp(f) {
  const from = $('filBody').firstChild;
  if (!await setStatus(f, 'out')) return;
  showList(from);
  toastAction(`${f.colour} moved to Used up.`, 'Undo', async () => {
    if (await setStatus(f, f.status === 'unopened' ? 'unopened' : 'have')) showList(from);
  });
}

// Put the spool on the scale, type what it reads. Resolves to the answer's rows, or null when nothing was saved.
export async function weighSpool(f) {
  const box = document.createElement('div');
  box.className = 'weigh';
  const num = (labelText, value) => {
    const l = document.createElement('label');
    const t = document.createElement('span');
    t.textContent = labelText;
    const i = document.createElement('input');
    i.type = 'text';
    i.inputMode = 'numeric';
    i.autocomplete = 'off';
    i.enterKeyHint = 'done';
    i.value = value ?? '';
    l.append(t, i);
    box.append(l);
    return [i, l];
  };
  const [gross, grossL] = num('On the scale, spool and all (g)', '');
  grossL.className = 'wgross';
  const out = document.createElement('output');
  out.setAttribute('aria-live', 'polite');
  box.append(out);
  const hint = f.empty_hint;
  const [empty, emptyL] = num(hint ? 'Empty spool (g)' : 'How much does the empty spool weigh? (g)', hint ? hint.g : '');
  emptyL.className = 'wempty';
  if (hint) {
    const from = document.createElement('small');
    from.textContent = hint.from === 'maker' ? 'usual for this maker' : 'from this spool';
    emptyL.append(from);
    empty.oninput = () => { from.hidden = empty.value !== String(hint.g); show(); };
  }
  const grams = (i) => (/^\s*\d{1,5}\s*$/.test(i.value) ? Number(i.value) : null);
  let save = null;
  function show() {
    const g = grams(gross);
    const e = grams(empty);
    const ok = g != null && e != null && g >= e;
    out.textContent = '';
    out.className = '';
    if (ok) {
      const b = document.createElement('b');
      b.textContent = `${g - e} g left`;
      out.append(b);
      if (f.left_g != null) {
        const d = g - e - f.left_g;
        const sm = document.createElement('small');
        sm.textContent = d ? `${Math.abs(d)} g ${d < 0 ? 'less' : 'more'} than counted` : 'just as counted';
        out.append(sm);
      }
    } else if (g != null && e != null) {
      out.className = 'bad';
      out.textContent = `That is less than the empty spool (${e} g).`;
    }
    if (save) save.disabled = !ok;
  }
  gross.oninput = show;
  if (!hint) empty.oninput = show;
  const answer = dialog({
    title: `Weigh ${f.colour}`,
    body: box,
    ok: 'Save',
    read: () => ({ gross: grams(gross), empty: grams(empty) }),
  });
  save = box.closest('dialog').querySelector('button.go');
  show();
  gross.focus();
  const got = await answer;
  if (!got) return null;
  const res = await change({ op: 'weigh', ...spoolRef(f), ...got });
  if (!res) return null;
  const w = res.weighed || {};
  const said = [`${w.left_g} g left.`, w.drift_g == null ? '' : driftText(w.drift_g)].filter(Boolean).join(' ');
  if (w.left_g === 0) {
    const now = (res.filaments || []).find((x) => sameSpool(x, f));
    if (now && !now.out) toastAction(said, 'Mark as used up', () => markUsedUp(now), 8000);
    else toast(said, 5000);
  } else toast(said, 5000);
  return res;
}

function rowButton(cls, label, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.textContent = label;
  b.onclick = (e) => { e.stopPropagation(); onClick(); };
  return b;
}

// The same filament once more: everything but what happened to the old roll.
export function againPreset(f) {
  return {
    ...likePreset(f),
    again: true,
    spool: f.spool,
    empty_g: f.empty_g ?? (f.empty_hint ? f.empty_hint.g : null),
    price: f.price,
    price_g: f.price_g,
    status: 'unopened',
  };
}

// "Ran out 3 Dec · lasted 74 days · 12 prints, 640 g", with only what is known.
function lifeText(f) {
  const life = f.life;
  const parts = [f.out_on ? `Ran out ${dayText(f.out_on)}` : 'Used up'];
  const end = f.out_on || (life && life.to);
  if (life && life.from && end) {
    const days = Math.max(1, daysBetween(dayOf(life.from), dayOf(end)));
    parts.push(`lasted ${days} day${days === 1 ? '' : 's'}`);
  }
  if (life) parts.push(`${life.prints} print${life.prints === 1 ? '' : 's'}, ${Math.round(life.grams)} g`);
  return parts.join(' · ');
}

let shelfOpen = false;

// Used-up spools, folded away under one line.
function usedShelf(spools) {
  const shelf = document.createElement('details');
  shelf.className = 'fused';
  shelf.open = shelfOpen;
  shelf.ontoggle = () => { shelfOpen = shelf.open; };
  const sum = document.createElement('summary');
  sum.textContent = `Used up · ${spools.length}`;
  const ul = document.createElement('ul');
  for (const f of [...spools].sort((a, b) => String(b.out_on || '').localeCompare(String(a.out_on || '')))) {
    const li = document.createElement('li');
    const sw = document.createElement('i');
    sw.style.background = swatchBg(f.hex, f.hex2);
    const t = document.createElement('div');
    const b = document.createElement('b');
    b.textContent = f.colour;
    const kind = document.createElement('small');
    kind.textContent = [f.brand, `${f.material} ${f.finish && f.finish !== 'plain' ? f.finish : ''}`.trim(), f.spool]
      .filter(Boolean).join(' · ');
    const life = document.createElement('small');
    life.className = 'flife';
    life.textContent = lifeText(f);
    t.append(b, kind, life);
    const acts = document.createElement('div');
    acts.className = 'fused-acts';
    if (!f.readonly) {
      acts.append(
        rowButton('mini', 'Buy this again', () => filForm(null, againPreset(f))),
        rowButton('mini', 'Prints and details', () => filForm(f)),
      );
    }
    li.append(sw, t, acts);
    ul.append(li);
  }
  shelf.append(sum, ul);
  return shelf;
}

// Show the list: what is known at once, then what a new read says.
export function openFilaments(cached) {
  if (location.hash !== '#f') return undefined;
  // a form left for another page keeps its step: coming back onto it goes on, not to the same list twice
  if (!leaveView && history.state && history.state.backCloses) history.back();
  $('fil').hidden = false;
  const known = cached || state.filaments;
  if (known) drawList(known);
  else {
    listHead();
    $('filBody').innerHTML = '';
    $('filBody').append(skeletonRows(4));
  }
  return cached ? undefined : refreshFilaments();
}

// Read again. A form or the shopping list stays as it is; only the "No connection" line follows.
export async function refreshFilaments() {
  const data = await loadFilaments(true);
  if (location.hash === '#f' && onList()) drawList(data);
}

// The form and the shopping list have no address of their own: one step of history, so Back returns to the list.
let leaveView = null;
function holdBack() {
  if (leaveView) return;
  const y = $('fil').scrollTop;
  leaveView = backCloses(() => {
    leaveView = null;
    openFilaments();
    $('fil').scrollTop = y;
  });
}

function listHead() {
  if (leaveView) { leaveView(); leaveView = null; }
  $('filAddBtn').hidden = false;
  $('filTitle').textContent = 'Filaments';
  $('filBody').dataset.view = 'list';
}

function drawList(data) {
  listHead();
  const body = $('filBody');
  body.innerHTML = '';
  paintStale('filaments');
  if (data.error) {
    body.append(errorState('Could not load the filament list right now.', () => openFilaments()));
    return;
  }

  const list = data.filaments || [];
  const pr = data.printer || {};
  // Where the spools come from: Spoolman (read-only here) or this site's own list. When Spoolman did not answer,
  // the list still shows, under one amber line saying so.
  const fromSm = data.source === 'spoolman';
  $('filAddBtn').hidden = fromSm;
  if (fromSm) {
    const src = document.createElement('p');
    src.className = 'fsource';
    src.append(document.createTextNode('From Spoolman'));
    if (/^https?:\/\//.test(cfg.spoolmanUrl || '')) {
      const a = document.createElement('a');
      a.href = cfg.spoolmanUrl;
      a.target = '_blank';
      a.rel = 'noopener';
      a.textContent = cfg.spoolmanUrl.replace(/^https?:\/\//, '').replace(/\/$/, '');
      src.append(document.createTextNode(' · '), a);
    }
    body.append(src);
  }
  if (data.spoolman && data.spoolman.ok === false) {
    const w = document.createElement('p');
    w.className = 'fwarn';
    w.setAttribute('role', 'status');
    w.textContent = data.spoolman.message || 'Spoolman didn’t answer; showing your filament list';
    body.append(w);
  }
  // Which head each listed spool is loaded on, by the same matching as the "In the printer now" cards.
  // Nothing when no printer is set up or it did not answer.
  // An unsure match tags its spool and the close alternatives "maybe on head N", never as fact.
  const onHeads = new Map();
  const maybeHeads = new Map();
  const tagOn = (map, f, n) => { if (!map.has(f)) map.set(f, []); map.get(f).push(n); };
  if (hasPrinter() && pr.heads) {
    const mine = list.filter(usable);
    for (const h of pr.heads) {
      if (!h.present) continue;
      const m = headName(h, mine);
      if (!m.matched) continue;
      const hits = [m, ...(m.sure ? [] : m.alts)].map((s) => mine.find((x) => sameSpool(x, s))).filter(Boolean);
      for (const hit of hits) tagOn(m.sure ? onHeads : maybeHeads, hit, h.head);
    }
  }
  const h2 = (t) => { const h = document.createElement('h2'); h.textContent = t; return h; };

  // One tap to what needs buying: spools marked out or running low.
  if (list.length) {
    const need = toBuy(list).length;
    const shop = document.createElement('button');
    shop.type = 'button';
    shop.className = 'fshopbtn' + (need ? ' has' : '');
    shop.append(svgIcon('cart', 18), document.createElement('span'), document.createElement('small'));
    shop.children[1].textContent = 'Shopping list';
    shop.children[2].textContent = need ? `${need} to buy` : 'nothing needed';
    shop.onclick = () => openShopping(list);
    body.append(shop);
  }

  if (hasPrinter()) body.append(h2(pr.state ? `In the printer now · ${pr.state}` : 'In the printer now'));
  if (!hasPrinter()) { /* no printer set up: nothing about one */ } else if (pr.heads) {
    const grid = document.createElement('div');
    grid.className = 'heads-grid';
    for (const h of pr.heads) {
      const f = headName(h, list.filter(usable));
      const c = document.createElement('div');
      c.className = 'head-card' + (h.present ? '' : ' empty-head');
      const sw = document.createElement('i');
      sw.style.background = h.present ? swatchBg(h.hex) : 'transparent';
      const txt = document.createElement('div');
      const b = document.createElement('b');
      const unsure = h.present && f.matched && !f.sure;
      b.textContent = !h.present ? `Head ${h.head}: Empty`
        : `Head ${h.head}: ${f.matched ? (unsure ? 'maybe ' : '') + f.colour : h.hex}`;
      const sm = document.createElement('small');
      sm.textContent = !h.present
        ? 'No spool loaded'
        : (f.matched && !unsure ? [f.brand, `${f.material} ${f.finish || ''}`.trim()].filter(Boolean).join(' · ')
          : [h.vendor, h.type, h.sub].filter(Boolean).join(' '));
      txt.append(b, sm);
      if (unsure) {
        // Not sure which of the close spools this is: say so, with the names it could be and why.
        const names = spoolShortNames([f, ...f.alts]);
        const q = document.createElement('small');
        q.className = 'head-unsure';
        q.textContent = 'Not sure which spool'
          + (names.length > 1 ? `: ${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}` : '');
        txt.append(q);
        if (f.why) {
          const w = document.createElement('small');
          w.textContent = f.why;
          txt.append(w);
        }
        c.title = [q.textContent, f.why].filter(Boolean).join(' · ');
      }
      c.append(sw, txt);
      if (h.present) wireHeadCard(c, h, f, () => { if (onList()) openFilaments(data); });
      if (h.present && !f.matched && !fromSm) {
        const add = document.createElement('button');
        add.type = 'button';
        add.className = 'mini';
        add.textContent = '+ Add to my spools';
        add.onclick = (e) => { e.stopPropagation(); filForm(null, headPreset(h)); };
        c.append(add);
      }
      grid.append(c);
    }
    body.append(grid);
  } else {
    body.append(emptyState({ icon: 'model', title: 'Printer not reachable', text: 'Could not check which spools are loaded right now.' }));
  }

  if (!list.length && fromSm) {
    body.append(emptyState({ icon: 'model', title: 'No spools in Spoolman yet', text: 'Add your spools in Spoolman; archived spools are left out here.' }));
  } else if (!list.length) {
    body.append(emptyState({
      icon: 'model',
      title: 'No spools listed yet',
      text: 'Add your spools here so you can preview models in colours you own.',
      actionLabel: '+ Add a spool',
      onAction: () => filForm(null),
    }));
  } else {
    for (const [k, fs] of groupBy(list.filter((f) => !f.out))) {
      body.append(h2(`${k} · ${fs.length}`));
      const grp = document.createElement('div');
      grp.className = 'fil-group';
      for (const f of fs) {
        const r = document.createElement('div');
        r.className = 'frow tap' + (!usable(f) ? ' dim' : '');
        const sw = document.createElement('i');
        sw.style.background = swatchBg(f.hex, f.hex2);
        const t = document.createElement('div');
        const b = document.createElement('b');
        b.textContent = f.colour;
        const sm = document.createElement('small');
        sm.textContent = [f.brand, f.spool, leftText(f), f.notes].filter(Boolean).join(' · ');
        // Where the spool is and its status sit beside the name, so the row's right side only holds its buttons.
        const tags = document.createElement('span');
        tags.className = 'ftags';
        for (const [map, word] of [[onHeads, 'on'], [maybeHeads, 'maybe on']]) {
          const hs = map.get(f);
          if (!hs) continue;
          const tag = document.createElement('span');
          tag.className = 'status-tag onhead' + (word === 'on' ? '' : ' maybe');
          tag.textContent = `${word} ${hs.length > 1 ? 'heads' : 'head'} ${hs.join(', ')}`;
          tags.append(tag);
        }
        if (f.status && f.status !== 'have') {
          const tag = document.createElement('span');
          tag.className = 'status-tag ' + f.status;
          tag.textContent = f.status;
          tags.append(tag);
        }
        if (f.low && !f.out) {
          const tag = document.createElement('span');
          tag.className = 'status-tag low';
          tag.textContent = 'running low';
          tags.append(tag);
        }
        const top = document.createElement('span');
        top.className = 'fname';
        top.append(b);
        if (tags.childNodes.length) top.append(tags);
        t.append(top, sm);
        if (f.weighed) {
          const when = document.createElement('small');
          when.className = 'fweighed';
          when.textContent = weighedText(f);
          t.append(when);
        }
        // Two real buttons instead of one row-button, so keyboards and screen readers reach both; a tap
        // anywhere else on the row still opens the spool.
        const right = document.createElement('em');
        const weigh = f.left_g === 0
          ? rowButton('fweigh', 'Mark as used up', () => markUsedUp(f))
          : rowButton('fweigh', 'Weigh', async () => { if (await weighSpool(f)) showList(); });
        if (f.left_g !== 0) {
          weigh.setAttribute('aria-label', `Weigh ${f.colour}`);
          weigh.hidden = !canWeigh();
        }
        if (f.readonly) {
          // A Spoolman spool: changed in Spoolman, not here.
          const ro = document.createElement('small');
          ro.className = 'fro';
          ro.textContent = 'change it in Spoolman';
          right.append(weigh, rowButton('mini', 'Label', () => labelDialog(f)), ro);
          r.className = 'frow' + (!usable(f) ? ' dim' : '') + ' ro';
          r.append(sw, t, right);
          grp.append(r);
          continue;
        }
        const copy = document.createElement('button');
        copy.type = 'button';
        copy.className = 'fcopy';
        copy.setAttribute('aria-label', `Add another like ${f.colour}`);
        copy.title = 'Add another like this';
        copy.append(svgIcon('plus', 14), document.createElement('span'));
        copy.lastChild.textContent = 'Another';
        copy.onclick = (e) => { e.stopPropagation(); filForm(null, likePreset(f)); };
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'fedit';
        edit.setAttribute('aria-label', `Change ${f.colour}`);
        edit.append(svgIcon('edit', 15));
        right.append(weigh, copy, edit);
        r.append(sw, t, right);
        r.onclick = () => filForm(f);
        grp.append(r);
      }
      body.append(grp);
    }
    const used = list.filter((f) => f.out);
    if (used.length) body.append(usedShelf(used));
  }

  const p = document.createElement('p');
  p.className = 'fnote';
  if (fromSm) p.append('Your spools come from Spoolman; add, change or archive them there. ');
  else p.append('Your spool list is kept with your print library. ');
  if (data.link && /^https?:\/\//.test(data.link)) {
    const a = document.createElement('a');
    a.target = '_blank';
    a.rel = 'noopener';
    a.href = data.link;
    a.textContent = 'Open the list';
    p.append(a, '. ');
  }
  if (list.length && !fromSm) p.append('Tap a spool to change it or mark it used up.');
  body.append(p);
}

// "about 80 g left" for a spool whose amount is known; nothing when it is not (or the spool is used up).
export function leftText(f) {
  return f.left_g == null || f.out ? '' : `about ${f.left_g} g left`;
}

// Spools to buy again: the list's spools marked out or running low. A Spoolman spool read-only here is out because
// it was used up there, and buying it is done in Spoolman, so it is not on this list.
export function toBuy(list) {
  return list.filter((f) => (f.out ? !f.readonly : f.low));
}

// The shopping list: one plain view to read in a shop, big swatches first.
export function openShopping(list) {
  const body = $('filBody');
  const y = $('fil').scrollTop;
  holdBack();
  $('filAddBtn').hidden = true;
  body.dataset.view = 'shopping';
  body.innerHTML = '';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'mini fshopback';
  back.textContent = '‹ All spools';
  back.onclick = () => { openFilaments(); $('fil').scrollTop = y; };
  const h = document.createElement('h2');
  h.textContent = 'Shopping list';
  body.append(back, h);
  const items = toBuy(list).sort((a, b) => (b.out - a.out) || (a.left_g ?? 0) - (b.left_g ?? 0));
  if (!items.length) {
    body.append(emptyState({
      icon: 'check',
      title: 'Nothing to buy',
      text: 'No spool is used up or running low.',
    }));
  } else {
    const ul = document.createElement('ul');
    ul.className = 'fshop';
    for (const f of items) {
      const li = document.createElement('li');
      const sw = document.createElement('i');
      sw.style.background = swatchBg(f.hex, f.hex2);
      const t = document.createElement('div');
      const b = document.createElement('b');
      b.textContent = f.colour;
      const kind = document.createElement('span');
      kind.textContent = [f.material, f.finish && f.finish !== 'plain' ? f.finish : ''].filter(Boolean).join(' ');
      const more = document.createElement('small');
      more.textContent = [f.brand, f.spool].filter(Boolean).join(' · ');
      const why = document.createElement('span');
      why.className = 'status-tag ' + (f.out ? 'out' : 'low');
      why.textContent = f.out ? 'used up' : `running low · ${leftText(f).replace('about ', '')}`;
      t.append(b, kind);
      if (more.textContent) t.append(more);
      t.append(why);
      if (f.out && !f.readonly) t.append(rowButton('mini fagain', 'Buy this again', () => filForm(null, againPreset(f))));
      li.append(sw, t);
      ul.append(li);
    }
    body.append(ul);
  }
  const p = document.createElement('p');
  p.className = 'fnote';
  p.textContent = 'A spool shows here when its status is out, or when only a little of it is left (with grams left filled in).';
  body.append(p);
  $('fil').scrollTop = 0;
  back.focus();
}

// What a printer head reports, as the start of a new spool row. The printer's maker name is only kept when it
// is a real one ("Generic" says nothing).
export function headPreset(h) {
  const sub = (h.sub || '').toLowerCase();
  const finish = /matte/.test(sub) ? 'matte' : /silk/.test(sub) ? 'silk' : /speed|hs|hf/.test(sub) ? 'high speed' : 'plain';
  const vendor = h.vendor && !/^generic$/i.test(h.vendor) ? h.vendor : '';
  return { hex: h.hex, material: (h.type || 'PLA').toUpperCase(), finish, brand: [vendor, h.sub].filter(Boolean).join(' ') };
}

// A spool on the list as the start of another one: what makes it this filament is kept, what belongs to
// one roll (size, status, notes) starts empty.
export function likePreset(f) {
  return {
    like: f.colour,
    colour: f.colour,
    hex: f.hex,
    hex2: f.hex2 || '',
    material: f.material,
    finish: f.finish,
    brand: f.brand,
    full_g: f.full_g,
    nozzle_c: f.nozzle_c,
    bed_c: f.bed_c,
  };
}

// preset: values to start a new spool from (a spool that is in the printer now, or one already listed).
// undo: { which: 'hex' | 'hex2', old } after a colour was fixed from a photo, shown with Undo while the form is open.
export function filForm(f, preset, undo) {
  const body = $('filBody');
  const y = $('fil').scrollTop;
  holdBack();
  $('filAddBtn').hidden = true;
  body.dataset.view = 'form';
  body.innerHTML = '';
  const h = document.createElement('h2');
  h.textContent = f ? 'Change spool' : 'Add a spool';
  body.append(h);
  if (!f && preset && preset.like) {
    const c = document.createElement('p');
    c.className = 'fnote flike';
    c.textContent = preset.again
      ? `The same as the used-up “${preset.like}”, not opened yet. Check it and add it.`
      : `Copied from “${preset.like}”. Change what differs, such as the spool size.`;
    body.append(c);
  }

  const form = document.createElement('form');
  form.className = 'fform';
  const field = (label, el) => {
    const l = document.createElement('label');
    const s = document.createElement('span');
    s.textContent = label;
    l.append(s, el);
    form.append(l);
    return el;
  };
  const text = (label, val, ph) => {
    const i = document.createElement('input');
    i.type = 'text';
    i.value = val || '';
    i.placeholder = ph || '';
    i.autocomplete = 'off';
    return field(label, i);
  };
  const pick = (label, val, opts) => {
    const sel = document.createElement('select');
    for (const o of opts) {
      const op = document.createElement('option');
      op.value = op.textContent = o;
      op.selected = o === val;
      sel.append(op);
    }
    if (val && !opts.includes(val)) {
      const op = document.createElement('option');
      op.value = op.textContent = val;
      op.selected = true;
      sel.append(op);
    }
    return field(label, sel);
  };

  const OTHER = 'Other…';
  // A dropdown with an "Other…" choice that opens a text box, for lists that cover most cases but not all.
  const pickOr = (label, val, groups, ph) => {
    const wrap = document.createElement('div');
    wrap.className = 'pickor';
    const sel = document.createElement('select');
    const flat = [];
    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = '—';
    sel.append(blank);
    for (const [g, opts] of groups) {
      const parent = g ? document.createElement('optgroup') : sel;
      if (g) { parent.label = g; sel.append(parent); }
      for (const o of opts) {
        const op = document.createElement('option');
        op.value = op.textContent = o;
        parent.append(op);
        flat.push(o);
      }
    }
    const oth = document.createElement('option');
    oth.value = oth.textContent = OTHER;
    sel.append(oth);
    const box = document.createElement('input');
    box.type = 'text';
    box.placeholder = ph || '';
    box.autocomplete = 'off';
    const sync = () => { box.hidden = sel.value !== OTHER; };
    const api = {
      el: wrap,
      sel,
      get value() { return sel.value === OTHER ? box.value.trim() : sel.value; },
      set value(v) {
        v = (v || '').trim();
        const hit = flat.find((o) => o.toLowerCase() === v.toLowerCase());
        sel.value = hit || (v ? OTHER : '');
        box.value = hit ? '' : v;
        sync();
      },
      onchange: null,
    };
    sel.onchange = () => { sync(); if (sel.value === OTHER) box.focus(); if (api.onchange) api.onchange(); };
    box.oninput = () => { if (api.onchange) api.onchange(); };
    wrap.append(sel, box);
    const l = document.createElement('div');
    l.className = 'flabel';
    const sp = document.createElement('span');
    sp.textContent = label;
    l.append(sp, wrap);
    form.append(l);
    api.value = val;
    return api;
  };
  const block = (label, el) => {
    const l = document.createElement('div');
    l.className = 'flabel';
    const sp = document.createElement('span');
    sp.textContent = label;
    l.append(sp, el);
    form.append(l);
    return l;
  };

  const p0 = (!f && preset) || {};
  if (!f) form.append(filamentSearch((item) => fillListed(item)));
  // What is loaded in the printer now: one tap fills the form from that head.
  const heads = !f && !p0.like && hasPrinter() && state.filaments && state.filaments.printer && state.filaments.printer.heads
    ? state.filaments.printer.heads.filter((x) => x.present && x.hex) : [];
  if (heads.length) {
    const wrap = document.createElement('div');
    wrap.className = 'fromheads';
    const cap = document.createElement('span');
    cap.textContent = 'In the printer now: tap one to start from it';
    const row = document.createElement('div');
    for (const x of heads) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini';
      const sw = document.createElement('i');
      sw.style.background = x.hex;
      b.append(sw, `Head ${x.head} · ${[x.type, x.sub].filter(Boolean).join(' ')}`);
      b.onclick = () => fill(headPreset(x));
      row.append(b);
    }
    wrap.append(cap, row);
    form.append(wrap);
  }

  // Maker, line and material come first: they decide which of a maker's named colours are offered below.
  const b0 = splitBrand(f ? f.brand : p0.brand);
  const maker = pickOr('Maker', b0.maker, MAKERS, 'Maker name');
  const line = text('Line or pack (optional)', b0.line, 'e.g. matte, Silk PLA+, 8-pack');
  const material = pick('Material', f ? f.material : (p0.material || 'PLA'), ['PLA', 'PETG', 'TPU', 'ABS', 'ASA']);
  const finish = pick('Finish', f ? f.finish : (p0.finish || 'plain'), ['plain', 'matte', 'silk', 'high speed']);

  const named = document.createElement('div');
  named.className = 'named';
  const namedBlock = block('', named);
  const colour = text('Colour name', f ? f.colour : p0.colour, 'e.g. Olive Green');

  const hexWrap = document.createElement('div');
  hexWrap.className = 'hexwrap';
  const known = ((state.filaments && state.filaments.filaments) || []).filter((x) => x.hex && x.hex !== 'rainbow')
    .map((x) => ({ hex: x.hex, label: x.colour }));
  const h0 = f ? f.hex : p0.hex;
  const hex = colorPicker(h0 && h0 !== 'rainbow' ? h0 : '#808080', known);
  const hex2 = colorPicker((f ? f.hex2 : p0.hex2) || '#C0C0C0', known);
  hex2.el.classList.add('second');
  const check = (labelText, on) => {
    const c = document.createElement('input');
    c.type = 'checkbox';
    c.checked = on;
    const l = document.createElement('label');
    l.className = 'inline';
    l.append(c, ' ' + labelText);
    return [c, l];
  };
  const [dual, dualL] = check('dual colour (two colours side by side in one strand)', !!(f ? f.hex2 : p0.hex2));
  const [rb, rbl] = check('rainbow / gradient', h0 === 'rainbow');
  const cap2 = document.createElement('small');
  cap2.className = 'cap2';
  cap2.textContent = 'Second colour';
  const kinds = () => {
    hex.disable(rb.checked);
    cap2.hidden = hex2.el.hidden = !dual.checked || rb.checked;
  };
  dual.onchange = () => { if (dual.checked) rb.checked = false; kinds(); };
  rb.onchange = () => { if (rb.checked) dual.checked = false; kinds(); };
  kinds();
  hexWrap.append(hex.el, dualL, cap2, hex2.el, rbl);
  if (undo) {
    const u = document.createElement('p');
    u.className = 'fundo';
    const sw = document.createElement('i');
    sw.style.background = undo.old;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'mini';
    b.textContent = 'Undo';
    b.onclick = () => {
      (undo.which === 'hex2' ? hex2 : hex).set(undo.old);
      submit({ stay: 'Colour put back.' });
    };
    u.append(`${undo.which === 'hex2' ? 'Second colour' : 'Colour'} fixed from a photo. It was `, sw, ` ${undo.old}`, b);
    hexWrap.append(u);
  }
  const fromPhoto = document.createElement('button');
  fromPhoto.type = 'button';
  fromPhoto.className = 'mini';
  fromPhoto.textContent = 'Fix from a print photo…';
  fromPhoto.hidden = true;
  hexWrap.append(fromPhoto);
  block('Colour', hexWrap);

  const spool = pickOr('Spool size', f ? f.spool : (p0.spool || ''), [['', SPOOL_SIZES]], 'e.g. 750 g, 250 g x 4');
  const status = pick('Status', f ? f.status : (p0.status || 'have'), ['have', 'unopened', 'out']);
  // Grams left on this roll: empty means not known. Printed jobs take their grams off it.
  const left = document.createElement('input');
  left.type = 'number';
  left.inputMode = 'numeric';
  left.min = '0';
  left.step = '1';
  left.placeholder = 'not known';
  left.value = f && f.left_g != null ? String(f.left_g) : '';
  field('Grams left (optional)', left);
  const number = (val) => {
    const i = document.createElement('input');
    i.type = 'number';
    i.inputMode = 'numeric';
    i.min = '0';
    i.step = '1';
    i.placeholder = 'not known';
    i.value = String(val ?? '');
    return i;
  };
  const weighNote = document.createElement('small');
  weighNote.className = 'fweighnote';
  const noteWeighed = () => {
    weighNote.textContent = f && f.weighed
      ? `${weighedText(f)}.${f.weighed.drift_g == null ? '' : ' ' + driftText(f.weighed.drift_g)}`
      : '';
    weighNote.hidden = !weighNote.textContent;
  };
  noteWeighed();
  form.append(weighNote);
  const emptyG = document.createElement('input');
  emptyG.type = 'number';
  emptyG.inputMode = 'numeric';
  emptyG.min = '0';
  emptyG.step = '1';
  emptyG.placeholder = f && f.empty_hint ? `${f.empty_hint.g}, usual for this maker` : 'not known';
  emptyG.value = String((f ? f.empty_g : p0.empty_g) ?? '');
  let emptyWas = f ? emptyG.value : '';
  if (f && canWeigh()) {
    const b = rowButton('mini fweighbtn', 'Weigh it', async () => {
      const res = await weighSpool(f);
      const now = res && (res.filaments || []).find((x) => sameSpool(x, f));
      if (!now) return;
      Object.assign(f, now);       // the rest of the form keeps what is being typed
      left.value = String(now.left_g ?? '');
      emptyG.value = emptyWas = String(now.empty_g ?? '');
      noteWeighed();
    });
    form.append(b);
  }
  if (canWeigh()) field('Empty spool weighs, g (optional)', emptyG);
  // What was paid and how many grams that bought: what each print's cost is worked out from.
  const num = (label, val, ph) => {
    const i = document.createElement('input');
    i.type = 'number';
    i.inputMode = 'decimal';
    i.min = '0';
    i.step = 'any';
    i.placeholder = ph;
    i.value = String(val ?? '');
    return field(label, i);
  };
  const price = num(`Price paid${cfg.currency ? `, ${cfg.currency}` : ''} (optional)`, f ? f.price : p0.price, 'not known');
  const sizeG = () => {
    const m = /^([\d.]+)\s*(k?g)(?:\s*x\s*(\d+))?$/i.exec(spool.value.trim());
    return m ? Math.round(m[1] * (m[2].toLowerCase() === 'kg' ? 1000 : 1) * (m[3] || 1)) : null;
  };
  const priceG = num('Grams that price bought', (f ? f.price_g : p0.price_g) ?? sizeG(), 'e.g. 1000');
  const priceWas = f ? [price.value, priceG.value] : ['', ''];
  let gramsTyped = !!(f && f.price_g);     // until then the spool size fills it in
  priceG.oninput = () => { gramsTyped = true; };
  spool.onchange = () => { if (!gramsTyped) priceG.value = String(sizeG() ?? ''); };
  // A server with the shared list also keeps these three; a preset's values count as changes, so they are saved.
  const src = f || p0;
  const full = number(src.full_g);
  const nozzle = number(src.nozzle_c);
  const bed = number(src.bed_c);
  const was = f ? { full: full.value, nozzle: nozzle.value, bed: bed.value } : { full: '', nozzle: '', bed: '' };
  field('A new spool holds, g (optional)', full);
  const temps = document.createElement('div');
  temps.className = 'ftemps';
  for (const [name, input] of [['Nozzle °C', nozzle], ['Bed °C', bed]]) {
    const l = document.createElement('label');
    const s = document.createElement('span');
    s.textContent = name;
    l.append(s, input);
    temps.append(l);
  }
  block('Temperatures (optional)', temps);
  const notes = text('Notes', f && f.notes, '');

  // The maker's own named colours for this line, when the table has them: one tap sets name and colour.
  const offer = () => {
    const list = makerColours(maker.value, material.value);
    named.innerHTML = '';
    namedBlock.hidden = !list.length;
    if (!list.length) return;
    namedBlock.firstChild.textContent = `${maker.value} ${material.value} colours: tap one`;
    for (const [n, h] of list) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'mini';
      const sw = document.createElement('i');
      sw.style.background = h;
      b.append(sw, n);
      b.onclick = () => { colour.value = n; rb.checked = false; kinds(); hex.set(h); };
      named.append(b);
    }
  };
  maker.onchange = offer;
  material.addEventListener('change', offer);
  offer();
  const brandText = () => [maker.value, line.value.trim()].filter(Boolean).join(' ');

  const setPick = (sel, v) => {
    if (!v) return;
    if (![...sel.options].some((o) => o.value === v)) {
      const op = document.createElement('option');
      op.value = op.textContent = v;
      sel.append(op);
    }
    sel.value = v;
  };
  function fill(p) {
    rb.checked = false;
    dual.checked = false;
    kinds();
    full.value = nozzle.value = bed.value = '';
    hex.set(p.hex);
    setPick(material, p.material);
    setPick(finish, p.finish);
    if (p.brand) {
      const sb = splitBrand(p.brand);
      maker.value = sb.maker;
      line.value = sb.line;
    }
    offer();
    colour.focus();
    toast('Filled in from the printer. Give it a name and check the maker.');
  }

  // Every fact of the list's entry replaces what was there, so a second pick leaves nothing of the first behind.
  function fillListed(item) {
    rb.checked = false;
    dual.checked = !!item.hex2;
    kinds();
    hex.set(item.hex || '#808080');
    if (item.hex2) hex2.set(item.hex2);
    maker.value = item.maker || '';
    line.value = '';
    setPick(material, item.material);
    setPick(finish, listFinish(item));
    colour.value = item.colour || item.material || '';
    const g = item.weight_g;
    spool.value = !g ? '' : g >= 1000 && g % 1000 === 0 ? `${g / 1000} kg` : `${g} g`;
    left.value = full.value = String(g ?? '');
    emptyG.value = String(item.empty_g ?? '');
    if (item.empty_g != null && !emptyG.isConnected) full.parentElement.before(emptyLabel());
    nozzle.value = String(item.nozzle_c ?? '');
    bed.value = String(item.bed_c ?? '');
    offer();
  }
  function emptyLabel() {
    const l = document.createElement('label');
    const s = document.createElement('span');
    s.textContent = 'Empty spool weighs, g (optional)';
    l.append(s, emptyG);
    return l;
  }

  // after: { stay: toast text, undo } keeps the form open on the saved spool instead of going back to the list.
  const send = async (payload, after) => {
    save.disabled = true;
    try {
      state.filaments = await qpost('/api/filaments', payload);
      if (!after) toast(payload.op === 'delete' ? 'Spool removed.' : 'Spool saved.');
    } catch (e) {
      toast(e.message, 5000);
      save.disabled = false;
      return;
    }
    if (!form.isConnected) return;       // something else was opened while it saved
    if (after) {
      const rows = state.filaments.filaments || [];
      const r = rows.find((x) => x.line === f.line && x.colour === payload.row.colour)
        || rows.find((x) => x.colour === payload.row.colour && x.hex === payload.row.hex);
      toast(after.stay);
      if (r) { filForm(r, null, after.undo); return; }
    }
    openFilaments();
    $('fil').scrollTop = y;
  };

  const btns = document.createElement('div');
  btns.className = 'fbtns';
  const save = document.createElement('button');
  save.type = 'submit';
  save.className = 'wide';
  save.textContent = f ? 'Save changes' : 'Add spool';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.className = 'mini';
  cancel.textContent = 'Cancel';
  cancel.onclick = () => { openFilaments(); $('fil').scrollTop = y; };
  btns.append(save, cancel);
  if (f && f.left_g === 0 && !f.out) {
    btns.append(rowButton('mini', 'Mark as used up', () => { status.value = 'out'; submit(); }));
  }
  if (f && f.out) btns.append(rowButton('mini', 'Buy this again', () => filForm(null, againPreset(f))));
  if (f) btns.append(rowButton('mini', 'Print a label', () => labelDialog(f)));
  if (f) {
    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'mini';
    again.textContent = '+ Add another like this';
    again.onclick = () => filForm(null, likePreset(f));
    btns.append(again);
  }
  if (f) {
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'mini danger-btn';
    del.textContent = 'Remove from the list';
    del.onclick = async () => {
      if (await sure({
        title: `Remove “${f.colour}”?`,
        text: `${f.brand || f.material} leaves the filament list. For an empty spool, set Status to out instead.`,
        ok: 'Remove',
        danger: true,
      })) send({ op: 'delete', line: f.line, was: { colour: f.colour, hex: f.hex } });
    };
    btns.append(del);
  }
  form.append(btns);
  form.onsubmit = (e) => { e.preventDefault(); submit(); };
  function submit(after) {
    if (!colour.value.trim()) { toast('Enter a colour name first.'); colour.focus(); return; }
    const row = {
      colour: colour.value.trim(),
      hex: rb.checked ? 'rainbow' : hex.value,
      hex2: dual.checked && !rb.checked ? hex2.value : '',
      material: material.value,
      finish: finish.value,
      brand: brandText(),
      spool: spool.value,
      status: status.value,
      notes: notes.value.trim(),
      left_g: left.value.trim() === '' ? '' : Math.max(0, Math.round(Number(left.value))),
    };
    if (emptyG.value !== emptyWas) row.empty_g = emptyG.value === '' ? '' : Math.max(0, Math.round(Number(emptyG.value)));
    if (price.value !== priceWas[0] || (price.value && priceG.value !== priceWas[1])) {
      if (price.value && !priceG.value) { toast('How many grams did that price buy?'); priceG.focus(); return; }
      row.price = price.value;
      row.price_g = priceG.value;
    }
    const whole = (i) => (i.value.trim() === '' ? '' : Math.max(0, Math.round(Number(i.value))));
    if (full.value !== was.full) row.full_g = whole(full);
    if (nozzle.value !== was.nozzle || bed.value !== was.bed) Object.assign(row, { nozzle_c: whole(nozzle), bed_c: whole(bed) });
    send(f ? { op: 'save', line: f.line, was: { colour: f.colour, hex: f.hex }, row } : { op: 'add', row }, after);
  }
  body.append(form);
  if (f) {
    // What this spool printed, with photos; one of them can set its true colour.
    const ctl = {
      current: (which) => (which === 'hex2' ? hex2 : hex).value,
      fix: (which, v) => {
        const old = ctl.current(which);
        (which === 'hex2' ? hex2 : hex).set(v);
        submit({ stay: 'Colour fixed from the photo.', undo: { which, old } });
      },
      onPhotos: () => { fromPhoto.hidden = rb.checked; fromPhoto.onclick = () => ctl.offer(); },
    };
    body.append(spoolPrints(f, ctl));
  }
  $('fil').scrollTop = 0;
  if (!undo) colour.focus();
}

export function initFilaments() {
  $('fclose').onclick = () => back('#/');
  $('filAddBtn').onclick = () => filForm(null);
}
