// The Download menu of the Nameplate sheet, and "Save and queue".

import { $ } from './utils.js';
import { qpost, loadQueue, go } from './api.js';
import { toast } from './ui.js';

function show(open) {
  $('npFiles').hidden = !open;
  $('npDownload').setAttribute('aria-expanded', String(open));
}

// The press-in parts and OpenSCAD are made from one nameplate, so Many names does not offer them.
export function offerFiles(many) {
  for (const e of $('npFiles').querySelectorAll('[data-kind="parts"], [data-kind="scad"], label')) e.hidden = many;
}

function give(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

async function fetchFile(kind, { key, name }) {
  const r = await fetch(`/api/nameplate/${kind === '3mf' ? 'draft' : 'stl'}?${new URLSearchParams({ key, name })}`);
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.message || j.error || `The file could not be made (${r.status}).`);
  }
  const named = /filename\*=UTF-8''([^;]+)/.exec(r.headers.get('Content-Disposition') || '');
  give(await r.blob(), named ? decodeURIComponent(named[1]) : `nameplate.${kind}`);
}

// draft() has the server keep what the form says now and gives { key, name }; make(kind, tolerance) builds a file
// here and gives { file, name }. Both give null after saying why not.
export function initFiles(draft, make, fail) {
  $('npDownload').onclick = () => show($('npFiles').hidden);
  for (const b of $('npFiles').querySelectorAll('[data-kind]')) {
    const kind = b.dataset.kind;
    b.onclick = async () => {
      try {
        if (kind === 'parts' || kind === 'scad') {
          const tol = Math.min(0.5, Math.max(0, Number($('npTol').value) || 0));
          const made = await make(kind, tol);
          if (!made) return;
          give(made.file, made.name + (kind === 'parts' ? ' parts.zip' : '.scad'));
          if (made.paint) toast('The text on the back is cut into the plate: fill it with paint. It has no loose letters.', 8000);
        } else {
          const d = await draft();
          if (!d) return;
          await fetchFile(kind, d);
        }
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
