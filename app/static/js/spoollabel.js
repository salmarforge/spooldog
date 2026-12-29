// Spool labels: the "Print a label" dialog, and the page a label's code opens (#l/<code>).

import { $, cfg, swatchBg, hasPrinter } from './utils.js';
import { qpost, loadFilaments, state } from './api.js';
import { backCloses, leaveCloses } from './backcloses.js';
import { toast, emptyState, errorState, skeletonRows } from './ui.js';
import { sameSpool, weighSpool, leftText, dayText } from './filaments.js';
import { tagForSpool } from './nameplate.js';

const SIZES = [
  ['50x30', '50 × 30 mm label'], ['40x30', '40 × 30 mm label'], ['62x29', '62 × 29 mm label'],
  ['89x36', '89 × 36 mm label'], ['a4', 'A4 paper, to cut out'], ['letter', 'Letter paper, to cut out'],
];
const SIZE_KEY = 'spooldog.labelSize';

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const button = (cls, text, onClick) => {
  const b = el('button', cls, text);
  b.type = 'button';
  b.onclick = onClick;
  return b;
};

// The spool's code, made and written into the list the first time. Spoolman spools go by their id.
async function codeOf(f) {
  if (f.spoolman_id != null) return `sm${f.spoolman_id}`;
  if (f['label code']) return f['label code'];
  state.filaments = await qpost('/api/filaments', { op: 'code', line: f.line, was: { colour: f.colour, hex: f.hex } });
  return (state.filaments.filaments.find((x) => x.line === f.line) || {})['label code'];
}

export async function labelDialog(f) {
  let code;
  try {
    code = await codeOf(f);
  } catch (e) {
    toast(e.message, 5000);
    return;
  }
  const d = el('dialog', 'dlg lbl-dlg');
  const form = el('form');
  form.method = 'dialog';
  form.append(el('h3', null, `Label for ${f.colour}`));

  const field = (label, input) => {
    const l = el('label', 'lbl-field');
    l.append(el('span', null, label), input);
    form.append(l);
    return input;
  };
  const size = field('Size', el('select'));
  for (const [v, name] of SIZES) size.append(new Option(name, v));
  size.value = localStorage.getItem(SIZE_KEY) || '50x30';
  if (!size.value) size.value = '50x30';
  const address = field('The code opens', el('input'));
  address.type = 'text';
  address.inputMode = 'url';
  address.autocomplete = 'off';
  address.autocapitalize = 'off';
  address.spellcheck = false;
  address.value = cfg.siteUrl || location.origin;
  const note = el('p', 'lbl-note');
  note.setAttribute('role', 'status');
  form.append(note);

  const img = el('img', 'lbl-preview');
  img.alt = `The label: ${f.colour}, ${f.material}, with a QR code`;
  form.append(img);

  const src = (format) => `/api/spool-label?code=${code}&size=${size.value}&format=${format}&at=${encodeURIComponent(cfg.siteUrl || '')}`;
  const link = (cls, text, format) => {
    const a = el('a', cls, text);
    a.target = '_blank';
    a.rel = 'noopener';
    a.dataset.format = format;
    return a;
  };
  const pdf = link('lbl-go', 'Open PDF to print', 'pdf');
  const png = link('lbl-alt', 'Picture (PNG)', 'png');
  const tag = button('lbl-alt', 'As a two-colour tag', () => {
    // the box's own step back comes first, or it would undo the way to the tag
    window.addEventListener('popstate', () => tagForSpool(f, `${cfg.siteUrl}/#l/${code}`), { once: true });
    d.close();
  });
  const actions = el('div', 'lbl-actions');
  actions.append(pdf, png, tag);
  form.append(actions);

  const show = () => {
    const local = /^https?:\/\/(localhost|127\.)/i.test(cfg.siteUrl || '');
    note.textContent = local ? 'A phone can’t open a “localhost” address. Use the one the phone opens the site with.' : '';
    img.hidden = actions.hidden = !cfg.siteUrl;
    if (!cfg.siteUrl) return;
    img.src = src('png');
    for (const a of [pdf, png]) a.href = src(a.dataset.format);
    fetch(src('check')).then((r) => r.json()).then(({ lost }) => {
      if (lost && !local) note.textContent = `This label can’t draw some letters (${lost}); they print as “?”.`;
    }).catch(() => {});
  };
  const saveAddress = async () => {
    const u = address.value.trim();
    if (u === cfg.siteUrl) { show(); return; }
    try {
      Object.assign(cfg, await qpost('/api/settings', { siteUrl: u }));
      address.value = cfg.siteUrl;
      show();
    } catch (e) {
      note.textContent = e.message;
      img.hidden = actions.hidden = true;
    }
  };
  size.onchange = () => { localStorage.setItem(SIZE_KEY, size.value); show(); };
  address.onchange = saveAddress;
  form.onsubmit = (e) => { e.preventDefault(); saveAddress(); };

  const btns = el('div', 'dbtns');
  btns.append(button(null, 'Close', () => d.close()));
  form.append(btns);
  d.append(form);
  document.body.append(d);
  d.showModal();
  leaveCloses(d);
  // Back closes this box only: a spool's form under it keeps what was typed
  const forgetBack = backCloses(() => d.close());
  d.onclose = () => { d.remove(); forgetBack(); };
  await saveAddress();
}

