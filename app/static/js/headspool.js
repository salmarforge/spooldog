// Pick which spool is loaded on a printer head, remembered by the site until the head changes.
// Talks to GET /api/printer/heads/<n>/spools and PUT/DELETE /api/printer/heads/<n>/spool.

import { enc, swatchBg } from './utils.js';
import { qpost } from './api.js';
import { toast } from './ui.js';
import { leaveCloses } from './backcloses.js';

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

// Add "chosen by you" / "best guess", the "New spool on head N?" prompt, Clear, and the tap-to-pick sheet
// to a loaded head card on the Filaments page.
export function wireHeadCard(card, head, match, onUpdated) {
  if (!head || !head.present) return;
  const txt = card.querySelector('div');
  if (txt) {
    if (match.chosen) {
      txt.append(el('small', 'head-status head-chosen', 'chosen by you'));
    } else if (match.matched && match.sure) {
      txt.append(el('small', 'head-status', 'best guess'));
    }
    if (match.asked) {
      txt.append(el('small', 'head-ask', `New spool on head ${head.head}? Tap to say which.`));
    } else if (match.matched && !match.sure) {
      txt.append(el('small', 'head-hint', 'Tap to say which spool it is'));
    }
  }

  if (match.chosen) {
    const clr = el('button', 'mini head-clear', 'Clear');
    clr.type = 'button';
    clr.title = 'Go back to the site’s best guess for this head';
    clr.onclick = async (e) => {
      e.stopPropagation();
      clr.disabled = true;
      try {
        const res = await qpost(`/api/printer/heads/${head.head}/spool`, null, 'DELETE');
        head.match = res.match;
        toast(`Head ${head.head}: back to best guess`);
        onUpdated(res.match);
      } catch (err) {
        clr.disabled = false;
        toast(err.message || 'Could not clear the chosen spool');
      }
    };
    card.append(clr);
  }

  const cue = el('span', 'head-cue', 'Change ›');
  cue.setAttribute('aria-hidden', 'true');
  card.append(cue);

  card.classList.add('tap');
  card.tabIndex = 0;
  card.setAttribute('role', 'button');
  card.setAttribute('aria-label', `Head ${head.head}: say which spool is loaded`);
  const open = () => openHeadSpoolSheet(head, match, onUpdated);
  card.addEventListener('click', (e) => {
    if (!e.target.closest('button')) open();
  });
  card.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && !e.target.closest('button')) {
      e.preventDefault();
      open();
    }
  });
}

