// An original and the versions made from it: the line on their cards, in the 3D view and the side panel, and
// the "Made from..." sheet that links them by hand (/api/versions).
import { thumbUrl, viewHash, baseName, parentOf, stem, enc, ROOT_NAME } from './utils.js';
import { toast, toastAction } from './ui.js';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = (d) => {
  if (!d) return '';
  const [y, m, n] = d.split('-').map(Number);
  return `${n} ${MONTHS[m - 1]}` + (y === new Date().getFullYear() ? '' : ` ${y}`);
};
const count = (n) => `${n} version${n === 1 ? '' : 's'}`;
const folderOf = (p) => parentOf(p).split('/').join(' / ') || ROOT_NAME;

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...kids);
  return e;
}

async function getJson(url, body) {
  const r = await fetch(url, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `The site answered ${r.status}.`);
  return j;
}

// ------------------------------------------------------------------ Every link, for the cards
let links = {};
let readAt = 0;
let reading = null;

function refresh() {
  reading ||= getJson('/api/versions')
    .then((d) => { links = d.links || {}; })
    .catch(() => { /* the cards keep what they had */ })
    .finally(() => { readAt = Date.now(); reading = null; paint(); });
  return reading;
}

function summary(path, made) {
  const lines = [];
  if (made.length) {
    const printed = made.filter((m) => m.printed).length;
    lines.push(count(made.length), [day(made.map((m) => m.date).sort().pop()),
      !printed ? 'not printed' : made.length === 1 ? 'printed' : `${printed} printed`].filter(Boolean).join(' · '));
  }
  if (links[path]) lines.push(`Made from ${stem(links[path].of)}`);
  return lines;
}

function paint() {
  const made = new Map();
  for (const x of Object.values(links)) made.set(x.of, [...(made.get(x.of) || []), x]);
  for (const a of document.querySelectorAll('#list a.card[data-path]')) {
    const path = a.dataset.path;
    const lines = summary(path, made.get(path) || []);
    const key = lines.join('\n');
    const old = a.querySelector(':scope > .vchip');
    if ((old ? old.dataset.key : '') === key) continue;     // nothing to change: the observer stays quiet
    old?.remove();
    if (!key) continue;
    const chip = el('span', { className: 'vchip' }, ...lines.map((t) => el('span', {}, t)));
    chip.dataset.key = key;
    chip.setAttribute('role', 'button');
    chip.onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      openVersionsSheet(path, a.querySelector('.name')?.textContent || stem(path));
    };
    a.append(chip);
  }
}

// ------------------------------------------------------------------ The 3D view and the side panel
let viewing = '';

export async function viewerVersions(path) {
  viewing = path;
  const b = document.getElementById('vmade');
  b.hidden = true;
  if (!path) return;
  const d = await getJson('/api/versions?path=' + enc(path)).catch(() => null);
  if (!d || viewing !== path) return;
  const text = [d.versions.length ? count(d.versions.length) : '', d.of ? `Made from ${stem(d.of.path)}` : ''].filter(Boolean).join(' · ');
  b.textContent = text;
  b.hidden = !text;
  b.onclick = () => openVersionsSheet(path, baseName(path));
}

export function versionsBlock(box, path, live) {
  window.addEventListener('versions-changed', () => { if (live()) versionsBlock(box, path, live); }, { once: true });
  getJson('/api/versions?path=' + enc(path)).then((d) => {
    if (!live()) return;
    const link = (r, text) => el('a', { href: viewHash(r.path), textContent: text });
    const out = [];
    if (d.of) out.push(el('div', { className: 'dp-hist' }, 'Made from ', link(d.of, stem(d.of.path))));
    for (const r of d.versions) {
      out.push(el('div', { className: 'dp-hist' }, link(r, stem(r.path)),
        ` · ${day(r.date)} · ${r.printed ? 'Printed' : 'Not printed'}`));
    }
    const more = el('button', { type: 'button', className: 'mini', textContent: 'Made from…' });
    more.onclick = () => openVersionsSheet(path, baseName(path));
    box.replaceChildren(...out, more);
  }).catch(() => { if (live()) box.textContent = 'Could not load'; });
}

// ------------------------------------------------------------------ "Made from..."
function changed() {
  refresh();
  if (viewing) viewerVersions(viewing);
  window.dispatchEvent(new Event('versions-changed'));
}

export async function changeVersions(body, said) {
  let done;
  try { done = await getJson('/api/versions', body); } catch (e) { toast(e.message, 6000); return false; }
  changed();
  toastAction(said, 'Undo', async () => {
    try { await getJson('/api/versions', { undo: done.undo }); } catch (e) { toast(e.message, 6000); return; }
    changed();
    toast('Put back as it was.');
  }, 8000);
  return true;
}

