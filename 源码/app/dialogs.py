# -*- coding: utf-8 -*-
"""深色弹窗：输入、确认、提示、列表。

系统自带的 simpledialog / messagebox 是白底浅色的，按钮还是英文 OK/Cancel，
跟主界面完全不是一套。这里自己画一套，样式跟主窗口保持一致。
"""

import os
import tkinter as tk
import tkinter.font as tkfont

from . import win32 as W

BG = "#17181b"
CARD = "#212328"
CARD2 = "#282b31"
LINE = "#33373d"
TEXT = "#e8eaed"
MUTED = "#8b9098"
DIM = "#5a6068"
GREEN = "#22c55e"
RED = "#ef4444"
BLUE = "#3b82f6"
AMBER = "#f59e0b"

_FONT = "Microsoft YaHei UI"
_MONO = "Consolas"


def _scale_of(parent):
    """从任意窗口推算缩放：优先用主窗口挂着的那个。"""
    try:
        root = parent.winfo_toplevel()
        while root.master is not None:
            root = root.master
        sc = getattr(root, "_ldq_scale", None)
        if sc:
            return float(sc)
    except Exception:
        pass
    try:
        return max(1.0, parent.winfo_fpixels("1i") / 96.0)
    except Exception:
        return 1.0


def set_window_icon(win):
    """给窗口一个自己的图标，否则 Tk 会给个羽毛，很突兀。"""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return
    try:
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(33, 35, 40, 255))
        d.ellipse((14, 14, 50, 50), outline=(34, 197, 94, 255), width=4)
        d.ellipse((26, 26, 38, 38), fill=(34, 197, 94, 255))
        photo = ImageTk.PhotoImage(img)
        win.iconphoto(False, photo)
        win._ldq_icon = photo          # 留住引用，不然会被回收
    except Exception:
        pass


