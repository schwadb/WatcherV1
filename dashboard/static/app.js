/* Watcher Dashboard front end. Polls /api/* and renders each panel. No build step, no frameworks. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = { config: null, failures: 0, startedAt: Date.now(), configVersion: null, serverStarted: null, alerts: null };

  // ---------- helpers ----------------------------------------------------------------------
  async function getJSON(path) {
    const resp = await fetch(path, { cache: "no-store" });
    if (!resp.ok) throw new Error(`${path} -> HTTP ${resp.status}`);
    return resp.json();
  }

  /** Load the page again, but only once the server answers. Reloading while it is down would
   *  leave the TV on the browser's error page for good. */
  let reloading = false;
  async function safeReload() {
    if (reloading) return;
    reloading = true;
    for (;;) {
      try { if ((await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(8000) })).ok) break; } catch (err) { /* not back yet */ }
      await new Promise((done) => setTimeout(done, 15000));
    }
    location.reload();
  }

  function tz() { return (state.config && state.config.timezone) || undefined; }
  function hour12() { return !(state.config && state.config.clock_24h); }
  function cfg(path, fallback) {
    let cur = state.config;
    for (const key of path.split(".")) { if (cur == null) return fallback; cur = cur[key]; }
    return cur == null ? fallback : cur;
  }

  function fmtTime(date) {
    return new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", hour12: hour12(), timeZone: tz() }).format(date);
  }
  function fmtParts(date, opts) {
    const parts = new Intl.DateTimeFormat("en-US", { ...opts, hour12: hour12(), timeZone: tz() }).formatToParts(date);
    return (t) => (parts.find((p) => p.type === t) || {}).value || "";
  }
  function fmtShortTime(date) {
    // "9 AM", "12:30 PM" — compact for agenda rows
    const get = fmtParts(date, { hour: "numeric", minute: "2-digit" });
    const minute = get("minute");
    const ampm = get("dayPeriod");
    return `${get("hour")}${minute === "00" && hour12() ? "" : ":" + minute}${ampm ? " " + ampm : ""}`;
  }
  /** Open-Meteo sends local wall-clock times like "2026-09-30T07:23" (no zone). Format them as-is. */
  function fmtLocalClock(localIso, hourOnly) {
    const m = /T(\d{2}):(\d{2})/.exec(localIso || "");
    if (!m) return "";
    let h = Number(m[1]);
    const min = m[2];
    if (!hour12()) return hourOnly ? `${m[1]}:00` : `${m[1]}:${min}`;
    const ampm = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12;
    return hourOnly ? `${h} ${ampm}` : `${h}:${min} ${ampm}`;
  }
  function weekdayShort(isoDate) {
    const d = new Date(isoDate + "T12:00:00");
    return new Intl.DateTimeFormat("en-US", { weekday: "short" }).format(d);
  }
  function todayISO() {
    const get = fmtParts(new Date(), { year: "numeric", month: "2-digit", day: "2-digit" });
    return `${get("year")}-${get("month")}-${get("day")}`;
  }
  function ago(seconds) {
    if (seconds == null) return "never";
    if (seconds < 90) return "just now";
    if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
    if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
    return `${Math.round(seconds / 86400)} d ago`;
  }
  function setBadge(name, env, clientError) {
    const badge = $(`badge-${name}`);
    if (!badge) return;
    badge.classList.remove("show", "error");
    if (clientError) {
      badge.textContent = "connection lost";
      badge.classList.add("show");
    } else if (!env.ok) {
      badge.textContent = "no data: " + (env.error || "waiting for first update").replace(/^\w+Error: /, "");
      badge.classList.add("show", "error");
    } else if (env.stale) {
      badge.textContent = "updated " + ago(env.age_seconds);
      badge.classList.add("show");
    }
  }
  function escapeHTML(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  /** Friendly in-panel hints for the sources that need something from the user. */
  const HINTS = {
    calendar: { needles: ["OUTLOOK_ICS_URL", "link not set"], text: "Add your calendar link on the settings page (or OUTLOOK_ICS_URL in the .env file on the Pi)." },
    stocks: { needles: ["FINNHUB_API_KEY"], text: "Add a free Finnhub key on the settings page (or FINNHUB_API_KEY in the .env file on the Pi)." },
  };
  function renderEmpty(name, env) {
    const hint = HINTS[name];
    const target = name === "calendar" ? $("agenda") : name === "stocks" ? $("quotes") : name === "markets" ? $("mk-screens") : null;
    if (!target || target.dataset.hasData) return;
    const err = env.error || "";
    const msg = hint && hint.needles.some((n) => err.includes(n)) ? hint.text : err ? "Waiting for data…" : "Loading…";
    target.innerHTML = `<div class="muted hint">${escapeHTML(msg)}</div>`;
  }

  /** Poll one endpoint forever. The renderer only runs when the server has data. */
  function startWidget(name, intervalSeconds, render, onMissing) {
    let timer = null;
    async function tick() {
      try {
        const env = await getJSON(`/api/${name}`);
        state.failures = 0;
        setBadge(name, env, false);
        if (env.ok && env.data) {
          try { render(env.data, env); } catch (err) { console.error(name, "render failed", err); }
        } else {
          renderEmpty(name, env);
        }
      } catch (err) {
        if (/HTTP 404/.test(err.message) && onMissing) { onMissing(); return; }  // source not configured
        state.failures += 1;
        console.warn(name, err.message);
        setBadge(name, { ok: true, stale: false }, true);
        if (state.failures > 40) safeReload(); // renderer or server wedged for a long time: start fresh once it answers
      }
      const jitter = Math.random() * 5000;
      timer = setTimeout(tick, intervalSeconds * 1000 + jitter);
    }
    tick();
    return () => clearTimeout(timer);
  }

  // ---------- "what's next" strip + system health ---------------------------------------------
  /** "in 35 m", "in 3 h 12 m", "in 2 d 4 h" for a time in the future. */
  function untilText(ms) {
    const m = Math.max(0, Math.round(ms / 60000));
    if (m < 60) return `in ${m} m`;
    const h = Math.floor(m / 60), rest = m % 60;
    if (h < 24) return rest ? `in ${h} h ${rest} m` : `in ${h} h`;
    const d = Math.floor(h / 24), hh = h % 24;
    return hh ? `in ${d} d ${hh} h` : `in ${d} d`;
  }
  function isoDay(date) { return new Intl.DateTimeFormat("en-CA", { timeZone: tz(), year: "numeric", month: "2-digit", day: "2-digit" }).format(date); }
  function isoPlus(iso, days) { return new Date(Date.parse(iso + "T12:00:00Z") + days * 86400000).toISOString().slice(0, 10); }
  /** "until 9:00 PM", "until tomorrow 12:00 AM", "until Fri 3:00 PM", "until Oct 2": an end time that says which day it means. */
  function untilWords(iso) {
    const end = new Date(iso);
    if (isNaN(end)) return "";
    const days = Math.round((Date.parse(isoDay(end) + "T12:00:00Z") - Date.parse(todayISO() + "T12:00:00Z")) / 86400000);
    if (days <= 0) return "until " + fmtTime(end);
    if (days === 1) return "until tomorrow " + fmtTime(end);
    if (days < 7) return `until ${new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: tz() }).format(end)} ${fmtTime(end)}`;
    return "until " + new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", ...(days > 300 ? { year: "numeric" } : {}), timeZone: tz() }).format(end);
  }
  function dayWord(date) {
    const today = todayISO();
    const iso = isoDay(date);
    if (iso === today) return "";
    const tomorrow = new Date(new Date(today + "T12:00:00Z").getTime() + 86400000).toISOString().slice(0, 10);
    if (iso === tomorrow) return "Tomorrow";
    return new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: tz() }).format(date);
  }
  function nextEventChip(now) {
    const days = (state.calendar && state.calendar.days) || [];
    let pick = null;
    for (const day of days) {
      for (const e of day.events || []) {
        if (e.all_day) continue;
        const start = new Date(e.start), end = new Date(e.end || e.start);
        if (end.getTime() < now) continue;
        pick = { e, start }; break;
      }
      if (pick) break;
    }
    if (!pick) {
      const soon = days.find((d) => (d.events || []).some((e) => e.all_day) && d.label !== "Today");
      const ev = soon && soon.events.find((e) => e.all_day);
      return ev ? `${escapeHTML(soon.label)}: <b>${escapeHTML(ev.title)}</b>` : "";
    }
    const { e, start } = pick;
    const title = `<b>${escapeHTML(e.title)}</b>`;
    if (start.getTime() <= now) return `${title} now`;
    const word = dayWord(start);
    const diff = start.getTime() - now;
    if (!word && diff < 12 * 3600000) return `${title} ${untilText(diff)}`;
    return `${word ? escapeHTML(word) + " " : ""}${escapeHTML(fmtShortTime(start))} ${title}`;
  }
  function nextCountdownChip() {
    const today = new Date(todayISO() + "T00:00:00Z").getTime();
    const items = (cfg("countdowns", []) || []).map((c) => ({ ...c, days: Math.round((new Date(c.date + "T00:00:00Z").getTime() - today) / 86400000) })).filter((c) => c.days >= 0).sort((a, b) => a.days - b.days);
    if (!items.length) return "";
    const c = items[0];
    const name = `${c.icon ? c.icon + " " : ""}<b>${escapeHTML(c.title)}</b>`;
    return c.days === 0 ? `${name} today!` : `${name} in ${c.days} d`;
  }
  function nextGameChip(now) {
    const teams = sportsState.teams || [];
    const live = teams.find((t) => t.live);
    if (live) {
      const g = live.live, score = g.score_us == null || g.score_them == null ? "" : ` ${g.score_us}–${g.score_them}`;
      return `<span class="live">LIVE</span> <b>${escapeHTML(live.short || live.name)}</b>${escapeHTML(score)}`;
    }
    const upcoming = teams.filter((t) => t.next && t.next.date).map((t) => ({ t, when: new Date(t.next.date).getTime() })).filter((x) => x.when > now - 3 * 3600000).sort((a, b) => a.when - b.when);
    if (!upcoming.length) return "";
    const { t, when } = upcoming[0];
    if (when - now > 7 * 86400000) return "";
    const who = `<b>${escapeHTML(t.short || t.name)}</b> ${t.next.home ? "vs" : "at"} ${escapeHTML(t.next.opp_abbr || t.next.opponent)}`;
    if (t.next.time_tbd) return `${who} ${escapeHTML(dayWord(new Date(when)) || "today")}`;
    const diff = when - now;
    if (diff <= 0) return `${who} starting`;
    if (diff < 12 * 3600000) return `${who} ${untilText(diff)}`;
    return `${who} ${escapeHTML(dayWord(new Date(when)) || "today")} ${escapeHTML(fmtShortTime(new Date(when)))}`;
  }
  let nextDrawnMinute = -1;
  const nextCycle = { chips: [], index: 0, timer: null, clear: null };  // when the items don't all fit, they take turns
  const nextLayers = (el) => ({ on: el.querySelector(".layer.active"), off: el.querySelector(".layer:not(.active)") });
  function fitLayer(layer, html) {  // write an item into a layer; let it run onto a second line when one won't do
    layer.classList.remove("wrap");
    layer.innerHTML = html;
    if (layer.scrollWidth > layer.clientWidth + 1) layer.classList.add("wrap");
  }
  function renderNext(force = true) {
    const el = $("clock-next");
    if (!el) return;
    const now = Date.now();
    const minute = Math.floor(now / 60000);
    if (!force && minute === nextDrawnMinute) return;
    nextDrawnMinute = minute;
    const cdBox = $("countdowns");
    const countdownShown = cdBox && !cdBox.classList.contains("hidden");  // already on the right: don't repeat it
    const chips = [nextGameChip(now), nextEventChip(now), countdownShown ? "" : nextCountdownChip()].filter(Boolean);
    nextCycle.chips = chips;
    el.classList.toggle("blank", chips.length === 0);  // keeps its space, so the clock never moves
    const { on, off } = nextLayers(el);
    on.classList.remove("wrap");
    on.innerHTML = chips.join('<span class="sep">·</span>');
    const fits = on.scrollWidth <= on.clientWidth + 1;
    if (fits || chips.length < 2) {
      clearTimeout(nextCycle.timer); nextCycle.timer = null;
      if (!fits) on.classList.add("wrap");  // one long item: two lines
      off.innerHTML = "";
      return;
    }
    if (nextCycle.index >= chips.length) nextCycle.index = 0;
    fitLayer(on, chips[nextCycle.index]);
    if (!nextCycle.timer) nextCycle.timer = setTimeout(stepNext, 6000);
  }
  function stepNext() {  // crossfade: the next item appears while the current one dissolves, never a blank moment
    const el = $("clock-next");
    nextCycle.timer = null;
    if (nextCycle.chips.length < 2) return;
    nextCycle.index = (nextCycle.index + 1) % nextCycle.chips.length;
    const { on, off } = nextLayers(el);
    fitLayer(off, nextCycle.chips[nextCycle.index]);
    off.classList.add("active"); on.classList.remove("active");
    clearTimeout(nextCycle.clear);
    nextCycle.clear = setTimeout(() => { on.innerHTML = ""; }, 1000);
    nextCycle.timer = setTimeout(stepNext, 6000);
  }
  async function pollHealth() {
    const dot = $("health-dot");
    try {
      const h = await getJSON("/api/health");
      const problems = [];
      let level = "good";
      for (const [name, s] of Object.entries(h.sources || {})) {
        if (!s.ok) { level = "bad"; problems.push(`${name}: ${s.error || "no data yet"}`); }
        else if (s.stale || s.error) { if (level === "good") level = "warn"; problems.push(`${name}: ${s.stale ? "updated " + ago(s.age_seconds) : s.error}`); }
      }
      dot.className = "health-dot " + level;
      dot.title = problems.length ? problems.join("\n") : "All feeds are fresh";
    } catch (err) {
      dot.className = "health-dot bad";
      dot.title = "Can't reach the dashboard server";
    }
  }
  function startHealth() { pollHealth(); setInterval(pollHealth, 60000); }

  // ---------- clock, countdowns, schedule --------------------------------------------------
  let lastDay = "";
  const CLOCK_STYLES = ["classic", "neon", "led", "hud", "rings"];
  function clockStyle() { const s = cfg("clock.style", "led"); return CLOCK_STYLES.includes(s) ? s : "led"; }
  function applyClockStyle() {
    const style = clockStyle();
    for (const s of CLOCK_STYLES) document.body.classList.toggle("clock-" + s, s === style);
    $("clock-label").textContent = `Local time · ${cfg("location.name", "")}`.replace(/ · $/, "");
  }
  function drawClockExtras(now, hour, minute, style) {
    const sec = now.getSeconds();
    if (style === "hud") { $("clock-bar").style.width = `${(sec / 60) * 100}%`; $("clock-seconds").textContent = ":" + String(sec).padStart(2, "0"); }
    if (style === "rings") {
      const h = hour12() ? hour % 12 : hour;
      const set = (id, len, frac) => { $(id).style.strokeDashoffset = (len * (1 - Math.max(0, Math.min(1, frac)))).toFixed(1); };
      set("ring-hour", 276.5, (h + minute / 60) / (hour12() ? 12 : 24)); set("ring-minute", 213.6, (minute + sec / 60) / 60); set("ring-second", 150.8, sec / 60);
      $("ring-seconds").textContent = ":" + String(sec).padStart(2, "0");
    }
  }
  function startClock() {
    function draw() {
      const now = new Date();
      const style = clockStyle();
      const get = fmtParts(now, { hour: "numeric", minute: "2-digit" });
      const hourText = get("hour");
      $("clock-time").textContent = `${hourText}:${get("minute")}`;
      $("clock-ampm").textContent = get("dayPeriod") || "";
      $("clock-ghost").textContent = hourText.length > 1 ? "88:88" : "8:88";
      $("clock-time").parentElement.classList.toggle("wide", hourText.length > 1);  // five glyphs need smaller digits
      const dateOpts = style === "led" || style === "rings" ? { weekday: "short", day: "numeric", month: "short" } : { weekday: "long", month: "long", day: "numeric" };
      let dateText = new Intl.DateTimeFormat("en-US", { ...dateOpts, timeZone: tz() }).format(now);
      if (style === "led") dateText = dateText.replace(/,/g, "").toUpperCase();  // DSEG14 has no lowercase or commas
      $("clock-date").textContent = dateText;
      drawClockExtras(now, Number(get("hour")) || 0, Number(get("minute")) || 0, style);
      const day = todayISO();
      if (day !== lastDay) { lastDay = day; renderCountdowns(); }
      renderNext(false);
      if (now.getSeconds() === 0) refreshKickoff();
      applySchedule();
      checkDailyReload(now);
    }
    draw();
    setInterval(draw, 1000);
  }

  function renderCountdowns() {
    const box = $("countdowns");
    const list = cfg("countdowns", []);
    const today = new Date(todayISO() + "T00:00:00Z").getTime();
    const items = list
      .map((c) => ({ ...c, days: Math.round((new Date(c.date + "T00:00:00Z").getTime() - today) / 86400000) }))
      .filter((c) => c.days >= 0)
      .sort((a, b) => a.days - b.days);  // soonest first; the box scrolls when there are more than fit
    box.classList.toggle("hidden", items.length === 0);
    box.innerHTML = items.map((c) => {
      const n = c.days === 0 ? '<span class="n today">Today!</span>' : `<span class="n${c.days > 999 ? " big" : ""}">${c.days}</span>`;
      const sub = c.days === 0 ? "" : c.days === 1 ? "day to go" : "days until";
      return `<div class="cd">${n}<span class="t">${escapeHTML(c.icon ? c.icon + " " : "")}${escapeHTML(c.title)}<small>${sub}</small></span></div>`;
    }).join("");
    if (items.length) autoScroll(box);
  }

  let reloadArmed = true;
  function checkDailyReload(now) {
    const at = cfg("reload_at", "03:30");
    const hm = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: tz() }).format(now);
    const upHours = (Date.now() - state.startedAt) / 3.6e6;
    if ((hm === at && reloadArmed && upHours > 0.1) || upHours > 26) {
      reloadArmed = false;
      safeReload();
    }
    if (hm !== at) reloadArmed = true;
  }

  /** Dim in the evening and go black during screen-off hours (visual fallback if HDMI control fails). */
  function minutesOf(hm) { const m = /^(\d{1,2}):(\d{2})$/.exec(hm || ""); return m ? Number(m[1]) * 60 + Number(m[2]) : null; }
  function inWindow(nowMin, fromMin, toMin) {
    if (fromMin == null || toMin == null) return false;
    return fromMin < toMin ? nowMin >= fromMin && nowMin < toMin : nowMin >= fromMin || nowMin < toMin;
  }
  function applySchedule() {
    const d = cfg("display", {});
    const hm = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: tz() }).format(new Date());
    const nowMin = minutesOf(hm);
    const off = inWindow(nowMin, minutesOf(d.screen_off), minutesOf(d.screen_on));
    const dim = !off && inWindow(nowMin, minutesOf(d.dim_from), minutesOf(d.screen_on || "06:00"));
    const night = !off && d.night_mode !== false && inWindow(nowMin, minutesOf(d.night_from || "22:00"), minutesOf(d.night_to || "06:00"));
    const overlay = $("dim-overlay");
    const level = Math.max(dim ? Math.min(0.9, Number(d.dim_level) || 0.5) : 0, night ? 0.45 : 0);
    overlay.style.opacity = off ? "1" : level ? String(level) : "0";
    document.body.classList.toggle("screen-off", off);
    document.body.classList.toggle("night", night);
  }

  // ---------- alerts -------------------------------------------------------------------------
  function renderAlerts(d) {
    state.alerts = d;  // drawn again every minute, so a warning leaves the screen when it ends even if the server can't be reached
    const banner = $("alert-banner");
    const live = (a) => !!a && !(a.ends && new Date(a.ends).getTime() < Date.now());
    const listed = d.alerts || [];
    const top = live(d.top) ? d.top : listed.find(live) || null;
    d = { ...d, top, takeover: live(d.takeover) ? d.takeover : listed.find((a) => live(a) && a.takeover) || null, count: Math.max(0, (d.count || 0) - listed.filter((a) => !live(a)).length) };
    document.body.classList.toggle("alert-extreme", !!top && top.severity === "Extreme");
    document.body.classList.toggle("has-alert", !!top);  // the pages leave room under the banner
    if (!top) { banner.classList.add("hidden"); hideTakeover(); return; }
    banner.className = "alert sev-" + (top.severity || "unknown").toLowerCase();
    $("alert-event").textContent = top.event + (d.count > 1 ? ` +${d.count - 1}` : "");
    $("alert-text").textContent = (top.headline || top.description || "").replace(/\s+by NWS.*$/i, "");
    $("alert-until").textContent = top.ends ? untilWords(top.ends) : "";
    if (d.takeover) maybeTakeover(d.takeover); else hideTakeover();
  }

  // ---------- alert takeover -----------------------------------------------------------------
  const takeover = { key: null, ends: null, timer: null, shown: false, dismissed: new Set(), map: null, layers: new Map(), template: "" };
  function takeoverKey(a) { return `${a.event}|${a.area}|${(a.ends || "").slice(0, 13)}`; }
  // Which warnings this screen has already shown or put away, kept through page reloads (the nightly
  // one, a settings save) so the same warning does not take over the screen and chime all over again.
  const TAKEOVER_STORE = "watcher.takeovers";
  function takeoverMemory() {
    try {
      const saved = JSON.parse(localStorage.getItem(TAKEOVER_STORE) || "{}");
      return Object.fromEntries(Object.entries(saved && typeof saved === "object" ? saved : {}).filter(([, v]) => v && v.until > Date.now()));
    } catch (err) { return {}; }
  }
  function rememberTakeover(key, ends, dismissed) {
    if (dismissed) takeover.dismissed.add(key);
    try {
      const all = takeoverMemory();
      const until = ends && !isNaN(new Date(ends)) ? new Date(ends).getTime() + 3600000 : Date.now() + 3 * 86400000;
      all[key] = { until, dismissed: dismissed || !!(all[key] && all[key].dismissed) };
      localStorage.setItem(TAKEOVER_STORE, JSON.stringify(all));
    } catch (err) { /* no storage: remembered until the next reload only */ }
  }
  function maybeTakeover(a) {
    if (!cfg("takeover.takeover", true)) return;
    const key = takeoverKey(a);
    if (takeover.dismissed.has(key) || (takeoverMemory()[key] || {}).dismissed) return;
    if (takeover.shown && takeover.key === key) return;
    showTakeover(a, key);
  }
  function showTakeover(a, key) {
    const seenBefore = !!takeoverMemory()[key];  // shown before this reload: put it back, but quietly
    takeover.key = key; takeover.ends = a.ends || null; takeover.shown = true;
    rememberTakeover(key, takeover.ends, false);
    const box = $("takeover");
    box.className = "takeover sev-" + (a.severity || "severe").toLowerCase();
    $("takeover-event").textContent = a.event;
    $("takeover-until").textContent = a.ends ? untilWords(a.ends) + (a.sender ? " · " + a.sender : "") : a.sender || "";
    $("takeover-headline").textContent = (a.headline || "").replace(/\s+by NWS.*$/i, "");
    $("takeover-desc").textContent = (a.description || "").replace(/\s+/g, " ");
    $("takeover-instr").textContent = a.instruction || "";
    $("takeover-instr").classList.toggle("hidden", !a.instruction);
    $("takeover-area").textContent = a.area || "";
    box.classList.remove("hidden");
    chronPause(true);
    setupTakeoverMap();
    clearTimeout(takeover.timer);
    const minutes = Number(cfg("takeover.takeover_minutes", 10)) || 10;
    takeover.timer = setTimeout(() => dismissTakeover(false), minutes * 60000);
    if (cfg("takeover.takeover_sound", true) && !seenBefore) chime();
  }
  function hideTakeover() {
    if (!takeover.shown) return;
    takeover.shown = false;
    $("takeover").classList.add("hidden");
    clearTimeout(takeover.timer);
    chronPause(false);
  }
  function dismissTakeover(byUser) {
    if (takeover.key) rememberTakeover(takeover.key, takeover.ends, true);  // don't re-show the same alert
    hideTakeover();
  }
  function setupTakeoverMap() {
    if (!window.L || !radar.map) return;
    const center = radar.map.getCenter();
    if (!takeover.map) {
      takeover.map = L.map("takeover-map", { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false, touchZoom: false, fadeAnimation: false }).setView(center, Math.min(11, radar.map.getZoom() + 1));
      L.tileLayer(radar.baseTemplate, { subdomains: "abcd", maxZoom: 14 }).addTo(takeover.map);
      takeover.map.createPane("labels").style.zIndex = 450;
      if (radar.labelsTemplate) L.tileLayer(radar.labelsTemplate, { pane: "labels", maxZoom: 14 }).addTo(takeover.map);
      L.marker(center, { icon: L.divIcon({ className: "radar-here", iconSize: [14, 14] }), interactive: false }).addTo(takeover.map);
    }
    syncTakeoverLayers();
    setTimeout(() => takeover.map.invalidateSize(), 300);
  }
  function syncTakeoverLayers() {
    if (!takeover.map) return;
    const wanted = new Set(radar.order.map((f) => f.path));
    for (const [path, layer] of takeover.layers) if (!wanted.has(path) || takeover.template !== radar.template) { takeover.map.removeLayer(layer); takeover.layers.delete(path); }
    takeover.template = radar.template;
    for (const f of radar.order) if (!takeover.layers.has(f.path)) {
      const layer = radarLayer(f);
      layer.addTo(takeover.map); takeover.layers.set(f.path, layer);
    }
  }
  function chime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.35, 0.7].forEach((t) => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.type = "sine"; o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
        g.gain.setValueAtTime(0.0001, ctx.currentTime + t); g.gain.exponentialRampToValueAtTime(0.3, ctx.currentTime + t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + t + 0.3);
        o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.32);
      });
    } catch (e) { /* no audio device */ }
  }

  // ---------- scoreboard: every game today in a league, key G --------------------------------
  const scores = { open: false, league: "", leagues: [], timer: null };
  function gameCard(g) {
    const side = (t, opp) => {
      const won = g.state === "post" && t.winner; const lost = g.state === "post" && !t.winner && opp.winner;
      return `<div class="team${won ? " winner" : ""}${lost ? " lost" : ""}">${t.logo ? `<img src="${escapeHTML(t.logo)}" alt="" loading="lazy">` : ""}${t.rank ? `<span class="rank">${t.rank}</span>` : ""}<span class="nm">${escapeHTML(t.name)}</span><span class="rec">${escapeHTML(t.record)}</span>${g.state === "in" && g.situation && g.situation.possession === t.id ? '<span class="poss">●</span>' : ""}</div><div class="sc${won ? " winner" : ""}">${g.state === "pre" ? "" : (t.score ?? "")}</div>`;
    };
    const when = escapeHTML(cardWhen(g));
    const extra = g.state === "in" && g.situation && g.situation.down ? ` · ${escapeHTML(g.situation.down)}` : g.state === "pre" && g.odds ? ` · ${escapeHTML(g.odds)}` : "";
    return `<div class="game ${g.state === "in" ? "live" : ""}${g.mine ? " mine" : ""}">${side(g.away, g.home)}${side(g.home, g.away)}<div class="status"><span class="when">${when}${extra}</span><span class="tv">${escapeHTML(g.tv || "")}</span></div></div>`;
  }
  /** The status line of a game card. A game with no start time yet says so, never "12:00 AM". */
  function cardWhen(g) {
    if (g.state !== "pre") return g.detail || "";
    const dayOnly = /T00:00:00$/.test(g.date || "");  // high-school games come with a day and no time
    if (!dayOnly && !g.time_tbd) return fmtGameTime(g.date);
    const iso = dayOnly ? g.date.slice(0, 10) : isoDay(new Date(g.date));
    const day = iso === todayISO() ? "" : new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: "UTC" }).format(new Date(iso + "T12:00:00Z"));
    return [day, dayOnly && g.detail ? g.detail : "Time not set yet"].filter(Boolean).join(" · ");
  }
  function fmtGameTime(iso) {
    if (!iso) return "";
    const d = new Date(iso); const today = new Date();
    const sameDay = d.toLocaleDateString("en-US", { timeZone: tz() }) === today.toLocaleDateString("en-US", { timeZone: tz() });
    const t = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: tz() }).format(d);
    return sameDay ? t : `${new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: tz() }).format(d)} ${t}`;
  }
  const SCORES_OVERLAY = { grid: "scores-grid", meta: "scores-meta", leagues: "scores-leagues" };
  const SCORES_PAGE = { grid: "page-scores-grid", meta: "page-scores-meta", leagues: "page-scores-leagues" };
  async function scoresLoad(ctx = SCORES_OVERLAY) {
    if (!scores.leagues.length) {
      try { scores.leagues = (await getJSON("/api/scores/leagues")).leagues; } catch (e) { $(ctx.grid).innerHTML = '<div class="scores-empty">Could not load the league list.</div>'; return; }
      if (!scores.league) scores.league = "all";
    }
    const chips = [{ key: "all", label: "All" }, ...scores.leagues];
    $(ctx.leagues).replaceChildren(...chips.map((l) => { const b = document.createElement("button"); b.type = "button"; b.textContent = l.label; b.classList.toggle("active", l.key === scores.league); b.addEventListener("click", () => { scores.league = l.key; scoresLoad(ctx); }); return b; }));
    try {
      const d = await getJSON(`/api/scores?league=${encodeURIComponent(scores.league)}`);
      const grid = $(ctx.grid);
      let html = "";
      if (scores.league === "all") {
        // one block per league, your teams' games pulled up to the top
        const mine = d.games.filter((g) => g.mine);
        if (mine.length) html += `<h3 class="scores-section">Your teams</h3>` + mine.map(gameCard).join("");
        for (const sec of d.sections || []) {
          const gs = d.games.filter((g) => g.league === sec.key && !g.mine);
          if (!gs.length) continue;
          html += `<h3 class="scores-section">${escapeHTML(sec.label)}${sec.live ? ` <span class="live-n">${sec.live} live</span>` : ""}</h3>` + gs.map(gameCard).join("");
        }
        if (!html) html = '<div class="scores-empty">No games today in any league.</div>';
        if (d.errors && d.errors.length) html += `<div class="scores-empty small">${escapeHTML(d.errors.join(" · "))}</div>`;
      } else {
        html = d.games.length ? d.games.map(gameCard).join("") : `<div class="scores-empty">${escapeHTML(d.note || "No games today.")}</div>`;
      }
      grid.innerHTML = html;
      $(ctx.meta).textContent = [d.week ? `Week ${d.week}` : "", d.live ? `${d.live} live` : "", `${d.games.length} games`, d.note && d.games.length ? d.note : ""].filter(Boolean).join(" · ");
      autoScroll(grid, { pauseMs: 9000 });
    } catch (err) { $(ctx.grid).innerHTML = `<div class="scores-empty">${escapeHTML(err.message)}</div>`; }
  }
  function scoresToggle() {
    scores.open = !scores.open;
    $("scores-full").classList.toggle("hidden", !scores.open);
    if (scores.open) { chronPause(true); scoresLoad(); scores.timer = setInterval(scoresLoad, 30000); }
    else { chronPause(false); clearInterval(scores.timer); }
  }
  function scoresStep(dir) {
    const keys = ["all", ...scores.leagues.map((l) => l.key)];
    const i = keys.indexOf(scores.league);
    if (i < 0) return;
    scores.league = keys[(i + dir + keys.length) % keys.length];
    scoresLoad();
  }
  function startScores() {
    $("scores-btn").addEventListener("click", scoresToggle);
    $("scores-close").addEventListener("click", scoresToggle);
  }

  // ---------- music panel: play Spotify on this computer's speaker -------------------------
  const music = { open: false, tab: "playlists", lib: null, shuffle: false, volume: null, timer: null };
  async function musicApi(path, body) {
    const resp = await fetch(path, body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (resp.status === 401) throw new Error("PIN_REQUIRED");
    let data = null; try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) throw new Error((data && (data.detail || data.message)) || `HTTP ${resp.status}`);
    return data;
  }
  function musicMsg(text, bad) { const el = $("music-msg"); el.textContent = text || ""; el.classList.toggle("bad", !!bad); }
  function musicError(err) {
    if (err.message === "PIN_REQUIRED") musicMsg("A PIN is set: open Settings on this screen once (S key) and enter it, then try again.", true);
    else musicMsg(err.message, true);
  }
  async function musicToggle() {
    music.open = !music.open;
    $("music-full").classList.toggle("hidden", !music.open);
    if (music.open) { chronPause(true); musicRefreshNow(); if (!music.lib) musicLoad(); else musicDraw(); const first = $("music-grid").querySelector("button"); if (first) first.focus(); }
    else chronPause(false);
  }
  async function musicLoad() {
    musicMsg("");
    $("music-grid").innerHTML = '<div class="muted">Loading your playlists…</div>';
    try {
      music.lib = await musicApi("/api/music/library");
      if (music.lib.device && music.lib.device.volume != null) { music.volume = music.lib.device.volume; $("mf-vol").textContent = music.volume + "%"; }
      if (!music.lib.paired) musicMsg(`The "${music.lib.device_name}" player isn't paired yet: open Spotify on a phone, tap the speaker icon and choose it once.`);
      musicDraw();
    } catch (err) { $("music-grid").innerHTML = ""; musicError(err); }
  }
  function musicDraw() {
    const lib = music.lib || {};
    document.querySelectorAll(".music-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.mtab === music.tab));
    const grid = $("music-grid");
    let items = [];
    if (music.tab === "playlists") items = lib.playlists || [];
    else if (music.tab === "albums") items = lib.albums || [];
    else items = [{ uri: "liked", name: "Liked Songs", by: "your saved songs", art: null, icon: "♥" }];
    grid.replaceChildren(...items.map((it) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "music-tile"; b.dataset.uri = it.uri;
      b.innerHTML = `${it.art ? `<img src="${escapeHTML(it.art)}" alt="" loading="lazy">` : `<div class="cover">${escapeHTML(it.icon || "♪")}</div>`}<div class="name">${escapeHTML(it.name)}</div><div class="by">${escapeHTML(it.by || "")}</div>`;
      b.addEventListener("click", () => musicPlay(it));
      return b;
    }));
    if (!items.length) grid.innerHTML = '<div class="muted">Nothing here yet.</div>';
  }
  async function musicPlay(it) {
    musicMsg(`Starting ${it.name}…`);
    try {
      await musicApi("/api/music/play", it.uri === "liked" ? { liked: true } : { uri: it.uri });
      musicMsg(`Playing ${it.name} on the TV.`);
      setTimeout(musicRefreshNow, 1500);
    } catch (err) { musicError(err); }
  }
  async function musicAction(action) {
    try {
      if (action === "toggle") { await musicApi(np.playing ? "/api/music/pause" : "/api/music/play", {}); }
      else if (action === "vol-up" || action === "vol-down") {
        const cur = music.volume == null ? 50 : music.volume;
        music.volume = Math.max(0, Math.min(100, cur + (action === "vol-up" ? 10 : -10)));
        $("mf-vol").textContent = music.volume + "%";
        await musicApi("/api/music/volume", { pct: music.volume });
        return;
      } else if (action === "shuffle") { music.shuffle = !music.shuffle; $("mf-shuffle").classList.toggle("on", music.shuffle); await musicApi("/api/music/shuffle", { on: music.shuffle }); return; }
      else await musicApi(`/api/music/${action}`, {});
      musicMsg("");
      setTimeout(musicRefreshNow, 1200);
    } catch (err) { musicError(err); }
  }
  async function musicRefreshNow() {
    // Mirror the now-playing source into the panel's top bar.
    try {
      const env = await getJSON("/api/nowplaying");
      const d = (env && env.data) || {};
      $("mf-title").textContent = d.playing ? d.title : "Nothing playing";
      $("mf-artist").textContent = d.playing ? [d.artist, d.device ? "on " + d.device : ""].filter(Boolean).join(" · ") : "Pick a playlist below";
      $("mf-toggle").innerHTML = d.playing ? "&#10074;&#10074;" : "&#9654;";
      const art = $("mf-art"); art.classList.toggle("hidden", !d.art_url); if (d.art_url && art.src !== d.art_url) art.src = d.art_url;
      if (music.lib && music.lib.device && music.lib.device.volume != null && music.volume == null) { music.volume = music.lib.device.volume; $("mf-vol").textContent = music.volume + "%"; }
    } catch (e) { /* panel still usable */ }
  }
  function startMusic() {
    if (cfg("now_playing.provider", "off") !== "spotify") return;
    $("music-btn").classList.remove("hidden");
    $("music-btn").addEventListener("click", musicToggle);
    $("music-close").addEventListener("click", musicToggle);
    document.querySelectorAll(".music-tabs button").forEach((b) => b.addEventListener("click", () => { music.tab = b.dataset.mtab; musicDraw(); }));
    document.querySelectorAll("[data-music]").forEach((b) => b.addEventListener("click", () => musicAction(b.dataset.music)));
    $("music-grid").addEventListener("keydown", (e) => {  // arrow keys walk the tiles; Enter plays
      const tiles = [...$("music-grid").querySelectorAll("button")]; const i = tiles.indexOf(document.activeElement); if (i < 0) return;
      const cols = Math.max(1, Math.floor($("music-grid").clientWidth / tiles[0].offsetWidth));
      const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
      if (step) { e.preventDefault(); const t = tiles[Math.max(0, Math.min(tiles.length - 1, i + step))]; t.focus(); t.scrollIntoView({ block: "nearest" }); }
    });
    music.timer = setInterval(() => { if (music.open) musicRefreshNow(); }, 10000);
  }

  // ---------- ChronAlert embed ---------------------------------------------------------------
  const chron = { url: "", mode: "off", timer: null, showing: false, paused: false, full: false };
  function chronUrl() { return cfg("chronalert.url", "") || `http://${location.hostname}:8420/`; }
  function chronPause(on) { chron.paused = on; if (on && chron.showing) chronShowPhotos(); }
  let noticeTimer = null;
  function notice(msg, ms = 7000) {
    const el = $("notice");
    el.textContent = msg; el.classList.remove("hidden");
    clearTimeout(noticeTimer); noticeTimer = setTimeout(() => el.classList.add("hidden"), ms);
  }
  async function chronCheck() {
    // Ask the server whether ChronAlert answers (and on which port), so we never show a browser error page.
    try { const r = await fetch("/api/chronalert/status", { cache: "no-store" }); const d = await r.json(); return { reachable: d.reachable === true, url: d.url || chronUrl() }; }
    catch (e) { return { reachable: true, url: chronUrl() }; }  // can't tell: try anyway
  }
  const CHRON_DOWN = "ChronAlert isn't running on the dashboard computer. On the phone's settings page, under ChronAlert, press \"Start ChronAlert with the dashboard\" (or open ChronAlert from the app menu).";
  async function chronShowMap() {
    if (chron.paused || document.body.classList.contains("screen-off")) { chron.timer = setTimeout(chronShowMap, 30000); return; }
    const st = await chronCheck();
    if (!st.reachable) { chron.timer = setTimeout(chronShowMap, 60000); return; }
    const f = $("chron-frame");
    if (!f.src || f.src !== st.url) f.src = st.url;
    f.classList.remove("hidden"); requestAnimationFrame(() => f.classList.add("visible"));
    chron.showing = true;
    chron.timer = setTimeout(chronShowPhotos, (Number(cfg("chronalert.show_seconds", 90)) || 90) * 1000);
  }
  function chronShowPhotos() {
    const f = $("chron-frame");
    f.classList.remove("visible"); setTimeout(() => { if (!chron.showing) f.classList.add("hidden"); }, 1100);
    chron.showing = false;
    clearTimeout(chron.timer);
    chron.timer = setTimeout(chronShowMap, (Number(cfg("chronalert.photo_seconds", 180)) || 180) * 1000);
  }
  async function chronToggleFull() {
    const box = $("chron-full");
    if (chron.full) { chron.full = false; box.classList.add("hidden"); $("chron-full-frame").src = "about:blank"; return; }
    const st = await chronCheck();
    if (!st.reachable) { notice(CHRON_DOWN); return; }
    if (cfg("chronalert.open_mode", "iframe") === "window") { window.open(st.url, "chronalert"); return; }
    chron.full = true;
    $("chron-full-frame").src = st.url; box.classList.remove("hidden");
  }
  function startChron() {
    chron.mode = cfg("chronalert.mode", "off");
    if (chron.mode === "off") return;
    $("chron-btn").classList.remove("hidden");
    $("chron-btn").addEventListener("click", chronToggleFull);
    $("chron-close").addEventListener("click", chronToggleFull);
    if (chron.mode === "rotate") chron.timer = setTimeout(chronShowMap, (Number(cfg("chronalert.photo_seconds", 180)) || 180) * 1000);
  }

  // ---------- God's Eye View globe (key V) ---------------------------------------------------
  // The app is served through the dashboard under globe.localhost (see app/globe.py), so it can be
  // framed with our own Close button. That name only means "this computer" inside a browser, so the
  // button works on the TV itself, not on a phone that opened this page.
  const globe = { open: false };
  const GLOBE_DOWN = "God's Eye View isn't running on the dashboard computer. On the phone's settings page, under God's Eye View globe, press Install (first time) or \"Start the globe with the dashboard\".";
  function globeOnThisComputer() { return ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname); }
  async function globeToggle() {
    const box = $("globe-full");
    if (globe.open) { globe.open = false; box.classList.add("hidden"); $("globe-full-frame").src = "about:blank"; chronPause(false); return; }
    if (!globeOnThisComputer()) { notice("The globe shows on the TV itself; open it there with the ☰ menu or the V key."); return; }
    let st = { reachable: true };
    try { st = await (await fetch("/api/globe/status", { cache: "no-store" })).json(); } catch (e) { /* can't tell: try anyway */ }
    if (!st.reachable) { notice(GLOBE_DOWN, 12000); return; }
    globe.open = true; chronPause(true);
    $("globe-full-frame").src = `http://globe.localhost:${location.port || 80}/`;
    box.classList.remove("hidden");
  }
  function startGlobe() {
    if (!cfg("globe.enabled", false)) return;
    $("globe-btn").classList.remove("hidden");
    $("globe-btn").addEventListener("click", globeToggle);
    $("globe-close").addEventListener("click", globeToggle);
  }

  // ---------- weather ------------------------------------------------------------------------
  /** The sun's place in the day on a half-circle (progress 0 = rise, 1 = set); at night the moon runs along the dim arc. */
  function drawSunArc(sun) {
    const svg = $("sun-arc");
    if (!sun || !sun.sunrise) { svg.classList.add("hidden"); return; }
    svg.classList.remove("hidden");
    const p = Math.max(0, Math.min(1, Number(sun.progress) || 0));
    const a = Math.PI * (1 - p), cx = 50, cy = 46, r = 42;
    const x = cx + r * Math.cos(a), y = cy - r * Math.sin(a);
    svg.classList.toggle("night", sun.is_day === false);
    $("sun-arc-dot").setAttribute("cx", x.toFixed(1)); $("sun-arc-dot").setAttribute("cy", y.toFixed(1));
    // Never more than a half circle, so the large-arc flag stays 0 (1 made the arc bulge out of the box past midday).
    $("sun-arc-lit").setAttribute("d", p > 0.01 ? `M8 46 A42 42 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}` : "");
    $("sun-arc-rise").textContent = fmtLocalClock(sun.sunrise);
    $("sun-arc-set").textContent = fmtLocalClock(sun.sunset);
  }
  function drawRainLine(rain) {
    const el = $("weather-rain");
    if (!rain || !rain.kind) { el.textContent = ""; el.classList.remove("soon"); return; }
    const what = rain.what === "snow" ? "Snow" : "Rain";
    const at = rain.at ? fmtLocalClock(rain.at) : "";
    const text = { starts: `${what} starts around ${at}`, stops: `${what} stops around ${at}`, later: `${what} later, around ${at}`,
      ongoing: `${what} for the next few hours`, dry: "Dry for the next 12 hours" }[rain.kind] || "";
    el.innerHTML = text ? `${window.weatherIcon(rain.kind === "dry" ? "clear" : rain.what === "snow" ? "snow" : "rain", true)}<span>${escapeHTML(text)}</span>` : "";
    el.classList.toggle("soon", !!rain.soon);
  }
  function renderWeather(d) {
    const c = d.current || {};
    $("weather-place").textContent = d.location || "Weather";
    $("weather-icon").innerHTML = window.weatherIcon(c.icon, c.is_day);
    $("weather-temp").textContent = c.temp ?? "--";
    $("weather-unit").textContent = (d.units && d.units.temp) || "°";
    $("weather-label").textContent = c.label || "";
    const wind = c.wind != null ? `Wind ${c.wind} ${d.units.wind}${c.wind_dir ? " " + c.wind_dir : ""}` : "";
    $("weather-detail").innerHTML = [c.feels_like != null ? `Feels like ${c.feels_like}°` : "", c.humidity != null ? `Humidity ${c.humidity}%` : "", wind]
      .filter(Boolean).map(escapeHTML).join("<br>");
    const t = d.today;
    if (t) {
      const sr = fmtLocalClock(t.sunrise);
      const ss = fmtLocalClock(t.sunset);
      $("weather-today").textContent = `Today ${t.hi ?? "--"}° / ${t.lo ?? "--"}° · ${t.label}${t.precip_pct ? ` · ${t.precip_pct}% rain` : ""}`;
    }
    drawSunArc(d.sun || (t && t.sunrise ? { sunrise: t.sunrise, sunset: t.sunset, progress: 0, is_day: true } : null));
    drawRainLine(d.rain);
    const chips = [];
    if (t && t.uv) chips.push(`<span class="chip">UV ${escapeHTML(Math.round(t.uv.index))} ${escapeHTML(t.uv.label)}</span>`);
    if (d.air) chips.push(`<span class="chip"><i class="dot" style="background:${escapeHTML(d.air.color)}"></i>Air ${escapeHTML(d.air.aqi)} ${escapeHTML(d.air.label)}</span>`);
    if (d.moon) chips.push(`<span class="chip" title="${escapeHTML(d.moon.name)}">${window.moonIcon(d.moon.phase)}${escapeHTML(d.moon.illumination)}%</span>`);
    $("weather-chips").innerHTML = chips.join("");
    $("hourly").innerHTML = (d.hourly || []).map((h) => `
      <li>
        <span class="h">${escapeHTML(fmtLocalClock(h.time, true))}</span>
        <span class="icon">${window.weatherIcon(h.icon, h.is_day)}</span>
        <span class="t">${h.temp ?? "--"}°</span>
        <span class="p">${h.precip_pct >= 20 ? h.precip_pct + "%" : ""}</span>
      </li>`).join("");
    $("hourly").classList.toggle("hidden", !(d.hourly || []).length);
    $("weather-parts").innerHTML = (d.parts || []).map((x) => `
      <div class="wx-part">
        <span class="n">${escapeHTML(x.name)}</span>
        <span class="icon">${window.weatherIcon(x.icon, x.is_day)}</span>
        <span class="t"><small>${x.kind === "hi" ? "High" : "Low"}</small> ${x.temp ?? "--"}°</span>
        <span class="lbl">${escapeHTML(x.label)}</span>
        <span class="p${(x.precip_pct || 0) < 20 ? " dim" : ""}">${x.precip_pct != null ? `${x.precip_pct}% rain` : ""}</span>
      </div>`).join("");
    renderWeatherDetails(d);
    const u = d.units || {};
    const days = (d.daily || []).slice(0, 10);
    $("wx-tab-days").textContent = `${days.length}-Day`;
    // Each day's low-to-high bar sits on one shared scale, so warm and cold days read at a glance.
    const los = days.map((x) => x.lo).filter((v) => v != null), his = days.map((x) => x.hi).filter((v) => v != null);
    const min = Math.min(...los, ...his), max = Math.max(...los, ...his), span = Math.max(1, max - min);
    $("forecast").innerHTML = days.map((day) => {
      const left = day.lo != null ? ((day.lo - min) / span) * 100 : 0;
      const width = day.hi != null && day.lo != null ? Math.max(3, ((day.hi - day.lo) / span) * 100) : 0;
      const amount = day.precip >= 0.01 ? `${day.precip} ${u.precip || ""}` : "";
      const wind = day.wind_max != null ? `${day.wind_max} ${u.wind || ""}${day.wind_dir ? " " + day.wind_dir : ""}` : "";
      return `
      <li>
        <span class="day">${escapeHTML(weekdayShort(day.date))}<span class="dnum">${escapeHTML(String(new Date(day.date + "T12:00:00").getDate()))}</span></span>
        <span class="icon">${window.weatherIcon(day.icon, true)}</span>
        <span class="label">${escapeHTML(day.label)}${day.precip_pct >= 20 ? `<span class="pct">${day.precip_pct}%</span>` : ""}</span>
        <span class="c pct${(day.precip_pct || 0) < 20 ? " dim" : ""}">${day.precip_pct != null ? `${day.precip_pct}%` : ""}</span>
        <span class="c amt">${escapeHTML(amount)}</span>
        <span class="c wind">${escapeHTML(wind)}</span>
        <span class="c range"><span class="lo">${day.lo ?? "--"}°</span><span class="bar"><i style="left:${left.toFixed(1)}%;width:${width.toFixed(1)}%;--span:${(100 / Math.max(width, 1) * 100).toFixed(0)}%;background-position:${width >= 99.9 ? 0 : (left / (100 - width) * 100).toFixed(0)}% 0"></i></span><span class="hi">${day.hi ?? "--"}°</span></span>
        <span class="temps">${day.hi ?? "--"}°<span class="lo">${day.lo ?? "--"}°</span></span>
      </li>`; }).join("");
  }
  // ---------- Weather page: Today, the ten-day forecast and Details take turns, wiping left to right ----------
  const wx = { current: "today", timer: null, leaveTimer: null };
  function wxShow(name, animate = true) {
    const slides = [...document.querySelectorAll("#wx-slides .wx-slide")];
    const next = slides.find((el) => el.dataset.s === name);
    if (!next) return;
    clearTimeout(wx.leaveTimer);
    for (const el of slides) el.classList.remove("leaving", "wipe");
    const prev = slides.find((el) => el.classList.contains("active") && el !== next);
    for (const el of slides) el.classList.toggle("active", el === next);
    if (animate && prev) {
      prev.classList.add("leaving");
      void next.offsetWidth;  // restart the animation
      next.classList.add("wipe");
      wx.leaveTimer = setTimeout(() => { prev.classList.remove("leaving"); next.classList.remove("wipe"); }, 1300);
    }
    wx.current = name;
    document.querySelectorAll("#wx-tabs i").forEach((t) => t.classList.toggle("on", t.dataset.s === name));
  }
  const WX_PANELS = ["today", "days", "details"];
  const WX_SECONDS = 20;
  const wxStep = (dir) => WX_PANELS[(WX_PANELS.indexOf(wx.current) + dir + WX_PANELS.length) % WX_PANELS.length];
  function wxStart() { wxShow("today", false); wxSchedule(); }
  function wxSchedule() { clearInterval(wx.timer); wx.timer = setInterval(() => wxShow(wxStep(1)), WX_SECONDS * 1000); }
  function wxStop() { clearInterval(wx.timer); wx.timer = null; clearTimeout(wx.leaveTimer); wxShow("today", false); }
  // The Weather page's Details panel: every reading behind the headline, one tile each.
  function renderWeatherDetails(d) {
    const c = d.current || {}, t = d.today || {}, u = d.units || {}, days = d.daily || [];
    const imperial = (u.temp || "").includes("F");
    const toF = (v) => (imperial ? v : v * 9 / 5 + 32);
    const tile = (label, value, sub = "", cls = "") => value == null || value === "" ? "" : `<div class="wx-tile${cls ? " " + cls : ""}"><span class="l">${escapeHTML(label)}</span><span class="v">${value}</span>${sub ? `<span class="s">${escapeHTML(sub)}</span>` : ""}</div>`;
    const sm = (x) => `<small>${escapeHTML(x || "")}</small>`;
    // feels like
    let feelsSub = c.temp != null ? `Actual ${c.temp}°` : "";
    if (c.feels_like != null && c.temp != null && c.feels_like <= c.temp - 2) feelsSub = `Wind chill · actual ${c.temp}°`;
    if (c.feels_like != null && c.temp != null && c.feels_like >= c.temp + 2) feelsSub = `Heat index · actual ${c.temp}°`;
    // dew point comfort (US scale, in °F)
    const dewF = c.dew_point != null ? toF(c.dew_point) : null;
    const comfort = dewF == null ? "" : dewF < 50 ? "Dry" : dewF < 56 ? "Comfortable" : dewF < 61 ? "A little humid" : dewF < 66 ? "Sticky" : dewF < 71 ? "Muggy" : "Oppressive";
    // barometer
    const p = c.pressure;
    const pressure = p ? (imperial ? `${(p.hpa * 0.02953).toFixed(2)} ${sm("inHg")}` : `${Math.round(p.hpa)} ${sm("hPa")}`) : null;
    const arrow = p ? ({ rising: "↑", falling: "↓", steady: "→" }[p.trend] || "") : "";
    const trendText = p ? `${p.trend[0].toUpperCase()}${p.trend.slice(1)}${p.change != null ? ` · ${p.change > 0 ? "+" : ""}${p.change} hPa in 3 h` : ""}` : "";
    // visibility in miles for the wording
    const visMi = c.visibility == null ? null : imperial ? c.visibility : c.visibility / 1.609;
    const visText = visMi == null ? "" : visMi >= 10 ? "Clear" : visMi >= 5 ? "Good" : visMi >= 2 ? "Hazy" : visMi >= 0.6 ? "Reduced" : "Fog";
    const cc = c.cloud_cover;
    const skyText = cc == null ? "" : cc < 10 ? "Clear sky" : cc < 30 ? "Mostly clear" : cc < 70 ? "Partly cloudy" : cc < 90 ? "Mostly cloudy" : "Overcast";
    // rain today + snow
    const rainSub = [t.precip_pct != null ? `${t.precip_pct}% chance` : "", t.precip_hours ? `about ${t.precip_hours} h` : "", t.snow > 0 ? `${t.snow} ${u.precip || ""} snow` : ""].filter(Boolean).join(" · ");
    // next rain: today's nowcast first, then the first wet day
    let nextRain = null, nextRainSub = "";
    if (d.rain && ["starts", "later", "ongoing"].includes(d.rain.kind)) {
      nextRain = d.rain.kind === "ongoing" ? "Now" : escapeHTML(fmtLocalClock(d.rain.at));
      nextRainSub = d.rain.kind === "ongoing" ? `${d.rain.what === "snow" ? "Snow" : "Rain"} for the next few hours` : `Today · ${d.rain.what === "snow" ? "snow" : "rain"} starts`;
    } else {
      const wet = days.find((x) => (x.precip_pct || 0) >= 40);
      if (wet) { nextRain = `${escapeHTML(weekdayShort(wet.date))} ${sm(String(new Date(wet.date + "T12:00:00").getDate()))}`; nextRainSub = `${wet.precip_pct}% chance${wet.precip ? ` · ${wet.precip} ${u.precip || ""}` : ""}`; }
      else { nextRain = "None"; nextRainSub = `Dry for ${days.length} days`; }
    }
    // daylight
    const dl = t.daylight_h != null ? `${Math.floor(t.daylight_h)} h ${Math.round((t.daylight_h % 1) * 60)} m` : null;
    const dlc = d.daylight_change_min;
    const dlSub = dlc == null ? "" : dlc === 0 ? "Tomorrow about the same" : `Tomorrow ${Math.abs(dlc)} min ${dlc > 0 ? "longer" : "shorter"}`;
    const sunPct = t.sunshine_h != null && t.daylight_h ? Math.round((t.sunshine_h / t.daylight_h) * 100) : null;
    // moon
    const m = d.moon;
    const fullIn = m && m.next_full_days != null ? Math.round(m.next_full_days) : null;
    const moonSub = m ? `${m.name}${fullIn != null ? (fullIn <= 0 ? " · full tonight" : ` · full in ${fullIn} d`) : ""}` : "";
    // overnight low (tomorrow's minimum) and frost
    const tmr = days[0] || {};
    const frost = tmr.lo != null && toF(tmr.lo) <= 34;
    const tiles = [
      tile("Feels like", c.feels_like != null ? `${c.feels_like}°` : null, feelsSub),
      tile("Humidity", c.humidity != null ? `${c.humidity}%` : null, c.dew_point != null ? `Dew point ${c.dew_point}° · ${comfort}` : ""),
      tile("Wind", c.wind != null ? `${c.wind} ${sm(u.wind)} ${escapeHTML(c.wind_dir || "")}` : null, c.wind_gust != null ? `Gusts ${c.wind_gust} ${u.wind || ""}` : ""),
      tile("Barometer", pressure ? `${pressure} <b class="trend ${escapeHTML(p.trend)}">${arrow}</b>` : null, trendText),
      tile("Visibility", c.visibility != null ? `${c.visibility} ${sm(u.distance)}` : null, visText),
      tile("Cloud cover", cc != null ? `${cc}%` : null, skyText),
      tile("Rain today", t.precip != null ? `${t.precip} ${sm(u.precip)}` : null, rainSub),
      tile("Next rain", nextRain, nextRainSub),
      tile("UV index", t.uv ? `${Math.round(t.uv.index)}` : null, t.uv ? `${t.uv.label}${t.uv.index >= 3 ? " · use sunscreen" : ""}` : ""),
      tile("Air quality", d.air ? `<i class="dot" style="background:${escapeHTML(d.air.color)}"></i>${escapeHTML(d.air.aqi)}` : null, d.air ? `${d.air.label}${d.air.pm2_5 != null ? ` · PM2.5 ${d.air.pm2_5}` : ""}` : ""),
      tile("Sunrise", t.sunrise ? escapeHTML(fmtLocalClock(t.sunrise)) : null, t.sunset ? `Sunset ${fmtLocalClock(t.sunset)}` : ""),
      tile("Daylight", dl, dlSub),
      tile("Sunshine", t.sunshine_h != null ? `${t.sunshine_h} ${sm("h")}` : null, sunPct != null ? `${sunPct}% of daylight` : ""),
      tile("Moon", m ? `${window.moonIcon(m.phase)}${escapeHTML(m.illumination)}%` : null, moonSub),
      tile("Overnight low", tmr.lo != null ? `${tmr.lo}°` : null, frost ? "Frost possible" : tmr.hi != null ? `Tomorrow's high ${tmr.hi}°` : "", frost ? "warn" : ""),
      tile("Peak wind today", t.wind_max != null ? `${t.wind_max} ${sm(u.wind)} ${escapeHTML(t.wind_dir || "")}` : null, t.gust_max != null ? `Gusts to ${t.gust_max} ${u.wind || ""}` : ""),
    ];
    $("weather-details").innerHTML = tiles.join("");
  }

  // ---------- radar --------------------------------------------------------------------------
  const radar = { map: null, base: null, layers: new Map(), order: [], index: 0, timer: null, template: "", tileTemplate: "", wms: null };
  function radarLayer(f, extra = {}) {
    // One animation frame: a plain tile layer (RainViewer, Mesonet) or a WMS layer with a time stamp (NWS).
    const common = { opacity: 0, maxZoom: 14, updateWhenIdle: false, ...extra };
    if (radar.wms) return L.tileLayer.wms(radar.wms.url, { layers: radar.wms.layers, format: "image/png", transparent: true, version: "1.3.0", time: f.path, tileSize: 512, ...common });
    return L.tileLayer(radar.tileTemplate.replace("{path}", f.path), { maxNativeZoom: radar.maxNative || 7, ...common });
  }
  function renderRadar(d) {
    if (!window.L) return;
    if (!radar.map) {
      radar.map = L.map("map", {
        zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false,
        doubleClickZoom: false, boxZoom: false, keyboard: false, touchZoom: false, fadeAnimation: false,
      }).setView(d.center, d.zoom);
      radar.baseTemplate = d.basemap_template; radar.labelsTemplate = d.labels_template || ""; radar.maxNative = d.max_native_zoom || 7;
      radar.base = L.tileLayer(d.basemap_template, { subdomains: "abcd", maxZoom: 14 }).addTo(radar.map);
      radar.map.createPane("labels").style.zIndex = 450;  // city names and borders sit above the radar
      if (d.labels_template) L.tileLayer(d.labels_template, { pane: "labels", maxZoom: 14 }).addTo(radar.map);
      L.marker(d.center, { icon: L.divIcon({ className: "radar-here", iconSize: [14, 14] }), interactive: false }).addTo(radar.map);
      $("radar-attrib").textContent = [d.attribution, d.basemap_attribution].filter(Boolean).join(" · ");
      setTimeout(() => radar.map.invalidateSize(), 300);
      if (takeover.shown && !takeover.map) setupTakeoverMap();  // an alert arrived before the radar did
    }
    const signature = d.wms ? `wms:${d.wms.url}|${d.wms.layers}` : d.tile_template;
    if (radar.template !== signature) {  // provider changed: drop everything
      radar.layers.forEach((l) => radar.map.removeLayer(l));
      radar.layers.clear();
      radar.template = signature;
      radar.wms = d.wms || null;
      radar.maxNative = d.max_native_zoom || 7;
      radar.tileTemplate = d.tile_template || "";
      $("radar-attrib").textContent = [d.attribution, d.basemap_attribution].filter(Boolean).join(" · ");
    }
    const wanted = new Set(d.frames.map((f) => f.path));
    for (const [path, layer] of radar.layers) {
      if (!wanted.has(path)) { radar.map.removeLayer(layer); radar.layers.delete(path); }
    }
    for (const f of d.frames) {
      if (!radar.layers.has(f.path)) {
        const layer = radarLayer(f, { keepBuffer: 2 });
        layer.addTo(radar.map);
        radar.layers.set(f.path, layer);
      }
    }
    radar.order = d.frames.map((f) => ({ path: f.path, time: f.time }));
    radar.index = Math.max(0, radar.order.length - 1);
    if (takeover.map) syncTakeoverLayers();
    if (!radar.timer) startRadarLoop();
  }
  function startRadarLoop() {
    const frameMs = cfg("radar.frame_ms", 600);
    function step() {
      const n = radar.order.length;
      if (!n || document.body.classList.contains("screen-off")) { radar.timer = setTimeout(step, 2000); return; }
      radar.index = (radar.index + 1) % n;
      radar.order.forEach((f, i) => {
        const layer = radar.layers.get(f.path);
        if (layer) layer.setOpacity(i === radar.index ? 0.85 : 0);
        const t = takeover.layers.get(f.path);
        if (t) t.setOpacity(i === radar.index ? 0.85 : 0);
      });
      const f = radar.order[radar.index];
      $("radar-time").textContent = fmtTime(new Date(f.time * 1000));
      if (takeover.shown) $("takeover-time").textContent = $("radar-time").textContent;
      radar.timer = setTimeout(step, radar.index === n - 1 ? frameMs * 4 : frameMs);
    }
    step();
  }

  // ---------- stocks & sports ----------------------------------------------------------------
  function renderStocks(d) {
    $("market-state").textContent = d.market_open ? "· market open" : "· market closed";
    $("quotes").dataset.hasData = "1";
    $("quotes").innerHTML = (d.quotes || []).map((q) => {
      const dir = q.change > 0 ? "up" : q.change < 0 ? "down" : "flat";
      const sign = q.change > 0 ? "+" : "";
      return `<div class="quote ${dir}">
        <div class="sym">${escapeHTML(q.symbol)}</div>
        <div class="name">${escapeHTML(q.name)}</div>
        <div class="price">${q.price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</div>
        <div class="chg">${sign}${q.change_pct.toFixed(2)}%</div>
        <div class="abs">${sign}${q.change.toFixed(2)}</div>
      </div>`;
    }).join("");
    autoScroll($("quotes"));
  }

  function gameWhen(g) {
    if (!g || !g.date) return "";
    const date = new Date(g.date);
    const day = new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: tz() }).format(date);
    return g.time_tbd ? `${day} · TBD` : `${day} · ${fmtShortTime(date)}`;
  }
  const sportsState = { teams: [], index: 0, timer: null };
  function renderSports(d) {
    clearTimeout(sportsState.timer); sportsState.timer = null;
    const teams = d.teams || [];
    const tile = $("sports");
    if (!teams.length) { tile.classList.add("hidden"); return; }
    tile.classList.remove("hidden");
    $("markets-title").textContent = "Markets & Sports";
    const live = teams.findIndex((t) => t.live);
    const wasLive = sportsState.teams[sportsState.index] && sportsState.teams[sportsState.index].live;
    sportsState.teams = teams;
    // Start on the team that is playing right now (unless we were already mid-rotation), but keep rotating:
    // the live team simply gets a longer turn so the score is on screen most of the time.
    sportsState.index = live >= 0 && (sportsState.index === 0 || wasLive) ? live : Math.min(sportsState.index, teams.length - 1);
    drawTeam();
    renderNext();
    if (teams.length > 1) sportsState.timer = setTimeout(stepTeam, teamTurnMs());
  }
  function teamTurnMs() {
    const t = sportsState.teams[sportsState.index];
    const base = Number(cfg("sports.rotate_seconds", 12)) || 12;
    return (t && t.live ? base * 2 : base) * 1000;
  }
  function stepTeam() {
    sportsState.index = (sportsState.index + 1) % sportsState.teams.length;
    drawTeam();
    sportsState.timer = setTimeout(stepTeam, teamTurnMs());
  }
  const START_WORD = { football: "Kickoff", soccer: "Kickoff", basketball: "Tip-off", baseball: "First pitch", hockey: "Puck drop", volleyball: "First serve" };
  /** The value next to the "Kickoff" label: "in 3 h 12 m", "now", "Today 7:30 PM", "Tomorrow 2:30 PM", "Sat 2:30 PM", "Nov 28 · 2:30 PM" */
  function kickoffValue(iso) {
    const when = new Date(iso), now = Date.now(), diff = when.getTime() - now;
    if (diff <= 60000) return diff > -3 * 3600000 ? "now" : "";
    if (diff < 12 * 3600000) return untilText(diff);
    const day = dayWord(when);
    if (!day) return `Today ${fmtShortTime(when)}`;
    if (day === "Tomorrow" || diff < 7 * 86400000) return `${day} ${fmtShortTime(when)}`;
    return `${new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: tz() }).format(when)} · ${fmtShortTime(when)}`;
  }
  function kickoffWord(league) { return START_WORD[(league || "").split("/")[0]] || "Starts"; }
  function refreshKickoff() {  // once a minute, without redrawing the whole tile
    const el = document.querySelector("#sports .kick");
    if (!el) return;
    const text = kickoffValue(el.dataset.when);
    if (text) el.querySelector(".v").textContent = text; else el.remove();
  }
  function drawTeam() {
    const teams = sportsState.teams;
    const t = teams[sportsState.index];
    const tile = $("sports");
    tile.style.setProperty("--team", t.color || "var(--accent)");
    const lines = [];
    if (t.live) {
      const score = t.live.score_us == null || t.live.score_them == null ? "in progress" : `${t.live.score_us}–${t.live.score_them}`;
      lines.push(`<div class="line"><span class="k">Live</span><span class="live">${t.live.home ? "vs" : "at"} ${escapeHTML(t.live.opponent)} · ${score} · ${escapeHTML(t.live.clock || "")}</span></div>`);
    } else if (t.next) {
      lines.push(`<div class="line"><span class="k">Next</span><span>${t.next.home ? "vs" : "at"} ${escapeHTML(t.next.opponent)} · ${escapeHTML(gameWhen(t.next))}${t.next.tv ? " · " + escapeHTML(t.next.tv) : ""}</span></div>`);
    }
    if (!t.live && t.next && t.next.date && !t.next.time_tbd) {
      const v = kickoffValue(t.next.date);
      if (v) lines.push(`<div class="line kick" data-when="${escapeHTML(t.next.date)}"><span class="k">${escapeHTML(kickoffWord(t.league))}</span><span class="v">${escapeHTML(v)}</span></div>`);
    }
    if (t.last) {
      lines.push(`<div class="line"><span class="k">Last</span><span><span class="${t.last.won ? "w" : "l"}">${escapeHTML(t.last.result)}</span> ${t.last.home ? "vs" : "at"} ${escapeHTML(t.last.opponent)}</span></div>`);
    }
    const dots = teams.length > 1 ? `<div class="dots">${teams.map((_, i) => `<i class="${i === sportsState.index ? "on" : ""}"></i>`).join("")}</div>` : "";
    tile.innerHTML = `
      <div class="head">${t.logo ? `<img src="${escapeHTML(t.logo)}" alt="" onerror="this.remove()">` : ""}
        <div><div class="team">${escapeHTML(t.short || t.name)}</div><div class="record">${escapeHTML([t.record, t.standing].filter(Boolean).join(" · "))}</div></div>
      </div>${lines.join("")}${dots}`;
  }

  // ---------- slow auto-scroll for boxes that overflow (calendar, stock tiles) ----------------
  // Waits at the top, glides to the bottom at a steady pace, waits, fades back to the top.
  // A finger or mouse wheel on the box pauses it for a while so a person can read.
  const scrollers = new Map();
  function autoScroll(el, opts = {}) {
    if (scrollers.has(el)) { scrollers.get(el).refresh(); return; }
    const st = { pos: 0, phase: "top", until: 0, holdUntil: 0, last: 0 };
    const pause = opts.pauseMs || 7000;
    const speed = () => (opts.pxPerSec || 0.0095 * window.innerWidth);
    const hold = () => { st.holdUntil = performance.now() + 20000; };
    el.addEventListener("wheel", hold, { passive: true });
    el.addEventListener("touchstart", hold, { passive: true });
    el.addEventListener("pointerdown", hold, { passive: true });
    function refresh() {
      const overflow = el.scrollHeight - el.clientHeight;
      el.classList.toggle("scrolls", overflow > 2);
      if (overflow <= 2) { el.scrollTop = 0; st.pos = 0; st.phase = "top"; }
      st.until = performance.now() + pause;
    }
    function step(now) {
      const overflow = el.scrollHeight - el.clientHeight;
      const dt = Math.min(0.1, (now - st.last) / 1000); st.last = now;
      if (overflow > 2 && now > st.holdUntil && !document.hidden) {
        if (st.phase === "top" || st.phase === "bottom") {
          if (now >= st.until) st.phase = st.phase === "top" ? "down" : "rewind";
        } else if (st.phase === "down") {
          st.pos = Math.min(overflow, st.pos + speed() * dt);
          el.scrollTop = st.pos;
          if (st.pos >= overflow) { st.phase = "bottom"; st.until = now + pause; }
        } else if (st.phase === "rewind") {
          el.classList.add("rewind");
          st.phase = "top"; st.until = now + pause + 350;
          setTimeout(() => { el.scrollTop = 0; st.pos = 0; el.classList.remove("rewind"); }, 300);
        }
      } else if (overflow > 2) {
        st.pos = el.scrollTop;  // follow a person's own scrolling
      }
      el.classList.toggle("at-top", el.scrollTop < 4);
      requestAnimationFrame(step);
    }
    st.last = performance.now(); refresh(); requestAnimationFrame(step);
    scrollers.set(el, { refresh });
  }
  window.addEventListener("resize", () => { scrollers.forEach((s) => s.refresh()); renderNext(); });

  // ---------- calendar -----------------------------------------------------------------------
  /** The saved week as it stands right now. The server writes "Today" and "Tomorrow" when it fetches,
   *  and that copy can be hours or days old (an outage overnight), so the days are named here: days
   *  that have passed are dropped, and so is anything timed that has already ended today. */
  function calendarNow(d) {
    const today = todayISO(), tomorrow = isoPlus(today, 1), now = Date.now();
    const days = (d.days || []).filter((day) => day.date >= today).map((day) => ({
      ...day,
      label: day.date === today ? "Today" : day.date === tomorrow ? "Tomorrow" : new Intl.DateTimeFormat("en-US", { weekday: "long", timeZone: "UTC" }).format(new Date(day.date + "T12:00:00Z")),
      events: (day.events || []).filter((e) => e.all_day || day.date !== today || !e.end || !(new Date(e.end).getTime() < now)),
    }));
    return { ...d, days };
  }
  function renderCalendar(d) {
    // Every day in the window is listed, empty ones included, so the week reads as a week.
    // The box auto-scrolls when it is taller than the panel.
    d = calendarNow(d);
    state.calendar = d;
    renderNext();
    const html = [];
    for (const day of d.days || []) {
      const isToday = day.label === "Today";
      const date = new Date(day.date + "T12:00:00");
      const dateStr = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" }).format(date);
      const rows = day.events.map((e) => {
        const when = e.all_day ? "All day" : fmtShortTime(new Date(e.start));
        return `<div class="event" style="--cal:${escapeHTML(e.color || "transparent")}"><span class="when">${escapeHTML(when)}</span><span class="what">${escapeHTML(e.title)}${e.location ? `<div class="where">${escapeHTML(e.location)}</div>` : ""}</span></div>`;
      });
      html.push(`<div class="day${isToday ? " today" : ""}${day.events.length ? "" : " empty"}"><div class="day-head"><span>${escapeHTML(day.label)}</span><span>${dateStr}</span></div>${rows.join("") || '<div class="none">Nothing scheduled</div>'}</div>`);
    }
    $("agenda").dataset.hasData = "1";
    $("agenda").innerHTML = html.join("") || '<div class="none">Nothing coming up</div>';
    renderMonth(d);
    const cals = d.calendars || [];
    $("cal-legend").innerHTML = cals.length > 1 ? cals.map((c) => `<span><i style="background:${escapeHTML(c.color)}"></i>${escapeHTML(c.name)}${c.ok === false ? " ⚠" : ""}</span>`).join("") : "";
    autoScroll($("agenda"));
  }

  /** The month grid on the Family page: this week and the four after it. Like the list, it is drawn
   *  from a saved copy that can be old, so "today" is worked out here and weeks that have passed are dropped. */
  function fmtTinyTime(date) {  // "9a", "3:30p", or "15:30" on a 24-hour clock: short enough for a grid square
    const get = fmtParts(date, { hour: "numeric", minute: "2-digit" });
    if (!hour12()) return `${get("hour")}:${get("minute")}`;
    return `${get("hour")}${get("minute") === "00" ? "" : ":" + get("minute")}${(get("dayPeriod") || "").slice(0, 1).toLowerCase()}`;
  }
  function renderMonth(d) {
    const el = $("cal-month");
    const m = d && d.month;
    const today = todayISO(), now = Date.now();
    let weeks = [];
    if (m && Array.isArray(m.days)) for (let i = 0; i + 7 <= m.days.length; i += 7) weeks.push(m.days.slice(i, i + 7));
    weeks = weeks.filter((w) => w[6].date >= today);
    const wanted = cfg("calendar.family_view", "month") !== "list";
    document.body.classList.toggle("cal-month", wanted && weeks.length > 0);  // no grid to draw: the list stays
    if (!weeks.length) { el.innerHTML = ""; return; }
    const utc = (iso) => new Date(iso + "T12:00:00Z");
    const part = (iso, opts) => new Intl.DateTimeFormat("en-US", { ...opts, timeZone: "UTC" }).format(utc(iso));
    const room = weeks.length >= 5 ? 3 : weeks.length === 4 ? 4 : 6;  // lines of events that fit in one square
    const head = weeks[0].map((day) => `<div class="mhead">${escapeHTML(part(day.date, { weekday: "short" }))}</div>`).join("");
    const cells = weeks.map((week, wi) => week.map((day, di) => {
      const num = Number(day.date.slice(8));
      const label = (wi === 0 && di === 0) || num === 1 ? `${part(day.date, { month: "short" })} ${num}` : String(num);
      const events = day.events || [];
      const shown = events.length > room ? events.slice(0, room - 1) : events;
      const lines = shown.map((e) => {
        const over = day.date < today || (day.date === today && !e.all_day && e.end && new Date(e.end).getTime() < now);
        return `<div class="mev${e.all_day ? " allday" : ""}${over ? " over" : ""}" style="--cal:${escapeHTML(e.color || "var(--accent)")}">${e.all_day ? "" : `<b>${escapeHTML(fmtTinyTime(new Date(e.start)))}</b> `}${escapeHTML(e.title)}</div>`;
      });
      if (events.length > shown.length) lines.push(`<div class="more">+${events.length - shown.length} more</div>`);
      return `<div class="mday${day.date === today ? " today" : ""}${day.date < today ? " past" : ""}${num === 1 ? " first" : ""}"><div class="mnum">${escapeHTML(label)}</div>${lines.join("")}</div>`;
    }).join("")).join("");
    el.style.setProperty("--weeks", weeks.length);
    el.innerHTML = head + cells;
  }

  // ---------- news ticker --------------------------------------------------------------------
  const ticker = { pending: null, track: null, headlines: [], extras: { note: "", messages: [] } };
  /** Headlines plus the house note and family messages (first, and again mid-list so they come round twice a loop). */
  function tickerItems() {
    const own = [];
    if (ticker.extras.note) own.push({ kind: "note", source: "Note", title: ticker.extras.note });
    for (const m of ticker.extras.messages) own.push({ kind: "message", source: m.from || "Message", title: m.text });
    const news = ticker.headlines;
    if (!own.length) return news;
    const mid = Math.floor(news.length / 2);
    return [...own, ...news.slice(0, mid), ...(news.length > 3 ? own : []), ...news.slice(mid)];
  }
  function scheduleTicker(immediate = false) {  // immediate: a new note/message shows right away rather than at the next loop
    const items = tickerItems();
    if (!items.length) return;
    if (immediate && ticker.track) { ticker.pending = null; buildTicker(items); return; }
    if (!ticker.track) {
      ticker.track = $("ticker-track");
      ticker.track.addEventListener("animationiteration", () => {
        if (ticker.pending) { buildTicker(ticker.pending); ticker.pending = null; }
      });
      buildTicker(items);
    } else {
      ticker.pending = items;  // swap in at the next seamless loop point
    }
  }
  function buildTicker(headlines) {
    const items = headlines.map((h) => `<span class="ticker-item${h.kind && h.kind !== "news" ? " " + escapeHTML(h.kind) : ""}"><span class="src">${escapeHTML(h.source)}</span>${escapeHTML(h.title)}</span>`).join("");
    const track = ticker.track;
    track.style.paddingRight = "";  // left over from a shorter list, it would throw the loop point off
    track.innerHTML = items + items;  // duplicated so the loop is seamless at -50%
    const viewport = track.parentElement.clientWidth;
    const half = track.scrollWidth / 2;
    // keep a constant speed of ~110 px/s (in CSS px at 1920 wide); short lists still scroll
    const pxPerSecond = 0.0573 * window.innerWidth;
    track.style.animationDuration = `${Math.max(20, half / pxPerSecond)}s`;
    if (half < viewport) track.style.paddingRight = `${viewport - half}px`;
  }
  function renderNews(d) {
    const headlines = d.headlines || [];
    if (!headlines.length) return;
    ticker.headlines = headlines;
    scheduleTicker();
    if (pages.current === "news") renderNewsPage();
  }

  // ---------- Markets page: an overview, then six symbols per screen; screens wipe left to right ----------
  const mk = { data: null, index: 0, timer: null, leave: null, count: 0 };
  const MK_PER_SCREEN = 6;
  const mkSec = () => Math.max(6, Number(cfg("markets.seconds", 12)) || 12);
  function mkTotalSeconds() { return mkSec() + 4 + Math.max(0, mk.count - 1) * mkSec(); }  // the overview gets a little longer
  function fmtNum(v, d) { return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function mkDecimals(v) { const a = Math.abs(v); return a >= 1000 ? 2 : a >= 1 ? 2 : a >= 0.01 ? 4 : 6; }
  function mkPrice(it, v, like) {
    if (v == null) return "—";
    if (it.currency === "USX") return `${fmtNum(v, 2)}¢`;
    const n = fmtNum(v, mkDecimals(like ?? v));  // a change is shown with its price's decimals
    if (it.type === "INDEX" || /^\^/.test(it.symbol)) return n;
    return it.currency === "USD" ? `$${n}` : `${n} ${escapeHTML(it.currency)}`;
  }
  function mkBig(v) {
    if (v == null) return null;
    const a = Math.abs(v);
    for (const [n, s] of [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]]) if (a >= n) return `${(v / n).toFixed(a / n >= 100 ? 0 : a / n >= 10 ? 1 : 2)}${s}`;
    return String(Math.round(v));
  }
  function mkPct(p, plain = false) {
    if (p == null) return `<span class="mk-pct">—</span>`;
    const cls = p > 0.004 ? "up" : p < -0.004 ? "down" : "flat";
    const txt = `${p > 0 ? "+" : ""}${p.toFixed(2)}%`;
    return plain ? txt : `<span class="mk-pct ${cls}">${txt}</span>`;
  }
  function mkSpark(vals) {
    if (!vals || vals.length < 2) return "";
    const w = 300, h = 64, min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
    const pts = vals.map((v, i) => [(i / (vals.length - 1)) * w, h - 3 - ((v - min) / span) * (h - 6)]);
    const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const cls = vals[vals.length - 1] >= vals[0] ? "up" : "down";
    return `<svg class="mk-spark ${cls}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><path class="area" d="${line} L${w} ${h} L0 ${h} Z"/><path class="line" d="${line}"/></svg>`;
  }
  function mkRange(label, lo, hi, v, it) {
    if (lo == null || hi == null || hi <= lo) return "";
    const pos = Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
    return `<div class="mk-range"><span class="l">${label}</span><span class="lo">${mkPrice(it, lo)}</span><span class="bar"><i style="left:${pos.toFixed(1)}%"></i></span><span class="hi">${mkPrice(it, hi)}</span></div>`;
  }
  function mkStats(it) {
    const s = [];
    const add = (l, v, cls = "") => { if (v != null && v !== "") s.push(`<div class="st ${cls}"><span class="l">${l}</span><span class="v">${v}</span></div>`); };
    const vsAvg = it.volume && it.avg_volume ? ` <small>${Math.round((it.volume / it.avg_volume) * 100)}% of avg</small>` : "";
    const trend = (ma) => (ma == null ? null : `${mkPrice(it, ma)} <small class="${it.price >= ma ? "up" : "down"}">${it.price >= ma ? "▲ above" : "▼ below"}</small>`);
    const t = it.type;
    if (it.volume != null) add("Volume", `${mkBig(it.volume)}${vsAvg}`);
    if (t === "EQUITY" || t === "CRYPTOCURRENCY") add("Market cap", it.market_cap != null ? (it.currency === "USD" ? "$" : "") + mkBig(it.market_cap) : null);
    if (t === "EQUITY" || t === "ETF") add("P/E", it.pe != null ? it.pe.toFixed(1) + (it.forward_pe ? ` <small>fwd ${it.forward_pe.toFixed(1)}</small>` : "") : null);
    if (t === "EQUITY" || t === "ETF") add("Dividend", it.dividend_yield ? `${it.dividend_yield.toFixed(2)}%` : null);
    if (it.earnings) add("Earnings", new Date(it.earnings + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }));
    if (it.rating) add("Analysts", `${escapeHTML(it.rating.label)} <small>${it.rating.score.toFixed(1)}</small>`);
    if (t === "FUTURE" || t === "INDEX") add("Open", it.open != null ? mkPrice(it, it.open) : null);
    if (t === "FUTURE" || t === "INDEX" || t === "CRYPTOCURRENCY") add("Prev close", it.prev_close != null ? mkPrice(it, it.prev_close) : null);
    add("50-day avg", trend(it.ma50));
    add("200-day avg", trend(it.ma200));
    return s.slice(0, 6).join("");
  }
  function mkCard(it) {
    const dir = (it.change_pct || 0) > 0.004 ? "up" : (it.change_pct || 0) < -0.004 ? "down" : "flat";
    const sub = [it.symbol, it.type_label, it.contract, it.exchange].filter(Boolean).map(escapeHTML).join(" · ");
    const change = it.change != null ? `${it.change > 0 ? "+" : it.change < 0 ? "−" : ""}${mkPrice(it, Math.abs(it.change), it.price)}` : "";
    const ext = it.ext && it.ext.price ? `<div class="mk-ext">${escapeHTML(it.ext.label)} ${mkPrice(it, it.ext.price)} ${mkPct(it.ext.change_pct)}</div>` : "";
    const perf = Object.entries(it.perf || {}).map(([k, v]) => `<div><span class="l">${k}</span>${mkPct(v)}</div>`).join("");
    const h = it.headline;
    const news = h && h.title ? `<div class="mk-news"><b>${escapeHTML(h.publisher || "News")}</b>${escapeHTML(h.title)}${h.time ? `<span class="ago">${escapeHTML(ago((Date.now() - new Date(h.time).getTime()) / 1000))}</span>` : ""}</div>` : "";
    return `
      <article class="mk-card ${dir}" data-symbol="${escapeHTML(it.symbol)}">
        <div class="mk-head">
          <div class="mk-id"><div class="mk-name">${escapeHTML(it.name)}</div><div class="mk-sub">${sub}</div></div>
          <div class="mk-quote"><div class="mk-px">${mkPrice(it, it.price)}<small>${escapeHTML(it.unit || "")}</small></div><div class="mk-ch">${escapeHTML(change)} ${mkPct(it.change_pct)}</div>${ext}</div>
        </div>
        <div class="mk-chart" title="last 3 months">${mkSpark(it.spark)}</div>
        <div class="mk-perf">${perf}</div>
        ${mkRange("Day", it.day_low, it.day_high, it.price, it)}
        ${mkRange("52 wk", it.w52_low, it.w52_high, it.price, it)}
        <div class="mk-stats">${mkStats(it)}</div>
        ${news}
      </article>`;
  }
  function mkOverview(d) {
    const items = d.items.filter((i) => i.change_pct != null);
    const up = items.filter((i) => i.change_pct > 0).sort((a, b) => b.change_pct - a.change_pct);
    const down = items.filter((i) => i.change_pct < 0).sort((a, b) => a.change_pct - b.change_pct);
    const avg = items.length ? items.reduce((a, i) => a + i.change_pct, 0) / items.length : 0;
    const row = (i) => `<li><span class="n">${escapeHTML(i.name)}</span><span class="p">${mkPrice(i, i.price)}</span>${mkPct(i.change_pct)}</li>`;
    const heat = d.items.map((i) => {
      const p = i.change_pct || 0, a = Math.min(1, Math.abs(p) / 3);
      const bg = p >= 0 ? `rgba(62,207,142,${0.12 + a * 0.55})` : `rgba(255,107,107,${0.12 + a * 0.55})`;
      return `<div class="mk-heat-t" style="background:${bg}"><span class="n">${escapeHTML(i.name)}</span><span class="p">${mkPct(i.change_pct, true)}</span></div>`;
    }).join("");
    const cols = d.items.length > 30 ? 6 : d.items.length > 12 ? 5 : d.items.length > 6 ? 4 : 3;
    const missing = (d.missing || []).length ? `<div class="mk-missing">Couldn't get: ${d.missing.map((m) => escapeHTML(m.symbol)).join(", ")}</div>` : "";
    return `
      <div class="mk-over">
        <div class="mk-movers">
          <div class="mk-tally"><b class="up">${up.length} up</b><b class="down">${down.length} down</b><span>average ${mkPct(avg)}</span></div>
          <h3>Biggest gains</h3><ul>${up.slice(0, 5).map(row).join("") || '<li class="muted">None</li>'}</ul>
          <h3>Biggest drops</h3><ul>${down.slice(0, 5).map(row).join("") || '<li class="muted">None</li>'}</ul>
          ${missing}
        </div>
        <div class="mk-heat" style="grid-template-columns:repeat(${cols}, 1fr)">${heat}</div>
      </div>`;
  }
  function renderMarkets(d) {
    mk.data = d;
    const chunks = [];
    for (let i = 0; i < d.items.length; i += MK_PER_SCREEN) chunks.push(d.items.slice(i, i + MK_PER_SCREEN));
    const screens = [`<div class="mk-screen" data-i="0">${mkOverview(d)}</div>`].concat(chunks.map((c, n) => `<div class="mk-screen mk-grid" data-i="${n + 1}">${c.map(mkCard).join("")}</div>`));
    mk.count = screens.length;
    $("mk-screens").innerHTML = screens.join("");
    const taken = new Date(d.taken_at), next = d.next_at ? new Date(d.next_at) : null;
    const old = Date.now() - taken.getTime() > 20 * 3600 * 1000;
    $("mk-when").innerHTML = `${escapeHTML(d.phase_label)} · updated ${escapeHTML(fmtTime(taken))}${old ? ` ${escapeHTML(taken.toLocaleDateString("en-US", { weekday: "short" }))}` : ""}${next ? ` · next ${escapeHTML(fmtTime(next))}` : ""}${d.details === false ? " · prices only" : ""}`;
    mkShow(Math.min(mk.index, mk.count - 1), false);
  }
  function mkShow(i, animate = true) {
    const screens = [...document.querySelectorAll("#mk-screens .mk-screen")];
    if (!screens.length) return;
    const idx = ((i % screens.length) + screens.length) % screens.length;
    const prev = screens.find((el) => el.classList.contains("active"));
    const next = screens[idx];
    clearTimeout(mk.leave);
    for (const el of screens) { el.classList.remove("leaving", "wipe"); el.classList.toggle("active", el === next); }
    if (animate && prev && prev !== next) {
      prev.classList.add("leaving");
      void next.offsetWidth;
      next.classList.add("wipe");
      mk.leave = setTimeout(() => { prev.classList.remove("leaving"); next.classList.remove("wipe"); }, 1300);
    }
    mk.index = idx;
    $("mk-where").innerHTML = `${idx === 0 ? "Overview" : `${(idx - 1) * MK_PER_SCREEN + 1}–${Math.min(idx * MK_PER_SCREEN, (mk.data || { items: [] }).items.length)} of ${(mk.data || { items: [] }).items.length}`}<span class="mk-dots">${screens.map((_, n) => `<i class="${n === idx ? "on" : ""}"></i>`).join("")}</span>`;
  }
  function mkSchedule() {
    clearTimeout(mk.timer);
    if (pages.current !== "markets") return;
    mk.timer = setTimeout(() => { mkShow(mk.index + 1); mkSchedule(); }, (mk.index === 0 ? mkSec() + 4 : mkSec()) * 1000);
  }
  function mkStart() { mkShow(0, false); mkSchedule(); }
  function mkStop() { clearTimeout(mk.timer); mk.timer = null; }

  // ---------- Cameras: Reolink cameras through the Neolink.NET bridge on this computer ----------------
  // The bridge sends live video as fragmented MP4 over a WebSocket (first a text message with the
  // codec, then an init segment, then fragments), which plays straight into a <video> via Media
  // Source Extensions. Battery cameras are only streamed while they are awake (their motion sensor
  // woke them), for at most the pop-up time, so the dashboard never keeps an Argus from sleeping.
  const CAM_BUFFER_MAX = 30, CAM_BUFFER_KEEP = 15, CAM_QUEUE_MAX = 300;  // seconds of video kept; chunks waiting
  class CamPlayer {
    constructor(video, url, onState) { this.video = video; this.url = url; this.onState = onState || (() => {}); this.wanted = false; this.retry = 2000; }
    start() { this.wanted = true; this.connect(); }
    connect() {
      if (!this.wanted) return;
      const ws = new WebSocket(this.url);
      ws.binaryType = "arraybuffer";
      this.ws = ws; this.queue = []; this.sb = null;
      this.onState("starting");
      ws.onmessage = (e) => {
        if (typeof e.data === "string") {
          let meta = {};
          try { meta = JSON.parse(e.data); } catch (err) { return; }
          if (meta.type !== "init") return;
          if (!window.MediaSource || !MediaSource.isTypeSupported(meta.mime)) { this.onState("unsupported", meta); this.wanted = false; ws.close(); return; }
          this.mime = meta.mime;
          this.ms = new MediaSource();
          this.video.src = URL.createObjectURL(this.ms);
          this.ms.addEventListener("sourceopen", () => {
            try { this.sb = this.ms.addSourceBuffer(this.mime); } catch (err) { this.onState("error"); ws.close(); return; }
            this.sb.mode = "segments";
            this.sb.addEventListener("updateend", () => this.pump());
            this.pump();
          }, { once: true });
          return;
        }
        this.queue.push(e.data);
        this.pump();
      };
      ws.onclose = () => {
        if (this.ws !== ws) return;
        this.teardown();
        if (this.wanted) { this.onState("reconnecting"); this.timer = setTimeout(() => this.connect(), this.retry); this.retry = Math.min(15000, this.retry * 1.6); }
      };
      this.video.onplaying = () => { this.retry = 2000; this.onState("live"); };
    }
    pump() {
      const sb = this.sb, v = this.video;
      if (!sb || sb.updating) return;
      // Tidy up first: the buffer can only be trimmed while it is idle, which it never is right after a chunk
      // goes in. Trimming here (the "updateend" that follows calls pump again) keeps a long viewing from
      // filling the browser's memory until the picture stops.
      if (v.buffered.length) {
        const start = v.buffered.start(0), end = v.buffered.end(v.buffered.length - 1);
        if (end - start > CAM_BUFFER_MAX) {
          try { sb.remove(start, end - CAM_BUFFER_KEEP); return; } catch (err) { /* carry on and append */ }
        }
      }
      if (this.queue.length > CAM_QUEUE_MAX) this.queue.splice(0, this.queue.length - CAM_QUEUE_MAX);  // fell far behind: skip ahead
      if (!this.queue.length) return;
      const chunk = this.queue.shift();
      try { sb.appendBuffer(chunk); } catch (err) {
        if (err && err.name === "QuotaExceededError" && v.buffered.length) {  // full: make room and try this chunk again
          this.queue.unshift(chunk);
          try { sb.remove(v.buffered.start(0), Math.max(v.buffered.start(0) + 1, v.currentTime - 2)); } catch (e2) { this.queue.length = 0; }
        } else this.queue.length = 0;
        return;
      }
      if (v.buffered.length) {
        const end = v.buffered.end(v.buffered.length - 1);
        if (end - v.currentTime > 2.5) v.currentTime = Math.max(0, end - 0.5);  // stay near live
        if (v.paused) v.play().catch(() => {});
      }
    }
    teardown() {
      this.sb = null; this.queue = [];
      if (this.video.src) { try { URL.revokeObjectURL(this.video.src); } catch (err) { /* ignore */ } }
      this.video.removeAttribute("src"); this.video.load();
    }
    stop() {
      this.wanted = false; clearTimeout(this.timer);
      const ws = this.ws; this.ws = null;
      if (ws) { try { ws.close(); } catch (err) { /* ignore */ } }
      this.teardown();
      this.onState("stopped");
    }
    // The current frame as a JPEG, so a sleeping camera keeps showing what it last saw.
    capture() {
      const v = this.video;
      if (!v.videoWidth) return null;
      const scale = Math.min(1, 960 / v.videoWidth);
      const c = document.createElement("canvas");
      c.width = Math.round(v.videoWidth * scale); c.height = Math.round(v.videoHeight * scale);
      c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
      return new Promise((res) => c.toBlob(res, "image/jpeg", 0.8));
    }
  }
  const cams = { status: null, tiles: new Map(), players: new Map(), liveUntil: {}, viewUntil: {}, seenWake: {}, mainBroken: {}, popup: null, wallOpen: false, focus: null, idle: null, loadedAt: Date.now() / 1000 };
  const CAM_VIEW_MS = 60000;          // tapping a battery camera wakes it for a minute of live video
  const CAM_WALL_IDLE_MS = 10 * 60000; // the wall closes itself after 10 minutes without a tap
  const camLocal = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const camUrl = (slug, stream) => `ws://127.0.0.1:${(cams.status || {}).ws_port || 8655}/api/stream?path=/${encodeURIComponent(slug)}/${stream}`;
  async function camSaveStill(slug, player) {
    try {
      const blob = await player.capture();
      if (blob) await fetch(`/api/cameras/${encodeURIComponent(slug)}/still`, { method: "PUT", body: blob, headers: { "Content-Type": "image/jpeg" } });
    } catch (err) { /* a picture is a nicety */ }
  }
  function camAgo(ts) { return ts ? ago(Math.max(0, Date.now() / 1000 - ts)) : ""; }
  function camTile(c) {
    let t = cams.tiles.get(c.slug);
    if (t) return t;
    t = document.createElement("div");
    t.className = "cam-tile"; t.dataset.slug = c.slug;
    t.innerHTML = `<img class="cam-still" alt=""><video class="cam-video" muted playsinline></video><div class="cam-bar"><b class="cam-name"></b><span class="cam-state"></span><span class="cam-batt"></span></div>`;
    t.addEventListener("click", () => camFocus(c.slug));
    cams.tiles.set(c.slug, t);
    return t;
  }
  // Video runs only while the wall is open: plugged-in cameras live, battery cameras while they're
  // awake by themselves (motion) or for a minute after a tap.
  function camWantsLive(c) {
    if (!camLocal || !cams.wallOpen || cams.popup || document.body.classList.contains("screen-off")) return false;
    if (cams.focus && cams.focus !== c.slug) return false;
    if (c.kind === "wired") return c.online;
    const now = Date.now();
    return (c.awake && (cams.liveUntil[c.slug] || 0) > now) || (cams.viewUntil[c.slug] || 0) > now;
  }
  function camStream(c) { return cams.focus === c.slug && !cams.mainBroken[c.slug] ? "mainStream" : "subStream"; }
  function camApply() {
    const st = cams.status;
    if (!st) return;
    for (const c of st.cameras) {
      const t = cams.tiles.get(c.slug);
      if (!t) continue;
      const want = camWantsLive(c), stream = camStream(c);
      let p = cams.players.get(c.slug);
      if (p && (!want || p.stream !== stream)) {
        cams.players.delete(c.slug);
        const old = p; p = null;
        if (c.kind === "battery") camSaveStill(c.slug, old).finally(() => old.stop()); else old.stop();
        t.dataset.live = "stopped";
      }
      if (want && !p) {
        p = new CamPlayer(t.querySelector(".cam-video"), camUrl(c.slug, stream), (s) => {
          if (s === "unsupported" && stream === "mainStream") { cams.mainBroken[c.slug] = true; setTimeout(camApply, 0); return; }  // H.265: the sub stream instead
          t.dataset.live = s; camLabel(c.slug);
        });
        p.stream = stream;
        cams.players.set(c.slug, p);
        p.start();
      }
      camLabel(c.slug);
    }
  }
  function camLabel(slug) {
    const st = cams.status, t = cams.tiles.get(slug);
    const c = st && st.cameras.find((x) => x.slug === slug);
    if (!c || !t) return;
    const live = t.dataset.live === "live";
    t.classList.toggle("is-live", live);
    const img = t.querySelector(".cam-still");
    if (c.still_at && img.dataset.at !== String(c.still_at)) { img.src = `/api/cameras/${encodeURIComponent(slug)}/still.jpg?t=${Math.round(c.still_at)}`; img.dataset.at = String(c.still_at); }
    if (!c.still_at && !img.getAttribute("src")) img.src = `/api/cameras/${encodeURIComponent(slug)}/still.jpg`;
    t.querySelector(".cam-name").textContent = c.name;
    const viewing = (cams.viewUntil[slug] || 0) > Date.now();
    let state;
    if (live) state = '<i class="cam-dot"></i>LIVE';
    else if (t.dataset.live === "starting" || t.dataset.live === "reconnecting") state = c.kind === "battery" && !c.awake ? "Waking the camera…" : "Connecting…";
    else if (t.dataset.live === "unsupported") state = "This browser can't play this camera's video";
    else if (c.kind === "battery" && !c.awake && !viewing) state = `Asleep${c.still_at ? ` · picture from ${escapeHTML(camAgo(c.still_at))}` : ""} · tap for live`;
    else if (!c.online && c.kind === "wired") state = "Offline";
    else if (!camLocal) state = "Live video plays on the TV";
    else state = "";
    t.querySelector(".cam-state").innerHTML = state;
    const b = c.battery;
    t.querySelector(".cam-batt").textContent = b && b.percent != null ? `${b.charging ? "⚡" : "🔋"} ${b.percent}%` : "";
    t.classList.toggle("asleep", c.kind === "battery" && !c.awake && !live);
  }
  function camLayout() {
    const st = cams.status, grid = $("cam-grid");
    if (!st) return;
    const n = cams.focus ? 1 : st.cameras.length;
    grid.style.gridTemplateColumns = `repeat(${n <= 1 ? 1 : n <= 4 ? 2 : n <= 6 ? 3 : 4}, 1fr)`;
    grid.classList.toggle("focused", !!cams.focus);
    for (const [slug, t] of cams.tiles) t.classList.toggle("focus", slug === cams.focus);
  }
  function renderCameras(st) {
    cams.status = st;
    const grid = $("cam-grid");
    const want = st.cameras.map((c) => camTile(c));
    if (want.length !== grid.children.length || want.some((t, i) => grid.children[i] !== t)) grid.replaceChildren(...want);
    $("cam-note").textContent = !st.installed ? "The camera bridge isn't installed yet (Settings → Cameras)" : !st.bridge_ok ? "Waiting for the camera bridge…" : "";
    for (const c of st.cameras) {
      // A battery camera that just woke up by itself: show it live for the pop-up time (in the wall if
      // it's open), and pop it up full-screen only if that camera is set to.
      if (c.kind === "battery" && c.woke_at && c.woke_at > (cams.seenWake[c.slug] || cams.loadedAt - 5)) {
        cams.seenWake[c.slug] = c.woke_at;
        cams.liveUntil[c.slug] = Date.now() + st.popup_seconds * 1000;
        if (c.popup && !cams.wallOpen) camPopupOpen(c, "motion");
      }
    }
    camLayout();
    camApply();
  }
  function camFocus(slug) {
    const c = cams.status && cams.status.cameras.find((x) => x.slug === slug);
    if (!c) return;
    camTouch();
    if (cams.focus === slug) { cams.focus = null; }
    else {
      cams.focus = slug;
      if (c.kind === "battery") cams.viewUntil[slug] = Date.now() + CAM_VIEW_MS;  // wake it for a minute
    }
    camLayout();
    camApply();
  }
  function camTouch() {
    clearTimeout(cams.idle);
    cams.idle = setTimeout(camWallClose, CAM_WALL_IDLE_MS);
  }
  function camWallOpen() {
    if (cams.popup) camPopupClose();
    $("corner-buttons").classList.remove("open");
    cams.wallOpen = true; cams.focus = null;
    $("cam-wall").classList.remove("hidden");
    updateOverlayClass();
    camTouch();
    camLayout();
    camApply();
  }
  function camWallClose() {
    if (!cams.wallOpen) return;
    clearTimeout(cams.idle);
    cams.wallOpen = false; cams.focus = null; cams.viewUntil = {};
    camApply();  // stops every stream (battery cameras keep their last frame)
    $("cam-wall").classList.add("hidden");
    updateOverlayClass();
  }
  function camPopupOpen(c, why) {
    if (!camLocal || document.body.classList.contains("screen-off")) return;
    if (cams.popup && cams.popup.slug !== c.slug) return;  // one at a time
    const secs = (cams.status || {}).popup_seconds || 30;
    if (cams.popup) { cams.popup.until = Date.now() + secs * 1000; return; }
    const v = $("cam-full-video");
    $("cam-full-name").textContent = c.name;
    $("cam-full-why").textContent = why === "motion" ? "motion" : "";
    $("cam-full-still").src = `/api/cameras/${encodeURIComponent(c.slug)}/still.jpg?t=${Date.now()}`;
    const box = $("cam-full");
    box.classList.remove("hidden", "is-live");
    const start = (stream) => {
      const p = new CamPlayer(v, camUrl(c.slug, stream), (s) => {
        box.classList.toggle("is-live", s === "live");
        if (s === "unsupported" && stream === "mainStream") { cams.popup.player = start("subStream"); }  // H.265 main stream: use the sub stream
      });
      p.start();
      return p;
    };
    cams.popup = { slug: c.slug, until: Date.now() + secs * 1000, player: null };
    $("cam-full-left").textContent = `${secs}s`;
    cams.popup.player = start("mainStream");
    cams.popup.tick = setInterval(() => {
      const left = Math.max(0, Math.round((cams.popup.until - Date.now()) / 1000));
      $("cam-full-left").textContent = `${left}s`;
      if (left <= 0) camPopupClose();
    }, 500);
    updateOverlayClass();
  }
  function camPopupClose() {
    const pop = cams.popup;
    if (!pop) return;
    cams.popup = null;
    clearInterval(pop.tick);
    const p = pop.player;
    if (p) camSaveStill(pop.slug, p).finally(() => p.stop());
    $("cam-full").classList.add("hidden");
    updateOverlayClass();
    camApply();
  }
  function startCameras() {
    $("cams-btn").classList.remove("hidden");
    $("cams-btn").addEventListener("click", camWallOpen);
    $("cam-wall-close").addEventListener("click", (e) => { e.stopPropagation(); camWallClose(); });
    $("cam-full").addEventListener("click", camPopupClose);
    const tick = async () => {
      try { renderCameras(await getJSON("/api/cameras/status")); } catch (err) { /* the next tick tries again */ }
      setTimeout(tick, 2000);
    };
    tick();
  }

  // ---------- pages: the board cycles through layouts (Settings → Pages) ------------------------
  const PAGE_KEYS = ["home", "weather", "photos", "family", "sports", "news", "markets"];
  const pages = { list: ["home"], index: 0, current: "home", timer: null, paused: false, scoresTimer: null, newsTimer: null, newsOffset: 0 };
  function pageList() {
    const wanted = (cfg("pages.list", PAGE_KEYS) || []).map(String);
    const ok = (k) => {
      if (k === "weather") return cfg("panels.weather", true) !== false;
      if (k === "photos") return cfg("panels.photos", true) !== false;
      if (k === "family") return cfg("panels.calendar", true) !== false || cfg("panels.todo", true) !== false || choresState.count > 0;
      if (k === "news") return cfg("panels.news", true) !== false;
      if (k === "markets") return Number(cfg("markets.count", 0)) > 0;
      return true;
    };
    return ["home", ...PAGE_KEYS.filter((k) => k !== "home" && wanted.includes(k) && ok(k))];
  }
  function drawPageDots() {
    const box = $("page-dots");
    box.classList.toggle("hidden", pages.list.length < 2);
    box.innerHTML = pages.list.map((k, i) => `<i class="${i === pages.index ? "on" : ""}" title="${escapeHTML(k)}"></i>`).join("");
  }
  function applyPageClasses(key) {
    for (const k of PAGE_KEYS) document.body.classList.remove("page-" + k);
    document.body.classList.add("page-" + key);
    document.body.classList.toggle("pg", key !== "home");
  }
  function afterPageChange(prev, key) {
    if (radar.map) radar.map.invalidateSize();
    scrollers.forEach((sc) => sc.refresh());
    renderNext();
    drawPageDots();
    if (prev === "sports") { clearInterval(pages.scoresTimer); pages.scoresTimer = null; }
    if (prev === "news") { clearInterval(pages.newsTimer); pages.newsTimer = null; newsVideo(false); }
    if (key === "sports") { scoresLoad(SCORES_PAGE); pages.scoresTimer = setInterval(() => scoresLoad(SCORES_PAGE), 30000); }
    if (key === "news") { pages.newsOffset = 0; newsVideo(true); renderNewsPage(); pages.newsTimer = setInterval(() => { pages.newsOffset += newsCardCount(); renderNewsPage(); }, 20000); }
    if (key === "photos" || prev === "photos") applyPhotoFit();
    if (prev === "weather" && key !== "weather") wxStop();
    if (key === "weather") wxStart();
    if (prev === "markets" && key !== "markets") mkStop();
    if (key === "markets") mkStart();
  }
  function showPage(index) {
    const key = pages.list[(index + pages.list.length) % pages.list.length];
    const prev = pages.current;
    pages.index = pages.list.indexOf(key);
    pages.current = key;
    const apply = () => applyPageClasses(key);
    if (document.startViewTransition && !document.hidden) {
      const fade = document.startViewTransition(apply);
      fade.ready.catch(() => {});  // skipped when another page change starts before this one has drawn; the classes are applied either way
      fade.finished.then(() => afterPageChange(prev, key), () => afterPageChange(prev, key));
    } else { apply(); afterPageChange(prev, key); }
  }
  function schedulePage() {
    clearTimeout(pages.timer);
    if (!cfg("pages.cycle", true) || pages.list.length < 2 || pages.paused) return;
    pages.timer = setTimeout(() => {
      const busy = document.body.classList.contains("overlay-open") || document.body.classList.contains("screen-off") || document.hidden;
      if (busy) { pages.timer = setTimeout(schedulePage, 5000); return; }
      showPage(pages.index + 1);
      schedulePage();
    }, pageSeconds(pages.current) * 1000);
  }
  // The Markets page stays long enough to show every screen once; the others use the page time.
  function pageSeconds(key) {
    const base = Number(cfg("pages.seconds", 60)) || 60;
    return key === "markets" && mk.data ? Math.max(base, mkTotalSeconds()) : base;
  }
  function flipPage(dir) { showPage(pages.index + dir); schedulePage(); }
  function startPages() {
    pages.list = pageList();
    applyPageClasses("home");
    drawPageDots();
    if (pages.list.length < 2) return;
    schedulePage();
    let touchX = null;
    window.addEventListener("touchstart", (e) => { touchX = e.touches[0].clientX; }, { passive: true });
    window.addEventListener("touchend", (e) => {
      if (touchX == null || document.body.classList.contains("overlay-open")) return;
      const dx = e.changedTouches[0].clientX - touchX; touchX = null;
      if (Math.abs(dx) > 80) flipPage(dx < 0 ? 1 : -1);
    }, { passive: true });
  }
  function newsCardCount() { return $("news-video").classList.contains("hidden") ? 8 : 6; }
  function renderNewsPage() {
    const all = ticker.headlines.filter((h) => h.kind === "news");
    const box = $("news-cards");
    if (!all.length) { box.innerHTML = '<div class="muted">No headlines yet.</div>'; return; }
    const n = newsCardCount();
    if (pages.newsOffset >= all.length) pages.newsOffset = 0;
    const items = all.slice(pages.newsOffset, pages.newsOffset + n);
    while (items.length < n && all.length > items.length) items.push(all[(pages.newsOffset + items.length) % all.length]);
    box.innerHTML = items.map((h) => {
      const when = h.published ? ago(Math.max(0, (Date.now() - new Date(h.published).getTime()) / 1000)) : "";
      const pic = h.image ? `<div class="pic" style="background-image:url('${escapeHTML(h.image)}')"></div>` : `<div class="pic none"><span class="big">${escapeHTML(h.source.slice(0, 2).toUpperCase())}</span></div>`;
      return `<article class="ncard">${pic}<div class="body"><div class="src">${escapeHTML(h.source)}<span class="ago">${escapeHTML(when)}</span></div><div class="ttl">${escapeHTML(h.title)}</div>${h.summary ? `<div class="sum">${escapeHTML(h.summary)}</div>` : ""}</div></article>`;
    }).join("");
  }
  // Live news video: the server finds which channels are live right now (/api/news/live) and the
  // TV plays the first one through YouTube's player. If it errors or hasn't started after 30 s, the
  // next live channel is tried; if none play, a note says so and it tries again in five minutes.
  const nv = { token: 0, player: null, list: [], i: 0, watchdog: null, api: null };
  function ytApi() {
    if (window.YT && window.YT.Player) return Promise.resolve(window.YT);
    if (nv.api) return nv.api;
    nv.api = new Promise((resolve, reject) => {
      const before = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => { if (typeof before === "function") before(); resolve(window.YT); };
      const tag = document.createElement("script");
      tag.src = "https://www.youtube.com/iframe_api";
      tag.async = true;
      tag.onerror = () => { nv.api = null; reject(new Error("the YouTube player didn't load")); };
      document.head.appendChild(tag);
      setTimeout(() => { if (!(window.YT && window.YT.Player)) { nv.api = null; reject(new Error("the YouTube player didn't load")); } }, 15000);
    });
    return nv.api;
  }
  function newsVideoState(state, label, note = "") {
    $("news-video").dataset.state = state;
    $("news-video-label").innerHTML = label;
    if (note) $("news-video-frame").innerHTML = `<div class="nv-msg">${escapeHTML(note)}</div>`;
  }
  // When the chosen channel isn't live (News Channel Nebraska usually isn't), say who is filling in.
  function newsVideoStandIn(s) {
    if (!nv.preferred || s.key === nv.preferred || !nv.preferredName) return "";
    const tried = (nv.list || []).some((x) => x.key === nv.preferred);  // it was live but its video failed
    return ` · ${escapeHTML(nv.preferredName)} ${tried ? "wouldn't play" : "isn't live right now"}`;
  }
  function newsVideoStop() {
    nv.token++;
    clearTimeout(nv.watchdog);
    if (nv.player) { try { nv.player.destroy(); } catch (e) { /* already gone */ } nv.player = null; }
    $("news-video-frame").innerHTML = "";
  }
  async function newsVideo(on) {
    const key = String(cfg("news_page.video", "abc") || "off");
    const box = $("news-video");
    const show = on && key !== "off";
    box.classList.toggle("hidden", !show);
    $("news-cards").parentElement.classList.toggle("with-video", show);
    newsVideoStop();
    if (!show) { box.dataset.state = "off"; return; }
    const token = nv.token;
    newsVideoState("loading", "Finding a live news channel…", "Finding a live news channel…");
    let list = [];
    try { const d = await getJSON("/api/news/live"); list = d.streams || []; nv.preferred = d.preferred; nv.preferredName = d.preferred_name || ""; } catch (e) { list = []; }
    if (token !== nv.token) return;
    if (!list.length) {
      newsVideoState("none", "Live video", "No live news channel is streaming right now. Trying again in a few minutes.");
      nv.watchdog = setTimeout(() => { if (token === nv.token && pages.current === "news") newsVideo(true); }, 300000);
      return;
    }
    nv.list = list; nv.i = 0;
    try { await ytApi(); } catch (e) {
      if (token !== nv.token) return;
      // No player script (blocked or offline): a plain embed of the first live video still has a chance.
      const s0 = list[0];
      $("news-video-frame").innerHTML = `<iframe src="https://www.youtube.com/embed/${encodeURIComponent(s0.video_id)}?autoplay=1&mute=1&controls=0&rel=0&playsinline=1" title="${escapeHTML(s0.name)}" allow="autoplay; encrypted-media; picture-in-picture" referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
      newsVideoState("embed", `<b>● LIVE</b>${escapeHTML(s0.name)} · muted${newsVideoStandIn(s0)}`);
      return;
    }
    if (token !== nv.token) return;
    newsVideoPlay(token);
  }
  function newsVideoPlay(token) {
    const s = nv.list[nv.i];
    if (!s) {
      newsVideoState("error", "Live video", "The live channels won't play right now. Trying again in a few minutes.");
      nv.watchdog = setTimeout(() => { if (token === nv.token && pages.current === "news") newsVideo(true); }, 300000);
      return;
    }
    const next = () => {
      if (token !== nv.token) return;
      clearTimeout(nv.watchdog);
      if (nv.player) { try { nv.player.destroy(); } catch (e) { /* ignore */ } nv.player = null; }
      nv.i += 1;
      newsVideoPlay(token);
    };
    $("news-video-frame").innerHTML = '<div id="news-yt"></div>';
    newsVideoState("loading", `<b>● LIVE</b>${escapeHTML(s.name)} · starting…`);
    $("news-video").dataset.video = s.video_id;
    nv.player = new window.YT.Player("news-yt", {
      videoId: s.video_id, width: "100%", height: "100%",
      playerVars: { autoplay: 1, mute: 1, controls: 0, rel: 0, playsinline: 1, iv_load_policy: 3, disablekb: 1, origin: location.origin },
      events: {
        onReady: (e) => { try { e.target.mute(); e.target.playVideo(); } catch (err) { /* ignore */ } },
        onStateChange: (e) => {
          if (token !== nv.token) return;
          if (e.data === window.YT.PlayerState.PLAYING) { clearTimeout(nv.watchdog); newsVideoState("playing", `<b>● LIVE</b>${escapeHTML(s.name)} · muted${newsVideoStandIn(s)}`); }
          if (e.data === window.YT.PlayerState.ENDED) next();
        },
        onError: next,
      },
    });
    clearTimeout(nv.watchdog);
    nv.watchdog = setTimeout(next, 30000);
  }


  // ---------- photos -------------------------------------------------------------------------
  // The TV deals the slideshow like a deck of cards: every photo once, in random order, before any
  // photo comes round again; then a fresh shuffle with today's "on this day" memories on top and the
  // last few shown at the bottom. Paintings come from their own deck, one after every few photos.
  // The server's rescan every few minutes only adds new photos (on top, so a fresh upload shows
  // next) and drops deleted ones, and the TV remembers its place in both decks across a reload.
  const DECK_KEY = "slideshow.decks";
  const slideshow = { photos: new Map(), art: new Map(), deck: [], artDeck: [], recent: [], every: 4, shuffle: true, sinceArt: 0, loaded: false, front: "a", timer: null, seconds: 20 };
  function shuffled(list) {
    const a = list.slice();
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  }
  function dealDeck(items, shuffle) {
    // the last few shown (up to a third of the deck, at most 5) go to the bottom, longest ago first
    const recent = slideshow.recent.filter((id) => items.has(id)).slice(0, Math.min(5, Math.max(1, Math.floor(items.size / 3)))).reverse();
    let rest = shuffle ? shuffled([...items.keys()]) : [...items.keys()];
    if (shuffle) rest = rest.filter((id) => !recent.includes(id));
    const memories = rest.filter((id) => items.get(id).memory);
    return [...memories, ...rest.filter((id) => !items.get(id).memory), ...(shuffle ? recent : [])];
  }
  function syncDeck(deck, items, known, freshOnTop) {
    if (!known.size) return [];  // nothing dealt yet: the first draw deals a full deck
    const out = deck.filter((id) => items.has(id));
    const fresh = [...items.keys()].filter((id) => !known.has(id) && !out.includes(id));
    if (freshOnTop) return [...(slideshow.shuffle ? shuffled(fresh) : fresh), ...out];
    for (const id of fresh) out.splice(Math.floor(Math.random() * (out.length + 1)), 0, id);
    return out;
  }
  function saveDecks() {
    const s = slideshow;
    try { localStorage.setItem(DECK_KEY, JSON.stringify({ deck: s.deck, artDeck: s.artDeck, seen: [...s.photos.keys()], artSeen: [...s.art.keys()], recent: s.recent, sinceArt: s.sinceArt, shuffle: s.shuffle })); } catch { /* private window: start fresh next time */ }
  }
  function renderPhotos(d) {
    const s = slideshow;
    s.seconds = Number(d.seconds_per_photo) || s.seconds;
    s.every = Math.max(1, Number(d.art_every) || 4);
    const shuffle = d.order !== "name";
    const photos = new Map((d.photos || []).map((p) => [p.id || p.url, p]));
    const art = new Map((d.art || []).map((p) => [p.id || p.url, p]));
    $("photo-empty").classList.toggle("hidden", photos.size + art.size > 0);
    let known = new Set(s.photos.keys()), artKnown = new Set(s.art.keys());
    if (!s.loaded) {
      s.loaded = true;
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(DECK_KEY) || "null"); } catch { saved = null; }
      if (saved && saved.shuffle === shuffle && Array.isArray(saved.deck)) {
        s.deck = saved.deck; s.artDeck = saved.artDeck || []; s.recent = saved.recent || []; s.sinceArt = Number(saved.sinceArt) || 0;
        known = new Set(saved.seen || []); artKnown = new Set(saved.artSeen || []);
      }
    } else if (shuffle !== s.shuffle) { s.deck = []; known = new Set(); }  // the order setting changed: deal again
    s.shuffle = shuffle;
    s.photos = photos; s.art = art;
    s.deck = syncDeck(s.deck, photos, known, true);
    s.artDeck = syncDeck(s.artDeck, art, artKnown, false);
    saveDecks();
    if (!s.timer) nextPhoto();
  }
  function drawSlide() {
    const s = slideshow;
    const useArt = s.art.size > 0 && (!s.photos.size || s.sinceArt >= s.every);
    const items = useArt ? s.art : s.photos;
    if (!items.size) return null;
    const key = useArt ? "artDeck" : "deck";
    if (!s[key].length) s[key] = dealDeck(items, useArt || s.shuffle);
    const id = s[key].shift();
    s.sinceArt = useArt ? 0 : s.sinceArt + 1;
    s.recent = [id, ...s.recent.filter((x) => x !== id)].slice(0, 12);
    saveDecks();
    return items.get(id);
  }
  function applyPhotoFit() {
    document.querySelector(".panel.photo").classList.toggle("fit", cfg("photos.fit", "fit") !== "fill");
  }
  function nextPhoto() {
    clearTimeout(slideshow.timer);
    applyPhotoFit();
    if (!(slideshow.photos.size + slideshow.art.size) || document.body.classList.contains("screen-off")) { slideshow.timer = setTimeout(nextPhoto, 5000); return; }
    const item = drawSlide();
    const url = item.url;
    const backId = slideshow.front === "a" ? "photo-b" : "photo-a";
    const frontId = slideshow.front === "a" ? "photo-a" : "photo-b";
    const img = new Image();
    img.onload = () => {
      $(backId).src = url;
      $(backId).classList.add("visible");
      $(frontId).classList.remove("visible");
      $(backId.replace("photo-", "photo-bg-")).style.backgroundImage = `url("${url}")`;
      $(backId.replace("photo-", "photo-bg-")).classList.add("visible");
      $(frontId.replace("photo-", "photo-bg-")).classList.remove("visible");
      slideshow.front = slideshow.front === "a" ? "b" : "a";
      const cap = $("photo-caption");
      if (item.caption) {
        cap.innerHTML = `${item.memory ? '<span class="memory">On this day</span>' : ""}${escapeHTML(item.caption)}${item.credit ? `<span class="credit">${escapeHTML(item.credit)}</span>` : ""}`;
        cap.classList.toggle("is-memory", !!item.memory);
        cap.classList.remove("hidden");
      } else cap.classList.add("hidden");
    };
    img.onerror = () => console.warn("photo failed", url);
    img.src = url;
    slideshow.timer = setTimeout(nextPhoto, slideshow.seconds * (document.body.classList.contains("night") ? 3 : 1) * 1000);  // slower at night
  }

  // ---------- now playing --------------------------------------------------------------------
  const np = { progress: 0, duration: 0, at: 0, playing: false, timer: null };
  function renderNowPlaying(d) {
    const card = $("now-playing");
    np.playing = !!d.playing;
    if (!d.playing) { card.classList.add("hidden"); return; }
    card.classList.remove("hidden");
    if ($("np-art").src !== d.art_url) { $("np-art").src = d.art_url || ""; }
    $("np-art").classList.toggle("hidden", !d.art_url);
    $("np-title").textContent = d.title || "";
    $("np-artist").textContent = d.artist || "";
    np.progress = Number(d.progress_ms) || 0; np.duration = Number(d.duration_ms) || 0; np.at = Date.now();
    if (!np.timer) np.timer = setInterval(() => {
      if (!np.playing || !np.duration) return;
      const pos = Math.min(np.duration, np.progress + (Date.now() - np.at));
      $("np-progress").style.width = `${(pos / np.duration) * 100}%`;
    }, 1000);
  }

  // ---------- to-do + notes ------------------------------------------------------------------
  // ---------- family messages (phone → TV) ---------------------------------------------------
  const msgState = { items: [], index: 0, timer: null, seen: new Set(), first: true };
  function renderMessages(d) {
    const items = d.items || [];
    const fresh = items.filter((m) => !msgState.seen.has(m.id));
    for (const m of items) msgState.seen.add(m.id);
    if (!msgState.first && fresh.length) notice(`📣 ${fresh[0].from ? fresh[0].from + ": " : ""}${fresh[0].text}`, 10000);
    msgState.first = false;
    msgState.items = items;
    if (msgState.index >= items.length) msgState.index = 0;
    drawMessage();
    const inTicker = items.map((m) => ({ from: m.from, text: m.text }));
    if (JSON.stringify(inTicker) !== JSON.stringify(ticker.extras.messages)) { ticker.extras.messages = inTicker; scheduleTicker(true); }
    clearInterval(msgState.timer); msgState.timer = null;
    if (items.length > 1) msgState.timer = setInterval(() => { msgState.index = (msgState.index + 1) % msgState.items.length; drawMessage(); }, 8000);
  }
  function drawMessage() {
    const bar = $("message-bar"), items = msgState.items;
    if (!items.length) { bar.classList.add("hidden"); return; }
    const m = items[msgState.index] || items[0];
    $("message-text").textContent = m.text;
    const when = m.created ? fmtShortTime(new Date(m.created)) : "";
    $("message-meta").textContent = [m.from, when].filter(Boolean).join(" · ");
    $("message-count").textContent = items.length > 1 ? `${msgState.index + 1}/${items.length}` : "";
    bar.classList.remove("hidden");
  }

  const todoState = { items: 0, notes: false, packages: 0 };
  // ---------- chore chart (Chores tab on the phone): one block per person on the Family page -------
  const choresState = { count: 0 };
  function renderChores(d) {
    const had = choresState.count > 0;
    choresState.count = (d.chores || []).length;
    document.body.classList.toggle("has-chores", choresState.count > 0);
    if (had !== choresState.count > 0 && pages.list.length > 1) {  // the Family page may have just become worth showing
      pages.list = pageList();
      pages.index = Math.max(0, pages.list.indexOf(pages.current));
      drawPageDots();
    }
    const today = d.today || [];
    const block = (name, color, rows, week, person) => {
      const stars = d.uses_points && person ? `<span class="stars" title="Points: this week, and the running total">★ ${person.points_week || 0}<small> this week · ${person.points || 0} in all</small></span>` : "";
      const done = rows.filter((r) => r.done).length;
      const items = rows.filter((r) => !r.done).concat(rows.filter((r) => r.done));  // what is left comes first
      return `<div class="chore-person${done === rows.length ? " all-done" : ""}" style="--who:${escapeHTML(color)}">
        <div class="who"><span class="name">${escapeHTML(name)}</span><span class="tally">${done === rows.length ? "All done ✓" : `${done} of ${rows.length}`}</span>${stars || (week ? `<span class="week">${week} done this week</span>` : "")}</div>
        <div class="bar"><i style="width:${Math.round((done / rows.length) * 100)}%"></i></div>
        <ul>${items.map((r) => `<li class="${r.done ? "done" : ""}"><span class="box"></span><span>${escapeHTML(r.title)}</span>${r.points ? `<span class="pts">★ ${r.points}</span>` : ""}</li>`).join("")}</ul>
      </div>`;
    };
    const blocks = [];
    for (const p of d.people || []) {
      const rows = today.filter((r) => r.who === p.id);
      if (rows.length) blocks.push(block(p.name, p.color, rows, p.week, p));
    }
    const shared = today.filter((r) => !r.who);
    if (shared.length) blocks.push(block((d.people || []).length ? "Everyone" : "To do today", "", shared, 0));
    $("chores-list").innerHTML = blocks.join("") || '<div class="none">No chores today</div>';
    $("chores-count").textContent = today.length ? `${d.done} of ${d.total} done` : "";
    autoScroll($("chores-list"));
  }
  function updateTodoVisibility() {
    const enabled = cfg("panels.todo", true) !== false;
    document.body.classList.toggle("has-todo", enabled && (todoState.items > 0 || todoState.notes || todoState.packages > 0));
  }
  function renderPackages(d) {
    const items = (d.items || []).slice(0, 5);
    todoState.packages = items.length;
    const list = $("packages");
    list.innerHTML = items.map((p) => {
      const cls = p.done ? "done" : p.order >= 5 ? "hot" : p.order === 4 ? "warn" : "";
      const place = (p.last_place || "").replace(/, US$/, "").toLowerCase().replace(/\b[a-z]/g, (c) => c.toUpperCase()).replace(/\b(Ne|Ks|Ia|Mo|Sd|Co|Wy|Ca|Ny|Tx|Il|Mn|Wi|Ok|Ar|Fl|Ga|Pa|Oh|Mi|In|Ky|Tn|Nc|Sc|Va|Md|Nj|Ct|Ma|Wa|Or|Az|Nm|Nv|Ut|Id|Mt|Nd|La|Ms|Al|Wv|De|Ri|Vt|Nh|Me|Hi|Ak|Dc)\b/g, (m) => m.toUpperCase());
      const detail = [p.carrier, place || p.last_event].filter(Boolean).join(" · ");
      const status = p.done ? "Delivered" : (p.eta_text && p.order >= 3 ? `${p.status_text} · ${p.eta_text}` : p.status_text);
      return `<li class="${cls}"><span class="ic">📦</span><span class="what">${escapeHTML(p.label || p.number)}<small>${escapeHTML(detail)}</small></span><span class="st">${escapeHTML(status)}</span></li>`;
    }).join("");
    list.classList.toggle("hidden", !items.length);
    updateTodoVisibility();
  }
  function renderTodo(d) {
    const max = Number(d.max_items) || 8;
    const items = d.items || [];
    todoState.items = items.length;
    const list = $("todo-list");
    const undone = items.filter((i) => !i.done);
    const done = items.filter((i) => i.done);
    const shown = undone.slice(0, max).concat(done.slice(0, Math.max(0, max - undone.length)));
    list.innerHTML = shown.map((i) => `<li class="${i.done ? "done" : ""}"><span class="box"></span><span>${escapeHTML(i.text)}</span></li>`).join("")
      + (undone.length > max ? `<li><span></span><span class="more">+${undone.length - max} more</span></li>` : "");
    updateTodoVisibility();
  }
  function renderNotes(d) {
    const text = (d.text || "").trim();
    todoState.notes = !!text;
    $("notes").textContent = text;
    $("notes").classList.toggle("hidden", !text);
    updateTodoVisibility();
    const oneLine = text.replace(/\s+/g, " ");
    if (oneLine !== ticker.extras.note) { ticker.extras.note = oneLine; scheduleTicker(true); }
  }

  // ---------- settings gear + cursor -------------------------------------------------------------
  // The corner row is collapsed into one menu button. Click/tap it to open the row and click again to close it;
  // it also closes on Escape or when a full-screen panel opens, and the whole bar is hidden while one is open.
  function updateOverlayClass() {
    const open = ["chron-full", "globe-full", "music-full", "scores-full", "takeover", "cam-full", "cam-wall"].some((id) => { const el = $(id); return el && !el.classList.contains("hidden"); });
    document.body.classList.toggle("overlay-open", open);
    if (open) { $("corner-buttons").classList.remove("open"); idle.last = Date.now(); }  // a panel that opened by itself gets its full time too
    if (!open && pages.list && pages.list.length > 1) schedulePage();  // a fresh full turn once the panel closes
  }
  // A stray key or click must not park the TV: full-screen panels close by themselves when nobody has
  // touched anything for a while. (The camera wall has its own timer; a storm warning has its own minutes.)
  // The globe and the map are other programs in a frame, and what happens inside a frame can't be seen
  // from here, so they get longer.
  const idle = { last: Date.now() };
  const IDLE_CLOSE_MS = 10 * 60000, IDLE_FRAME_MS = 30 * 60000;
  function closeIdlePanels() {
    const quiet = Date.now() - idle.last;
    if (scores.open && quiet > IDLE_CLOSE_MS) scoresToggle();
    if (music.open && quiet > IDLE_CLOSE_MS && !np.playing) musicToggle();  // left up on purpose while music plays
    if (globe.open && quiet > IDLE_FRAME_MS) globeToggle();
    if (chron.full && quiet > IDLE_FRAME_MS) chronToggleFull();
  }
  /** A yes/no question on the page itself. (The browser's own box freezes the clock and every timer
   *  until someone answers, which on a TV can be never.) Enter is yes; Escape, or a minute of silence, is no. */
  let asking = null;
  function askOnScreen(text, yesLabel) {
    if (asking) return Promise.resolve(false);
    return new Promise((resolve) => {
      const box = document.createElement("div");
      box.className = "ask"; box.setAttribute("role", "alertdialog");
      const words = document.createElement("p"); words.textContent = text;
      const yes = document.createElement("button"); yes.type = "button"; yes.className = "yes"; yes.textContent = yesLabel;
      const no = document.createElement("button"); no.type = "button"; no.textContent = "Cancel";
      const row = document.createElement("div"); row.className = "ask-buttons"; row.append(no, yes);
      box.append(words, row);
      const done = (answer) => { clearTimeout(timer); asking = null; box.remove(); resolve(answer); };
      const timer = setTimeout(() => done(false), 60000);
      asking = done;
      yes.addEventListener("click", () => done(true));
      no.addEventListener("click", () => done(false));
      document.body.append(box);
    });
  }
  function startInputWatch() {
    let timer = null;
    const show = () => {
      document.body.classList.add("show-cursor");
      clearTimeout(timer);
      timer = setTimeout(() => document.body.classList.remove("show-cursor"), 6000);
    };
    const bar = $("corner-buttons"), menu = $("corner-menu");
    menu.addEventListener("click", () => { bar.classList.toggle("open"); show(); });
    const overlayWatch = new MutationObserver(updateOverlayClass);
    for (const id of ["chron-full", "globe-full", "music-full", "scores-full", "takeover"]) { const el = $(id); if (el) overlayWatch.observe(el, { attributes: true, attributeFilter: ["class"] }); }
    window.addEventListener("mousemove", show, { passive: true });
    window.addEventListener("touchstart", show, { passive: true });
    for (const kind of ["mousemove", "pointerdown", "touchstart", "keydown", "wheel"]) window.addEventListener(kind, () => { idle.last = Date.now(); }, { passive: true, capture: true });
    setInterval(closeIdlePanels, 30000);
    window.addEventListener("keydown", (e) => {
      if (asking) { if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); asking(e.key === "Enter"); } return; }  // a question is on the screen
      if (e.target && /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) return;
      if (e.ctrlKey || e.altKey || e.metaKey) return;  // Ctrl+S and the like are not ours
      if (e.key === "s" || e.key === "S") location.href = "/manage?kiosk=1";
      if (e.key === "d" || e.key === "D") switchToDesktop();
      if ((e.key === "c" || e.key === "C") && chron.mode !== "off") chronToggleFull();
      if ((e.key === "v" || e.key === "V") && cfg("globe.enabled", false)) globeToggle();
      if ((e.key === "m" || e.key === "M") && cfg("now_playing.provider", "off") === "spotify") musicToggle();
      if (e.key === "g" || e.key === "G") scoresToggle();
      if ((e.key === "k" || e.key === "K") && Number(cfg("cameras.count", 0)) > 0) { if (cams.wallOpen) camWallClose(); else camWallOpen(); }
      if (scores.open && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { e.preventDefault(); scoresStep(e.key === "ArrowRight" ? 1 : -1); }
      else if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !document.body.classList.contains("overlay-open") && pages.list.length > 1) { e.preventDefault(); flipPage(e.key === "ArrowRight" ? 1 : -1); }
      else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && pages.current === "weather" && !document.body.classList.contains("overlay-open")) { e.preventDefault(); wxShow(wxStep(e.key === "ArrowDown" ? 1 : -1)); wxSchedule(); }
      else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && pages.current === "markets" && !document.body.classList.contains("overlay-open")) { e.preventDefault(); mkShow(mk.index + (e.key === "ArrowDown" ? 1 : -1)); mkSchedule(); }
      if ((e.key === "p" || e.key === "P") && pages.list.length > 1) { pages.paused = !pages.paused; schedulePage(); notice(pages.paused ? "Page cycling paused (P to resume)" : "Page cycling resumed", 4000); }
      if (e.key === " " && music.open) { e.preventDefault(); musicAction("toggle"); }
      if (e.key === "Escape") { $("corner-buttons").classList.remove("open"); if (scores.open) scoresToggle(); if (music.open) musicToggle(); if (chron.full) chronToggleFull(); if (globe.open) globeToggle(); if (takeover.shown) dismissTakeover(true); if (cams.popup) camPopupClose(); else if (cams.wallOpen) camWallClose(); }
    });
    $("desktop-btn").addEventListener("click", switchToDesktop);
    $("takeover-dismiss").addEventListener("click", () => dismissTakeover(true));
  }
  async function switchToDesktop() {
    if (!(await askOnScreen("Close the dashboard and use this computer as a computer? Open it again from the desktop icon, the app menu, or the settings page on your phone.", "Close the dashboard"))) return;
    try {
      const headers = { "Content-Type": "application/json" };
      const resp = await fetch("/api/display/desktop", { method: "POST", headers });
      if (resp.status === 401) { location.href = "/manage?kiosk=1#system"; return; }  // PIN set: do it from the settings page
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    } catch (err) { console.warn("desktop switch failed", err); notice("Could not switch: " + err.message + ". Press F11 for a normal window, or Alt+F4 to close the dashboard.", 15000); }
  }

  // ---------- config, panels, setup note ------------------------------------------------------
  function applyPanels() {
    const panels = cfg("panels", {});
    for (const [name, on] of Object.entries(panels)) document.body.classList.toggle("no-" + name, on === false);
    if (!cfg("sports_enabled", false)) $("sports").classList.add("hidden");
  }
  /** Display settings "Text size on the TV" and "Empty margin round the edge" (see the top of styles.css). */
  const TEXT_ZOOM = { normal: 1, large: 1.08, xlarge: 1.15 };
  function applyScreenFit() {
    const d = cfg("display", {}) || {};
    const edge = Math.max(0, Math.min(8, Number(d.safe_edge) || 0)) / 100;
    document.documentElement.style.setProperty("--zoom", String(TEXT_ZOOM[d.text_size] || 1));
    document.documentElement.style.setProperty("--safe", String(edge));
    document.body.classList.toggle("safe-edge", edge > 0);
  }
  function showSetupNote() {
    const missing = cfg("setup_needed", []);
    const note = $("setup-note");
    if (!missing.length || !cfg("manage", false)) { note.classList.add("hidden"); return; }
    note.textContent = `Finish setup from your phone: http://${location.host}/manage`;
    note.classList.remove("hidden");
  }
  async function watchConfigVersion() {
    try {
      const c = await getJSON("/api/config");
      // settings were saved, or the server restarted (an update): load the new page
      if ((state.configVersion != null && c.config_version !== state.configVersion) || (state.serverStarted != null && c.started != null && c.started !== state.serverStarted)) safeReload();
      state.configVersion = c.config_version;
      if (c.started != null) state.serverStarted = c.started;
    } catch (err) { /* transient */ }
    setTimeout(watchConfigVersion, 60000);
  }

  // Once a minute the page tells the server "still here". If the browser window is open but this stops
  // (a frozen or crashed page), the server closes the window and opens it again.
  function startHeartbeat() {
    const beat = () => fetch("/api/tv/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page: document.body.dataset.page || "" }), cache: "no-store" }).catch(() => {});
    beat();
    setInterval(beat, 60000);
  }

  // ---------- boot ---------------------------------------------------------------------------
  async function boot() {
    try { state.config = await getJSON("/api/config"); state.configVersion = state.config.config_version; state.serverStarted = state.config.started ?? null; } catch (err) { console.warn("config", err); }
    // The safety net: if the page is ever loaded while the server is down, sw.js shows a "waiting" page that keeps trying.
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch((err) => console.warn("safety net not installed", err));
    const iv = cfg("intervals_seconds", {});
    const every = (name, fallback) => Math.max(30, Math.min(Number(iv[name]) || fallback, fallback));
    applyPanels();
    applyScreenFit();
    showSetupNote();
    applyClockStyle();
    startClock();
    renderCountdowns();
    startHealth();
    startHeartbeat();
    startWidget("weather", every("weather", 300), renderWeather);
    startWidget("alerts", every("alerts", 300), renderAlerts, () => { state.alerts = null; $("alert-banner").classList.add("hidden"); document.body.classList.remove("has-alert"); });
    setInterval(() => { if (state.alerts) renderAlerts(state.alerts); }, 60000);
    startWidget("radar", every("radar", 300), renderRadar);
    startWidget("stocks", 60, renderStocks);
    startWidget("sports", every("sports", 300), renderSports, () => $("sports").classList.add("hidden"));
    startWidget("calendar", every("calendar", 60), renderCalendar);  // asked often (it is only this computer answering), so an event added from a phone shows within a minute
    startWidget("news", every("news", 600), renderNews);
    if ((cfg("pages.list", []) || []).includes("markets") && Number(cfg("markets.count", 0)) > 0) startWidget("markets", 120, renderMarkets);
    if (Number(cfg("cameras.count", 0)) > 0) startCameras();
    startWidget("photos", every("photos", 300), renderPhotos);
    startWidget("messages", 30, renderMessages, () => {});
    startWidget("chores", 20, renderChores, () => {});
    if (cfg("panels.todo", true) !== false) {
      startWidget("todo", 30, renderTodo, () => {});
      startWidget("notes", 30, renderNotes, () => {});
      startWidget("packages", 120, renderPackages, () => {});
    }
    if (cfg("now_playing.provider", "off") !== "off" && cfg("panels.nowplaying", true) !== false) {
      startWidget("nowplaying", Number(cfg("now_playing.refresh_seconds", 10)) || 10, renderNowPlaying, () => $("now-playing").classList.add("hidden"));
    }
    startInputWatch();
    startPages();
    startChron();
    startGlobe();
    startMusic();
    startScores();
    setTimeout(watchConfigVersion, 60000);
    window.addEventListener("resize", () => { if (radar.map) radar.map.invalidateSize(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) schedulePage(); });
  }
  document.addEventListener("DOMContentLoaded", boot);
})();
