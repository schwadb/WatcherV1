// End-to-end checks for the settings page against a running server (mock mode recommended).
// Usage: DASHBOARD_PIN=1234 node tools/check_manage.mjs http://127.0.0.1:8081 /path/to/sample.jpg /path/to/sample.heic /path/to/junk.jpg
import { createRequire } from "node:module";
import { readFileSync as readFileSyncTop } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");

const [base = "http://127.0.0.1:8081", jpg, heic, junk] = process.argv.slice(2);
const PIN = process.env.DASHBOARD_PIN || "";
let failures = 0;
const check = (label, ok, extra = "") => { console.log((ok ? "PASS " : "FAIL ") + label + (extra ? `  (${extra})` : "")); if (!ok) failures++; };
const api = async (path, opts = {}) => {
  const headers = { ...(opts.headers || {}) };
  if (PIN) headers["X-Pin"] = PIN;
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const r = await fetch(base + path, { ...opts, headers });
  let data = null; try { data = await r.json(); } catch (e) {}
  return { status: r.status, data };
};

// ---- API level -------------------------------------------------------------------------------
if (PIN) {
  const r = await fetch(base + "/api/todo", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: "no pin" }) });
  check("write without PIN is refused (401)", r.status === 401, String(r.status));
  const g = await fetch(base + "/api/settings");
  check("settings read without PIN is refused (401)", g.status === 401, String(g.status));
}
const before = (await api("/api/config")).data.config_version;
const item = await api("/api/todo", { method: "POST", json: { text: "Buy milk" } });
check("add to-do item", item.status === 200 && item.data.text === "Buy milk");
const patched = await api(`/api/todo/${item.data.id}`, { method: "PATCH", json: { done: true } });
check("check off to-do item", patched.status === 200 && patched.data.done === true && patched.data.done_on);
const list = await api("/api/todo");
check("to-do list shows the item", list.data.data.items.some((i) => i.id === item.data.id));
const note = await api("/api/notes", { method: "PUT", json: { text: "Dinner at 6" } });
check("save note", note.status === 200 && note.data.text === "Dinner at 6");
const settings = await api("/api/settings");
check("settings read with PIN", settings.status === 200 && settings.data.config.location && settings.data.secrets.FINNHUB_API_KEY, JSON.stringify(settings.data.secrets && settings.data.secrets.FINNHUB_API_KEY));
const bad = await api("/api/settings", { method: "PUT", json: { config: { location: { name: "X", lat: 999, lon: 0, timezone: "Mars/Olympus" } } } });
check("invalid settings rejected with messages", bad.status === 422 && bad.data.errors.length >= 2, (bad.data.errors || []).join(" | "));
const good = await api("/api/settings", { method: "PUT", json: { config: { location: { name: "Lincoln, NE", lat: 40.8, lon: -96.7, timezone: "America/Chicago" }, countdowns: [{ title: "Test day", date: "2099-01-01", icon: "🎉" }], panels: { radar: false } } } });
check("valid settings saved", good.status === 200 && good.data.ok, JSON.stringify(good.data));
const after = (await api("/api/config")).data;
check("hot reload bumped config_version", after.config_version === before + 1, `${before} -> ${after.config_version}`);
check("new location visible without restart", after.location.name === "Lincoln, NE" && after.countdowns.some((c) => c.title === "Test day") && after.panels.radar === false);
const ph = (await api("/api/photos")).data.data;
check("photos carry caption, credit and memory fields", Array.isArray(ph.photos) && ph.photos.every((p) => "caption" in p && "credit" in p) && typeof ph.memories === "number", JSON.stringify(ph.photos.slice(0, 2)));
const wx = (await api("/api/weather")).data.data;
check("weather carries the nowcast, rain line and sun arc", wx.rain && wx.rain.kind === "starts" && wx.rain.soon === true && wx.sun && typeof wx.sun.progress === "number" && Array.isArray(wx.nowcast), JSON.stringify({ rain: wx.rain, sun: wx.sun }));
const health = (await api("/api/health")).data;
check("sources still ok after reload (radar removed)", !("radar" in health.sources) && health.sources.weather.ok);
const zip = await api("/api/zip/68424");
check("ZIP lookup", zip.status === 200 && zip.data.name.startsWith("Plymouth") && zip.data.timezone === "America/Chicago", JSON.stringify(zip.data));
const badChron = await api("/api/settings", { method: "PUT", json: { config: { weather: { takeover_minutes: 500 }, chronalert: { mode: "sideways", url: "ftp://nope", show_seconds: 1 } } } });
check("bad storm-mode / ChronAlert settings rejected", badChron.status === 422 && badChron.data.errors.length >= 3, (badChron.data.errors || []).join(" | "));
const goodChron = await api("/api/settings", { method: "PUT", json: { config: { weather: { takeover: true, takeover_minutes: 15, takeover_sound: false }, chronalert: { mode: "button", url: "http://127.0.0.1:8420/", show_seconds: 60, photo_seconds: 120, open_mode: "window" } } } });
const chronCfg = goodChron.status === 200 ? (await api("/api/config")).data : {};
check("storm-mode / ChronAlert settings saved and visible", goodChron.status === 200 && chronCfg.takeover && chronCfg.takeover.takeover_minutes === 15 && chronCfg.takeover.takeover_sound === false && chronCfg.chronalert && chronCfg.chronalert.mode === "button" && chronCfg.chronalert.open_mode === "window", JSON.stringify([goodChron.data, chronCfg.takeover, chronCfg.chronalert]));
const stockSearch = await api("/api/stocks/search?q=apple");
check("stock search (mock) finds AAPL", stockSearch.status === 200 && stockSearch.data.results.some((r) => r.symbol === "AAPL" && r.name === "Apple"), JSON.stringify(stockSearch.data));
const catalog = await api("/api/news/catalog");
check("feed catalogue has groups", catalog.status === 200 && catalog.data.groups.length >= 4 && catalog.data.groups.every((g) => g.feeds.length), String(catalog.status));
// A tiny web server over fixtures/ stands in for a news site (site.html advertises news.xml).
const { spawn } = await import("node:child_process");
const fixtures = new URL("../fixtures/", import.meta.url).pathname;
const site = spawn("python3", ["-m", "http.server", "8766", "--bind", "127.0.0.1"], { cwd: fixtures, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1200));
try {
  const found = await api("/api/news/find?url=" + encodeURIComponent("http://127.0.0.1:8766/site.html"));
  check("feed finder follows the page's feed link", found.status === 200 && found.data.url === "http://127.0.0.1:8766/news.xml" && found.data.name === "Sample News" && found.data.sample, JSON.stringify(found.data));
  const none = await api("/api/news/find?url=" + encodeURIComponent("http://127.0.0.1:8766/nothing-here"));
  check("feed finder explains when nothing is found", none.status === 404 && /No news feed/.test(none.data.detail || ""), JSON.stringify(none.data));
} finally { site.kill(); }
const newsNow = await api("/api/news");
check("ticker mixes quotes with headlines", newsNow.status === 200 && newsNow.data.data.headlines.some((h) => h.kind === "quote" && h.source === "Quote") && newsNow.data.data.headlines.every((h) => h.title.length <= 200), String(newsNow.status));
const photosNow = await api("/api/photos");
check("slideshow sends captioned paintings beside the photos, with the spacing and order", photosNow.status === 200 && photosNow.data.data.art.some((p) => p.art && p.caption) && !photosNow.data.data.photos.some((p) => p.art) && photosNow.data.data.art_every === 4 && photosNow.data.data.order === "shuffle", String((photosNow.data.data || {}).paintings));
const modernShown = photosNow.data.data.art.filter((p) => p.modern);
check("slideshow includes modern art, credited to the museum with the artist's copyright notice", modernShown.length === 1 && /Alma Thomas, 1972$/.test(modernShown[0].caption) && /^Art Institute of Chicago · © Estate of Alma Thomas/.test(modernShown[0].credit), JSON.stringify(modernShown));
const modernOff = await api("/api/settings", { method: "PUT", json: { config: { photos: { seconds_per_photo: 20, order: "shuffle", max_upload_mb: 25, fit: "fit", art: true, art_every: 4, artists: "", art_modern: false } } } });
const photosNoModern = await api("/api/photos");
check("modern art can be switched off on its own, leaving the other paintings", modernOff.status === 200 && (await api("/api/settings")).data.config.photos.art_modern === false && photosNoModern.data.data.art.length === 3 && !photosNoModern.data.data.art.some((p) => p.modern), JSON.stringify(photosNoModern.data.data.art.map((p) => p.id)));
const modernKept = await api("/api/settings", { method: "PUT", json: { config: { photos: { seconds_per_photo: 20, order: "shuffle", max_upload_mb: 25, fit: "fit", art: true, art_every: 4, artists: "" } } } });
check("modern art: a save that does not mention the switch leaves it as it was", modernKept.status === 200 && (await api("/api/settings")).data.config.photos.art_modern === false);
await api("/api/settings", { method: "PUT", json: { config: { photos: { seconds_per_photo: 20, order: "shuffle", max_upload_mb: 25, fit: "fit", art: true, art_every: 4, artists: "", art_modern: true } } } });
check("modern art: switched back on", (await api("/api/photos")).data.data.art.filter((p) => p.modern).length === 1);
const artOff = await api("/api/settings", { method: "PUT", json: { config: { photos: { seconds_per_photo: 20, order: "shuffle", max_upload_mb: 25, fit: "fit", art: false, art_every: 4, artists: "" }, todo: { max_items: 8 }, news: { feeds: [{ name: "NPR", url: "https://feeds.npr.org/1001/rss.xml" }], quotes: false, quote_every: 3 } } } });
const afterOff = await api("/api/settings");
check("paintings and quotes can be turned off", artOff.status === 200 && afterOff.data.config.photos.art === false && afterOff.data.config.news.quotes === false && (await api("/api/photos")).data.data.paintings === 0, JSON.stringify(afterOff.data.config.photos));
await api("/api/settings", { method: "PUT", json: { config: { photos: { seconds_per_photo: 20, order: "shuffle", max_upload_mb: 25, fit: "fit", art: true, art_every: 4, artists: "" }, todo: { max_items: 8 }, news: { feeds: [{ name: "NPR", url: "https://feeds.npr.org/1001/rss.xml" }], quotes: true, quote_every: 4 } } } });
const leagues = await api("/api/scores/leagues");
check("score leagues listed", leagues.status === 200 && leagues.data.leagues.length >= 3 && leagues.data.all.length >= leagues.data.leagues.length, JSON.stringify(leagues.data.leagues.map((l) => l.key)));
const board = await api("/api/scores?league=football/nfl");
check("scoreboard answers with games", board.status === 200 && board.data.games.length >= 3 && board.data.games[0].home.abbr, `${board.status} ${(board.data.games || []).length}`);
const allBoard = await api("/api/scores?league=all");
check("all-leagues board has sections and league tags", allBoard.status === 200 && allBoard.data.sections.length >= 2 && allBoard.data.games.every((g) => g.league && g.league_label), `${allBoard.status} ${(allBoard.data.sections || []).length}`);
const hsBoard = await api("/api/scores?league=nsaa/fb");
check("high school board answers from the NSAA page", hsBoard.status === 200 && hsBoard.data.games.length > 50 && hsBoard.data.note, `${hsBoard.status} ${(hsBoard.data.games || []).length}`);
const badLeague = await api("/api/scores?league=curling/olympics");
check("unknown league refused", badLeague.status === 404, String(badLeague.status));
const badLeagues = await api("/api/settings", { method: "PUT", json: { config: { scores: { leagues: ["nope/nope"] } } } });
check("empty league list rejected", badLeagues.status === 422, JSON.stringify(badLeagues.data));
await api("/api/settings", { method: "PUT", json: { config: { scores: { leagues: ["football/nfl", "football/college-football", "basketball/nba", "baseball/mlb", "hockey/nhl", "basketball/mens-college-basketball", "nsaa/fb", "nsaa/vb"], high_schools: ["Norris"] } } } });
const outputs = await api("/api/audio/outputs");
check("sound outputs listed", outputs.status === 200 && outputs.data.outputs.length >= 2 && outputs.data.outputs.every((o) => o.label && o.profile.startsWith("output:")), JSON.stringify(outputs.data));
const lib = await api("/api/music/library");
check("music library answers with playlists and device", lib.status === 200 && lib.data.playlists.length >= 2 && lib.data.device_name && typeof lib.data.paired === "boolean", JSON.stringify(lib.data).slice(0, 120));
const playRes = await api("/api/music/play", { method: "POST", json: { uri: lib.data.playlists[0].uri } });
check("play a playlist accepted", playRes.status === 200 && playRes.data.ok, JSON.stringify(playRes.data));
const badAction = await api("/api/music/explode", { method: "POST", json: {} });
check("unknown music action refused", badAction.status === 404, String(badAction.status));
const playerInfo = await api("/api/player");
check("player status answers", playerInfo.status === 200 && typeof playerInfo.data.installed === "boolean" && playerInfo.data.device_name, JSON.stringify(playerInfo.data));
const chronApp = await api("/api/chronalert/app");
check("ChronAlert app info answers", chronApp.status === 200 && "found_path" in chronApp.data && typeof chronApp.data.autostart === "boolean" && typeof chronApp.data.reachable === "boolean", JSON.stringify(chronApp.data));
const badAuto = await api("/api/chronalert/autostart", { method: "POST", json: { on: true, app_path: "/definitely/not/here.AppImage" } });
check("autostart with a missing AppImage is refused with a message", badAuto.status === 422 && /does not exist|not found/.test(badAuto.data.detail || ""), JSON.stringify(badAuto.data));
const chronStatus = await api("/api/chronalert/status");
check("ChronAlert reachability check answers", chronStatus.status === 200 && typeof chronStatus.data.reachable === "boolean" && chronStatus.data.url.startsWith("http"), JSON.stringify(chronStatus.data));
await api("/api/settings", { method: "PUT", json: { config: { weather: { takeover_minutes: 10, takeover_sound: true }, chronalert: { mode: "rotate", open_mode: "iframe", show_seconds: 20, photo_seconds: 20 } } } });
// ---- God's Eye View globe: settings, install (mock), and the globe.localhost proxy ---------------
const http = await import("node:http");
const rawGet = (path, headers) => new Promise((resolve, reject) => {
  const u = new URL(base);
  const req = http.request({ host: u.hostname, port: u.port || 80, path, method: "GET", headers, setHost: false }, (res) => {
    let body = ""; res.setEncoding("utf8"); res.on("data", (c) => body += c); res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body }));
  });
  req.on("error", reject); req.end();
});
const basePort = new URL(base).port || "80";
const globeHeaders = { Host: `globe.localhost:${basePort}`, Origin: `http://globe.localhost:${basePort}`, Via: "1.1 test" };
const stub = http.createServer((req, res) => {
  res.setHeader("X-Frame-Options", "DENY"); res.setHeader("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'"); res.setHeader("Content-Type", "text/html");
  res.end(`<html><body id="stub">stub ${req.headers.host} ${req.headers.origin || "-"} ${req.headers.via || "-"} ${req.url}</body></html>`);
});
await new Promise((r) => stub.listen(0, "127.0.0.1", r));
const stubPort = stub.address().port;
const globeStatus = await api("/api/globe/status");
check("globe status answers", globeStatus.status === 200 && typeof globeStatus.data.reachable === "boolean" && globeStatus.data.port > 0, JSON.stringify(globeStatus.data));
const globeApp = await api("/api/globe/app");
check("globe app info answers", globeApp.status === 200 && typeof globeApp.data.installed === "boolean" && typeof globeApp.data.autostart === "boolean" && Array.isArray((globeApp.data.install || {}).log), JSON.stringify(globeApp.data));
const badPort = await api("/api/settings", { method: "PUT", json: { config: { globe: { enabled: false, port: 80 } } } });
check("globe port outside 1024-65535 rejected", badPort.status === 422, JSON.stringify(badPort.data));
const badGlobeAuto = await api("/api/globe/autostart", { method: "POST", json: { on: true } });
check("globe autostart refused before install", badGlobeAuto.status === 422 && /not installed/.test(badGlobeAuto.data.detail || ""), JSON.stringify(badGlobeAuto.data));
await api("/api/settings", { method: "PUT", json: { config: { globe: { enabled: false, port: stubPort } } } });
const inst = await api("/api/globe/install", { method: "POST", json: {} });
const instAgain = await api("/api/globe/install", { method: "POST", json: {} });
check("globe install starts once", inst.status === 200 && inst.data.install.running === true && instAgain.status === 409, `${inst.status} ${instAgain.status}`);
await new Promise((r) => setTimeout(r, 4500));
const instDone = await api("/api/globe/app");
check("mock install finishes and turns the TV button on", instDone.data.install.running === false && instDone.data.install.exit_code === 0 && instDone.data.enabled === true && (await api("/api/config")).data.globe.enabled === true, JSON.stringify(instDone.data.install));
const viaProxy = await rawGet("/hello?x=1", globeHeaders);
check("globe.localhost is proxied to the app with framing headers removed", viaProxy.status === 200 && !("x-frame-options" in viaProxy.headers) && viaProxy.headers["content-security-policy"] === "default-src 'self'" && viaProxy.body.includes(`stub 127.0.0.1:${stubPort} http://127.0.0.1:${stubPort} - /hello?x=1`), `${viaProxy.status} ${JSON.stringify(viaProxy.headers)} ${viaProxy.body}`);
const foreign = await rawGet("/", { ...globeHeaders, "X-Forwarded-For": "9.9.9.9" });  // uvicorn reads this as a client at 9.9.9.9
check("globe.localhost is refused for clients that are not this computer", foreign.status === 403, String(foreign.status));
const notGlobe = await rawGet("/api/config", { Host: `localhost:${basePort}` });
check("other host names are not proxied", notGlobe.status === 200 && notGlobe.body.includes("config_version"));
const tun = await api("/api/tunnel");
check("tunnel status answers", tun.status === 200 && typeof tun.data.installed === "boolean" && typeof tun.data.connected === "boolean" && "hostname" in tun.data && Array.isArray((tun.data.install || {}).log), JSON.stringify(tun.data));
if (PIN.length >= 6) {
  const badHost = await api("/api/tunnel/install", { method: "POST", json: { token: "", hostname: "not a host" } });
  check("bad public name refused", badHost.status === 422 && /remote.hostname/.test(badHost.data.detail || ""), JSON.stringify(badHost.data));
  const badTok = await api("/api/tunnel/install", { method: "POST", json: { token: "short", hostname: "" } });
  check("bad tunnel token refused", badTok.status === 422 && /token/.test(badTok.data.detail || ""), JSON.stringify(badTok.data));
  const tunGo = await api("/api/tunnel/install", { method: "POST", json: { token: "", hostname: "board.example.com" } });
  check("tunnel install starts (mock) and keeps the public name", tunGo.status === 200 && tunGo.data.install.running === true && (await api("/api/config")).status === 200, JSON.stringify(tunGo.data));
  await new Promise((r) => setTimeout(r, 3500));
  const tunDone = await api("/api/tunnel");
  check("mock tunnel install finishes and remembers the name", tunDone.data.install.running === false && tunDone.data.install.exit_code === 0 && tunDone.data.hostname === "board.example.com", JSON.stringify(tunDone.data));
} else {
  const shortPin = await api("/api/tunnel/install", { method: "POST", json: { token: "", hostname: "board.example.com" } });
  check("remote access can't be set up without a PIN of 6 or more characters", shortPin.status === 422 && /PIN of at least 6/.test(shortPin.data.detail || ""), JSON.stringify(shortPin.data));
}
if (!PIN) {
  const viaTunnel = await fetch(base + "/api/todo", { method: "POST", headers: { "Content-Type": "application/json", "cf-connecting-ip": "203.0.113.9" }, body: JSON.stringify({ text: "from outside" }) });
  check("without a PIN, a change arriving through the tunnel is refused", viaTunnel.status === 403, String(viaTunnel.status));
  const readViaTunnel = await fetch(base + "/api/config", { headers: { "cf-connecting-ip": "203.0.113.9" } });
  check("without a PIN, nothing can be read through the tunnel either", readViaTunnel.status === 403 && (await fetch(base + "/photos/00000000000000000000.jpg", { headers: { "cf-connecting-ip": "203.0.113.9" } })).status === 403, String(readViaTunnel.status));
}
// ---- sign-in, lockout and outside visitors -----------------------------------------------------
const OUT = { "cf-connecting-ip": "203.0.113.9" };
const sess0 = await (await fetch(base + "/api/session", { headers: OUT })).json();
check("the sign-in status is open to outside visitors and says where they came from", sess0.remote === true && sess0.pin_set === !!PIN && sess0.signed_in === false, JSON.stringify(sess0));
const outPage = await fetch(base + "/manage", { headers: OUT });
const outStatic = await fetch(base + "/static/manage.js", { headers: OUT });
const outHome = await fetch(base + "/", { headers: OUT, redirect: "manual" });
check("outside visitors can load the sign-in page, and the dashboard address sends them to it", outPage.status === 200 && outStatic.status === 200 && outHome.status === 307 && outHome.headers.get("location") === "/manage", `${outPage.status} ${outStatic.status} ${outHome.status}`);
const foreignSite = await fetch(base + "/api/todo", { method: "POST", headers: { "Content-Type": "text/plain", Origin: "https://evil.example", ...(PIN ? { "X-Pin": PIN } : {}) }, body: JSON.stringify({ text: "from another website" }) });
const foreignSite2 = await fetch(base + "/api/todo", { method: "POST", headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "cross-site", ...(PIN ? { "X-Pin": PIN } : {}) }, body: JSON.stringify({ text: "from another website" }) });
const ownSite = await fetch(base + "/api/notes", { method: "PUT", headers: { "Content-Type": "application/json", Origin: base, ...(PIN ? { "X-Pin": PIN } : {}) }, body: JSON.stringify({ text: "Dinner at 6" }) });
check("a change sent by another website is refused; the same change from our own page is accepted", foreignSite.status === 403 && foreignSite2.status === 403 && ownSite.status === 200 && !(await api("/api/todo")).data.data.items.some((i) => /another website/.test(i.text)), `${foreignSite.status} ${foreignSite2.status} ${ownSite.status}`);
const spotErr = await fetch(base + "/api/spotify/callback?error=" + encodeURIComponent("<script>alert(1)</script>"));
const spotBody = await spotErr.text();
check("the Spotify sign-in page shows text from the link as text, never as markup", spotErr.status === 400 && !spotBody.includes("<script>") && spotBody.includes("&lt;script&gt;") && /default-src 'none'/.test(spotErr.headers.get("content-security-policy") || ""), spotBody);
const badSecrets = [];
for (const secrets of [{ DASHBOARD_PIN: "fam pin #1" }, { DASHBOARD_PIN: "12" }, { FINNHUB_API_KEY: "abc\rEVIL=1" }, { FINNHUB_API_KEY: "abc\nEVIL=1" }, { OUTLOOK_ICS_URL: "https://x.example/a.ics ${DASHBOARD_PIN}" }]) badSecrets.push((await api("/api/settings", { method: "PUT", json: { secrets } })).status);
check("keys that would be cut short or add lines to the secrets file are refused (space, #, line break, too short)", badSecrets.every((code) => code === 422), badSecrets.join());
const notChron = await api("/api/chronalert/autostart", { method: "POST", json: { on: true, app_path: new URL("../README.md", import.meta.url).pathname } });
check("only the ChronAlert download can be set to start with the computer", notChron.status === 422 && /not the ChronAlert app/.test(notChron.data.detail || ""), JSON.stringify(notChron.data));
if (PIN) {
  const outRead = await fetch(base + "/api/config", { headers: OUT });
  const outPhoto = await fetch(base + "/photos/00000000000000000000.jpg", { headers: OUT });
  check("outside visitors can read nothing before signing in (401)", outRead.status === 401 && outPhoto.status === 401 && (await fetch(base + "/api/calendar", { headers: OUT })).status === 401, `${outRead.status} ${outPhoto.status}`);
  check("at home, the TV still reads without signing in", (await fetch(base + "/api/config")).status === 200);
  const GUESSER = { "Content-Type": "application/json", "cf-connecting-ip": "198.51.100.7" };
  const tries = [];
  for (let i = 0; i < 6; i++) tries.push(await fetch(base + "/api/pin", { method: "POST", headers: GUESSER, body: JSON.stringify({ pin: "wrong" + i }) }));
  const rightButLocked = await fetch(base + "/api/pin", { method: "POST", headers: GUESSER, body: JSON.stringify({ pin: PIN }) });
  check("wrong PINs: four are simply refused, the fifth starts a wait, and during the wait even the right PIN is refused", tries.slice(0, 4).every((r) => r.status === 401) && tries[4].status === 429 && tries[5].status === 429 && Number(tries[4].headers.get("retry-after")) >= 20 && rightButLocked.status === 429, tries.map((r) => r.status).join() + " " + rightButLocked.status);
  const signIn = await fetch(base + "/api/pin", { method: "POST", headers: { "Content-Type": "application/json", ...OUT }, body: JSON.stringify({ pin: PIN }) });
  const setCookie = signIn.headers.get("set-cookie") || "";
  const cookie = setCookie.split(";")[0];
  check("the wait applies to the guesser only; signing in gives a random token, not the PIN, in a cookie scripts can't read", signIn.status === 200 && /^dashboard_session=[\w-]{40,}$/.test(cookie) && !setCookie.includes(PIN) && /HttpOnly/i.test(setCookie) && /Secure/i.test(setCookie) && /SameSite=lax/i.test(setCookie), setCookie.replace(/=[^;]+/, "=…"));
  const outSigned = await fetch(base + "/api/config", { headers: { ...OUT, Cookie: cookie } });
  const outWrite = await fetch(base + "/api/notes", { method: "PUT", headers: { "Content-Type": "application/json", ...OUT, Cookie: cookie }, body: JSON.stringify({ text: "Dinner at 6" }) });
  const sess1 = await (await fetch(base + "/api/session", { headers: { ...OUT, Cookie: cookie } })).json();
  check("once signed in, an outside visitor can read and change things", outSigned.status === 200 && outWrite.status === 200 && sess1.signed_in === true, `${outSigned.status} ${outWrite.status}`);
  const forged = await fetch(base + "/api/config", { headers: { ...OUT, Cookie: "dashboard_session=" + "A".repeat(43) + "; dashboard_pin=" + PIN } });
  check("a made-up token, or the old cookie that held the PIN, is not accepted", forged.status === 401, String(forged.status));
}
await api("/api/settings", { method: "PUT", json: { config: { remote: { hostname: "" } } } });
const badPkg = await api("/api/packages", { method: "POST", json: { number: "12", label: "x" } });
check("bad tracking number refused", badPkg.status === 422 && /tracking number/.test(badPkg.data.detail || ""), JSON.stringify(badPkg.data));
const pkg = await api("/api/packages", { method: "POST", json: { number: "1Z999AA10123456784", label: "New shoes" } });
check("package added (mock)", pkg.status === 200 && pkg.data.item.number === "1Z999AA10123456784", JSON.stringify(pkg.data));
const pkgDup = await api("/api/packages", { method: "POST", json: { number: "1z999aa10123456784", label: "again" } });
check("duplicate package refused", pkgDup.status === 409);
const pkgs = (await api("/api/packages")).data.data;
check("packages listed with a status and an arrival day", pkgs.items.some((p) => p.number === "1Z999AA10123456784" && p.status_text === "Out for delivery" && /Arriving|Expected/.test(p.eta_text)), JSON.stringify(pkgs.items));
const posted = await api("/api/messages", { method: "POST", json: { text: "Dad lands at 6:30", from: "Mom", ttl: "4h" } });
check("message posted", posted.status === 200 && posted.data.id && posted.data.expires, JSON.stringify(posted.data));
const badMsg = await api("/api/messages", { method: "POST", json: { text: "   ", ttl: "4h" } });
check("empty message refused", badMsg.status === 422);
const msgs = (await api("/api/messages")).data;
check("messages listed for the TV", msgs.data.items.some((m) => m.id === posted.data.id && m.text === "Dad lands at 6:30"), JSON.stringify(msgs.data));
const badNight = await api("/api/settings", { method: "PUT", json: { config: { display: { night_from: "25:99" } } } });
check("bad night-mode time rejected", badNight.status === 422 && /night_from/.test((badNight.data.errors || []).join(" ")), JSON.stringify(badNight.data));
const nowHM = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "America/Chicago" }).format(new Date());
const nightOn = await api("/api/settings", { method: "PUT", json: { config: { display: { night_mode: true, night_from: nowHM, night_to: nowHM < "23:00" ? "23:59" : "00:30" } } } });
check("night-mode window saved", nightOn.status === 200 && (await api("/api/config")).data.display.night_mode === true, JSON.stringify(nightOn.data));
const badPages = await api("/api/settings", { method: "PUT", json: { config: { pages: { seconds: 5 } } } });
check("pages: too-short page time rejected", badPages.status === 422 && /pages.seconds/.test((badPages.data.errors || []).join(" ")), JSON.stringify(badPages.data));
const okPages = await api("/api/settings", { method: "PUT", json: { config: { pages: { cycle: true, seconds: 15, list: ["news", "bogus", "weather", "home", "photos", "family", "sports", "markets", "cameras"] }, news: { video: "abc", page_images: true } } } });
const pagesCfg = (await api("/api/config")).data.pages;
check("pages: unknown names dropped, home first, pages in their fixed order", okPages.status === 200 && pagesCfg.list.join() === "home,weather,photos,family,sports,news,markets" && pagesCfg.seconds === 15, JSON.stringify(pagesCfg));
// ---- events added from the phone: stored here, shown with the published calendars ----
for (const old of (await api("/api/events")).data.events.filter((e) => /^Check /.test(e.title))) await api(`/api/events/${old.id}`, { method: "DELETE" });  // left by a stopped run
const evInfo = (await api("/api/events")).data;
const evBad = [];
for (const json of [{ title: "", date: evInfo.today }, { title: "x", date: "not a day" }, { title: "x", date: evInfo.today, time: "10:00", end_time: "09:00" }, { title: "x", date: "2020-01-01" }]) evBad.push(await api("/api/events", { method: "POST", json }));
check("events: no name, a bad day, an end before the start, or a day already past is refused with a reason", evBad.every((r) => r.status === 422 && r.data.detail) && /passed/.test(evBad[3].data.detail), evBad.map((r) => r.status + " " + (r.data.detail || "")).join(" | "));
const evAdd = await api("/api/events", { method: "POST", json: { title: "Check recital", date: evInfo.today, time: "", end_time: "", repeat: "weekly" } });
const waitForCalendar = async (test) => { for (let i = 0; i < 20; i++) { const d = (await api("/api/calendar")).data.data; if (test(d)) return d; await new Promise((r) => setTimeout(r, 250)); } return (await api("/api/calendar")).data.data; };
const calWith = await waitForCalendar((d) => d.days[0].events.some((e) => e.title === "Check recital"));
const calEv = calWith.days[0].events.find((e) => e.title === "Check recital") || {};
const calLegend = calWith.calendars.find((c) => c.name === "Added here") || {};
check("events: one added from the phone is on the TV's calendar today, all day, in its own colour, and again a week later", evAdd.status === 200 && evAdd.data.id && calEv.all_day === true && calEv.calendar === "Added here" && /^#[0-9a-f]{6}$/i.test(calLegend.color || "") && calEv.color === calLegend.color && !calWith.calendars.slice(0, -1).some((c) => c.color === calLegend.color) && (calWith.days.length < 8 || calWith.days[7].events.some((e) => e.title === "Check recital")), JSON.stringify({ calEv, calLegend, days: calWith.days.length }));
const evPut = await api(`/api/events/${evAdd.data.id}`, { method: "PUT", json: { title: "Check concert", date: evInfo.today, time: "", end_time: "", repeat: "none" } });
const calChanged = await waitForCalendar((d) => d.days[0].events.some((e) => e.title === "Check concert"));
const evList = (await api("/api/events")).data.events;
check("events: changing one updates the TV and the phone's list (no longer repeating)", evPut.status === 200 && calChanged.days[0].events.some((e) => e.title === "Check concert") && !calChanged.days.some((d) => d.events.some((e) => e.title === "Check recital")) && evList.some((e) => e.id === evAdd.data.id && e.title === "Check concert" && e.next === evInfo.today && e.repeat === "none"), JSON.stringify(evList));
check("events: changing one that is gone says so", (await api("/api/events/nope", { method: "PUT", json: { title: "x", date: evInfo.today } })).status === 404);
// ---- chore chart: people, their chores by day, today's ticks ----
const wipeChores = async () => { for (const c of (await api("/api/chores")).data.data.chores) await api(`/api/chores/${c.id}`, { method: "DELETE" }); return api("/api/chores/people", { method: "PUT", json: { people: [] } }); };
await wipeChores();  // anything left by a stopped run
const chPeople = await api("/api/chores/people", { method: "PUT", json: { people: [{ name: "Check Anna", color: "#ff6b6b" }, { name: "Check Ben", color: "not a color" }] } });
const [chAnna, chBen] = chPeople.status === 200 ? chPeople.data.data.people : [{}, {}];
check("chores: people are saved with their colors (a bad one is swapped)", chPeople.status === 200 && chPeople.data.ok === true && chAnna.name === "Check Anna" && chAnna.color === "#ff6b6b" && /^#[0-9a-f]{6}$/.test(chBen.color || "") && chAnna.id && chBen.id && chAnna.id !== chBen.id, JSON.stringify(chPeople.data));
const chToday = (new Date(chPeople.data.data.date + "T12:00:00").getDay() + 6) % 7;  // Monday = 0
const chBad = [];
for (const json of [{ title: "" }, { title: "x", who: "nobody" }, { title: "x", days: [9] }]) chBad.push(await api("/api/chores", { method: "POST", json }));
chBad.push(await api("/api/chores/people", { method: "PUT", json: { people: [{ name: "Twin" }, { name: "twin" }] } }));
check("chores: no name, an unknown person, a bad day, or two people with one name is refused with a reason", chBad.every((r) => r.status === 422 && r.data.detail), chBad.map((r) => r.status + " " + (r.data.detail || "")).join(" | "));
await api("/api/chores", { method: "POST", json: { title: "Check feed the dog", who: chAnna.id, days: [0, 1, 2, 3, 4, 5, 6] } });
await api("/api/chores", { method: "POST", json: { title: "Check another day", who: chBen.id, days: [(chToday + 1) % 7] } });
await api("/api/chores", { method: "POST", json: { title: "Check make bed", who: chBen.id, days: [chToday] } });
const chAdded = (await api("/api/chores", { method: "POST", json: { title: "Check tidy up", who: "", days: [] } })).data.data;
const chId = (title) => (chAdded.chores.find((c) => c.title === title) || {}).id;
check("chores: today's list has only the chores for today, in the order of the people; the chart has them all", chAdded.today.map((r) => r.title).join("|") === "Check feed the dog|Check make bed|Check tidy up" && chAdded.chores.length === 4 && chAdded.total === 3 && chAdded.done === 0 && chAdded.chores.find((c) => c.title === "Check feed the dog").days_words === "Every day", JSON.stringify(chAdded.today));
const chTick = await api(`/api/chores/${chId("Check feed the dog")}/done`, { method: "POST", json: { done: true } });
const chSeen = (await api("/api/chores")).data;
check("chores: ticking one counts for the person, today and this week", chTick.status === 200 && chSeen.ok === true && chSeen.data.done === 1 && chSeen.data.today[0].done === true && JSON.stringify(chSeen.data.people.map((p) => [p.total, p.done, p.week])) === "[[1,1,1],[1,0,0]]", JSON.stringify(chSeen.data.people));
const chNot = [await api(`/api/chores/${chId("Check another day")}/done`, { method: "POST", json: { done: true } }), await api("/api/chores/nope/done", { method: "POST", json: { done: true } }), await api("/api/chores/nope", { method: "PUT", json: { title: "x" } })];
check("chores: ticking a chore for another day, or one that is gone, says so", chNot.every((r) => r.status === 404 && r.data.detail), chNot.map((r) => r.status).join(" "));
const chMoved = await api(`/api/chores/${chId("Check make bed")}`, { method: "PUT", json: { title: "Check make the bed", who: chAnna.id, days: [] } });
check("chores: changing one moves it to the other person", chMoved.status === 200 && JSON.stringify(chMoved.data.data.people.map((p) => [p.total, p.done])) === "[[2,1],[0,0]]" && chMoved.data.data.chores.some((c) => c.title === "Check make the bed" && c.who === chAnna.id), JSON.stringify(chMoved.data.data.people));
// ---- markets page: snapshot, validation, search, update now ----
const mkEnv = (await api("/api/markets")).data;
const mkCorn = ((mkEnv.data || {}).items || []).find((i) => i.symbol === "ZC=F") || {};
const mkApple = ((mkEnv.data || {}).items || []).find((i) => i.symbol === "AAPL") || {};
check("markets: snapshot of the list (unknown symbol reported, not fatal), futures with contract and unit, stock fundamentals", mkEnv.ok && mkEnv.data.items.length === 11 && mkEnv.data.missing.length === 1 && mkEnv.data.missing[0].symbol === "BADONE" && mkCorn.name === "Corn" && mkCorn.contract && mkCorn.unit === "/bu" && mkCorn.currency === "USX" && mkApple.pe > 0 && mkApple.market_cap > 0 && mkApple.headline && mkApple.spark.length > 40 && Object.keys(mkApple.perf).join() === "1W,1M,3M,YTD,1Y" && mkEnv.data.times.length === 3, JSON.stringify({ ok: mkEnv.ok, err: mkEnv.error, n: (mkEnv.data || {}).items?.length, mkCorn: { ...mkCorn, spark: undefined } }));
const mkSaved = (await api("/api/settings")).data.config.markets;
const tooMany = await api("/api/settings", { method: "PUT", json: { config: { markets: { symbols: Array.from({ length: 51 }, (_, i) => ({ symbol: `T${i}` })) } } } });
check("markets: more than 50 symbols refused", tooMany.status === 422 && /at most 50/.test((tooMany.data.errors || []).join(" ")), JSON.stringify(tooMany.data));
const badSym = await api("/api/settings", { method: "PUT", json: { config: { markets: { symbols: [{ symbol: "A B" }], times: ["25:00"] } } } });
check("markets: a bad symbol and a bad update time are refused", badSym.status === 422 && /isn't a symbol/.test((badSym.data.errors || []).join(" ")) && /markets.times/.test((badSym.data.errors || []).join(" ")), JSON.stringify(badSym.data));
check("markets: settings show the list and the automatic update times", mkSaved.symbols.length === 12 && mkSaved.auto_times.join() === "08:00,12:00,15:30" && mkSaved.seconds === 12, JSON.stringify(mkSaved));
const mkFound = (await api("/api/markets/search?q=corn")).data;
check("markets: search finds the corn future", (mkFound.results || []).some((r) => r.symbol === "ZC=F" && r.type === "Commodity"), JSON.stringify(mkFound));
const mkNow = await api("/api/markets/update", { method: "POST" });
check("markets: Update now takes a fresh snapshot", mkNow.status === 200 && mkNow.data.ok && mkNow.data.data.items.length === 11, JSON.stringify({ s: mkNow.status, e: mkNow.data.error }));
// ---- cameras: setup validation, passwords never come back, status and stills stay at home ----
const camBad = await api("/api/cameras/setup", { method: "PUT", json: { list: [{ name: "Front yard", kind: "battery", password: "secret12" }, { name: "Kitchen", kind: "wired", address: "192.168.1.60", password: "abc" }], popup_seconds: 5 } });
const camErrs = (camBad.data.errors || []).join(" | ");
check("cameras: a battery camera without UID, a short password and a bad pop-up time are refused", camBad.status === 422 && /UID/.test(camErrs) && /6 to 31/.test(camErrs) && /popup_seconds/.test(camErrs), camErrs);
const camOk = await api("/api/cameras/setup", { method: "PUT", json: { list: [
  { name: "Kitchen", kind: "wired", address: "192.168.1.60", username: "admin", password: "kitchen123", popup: false },
  { name: "Front yard", kind: "battery", uid: "95270000ABCDEFGH", username: "admin", password: "frontyard1", popup: true },
  { name: "Back yard", kind: "battery", uid: "95270000ZYXWVUTS", username: "admin", password: "backyard12" }], popup_seconds: 20 } });
check("cameras: three cameras saved", camOk.status === 200 && camOk.data.ok && camOk.data.count === 3, JSON.stringify(camOk.data));
const camSetup = (await api("/api/cameras/setup")).data;
check("cameras: the setup lists them with 'password saved' and never sends a password back", camSetup.cameras.length === 3 && camSetup.cameras.every((c) => c.password_set) && !JSON.stringify(camSetup).includes("kitchen123") && camSetup.popup_seconds === 20 && camSetup.cameras[1].uid === "95270000ABCDEFGH", JSON.stringify(camSetup.cameras));
const camKeep = await api("/api/cameras/setup", { method: "PUT", json: { list: camSetup.cameras.map((c) => ({ ...c, password: "" })), popup_seconds: 20 } });
check("cameras: saving again with blank passwords keeps the saved ones", camKeep.status === 200 && camKeep.data.ok, JSON.stringify(camKeep.data));
await new Promise((r) => setTimeout(r, 2500));
const camStatus = (await api("/api/cameras/status")).data;
const yard = camStatus.cameras.find((c) => c.slug === "front-yard") || {};
check("cameras: status for the TV (wired online, battery asleep with its charge)", camStatus.cameras.length === 3 && camStatus.ws_port === 8655 && camStatus.cameras[0].online && camStatus.cameras[0].kind === "wired" && yard.asleep && yard.battery && yard.battery.percent === 82, JSON.stringify(camStatus));
const camOut = { "cf-connecting-ip": "203.0.113.9" };  // even a signed-in outside visitor never gets camera pictures
if (PIN) camOut.Cookie = ((await fetch(base + "/api/pin", { method: "POST", headers: { "Content-Type": "application/json", ...camOut }, body: JSON.stringify({ pin: PIN }) })).headers.get("set-cookie") || "").split(";")[0];
const camRemote = await fetch(base + "/api/cameras/status", { headers: camOut });
const stillRemote = await fetch(base + "/api/cameras/kitchen/still.jpg", { headers: camOut });
const stillHome = await fetch(base + "/api/cameras/kitchen/still.jpg");
check("cameras: status and pictures are refused through remote access, shown at home", camRemote.status === 403 && stillRemote.status === 403 && stillHome.status === 200 && (stillHome.headers.get("content-type") || "").startsWith("image/jpeg"), `${camRemote.status} ${stillRemote.status} ${stillHome.status}`);
const badVideo = await api("/api/settings", { method: "PUT", json: { config: { news: { video: "qvc" } } } });
check("pages: unknown news channel falls back to off", badVideo.status === 200 && (await api("/api/config")).data.news_page.video === "off", JSON.stringify(badVideo.data));
await api("/api/settings", { method: "PUT", json: { config: { news: { video: "abc" } } } });
const liveOn = (await api("/api/news/live")).data;
check("news live: chosen channel first, a live backup after it (mock streams)", liveOn.preferred === "abc" && liveOn.streams.length === 2 && liveOn.streams[0].name === "ABC News Live" && /^[\w-]{11}$/.test(liveOn.streams[0].video_id) && liveOn.streams[1].key === "nbc", JSON.stringify(liveOn));
const skyOk = await api("/api/settings", { method: "PUT", json: { config: { news: { video: "sky" } } } });
check("news live: the new channels can be chosen", skyOk.status === 200 && (await api("/api/config")).data.news_page.video === "sky" && (await api("/api/news/live")).data.streams[0].name === "Sky News");
const sportsOk = await api("/api/settings", { method: "PUT", json: { config: { news: { video: "ncnsports" } } } });
check("news live: NCN Sports Now can be chosen", sportsOk.status === 200 && (await api("/api/news/live")).data.preferred_name === "NCN Sports Now");
const ncnOk = await api("/api/settings", { method: "PUT", json: { config: { news: { video: "ncn" } } } });
const ncnLive = (await api("/api/news/live")).data;
check("news live: News Channel Nebraska can be chosen, with a live channel behind it", ncnOk.status === 200 && ncnLive.preferred === "ncn" && ncnLive.preferred_name === "News Channel Nebraska" && ncnLive.streams[0].name === "News Channel Nebraska" && ncnLive.streams.length === 2, JSON.stringify(ncnLive));
await api("/api/settings", { method: "PUT", json: { config: { news: { video: "off" } } } });
check("news live: nothing to play when the video is off", (await api("/api/news/live")).data.streams.length === 0);
await api("/api/settings", { method: "PUT", json: { config: { news: { video: "abc" } } } });
const badClock = await api("/api/settings", { method: "PUT", json: { config: { clock: { style: "sideways" } } } });
check("unknown clock style rejected", badClock.status === 422 && /clock.style/.test((badClock.data.errors || []).join(" ")), JSON.stringify(badClock.data));
const ledClock = await api("/api/settings", { method: "PUT", json: { config: { clock: { style: "led" } } } });
check("clock style saved and visible", ledClock.status === 200 && (await api("/api/config")).data.clock.style === "led");
const sysinfo = await api("/api/system");
check("system info", sysinfo.status === 200 && typeof sysinfo.data.disk_free_gb === "number" && sysinfo.data.version);
// restore
await api("/api/settings", { method: "PUT", json: { config: { location: { name: "Plymouth, NE", lat: 40.3039, lon: -97.0012, timezone: "America/Chicago" }, panels: { radar: true } } } });

// ---- uploads ---------------------------------------------------------------------------------
if (jpg) {
  const fs = await import("node:fs");
  const form = new FormData();
  form.append("files", new Blob([fs.readFileSync(jpg)], { type: "image/jpeg" }), "my photo (1).jpg");
  if (heic) form.append("files", new Blob([fs.readFileSync(heic)]), "IMG_0001.HEIC");
  if (junk) form.append("files", new Blob([fs.readFileSync(junk)]), "junk.jpg");
  form.append("files", new Blob([new Uint8Array([1, 2, 3])]), "notes.txt");
  const up = await fetch(base + "/api/photos/upload", { method: "POST", body: form, headers: PIN ? { "X-Pin": PIN } : {} });
  const d = await up.json();
  check("upload JPEG saved with a safe name", up.status === 200 && d.saved.some((n) => /-my_photo_1_.jpg$|my_photo/.test(n)), JSON.stringify(d.saved));
  if (heic) check("HEIC converted to JPEG", d.saved.some((n) => n.endsWith(".jpg") && !/my_photo/.test(n)), JSON.stringify(d.saved));
  check("junk and .txt rejected with reasons", d.rejected.length === (junk ? 2 : 1) && d.rejected.every((r) => r.reason), JSON.stringify(d.rejected));
  const listing = (await api("/api/photos/list")).data;
  check("photo list includes uploads with thumbnails", d.saved.every((n) => listing.photos.some((p) => p.name === n && p.thumb)));
  const slideshow = (await api("/api/photos")).data.data;
  check("slideshow picked up the uploads", d.saved.every((n) => slideshow.photos.some((p) => p.name === n)));
  const traversal = await api("/api/photos/..%2Fconfig.yaml", { method: "DELETE" });
  check("path traversal delete refused", traversal.status === 404, String(traversal.status));
  for (const n of d.saved) await api(`/api/photos/${encodeURIComponent(n)}`, { method: "DELETE" });
  const gone = (await api("/api/photos/list")).data;
  check("delete removes uploads", d.saved.every((n) => !gone.photos.some((p) => p.name === n)));
}

// ---- browser level ---------------------------------------------------------------------------
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.goto(base + "/manage#settings", { waitUntil: "load" });
if (PIN) {
  await page.waitForSelector("#pin-gate:not(.hidden)");
  const kept = await page.evaluate(() => sessionStorage.getItem("dashboard_pin"));
  await page.fill("#pin-input", PIN);
  await page.click("#pin-form button");
  await page.waitForTimeout(1500);
  const after = await page.evaluate(() => ({ gate: document.getElementById("pin-gate").classList.contains("hidden"), stored: JSON.stringify(sessionStorage) + JSON.stringify(localStorage) + document.cookie }));
  check("settings page: signing in opens the page, and the PIN is not kept anywhere the page's scripts can read", after.gate && kept === null && !after.stored.includes(PIN), JSON.stringify(after));
}
await page.waitForTimeout(1500);
check("settings page: a note warns when no PIN is set, and is hidden when one is", (await page.isVisible("#no-pin")) === !PIN);
const nameValue = await page.inputValue('input[name="location.name"]');
check("settings form filled from server", nameValue === "Plymouth, NE", nameValue);
const stocksBefore = await page.$$eval("#stock-list .item", (els) => els.length);
await page.click('#stock-picks button[title="Nvidia"]');
await page.waitForTimeout(300);
await page.click('#stock-picks button[title="Nvidia"]');  // second tap must not duplicate
await page.waitForTimeout(300);
const stocksAfter = await page.$$eval("#stock-list .item", (els) => els.length);
const lastSym = await page.$eval("#stock-list .item:last-child .sym", (el) => el.value);
check("quick pick adds a stock row once", stocksAfter === stocksBefore + 1 && lastSym === "NVDA", `${stocksBefore} -> ${stocksAfter} ${lastSym}`);
await page.click("#feed-groups button");  // first catalogue group
await page.waitForTimeout(200);
const feedsBefore = await page.$$eval("#feed-list .item", (els) => els.length);
await page.click("#feed-catalog button:not(.have)");  // one that is not on the list yet
await page.waitForTimeout(300);
const feedsAfter = await page.$$eval("#feed-list .item", (els) => els.length);
const lastFeedUrl = await page.$eval("#feed-list .item:last-child .url", (el) => el.value);
check("catalogue tap adds a feed row", feedsAfter === feedsBefore + 1 && lastFeedUrl.startsWith("http"), `${feedsBefore} -> ${feedsAfter} ${lastFeedUrl}`);
await page.click('a[data-tab="todo"]');
await page.waitForTimeout(800);
await page.fill("#todo-input", "Walk the dog");
await page.click("#todo-form button");
await page.waitForTimeout(800);
const todoText = await page.textContent("#todo-items");
check("to-do added from the page", todoText.includes("Walk the dog"));
await page.screenshot({ path: process.env.SHOT_MANAGE || "manage.png", fullPage: false });
// events tab on the phone: add, change, delete
await page.goto(base + "/manage#events", { waitUntil: "load" });
await page.waitForSelector("#event-list .item");
const evDay = await page.inputValue("#event-date");
await page.fill("#event-title", "Check picnic");
await page.fill("#event-time", "23:58");
await page.selectOption("#event-repeat", "yearly");
await page.click("#event-save");
await page.waitForSelector('#event-list .item:has-text("Check picnic")');
const evRow = await page.textContent('#event-list .item:has-text("Check picnic")');
check("events tab: the form starts on today; a new event joins the list with its day, time and repeat", evDay === evInfo.today && /Today · 11:58 PM · every year/.test(evRow) && (await page.inputValue("#event-title")) === "", evRow);
await page.click('#event-list .item:has-text("Check picnic") .edit');
const evEditing = { heading: await page.textContent("#event-heading"), title: await page.inputValue("#event-title"), time: await page.inputValue("#event-time"), repeat: await page.inputValue("#event-repeat"), cancel: await page.isVisible("#event-cancel") };
await page.fill("#event-title", "Check barbecue");
await page.fill("#event-end", "23:59");
await page.click("#event-save");
await page.waitForSelector('#event-list .item:has-text("Check barbecue")');
const evRow2 = await page.textContent('#event-list .item:has-text("Check barbecue")');
check("events tab: Edit fills the form, and saving changes the event in place", evEditing.heading === "Change this event" && evEditing.title === "Check picnic" && evEditing.time === "23:58" && evEditing.repeat === "yearly" && evEditing.cancel && /11:58 PM–11:59 PM/.test(evRow2) && (await page.locator('#event-list .item:has-text("Check picnic")').count()) === 0 && (await page.textContent("#event-heading")) === "Add an event", JSON.stringify(evEditing) + evRow2);
page.once("dialog", (d) => d.accept());
await page.click('#event-list .item:has-text("Check barbecue") .del');
await page.waitForFunction(() => !document.querySelector("#event-list").textContent.includes("Check barbecue"));
check("events tab: deleting a repeating event asks first, then removes it", !(await api("/api/events")).data.events.some((e) => e.title === "Check barbecue"));
// chores tab on the phone: tick, add, change, delete, people
await page.goto(base + "/manage#chores", { waitUntil: "load" });
await page.waitForSelector("#chore-today li");
const chTab = await page.evaluate(() => ({ heads: [...document.querySelectorAll("#chore-today h3")].map((h) => h.textContent.replace(/\s+/g, " ").trim()), rows: [...document.querySelectorAll("#chore-today li")].map((li) => li.textContent.trim() + (li.querySelector("input").checked ? " ✓" : "")), who: [...document.querySelectorAll("#chore-who option")].map((o) => o.textContent), days: document.querySelectorAll("#chore-days button.on").length, people: [...document.querySelectorAll("#people-list .name")].map((i) => i.value), list: document.querySelectorAll("#chore-list .item").length }));
check("chores tab: today's chores are grouped by person with their ticks; the form offers everyone and all seven days", /^Check Anna 1 of 2 · 1 done this week$/.test(chTab.heads[0]) && chTab.heads[1] === "Everyone 0 of 1" && chTab.rows.join("|") === "Check feed the dog ✓|Check make the bed|Check tidy up" && chTab.who.join("|") === "Everyone|Check Anna|Check Ben" && chTab.days === 7 && chTab.people.join("|") === "Check Anna|Check Ben" && chTab.list === 4, JSON.stringify(chTab));
await page.click('#chore-today li:has-text("Check tidy up") input');
await page.waitForFunction(() => /Everyone 1 of 1/.test(document.querySelector("#chore-today").textContent.replace(/\s+/g, " ")));
check("chores tab: ticking a chore on the phone saves it", (await api("/api/chores")).data.data.today.find((r) => r.title === "Check tidy up").done === true);
await page.fill("#chore-title", "Check water plants");
await page.selectOption("#chore-who", { label: "Check Ben" });
for (const d of [5, 6]) await page.click(`#chore-days button[data-d="${d}"]`);
await page.click("#chore-save");
await page.waitForSelector('#chore-list .item:has-text("Check water plants")');
const chRow = await page.textContent('#chore-list .item:has-text("Check water plants")');
check("chores tab: a new chore joins the chart with its person and days, and the form clears", /Check Ben · Weekdays/.test(chRow) && (await page.inputValue("#chore-title")) === "" && (await page.locator("#chore-days button.on").count()) === 7, chRow);
await page.click('#chore-list .item:has-text("Check water plants") .edit');
const chEditing = { heading: await page.textContent("#chore-heading"), title: await page.inputValue("#chore-title"), who: await page.$eval("#chore-who", (el) => el.selectedOptions[0].textContent), on: await page.$$eval("#chore-days button.on", (els) => els.map((b) => b.dataset.d).join("")), cancel: await page.isVisible("#chore-cancel") };
for (const d of [0, 1, 2, 3, 4]) await page.click(`#chore-days button[data-d="${d}"]`);
await page.click("#chore-save");
await page.waitForTimeout(500);
const chNoDays = await page.textContent("#toast");
for (const d of [5, 6]) await page.click(`#chore-days button[data-d="${d}"]`);
await page.fill("#chore-title", "Check water the plants");
await page.click("#chore-save");
await page.waitForSelector('#chore-list .item:has-text("Check water the plants")');
const chRow2 = await page.textContent('#chore-list .item:has-text("Check water the plants")');
check("chores tab: Edit fills the form; no days picked is refused; saving changes the chore in place", chEditing.heading === "Change this chore" && chEditing.title === "Check water plants" && chEditing.who === "Check Ben" && chEditing.on === "01234" && chEditing.cancel && /at least one day/.test(chNoDays) && /Check Ben · Weekends/.test(chRow2) && (await page.locator("#chore-list .item").count()) === 5 && (await page.textContent("#chore-heading")) === "Add a chore", JSON.stringify(chEditing) + chNoDays + chRow2);
await page.click('#chore-list .item:has-text("Check water the plants") .del');
await page.waitForFunction(() => !document.querySelector("#chore-list").textContent.includes("Check water the plants"));
await page.click("#people-add");
await page.fill("#people-list .item:last-child .name", "Check Cara");
await page.click('#people-form button[type="submit"]');
await page.waitForFunction(() => [...document.querySelectorAll("#chore-who option")].some((o) => o.textContent === "Check Cara"));
const chThree = (await api("/api/chores")).data.data;
check("chores tab: a chore can be deleted, and a person added keeps the others as they were", chThree.chores.length === 4 && chThree.people.map((p) => p.name).join("|") === "Check Anna|Check Ben|Check Cara" && chThree.people[0].id === chAnna.id && chThree.people[1].id === chBen.id && /^#[0-9a-f]{6}$/.test(chThree.people[2].color) && (await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)), JSON.stringify(chThree.people));
if (process.env.SHOT_CHORES) await page.screenshot({ path: process.env.SHOT_CHORES, fullPage: true });
// settings page: the globe card must not reload the page for ever (installed, then its TV button switched off)
let settingsLoads = 0;
const countLoads = (req) => { if (req.method() === "GET" && new URL(req.url()).pathname === "/api/settings") settingsLoads++; };
page.on("request", countLoads);
await page.route("**/api/globe/app", (route) => route.fulfill({ json: { installed: true, reachable: false, port: 4173, enabled: false, autostart: false, service_running: false, node_version: "22.1.0", install: { running: false, finished: Date.now() / 1000 - 30, exit_code: 0, log: ["done"] } } }));
await page.goto(base + "/manage#settings", { waitUntil: "load" });
await page.waitForTimeout(8000);
page.off("request", countLoads);
await page.unroute("**/api/globe/app");
check("settings page: after a globe install it refreshes once, not over and over", settingsLoads >= 1 && settingsLoads <= 2, `${settingsLoads} loads in 8 s`);
// settings page: saving one card keeps what was typed in the others
const pagesWas = (await api("/api/settings")).data.config.pages;
await page.reload({ waitUntil: "load" });
await page.waitForFunction(() => document.querySelector('input[name="location.name"]').value !== "");
const nameWas = await page.inputValue('input[name="location.name"]');
await page.fill('input[name="location.name"]', "Unsaved Town");
await page.fill('input[name="pages.seconds"]', String(pagesWas.seconds === 45 ? 50 : 45));
await page.click('form[data-section="pages"] button[type=submit]');
await page.waitForFunction(() => /^Saved/.test(document.getElementById("toast").textContent));
const savedToast = await page.textContent("#toast");
await page.waitForTimeout(1500);
const kept = await page.evaluate(() => ({ name: document.querySelector('input[name="location.name"]').value, location: document.querySelector('form[data-section="location"]').classList.contains("unsaved"), pages: document.querySelector('form[data-section="pages"]').classList.contains("unsaved") }));
check("settings page: saving one card keeps what is typed in another, marks it as not saved, and says so", kept.name === "Unsaved Town" && kept.location && !kept.pages && /One other card still has changes/.test(savedToast) && (await api("/api/settings")).data.config.pages.seconds !== pagesWas.seconds && (await api("/api/settings")).data.config.location.name === nameWas, JSON.stringify(kept) + savedToast);
await page.evaluate(() => { location.hash = "todo"; });
await page.waitForTimeout(500);
await page.evaluate(() => { location.hash = "settings"; });
await page.waitForTimeout(1500);
check("settings page: leaving the tab and coming back keeps it too", (await page.inputValue('input[name="location.name"]')) === "Unsaved Town");
await page.reload({ waitUntil: "load" });
await page.waitForFunction(() => document.querySelector('input[name="location.name"]').value !== "");
check("settings page: loading the page again shows what is saved, with nothing marked", (await page.inputValue('input[name="location.name"]')) === nameWas && (await page.locator("form.unsaved").count()) === 0);
await api("/api/settings", { method: "PUT", json: { config: { pages: pagesWas } } });
await page.goto(base + "/manage?kiosk=1#todo", { waitUntil: "load" });
await page.waitForTimeout(800);
await page.focus("#todo-input");
await page.waitForTimeout(300);
const kbdVisible = await page.isVisible("#kbd");
check("kiosk mode shows the on-screen keyboard", kbdVisible);
await page.click('#kbd button[data-k="h"]'); await page.click('#kbd button[data-k="i"]');
check("on-screen keyboard types", (await page.inputValue("#todo-input")) === "hi");
await page.setViewportSize({ width: 1280, height: 720 });  // the keyboard is made for the TV; on a phone-sized window its last keys are off the edge
await page.goto(base + "/manage?kiosk=1#settings", { waitUntil: "load" });
await page.waitForFunction(() => document.querySelector('input[name="location.lat"]').value !== "");
await page.focus('input[name="location.lon"]');
await page.evaluate(() => { const el = document.querySelector('input[name="location.lon"]'); el.value = ""; });
for (const k of ["-", "9", "6", ".", "7"]) await page.click(`#kbd button[data-k="${k}"]`);
check("on-screen keyboard: a number box takes a minus sign and a decimal point (-96.7 used to come out as 7)", (await page.inputValue('input[name="location.lon"]')) === "-96.7", await page.inputValue('input[name="location.lon"]'));
const idlePage = await browser.newPage({ viewport: { width: 1280, height: 720 } });
await idlePage.clock.install({ time: new Date() });
await idlePage.goto(base + "/manage?kiosk=1#todo", { waitUntil: "load" });
await idlePage.clock.fastForward("09:00");
const stillThere = new URL(idlePage.url()).pathname === "/manage";
await idlePage.clock.fastForward("02:00");
await idlePage.waitForURL(base + "/", { timeout: 10000 }).catch(() => {});
check("settings page on the TV: it goes back to the dashboard after ten quiet minutes, not before", stillThere && new URL(idlePage.url()).pathname === "/", idlePage.url());
await idlePage.close();
check("no page errors", errors.length === 0, errors.join(" | "));
// the TV page: V opens the globe inside the dashboard (the stub stands in for the app)
const tv = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
const tvErrors = []; tv.on("pageerror", (e) => tvErrors.push(e.message));
// A stand-in for YouTube's player script, so the News page check needs no internet: the first
// live channel (YouTube's sample video in mock mode) "errors" and the second one "plays".
await tv.route("https://www.youtube.com/iframe_api", (route) => route.fulfill({ contentType: "text/javascript", body: `
  window.YT = { PlayerState: { ENDED: 0, PLAYING: 1 }, Player: function (id, opts) {
    const f = document.createElement("iframe"); f.id = id; f.src = "about:blank#" + opts.videoId; f.title = "stub player";
    document.getElementById(id).replaceWith(f);
    this.destroy = () => f.remove(); this.mute = () => {}; this.playVideo = () => {};
    setTimeout(() => { opts.events.onReady({ target: this }); if (opts.videoId === "M7lc1UVf-VE") opts.events.onError({ data: 150 }); else opts.events.onStateChange({ data: 1 }); }, 200);
  } };
  if (window.onYouTubeIframeAPIReady) window.onYouTubeIframeAPIReady();` }));
// A stand-in for the camera bridge's live feed: replays a few seconds recorded from the real bridge.
const camFeed = JSON.parse(readFileSyncTop(new URL("../fixtures/cameras/stream.json", import.meta.url)));
const camSockets = new Set();
await tv.routeWebSocket(/127\.0\.0\.1:8655\/api\/stream/, (ws) => {
  const url = ws.url();
  camSockets.add(url);
  ws.onClose(() => camSockets.delete(url));
  ws.send(JSON.stringify(camFeed.meta));
  camFeed.chunks.forEach((c, i) => setTimeout(() => { try { ws.send(Buffer.from(c, "base64")); } catch (e) { /* closed */ } }, 50 + i * 120));
});
await tv.goto(base + "/", { waitUntil: "load" });
await tv.waitForTimeout(2500); await tv.keyboard.press("Escape");
check("Globe button is on the TV menu", await tv.$eval("#globe-btn", (el) => !el.classList.contains("hidden")));
const untilText = await tv.textContent("#alert-until");
check("storm banner: an end time on another day says which day (it used to read just 12:00 AM)", /^until Jan 1, 2099$/.test(untilText), untilText);
const swFile = await fetch(base + "/sw.js").then(async (r) => ({ status: r.status, body: await r.text() }));
const swOn = await tv.evaluate(async () => { for (let i = 0; i < 20; i++) { const r = await navigator.serviceWorker.getRegistration(); if (r && r.active) return true; await new Promise((d) => setTimeout(d, 250)); } return false; });
check("safety net: the page that waits for the server is installed in the browser", swFile.status === 200 && /Waiting for the dashboard to start/.test(swFile.body) && swOn, `${swFile.status} ${swOn}`);
check("updates: the TV is told when the server last started, so it loads the new page after an update", Number.isInteger((await api("/api/config")).data.started));
await tv.reload({ waitUntil: "load" });
await tv.waitForTimeout(2500);
const putAway = await tv.evaluate(() => ({ hidden: document.getElementById("takeover").classList.contains("hidden"), banner: !document.getElementById("alert-banner").classList.contains("hidden"), kept: Object.values(JSON.parse(localStorage.getItem("watcher.takeovers") || "{}")).filter((v) => v.dismissed).length }));
check("storm takeover: one that was put away stays away after the page reloads; the banner stays", putAway.hidden && putAway.banner && putAway.kept === 1, JSON.stringify(putAway));
const tvAgenda = await tv.evaluate(() => ({ agenda: document.getElementById("agenda").textContent, legend: document.getElementById("cal-legend").textContent }));
check("events: the TV lists the added event with the others and names its calendar in the legend", /Check concert/.test(tvAgenda.agenda) && /Added here/.test(tvAgenda.legend) && /Work/.test(tvAgenda.legend), JSON.stringify(tvAgenda.legend));
const clockInfo = await tv.evaluate(async () => { await document.fonts.ready; return { led: document.body.classList.contains("clock-led"), font: document.fonts.check("40px DSEG7"), time: document.getElementById("clock-time").textContent, ghost: document.getElementById("clock-ghost").textContent, date: document.getElementById("clock-date").textContent }; });
const nextInfo = await tv.evaluate(() => ({ hidden: document.getElementById("clock-next").classList.contains("blank"), text: document.getElementById("clock-next").textContent, dot: document.getElementById("health-dot").className, title: document.getElementById("health-dot").title }));
check("what's next strip shows the live game or the next event", !nextInfo.hidden && /LIVE Chiefs|Lunch|in \d+ [mh]|Tomorrow/.test(nextInfo.text), JSON.stringify(nextInfo));
await tv.addStyleTag({ content: ".clock .main { max-width: 14rem !important; }" });  // squeeze the line so the items must take turns
await tv.evaluate(() => window.dispatchEvent(new Event("resize")));
await tv.waitForTimeout(100);
const turn1 = await tv.evaluate(() => { const el = document.getElementById("clock-next"); return el.textContent; });
const timeTop1 = await tv.evaluate(() => document.getElementById("clock-time").getBoundingClientRect().top);
// wait for the next swap (the inactive layer gets the next item), then sample mid-crossfade: both layers partly visible
await tv.waitForFunction(() => document.querySelector("#clock-next .layer:not(.active)").textContent !== "", null, { timeout: 8000 }).catch(() => {});
await tv.waitForTimeout(350);
const mid = await tv.evaluate(() => [...document.querySelectorAll("#clock-next .layer")].map((l) => ({ text: l.textContent, opacity: Number(getComputedStyle(l).opacity) })));
check("items crossfade (no blank moment between turns)", mid.filter((l) => l.text && l.opacity > 0.1).length === 2, JSON.stringify(mid));
await tv.waitForTimeout(1200);
const turn2 = await tv.evaluate(() => document.getElementById("clock-next").textContent);
const timeTop2 = await tv.evaluate(() => document.getElementById("clock-time").getBoundingClientRect().top);
check("the clock digits do not move while the items take turns", Math.abs(timeTop1 - timeTop2) < 0.5, `${timeTop1} -> ${timeTop2}`);
const wrapInfo = await tv.evaluate(() => { const el = document.querySelector("#clock-next .layer.active"); return { wrap: el.classList.contains("wrap"), lines: Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).fontSize) / 1.2), clipped: el.scrollHeight > el.clientHeight + 1 }; });
check("a long item runs onto a second line instead of being cut off", !wrapInfo.wrap || (wrapInfo.lines === 2 && !wrapInfo.clipped), JSON.stringify(wrapInfo));
check("a squeezed what's-next line shows one item at a time and takes turns", !turn1.includes("·") && !turn2.includes("·") && turn1 !== turn2 && turn1.length > 0 && turn2.length > 0, JSON.stringify({ turn1, turn2 }));
check("health dot reports the feeds", /health-dot (good|warn|bad)/.test(nextInfo.dot) && nextInfo.title.length > 0, JSON.stringify(nextInfo));
const pkgInfo = await tv.evaluate(() => ({ hidden: document.getElementById("packages").classList.contains("hidden"), text: document.getElementById("packages").textContent, hasTodo: document.body.classList.contains("has-todo") }));
check("TV lists the package under the to-do panel", !pkgInfo.hidden && /New shoes/.test(pkgInfo.text) && /Out for delivery/.test(pkgInfo.text) && pkgInfo.hasTodo, JSON.stringify(pkgInfo));
const tick = await tv.evaluate(() => { const n = document.querySelector("#ticker-track .ticker-item.note"), m = document.querySelector("#ticker-track .ticker-item.message"); return { note: n ? n.textContent : "", message: m ? m.textContent : "", pulse: n ? getComputedStyle(n).animationName : "", night: document.body.classList.contains("night") }; });
check("the note and the family message ride the news ticker, highlighted (pulse pauses at night)", /Dinner at 6/.test(tick.note) && /Mom/.test(tick.message) && /Dad lands/.test(tick.message) && tick.pulse === (tick.night ? "none" : "ticker-pulse"), JSON.stringify(tick));
const msgInfo = await tv.evaluate(() => ({ hidden: document.getElementById("message-bar").classList.contains("hidden"), text: document.getElementById("message-text").textContent, meta: document.getElementById("message-meta").textContent }));
check("TV shows the family message", !msgInfo.hidden && msgInfo.text === "Dad lands at 6:30" && /Mom/.test(msgInfo.meta), JSON.stringify(msgInfo));
const nightInfo = await tv.evaluate(() => ({ night: document.body.classList.contains("night"), overlay: getComputedStyle(document.getElementById("dim-overlay")).opacity, ledColor: getComputedStyle(document.getElementById("clock-time")).color }));
check("night mode is on inside its window (dim overlay, red LED clock)", nightInfo.night && Number(nightInfo.overlay) > 0.3 && nightInfo.ledColor === "rgb(255, 74, 61)", JSON.stringify(nightInfo));
const wxInfo = await tv.evaluate(() => ({ rain: document.getElementById("weather-rain").textContent, soon: document.getElementById("weather-rain").classList.contains("soon"), dot: document.getElementById("sun-arc-dot").getAttribute("cx"), rise: document.getElementById("sun-arc-rise").textContent, anim: getComputedStyle(document.querySelector("#weather-icon .cloud, #weather-icon .rays, #weather-icon .moon, #weather-icon .fog") || document.body).animationName }));
check("weather panel shows the rain line and the sun arc; the icon animates only outside night mode", /starts around/.test(wxInfo.rain) && wxInfo.soon && wxInfo.dot !== "8" && wxInfo.rise.length > 0 && (nightInfo.night ? wxInfo.anim === "none" : wxInfo.anim !== "none"), JSON.stringify({ ...wxInfo, night: nightInfo.night }));
check("LED clock style is on with its font loaded", clockInfo.led && clockInfo.font && /^\d{1,2}:\d{2}$/.test(clockInfo.time) && /^8?8:88$/.test(clockInfo.ghost) && /^[A-Z]{3} [A-Z]{3} \d{1,2}$/.test(clockInfo.date), JSON.stringify(clockInfo));
await tv.keyboard.press("v"); await tv.waitForTimeout(2500);
const globeFrame = tv.frames().find((f) => f.url().startsWith("http://globe.localhost:"));
const globeShown = await tv.$eval("#globe-full", (el) => !el.classList.contains("hidden"));
const frameText = globeFrame ? await globeFrame.textContent("body").catch(() => "") : "";
check("V shows the globe frame from globe.localhost with the app inside", globeShown && globeFrame && frameText.includes("stub"), `${globeShown} ${globeFrame && globeFrame.url()} ${frameText}`);
await tv.keyboard.press("Escape"); await tv.waitForTimeout(400);
check("Escape closes the globe and blanks its frame", await tv.$eval("#globe-full", (el) => el.classList.contains("hidden")) && (await tv.$eval("#globe-full-frame", (el) => el.getAttribute("src"))) === "about:blank");
const teamShown = () => tv.evaluate(() => ({ team: (document.querySelector("#sports .team") || {}).textContent, kick: (document.querySelector("#sports .kick") || {}).textContent || "" }));
await tv.waitForFunction(() => (document.querySelector("#sports .team") || {}).textContent === "Chiefs", null, { timeout: 45000 }).catch(() => {});
const kickLive = await teamShown();
await tv.waitForFunction(() => (document.querySelector("#sports .team") || {}).textContent === "Nebraska", null, { timeout: 45000 }).catch(() => {});
const kickNext = await teamShown();
check("sports tile: no countdown while live, kickoff countdown for the next game", kickLive.team === "Chiefs" && !kickLive.kick && kickNext.team === "Nebraska" && /^Kickoffin 3 h 1\d m$/.test(kickNext.kick), JSON.stringify({ kickLive, kickNext }));
// ---- pages: ArrowRight walks home → weather → photos → family → sports → news → home ----
const pageState = () => tv.evaluate(() => ({ cls: [...document.body.classList].filter((c) => c === "pg" || c.startsWith("page-")).join(" "), dots: document.querySelectorAll("#page-dots i").length, on: [...document.querySelectorAll("#page-dots i")].findIndex((d) => d.classList.contains("on")) }));
const flip = async () => { await tv.keyboard.press("ArrowRight"); await tv.waitForTimeout(900); };
const home0 = await pageState();
check("pages: seven dots, home first", home0.dots === 7 && home0.on === 0 && home0.cls === "page-home", JSON.stringify(home0));
await flip();
const wxSlide = () => tv.evaluate(() => ({ active: (document.querySelector("#wx-slides .wx-slide.active") || {}).dataset?.s || "", tab: (document.querySelector("#wx-tabs i.on") || {}).dataset?.s || "" }));
const wxPage = await tv.evaluate(() => ({ cls: document.body.className, radar: getComputedStyle(document.querySelector(".radar")).display, parts: document.querySelectorAll("#weather-parts .wx-part").length, partName: (document.querySelector("#weather-parts .wx-part .n") || {}).textContent || "", tabs: [...document.querySelectorAll("#wx-tabs i")].map((t) => t.textContent).join(","), today: getComputedStyle(document.querySelector(".wx-today")).visibility, days: getComputedStyle(document.querySelector(".wx-days")).visibility, more: getComputedStyle(document.querySelector(".wx-more")).visibility }));
const slide0 = await wxSlide();
const tickerBox = await tv.evaluate(() => { const r = document.querySelector(".ticker").getBoundingClientRect(); return { height: Math.round(r.height), bottom: Math.round(r.bottom), screen: innerHeight }; });
check("pages: the news ticker keeps its full height on pages other than Home (it used to be squashed)", tickerBox.height > 0.05 * tickerBox.screen && tickerBox.bottom <= tickerBox.screen, JSON.stringify(tickerBox));
check("weather page: opens on Today (now, outlook, four parts of the day, hourly) beside the radar; 10-Day and Details wait underneath", /page-weather/.test(wxPage.cls) && wxPage.radar !== "none" && slide0.active === "today" && slide0.tab === "today" && wxPage.tabs === "Today,10-Day,Details" && wxPage.today === "visible" && wxPage.days === "hidden" && wxPage.more === "hidden" && wxPage.parts === 4 && /^(This|Overnight|Tomorrow)/.test(wxPage.partName), JSON.stringify({ ...wxPage, ...slide0 }));
await tv.keyboard.press("ArrowDown"); await tv.waitForTimeout(400);
const midWipe = await tv.evaluate(() => ({ wipe: document.querySelector(".wx-days").classList.contains("wipe"), leaving: document.querySelector(".wx-today").classList.contains("leaving"), anim: getComputedStyle(document.querySelector(".wx-days")).animationName }));
await tv.waitForTimeout(1200);
const daysPage = await tv.evaluate(() => { const panel = document.querySelector(".weather").getBoundingClientRect(); const rows = [...document.querySelectorAll("#forecast li")]; return { rows: rows.length, bars: document.querySelectorAll("#forecast li .range .bar i").length, wind: rows.filter((r) => /mph/.test((r.querySelector(".c.wind") || {}).textContent || "")).length, fits: rows.every((r) => r.getBoundingClientRect().bottom <= panel.bottom + 1), tab: document.getElementById("wx-tab-days").textContent, today: getComputedStyle(document.querySelector(".wx-today")).visibility, cleaned: !document.querySelector(".wx-slide.wipe, .wx-slide.leaving") }; });
const slide1 = await wxSlide();
check("weather page: ↓ wipes left to right to the ten-day panel (rain chance, amount, wind and a low-high bar per day, all inside the panel)", midWipe.wipe && midWipe.leaving && midWipe.anim === "wx-wipe" && slide1.active === "days" && slide1.tab === "days" && daysPage.rows === 10 && daysPage.bars === 10 && daysPage.wind >= 8 && daysPage.fits && daysPage.tab === "10-Day" && daysPage.today === "hidden" && daysPage.cleaned, JSON.stringify({ midWipe, daysPage, slide1 }));
await tv.keyboard.press("ArrowDown"); await tv.waitForTimeout(1500);
const morePage = await tv.evaluate(() => { const panel = document.querySelector(".weather").getBoundingClientRect(); const tiles = [...document.querySelectorAll("#weather-details .wx-tile")]; const label = (l) => { const t = tiles.find((x) => x.querySelector(".l").textContent === l); return t ? t.textContent : ""; }; return { tiles: tiles.length, fits: tiles.every((t) => t.getBoundingClientRect().bottom <= panel.bottom + 1 && t.getBoundingClientRect().height > 60), labels: tiles.map((t) => t.querySelector(".l").textContent).join("|"), baro: label("Barometer"), hum: label("Humidity"), next: label("Next rain"), moon: label("Moon"), daylight: label("Daylight") }; });
const slide2 = await wxSlide();
check("weather page: ↓ again wipes to Details: sixteen readings (barometer trend, dew point comfort, next rain, moon, daylight change…) filling the panel", slide2.active === "details" && slide2.tab === "details" && morePage.tiles === 16 && morePage.fits && /Falling|Rising|Steady/.test(morePage.baro) && /Dew point \d+° · \w/.test(morePage.hum) && /PM|Today|chance|None/.test(morePage.next) && /full in \d+ d|full tonight/.test(morePage.moon) && /Tomorrow/.test(morePage.daylight) && ["Feels like", "Wind", "Visibility", "Cloud cover", "Rain today", "UV index", "Air quality", "Sunrise", "Sunshine", "Overnight low", "Peak wind today"].every((l) => morePage.labels.includes(l)), JSON.stringify({ morePage, slide2 }));
await tv.keyboard.press("ArrowDown"); await tv.waitForTimeout(1500);
check("weather page: ↓ after Details comes back round to Today", (await wxSlide()).active === "today");
await tv.keyboard.press("ArrowUp"); await tv.waitForTimeout(1500);
check("weather page: ↑ goes backwards (Today → Details)", (await wxSlide()).active === "details");
await flip();
check("weather panels reset to Today after leaving the Weather page", (await wxSlide()).active === "today");
const phPage = await tv.evaluate(() => { const r = document.querySelector(".photo").getBoundingClientRect(); return { cls: document.body.className, w: Math.round(r.width), vw: window.innerWidth }; });
check("photos page: the photo spans the whole width", /page-photos/.test(phPage.cls) && phPage.w >= phPage.vw - 40, JSON.stringify(phPage));
await flip();
const famPage = await tv.evaluate(() => ({ cls: document.body.className, cal: getComputedStyle(document.querySelector(".calendar")).display, todo: getComputedStyle(document.querySelector(".todo")).display, photo: document.querySelector(".photo").getBoundingClientRect().height, img: getComputedStyle(document.getElementById("photo-a")).display, banner: document.getElementById("alert-banner").getBoundingClientRect().height }));
check("family page: calendar and to-do shown, the photo collapsed to the storm banner only", /page-family/.test(famPage.cls) && famPage.cal !== "none" && famPage.todo !== "none" && famPage.photo === 0 && famPage.img === "none" && famPage.banner > 30, JSON.stringify(famPage));
const famChores = await tv.evaluate(() => { const box = (sel) => { const r = document.querySelector(sel).getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right), Math.round(r.height), Math.round(r.top), Math.round(r.bottom)]; }; return { month: document.body.classList.contains("cal-month"), cells: document.querySelectorAll("#cal-month .mday").length, todayCells: document.querySelectorAll("#cal-month .mday.today").length, heads: [...document.querySelectorAll("#cal-month .mhead")].map((h) => h.textContent).join(" "), firstCell: (document.querySelector("#cal-month .mnum") || {}).textContent || "", monthEvents: document.querySelectorAll("#cal-month .mev").length, clipped: [...document.querySelectorAll("#cal-month .mday")].filter((c) => c.scrollHeight > c.clientHeight + 1).length, agenda: getComputedStyle(document.getElementById("agenda")).display, has: document.body.classList.contains("has-chores"), cal: box(".calendar"), chores: box(".chores"), todo: box(".todo"), names: [...document.querySelectorAll("#chores-list .name")].map((n) => n.textContent), tally: [...document.querySelectorAll("#chores-list .tally")].map((n) => n.textContent), head: document.querySelector(".chores header").getBoundingClientRect().top - document.getElementById("alert-banner").getBoundingClientRect().bottom, first: [...document.querySelectorAll("#chores-list .chore-person:first-child li")].map((li) => li.textContent.trim() + (li.classList.contains("done") ? " ✓" : "")), count: document.getElementById("chores-count").textContent, vw: window.innerWidth }; });
check("family page: the month grid shows five weeks from this week's Sunday, today marked, nothing cut off, in place of the day list",
  famChores.month && famChores.cells === 35 && famChores.todayCells === 1 && famChores.heads === "Sun Mon Tue Wed Thu Fri Sat" && /^[A-Z][a-z]{2} \d{1,2}$/.test(famChores.firstCell) && famChores.monthEvents > 10 && famChores.clipped === 0 && famChores.agenda === "none"
  && famChores.cal[1] - famChores.cal[0] > famChores.vw * 0.6, JSON.stringify(famChores));
