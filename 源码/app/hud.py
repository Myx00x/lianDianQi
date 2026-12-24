# -*- coding: utf-8 -*-
"""屏幕角落的状态浮窗与托盘图标。

浮窗同时显示所有正在运行的任务，一眼能看出谁在跑、跑了多少次。
"""

import threading
import time
import tkinter as tk

from . import win32 as w

BG = "#17181b"
CARD = "#212328"
TEXT = "#e8eaed"
MUTED = "#8b9098"
GREEN = "#22c55e"
AMBER = "#f59e0b"

CORNER_NAMES = ["左上", "右上", "左下", "右下"]


class Hud(tk.Toplevel):
    """置顶小浮窗；默认鼠标穿透，不挡落点。"""

    def __init__(self, master, cfg, manager, scale=1.0):
        super().__init__(master)
        self.cfg = cfg
        self.manager = manager
        self.sc = scale
        self.overrideredirect(True)
        self.title("连点器浮窗")        # 别和主窗口同名，不然按标题找会找错
        self.configure(bg=BG)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 0.86)
        except Exception:
            pass
        self._rows = {}
        self._last_sig = None
        self._shown = True
        self._font_name = ("Microsoft YaHei UI", -int(12 * scale))
        self._font_data = ("Consolas", -int(12 * scale))
        self._holder = tk.Frame(self, bg=BG)
        self._holder.pack(fill="both", expand=True, padx=int(10 * scale),
                          pady=int(6 * scale))
        self.after(60, self._apply_click_through)
        self.refresh()

    # ---- 外观 ----
    def _apply_click_through(self):
        """只给浮窗自己加鼠标穿透。

        这里必须确认拿到的顶层窗口确实是浮窗：tkinter 的 Toplevel 有时
        会把自己的 Parent 指到主窗口上，一旦把 WS_EX_LAYERED 加到主窗口
        又没设 alpha，主窗口就会变成全透明，看起来像"程序没起来"。
        """
        GA_ROOT = 2
        try:
            hwnd = int(self.winfo_id())
            mine = w.user32.GetAncestor(hwnd, GA_ROOT) or hwnd
            main = 0
            try:
                if self.master is not None:
                    main = w.user32.GetAncestor(int(self.master.winfo_id()), GA_ROOT)
            except Exception:
                main = 0
            if main and mine == main:
                return          # 跟主窗口是同一个顶层，绝不能动
            w.set_click_through(mine, bool(self.cfg["hud_click_through"]))
        except Exception:
            pass

    def place_corner(self):
        self.update_idletasks()
        ww = max(self.winfo_reqwidth(), int(120 * self.sc))
        hh = max(self.winfo_reqheight(), int(34 * self.sc))
        sw, sh = w.screen_size()
        m = int(14 * self.sc)
        corner = self.cfg["hud_corner"]
        if corner == 0:
            x, y = m, m
        elif corner == 1:
            x, y = sw - ww - m, m
        elif corner == 2:
            x, y = m, sh - hh - m - int(40 * self.sc)
        else:
            x, y = sw - ww - m, sh - hh - m - int(40 * self.sc)
        self.geometry("%dx%d+%d+%d" % (ww, hh, x, y))

    # ---- 刷新 ----
    def _build_rows(self, items):
        for ch in self._holder.winfo_children():
            ch.destroy()
        self._rows.clear()
        for task in items:
            snap = task.snapshot()
            row = tk.Frame(self._holder, bg=BG)
            row.pack(fill="x", pady=(0, int(1 * self.sc)))
            dot = tk.Canvas(row, width=int(8 * self.sc), height=int(8 * self.sc),
                            bg=BG, highlightthickness=0, bd=0)
            dot.pack(side="left", padx=(0, int(6 * self.sc)))
            dot_id = dot.create_oval(0, 0, int(8 * self.sc), int(8 * self.sc),
                                     fill=GREEN, outline="")
            name = tk.Label(row, text=task.name[:12], bg=BG, fg=TEXT,
                            font=self._font_name, anchor="w")
            name.pack(side="left")
            data = tk.Label(row, text=self._fmt(snap, task), bg=BG, fg=MUTED,
                            font=self._font_data, anchor="e")
            data.pack(side="right", padx=(int(10 * self.sc), 0))
            self._rows[task.data["id"]] = (dot, dot_id, name, data)

    @staticmethod
    def _fmt(snap, task):
        """浮窗一行能显示多少就显示多少：次数、速度、实测间隔都塞进去。"""
        avg = snap.get("avg_ms") or 0
        if task.kind == "macro":
            tot = snap.get("total") or 0
            if tot:
                base = "%d/%d步 %d遍" % (snap.get("step", 0), tot,
                                        snap.get("rounds", 0) or 0)
            else:
                base = "%d 次" % snap["count"]
        else:
            base = "%s 次 %.0f/s" % ("{:,.0f}".format(snap["count"]),
                                     snap.get("cps", 0))
        if avg:
            base += " · %.1fms" % avg
        return base

    def refresh(self):
        items = [t for t in self.manager.tasks
                 if t.running and t.data["show_hud"]]
        if not items:
            if self._shown:
                self.withdraw()
                self._shown = False
            return
        if not self._shown:
            self.deiconify()
            self._shown = True
        sig = tuple(t.data["id"] for t in items)
        if sig != self._last_sig:
            self._build_rows(items)
            self._last_sig = sig
            self.place_corner()
        for task in items:
            snap = task.snapshot()
            row = self._rows.get(task.data["id"])
            if not row:
                continue
            dot, dot_id, name, data = row
            paused = snap.get("paused")
            dot.itemconfigure(dot_id, fill=AMBER if paused else GREEN)
            data.configure(text=self._fmt(snap, task),
                           fg=AMBER if paused else MUTED)
        # 数字变长会把窗口撑开，重新贴一次角，免得越界或被截断
        self.update_idletasks()
        need = self.winfo_reqwidth()
        if getattr(self, "_last_w", 0) != need:
            self._last_w = need
            self.place_corner()


class Tray:
    """托盘图标。pystray 在独立线程里跑，回调要投递给主线程，不能直接碰 tkinter。"""

    def __init__(self, post, on_show, on_stop_all, on_quit):
        self._post = post
        self.icon = None
        self._on_show = on_show
        self._on_quit = on_quit
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            return
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(33, 35, 40, 255))
        d.ellipse((14, 14, 50, 50), outline=(34, 197, 94, 255), width=4)
        d.ellipse((26, 26, 38, 38), fill=(34, 197, 94, 255))

        def _show(icon, item):
            self._post(self._on_show)

        def _stop(icon, item):
            self._post(on_stop_all)

        def _quit(icon, item):
            self._post(self._on_quit)

        self.icon = pystray.Icon(
            "liandianqi", img, "连点器",
            menu=pystray.Menu(
                pystray.MenuItem("显示窗口", _show, default=True),
                pystray.MenuItem("全部停止", _stop),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", _quit),
            ))
        threading.Thread(target=self.icon.run, daemon=True).start()

    def notify(self, text):
        if self.icon:
            try:
                self.icon.title = "连点器 · %s" % text
            except Exception:
                pass

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass
