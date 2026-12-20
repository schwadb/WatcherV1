  // ---------- Markets page: an overview, then six symbols per screen; screens wipe left to right ----------
  const mk = { data: null, index: 0, count: 0 };
  const MK_PER_SCREEN = 6;
  const mkSec = () => Math.max(6, Number(cfg("markets.seconds", 12)) || 12);
  function mkTotalSeconds() { return mkSec() + 4 + Math.max(0, mk.count - 1) * mkSec(); }  // the overview gets a little longer
  function fmtNum(v, d) { return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function mkDecimals(v) { const a = Math.abs(v); return a >= 1000 ? 2 : a >= 1 ? 2 : a >= 0.01 ? 4 : 6; }
  function mkPrice(it, v, like) {
    if (v == null) return "—";
    if (it.currency === "USX") return `${fmtNum(v, 2)}¢`;
    const n = fmtNum(v, mkDecimals(like ?? v));  // a change is shown with its price's decimals
    if (it.type === "INDEX" || /^\^/.test(it.symbol)) return n;
    return it.currency === "USD" ? `$${n}` : `${n} ${escapeHTML(it.currency)}`;
  }
  function mkBig(v) {
    if (v == null) return null;
    const a = Math.abs(v);
    for (const [n, s] of [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]]) if (a >= n) return `${(v / n).toFixed(a / n >= 100 ? 0 : a / n >= 10 ? 1 : 2)}${s}`;
    return String(Math.round(v));
  }
  function mkPct(p, plain = false) {
    if (p == null) return `<span class="mk-pct">—</span>`;
    const cls = p > 0.004 ? "up" : p < -0.004 ? "down" : "flat";
    const txt = `${p > 0 ? "+" : ""}${p.toFixed(2)}%`;
    return plain ? txt : `<span class="mk-pct ${cls}">${txt}</span>`;
  }
  function mkSpark(vals) {
    if (!vals || vals.length < 2) return "";
    const w = 300, h = 64, min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
    const pts = vals.map((v, i) => [(i / (vals.length - 1)) * w, h - 3 - ((v - min) / span) * (h - 6)]);
    const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const cls = vals[vals.length - 1] >= vals[0] ? "up" : "down";
    return `<svg class="mk-spark ${cls}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><path class="area" d="${line} L${w} ${h} L0 ${h} Z"/><path class="line" d="${line}"/></svg>`;
  }
  function mkRange(label, lo, hi, v, it) {
    if (lo == null || hi == null || hi <= lo) return "";
    const pos = Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
    return `<div class="mk-range"><span class="l">${label}</span><span class="lo">${mkPrice(it, lo)}</span><span class="bar"><i style="left:${pos.toFixed(1)}%"></i></span><span class="hi">${mkPrice(it, hi)}</span></div>`;
  }
  function mkStats(it) {
    const s = [];
    const add = (l, v, cls = "") => { if (v != null && v !== "") s.push(`<div class="st ${cls}"><span class="l">${l}</span><span class="v">${v}</span></div>`); };
    const vsAvg = it.volume && it.avg_volume ? ` <small>${Math.round((it.volume / it.avg_volume) * 100)}% of avg</small>` : "";
    const trend = (ma) => (ma == null ? null : `${mkPrice(it, ma)} <small class="${it.price >= ma ? "up" : "down"}">${it.price >= ma ? "▲ above" : "▼ below"}</small>`);
    const t = it.type;
    if (it.volume != null) add("Volume", `${mkBig(it.volume)}${vsAvg}`);
    if (t === "EQUITY" || t === "CRYPTOCURRENCY") add("Market cap", it.market_cap != null ? (it.currency === "USD" ? "$" : "") + mkBig(it.market_cap) : null);
    if (t === "EQUITY" || t === "ETF") add("P/E", it.pe != null ? it.pe.toFixed(1) + (it.forward_pe ? ` <small>fwd ${it.forward_pe.toFixed(1)}</small>` : "") : null);
    if (t === "EQUITY" || t === "ETF") add("Dividend", it.dividend_yield ? `${it.dividend_yield.toFixed(2)}%` : null);
    if (it.earnings) add("Earnings", new Date(it.earnings + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }));
    if (it.rating) add("Analysts", `${escapeHTML(it.rating.label)} <small>${it.rating.score.toFixed(1)}</small>`);
    if (t === "FUTURE" || t === "INDEX") add("Open", it.open != null ? mkPrice(it, it.open) : null);
    if (t === "FUTURE" || t === "INDEX" || t === "CRYPTOCURRENCY") add("Prev close", it.prev_close != null ? mkPrice(it, it.prev_close) : null);
    add("50-day avg", trend(it.ma50));
    add("200-day avg", trend(it.ma200));
    return s.slice(0, 6).join("");
  }
  function mkCard(it) {
    const dir = (it.change_pct || 0) > 0.004 ? "up" : (it.change_pct || 0) < -0.004 ? "down" : "flat";
    const sub = [it.symbol, it.type_label, it.contract, it.exchange].filter(Boolean).map(escapeHTML).join(" · ");
    const change = it.change != null ? `${it.change > 0 ? "+" : it.change < 0 ? "−" : ""}${mkPrice(it, Math.abs(it.change), it.price)}` : "";
    const ext = it.ext && it.ext.price ? `<div class="mk-ext">${escapeHTML(it.ext.label)} ${mkPrice(it, it.ext.price)} ${mkPct(it.ext.change_pct)}</div>` : "";
    const perf = Object.entries(it.perf || {}).map(([k, v]) => `<div><span class="l">${k}</span>${mkPct(v)}</div>`).join("");
    const h = it.headline;
    const news = h && h.title ? `<div class="mk-news"><b>${escapeHTML(h.publisher || "News")}</b>${escapeHTML(h.title)}${h.time ? `<span class="ago">${escapeHTML(ago((Date.now() - new Date(h.time).getTime()) / 1000))}</span>` : ""}</div>` : "";
    return `
      <article class="mk-card ${dir}" data-symbol="${escapeHTML(it.symbol)}">
        <div class="mk-head">
          <div class="mk-id"><div class="mk-name">${escapeHTML(it.name)}</div><div class="mk-sub">${sub}</div></div>
          <div class="mk-quote"><div class="mk-px">${mkPrice(it, it.price)}<small>${escapeHTML(it.unit || "")}</small></div><div class="mk-ch">${escapeHTML(change)} ${mkPct(it.change_pct)}</div>${ext}</div>
        </div>
        <div class="mk-chart" title="last 3 months">${mkSpark(it.spark)}</div>
        <div class="mk-perf">${perf}</div>
        ${mkRange("Day", it.day_low, it.day_high, it.price, it)}
        ${mkRange("52 wk", it.w52_low, it.w52_high, it.price, it)}
        <div class="mk-stats">${mkStats(it)}</div>
        ${news}
      </article>`;
  }
  function mkOverview(d) {
    const items = d.items.filter((i) => i.change_pct != null);
    const up = items.filter((i) => i.change_pct > 0).sort((a, b) => b.change_pct - a.change_pct);
    const down = items.filter((i) => i.change_pct < 0).sort((a, b) => a.change_pct - b.change_pct);
    const avg = items.length ? items.reduce((a, i) => a + i.change_pct, 0) / items.length : 0;
    const row = (i) => `<li><span class="n">${escapeHTML(i.name)}</span><span class="p">${mkPrice(i, i.price)}</span>${mkPct(i.change_pct)}</li>`;
    const heat = d.items.map((i) => {
      const p = i.change_pct || 0, a = Math.min(1, Math.abs(p) / 3);
      const bg = p >= 0 ? `rgba(62,207,142,${0.12 + a * 0.55})` : `rgba(255,107,107,${0.12 + a * 0.55})`;
      return `<div class="mk-heat-t" style="background:${bg}"><span class="n">${escapeHTML(i.name)}</span><span class="p">${mkPct(i.change_pct, true)}</span></div>`;
    }).join("");
    const cols = d.items.length > 30 ? 6 : d.items.length > 12 ? 5 : d.items.length > 6 ? 4 : 3;
    const missing = (d.missing || []).length ? `<div class="mk-missing">Couldn't get: ${d.missing.map((m) => escapeHTML(m.symbol)).join(", ")}</div>` : "";
    return `
      <div class="mk-over">
        <div class="mk-movers">
          <div class="mk-tally"><b class="up">${up.length} up</b><b class="down">${down.length} down</b><span>average ${mkPct(avg)}</span></div>
          <h3>Biggest gains</h3><ul>${up.slice(0, 5).map(row).join("") || '<li class="muted">None</li>'}</ul>
          <h3>Biggest drops</h3><ul>${down.slice(0, 5).map(row).join("") || '<li class="muted">None</li>'}</ul>
          ${missing}
        </div>
        <div class="mk-heat" style="grid-template-columns:repeat(${cols}, 1fr)">${heat}</div>
      </div>`;
  }
  function renderMarkets(d) {
    mk.data = d;
    const chunks = [];
    for (let i = 0; i < d.items.length; i += MK_PER_SCREEN) chunks.push(d.items.slice(i, i + MK_PER_SCREEN));
    const screens = [`<div class="mk-screen" data-i="0">${mkOverview(d)}</div>`].concat(chunks.map((c, n) => `<div class="mk-screen mk-grid" data-i="${n + 1}">${c.map(mkCard).join("")}</div>`));
    mk.count = screens.length;
    $("mk-screens").innerHTML = screens.join("");
    const taken = new Date(d.taken_at), next = d.next_at ? new Date(d.next_at) : null;
    const old = Date.now() - taken.getTime() > 20 * 3600 * 1000;
    $("mk-when").innerHTML = `${escapeHTML(d.phase_label)} · updated ${escapeHTML(fmtTime(taken))}${old ? ` ${escapeHTML(taken.toLocaleDateString("en-US", { weekday: "short" }))}` : ""}${next ? ` · next ${escapeHTML(fmtTime(next))}` : ""}${d.details === false ? " · prices only" : ""}`;
    mkShow(Math.min(mk.index, mk.count - 1), false);
  }
  function mkShow(i, animate = true) {
    const screens = [...document.querySelectorAll("#mk-screens .mk-screen")];
    if (!screens.length) return;
    const idx = ((i % screens.length) + screens.length) % screens.length;
    const prev = screens.find((el) => el.classList.contains("active"));
    const next = screens[idx];
    timers.stop("markets:leave");
    for (const el of screens) { el.classList.remove("leaving", "wipe"); el.classList.toggle("active", el === next); }
    if (animate && prev && prev !== next) {
      prev.classList.add("leaving");
      void next.offsetWidth;
      next.classList.add("wipe");
      timers.after("markets:leave", 1300, () => { prev.classList.remove("leaving"); next.classList.remove("wipe"); });
    }
    mk.index = idx;
    $("mk-where").innerHTML = `${idx === 0 ? "Overview" : `${(idx - 1) * MK_PER_SCREEN + 1}–${Math.min(idx * MK_PER_SCREEN, (mk.data || { items: [] }).items.length)} of ${(mk.data || { items: [] }).items.length}`}<span class="mk-dots">${screens.map((_, n) => `<i class="${n === idx ? "on" : ""}"></i>`).join("")}</span>`;
  }
  /** How long screen i stays up. While the pages are taking turns, one run through the screens fills
   *  this page's time exactly: if the page stays longer than one run needs, every screen gets its share
   *  of the extra. (It used to start a second run and be cut off partway by the page turn, so a screen
   *  flashed up for a few seconds and was gone.) */
  function mkTurning() { return cfg("pages.cycle", true) && pages.list.length > 1 && !pages.paused; }
  function mkScreenSeconds(i) {
    const own = i === 0 ? mkSec() + 4 : mkSec();
    if (!mkTurning()) return own;
    const base = Number(cfg("pages.seconds", 60)) || 60;
    return own * Math.max(1, base / mkTotalSeconds());
  }
  function mkSchedule() {
    timers.stop("markets:turn");
    if (pages.current !== "markets") return;
    // The last screen waits a moment longer than its share: the page turn is due just then, and
    // starting over a blink before it would flash the overview.
    const last = mkTurning() && mk.index === mk.count - 1;
    timers.after("markets:turn", (mkScreenSeconds(mk.index) + (last ? 3 : 0)) * 1000, () => { mkShow(mk.index + 1); mkSchedule(); });
  }
  function mkStart() { mkShow(0, false); mkSchedule(); }
  // Leaving the page puts the overview back, out of sight, so the next visit fades in on it. (It used
  // to fade in on whichever screen was up last and then jump to the overview.)
  function mkStop() { timers.stop("markets:turn"); mkShow(0, false); }