check("family page: beside the month grid the chore chart sits above the to-do list, one block per person, what is left first", famChores.has && famChores.cal[1] <= famChores.chores[0] && famChores.chores[0] === famChores.todo[0] && famChores.chores[4] <= famChores.todo[3] && famChores.todo[1] <= famChores.vw && famChores.chores[1] - famChores.chores[0] > 500 && famChores.chores[2] > 300 && famChores.todo[2] > 300 && famChores.head >= 0 && famChores.names.join("|") === "Check Anna|Everyone" && famChores.tally.join("|") === "1 of 2|All done ✓" && famChores.first.join("|") === "Check make the bed|Check feed the dog ✓" && famChores.count === "2 of 3 done", JSON.stringify(famChores));
await flip();
await tv.waitForFunction(() => document.querySelectorAll("#page-scores-grid .game").length > 0, null, { timeout: 8000 }).catch(() => {});
const spPage = await tv.evaluate(() => ({ cls: document.body.className, games: document.querySelectorAll("#page-scores-grid .game").length, meta: document.getElementById("page-scores-meta").textContent, chips: document.querySelectorAll("#page-scores-leagues button").length }));
check("sports page: today's games with the league chips", /page-sports/.test(spPage.cls) && spPage.games > 0 && /games/.test(spPage.meta) && spPage.chips > 1, JSON.stringify(spPage));
await flip();
await tv.waitForFunction(() => document.querySelectorAll("#news-cards .ncard").length >= 3, null, { timeout: 5000 }).catch(() => {});
await tv.waitForFunction(() => document.getElementById("news-video").dataset.state === "playing", null, { timeout: 8000 }).catch(() => {});
const newsInfo = await tv.evaluate(() => ({ ...{ cls: document.body.className }, n: document.querySelectorAll("#news-cards .ncard").length, pics: document.querySelectorAll("#news-cards .ncard .pic:not(.none)").length, video: !document.getElementById("news-video").classList.contains("hidden"), state: document.getElementById("news-video").dataset.state, playing: document.getElementById("news-video").dataset.video, src: (document.querySelector("#news-video iframe") || {}).src || "", label: document.getElementById("news-video-label").textContent, visible: getComputedStyle(document.querySelector(".newspage")).display, hiddenWx: getComputedStyle(document.querySelector(".weather")).display }));
check("news page: cards with pictures and a live video by its id; a channel that errors hands over to the next live one", /page-news/.test(newsInfo.cls) && /\bpg\b/.test(newsInfo.cls) && newsInfo.n >= 3 && newsInfo.pics >= 2 && newsInfo.video && newsInfo.state === "playing" && newsInfo.playing === "aqz-KE-bpKQ" && /aqz-KE-bpKQ/.test(newsInfo.src) && /LIVE\s*NBC News NOW · muted · ABC News Live wouldn't play/.test(newsInfo.label) && newsInfo.visible === "grid" && newsInfo.hiddenWx === "none", JSON.stringify(newsInfo));
await flip();
await tv.waitForFunction(() => document.querySelectorAll("#mk-screens .mk-screen").length > 1, null, { timeout: 8000 }).catch(() => {});
const frameLeft = await tv.evaluate(() => document.getElementById("news-video-frame").innerHTML.length);
const mk0 = await tv.evaluate(() => ({ cls: document.body.className, screens: document.querySelectorAll("#mk-screens .mk-screen").length, active: (document.querySelector("#mk-screens .mk-screen.active") || {}).dataset?.i, heat: document.querySelectorAll(".mk-screen.active .mk-heat-t").length, where: document.getElementById("mk-where").textContent, when: document.getElementById("mk-when").textContent, missing: (document.querySelector(".mk-screen.active .mk-missing") || {}).textContent || "", tally: (document.querySelector(".mk-screen.active .mk-tally") || {}).textContent || "" }));
check("markets page: overview first (tally, a tile per symbol, what couldn't be found, when it was taken); the News video is emptied on leaving", /page-markets/.test(mk0.cls) && mk0.screens === 3 && mk0.active === "0" && mk0.heat === 11 && /^Overview/.test(mk0.where) && /updated .* next /.test(mk0.when) && /BADONE/.test(mk0.missing) && /\d+ up/.test(mk0.tally) && frameLeft === 0, JSON.stringify({ ...mk0, frameLeft }));
await tv.keyboard.press("ArrowDown"); await tv.waitForTimeout(1500);
const mk1 = await tv.evaluate(() => { const panel = document.querySelector(".mk-screens").getBoundingClientRect(); const cards = [...document.querySelectorAll(".mk-screen.active .mk-card")]; const corn = cards.find((c) => c.dataset.symbol === "ZC=F"); return { active: document.querySelector(".mk-screen.active").dataset.i, cards: cards.length, fit: cards.every((c) => c.getBoundingClientRect().bottom <= panel.bottom + 1), first: (cards[0] && cards[0].querySelector(".mk-name").textContent) || "", corn: corn ? corn.querySelector(".mk-px").textContent : "", cornSub: corn ? corn.querySelector(".mk-sub").textContent : "", sparks: document.querySelectorAll(".mk-screen.active .mk-spark").length, perf: document.querySelectorAll(".mk-screen.active .mk-perf > div").length, where: document.getElementById("mk-where").textContent }; });
check("markets page: ↓ wipes to six cards (chart, five returns each), all inside the page; corn in cents per bushel with its contract month", mk1.active === "1" && mk1.cards === 6 && mk1.fit && mk1.first === "S&P 500" && /¢\/bu$/.test(mk1.corn) && /ZC=F · Commodity · \w{3} \d{4}/.test(mk1.cornSub) && mk1.sparks === 6 && mk1.perf === 30 && /^1–6 of 11/.test(mk1.where), JSON.stringify(mk1));
await tv.keyboard.press("ArrowDown"); await tv.waitForTimeout(1500);
const mk2 = await tv.evaluate(() => { const panel = document.querySelector(".mk-screens").getBoundingClientRect(); const apple = document.querySelector('.mk-screen.active .mk-card[data-symbol="AAPL"]'); return { cards: document.querySelectorAll(".mk-screen.active .mk-card").length, news: apple ? (apple.querySelector(".mk-news") || {}).textContent || "" : "", newsFits: apple && apple.querySelector(".mk-news") ? apple.querySelector(".mk-news").getBoundingClientRect().bottom <= apple.getBoundingClientRect().bottom + 1 : false, ext: apple ? (apple.querySelector(".mk-ext") || {}).textContent || "" : "", stats: apple ? [...apple.querySelectorAll(".mk-stats .l")].map((x) => x.textContent).join("|") : "" }; });
check("markets page: the stock card has after-hours price, market cap, P/E, earnings, analysts and a headline that fits", mk2.cards === 5 && /After hours/.test(mk2.ext) && /Market cap/.test(mk2.stats) && /P\/E/.test(mk2.stats) && /Earnings/.test(mk2.stats) && /Analysts/.test(mk2.stats) && mk2.news.length > 20 && mk2.newsFits, JSON.stringify(mk2));
await flip();
const back = await pageState();
check("pages: ArrowRight after the last page returns home with the normal layout", back.cls === "page-home" && back.on === 0, JSON.stringify(back));
await tv.keyboard.press("ArrowLeft"); await tv.waitForTimeout(900);
check("pages: ArrowLeft from home wraps to the last page", /page-markets/.test(await tv.evaluate(() => document.body.className)));
await tv.keyboard.press("ArrowRight"); await tv.waitForTimeout(900);
// ---- cameras: a wall behind ☰ → Cameras (K); nothing streams until it is opened ----
await tv.waitForFunction(() => document.querySelectorAll("#cam-grid .cam-tile").length === 3, null, { timeout: 6000 }).catch(() => {});
const camClosed = await tv.evaluate(() => ({ btn: !document.getElementById("cams-btn").classList.contains("hidden"), wall: document.getElementById("cam-wall").classList.contains("hidden"), pageDot: !!document.querySelector(".camerapage") }));
check("cameras: a Cameras button in the ☰ menu, no Cameras page, and no video while the wall is closed", camClosed.btn && camClosed.wall && !camClosed.pageDot && camSockets.size === 0, JSON.stringify({ ...camClosed, sockets: [...camSockets] }));
await tv.keyboard.press("k");
await tv.waitForFunction(() => { const t = document.querySelector('.cam-tile[data-slug="kitchen"]'); return t && t.classList.contains("is-live"); }, null, { timeout: 10000 }).catch(() => {});
const cam0 = await tv.evaluate(() => { const tile = (s) => document.querySelector(`.cam-tile[data-slug="${s}"]`); const k = tile("kitchen"), f = tile("front-yard"); return { wall: !document.getElementById("cam-wall").classList.contains("hidden"), overlay: document.body.classList.contains("overlay-open"), tiles: document.querySelectorAll("#cam-grid .cam-tile").length, kLive: k.classList.contains("is-live"), kState: k.querySelector(".cam-state").textContent, kW: k.querySelector("video").videoWidth, fAsleep: f.classList.contains("asleep"), fState: f.querySelector(".cam-state").textContent, fBatt: f.querySelector(".cam-batt").textContent, fImg: f.querySelector(".cam-still").naturalWidth }; });
check("cameras: K opens the wall; the plugged-in camera plays live, battery cameras show their last picture asleep (tap for live) with their charge", cam0.wall && cam0.overlay && cam0.tiles === 3 && cam0.kLive && /LIVE/.test(cam0.kState) && cam0.kW === 2560 && cam0.fAsleep && /^Asleep.*tap for live/.test(cam0.fState) && /82%/.test(cam0.fBatt) && cam0.fImg > 0 && camSockets.size === 1 && [...camSockets][0].includes("/kitchen/subStream"), JSON.stringify({ ...cam0, sockets: [...camSockets] }));
await tv.click('.cam-tile[data-slug="front-yard"]');
await tv.waitForFunction(() => document.querySelector('.cam-tile[data-slug="front-yard"]').classList.contains("is-live"), null, { timeout: 8000 }).catch(() => {});
const camFocus = await tv.evaluate(() => ({ focus: document.querySelector('.cam-tile[data-slug="front-yard"]').classList.contains("focus"), kitchenShown: getComputedStyle(document.querySelector('.cam-tile[data-slug="kitchen"]')).display !== "none", live: document.querySelector('.cam-tile[data-slug="front-yard"]').classList.contains("is-live") }));
check("cameras: tapping a battery camera enlarges it and wakes it for live video (full quality); the others stop", camFocus.focus && !camFocus.kitchenShown && camFocus.live && camSockets.size === 1 && [...camSockets][0].includes("/front-yard/mainStream"), JSON.stringify({ ...camFocus, sockets: [...camSockets] }));
await tv.click('.cam-tile[data-slug="front-yard"]'); await tv.waitForTimeout(1200);
check("cameras: tapping it again goes back to all cameras", await tv.evaluate(() => !document.querySelector("#cam-grid").classList.contains("focused") && getComputedStyle(document.querySelector('.cam-tile[data-slug="kitchen"]')).display !== "none"));
await tv.keyboard.press("Escape"); await tv.waitForTimeout(1200);
const camShut = await tv.evaluate(() => ({ wall: document.getElementById("cam-wall").classList.contains("hidden"), overlay: document.body.classList.contains("overlay-open") }));
check("cameras: Escape closes the wall and stops every stream", camShut.wall && !camShut.overlay && camSockets.size === 0, JSON.stringify({ ...camShut, sockets: [...camSockets] }));
await api("/api/cameras/mock-wake?name=front-yard&awake=true", { method: "POST" });
await tv.waitForFunction(() => !document.getElementById("cam-full").classList.contains("hidden") && document.getElementById("cam-full").classList.contains("is-live"), null, { timeout: 8000 }).catch(() => {});
const pop = await tv.evaluate(() => ({ shown: !document.getElementById("cam-full").classList.contains("hidden"), live: document.getElementById("cam-full").classList.contains("is-live"), name: document.getElementById("cam-full-name").textContent, why: document.getElementById("cam-full-why").textContent, left: document.getElementById("cam-full-left").textContent }));
check("cameras: a battery camera set to pop up does so, live, when it wakes by itself", pop.shown && pop.live && pop.name === "Front yard" && pop.why === "motion" && /^\d+s$/.test(pop.left) && [...camSockets].some((u) => u.includes("/front-yard/mainStream")), JSON.stringify({ ...pop, sockets: [...camSockets] }));
await tv.keyboard.press("Escape"); await tv.waitForTimeout(1200);
await api("/api/cameras/mock-wake?name=front-yard&awake=false", { method: "POST" });
await api("/api/cameras/mock-wake?name=back-yard&awake=true", { method: "POST" });
await tv.waitForTimeout(3500);
const noPop = await tv.evaluate(() => document.getElementById("cam-full").classList.contains("hidden"));
check("cameras: the pop-up closes with Escape, and a camera not set to pop up stays quiet when it wakes", noPop && camSockets.size === 0, JSON.stringify([...camSockets]));
await api("/api/cameras/mock-wake?name=back-yard&awake=false", { method: "POST" });
await tv.keyboard.press("ArrowRight"); await tv.waitForTimeout(900);
check("no TV page errors", tvErrors.length === 0, tvErrors.join(" | "));

// ---- slideshow: dealt like a deck of cards (stubbed photo list, 50 ms slides) ----
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  const sp = await ctx.newPage();
  const slideErrors = [];
  sp.on("pageerror", (e) => slideErrors.push(String(e)));
  // Record every picture the slideshow loads (it preloads each slide with new Image()).
  await sp.addInitScript(() => {
    window.__slides = [];
    const desc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
    Object.defineProperty(HTMLImageElement.prototype, "src", { configurable: true, get() { return desc.get.call(this); },
      set(v) { if (!this.isConnected && /\/deck\//.test(v)) window.__slides.push(v.split("/deck/")[1].replace(".jpg", "")); desc.set.call(this, v); } });
  });
  let extra = false;
  await sp.route("**/api/photos", (route) => {
    const ids = ["p1", "p2", "p3", "p4", "p5", "p6", "p7", ...(extra ? ["p8"] : [])];
    // the server's order must not matter: answer in a different order every time
    const photos = ids.map((id) => ({ id, url: `/deck/${id}.jpg`, caption: "", credit: "", memory: id === "p5" })).sort(() => Math.random() - 0.5);
    const art = ["a1", "a2", "a3"].map((id) => ({ id, url: `/deck/${id}.jpg`, caption: id, credit: "Museum", art: true }));
    route.fulfill({ json: { ok: true, data: { photos, art, paintings: 3, memories: 1, order: "shuffle", art_every: 2, seconds_per_photo: 0.05 }, updated: Date.now() / 1000, age_seconds: 0 } });
  });
  await sp.route("**/deck/*", (route) => route.fulfill({ status: 404, body: "" }));
  await sp.route("**/api/alerts", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));  // no storm warning over the picture: a covered picture waits (checked below)
  const slides = async (n) => { await sp.waitForFunction((k) => window.__slides.length >= k, n, { timeout: 20000 }).catch(() => {}); return sp.evaluate((k) => window.__slides.slice(0, k), n); };
  await sp.goto(base + "/");
  const first = await slides(60);
  const photosOnly = first.filter((x) => x.startsWith("p")), artOnly = first.filter((x) => x.startsWith("a"));
  const rounds = []; for (let i = 0; i + 7 <= photosOnly.length; i += 7) rounds.push(photosOnly.slice(i, i + 7));
  const spacing = first.length === 60 && first.every((x, i) => x.startsWith("a") === (i % 3 === 2));
  check("slideshow: every photo once before any repeats, round after round", rounds.length >= 5 && rounds.every((r) => new Set(r).size === 7), JSON.stringify(rounds));
  check("slideshow: \"on this day\" photos lead each new deal; no photo shows twice in a row across a reshuffle", rounds.length >= 5 && rounds.every((r) => r[0] === "p5") && photosOnly.every((x, i) => i === 0 || x !== photosOnly[i - 1]), JSON.stringify(photosOnly));
  check("slideshow: a painting after every 2 photos, each painting once before any repeats", spacing && [0, 3, 6, 9, 12].every((i) => new Set(artOnly.slice(i, i + 3)).size === 3), first.join(","));
  check("slideshow: rounds are reshuffled, not repeated in the same order", new Set(rounds.map((r) => r.join())).size > 1, JSON.stringify(rounds));
  check("slideshow: the end of a round is reshuffled too (the last few used to come round in the same order every time)", rounds.length >= 5 && new Set(rounds.map((r) => r.slice(-2).join())).size > 1, JSON.stringify(rounds.map((r) => r.slice(-2))));
  // A photo added while the TV was busy (or off) comes up next; the rest of the deck carries on.
  extra = true;
  // Pause the dealing so the saved place holds still. (The page works "screen off" out again every second, so the mark is held in place.)
  await sp.evaluate(() => { const b = document.body; b.classList.add("screen-off"); new MutationObserver(() => { if (!b.classList.contains("screen-off")) b.classList.add("screen-off"); }).observe(b, { attributes: true, attributeFilter: ["class"] }); });
  await sp.waitForTimeout(300);
  const saved = await sp.evaluate(() => JSON.parse(localStorage.getItem("slideshow.decks")));
  await sp.reload();
  const resumed = await slides(4);
  const resumedPhotos = resumed.filter((x) => x.startsWith("p"));
  check("slideshow: after a reload a newly added photo comes up next, then the deck carries on where it was", saved && Array.isArray(saved.deck) && resumedPhotos[0] === "p8" && resumedPhotos[1] === (saved.deck[0] || "p5"), JSON.stringify({ resumed, deck: saved && saved.deck }));
  check("slideshow: no page errors", slideErrors.length === 0, slideErrors.join(" | "));
  await ctx.close();
}
// ---- slideshow: a picture nobody could see is not used up, and "by name" is strictly by name ----
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  const sp = await ctx.newPage();
  const errs = []; sp.on("pageerror", (e) => errs.push(String(e)));
  await sp.addInitScript(() => {
    window.__slides = [];
    const desc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
    Object.defineProperty(HTMLImageElement.prototype, "src", { configurable: true, get() { return desc.get.call(this); },
      set(v) { if (!this.isConnected && /\/deck\//.test(v)) window.__slides.push(v.split("/deck/")[1].replace(".jpg", "")); desc.set.call(this, v); } });
  });
  let order = "shuffle";
  const names = { p1: "IMG_10.jpg", p2: "IMG_2.jpg", p3: "beach.jpg", p4: "Zoo.jpg", p5: "IMG_1.jpg", p6: "apple.jpg", p7: "IMG_3.jpg" };
  await sp.route("**/api/photos", (route) => {
    const photos = Object.keys(names).map((id) => ({ id, name: names[id], url: `/deck/${id}.jpg`, caption: "", credit: "", memory: id === "p4" })).sort(() => Math.random() - 0.5);
    route.fulfill({ json: { ok: true, data: { photos, art: [], paintings: 0, memories: 1, order, art_every: 4, seconds_per_photo: 0.2 }, updated: Date.now() / 1000, age_seconds: 0 } });
  });
  await sp.route("**/deck/*", (route) => route.fulfill({ status: 404, body: "" }));
  await sp.route("**/api/alerts", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));
  const count = () => sp.evaluate(() => window.__slides.length);
  const held = async (ms) => { await sp.waitForTimeout(450); const a = await count(); await sp.waitForTimeout(ms); return (await count()) - a; };  // pictures dealt while it should be holding still
  await sp.goto(base + "/");
  await sp.waitForFunction(() => window.__slides.length >= 3, null, { timeout: 15000 }).catch(() => {});
  await sp.keyboard.press("ArrowRight");  // to a page without the photo
  await sp.waitForFunction(() => document.body.classList.contains("pg"), null, { timeout: 5000 }).catch(() => {});
  const awayPage = await sp.evaluate(() => document.body.classList.contains("pg") && !document.body.classList.contains("page-photos"));
  const whileAway = await held(2500);
  await sp.keyboard.press("ArrowLeft");
  await sp.waitForFunction(() => !document.body.classList.contains("pg"), null, { timeout: 5000 }).catch(() => {});
  const before = await count();
  await sp.waitForFunction((n) => window.__slides.length >= n + 3, before, { timeout: 15000 }).catch(() => {});
  const backHome = (await count()) - before;
  check("slideshow: on a page without the photo the deck holds still, and carries on when the photo is back", awayPage && whileAway === 0 && backHome >= 3, JSON.stringify({ awayPage, whileAway, backHome }));
  await sp.keyboard.press("g");  // the scoreboard covers the board
  await sp.waitForFunction(() => document.body.classList.contains("overlay-open"), null, { timeout: 5000 }).catch(() => {});
  const underPanel = await held(2500);
  await sp.keyboard.press("Escape");
  // (the page works out "screen off" from the schedule every second, so hold the mark in place for the test)
  await sp.evaluate(() => { const b = document.body; b.classList.add("screen-off"); window.__hold = new MutationObserver(() => { if (!b.classList.contains("screen-off")) b.classList.add("screen-off"); }); window.__hold.observe(b, { attributes: true, attributeFilter: ["class"] }); });
  const screenOff = await held(2000);
  await sp.evaluate(() => { window.__hold.disconnect(); document.body.classList.remove("screen-off"); });
  check("slideshow: it also holds still under a full-screen panel and while the screen is off", underPanel === 0 && screenOff === 0, JSON.stringify({ underPanel, screenOff }));
  const n0 = await count();
  await sp.waitForFunction((n) => window.__slides.length >= n + 21, n0, { timeout: 30000 }).catch(() => {});
  const all = await sp.evaluate(() => window.__slides.slice());
  const roundsOk = []; for (let i = 0; i + 7 <= all.length; i += 7) roundsOk.push(new Set(all.slice(i, i + 7)).size === 7);
  check("slideshow: with all those stops in between, still every photo once before any repeats", roundsOk.length >= 3 && roundsOk.every(Boolean), all.join(","));
  // "by name": strictly by name, numbers counted as numbers, round after round; an "on this day" photo keeps its place
  order = "name";
  await sp.evaluate(() => localStorage.removeItem("slideshow.decks"));
  await sp.reload();
  await sp.waitForFunction(() => window.__slides.length >= 21, null, { timeout: 30000 }).catch(() => {});
  const byName = await sp.evaluate(() => window.__slides.slice(0, 21));
  const want = ["p6", "p3", "p5", "p2", "p7", "p1", "p4"];  // apple, beach, IMG_1, IMG_2, IMG_3, IMG_10, Zoo
  check("slideshow: \"by name\" goes strictly by name (IMG_2 before IMG_10), the same every round", byName.join() === [...want, ...want, ...want].join(), byName.join(","));
  check("slideshow: no page errors in the stop-and-go run", errs.length === 0, errs.join(" | "));
  await ctx.close();
}
// ---- road conditions on the radar map (Nebraska 511): the lines, the colour key, the nearest trouble, the settings ----
{
  const ctx = await browser.newContext({ viewport: { width: 1920, height: 1080 }, serviceWorkers: "block" });
  const rp = await ctx.newPage();
  const errs = []; rp.on("pageerror", (e) => errs.push(e.message));
  await rp.route("**/api/alerts", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));
  // how much of each colour is drawn on the road layer: green = normal, blue = partly covered, pink = completely covered
  const ink = () => rp.evaluate(() => {
    const out = { surfaces: document.querySelectorAll("#map .leaflet-roads-pane canvas").length, green: 0, blue: 0, pink: 0 };
    const c = document.querySelector("#map .leaflet-roads-pane canvas");
    if (!c || !c.width) return out;
    const px = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    for (let i = 0; i < px.length; i += 4) {
      const [r, g, b, a] = [px[i], px[i + 1], px[i + 2], px[i + 3]];
      if (a > 60 && g > 150 && r < 110 && b < 60) out.green++;
      else if (a > 200 && r < 90 && g > 120 && g < 200 && b > 200) out.blue++;
      else if (a > 200 && r > 200 && g < 120 && b > 200) out.pink++;
    }
    return out;
  });
  const look = () => rp.evaluate(() => {
    const rect = (el) => { const r = el.getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width }; };
    const box = document.getElementById("radar-roads"), panel = rect(document.querySelector(".panel.radar"));
    const time = rect(document.getElementById("radar-time")), credit = rect(document.getElementById("radar-attrib")), b = rect(box);
    return {
      shown: !box.classList.contains("hidden") && b.w > 0, text: box.innerText.replace(/\s+/g, " ").trim(),
      inside: b.l >= panel.l && b.r <= panel.r + 1 && b.t >= panel.t && b.b <= panel.b + 1,
      rows: [...box.querySelectorAll(".rr-list li")].filter((li) => li.getBoundingClientRect().height > 0).map((li) => li.querySelector("b").textContent),
      credit: document.getElementById("radar-attrib").textContent,
      creditClear: time.w === 0 || credit.l >= time.r || credit.t >= time.b || credit.b <= time.t,
      ticker: [...document.querySelectorAll(".ticker-item.roads")].map((e) => e.textContent)[0] || "",
      jobs: window.dashboardTimers().filter((n) => n === "poll:roads").length,
    };
  });
  const open = async () => { await rp.goto(base + "/", { waitUntil: "load" }); await rp.waitForFunction(() => !!document.querySelector("#map.leaflet-container") && document.getElementById("radar-time").textContent !== "", null, { timeout: 15000 }).catch(() => {}); await rp.waitForTimeout(1500); };
  const roadsNow = async (want) => { for (let i = 0; i < 40; i++) { const r = await api("/api/roads"); if (want(r)) return r; await new Promise((res) => setTimeout(res, 500)); } return api("/api/roads"); };
  await api("/api/settings", { method: "PUT", json: { config: { roads: { show: "all", miles: 100, ticker: true } } } });
  await roadsNow((r) => r.status === 200 && r.data.ok);
  await open();
  await rp.waitForSelector("#radar-roads:not(.hidden)", { timeout: 15000 }).catch(() => {});
  const home = await look(), homeInk = await ink();
  check("roads: the radar map shows the highways near home in the 511 colours, with a key that says how many miles are affected",
    home.shown && home.inside && /^ROADS\s*Partly covered \d+ mi\s*Completely covered \d+ mi/i.test(home.text) && homeInk.surfaces === 1 && homeInk.green > 50 && homeInk.blue > 200 && homeInk.pink > 200 && home.jobs === 1, JSON.stringify({ home, homeInk }));
  check("roads: the credit the data's licence asks for is on the map, and does not run under the radar's clock", /Roads: NE, KS 511 via Iowa DOT$/.test(home.credit) && home.creditClear && home.rows.length === 0, JSON.stringify(home));
  check("roads: the news ticker mentions the snow, with the nearest road", /^Roads\s*Snow or ice on \d+ of \d+ highway sections within 100 miles.*Nearest: NE 4,/.test(home.ticker), home.ticker);
  for (let i = 0; i < 8 && !(await rp.evaluate(() => document.body.classList.contains("page-weather"))); i++) { await rp.keyboard.press("ArrowRight"); await rp.waitForTimeout(900); }
  await rp.waitForTimeout(1200);
  const wx = await look(), wxInk = await ink();
  check("roads: on the Weather page the box lists the four nearest roads with snow or ice, nearest first, inside the radar panel",
    wx.shown && wx.inside && wx.rows.length === 4 && wx.rows[0] === "NE 4, 3 miles west of Daykin to Plymouth" && wx.rows[1] === "NE 4, Plymouth to Beatrice" && /<1 mi/.test(wx.text) && wx.creditClear && wxInk.surfaces === 1 && wxInk.pink > 200, JSON.stringify({ wx, wxInk }));
  // the settings page: the Weather card carries the three road settings
  await page.goto(base + "/manage#settings", { waitUntil: "load" });
  await page.waitForFunction(() => document.querySelector('select[name="roads.show"]').value === "all" && document.querySelector('input[name="roads.miles"]').value === "100");
  await page.selectOption('select[name="roads.show"]', "trouble");
  await page.fill('input[name="roads.miles"]', "60");
  await page.uncheck('input[name="roads.ticker"]');
  await page.click('form[data-section="weather"] button[type=submit]');
  await page.waitForFunction(() => /^Saved/.test(document.getElementById("toast").textContent));
  const saved = (await api("/api/settings")).data.config.roads;
  const pub = (await (await fetch(base + "/api/config")).json()).roads;
  const closer = await roadsNow((r) => r.status === 200 && r.data.ok && r.data.data.radius_miles === 60);
  check("roads: the settings page saves the choice, the distance and the ticker switch", saved.show === "trouble" && saved.miles === 60 && saved.ticker === false && pub.show === "trouble" && pub.ticker === false && closer.data.data.radius_miles === 60, JSON.stringify({ saved, pub }));
  await open();
  await rp.waitForSelector("#radar-roads:not(.hidden)", { timeout: 15000 }).catch(() => {});
  const only = await look(), onlyInk = await ink();
  check("roads: 'only roads with snow or ice' leaves the normal roads off the map, and the ticker switch keeps it out of the ticker", only.shown && onlyInk.green === 0 && onlyInk.blue > 200 && onlyInk.pink > 200 && only.ticker === "", JSON.stringify({ only, onlyInk }));
  const bad = await api("/api/settings", { method: "PUT", json: { config: { roads: { show: "sideways", miles: 5000 } } } });
  check("roads: a choice that does not exist, or a silly distance, is refused", bad.status === 422 && bad.data.errors.length === 2, JSON.stringify(bad.data));
  const off = await api("/api/settings", { method: "PUT", json: { config: { roads: { show: "off", miles: 60, ticker: true } } } });
  const gone = await roadsNow((r) => r.status === 404);
  const health = (await api("/api/health")).data;
  await open();
  const none = await look(), noneInk = await ink();
  check("roads: switched off, nothing is fetched and the map is the plain radar again", off.status === 200 && gone.status === 404 && !("roads" in health.sources) && !none.shown && noneInk.green + noneInk.blue + noneInk.pink === 0 && !/511/.test(none.credit) && none.ticker === "" && none.jobs === 0, JSON.stringify({ none, noneInk, status: gone.status }));
  await api("/api/settings", { method: "PUT", json: { config: { roads: { show: "all", miles: 100, ticker: true } } } });
  const back = await roadsNow((r) => r.status === 200 && r.data.ok);
  check("roads: switched back on, the reports return", back.status === 200 && back.data.data.sections > 100, String(back.status));
  await rp.unroute("**/api/alerts");  // with the sample storm warning up, its big radar carries the road lines too
  await rp.goto(base + "/", { waitUntil: "load" });
  await rp.waitForFunction(() => !!document.querySelector("#takeover-map .leaflet-roads-pane canvas"), null, { timeout: 15000 }).catch(() => {});
  await rp.waitForTimeout(1000);
  const storm = await rp.evaluate(() => {
    const all = document.querySelectorAll("#takeover-map .leaflet-roads-pane canvas"), c = all[0];
    let pink = 0;
    if (c && c.width) { const px = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; for (let i = 0; i < px.length; i += 4) if (px[i + 3] > 200 && px[i] > 200 && px[i + 1] < 120 && px[i + 2] > 200) pink++; }
    return { up: document.body.classList.contains("overlay-open"), surfaces: all.length, pink };
  });
  check("roads: the storm-mode radar shows the road lines too", storm.up && storm.surfaces === 1 && storm.pink > 500, JSON.stringify(storm));
  // as the day goes on: the roads clear, then the reports stop arriving, then the snow is back
  const ctx2 = await browser.newContext({ viewport: { width: 1920, height: 1080 }, serviceWorkers: "block" });
  const up = await ctx2.newPage();
  up.on("pageerror", (e) => errs.push(e.message));
  await up.route("**/api/alerts", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));
  let stage = 0, asked = 0;
  await up.route("**/api/roads", async (route) => {
    const res = await route.fetch(); const env = await res.json(); const d = env.data; asked++;
    if (stage === 1) { for (const sg of d.segments) sg.level = 1; Object.assign(d, { trouble: 0, worst: 1, nearest: [], headline: "", levels: d.levels.filter((l) => l.level === 1), updated: new Date(Date.parse(d.updated) + 600000).toISOString() }); }
    if (stage === 2) Object.assign(d, { covered: false, stale: true, segments: [], levels: [], nearest: [], headline: "", trouble: 0, sections: 0 });
    await route.fulfill({ response: res, json: env });
  });
  await up.clock.install({ time: new Date() });
  await up.goto(base + "/", { waitUntil: "load" });
  await up.waitForSelector("#radar-roads:not(.hidden)", { timeout: 15000 }).catch(() => {});
  const seen = () => up.evaluate(() => {
    const all = document.querySelectorAll("#map .leaflet-roads-pane canvas"), c = all[0], out = { surfaces: all.length, green: 0, pink: 0 };
    if (c && c.width) { const px = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; for (let i = 0; i < px.length; i += 4) { if (px[i + 3] > 60 && px[i + 1] > 150 && px[i] < 110 && px[i + 2] < 60) out.green++; else if (px[i + 3] > 200 && px[i] > 200 && px[i + 1] < 120 && px[i + 2] > 200) out.pink++; } }
    const box = document.getElementById("radar-roads");
    return { ...out, shown: !box.classList.contains("hidden"), text: box.innerText.replace(/\s+/g, " ").trim(), ticker: document.querySelectorAll(".ticker-item.roads").length, credit: /511/.test(document.getElementById("radar-attrib").textContent) };
  });
  const onHome = () => up.evaluate(() => document.body.classList.contains("page-home"));
  // the page asks again every five minutes; the jump also turns the page, so each look is taken back on the home page
  const later = async (n) => {
    stage = n; const was = asked;
    for (let i = 0; i < 3 && asked === was; i++) { await up.clock.fastForward(306000); await up.waitForTimeout(700); }
    for (let i = 0; i < 8 && !(await onHome()); i++) { await up.keyboard.press("ArrowRight"); await up.clock.runFor(1200); await up.waitForTimeout(200); }
    await up.clock.runFor(1500); await up.waitForTimeout(300);
    return seen();
  };
  await up.clock.runFor(1500);
  const snowy = await seen(), cleared = await later(1), lost = await later(2), again = await later(0);
  check("roads: when the roads clear the pink and blue go, the key says normal and the ticker line is dropped",
    snowy.pink > 200 && snowy.ticker > 0 && cleared.pink === 0 && cleared.green > snowy.green && /^ROADS Normal within 100 miles/i.test(cleared.text) && cleared.ticker === 0 && cleared.surfaces === 1, JSON.stringify({ snowy, cleared }));
  check("roads: when the reports stop arriving the lines, the key and the credit come off the map", !lost.shown && lost.green + lost.pink === 0 && !lost.credit && lost.ticker === 0, JSON.stringify(lost));
  check("roads: when they return the map is drawn again exactly as before, on the same single drawing surface (even though they arrived while another page was up)",
    again.shown && again.green === snowy.green && again.pink === snowy.pink && again.text.replace(/\d+:\d+ [AP]M/, "") === snowy.text.replace(/\d+:\d+ [AP]M/, "") && again.ticker > 0 && again.credit && again.surfaces === 1 && asked >= 4, JSON.stringify({ again, asked }));
  await ctx2.close();
  check("roads: no page errors", errs.length === 0, errs.join(" | "));
  await ctx.close();
}
// ---- Markets page: its screens share the page's time, and it always opens on the overview ----
{
  const mp = await (await browser.newContext({ viewport: { width: 1920, height: 1080 }, serviceWorkers: "block" })).newPage();
  const errs = []; mp.on("pageerror", (e) => errs.push(e.message));
  await mp.route("**/api/alerts", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));
  await mp.clock.install({ time: new Date() });
  await mp.goto(base + "/", { waitUntil: "load" });
  const pub = await (await fetch(base + "/api/config")).json();
  const sec = Math.max(6, pub.markets.seconds), screens = 1 + Math.ceil(pub.markets.count / 6), pageSec = pub.pages.seconds;
  const total = sec + 4 + (screens - 1) * sec, stretch = Math.max(1, pageSec / total), first = (sec + 4) * stretch, each = sec * stretch;
  const onMarkets = () => mp.evaluate(() => document.body.classList.contains("page-markets"));
  const active = () => mp.evaluate(() => [...document.querySelectorAll("#mk-screens .mk-screen")].findIndex((e) => e.classList.contains("active")));
  await mp.waitForFunction(() => document.querySelectorAll("#mk-screens .mk-screen").length > 1, null, { timeout: 15000 }).catch(() => {});
  for (let i = 0; i < 8 && !(await onMarkets()); i++) { await mp.keyboard.press("ArrowRight"); await mp.waitForTimeout(700); }
  await mp.waitForFunction(() => window.dashboardTimers().includes("markets:turn"), null, { timeout: 8000 }).catch(() => {});
  const seen = [await active()];
  await mp.clock.runFor((first - 2) * 1000); seen.push(await active());       // still the overview
  await mp.clock.runFor(4000); seen.push(await active());                      // the first screen of six
  await mp.clock.runFor((each * (screens - 2) + each - 6) * 1000 + 2000); seen.push(await active());  // the last screen, shortly before the page turns
  const stillThere = await onMarkets();
  await mp.clock.runFor(1500);
  await mp.clock.runFor(4000);
  await mp.waitForFunction(() => !document.body.classList.contains("page-markets") && !window.dashboardTimers().includes("markets:turn"), null, { timeout: 8000 }).catch(() => {});
  const left = !(await onMarkets()), resetTo = await active();
  check("markets page: one run through its screens fills the page's time: overview first, each screen once, the last one still up just before the page turns (it used to start over and be cut short)", screens >= 3 && seen.join() === [0, 0, 1, screens - 1].join() && stillThere, JSON.stringify({ seen, stillThere, sec, screens, pageSec }));
  check("markets page: after the page turns the overview is put back, so the next visit opens on it", left && resetTo === 0, JSON.stringify({ left, resetTo }));
  check("markets page: no page errors", errs.length === 0, errs.join(" | "));
  await mp.context().close();
}
// ---- a second TV page fed with out-of-date data, and a clock that can be wound forward ----
const tv2 = await (await browser.newContext({ viewport: { width: 1920, height: 1080 }, serviceWorkers: "block" })).newPage();
const tv2Errors = []; tv2.on("pageerror", (e) => tv2Errors.push(e.message));
let tv2Dialogs = 0; tv2.on("dialog", (d) => { tv2Dialogs++; d.dismiss(); });
await tv2.clock.install({ time: new Date() });
const dayPlus = (n) => new Date(Date.parse(evInfo.today + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
const inMin = (n) => new Date(Date.now() + n * 60000).toISOString();
const staleEvent = (title, extra) => ({ title, start: inMin(-600), end: inMin(-540), all_day: false, date: evInfo.today, location: "", calendar: "Work", color: "#5aa9ff", ...extra });
// the server's copy from yesterday: yesterday is still called "Today", and today's list has an event that is over
await tv2.route("**/api/calendar", (route) => route.fulfill({ json: { ok: true, source: "calendar", fetched_at: inMin(-1440), age_seconds: 86400, stale: true, error: "offline", data: { count: 4, calendars: [], errors: [], days: [
  { date: dayPlus(-1), label: "Today", events: [staleEvent("Check yesterday", { all_day: true, date: dayPlus(-1) })] },
  { date: evInfo.today, label: "Tomorrow", events: [staleEvent("Check over already"), staleEvent("Check still on", { end: inMin(60) }), staleEvent("Check all day", { all_day: true })] },
  { date: dayPlus(1), label: "Someday", events: [staleEvent("Check next day", { all_day: true, date: dayPlus(1) })] }] } } }));
const stormAlert = (event, ends, takeover) => ({ id: event, event, severity: "Severe", headline: event + " for the checks", description: "", instruction: "", starts: inMin(-60), ends, area: "Check County", sender: "NWS", takeover });
await tv2.route("**/api/alerts", (route) => route.fulfill({ json: { ok: true, source: "alerts", fetched_at: inMin(-1), age_seconds: 60, stale: false, error: null, data: { count: 3,
  alerts: [stormAlert("Check Old Warning", inMin(-5), true), stormAlert("Check Tornado Warning", inMin(2), true), stormAlert("Check Flood Advisory", inMin(24 * 60), false)], top: stormAlert("Check Old Warning", inMin(-5), true), takeover: stormAlert("Check Old Warning", inMin(-5), true) } } }));
await tv2.route("**/api/news", async (route) => { await new Promise((d) => setTimeout(d, 1500)); route.continue(); });  // the note reaches the ticker before the headlines
await tv2.route("**/api/roads", (route) => route.fulfill({ status: 404, json: { detail: "off" } }));  // the long road line would make that first list long; this check needs it short
await tv2.goto(base + "/", { waitUntil: "load" });
await tv2.waitForTimeout(4000);
const stale2 = await tv2.evaluate(() => ({ heads: [...document.querySelectorAll("#agenda .day-head")].map((h) => h.firstElementChild.textContent), today: document.querySelector("#agenda .day.today")?.textContent || "", all: document.getElementById("agenda").textContent,
  event: document.getElementById("alert-event").textContent, until: document.getElementById("alert-until").textContent, takeover: !document.getElementById("takeover").classList.contains("hidden"), takeoverEvent: document.getElementById("takeover-event").textContent, pad: document.getElementById("ticker-track").style.paddingRight, items: document.querySelectorAll("#ticker-track .ticker-item").length }));
check("calendar: with a copy from yesterday, the TV names the days itself: yesterday is gone, today is Today, and what is over is left out", stale2.heads.join("|") === "Today|Tomorrow" && /Check still on/.test(stale2.today) && /Check all day/.test(stale2.today) && !/Check yesterday|Check over already/.test(stale2.all) && /Check next day/.test(stale2.all), JSON.stringify(stale2.heads) + stale2.today);
check("storm banner: a warning that has ended is skipped even if the server still lists it first", /^Check Tornado Warning \+1$/.test(stale2.event) && /^until (tomorrow )?\d/.test(stale2.until) && stale2.takeover && stale2.takeoverEvent === "Check Tornado Warning", JSON.stringify([stale2.event, stale2.until, stale2.takeover, stale2.takeoverEvent]));
await tv2.waitForFunction((n) => document.querySelectorAll("#ticker-track .ticker-item").length > n, stale2.items, { timeout: 45000 }).catch(() => {});  // the headlines swap in at the next loop
const tick2 = await tv2.evaluate(() => { const t = document.getElementById("ticker-track"); const pad = parseFloat(t.style.paddingRight) || 0; return { items: t.children.length, pad, view: t.parentElement.clientWidth, half: (t.scrollWidth - pad) / 2 }; });
check("news ticker: the gap made for a short first list is not left behind when the headlines arrive (the loop used to jump)", parseFloat(stale2.pad) > 0 && tick2.items > stale2.items && Math.abs(tick2.pad - Math.max(0, tick2.view - tick2.half)) < 2, `first ${stale2.items} items, padding "${stale2.pad}"; then ${JSON.stringify(tick2)}`);
await tv2.clock.fastForward("03:10");
await tv2.waitForTimeout(500);
const ended2 = await tv2.evaluate(() => ({ event: document.getElementById("alert-event").textContent, until: document.getElementById("alert-until").textContent, takeover: !document.getElementById("takeover").classList.contains("hidden") }));
check("storm banner: when a warning ends it leaves the screen within a minute, takeover included, and the next one says it runs until tomorrow", ended2.event === "Check Flood Advisory" && /^until tomorrow \d/.test(ended2.until) && !ended2.takeover, JSON.stringify(ended2));
// a stray key must not park the TV
await tv2.keyboard.press("g");
await tv2.waitForSelector("#scores-grid .game");
const cards2 = await tv2.$$eval("#scores-grid .game .when", (els) => els.map((e) => e.textContent));
check("scoreboard: a game with a day but no start time says so, never 12:00 AM", cards2.some((t) => /No score reported yet/.test(t)) && !cards2.some((t) => /12:00 AM/.test(t)), cards2.filter((t) => /reported|12:00/.test(t)).slice(0, 3).join(" | "));
await tv2.clock.fastForward("09:00");
const open9 = await tv2.$eval("#scores-full", (el) => !el.classList.contains("hidden"));
await tv2.clock.fastForward("02:00");
await tv2.waitForTimeout(300);
check("scoreboard: left open by a stray key, it closes by itself after ten quiet minutes", open9 && (await tv2.$eval("#scores-full", (el) => el.classList.contains("hidden"))) && !(await tv2.evaluate(() => document.body.classList.contains("overlay-open"))));
const clockAt = () => tv2.evaluate(() => Date.now());
await tv2.keyboard.press("d");
await tv2.waitForSelector(".ask");
const t0 = await clockAt();
await tv2.clock.fastForward("00:20");
const asked = { text: await tv2.textContent(".ask p"), moved: (await clockAt()) - t0 >= 20000, dialogs: tv2Dialogs };
await tv2.keyboard.press("s");  // other keys wait while the question is up
await tv2.keyboard.press("Escape");
const askGone = (await tv2.locator(".ask").count()) === 0 && new URL(tv2.url()).pathname === "/";
await tv2.keyboard.press("d");
await tv2.waitForSelector(".ask");
await tv2.clock.fastForward("01:05");
await tv2.waitForTimeout(300);
check("Desktop key: the question is on the page, the clock keeps running behind it, Escape or a quiet minute answers no", /Close the dashboard/.test(asked.text) && asked.moved && asked.dialogs === 0 && askGone && (await tv2.locator(".ask").count()) === 0 && tv2Dialogs === 0, JSON.stringify(asked));
// a reload waits for the server
await tv2.evaluate(() => { window.__sameLoad = true; });
await tv2.route("**/api/health", (route) => route.abort());
const versionWas = (await api("/api/config")).data.config_version;
await api("/api/settings", { method: "PUT", json: { config: { todo: { max_items: 8 } } } });
await tv2.clock.fastForward("02:30");
await tv2.waitForTimeout(1000);
const waited = (await api("/api/config")).data.config_version !== versionWas && (await tv2.evaluate(() => window.__sameLoad === true));
await tv2.unroute("**/api/health");
await tv2.clock.fastForward("00:20");
await tv2.waitForFunction(() => window.__sameLoad !== true, null, { timeout: 15000 }).catch(() => {});
check("reload: with the server not answering the TV keeps its page and waits; it reloads once the server is back", waited && (await tv2.evaluate(() => window.__sameLoad !== true && !!document.getElementById("clock-time"))));
check("no errors on the second TV page", tv2Errors.length === 0, tv2Errors.join(" | "));
await tv2.context().close();
// ---- backups and keeping watch ----------------------------------------------------------------
if (PIN) {
  const g = await fetch(base + "/api/backup");
  const r = await fetch(base + "/api/backup/restore", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: "x" }) });
  const h = await fetch(base + "/api/health/settings");
  check("backups: listing, restoring and the phone-message settings need the PIN", g.status === 401 && r.status === 401 && h.status === 401, `${g.status} ${r.status} ${h.status}`);
}
const bk0 = await api("/api/backup");
check("backups: on by default, into a WatcherBackups folder in the home folder", bk0.status === 200 && bk0.data.enabled === true && /WatcherBackups$/.test(bk0.data.folder_path) && bk0.data.time === "03:15", JSON.stringify(bk0.data).slice(0, 300));
for (const b of bk0.data.backups || []) { /* left by an earlier run: harmless, the checks below count from here */ }
const bkBad = await api("/api/backup", { method: "PUT", json: { time: "late", keep: 0, folder: "relative/folder" } });
check("backups: a bad time, count or folder is refused with reasons", bkBad.status === 422 && bkBad.data.errors.length === 3, JSON.stringify(bkBad.data));
const bkSet = await api("/api/backup", { method: "PUT", json: { time: "04:30", keep: 5, enabled: true, photos: false, folder: "~/WatcherBackups" } });
check("backups: settings are saved", bkSet.status === 200 && bkSet.data.time === "04:30" && bkSet.data.keep === 5 && (await api("/api/backup")).data.time === "04:30", JSON.stringify(bkSet.data).slice(0, 200));
await api("/api/notes", { method: "PUT", json: { text: "Check: before the backup" } });
const bkNow = await api("/api/backup/now", { method: "POST" });
const bkName = bkNow.data && bkNow.data.name;
check("backups: Back up now makes a file and lists it", bkNow.status === 200 && /^watcher-backup-\d{8}-\d{6}-manual\.tar\.gz$/.test(bkName || "") && bkNow.data.backups[0].name === bkName && bkNow.data.last.ok === true, JSON.stringify(bkNow.data).slice(0, 300));
await api("/api/notes", { method: "PUT", json: { text: "Check: changed after the backup" } });
const bkBadName = await api("/api/backup/restore", { method: "POST", json: { name: "../../etc/passwd" } });
const versionBeforeRestore = (await api("/api/config")).data.config_version;
await new Promise((r) => setTimeout(r, 1100));  // backup names go by the second
const bkRestore = await api("/api/backup/restore", { method: "POST", json: { name: bkName } });
const noteBack = (await api("/api/notes")).data;
check("backups: Restore puts the note back, saves what was there first, and a made-up file name is refused",
  bkBadName.status === 422 && bkRestore.status === 200 && /before-restore/.test(bkRestore.data.safety_copy || "") && JSON.stringify(noteBack).includes("before the backup")
  && (await api("/api/backup")).data.backups.some((b) => b.reason === "before-restore") && (await api("/api/config")).data.config_version > versionBeforeRestore,
  JSON.stringify(bkRestore.data).slice(0, 300) + JSON.stringify(noteBack).slice(0, 120));
