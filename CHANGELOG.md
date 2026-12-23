# Changelog

## 2.3.0 — 2026-12-23
- **SteamOS (`gst-launch` Mode) Live Mic Mute**: Stock SteamOS handhelds without PyGObject can now mute/unmute the microphone mid-stream via `pactl set-source-output-mute` targeting only Deck Live's mic stream (never muting game audio `.monitor` or Discord/Steam voice chat). Mute state is re-applied cleanly after auto-reconnect.
- **In-Game Stream Health Alerts**: Optional Decky toast notifications on unexpected stream drops, successful reconnects, reconnect timeouts, and sustained frame stalls (2+ consecutive ticks with 30 s cooldown so toasts never spam). Toggleable in the **Setup** tab.
- **Diagnostics Ingest Preflight & Preset Recommendations**: **Run Diagnostics** now checks TCP/TLS reachability and RTT (ms) to the active RTMP(S) ingest host without leaking any stream key, and displays an automatic preset recommendation with a 1-tap **Apply Recommended Preset** button when a change is suggested.
- **Game Help Bookmarks, Recent Games & Fresh `yt-dlp` Pin**:
  - Bookmark favorite boss guides and handheld settings in a persistent **Saved Guides** view.
  - Browse **Recent Games** history right from the Steam Home screen without launching the game first.
  - Bumped the checksum-verified pinned `yt-dlp` zipapp to **2026.12.12**.

## 2.2.0 — 2026-12-16
- **Multi-Platform & Custom RTMP(S)**: Added first-class **Kick** (8000 kbps CBR cap), **Rumble**, and **Custom RTMP(S)** destinations alongside YouTube and Twitch, with strict RTMP(S) URL validation and full stream-key/URL redaction.
- **Microphone Input Picker**: Enumerates real PipeWire/PulseAudio microphones (`list_audio_devices`, excluding `.monitor` devices) so you can choose between headset, USB-C, and built-in mics right inside the Audio tab.
- **Headphone Hot-Swap Recovery (`reload_audio`)**: Plugged in headphones mid-stream? Tap **Reload Audio** to rebind your game monitor and mic immediately without losing stream uptime, mute state, or privacy pause.
- **Branded BRB / Privacy Pause Slate**: Privacy Pause now displays a customizable centered `"STREAM PAUSED — BE RIGHT BACK"` message via `textoverlay` (zero-cost `silent=true` passthrough when unpaused; graceful fallback to solid black when `textoverlay` is unavailable).
- **Local Recording Mode**: Tap **Record Locally** to capture hardware-encoded VA-API H.264 + AAC gameplay directly to `~/Videos/Deck Live/deck-live-YYYYMMDD-HHMMSS.flv` without needing a stream key, with full live mic mute, BRB pause slate, and telemetry.
- **Azure Pipelines CI/CD**: Added `azure-pipelines.yml` for Ubuntu frontend build, TypeScript tests, Python + GStreamer unit suite, `shellcheck`, and verified `deck-live.zip` artifact packaging.
- **Dedicated Product Home**: Hosted at **https://www.vettvstudios.com/deck-live** (deployed via Vercel) alongside GitHub Pages.

