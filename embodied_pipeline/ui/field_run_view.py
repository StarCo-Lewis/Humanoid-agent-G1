"""Passive per-visit feedback and measured trajectories for the unified 619 console."""
import math
from tkinter import ttk

from . import field_backend
from .navigation_view import NavigationView
from ..execution.g1_619_call import FRAME_619


class FieldRunView(ttk.Frame):
    def __init__(self, parent, console):
        super().__init__(parent, padding=6)
        self.console = console
        self.scene_key = None
        self.map = None
        self.preview_pending = False
        self.notice = ttk.Label(self, text="")
        self.notice.pack(anchor="w")
        columns = ("visit", "target", "phase", "remaining", "arrival", "surface")
        self.visits = ttk.Treeview(self, columns=columns, show="headings", height=4)
        for key, label, width in zip(columns,
                ("站次", "目标物体", "导航反馈", "剩余距离（米）", "V4 到达核验", "桌面观察"),
                (48, 145, 210, 100, 100, 190)):
            self.visits.heading(key, text=label)
            self.visits.column(key, width=width)
        scroll = ttk.Scrollbar(self, command=self.visits.yview)
        self.visits.configure(yscrollcommand=scroll.set)
        table = ttk.Frame(self)
        table.pack(fill="x")
        self.visits.pack(in_=table, side="left", fill="x", expand=True)
        scroll.pack(in_=table, side="right", fill="y")

    def load_scene(self, scene):
        key = (scene["graph_hash"], scene["edges_hash"], scene["metadata_hash"])
        if self.scene_key == key:
            return
        self.close()
        if self.map is not None:
            self.map.destroy()
            self.map = None
        self.scene_key = key
        self.visits.delete(*self.visits.get_children())
        meta = scene["metadata"]
        if meta.get("coordinate_frame") == FRAME_619 and meta.get("scene_id") == "D3-619_v1":
            self.map = NavigationView(self, self.console)
            self.map.pack(fill="both", expand=True)
            self.notice.configure(text="当前场景 · 逐站保留导航回执和独立核验。")
        else:
            self.notice.configure(text="当前场景没有匹配的 619 导航栅格。")

    def close(self):
        if self.map is not None:
            self.map.close()

    def refresh_candidate(self):
        if self.map is not None and not self.preview_pending:
            self.preview_pending = True
            self.after_idle(self._preview)

    def _preview(self):
        self.preview_pending = False
        if self.map is None or self.map.error:
            return
        panel = self.console.g1_panel
        node = panel.v4
        goals = []
        if node is not None and not node.get("request_id"):
            try:
                pose = {key: float(panel.inputs[field].get())
                        for key, field in (("x", "gx"), ("y", "gy"), ("yaw", "gyaw"))}
            except ValueError:
                pose = {}
            if pose and all(math.isfinite(v) for v in pose.values()):
                goals.append({"target_element_id": node["target"], "goal": pose})
        evidence = self.map.live or self.map.empty
        evidence.consume({"type": "candidate_goals", "data": {"goals": goals}}, record=False)
        self.map.invalidate()

    def event(self, kind, node, row=None, verdict=None):
        """Display errors cannot interrupt dispatch, receipts, or observation recording."""
        try:
            self._update(kind, node, row or {}, verdict or {})
        except Exception as exc:
            self.notice.configure(text=f"轨迹或反馈显示出错：{exc}")

    def _update(self, kind, node, row, verdict):
        command_id = node["command"]["command_id"]
        if kind == "bound":
            if not self.visits.exists(command_id):
                self.visits.insert("", "end", iid=command_id, values=(
                    len(self.visits.get_children()) + 1, f'{node["target"]} · {node["label"]}',
                    "待批准", "", "待核验", ""))
                self.visits.see(command_id)
            return
        if not self.visits.exists(command_id):
            return
        if kind == "unbound":
            path = node["directory"] / "verdict.json"
            if path.is_file():
                result = field_backend.read(path)["conclusion"]
                self.visits.set(command_id, "arrival", result)
                if self.map is not None and node.get("request_id"):
                    self.map.observe({"type": "visit_verification", "request_id": node["request_id"],
                                      "data": {"command_id": command_id, "conclusion": result,
                                               "verdict_file": str(path)}}, node["folder"])
            if not node.get("request_id"):
                self.visits.set(command_id, "phase", "节点结束，无已确认发送的请求")
            return
        if kind == "surface":
            self.visits.set(command_id, "surface", row["observation_label"])
            if self.map is not None:
                self.map.observe({"type": "surface_observation", "request_id": row["request_id"],
                                  "data": {k: row[k] for k in ("command_id", "hypothesis_id",
                                           "observation", "this_trip_confirmed", "observation_id")}})
            return
        rid = node.get("request_id")
        if not rid:
            return
        if kind == "sent":
            row = {"type": "dispatch_reserved", "coordinate_frame": FRAME_619,
                   "request_id": rid, "data": {"target_element_id": node["target"],
                   "goal": node["config"]["request"]["goal"], "source_action_id": command_id}}
            label = "已单发，等待接收"
        else:
            if row.get("type") == "connection_lost" and not row.get("request_id"):
                if row.get("data", {}).get("execution_state_unknown") is not True:
                    if self.map is not None:
                        self.map.observe(row, node["folder"])
                    return
                row = dict(row, request_id=rid)
            if row.get("request_id") != rid:
                return
            data = row.get("data") or {}
            if kind == "feedback":
                label = str(data.get("stage") or "执行中")
                self.visits.set(command_id, "remaining", data.get("remaining_dist", ""))
            else:
                label = verdict.get("label") or verdict.get("code") or kind
        self.visits.set(command_id, "phase", label)
        if self.map is not None:
            self.map.observe(row, node["folder"])
