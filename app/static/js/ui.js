// Reusable UI primitives: SVG icons, cards, badges, skeletons, empty/error states,
// in-page dialogs (ask/sure), toasts, and photo lightbox.

import {
  $, enc, ROOT_NAME, ARCH_RE, parentOf, baseName, stem, dirHash, viewHash,
  thumbUrl, supportTag, isCad,
} from './utils.js';
import { state, DEMO_MESSAGE } from './api.js';
import { gcodeLine, openGcode } from './gcodesheet.js';
import { TEXT } from './filters.js';
import { stampText } from './when.js';
import { leaveCloses } from './backcloses.js';
import { loadPicture } from './pictures.js';
import { toPrint } from './toprint.js';

// ------------------------------------------------------------------ SVG icon set
const ICONS = {
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  model: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  pack: '<path d="M4 7l8-4 8 4v10l-8 4-8-4V7z"/><path d="M4 7l8 4 8-4"/><path d="M12 11v10"/><path d="M8 5l8 4"/>',
  image: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10" r="1.5"/><path d="M21 15l-5-5-6 6-2-2-5 5"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
  queue: '<path d="M5 7h14M5 12h14M5 17h9"/>',
  camera: '<path d="M4 8a2 2 0 0 1 2-2h2l1.5-2h5L16 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8z"/><circle cx="12" cy="12.5" r="3.2"/>',
  up: '<path d="M12 19V5m0 0l-5 5m5-5l5 5"/>',
  down: '<path d="M12 5v14m0 0l-5-5m5 5l5-5"/>',
  chevUp: '<path d="M18 15l-6-6-6 6"/>',
  chevDown: '<path d="M6 9l6 6 6-6"/>',
  chevRight: '<path d="M9 18l6-6-6-6"/>',
  chevLeft: '<path d="M15 18l-6-6 6-6"/>',
  close: '<path d="M18 6L6 18M6 6l12 12"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
  sparkle: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/>',
  send: '<path d="M12 16V4m0 0l-4 4m4-4l4 4"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
  shield: '<path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4"/>',
  check: '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 12.5l2.5 2.5 4.5-5.5"/>',
  star: '<path d="M12 4l2.5 5.2 5.5.8-4 4 1 5.6-5-2.7-5 2.7 1-5.6-4-4 5.5-.8z"/>',
  tag: '<path d="M3 12V4h8l9 9-8 8-9-9z"/><circle cx="7.5" cy="8.5" r="1.4"/>',
  licence: '<circle cx="12" cy="12" r="8.5"/><path d="M14.6 9.6a3.4 3.4 0 1 0 0 4.8"/>',
  eye: '<path d="M2.5 12c1-1.8 4.5-6 9.5-6s8.5 4.2 9.5 6c-1 1.8-4.5 6-9.5 6s-8.5-4.2-9.5-6z"/><circle cx="12" cy="12" r="3"/>',
  hide: '<path d="M3 3l18 18"/><path d="M10.6 6.1A9.8 9.8 0 0 1 12 6c5 0 8.5 4.2 9.5 6-.5.9-1.6 2.4-3.1 3.7M6.6 7.6C4.6 8.9 3.2 10.8 2.5 12c1 1.8 4.5 6 9.5 6 1.6 0 3-.4 4.3-1.1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  doc: '<path d="M6 3h8l4 4v14H6V3z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  pause: '<path d="M9 6v12M15 6v12"/>',
  play: '<circle cx="12" cy="12" r="9"/><path d="M10 8.5v7l6-3.5-6-3.5z"/>',
  cart: '<path d="M3 4h2l2.2 10.2a1.5 1.5 0 0 0 1.5 1.2h8.6a1.5 1.5 0 0 0 1.4-1.1L20.5 8H6.2"/><circle cx="9.5" cy="19.5" r="1.3"/><circle cx="16.5" cy="19.5" r="1.3"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 12.5l9 5 9-5"/><path d="M3 17l9 5 9-5"/>',
  smart: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12.5 9.5l-2 3.5h3l-2 3.5"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
};

