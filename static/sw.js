/* Gracie PWA Service Worker v4.10.0 — network-first shell only, strictly bypasses /api/* */
const CACHE = "gracie-shell-v4.10.0";
const SHELL = ["/", "/manifest.webmanifest"];

self.addEventListener("install", (ev) => {
  self.skipWaiting();
  ev.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => {}));
});

self.addEventListener("activate", (ev) => {
  ev.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  // Guardrail: NEVER intercept /api/* (SSE streams, chunk uploads, downloads, live endpoints)
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  ev.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.status === 200 && res.type === "basic") {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || caches.match("/")))
  );
});
