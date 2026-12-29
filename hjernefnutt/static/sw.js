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
// A push is empty and only means "an agent is asking for a secret": what to show comes from the server, with the owner's login
const popup = (title, body, tag, more) => self.registration.showNotification(title, {body, tag, icon: '/pwa/icon-192.png', badge: '/pwa/badge-96.png', ...more});
self.addEventListener('push', e => e.waitUntil((async () => {
  let items;
  try { const r = await fetch('/api/push/popups', {signal: AbortSignal.timeout(8000)}); if (!r.ok || r.redirected) throw 0; items = await r.json(); }
  catch { return popup('An agent is asking for a secret', 'Open the Inbox to see what it needs.', 'secrets', {renotify: true}); }
  const shown = await self.registration.getNotifications();
  for (const n of shown) if (!items.some(m => m.tag === n.tag)) n.close();  // answered elsewhere
  // one that's on screen already is replaced without a sound, not skipped: a browser may still list popups that were swiped away
  for (const m of items) await popup(m.title, m.body, m.tag, {renotify: !shown.some(n => n.tag === m.tag && n.title === m.title), data: m,
    actions: m.answer ? [{action: 'allow', title: `Allow ${m.answer.time}`}, {action: 'dismiss', title: 'Dismiss'}] : []});
})()));
async function answer({title, tag, answer: {sid, kid, asked, minutes, time}}, allow) {  // with the owner's login on this device; the server refuses it if the request has changed
  try {
    const r = await fetch('/api/bitwarden/access', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Hjernefnutt': '1'}, signal: AbortSignal.timeout(15000),
      body: JSON.stringify({sid, kid, asked, mode: allow ? asked : 'dismiss', minutes})});
    if (!r.ok || r.redirected) throw 0;
    if (allow) await popup(`Allowed for ${time}`, title, tag, {silent: true});
  } catch { await popup('That didn’t work', `${title}. Tap to answer in the Inbox.`, tag); }
}
self.addEventListener('notificationclick', e => { const n = e.notification; n.close();
  if (e.action && n.data?.answer) return e.waitUntil(answer(n.data, e.action === 'allow'));
  e.waitUntil(self.clients.matchAll({type: 'window'}).then(async cs => {  // the open app, if there is one: it may hold unsaved text, so it goes there itself
    if (!cs.length) return self.clients.openWindow('/#/inbox');
    await cs[0].focus(); cs[0].postMessage('inbox'); })); });
