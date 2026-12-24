// The welcome card on Home for a folder Spooldog has never seen. Not a modal: the library stays visible under it.
// Reads GET /api/firstrun; "Use these folders as categories" saves through /api/settings; nothing is moved or renamed.
// Its last step opens the library's showcase model in the viewer with a one-time hint over it (showViewerTip).

import { cfg, $, viewHash } from './utils.js';
import { state, go, qpost } from './api.js';
import { toast } from './ui.js';
import { saysEmptyWrongly } from './uploadmsg.js';

const SEEN = 'spooldog.welcome.later';
const TIP_SEEN = 'spooldog.viewer.tip';
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const useFoldersLabel = (n) => (n === 1 ? 'Use this folder as a category' : 'Use these folders as categories');
export const nowCategories = (n) => (n === 1 ? '1 folder is now a category.' : `${n} folders are now categories.`);

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...kids.filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}

function btn(label, onclick, cls = 'mini') {
  return el('button', { type: 'button', className: cls, textContent: label, onclick });
}

function setupLink() {
  const a = el('a', { href: '#s', textContent: 'Setup' });
  a.onclick = (e) => { e.preventDefault(); go('#s'); };
  return a;
}

// The hint over the viewer after the welcome: once per browser, gone on tap, after a while or when the viewer closes.
export function showViewerTip() {
  const tip = $('vtip');
  try { if (localStorage.getItem(TIP_SEEN)) return; localStorage.setItem(TIP_SEEN, '1'); } catch { /* ignore */ }
  let t = 0;
  const hide = () => {
    clearTimeout(t);
    tip.hidden = true;
    removeEventListener('hashchange', away);
  };
  const away = () => { if (!location.hash.startsWith('#m/')) hide(); };
  tip.onclick = hide;
  addEventListener('hashchange', away);
  t = setTimeout(hide, 14000);
  tip.hidden = false;
}

// Last step: the welcome won't come back, and a model opens in the viewer with the hint over it.
function lookButton(f, card) {
  return btn('Look at a model in 3D', async () => {
    try { await qpost('/api/firstrun/dismiss', {}); } catch { /* the model still opens; the card may come back */ }
    card.remove();
    go(viewHash(f.showcase));
    showViewerTip();
  }, 'mini on');
}

