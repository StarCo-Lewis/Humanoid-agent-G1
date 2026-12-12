"""Translate the existing 619 host's observe completion into a V5 camera receipt.

A site factory supplies station lookup, the existing host's dispatch-and-wait
callback, and its resource reader. No second device connection is opened here.
"""
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from time import monotonic
from urllib.parse import quote

from .table_inspection import BOUND, load_station_lookup


class UnitreeObserveSite:
    preview_unverified_image = True

    def __init__(self, station, observe, read_resource):
        self.station = station
        self.observe = observe
        self.read_resource = read_resource

    def capture(self, request, *, timeout):
        deadline = monotonic() + timeout
        # The callback returns the ID from dispatch separately from the journal
        # event. Provider arguments stay empty; V5 trip context stays host-side.
        call_id, event = self.observe("state.unitree.observe", {}, dict(request), timeout=timeout)
        receipt, jpeg, metadata = self.read_head(call_id, event, deadline)
        receipt.update({k: request[k] for k in (*BOUND, "capture_request_id")})
        evidence = metadata.get("v5_table_evidence")
        if isinstance(evidence, dict) and all(evidence.get(k) == request[k]
                for k in ("request_id", "anchor_id", "viewpoint_id", "capture_request_id")):
            for k in ("freshness_evidence_level", "provider_frame_proof", "independent_of_executor",
                      "final_pose_xy_yaw", "region_id", "near_object_ids", "coverage",
                      "table_correspondence_verified"):
                if k in evidence:
                    receipt[k] = evidence[k]
        return receipt, jpeg

    def read_head(self, call_id, event, deadline):
        if (not isinstance(call_id, str) or not call_id or event.get("call_id") != call_id
                or event.get("source") != "state.unitree.observe"
                or event.get("event_type") != "tool_finished"):
            raise ValueError("未收到本次 observe 调用的完成回件")
        payload = event["payload"]
        if payload.get("status") != "completed" or payload.get("error"):
            raise ValueError("observe 调用没有成功完成")
        refs = payload["result"]["resource_refs"]
        heads = [r for r in refs if r.get("media_type") == "image/jpeg"
                 and (r.get("metadata") or {}).get("camera") == "head"]
        if len(heads) != 1 or not heads[0].get("id"):
            raise ValueError("observe 回件缺少唯一的头部 JPEG 资源")
        ref = heads[0]
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("observe 读取回件超时")
        jpeg = self.read_resource(ref["id"], timeout=remaining)
        digest = sha256(jpeg).hexdigest()
        if ref.get("uri") != "blob:" + digest:
            raise ValueError("observe JPEG 与回件摘要不一致")
        receipt = dict(call_id=call_id, resource_id=ref["id"], sha256=digest,
                       freshness_evidence_level="host_order_and_dedup_only")
        return receipt, jpeg, ref["metadata"]


def create_site():
    """Windows client for the existing host via a loopback SSH forward."""
    station = load_station_lookup()
    token = os.environ.get("PRIMITIVE_DESKTOP_TOKEN")
    if not token:
        raise ValueError("请配置与 619 Agent 宿主一致的 PRIMITIVE_DESKTOP_TOKEN")
    port = int(os.environ.get("V5_OBSERVE_LOCAL_PORT", "8765"))

    def fetch(method, path, body, limit, timeout):
        connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            connection.request(method, path, body, {"X-Primitive-Token": token, "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"619 Agent 采图接口 HTTP {response.status}，请核对宿主接入和转发端口")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("619 Agent 回件过大")
            return data
        finally:
            connection.close()

    def observe(name, args, request, *, timeout):
        context = {k: request[k] for k in (*BOUND, "capture_request_id")}
        reply = json.loads(fetch("POST", "/api/v5/observe", json.dumps(context), 131072, timeout))
        if reply.get("capture_request_id") != context["capture_request_id"]:
            raise ValueError("采图请求 ID 与宿主回件不一致")
        return reply["call_id"], reply["event"]

    def read_resource(resource_id, *, timeout):
        return fetch("GET", "/api/resources/" + quote(resource_id, safe="") + "/content",
                     None, 16 * 1024 * 1024, timeout)

    return UnitreeObserveSite(station, observe, read_resource)
