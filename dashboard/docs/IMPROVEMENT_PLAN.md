# Watcher Dashboard: review and improvement plan

Written 19 December 2026. It combines four pieces of work: web research on competing
products, and three independent reviews of our own code (server, TV and phone pages,
security and operations).

## The short version

- **Features: we are ahead of most paid boards on information** (weather, radar, storm
  alerts, markets, news, sports, cameras, photos). **We are behind on family
  organisation**: chores and routines, meal planning with a grocery list, and adding
  calendar events from the board. Those are the features paid products are built around.
- **Code: good hobby-grade, not best in class.** Both code reviews graded it **B−**.
  The data handling is careful. The weak spots are restarts, settings saves, outages
  and anything that runs for weeks, which is also the part with no automated tests.
- **Security is the first thing to fix.** With remote access (Cloudflare Tunnel) on,
  anyone who finds the address can read the calendar, notes, messages, photos and
  package numbers, and the PIN can be guessed in about a minute.
- **There are real bugs the family can see**, including the news ticker being squashed
  on every page except Home.

## Progress

**19 December 2026: Step 1 done, apart from one item.**

- Fixed: S1 to S8 and S10 (sign-in, wrong-PIN lockout, outside visitors, error text,
  the Spotify sign-in page, ChronAlert file check, what a key may contain, private
  files, upload limits, the feed finder).
- Fixed: V1 (squashed ticker) and V14 (a PIN with a space or `#` being cut short).
- Fixed: most of R4. A damaged settings file no longer stops the dashboard: it starts
  from the copy kept by the last save, or from the built-in settings, and says so.
- Found and fixed while testing: adding cameras and later removing them all could
  leave `config.yaml` unreadable. Every save is now read back before it replaces the
  file, and the previous file is kept as `config.yaml.bak`.
- Not done yet: S9 (pinning add-on downloads and package versions).
- Chosen differently from the table below: a PIN is still optional at home. The
  settings page shows a warning when none is set, and changes sent by other websites
  are refused either way. Remote access now needs a PIN of six or more characters.

**19 December 2026: the two wanted family features are in.**

- Added: an **Events** tab on the phone page. Events are kept on the dashboard and show
  on the TV's calendar in their own color; they can repeat weekly, monthly or yearly.
  Two-way Google Calendar is not built.
- Added: a **Chores** tab and a "Chores today" panel on the TV's Family page: people,
  chores by day of the week, tick-off on the phone, and a count of what each person has
  done this week. Points and rewards are not built.
- Fixed along the way: a calendar event with no length was shown on no day at all.

**19 December 2026: Step 2 done (what the family sees).**

- Fixed: V2 to V13.
  - V2: the TV only reloads once the server answers, and a page loaded while the
    server is down shows "Waiting for the dashboard to start" and opens the dashboard
    by itself. Tested by stopping and starting a test server under an open page.
  - V3: warnings that have ended are dropped when they are served and again on the TV
    every minute; a warning that was put away stays away through reloads.
  - V4: a screen on/off command that fails is tried again every five minutes.
  - V5: the Desktop question is now on the page (the clock keeps running behind it);
    the scoreboard, music, map, globe and the TV's settings page close by themselves.
  - V6 to V8, V10: the TV names "Today" and "Tomorrow" itself; a warning's end time
    says which day; games with no start time say so; the ticker no longer jumps.
  - V9: Markets is only "out of date" when it missed its latest snapshot time; stock
    quotes are fetched right at the opening bell.
  - V11 to V13: unsaved edits are kept and marked "(not saved yet)"; the globe card's
    reload loop is gone; the TV keyboard can type "-" and "." into number boxes.
- Also fixed: R10 (after an update the TV loads the new page within a minute).
- Found while testing: a page change that started before the last one finished drawing
  logged an error; a second helper with the same name as an existing one was caught by
  the new scoreboard check before it shipped.
- Not done: the chime still plays at night for a new warning. That is left on purpose,
  since a tornado warning at 2 AM is when a chime matters most.

**19 December 2026: the reliability list (R1 to R9) is done.**

