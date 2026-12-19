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
  const cams = { status: null, tiles: new Map(), players: new Map(), liveUntil: {}, viewUntil: {}, seenWake: {}, mainBroken: {}, popup: null, wallOpen: false, focus: null, loadedAt: Date.now() / 1000 };
  // A close-up sits on top of the wall, so Escape closes the close-up first and leaves the wall. Both keep their own time.
  overlays.add({ id: "cam-full", isOpen: () => !!cams.popup, close: () => camPopupClose(), watched: false, closesAlone: true });
  overlays.add({ id: "cam-wall", isOpen: () => cams.wallOpen, close: () => camWallClose(), watched: false });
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
    timers.after("cameras:wall-idle", CAM_WALL_IDLE_MS, camWallClose);
  }
  function camWallOpen() {
    if (cams.popup) camPopupClose();
    $("corner-buttons").classList.remove("open");
    cams.wallOpen = true; cams.focus = null;
    $("cam-wall").classList.remove("hidden");
    overlays.refresh();
    camTouch();
    camLayout();
    camApply();
  }
  function camWallClose() {
    if (!cams.wallOpen) return;
    timers.stop("cameras:wall-idle");
    cams.wallOpen = false; cams.focus = null; cams.viewUntil = {};
    camApply();  // stops every stream (battery cameras keep their last frame)
    $("cam-wall").classList.add("hidden");
    overlays.refresh();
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
    timers.every("cameras:popup-count", 500, () => {
      const left = Math.max(0, Math.round((cams.popup.until - Date.now()) / 1000));
      $("cam-full-left").textContent = `${left}s`;
      if (left <= 0) camPopupClose();
    });
    overlays.refresh();
  }
  function camPopupClose() {
    const pop = cams.popup;
    if (!pop) return;
    cams.popup = null;
    timers.stop("cameras:popup-count");
    const p = pop.player;
    if (p) camSaveStill(pop.slug, p).finally(() => p.stop());
    $("cam-full").classList.add("hidden");
    overlays.refresh();
    camApply();
  }
  function startCameras() {
    $("cams-btn").classList.remove("hidden");
    $("cams-btn").addEventListener("click", camWallOpen);
    $("cam-wall-close").addEventListener("click", (e) => { e.stopPropagation(); camWallClose(); });
    $("cam-full").addEventListener("click", camPopupClose);
    const tick = async () => {
      try { renderCameras(await getJSON("/api/cameras/status")); } catch (err) { /* the next tick tries again */ }
      timers.after("cameras:status", 2000, tick);
    };
    tick();
  }

