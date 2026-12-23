import asyncio
import datetime as _dt
import json
import re
import os
import shlex
import shutil
import ssl
import time
import urllib.parse

import decky

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import gamehelp
except Exception as _e:  # never let the add-on break streaming
    gamehelp = None
    decky.logger.error(f"Game Help unavailable: {_e}")

SETTINGS_PATH = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")
_PLUGIN_VERSION = None


def _plugin_version():
    global _PLUGIN_VERSION
    if _PLUGIN_VERSION is None:
        try:
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.json")
            with open(p) as f:
                _PLUGIN_VERSION = str(json.load(f).get("version") or "2.1.0")
        except Exception:
            _PLUGIN_VERSION = "2.1.0"
    return _PLUGIN_VERSION

# Ingest endpoints. Stream key is appended at start time.
# "fallback": alternate plain-RTMP URL (not used automatically; rtmp2sink handles RTMPS).
# Platforms with empty "url" prompt for a user-supplied RTMP(S) server URL (validated before use).
PLATFORMS = {
    "youtube": {"label": "YouTube",
                "url": "rtmps://a.rtmps.youtube.com:443/live2",
                "fallback": "rtmp://a.rtmp.youtube.com/live2"},
    "twitch": {"label": "Twitch",
               # Twitch's recommended auto/global ingest (ingest.twitch.tv/ingests default)
               "url": "rtmp://ingest.global-contribute.live-video.net/app",
               "fallback": "rtmp://live.twitch.tv/app",
               # Twitch rejects/destabilizes >6000 kbps video; per-preset video caps (kbps)
               "max_kbps": {"1080p60": 6000, "1200p60 (16:10)": 6000, "1080p30": 4500,
                            "720p60": 4500, "720p30": 3000}},
    "kick": {"label": "Kick",
             "url": "",
             "url_hint": "rtmps://fa723fc1b171.global-contribute.live-video.net/app",
             "max_kbps": {"1080p60": 8000, "1200p60 (16:10)": 8000, "1080p30": 6000,
                          "720p60": 6000, "720p30": 4500}},
    "rumble": {"label": "Rumble",
               "url": "",
               "url_hint": "rtmp://live.rumble.com/live"},
    "custom": {"label": "Custom RTMP(S)",
               "url": "",
               "url_hint": "rtmps://ingest.example.com/live"},
}
ENABLED_PLATFORMS = ["youtube", "twitch", "kick", "rumble", "custom"]

PRESETS = {
    "720p30": {"w": 1280, "h": 720, "fps": 30, "kbps": 4500},
    "720p60": {"w": 1280, "h": 720, "fps": 60, "kbps": 6000},
    "1080p30": {"w": 1920, "h": 1080, "fps": 30, "kbps": 6000},
    "1080p60": {"w": 1920, "h": 1080, "fps": 60, "kbps": 9000},
    "1200p60 (16:10)": {"w": 1920, "h": 1200, "fps": 60, "kbps": 9500},
}

DEFAULT_PAUSE_TEXT = "STREAM PAUSED — BE RIGHT BACK"

DEFAULTS = {"platform": "youtube", "preset": "1080p60", "mic": False, "mic_device": "", "mic_gain": 50,
            "game_vol": 100, "av_offset": -160, "pause_text": DEFAULT_PAUSE_TEXT, "alerts_enabled": True,
            "keys": {}, "custom_urls": {},
            "gh_api_key": "", "gh_pin_channel": "UCTf3fhasLYzcP4LmSOd6mIw", "gh_enabled": True}


def _load():
    try:
        os.chmod(SETTINGS_PATH, 0o600)  # tighten files left 0644 by older builds
    except OSError:
        pass
    try:
        with open(SETTINGS_PATH) as f:
            return {**DEFAULTS, **json.load(f)}
    except Exception:
        return json.loads(json.dumps(DEFAULTS))


def _save(s):
    """Atomic, durable write. The file holds stream keys: it is created 0600 (never briefly
    world-readable) and fsync'd before and after the rename."""
    d = os.path.dirname(SETTINGS_PATH)
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)  # only this plugin reads its settings dir
    except OSError:
        pass
    tmp = SETTINGS_PATH + ".tmp"
    try:
        os.unlink(tmp)  # a stale tmp could have looser permissions; O_CREAT keeps existing modes
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)  # in case the umask was odd
        json.dump(s, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, SETTINGS_PATH)
    try:
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


_URL_RE = re.compile(r"\brtmps?://[^\s'\"<>]+", re.I)
_UNSAFE_CHARS_RE = re.compile(r"[\s'\"`$;<>\\\x00-\x1f\x7f]")


def _validate_rtmp_url(url):
    """Return normalized RTMP(S) URL or raise ValueError if invalid or unsafe."""
    u = (url or "").strip()
    if not u:
        return ""
    if _UNSAFE_CHARS_RE.search(u):
        raise ValueError("Server URL contains invalid characters or spaces")
    parts = urllib.parse.urlsplit(u)
    if parts.scheme.lower() not in ("rtmp", "rtmps") or not parts.hostname:
        raise ValueError("Server URL must start with rtmp:// or rtmps:// and include a hostname")
    return u


