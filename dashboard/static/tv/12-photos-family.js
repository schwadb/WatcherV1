  // ---------- photos -------------------------------------------------------------------------
  // The TV deals the slideshow like a deck of cards: every photo once, in random order, before any
  // photo comes round again; then a fresh shuffle with today's "on this day" memories on top and the
  // last few shown at the bottom. Paintings come from their own deck, one after every few photos.
  // The server's rescan every few minutes only adds new photos (on top, so a fresh upload shows
  // next) and drops deleted ones, and the TV remembers its place in both decks across a reload.
  // A picture's time only runs while it can be seen: on a page without the photo, under a full-screen
  // panel or with the screen off, the deck holds still, so no picture is used up unseen.
  // With the order set to "by name" the photos go strictly by name, round after round.
  const DECK_KEY = "slideshow.decks";
  const slideshow = { photos: new Map(), art: new Map(), deck: [], artDeck: [], recent: [], every: 4, shuffle: true, sinceArt: 0, loaded: false, front: "a", seconds: 20, seen: 0, tickAt: 0 };
  function shuffled(list) {
    const a = list.slice();
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  }
  function dealDeck(items, shuffle) {
    if (!shuffle) return [...items.keys()].sort((a, b) => String(items.get(a).name || a).localeCompare(String(items.get(b).name || b), undefined, { numeric: true }));
    // A fresh shuffle, with today's memories on top. The last few shown (up to a third of the deck, at
    // most 5) are kept out of the first few places, so nothing comes straight back; otherwise they land
    // anywhere. (They used to go to the bottom in the order they were shown, which made every round end
    // with the same few pictures in the same order.)
    const recent = slideshow.recent.filter((id) => items.has(id)).slice(0, Math.min(5, Math.max(1, Math.floor(items.size / 3))));
    const rest = shuffled([...items.keys()]).filter((id) => !recent.includes(id));
    const deck = [...rest.filter((id) => items.get(id).memory), ...rest.filter((id) => !items.get(id).memory)];
    const from = Math.min(deck.length, recent.length);
    for (const id of shuffled(recent)) deck.splice(from + Math.floor(Math.random() * (deck.length - from + 1)), 0, id);
    return deck;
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
    if (!timers.has("photos:next")) nextPhoto();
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
  /** Can anybody see the picture right now? Only the home page and the Photos page show it. */
  function photoOnScreen() {
    const b = document.body.classList;
    if (b.contains("screen-off") || b.contains("overlay-open") || b.contains("no-photos") || document.hidden) return false;
    return !b.contains("pg") || b.contains("page-photos");
  }
  /** Counts the time the current picture has really been on show, and moves on when it has had its turn. */
  function photoTick() {
    const s = slideshow, now = Date.now();
    const need = s.seconds * (document.body.classList.contains("night") ? 3 : 1) * 1000;  // slower at night
    if (photoOnScreen()) s.seen += Math.min(now - s.tickAt, 2000);  // (capped: a computer that slept is not "two hours on show")
    s.tickAt = now;
    if (s.seen >= need) nextPhoto(); else timers.after("photos:next", Math.min(1000, Math.max(20, need - s.seen)), photoTick);
  }
  function nextPhoto() {
    timers.stop("photos:next");
    applyPhotoFit();
    if (!(slideshow.photos.size + slideshow.art.size)) { timers.after("photos:next", 5000, nextPhoto); return; }
    if (!photoOnScreen()) { timers.after("photos:next", 1000, nextPhoto); return; }  // nobody would see it: keep it for later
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
    slideshow.seen = 0; slideshow.tickAt = Date.now();
    photoTick();
  }

  // ---------- now playing --------------------------------------------------------------------
  const np = { progress: 0, duration: 0, at: 0, playing: false };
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
    if (!timers.has("now-playing:bar")) timers.every("now-playing:bar", 1000, () => {
      if (!np.playing || !np.duration) return;
      const pos = Math.min(np.duration, np.progress + (Date.now() - np.at));
      $("np-progress").style.width = `${(pos / np.duration) * 100}%`;
    });
  }

  // ---------- to-do + notes ------------------------------------------------------------------
  // ---------- family messages (phone → TV) ---------------------------------------------------
  const msgState = { items: [], index: 0, seen: new Set(), first: true };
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
    timers.stop("messages:turn");
    if (items.length > 1) timers.every("messages:turn", 8000, () => { msgState.index = (msgState.index + 1) % msgState.items.length; drawMessage(); });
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

