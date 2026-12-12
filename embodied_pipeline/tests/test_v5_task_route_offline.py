"""Field-console V5 task routing: known targets (with/without ID), white-bowl search.

Unit tests run on the real D3619 scene. Entry tests drive the real Tk console's
"运行任务" button with a fake TCP bridge socket. A synthetic copy of the D3619 scene
adds one white bowl (ID 1000) on table 179; it is clearly test data, never field
evidence. No network, robot, WSL or model call.
"""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from embodied_pipeline.room_recursive import segment_planner_v3 as planner
from embodied_pipeline.execution import g1_619_call as g1
from embodied_pipeline.execution.navigation_free_space import free_approach, scene_grid
from embodied_pipeline.ui import field_backend as files, hume_field_session as hume
from embodied_pipeline.ui import v4_field_runner as runner, v5_task_route as route
from embodied_pipeline.tests import test_g1_619_panel as base
from embodied_pipeline.tests import test_g1_v4_handoff as handoff
from embodied_pipeline.tests import test_hume_field_offline as hume_tests

BOWL = 1000
TASK = hume.TASK_SENTENCE


def setUpModule():
    base.setUpModule()


def tearDownModule():
    base.tearDownModule()


def bowl_scene(parent, count=1):
    """Synthetic copy of D3619 with ``count`` white bowls on table 179 (test data)."""
    folder = Path(parent) / "scene"
    shutil.copytree(files.DEFAULT_SCENE, folder,
                    ignore=shutil.ignore_patterns("llm_response_audit", "upstream_export"))
    nodes = json.loads((folder / "scene_graph.json").read_text(encoding="utf-8"))
    edges = json.loads((folder / "scene_graph_edges.json").read_text(encoding="utf-8"))
    table = next(n for n in nodes if n["id"] == 179)
    top = table["bbox_center"][2] + table["bbox_extent"][2] / 2
    for offset in range(count):
        bowl = copy.deepcopy(table)
        bowl.update(id=BOWL + offset, object_tag="white bowl", possible_tags=["white bowl"],
                    caption="Synthetic test bowl.", bbox_extent=[0.15, 0.15, 0.08],
                    bbox_center=[table["bbox_center"][0] + 0.2 * offset,
                                 table["bbox_center"][1], top + 0.04])
        nodes.append(bowl)
        edges.append({"source": BOWL + offset, "target": 179, "relation": "a on b"})
    (folder / "scene_graph.json").write_text(json.dumps(nodes), encoding="utf-8")
    (folder / "scene_graph_edges.json").write_text(json.dumps(edges), encoding="utf-8")
    return folder


