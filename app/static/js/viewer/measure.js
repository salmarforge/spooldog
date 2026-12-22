// Model viewer: picking two points (loaded on first use).

import * as THREE from 'three';
import { $ } from '../utils.js';
import { ray, measureReset } from './scene.js';
import { canvas, V, cut, scaledSize, measure } from './state.js';

function pickPoint(clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(
    new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1),
    V.camera,
  );
  const cutMd = cut.on ? V.models[V.active] : null;
  const targets = V.models.map((m) => m.mesh).concat(V.refObj ? [V.refObj] : []);
  const rawHits = ray.intersectObjects(targets, true);
  let best = null;
  const cutHits = [];
  for (const h of rawHits) {
    const isCut = cutMd && h.object === cutMd.mesh;
    if (isCut) {
      if (cut.plane.distanceToPoint(h.point) < -1e-4) continue;
      cutHits.push(h);
    }
    if (!best || h.distance < best.distance) best = h;
  }
  if (cutMd) {
    const capPt = new THREE.Vector3();
    if (ray.ray.intersectPlane(cut.plane, capPt)) {
      const capDist = ray.ray.origin.distanceTo(capPt);
      const rx = cutMd.root.position.x;
      const s = scaledSize(cutMd);
      const eps = 1e-2;
      const inBox = capPt.x >= rx - s.x / 2 - eps && capPt.x <= rx + s.x / 2 + eps
        && capPt.y >= -s.y / 2 - eps && capPt.y <= s.y / 2 + eps
        && capPt.z >= -eps && capPt.z <= s.z + eps;
      if (inBox && (!best || capDist < best.distance + 1e-3)) {
        let winding = 0;
        for (const h of cutHits) {
          if (h.distance <= capDist - 1e-4 || !h.face) continue;
          const d = h.face.normal.dot(ray.ray.direction);
          if (d > 1e-6) winding += 1;
          else if (d < -1e-6) winding -= 1;
        }
        if (winding !== 0) best = { distance: capDist, point: capPt };
      }
    }
  }
  return best;
}

function dot(p) {
  const r = Math.max(0.4, V.camera.position.distanceTo(p) / 160);
  const m = new THREE.Mesh(
    new THREE.SphereGeometry(r, 16, 12),
    new THREE.MeshBasicMaterial({ color: 0x22b573, depthTest: false }),
  );
  m.renderOrder = 10;
  m.position.copy(p);
  V.scene.add(m);
  measure.objs.push(m);
}

function placeMeasureLabel() {
  const mid = measure.a.clone().add(measure.b).multiplyScalar(0.5).project(V.camera);
  const r = canvas.getBoundingClientRect();
  const l = $('mlabel');
  l.style.left = ((mid.x + 1) / 2 * r.width) + 'px';
  l.style.top = ((1 - mid.y) / 2 * r.height) + 'px';
}

measure.place = placeMeasureLabel;

export function tapMeasure(clientX, clientY) {
  if (!measure.on || !V.models.length) return;   // switched off or closed while this file loaded
  const hit = pickPoint(clientX, clientY);
  if (!hit) return;
  if (measure.b) measureReset();
  if (!measure.a) {
    measure.a = hit.point.clone();
    dot(measure.a);
    $('mhint').textContent = 'Now tap the second point';
    return;
  }
  measure.b = hit.point.clone();
  dot(measure.b);
  const g = new THREE.BufferGeometry().setFromPoints([measure.a, measure.b]);
  const line = new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0x22b573, depthTest: false }));
  line.renderOrder = 10;
  V.scene.add(line);
  measure.objs.push(line);
  const d = measure.a.distanceTo(measure.b);
  const v = measure.b.clone().sub(measure.a);
  $('mlabel').innerHTML = `<b>${d.toFixed(1)} mm</b><small>x ${Math.abs(v.x).toFixed(1)} · y ${Math.abs(v.y).toFixed(1)} · z ${Math.abs(v.z).toFixed(1)}</small>`;
  $('mlabel').hidden = false;
  $('mhint').textContent = 'Tap again to start a new measurement';
}
