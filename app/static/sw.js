// Only takes a file shared to the installed site and hands it to the page. It caches nothing of the site, so
// a new release is never held back.

const SHARED = 'spooldog-shared';
const OPENS = /\.(stl|3mf|obj|step|stp|gcode|gco|g)$/i;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'POST' || url.pathname !== '/open-shared') return;
  e.respondWith((async () => {
    const cache = await caches.open(SHARED);
    for (const old of await cache.keys()) await cache.delete(old);
    const files = (await e.request.formData()).getAll('files').filter((f) => f && OPENS.test(f.name || ''));
    for (let i = 0; i < files.length; i++) {
      await cache.put(`/shared/${i}`, new Response(files[i], { headers: { 'X-Name': encodeURIComponent(files[i].name) } }));
    }
    return Response.redirect('/?shared=1', 303);
  })());
});
