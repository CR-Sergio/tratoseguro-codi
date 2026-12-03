/* global self, caches, URL */
// Service worker: precaches the app shell so the installed app opens offline; API calls always go to the network.
// Bump VERSION on every change to a precached file; the old cache is deleted on activate.
const VERSION = "v1";
const CACHE = `tratoseguro-${VERSION}`;
const SHELL = [
  "./", "index.html", "app.js", "api.js", "styles.css", "tokens.css", "manifest.webmanifest",
  "vendor/qrcode.js",
  "assets/icono.svg", "assets/icono-192.png", "assets/icono-512.png", "assets/icono-maskable-512.png",
  "assets/candado.svg", "assets/cerradura.svg", "assets/confeti.svg", "assets/custodia.svg", "assets/esperando.svg",
  "assets/grano.svg", "assets/liberado.svg", "assets/reembolsado.svg",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  const mine = url.origin === location.origin;
  const api = url.pathname.startsWith("/deals") || url.pathname.startsWith("/dev") || url.pathname.endsWith("config.json");
  if (e.request.method !== "GET" || !mine || api) return; // the network answers; nothing about a deal is cached
  e.respondWith(caches.match(e.request).then((hit) => hit ?? fetch(e.request)));
});
