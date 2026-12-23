  // ---------- weather ------------------------------------------------------------------------
  /** The sun's place in the day on a half-circle (progress 0 = rise, 1 = set); at night the moon runs along the dim arc. */
  function drawSunArc(sun) {
    const svg = $("sun-arc");
    if (!sun || !sun.sunrise) { svg.classList.add("hidden"); return; }
    svg.classList.remove("hidden");
    const p = Math.max(0, Math.min(1, Number(sun.progress) || 0));
    const a = Math.PI * (1 - p), cx = 50, cy = 46, r = 42;
    const x = cx + r * Math.cos(a), y = cy - r * Math.sin(a);
    svg.classList.toggle("night", sun.is_day === false);
    $("sun-arc-dot").setAttribute("cx", x.toFixed(1)); $("sun-arc-dot").setAttribute("cy", y.toFixed(1));
    // Never more than a half circle, so the large-arc flag stays 0 (1 made the arc bulge out of the box past midday).
    $("sun-arc-lit").setAttribute("d", p > 0.01 ? `M8 46 A42 42 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}` : "");
    $("sun-arc-rise").textContent = fmtLocalClock(sun.sunrise);
    $("sun-arc-set").textContent = fmtLocalClock(sun.sunset);
  }
  function drawRainLine(rain) {
    const el = $("weather-rain");
    if (!rain || !rain.kind) { el.textContent = ""; el.classList.remove("soon"); return; }
    const what = rain.what === "snow" ? "Snow" : "Rain";
    const at = rain.at ? fmtLocalClock(rain.at) : "";
    const text = { starts: `${what} starts around ${at}`, stops: `${what} stops around ${at}`, later: `${what} later, around ${at}`,
      ongoing: `${what} for the next few hours`, dry: "Dry for the next 12 hours" }[rain.kind] || "";
    el.innerHTML = text ? `${window.weatherIcon(rain.kind === "dry" ? "clear" : rain.what === "snow" ? "snow" : "rain", true)}<span>${escapeHTML(text)}</span>` : "";
    el.classList.toggle("soon", !!rain.soon);
  }
  function renderWeather(d) {
    const c = d.current || {};
    $("weather-place").textContent = d.location || "Weather";
    $("weather-icon").innerHTML = window.weatherIcon(c.icon, c.is_day);
    $("weather-temp").textContent = c.temp ?? "--";
    $("weather-unit").textContent = (d.units && d.units.temp) || "°";
    $("weather-label").textContent = c.label || "";
    const wind = c.wind != null ? `Wind ${c.wind} ${d.units.wind}${c.wind_dir ? " " + c.wind_dir : ""}` : "";
    $("weather-detail").innerHTML = [c.feels_like != null ? `Feels like ${c.feels_like}°` : "", c.humidity != null ? `Humidity ${c.humidity}%` : "", wind]
      .filter(Boolean).map(escapeHTML).join("<br>");
    const t = d.today;
    if (t) {
      const sr = fmtLocalClock(t.sunrise);
      const ss = fmtLocalClock(t.sunset);
      $("weather-today").textContent = `Today ${t.hi ?? "--"}° / ${t.lo ?? "--"}° · ${t.label}${t.precip_pct ? ` · ${t.precip_pct}% rain` : ""}`;
    }
    drawSunArc(d.sun || (t && t.sunrise ? { sunrise: t.sunrise, sunset: t.sunset, progress: 0, is_day: true } : null));
    drawRainLine(d.rain);
    const chips = [];
    if (t && t.uv) chips.push(`<span class="chip">UV ${escapeHTML(Math.round(t.uv.index))} ${escapeHTML(t.uv.label)}</span>`);
    if (d.air) chips.push(`<span class="chip"><i class="dot" style="background:${escapeHTML(d.air.color)}"></i>Air ${escapeHTML(d.air.aqi)} ${escapeHTML(d.air.label)}</span>`);
    if (d.moon) chips.push(`<span class="chip" title="${escapeHTML(d.moon.name)}">${window.moonIcon(d.moon.phase)}${escapeHTML(d.moon.illumination)}%</span>`);
    $("weather-chips").innerHTML = chips.join("");
    $("hourly").innerHTML = (d.hourly || []).map((h) => `
      <li>
        <span class="h">${escapeHTML(fmtLocalClock(h.time, true))}</span>
        <span class="icon">${window.weatherIcon(h.icon, h.is_day)}</span>
        <span class="t">${h.temp ?? "--"}°</span>
        <span class="p">${h.precip_pct >= 20 ? h.precip_pct + "%" : ""}</span>
      </li>`).join("");
    $("hourly").classList.toggle("hidden", !(d.hourly || []).length);
    $("weather-parts").innerHTML = (d.parts || []).map((x) => `
      <div class="wx-part">
        <span class="n">${escapeHTML(x.name)}</span>
        <span class="icon">${window.weatherIcon(x.icon, x.is_day)}</span>
        <span class="t"><small>${x.kind === "hi" ? "High" : "Low"}</small> ${x.temp ?? "--"}°</span>
        <span class="lbl">${escapeHTML(x.label)}</span>
        <span class="p${(x.precip_pct || 0) < 20 ? " dim" : ""}">${x.precip_pct != null ? `${x.precip_pct}% rain` : ""}</span>
      </div>`).join("");
    renderWeatherDetails(d);
    const u = d.units || {};
    const days = (d.daily || []).slice(0, 10);
    $("wx-tab-days").textContent = `${days.length}-Day`;
    // Each day's low-to-high bar sits on one shared scale, so warm and cold days read at a glance.
    const los = days.map((x) => x.lo).filter((v) => v != null), his = days.map((x) => x.hi).filter((v) => v != null);
    const min = Math.min(...los, ...his), max = Math.max(...los, ...his), span = Math.max(1, max - min);
    $("forecast").innerHTML = days.map((day) => {
      const left = day.lo != null ? ((day.lo - min) / span) * 100 : 0;
      const width = day.hi != null && day.lo != null ? Math.max(3, ((day.hi - day.lo) / span) * 100) : 0;
      const amount = day.precip >= 0.01 ? `${day.precip} ${u.precip || ""}` : "";
      const wind = day.wind_max != null ? `${day.wind_max} ${u.wind || ""}${day.wind_dir ? " " + day.wind_dir : ""}` : "";
      return `
      <li>
        <span class="day">${escapeHTML(weekdayShort(day.date))}<span class="dnum">${escapeHTML(String(new Date(day.date + "T12:00:00").getDate()))}</span></span>
        <span class="icon">${window.weatherIcon(day.icon, true)}</span>
        <span class="label">${escapeHTML(day.label)}${day.precip_pct >= 20 ? `<span class="pct">${day.precip_pct}%</span>` : ""}</span>
        <span class="c pct${(day.precip_pct || 0) < 20 ? " dim" : ""}">${day.precip_pct != null ? `${day.precip_pct}%` : ""}</span>
        <span class="c amt">${escapeHTML(amount)}</span>
        <span class="c wind">${escapeHTML(wind)}</span>
        <span class="c range"><span class="lo">${day.lo ?? "--"}°</span><span class="bar"><i style="left:${left.toFixed(1)}%;width:${width.toFixed(1)}%;--span:${(100 / Math.max(width, 1) * 100).toFixed(0)}%;background-position:${width >= 99.9 ? 0 : (left / (100 - width) * 100).toFixed(0)}% 0"></i></span><span class="hi">${day.hi ?? "--"}°</span></span>
        <span class="temps">${day.hi ?? "--"}°<span class="lo">${day.lo ?? "--"}°</span></span>
      </li>`; }).join("");
  }
  // ---------- Weather page: Today, the ten-day forecast and Details take turns, wiping left to right ----------
  const wx = { current: "today" };
  function wxShow(name, animate = true) {
    const slides = [...document.querySelectorAll("#wx-slides .wx-slide")];
    const next = slides.find((el) => el.dataset.s === name);
    if (!next) return;
    timers.stop("weather:leave");
    for (const el of slides) el.classList.remove("leaving", "wipe");
    const prev = slides.find((el) => el.classList.contains("active") && el !== next);
    for (const el of slides) el.classList.toggle("active", el === next);
    if (animate && prev) {
      prev.classList.add("leaving");
      void next.offsetWidth;  // restart the animation
      next.classList.add("wipe");
      timers.after("weather:leave", 1300, () => { prev.classList.remove("leaving"); next.classList.remove("wipe"); });
    }
    wx.current = name;
    document.querySelectorAll("#wx-tabs i").forEach((t) => t.classList.toggle("on", t.dataset.s === name));
  }
  const WX_PANELS = ["today", "days", "details"];
  const WX_SECONDS = 20;
  const wxStep = (dir) => WX_PANELS[(WX_PANELS.indexOf(wx.current) + dir + WX_PANELS.length) % WX_PANELS.length];
  function wxStart() { wxShow("today", false); wxSchedule(); }
  function wxSchedule() { timers.every("weather:turn", WX_SECONDS * 1000, () => wxShow(wxStep(1))); }
  function wxStop() { timers.stop("weather:turn"); timers.stop("weather:leave"); wxShow("today", false); }
  // The Weather page's Details panel: every reading behind the headline, one tile each.
  function renderWeatherDetails(d) {
    const c = d.current || {}, t = d.today || {}, u = d.units || {}, days = d.daily || [];
    const imperial = (u.temp || "").includes("F");
    const toF = (v) => (imperial ? v : v * 9 / 5 + 32);
    const tile = (label, value, sub = "", cls = "") => value == null || value === "" ? "" : `<div class="wx-tile${cls ? " " + cls : ""}"><span class="l">${escapeHTML(label)}</span><span class="v">${value}</span>${sub ? `<span class="s">${escapeHTML(sub)}</span>` : ""}</div>`;
    const sm = (x) => `<small>${escapeHTML(x || "")}</small>`;
    // feels like
    let feelsSub = c.temp != null ? `Actual ${c.temp}°` : "";
    if (c.feels_like != null && c.temp != null && c.feels_like <= c.temp - 2) feelsSub = `Wind chill · actual ${c.temp}°`;
    if (c.feels_like != null && c.temp != null && c.feels_like >= c.temp + 2) feelsSub = `Heat index · actual ${c.temp}°`;
    // dew point comfort (US scale, in °F)
    const dewF = c.dew_point != null ? toF(c.dew_point) : null;
    const comfort = dewF == null ? "" : dewF < 50 ? "Dry" : dewF < 56 ? "Comfortable" : dewF < 61 ? "A little humid" : dewF < 66 ? "Sticky" : dewF < 71 ? "Muggy" : "Oppressive";
    // barometer
    const p = c.pressure;
    const pressure = p ? (imperial ? `${(p.hpa * 0.02953).toFixed(2)} ${sm("inHg")}` : `${Math.round(p.hpa)} ${sm("hPa")}`) : null;
    const arrow = p ? ({ rising: "↑", falling: "↓", steady: "→" }[p.trend] || "") : "";
    const trendText = p ? `${p.trend[0].toUpperCase()}${p.trend.slice(1)}${p.change != null ? ` · ${p.change > 0 ? "+" : ""}${p.change} hPa in 3 h` : ""}` : "";
    // visibility in miles for the wording
    const visMi = c.visibility == null ? null : imperial ? c.visibility : c.visibility / 1.609;
    const visText = visMi == null ? "" : visMi >= 10 ? "Clear" : visMi >= 5 ? "Good" : visMi >= 2 ? "Hazy" : visMi >= 0.6 ? "Reduced" : "Fog";
    const cc = c.cloud_cover;
    const skyText = cc == null ? "" : cc < 10 ? "Clear sky" : cc < 30 ? "Mostly clear" : cc < 70 ? "Partly cloudy" : cc < 90 ? "Mostly cloudy" : "Overcast";
    // rain today + snow
    const rainSub = [t.precip_pct != null ? `${t.precip_pct}% chance` : "", t.precip_hours ? `about ${t.precip_hours} h` : "", t.snow > 0 ? `${t.snow} ${u.precip || ""} snow` : ""].filter(Boolean).join(" · ");
    // next rain: today's nowcast first, then the first wet day
    let nextRain = null, nextRainSub = "";
    if (d.rain && ["starts", "later", "ongoing"].includes(d.rain.kind)) {
      nextRain = d.rain.kind === "ongoing" ? "Now" : escapeHTML(fmtLocalClock(d.rain.at));
      nextRainSub = d.rain.kind === "ongoing" ? `${d.rain.what === "snow" ? "Snow" : "Rain"} for the next few hours` : `Today · ${d.rain.what === "snow" ? "snow" : "rain"} starts`;
    } else {
      const wet = days.find((x) => (x.precip_pct || 0) >= 40);
      if (wet) { nextRain = `${escapeHTML(weekdayShort(wet.date))} ${sm(String(new Date(wet.date + "T12:00:00").getDate()))}`; nextRainSub = `${wet.precip_pct}% chance${wet.precip ? ` · ${wet.precip} ${u.precip || ""}` : ""}`; }
      else { nextRain = "None"; nextRainSub = `Dry for ${days.length} days`; }
    }
    // daylight
    const dl = t.daylight_h != null ? `${Math.floor(t.daylight_h)} h ${Math.round((t.daylight_h % 1) * 60)} m` : null;
    const dlc = d.daylight_change_min;
    const dlSub = dlc == null ? "" : dlc === 0 ? "Tomorrow about the same" : `Tomorrow ${Math.abs(dlc)} min ${dlc > 0 ? "longer" : "shorter"}`;
    const sunPct = t.sunshine_h != null && t.daylight_h ? Math.round((t.sunshine_h / t.daylight_h) * 100) : null;
    // moon
    const m = d.moon;
    const fullIn = m && m.next_full_days != null ? Math.round(m.next_full_days) : null;
    const moonSub = m ? `${m.name}${fullIn != null ? (fullIn <= 0 ? " · full tonight" : ` · full in ${fullIn} d`) : ""}` : "";
    // overnight low (tomorrow's minimum) and frost
    const tmr = days[0] || {};
    const frost = tmr.lo != null && toF(tmr.lo) <= 34;
    const tiles = [
      tile("Feels like", c.feels_like != null ? `${c.feels_like}°` : null, feelsSub),
      tile("Humidity", c.humidity != null ? `${c.humidity}%` : null, c.dew_point != null ? `Dew point ${c.dew_point}° · ${comfort}` : ""),
      tile("Wind", c.wind != null ? `${c.wind} ${sm(u.wind)} ${escapeHTML(c.wind_dir || "")}` : null, c.wind_gust != null ? `Gusts ${c.wind_gust} ${u.wind || ""}` : ""),
      tile("Barometer", pressure ? `${pressure} <b class="trend ${escapeHTML(p.trend)}">${arrow}</b>` : null, trendText),
      tile("Visibility", c.visibility != null ? `${c.visibility} ${sm(u.distance)}` : null, visText),
      tile("Cloud cover", cc != null ? `${cc}%` : null, skyText),
      tile("Rain today", t.precip != null ? `${t.precip} ${sm(u.precip)}` : null, rainSub),
      tile("Next rain", nextRain, nextRainSub),
      tile("UV index", t.uv ? `${Math.round(t.uv.index)}` : null, t.uv ? `${t.uv.label}${t.uv.index >= 3 ? " · use sunscreen" : ""}` : ""),
      tile("Air quality", d.air ? `<i class="dot" style="background:${escapeHTML(d.air.color)}"></i>${escapeHTML(d.air.aqi)}` : null, d.air ? `${d.air.label}${d.air.pm2_5 != null ? ` · PM2.5 ${d.air.pm2_5}` : ""}` : ""),
      tile("Sunrise", t.sunrise ? escapeHTML(fmtLocalClock(t.sunrise)) : null, t.sunset ? `Sunset ${fmtLocalClock(t.sunset)}` : ""),
      tile("Daylight", dl, dlSub),
      tile("Sunshine", t.sunshine_h != null ? `${t.sunshine_h} ${sm("h")}` : null, sunPct != null ? `${sunPct}% of daylight` : ""),
      tile("Moon", m ? `${window.moonIcon(m.phase)}${escapeHTML(m.illumination)}%` : null, moonSub),
      tile("Overnight low", tmr.lo != null ? `${tmr.lo}°` : null, frost ? "Frost possible" : tmr.hi != null ? `Tomorrow's high ${tmr.hi}°` : "", frost ? "warn" : ""),
      tile("Peak wind today", t.wind_max != null ? `${t.wind_max} ${sm(u.wind)} ${escapeHTML(t.wind_dir || "")}` : null, t.gust_max != null ? `Gusts to ${t.gust_max} ${u.wind || ""}` : ""),
    ];
    $("weather-details").innerHTML = tiles.join("");
  }

  // ---------- radar --------------------------------------------------------------------------
  const radar = { map: null, base: null, layers: new Map(), order: [], index: 0, template: "", tileTemplate: "", wms: null };
  function radarLayer(f, extra = {}) {
    // One animation frame: a plain tile layer (RainViewer, Mesonet) or a WMS layer with a time stamp (NWS).
    const common = { opacity: 0, maxZoom: 14, updateWhenIdle: false, ...extra };
    if (radar.wms) return L.tileLayer.wms(radar.wms.url, { layers: radar.wms.layers, format: "image/png", transparent: true, version: "1.3.0", time: f.path, tileSize: 512, ...common });
    return L.tileLayer(radar.tileTemplate.replace("{path}", f.path), { maxNativeZoom: radar.maxNative || 7, ...common });
  }
  function renderRadar(d) {
    if (!window.L) return;
    if (!radar.map) {
      radar.map = L.map("map", {
        zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false,
        doubleClickZoom: false, boxZoom: false, keyboard: false, touchZoom: false, fadeAnimation: false,
      }).setView(d.center, d.zoom);
      radar.baseTemplate = d.basemap_template; radar.labelsTemplate = d.labels_template || ""; radar.maxNative = d.max_native_zoom || 7;
      radar.base = L.tileLayer(d.basemap_template, { subdomains: "abcd", maxZoom: 14 }).addTo(radar.map);
      radar.map.createPane("labels").style.zIndex = 450;  // city names and borders sit above the radar
      if (d.labels_template) L.tileLayer(d.labels_template, { pane: "labels", maxZoom: 14 }).addTo(radar.map);
      L.marker(d.center, { icon: L.divIcon({ className: "radar-here", iconSize: [14, 14] }), interactive: false }).addTo(radar.map);
      radar.credit = [d.attribution, d.basemap_attribution]; radarCredit();
      setTimeout(() => radar.map.invalidateSize(), 300);
      if (takeover.shown && !takeover.map) setupTakeoverMap();  // an alert arrived before the radar did
      drawRoads();  // the road reports arrived before the map did
    }
    const signature = d.wms ? `wms:${d.wms.url}|${d.wms.layers}` : d.tile_template;
    if (radar.template !== signature) {  // provider changed: drop everything
      radar.layers.forEach((l) => radar.map.removeLayer(l));
      radar.layers.clear();
      radar.template = signature;
      radar.wms = d.wms || null;
      radar.maxNative = d.max_native_zoom || 7;
      radar.tileTemplate = d.tile_template || "";
      radar.credit = [d.attribution, d.basemap_attribution]; radarCredit();
    }
    const wanted = new Set(d.frames.map((f) => f.path));
    for (const [path, layer] of radar.layers) {
      if (!wanted.has(path)) { radar.map.removeLayer(layer); radar.layers.delete(path); }
    }
    for (const f of d.frames) {
      if (!radar.layers.has(f.path)) {
        const layer = radarLayer(f, { keepBuffer: 2 });
        layer.addTo(radar.map);
        radar.layers.set(f.path, layer);
      }
    }
    radar.order = d.frames.map((f) => ({ path: f.path, time: f.time }));
    radar.index = Math.max(0, radar.order.length - 1);
    if (takeover.map) syncTakeoverLayers();
    if (!timers.has("radar:frame")) startRadarLoop();
  }
  function radarCredit() {
    const road = roads.data && roads.data.covered ? roads.data.attribution : "";
    $("radar-attrib").textContent = [...(radar.credit || []), road].filter(Boolean).join(" · ");
  }

  // ---------- road conditions on the radar map (Nebraska 511 and its neighbours) ----------------
  const roads = { data: null, layers: new Map() };
  const ROAD_GREY = "#aaaaaa";
  function roadColor(d, level) {
    const c = (d.colors || {})[level];
    return /^#[0-9a-f]{6}$/i.test(c || "") ? c : ROAD_GREY;
  }
  /** The road lines for one map. Each map keeps a single drawing surface for them, however often they are redrawn. */
  function roadLayer(map, d) {
    if (!map.getPane("roads")) { const pane = map.createPane("roads"); pane.style.zIndex = 430; pane.style.pointerEvents = "none"; }  // above the radar, under the town names
    if (!map.roadSurface) map.roadSurface = L.canvas({ pane: "roads", padding: 0.3 });
    const renderer = map.roadSurface, group = L.layerGroup();
    const k = Math.max(1, window.innerWidth / 1920);
    const troubleOnly = cfg("roads.show", "all") === "trouble";
    for (const s of [...d.segments].sort((a, b) => a.level - b.level)) {  // the worst roads are drawn last, on top
      const trouble = s.level > 1;
      if (!trouble && troubleOnly) continue;
      if (trouble) L.polyline(s.lines, { renderer, color: "#000", weight: 6.5 * k, opacity: 0.6, interactive: false }).addTo(group);  // a dark edge, so the colour reads over rain and snow
      L.polyline(s.lines, { renderer, color: roadColor(d, s.level), weight: (trouble ? 3.5 : 1.5) * k, opacity: trouble ? 1 : 0.5, interactive: false }).addTo(group);
    }
    return group.addTo(map);
  }
  function drawRoads() {
    const d = roads.data;
    if (!d || !window.L || !radar.map) return;
    const version = [d.covered, d.updated, d.sections, d.trouble].join("|");
    for (const map of [radar.map, takeover.map]) {
      if (!map) continue;
      const old = roads.layers.get(map);
      if (old && old.version === version) continue;  // the same reports as last time: leave the lines alone
      if (old) map.removeLayer(old);
      roads.layers.delete(map);
      if (d.covered) roads.layers.set(map, Object.assign(roadLayer(map, d), { version }));
    }
    radarCredit();
    const box = $("radar-roads");
    box.classList.toggle("hidden", !d.covered);
    const line = cfg("roads.ticker", true) && d.covered ? d.headline || "" : "";
    if (line !== ticker.extras.roads) {
      const wordingOnly = !!line && !!ticker.extras.roads;  // the numbers change all through a storm: those wait for the ticker's next lap rather than restart it
      ticker.extras.roads = line;
      scheduleTicker(!wordingOnly);
    }
    if (!d.covered) { box.innerHTML = ""; return; }
    const dot = (level) => `<i style="background:${roadColor(d, level)}"></i>`;
    const bad = (d.levels || []).filter((l) => l.level > 1);
    const key = bad.length
      ? bad.map((l) => `<span class="rr-key">${dot(l.level)}${escapeHTML(l.label)} <em>${Number(l.miles) || 0} mi</em></span>`).join("")
      : `<span class="rr-key">${dot(1)}Normal within ${Number(d.radius_miles) || 0} miles</span>`;
    const when = d.updated ? `<span class="rr-when">${escapeHTML(fmtTime(new Date(d.updated)))}</span>` : "";
    const list = (d.nearest || []).slice(0, 4).map((r) =>
      `<li>${dot(r.level)}<b>${escapeHTML(r.name)}</b><span>${escapeHTML(r.text)}</span><em>${r.miles_away < 1 ? "&lt;1 mi" : Math.round(r.miles_away) + " mi"}</em></li>`).join("");
    box.dataset.worst = String(d.worst || 0);
    box.innerHTML = `<div class="rr-head"><b>Roads</b>${key}${when}</div>${list ? `<ul class="rr-list">${list}</ul>` : ""}`;
  }
  function renderRoads(d) { roads.data = d; drawRoads(); }
  function clearRoads() { renderRoads({ covered: false, segments: [] }); }

  function startRadarLoop() {
    const frameMs = cfg("radar.frame_ms", 600);
    function step() {
      const n = radar.order.length;
      if (!n || document.body.classList.contains("screen-off")) { timers.after("radar:frame", 2000, step); return; }
      radar.index = (radar.index + 1) % n;
      radar.order.forEach((f, i) => {
        const layer = radar.layers.get(f.path);
        if (layer) layer.setOpacity(i === radar.index ? 0.85 : 0);
        const t = takeover.layers.get(f.path);
        if (t) t.setOpacity(i === radar.index ? 0.85 : 0);
      });
      const f = radar.order[radar.index];
      $("radar-time").textContent = fmtTime(new Date(f.time * 1000));
      if (takeover.shown) $("takeover-time").textContent = $("radar-time").textContent;
      timers.after("radar:frame", radar.index === n - 1 ? frameMs * 4 : frameMs, step);
    }
    step();
  }

