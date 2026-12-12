"""Field-console V5 task routing. No Tk, socket, robot or model code here.

Every task typed into the single task box is classified here before anything runs,
following the released V5 runner's own order (``runner.run``): a target that names
an active scene instance is a *known target* and goes straight to V4 navigation;
an unknown bowl can be searched with HUME/V5, optionally by color. Anything else is refused with
guidance, so an arbitrary unknown object is never treated as a white bowl.

Routes
  known_targets       one or more ordered visits, with or without ``(ID n)``.
                      With an ID: the active node, label must agree. Without: the
                      V5 exact (case/punctuation-insensitive) label rule, unique
                      among active nodes. Each binding is recorded in the V4 job and
                      enforced again by ``v4_field_runner.FieldBackend``.
  white_bowl_tabletop the released explicit tabletop search: V5 table inventory,
                      at most 5 rounds, manual or automatic table inspection.
  white_bowl_open     unrestricted white-bowl search: open active-node inventory
                      (the corrected 10-station QA variant), at most 5 rounds,
                      manual operator observation only (the automatic inspection
                      contract covers table surfaces only).
"""
import copy
import re

from . import hume_field_session as hume, v4_field_runner as runner
from ..room_recursive import segment_planner_v3 as planner

VERSION = "field_v5_task_route_20261211"
KNOWN, TABLETOP, OPEN = "known_targets", "white_bowl_tabletop", "white_bowl_open"
BOWL_TABLETOP, BOWL_OPEN = "bowl_tabletop", "bowl_open"
SEARCH_ROUTES = (TABLETOP, OPEN, BOWL_TABLETOP, BOWL_OPEN)
TABLE_WORDS = re.compile(r"\btables?\b|\btable[\s-]?tops?\b|\btabletops?\b|桌", re.I)
SEARCH_WORDS = re.compile(
    r"\b(find|locate|look for|search|where|which)\b|找|搜|寻找|在哪|有没有", re.I)

# Source-frame review used by the corrected 10-station QA run
# (v5_619_validation, blind_search_619.correct_map). It applies only to this exact
# 619 graph revision and only to the search inventory copy; V4 navigation and the
# source files keep the original labels.
REVIEWED_619_GRAPH = "4f79f1b86ad3335f7a100b65987ad0d4017bea0b78f46deec97d4c31652e1174"
ALIASES_619 = {188: 179}
FLOOR_PATCHES_619 = (212, 255, 351, 130)


class RouteRefused(ValueError):
    """The task cannot run as typed; the message tells the operator what to change."""


class ChoiceRequired(RouteRefused):
    def __init__(self, phrase, rows):
        self.phrase = phrase
        self.key = planner.phrase_key(phrase)
        self.rows = tuple(sorted(rows, key=lambda row: row["id"]))
        ids = ", ".join(str(n["id"]) for n in self.rows)
        super().__init__(f"有多个“{phrase}”候选（ID {ids}），请选择一个。")


def _chosen(phrase, rows, choices):
    key = planner.phrase_key(phrase)
    if key not in choices:
        raise ChoiceRequired(phrase, rows)
    for node in rows:
        if node["id"] == choices[key]:
            return node
    raise RouteRefused("所选物体已不在当前候选范围，请重新提交任务。")


def _active(scene):
    return [n for n in scene["nodes"] if n.get("active", True) is True]


def _label_matches(scene, phrase):
    key = planner.phrase_key(phrase)
    return [n for n in _active(scene) if planner.phrase_key(n.get("object_tag", "")) == key]


def _bind(scene, phrase, choices):
    """V5 known-target rule for one visit phrase -> binding dict or refusal reason."""
    match = runner.ID_RE.search(phrase)
    if match:
        oid = int(match[1] or match[2])
        label = phrase[:match.start()].strip()
        node = next((n for n in _active(scene) if n["id"] == oid), None)
        if node is None:
            return None, f"ID {oid} 不是当前场景中的活动物体。"
        if label and planner.phrase_key(label) != planner.phrase_key(node["object_tag"]):
            return None, (f"ID {oid} 的场景标签是“{node['object_tag']}”，与任务里的"
                          f"“{label}”不一致。")
        return {"object_id": oid, "object_tag": node["object_tag"],
                "basis": "explicit_id_with_source_label"}, None
    rows = _label_matches(scene, phrase)
    if len(rows) == 1 and planner.phrase_key(phrase) not in choices:
        return {"object_id": rows[0]["id"], "object_tag": rows[0]["object_tag"],
                "basis": "unique_exact_source_label"}, None
    if rows:
        node = _chosen(phrase, rows, choices)
        return {"object_id": node["id"], "object_tag": node["object_tag"],
                "basis": "operator_clarification"}, None
    return None, "missing"


