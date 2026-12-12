"""CORAL camera adapter against a real loopback ZMQ REP server (127.0.0.1 only).

The fake server speaks the get_frame_meta four-part reply of the CORAL camera
service (rgb jpeg, ir, depth placeholder, json meta). No robot, controller, camera
service or online model is used; the vision model is a local fake.
"""
import gc
import io
import json
import os
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import zmq
from PIL import Image

from embodied_pipeline.ui import coral_observe, coral_preview, field_backend as files
from embodied_pipeline.ui import hume_controls, table_inspection as table

GUARDS = []


def forbidden(*args, **kwargs):
    raise AssertionError("Offline tests prohibit online requests")


def setUpModule():
    for target in ("urllib.request.urlopen", "socket.create_connection",
                   "embodied_pipeline.skill_gap_agent.transport.send_request"):
        guard = patch(target, side_effect=forbidden)
        guard.start()
        GUARDS.append(guard)


def tearDownModule():
    for guard in GUARDS:
        guard.stop()


def jpeg(size=(640, 480)):
    out = io.BytesIO()
    Image.new("RGB", size, (200, 200, 200)).save(out, "JPEG")
    return out.getvalue()


JPEG = jpeg()


def frame(frame_id, ts=None, *, session="s1", serial="401622073123", age=0.02,
          image=JPEG, size=(640, 480), **extra):
    meta = dict(schema_version=1, session=session, serial=serial, frame_id=frame_id,
                device_timestamp_ms=1000.0 + 33 * frame_id if ts is None else ts,
                producer_age_s=age, image_size=list(size),
                timestamp_semantics="host pipeline receipt; not hardware exposure synchronization")
    meta.update(extra)
    return [image, b"ir", b"", json.dumps(meta).encode()]


def error(message):
    return [b"", b"", b"", json.dumps({"error": message}).encode()]


class FakeCoral:
    """Loopback REP server; replies follow ``script`` and repeat its last entry."""
    def __init__(self, script):
        self.script, self.requests = list(script), []
        self.context = zmq.Context()
        self.sock = self.context.socket(zmq.REP)
        self.sock.setsockopt(zmq.LINGER, 0)
        port = self.sock.bind_to_random_port("tcp://127.0.0.1")
        self.address = f"tcp://127.0.0.1:{port}"
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            if not self.sock.poll(20):
                continue
            self.requests.append(self.sock.recv())
            reply = self.script.pop(0) if len(self.script) > 1 else self.script[0]
            self.sock.send_multipart(reply)

    def close(self):
        self.stop.set()
        self.thread.join(2)
        self.sock.close(0)
        self.context.term()


class CoralCase(unittest.TestCase):
    def setUp(self):
        # Earlier Tk fixtures may leave cycles; collect them on the main thread before
        # a loopback server thread allocates and could run their finalizers.
        gc.collect()

    def serve(self, *script):
        server = FakeCoral(script)
        self.addCleanup(server.close)
        return server


class CaptureFrameTests(CoralCase):
    def test_baseline_then_newer_frame_from_the_same_session(self):
        server = self.serve(frame(10), frame(11))
        meta, image = coral_observe.capture_frame(server.address, timeout=3)
        self.assertEqual((meta["baseline_frame_id"], meta["frame_id"]), (10, 11))
        self.assertEqual(meta["baseline_timestamp_ms"], 1330.0)
        self.assertEqual(image, JPEG)
        self.assertEqual(len(meta["sha256"]), 64)
        self.assertEqual(set(server.requests), {b"get_frame_meta"})

    def test_stale_and_aged_replies_are_skipped(self):
        server = self.serve(error("No fresh camera frame"), frame(3, age=0.6), frame(4), frame(5))
        meta, _ = coral_observe.capture_frame(server.address, timeout=3)
        self.assertEqual((meta["baseline_frame_id"], meta["frame_id"]), (4, 5))

    def test_repeated_frame_times_out_with_reason(self):
        server = self.serve(frame(7))
        start = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, "重复帧"):
            coral_observe.capture_frame(server.address, timeout=0.8)
        self.assertLess(time.monotonic() - start, 2.5)

    def test_only_stale_frames_time_out(self):
        server = self.serve(error("No fresh camera frame"))
        with self.assertRaisesRegex(TimeoutError, "没有新鲜帧"):
            coral_observe.capture_frame(server.address, timeout=0.6)

    def test_no_server_is_a_bounded_timeout(self):
        probe = zmq.Context.instance().socket(zmq.REP)
        port = probe.bind_to_random_port("tcp://127.0.0.1")
        probe.close(0)  # Nothing listens there any more.
        start = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, "未收到相机回复"):
            coral_observe.capture_frame(f"tcp://127.0.0.1:{port}", timeout=0.6)
        self.assertLess(time.monotonic() - start, 2.0)

    def test_protocol_and_consistency_errors_are_refused(self):
        nan_age = frame(1)
        nan_age[3] = nan_age[3].replace(b'"producer_age_s": 0.02', b'"producer_age_s": NaN')
        cases = {
            "Restart camera": [error("Restart camera server with --enable-depth")],
            "会话发生变化": [frame(1), frame(2, session="s2")],
            "帧号回退": [frame(5), frame(4)],
            "时间戳没有递增": [frame(5), frame(6, ts=1000.0)],
            "640×480": [frame(5, image=jpeg((320, 240)), size=(320, 240)),
                        frame(6, image=jpeg((320, 240)), size=(320, 240))],
            "完整的 JPEG": [frame(5, image=JPEG[:-2])],
            "帧号无效": [frame(True)],
            "时间字段无效": [nan_age],
            "会话或设备序列号": [frame(1, session="")],
            "四段": [[b"only", b"two"]],
        }
        for message, script in cases.items():
            with self.subTest(message):
                server = self.serve(*script)
                with self.assertRaisesRegex(ValueError, message):
                    coral_observe.capture_frame(server.address, timeout=2)

    def test_address_must_be_tcp(self):
        with self.assertRaisesRegex(ValueError, "tcp://"):
            coral_observe.capture_frame("ipc:///tmp/x", timeout=0.2)