- R1: saving a card no longer makes every source ask its service again. Only the
  sources whose own settings changed are fetched straight away; the rest keep their
  data and their place in the queue.
- R2: only one photo scan runs at a time, and half-written files are cleaned up.
- R3: a package added from the phone while the tracking look-up is running is kept.
- R4, R8: a save builds the new set-up fully before the old one is stopped. If it can't
  be used, the dashboard keeps running on the settings it had and says so on the
  settings page. Two saves at the same moment take turns.
- R5: when a service says "too many requests" the dashboard waits as long as it was
  asked to, or doubles its wait up to an hour. It used to retry every 10 seconds.
- R6: Spotify's sign-in is renewed by one request at a time.
- R7: a screen script or add-on install that hangs is stopped (with everything it
  started) and the settings page says why. Photo uploads and service checks no longer
  hold up the rest of the dashboard while they work.
- R9: the camera view trims its video buffer, so a long viewing no longer freezes.
- Also: a refresh time that can't be worked out (a hand-edited setting) falls back to
  five minutes instead of stopping that source.

**19 December 2026: backups and "keeping watch" are in.**

- Backups: a nightly file with the settings, keys and family data, 14 kept, in
  `~/WatcherBackups` unless changed; optional copy of the photos; **Back up now** and
  **Restore** on the System tab. A restore saves the present state first. A backup
  file that is damaged, or that tries to write anywhere outside the dashboard, is
  refused.
- Keeping watch: the TV page reports in every minute and a frozen page gets its
  window reopened (three times a day at most, never while the screen is off, never
  after someone chose the desktop). Stuck data sources, the camera bridge, the
  tunnel, failed or missing backups and a nearly full disk are listed in a yellow
  box at the top of the settings page.
- Optional messages to the phone through the free ntfy app. Nothing personal is
  sent, and no message was sent to the real service during testing (the test server
  only records what it would send).
- Not tested on the real TV: the window restart uses the same close and open
  commands as the System tab's Desktop and Dashboard buttons, which are in daily use.

**19 December 2026: S9 is done as far as it can be from here.**

- Python packages: `requirements.lock` pins all 30 packages with checksums; the
  installer and the Update button install from it. `tools/relock.sh` refreshes it.
- The Update button now restarts whenever the running code is older than the code on
  disk (it used to say "Already up to date" after a hand-made `git pull` and keep
  running the old code), and shows why when it fails.
- Tunnel program: still the newest release (it faces the internet, so it should get
  security fixes), now compared with the checksum published for that release.
- Camera bridge: the exact code behind the pinned version is written down at the
  first install and must be the same at every later one.
- Globe: every update writes down the old and new version and how to go back.
- Not done: writing the camera bridge's and the globe's exact code ids into this
  repository ahead of time. That needs a look at those two projects, which this
  session was not allowed to read. The write-down-at-first-install check covers a
  version changing later, not a first download that is already wrong.
- Left as it is: Microsoft's .NET installer script and Node.js are fetched over
  https from their makers (Node.js is checked against its published checksums).

**19 December 2026: Step 4 is done, apart from what was skipped on purpose.**

- Added: **photos from an iCloud Shared Album** (Photos tab → Shared album). Paste the
  album's public link and the TV follows it: new photos arrive within half an hour,
  removed ones leave. Checked against made-up answers shaped like Apple's; **not yet
  tried against a real album**, so treat the first use as the real test.
  Google Photos albums cannot be followed: Google closed that door on 31 March 2025.
- Added: a **month grid on the Family page** (five weeks from this week, today
  outlined), with the chore chart above the to-do list beside it. Settings → Calendars
  switches back to the day list and picks Sunday or Monday as the first day.
- Added: **Text size** (Normal, Large, Extra large) and **Empty margin round the edge**
  (0 to 5%) under Settings → Screen & desktop. Both are off by default, so nothing
  changes until you pick one. The "less on screen" pass is the larger sizes: each panel
  shows fewer rows instead of smaller ones. The weather page was fixed so its summary
  line is never squeezed out.
- Added: **optional chore points**: a number per chore, a star count per person for the
  week and in all, and a button to start the totals again.
