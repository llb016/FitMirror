/* FitMirror 手机端 Service Worker：仅缓存静态资源，视频流与 API 始终走网络 */
const CACHE = 'fitmirror-static-v2';
self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/') || u.pathname === '/video_feed') return;
  e.respondWith(
    fetch(e.request).then((res) => {
      if (res.ok && (u.pathname.endsWith('.css') || u.pathname.endsWith('.js') || u.pathname.endsWith('.png'))) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
      }
      return res;
    }).catch(() => caches.match(e.request))
  );
});