ANY_ID = re.compile(r"(?:\bID|编号)\s*[:#]?\s*(\d+)", re.I)
SUPPORT_WORDS = re.compile(
    r"\bsupport|\bsurfaces?\b|\bon (?:a|the|which|what) |\btable|承托|支撑|放在|桌", re.I)


def _known_bowl_route(text, scene, node, basis):
    """V5 runner order: a white bowl already in the scene is navigated to, not searched.

    Navigation reaches the bowl instance only. If the task also asks which surface
    supports it, that relation is reported as *not verified*; source edges are listed
    as unverified annotations, never as a verified support."""
    phrase = f"{node['object_tag'].strip()} (ID {node['id']})"
    planner.room_plan._check_phrase(phrase, planner.room_plan.PHRASE_GRAMMAR_VERBATIM_SPAN)
    target = hume.bowl_target(text)
    origin = "white_bowl_known_in_scene" if target == "white bowl" else "bowl_known_in_scene"
    route = {"version": VERSION, "route": KNOWN, "origin": origin, "target": target,
             "original_instruction": text, "visits": [phrase],
             "bindings": [{"visit_event_id": "visit_001", "phrase": phrase,
                           "object_id": node["id"], "object_tag": node["object_tag"],
                           "basis": basis}],
             "scene_identity": runner.scene_identity(scene), "support_check": None}
    if SUPPORT_WORDS.search(text):
        edges = runner.files.read(scene["folder"] / runner.FILES[1])
        route["support_check"] = {
            "requested": True, "verified": False,
            "source_relation_annotations_unverified": [
                e for e in edges if node["id"] in (e.get("source"), e.get("target"))],
            "note": "Arrival at the bowl does not verify its supporting surface; the "
                    "source relations listed are unverified annotations."}
    return route


def _search(text, scene, kind, choices):
    target = hume.bowl_target(text)
    known = [n for n in _active(scene) if matches_bowl(n.get("object_tag", ""), target)]
    if len(known) > 1 or planner.phrase_key(target) in choices:
        return _known_bowl_route(text, scene, _chosen(target, known, choices), "operator_clarification")
    if known:
        return _known_bowl_route(text, scene, known[0], "known_target_label_v5_runner")
    if target != hume.TARGET:
        kind = BOWL_OPEN if kind == OPEN else BOWL_TABLETOP
    return {"version": VERSION, "route": kind, "original_instruction": text,
            "target": target, "max_rounds": hume.MAX_ROUNDS,
            "scene_identity": runner.scene_identity(scene)}


def matches_bowl(label, target):
    key = planner.phrase_key(label).removesuffix("s")
    return key == target or (target == "bowl" and key.endswith(" bowl"))


def _search_with_id(text, scene, ids):
    """A white-bowl query carrying an explicit ID is never a model-chosen search."""
    if len(set(ids)) != 1:
        raise RouteRefused("找碗时只能写一个 ID（碗本身的 ID）。")
    oid = ids[0]
    node = next((n for n in _active(scene) if n["id"] == oid), None)
    if node is None:
        raise RouteRefused(f"ID {oid} 不是当前场景中的活动物体。")
    if matches_bowl(node.get("object_tag", ""), hume.bowl_target(text)):
        return _known_bowl_route(text, scene, node, "explicit_id_with_source_label")
    raise RouteRefused(
        f"ID {oid} 是“{node['object_tag']}”，不是{hume.target_label(hume.bowl_target(text))}。V5 搜索的锚点由模型提出，不接受预先指定；"
        f"只导航请写：Navigate to the {node['object_tag']} (ID {oid}).；"
        f"要搜索请去掉 ID：Find the {hume.bowl_target(text)}.")


def _field_visits(visits):
    task = {"visits": visits, "original_instruction": "",
            "phrase_grammar": planner.room_plan.PHRASE_GRAMMAR_VERBATIM_SPAN}
    return runner.loop.task_skeleton(task, None)["skeleton"]["visits"]


