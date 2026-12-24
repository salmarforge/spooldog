// What sits beside the models in a pack: its readme shown on top of the listing, guides (PDF) in the browser's own
// viewer, text files in a sheet, videos in a play card when Setup allows them. Other files download as before.

import { enc, cfg, fmtSize, ARCH_RE } from './utils.js';
import { svgIcon, toast } from './ui.js';
import { renderMarkdown } from './help.js';
import { leaveCloses } from './backcloses.js';

const PACK_AT = /^(.*?\.(?:zip|7z|rar|tar|tgz|tar\.gz))(?:\/|$)/i;
const raw = (p) => '/raw?path=' + enc(p);
const ext = (n) => (/\.([a-z0-9]+)$/i.exec(n) || ['', ''])[1].toLowerCase();
const isMd = (n) => /^(md|markdown)$/.test(ext(n));

// The pack a listing is in ('' when it is not in one).
export const packOf = (path) => (PACK_AT.exec(path || '') || ['', ''])[1];

// A file's kind as the server tells it; from the name when the server does not say.
export function kindOf(f) {
  if (f.kind) return f.kind;
  const x = ext(f.name);
  if (x === 'pdf') return 'pdf';
  if (/^(md|markdown|txt|text|nfo)$/.test(x) || /^(readme|licen[cs]e|copying)(\.|$)/i.test(f.name)) return 'text';
  if (/^(mp4|webm|mov|m4v)$/.test(x)) return 'video';
  return 'other';
}

function readmePath(data) {
  const pack = packOf(data.path);
  if (!pack) return '';
  if (data.readme) return data.readme.startsWith(pack + '/') ? data.readme : `${pack}/${data.readme}`;
  if ((data.files || []).some((f) => f.kind)) return '';        // the server tells, and there is none
  const f = (data.files || []).find((x) => /^read[\s_-]?me/i.test(x.name)) || (data.files || []).find((x) => isMd(x.name));
  return f ? f.path : '';
}

async function fetchText(path) {
  const r = await fetch(raw(path));
  if (!r.ok) throw new Error(r.status === 404 ? 'not found' : `error ${r.status}`);
  return r.text();
}

