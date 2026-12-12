"""Field-console V4 runner. No hardware imports; local by default."""
import copy
import json
import math
from pathlib import Path
import re
import time

from . import field_backend as files
from ..room_recursive import node_loop_v4 as loop, node_adapters_v4 as adapters
from ..room_recursive import segment_planner_v3 as planner
from ..room_recursive.segment_model_backend_v3 import ModelBackend
from ..topology_filter import overlay as overlays
from tools.room_recursive_segments_v3 import DEFAULT_LIBRARY

VERSION = "field_room_recursive_v4_20261127"
SINGLE_REGION = "region_declared_scope"
SCOPE_NOTE = ("Operator-declared single navigation scope, not a measured physical room. "
              "No clearance, traversability or localization claim.")
FILES = ("scene_graph.json", "scene_graph_edges.json", "scene_metadata.json")
ID_RE = re.compile(r"(?:\(\s*id\s*(\d+)\s*\)|\bid\s*(\d+))$", re.I)
# Language aliases name object classes only. V4 must still bind a real scene node.
NAV_NAMES = {"按摩椅": "massage chair", "办公椅": "office chair", "桌子": "table",
             "办公桌": "desk", "椅子": "chair", "沙发": "sofa", "地板": "floorboard",
             "白碗": "white bowl"}


def chinese_visits(text):
    text = text.strip().rstrip("。.!！")
    clauses = re.split(r"\s*(?:[，,；;]\s*(?:然后|最后|再)?|然后|再(?=去|到|导航|返回))\s*", text)
    visits = []
    for clause in clauses:
        match = re.fullmatch(r"(?:请(?:帮我)?|帮我)?(?:先)?(?:导航(?:到|至)|前往|走到|回到|返回|去|到)"
                             r"\s*(.+?)(?:附近|旁边|那里)?", clause)
        if not match:
            raise ValueError("导航示例：请去按摩椅，然后去办公椅。也可使用场景英文标签或 ID。")
        phrase = match[1].strip().replace("（", "(").replace("）", ")")
        selector = re.fullmatch(r"(.*?)\s*(?:\(\s*(?:ID|编号)\s*(\d+)\s*\)|(?:ID|编号)\s*(\d+))",
                                phrase, re.I)
        label = selector[1].strip() if selector else phrase
        label = NAV_NAMES.get(label, label)
        if re.search(r"[\u3400-\u9fff]", label):
            raise ValueError("这个中文目标名没有对应的场景标签，请使用英文标签或“去 ID 物体编号”。")
        if selector:
            number = selector[2] or selector[3]
            phrase = f"{label} (ID {number})" if label else f"ID {number}"
        else:
            phrase = label
        planner.room_plan._check_phrase(phrase, planner.room_plan.PHRASE_GRAMMAR_VERBATIM_SPAN)
        visits.append(phrase)
    return visits


class FieldModelBackend(ModelBackend):
    """Carry the field declaration through all model stages; no secret in failures."""
    def __init__(self, *args, scope_basis, **kwargs):
        super().__init__(*args, **kwargs)
        self.scope_basis = scope_basis

    def _ask(self, stage, data):
        data = dict(data, field_scope_basis=self.scope_basis,
                    physical_room_or_clearance_verified=False)
        try:
            return super()._ask(stage, data)
        except Exception as exc:
            raise planner.SegmentStop("model", "model_stage_failed",
                                     {"stage": stage, "error_type": type(exc).__name__}) from None


WAIT = re.compile(r"(?:wait|pause|stay|stop)(?:\s+for)?\s+(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)|(?:停留|等候|等待|停顿)\s*(\d+(?:\.\d+)?)\s*秒", re.I)


def itinerary(text):
    '''Keep dwell times indexed by visit occurrence, including revisits.'''
    parts = re.split(r"\s*(?:[,，;；]\s*(?:(?:then|and then)\s+|然后|再)?|\s+(?:and then|then|and)\s+|然后)\s*", text.strip(), flags=re.I)
    if not any(WAIT.fullmatch(part.strip()) for part in parts):
        return _navigation_visits(text), {}
    visits, dwell = [], {}
    for part in parts:
        match = WAIT.fullmatch(part.strip())
        if match:
            if not visits or len(visits) in dwell:
                raise ValueError("请把停留时间写在两站之间。")
            seconds = float(match[1] or match[2])
            if not math.isfinite(seconds):
                raise ValueError("请填写有限的停留秒数。")
            dwell[len(visits)] = seconds
        else:
            visits.extend(_navigation_visits(part))
    if len(visits) in dwell:
        raise ValueError("停留后请给出下一站。")
    return visits, dwell


def parse_instruction(text):
    return itinerary(text)[0]


