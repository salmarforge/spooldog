// The shared filament list on the page: the search at the top of a new spool, and its switch in Setup.

import { cfg, swatchBg } from './utils.js';
import { qpost } from './api.js';
import { toast } from './ui.js';

const ABOUT = 'It is downloaded from the internet and kept here.';
const SEARCH = 'Find your spool: maker, material, colour';

const make = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
};

// null when this server has no shared list or did not answer.
async function ask(q, limit) {
  try {
    const r = await fetch(`/api/filament-list?${new URLSearchParams({ q, limit })}`);
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

const grams = (g) => (g >= 1000 ? `${+(g / 1000).toFixed(2)} kg` : `${g} g`);

// The list's facts as the form's choices.
export function listFinish(item) {
  const all = [item.finish, item.material, item.colour].filter(Boolean).join(' ');
  if (/matte/i.test(all)) return 'matte';
  if (/silk/i.test(all)) return 'silk';
  return /high[ -]?speed/i.test(all) ? 'high speed' : 'plain';
}

async function turnOn(on) {
  Object.assign(cfg, await qpost('/api/settings', { filament_list: on }));
}

// The block at the top of the new-spool form; onPick(item) fills the form.
export function filamentSearch(onPick) {
  const box = make('div', 'flist');
  box.hidden = true;
  let timer = 0;
  let asked = 0;

  const line = (text) => make('p', 'flist-line', text);
  const say = (text, extra) => {
    box.hidden = false;
    box.replaceChildren(line(text), ...(extra ? [extra] : []));
  };

  const offer = () => {
    const b = make('button', 'mini', 'Turn on');
    b.type = 'button';
    b.onclick = async () => {
      b.disabled = true;
      try { await turnOn(true); } catch (e) { toast(e.message, 5000); b.disabled = false; return; }
      wait(0);
    };
    say(`Fill in a new spool from a shared list of filaments. ${ABOUT}`, b);
  };

  // Ask again while the server is still fetching; stops when the form is gone.
  async function wait(tries) {
    const d = await ask('', 1);
    if (!box.isConnected) return;
    if (!d) { box.hidden = true; return; }
    if (d.state === 'off') offer();
    else if (d.state === 'ready') search();
    else if (d.state === 'fetching' && tries < 40) {
      say('Fetching the filament list. You can fill in the spool yourself meanwhile.');
      timer = setTimeout(() => wait(tries + 1), 1500);
    } else if (d.state === 'fetching') say('The filament list is still on its way. Fill in the spool below.');
    else say(`${d.message || 'The shared filament list could not be read.'} Fill in the spool below.`);
  }

  function search() {
    const label = make('label', 'flist-search');
    const input = make('input');
    input.type = 'search';
    input.placeholder = 'e.g. sunlu matte white';
    input.autocomplete = 'off';
    input.enterKeyHint = 'search';
    label.append(make('span', '', SEARCH), input);
    const results = make('ul', 'flist-results');
    const status = line('');
    status.setAttribute('role', 'status');
    status.hidden = true;
    const tell = (text) => { status.textContent = text; status.hidden = !text; };
    let shown = '';     // the words the results on the page belong to
    const clear = () => { clearTimeout(timer); asked += 1; results.replaceChildren(); shown = input.value.trim(); };

    const choose = (item) => {
      input.value = item.label;
      clear();
      tell(`Filled in from the list${item.weight_g ? `: ${grams(item.weight_g)} spool` : ''}. Check it below, then add it.`);
      onPick(item);
    };
    const row = (item) => {
      const li = make('li');
      const b = make('button');
      b.type = 'button';
      const sw = make('i');
      if (item.hex) sw.style.background = swatchBg(item.hex, item.hex2);
      else sw.className = 'unknown';
      const t = make('span');
      const kind = [item.finish, item.weight_g ? grams(item.weight_g) : '',
        item.nozzle_c ? `${item.nozzle_c} °C` : ''].filter(Boolean).join(' · ');
      t.append(make('b', '', item.label));
      if (kind) t.append(make('small', '', kind));
      b.append(sw, t);
      b.onclick = () => choose(item);
      li.append(b);
      return li;
    };
    const run = async () => {
      const q = input.value.trim();
      const mine = ++asked;
      if (q.length < 2) { results.replaceChildren(); shown = q; tell(''); return; }
      const d = await ask(q, 20);
      if (mine !== asked || !box.isConnected) return;
      const items = (d && d.items) || [];
      results.replaceChildren(...items.map(row));
      shown = q;
      results.scrollTop = 0;
      if (!d) tell('The list did not answer. Fill in the spool below.');
      else if (d.state !== 'ready') tell('The list is not ready. Fill in the spool below.');
      else tell(items.length ? '' : 'Not in the list. Fill in the spool below.');
    };
    input.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 200); };
    // Enter takes the first result for what is typed now, not one left from the words before it.
    const takeFirst = async () => {
      if (shown !== input.value.trim()) {
        clearTimeout(timer);
        await run();
        if (shown !== input.value.trim()) return;
      }
      const b = results.querySelector('button');
      if (b) b.click();
    };
    input.onkeydown = (e) => {
      const first = results.querySelector('button');
      if (e.key === 'Enter') { e.preventDefault(); takeFirst(); }
      else if (e.key === 'ArrowDown' && first) { e.preventDefault(); first.focus(); }
      else if (e.key === 'Escape' && (input.value || first)) {
        e.preventDefault();
        input.value = '';
        clear();
        tell('');
      }
    };
    results.onkeydown = (e) => {
      const li = e.target.closest('li');
      if (e.key === 'Escape') { e.preventDefault(); clear(); input.focus(); return; }
      if (!li || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp')) return;
      e.preventDefault();
      const to = e.key === 'ArrowDown' ? li.nextElementSibling : li.previousElementSibling;
      if (to) to.firstChild.focus();
      else if (e.key === 'ArrowUp') input.focus();
    };
    box.hidden = false;
    box.replaceChildren(label, results, status);
    // the form starts on the colour name; with the list there, the search is the better start
    const a = document.activeElement;
    if (a && a.matches('.fform input') && !a.value) input.focus();
  }

  setTimeout(() => wait(0), 0);
  return box;
}

const day = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

export function filamentListCard({ el, section }) {
  const s = section('Shared filament list',
    `Search a public list of filaments (SpoolmanDB) when you add a spool. ${ABOUT} While on, it is refreshed at most once a week; while off, nothing is asked for.`);
  const box = el('input', { type: 'checkbox', checked: !!cfg.filament_list });
  const said = el('p', { class: 'sline', role: 'status' });
  const show = async (tries) => {
    const d = await ask('', 1);
    if (tries && !s.isConnected) return;
    if (!d) { said.textContent = ''; return; }
    const last = d.updated ? `Last refreshed ${day(d.updated)}.` : '';
    if (d.state === 'fetching') {
      said.textContent = 'Fetching the list…';
      if (tries < 40) setTimeout(() => show(tries + 1), 1500);
    } else said.textContent = [d.message, last].filter(Boolean).join(' ');
  };
  box.onchange = async () => {
    box.disabled = true;
    try {
      await turnOn(box.checked);
      toast(box.checked ? 'Shared filament list on' : 'Shared filament list off');
    } catch (e) { toast(e.message, 6000); }
    box.checked = !!cfg.filament_list;
    box.disabled = false;
    show(0);
  };
  s.append(el('label', { class: 'scheck' }, box, 'Use the shared filament list'), said);
  show(0);
  return s;
}