const beat = await api("/api/tv/heartbeat", { method: "POST", json: { page: "home" } });
const outsideBeat = await fetch(base + "/api/tv/heartbeat", { method: "POST", headers: { "Content-Type": "application/json", "cf-connecting-ip": "203.0.113.9", ...(PIN ? { "X-Pin": PIN } : {}) }, body: "{}" });
const outsideCounted = outsideBeat.status === 200 ? (await outsideBeat.json()).counted : false;
check("health: the TV's own browser is counted as alive; a visitor from outside is not", beat.status === 200 && beat.data.counted === true && outsideCounted === false, JSON.stringify(beat.data) + outsideBeat.status);
const hOk = await api("/api/health/check", { method: "POST" });
check("health: with everything working nothing is reported", hOk.status === 200 && hOk.data.ok === true && hOk.data.problems.length === 0, JSON.stringify(hOk.data));
const hBad = await api("/api/health/settings", { method: "PUT", json: { ntfy_topic: "short" } });
const hSet = await api("/api/health/settings", { method: "PUT", json: { ntfy_topic: "watcher-check-Abc123xyz", watchdog: true } });
const hTest = await api("/api/health/test-push", { method: "POST" });
const hGet = await api("/api/health/settings");
check("health: a phone-message topic is checked and saved, and a test message can be sent", hBad.status === 422 && hSet.status === 200 && hTest.status === 200 && hGet.data.ntfy_topic === "watcher-check-Abc123xyz" && /^watcher-[A-Za-z0-9]{12,}$/.test(hGet.data.suggested_topic), JSON.stringify(hTest.data) + JSON.stringify(hGet.data).slice(0, 200));
await page.setViewportSize({ width: 390, height: 844 });
await page.goto(base + "/manage#system", { waitUntil: "load" });
await page.waitForSelector("#backup-list [data-restore]", { timeout: 8000 }).catch(() => {});
const bkUi = await page.evaluate(() => ({ rows: document.querySelectorAll("#backup-list [data-restore]").length, status: document.getElementById("backup-status").textContent, time: document.getElementById("backup-time").value,
  banner: document.getElementById("health-banner").classList.contains("hidden"), wide: document.documentElement.scrollWidth > innerWidth + 1, topic: document.getElementById("health-topic").value, health: document.getElementById("health-status").textContent }));
