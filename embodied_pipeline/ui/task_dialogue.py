"""Inline field-task conversation and operator choices. No motion commands."""
import json
import re
import tkinter as tk
from tkinter import ttk

from . import ui_fonts


def reply_id(text, rows):
    text = re.sub(r"^(?:我选(?:择)?|选择)\s*", "", text.strip()).rstrip("。").strip()
    match = re.fullmatch(r"(?:ID\s*[:：#]?\s*)?(\d+)", text, re.I)
    if match and int(match[1]) in {r["id"] for r in rows}:
        return int(match[1])
    ordinal = re.fullmatch(r"第\s*(\d+|[一二三四五六七八九十])\s*(?:个|把|项|张)?", text)
    if ordinal:
        value = ordinal[1]
        index = int(value) if value.isdigit() else "一二三四五六七八九十".index(value) + 1
        if 1 <= index <= len(rows):
            return rows[index - 1]["id"]
    raise ValueError("请选择列表中的物体，或回复其 ID（也可以回复“第二个”）。")


def result_line(report, search=False):
    status = report.get("status" if search else "task_status")
    if status == "paused":
        return "已暂停，可在此输入另一条任务。"
    surface = report.get("supporting_surface") or {}
    if status == "completed":
        if (report.get("v5_support_check") or {}).get("verified") is False:
            return "fail · 导航已完成，承托关系仍未核实。"
        if search and not surface:
            return "fail · 搜索结束，缺少已核验的承托物结果。"
        if search:
            from .hume_field_session import target_label
            return f"success · 已确认{target_label(report.get('target', 'white bowl'))}在 {surface.get('label', '物体')}（ID {surface['anchor_id']}）上。"
        prefix = "模拟" if report.get("execution") == "simulated" else ""
        return f"success · {prefix}导航任务已完成。"
    stop = report.get("stop")
    if stop == "search_budget_exhausted":
        return "fail · 搜索预算已用完，目标位置仍未确定。"
    if stop in ("model_proposed_no_location", "no_untried_supported_anchor"):
        return "fail · 没有下一个可检查的候选，目标位置仍未确定。"
    if isinstance(stop, dict) and stop.get("stop_reason") == "not_submitted":
        detail = stop.get("detail")
        if isinstance(detail, dict) and detail.get("submit_invoked") is False:
            reason = str(detail.get("error") or "任务在派发前停止").removeprefix("ValueError: ")
            return f"fail · 当前节点未发送。{reason}"
    attempts = report.get("attempts") or []
    if attempts and (attempts[-1].get("result") or {}).get("conclusion") == "uncertain":
        return "fail · 本次到达核验未决，任务未完成。"
    if isinstance(stop, dict):
        stop = stop.get("detail") or json.dumps(stop, ensure_ascii=False)
    return "fail · " + str(stop or "未取得可核验的任务结果。")[:450]


class TaskDialogue(ttk.Frame):
    def __init__(self, parent, select, cancel):
        super().__init__(parent)
        history = ttk.Frame(self)
        history.pack(fill="both", expand=True)
        self.history = tk.Text(history, height=6, width=1, wrap="word", state="disabled", padx=6,
                               pady=4, spacing3=3, font=(ui_fonts.family(), 10))
        scroll = ttk.Scrollbar(history, command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        self.history.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.history.tag_configure("你", foreground="#245781")
        self.history.tag_configure("客户端", foreground="#16634d")
        self.options = ttk.Frame(self)
        self.listbox = tk.Listbox(self.options, height=3, exportselection=False)
        bar = ttk.Scrollbar(self.options, command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=bar.set)
        self.listbox.pack(side="left", fill="x", expand=True)
        bar.pack(side="left", fill="y")
        self.listbox.bind("<<ListboxSelect>>", lambda e: select(self.listbox.curselection()))
        ttk.Button(self.options, text="取消本次请求", command=cancel).pack(side="left", padx=4)

    def say(self, who, message):
        self.history.configure(state="normal")
        self.history.insert("end", who + "　", who)
        self.history.insert("end", message + "\n")
        self.history.configure(state="disabled")
        self.history.see("end")

    def offer(self, rows):
        self.listbox.delete(0, "end")
        for i, node in enumerate(rows, 1):
            caption = " ".join((node.get("caption") or "").split())
            self.listbox.insert("end", f"{i}.  ID {node['id']}  {node['object_tag']}  {caption}")
        self.options.pack(fill="x")
