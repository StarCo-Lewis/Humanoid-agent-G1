"""Offline self-check for the native Linux 619 field console (no network, no robot).

    python3 -m embodied_pipeline.ui.linux_check            # full check
    python3 -m embodied_pipeline.ui.linux_check --planner  # Fast Downward only

Levels: OK, 提示 (optional piece missing; the window still opens), 需处理 (the window
cannot open or Chinese text would be unreadable). Exit code 1 if anything is 需处理.
The Fast Downward check runs one tiny local planning task; a driver script alone
(fast-downward.py without builds/release/bin/downward) is never reported as usable.
"""
import argparse
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

OK, HINT, FAIL = "OK", "提示", "需处理"
APT = "sudo apt install python3-tk fonts-noto-cjk"  # core: main window + Chinese text
APT_CAMERA = ("可选相机组件（需启用 universe 源）：sudo apt install python3-pil "
              "python3-pil.imagetk python3-zmq")
BUILD_HINT = "在 Linux 上运行 ./start_619_linux.sh --build-planner 用包内源码重新编译"
DOMAIN = """(define (domain check) (:requirements :strips)
 (:predicates (at ?x) (link ?x ?y))
 (:action go :parameters (?a ?b) :precondition (and (at ?a) (link ?a ?b))
  :effect (and (at ?b) (not (at ?a)))))
"""
PROBLEM = """(define (problem check-1) (:domain check) (:objects a b)
 (:init (at a) (link a b)) (:goal (at b)))
"""


class Report:
    def __init__(self):
        self.rows = []

    def add(self, level, item, detail):
        self.rows.append((level, item, detail))
        print("[{}] {}：{}".format(level, item, detail), flush=True)

    def failed(self):
        return any(level == FAIL for level, _, _ in self.rows)


def check_python(report):
    version = "{}.{}.{}".format(*sys.version_info[:3])
    level = OK if sys.version_info >= (3, 10) else FAIL
    report.add(level, "Python", "{} ({})".format(version, sys.executable)
               + ("" if level == OK else "；需要 3.10 及以上（Ubuntu 22.04 系统 python3 即可）"))


def check_tk(report):
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except ImportError as exc:
        report.add(FAIL, "Tk", "无法导入 tkinter（{}）。{}".format(exc, APT))
        return
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY")
                                                  or os.environ.get("WAYLAND_DISPLAY")):
        report.add(FAIL, "图形显示", "没有 DISPLAY/WAYLAND_DISPLAY；请在工作站桌面会话中启动")
        return
    try:
        root = tk.Tk()
        root.withdraw()
    except tk.TclError as exc:
        report.add(FAIL, "图形显示", "Tk 无法打开窗口：{}".format(exc))
        return
    try:
        from . import ui_fonts
        try:
            system = root.tk.call("::tk::pkgconfig", "get", "fontsystem")
        except tk.TclError:
            system = "unknown"
        families = tuple(tkfont.families(root))
        report.add(OK, "Tk", "Tk {} · 字体系统 {} · {} 个字体族".format(
            root.tk.call("info", "patchlevel"), system, len(families)))
        problem = ui_fonts.problem(root)
        if problem:
            report.add(FAIL, "中文字体（Tk 实际可用）", problem)
        else:
            chosen = ui_fonts.pick(families)
            report.add(OK, "中文字体（Tk 实际可用）", chosen)
    finally:
        root.destroy()
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            out = subprocess.run([fc_list, ":lang=zh", "family"], capture_output=True,
                                 text=True, timeout=15).stdout
            count = len({line for line in out.splitlines() if line.strip()})
            report.add(OK if count else HINT, "fc-list 中文字体（仅参考）",
                       "{} 个；以上方 Tk 结果为准".format(count))
        except (OSError, subprocess.SubprocessError):
            pass


def check_optional(report):
    for module, use, package in (
            ("PIL", "CORAL 图像保存", "python3-pil"),
            ("PIL.ImageTk", "单拍窗口图像预览", "python3-pil.imagetk"),
            ("zmq", "CORAL 相机读取", "python3-zmq")):
        try:
            importlib.import_module(module)
            report.add(OK, module, use)
        except Exception as exc:  # ImportError or a broken binary module
            report.add(HINT, module, "{} 不可用（{}）；主界面照常打开。{}（本项 {}）"
                       .format(use, type(exc).__name__, APT_CAMERA, package))


def check_scene(report):
    from . import field_backend as backend
    from .navigation_plot import DEFAULT_GRID
    scene = Path(backend.DEFAULT_SCENE)
    missing = [n for n in ("scene_graph.json", "scene_graph_edges.json", "scene_metadata.json")
               if not (scene / n).is_file()]
    report.add(FAIL if missing else OK, "默认场景",
               "{}{}".format(scene, "；缺少 " + "、".join(missing) if missing else ""))
    grid = Path(DEFAULT_GRID)
    if scene == backend.SAMPLE_SCENE and not grid.is_file():
        report.add(HINT, "导航栅格 npz", "使用合成示例。现场地图未随源码发布，不能用示例导航。")
    else:
        report.add(OK if grid.is_file() else FAIL, "导航栅格 npz",
                   str(grid) if grid.is_file() else "缺少 {}（候选站位/地图需要）".format(grid))
    try:
        from tools.room_recursive_segments_v3 import DEFAULT_LIBRARY
    except Exception as exc:
        report.add(FAIL, "技能目录", "无法加载 V4 规划代码：{}".format(exc))
        return
    library = Path(DEFAULT_LIBRARY)
    if not library.is_file():
        report.add(FAIL, "技能目录", "缺少 {}（V4 节点技能匹配需要）".format(library))
        return
    try:
        import json
        skills = json.loads(library.read_text(encoding="utf-8")).get("skills")
        if not skills:
            raise ValueError("没有 skills 列表")
        report.add(OK, "技能目录", "{}（{} 项）".format(library.name, len(skills)))
    except (ValueError, AttributeError) as exc:
        report.add(FAIL, "技能目录", "{} 无法解析：{}".format(library, exc))