check("System tab: the Backups card lists the saved backups with Restore buttons, and fits a phone", bkUi.rows >= 2 && /Last backup/.test(bkUi.status) && bkUi.time === "04:30" && !bkUi.wide, JSON.stringify(bkUi));
check("System tab: Keeping watch says all is well and no warning box is shown", bkUi.banner && /Everything checked is working/.test(bkUi.health) && bkUi.topic === "watcher-check-Abc123xyz", JSON.stringify(bkUi));
await api("/api/backup", { method: "PUT", json: { folder: "/proc/no-such-place/backups" } });
const bkFail = await api("/api/backup/now", { method: "POST" });
await api("/api/health/check", { method: "POST" });
await page.reload({ waitUntil: "load" });
await page.waitForSelector("#health-banner:not(.hidden)", { timeout: 8000 }).catch(() => {});
const bannerText = await page.evaluate(() => document.getElementById("health-banner").innerText);
check("health: a backup that fails is said plainly, on the card and in a warning box at the top of the page", bkFail.status === 500 && /could not be made/.test(bkFail.data.detail || "") && /One thing needs a look/.test(bannerText) && /backup could not be made/.test(bannerText), bkFail.status + " " + bannerText);
await api("/api/backup", { method: "PUT", json: { folder: "~/WatcherBackups", time: "03:15", keep: 14 } });
await new Promise((r) => setTimeout(r, 1100));
const bkAgain = await api("/api/backup/now", { method: "POST" });
const hClear = await api("/api/health/check", { method: "POST" });
await api("/api/health/settings", { method: "PUT", json: { ntfy_topic: "" } });
check("health: once a backup works again the warning goes away", bkAgain.status === 200 && hClear.data.ok === true, JSON.stringify(hClear.data));
// ---- shared album (iPhone) ---------------------------------------------------------------------
if (PIN) {
  const g = await fetch(base + "/api/album");
  const w = await fetch(base + "/api/album", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ link: "" }) });
  check("shared album: reading or changing the link needs the PIN", g.status === 401 && w.status === 401, `${g.status} ${w.status}`);
}
const alb0 = await api("/api/album");
check("shared album: none is followed to begin with", alb0.status === 200 && alb0.data.set === false && alb0.data.link === "", JSON.stringify(alb0.data));
const albBad = await api("/api/album", { method: "PUT", json: { link: "https://photos.app.goo.gl/abc123" } });
check("shared album: a link that is not an iCloud shared album is refused with a reason", albBad.status === 422 && /iCloud/.test((albBad.data.errors || []).join(" ")), JSON.stringify(albBad.data));
const albLink = "https://www.icloud.com/sharedalbum/#B0aGWZuqDGlXYz2";
const albSet = await api("/api/album", { method: "PUT", json: { link: albLink } });
const albCfg = JSON.stringify((await api("/api/config")).data);
check("shared album: a link is saved, and it is not handed to the TV page", albSet.status === 200 && albSet.data.set === true && albSet.data.link === albLink && !albCfg.includes("B0aGWZuqDGlXYz2"), JSON.stringify(albSet.data).slice(0, 300));
await page.goto(base + "/manage#photos", { waitUntil: "load" });
await page.waitForFunction(() => /Saved/.test(document.getElementById("album-status").textContent), null, { timeout: 8000 }).catch(() => {});
const albUi = await page.evaluate(() => ({ link: document.getElementById("album-link").value, status: document.getElementById("album-status").textContent,
  remove: !document.getElementById("album-remove").classList.contains("hidden"), wide: document.documentElement.scrollWidth > innerWidth + 1 }));