def _sanitize_pause_text(text):
    cleaned = re.sub(r"[\r\n\t\"'`\\;\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)[:80]
    return cleaned or DEFAULT_PAUSE_TEXT


def _redact(text, key=None):
    """Remove the stream key (raw and percent-encoded) and any RTMP(S) URL from log/error text."""
    if not text:
        return text
    if key:
        text = text.replace(key, "<redacted>")
        for enc in {urllib.parse.quote(key, safe=""), urllib.parse.quote(key)}:
            if enc and enc != key:
                text = text.replace(enc, "<redacted>")
    return _URL_RE.sub("<redacted-url>", text)


def _user_env():
    env = dict(os.environ)
    uid = 1000
    try:
        import pwd
        uid = pwd.getpwnam(decky.DECKY_USER).pw_uid
    except Exception:
        pass
    rd = f"/run/user/{uid}"
    env["XDG_RUNTIME_DIR"] = rd  # force the deck user's session, never root's
    env["PIPEWIRE_RUNTIME_DIR"] = rd
    env["PULSE_RUNTIME_PATH"] = f"{rd}/pulse"
    env["PULSE_SERVER"] = f"unix:{rd}/pulse/native"
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={rd}/bus")
    env.pop("LD_LIBRARY_PATH", None)  # Decky's bundled libs can break system gst
    env.pop("PYTHONPATH", None)
    return env


async def _run(cmd, env):
    p = await asyncio.create_subprocess_shell(cmd, env=env, stdout=asyncio.subprocess.PIPE,
                                              stderr=asyncio.subprocess.DEVNULL)
    out, _ = await p.communicate()
    return out.decode(errors="replace")


async def _pw_video_nodes(env):
    """All PipeWire Video/Source nodes as dicts {id, name, desc}."""
    if not shutil.which("pw-dump"):
        return []
    nodes = []
    try:
        for obj in json.loads(await _run("pw-dump", env) or "[]"):
            if not obj.get("type", "").endswith("Node"):
                continue
            props = (obj.get("info") or {}).get("props") or {}
            if props.get("media.class") != "Video/Source":
                continue
            nodes.append({"id": obj["id"], "name": props.get("node.name", ""),
                          "desc": props.get("node.description", "") or props.get("application.name", "")})
    except Exception as e:
        decky.logger.warning(f"pw-dump parse failed: {e}")
    return nodes


def _pick_gamescope(nodes):
    exact = [n for n in nodes if n["name"] == "gamescope"]
    if exact:
        return exact[0]
    fuzzy = [n for n in nodes if "gamescope" in (n["name"] + " " + n["desc"]).lower()]
    return fuzzy[0] if fuzzy else None


async def _find_gamescope_node(env):
    n = _pick_gamescope(await _pw_video_nodes(env))
    return n["id"] if n else None


async def _pactl(args, env):
    if not shutil.which("pactl"):
        return ""
    return (await _run(f"pactl {args}", env)).strip()


async def _list_mic_sources(env):
    """Return real microphone input sources [{id, label}], excluding .monitor loopback devices."""
    raw = await _pactl("list sources", env)
    sources = []
    cur_name, cur_desc = None, None

    def flush():
        if cur_name and not cur_name.endswith(".monitor"):
            sources.append({"id": cur_name, "label": cur_desc or cur_name})

    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("Source #"):
            flush()
            cur_name, cur_desc = None, None
        elif s.startswith("Name:"):
            cur_name = s.split(":", 1)[1].strip()
        elif s.startswith("Description:"):
            cur_desc = s.split(":", 1)[1].strip()
    flush()
    if not sources:
        for line in (await _pactl("list short sources", env)).splitlines():
            cols = line.split("\t")
            if len(cols) >= 2 and cols[1] and not cols[1].endswith(".monitor"):
                sources.append({"id": cols[1], "label": cols[1]})
    return sources


async def _resolve_audio(env, preferred_mic=None):
    """Return (game_monitor_device, mic_source_device); None if unresolved."""
    sink = await _pactl("get-default-sink", env)
    src = await _pactl("get-default-source", env)
    if not sink or not src:
        for line in (await _pactl("info", env)).splitlines():
            if line.startswith("Default Sink:") and not sink:
                sink = line.split(":", 1)[1].strip()
            if line.startswith("Default Source:") and not src:
                src = line.split(":", 1)[1].strip()
    game = f"{sink}.monitor" if sink else None
    if src and src.endswith(".monitor"):
        src = None  # default source is a monitor, not a real mic
    if preferred_mic:
        avail = {m["id"] for m in await _list_mic_sources(env)}
        if not avail or preferred_mic in avail:
            src = preferred_mic
        else:
            decky.logger.warning(f"Saved mic device '{preferred_mic}' not found; falling back to default")
    return game, src


def _parse_source_outputs(raw):
    """Parse `pactl list source-outputs` into [{id, source, pid, media_name, node_name}]."""
    outputs = []
    cur = None
    for line in (raw or "").splitlines():
        s = line.strip()
        if s.startswith("Source Output #"):
            if cur:
                outputs.append(cur)
            cur = {"id": s.split("#", 1)[1].strip(), "source": "", "pid": "", "media_name": "", "node_name": ""}
        elif cur is not None:
            if s.startswith("Source:"):
                cur["source"] = s.split(":", 1)[1].strip()
            elif s.startswith("application.process.id ="):
                cur["pid"] = s.split("=", 1)[1].strip().strip('"')
            elif s.startswith("media.name ="):
                cur["media_name"] = s.split("=", 1)[1].strip().strip('"')
            elif s.startswith("node.name ="):
                cur["node_name"] = s.split("=", 1)[1].strip().strip('"')
    if cur:
        outputs.append(cur)
    return outputs


async def _source_index_map(env):
    """Map PulseAudio/PipeWire source index string -> source name."""
    out = {}
    for line in (await _pactl("list short sources", env)).splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0].strip() and cols[1].strip():
            out[cols[0].strip()] = cols[1].strip()
    return out


async def _find_mic_source_outputs(env, pid, mic_dev=None):
    """Return source-output IDs belonging to `pid` that capture a real microphone (never .monitor)."""
    if not pid:
        return []
    pid_s = str(pid)
    outputs = _parse_source_outputs(await _pactl("list source-outputs", env))
    if not outputs:
        return []
    src_map = await _source_index_map(env)
    exact, fallback = [], []
    for item in outputs:
        if item["pid"] != pid_s:
            continue
        sname = src_map.get(item["source"], item["source"])
        if sname.endswith(".monitor"):
            continue  # never mute game audio monitor
        if mic_dev and sname == mic_dev:
            exact.append(item["id"])
        else:
            fallback.append(item["id"])
    return exact or fallback


async def _set_pactl_mic_mute(env, pid, muted, mic_dev=None, retries=1, delay=0.2):
    """Mute or unmute only Deck Live's mic source-output stream via pactl (for gst-launch mode)."""
    flag = "1" if muted else "0"
    for attempt in range(max(1, int(retries))):
        ids = await _find_mic_source_outputs(env, pid, mic_dev=mic_dev)
        if ids:
            for sid in ids:
                await _pactl(f"set-source-output-mute {shlex.quote(str(sid))} {flag}", env)
            return True
        if attempt + 1 < retries:
            await asyncio.sleep(delay)
    return False


async def _check_ingest_reachability(url, timeout=4.0):
    """Check TCP (+ TLS for rtmps://) reachability and RTT to an ingest endpoint without sending a key."""
    if not url:
        return {"ok": False, "host": None, "port": None, "tls": False, "rtt_ms": None, "error": "No ingest URL configured"}
    try:
        parts = urllib.parse.urlsplit(url)
        scheme = parts.scheme.lower()
        host = parts.hostname
        if scheme not in ("rtmp", "rtmps") or not host:
            return {"ok": False, "host": host, "port": None, "tls": False, "rtt_ms": None, "error": "Invalid ingest URL"}
        tls = scheme == "rtmps"
        port = parts.port or (443 if tls else 1935)
        ctx = None
        if tls:
            for ca in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem"):
                if os.path.exists(ca):
                    ctx = ssl.create_default_context(cafile=ca)
                    break
            if ctx is None:
                ctx = ssl.create_default_context()
        t0 = time.monotonic()
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=ctx), timeout)
        rtt_ms = round((time.monotonic() - t0) * 1000)
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 1.0)
        except Exception:
            pass
        return {"ok": True, "host": host, "port": port, "tls": tls, "rtt_ms": rtt_ms, "error": ""}
    except Exception as e:
        return {"ok": False, "host": locals().get("host"), "port": locals().get("port"),
                "tls": bool(locals().get("tls")), "rtt_ms": None, "error": _redact(str(e))[:160]}


_STEP_DOWN = {
    "1200p60 (16:10)": "1080p60",
    "1080p60": "720p60",
    "1080p30": "720p30",
    "720p60": "720p30",
    "720p30": "720p30",
}


def _recommend_preset(preset, frames, expected_frames, max_gap_ms, encoder):
    """Recommend an optimal preset based on measured diagnostics capture & encoder throughput."""
    hw = encoder in ("vah264enc", "vaapih264enc")
    ratio = (frames / expected_frames) if (frames is not None and expected_frames) else None
    if encoder and not hw and preset in ("1200p60 (16:10)", "1080p60"):
        rec = "720p30" if (ratio is not None and ratio < 0.85) else "720p60"
        return {"preset": rec, "change": rec != preset,
                "reason": f"Software encoder ({encoder}) active — {rec} keeps frame pacing smooth"}
    if ratio is not None and ratio < 0.9:
        rec = _STEP_DOWN.get(preset, "720p30")
        return {"preset": rec, "change": rec != preset,
                "reason": f"Encoded {round(ratio * 100)}% of target frames — try {rec} for steady FPS"}
    if max_gap_ms is not None and max_gap_ms > 800 and PRESETS.get(preset, {}).get("fps", 30) >= 60:
        rec = _STEP_DOWN.get(preset, "720p30")
        return {"preset": rec, "change": rec != preset,
                "reason": f"Peak video stall {max_gap_ms} ms — stepping down to {rec} reduces load"}
    if preset == "720p30" and hw and (ratio is None or ratio >= 0.98) and (max_gap_ms is None or max_gap_ms <= 250):
        return {"preset": "1080p60", "change": True,
                "reason": f"Hardware VA-API ({encoder}) has headroom — try 1080p60"}
    return {"preset": preset, "change": False, "reason": "Current preset is well matched to this device"}