STATION = {"anchor_id": 179, "scene_sha256": "a" * 64, "robot_id": "g1", "map_version": "619_v1",
           "viewpoint_id": "vp-179-a", "view_description": "The marble table in front.",
           "expected_pose_xy_yaw": [0.0, 0.0, 0.0], "pose_tolerance_xy_yaw": [0.1, 0.1, 0.2]}


def request(capture_request_id="c1"):
    return dict(STATION, session_id="field_hume_x", hypothesis_id="hypothesis-01",
                command_id="cmd-1", request_id="req-1", capture_request_id=capture_request_id)


class FakeVision:
    model = "fake-vision"

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def inspect(self, image, req):
        self.calls += 1
        return json.dumps(self.answer)


class SiteTests(CoralCase):
    def test_receipt_binds_request_and_rejects_replayed_frames(self):
        server = self.serve(frame(10), frame(11))
        site = coral_observe.CoralSite(server.address, None)
        receipt, image = site.capture(request(), timeout=3)
        for key in (*table.BOUND, "capture_request_id"):
            self.assertEqual(receipt[key], request()[key])
        self.assertEqual(receipt["freshness_evidence_level"], "coral_advancing_frame")
        self.assertEqual(receipt["resource_id"], "coral:401622073123:s1:11")
        self.assertNotIn("final_pose_xy_yaw", receipt)  # No station or pose invented.
        self.assertNotIn("provider_frame_proof", receipt)
        server.script = [frame(5), frame(6)]  # Same session, older frames.
        with self.assertRaisesRegex(ValueError, "历史帧"):
            site.capture(request("c2"), timeout=3)

    def test_timeout_is_a_plain_capture_failure(self):
        server = self.serve(frame(7))
        site = coral_observe.CoralSite(server.address, None)
        with self.assertRaises(ValueError) as caught:
            site.capture(request(), timeout=0.5)
        self.assertNotIsInstance(caught.exception, table.StopUnconfirmed)

    def test_station_lookup_reads_the_configured_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "stations.json"
            path.write_text(json.dumps([STATION]), encoding="utf-8")
            with patch.dict(os.environ, {"V5_TABLE_STATIONS": str(path)}):
                lookup = table.load_station_lookup()
            self.assertEqual(lookup("a" * 64, 179)["viewpoint_id"], "vp-179-a")
            with self.assertRaisesRegex(ValueError, "ID 130"):
                lookup("a" * 64, 130)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("V5_TABLE_STATIONS", None)
            with self.assertRaisesRegex(ValueError, "V5_TABLE_STATIONS"):
                table.load_station_lookup()


