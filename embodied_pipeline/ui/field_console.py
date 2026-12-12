"""Chinese Tk console with explicit authenticated single-goal navigation dispatch."""
import argparse
from datetime import datetime, timezone
import gc
import json
import math
import os
from pathlib import Path
import queue
import socket
import threading
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .._legacy import ROOT
from . import field_backend as backend

BG, INK, BLUE = "#f3f6fc", "#17253e", "#2563eb"


def configure_dpi():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            pass


class HistoricalConsole:
    def __init__(self, root, scene_path, open_g1_619=False, open_hume=False):
        self.root, self.scene, self.session, self.tail = root, None, None, None
        self.events = queue.Queue()
        self.plan_seen, self.summary_seen, self.trajectory = None, None, []
        self.last_feedback = None
        self.log_offsets = {}
        self.loaded_plan_path, self.loaded_plan_hash = None, None
        self.navigation_mode = tk.StringVar(value="single_goal")
        self.status = tk.StringVar(value="本地查看模式 · 尚未连接机器人")
        self.connection = tk.StringVar(value="尚未检查 TCP；端口连通不等于导航就绪")
        self.worker_state = tk.StringVar(value="WSL 规划后端：未连接")
        self.trace_status = tk.StringVar(value="暂无反馈；不模拟机器人位置")
        self.scene_title = tk.StringVar(value="场景未加载")
        self.filter = tk.StringVar()
        self.host = tk.StringVar(value="192.168.123.18")
        self.port = tk.StringVar(value="8888")
        self.frame = tk.StringVar()
        self.frame_confirmed = tk.BooleanVar(value=False)
        # FIELD_WSL_PYTHON lets a machine-local launcher override the historical default.
        self.python = tk.StringVar(value=os.environ.get("FIELD_WSL_PYTHON", "").strip()
                                   or "/usr/bin/python3")
        self.embed_python = tk.StringVar(value="/usr/bin/python3")
        self.embed_model = tk.StringVar(value="/opt/models/skill_embedding_minilm_v1")
        self.build()
        self.load_scene(scene_path)
        if open_g1_619:
            # Only selects the tab: no connection, handshake or send is started.
            self.tabs.select(self.g1_panel)
        if open_hume:
            # Only selects the tab: no model request, connection or send is started.
            self.tabs.select(self.hume_panel)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(500, self.poll)

    def build(self):
        r = self.root
        # Keep controls reachable on high-DPI laptops; this affects only this Tk app.
        r.tk.call("tk", "scaling", 1.4)
        r.title("D3-619 · 现场任务与导航观察台")
        r.geometry(f"{min(1380, r.winfo_screenwidth()-60)}x{min(900, r.winfo_screenheight()-80)}")
        r.minsize(1040, 840)
        r.configure(bg=BG)
        r.option_add("*Font", ("Microsoft YaHei UI", 10))
        style = ttk.Style(r)
        style.theme_use("clam")
        style.configure("TButton", padding=(10, 7))
        style.configure("Primary.TButton", background=BLUE, foreground="white")
        header = tk.Frame(r, bg="#17253e", padx=20, pady=12)
        header.pack(fill="x")
        tk.Label(header, text="现场任务工作台", fg="white", bg="#17253e", font=("Microsoft YaHei UI", 19, "bold")).pack(side="left")
        tk.Label(header, textvariable=self.scene_title, fg="#cbd5e1", bg="#17253e").pack(side="right")
        tk.Label(r, text="仅导航任务｜发送前须握手、映射导航点并人工确认｜运动参数保持现场值｜关闭窗口不能急停", bg="#fff1d6", fg="#8a4b0f", pady=8).pack(fill="x")
        tk.Label(r, textvariable=self.status, bg=BG, fg=INK, anchor="w", padx=15, pady=7).pack(side="bottom", fill="x")
        tabs = ttk.Notebook(r)
        self.tabs = tabs
        tabs.pack(fill="both", expand=True, padx=12, pady=10)
        task_tab, settings, logs_tab = (ttk.Frame(tabs, padding=10) for _ in range(3))
        tabs.add(task_tab, text="系统 1 · 逐次任务 / 场景")
        tabs.add(settings, text="连接 / 规划环境 / 反馈")
        from .api_controls import ApiPanel
        api_page = ttk.Frame(tabs)
        api_canvas = tk.Canvas(api_page, highlightthickness=0)
        api_scroll = ttk.Scrollbar(api_page, orient="vertical", command=api_canvas.yview)
        api_canvas.configure(yscrollcommand=api_scroll.set)
        api_scroll.pack(side="right", fill="y")
        api_canvas.pack(side="left", fill="both", expand=True)
        self.api = ApiPanel(api_canvas, self)
        api_window = api_canvas.create_window(0, 0, anchor="nw", window=self.api)
        self.api.bind("<Configure>", lambda e: api_canvas.configure(
            scrollregion=api_canvas.bbox("all")))
        api_canvas.bind("<Configure>", lambda e: api_canvas.itemconfigure(
            api_window, width=e.width))
        tabs.add(api_page, text="规划 / V4 执行与观察")
        from .navigation_controls import NavigationPanel
        self.controls = NavigationPanel(tabs, self)
        tabs.add(self.controls, text="导航点映射 / 控制")
        from .multi_navigation import MultiNavigationPanel
        self.multi_navigation = MultiNavigationPanel(tabs, self)
        tabs.add(self.multi_navigation, text="系统 2 · 多目标导航")
        from .g1_619_panel import G1Panel
        self.g1_panel = G1Panel(tabs, self)
        tabs.add(self.g1_panel, text="619 G1 · 单次数值目标")
        from .hume_controls import HumePanel
        self.hume_panel = HumePanel(tabs, self)
        tabs.add(self.hume_panel, text="HUME/V5 白碗搜索")
        from .navigation_view import NavigationView
        self.navigation_view = NavigationView(tabs, self)
        tabs.add(self.navigation_view, text="导航地图 / 轨迹")
        tabs.add(logs_tab, text="详细日志")
        panes = ttk.Panedwindow(task_tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = ttk.Frame(panes, width=420), ttk.Frame(panes)
        panes.add(left, weight=2)
        panes.add(right, weight=4)
        self.root.after(100, lambda: panes.sashpos(0, max(390, int(panes.winfo_width()*.35))))
        row = ttk.Frame(left)
        row.pack(fill="x")
        ttk.Label(row, text="1 浏览场景（可选，不约束指令）").pack(side="left")
        ttk.Button(row, text="加载场景", command=self.browse_scene).pack(side="right")
        ttk.Entry(left, textvariable=self.filter).pack(fill="x", pady=5)
        self.filter.trace_add("write", lambda *a: self.fill_objects())
        objects_box = ttk.Frame(left)
        objects_box.pack(fill="both", expand=True)
        self.objects = ttk.Treeview(objects_box, columns=("id", "name"), show="headings", height=7, selectmode="browse")
        self.objects.heading("id", text="ID")
        self.objects.heading("name", text="场景标签（可搜索英文 / ID）")
        self.objects.column("id", width=50, stretch=False)
        self.objects.column("name", width=280)
        scroll = ttk.Scrollbar(objects_box, command=self.objects.yview)
        self.objects.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.objects.pack(fill="both", expand=True)
        self.objects.bind("<<TreeviewSelect>>", lambda e: self.selection_changed())
        self.detail = tk.Text(left, width=1, height=4, wrap="word", bg="#eaf0fa", relief="flat")
        self.detail.pack(fill="x", pady=5)
        ttk.Label(left, text="2 输入英文任务（中文界面，不自动翻译）").pack(anchor="w")
        self.instruction = tk.Text(left, width=1, height=4, wrap="word")
        self.instruction.pack(fill="x", pady=4)
        buttons = ttk.Frame(left)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="用所选物体填写示例", command=self.example).pack(side="left")
        ttk.Button(buttons, text="运行 V4 / 准备旧任务", style="Primary.TButton", command=self.prepare).pack(side="right")
        ttk.Label(left, text="3 规划/执行页选择模式：默认 V4 本地试跑；先声明范围",
                  wraplength=390).pack(anchor="w", pady=(10, 3))
        self.command_box = tk.Text(left, width=1, height=3, wrap="char", font=("Consolas", 9))
        self.command_box.pack(fill="x")
        ttk.Button(left, text="复制 WSL 规划命令（不会自动执行）", command=self.copy_command).pack(fill="x", pady=4)
        self.submit_button = ttk.Button(left, text="运行当前任务（默认 V4 本地试跑）", command=lambda: self.guarded(self.api.start))
        self.submit_button.pack(fill="x")
        self.v4_hint = tk.StringVar()
        ttk.Label(left, textvariable=self.v4_hint, wraplength=390, foreground="#475569").pack(
            anchor="w", pady=(3, 0))
        ttk.Label(left, textvariable=self.worker_state).pack(anchor="w", pady=3)
        ttk.Label(right, text="场景图 XY 投影（米）· 方框表示物体，不表示净空", wraplength=600).pack(anchor="w")
        self.canvas = tk.Canvas(right, bg="white", highlightthickness=0, height=380)
        self.canvas.pack(fill="both", expand=True, pady=6)
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Button-1>", self.canvas_select)
        self.canvas_items = {}
        ttk.Label(right, textvariable=self.trace_status, wraplength=700).pack(anchor="w")
        action_bar = ttk.Frame(right)
        action_bar.pack(fill="x", pady=6)
        ttk.Button(action_bar, text="加载已有工程 JSON", command=self.browse_plan).pack(side="left")
        self.send_button = ttk.Button(action_bar, text="确认后发送导航", state="disabled", command=lambda: self.guarded(self.controls.dispatch))
        self.send_button.pack(side="right")
        self.plan_box = tk.Text(right, width=1, height=9, wrap="word", bg="#edf2fa", relief="flat")
        self.plan_box.pack(fill="x")
        self.set_text(self.plan_box, "暂无当前任务的规划结果。\n选择目标、输入任务，或显式加载已有工程 JSON。\n不会把历史成功当作本次成功，也不会用动画模拟实跑。")
        self.build_settings(settings)
        self.logs = tk.Text(logs_tab, wrap="word", bg="#132136", fg="#d7e4fb", font=("Consolas", 10))
        self.logs.pack(fill="both", expand=True)

    def build_settings(self, frame):
        def entry(label, variable):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=5)
            ttk.Label(row, text=label, width=24).pack(side="left")
            ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        entry("狗的 IP", self.host)
        entry("TCP 端口", self.port)
        ttk.Button(frame, text="仅检查 TCP 连通（不发送数据）", command=self.check_tcp).pack(anchor="w", pady=5)
        ttk.Label(frame, textvariable=self.connection).pack(anchor="w")
        ttk.Separator(frame).pack(fill="x", pady=16)
        entry("WSL 规划 Python", self.python)
        ttk.Label(frame, text="默认 V4 本地无需密钥。付费模式在规划页显式选择 WSL Qwen；密钥不落盘。\n以下手动命令/队列仅用于 legacy 旧模式，不能重复提交 V4。窗口不会启动狗上节点。", justify="left").pack(anchor="w", pady=9)
        ttk.Button(frame, text="复制规划后端启动命令（在 WSL 只启动一次）", command=self.copy_worker).pack(anchor="w")
        ttk.Button(frame, text="备用：提交已准备任务给手动启动的 WSL 后端", command=self.submit).pack(anchor="w", pady=4)
        ttk.Separator(frame).pack(fill="x", pady=12)
        entry("已确认对应场景系的反馈 frame_id", self.frame)
        ttk.Checkbutton(frame, text="已核对反馈坐标与当前场景相同（否则不绘制机器人轨迹）", variable=self.frame_confirmed, command=self.clear_trace).pack(anchor="w")
        self.frame.trace_add("write", lambda *a: self.clear_trace())
        ttk.Button(frame, text="选择 events.jsonl 反馈日志（只读观察 / 回放）", command=self.browse_events).pack(anchor="w", pady=8)
        ttk.Label(frame, text="历史日志可在此回放；配套 TCP 网桥的连接、现场检查与发送在“导航点映射 / 控制”页。\n只显示实际反馈位姿；旧日志标注回放。急停请使用现场遥控器。", justify="left").pack(anchor="w", pady=6)

    def log(self, message):
        self.logs.insert("end", datetime.now().strftime("%H:%M:%S ") + message + "\n")
        if int(self.logs.index("end-1c").split(".")[0]) > 1800:
            self.logs.delete("1.0", "300.0")
        self.logs.see("end")

    def set_text(self, widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def guarded(self, fn):
        try:
            return fn()
        except Exception as exc:
            uncertain = hasattr(self, "controls") and (self.controls.active or self.controls.uncertain)
            self.status.set("操作未完成；执行状态需人工核对，不会重发" if uncertain else "操作未完成；未发送导航")
            self.log(type(exc).__name__ + ": " + str(exc))
            messagebox.showerror("检查输入或文件", str(exc), parent=self.root)

    def legacy_navigation_busy(self):
        controls = getattr(self, "controls", None)
        return controls and (controls.active or controls.uncertain or controls.queue_running)

    def load_scene(self, path):
        if (hasattr(self, "api") and self.api.busy
                and self.api.running_execution != "simulated"):
            raise ValueError("现场逐节点任务或旧 API 运行期间不能切换场景。")
        if hasattr(self, "hume_panel") and self.hume_panel.active():
            raise ValueError("HUME/V5 搜索运行期间不能切换场景；先停止搜索。")
        if hasattr(self, "controls") and self.controls.active:
            raise ValueError("活动导航期间不能切换场景。")
        scene = backend.load_scene(path)
        self.loaded_plan_path, self.loaded_plan_hash = None, None
        self.scene = scene
        if hasattr(self, "api"):
            self.api.manual_node = None
            self.api.single_scope.set(False)
            self.api.overlay.set("")
            self.api.start_region.set("")
        self.controls.reset_for_plan(keep_start=False)
        self.session, self.plan_seen, self.summary_seen, self.tail = None, None, None, None
        self.frame_confirmed.set(False)
        self.frame.set(scene["metadata"]["coordinate_frame"])
        self.scene_title.set(f"{scene['metadata'].get('scene_id', 'Unknown')} · {len(scene['nodes'])} 个物体 · 未连接真机")
        self.set_text(self.plan_box, "场景已加载，当前没有已确认的导航计划。")
        self.set_text(self.command_box, "")
        self.fill_objects()
        if self.objects.exists("179"):
            self.objects.selection_set("179")
            self.objects.see("179")
        self.draw()
        self.log("加载场景：" + str(path))

    def browse_scene(self):
        value = filedialog.askdirectory(title="选择含 scene_graph.json 的目录")
        if value:
            self.guarded(lambda: self.load_scene(value))

    def fill_objects(self):
        if not self.scene:
            return
        selected = self.objects.selection()
        for iid in self.objects.get_children():
            self.objects.delete(iid)
        term = self.filter.get().strip().lower()
        for node in self.scene["nodes"]:
            label = node.get("object_tag", "object")
            if term in f"{node['id']} {label} {node.get('caption', '')}".lower():
                self.objects.insert("", "end", iid=str(node["id"]), values=(node["id"], label))
        if selected and self.objects.exists(selected[0]):
            self.objects.selection_set(selected)

    def selected(self):
        selected = self.objects.selection()
        if not selected:
            raise ValueError("请先从左侧列表选择一个导航目标。")
        return next(n for n in self.scene["nodes"] if n["id"] == int(selected[0]))

    def selection_changed(self):
        if self.objects.selection():
            node = self.selected()
            self.set_text(self.detail, f"ID {node['id']} · {node.get('caption', '')}\n中心 {node['bbox_center']}（不是机器人停靠点）")
        self.draw()

    def example(self):
        def run():
            node = self.selected()
            text = f"Navigate near the {node.get('object_tag', 'object')} (ID {node['id']}) and stop. Do not pick up, lift, place, or move any object."
            self.instruction.delete("1.0", "end")
            self.instruction.insert("1.0", text)
        self.guarded(run)

    def prepare(self):
        if self.api.engine.get() == "V4":
            return self.guarded(self.api.start)
        def run():
            if self.api.busy:
                raise ValueError("API 规划正在运行，不重复准备或提交任务。")
            if self.controls.active or self.controls.queue_running:
                raise ValueError("活动导航期间不能准备另一条任务，请先核对本次结果。")
            if self.session and not (self.session / "planning/planning_summary.json").exists():
                if not messagebox.askyesno("切换观察任务", "上一条任务尚无结果。继续会切换窗口观察对象，但不会停止此前命令。是否继续？"):
                    return
            self.navigation_mode.set("single_goal")
            self.session = backend.create_task(self.scene, self.instruction.get("1.0", "end"), "single_goal")
            self.loaded_plan_path, self.loaded_plan_hash = None, None
            self.controls.reset_for_plan()
            cmd = backend.command(self.session, self.python.get(), self.embed_python.get(), self.embed_model.get())
            self.set_text(self.command_box, cmd)
            self.set_text(self.plan_box, "任务文件已写入，尚未调用模型。请复制命令到 WSL 执行。\n" + str(self.session))
            self.plan_seen = self.summary_seen = None
            self.status.set("任务已准备，等待你在 WSL 启动规划；未发送导航")
            self.log("新任务：" + str(self.session))
        self.guarded(run)

    def copy_command(self):
        if self.session and (self.session / "v4_job.json").exists():
            self.status.set("V4 已由窗口后台负责，不提供重复提交旧队列的命令。")
            return
        value = self.command_box.get("1.0", "end").strip()
        if value:
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.status.set("命令已复制；在已设置 API key 的 WSL 终端执行，只生成计划")

    def copy_worker(self):
        def run():
            value = backend.worker_command(self.python.get(), self.embed_python.get(), self.embed_model.get())
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.status.set("后端启动命令已复制。请在已设置 API key 的 WSL 中执行一次，再回窗口提交任务。")
        self.guarded(run)

    def submit(self):
        def run():
            if self.session and (self.session / "v4_job.json").exists():
                raise ValueError("V4 任务由逐节点循环拥有，不能送入旧规划队列。")
            if self.api.busy or (self.session and (self.session / "api_launch.json").exists()):
                raise ValueError("本任务已从 API 入口启动，不再提交备用队列。")
            if self.session is None:
                raise ValueError("请先点击“准备任务 / 生成命令”。")
            saved = backend.read(self.session / "task.json")
            if saved["instruction"] != self.instruction.get("1.0", "end").strip():
                raise ValueError("指令已经改变，请重新准备任务，避免提交旧指令。")
            if not messagebox.askyesno("提交规划，不执行机器人", "将调用 LLM 生成计划，可能产生 API 费用；不会发送导航。确认提交？"):
                return
            backend.submit(self.session)
            self.status.set("任务已提交至 WSL 规划队列；等待结果，未发送导航")
            self.log("任务排队 " + self.session.name)
        self.guarded(run)

    def show_plan(self, path):
        value, steps, supported = backend.inspect_plan(path, self.scene)
        if self.controls.active:
            raise ValueError("活动导航期间不更换已加载的计划；可在完成后重新加载。")
        self.loaded_plan_path, self.loaded_plan_hash = Path(path), backend.sha(path)
        self.controls.reset_for_plan()
        lines = ["计划文件：" + str(path), "原始指令：" + value["instruction"],
                 "静态检查：" + str(value.get("static_review_status")),
                 "纯导航计划形状（逐段确认发送）：" + ("符合（不代表可执行）" if supported else "不符合，禁止发送"),
                 "执行状态：未由本窗口发送；物理可达性、停靠点和坐标对齐待确认。"]
        for i, step in enumerate(steps, 1):
            lines.append(f"{i}. {step['skill_id']}  {json.dumps(step.get('arguments'), ensure_ascii=False)}")
        self.set_text(self.plan_box, "\n".join(lines))
        self.log("加载工程计划（仅查看） " + str(path))
        if supported and len(steps) > 1:
            self.navigation_mode.set("ordered_goals")
            self.multi_navigation.instruction.delete("1.0", "end")
            self.multi_navigation.instruction.insert("1.0", value["instruction"])
            self.multi_navigation.auto_attempt = None
            self.multi_navigation.master.select(self.multi_navigation)

    def browse_plan(self):
        if self.api.busy:
            messagebox.showerror("规划进行中", "请等待本次 API 结果后再加载其它计划。")
            return
        path = filedialog.askopenfilename(title="选择 engineering_plan.json", filetypes=[("JSON", "*.json")])
        if path:
            self.guarded(lambda: self.show_plan(Path(path)))

    def check_tcp(self):
        def start():
            host, port = self.host.get().strip(), int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError("端口必须在 1–65535 之间")
            if not messagebox.askyesno("仅建立 TCP 连接", f"检查 {host}:{port}，不发送应用数据、不调用导航。继续？"):
                return
            self.connection.set("正在检查 TCP…")
            def worker():
                try:
                    with socket.create_connection((host, port), timeout=3):
                        pass
                    result = "TCP 可连；未验证协议、节点、里程计或导航就绪"
                except OSError as exc:
                    result = "TCP 未连通：" + str(exc)
                self.events.put(result)
            threading.Thread(target=worker, daemon=True).start()
        self.guarded(start)

    def clear_trace(self):
        self.trajectory, self.last_feedback = [], None
        self.trace_status.set("轨迹已清空；等待坐标已确认的日志反馈")
        if hasattr(self, "canvas"):
            self.draw()

    def browse_events(self):
        if self.controls.active:
            messagebox.showerror("正在导航", "活动导航期间不能用历史日志覆盖实时轨迹。")
            return
        path = filedialog.askopenfilename(title="选择导航 events.jsonl", filetypes=[("JSONL", "*.jsonl")])
        if path:
            self.tail = backend.JsonlTail(path)
            self.clear_trace()
            self.log("观察日志（含历史回放）：" + path)

    def poll(self):
        try:
            from .v4_controls import scope_summary
            self.v4_hint.set(
                f"V4 · 规划 {self.api.v4_backend.get()} · 执行 {self.api.v4_execution.get()} · "
                + scope_summary(self.api) if self.api.engine.get() == "V4" else "引擎：legacy 旧模式")
            worker = backend.worker_status()
            self.worker_state.set("API 规划：运行中" if self.api.busy else "备用队列后端：" + ("在线 / " + worker["status"] if worker else "未连接（不影响 API 按钮启动）"))
            while not self.events.empty():
                text = self.events.get_nowait()
                self.connection.set(text)
                self.log(text)
            if self.session and not (self.session / "v4_job.json").exists():
                for log_path in (self.session / "worker.console.log", self.session / "planning/alignment.console.log"):
                    if log_path.exists():
                        offset = self.log_offsets.get(log_path, 0)
                        if log_path.stat().st_size < offset:
                            offset = 0
                        with log_path.open("rb") as stream:
                            stream.seek(offset)
                            block = stream.read(32768)
                            # Keep an incomplete final line for the next poll.
                            end = block.rfind(b"\n") + 1
                            if end:
                                self.log_offsets[log_path] = offset + end
                                for line in block[:end].decode("utf-8", errors="replace").splitlines():
                                    self.log(line)
                result_file = backend.QUEUE / (self.session.name + ".result.json")
                if result_file.exists():
                    result = backend.read(result_file)
                    if result.get("error"):
                        self.status.set("规划后端失败：" + result["error"])
                folder = self.session / "planning"
                path = folder / "engineering_plan.json"
                if path.exists() and self.plan_seen != path:
                    try:
                        self.show_plan(path)
                        self.plan_seen = path
                    except json.JSONDecodeError:
                        pass
                summary = folder / "planning_summary.json"
                if summary.exists():
                    try:
                        value = backend.read(summary)
                        state = str(value.get("status")) + " / " + str(value.get("stage"))
                        if state != self.summary_seen:
                            self.status.set("规划状态：" + state + "；未发送导航")
                            self.log(state + (" | " + value["error"] if value.get("error") else ""))
                            self.summary_seen = state
                    except json.JSONDecodeError:
                        pass
            if self.tail:
                changed = False
                for row in self.tail.poll():
                    self.log("日志事件 " + str(row.get("event")) + " " + str(row.get("utc", "")))
                    if row.get("event") == "feedback":
                        data = row.get("data", {})
                        self.trace_status.set(f"日志反馈：{data.get('stage', 'unknown')} · 剩余距离 {data.get('remaining_dist', 'unknown')} m；非独立定位真值")
                        pose = backend.feedback_pose(row, self.frame.get() if self.frame_confirmed.get() else None)
                        if pose:
                            self.trajectory.append(pose)
                            self.trajectory = self.trajectory[-5000:]
                            self.last_feedback = row.get("utc")
                            changed = True
                        else:
                            self.trace_status.set("反馈未绘图：坐标系未确认/不匹配，或位姿数据无效")
                if changed:
                    self.draw()
                if self.last_feedback:
                    try:
                        when = datetime.fromisoformat(self.last_feedback.replace("Z", "+00:00"))
                        age = (datetime.now(timezone.utc) - when).total_seconds()
                        self.trace_status.set(f"日志位姿 · {'历史回放/反馈已过期' if age > 3 or age < -3 else '近期记录（不等于直连订阅）'} · {max(0, age):.0f} 秒前 · 非独立定位真值")
                    except (ValueError, TypeError):
                        self.trace_status.set("日志位姿时间未知；不能声称实时")
        except Exception as exc:
            self.log("观察错误：" + str(exc))
            self.status.set("观察发生错误；未发送导航")
        self.root.after(600, self.poll)

    def draw(self):
        if not self.scene:
            return
        c = self.canvas
        c.delete("all")
        self.canvas_items = {}
        nodes = self.scene["nodes"]
        xmin = min(n["bbox_center"][0]-n["bbox_extent"][0]/2 for n in nodes)
        xmax = max(n["bbox_center"][0]+n["bbox_extent"][0]/2 for n in nodes)
        ymin = min(n["bbox_center"][1]-n["bbox_extent"][1]/2 for n in nodes)
        ymax = max(n["bbox_center"][1]+n["bbox_extent"][1]/2 for n in nodes)
        w, h = max(c.winfo_width(), 100), max(c.winfo_height(), 100)
        scale = min((w-60)/max(xmax-xmin, 1), (h-60)/max(ymax-ymin, 1))
        def xy(x, y):
            return w/2+(x-(xmin+xmax)/2)*scale, h/2-(y-(ymin+ymax)/2)*scale
        self.transform = xy
        selected = self.objects.selection()
        selected = int(selected[0]) if selected else None
        for node in nodes:
            x, y, _ = node["bbox_center"]
            dx, dy, _ = node["bbox_extent"]
            a, b = xy(x-dx/2, y+dy/2), xy(x+dx/2, y-dy/2)
            chosen = node["id"] == selected
            iid = c.create_rectangle(*a, *b, outline=BLUE if chosen else "#b9c7db", fill="#bfdbfe" if chosen else "", width=3 if chosen else 1)
            self.canvas_items[iid] = node["id"]
        if selected is not None:
            n = next(n for n in nodes if n["id"] == selected)
            x, y = xy(*n["bbox_center"][:2])
            c.create_oval(x-4, y-4, x+4, y+4, fill=BLUE, outline=BLUE)
            c.create_text(x+8, y-12, anchor="w", text=f"ID {selected} {n.get('object_tag', '')}", fill=BLUE)
        if len(self.trajectory) > 1:
            c.create_line(*[v for p in self.trajectory for v in xy(*p[:2])], fill="#069c82", width=3)
        if self.trajectory:
            x, y, yaw = self.trajectory[-1]
            p = xy(x, y)
            q = xy(x+.35*math.cos(yaw), y+.35*math.sin(yaw))
            c.create_oval(p[0]-6, p[1]-6, p[0]+6, p[1]+6, fill="#069c82", outline="white")
            c.create_line(*p, *q, arrow="last", fill="#069c82", width=3)
        c.create_text(12, 15, text="X →    Y ↑    物体投影 ≠ 障碍物栅格", anchor="w", fill="#64748b")
        metre = min(1, max(xmax-xmin, 1)/4)
        c.create_line(15, h-20, 15+metre*scale, h-20, width=2, fill=INK)
        c.create_text(15, h-30, text=f"{metre:g} m", anchor="w", fill=INK)

    def canvas_select(self, event):
        for iid in reversed(self.canvas.find_overlapping(event.x-3, event.y-3, event.x+3, event.y+3)):
            node = self.canvas_items.get(iid)
            if node is not None:
                self.filter.set("")
                self.objects.selection_set(str(node))
                self.objects.see(str(node))
                return

    def close(self):
        from .api_planner import PLANNER_HOST
        if self.api.busy and not messagebox.askyesno("规划仍在运行", f"关闭窗口不保证停止 {PLANNER_HOST} 中已启动的 API 规划，仍可能计费；不会自动执行导航。确认关闭？"):
            return
        if self.legacy_navigation_busy() and not messagebox.askyesno("关闭不是急停", "导航仍活动或状态未知。关闭窗口会尝试取消但不保证停止；请使用现场遥控器。确定关闭？"):
            return
        if self.g1_panel.ctl.trip is not None and not messagebox.askyesno(
                "关闭不是急停", "619 G1 数值目标仍在等待终态。关闭会请求取消但不保证停止；"
                "共享在途锁将保留到现场核对。确定关闭？"):
            return
        self.hume_panel.shutdown()
        self.api.abandon_node()
        if hasattr(self, "controls") and self.controls.client:
            self.controls.client.close()
        if self.g1_panel.ctl.client:
            self.g1_panel.ctl.client.close()
        try:
            if hasattr(self, "run_view"):
                self.run_view.close()
            if hasattr(self, "navigation_view"):
                self.navigation_view.close()
        except Exception as exc:
            self.log("可视化最终存档失败："+str(exc))
        self.root.destroy()


class Console(HistoricalConsole):
    """The current 619 workbench. Historical queues and dispatch panels are never built."""
    task_workbench = True

    def build(self):
        from .api_controls import ApiPanel
        from .g1_619_panel import G1Panel
        from .hume_controls import HumePanel
        from .field_run_view import FieldRunView

        root = self.root
        from . import ui_fonts
        ui_fonts.install(root)  # Linux: CJK family instead of a Windows-only name
        root.title("619 G1 · 现场任务工作台")
        root.geometry(f"{min(1250, root.winfo_screenwidth()-50)}x"
                      f"{min(860, root.winfo_screenheight()-80)}")
        top = ttk.Frame(root, padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text="619 现场任务 · V5", font=(ui_fonts.family(), 15, "bold")).pack(
            side="left")
        ttk.Label(top, textvariable=self.scene_title).pack(side="right")
        self.task_panes = tk.PanedWindow(root, orient="horizontal", sashwidth=7,
                                         sashrelief="raised", showhandle=True, bd=0)
        self.task_panes.pack(fill="both", expand=True)
        form = ttk.Frame(self.task_panes, padding=(10, 4))
        workspace = ttk.Frame(self.task_panes)
        self.task_panes.add(form, width=350, minsize=245, stretch="never")
        self.task_panes.add(workspace, minsize=300, stretch="always")
        ttk.Label(form, text="任务对话", font=(ui_fonts.family(), 12, "bold")).pack(anchor="w")
        from .task_dialogue import TaskDialogue
        self.pending_choice = self.chat_job = None
        self.dialogue = TaskDialogue(form, self.pick_reply, self.cancel_choice)
        self.dialogue.pack(fill="both", expand=True, pady=4)
        ttk.Label(form, text="输入任务或回复选择 · 回车发送，Shift+回车换行。", wraplength=230).pack(anchor="w")
        self.instruction = tk.Text(form, height=3, width=1, wrap="word", undo=True)
        self.instruction.pack(fill="x", pady=4)
        row = ttk.Frame(form)
        row.pack(fill="x", pady=4)
        row.columnconfigure((0, 1), weight=1, uniform="task")
        self.instruction.bind("<Return>", self.enter_task)
        self.submit_button = ttk.Button(row, text="运行任务", command=self.send_chat)
        self.submit_button.grid(row=0, column=0, sticky="ew")
        self.cable_authorization = None
        self.cable_button = ttk.Button(row, text="网线区运行并直发",
            command=lambda: self.send_chat(cable=True))
        self.cable_button.grid(row=0, column=1, sticky="ew")
        self.pick_button = ttk.Button(row, text="选场景物体…", command=self.pick_object)
        self.pick_button.grid(row=1, column=0, sticky="ew")
        self.continue_button = ttk.Button(row, text="接续运行", state="disabled",
                                          command=lambda: self.send_chat(continuation=True))
        self.continue_button.grid(row=1, column=1, sticky="ew")
        self.paused_tasks = []
        from .cable_area_619 import BOUNDS
        xmin, xmax, ymin, ymax = BOUNDS
        ttk.Label(form, text=f"网线区直发（米） X {xmin:.2f}～{xmax:.2f}，Y {ymin:.2f}～{ymax:.2f}。"
                  "逐站发送前请核对净空及定位。", wraplength=230).pack(anchor="w")
        self.pause_button = ttk.Button(row, text="暂停并换任务", state="disabled",
                                      command=lambda: self.guarded(self.pause_unsent))
        self.pause_button.grid(row=2, column=0, sticky="ew")
        self.restore_button = ttk.Button(row, text="取回暂停任务", state="disabled",
                                        command=lambda: self.guarded(self.restore_paused))
        self.restore_button.grid(row=2, column=1, sticky="ew")
        self.visits_label = tk.StringVar()
        self.batch = None
        self.submitted_text = None
        self.continuing = False
        tab_style = ttk.Style(root)
        tab_style.layout("FieldPages.TNotebook.Tab", [])
        self.tabs = ttk.Notebook(workspace, style="FieldPages.TNotebook")
        settings = ttk.Frame(self.tabs, padding=8)
        self.api = ApiPanel(settings, self)
        self.api.pack(fill="x")
        self.g1_panel = G1Panel(self.tabs, self)
        self.hume_panel = HumePanel(self.tabs, self)
        self.hume_panel.build_settings(settings)
        self.scene_tab = ttk.Frame(self.tabs, padding=8)
        self.build_scene_tab()
        self.run_view = FieldRunView(self.tabs, self)
        self.send_button = self.g1_panel.send_button
        ttk.Button(settings, text="加载场景", command=self.browse_scene).pack(anchor="w")
        ttk.Checkbutton(form, variable=self.api.single_scope,
                        text="本次按同一单区导航（操作员声明）"
                        ).pack(anchor="w")
        status = ttk.Label(workspace, textvariable=self.status, padding=(8, 3))
        status.pack(fill="x")
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(120, e.width-20)))
        ttk.Label(workspace, textvariable=self.visits_label, padding=(8, 0)).pack(fill="x")
        tab_bar = ttk.Frame(workspace)
        tab_bar.pack(fill="x", padx=10, pady=(6, 6))
        self.tabs.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        records = ttk.Frame(self.tabs)
        for page, title in ((self.g1_panel, "导航与到达确认"), (self.scene_tab, "场景图与访问顺序"),
                            (self.run_view, "导航轨迹与反馈"), (self.hume_panel, "桌面观察"),
                            (settings, "设置"), (records, "本次记录")):
            self.tabs.add(page, text=title)
        from .page_tabs import PageTabs
        self.page_tabs = PageTabs(tab_bar, self.tabs)
        self.page_tabs.pack(fill="x")
        self.plan_box = tk.Text(records, height=8, wrap="word")
        self.plan_box.pack(fill="x")
        self.logs = tk.Text(records, wrap="word")
        self.logs.pack(fill="both", expand=True)
        self.instruction.focus_set()

    def build_scene_tab(self):
        panes = ttk.Panedwindow(self.scene_tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = ttk.Frame(panes, width=320), ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=3)
        ttk.Label(left, text="按 ID、英文标签或描述搜索").pack(anchor="w")
        self.object_filter = ttk.Entry(left, textvariable=self.filter)
        self.object_filter.pack(fill="x")
        table = ttk.Frame(left)
        table.pack(fill="both", expand=True)
        self.objects = ttk.Treeview(table, columns=("id", "name"), show="headings",
                                    selectmode="browse", height=7)
        for key, title, width in (("id", "ID", 55), ("name", "场景物体", 200)):
            self.objects.heading(key, text=title)
            self.objects.column(key, width=width)
        scroll = ttk.Scrollbar(table, command=self.objects.yview)
        self.objects.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.objects.pack(fill="both", expand=True)
        self.filter.trace_add("write", lambda *_: self.fill_objects())
        self.objects.bind("<<TreeviewSelect>>", lambda _: self.selection_changed())
        self.detail = tk.Text(left, height=3, width=25, wrap="word", state="disabled")
        self.detail.pack(fill="x")
        buttons = ttk.Frame(left)
        buttons.pack(fill="x", pady=4)
        self.picker_apply = ttk.Button(buttons, text="填入任务框",
                                       command=lambda: self.guarded(lambda: self.use_object(False)))
        self.picker_apply.pack(side="left")
        self.append_button = ttk.Button(buttons, text="追加到访问顺序",
                                        command=lambda: self.guarded(lambda: self.use_object(True)))
        self.append_button.pack(side="left", padx=4)
        ttk.Label(right, text="场景图 · 点击物体查看 ID 和描述，再选择填入或追加").pack(anchor="w")
        self.canvas = tk.Canvas(right, bg="white", highlightthickness=0, height=190)
        self.canvas.pack(fill="both", expand=True)
        self.canvas_items = {}
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Button-1>", self.canvas_select)
        ttk.Label(self.scene_tab, text="已启动的访问 · 下一批在上方任务框输入，上一批确认完成后可接续运行。"
                  ).pack(anchor="w", pady=(6, 2))
        table = ttk.Frame(self.scene_tab)
        table.pack(fill="x")
        self.visits = ttk.Treeview(table, columns=("order", "target", "status"),
                                   height=5, show="headings")
        for col, title, width in (("order", "顺序", 60), ("target", "访问目标", 330),
                                  ("status", "本次状态", 230)):
            self.visits.heading(col, text=title)
            self.visits.column(col, width=width, stretch=col != "order")
        scroll = ttk.Scrollbar(table, command=self.visits.yview)
        self.visits.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.visits.pack(fill="x", expand=True)

    def pick_object(self):
        self.tabs.select(self.scene_tab)
        self.object_filter.focus_set()

    def canvas_select(self, event):
        # Outline-only boxes also respond to clicks in their interior. Prefer the
        # smallest footprint at the cursor, so a floor polygon cannot mask a chair.
        hits = []
        for item, oid in self.canvas_items.items():
            x1, y1, x2, y2 = self.canvas.coords(item)
            if x1-2 <= event.x <= x2+2 and y1-2 <= event.y <= y2+2:
                hits.append(((x2-x1)*(y2-y1), oid))
        if hits:
            oid = str(min(hits)[1])
            if not self.objects.exists(oid):
                self.filter.set("")
            self.objects.selection_set(oid)
            self.objects.see(oid)

    def use_object(self, append):
        if self.pending_choice:
            oid = self.selected()["id"]
            self.replace_input(str(oid))
            self.instruction.focus_set()
            return
        from .field_visits import selected_prompt
        draft = self.instruction.get("1.0", "end-1c")
        # The previous batch already owns this text. The first addition is for the
        # next batch; otherwise clicking Append could repeat every confirmed stop.
        if draft == self.submitted_text:
            draft = ""
        text = selected_prompt(draft, self.selected(), append)
        self.instruction.delete("1.0", "end")
        self.instruction.insert("1.0", text)
        self.submitted_text = None

    def can_continue(self):
        return bool(self.batch and self.batch["complete"] and
                    self.batch["folder"] == self.session and self.batch["kind"] == "navigation")

    def can_pause_unsent(self):
        search = self.hume_panel.search
        if self.g1_panel.ctl.trip is not None or self.legacy_navigation_busy():
            return False
        if search is not None and getattr(search, "dispatch_claimed", False):
            return False
        if self.api.busy:
            return (self.api.running_execution == "field_g1_619"
                    and not getattr(self.api, "dispatch_claimed", False))
        return search is not None

    def pause_unsent(self):
        if not self.can_pause_unsent():
            raise ValueError("只有尚未派发导航的当前任务可以暂停切换。")
        self.cable_authorization = None
        api, panel = self.api, self.hume_panel
        search = panel.search
        folder = search.out if search is not None else api.active_job
        original = search.instruction if search is not None else backend.read(folder / "v4_job.json")["original_instruction"]
        # Replan on restoration: the intervening task can change the start pose.
        # Save only operator intent. Approval and candidate coordinates are single-use.
        paused = {"instruction": original, "scene_hash": self.scene["graph_hash"],
                  "session": folder.name, "status": "paused_before_dispatch"}
        if api.busy:
            api.abandon_node(reason="operator_paused_before_dispatch")
        if search is not None:
            search.request_stop("operator_paused_before_dispatch")
            panel.finish({"status": "paused", "stop": "operator_paused_before_dispatch"})
        else:
            self.chat_finished(folder, {"task_status": "paused"})
        backend.write(folder / "paused_task.json", paused)
        self.paused_tasks.append(paused)
        api.active_job = None  # Late worker completion is filtered by its folder.
        api.busy = False
        api.manual_node = api.v4_transport_id = api.running_execution = None
        self.g1_panel.unbind_v4()
        self.g1_panel.operator_ok.set(False)
        self.g1_panel.frame_ok.set(False)
        self.loaded_plan_path = self.loaded_plan_hash = self.session = None
        self.batch = self.submitted_text = None
        self.visits.delete(*self.visits.get_children())
        self.visits_label.set("")
        # Operators often type the replacement before discovering the current
        # task still owns the send button. Preserve that unsubmitted draft.
        if self.instruction.get("1.0", "end-1c").strip() == original.strip():
            self.instruction.delete("1.0", "end")
        self.instruction.focus_set()
        self.set_text(self.plan_box, "原任务已暂停，可输入新任务。")
        self.status.set("已暂停未发送的任务。可运行新任务，或取回原指令重新规划。")
        self.log(f"暂停任务 {folder.name}：{original}")
        self.submit_button.configure(state="normal")

    def restore_paused(self):
        if self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip is not None:
            raise ValueError("请先完成或暂停当前任务。")
        index = next((i for i in reversed(range(len(self.paused_tasks)))
                      if self.paused_tasks[i]["scene_hash"] == self.scene["graph_hash"]), None)
        if index is None:
            raise ValueError("当前场景没有暂停任务。")
        paused = self.paused_tasks.pop(index)
        self.instruction.delete("1.0", "end")
        self.instruction.insert("1.0", paused["instruction"])
        self.status.set("已取回原指令。点「运行任务」按当前位姿重新规划，再核对并批准。")

    def continuation_start(self):
        """Reopen the last confirmed region only within the same scene and topology."""
        from . import v4_field_runner as runner
        folder = self.batch["folder"]
        report = backend.read(folder / "v4_summary.json")
        memory = backend.read(folder / "v4/task_memory.json")
        if (not runner.accepts_result(folder, self.scene, report)
                or report["task_status"] != "completed" or memory["record_id"] != folder.name
                or len(memory["completed_visits"]) != len(self.batch["phrases"])):
            raise ValueError("上一批缺少已完成且属于本场景的到达观察。")
        region = memory["current_room"]
        data, _, _ = runner.scene_for_run(self.scene, self.api.single_scope.get(),
                                          self.api.overlay.get().strip(), region)
        if data["overlay"] != backend.read(folder / "scene/overlay.json"):
            raise ValueError("区域配置已更改，接续访问需要与上一批相同的区域配置。")
        return region

    def begin_visits(self, folder):
        job = backend.read(folder / "v4_job.json")
        search = self.hume_panel.search
        group = search.session_id if search else folder.name
        if self.continuing:
            group = self.batch["group"]
        previous = self.batch if self.batch and self.batch["group"] == group else None
        offset = previous["offset"] + len(previous["phrases"]) if previous else 0
        batch = {"group": group, "offset": offset, "phrases": job["visits"], "folder": folder,
                 "complete": False, "kind": "hume" if search else "navigation", "signature": None}
        backend.write(folder / "visit_batch.json", {
            "sequence_id": group, "session_id": folder.name, "kind": batch["kind"],
            "previous_session_id": previous["folder"].name if previous else None,
            "first_visit_number": offset + 1, "visits": job["visits"],
            "scene_identity": job["scene_identity"]})
        if previous:
            self.refresh_visits()
        else:
            self.visits.delete(*self.visits.get_children())
        self.batch = batch
        if not search:
            self.submitted_text = job["original_instruction"]

    def refresh_visits(self):
        from .field_visits import visit_rows
        batch = self.batch
        if not batch:
            return
        folder = batch["folder"]
        memory_file, report_file = folder / "v4/task_memory.json", folder / "v4_summary.json"
        node = self.g1_panel.v4
        current = node if node and node["folder"] == folder else None
        phase = "待人工批准"
        if current:
            if (current["directory"] / "awaiting_observation.json").exists():
                phase = "等待独立到达观察"
            elif current["request_id"]:
                phase = "已发送 · 等待回执"
            elif current["config"]:
                phase = "已批准 · 等待派发"
        signature = (memory_file.stat().st_mtime_ns if memory_file.exists() else None,
                     report_file.stat().st_mtime_ns if report_file.exists() else None,
                     current["command"]["command_id"] if current else None, phase)
        if signature == batch["signature"]:
            return
        memory = backend.read(memory_file) if signature[0] is not None else {}
        report = backend.read(report_file) if signature[1] is not None else {}
        rows = visit_rows(batch["phrases"], batch["offset"], memory, report,
                          current["command"] if current else None, phase)
        for number, phrase, state in rows:
            key = str(number)
            if self.visits.exists(key):
                self.visits.item(key, values=(number, phrase, state))
            else:
                self.visits.insert("", "end", iid=key, values=(number, phrase, state))
        batch["signature"] = signature
        batch["complete"] = (report.get("task_status") == "completed" and
                             len(memory.get("completed_visits", [])) == len(batch["phrases"]))
        done = batch["offset"] + len(memory.get("completed_visits", []))
        label = f"本次访问：已确认 {done} / {rows[-1][0]} 站"
        if current and not report:
            label += f" · {current['label']} · {phase}"
        if report.get("task_status") == "stopped":
            label += " · 已停止"
        self.visits_label.set(label)

    def load_scene(self, path):
        if self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip is not None:
            raise ValueError("任务或导航进行中；请先核对终态。")
        scene = backend.load_scene(path)
        switching = self.scene is not None
        if switching and all(self.scene[k] == scene[k] for k in
                             ("folder", "graph_hash", "edges_hash", "metadata_hash")):
            self.run_view.load_scene(self.scene)
            return
        if self.pending_choice:
            self.cancel_choice()
        self.scene = scene
        self.batch = None
        self.submitted_text = None
        self.visits.delete(*self.visits.get_children())
        self.visits_label.set("")
        self.objects.delete(*self.objects.get_children())
        self.filter.set("")
        self.set_text(self.detail, "点击场景图或列表选择物体。")
        self.instruction.delete("1.0", "end")
        self.draw()
        self.run_view.load_scene(self.scene)
        if switching:
            # Scene switching disposes Tk map widgets. Run their cyclic finalizers
            # on this UI thread before starting another background planning worker.
            gc.collect()
        self.session = None
        self.g1_panel.unbind_v4()
        self.api.single_scope.set(False)
        self.api.overlay.set("")
        self.api.start_region.set("")
        self.frame.set(self.scene["metadata"]["coordinate_frame"])
        self.scene_title.set(f"{self.scene['metadata'].get('scene_id', '')} · "
                             f"{len(self.scene['nodes'])} 个场景物体")
        if self.scene["metadata"].get("scene_id") == "synthetic_demo_not_for_robot":
            self.scene_title.set("合成示例 · 仅供离线预览")
        self.set_text(self.plan_box, "已加载场景，等待任务。")
        self.log(self.scene_title.get())

    def replace_input(self, text):
        self.instruction.delete("1.0", "end")
        self.instruction.insert("1.0", text)

    def pick_reply(self, indexes):
        if self.pending_choice and indexes:
            self.replace_input(str(self.pending_choice["question"].rows[indexes[0]]["id"]))
            self.instruction.focus_set()

    def cancel_choice(self):
        if self.pending_choice:
            self.pending_choice = None
            self.dialogue.options.pack_forget()
            self.submit_button.configure(text="运行任务")
            self.replace_input("")
            self.dialogue.say("客户端", "已取消这条请求，可输入新任务。")
            self.instruction.focus_set()

    def enter_task(self, event):
        if event.state & 1:  # Shift+Enter inserts a newline.
            return None
        self.send_chat()
        return "break"

    def send_chat(self, continuation=False, cable=False):
        if self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip is not None:
            self.status.set("当前任务尚未结束，输入框中的下一条指令已保留。")
            return
        try:
            self.run_prompt(continuation, cable=cable)
        except (ValueError, OSError) as exc:
            self.dialogue.say("客户端", "fail · " + str(exc))
            self.log("任务请求：" + str(exc))
            self.status.set(str(exc))
            self.instruction.tag_add("sel", "1.0", "end-1c")
            self.instruction.focus_set()

    def choice_context(self, cable):
        return (self.scene["folder"], self.scene["graph_hash"], self.api.single_scope.get(),
                self.api.overlay.get(), self.api.start_region.get(), self.api.v4_execution.get(),
                self.g1_panel.ctl.connection_id if cable else None)

    def chat_finished(self, owner, report, *, search=False):
        from .task_dialogue import result_line
        if self.chat_job and self.chat_job[0] == owner:
            _, original = self.chat_job
            self.chat_job = None
            self.dialogue.say("客户端", result_line(report, search))
            if self.instruction.get("1.0", "end-1c") == original:
                self.replace_input("")
            if not (self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip):
                self.submit_button.configure(state="normal")
                self.cable_button.configure(state="normal")

    def run_prompt(self, continuation=False, *, cable=False):
        from . import v5_task_route as v5route
        from .task_dialogue import reply_id
        if self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip is not None:
            raise ValueError("请先结束当前任务并核对导航终态。")
        text = self.instruction.get("1.0", "end-1c")
        choices = {}
        pending = self.pending_choice
        if pending:
            cable, continuation = pending["cable"], pending["continuation"]
            if pending["context"] != self.choice_context(cable):
                self.cancel_choice()
                raise ValueError("场景、执行设置或网桥连接已变化，请重新发起任务。")
            question = pending["question"]
            self.dialogue.say("你", text.strip())
            try:
                oid = reply_id(text, question.rows)
            except ValueError as exc:
                self.dialogue.say("客户端", str(exc))
                self.instruction.tag_add("sel", "1.0", "end-1c")
                return
            choices = {**pending["choices"], question.key: oid}
            self.dialogue.say("客户端", f"已选择 {question.phrase}（ID {oid}）。")
            text = pending["text"]
            self.pending_choice = None
            self.dialogue.options.pack_forget()
            self.submit_button.configure(text="运行任务")
            self.replace_input(text)
        elif text.strip():
            self.dialogue.say("你", text.strip())
        # Every task goes through the V5 route: known targets (with or without ID,
        # one or more ordered visits) -> V4 nodes; an unknown white bowl -> HUME/V5
        # tabletop or open search; anything else is refused with guidance.
        if continuation:
            if not self.can_continue():
                raise ValueError("只能在上一批导航观察确认完成后接续导航。")
            cable = bool(backend.read(self.session / "v4_job.json").get("cable_task_id"))
        self.cable_authorization = None
        binding_scene = self.scene
        if cable:
            import uuid
            from . import cable_area_619 as area
            panel = self.g1_panel
            if self.api.v4_execution.get() != "field_g1_619":
                raise ValueError("网线区直发需要选择 619 G1 执行方式。")
            grid = area.checked_grid(self.scene)
            binding_scene = area.binding_scene(self.scene, grid)
            available = {n["id"] for n in binding_scene["nodes"]}
            for oid in v5route.ANY_ID.findall(text):
                if int(oid) not in available:
                    raise ValueError(f"ID {oid} 在网线区外或缺少可用站位。")
        try:
            route = v5route.classify(text, binding_scene, choices=choices)
        except v5route.ChoiceRequired as question:
            self.pending_choice = dict(text=text, cable=cable, continuation=continuation,
                context=self.choice_context(cable), choices=choices, question=question)
            mode = "网线区直发" if cable else ("接续运行" if continuation else "运行任务")
            ids = "、".join(str(n["id"]) for n in question.rows)
            self.dialogue.say("客户端", f"你指的是哪个 {question.phrase}？候选 ID：{ids}。回复后继续「{mode}」。")
            self.dialogue.offer(question.rows)
            self.submit_button.configure(text="发送选择")
            self.replace_input("")
            self.instruction.focus_set()
            return
        if cable:
            panel.check_cable_ready()
            route["cable_task_id"] = uuid.uuid4().hex
            self.cable_authorization = (route["cable_task_id"], panel.ctl.connection_id)
        if continuation and route["route"] != v5route.KNOWN:
            raise ValueError("只能在上一批导航观察确认完成后接续导航。")
        self.last_route = route
        self.log("V5 路由：" + route["route"] + (
            "｜" + "，".join(f"{b['phrase']}→ID {b['object_id']}" for b in route["bindings"])
            if route["route"] == v5route.KNOWN else "｜最多 %d 站" % route["max_rounds"]))
        if route["route"] in v5route.SEARCH_ROUTES:
            self.hume_panel.start(text, route)
            if self.hume_panel.active():
                self.chat_job = (self.hume_panel.search, text)
                self.dialogue.say("客户端", "已开始搜索，等待 HUME 提出检查位置。")
                self.status.set(self.hume_panel.state.get())
            else:
                self.dialogue.say("客户端", "任务未启动。")
            return
        self.continuing = continuation
        try:
            self.api.start("single_goal" if len(route["visits"]) == 1 else "ordered_goals",
                           v5_route=route)
            if self.api.busy:
                self.chat_job = (self.api.active_job, text)
                self.dialogue.say("客户端", "已开始规划；站位就绪后按网线区授权发送。" if cable
                                  else "已开始规划，请在导航页查看当前节点。")
            else:
                self.dialogue.say("客户端", "任务未启动。")
        finally:
            self.continuing = False

    def poll(self):
        try:
            self.refresh_visits()
            busy = self.api.busy or self.hume_panel.active() or self.g1_panel.ctl.trip is not None
            self.submit_button.configure(state="disabled" if busy else "normal")
            self.cable_button.configure(state="disabled" if busy or self.pending_choice else "normal")
            self.pause_button.configure(state="normal" if self.can_pause_unsent() else "disabled")
            available = any(t["scene_hash"] == self.scene["graph_hash"] for t in self.paused_tasks) if self.scene else False
            self.restore_button.configure(state="normal" if available and not busy and not self.pending_choice else "disabled")
            self.continue_button.configure(state="normal" if not busy and not self.pending_choice and self.can_continue()
                                           else "disabled")
        except (OSError, json.JSONDecodeError):
            # The V4 worker may still be writing its first memory or final summary.
            pass
        finally:
            self.root.after(250, self.poll)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, default=backend.DEFAULT_SCENE)
    parser.add_argument("--smoke-test", action="store_true", help="Open, lay out, assert disabled motion, then close; no network")
    parser.add_argument("--g1-619", action="store_true",
                        help="Open the current 619 task workbench; no connection or send")
    parser.add_argument("--hume", action="store_true",
                        help="Open the same task workbench on its tabletop observation page")
    args = parser.parse_args(argv)
    configure_dpi()
    root = tk.Tk()
    try:
        app = Console(root, args.scene, open_g1_619=args.g1_619, open_hume=args.hume)
    except Exception as exc:
        if args.smoke_test:
            root.destroy()
            raise
        messagebox.showerror("窗口启动失败", str(exc), parent=root)
        root.destroy()
        return 2
    if args.smoke_test:
        root.update()
        assert app.send_button.instate(["disabled"])
        assert app.scene["nodes"]
        assert app.session is None and app.tail is None
        assert app.submit_button.winfo_rooty() + app.submit_button.winfo_height() < root.winfo_rooty() + root.winfo_height()
        assert (app.tabs.select() == str(app.g1_panel)) is not args.hume
        assert (app.tabs.select() == str(app.hume_panel)) is args.hume
        assert not app.hume_panel.active()
        assert app.g1_panel.ctl.client is None and app.g1_panel.send_button.instate(["disabled"])
        root.after(100, root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
