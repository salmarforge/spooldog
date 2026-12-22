// AI suggestions, the page side: the Setup card, "Suggest tags" on a model, and the description on screen.

import { $, cfg } from './utils.js';
import { go, qpost } from './api.js';
import { toast, toastAction } from './ui.js';

const POLL = 1500;
const WAIT = 240000;    // longer than the server's own retries on a failing address

export const aiOn = () => !!(cfg.ai && cfg.ai.on && cfg.ai.url && cfg.ai.model);

async function status() {
  const r = await fetch('/api/ai');
  if (!r.ok) throw new Error(`Request failed (${r.status})`);
  return r.json();
}

const approvals = () => go('#a');
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

export async function suggestFor(path) {
  try {
    let s = await qpost('/api/ai', { suggest: [path] });
    if (s.today >= s.cap) { toast('Today’s limit is reached.', 5000); return; }
    toastAction('Asking for suggestions…', 'Approvals', approvals);
    const until = Date.now() + WAIT;
    while (s.state === 'working' && Date.now() < until) {
      await pause(POLL);
      s = await status();
    }
    if (s.state === 'working') return;
    if (s.state !== 'capped' && s.message) toast(s.message, 7000);     // 'capped': this one used the last request
    else toastAction(cfg.ai.auto ? 'Suggestions added' : 'Suggestions are in Approvals', 'Approvals', approvals, 8000);
  } catch (e) {
    toast(e.message, 6000);
  }
}

function stateLine(s) {
  if (s.state === 'working') return 'Working…';
  if (s.state === 'capped') return 'Today’s limit is reached.';
  if (s.state === 'failed') return `Stopped. ${s.message}`;
  return s.message || 'Not running.';
}

function runBlock(el) {
  const box = el('div', { class: 'airun' });
  const counts = el('p', { class: 'sline' });
  const said = el('p', { class: 'sline smsg', role: 'status' }, 'Loading…');
  const all = el('button', { type: 'button', class: 'mini sendb', textContent: 'Suggest for all', disabled: true });
  const stop = el('button', { type: 'button', class: 'mini', textContent: 'Stop', hidden: true });
  const see = el('button', { type: 'button', class: 'mini', textContent: 'Approvals', onclick: approvals });
  box.append(counts, said, el('div', { class: 'sacts' }, all, stop, see));
  let timer = 0;
  const show = (s) => {
    counts.textContent = `${s.left === 1 ? '1 model has' : `${s.left} models have`} no tags · ${s.today} of ${s.cap} requests used today`;
    said.className = 'sline smsg' + (s.state === 'failed' || s.state === 'capped' ? ' warn' : '');
    said.textContent = stateLine(s);
    all.disabled = s.state === 'working' || !s.left;
    stop.hidden = s.state !== 'working';
    clearTimeout(timer);
    if (s.state === 'working') timer = setTimeout(() => { if (box.isConnected && !$('setup').hidden) load(); }, POLL);
  };
  const failed = (e) => { said.className = 'sline smsg warn'; said.textContent = e.message; };
  const load = () => status().then(show, failed);
  all.onclick = async () => {
    all.disabled = true;
    try {
      const s = await qpost('/api/ai', { run: true });
      show(s);
      if (s.state === 'idle' && !s.message) said.textContent = 'Nothing new to ask about. Models already asked about are left out.';
    } catch (e) { failed(e); }
  };
  stop.onclick = () => qpost('/api/ai', { run: false }).then(show, failed);
  load();
  return box;
}