// Short sheet: search box + ranked list of spools for one head. Tapping a row saves (PUT) and updates at once.
export function openHeadSpoolSheet(head, match, onUpdated) {
  const d = el('dialog', 'dlg hsp-dlg');
  const form = el('form');
  form.method = 'dialog';

  form.append(el('h3', null, `Head ${head.head}: which spool is this?`));

  const preset = [head.vendor, head.type, head.sub, head.hex].filter(Boolean).join(' · ');
  if (preset) {
    const sub = el('p', 'hsp-sub');
    const sw = el('i', 'spsw');
    sw.style.background = swatchBg(head.hex);
    sub.append(sw, el('span', null, `Printer reports ${preset}`));
    form.append(sub);
  }

  const search = el('input');
  search.type = 'search';
  search.placeholder = 'Search colour, brand, material…';
  search.autocomplete = 'off';
  search.enterKeyHint = 'search';
  search.setAttribute('aria-label', 'Search spools');
  form.append(search);

  const errBox = el('p', 'hsp-err');
  errBox.setAttribute('role', 'alert');
  errBox.hidden = true;
  form.append(errBox);

  const listBox = el('div', 'hsp-list');
  listBox.setAttribute('role', 'listbox');
  listBox.setAttribute('aria-label', 'Spools');
  form.append(listBox);

  const btns = el('div', 'dbtns');
  let clearBtn = null;
  if (match && match.chosen) {
    clearBtn = el('button', 'hsp-clear-btn', 'Clear choice');
    clearBtn.type = 'button';
    btns.append(clearBtn);
  }
  const closeBtn = el('button', null, 'Close');
  closeBtn.type = 'button';
  closeBtn.onclick = () => d.close();
  btns.append(closeBtn);
  form.append(btns);

  d.append(form);
  document.body.append(d);

  let reqId = 0;
  let timer = 0;
  let busy = false;

  const setError = (msg) => {
    errBox.textContent = msg || '';
    errBox.hidden = !msg;
  };

  const setBusy = (on) => {
    busy = on;
    for (const b of d.querySelectorAll('.hsp-row, .hsp-clear-btn')) b.disabled = on;
  };

  const pick = async (item) => {
    if (busy) return;
    setError('');
    setBusy(true);
    try {
      const res = await qpost(`/api/printer/heads/${head.head}/spool`, { spool: item }, 'PUT');
      head.match = res.match;
      d.close();
      toast(`Head ${head.head}: ${item.colour || 'spool'} chosen`);
      onUpdated(res.match);
    } catch (err) {
      setBusy(false);
      setError(err.message || 'Could not save your choice.');
    }
  };

  if (clearBtn) {
    clearBtn.onclick = async () => {
      if (busy) return;
      setError('');
      setBusy(true);
      try {
        const res = await qpost(`/api/printer/heads/${head.head}/spool`, null, 'DELETE');
        head.match = res.match;
        d.close();
        toast(`Head ${head.head}: back to best guess`);
        onUpdated(res.match);
      } catch (err) {
        setBusy(false);
        setError(err.message || 'Could not clear the chosen spool.');
      }
    };
  }

  const renderRows = (spools, q) => {
    listBox.innerHTML = '';
    if (!spools.length) {
      listBox.append(el('p', 'hsp-empty', q ? `No spools match “${q}”.` : 'No usable spools in your list yet.'));
      return;
    }
    for (const s of spools) {
      const row = el('button', 'frow tap hsp-row' + (s.chosen ? ' is-chosen' : ''));
      row.type = 'button';
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', s.chosen ? 'true' : 'false');

      const sw = el('i');
      sw.style.background = swatchBg(s.hex, s.hex2);

      const info = el('div');
      const top = el('span', 'fname');
      top.append(el('b', null, s.colour || s.hex || 'Spool'));
      if (s.brand) top.append(el('span', 'hsp-brand', `· ${s.brand}`));
      if (s.chosen) top.append(el('span', 'status-tag onhead', 'chosen'));
      const why = el('small', null, s.why || [s.finish && s.finish !== 'plain' ? s.finish : '', s.material].filter(Boolean).join(' '));
      info.append(top, why);

      row.append(sw, info);
      row.onclick = () => pick(s);
      listBox.append(row);
    }
  };

  const load = async (q) => {
    const id = ++reqId;
    setError('');
    if (!listBox.children.length) listBox.append(el('p', 'hsp-empty', 'Loading spools…'));
    try {
      const url = `/api/printer/heads/${head.head}/spools` + (q ? `?q=${enc(q)}` : '');
      const r = await fetch(url);
      let j = {};
      try { j = await r.json(); } catch { /* non-JSON */ }
      if (id !== reqId) return;
      if (!r.ok) {
        listBox.innerHTML = '';
        setError(j.error || `Could not load spools (${r.status}).`);
        return;
      }
      renderRows(j.spools || [], q);
    } catch {
      if (id !== reqId) return;
      listBox.innerHTML = '';
      setError('Could not reach the server to list spools.');
    }
  };

  search.addEventListener('input', () => {
    clearTimeout(timer);
    const q = search.value.trim();
    timer = setTimeout(() => load(q), 120);
  });
  form.onsubmit = (e) => e.preventDefault();

  let downOn = null;
  d.onpointerdown = (e) => { downOn = e.target; };
  d.onclick = (e) => { if (e.target === d && downOn === d) d.close(); };
  d.onclose = () => { clearTimeout(timer); d.remove(); };

  d.showModal();
  leaveCloses(d);
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) search.focus();
  load('');
}
