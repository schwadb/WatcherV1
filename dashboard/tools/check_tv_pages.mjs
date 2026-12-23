// Looks at every page of the TV screen in a real browser, the way the TV shows them, and checks
// that each one is laid out properly: nothing off the screen, no panel on top of another, the
// page's main content actually drawn, and no errors from the page's own code. A screenshot of
// every page is saved so a person can look too.
//
// Usage: node tools/check_tv_pages.mjs http://127.0.0.1:8099 /folder/for/screenshots
// Run against a server in sample-data mode (see tools/run_checks.sh). It changes two display
// settings for its second pass and puts them back afterwards.
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");

const [base = "http://127.0.0.1:8099", shots = "tv-shots"] = process.argv.slice(2);
const PIN = process.env.DASHBOARD_PIN || "";
mkdirSync(shots, { recursive: true });
let failures = 0;
const check = (label, ok, extra = "") => { console.log((ok ? "PASS " : "FAIL ") + label + (extra && !ok ? `  (${extra})` : "")); if (!ok) failures++; };
const put = async (config) => (await fetch(base + "/api/settings", { method: "PUT", headers: { "Content-Type": "application/json", Origin: base, ...(PIN ? { "X-Pin": PIN } : {}) }, body: JSON.stringify({ config }) })).status;

// What must be on each page for it to count as drawn: [what it is, a CSS selector, the fewest there should be]
const MUST = {
  home: [["the clock", "#clock-time", 1], ["weather", "#weather-temp", 1], ["calendar days", "#agenda .day", 2], ["stock tiles", "#quotes .quote", 2], ["news headlines", "#ticker-track .ticker-item", 2]],
  weather: [["the temperature", "#weather-temp", 1], ["parts of the day", "#weather-parts .wx-part", 4], ["hours", "#hourly li", 4], ["the radar map", "#map.leaflet-container", 1], ["the nearest roads with snow or ice", "#radar-roads .rr-list li", 4]],
  photos: [["a photo", "#photo-a, #photo-b", 1]],
  family: [["the month grid", "#cal-month .mday", 28], ["the to-do panel", ".todo", 1]],
  sports: [["game cards", "#page-scores-grid .game", 1]],
  news: [["news cards", "#news-cards .ncard", 2]],
  markets: [["market tiles", "#mk-screens *", 4]],
};

const browser = await chromium.launch();

