/* The shell is cached so the app opens offline; API answers are network-first and never faked.
   The client ships hashed asset names, so the shell list is read from index.html at install
   instead of being hard-coded — a hard-coded /app.js stopped existing when the React client
   replaced the vanilla script. */
const CACHE = "shopping-agent-shell-v2";
const STABLE = ["/", "/index.html", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png"];

async function shellUrls() {
  const urls = new Set(STABLE);
  try {
    const response = await fetch("/index.html", { cache: "reload" });
    const html = await response.text();
    for (const match of html.matchAll(/(?:src|href)="(\/[^"]+)"/g)) {
      if (!match[1].startsWith("/api/")) urls.add(match[1]);
    }
  } catch (error) {
    /* offline install: the stable shell is cached anyway */
  }
  return [...urls];
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    shellUrls()
      .then((urls) => caches.open(CACHE).then((cache) => cache.addAll(urls)))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(event.request).catch(() => new Response(JSON.stringify({ error: { code: "offline", message: "You are offline; the last answer is still on screen.", hint: "" } }), { status: 503, headers: { "Content-Type": "application/json" } })));
    return;
  }
  event.respondWith(
    caches.match(event.request).then((hit) => hit || fetch(event.request).then((response) => {
      const copy = response.clone();
      caches.open(CACHE).then((cache) => cache.put(event.request, copy));
      return response;
    }))
  );
});
