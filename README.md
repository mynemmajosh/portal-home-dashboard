# Portal Home Dashboard

Turn a Meta (Facebook) Portal into a home dashboard for your self-hosted setup:

- 📷 **Photo slideshow** from [Immich]: one or several people's libraries, mixed together
- 🎥 **Camera wall** from [Frigate]: tap any camera for full screen
- 🔔 **Doorbell pop-up**: when the Reolink doorbell is pressed, the Portal chimes and shows the door **live**,
  and you can **hear and talk to the visitor**
- 📸 **Missed visitors**: a snapshot of everyone who rang, with the time
- ☀️ **Weather** (Open-Meteo, no API key), 📅 **calendars** (any iCal link), 🗑️ **bin days** (from your council's calendar link)
- 🌙 **Night mode**: a dim clock overnight, but the doorbell still pops up
- 🎄 **Seasonal themes** (Christmas, Halloween, birthdays and more) that change the decorations and the doorbell tune
- 📺 **Google TV app**: dashboard screensaver, and the doorbell pops up over whatever you're watching
- 🎯 **PTZ cameras follow people**, ⚙️ **settings page** with a PIN, 📶 **guest Wi-Fi QR** after a ring
- 🔁 **Starts itself** after a power cut (with Termux:Boot, see the Portal guide)

It runs as one small Python container (for example on Unraid) and the Portal shows it full-screen in its browser.

```
Portal browser ──► dashboard :8090 ──► Immich          (photos)
       │                         ├──► Frigate :8971   (snapshots, doorbell call setup)
       │                         ├──► Reolink doorbell (button presses)
       │                         └──► Open-Meteo / iCal calendars
       └──── live video + two-way audio (WebRTC) ────► Frigate go2rtc :8555
```

> Not affiliated with Meta, Reolink, Frigate or Immich.

---

## What you need

| | |
|---|---|
| **Immich** | One API key per person whose photos you want to show |
| **Frigate** 0.14+ | A login for the authenticated port (8971), and port 8555 (WebRTC) reachable from the Portal |
| **Reolink doorbell** | Its IP, username and password (password **without `#`**, see below) |
| **A server** | Anything that runs Docker (Unraid, a Pi, a NAS) or Python 3.11+ |
| **Portal** | Any Portal with the browser. Talking, auto-start and kiosk tweaks need [OpenPortal](https://openportal.cc) (USB, one-time setup) |

---

## 1. Configure

```bash
cp config.example.json config.json
```

Edit `config.json`:

| Setting | What to put |
|---|---|
| `immich.url` | Your Immich address, for example `http://192.168.1.10:2283` |
| `immich.api_keys` | One key per person: Immich → profile → **Account Settings → API Keys**. Needs `asset.read` + `asset.view`. Each key shows only that person's photos |
| `immich.album_id` | Optional: only show one album (copy the ID from the album's address) |
| `frigate.url` | `https://<frigate-ip>:8971` (the self-signed certificate is fine) |
| `frigate.username/password` | A Frigate login (a **viewer** account is enough) |
| `frigate.cameras` | Camera names **exactly as in Frigate's config** (for example `Door_bell`, not "Door bell") |
| `reolink.*` | Doorbell IP and login. **The password must not contain `#`**: the Reolink library can't log in with it |
| `dashboard.doorbell_camera` | The Frigate camera to pop up when someone rings |
| `dashboard.doorbell_stream` | Optional: the go2rtc stream for the live call (defaults to the camera name). Use the `_sub` stream if video is laggy |
| `dashboard.night_start/end` | Night mode hours, for example `23:00` to `07:00`. Leave empty to turn it off |
| `weather.town` | Your town (looked up on Open-Meteo). `country` is a 2-letter code |
| `calendars` | Any number of iCal links (`https://` or `webcal://`): Google "secret address in iCal format", iCloud public calendar, Outlook published ICS |
| `ring_token` | Optional password for the `/api/ring` test link |

`config.json` is in `.gitignore`. **Never commit it**, because it contains your passwords.

---

## 2. Frigate: add doorbell audio for the live call

The live pop-up uses WebRTC (needed for talking back). Reolink doorbells send AAC audio, which WebRTC can't play,
so ask go2rtc to also produce Opus. In Frigate's `config.yml`, add the last line to your doorbell's go2rtc stream:

```yaml
go2rtc:
  streams:
    Door_bell:
      - rtsp://user:pass@192.168.1.20:554/Preview_01_main
      - "ffmpeg:Door_bell#audio=opus"      # ← add this
```

Restart Frigate. Talking back needs nothing extra: Reolink doorbells expose an audio back-channel that go2rtc uses
automatically. Make sure Frigate's `go2rtc.webrtc.candidates` includes `<server-ip>:8555` and port 8555 is published.

---

## 3. Run it

### Docker Compose

```bash
docker compose up -d --build
```

### Unraid (terminal)

Copy this folder to `/mnt/user/appdata/portal-dashboard`, create your `config.json`, then:

```bash
cd /mnt/user/appdata/portal-dashboard
mkdir -p backups
docker build -t portal-dashboard .
docker run -d --name portal-dashboard --restart unless-stopped -p 8090:8090 \
  -v /mnt/user/appdata/portal-dashboard/config.json:/app/config.json \
  -v /mnt/user/appdata/portal-dashboard/backups:/app/backups \
  -v /mnt/user/appdata/portal-dashboard/static:/app/static:ro \
  -v /mnt/user/appdata/portal-dashboard/server.py:/app/server.py:ro \
  portal-dashboard
```

**Settings page:** open `http://<server-ip>:8090/settings` on a phone or PC. The first visit asks you to choose a
PIN. Everything in `config.json` can be changed there (passwords and API keys are never shown; leave them blank
to keep them). Saving keeps the last 10 versions in `backups/` and restarts the dashboard to apply the changes.
`config.json` must be mounted **without** `:ro` for this (as above).

After editing `config.json` by hand or updating files: `docker restart portal-dashboard`.
Only a change to `requirements.txt` needs a rebuild.

### Without Docker

```bash
pip install -r requirements.txt
python server.py
```

Open **`http://<server-ip>:8090`** (note: **http**, not https).
You should see `Listening for doorbell presses on …` in the log.

---

## 4. Set up the Portal

Basic use: open the Portal's **Browser**, go to `http://<server-ip>:8090` and tap the screen once for full screen.

To make it a proper always-on display (screen never sleeps, no photo-frame takeover, **talk to visitors**,
chime without a tap, and **opens by itself after a power cut**), follow
**[docs/portal-setup.md](docs/portal-setup.md)**.

---

## Using it

- **Doorbell rings** → chime, red "Someone is at the door" banner, live video with sound.
  Tap **🎤 Tap to talk** to speak, then tap again to stop. **Close** ends the call (it also closes by itself after `alert_seconds` if nobody's talking).
- **Tap any camera tile** for full screen (the doorbell tile opens a live call).
- **PTZ cameras follow people**: for pan/tilt cameras that Frigate's own autotracker can't drive (no "relative
  FOV" moves – only continuous move), the dashboard server nudges the camera towards a moving person using
  Frigate's person detections, and goes back to a home preset when nobody's been seen for a while. Turn it on per
  camera in `/settings` → *PTZ cameras follow people*. For going home, add the camera's own login there (Hikvision-style
  ISAPI cameras), point the camera where you want it and press **Save current view as home**. Left/right only by
  default; *Also follow up and down* turns on tilt (some cameras handle it badly). It's simpler than Frigate's
  autotracker: expect short steps, not smooth panning.
- **Guest Wi-Fi QR code**: for an hour after the doorbell rings (adjustable), a QR code in the bottom-right of
  the photos joins your guest Wi-Fi when scanned with a phone camera. Set it up under *Guest Wi-Fi* in `/settings`.
- **Talk from the TV**: when the doorbell pops up on a Google TV, press **OK** on the remote and the Portal opens
  the call with its microphone on ("🎤 Talking from the TV"); OK again turns it off (it also switches off after 2 minutes).
- **Now playing**: the Google TV app reports what each TV is playing (e.g. "▶ Family room TV: Netflix · …"),
  shown under the weather. Needs `adb shell cmd notification allow_listener com.homedashboard.tv/com.homedashboard.tv.NowPlayingListener`.
- **Seasonal themes** change the decorations, the doorbell tune and the doorbell banner, and mix in photos taken
  on the same occasion in past years:

  | Theme | When | Decorations | Doorbell |
  |---|---|---|---|
  | Christmas | all of December | snow, "N sleeps until Christmas" | Jingle Bells, "Ho ho ho" banner |
  | New Year | 1 January | fireworks | bright arpeggio |
  | Valentine's | 14 February | floating hearts | bright arpeggio |
  | Easter | Easter Sunday | chicks, tulips, eggs | bright arpeggio |
  | May the 4th | 4 May | glowing lightsabers, twinkling stars | saber ignite-hum-swoosh, "May the 4th be with you" |
  | Halloween | 31 October | bats, ghosts, flickering pumpkins | spooky organ, "Trick or treat!" |
  | Bonfire Night | 5 November | fireworks | bright arpeggio |
  | Pancake Day | Shrove Tuesday | pancakes flipping out of pans | "boing" flips |
  | St Patrick's Day | 17 March | shamrocks, clovers, rainbows | a little jig |
  | Mother's Day | Mothering Sunday (UK) | falling flowers | bright arpeggio |
  | Father's Day | 3rd Sunday in June | trophies, stars, ties | bright arpeggio |
  | Pirate Day | 19 September | anchors, parrots, treasure, a ship on the waves | sea-shanty "yo-ho" |
  | Remembrance Day | 11 November | slowly falling poppies, "Lest we forget" | normal |
  | Snow day | whenever the forecast says it's snowing | snow | normal |

  At Christmas, Santa's sleigh flies over now and then, and a little elf 🧝 pops up.

  **Your own characters**: put pictures in `static/characters/<theme>/` (e.g. `static/characters/christmas/elf.gif`)
  and one pops up from the bottom of the photo every 1–2 minutes during that theme, taking turns. A picture with
  `grinch` in its file name tiptoes across the bottom instead. PNGs or animated GIFs with a see-through background
  look best; no restart needed. Preview one with `?theme=christmas&char=elf`. (Use pictures you have the rights to.)

  **Birthdays**: add `"birthdays": [{"name": "Alex", "date": "1990-06-01"}]` at the top level of `config.json`.
  On the day: balloons and confetti, "🎂 Happy Birthday Alex! 🎈 Alex is 36 today", the doorbell plays
  *Happy Birthday* with a "Happy Birthday Alex!" banner, and the slideshow shows photos of Alex (if that face is
  named in Immich → People) or else photos taken on Alex's birthday in past years. A birthday beats any other theme.
  Preview with `?theme=birthday&name=Alex`.

  Set `"theme": "off"` under `dashboard` to turn them off, or e.g. `"theme": "halloween"` to force one.
  Preview any theme by adding `?theme=halloween` to the dashboard address.
- **Cameras that see a person move to the top.** The dashboard follows Frigate's live activity feed. A camera
  with a moving person goes to the top with a red border and "🚶 person", and stays near the top for a minute
  afterwards. Other cameras keep your order from `cameras`. Options under `dashboard`:
  `"sort_labels": ["person", "car", "dog"]` to include other Frigate objects, `"sort_on_motion": true` to also
  move cameras on plain motion (orange border), or `"sort_cameras_by_activity": false` to turn it off.
- **Those cameras also play live** (red "● LIVE" tag) while someone is there and for a minute afterwards, then go
  back to snapshots. This uses Frigate's MJPEG feed at its detect rate (about 5 fps, ~150 KB/s per camera), which
  every browser can show, unlike H.265 WebRTC. `"max_live_tiles": 3` limits how many play at once per screen;
  `"live_on_activity": false` turns it off. Live tiles pause while a full-screen view or night mode is up.
- **📷 N visitors** badge (top right) → snapshots of who rang. **Clear all** empties it.
- **Night mode** → tap the dim clock to show the dashboard for 2 minutes.
- **Test the doorbell** from any device: `http://<server-ip>:8090/api/ring` (add `?token=…` if you set `ring_token`).

Open dashboards reload themselves within 2 minutes when `static/index.html` changes.
After a reload the Portal needs one tap to go full screen again (browsers require a tap for that).

---

## Bin days

Many councils publish bin collection dates as a calendar (iCal / `.ics`) link. Add it to `calendars`
and the collections show in the calendar box with the rest of your events.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Page won't open | Use **`http://`**: browsers often switch to `https://` by themselves. Make sure the device isn't on a guest Wi-Fi or mobile data |
| "Can't reach Immich" | Check the API key and that the server can reach the Immich URL |
| Camera tile has a red dot | Camera name doesn't match Frigate exactly, or the Frigate login is wrong |
| No doorbell alert | Check the doorbell IP and password (no `#`). The log should say `Listening for doorbell presses` |
| Live call has no sound | Add the `ffmpeg:…#audio=opus` line to Frigate (step 2) |
| 🎤 says "Talking needs the Portal set up" | The browser blocks the microphone on `http://`. See the microphone section of the Portal guide |
| Live video falls back to snapshots | Port 8555 isn't reachable from the Portal, or `webrtc.candidates` is missing in Frigate |
| No sound until tapped | See "Chime without a tap" in the Portal guide |

---

## Security notes

- The dashboard has **no login**. Run it on your home network only (keep guests on a separate Wi-Fi) and don't port-forward it.
- The settings page is protected by a PIN (stored hashed in `config.json`; 5 wrong tries locks it for a minute).
  Forgot it? Delete the `settings_pin_hash` line from `config.json`, restart, and choose a new one.
- Anyone who can open it can see your cameras and talk through the doorbell.
- Use a **viewer** Frigate account for the dashboard, and consider removing Frigate's unauthenticated port 5000.

## Licence

MIT (see [LICENSE](LICENSE)).

[Immich]: https://immich.app
[Frigate]: https://frigate.video
