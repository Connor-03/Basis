// Basis keeps one complete copy for offline use. A failed install leaves the old copy active.
const CACHE = 'basis-v10';
const SHELL = [
  '/', '/static/app.css', '/static/menu.js', '/static/upgrade.js', '/static/connect.js', '/static/app.js', '/static/whatsnew.js',
  '/static/apple-touch-icon.png', '/static/icon.svg', '/static/icon-192.png', '/static/icon-512.png',
  '/static/manifest.webmanifest', '/static/fonts/fonts.css',
  '/static/fonts/IBMPlexMono-400.woff2', '/static/fonts/IBMPlexMono-500.woff2', '/static/fonts/IBMPlexMono-600.woff2',
  '/static/fonts/IBMPlexSans-400.woff2', '/static/fonts/IBMPlexSans-500.woff2', '/static/fonts/IBMPlexSans-600.woff2'
];
// Other devices need permission for recovery. A denied request would cancel the whole install.
const local = ['localhost', '127.0.0.1'].includes(self.location.hostname);
if (local) SHELL.push('/recover', '/static/recover.js');
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((p) => new Request(p, { cache: 'no-store' })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => /^basis-v\d+$/.test(k) && k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const r = e.request, url = new URL(r.url);
  if (r.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;
  if (!local && ['/recover', '/static/recover.js'].includes(url.pathname)) return;
  // Only a page may get the saved home page. A script or stylesheet that is not in the release fails instead.
  e.respondWith(fetch(r).catch(async () => {
    const c = await caches.open(CACHE);
    if (r.mode !== 'navigate' && (url.pathname === '/' || url.pathname === '/recover')) return Response.error();
    return (await c.match(url.pathname)) || (r.mode === 'navigate' && await c.match('/')) || Response.error();
  }));
});

// notifications sent by the server (fin/push.py)
self.addEventListener('push', (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'Basis', {
    body: d.body || '', tag: d.tag || undefined, data: { url: d.url || '/' }, icon: '/static/icon-192.png', badge: '/static/icon-192.png' }));
});
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
    for (const c of list) { if ('focus' in c) { if ('navigate' in c) c.navigate(url); return c.focus(); } }
    return clients.openWindow(url);
  }));
});
