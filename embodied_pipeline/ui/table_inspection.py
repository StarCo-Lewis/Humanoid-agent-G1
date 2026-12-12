"""619 table-target-verify.v0. Site owns the camera and the independent settle signal."""
import base64
import hashlib
import json
import math
import os
import time
import uuid
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Protocol

from . import field_backend as files
from .v4_field_bridge import bound, channel, check, publish

SCHEMA = "table-target-verify.v0"
AUTO = "automatic_table_inspection"
BOUND = ("session_id", "hypothesis_id", "anchor_id", "command_id", "request_id",
         "robot_id", "map_version", "viewpoint_id")
STATUS = {"present": "success", "absent": "failure", "uncertain": "uncertain"}


class StopUnconfirmed(RuntimeError):
    """Site adapter cannot confirm a pending operation stopped. End the search."""


class StationIO(Protocol):
    """Synchronous, bounded read-only operations owned by the unique site host."""
    def station(self, scene_sha256, table_id): ...
    # A settled(request, timeout=...) method is optional for the legacy settled trigger.
    def capture(self, request, *, timeout): ...


class TableVision:
    def inspect(self, jpeg, request):
        color = request.get("target_object", {"color": "white"}).get("color")
        target = f"{color} bowl" if color else "bowl of any color"
        instructions = (
            "Inspect the supplied head-camera image. Identify the tabletop matching "
            "the calibrated view description given below. Return JSON only with "
            "target_on_table (present, absent, unknown), view_matches (boolean), "
            f"clear_entire_table (boolean). Present requires a recognizable {target} "
            "resting on that same table. Another table, ambiguous identity, unclear "
            "support or requested attributes, or indistinguishable objects imply unknown. "
            "If a possible portion is off-screen, occluded, reflective or too small "
            "to inspect, clear_entire_table is false. Calibrated view description: "
            + request["view_description"])
        image = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        body = {"model": self.model, "temperature": 0, "max_tokens": 256,
                "messages": [{"role": "user", "content": [{"type": "text", "text": instructions},
                    {"type": "image_url", "image_url": {"url": image}}]}]}
        return self.complete(body)


class LocalVision(TableVision):
    """OpenAI-compatible local vision server. Send JPEGs only to loopback."""
    def __init__(self, model, port):
        self.model, self.port = model, port

    def check_model(self):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            connection.request("GET", "/v1/models")
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"视觉服务返回 HTTP {response.status}，无法核对模型列表")
            raw = response.read(131073)
            if len(raw) > 131072:
                raise ValueError("视觉服务返回的模型列表过大")
            if self.model not in [m["id"] for m in json.loads(raw)["data"]]:
                raise ValueError(f"本机视觉服务没有列出模型 {self.model}")
        except OSError as exc:
            raise ValueError(f"无法连接本机视觉服务 127.0.0.1:{self.port}：{exc}") from exc
        finally:
            connection.close()

    def complete(self, body):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request("POST", "/v1/chat/completions", json.dumps(body),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"local vision HTTP {response.status}")
            raw = response.read(131073)
            if len(raw) > 131072:
                raise ValueError("oversize vision response")
            return json.loads(raw)["choices"][0]["message"]["content"]
        finally:
            connection.close()


