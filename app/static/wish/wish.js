// The wish page: browse, ask for a print, follow your wish. It can do nothing else (the server sees to that).

const $ = (id) => document.getElementById(id);
const enc = encodeURIComponent;
const SAID = { asked: 'Asked', ok: 'OK, in line', printing: 'Printing now', done: 'Done', no: 'Not this time' };

let offset = 0;
let colours = [];
let chosen = null;
let token = 0;
let failed = false;     // the models did not arrive: asked again when there is a connection

function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(Boolean));
  return e;
}

async function api(url, body) {
  let r;
  try {
    r = await fetch(url, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    throw new Error('No connection. Try again when you are back on your home network.');
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || 'That did not work. Try again in a moment.');
  return j;
}

const thumb = (m) => el('img', { src: `/thumb?path=${enc(m.path)}&v=${enc(m.v || '')}`, alt: '', loading: 'lazy' });

async function load(fresh) {
  const mine = ++token;
  if (fresh) offset = 0;
  try {
    const j = await api(`/api/models?q=${enc($('q').value.trim())}&offset=${offset}`);
    if (mine !== token) return;
    failed = false;
    if (fresh) $('grid').replaceChildren();
    for (const m of j.models) {
      const b = el('button', { type: 'button', className: 'card' }, thumb(m), el('b', { textContent: m.title }),
        el('small', { textContent: m.folder }));
      b.onclick = () => open(m, b.querySelector('img').src);
      $('grid').append(el('li', {}, b));
    }
    offset += j.models.length;
    $('more').hidden = offset >= j.total;
    $('msg').textContent = j.total ? '' : $('q').value.trim() ? 'Nothing found. Try another word.' : 'No models here yet.';
  } catch (e) {
    if (mine !== token) return;
    failed = true;
    $('msg').textContent = e.message;
  }
}

async function follow() {
  let j;
  try { j = await api('/api/wishes'); } catch { return; }
  colours = j.colours;
  $('mine').hidden = !j.wishes.length;
  $('wishes').replaceChildren(...j.wishes.map((w) => {
    const pic = w.photo ? el('img', { src: `/photo?id=${w.id}`, alt: `Photo of the finished ${w.title}` }) : thumb(w);
    if (w.state === 'no') pic.classList.add('dim');
    return el('li', {}, w.photo ? el('a', { href: pic.src, target: '_blank', rel: 'noopener' }, pic) : pic,
      el('div', {}, el('b', { textContent: w.title }),
        el('small', { textContent: `${w.who}${w.colour ? ` · ${w.colour.name}` : ''}` })),
      el('span', { className: `state ${w.state}`, textContent: SAID[w.state] }));
  }));
}

function swatch(c, i) {
  const input = el('input', { type: 'radio', name: 'colour', value: String(i), checked: i < 0 });
  const dot = el('i');
  if (c) dot.style.background = c.hex;
  else dot.className = 'any';
  return el('label', {}, input, dot, el('span', { textContent: c ? c.name : 'Any colour' }));
}

function open(m, src) {
  chosen = m;
  $('askPic').src = src;
  $('askTitle').textContent = m.title;
  $('askErr').textContent = '';
  $('colours').replaceChildren($('colours').firstElementChild, swatch(null, -1), ...colours.map(swatch));
  $('colours').hidden = !colours.length;
  try { $('who').value = localStorage.getItem('wish.who') || ''; } catch { /* private mode */ }
  $('send').disabled = false;
  $('ask').showModal();
}

$('form').onsubmit = async (ev) => {
  ev.preventDefault();
  const who = $('who').value.trim();
  const i = Number(new FormData($('form')).get('colour') ?? -1);
  $('send').disabled = true;
  try {
    await api('/api/wishes', { path: chosen.path, who, colour: colours[i] || null });
    try { localStorage.setItem('wish.who', who); } catch { /* private mode */ }
    $('ask').close();
    await follow();
    $('mine').scrollIntoView({ behavior: 'smooth' });
  } catch (e) {
    $('askErr').textContent = e.message;
    $('send').disabled = false;
  }
};

$('cancel').onclick = () => $('ask').close();
$('more').onclick = () => load(false);
let typing;
$('q').oninput = () => { clearTimeout(typing); typing = setTimeout(() => load(true), 250); };
const again = () => { if (failed) load(true); follow(); };
window.addEventListener('online', again);
setInterval(() => { if (!document.hidden) again(); }, 20000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) again(); });
follow();
load(true);