def classify(text, scene, *, choices=None):
    """Return the route document for ``text``; raise RouteRefused with guidance."""
    choices = choices or {}
    if not text.strip():
        raise RouteRefused("请输入任务。")
    if hume.same_task(text):
        ids = [int(m) for m in ANY_ID.findall(text)]
        if ids:
            return _search_with_id(text, scene, ids)
        return _search(text, scene, TABLETOP if TABLE_WORDS.search(text) else OPEN, choices)
    try:
        visits = runner.parse_instruction(text)
    except ValueError as exc:
        if SEARCH_WORDS.search(text):
            raise RouteRefused("V5 支持寻找碗（可指定颜色）；其他物体请用"
                               "场景中已有的标签或 ID 导航，例如：Navigate to the sofa (ID 174).")
        raise RouteRefused(str(exc)) from None
    skeleton = _field_visits(visits)
    bindings, problems = [], []
    for number, (visit, phrase) in enumerate(zip(skeleton, visits), 1):
        binding, reason = _bind(scene, phrase, choices)
        if binding is None and reason == "missing" and (matches_bowl(phrase, "bowl") and hume.bowl_target(phrase) == planner.phrase_key(phrase)):
            if len(visits) == 1:
                # "Navigate to the white bowl": unknown in the scene -> V5 search.
                return _search(text, scene, OPEN, choices)
            reason = "白碗不在场景图中，需要先单独搜索：Find the white bowl."
        elif binding is None and reason == "missing":
            reason = (f"场景中没有标签为“{phrase}”的活动物体；V5 未知目标搜索目前支持寻找碗。"
                      "请改用场景标签或 ID。")
        if binding is None:
            problems.append(f"第 {number} 站：{reason}")
            continue
        bindings.append({"visit_event_id": visit["visit_event_id"], "phrase": phrase, **binding})
    if problems:
        raise RouteRefused("\n".join(problems))
    by_visit = {b["visit_event_id"]: b for b in bindings}
    for visit, row in zip(skeleton, bindings):
        # A revisit must name the same instance as its first visit (V4 also checks this).
        first = visit.get("first_visit_event_id")
        if first and by_visit[first]["object_id"] != row["object_id"]:
            raise RouteRefused(f"“{row['phrase']}”前后绑定到不同物体，请统一 ID。")
    return {"version": VERSION, "route": KNOWN, "origin": "navigation_task",
            "original_instruction": text, "visits": visits, "bindings": bindings,
            "scene_identity": runner.scene_identity(scene), "support_check": None}


def route_visits(route, instruction):
    """Visits a V4 job runs for this route; always tied to the operator's own text."""
    if route.get("original_instruction") != instruction:
        raise ValueError("V5 route belongs to another task text")
    if route.get("origin") in ("white_bowl_known_in_scene", "bowl_known_in_scene"):
        return list(route["visits"])
    return runner.parse_instruction(instruction)


def check_known(route, visits, scene_identity):
    """Validate a stored known-target route against the V4 job it is bound to."""
    if (route.get("route") != KNOWN or route.get("visits") != visits
            or route.get("scene_identity") != scene_identity):
        raise ValueError("V5 route does not match this V4 job")
    ids = [v["visit_event_id"] for v in _field_visits(visits)]
    if [b["visit_event_id"] for b in route["bindings"]] != ids:
        raise ValueError("V5 route must bind every visit in order")
    return {b["visit_event_id"]: b for b in route["bindings"]}


def search_scene(data, route):
    """Search-inventory copy of the run scene and the inventory function for ``route``.

    Returns (scene_copy, inventory_fn or None, review record). ``None`` keeps the
    V5 table inventory unchanged (tabletop route)."""
    if route in (TABLETOP, BOWL_TABLETOP):
        return data, None, None
    scene = copy.deepcopy(data)
    review = {"applied": False, "source": "v5_619_validation corrected 10-station run"}
    if scene["hashes"].get("graph_hash") == REVIEWED_619_GRAPH:
        nodes = {n["id"]: n for n in scene["nodes"]}
        for alias, canonical in ALIASES_619.items():
            nodes[alias].update(active=False, alias_of=canonical)
        for oid in FLOOR_PATCHES_619:
            nodes[oid].update(object_tag="floor", possible_tags=["wooden floor"],
                              caption="A section of the wooden floor.")
        review.update(applied=True, inactive_aliases=ALIASES_619,
                      relabelled_floor=list(FLOOR_PATCHES_619))
    return scene, open_inventory, review


def open_inventory(scene, search):
    """Every active node with a label and a non-degenerate box is an anchor.

    ``search`` is the configured V5 ``search`` module (its Anchor and regions)."""
    regions, _, mentions = search.inventory(scene)
    anchors = tuple(search.Anchor(n["id"], n["object_tag"], regions[n["id"]])
                    for n in _active(scene)
                    if n["id"] in regions and str(n.get("object_tag", "")).strip()
                    and len(n.get("bbox_center") or []) == 3
                    and len(n.get("bbox_extent") or []) == 3 and min(n["bbox_extent"]) > 0)
    return regions, anchors, mentions


def navigation_phrase(scene, anchor_id):
    """Original source label for V4 (the review copy may relabel); ID-only if unusual."""
    node = next(n for n in scene["nodes"] if n["id"] == anchor_id)
    tag = str(node.get("object_tag", "")).strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9 \-]*", tag):
        return f"{tag} (ID {anchor_id})"
    return f"ID {anchor_id}"
