// Model viewer: opening, closing and stepping between models.

import { state, loadQueue, remember, forget, back } from '../api.js';
import { updateStar } from '../collections.js';
import { toast } from '../ui.js';
import { $, baseName, enc, srcHash, viewHash, dirHash, parentOf, isCad } from '../utils.js';
import { canMove } from '../move.js';
import { applyColours } from './colours.js';
import { setCut, setXray } from './cut.js';
import { disposeModel, updatePrevNext, loadModel, applyQueueItem, siblings, prefetchMesh } from './load.js';
import { setKeysOpen } from './menu.js';
import { takeWanted } from '../printcheck.js';
import { localChrome, stepLocal } from './local.js';
import { openPanel, refreshPanels, arHide } from './panels.js';
import { offerDelete } from './photos.js';
import { choosePlate, fetchPlates, hidePlates, plateHash, samePrint, showPlates } from './plates.js';
import { initGL, resize, loop, measureReset, setSpin, setMenuOpen, setMeasure } from './scene.js';
import { layout } from './size.js';
import { V, later } from './state.js';
import { viewerCanLine } from '../canprint.js';
import { viewerVersions } from '../versions.js';

// What openViewer({view: …}) can start at. "under" is the usual angle turned upside down, for a model whose
// interesting face is the one that sits on the bed (a face-down nameplate's flush letters).
const OPEN_VIEWS = {
  under: { dir: [-0.55, -1, -0.55], note: 'Looking at the underside — the face that prints against the bed' },
  // straight at a QR code on the back of a nameplate, without grid lines across it
};

function setDraftChrome(isDraft) {
  for (const id of ['tStar', 'tRefs', 'tAR', 'tQueue', 'tSimilar', 'tTags', 'tCredit', 'tMade', 'tPic', 'vtags']) {
    const el = $(id);
    if (el) el.hidden = isDraft;
  }
  if (isDraft) {
    for (const id of ['vdlAll', 'tOrig', 'tAddVer', 'tMove', 'tDelete', 'tDeleteNext', 'tOutcome', 'convertBtn', 'vprev', 'vnext', 'vcredit']) {
      const el = $(id);
      if (el) el.hidden = true;
    }
    $('vtags').innerHTML = '';
    if (V.openPane === 'refs' || V.openPane === 'queue' || V.openPane === 'similar') openPanel(null);
  }
}

// A CAD file is only looked at: nothing that queues, estimates or sends it, and one line that says why.
function setCadChrome(cad) {
  if (cad) for (const id of ['tQueue', 'tAR', 'tSimilar', 'tOutcome']) $(id).hidden = true;     // setDraftChrome shows them again
  $('vcad').hidden = !cad;
  $('vcad').textContent = cad ? 'Export it as 3MF or STL from your CAD program to print it.' : '';
  if (cad && (V.openPane === 'queue' || V.openPane === 'similar')) openPanel(null);
}

