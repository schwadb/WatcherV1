# Watcher Dashboard

A free, self-hosted replacement for a DAKboard-style wall display, built for a
Raspberry Pi 5 (or Pi 4) plugged into a TV or monitor. It shows:

- **Clock and date** in five looks (seven-segment LED, neon, tactical HUD, orbital rings, classic), with **countdowns** and a **"what's next" line** (the next event, the next game, the nearest countdown)
- **Current weather, an hourly strip and a 5-day outlook**, plus a "rain starts around 4:15 PM" line from the 15-minute nowcast, a sunrise-to-sunset arc, an animated conditions icon, UV, air quality and moon phase (Open-Meteo, no account needed)
- **Severe weather banner** for active National Weather Service watches and warnings (US)
- **Live animated radar** for the last two hours (RainViewer, no account needed)
- **Winter road conditions** on the radar map: every highway near home in the Nebraska 511 colours, and the nearest roads with snow or ice by name (no account needed)
- **Stocks** (Finnhub, free API key) and a **favorite team tile** with record, next game and last result (ESPN)
- **Your calendars**, as many as you like, each in its own color (published ICS links, no Microsoft or Google developer setup)
- **Photo slideshow** from photos you add from your phone, captioned with where and when they were taken, with **"on this day"** memories first, and famous paintings mixed in
- **Shared to-do list, a note and family messages** ("Dad lands at 6:30") everyone in the house can post from a phone, plus **package tracking** (17TRACK, free key)
- **Night mode** that dims the board, turns the clock red and slows the photos between the hours you choose
- **Now playing** card for Spotify, and a **screen schedule** that turns the TV off at night and on in the morning
- **Scrolling news ticker** from RSS feeds (NPR, BBC, CBS by default)

![Dashboard](docs/dashboard.png)

Everything runs on one small Linux computer plugged into the TV: a Raspberry Pi,
an Intel mini PC, or a desktop you already own (this project was set up on a
2013 Mac Pro running Omarchy). A small Python web server fetches the data on a
timer and serves one web page; Chromium shows that page full-screen at login.
After the one-time install, **everything is managed from a settings page on your
phone** (or on the TV itself with a mouse or touchscreen), and the computer stays
a normal Linux desktop you can switch to at any time. No subscriptions, no cloud
account, and your calendar links and keys never leave your home network.

## Which computer?

| | Raspberry Pi 4 / 5 | Intel N150 mini PC | A Linux desktop you own (e.g. Mac Pro + Omarchy) |
|---|---|---|---|
| Cost | $100–230 with supply, cooler, card | $130–160 complete | $0 |
| Speed as a desktop | OK (Pi 5) | Good | Best |
| Power all day | 5–8 W | 8–15 W | 50 W or more |
| Turns the TV itself off/on | Yes (HDMI-CEC) | No, picture only | No, picture only |
| Setup section | Part 1 | Part 1b | Part 1c |

The dashboard looks and works the same on all of them.

---

## Part 1: Set up a Raspberry Pi (one time)

You need: a Raspberry Pi 5 (4 GB or more is comfortable; a Pi 4 with 2 GB also
works), the official 27 W USB-C power supply, the Active Cooler (the Pi 5 runs
warm with a browser full-screen all day), a microSD card (16 GB+), a micro-HDMI
to HDMI cable, a screen, and Wi-Fi or Ethernet.

1. On your computer, install **Raspberry Pi Imager** from
   <https://www.raspberrypi.com/software/>.
2. In Imager choose your Pi model, then the OS **Raspberry Pi OS (64-bit)**
   (the normal one *with desktop*), then your SD card.
3. When Imager asks to customize settings, click **Edit settings** and set:
   - Hostname: `dashboard`
   - Username `pi` and a password you will remember
   - Your Wi-Fi name and password
   - Under **Services**, turn on **SSH** with password login
4. Write the card, put it in the Pi, connect the screen to the HDMI port
   **next to the power connector** (HDMI 0), and power it on. The first boot
   takes a couple of minutes. Either port works; HDMI 0 is simply the one the
   Pi uses first at boot.

## Part 1b: Set up an Intel mini PC (one time)

Install **Linux Mint Cinnamon** (download from linuxmint.com, write it to a USB
stick with balenaEtcher, boot the mini PC from the stick, choose "Install").
Afterwards open **Power Management** in Mint's settings and set the screen to
never blank. Then go to Part 2.

## Part 1c: Use a Linux desktop you already have (Omarchy / Mac Pro)

Plug the TV into the computer's HDMI port, open a terminal (on Omarchy:
`Super + Return`), and go to Part 2. The installer recognises Omarchy, uses its
package manager, adds the dashboard to Omarchy's login autostart
(`~/.config/hypr/autostart.lua`) and to the app launcher, and stops Omarchy's
idle screen lock while the dashboard is open so the TV never shows a lock
screen. Omarchy's own stay-awake toggle (`Super + Ctrl + I`) works too.

## Part 2: Install the dashboard (the only terminal step)

In a terminal on the dashboard computer (on a Pi you can also use
`ssh pi@dashboard.local` from another machine), paste these lines one at a time:

```bash
git clone https://github.com/schwadb/WatcherV1.git ~/WatcherV1
cd ~/WatcherV1/dashboard
bash deploy/install.sh
```

(On a Pi, run `sudo apt update && sudo apt full-upgrade -y` first.)

The install script takes a few minutes. It detects which kind of computer it is
on, installs Chromium and the Python packages, creates your settings and secrets
files, sets the time zone, turns off screen blanking where it can, sets the
dashboard to open at login, and adds a launcher to the app menu. When it
finishes it prints the address of the settings page.

## Part 3: Finish setup from your phone

On any phone or laptop on the same Wi-Fi, open
**<http://dashboard.local:8080/manage>** (the script also prints the numeric
address, which works if `.local` names do not on your network).

**Settings tab → Keys & links.** Two panels need something from you:

- **Stocks: a free Finnhub API key.** Go to <https://finnhub.io/register>,
  create a free account, and copy the API key shown on your Finnhub dashboard.
