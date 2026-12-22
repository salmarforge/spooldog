// The wish list on the main site: waiting wishes get an OK or a No at the top of the queue; Setup switches the page on.

import { cfg, enc } from './utils.js';
import { qpost } from './api.js';
import { sure, toast } from './ui.js';

const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(Boolean));
  return e;
};

const button = (textContent, className, onclick) => el('button', { type: 'button', textContent, className, onclick });

export async function wishCard(after) {
  let rows;
  try { rows = (await (await fetch('/api/wishes')).json()).wishes || []; } catch { return null; }
  if (!rows.length) return null;
  const answer = async (w, what) => {
    try {
      await qpost('/api/wishes/' + w.id, { do: what });
      toast(what === 'ok' ? 'Added to the queue' : what === 'no' ? 'Answered: not this time' : 'Removed');
    } catch (e) { toast(e.message, 6000); }
    after();
  };
  const row = (w, ...acts) => {
    const dot = w.colour && el('i', { className: 'wishdot' });
    if (dot) dot.style.background = w.colour.hex;
    return el('div', { className: 'wishrow' },
      el('img', { src: '/thumb?path=' + enc(w.path), alt: '', loading: 'lazy' }),
      el('div', { className: 'wishtext' }, el('b', { textContent: w.title }),
        el('small', {}, `${w.who} asked`, dot, w.colour && w.colour.name)),
      el('div', { className: 'wishacts' }, ...acts));
  };
  const waiting = rows.filter((w) => w.state === 'asked').reverse();
  const older = rows.filter((w) => w.state !== 'asked');
  const box = el('section', { className: 'wishbox' });
  if (waiting.length) {
    box.append(el('h2', { textContent: `Wishes waiting for your OK (${waiting.length})` }),
      ...waiting.map((w) => row(w,
        button('OK, queue it', 'mini sendb', () => answer(w, 'ok')),
        button('No', 'mini', () => answer(w, 'no')))));
  }
  if (older.length) {
    const said = { ok: 'in the queue', printing: 'printing', done: 'done', no: 'not this time' };
    box.append(el('details', { className: 'wishold' }, el('summary', { textContent: `Answered wishes (${older.length})` }),
      ...older.map((w) => row(w, el('span', { textContent: said[w.state] }),
        button('Remove', 'mini', async () => {
          if (await sure({ title: 'Remove this wish?', text: 'It leaves the wish page. The queue and your files stay as they are.', ok: 'Remove', danger: true })) answer(w, 'remove');
        })))));
  }
  return box;
}

export function wishSetupCard({ el: h, section, save, render }) {
  const s = section('Wish page', 'A simple page for others at home: they browse, ask for a print and follow it. Each wish waits for your OK in the Queue. From that page nothing else can be changed.');
  if (!cfg.wishPort) {
    s.append(h('p', { class: 'sline' }, 'This install has the wish page turned off (PRINTS_WISH_PORT is 0).'));
    return s;
  }
  const on = h('input', { type: 'checkbox', checked: !!cfg.wishPage });
  on.onchange = async () => { if (await save({ wishPage: on.checked }, on.checked ? 'Wish page is on' : 'Wish page is off')) render(); };
  s.append(h('label', { class: 'wishsw' }, on, h('span', {}, 'Let others at home make wishes')));
  if (cfg.wishPage) {
    const url = cfg.wishUrl || `http://${location.hostname}:${cfg.wishPort}/`;
    s.append(h('p', { class: 'sline' }, 'Its address: ', h('a', { class: 'doclink', href: url, target: '_blank', rel: 'noopener', textContent: url })));
    s.append(h('p', { class: 'sintro' }, `If it does not open, port ${cfg.wishPort} is not published by this install yet. Give others only this address: the main site has no password.`));
  }
  return s;
}