- Added: **a second scores source for the NHL and MLB** (the leagues' own free
  scoreboards), used by itself when ESPN does not answer and said so on the board.
  Built from real answers fetched from both.
- Not built, and why:
  - A second source for the other leagues: the NBA's own feed refused the test
    connection, and the NFL and the colleges publish no free feed.
  - A second package tracker: every one found needs its own sign-up and key, just like
    the one already used, so nothing could "switch on by itself".
  - Travel time, two-way calendar sync, dinner plan and grocery list: you chose to
    skip these.
- Found and fixed along the way: the address of every web request was being written
  to the system log, which put the stock-quote key and the private calendar links in
  it. Those lines are no longer written. Old log lines remain until the journal
  rotates; they are readable only by people who can already log in to the computer.

**19 December 2026: Step 5 is done. That was the last step.**

- **The settings code is in smaller files.** `app/manage.py` (2,090 lines by then) is now the
  folder `app/manage/`, one file per subject (sign-in, photos, family, settings,
  add-ons, look-ups, system, music). Every web address is the same as before; that was
  compared by machine, all 62 of them.
- **Hand edits are checked.** `app/schema.py` reads `config.yaml` at start and catches a
  word where a number goes, a number out of range, a bad choice, clock time or time
  zone, and a likely misspelling of a section name. The dashboard starts anyway, uses
  the normal value for that one setting, and says so in a yellow box on the settings page.
- **The TV page's script is in smaller files.** `static/app.js` (2,280 lines) is now
  fourteen parts in `static/tv/`. The server joins them into the one file the page asks
  for, so there is still no build step. The joined file was compared with the old one,
  character for character, before anything else was changed.
  - One timer list: every repeating job and every wait that something may need to call
    off now has a name and goes through `timers` (45 places). A job started twice
    replaces itself instead of running double. Left as plain timers on purpose: seven
    one-off nudges of a second or two, three waits inside a promise, and the camera
    player's own reconnect wait (one per camera picture).
  - One panel list: the seven full-screen panels each add themselves to `overlays`.
    Escape, "is something covering the board" and closing when nobody touches anything
    all read that list; before, each was its own hand-kept list.
  - Not done, on purpose: the parts still share one scope instead of being separate
    modules that import from each other. That would have meant rewriting how every part
    reaches every other, with no way to try it on the real TV first. The settings
    page's script (`static/manage.js`, 1,300 lines) was not split.
- **Tests.** `bash tools/run_checks.sh` runs everything on a throw-away copy with
  made-up data: the unit checks, the smoke test, a new check of every TV page at three
  sizes in a real browser (nothing off the screen, no panel on top of another, content
  drawn, no errors, repeating jobs running), the settings-page suite, and a read of the
  server log. GitHub runs the same on every change and every Monday. The checks for
  saves, restarts and outages that were written with each fix in Steps 1 to 3 are
  listed in the README under "For developers".
- **Found along the way:** the weekly look-up of known security problems, run for the
  first time, reported 76 entries, all against one package: the image library
  (Pillow 11.3.0). It is now on 13.0.0, where none are reported, and every check
  passes on it. The dashboard only opens photos you or your shared album give it, so
  the exposure was small, but it is closed. Installing this update needs the packages
  step (the Update button does it; by hand it is `bash deploy/packages.sh`).

Answers to the open questions: remote access is off; the TV is an LCD/LED Toshiba, so
burn-in is not a concern; the family features wanted are chores and adding events.

## How we compare

How far to trust this section: the research tool's fact-checking only confirmed which
products an independent tester treats as the main field (Consumer Reports tested the
Echo Show 21, Cozyla Calendar Plus 2, Hearth Display and Skylight Calendar Max). Prices
and features below come from one Wired review and DAKboard's own pricing page, which I
read directly, plus forum posts. Treat the details as a guide, and prices as of late 2026.

