"""Tests for v2.1 live controls (mic mute, privacy stream pause, live volume), key clearing,
and Game Help HTML decoding / cache management."""
import asyncio, json, logging, os, shutil, subprocess, sys, tempfile, types, unittest
from unittest import mock

sys.modules.setdefault("decky", types.SimpleNamespace(
    logger=logging.getLogger("t"), DECKY_PLUGIN_SETTINGS_DIR=tempfile.mkdtemp(),
    DECKY_PLUGIN_RUNTIME_DIR=tempfile.mkdtemp(), DECKY_USER="box", DECKY_USER_HOME="/tmp",
    emit=mock.AsyncMock()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import main as m  # noqa: E402
import gamehelp as gh  # noqa: E402

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # noqa: F401
    HAS_GI = True
except Exception:
    HAS_GI = False


def run(coro):
    return asyncio.run(coro)


class FakeStdin:
    def __init__(self):
        self.chunks = []
        self.closed = False

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    def is_closing(self):
        return self.closed

    def messages(self):
        raw = b"".join(self.chunks).decode()
        return [json.loads(line) for line in raw.splitlines() if line.strip()]


class LiveProc:
    def __init__(self):
        self.returncode = None
        self.stdin = FakeStdin()

    def send_signal(self, sig):
        self.returncode = -sig

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode or 0


class PipelineControls(unittest.TestCase):
    HAVE = {"x264enc": True, "avenc_aac": True, "rtmp2sink": True, "videobalance": True}

    def test_pipeline_names_volume_and_videobalance_elements(self):
        pipe, _ = m._build_pipeline(
            self.HAVE, 1, m.PRESETS["720p30"], mic=True, sink_el="rtmp2sink",
            location="rtmp://example.invalid/app/k", shell=False, mic_muted=True, paused=False)
        self.assertIn("volume name=gamevol volume=1.00 mute=false", pipe)
        self.assertIn("volume name=micvol volume=1.00 mute=true", pipe)
        self.assertIn("videobalance name=vbal brightness=0.0 contrast=1.0", pipe)

    def test_pipeline_paused_blacks_out_video_and_mutes_all_audio(self):
        pipe, _ = m._build_pipeline(
            self.HAVE, 1, m.PRESETS["720p30"], mic=True, sink_el="rtmp2sink",
            location="rtmp://example.invalid/app/k", shell=False, mic_muted=False, paused=True)
        self.assertIn("volume name=gamevol volume=1.00 mute=true", pipe)
        self.assertIn("volume name=micvol volume=1.00 mute=true", pipe)
        self.assertIn("videobalance name=vbal brightness=-1.0 contrast=0.0", pipe)

    def test_filesink_diagnostics_omits_videobalance(self):
        pipe, _ = m._build_pipeline(
            self.HAVE, 1, m.PRESETS["720p30"], mic=False, sink_el="filesink",
            location="/tmp/diag.flv", shell=False)
        self.assertNotIn("videobalance", pipe)


class LiveControlMethods(unittest.TestCase):
    def _live_plugin(self, mode="worker"):
        plugin = m.Plugin()
        plugin.proc = LiveProc()
        plugin.mode = mode
        plugin.pause_capable = True
        plugin.session = mock.Mock(done=mock.Mock(return_value=False))
        return plugin

    def test_mic_mute_and_pause_send_json_commands(self):
        plugin = self._live_plugin("worker")

        async def go():
            with mock.patch.object(plugin, "_emit_status", new=mock.AsyncMock()):
                r1 = await plugin.set_mic_mute(True)
                r2 = await plugin.set_stream_paused(True)
                r3 = await plugin.set_live_volumes(game_vol=75, mic_gain=40)
                r4 = await plugin.set_stream_paused(False)
            return r1, r2, r3, r4

        r1, r2, r3, r4 = run(go())
        self.assertTrue(r1["ok"] and r1["mic_muted"])
        self.assertTrue(r2["ok"] and r2["paused"])
        self.assertTrue(r3["ok"] and r3["game_vol"] == 75 and r3["mic_gain"] == 40)
        self.assertTrue(r4["ok"] and not r4["paused"])
        self.assertTrue(plugin.mic_muted)  # mic remains muted after unpausing
        msgs = plugin.proc.stdin.messages()
        self.assertEqual(msgs, [
            {"cmd": "set_mic_mute", "muted": True},
            {"cmd": "set_paused", "paused": True},
            {"cmd": "set_game_vol", "vol": 75},
            {"cmd": "set_mic_gain", "gain": 40},
            {"cmd": "set_paused", "paused": False},
        ])

    def test_gst_launch_mode_rejects_live_pause_and_requires_pactl_for_mute(self):
        plugin = self._live_plugin("gst-launch")
        with mock.patch.object(m.shutil, "which", return_value=None):
            r1 = run(plugin.set_mic_mute(True))
        r2 = run(plugin.set_stream_paused(True))
        self.assertFalse(r1["ok"])
        self.assertFalse(r2["ok"])
        self.assertIn("pactl", r1["error"])
        self.assertIn("PyGObject", r2["error"])

    def test_clear_stream_key_removes_saved_key(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        plugin = m.Plugin()
        with mock.patch.object(m, "SETTINGS_PATH", path):
            run(plugin.set_stream_key("youtube", "my-secret"))
            self.assertTrue(run(plugin.get_state())["has_key"].get("youtube"))
            run(plugin.clear_stream_key("youtube"))
            self.assertFalse(run(plugin.get_state())["has_key"].get("youtube"))
        shutil.rmtree(d)


class GameHelpFixes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.g = gh.GameHelp(self.d, logging.getLogger("t"))

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_api_search_decodes_html_entities(self):
        def fake_http(url):
            if "/search?" in url:
                return {"items": [{"id": {"videoId": "abc12345678"}, "snippet": {
                    "title": "It&#39;s a Boss &amp; &quot;Secret&quot; Guide",
                    "channelTitle": "Vet &amp; Crew", "channelId": "UC1"}}]}
            return {"items": [{"id": "abc12345678", "contentDetails": {"duration": "PT5M"},
                               "statistics": {"viewCount": "500"}}]}

        with mock.patch.object(self.g, "_http_json", side_effect=fake_http):
            r = run(self.g.search("Hades II", "boss", api_key="K"))
        self.assertEqual(r["items"][0]["title"], 'It\'s a Boss & "Secret" Guide')
        self.assertEqual(r["items"][0]["channel"], "Vet & Crew")

    def test_cache_count_and_clear_cache(self):
        self.g._cache_put("q1", "api", [{"id": "abc12345678", "title": "t", "channel": "c"}])
        self.g._cache_put("q2", "yt-dlp", [{"id": "def12345678", "title": "t2", "channel": "c2"}])
        self.assertEqual(self.g.cache_count(), 2)
        self.g.clear_cache()
        self.assertEqual(self.g.cache_count(), 0)


@unittest.skipUnless(HAS_GI, "PyGObject GStreamer not installed in this environment")
class GstWorkerIntegration(unittest.TestCase):
    def test_worker_handles_live_stdin_commands_and_eos(self):
        worker = os.path.join(os.path.dirname(__file__), "..", "gst_worker.py")
        pipe = (
            "videotestsrc num-buffers=15 ! video/x-raw,width=160,height=120,framerate=15/1 ! "
            "videobalance name=vbal brightness=0.0 contrast=1.0 ! fakesink "
            "audiotestsrc num-buffers=15 ! volume name=gamevol volume=1.0 mute=false ! fakesink "
            "audiotestsrc num-buffers=15 ! volume name=micvol volume=1.0 mute=false ! fakesink"
        )
        payload = "\n".join([
            json.dumps({"pipeline": pipe, "duration": None, "paused": False, "mic_muted": False}),
            json.dumps({"cmd": "set_mic_mute", "muted": True}),
            json.dumps({"cmd": "set_paused", "paused": True}),
            json.dumps({"cmd": "set_game_vol", "vol": 50}),
            json.dumps({"cmd": "set_mic_gain", "gain": 80}),
            json.dumps({"cmd": "set_paused", "paused": False}),
        ]) + "\n"
        res = subprocess.run(
            [sys.executable, worker],
            input=payload,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
        self.assertTrue(any(obj.get("eos") for obj in lines), lines)


if __name__ == "__main__":
    unittest.main()
