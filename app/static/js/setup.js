// Setup: what this install decides for itself. Categories, read-only libraries, filing rules and agents.

import { $, cfg, loadSettings, hasPrinter, hasSlicer, canSend, bed, slicerDocUrl, profileCatalog, defaultLayerFor } from './utils.js';
import { state, back, qpost } from './api.js';
import { ask, sure, toast } from './ui.js';
import { priorityCard } from './planner.js';
import { aiCard } from './aisuggest.js';
import { backupCard, fileListCard } from './backup.js';
import { scanCard, sourcesCard } from './scan.js';
import { timelapseCard } from './timelapse.js';
import { notifyCard } from './notify.js';
import { openOrcaModal } from './orca-modal.js';
import { collSelect } from './collections.js';
import { wishSetupCard } from './wishes.js';
import { filamentListCard } from './filamentlist.js';

let onChange = () => {};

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

const field = (label, input, hint) => el('label', { class: 'sfield' }, el('span', {}, label), input, hint && el('small', {}, hint));
const text = (value, placeholder = '') => el('input', { type: 'text', value: value || '', placeholder, autocomplete: 'off' });

function select(value, options) {
  const s = el('select');
  for (const [v, label] of options) s.append(el('option', { value: v, textContent: label, selected: v === value }));
  return s;
}

async function save(body, done) {
  try {
    const r = await qpost('/api/settings', body);
    Object.assign(cfg, r);
    drawn = lists();
    state.uploadsData = null;
    onChange();
    toast(done || 'Saved');
    return r;
  } catch (e) {
    toast(e.message, 6000);
    return null;
  }
}

// The server leaves a row without its name out, so say so instead of saving: true when one is unfinished.
export function unfinished(list, key, say) {
  const bad = list.some((x) => !x[key]);
  if (bad) toast(say, 6000);
  return bad;
}

// What the server would drop or change in a category, said by its row; '' when every row can be saved as typed.
export function categoryFault(list) {
  const seen = new Map();
  for (const [i, c] of list.entries()) {
    if (c.name.includes('/')) return `Row ${i + 1}, “${c.name}”: a folder name can’t have a “/”.`;
    const name = c.name.replace(/[\\:*?"<>|]/g, '').trim().replace(/^\.+/, '').slice(0, 60).trim().toLowerCase();
    if (!name) return `Row ${i + 1}, “${c.name}”, is not a folder name.`;
    if (seen.has(name)) return `Row ${i + 1}, “${c.name}”, is already there in row ${seen.get(name)}.`;
    seen.set(name, i + 1);
  }
  return '';
}

// After a save the cards are made again, but one holding something typed and not saved stays as it is.
export function makeCards(makers, before, saved, again) {
  return makers.map((make, i) => {
    const old = before[i];
    if (old && old.typed && old !== saved && saved !== 'all') return old;
    const card = make(() => again(card));
    const mark = (e) => { if (!e.target.dataset?.atonce) card.typed = true; };
    card.addEventListener('input', mark);
    card.addEventListener('change', mark);
    return card;
  });
}

// True when the library has at least one folder holding models (the catalog starter needs folders to work from).
export async function libraryHasFolders() {
  try {
    const r = await fetch('/api/firstrun');
    const j = await r.json();
    return (j.folders || []).some((x) => x.models);
  } catch { return true; }
}

// The catalog starter: groups from the first folder level, subgroups from the second. Asks before replacing rules.
// Used by Setup and by the empty Catalog page. Resolves true when new rules were written.
export async function suggestCatalog() {
  const post = (replace) => fetch('/api/catalog/suggest', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ replace }),
  });
  try {
    let r = await post(false);
    let j = await r.json().catch(() => ({}));
    if (r.status === 409 && j.exists) {
      if (!await sure({
        title: 'Replace your catalog rules?',
        text: 'There are catalog rules already. This writes new ones from your folder names and replaces them. Your files are not touched.',
        ok: 'Replace the rules', danger: true,
      })) return false;
      r = await post(true);
      j = await r.json().catch(() => ({}));
    }
    if (!r.ok || !j.ok) throw new Error(j.error || `Request failed (${r.status})`);
    state.catRows = null;
    state.catByPath = null;
    await loadSettings();
    state.uploadsData = null;
    onChange();
    const n = (k, one, many) => `${j[k]} ${j[k] === 1 ? one : many}`;
    toast(`Catalog started: ${n('groups', 'group', 'groups')} and ${n('subgroups', 'subgroup', 'subgroups')}. Edit them any time.`, 6000);
    return true;
  } catch (e) {
    toast(e.message, 6000);
    return false;
  }
}

function section(title, intro) {
  const s = el('section', { class: 'scard' }, el('h3', {}, title), el('p', { class: 'sintro' }, intro));
  return s;
}

