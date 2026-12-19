  // ---------- stocks & sports ----------------------------------------------------------------
  function renderStocks(d) {
    $("market-state").textContent = d.market_open ? "· market open" : "· market closed";
    $("quotes").dataset.hasData = "1";
    $("quotes").innerHTML = (d.quotes || []).map((q) => {
      const dir = q.change > 0 ? "up" : q.change < 0 ? "down" : "flat";
      const sign = q.change > 0 ? "+" : "";
      return `<div class="quote ${dir}">
        <div class="sym">${escapeHTML(q.symbol)}</div>
        <div class="name">${escapeHTML(q.name)}</div>
        <div class="price">${q.price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</div>
        <div class="chg">${sign}${q.change_pct.toFixed(2)}%</div>
        <div class="abs">${sign}${q.change.toFixed(2)}</div>
      </div>`;
    }).join("");
    autoScroll($("quotes"));
  }

  function gameWhen(g) {
    if (!g || !g.date) return "";
    const date = new Date(g.date);
    const day = new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: tz() }).format(date);
    return g.time_tbd ? `${day} · TBD` : `${day} · ${fmtShortTime(date)}`;
  }
  const sportsState = { teams: [], index: 0 };
  function renderSports(d) {
    timers.stop("sports:team");
    const teams = d.teams || [];
    const tile = $("sports");
    if (!teams.length) { tile.classList.add("hidden"); return; }
    tile.classList.remove("hidden");
    $("markets-title").textContent = "Markets & Sports";
    const live = teams.findIndex((t) => t.live);
    const wasLive = sportsState.teams[sportsState.index] && sportsState.teams[sportsState.index].live;
    sportsState.teams = teams;
    // Start on the team that is playing right now (unless we were already mid-rotation), but keep rotating:
    // the live team simply gets a longer turn so the score is on screen most of the time.
    sportsState.index = live >= 0 && (sportsState.index === 0 || wasLive) ? live : Math.min(sportsState.index, teams.length - 1);
    drawTeam();
    renderNext();
    if (teams.length > 1) timers.after("sports:team", teamTurnMs(), stepTeam);
  }
  function teamTurnMs() {
    const t = sportsState.teams[sportsState.index];
    const base = Number(cfg("sports.rotate_seconds", 12)) || 12;
    return (t && t.live ? base * 2 : base) * 1000;
  }
  function stepTeam() {
    sportsState.index = (sportsState.index + 1) % sportsState.teams.length;
    drawTeam();
    timers.after("sports:team", teamTurnMs(), stepTeam);
  }
  const START_WORD = { football: "Kickoff", soccer: "Kickoff", basketball: "Tip-off", baseball: "First pitch", hockey: "Puck drop", volleyball: "First serve" };
  /** The value next to the "Kickoff" label: "in 3 h 12 m", "now", "Today 7:30 PM", "Tomorrow 2:30 PM", "Sat 2:30 PM", "Nov 28 · 2:30 PM" */
  function kickoffValue(iso) {
    const when = new Date(iso), now = Date.now(), diff = when.getTime() - now;
    if (diff <= 60000) return diff > -3 * 3600000 ? "now" : "";
    if (diff < 12 * 3600000) return untilText(diff);
    const day = dayWord(when);
    if (!day) return `Today ${fmtShortTime(when)}`;
    if (day === "Tomorrow" || diff < 7 * 86400000) return `${day} ${fmtShortTime(when)}`;
    return `${new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: tz() }).format(when)} · ${fmtShortTime(when)}`;
  }
  function kickoffWord(league) { return START_WORD[(league || "").split("/")[0]] || "Starts"; }
  function refreshKickoff() {  // once a minute, without redrawing the whole tile
    const el = document.querySelector("#sports .kick");
    if (!el) return;
    const text = kickoffValue(el.dataset.when);
    if (text) el.querySelector(".v").textContent = text; else el.remove();
  }
  function drawTeam() {
    const teams = sportsState.teams;
    const t = teams[sportsState.index];
    const tile = $("sports");
    tile.style.setProperty("--team", t.color || "var(--accent)");
    const lines = [];
    if (t.live) {
      const score = t.live.score_us == null || t.live.score_them == null ? "in progress" : `${t.live.score_us}–${t.live.score_them}`;
      lines.push(`<div class="line"><span class="k">Live</span><span class="live">${t.live.home ? "vs" : "at"} ${escapeHTML(t.live.opponent)} · ${score} · ${escapeHTML(t.live.clock || "")}</span></div>`);
    } else if (t.next) {
      lines.push(`<div class="line"><span class="k">Next</span><span>${t.next.home ? "vs" : "at"} ${escapeHTML(t.next.opponent)} · ${escapeHTML(gameWhen(t.next))}${t.next.tv ? " · " + escapeHTML(t.next.tv) : ""}</span></div>`);
    }
    if (!t.live && t.next && t.next.date && !t.next.time_tbd) {
      const v = kickoffValue(t.next.date);
      if (v) lines.push(`<div class="line kick" data-when="${escapeHTML(t.next.date)}"><span class="k">${escapeHTML(kickoffWord(t.league))}</span><span class="v">${escapeHTML(v)}</span></div>`);
    }
    if (t.last) {
      lines.push(`<div class="line"><span class="k">Last</span><span><span class="${t.last.won ? "w" : "l"}">${escapeHTML(t.last.result)}</span> ${t.last.home ? "vs" : "at"} ${escapeHTML(t.last.opponent)}</span></div>`);
    }
    const dots = teams.length > 1 ? `<div class="dots">${teams.map((_, i) => `<i class="${i === sportsState.index ? "on" : ""}"></i>`).join("")}</div>` : "";
    tile.innerHTML = `
      <div class="head">${t.logo ? `<img src="${escapeHTML(t.logo)}" alt="" onerror="this.remove()">` : ""}
        <div><div class="team">${escapeHTML(t.short || t.name)}</div><div class="record">${escapeHTML([t.record, t.standing].filter(Boolean).join(" · "))}</div></div>
      </div>${lines.join("")}${dots}`;
  }

