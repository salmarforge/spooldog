// Setup: backups of what the site knows (make, download, restore) and the file list as a spreadsheet (CSV).

import { cfg, enc, fmtSize, loadSettings } from './utils.js';
import { state, qpost } from './api.js';
import { sure, toast, toastAction, svgIcon } from './ui.js';
import { whenText, stampText } from './when.js';
import { leaveCloses } from './backcloses.js';

// ---------- File list (CSV): everything, or one folder with all that is below it
export const fileListUrl = (path = '') => '/api/files.csv?path=' + enc(path) + (state.showHidden ? '&hidden=1' : '');

export function downloadFileList(path = '') {
  const a = document.createElement('a');
  a.href = fileListUrl(path);
  a.download = '';
  document.body.append(a);
  a.click();
  a.remove();
  toast('Making the file list…');
}

const REASON = { manual: 'Made by hand', scheduled: 'Scheduled', 'before-restore': 'Made before a restore' };
// made_ts has no zone to get wrong; "made" is the server's clock, for a backup that says nothing else.
const when = (e) => (e.made_ts ? whenText(e.made_ts) : stampText(e.made));
const count = (n) => (n === null || n === undefined ? '–' : String(n));

async function getJson(url) {
  const r = await fetch(url);
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
  return j;
}

// Sends the chosen file as it is; the server checks it and answers with what a restore would replace.
async function uploadBackup(file) {
  const r = await fetch('/api/backup/preview', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: file });
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(j.error || `Upload failed (${r.status})`);
  return j;
}

// The preview: per area, how many there are now and in the backup. Resolves true when the person says Restore.
function previewDialog(el, pv) {
  return new Promise((done) => {
    const d = el('dialog', { class: 'dlg bkdlg' });
    const f = el('form', { method: 'dialog' });
    const rows = pv.areas.map((a) => el('tr', { class: a.now === a.backup ? 'same' : '' },
      el('th', { scope: 'row' }, a.label), el('td', {}, count(a.now)), el('td', {}, count(a.backup))));
    const table = el('table', { class: 'bktable' },
      el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'What'), el('th', { scope: 'col' }, 'Now'), el('th', { scope: 'col' }, 'In the backup'))),
      el('tbody', {}, ...rows));
    const no = el('button', { type: 'button', textContent: 'Cancel' });
    const yes = el('button', { type: 'submit', class: 'go danger', textContent: 'Restore this backup' });
    f.append(
      el('h3', {}, `Restore the backup of ${when(pv)}?`),
      el('p', {}, 'Everything in the “Now” column is replaced by what is in the backup. A dash means there is none.'),
      el('div', { class: 'bkscroll' }, table),
      el('ul', { class: 'bknotes' }, ...pv.notes.map((n) => el('li', {}, n))),
      el('div', { class: 'dbtns' }, no, yes));
    d.append(f);
    document.body.append(d);
    let out = false;
    no.onclick = () => d.close();
    f.onsubmit = (e) => { e.preventDefault(); out = true; d.close(); };
    d.onclose = () => { d.remove(); done(out); };
    leaveCloses(d);
    d.showModal();
    no.focus();
  });
}