| Product | Cost | What it does that we don't | What owners complain about |
|---|---|---|---|
| **DAKboard** | Free tier: 1 preset screen, 2 calendars. Essential $5–6/month, Plus $8–10/month | Drag-and-drop screen designer; photos straight from Google Photos, iCloud, Dropbox, Immich; to-do lists from Todoist, Microsoft To Do, Google Tasks; traffic and travel times; school lunch menus (Nutrislice); Home Assistant and thermostat tiles; Sonos | Rotating screens ("loops"), screen schedules and fast refresh need the Plus plan. We have all three for free |
| **Skylight Calendar 2** | $350 + $79/year for the best features | Touch screen; chore chart with rewards; meal planning and lists; phone app; AI assistant | Meal planning, rewards and photo screensaver are behind the subscription |
| **Hearth Display** | $629 + $6/month | Large touch screen; family routines and to-dos | Slow to load, bulky, expensive |
| **Cozyla Calendar Plus 2** | $350, no subscription | Touch-screen wall calendar with no ongoing fee | Frustrating to find your way around |
| **Echo Show 21 and similar smart displays** | Hardware price | Voice assistant; smart-home control; video calls | Not researched in enough depth to say |
| **Home Assistant / MagicMirror (do-it-yourself)** | Free | Smart-home control; hundreds of community add-ons | One builder's calendar changes took 10–15 minutes to appear; you maintain it yourself |

**Where we are already ahead**

- Weather: the Wired reviewer says most wall calendars show only current weather and
  wished for a forecast page. We have current, hourly, 10-day, details, radar and
  full-screen storm alerts.
- Markets, news with live video, sports scores, security cameras, package tracking and
  museum art. None of the family-calendar products do these.
- No subscription, no account, and the data stays in the house.
- Rotating pages and a screen schedule, which DAKboard charges for.

**Where we are behind, in the order families seem to value them**

1. **Adding and changing calendar events from the board or phone.** Ours is read-only,
   and published calendar links can lag behind by minutes to hours.
2. **Chores and routines for kids**, with check-off and rewards.
3. **Meal planning with a shared grocery list.** The Wired reviewer's household uses
   their board mainly for at-a-glance calendar checks and a weekly dinner and grocery
   planning session.
4. **Per-person to-do lists**, and syncing with a list app the family already uses.
5. **Photos from the phone's own library** (Google Photos, iCloud shared album, Immich)
   so nobody has to upload by hand.
6. **Commute or travel time, and school lunch menus.**
7. Touch, voice and smart-home control. These need different hardware or a lot of work.

## Errors in our code

All found by the independent reviews. "Reproduced" means the reviewer made it happen on
a test copy. I confirmed the ticker bug myself; the others are the reviewers' findings
and should be re-checked as each one is fixed.

### Security (fix first)

| # | Problem | Where |
|---|---|---|
| S1 | **Remote access shows everything readable.** The PIN only protects changes. Through the tunnel, anyone can read the calendar, notes, to-dos, messages, photos, package numbers, home location and network details. Reproduced | `app/main.py:286-338`, `app/manage.py` |
| S2 | **The PIN has no limit on wrong guesses.** 300 wrong tries took 2 seconds, so a 4-digit PIN falls in about a minute. The PIN is also stored as-is in a 30-day cookie. Reproduced | `app/manage.py:89-97,135-144` |
| S3 | **Error messages leak private links.** When the calendar or stock source fails, the error text includes the private calendar link or the stock API key, and that text is readable without the PIN | `app/sources/calendar.py:138-150`, `app/sources/stocks.py:63-75`, `app/cache.py:91` |
| S4 | **The Spotify sign-in page repeats text from the link without making it safe.** A crafted link opened on a family phone could run someone else's script with your PIN. Reproduced | `app/manage.py:1460-1469` |
| S5 | **With no PIN set (the default), any device on the Wi-Fi has full control**, and a malicious website open on a family phone can send changes blind. Reproduced | `app/manage.py:89-94` |
| S6 | **The ChronAlert "app path" accepts any file**, which the server then marks as a program and keeps running | `app/manage.py:877-899`, `app/chronalert.py:45-56` |
| S7 | **Settings text can read or add secrets.** `${NAME}` in a settings field shows that secret's value, and a hidden line break in a secret field can add new entries to the secrets file. Reproduced | `app/config.py:92-100`, `app/manage.py:764,784` |
| S8 | Secrets file and Spotify sign-in file are readable by other accounts on the computer | `.env`, `data/spotify.json` |
| S9 | Add-on installers download "latest" code without checking it, and installed packages never get security updates | `deploy/globe.sh`, `deploy/cameras.sh`, `deploy/tunnel.sh`, `requirements.txt` |
| S10 | The feed finder and calendar fetcher will fetch addresses inside the home network; uploads are read fully into memory before the size check | `app/sources/news.py:305-345`, `app/manage.py:185-187` |

