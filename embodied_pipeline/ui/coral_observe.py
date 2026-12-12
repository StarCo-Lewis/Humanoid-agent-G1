"""Read-only CORAL RealSense client. No controller or camera-server startup."""
import hashlib
import io
import json
import math
import os
import time
import uuid

from .table_inspection import BOUND, load_station_lookup

DEFAULT_ENDPOINT = "tcp://192.168.123.164:5558"
SITE_SPEC = "embodied_pipeline.ui.coral_observe:create_site"
MAX_AGE = 0.25


def endpoint():
    return os.environ.get("V5_CORAL_ENDPOINT", DEFAULT_ENDPOINT).strip()


def _zmq():
    try:
        import zmq
    except ImportError as exc:
        raise ValueError("CORAL 需要在客户端 Python 中安装 pyzmq") from exc
    return zmq


def _decode(parts):
    if len(parts) != 4:
        raise ValueError("CORAL get_frame_meta 应返回四段数据")
    jpeg, _, _, raw = parts
    if len(raw) > 65536:
        raise ValueError("CORAL 元数据过大")
    meta = json.loads(raw)
    if not isinstance(meta, dict):
        raise ValueError("CORAL 元数据格式错误")
    if meta.get("error") == "No fresh camera frame":
        return None
    if meta.get("error"):
        raise ValueError("CORAL 相机服务报错：" + str(meta["error"])[:200])
    if not jpeg:
        raise ValueError("CORAL 未返回有效的彩色图像")
    for key in ("session", "serial"):
        if not isinstance(meta.get(key), str) or not meta[key].strip():
            raise ValueError("缺少 CORAL 相机会话或设备序列号")
    if type(meta.get("frame_id")) is not int or meta["frame_id"] < 0:
        raise ValueError("CORAL 帧号无效")
    for key in ("device_timestamp_ms", "producer_age_s"):
        value = meta.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"CORAL 时间字段无效 {key}")
    if meta["producer_age_s"] > MAX_AGE:
        return None
    if not (jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")):
        raise ValueError("CORAL 彩色帧不是完整的 JPEG")
    return jpeg, meta


def capture_frame(address, *, timeout=5):
    """Read a baseline, then a newer frame from the same device and session.

    Wait past the server cache TTL. The server timestamps pipeline receipt,
    which does not establish hardware exposure time or independent arrival.
    """
    from PIL import Image
    zmq = _zmq()
    if not address.startswith("tcp://"):
        raise ValueError("CORAL 地址应为 tcp://主机:端口")
    deadline = time.monotonic() + timeout
    baseline = None
    reason = "未收到相机回复，请确认 5558 服务和网络"
    try:
        with zmq.Context.instance().socket(zmq.REQ) as sock:
            sock.setsockopt(zmq.LINGER, 0)
            sock.setsockopt(zmq.MAXMSGSIZE, 4 * 1024 * 1024)
            sock.connect(address)
            while time.monotonic() < deadline:
                sock.send(b"get_frame_meta", flags=zmq.DONTWAIT)
                if not sock.poll(max(0, int((deadline - time.monotonic()) * 1000)), zmq.POLLIN):
                    break
                packet = _decode(sock.recv_multipart(flags=zmq.DONTWAIT))
                wait = 0.05
                if packet is None:
                    reason = "相机没有新鲜帧"
                else:
                    jpeg, meta = packet
                    if baseline is None:
                        baseline = meta
                        wait = MAX_AGE + 0.02
                        reason = "等待更新的相机帧超时"
                    elif (meta["session"], meta["serial"]) != (baseline["session"], baseline["serial"]):
                        raise ValueError("采图期间相机或会话发生变化，请重新单拍")
                    elif meta["frame_id"] < baseline["frame_id"]:
                        raise ValueError("CORAL 帧号回退，请检查相机服务")
                    elif meta["frame_id"] == baseline["frame_id"]:
                        reason = "相机持续返回重复帧"
                    elif meta["device_timestamp_ms"] <= baseline["device_timestamp_ms"]:
                        raise ValueError("相机设备时间戳没有递增")
                    else:
                        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
                            if image.size != (640, 480) or meta.get("image_size") != [640, 480]:
                                raise ValueError("CORAL 彩色图像尺寸与 640×480 配置不符")
                            image.load()
                        if time.monotonic() >= deadline:
                            break
                        return {**meta, "baseline_frame_id": baseline["frame_id"],
                                "baseline_timestamp_ms": baseline["device_timestamp_ms"],
                                "sha256": hashlib.sha256(jpeg).hexdigest()}, jpeg
                time.sleep(min(wait, max(0, deadline - time.monotonic())))
    except zmq.ZMQError as exc:
        raise ValueError(f"CORAL 连接失败 {address}（{exc}）") from exc
    raise TimeoutError(f"CORAL {address} 取图超时，{reason}")


class CoralSite:
    preview_unverified_image = True

    def __init__(self, address, station):
        self.address = address
        self.station = station
        self.last_frame = {}

    def capture(self, request, *, timeout):
        try:
            meta, jpeg = capture_frame(self.address, timeout=timeout)
        except TimeoutError as exc:
            # A read-only camera request has no robot operation to stop; report it
            # as an ordinary capture failure (HUME uncertain), not stop_unconfirmed.
            raise ValueError(str(exc)) from exc
        scope = (meta["serial"], meta["session"])
        if meta["frame_id"] <= self.last_frame.get(scope, -1):
            raise ValueError("CORAL 重复使用历史帧")
        self.last_frame[scope] = meta["frame_id"]
        # These IDs identify the local read and the CORAL frame, not a Unitree journal entry.
        receipt = {k: request[k] for k in (*BOUND, "capture_request_id")}
        receipt.update(call_id="coral-" + uuid.uuid4().hex,
                       resource_id=f"coral:{scope[0]}:{scope[1]}:{meta['frame_id']}",
                       sha256=meta["sha256"], coral=meta,
                       freshness_evidence_level="coral_advancing_frame")
        return receipt, jpeg


def create_site():
    _zmq()
    return CoralSite(endpoint(), load_station_lookup())