function build(f, card) {
  const loose = f.loose || 0;
  const empty = !f.models && !loose;
  const kids = [el('h2', { textContent: 'Welcome to Spooldog' })];
  const close = () => {
    card.parentElement?.querySelectorAll(':scope > .empty-state').forEach((e) => { e.hidden = false; });
    card.remove();
  };
  const look = !empty && !f.indexing && f.showcase;

  if (f.indexing) {
    kids.push(el('p', { className: 'wl-line', textContent: 'Still looking through your folder…' }));
  } else if (empty) {
    kids.push(el('p', { className: 'wl-line', textContent: 'Your library is empty so far.' }));
    if (f.write && f.write !== 'ok') kids.push(el('p', { className: 'wl-sub', textContent:
      'To add models, put them in the models folder. They show up here by themselves.' }));
    else kids.push(el('p', { className: 'wl-sub' },
      'To add models, put them in the models folder, or use the ',
      el('b', { textContent: '+' }),
      ' button (Add files) in the top right to upload. They show up here by themselves.'));
  } else {
    const withModels = f.folders.filter((x) => x.models).length;
    kids.push(el('p', { className: 'wl-line', textContent:
      `Found ${plural(f.models, 'model', 'models')}`
      + (f.projects ? ` in ${plural(f.projects, 'project', 'projects')}` : '')
      + (withModels ? `${f.projects ? ',' : ' in'} ${plural(withModels, 'folder with models', 'folders with models')}` : '') + '.' }));
    if (f.demo) kids.push(el('p', { className: 'wl-sub', textContent:
      'This is a demo library: every model in it is made up, so try anything.' }));
    if (f.projects) kids.push(el('p', { className: 'wl-sub', textContent:
      'A project is a folder with models, pictures and notes for one thing you print.' }));
    if (f.folders.length) {
      const ul = el('ul', { className: 'wl-folders' });
      for (const x of f.folders) {
        ul.append(el('li', {}, el('b', { textContent: x.name }),
          el('small', { textContent: ` ${plural(x.models, 'model', 'models')}` + (x.projects ? ` · ${plural(x.projects, 'project', 'projects')}` : '') })));
      }
      kids.push(ul);
    }
    if (loose) {
      kids.push(el('p', { className: 'wl-sub', textContent:
        `${plural(loose, 'loose model', 'loose models')} sit${loose === 1 ? 's' : ''} directly in your library folder, not in a category. ${loose === 1 ? 'It appears' : 'They appear'} on Home under “New uploads” and in “Models”. Nothing is moved or renamed.` }));
    }
    if (!f.folders.length) {
      kids.push(el('p', { className: 'wl-sub', textContent:
        'To sort things into categories, make folders in your library (one per kind of thing) and put your projects in them.' }));
    }
  }

  if (f.write === 'owner') kids.push(el('p', { className: 'wl-err', textContent:
    'Spooldog can look at your models folder but may not write to it, so adding and filing files will not work. '
    + 'Make the folder writable for the user the container runs as, or start the container as the folder’s owner '
    + '(--user, or user: in Compose).' }));
  if (f.write === 'readonly') kids.push(el('p', { className: 'wl-sub', textContent:
    'Your models folder is mounted read-only: Spooldog only looks, and never adds, moves or renames anything in it.' }));
  const row = el('div', { className: 'wl-actions' });
  const msg = el('p', { className: 'wl-err', role: 'alert', hidden: true });
  if (!empty && !f.indexing && f.folders.length && !f.configured) {
    const use = btn(useFoldersLabel(f.folders.length), async () => {
      use.disabled = true;
      msg.hidden = true;
      try {
        const r = await qpost('/api/settings', { categories: f.folders.map((x) => ({ name: x.name })) });
        Object.assign(cfg, r);
        state.uploadsData = null;
        card.innerHTML = '';
        card.append(el('h2', { textContent: 'Done' }),
          el('p', { className: 'wl-line', textContent: nowCategories(f.folders.length) }),
          el('p', { className: 'wl-sub' }, 'Next, in ', setupLink(), ' you can start a catalog of your projects. Everything here can be changed there.'),
          el('div', { className: 'wl-actions' }, look && lookButton(f, card), btn('Open Setup', () => go('#s')), btn('Close', close)));
      } catch (e) {
        use.disabled = false;
        msg.textContent = `That did not work: ${e.message}`;
        msg.hidden = false;
      }
    }, 'mini on');
    row.append(use);
  } else if (look) {
    row.append(lookButton(f, card));
  }
  row.append(btn('Not now', () => { try { sessionStorage.setItem(SEEN, '1'); } catch { /* ignore */ } close(); }));
  row.append(btn('Don’t show again', async () => {
    try { await qpost('/api/firstrun/dismiss', {}); } catch (e) { toast(e.message, 4000); return; }
    close();
  }));
  kids.push(row, msg);
  kids.push(el('p', { className: 'wl-sub wl-foot' }, 'Everything here can be changed in ', setupLink(), '.'));
  card.append(...kids);
  return empty;
}

// Puts the card at the top of `main` when the server says to show it. Returns nothing; failures are silent.
export async function showWelcome(main, listed = 0) {
  try { if (sessionStorage.getItem(SEEN)) return; } catch { /* ignore */ }
  let f;
  try {
    const r = await fetch('/api/firstrun');
    if (!r.ok) return;
    f = await r.json();
  } catch { return; }
  if (!f.show || !main.isConnected || saysEmptyWrongly(f, listed)) return;
  const card = el('section', { className: 'scard welcome', id: 'welcome' });
  card.setAttribute('aria-label', 'Welcome');
  const empty = build(f, card);
  main.prepend(card);
  if (empty) main.querySelectorAll(':scope > .empty-state').forEach((e) => { e.hidden = true; });
}
