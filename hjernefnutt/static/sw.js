// Offline reading. The app page, its scripts and the notes and tree you've opened are kept on the device; the network
// always comes first, the copy only when the server can't be reached. Nothing else is kept: writes, keys, status,
// login, search… always go to the server. The login page empties the cache, so notes don't stay behind after logout.
const CACHE = 'hjernefnutt-__VERSION__';  // filled in by the server: a new version starts a fresh cache
const KEEP = /^\/(?:$|vendor\/|pwa\/|api\/note\/|api\/tree$)/;
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin || !KEEP.test(url.pathname)) return;
  const copy = async fail => {  // the kept copy, marked so the page knows it is offline
    const hit = await caches.match(req);
    if (!hit) return fail || Response.error();
    const h = new Headers(hit.headers); h.set('X-Hjernefnutt-Offline', '1');
    return new Response(hit.body, {status: hit.status, statusText: hit.statusText, headers: h});
  };
  e.respondWith(fetch(req).then(r => {
    if ([502, 503, 504].includes(r.status)) return copy(r);  // the proxy answers but the server is down
    if (r.ok && r.type === 'basic' && !r.redirected) { const c = r.clone(); caches.open(CACHE).then(k => k.put(req, c)); }
    return r;
  }, () => copy()));
});