// A list of editable rows with remove buttons and an "add" button; read() gives the rows back as objects.
function rows(items, build, addLabel, blank) {
  const list = el('div', { class: 'srows' });
  const readers = [];
  const touched = () => list.dispatchEvent(new Event('input', { bubbles: true }));
  const add = (item) => {
    const row = el('div', { class: 'srow' });
    const read = build(row, item);
    const rm = el('button', { type: 'button', class: 'mini', textContent: 'Remove' });
    const entry = { read };
    rm.onclick = () => { touched(); row.remove(); readers.splice(readers.indexOf(entry), 1); };
    row.append(rm);
    readers.push(entry);
    list.append(row);
  };
  items.forEach(add);
  const addBtn = el('button', { type: 'button', class: 'mini', textContent: addLabel });
  addBtn.onclick = () => { add(blank()); touched(); };
  return { list, addBtn, read: () => readers.map((r) => r.read()) };
}

function topCard(again) {
  const s = section('This site',
    'What this site is set up with. Everything below can be changed here and takes effect straight away.');
  if (cfg.demo) s.prepend(el('p', { class: 'sdemo' }, 'Demo library'));
  s.append(el('p', { class: 'sline' }, hasPrinter() ? `Printer: ${[cfg.printer && cfg.printer.name, cfg.printer && cfg.printer.label].filter(Boolean).join(', ') || 'set up'}${cfg.printer && cfg.printer.camera ? ', camera from its own address' : ''} · build space ${bed().join(' × ')} mm` : 'Printer: not set up (set the printer address to connect one)'));
  const docLink = (txt) => el('a', { class: 'doclink', href: slicerDocUrl(), target: '_blank', rel: 'noopener', textContent: txt });
  if (!hasSlicer()) {
    s.append(el('p', { class: 'sline' },
      'OrcaSlicer helper: not set up. It uses your own copy of OrcaSlicer to work out print time and grams. ',
      docLink('How to connect OrcaSlicer'), '.'));
  } else if (cfg.slicer && cfg.slicer.alive === false) {
    s.append(el('p', { class: 'sline' }, 'OrcaSlicer helper: set up, but not answering right now · ', docLink('Setup guide')));
  } else {
    s.append(el('p', { class: 'sline' }, canSend() ? 'OrcaSlicer helper: connected' : 'OrcaSlicer helper: connected (estimates only)'));
  }
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Suggest catalog rules from my folders' });
  b.onclick = async () => { b.disabled = true; const ok = await suggestCatalog(); b.disabled = false; if (ok) again(); };
  libraryHasFolders().then((ok) => {
    if (ok) return;
    b.hidden = true;
    sacts.append(el('p', { class: 'sline' }, 'Add a folder of models first.'));
  });
  const sacts = el('div', { class: 'sacts' }, b);
  s.append(el('p', { class: 'sintro' },
    'A catalog page lets you search and filter your library by group. Spooldog can suggest the groups from your folder names, and you can change them afterwards. '
    + 'Nothing in your library is moved or renamed.'),
    sacts);
  return s;
}

function categoriesCard(again) {
  const s = section('Categories',
    'The top-level folders of the library that hold your projects. New uploads are filed into one of them. '
    + '“Figures” marks a category for miniatures: those get the fine profile and start out grey.');
  const set = cfg.categories_set;
  const r = rows(cfg.categories, (row, c) => {
    const name = text(c.name, 'Folder name');
    const short = text(c.short === c.name ? '' : c.short, 'Short label');
    const minis = el('input', { type: 'checkbox', checked: !!c.minis });
    row.append(field('Folder', name), field('Short label', short), el('label', { class: 'scheck' }, minis, 'Figures'));
    return () => ({ name: name.value.trim(), short: short.value.trim(), minis: minis.checked });
  }, 'Add a category', () => ({ name: '', short: '', minis: false }));
  const note = el('p', { class: 'snote' }, set
    ? 'Removing a category here does not delete its folder or anything in it.'
    : 'Not set yet, so every folder in the library counts as a category. Save to fix the list.');
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save categories' });
  b.onclick = async () => {
    const list = r.read();
    if (unfinished(list, 'name', 'Give each category a folder name, or remove its row.')) return;
    const fault = categoryFault(list);
    if (fault) { toast(fault, 6000); return; }
    if (await save({ categories: list }, 'Categories saved')) again();
  };
  s.append(r.list, el('div', { class: 'sacts' }, r.addBtn, b), note);
  return s;
}

