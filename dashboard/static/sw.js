/* The TV page's safety net.
 *
 * If the browser loads the dashboard while the server is not answering (a restart, an update, a
 * power cut where the screen comes back first), it would normally show its own error page and stay
 * there for good. With this in place it shows a small "waiting" page instead, which keeps trying
 * and opens the dashboard as soon as the server is back.
 *
 * That is all it does: page loads go to the server first, and nothing is stored or served from a
 * copy. Everything else the page asks for is left alone.
 */
const WAITING = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  html, body { height: 100%; margin: 0; background: #0b0f14; color: #9aa7b4; font: 2.2vw/1.4 system-ui, sans-serif; }
  body { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1.2vw; text-align: center; }
  b { color: #e6edf3; font-size: 3vw; font-weight: 600; }
  i { width: 3vw; height: 3vw; border: 0.35vw solid #263241; border-top-color: #5aa9ff; border-radius: 50%; animation: turn 1.2s linear infinite; }
  @keyframes turn { to { transform: rotate(360deg); } }
</style></head>
<body><i></i><b>Waiting for the dashboard to start</b><span>This page opens it by itself as soon as it answers.</span>
<script>
  async function look() {
    try { if ((await fetch("/api/health", { cache: "no-store" })).ok) { location.reload(); return; } } catch (err) { /* not yet */ }
    setTimeout(look, 5000);
  }
  setTimeout(look, 3000);
</script></body></html>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(WAITING, { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } })));
});
