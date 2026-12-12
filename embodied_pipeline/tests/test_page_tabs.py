"""Offline Tk checks for the field console's page strip (no network, no robot)."""
import gc
import tkinter as tk
import unittest
from tkinter import ttk

from embodied_pipeline.ui import page_tabs
from embodied_pipeline.ui.page_tabs import PageTabs

NAMES = ("导航与到达确认", "场景图与访问顺序", "导航轨迹与反馈", "桌面观察", "设置", "本次记录")


class PageTabsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk display: {exc}")
        self.root.geometry("1200x300+0+0")
        self.book = ttk.Notebook(self.root)
        self.pages = []
        for name in NAMES:
            page = ttk.Frame(self.book)
            self.book.add(page, text=name)
            self.pages.append(str(page))
        self.strip = PageTabs(self.root, self.book)
        self.strip.pack(fill="x")
        self.book.pack(fill="both", expand=True)
        self.root.update()

    def tearDown(self):
        # Release Tk objects on Tk's owner thread; leftover widget/Variable cycles
        # otherwise finalize later in another module's worker thread (Tcl_AsyncDelete).
        for handle in self.root.tk.call("after", "info"):
            self.root.tk.call("after", "cancel", handle)
        self.root.destroy()
        self.strip = self.book = self.root = None
        gc.collect()

    def resize(self, width):
        self.root.geometry(f"{width}x300")
        self.root.update()
        self.strip.redraw()
        self.root.update()

    def centre(self, index, bottom=False):
        x0, y0, x1, y1 = self.strip.boxes[index]
        return int((x0 + x1) / 2), int(y1 - 2 if bottom else (y0 + y1) / 2)

    def click(self, index, bottom=False):
        x, y = self.centre(index, bottom)
        self.strip.event_generate("<Button-1>", x=x, y=y)
        self.root.update()

    def key(self, name):
        self.strip.event_generate(name)
        self.root.update()

    def title_colour(self, index):
        return self.strip.itemcget(f"title{index}", "fill")

    def assert_active(self, index):
        self.assertEqual(self.book.select(), self.pages[index])
        for i in range(len(NAMES)):
            self.assertEqual(self.title_colour(i) == page_tabs.ACTIVE_TEXT, i == index)
        self.assertEqual(len(self.strip.find_withtag("accent")), 1)
        ax = self.strip.coords(self.strip.find_withtag("accent")[0])
        x0, _, x1, _ = self.strip.boxes[index]
        self.assertTrue(x0 <= ax[0] < ax[2] <= x1)

    def test_names_order_icons_and_single_row_when_wide(self):
        self.assertEqual(self.strip.titles(), list(NAMES))
        self.assertEqual([self.strip.itemcget(f"title{i}", "text") for i in range(6)],
                         list(NAMES))
        self.assert_active(0)
        self.assertEqual(self.strip.mode["columns"], 6)
        self.assertTrue(self.strip.mode["icon"])
        for i in range(6):
            self.assertTrue(self.strip.find_withtag(f"icon{i}"), i)

    def test_widths_follow_real_titles(self):
        spans = [b[2] - b[0] for b in self.strip.boxes]
        # "场景图与访问顺序" (8 chars) gets a wider pill than "设置" (2 chars).
        self.assertGreater(spans[1], spans[4])

    def test_click_body_or_underline_and_external_select(self):
        self.click(3)
        self.assert_active(3)
        self.click(1, bottom=True)  # the accent line zone at the pill's bottom edge
        self.assert_active(1)
        self.click(5, bottom=True)
        self.assert_active(5)
        self.book.select(self.pages[4])  # code-driven switch, e.g. --hume
        self.root.update()
        self.assert_active(4)

    def test_keyboard_navigation_and_focus_ring(self):
        self.strip.focus_force()
        self.root.update()
        for name, expected in (("<Left>", 5), ("<Right>", 0), ("<Right>", 1), ("<End>", 5),
                               ("<Home>", 0), ("<Down>", 1), ("<Up>", 0)):
            self.key(name)
            self.assert_active(expected)
        self.assertEqual(len(self.strip.find_withtag("focus")), 1)
        self.key("<Return>")
        self.assert_active(0)
        self.key("<space>")
        self.assert_active(0)
        self.click(2)  # mouse use hides the keyboard ring
        self.assertEqual(self.strip.find_withtag("focus"), ())

    def test_hover(self):
        x, y = self.centre(2)
        self.strip.event_generate("<Motion>", x=x, y=y)
        self.root.update()
        self.assertEqual(self.title_colour(2), page_tabs.HOVER_TEXT)
        self.strip.event_generate("<Leave>")
        self.root.update()
        self.assertEqual(self.title_colour(2), page_tabs.TEXT)

    def test_narrow_widths_shrink_then_wrap_without_clipping(self):
        previous = 7
        for width in (900, 760, 620, 480, 360, 280, 200):
            self.resize(width)
            mode = self.strip.mode
            self.assertLessEqual(mode["columns"], previous)
            previous = mode["columns"]
            visible = self.strip.winfo_width()
            for i in range(6):
                tx0, _, tx1, _ = self.strip.bbox(f"title{i}")
                x0, y0, x1, y1 = self.strip.boxes[i]
                self.assertGreaterEqual(tx0, x0 - 1, (width, i))
                self.assertLessEqual(tx1, x1 + 1, (width, i))
                self.assertLessEqual(x1, visible, (width, i))
            self.assertLessEqual(self.strip.boxes[-1][3], int(self.strip.cget("height")))
        self.resize(1200)
        self.assertEqual(self.strip.mode["columns"], 6)


if __name__ == "__main__":
    unittest.main()