## 2.1.0 — 2026-12-16
- **Live Mic Mute & Privacy Stream Pause** (closes [#8](https://github.com/VetTV-Studios/deck-live/issues/8)):
  - Mute/unmute your microphone live mid-stream without interrupting the broadcast.
  - Pause/resume your stream with **Privacy Blackout** (blacks out video via `videobalance` in zero-copy passthrough when unpaused, and mutes both game and mic audio while keeping the YouTube/Twitch RTMP connection alive with zero A/V drift).
  - Adjust **Game Volume** and **Mic Gain** live while streaming in PyGObject worker mode.
  - Mute and pause states persist safely across automatic reconnects and reset cleanly when stopping.
- **Modernized Quick Access UI**:
  - Redesigned broadcast status card with color-coded live/paused/reconnecting/offline pills, monospace uptime counter, platform/bitrate/mic badges, and a 3-tile live health telemetry bar (`FPS`, `KBPS`, `DROP`).
  - Always-reachable Go Live / Stop, Pause Stream, and Mute Mic controls at the top of the panel.
  - Clean 4-tab layout (**Audio**, **Help**, **Setup**, **Diag**) so controller users never have to scroll past 8 Game Help results to reach audio, key setup, or diagnostics.
  - Added **Clear Saved Key** button on the Setup tab and dynamic plugin version display read from `plugin.json`.
- **Game Help Improvements & Fixes**:
  - Decodes HTML entities (`&amp;`, `&#39;`, `&quot;`) in YouTube Data API v3 video titles and channel names.
  - Added **Detect Running Game** button, rounded thumbnails with duration overlay pills, daily API quota progress bar, and one-click **Clear Cache** with saved entry count.
  - Replaced deprecated `datetime.utcfromtimestamp()` with timezone-aware `datetime.fromtimestamp(..., tz=timezone.utc)` for Python 3.12+ compatibility.
- **Bug Fixes, Packaging & Security**:
  - Fixed negative uptime flicker (`00:00:00` clamped at 0) and stale health telemetry persisting after stream stop.
  - Updated `cross-spawn` to `7.1.2` (resolves Dependabot PR #9 / critical & high Windows command-injection advisories).
  - Hardened `package.sh` to stage inside `mktemp -d` with `trap` cleanup instead of hardcoded `/tmp/pkg`.
  - Refreshed store icon (`assets/icon.png`), launched GitHub Pages product site (`docs/`), and expanded automated unit & live GStreamer worker tests.

## 2.0.0 — 2026-10-25
- **Game Help**: YouTube help videos for the running game in the Quick Access panel — topics (walkthrough, boss, achievements, handheld best settings, what to do next), custom search, locked-achievement guides, pinned channel (default VetTV Handheld), 7-day cache, API quota guard, yt-dlp no-key fallback, offline cache, and pre-fetch on game launch.
- First search uses the game just detected (no dropped search from unflushed React state). Prefetch and panel searches share one cache lock so YouTube quota is spent once.
- yt-dlp on `PATH` is preferred; the optional in-plugin zipapp is pinned to 2026.08.19 and runs only after a SHA256 match against the published release checksum.
- Session hardening: a stream watcher crash stops the encoder; a second Go Live while starting returns "Already live"; diagnostics replaces a symlinked test path instead of following it.
- Installer: `install.sh` rejects zip path escapes and requires `plugin.json`, `main.py`, and `dist/index.js` before unpacking.
- Store readiness: PNG store icon (`assets/icon.png`), expanded `publish` tags/description, CI (frontend build, Python unit tests, shellcheck), and Decky Plugin Database submission notes in `STORE.md`.
- Keeps 1.0.3 SteamOS path: protected `gst-launch` runner when PyGObject is unavailable, with stream-key isolation.

## 1.0.3 — 2026-10-23
- SteamOS compatibility: Go Live can now use systems that have GStreamer but not PyGObject, using a protected gst-launch runner that receives the pipeline over stdin and disables ptrace access before exec to keep the stream key out of readable process arguments.
- Streaming still fails closed if the operating system cannot protect the process arguments. Health statistics remain available with PyGObject; the gst-launch runner reports live/offline status without detailed health.

## 1.0.2 — 2026-10-18
- Security: Go Live no longer falls back to `gst-launch-1.0` when PyGObject is missing. That fallback put the RTMP URL with the stream key on the command line, readable by any local process through `/proc/<pid>/cmdline`. Streaming now refuses to start with a clear message (install `python3-gobject` or update Bazzite/SteamOS). Diagnostics, which only writes a local file, can still use gst-launch.
- A failed PyGObject check is no longer cached, so installing `python3-gobject` works after a reload instead of a Decky restart.
- Logs and error messages redact the stream key (raw and percent-encoded) and any `rtmp://` / `rtmps://` URL.
- `settings.json` (stream keys) is now created with mode 0600 from the start, fsync'd, and its folder is 0700. A file left 0644 by an older build is tightened on load.

## 1.0.1 — 2026-10-13
- New `install.sh`: one-line installer and updater (`curl -L …/install.sh | sh`) that needs no Decky developer mode. It downloads the latest release, swaps the plugin folder atomically, and restarts plugin_loader. It works with stock tools (curl, unzip or a python3 fallback, systemctl).
- New `uninstall.sh` (`PURGE=1` also removes settings and stream keys).
- Releases now also carry an unversioned `deck-live.zip` asset for a stable `latest/download` URL.
- No plugin code changes.

## 1.0.0 — 2026-10-12
- First release: YouTube (RTMPS) and Twitch streaming from Game Mode.
- Hardware H.264 (vah264enc → vaapih264enc → openh264enc → x264enc fallback), GPU scaling with aspect preservation, constant-fps output.
- Game audio from the default sink monitor, an optional noise-suppressed mic, and volume/gain sliders.
- A/V sync offset (default −160 ms), implemented by delaying the earlier stream.
- Auto-reconnect with backoff (2/5/10/20/30 s, up to 5 min); Stop cancels it.
- Live health stats; 20 s Diagnostics with stall, frame-rate and real-time checks.
- PyGObject worker runner (keeps the stream key out of `ps`, clean EOS), with gst-launch fallback.
- Defaults for new installs: 1080p60, mic off, A/V −160 ms.
- Verified on Legion Go / Bazzite.
- Twitch per-preset bitrate caps (max 6000 kbps) with a strict CBR / 1 s CPB buffer; effective bitrate shown in the panel.

## 0.x (development)
- Scaffold based on decky-plugin-template; platform trimming; encoder/capture/audio/sync fixes driven by device testing.
