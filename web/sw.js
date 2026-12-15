/* global self, caches, URL */
// Service worker: keeps the app shell available offline. Bump VERSION when the shell list changes.
// Network first, so an online phone always gets the newest files; the cache answers only when offline.
// The deal API (/deals, /dev), the account API (/auth, /me) and config.json are never cached: money state must come from the server.
const VERSION = "v4";
const CACHE = `tratoseguro-shell-${VERSION}`;
const SHELL = [
  "./",
  "index.html",
  "styles.css",
  "tokens.css",
  "app.js",
  "api.js",
  "ilustrado.js",
  "vendor/qrcode.js",
  "manifest.webmanifest",
  "assets/icono.svg",
  "assets/icono-192.png",
  "assets/icono-512.png",
  "assets/icono-maskable-512.png",
  "assets/candado.svg",
  "assets/cerradura.svg",
  "assets/confeti.svg",
  "assets/custodia.svg",
  "assets/disputa.svg",
  "assets/esperando.svg",
  "assets/grano.svg",
  "assets/liberado.svg",
  "assets/reembolsado.svg",
];
const LIVE = /\/(deals|dev|auth|me)(\/|$)|\/config\.json$/;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin || LIVE.test(url.pathname)) return;
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((c) => c.put(request, copy));
        }
        return response;
      })
      .catch(() => caches.match(request).then((hit) => hit ?? caches.match("index.html"))),
  );
});
