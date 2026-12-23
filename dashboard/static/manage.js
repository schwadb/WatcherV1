/* Settings page: photos, to-do, notes, settings, system. Works on a phone and (with ?kiosk=1) on the TV. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const KIOSK = params.get("kiosk") === "1";
  try { sessionStorage.removeItem("dashboard_pin"); } catch (e) { /* older versions kept the PIN here; the server now gives a sign-in cookie */ }
  let config = null;      // from /api/config
  let settings = null;    // from /api/settings

  // ---------- plumbing -----------------------------------------------------------------------
  async function api(path, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
    const resp = await fetch(path, { ...opts, headers, cache: "no-store" });
    if (resp.status === 401) { showPinGate(); throw new Error("PIN required"); }
    let data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) {
      const msg = (data && (data.errors ? data.errors.join("\n") : data.detail || data.message)) || `HTTP ${resp.status}`;
      throw new Error(msg);
    }
    return data;
  }
  let toastTimer = null;
  function toast(msg, bad) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.toggle("bad", !!bad);
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), bad ? 6000 : 2500);
  }
  function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  async function confirmAction(text) { return window.confirm(text); }

  // ---------- tabs ---------------------------------------------------------------------------
  const loaders = { photos: loadPhotos, chores: loadChores, events: loadEvents, todo: loadTodo, notes: loadNotes, packages: loadPackages, settings: loadSettings, scores: loadScores, music: loadMusic, system: loadSystem };
  function showTab(name) {
    if (!loaders[name]) name = "photos";
    document.querySelectorAll(".tab").forEach((el) => el.classList.toggle("active", el.id === "tab-" + name));
    document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === name));
    loaders[name]().catch((err) => toast(err.message, true));
  }
  window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

  // ---------- PIN ----------------------------------------------------------------------------
  function showPinGate() { $("pin-gate").classList.remove("hidden"); $("pin-input").focus(); }
  $("pin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const attempt = $("pin-input").value.trim();
    try {
      await api("/api/pin", { method: "POST", json: { pin: attempt } });
      $("pin-input").value = "";
      $("pin-gate").classList.add("hidden");
      await start();
    } catch (err) { toast(err.message === "PIN required" ? "Wrong PIN" : err.message, true); }
  });

  // ---------- photos -------------------------------------------------------------------------
  async function loadPhotos() {
    loadAlbum().catch((err) => { $("album-status").textContent = err.message; });
    const d = await api("/api/photos/list");
    $("photo-count").textContent = d.photos.length ? `(${d.photos.length})` : "(none yet)";
    $("photo-grid").innerHTML = d.photos.map((p) => `
      <div class="thumb" data-name="${esc(p.name)}">
        ${p.thumb ? `<img src="${esc(p.thumb)}" alt="">` : ""}
        <div class="name">${esc(p.name)}</div>
        <button class="del" type="button" title="Delete">✕</button>
      </div>`).join("");
    $("photo-grid").querySelectorAll(".del").forEach((btn) => btn.addEventListener("click", async () => {
      const name = btn.parentElement.dataset.name;
      if (!(await confirmAction(`Delete ${name} from the dashboard?`))) return;
      try { await api(`/api/photos/${encodeURIComponent(name)}`, { method: "DELETE" }); toast("Deleted"); loadPhotos(); } catch (err) { toast(err.message, true); }
    }));
  }
  async function uploadFiles(files) {
    if (!files.length) return;
    const status = $("upload-status");
    status.textContent = `Uploading ${files.length} photo${files.length > 1 ? "s" : ""}…`;
    const form = new FormData();
    for (const f of files) form.append("files", f, f.name);
    try {
      const d = await api("/api/photos/upload", { method: "POST", body: form });
      const lines = [];
      if (d.saved.length) lines.push(`Added ${d.saved.length} photo${d.saved.length > 1 ? "s" : ""}. They show on the dashboard within a few seconds.`);
      for (const r of d.rejected) lines.push(`✕ ${r.name}: ${r.reason}`);
      status.innerHTML = lines.map((l) => (l.startsWith("✕") ? `<span class="bad">${esc(l)}</span>` : esc(l))).join("<br>");
      if (d.saved.length) toast("Photos added");
      loadPhotos();
    } catch (err) { status.innerHTML = `<span class="bad">${esc(err.message)}</span>`; }
    $("file-input").value = "";
  }
  $("file-input").addEventListener("change", (e) => uploadFiles([...e.target.files]));
  const dz = $("dropzone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => uploadFiles([...e.dataTransfer.files]));

  // ---------- chore chart: people, their chores by day, and today's ticks ----------------------
  const choreState = { data: null, editing: null, peopleDirty: false };
  const CHORE_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const CHORE_COLORS = ["#5aa9ff", "#f5b942", "#3ecf8e", "#ff6b6b", "#b06cff", "#4dd0e1", "#ff9f5a", "#e87bd1"];
  $("chore-days").innerHTML = CHORE_DAYS.map((d, i) => `<button type="button" class="on" data-d="${i}">${d}</button>`).join("");
  $("chore-days").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) b.classList.toggle("on"); });
  function personRow(p) {
    return `<div class="item person" data-id="${esc(p.id || "")}"><input class="name" type="text" maxlength="20" placeholder="Name" value="${esc(p.name || "")}" autocomplete="off"><input class="color" type="color" value="${esc(p.color)}"><button type="button" class="del" title="Remove">✕</button></div>`;
  }
  function renderChores(d) {
    choreState.data = d;
    const people = d.people || [], today = d.today || [];
    const groups = people.map((p) => ({ name: p.name, color: p.color, week: p.week, rows: today.filter((r) => r.who === p.id) })).filter((g) => g.rows.length);
    const shared = today.filter((r) => !r.who);
    if (shared.length) groups.push({ name: people.length ? "Everyone" : "", color: "", week: 0, rows: shared });
    $("chore-today").innerHTML = groups.map((g) => `
      ${g.name ? `<h3 class="chore-who" style="color:${esc(g.color || "inherit")}">${esc(g.name)} <small>${g.rows.filter((r) => r.done).length} of ${g.rows.length}${g.week ? ` · ${g.week} done this week` : ""}</small></h3>` : ""}
      <ul class="todo">${g.rows.map((r) => `<li class="${r.done ? "done" : ""}" data-id="${esc(r.id)}"><input type="checkbox" ${r.done ? "checked" : ""}><span class="text">${esc(r.title)}</span><span class="pts">${r.points ? `★ ${r.points}` : ""}</span></li>`).join("")}</ul>`).join("")
      || `<p class="muted">${(d.chores || []).length ? "No chores today." : "No chores yet. Add the people at the bottom of this page, then their chores."}</p>`;
    $("chore-list").innerHTML = (d.chores || []).map((c) => {
      const who = people.find((p) => p.id === c.who);
      return `<div class="item msg" data-id="${esc(c.id)}"><span><b>${esc(c.title)}</b><small><i class="dot" style="background:${esc(who ? who.color : "transparent")}"></i>${esc(who ? who.name : "Everyone")} · ${esc(c.days_words)}${c.points && who ? ` · ★ ${c.points}` : ""}</small></span><span class="acts"><button type="button" class="ghost edit">Edit</button><button type="button" class="del" title="Delete">✕</button></span></div>`;
    }).join("") || '<p class="muted">Nothing on the chart yet.</p>';
    const picked = $("chore-who").value;
    $("chore-who").innerHTML = '<option value="">Everyone</option>' + people.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
    if ([...$("chore-who").options].some((o) => o.value === picked)) $("chore-who").value = picked;
    if (!choreState.peopleDirty) $("people-list").innerHTML = people.map(personRow).join("") || '<p class="muted">Nobody yet.</p>';
    $("points-card").classList.toggle("hidden", !d.uses_points);
    $("points-list").innerHTML = people.map((p) => `<div class="item msg"><span><b style="color:${esc(p.color)}">${esc(p.name)}</b><small>${p.points_week} this week</small></span><span class="acts"><b>★ ${p.points}</b></span></div>`).join("");
  }
  $("points-reset").addEventListener("click", async () => {
    if (!(await confirmAction("Start everyone's points total again from zero? This week's ticks stay ticked."))) return;
    try { renderChores((await api("/api/chores/points/reset", { method: "POST" })).data); toast("Points start again from zero."); } catch (err) { toast(err.message, true); }
  });
  async function loadChores() { renderChores((await api("/api/chores")).data); }
  function choreForm(c) {  // fill the form to change a chore, or clear it (c = null)
    choreState.editing = c ? c.id : null;
    $("chore-title").value = c ? c.title : "";
    $("chore-points").value = c && c.points ? c.points : "";
    if (c) $("chore-who").value = c.who;
    $("chore-days").querySelectorAll("button").forEach((b) => b.classList.toggle("on", !c || !c.days.length || c.days.includes(Number(b.dataset.d))));
    $("chore-heading").textContent = c ? "Change this chore" : "Add a chore";
    $("chore-save").textContent = c ? "Save changes" : "Add chore";
    $("chore-cancel").classList.toggle("hidden", !c);
    if (c) $("chore-form").scrollIntoView({ block: "start", behavior: "smooth" });
  }
  $("chore-today").addEventListener("change", async (e) => {
    const li = e.target.closest("li[data-id]"); if (!li) return;
    try { renderChores((await api(`/api/chores/${encodeURIComponent(li.dataset.id)}/done`, { method: "POST", json: { done: e.target.checked } })).data); }
    catch (err) { toast(err.message, true); loadChores().catch(() => {}); }
  });
  $("chore-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const days = [...$("chore-days").querySelectorAll("button.on")].map((b) => Number(b.dataset.d));
    if (!days.length) { toast("Pick at least one day.", true); return; }
    const body = { title: $("chore-title").value, who: $("chore-who").value, days, points: Math.round(Number($("chore-points").value) || 0) };
    try {
      const r = choreState.editing ? await api(`/api/chores/${encodeURIComponent(choreState.editing)}`, { method: "PUT", json: body }) : await api("/api/chores", { method: "POST", json: body });
      toast(choreState.editing ? "Saved." : "Added.");
      choreForm(null);
      renderChores(r.data);
    } catch (err) { toast(err.message, true); }
  });
  $("chore-cancel").addEventListener("click", () => choreForm(null));
  $("chore-list").addEventListener("click", async (e) => {
    const row = e.target.closest(".item"); if (!row) return;
    const c = ((choreState.data || {}).chores || []).find((x) => x.id === row.dataset.id); if (!c) return;
    if (e.target.closest(".edit")) { choreForm(c); return; }
    if (!e.target.closest(".del")) return;
    try { const r = await api(`/api/chores/${encodeURIComponent(c.id)}`, { method: "DELETE" }); if (choreState.editing === c.id) choreForm(null); renderChores(r.data); } catch (err) { toast(err.message, true); }
  });
  $("people-add").addEventListener("click", () => {
    const list = $("people-list");
    if (!list.querySelector(".item")) list.innerHTML = "";
    list.insertAdjacentHTML("beforeend", personRow({ color: CHORE_COLORS[list.querySelectorAll(".item").length % CHORE_COLORS.length] }));
    choreState.peopleDirty = true;
    list.lastElementChild.querySelector(".name").focus();
  });
  $("people-list").addEventListener("input", () => { choreState.peopleDirty = true; });
  $("people-list").addEventListener("click", (e) => { const b = e.target.closest(".del"); if (b) { b.closest(".item").remove(); choreState.peopleDirty = true; } });
  $("people-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const people = [...$("people-list").querySelectorAll(".item")].map((row) => ({ id: row.dataset.id, name: row.querySelector(".name").value, color: row.querySelector(".color").value }));
    const leaving = ((choreState.data || {}).people || []).filter((p) => !people.some((x) => x.id === p.id) && ((choreState.data || {}).chores || []).some((c) => c.who === p.id));
    if (leaving.length && !(await confirmAction(`Remove ${leaving.map((p) => p.name).join(" and ")}? Their chores stay on the chart for everyone.`))) return;
    try { const r = await api("/api/chores/people", { method: "PUT", json: { people } }); choreState.peopleDirty = false; toast("People saved."); renderChores(r.data); } catch (err) { toast(err.message, true); }
  });

  // ---------- events added here (shown with the published calendars) --------------------------
  const eventsState = { list: [], editing: null };
  const REPEAT_WORDS = { weekly: "every week", monthly: "every month", yearly: "every year" };
  function clockWords(hhmm) {  // "15:30" -> "3:30 PM"
    const [h, m] = hhmm.split(":").map(Number);
    return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
  }
  function eventWhen(ev, today) {
    const day = new Date(ev.next + "T12:00:00");
    const gap = Math.round((day - new Date(today + "T12:00:00")) / 86400000);
    const dayWords = gap === 0 ? "Today" : gap === 1 ? "Tomorrow" : day.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", ...(gap > 300 ? { year: "numeric" } : {}) });
    const time = ev.time ? clockWords(ev.time) + (ev.end_time ? "–" + clockWords(ev.end_time) : "") : "All day";
    return [dayWords, time, REPEAT_WORDS[ev.repeat]].filter(Boolean).join(" · ");
  }
  async function loadEvents() {
    const d = await api("/api/events");
    eventsState.list = d.events || [];
    if (!$("event-date").value) $("event-date").value = d.today;
    $("event-date").min = eventsState.editing ? "" : d.today;
    $("event-list").innerHTML = eventsState.list.map((ev) => `<div class="item msg" data-id="${esc(ev.id)}"><span><b>${esc(ev.title)}</b><small>${esc(eventWhen(ev, d.today))}</small></span><span class="acts"><button type="button" class="ghost edit">Edit</button><button type="button" class="del" title="Delete">✕</button></span></div>`).join("") || '<p class="muted">Nothing added yet.</p>';
  }
  function eventForm(ev) {  // fill the form to change an event, or clear it (ev = null)
    eventsState.editing = ev ? ev.id : null;
    $("event-title").value = ev ? ev.title : "";
    if (ev) $("event-date").value = ev.repeat === "none" ? ev.date : ev.next;
    $("event-date").min = "";
    $("event-time").value = ev ? ev.time : "";
    $("event-end").value = ev ? ev.end_time : "";
    $("event-repeat").value = ev ? ev.repeat : "none";
    $("event-heading").textContent = ev ? "Change this event" : "Add an event";
    $("event-save").textContent = ev ? "Save changes" : "Add event";
    $("event-cancel").classList.toggle("hidden", !ev);
    if (ev) $("event-form").scrollIntoView({ block: "start", behavior: "smooth" });
  }
  $("event-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { title: $("event-title").value, date: $("event-date").value, time: $("event-time").value, end_time: $("event-end").value, repeat: $("event-repeat").value };
    const btn = $("event-save"); btn.disabled = true;
    try {
      if (eventsState.editing) await api(`/api/events/${encodeURIComponent(eventsState.editing)}`, { method: "PUT", json: body });
      else await api("/api/events", { method: "POST", json: body });
      toast(eventsState.editing ? "Saved. The TV shows it within a minute." : "Added. The TV shows it within a minute.");
      eventForm(null);
      await loadEvents();
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });
  $("event-cancel").addEventListener("click", () => { eventForm(null); loadEvents().catch(() => {}); });
  $("event-list").addEventListener("click", async (e) => {
    const row = e.target.closest(".item"); if (!row) return;
    const ev = eventsState.list.find((x) => x.id === row.dataset.id); if (!ev) return;
    if (e.target.closest(".edit")) { eventForm(ev); return; }
    if (!e.target.closest(".del")) return;
    if (ev.repeat !== "none" && !(await confirmAction(`Delete "${ev.title}" and all its repeats?`))) return;
    try { await api(`/api/events/${encodeURIComponent(ev.id)}`, { method: "DELETE" }); if (eventsState.editing === ev.id) eventForm(null); await loadEvents(); } catch (err) { toast(err.message, true); }
  });

  // ---------- to-do --------------------------------------------------------------------------
  async function loadTodo() {
    const env = await api("/api/todo");
    const items = env.data.items;
    $("todo-items").innerHTML = items.map((i) => `
      <li class="${i.done ? "done" : ""}" data-id="${esc(i.id)}">
        <input type="checkbox" ${i.done ? "checked" : ""}>
        <span class="text">${esc(i.text)}</span>
        <button class="del" type="button" title="Delete">✕</button>
      </li>`).join("") || '<li class="muted">Nothing on the list.</li>';
    $("todo-items").querySelectorAll("li[data-id]").forEach((li) => {
      li.querySelector("input").addEventListener("change", async (e) => {
        try { await api(`/api/todo/${li.dataset.id}`, { method: "PATCH", json: { done: e.target.checked } }); loadTodo(); } catch (err) { toast(err.message, true); }
      });
      li.querySelector(".del").addEventListener("click", async () => {
        try { await api(`/api/todo/${li.dataset.id}`, { method: "DELETE" }); loadTodo(); } catch (err) { toast(err.message, true); }
      });
    });
  }
  $("todo-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("todo-input").value.trim();
    if (!text) return;
    try { await api("/api/todo", { method: "POST", json: { text } }); $("todo-input").value = ""; loadTodo(); } catch (err) { toast(err.message, true); }
  });
  $("todo-clear").addEventListener("click", async () => {
    try { await api("/api/todo", { method: "DELETE" }); loadTodo(); } catch (err) { toast(err.message, true); }
  });

  // ---------- packages (17TRACK) ----------------------------------------------------------------
  async function loadPackages() {
    const list = $("pkg-list"), line = $("pkg-status");
    try {
      const env = await api("/api/packages");
      const d = env.data || {};
      line.textContent = d.configured ? "" : "No 17TRACK key yet: add it under Settings → Keys & links.";
      line.classList.toggle("bad", !d.configured);
      const items = d.items || [];
      list.innerHTML = items.length ? items.map((p) => `<div class="item msg" data-number="${esc(p.number)}"><span><b>${esc(p.label || p.number)}</b><small>${esc([p.carrier, p.status_text, p.eta_text, p.last_event, p.last_place].filter(Boolean).join(" · "))}</small><small>${esc(p.number)}</small></span><button type="button" class="del" title="Stop tracking">✕</button></div>`).join("") : '<p class="muted">No packages on the list.</p>';
    } catch (err) { list.innerHTML = `<p class="status bad">${esc(err.message)}</p>`; }
  }
  $("pkg-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("button[type=submit]"); btn.disabled = true;
    try {
      const d = await api("/api/packages", { method: "POST", json: { number: $("pkg-number").value, label: $("pkg-label").value } });
      toast(d.message); $("pkg-number").value = ""; $("pkg-label").value = ""; loadPackages();
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });
  $("pkg-list").addEventListener("click", async (e) => {
    const btn = e.target.closest(".del"); if (!btn) return;
    const number = btn.closest(".item").dataset.number;
    try { await api(`/api/packages/${encodeURIComponent(number)}`, { method: "DELETE" }); loadPackages(); } catch (err) { toast(err.message, true); }
  });

  // ---------- notes + family messages ----------------------------------------------------------
  let notesTimer = null;
  async function loadNotes() {
    const env = await api("/api/notes");
    if (document.activeElement !== $("notes-text")) $("notes-text").value = env.data.text || "";
    loadMessages();
  }
  async function loadMessages() {
    const list = $("msg-list");
    try {
      const items = (await api("/api/messages")).data.items || [];
      list.innerHTML = items.length ? items.map((m) => `<div class="item msg" data-id="${esc(m.id)}"><span><b>${esc(m.text)}</b><small>${esc([m.from, m.expires ? "until " + new Date(m.expires).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }) : "until removed"].filter(Boolean).join(" · "))}</small></span><button type="button" class="del" title="Remove">✕</button></div>`).join("") : '<p class="muted">Nothing on the TV right now.</p>';
    } catch (err) { list.innerHTML = `<p class="status bad">${esc(err.message)}</p>`; }
  }
  try { $("msg-from").value = localStorage.getItem("dashboard_msg_from") || ""; } catch (e) { /* private mode */ }
  $("msg-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("msg-text").value.trim();
    if (!text) { toast("Type a message first.", true); return; }
    const from = $("msg-from").value.trim();
    try { localStorage.setItem("dashboard_msg_from", from); } catch (err) { /* ignore */ }
    try {
      await api("/api/messages", { method: "POST", json: { text, from, ttl: $("msg-ttl").value } });
      $("msg-text").value = "";
      toast("Posted. It's on the TV now.");
      loadMessages();
    } catch (err) { toast(err.message, true); }
  });
  $("msg-list").addEventListener("click", async (e) => {
    const btn = e.target.closest(".del"); if (!btn) return;
    const id = btn.closest(".item").dataset.id;
    try { await api(`/api/messages/${id}`, { method: "DELETE" }); loadMessages(); } catch (err) { toast(err.message, true); }
  });
  $("notes-text").addEventListener("input", () => {
    clearTimeout(notesTimer);
    $("notes-status").textContent = "Typing…";
    notesTimer = setTimeout(async () => {
      try { await api("/api/notes", { method: "PUT", json: { text: $("notes-text").value } }); $("notes-status").textContent = "Saved."; }
      catch (err) { $("notes-status").textContent = "Not saved: " + err.message; }
    }, 1000);
  });

  // ---------- settings -----------------------------------------------------------------------
  const PANEL_LABELS = { alerts: "Severe weather banner", radar: "Radar", stocks: "Stocks", sports: "Sports teams", calendar: "Calendar", todo: "To-do & notes", news: "News ticker", photos: "Photos", nowplaying: "Now playing" };
  function setField(form, name, value) {
    const el = form.querySelector(`[name="${name}"]`);
    if (!el) return;
    if (el.type === "checkbox") el.checked = !!value; else el.value = value ?? "";
  }
  function getField(form, name) {
    const el = form.querySelector(`[name="${name}"]`);
    if (!el) return undefined;
    return el.type === "checkbox" ? el.checked : el.value;
  }
  function row(kind, data = {}) {
    const div = document.createElement("div");
    div.className = "item " + kind;
    if (kind === "cal") div.innerHTML = `<input class="name" placeholder="Name (Work)" value="${esc(data.name)}"><input class="color" type="color" value="${esc(data.color || "#5aa9ff")}"><button type="button" class="del">✕</button><input class="url" placeholder="https://… .ics link" value="${esc(data.url)}">`;
    if (kind === "stock") div.innerHTML = `<input class="sym" placeholder="SPY" value="${esc(data.sym)}" style="text-transform:uppercase"><input class="name" placeholder="Shown as (S&P 500)" value="${esc(data.name)}"><button type="button" class="del">✕</button>`;
    if (kind === "cd") div.innerHTML = `<input class="title" placeholder="Vacation" value="${esc(data.title)}"><input class="date" type="date" value="${esc(data.date)}"><input class="icon" placeholder="🎉" maxlength="4" value="${esc(data.icon)}"><button type="button" class="del">✕</button>`;
    if (kind === "feed") div.innerHTML = `<input class="name" placeholder="NPR" value="${esc(data.name)}"><input class="url" placeholder="https://… /rss.xml" value="${esc(data.url)}"><button type="button" class="del">✕</button>`;
    if (kind === "mk") div.innerHTML = `<span class="sym">${esc(data.symbol)}</span><input class="name" placeholder="Shown as (optional)" value="${esc(data.name)}"><span class="mv"><button type="button" class="up" title="Move up">▲</button><button type="button" class="down" title="Move down">▼</button></span><button type="button" class="del">✕</button>${data.hint ? `<small class="hint">${esc(data.hint)}</small>` : ""}`;
    if (kind === "team") div.innerHTML = `${data.logo ? `<img src="${esc(data.logo)}" alt="">` : "<span></span>"}<span>${esc(data.name || data.team)} <small class="hint">${esc(data.sport)} / ${esc(data.league)} · ${esc(data.team)}</small></span><button type="button" class="del">✕</button>`;
    div.dataset.json = JSON.stringify(data);
    div.querySelector(".del").addEventListener("click", () => { div.remove(); if (kind === "mk") mkRefresh(); });
    if (kind === "mk") {
      div.querySelector(".up").addEventListener("click", () => { if (div.previousElementSibling) div.parentElement.insertBefore(div, div.previousElementSibling); });
      div.querySelector(".down").addEventListener("click", () => { if (div.nextElementSibling) div.parentElement.insertBefore(div.nextElementSibling, div); });
    }
    return div;
  }
  const ADD_TARGET = { calendar: ["calendar-list", "cal"], stock: ["stock-list", "stock"], countdown: ["countdown-list", "cd"], feed: ["feed-list", "feed"] };
  function addRow(listId, kind, data = {}, focus = true) {
    // Append a row, bring it into view and put the cursor in it, so "Add" visibly does something on a phone.
    const r = row(kind, data);
    $(listId).appendChild(r);
    setTimeout(() => { r.scrollIntoView({ block: "center", behavior: "smooth" }); if (focus) { const first = r.querySelector("input"); if (first && !first.value) first.focus(); } }, 50);
    return r;
  }
  document.querySelectorAll("[data-add]").forEach((btn) => btn.addEventListener("click", () => {
    const [listId, kind] = ADD_TARGET[btn.dataset.add];
    addRow(listId, kind, {});
  }));
  const stockSymbols = () => [...$("stock-list").children].map((r) => r.querySelector(".sym").value.trim().toUpperCase()).filter(Boolean);
  const feedUrls = () => [...$("feed-list").children].map((r) => r.querySelector(".url").value.trim()).filter(Boolean);

  // Cards with changes that have not been saved yet. A card is remembered as it was when it was first
  // touched after a load; while any card differs from that, the page is not filled in again (saving one
  // card, or coming back to this tab, used to throw away what was typed in the others).
  const cardsAsLoaded = new Map();
  const cardNow = (form) => { try { return JSON.stringify(collect(form.dataset.section, form)); } catch (err) { return null; } };
  const settingsForms = () => [...document.querySelectorAll("form[data-section]")];
  const unsavedCards = () => settingsForms().filter((f) => cardsAsLoaded.has(f.dataset.section) && cardsAsLoaded.get(f.dataset.section) !== cardNow(f));
  const markUnsaved = () => { const open = unsavedCards(); settingsForms().forEach((f) => f.classList.toggle("unsaved", open.includes(f))); };
  function showSettingsNotes() {  // the parts of the page that are not something you type: warnings, and which keys are set
    const warn = $("settings-warnings");
    warn.textContent = (settings.warnings || []).join("\n");
    warn.classList.toggle("hidden", !(settings.warnings || []).length);
    document.querySelectorAll("[data-secret]").forEach((el) => { const s = settings.secrets[el.dataset.secret]; el.textContent = s && s.set ? `currently: ${s.hint}` : "not set"; });
  }
  async function loadSettings() {
    const fresh = await api("/api/settings");
    if (settings && unsavedCards().length) { settings = { ...settings, warnings: fresh.warnings, secrets: fresh.secrets }; showSettingsNotes(); markUnsaved(); return; }
    settings = fresh;
    cardsAsLoaded.clear();
    settingsForms().forEach((f) => f.classList.remove("unsaved"));
    const c = settings.config;
    showSettingsNotes();
    $("tz-list").innerHTML = settings.timezones.map((t) => `<option value="${esc(t)}">`).join("");
    const forms = Object.fromEntries([...document.querySelectorAll("form[data-section]")].map((f) => [f.dataset.section, f]));
    const f = forms.location;
    setField(f, "location.name", c.location.name); setField(f, "location.lat", c.location.lat); setField(f, "location.lon", c.location.lon);
    setField(f, "location.timezone", c.location.timezone); setField(f, "units", c.units); setField(f, "clock_24h", c.clock_24h);
    setField(forms.panels, "clock.style", (c.clock || {}).style || "led");
    $("panel-checks").innerHTML = Object.keys(PANEL_LABELS).map((k) => `<label class="check"><input type="checkbox" name="panels.${k}" ${c.panels[k] !== false ? "checked" : ""}> ${esc(PANEL_LABELS[k])}</label>`).join("");
    const w = forms.weather;
    setField(w, "weather.hourly_hours", c.weather.hourly_hours); setField(w, "weather.forecast_days", c.weather.forecast_days);
    setField(w, "weather.air_quality", c.weather.air_quality); setField(w, "weather.alerts", c.weather.alerts);
    setField(w, "weather.takeover", c.weather.takeover); setField(w, "weather.takeover_minutes", c.weather.takeover_minutes); setField(w, "weather.takeover_sound", c.weather.takeover_sound);
    const ca = forms.chronalert;
    for (const k of ["mode", "open_mode", "url", "show_seconds", "photo_seconds", "app_path"]) setField(ca, "chronalert." + k, c.chronalert[k]);
    loadChron();
    setField(forms.globe, "globe.enabled", c.globe.enabled); setField(forms.globe, "globe.port", c.globe.port);
    loadGlobe();
    loadCameras();
    setField(w, "radar.zoom", c.radar.zoom); setField(w, "radar.provider", c.radar.provider);
    if (c.roads) { setField(w, "roads.show", c.roads.show); setField(w, "roads.miles", c.roads.miles); setField(w, "roads.ticker", c.roads.ticker); }
    $("calendar-list").replaceChildren(...c.calendars.map((x) => row("cal", x)));
    setField(forms.calendars, "calendar.days_ahead", c.calendar.days_ahead);
    setField(forms.calendars, "calendar.family_view", c.calendar.family_view || "month"); setField(forms.calendars, "calendar.week_start", c.calendar.week_start || "sunday");
    $("stock-list").replaceChildren(...Object.entries(c.stocks.symbols).map(([sym, name]) => row("stock", { sym, name })));
    setField(forms.scores, "scores.high_schools", (c.scores.high_schools || []).join(", "));
    api("/api/scores/leagues").then((d) => { $("league-checks").innerHTML = d.all.map((l) => `<label class="check"><input type="checkbox" name="scores.${esc(l.key)}" ${(c.scores.leagues || []).includes(l.key) ? "checked" : ""}> ${esc(l.label)}</label>`).join(""); }).catch(() => {});
    $("team-list").replaceChildren(...c.sports.teams.map((t) => row("team", t)));
    $("countdown-list").replaceChildren(...c.countdowns.map((x) => row("cd", x)));
    $("feed-list").replaceChildren(...c.news.feeds.map((x) => row("feed", x)));
    renderStockPicks();
    if (feedCatalog.length) renderFeedCatalog(); else loadFeedCatalog();
    loadTeamStatus();
    const p = forms.photos;
    setField(p, "photos.fit", c.photos.fit || "fit");
    for (const k of ["aic", "met", "cma"]) setField(p, "photos.art_sources." + k, (c.photos.art_sources || ["aic", "met", "cma"]).includes(k));
    setField(p, "photos.captions", c.photos.captions !== false); setField(p, "photos.memories", c.photos.memories !== false);
    setField(p, "photos.art", c.photos.art !== false); setField(p, "photos.art_modern", c.photos.art_modern !== false); setField(p, "photos.art_every", c.photos.art_every || 4); setField(p, "photos.artists", (c.photos.artists || []).join(", "));
    setField(forms.news, "news.quotes", c.news.quotes !== false); setField(forms.news, "news.quote_every", c.news.quote_every || 4);
    const mkc = c.markets || {};
    $("mk-list").replaceChildren(...(mkc.symbols || []).map((x) => row("mk", x)));
    const tms = [...document.querySelectorAll(".mk-time")];
    tms.forEach((el, i) => { el.value = (mkc.times || [])[i] || ""; });
    $("mk-auto").textContent = (mkc.auto_times || []).map((t) => { const [h, m] = t.split(":").map(Number); return new Date(2000, 0, 1, h, m).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }); }).join(", ");
    setField(forms.markets, "markets.seconds", mkc.seconds || 12); setField(forms.markets, "markets.headlines", mkc.headlines !== false);
    mkRefresh(); if (!mkPresets.length) loadMkPresets();
    setField(forms.news, "news.video", c.news.video || "off"); setField(forms.news, "news.page_images", c.news.page_images !== false);
    const pg = c.pages || {};
    setField(forms.pages, "pages.cycle", pg.cycle !== false); setField(forms.pages, "pages.seconds", pg.seconds || 60);
    $("pages-list").querySelectorAll("input").forEach((i) => { i.checked = (pg.list || []).includes(i.value); });
    setField(p, "photos.seconds_per_photo", c.photos.seconds_per_photo); setField(p, "photos.order", c.photos.order);
    setField(p, "photos.max_upload_mb", c.photos.max_upload_mb); setField(p, "todo.max_items", c.todo.max_items);
    const d = forms.display;
    for (const k of ["screen_off", "screen_on", "dim_from", "dim_level", "night_mode", "night_from", "night_to", "reload_at", "control", "start_at_login", "locked_kiosk", "stop_idle_lock", "text_size"]) setField(d, "display." + k, c.display[k]);
    setField(d, "display.safe_edge", String(Number(c.display.safe_edge) || 0));
    if (d.querySelector('[name="display.safe_edge"]').value === "") {  // a hand-typed amount that is not on the list: show it rather than lose it
      const sel = d.querySelector('[name="display.safe_edge"]'), opt = document.createElement("option");
      opt.value = String(Number(c.display.safe_edge)); opt.textContent = `${Number(c.display.safe_edge)}%`; sel.appendChild(opt); sel.value = opt.value;
    }
  }

  function collect(section, form) {
    const g = (n) => getField(form, n);
    switch (section) {
      case "location": return { config: { location: { name: g("location.name"), lat: Number(g("location.lat")), lon: Number(g("location.lon")), timezone: g("location.timezone") }, units: g("units"), clock_24h: g("clock_24h") } };
      case "panels": return { config: { panels: Object.fromEntries(Object.keys(PANEL_LABELS).map((k) => [k, g("panels." + k)])), clock: { style: g("clock.style") } } };
      case "weather": return { config: { weather: { hourly_hours: Number(g("weather.hourly_hours")), forecast_days: Number(g("weather.forecast_days")), air_quality: g("weather.air_quality"), alerts: g("weather.alerts"), takeover: g("weather.takeover"), takeover_minutes: Number(g("weather.takeover_minutes")), takeover_sound: g("weather.takeover_sound") }, radar: { zoom: Number(g("radar.zoom")), provider: g("radar.provider") }, roads: { show: g("roads.show"), miles: Number(g("roads.miles")), ticker: g("roads.ticker") } } };
      case "chronalert": return { config: { chronalert: { mode: g("chronalert.mode"), open_mode: g("chronalert.open_mode"), url: g("chronalert.url"), show_seconds: Number(g("chronalert.show_seconds")), photo_seconds: Number(g("chronalert.photo_seconds")), app_path: g("chronalert.app_path") } } };
      case "globe": return { config: { globe: { enabled: g("globe.enabled"), port: Number(g("globe.port")) } } };
      case "calendars": return { config: { calendars: [...$("calendar-list").children].map((r) => ({ name: r.querySelector(".name").value, url: r.querySelector(".url").value, color: r.querySelector(".color").value })), calendar: { days_ahead: Number(g("calendar.days_ahead")), family_view: g("calendar.family_view"), week_start: g("calendar.week_start") } } };
      case "stocks": return { config: { stocks: { symbols: Object.fromEntries([...$("stock-list").children].map((r) => [r.querySelector(".sym").value.trim().toUpperCase(), r.querySelector(".name").value.trim()]).filter(([s]) => s)) } } };
      case "sports": return { config: { sports: { teams: [...$("team-list").children].map((r) => JSON.parse(r.dataset.json)) } } };
      case "scores": return { config: { scores: { leagues: [...form.querySelectorAll('input[type=checkbox]:checked')].map((i) => i.name.replace(/^scores\./, "")), high_schools: g("scores.high_schools").split(",").map((x) => x.trim()).filter(Boolean) } } };
      case "countdowns": return { config: { countdowns: [...$("countdown-list").children].map((r) => ({ title: r.querySelector(".title").value, date: r.querySelector(".date").value, icon: r.querySelector(".icon").value })) } };
      case "news": return { config: { news: { feeds: [...$("feed-list").children].map((r) => ({ name: r.querySelector(".name").value, url: r.querySelector(".url").value })), quotes: g("news.quotes"), quote_every: Number(g("news.quote_every")), video: g("news.video"), page_images: g("news.page_images") } } };
      case "markets": return { config: { markets: { symbols: [...$("mk-list").children].map((r) => ({ symbol: JSON.parse(r.dataset.json).symbol, name: r.querySelector(".name").value.trim() })), times: [...document.querySelectorAll(".mk-time")].map((el) => el.value).filter(Boolean), seconds: Number(g("markets.seconds")), headlines: g("markets.headlines") } } };
      case "pages": return { config: { pages: { cycle: g("pages.cycle"), seconds: Number(g("pages.seconds")), list: ["home", ...[...$("pages-list").querySelectorAll("input:checked")].map((i) => i.value)] } } };
      case "photos": return { config: { photos: { seconds_per_photo: Number(g("photos.seconds_per_photo")), order: g("photos.order"), max_upload_mb: Number(g("photos.max_upload_mb")), fit: g("photos.fit"), art: g("photos.art"), art_every: Number(g("photos.art_every")), artists: g("photos.artists"), art_sources: ["aic", "met", "cma"].filter((k) => g("photos.art_sources." + k)), art_modern: g("photos.art_modern"), captions: g("photos.captions"), memories: g("photos.memories") }, todo: { max_items: Number(g("todo.max_items")) } } };
      case "display": return { config: { display: { screen_off: g("display.screen_off"), screen_on: g("display.screen_on"), dim_from: g("display.dim_from"), dim_level: g("display.dim_level"), night_mode: g("display.night_mode"), night_from: g("display.night_from"), night_to: g("display.night_to"), reload_at: g("display.reload_at"), control: g("display.control"), start_at_login: g("display.start_at_login"), locked_kiosk: g("display.locked_kiosk"), stop_idle_lock: g("display.stop_idle_lock"), text_size: g("display.text_size"), safe_edge: Number(g("display.safe_edge")) || 0 } } };
      case "secrets": return { secrets: Object.fromEntries(["FINNHUB_API_KEY", "OUTLOOK_ICS_URL", "SPOTIFY_CLIENT_ID", "TRACK17_API_KEY", "CLOUDFLARE_TUNNEL_TOKEN", "DASHBOARD_PIN"].map((k) => [k, g(k)])) };
    }
    return {};
  }
  settingsForms().forEach((form) => {
    const remember = () => { if (!cardsAsLoaded.has(form.dataset.section)) cardsAsLoaded.set(form.dataset.section, cardNow(form)); };
    for (const kind of ["focusin", "pointerdown", "keydown"]) form.addEventListener(kind, remember, true);
    for (const kind of ["input", "change", "click"]) form.addEventListener(kind, () => setTimeout(markUnsaved, 0));
  });
  document.querySelectorAll("form[data-section]").forEach((form) => form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    try {
      const body = collect(form.dataset.section, form);
      const r = await api("/api/settings", { method: "PUT", json: body });
      if (body.secrets && body.secrets.DASHBOARD_PIN) $("no-pin").classList.add("hidden");
      form.querySelectorAll('input[type=text][name]').forEach((el) => { if (form.dataset.section === "secrets") el.value = ""; });
      cardsAsLoaded.delete(form.dataset.section);  // this card is saved
      const others = unsavedCards().length;
      toast((r.autostart ? `Saved. ${r.autostart}.` : "Saved. The dashboard updates by itself.") + (others ? ` ${others === 1 ? "One other card still has" : `${others} other cards still have`} changes that are not saved.` : ""));
      await loadSettings();
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  }));
  $("clear-pin").addEventListener("click", async () => {
    if (!(await confirmAction("Remove the PIN? Anyone on your Wi-Fi can then change settings."))) return;
    try { await api("/api/settings", { method: "PUT", json: { secrets: { DASHBOARD_PIN: "__clear__" } } }); toast("PIN removed"); $("no-pin").classList.remove("hidden"); loadSettings(); } catch (err) { toast(err.message, true); }
  });
  $("zip-lookup").addEventListener("click", async () => {
    const zip = $("zip").value.trim();
    try {
      const d = await api(`/api/zip/${encodeURIComponent(zip)}`);
      const f = document.querySelector('form[data-section="location"]');
      setField(f, "location.name", d.name); setField(f, "location.lat", d.lat); setField(f, "location.lon", d.lon); setField(f, "location.timezone", d.timezone);
      toast(`Found ${d.name}. Press Save.`);
    } catch (err) { toast(err.message, true); }
  });
  async function loadTeamStatus() {
    // Say so when a saved team could not be loaded, instead of it silently missing from the TV.
    const line = $("team-status");
    try {
      const r = await fetch("/api/sports", { cache: "no-store" });
      if (r.status === 404) { line.textContent = ""; return; }
      const d = await r.json();
      const data = d.data || {};
      const names = (data.teams || []).map((t) => t.short || t.name).join(", ");
      const errs = (data.errors || []).map((e) => `could not load team ${e}`);
      if (!d.ok) errs.push(d.error || "sports feed not loaded yet");
      line.textContent = [names ? `Loaded: ${names}.` : "", ...errs].filter(Boolean).join(" ");
      line.classList.toggle("bad", errs.length > 0);
    } catch (e) { line.textContent = ""; }
  }
  async function searchTeam() {
    const q = $("team-search").value.trim();
    if (q.length < 2) return;
    $("team-results").textContent = "Searching…";
    try {
      const d = await api(`/api/sports/search?q=${encodeURIComponent(q)}`);
      $("team-results").innerHTML = d.teams.length ? "" : "No teams found.";
      for (const t of d.teams) {
        const b = document.createElement("button"); b.type = "button";
        b.innerHTML = `${t.logo ? `<img src="${esc(t.logo)}" alt="">` : ""}<span>${esc(t.name)} <small class="hint">${esc(t.sport)} / ${esc(t.league)}</small></span>`;
        b.addEventListener("click", () => {
          const key = (x) => `${x.sport}/${x.league}/${x.team}`;
          const have = [...$("team-list").children].some((r) => { const x = JSON.parse(r.dataset.json); return key(x) === key(t) || (x.name && t.name && x.name.toLowerCase() === t.name.toLowerCase()); });
          if (!have) $("team-list").appendChild(row("team", t));
          $("team-results").innerHTML = ""; $("team-search").value = "";
          toast(have ? "That team is already on the list." : "Team added. Press Save.");
        });
        $("team-results").appendChild(b);
      }
    } catch (err) { $("team-results").textContent = err.message; }
  }
  $("team-search-btn").addEventListener("click", searchTeam);
  $("team-search").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); searchTeam(); } });

  // ---------- stocks: search Finnhub, quick picks ----------------------------------------------
  const STOCK_PICKS = [["SPY", "S&P 500"], ["DIA", "Dow Jones"], ["QQQ", "Nasdaq 100"], ["VTI", "Total Market"], ["AAPL", "Apple"], ["MSFT", "Microsoft"], ["NVDA", "Nvidia"], ["AMZN", "Amazon"], ["GOOGL", "Alphabet"], ["META", "Meta"], ["TSLA", "Tesla"], ["BRK.B", "Berkshire"]];
  function addStock(sym, name) {
    sym = sym.trim().toUpperCase();
    if (stockSymbols().includes(sym)) { toast(`${sym} is already on the list.`); return false; }
    addRow("stock-list", "stock", { sym, name }, false);
    toast(`${sym} added. Press Save.`);
    renderStockPicks();
    return true;
  }
  function renderStockPicks() {
    const have = stockSymbols();
    $("stock-picks").replaceChildren(...STOCK_PICKS.map(([sym, name]) => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = sym; b.title = name;
      b.classList.toggle("have", have.includes(sym));
      b.addEventListener("click", () => addStock(sym, name));
      return b;
    }));
  }
  async function searchStock() {
    const q = $("stock-search").value.trim();
    if (!q) return;
    $("stock-results").textContent = "Searching…";
    try {
      const d = await api(`/api/stocks/search?q=${encodeURIComponent(q)}`);
      $("stock-results").innerHTML = d.results.length ? "" : "Nothing found. Try the company's name or its ticker.";
      const have = stockSymbols();
      for (const r of d.results) {
        const b = document.createElement("button"); b.type = "button";
        b.classList.toggle("have", have.includes(r.symbol));
        b.innerHTML = `<span><b>${esc(r.symbol)}</b> ${esc(r.full_name || r.name)} <small class="hint">${esc(r.type || "")}</small></span><span class="add">${have.includes(r.symbol) ? "added" : "+ Add"}</span>`;
        b.addEventListener("click", () => { if (addStock(r.symbol, r.name)) { $("stock-results").innerHTML = ""; $("stock-search").value = ""; } });
        $("stock-results").appendChild(b);
      }
    } catch (err) { $("stock-results").textContent = err.message; }
  }
  $("stock-search-btn").addEventListener("click", searchStock);
  $("stock-search").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); searchStock(); } });
  $("stock-list").addEventListener("input", renderStockPicks);

  // ---------- news: catalogue + feed finder ----------------------------------------------------
  let feedCatalog = [], feedGroup = "";
  function addFeed(name, url) {
    if (feedUrls().includes(url)) { toast(`${name} is already on the list.`); return false; }
    addRow("feed-list", "feed", { name, url }, false);
    toast(`${name} added. Press Save.`);
    renderFeedCatalog();
    return true;
  }
  function renderFeedCatalog() {
    const have = feedUrls();
    $("feed-groups").replaceChildren(...feedCatalog.map((g) => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = g.group;
      b.classList.toggle("active", g.group === feedGroup);
      b.addEventListener("click", () => { feedGroup = g.group === feedGroup ? "" : g.group; renderFeedCatalog(); });
      return b;
    }));
    const g = feedCatalog.find((x) => x.group === feedGroup);
    $("feed-catalog").replaceChildren(...(g ? g.feeds : []).map((f) => {
      const b = document.createElement("button"); b.type = "button";
      const got = have.includes(f.url);
      b.classList.toggle("have", got);
      b.innerHTML = `<span>${esc(f.name)}</span><span class="add">${got ? "added" : "+ Add"}</span>`;
      b.addEventListener("click", () => addFeed(f.name, f.url));
      return b;
    }));
  }
  async function loadFeedCatalog() {
    try { feedCatalog = (await api("/api/news/catalog")).groups; renderFeedCatalog(); } catch (e) { /* page still works without it */ }
  }
  async function findFeed() {
    const q = $("feed-find").value.trim();
    if (!q) return;
    $("feed-found").textContent = "Looking for a feed…";
    try {
      const d = await api(`/api/news/find?url=${encodeURIComponent(q)}`);
      const b = document.createElement("button"); b.type = "button";
      b.innerHTML = `<span><b>${esc(d.name || q)}</b><small class="hint">${esc(d.sample || "")}</small><small class="hint">${esc(d.url)}</small></span><span class="add">+ Add</span>`;
      b.addEventListener("click", () => { if (addFeed(d.name || q, d.url)) { $("feed-found").innerHTML = ""; $("feed-find").value = ""; } });
      $("feed-found").replaceChildren(b);
    } catch (err) { $("feed-found").textContent = err.message; }
  }
  $("feed-find-btn").addEventListener("click", findFeed);
  $("feed-find").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findFeed(); } });
  $("feed-list").addEventListener("input", renderFeedCatalog);

  // ---------- markets page: search, quick add, the list --------------------------------------------
  let mkPresets = [], mkGroup = "", mkMax = 50;
  const mkSymbols = () => [...$("mk-list").children].map((r) => JSON.parse(r.dataset.json).symbol);
  function mkRefresh() {
    const n = mkSymbols().length;
    $("mk-count").textContent = `(${n} of ${mkMax})`;
    renderMkPresets();
  }
  function mkAdd(symbol, name, hint) {
    const have = mkSymbols();
    if (have.includes(symbol)) { toast(`${symbol} is already on the list.`); return false; }
    if (have.length >= mkMax) { toast(`The list is full (${mkMax}). Remove one first.`, true); return false; }
    addRow("mk-list", "mk", { symbol, name: name || "", hint: hint || "" }, false);
    toast(`${name || symbol} added. Press Save.`);
    mkRefresh();
    return true;
  }
  function renderMkPresets() {
    const have = mkSymbols();
    $("mk-groups").replaceChildren(...mkPresets.map((g) => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = g.group;
      b.classList.toggle("active", g.group === mkGroup);
      b.addEventListener("click", () => { mkGroup = g.group === mkGroup ? "" : g.group; renderMkPresets(); });
      return b;
    }));
    const g = mkPresets.find((x) => x.group === mkGroup);
    $("mk-preset").replaceChildren(...(g ? g.items : []).map(([sym, name]) => {
      const b = document.createElement("button"); b.type = "button";
      const got = have.includes(sym);
      b.classList.toggle("have", got);
      b.innerHTML = `<span>${esc(name)} <small class="hint">${esc(sym)}</small></span><span class="add">${got ? "added" : "+ Add"}</span>`;
      b.addEventListener("click", () => mkAdd(sym, name));
      return b;
    }));
  }
  async function loadMkPresets() {
    try { const d = await api("/api/markets/presets"); mkPresets = d.groups; mkMax = d.max || 50; mkRefresh(); } catch (e) { /* the search still works */ }
  }
  async function mkFind() {
    const q = $("mk-find").value.trim();
    if (!q) return;
    $("mk-found").textContent = "Searching…";
    try {
      const d = await api(`/api/markets/search?q=${encodeURIComponent(q)}`);
      if (!d.results.length) { $("mk-found").textContent = "Nothing found. Try another name, or the exact symbol."; return; }
      const have = mkSymbols();
      $("mk-found").replaceChildren(...d.results.map((r) => {
        const b = document.createElement("button"); b.type = "button";
        const got = have.includes(r.symbol);
        b.classList.toggle("have", got);
        b.innerHTML = `<span><b>${esc(r.symbol)}</b> ${esc(r.name)}<small class="hint">${esc([r.type, r.exchange].filter(Boolean).join(" · "))}</small></span><span class="add">${got ? "added" : "+ Add"}</span>`;
        b.addEventListener("click", () => { if (mkAdd(r.symbol, "", [r.name, r.type].filter(Boolean).join(" · "))) b.classList.add("have"); });
        return b;
      }));
    } catch (err) { $("mk-found").textContent = err.message; }
  }
  $("mk-find-btn").addEventListener("click", mkFind);
  $("mk-find").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); mkFind(); } });
  $("mk-update").addEventListener("click", async () => {
    $("mk-status").textContent = "Updating… (up to a minute with a long list)";
    try {
      const env = await api("/api/markets/update", { method: "POST" });
      const d = env.data || {};
      $("mk-status").textContent = env.ok ? `Updated: ${(d.items || []).length} symbols${(d.missing || []).length ? `; couldn't get ${d.missing.map((m) => m.symbol).join(", ")}` : ""}.` : `Not updated: ${env.error || "unknown error"}`;
    } catch (err) { $("mk-status").textContent = err.message; }
  });

  // ---------- scores tab -----------------------------------------------------------------------
  const scoresState = { league: "", leagues: [], timer: null };
  function fmtGameTime(iso) { const d = new Date(iso); const today = new Date().toDateString() === d.toDateString(); const t = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }); return today ? t : `${d.toLocaleDateString("en-US", { weekday: "short" })} ${t}`; }
  function gameRow(g) {
    const side = (t, opp) => { const won = g.state === "post" && t.winner, lost = g.state === "post" && !t.winner && opp.winner; return `<div class="team${won ? " winner" : ""}${lost ? " lost" : ""}">${t.logo ? `<img src="${esc(t.logo)}" alt="">` : ""}${t.rank ? `<span class="rank">${t.rank}</span>` : ""}<span class="nm">${esc(t.name)}</span><span class="rec">${esc(t.record)}</span>${g.state === "in" && g.situation && g.situation.possession === t.id ? '<span class="poss">●</span>' : ""}</div><div class="sc">${g.state === "pre" ? "" : (t.score ?? "")}</div>`; };
    const noTime = g.state === "pre" && (g.time_tbd || /T00:00:00$/.test(g.date || ""));  // a day but no start time yet: never "12:00 AM"
    const gameDay = () => { const d = new Date(g.date); return new Date().toDateString() === d.toDateString() ? "" : d.toLocaleDateString("en-US", { weekday: "short" }); };
    const when = esc(noTime ? [gameDay(), !g.time_tbd && g.detail ? g.detail : "Time not set yet"].filter(Boolean).join(" · ") : g.state === "pre" ? fmtGameTime(g.date) : g.detail);
    const extra = g.state === "in" && g.situation && g.situation.down ? ` · ${esc(g.situation.down)}` : g.state === "pre" && g.odds ? ` · ${esc(g.odds)}` : "";
    return `<div class="game ${g.state === "in" ? "live" : ""}${g.mine ? " mine" : ""}">${side(g.away, g.home)}${side(g.home, g.away)}<div class="status"><span class="when">${when}${extra}</span><span>${esc(g.tv || "")}</span></div></div>`;
  }
  async function loadScores() {
    clearInterval(scoresState.timer);
    if (!scoresState.leagues.length) { scoresState.leagues = (await api("/api/scores/leagues")).leagues; scoresState.league = scoresState.league || "all"; }
    const chips = [{ key: "all", label: "All" }, ...scoresState.leagues];
    $("scores-chips").replaceChildren(...chips.map((l) => { const b = document.createElement("button"); b.type = "button"; b.textContent = l.label; b.classList.toggle("active", l.key === scoresState.league); b.addEventListener("click", () => { scoresState.league = l.key; loadScores(); }); return b; }));
    const d = await api(`/api/scores?league=${encodeURIComponent(scoresState.league)}`);
    let html = "";
    if (scoresState.league === "all") {
      const mine = d.games.filter((g) => g.mine);
      if (mine.length) html += `<h3>Your teams</h3>` + mine.map(gameRow).join("");
      for (const sec of d.sections || []) { const gs = d.games.filter((g) => g.league === sec.key && !g.mine); if (gs.length) html += `<h3>${esc(sec.label)}</h3>` + gs.map(gameRow).join(""); }
      if (!html) html = '<div class="muted">No games today in any league.</div>';
    } else html = d.games.length ? d.games.map(gameRow).join("") : `<div class="muted">${esc(d.note || "No games today.")}</div>`;
    $("scores-list").innerHTML = html;
    $("scores-count").textContent = [d.week ? `week ${d.week}` : "", d.live ? `${d.live} live` : ""].filter(Boolean).join(" · ");
    scoresState.timer = setInterval(() => { if (location.hash === "#scores") loadScores().catch(() => {}); }, 30000);
  }

  // ---------- ChronAlert: find the app, start it with the computer -----------------------------
  let chronApp = null;
  const chronPathField = () => document.querySelector('form[data-section="chronalert"] [name="chronalert.app_path"]');
  async function loadChron() {
    const line = $("chron-status");
    try {
      chronApp = await api("/api/chronalert/app");
      const parts = [];
      parts.push(chronApp.reachable ? `ChronAlert is running at ${chronApp.url}` : "ChronAlert is not running.");
      if (chronApp.autostart) parts.push(chronApp.service_running ? "The dashboard computer starts it automatically." : "Autostart is on but the service is not running yet.");
      else if (!chronApp.app_path && !chronApp.found_path) parts.push("Its AppImage was not found: download it from chronalert.com/download into ~/Applications.");
      line.textContent = parts.join(" ");
      line.classList.toggle("bad", !chronApp.reachable);
      $("chron-autostart").textContent = chronApp.autostart ? "Stop starting ChronAlert with the dashboard" : "Start ChronAlert with the dashboard";
      const path = chronPathField();
      if (!path.value && (chronApp.app_path || chronApp.found_path)) path.value = chronApp.app_path || chronApp.found_path;
    } catch (err) { line.textContent = err.message; }
  }
  $("chron-find").addEventListener("click", async () => {
    await loadChron();
    const path = chronPathField();
    if (chronApp && chronApp.found_path) { path.value = chronApp.found_path; toast("Found it. Press Save, or start it right away."); }
    else toast("No ChronAlert AppImage found in ~/Applications, ~/Downloads or your home folder.", true);
  });
  $("chron-recheck").addEventListener("click", loadChron);
  $("chron-autostart").addEventListener("click", async () => {
    const btn = $("chron-autostart"); btn.disabled = true;
    try {
      const on = !(chronApp && chronApp.autostart);
      const d = await api("/api/chronalert/autostart", { method: "POST", json: { on, app_path: chronPathField().value.trim() } });
      toast(d.message);
      setTimeout(loadChron, 2500);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });

  // ---------- God's Eye View globe: install it, start it with the computer --------------------
  let globeApp = null, globePoll = null;
  let globeSeenInstall = null;
  async function loadGlobe() {
    const line = $("globe-status"), log = $("globe-log");
    try {
      globeApp = await api("/api/globe/app");
      const inst = globeApp.install || {};
      const parts = [];
      if (inst.running) parts.push("Installing…");
      else if (!globeApp.installed) parts.push("Not installed yet.");
      else parts.push(globeApp.reachable ? `The globe is running on port ${globeApp.port}.` : "Installed, but not running.");
      if (globeApp.installed && globeApp.node_version) parts.push(`Node.js ${globeApp.node_version}.`);
      if (globeApp.autostart) parts.push(globeApp.service_running ? "The dashboard computer starts it automatically." : "Autostart is on but the service is not running yet.");
      line.textContent = parts.join(" ");
      line.classList.toggle("bad", !inst.running && !globeApp.reachable);
      $("globe-install").textContent = globeApp.installed ? "Update God's Eye View" : "Install God's Eye View";
      $("globe-install").disabled = !!inst.running;
      $("globe-autostart").textContent = globeApp.autostart ? "Stop starting the globe with the dashboard" : "Start the globe with the dashboard";
      const show = inst.running || (inst.log && inst.log.length && inst.finished && Date.now() / 1000 - inst.finished < 600);
      log.classList.toggle("hidden", !show);
      if (show) { log.textContent = inst.log.join("\n"); log.scrollTop = log.scrollHeight; }
      clearTimeout(globePoll);
      if (inst.running) globePoll = setTimeout(loadGlobe, 3000);
      else if (inst.finished && inst.exit_code === 0 && !globeApp.enabled && globeSeenInstall !== inst.finished) {
        globeSeenInstall = inst.finished;  // once per install: with the button switched off again this used to reload the page for ever
        setTimeout(() => loadSettings().catch(() => {}), 1500);  // the install flips the TV button on
      }
    } catch (err) { line.textContent = err.message; }
  }
  $("globe-install").addEventListener("click", async () => {
    const btn = $("globe-install"); btn.disabled = true;
    try { const d = await api("/api/globe/install", { method: "POST", json: {} }); toast(d.message); setTimeout(loadGlobe, 1000); }
    catch (err) { toast(err.message, true); btn.disabled = false; }
  });
  $("globe-recheck").addEventListener("click", loadGlobe);
  $("globe-autostart").addEventListener("click", async () => {
    const btn = $("globe-autostart"); btn.disabled = true;
    try {
      const on = !(globeApp && globeApp.autostart);
      const d = await api("/api/globe/autostart", { method: "POST", json: { on } });
      toast(d.message);
      setTimeout(loadGlobe, 2500);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });

  // ---------- cameras: install the bridge, list the cameras ------------------------------------------
  let camSetup = null, camPoll = null;
  function camRow(c = {}) {
    const div = document.createElement("div");
    div.className = "item cam";
    div.innerHTML = `
      <input class="name" placeholder="Name (Front yard)" maxlength="30" value="${esc(c.name || "")}">
      <select class="kind"><option value="battery">Battery (Argus)</option><option value="wired">Plugged in (E1)</option></select>
      <button type="button" class="del" title="Remove">✕</button>
      <input class="uid" placeholder="UID (Device info), e.g. 95270000ABCDEFGH" value="${esc(c.uid || "")}" autocapitalize="characters">
      <input class="address" placeholder="IP address, e.g. 192.168.1.60" value="${esc(c.address || "")}" inputmode="decimal">
      <input class="username" placeholder="Username" value="${esc(c.username || "admin")}" autocapitalize="off">
      <input class="password" type="password" placeholder="${c.password_set ? "Password saved (type to change)" : "Camera password"}" autocomplete="new-password">
      <label class="check"><input class="popup" type="checkbox"${c.popup ? " checked" : ""}> Pop up full-screen when it detects motion (battery cameras)</label>`;
    const kind = div.querySelector(".kind");
    kind.value = c.kind || "battery";
    const sync = () => { const b = kind.value === "battery"; div.classList.toggle("battery", b); div.classList.toggle("wired", !b); };
    kind.addEventListener("change", sync); sync();
    div.querySelector(".del").addEventListener("click", () => div.remove());
    return div;
  }
  async function loadCameras() {
    const line = $("cam-status"), log = $("cam-log");
    try {
      camSetup = await api("/api/cameras/setup");
      const inst = camSetup.install || {};
      const n = camSetup.cameras.length;
      let txt;
      if (inst.running) txt = "Building the camera bridge…";
      else if (!camSetup.installed) txt = "The camera bridge isn't installed yet.";
      else txt = `Camera bridge ${camSetup.version || ""} installed. ` + (!n ? "Add your cameras below." : camSetup.bridge_ok ? `Running with ${n} camera${n === 1 ? "" : "s"}.` : "It isn't answering yet (it restarts in a few seconds after a save).");
      line.textContent = txt;
      line.classList.toggle("bad", !inst.running && (!camSetup.installed || (n && !camSetup.bridge_ok)));
      $("cam-install").textContent = camSetup.installed ? "Rebuild the camera bridge" : "Install the camera bridge";
      $("cam-install").disabled = !!inst.running;
      const show = inst.running || (inst.log && inst.log.length && inst.finished && Date.now() / 1000 - inst.finished < 900);
      log.classList.toggle("hidden", !show);
      if (show) { log.textContent = inst.log.join("\n"); log.scrollTop = log.scrollHeight; }
      if (!$("cam-list").dataset.loaded) {
        $("cam-list").replaceChildren(...camSetup.cameras.map(camRow));
        $("cam-popup-secs").value = camSetup.popup_seconds || 30;
        $("cam-list").dataset.loaded = "1";
      }
      clearTimeout(camPoll);
      if (inst.running) camPoll = setTimeout(loadCameras, 3000);
    } catch (err) { line.textContent = err.message; }
  }
  $("cam-add").addEventListener("click", () => {
    if ($("cam-list").children.length >= 8) { toast("Up to 8 cameras.", true); return; }
    const r = camRow({ kind: "battery", username: "admin" });
    $("cam-list").appendChild(r);
    setTimeout(() => { r.scrollIntoView({ block: "center", behavior: "smooth" }); r.querySelector(".name").focus(); }, 50);
  });
  $("cam-save").addEventListener("click", async () => {
    const btn = $("cam-save"); btn.disabled = true;
    const list = [...$("cam-list").children].map((r) => ({
      name: r.querySelector(".name").value.trim(), kind: r.querySelector(".kind").value,
      uid: r.querySelector(".uid").value.trim(), address: r.querySelector(".address").value.trim(),
      username: r.querySelector(".username").value.trim(), password: r.querySelector(".password").value, popup: r.querySelector(".popup").checked,
    }));
    try {
      const d = await api("/api/cameras/setup", { method: "PUT", json: { list, popup_seconds: Number($("cam-popup-secs").value) || 30 } });
      toast(d.message);
      $("cam-list").dataset.loaded = "";
      setTimeout(loadCameras, 1500);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });
  $("cam-install").addEventListener("click", async () => {
    const btn = $("cam-install"); btn.disabled = true;
    try { const d = await api("/api/cameras/install", { method: "POST", json: {} }); toast(d.message); setTimeout(loadCameras, 1000); }
    catch (err) { toast(err.message, true); btn.disabled = false; }
  });
  $("cam-recheck").addEventListener("click", loadCameras);

  // ---------- music --------------------------------------------------------------------------
  let musicState = { playing: false, volume: 50, tab: "playlists", lib: null };
  async function loadMusic() {
    const d = await api("/api/spotify/status");
    $("music-redirect").textContent = d.redirect_uri;
    let status = d.connected ? "Connected to Spotify." : d.configured ? "Client ID saved. Not connected yet: follow step 4." : "Not set up yet: follow the steps below.";
    if (d.connected && d.now && d.now.data) status += d.now.data.playing ? ` Playing now: ${d.now.data.title} – ${d.now.data.artist}.` : " Nothing is playing right now.";
    if (d.connected && d.now && d.now.error) status += ` (${d.now.error})`;
    $("music-status").textContent = status;
    musicState.playing = !!(d.now && d.now.data && d.now.data.playing);
    $("mc-toggle").innerHTML = musicState.playing ? "&#10074;&#10074; Pause" : "&#9654; Play";
    $("spotify-disconnect").classList.toggle("hidden", !d.connected);
    $("spotify-reconnect").classList.toggle("hidden", !(d.connected && !d.can_control));
    if (!$("player-name").value) $("player-name").value = d.device_name || "Dashboard";
    loadPlayer(); loadAudio(); if (d.connected && d.can_control) loadMusicList();
  }
  async function loadPlayer() {
    const line = $("player-status");
    try {
      const p = await api("/api/player");
      const parts = [];
      if (!p.installed) parts.push("The spotifyd program is not installed yet (Omarchy: sudo pacman -S spotifyd).");
      parts.push(p.enabled ? (p.running ? `The "${p.device_name}" player is running.` : "The player is set to run but is not running right now.") : "The player is not started by the dashboard yet.");
      if (!p.can_control) parts.push("Press Reconnect above so the TV may start playback.");
      line.textContent = parts.join(" ");
      line.classList.toggle("bad", !p.installed || !p.running);
      $("player-autostart").textContent = p.enabled ? "Stop the Spotify player" : "Keep the Spotify player running";
      $("player-autostart").dataset.enabled = p.enabled ? "1" : "";
    } catch (err) { line.textContent = err.message; }
  }
  $("player-recheck").addEventListener("click", () => { loadPlayer(); loadAudio(); });
  $("player-autostart").addEventListener("click", async () => {
    const btn = $("player-autostart"); btn.disabled = true;
    try {
      const name = $("player-name").value.trim() || "Dashboard";
      await api("/api/settings", { method: "PUT", json: { config: { now_playing: { provider: "spotify", device_name: name } } } });
      const d = await api("/api/player/autostart", { method: "POST", json: { on: !btn.dataset.enabled } });
      toast(d.message);
      setTimeout(loadPlayer, 2000);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });
  $("spotify-reconnect").addEventListener("click", () => $("spotify-connect").click());
  async function loadAudio() {
    const sel = $("audio-output"), line = $("audio-status");
    try {
      const d = await api("/api/audio/outputs");
      sel.replaceChildren(...d.outputs.map((o) => { const op = document.createElement("option"); op.value = JSON.stringify({ card: o.card, profile: o.profile, port: o.port || "", label: o.label }); op.textContent = o.label + (o.available ? "" : " (nothing plugged in)") + (o.active ? " ✓ current" : ""); op.selected = o.active; op.disabled = !o.available; return op; }));
      const cur = d.outputs.find((o) => o.active);
      line.textContent = d.error ? d.error : cur ? `Sound currently goes to: ${cur.label}.` : "No output is switched on yet: pick one and press Use this.";
      line.classList.toggle("bad", !!d.error);
    } catch (err) { line.textContent = err.message; }
  }
  $("audio-apply").addEventListener("click", async () => {
    try { const d = await api("/api/audio/select", { method: "POST", json: JSON.parse($("audio-output").value) }); toast(d.message); loadAudio(); } catch (err) { toast(err.message, true); }
  });
  $("audio-test").addEventListener("click", async () => {
    try { const d = await api("/api/audio/test", { method: "POST" }); toast(d.message); } catch (err) { toast(err.message, true); }
  });
  async function loadMusicList() {
    const box = $("music-list");
    try {
      musicState.lib = await api("/api/music/library");
      if (musicState.lib.device && musicState.lib.device.volume != null) musicState.volume = musicState.lib.device.volume;
      if (!musicState.lib.paired) toast(`Pair the "${musicState.lib.device_name}" player once from the Spotify app (speaker icon).`);
      drawMusicList();
    } catch (err) { box.textContent = err.message; }
  }
  function drawMusicList() {
    const lib = musicState.lib || {};
    document.querySelectorAll("#music-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.mtab === musicState.tab));
    const items = musicState.tab === "playlists" ? lib.playlists || [] : musicState.tab === "albums" ? lib.albums || [] : [{ uri: "liked", name: "Liked Songs", by: "your saved songs" }];
    $("music-list").replaceChildren(...items.map((it) => {
      const b = document.createElement("button"); b.type = "button";
      b.innerHTML = `${it.art ? `<img class="cover" src="${esc(it.art)}" alt="">` : ""}<span>${esc(it.name)}<small class="hint">${esc(it.by || "")}</small></span><span class="add">▶ Play</span>`;
      b.addEventListener("click", async () => {
        try { await api("/api/music/play", { method: "POST", json: it.uri === "liked" ? { liked: true } : { uri: it.uri } }); toast(`Playing ${it.name} on the TV.`); setTimeout(loadMusic, 1500); } catch (err) { toast(err.message, true); }
      });
      return b;
    }));
    if (!items.length) $("music-list").textContent = "Nothing here yet.";
  }
  document.querySelectorAll("#music-tabs button").forEach((b) => b.addEventListener("click", () => { musicState.tab = b.dataset.mtab; drawMusicList(); }));
  document.querySelectorAll("[data-mctl]").forEach((b) => b.addEventListener("click", async () => {
    const a = b.dataset.mctl;
    try {
      if (a === "toggle") await api(musicState.playing ? "/api/music/pause" : "/api/music/play", { method: "POST", json: {} });
      else if (a === "vol-up" || a === "vol-down") { musicState.volume = Math.max(0, Math.min(100, musicState.volume + (a === "vol-up" ? 10 : -10))); await api("/api/music/volume", { method: "POST", json: { pct: musicState.volume } }); toast(`Volume ${musicState.volume}%`); return; }
      else await api(`/api/music/${a}`, { method: "POST", json: {} });
      setTimeout(loadMusic, 1200);
    } catch (err) { toast(err.message, true); }
  }));
  $("spotify-connect").addEventListener("click", async () => {
    try {
      const d = await api("/api/spotify/login");
      if (KIOSK) location.href = d.url; else window.open(d.url, "_blank");
      toast("Approve in Spotify, then paste the address here.");
    } catch (err) { toast(err.message, true); }
  });
  $("spotify-paste-btn").addEventListener("click", async () => {
    try {
      await api("/api/spotify/paste", { method: "POST", json: { url: $("spotify-paste").value } });
      $("spotify-paste").value = "";
      toast("Spotify connected");
      loadMusic();
    } catch (err) { toast(err.message, true); }
  });
  $("spotify-disconnect").addEventListener("click", async () => {
    if (!(await confirmAction("Disconnect Spotify?"))) return;
    try { await api("/api/spotify/disconnect", { method: "POST" }); toast("Disconnected"); loadMusic(); } catch (err) { toast(err.message, true); }
  });

  // ---------- system -------------------------------------------------------------------------
  function fmtUptime(s) { const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60); return h ? `${h} h ${m} min` : `${m} min`; }
  async function loadSystem() {
    const d = await api("/api/system");
    let win = "unknown";
    try { const disp = await api("/api/display"); win = disp.dashboard_window === "running" ? "showing on the Pi's screen" : "closed (the Pi is showing its desktop)"; } catch (e) { /* ignore */ }
    const rows = [
      ["Computer", `${d.machine} · ${d.platform}`],
      ["Dashboard window", win],
      ["Dashboard address", `http://${d.hostname}.local:${d.port}  (${d.ip ? "http://" + d.ip + ":" + d.port : "IP unknown"})`],
      ["Version", d.version], ["Running for", fmtUptime(d.uptime_seconds)], ["Free disk", `${d.disk_free_gb} GB`],
      ["Pi temperature", d.cpu_temp_c != null ? `${d.cpu_temp_c} °C` : "n/a"],
      ["Keys set", Object.entries(d.secrets_set).filter(([, v]) => v).map(([k]) => k).join(", ") || "none"],
      ["Still needed", d.setup_needed.join(", ") || "nothing, all set"],
      ["iPhone HEIC photos", d.heic_supported ? "supported" : "not supported"],
      ["Mode", d.mock ? "sample data (DASHBOARD_MOCK=1)" : "live"],
    ];
    $("system-info").innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    loadTunnel();
    loadBackup().catch((err) => { $("backup-status").textContent = err.message; });
    loadHealth().catch((err) => { $("health-status").textContent = err.message; });
  }

  // ---------- photos from an iCloud shared album ---------------------------------------------------
  function renderAlbum(d, keepInput) {
    if (!keepInput) $("album-link").value = d.link || "";
    let line = "";
    if (!d.set) line = "No album is being followed.";
    else if (d.mock) line = "Saved. (Sample-data mode does not fetch albums.)";
    else if (d.error) line = `The album could not be read: ${d.error}`;
    else if (d.count == null) line = "Saved. Fetching the album for the first time…";
    else line = `${d.name ? "“" + d.name + "”: " : ""}${d.have} of ${d.count} photo${d.count === 1 ? "" : "s"} on the dashboard${d.waiting ? ` (${d.waiting} more arriving)` : ""}${d.synced_at ? `. Last checked ${fmtWhen(new Date(d.synced_at * 1000).toISOString())}.` : "."}`;
    $("album-status").textContent = line;
    $("album-status").classList.toggle("bad", !!(d.set && d.error));
    $("album-sync").classList.toggle("hidden", !d.set || !!d.mock);
    $("album-remove").classList.toggle("hidden", !d.set);
  }
  async function loadAlbum() { renderAlbum(await api("/api/album"), document.activeElement === $("album-link")); }
  async function saveAlbum(link) {
    const d = await api("/api/album", { method: "PUT", json: { link } });
    renderAlbum(d); toast(d.message);
    if (d.set && !d.mock) setTimeout(() => loadAlbum().catch(() => {}), 8000);
  }
  $("album-form").addEventListener("submit", async (e) => { e.preventDefault(); try { await saveAlbum($("album-link").value.trim()); } catch (err) { toast(err.message, true); } });
  $("album-remove").addEventListener("click", async () => {
    if (!(await confirmAction("Stop following the album? Its photos are taken off the dashboard. Photos you uploaded yourself stay."))) return;
    try { await saveAlbum(""); loadPhotos().catch(() => {}); } catch (err) { toast(err.message, true); }
  });
  $("album-sync").addEventListener("click", async () => {
    const btn = $("album-sync"); btn.disabled = true;
    try { const d = await api("/api/album/sync", { method: "POST" }); renderAlbum(d); toast(d.message); } catch (err) { toast(err.message, true); loadAlbum().catch(() => {}); }
    btn.disabled = false;
  });

  // ---------- backups ----------------------------------------------------------------------------
  function fmtSize(bytes) { return bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1000))} KB`; }
  function fmtWhen(iso) { const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); }
  const BACKUP_KIND = { nightly: "nightly", manual: "made by hand", "before-restore": "saved before a restore" };
  let backupShown = false;
  function renderBackup(d) {
    const form = $("backup-form");
    if (!backupShown || !form.classList.contains("unsaved-backup")) {  // don't type over what the person is editing
      $("backup-enabled").checked = !!d.enabled; $("backup-time").value = d.time; $("backup-folder").value = d.folder;
      $("backup-keep").value = d.keep; $("backup-photos").checked = !!d.photos;
      backupShown = true;
    }
    const notes = [];
    if (d.folder_note) notes.push(d.folder_note);
    if (d.same_disk) notes.push("This folder is on the same disk as the dashboard. That protects against a mistake, not against the disk failing: for that, plug in a USB drive and use a folder on it.");
    if (d.free_gb != null) notes.push(`${d.free_gb} GB free there.`);
    $("backup-folder-note").textContent = notes.join(" ");
    const newest = d.backups[0];
    let line = !d.enabled ? "Nightly backups are off." : newest ? `Last backup: ${fmtWhen(newest.made)}.` : "No backup has been made yet; the first one is made tonight, or press Back up now.";
    if (d.last && d.last.ok === false) line = d.last.message;
    $("backup-status").textContent = line;
    $("backup-status").classList.toggle("bad", !!(d.last && d.last.ok === false));
    $("backup-list").innerHTML = d.backups.length ? d.backups.map((b) => `<li class="item backup-row"><span class="grow"><b>${esc(fmtWhen(b.made))}</b><small class="muted"> · ${esc(BACKUP_KIND[b.reason] || b.reason)} · ${esc(fmtSize(b.size))}</small></span><button type="button" class="ghost" data-restore="${esc(b.name)}" data-when="${esc(fmtWhen(b.made))}">Restore</button></li>`).join("") : '<li class="muted">None yet.</li>';
  }
  async function loadBackup() { renderBackup(await api("/api/backup")); }
  $("backup-form").addEventListener("input", () => $("backup-form").classList.add("unsaved-backup"));
  $("backup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const d = await api("/api/backup", { method: "PUT", json: { enabled: $("backup-enabled").checked, time: $("backup-time").value, folder: $("backup-folder").value, keep: $("backup-keep").value, photos: $("backup-photos").checked } });
      $("backup-form").classList.remove("unsaved-backup"); backupShown = false; renderBackup(d); toast("Backup settings saved");
    } catch (err) { toast(err.message, true); }
  });
  $("backup-now").addEventListener("click", async () => {
    const btn = $("backup-now"); btn.disabled = true; btn.textContent = "Backing up…";
    try { const d = await api("/api/backup/now", { method: "POST" }); renderBackup(d); toast(d.message); }
    catch (err) { toast(err.message, true); loadBackup().catch(() => {}); }
    finally { btn.disabled = false; btn.textContent = "Back up now"; refreshHealthBanner(); }
  });
  $("backup-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-restore]");
    if (!btn) return;
    if (!(await confirmAction(`Put back the backup from ${btn.dataset.when}?\n\nSettings, keys, to-do list, notes, messages, events, chores and packages go back to how they were then. What you have now is saved first, so you can undo this.`))) return;
    btn.disabled = true;
    try {
      const d = await api("/api/backup/restore", { method: "POST", json: { name: btn.dataset.restore } });
      toast(d.message); backupShown = false; $("backup-form").classList.remove("unsaved-backup");
      try { config = await fetch("/api/config", { cache: "no-store" }).then((r) => r.json()); } catch (err) { /* keep the old one */ }
      await loadBackup();
    } catch (err) { toast(err.message, true); btn.disabled = false; }
  });

  // ---------- keeping watch: what is wrong, and telling the phone -------------------------------
  function sinceWords(ts) { const m = Math.max(1, Math.round((Date.now() / 1000 - ts) / 60)); return m < 90 ? `${m} min` : m < 36 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`; }
  function renderHealthBanner(d) {
    const box = $("health-banner");
    const list = (d && d.problems) || [];
    box.classList.toggle("hidden", !list.length);
    box.innerHTML = list.length ? `<b>${list.length === 1 ? "One thing needs a look" : list.length + " things need a look"}</b><ul>${list.map((p) => `<li>${esc(p.text)}${p.since ? ` <small>(for ${esc(sinceWords(p.since))})</small>` : ""}</li>`).join("")}</ul>` : "";
  }
  async function refreshHealthBanner() {
    try { renderHealthBanner(await fetch("/api/health/alerts", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null))); } catch (err) { /* the server is restarting; try again next time */ }
  }
  let healthShown = false;
  async function loadHealth() {
    const d = await api("/api/health/settings");
    if (!healthShown || !$("health-form").classList.contains("unsaved-health")) {
      $("health-watchdog").checked = !!d.watchdog; $("health-topic").value = d.ntfy_topic || ""; $("health-topic").dataset.suggest = d.suggested_topic; healthShown = true;
    }
    const tv = d.tv || {};
    const parts = [d.problems.length ? `${d.problems.length} thing${d.problems.length === 1 ? "" : "s"} need${d.problems.length === 1 ? "s" : ""} a look (see the top of the page).` : "Everything checked is working."];
    if (tv.last_beat_seconds != null) parts.push(`The TV page last answered ${tv.last_beat_seconds < 120 ? "just now" : Math.round(tv.last_beat_seconds / 60) + " minutes ago"}.`);
    if (tv.last_action) parts.push(tv.last_action + ".");
    if (d.push_error) parts.push(`The last phone message could not be sent: ${d.push_error}`);
    $("health-status").textContent = parts.join(" ");
    $("health-status").classList.toggle("bad", d.problems.length > 0);
    $("health-test").disabled = !d.ntfy_topic;
    renderHealthBanner(d);
  }
  $("health-form").addEventListener("input", () => $("health-form").classList.add("unsaved-health"));
  $("health-make").addEventListener("click", () => { $("health-topic").value = $("health-topic").dataset.suggest || ""; $("health-form").classList.add("unsaved-health"); });
  $("health-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/health/settings", { method: "PUT", json: { watchdog: $("health-watchdog").checked, ntfy_topic: $("health-topic").value.trim() } });
      $("health-form").classList.remove("unsaved-health"); healthShown = false; toast("Saved"); await loadHealth();
    } catch (err) { toast(err.message, true); }
  });
  $("health-test").addEventListener("click", async () => {
    try { toast((await api("/api/health/test-push", { method: "POST" })).message); } catch (err) { toast(err.message, true); }
  });
  // ---------- remote access: Cloudflare Tunnel --------------------------------------------------
  let tunnelInfo = null, tunnelPoll = null;
  async function loadTunnel() {
    const line = $("tunnel-status"), log = $("tunnel-log");
    try {
      tunnelInfo = await api("/api/tunnel");
      const t = tunnelInfo, inst = t.install || {};
      $("tunnel-port").textContent = t.port;
      if (!$("tunnel-hostname").value && t.hostname) $("tunnel-hostname").value = t.hostname;
      const parts = [];
      if (inst.running) parts.push("Setting up…");
      else if (!t.installed) parts.push("cloudflared is not installed yet.");
      else if (t.connected) parts.push(`Connected. Open ${t.hostname ? "https://" + t.hostname : "your public name"} from anywhere.`);
      else if (t.autostart) parts.push(t.service_running ? "Running but not connected yet (check the token, or give it a minute)." : "Autostart is on but the tunnel is not running.");
      else parts.push("Installed but not started.");
      if (!t.token_set) parts.push("No token saved yet.");
      if (!t.pin_ok) parts.push("Set a PIN of at least 6 characters first (Keys & links): from outside your home, the PIN is the only lock.");
      line.textContent = parts.join(" ");
      line.classList.toggle("bad", !inst.running && !t.connected);
      $("tunnel-install").disabled = !!inst.running;
      $("tunnel-autostart").textContent = t.autostart ? "Stop starting the tunnel" : "Start the tunnel with the dashboard";
      $("tunnel-autostart").classList.toggle("hidden", !t.installed);
      const show = inst.running || (inst.log && inst.log.length && inst.finished && Date.now() / 1000 - inst.finished < 600);
      log.classList.toggle("hidden", !show);
      if (show) { log.textContent = inst.log.join("\n"); log.scrollTop = log.scrollHeight; }
      clearTimeout(tunnelPoll);
      if (inst.running) tunnelPoll = setTimeout(loadTunnel, 3000);
    } catch (err) { line.textContent = err.message; }
  }
  $("tunnel-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("tunnel-install"); btn.disabled = true;
    try {
      const d = await api("/api/tunnel/install", { method: "POST", json: { token: $("tunnel-token").value.trim(), hostname: $("tunnel-hostname").value.trim() } });
      $("tunnel-token").value = ""; toast(d.message); setTimeout(loadTunnel, 1000);
    } catch (err) { toast(err.message, true); btn.disabled = false; }
  });
  $("tunnel-recheck").addEventListener("click", loadTunnel);
  $("tunnel-autostart").addEventListener("click", async () => {
    const btn = $("tunnel-autostart"); btn.disabled = true;
    try {
      const d = await api("/api/tunnel/autostart", { method: "POST", json: { on: !(tunnelInfo && tunnelInfo.autostart) } });
      toast(d.message); setTimeout(loadTunnel, 2500);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  });

  const ACTIONS = {
    restart: { path: "/api/system/restart", confirm: "Restart the dashboard? The screen goes blank for about 10 seconds." },
    update: { path: "/api/system/update", confirm: "Download the latest version and restart?" },
    reboot: { path: "/api/system/reboot", confirm: "Reboot the Pi? It takes about a minute." },
    "screen-off": { path: "/api/display/off" }, "screen-on": { path: "/api/display/on" },
    desktop: { path: "/api/display/desktop", confirm: "Close the dashboard window on the Pi and show its desktop?" },
    dashboard: { path: "/api/display/dashboard" },
  };
  document.querySelectorAll("[data-action]").forEach((btn) => btn.addEventListener("click", async () => {
    const a = ACTIONS[btn.dataset.action];
    if (a.confirm && !(await confirmAction(a.confirm))) return;
    btn.disabled = true;
    const log = $("action-log");
    try {
      const d = await api(a.path, { method: "POST" });
      toast(d.message || "Done", d.ok === false);
      if (d.log) { log.textContent = d.log; log.classList.remove("hidden"); }
      if (btn.dataset.action === "desktop" || btn.dataset.action === "dashboard") setTimeout(loadSystem, 2500);
    } catch (err) { toast(err.message, true); }
    btn.disabled = false;
  }));

  // ---------- on-screen keyboard (TV / touch) -------------------------------------------------
  const KEYS = [["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"], ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"], ["a", "s", "d", "f", "g", "h", "j", "k", "l", ":"], ["⇧", "z", "x", "c", "v", "b", "n", "m", ".", "-"], ["/", "@", "_", "#", "space", "⌫", "Done"]];
  let kbdTarget = null, shift = false;
  function buildKeyboard() {
    const box = $("kbd");
    box.innerHTML = KEYS.map((r) => `<div class="krow">${r.map((k) => `<button type="button" data-k="${esc(k)}" class="${k === "space" ? "space" : k === "Done" ? "wide go" : k === "⌫" || k === "⇧" ? "wide" : ""}">${k === "space" ? "" : esc(k)}</button>`).join("")}</div>`).join("");
    box.addEventListener("mousedown", (e) => e.preventDefault());  // keep focus in the field
    box.addEventListener("click", (e) => {
      const k = e.target.dataset && e.target.dataset.k;
      if (!k || !kbdTarget) return;
      if (k === "Done") { box.classList.add("hidden"); document.body.classList.remove("kiosk-kbd"); kbdTarget.blur(); return; }
      if (k === "⇧") { shift = !shift; box.querySelectorAll("button").forEach((b) => { const v = b.dataset.k; if (v.length === 1 && /[a-z]/i.test(v)) b.textContent = shift ? v.toUpperCase() : v.toLowerCase(); }); return; }
      const t = kbdTarget, start = t.selectionStart ?? t.value.length, end = t.selectionEnd ?? t.value.length;
      let v = t.value;
      if (k === "⌫") { v = v.slice(0, Math.max(0, start - (start === end ? 1 : 0))) + v.slice(end); t.value = v; const pos = Math.max(0, start - (start === end ? 1 : 0)); try { t.setSelectionRange(pos, pos); } catch (x) {} }
      else { const ch = k === "space" ? " " : shift ? k.toUpperCase() : k; t.value = v.slice(0, start) + ch + v.slice(end); try { t.setSelectionRange(start + ch.length, start + ch.length); } catch (x) {} }
      t.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }
  function enableKeyboard() {
    buildKeyboard();
    $("kbd-toggle").classList.remove("hidden");
    let on = true;
    $("kbd-toggle").addEventListener("click", () => { on = !on; if (!on) { $("kbd").classList.add("hidden"); document.body.classList.remove("kiosk-kbd"); } toast(on ? "On-screen keyboard on" : "On-screen keyboard off"); });
    document.addEventListener("focusin", (e) => {
      const t = e.target;
      if (!on || !(t.matches("input[type=text], input[type=password], input[type=number], textarea, input:not([type])"))) return;
      // A number box throws away "96." and "-" while they are being typed, so "-96.7" came out as "7".
      // On the TV it becomes a plain box that takes digits one key at a time; the server still checks the number.
      if (t.type === "number") { t.type = "text"; t.inputMode = "decimal"; }
      kbdTarget = t;
      $("kbd").classList.remove("hidden");
      document.body.classList.add("kiosk-kbd");
      setTimeout(() => t.scrollIntoView({ block: "center", behavior: "smooth" }), 50);
    });
  }

  // On the TV (opened with the S key or the menu) the settings page goes back to the dashboard after
  // ten minutes with nobody touching it, so a stray key press can't leave the TV parked here.
  function returnWhenIdle() {
    const LIMIT = 10 * 60000;
    let last = Date.now();
    for (const kind of ["pointerdown", "mousemove", "keydown", "touchstart", "wheel", "input"]) window.addEventListener(kind, () => { last = Date.now(); }, { passive: true, capture: true });
    setInterval(() => { if (Date.now() - last > LIMIT) location.href = "/"; }, 30000);
  }
  // On the TV this page stands in for the dashboard, so it also tells the server "the TV's browser is alive".
  function tvHeartbeat() {
    const beat = () => fetch("/api/tv/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page: "settings" }), cache: "no-store" }).catch(() => {});
    beat(); setInterval(beat, 60000);
  }

  // ---------- boot ---------------------------------------------------------------------------
  async function boot() {
    if (KIOSK) { document.body.classList.add("kiosk"); $("back").classList.remove("hidden"); enableKeyboard(); returnWhenIdle(); tvHeartbeat(); }
    await start();
  }
  async function start() {
    let session = {};
    try { session = await fetch("/api/session", { cache: "no-store" }).then((r) => r.json()); } catch (e) { session = {}; }
    if (session.remote && !session.pin_set) { toast("Remote access needs a PIN. Set one at home under Settings → Keys & links.", true); return; }
    if (session.pin_set && !session.signed_in) { showPinGate(); return; }
    $("no-pin").classList.toggle("hidden", !!session.pin_set);
    try { config = await fetch("/api/config", { cache: "no-store" }).then((r) => r.json()); } catch (e) { config = {}; }
    showTab(location.hash.slice(1) || "photos");
    refreshHealthBanner(); setInterval(refreshHealthBanner, 60000);
  }
  boot();
})();