export function aiCard({ el, section, save, render }) {
  const ai = cfg.ai || {};
  const s = section('AI suggestions',
    'Suggests tags and a short description for your models, and where a new upload goes when filing can’t tell. While it is on, the address below '
    + 'is sent a model’s name, its folder names, catalog words and tags, and its thumbnail if ticked (for a new upload also your category and '
    + 'project names); never the model file. Nothing is sent while it is off (Test sends one short greeting).');
  const field = (label, input, hint) => el('label', { class: 'sfield' }, el('span', {}, label), input, hint && el('small', {}, hint));
  const check = (input, label) => el('label', { class: 'scheck' }, input, label);
  const typed = { autocomplete: 'off', spellcheck: false, autocapitalize: 'off' };
  const on = el('input', { type: 'checkbox', checked: !!ai.on });
  const url = el('input', { type: 'text', value: ai.url || '', inputMode: 'url', ...typed });
  const model = el('input', { type: 'text', value: ai.model || '', ...typed });
  const key = el('input', { type: 'password', autocomplete: 'new-password', placeholder: ai.has_key ? 'A key is saved' : 'Only if the address asks for one' });
  const cap = el('input', { type: 'number', min: '0', max: '10000', step: '1', inputMode: 'numeric', value: String(ai.daily_cap ?? 50) });
  const pictures = el('input', { type: 'checkbox', checked: ai.pictures !== false });
  const auto = el('input', { type: 'checkbox', checked: !!ai.auto });
  const said = el('p', { class: 'sline smsg', role: 'status' });

  const test = el('button', { type: 'button', class: 'mini', textContent: 'Test' });
  test.onclick = async () => {
    test.disabled = true;
    said.className = 'sline smsg';
    said.textContent = 'Asking…';
    try {
      const r = await qpost('/api/ai/test', { url: url.value.trim(), model: model.value.trim(), api_key: key.value.trim() });
      said.className = 'sline smsg ' + (r.ok ? 'ok' : 'warn');
      said.textContent = r.message;
    } catch (e) {
      said.className = 'sline smsg warn';
      said.textContent = e.message;
    }
    test.disabled = false;
  };
  const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
  saveB.onclick = async () => {
    const body = {
      on: on.checked, url: url.value.trim(), model: model.value.trim(),
      daily_cap: Math.round(Number(cap.value)), pictures: pictures.checked, auto: auto.checked,
    };
    if (body.on && !(body.url && body.model)) { toast('Give the address and the name of the model first.'); return; }
    if (key.value.trim()) body.api_key = key.value.trim();
    if (await save({ ai: body }, body.on ? 'AI suggestions on' : 'Saved, AI suggestions are off')) render();
  };

  const saved = ai.has_key && el('p', { class: 'sline' }, 'A key is saved. ', el('button', {
    type: 'button', class: 'mini', textContent: 'Remove',
    onclick: async () => { if (await save({ ai: { api_key: '' } }, 'Key removed')) render(); },
  }));
  s.append(
    check(on, 'Suggest tags, descriptions and where to file uploads'),
    field('Address', url, 'Any OpenAI-compatible address works, also one at home.'),
    field('Model name', model),
    field('Key', key),
    ...(saved ? [saved] : []),
    field('At most so many requests a day', cap),
    el('div', {}, check(pictures, 'Send the picture')),
    el('div', {}, check(auto, 'Accept suggestions by itself')),
    el('div', { class: 'sacts' }, test, saveB), said,
  );
  if (aiOn()) s.append(runBlock(el));
  return s;
}

// A model's description with its small editor. `flush()` saves what is still being typed.
export function descriptionBox(path, text) {
  const node = document.createElement('div');
  node.className = 'aidesc';
  let area = null;

  const button = (label, fn, cls) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = cls || 'mini';
    b.textContent = label;
    b.onclick = fn;
    return b;
  };

  function show() {
    area = null;
    const p = document.createElement('p');
    p.textContent = text;
    node.replaceChildren(...(text ? [p, button('Edit description', edit)] : [button('Add a description', edit)]));
  }

  function edit() {
    area = document.createElement('textarea');
    area.maxLength = 1000;
    area.rows = 4;
    area.value = text;
    area.setAttribute('aria-label', 'Description');
    const row = document.createElement('div');
    row.className = 'aidesc-b';
    row.append(button('Save description', flush), button('Cancel', show));
    node.replaceChildren(area, row);
    area.focus();
  }

  async function flush() {
    if (!area || area.value.trim() === text) { show(); return true; }
    try {
      const r = await qpost('/api/description', { path, text: area.value });
      text = r.text;
      show();
      document.dispatchEvent(new CustomEvent('sd:description', { detail: r }));
      return true;
    } catch (e) {
      toast(e.message, 6000);
      return false;
    }
  }

  const heard = (e) => {
    if (!node.isConnected) { document.removeEventListener('sd:description', heard); return; }
    if (e.detail.path === path && !area) { text = e.detail.text; show(); }
  };
  document.addEventListener('sd:description', heard);
  show();
  return { node, flush, editing: () => !!area };
}
