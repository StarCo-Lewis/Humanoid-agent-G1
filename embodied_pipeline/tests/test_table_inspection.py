"""Offline 619 UI test. Simulated camera/settle, vision and Qwen; real HUME + V4."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from embodied_pipeline.tests import test_hume_field_offline as field
from embodied_pipeline.ui import table_inspection as table

POSES = {179: [-3.29793, -2.71668, 2.53073], 130: [-2.15003, -2.44645, -2.41089],
         351: [-3.55256, .50138, 1.87623]}


class Site:
    def __init__(self, pictures):
        self.pictures = iter(pictures)
        self.seq = 0

    def station(self, scene_hash, anchor):
        base = dict(robot_id="offline-g1", map_version="fixture-map-619", scene_sha256=scene_hash,
                    anchor_id=anchor, expected_pose_xy_yaw=POSES[anchor], pose_tolerance_xy_yaw=[.05]*3,
                    viewpoint_id=f"fixture-view-{anchor}", full_coverage_preverified=True,
                    view_description=f"fixture calibrated front view of table {anchor}")
        alternatives = ([[-3.3795066711679214, -3.3783190685286963, .5672320068981572],
                         [-2.555844323787732, -3.586420249938975, 1.832595714594046]]
                        if anchor == 130 else [])
        return dict(base, alternate_stations=[dict(base, viewpoint_id=f"fixture-{anchor}-{i}",
                    expected_pose_xy_yaw=pose, validation="navigation_validated",
                    view_description=f"synthetic observation point {i}") for i, pose in enumerate(alternatives)])

    def settled(self, req, *, timeout):
        return {**req, "independent_of_executor": True, "settled_confirmed": True,
                "final_pose_xy_yaw": req["expected_pose_xy_yaw"], "near_object_ids": [req["anchor_id"]],
                "region_id": field.runner.SINGLE_REGION}

    def capture(self, req, *, timeout):
        picture = next(self.pictures)
        self.seq += 1
        image = Image.new("RGB", (80, 60), "sienna")
        if picture in ("present", "blue_bowl"):
            ImageDraw.Draw(image).ellipse((24, 19, 56, 41), fill="blue" if picture == "blue_bowl" else "white")
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG")
        data = buffer.getvalue()
        return {**{k: req[k] for k in (*table.BOUND, "capture_request_id")},
                "call_id": f"fixture-observe-{self.seq}", "resource_id": f"fixture-image-{self.seq}",
                "sha256": hashlib.sha256(data).hexdigest(), "new_frame_available": True,
                "freshness_evidence_level": "provider_post_settled_verified",
                "provider_frame_proof": {"frame_seq": self.seq, "frame_seq_scope": "camera-boot-A",
                    "post_settled_verified": True, "captured_at": 1000 + self.seq,
                    "timestamp_source": "fixture-camera", "buffer_flushed": True},
                "table_correspondence_verified": True, "independent_of_executor": True,
                "final_pose_xy_yaw": req["expected_pose_xy_yaw"], "region_id": field.runner.SINGLE_REGION,
                "near_object_ids": [req["anchor_id"]],
                "coverage": "partial" if picture == "partial" else "full"}, data


class FixtureVision:
    def inspect(self, jpeg, request):
        white = min(Image.open(io.BytesIO(jpeg)).getpixel((40, 30))) > 230
        return json.dumps(dict(view_matches=True, clear_entire_table=True,
                               target_on_table="present" if white else "absent"))


@unittest.skipUnless(field.EXTERNAL, field.SKIP)
class ClientRoundtrip(field.HumeConsole):
    def test_online_vision_follows_planner_model_and_accepts_override(self):
        from embodied_pipeline.ui.hume_controls import CLOUD_VISION
        self.hume.vision_backend.set(CLOUD_VISION)
        self.hume.site_adapter.set("fixture_camera:create")
        self.hume.console.api.key.set("fixture")
        self.hume.model.set("qwen3.8-flash")
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}), patch("importlib.import_module"):
            self.assertEqual(self.hume.inspection_factory().vision.model, "qwen3.8-flash")
            self.hume.cloud_model.set("qwen3.7-plus")
            self.assertEqual(self.hume.inspection_factory().vision.model, "qwen3.7-plus")
        self.assertEqual(self.bridge.navigates(), [])

    def test_sidebar_auto_configuration_preflight_does_not_dispatch(self):
        self.hume.show_inspection_mode()
        self.assertEqual(self.hume.auto_box.winfo_manager(), "pack")
        self.assertFalse(self.hume.manual_box.winfo_manager())
        self.hume.site_adapter.set("")
        self.hume.vision_model.set("field-vlm")
        with patch.object(table, "HTTPConnection") as http:
            self.hume.check_config.invoke()
            self.until(lambda: "采图适配器" in self.hume.table_check_status.get())
            http.assert_not_called()
        self.assertEqual(self.bridge.navigates(), [])
        self.hume.inspection_mode.set("人工录入")
        self.hume.show_inspection_mode()
        self.assertFalse(self.hume.auto_box.winfo_manager())
        self.assertEqual(self.hume.manual_box.winfo_manager(), "pack")

    def setUp(self):
        super().setUp()
        self.hume.inspection_mode.set("自动桌面检查")
        if os.environ.get("TABLE_TEST_ORIGINAL_SOLVER"):
            self.hume.fast_downward.set(os.environ["V5_FAST_DOWNWARD"])

    def run_search(self, pictures, answers, *, route=None, site=None, trigger="arrived", terminal="arrived", prompt=None):
        site = site or Site(pictures)
        # Exercise production image serialization + response parsing without opening a socket.
        http = self.stack.enter_context(patch.object(table, "HTTPConnection"))
        def request(method, path, body, headers):
            self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
            content = json.loads(body)["messages"][0]["content"]
            url = content[1]["image_url"]["url"]
            self.assertTrue(url.startswith("data:image/jpeg;base64,"))
            jpeg = base64.b64decode(url.split(",", 1)[1])
            answer = FixtureVision().inspect(jpeg, {})
            if "bowl of any color" in content[0]["text"]:
                red, green, blue = Image.open(io.BytesIO(jpeg)).getpixel((40, 30))
                if blue > 200 and max(red, green) < 60:
                    answer = json.dumps(dict(view_matches=True, clear_entire_table=True, target_on_table="present"))
            response = http.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
        http.return_value.request.side_effect = request
        self.hume.inspection_factory = lambda: table.Inspection(
            site, table.LocalVision("fixture-vision", 8000), synthetic=True, trigger=trigger)
        prompt = prompt or "请导航到候选桌面附近，逐张检查白碗在哪张桌上。看到白碗后，报告它所在的桌面。"
        self.start(answers=answers, prompt=prompt)
        route = answers if route is None else route
        for index, target in enumerate(route):
            command = self.next_node()
            self.assertEqual(self.panel.v4["target"], target)
            self.assertEqual(len(self.bridge.navigates()), index)
            self.approve()
            packet = self.sent(index + 1)
            self.assertEqual(packet["source_action_id"], command["command_id"])
            if self.panel.v4.get("observation_point"):
                expected = self.panel.v4["observation_point"]["expected_pose_xy_yaw"]
                self.assertEqual([packet["goal"][k] for k in ("g_x", "g_y", "g_yaw")], expected)
            if terminal == "rejected":
                self.answer(packet, "goal_rejected", {"ros_goal_accepted": False})
            else:
                self.answer(packet, "goal_accepted")
                if terminal == "arrived":
                    self.result(packet, 4, True, "arrived")
                    self.result(packet, 4, True, "arrived")  # duplicate notification
                else:
                    self.result(packet, 6, False, "planning_failed")
        out, report = self.summary()
        packets = self.bridge.navigates()
        self.assertEqual(len(packets), len(route))
        self.assertEqual(len({p["request_id"] for p in packets}), len(route))
        for target in set(route):
            xy = [(p["goal"]["g_x"], p["goal"]["g_y"]) for p, t in zip(packets, route) if t == target]
            self.assertEqual(len(set(xy)), len(xy))
        self.assertIsNone(report["binding"])
        self.assertFalse(list(out.rglob("verified_delta.json")))
        if os.environ.get("TABLE_TEST_ORIGINAL_SOLVER"):
            self.assertEqual(report["policy"]["solver"], "WslFastDownwardSolver")
        if os.environ.get("TABLE_TEST_EVIDENCE"):
            dest = Path(os.environ["TABLE_TEST_EVIDENCE"]) / self._testMethodName
            shutil.copytree(out, dest)
            (dest / "offline_provenance.json").write_text(json.dumps({
                "online_requests": 0, "robot_requests": 0, "model_proposals": "scripted",
                "camera": "generated JPEGs", "vision": "pixel-based fixture over mocked local HTTP",
                "navigation": "in-memory TCP bridge", "settle": "independent simulated provider",
                "solver": report["policy"]["solver"]}, indent=2))
            for record in out.rglob("v4_round.json"):
                folder = Path(field.files.read(record)["v4_folder"])
                node_root = folder / "v4/nodes"
                for source in node_root.glob("*/*.json"):
                    if source.name in {"sent.json", "terminal.json", "settled.json", "verdict.json",
                                      "observation.json", "approval.json"}:
                        target = dest / record.parent.relative_to(out) / "navigation" / source.relative_to(node_root)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(source, target)
            (dest / "offline_navigation.json").write_text(json.dumps(self.bridge.navigates(), indent=2))
        return report

    def test_empty_partial_new_frame_found(self):
        report = self.run_search(["empty", "partial", "present"], [179, 130], route=[179, 130, 130])
        self.assertEqual(report["status"], "completed", report["stop"])
        self.assertEqual([r["inspection_verdicts"] for r in report["rounds"]],
                         [["absent"], ["uncertain", "present"]])
        self.assertEqual(report["inspection_attempts"], 3)
        self.assertEqual(report["refuted_tables"], [179])
        self.assertEqual(report["supporting_surface"]["anchor_id"], 130)
        self.assertIn("is verified to be false", self.fake.bodies[1]["messages"][-1]["content"])

    def test_generic_bowl_inspection_accepts_blue_fixture(self):
        answer = field.completion(179).replace('"(White bowl1)", ', '').replace("white bowl guess", "bowl guess")
        report = self.run_search(["blue_bowl"], [answer], route=[179], prompt="请看看哪张桌上有碗")
        self.assertEqual((report["target"], report["status"]), ("bowl", "completed"))
        self.assertEqual(report["rounds"][0]["inspection_verdicts"], ["present"])

    def test_three_different_positions_no_fourth(self):
        report = self.run_search(["partial", "partial", "partial", "present"], [130, 179],
                                 route=[130, 130, 130, 179])
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["rounds"][0]["inspection_verdicts"], ["uncertain"]*3)
        self.assertEqual(report["unresolved_tables"], [130])

    def test_yaw_only_does_not_count_as_a_new_viewpoint(self):
        initial = Site([]).station("scene", 130)
        x, y, yaw = initial["expected_pose_xy_yaw"]
        alt = dict(initial["alternate_stations"][0], expected_pose_xy_yaw=[x, y, yaw+1])
        initial["alternate_stations"] = [alt]
        self.assertIsNone(table.next_station(initial, [initial]))

    def test_mismatched_settle_stops_before_capture(self):
        site = Site([])
        receive = site.settled
        with patch.object(site, "settled", side_effect=lambda req, **kw:
                          dict(receive(req, **kw), request_id="another-trip")):
            report = self.run_search([], [179], site=site, trigger="settled")
        self.assertEqual(report["stop"]["stage"], "anchor_navigation")
        self.assertEqual(report["inspection_attempts"], 0)
        self.assertIsNone(report["supporting_surface"])

    def test_arrived_requests_one_image_without_settled_service(self):
        site = Site(["empty"])
        # Legacy camera can return a correlated JPEG but cannot prove frame freshness.
        capture = site.capture
        def legacy(req, *, timeout):
            self.assertEqual(req["capture_trigger"], "arrived")
            self.assertIsNone(req["physical_stop_confirmed"])
            self.assertGreaterEqual(req["requested_mono_s"], req["received_arrived_mono_s"])
            meta, jpeg = capture(req, timeout=timeout)
            return meta | {"freshness_evidence_level": "host_order_and_dedup_only"}, jpeg
        with patch.object(site, "capture", side_effect=legacy), patch.object(site, "settled",
                side_effect=AssertionError("must not call settle")):
            report = self.run_search([], [179, "[]"], route=[179], site=site)
        self.assertEqual(site.seq, 1)
        self.assertEqual(report["search_outcome"], "unresolved")
        self.assertEqual(report["refuted_tables"], [])
        self.assertEqual(report["rounds"][0]["conclusion"], "uncertain")

    def test_failed_navigation_no_capture(self):
        report = self.run_search([], [179], terminal="failed")
        self.assertEqual(report["inspection_attempts"], 0)
        self.assertEqual(report["status"], "stopped")

    def test_rejected_navigation_no_capture(self):
        report = self.run_search([], [179], terminal="rejected")
        self.assertEqual(report["inspection_attempts"], 0)
        self.assertEqual(report["status"], "stopped")

    def test_budget_exhausted_keeps_unknown(self):
        report = self.run_search(["empty", "empty", "partial", "partial", "partial"],
                                 [351, 179, 130], route=[351, 179, 130, 130, 130])
        self.assertEqual(report["inspection_attempts"], 5)
        self.assertEqual(report["inspection_budget"], 5)
        self.assertEqual(report["stop"], "search_budget_exhausted")
        self.assertEqual(report["search_outcome"], "unresolved")
        self.assertEqual(report["refuted_tables"], [351, 179])
        self.assertEqual(report["unresolved_tables"], [130])
        self.assertIsNone(report["supporting_surface"])


class EvidenceRules(unittest.TestCase):
    def test_cloud_vision_uses_beijing_endpoint_and_shared_image_prompt(self):
        answer = '{"view_matches":true,"clear_entire_table":true,"target_on_table":"absent"}'
        raw = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
        with patch("embodied_pipeline.skill_gap_agent.transport.send_request",
                   return_value=(200, {}, raw, 0, None)) as send:
            result = table.DashScopeVision("fixture", "qwen3.7-plus").inspect(
                b"synthetic", {"target_object": {"color": "pink"}, "view_description": "desk A"})
            self.assertEqual(result, answer)
            url, body, key, _ = send.call_args.args
            self.assertEqual(url, "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions")
            self.assertEqual((key, body["model"]), ("fixture", "qwen3.7-plus"))
            parts = body["messages"][0]["content"]
            self.assertIn("pink bowl", parts[0]["text"])
            self.assertIn("desk A", parts[0]["text"])
            self.assertEqual(parts[1]["image_url"]["url"], "data:image/jpeg;base64,c3ludGhldGlj")
            send.return_value = (401, {}, b"private body", 0, None)
            with self.assertRaisesRegex(ValueError, "HTTP 401"):
                table.DashScopeVision("fixture", "qwen3.7-plus").inspect(b"synthetic", {"view_description": "desk A"})

    def test_cloud_does_not_require_local_model_or_port(self):
        with self.assertRaisesRegex(ValueError, "北京地域 Qwen 密钥") as caught:
            table.configured("site_module:factory", "", "unused", cloud_key="")
        self.assertNotIn("请输入 1 到", str(caught.exception))
        with patch("importlib.import_module") as importer:
            inspection = table.configured("site_module:factory", "qwen3.7-plus", "unused", cloud_key="fixture")
            importer.assert_called_once_with("site_module")
            self.assertIsInstance(inspection.vision, table.DashScopeVision)

    def test_cloud_verdict_returned_to_hume_only_for_fresh_frames(self):
        req = dict(session_id="s", hypothesis_id="h", command_id="c", request_id="r", anchor_id=179,
                   robot_id="robot", map_version="m", viewpoint_id="v", received_settled_mono_s=0,
                   full_coverage_preverified=True, view_description="marked table", expected_pose_xy_yaw=POSES[179])
        answer = json.dumps(dict(target_on_table="present", view_matches=True, clear_entire_table=True))
        raw = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
        site = Site(["present", "present"])
        inspection = table.Inspection(site, table.DashScopeVision("fixture", "qwen3.7-plus"), synthetic=True)
        with patch("embodied_pipeline.skill_gap_agent.transport.send_request",
                   return_value=(200, {}, raw, 0, None)) as send, tempfile.TemporaryDirectory() as folder:
            first_dir, second_dir = Path(folder)/"first", Path(folder)/"second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = inspection.attempt(first_dir, req, req)
            self.assertEqual(first["hume_status"], "success", first["reason"])
            site.seq = 0
            second = inspection.attempt(second_dir, req, req, first["frame"])
            self.assertEqual(second["hume_status"], "uncertain")
            send.assert_called_once()

    def test_diagnose_missing_adapter_model_and_port_individually(self):
        with self.assertRaisesRegex(ValueError, "采图适配器") as caught:
            table.configured("", "loaded", 8000)
        self.assertNotIn("请填本机", str(caught.exception))
        with self.assertRaisesRegex(ValueError, "视觉模型"):
            table.configured("installed:factory", "", 8000)
        with self.assertRaisesRegex(ValueError, "端口"):
            table.configured("installed:factory", "loaded", 65536)

    def test_check_model_only_reads_loopback_catalog(self):
        with patch.object(table, "HTTPConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"data":[{"id":"local-vlm"}]}'
            table.LocalVision("local-vlm", 8100).check_model()
            connect.assert_called_once_with("127.0.0.1", 8100, timeout=3)
            conn.request.assert_called_once_with("GET", "/v1/models")
            with self.assertRaisesRegex(ValueError, "没有列出"):
                table.LocalVision("missing", 8100).check_model()

    def test_invalid_evidence_never_confirms_or_refutes(self):
        req = dict(session_id="s", hypothesis_id="h", command_id="c", request_id="r", anchor_id=179,
                   robot_id="robot", map_version="m", viewpoint_id="v", received_settled_mono_s=0,
                   full_coverage_preverified=True, expected_pose_xy_yaw=POSES[179])
        for override in ({"freshness_evidence_level": "host_order_and_dedup_only"},
                         {"request_id": "other"}, {"map_version": "other"}, {"sha256": "wrong"},
                         {"table_correspondence_verified": False}):
            with self.subTest(override=override), tempfile.TemporaryDirectory() as tmp:
                site = Site(["present"])
                capture = site.capture
                def changed(req, *, timeout):
                    metadata, jpeg = capture(req, timeout=timeout)
                    return metadata | override, jpeg
                with patch.object(site, "capture", changed):
                    res = table.Inspection(site, FixtureVision(), synthetic=True).attempt(Path(tmp), req, req)
                self.assertEqual(res["verdict"], "uncertain")

    def test_repeated_frame_cannot_resolve_uncertain(self):
        site = Site(["partial", "present"])
        inspection = table.Inspection(site, FixtureVision(), synthetic=True)
        req = dict(session_id="s", hypothesis_id="h", command_id="c", request_id="r", anchor_id=179,
                   robot_id="robot", map_version="m", viewpoint_id="v", received_settled_mono_s=0,
                   full_coverage_preverified=True, expected_pose_xy_yaw=POSES[179])
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = inspection.attempt(Path(a), req, req)
            site.seq = 0
            second = inspection.attempt(Path(b), req, req, first["frame"])
            self.assertEqual([first["verdict"], second["verdict"]], ["uncertain", "uncertain"])