@unittest.skipIf(files.DEFAULT_SCENE == files.SAMPLE_SCENE, "Requires the site-only 619 scene")
class RouteUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = files.load_scene(files.DEFAULT_SCENE)

    def ids(self, text, scene=None):
        result = route.classify(text, scene or self.scene)
        self.assertEqual(result["route"], route.KNOWN)
        self.assertEqual(result["original_instruction"], text)
        return [b["object_id"] for b in result["bindings"]]

    def test_known_targets_with_and_without_id_keep_order_and_revisits(self):
        self.assertEqual(self.ids("请先去按摩椅，然后去办公椅。"), [5, 98])
        self.assertEqual(self.ids(handoff.INSTRUCTION), [5, 98])
        self.assertEqual(self.ids("First, go to the massage chair; then go to the office "
                                  "chair; finally, return to the massage chair."), [5, 98, 5])
        self.assertEqual(self.ids("Navigate to the sofa (ID 174), then navigate to the "
                                  "table (ID 179)."), [174, 179])
        self.assertEqual(self.ids("Navigate to the table."), [179])

    def test_id_label_disagreement_and_ambiguous_labels_are_refused(self):
        with self.assertRaisesRegex(route.RouteRefused, "不一致"):
            route.classify("Navigate to the sofa (ID 179).", self.scene)
        with self.assertRaisesRegex(route.ChoiceRequired, r"ID \d+"):
            route.classify("Navigate to the chair.", self.scene)

    def test_unknown_objects_are_never_treated_as_a_white_bowl(self):
        for text in ("Find the red cup.", "Navigate to the fridge.",
                     "Navigate to the sofa, then navigate to the white bowl."):
            with self.assertRaises(route.RouteRefused, msg=text):
                route.classify(text, self.scene)

    def test_white_bowl_search_routes_and_round_limits(self):
        cases = {TASK: route.TABLETOP, "找一下白碗在哪张桌子上": route.TABLETOP,
                 "Find the white bowl.": route.OPEN, "Navigate to the white bowl.": route.OPEN}
        for text, expected in cases.items():
            result = route.classify(text, self.scene)
            self.assertEqual(result["route"], expected, text)
            self.assertEqual(result["max_rounds"], 5)
            self.assertEqual(result["original_instruction"], text)

    def test_an_id_is_never_swallowed_into_a_search(self):
        # same_task() recognises the white-bowl query, but the ID must not vanish.
        self.assertTrue(hume.same_task("Find the white bowl on the table (ID 179)."))
        with self.assertRaisesRegex(route.RouteRefused, "不是白碗"):
            route.classify("Find the white bowl on the table (ID 179).", self.scene)
        with self.assertRaisesRegex(route.RouteRefused, "不是当前场景"):
            route.classify("Find the white bowl (ID 99999).", self.scene)
        with self.assertRaisesRegex(route.RouteRefused, "只能写一个 ID"):
            route.classify("Find the white bowl near ID 179 or ID 130.", self.scene)

    def test_known_white_bowl_takes_the_known_branch_and_support_stays_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            scene = files.load_scene(bowl_scene(temp))
            result = route.classify(TASK, scene)
            self.assertEqual(result["route"], route.KNOWN)
            self.assertEqual(result["origin"], "white_bowl_known_in_scene")
            self.assertEqual([b["object_id"] for b in result["bindings"]], [BOWL])
            check = result["support_check"]
            self.assertTrue(check["requested"])
            self.assertFalse(check["verified"])
            self.assertEqual(check["source_relation_annotations_unverified"],
                             [{"source": BOWL, "target": 179, "relation": "a on b"}])
            # Plain "find" without a support question: no support claim at all.
            self.assertIsNone(route.classify("Find the white bowl.", scene)["support_check"])
            # An explicit bowl ID is the same known branch.
            by_id = route.classify(f"Find the white bowl (ID {BOWL}).", scene)
            self.assertEqual([b["object_id"] for b in by_id["bindings"]], [BOWL])
            self.assertEqual(self.ids(f"Navigate to the white bowl (ID {BOWL}).", scene), [BOWL])
            self.assertEqual(self.ids("Navigate to the white bowl.", scene), [BOWL])

    def test_any_color_matches_a_known_blue_bowl(self):
        with tempfile.TemporaryDirectory() as temp:
            scene = files.load_scene(bowl_scene(temp))
            next(n for n in scene["nodes"] if n["id"] == BOWL)["object_tag"] = "blue bowl"
            generic = route.classify("帮我找个碗", scene)
            self.assertEqual(generic["origin"], "bowl_known_in_scene")
            self.assertEqual(generic["bindings"][0]["object_id"], BOWL)
            self.assertEqual(route.route_visits(generic, "帮我找个碗"), generic["visits"])
            self.assertEqual(route.classify("Find a white bowl.", scene)["route"], route.OPEN)
            self.assertEqual(route.classify("Find a blue bowl.", scene)["route"], route.KNOWN)

    def test_two_known_white_bowls_need_an_id(self):
        with tempfile.TemporaryDirectory() as temp:
            scene = files.load_scene(bowl_scene(temp, count=2))
            with self.assertRaisesRegex(route.RouteRefused, "多个"):
                route.classify(TASK, scene)
            by_id = route.classify(f"Find the white bowl (ID {BOWL + 1}).", scene)
            self.assertEqual([b["object_id"] for b in by_id["bindings"]], [BOWL + 1])

    def test_prepare_rejects_a_route_for_another_text_or_scene(self):
        result = route.classify(handoff.INSTRUCTION, self.scene)
        with self.assertRaisesRegex(ValueError, "another task text"):
            route.route_visits(result, "Navigate to the sofa.")
        changed = dict(result, scene_identity={"graph_hash": "0" * 64})
        with self.assertRaisesRegex(ValueError, "does not match"):
            route.check_known(changed, result["visits"], runner.scene_identity(self.scene))

    def test_field_backend_refuses_a_binding_that_drifts_from_the_route(self):
        result = route.classify(handoff.INSTRUCTION, self.scene)
        bindings = route.check_known(result, result["visits"], runner.scene_identity(self.scene))
        rows = [{"object_id": n["id"], "object_tag": n["object_tag"], "active": True,
                 "region_id": runner.SINGLE_REGION, "region_status": "assigned"}
                for n in self.scene["nodes"] if n["id"] in (5, 98)]

        def request(phrase):
            return {"visit": {"visit_event_id": "visit_001", "phrase": phrase},
                    "object_index": {"rows": copy.deepcopy(rows)}}

        good = runner.FieldBackend(planner.LocalBackend(), "declared_single_region", bindings)
        self.assertEqual(good.bind_target(request("massage chair"))["object_id"], 5)
        drifted = dict(bindings, visit_001=dict(bindings["visit_001"], object_id=98))
        backend = runner.FieldBackend(planner.LocalBackend(), "declared_single_region", drifted)
        with self.assertRaises(planner.SegmentStop):
            backend.bind_target(request("massage chair"))
        with self.assertRaisesRegex(planner.SegmentStop, "v5_route_binding_mismatch"):
            good.bind_target(request("office chair (ID 98)"))

    @unittest.skipUnless(hume_tests.EXTERNAL, hume_tests.SKIP)
    def test_open_search_inventory_uses_a_reviewed_copy_only(self):
        search = hume.load_v5(hume_tests.V5_ROOT)["search"]
        data, _, _ = runner.scene_for_run(self.scene, True, "", "")  # As HumePanel.start.
        original = json.dumps(data["nodes"], sort_keys=True)
        copy_scene, inventory, review = route.search_scene(data, route.OPEN)
        self.assertEqual(json.dumps(data["nodes"], sort_keys=True), original)
        self.assertTrue(review["applied"])
        _, anchors, _ = inventory(copy_scene, search)
        ids = {a.id for a in anchors}
        self.assertNotIn(188, ids)
        self.assertIn(179, ids)
        tags = {n["id"]: n["object_tag"] for n in copy_scene["nodes"]}
        self.assertTrue(all(tags[i] == "floor" for i in route.FLOOR_PATCHES_619))
        self.assertEqual(route.navigation_phrase(self.scene, 130),
                         f"{next(n for n in self.scene['nodes'] if n['id'] == 130)['object_tag']}"
                         " (ID 130)")
        self.assertIs(route.search_scene(data, route.TABLETOP)[0], data)


