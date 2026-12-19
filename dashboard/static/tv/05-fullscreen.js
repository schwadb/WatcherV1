  // ---------- scoreboard: every game today in a league, key G --------------------------------
  const scores = { open: false, league: "", leagues: [] };
  overlays.add({ id: "scores-full", isOpen: () => scores.open, close: () => scoresToggle(), idleMs: IDLE_CLOSE_MS });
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
    if (scores.open) { chronPause(true); scoresLoad(); timers.every("scores:refresh", 30000, scoresLoad); }
    else { chronPause(false); timers.stop("scores:refresh"); }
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
  const music = { open: false, tab: "playlists", lib: null, shuffle: false, volume: null };
  overlays.add({ id: "music-full", isOpen: () => music.open, close: () => musicToggle(), idleMs: IDLE_CLOSE_MS, keepOpen: () => np.playing });  // left up on purpose while music plays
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
    timers.every("music:refresh", 10000, () => { if (music.open) musicRefreshNow(); });
  }

  // ---------- ChronAlert embed ---------------------------------------------------------------
  const chron = { url: "", mode: "off", showing: false, paused: false, full: false };
  overlays.add({ id: "chron-full", isOpen: () => chron.full, close: () => chronToggleFull(), idleMs: IDLE_FRAME_MS });
  function chronUrl() { return cfg("chronalert.url", "") || `http://${location.hostname}:8420/`; }
  function chronPause(on) { chron.paused = on; if (on && chron.showing) chronShowPhotos(); }
  function notice(msg, ms = 7000) {
    const el = $("notice");
    el.textContent = msg; el.classList.remove("hidden");
    timers.after("notice:hide", ms, () => el.classList.add("hidden"));
  }
  async function chronCheck() {
    // Ask the server whether ChronAlert answers (and on which port), so we never show a browser error page.
    try { const r = await fetch("/api/chronalert/status", { cache: "no-store" }); const d = await r.json(); return { reachable: d.reachable === true, url: d.url || chronUrl() }; }
    catch (e) { return { reachable: true, url: chronUrl() }; }  // can't tell: try anyway
  }
  const CHRON_DOWN = "ChronAlert isn't running on the dashboard computer. On the phone's settings page, under ChronAlert, press \"Start ChronAlert with the dashboard\" (or open ChronAlert from the app menu).";
  async function chronShowMap() {
    if (chron.paused || document.body.classList.contains("screen-off")) { timers.after("chron:turn", 30000, chronShowMap); return; }
    const st = await chronCheck();
    if (!st.reachable) { timers.after("chron:turn", 60000, chronShowMap); return; }
    const f = $("chron-frame");
    if (!f.src || f.src !== st.url) f.src = st.url;
    f.classList.remove("hidden"); requestAnimationFrame(() => f.classList.add("visible"));
    chron.showing = true;
    timers.after("chron:turn", (Number(cfg("chronalert.show_seconds", 90)) || 90) * 1000, chronShowPhotos);
  }
  function chronShowPhotos() {
    const f = $("chron-frame");
    f.classList.remove("visible"); setTimeout(() => { if (!chron.showing) f.classList.add("hidden"); }, 1100);
    chron.showing = false;
    timers.after("chron:turn", (Number(cfg("chronalert.photo_seconds", 180)) || 180) * 1000, chronShowMap);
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
    if (chron.mode === "rotate") timers.after("chron:turn", (Number(cfg("chronalert.photo_seconds", 180)) || 180) * 1000, chronShowMap);
  }

  // ---------- God's Eye View globe (key V) ---------------------------------------------------
  // The app is served through the dashboard under globe.localhost (see app/globe.py), so it can be
  // framed with our own Close button. That name only means "this computer" inside a browser, so the
  // button works on the TV itself, not on a phone that opened this page.
  const globe = { open: false };
  overlays.add({ id: "globe-full", isOpen: () => globe.open, close: () => globeToggle(), idleMs: IDLE_FRAME_MS });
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