export function svgIcon(name, size = 18) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('width', String(size));
  s.setAttribute('height', String(size));
  s.setAttribute('fill', 'none');
  s.setAttribute('stroke', 'currentColor');
  s.setAttribute('stroke-width', '1.8');
  s.setAttribute('stroke-linecap', 'round');
  s.setAttribute('stroke-linejoin', 'round');
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = ICONS[name] || ICONS.model;
  return s;
}

// ------------------------------------------------------------------ In-page dialogs
// ask() returns the typed text or null; sure() returns true, false, or null (Esc / backdrop).
export function dialog(o) {
  return new Promise((done) => {
    const d = document.createElement('dialog');
    d.className = 'dlg';
    const f = document.createElement('form');
    f.method = 'dialog';
    const h = document.createElement('h3');
    h.textContent = o.title;
    f.append(h);
    if (o.quote) {
      const q = document.createElement('blockquote');
      q.textContent = o.quote;
      f.append(q);
    }
    if (o.text) {
      const p = document.createElement('p');
      p.textContent = o.text;
      f.append(p);
    }
    let inp = null;
    if (o.input) {
      inp = document.createElement(o.lines ? 'textarea' : 'input');
      if (o.lines) inp.rows = o.lines;
      else { inp.type = 'text'; inp.autocomplete = 'off'; inp.enterKeyHint = 'done'; }
      inp.value = o.value || '';
      inp.placeholder = o.placeholder || '';
      inp.setAttribute('aria-label', o.title);
      f.append(inp);
    }
    if (o.body) f.append(o.body);       // more fields; o.read() gives the answer instead of the text
    const row = document.createElement('div');
    row.className = 'dbtns';
    const no = document.createElement('button');
    no.type = 'button';
    no.textContent = o.cancel || 'Cancel';
    const yes = document.createElement('button');
    yes.type = 'submit';
    yes.className = o.danger ? 'go danger' : 'go';
    yes.textContent = o.ok || 'OK';
    row.append(no, yes);
    f.append(row);
    d.append(f);
    document.body.append(d);
    leaveCloses(d);

    let out = null;
    const sync = () => {
      if (inp && !o.optional) {
        yes.disabled = !inp.value.trim() || !!(o.mustChange && inp.value.trim() === (o.value || '').trim());
      }
    };
    if (inp) { inp.oninput = sync; sync(); }
    if (inp && o.lines) {
      inp.onkeydown = (e) => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !yes.disabled) {
          e.preventDefault();
          yes.click();
        }
      };
    }
    no.onclick = () => { out = o.input ? null : false; d.close(); };
    f.onsubmit = (e) => { e.preventDefault(); out = o.read ? o.read(inp ? inp.value.trim() : '') : o.input ? inp.value.trim() : true; d.close(); };
    let downOn = null;
    d.onpointerdown = (e) => { downOn = e.target; };
    d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
    d.onclose = () => { d.remove(); done(out); };
    d.showModal();
    if (inp) {
      inp.focus();
      if (!o.lines) inp.select();
      else inp.setSelectionRange(inp.value.length, inp.value.length);
    } else {
      yes.focus();
    }
  });
}

export const ask = (o) => dialog({ ...o, input: true });
export const sure = (o) => dialog(o);

// The browser's own words for a request that got no answer, said plainly.
const plain = (text) => String(text).replace(/Failed to fetch|NetworkError when attempting to fetch resource\.?|Load failed/,
  (m, at) => (at ? 'the server did not answer' : 'The server did not answer'));

// ------------------------------------------------------------------ Toasts
let toastTimer = 0;
export function toast(text, ms = 2800) {
  if (String(text).includes(DEMO_MESSAGE)) text = DEMO_MESSAGE;      // never "Could not add: ..." in the look-only demo
  const t = $('toast');
  t.innerHTML = '';
  const span = document.createElement('span');
  span.textContent = plain(text);
  t.append(span);
  t.hidden = false;
  clearTimeout(toastTimer);
  const hide = () => {
    if (t.matches(':hover, :focus-within')) toastTimer = setTimeout(hide, 1500);    // still being used
    else t.hidden = true;
  };
  toastTimer = setTimeout(hide, ms);
}