// Markdown links and pictures point at the pack's own files.
function rendered(text, path) {
  const art = document.createElement('article');
  art.className = 'help-doc pk-doc';
  if (!isMd(path)) {
    const pre = document.createElement('div');
    pre.className = 'pk-plain';
    pre.textContent = text;
    art.append(pre);
    return art;
  }
  const dir = path.slice(0, path.lastIndexOf('/'));
  // A picture from the internet would be fetched just by opening the pack: it shows as a link instead.
  const offsite = text.replace(/!\[([^\]]*)\]\(((?:https?:)?\/\/[^)\s]+)(?:\s+"[^"]*")?\)/gi, (m, alt, to) => {
    const name = alt.trim() || (/^(?:https?:)?\/\/([^/?#]+)/i.exec(to) || ['', 'the web'])[1];
    return `[Picture: ${name.replace(/[[\]]/g, '')}](${to.startsWith('//') ? 'https:' + to : to})`;
  });
  const fixed = offsite.replace(/(\]\()([^)\s]+)/g, (m, open, to) => {
    if (/^(https?:|mailto:|#)/i.test(to)) return m;
    const parts = [];
    for (const s of `${dir}/${to.replace(/^\.\//, '')}`.split('/')) {
      if (s === '..') parts.pop(); else if (s && s !== '.') parts.push(s);
    }
    return open + location.origin + raw(parts.join('/')).replace(/\(/g, '%28').replace(/\)/g, '%29');
  });
  art.append(renderMarkdown(fixed));
  for (const im of art.querySelectorAll('img')) {        // only the site's own pictures show
    if (new URL(im.getAttribute('src') || '', location.href).origin === location.origin) continue;
    const a = document.createElement('a');
    a.href = im.getAttribute('src');
    a.textContent = `Picture: ${im.alt || 'from the web'}`;
    im.replaceWith(a);
  }
  for (const a of art.querySelectorAll('a[href^="http"]')) { a.target = '_blank'; a.rel = 'noopener'; }
  return art;
}

// The readme on top of a pack's listing, folded to a few lines with Show all.
export function readmeBox(data) {
  const path = readmePath(data);
  if (!path) return null;
  const box = document.createElement('section');
  box.className = 'pk-readme';
  box.setAttribute('aria-label', 'Readme');
  const head = document.createElement('div');
  head.className = 'pk-rhead';
  const t = document.createElement('b');
  t.textContent = path.slice(path.lastIndexOf('/') + 1);
  head.append(svgIcon('doc', 16), t);
  const body = document.createElement('div');
  body.className = 'pk-rbody folded';
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'mini pk-more';
  more.textContent = 'Show all';
  more.hidden = true;
  more.setAttribute('aria-expanded', 'false');
  more.onclick = () => {
    const open = body.classList.toggle('folded');
    more.textContent = open ? 'Show all' : 'Show less';
    more.setAttribute('aria-expanded', String(!open));
  };
  box.append(head, body, more);
  fetchText(path).then((text) => {
    if (!box.isConnected && !box.parentNode) return;
    if (!text.trim()) { box.remove(); return; }
    body.append(rendered(text, path));
    requestAnimationFrame(() => { more.hidden = body.scrollHeight <= body.clientHeight + 4; if (more.hidden) body.classList.remove('folded'); });
  }).catch(() => box.remove());
  return box;
}

// A text file in a sheet, rendered.
export async function openText(f) {
  let text;
  try { text = await fetchText(f.path); } catch (e) { toast(`Could not open ${f.name} (${e.message}).`, 5000); return; }
  const d = document.createElement('dialog');
  d.className = 'dlg pk-sheet';
  d.setAttribute('aria-label', f.name);
  const form = document.createElement('form');
  form.method = 'dialog';
  const h = document.createElement('h3');
  h.textContent = f.name;
  const body = document.createElement('div');
  body.className = 'pk-sbody';
  body.append(rendered(text, f.path));
  const btns = document.createElement('div');
  btns.className = 'dbtns';
  const close = document.createElement('button');
  close.type = 'submit';
  close.textContent = 'Close';
  const dl = document.createElement('a');
  dl.className = 'go gs-dl';
  dl.href = raw(f.path);
  dl.download = f.name;
  dl.textContent = 'Download';
  btns.append(close, dl);
  form.append(h, body, btns);
  d.append(form);
  document.body.append(d);
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => d.remove();
  d.showModal();
  leaveCloses(d);
  close.focus();
}

function openVideo(f) {
  const d = document.createElement('dialog');
  d.className = 'dlg pk-sheet pk-video';
  d.setAttribute('aria-label', f.name);
  const form = document.createElement('form');
  form.method = 'dialog';
  const h = document.createElement('h3');
  h.textContent = f.name;
  const v = document.createElement('video');
  v.controls = true;
  v.preload = 'metadata';
  v.playsInline = true;
  v.src = raw(f.path);
  v.onerror = () => toast('This video does not play here. Download it to watch it.', 5000);
  const btns = document.createElement('div');
  btns.className = 'dbtns';
  const close = document.createElement('button');
  close.type = 'submit';
  close.textContent = 'Close';
  btns.append(close);
  form.append(h, v, btns);
  d.append(form);
  document.body.append(d);
  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => { v.pause(); v.removeAttribute('src'); d.remove(); };
  d.showModal();
  leaveCloses(d);
  v.play().catch(() => {});
}

const LABEL = { pdf: 'Guide · opens in a new tab', text: 'Text', video: 'Video' };

// One row per file of a listing: guides, text and videos open in the site, the rest download.
export function fileRows(files) {
  return files.map((f) => {
    const k = kindOf(f);
    const inPack = !!packOf(f.path) && !ARCH_RE.test(f.path);
    const a = document.createElement('a');
    a.href = raw(f.path);
    const ico = document.createElement('i');
    ico.className = 'pk-fi';
    const sp = document.createElement('span');
    sp.textContent = f.name;
    const sm = document.createElement('small');
    let label = fmtSize(f.size);
    if (k === 'pdf') {
      a.target = '_blank';
      a.rel = 'noopener';
      label = `${LABEL.pdf} · ${label}`;
      ico.append(svgIcon('doc', 18));
    } else if (k === 'text') {
      a.onclick = (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); openText(f); };
      ico.append(svgIcon('doc', 18));
    } else if (k === 'video' && inPack) {
      ico.append(svgIcon('play', 18));
      if (cfg.pack_videos) {
        a.classList.add('pk-play');
        label = `${LABEL.video} · ${label}`;
        a.onclick = (e) => { e.preventDefault(); openVideo(f); };
      } else {
        label = 'Video · turn on in Setup';
        a.title = 'Videos inside packs are off; turn them on in Setup.';
        a.onclick = (e) => { e.preventDefault(); toast('Videos inside packs are off. Turn them on in Setup, under Read-only libraries.', 5000); };
        a.href = '#s';
      }
    } else {
      ico.append(svgIcon('down', 18));
    }
    sm.textContent = label;
    a.append(ico, sp, sm);
    return a;
  });
}