def _navigation_visits(text):
    """Bounded original UI navigation clauses; never discard unrecognized actions."""
    text = text.strip()
    if re.search(r"[\u3400-\u9fff]", text):
        return chinese_visits(text)
    text = re.sub(r"^(?:please\s+|(?:can|could|would) you (?:please )?)", "", text, flags=re.I)
    text = text.rstrip("?")
    suffix = "Do not pick up, lift, place, or move any object."
    if text.endswith(suffix):
        text = text[:-len(suffix)].strip()
    text = re.sub(r"\s+and stop\.?$", "", text, flags=re.I).rstrip(".")
    text = re.sub(r"^First,\s*", "", text, flags=re.I)
    text = re.sub(r";\s*finally,\s*", "; ", text, flags=re.I)
    clauses = re.split(r"\s*[,;]\s*(?:then\s+|finally,?\s*)?|\s+then\s+", text)
    visits = []
    for clause in clauses:
        clause = re.sub(r"^First,\s*", "", clause, flags=re.I)
        match = re.fullmatch(
            r"(?:navigate\s+(?:to|near)|go\s+to|head\s+to|walk\s+to|return\s+to|visit)\s+(?:the\s+)?(.+)",
            clause.strip(), re.I)
        if not match:
            raise ValueError("Use Navigate to A, then navigate to B; unsupported clause: "
                             + clause)
        phrase = match[1].strip()
        planner.room_plan._check_phrase(
            phrase, planner.room_plan.PHRASE_GRAMMAR_VERBATIM_SPAN)
        visits.append(phrase)
    if not visits:
        raise ValueError("No navigation visits")
    return visits


def scene_identity(scene):
    return {k: scene[k] for k in ("graph_hash", "edges_hash", "metadata_hash")}


def scene_for_run(scene, declared_single=False, overlay_path=None, start_region=""):
    if overlay_path:
        overlay, _ = overlays.load_overlay(
            overlay_path, nodes=scene["nodes"], scene_id=scene["metadata"]["scene_id"])
        overlays.verify_source_hashes(overlay, scene["folder"] / FILES[0],
                                     scene["folder"] / FILES[1])
        if overlay.get("coordinate_frame") != scene["metadata"]["coordinate_frame"]:
            raise ValueError("Overlay coordinate frame mismatch")
        if start_region not in {r["region_id"] for r in overlay["regions"]}:
            raise ValueError("Declare a start region in the same-scene overlay")
        basis = "supplied_source_overlay_not_physical_traversability"
    else:
        if not declared_single:
            raise ValueError("No room overlay: explicitly declare the current single scope")
        if start_region not in ("", SINGLE_REGION):
            raise ValueError("Cross-room start requires a same-scene overlay")
        start_region, basis = SINGLE_REGION, SCOPE_NOTE
        overlay = {"scene_id": scene["metadata"]["scene_id"],
                   "coordinate_frame": scene["metadata"]["coordinate_frame"],
                   "length_unit": "metre", "scope_basis": basis,
                   "regions": [{"region_id": SINGLE_REGION, "region_type": "declared_scope"}],
                   "connections": [], "object_region_index": [
                       {"object_id": n["id"], "status": "assigned",
                        "region_id": SINGLE_REGION, "assignment_basis": "operator_declaration"}
                       for n in scene["nodes"]]}
    return {"nodes": scene["nodes"], "edges": files.read(scene["folder"] / FILES[1]),
            "overlay": overlay, "hashes": scene_identity(scene)}, start_region, basis