export function toastAction(text, label, fn, ms = 5500) {
  toast(text, ms);
  const b = document.createElement('button');
  b.className = 'tact';
  b.type = 'button';
  b.textContent = label;
  b.onclick = () => { $('toast').hidden = true; fn(); };
  $('toast').append(b);
}

// ------------------------------------------------------------------ Photo lightbox
let photoPushed = false;
const gal = { list: [], i: 0, remove: null };

// The photos in a print's log as a set the lightbox can page through.
export const logPhotos = (it) => (it.log || []).filter((l) => l.photo)
  .map((l) => ({ p: '/photo/' + l.photo, note: l.note || '', t: l.t || '' }));

function showPhoto() {
  const x = gal.list[gal.i];
  const n = gal.list.length;
  const img = $('photoImg');
  img.hidden = false;
  img.src = x.p.startsWith('/photo/') ? x.p : '/raw?path=' + enc(x.p);
  $('photoImg').alt = x.note || 'Photo';
  $('pprev').hidden = $('pnext').hidden = n < 2;
  $('pprev').disabled = gal.i === 0;
  $('pnext').disabled = gal.i === n - 1;
  $('pacts').hidden = !gal.remove;
  const cap = [n > 1 ? `${gal.i + 1} of ${n}` : '', stampText(x.t), stampText(x.note)].filter(Boolean).join(' · ');
  $('pcap').textContent = cap;
  $('pcap').hidden = !cap;
  img.onerror = () => {
    img.hidden = true;      // not the browser's torn-page mark with the note written over it again
    $('pcap').textContent = ['This picture could not be loaded', cap].filter(Boolean).join(' · ');
    $('pcap').hidden = false;
  };
}

export function stepPhoto(d) {
  const i = gal.i + d;
  if ($('photo').hidden || i < 0 || i >= gal.list.length) return;
  gal.i = i;
  showPhoto();
}

// Open one picture full size. With `list` (items of { p, note, t }) the arrows, the arrow keys and a swipe
// page through the whole set. `remove(path, goNext)` puts the Delete buttons on it.
export function openPhoto(p, list, remove = null) {
  gal.remove = remove;
  gal.list = list && list.length ? [...list] : [{ p }];
  gal.i = Math.max(0, gal.list.findIndex((x) => x.p === p));
  showPhoto();
  $('photo').hidden = false;
  if (!photoPushed) {
    history.pushState({ photo: 1 }, '', location.hash);
    photoPushed = true;
  }
}

// Take a deleted picture out of the set and show the one after it (the one before when it was the last).
// Returns a function that puts it back without changing what is on screen.
export function dropPhoto(p) {
  const list = gal.list;
  const at = list.findIndex((x) => x.p === p);
  if (at < 0) return () => {};
  const [x] = list.splice(at, 1);
  if (list.length) {
    gal.i = Math.min(at, list.length - 1);
    showPhoto();
  }
  return () => {
    const shown = gal.list === list && list[gal.i];
    list.splice(at, 0, x);
    if (shown) {
      gal.i = list.indexOf(shown);
      showPhoto();
    }
  };
}

export const photoCount = () => gal.list.length;

export function closePhoto() {
  $('photo').hidden = true;
  $('photoImg').removeAttribute('src');
}

export function dismissPhoto() {
  if (photoPushed) history.back();
  else closePhoto();
}

export function initPhotoLightbox() {
  window.addEventListener('popstate', () => {
    if (photoPushed) {
      photoPushed = false;
      closePhoto();
    }
  });
  $('pclose').onclick = dismissPhoto;
  const remove = (goNext) => { if (gal.remove) gal.remove(gal.list[gal.i].p, goNext); };
  $('pdel').onclick = () => remove(false);
  $('pdelnext').onclick = () => remove(true);
  $('photo').onclick = (e) => { if (e.target === $('photo')) dismissPhoto(); };
  $('pprev').onclick = () => stepPhoto(-1);
  $('pnext').onclick = () => stepPhoto(1);
  let x0 = null;
  $('photo').addEventListener('touchstart', (e) => { x0 = e.touches.length === 1 ? e.touches[0].clientX : null; }, { passive: true });
  $('photo').addEventListener('touchend', (e) => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0;
    x0 = null;
    if (Math.abs(dx) > 50) stepPhoto(dx < 0 ? 1 : -1);
  }, { passive: true });
}

