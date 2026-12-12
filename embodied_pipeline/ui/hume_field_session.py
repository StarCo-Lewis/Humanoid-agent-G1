"""Optional field HUME/V5 white-bowl search. No Tk, socket, robot or model code here.

The proposal policy is the external, configured V5 package (``QwenPolicy`` or the
offline ``UpstreamPolicy``) driving the author's HUME code; this module never
re-implements hypothesis generation, PDDL building or solving. Each proposed
anchor is reached through an injected ``navigate`` callable, which in the console
is one field V4 task (G1 page approval, correlated terminal, independent arrival
observation). Table inspection uses either the manual field form or the configured
independent settle/camera provider and visual verifier. Both bind every report
to the current hypothesis, navigation command and G1 request.
"""
from hashlib import sha256
import importlib
import importlib.util
import json
import os
import re
from pathlib import Path
import sys
import time
import uuid

from . import field_backend as files
from .v4_field_bridge import publish
from . import table_inspection as table
from ..room_recursive import segment_planner_v3 as planner

VERSION = "field_hume_v5_20261209"
TASK_SENTENCE = "Find the white bowl on a tabletop and report which surface supports it."
TARGET = "white bowl"  # Default for historical observation records.
# Machine-local launchers set these; nothing is hard-coded to one machine.
ENV = {"v5_root": "V5_REPO", "hume_root": "V5_HUME_ROOT", "fast_downward": "V5_FAST_DOWNWARD"}
BACKENDS = ("qwen", "offline_fixture")
MAX_ROUNDS = 5
SCOPES = ("tabletop", "open")
PACKAGE = "field_v5_chen_hypothesis_search"
V5_FILES = ("__init__.py", "search.py", "model.py", "upstream.py", "qwen.py")
SURFACE = {
    "white_bowl_on_this_surface": "看到一个白碗，放在本桌面上",
    "surface_complete_no_white_bowl": "完整查看了本桌面，没有白碗",
    "unknown": "不确定 / 未完整查看",
}
# Open search anchors are any active object (sofa, shelf, floor patch ...), not tables.
OPEN_SURFACE = {
    "white_bowl_on_this_surface": "看到一个白碗，由本锚点物体承托（放在它上面）",
    "surface_complete_no_white_bowl": "完整查看了本锚点物体可放置的表面，没有白碗",
    "unknown": "不确定 / 未完整查看",
}
PROVENANCE = "operator_manual_observation_not_automatic_vision"
BOUND = ("session_id", "hypothesis_id", "anchor_id", "v4_session", "command_id", "request_id")


class Stopped(Exception):
    """Operator stop, window/scene change or wait timeout; never a search verdict."""


COLORS = {"white": "白", "black": "黑", "blue": "蓝", "red": "红", "green": "绿", "yellow": "黄",
          "pink": "粉", "brown": "棕", "gray": "灰", "orange": "橙", "purple": "紫"}


def bowl_target(text):
    for color, chinese in COLORS.items():
        if re.search(rf"\b{color}[\s-]+bowls?\b|{chinese}(?:色)?的?(?:陶瓷|瓷)?碗", text, re.I):
            return f"{color} bowl"
    return "bowl"


def target_label(target):
    return COLORS.get(target.split()[0], "") + "碗"


def surface_labels(target, scope):
    base = OPEN_SURFACE if scope == "open" else SURFACE
    return {k.replace("white_bowl", target.replace(" ", "_")): v.replace("白碗", target_label(target))
            for k, v in base.items()}


def same_task(text):
    """Recognize a bowl location query; send the untouched text to HUME."""
    query = " ".join(text.casefold().split())
    bowl = re.search(r"\bbowls?\b|碗", query)
    search = re.search(r"\b(find|locate|look for|search|where|which|identify|check|tell me)\b"
                       r"|找|搜|查|在哪|哪[个张一]|看看|确认|有没有|寻找", query)
    outside_scope = re.search(
        r"\b(grasp|grab|pick|bring|carry|remove|place|pour|ignore|except|not|instead)\b"
        r"|\b(?:don't|do not)\s+(?:look|find|search)|抓|拿|取走|搬|倒入|放入|不要找|别找|不找", query)
    return bool(bowl and search and not outside_scope and len(text) <= 8000)


