"""Field task-box tests using the recorded map and an in-memory robot bridge."""
from unittest import skipUnless
from unittest.mock import patch

from embodied_pipeline.tests import test_hume_field_offline as field
from embodied_pipeline.ui import cable_area_619 as area, v4_field_bridge as bridge

setUpModule = field.setUpModule
tearDownModule = field.tearDownModule


@skipUnless(field.EXTERNAL, field.SKIP)
class CableTaskTests(field.HumeConsole):
    def setUp(self):
        super().setUp()
        self.bridge.status["livebev"] = {"frame": area.space.FRAME, "state": "ready",
                                         "valid_for_s": 2, "pose": [-6.47, -.18, 0]}
        self.bridge.feed(self.bridge.status)
        self.until(lambda: self.panel.live_state == "ready")

    def prompt(self, text):
        self.app.instruction.delete("1.0", "end")
        self.app.instruction.insert("1.0", text)

    def test_connection_changed_during_planning_reports_cause_without_send(self):
        bind = self.panel.bind_v4

        def bind_after_reconnect(*args):
            self.panel.ctl.connection_id = "replacement-test-connection"
            return bind(*args)

        with patch.object(self.panel, "bind_v4", side_effect=bind_after_reconnect):
            self.prompt("Navigate to the wood plank (ID 328).")
            self.app.cable_button.invoke()
            self.until(lambda: "原连接的直发授权已失效" in self.app.dialogue.history.get("1.0", "end"))
        self.assertIn("当前节点未发送", self.app.dialogue.history.get("1.0", "end"))
        self.assertEqual(self.bridge.navigates(), [])

    def test_short_pose_gap_before_send_waits_for_fresh_pose(self):
        original = self.panel.dispatch_v4
        withheld = []
        def dispatch():
            if not withheld:
                self.panel.live_until = 0
                original()
                self.assertFalse(self.bridge.navigates())
                withheld.append(True)
                self.bridge.feed(self.bridge.status)
            else:
                original()
        with patch.object(self.panel, "dispatch_v4", side_effect=dispatch):
            self.prompt("Navigate to the wood plank (ID 328).")
            self.app.cable_button.invoke()
            self.sent(1)
        self.assertTrue(withheld)
        self.assertEqual(len(self.bridge.navigates()), 1)

    def test_known_target_and_outside_refusal(self):
        self.prompt("Navigate to the pillow.")
        self.app.run_prompt(cable=True)
        self.assertEqual([r["id"] for r in self.app.pending_choice["question"].rows], [176, 180, 181])
        self.app.cancel_choice()
        self.prompt("Navigate to the chair (ID 166).")
        with self.assertRaisesRegex(ValueError, "网线区外"):
            self.app.run_prompt(cable=True)
        self.assertFalse(self.bridge.navigates())
        self.prompt("Navigate to the wood plank (ID 328).")
        with patch("tkinter.messagebox.askyesno", side_effect=AssertionError("unexpected approval")):
            self.app.cable_button.invoke()
            packet = self.sent(1)
        self.assertTrue(area.contains(packet["goal"]["g_x"], packet["goal"]["g_y"], .35))
        self.assertEqual(self.panel.v4["target"], 328)

    def test_reply_completes_task_then_failed_next_task_in_same_conversation(self):
        dialog = self.app.dialogue
        text = "Navigate to the pillow."
        self.prompt(text)
        self.app.cable_button.invoke()
        self.assertIsNotNone(self.app.pending_choice)
        self.prompt("85")
        self.app.submit_button.invoke()
        self.assertIsNotNone(self.app.pending_choice)
        self.assertEqual(self.bridge.navigates(), [])
        self.prompt("第二个")
        self.app.submit_button.invoke()
        packet = self.sent(1)
        self.assertEqual(self.panel.v4["target"], 180)
        self.assertEqual(self.app.last_route["original_instruction"], text)
        self.assertEqual(self.app.last_route["bindings"][0]["basis"], "operator_clarification")
        self.answer(packet, "goal_accepted")
        self.result(packet, 4, True, "arrived")
        pending = bridge.channel(self.panel.v4["folder"], self.panel.v4["command"]) / "awaiting_observation.json"
        self.until(pending.exists)
        self.assertNotIn("success", dialog.history.get("1.0", "end"))
        self.observe(180)
        self.until(lambda: "success ·" in dialog.history.get("1.0", "end"))
        self.assertEqual(self.app.instruction.get("1.0", "end-1c"), "")
        self.prompt("Navigate to the wood plank (ID 328).")
        self.app.cable_button.invoke()
        second = self.sent(2)
        self.answer(second, "goal_rejected", {"ros_goal_accepted": False})
        self.until(lambda: "fail ·" in dialog.history.get("1.0", "end"))
        self.assertEqual(dialog.history.get("1.0", "end").count("success ·"), 1)

    def test_model_only_sees_region_then_two_one_shot_goals(self):
        self.prompt("Find the white bowl.")
        self.fake.answers = [328, 174]
        self.hume.backend.set(field.QWEN)
        self.api.key.set(field.FAKE_KEY)
        with patch("tkinter.messagebox.askyesno", return_value=True) as dialogs:
            self.app.cable_button.invoke()
            for i, target in enumerate((328, 174), 1):
                packet = self.sent(i)
                self.assertTrue(area.contains(packet["goal"]["g_x"], packet["goal"]["g_y"], .35))
                node = self.panel.v4
                self.assertEqual(node["target"], target)
                self.answer(packet, "goal_accepted")
                self.result(packet, 4, True, "arrived")
                pending = bridge.channel(node["folder"], node["command"]) / "awaiting_observation.json"
                self.until(pending.exists)
                self.observe(target)
                self.surface("surface_complete_no_white_bowl" if i == 1 else "white_bowl_on_this_surface")
            _, report = self.summary()
        self.assertEqual([call.args[0] for call in dialogs.call_args_list], ["HUME/V5 付费提案"])
        offered = {a["anchor_id"] for a in report["anchors_offered"]}
        self.assertTrue({174, 328} <= offered)
        self.assertTrue({5, 85, 98, 130, 148, 166, 179, 351}.isdisjoint(offered))
        self.assertEqual(report["supporting_surface"]["anchor_id"], 174)
        history = self.app.dialogue.history.get("1.0", "end")
        self.assertEqual(history.count("success ·"), 1)
        self.assertIn("174", history)
        self.assertEqual(len(self.bridge.navigates()), 2)

    def test_expired_pose_blocks_direct_task(self):
        self.panel.live_until = 0
        self.prompt("Navigate to the wood plank (ID 328).")
        with self.assertRaisesRegex(ValueError, "位姿"):
            self.app.run_prompt(cable=True)
        self.assertEqual(self.bridge.navigates(), [])

    def test_outside_model_answer_never_reaches_navigation(self):
        self.prompt("Find the white bowl.")
        self.fake.answers = [85]
        self.hume.backend.set(field.QWEN)
        self.api.key.set(field.FAKE_KEY)
        self.app.cable_button.invoke()
        _, report = self.summary()
        self.assertNotEqual(report["status"], "completed")
        self.assertNotIn(85, {a["anchor_id"] for a in report["anchors_offered"]})
        self.assertEqual(self.bridge.navigates(), [])

    def test_old_calibrated_table_stations_do_not_start_search(self):
        from embodied_pipeline.tests.test_table_inspection import Site, FixtureVision
        from embodied_pipeline.ui.table_inspection import Inspection
        site = Site(["partial", "present"])
        self.hume.inspection_factory = lambda: Inspection(site, FixtureVision(), synthetic=True)
        self.hume.inspection_mode.set("自动桌面检查")
        self.hume.backend.set(field.QWEN)
        self.api.key.set(field.FAKE_KEY)
        self.fake.answers = [130]
        self.prompt(field.PROMPT)
        with self.assertRaisesRegex(ValueError, "网线区内没有"):
            self.app.run_prompt(cable=True)
        self.assertEqual(self.bridge.navigates(), [])
        self.assertEqual(self.fake.bodies, [])

    def test_crop_edges_and_alternate_stations(self):
        self.assertEqual(area.BOUNDS, (-10.15, -3.96, -2.76, 3.74))
        for x, y in ((-10.10, 0), (-4.00, 0), (-6, -2.60), (-6, 3.60)):
            self.assertTrue(area.contains(x, y))
            self.assertFalse(area.contains(x, y, area.space.FOOTPRINT_RADIUS_M))
        scene = self.app.scene
        grid = area.checked_grid(scene)
        node = next(n for n in scene["nodes"] if n["id"] == 174)
        poses = [p for p in area.space.ring_candidates(node, .45)
                 if area.contains(p["x"], p["y"], .35) and area.space.point_check(grid, p)["free"]]
        def station(p):
            return {"expected_pose_xy_yaw": [p["x"], p["y"], p["yaw"]]}
        inside = station(poses[-1])
        outside = {"expected_pose_xy_yaw": [-5.2, -4.4, 0]}
        candidates = {**station(poses[0]), "alternate_stations": [outside, inside]}
        self.assertEqual(area.calibrated_station(candidates, node, grid)["alternate_stations"], [inside])
        with self.assertRaisesRegex(ValueError, "网线区"):
            area.calibrated_station(outside, node, grid)
