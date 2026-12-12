"""Three visits, two prompts and a revisit through the real GUI with in-memory G1."""
import json
import unittest
from unittest.mock import patch

from embodied_pipeline.tests import test_g1_v4_handoff as handoff
from embodied_pipeline.ui import v4_field_bridge as bridge

setUpModule = handoff.setUpModule
tearDownModule = handoff.tearDownModule


class FieldVisitHistory(handoff.Handoff):
    sent = handoff.TcpHandoffTests.sent
    answer = handoff.TcpHandoffTests.answer
    result = handoff.TcpHandoffTests.result

    def test_ordered_visits_then_second_prompt_preserve_trace_and_verdicts(self):
        self.bridge = handoff.base.FakeBridgeSocket(handoff.base.HELLO)
        self.stack.enter_context(patch("socket.create_connection", return_value=self.bridge))
        self.panel.transport.set("TCP 网桥")
        self.panel.token.set(handoff.base.TOKEN)
        self.panel.connect_button.invoke()
        self.until(lambda: (self.ctl.report or {}).get("send_ok"))
        self.api.single_scope.set(True)
        view = self.app.run_view
        request_ids, commands = [], []
        for prompt, targets in [("请先去按摩椅，然后去办公椅。", [5, 98]), ("请去按摩椅。", [5])]:
            self.app.instruction.delete("1.0", "end")
            self.app.instruction.insert("1.0", prompt)
            self.app.run_prompt()
            for ordinal, oid in enumerate(targets, 1):
                command = self.wait_node(ordinal)
                commands.append(command["command_id"])
                self.assertEqual(len(self.bridge.navigates()), len(request_ids))
                self.approve()
                packet = self.sent(len(request_ids) + 1)
                request_ids.append(packet["request_id"])
                self.answer(packet, "goal_accepted")
                pose = {"header": {"frame_id": "scene"}, "pose": {
                    "position": {"x": float(len(request_ids)), "y": .5},
                    "orientation": {"x": 0., "y": 0., "z": 0., "w": 1.}}}
                self.answer(packet, "feedback", {"current_pose": pose, "stage": "approach",
                                                  "remaining_dist": .75})
                self.until(lambda: view.visits.set(commands[-1], "phase") == "approach")
                self.assertEqual(float(view.visits.set(commands[-1], "remaining")), .75)
                self.result(packet, 4, True, "arrived")
                self.until(lambda: (bridge.channel(self.app.session, command)
                                    / "awaiting_observation.json").exists())
                self.observe(oid)
            self.assertEqual(self.summary()["task_status"], "completed")
        self.assertEqual(list(view.visits.get_children()), commands)
        self.assertEqual([view.visits.set(c, "arrival") for c in commands], ["success"] * 3)
        trace = view.map.live
        self.assertEqual([g["target_element_id"] for g in trace.goals], [5, 98, 5])
        self.assertEqual([g["request_id"] for g in trace.goals], request_ids)
        self.assertEqual(trace.traj, [(1., .5, 0.), (2., .5, 0.), (3., .5, 0.)])
        self.assertEqual(len(set(trace.segments)), 3)
        view.close()
        events = trace.directory / "events.jsonl"
        rows = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["request_id"] for r in rows if r["type"] == "visit_verification"],
                         request_ids)
        view.map.load_replay(events)
        self.assertEqual(view.map.replay.traj, trace.traj)
        self.assertEqual(len(view.map.replay.goals), 3)