function librariesCard(again) {
  const s = section('Read-only libraries',
    'Folders you want to keep exactly as they are. The site never changes them: nothing in it can be renamed, replaced or deleted from here. '
    + 'A print made from it becomes a project in one of your categories, and matching uploads go to its inbox folder under their own name. '
    + 'Tick “Catalog page” to give one library a page where everything in it can be searched and filtered by its folders.');
  const cats = cfg.categories.map((c) => [c.name, c.name]);
  const r = rows(cfg.protected, (row, p) => {
    const path = text(p.path, 'Category/Folder');
    const label = text(p.label, 'Name shown');
    const short = text(p.short === p.label ? '' : p.short, 'Short label');
    const inbox = text(p.inbox, 'Folder for new uploads');
    const proj = select(p.projects || '', [['', 'Same category'], ...cats]);
    const cat = el('input', { type: 'checkbox', checked: !!p.catalog });
    row.append(field('Folder in the library', path), field('Name', label), field('Short label', short),
      field('Inbox folder', inbox), field('Its prints become projects in', proj), el('label', { class: 'scheck' }, cat, 'Catalog page'));
    return () => ({ path: path.value.trim(), label: label.value.trim(), short: short.value.trim(), inbox: inbox.value.trim(), projects: proj.value, catalog: cat.checked });
  }, 'Add a library', () => ({ path: '', label: '', short: '', inbox: '', projects: '', catalog: false }));
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save libraries' });
  b.onclick = async () => {
    const list = r.read();
    if (unfinished(list, 'path', 'Give each library its folder, or remove its row.')) return;
    if (await save({ protected: list }, 'Libraries saved')) again();
  };
  // Videos inside packs can be large, so they play on the site only when asked for.
  const vids = el('input', { type: 'checkbox', checked: !!cfg.pack_videos, 'data-atonce': '1' });
  vids.onchange = async () => {
    const on = vids.checked;
    await save({ pack_videos: on }, on ? 'Videos inside packs now play on the site' : 'Videos inside packs are off');
    vids.checked = !!cfg.pack_videos;
  };
  s.append(r.list, el('div', { class: 'sacts' }, r.addBtn, b),
    el('label', { class: 'scheck' }, vids, 'Show videos inside packs (large)'));
  return s;
}

// Filing: what the site does by itself, one choice, what it learned, a box to try a name, and the typed word
// rules folded away under Advanced (they work as before and still come first).
function filingCard(again) {
  const s = section('Filing',
    'New uploads are filed by what you chose before, by what is already in your library and by what the file says about itself. '
    + 'An upload it cannot place waits for you on the home page.');
  if (cfg.filer === false) s.append(el('p', { class: 'snote sfoff', textContent: "This server doesn't file uploads by itself; they wait on Home for you." }));
  s.append(modeChoice());
  const learnedBox = el('div', { class: 'slearned' });
  s.append(learnedBox, tryBox(), wordRules(again));
  learnedList(learnedBox);
  return s;
}

const filingMode = () => (cfg.filing_mode === 'ask' ? 'ask' : 'auto');
let advOpen = false;   // "Advanced: match by pattern" stays open across a re-render (after Save rules)

function modeChoice() {
  const modes = [['auto', 'File by itself when sure', 'Clear matches are filed within about 3 minutes, with Undo; the rest wait on Home'],
    ['ask', 'Always ask me', 'Every upload waits on Home with its suggestion']];
  const radios = modes.map(([v, label, hint]) => {
    const r = el('input', { type: 'radio', name: 'filing-mode', value: v, checked: filingMode() === v, 'data-atonce': '1' });
    r.onchange = () => { if (r.checked) save({ filing_mode: v }, v === 'ask' ? 'Uploads will wait for you' : 'Sure uploads will file themselves'); };
    return el('label', { class: 'scheck' }, r, el('span', {}, label, el('small', { class: 'sdim', textContent: ' · ' + hint })));
  });
  return el('fieldset', { class: 'sgroup sfmode', disabled: cfg.filer === false }, el('legend', { textContent: 'New uploads' }), el('div', { class: 'smodes' }, ...radios));
}

// Type or paste a file name: where it would go and why, in one sentence. Nothing is moved.
function tryBox() {
  const input = el('input', { type: 'text', placeholder: 'A file name, like wall_hook_v2.stl', autocomplete: 'off', spellcheck: false, 'aria-label': 'Try a file name' });
  const go = el('button', { type: 'button', class: 'mini sendb', textContent: 'Try' });
  const out = el('div', { class: 'stryout', 'aria-live': 'polite' });
  let n = 0;
  const run = async () => {
    const name = input.value.trim();
    const mine = ++n;
    if (!name) { out.replaceChildren(); return; }
    let r;
    try { r = await qpost('/api/filing/try', { name }); }
    catch (e) { if (mine === n) out.replaceChildren(el('p', { class: 'sdim', textContent: e.message })); return; }
    if (mine !== n) return;
    out.replaceChildren(...tryAnswer(r || {}));
  };
  let t = 0;
  input.oninput = () => { clearTimeout(t); t = setTimeout(run, 350); };
  input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(t); run(); } };
  go.onclick = () => {
    clearTimeout(t);
    if (input.value.trim()) run();
    else { out.replaceChildren(el('p', { class: 'sdim', textContent: 'Type a file name first.' })); input.focus(); }
  };
  return el('div', { class: 'stry' }, el('h4', { textContent: 'Try a file name' }),
    el('div', { class: 'stryrow' }, input, go), out);
}