async function pass(name, width, height) {
  const tv = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
  const errors = [], refused = [];
  tv.on("pageerror", (e) => errors.push(String(e.message || e).slice(0, 160)));
  tv.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|net::ERR/.test(m.text())) errors.push(m.text().slice(0, 160)); });
  tv.on("response", (r) => { if (r.url().startsWith(base) && r.status() >= 400 && !/\/api\/(sports|alerts|nowplaying|music|spotify)/.test(r.url())) refused.push(`${r.status()} ${r.url().slice(base.length)}`); });
  await tv.goto(base + "/", { waitUntil: "load" });
  await tv.waitForFunction(() => document.getElementById("agenda").dataset.hasData === "1" && document.getElementById("weather-temp").textContent.trim() !== "--", null, { timeout: 20000 }).catch(() => {});
  await tv.keyboard.press("Escape");
  await tv.waitForTimeout(2500);
  const seen = [];
  for (let i = 0; i < 10; i++) {
    const key = await tv.evaluate(() => ([...document.body.classList].find((c) => c.startsWith("page-")) || "page-home").slice(5));
    if (seen.includes(key)) break;
    seen.push(key);
    await tv.waitForTimeout(key === "weather" || key === "news" || key === "markets" ? 3000 : 1500);  // maps, pictures and tiles need a moment
    await tv.screenshot({ path: `${shots}/${name}-${seen.length}-${key}.png` });
    const facts = await tv.evaluate((must) => {
      const body = document.body.getBoundingClientRect();
      const shown = (el) => { const cs = getComputedStyle(el), r = el.getBoundingClientRect(); return cs.display !== "none" && cs.visibility !== "hidden" && r.width > 1 && r.height > 1; };
      const panels = [...document.querySelectorAll(".board > .panel")].filter(shown).map((el) => ({ name: [...el.classList].filter((c) => c !== "panel").join("."), r: el.getBoundingClientRect() }));
      const outside = panels.filter((p) => p.r.left < body.left - 1 || p.r.top < body.top - 1 || p.r.right > body.right + 1 || p.r.bottom > body.bottom + 1).map((p) => p.name);
      const overlaps = [];
      for (let a = 0; a < panels.length; a++) for (let b = a + 1; b < panels.length; b++) {
        const A = panels[a].r, B = panels[b].r;
        const w = Math.min(A.right, B.right) - Math.max(A.left, B.left), h = Math.min(A.bottom, B.bottom) - Math.max(A.top, B.top);
        if (w > 2 && h > 2) overlaps.push(`${panels[a].name} and ${panels[b].name}`);
      }
      const missing = must.filter(([, sel, least]) => [...document.querySelectorAll(sel)].filter(shown).length < least).map(([what]) => what);
      const tiny = [...document.querySelectorAll(".board > .panel")].filter(shown).filter((el) => el.getBoundingClientRect().height < 40 && !el.classList.contains("photo")).map((el) => el.className);
      return { panels: panels.length, outside, overlaps, missing, tiny, scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight], view: [innerWidth, innerHeight],
        body: [Math.round(body.left), Math.round(body.top), Math.round(body.right), Math.round(body.bottom)] };
    }, MUST[key] || []);
    check(`${name}: ${key} page: everything is on the screen, no panel covers another, and its content is drawn`,
      facts.panels >= 2 && !facts.outside.length && !facts.overlaps.length && !facts.missing.length && !facts.tiny.length && facts.scroll[0] <= facts.view[0] && facts.scroll[1] <= facts.view[1], JSON.stringify(facts));
    await tv.keyboard.press("ArrowRight");
    await tv.waitForTimeout(1100);
  }
  check(`${name}: all seven pages were visited`, ["home", "weather", "photos", "family", "sports", "news", "markets"].every((k) => seen.includes(k)), seen.join(", "));
  check(`${name}: the page's own code reported no errors`, errors.length === 0, errors.slice(0, 4).join(" | "));
  check(`${name}: nothing the page asked the dashboard for was refused`, refused.length === 0, [...new Set(refused)].slice(0, 6).join(" | "));
  const jobs = await tv.evaluate(() => (window.dashboardTimers ? window.dashboardTimers() : []));
  const wanted = ["clock", "heartbeat", "health", "config:watch", "panels:idle-check", "photos:next", "poll:weather", "poll:calendar", "poll:news", "page:turn"];
  check(`${name}: the page's repeating jobs are all running, each once (clock, still-here signal, data refreshes, page turns)`, wanted.every((j) => jobs.includes(j)) && new Set(jobs).size === jobs.length, `missing: ${wanted.filter((j) => !jobs.includes(j)).join(", ")}`);
  const edge = await tv.evaluate(() => { const b = document.body.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(innerWidth - b.right), Math.round(innerHeight - b.bottom)]; });
  await tv.close();
  return edge;
}

const plain = await pass("normal", 1920, 1080);
check("normal: the picture fills the whole screen", plain.join(",") === "0,0,0,0", plain.join(","));
check("a smaller TV (1366 x 768) gets the same layout, scaled down", (await pass("small-tv", 1366, 768)).join(",") === "0,0,0,0");
const saved = await put({ display: { text_size: "xlarge", safe_edge: 5 } });
if (saved === 200) {
  await new Promise((r) => setTimeout(r, 500));
  const edged = await pass("extra-large-with-margin", 1920, 1080);
  check("extra large type with a 5% margin: the margin is empty on all four sides", edged.join(",") === "96,54,96,54", edged.join(","));
  await put({ display: { text_size: "normal", safe_edge: 0 } });
} else {
  check("the display settings could be changed for the second pass", false, `HTTP ${saved}${saved === 401 ? " (set DASHBOARD_PIN)" : ""}`);
}
await browser.close();
console.log(failures ? `\n${failures} TV page check(s) FAILED` : "\nall TV page checks passed");
process.exit(failures ? 1 : 0);
