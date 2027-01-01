// Model viewer: reference photos, photos of prints and added versions.

import { state, qpost, uploadOne, hooks, go } from '../api.js';
import { askName } from '../queue.js';
import { logPhotos, openPhoto, svgIcon, sure, toast, toastAction } from '../ui.js';
import { enc, $, baseName, inSource, inLib, thumbUrl, parentOf, viewHash } from '../utils.js';
import { setMenuOpen } from './scene.js';
import { V, later } from './state.js';
import { stampText } from '../when.js';

async function loadRefs(md, fresh) {
  if (!fresh && state.refsCache.has(md.path)) return state.refsCache.get(md.path);
  let r = { dir: null, items: [], can_add: false };
  try {
    const res = await fetch('/api/refs?path=' + enc(md.path));
    const j = await res.json();
    if (!res.ok || !Array.isArray(j.items)) return r;
    r = j;
  } catch { return r; }
  state.refsCache.set(md.path, r);
  return r;
}

export async function refsBadge() {
  const md = V.models[V.active];
  if (!md || md.draft) return;
  const r = await loadRefs(md);
  if (V.models[V.active] === md) {
    $('vtitle').textContent = baseName(md.path);
    $('vdl').href = '/raw?path=' + enc(md.path);
    $('vdl').setAttribute('download', baseName(md.path));
    $('vdlAll').href = '/api/bundle?path=' + enc(md.path);
    $('tRefs').textContent = photosLabel(md, r);
    $('vdlAll').hidden = !r.items.length;
    const ro = inSource(md.path);
    $('tAddVer').hidden = !r.can_add || ro;
    $('tDelete').hidden = $('tDeleteNext').hidden = !canDelete(md.path, r);
  }
}

const canDelete = (path, r) => r.can_add && !/\.(zip|7z|rar|tar|tgz|tar\.gz)\//i.test(path) && !inLib(path) && !inSource(path);

// A file that would not load can still be deleted; a missing one gets no can_add from the server.
export async function offerDelete(path, token) {
  const r = await loadRefs({ path }, true);
  if (token !== V.loadToken || !canDelete(path, r)) return;
  V.unloadedPath = path;
  $('tDelete').hidden = $('tDeleteNext').hidden = false;
}

// Photos taken of this exact file when it was printed (the camera's and the user's own), newest print first.
// One plate shown: its own prints and those of the whole file.
function printPics(md) {
  const items = ((state.queueData && state.queueData.items) || []).filter((it) => (it.path === md.path || it.source === md.path) && (!md.plate || !it.plate || it.plate === md.plate));
  return items.reverse().flatMap((it) => logPhotos(it).map((x) => ({ ...x, plate: md.plate ? null : it.plate })));
}
const photosLabel = (md, r) => { const n = r.items.length + printPics(md).length; return n ? `Photos · ${n}` : 'Photos'; };

function buildPrintPics(md) {
  const box = $('printPics');
  box.innerHTML = '';
  const set = printPics(md);
  if (!set.length) return;
  const h = document.createElement('div');
  h.className = 'refs-h';
  h.textContent = `Photos of the print · ${set.length}`;
  const g = document.createElement('div');
  g.className = 'refs-row';
  for (const x of set) {
    const w = document.createElement('div');
    w.className = 'refit';
    const im = document.createElement('img');
    im.loading = 'lazy';
    im.src = x.p;
    im.alt = x.note || 'Photo of the print';
    im.title = [x.plate ? `Plate ${x.plate}` : '', stampText(x.t), stampText(x.note)].filter(Boolean).join(' · ');
    im.onclick = () => openPhoto(x.p, set);
    w.append(im);
    g.append(w);
  }
  box.append(h, g);
}