function tryAnswer(r) {
  const why = (r.why || '').trim();
  if (!r.category) {
    return [el('p', {}, el('strong', { textContent: 'Nothing matches yet' }), ': it would wait on Home for you to choose a place.')];
  }
  const place = r.category + (r.project ? ' › ' + r.project : '');
  const auto = r.sure && filingMode() === 'auto' && cfg.filer !== false;
  const head = auto ? 'Would be filed by itself' : 'Would wait on Home with this suggestion';
  const p = el('p', {}, el('strong', { textContent: head }), ': ', el('em', { textContent: place }));
  const same = [r.category, r.project].filter(Boolean).join('/');
  const small = [why, r.into && r.into !== same && r.into !== place ? `Into ${r.into}` : '',
    r.collection_name ? `Also added to ${r.collection_name}` : ''].filter(Boolean).join(' · ');
  const note = !auto && r.sure && cfg.filer !== false ? 'You chose to be asked every time.' : '';
  return [p, small && el('small', { class: 'sdim', textContent: small }), note && el('small', { class: 'sdim', textContent: note })].filter(Boolean);
}

// The typed word rules, unchanged inside: tried from the top, first match wins, before anything learned.
function wordRules(again) {
  const targets = [...cfg.categories.map((c) => c.name), ...cfg.protected.filter((p) => p.inbox).map((p) => p.label)];
  const r = rows(cfg.filing, (row, f) => {
    const to = select(f.to, [...new Set([...targets, f.to].filter(Boolean))].map((t) => [t, t]));
    const match = el('textarea', { rows: 2, value: f.match || '', placeholder: 'ornament|wreath|christmas' });
    const coll = collSelect(f.collection || '', { label: 'Also add to a collection' });
    coll.className = '';          // Setup's own select look, not the home page's
    const collField = field('Also add to', coll);
    collField.hidden = true;
    coll.onready = (n) => { collField.hidden = !n; };
    row.append(field('Goes to', to), field('When the name has', match), collField);
    row.classList.add('wide');
    return () => ({ to: to.value, match: match.value.trim(), collection: coll.picked() });
  }, 'Add a rule', () => ({ to: targets[0] || '', match: '' }));
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save rules' });
  b.onclick = async () => {
    const list = r.read();
    if (unfinished(list, 'match', 'Give each rule its words, or remove it.')) return;
    advOpen = true;
    if (await save({ filing: list }, 'Rules saved')) again();
  };
  const n = (cfg.filing || []).length;
  const d = el('details', { class: 'sadv', open: advOpen }, el('summary', {}, 'Advanced: match by pattern',
    n ? el('small', { class: 'sdim', textContent: ` · ${n} rule${n === 1 ? '' : 's'}` }) : null),
  el('p', { class: 'sintro', textContent: 'Rules you write yourself come before everything above. They are tried from the top and the first one whose words appear in the file name wins. '
    + 'Put a | between words to match any of them.' }),
  r.list, el('div', { class: 'sacts' }, r.addBtn, b));
  d.ontoggle = () => { advOpen = d.open; };
  return d;
}

// Rules learned from "Always put files like this here?" on the home page, one sentence each. They are tried
// after the word rules under Advanced, so a rule you write yourself wins.
async function learnedList(box) {
  let rules = [];
  try { rules = (await (await fetch('/api/filing/learned')).json()).rules || []; } catch { return; }
  box.innerHTML = '';
  if (!rules.length) return;
  box.append(el('h4', { textContent: 'Learned from your choices' }));
  for (const r of rules) {
    const line = el('p', {});
    line.append('Files with ');
    r.words.forEach((w, i) => line.append(...(i ? [', '] : []), el('em', { textContent: w })));
    line.append(` in the name go to ${r.to}${r.project ? ' › ' + r.project : ''}`);
    const n = r.filed || 0;
    // Its collection, changed on the spot: the same words for the same place replace the rule, its count kept.
    const coll = collSelect(r.collection || '', {
      label: 'Also add to a collection',
      onChange: async (v) => {
        try {
          await qpost('/api/filing/learned', { words: r.words, to: r.to, project: r.project || '', collection: v });
          r.collection = v;
          state.uploadsData = null;
          toast(v ? `Also added to ${coll.pickedName()} from now on` : 'No collection from now on');
        } catch (e) { coll.value = r.collection || ''; toast(e.message, 6000); }
      },
    });
    coll.dataset.atonce = '1';
    const collLine = el('label', { class: 'upcollrow', hidden: true }, el('span', { textContent: 'Also add to' }), coll);
    coll.onready = (k) => { collLine.hidden = !k; };
    const rm = el('button', { type: 'button', class: 'mini', textContent: 'Remove' });
    rm.onclick = async () => {
      try { await qpost('/api/filing/learned', { remove: r.id }); state.uploadsData = null; toast('Rule removed'); learnedList(box); }
      catch (e) { toast(e.message, 6000); }
    };
    box.append(el('div', { class: 'srow slearn' }, el('div', {}, line, el('small', { textContent: n ? `Filed ${n} file${n === 1 ? '' : 's'} so far` : 'Has not filed anything yet' }), collLine), rm));
  }
}

