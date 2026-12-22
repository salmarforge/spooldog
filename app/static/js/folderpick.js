// Picking a folder of the library: a search field, the likely places, then every category and its projects.
import { inSource, inLib, parentOf, ARCH_RE, enc } from './utils.js';
import { state } from './api.js';
import { svgIcon } from './ui.js';

const LIKELY = 5;

export const shownPath = (p) => p.split('/').join(' / ');

async function get(url) {
  const r = await fetch(url);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

const closed = (p) => inSource(p) || inLib(p) || ARCH_RE.test(p);

// forPath: what is being filed. moving: the paths that move (none of them, nor anything in them, is offered).
// here(path): true where everything already is. onPick(path) is called for a tap on a folder.
export function folderPick({ forPath = '', moving = [], here = () => false, onPick }) {
  const el = document.createElement('div');
  el.className = 'fpick';
  const search = document.createElement('input');
  search.type = 'search';
  search.placeholder = 'Search folders';
  search.autocomplete = 'off';
  search.setAttribute('aria-label', 'Search folders');
  search.setAttribute('enterkeyhint', 'search');
  const list = document.createElement('div');
  list.className = 'fpick-list';
  el.append(search, list);

  let picked = '';
  let likely = null;
  let cats = null;
  let failed = '';
  const open = new Map();     // category -> its project folders, or null while they are read
  let token = 0;
  let timer = 0;

  const offered = (p) => !closed(p) && !moving.some((m) => p === m || p.startsWith(m + '/'));

  const mark = () => {
    for (const b of list.querySelectorAll('button[data-to]')) b.setAttribute('aria-pressed', String(b.dataset.to === picked));
  };

  function row(path, label, sub, { child = false, expanded } = {}) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fprow' + (child ? ' child' : '');
    const i = document.createElement('i');
    i.append(svgIcon('folder', 18));
    const name = document.createElement('span');
    name.className = 'fpname';
    name.textContent = label;
    b.append(i, name);
    const already = expanded === undefined && here(path);
    if (sub || already) {
      const s = document.createElement('small');
      s.textContent = already ? 'It is here' : sub;
      b.append(s);
    }
    if (expanded !== undefined) {
      b.setAttribute('aria-expanded', String(expanded));
      b.dataset.cat = path;
      const c = document.createElement('b');
      c.textContent = expanded ? '▾' : '▸';
      c.setAttribute('aria-hidden', 'true');
      b.append(c);
      b.onclick = () => toggle(path);
    } else {
      b.dataset.to = path;
      b.disabled = already;
      b.onclick = () => { picked = path; mark(); onPick(path); };
    }
    return b;
  }

  const head = (text) => {
    const h = document.createElement('h4');
    h.textContent = text;
    return h;
  };
  const note = (text) => {
    const p = document.createElement('p');
    p.textContent = text;
    return p;
  };

  function draw() {
    const at = document.activeElement && list.contains(document.activeElement) ? document.activeElement.dataset : null;
    const key = at && (at.cat ? `[data-cat="${CSS.escape(at.cat)}"]` : at.to ? `[data-to="${CSS.escape(at.to)}"]` : '');
    const out = [];
    const q = search.value.trim();
    if (failed) out.push(note(failed));
    else if (!likely || (!q && !cats)) out.push(note('Loading folders…'));
    else if (q) {
      if (!likely.length) out.push(note('No folder has that name.'));
      out.push(...likely.map((t) => row(t.path, t.label, shownPath(t.in))));
    } else {
      if (likely.length) out.push(head('Likely places'), ...likely.slice(0, LIKELY).map((t) => row(t.path, t.label, shownPath(t.in))));
      out.push(head('All folders'));
      for (const c of cats) {
        const isOpen = open.has(c.path);
        out.push(row(c.path, c.name, '', { expanded: isOpen }));
        if (!isOpen) continue;
        out.push(row(c.path, `Directly in ${c.name}`, '', { child: true }));
        const subs = open.get(c.path);
        if (!subs) out.push(note('Loading…'));
        else out.push(...subs.map((f) => row(f.path, f.name, '', { child: true })));
      }
    }
    list.replaceChildren(...out);
    mark();
    if (key) list.querySelector(key)?.focus();
  }

  async function toggle(cat) {
    if (open.has(cat)) { open.delete(cat); draw(); return; }
    open.set(cat, null);
    draw();
    let subs = [];
    try {
      const d = await get('/api/list?path=' + enc(cat));
      subs = d.path === cat ? d.folders.filter((f) => offered(f.path) && !/^(source|references)$/i.test(f.name)) : [];
    } catch { /* the category itself can still be picked */ }
    if (!open.has(cat)) return;
    open.set(cat, subs);
    draw();
  }

  async function load() {
    const t = ++token;
    const q = search.value.trim();
    failed = '';
    try {
      const d = await get(`/api/move/targets?q=${enc(q)}&for=${enc(forPath)}`);
      if (!cats) {
        const root = await get('/api/list?path=');
        cats = root.folders.filter((f) => !f.source && offered(f.path));
      }
      if (t !== token) return;
      likely = d.targets.filter((x) => offered(x.path) && !here(x.path));
    } catch (e) {
      if (t !== token) return;
      failed = `Could not read the folders (${e.message}).`;
    }
    draw();
  }

  search.oninput = () => { clearTimeout(timer); timer = setTimeout(load, 200); };
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target === search) {
      e.preventDefault();
      list.querySelector('button[data-to]:not(:disabled)')?.click();
      return;
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const items = [search, ...list.querySelectorAll('button:not(:disabled)')];
    const i = items.indexOf(document.activeElement);
    const next = items[i + (e.key === 'ArrowDown' ? 1 : -1)];
    if (next) { e.preventDefault(); next.focus(); }
  });

  // The folder above the current one opens by itself, so a neighbour is one tap away.
  const start = forPath.split('/')[0];
  if (start && parentOf(forPath) && offered(start) && state.write !== 'readonly') toggle(start);
  load();
  return { el, search };
}
