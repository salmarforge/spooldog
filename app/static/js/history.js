// The Printed history page.

import { pictureOffer } from './ownpic.js';
import { $, baseName, srcHash, thumbUrl, fmtEst, costBits, qDescribe, printedAt, hasPrinter } from './utils.js';
import { state, loadQueue, back, mark } from './api.js';
import { svgIcon, emptyState, skeletonRows, openPhoto, logPhotos } from './ui.js';
import { addPhoto } from './queue.js';
import { loadTimelapses, timelapseTile } from './timelapse.js';
import { renderDays } from './planner.js';
import { printAgain } from './again.js';
import { stampText } from './when.js';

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
    b.onclick = () => strip.scrollBy({ left: dir * Math.max(200, strip.clientWidth * 0.8), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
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
  const [data, lapses] = await Promise.all([loadQueue(), loadTimelapses()]);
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
        : hasPrinter() ? 'Finished prints show up here automatically with their camera photos.'
          : 'Prints you mark as done in the queue show up here, and you can add photos of them.',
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

    for (const l of lapses.filter((x) => x.queue_id === it.id)) pics.append(timelapseTile(l));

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
      it.estimate && it.estimate.grams ? fmtEst(it.estimate) + (it.copies > 1 ? ' each' : '') : '',
    ].filter(Boolean).join(' · ');

    c.append(stripNav(pics), t, sub);
    if (it.cost) {
      const money = document.createElement('small');
      money.textContent = `Cost: ${costBits(it.cost).join(' · ')}`;
      c.append(money);
    }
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
        n.textContent = stampText(l.note);
        c.append(n);
      }
    }

    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'mini';
    again.append(svgIcon('refresh', 14));
    again.append(document.createTextNode('Print again'));
    again.onclick = () => printAgain(it.id);
    c.append(again);
    const offer = pictureOffer(it);
    if (offer) c.append(offer);
    body.append(c);
  }
  if (keep) $('hist').scrollTop = y;
}

export function initHistory() {
  $('hclose').onclick = () => back('#/');
  let hTimer = 0;
  $('htabs').onclick = (e) => {
    const b = e.target.closest('[data-mode]');
    if (!b) return;
    localStorage.setItem('hmode', b.dataset.mode);
    $('hist').scrollTop = 0;
    openHistory();
  };
  $('hq').addEventListener('input', () => { clearTimeout(hTimer); hTimer = setTimeout(() => openHistory(), 200); });
}