export async function buildRefsPane(fresh) {
  const md = V.models[V.active];
  if (!md) return;
  const r = await loadRefs(md, fresh);
  if (V.models[V.active] !== md) return;
  buildPrintPics(md);
  const refSet = r.items.map((it) => ({ p: it.path, note: it.name }));
  $('tRefs').textContent = photosLabel(md, r);
  $('vdlAll').hidden = !r.items.length;
  $('refsHead').textContent = r.items.length ? 'Reference photos for this project' : 'No reference photos yet';
  const ro = inSource(md.path);
  const g = $('refsGrid');
  g.innerHTML = '';
  for (const it of r.items) {
    const w = document.createElement('div');
    w.className = 'refit';
    const im = document.createElement('img');
    im.loading = 'lazy';
    im.src = thumbUrl(it.path, it.v);
    im.alt = it.name;
    im.title = it.name;
    im.onclick = () => openPhoto(it.path, refSet);
    w.append(im);
    if (r.can_add && !ro) {
      const x = document.createElement('button');
      x.type = 'button';
      x.title = 'Remove this photo';
      x.setAttribute('aria-label', 'Remove this photo');
      x.append(svgIcon('close', 12));
      x.onclick = async () => {
        if (!await sure({
          title: 'Remove this photo?',
          text: `“${it.name}” is deleted from this project’s reference photos.`,
          ok: 'Remove',
          danger: true,
        })) return;
        try { await qpost('/api/refs?path=' + enc(md.path) + '&file=' + enc(it.path), null, 'DELETE'); }
        catch (e) { toast(e.message, 5000); }
        state.refsCache.clear();
        buildRefsPane(true);
      };
      w.append(x);
    }
    g.append(w);
  }
  $('refsAdd').hidden = !r.can_add || ro;
  $('refsHint').textContent = ro
    ? 'This folder is only read by Spooldog, so reference photos can’t be added here.'
    : !r.dir
      ? 'This file is not in a project folder yet, so photos can’t be attached to it.'
      : `Pictures of how it should look: box art or a painted example. Every version of this model shares them${askName() ? `, and Ask ${askName()} looks at them` : ''}. You can also drop or paste pictures here. Kept in ${r.dir}.`;
}

export async function addRefs(files) {
  const md = V.models[V.active];
  const pics = [...files].filter((f) => /^image\//.test(f.type) || /\.(jpe?g|png|webp|gif|heic)$/i.test(f.name));
  if (!md || !pics.length || inSource(md.path)) return;
  let done = 0;
  const failed = [];
  for (const f of pics) {
    toast(`Adding photo ${done + 1} of ${pics.length}…`, 60000);
    try {
      const r = await fetch('/api/refs?path=' + enc(md.path) + '&name=' + enc(f.name || 'pasted picture'), { method: 'POST', body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || 'not saved');
      done++;
    } catch (e) { failed.push(`${f.name}: ${e.message}`); }
  }
  toast(
    failed.length ? 'Not added: ' + failed.join('; ') : `Added ${done} reference photo${done === 1 ? '' : 's'}.`,
    failed.length ? 8000 : 3000,
  );
  state.refsCache.clear();
  if (V.models[V.active] === md) {
    if (V.openPane !== 'refs') later.openPanel('refs');
    else buildRefsPane(true);
  }
}

export async function addVersion(file) {
  const md = V.models[V.active];
  if (!md || !file || inSource(md.path)) return;
  try {
    const r = await uploadOne(file, (p) => toast(`Adding ${file.name}… ${Math.round(p * 100)} %`, 60000), md.path);
    if (state.current === parentOf(r.path)) hooks.showDir(state.current);
    toastAction(`Added ${r.name} to this project. It shares the project’s reference photos.`, 'Open it', () => go(viewHash(r.path)), 8000);
  } catch (e) { toast('Not added: ' + e.message, 8000); }
}

export function wire() {
  $('tAddVer').onclick = () => { setMenuOpen(false); $('verIn').value = ''; $('verIn').click(); };
  $('verIn').onchange = () => { if ($('verIn').files.length) addVersion($('verIn').files[0]); };
  $('refsAdd').onclick = () => { $('refsIn').value = ''; $('refsIn').click(); };
  $('refsIn').onchange = () => { if ($('refsIn').files.length) addRefs($('refsIn').files); };
  window.addEventListener('paste', (e) => {
    const md = V.models[V.active];
    if ($('viewer').hidden || V.openPane !== 'refs' || !e.clipboardData || (md && inSource(md.path))) return;
    const pics = [...e.clipboardData.files].filter((f) => /^image\//.test(f.type));
    if (pics.length) { e.preventDefault(); addRefs(pics); }
  });
}
