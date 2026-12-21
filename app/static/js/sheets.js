// Secondary workspace sheets: Filaments, Printed History, Collections, Printer + Live Camera, Catalog, Setup.

import {
  $, enc, cfg, inCatLib, parentOf, projName, baseName, stem, dirHash, viewHash, srcHash, thumbUrl,
  fmtSize, fmtMin, fmtEst, hexDist, swatchBg, usable, qDescribe, isTyping,
  busyPrinter, stripText, printedAt, hasPrinter,
} from './utils.js';
import {
  state, hooks, qpost, loadQueue, loadFilaments, loadColl, loadCatalog,
  nowPrintingId, back,
} from './api.js';
import {
  ask, sure, dialog, toast, toastAction, card, section, svgIcon, emptyState, errorState,
  skeletonGrid, skeletonRows, openPhoto, logPhotos, applyBadges, qBadge, badgeState,
} from './ui.js';
import { addPhoto, printPhotos } from './queue.js';
import { renderDays } from './planner.js';
import { suggestCatalog, libraryHasFolders } from './setup.js';
import { colorPicker } from './colorpick.js';
import { spoolPrints } from './spoolprints.js';
import { wireHeadCard } from './headspool.js';
import { MAKERS, SPOOL_SIZES, splitBrand, makerColours } from './filament-data.js';
import { rowCard, collectionCard, isCatId, TEXT as CAT } from './catalogs.js';