class FieldBackend:
    """Resolve the current explicit ID or the recorded V5 known-target binding.

    ``v5_bindings`` (visit_event_id -> V5 route binding) comes from the bound V4 job;
    each is re-validated against this snapshot's active nodes and labels. All other
    V3/V4 callbacks are the inner backend's."""
    def __init__(self, inner, basis, v5_bindings=None, *, dwell=None, folder=None):
        self.dwell, self.folder = dwell or {}, folder
        self.inner, self.basis = inner, basis
        self.v5_bindings = dict(v5_bindings or {})
        self.name, self.is_model = inner.name, inner.is_model

    def describe(self):
        return {**planner.backend_description(self.inner), "field_scope_basis": self.basis,
                "explicit_id_policy": "current visit only; source label must agree",
                "v5_known_target_bindings": bool(self.v5_bindings)}

    def bind_target(self, request):
        ordinal = request["visit"].get("ordinal", 1)
        if ordinal - 1 in self.dwell:
            previous = request["completed_symbolic_visits"][-1]
            seconds = self.dwell[ordinal - 1]
            end = time.monotonic() + seconds
            record = {"after_visit": previous["visit_event_id"], "seconds": seconds, "started_at": time.time()}
            path = self.folder / ("dwell_after_%03d.json" % (ordinal - 1))
            files.write(path.with_suffix(".started.json"), record)
            while True:
                if (self.folder / "v4_stop.json").exists():
                    raise ValueError("停留期间任务已停止。")
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, .1))
            files.write(path, {**record, "finished_at": time.time()})
        request = copy.deepcopy(request)
        request["object_index"]["room_assignment_basis"] = self.basis
        phrase = request["visit"]["phrase"]
        match = ID_RE.search(phrase)
        v5 = self.v5_bindings.get(request["visit"]["visit_event_id"])
        if match or v5:
            if match:
                oid = int(match[1] or match[2])
                label = planner.phrase_key(phrase[:match.start()].strip())
            else:
                oid, label = v5["object_id"], planner.phrase_key(phrase)
            if v5 and (v5["object_id"] != oid or v5["phrase"] != phrase):
                raise planner.SegmentStop("global_binding", "v5_route_binding_mismatch")
            row = next((r for r in request["object_index"]["rows"]
                        if r["object_id"] == oid and r.get("active", True) is True), None)
            if row is None or (label and label != planner.phrase_key(row["object_tag"])):
                raise planner.SegmentStop("global_binding", "explicit_id_label_mismatch")
            prior = request.get("same_task_prior_binding")
            if prior and prior["object_id"] != oid:
                raise planner.SegmentStop("global_binding", "revisit_referent_drift")
            region = row["region_id"] if row["region_status"] == "assigned" else None
            evidence = ("explicit user ID and source label" if match else
                        "V5 known target: " + v5["basis"])
            return {"visit_event_id": request["visit"]["visit_event_id"], "status": "bound",
                    "object_id": oid, "region_id": region, "candidate_object_ids": [],
                    "candidate_evidence": [], "evidence": evidence,
                    "clarification_question": None if region else "Which room is it in?"}
        return self.inner.bind_target(request)

    def decompose(self, segment, room):
        room["scope"] = self.basis
        return self.inner.decompose(segment, room)

    def bind_local_roles(self, segment, decomposition, room):
        room["scope"] = self.basis
        return self.inner.bind_local_roles(segment, decomposition, room)

    def match_skills(self, *args):
        return self.inner.match_skills(*args)


def prepare(scene, instruction, navigation_mode="single_goal", *, declared_single=False,
            overlay_path=None, start_region="", execution="simulated", v5_route=None,
            cable_task_id=None):
    if v5_route is not None:
        from .v5_task_route import check_known, route_visits
        visits = route_visits(v5_route, instruction)
        check_known(v5_route, visits, scene_identity(scene))
    else:
        visits = parse_instruction(instruction)
    if navigation_mode == "single_goal" and len(visits) != 1:
        raise ValueError("Use the ordered-goals tab for multiple visits")
    if execution not in ("simulated", "field_manual", "field_g1_619"):
        raise ValueError("Unsupported execution mode")
    data, start, basis = scene_for_run(scene, declared_single, overlay_path, start_region)
    folder = files.create_task(scene, instruction, navigation_mode, field_prompt=True)
    snapshot = folder / "scene"
    snapshot.mkdir()
    for name in FILES:
        (snapshot / name).write_bytes((scene["folder"] / name).read_bytes())
    files.write(snapshot / "overlay.json", data["overlay"])
    if scene_identity(files.load_scene(snapshot)) != scene_identity(scene):
        raise ValueError("Scene changed during snapshot; reload before a fresh task")
    files.write(folder / "v4_job.json",
                {"version": VERSION, "session_id": folder.name,
                 "scene_identity": scene_identity(scene), "scene": data,
                 "visits": visits, "original_instruction": instruction,
                 "start_region": start, "scope_basis": basis, "execution": execution,
                 "task_sha256": files.sha(folder / "task.json"),
                 "library_sha256": files.sha(DEFAULT_LIBRARY),
                 **({"cable_task_id": cable_task_id} if cable_task_id else {}),
                 **({"v5_route": v5_route} if v5_route is not None else {})})
    files.write(folder / "v4_inputs.json", {
        "v4_job_sha256": files.sha(folder / "v4_job.json"),
        "overlay_sha256": files.sha(snapshot / "overlay.json")})
    return folder