export function backupCard({ el, section, changed }) {
  const s = section('Backups',
    'A backup is one zip file with everything Spooldog knows that is not in your files: tags, the hidden list, collections, the queue and its history, '
    + 'catalog rules, print photos and this Setup. Agent tokens are never in it. Your models are not in it either: keep a copy of your library folder yourself.');
  const body = el('div', {}, el('p', { class: 'sline' }, 'Loading…'));
  s.append(body);

  // After a restore everything the page holds is out of date: load the setup again and let the pages reload theirs.
  const reloadAll = async () => {
    await loadSettings();
    Object.assign(state, { collData: null, catRows: null, catLoading: null, recentFiles: null, uploadsData: null, filaments: null, current: null });
    state.catByPath = new Map();
    state.refsCache = new Map();
    changed();
  };

  const run = async (b, fn) => {
    b.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, 7000); } finally { b.disabled = false; }
  };

  async function restore(source, undoOf) {
    const r = await qpost('/api/backup/restore', source);
    await reloadAll();
    if (undoOf) toast('Taken back: everything is as it was before the restore.', 5000);
    else {
      toastAction(`Restored the backup of ${when(r)}.`, 'Undo', async () => {
        try { await restore({ name: r.before }, true); } catch (e) { toast(e.message, 7000); }
      }, 12000);
    }
  }

  async function askAndRestore(pv) {
    if (await previewDialog(el, pv)) await restore(pv.source);
    else if (pv.source.token) toast('Nothing was changed.');
  }

  function fill(d) {
    body.innerHTML = '';
    const sch = d.schedule;
    const every = el('select', {}, ...[['off', 'Off'], ['daily', 'Every day'], ['weekly', 'Every week']]
      .map(([v, t]) => el('option', { value: v, textContent: t, selected: v === sch.every })));
    const keep = el('input', { type: 'number', min: String(d.keep_range[0]), max: String(d.keep_range[1]), step: '1', value: String(sch.keep), inputMode: 'numeric' });
    const pics = el('input', { type: 'checkbox', checked: !!sch.pictures });
    const lapses = el('input', { type: 'checkbox', checked: !!sch.timelapses });
    const saveB = el('button', { type: 'button', class: 'mini sendb', textContent: 'Save' });
    saveB.onclick = () => run(saveB, async () => {
      fill(Object.assign(d, await qpost('/api/backup', { every: every.value, keep: Number(keep.value), pictures: pics.checked, timelapses: lapses.checked })));
      toast(every.value === 'off' ? 'Saved. No backups are made on their own.' : 'Backup schedule saved');
    });
    const field = (label, input) => el('label', { class: 'sfield' }, el('span', {}, label), input);
    body.append(el('div', { class: 'srow bkrow' }, field('Make a backup on its own', every), field('How many to keep', keep),
      el('label', { class: 'scheck' }, pics, 'With print photos'),
      el('label', { class: 'scheck' }, lapses, 'With time-lapses'), saveB));
    let line = 'Backups are kept in the “backups” folder of the data folder. When there are more than you keep, the oldest go.';
    if (sch.every !== 'off' && d.next_ts) {
      const due = new Date(d.next_ts * 1000);
      line = (due <= new Date() ? 'The next one is made within a few minutes. ' : `The next one is due ${whenText(due)}. `) + line;
    }
    body.append(el('p', { class: 'snote bknote' }, line));

    const now = el('button', { type: 'button', class: 'mini sendb', textContent: 'Back up now' });
    now.onclick = () => run(now, async () => {
      Object.assign(d, await qpost('/api/backup/now', { pictures: pics.checked, timelapses: lapses.checked }));
      drawList();             // the choices above stay as they are, saved or not
      toast('Backup made');
    });
    const file = el('input', { type: 'file', accept: '.zip,application/zip', hidden: true });
    const up = el('button', { type: 'button', class: 'mini', textContent: 'Restore from a file…' });
    up.onclick = () => file.click();
    file.onchange = () => {
      const f = file.files[0];
      file.value = '';
      if (!f) return;
      run(up, async () => {
        toast('Checking the file…', 15000);
        const pv = await uploadBackup(f);
        toast('The file is a backup. Check what it would replace.', 2500);
        await askAndRestore(pv);
        await load();
      });
    };
    body.append(el('div', { class: 'sacts' }, now, up, file));

    const list = el('div', { class: 'bklist' });
    body.append(list);
    drawList();

    function drawList() {
      list.replaceChildren();
      if (!d.backups.length) list.append(el('p', { class: 'sline bkempty' }, 'No backups yet. “Back up now” makes the first one.'));
      for (const e of d.backups) {
        const dl = el('a', { class: 'mini', href: '/api/backup/file?name=' + enc(e.name), textContent: 'Download' });
        dl.setAttribute('download', e.name);
        dl.prepend(svgIcon('down', 14));
        const rs = el('button', { type: 'button', class: 'mini', textContent: 'Restore…' });
        rs.disabled = !e.ok;
        rs.onclick = () => run(rs, async () => {
          await askAndRestore(await qpost('/api/backup/preview', { name: e.name }));
          await load();
        });
        const rm = el('button', { type: 'button', class: 'mini danger-btn', textContent: 'Delete' });
        rm.onclick = () => run(rm, async () => {
          if (!await sure({ title: 'Delete this backup?', text: `The backup of ${when(e)} is removed for good.`, ok: 'Delete', danger: true })) return;
          Object.assign(d, await qpost('/api/backup/delete', { name: e.name }));
          drawList();
          toast('Backup deleted');
        });
        list.append(el('div', { class: 'bkitem' },
          el('div', { class: 'bkwhat' }, el('b', {}, when(e)),
            el('small', {}, [e.ok ? (REASON[e.reason] || 'Backup') : 'This file cannot be read', fmtSize(e.size), e.ok && !e.pictures ? 'without photos' : '']
              .filter(Boolean).join(' · '))),
          el('div', { class: 'bkacts' }, dl, rs, rm)));
      }
    }
  }

  async function load() {
    try { fill(await getJson('/api/backup')); } catch (e) {
      body.innerHTML = '';
      body.append(el('p', { class: 'sline' }, 'Could not load the backups: ' + e.message));
    }
  }
  load();
  return s;
}

export function fileListCard({ el, section }) {
  const s = section('File list',
    'A spreadsheet (CSV) with one line per file: where it is, its name, format, size and date, its tags, catalog and licence, and how often you printed it. '
    + 'Take everything, or one folder with all that is inside it.');
  const names = [...new Set([...cfg.categories.map((c) => c.name), ...(cfg.folders || [])])];
  const libs = cfg.protected.filter((p) => !names.includes(p.path));
  const scope = el('select', {}, el('option', { value: '', textContent: 'Everything' }),
    ...names.map((n) => el('option', { value: n, textContent: n })),
    ...libs.map((p) => el('option', { value: p.path, textContent: p.label })));
  const b = el('button', { type: 'button', class: 'mini sendb', textContent: 'Download the list' });
  b.onclick = () => downloadFileList(scope.value);
  s.append(el('div', { class: 'srow bkrow' }, el('label', { class: 'sfield' }, el('span', {}, 'Which files'), scope), b),
    el('p', { class: 'snote' }, 'A folder’s own list is also in its menu: press and hold the folder (right-click on a computer) and choose “File list (CSV)”. '
      + 'Hidden files are in the list only while the eye button at the top is on.'));
  return s;
}
