"""Tests for Deck Live v2.3.0 Phase 2 features:
- SteamOS gst-launch live mic mute via pactl source-output (never muting .monitor)
- In-game health toast alerts (drop/reconnect/stall)
- Diagnostics ingest TCP/TLS preflight & automatic preset recommendations
- Game Help recent games history, saved guide bookmarks, and yt-dlp 2026.12.12 pin
"""
import asyncio, logging, os, shutil, sys, tempfile, types, unittest
from unittest import mock

sys.modules.setdefault("decky", types.SimpleNamespace(
    logger=logging.getLogger("t"), DECKY_PLUGIN_SETTINGS_DIR=tempfile.mkdtemp(),
    DECKY_PLUGIN_RUNTIME_DIR=tempfile.mkdtemp(), DECKY_USER="box", DECKY_USER_HOME="/tmp",
    emit=mock.AsyncMock()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import main as m  # noqa: E402
import gamehelp as gh  # noqa: E402


def run(coro):
    return asyncio.run(coro)


SAMPLE_SOURCE_OUTPUTS = """Source Output #71
\tDriver: PipeWire
\tSource: 41
\tProperties:
\t\tapplication.process.id = "4242"
\t\tmedia.name = "GameAudio"
Source Output #72
\tDriver: PipeWire
\tSource: 42
\tProperties:
\t\tapplication.process.id = "4242"
\t\tmedia.name = "MicStream"
Source Output #73
\tDriver: PipeWire
\tSource: 42
\tProperties:
\t\tapplication.process.id = "9999"
\t\tmedia.name = "Discord"
"""

SAMPLE_SHORT_SOURCES = (
    "41\talsa_output.pci-0000.analog-stereo.monitor\tPipeWire\ts32le\tRUNNING\n"
    "42\talsa_input.pci-0000.analog-stereo\tPipeWire\ts32le\tRUNNING\n"
)


class SteamOSPactlMicMute(unittest.TestCase):
    def test_find_mic_source_outputs_skips_monitor_and_other_pids(self):
        async def fake_pactl(args, env):
            if args == "list source-outputs":
                return SAMPLE_SOURCE_OUTPUTS
            if args == "list short sources":
                return SAMPLE_SHORT_SOURCES
            return ""

        with mock.patch.object(m, "_pactl", fake_pactl):
            ids = run(m._find_mic_source_outputs({}, pid=4242))
        self.assertEqual(ids, ["72"])

    def test_gst_launch_set_mic_mute_calls_pactl_only_on_mic_stream(self):
        calls = []

        async def fake_pactl(args, env):
            calls.append(args)
            if args == "list source-outputs":
                return SAMPLE_SOURCE_OUTPUTS
            if args == "list short sources":
                return SAMPLE_SHORT_SOURCES
            return ""

        plugin = m.Plugin()
        plugin.mode = "gst-launch"
        plugin.mic_enabled = True
        plugin.proc = types.SimpleNamespace(pid=4242, returncode=None)
        plugin.session = mock.Mock(done=mock.Mock(return_value=False))

        async def go():
            with mock.patch.object(m, "_pactl", fake_pactl), \
                    mock.patch.object(m.shutil, "which", return_value="/usr/bin/pactl"), \
                    mock.patch.object(plugin, "_emit_status", new=mock.AsyncMock()):
                r_mute = await plugin.set_mic_mute(True)
                r_unmute = await plugin.set_mic_mute(False)
            return r_mute, r_unmute

        r1, r2 = run(go())
        self.assertTrue(r1["ok"] and r1["mic_muted"] and r1["via"] == "pactl")
        self.assertTrue(r2["ok"] and not r2["mic_muted"] and r2["via"] == "pactl")
        self.assertIn("set-source-output-mute 72 1", calls)
        self.assertIn("set-source-output-mute 72 0", calls)
        self.assertFalse(any("71" in c or "73" in c for c in calls))


class DiagnosticsPreflightAndRecommendations(unittest.TestCase):
    def test_recommend_preset_steps_down_on_low_fps(self):
        rec = m._recommend_preset("1080p60", frames=900, expected_frames=1200, max_gap_ms=120, encoder="vah264enc")
        self.assertTrue(rec["change"])
        self.assertEqual(rec["preset"], "720p60")

    def test_recommend_preset_steps_down_for_software_encoder(self):
        rec = m._recommend_preset("1080p60", frames=1200, expected_frames=1200, max_gap_ms=40, encoder="x264enc")
        self.assertTrue(rec["change"])
        self.assertEqual(rec["preset"], "720p60")

    def test_recommend_preset_suggests_upgrade_on_fast_hardware(self):
        rec = m._recommend_preset("720p30", frames=600, expected_frames=600, max_gap_ms=40, encoder="vah264enc")
        self.assertTrue(rec["change"])
        self.assertEqual(rec["preset"], "1080p60")

    def test_recommend_preset_keeps_healthy_1080p60(self):
        rec = m._recommend_preset("1080p60", frames=1190, expected_frames=1200, max_gap_ms=80, encoder="vah264enc")
        self.assertFalse(rec["change"])
        self.assertEqual(rec["preset"], "1080p60")

    def test_ingest_check_handles_valid_mock_connection_and_invalid_url(self):
        bad = run(m._check_ingest_reachability("https://not-rtmp.example/live"))
        self.assertFalse(bad["ok"])

        class DummyWriter:
            def close(self): pass
            async def wait_closed(self): pass

        async def fake_open(host, port, ssl=None):
            return None, DummyWriter()

        with mock.patch("asyncio.open_connection", side_effect=fake_open):
            ok = run(m._check_ingest_reachability("rtmps://a.rtmps.youtube.com:443/live2"))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["host"], "a.rtmps.youtube.com")
        self.assertEqual(ok["port"], 443)
        self.assertTrue(ok["tls"])
        self.assertIsInstance(ok["rtt_ms"], int)


class GameHelpBookmarksAndHistory(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.g = gh.GameHelp(self.d, logging.getLogger("t"))

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_ytdlp_pin_updated_to_2026_12_12(self):
        self.assertEqual(gh.YTDLP_VERSION, "2026.12.12")
        self.assertEqual(len(gh.YTDLP_SHA256), 64)

    def test_recent_games_recorded_and_ordered(self):
        self.g.record_recent_game("Hades II", "1145350")
        self.g.record_recent_game("Elden Ring", "1245620")
        rec = self.g.recent_games()
        self.assertEqual([r["name"] for r in rec], ["Elden Ring", "Hades II"])
        self.assertEqual(rec[0]["appid"], "1245620")

    def test_save_and_unsave_video_bookmarks(self):
        self.assertFalse(self.g.is_saved("abc12345678"))
        self.g.save_video("abc12345678", "Hades II", "Chronos Boss Guide", "VetTV", 600, 12000)
        self.assertTrue(self.g.is_saved("abc12345678"))
        saved = self.g.saved_videos("Hades II")
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["title"], "Chronos Boss Guide")
        self.g.unsave_video("abc12345678")
        self.assertFalse(self.g.is_saved("abc12345678"))
        self.assertEqual(self.g.saved_videos(), [])


if __name__ == "__main__":
    unittest.main()
