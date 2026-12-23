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
  const takeover = { key: null, ends: null, shown: false, dismissed: new Set(), map: null, layers: new Map(), template: "" };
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
    const minutes = Number(cfg("takeover.takeover_minutes", 10)) || 10;
    timers.after("takeover:end", minutes * 60000, () => dismissTakeover(false));
    if (cfg("takeover.takeover_sound", true) && !seenBefore) chime();
  }
  function hideTakeover() {
    if (!takeover.shown) return;
    takeover.shown = false;
    $("takeover").classList.add("hidden");
    timers.stop("takeover:end");
    chronPause(false);
  }
  overlays.add({ id: "takeover", isOpen: () => takeover.shown, close: () => dismissTakeover(true) });  // it has its own minutes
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
    drawRoads();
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