function permBoxes(have) {
  const wrap = el('div', { class: 'sperms' });
  const boxes = Object.entries(cfg.perms || {}).map(([k, label]) => {
    const c = el('input', { type: 'checkbox', checked: have.includes(k) });
    wrap.append(el('label', { class: 'scheck' }, c, label));
    return [k, c];
  });
  return { wrap, read: () => boxes.filter(([, c]) => c.checked).map(([k]) => k) };
}

async function showToken(name, token) {
  await sure({
    title: `Token for ${name}`,
    quote: token,
    text: 'Copy it now: it is shown only this once, and the site keeps no readable copy. Put it in a file that only the agent’s machine can read '
      + 'and point the helper at that file (SPOOLDOG_AGENT_TOKEN_FILE). The token is the agent’s key, so treat it like a password.',
    ok: 'Copy and close',
    cancel: 'Close',
  }).then((yes) => { if (yes && navigator.clipboard) navigator.clipboard.writeText(token).then(() => toast('Token copied'), () => {}); });
}

// What an assistant on /mcp sees (top-level folders; none ticked = all) and whether its changes wait for you.
function scopeBoxes(a) {
  const wrap = el('div', {});
  const name = `mode-${a.id}`;
  const modes = [['propose', 'Ask me first', 'Changes it asks for wait on the Approvals page'],
    ['trusted', 'Trusted', 'Changes it may make happen at once']];
  const radios = modes.map(([v, label, hint]) => {
    const r = el('input', { type: 'radio', name, value: v, checked: (a.mode || 'propose') === v });
    return [v, r, el('label', { class: 'scheck', title: hint }, r, el('span', {}, label, el('small', { class: 'sdim', textContent: ' · ' + hint })))];
  });
  wrap.append(el('fieldset', { class: 'sgroup' }, el('legend', { textContent: 'Changes from an assistant' }),
    el('div', { class: 'smodes' }, ...radios.map((x) => x[2]))));
  const have = new Set(a.folders || []);
  const folders = [...new Set([...(cfg.folders || []), ...have])];
  const boxes = folders.map((f) => {
    const c = el('input', { type: 'checkbox', checked: have.has(f) });
    return [f, c, el('label', { class: 'scheck' }, c, f)];
  });
  if (boxes.length) {
    wrap.append(el('fieldset', { class: 'sgroup' }, el('legend', { textContent: 'Folders it can see (none ticked: the whole library)' }),
      el('div', { class: 'sfolders' }, ...boxes.map((x) => x[2]))));
  }
  return {
    wrap,
    read: () => ({
      mode: (radios.find((x) => x[1].checked) || ['propose'])[0],
      folders: boxes.filter(([, c]) => c.checked).map(([f]) => f),
    }),
  };
}

