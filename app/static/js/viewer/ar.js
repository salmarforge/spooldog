// Model viewer: AR Quick Look and Scene Viewer (loaded on first use).

import { qpost } from '../api.js';
import { toast } from '../ui.js';
import { mm, stem, $, enc, cfg } from '../utils.js';
import { effective } from './colours.js';
import { arHide } from './panels.js';
import { REFS } from './scene.js';
import { V, scaledSize, canAR, isAndroid } from './state.js';

let arPrefetchT = 0;

function arColours(md) {
  return md.groups.map((g) => {
    const e = effective(md, g);
    return `${g.slot}:${e.hex}:${(e.finish || 'plain').replace(/[:;]/g, '')}`;
  }).join(';');
}

function arSpec() {
  const spec = { items: V.models.map((md) => ({ path: md.path, plate: md.plate, scale: md.scale, c: arColours(md), x: md.root.position.x })), ref: null };
  if (V.refObj && V.refKey !== 'none') spec.ref = { key: V.refKey, x: V.refObj.position.x };
  return spec;
}

function arLabel() {
  const md = V.models[0];
  const s = scaledSize(md);
  const sub = V.models.length > 1
    ? V.models.map((m) => `${mm(scaledSize(m).z)} mm`).join(' vs ')
    : `${mm(s.z)} mm tall · ${md.scale} %`;
  return { title: stem(md.path), sub: sub + (V.refObj && V.refKey !== 'none' ? ` · next to ${REFS[V.refKey].label}` : '') };
}

async function arPrepare(quiet) {
  if (!V.models.length || (quiet && cfg.demoReadOnly)) return null;     // nobody asked yet: no notice in the look-only demo
  const spec = arSpec();
  const faces = V.models.reduce((a, m) => a + (m.total || m.n), 0);
  let r;
  try { r = await qpost('/api/ar', spec); }
  catch (e) { if (!quiet) toast('AR failed: ' + e.message); return null; }
  return { ...r, faces, t0: performance.now() };
}

export async function startAR() {
  if (!V.models.length) return;
  clearInterval(V.arJob && V.arJob.timer);
  $('arbar').hidden = false;
  $('argo').hidden = true;
  $('argoAndroid').hidden = true;
  $('ardlUsdz').hidden = true;
  $('ardlGlb').hidden = true;
  $('arprog').style.width = '4%';
  $('armsg').textContent = 'Preparing AR at real size…';
  const job = await arPrepare(false);
  if (!job) { arHide(); return; }
  V.arJob = job;
  const expect = 1.5 + job.faces / 160000;
  const tick = async () => {
    if (V.arJob !== job) return;
    if (job.state !== 'ready') {
      try {
        const r = await fetch('/api/ar?key=' + job.key);
        const st = await r.json();
        job.state = r.ok ? st.state : 'error';
        job.error = st.error;
      } catch { /* retry */ }
    }
    const el = (performance.now() - job.t0) / 1000;
    if (job.state === 'error') { clearInterval(job.timer); $('armsg').textContent = 'AR failed: ' + (job.error || 'unknown'); return; }
    if (job.state === 'ready') { clearInterval(job.timer); if (!job.done) { job.done = true; arReady(job, el < 1.2); } return; }
    $('arprog').style.width = Math.min(95, 5 + 90 * (1 - Math.exp(-el / expect))) + '%';
    $('armsg').textContent = `Preparing AR at real size… ${el.toFixed(0)} s`;
  };
  job.timer = setInterval(tick, 500);
  tick();
}

function arReady(job, auto) {
  const { title, sub } = arLabel();
  const usdzUrl = `/ar/${job.key}.usdz`;
  const glbUrl = `/ar/${job.key}.glb`;
  $('arprog').style.width = '100%';
  if (canAR) {
    const frag = `#allowsContentScaling=0&checkoutTitle=${enc(title)}&checkoutSubtitle=${enc(sub)}&callToAction=${enc('Add to queue')}`;
    const a = $('argo');
    a.href = usdzUrl + frag;
    a.hidden = false;
    $('armsg').textContent = 'AR is ready: real size, your colours' + (V.models.length > 1 || V.refObj ? ', side by side.' : '.');
    if (auto) a.click();
    return;
  }
  if (isAndroid) {
    const glbAbs = new URL(glbUrl, location.href).href;
    const fallback = location.href;
    const a = $('argoAndroid');
    a.href = `intent://arvr.google.com/scene-viewer/1.0?file=${enc(glbAbs)}&mode=ar_preferred&resizable=false&title=${enc(title)}`
      + `#Intent;scheme=https;package=com.google.ar.core;action=android.intent.action.VIEW;S.browser_fallback_url=${enc(fallback)};end;`;
    a.hidden = false;
    $('armsg').textContent = 'AR is ready: real size, your colours' + (V.models.length > 1 || V.refObj ? ', side by side.' : '.');
    if (auto) a.click();
    return;
  }
  const name = stem(V.models[0].path);
  const u = $('ardlUsdz');
  const g = $('ardlGlb');
  u.href = usdzUrl;
  u.setAttribute('download', name + '.usdz');
  u.title = 'Download AR file for iPhone or iPad';
  u.hidden = false;
  g.href = glbUrl;
  g.setAttribute('download', name + '.glb');
  g.title = 'Download AR file for Android';
  g.hidden = false;
  $('armsg').textContent = 'AR opens on an iPhone, iPad or Android phone. You can download either file here:';
}

export function arPrefetch() {
  if ((!canAR && !isAndroid) || !V.models.length || !V.openPane || (V.models[V.active] && V.models[V.active].draft)) return;
  clearTimeout(arPrefetchT);
  arPrefetchT = setTimeout(() => arPrepare(true), 2500);
}
