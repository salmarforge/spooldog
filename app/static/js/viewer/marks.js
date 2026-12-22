// Model viewer: where a print-check line points on the model.

import * as THREE from 'three';
import { checkBox } from '../printcheck.js';
import { V } from './state.js';

export function clearMarks(md) {
  if (!md.marks) return;
  md.mesh.remove(md.marks);
  md.marks.children[0]?.geometry.dispose();
  md.marks.children[0]?.material.dispose();
  md.marks = null;
}

// The marks sit in the mesh's own coordinates (those of the file), so they follow its size.
function mark(md, note) {
  const geo = new THREE.SphereGeometry(Math.max(md.size.x, md.size.y, md.size.z) * 0.02, 16, 12);
  const mat = new THREE.MeshBasicMaterial({ color: 0xffb020, transparent: true, opacity: 0.85, depthTest: false });
  md.marks = new THREE.Group();
  md.marks.userData.kind = note.kind;
  for (const p of note.at) {
    const s = new THREE.Mesh(geo, mat);
    s.position.fromArray(p);
    s.renderOrder = 10;
    md.marks.add(s);
  }
  md.mesh.add(md.marks);
}

export function showCheck(box, md) {
  box.innerHTML = '';
  if (md.draft || md.cad) return;
  if (md.marks && md.marks.userData.scale !== md.scale) clearMarks(md);
  const press = (line, on) => line.setAttribute('aria-pressed', String(on));
  const toggle = (note, line) => {
    const off = md.marks && md.marks.userData.kind === note.kind;
    clearMarks(md);
    for (const l of line.parentElement.querySelectorAll('button')) press(l, false);
    if (off) return;
    mark(md, note);
    md.marks.userData.scale = md.scale;
    press(line, true);
  };
  box.append(checkBox(md.path, md.scale, {
    onTap: toggle,
    onNotes: (notes, inner) => {
      const lines = [...inner.children];
      notes.forEach((n, i) => {
        if (!n.at.length) return;
        const on = V.wantMark === n.kind;
        if (on) { clearMarks(md); mark(md, n); md.marks.userData.scale = md.scale; V.wantMark = null; }
        press(lines[i], !!md.marks && md.marks.userData.kind === n.kind);
      });
    },
  }));
}