// ================================================================== Filaments helpers & sheet
// The same spool in two lists: Spoolman spools by their id, this site's own list by its line.
function sameSpool(a, b) {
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

export async function openFilaments(cached) {
  if (location.hash !== '#f') return;
  $('fil').hidden = false;
  $('filAddBtn').hidden = false;
  const body = $('filBody');
  let data = cached;
  if (!data) {
    body.innerHTML = '';
    body.append(skeletonRows(4));
    data = await loadFilaments(true);
    if (location.hash !== '#f') return;
  }
  body.innerHTML = '';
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
      if (h.present) wireHeadCard(c, h, f, () => openFilaments(data));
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
    for (const [k, fs] of groupBy(list)) {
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
        // Two real buttons instead of one row-button, so keyboards and screen readers reach both; a tap
        // anywhere else on the row still opens the spool.
        const right = document.createElement('em');
        if (f.readonly) {
          // A Spoolman spool: changed in Spoolman, not here.
          const ro = document.createElement('small');
          ro.className = 'fro';
          ro.textContent = 'change it in Spoolman';
          right.append(ro);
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
        right.append(copy, edit);
        r.append(sw, t, right);
        r.onclick = () => filForm(f);
        grp.append(r);
      }
      body.append(grp);
    }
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

// Spools to buy again: marked out, or running low.
export function toBuy(list) {
  return list.filter((f) => f.out || f.low);
}

// The shopping list: one plain view to read in a shop, big swatches first.
export function openShopping(list) {
  const body = $('filBody');
  const y = $('fil').scrollTop;
  $('filAddBtn').hidden = true;
  body.innerHTML = '';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'mini fshopback';
  back.textContent = '‹ All spools';
  back.onclick = async () => { await openFilaments(); $('fil').scrollTop = y; };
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
  };
}

// preset: values to start a new spool from (a spool that is in the printer now, or one already listed).
// undo: { which: 'hex' | 'hex2', old } after a colour was fixed from a photo, shown with Undo while the form is open.
export function filForm(f, preset, undo) {
  const body = $('filBody');
  const y = $('fil').scrollTop;
  $('filAddBtn').hidden = true;
  body.innerHTML = '';
  const h = document.createElement('h2');
  h.textContent = f ? 'Change spool' : 'Add a spool';
  body.append(h);
  if (!f && preset && preset.like) {
    const c = document.createElement('p');
    c.className = 'fnote flike';
    c.textContent = `Copied from “${preset.like}”. Change what differs, such as the spool size.`;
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

  const spool = pickOr('Spool size', f ? f.spool : '', [['', SPOOL_SIZES]], 'e.g. 750 g, 250 g x 4');
  const status = pick('Status', f ? f.status : 'have', ['have', 'unopened', 'out']);
  // Grams left on this roll: empty means not known. Printed jobs take their grams off it.
  const left = document.createElement('input');
  left.type = 'number';
  left.inputMode = 'numeric';
  left.min = '0';
  left.step = '1';
  left.placeholder = 'not known';
  left.value = f && f.left_g != null ? String(f.left_g) : '';
  field('Grams left (optional)', left);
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
    if (after) {
      const rows = state.filaments.filaments || [];
      const r = rows.find((x) => x.line === f.line && x.colour === payload.row.colour)
        || rows.find((x) => x.colour === payload.row.colour && x.hex === payload.row.hex);
      toast(after.stay);
      if (r) { filForm(r, null, after.undo); return; }
    }
    await openFilaments();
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
  cancel.onclick = async () => { await openFilaments(); $('fil').scrollTop = y; };
  btns.append(save, cancel);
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

// ================================================================== Printed history
// A sideways strip of pictures gets ‹ › buttons when not all of it fits, so a mouse can page through it
// (a finger just swipes).
function stripNav(strip) {
  const wrap = document.createElement('div');
  wrap.className = 'hpicswrap';
  const mk = (dir, label) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'hnav ' + (dir < 0 ? 'prev' : 'next');
    b.setAttribute('aria-label', label);
    b.append(svgIcon(dir < 0 ? 'chevLeft' : 'chevRight', 18));
    b.onclick = () => strip.scrollBy({ left: dir * Math.max(200, strip.clientWidth * 0.8), behavior: 'smooth' });
    return b;
  };
  const prev = mk(-1, 'Earlier photos');
  const next = mk(1, 'More photos');
  const sync = () => {
    prev.hidden = strip.scrollLeft < 4;
    next.hidden = strip.scrollLeft + strip.clientWidth > strip.scrollWidth - 4;
  };
  strip.addEventListener('scroll', sync, { passive: true });
  strip.addEventListener('load', sync, true);       // pictures arriving change how much there is to scroll
  new ResizeObserver(sync).observe(strip);
  wrap.append(strip, prev, next);
  return wrap;
}

export async function openHistory(keep) {
  $('hist').hidden = false;
  const y = $('hist').scrollTop;
  const body = $('histBody');
  const mode = localStorage.getItem('hmode') === 'days' ? 'days' : 'models';
  for (const b of $('htabs').children) b.setAttribute('aria-selected', String(b.dataset.mode === mode));
  $('hq').hidden = mode === 'days';
  if (mode === 'days') {
    if (body.dataset.mode !== 'days') body.innerHTML = '';
    body.dataset.mode = 'days';
    await renderDays(body);
    if (keep) $('hist').scrollTop = y;
    return;
  }
  if (body.dataset.mode === 'days') body.innerHTML = '';
  body.dataset.mode = 'models';
  if (!state.queueData) { body.innerHTML = ''; body.append(skeletonRows(3)); }
  const data = await loadQueue();
  if (location.hash !== '#h') return;
  const all = data.items
    .filter((i) => i.status === 'printed')
    .sort((a, b) => printedAt(b).localeCompare(printedAt(a)));
  const words = $('hq').value.toLowerCase().split(/\s+/).filter(Boolean);
  const list = words.length
    ? all.filter((it) => {
      const t = `${it.title} ${it.path} ${(it.log || []).map((l) => l.note || '').join(' ')} ${(it.colours || []).map((c) => c.colour).join(' ')}`.toLowerCase();
      return words.every((w) => t.includes(w));
    })
    : all;

  body.innerHTML = '';
  if (!list.length) {
    body.append(emptyState({
      icon: 'check',
      title: all.length ? 'No matching prints' : 'Nothing printed yet',
      text: all.length
        ? 'Try a shorter search or clear the search box to see every finished print.'
        : 'Finished prints show up here automatically with their camera photos.',
      actionLabel: all.length ? 'Clear search' : undefined,
      onAction: all.length ? () => { $('hq').value = ''; openHistory(); } : undefined,
    }));
    return;
  }

  for (const it of list) {
    const c = document.createElement('div');
    c.className = 'hcard';
    const pics = document.createElement('div');
    pics.className = 'hpics';

    const m = document.createElement('a');
    m.href = '#q/' + it.id;
    m.className = 'hmodel';
    const mi = document.createElement('img');
    mi.loading = 'lazy';
    mi.alt = it.title;
    mi.src = thumbUrl(it.path, it.v);
    mi.onerror = () => mi.remove();
    const tag = document.createElement('span');
    tag.textContent = '3D model';
    m.append(mi, tag);
    pics.append(m);

    const photos = (it.log || []).filter((l) => l.photo);
    const set = logPhotos(it);
    for (const l of photos) {
      const im = document.createElement('img');
      im.loading = 'lazy';
      im.src = '/photo/' + l.photo;
      im.alt = l.note || 'Photo of the print';
      im.onclick = () => openPhoto('/photo/' + l.photo, set);
      pics.append(im);
    }

    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'hadd';
    add.append(svgIcon('camera', 20));
    const lbl = document.createElement('span');
    lbl.textContent = photos.length ? 'Add photo' : 'Add a photo';
    add.append(lbl);
    add.onclick = () => addPhoto(it);
    pics.append(add);

    const t = document.createElement('a');
    t.href = '#q/' + it.id;
    t.className = 'htitle';
    t.textContent = it.title;
    const sub = document.createElement('small');
    sub.textContent = [
      printedAt(it).slice(0, 10),
      photos.length > 1 ? `${photos.length} photos` : '',
      qDescribe(it),
      (it.colours || []).map((x) => x.colour).filter(Boolean).join(', '),
      it.estimate && it.estimate.grams ? fmtEst(it.estimate) : '',
    ].filter(Boolean).join(' · ');

    c.append(stripNav(pics), t, sub);
    if (it.source) {
      const o = document.createElement('a');
      o.className = 'qfolder';
      o.href = srcHash(it.source);
      o.title = 'Show where the original is in the library: ' + it.source;
      o.append(svgIcon('folder', 13));
      o.append(document.createTextNode('Original model: ' + baseName(it.source)));
      c.append(o);
    }
    for (const l of (it.log || [])) {
      if (l.note && !/^(Sent to the printer|U1 finished it|Claude: sliced|Print again)/.test(l.note)) {
        const n = document.createElement('div');
        n.className = 'hnote';
        n.textContent = l.note;
        c.append(n);
      }
    }

    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'mini';
    again.append(svgIcon('refresh', 14));
    again.append(document.createTextNode('Print again'));
    again.onclick = async () => {
      try {
        const n = await qpost('/api/queue/' + it.id + '/reprint');
        toast(n.status === 'uploaded'
          ? 'Queued again. The job is still on the printer, so you can start it there.'
          : 'Queued again. Open the queue and tap Send to printer.', 4500);
      } catch (e) { toast(e.message, 5000); }
    };
    c.append(again);
    body.append(c);
  }
  if (keep) $('hist').scrollTop = y;
}

// ================================================================== Collections
// A collection can sit inside another (parent), and a smart collection fills itself from a rule (the library
// toolbar's filters); the server sends its models and a count for each. The page shows one level at a time:
// #c is the top level, #c/<id> one collection with its own collections above its models, breadcrumbs back up.
const collList = () => (state.collData && state.collData.collections) || [];
export const isSmart = (c) => !!(c && c.smart && typeof c.smart === 'object');
const collById = (id) => collList().find((c) => c.id === id);
const upOf = (c) => (c && c.parent && c.parent !== c.id && collById(c.parent) ? c.parent : null);
const kidsOf = (id) => collList().filter((c) => upOf(c) === id);
const collCount = (c) => (typeof c.count === 'number' ? c.count : (c.items || []).length);
const collHash = (id) => (id ? '#c/' + enc(id) : '#c');
const collIcon = (c) => (c.id === 'fav' ? 'star' : isSmart(c) ? 'smart' : 'folder');

// The top level down to c.
function chainOf(c) {
  const out = [];
  const seen = new Set();
  while (c && !seen.has(c.id)) { seen.add(c.id); out.unshift(c); c = collById(upOf(c)); }
  return out;
}

// Every collection in tree order, with its depth (for the pickers).
function treeList() {
  const out = [];
  const seen = new Set();
  const walk = (id, depth) => {
    for (const c of kidsOf(id)) {
      if (seen.has(c.id)) continue;
      seen.add(c.id);
      out.push({ c, depth });
      walk(c.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

function underOf(c) {         // c and everything inside it
  const out = new Set([c.id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const x of collList()) if (!out.has(x.id) && out.has(upOf(x))) { out.add(x.id); grew = true; }
  }
  return out;
}

// What the collections inside c hold, all levels down (a model in two of them counts twice).
function insideCount(c) {
  let n = 0;
  for (const id of underOf(c)) if (id !== c.id) n += collCount(collById(id));
  return n;
}
const modelsText = (n) => `${n} model${n === 1 ? '' : 's'}`;

const PRINTED_RULE = { printed: 'printed', never: 'never printed', failed: 'failed' };
// "tag: dragon · never printed"
export function ruleText(r) {
  const out = [];
  if (r.tags && r.tags.length) out.push((r.tags.length > 1 ? 'tags: ' : 'tag: ') + r.tags.join(', '));
  if (r.formats && r.formats.length) out.push('format: ' + r.formats.map((f) => f.toUpperCase()).join(', '));
  if (r.path) out.push('folder: ' + r.path);
  if (r.source) out.push('in: ' + r.source);
  if (PRINTED_RULE[r.printed]) out.push(PRINTED_RULE[r.printed]);
  if (r.q) out.push(`“${r.q}”`);
  return out.join(' · ');
}
export const hasRule = (r) => !!r && !!ruleText(r);

// "Also add to a collection" pickers (filing sheet, Setup's rules): every collection a file can be added to, in
// tree order, hidden ones too (a rule that names one must not lose it on Save). Smart ones fill themselves and
// are left out. Read again after half a minute, so a collection made meanwhile shows up.
let pickList = null;
let pickAt = 0;
function pickColls() {
  if (!pickList || Date.now() - pickAt > 30000) {
    pickAt = Date.now();
    pickList = fetch('/api/collections?hidden=1').then((r) => (r.ok ? r.json() : { collections: [] })).then((d) => {
      const all = d.collections || [];
      const ids = new Set(all.map((c) => c.id));
      const up = (c) => (c.parent && c.parent !== c.id && ids.has(c.parent) ? c.parent : null);
      const out = [];
      const seen = new Set();
      const walk = (id, depth) => {
        for (const c of all) {
          if (up(c) !== id || seen.has(c.id)) continue;
          seen.add(c.id);
          if (!isSmart(c)) out.push({ id: c.id, name: c.name || 'Untitled', depth });
          walk(c.id, depth + 1);
        }
      };
      walk(null, 0);
      return out;
    }).catch(() => { pickList = null; return []; });
  }
  return pickList;
}

// A <select> of those collections with "No collection" first. It fills in a moment and stays hidden when there
// are none; until then .picked() answers `value`. A collection that is gone (deleted, or smart now) shows as none.
export function collSelect(value, { label = 'Also add to a collection', onChange } = {}) {
  const s = document.createElement('select');
  s.className = 'upplace upcoll';
  s.setAttribute('aria-label', label);
  s.title = label;
  s.append(new Option('No collection', ''));
  s.hidden = true;
  let ready = false;
  pickColls().then((list) => {
    for (const c of list) s.append(new Option(' '.repeat(c.depth) + c.name, c.id));
    s.value = list.some((c) => c.id === value) ? value : '';
    s.hidden = !list.length;
    ready = true;
    if (s.onready) s.onready(list.length);
  });
  s.picked = () => (ready ? s.value : value || '');
  s.pickedName = () => (ready && s.value ? s.selectedOptions[0].textContent.trim() : '');
  if (onChange) s.onchange = () => onChange(s.value);
  return s;
}

export function inAnyColl(path) {
  return collList().some((c) => !isSmart(c) && c.items.includes(path));
}

export async function updateStar(activeModelPath) {
  if (!state.collData) await loadColl();
  const on = !!(activeModelPath && inAnyColl(activeModelPath));
  $('tStar').innerHTML = on ? '&#9733;' : '&#9734;';
  $('tStar').classList.toggle('on', on);
  $('tStar').setAttribute('aria-pressed', String(on));
}

// Add to collection: every collection a model can be added to (smart ones fill themselves and are left out).
export async function openSaveTo(modelPath, onChanged) {
  if (!modelPath) return;
  await loadColl();
  $('saveTo').hidden = false;
  const body = $('saveBody');
  body.innerHTML = '';

  const listWrap = document.createElement('div');
  listWrap.className = 'save-list';
  for (const { c, depth } of treeList()) {
    if (isSmart(c)) continue;
    const r = document.createElement('label');
    r.className = 'crow2';
    if (depth) r.style.paddingLeft = `${14 + depth * 22}px`;
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = c.items.includes(modelPath);
    cb.onchange = async () => {
      try {
        state.collData = await qpost('/api/collections/' + c.id, cb.checked ? { add: modelPath } : { remove: modelPath });
        const now = (state.collData.collections || []).find((x) => x.id === c.id);
        n.textContent = now ? now.items.length : Math.max(0, Number(n.textContent) + (cb.checked ? 1 : -1));
        onChanged();
      } catch (e) {
        cb.checked = !cb.checked;
        toast('Could not update collection: ' + e.message, 5000);
      }
    };
    const t = document.createElement('span');
    t.textContent = c.name;
    const n = document.createElement('small');
    n.textContent = c.items.length;
    r.append(cb, t, n);
    listWrap.append(r);
  }
  body.append(listWrap);

  const f = document.createElement('form');
  f.className = 'newcoll';
  const inp = document.createElement('input');
  inp.type = 'text';
  inp.placeholder = 'New collection, e.g. Knights army';
  inp.id = 'newCollName';
  inp.setAttribute('aria-label', 'New collection name');
  const b = document.createElement('button');
  b.type = 'submit';
  b.className = 'mini sendb';
  b.textContent = 'Add';
  f.append(inp, b);
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (!inp.value.trim()) return;
    b.disabled = true;
    try {
      state.collData = await qpost('/api/collections', { name: inp.value.trim() });
      const nc = state.collData.collections[state.collData.collections.length - 1];
      state.collData = await qpost('/api/collections/' + nc.id, { add: modelPath });
      onChanged();
      openSaveTo(modelPath, onChanged);
    } catch (er) {
      toast('Could not create collection: ' + er.message, 5000);
      b.disabled = false;
    }
  };
  body.append(f);
}

// ------------------------------------------------------------------ Asking for a name, a place, a rule
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function checkRow(text, on) {
  const l = el('label', 'dchk');
  const cb = el('input');
  cb.type = 'checkbox';
  cb.checked = on;
  l.append(cb, el('span', '', text));
  return { node: l, cb };
}

// The rule's fields: tags, printed, format, folder and words (the library toolbar's filters).
function ruleForm(r) {
  const box = el('div', 'rform');
  const field = (label, input) => {
    const l = el('label', 'rfield');
    l.append(el('span', '', label), input);
    box.append(l);
    return input;
  };
  const text = (v, ph) => Object.assign(el('input'), { type: 'text', value: v || '', placeholder: ph, autocomplete: 'off' });
  const tags = field('Tags', text((r.tags || []).join(', '), 'e.g. dragon, terrain'));
  const printed = field('Printed', el('select'));
  for (const [k, t] of [['any', 'Any'], ['printed', 'Printed'], ['never', 'Never printed'], ['failed', 'Failed']]) {
    printed.append(Object.assign(el('option', '', t), { value: k }));
  }
  printed.value = r.printed || 'any';
  const fmts = el('div', 'rfmts');
  fmts.setAttribute('role', 'group');
  fmts.setAttribute('aria-label', 'Format');
  for (const f of ['stl', '3mf', 'obj', 'amf', 'gcode']) {
    const { node, cb } = checkRow(f.toUpperCase(), (r.formats || []).includes(f));
    cb.value = f;
    fmts.append(node);
  }
  const fl = el('div', 'rfield');
  fl.append(el('span', '', 'Format'), fmts);
  box.append(fl);
  const path = field('Folder', text(r.path, 'everywhere'));
  const source = r.source ? field('Library folder', text(r.source, '')) : null;
  const q = field('Words', text(r.q, 'words in the name'));
  return {
    node: box,
    read: () => ({
      tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean),
      formats: [...fmts.querySelectorAll('input:checked')].map((x) => x.value),
      path: path.value.trim().replace(/^\/+|\/+$/g, ''),
      source: source ? source.value.trim() : '',
      printed: printed.value,
      q: q.value.trim(),
    }),
  };
}

async function reloadColl() {
  const y = $('coll').scrollTop;
  await openCollections();
  $('coll').scrollTop = y;
}

async function newColl(here) {
  const inside = here && !isSmart(here) ? checkRow(`Inside “${here.name}”`, true) : null;
  const got = await dialog({
    title: 'New collection',
    input: true,
    placeholder: 'e.g. Terrain',
    ok: 'Create',
    body: inside && inside.node,
    read: (name) => ({ name, parent: inside && inside.cb.checked ? here.id : null }),
  });
  if (!got) return;
  try {
    await qpost('/api/collections', got.parent ? got : { name: got.name });
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

// Move into…: the top level or any collection that would not put c inside itself.
export async function moveColl(id) {
  await loadColl();
  const c = collById(id);
  if (!c || c.id === 'fav') return;
  const skip = underOf(c);
  const now = upOf(c) || '';
  const list = el('div', 'mvlist');
  list.setAttribute('role', 'radiogroup');
  list.setAttribute('aria-label', 'Move into');
  const opt = (value, name, depth, icon) => {
    const l = el('label', 'mvrow');
    if (depth) l.style.paddingLeft = `${12 + depth * 20}px`;
    const r = el('input');
    r.type = 'radio';
    r.name = 'mvto';
    r.value = value;
    r.checked = value === now;
    l.append(r, svgIcon(icon, 16), el('span', '', name));
    if (value === now) l.append(el('small', '', 'now'));
    list.append(l);
  };
  opt('', 'Top level', 0, 'up');
  for (const { c: x, depth } of treeList()) if (!skip.has(x.id)) opt(x.id, x.name, depth + 1, collIcon(x));
  const to = await dialog({
    title: `Move “${c.name}” into…`,
    body: list,
    ok: 'Move',
    read: () => { const r = list.querySelector('input:checked'); return { to: r ? r.value : now }; },
  });
  if (!to || to.to === now) return;
  try {
    await qpost('/api/collections/' + c.id, { parent: to.to || null });
    const where = to.to ? collById(to.to).name : 'the top level';
    toast(`Moved “${c.name}” into ${where}`);
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

async function editRule(c) {
  const form = ruleForm(c.smart);
  const r = await dialog({ title: `Rule for “${c.name}”`, body: form.node, ok: 'Save', read: () => form.read() });
  if (!r) return;
  try {
    await qpost('/api/collections/' + c.id, { smart: r });
    reloadColl();
  } catch (er) { toast(er.message, 5000); }
}

// A first name from the rule: "Dragon, never printed".
function smartName(r) {
  const first = (r.tags && r.tags[0]) || r.q || (r.path && baseName(r.path)) || (r.formats && r.formats[0] && r.formats[0].toUpperCase()) || '';
  const head = first ? first[0].toUpperCase() + first.slice(1) : 'Models';
  return PRINTED_RULE[r.printed] ? `${head}, ${PRINTED_RULE[r.printed]}` : head;
}

// Save as smart collection (library toolbar): the filters in use, to check and name.
export async function saveSmart(rule) {
  const form = ruleForm(rule);
  const got = await dialog({
    title: 'Save as smart collection',
    text: 'It fills itself from this rule, also with models added later.',
    input: true,
    value: smartName(rule),
    placeholder: 'Name',
    ok: 'Save',
    body: form.node,
    read: (name) => ({ name, smart: form.read() }),
  });
  if (!got) return;
  try {
    state.collData = await qpost('/api/collections', got);
    const nc = state.collData.collections[state.collData.collections.length - 1];
    toastAction(`Saved “${nc.name}”`, 'Open', () => { location.hash = collHash(nc.id); });
    // Once it is open the toast has done its job; it would only sit over the name.
    const t = $('toast');
    const said = t.textContent;
    const off = () => {
      if (t.hidden || t.textContent !== said) { window.removeEventListener('hashchange', off); return; }
      if (location.hash !== collHash(nc.id)) return;
      t.hidden = true;
      window.removeEventListener('hashchange', off);
    };
    window.addEventListener('hashchange', off);
  } catch (er) { toast(er.message, 5000); }
}

// ------------------------------------------------------------------ The page
let collSeq = 0;
let collHere = null;
// The sheet's back arrow: up one level, then out.
export const collBack = () => (collHere ? collHash(upOf(collHere)) : null);

function collCrumbs(here) {
  const nav = $('ccrumbs');
  nav.innerHTML = '';
  const chain = here ? chainOf(here) : [];
  const add = (label, href, last) => {
    if (nav.childNodes.length) { const s = el('span', 'sep', '›'); s.setAttribute('aria-hidden', 'true'); nav.append(s); }
    const a = el(last ? 'span' : 'a', last ? 'cur' : '', label);
    if (last) a.setAttribute('aria-current', 'page');
    else a.href = href;
    nav.append(a);
  };
  add('Collections', '#c', !chain.length);
  chain.forEach((c, i) => add(c.name, collHash(c.id), i === chain.length - 1));
  requestAnimationFrame(() => { nav.scrollLeft = nav.scrollWidth; });
}

function collRow(c) {
  const a = el('a', 'crow');
  a.href = collHash(c.id);
  a.dataset.coll = c.id;
  a.dataset.name = c.name;
  if (c.hidden) { a.dataset.hidden = '1'; a.classList.add('hid'); }
  const ic = el('span', 'cico' + (isSmart(c) ? ' smart' : c.id === 'fav' ? ' fav' : ''));
  ic.append(svgIcon(collIcon(c), 18));
  const txt = el('span', 'ctxt');
  txt.append(el('span', 'cname', c.name));
  const kids = kidsOf(c.id).length;
  const sub = [isSmart(c) ? ruleText(c.smart) : '', kids ? `${kids} collection${kids > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ');
  if (sub) txt.append(el('small', '', sub));
  const inside = insideCount(c);
  const n = el('span', 'ccount', inside ? `${collCount(c)} · ${inside} inside` : String(collCount(c)));
  n.title = modelsText(collCount(c)) + (inside ? `, ${inside} more in the collections inside` : '');
  a.append(ic, txt, n, svgIcon('chevRight', 16));
  return a;
}

function mini(text, onClick, cls = '') {
  const b = el('button', 'mini ' + cls, text);
  b.type = 'button';
  b.onclick = onClick;
  return b;
}

function collHead(c, body) {
  const h = el('div', 'chead2');
  const top = el('h2', 'chead');
  top.dataset.coll = c.id;
  top.dataset.name = c.name;
  if (c.hidden) { top.dataset.hidden = '1'; top.classList.add('hid'); }
  top.tabIndex = 0;
  const ic = el('span', 'cico' + (isSmart(c) ? ' smart' : c.id === 'fav' ? ' fav' : ''));
  ic.append(svgIcon(collIcon(c), 20));
  const inside = insideCount(c);
  top.append(ic, el('span', 'cname', c.name), el('small', 'ccount', modelsText(collCount(c)) + (inside ? ` · ${inside} inside` : '')));
  h.append(top);
  if (isSmart(c)) {
    const r = el('p', 'crule');
    r.append(svgIcon('smart', 14), el('span', '', ruleText(c.smart) || 'No rule'), mini('Edit rule', () => editRule(c)));
    h.append(r);
  }
  const acts = el('div', 'cacts');
  if (!isSmart(c)) acts.append(mini('New collection', () => newColl(c), 'sendb'));   // nothing goes inside a smart one
  if (c.id !== 'fav') {
    acts.append(mini('Rename', async () => {
      const n = await ask({ title: 'Rename collection', value: c.name, ok: 'Rename', mustChange: true });
      if (n && n.trim()) {
        try { await qpost('/api/collections/' + c.id, { name: n }); reloadColl(); }
        catch (er) { toast(er.message, 5000); }
      }
    }));
    acts.append(mini('Move into…', () => moveColl(c.id)));
    acts.append(mini('Delete', async () => {
      const kids = kidsOf(c.id).length;
      const up = collById(upOf(c));
      const where = up ? `“${up.name}”` : 'the top level';
      if (await sure({
        title: 'Delete this collection?',
        text: `“${c.name}” is removed. ${kids ? `Its ${kids === 1 ? 'collection moves' : `${kids} collections move`} up to ${where}. ` : ''}The models stay where they are.`,
        ok: 'Delete',
        danger: true,
      })) {
        try {
          await qpost('/api/collections/' + c.id, { delete: true });
          if (location.hash === collHash(c.id)) location.hash = collHash(upOf(c));
          else reloadColl();
        } catch (er) { toast(er.message, 5000); }
      }
    }, 'danger-btn'));
  }
  h.append(acts);
  body.append(h);
}

function collModels(c, body) {
  const g = el('div', 'grid');
  const smart = isSmart(c);
  for (const p of c.items) {
    const cd = collectionCard(p) || card({
      href: viewHash(p),
      thumb: thumbUrl(p),
      name: stem(p),
      sub: projName(p),
      icon: 'model',
      path: p,
      kind: 'model',
    });
    if (!smart) {
      const x = el('button', 'cdel');
      x.type = 'button';
      x.setAttribute('aria-label', 'Remove from this collection');
      x.title = 'Remove from this collection';
      x.append(svgIcon('close', 13));
      x.onclick = async (e) => {
        e.preventDefault();
        e.stopPropagation();
        try { state.collData = await qpost('/api/collections/' + c.id, { remove: p }); }
        catch (er) { toast(er.message); return; }
        await reloadColl();
        toastAction('Removed from ' + c.name, 'Undo', async () => {
          try { await qpost('/api/collections/' + c.id, { add: p }); } catch (er) { toast(er.message); }
          openCollections();
        });
      };
      cd.append(x);
    }
    g.append(cd);
  }
  body.append(g);
  if (smart && collCount(c) > c.items.length) {
    body.append(el('p', 'cmore', `Showing the first ${c.items.length} of ${collCount(c)}. Make the rule narrower to see the rest here.`));
  }
}

// The eye in the sheet's header is the top bar's eye (that one is covered here): same setting, same toast.
function collEye() {
  const b = $('ceye');
  const on = !!state.showHidden;
  b.classList.toggle('on', on);
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.title = on ? 'Hide hidden collections again' : 'Show hidden collections';
  b.setAttribute('aria-label', b.title);
  b.onclick = () => $('eyeBtn').click();
}

export async function openCollections() {
  const m = /^#c(?:\/(.+))?$/.exec(location.hash);
  if (!m) return;
  const id = m[1] ? decodeURIComponent(m[1]) : null;
  const t = ++collSeq;
  $('coll').hidden = false;
  collEye();
  const body = $('collBody');
  body.innerHTML = '';
  body.append(skeletonGrid(6));
  await loadColl();
  if (t !== collSeq || !/^#c(\/|$)/.test(location.hash)) return;
  body.innerHTML = '';

  if (state.collData.error) {
    collHere = null;
    collCrumbs(null);
    body.append(errorState('Could not load collections right now.', () => openCollections()));
    return;
  }

  const here = id ? collById(id) : null;
  collHere = here;
  collCrumbs(here);
  if (id && !here) {
    body.append(emptyState({
      icon: 'star',
      title: 'This collection is not here',
      text: 'It was deleted, or it is hidden (the eye at the top right shows hidden ones).',
      actionLabel: 'All collections',
      onAction: () => { location.hash = '#c'; },
    }));
    return;
  }

  if (here) collHead(here, body);
  else {
    const acts = el('div', 'cacts top');
    acts.append(mini('New collection', () => newColl(null), 'sendb'));
    body.append(acts);
  }

  const kids = kidsOf(here ? here.id : null);
  if (kids.length) {
    const list = el('div', 'clist');
    list.setAttribute('aria-label', here ? `Collections in ${here.name}` : 'Collections');
    for (const k of kids) list.append(collRow(k));
    body.append(list);
  }
  if (!here) {
    if (!collList().some(isSmart)) {
      body.append(el('p', 'chint', 'Tip: filter the library (tags, printed, format…) and pick “Save as smart collection” in Filters. It keeps itself up to date.'));
    }
    return;
  }

  if (here.items.length) collModels(here, body);
  else if (isSmart(here)) {
    body.append(emptyState({
      icon: 'star',
      title: 'Nothing matches this rule yet',
      text: 'Models that match show up here as soon as they are in the library.',
      actionLabel: 'Edit rule',
      onAction: () => editRule(here),
    }));
  } else if (!kids.length) {
    body.append(emptyState({
      icon: 'star',
      title: `${here.name} is empty`,
      text: 'Open any model and tap the star button to save it here.',
    }));
  }
  applyBadges(body);
}

// ================================================================== Printer & Live Camera (read-only)
let printerT = 0;
let lastAv = 0;
let lastQv = 0;

export async function pollPrinter() {
  clearTimeout(printerT);
  if (!hasPrinter()) return;
  if (!document.hidden) {
    try { state.printerData = await (await fetch('/api/printer')).json(); }
    catch { state.printerData = null; }
    renderStrip();
    if (!$('printer').hidden) renderPrinter();
    if (state.printerData && state.printerData.av) {
      if (!lastAv) lastAv = state.printerData.av;
      else if (state.printerData.av !== lastAv && $('toast').hidden) {
        toastAction('The site was updated.', 'Reload', () => location.reload(), 3600000);
      }
    }
    qBadge();
    if (!$('queue').hidden) {
      if (nowPrintingId() !== (hooks.openQueue.nowId || '')) hooks.openQueue();
      else hooks.nowTick();
    }
    if (state.printerData && state.printerData.qv && state.printerData.qv !== lastQv) {
      const first = !lastQv;
      lastQv = state.printerData.qv;
      if (!first) {
        if (!$('queue').hidden && !isTyping()) hooks.openQueue();
        else loadQueue();
      }
    }
    const pf = busyPrinter(state.printerData) ? baseName(state.printerData.file || '') : '';
    if (pf !== badgeState.pf) {
      badgeState.pf = pf;
      applyBadges($('list'));
    }
  }
  printerT = setTimeout(pollPrinter, $('printer').hidden ? 20000 : 10000);
}

export function renderStrip() {
  const d = state.printerData;
  const s = $('pstrip');
  const isBusy = busyPrinter(d);
  s.hidden = !isBusy;

  const dot = $('pdot');
  if (dot) {
    dot.hidden = !isBusy;
    dot.classList.toggle('paused', !!(d && d.state === 'paused'));
  }

  if (!isBusy) return;
  const t = stripText(d);
  $('pstripTitle').textContent = t.title;
  $('pstripSub').textContent = t.sub;
  $('pstripBar').style.width = ((d.progress || 0) * 100) + '%';
  $('pstripCam').src = '/api/printer/cam?t=' + Math.floor(Date.now() / 20000);
  s.classList.toggle('paused', d.state === 'paused');
}

async function loadPrinterHist() {
  try { state.printerHist = await (await fetch('/api/printer/history')).json(); }
  catch { /* keep last */ }
  if (!$('printer').hidden) renderPrinter();
}

export function openPrinter() {
  $('printer').hidden = false;
  renderPrinter();
  pollPrinter();
  loadPrinterHist();
}

const cam = { box: null, img: null, note: null, live: null, url: '', busy: false, fails: 0, last: 0, size: 0 };

function camBox() {
  if (!cam.box) {
    cam.box = document.createElement('div');
    cam.box.className = 'pcamwrap';
    cam.img = document.createElement('img');
    cam.img.className = 'pcam';
    cam.img.alt = 'Printer camera';
    cam.img.hidden = true;
    cam.note = document.createElement('div');
    cam.note.className = 'empty';
    cam.note.textContent = 'Loading the camera…';
    cam.live = document.createElement('span');
    cam.live.className = 'pcamlive';
    cam.live.hidden = true;
    cam.box.append(cam.img, cam.note, cam.live);
    setInterval(camTick, 1500);
    document.addEventListener('visibilitychange', camTick);
  }
  camTick();
  return cam.box;
}

async function camTick() {
  if (cam.busy || $('printer').hidden || document.hidden || !cam.box || !cam.box.isConnected) return;
  cam.busy = true;
  try {
    const r = await fetch('/api/printer/cam?t=' + Date.now(), { cache: 'no-store' });
    if (!r.ok) throw new Error('no frame');
    const blob = await r.blob();
    if (blob.size !== cam.size) { cam.size = blob.size; cam.last = Date.now(); }
    const url = URL.createObjectURL(blob);
    const probe = new Image();
    probe.src = url;
    try { await probe.decode(); } catch (e) { URL.revokeObjectURL(url); throw e; }
    const old = cam.url;
    cam.url = url;
    cam.img.src = url;
    cam.img.hidden = false;
    cam.note.hidden = true;
    if (old) setTimeout(() => URL.revokeObjectURL(old), 1000);
    cam.fails = 0;
  } catch {
    cam.fails++;
    if (cam.fails > 3 && !cam.url) {
      cam.note.textContent = 'No camera picture right now.';
      cam.note.hidden = false;
    }
  }
  cam.live.hidden = !cam.url;
  const stale = Date.now() - cam.last > 8000;
  cam.live.textContent = stale ? 'not updating' : 'live';
  cam.live.classList.toggle('stale', stale);
  cam.busy = false;
}

function printLog() {
  const box = document.createElement('div');
  box.className = 'plog';
  const h = document.createElement('h2');
  h.textContent = 'Print log';
  box.append(h);
  const jobs = (state.printerHist && state.printerHist.jobs) || [];
  if (!jobs.length) {
    box.append(state.printerHist
      ? emptyState({ icon: 'queue', title: 'No recent jobs', text: 'Completed and cancelled prints from the printer appear here.' })
      : skeletonRows(4));
    return box;
  }
  const WORD = {
    completed: 'Done',
    cancelled: 'Cancelled',
    error: 'Failed',
    in_progress: 'Printing',
    klippy_shutdown: 'Stopped',
    interrupted: 'Stopped',
  };
  const list = document.createElement('div');
  list.className = 'plog-list';
  for (const j of jobs) {
    const row = document.createElement(j.queue_id ? 'a' : 'div');
    row.className = 'prow st-' + j.status;
    if (j.queue_id) row.href = '#q/' + j.queue_id;
    const dot = document.createElement('span');
    dot.className = 'pstatus-dot';
    const txt = document.createElement('div');
    txt.className = 'prow-txt';
    const d = new Date(j.start * 1000);
    const when = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
      + ' ' + d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
    const b = document.createElement('b');
    b.textContent = j.title || stem(j.file).replace(/_+/g, ' ');
    const sm = document.createElement('small');
    sm.textContent = [when, WORD[j.status] || j.status, j.seconds ? fmtMin(j.seconds / 60) : '', j.filament_m ? j.filament_m + ' m' : '']
      .filter(Boolean).join(' · ');
    txt.append(b, sm);
    row.append(dot, txt);
    if (j.queue_id) row.append(svgIcon('chevRight', 16));
    list.append(row);
  }
  box.append(list);
  return box;
}

export function renderPrinter() {
  const d = state.printerData || {};
  const body = $('printerBody');
  body.innerHTML = '';

  const grid = document.createElement('div');
  grid.className = 'printer-grid';

  const left = document.createElement('div');
  left.className = 'printer-left';
  left.append(camBox());

  const info = document.createElement('div');
  info.className = 'pinfo';
  if (busyPrinter(d)) {
    const t = stripText(d);
    info.innerHTML = `<b></b><small></small><div class="pbar"><i style="width:${(d.progress || 0) * 100}%"></i></div><small></small>`;
    info.children[0].textContent = t.title;
    info.children[1].textContent = t.sub;
    info.children[3].textContent = `File ${d.file || '?'} · running ${fmtMin((d.elapsed || 0) / 60)}${d.filament_m ? ` · ${d.filament_m} m filament so far` : ''}`;
    if (d.queue_id) {
      const link = (href, text) => {
        const a = document.createElement('a');
        a.href = href;
        a.className = 'mini';
        a.textContent = text;
        return a;
      };
      const links = [link('#q/' + d.queue_id, 'Open the model ›'), link('#queue', 'See it in the queue ›')];
      const it = state.queueData && state.queueData.items.find((x) => x.id === d.queue_id);
      if (it) info.append(printPhotos(it, { links }));       // photos so far and Add photos, right under the camera
      else { const acts = document.createElement('div'); acts.className = 'qnowacts'; acts.append(...links); info.append(acts); }
    }
  } else {
    const b = document.createElement('b');
    const sm = document.createElement('small');
    if (d.state === 'offline' || !d.state) {
      b.textContent = 'Printer not reachable';
      sm.textContent = 'The printer may be switched off or offline.';
    } else if (d.state === 'standby' || d.state === 'complete') {
      b.textContent = 'Idle · Ready to print';
      sm.textContent = 'No job is running on the printer right now.';
    } else {
      b.textContent = `Status: ${d.state}`;
      sm.textContent = 'Checking again automatically.';
    }
    info.append(b, sm);
  }
  left.append(info);

  const p = document.createElement('p');
  p.className = 'fnote';
  p.textContent = 'This page only shows the printer. It never starts, pauses or stops a print.';
  left.append(p);

  grid.append(left, printLog());
  body.append(grid);
}

// ================================================================== Catalog of a read-only library
// The filters' labels, orders and the folder-to-group map come with the settings (cfg.catalog), from the
// install's catalog definition.
const kMeta = () => cfg.catalog || {};
const kLast = (g) => (kMeta().last || []).includes(g);
const hasSubLib = () => !!(cfg.catalog && cfg.catalog.path);
const rowPath = (r) => (isCatId(r[0]) ? ((r._s && r._s.folder) || (r._members && r._members[0]) || '') : r[0]);
const inRuledLib = (r) => hasSubLib() && inCatLib(rowPath(r));
const rowCategory = (r) => {
  const p = rowPath(r);
  if (!p || !p.includes('/')) return 'Other';
  return p.split('/')[0];
};

let kState = { s: '', f: '', g: '', u: '', q: '', x: '', c: '' };
let kShown = 0;
let kList = [];
let kObs = null;
let kHash = null;
let kSaved = null;

export function saveCatalogScroll() {
  if (!$('kcat').hidden && typeof kHash === 'string') {
    kSaved = { hash: kHash, shown: kShown, top: $('kcat').scrollTop };
  }
}

export async function openCatalog(params) {
  $('kcat').hidden = false;
  kHash = location.hash;
  const f = params.get('f') || '';
  const g = params.get('g') || '';
  const u = params.get('u') || '';
  const q = params.get('q') || '';
  const x = params.get('x') || '';
  const c = params.get('c') || '';
  const rawS = params.get('s') || '';
  const s = rawS || (hasSubLib() && (f || g || u || x) ? 'lib' : '');
  kState = { s, f, g, u, q, x, c };
  $('kq').value = kState.q;
  if (!cfg.catalog && !state.catalogCount) {      // no rules and no catalog yet: offer the starter instead of leaving
    $('kScope').hidden = true;
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').hidden = true;
    $('kTitle').textContent = 'Catalogs';
    $('kcount').textContent = '';
    $('kBody').innerHTML = '';
    const guide = document.createElement('code');
    guide.textContent = 'docs/catalog.example.json';
    const es = emptyState({
      icon: 'shield',
      title: 'No catalogs yet',
      text: 'A catalog is one card for a model made of several files: every pack with two or more 3D files is one, and a folder or a selection of files can become one. Catalog rules add filters by group: the starter makes groups from your first folder level and subgroups from the second; you can edit them afterwards. Nothing in your library is moved or renamed.',
      actionLabel: 'Suggest catalog rules from my folders',
      onAction: async () => { if (await suggestCatalog()) openCatalog(params); },
    });
    const more = document.createElement('p');
    more.className = 'snote';
    more.append('Prefer to write them yourself? The Spooldog README explains how, with an example in ', guide, '.');
    es.append(more);
    $('kBody').append(es);
    libraryHasFolders().then((ok) => {
      if (ok) return;
      const b = es.querySelector('button');
      if (b) b.replaceWith(Object.assign(document.createElement('p'), { className: 'snote', textContent: 'Add a folder of models first.' }));
    });
    return;
  }
  if (!state.catRows) {
    $('kBody').innerHTML = '';
    $('kBody').append(skeletonGrid(12));
  }
  if (!(await loadCatalog(true))) {
    $('kBody').innerHTML = '';
    $('kBody').append(emptyState({
      icon: 'shield',
      title: 'Indexing the library…',
      text: 'First start takes about a minute. This page refreshes automatically when ready.',
    }));
    setTimeout(() => { if (!$('kcat').hidden && !state.catRows) openCatalog(params); }, 5000);
    return;
  }
  renderCatalog();
  if (kSaved && kSaved.hash === location.hash) {
    while (kShown < kSaved.shown && kShown < kList.length) kMore();
    $('kcat').scrollTop = kSaved.top;
  }
  kSaved = null;
}

export function kSet(patch) {
  Object.assign(kState, patch);
  const ps = new URLSearchParams(Object.entries(kState).filter(([, v]) => v));
  history.replaceState(null, '', '#k' + (ps.toString() ? '?' + ps : ''));
  kHash = location.hash;
  renderCatalog();
  $('kcat').scrollTo(0, 0);
}

// With a mouse the chip rows wrap (css/08-collections-catalog.css). A row that would take more than three lines shows two and a
// "+N more" chip; "Fewer" folds it again. A row whose chosen chip would be folded away stays open.
const KMOUSE = matchMedia('(hover: hover) and (pointer: fine)');
const kOpen = new Set();
function kFold(box) {
  if (!box) return;
  box.querySelector(':scope > .kmore')?.remove();
  const items = [...box.children].filter((x) => !x.classList.contains('klbl'));
  for (const x of items) x.hidden = false;
  if (box.hidden || !KMOUSE.matches || items.length < 8) return;
  const lineOf = () => {     // line number of each shown item, in order (items on one line differ by a few px)
    let n = -1, top = -1e9;
    return (x) => { if (x.offsetTop > top + 8) { n++; top = x.offsetTop; } return n; };
  };
  const at = lineOf();
  const line = items.map(at);
  if (line[line.length - 1] < 3) return;
  const chosen = items.findIndex((x) => x.matches('.on') || x.querySelector('.on'));
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'kchip kmore';
  if (line[chosen] > 1 && !kOpen.has(box.id)) return;
  if (kOpen.has(box.id)) {
    more.textContent = 'Fewer';
    more.onclick = () => { kOpen.delete(box.id); kFold(box); };
    box.append(more);
    return;
  }
  more.onclick = () => { kOpen.add(box.id); kFold(box); };
  let shown = line.filter((l) => l <= 1).length;
  items.forEach((x, i) => { x.hidden = i >= shown; });
  box.append(more);
  const fits = () => { const a = lineOf(); let l = 0; for (const x of [...items.slice(0, shown), more]) l = a(x); return l <= 1; };
  do {
    more.textContent = `+${items.length - shown} more`;
    if (fits() || shown <= 1) break;
    items[--shown].hidden = true;
  } while (true);
}
addEventListener('resize', () => {
  clearTimeout(kFold.t);
  kFold.t = setTimeout(() => ['kScope', 'kFac', 'kGrp', 'kUnit'].forEach((id) => kFold($(id))), 150);
});

function kChips(box, label, counts, cur, key, order) {
  box.innerHTML = '';
  const add = (text, val, n) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'kchip' + (cur === val ? ' on' : '');
    b.textContent = text;
    if (n !== undefined) {
      const s = document.createElement('small');
      s.textContent = n;
      b.append(s);
    }
    b.onclick = () => kSet({
      [key]: cur === val ? '' : val,
      ...(key === 'f' ? { g: '', u: '' } : {}),
      ...(key === 'g' ? { u: '' } : {}),
    });
    box.append(b);
  };
  const l = document.createElement('span');
  l.className = 'klbl';
  l.textContent = label;
  box.append(l);
  add('All', '');
  const keys = [...counts.keys()];
  keys.sort(order || ((a, b) => counts.get(b) - counts.get(a)));
  for (const k of keys) add(k, k, counts.get(k));
}

function renderScopeBar(allByQ, subLib) {
  const box = $('kScope');
  box.innerHTML = '';
  const items = [];
  if (subLib) {
    const libN = allByQ.filter(inRuledLib).length;
    items.push({ id: 'lib', label: cfg.catalog.label || 'Library', count: libN });
  }
  const cats = new Map();
  for (const r of allByQ) {
    if (subLib && inRuledLib(r)) continue;
    const c = rowCategory(r);
    cats.set(c, (cats.get(c) || 0) + 1);
  }
  const catNames = [...cats.keys()].sort((a, b) => ((a === 'Other') - (b === 'Other')) || (cats.get(b) - cats.get(a)) || a.localeCompare(b));
  for (const name of catNames) items.push({ id: name, label: name, count: cats.get(name) });
  if (kState.s && !items.some((x) => x.id === kState.s)) {
    items.push({ id: kState.s, label: kState.s === 'lib' ? (cfg.catalog.label || 'Library') : kState.s, count: 0 });
  }
  const show = subLib || (!cfg.catalog && catNames.length > 1);
  box.hidden = !show;
  if (!show) return;

  const mk = (label, val, n) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'kchip' + (kState.s === val ? ' on' : '');
    b.textContent = label;
    if (n !== undefined) {
      const s = document.createElement('small');
      s.textContent = n;
      b.append(s);
    }
    b.onclick = () => kSet({ s: val, f: '', g: '', u: '', x: '', c: '' });
    box.append(b);
  };
  mk('All catalogs', '');
  for (const it of items) mk(it.label, it.id, it.count);
  kFold(box);
}

function renderCatalog() {
  const rows = state.catRows || [];
  const subLib = hasSubLib();
  const L = kMeta().labels || { group: 'Group', subgroup: 'Subgroup', type: 'Type', subgroup_in: {} };

  const words = kState.q.toLowerCase().split(/\s+/).filter(Boolean);
  // jobs made from a library model are found under their own title too ("Knight Captain")
  const alias = new Map();
  for (const it of ((state.queueData && state.queueData.items) || [])) {
    for (let p = it.source || ''; p; p = parentOf(p)) alias.set(p, `${alias.get(p) || ''} ${it.title}`.toLowerCase());
  }
  const textOf = (r) => (r._t || (r._t = `${r[1]} ${r[2]} ${r[3]} ${r[4]} ${r[5]} ${r[0]} ${r[11] || ''} ${(r._tagged || []).join(' ')}`.toLowerCase())) + (alias.get(r[0]) || '');

  const allByQ = words.length ? rows.filter((r) => words.every((w) => textOf(r).includes(w))) : rows;
  renderScopeBar(allByQ, subLib);

  const scopeLabel = kState.s === 'lib' && subLib ? (cfg.catalog.label || 'Library') : kState.s;
  $('kTitle').textContent = scopeLabel ? `Catalogs · ${scopeLabel}` : 'Catalogs';

  const libRows = subLib ? rows.filter(inRuledLib) : [];
  const otherRows = subLib ? rows.filter((r) => !inRuledLib(r)) : rows;
  const isOverview = subLib && !kState.s && !kState.q;

  if (kObs) { kObs.disconnect(); kObs = null; }

  if (isOverview) {
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').hidden = true;
    $('kReset').hidden = true;
    $('kcount').textContent = rows.length.toLocaleString();
    const body = $('kBody');
    body.innerHTML = '';

    const b = document.createElement('a');
    b.className = 'kbanner';
    b.href = '#k?s=lib';
    const ico = document.createElement('span');
    ico.className = 'kb-ico';
    ico.append(svgIcon('shield', 20));
    const txt = document.createElement('div');
    txt.className = 'kb-txt';
    const bTitle = document.createElement('b');
    bTitle.textContent = cfg.catalog.label || 'Library';
    const bSub = document.createElement('small');
    const filterWords = [L.group, L.subgroup, L.type].filter(Boolean).join(', ');
    bSub.textContent = `${libRows.length.toLocaleString()} item${libRows.length === 1 ? '' : 's'} · Browse and filter by ${filterWords}`;
    txt.append(bTitle, bSub);
    const arr = document.createElement('span');
    arr.className = 'kb-arr';
    arr.append(svgIcon('chevRight', 20));
    b.append(ico, txt, arr);
    body.append(b);

    const yourCats = otherRows.filter((r) => r[10] === 'folder' || r[10] === 'hand');
    if (yourCats.length) {
      const sec = section('Your catalogs', yourCats.map((r) => rowCard(r, [rowCategory(r), r[2]].filter(Boolean).join(' · '))));
      if (sec) body.append(sec);
    }

    const otherPacks = otherRows.filter((r) => r[10] === 'pack');
    kList = otherPacks;
    kShown = 0;
    if (otherPacks.length) {
      const h = document.createElement('h2');
      h.textContent = `Packs · ${otherPacks.length}`;
      body.append(h);
      const g = document.createElement('div');
      g.className = 'grid';
      g.id = 'kGrid';
      body.append(g);
      kMore();
      const sentinel = document.createElement('div');
      sentinel.className = 'ksentinel';
      body.append(sentinel);
      kObs = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) kMore(); }, { root: $('kcat'), rootMargin: '600px' });
      kObs.observe(sentinel);
    }

    if (!yourCats.length && !otherPacks.length) {
      const note = document.createElement('p');
      note.className = 'fnote';
      note.textContent = 'Multi-part packs in other folders, and any folder or selection of files you turn into a catalog, will appear here too.';
      body.append(note);
    }
    applyBadges(body);
    return;
  }

  const hasFilter = Boolean(kState.f || kState.g || kState.u || kState.q || kState.x || kState.c);
  $('kReset').hidden = !hasFilter;

  const pool = kState.s === 'lib' && subLib
    ? libRows
    : kState.s
      ? otherRows.filter((r) => rowCategory(r) === kState.s)
      : rows;
  const singles = pool.some((r) => !r[10]);        // the rules also list single files; "Catalogs only" leaves them out
  const scoped = kState.c && singles ? pool.filter((r) => r[10]) : pool;
  const byQ = words.length ? scoped.filter((r) => words.every((w) => textOf(r).includes(w))) : scoped;
  const useRules = (subLib && kState.s === 'lib') || (!!cfg.catalog && !cfg.catalog.path);

  if (useRules) {
    const byX = kState.x === 'look' ? byQ.filter((r) => r[7]) : kState.x === 'sup' ? byQ.filter((r) => r[6]) : byQ;

    const fc = new Map();
    for (const r of byX) if (r[3]) fc.set(r[3], (fc.get(r[3]) || 0) + 1);
    $('kFac').hidden = !fc.size && !kState.f;
    kChips($('kFac'), L.group, fc, kState.f, 'f', (a, b) => (kLast(a) - kLast(b)) || (fc.get(b) - fc.get(a)));
    kFold($('kFac'));

    const byF = kState.f ? byX.filter((r) => r[3] === kState.f) : byX;
    const gc = new Map();
    for (const r of byF) if (r[4]) gc.set(r[4], (gc.get(r[4]) || 0) + 1);
    $('kGrp').hidden = !kState.f || !gc.size;
    const glabel = (L.subgroup_in || {})[kState.f] || L.subgroup;
    if (kState.f && gc.size) { kChips($('kGrp'), glabel, gc, kState.g, 'g'); kFold($('kGrp')); }

    const byG = kState.g ? byF.filter((r) => r[4] === kState.g) : byF;
    const uc = new Map();
    for (const r of byG) { const u = r[5] || 'Other'; uc.set(u, (uc.get(u) || 0) + 1); }
    const order = kMeta().order || [];
    $('kUnit').hidden = false;
    kChips($('kUnit'), L.type, uc, kState.u, 'u', (a, b) => ((order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99)) || (uc.get(b) - uc.get(a)));
    if (uc.size === 1 && uc.has('Other')) $('kUnit').querySelectorAll('.klbl, .kchip').forEach((x) => x.remove());

    const ex = document.createElement('span');
    ex.className = 'kx';
    if (singles) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.c ? ' on' : '');
      b.textContent = CAT.only;
      b.title = 'Leave out single files: show only catalogs (multi-part models)';
      b.onclick = () => kSet({ c: kState.c ? '' : '1' });
      ex.append(b);
    }
    for (const [v, t] of [['sup', kMeta().flag || 'Presupported'], ['look', 'Needs a look']]) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.x === v ? ' on' : '');
      b.textContent = t;
      b.onclick = () => kSet({ x: kState.x === v ? '' : v });
      ex.append(b);
    }
    $('kUnit').append(ex);
    $('kUnit').hidden = !$('kUnit').querySelector('.kchip');
    kFold($('kUnit'));
    kList = kState.u ? byG.filter((r) => (r[5] || 'Other') === kState.u) : byG;
  } else {
    $('kFac').hidden = true;
    $('kGrp').hidden = true;
    $('kUnit').innerHTML = '';
    if (singles) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'kchip' + (kState.c ? ' on' : '');
      b.textContent = CAT.only;
      b.title = 'Leave out single files: show only catalogs (multi-part models)';
      b.onclick = () => kSet({ c: kState.c ? '' : '1' });
      $('kUnit').append(b);
      $('kUnit').hidden = false;
    } else {
      $('kUnit').hidden = true;
    }
    kList = byQ;
  }

  $('kcount').textContent = kList.length.toLocaleString();
  const body = $('kBody');
  body.innerHTML = '';
  if (!kList.length) {
    body.append(emptyState({
      icon: 'search',
      title: kState.x === 'look' && !kState.q ? 'Nothing needs a look' : 'No matching catalogs',
      text: kState.x === 'look' && !kState.q ? 'The catalog rules could tag everything here.' : 'Try clearing a filter or using fewer search words.',
      actionLabel: hasFilter ? 'Clear filters' : undefined,
      onAction: hasFilter ? () => { $('kq').value = ''; kSet({ f: '', g: '', u: '', q: '', x: '', c: '' }); } : undefined,
    }));
    return;
  }

  const g = document.createElement('div');
  g.className = 'grid';
  g.id = 'kGrid';
  body.append(g);
  kShown = 0;
  kMore();

  const sentinel = document.createElement('div');
  sentinel.className = 'ksentinel';
  body.append(sentinel);
  kObs = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) kMore(); }, { root: $('kcat'), rootMargin: '600px' });
  kObs.observe(sentinel);

  const note = document.createElement('p');
  note.className = 'fnote';
  note.textContent = useRules
    ? 'Names and tags are worked out from the folder and file names; the files themselves stay where they are. A wrong name or tag is corrected on the catalog’s own page (for a single file, in that folder’s _catalog-fixes.json).'
    : 'A catalog is one card for a model made of several files. The files themselves stay where they are.';
  body.append(note);
}

function kMore() {
  const g = $('kGrid');
  if (!g) return;
  const next = kList.slice(kShown, kShown + 90);
  const words = kState.q.toLowerCase().split(/\s+/).filter(Boolean);
  for (const r of next) {
    const isArch = /\.(zip|7z|rar|tar|tgz|tar\.gz)$/i.test(r[0]);
    const cat = !r[3] && !r[4] && !r[5] && !kState.s ? rowCategory(r) : '';
    const sub = [kState.g ? '' : r[4], kState.u ? '' : r[5], cat, r[2]].filter(Boolean).join(' · ') || fmtSize(r[8]);
    if (r[10]) { g.append(rowCard(r, [kState.g ? '' : r[4], kState.u ? '' : r[5], cat, r[2]].filter(Boolean).join(' · '), words)); continue; }
    g.append(card({
      href: isArch ? dirHash(r[0]) : viewHash(r[0]),
      thumb: thumbUrl(r[0]),
      name: r[1],
      sub,
      badge: isArch ? r[0].split('.').pop().toUpperCase() : (r[6] ? 'SUP' : ''),
      icon: isArch ? 'pack' : 'model',
      path: r[0],
      kind: isArch ? 'dir' : 'model',
    }));
  }
  applyBadges(g);
  kShown += next.length;
}

export function initSheets() {
  $('fclose').onclick = () => back('#/');
  $('filAddBtn').onclick = () => filForm(null);
  $('qclose').onclick = () => back('#/');
  $('cclose').onclick = () => { const up = collBack(); if (up) location.hash = up; else back('#/'); };
  $('stclose').onclick = () => { $('saveTo').hidden = true; };
  $('prclose').onclick = () => back('#/');
  $('hclose').onclick = () => back('#/');
  $('mclose').onclick = () => back('#/');
  $('kclose').onclick = () => back('#/');
  $('kReset').onclick = () => { $('kq').value = ''; kSet({ f: '', g: '', u: '', q: '', x: '', c: '' }); };

  let hTimer = 0;
  $('htabs').onclick = (e) => {
    const b = e.target.closest('[data-mode]');
    if (!b) return;
    localStorage.setItem('hmode', b.dataset.mode);
    $('hist').scrollTop = 0;
    openHistory();
  };
  $('hq').addEventListener('input', () => { clearTimeout(hTimer); hTimer = setTimeout(() => openHistory(), 200); });
  let kTimer = 0;
  $('kq').addEventListener('input', () => {
    clearTimeout(kTimer);
    kTimer = setTimeout(() => {
      const q = $('kq').value.trim();
      kSet(q || kState.s ? { q } : { q: '', c: '' });
    }, 200);
  });

  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollPrinter(); });
}
