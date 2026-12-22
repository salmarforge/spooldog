// Deleting one library file from the 3D view or the picture preview: the question, the request and the Undo toast.
import { baseName } from './utils.js';
import { qpost, hooks, go } from './api.js';
import { sure, toast, toastAction } from './ui.js';

let skipQuestion = false;     // ticked in the question; lasts until the page is loaded again

export async function askDelete(path, warning = '') {
  const queued = hooks.queueItem(path);     // the server would refuse after the question
  if (queued) {
    toastAction('This file is in the print queue. Take it out of the queue first.', 'Open in the queue', () => go('#q/' + queued.id), 9000);
    return false;
  }
  if (skipQuestion) return true;
  const tick = document.createElement('input');
  tick.type = 'checkbox';
  const label = document.createElement('label');
  label.className = 'dchk';
  label.append(tick, 'Don\u2019t ask again during this visit');
  const ok = await sure({
    title: 'Delete this file?',
    quote: baseName(path),
    text: warning + 'It stays in the library\u2019s .trash folder for 30 days and can be brought back from there, then it is gone for good.',
    body: label,
    ok: 'Delete',
    danger: true,
  });
  if (ok && tick.checked) skipQuestion = true;
  return !!ok;
}

// -> the trash answer, or null with the server's reason shown.
export async function trashFile(path) {
  try {
    return await qpost('/api/delete', { path });
  } catch (e) {
    toast(e.message, 7000);
    return null;
  }
}

export function offerUndo(r, after) {
  toastAction('Deleted.', 'Undo', async () => {
    try {
      await qpost('/api/delete', { undo: true, trash: r.trash, was: r.was });
      toast('Put back.');
      await after();
    } catch (e) { toast(e.message, 6000); }
  }, 10000);
}