class EntryTests(handoff.TcpHandoffTests):
    """The real "运行任务" button, routed through V5, on the real D3619 scene."""

    def submit(self, text):
        self.api.single_scope.set(True)
        self.app.instruction.delete("1.0", "end")
        self.app.instruction.insert("1.0", text)
        self.app.run_prompt()

    def job(self):
        return files.read(self.app.session / "v4_job.json")

    def test_no_id_multi_target_binds_through_the_v5_route(self):
        self.submit("请先去按摩椅，然后去办公椅。")
        job = self.job()
        self.assertEqual(job["v5_route"]["route"], route.KNOWN)
        self.assertEqual([b["object_id"] for b in job["v5_route"]["bindings"]], [5, 98])
        self.wait_node(1)
        self.assertEqual(self.panel.v4["target"], 5)
        self.tk.update()
        self.assertEqual(self.bridge.navigates(), [])  # Each node still needs approval.

    def test_explicit_id_target(self):
        self.submit("Navigate to the sofa (ID 174).")
        self.wait_node(1)
        self.assertEqual(self.panel.v4["target"], 174)
        self.assertEqual(self.job()["v5_route"]["bindings"][0]["basis"],
                         "explicit_id_with_source_label")

    def test_pick_choice_keeps_order_and_manual_dispatch(self):
        self.tk.deiconify()
        self.submit("Navigate to the chair, then navigate to the table (ID 179).")
        self.tk.update()
        app = self.app
        choices = app.pending_choice["question"].rows
        index = next(i for i, row in enumerate(choices) if row["id"] == 148)
        app.dialogue.listbox.selection_set(index)
        app.dialogue.listbox.event_generate("<<ListboxSelect>>")
        self.tk.update()
        self.assertEqual(app.instruction.get("1.0", "end-1c"), "148")
        self.assertFalse(self.api.busy)
        app.submit_button.invoke()
        self.wait_node(1)
        route = self.job()["v5_route"]
        self.assertEqual([b["object_id"] for b in route["bindings"]], [148, 179])
        self.assertEqual(self.bridge.navigates(), [])

    def test_unknown_target_is_refused_before_anything_starts(self):
        before = self.app.session
        for text in ("Navigate to the fridge.", "Find the white bowl on the table (ID 179)."):
            with self.assertRaises(route.RouteRefused):
                self.submit(text)
        self.assertEqual(self.app.session, before)
        self.assertFalse(self.api.busy)
        self.assertFalse(self.app.hume_panel.active())
        self.assertEqual(self.bridge.navigates(), [])


