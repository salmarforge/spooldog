// Approvals: changes an assistant (or a helper) asked to make, waiting for a person (GET /api/proposals).
// "Waiting" shows each one as a card with Approve and Deny, grouped by who asked; "History" shows the decided ones.
// The number waiting is shown on the Approvals link in the nav and on More.

import { $, cfg } from './utils.js';
import { state, qpost } from './api.js';
import { toast, toastAction, errorState } from './ui.js';

let mode = 'pending';       // 'pending' | 'history'
let data = { proposals: [], pending: 0 };
let busy = false;       // Approve all is running
let inflight = 0;       // single decisions still being saved

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') e.className = v;
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}

const KIND = {
  tags: 'Tags', collection_add: 'Collection', queue_add: 'Print queue', note: 'Note', preset: 'Print preset', description: 'Description', file: 'Filing',
};
const SOURCE = { filing: 'Filing helper', ai: 'AI suggestions' };
const STATE = { approved: 'Approved', denied: 'Denied', failed: 'Could not be done' };

const who = (p) => p.by || SOURCE[p.source] || 'A helper';

// The count on the nav link, on More and on the More tab (phones).
function paintCount() {
  const n = data.pending || 0;
  for (const id of ['apCount', 'moreApCount', 'tabMoreAp']) {
    const b = $(id);
    if (!b) continue;
    b.hidden = !n;
    b.textContent = n > 99 ? '99+' : String(n);
  }
  // The rail link only when it can be of use: an agent is set up, or something has been asked.
  const tab = $('tabAp');
  if (tab) tab.hidden = !(n || (cfg.agents || []).length);
  const lab = n ? `Approvals, ${n} waiting` : 'Approvals';
  if (tab) tab.setAttribute('aria-label', lab);
}

async function load() {
  try {
    const r = await fetch('/api/proposals', { cache: 'no-store' });
    if (!r.ok) return false;
    data = await r.json();
    data.proposals = data.proposals || [];
    paintCount();
    return true;
  } catch { return false; }
}

async function decide(p, approve) {
  const r = await qpost(`/api/proposals/${p.id}/${approve ? 'approve' : 'deny'}`, {});
  if (approve && r.state === 'approved') state.listStale = true;    // the library page shows the change when you go back
  return r;
}

// After approving where an upload goes: say so, with the filing's own Undo.
export function filedToast(p, after) {
  toastAction(p.message, 'Undo', async () => {
    try {
      await qpost('/api/uploads/undo', { id: p.change.filed });
      toast('Moved back to the top folder.');
      state.listStale = true;
      if (after) after();
    } catch (e) { toast(e.message, 5000); }
  }, 8000);
}

function card(p) {
  const pending = p.state === 'pending';
  const head = el('div', { class: 'aphead' },
    el('span', { class: 'apkind', textContent: KIND[p.kind] || 'Change' }),
    el('small', { textContent: pending ? `${who(p)} asked · ${p.created || ''}` : `${who(p)} · ${p.decided || p.created || ''}` }));
  const c = el('article', { class: `apcard s-${p.state}` }, head, el('p', { class: 'apwhat', textContent: p.summary || 'A change' }));
  if (p.reason) c.append(el('p', { class: 'apwhy' }, el('span', { textContent: 'Why: ' }), p.reason));
  if (!pending) {
    c.append(el('p', { class: 'apmsg' },
      el('b', { class: `apstate s-${p.state}`, textContent: STATE[p.state] || p.state }),
      p.message && p.message !== 'Denied.' ? ' ' + p.message : ''));
    return c;
  }
  const ok = el('button', { type: 'button', class: 'mini sendb', textContent: 'Approve' });
  const no = el('button', { type: 'button', class: 'mini', textContent: 'Deny' });
  // Each card decides on its own: tapping the next one while this one is still saving is not lost.
  const act = async (yes) => {
    ok.disabled = no.disabled = true;
    c.classList.add('busy');
    inflight++;
    try {
      const r = await decide(p, yes);
      if (r.kind === 'file' && r.state === 'approved') filedToast(r);
      else toast(r.state === 'approved' ? 'Approved: ' + (r.message || 'done') : r.state === 'denied' ? 'Denied' : r.message || 'It could not be done', r.state === 'failed' ? 6000 : 3000);
    } catch (e) { toast(e.message, 6000); }
    inflight--;
    await load();
    if (!inflight && !busy) render();
  };
  ok.onclick = () => act(true);
  no.onclick = () => act(false);
  c.append(el('div', { class: 'sacts' }, ok, no));
  return c;
}

