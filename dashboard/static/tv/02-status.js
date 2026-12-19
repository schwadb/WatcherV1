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
  const nextCycle = { chips: [], index: 0 };  // when the items don't all fit, they take turns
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
      timers.stop("next:step");
      if (!fits) on.classList.add("wrap");  // one long item: two lines
      off.innerHTML = "";
      return;
    }
    if (nextCycle.index >= chips.length) nextCycle.index = 0;
    fitLayer(on, chips[nextCycle.index]);
    if (!timers.has("next:step")) timers.after("next:step", 6000, stepNext);
  }
  function stepNext() {  // crossfade: the next item appears while the current one dissolves, never a blank moment
    const el = $("clock-next");
    if (nextCycle.chips.length < 2) return;
    nextCycle.index = (nextCycle.index + 1) % nextCycle.chips.length;
    const { on, off } = nextLayers(el);
    fitLayer(off, nextCycle.chips[nextCycle.index]);
    off.classList.add("active"); on.classList.remove("active");
    timers.after("next:clear", 1000, () => { on.innerHTML = ""; });
    timers.after("next:step", 6000, stepNext);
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
  function startHealth() { pollHealth(); timers.every("health", 60000, pollHealth); }

