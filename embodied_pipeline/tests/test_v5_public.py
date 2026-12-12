"""Public V5 checks. No site data, devices, solver, display or API required."""
import unittest
from unittest.mock import patch

from embodied_pipeline.ui import field_backend as files, v5_task_route as route


class SyntheticRoutes(unittest.TestCase):
    def setUp(self):
        self.scene = files.load_scene(files.SAMPLE_SCENE)

    def test_id_and_unique_label_agree(self):
        for text in ("Navigate to the table (ID 1).", "Navigate to the table."):
            plan = route.classify(text, self.scene)
            self.assertEqual(plan["route"], route.KNOWN)
            self.assertEqual(plan["bindings"][0]["object_id"], 1)
        with self.assertRaises(route.RouteRefused):
            route.classify("Navigate to the chair (ID 1).", self.scene)

    def test_ambiguous_binding_and_reply(self):
        self.scene["nodes"].append(dict(self.scene["nodes"][0], id=3))
        text = "Navigate to the table."
        with self.assertRaises(route.ChoiceRequired) as asked:
            route.classify(text, self.scene)
        self.assertEqual([n["id"] for n in asked.exception.rows], [1, 3])
        key = asked.exception.key
        answer = route.classify(text, self.scene, choices={key: 3})
        self.assertEqual(answer["bindings"][0]["object_id"], 3)
        with self.assertRaises(route.RouteRefused):
            route.classify(text, self.scene, choices={key: 2})

    def test_bowl_scope_and_budget(self):
        for text, scope, target in (
            ("帮我找一个碗。", route.BOWL_OPEN, "bowl"),
            ("Find a pink bowl on the table.", route.BOWL_TABLETOP, "pink bowl"),
            ("Find a white bowl.", route.OPEN, "white bowl"),
        ):
            plan = route.classify(text, self.scene)
            self.assertEqual((plan["route"], plan["target"], plan["max_rounds"]),
                             (scope, target, 5))

    def test_synthetic_scene_cannot_start_a_bridge_connection(self):
        from types import SimpleNamespace
        from embodied_pipeline.ui.g1_619_panel import G1Panel
        panel = SimpleNamespace(console=SimpleNamespace(scene=self.scene), node_only=True)
        with patch("socket.create_connection", side_effect=AssertionError("unexpected connection")):
            with self.assertRaisesRegex(ValueError, "合成示例"):
                G1Panel.connect(panel)
