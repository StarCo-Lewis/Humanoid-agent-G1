"""Optional HUME/V5 white-bowl search in the real D3619 console, fully offline.

Real Tk console, real field V4 rounds, real 619 G1 page with the in-memory TCP
bridge, real external V5 package and author HUME code (QwenPolicy with an injected
DashScope transport, or the offline UpstreamPolicy). Tabletop results are entered
as operator observations, exactly as on site. No network, WSL, robot or API.

The external code is located through V5_REPO and V5_HUME_ROOT; without them the
integration tests are skipped (missing evidence, not observed behaviour).
"""
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from embodied_pipeline.ui import field_backend as files, hume_controls, hume_field_session as hume
from embodied_pipeline.ui import v4_field_bridge as bridge, v4_field_runner as runner
from embodied_pipeline.tests import test_g1_619_panel as base
from embodied_pipeline.tests import test_g1_v4_handoff as handoff

V5_ROOT = os.environ.get(hume.ENV["v5_root"], "")
HUME_ROOT = os.environ.get(hume.ENV["hume_root"], "")
EXTERNAL = bool(V5_ROOT and HUME_ROOT and Path(V5_ROOT).is_dir() and Path(HUME_ROOT).is_dir())
SKIP = f"set {hume.ENV['v5_root']} and {hume.ENV['hume_root']} to the local checkouts"
PROMPT = "请帮我看看，白色的碗在哪张桌子上？"
FAKE_KEY = "offline-dashscope-key-never-written-0123"
QWEN = "Qwen（付费在线，DashScope 官方端点）"
OFFLINE = "离线演练（作者 HUME + 夹具补全，非模型）"


def setUpModule():
    base.setUpModule()


def tearDownModule():
    base.tearDownModule()


def completion(anchor):
    literal = [{"id": "h1", "type": "object_existance", "description": "white bowl guess",
                "content": {"bowl1": ["(Obj bowl1)", "(Is bowl1 bowl)", "(White bowl1)",
                                      f"(At bowl1 anchor{anchor})"]},
                "verification condition": "(At ?o ?l)", "condition": ""}]
    return "```json\n" + json.dumps(literal) + "\n```"


class FakeDashScope:
    """Stands in for urllib below DashScopeClient; records bodies, never the key."""
    def __init__(self, answers):
        self.answers, self.bodies, self.keys = list(answers), [], []

    def __call__(self, data, headers, timeout):
        self.bodies.append(json.loads(data))
        self.keys.append(headers["Authorization"])
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            text = completion(answer)
        else:
            text = answer
        return 200, json.dumps({"choices": [{"message": {"content": text}}],
                                "usage": {"total_tokens": 1}}).encode()


class SessionUnitTests(unittest.TestCase):
    def test_assess_never_turns_unknown_or_unconfirmed_into_a_verdict(self):
        row = lambda kind, trip: {"observation": kind, "this_trip_confirmed": trip}
        self.assertEqual(hume.assess(row("white_bowl_on_this_surface", True))[0], "success")
        self.assertEqual(hume.assess(row("surface_complete_no_white_bowl", True))[0], "failure")
        self.assertEqual(hume.assess(row("white_bowl_on_this_surface", False))[0], "uncertain")
        self.assertEqual(hume.assess(row("surface_complete_no_white_bowl", False))[0], "uncertain")
        self.assertEqual(hume.assess(row("unknown", True))[0], "uncertain")

    def test_bilingual_search_intent(self):
        self.assertTrue(hume.same_task("  Find the white bowl on a tabletop and report "
                                       "which surface supports it. "))
        self.assertTrue(hume.same_task("Find a white bowl."))
        self.assertTrue(hume.same_task(PROMPT))
        self.assertTrue(hume.same_task("Find a red bowl."))
        self.assertFalse(hume.same_task("Find a white bowl and pick it up."))

    def test_missing_v5_root_is_reported(self):
        with self.assertRaises(OSError):
            hume.load_v5(Path(base.tempfile.gettempdir()) / "no_such_v5_checkout_x")

    def test_environment_names_for_launchers(self):
        self.assertEqual(hume.ENV, {"v5_root": "V5_REPO", "hume_root": "V5_HUME_ROOT",
                                    "fast_downward": "V5_FAST_DOWNWARD"})


