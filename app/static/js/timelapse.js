// Time-lapses: the player, its tiles on the Printed page, the History and the Printer page, and the Setup card.

import { fmtSize } from './utils.js';
import { qpost } from './api.js';
import { svgIcon, toast } from './ui.js';

const STEP_MS = 100;
let cache = { on: true, keep: 30, bytes: 0, items: [] };

let loadedAt = 0;
export async function loadTimelapses() {
  loadedAt = Date.now();
  try {
    const r = await fetch('/api/timelapse');
    if (r.ok) cache = await r.json();
  } catch { /* keep the last list */ }
  return cache.items;
}

const still = (l) => `/timelapse/${l.id}/${l.last}.jpg`;
const dayText = (t) => new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
const clock = (t, withDay) => new Date(t * 1000).toLocaleTimeString(undefined, { ...(withDay ? { weekday: 'short' } : {}), hour: '2-digit', minute: '2-digit' });
const nameOf = (l) => l.title || l.file.split('/').pop().replace(/\.[^.]+$/, '').replace(/_+/g, ' ');

function button(cls, icon, text, onclick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  if (icon) b.append(svgIcon(icon, 16));
  if (text) b.append(document.createTextNode(text));
  b.onclick = onclick;
  return b;
}

export function timelapseTile(l, caption) {
  const b = button('tltile', '', '', () => openPlayer(l));
  b.setAttribute('aria-label', `Play the time-lapse of ${nameOf(l)}, ${dayText(l.start)}`);
  const im = document.createElement('img');
  im.loading = 'lazy';
  im.alt = '';
  im.src = still(l);
  const play = document.createElement('i');
  play.append(svgIcon('play', 40));
  const tag = document.createElement('span');
  tag.textContent = caption || 'Time-lapse';
  b.append(im, play, tag);
  return b;
}

export function timelapseButton(l) {
  const b = button('mini hdagain', 'play', '', () => openPlayer(l));
  b.title = 'Play the time-lapse';
  b.setAttribute('aria-label', `Play the time-lapse of ${nameOf(l)}`);
  return b;
}

// The time-lapse of the History row for this queue item that ended at "YYYY-MM-DD HH:MM"; each is used once.
const used = new WeakMap();
export function takeLapse(items, queueId, when) {
  const secs = (s) => new Date(s.replace(' ', 'T')).getTime() / 1000;
  const taken = used.get(items) || used.set(items, new Set()).get(items);
  let best = null;
  for (const l of items) {
    const off = Math.abs(secs(l.ended) - secs(when));
    if (l.queue_id === queueId && !taken.has(l.id) && off < 6 * 3600 && (!best || off < best.off)) best = { l, off };
  }
  if (best) taken.add(best.l.id);
  return best && best.l;
}

let showAll = false;
export function timelapsePanel(printingFile) {
  const box = document.createElement('div');
  box.className = 'tlpanel';
  const items = cache.items;
  const now = printingFile && items.find((l) => l.recording && l.file === printingFile);
  // A print that started with the page open: fetch again, and the next poll draws the button.
  if (printingFile && !now && Date.now() - loadedAt > 60000) loadTimelapses();
  if (!items.length) return box;
  if (now) box.append(button('mini sendb tlnow', 'play', 'Play the time-lapse so far', () => openPlayer(now)));
  const past = items.filter((l) => l !== now);
  if (!past.length) return box;
  const h = document.createElement('h2');
  h.textContent = 'Time-lapses';
  const grid = document.createElement('div');
  grid.className = 'tlgrid';
  const fill = () => grid.replaceChildren(...past.slice(0, showAll ? past.length : 6)
    .map((l) => timelapseTile(l, `${nameOf(l)} · ${dayText(l.start)}`)));
  fill();
  box.append(h, grid);
  if (past.length > 6 && !showAll) {
    const more = button('mini', '', `Show all ${past.length}`, () => { showAll = true; more.remove(); fill(); });
    box.append(more);
  }
  return box;
}