async def _has_element(name, env):
    return bool(await _run(f"gst-inspect-1.0 {shlex.quote(name)}", env))


ELEMENTS = ["pipewiresrc", "pulsesrc", "vapostproc", "videobalance", "textoverlay", "vah264enc", "vaapih264enc", "openh264enc",
            "x264enc", "avenc_aac", "webrtcdsp", "audiocheblimit", "audiodynamic", "level", "fdkaacenc", "flvmux", "rtmp2sink", "h264parse", "audiomixer"]


async def _available(env):
    res = await asyncio.gather(*[_has_element(e, env) for e in ELEMENTS])
    return dict(zip(ELEMENTS, res))


RECONNECT_DELAYS = [2, 5, 10, 20, 30]  # then 30 s repeatedly
RECONNECT_GIVE_UP_S = 300

WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gst_worker.py")
GST_LAUNCH_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gst_launch_worker.py")
SYS_PY = "/usr/bin/python3"
_gi_ok = False
_secure_gst_ok = False

NO_SECURE_GST_MSG = ("Secure GStreamer runner unavailable. Update Deck Live and verify this system supports "
                     "Linux process privacy controls.")


async def _gi_available(env):
    """True when system python3 + PyGObject + gst_worker.py can run. Only success is cached,
    so installing python3-gobject works without restarting Decky."""
    global _gi_ok
    if not _gi_ok:
        _gi_ok = bool(os.path.exists(SYS_PY) and os.path.exists(WORKER) and "ok" in await _run(
            f"{SYS_PY} -c \"import gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; print('ok')\"", env))
    return _gi_ok