class DashScopeVision(TableVision):
    def __init__(self, key, model):
        self._key = key
        self.model = model

    def complete(self, body):
        from embodied_pipeline.skill_gap_agent.transport import send_request
        endpoint = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        body["response_format"] = {"type": "json_object"}
        body["enable_thinking"] = False
        status, _, raw, _, error = send_request(endpoint, body, self._key, 30)
        if error or status != 200:
            raise ValueError(f"在线千问视觉调用失败：{error or ('HTTP ' + str(status))}")
        if len(raw) > 131072:
            raise ValueError("在线千问视觉响应过大")
        content = json.loads(raw)["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("在线千问没有返回桌检结论")
        return content


def load_station_lookup():
    station_path = os.environ.get("V5_TABLE_STATIONS")
    if not station_path:
        raise ValueError("请设置 V5_TABLE_STATIONS，指向本次地图的已核对桌面观察位 JSON")
    try:
        stations = json.loads(Path(station_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError("无法读取 V5_TABLE_STATIONS，请检查桌面观察位 JSON 文件") from exc
    if not isinstance(stations, list) or not stations or not all(isinstance(s, dict) for s in stations):
        raise ValueError("桌面观察位文件应包含非空列表")

    def station(scene, anchor):
        matches = [s for s in stations if s.get("scene_sha256") == scene and s.get("anchor_id") == anchor]
        if len(matches) != 1:
            raise ValueError(f"当前地图没有唯一的已核对桌面观察位 ID {anchor}")
        return matches[0].copy()

    return station


def configured(spec=None, model=None, port=None, *, cloud_key=None):
    """A trusted local site adapter factory, configured when the field team supplies it."""
    from importlib import import_module
    spec = os.environ.get("V5_TABLE_SITE_ADAPTER", "") if spec is None else spec
    model = (os.environ.get("V5_TABLE_VISION_MODEL", "") if model is None else model).strip()
    module, sep, factory = spec.strip().partition(":")
    issues = []
    if not module or not sep or not factory.isidentifier() or not all(s.isidentifier() for s in module.split(".")):
        issues.append("现场采图适配器：请填已安装的 Python 模块:工厂函数")
    if cloud_key is None:
        if not model:
            issues.append("视觉模型：请填本机视觉服务已加载的模型 ID")
        try:
            port = int(os.environ.get("V5_TABLE_VISION_PORT", "8000") if port is None else port)
            if not 1 <= port <= 65535:
                raise ValueError()
        except (ValueError, TypeError):
            issues.append("视觉端口：请输入 1 到 65535 的整数")
    else:
        if not cloud_key.strip():
            issues.append("在线千问视觉：请在「设置」填写北京地域 Qwen 密钥，或设置 DASHSCOPE_API_KEY")
        if not model:
            issues.append("在线模型：请填写支持图片输入的百炼模型 ID")
    if issues:
        raise ValueError("请在「桌面观察 → 自动桌面检查」补全：" + "；".join(issues))
    try:
        create = getattr(import_module(module), factory)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f"客户端 Python 无法加载现场采图适配器 {spec}：{exc}") from exc
    if not callable(create):
        raise ValueError(f"现场采图工厂 {spec} 不可调用")
    site = create()
    trigger = os.environ.get("V5_TABLE_CAPTURE_TRIGGER", "arrived")
    required = ("station", "capture", "settled") if trigger == "settled" else ("station", "capture")
    if not all(callable(getattr(site, name, None)) for name in required):
        raise ValueError("现场适配器需要提供：" + ", ".join(required))
    vision = LocalVision(model, port) if cloud_key is None else DashScopeVision(cloud_key.strip(), model)
    return Inspection(site, vision, trigger=trigger)


def vector(v):
    return (isinstance(v, (list, tuple)) and len(v) == 3 and
            all(type(x) in (float, int) and math.isfinite(x) for x in v))


def within(actual, expected, tolerances):
    if not all(vector(v) for v in (actual, expected, tolerances)) or min(tolerances) < 0:
        return False
    dx, dy, angle = (a - b for a, b in zip(actual, expected))
    return all(abs(d) <= t for d, t in zip((dx, dy, math.remainder(angle, 2*math.pi)), tolerances))


MAX_TABLE_VIEWS = 3


def next_station(initial, visited):
    """Choose an unused, navigation-validated base position on the same map/table."""
    for point in initial.get("alternate_stations", ()):
        if (not isinstance(point, dict)
                or any(point.get(k) != initial[k] for k in
                       ("anchor_id", "robot_id", "map_version", "scene_sha256"))
                or point.get("validation") not in ("navigation_validated", "operation_validated")
                or not isinstance(point.get("viewpoint_id"), str) or not point["viewpoint_id"].strip()
                or not isinstance(point.get("view_description"), str) or not point["view_description"].strip()
                or not vector(point.get("expected_pose_xy_yaw"))
                or not vector(point.get("pose_tolerance_xy_yaw"))
                or min(point["pose_tolerance_xy_yaw"]) < 0):
            continue
        # Disjoint XY tolerance boxes; changing yaw alone never qualifies.
        if all(point["viewpoint_id"] != old["viewpoint_id"] and any(
            abs(point["expected_pose_xy_yaw"][i] - old["expected_pose_xy_yaw"][i]) >
            point["pose_tolerance_xy_yaw"][i] + old["pose_tolerance_xy_yaw"][i]
            for i in (0, 1)) for old in visited):
            return point
    return None


class ArrivalObserver:
    mode, source = "independent_settle", "site_settled_pose"

    def __init__(self, inspection, folder, station):
        self.inspection, self.folder, self.station = inspection, folder, station
        self.receipt = None

    def observe(self, command):
        directory = channel(self.folder, command)
        terminal = check(files.read(directory / "terminal.json"), command)
        if terminal["status"] != "succeeded":
            return None
        sent = check(files.read(directory / "sent.json"), command)
        if sent["request_id"] != terminal["request_id"]:
            raise ValueError("foreign terminal")
        req = dict(self.station, command_id=command["command_id"], request_id=sent["request_id"])
        settled = self.inspection.site.settled(dict(req), timeout=10)
        received = time.monotonic()
        if isinstance(settled, dict) and settled.get("status") == "stop_unconfirmed":
            raise StopUnconfirmed("settle operation stop unconfirmed")
        publish(directory / "settled.json", {"request": req, "receipt": settled,
                                             "received_settled_mono_s": received})
        if (not isinstance(settled, dict) or any(settled.get(k) != req[k] for k in BOUND)
                or settled.get("settled_confirmed") is not True
                or settled.get("independent_of_executor") is not True
                or not within(settled.get("final_pose_xy_yaw"), req["expected_pose_xy_yaw"],
                              req["pose_tolerance_xy_yaw"])
                or not within(settled.get("final_pose_xy_yaw"), sent.get("approved_pose_xy_yaw"),
                              req["pose_tolerance_xy_yaw"])):
            return None
        self.receipt = dict(req, received_settled_mono_s=received,
                            final_pose_xy_yaw=settled["final_pose_xy_yaw"])
        return bound(command, observation_id=uuid.uuid4().hex, observed_at=time.time(),
                     source=self.source, synthetic=self.inspection.synthetic,
                     independent_of_executor=True, robot_region_id=settled.get("region_id"),
                     near_object_ids=settled.get("near_object_ids"))


class ArrivedCaptureObserver:
    """Capture on the correlated terminal, before V4 asks for independent evidence."""
    mode, source = "arrived_capture", "site_camera_after_arrived"

    def __init__(self, inspection, folder, station, round_dir):
        self.inspection, self.folder = inspection, folder
        self.station, self.round_dir = station, round_dir
        self.first_result = self.receipt = None

    def observe(self, command):
        directory = channel(self.folder, command)
        terminal = check(files.read(directory / "terminal.json"), command)
        if terminal["status"] != "succeeded":
            return None
        sent = check(files.read(directory / "sent.json"), command)
        rid = sent["request_id"]
        result = terminal.get("g1_classification") or {}
        if (not rid or terminal.get("request_id") != rid or result.get("request_id") != rid
                or result.get("code") != "arrived" or result.get("terminal") is not True):
            return None
        self.receipt = dict(self.station, command_id=command["command_id"], request_id=rid,
                            capture_trigger="arrived", received_arrived_mono_s=time.monotonic(),
                            physical_stop_confirmed=None, approved_pose_xy_yaw=sent["approved_pose_xy_yaw"])
        pending = dict(self.receipt, v4_session=self.folder.name)
        # Exclusive mkdir is the per-round claim. A repeated terminal cannot issue another capture.
        first_dir = self.round_dir / "inspection-01"
        first_dir.mkdir()
        self.first_result = self.inspection.attempt(first_dir, pending, self.receipt)
        evidence = self.first_result.get("camera_arrival")
        if not evidence:
            return None
        return bound(command, observation_id=self.first_result["observation_id"],
                     observed_at=time.time(), source=self.source, synthetic=self.inspection.synthetic,
                     independent_of_executor=True, robot_region_id=evidence["region_id"],
                     near_object_ids=evidence["near_object_ids"])


class Inspection:
    def __init__(self, site, vision, *, synthetic=False, trigger="arrived"):
        if trigger not in ("arrived", "settled"):
            raise ValueError("V5_TABLE_CAPTURE_TRIGGER must be arrived or settled")
        self.trigger = trigger
        self.target = "white bowl"
        self.site, self.vision, self.synthetic = site, vision, synthetic
        self.sequences, self.calls, self.resources = {}, set(), set()
        self.count = 0

    def arrival(self, folder, scene_hash, anchor, round_dir, *, station=None):
        hypothesis = round_dir.parent if station is not None else round_dir
        if station is None:
            station = self.site.station(scene_hash, anchor.id)
        if (station.get("anchor_id") != anchor.id or station.get("scene_sha256") != scene_hash
                or not all(isinstance(station.get(k), str) and station[k].strip()
                           for k in ("robot_id", "map_version", "viewpoint_id", "view_description"))
                or not vector(station.get("expected_pose_xy_yaw"))
                or not vector(station.get("pose_tolerance_xy_yaw"))
                or min(station["pose_tolerance_xy_yaw"]) < 0):
            raise ValueError("missing calibrated station for the current map/table")
        req = dict(station, session_id=hypothesis.parent.name, hypothesis_id=hypothesis.name)
        if self.trigger == "arrived":
            return ArrivedCaptureObserver(self, folder, req, round_dir)
        return ArrivalObserver(self, folder, req)

    def attempt(self, directory, pending, settled, previous=None):
        self.count += 1
        requested = time.monotonic()
        req = dict(settled, capture_request_id=uuid.uuid4().hex, requested_mono_s=requested,
                   previous_frame=previous, target_object={"label": "bowl", "color": self.target.removesuffix(" bowl") if self.target != "bowl" else None})
        refs = {k: pending[k] for k in ("request_id", "command_id")}
        result = dict(schema_version=SCHEMA, **pending, table_object_id=pending["anchor_id"],
                      inspection_attempt=self.count, synthetic=self.synthetic,
                      provenance=AUTO, observation_id=uuid.uuid4().hex, verdict="uncertain",
                      proposition_only=True, allows_3d_object_binding=False, evidence_refs=refs,
                      retry_available=False, frame=None, checks={})
        publish(directory / "request.json", req)
        try:
            on_arrived = req.get("capture_trigger") == "arrived"
            received_key = "received_arrived_mono_s" if on_arrived else "received_settled_mono_s"
            if (any(settled.get(k) != pending[k] for k in ("session_id", "hypothesis_id",
                    "request_id", "command_id", "anchor_id"))
                    or requested < settled[received_key]):
                raise ValueError("uncorrelated settle receipt")
            try:
                frame, jpeg = self.site.capture(dict(req), timeout=10)
            except TimeoutError as exc:
                raise StopUnconfirmed("capture timed out without a confirmed stop") from exc
            publish(directory / "capture.json", frame)
            if frame.get("status") == "stop_unconfirmed":
                raise StopUnconfirmed("capture operation stop unconfirmed")
            if any(frame.get(k) != req[k] for k in (*BOUND, "capture_request_id")):
                raise ValueError("frame belongs to another request or station")
            proof = frame.get("provider_frame_proof") or {}
            seq, scope = proof.get("frame_seq"), proof.get("frame_seq_scope")
            call, resource = frame.get("call_id"), frame.get("resource_id")
            digest = hashlib.sha256(jpeg).hexdigest()
            if not (isinstance(jpeg, bytes) and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")
                    and frame.get("sha256") == digest and all(isinstance(v, str) and v.strip() for v in (call, resource))
                    and call not in self.calls and resource not in self.resources):
                raise ValueError("missing, duplicate or invalid capture resource")
            refs.update(observe_call_id=call, resource_id=resource, sha256=digest)
            self.calls.add(call)
            self.resources.add(resource)
            (directory / "head.jpg").write_bytes(jpeg)
            if (on_arrived and frame.get("freshness_evidence_level") in
                    ("host_order_and_dedup_only", "coral_advancing_frame")
                    and getattr(self.site, "preview_unverified_image", False)):
                # An attributable JPEG can be interpreted, even when the camera
                # cannot attest when or at which viewpoint it was exposed.
                raw = self.vision.inspect(jpeg, req)
                (directory / "vision_raw.txt").write_text(raw, encoding="utf-8")
                result["raw_model_response_path"] = str(directory / "vision_raw.txt")
                opinion = json.loads(raw)
                if isinstance(opinion, dict):
                    result["unverified_image_reading"] = {k: opinion.get(k) for k in
                        ("target_on_table", "view_matches", "clear_entire_table")}
                if frame["freshness_evidence_level"] == "coral_advancing_frame":
                    raise ValueError("CORAL 图片已判读，缺少独立站位和拍摄时刻核验，结果仅供参考")
                raise ValueError("图片已判读；旧版 observe 回件缺少到站后新帧和独立站位证据")
            timestamp = proof.get("captured_at")
            if (frame.get("freshness_evidence_level") != "provider_post_settled_verified"
                    or proof.get("post_settled_verified") is not True
                    or proof.get("buffer_flushed") is not True or not proof.get("timestamp_source")
                    or type(timestamp) not in (float, int) or not math.isfinite(timestamp)
                    or not isinstance(scope, str) or not scope or type(seq) is not int
                    or seq <= self.sequences.get((req["robot_id"], scope), -1)
                    or (previous and scope != previous["scope"])):
                raise ValueError("no proven new post-settle frame")
            if on_arrived:
                # A controller result alone cannot attest pose, proximity, or a physical stop.
                pose = frame.get("final_pose_xy_yaw")
                region, nearby = frame.get("region_id"), frame.get("near_object_ids")
                if (frame.get("independent_of_executor") is not True
                        or not within(pose, req["expected_pose_xy_yaw"], req["pose_tolerance_xy_yaw"])
                        or not within(pose, req["approved_pose_xy_yaw"], req["pose_tolerance_xy_yaw"])
                        or not isinstance(region, str) or not region or not isinstance(nearby, list)
                        or not all(type(v) is int for v in nearby) or req["anchor_id"] not in nearby):
                    raise ValueError("capture received; independent station evidence unavailable")
                result["camera_arrival"] = {"region_id": region, "near_object_ids": nearby}
            self.sequences[req["robot_id"], scope] = seq
            result["frame"] = {"scope": scope, "seq": seq}
            raw = self.vision.inspect(jpeg, req)
            (directory / "vision_raw.txt").write_text(raw, encoding="utf-8")
            result["raw_model_response_path"] = str(directory / "vision_raw.txt")
            verdict = json.loads(raw)
            identity = frame.get("table_correspondence_verified") is True and verdict.get("view_matches") is True
            full = (req.get("full_coverage_preverified") is True and frame.get("coverage") == "full"
                    and verdict.get("clear_entire_table") is True)
            visible = verdict.get("target_on_table")
            result["checks"] = dict(identity=identity, full_coverage=full, target_on_table=visible,
                                    freshness_evidence_level=frame["freshness_evidence_level"],
                                    nav_pose_and_map_verified=True,
                                    freshness_verified_post_settled=True)
            if identity and visible == "present":
                result.update(verdict="present", reason=f"{self.target} visibly supported by the identified tabletop")
            elif identity and full and visible == "absent":
                result.update(verdict="absent", reason=f"verified full view of the identified tabletop without a {self.target}")
            else:
                result["reason"] = "table identity, support, or view coverage is inconclusive"
                result["retry_available"] = True
        except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            result["reason"] = str(exc)
        result["hume_status"] = STATUS[result["verdict"]]
        publish(directory / "verdict.json", result)
        return result