// ------------------------------------------------------------------ Cards, sections, skeletons, empty/error states
export function card({ href, thumb, name, sub, badge, onclick, icon, path, kind, tagged, hidden, gcode }) {
  const a = document.createElement('a');
  a.className = 'card';
  if (path) { a.dataset.path = path; a.dataset.kind = kind || ''; }
  if (gcode) a.dataset.gcode = gcode;
  if (hidden) { a.classList.add('dim', 'hid'); a.dataset.hidden = '1'; }
  a.href = href || '#';
  if (onclick) a.addEventListener('click', (e) => { e.preventDefault(); onclick(); });

  const img = document.createElement('div');
  img.className = 'img';
  if (thumb) {
    const im = document.createElement('img');
    im.decoding = 'async';
    im.alt = '';
    im.onload = () => im.classList.add('ok');
    im.onerror = () => im.remove();
    loadPicture(im, thumb);
    img.append(im);
  }
  const ph = document.createElement('div');
  ph.className = 'ph';
  ph.append(svgIcon(icon || 'model', 30));
  img.append(ph);

  if (badge || isCad(path)) {
    const b = document.createElement('div');
    b.className = 'badge arch';
    b.textContent = badge || 'STEP';
    img.append(b);
  }
  const st = supportTag(path || name);
  if (st) {
    const b = document.createElement('div');
    b.className = 'stag ' + (st === 'Supported' ? 's-yes' : 's-no');
    b.textContent = st;
    img.append(b);
  }

  if (hidden) {
    const b = document.createElement('div');
    b.className = 'hbadge';
    b.append(svgIcon('hide', 13), TEXT.hiddenBadge);
    img.append(b);
  }

  const n = document.createElement('div');
  n.className = 'name';
  n.textContent = name;
  a.append(img, n);
  if (sub) {
    const s = document.createElement('div');
    s.className = 'sub';
    s.textContent = sub;
    a.append(s);
  }
  if (tagged && tagged.length) a.append(tagLine(tagged));
  return a;
}

// A card's tags, small: the first two and "+n" for the rest (all of them in the tooltip).
export function tagLine(tagged, max = 2) {
  const tl = document.createElement('div');
  tl.className = 'ctags';
  tl.title = TEXT.tagsTitle(tagged);
  for (const t of tagged.slice(0, max)) {
    const s = document.createElement('span');
    s.className = 'ctag';
    s.textContent = t;
    tl.append(s);
  }
  if (tagged.length > max) {
    const m = document.createElement('span');
    m.className = 'ctag more';
    m.textContent = `+${tagged.length - max}`;
    tl.append(m);
  }
  return tl;
}

export const catTitle = (p) => {
  const r = state.catByPath && state.catByPath.get(p);
  return r ? r[1] : '';
};

export function fileCard(p, v, sub) {
  return ARCH_RE.test(p)
    ? card({
      href: dirHash(p),
      thumb: thumbUrl(p, v),
      name: catTitle(p) || baseName(p).replace(ARCH_RE, ''),
      sub,
      badge: p.split('.').pop().toUpperCase(),
      icon: 'pack',
      path: p,
      kind: 'dir',
    })
    : card({
      href: viewHash(p),
      thumb: thumbUrl(p, v),
      name: stem(p),
      sub,
      icon: 'model',
      path: p,
      kind: 'model',
    });
}

