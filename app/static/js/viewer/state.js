// Model viewer: the state the parts share.

import * as THREE from 'three';
import { $ } from '../utils.js';

// What the viewer's parts share. A lower part reaches a higher one through `later`, which keeps the imports acyclic.
export const V = {
  renderer: null, scene: null, camera: null, controls: null, plate: null, bedBox: null, refObj: null, running: false,
  models: [],
  plates: [],          // the plates of the file on screen, when it has two or more
  active: 0,
  path: '',           // the library file asked for, from the moment it is, loaded or not
  loadToken: 0,
  unloadedPath: '',   // the file that would not load, for Delete this file
  refKey: 'none',
  lastSingle: null,
  pendingQueueItem: null,
  openPane: null,
  wantMark: null,     // the print-check line tapped in the queue
  selSlotIdx: 0,
  draftClose: null,
  openView: null,     // the camera preset this model opened at (null = the usual top-isometric angle)
  gridBelow: null,    // true while the camera looks up from under the bed grid
  arJob: null,
  localFile: null,    // a file from this device that is on screen, not uploaded
  stopCad: null,      // ends the STEP reader while it works
};
export const later = {};     // openPanel, renderPills, followActive

export const canvas = $('c');

export const canAR = (() => {
  const a = document.createElement('a');
  return !!(a.relList && a.relList.supports && a.relList.supports('ar'));
})();
export const isAndroid = /Android/i.test(navigator.userAgent);

export const getActiveModel = () => (V.models[V.active] && !V.models[V.active].draft ? V.models[V.active] : null);
// The library file on screen, '' for a draft or when nothing is open.
export const shownModel = () => (V.models[V.active] ? (V.models[V.active].draft ? '' : V.models[V.active].path) : V.unloadedPath);
export const hasOpenPanel = () => !!V.openPane;
export const CUT_AXES = ['x', 'y', 'z'];

export const cut = {
  on: false,
  axis: 'z',
  frac: 0.5,
  flip: false,
  plane: new THREE.Plane(new THREE.Vector3(0, 0, -1), 0),
  cap: null,
  backMat: null,
  frontMat: null,
  capMat: null,
};
export const xray = { on: false };

export const isSideDrawer = () => window.innerWidth >= 900;

export function scaledSize(md) { return md.size.clone().multiplyScalar(md.scale / 100); }

export const measure = { on: false, a: null, b: null, objs: [] };
