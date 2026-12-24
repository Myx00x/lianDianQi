# -*- coding: utf-8 -*-
"""右下角一闪即逝的提示窗口。

关键约束：**不能抢前台焦点** —— 暂停键常在游戏里按，
一旦 toast 抢了焦点，玩家就被切出游戏了。
所以只用 overrideredirect + topmost，不调 focus_force / grab_set。
"""

import tkinter as tk

from . import win32 as w

BG = "#17181b"
TEXT = "#e8eaed"
GREEN = "#22c55e"
AMBER = "#f59e0b"


class Toast(tk.Toplevel):
    """屏幕右下角的短提示，1 秒后自己消失。"""

    def __init__(self, master, text, scale=1.0, ok=False):
        super().__init__(master)
        self.overrideredirect(True)
        self.title("连点器提示")       # 别和主窗口同名，按标题找窗口会找错
        self.configure(bg=BG)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 0.94)
        except Exception:
            pass

        font = ("Microsoft YaHei UI", -int(13 * scale), "bold")
        tk.Label(self, text=text, bg=BG, fg=GREEN if ok else AMBER,
                 font=font, padx=int(14 * scale),
                 pady=int(9 * scale)).pack()

        self.update_idletasks()
        ww, hh = self.winfo_reqwidth(), self.winfo_reqheight()
        sw, sh = w.screen_size()
        m = int(14 * scale)
        # 和状态浮窗一样留 40 缩放像素，避开任务栏
        self.geometry("%dx%d+%d+%d" % (ww, hh, sw - ww - m,
                                       sh - hh - m - int(40 * scale)))

    def show(self, ms=1000):
        self.after(ms, self.destroy)