Already done well, so keep it: PIN comparison is timing-safe, every settings change asks
for the PIN, photo delete cannot reach outside the photo folder, no shell commands are
built from text, family-entered text is shown safely on both pages, and camera passwords
are stored privately and never sent back.

### Things the family can see

| # | Problem | Where |
|---|---|---|
| V1 | **The news ticker is squashed on every page except Home**: text cut off, empty band above. Confirmed | `static/styles.css:71` and `:535` |
| V2 | **The TV can strand itself on a browser error page** if it reloads while the server is unreachable (after about 5 minutes of outage, or at the 3:30 AM reload) and never comes back. Reproduced | `static/app.js:114`, `:324-326` |
| V3 | **Old storm warnings can return.** After a power cut with the internet still down, yesterday's warning can take over the screen. A dismissed takeover also comes back, with the chime, after every nightly reload. Reproduced | `app/sources/alerts.py:45`, `app/cache.py:107`, `static/app.js:362-392` |
| V4 | **The screen schedule can switch itself off.** If the server starts before the desktop is ready, night-time screen off/on stops until the next restart. Reproduced | `app/screen.py:86,270` |
| V5 | **One stray key can park the TV.** `S` opens settings and never returns; `D` opens a box that freezes the clock and every timer; the scores, music, map and globe overlays never close by themselves | `static/app.js:1964-1984` |
| V6 | **Yesterday's events can sit under "TODAY"** after an overnight outage | `static/app.js:1083-1090` |
| V7 | A storm warning ending tomorrow reads "until 12:00 AM" with no day | `static/app.js:361,380` |
| V8 | Scoreboard shows "Fri 12:00 AM" for games with no time yet | `static/app.js:447-457` |
| V9 | Markets shows a warning and "updated 3 h ago" for an hour or more every day when nothing is wrong. Reproduced | `app/cache.py:131-133`, `app/sources/markets.py:97-99` |
| V10 | The news ticker can jump backwards at each loop when a note loads before the headlines. Reproduced | `static/app.js:1134` |
| V11 | **On the phone, saving one settings card throws away unsaved edits in the others.** Reproduced | `static/manage.js:334` |
| V12 | The settings page can get into a reload loop after the globe is installed then switched off. Reproduced | `static/manage.js:629` |
| V13 | The TV's on-screen keyboard cannot type "." or "-" into number boxes such as latitude. Reproduced | `static/manage.js:937-940` |
| V14 | **A PIN containing a space or `#` is cut short when saved**, locking you out. Reproduced | `app/manage.py:784,942` |

### Reliability behind the scenes

| # | Problem | Where |
|---|---|---|
| R1 | **Every settings save refetches everything at once**, including the daily painting download (about 300 requests, and a quarter of the paintings swapped) | `app/main.py:140-156` |
| R2 | **A save during a photo scan makes photos go missing** until the next scan. Reproduced | `app/sources/photos.py:36,165` |
| R3 | **A package added while tracking is updating can vanish**, and a deleted one can come back. Reproduced | `app/sources/packages.py:164-177` |
| R4 | **A damaged settings file stops the dashboard from starting**, restarting every 5 seconds with the settings page down. A hand edit that empties a section freezes all data on the next save. Reproduced | `app/config.py:237`, `app/main.py:175` |
| R5 | When a source says "slow down", we retry faster, not slower | `app/cache.py:168-175` |
| R6 | Two Spotify sign-in refreshes can run at once and can leave Spotify needing to be reconnected | `app/sources/spotify.py:82-102` |
| R7 | Slow system commands and photo conversion run on the server's main loop, so the whole server pauses while they run; a timed-out script is left running | `app/manage.py` (several), `app/screen.py:83-93`, `app/globe.py:153-163` |
| R8 | Two settings saves at the same moment can lose one of them | `app/manage.py:714-733` |
| R9 | The camera player's memory trim never runs, so long live views may stutter | `static/app.js:1334` |
| R10 | After an update, the TV keeps the old page until 3:30 AM unless settings were saved | `static/app.js` (version check) |

