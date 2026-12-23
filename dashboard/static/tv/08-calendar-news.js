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
  const ticker = { pending: null, track: null, headlines: [], extras: { note: "", messages: [], roads: "" } };
  /** Headlines plus the house note and family messages (first, and again mid-list so they come round twice a loop). */
  function tickerItems() {
    const own = [];
    if (ticker.extras.note) own.push({ kind: "note", source: "Note", title: ticker.extras.note });
    for (const m of ticker.extras.messages) own.push({ kind: "message", source: m.from || "Message", title: m.text });
    if (ticker.extras.roads) own.push({ kind: "roads", source: "Roads", title: ticker.extras.roads });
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

