"""Segmented page strip for the field console's hidden-tab ttk.Notebook.

Drawn on one tk.Canvas: a soft track, a white rounded pill with navy bold text and a
short accent underline for the current page, and small vector line icons (no image
files, font glyphs or extra dependencies). The whole pill, underline included, is the
click target. Keyboard: Tab focuses the strip, arrows/Home/End move and select,
Enter/Space selects. Widths follow each title's real measured width; in narrow
windows padding shrinks, then icons hide, then the font steps down, then the strip
wraps to 3/2 columns and finally wraps long titles. It only selects notebook pages.
"""
import math
import tkinter as tk
from tkinter import font as tkfont

from . import ui_fonts

TRACK = "#e8edf3"
TRACK_EDGE = "#d5dde7"
TEXT = "#475569"
ICON = "#64748b"
HOVER_BG = "#f4f7fb"
HOVER_TEXT = "#0f172a"
ACTIVE_BG = "#ffffff"
ACTIVE_TEXT = "#17253e"
ACTIVE_EDGE = "#d3dce8"
SHADOW = "#d9e1eb"
ACCENT = "#2563eb"

ICON_SIZE = 14  # icon box, in points-ish units scaled by Tk scaling
ICON_SPAN = ICON_SIZE + 6  # icon plus gap before the title
# Roomiest first: (font step, side padding, icons). Icons stay while they fit, even at
# one point smaller; then they hide before the strip wraps.
STEPS = ((0, 14, True), (0, 9, True), (0, 6, True), (1, 7, True), (0, 7, False),
         (1, 5, False))

# Line icons on a 16x16 grid, in page order: navigate, map, trajectory, camera,
# gear, record. Each entry: (kind, coords, options).
ICONS = (
    (("poly", (8, 1.5, 14, 14.5, 8, 11, 2, 14.5), {}),),
    (("line", (1.5, 4, 6, 2, 10, 4, 14.5, 2, 14.5, 12, 10, 14, 6, 12, 1.5, 14, 1.5, 4), {}),
     ("line", (6, 2, 6, 12), {}), ("line", (10, 4, 10, 14), {})),
    (("line", (3.5, 12.5, 6.5, 12.5, 9.5, 4, 12.5, 4), {"smooth": True, "dash": (2, 2)}),
     ("oval", (3.5, 12.5, 1.8), {}), ("oval", (12.5, 4, 1.8), {"fill": True})),
    (("poly", (1.5, 5, 5, 5, 6.3, 3, 9.7, 3, 11, 5, 14.5, 5, 14.5, 13.5, 1.5, 13.5), {}),
     ("oval", (8, 9.2, 2.6), {})),
    (("gear", (8, 8), {}), ("oval", (8, 8, 1.8), {})),
    (("poly", (3, 1.5, 9.5, 1.5, 13, 5, 13, 14.5, 3, 14.5), {}),
     ("line", (9.5, 1.5, 9.5, 5, 13, 5), {}),
     ("line", (5.5, 8, 10.5, 8), {}), ("line", (5.5, 11, 10.5, 11), {})),
)


def ui_family(widget):
    """First installed CJK-capable family, else Tk's default (keeps Linux readable)."""
    return ui_fonts.pick(tkfont.families(widget)) or \
        tkfont.nametofont("TkDefaultFont").actual("family")


def split(title):
    """Break a long title into two even lines (CJK has no spaces to wrap at)."""
    words = title.split()
    if len(words) > 1:
        half = len(words) // 2
        return " ".join(words[:half]) + "\n" + " ".join(words[half:])
    half = (len(title) + 1) // 2
    return title[:half] + "\n" + title[half:]


def rounded(canvas, x0, y0, x1, y1, r, **options):
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    points = (x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
              x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0)
    return canvas.create_polygon(points, smooth=True, **options)


