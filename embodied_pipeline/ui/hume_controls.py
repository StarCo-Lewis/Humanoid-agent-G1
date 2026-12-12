"""Console tab: optional HUME/V5 white-bowl search driving field V4 rounds on the G1 page.

Tk thread only, except ``navigate`` (worker thread), which talks to Tk through
``self.events``. Nothing is sent from here: each proposed anchor becomes one
field_g1_619 V4 task, approved and sent once on the 619 G1 page as usual.
"""
from datetime import datetime
import json
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import uuid

from . import field_backend as files, v4_field_runner as runner
from . import hume_field_session as hume, table_inspection as table
from . import v5_task_route as v5route
from . import coral_observe, teleimager_capture
from .v4_controls import NO_ROOM_INDEX_GUIDE
from .v4_field_bridge import G1FieldExecutor

BACKEND_LABELS = {"Qwen（付费在线，DashScope 官方端点）": "qwen",
                  "离线演练（作者 HUME + 夹具补全，非模型）": "offline_fixture"}
KEY_ENV = "DASHSCOPE_API_KEY"
LOCAL_VISION = "本机视觉服务"
CLOUD_VISION = "在线千问（百炼北京）"
PLANNER_MODEL = "使用 HUME 提案模型"


def image_readings(report):
    """Per-round camera image readings (opinion only) and capture failures, for display."""
    from .coral_preview import describe_reading
    lines = []
    for entry in report.get("rounds", []):
        capture = (entry.get("navigation") or {}).get("arrived_capture") or {}
        if not capture or capture.get("camera_arrival"):
            continue
        where = f"{entry.get('hypothesis_id')} {entry.get('anchor_label')}（ID {entry.get('anchor_id')}）"
        reading = capture.get("unverified_image_reading")
        if reading:
            lines.append(f"{where} 相机图像判读（仅供参考，未核验站位/拍摄时刻）："
                         + describe_reading(reading) + f"；HUME {capture.get('hume_status')}")
        else:
            lines.append(f"{where} 自动桌检未得到判读：{capture.get('reason')}")
    return lines