## What else you are probably missing

- **No backups.** Settings, secrets, photos, notes and messages live only on the Mac Pro.
- **Nothing watches the dashboard.** If the browser, the tunnel or the camera bridge
  dies, nobody is told. There is no watchdog that brings the TV page back.
- **The free data sources are shrinking.** None of these are broken today. Apart from
  RainViewer, each point below comes from a single source that was not double-checked.
  - 17TRACK ended its renewing free allowance in January 2026. New accounts get 200
    tracking numbers once.
  - ESPN's scores are an unofficial feed that reportedly changed twice in 2026 and
    broke other people's apps.
  - Yahoo Finance is unofficial too.
  - Spotify now requires a Premium account for hobby apps and offers them fewer features.
  - RainViewer cut its free radar to the past two hours at a lower zoom. Our radar
    already works within that limit.
- **Running cost.** Apple's own figure for the 2013 Mac Pro is 43–44 watts doing
  nothing, so at least 377 kWh a year, and probably more under Linux. That is roughly
  $45–65 a year at typical US rates (my arithmetic). A small modern mini PC would use a
  fraction of that, but the research did not confirm an exact figure.
- **Screen burn-in is not a concern here.** It affects OLED TVs; yours is an LCD/LED set.
- **Readability from across the room.** TV design guidance says to show about as much as
  a phone screen, keep important text out of the outer 5% of the screen, and use larger
  type. Some of our labels are 10–12 pixels tall at 1080p.
- **Operating-system updates.** Nothing schedules them, and a recent Omarchy update
  already broke the kiosk once.
- **No automatic tests for the TV page and nothing runs the tests on each change.**
  That is how the squashed ticker shipped.

## The plan

Sizes: **S** is under an hour of work, **M** is an afternoon, **L** is a day or more.

### Step 0: today, no code

1. If remote access is on, either turn it off until Step 1 is done, or put Cloudflare
   Access (a free sign-in page run by Cloudflare) in front of it and switch on
   "Protect with Access" for the tunnel. This closes S1 for outside visitors.
2. Set a PIN of at least 8 characters, letters and numbers only.

### Step 1: lock the doors (S1–S10)

| Work | Size |
|---|---|
| Make the Spotify sign-in page safe (S4) and strip links out of error text (S3) | S |
| Require sign-in for everything that arrives through the tunnel (S1) | M |
| Lock out after wrong PIN tries; replace the PIN cookie with a random sign-in token; ask for a PIN at first run; refuse requests sent by other websites (S2, S5) | M |
| Only accept real ChronAlert files; tighten what a secret may contain; stop `${NAME}` working in ordinary settings (S6, S7) | S |
| Private permissions on secret files; upload size caps; refuse home-network addresses in the feed finder (S8, S10) | S |
| Pin and check add-on downloads; add a locked package list and an update button that really updates (S9) | M |

### Step 2: fix what the family sees (V1–V14)

| Work | Size |
|---|---|
| Ticker on the other pages (V1), warning end day (V7), scoreboard time (V8), ticker jump (V10) | S |
| Only reload the TV page when the server answers; add a watchdog that reopens the page (V2) | M |
| Drop expired storm warnings everywhere and remember dismissals (V3) | S |
| Keep retrying the screen schedule (V4) | S |
| Overlays and the settings page return to the dashboard when idle; replace the freezing confirm box (V5) | M |
| Work out "Today" on the TV, not the server (V6) | S |
| Separate "how old may this be" from "when to fetch next" (V9) | S |
| Settings page: keep unsaved edits, stop the reload loop, fix the number keys, save PINs safely (V11–V14) | M |

### Step 3: make it boring to run (R1–R10 and the gaps above)

