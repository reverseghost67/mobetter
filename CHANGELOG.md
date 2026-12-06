# Changelog

## 2026-12-06: neon blue boxes; new screenshots
- Every box (card) now has a neon blue outline with a soft glow, and box titles are neon blue at 16px (were 12px), so the boxes stand apart on the dark page. The plugs panel is now titled "Smart plugs".
- New screenshots in `docs/`: Home on desktop and on a phone (from the pretend receiver, `tools/demo_receiver.py`), Setup on an RX-A3070, and the LIFX, Waxwing and Kodi boxes, all showing the new outlines.

## 2026-12-06: Kasa plugs with newer firmware (TP-Link login)
- `kasa_plugs.py`: newer plug firmware (e.g. an HS103 bought in late 2026, KLAP) answers only after a TP-Link account login. MoBetter now reads an optional login file encrypted with Windows DPAPI (machine scope; default `C:\MediaTools\secrets\kasa-login.bin`, override with `"kasa": {"login_file": ...}`) and uses it for discovery. No file = exactly the old behavior; the login is never logged or shown.
- `tools/save-kasa-login.ps1`: the owner types the login on the MediaTools PC; it is encrypted, locked to Administrators/SYSTEM/the service account, tested on every plug, and the Office page restarts. Relaunches itself in Windows PowerShell 5.1 if started from PowerShell 7, checks for Administrator, logs progress (never the login) and stays open at the end.
- `tools/test-kasa-login.py`: lists every plug on the network as OK/FAIL with the saved login.
- Tip: if a new plug still refuses a correct login, remove it from the Kasa app and add it back (that fixed it here); TP-Link's Me > Settings > Third-Party Compatibility switch may also matter.

## 2026-11-29 (night): survives a Windows restart
- `supervisor.py`: a lock file written before the current boot is now ignored. After a restart Windows can give the old supervisor's process number to another program, so a second MoBetter copy (e.g. a second receiver on another port) refused to start, thinking it was already running. Tip: give each copy's boot task a ~45 s delay so it starts after the network is up.

## 2026-11-29 (evening): Kodi card; AV inputs first
- New optional Kodi card (config `"kodi"`): Start on the TV, one-tap plays and Stop (polite first, then forced). Plays either start Kodi with a file (a scheduled task) or open a file/playlist through Kodi's JSON-RPC remote control (works for playlists and without restarting Kodi; falls back to playing the folder).
- `"enforce"`: chosen Kodi settings (e.g. windowed instead of full screen, the remote-control port) are written into Kodi's settings file before every start.
- Inputs box: groups now run AV, Audio, Streaming, Tuner.

## 2026-11-29: LIFX scenes, effects, zones and Music mode
- LIFX panel: title from config (`lifx_title`), compact layout for many bulbs (whole-room sliders, one chip per bulb in room order, per-bulb sliders behind Details), zone buttons per row (`lifx_rows` + `lifx_zone_names`).
- New `lifx_fx.py`: 12 color scenes (Movie night and Cinema blue light by row, front row off) and 10 moving effects (Breathe, Fireplace, Candlelight, Aurora, Ocean waves, Thunderstorm, Rainbow, Party, Sunrise 20 min, Wind down 30 min). Effects follow the room order (`lifx_order`, `lifx_rows`). At most ~4 messages a second per bulb.
- New `music_lights.py`: Music mode from a USB mic (sounddevice + numpy): bass-beat detection with an adaptive threshold; Pulse or Wave (front to back); every, half or quarter beat; colors from Rainbow, the LIFX color scenes or the light scenes. Opens the mic on the first Windows audio route that works (WASAPI, MME, DirectSound, then WDM-KS) before touching the bulbs; stopping restores every bulb.
- One controller at a time: effects, Music and manual changes stop each other cleanly. New API: GET/POST /api/lifx/fx, GET /api/music/status, POST /api/music/set.
- `tools/restart-mobetter-mini.ps1`: an example Windows restart script that only stops the MoBetter python process (a broader match once stopped its own PowerShell window).

## 2026-11-24: Light scenes that follow the receiver
- New `light_scenes.py` (optional, needs the AiDot panel): named scenes (a white, or colors spread across the bulbs) as chips on the lights card, plus "Auto with input" that applies the scene mapped to an input when the receiver changes to it.
- Safe by design: never acts on start or restart; an input must stay put 8 s (the HDMI watchdog's bounce never triggers it); never switches lights on that are all off; standby changes nothing. Every change is audited.
- Config: `"light_scenes"` in config.json (see the module's docstring). The auto switch is saved in data/light-scenes-state.json.

## 2026-11-24: Stays up by itself
- New `supervisor.py`: runs `server.py` (same arguments), restarts it 5 seconds after any exit, and writes `data/crash.log`
  (time, exit code, how long it ran, its last output) plus `data/server.log` (all output, rotated at 5 MB). Backs off to
  60 s if it dies 5 times in 2 minutes; one supervisor per folder (lock file).
- `server.py` self-check: every minute it asks its own page for `/api/config`; 3 misses in a row = frozen, so it exits
  (code 3) and the supervisor starts a fresh copy. Off with `MOBETTER_NO_SELFCHECK=1`. Output is now line-buffered and
  crashed background threads are logged.
- Memory guard: the self-check logs MoBetter's memory every ~10 minutes and exits (code 4) if it passes 1,500 MB
  (`MOBETTER_MEMORY_LIMIT_MB`), so a leak can never starve the PC again. Found in MINI's event log: on 23 Nov a
  MoBetter process grew to ~61 GB (Windows 'low virtual memory' warnings from 11:04 PM), other apps crashed, then it died.
- Why: on 23 Nov the office instance stopped overnight and stayed down ~10 hours; Windows' "restart on failure" only
  covers a failed START, not a program that dies later.

## 2026-11-23: Kasa smart plugs
- New optional "Plugs" card for TP-Link Kasa smart plugs (python-kasa, all local, no account needed for older plugs such as the HS103): on/off per plug, "x of y on".
- Optional per-plug safety timer `auto_off_minutes` (meant for heaters): MoBetter turns the plug off after it has been on that long, however it was switched on; the card shows the minutes left. Nothing ever switches a plug on by itself.
- Plugs are listed in config.json by host (and MAC, so a changed address is found again by broadcast). Every change is written to the audit log.

## 2026-11-22: AiDot / Linkind Wi-Fi bulbs
- New optional lights card for AiDot (Linkind, made by Leedarson) Wi-Fi bulbs, using the python-aidot library: groups from config.json, scene buttons, color chips + any-color picker, group brightness and warmth, each bulb's own on/off. Local control on the home network after a one-time sign-in that saves only each bulb's key.
- New API: GET /api/aidot/status, POST /api/aidot/set (only bulbs listed in config; every change audited).

## 2026-11-21: more than one receiver
- New: **jump buttons between MoBetter pages.** Run one copy per receiver and list the others under `"peers"` in `config.json`; each page shows a small button per peer in the top bar. See *More than one receiver* in the README.
- `/api/config` now also returns `peers` (name plus port or http(s) URL only; anything else is ignored).
- Compatibility: a second model, **TSR-5830** (RX-V583 twin, firmware 2.87), runs the Home page and the Setup list (settings read from the receiver itself). Changing settings on it has not been tried yet.
- Tests: 13 of 13 pass.
