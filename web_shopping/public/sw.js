// Keeps the page itself available without signal; the list is kept by Firestore's own cache.
const CACHE = "shopping-v1";
const SDK = ["app", "auth", "firestore"].map((m) => `https://www.gstatic.com/firebasejs/13.5.1/firebase-${m}.js`);
const SHELL = ["/", "/app.js", "/manifest.webmanifest", "/__/firebase/init.json", ...SDK];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  const cached = url.origin === location.origin ? SHELL.includes(url.pathname) : SDK.includes(url.href);
  if (event.request.method !== "GET" || !cached) return; // never the sign-in handler or Firestore
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        }
        return response;
      })
      .catch(() => caches.match(event.request, { ignoreSearch: true })),
  );
});
