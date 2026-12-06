// Bump this on every deploy that changes any SHELL_ASSETS file. The old cache
// is deleted on activate, so this is what actually forces clients to pick up
// new JS/CSS instead of quietly serving a stale cached copy.
const CACHE_NAME = 'mineguard-shell-v3';
const SHELL_ASSETS = [
  '/',
  '/static/css/style.css',
  '/static/js/app.js',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))))
  );
  self.clients.claim();
});

// Network-first for everything GET (API calls are never intercepted at all -
// see below). This means the app shell (HTML/CSS/JS) always reflects the
// latest deploy when the device is online; the cache only kicks in as an
// offline fallback, instead of the previous stale-while-revalidate approach
// which could silently serve last-deploy's JS for an extra page load after
// an update (a real, confusing bug on its own - not just a cache nicety).
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  if (url.pathname.startsWith('/api/')) {
    return; // never intercept API calls - app.js's own offline queue handles issue POSTs
  }
  if (event.request.method !== 'GET') return;

  event.respondWith(
    fetch(event.request).then((networkResponse) => {
      if (networkResponse && networkResponse.status === 200) {
        const copy = networkResponse.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
      }
      return networkResponse;
    }).catch(() => caches.match(event.request))
  );
});

// Background Sync: when connectivity returns, the browser wakes the service worker;
// we tell every open tab to drain its offline queue (stored in IndexedDB by app.js).
self.addEventListener('sync', (event) => {
  if (event.tag === 'mineguard-sync-issues') {
    event.waitUntil(broadcastSyncRequest());
  }
});

async function broadcastSyncRequest() {
  const clientsList = await self.clients.matchAll();
  clientsList.forEach((client) => client.postMessage({ type: 'MINEGUARD_SYNC_REQUEST' }));
}