export function resultCard(x) {
  const where = parentOf(x.path) || ROOT_NAME;
  if (x.kind === 'model') {
    const c = card({
      tagged: x.tagged,
      hidden: x.hidden,
      href: viewHash(x.path),
      thumb: thumbUrl(x.path, x.v),
      name: x.title || x.name,
      sub: x.tags || where,
      icon: 'model',
      path: x.path,
      kind: 'model',
    });
    if (x.size != null) c.dataset.size = x.size;      // for the details panel
    return c;
  }
  if (x.kind === 'gcode') {
    return card({
      tagged: x.tagged,
      hidden: x.hidden,
      thumb: thumbUrl(x.path, x.v),
      name: x.name,
      sub: gcodeLine(x.facts) || where,
      badge: 'GCODE',
      icon: 'model',
      gcode: x.path,
      onclick: () => openGcode(x),
    });
  }
  if (x.kind === 'archive') {
    return card({
      tagged: x.tagged,
      hidden: x.hidden,
      href: dirHash(x.path),
      thumb: thumbUrl(x.path, x.v),
      name: x.title || x.name.replace(ARCH_RE, ''),
      sub: x.tags || where,
      badge: x.name.split('.').pop().toUpperCase(),
      icon: 'pack',
      path: x.path,
      kind: 'dir',
    });
  }
  return card({
    tagged: x.tagged,
    hidden: x.hidden,
    href: dirHash(x.path),
    thumb: thumbUrl(x.path, x.v),
    name: x.name,
    sub: where,
    icon: 'folder',
    path: x.path,
    kind: 'dir',
  });
}

export function section(title, nodes, cls = 'grid') {
  if (!nodes.length) return null;
  const frag = document.createDocumentFragment();
  const h = document.createElement('h2');
  h.textContent = `${title} · ${nodes.length}`;
  const g = document.createElement('div');
  g.className = cls;
  g.append(...nodes);
  frag.append(h, g);
  return frag;
}

export function emptyState({ icon = 'folder', title, text, actionLabel, onAction, secondLabel, onSecond }) {
  const wrap = document.createElement('div');
  wrap.className = 'empty-state';
  const ico = document.createElement('div');
  ico.className = 'empty-ico';
  ico.append(svgIcon(icon, 20));
  wrap.append(ico);
  if (title) {
    const b = document.createElement('b');
    b.textContent = title;
    wrap.append(b);
  }
  if (text) {
    const p = document.createElement('p');
    p.textContent = text;
    wrap.append(p);
  }
  if (actionLabel && onAction) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'mini';
    btn.textContent = actionLabel;
    btn.onclick = onAction;
    wrap.append(btn);
  }
  if (secondLabel && onSecond) {
    const b2 = document.createElement('button');
    b2.type = 'button';
    b2.className = 'mini';
    b2.textContent = secondLabel;
    b2.onclick = onSecond;
    wrap.append(b2);
  }
  return wrap;
}

export function errorState(message, onRetry) {
  const box = document.createElement('div');
  box.className = 'err';
  const span = document.createElement('span');
  span.textContent = plain(message);
  box.append(span);
  if (onRetry) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'mini';
    btn.textContent = 'Try again';
    btn.onclick = onRetry;
    box.append(btn);
  }
  return box;
}

export function skeletonGrid(count = 8) {
  const g = document.createElement('div');
  g.className = 'grid';
  g.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < count; i++) {
    const c = document.createElement('div');
    c.className = 'skel-card';
    c.innerHTML = '<div class="skel skel-img"></div><div class="skel skel-line"></div><div class="skel skel-line short"></div>';
    g.append(c);
  }
  return g;
}

export function skeletonRows(count = 4) {
  const wrap = document.createElement('div');
  wrap.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < count; i++) {
    const r = document.createElement('div');
    r.className = 'skel skel-row';
    wrap.append(r);
  }
  return wrap;
}

// ------------------------------------------------------------------ Queue badges
const BADGE = {
  printing: ['Printing', 'b-print'],
  uploaded: ['On printer', 'b-up'],
  sliced: ['Sliced', 'b-q'],
  queued: ['Queued', 'b-q'],
  printed: ['Printed ✓', 'b-done'],
};
const RANK = { printing: 5, uploaded: 4, sliced: 3, queued: 2, printed: 1 };

export const badgeState = { pf: '' };

function itemState(it) {
  if (badgeState.pf && it.gcode && baseName(it.gcode) === badgeState.pf) return 'printing';
  return it.status;
}

export function qBadge() {
  if (!state.queueData) return;
  const open = toPrint(state.queueData.items).length;
  $('qcount').hidden = !open;
  $('qcount').textContent = open;
}