// ------------------------------------------------------------------ The page a label opens
export async function openSpoolPage(code) {
  const here = () => location.hash === `#l/${code}`;
  $('fil').hidden = false;
  $('filAddBtn').hidden = true;
  $('filTitle').textContent = 'Spool';
  const body = $('filBody');
  body.dataset.view = 'spool';
  body.innerHTML = '';
  body.append(skeletonRows(3));
  const data = await loadFilaments(true);
  if (!here()) return;
  body.innerHTML = '';
  if (!data || data.error) {
    body.append(errorState('Could not load the filament list right now.', () => openSpoolPage(code)));
    return;
  }
  const f = (data.filaments || []).find((x) => (x.spoolman_id != null ? `sm${x.spoolman_id}` : x['label code']) === code);
  const all = el('a', 'spage-all', 'All spools');
  all.href = '#f';
  if (!f) {
    body.append(emptyState({ icon: 'model', title: 'No spool has this code', text: 'It may have been removed from the list.' }), all);
    return;
  }

  const page = el('div', 'spage');
  const top = el('div', 'spage-top');
  const sw = el('i');
  sw.style.background = swatchBg(f.hex, f.hex2);
  const names = el('div');
  names.append(el('h2', null, f.colour),
    el('p', null, [f.brand, f.material, f.finish === 'plain' ? '' : f.finish, f.spool].filter(Boolean).join(' · ')));
  top.append(sw, names);
  page.append(top);

  const facts = f.out ? 'Used up'
    : [leftText(f) || 'Amount left not known', f.weighed ? `weighed ${dayText(f.weighed.on)}` : ''].filter(Boolean).join(' · ');
  page.append(el('p', 'spage-left', facts));
  if (!f.out && 'empty_hint' in f) {
    page.append(button('spage-weigh', 'Weigh it', async () => { if (await weighSpool(f)) openSpoolPage(code); }));
  }

  const heads = (data.printer && data.printer.heads) || [];
  if (!f.out && hasPrinter()) {
    page.append(el('h3', null, 'Which head is it on?'));
    if (!heads.length) page.append(el('p', 'spage-note', 'The printer isn’t answering, so this can’t be said right now.'));
    const grid = el('div', 'spage-heads');
    for (const h of heads) {
      const m = h.match;
      const on = !!(h.present && m && m.spool && m.sure !== false && sameSpool(m.spool, f));
      const b = button(on ? 'on' : null, null, async () => {
        const spool = f.spoolman_id != null ? { spoolman_id: f.spoolman_id }
          : { line: f.line, colour: f.colour, brand: f.brand, material: f.material };
        try {
          await qpost(`/api/printer/heads/${h.head}/spool`, { spool }, 'PUT');
          toast(`Head ${h.head}: ${f.colour}`);
          openSpoolPage(code);
        } catch (e) {
          toast(e.message, 5000);
        }
      });
      b.disabled = !h.present;
      b.setAttribute('aria-pressed', String(on));
      const now = !h.present ? 'empty' : on ? 'this spool' : m && m.spool ? m.spool.colour : 'another spool';
      b.append(el('b', null, `Head ${h.head}`), el('small', null, now));
      grid.append(b);
    }
    page.append(grid);
  }

  page.append(button('spage-label mini', 'Print a label', () => labelDialog(f)), all);
  body.append(page);
}