export async function openVersionsSheet(path, name) {
  const d = el('dialog', { className: 'dlg made-sheet' });
  const body = el('div', { className: 'made-body' }, el('p', {}, 'Reading…'));
  const close = el('button', { type: 'button', textContent: 'Close' });
  d.append(el('form', { method: 'dialog' },
    el('h3', {}, 'Made from…'), el('p', { className: 'own-name' }, name),
    body, el('div', { className: 'dbtns' }, close)));
  document.body.append(d);
  const shut = () => d.close();
  window.addEventListener('hashchange', shut);
  d.onclose = () => { window.removeEventListener('hashchange', shut); d.remove(); };
  close.onclick = shut;
  d.onclick = (e) => { if (e.target === d) shut(); };
  d.addEventListener('keydown', (e) => { if (e.key === 'Escape') e.stopPropagation(); });
  d.querySelector('form').onsubmit = (e) => e.preventDefault();
  d.showModal();

  let fam;
  try { fam = await getJson('/api/versions?path=' + enc(path)); } catch (e) { body.replaceChildren(el('p', {}, e.message)); return; }

  const act = (change, said) => { shut(); changeVersions(change, said); };
  const thumb = (r) => el('img', { src: thumbUrl(r.path, r.v), alt: '', loading: 'lazy', onerror() { this.style.visibility = 'hidden'; } });
  const row = (r, unlinked) => {
    const off = el('button', { type: 'button', className: 'mini', textContent: 'Unlink' });
    off.setAttribute('aria-label', `Unlink ${stem(unlinked)}`);
    off.onclick = () => act({ path: unlinked, of: '' }, 'Unlinked.');
    return el('div', { className: 'made-row' }, thumb(r),
      el('a', { href: viewHash(r.path), onclick: () => { if (location.hash === viewHash(r.path)) shut(); } },
        el('b', {}, stem(r.path)),
        el('small', {}, `${folderOf(r.path)} · ${day(r.date)} · ${r.printed ? 'Printed' : 'Not printed'}`)),
      off);
  };

  const out = [];
  if (fam.of) out.push(el('h4', {}, 'Made from'), row(fam.of, path));
  if (fam.versions.length) out.push(el('h4', {}, count(fam.versions.length)), ...fam.versions.map((r) => row(r, r.path)));

  const search = el('input', { type: 'search', placeholder: 'Search by name', autocomplete: 'off' });
  search.setAttribute('aria-label', 'Search for the file it was made from');
  const found = el('div', { className: 'made-found' });
  const taken = new Set([path, fam.of?.path, ...fam.versions.map((r) => r.path)]);
  // With nothing typed: names like this one, without the "(2)" or "v2" a copy tends to get.
  const guess = stem(path).replace(/(\s*\([^)]*\)|[ _-]+(v\d+|copy|new|converted.*))+$/i, '');
  let token = 0;
  let timer = 0;
  const load = async () => {
    const t = ++token;
    const q = search.value.trim();
    let rows;
    try {
      rows = (await getJson('/api/search?q=' + enc(q || guess))).results.filter((r) => r.kind === 'model' && !taken.has(r.path));
    } catch (e) { found.replaceChildren(el('p', {}, e.message)); return; }
    if (t !== token) return;
    found.replaceChildren(...rows.slice(0, 30).map((r) => {
      const b = el('button', { type: 'button', className: 'made-row' }, thumb(r),
        el('span', {}, el('b', {}, stem(r.path)), el('small', {}, folderOf(r.path))));
      b.onclick = () => act({ path, of: r.path }, `Linked: made from ${stem(r.path)}.`);
      return b;
    }));
    if (!rows.length) found.append(el('p', {}, q ? 'No model has that name.' : 'Type a name to find the original.'));
  };
  search.oninput = () => { clearTimeout(timer); timer = setTimeout(load, 200); };
  const pick = el('div', { className: 'made-pick' }, el('h4', {}, fam.of ? 'Made from another file' : 'Pick the file it was made from'), search, found);
  if (fam.of) {
    const other = el('button', { type: 'button', className: 'mini', textContent: 'Pick another original' });
    other.onclick = () => { other.replaceWith(pick); load(); search.focus(); };
    out.push(other);
  } else {
    out.push(pick);
    load();
  }
  body.replaceChildren(...out);
}

export function initVersions(activeModel) {
  document.getElementById('tMade').onclick = () => {
    const m = activeModel();
    if (m) openVersionsSheet(m.path, baseName(m.path));
  };
  const list = document.getElementById('list');
  let waiting = 0;
  new MutationObserver(() => {
    cancelAnimationFrame(waiting);
    waiting = requestAnimationFrame(() => {
      if (!list.querySelector('a.card[data-path]')) return;
      paint();
      if (Date.now() - readAt > 3000) refresh();
    });
  }).observe(list, { childList: true, subtree: true });
}