class KnownBowlEntryTests(handoff.TcpHandoffTests):
    """Synthetic white bowl in the scene: the natural search sentence navigates to it."""

    def setUp(self):
        self._scene_temp = tempfile.TemporaryDirectory()
        self.scene_folder = bowl_scene(self._scene_temp.name)
        super().setUp()
        self.addCleanup(self._scene_temp.cleanup)

    def test_known_bowl_completes_on_the_v4_path_without_claiming_support(self):
        self.api.single_scope.set(True)
        self.app.instruction.insert("1.0", TASK)
        self.app.run_prompt()
        self.assertFalse(self.app.hume_panel.active())  # Known target: no search.
        command = self.wait_node(1)
        self.assertEqual(self.panel.v4["target"], BOWL)
        # A bowl on a table has no free 0.45 m ring of its own; the operator enters a
        # standing pose beside table 179 (computed here from the table, test value).
        table = next(n for n in self.app.scene["nodes"] if n["id"] == 179)
        pose = free_approach(table, {"x": 0.0, "y": 0.0, "yaw": 0.0}, g1.MIN_CLEARANCE_M,
                             scene_grid(self.app.scene))
        self.panel.fill_pose(pose, {"kind": "operator_entered_after_site_confirmation"})
        self.panel.inputs["clearance_m"].set("0.45")
        self.panel.inputs["clearance_source"].set("组2 与导航侧现场卷尺确认")
        self.panel.operator_ok.set(True)
        self.panel.frame_ok.set(True)
        self.panel.send()
        packet = self.sent(1)
        self.assertEqual(packet["source_action_id"], command["command_id"])
        self.answer(packet, "goal_accepted")
        self.result(packet, 4, True, "arrived")
        directory = handoff.bridge.channel(self.app.session, command)
        self.until(lambda: (directory / "awaiting_observation.json").exists())
        self.observe(BOWL)
        report = handoff.Handoff.summary(self)
        self.assertEqual(report["task_status"], "completed", report.get("stop"))
        self.assertEqual(report["task_instruction"], TASK)
        self.assertEqual(report["v5_route"], route.KNOWN)
        self.assertFalse(report["v5_support_check"]["verified"])
        self.assertNotIn("supporting_surface", json.dumps(report))
        self.assertIn("承托关系：未核验", runner.summary_text(report))
        self.assertEqual(len(self.bridge.navigates()), 1)


@unittest.skipUnless(hume_tests.EXTERNAL, hume_tests.SKIP)
class OpenSearchEntryTests(hume_tests.HumeConsole):
    def test_empty_fifth_station_ends_manual_search(self):
        targets = [179, 85, 174, 5, 328]
        self.start(answers=targets, prompt="Find the white bowl.")
        for index, target in enumerate(targets, 1):
            self.arrive(self.next_node(), target, index)
            self.surface("surface_complete_no_white_bowl")
        _, report = self.summary()
        self.assertEqual(report["stop"], "search_budget_exhausted")
        self.assertEqual([r["anchor_id"] for r in report["rounds"]], targets)
        self.assertEqual(len(self.fake.bodies), 5)
        self.assertEqual(len(self.bridge.navigates()), 5)

    def test_open_search_refuses_automatic_inspection_then_runs_manual(self):
        self.hume.inspection_mode.set("自动桌面检查")
        self.hume.backend.set(hume_tests.OFFLINE)
        self.app.instruction.insert("1.0", "Find the white bowl.")
        with self.assertRaisesRegex(ValueError, "人工"):
            self.app.run_prompt()
        self.assertFalse(self.hume.active())
        self.hume.inspection_mode.set("人工录入")
        self.app.run_prompt()
        self.assertTrue(self.hume.active(), self.hume.state.get())
        self.assertEqual(self.hume.search.scope, "open")
        self.assertEqual(self.hume.search.limit, 5)
        self.next_node()
        round_file = next(self.hume.search.out.glob("*01*/v4_round.json"))
        instruction = json.loads(round_file.read_text(encoding="utf-8"))["instruction"]
        self.assertRegex(instruction, r"\(ID \d+\)")
        self.hume.stop()
        out, report = self.summary()
        self.assertEqual(report["search_scope"], "open")
        self.assertEqual(report["round_limit"], 5)
        self.assertEqual(report["task_instruction"], "Find the white bowl.")
        self.assertEqual(self.bridge.navigates(), [])


if __name__ == "__main__":
    unittest.main()
