"""Tests for Deck Live v2.2.0 creator features:
- Custom RTMP(S), Kick, and Rumble platforms & strict URL validation
- Microphone input device enumeration & preferred mic resolution
- Branded BRB / Privacy Pause slate (textoverlay + pause text sanitization)
- Headphone hot-swap reload_audio without backoff delay
- Local Recording mode (filesink, no auto-reconnect)
"""
import asyncio, logging, os, sys, tempfile, types, unittest
from unittest import mock

sys.modules.setdefault("decky", types.SimpleNamespace(
    logger=logging.getLogger("t"), DECKY_PLUGIN_SETTINGS_DIR=tempfile.mkdtemp(),
    DECKY_PLUGIN_RUNTIME_DIR=tempfile.mkdtemp(), DECKY_USER="box", DECKY_USER_HOME="/tmp",
    emit=mock.AsyncMock()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import main as m  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class RtmpValidationAndPlatforms(unittest.TestCase):
    def test_enabled_platforms_include_kick_rumble_custom(self):
        for pid in ("youtube", "twitch", "kick", "rumble", "custom"):
            self.assertIn(pid, m.ENABLED_PLATFORMS)
            self.assertIn(pid, m.PLATFORMS)

    def test_validate_rtmp_url_accepts_valid_and_rejects_unsafe(self):
        self.assertEqual(m._validate_rtmp_url("rtmps://ingest.example.com/live"), "rtmps://ingest.example.com/live")
        self.assertEqual(m._validate_rtmp_url("rtmp://live.rumble.com/live"), "rtmp://live.rumble.com/live")
        self.assertEqual(m._validate_rtmp_url(""), "")
        for bad in (
            "https://example.com/live",
            "file:///etc/passwd",
            "rtmp://host/app; rm -rf /",
            'rtmp://host/app" ! fakesink',
            "rtmp://host/app\nnewline",
            "rtmp:///nohost",
        ):
            with self.assertRaises(ValueError, msg=bad):
                m._validate_rtmp_url(bad)

    def test_kick_bitrate_cap(self):
        self.assertEqual(m._effective_kbps("kick", "1080p60"), 8000)
        self.assertEqual(m._effective_kbps("youtube", "1080p60"), 9000)
        self.assertEqual(m._effective_kbps("twitch", "1080p60"), 6000)


class PauseSlateAndPipeline(unittest.TestCase):
    HAVE = {
        "x264enc": True, "avenc_aac": True, "rtmp2sink": True,
        "videobalance": True, "textoverlay": True,
    }

    def test_pause_text_sanitizes_quotes_and_control_chars(self):
        cleaned = m._sanitize_pause_text('Be "Right"\nBack; `now`')
        self.assertNotIn('"', cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn(";", cleaned)
        self.assertEqual(m._sanitize_pause_text("   "), m.DEFAULT_PAUSE_TEXT)

    def test_pipeline_includes_textoverlay_silent_when_unpaused(self):
        pipe, _ = m._build_pipeline(
            self.HAVE, 1, m.PRESETS["720p30"], mic=False, sink_el="rtmp2sink",
            location="rtmp://example.invalid/app/k", shell=False, paused=False,
            pause_text="BRB grabbing coffee")
        self.assertIn("videobalance name=vbal brightness=0.0 contrast=1.0", pipe)
        self.assertIn('textoverlay name=pausetxt text="BRB grabbing coffee" silent=true', pipe)

    def test_pipeline_activates_textoverlay_when_paused_and_recording(self):
        pipe, _ = m._build_pipeline(
            self.HAVE, 1, m.PRESETS["720p30"], mic=False, sink_el="filesink",
            location="/tmp/rec.flv", shell=False, paused=True, allow_pause=True,
            pause_text="PAUSED")
        self.assertIn("videobalance name=vbal brightness=-1.0 contrast=0.0", pipe)
        self.assertIn('textoverlay name=pausetxt text="PAUSED" silent=false', pipe)


class AudioDeviceDiscovery(unittest.TestCase):
    SAMPLE_PACTL = """Source #41
\tState: SUSPENDED
\tName: alsa_output.pci-0000.analog-stereo.monitor
\tDescription: Monitor of Built-in Audio
Source #42
\tState: RUNNING
\tName: alsa_input.pci-0000.analog-stereo
\tDescription: Built-in Handheld Mic
Source #43
\tState: IDLE
\tName: bluez_input.AA_BB_CC.handsfree
\tDescription: Headset Mic
"""

    def test_list_mic_sources_excludes_monitors(self):
        async def fake_pactl(args, env):
            return self.SAMPLE_PACTL if args == "list sources" else ""

        with mock.patch.object(m, "_pactl", fake_pactl):
            mics = run(m._list_mic_sources({}))
        self.assertEqual(len(mics), 2)
        self.assertEqual(mics[0]["id"], "alsa_input.pci-0000.analog-stereo")
        self.assertEqual(mics[0]["label"], "Built-in Handheld Mic")
        self.assertEqual(mics[1]["id"], "bluez_input.AA_BB_CC.handsfree")

    def test_resolve_audio_honors_preferred_mic(self):
        async def fake_pactl(args, env):
            if args == "get-default-sink":
                return "alsa_output.pci-0000.analog-stereo"
            if args == "get-default-source":
                return "alsa_input.pci-0000.analog-stereo"
            if args == "list sources":
                return self.SAMPLE_PACTL
            return ""

        with mock.patch.object(m, "_pactl", fake_pactl):
            game, mic = run(m._resolve_audio({}, preferred_mic="bluez_input.AA_BB_CC.handsfree"))
        self.assertEqual(game, "alsa_output.pci-0000.analog-stereo.monitor")
        self.assertEqual(mic, "bluez_input.AA_BB_CC.handsfree")


class AudioHotSwapAndRecording(unittest.TestCase):
    def test_reload_audio_restarts_immediately_without_backoff(self):
        plugin = m.Plugin()
        plugin.stop_ev = asyncio.Event()
        plugin.reloading = True
        launches = []

        class P:
            def __init__(self):
                self.returncode = 0
            def send_signal(self, sig): pass
            def kill(self): pass
            async def wait(self): return 0

        async def fake_watch(proc, key, mode):
            if not launches:
                return 0, ""  # first proc exits for reload
            plugin.stopping = True
            return 0, ""

        async def fake_launch(ctx):
            launches.append(ctx)
            return P(), "worker"

        async def go():
            with mock.patch.object(plugin, "_watch", fake_watch), \
                    mock.patch.object(plugin, "_launch", fake_launch), \
                    mock.patch.object(plugin, "_emit_status", new=mock.AsyncMock()), \
                    mock.patch.object(plugin, "session_done"):
                await plugin._session(P(), "worker", {"key": "k"})

        run(go())
        self.assertEqual(len(launches), 1)
        self.assertFalse(plugin.reloading)

    def test_recording_session_does_not_auto_reconnect(self):
        plugin = m.Plugin()
        plugin.stop_ev = asyncio.Event()
        launches = []

        class P:
            returncode = 0
            def send_signal(self, sig): pass
            def kill(self): pass
            async def wait(self): return 0

        async def fake_watch(proc, key, mode):
            return 0, ""

        async def fake_launch(ctx):
            launches.append(ctx)
            return P(), "worker"

        async def go():
            with mock.patch.object(plugin, "_watch", fake_watch), \
                    mock.patch.object(plugin, "_launch", fake_launch), \
                    mock.patch.object(plugin, "_emit_status", new=mock.AsyncMock()), \
                    mock.patch.object(plugin, "session_done"):
                await plugin._session(P(), "worker", {"key": "", "recording": True})

        run(go())
        self.assertEqual(len(launches), 0)
        self.assertFalse(plugin.recording)


if __name__ == "__main__":
    unittest.main()