export function applyBadges(root) {
  if (!root || !state.queueData) return;
  const items = state.queueData.items || [];
  for (const a of root.querySelectorAll('a.card[data-path]')) {
    const p = a.dataset.path;
    const dir = a.dataset.kind === 'dir';
    const mine = items.filter((it) => it.path === p || it.source === p
      || (dir && (it.path.startsWith(p + '/') || (it.source || '').startsWith(p + '/')))
      || (a._parts && a._parts.has(it.path)));      // a catalog's card: its parts queued on their own
    a.querySelector('.qb')?.remove();
    const left = toPrint(mine).length;
    const shown = dir ? mine.filter((it) => it.status === 'printed' || !it.wont_print) : mine;
    if (!shown.length) continue;
    let best = null;
    for (const it of shown) {
      const s = itemState(it);
      if (!best || RANK[s] > RANK[best.s] || (s === best.s && !it.plate)) best = { s, it };
    }
    const [txt, cls] = BADGE[best.s] || [best.s, 'b-q'];
    const b = document.createElement('div');
    b.className = 'qb ' + cls;
    let label = txt;
    if (best.s === 'printed') {
      if (best.it.plate && best.it.path === p) label = `Plate ${best.it.plate} ✓`;     // not the whole project
      const h = (best.it.history || []).filter((x) => x.status === 'printed').pop();
      if (h) label += ' ' + h.t.slice(5, 10).replace('-', '/');
    }
    if (dir && left > 1) label += ` · ${left}`;
    b.textContent = label;
    if (a.closest('.grid.cats')) a.append(b);
    else a.querySelector('.img')?.append(b);
  }
}

// ------------------------------------------------------------------ The top bar's "more" menu (phones)
// Each entry presses the header button it stands for, which CSS hides at this width.
const HEAD_ACTIONS = [
  ['renBtn', () => 'Rename project'],
  ['moveBtn', () => 'Move to…'],
  ['selBtn', (b) => (b.getAttribute('aria-pressed') === 'true' ? 'Stop selecting' : 'Select')],
  ['eyeBtn', (b) => b.title],
  ['plateBtn', () => 'Make a nameplate'],
  ['delBtn', (b) => b.title, 'danger-item'],
];

export function initHeadMenu() {
  const more = $('moreBtn');
  const menu = document.createElement('div');
  menu.id = 'hmenu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  document.body.append(menu);
  const close = (refocus) => {
    if (menu.hidden) return;
    menu.hidden = true;
    more.setAttribute('aria-expanded', 'false');
    if (refocus) more.focus();
  };
  more.onclick = () => {
    if (!menu.hidden) { close(false); return; }
    menu.replaceChildren(...HEAD_ACTIONS.filter(([id]) => !$(id).hidden).map(([id, label, cls]) => {
      const src = $(id);
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('role', 'menuitem');
      if (cls) b.className = cls;
      const i = document.createElement('i');
      i.append(src.querySelector('svg').cloneNode(true));
      b.append(i, label(src));
      b.onclick = () => { close(false); src.click(); };
      return b;
    }));
    menu.hidden = false;
    menu.style.top = `${more.getBoundingClientRect().bottom + 6}px`;
    more.setAttribute('aria-expanded', 'true');
    menu.firstChild.focus();
  };
  menu.addEventListener('keydown', (e) => {
    const items = [...menu.children];
    const i = items.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    else if (e.key === 'Tab') close(true);
  });
  document.addEventListener('pointerdown', (e) => {
    if (!menu.contains(e.target) && !more.contains(e.target)) close(false);
  });
  window.addEventListener('hashchange', () => close(false));
  window.addEventListener('resize', () => close(false));
}

// ------------------------------------------------------------------ Keyboard: focus for pages and overlays, card grids
// One place for every page and overlay: opening one moves focus into it, closing it gives focus back to what opened
// it. Modal ones make the rest of the page inert. A list drawn again keeps focus on the same control.
const MODAL = '#viewer, #photo, #saveTo, #picker, #vkeys, #libkeys, .orca-backdrop';
const LAYERS = `${MODAL}, #vmenu, #panel, .sheet`;
const STAYS = 'dialog, #toast, #printSay, #cmenu, #hmenu';
const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';
const shown = (e) => e.isConnected && !e.hidden && !e.closest('[inert]') && e.getClientRects().length > 0;

const layers = [];          // { el, opener } in the order they opened
let inerted = [];
let last = null;            // where focus last was, to find it again after a redraw
let came = null;            // what had focus before that