class HumeConsole(handoff.Handoff):
    sent = handoff.TcpHandoffTests.sent
    answer = handoff.TcpHandoffTests.answer
    result = handoff.TcpHandoffTests.result

    def setUp(self):
        super().setUp()
        self.hume = self.app.hume_panel
        self.stack.enter_context(patch.dict(os.environ, {
            hume.ENV["v5_root"]: V5_ROOT, hume.ENV["hume_root"]: HUME_ROOT}))
        os.environ.pop(hume_controls.KEY_ENV, None)
        self.hume.v5_root.set(V5_ROOT)
        self.hume.hume_root.set(HUME_ROOT)
        self.hume.fast_downward.set("")
        self.api.single_scope.set(True)
        self.fake = FakeDashScope([])
        self.hume.policy_factory = lambda config, desc, audit: hume.make_policy(
            config, desc, audit, send=self.fake)
        self.bridge = base.FakeBridgeSocket(base.HELLO)
        self.stack.enter_context(patch("socket.create_connection", return_value=self.bridge))
        self.panel.transport.set("TCP 网桥")
        self.panel.token.set(base.TOKEN)
        self.panel.connect_button.invoke()
        self.until(lambda: (self.ctl.report or {}).get("send_ok"))
        self.addCleanup(self.stop_hume)
        self.seen = set()

    def stop_hume(self):
        self.hume.stop()
        end = time.monotonic() + 6
        while (self.hume.active() or self.api.busy) and time.monotonic() < end:
            self.tk.update()
            time.sleep(.02)

    def start(self, backend=QWEN, answers=(), prompt=PROMPT):
        self.fake.answers = list(answers)
        self.hume.backend.set(backend)
        self.api.key.set(FAKE_KEY if backend == QWEN else "")
        self.app.instruction.insert("1.0", prompt)
        self.app.submit_button.invoke()
        self.assertTrue(self.hume.active(), self.hume.state.get())

    def next_node(self):
        """Wait for a newly bound G1 node (a fresh V4 round each time)."""
        self.until(lambda: self.panel.v4 is not None
                   and self.panel.v4["command"]["command_id"] not in self.seen, timeout=20)
        command = dict(self.panel.v4["command"])
        self.seen.add(command["command_id"])
        return command

    def arrive(self, command, oid, count):
        self.assertEqual(self.panel.v4["target"], oid)
        self.tk.update()
        self.assertEqual(len(self.bridge.navigates()), count - 1)  # Never before approval.
        self.approve()
        packet = self.sent(count)
        self.assertEqual(packet["source_action_id"], command["command_id"])
        self.answer(packet, "goal_accepted")
        self.result(packet, 4, True, "arrived")
        directory = bridge.channel(self.app.session, command)
        self.until(lambda: (directory / "awaiting_observation.json").exists())
        self.observe(oid)  # Independent arrival observation (existing V4 path).
        return packet

    def surface(self, kind, this_trip=True):
        self.until(lambda: self.hume.search is not None and self.hume.search.current
                   and self.hume.surface_button.instate(["!disabled"]), timeout=20)
        self.hume.surface.set(kind)
        self.hume.this_trip.set(this_trip)
        self.hume.submit_surface()

    def summary(self):
        out = None
        self.until(lambda: not self.hume.active(), timeout=20)
        out = sorted((self.root / "outputs/real_scene_runs").glob("field_hume_*"))[-1]
        return out, files.read(out / "summary.json")


