  // ---------- pages: the board cycles through layouts (Settings → Pages) ------------------------
  const PAGE_KEYS = ["home", "weather", "photos", "family", "sports", "news", "markets"];
  const pages = { list: ["home"], index: 0, current: "home", paused: false, newsOffset: 0 };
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
    if (prev === "sports") { timers.stop("page:scores"); }
    if (prev === "news") { timers.stop("page:news"); newsVideo(false); }
    if (key === "sports") { scoresLoad(SCORES_PAGE); timers.every("page:scores", 30000, () => scoresLoad(SCORES_PAGE)); }
    if (key === "news") { pages.newsOffset = 0; newsVideo(true); renderNewsPage(); timers.every("page:news", 20000, () => { pages.newsOffset += newsCardCount(); renderNewsPage(); }); }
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
    timers.stop("page:turn");
    if (!cfg("pages.cycle", true) || pages.list.length < 2 || pages.paused) return;
    if (pages.current === "markets" && timers.has("markets:turn")) mkStart();  // a fresh turn of this page is a fresh run through its screens
    timers.after("page:turn", pageSeconds(pages.current) * 1000, () => {
      const busy = document.body.classList.contains("overlay-open") || document.body.classList.contains("screen-off") || document.hidden;
      if (busy) { timers.after("page:turn", 5000, schedulePage); return; }
      showPage(pages.index + 1);
      schedulePage();
    });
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
  const nv = { token: 0, player: null, list: [], i: 0, api: null };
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
    timers.stop("news-video:watchdog");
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
      timers.after("news-video:watchdog", 300000, () => { if (token === nv.token && pages.current === "news") newsVideo(true); });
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
      timers.after("news-video:watchdog", 300000, () => { if (token === nv.token && pages.current === "news") newsVideo(true); });
      return;
    }
    const next = () => {
      if (token !== nv.token) return;
      timers.stop("news-video:watchdog");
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
          if (e.data === window.YT.PlayerState.PLAYING) { timers.stop("news-video:watchdog"); newsVideoState("playing", `<b>● LIVE</b>${escapeHTML(s.name)} · muted${newsVideoStandIn(s)}`); }
          if (e.data === window.YT.PlayerState.ENDED) next();
        },
        onError: next,
      },
    });
    timers.after("news-video:watchdog", 30000, next);
  }


