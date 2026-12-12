"""Optional TeleImager head-camera single shot for the native Linux workstation.

The camera lives on the robot; the workstation reads it through its own
``camera_stream.py`` in the lerobot Python environment. The console never imports that
file: after an explicit click it runs the fixed ``teleimager_helper.py`` with that Python
as a time-limited child process (argument list, no shell, secrets removed from the
environment), then reads the single JPEG it wrote into a private temporary folder.

TeleImager carries no frame number and no exposure time, so a picture cannot be shown to
be newer than an earlier one. It is a preview only: never bound to a HUME round, a
station or a navigation request.
"""
from datetime import datetime
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

from . import field_backend as files

PYTHON_ENV = "V5_TELEIMAGER_PYTHON"
SCRIPTS_ENV = "V5_TELEIMAGER_SCRIPTS"
ENDPOINT_ENV = "V5_TELEIMAGER_ENDPOINT"
DEFAULT_PYTHON = "~/anaconda3/envs/lerobot/bin/python"
DEFAULT_SCRIPTS = "~/czx/agilex_lerobot/scripts/unitree"
DEFAULT_ENDPOINT = "192.168.123.164:60000"
HELPER = Path(__file__).with_name("teleimager_helper.py")
TIMEOUT_S = 40  # five 3 s polls plus connection set-up, with margin
MAX_BYTES = 20 * 1024 * 1024
MAX_SIDE = 8192
SOURCE = "teleimager_head_camera_stream"
PREVIEW_NOTE = ("TeleImager 无帧号和曝光时间，无法证明是新帧；仅供预览，"
                "不绑定站位、导航请求或 HUME 轮次。")
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.I)
HOSTNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def on_platform():
    """The entry is offered on native Linux workstations only."""
    return sys.platform.startswith("linux")


def paths():
    python = Path(os.path.expanduser(os.environ.get(PYTHON_ENV, "").strip() or DEFAULT_PYTHON))
    scripts = Path(os.path.expanduser(os.environ.get(SCRIPTS_ENV, "").strip()
                                      or DEFAULT_SCRIPTS))
    return python, scripts


def endpoint():
    return os.environ.get(ENDPOINT_ENV, "").strip() or DEFAULT_ENDPOINT


def missing():
    """Chinese descriptions of missing workstation pieces; checks files only."""
    python, scripts = paths()
    problems = []
    if not python.is_file():
        problems.append("缺少相机 Python {}（可用 {} 指定）".format(python, PYTHON_ENV))
    elif not os.access(python, os.X_OK):
        problems.append("相机 Python {} 不可执行".format(python))
    if not (scripts / "camera_stream.py").is_file():
        problems.append("缺少 {}（可用 {} 指定所在目录）".format(scripts / "camera_stream.py",
                                                             SCRIPTS_ENV))
    return problems


def parse_endpoint(text):
    """``host:port`` -> (host, port); refuses anything else."""
    host, sep, port = (text or "").strip().rpartition(":")
    if not sep or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("TeleImager 地址应为 主机:端口，例如 " + DEFAULT_ENDPOINT)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not HOSTNAME.match(host):
            raise ValueError("TeleImager 主机名无效：{}".format(host)) from None
    return host, int(port)


def child_env():
    return {k: v for k, v in os.environ.items() if not SECRET_NAME.search(k)}


def verify_jpeg(data):
    """Full decode with Pillow in the console's own Python; returns (width, height)."""
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError("本机 Python 缺少 Pillow，无法校验和显示图像；"
                           "可安装 python3-pil python3-pil.imagetk") from None
    if not data.startswith(b"\xff\xd8") or len(data) > MAX_BYTES:
        raise RuntimeError("TeleImager 返回的不是可接受的 JPEG（{} 字节）".format(len(data)))
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format != "JPEG":
                raise ValueError(img.format)
            size = img.size
            if not (0 < size[0] <= MAX_SIDE and 0 < size[1] <= MAX_SIDE):
                raise ValueError("size {}x{}".format(*size))
            img.load()  # decodes every scan line; truncated data raises here
    except Exception as exc:
        raise RuntimeError("TeleImager 图像损坏或无法解码（{}）".format(exc)) from None
    return size


def take_picture(address):
    """One shot after an operator click; returns (folder, meta, jpeg)."""
    host, port = parse_endpoint(address)
    problems = missing()
    if problems:
        raise RuntimeError("TeleImager 单拍不可用：" + "；".join(problems))
    python, scripts = paths()
    started = datetime.now().astimezone()
    with tempfile.TemporaryDirectory(prefix="teleimager_") as tmp:
        out = Path(tmp) / "shot.jpg"
        command = [str(python), "-I", str(HELPER), str(scripts), host, str(port), str(out)]
        try:
            done = subprocess.run(command, cwd=str(scripts), env=child_env(),
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise RuntimeError("TeleImager 单拍超过 {} s 未完成，已终止；请确认已连接机器人网络"
                               "且相机服务在运行".format(TIMEOUT_S)) from None
        except OSError as exc:
            raise RuntimeError("无法启动相机 Python：{}".format(exc)) from None
        result = _last_json(done.stdout)
        if not result.get("ok"):
            raise RuntimeError(_failure_text(result, done))
        jpeg = out.read_bytes() if out.is_file() else b""
    width, height = verify_jpeg(jpeg)
    finished = datetime.now().astimezone()
    meta = {
        "source": SOURCE, "host": host, "port": port,
        "frames_read": result.get("frames_read"), "kept": "last frame",
        "image_size": [width, height], "verified_by": "Pillow full decode",
        "frame_id": None, "exposure_time": None,
        "requested_at": started.isoformat(timespec="milliseconds"),
        "received_at": finished.isoformat(timespec="milliseconds"),
        "timestamp_semantics": "workstation clock around the child process; "
                               "not an exposure time",
        "sha256": hashlib.sha256(jpeg).hexdigest(), "bytes": len(jpeg),
        "preview_only": True, "freshness_verified": False,
        "bound_to_station_or_round": False, "note": PREVIEW_NOTE,
    }
    name = finished.strftime("teleimager_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
    folder = files.ROOT / "outputs" / "real_scene_runs" / name
    files.write(folder / "capture.json", meta)
    (folder / "color.jpg").write_bytes(jpeg)
    return folder, meta, jpeg


def _last_json(stdout):
    for line in reversed((stdout or "").strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _failure_text(result, done):
    kind, message = result.get("kind"), result.get("message", "")
    if kind == "missing_dependency":
        return "相机 Python 缺少依赖（{}）；请确认使用 lerobot 环境".format(message)
    if kind == "timeout":
        return "TeleImager 相机未在时限内送出图像（{}）".format(message)
    if kind:
        return "TeleImager 单拍失败：{} {}".format(kind, message).strip()
    tail = " | ".join((done.stderr or "").strip().splitlines()[-2:])
    return "TeleImager 单拍失败（退出码 {}）：{}".format(done.returncode, tail or "无输出")