function render() {
  const body = $('apList');
  if (!body) return;
  for (const b of $('aptabs').querySelectorAll('button')) {
    const on = b.dataset.mode === mode;
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    b.tabIndex = on ? 0 : -1;
  }
  const waitTab = $('aptabs').querySelector('[data-mode="pending"]');
  waitTab.textContent = data.pending ? `Waiting (${data.pending})` : 'Waiting';
  body.innerHTML = '';
  const list = data.proposals.filter((p) => (mode === 'pending' ? p.state === 'pending' : p.state !== 'pending'));
  if (!list.length) {
    const agents = (cfg.agents || []).length;
    body.append(el('div', { class: 'apempty' },
      el('b', { textContent: mode === 'pending' ? 'Nothing is waiting' : 'Nothing decided yet' }),
      el('p', { textContent: mode === 'pending'
        ? (agents
          ? 'When an assistant asks to change tags, collections, the queue, notes or presets, it shows up here for you to approve or deny.'
          : 'Connect an assistant under Setup → Agents. What it asks to change shows up here for you to approve or deny.')
        : 'Approved, denied and failed changes are kept here with what happened.' })));
    return;
  }
  if (mode === 'history') { for (const p of list) body.append(card(p)); return; }
  // Waiting: grouped by who asked, oldest first so they read in the order they were asked.
  const groups = new Map();
  for (const p of [...list].reverse()) {
    const k = p.agent || p.source || '';
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(p);
  }
  for (const [, ps] of groups) {
    const g = el('section', { class: 'apgroup' });
    const h = el('div', { class: 'apghead' }, el('h3', { textContent: `${who(ps[0])} asks for ${ps.length === 1 ? 'one change' : ps.length + ' changes'}` }));
    if (ps.length > 1) {
      const all = el('button', { type: 'button', class: 'mini', textContent: `Approve all ${ps.length}` });
      all.onclick = async () => {
        if (busy || inflight) return;
        busy = true; all.disabled = true;
        let ok = 0; let bad = 0;
        for (const p of ps) {
          try { const r = await decide(p, true); if (r.state === 'approved') ok++; else bad++; } catch { bad++; }
        }
        busy = false;
        toast(bad ? `${ok} approved, ${bad} could not be done (see History)` : `${ok} approved`, bad ? 6000 : 3000);
        await load();
        render();
      };
      h.append(all);
    }
    g.append(h, ...ps.map(card));
    body.append(g);
  }
}

export async function openApprovals() {
  $('approvals').hidden = false;
  if (await load() || data.proposals.length) { render(); return; }
  $('apList').replaceChildren(errorState('Could not load approvals right now.', () => openApprovals()));
}

export function initApprovals(back) {
  $('apclose').onclick = () => back('#/');
  for (const b of $('aptabs').querySelectorAll('button')) b.onclick = () => { mode = b.dataset.mode; render(); };
  $('aptabs').addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    mode = mode === 'pending' ? 'history' : 'pending';
    render();
    $('aptabs').querySelector(`[data-mode="${mode}"]`).focus();
  });
  load();
  // Keep the count fresh while the page is open; quiet when the tab is in the background.
  // Redrawn only when something changed, so a button you are about to press does not move or lose focus.
  const sig = () => data.proposals.map((p) => p.id + p.state).join();
  setInterval(() => {
    if (document.hidden) return;
    const before = sig();
    load().then(() => { if (!$('approvals').hidden && !busy && !inflight && sig() !== before) render(); });
  }, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
}

export { paintCount as paintApprovalsCount, load as refreshApprovals };