check("Photos tab: the Shared album card shows the saved link, says what is happening, and fits a phone", albUi.link === albLink && /Saved/.test(albUi.status) && albUi.remove && !albUi.wide, JSON.stringify(albUi));
const albOff = await api("/api/album", { method: "PUT", json: { link: "" } });
check("shared album: Stop following clears it", albOff.status === 200 && albOff.data.set === false && (await api("/api/album")).data.link === "", JSON.stringify(albOff.data).slice(0, 200));
// ---- chore points (optional) ---------------------------------------------------------------------
const chP0 = (await api("/api/chores")).data.data;
const ptsWho = chP0.people[0];
check("chore points: nothing about points is shown until a chore is worth some", chP0.uses_points === false && !!ptsWho, JSON.stringify(chP0.people));
const ptsBad = await api("/api/chores", { method: "POST", json: { title: "Check too many points", who: ptsWho.id, days: [], points: 500 } });
const ptsAdd = await api("/api/chores", { method: "POST", json: { title: "Check points chore", who: ptsWho.id, days: [], points: 5 } });
const ptsId = ((ptsAdd.data.data.chores || []).find((c) => c.title === "Check points chore") || {}).id;
const ptsTick = await api(`/api/chores/${ptsId}/done`, { method: "POST", json: { done: true } });
const ptsAfter = ptsTick.data.data.people.find((p) => p.id === ptsWho.id);
check("chore points: a chore can be worth points, and ticking it adds them to the week and the running total", ptsBad.status === 422 && ptsAdd.status === 200 && ptsTick.data.data.uses_points === true && ptsAfter.points_week === 5 && ptsAfter.points === 5, JSON.stringify([ptsBad.status, ptsAfter]));
await page.goto(base + "/manage#chores", { waitUntil: "load" });
await page.waitForSelector("#points-card:not(.hidden)", { timeout: 8000 }).catch(() => {});
const ptsUi = await page.evaluate(() => ({ card: !document.getElementById("points-card").classList.contains("hidden"), list: document.getElementById("points-list").innerText, row: [...document.querySelectorAll("#chore-today li")].map((li) => li.innerText.replace(/\s+/g, " ").trim()).find((t) => /points chore/.test(t)) || "", wide: document.documentElement.scrollWidth > innerWidth + 1 }));
check("Chores tab: the Points card lists each person's points and the chore shows its stars", ptsUi.card && /★ 5/.test(ptsUi.list) && /5 this week/.test(ptsUi.list) && /★ 5/.test(ptsUi.row) && !ptsUi.wide, JSON.stringify(ptsUi));
if (PIN) {
  const r = await fetch(base + "/api/chores/points/reset", { method: "POST" });
  check("chore points: starting again from zero needs the PIN", r.status === 401, String(r.status));
}
const ptsUntick = await api(`/api/chores/${ptsId}/done`, { method: "POST", json: { done: false } });
const ptsRetick = await api(`/api/chores/${ptsId}/done`, { method: "POST", json: { done: true } });
const ptsReset = await api("/api/chores/points/reset", { method: "POST" });
const ptsZero = ptsReset.data.data.people.find((p) => p.id === ptsWho.id);
check("chore points: unticking takes them back, and Start again clears the running total but not this week's ticks",
  ptsUntick.data.data.people.find((p) => p.id === ptsWho.id).points === 0 && ptsRetick.data.data.people.find((p) => p.id === ptsWho.id).points === 5 && ptsReset.status === 200 && ptsZero.points === 0 && ptsZero.points_week === 5, JSON.stringify(ptsZero));
