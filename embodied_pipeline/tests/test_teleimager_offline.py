"""Offline checks for the optional TeleImager single shot (fake camera_stream, no network).

The workstation's camera Python is replaced by this interpreter and ``camera_stream.py``
by a local fake, so the real child-process path, argument list and files are exercised.
"""
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from embodied_pipeline.ui import field_backend as files, hume_controls, linux_check
from embodied_pipeline.ui import table_inspection as table, teleimager_capture as tele

FAKE_STREAM = '''import json, os
from contextlib import contextmanager
MODE = os.environ.get("FAKE_TELE_MODE", "ok")
if MODE == "missing":
    import lerobot_dependency_that_is_not_installed
HERE = os.path.dirname(os.path.abspath(__file__))
JPEG = open(os.path.join(HERE, "frame.jpg"), "rb").read()

class Stream:
    def __init__(self):
        self.count = 0
    def poll(self, ms):
        assert ms == 3000
        return not (MODE == "timeout" and self.count >= 2)
    def recv(self):
        self.count += 1
        if MODE == "corrupt":
            return JPEG[:len(JPEG) // 2]
        return JPEG + b"#%d" % self.count

@contextmanager
def head_camera_stream(host, port, value):
    with open(os.path.join(HERE, "calls.jsonl"), "a") as log:
        log.write(json.dumps({"host": host, "port": port, "value": value,
                              "cwd": os.getcwd(),
                              "key_seen": "DASHSCOPE_API_KEY" in os.environ}) + "\\n")
    yield Stream(), port

def decode_jpeg(data):
    if MODE == "bad":
        raise ValueError("decode_jpeg rejected the frame")
    return None  # No documented return value; None must not be read as failure.
'''


def jpeg():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (180, 180, 180)).save(out, "JPEG")
    return out.getvalue()


