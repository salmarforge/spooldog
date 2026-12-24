// Your own picture for a model, folder or pack: the "Change picture..." sheet, a picture dropped on a card,
// and the offer on a queue card after a print got a photo.

import { $, enc, parentOf, baseName, thumbUrl, freshThumb } from './utils.js';
import { state, loadQueue } from './api.js';
import { toast, toastAction } from './ui.js';
import { itemsFor } from './planner.js';
import { refresh } from './tags.js';
import { leaveCloses } from './backcloses.js';

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') n.className = v;
    else if (k in n) n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids);
  return n;
}

async function getJson(url, opts) {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `The site did not answer (${r.status}).`);
  return j;
}

const post = (body) => getJson('/api/thumb/own', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

function show(path) {
  freshThumb(path);
  refresh();
}

async function apply(path, send, said = 'Picture changed') {
  let done;
  try { done = await send(); } catch (e) { toast(e.message, 6000); return false; }
  show(path);
  toastAction(said, 'Undo', async () => {
    try { await post({ undo: done.undo }); } catch (e) { toast(e.message, 6000); return; }
    show(path);
    toast('The old picture is back.');
  }, 8000);
  return true;
}

const upload = (path, file) => apply(path, () => getJson(`/api/thumb/own?path=${enc(path)}`, {
  method: 'POST', headers: { 'Content-Type': file.type || 'image/jpeg' }, body: file,
}));

export async function openPictureSheet(path, name) {
  const d = el('dialog', { class: 'dlg own-sheet' });
  const body = el('div', { class: 'own-body' }, el('p', {}, 'Looking for pictures…'));
  const inp = el('input', { type: 'file', accept: 'image/*', hidden: true });
  const up = el('button', { type: 'button', class: 'go', textContent: 'Upload a picture' });
  const back = el('button', { type: 'button', textContent: 'Back to the drawn one', hidden: true });
  const close = el('button', { type: 'button', textContent: 'Close' });
  d.append(el('form', { method: 'dialog' },
    el('h3', {}, 'Change picture'), el('p', { class: 'own-name' }, name),
    body, inp, el('div', { class: 'dbtns own-btns' }, back, close, up)));
  document.body.append(d);
  const pick = (send, said) => { d.close(); apply(path, send, said); };
  up.onclick = () => inp.click();
  inp.onchange = () => { const f = inp.files[0]; if (f) { d.close(); upload(path, f); } };
  back.onclick = () => pick(() => post({ path, clear: true }), 'Back to the drawn picture');
  close.onclick = () => d.close();
  d.onclick = (e) => { if (e.target === d) d.close(); };
  d.onclose = () => d.remove();
  d.showModal();
  leaveCloses(d);

  // The listing above says whether it has its own picture; its own listing and reference photos give choices.
  const list = (p) => getJson('/api/list?path=' + enc(p)).catch(() => ({}));
  const [above, refs] = await Promise.all([
    list(parentOf(path)), getJson('/api/refs?path=' + enc(path)).catch(() => ({})), loadQueue(),
  ]);
  const rows = ['folders', 'archives', 'models'].flatMap((k) => above[k] || []);
  const row = rows.find((r) => r.path === path);
  const isModel = (above.models || []).some((r) => r.path === path);
  const here = isModel ? above : await list(path);
  if (!d.isConnected) return;
  back.hidden = !(row && row.own_thumb);

  const seen = new Set([path]);
  const files = [...(refs.items || []), ...(here.pictures || [])].filter((p) => !seen.has(p.path) && seen.add(p.path));
  const photos = itemsFor(path).flatMap((it) => (it.log || []).filter((l) => l.photo)).reverse();
  const grid = (title, items) => el('section', {}, el('small', {}, title), el('div', { class: 'own-grid' }, ...items));
  const choice = (src, label, from) => {
    const b = el('button', { type: 'button', title: label }, el('img', { src, alt: label, loading: 'lazy' }));
    b.onclick = () => pick(() => post({ path, from }));
    return b;
  };
  body.innerHTML = '';
  if (files.length) {
    body.append(grid('Pictures with it', files.map((p) => choice(thumbUrl(p.path, p.v), p.name, { file: p.path }))));
  }
  if (photos.length) {
    body.append(grid('Your print photos', photos.map((l) => choice('/photo/' + l.photo, l.note || 'Photo of the print', { photo: l.photo }))));
  }
  if (!files.length && !photos.length) {
    body.append(el('p', {}, 'No pictures or print photos of it yet. Upload one from this device.'));
  }
}

// ------------------------------------------------------------------ A picture dropped on a card
let lit = null;

export function lightCard(card) {
  if (card === lit) return;
  if (lit) lit.classList.remove('droppic');
  lit = card;
  if (card) card.classList.add('droppic');
}

// The model, folder or pack card under a dragged single picture, or null.
export function cardForDrop(e) {
  const files = [...e.dataTransfer.items].filter((i) => i.kind === 'file');
  if (files.length !== 1 || !/^image\//.test(files[0].type)) return null;
  const top = document.elementsFromPoint(e.clientX, e.clientY).find((n) => !n.closest('#drop'));
  const card = top && top.closest('a.card[data-path]');
  if (!card || !/^(model|dir)$/.test(card.dataset.kind) || card.dataset.path.startsWith('@')) return null;
  return card;
}

export function dropOnCard(card, file) {
  lightCard(null);
  upload(card.dataset.path, file);
}

// ------------------------------------------------------------------ The offer on a queue card
const OFFERED = 'spooldog.picoffered';
const FRESH_MS = 7 * 24 * 3600 * 1000;
const offered = () => { try { return JSON.parse(localStorage.getItem(OFFERED)) || []; } catch { return []; } };
const settle = (id) => {
  try { localStorage.setItem(OFFERED, JSON.stringify([...offered(), id].slice(-500))); } catch { /* private window */ }
};

export function pictureOffer(it) {
  const last = (it.log || []).filter((l) => l.photo).pop();
  if (!it.path || it.own_thumb || !last || offered().includes(it.id)) return null;
  if (Date.now() - Date.parse(String(last.t).replace(' ', 'T')) > FRESH_MS) return null;
  const use = el('button', { type: 'button', class: 'mini', textContent: 'Use this photo as the model’s picture' });
  const no = el('button', { type: 'button', class: 'mini', textContent: 'No thanks' });
  const box = el('div', { class: 'own-offer' }, el('img', { src: '/photo/' + last.photo, alt: '' }), use, no);
  no.onclick = () => { settle(it.id); box.remove(); };
  use.onclick = async () => {
    use.disabled = true;
    if (await apply(it.path, () => post({ path: it.path, from: { photo: last.photo } }))) {
      settle(it.id);
      box.remove();
    } else use.disabled = false;
  };
  return box;
}

export function initOwnPictures(activeModel) {
  $('tPic').onclick = () => {
    const m = activeModel();
    if (m) openPictureSheet(m.path, baseName(m.path));
  };
}