class PageTabs(tk.Canvas):
    def __init__(self, parent, notebook):
        super().__init__(parent, bg=TRACK, highlightthickness=1, highlightbackground=TRACK_EDGE,
                         highlightcolor=TRACK_EDGE, bd=0, takefocus=1, cursor="hand2",
                         height=36)
        self.notebook = notebook
        self.pages = list(notebook.tabs())
        size = abs(tkfont.nametofont("TkDefaultFont").actual("size")) or 9
        family = ui_family(self)
        self.fonts = {}
        for step in (0, 1):  # default size, then one point smaller for narrow windows
            points = max(7, size - step)
            self.fonts[step] = (tkfont.Font(self, family=family, size=points),
                                tkfont.Font(self, family=family, size=points, weight="bold"))
        self.unit = max(1.0, float(self.tk.call("tk", "scaling")) / (96 / 72))
        self.hovered = None
        self.cursor = self.current()
        self.keyboard = False
        self.boxes = []  # per page: (x0, y0, x1, y1) on the canvas
        self.mode = None
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self.click)
        self.bind("<Motion>", lambda e: self.hover(self.hit(e.x, e.y)))
        self.bind("<Leave>", lambda e: self.hover(None))
        self.bind("<FocusIn>", lambda e: self.redraw())
        self.bind("<FocusOut>", lambda e: self.focus_lost())
        for key in ("<Return>", "<space>", "<KP_Enter>"):
            self.bind(key, lambda e: self.choose(self.cursor))
        for key, step in (("<Left>", -1), ("<Right>", 1), ("<Up>", -1), ("<Down>", 1)):
            self.bind(key, lambda e, s=step: self.choose(self.cursor + s))
        self.bind("<Home>", lambda e: self.choose(0))
        self.bind("<End>", lambda e: self.choose(len(self.pages) - 1))
        notebook.bind("<<NotebookTabChanged>>", lambda e: self.sync(), add="+")
        self.redraw()

    # -- state -------------------------------------------------------------------
    def titles(self):
        return [self.notebook.tab(page, "text") for page in self.pages]

    def index(self, page):
        return self.pages.index(str(page)) if str(page) in self.pages else 0

    def current(self):
        return self.index(self.notebook.select())

    def select(self, page, focus=False):
        index = page if isinstance(page, int) else self.index(page)
        self.cursor = index
        self.notebook.select(self.pages[index])
        if focus:
            self.focus_set()
        self.redraw()
        return "break"

    def choose(self, index):
        self.keyboard = True
        return self.select(index % len(self.pages))

    def sync(self):
        self.cursor = self.current()
        self.redraw()

    def hit(self, x, y):
        for index, (x0, y0, x1, y1) in enumerate(self.boxes):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return index
        return None

    def click(self, event):
        index = self.hit(event.x, event.y)
        if index is not None:
            self.keyboard = False
            self.select(index, focus=True)
        return "break"

    def hover(self, index):
        if index != self.hovered:
            self.hovered = index
            self.redraw()

    def focus_lost(self):
        self.keyboard = False
        self.redraw()

    def has_focus(self):
        try:
            return self.focus_get() is self
        except (KeyError, tk.TclError):  # focus inside a combobox popdown etc.
            return False

    # -- layout ------------------------------------------------------------------
    def u(self, value):
        return value * self.unit

    def natural(self, title, font, pad, icon):
        width = font.measure(title) + 2 * self.u(pad)
        return width + (self.u(ICON_SPAN) if icon else 0)

    def plan(self, width):
        """Pick the roomiest arrangement that fits the available width."""
        titles = self.titles()
        inner = width - 2 * self.u(3)
        gap = self.u(2)
        for columns in (len(titles), 3, 2):
            for step, pad, icon in STEPS:
                bold = self.fonts[step][1]
                widths = [self.natural(t, bold, pad, icon) for t in titles]
                if columns == len(titles):
                    if sum(widths) + gap * (columns - 1) <= inner:
                        return dict(columns=columns, step=step, pad=pad, icon=icon,
                                    widths=widths, wrap=False)
                elif max(widths) <= (inner - gap * (columns - 1)) / columns:
                    return dict(columns=columns, step=step, pad=pad, icon=icon, widths=None,
                                wrap=False)
        return dict(columns=2, step=1, pad=4, icon=False, widths=None, wrap=True)

    def redraw(self):
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(self.cget("width")) or 600
        layout = self.plan(width)
        self.mode = layout
        normal, bold = self.fonts[layout["step"]]
        columns, gap, edge = layout["columns"], self.u(2), self.u(3)
        inner = width - 2 * edge
        line = bold.metrics("linespace")
        if layout["widths"]:  # one row: real title widths plus an equal share of slack
            slack = (inner - sum(layout["widths"]) - gap * (columns - 1)) / columns
            spans = [w + slack for w in layout["widths"]]
        else:
            spans = [(inner - gap * (columns - 1)) / columns] * len(self.pages)
        lines = [1] * len(self.pages)
        if layout["wrap"]:
            room = max(1, spans[0] - 2 * self.u(layout["pad"]))
            lines = [1 if bold.measure(t) <= room else
                     max(2, math.ceil(bold.measure(t) / 2 / room) * 2) for t in self.titles()]
        row_lines = {}
        for index, count in enumerate(lines):
            row_lines[index // columns] = max(row_lines.get(index // columns, 1), count)
        vpad = self.u(7)
        self.boxes = []
        top, x, row = edge, edge, 0
        current = self.current()
        for index, title in enumerate(self.titles()):
            if index and index % columns == 0:
                top += line * row_lines[row] + 2 * vpad + gap
                x, row = edge, row + 1
            box = (x, top, x + spans[index], top + line * row_lines[row] + 2 * vpad)
            self.boxes.append(box)
            self.draw_tab(index, title, box, layout, normal, bold, current)
            x += spans[index] + gap
        total = int(round(top + line * row_lines[row] + 2 * vpad + edge))
        if int(self.cget("height")) != total:
            self.configure(height=total)

    def draw_tab(self, index, title, box, layout, normal, bold, current):
        x0, y0, x1, y1 = box
        active = index == current
        hovered = index == self.hovered and not active
        radius = self.u(7)
        if active:
            rounded(self, x0, y0 + 1, x1, y1 + 1, radius, fill=SHADOW, outline="")
            rounded(self, x0, y0, x1, y1, radius, fill=ACTIVE_BG, outline=ACTIVE_EDGE)
        elif hovered:
            rounded(self, x0, y0, x1, y1, radius, fill=HOVER_BG, outline="")
        if self.keyboard and index == self.cursor and self.has_focus():
            rounded(self, x0 + 1, y0 + 1, x1 - 1, y1 - 1, radius, fill="", outline=ACCENT,
                    width=max(1.5, self.u(1.2)), tags=("focus",))
        font = bold if active else normal
        colour = ACTIVE_TEXT if active else (HOVER_TEXT if hovered else TEXT)
        icon_colour = ACCENT if active else (HOVER_TEXT if hovered else ICON)
        room = x1 - x0 - 2 * self.u(layout["pad"])
        width = min(bold.measure(title), room)
        content = width + (self.u(ICON_SPAN) if layout["icon"] else 0)
        left = (x0 + x1 - content) / 2
        middle = (y0 + y1) / 2
        if layout["icon"]:
            self.draw_icon(index, left, middle - self.u(ICON_SIZE) / 2, icon_colour)
            left += self.u(ICON_SPAN)
        if layout["wrap"] and bold.measure(title) > room:
            title = split(title)
        self.create_text(left + width / 2, middle, text=title, font=font, fill=colour,
                         width=room if layout["wrap"] else 0, justify="center",
                         tags=("title", f"title{index}"))
        if active:
            half = content / 2 + self.u(2)
            centre = (x0 + x1) / 2
            stroke = max(2, self.u(2))
            self.create_line(centre - half, y1 - stroke, centre + half, y1 - stroke,
                             fill=ACCENT, width=stroke, capstyle="round", tags=("accent",))

    def draw_icon(self, index, x, y, colour):
        s = self.unit * ICON_SIZE / 16
        width = max(1.3, 1.3 * self.unit)
        tags = ("icon", f"icon{index}")

        def pts(coords):
            return [x + c * s if i % 2 == 0 else y + c * s for i, c in enumerate(coords)]
        for kind, coords, opts in ICONS[index % len(ICONS)]:
            if kind == "poly":
                self.create_polygon(pts(coords), fill="", outline=colour, width=width,
                                    joinstyle="round", tags=tags)
            elif kind == "line":
                dash = opts.get("dash")
                self.create_line(pts(coords), fill=colour, width=width, capstyle="round",
                                 joinstyle="round", smooth=opts.get("smooth", False),
                                 dash=tuple(max(1, int(d * s)) for d in dash) if dash else "",
                                 tags=tags)
            elif kind == "oval":
                cx, cy, r = coords
                self.create_oval(x + (cx - r) * s, y + (cy - r) * s, x + (cx + r) * s,
                                 y + (cy + r) * s, outline=colour, width=width,
                                 fill=colour if opts.get("fill") else "", tags=tags)
            elif kind == "gear":
                cx, cy, r = x + coords[0] * s, y + coords[1] * s, 4.6 * s
                self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=colour, width=width,
                                 tags=tags)
                for tooth in range(8):
                    a = tooth * math.pi / 4
                    self.create_line(cx + r * math.cos(a), cy + r * math.sin(a),
                                     cx + 6.6 * s * math.cos(a), cy + 6.6 * s * math.sin(a),
                                     fill=colour, width=width * 1.4, capstyle="round",
                                     tags=tags)