class HumePanel(ttk.Frame):
    def __init__(self, parent, console):
        super().__init__(parent, padding=12)
        self.console = console
        paths = hume.default_paths()
        self.backend = tk.StringVar(value=next(iter(BACKEND_LABELS)))
        self.model = tk.StringVar(value="qwen3.8-flash")
        self.v5_root = tk.StringVar(value=paths["v5_root"])
        self.hume_root = tk.StringVar(value=paths["hume_root"])
        self.fast_downward = tk.StringVar(value=paths["fast_downward"])
        self.state = tk.StringVar(value="未运行。锚点由模型提出，本页不预选任何桌面。")
        self.round_text = tk.StringVar(value="")
        self.surface = tk.StringVar(value="")
        self.this_trip = tk.BooleanVar(value=False)
        self.evidence = tk.StringVar()
        self.note = tk.StringVar()
        self.events = queue.Queue()
        self.pending_adopt = []
        self.search = None      # Current FieldSearch, until its summary arrives.
        self.identity = None    # Scene identity the search is bound to.
        self.config = None
        self.injected_key = False
        self.shown_round = None
        self.closed = False
        self.coral_preview = None
        self.inspection_mode = tk.StringVar(value="人工录入")
        self.site_adapter = tk.StringVar(value=os.environ.get("V5_TABLE_SITE_ADAPTER",
                                                "embodied_pipeline.ui.unitree_observe:create_site"))
        self.vision_model = tk.StringVar(value=os.environ.get("V5_TABLE_VISION_MODEL", ""))
        self.vision_port = tk.StringVar(value=os.environ.get("V5_TABLE_VISION_PORT", "8000"))
        self.vision_backend = tk.StringVar(value=LOCAL_VISION)
        self.cloud_model = tk.StringVar(value=PLANNER_MODEL)
        self.inspection_factory = lambda: table.configured(
            *self.vision_settings()[:3],
            cloud_key=self.cloud_vision_key())
        self.policy_factory = hume.make_policy  # Tests inject a fake transport here.
        self.build()
        self.after(200, self.poll)

    # -- layout ---------------------------------------------------------------
    def build(self):
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.stop_button = ttk.Button(row, text="停止 HUME 搜索（非急停）", state="disabled",
                                      command=lambda: self.guard(self.stop))
        self.stop_button.pack(side="left", padx=6)
        ttk.Label(self, textvariable=self.state, wraplength=1000,
                  foreground="#17253e").pack(anchor="w", pady=6)
        ttk.Label(self, textvariable=self.round_text, wraplength=1000,
                  justify="left").pack(anchor="w")
        ttk.Label(row, text="到站检查方式").pack(side="left")
        self.mode_box = ttk.Combobox(row, textvariable=self.inspection_mode,
                                    values=("人工录入", "自动桌面检查"), state="readonly", width=16)
        self.mode_box.pack(side="left")
        shots = row
        if teleimager_capture.on_platform():
            # Linux: own line under the controls so narrow windows never clip the shots.
            shots = ttk.Frame(self)
            shots.pack(fill="x", pady=(4, 0), after=row)
            ttk.Label(shots, text="相机单拍（仅预览）").pack(side="left", padx=6)
        self.coral_button = ttk.Button(shots, text="CORAL 单拍测试", command=self.open_coral)
        self.coral_button.pack(side="left", padx=8)
        self.teleimager_button = None
        if teleimager_capture.on_platform():  # Linux workstation only; Windows unchanged.
            self.teleimager_button = ttk.Button(shots, text="TeleImager 单拍",
                                                command=self.open_teleimager)
            self.teleimager_button.pack(side="left")
        self.auto_box = ttk.LabelFrame(self, text="本次会话 · 真机自动桌检", padding=8)
        self.auto_box.columnconfigure(1, weight=1)
        ttk.Label(self.auto_box, text="视觉判读").grid(row=0, column=0, sticky="w")
        selector = ttk.Combobox(self.auto_box, values=(LOCAL_VISION, CLOUD_VISION),
                                textvariable=self.vision_backend, state="readonly")
        selector.grid(row=0, column=1, sticky="ew")
        local_fields = []
        for i, (label, var) in enumerate((("现场采图适配器（模块:工厂）", self.site_adapter),
                                         ("本机视觉模型 ID", self.vision_model),
                                         ("127.0.0.1 服务端口", self.vision_port))):
            caption = ttk.Label(self.auto_box, text=label)
            caption.grid(row=i+1, column=0, sticky="w")
            if var is self.site_adapter:
                entry = ttk.Combobox(self.auto_box, textvariable=var,
                                     values=(coral_observe.SITE_SPEC, "embodied_pipeline.ui.unitree_observe:create_site"))
            else:
                entry = ttk.Entry(self.auto_box, textvariable=var)
            entry.grid(row=i+1, column=1, sticky="ew")
            if i > 0:
                local_fields.extend((caption, entry))
        cloud_caption = ttk.Label(self.auto_box, text="在线多模态模型 ID")
        cloud_entry = ttk.Combobox(self.auto_box, textvariable=self.cloud_model,
                                   values=(PLANNER_MODEL, "qwen3.7-plus", "qwen3-vl-plus"))
        self.cloud_entry = cloud_entry
        cloud_caption.grid(row=2, column=0, sticky="w")
        cloud_entry.grid(row=2, column=1, sticky="ew")
        notice = ttk.Label(self.auto_box, wraplength=440)
        notice.grid(row=4, column=0, columnspan=2, sticky="w")
        def show_backend(*_):
            online = self.vision_backend.get() == CLOUD_VISION
            for widget in (cloud_caption, cloud_entry):
                if online:
                    widget.grid()
                else:
                    widget.grid_remove()
            for widget in local_fields:
                if online:
                    widget.grid_remove()
                else:
                    widget.grid()
            notice.configure(text="到站后将本趟 JPEG、目标描述与视点描述发送至阿里云百炼，按调用计费。密钥取自「设置」。"
                             if online else "到达后请求新帧，视觉模型在本机判读。")
        self.vision_backend.trace_add("write", show_backend)
        show_backend()
        self.check_config = ttk.Button(self.auto_box, text="检查桌检配置", command=self.check_table_config)
        self.check_config.grid(row=5, column=0, sticky="w")
        self.table_check_status = tk.StringVar()
        ttk.Label(self.auto_box, textvariable=self.table_check_status, wraplength=360).grid(
            row=6, column=0, columnspan=2, sticky="w")
        for var in (self.site_adapter, self.vision_model, self.vision_port, self.vision_backend,
                    self.cloud_model, self.model):
            var.trace_add("write", lambda *_: self.table_check_status.set(""))
        box = ttk.LabelFrame(self, text="人工模式 · 桌面观察", padding=8)
        self.manual_box = box
        self.mode_box.bind("<<ComboboxSelected>>", lambda event: self.show_inspection_mode())
        box.pack(fill="x", pady=(8, 0))
        self.surface_buttons = {}
        for key, label in hume.SURFACE.items():
            self.surface_buttons[key] = ttk.Radiobutton(box, text=label, value=key,
                                                        variable=self.surface)
            self.surface_buttons[key].pack(anchor="w")
        ttk.Checkbutton(box, variable=self.this_trip,
                        text="本趟到达后由现场人员亲眼/本趟拍摄确认（不是历史图像、不是从导航成功推断）"
                        ).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="证据文件（可空，仅记录路径与 SHA256，软件不识别内容）").pack(side="left")
        ttk.Entry(row, textvariable=self.evidence).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="选择…", command=self.pick_evidence).pack(side="left")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="备注").pack(side="left")
        ttk.Entry(row, textvariable=self.note).pack(side="left", fill="x", expand=True)
        self.surface_button = ttk.Button(box, text="提交桌面观察", state="disabled",
                                         command=lambda: self.guard(self.submit_surface))
        self.surface_button.pack(anchor="w", pady=(4, 0))
        ttk.Label(box, text="按本次任务观察：找碗时任何颜色均可；指定颜色时须核对颜色。"
                  "“不确定”不会被当成桌上没有；“没有”需要完整查看桌面。",
                  foreground="#475569").pack(anchor="w")

    def show_inspection_mode(self):
        if self.inspection_mode.get() == "自动桌面检查":
            self.manual_box.pack_forget()
            self.auto_box.pack(fill="x", pady=(8, 0))
        else:
            self.auto_box.pack_forget()
            self.manual_box.pack(fill="x", pady=(8, 0))

    def open_coral(self):
        from .coral_preview import CoralPreview
        if self.coral_preview is None or not self.coral_preview.winfo_exists():
            self.coral_preview = CoralPreview(self)
        else:
            self.coral_preview.deiconify()
            self.coral_preview.lift()

    def open_teleimager(self):
        """Preview-only shot; the click is the only trigger and nothing is bound."""
        from .coral_preview import TeleImagerPreview
        window = getattr(self, "teleimager_preview", None)
        if window is None or not window.winfo_exists():
            self.teleimager_preview = TeleImagerPreview(self)
        else:
            window.deiconify()
            window.lift()

    def qwen_key(self):
        return os.environ.get(KEY_ENV, "").strip() or self.console.api.key.get().strip()

    def qwen_vision_model(self):
        return self.model.get() if self.cloud_model.get() == PLANNER_MODEL else self.cloud_model.get()

    def cloud_vision_key(self):
        if self.vision_backend.get() == CLOUD_VISION:
            return self.qwen_key()
        return None

    def vision_settings(self):
        model = self.vision_model.get()
        if self.vision_backend.get() == CLOUD_VISION:
            model = self.qwen_vision_model()
        return (self.site_adapter.get(), model, self.vision_port.get(), self.vision_backend.get())

    def check_table_config(self):
        settings = self.vision_settings()
        key = self.cloud_vision_key()
        self.check_config.configure(state="disabled")
        self.table_check_status.set("正在检查桌检配置…")

        def check():
            try:
                vision = table.configured(*settings[:3], cloud_key=key).vision
                if key is None:
                    vision.check_model()
                    message = "已加载采图适配器，服务列出了所选模型。真机新帧仍需到站验证。"
                else:
                    message = "已加载采图适配器并填写云端密钥。尚未发图或验证云端访问权限。"
                if settings[0].strip() == coral_observe.SITE_SPEC:
                    message += " CORAL 只提供图像判读，缺少独立站位证据时核验为未决。"
            except Exception as exc:
                message = str(exc)
            self.events.put(("table_config", settings, message))

        threading.Thread(target=check, daemon=True).start()

    def build_settings(self, parent):
        box = ttk.LabelFrame(parent, text="桌面搜索 · HUME/V5", padding=8)
        box.pack(fill="x", pady=6)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="提案后端").pack(side="left")
        ttk.Combobox(row, textvariable=self.backend, values=tuple(BACKEND_LABELS),
                     state="readonly", width=40).pack(side="left", padx=4)
        ttk.Label(row, text="Qwen 模型").pack(side="left")
        ttk.Entry(row, textvariable=self.model, width=18).pack(side="left", padx=4)
        ttk.Label(row, text=f"人工录入和自动桌检均最多 {hume.MAX_ROUNDS} 站；每轮至多 1 次模型请求"
                  ).pack(side="left")
        for label, var, env in (("V5 仓库根目录", self.v5_root, hume.ENV["v5_root"]),
                                ("HUME 作者仓库", self.hume_root, hume.ENV["hume_root"]),
                                ("Fast Downward（可空）", self.fast_downward,
                                 hume.ENV["fast_downward"])):
            row = ttk.Frame(box)
            row.pack(fill="x")
            ttk.Label(row, text=f"{label}（{env}）", width=34).pack(side="left")
            ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
        ttk.Label(box, text="Fast Downward 为空时使用 V5 自带的两步计划读取器（InspectionPlanReader）；"
                  "求解器与路径须对应现场运行环境。\n"
                  f"Qwen 密钥只取环境变量 {KEY_ENV} 或设置中的密钥框（仅本进程内存，结束即移除）；"
                  "不写入参数、日志或请求审计。范围声明（单区 / overlay）沿用 V4 设置。",
                  foreground="#475569").pack(anchor="w")

    def guard(self, fn):
        try:
            fn()
        except Exception as exc:
            self.state.set("未执行：" + str(exc))
            self.console.log("HUME/V5：" + type(exc).__name__ + ": " + str(exc))

    def pick_evidence(self):
        path = filedialog.askopenfilename(parent=self, title="选择本趟观察证据文件")
        if path:
            self.evidence.set(path)

    # -- session --------------------------------------------------------------
    def active(self):
        return self.search is not None

    def start(self, instruction, route=None):
        c, api = self.console, self.console.api
        if self.active():
            raise ValueError("HUME 搜索已在运行。")
        if api.busy or c.legacy_navigation_busy():
            raise ValueError("先结束当前规划或核对未决导航状态。")
        if c.g1_panel.ctl.trip is not None:
            raise ValueError("请先在“导航与到达确认”核对上次请求的终态。")
        route = route or v5route.classify(instruction, c.scene)
        if (route["route"] not in v5route.SEARCH_ROUTES
                or route["original_instruction"] != instruction
                or route["scene_identity"] != runner.scene_identity(c.scene)):
            raise ValueError("当前 V5 搜索支持寻找碗、确认承托表面。")
        scope = "open" if route["route"] in (v5route.OPEN, v5route.BOWL_OPEN) else "tabletop"
        if scope == "open" and self.inspection_mode.get() == "自动桌面检查":
            raise ValueError("开放搜索的锚点不只是桌面；自动桌面检查只适用于桌面，"
                             "请把到站检查方式改为“人工录入”，或在任务中限定桌面。")
        overlay = api.overlay.get().strip()
        if not overlay and not api.single_scope.get():
            raise ValueError(NO_ROOM_INDEX_GUIDE)
        backend = BACKEND_LABELS[self.backend.get()]
        for label, var in (("V5 仓库根目录", self.v5_root), ("HUME 作者仓库", self.hume_root)):
            if not var.get().strip():
                raise ValueError(f"缺少{label}；填写路径或设置环境变量后再运行。")
        data, start, basis = runner.scene_for_run(
            c.scene, api.single_scope.get(), overlay, api.start_region.get().strip())
        config = {"task_instruction": instruction, "backend": backend, "model": self.model.get().strip(),
                  "v5_root": self.v5_root.get().strip(), "hume_root": self.hume_root.get().strip(),
                  "fast_downward": self.fast_downward.get().strip(),
                  "limit": route["max_rounds"], "timeout": 60.0}
        v5 = hume.load_v5(config["v5_root"])
        data, inventory, review = v5route.search_scene(data, route["route"])
        inspection = (self.inspection_factory()
                      if self.inspection_mode.get() == "自动桌面检查" else None)
        cable_task_id = route.get("cable_task_id")
        if cable_task_id:
            from . import cable_area_619 as area
            inventory = area.restricted_inventory(inventory, c.scene, area.checked_grid(c.scene), inspection)
            review = {**(review or {}), "cable_station_bounds_xy": area.BOUNDS,
                      "cable_task_id": cable_task_id}
        if inventory is None:
            _, anchors, _ = v5["search"].inventory(data)
        else:
            _, anchors, _ = inventory(data, v5["search"])
        if not anchors:
            if cable_task_id:
                raise ValueError("当前网线区内没有符合本次搜索条件的可用观察站位；未发送导航。")
            raise ValueError("当前场景没有可检查的锚点（桌面搜索只用 table / table top / "
                             "table surface）。")
        captions = {n["id"]: n.get("caption", "") for n in data["nodes"]}
        injected = False
        if backend == "qwen":
            if not config["model"]:
                raise ValueError("填写 Qwen 模型 ID。")
            if not os.environ.get(KEY_ENV, "").strip():
                if not api.key.get().strip():
                    raise ValueError(f"请在“设置”中填写 Qwen 密钥，或设置 {KEY_ENV}。")
                injected = True
            if messagebox.askyesno(
                    "HUME/V5 付费提案",
                    f"将向 DashScope 官方端点发送任务句、{len(anchors)} 个锚点描述与已核验反馈，"
                    f"模型 {config['model']}，最多 {config['limit']} 次请求，可能计费。\n"
                    + ("网线区内逐站直接发送。继续？" if cable_task_id else
                       "每一站都需要在“导航与到达确认”中批准后发送。继续？"),
                    parent=self) is not True:
                return
        out = (files.ROOT / "outputs/real_scene_runs"
               / ("field_hume_" + datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]))
        if injected:
            os.environ[KEY_ENV] = api.key.get().strip()
        try:
            policy, describe, v5 = self.policy_factory(
                config, {a.id: captions[a.id] for a in anchors}, out / "model_calls")
            nav_scope = (c.scene, runner.scene_identity(c.scene), api.single_scope.get(), overlay)
            def navigate(round_dir, anchor, room, *, station=None):
                return self.navigate(round_dir, anchor, room, station=station,
                                     owner=search, scope=nav_scope)
            search = hume.FieldSearch(out, data, start, basis, policy, describe, v5,
                                      navigate, task_instruction=instruction, inspection=inspection,
                                      surface_event=lambda row: self.events.put(("surface", search, row)),
                                      limit=config["limit"], scope=scope, inventory=inventory,
                                      map_review=review)
            search.cable_task_id = cable_task_id
        except Exception:
            if injected:
                os.environ.pop(KEY_ENV, None)
            raise
        self.injected_key, self.config = injected, {"overlay": overlay,
                                                     "single": api.single_scope.get()}
        self.search, self.identity = search, runner.scene_identity(c.scene)
        self.mode_box.configure(state="disabled")
        self.show_inspection_mode()
        labels = hume.surface_labels(search.target, scope)
        for key, button in self.surface_buttons.items():
            value = key.replace("white_bowl", search.target.replace(" ", "_"))
            button.configure(text=labels[value], value=value)
        self.shown_round = None
        self.scene_for_rounds = c.scene
        kind = "开放搜索" if scope == "open" else "桌面搜索"
        self.state.set(f"HUME 运行中 · V5 {kind}（最多 {config['limit']} 站） · {describe['backend']} · 求解器 {describe['solver']}"
                       f"{' · FD ' + describe['fast_downward'] if describe['fast_downward'] else ''}"
                       f"｜输出 {out}")
        self.round_text.set("等待模型/作者 HUME 提出第一个桌面假设…")
        c.log("HUME/V5 搜索开始：" + str(out))

        def work():
            try:
                report = search.run()
            except Exception as exc:  # run() already saves a summary; this is a last guard.
                report = {"status": "error", "stop": {"error_type": type(exc).__name__,
                                                      "detail": str(exc)}}
            self.events.put(("done", search, report))
        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        if not self.active():
            return
        self.search.request_stop("operator_stop_not_physical_stop")
        api = self.console.api
        if api.busy and api.running_execution == G1FieldExecutor.mode:
            api.abandon_node()
        self.state.set("已请求停止 HUME 搜索（不是急停；已发送运动仍须现场处理）。")

    def shutdown(self):
        self.closed = True
        if self.active():
            self.search.request_stop("window_closed")

    def navigate(self, round_dir, anchor, room, *, station=None, owner, scope):
        """Worker thread: one field V4 task to the proposed anchor via the G1 page."""
        if owner.stop_requested():
            return {"status": "stopped", "stop": "search_stopped_before_navigation"}
        scene, identity, single, overlay = scope
        if owner.scope == "open":
            # The search copy may relabel reviewed nodes; V4 binds the source label.
            instruction = f"Navigate to the {v5route.navigation_phrase(scene, anchor.id)}."
        else:
            instruction = f"Navigate to the {anchor.label} (ID {anchor.id})."
        folder = runner.prepare(
            scene, instruction, "single_goal",
            declared_single=single, overlay_path=overlay,
            start_region=room if overlay else "",
            execution=G1FieldExecutor.mode, cable_task_id=owner.cable_task_id)
        hume.save(round_dir / "v4_round.json", {"v4_session": folder.name,
                                                 "v4_folder": str(folder),
                                                 "instruction": instruction})
        inspection = owner.inspection
        if inspection and owner.cable_task_id:
            from . import cable_area_619 as area
            node = next(n for n in scene["nodes"] if n["id"] == anchor.id)
            station = area.calibrated_station(
                station or inspection.site.station(identity["graph_hash"], anchor.id),
                node, area.checked_grid(scene))
        observer = (inspection.arrival(folder, identity["graph_hash"], anchor, round_dir, station=station)
                    if inspection else None)
        if station is not None:
            hume.save(folder / "hume_observation_point.json", station)
        event, box = threading.Event(), {}
        self.events.put(("adopt", folder, event, box, owner))
        while not event.wait(.1):
            if self.closed:
                return {"status": "stopped", "stop": "window_closed", "v4_session": folder.name}
        if not box.get("ok"):
            return {"status": "stopped", "stop": box.get("reason"), "v4_session": folder.name}
        report = runner.run(folder, field_observer=observer) if observer else runner.run(folder)
        completed = report["task_status"] == "completed"
        self.console.api.events.put({"folder": folder, "v4": True,
                                     "exit_code": 0 if completed else 3, "message": ""})
        path = folder / "v4/task_memory.json"
        memory = files.read(path) if path.exists() else {}
        attempts = memory.get("attempts", [])
        last = attempts[-1] if attempts else {}
        sent = folder / "v4/nodes" / str(last.get("node_id")) / "sent.json"
        request_id = files.read(sent).get("request_id") if last and sent.exists() else None
        reached = any(v.get("object_id") == anchor.id
                      for v in memory.get("completed_visits", []))
        result = {"status": "completed" if completed and reached and request_id else "stopped",
                  "v4_session": folder.name, "instruction": instruction,
                  "v4_task_status": report["task_status"], "v4_stop": report.get("stop"),
                  "attempts": len(attempts), "node_id": last.get("node_id"),
                  "command_id": last.get("command_id"), "request_id": request_id,
                  "v4_conclusion": (last.get("result") or {}).get("conclusion"),
                  "current_room": memory.get("current_room"),
                  "arrival_basis": "G1 correlated terminal + operator arrival observation"}
        if observer:
            result.update(arrival_basis=observer.source, inspection_context=observer.receipt,
                          capture_trigger=inspection.trigger)
            if inspection.trigger == "settled":
                result["settled_evidence"] = observer.receipt
            if getattr(observer, "first_result", None) is not None:
                result["arrived_capture"] = observer.first_result
        if completed and not (reached and request_id):
            result["stop"] = "v4_completed_without_correlated_anchor_arrival"
        return result

    def adopt(self, folder, event, box, owner):
        c, api = self.console, self.console.api
        if owner is not self.search or owner.stop_requested():
            box.update(ok=False, reason="superseded_search")
            event.set()
            return True
        if api.busy:
            return False  # Previous round's V4 summary not processed yet; retry next tick.
        reason = None
        if self.search.stop_requested() or self.closed:
            reason = "hume_stopped_before_round"
        elif runner.scene_identity(c.scene) != self.identity:
            reason = "scene_changed"
        elif c.g1_panel.ctl.trip is not None:
            reason = "g1_request_still_pending"
        if reason is None:
            api.adopt_v4(folder, "single_goal", G1FieldExecutor.mode)
        box.update(ok=reason is None, reason=reason)
        event.set()
        return True

    def finish(self, report):
        owner = self.search
        if self.injected_key:
            os.environ.pop(KEY_ENV, None)
            self.injected_key = False
        self.search = None
        self.mode_box.configure(state="readonly")
        surface = report.get("supporting_surface")
        text = f"HUME 结束 · {report.get('status')}"
        if surface:
            source = "自动桌面检查" if surface.get("basis") == table.AUTO else "现场人员观察"
            text += f"｜{surface['answer']}（{source}）"
        readings = image_readings(report)
        if readings:
            text += "｜" + "；".join(readings)
        if not surface and report.get("stop"):
            text += "｜停止：" + json.dumps(report["stop"], ensure_ascii=False)[:600]
        self.state.set(text)
        self.console.status.set(text)
        self.console.log(text)
        if hasattr(self.console, "chat_finished"):
            self.console.chat_finished(owner, report, search=True)

    def poll(self):
        try:
            keep = []
            for item in self.pending_adopt:
                if not self.adopt(*item):
                    keep.append(item)
            self.pending_adopt = keep
            while not self.events.empty():
                row = self.events.get_nowait()
                if row[0] == "table_config":
                    self.check_config.configure(state="normal")
                    if row[1] == self.vision_settings():
                        self.table_check_status.set(row[2])
                elif row[0] == "adopt":
                    if not self.adopt(*row[1:]):
                        self.pending_adopt.append(row[1:])
                elif row[0] == "surface" and row[1] is self.search:
                    view = getattr(self.console, "run_view", None)
                    if view is not None:
                        view.event("surface", {"command": {"command_id": row[2]["command_id"]}}, row[2])
                elif row[0] == "done" and row[1] is self.search:
                    self.finish(row[2])
            search = self.search
            if search is not None and runner.scene_identity(self.console.scene) != self.identity:
                search.request_stop("scene_changed")
            current = search.current if search is not None else None
            if current is not None and current != self.shown_round:
                self.shown_round = current
                pending = files.read(current / "awaiting_surface_observation.json")
                self.surface.set("")
                self.this_trip.set(False)
                self.evidence.set("")
                self.note.set("")
                self.round_text.set(
                    f"{pending['hypothesis_id']}：已核验到达 {pending['anchor_label']}（ID "
                    f"{pending['anchor_id']}），V4 command {pending['command_id']}，G1 request "
                    f"{pending['request_id']}。请现场查看该桌面并在下方录入。")
                try:
                    self.console.tabs.select(self)
                except Exception:
                    pass
            elif search is not None and current is None and search.out.exists():
                rounds = sorted(search.out.glob("hypothesis-*/hypothesis.json"))
                if rounds:
                    last = files.read(rounds[-1])
                    self.round_text.set(
                        f"{last['hypothesis_id']}：{last['proposal_backend']} 提出{hume.target_label(search.target)}在 "
                        f"{last['anchor_label']}（ID {last['anchor_id']}）上；到“导航与到达确认”核对站位、"
                        "逐次批准单发。" + ("终态后自动检查。" if search.inspection else "终态后录入独立到达观察。"))
            self.surface_button.configure(state="normal" if current is not None else "disabled")
            self.stop_button.configure(state="normal" if self.active() else "disabled")
        except Exception as exc:
            self.state.set("HUME 页状态错误：" + str(exc))
        if not self.closed:
            self.after(200, self.poll)

    def submit_surface(self):
        search = self.search
        if search is None or search.current is None:
            raise ValueError("没有等待桌面观察的 HUME 轮次。")
        if not self.surface.get():
            raise ValueError("选择一种桌面观察结果。")
        observation = hume.record_surface(search.current, self.surface.get(),
                                          this_trip_confirmed=self.this_trip.get(),
                                          evidence_path=self.evidence.get(), note=self.note.get())
        view = getattr(self.console, "run_view", None)
        if view is not None:
            view.event("surface", {"command": {"command_id": observation["command_id"]}}, observation)
        self.state.set("桌面观察已保存（人工来源），等待核验与下一步；不会自动发送。")
