// Reminders to look after the printer: one line on Home when something is due, and on the Printer page one line that
// opens to the list, with Done, the hours between and a small history. Nothing here touches the printer.

import { $, hasPrinter } from './utils.js';
import { state, request, qpost } from './api.js';
import { dialog, sure, svgIcon, toast, toastAction } from './ui.js';

const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(Boolean));
  return e;
};
const button = (textContent, className, onclick) => el('button', { type: 'button', textContent, className, onclick });
const hours = (min) => (min > 0 && min < 60 ? 'under 1 h' : `${Math.floor(min / 60)} h`);
const day = (t) => new Date(t * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

const panel = el('section', { className: 'care' });     // kept between redraws, so it stays open while the page polls
panel.setAttribute('aria-label', 'Looking after the printer');
let open = false;
const logsOpen = new Set();
let drawn = '';

/** The line on Home: only there, and only when something is due. */
export function careLine() {
  const names = (state.printerData && state.printerData.care) || [];
  const home = ['', '#', '#/'].includes(location.hash);
  $('careline').hidden = !(home && hasPrinter() && names.length);
  $('carelineText').textContent = `Printer care due: ${names.join(', ')}`;
}

export function initCare() {
  $('careline').addEventListener('click', () => { open = true; drawn = ''; });
  window.addEventListener('hashchange', careLine);
}

export function carePanel() { return panel; }

export async function loadCare() {
  if (!hasPrinter()) return;
  try {
    const r = await request('/api/care');
    if (r.ok) draw(await r.json());
  } catch { /* keep what is there */ }
}

function draw(d) {
  const key = JSON.stringify(d);
  if (key === drawn) return;
  drawn = key;
  const due = d.tasks.filter((t) => t.due);
  if (state.printerData) state.printerData.care = due.map((t) => t.name);
  const next = d.tasks.map((t) => ({ t, left: t.every * 60 - t.since })).sort((a, b) => a.left - b.left)[0];
  const line = due.length ? `Printer care due: ${due.map((t) => t.name).join(', ')}`
    : next ? `Printer care: nothing due. Next: ${next.t.name}, in ${hours(next.left)} of printing` : 'Printer care: no reminders';
  const box = el('details', { open }, el('summary', {}, el('i', { className: 'caredot' + (due.length ? ' due' : '') }),
    el('span', { textContent: line }), svgIcon('chevRight', 16)),
  ...d.tasks.map(row),
  el('div', { className: 'carefoot' },
    el('small', { textContent: `${hours(d.minutes)} printed in all, counted from the finished jobs. These are only reminders.` }),
    button('Add a reminder', 'mini', () => edit(null))));
  box.ontoggle = () => { open = box.open; };
  panel.replaceChildren(box);
}

function row(t) {
  const last = t.log[0];
  const bar = el('i');
  bar.style.width = Math.min(100, t.since / (t.every * 0.6)) + '%';
  const r = el('div', { className: 'carerow' + (t.due ? ' due' : '') },
    el('div', { className: 'caretext' }, el('b', { textContent: t.name }),
      el('small', { textContent: `${hours(t.since)} printed ${last ? 'since ' + day(last.t) : 'so far'} · every ${t.every} h` }),
      el('div', { className: 'pbar' }, bar)),
    el('div', { className: 'careacts' }, act('Done', t, t.due ? 'mini sendb' : 'mini', () => done(t)), act('Change', t, 'mini', () => edit(t))));
  if (last) {
    const log = el('details', { className: 'carelog', open: logsOpen.has(t.id) },
      el('summary', { textContent: t.log.length === 1 ? 'Done once' : `Done ${t.log.length} times` }),
      el('ul', {}, ...t.log.map((l) => el('li', { textContent: `${day(l.t)}, after ${hours(l.min)} of printing` }))));
    log.ontoggle = () => { if (log.open) logsOpen.add(t.id); else logsOpen.delete(t.id); };
    r.append(log);
  }
  return r;
}

function act(text, t, cls, fn) {
  const b = button(text, cls, fn);
  b.setAttribute('aria-label', `${text}: ${t.name}`);
  return b;
}

async function send(t, body) {
  try {
    draw(await qpost('/api/care' + (t ? '/' + t.id : ''), body));
    return true;
  } catch (e) {
    toast(e.message, 6000);
    return false;
  }
}

async function done(t) {
  if (await send(t, { do: 'done' })) toastAction(`${t.name}: done`, 'Undo', () => send(t, { do: 'undo' }));
}

async function edit(t) {
  const name = el('input', { type: 'text', value: t ? t.name : '', maxLength: 60, required: true, autocomplete: 'off', placeholder: 'e.g. Change the filter' });
  const every = el('input', { type: 'number', min: '1', max: '10000', step: '1', required: true, value: t ? t.every : '100', inputMode: 'numeric' });
  const form = el('div', { className: 'careform' }, el('label', {}, 'What to do', name), el('label', {}, 'After how many hours of printing', every));
  let remove = false;
  if (t) {
    form.append(button('Remove this reminder', 'mini', (e) => { remove = true; e.target.closest('dialog').close(); }));
  }
  const said = await dialog({ title: t ? 'Change the reminder' : 'Add a reminder', body: form, ok: t ? 'Save' : 'Add',
    read: () => ({ name: name.value, every: Number(every.value) }) });
  if (remove) {
    if (await sure({ title: `Remove “${t.name}”?`, text: 'The reminder and its history go. You can add it again, counting from then.', ok: 'Remove', danger: true })) send(t, { do: 'remove' });
  } else if (said) {
    send(t, t ? { do: 'change', ...said } : said);
  }
}
