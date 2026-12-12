"""Standalone CORAL camera check inside the 619 console."""
from datetime import datetime
import io
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk
import uuid

from . import coral_observe, field_backend as files, table_inspection as table
from . import teleimager_capture
from .hume_controls import PLANNER_MODEL

VISION_MODELS = ("qwen3.7-plus", "qwen3-vl-plus")


def describe_reading(answer):
    """Plain-language text for one model reading; never a verified verdict."""
    answer = answer if isinstance(answer, dict) else {}
    label = answer.get("target_on_table")
    if answer.get("view_matches") is not True:
        return "无法确定画面中的目标桌面"
    if label == "present":
        return "在画面中的桌面上看到了碗"
    if label == "absent" and answer.get("clear_entire_table") is True:
        return "画面中的桌面完整可见，未看到碗"
    return "画面不足以判断桌上是否有碗"


def take_picture(address):
    meta, jpeg = coral_observe.capture_frame(address)
    name = datetime.now().strftime("coral_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
    folder = files.ROOT / "outputs" / "real_scene_runs" / name
    files.write(folder / "capture.json", meta)
    (folder / "color.jpg").write_bytes(jpeg)
    return folder, meta, jpeg


def read_picture(vision, picture):
    folder, meta, jpeg = picture
    raw = vision.inspect(jpeg, {
        "target_object": {"label": "bowl", "color": None},
        "view_description": "The main tabletop visible in this single camera image. "
                            "If there is no clear single tabletop, report unknown."
    })
    answer = json.loads(raw)
    if not isinstance(answer, dict) or any(type(answer.get(key)) is not bool
            for key in ("view_matches", "clear_entire_table")):
        raise ValueError("千问返回的桌面判读格式不完整")
    label = answer.get("target_on_table")
    if label not in ("present", "absent", "unknown"):
        raise ValueError("千问返回的碗识别结果无效")
    files.write(folder / "vision.json", {"model": vision.model, "sha256": meta["sha256"],
                                         "preview_only": True, "reading": answer})
    return describe_reading(answer)


class CoralPreview(tk.Toplevel):
    TITLE = "CORAL 单拍测试"
    WAITING = "正在读取同一相机会话中的递增帧…"
    SAVED = "已保存照片。单拍结果仅供查看，不计入 HUME 任务。"

    def default_address(self):
        return coral_observe.endpoint()

    def grab(self, address):
        return take_picture(address)

    def describe(self, folder, meta):
        return (f"帧号 {meta['baseline_frame_id']} → {meta['frame_id']}，"
                f"服务端帧龄 {meta['producer_age_s'] * 1000:.0f} ms\n{folder}")

    def __init__(self, panel):
        super().__init__(panel)
        self.title(self.TITLE)
        self.transient(panel.winfo_toplevel())
        self.panel = panel
        self.picture = None
        self.events = queue.Queue()
        self.busy = False
        self.grab_job = self.grab  # one bound object, so results can be recognised
        box = ttk.Frame(self, padding=12)
        box.pack(fill="both", expand=True)
        row = ttk.Frame(box)
        row.pack(fill="x")
        self.address = tk.StringVar(master=self, value=self.default_address())
        ttk.Label(row, text="相机地址").pack(side="left")
        self.entry = ttk.Entry(row, textvariable=self.address, width=30)
        self.entry.pack(side="left", expand=True, fill="x", padx=6)
        self.snap = ttk.Button(row, text="重新单拍", command=self.capture)
        self.snap.pack(side="left")
        self.display = ttk.Label(box, anchor="center")
        self.display.pack(pady=6)
        self.info = ttk.Label(box, wraplength=560, justify="left")
        self.info.pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=6)
        ttk.Label(row, text="在线千问").pack(side="left")
        # The preview keeps its own model choice; it never edits the task's settings.
        self.model = tk.StringVar(master=self, value=panel.qwen_vision_model().strip()
                                  if panel.cloud_model.get() != PLANNER_MODEL
                                  else VISION_MODELS[-1])
        ttk.Combobox(row, textvariable=self.model, width=22,
                     values=VISION_MODELS).pack(side="left", padx=6)
        self.analyze = ttk.Button(row, text="发送这张图给千问判读", command=self.inspect, state="disabled")
        self.analyze.pack(side="left")
        ttk.Label(box, text="单拍只保存到本机。点击判读会将此图发给百炼北京，按次计费。").pack(anchor="w")
        self.status = ttk.Label(box, foreground="#184a76", wraplength=560, justify="left")
        self.status.pack(anchor="w", pady=4)
        self.capture()

    def run(self, job, *args):
        self.busy = True
        self.snap.configure(state="disabled")
        self.analyze.configure(state="disabled")
        self.entry.configure(state="disabled")
        events = self.events

        def work():
            try:
                events.put((job, job(*args), None))
            except Exception as exc:
                events.put((job, None, str(exc)))

        threading.Thread(target=work, daemon=True).start()
        self.after(80, self.receive)

    def capture(self):
        if self.busy:
            return
        self.picture = None
        self.display.configure(image="")
        self.info.configure(text="")
        self.status.configure(text=self.WAITING)
        self.run(self.grab_job, self.address.get().strip())

    def inspect(self):
        if self.busy or not self.picture:
            return
        key = self.panel.qwen_key()
        model = self.model.get().strip()
        if not key or not model:
            self.status.configure(text="请在「设置」填写千问密钥，并选择支持图像输入的模型。")
            return
        self.status.configure(text="正在判读已显示的照片…")
        self.run(read_picture, table.DashScopeVision(key, model), self.picture)

    def receive(self):
        try:
            job, value, error = self.events.get_nowait()
        except queue.Empty:
            self.after(80, self.receive)
            return
        self.busy = False
        self.snap.configure(state="normal")
        self.entry.configure(state="normal")
        if error:
            self.status.configure(text=error)
        elif job is self.grab_job:
            self.picture = value
            folder, meta, jpeg = value
            self.info.configure(text=self.describe(folder, meta))
            try:
                from PIL import Image, ImageTk
                with Image.open(io.BytesIO(jpeg)) as img:
                    img.thumbnail((560, max(180, min(380, self.winfo_screenheight() - 340))))
                    self.photo = ImageTk.PhotoImage(img, master=self)
                self.display.configure(image=self.photo)
                self.status.configure(text=self.SAVED)
            except ImportError:
                self.status.configure(text="照片已保存，但本机缺少 Pillow/ImageTk，无法在窗口内"
                                           "显示（可安装 python3-pil.imagetk）。")
            except Exception as exc:
                self.status.configure(text=f"照片已保存，但无法显示：{exc}")
        else:
            self.status.configure(text="千问单图判读（仅供参考）  " + value)
        if self.picture and (error or job is self.grab_job):
            self.analyze.configure(state="normal")


class TeleImagerPreview(CoralPreview):
    """Same window for the workstation's TeleImager head camera; preview only."""
    TITLE = "TeleImager 单拍（仅预览）"
    WAITING = "正在通过工作站相机 Python 读取 TeleImager 头部相机（最多约 40 s）…"
    SAVED = "已保存照片。" + teleimager_capture.PREVIEW_NOTE

    def default_address(self):
        return teleimager_capture.endpoint()

    def grab(self, address):
        return teleimager_capture.take_picture(address)

    def describe(self, folder, meta):
        return (f"来源 TeleImager {meta['host']}:{meta['port']}，读取 {meta['frames_read']} 帧取最后一张；"
                f"无帧号/曝光时间，本机接收 {meta['received_at']}\n{folder}")
