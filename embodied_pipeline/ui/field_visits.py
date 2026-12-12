"""Draft ordered visits and display V4 evidence. This module never dispatches."""
from . import v4_field_runner as runner


def selected_prompt(text, node, append):
    if node.get("active", True) is not True:
        raise ValueError("该物体在当前场景未激活。")
    # A label can contain punctuation outside the planner's phrase grammar.
    phrase = f"{node['object_tag']} (ID {node['id']})"
    try:
        representable = runner.parse_instruction("Navigate to the " + phrase) == [phrase]
    except ValueError:
        representable = False
    if not representable:
        phrase = f"ID {node['id']}"
    if not append or not text.strip():
        return "Navigate to the " + phrase + "."
    try:
        before = runner.parse_instruction(text)
        prefix = text.rstrip().rstrip("。.?!？！")
        if any("\u3400" <= ch <= "\u9fff" for ch in prefix):
            draft = f"{prefix}，然后去 {phrase}。"
        else:
            draft = f"{prefix}, then navigate to the {phrase}."
        if runner.parse_instruction(draft) == before + [phrase]:
            return draft
    except ValueError:
        pass
    raise ValueError("只可向导航任务追加访问。请先编辑任务，或点击“填入任务框”换成所选物体。")


def visit_rows(phrases, offset, memory, summary, current, phase):
    completed = {v["visit_event_id"]: v for v in memory.get("completed_visits", [])}
    attempts = {a["visit_event_id"]: a for a in memory.get("attempts", [])}
    stop = (summary or {}).get("stop") or {}
    rows = []
    for i, phrase in enumerate(phrases, 1):
        vid = f"visit_{i:03d}"
        done, last = completed.get(vid), attempts.get(vid)
        if done:
            status = f"观察已确认 · ID {done['object_id']}"
        elif last and last["result"]["conclusion"] != "success":
            status = {"failure": "失败", "uncertain": "不确定"}.get(
                last["result"]["conclusion"], "未确认")
        elif stop and stop.get("visit_event_id") == vid:
            status = "已停止 · " + str(stop.get("stop_reason", stop.get("reason", "")))
        elif stop:
            status = "未完成 · 任务已停"
        elif current and current.get("visit_event_id") == vid:
            status = phase
        else:
            status = "待访问"
        rows.append((offset + i, phrase, status))
    return rows
