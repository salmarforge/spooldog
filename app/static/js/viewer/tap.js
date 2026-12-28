// A tap on the 3D view: one finger or the left mouse button, down and up again in place. A second finger makes it a gesture.
export function onTap(target, tap, now = () => performance.now()) {
  let downAt = null;
  target.addEventListener('pointerdown', (e) => { downAt = e.isPrimary && !(e.button > 0) ? { x: e.clientX, y: e.clientY, t: now() } : null; });
  target.addEventListener('pointerup', (e) => {
    if (!downAt || !e.isPrimary) return;
    if (Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) > 8 || now() - downAt.t > 500) return;
    tap(e.clientX, e.clientY);
  });
}