async def _secure_gst_available(env):
    """Check that the stdin-based gst-launch runner can hide argv from other local users."""
    global _secure_gst_ok
    if (not _secure_gst_ok and os.path.exists(SYS_PY)
            and os.path.exists(GST_LAUNCH_WORKER)):
        p = await asyncio.create_subprocess_exec(
            SYS_PY, GST_LAUNCH_WORKER, "--check", env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        out, _ = await p.communicate()
        _secure_gst_ok = p.returncode == 0 and out.strip() == b"ok"
    return _secure_gst_ok


async def _spawn(env, args):
    """args: kwargs for _build_pipeline minus shell. Returns (proc, mode, enc).
    Network output uses either the PyGObject worker or a stdin-fed gst-launch runner that disables
    /proc access before exec, keeping the stream key unreadable to other local users."""
    if await _gi_available(env):
        pipe, enc = _build_pipeline(**{k: v for k, v in args.items() if k != "_duration"}, shell=False)
        proc = await asyncio.create_subprocess_exec(
            SYS_PY, WORKER, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=1 << 20)
        cfg = {"pipeline": pipe, "duration": args.get("_duration"),
               "paused": bool(args.get("paused")), "mic_muted": bool(args.get("mic_muted"))}
        proc.stdin.write((json.dumps(cfg) + "\n").encode())
        await proc.stdin.drain()
        if args.get("_duration") is not None:
            proc.stdin.close()
        return proc, "worker", enc
    network = args.get("sink_el") != "filesink"
    if network and not await _secure_gst_available(env):
        raise RuntimeError(NO_SECURE_GST_MSG)
    # In gst-launch mode, mic mute is controlled via pactl source-output mute so it can be toggled
    # live and unmuted after reconnect; never bake mute=true into the static pipeline.
    gl_args = {k: v for k, v in args.items() if k != "_duration"}
    gl_args["mic_muted"] = False
    pipe, enc = _build_pipeline(**gl_args, shell=False)
    if network:
        proc = await asyncio.create_subprocess_exec(
            SYS_PY, GST_LAUNCH_WORKER, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True, limit=1 << 20)
        proc.stdin.write(json.dumps({"pipeline": pipe}).encode())
        await proc.stdin.drain()
        proc.stdin.close()
        return proc, "gst-launch", enc
    proc = await asyncio.create_subprocess_shell(
        f"exec gst-launch-1.0 -e -m {pipe}", env=env, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=1 << 20)
    return proc, "gst-launch", enc


async def _stop_proc(proc, timeout=10):
    try:
        if proc.returncode is not None:
            return
        try:
            proc.send_signal(2)
            await asyncio.wait_for(proc.wait(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass
    finally:
        stdin = getattr(proc, "stdin", None)
        if stdin is not None and hasattr(stdin, "close"):
            try:
                stdin.close()
            except Exception:
                pass


async def _abandon_proc(proc):
    """Stop a pipeline that is still running. A watcher crash must not leave the encoder up."""
    if proc is None or getattr(proc, "returncode", None) is not None:
        return
    try:
        await _stop_proc(proc, 3)
    except Exception:
        pass


def _prepare_diag_file(path):
    """Create an empty regular file. Unlink a symlink; never follow it (filesink would)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.lexists(path):
        os.unlink(path)  # removes a symlink itself; does not follow it
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    os.close(fd)


def _peaks(line):
    vals = []
    for m in re.finditer(r"peak=\((?:double|GValueArray)\)[{<]([^}>]*)[}>]", line):
        for v in m.group(1).split(","):
            try:
                vals.append(float(v))
            except ValueError:
                pass
    return vals


NO_NODE_MSG = ("Gamescope capture not found. Open this from Game Mode (not Desktop Mode); "
               "if you are in Game Mode, run Diagnostics and share the result.")


def _build_pipeline(have, node, p, mic, sink_el, location, game_dev=None, mic_dev=None,
                    game_vol=100, mic_gain=50, meter=False, av_offset_ms=0, shell=True,
                    mic_muted=False, paused=False, allow_pause=None, pause_text=DEFAULT_PAUSE_TEXT):
    """Return (pipeline string, encoder name) or raise RuntimeError.
    shell=True -> quoted for /bin/sh + gst-launch; False -> for Gst.parse_launch (worker)."""
    def qv(v):  # quote a property value
        return shlex.quote(v) if shell else '"' + v.replace('"', '\\"') + '"'
    def qc(c):  # quote caps containing ()
        return f"'{c}'" if shell else c
    gop = p["fps"] * 2  # ~2 s keyframe interval for YouTube/Twitch
    W, H, F = p["w"], p["h"], p["fps"]
    if have.get("vapostproc"):
        # GPU upload+scale (keeps aspect: add-borders letterboxes e.g. 16:10 -> 16:9), output stays in VA memory
        scale_va = (f"vapostproc add-borders=true ! " + qc(f"video/x-raw(memory:VAMemory),width={W},height={H},format=NV12")
                    + f" ! videorate name=vrate drop-only=false skip-to-first=true ! "
                    + qc(f"video/x-raw(memory:VAMemory),framerate={F}/1"))
    else:
        scale_va = (f"videoconvert ! videoscale add-borders=true ! video/x-raw,width={W},height={H},format=NV12 ! "
                    f"videorate name=vrate drop-only=false skip-to-first=true ! video/x-raw,framerate={F}/1")
    sw_scale = (f"videoconvert ! videoscale add-borders=true ! video/x-raw,width={W},height={H},format=I420 ! "
                f"videorate name=vrate drop-only=false skip-to-first=true ! video/x-raw,framerate={F}/1")
    if have.get("vah264enc"):
        enc, conv = "vah264enc", scale_va
        venc = f"vah264enc name=venc target-usage=7 rate-control=cbr bitrate={p['kbps']} cpb-size={p['kbps']} key-int-max={gop} b-frames=0"
        prof = "high"
    elif have.get("vaapih264enc"):
        enc, conv = "vaapih264enc", (f"videorate name=vrate drop-only=false skip-to-first=true ! "
                                      f"video/x-raw,framerate={F}/1 ! videoconvert ! vaapipostproc width={W} height={H}")
        venc = f"vaapih264enc name=venc rate-control=cbr bitrate={p['kbps']} cpb-length=1000 keyframe-period={gop} max-bframes=0"
        prof = "high"
    elif have.get("openh264enc"):
        enc, conv = "openh264enc", sw_scale
        venc = (f"openh264enc name=venc rate-control=bitrate bitrate={p['kbps']*1000} gop-size={gop} "
                f"complexity=low usage-type=screen")
        prof = None  # openh264 only does constrained-baseline; let it negotiate
    elif have.get("x264enc"):
        enc, conv = "x264enc", sw_scale
        venc = f"x264enc name=venc tune=zerolatency speed-preset=veryfast bitrate={p['kbps']} vbv-buf-capacity=1000 key-int-max={gop} bframes=0"
        prof = "main"
    else:
        raise RuntimeError("No H.264 encoder found (tried vah264enc, vaapih264enc, openh264enc, x264enc). "
                           "Install gstreamer1-plugins-bad (VA) or openh264.")
    aenc = "avenc_aac" if have.get("avenc_aac") else ("fdkaacenc" if have.get("fdkaacenc") else None)
    if not aenc:
        raise RuntimeError("No AAC encoder found (avenc_aac / fdkaacenc)")
    caps = f"video/x-h264,profile={prof}" if prof else "video/x-h264"
    # Video: leaky, ~0.5 s max so a stall drops old frames instead of building a backlog.
    q = "queue name=vq max-size-buffers=0 max-size-time=500000000 max-size-bytes=0 leaky=downstream"
    # Audio: never leaky (drops = gaps/drift), same 0.5 s scale.
    qa = "queue max-size-buffers=0 max-size-time=500000000 max-size-bytes=0"
    # Known-good capture config (verified -1.1 dB on device); low-latency buffer/audiorate variants
    # produced silence through the worker, so they're not used.
    psrc = "pulsesrc do-timestamp=true"
    off_ns = max(-500, min(500, int(av_offset_ms))) * 1_000_000
    # Never shift audio backwards (negative ts would be clipped -> silence). Instead delay whichever
    # side should be later: offset<0 (audio earlier) => delay video; offset>0 => delay audio.
    shift = f"identity ts-offset={off_ns} ! " if off_ns > 0 else ""
    vshift = f"identity ts-offset={-off_ns} ! " if off_ns < 0 else ""
    araw = "audioconvert ! audioresample ! audio/x-raw,format=F32LE,rate=48000,channels=2"
    gdev = f"device={qv(game_dev)}" if game_dev else "device=@DEFAULT_MONITOR@"
    gvol = max(0, min(100, int(game_vol))) / 100.0
    gmute = "true" if paused else "false"
    lvl = "level name=gamelevel interval=250000000 post-messages=true ! " if meter and have.get("level") else ""
    game = f"{psrc} {gdev} ! {araw} ! volume name=gamevol volume={gvol:.2f} mute={gmute} ! {lvl}"
    aout = f"{shift}{aenc} name=aenc bitrate=160000 ! aacparse ! {qa} ! mux."
    if mic:
        mdev = f"device={qv(mic_dev)}" if mic_dev else ""
        mvol = max(0, min(100, int(mic_gain))) / 50.0  # 50% = unity, 100% = 2x
        mmute = "true" if (paused or mic_muted) else "false"
        if have.get("webrtcdsp"):
            clean = ("audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate=48000,channels=1 ! "
                     "webrtcdsp echo-cancel=false noise-suppression=true noise-suppression-level=high "
                     "high-pass-filter=true gain-control=false ! ")
        else:
            clean = "audioconvert ! "
            if have.get("audiocheblimit"):
                clean += "audiocheblimit mode=high-pass cutoff=100 ! "
            if have.get("audiodynamic"):
                clean += "audiodynamic mode=expander characteristics=soft-knee threshold=0.03 ratio=3 ! "
        micp = (f"{psrc} {mdev} ! {clean}{araw} ! volume name=micvol volume={mvol:.2f} mute={mmute} ! {qa} ! amix.")
        audio = (f"audiomixer name=amix ! audioconvert ! {aout} {game}{qa} ! amix. {micp}")
    else:
        audio = f"{game}audioconvert ! {aout}"
    if sink_el == "rtmp2sink":
        sink = f"rtmp2sink name=out location={qv(location)} async-connect=true sync=false"
    else:
        sink = f"filesink name=out location={qv(location)} sync=false"
    use_pause = (sink_el == "rtmp2sink") if allow_pause is None else bool(allow_pause)
    # Zero-copy passthrough when unpaused (brightness=0, contrast=1); blacks out video when paused.
    vbal = ""
    if use_pause and have.get("videobalance"):
        vbal = (f"videobalance name=vbal brightness={'-1.0' if paused else '0.0'} "
                f"contrast={'0.0' if paused else '1.0'} ! ")
        if have.get("textoverlay"):
            slate = _sanitize_pause_text(pause_text)
            vbal += (f"textoverlay name=pausetxt text={qv(slate)} silent={'false' if paused else 'true'} "
                     f"halignment=center valignment=center font-desc={qv('Sans Bold 32')} shaded-background=true ! ")
    # gamescope only sends frames on damage; keepalive just bridges long idle gaps, videorate makes CFR.
    keep = 100
    pipe = (f"flvmux name=mux streamable=true latency=100000000 ! {sink} "
            # always-copy: hand gamescope its buffer back immediately (holding it starves capture);
            # tiny leaky queue decouples capture from processing. Scaling happens only on unique
            # frames; videorate duplicates (cheap refs) after scaling to reach constant fps.
            f"pipewiresrc name=vsrc path={node} do-timestamp=true keepalive-time={keep} always-copy=true ! "
            f"queue name=capq max-size-buffers=3 max-size-time=0 max-size-bytes=0 leaky=downstream ! "
            f"{vbal}{conv} ! {venc} ! h264parse config-interval=-1 ! {caps} ! {vshift}{q} ! mux. {audio}")
    return pipe, enc


def _effective_kbps(platform, preset):
    base = PRESETS[preset]["kbps"]
    cap = PLATFORMS.get(platform, {}).get("max_kbps", {}).get(preset)
    return min(base, cap) if cap else base


class Plugin:
    proc = None
    started_at = None
    last_error = ""
    session = None
    stop_ev = None
    reconnecting = 0
    stopping = False
    starting = False
    reloading = False
    mic_muted = False
    mic_enabled = False
    active_mic_dev = None
    active_env = None
    paused = False
    recording = False
    recording_file = None
    mode = None
    pause_capable = False
    slate_capable = False
    health = {}

    # ---------- settings ----------
    async def get_state(self):
        s = _load()
        live = self._live()
        has_pactl = bool(shutil.which("pactl"))
        return {
            "version": _plugin_version(),
            "platforms": [
                {"id": k, "label": v["label"], "needs_url": not v["url"], "url_hint": v.get("url_hint", "")}
                for k, v in PLATFORMS.items() if k in ENABLED_PLATFORMS
            ],
            "presets": list(PRESETS.keys()),
            "bitrates": {pl: {pr: _effective_kbps(pl, pr) for pr in PRESETS} for pl in ENABLED_PLATFORMS},
            "platform": s["platform"], "preset": s["preset"], "mic": s["mic"],
            "mic_device": s.get("mic_device", ""), "mic_gain": s["mic_gain"],
            "game_vol": s["game_vol"], "av_offset": s["av_offset"],
            "pause_text": s.get("pause_text") or DEFAULT_PAUSE_TEXT,
            "alerts_enabled": bool(s.get("alerts_enabled", True)),
            "has_key": {k: bool(v) for k, v in s["keys"].items()},
            "custom_urls": s["custom_urls"],
            "live": live, "reconnecting": self.reconnecting,
            "started_at": self.started_at, "error": self.last_error,
            "mic_muted": self.mic_muted if live else False,
            "paused": self.paused if live else False,
            "recording": self.recording if live else False,
            "recording_file": self.recording_file if live else None,
            "mode": self.mode if live else None,
            "live_controls": bool(live and self.mode == "worker"),
            "mic_mute_capable": bool(live and self.mic_enabled and (self.mode == "worker" or has_pactl)),
            "pause_capable": bool(live and self.mode == "worker" and self.pause_capable),
            "slate_capable": bool(live and self.mode == "worker" and self.slate_capable),
        }

    async def save_settings(self, platform, preset, mic, mic_gain=50, game_vol=100, av_offset=0,
                            mic_device=None, pause_text=None, alerts_enabled=None):
        s = _load()
        if platform in ENABLED_PLATFORMS:
            s["platform"] = platform
        if preset in PRESETS:
            s["preset"] = preset
        s["mic"] = bool(mic)
        s["mic_gain"] = max(0, min(100, int(mic_gain)))
        s["game_vol"] = max(0, min(100, int(game_vol)))
        s["av_offset"] = max(-500, min(500, int(av_offset)))
        if mic_device is not None:
            s["mic_device"] = str(mic_device).strip()
        if pause_text is not None:
            s["pause_text"] = _sanitize_pause_text(pause_text)
        if alerts_enabled is not None:
            s["alerts_enabled"] = bool(alerts_enabled)
        _save(s)
        if pause_text is not None and self._live() and self.mode == "worker":
            await self._send_worker_cmd({"cmd": "set_pause_text", "text": s["pause_text"]})
        return True

    async def set_alerts_enabled(self, enabled):
        s = _load()
        s["alerts_enabled"] = bool(enabled)
        _save(s)
        return {"ok": True, "alerts_enabled": s["alerts_enabled"]}

    async def set_pause_text(self, text):
        s = _load()
        s["pause_text"] = _sanitize_pause_text(text)
        _save(s)
        if self._live() and self.mode == "worker":
            await self._send_worker_cmd({"cmd": "set_pause_text", "text": s["pause_text"]})
        return {"ok": True, "pause_text": s["pause_text"]}

    async def list_audio_devices(self):
        env = _user_env()
        game_dev, default_mic = await _resolve_audio(env)
        mics = await _list_mic_sources(env)
        return {"mics": mics, "default_sink": game_dev, "default_mic": default_mic}

    async def set_stream_key(self, platform, key):
        s = _load()
        cleaned = (key or "").strip()
        if cleaned:
            s["keys"][platform] = cleaned
        else:
            s["keys"].pop(platform, None)
        _save(s)
        decky.logger.info(f"Stream key {'updated' if cleaned else 'cleared'} for {platform}")  # never log the key
        return True

    async def clear_stream_key(self, platform):
        return await self.set_stream_key(platform, "")

    async def set_custom_url(self, platform, url):
        try:
            validated = _validate_rtmp_url(url)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        s = _load()
        if validated:
            s["custom_urls"][platform] = validated
        else:
            s["custom_urls"].pop(platform, None)
        _save(s)
        return {"ok": True}

    # ---------- streaming ----------
    async def start_stream(self):
        # Set before the first await. Two Go Live calls on this loop cannot both pass.
        if self._live() or self.starting:
            return {"ok": False, "error": "Already live"}
        self.starting = True
        try:
            self.last_error = ""
            self.stopping = False
            self.reloading = False
            self.recording = False
            self.recording_file = None
            s = _load()
            plat = s["platform"] if s["platform"] in ENABLED_PLATFORMS else ENABLED_PLATFORMS[0]
            key = s["keys"].get(plat, "")
            raw_base = PLATFORMS[plat]["url"] or s["custom_urls"].get(plat, "")
            if not raw_base:
                return self._fail("No ingest URL set for this platform")
            try:
                base = _validate_rtmp_url(raw_base)
            except ValueError as e:
                return self._fail(str(e))
            if not key and plat not in ("custom", "rumble"):
                return self._fail("No stream key set")
            if key and _UNSAFE_CHARS_RE.search(key):
                return self._fail("Stream key contains invalid characters or spaces")
            env = _user_env()
            if not shutil.which("gst-launch-1.0"):
                return self._fail("gst-launch-1.0 not found on this system")
            p = dict(PRESETS[s["preset"]], kbps=_effective_kbps(plat, s["preset"]))
            decky.logger.info(f"Video bitrate {p['kbps']} kbps CBR ({plat}/{s['preset']})")
            have = await _available(env)
            if not have.get("rtmp2sink"):
                return self._fail("rtmp2sink missing (gstreamer1-plugins-bad)")
            node = await _find_gamescope_node(env)
            if node is None:
                return self._fail(NO_NODE_MSG)
            location = base.rstrip("/") + ("/" + key if key else "")
            self.mic_muted = False
            self.paused = False
            self.pause_capable = bool(have.get("videobalance"))
            self.slate_capable = bool(have.get("videobalance") and have.get("textoverlay"))
            ctx = {"env": env, "have": have, "s": s, "p": p, "location": location,
                   "base": base, "key": key, "sink_el": "rtmp2sink", "recording": False}
            try:
                proc, mode = await self._launch(ctx)
            except RuntimeError as e:
                return self._fail(str(e))
            self.started_at = time.time()  # kept across reconnects
            self.reconnecting = 0
            self.stop_ev = asyncio.Event()
            self.session = asyncio.get_running_loop().create_task(self._session(proc, mode, ctx))
            await self._emit_status()
            return {"ok": True}
        finally:
            self.starting = False

    async def start_recording(self):
        """Record Game Mode locally to ~/Videos/Deck Live/ without streaming."""
        if self._live() or self.starting:
            return {"ok": False, "error": "Already live or recording"}
        self.starting = True
        try:
            self.last_error = ""
            self.stopping = False
            self.reloading = False
            s = _load()
            env = _user_env()
            if not shutil.which("gst-launch-1.0"):
                return self._fail("gst-launch-1.0 not found on this system")
            p = dict(PRESETS[s["preset"]])
            have = await _available(env)
            node = await _find_gamescope_node(env)
            if node is None:
                return self._fail(NO_NODE_MSG)
            home = getattr(decky, "DECKY_USER_HOME", os.path.expanduser("~"))
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            path = os.path.join(home, "Videos", "Deck Live", f"deck-live-{stamp}.flv")
            try:
                _prepare_diag_file(path)
            except OSError as e:
                return self._fail(f"Could not create recording file: {e}")
            self.mic_muted = False
            self.paused = False
            self.recording = True
            self.recording_file = path
            self.pause_capable = bool(have.get("videobalance"))
            self.slate_capable = bool(have.get("videobalance") and have.get("textoverlay"))
            ctx = {"env": env, "have": have, "s": s, "p": p, "location": path,
                   "base": path, "key": "", "sink_el": "filesink", "recording": True}
            try:
                proc, mode = await self._launch(ctx)
            except RuntimeError as e:
                self.recording = False
                self.recording_file = None
                return self._fail(str(e))
            self.started_at = time.time()
            self.reconnecting = 0
            self.stop_ev = asyncio.Event()
            self.session = asyncio.get_running_loop().create_task(self._session(proc, mode, ctx))
            await self._emit_status()
            return {"ok": True, "file": path}
        finally:
            self.starting = False

    async def reload_audio(self):
        """Hot-swap audio devices (e.g. after plugging in headphones) without ending the stream."""
        if not self._live():
            return {"ok": False, "error": "Not currently streaming"}
        if self.recording:
            return {"ok": False, "error": "Stop and start a new recording to switch audio devices"}
        if self.reloading:
            return {"ok": False, "error": "Audio reload already in progress"}
        self.reloading = True
        decky.logger.info("Reloading audio devices mid-stream")
        if self.proc:
            await _stop_proc(self.proc, 5)
        return {"ok": True}

    async def _launch(self, ctx):
        """(Re)resolve capture node + audio and spawn the pipeline. Raises RuntimeError."""
        env, s = ctx["env"], ctx["s"]
        latest = _load()
        game_vol = latest.get("game_vol", s["game_vol"])
        mic_gain = latest.get("mic_gain", s["mic_gain"])
        mic_device = latest.get("mic_device", s.get("mic_device", ""))
        pause_text = latest.get("pause_text", s.get("pause_text", DEFAULT_PAUSE_TEXT))
        sink_el = ctx.get("sink_el", "rtmp2sink")
        node = await _find_gamescope_node(env)
        if node is None:
            raise RuntimeError(NO_NODE_MSG)
        game_dev, mic_dev = await (_resolve_audio(env, preferred_mic=mic_device) if mic_device else _resolve_audio(env))
        decky.logger.info(f"Audio: game={game_dev} mic={mic_dev if s['mic'] else 'off'}")
        proc, mode, enc = await _spawn(env, dict(
            have=ctx["have"], node=node, p=ctx["p"], mic=s["mic"], sink_el=sink_el,
            location=ctx["location"], game_dev=game_dev, mic_dev=mic_dev, game_vol=game_vol,
            mic_gain=mic_gain, av_offset_ms=s["av_offset"],
            mic_muted=self.mic_muted, paused=self.paused,
            allow_pause=True, pause_text=pause_text))
        dest_log = ctx["location"] if sink_el == "filesink" else f"{ctx['base']}/<redacted>"
        decky.logger.info(f"Started ({mode}, encoder {enc}, preset {s['preset']}) -> {dest_log}")
        self.proc = proc
        self.mode = mode
        self.mic_enabled = bool(s["mic"])
        self.active_mic_dev = mic_dev
        self.active_env = env
        self.health = {"mode": mode}
        if mode != "worker" and self.mic_muted and self.mic_enabled and getattr(proc, "pid", None):
            asyncio.get_running_loop().create_task(
                _set_pactl_mic_mute(env, proc.pid, True, mic_dev=mic_dev, retries=12, delay=0.25))
        return proc, mode

    def _status_payload(self, live=None):
        is_live = self._live() if live is None else bool(live)
        has_pactl = bool(shutil.which("pactl"))
        return {
            "live": is_live,
            "started_at": self.started_at if is_live else None,
            "error": self.last_error,
            "reconnecting": self.reconnecting if is_live else 0,
            "mic_muted": self.mic_muted if is_live else False,
            "paused": self.paused if is_live else False,
            "recording": self.recording if is_live else False,
            "recording_file": self.recording_file if is_live else None,
            "mode": self.mode if is_live else None,
            "live_controls": bool(is_live and self.mode == "worker"),
            "mic_mute_capable": bool(is_live and self.mic_enabled and (self.mode == "worker" or has_pactl)),
            "pause_capable": bool(is_live and self.mode == "worker" and self.pause_capable),
            "slate_capable": bool(is_live and self.mode == "worker" and self.slate_capable),
        }

    async def _emit_status(self):
        await decky.emit("stream_status", self._status_payload())

    async def _emit_alert(self, level, body, title="Deck Live"):
        try:
            if not _load().get("alerts_enabled", True):
                return
            await decky.emit("stream_alert", {"level": level, "title": title, "body": _redact(body)})
        except Exception:
            pass

    async def _send_worker_cmd(self, payload):
        proc = self.proc
        if proc is None or self.mode != "worker" or getattr(proc, "returncode", None) is not None:
            return False
        stdin = getattr(proc, "stdin", None)
        if stdin is None or (hasattr(stdin, "is_closing") and stdin.is_closing()):
            return False
        try:
            stdin.write((json.dumps(payload) + "\n").encode())
            await stdin.drain()
            return True
        except Exception as e:
            decky.logger.warning(f"Failed sending worker command {payload.get('cmd')}: {e}")
            return False

    async def set_mic_mute(self, muted):
        if not self._live():
            return {"ok": False, "error": "Not currently streaming"}
        target = bool(muted)
        if self.mode == "worker":
            self.mic_muted = target
            if self.proc is not None:
                await self._send_worker_cmd({"cmd": "set_mic_mute", "muted": self.mic_muted})
            decky.logger.info(f"Mic {'muted' if self.mic_muted else 'unmuted'} (worker)")
            await self._emit_status()
            return {"ok": True, "mic_muted": self.mic_muted, "via": "worker"}
        # SteamOS / gst-launch fallback: mute only Deck Live's PipeWire/PulseAudio source-output.
        pid = getattr(self.proc, "pid", None)
        if not pid or not shutil.which("pactl"):
            return {"ok": False, "error": "Live mic mute unavailable (requires PyGObject or pactl)"}
        env = self.active_env if self.active_env is not None else _user_env()
        ok = await _set_pactl_mic_mute(env, pid, target, mic_dev=self.active_mic_dev, retries=4, delay=0.15)
        if not ok:
            return {"ok": False, "error": "Could not locate active microphone stream via pactl"}
        self.mic_muted = target
        decky.logger.info(f"Mic {'muted' if self.mic_muted else 'unmuted'} (pactl source-output)")
        await self._emit_status()
        return {"ok": True, "mic_muted": self.mic_muted, "via": "pactl"}

    async def set_stream_paused(self, paused):
        if not self._live():
            return {"ok": False, "error": "Not currently streaming"}
        if self.mode != "worker":
            return {"ok": False, "error": "Live stream pause requires PyGObject worker mode"}
        self.paused = bool(paused)
        if self.proc is not None:
            await self._send_worker_cmd({"cmd": "set_paused", "paused": self.paused})
        decky.logger.info(f"Stream {'paused (privacy blackout)' if self.paused else 'resumed'} (live)")
        await self._emit_status()
        return {"ok": True, "paused": self.paused}

    async def set_live_volumes(self, game_vol=None, mic_gain=None):
        s = _load()
        if game_vol is not None:
            s["game_vol"] = max(0, min(100, int(game_vol)))
        if mic_gain is not None:
            s["mic_gain"] = max(0, min(100, int(mic_gain)))
        _save(s)
        if self._live() and self.mode == "worker" and self.proc is not None:
            if game_vol is not None:
                await self._send_worker_cmd({"cmd": "set_game_vol", "vol": s["game_vol"]})
            if mic_gain is not None:
                await self._send_worker_cmd({"cmd": "set_mic_gain", "gain": s["mic_gain"]})
        return {"ok": True, "game_vol": s["game_vol"], "mic_gain": s["mic_gain"]}

    def _live(self):
        return self.session is not None and not self.session.done()

    async def _session(self, proc, mode, ctx):
        attempts, outage_start = 0, None
        try:
            while True:
                t0 = time.time()
                if proc is not None:
                    try:
                        rc, msg = await self._watch(proc, ctx["key"], mode)
                    except Exception as e:
                        # readline can raise LimitOverrunError. Kill the child before dropping
                        # the reference, or the panel shows Offline while the encoder keeps running.
                        await _abandon_proc(proc)
                        proc = None
                        self.proc = None
                        if self.stopping:
                            break
                        self.last_error = _redact(str(e), ctx.get("key"))[:300]
                        decky.logger.exception("Stream watcher failed")
                    else:
                        if self.stopping:
                            break
                        if self.reloading:
                            self.reloading = False
                            self.proc = None
                            try:
                                proc, mode = await self._launch(ctx)
                                self.last_error = ""
                                await self._emit_status()
                                continue
                            except Exception as e:
                                proc = None
                                self.last_error = _redact(str(e), ctx.get("key"))[:300]
                        elif ctx.get("recording"):
                            if rc != 0:
                                self.last_error = msg or f"Recording exited ({rc})"
                            break
                        else:
                            self.last_error = msg or f"Pipeline exited ({rc})"
                if ctx.get("recording"):
                    break
                if time.time() - t0 > 60:  # it had been streaming fine: fresh backoff budget
                    attempts, outage_start = 0, None
                outage_start = outage_start or time.time()
                if time.time() - outage_start > RECONNECT_GIVE_UP_S:
                    self.last_error = f"Gave up reconnecting after {RECONNECT_GIVE_UP_S // 60} min: {self.last_error}"
                    decky.logger.error(self.last_error)
                    await self._emit_alert("error", f"Stream ended: could not reconnect after {RECONNECT_GIVE_UP_S // 60} min")
                    break
                delay = RECONNECT_DELAYS[min(attempts, len(RECONNECT_DELAYS) - 1)]
                attempts += 1
                self.reconnecting = attempts
                self.proc = None
                decky.logger.warning(f"Stream dropped ({self.last_error}); reconnect #{attempts} in {delay}s")
                if attempts == 1:
                    await self._emit_alert("warn", f"Stream dropped — reconnecting in {delay}s…")
                await self._emit_status()
                try:
                    await asyncio.wait_for(self.stop_ev.wait(), delay)
                    break  # user pressed Stop during backoff
                except asyncio.TimeoutError:
                    pass
                try:
                    proc, mode = await self._launch(ctx)
                    self.reconnecting = 0
                    self.last_error = ""
                    await self._emit_status()
                    await self._emit_alert("info", "Stream reconnected!")
                except Exception as e:
                    proc = None
                    self.last_error = _redact(str(e), ctx["key"])[:300]
        finally:
            await _abandon_proc(proc)
            if self.proc is not proc:
                await _abandon_proc(self.proc)
            self.proc = None
            self.reconnecting = 0
            self.reloading = False
            self.started_at = None
            self.mic_muted = False
            self.mic_enabled = False
            self.active_mic_dev = None
            self.active_env = None
            self.paused = False
            self.recording = False
            self.recording_file = None
            self.mode = None
            self.pause_capable = False
            self.slate_capable = False
            self.health = {}
            if self.stopping:
                self.last_error = ""
            self.session_done()

    def session_done(self):
        asyncio.get_running_loop().create_task(decky.emit(
            "stream_status", self._status_payload(live=False)))

    async def _watch(self, proc, key, mode):
        """Pump worker output until the process exits. Returns (rc, redacted error message)."""
        errtask = asyncio.ensure_future(proc.stderr.read())
        last_log = 0
        stall_streak = 0
        last_stall_alert = 0
        worker_err = ""
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode(errors="replace").strip()
                if mode != "worker" or not text.startswith("{"):
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if "stats" in msg:
                    self.health = {"mode": mode, **msg["stats"]}
                    await decky.emit("stream_health", self.health)
                    gap = self.health.get("gap_ms") or 0
                    kbps = self.health.get("kbps")
                    if gap >= 1000 or (kbps is not None and kbps == 0 and not self.paused):
                        stall_streak += 1
                        if stall_streak >= 2 and time.time() - last_stall_alert >= 30:
                            last_stall_alert = time.time()
                            await self._emit_alert("warn", f"Sustained stream stall ({gap} ms gap · {kbps or 0} kbps)")
                    else:
                        stall_streak = 0
                    if time.time() - last_log >= 10:
                        last_log = time.time()
                        decky.logger.info(f"Health: {json.dumps(self.health)}")
                elif "error" in msg:
                    worker_err = msg["error"]
            err = (await errtask).decode(errors="replace").strip()
            rc = await proc.wait()
            msg = worker_err or (err.splitlines()[-1] if err else "")
            msg, err = _redact(msg, key), _redact(err, key)
            if self.stopping:
                decky.logger.info(f"Stream stopped by user (rc={rc})")
            elif self.reloading:
                decky.logger.info(f"Pipeline stopped for audio reload (rc={rc})")
            else:
                decky.logger.error(f"Pipeline exited rc={rc}: {err[-2000:]}")
            return rc, msg[:300]
        finally:
            if not errtask.done():
                errtask.cancel()
                try:
                    await errtask
                except (asyncio.CancelledError, Exception):
                    pass

    async def get_health(self):
        return self.health if self._live() else {}

    async def run_diagnostics(self, seconds=20):
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = 20
        seconds = max(5, min(30, seconds))
        if self._live():
            return {"ok": False, "error": "Stop the stream before running diagnostics"}
        env = _user_env()
        out = {"ok": False, "elements": {}, "nodes": [], "node": None, "encoder": None,
               "file": None, "size": 0, "error": "", "mode": None,
               "game_source": None, "mic_source": None, "game_peak_db": None,
               "seconds": seconds, "frames": None, "expected_frames": None, "file_duration": None,
               "max_gap_ms": None, "dropped": None, "duplicated": None, "src_fps": None, "media_duration": None,
               "wall_seconds": None, "stall": None, "warnings": [],
               "ingest_check": None, "recommendation": None}
        if not shutil.which("gst-launch-1.0"):
            out["error"] = "gst-launch-1.0 not found"
            return out
        have = await _available(env)
        out["elements"] = have
        nodes = await _pw_video_nodes(env)
        out["nodes"] = [f"{n['id']}: {n['name']} {n['desc']}".strip() for n in nodes]
        pick = _pick_gamescope(nodes)
        if not pick:
            out["error"] = NO_NODE_MSG
            return out
        out["node"] = f"{pick['id']} ({pick['name']})"
        home = getattr(decky, "DECKY_USER_HOME", os.path.expanduser("~"))
        path = os.path.join(home, "Videos", "decky-live-test.flv")
        try:
            _prepare_diag_file(path)
        except OSError as e:
            out["error"] = f"Could not prepare the test file: {e}"
            return out
        st = _load()
        p = PRESETS[st["preset"]]
        plat = st["platform"] if st["platform"] in ENABLED_PLATFORMS else ENABLED_PLATFORMS[0]
        ingest_url = PLATFORMS[plat]["url"] or st.get("custom_urls", {}).get(plat, "")
        ingest_task = asyncio.ensure_future(_check_ingest_reachability(ingest_url)) if ingest_url else None
        pref_mic = st.get("mic_device") or ""
        game_dev, mic_dev = await (_resolve_audio(env, preferred_mic=pref_mic) if pref_mic else _resolve_audio(env))
        out["game_source"] = game_dev or "@DEFAULT_MONITOR@ (unresolved)"
        out["mic_source"] = (mic_dev or "default (unresolved)") if st["mic"] else "off"
        out["av_offset"] = st["av_offset"]
        try:
            proc, mode, enc = await _spawn(env, dict(
                have=have, node=pick["id"], p=p, mic=st["mic"], sink_el="filesink", location=path,
                game_dev=game_dev, mic_dev=mic_dev, game_vol=st["game_vol"], mic_gain=st["mic_gain"],
                meter=True, av_offset_ms=st["av_offset"], _duration=seconds))
        except RuntimeError as e:
            out["error"] = str(e)
            return out
        out["encoder"], out["mode"] = enc, mode
        errtask = asyncio.ensure_future(proc.stderr.read())
        peaks, last, werr = [], {}, ""

        async def pump():
            nonlocal last, werr
            while True:
                line = await proc.stdout.readline()
                if not line:
                    return
                t = line.decode(errors="replace").strip()
                if mode == "worker" and t.startswith("{"):
                    try:
                        m = json.loads(t)
                    except ValueError:
                        continue
                    if "level" in m:
                        peaks.append(m["level"])
                    elif "stats" in m:
                        last = m["stats"]
                    elif "error" in m:
                        werr = m["error"]
                else:
                    peaks.extend(_peaks(t))
        reader = asyncio.ensure_future(pump())
        if mode != "worker":  # gst-launch has no duration option: SIGINT after N seconds
            try:
                await asyncio.wait_for(proc.wait(), seconds)
            except asyncio.TimeoutError:
                await _stop_proc(proc)
        try:
            await asyncio.wait_for(proc.wait(), seconds + 15)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        await reader
        err = (await errtask).decode(errors="replace").strip()
        out["game_peak_db"] = round(max(peaks), 1) if peaks else None
        out["file"] = path
        out["size"] = os.path.getsize(path) if os.path.exists(path) else 0
        out["expected_frames"] = seconds * p["fps"]
        if last:
            out["frames"] = last.get("vframes")
            out["max_gap_ms"] = last.get("max_gap_ms")
            out["dropped"] = last.get("dropped")
            out["duplicated"] = last.get("duplicated")
            out["src_fps"] = last.get("src_fps_avg")
            out["media_duration"] = last.get("media_s")
        if shutil.which("gst-discoverer-1.0") and out["size"]:
            disc = await _run(f"gst-discoverer-1.0 {shlex.quote(path)}", env)
            m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", disc)
            if m:
                out["file_duration"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2)
        w = out["warnings"]
        if out["frames"] is not None and out["frames"] < 0.9 * out["expected_frames"]:
            w.append(f"Only {out['frames']}/{out['expected_frames']} frames encoded (pipeline can't keep up)")
        if out["max_gap_ms"] is not None and out["max_gap_ms"] > 500:
            w.append(f"Video stalled up to {out['max_gap_ms']} ms")
        wall = last.get("elapsed") if last else None
        out["wall_seconds"] = wall
        if out["frames"] is not None and out["frames"] < 0.9 * out["expected_frames"] and p["fps"] >= 60:
            w.append("Encoder can't sustain 60 fps here - try 1080p30 or 720p60")
        if out["file_duration"] is None:
            out["file_duration"] = out["media_duration"]
        if out["src_fps"] is not None and out["src_fps"] < 0.5 * p["fps"]:
            w.append(f"Capture delivers only {out['src_fps']} fps from gamescope (videorate duplicates the rest)")
        ref = wall or seconds
        if out["file_duration"] is not None and abs(out["file_duration"] - ref) > 1.5:
            w.append(f"File is {out['file_duration']} s for {ref} s wall-clock "
                     f"({round(100 * out['file_duration'] / ref)}% of realtime)")
        if out["game_peak_db"] is not None and out["game_peak_db"] < -90:
            w.append("Game audio is digital silence; is a game/video playing?")
        if ingest_task is not None:
            try:
                out["ingest_check"] = await ingest_task
            except Exception as e:
                out["ingest_check"] = {"ok": False, "host": None, "port": None, "tls": False,
                                       "rtt_ms": None, "error": _redact(str(e))[:160]}
            if out["ingest_check"] and not out["ingest_check"].get("ok"):
                w.append(f"Ingest unreachable ({out['ingest_check'].get('error') or 'network error'})")
        out["recommendation"] = _recommend_preset(
            st["preset"], out["frames"], out["expected_frames"], out["max_gap_ms"], out["encoder"])
        out["stall"] = bool(w)
        out["ok"] = out["size"] > 50_000 and (not werr or werr == "EOS timeout")
        if werr == "EOS timeout":
            w.append("EOS timed out; file was finalized by forced shutdown")
        if not out["ok"]:
            out["error"] = (werr or (err.splitlines()[-1] if err else "Test file empty or too small"))[:300]
        decky.logger.info(f"Diagnostics: {json.dumps(out)}")
        return out

    def _fail(self, msg):
        msg = _redact(msg)
        self.last_error = msg
        decky.logger.error(msg)
        return {"ok": False, "error": msg}

    async def stop_stream(self):
        if not self._live():
            return True
        self.stopping = True  # user-initiated: exit is not an error; cancels reconnect backoff
        self.stop_ev.set()
        if self.proc:
            await _stop_proc(self.proc, 10)  # SIGINT -> EOS, SIGKILL after 10 s
        try:
            await asyncio.wait_for(asyncio.shield(self.session), 5)
        except Exception:
            pass
        return True

    # ---------- Game Help add-on ----------
    _gh = None

    def _gamehelp(self):
        if gamehelp is None:
            raise RuntimeError("Game Help module failed to load")
        if self._gh is None:
            self._gh = gamehelp.GameHelp(os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "gamehelp"),
                                         decky.logger, _user_env)
        return self._gh

    async def gh_get_settings(self):
        s = _load()
        gh = self._gamehelp() if gamehelp else None
        return {"enabled": s["gh_enabled"], "has_key": bool(s["gh_api_key"]),
                "pin_channel": s["gh_pin_channel"],
                "quota_used": gh.quota_used() if gh else 0,
                "quota_limit": gamehelp.QUOTA_GUARD if gamehelp else 0,
                "cache_entries": gh.cache_count() if gh else 0,
                "ytdlp": bool(gh and gh.ytdlp_path()),
                "topics": list(gamehelp.TOPICS.keys()) if gamehelp else []}

    async def gh_clear_cache(self):
        try:
            self._gamehelp().clear_cache()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}

    async def gh_recent_games(self):
        try:
            return self._gamehelp().recent_games()
        except Exception:
            return []

    async def gh_saved_videos(self, game=""):
        try:
            return self._gamehelp().saved_videos(game or None)
        except Exception:
            return []

    async def gh_toggle_saved_video(self, item, game=""):
        try:
            gh = self._gamehelp()
            vid = str((item or {}).get("id") or "").strip()
            if not vid:
                return {"ok": False, "error": "Missing video id"}
            if gh.is_saved(vid):
                gh.unsave_video(vid)
                saved = False
            else:
                gh.save_video(
                    vid, game, item.get("title", ""), item.get("channel", ""),
                    item.get("duration"), item.get("views"),
                )
                saved = True
            return {"ok": True, "saved": saved, "items": gh.saved_videos()}
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}

    async def gh_set_settings(self, enabled, pin_channel):
        s = _load()
        s["gh_enabled"] = bool(enabled)
        s["gh_pin_channel"] = (pin_channel or "").strip()
        _save(s)
        return True

    async def gh_set_api_key(self, key):
        s = _load()
        s["gh_api_key"] = (key or "").strip()
        _save(s)
        decky.logger.info("Game Help API key " + ("set" if s["gh_api_key"] else "cleared"))  # never log it
        return True

    async def gh_search(self, game, topic="walkthrough", extra="", refresh=False):
        s = _load()
        try:
            return await self._gamehelp().search(game, topic, extra, s["gh_api_key"],
                                                 s["gh_pin_channel"], bool(refresh))
        except Exception as e:
            decky.logger.exception("Game Help search failed")
            return {"items": [], "error": str(e)[:300], "provider": None}

    async def gh_install_ytdlp(self):
        try:
            path = await self._gamehelp().install_ytdlp()
            return {"ok": True, "path": path}
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}

    async def _main(self):
        decky.logger.info("Deck Live loaded")

    async def _unload(self):
        await self.stop_stream()
        decky.logger.info("Deck Live unloaded")

    async def _uninstall(self):
        await self.stop_stream()