class V5PendingTests(CoralCase):
    """CORAL reaches V5 table inspection, is read, and stays uncertain."""

    def attempt(self, server, vision):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        inspection = table.Inspection(coral_observe.CoralSite(server.address, None), vision)
        settled = dict(request(), capture_trigger="arrived",
                       received_arrived_mono_s=time.monotonic(),
                       approved_pose_xy_yaw=[0.0, 0.0, 0.0])
        settled.pop("capture_request_id")
        pending = {k: settled[k] for k in table.BOUND}
        directory = Path(temp.name) / "inspection-01"
        directory.mkdir()
        return inspection.attempt(directory, pending, settled), directory

    def test_present_reading_is_opinion_only_and_hume_uncertain(self):
        server = self.serve(frame(20), frame(21))
        vision = FakeVision({"target_on_table": "present", "view_matches": True,
                             "clear_entire_table": False})
        result, directory = self.attempt(server, vision)
        self.assertEqual(vision.calls, 1)
        self.assertEqual(result["verdict"], "uncertain")
        self.assertEqual(result["hume_status"], "uncertain")
        self.assertNotIn("camera_arrival", result)  # Arrival is not attested by CORAL.
        self.assertFalse(result["allows_3d_object_binding"])
        self.assertEqual(result["unverified_image_reading"]["target_on_table"], "present")
        self.assertIn("仅供参考", result["reason"])
        self.assertEqual(result["evidence_refs"]["resource_id"], "coral:401622073123:s1:21")
        self.assertTrue((directory / "head.jpg").exists())
        self.assertEqual(files.read(directory / "verdict.json")["hume_status"], "uncertain")
        # The console shows the reading after the round stops.
        report = {"rounds": [{"hypothesis_id": "hypothesis-01", "anchor_label": "table",
                              "anchor_id": 179, "navigation": {"arrived_capture": result}}]}
        line, = hume_controls.image_readings(report)
        self.assertIn("看到了碗", line)
        self.assertIn("仅供参考", line)
        self.assertIn("HUME uncertain", line)

    def test_capture_failure_is_uncertain_without_vision_call(self):
        server = self.serve(frame(30))
        vision = FakeVision({})
        result, _ = self.attempt(server, vision)
        self.assertEqual(vision.calls, 0)
        self.assertEqual(result["hume_status"], "uncertain")
        self.assertIn("重复帧", result["reason"])
        report = {"rounds": [{"hypothesis_id": "hypothesis-01", "anchor_label": "table",
                              "anchor_id": 179, "navigation": {"arrived_capture": result}}]}
        self.assertIn("未得到判读", hume_controls.image_readings(report)[0])


class PanelStub(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.cloud_model = tk.StringVar(master=self, value=hume_controls.PLANNER_MODEL)
        self.model = tk.StringVar(master=self, value="qwen3.8-flash")

    def qwen_key(self):
        return "offline-key-never-sent"

    def qwen_vision_model(self):
        return self.model.get()


class PreviewTests(CoralCase):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = patch.object(files, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tk = tk.Tk()
        self.tk.withdraw()
        self.addCleanup(self.cleanup_tk)
        self.panel = PanelStub(self.tk)

    def cleanup_tk(self):
        # Runs after the server cleanups (LIFO): destroy and collect on Tk's thread.
        for handle in self.tk.tk.call("after", "info"):
            self.tk.tk.call("after", "cancel", handle)
        self.tk.destroy()
        self.panel = self.tk = None
        gc.collect()

    def until(self, condition, timeout=6):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            self.tk.update()
            time.sleep(.01)
        self.tk.update()
        self.assertTrue(condition())

    def test_single_shot_saves_and_sends_only_on_click(self):
        server = self.serve(frame(40), frame(41))
        made = []

        class Vision(FakeVision):
            def __init__(self, key, model):
                super().__init__({"target_on_table": "absent", "view_matches": True,
                                  "clear_entire_table": True})
                self.model = model
                made.append(self)

        with patch.dict(os.environ, {"V5_CORAL_ENDPOINT": server.address}), \
                patch.object(table, "DashScopeVision", Vision):
            preview = coral_preview.CoralPreview(self.panel)
            self.until(lambda: preview.picture is not None)
            folder, meta, _ = preview.picture
            self.assertEqual(meta["frame_id"], 41)
            self.assertTrue((folder / "color.jpg").exists())
            self.assertTrue(preview.analyze.instate(["!disabled"]))
            self.assertEqual(made, [])  # Nothing is sent until the operator clicks.
            preview.model.set("qwen3.7-plus")
            self.assertEqual(self.panel.cloud_model.get(), hume_controls.PLANNER_MODEL)
            self.assertEqual(self.panel.model.get(), "qwen3.8-flash")
            preview.analyze.invoke()
            self.until(lambda: not preview.busy)
            self.assertEqual([v.calls for v in made], [1])
            self.assertEqual(made[0].model, "qwen3.7-plus")
            self.assertIn("未看到碗", preview.status.cget("text"))
            self.assertTrue(preview.analyze.instate(["disabled"]))  # One call per picture.
            self.assertTrue(files.read(folder / "vision.json")["preview_only"])
            preview.destroy()

    def test_capture_error_is_shown_and_nothing_is_sent(self):
        server = self.serve(frame(1), frame(2, session="other"))
        with patch.dict(os.environ, {"V5_CORAL_ENDPOINT": server.address}), \
                patch.object(table, "DashScopeVision", side_effect=forbidden):
            preview = coral_preview.CoralPreview(self.panel)
            self.until(lambda: not preview.busy)
            self.assertIn("会话发生变化", preview.status.cget("text"))
            self.assertIsNone(preview.picture)
            self.assertTrue(preview.analyze.instate(["disabled"]))
            preview.inspect()  # No picture: no request.
            preview.destroy()


if __name__ == "__main__":
    unittest.main()