await api(`/api/chores/${ptsId}`, { method: "DELETE" });

// ---- Family page as a list, larger type, and the screen margin -----------------------------------
const fitSet = await api("/api/settings", { method: "PUT", json: { config: { calendar: { days_ahead: 7, family_view: "list", week_start: "monday" }, display: { text_size: "large", safe_edge: 5 } } } });
const fitCfg = (await api("/api/config")).data;
check("settings: the Family-page view, first day of the week, text size and screen margin are saved and told to the TV", fitSet.status === 200 && fitCfg.calendar.family_view === "list" && fitCfg.display.text_size === "large" && fitCfg.display.safe_edge === 5, JSON.stringify([fitSet.data, fitCfg.calendar, fitCfg.display && fitCfg.display.text_size]));
const fitBad = await api("/api/settings", { method: "PUT", json: { config: { display: { text_size: "giant", safe_edge: 40 } } } });
check("settings: a made-up text size or a margin that is too big is refused", fitBad.status === 422 && fitBad.data.errors.length === 2, JSON.stringify(fitBad.data));
const tvFit = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
await tvFit.goto(base + "/", { waitUntil: "load" });
await tvFit.waitForFunction(() => document.getElementById("agenda").dataset.hasData === "1", null, { timeout: 15000 }).catch(() => {});
await tvFit.keyboard.press("Escape");
const fitHome = await tvFit.evaluate(() => { const b = document.body.getBoundingClientRect(), board = document.querySelector(".board").getBoundingClientRect(); return { rem: parseFloat(getComputedStyle(document.documentElement).fontSize), body: [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)], board: [Math.round(board.left), Math.round(board.right), Math.round(board.bottom)], scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight], safe: document.body.classList.contains("safe-edge") }; });
check("TV: a 5% margin leaves the edges empty all round, and Large type is 8% bigger than the margin alone would give",
  fitHome.safe && fitHome.body.join(",") === "96,54,1728,972" && fitHome.board[0] === 96 && fitHome.board[1] === 1824 && fitHome.board[2] === 1026 && Math.abs(fitHome.rem - 16 * 0.9 * 1.08) < 0.05 && fitHome.scroll[0] <= 1920 && fitHome.scroll[1] <= 1080, JSON.stringify(fitHome));