- **Calendar: your Outlook calendar's link.** In Outlook on the web
  (<https://outlook.office.com>) click the gear icon → **Calendar** →
  **Shared calendars**. Under **Publish a calendar**, pick the calendar, choose
  **Can view all details**, click **Publish**, and copy the **ICS** link (the one
  ending in `.ics`). Paste it under **Calendars** (where you can also give it a
  color and add more calendars) or into the Outlook link field.

Press **Save**. The dashboard picks the change up by itself within a minute. The
**System** tab shows what is still missing.

If the Publish option is missing on a work account, your IT admin has turned
calendar publishing off. Ask them to allow it, or use a personal Outlook.com
calendar instead.

**Set a PIN** (same section) if other people use your Wi-Fi, so only you can
change settings. Use four or more letters or numbers with no spaces (six or
more if you turn on remote access). Each phone asks for it once and then stays
signed in for 30 days. After five wrong tries a phone has to wait 30 seconds,
and the wait doubles with each further wrong try, so a PIN can't be found by
guessing. Changing the PIN signs every phone out.

## Part 4: Add photos

**Photos tab** → tap the box and pick photos from your phone. Big phone photos
are resized for the screen, and iPhone HEIC photos are converted. They appear in
the slideshow within seconds. The same tab lets you delete photos.

Other ways in: plug a USB stick into the Pi and copy files into
`~/WatcherV1/dashboard/photos/`, or from a computer run
`scp *.jpg pi@dashboard.local:~/WatcherV1/dashboard/photos/`.

**Follow a shared album on your iPhone (no uploading).** Photos tab →
**Shared album (iPhone)**. In the Photos app open (or make) a Shared Album, tap
the people icon, switch on **Public Website**, tap **Share Link**, and paste the
link into the box. From then on, a photo added to the album on anyone's phone is
on the TV within half an hour, and a photo taken out of the album leaves the TV
too. **Check the album now** fetches straight away; **Stop following** removes
the album's photos and keeps the ones you uploaded yourself. Good to know:

- Anyone who has the link can see the album, which is how Apple's public albums
  work. The dashboard treats the link like a key: it is kept in `config.yaml`,
  shown only on the settings page, and never sent to the TV page.
- Videos are skipped. Photos arrive at up to 60 per check, so a big album fills
  in over a few hours. They are stored in `photos/Shared album/` and are not
  included in the phone's photo grid (they are managed from the Photos app).
- This uses the same address Apple's own public album web page uses. Apple does
  not publish it as a service for other programs, so it could change one day; if
  it does, the status line on the card says the album could not be read and the
  photos already fetched keep showing.
- **Google Photos albums cannot be followed.** Google closed the door that
  let apps read a shared album on 31 March 2025, and nothing free has replaced
  it. To use Google Photos pictures, download them and upload them here, or add
  them to an iCloud Shared Album.


The slideshow is dealt like a deck of cards: every photo shows once, in random
order, before any photo comes round again, then the deck is reshuffled (the last
few shown are kept out of the first few places, so nothing comes straight back).
Photos you just added come up next, and the TV remembers its place if it restarts.

A photo only counts as shown once it could be seen. While the TV is on a page
without the photo (weather, family, sports, news, markets), under a full-screen
panel, or switched off, the deck holds still and carries on where it stopped
when the photo is back. So a full round really is every photo on the screen.

Prefer a fixed order? Settings → Photos → Order → **By name**: the photos then go
strictly by file name (IMG_2 before IMG_10), the same every round.

Portrait and square photos are shown whole, with a soft blurred copy filling
the rest of the box. Prefer the old crop-to-fill look? Settings → Photos →
"How photos fill the box".

Famous paintings are mixed in too: one every four photos by default, from the
free open-access collections of the Art Institute of Chicago, The Met and the Cleveland Museum of Art (Van Gogh,
Monet, Vermeer, Hokusai, Hopper, O'Keeffe and others). Each day a different
random handful is downloaded and added to the collection, which grows to about
240 paintings (100–200 MB on the computer) and then swaps the oldest for new
ones. Paintings have their own shuffled deck, so each shows once before any
repeats. A caption gives the title, artist and year.
Settings → Photos: turn it off, change how often, or name your own artists.

**Modern and recent art** is mixed in with them: paintings and drawings picked
by date, from 1900 to today, rather than by artist (Rothko, Miró, Agnes
Martin, Alma Thomas, Gerhard Richter, Kerry James Marshall and several hundred
more). About 40 arrive on the first day and up to 24 more each day after, to a
set of 90, which then swaps its oldest for new ones. Two thirds are from 1950
on. Things worth knowing:

- Art made after about 1930 is still in copyright, so the museums' free
  "open access" collections stop there. The newer works come from the Art
  Institute of Chicago alone, whose website terms allow its pictures "for
  noncommercial educational and personal use" when the artist and the museum
  are named. That covers a screen in your home. It does not cover publishing
  the pictures, so do not copy them out of the `cache/art` folder to a website.
- The museum serves those pictures no wider than 843 pixels, so they are a
  little softer than the old masters on a big screen.
- The line under the caption names the museum and, where the museum gives one,
  the artist's copyright notice.
- Nudes and violent subjects are left out, going by each work's title and the
  museum's own subject tags. The filter is simple and can miss one.
- Settings → Photos → "Also show modern and recent art" turns the set off; its
  pictures are then removed from the computer at the next daily refresh.

## Part 5: Reboot

In the **System** tab press **Reboot** (or type `sudo reboot`). The computer
starts up, the dashboard server starts, and Chromium opens the page full-screen
at login. The dashboard is also at <http://dashboard.local:8080> (or the
computer's name or IP address) from any device on your Wi-Fi.

---

## The settings page

<http://dashboard.local:8080/manage> has six tabs:

| Tab | What you can do |
|---|---|
| **Photos** | Add photos from your phone, see what's on the dashboard, delete |
| **To-do** | A shared household list. Add, check off, delete. Checked items disappear the next day. |
| **Notes** | A short standing note, and **Post a message to the TV**: a banner with your name that clears itself (until midnight, 1 hour, 4 hours, or until removed) |
| **System** (Remote access) | Reach the dashboard from anywhere through a Cloudflare Tunnel: paste the tunnel token, press one button |
| **Packages** | Paste a tracking number; the TV shows "Out for delivery · Arriving today" under the to-do list (needs a free 17TRACK key) |
| **Settings** | Every setting: location by ZIP code, units, 24-hour clock, which panels to show, weather options, radar zoom, calendars with colors, stocks (search a company name or tap a quick pick), your sports teams (search by name), countdowns, news feeds (tap one from the built-in list, or paste any website address and the dashboard finds its feed), photo speed, screen schedule, and your keys and links |
| **Music** | Connect Spotify so the dashboard shows what's playing |
| **System** | Dashboard address, version, free disk, Pi temperature, which keys are set, and buttons to restart, update to the latest version, turn the screen off or on, and reboot |

Changes apply right away; the dashboard page reloads itself when settings change.
Each card has its own Save button. A card you have changed and not saved yet
shows "(not saved yet)" on its button, and saving a different card, or looking
at another tab, leaves what you typed alone. Load the page again to throw
unsaved changes away.

**On the TV itself:** plug a mouse, keyboard or touchscreen into the Pi, move the
mouse or touch the screen, and click the **☰** button in the top-right corner. It
opens a row of buttons (Scores, Music, Map, Globe, Desktop, Settings) and stays open until
you click **☰** again or press Escape. Tap **Settings** (or press `S`) and the same
settings page opens on the TV with larger buttons, a
**Back to dashboard** link, and an on-screen keyboard for touchscreens.

**The TV always finds its way back.** A key pressed by accident can't leave the
screen parked somewhere: the scoreboard, and the music screen when nothing is
playing, close after ten minutes with nobody touching anything; the map and
the globe close after thirty; and the settings page opened on the TV goes back
to the dashboard after ten.

**Clock style:** Settings → Panels → **Clock style** picks the look of the clock:
seven-segment LED (the default, an amber cockpit readout), neon glow, tactical
HUD with a seconds bar, orbital rings, or the plain classic text. The fonts are
bundled, so it works without internet.

**Hiding panels:** turn off anything you don't use under Settings → Panels. The
neighbors expand to fill the space. Turn off the radar and the weather panel gets
taller; turn off stocks and the photo gets the whole middle column.

## Using the computer as a computer too

The dashboard is just a full-screen browser window on top of the normal Linux
desktop, so the same machine can be your computer. Plug in a mouse and keyboard
(USB or Bluetooth), or use a touchscreen. On Omarchy, `Super + F` or `F11` also
drops the dashboard into a normal tiled window.

- **Drop to the desktop:** move the mouse or touch the screen and tap
  **Desktop** in the top-right corner (or press `D`). The dashboard window
  closes and the normal desktop with its menu and taskbar is there. From a
  phone, System tab → **Switch Pi to desktop** does the same.
- **Keep both:** press `F11` instead. The dashboard shrinks to a normal window
  you can move aside; `F11` again makes it full-screen.
- **Bring the dashboard back:** double-click **Watcher Dashboard** on the
  desktop, pick it from the app menu (Accessories), or on a phone use System tab
  → **Show dashboard on the Pi**.
- **Choose what happens at boot:** Settings → Screen & desktop → "Open the
  dashboard when the Pi starts". Turn it off and the Pi boots to the desktop;
  phones can still open the dashboard page at any time because the server keeps
  running in the background.
- The night-time screen schedule never turns the screen off while the dashboard
  window is closed, so it won't interrupt you at the desktop.
- "Locked kiosk" (same settings card) is for a display nobody should be able to
  leave: no `F11`, no Desktop button, only the phone can switch it.
- "Stop the desktop's idle screen lock" (Omarchy / Hyprland) keeps the TV from
  showing a lock screen after a few quiet minutes. The lock comes back at your
  next login; turn the option off if you'd rather keep locking and use
  `Super + Ctrl + I` (stay awake) yourself.

A Pi 5 makes a good everyday desktop alongside the dashboard; 4 GB or more is
comfortable, 8 GB if you keep many browser tabs open. A Pi 4 with 2 GB handles
the dashboard plus light desktop use. Two screens (dashboard on the TV, desktop
on a monitor) is possible with the second HDMI port but not set up by this
project yet.

## Where your settings live

- `~/WatcherV1/dashboard/config.yaml` holds every setting. The settings page edits
  it for you (keeping the comments), and the file is yours: updates never touch it.
  If you like, you can edit it by hand and restart with `sudo systemctl restart dashboard`.
  Each save keeps the previous file next to it as `config.yaml.bak`. If
  `config.yaml` is ever damaged (a hand edit gone wrong, say), the dashboard
  still starts from that copy and the Settings tab says what is wrong.
  A smaller slip is caught too: a word where a number goes, a number far out of
  range, or a misspelled section name. The dashboard starts anyway, uses the
  normal value for that one setting, and says so in a yellow box at the top of
  the settings page (for example: "config.yaml: calendar → days_ahead should be
  a whole number from 1 to 60, but is 'lots'. Using 7 until it is fixed.").
- `~/WatcherV1/dashboard/.env` holds your keys, links and PIN. Only your account
  on the computer can read it.
- `~/WatcherV1/dashboard/photos/` is the photo folder and `data/` holds the to-do list and notes.

### Several calendars, each with a color

Any calendar that can give you a public ICS link works: Outlook (Publish a
calendar), Google Calendar (Settings → your calendar → "Secret address in iCal
format"), iCloud (share the calendar as public). Add each under Settings →
Calendars with a name and a color. Every event on the dashboard gets a stripe in
its calendar's color and a small legend appears in the panel header. One calendar
failing never hides the others. (In `config.yaml` a link can also be written as
`"${NAME}"` to read it from `.env`. That only works for calendar links, and
never for a name with the word PIN, TOKEN, KEY, SECRET or PASSWORD in it.)

**Adding an event yourself.** The **Events** tab on the settings page adds an
event straight to the TV's calendar: a name, a day, optional start and end
times, and whether it repeats every week, month or year (handy for practices
and birthdays). It shows on the TV within a minute, in its own color, labeled
"Added here". These events are kept on the dashboard only. They are not sent
to Outlook or Google, and events that come from those calendars are still
changed in those apps.

**Chore chart.** The **Chores** tab on the settings page keeps a chart for the
family. Add the people first (at the bottom of the tab, each with a color),
then their chores: a name, who does it (or "Everyone"), and which days of the
week. The TV's Family page then shows "Chores today" between the calendar and
the to-do list, one block per person, with what is left at the top and a bar
that fills as chores are ticked. Tick a chore on the phone, in "Today's chores"
at the top of the tab, and the TV follows within about 20 seconds. The chart
starts fresh every morning, and each person's "done this week" count starts
again on Monday. If you have set a PIN, each phone that ticks chores signs in
with it once and stays signed in for 30 days. With no chores on the chart the
panel stays off the TV.

*Points (optional).* Give a chore a number in **Points** (1 to 100) and ticking
it earns that many for the person it belongs to. The TV then shows a star count
beside each name ("★ 12 this week · 40 in all") and the stars each chore is
worth; the phone's Chores tab gains a **Points** card with everyone's totals
and a **Start the totals again from zero** button for after a reward is handed
out. Unticking a chore takes its points back. A chore set to "Everyone" earns
nobody points, because the chart cannot know who did it. Leave every chore at 0
and the word "points" never appears. Rewards themselves are yours to agree on;
the dashboard only keeps count.

**Month grid on the Family page.** The Family page shows the calendar as a
month grid: five weeks starting with this week, today outlined, days gone by
dimmed, up to three events in each square and "+2 more" when a day is fuller.
All-day events are solid bars; timed ones show a short time ("3:30p"). The
grid takes two thirds of the page, with the chore chart above the to-do list
beside it. Settings → **Calendars** → **On the Family page** switches back to
the day-by-day list, and **Weeks start on** picks Sunday or Monday. The Home
page keeps the day list either way.

The calendar lists every day of the week ahead, empty days included. When
the week is taller than the panel it scrolls down slowly by itself, pauses, and
starts over. The stock tiles do the same when you add more symbols than fit.

### Severe weather banner

When the National Weather Service has an active watch, warning or advisory for
your location, a red (warning), orange (watch) or yellow (advisory) banner
appears across the top of the photo panel with the alert name and when it ends.
Nothing shows when there are no alerts. Outside the US it does nothing; turn it
off under Settings → Weather.

### Radar sources

Settings → Weather & radar → **Radar source**. All are free and need no key:

- **NWS hi-def (recommended):** the National Weather Service's quality-controlled
  base-reflectivity composite, 1 km detail, a new frame about every two minutes,
  one hour of animation. The same data radar.weather.gov draws. US only.
- **NWS nearest radar site, super-resolution:** raw data straight from the
  NEXRAD site closest to your location (picked automatically; Grand Island's
  KUEX for Plymouth, with Omaha's KOAX a close second), about 250 m detail, the closest match to apps like MyRadar. On a
  quiet day it shows a haze of faint echoes near the site (dust, bugs, birds),
  which the composite filters out. If the site is down, the composite shows.
- **NWS composite reflectivity:** the strongest echo in the whole column, good
  for spotting storm cores and hail.
- **RainViewer:** worldwide, smooth, about 2 km detail. Use this outside the US.
- **NWS NEXRAD via Iowa Mesonet:** another US composite, kept as a backup.

Radar zoom: 5 shows several states, 7 a region, 9–10 a county or town. The
NWS sources stay sharp up to 10; RainViewer is best at 6–7.

### Road conditions (Nebraska 511)

In winter the radar map also shows the state of the highways near home, in
the same colours the Nebraska 511 map uses:

| Colour | Meaning |
|---|---|
| Thin green | Normal for the season |
| Blue | Partly covered with snow, ice or slush |
| Pink | Completely covered |
| Purple | Travel not advised |
| Red | Closed |

A box in the corner of the map adds up the miles of highway in each state
of trouble, with the time of the latest report. On the **Weather** page,
where the map is bigger, the box also lists the four nearest roads with
snow or ice, nearest first ("NE 4, Plymouth to Beatrice · partly covered
with mixed snow, ice or slush · 1 mi"). When any road nearby is not normal,
the news ticker mentions it too. The storm-mode radar shows the same lines.

Settings → Weather & radar:

- **Road conditions on the radar map:** every highway, only the roads with
  snow or ice, or off.
- **…for roads within this many miles:** 10 to 200 (100 to start with).
- **Mention snowy or icy roads in the news ticker.**

Where it comes from: Nebraska 511 does not publish a data feed of its own,
so the dashboard reads the open map layer the Iowa DOT keeps for the whole
region. It carries the road reports of Nebraska, Kansas, Missouri, South
Dakota, North Dakota, Minnesota, Wisconsin and Illinois, each taken from
that state's 511 service, so roads just over the state line show too. It is
free, needs no account or key, and is refreshed every 10 minutes from
15 October to 15 April (less often in summer, when there is nothing to
report). The dashboard asks every 10 minutes. The credit line on the map
("Roads: NE 511 via Iowa DOT") is a condition of using the data.

Good to know:

- It covers state highways and interstates, not county roads or city streets.
- It shows snow and ice only. Crashes, roadworks and the 511 cameras are not
  part of this feed.
- The Iowa DOT translates each state's wording into one shared scale, and
  says itself that small differences from the state's own map can happen.
  For a trip, check [511.nebraska.gov](https://511.nebraska.gov/) or call 511.
- If the reports stop arriving, the lines come off the map after three
  hours rather than show old snow as if it were current.
- Outside those eight states the map simply stays as it was.

### The news ticker

Each item is the headline only: no summaries, publisher names trimmed off the
end, long titles cut at the end of a sentence. Famous quotes with who said them
scroll by every few headlines (a built-in list of about 150, rotated daily).
Settings → News feeds: turn quotes off or change how often they appear.

### Pages (the TV cycles through layouts)

Settings → Pages. The TV flips through full-screen pages with a soft crossfade,
60 seconds each by default (15 to 600). The clock bar and the news ticker stay
on every page; Home is the normal layout and is always first.

- **Markets**: your stocks, commodities and crypto; see [Markets page](#markets-page).
- **Weather**: a large radar on the right; on the left, three panels take turns
  every 20 seconds with a left-to-right wipe (Today → 10-Day → Details):
  - **Today**: current conditions, today's outlook, the sun arc and "rain starts
    around…", the next four parts of the day (this afternoon, this evening,
    overnight, tomorrow morning: high or low, sky and rain chance), and the hourly strip.
  - **10-Day**: each day's conditions, rain chance and amount, wind, and a low-to-high
    temperature bar on one shared scale. Settings → Weather sets the number of
    days (1 to 10).
  - **Details**: sixteen readings: feels like (wind chill / heat index), humidity
    with dew point and how muggy it feels, wind and gusts, barometer with its
    rising/falling/steady trend, visibility, cloud cover, rain today (chance, hours,
    snow), next rain, UV index, air quality with PM2.5, sunrise and sunset, daylight
    and tomorrow's change, sunshine hours, moon phase and days to the full moon,
    the overnight low (with a frost warning), and today's peak wind with gusts.

  With a keyboard, ↓ jumps to the next panel and ↑ to the previous one.
- **Photos**: one photo fills the screen.
- **Family**: the calendar on the left; to-do, note, packages and messages on the right.
- **Sports**: today's scoreboard (the same one as ☰ → Scores), refreshed every 30 seconds.
- **News**: headline cards with pictures, the source and how old each story is,
  rotating every 20 seconds, and a live news channel playing muted beside them.
  Settings → News feeds → News page picks the channel: ABC News Live, NBC News NOW,
  CBS News 24/7, LiveNOW from FOX, Sky News, Bloomberg TV, Al Jazeera English,
  DW News, FRANCE 24 English, **News Channel Nebraska** or **NCN Sports Now** (or Off).
  The two NCN channels are live on YouTube only now and then (NCN's headline news,
  weather and sports shows, the State Fair, election night…; NCN Sports Now during
  high school games); the rest of the time the next live channel plays and the label
  under the video says so. The dashboard looks up which video each
  channel has live right now; if your channel isn't streaming, or its video won't
  play within 30 seconds, the next live channel in that list takes over. If none
  play, the box says so and tries again five minutes later.
  Pictures come from the feeds themselves; for headlines without one the
  dashboard fetches the article's preview picture (turn that off there if you like).

Untick a page to leave it out. With a keyboard on the TV, ← → flip pages, P
pauses the cycling, and a swipe flips on a touch screen. Cycling waits while a
full-screen panel (radar, globe, scoreboard, music) is open or the screen is off.

### Cameras (Reolink)

Settings → Cameras. Reolink battery cameras (Argus) and the basic E1 have no standard
video stream; they only talk to the Reolink app. The dashboard reaches them through
[Neolink.NET](https://github.com/borexola/neolink.net), a free open-source bridge that
speaks the app's protocol. It is unofficial (Reolink doesn't support it) and its battery
camera support is marked beta.

1. **Install the camera bridge** on that card. It downloads Microsoft's .NET 10 build
   tools into a temporary folder, builds the bridge (5 to 10 minutes, about 1 GB free
   while building), deletes the tools, and keeps the finished bridge (about 110 MB) in
   `~/.local/share/watcher-dashboard/neolink`. No Docker, nothing system-wide.
2. **Add your cameras.** For a **battery camera (Argus)** enter its **UID** (Reolink app →
   the camera → ⚙ → Device info). For a **plugged-in camera (E1)** enter its **IP
   address** (same screen, network info; give it a fixed address in your router so it
   doesn't change). Username is usually `admin`; the password is the camera's own.
3. On the TV, open the ☰ menu → **Cameras** (or press K).

The cameras open on demand in a full-screen wall; **nothing streams while it is closed**
(Close or Escape, and it closes itself after 10 minutes untouched). Plugged-in cameras
play live. Battery cameras show the last picture they took and their charge, and are
streamed only while they're awake: **tap one to wake it** for a minute of live video.
Tapping any camera enlarges it (full quality); tap again to go back to all of them.

Optional: tick "Pop up full-screen when it detects motion" on a battery camera and it
fills the screen for 30 seconds (adjustable) whenever it wakes up by itself. Off by default.

Privacy: the bridge listens only on the dashboard computer itself (127.0.0.1), camera
passwords are kept in `data/camera_secrets.json` and the bridge's own config (both
readable only by your user), and the cameras are refused to anyone coming in through
remote access. Live video plays on the TV; on another device the page shows the latest
pictures.

If a camera won't connect: check the UID or address and password, keep the password to
letters and digits (some special characters upset Reolink's firmware), and make sure the
camera and the dashboard computer are on the same network. Battery cameras answer only
while awake, so wave at one (or open it in the Reolink app) to wake it while testing.
The bridge's log: `journalctl --user -u cameras -f`.

### Markets page

Settings → Markets page. Add up to 50 stocks, ETFs, indexes, commodity futures or
cryptocurrencies: search by name ("deere", "corn", "bitcoin") or symbol, or tap a
quick-add group (Indexes, Farm, Energy & metals, Crypto, Rates & dollar, Big stocks).
Give any of them a shorter name, and use ▲ ▼ to set the order. Tick Markets in
Settings → Pages to show it.

The data is a snapshot from Yahoo Finance (free, no key) taken at three times a
day: before the US market opens, at noon and after it closes (8:00 AM, 12:00 PM
and 3:30 PM in Central time). Set your own times on the same card, or press
**Update now**. The page says when the snapshot was taken and when the next one is due.

On the TV the page opens with an **overview**: how many are up and down, the five
biggest gains and drops, and a color map of the whole list. Then six symbols per
screen, wiping left to right every 12 seconds (adjustable), each with:

- price and today's change (and the pre-market or after-hours price when there is one)
- a 3-month chart and the 1-week, 1-month, 3-month, year-to-date and 1-year changes
- where the price sits in today's range and the 52-week range
- volume compared with normal, and the 50- and 200-day averages (above or below)
- for stocks and ETFs: market cap, P/E, dividend yield, next earnings date and the
  analysts' average rating
- the latest headline about it

Futures show their contract month and are priced the way the market quotes them:
grains and cattle in cents (463.00¢/bu corn), oil in dollars per barrel, gold per
ounce. The page stays up until every screen has been shown once, however long
the list (about two minutes for 50 symbols), then the pages move on. With a
short list, where one run through the screens needs less than the page's time
(Settings → Pages), the screens share that time evenly instead of starting a
second run, so no screen is ever cut short. Each visit opens on the overview.
With a keyboard on the TV, ↓ and ↑ step through the screens.

### Storm mode (a warning takes over the screen)

When the alert is a **Warning** (Tornado, Severe Thunderstorm, Flash Flood, …)
or a **Tornado Watch**, the dashboard does more than a banner: the whole screen
turns into the alert. The left half shows the alert name, when it ends, the
Weather Service text and what to do; the right half is the radar, zoomed in one
step. A three-note chime plays when it appears. It stays for ten minutes (or
until someone presses **Esc** or the **Dismiss** button), then the normal
dashboard comes back. The red banner keeps showing until the alert expires.
A warning you have put away stays away: it does not take over the screen or
chime again when the page reloads itself overnight or after a settings change.
When a warning's end time passes it leaves the screen within a minute, even
if the internet is down and the dashboard can't check for news of it.

Settings → Weather: turn storm mode off, change how many minutes it stays, or
turn the chime off. Which alerts trigger it is the `takeover_events` list in
`config.yaml` (`*Warning` matches every kind of warning).

### ChronAlert radar inside the dashboard

[ChronAlert](https://chronalert.com) is a free weather-tracking program for
radio and storm enthusiasts (the Pro version adds more layers). It runs on your
computer and shows its map in a web page on port 8420, so the dashboard can show
that page too. Two ways to use it:

- **Rotate with the photos:** every few minutes the photo panel swaps to the
  ChronAlert map for a while, then goes back to photos. If ChronAlert is not
  running, the photos just keep going.
- **Button only:** a **Map** button appears in the corner (move the mouse or
  touch the screen to see it). Press it, or the **C** key, for the map full
  screen; **Esc** or **Close map** goes back. Storm mode never shows the
  ChronAlert map on its own, so the radar you see in a warning is always the
  dashboard's.

To set it up on the Mac Pro / any Linux desktop:

1. Download the Linux AppImage from <https://chronalert.com/download> into
   `~/Applications` (make the folder if it is missing). Nothing to install.
2. On the phone, Settings → **ChronAlert** → **Keep ChronAlert running**: press
   **Find it** (it looks in `~/Applications`, `~/Downloads` and your home
   folder), then **Start ChronAlert with the dashboard**. From now on the
   computer starts ChronAlert at boot, without its own window, and restarts it
   if it ever stops. The line above the buttons tells you whether it is
   running and at which address.
3. Open ChronAlert once in a browser on the computer (`http://localhost:8420`)
   to pick your country and location inside it.
4. Still on the phone, choose *Rotate with the photos* or *Button only* at the
   top of the card and press **Save**. Leave the address blank when ChronAlert
   runs on the dashboard computer; otherwise enter `http://<that-computer>:8420/`.
5. To open ChronAlert on your phone too, open its port in the firewall once:
   `sudo ufw allow 8420/tcp`.

If the Map button says ChronAlert isn't running, that is exactly what it
means: nothing is answering on the computer. Press **Check again** on the
settings page; if the service is on but still not running, start the AppImage
by hand in a terminal to see its error (`~/Applications/ChronAlert*.AppImage
--no-browser`). A missing `libfuse.so.2` message means `sudo pacman -S fuse2`
on Omarchy. ChronAlert moves to port 8421 and up when 8420 is busy; the
dashboard checks those too.

If the map stays blank inside the dashboard (some apps refuse to be shown
inside another page), set *Open full screen as* to **A separate window**. The
Map button then opens ChronAlert in its own Chromium window on the TV;
Alt+Tab or closing it brings the dashboard back.

### God's Eye View globe

[God's Eye View](https://github.com/bilawalsidhu/gods-eye-view) is a free 3D
globe in the browser: live aircraft, ships, satellites, launches, public
cameras, earthquakes, fires and much more, all from public sources, no API keys
needed. The dashboard can install it, keep it running and show it full screen
from the ☰ menu (**Globe**, or the **V** key); **✕ Close globe** or **Esc**
brings the dashboard back.

To set it up (any Linux desktop, the Mac Pro included):

1. On the phone: Settings → **God's Eye View globe** → **Install God's Eye
   View**. This downloads the app into `~/Applications/gods-eye-view` and its
   packages (about 500 MB, a few minutes), fetches a private copy of Node.js 24
   if the computer has no Node 24/26, starts the app as a service that comes
   back after reboots, and turns on the Globe button. The log on the page shows
   progress.
2. On the TV: ☰ → **Globe**. The first start takes a little while (the app
   builds itself); after that it opens in a few seconds.

Prefer the terminal? `bash ~/WatcherV1/dashboard/deploy/globe.sh install`, then
press **Start the globe with the dashboard** on the phone. **Update God's Eye
View** (same button later) pulls the newest version.

How it is shown: the app refuses to appear inside another web page, so the
dashboard serves it through its own port under the name `globe.localhost`
(browsers treat every `*.localhost` name as "this computer"). That is why the
Globe button works on the TV itself and not on a phone that opened the TV page.
Only connections from the dashboard computer are passed through; the app stays
unreachable from the network, as it is on its own.

Optional API keys (Cesium ion for photoreal 3D, Google Maps, cameras…) are
added inside the app: open `http://localhost:4173` in a browser on the
dashboard computer itself and use its **Provider Settings**. The app only
shows that page there.

### What's next, under the clock

One line under the clock always shows what is coming up: a live game with its
score, the next calendar event ("Lunch in 2 h", "Tomorrow 12 PM Lunch"), the
next team game within a week, and the nearest countdown when the countdown
column is not already showing it. It refreshes every minute. The small dot in
the clock panel's corner is the dashboard's own health: green when every feed
is fresh, amber when something is stale, red when a feed has no data (hover it
with a mouse to see which).

### Text size, and a TV that cuts off the edges

Settings → **Screen & desktop** has two choices for how the picture fits your TV.

- **Text size on the TV**: Normal, Large (8% bigger) or Extra large (15%
  bigger). Everything grows together, so each panel shows a little less: the
  Home page's weather panel drops its day-by-day forecast first, for example.
  The full-screen pages (Weather, Family, Scores, News, Markets) cope best with
  the larger sizes.
- **Empty margin round the edge**: None, Small (2%), Medium (3.5%) or Large
  (5%). Some TVs enlarge the picture slightly and cut off its edges
  ("overscan"). If the clock or the news ticker touches or runs off the edge of
  your TV, pick a margin, or better, look in the TV's own picture menu for a
  setting called "Just Scan", "Screen Fit", "Native" or "1:1" and choose that.

Both take effect on the TV within a minute of saving.

### Night mode

Settings → Screen → **Night mode** (on by default, 22:00 to 06:00): the board
dims, the LED clock turns deep red, the neon clock glows a soft red, photos
change three times slower with a longer fade, and the weather icon stops
moving. It never fights the screen-off schedule; when the screen is off, it is
off.

### Family messages

Phone → Notes → **Post a message to the TV**. Type the message, your name (the
phone remembers it) and how long it should stay: until midnight (default), 1
hour, 4 hours, or until removed. Within half a minute it shows as a banner
across the photo panel with your name and the time; several messages take
turns every 8 seconds, and a new one also pops up in the middle of the screen
for a moment. Remove one early from the same page.

### Packages

Phone → **Packages**: paste a tracking number and what it is ("New shoes"). The
carrier (UPS, FedEx, USPS, Amazon, DHL and most others) is recognised by
itself. The TV lists packages under the to-do list with the carrier, the last
place seen and the status; "Out for delivery · Arriving today" is highlighted,
and delivered ones disappear after two days.

It needs a free 17TRACK API key:

1. Sign up at [api.17track.net](https://api.17track.net) and copy the key from
   its dashboard (Settings → Security → API key).
2. Phone → Settings → **Keys & links** → *17TRACK API key* → Save.

Adding a number uses one unit of the account's quota (a free account comes
with a couple of hundred); checking a package's status afterwards is free. The
dashboard checks every 30 minutes.

### Photo captions and "on this day"

Photos you add keep the date and place the phone recorded in them, so the
slideshow can say "Lincoln, Nebraska · July 2019" in the corner. A photo taken
within three days of today's date in an earlier year is a memory: it leads the
slideshow and its caption carries an **On this day** tag. Both are on by
default and can be switched off under Settings → Photos. Place names come from
OpenStreetMap's Nominatim service, a few new spots per scan, and are cached;
screenshots, scanned prints and photos sent through chat apps usually have no
date or place, and simply get no caption.

### Reaching the dashboard from away from home

The dashboard only listens on your home network. To open the phone page (or
the board itself) from anywhere, it can run a **Cloudflare Tunnel**: Cloudflare
gives it a real `https://` name on a domain you own, nothing is opened on your
router, and you can put a login page in front of it. It is free.

On Cloudflare's side (once, in a browser):

1. Make a free account at cloudflare.com and add a domain you own. Cloudflare
   walks you through pointing the domain's nameservers at it (a few dollars a
   year buys a domain there too).
2. Open **Zero Trust → Networks → Tunnels → Create a tunnel**, choose
   *Cloudflared*, give it a name. On the next screen copy the long token from
   the install command it shows (everything after `--token`).
3. On the tunnel's **Public hostname** tab add a name such as
   `board.yourdomain.com` with service **HTTP** and URL `localhost:8080` (the
   dashboard's port).

On the phone: **System → Remote access**, paste the token and the name, press
**Install & start the tunnel**. The dashboard downloads `cloudflared` into its
own folder, starts it as a service that survives reboots, and the status line
turns to *Connected* within a minute. From then on
`https://board.yourdomain.com/manage` works from anywhere; the TV page is at
the plain name.

Before you rely on it:

- **Set a PIN of six or more characters first** (Settings → Keys & links).
  The tunnel will not start without one. From outside your home, nothing can
  be seen or changed until the PIN has been entered: the calendar, notes,
  photos and settings all sit behind it. At home the TV and your Wi-Fi work as
  before.
- **Add a login page** (recommended): in Cloudflare, **Zero Trust → Access →
  Applications → Add an application → Self-hosted**, the same name, and a
  policy that allows your family's email addresses. Visitors then get a
  one-time code by email before they see anything at all.
- The **Globe** button only works on the TV itself; everything else, including
  posting messages, packages and photo uploads, works remotely.

### Countdowns

Settings → Countdowns: a title, a date and an optional emoji. The clock panel
shows up to three upcoming countdowns. Past dates disappear by themselves.

### Favorite teams

Settings → Sports teams: search by name (college and pro football, basketball,
baseball, hockey, MLS) and pick a team; search again to add more. The tile
shows the record and standing, the next game with TV channel, the last result,
and the live score while a game is on; before a game it counts down ("Kickoff
in 3 h 16 m", "Tomorrow 2:30 PM") in the clock style's own font. With several teams the tile rotates
through them every 12 seconds (small dots show which one is up); a team that
is playing right now gets a double-length turn with the live score and clock. The data comes from ESPN's public
site.

### Scoreboard (every game today)

Press **G** on the TV, or the **Scores** corner button, for a full-screen
scoreboard like the ESPN app: one league at a time (← → or the chips at the
top switch leagues), a card per game with logos, records, rankings, the score,
the clock or kickoff time, the TV channel, down-and-distance while a football
game is live, and the betting line before it starts. Your own teams come first
with a blue edge; live games glow red. It refreshes every 30 seconds while
open and scrolls by itself when there are more games than fit. The phone's
**Scores** tab shows the same board. The **All** chip shows every league at
once, grouped, with your teams' games at the top.

Settings → **Scoreboard leagues** picks which leagues to offer: NFL, college
football, NBA, college basketball, MLB, NHL, WNBA, MLS, college baseball,
women's college volleyball, and Nebraska high school football, volleyball,
boys and girls basketball, wrestling, softball, baseball and soccer. High
school scores come from the NSAA's weekly score pages: final scores as
schools report them, no live clock, and a game whose score hasn't been
reported shows as "No score reported yet". Type your local schools into
**Your local high schools** so their games sort first. College wrestling has
no free score feed (ESPN and NCAA.com don't publish one), so it isn't offered.

**When the usual scores source is down.** The scores come from ESPN. If ESPN
does not answer, **NHL** and **MLB** scores switch by themselves to the leagues'
own free scoreboards (NHL.com and MLB.com), and the line at the top of the board
says so; they switch back as soon as ESPN answers. From there you get the score,
the period or inning, records and the winner, but not the betting line. The
other leagues have no free scoreboard of their own that needs no sign-up (the
NBA's refused the test connection, and the NFL and the colleges publish none),
so those show "the scores site did not answer" until ESPN is back. The
favourite-teams box on the Home page uses ESPN only.

### Turning the TV off at night

Settings → Screen schedule: a time to turn the screen off and a time to turn it
back on (for example 23:00 and 06:00), plus an optional time from which the page
dims. The Pi switches its HDMI output off at bedtime and on in the morning. If
your TV has HDMI-CEC switched on (Samsung "Anynet+", LG "SimpLink", Sony "Bravia
Sync", usually on by default), the TV itself goes to standby and wakes up too.
The page also goes black during off hours, so even a TV without CEC shows
nothing bright.

Try it from the System tab with **Screen off now** and **Screen on now**. If
the TV does not come back on by itself, turn CEC on in the TV's menu or just
switch the TV on with its remote; the dashboard is already running.
If a scheduled switch does not work (for example the computer was still
starting up), the dashboard tries again every five minutes until it does.
"HDMI control: only dim the page" turns the output switching off and keeps the
black overlay.

On a mini PC or the Mac Pro there is no CEC: the picture is switched off and on
(on Omarchy through Hyprland's own display power control) but the TV stays
powered. Most TVs go to sleep by themselves a few minutes after the signal
stops and wake when it returns; if yours doesn't, use the TV's sleep timer, or
add a Pulse-Eight USB-CEC adapter later and the scripts will use it.

### Backups (and putting one back)

Every night at 3:15 the dashboard saves one small file with your settings, your
keys and links, and the family's data: to-do list, notes, messages, events,
chores, packages, camera passwords and the Spotify sign-in. The files go in
`~/WatcherBackups` and the newest 14 are kept. Nothing to set up; it is on from
the first night.

**System tab → Backups** shows the saved backups and lets you:

- **Back up now**: do it before trying something you might regret.
- **Restore**: put one back. What you have now is saved first (as a backup
  marked "saved before a restore"), so a restore can itself be undone.
- Change the time, the number kept, and the **folder**.

Two things worth doing once:

1. **Use a second drive.** A folder on the same disk protects you from a
   mistake, not from the disk dying. Plug in any USB stick, open the Files app to
   see where it appears (on Omarchy something like
   `/run/media/yourname/USBNAME`), and set the folder to
   `/run/media/yourname/USBNAME/WatcherBackups`.
2. **Turn on "Also copy the photos there"** once the folder is on that second
   drive. Only new photos are copied each night, and nothing is ever deleted
   from the copy, so a photo removed by accident is still there.

A backup file holds your keys and camera passwords. It can only be read by your
own account on the computer; treat the USB stick like a house key.

If a backup fails (the stick was unplugged, the disk is full) the settings page
says so in a yellow box at the top, and the dashboard tries again every hour.

### Keeping watch (the dashboard checks itself)

Once a minute the dashboard checks the things that tend to go wrong quietly:

- the TV page (it reports in every minute; if the browser window is open but the
  page inside has frozen, the window is closed and opened again, at most three
  times a day),
- every data source (weather, news, calendar and so on) that has stopped
  updating for more than two hours,
- the camera bridge and the remote-access tunnel, if you use them,
- last night's backup, and free disk space.

Anything wrong shows as a **yellow box at the top of the settings page**, on
every tab, in plain words. It goes away by itself when the problem does.

**To get a message on your phone instead of having to look** (free, optional):

1. Install the **ntfy** app (App Store or Google Play). No account is needed.
2. System tab → Keeping watch → **Make one for me** → **Save**.
3. In the ntfy app press **+** and type in the same topic name.
4. Press **Send a test**. The message should arrive within a few seconds.

A problem has to last ten minutes before a message is sent, each problem is sent
once, and you get one "OK again" message when everything is fixed. Messages
only say what is wrong; they never contain names, addresses or keys. The topic
name works like a password (anyone who knows it could read the messages), which
is why the button makes a long random one.

### Spotify on the TV

The dashboard can show what's playing on your Spotify account and, with one
more step, play music itself through the TV's speakers: the computer becomes a
Spotify speaker named **Dashboard**, and the TV gets a **Music** button (key
**M**) with your playlists, albums and liked songs. Spotify Premium is required.

**One-time connection.** Spotify's rules make this a bit fiddly, so the Music
tab walks you through it:

1. On a computer, go to <https://developer.spotify.com/dashboard>, log in and
   create an app with any name.
2. Under **Redirect URIs** paste exactly `http://127.0.0.1:8080/api/spotify/callback`
   (the Music tab shows the exact value for your port).
3. Copy the app's **Client ID** into Settings → Keys & links.
4. On the Music tab press **Connect Spotify** and approve. Your browser then
   lands on a page that cannot load (Spotify only allows that local address).
   Copy that page's address from the address bar and paste it into the box on
   the Music tab, then press **Finish connecting**. (If you connected before the
   "Play on the TV" feature existed, press **Reconnect for playback permission**
   once; same steps.)

**Play on the TV.** Still on the Music tab, under *Play on the TV*:

1. Press **Keep the Spotify player running**. On Omarchy the installer already
   put the `spotifyd` program in place; on a Raspberry Pi download the
   `spotifyd-linux-armhf-default.tar.gz` (Pi 4/5: `aarch64`) from
   <https://github.com/Spotifyd/spotifyd/releases>, unpack it, and put the
   `spotifyd` file in `~/.local/bin` first.
2. Pair it once: open Spotify on your phone (same Wi-Fi), tap the speaker /
   devices icon and choose **Dashboard**. From then on the TV can start music
   on its own.
3. **Sound output:** pick *TV / monitor over HDMI* and press **Use this**, then
   **Test sound**. You should hear a short tone from the TV. If HDMI is greyed
   out as "nothing plugged in", the cable or adapter is not carrying audio; plug
   speakers or a cable to the TV's audio-in into the back and pick **Headphone
   jack** or **Line out** instead. (The Mac Pro does not notice a plug being
   inserted on its own, so picking the jack here is what actually switches the
   sound away from its internal speaker. The dashboard re-applies your choice
   every time it starts.)
4. On the TV, press **M** (or the Music corner button) and tap a playlist. The
   same playlists and the play / pause / skip / volume buttons are on the phone's
   Music tab too.

The card over the photos hides when nothing is playing, and **Disconnect** on
the Music tab removes the connection.

## If something goes wrong

- **System tab** shows what is still missing and lets you restart.
- **A yellow box at the top of the settings page** lists anything the dashboard
  found wrong with itself (see "Keeping watch" above).
- **A yellow box that starts with "config.yaml:"** means a setting in that
  file has a value the dashboard can't use (this only happens after editing the
  file by hand). It names the setting and what is being used instead. Fix the
  line, or simply set it again on the settings page and press Save.
- **A setting went wrong and you can't tell which:** System tab → Backups →
  **Restore** last night's backup.
- **See what the server is doing:** `journalctl -u dashboard -f`
- **Check every data source:** `curl http://localhost:8080/api/health` (the
  small dot in the clock panel's corner shows the same thing at a glance)
- **Packages say "No tracking info yet" for hours:** some carriers only report
  once the package is scanned; if it never changes, check the number on the
  carrier's site. "Add your 17TRACK API key first" means the key is missing
  under Settings → Keys & links; a 17TRACK error about quota means the free
  allowance is used up.
- **Remote access says "Running but not connected":** the token is wrong or
  was pasted with a line break; copy it again from Cloudflare and press
  Install & start once more. `journalctl --user -u tunnel -n 30` on the
  computer shows cloudflared's own messages.
- **Remote access shows nothing, or says it needs a PIN:** set a PIN of six or
  more characters under Settings → Keys & links while you are at home. The
  dashboard shows nothing to visitors from outside the house without one.
- **"Too many wrong PINs":** wait for the time it says (at most 15 minutes) and
  try again. Phones that are already signed in keep working meanwhile.
- **Photo captions never show a place:** the computer could not reach
  OpenStreetMap when the photo was scanned; it tries again on the next scan.
  Photos without a recorded date or place (screenshots, scans, pictures sent
  through chat apps) get no caption at all.
- **The TV says "Waiting for the dashboard to start":** the screen came up
  before the dashboard's server, or the server is restarting (an update, a
  crash). The page keeps trying and opens the dashboard by itself; if it
  stays for more than a minute or two, look at `journalctl -u dashboard -n 50`.
- **Dashboard closed and you want it back:** desktop icon, app menu, or the
  phone's System tab.
- **TV does not switch off or on with the schedule:** the Pi 5 has a CEC
  adapter per HDMI port and the scripts try both; make sure CEC is on in the
  TV's menu. The HDMI output itself is switched regardless.
- **Black screen after boot on the Pi:** run
  `OZONE_PLATFORM=x11 ~/WatcherV1/dashboard/deploy/kiosk.sh` in a terminal.
  If that works, edit `~/.config/labwc/autostart` and add `OZONE_PLATFORM=x11`
  in front of the kiosk line.
- **Calendar shows "Busy" instead of event names:** re-publish the calendar
  with **Can view all details**.
- **Calendar changes take a while to appear:** Microsoft refreshes published
  calendar links on its own schedule, sometimes a few hours behind.
- **Extra dashboard windows keep appearing (Omarchy 4.6 or later):** Omarchy
  now keeps a hidden browser running ("browser prewarm"), and older copies of
  the dashboard opened inside it. The dashboard now uses its own browser
  profile (`~/.local/share/watcher-dashboard/browser`) and closes leftover
  copies that your everyday browser brings back. After updating, restart the
  computer once. Nothing needs to change in Omarchy.
- **Omarchy shows the lock screen over the dashboard:** check "Stop the
  desktop's idle screen lock" under Settings → Screen & desktop, or press
  `Super + Ctrl + I`.
- **Red "no data" on every panel right after a reboot:** the computer's Wi-Fi
  came up after the dashboard did. The dashboard waits for the network before
  its first fetch, retries every 10–30 seconds while offline, and in the
  meantime shows the last data it saved (weather, calendar, stocks, sports,
  news) with an amber "updated … ago" note. If the red notes stay for more than
  a minute after Wi-Fi connects, check `journalctl -u dashboard -f`.
- **Globe says "God's Eye View isn't running":** on the phone, Settings →
  God's Eye View globe → **Check again**. If it is installed but not running,
  press **Start the globe with the dashboard**; if that fails, run
  `systemctl --user status globe` and `journalctl --user -u globe -n 50` on the
  computer. The first start after an install or update can take a minute.
- **Globe is choppy or black:** it needs a graphics card with working 3D in
  Chromium. Inside the app, turn off layers you do not use and the 3D
  buildings. On very old machines it will stay slow.
- **Globe install says Node.js is missing or too old:** the install downloads
  its own Node.js 24 into `~/.local/share/watcher-dashboard/node`; if the
  download failed (no internet at the time), press Install again.
- **Phone says the page took too long to respond, but it works on the
  computer itself:** the computer's firewall is blocking it. Omarchy turns on
  `ufw`; run `sudo ufw allow 8080/tcp` (the installer now does this for you)
  and try again.
- **Music: "player isn't paired yet":** open Spotify on your phone on the same
  Wi-Fi, tap the speaker icon and choose Dashboard once. If Dashboard is not
  listed there, the player isn't running (Music tab → Check again) or the
  firewall is blocking discovery (the installer opens it; by hand:
  `sudo ufw allow 5353/udp && sudo ufw allow 1234/tcp`).
- **Music plays but no sound from the TV / sound comes from the computer's own
  little speaker:** Music tab → Sound output → pick the HDMI entry, Headphone
  jack or Line out (whichever is wired to your speakers) → Use this → Test
  sound. The player follows the default output. By hand:
  `pactl set-sink-port alsa_output.pci-0000_00_1b.0.analog-stereo analog-output-headphones`.
- **Forgot the PIN:** on the computer, edit `~/WatcherV1/dashboard/.env`, clear the
  `DASHBOARD_PIN=` line, and restart the service.
- **Test the page without internet or keys:** set `DASHBOARD_MOCK=1` in
  `.env`; every panel then shows sample data.

## Updating later

System tab → **Update to latest version**. It downloads the newest code,
installs the packages that version was tested with, and restarts. The TV
notices the restart and loads the new page by itself within a minute. If the
button says "Already up to date", it is.

By hand, at the computer: `cd ~/WatcherV1 && git pull`, then
`cd dashboard && bash deploy/packages.sh && sudo systemctl restart dashboard`.

What keeps an update safe:

- **Packages are pinned and checked.** `requirements.lock` lists the exact
  version of every Python package, each with a checksum. A download that does
  not match is refused. (On a Python the tested set does not support, the
  installer says so and falls back to the newest compatible versions.)
- **Add-ons are checked where they can be.** The tunnel program is compared
  with the checksum published for it and thrown away if it differs. The camera
  bridge is built from one named version; the first install writes down exactly
  which code that was, and a later install refuses to build if the same version
  name has been pointed at different code. The globe follows its newest
  version; each update writes down the old and new one and prints the command
  that goes back. These notes are in `~/.local/share/watcher-dashboard/pins`.
- **Last night's backup** (System tab → Backups) is there if an update goes
  badly.

**The computer's own updates** (Omarchy/Arch: `sudo pacman -Syu`, or the
Update item in the Omarchy menu) are not run by the dashboard, on purpose: a
system update has changed how the desktop works before, and it is better done
when you can look at the TV afterwards. Once a month is a good rhythm. If the
dashboard does not come back the way it was, run `bash deploy/install.sh` again
from `~/WatcherV1/dashboard`; it is safe to repeat.

## For developers

Plain Python 3.11+ and FastAPI on the back end, plain HTML/CSS/JS on the front
end, no build step. Leaflet is vendored under `static/vendor/`. `config.yaml`
is git-ignored; `config.example.yaml` is the template.

Where things are:

| Folder | What is in it |
|---|---|
| `app/main.py` | Starts everything; the TV page's data addresses (`/api/weather` and so on) |
| `app/sources/` | One file per outside source (weather, calendar, scores, news, album...) |
| `app/manage/` | Everything behind the settings page, one file per subject: `signin.py`, `photos.py`, `family.py` (to-do, notes, messages, events, chores), `settings.py` (reading, checking and saving settings), `addons.py`, `lookups.py`, `system.py`, `music.py` |
| `app/schema.py` | Checks `config.yaml` at start, so a hand edit can't stop the dashboard |
| `app/backup.py`, `app/health.py`, `app/cameras.py` | Self-contained features with their own addresses |
| `static/tv/` | The TV page's script, in parts (see below) |
| `static/manage.*` | The settings page |
| `tools/` | Checks and helpers |

**The TV page's script** is the files in `static/tv/`, in name order
(`01-helpers.js` first, `14-boot.js` last). The server joins them into the one
file the page asks for (`/static/app.js`), so there is still no build step:
edit a part, reload the page. They share one scope, so a function in one part
can be used in any other. Two helpers in `01-helpers.js` are worth knowing:

- `timers`: anything that repeats, or that may need calling off, is started
  under a name (`timers.every("clock", 1000, draw)`, `timers.after(...)`,
  `timers.stop(...)`). Starting a name again replaces the old job, so nothing
  runs twice. Type `dashboardTimers()` in the browser's console to see what the
  page is doing.
- `overlays`: every full-screen panel adds itself to one list
  (`overlays.add({ id, isOpen, close, idleMs })`). Escape, the "is something
  covering the board" flag and closing-when-the-room-is-quiet all read that
  list, so a new panel needs one line, not three.

**Checks.** One command runs everything on a throw-away copy with made-up
data, so your real settings, photos and lists are never touched:

```bash
bash tools/run_checks.sh            # no PIN set
bash tools/run_checks.sh abc12345   # the same again with a PIN set
```

It runs the unit checks (`tools/check_parsers.py`), the smoke test
(`tools/smoke.sh`, every `/api/*` address), every TV page at three sizes in a
real browser (`tools/check_tv_pages.mjs`: nothing off the screen, no panel on
top of another, content drawn, no errors), the whole settings page
(`tools/check_manage.mjs`), and then reads the server's log for errors. The
browser parts need Node with Playwright (`npm install playwright &&
npx playwright install chromium`). Add `SHOTS=some/folder` to keep a
screenshot of every TV page. The long part takes about ten minutes.

What those checks cover of the places the bugs used to be:

- **Saving:** two saves at the same moment both land; the previous file is
  kept as `config.yaml.bak`; a damaged or hand-edited file still starts the
  dashboard; one card's save does not lose what is typed in another.
- **Restarts:** the last good data survives a restart and is shown until the
  first fetch; people stay signed in; the TV keeps its page and waits while the
  server is away, and loads the new page once it is back; a frozen TV page is
  reopened (at most three times a day); the Update button restarts only when
  there is new code.
- **Outages:** a source that stops answering is marked out of date after the
  right time; the second scores source takes over for the NHL and MLB; a storm
  warning that has ended leaves the screen, and one you put away stays away;
  full-screen panels and the settings page go back to the dashboard when
  nobody touches anything.

GitHub runs the same checks on every change and once a week
(`.github/workflows/dashboard-checks.yml`), and looks every locked package up
against the public list of known security problems (`pip-audit`).

Other commands:

```bash
python3 -m venv .venv && bash deploy/packages.sh      # the tested package versions (requirements.lock)
bash tools/relock.sh                                # refresh requirements.lock (needs uv)
.venv/bin/python tools/make_sample_photos.py        # three sample photos
DASHBOARD_MOCK=1 .venv/bin/uvicorn app.main:app --port 8080   # sample data, no network needed
.venv/bin/python tools/check_calendar.py            # recurring-event parsing checks
node tools/screenshot.mjs http://127.0.0.1:8080 out.png
```

Data sources and their terms: [Open-Meteo](https://open-meteo.com/) (free for
non-commercial use, weather and air quality), the [National Weather Service API](https://www.weather.gov/documentation/services-web-api)
(free, US), [RainViewer](https://www.rainviewer.com/api.html) (free for personal use,
attribution shown on the map), [Finnhub](https://finnhub.io/) (free tier), ESPN's public
site API (unofficial; the sports tile fails softly if it changes), Esri World Dark Gray
basemap tiles, [zippopotam.us](https://www.zippopotam.us/) for ZIP lookups, and each
news site's public RSS feed.
