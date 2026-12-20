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
      timers.after(`poll:${name}`, intervalSeconds * 1000 + jitter, tick);
    }
    tick();
    return () => timers.stop(`poll:${name}`);
  }


  // ---------- timers: every repeating or waiting job on the page, each under a name -------------
  /** Anything that repeats, or that another part of the page may need to call off, is started here
   *  under a name. Starting a job under a name that is already in use replaces the old one, so the same
   *  job can never be running twice, and there is one place to ask what the page is doing
   *  (type dashboardTimers() in the browser's console).
   *    timers.after(name, ms, fn)   run fn once, ms from now
   *    timers.every(name, ms, fn)   run fn every ms
   *    timers.stop(name)            call it off (fine if it is not running)
   *    timers.has(name)             is it waiting or repeating right now?
   *  A one-off nudge of a second or two that nothing ever needs to call off (letting a fade finish,
   *  letting a map measure itself) is still a plain setTimeout where it happens. */
  const timers = {
    jobs: new Map(),
    after(name, ms, fn) {
      this.stop(name);
      const id = setTimeout(() => { this.jobs.delete(name); fn(); }, ms);
      this.jobs.set(name, { id, repeats: false });
    },
    every(name, ms, fn) {
      this.stop(name);
      this.jobs.set(name, { id: setInterval(fn, ms), repeats: true });
    },
    stop(name) {
      const job = this.jobs.get(name);
      if (!job) return;
      if (job.repeats) clearInterval(job.id); else clearTimeout(job.id);
      this.jobs.delete(name);
    },
    has(name) { return this.jobs.has(name); },
    names() { return [...this.jobs.keys()].sort(); },
  };
  window.dashboardTimers = () => timers.names();

  // ---------- full-screen panels: one list --------------------------------------------------------
  /** Every panel that can cover the board adds itself to this list, next to its own code:
   *    overlays.add({ id, isOpen, close, idleMs, keepOpen, watched, closesAlone })
   *      id           the element that is hidden while the panel is closed
   *      isOpen()     is it open?
   *      close()      close it
   *      idleMs       close it by itself after this long with nobody touching anything (leave out
   *                   for a panel that keeps its own time, like a storm warning or the cameras)
   *      keepOpen()   ...unless this says to leave it (music that is playing)
   *      watched      false for a panel that reports its own opening and closing (the cameras do,
   *                   because their element also changes while they are open)
   *      closesAlone  true when Escape should close this panel and leave the ones after it open
   *  The list then answers the three questions that used to be answered in three separate places:
   *  is anything covering the board, what does Escape close, and what closes when the room is quiet. */
  const IDLE_CLOSE_MS = 10 * 60000, IDLE_FRAME_MS = 30 * 60000;
  const overlays = {
    list: [],
    touched: Date.now(),  // the last time anybody pressed, clicked or moved anything
    wasOpen: false,
    add(panel) { this.list.push(panel); },
    /** Is a panel on the screen? Tells the rest of the page (body.overlay-open). */
    refresh() {
      const open = this.list.some((p) => { const el = $(p.id); return el && !el.classList.contains("hidden"); });
      document.body.classList.toggle("overlay-open", open);
      if (open) { $("corner-buttons").classList.remove("open"); this.touched = Date.now(); }  // a panel that opened by itself gets its full time too
      if (!open && this.wasOpen && pages.list && pages.list.length > 1) schedulePage();  // a fresh full turn once the panel closes
      this.wasOpen = open;
    },
    /** A stray key or click must not park the TV: panels close by themselves when nobody has touched
     *  anything for a while. The globe and the map are other programs in a frame, and what happens
     *  inside a frame can't be seen from here, so they get longer. */
    closeIdle() {
      const quiet = Date.now() - this.touched;
      for (const p of this.list) {
        if (p.idleMs && p.isOpen() && quiet > p.idleMs && !(p.keepOpen && p.keepOpen())) p.close();
      }
    },
    /** Escape: close what is open. */
    escape() {
      for (const p of this.list) {
        if (!p.isOpen()) continue;
        p.close();
        if (p.closesAlone) break;
      }
    },
    /** Start noticing panels opening and closing, the idle clock, and the quiet-room check. */
    start() {
      const watch = new MutationObserver(() => this.refresh());
      for (const p of this.list) { const el = $(p.id); if (el && p.watched !== false) watch.observe(el, { attributes: true, attributeFilter: ["class"] }); }
      for (const kind of ["mousemove", "pointerdown", "touchstart", "keydown", "wheel"]) window.addEventListener(kind, () => { this.touched = Date.now(); }, { passive: true, capture: true });
      timers.every("panels:idle-check", 30000, () => this.closeIdle());
    },
  };