const nameOf = (e) => e.getAttribute('aria-label') || e.getAttribute('href') || e.textContent.trim();
function spot(e) {
  const scope = e.parentElement?.closest('[id], [data-id], .qrow, .frow') || document.body;
  const key = e.tagName + (e.classList[0] ? '.' + CSS.escape(e.classList[0]) : '');
  const row = scope.id ? `#${CSS.escape(scope.id)}`
    : scope.dataset.id ? `[data-id="${CSS.escape(scope.dataset.id)}"]` : '';
  const root = e.closest('.sheet, #viewer, main');
  return {
    el: e, row, key, name: nameOf(e), root,
    at: [...(root || document.body).querySelectorAll(key)].indexOf(e),
  };
}

// The control that now stands where the lost one did: same row first, then the same name, then the same place.
function findAgain(s) {
  const root = s.root?.id ? $(s.root.id) : document.body;
  if (!root) return null;
  const inRow = s.row && root.querySelector(s.row);
  const all = [...root.querySelectorAll(s.key)];
  return (inRow && [...inRow.querySelectorAll(s.key)].find((e) => nameOf(e) === s.name))
    || (all[s.at] && nameOf(all[s.at]) === s.name && all[s.at])
    || all.find((e) => nameOf(e) === s.name)
    || all[Math.min(s.at, all.length - 1)] || null;
}

const focusOn = (e) => e.focus({ preventScroll: true });

function syncLayers() {
  const open = [...document.querySelectorAll(LAYERS)].filter((e) => !e.hidden);
  const closed = layers.filter((l) => !open.includes(l.el));
  const opened = open.filter((e) => !layers.some((l) => l.el === e));
  if (closed.length || opened.length) {
    for (const l of closed) layers.splice(layers.indexOf(l), 1);
    for (const el of opened) {
      // an overlay may take focus itself before this runs; then the way back is where focus came from
      const from = [document.activeElement, came, last?.el].find((x) => x && x !== document.body && !el.contains(x));
      // one page replacing another keeps the first one's way back
      const prev = closed.find((l) => l.el.contains(from));
      layers.push({ el, opener: prev ? prev.opener : from && !el.contains(from) ? spot(from) : null });
    }
    for (const e of inerted) e.inert = false;
    inerted = [];
    const modal = [...layers].reverse().find((l) => l.el.matches(MODAL));
    for (let n = modal?.el; n && n !== document.body; n = n.parentElement) {
      for (const s of n.parentElement.children) {
        if (s === n || s.inert || s.matches(STAYS) || (s.hidden && s.matches(MODAL)) || layers.indexOf(modal) < layers.findIndex((l) => l.el === s)) continue;
        s.inert = true;
        inerted.push(s);
      }
    }
    const top = opened[opened.length - 1];
    if (top) {
      if (!top.contains(document.activeElement) && !document.querySelector('dialog[open]')) {
        const first = top.matches('#vmenu') && top.querySelector('[role^=menuitem]:not([hidden])');
        if (!first) top.tabIndex = -1;
        focusOn(first || top);
      }
    } else {
      const o = closed[closed.length - 1]?.opener;
      const at = document.activeElement;
      if (o && (at === document.body || closed.some((l) => l.el.contains(at)) || !shown(at))) {
        const to = shown(o.el) ? o.el : findAgain(o);
        if (to && shown(to)) focusOn(to);
      }
    }
  } else if (last && (!last.el.isConnected || last.el.disabled) && document.activeElement === document.body
      && !document.querySelector('dialog[open]')) {
    let to = findAgain(last);
    if (to?.disabled) to = to.parentElement.querySelector('button:not(:disabled), select, a[href]');
    if (to && shown(to)) focusOn(to);
    else if (!last.el.isConnected && last.root?.id && $(last.root.id) && shown($(last.root.id))) { $(last.root.id).tabIndex = -1; focusOn($(last.root.id)); }
  }
}

