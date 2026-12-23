<div align="center">

<img src="assets/icon.png" alt="Deck Live icon" width="128" height="128" />

# Deck Live

**Stream SteamOS, Bazzite, and CachyOS Game Mode directly to YouTube, Twitch, Kick, Rumble, or Custom RTMP(S) — or record locally — from the Decky Loader Quick Access menu, with hardware VA-API H.264, mic picker, headphone hot-swap, live mic mute, BRB pause slate, and in-overlay Game Help.**

[![Release](https://img.shields.io/github/v/release/VetTV-Studios/deck-live?style=flat-square&color=14d4b4&label=release)](https://github.com/VetTV-Studios/deck-live/releases/latest)
[![Build Status](https://dev.azure.com/vet0298/VetTV-Studios/_apis/build/status%2FVetTV-Studios.deck-live?branchName=main)](https://dev.azure.com/vet0298/VetTV-Studios/_build/latest?definitionId=3&branchName=main)
[![Website](https://img.shields.io/badge/site-vettvstudios.com%2Fdeck--live-14d4b4?style=flat-square)](https://www.vettvstudios.com/deck-live)
[![Decky API](https://img.shields.io/badge/Decky%20API-v1-5b6eae?style=flat-square)](https://decky.xyz)
[![License](https://img.shields.io/github/license/VetTV-Studios/deck-live?style=flat-square)](LICENSE)

[**Official Product Page**](https://www.vettvstudios.com/deck-live) · [**Latest Release**](https://github.com/VetTV-Studios/deck-live/releases/latest) · [**Changelog**](CHANGELOG.md) · [**Privacy Policy**](https://www.vettvstudios.com/deck-live/privacy) · [**Report an Issue**](https://github.com/VetTV-Studios/deck-live/issues)

</div>

---

## Highlights

- **Stream or Record straight from Game Mode** — Go live to **YouTube**, **Twitch**, **Kick**, **Rumble**, or any **Custom RTMP(S)** server — or tap **Record Locally** to save hardware-encoded FLV clips directly to `~/Videos/Deck Live/` without a stream key.
- **Live Mic Mute (PyGObject + SteamOS `pactl`) & Branded BRB Pause Slate** *(SteamOS parity in v2.3.0)* — Mute your microphone live on both PyGObject (Bazzite/CachyOS) and stock SteamOS (`gst-launch` mode via per-stream `pactl` source-output mute, never touching Discord/Steam chat). Pause with a customizable `"STREAM PAUSED — BE RIGHT BACK"` slate without dropping RTMP.
- **In-Game Health Alerts & Smart Diagnostics Preflight** *(new in v2.3.0)* — Optional toast notifications for drops, reconnects, and sustained stalls; 20-second Diagnostics now measures RTMP(S) ingest TCP/TLS reachability & RTT and offers 1-tap preset recommendations.
- **Game Help Bookmarks & Recent Games** *(new in v2.3.0)* — Save favorite guides permanently, browse guides for recently played games even from the Home screen, and install the latest SHA256-verified `yt-dlp 2026.12.12`.
- **Microphone Picker & Headphone Hot-Swap** *(new in v2.2.0)* — Pick between built-in, USB-C, or Bluetooth headset mics right in the Audio tab, and tap **Reload Audio** mid-stream after plugging in headphones without losing session uptime.
- **Hardware VA-API H.264** — GPU scaling (`vapostproc`, aspect-safe letterboxing) + CBR encoding (`vah264enc`), automatically falling back through `vaapih264enc` → `openh264enc` → `x264enc`. Presets: `720p30`, `720p60`, `1080p30`, **`1080p60` (default)**, and `1200p60 (16:10)`.
- **Tabbed Quick Access Console UI** *(new in v2.1.0)* — Always-on-top status card with live FPS / kbps / dropped telemetry tiles and instant live controls, paired with 4 focused tabs (`Audio`, `Help`, `Setup`, `Diag`) designed for gamepad navigation.
- **Audio Mix & A/V Sync** — Captures game audio from the default sink monitor plus an optional microphone with WebRTC noise suppression (`webrtcdsp`), live game/mic volume sliders, and tunable A/V sync offset (−500…+500 ms; default −160 ms).
- **Auto-Reconnect** — Automatically retries after unexpected drops at `2s → 5s → 10s → 20s → 30s` (up to 5 minutes) while keeping session uptime, mic mute, and privacy pause state intact.
- **20-Second Built-in Diagnostics** — Records a local test clip to `~/Videos/decky-live-test.flv` without going live, reporting capture node, active encoder, audio peak dB, frame pacing, stalls, and real-time sync.
- **In-Overlay Game Help** — Detects your running game and pulls YouTube walkthroughs, boss guides, locked Steam achievement guides, handheld best settings, or custom searches right inside Quick Access. Results open in the Steam overlay browser (press **B** to return).
- **Zero Stream-Key Leaks** — Keys stay local only in `settings.json` (`mode 0600`, fsync'd), are redacted from all logs and errors, and are sent over `stdin` — never on the command line. Fallback `gst-launch` mode locks ptrace (`PR_SET_DUMPABLE=0`) before exec and fails closed if unsupported.

---

## Quick Install

### Option 1: One-Line Installer (Recommended, no developer mode)
In **Desktop Mode**, open **Konsole** and run:

```sh
curl -L https://github.com/VetTV-Studios/deck-live/raw/main/install.sh | sh
```

The installer verifies Decky Loader, checks the release zip layout before extracting, swaps `~/homebrew/plugins/Deck Live` atomically, and restarts `plugin_loader`. Re-run it anytime to update.

> **Sudo password note:** `~/homebrew/plugins` is owned by root.
> - **SteamOS (Steam Deck):** If you have never set a password for `deck`, run `passwd` in Konsole first.
> - **Bazzite / CachyOS:** Use your normal account password.

**Uninstall:**

```sh
curl -L https://github.com/VetTV-Studios/deck-live/raw/main/uninstall.sh | sh            # keeps settings & stream keys
curl -L https://github.com/VetTV-Studios/deck-live/raw/main/uninstall.sh | PURGE=1 sh    # also deletes settings & keys
```

### Option 2: Decky Developer Mode (ZIP or URL)
1. Open **Decky → Settings (gear) → General** and enable **Developer mode**.
2. Go to **Decky → Settings → Developer → Install Plugin from URL** and paste:
   ```
   https://github.com/VetTV-Studios/deck-live/releases/latest/download/deck-live.zip
   ```
   *(Or download the ZIP manually from [Releases](https://github.com/VetTV-Studios/deck-live/releases/latest) and use **Install Plugin from ZIP**.)*

### Option 3: Decky Plugin Store
Once merged into the Decky Plugin Database, install from **Decky → Store → Deck Live**. See [`STORE.md`](STORE.md) for the store submission checklist.

---

## Usage

1. Switch to **Game Mode** and open **Quick Access → Decky → Deck Live**.
2. Open the **Setup** tab, choose **YouTube** or **Twitch**, paste your stream key, and tap **Save Stream Key**.
3. Open the **Audio** tab to select your preset, toggle your microphone, or adjust A/V sync.
4. Tap **Go Live** — while live, use **Pause Stream (Privacy Blackout)**, **Mute Microphone**, and live volume sliders directly from the panel.
5. Open the **Diag** tab and run a **20s Diagnostics test** anytime you want to verify capture, encoder, audio peak, and frame pacing.
6. Open the **Help** tab while in a game for instant YouTube walkthroughs, boss guides, and locked achievement tips.

---

## Tested Devices & Compatibility

| Device / Distro | OS | Status | Notes |
|---|---|---|---|
| **Lenovo Legion Go** | Bazzite (GStreamer 1.28.8) | ✅ Verified | 1080p60 YouTube & Twitch, smooth VA-API H.264, in sync at −160 ms |
| **CachyOS Handheld** | Steamify CachyOS (Decky) | ✅ Community verified | Native PyGObject worker with full live mic mute & privacy pause |
| **Steam Deck LCD / OLED** | SteamOS Stable / Beta / Preview | 🧪 Store testing | Supported via protected `gst-launch` runner without PyGObject |

### Presets & Bitrate Caps

| Preset | Resolution / FPS | YouTube CBR | Twitch Cap (CBR) |
|---|---|---|---|
| `720p30` | 1280×720 @ 30 | 4500 kbps | 3000 kbps |
| `720p60` | 1280×720 @ 60 | 6000 kbps | 4500 kbps |
| `1080p30` | 1920×1080 @ 30 | 6000 kbps | 4500 kbps |
| `1080p60` *(default)* | 1920×1080 @ 60 | 9000 kbps | 6000 kbps |
| `1200p60 (16:10)` | 1920×1200 @ 60 | 9500 kbps | 6000 kbps |

Audio is encoded at **160 kbps AAC** (48 kHz stereo). Twitch streams enforce a 1 s VBV/CPB buffer, 2 s GOP, and 0 B-frames.

---

## Architecture

`main.py` builds a two-branch GStreamer pipeline and launches it in `gst_worker.py` (system `python3` + PyGObject) when available, enabling live telemetry and live mute/pause/volume commands over newline-delimited JSON on `stdin`. When PyGObject is absent (e.g., stock SteamOS), it falls back to `gst_launch_worker.py`, which reads the pipeline over `stdin` and calls `prctl(PR_SET_DUMPABLE, 0)` before `exec` to hide process arguments from other local users.

```text
Video: pipewiresrc(gamescope, always-copy) → leaky queue → videobalance (passthrough / blackout)
         → vapostproc (GPU scale, letterbox) → videorate (CFR) → vah264enc (CBR, 2s GOP)
         → h264parse → [video delay = −A/V offset] → flvmux → rtmp2sink (RTMPS)

Audio: pulsesrc(<default sink>.monitor) → gamevol (live vol/mute)
         [+ mic → webrtcdsp → micvol (live gain/mute)] → audiomixer
         → [audio delay = +A/V offset] → AAC 160k → flvmux
```

**Game Help (`gamehelp.py`)** runs off the streaming event loop:
- **YouTube API key (optional):** Stored locally (`mode 0600`), guarded at 90 search calls/day (Pacific Time) before seamlessly falling back to no-key mode.
- **No-key mode:** Prefers system `yt-dlp` on `PATH`, or offers a user-initiated download of pinned `yt-dlp 2026.12.12` kept only when its SHA256 matches the published release checksum.
- **Caching:** 7-day SQLite cache per normalized query; serves stale cache with an `OFFLINE` badge when disconnected; clearable in settings.
- **Pinned channel:** Defaults to VetTV Handheld (`UCTf3fhasLYzcP4LmSOd6mIw`); customizable or clearable in settings.

---

## Requirements

- **Decky Loader** (API v1) in Game Mode (`gamescope` PipeWire video source).
- **PipeWire** with `pipewire-pulse` (`pactl`, `pw-dump`).
- **GStreamer** (1.20+, tested with 1.28) with `gst-launch-1.0`, `gst-inspect-1.0`, and: `pipewiresrc`, `pulsesrc`, `vapostproc`, `vah264enc` (or fallback encoder), `h264parse`, `videorate`, `avenc_aac` (or `fdkaacenc`), `flvmux`, `rtmp2sink`. Optional enhancements: `videobalance` (video privacy blackout), `level` (diagnostics peak meter), `webrtcdsp` (mic noise suppression).
- **System `python3`**: PyGObject (`python3-gobject`) enables live telemetry, live mic mute, privacy pause, and live audio sliders. Without PyGObject, protected `gst-launch` mode still streams safely.

---

## Ingest URLs

| Platform | Ingest Endpoint |
|---|---|
| **YouTube** | `rtmps://a.rtmps.youtube.com:443/live2` |
| **Twitch** | `rtmp://ingest.global-contribute.live-video.net/app` (6000 kbps CBR cap) |
| **Kick** | User-supplied RTMPS ingest URL (8000 kbps CBR cap) |
| **Rumble** | User-supplied RTMP ingest URL |
| **Custom RTMP(S)** | Any validated `rtmp://` or `rtmps://` ingest URL |

---

## Known Limitations

- Single destination at a time (no multistreaming).
- Privacy pause slate, mid-stream volume sliders, and live FPS/kbps telemetry require PyGObject (`python3-gobject`). Live mic mute works on both PyGObject and stock SteamOS (`gst-launch` mode via `pactl`).
- Changing the system audio output (e.g., plugging in headphones) mid-stream continues capturing the previous sink until reconnect or restart.
- Static screens in Gamescope produce duplicated frames from `videorate` by design to maintain constant frame rate.
- No automatic bitrate adaptation; choose 720p on constrained uplinks.

---

## Development & Build

```sh
pnpm install --frozen-lockfile
pnpm build          # compiles src/ -> dist/index.js
./package.sh        # creates ./deck-live.zip
pnpm test           # runs Python unit suite
node --experimental-strip-types --test tests/search-game.test.ts
```

CI runs on **Azure Pipelines** (`azure-pipelines.yml`) for frontend build, TypeScript tests, Python + GStreamer unit tests, `shellcheck`, and verified `deck-live.zip` artifact packaging.

## License

BSD-3-Clause. See [`LICENSE`](LICENSE).