@unittest.skipUnless(EXTERNAL, SKIP)
class QwenFieldTests(HumeConsole):
    def test_pause_bound_search_then_run_new_search_without_stale_goal(self):
        self.start(answers=[179])
        self.next_node()
        first = self.app.session
        self.app.pause_unsent()
        self.start(answers=[130])
        self.next_node()
        self.assertNotEqual(self.app.session, first)
        self.assertEqual(self.panel.v4["target"], 130)
        self.assertTrue(self.hume.active())
        self.assertFalse(self.bridge.navigates())
        self.until(lambda: (first / "v4_summary.json").is_file())
        self.assertIsNotNone(self.hume.search)
        self.assertEqual(self.panel.v4["target"], 130)

    def test_pause_during_proposal_does_not_adopt_a_late_search_node(self):
        import threading
        release, entered = threading.Event(), threading.Event()
        def delayed(body, headers, timeout):
            entered.set()
            if not release.wait(15):
                raise TimeoutError("test release timed out")
            return self.fake(body, headers, timeout)
        self.hume.policy_factory = lambda config, desc, audit: hume.make_policy(
            config, desc, audit, send=delayed)
        self.addCleanup(release.set)
        self.start(answers=[179])
        self.until(entered.is_set)
        old = self.hume.search.out
        self.app.pause_unsent()
        self.assertFalse(self.hume.active())
        self.app.instruction.insert("1.0", "Navigate to the office chair (ID 98).")
        self.app.run_prompt()
        replacement = self.app.session
        release.set()
        self.next_node()
        self.until(lambda: (old / "summary.json").exists())
        self.assertEqual(self.app.session, replacement)
        self.assertEqual(self.panel.v4["target"], 98)
        self.assertFalse(self.bridge.navigates())

    def test_search_for_any_bowl_preserves_generic_goal_and_binding(self):
        reply = completion(179).replace('"(White bowl1)", ', '').replace("white bowl guess", "bowl guess")
        self.start(answers=[reply], prompt="帮我找个碗")
        self.arrive(self.next_node(), 179, 1)
        self.surface("bowl_on_this_surface")
        out, report = self.summary()
        self.assertEqual((report["target"], report["status"]), ("bowl", "completed"), report.get("stop"))
        self.assertEqual(files.read(out / "hypothesis-01/verified_delta.json")["node"]["object_tag"], "bowl")
        self.assertNotIn("(White bowl1)", self.fake.bodies[0]["messages"][-1]["content"])

    def test_refuted_table_then_reproposal_then_operator_confirmed_surface(self):
        self.start(answers=[179, 130])
        command = self.next_node()
        first = self.arrive(command, 179, 1)
        self.surface("surface_complete_no_white_bowl")
        second_command = self.next_node()
        second = self.arrive(second_command, 130, 2)
        self.surface("white_bowl_on_this_surface")
        out, report = self.summary()
        self.assertEqual(report["status"], "completed", report.get("stop"))
        self.assertIsNone(report["anchor_preselected"])
        self.assertEqual(report["supporting_surface"]["anchor_id"], 130)
        view = self.app.run_view
        visits = view.visits.get_children()
        self.assertEqual([view.visits.set(i, "surface") for i in visits],
                         [hume.SURFACE["surface_complete_no_white_bowl"],
                          hume.SURFACE["white_bowl_on_this_surface"]])
        self.assertEqual([g["target_element_id"] for g in view.map.live.goals], [179, 130])
        self.app.refresh_visits()
        self.assertEqual([self.app.visits.item(i, "values")[2]
                          for i in self.app.visits.get_children()],
                         ["观察已确认 · ID 179", "观察已确认 · ID 130"])
        self.assertEqual(self.app.batch["group"], report["session_id"])
        self.assertFalse(self.app.can_continue())  # A HUME search owns its own rounds.
        self.assertEqual(report["supporting_surface"]["basis"], hume.PROVENANCE)
        conclusions = [r["conclusion"] for r in report["rounds"]]
        self.assertEqual(conclusions, ["failure", "success"])
        for row, packet, cmd in zip(report["rounds"], (first, second), (command, second_command)):
            self.assertEqual(row["navigation"]["request_id"], packet["request_id"])
            self.assertEqual(row["navigation"]["command_id"], cmd["command_id"])
            self.assertEqual(row["observation_provenance"], hume.PROVENANCE)
        delta = files.read(out / "hypothesis-02/verified_delta.json")
        self.assertEqual(delta["edge"]["target"], 130)
        self.assertIs(delta["node"]["synthetic"], False)
        self.assertIsNone(delta["node"]["geometry"])
        # The model saw the task sentence (author Goal line + observation context).
        self.assertEqual(len(self.fake.bodies), 2)
        first_user = self.fake.bodies[0]["messages"][-1]["content"]
        self.assertIn("Goal: " + PROMPT, first_user)
        self.assertEqual(report["task_instruction"], PROMPT)
        self.assertTrue(all(r["task_instruction"] == PROMPT for r in report["rounds"]))
        self.assertIn("task_instruction", first_user)
        self.assertNotIn("Find a white bowl.", json.dumps(self.fake.bodies))
        self.assertIn("is verified to be false", self.fake.bodies[1]["messages"][-1]["content"])
        # Exactly two sends; the key never reaches disk and is removed afterwards.
        self.assertEqual(len(self.bridge.navigates()), 2)
        self.assertEqual(self.fake.keys, ["Bearer " + FAKE_KEY] * 2)
        self.assertNotIn(hume_controls.KEY_ENV, os.environ)
        for path in out.rglob("*"):
            if path.is_file():
                self.assertNotIn(FAKE_KEY, path.read_text(encoding="utf-8", errors="replace"))

    def test_navigation_failure_stops_without_a_surface_verdict_or_reproposal(self):
        self.start(answers=[351])
        command = self.next_node()
        self.approve()
        packet = self.sent(1)
        self.answer(packet, "goal_accepted")
        self.result(packet, 6, False, "planning_failed")
        out, report = self.summary()
        self.assertEqual(report["status"], "stopped")
        self.assertEqual(report["stop"]["stage"], "anchor_navigation")
        self.assertNotIn("conclusion", report["rounds"][0])
        self.assertFalse((out / "hypothesis-01/awaiting_surface_observation.json").exists())
        self.assertEqual(len(self.fake.bodies), 1)
        self.assertEqual(len(self.bridge.navigates()), 1)
        self.assertEqual(command["command_id"], packet["source_action_id"])

    def test_unusable_model_answer_is_an_error_not_not_found(self):
        prompt = "Could you locate the white bowl and tell me which tabletop it is on?"
        self.start(answers=["I think it is somewhere."], prompt=prompt)
        out, report = self.summary()
        self.assertEqual(report["task_instruction"], prompt)
        self.assertIn("Goal: " + prompt, self.fake.bodies[0]["messages"][-1]["content"])
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["stop"]["stage"], "hypothesis_proposal")
        self.assertEqual(report["rounds"], [])
        self.assertEqual(self.bridge.navigates(), [])

    def test_page_is_owned_while_searching(self):
        self.start(answers=[179])
        self.next_node()
        with self.assertRaisesRegex(ValueError, "HUME"):
            self.api.start()
        self.panel.unbind_v4()
        base.TcpTests.fill(self, action="manual-bypass")
        with self.assertRaisesRegex(ValueError, "V4 现场任务"):
            self.panel.send()
        with self.assertRaises(ValueError):  # Scene switch refused while searching.
            self.app.load_scene(files.DEFAULT_SCENE)
        self.assertEqual(self.bridge.navigates(), [])