await tvFit.keyboard.press("g"); await tvFit.waitForTimeout(600);
const fitOverlay = await tvFit.evaluate(() => { const r = document.getElementById("scores-full").getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom), document.getElementById("scores-full").classList.contains("hidden")]; });
check("TV: a full-screen layer (the scoreboard) stays inside the margin too", fitOverlay.join(",") === "96,54,1824,1026,false", JSON.stringify(fitOverlay));
await tvFit.keyboard.press("Escape"); await tvFit.waitForTimeout(400);
for (let i = 0; i < 8; i++) { if (await tvFit.evaluate(() => document.body.classList.contains("page-family"))) break; await tvFit.keyboard.press("ArrowRight"); await tvFit.waitForTimeout(900); }
const fitFam = await tvFit.evaluate(() => { const box = (sel) => { const r = document.querySelector(sel).getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right)]; }; return { fam: document.body.classList.contains("page-family"), month: document.body.classList.contains("cal-month"), agenda: getComputedStyle(document.getElementById("agenda")).display, grid: getComputedStyle(document.getElementById("cal-month")).display, days: document.querySelectorAll("#agenda .day").length, cal: box(".calendar"), chores: box(".chores"), todo: box(".todo") }; });
check("family page: set to the day-by-day list, the three panels sit side by side as before", fitFam.fam && !fitFam.month && fitFam.agenda !== "none" && fitFam.grid === "none" && fitFam.days === 8 && fitFam.cal[1] <= fitFam.chores[0] && fitFam.chores[1] <= fitFam.todo[0], JSON.stringify(fitFam));
const monCal = (await api("/api/calendar")).data.data.month;
check("calendar: with weeks starting on Monday the month grid starts on a Monday", monCal.week_start === "monday" && new Date(monCal.start + "T12:00:00Z").getUTCDay() === 1 && monCal.days.length === 35, JSON.stringify({ start: monCal.start, n: monCal.days.length }));
await tvFit.close();
await api("/api/settings", { method: "PUT", json: { config: { calendar: { days_ahead: 7, family_view: "month", week_start: "sunday" }, display: { text_size: "normal", safe_edge: 0 } } } });

