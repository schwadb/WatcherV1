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
    timers.after("config:watch", 60000, watchConfigVersion);
  }

  // Once a minute the page tells the server "still here". If the browser window is open but this stops
  // (a frozen or crashed page), the server closes the window and opens it again.
  function startHeartbeat() {
    const beat = () => fetch("/api/tv/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page: document.body.dataset.page || "" }), cache: "no-store" }).catch(() => {});
    beat();
    timers.every("heartbeat", 60000, beat);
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
    timers.every("alerts:redraw", 60000, () => { if (state.alerts) renderAlerts(state.alerts); });
    startWidget("radar", every("radar", 300), renderRadar);
    if (cfg("roads.show", "all") !== "off" && cfg("panels.radar", true) !== false) startWidget("roads", 300, renderRoads, clearRoads);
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
    timers.after("config:watch", 60000, watchConfigVersion);
    window.addEventListener("resize", () => { if (radar.map) radar.map.invalidateSize(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) schedulePage(); });
  }
  document.addEventListener("DOMContentLoaded", boot);
