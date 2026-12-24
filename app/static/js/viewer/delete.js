// Model viewer: moving and deleting the shown file.

import { state, forget, hooks } from '../api.js';
import { askDelete, trashFile, offerUndo } from '../filedelete.js';
import { parentOf, viewHash, dirHash, $, enc } from '../utils.js';
import { siblings, updatePrevNext } from './load.js';
import { openViewer, closeViewer } from './open.js';
import { setMenuOpen } from './scene.js';
import { V, shownModel } from './state.js';
import { openMove } from '../move.js';

// ------------------------------------------------------------------ Delete
let deleting = false;

async function deleteShown(goNext) {
  setMenuOpen(false);
  if (V.models[V.active] && V.models[V.active].draft) return;
  const path = V.models[V.active] ? V.models[V.active].path : V.unloadedPath;
  if (!path || deleting) return;
  deleting = true;
  try {
    const printed = state.queueData && state.queueData.items.some((i) => i.path === path && i.status === 'printed');
    if (!await askDelete(path, printed ? 'You printed this version: its entry under Printed stays, but will no longer open the model. ' : '')) return;
    const dir = parentOf(path);
    if (goNext && !siblings().includes(path)) await listFolder(dir);
    const r = await trashFile(path);
    if (!r) return;
    forget(path);
    const list = state.lastList;
    const at = list && list.models ? list.models.findIndex((m) => m.path === path) : -1;
    const entry = at >= 0 ? list.models.splice(at, 1)[0] : null;
    const next = goNext && entry ? (list.models[at] || list.models[at - 1]) : null;
    if (next) {
      // the grid behind still shows the file: have it read again on the way back
      if (state.searchMode) showCard(path, false);
      else state.current = null;
      history.replaceState(null, '', viewHash(next.path));
      openViewer(next.path);
    } else {
      history.replaceState(null, '', dirHash(dir));
      closeViewer();
      state.current = null;
      hooks.route();
    }
    offerUndo(r, () => {
      if (entry) {
        list.models.splice(at, 0, entry);
        if (!$('viewer').hidden && V.models[0] && !V.models[0].draft) updatePrevNext(V.models[0].path);
      }
      showCard(path, true);
      if ($('viewer').hidden) {
        if (state.current === dir) return hooks.showDir(dir);
      } else if (!state.searchMode) state.current = null;
    });
  } finally { deleting = false; }
}

function showCard(path, on) {
  const card = document.querySelector(`#list [data-path="${CSS.escape(path)}"]`);
  if (card) card.style.display = on ? '' : 'none';
}

// Opened from a link or the queue, the arrows have no list: read the file's own folder.
async function listFolder(dir) {
  try {
    const r = await fetch('/api/list?path=' + enc(dir));
    if (r.ok) state.lastList = await r.json();
  } catch { /* the delete still works, the view just closes */ }
}

export function wire() {
  $('tMove').onclick = () => { setMenuOpen(false); openMove([shownModel()]); };
  $('tDelete').onclick = () => deleteShown(false);
  $('tDeleteNext').onclick = () => deleteShown(true);
}