def load_v5(root):
    """Import the configured V5 package under a private name; fingerprint its files."""
    package = Path(root).resolve(strict=True) / "examples" / "chen_hypothesis_search"
    missing = [name for name in V5_FILES if not (package / name).is_file()]
    if missing:
        raise ValueError(f"V5 package incomplete under {package}: missing {missing}")
    loaded = sys.modules.get(PACKAGE)
    if loaded is not None:
        if Path(loaded.__file__).resolve().parent != package:
            raise ValueError("Another V5 root is already loaded; restart the console to switch")
    else:
        spec = importlib.util.spec_from_file_location(
            PACKAGE, package / "__init__.py", submodule_search_locations=[str(package)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[PACKAGE] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(PACKAGE, None)
            raise
    modules = {name: importlib.import_module(f"{PACKAGE}.{name}")
               for name in ("search", "model", "upstream", "qwen")}
    sources = {name: sha256((package / name).read_bytes()).hexdigest() for name in V5_FILES}
    return dict(modules, root=str(package.parents[1]), sources=sources)


class TaskTextGenerator:
    """Adaptation at the author's generator boundary, nothing else.

    The frozen V5 policies pass the fixed goal text "Find a white bowl."; the field
    task sentence replaces it as the author's ``language_goal`` (the "Goal:" line of
    the HUME prompt) and is added to the observation the policy sends, so the
    audited request body and ``observation_sent`` both carry it.
    """

    def __init__(self, inner, task):
        self.inner, self.task, self.replaced = inner, task, []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def _tag(self, observation):
        if isinstance(observation, dict):
            observation["task_instruction"] = self.task
        return observation

    def generate(self, missing, effects, attributes, existing, goal, language_goal):
        self.replaced.append({"method": "generate", "author_language_goal": language_goal})
        return self.inner.generate(missing, effects, attributes, self._tag(existing), goal,
                                   self.task)

    def generate_hypotheses(self, language_goal, goal, domain, existing_objects, scene_graph):
        self.replaced.append({"method": "generate_hypotheses",
                              "author_language_goal": language_goal})
        return self.inner.generate_hypotheses(self.task, goal, domain, existing_objects,
                                              self._tag(scene_graph))

    def update_hypotheses(self, hypotheses, rejected_id, reason, state, task, history):
        # The author's update prompt continues the conversation whose Goal line is the task.
        self.replaced.append({"method": "update_hypotheses", "author_task_argument": task})
        return self.inner.update_hypotheses(hypotheses, rejected_id, reason, self._tag(state),
                                            self.task, history)


def make_policy(config, descriptions, audit_dir, *, send=None, solver=None):
    """Build the external V5 policy. Returns (policy, public description)."""
    if config["backend"] not in BACKENDS:
        raise ValueError("Unsupported HUME backend")
    v5 = load_v5(config["v5_root"])
    hume_root = Path(config["hume_root"]).resolve(strict=True)
    fd = config.get("fast_downward") or None
    configured_fd = fd
    if fd and os.name == "nt" and str(fd).startswith("/"):
        from .hume_wsl_solver import WslFastDownwardSolver
        solver = WslFastDownwardSolver(hume_root, fd)
        fd = None
    elif fd is not None:
        fd = Path(fd).resolve(strict=True)
    if config["backend"] == "qwen":
        extra = {"send": send} if send is not None else {}
        policy = v5["qwen"].QwenPolicy(hume_root, config["model"], audit_dir, descriptions,
                                       fast_downward=fd, solver=solver, timeout=config["timeout"],
                                       max_rounds=config["limit"], **extra)
    else:
        policy = v5["upstream"].UpstreamPolicy(hume_root, fast_downward=fd, solver=solver)
    policy.generator = TaskTextGenerator(policy.generator, config["task_instruction"])
    describe = {
        "backend": config["backend"],
        "model": config.get("model") if config["backend"] == "qwen" else None,
        "endpoint": v5["qwen"].ENDPOINT if config["backend"] == "qwen" else None,
        "paid_online_requests": config["backend"] == "qwen",
        "offline_fixture_completions": config["backend"] == "offline_fixture",
        "v5_root": v5["root"], "v5_sources_sha256": v5["sources"],
        "hume_root": str(hume_root), "hume_version": policy.version,
        "hume_sources_sha256": policy.sources,
        "solver": type(policy.solver).__name__,
        "fast_downward": str(configured_fd) if configured_fd else None,
        "task_text_adapter": "TaskTextGenerator replaces the V5 fixed goal text with the "
                             "field task sentence at the author's generator boundary",
    }
    return policy, describe, v5


def assess(observation):
    """Operator surface report -> (conclusion, reason). Unknown never counts as absent."""
    kind, this_trip = observation["observation"], observation["this_trip_confirmed"] is True
    target = observation.get("target", TARGET)
    key = target.replace(" ", "_")
    if kind == f"{key}_on_this_surface" and this_trip:
        return "success", f"operator reported one {target} supported by this anchor surface"
    if kind == f"surface_complete_no_{key}" and this_trip:
        return "failure", f"operator surveyed the complete anchor surface; no {target}"
    if kind in surface_labels(target, "open") and kind != "unknown":
        return "uncertain", "operator report not confirmed as made on this trip"
    return "uncertain", "operator could not complete the surface observation"


def record_surface(round_dir, kind, *, this_trip_confirmed, evidence_path="", note=""):
    """Tk side: bind one operator observation to the round that is waiting for it."""
    round_dir = Path(round_dir)
    waiting = round_dir / "awaiting_surface_observation.json"
    if not waiting.exists() or (round_dir / "surface_observation.json").exists():
        raise ValueError("No HUME round is waiting for a surface observation")
    pending = files.read(waiting)
    target = pending.get("target", TARGET)
    labels = surface_labels(target, pending.get("search_scope"))
    if kind not in labels:
        raise ValueError("Choose one of the listed surface observations")
    evidence = None
    if str(evidence_path).strip():
        path = Path(str(evidence_path).strip())
        if not path.is_file():
            raise ValueError("Evidence file does not exist: " + str(path))
        data = path.read_bytes()
        evidence = {"path": str(path.resolve()), "bytes": len(data),
                    "sha256": sha256(data).hexdigest(),
                    "interpreted_by_software": False}
    value = {**{k: pending[k] for k in BOUND}, "observation_id": uuid.uuid4().hex,
             "target": target, "observation": kind, "observation_label": labels[kind],
             "this_trip_confirmed": bool(this_trip_confirmed), "evidence_file": evidence,
             "note": str(note).strip(), "provenance": PROVENANCE, "synthetic": False,
             "automatic_detection": False, "recorded_at": time.time()}
    publish(round_dir / "surface_observation.json", value)
    return value


def save(path, document):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(document, stream, ensure_ascii=False, allow_nan=False, indent=2)


class FieldSearch:
    """One HUME search session. ``run`` blocks; call it from a worker thread."""

    def __init__(self, out_dir, scene, start_region, scope_basis, policy, describe, v5,
                 navigate, *, task_instruction, limit=MAX_ROUNDS, surface_timeout=1800, poll_s=.05,
                 inspection=None, surface_event=None, scope="tabletop", inventory=None,
                 map_review=None):
        if scope not in SCOPES:
            raise ValueError("search scope must be tabletop or open")
        if scope == "open" and (inspection is not None or inventory is None):
            # The automatic inspection contract is table-target-verify; it does not
            # cover arbitrary anchors such as sofas or floor patches.
            raise ValueError("open search needs its inventory and manual observation")
        if type(limit) is not int or not 1 <= limit <= MAX_ROUNDS:
            raise ValueError(f"rounds must be 1..{MAX_ROUNDS}")
        self.scope, self.inventory, self.map_review = scope, inventory, map_review
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=False)
        self.session_id = self.out.name
        self.scene, self.start, self.basis = scene, start_region, scope_basis
        self.policy, self.describe, self.v5 = policy, describe, v5
        self.navigate, self.limit = navigate, limit
        self.inspection, self.surface_event = inspection, surface_event
        self.instruction = task_instruction
        self.target = bowl_target(task_instruction)
        if inspection is not None:
            inspection.target = self.target
        self.surface_timeout, self.poll_s = surface_timeout, poll_s
        self.current = None  # Round directory waiting for a surface observation.

    def stop_requested(self):
        return (self.out / "hume_stop.json").exists()

    def request_stop(self, reason):
        path = self.out / "hume_stop.json"
        if not path.exists():
            publish(path, {"session_id": self.session_id, "reason": reason,
                           "not_a_physical_stop": True})

    def wait_surface(self, round_dir, pending):
        publish(round_dir / "awaiting_surface_observation.json", pending)
        self.current = round_dir
        end = time.monotonic() + self.surface_timeout
        try:
            while time.monotonic() < end:
                if self.stop_requested():
                    raise Stopped("operator stopped the HUME search")
                path = round_dir / "surface_observation.json"
                if path.exists():
                    value = files.read(path)
                    if any(value.get(k) != pending[k] for k in BOUND):
                        raise ValueError("Surface observation belongs to another round")
                    return value
                time.sleep(self.poll_s)
            raise Stopped("surface observation timed out")
        finally:
            self.current = None

    def automatic_surface(self, round_dir, anchor, nav, entry):
        attempts, visited = [], []
        directory = round_dir
        initial = nav["inspection_context"]
        entry["view_navigations"] = [nav]
        for number in range(1, table.MAX_TABLE_VIEWS + 1):
            if self.stop_requested():
                raise Stopped("operator stopped the HUME search")
            context = nav["inspection_context"]
            visited.append(context)
            evidence_dir = directory / "inspection-01"
            pending = {k: context[k] for k in table.BOUND}
            pending["v4_session"] = nav["v4_session"]
            result = nav.get("arrived_capture")
            if result is None:
                evidence_dir.mkdir()
                result = self.inspection.attempt(evidence_dir, pending, context)
            if self.stop_requested():
                raise Stopped("inspection finished after stop; no result committed")
            attempts.append(result)
            kind = {"present": "white_bowl_on_this_surface", "absent": "surface_complete_no_white_bowl",
                    "uncertain": "unknown"}[result["verdict"]]
            kind = kind.replace("white_bowl", self.target.replace(" ", "_"))
            row = {**result, "target": self.target, "observation": kind, "this_trip_confirmed": result["verdict"] != "uncertain",
                   "observation_label": "自动检查 · " + surface_labels(self.target, self.scope)[kind],
                   "evidence_file": str(evidence_dir / "verdict.json")}
            if self.surface_event:
                self.surface_event(row)
            if (result["verdict"] != "uncertain" or not result["retry_available"]
                    or self.inspection.count >= self.limit or number == table.MAX_TABLE_VIEWS):
                break
            point = table.next_station(initial, visited)
            if point is None:
                entry["viewpoint_stop"] = "no_distinct_validated_observation_point"
                break
            directory = round_dir / ("view-%02d" % (number + 1))
            directory.mkdir()
            nav = self.navigate(directory, anchor, nav["current_room"], station=point)
            entry["view_navigations"].append(nav)
            if nav["status"] != "completed":
                entry["viewpoint_stop"] = "viewpoint_navigation_stopped"
                if nav.get("arrived_capture"):
                    attempts.append(nav["arrived_capture"])
                break
        row["attempts"] = attempts
        save(round_dir / "surface_observation.json", row)
        return row

    def run(self):
        search, model = self.v5["search"], self.v5["model"]
        if self.inventory is None:
            regions, anchors, bowls = search.inventory(self.scene)
        else:
            regions, anchors, bowls = self.inventory(self.scene, search)
        overlay = self.scene["overlay"]
        report = {"version": VERSION, "session_id": self.session_id, "status": "running",
                  "task_instruction": self.instruction, "target": self.target,
                  "search_scope": self.scope, "round_limit": self.limit,
                  "search_map_review": self.map_review,
                  "scene_identity": self.scene["hashes"], "scope_basis": self.basis,
                  "start_region": self.start, "policy": self.describe,
                  "anchors_offered": [{"anchor_id": a.id, "label": a.label, "region": a.region}
                                      for a in sorted(anchors, key=lambda a: a.id)],
                  "anchor_preselected": None, "bowl_text_mentions_in_source": bowls,
                  "observation_provenance": PROVENANCE, "rounds": [], "binding": None,
                  "supporting_surface": None, "final_navigation_to_bowl": "not_implemented",
                  "physical_result_verified": False, "stop": None}
        if self.inspection:
            report.update(observation_provenance=table.AUTO, proposition_only=True,
                          allows_3d_object_binding=False, synthetic=self.inspection.synthetic,
                          refuted_tables=[], unresolved_tables=[])
        history, room = [], self.start
        try:
            while len(history) < self.limit and (not self.inspection or self.inspection.count < self.limit):
                if self.stop_requested():
                    raise Stopped("operator stopped the HUME search")
                hops = {}
                for region in {a.region for a in anchors}:
                    leg = planner.room_plan.plan_leg(overlay, room, region)
                    if not leg["stop"]:
                        hops.update({a.id: leg["hop_count"] for a in anchors
                                     if a.region == region})
                try:
                    proposal = self.policy.propose(self.target, room, anchors, tuple(history), hops)
                except (RuntimeError, ValueError, SyntaxError, TypeError) as exc:
                    # A failed or unusable proposal is an error, never "not found".
                    report.update(status="error", stop={
                        "stage": "hypothesis_proposal", "error_type": type(exc).__name__,
                        "detail": str(exc)})
                    return report
                if proposal is None:
                    report.update(status="stopped", stop="no_untried_supported_anchor")
                    return report
                if proposal.get("declined"):
                    report.update(status="stopped", stop="model_proposed_no_location",
                                  declined=proposal)
                    return report
                anchor = next((a for a in anchors if a.id == proposal.get("anchor_id")), None)
                if anchor is None or anchor.id not in hops or anchor.id in {i for i, _ in history}:
                    raise ValueError("invalid or repeated search proposal")
                hid = f"hypothesis-{len(history) + 1:02d}"
                round_dir = self.out / hid
                round_dir.mkdir()
                node = next(n for n in self.scene["nodes"] if n["id"] == anchor.id)
                entry = {"hypothesis_id": hid, "task_instruction": self.instruction,
                         "predicate": "on", "anchor_id": anchor.id, "anchor_label": anchor.label,
                         "region_id": anchor.region, "anchor_caption": node.get("caption", ""),
                         "proposal_backend": self.describe["backend"],
                         "language_goal_replacements": list(self.policy.generator.replaced)}
                save(round_dir / "hypothesis.json",
                     {**entry, "selection": proposal, "model": model.positive_plan()})
                for kind in ("domain", "problem"):
                    if kind + "_pddl" in proposal:
                        (round_dir / (kind + ".pddl")).write_text(
                            proposal[kind + "_pddl"], encoding="utf-8")
                report["rounds"].append(entry)
                nav = self.navigate(round_dir, anchor, room)
                entry["navigation"] = nav
                if nav.get("status") != "completed":
                    # A photo may have been taken even though independent arrival was unresolved.
                    if nav.get("arrived_capture"):
                        capture = nav["arrived_capture"]
                        entry.update(conclusion="uncertain", observation_id=capture["observation_id"],
                                     reason="independent arrival unresolved; " + capture["reason"])
                        report["unresolved_tables"].append(anchor.id)
                        save(round_dir / "feedback.json", entry)
                        self.policy.feedback({**entry, "observation_record_id": capture["observation_id"],
                                              "verification_record_id": hid + ":arrival_unresolved"})
                    report.update(status="stopped", stop={"stage": "anchor_navigation",
                                                          "hypothesis_id": hid, **nav})
                    return report
                room = nav["current_room"]
                belief = model.advance(model.INITIAL, "navigate_anchor")
                pending = {"session_id": self.session_id, "hypothesis_id": hid,
                           "anchor_id": anchor.id, "anchor_label": anchor.label,
                           "v4_session": nav["v4_session"], "command_id": nav["command_id"],
                           "request_id": nav["request_id"],
                           "search_scope": self.scope,
                           "target": self.target,
                           "question": (f"Is a {self.target} supported by this object (this trip)?"
                                        if self.scope == "open" else
                                        f"Is a {self.target} on this surface (this trip)?")}
                if self.inspection:
                    observed = self.automatic_surface(round_dir, anchor, nav, entry)
                    conclusion, reason = observed["hume_status"], observed["reason"]
                    entry["inspection_verdicts"] = [a["verdict"] for a in observed["attempts"]]
                    if conclusion == "failure":
                        report["refuted_tables"].append(anchor.id)
                    elif conclusion == "uncertain":
                        report["unresolved_tables"].append(anchor.id)
                else:
                    observed = self.wait_surface(round_dir, pending)
                    conclusion, reason = assess(observed)
                belief = model.advance(belief, "observe_surface")
                entry.update(observation_id=observed["observation_id"],
                             observation=observed["observation"],
                             observation_provenance=observed["provenance"],
                             evidence_file=observed["evidence_file"],
                             conclusion=conclusion, reason=reason,
                             belief_before=model.INITIAL,
                             belief_after=model.advance(belief, "verify_support", conclusion))
                save(round_dir / "feedback.json", entry)
                # Same feedback row shape the V5 policies read (hypothesis/anchor/verdict).
                self.policy.feedback({**entry, "observation_record_id": observed["observation_id"],
                                      "verification_record_id": hid + (":table_verdict" if self.inspection else ":operator_verdict")})
                history.append((anchor.id, conclusion))
                if entry.get("viewpoint_stop") == "viewpoint_navigation_stopped":
                    report.update(status="stopped", stop={"stage": "viewpoint_navigation",
                                                          "hypothesis_id": hid})
                    return report
                if conclusion != "success":
                    continue
                if self.inspection:
                    report.update(status="completed", supporting_surface={
                        "anchor_id": anchor.id, "region_id": room, "label": anchor.label,
                        "answer": f"The {self.target} is on the {anchor.label} (ID {anchor.id}).",
                        "basis": table.AUTO, "evidence_refs": observed["evidence_refs"]})
                    return report
                oid = max(n["id"] for n in self.scene["nodes"]) + 1
                provenance = {"hypothesis_id": hid, "observation_id": observed["observation_id"],
                              "command_id": nav["command_id"], "request_id": nav["request_id"],
                              "provenance": PROVENANCE, "synthetic": False}
                delta = {"node": {"id": oid, "object_tag": self.target, "active": True,
                                  "caption": f"{self.target.capitalize()} reported by the field operator.",
                                  "geometry": None, **provenance},
                         "edge": {"source": oid, "target": anchor.id, "relation": "a on b",
                                  **provenance},
                         "assignment": {"object_id": oid, "region_id": room,
                                        "status": "assigned"},
                         "source_scene_files_modified": False}
                save(round_dir / "verified_delta.json", delta)
                report["binding"] = {"object_id": oid, "region_id": room,
                                     "basis": "operator_reported_discovery", **provenance}
                report["supporting_surface"] = {
                    "anchor_id": anchor.id, "label": anchor.label, "region_id": anchor.region,
                    "answer": f"The {self.target} is on the {anchor.label} (ID {anchor.id}).",
                    "basis": PROVENANCE}
                report["status"] = "completed"
                return report
            report.update(status="stopped", stop="search_budget_exhausted")
            return report
        except table.StopUnconfirmed as exc:
            report.update(status="stopped", stop={"stage": "stop_unconfirmed", "detail": str(exc)})
            return report
        except Stopped as exc:
            report.update(status="stopped", stop={"stage": "operator_or_timeout",
                                                  "detail": str(exc)})
            return report
        except (ValueError, KeyError, TypeError, OSError) as exc:
            report.update(status="error", stop={"error_type": type(exc).__name__,
                                                "detail": str(exc)})
            return report
        finally:
            if self.inspection:
                report["inspection_attempts"] = self.inspection.count
                report["inspection_budget"] = self.limit
                if report["status"] == "stopped" and (report["unresolved_tables"]
                        or report["stop"] == "search_budget_exhausted"):
                    report["search_outcome"] = "unresolved"
            calls = getattr(getattr(self.policy, "client", None), "calls", None)
            report["model_calls"] = list(calls) if isinstance(calls, list) else None
            save(self.out / "summary.json", report)


def default_paths():
    paths = {key: os.environ.get(name, "") for key, name in ENV.items()}
    deps = files.ROOT / "deps"
    for key, name in (("v5_root", "ha_v5_hypothesis_619"), ("hume_root", "HUME-upstream")):
        if not paths[key] and (deps / name).is_dir():
            paths[key] = str(deps / name)
    driver = deps / "fast-downward" / "fast-downward.py"
    if not paths["fast_downward"] and driver.is_file():
        paths["fast_downward"] = files.wsl_path(driver) if os.name == "nt" else str(driver)
    return paths
