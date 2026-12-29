// The Download menu of the Nameplate sheet, and "Save and queue".

import { $ } from './utils.js';
import { qpost, loadQueue, go } from './api.js';
import { toast } from './ui.js';

function show(open) {
  $('npFiles').hidden = !open;
  $('npDownload').setAttribute('aria-expanded', String(open));
}

async function fetchFile(kind, { key, name }) {
  const q = new URLSearchParams({ key, name });
  if (kind !== '3mf') q.set('kind', kind);
  if (kind === 'parts') q.set('tol', $('npTol').value);
  const r = await fetch(`/api/nameplate/${kind === '3mf' ? 'draft' : 'file'}?${q}`);
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.message || j.error || `The file could not be made (${r.status}).`);
  }
  const named = /filename\*=UTF-8''([^;]+)/.exec(r.headers.get('Content-Disposition') || '');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await r.blob());
  a.download = named ? decodeURIComponent(named[1]) : `nameplate.${kind}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

// draft() builds what the form says now and gives { key, name }, or null after saying why not.
export function initFiles(draft, fail) {
  $('npDownload').onclick = () => show($('npFiles').hidden);
  for (const b of $('npFiles').querySelectorAll('[data-kind]')) {
    b.onclick = async () => {
      const d = await draft();
      if (!d) return;
      try {
        await fetchFile(b.dataset.kind, d);
        show(false);
      } catch (e) {
        fail(e.message);
      }
    };
  }
}

export async function addToQueue(path, swaps) {
  const at = (swaps || []).map((z) => `${z} mm`).join(' and ');
  const note = at ? `One head: change filament at ${at}. The file asks the slicer to.` : '';
  try {
    const item = await qpost('/api/queue', { path, note });
    await loadQueue();
    go('#q/' + item.id);
    toast(at ? `Queued. Filament change at ${at}.` : 'Queued', 6000);
  } catch (e) {
    toast(`Saved, but not queued: ${e.message}`, 6000);
  }
}