// Escape on a page or overlay that has no handling of its own: press its back or close button.
export function escapeLayer() {
  const top = layers[layers.length - 1];
  if (!top) return false;
  const at = document.activeElement;
  if (top.el.contains(at) && at.matches('input, textarea, select')) { top.el.tabIndex = -1; focusOn(top.el); return true; }
  const x = top.el.querySelector('.fhead button');
  if (x) x.click();
  return !!x;
}

// The card an arrow key leads to: the nearest one in that direction, staying in the row or column where it can.
function nextCard(from, key) {
  const a = from.getBoundingClientRect();
  const flat = key === 'ArrowLeft' || key === 'ArrowRight';
  const sign = key === 'ArrowLeft' || key === 'ArrowUp' ? -1 : 1;
  let best = null;
  let score = Infinity;
  for (const c of (from.closest('main, .sheet, #dpanel') || document).querySelectorAll('a.card')) {
    if (c === from || !shown(c)) continue;
    const b = c.getBoundingClientRect();
    const dx = (b.left + b.width / 2) - (a.left + a.width / 2);
    const dy = (b.top + b.height / 2) - (a.top + a.height / 2);
    const along = (flat ? dx : dy) * sign;
    const across = Math.abs(flat ? dy : dx);
    if (along < 4 || (flat && across > a.height / 2)) continue;
    const s = along + across * 3;
    if (s < score) { best = c; score = s; }
  }
  return best;
}

export function initKeyboard() {
  document.addEventListener('focusin', (e) => {
    came = e.relatedTarget;
    if (e.target !== document.body && !e.target.closest(STAYS)) last = spot(e.target);
  });
  // a menu item is hidden by the time its dialog closes, so the menu's button takes the focus first
  $('vmenu').addEventListener('click', () => focusOn($('tMore')), true);
  document.addEventListener('pointerdown', (e) => { if (!e.target.closest?.(FOCUSABLE)) last = null; }, true);
  new MutationObserver(syncLayers).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['hidden'] });
  syncLayers();
  window.addEventListener('keydown', (e) => {
    const t = e.target;
    if (e.ctrlKey || e.metaKey || e.altKey || !t.matches) return;
    if (t.matches('a.card') && /^Arrow/.test(e.key)) {
      e.preventDefault();
      e.stopImmediatePropagation();
      const to = nextCard(t, e.key);
      if (to) { to.focus(); to.scrollIntoView({ block: 'nearest' }); }
    } else if (t.matches('a.card') && e.key === ' ') {
      e.preventDefault();
      t.click();
    } else if (t.matches('a.card[data-kind=model]') && e.key === 'Enter' && $('selBtn').getAttribute('aria-pressed') !== 'true') {
      e.preventDefault();             // Enter opens; a click on a wide screen only shows the details
      e.stopImmediatePropagation();
      location.hash = t.getAttribute('href');
    } else if (t.closest('#vmenu') && /^(ArrowUp|ArrowDown|Tab|Escape)$/.test(e.key)) {
      const items = [...$('vmenu').querySelectorAll('[role^=menuitem], .vmenu-views button')].filter(shown);
      const i = items.indexOf(t);
      if (e.key === 'Tab' || e.key === 'Escape') $('vmenu').hidden = true, $('tMore').setAttribute('aria-expanded', 'false');
      if (e.key !== 'Tab') e.preventDefault(), e.stopImmediatePropagation();
      if (e.key === 'ArrowDown') items[(i + 1) % items.length].focus();
      if (e.key === 'ArrowUp') items[(i - 1 + items.length) % items.length].focus();
    } else if (e.key === 'Tab') {       // keep focus inside a modal overlay
      const modal = [...layers].reverse().find((l) => l.el.matches(MODAL));
      if (!modal || t.closest('dialog, #cmenu')) return;
      // a panel that holds focus itself is not in the list below; Tab goes on into it
      if (t !== modal.el && modal.el.contains(t) && t.tabIndex < 0) return;
      const items = [...modal.el.querySelectorAll(FOCUSABLE)].filter((x) => shown(x) && !x.disabled && x.tabIndex >= 0);
      const i = items.indexOf(t);
      const end = e.shiftKey ? 0 : items.length - 1;
      if (items.length && (i === end || i < 0)) { e.preventDefault(); items[e.shiftKey ? items.length - 1 : 0].focus(); }
    }
  }, true);
}