class DarkDialog:
    """所有弹窗的底座：深色、居中、Esc 取消、Enter 确认。"""

    def __init__(self, parent, title, subtitle="", width=380, sc=None):
        self.parent = parent
        self.sc = sc or _scale_of(parent)
        self.result = None
        self.top = tk.Toplevel(parent)
        self.top.title(title)
        self.top.configure(bg=BG)
        self.top.transient(parent)
        self.top.resizable(False, False)
        self.top.protocol("WM_DELETE_WINDOW", self.cancel)
        self._apply_dark_bar()
        set_window_icon(self.top)

        self.body = tk.Frame(self.top, bg=BG)
        self.body.pack(fill="both", expand=True, padx=self.s(18), pady=self.s(14))

        if title:
            tk.Label(self.body, text=title, bg=BG, fg=TEXT,
                     font=self.font(15, bold=True), anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(self.body, text=subtitle, bg=BG, fg=MUTED,
                     font=self.font(11), anchor="w", justify="left",
                     wraplength=self.s(width - 40)).pack(fill="x",
                                                         pady=(self.s(4), 0))

        self._width = width

    # ---- 基础 ----
    def s(self, n):
        return max(1, int(round(n * self.sc)))

    def font(self, pt, bold=False):
        return tkfont.Font(family=_FONT, size=-int(pt * self.sc),
                           weight="bold" if bold else "normal")

    def _apply_dark_bar(self):
        """标题栏也换成深色，否则顶上一条亮白很扎眼。"""
        try:
            self.top.update_idletasks()
            hwnd = int(self.top.winfo_id())
            root = W.user32.GetAncestor(hwnd, 2) or hwnd      # GA_ROOT
            W.set_dark_title(root)
        except Exception:
            pass

    def buttons(self, ok_text="确定", cancel_text="取消", danger=False,
                on_ok=None, extra=None):
        bar = tk.Frame(self.body, bg=BG)
        bar.pack(fill="x", pady=(self.s(16), 0))
        ok = tk.Label(bar, text=ok_text, bg=RED if danger else GREEN,
                      fg="#ffffff" if danger else "#0b1a10",
                      font=self.font(12, bold=True),
                      padx=self.s(20), pady=self.s(7), cursor="hand2")
        ok.pack(side="right")
        ok.bind("<Button-1>", lambda e: (on_ok or self.ok)())
        if cancel_text:
            no = tk.Label(bar, text=cancel_text, bg=CARD2, fg=MUTED,
                          font=self.font(12), padx=self.s(16), pady=self.s(7),
                          cursor="hand2")
            no.pack(side="right", padx=(0, self.s(8)))
            no.bind("<Button-1>", lambda e: self.cancel())
        if extra:
            for text, cmd in extra:
                b = tk.Label(bar, text=text, bg=BG, fg=AMBER, font=self.font(11),
                             padx=self.s(8), pady=self.s(7), cursor="hand2")
                b.pack(side="left")
                b.bind("<Button-1>", lambda e, c=cmd: c())
        return ok

    def finish(self):
        """摆好位置、抓焦点、进入模态。"""
        self.top.update_idletasks()
        ww = self.top.winfo_reqwidth()
        hh = self.top.winfo_reqheight()
        sw, sh = W.screen_size()
        x = y = None
        try:
            self.parent.update_idletasks()
            px = self.parent.winfo_rootx()
            py = self.parent.winfo_rooty()
            pw = self.parent.winfo_width()
            ph = self.parent.winfo_height()
            # 父窗口还没摆好时这些值是 0，那就干脆居中屏幕，别缩到左上角
            if pw > 120 and ph > 120 and (px > 0 or py > 0):
                x = px + max(0, (pw - ww) // 2)
                y = py + max(0, (ph - hh) // 3)
        except Exception:
            pass
        if x is None:
            x = (sw - ww) // 2
            y = (sh - hh) // 3
        # 宽度给个下限，太窄了输入框会挤成一条
        ww = max(int(self._width * self.sc), ww)
        x = max(10, min(x, max(10, sw - ww - 10)))
        y = max(10, min(y, max(10, sh - hh - 10)))
        # 尺寸和位置一起给：只给 "+x+y" 在窗口还没映射时会被忽略，最后跑到 (0,0)
        self.top.geometry("%dx%d+%d+%d" % (ww, hh, x, y))
        self.top.update_idletasks()
        self.top.lift()
        try:
            self.top.attributes("-topmost", True)
            self.top.after(300, lambda: self.top.attributes("-topmost", False))
            self.top.focus_force()
        except Exception:
            pass
        self.top.grab_set()
        return self.top.wait_window()

    def ok(self):
        self.top.destroy()

    def cancel(self):
        self.result = None
        self.top.destroy()


class InputDialog(DarkDialog):
    """一个输入框。numeric=True 时只收数字，并做范围校验。"""

    def __init__(self, parent, title, subtitle="", value="", numeric=False,
                 lo=None, hi=None, suffix="", sc=None):
        super().__init__(parent, title, subtitle, width=360, sc=sc)
        self.numeric = numeric
        self.lo = lo
        self.hi = hi

        box = tk.Frame(self.body, bg=CARD2)
        box.pack(fill="x", pady=(self.s(12), 0))
        row = tk.Frame(box, bg=CARD2)
        row.pack(fill="x", padx=self.s(10), pady=self.s(6))

        self.var = tk.StringVar(value=str(value))
        self.entry = tk.Entry(row, textvariable=self.var, bg=CARD2, fg=TEXT,
                              insertbackground=GREEN, font=self.font(13),
                              bd=0, highlightthickness=0, relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=self.s(3))
        if suffix:
            tk.Label(row, text=suffix, bg=CARD2, fg=MUTED,
                     font=self.font(11)).pack(side="right", padx=(self.s(6), 0))

        self.hint = tk.Label(self.body, text="", bg=BG, fg=AMBER,
                             font=self.font(10), anchor="w")
        self.hint.pack(fill="x", pady=(self.s(4), 0))

        self.buttons(on_ok=self._submit)
        self.top.bind("<Return>", lambda e: self._submit())
        self.top.bind("<Escape>", lambda e: self.cancel())
        if numeric:
            vcmd = (self.top.register(self._only_digits), "%P")
            self.entry.configure(validate="key", validatecommand=vcmd)

        self.top.after(40, self._focus_all)
        self.finish()

    def _focus_all(self):
        try:
            self.entry.focus_set()
            self.entry.select_range(0, "end")
            self.entry.icursor("end")
        except Exception:
            pass

    @staticmethod
    def _only_digits(text):
        return text == "" or (text.isdigit() and len(text) <= 10)

    def _value(self):
        raw = self.var.get().strip()
        if not self.numeric:
            return raw
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def _submit(self):
        v = self._value()
        if self.numeric:
            if v is None:
                self.hint.configure(text="请输入数字")
                return
            if self.lo is not None and v < self.lo:
                self.hint.configure(text="不能小于 %d" % self.lo)
                return
            if self.hi is not None and v > self.hi:
                self.hint.configure(text="不能大于 %d" % self.hi)
                return
        self.result = v
        self.top.destroy()


class ConfirmDialog(DarkDialog):
    """确认框。danger=True 时确认键是红的。"""

    def __init__(self, parent, title, message, ok_text="确定",
                 cancel_text="取消", danger=False, sc=None):
        super().__init__(parent, title, sc=sc)
        tk.Label(self.body, text=message, bg=BG, fg=TEXT, font=self.font(12),
                 anchor="w", justify="left", wraplength=self.s(340)
                 ).pack(fill="x", pady=(self.s(10), 0))
        self.buttons(ok_text, cancel_text, danger=danger,
                     on_ok=lambda: self._ok_true())
        self.top.bind("<Return>", lambda e: self._ok_true())
        self.top.bind("<Escape>", lambda e: self.cancel())
        self.finish()

    def _ok_true(self):
        self.result = True
        self.top.destroy()


class AlertDialog(DarkDialog):
    """只有一个「知道了」的提示框。"""

    def __init__(self, parent, title, message, sc=None):
        super().__init__(parent, title, sc=sc)
        tk.Label(self.body, text=message, bg=BG, fg=TEXT, font=self.font(12),
                 anchor="w", justify="left", wraplength=self.s(360)
                 ).pack(fill="x", pady=(self.s(10), 0))
        self.buttons("知道了", "", on_ok=self.ok)
        self.top.bind("<Return>", lambda e: self.ok())
        self.top.bind("<Escape>", lambda e: self.ok())
        self.finish()


class ChoiceDialog(DarkDialog):
    """下拉式单选，用于「触发方式」这类两三个选项的场景。"""

    def __init__(self, parent, title, options, current=0, sc=None):
        super().__init__(parent, title, sc=sc)
        self.result = None
        self._opts = options
        box = tk.Frame(self.body, bg=BG)
        box.pack(fill="x", pady=(self.s(10), 0))
        for i, text in enumerate(options):
            sel = (i == current)
            b = tk.Label(box, text=text, bg=CARD2 if sel else CARD,
                         fg=TEXT if sel else MUTED, font=self.font(12),
                         padx=self.s(12), pady=self.s(9), anchor="w",
                         cursor="hand2")
            b.pack(fill="x", pady=(0, self.s(4)))
            b.bind("<Button-1>", lambda e, k=i: self._pick(k))
            b.bind("<Enter>", lambda e, w=b: w.configure(bg=CARD2))
            b.bind("<Leave>", lambda e, w=b, s=sel: w.configure(
                bg=CARD2 if s else CARD))
        self.buttons("取消", "", on_ok=self.cancel)
        self.top.bind("<Escape>", lambda e: self.cancel())
        self.finish()

    def _pick(self, idx):
        self.result = idx
        self.top.destroy()


class AppPickerDialog(DarkDialog):
    """特化应用选择：默认项 + 当前有窗口的应用，也可手动挑一个 exe。

    打开期间可以挂一把「选应用」全局快捷键（pick_arm(handler)）：用户切到
    目标应用的窗口、让它到前台之后按一下，就能直接取当前前台窗口的 exe。
    真正注册热键是外面的事，这里只管显示快捷键名（pick_key）和回调。
    """

    def __init__(self, parent, apps=None, current="", sc=None,
                 pick_key="", pick_arm=None, pick_release=None):
        self._pick_key = pick_key or ""
        self._pick_arm = pick_arm
        self._pick_release = pick_release
        self._pick_on = False
        self._done = False
        tip = ("选中某个应用：只有它在前台时，这个任务才响应这个热键。"
               "选「默认项」表示不限定：当前前台不是同热键下其他任务"
               "指定的应用时用它。")
        if self._pick_key and pick_arm:
            tip += ("\n也可以：切到目标应用的窗口、让它到前台后按 %s，"
                    "直接选当前前台的应用。" % self._pick_key)
        super().__init__(parent, "特化应用", tip, width=440, sc=sc)
        cur = (current or "").strip()
        opts = [("", "默认项（不限应用）")]
        seen = set()
        for exe, title in list(apps or []):
            k = (exe or "").lower()
            if not k or k in seen:
                continue
            seen.add(k)
            opts.append((exe, "%s    — %s" % (exe, (title or "")[:44])))
        # 已经设过、但此刻没开窗口的应用也列出来，免得再点开就被清掉
        if cur and cur.lower() not in seen:
            opts.insert(1, (cur, "%s    （当前设置，未在运行）" % cur))

        box = tk.Frame(self.body, bg=CARD)
        box.pack(fill="x", pady=(self.s(10), 0))
        self._lb = tk.Listbox(box, bg=CARD, fg=TEXT,
                              selectbackground=BLUE, selectforeground="#ffffff",
                              font=self.font(12), bd=0, highlightthickness=0,
                              activestyle="none", exportselection=False,
                              height=min(12, max(3, len(opts))))
        self._lb.pack(fill="x", padx=self.s(6), pady=self.s(6))
        self._opts = opts
        for i, (exe, label) in enumerate(opts):
            self._lb.insert("end", label)
            if (exe or "").lower() == cur.lower():
                self._lb.selection_set(i)
                self._lb.activate(i)
        self._lb.bind("<Double-Button-1>", lambda e: self._take())
        self._lb.bind("<MouseWheel>", lambda e: self._lb.yview_scroll(
            -1 if e.delta > 0 else 1, "units"))
        self.hint = tk.Label(self.body, text="", bg=BG, fg=AMBER,
                             font=self.font(10), anchor="w", justify="left",
                             wraplength=self.s(404))
        self.hint.pack(fill="x", pady=(self.s(2), 0))
        self.buttons("确定", "取消", on_ok=self._take,
                     extra=[("浏览 exe…", self._browse)])
        self.top.bind("<Return>", lambda e: self._take())
        self.top.bind("<Escape>", lambda e: self.cancel())
        self.top.bind("<Destroy>", self._on_destroy, add="+")
        if self._pick_key and pick_arm:
            self._pick_on = True
            try:
                ok = pick_arm(self.pick_foreground)
            except Exception:
                ok = False
            if ok is False:
                self._set_hint("快捷键 %s 没注册上（可能被占用）—— 下面列表里点选也行，"
                               "或到主界面底部换一个选应用键。" % self._pick_key)
        self.finish()

    def _set_hint(self, text, color=None):
        try:
            self.hint.configure(text=text, fg=color or AMBER)
        except Exception:
            pass

    def _alive(self):
        try:
            return bool(self.top.winfo_exists())
        except Exception:
            return False

    def _on_destroy(self, e):
        if e.widget is self.top:
            self._release_pick()

    def _release_pick(self):
        """弹窗关了（怎么关的都算）：把临时挂上的选应用快捷键还回去。"""
        if not self._pick_on:
            return
        self._pick_on = False
        fn, self._pick_release = self._pick_release, None
        if fn:
            try:
                fn()
            except Exception:
                pass

    def pick_foreground(self, hwnd=None):
        """选应用快捷键按下：用当前前台窗口所属的应用作结果。返回是否选中。

        前台是本程序自己（弹窗还没让开）读不到程序名时不算，
        只给提示、不关窗 —— 必须真的切到目标应用窗口才生效。
        """
        if self._done or not self._alive():
            return False
        if not hwnd:
            hwnd = W.foreground_hwnd()
        if not hwnd:
            self._set_hint("没找到前台窗口 —— 请先切到目标应用的窗口，再按 %s"
                           % self._pick_key)
            return False
        if W.window_pid(hwnd) == os.getpid():
            self._set_hint("当前前台是连点器自己 —— 请先点/切到目标应用窗口，再按 %s"
                           % self._pick_key)
            return False
        exe = W.exe_of_hwnd(hwnd)
        if not exe:
            self._set_hint("读不到前台窗口的程序名 —— 请从下面列表选，或用「浏览 exe…」")
            return False
        self._finish(exe)
        return True

    def _finish(self, result):
        self._done = True
        self.result = result
        self._release_pick()
        try:
            self.top.destroy()
        except Exception:
            pass

    def _take(self):
        sel = self._lb.curselection()
        self._finish(self._opts[sel[0]][0] if sel else "")

    def _browse(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(parent=self.top, title="选择程序 exe",
                                       filetypes=[("程序", "*.exe")])
        if p:
            self._finish(os.path.basename(p))

    def cancel(self):
        self._finish(None)


# ---------------- 对外快捷函数 ----------------

def ask_number(parent, title, subtitle="", value=0, lo=None, hi=None,
               suffix="毫秒"):
    d = InputDialog(parent, title, subtitle, value, numeric=True,
                    lo=lo, hi=hi, suffix=suffix)
    return d.result


def ask_text(parent, title, subtitle="", value=""):
    d = InputDialog(parent, title, subtitle, value)
    return d.result


def confirm(parent, title, message, ok_text="确定", danger=False):
    d = ConfirmDialog(parent, title, message, ok_text=ok_text, danger=danger)
    return bool(d.result)


def alert(parent, title, message):
    AlertDialog(parent, title, message)


def choose(parent, title, options, current=0):
    d = ChoiceDialog(parent, title, options, current)
    return d.result


def choose_app(parent, apps=None, current="", sc=None, pick_key="",
               pick_arm=None, pick_release=None):
    """选特化应用；返回 exe 文件名，空串=默认项，None=取消。"""
    d = AppPickerDialog(parent, apps, current, sc=sc, pick_key=pick_key,
                        pick_arm=pick_arm, pick_release=pick_release)
    return d.result