class TeleCase(unittest.TestCase):
    def setUp(self):
        gc.collect()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.scripts = self.base / "scripts"
        self.scripts.mkdir()
        (self.scripts / "camera_stream.py").write_text(FAKE_STREAM, encoding="utf-8")
        self.frame = jpeg()
        (self.scripts / "frame.jpg").write_bytes(self.frame)
        for patcher in (patch.object(files, "ROOT", self.base / "project"),
                        patch.dict(os.environ, {tele.PYTHON_ENV: sys.executable,
                                                tele.SCRIPTS_ENV: str(self.scripts),
                                                "DASHSCOPE_API_KEY": "offline-secret"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def calls(self):
        log = self.scripts / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class CaptureTests(TeleCase):
    def test_last_of_five_frames_is_saved_as_preview_only(self):
        folder, meta, data = tele.take_picture("10.0.0.7:60001")
        self.assertEqual(data, self.frame + b"#5")
        self.assertEqual((folder / "color.jpg").read_bytes(), data)
        saved = files.read(folder / "capture.json")
        self.assertEqual(saved, meta)
        self.assertEqual(meta["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual((meta["source"], meta["host"], meta["port"], meta["frames_read"]),
                         (tele.SOURCE, "10.0.0.7", 60001, 5))
        self.assertIsNone(meta["frame_id"])
        self.assertIsNone(meta["exposure_time"])
        self.assertTrue(meta["preview_only"])
        self.assertFalse(meta["freshness_verified"])
        self.assertFalse(meta["bound_to_station_or_round"])
        call, = self.calls()
        self.assertEqual((call["host"], call["port"], call["value"]), ("10.0.0.7", 60001, 5))
        self.assertEqual(Path(call["cwd"]).resolve(), self.scripts.resolve())
        self.assertFalse(call["key_seen"])  # Secrets never reach the camera process.
        self.assertNotIn("offline-secret", json.dumps(saved))

    def test_child_is_an_argument_list_without_shell(self):
        with patch.object(tele.subprocess, "run", side_effect=OSError("stop")) as run:
            with self.assertRaisesRegex(RuntimeError, "无法启动相机 Python"):
                tele.take_picture(tele.DEFAULT_ENDPOINT)
        args, kwargs = run.call_args
        command = args[0]
        self.assertEqual(command[:3], [sys.executable, "-I", str(tele.HELPER)])
        self.assertEqual(command[3:6], [str(self.scripts), "192.168.123.164", "60000"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["timeout"], tele.TIMEOUT_S)
        self.assertNotIn("DASHSCOPE_API_KEY", kwargs["env"])

    def test_failures_are_reported_and_nothing_is_saved(self):
        for mode, text in (("timeout", "未在时限内"), ("bad", "decode_jpeg"),
                           ("missing", "缺少依赖"), ("corrupt", "损坏或无法解码")):
            with self.subTest(mode), patch.dict(os.environ, {"FAKE_TELE_MODE": mode}):
                with self.assertRaisesRegex(RuntimeError, text):
                    tele.take_picture(tele.DEFAULT_ENDPOINT)
        self.assertFalse((self.base / "project").exists())

    def test_jpeg_verification_limits_and_missing_pillow(self):
        self.assertEqual(tele.verify_jpeg(self.frame), (64, 48))
        for bad in (b"", b"\x89PNG....", self.frame[:40],
                    b"\xff\xd8" + b"\0" * (tele.MAX_BYTES + 1)):
            with self.assertRaises(RuntimeError):
                tele.verify_jpeg(bad)
        with patch.object(tele, "MAX_SIDE", 32), self.assertRaisesRegex(RuntimeError, "size"):
            tele.verify_jpeg(self.frame)
        with patch.dict(sys.modules, {"PIL": None}), \
                self.assertRaisesRegex(RuntimeError, "缺少 Pillow"):
            tele.verify_jpeg(self.frame)

    def test_process_timeout_is_bounded(self):
        error = tele.subprocess.TimeoutExpired(["python"], tele.TIMEOUT_S)
        with patch.object(tele.subprocess, "run", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "超过 40 s"):
                tele.take_picture(tele.DEFAULT_ENDPOINT)

    def test_missing_workstation_files_are_explained_without_running(self):
        with patch.dict(os.environ, {tele.SCRIPTS_ENV: str(self.base / "nowhere")}), \
                patch.object(tele.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "camera_stream.py"):
                tele.take_picture(tele.DEFAULT_ENDPOINT)
            run.assert_not_called()

    def test_address_validation(self):
        self.assertEqual(tele.parse_endpoint(" robot-head.local:60000 "),
                         ("robot-head.local", 60000))
        for bad in ("192.168.123.164", "host:0", "host:70000", "a b:1", "-x:1", "h;rm:1"):
            with self.subTest(bad), self.assertRaises(ValueError):
                tele.parse_endpoint(bad)

    def test_defaults_and_linux_check_reads_files_only(self):
        with patch.dict(os.environ, {tele.PYTHON_ENV: "", tele.SCRIPTS_ENV: "",
                                     tele.ENDPOINT_ENV: ""}):
            python, scripts = tele.paths()
            self.assertTrue(str(python).endswith(
                os.path.join("anaconda3", "envs", "lerobot", "bin", "python")))
            self.assertTrue(str(scripts).endswith(
                os.path.join("czx", "agilex_lerobot", "scripts", "unitree")))
            self.assertEqual(tele.endpoint(), "192.168.123.164:60000")
        report = linux_check.Report()
        with patch.object(tele.subprocess, "run") as run, \
                patch("builtins.print"):
            linux_check.check_teleimager(report)
            run.assert_not_called()
        self.assertEqual(report.rows[-1][0], linux_check.OK)
        self.assertNotIn("camera_stream", sys.modules)
        with patch.dict(os.environ, {tele.SCRIPTS_ENV: str(self.base / "nowhere")}), \
                patch("builtins.print"):
            linux_check.check_teleimager(report)
        self.assertEqual(report.rows[-1][0], linux_check.HINT)
        self.assertFalse(report.failed())


class PanelStub(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.cloud_model = tk.StringVar(master=self, value=hume_controls.PLANNER_MODEL)
        self.model = tk.StringVar(master=self, value="qwen3.8-flash")

    def qwen_key(self):
        return "offline-key-never-sent"

    def qwen_vision_model(self):
        return self.model.get()


class FakeVision:
    model = "fake-vision"

    def __init__(self, key, model):
        self.calls = 0
        FakeVision.made.append(self)

    def inspect(self, image, req):
        self.calls += 1
        return json.dumps({"target_on_table": "present", "view_matches": True,
                           "clear_entire_table": False})


class PreviewTests(TeleCase):
    def setUp(self):
        super().setUp()
        try:
            self.tk = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk display: {exc}")
        self.tk.withdraw()
        self.addCleanup(self.cleanup_tk)
        self.panel = PanelStub(self.tk)
        FakeVision.made = []

    def cleanup_tk(self):
        for handle in self.tk.tk.call("after", "info"):
            self.tk.tk.call("after", "cancel", handle)
        self.tk.destroy()
        self.panel = self.tk = None
        gc.collect()

    def until(self, condition, timeout=20):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            self.tk.update()
            time.sleep(.02)
        self.tk.update()
        self.assertTrue(condition())

    def test_shot_is_labelled_preview_and_sent_only_on_click(self):
        from embodied_pipeline.ui.coral_preview import TeleImagerPreview
        with patch.object(table, "DashScopeVision", FakeVision):
            preview = TeleImagerPreview(self.panel)
            self.assertIs(preview.grab_job, preview.grab_job)
            self.assertEqual(preview.grab_job.__func__, TeleImagerPreview.grab)
            self.assertEqual(preview.address.get(), tele.DEFAULT_ENDPOINT)
            preview.address.set("127.0.0.1:60000")
            preview.capture()  # first shot is still running: ignored
            self.until(lambda: not preview.busy)
            # The opening shot used the default address; a new click uses the edited one.
            preview.snap.invoke()
            self.until(lambda: not preview.busy and preview.picture is not None)
            folder, meta, _ = preview.picture
            self.assertEqual(meta["host"], "127.0.0.1")
            self.assertIn("无帧号", preview.info.cget("text"))
            self.assertIn("仅供预览", preview.status.cget("text"))
            self.assertEqual(FakeVision.made, [])
            preview.analyze.invoke()
            self.until(lambda: not preview.busy)
            self.assertEqual([v.calls for v in FakeVision.made], [1])
            reading = files.read(folder / "vision.json")
            self.assertTrue(reading["preview_only"])
            self.assertEqual(reading["sha256"], meta["sha256"])
            preview.destroy()
        self.assertEqual([c["host"] for c in self.calls()], ["192.168.123.164", "127.0.0.1"])

    def test_capture_error_is_shown_and_nothing_is_sent(self):
        from embodied_pipeline.ui.coral_preview import TeleImagerPreview
        with patch.dict(os.environ, {"FAKE_TELE_MODE": "timeout"}), \
                patch.object(table, "DashScopeVision", FakeVision):
            preview = TeleImagerPreview(self.panel)
            self.until(lambda: not preview.busy)
            self.assertIn("未在时限内", preview.status.cget("text"))
            self.assertIsNone(preview.picture)
            self.assertTrue(preview.analyze.instate(["disabled"]))
            preview.inspect()
            self.assertEqual(FakeVision.made, [])
            preview.destroy()


class PlatformTests(unittest.TestCase):
    def test_entry_is_linux_only(self):
        with patch.object(tele.sys, "platform", "win32"):
            self.assertFalse(tele.on_platform())
        with patch.object(tele.sys, "platform", "linux"):
            self.assertTrue(tele.on_platform())

    def test_helper_parses_as_python_310(self):
        import ast
        for path in (tele.HELPER, Path(tele.__file__)):
            ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 10))


def forbidden(*args, **kwargs):
    raise AssertionError("offline layout test must not connect")


class LinuxLayoutTests(unittest.TestCase):
    """Real console with the Linux entry enabled: both shots sit on their own line."""

    def setUp(self):
        from embodied_pipeline.tests import test_g1_v4_handoff as handoff
        guards = [patch.object(tele, "on_platform", return_value=True)]
        guards += [patch(t, side_effect=forbidden) for t in (
            "socket.create_connection", "socket.socket.connect", "urllib.request.urlopen")]
        for guard in guards:
            guard.start()
            self.addCleanup(guard.stop)
        self.case = handoff.Handoff("run")
        self.case.run = lambda: None
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(gc.collect)

    def test_shots_wrap_to_their_own_line_and_stay_visible_at_1000px(self):
        app, root = self.case.app, self.case.tk
        panel = app.hume_panel
        self.assertIsNotNone(panel.teleimager_button)
        self.assertIs(panel.teleimager_button.master, panel.coral_button.master)
        self.assertIsNot(panel.coral_button.master, panel.mode_box.master)
        root.deiconify()
        root.geometry("1000x760")
        app.tabs.select(panel)
        root.update()
        line = panel.coral_button.master
        button = panel.teleimager_button
        self.assertLessEqual(button.winfo_x() + button.winfo_reqwidth(), line.winfo_width())
        self.assertGreater(line.winfo_y(), panel.mode_box.master.winfo_y())


if __name__ == "__main__":
    unittest.main()
