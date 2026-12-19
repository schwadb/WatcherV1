  // ---------- settings gear + cursor -------------------------------------------------------------
  // The corner row is collapsed into one menu button. Click/tap it to open the row and click again to close it;
  // it also closes on Escape or when a full-screen panel opens, and the whole bar is hidden while one is open.
  // (Which panels count as full-screen, and what closes them, is the list in 01-helpers.js: overlays.)
  /** A yes/no question on the page itself. (The browser's own box freezes the clock and every timer
   *  until someone answers, which on a TV can be never.) Enter is yes; Escape, or a minute of silence, is no. */
  let asking = null;
  function askOnScreen(text, yesLabel) {
    if (asking) return Promise.resolve(false);
    return new Promise((resolve) => {
      const box = document.createElement("div");
      box.className = "ask"; box.setAttribute("role", "alertdialog");
      const words = document.createElement("p"); words.textContent = text;
      const yes = document.createElement("button"); yes.type = "button"; yes.className = "yes"; yes.textContent = yesLabel;
      const no = document.createElement("button"); no.type = "button"; no.textContent = "Cancel";
      const row = document.createElement("div"); row.className = "ask-buttons"; row.append(no, yes);
      box.append(words, row);
      const done = (answer) => { clearTimeout(timer); asking = null; box.remove(); resolve(answer); };
      const timer = setTimeout(() => done(false), 60000);
      asking = done;
      yes.addEventListener("click", () => done(true));
      no.addEventListener("click", () => done(false));
      document.body.append(box);
    });
  }
  function startInputWatch() {
    const show = () => {
      document.body.classList.add("show-cursor");
      timers.after("cursor:hide", 6000, () => document.body.classList.remove("show-cursor"));
    };
    const bar = $("corner-buttons"), menu = $("corner-menu");
    menu.addEventListener("click", () => { bar.classList.toggle("open"); show(); });
    window.addEventListener("mousemove", show, { passive: true });
    window.addEventListener("touchstart", show, { passive: true });
    overlays.start();
    window.addEventListener("keydown", (e) => {
      if (asking) { if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); asking(e.key === "Enter"); } return; }  // a question is on the screen
      if (e.target && /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) return;
      if (e.ctrlKey || e.altKey || e.metaKey) return;  // Ctrl+S and the like are not ours
      if (e.key === "s" || e.key === "S") location.href = "/manage?kiosk=1";
      if (e.key === "d" || e.key === "D") switchToDesktop();
      if ((e.key === "c" || e.key === "C") && chron.mode !== "off") chronToggleFull();
      if ((e.key === "v" || e.key === "V") && cfg("globe.enabled", false)) globeToggle();
      if ((e.key === "m" || e.key === "M") && cfg("now_playing.provider", "off") === "spotify") musicToggle();
      if (e.key === "g" || e.key === "G") scoresToggle();
      if ((e.key === "k" || e.key === "K") && Number(cfg("cameras.count", 0)) > 0) { if (cams.wallOpen) camWallClose(); else camWallOpen(); }
      if (scores.open && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { e.preventDefault(); scoresStep(e.key === "ArrowRight" ? 1 : -1); }
      else if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !document.body.classList.contains("overlay-open") && pages.list.length > 1) { e.preventDefault(); flipPage(e.key === "ArrowRight" ? 1 : -1); }
      else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && pages.current === "weather" && !document.body.classList.contains("overlay-open")) { e.preventDefault(); wxShow(wxStep(e.key === "ArrowDown" ? 1 : -1)); wxSchedule(); }
      else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && pages.current === "markets" && !document.body.classList.contains("overlay-open")) { e.preventDefault(); mkShow(mk.index + (e.key === "ArrowDown" ? 1 : -1)); mkSchedule(); }
      if ((e.key === "p" || e.key === "P") && pages.list.length > 1) { pages.paused = !pages.paused; schedulePage(); notice(pages.paused ? "Page cycling paused (P to resume)" : "Page cycling resumed", 4000); }
      if (e.key === " " && music.open) { e.preventDefault(); musicAction("toggle"); }
      if (e.key === "Escape") { $("corner-buttons").classList.remove("open"); overlays.escape(); }
    });
    $("desktop-btn").addEventListener("click", switchToDesktop);
    $("takeover-dismiss").addEventListener("click", () => dismissTakeover(true));
  }
  async function switchToDesktop() {
    if (!(await askOnScreen("Close the dashboard and use this computer as a computer? Open it again from the desktop icon, the app menu, or the settings page on your phone.", "Close the dashboard"))) return;
    try {
      const headers = { "Content-Type": "application/json" };
      const resp = await fetch("/api/display/desktop", { method: "POST", headers });
      if (resp.status === 401) { location.href = "/manage?kiosk=1#system"; return; }  // PIN set: do it from the settings page
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    } catch (err) { console.warn("desktop switch failed", err); notice("Could not switch: " + err.message + ". Press F11 for a normal window, or Alt+F4 to close the dashboard.", 15000); }
  }