| Work | Size |
|---|---|
| Saving settings restarts only what changed, and builds the new setup before stopping the old (R1, R4, R8) | L |
| One photo scan at a time; one shared package list; one Spotify refresh at a time (R2, R3, R6) | M |
| Slow down properly when a source says so (R5) | S |
| Move slow work off the main loop; stop scripts that time out (R7) | M |
| Start with built-in defaults and a clear message when the settings file is damaged (R4) | S |
| Nightly backup of settings, secrets, notes and photos to a folder or USB drive, with a Restore button | M |
| Health alerts: a message on the phone page, and optionally a push notification, when the TV page, tunnel or camera bridge is down | M |
| Camera memory trim (R9); TV picks up new code right after an update (R10) | S |
| A test for each TV page with a screenshot check, run automatically on every change | M |

### Step 4: features worth adding for a TV that nobody touches

Listed in the order I would build them. All are managed from the phone page.

| Feature | Why | Size |
|---|---|---|
| **Add a calendar event from the phone page** (first part done: events kept on the dashboard) | The biggest gap against every paid board. Start with events stored on the dashboard itself, then two-way Google Calendar if you want it | M, then L |
| **Chores and routines** (done, points included) with a tick-off on the phone, a "who has done what" panel on the Family page, and optional points | The feature paid boards are built around | L |
| **Dinner plan for the week and a shared grocery list** (not wanted for now) | What the one detailed review says its household actually uses | M |
| **Photos from a shared album** (done for iCloud; Google closed its door in 2025; Immich not asked for) | No more uploading by hand | M |
| **Month view on the Family page** (done) | Reads better from across the room than a list | M |
| **Bigger type, a 5% safe edge, and a "less on screen" pass on each page** (done as two settings, off by default) | Backed by TV design guidance | M |
| **Travel time to work or school in the morning** (skipped by choice) | DAKboard has it; needs a free maps key | M |
| **Fallbacks for fragile sources** (done for NHL and MLB scores; nothing free exists for the rest) | A second scores source and a second package tracker, switched on by themselves when the first fails | M each |

**Probably not worth it for this setup**

- Voice assistant and touch: they need different hardware, and the Wired reviewer did not miss voice.
- AI helpers (Skylight's is behind its subscription): a phone assistant that adds events to your calendar does the same job.
- Smart-home tiles: only if you already run Home Assistant.
- Replacing the Mac Pro: it would pay for itself slowly on electricity alone. Worth doing only if the machine starts failing.

### Step 5: code health (do alongside the steps above)

| Work | Size |
|---|---|
| Split `app/manage.py` (1,670 lines, 60 routes) into smaller files, and check settings with a schema that also covers hand edits. **Done** | L |
| Split `static/app.js` (2,056 lines) into modules with one shared timer system and one overlay manager. **Done as fourteen parts joined by the server, with the timer list and the panel list; see Progress for what was left alone** | L |
| Tests for restarts, saves and outages, since that is where the bugs were. **Done: written with each fix, now run by one command and by GitHub** | M |

## Open questions

All three were answered on 19 December 2026; see Progress near the top.

## Sources

Fact-checked by the research tool (three independent checks each):

- Cloudflare Access and rate limiting: developers.cloudflare.com (self-hosted app guide,
  token validation guide, account-takeover guide, rate limiting rules)
- OWASP FastAPI Security Cheat Sheet: cheatsheetseries.owasp.org
- OLED burn-in: rtings.com ("OLED burn-in hasn't improved like we expected") and Sony support article 00173479
- TV design guidance: Microsoft "Designing for TV" and Android TV layout guide
- Mac Pro power use: Apple support article 102839
- RainViewer API changes: rainviewer.com/api/transition-faq.html
- Consumer Reports best digital calendars (product list only; the article is paywalled)

Read but not double-checked:

- Wired, "The Best Digital Wall Calendar (2026)"
- DAKboard pricing page
- Home Assistant community thread "DIY family calendar (Skylight)"
- A Reddit thread on wall calendars, which commenters suspect is partly advertising
- 17TRACK developer docs, the community list of ESPN endpoints, a Yahoo Tech article on Spotify's API changes
- Jeff Geerling on mini PCs versus the Raspberry Pi 5
