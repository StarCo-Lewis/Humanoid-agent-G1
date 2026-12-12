"""One CJK-capable UI font family for the field console on Windows and Linux.

Windows keeps Microsoft YaHei UI. On Linux (e.g. Ubuntu 22.04 with fonts-noto-cjk)
the first installed CJK family below is used and Tk's named fonts follow it, so
Chinese labels never depend on a Windows-only family name. Tk builds without Xft
(families() == ('fixed',)) cannot show Chinese at all; `problem()` reports that.
"""
import tkinter as tk
from tkinter import font as tkfont

WINDOWS_FAMILY = "Microsoft YaHei UI"
CJK_FAMILIES = (WINDOWS_FAMILY, "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                "Source Han Sans CN", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
                "Droid Sans Fallback", "AR PL UMing CN", "Microsoft YaHei", "SimHei")
NAMED = ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
         "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont")
_chosen = None


def pick(families):
    installed = set(families)
    return next((name for name in CJK_FAMILIES if name in installed), None)


def problem(root):
    """Human-readable reason Chinese text will be unreadable in this Tk, else None."""
    families = tuple(tkfont.families(root))
    if set(families) <= {"fixed"}:
        return ("当前 Python 的 Tk 没有 Xft 字体支持（font.families() 只有 'fixed'），中文无法显示。"
                "请改用 Ubuntu 系统 /usr/bin/python3 并安装 python3-tk fonts-noto-cjk。")
    if pick(families) is None:
        return ("Tk 未找到中文字体（如 Noto Sans CJK SC）。请安装 fonts-noto-cjk 后重开窗口。")
    return None


def install(root):
    """Choose the family once per process and point Tk's named fonts at it."""
    global _chosen
    try:
        chosen = pick(tkfont.families(root))
    except tk.TclError:
        chosen = None
    if chosen is None:
        _chosen = _chosen or WINDOWS_FAMILY
        return None
    _chosen = chosen
    if chosen != WINDOWS_FAMILY:  # Windows look stays exactly as before
        for name in NAMED:
            try:
                tkfont.nametofont(name).configure(family=chosen)
            except tk.TclError:
                pass
    return chosen


def family():
    return _chosen or WINDOWS_FAMILY