// Ready-made settings for connecting an assistant to /mcp. The token is pasted here by you and stays in this page:
// the site never shows a token again after it was made.
function integrationsCard() {
  const s = section('Integrations',
    'Connect an AI assistant (Claude Code, Codex or any MCP client) to this site. It can look through your library and ask for changes, '
    + 'which wait on the Approvals page unless you made the agent Trusted. It can never delete, move or rename files, change Setup or print.');
  const url = location.origin + '/mcp';
  const slug = (document.title || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'spooldog';
  const tok = el('input', { type: 'text', placeholder: 'sp_…', autocomplete: 'off', spellcheck: false, autocapitalize: 'off' });
  const steps = cfg.agents.length
    ? 'Paste the token you were shown when you added the agent under Agents (or make it a new token there), then copy the setting for your assistant.'
    : 'Add an agent under Agents first; paste the token it shows you here, then copy the setting for your assistant.';
  s.append(el('p', { class: 'sintro' }, steps), field('Agent token', tok, 'Only kept in this page while it is open.'));
  const snips = [
    ['Claude Code', 'Run in a terminal', (t) => `claude mcp add --transport http ${slug} ${url} --header "Authorization: Bearer ${t}"`],
    ['Codex', 'Add to ~/.codex/config.toml', (t) => `[mcp_servers.${slug.replace(/-/g, '_')}]\nurl = "${url}"\nhttp_headers = { "Authorization" = "Bearer ${t}" }`],
    ['Other MCP clients', 'mcpServers JSON', (t) => JSON.stringify({
      mcpServers: { [slug]: { type: 'http', url, headers: { Authorization: `Bearer ${t}` } } } }, null, 2)],
  ];
  const pres = snips.map(([name, hint, make]) => {
    const pre = el('pre', {});
    const copy = el('button', { type: 'button', class: 'mini', textContent: 'Copy' });
    copy.onclick = () => {
      if (!tok.value.trim()) toast('Paste the agent’s token first, or replace sp_YOUR_TOKEN after pasting.', 5000);
      const txt = pre.textContent;
      if (navigator.clipboard) navigator.clipboard.writeText(txt).then(() => toast(`${name} setting copied`), () => toast('Select the text and copy it by hand.'));
      else toast('Select the text and copy it by hand.');
    };
    s.append(el('div', { class: 'snip' }, el('div', { class: 'shead' }, el('span', {}, el('b', {}, name), el('small', { textContent: ' ' + hint })), copy), pre));
    return [pre, make];
  });
  const draw = () => { const t = tok.value.trim() || 'sp_YOUR_TOKEN'; for (const [pre, make] of pres) pre.textContent = make(t); };
  tok.oninput = draw;
  draw();
  s.append(el('p', { class: 'snote' }, `The address is ${url}. Away from home, reach it through your own VPN or tunnel (for example Tailscale or a Cloudflare tunnel) with the same token; the guide in the project’s docs explains how.`));
  return s;
}

function agentsCard(again) {
  const s = section('Agents',
    'A helper that works on the site for you, such as an AI assistant running on another machine. Each agent has its own token and can only do what you tick here. '
    + 'An agent that may answer the Ask button puts an “Ask <name>” button on every queue item while its helper is running.');
  const alive = new Map(((state.queueData && state.queueData.agents) || []).map((a) => [a.id, a.alive]));
  for (const a of cfg.agents) {
    const p = permBoxes(a.perms);
    const sc = scopeBoxes(a);
    // Saved without making the card again: another agent's ticks and a new one's name may still be waiting.
    const nm = el('b', {}, a.name);
    const st = el('small');
    const about = (perms) => {
      st.textContent = (perms.includes('ask') ? (alive.get(a.id) ? 'Helper is running' : 'Helper is not running right now')
        : 'Does not answer the Ask button') + ` · added ${a.made || ''}`;
    };
    about(a.perms);
    const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
    saveB.onclick = async () => {
      const perms = p.read();
      if (await save({ agent: { id: a.id, perms, ...sc.read() } }, `${a.name} updated`)) about(perms);
    };
    const ren = el('button', { type: 'button', class: 'mini', textContent: 'Rename' });
    ren.onclick = async () => {
      const n = await ask({ title: 'Agent name', text: 'The button on a queue item reads “Ask <name>”.', value: a.name, ok: 'Save', mustChange: true });
      if (n && await save({ agent: { id: a.id, name: n } }, 'Renamed')) { a.name = n.trim(); nm.textContent = a.name; }
    };
    const tok = el('button', { type: 'button', class: 'mini', textContent: 'New token' });
    tok.onclick = async () => {
      if (!await sure({ title: `New token for ${a.name}?`, text: 'The token it uses now stops working at once, so the helper is cut off until it gets the new one.', ok: 'Make a new token', danger: true })) return;
      const r = await save({ agent: { id: a.id, token: true } }, 'New token made');
      if (r && r.token) await showToken(a.name, r.token);
    };
    const rm = el('button', { type: 'button', class: 'mini danger-btn', textContent: 'Remove' });
    rm.onclick = async () => {
      if (!await sure({ title: `Remove ${a.name}?`, text: 'Its token stops working at once and its Ask button disappears.', ok: 'Remove', danger: true })) return;
      if (await save({ agent: { id: a.id, remove: true } }, `${a.name} removed`)) again();
    };
    s.append(el('div', { class: 'sagent' },
      el('div', { class: 'shead' }, nm, st),
      p.wrap, sc.wrap, el('div', { class: 'sacts' }, saveB, ren, tok, rm)));
  }
  const name = text('', 'Name, for example Claude');
  const p = permBoxes(['ask', 'queue']);
  const add = el('button', { type: 'button', class: 'mini sendb', textContent: 'Add agent' });
  add.onclick = async () => {
    const n = name.value.trim();
    if (!n) { toast('Give the agent a name first.'); name.focus(); return; }
    const r = await save({ agent: { name: n, perms: p.read() } }, `${n} added`);
    if (r && r.token) { await showToken(n, r.token); again(); }
  };
  s.append(el('div', { class: 'sagent new' }, el('div', { class: 'shead' }, el('b', {}, 'Add an agent')), field('Name', name), p.wrap, el('div', { class: 'sacts' }, add)));
  s.append(el('p', { class: 'snote' },
    'Permissions limit what a token can do. The site itself has no sign-in: anyone who can open this page on your network can do everything a person can, '
    + 'including this Setup page. Keep the site on a network you trust, and give agents a token instead of open access. Agents can always read; they can never change Setup.'));
  return s;
}

function siteCard(again) {
  const s = section('This site’s address', 'The codes on spool labels open this address. Use the one your phone opens the site with.');
  const url = el('input', { type: 'text', value: cfg.siteUrl || '', placeholder: location.origin, autocomplete: 'off', spellcheck: false, autocapitalize: 'off', inputMode: 'url' });
  const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
  saveB.onclick = async () => { if (await save({ siteUrl: url.value.trim() }, 'Address saved')) again(); };
  s.append(field('Address', url), el('div', { class: 'sacts' }, saveB));
  return s;
}

// Spoolman, the free spool tracker: when an address is set, the Filaments page and the queue's stock lines read
// spools from it. Empty address = off.
function spoolmanCard(again) {
  const s = section('Spoolman',
    'Spoolman is the free spool tracker. Give its address to see your spools from there; leave it empty to use your filament list.');
  const url = el('input', { type: 'text', value: cfg.spoolmanUrl || '', placeholder: 'http://spoolman.local:7912', autocomplete: 'off', spellcheck: false, autocapitalize: 'off', inputMode: 'url' });
  const tracks = el('input', { type: 'checkbox', checked: !!cfg.spoolmanTracksPrints });
  const said = el('p', { class: 'sline smsg', role: 'status' });
  const test = el('button', { type: 'button', class: 'mini', textContent: 'Test' });
  test.onclick = async () => {
    const u = url.value.trim();
    if (!u) { toast('Type Spoolman’s address first.'); url.focus(); return; }
    test.disabled = true;
    said.className = 'sline smsg';
    said.textContent = 'Asking Spoolman…';
    try {
      const r = await fetch('/api/spoolman/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: u }) });
      const j = await r.json().catch(() => ({}));
      said.className = 'sline smsg ' + (j.ok ? 'ok' : 'warn');
      said.textContent = j.message || (j.ok ? 'Spoolman answered' : `No answer (${r.status})`);
    } catch {
      said.className = 'sline smsg warn';
      said.textContent = 'Could not reach this site to test.';
    }
    test.disabled = false;
  };
  const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
  saveB.onclick = async () => {
    const u = url.value.trim();
    if (await save({ spoolmanUrl: u, spoolmanTracksPrints: tracks.checked }, u ? 'Spoolman saved' : 'Spoolman off: using your filament list')) {
      state.filaments = null;
      again();
    }
  };
  s.append(field('Spoolman address', url, 'Empty = off.'),
    el('label', { class: 'scheck' }, tracks, el('span', {}, 'My printer already tells Spoolman what it used',
      el('small', { class: 'sdim', textContent: ' · then this site takes nothing off a spool when a print is done' }))),
    el('div', { class: 'sacts' }, test, saveB), said);
  return s;
}

function costsCard(again) {
  const s = section('Print costs',
    'Type what you paid on each spool (Filaments page, or in Spoolman) and every print shows what it cost. Electricity is added when you give a price per hour.');
  const cur = el('input', { type: 'text', value: cfg.currency || '', placeholder: '$', maxLength: 5, autocomplete: 'off' });
  const power = el('input', { type: 'number', value: cfg.powerPerHour || '', placeholder: 'not counted', min: '0', step: 'any', inputMode: 'decimal' });
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
  b.onclick = async () => {
    // a number box reads as empty when what is in it is no number, which would take the price away
    if (power.validity.badInput) { toast('Electricity per hour is a number, like 0.05, or empty.', 6000); power.focus(); return; }
    if (await save({ currency: cur.value.trim(), powerPerHour: power.value }, 'Print costs saved')) {
      state.filaments = null;
      again();
    }
  };
  s.append(field('Currency sign', cur, 'Shown beside every amount.'), field('Electricity per printing hour', power, 'Empty = not counted.'),
    el('div', { class: 'sacts' }, b));
  return s;
}

function presetsCard(again) {
  const cat = profileCatalog();
  const s = section('Print presets (OrcaSlicer)',
    'A preset is a saved set of print settings. Draft, Everyday, Strong and Fine detail are built in and fit themselves to your printer and nozzle. '
    + 'Add your own here (All settings… shows every OrcaSlicer option), or let an AI assistant connected under Agents suggest some from your print photos and notes.');
  const baseOpts = cat.universal.map((u) => [u.id, u.name]);
  const nozzles = (cat.choices && cat.choices.nozzles) || [0.2, 0.4, 0.6, 0.8];
  const nozzleOpts = nozzles.map((n) => [String(n), `${n} mm`]);
  const supOpts = [['off', 'Off'], ['tree', 'Tree'], ['normal', 'Normal']];
  const r = rows(cat.presets || [], (row, p) => {
    const name = text(p.name, 'Preset name');
    const base = select(p.base || 'everyday', baseOpts);
    const nozzle = select(String(p.nozzle || 0.4), nozzleOpts);
    const layer = el('input', { type: 'number', min: '0.04', max: '1.2', step: '0.02', value: Number(p.layer_height || 0.2).toFixed(2) });
    const infill = el('input', { type: 'number', min: '0', max: '100', step: '5', value: String(p.infill ?? 15) });
    const walls = el('input', { type: 'number', min: '1', max: '12', step: '1', value: String(p.walls ?? 2) });
    const supports = select(p.supports || 'off', supOpts);
    const notes = text(p.notes || '', 'Notes (optional)');
    nozzle.onchange = () => {
      const u = cat.universal.find((x) => x.id === base.value);
      layer.value = defaultLayerFor(Number(nozzle.value) || 0.4, (u && u.layer_ratio) || 0.5).toFixed(2);
    };
    const editAll = el('button', { type: 'button', class: 'mini', textContent: 'All settings…' });
    editAll.hidden = !p.id;
    editAll.onclick = () => openOrcaModal({
      profile: p,
      values: p,
      onSaved: () => again(),
    });
    row.append(
      field('Name', name),
      field('Base', base),
      field('Nozzle', nozzle),
      field('Layer (mm)', layer),
      field('Infill (%)', infill),
      field('Walls', walls),
      field('Supports', supports),
      field('Notes', notes),
      editAll,
    );
    return () => Object.assign({}, p, {
      id: p.id || '',
      name: name.value.trim(),
      base: base.value,
      nozzle: Number(nozzle.value) || 0.4,
      layer_height: Number(layer.value) || 0.2,
      infill: Number(infill.value) || 0,
      walls: Number(walls.value) || 2,
      supports: supports.value,
      notes: notes.value.trim(),
    });
  }, '+ Add preset', () => ({ name: '', base: 'everyday', nozzle: 0.4, layer_height: 0.2, infill: 15, walls: 2, supports: 'off', notes: '' }));
  const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save presets' });
  saveB.onclick = async () => {
    const list = r.read();
    if (unfinished(list, 'name', 'Give each preset a name, or remove it.')) return;
    if (await save({ presets: list }, 'Presets saved')) again();
  };
  s.append(r.list, el('div', { class: 'sacts' }, r.addBtn, saveB));
  return s;
}

function installCard() {
  const s = section('Install as an app', 'In Chrome or Edge, use the install button in the address bar (on Android: menu, then Add to home screen). The app can then open STL, 3MF, OBJ, STEP and G-code files from your computer, and take them from Android’s share menu.');
  if (!window.isSecureContext) s.append(el('p', { class: 'snote' }, 'This address is plain http, so the browser will not offer it. Installing needs HTTPS.'));
  return s;
}

let shown = [];

// The lists a card saves whole. One changed on another page since the cards were made: a card kept from before would
// put the old list back.
const lists = () => JSON.stringify([cfg.categories, cfg.protected, cfg.filing, cfg.agents, profileCatalog().presets]);
let drawn = '';

function render(saved = 'all') {
  const body = $('setupBody');
  const y = $('setup').scrollTop;
  drawn = lists();
  shown = makeCards([
    topCard,
    installCard,
    () => scanCard({ el, section, save }),
    () => sourcesCard({ el, section, onChange }),
    presetsCard,
    categoriesCard,
    librariesCard,
    filingCard,
    siteCard,
    spoolmanCard,
    costsCard,
    () => filamentListCard({ el, section }),
    (again) => aiCard({ el, section, save, render: again }),
    (again) => priorityCard({ el, section, save, render: again }),
    (again) => wishSetupCard({ el, section, save, render: again }),
    agentsCard,
    integrationsCard,
    () => timelapseCard({ el, section }),
    () => notifyCard({ el, section, field }),
    () => backupCard({ el, section, changed: () => { onChange(); render(); } }),
    () => fileListCard({ el, section }),
  ], shown, saved, render);
  body.replaceChildren(...shown, el('p', { class: 'snote' }, `Spooldog ${cfg.version || ''}`));
  $('setup').scrollTop = y;
}

export async function openSetup() {
  $('setup').hidden = false;
  await loadSettings();
  render(lists() === drawn ? 'none' : 'all');      // what was typed and not saved is still there after a look elsewhere
}

export function initSetup(changed) {
  onChange = changed;
  $('sclose').onclick = () => back('#/');
}
