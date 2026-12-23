// The Setup card for the message when a print finishes, pauses or fails. The saved address never comes back here.

import { qpost } from './api.js';
import { toast } from './ui.js';
import { stampText } from './when.js';

export function notifyCard({ el, section, field }) {
  const s = section('Print messages',
    'Get one message with the time, grams and a camera photo when a print finishes, pauses or stops with an error.');
  const body = el('div', {}, el('p', { class: 'sline' }, 'Loading…'));
  s.append(body);

  const fill = (d) => {
    const url = el('input', { type: 'text', placeholder: d.on ? 'Saved. Paste another to replace it' : 'https://…',
      autocomplete: 'off', spellcheck: false, autocapitalize: 'off', inputMode: 'url' });
    const said = el('p', { class: 'sline smsg', role: 'status' });
    const say = (cls, text) => { said.className = 'sline smsg ' + cls; said.textContent = text; };
    const button = (cls, text, work) => {
      const b = el('button', { type: 'button', class: cls, textContent: text });
      b.onclick = async () => {
        b.disabled = true;
        try { await work(); } catch (e) { say('warn', e.message); }
        b.disabled = false;
      };
      return b;
    };
    const put = async (value, done) => { fill(await qpost('/api/notify', { url: value })); toast(done); };
    const missing = () => { say('warn', 'Paste a webhook address first.'); url.focus(); };

    const test = button('mini', 'Test', async () => {
      const u = url.value.trim();
      if (!u && !d.on) { missing(); return; }
      say('', 'Sending…');
      const r = await qpost('/api/notify/test', { url: u });
      say(r.ok ? 'ok' : 'warn', r.message);
    });
    const save = button('mini sendb', 'Save', async () => {
      const u = url.value.trim();
      if (!u) { missing(); return; }
      await put(u, 'Print messages are on');
    });
    const acts = el('div', { class: 'sacts' }, test, save);
    if (d.on) acts.append(button('mini', 'Turn off', () => put('', 'Print messages are off, the address is forgotten')));

    const status = d.on
      ? `On, sent to ${d.kind === 'discord' ? 'Discord' : 'your webhook'}, from the next print you start.`
      : 'Off.';
    body.replaceChildren(el('p', { class: 'sline' }, status),
      field('Webhook address', url, 'In Discord: channel settings > Integrations > Webhooks > Copy Webhook URL. Any other webhook works too.'),
      acts, said);
    if (d.last) say(d.last.ok ? 'ok' : 'warn', `Last message, ${stampText(d.last.at)}: ${d.last.text}`);
  };

  fetch('/api/notify').then((r) => (r.ok ? r.json() : Promise.reject(new Error())))
    .then(fill, () => body.replaceChildren(el('p', { class: 'sline smsg warn' }, 'Could not be loaded.')));
  return s;
}