// ------------------------------------------------------------------ Open / close viewer
let localOpens = 0;
let localUrl = '';
let draftFile = null;      // the draft's title and download, for coming back to it from compare
export async function openViewer(path, opts = {}) {
  initGL();
  $('viewer').hidden = false;
  $('viewer').classList.remove('nomodel');
  resize();
  if (!V.running) { V.running = true; loop(); }
  const local = opts.local || null;      // a file from this device: a draft that is not in the library
  const draftKey = local ? 'local:' + (++localOpens) : (opts.draft || '');
  const isDraft = !!draftKey;
  V.localFile = local;
  if (localUrl) URL.revokeObjectURL(localUrl);
  localUrl = local ? URL.createObjectURL(local) : '';
  if (V.models[0] && (isDraft ? V.models[0].draft === draftKey : (!V.models[0].draft && V.models[0].path === path)) && !opts.queueItem) {
    if (isDraft) return;
    const there = V.plates.some((x) => x.n === opts.plate);
    if (opts.plate && V.plates.length && !there) toast(noPlate(opts.plate), 5000);
    choosePlate(there ? opts.plate : null);
    return;
  }
  if (V.stopCad) V.stopCad();
  V.draftClose = isDraft ? (typeof opts.onClose === 'function' ? opts.onClose : true) : null;
  V.openView = OPEN_VIEWS[opts.view] || null;
  V.path = isDraft ? '' : path;
  V.pendingQueueItem = isDraft ? null : (opts.queueItem || null);
  const qLoad = !isDraft && !V.pendingQueueItem && !state.queueData ? loadQueue() : null;
  const token = ++V.loadToken;
  setCut(false);
  setXray(false);
  setMeasure(false);
  setKeysOpen(false);
  for (const md of V.models) disposeModel(md);
  V.models = [];
  V.active = 0;
  $('vpills').hidden = true;
  hidePlates();
  $('viewer').classList.remove('gone');
  setDraftChrome(isDraft);
  setCadChrome((!isDraft || !!local) && isCad(path));
  localChrome(local);
  const displayName = isDraft ? (path || 'Nameplate.3mf') : baseName(path);
  const dlName = isDraft && !local ? (/\.3mf$/i.test(displayName) ? displayName : displayName + '.3mf') : displayName;
  const href = local ? localUrl : isDraft
    ? ('/api/nameplate/draft?key=' + enc(draftKey) + '&name=' + enc(dlName))
    : ('/raw?path=' + enc(path));
  draftFile = isDraft ? { title: displayName, href, name: dlName } : null;
  showFile(displayName, href, dlName);
  $('vdlAll').hidden = true;
  $('tAddVer').hidden = true;
  $('tDelete').hidden = $('tDeleteNext').hidden = true;
  $('tMove').hidden = isDraft || !canMove(path);
  V.unloadedPath = '';
  if (!isDraft) {
    $('vdlAll').href = '/api/bundle?path=' + enc(path);
    const job = ((state.queueData && state.queueData.items) || []).find((it) => it.path === path && it.source);
    $('tOrig').hidden = !job;
    if (job) $('tOrig').href = srcHash(job.source);
    updatePrevNext(path);
    remember(path);
  } else {
    $('tOrig').hidden = true;
  }
  $('vinfo').textContent = '';
  viewerVersions(isDraft ? '' : path);

  const plates = isDraft ? Promise.resolve([]) : fetchPlates(path);
  let plate = null;
  if (opts.plate && !isDraft) {      // a link to one plate: know that it is there before asking for its mesh
    $('vload').hidden = false;
    $('vmsg').textContent = 'Preparing…';
    const list = await plates;
    if (token !== V.loadToken) return;
    if (list.some((p) => p.n === opts.plate)) plate = opts.plate;
    else {
      toast(noPlate(opts.plate), 5000);
      if (opts.queueItem) V.pendingQueueItem = null;      // its size and colours are that plate's, not the whole file's
      if (/^#[mq]\//.test(location.hash)) history.replaceState(null, '', plateHash(path, null));
    }
  }
  viewerCanLine(isDraft ? '' : path, plate);

  let md;
  try {
    md = await loadModel(path, token, draftKey, local, plate);
  } catch (e) {
    const gone = e.code === 'not_found' || /not found/i.test(e.message);
    if (!isDraft && gone) forget(path);
    if (token === V.loadToken) {
      if (!isDraft && gone) { openPanel(null); $('viewer').classList.add('gone'); }     // nothing to queue, size or star
      $('vbar').hidden = true;
      $('vmsg').textContent = !isDraft && gone
        ? 'This file is not there any more. It may have been moved or renamed.'
        : 'Could not load this model: ' + e.message;
      const act = $('vloadAct');
      act.innerHTML = '';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'mini sendb';
      retry.textContent = 'Try again';
      retry.onclick = () => openViewer(path, opts);
      if (local) retry.hidden = true;
      const backBtn = document.createElement('button');
      backBtn.type = 'button';
      backBtn.className = 'mini';
      backBtn.textContent = 'Go back';
      backBtn.onclick = () => $('vclose').click();
      act.append(retry, backBtn);
      act.hidden = false;
      $('viewer').classList.add('nomodel');     // no tool has anything to work on
      openPanel(null);
      setMeasure(false);
      if (!isDraft) offerDelete(path, token);
    }
    return;
  }
  if (qLoad) await qLoad;
  if (!md || token !== V.loadToken) return;
  if (!isDraft) {
    if (!V.pendingQueueItem) {
      V.pendingQueueItem = ((state.queueData && state.queueData.items) || [])
        .find((i) => samePrint(i, md) && i.status !== 'printed') || null;
    }
    if (V.pendingQueueItem) {
      applyQueueItem(md, V.pendingQueueItem);
    } else {
      $('qnote').value = '';
      $('qcopies').value = 1;
    }
  }
  V.models = [md];
  V.scene.add(md.root);
  applyColours(md);
  layout(true, V.openView);
  if (V.openView && V.openView.note) toast(V.openView.note, 2600);
  $('vload').hidden = true;
  V.wantMark = isDraft ? null : takeWanted(path);
  if (V.wantMark && V.openPane !== 'queue') openPanel('queue');
  else refreshPanels();
  measureReset();
  if (!isDraft) updateStar(md.path);
  arHide();
  plates.then((list) => { if (V.models[0] === md) showPlates(list, md.plate); });
  if (md.cut) {
    $('vcad').hidden = false;
    $('vcad').textContent = 'This file is cut off, so part of the model is missing. Copy or download it again. ' + $('vcad').textContent;
  }
  if (md.cad) {
    if (md.partial) $('vcad').textContent = 'Some surfaces could not be read. ' + $('vcad').textContent;
    if (!local) import('./cad.js').then((m) => m.sendPicture(md)).catch(() => {});     // no picture, the card keeps its placeholder
  }

  if (!isDraft) {
    const sib = siblings();
    const si = sib.indexOf(path);
    if (si >= 0 && sib[si + 1]) {
      setTimeout(() => { if (V.models[0] && V.models[0].path === path) prefetchMesh(sib[si + 1]); }, 1500);
    }
  }
}

const noPlate = (n) => `Plate ${n} is not in this file any more.`;

function showFile(title, href, name) {
  $('vtitle').textContent = title;
  $('vdl').href = href;
  $('vdl').setAttribute('download', name);
}

// In compare, what is said about a model follows the one that is picked.
later.followActive = () => {
  const md = V.models[V.active];
  if (!md) return;
  setDraftChrome(!!md.draft);
  if (md.draft) {
    setCadChrome(!!V.localFile && isCad(md.path));
    localChrome(V.localFile);
    showFile(draftFile.title, draftFile.href, draftFile.name);
    viewerCanLine('');
    viewerVersions('');
    return;
  }
  localChrome(null);
  setCadChrome(isCad(md.path));
  $('tMove').hidden = !canMove(md.path);
  viewerCanLine(md.path, md.plate);
  viewerVersions(md.path);
  updateStar(md.path);
};

export function closeViewer() {
  if ($('viewer').hidden) return;
  $('viewer').hidden = true;
  V.running = false;
  V.loadToken++;
  if (V.stopCad) V.stopCad();
  V.draftClose = null;
  V.localFile = null;
  V.path = '';
  V.openView = null;
  setDraftChrome(false);
  localChrome(null);
  setSpin(false);
  setCut(false);
  setXray(false);
  setKeysOpen(false);
  openPanel(null);
  for (const md of V.models) disposeModel(md);
  V.models = [];
  V.pendingQueueItem = null;
  $('vpills').hidden = true;
  hidePlates();
  setMenuOpen(false);
  setMeasure(false);
  arHide();
}

export function stepModel(d) {
  if (V.localFile) { stepLocal(d); return; }
  if (!V.path) return;
  const s = siblings();
  const i = s.indexOf(V.path);
  if (i < 0 || !s[i + d]) return;
  history.replaceState(null, '', viewHash(s[i + d]));
  openViewer(s[i + d]);
}

export function wire() {
  $('vclose').onclick = () => {
    if (V.draftClose) {
      const cb = typeof V.draftClose === 'function' ? V.draftClose : null;
      closeViewer();
      if (cb) cb();
      return;
    }
    back(dirHash(parentOf(V.path)));
  };
  $('vprev').onclick = () => stepModel(-1);
  $('vnext').onclick = () => stepModel(1);
}
