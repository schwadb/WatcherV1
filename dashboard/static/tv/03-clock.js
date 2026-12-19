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
    timers.every("clock", 1000, draw);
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