// ---------- The player
export function openPlayer(entry) {
  const d = document.createElement('dialog');
  d.className = 'dlg tl-sheet';
  const form = document.createElement('form');
  form.method = 'dialog';
  const head = document.createElement('h3');
  head.textContent = `${nameOf(entry)} · ${dayText(entry.start)}`;
  const screen = document.createElement('div');
  screen.className = 'tlscreen';
  const img = document.createElement('img');
  img.alt = 'Time-lapse picture';
  screen.append(img);

  let lapse = entry;
  let frames = [];
  let at = 0;
  let playing = false;
  let timer = 0;
  let loaded = new Map();

  const load = (i) => {
    const t = frames[i];
    let p = loaded.get(t);
    if (!p) {
      p = new Image();
      p.src = `/timelapse/${entry.id}/${t}.jpg`;
      loaded.set(t, p);
    }
    return p;
  };

  const playB = button('tlplay', 'play', '', () => (playing ? pause() : play()));
  playB.autofocus = true;
  const slider = document.createElement('input');
  slider.type = 'range';
  slider.min = '0';
  slider.value = '0';
  slider.setAttribute('aria-label', 'Picture in the time-lapse');
  const time = document.createElement('output');

  const label = () => {
    slider.value = String(at);
    const manyDays = frames.length && new Date(frames[0] * 1000).toDateString() !== new Date(frames[frames.length - 1] * 1000).toDateString();
    time.textContent = frames.length ? clock(frames[at], manyDays) : '';
    slider.setAttribute('aria-valuetext', time.textContent);
  };
  // The old picture stays until the new one has arrived, so nothing flickers.
  const show = (i) => {
    at = Math.max(0, Math.min(i, frames.length - 1));
    label();
    const p = load(at);
    const t = frames[at];
    const put = () => { if (frames[at] === t && p.naturalWidth) img.src = p.src; };
    if (p.complete) put();
    else p.addEventListener('load', put, { once: true });
  };
  const icon = () => {
    playB.replaceChildren(svgIcon(playing ? 'pause' : 'play', 22));
    playB.setAttribute('aria-label', playing ? 'Pause' : 'Play');
  };
  const pause = () => { playing = false; clearInterval(timer); icon(); };

  const fetchFrames = async () => {
    const r = await fetch('/api/timelapse/' + entry.id);
    if (!r.ok) throw new Error('This time-lapse is not there any more.');
    lapse = await r.json();
    frames = lapse.frames;
    loaded = new Map();
    slider.max = String(frames.length - 1);
  };

  let ending = false;
  const tick = async () => {
    for (let i = at + 1; i < Math.min(at + 8, frames.length); i++) load(i);
    if (at + 1 < frames.length) {
      if (load(at + 1).complete) show(at + 1);
      return;
    }
    if (ending) return;
    ending = true;
    const last = frames[at];
    if (lapse.recording) {          // more pictures may have come in while it played
      try { await fetchFrames(); } catch { /* play what there is */ }
      const next = frames.findIndex((t) => t > last);
      if (next >= 0) { show(next); ending = false; return; }
      at = frames.length - 1;
      label();
    }
    pause();
    ending = false;
  };
  const play = () => {
    if (!frames.length) return;
    if (at >= frames.length - 1) show(0);
    playing = true;
    clearInterval(timer);
    timer = setInterval(tick, STEP_MS);
    icon();
  };

  slider.oninput = () => { pause(); show(Number(slider.value)); };
  screen.onclick = () => (playing ? pause() : play());

  const controls = document.createElement('div');
  controls.className = 'tlbar';
  controls.append(playB, slider, time);

  const save = button('mini sendb', '', 'Save as a file', async () => {
    save.disabled = true;
    save.textContent = 'Making the file…';
    try {
      const r = await fetch(`/api/timelapse/${entry.id}/file`);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The file could not be made.');
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement('a');
      a.href = url;
      a.download = `${nameOf(entry).replace(/[\\/:*?"<>|]/g, ' ')} time-lapse.webp`;
      d.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      toast(e.message, 7000);
    }
    save.disabled = false;
    save.textContent = 'Save as a file';
  });
  const keep = document.createElement('input');
  keep.type = 'checkbox';
  keep.checked = !!entry.keep;
  keep.onchange = async () => {
    try {
      await qpost('/api/timelapse/' + entry.id, { keep: keep.checked });
      entry.keep = keep.checked;
    } catch (e) {
      keep.checked = !keep.checked;
      toast(e.message, 6000);
    }
  };
  const keepL = document.createElement('label');
  keepL.className = 'scheck';
  keepL.append(keep, document.createTextNode('Keep'));
  keepL.title = 'Never cleared away to make room for newer ones';
  const acts = document.createElement('div');
  acts.className = 'tlacts';
  acts.append(keepL, save, button('mini', '', 'Close', () => d.close()));

  form.append(head, screen, controls, acts);
  d.append(form);
  document.body.append(d);

  d.addEventListener('keydown', (e) => {
    const onControl = e.target.matches('button, input');
    if (e.key === ' ' && !onControl) { e.preventDefault(); if (playing) pause(); else play(); }
    if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && e.target !== slider) {
      e.preventDefault();
      pause();
      show(at + (e.key === 'ArrowLeft' ? -1 : 1));
    }
  });
  d.addEventListener('click', (e) => { if (e.target === d) d.close(); });

  // Back closes the player and stays on the page.
  let pushed = true;
  history.pushState({ timelapse: 1 }, '', location.hash);
  const onBack = () => { pushed = false; d.close(); };
  window.addEventListener('popstate', onBack);
  d.addEventListener('close', () => {
    pause();
    window.removeEventListener('popstate', onBack);
    d.remove();
    if (pushed) history.back();
  });

  icon();
  d.showModal();
  fetchFrames().then(() => {
    keep.checked = !!lapse.keep;
    show(0);
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) play();
  }, (e) => { toast(e.message, 6000); d.close(); });
}

// ---------- Setup
export function timelapseCard({ el, section }) {
  const s = section('Time-lapses',
    'While a print runs, one camera picture a minute is kept, to play back afterwards on the Printed page and the History. '
    + 'Nothing is recorded without a camera. Backups leave them out unless you tick them there.');
  const body = el('div', {}, el('p', { class: 'sline' }, 'Loading…'));
  s.append(body);
  const fill = () => {
    const on = el('input', { type: 'checkbox', checked: !!cache.on });
    const keep = el('input', { type: 'number', min: '1', max: '500', step: '1', value: String(cache.keep), inputMode: 'numeric' });
    const save = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
    save.onclick = async () => {
      save.disabled = true;
      try {
        cache = await qpost('/api/timelapse', { on: on.checked, keep: Number(keep.value) });
        toast('Saved');
        fill();
      } catch (e) {
        toast(e.message, 6000);
        save.disabled = false;
      }
    };
    const n = cache.items.length;
    body.replaceChildren(
      el('div', { class: 'srow bkrow' }, el('label', { class: 'scheck' }, on, 'Record every print'),
        el('label', { class: 'sfield' }, el('span', {}, 'How many prints to keep'), keep), save),
      el('p', { class: 'snote' }, `${n === 1 ? '1 time-lapse' : `${n} time-lapses`}, ${fmtSize(cache.bytes) || '0 B'}. `
        + 'The oldest go first; one marked Keep stays.'));
  };
  loadTimelapses().then(fill);
  return s;
}