const tvBeat = await browser.newPage({ viewport: { width: 1280, height: 720 } });
const beatSeen = tvBeat.waitForRequest((r) => r.url().endsWith("/api/tv/heartbeat") && r.method() === "POST", { timeout: 15000 }).then(() => true).catch(() => false);
await tvBeat.goto(base + "/", { waitUntil: "load" });
check("TV page: it tells the server it is alive as soon as it loads", await beatSeen);
await tvBeat.close();

// ---- modern and recent art: the switch on the phone page, and the long credit line on the TV ----
{
  await page.goto(base + "/manage#settings", { waitUntil: "load" });
  await page.waitForFunction(() => document.querySelector('input[name="photos.art_modern"]').checked === true && document.querySelector('input[name="photos.seconds_per_photo"]').value !== "");
  await page.uncheck('input[name="photos.art_modern"]');
  await page.click('form[data-section="photos"] button[type=submit]');
  await page.waitForFunction(() => /^Saved/.test(document.getElementById("toast").textContent));
  const offNow = (await api("/api/settings")).data.config.photos, artNow = (await api("/api/photos")).data.data.art;
  check("modern art: the phone page's switch turns it off and keeps the other photo settings", offNow.art_modern === false && offNow.art === true && offNow.art_every === 4 && !artNow.some((p) => p.modern) && artNow.length === 3, JSON.stringify(offNow));
  await page.reload({ waitUntil: "load" });
  await page.waitForFunction(() => document.querySelector('input[name="photos.seconds_per_photo"]').value !== "");
  check("modern art: the phone page shows the switch as off after a reload", await page.evaluate(() => document.querySelector('input[name="photos.art_modern"]').checked === false));
  await page.check('input[name="photos.art_modern"]');
  await page.click('form[data-section="photos"] button[type=submit]');
  await page.waitForFunction(() => /^Saved/.test(document.getElementById("toast").textContent));
  check("modern art: and back on", (await api("/api/settings")).data.config.photos.art_modern === true && (await api("/api/photos")).data.data.art.some((p) => p.modern));
  for (const [label, w, h] of [["a 1080p TV", 1920, 1080], ["a small TV", 1280, 720]]) {
    const tvArt = await browser.newPage({ viewport: { width: w, height: h } });
    await tvArt.route("**/api/alerts", (r) => r.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
    await tvArt.route("**/api/photos", async (r) => {
      const resp = await r.fetch(); const j = await resp.json();
      j.data.photos = []; j.data.art = j.data.art.filter((a) => a.modern);
      await r.fulfill({ response: resp, json: j });
    });
    await tvArt.goto(base + "/", { waitUntil: "load" });
    await tvArt.waitForFunction(() => /Alma Thomas/.test(document.getElementById("photo-caption").textContent), null, { timeout: 30000 }).catch(() => {});
    const m = await tvArt.evaluate(() => {
      const cap = document.getElementById("photo-caption"), c = cap.getBoundingClientRect(), b = cap.parentElement.getBoundingClientRect();
      return { text: cap.innerText, inside: c.left >= b.left && c.right <= b.right && c.top >= b.top && c.bottom <= b.bottom, share: Math.round((c.height / b.height) * 100), credit: getComputedStyle(cap.querySelector(".credit") || cap).fontSize };
    });
    check(`modern art on ${label}: the caption names the work and artist, with the museum and copyright notice beneath, inside the picture's box`,
      /^Starry Night and the Astronauts — Alma Thomas, 1972\nArt Institute of Chicago · © Estate of Alma Thomas .*New York$/.test(m.text) && m.inside && m.share < 25, JSON.stringify(m));
    await tvArt.close();
  }
}

await browser.close();
stub.close();
await new Promise((r) => setTimeout(r, 300));
const down = await rawGet("/", globeHeaders);
check("globe.localhost explains when the app is not running", down.status === 502 && down.body.includes("isn't running"), `${down.status}`);
await api("/api/settings", { method: "PUT", json: { config: { globe: { enabled: false, port: 4173 }, clock: { style: "led" }, display: { night_mode: true, night_from: "22:00", night_to: "06:00" }, pages: { cycle: true, seconds: 60, list: ["home", "weather", "photos", "family", "sports", "news", "markets"] } } } });
await api("/api/cameras/setup", { method: "PUT", json: { list: [], popup_seconds: 30 } });
const pkgGone = await api("/api/packages/1Z999AA10123456784", { method: "DELETE" });
check("package removed", pkgGone.status === 200 && !(await api("/api/packages")).data.data.items.some((p) => p.number === "1Z999AA10123456784"));
const gone = await api(`/api/messages/${posted.data.id}`, { method: "DELETE" });
check("message removed", gone.status === 200 && !(await api("/api/messages")).data.data.items.some((m) => m.id === posted.data.id));
const evGone = await api(`/api/events/${evAdd.data.id}`, { method: "DELETE" });
const calAfter = await waitForCalendar((d) => !d.days.some((day) => day.events.some((e) => /^Check /.test(e.title))));
check("events: deleting one takes it off the TV, and the legend entry goes with the last one", evGone.status === 200 && !calAfter.days.some((day) => day.events.some((e) => /^Check /.test(e.title))) && !calAfter.calendars.some((c) => c.name === "Added here"), JSON.stringify(calAfter.calendars));
const chWiped = await wipeChores();
check("chores: with everything removed the chart is empty again", chWiped.status === 200 && chWiped.data.data.people.length === 0 && chWiped.data.data.chores.length === 0 && chWiped.data.data.total === 0);
// cleanup to-do + note
for (const i of (await api("/api/todo")).data.data.items) await api(`/api/todo/${i.id}`, { method: "DELETE" });
await api("/api/notes", { method: "PUT", json: { text: "" } });
console.log(failures ? `\n${failures} check(s) FAILED` : "\nall manage checks passed");
process.exit(failures ? 1 : 0);