@unittest.skipUnless(EXTERNAL, SKIP)
class OfflineFixtureFieldTests(HumeConsole):
    def test_uncertain_surface_is_recorded_then_operator_stop(self):
        self.start(backend=OFFLINE)
        command = self.next_node()
        oid = self.panel.v4["target"]
        self.arrive(command, oid, 1)
        self.surface("unknown")
        # Next proposal appears (not sent); the operator stops instead.
        self.next_node()
        self.hume.stop()
        out, report = self.summary()
        self.assertEqual(report["status"], "stopped")
        self.assertEqual(report["rounds"][0]["conclusion"], "uncertain")
        self.assertEqual(report["rounds"][0]["belief_after"]["supported_at_anchor"], "Unknown")
        self.assertEqual(report["policy"]["backend"], "offline_fixture")
        self.assertEqual(len(self.bridge.navigates()), 1)


class GuardTests(HumeConsole):
    def test_other_task_sentence_and_missing_roots_are_refused(self):
        with self.assertRaisesRegex(ValueError, "寻找碗"):
            self.hume.start("Find a red cup.")
        self.hume.v5_root.set("")
        with self.assertRaisesRegex(ValueError, "V5"):
            self.hume.start(hume.TASK_SENTENCE)
        self.assertFalse(self.hume.active())
        self.assertFalse(list((self.root / "outputs/real_scene_runs").glob("field_hume_*")))

    def test_scope_must_be_declared(self):
        self.api.single_scope.set(False)
        with self.assertRaisesRegex(ValueError, "房间索引"):
            self.hume.start(hume.TASK_SENTENCE)


if __name__ == "__main__":
    unittest.main()