def run(folder, *, model_backend=None, faults=None, claim=True, field_observer=None):
    folder = Path(folder)
    if claim:
        from .api_planner import claim_folder
        claim_folder(folder)
    job = files.read(folder / "v4_job.json")
    try:
        anchor = files.read(folder / "v4_inputs.json")
        original = files.read(folder / "task.json")
        if "v5_route" in job:
            from .v5_task_route import check_known, route_visits
            expected = route_visits(job["v5_route"], original["instruction"])
        else:
            expected = parse_instruction(original["instruction"])
        if (anchor["v4_job_sha256"] != files.sha(folder / "v4_job.json")
                or anchor["overlay_sha256"] != files.sha(folder / "scene/overlay.json")
                or job["original_instruction"] != original["instruction"]
                or job["visits"] != expected
                or job["scene"]["nodes"] != files.read(folder / "scene/scene_graph.json")
                or job["scene"]["edges"] != files.read(folder / "scene/scene_graph_edges.json")
                or job["scene"]["overlay"] != files.read(folder / "scene/overlay.json")):
            raise ValueError("V4 job does not match its bound source snapshot")
        if (job["session_id"] != folder.name or
                job["task_sha256"] != files.sha(folder / "task.json") or
                job["scene_identity"] != scene_identity(files.load_scene(folder / "scene")) or
                job["library_sha256"] != files.sha(DEFAULT_LIBRARY)):
            raise ValueError("V4 input snapshot changed")
        task = {"record_id": folder.name, "scene_id": job["scene"]["overlay"]["scene_id"],
                "visits": job["visits"], "original_instruction": job["original_instruction"],
                "phrase_grammar": planner.room_plan.PHRASE_GRAMMAR_VERBATIM_SPAN}
        if job["execution"] in ("field_manual", "field_g1_619"):
            from . import v4_field_bridge as bridge
            name = {"field_manual": "FieldExecutor", "field_g1_619": "G1FieldExecutor"}
            executor = getattr(bridge, name[job["execution"]])(folder)
            observer = field_observer or bridge.FieldObserver(folder)
        elif job["execution"] == "simulated":
            executor = adapters.SimulatedExecutor(job["start_region"], faults)
            observer = adapters.SimulatedObserver(executor)
        else:
            raise ValueError("Unsupported execution mode")
        v5_bindings = None
        if "v5_route" in job:
            v5_bindings = check_known(job["v5_route"], job["visits"], job["scene_identity"])
        dwell = {}
        if job.get("v5_route", {}).get("origin") in (None, "navigation_task"):
            _, dwell = itinerary(original["instruction"])
        result = loop.run_task(
            task, job["scene"], FieldBackend(model_backend or planner.LocalBackend(),
                                            job["scope_basis"], v5_bindings,
                                            dwell=dwell, folder=folder),
            files.read(DEFAULT_LIBRARY), job["start_region"], folder / "v4",
            executor, observer, dispatch_registry=folder / "dispatch_claims")
        report = {"version": VERSION, "session_id": folder.name,
                  "scene_identity": job["scene_identity"], "execution": job["execution"],
                  "task_instruction": job["original_instruction"],
                  "v5_route": (job["v5_route"]["route"] if "v5_route" in job else None),
                  "v5_support_check": (job["v5_route"].get("support_check")
                                       if "v5_route" in job else None),
                  "task_status": result["task_status"], "stop": result["stop"],
                  "attempts": files.read(folder / "v4/task_memory.json")["attempts"],
                  "scope_basis": job["scope_basis"], "physical_arrival_verified": False,
                  "dispatchable": False, "root_is_not_a_plan": True}
    except Exception as exc:
        report = {"version": VERSION, "session_id": folder.name,
                  "scene_identity": job["scene_identity"], "execution": job["execution"],
                  "task_status": "stopped", "stop": {"reason": type(exc).__name__,
                                                     "detail": str(exc)},
                  "attempts": [], "dispatchable": False}
        # A launch/preflight failure must also have an engineering failure envelope.
        path = folder / "v4/engineering_plan.json"
        if not path.exists():
            files.write(path, {"plan": None, "usable_as_plan": False,
                              "artifact_completeness": "incomplete", "stop": report["stop"]})
    files.write(folder / "v4_summary.json", report)
    return report


def accepts_result(folder, scene, report):
    return (folder is not None and report.get("session_id") == Path(folder).name
            and report.get("scene_identity") == scene_identity(scene))


def summary_text(report):
    lines = ["V4 · " + report["execution"] + " · " + report["task_status"],
             "现场状态未独立测量；模拟结论不是现场到达。根摘要不可作为发送队列。",
             "范围：" + report.get("scope_basis", "unknown")]
    if report.get("v5_route"):
        lines.append("V5 路由：" + report["v5_route"])
    if (report.get("v5_support_check") or {}).get("requested"):
        lines.append("承托关系：未核验（只到达目标碗本身；图中关系仅为未核验标注）。")
    for a in report["attempts"]:
        lines.append("%s / %s / target %s / %s" % (
            a["node_id"], a["visit_event_id"], a["target"],
            a["result"]["conclusion"]))
    if report.get("stop"):
        lines.append("停止：" + json.dumps(report["stop"], ensure_ascii=False))
    return "\n".join(lines)
