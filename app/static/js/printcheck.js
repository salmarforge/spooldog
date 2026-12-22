// What to look at before printing: short plain lines from GET /api/check. It only warns.

import { enc } from './utils.js';

const answers = new Map();     // path|scale|version -> promise of the notes
let wanted = null;             // a line tapped in the queue: { path, kind }, marked once the model is open

export function takeWanted(path) {
  const w = wanted && wanted.path === path ? wanted.kind : null;
  wanted = null;
  return w;
}
export const want = (path, kind) => { wanted = { path, kind }; };

const checkable = (path) => /\.(stl|3mf|obj|amf)$/i.test(path);

async function ask(path, scale) {
  for (let i = 0; i < 60; i++) {
    const res = await fetch(`/api/check?path=${enc(path)}&scale=${scale}`);
    if (!res.ok) throw new Error(res.status);
    const r = await res.json();
    if (r.state !== 'working') return r.notes || [];
    await new Promise((done) => setTimeout(done, Math.min(4000, 500 + i * 500)));
  }
  throw new Error('still working');
}

function notesFor(path, scale, version) {
  const key = `${path}|${scale}|${version || ''}`;
  if (!answers.has(key)) {
    answers.set(key, ask(path, scale).catch(() => { answers.delete(key); return []; }));
    if (answers.size > 200) answers.delete(answers.keys().next().value);
  }
  return answers.get(key);
}

const visible = new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    visible.unobserve(e.target);
    e.target.load();
  }
});

// An empty box that fills in once it is on screen. onTap(note) is offered for notes that have a place to show.
export function checkBox(path, scale, { version, onTap, onNotes } = {}) {
  const box = document.createElement('div');
  box.className = 'checks';
  box.setAttribute('aria-live', 'polite');
  if (!checkable(path)) return box;
  box.load = async () => {
    const notes = await notesFor(path, scale || 100, version);
    for (const n of notes) {
      const tap = onTap && n.at.length;
      const line = document.createElement(tap ? 'button' : 'div');
      line.className = 'check';
      line.textContent = n.text;
      if (tap) {
        line.type = 'button';
        line.title = 'Show where on the model';
        line.onclick = () => onTap(n, line);
      }
      box.append(line);
    }
    if (onNotes) onNotes(notes, box);
  };
  visible.observe(box);
  return box;
}