def check_teleimager(report):
    """Optional TeleImager single shot: file presence only, nothing is imported or run."""
    from . import teleimager_capture as tele
    problems = tele.missing()
    python, scripts = tele.paths()
    if problems:
        report.add(HINT, "TeleImager 单拍（可选）", "；".join(problems)
                   + "。主界面与 CORAL 不受影响")
    else:
        report.add(OK, "TeleImager 单拍（可选）", "{} · {}".format(
            python, scripts / "camera_stream.py"))


def check_v5(report):
    from . import hume_field_session as hume
    paths = hume.default_paths()
    v5, hume_root = paths["v5_root"], paths["hume_root"]
    if not v5:
        report.add(HINT, "V5", "未设置 V5_REPO，也未在 deps/ha_v5_hypothesis_619 找到；"
                   "导航可用，HUME 搜索不可用")
    else:
        try:
            loaded = hume.load_v5(v5)
            report.add(OK, "V5", str(loaded["root"]))
        except Exception as exc:
            report.add(HINT, "V5", "{} 无法加载：{}".format(v5, exc))
    if not hume_root:
        report.add(HINT, "HUME", "未设置 V5_HUME_ROOT，也未在 deps/HUME-upstream 找到")
    elif not (Path(hume_root) / "hume" / "planning" / "solver.py").is_file():
        report.add(HINT, "HUME", "{} 不是 HUME 作者仓库（缺 hume/planning/solver.py）"
                   .format(hume_root))
    else:
        report.add(OK, "HUME", hume_root)
    report.add(OK if os.environ.get("DASHSCOPE_API_KEY") else HINT, "DASHSCOPE_API_KEY",
               "已设置（不显示值）" if os.environ.get("DASHSCOPE_API_KEY")
               else "未设置；也可在界面里临时输入，只在本进程内存使用")


def check_planner(report, fd=None, timeout=120):
    fd = fd or os.environ.get("V5_FAST_DOWNWARD", "")
    if not fd:
        report.add(HINT, "Fast Downward", "未设置 V5_FAST_DOWNWARD，也未在 deps/fast-downward "
                   "找到；HUME 将用 V5 自带的两步计划读取器")
        return
    driver = Path(fd)
    binary = driver.parent / "builds" / "release" / "bin" / "downward"
    if not driver.is_file():
        report.add(FAIL, "Fast Downward", "{} 不存在".format(driver))
        return
    if not binary.is_file():
        report.add(FAIL, "Fast Downward", "只有 driver，未编译（缺 {}）。{}".format(binary,
                                                                           BUILD_HINT))
        return
    with tempfile.TemporaryDirectory(prefix="fd_check_") as tmp:
        Path(tmp, "domain.pddl").write_text(DOMAIN)
        Path(tmp, "problem.pddl").write_text(PROBLEM)
        plan = Path(tmp, "plan")
        command = [sys.executable, str(driver), "--plan-file", str(plan), "domain.pddl",
                   "problem.pddl", "--search", "astar(blind())"]
        try:
            done = subprocess.run(command, cwd=tmp, capture_output=True, text=True,
                                  timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            report.add(FAIL, "Fast Downward", "自检无法运行：{}".format(exc))
            return
        output = done.stdout + done.stderr
        if plan.is_file() and "go a b" in plan.read_text().lower():
            report.add(OK, "Fast Downward", "{}（本地小任务求解通过）".format(binary))
        elif "GLIBC" in output:
            report.add(FAIL, "Fast Downward", "二进制与本机系统库不兼容（{}）。{}".format(
                next(line for line in output.splitlines() if "GLIBC" in line).strip(),
                BUILD_HINT))
        else:
            tail = " | ".join(output.strip().splitlines()[-3:])
            report.add(FAIL, "Fast Downward", "自检失败（退出码 {}）：{}。{}".format(
                done.returncode, tail, BUILD_HINT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner", action="store_true", help="only check Fast Downward")
    args = parser.parse_args(argv)
    report = Report()
    if args.planner:
        check_planner(report)
        return 1 if report.failed() else 0
    if Path("/proc/version").is_file() and "microsoft" in Path("/proc/version").read_text(
            errors="ignore").lower():
        report.add(HINT, "环境", "检测到 WSL；工作站原生 Linux 不需要 WSL")
    check_python(report)
    check_tk(report)
    check_optional(report)
    check_teleimager(report)
    check_scene(report)
    check_v5(report)
    check_planner(report)
    print("结论：" + ("有需处理项；主界面仍可尝试打开，但请先按提示处理" if report.failed()
                      else "可以启动"), flush=True)
    return 1 if report.failed() else 0


if __name__ == "__main__":
    raise SystemExit(main())
