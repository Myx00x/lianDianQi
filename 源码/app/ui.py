# -*- coding: utf-8 -*-
"""主界面：任务列表 + 编辑弹窗 + 全局设置。"""

import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
import tkinter.ttk as ttk
from tkinter import filedialog

from . import autostart
from . import config as C
from . import dialogs as D
from . import hud as hudmod
from . import jzmacro
from . import jzwatch as JW
from . import tasks as T
from . import toast as TST
from . import trace as TR
from . import win32 as w

BG = "#17181b"
CARD = "#212328"
CARD2 = "#282b31"
LINE = "#33373d"
HANDLE = "#3d434b"
TEXT = "#e8eaed"
MUTED = "#8b9098"
DIM = "#5a6068"
GREEN = "#22c55e"
RED = "#ef4444"
BLUE = "#3b82f6"
AMBER = "#f59e0b"

# 热键 id：0=急停，997=选应用（只在特化应用弹窗打开时占用），
# 998=金舟救急，999=全局暂停，1..N=任务
KILL_HID = 998
PAUSE_HID = 999
PICK_HID = 997

VK_NAMES = {
    0x05: "鼠标侧键4", 0x06: "鼠标侧键5",
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl",
    0x12: "Alt", 0x13: "Pause", 0x14: "CapsLock", 0x1B: "Esc", 0x20: "空格",
    0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home",
    0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓",
    0x2C: "PrintScreen", 0x2D: "Insert", 0x2E: "Delete",
    0x5B: "Win", 0x5C: "Win", 0x5D: "菜单", 0x90: "NumLock", 0x91: "ScrollLock",
    0xA0: "LShift", 0xA1: "RShift", 0xA2: "LCtrl", 0xA3: "RCtrl",
    0xA4: "LAlt", 0xA5: "RAlt",
    0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
    0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
    0x6A: "小键盘*", 0x6B: "小键盘+", 0x6D: "小键盘-", 0x6E: "小键盘.",
    0x6F: "小键盘/",
}


def vk_name(vk, mods=0):
    """单键或组合键的可读名：J / Alt+J / Ctrl+Shift+K。"""
    if isinstance(vk, (tuple, list)):
        mods = int(vk[1]) if len(vk) > 1 and vk[1] else 0
        vk = int(vk[0] or 0)
    name = _vk_single(vk)
    if not mods:
        return name
    parts = []
    if mods & w.MOD_CONTROL:
        parts.append("Ctrl")
    if mods & w.MOD_ALT:
        parts.append("Alt")
    if mods & w.MOD_SHIFT:
        parts.append("Shift")
    if mods & w.MOD_WIN:
        parts.append("Win")
    parts.append(name)
    return "+".join(parts)


def _vk_single(vk):
    if vk in VK_NAMES:
        return VK_NAMES[vk]
    if 0x70 <= vk <= 0x87:
        return "F%d" % (vk - 0x6F)
    if 0x60 <= vk <= 0x69:
        return "小键盘%d" % (vk - 0x60)
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    return "VK%02X" % vk


class App:
    def __init__(self):
        self.cfg = C.Config()
        self.manager = T.TaskManager(self.cfg.tasks, log=C.log)
        # 时间线只在排查时开（环境变量 LDQ_HOLD_TRACE=1）：正常跑还每一下写文件会占 IO
        TR.init(os.path.join(C.base_dir(), "hold.log"),
                enabled=os.environ.get("LDQ_HOLD_TRACE") == "1")
        self.hud = None
        self.tray = None
        self._cards = {}
        self._picking = None
        self._picking_allow_mod = False
        self._prev_hwnd = 0
        self._hold_queue = queue.Queue()
        self._ui_queue = queue.Queue()      # 热键、托盘这些子线程的请求都走这里
        self._held_tasks = {}               # vk -> 这次按住启动的任务（松开只停这些）
        self._hook = None
        self._watcher = None
        self._mouse_hotkeys = {}
        self._hotkeys = None
        self._pick_armed = False   # 特化应用弹窗开着：选应用快捷键暂时占用中
        self._pick_cb = None       # 选应用快捷键按下时调用的弹窗方法
        self._paused = False        # 全局暂停：停掉一切宏，并锁定所有启动入口
        self._closing = False
        self.affinity = None
        self.jz_guard = None
        self._jz_exe_cache = ""

        # DPI 感知必须在建 Tk 之前设，否则 Tk 会按自己的方式初始化，
        # 后面再改就无效了，窗口尺寸和坐标会算歪
        w.enable_dpi_aware()
        self.sc = w.dpi_scale()

        self.root = tk.Tk()
        self.root._ldq_scale = self.sc       # 弹窗靠这个拿到缩放比
        try:
            self.root.tk.call("tk", "scaling", self.sc * 1.333)
        except Exception:
            pass
        self.root.title("%s v%s" % (C.APP_NAME, C.APP_VER))
        self.root.configure(bg=BG)
        self.root.report_callback_exception = self._on_tk_error
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.minsize(self.s(420), self.s(300))
        self._init_style()

        self.f_title = tkfont.Font(family="Microsoft YaHei UI", size=-self.s(20), weight="bold")
        self.f_body = tkfont.Font(family="Microsoft YaHei UI", size=-self.s(13))
        self.f_small = tkfont.Font(family="Microsoft YaHei UI", size=-self.s(11))
        self.f_name = tkfont.Font(family="Microsoft YaHei UI", size=-self.s(14), weight="bold")
        self.f_mono = tkfont.Font(family="Consolas", size=-self.s(12))
        self.f_btn = tkfont.Font(family="Microsoft YaHei UI", size=-self.s(12), weight="bold")

        self._build()
        self._start_hook()
        self._start_hotkeys()
        self._start_tray()
        self._apply_hotkeys()
        self._sync_affinity()
        self._sync_jz_guard()
        self._warm_up_ocr()
        if self.cfg["hud"]:
            self._ensure_hud()
        self._center()
        self.root.after(80, self._tick)
        self.root.after(700, self._log_geometry)
        self.root.after(250, self._bring_front)
        self.root.after(350, self._dark_title)
        C.log("启动 v%s 管理员=%s 任务数=%d" % (
            C.APP_VER, "是" if w.is_admin() else "否", len(self.manager.tasks)))

    def s(self, n):
        return max(1, int(round(n * self.sc)))

    def _on_tk_error(self, exc, val, tb):
        import traceback
        C.log("界面回调异常：\n" + "".join(
            traceback.format_exception(exc, val, tb)))

    def _init_style(self):
        """滚动条换成深色细条，别用系统那个浅色带箭头的。"""
        try:
            style = ttk.Style()
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure("Thin.Vertical.TScrollbar",
                            background=HANDLE, troughcolor=BG,
                            bordercolor=BG, arrowcolor=BG,
                            darkcolor=HANDLE, lightcolor=HANDLE,
                            width=self.s(10), arrowsize=self.s(8))
            style.map("Thin.Vertical.TScrollbar",
                      background=[("active", BLUE), ("pressed", BLUE)],
                      arrowcolor=[("active", BG), ("pressed", BG)])
        except Exception as e:
            C.log("滚动条样式设置失败：%r" % (e,))

    def _on_wheel(self, event):
        """鼠标滚轮滚动任务列表；编辑弹窗里的滚动不抢。"""
        try:
            if event.widget.winfo_toplevel() is not self.root:
                return
        except Exception:
            return
        try:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:
            pass
        return "break"

    def _dark_title(self):
        """把系统标题栏也换成深色。"""
        try:
            hwnd = int(self.root.winfo_id())
            top = w.user32.GetAncestor(hwnd, 2) or hwnd
            w.set_dark_title(top, True)
        except Exception:
            pass

    def _bring_front(self):
        """启动时把窗口提到最前面，免得被别的程序压住看不见。"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(250, lambda: self._drop_topmost())
            self.root.focus_force()
        except Exception:
            pass

    def _drop_topmost(self):
        try:
            self.root.attributes("-topmost", False)
        except Exception:
            pass

    def _log_geometry(self):
        try:
            C.log("窗口 geometry=%s state=%s viewable=%s mapped=%s 屏幕=%s 缩放=%.2f" % (
                self.root.geometry(), self.root.state(),
                self.root.winfo_viewable(), self.root.winfo_ismapped(),
                w.screen_size(), self.sc))
        except Exception as e:
            C.log("记录窗口状态失败：%s" % e)

    # ---------------- 布局 ----------------

    def _build(self):
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=self.s(14), pady=self.s(10))

        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text=C.APP_NAME, bg=BG, fg=TEXT,
                 font=self.f_title, anchor="w").pack(side="left")
        tk.Label(head, text="v" + C.APP_VER, bg=BG, fg=DIM,
                 font=self.f_small, anchor="w").pack(side="left",
                                                     padx=(self.s(6), 0),
                                                     pady=(self.s(6), 0))
        self.admin_lb = tk.Label(head, text="", bg=BG, fg=MUTED, font=self.f_small)
        self.admin_lb.pack(side="right", padx=(self.s(8), 0))
        self.stopall_btn = tk.Label(head, text="全部停止", bg=CARD2, fg=MUTED,
                                    font=self.f_btn, padx=self.s(12),
                                    pady=self.s(5), cursor="hand2")
        self.stopall_btn.pack(side="right")
        self.stopall_btn.bind("<Button-1>", lambda e: self.stop_all())

        tk.Label(outer, text="连按键盘 · 连点鼠标 · 跑宏，三样可以同时跑，各用各的键",
                 bg=BG, fg=MUTED, font=self.f_small, anchor="w").pack(
            fill="x", pady=(self.s(1), self.s(8)))

        # 任务列表（可滚动）
        wrap = tk.Frame(outer, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self.canvas, bg=BG)
        self._win = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self._vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview,
                                  style="Thin.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=self._on_scroll_set)
        self.list_frame.bind("<Configure>", self._on_frame_conf)
        self.canvas.bind("<Configure>", self._on_canvas_conf)
        # 滚轮：只认主窗口里的，别抢编辑弹窗的滚动
        self.root.bind_all("<MouseWheel>", self._on_wheel, add="+")

        # 新增
        addbar = tk.Frame(outer, bg=BG)
        addbar.pack(fill="x", pady=(self.s(8), self.s(4)))
        for text, kind in (("＋ 连按键盘", "key"), ("＋ 连点鼠标", "mouse"), ("＋ 加载宏", "macro")):
            b = tk.Label(addbar, text=text, bg=CARD2, fg=TEXT, font=self.f_body,
                         padx=self.s(12), pady=self.s(7), cursor="hand2")
            b.pack(side="left", padx=(0, self.s(6)))
            b.bind("<Button-1>", lambda e, k=kind: self.add_task(k))

        # 底部设置
        foot = tk.Frame(outer, bg=BG)
        foot.pack(fill="x", pady=(self.s(6), 0))
        self.hud_btn = self._chip(foot, "浮窗", lambda: self._toggle_global("hud"))
        self.corner_btn = self._chip(foot, "位置", self._cycle_corner)
        self.through_btn = self._chip(foot, "穿透", lambda: self._toggle_global("hud_click_through"))
        self.refocus_btn = self._chip(foot, "回焦", lambda: self._toggle_global("refocus"))
        self.scan_btn = self._chip(foot, "扫描码", lambda: self._toggle_global("scancode"))
        self.cpu_btn = self._chip(foot, "省性能", lambda: self._toggle_global("cpu_spread"))
        self.stop_hot_btn = self._chip(foot, "急停 未设", self._set_stop_hotkey)
        self.stop_hot_btn.bind("<Button-3>", lambda e: self._clear_stop_hotkey())
        self.pause_hot_btn = self._chip(foot, "暂停 未设", self._set_pause_hotkey)
        self.pause_hot_btn.bind("<Button-3>", lambda e: self._clear_pause_hotkey())
        self.app_pick_btn = self._chip(foot, "选应用 ↓", self._set_app_pick_hotkey)
        self.app_pick_btn.bind("<Button-3>", lambda e: self._reset_app_pick_hotkey())
        self.boot_btn = self._chip(foot, "开机自启", self._toggle_autostart)
        self.jz_btn = self._chip(foot, "金舟守护", self._toggle_jz_guard)
        self.jz_btn.bind("<Button-3>", lambda e: self._pick_jz_exe())
        self.kill_hot_btn = self._chip(foot, "金舟救急 未设", self._set_kill_hotkey)
        self.kill_hot_btn.bind("<Button-3>", lambda e: self._clear_kill_hotkey())
        self.log_btn = self._chip(foot, "日志", self._open_log)

        self.status = tk.Label(outer, text="", bg=BG, fg=MUTED, font=self.f_small,
                               anchor="w")
        self.status.pack(fill="x", pady=(self.s(4), 0))

        self._rebuild_cards()
        self._refresh_static()

    def _chip(self, parent, text, cmd):
        b = tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=self.f_small,
                     padx=self.s(9), pady=self.s(5), cursor="hand2")
        b.pack(side="left", padx=(0, self.s(5)))
        b.bind("<Button-1>", lambda e: cmd())
        return b

    def _on_scroll_set(self, lo, hi):
        self._vsb.set(lo, hi)

    def _sync_scrollbar(self):
        """内容比画布高才显示滚动条；比 yview() 直接比高度更可靠。"""
        try:
            content = self.list_frame.winfo_reqheight()
            avail = self.canvas.winfo_height()
            need = content > avail + 1
        except Exception as e:
            C.log("滚动同步失败：%r" % (e,))
            return
        if avail < 10:          # 布局还没算完，等下一拍再说
            return
        shown = bool(self._vsb.winfo_ismapped())
        if need and not shown:
            self._vsb.pack(side="right", fill="y", padx=(self.s(2), 0))
            C.log("滚动条出现 content=%d avail=%d" % (content, avail))
        elif not need and shown:
            self._vsb.pack_forget()
            C.log("滚动条隐藏 content=%d avail=%d" % (content, avail))

    def _on_frame_conf(self, _e=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        try:
            self.root.after_idle(self._sync_scrollbar)
        except Exception:
            pass

    def _on_canvas_conf(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)
        try:
            self.root.after_idle(self._sync_scrollbar)
        except Exception:
            pass

    def _center(self):
        self.root.update_idletasks()
        ww = max(self.s(520), self.root.winfo_reqwidth())
        hh = min(self.s(760), max(self.s(380), self.root.winfo_reqheight()))
        sw, sh = w.screen_size()
        self.root.geometry("%dx%d+%d+%d" % (ww, hh, (sw - ww) // 2,
                                            max(20, (sh - hh) // 2 - 40)))

    # ---------------- 任务卡片 ----------------

    def _rebuild_cards(self):
        for ch in self.list_frame.winfo_children():
            ch.destroy()
        self._cards.clear()
        for task in self.manager.tasks:
            self._make_card(task)
        self._on_frame_conf()

    def _make_card(self, task):
        tid = task.data["id"]
        card = tk.Frame(self.list_frame, bg=CARD)
        card.pack(fill="x", pady=(0, self.s(7)))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=self.s(12), pady=self.s(9))

        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")
        dot = tk.Canvas(top, width=self.s(9), height=self.s(9), bg=CARD,
                        highlightthickness=0, bd=0)
        dot.pack(side="left", padx=(0, self.s(7)), pady=(self.s(3), 0))
        dot_id = dot.create_oval(0, 0, self.s(9), self.s(9), fill=DIM, outline="")

        name = tk.Label(top, text=task.name, bg=CARD, fg=TEXT, font=self.f_name,
                        anchor="w", cursor="hand2")
        name.pack(side="left")
        name.bind("<Button-1>", lambda e, t=task: self.edit_task(t))

        hot = tk.Label(top, text="", bg=CARD2, fg=MUTED, font=self.f_small,
                       padx=self.s(7), pady=self.s(2), cursor="hand2")
        hot.pack(side="left", padx=(self.s(8), 0))
        hot.bind("<Button-1>", lambda e, t=task: self._pick_trigger_key(t))
        hot.bind("<Button-3>", lambda e, t=task: self._clear_card_key(t))

        delb = tk.Label(top, text="✕", bg=CARD, fg=DIM, font=self.f_body,
                        padx=self.s(5), cursor="hand2")
        delb.pack(side="right")
        delb.bind("<Button-1>", lambda e, t=task: self.remove_task(t))

        editb = tk.Label(top, text="设置", bg=CARD, fg=MUTED, font=self.f_small,
                         padx=self.s(6), pady=self.s(2), cursor="hand2")
        editb.pack(side="right", padx=(0, self.s(4)))
        editb.bind("<Button-1>", lambda e, t=task: self.edit_task(t))

        pauseb = tk.Label(top, text="暂停", bg=CARD, fg=MUTED, font=self.f_small,
                          padx=self.s(6), pady=self.s(2), cursor="hand2")
        pauseb.pack(side="right", padx=(0, self.s(4)))
        pauseb.bind("<Button-1>", lambda e, t=task: self.toggle_pause(t))

        runb = tk.Label(top, text="开始", bg=GREEN, fg="#0b1a10", font=self.f_btn,
                        padx=self.s(14), pady=self.s(4), cursor="hand2")
        runb.pack(side="right", padx=(0, self.s(8)))
        runb.bind("<Button-1>", lambda e, t=task: self.toggle_task(t))

        sub = tk.Frame(inner, bg=CARD)
        sub.pack(fill="x", pady=(self.s(5), 0))
        desc = tk.Label(sub, text="", bg=CARD, fg=MUTED, font=self.f_small, anchor="w")
        desc.pack(side="left")
        live = tk.Label(sub, text="", bg=CARD, fg=DIM, font=self.f_mono, anchor="e")
        live.pack(side="right")

        self._cards[tid] = {"card": card, "dot": dot, "dot_id": dot_id,
                            "name": name, "hot": hot, "run": runb,
                            "pause": pauseb, "desc": desc, "live": live}
        self._refresh_card(task)

    def _desc(self, task):
        d = task.data
        if task.kind == "macro":
            if task.macro_error:
                return task.macro_error
            n = len(task.steps or [])
            s = "宏：%s · %d 个动作 · %d 遍" % (
                os.path.basename(d["macro_file"])[:26], n, d["macro_loop"])
            if d.get("app_exe"):
                s += " · 特化 %s" % d["app_exe"]
            return s
        if task.kind == "key":
            iv = ("%.0f~%.0fms" % (min(d["rand_min"], d["rand_max"]),
                                   max(d["rand_min"], d["rand_max"]))) if d["random_on"] \
                else "%dms" % d["interval"]
            s = "连按 %s · %s" % (vk_name(d["key_vk"]), iv)
        else:
            iv = ("%.0f~%.0fms" % (min(d["rand_min"], d["rand_max"]),
                                   max(d["rand_min"], d["rand_max"]))) if d["random_on"] \
                else "%dms" % d["interval"]
            btn = {"left": "左键", "right": "右键", "middle": "中键"}[d["button"]]
            s = "连点%s · %s" % (btn, iv)
            if d["lock_pos"]:
                s += " · 锁定(%d,%d)" % (d["pos_x"], d["pos_y"])
        if d["limit"]:
            s += " · 上限 %d" % d["limit"]
        if d.get("app_exe"):
            s += " · 特化 %s" % d["app_exe"]
        if d["bind_exe"]:
            s += " · 仅 %s" % d["bind_exe"]
        return s

    def _refresh_card(self, task):
        c = self._cards.get(task.data["id"])
        if not c:
            return
        c["name"].configure(text=task.name)
        trig = task.data["trigger"]
        if trig == "hold" and task.kind != "macro":
            hk = task.data["hold_key"]
            c["hot"].configure(text=("按住 " + vk_name(
                hk, task.data.get("hold_mods"))) if hk else "按住键未设")
        else:
            hk = task.data["hotkey"]
            c["hot"].configure(text=vk_name(
                hk, task.data.get("hotkey_mods")) if hk else "热键未设")
        c["desc"].configure(text=self._desc(task))
        running = task.running
        if running:
            snap = task.snapshot()
            paused = snap.get("paused")
            c["dot"].itemconfigure(c["dot_id"], fill=AMBER if paused else GREEN)
            c["run"].configure(text="停止", bg=CARD2, fg=TEXT)
            c["pause"].configure(text="继续" if paused else "暂停",
                                 fg=AMBER if paused else MUTED)
            if task.kind == "macro":
                tot = snap.get("total") or 0
                txt = "第 %d/%d 步 · %d 遍" % (snap.get("step", 0), tot,
                                               snap.get("rounds", 0))
            else:
                txt = "%s 次 · %.1f/s" % ("{:,.0f}".format(snap["count"]),
                                          snap.get("cps", 0))
            c["live"].configure(text=txt, fg=DIM)
            # 实测间隔单独一行显示在描述里，一眼看出准不准
            c["desc"].configure(text=self._desc(task) + self._beat_note(snap))
        else:
            c["dot"].itemconfigure(c["dot_id"], fill=DIM)
            c["run"].configure(text="开始", bg=GREEN, fg="#0b1a10")
            c["pause"].configure(text="暂停", fg=DIM)
            if task.last_count:
                note = ""
                if task.last_avg_ms:
                    note = " · 间隔 %.2fms" % task.last_avg_ms
                c["live"].configure(text="上次 %d 次 · %.1f/s%s" % (
                    task.last_count, task.last_cps, note))
            else:
                c["live"].configure(text="")

    def _beat_note(self, snap):
        """把实测拍间隔拼成一小段尾巴，准不准一眼可见。"""
        avg = snap.get("avg_ms") or 0
        if not avg:
            return ""
        sd = snap.get("jitter_ms") or 0
        return " · 实测 %.2fms±%.2f" % (avg, sd)

    def _refresh_static(self):
        admin = w.is_admin()
        self.admin_lb.configure(
            text="管理员" if admin else "普通权限 · 点此提权",
            fg=GREEN if admin else AMBER,
            cursor="" if admin else "hand2")
        if not admin:
            self.admin_lb.bind("<Button-1>", lambda e: self._elevate())
        self.hud_btn.configure(text="浮窗 %s" % ("开" if self.cfg["hud"] else "关"),
                               fg=GREEN if self.cfg["hud"] else MUTED)
        self.corner_btn.configure(
            text="位置 %s" % hudmod.CORNER_NAMES[self.cfg["hud_corner"]])
        self.through_btn.configure(
            text="穿透 %s" % ("开" if self.cfg["hud_click_through"] else "关"),
            fg=GREEN if self.cfg["hud_click_through"] else MUTED)
        self.refocus_btn.configure(
            text="回焦 %s" % ("开" if self.cfg["refocus"] else "关"),
            fg=GREEN if self.cfg["refocus"] else MUTED)
        self.scan_btn.configure(
            text="扫描码 %s" % ("开" if self.cfg["scancode"] else "关"),
            fg=GREEN if self.cfg["scancode"] else MUTED)
        self.cpu_btn.configure(
            text="省性能 %s" % ("开" if self.cfg["cpu_spread"] else "关"),
            fg=GREEN if self.cfg["cpu_spread"] else MUTED)
        try:
            on, how, _tip = autostart.status()
        except Exception:
            on, how = False, ""
        sk = int(self.cfg["stop_hotkey"] or 0)
        self.stop_hot_btn.configure(
            text="急停 %s" % (vk_name(sk, self.cfg["stop_mods"]) if sk else "未设"),
            fg=GREEN if sk else MUTED)
        pk = int(self.cfg["pause_hotkey"] or 0)
        self.pause_hot_btn.configure(
            text=("暂停中" if self._paused else
                  ("暂停 %s" % vk_name(pk, self.cfg["pause_mods"]) if pk else "暂停 未设")),
            fg=AMBER if self._paused else (GREEN if pk else MUTED))
        pv = int(self.cfg["app_pick_hotkey"] or 0)
        self.app_pick_btn.configure(
            text="选应用 %s" % (vk_name(pv, self.cfg["app_pick_mods"]) if pv else "未设"),
            fg=GREEN if pv else MUTED)
        kh = int(self.cfg["kill_hotkey"] or 0)
        self.kill_hot_btn.configure(
            text="金舟救急 %s" % vk_name(kh, 0) if kh else "金舟救急 未设",
            fg=GREEN if kh else MUTED)
        self.boot_btn.configure(
            text="开机自启 %s" % ("开" if on else "关"),
            fg=GREEN if on else MUTED)
        self._refresh_jz_chip()
        n = self.manager.running_count()
        self.stopall_btn.configure(fg=RED if n else MUTED)
        self.status.configure(text=self._hint())

    def _hint(self):
        running = [t for t in self.manager.tasks if t.running]
        if not running:
            return "点「开始」或按热键启动；三样可以同时跑"
        conflicts = getattr(self.manager, "conflicts", None) or []
        if conflicts:
            a, b = conflicts[0]
            return "热键冲突：%s 和 %s 都是 %s，后者未生效" % (
                a.name, b.name, vk_name(a.data["hotkey"],
                                        a.data.get("hotkey_mods")))
        return "运行中：%s" % " / ".join(t.name for t in running)

    # ---------------- 定时刷新 ----------------

    def _tick(self):
        if self._closing:
            return
        self._drain_ui()
        self._drain_hold()
        for task in self.manager.tasks:
            self._refresh_card(task)
        self._refresh_static()
        if self.hud:
            try:
                self.hud.refresh()
            except Exception as e:
                C.log("浮窗刷新失败：%r" % (e,))
        self._remember_fg()
        self.root.after(120, self._tick)

    def _remember_fg(self):
        hwnd = w.foreground_hwnd()
        try:
            mine = self.root.winfo_id()
            pid = w.wt.DWORD()
            w.user32.GetWindowThreadProcessId(hwnd, w.ctypes.byref(pid))
            my_pid = os.getpid()
            if pid.value != my_pid:
                self._prev_hwnd = hwnd
        except Exception:
            pass

    # ---------------- 任务操作 ----------------

    def add_task(self, kind):
        task = self.manager.add(kind)
        self._make_card(task)
        self._on_frame_conf()
        self._apply_hotkeys()
        self._save()
        self.edit_task(task)

    def remove_task(self, task):
        """删除任务。误触代价太大，先问一句。"""
        what = "「%s」" % task.name
        if task.kind == "macro":
            what += "（宏：%s）" % (os.path.basename(task.data["macro_file"]) or "未选")
        if not D.confirm(self.root, "删除任务",
                         "确定要删除 %s 吗？\n删掉以后这一项的设置就没了。" % what,
                         ok_text="删除", danger=True):
            return
        was_running = task.running
        if was_running:
            task.stop()
        self.manager.remove(task)
        self._rebuild_cards()
        self._apply_hotkeys()
        self._save()
        self.status.configure(
            text="已删除%s%s" % (what, "" if not was_running else "（原来是运行中）"),
            fg=MUTED)

    def toggle_task(self, task):
        if self._paused and not task.running:
            self.status.configure(text="已暂停：按暂停键恢复后再启动", fg=AMBER)
            return
        if task.running:
            task.stop()
        else:
            if task.kind == "macro" and not task.steps:
                task.load_macro()
                if not task.steps:
                    self.status.configure(
                        text="宏没加载成功：%s" % (task.macro_error or "未知原因"),
                        fg=RED)
                    return
            if self.cfg["refocus"] and self._prev_hwnd:
                hwnd = self._prev_hwnd
                self.root.after(90, lambda: w.refocus(hwnd))
            ok = task.start()
            if not ok:
                self.status.configure(text="启动失败，检查参数", fg=RED)
                return
            C.log("开始任务「%s」" % task.name)
        self._refresh_card(task)
        self._refresh_static()

    def toggle_pause(self, task):
        if task.running:
            task.toggle_pause()

    def stop_all(self):
        self.manager.stop_all()
        self.status.configure(text="已全部停止", fg=MUTED)
        for t in self.manager.tasks:
            self._refresh_card(t)
        if self.hud:
            try:
                self.hud.refresh()          # 立刻让浮窗消失，不等下一拍
            except Exception as e:
                C.log("停止后刷新浮窗失败：%r" % (e,))

    def _toggle_pause_all(self):
        """全局暂停/恢复：对所有宏（以及所有任务）生效。

        暂停 = 停掉正在跑的一切 + 锁住所有启动入口（热键、按住、开始按钮）。
        恢复只解锁，不会自动把跑了一半的宏接回去 —— 宏的进度没法可靠恢复。
        """
        self._paused = not self._paused
        if self._paused:
            self.stop_all()
            C.log("全局暂停：已停止所有任务，启动入口已锁定")
            self.status.configure(text="已暂停：所有宏已停止，按暂停键恢复", fg=AMBER)
            self._show_toast("暂停开始")
        else:
            C.log("全局暂停：已恢复")
            self.status.configure(text="已恢复：可以重新启动宏", fg=GREEN)
            self._show_toast("已恢复", ok=True)
        self._refresh_static()

    def _show_toast(self, text, ok=False):
        """右下角提示 1 秒；创建失败不能影响暂停本身。"""
        try:
            TST.Toast(self.root, text, self.sc, ok=ok).show()
        except Exception as e:
            C.log("提示窗口失败：%r" % (e,))

    def _kill_jz_and_restart(self):
        """金舟救急：强杀所有金舟进程并用现有守护的 launch 重启。"""
        try:
            if self.jz_guard:
                killed, pid = self.jz_guard.kill_and_restart()
            else:
                hint = self.cfg["jz_exe"] or getattr(self, "_jz_exe_cache", "")
                killed, pid = JW.kill_and_restart(hint, log=C.log)
            if not killed:
                self.status.configure(text="金舟救急：没找到金舟进程", fg=AMBER)
                return
            if pid:
                self.status.configure(
                    text="金舟救急：已强杀 %d 个进程并重启（PID %d）" % (len(killed), pid),
                    fg=AMBER)
            else:
                self.status.configure(text="金舟救急：已强杀，但重启失败", fg=AMBER)
        except Exception as e:
            C.log("金舟救急失败：%r" % (e,))
            self.status.configure(text="金舟救急失败：%s" % e, fg=AMBER)

    # ---------------- 全局开关 ----------------

    def _toggle_global(self, key):
        self.cfg[key] = not self.cfg[key]
        self._save()
        self._refresh_static()
        if key == "hud":
            if self.cfg["hud"]:
                self._ensure_hud()
            elif self.hud:
                self.hud.destroy()
                self.hud = None
        if key == "hud_click_through" and self.hud:
            self.hud._apply_click_through()
        if key == "cpu_spread":
            self._sync_affinity()

    def _toggle_autostart(self):
        try:
            on, how, tip = autostart.status()
        except Exception as e:
            D.alert(self.root, "开机自启", "读取状态失败：%s" % e)
            return
        if on:
            ok, msg = autostart.disable()
            D.alert(self.root, "开机自启", msg) if not ok else \
                self.status.configure(text=msg, fg=MUTED)
        else:
            ok, msg = autostart.enable()
            if ok:
                self.status.configure(text=msg, fg=GREEN)
                D.alert(self.root, "已设置开机自启", msg + "\n\n"
                        "如果哪天不想让它自启了，点同一個按钮关掉即可。")
            else:
                D.alert(self.root, "设置失败", msg)
        self._refresh_static()

    def _toggle_jz_guard(self):
        self.cfg["jz_guard"] = not self.cfg["jz_guard"]
        self._save()
        self._sync_jz_guard()
        self._refresh_static()

    def _pick_jz_exe(self):
        """右键「金舟守护」手动指定主程序，自动找不到时用。"""
        p = filedialog.askopenfilename(
            parent=self.root, title="选择金舟主程序 JZMouseClick.exe",
            filetypes=[("金舟连点器", "JZMouseClick.exe"), ("程序", "*.exe")])
        if not p:
            return
        self.cfg["jz_exe"] = p
        self._save()
        if self.jz_guard:
            self.jz_guard.stop()
            self.jz_guard = None
        self._jz_exe_cache = p
        self._sync_jz_guard()
        self._refresh_static()
        self.status.configure(text="金舟路径：%s" % p, fg=MUTED)

    def _sync_jz_guard(self):
        """按开关启停金舟守护。找不到金舟就只提示，不启动线程。"""
        want = bool(self.cfg["jz_guard"])
        if want and not self.jz_guard:
            exe = JW.find_exe(self.cfg["jz_exe"])
            self._jz_exe_cache = exe
            if not exe:
                C.log("金舟守护：没找到金舟主程序")
                return
            try:
                self.jz_guard = JW.Guard(exe, log=C.log)
                self.jz_guard.start()
                C.log("金舟守护已开启：%s" % exe)
            except Exception as e:
                C.log("金舟守护启动失败：%s" % e)
                self.jz_guard = None
        elif not want and self.jz_guard:
            self.jz_guard.stop()
            self.jz_guard = None
            self._jz_exe_cache = ""
            C.log("金舟守护已关闭")
        self._refresh_static()

    def _refresh_jz_chip(self):
        if not self.cfg["jz_guard"]:
            self.jz_btn.configure(text="金舟守护 关", fg=MUTED)
        elif self._jz_exe_cache:
            self.jz_btn.configure(text="金舟守护 开", fg=GREEN)
        else:
            self.jz_btn.configure(text="金舟守护 找不到", fg=AMBER)

    def _cycle_corner(self):
        self.cfg["hud_corner"] = (self.cfg["hud_corner"] + 1) % 4
        self._save()
        self._refresh_static()
        if self.hud:
            self.hud.place_corner()

    def _sync_affinity(self):
        """按开关启停"自动绑到最闲的核心"。"""
        if self.cfg["cpu_spread"]:
            if not self.affinity:
                try:
                    self.affinity = T.AffinityKeeper(log=C.log)
                    self.affinity.start()
                except Exception as e:
                    C.log("CPU 亲和性启动失败：%s" % e)
                    self.affinity = None
        elif self.affinity:
            self.affinity.stop()
            self.affinity = None
            try:
                _p, sysmask = w.get_affinity()
                if sysmask:
                    w.set_affinity(sysmask)
            except Exception:
                pass

    def _ensure_hud(self):
        if self.hud:
            return
        try:
            self.hud = hudmod.Hud(self.root, self.cfg, self.manager, self.sc)
            self.hud.place_corner()
        except Exception as e:
            C.log("浮窗创建失败：%s" % e)
            self.hud = None

    def _set_stop_hotkey(self):
        """设置「全部停止」的急停键：按一下立刻停掉所有任务。"""
        cur = int(self.cfg["stop_hotkey"] or 0)

        def cb(vk, mods=0):
            if vk == cur:
                self._clear_stop_hotkey()
                return
            self.cfg["stop_hotkey"] = vk
            self.cfg["stop_mods"] = mods
            self._save()
            self._apply_hotkeys()
            self._refresh_static()
            self.status.configure(
                text="急停键已设为 %s（按一下立刻停全部）" % vk_name(vk, mods),
                fg=GREEN)

        self.ask_key(cb, "按下「全部停止」的急停键（右键点按钮可清除）")

    def _clear_stop_hotkey(self):
        if not int(self.cfg["stop_hotkey"] or 0):
            return
        self.cfg["stop_hotkey"] = 0
        self.cfg["stop_mods"] = 0
        self._save()
        self._apply_hotkeys()
        self._refresh_static()
        self.status.configure(text="已清除急停键", fg=MUTED)

    def _set_pause_hotkey(self):
        """设置「全局暂停」键：按一下停掉所有宏并锁定，再按一下恢复。"""
        cur = int(self.cfg["pause_hotkey"] or 0)

        def cb(vk, mods=0):
            if vk == cur:
                self._clear_pause_hotkey()
                return
            self.cfg["pause_hotkey"] = vk
            self.cfg["pause_mods"] = mods
            self._save()
            self._apply_hotkeys()
            self._refresh_static()
            self.status.configure(
                text="暂停键已设为 %s（按一下暂停全部宏，再按恢复）" % vk_name(vk, mods),
                fg=GREEN)

        self.ask_key(cb, "按下「暂停/恢复」的快捷键（右键点按钮可清除）")

    def _clear_pause_hotkey(self):
        if not int(self.cfg["pause_hotkey"] or 0):
            return
        if self._paused:
            self._paused = False       # 清键即恢复，不能把人锁在暂停态
        self.cfg["pause_hotkey"] = 0
        self.cfg["pause_mods"] = 0
        self._save()
        self._apply_hotkeys()
        self._refresh_static()
        self.status.configure(text="已清除暂停键", fg=MUTED)

    def _set_kill_hotkey(self):
        """设置金舟救急键：按下强杀金舟所有进程并重启。"""
        cur = int(self.cfg["kill_hotkey"] or 0)

        def cb(vk, mods=0):
            if vk == cur:
                self._clear_kill_hotkey()
                return
            self.cfg["kill_hotkey"] = vk
            self.cfg["kill_mods"] = mods
            self._save()
            self._apply_hotkeys()
            self._refresh_static()
            self.status.configure(
                text="金舟救急键已设为 %s（按下强杀金舟并重启）" % vk_name(vk, mods),
                fg=GREEN)

        self.ask_key(cb, "按下「金舟救急」键（建议鼠标侧键5，右键点按钮清除）")

    def _clear_kill_hotkey(self):
        if not int(self.cfg["kill_hotkey"] or 0):
            return
        self.cfg["kill_hotkey"] = 0
        self.cfg["kill_mods"] = 0
        self._save()
        self._apply_hotkeys()
        self._refresh_static()
        self.status.configure(text="已清除金舟救急键", fg=MUTED)

    def _set_app_pick_hotkey(self):
        """设「选应用」快捷键：特化应用弹窗打开时，切到目标窗口按它直接选中。"""
        def cb(vk, mods=0):
            if vk in w.X_BUTTON_VKS:
                self.status.configure(
                    text="选应用快捷键要用键盘键（鼠标侧键当不了全局热键）", fg=AMBER)
                return
            self.cfg["app_pick_hotkey"] = vk
            self.cfg["app_pick_mods"] = mods
            self._save()
            self._refresh_static()
            self.status.configure(
                text="选应用快捷键已设为 %s：点开「特化应用」后切到目标窗口按它"
                     % vk_name(vk, mods), fg=GREEN)

        self.ask_key(cb, "按下「特化应用」弹窗里选前台应用的快捷键"
                         "（默认 ↓，右键点按钮恢复默认）")

    def _reset_app_pick_hotkey(self):
        """右键「选应用」按钮：恢复默认的 ↓。"""
        self.cfg["app_pick_hotkey"] = C.GLOBAL_DEFAULTS["app_pick_hotkey"]
        self.cfg["app_pick_mods"] = C.GLOBAL_DEFAULTS["app_pick_mods"]
        self._save()
        self._refresh_static()
        self.status.configure(
            text="选应用快捷键已恢复默认 %s" % vk_name(
                self.cfg["app_pick_hotkey"], self.cfg["app_pick_mods"]), fg=MUTED)

    # ---- 特化应用弹窗：选应用快捷键只在弹窗活着时占用 ----

    def _arm_pick_hotkey(self, handler):
        """弹窗打开时调用：挂上选应用快捷键，等注册结果后返回是否成功。"""
        self._pick_cb = handler
        self._pick_armed = True
        self._apply_hotkeys(wait=True)
        ok = PICK_HID in getattr(self._hotkeys, "_registered", {})
        C.log("选应用快捷键 %s 挂上：%s" % (
            vk_name(self.cfg["app_pick_hotkey"], self.cfg["app_pick_mods"]),
            "成功" if ok else "失败"))
        return ok

    def _disarm_pick_hotkey(self):
        """弹窗关了就还回去：平时 ↓ 仍是一个普通的 ↓。"""
        self._pick_cb = None
        self._pick_armed = False
        if self._hotkeys:
            self._apply_hotkeys(wait=True)     # 等热键线程真正注销掉 ↓ 再返回
        C.log("选应用快捷键已释放")

    def choose_app(self, parent, current=""):
        """弹出「特化应用」选择窗；期间按选应用快捷键可直接取当前前台窗口。"""
        key = int(self.cfg["app_pick_hotkey"] or 0)
        mods = int(self.cfg["app_pick_mods"] or 0)
        name = vk_name(key, mods) if key and key not in w.X_BUTTON_VKS else ""
        try:
            return D.choose_app(
                parent, w.list_apps(), current, pick_key=name,
                pick_arm=(self._arm_pick_hotkey if name else None),
                pick_release=(self._disarm_pick_hotkey if name else None))
        finally:
            if self._pick_armed:          # 兜底：弹窗异常退出也不能一直占着键
                self._disarm_pick_hotkey()

    def _open_log(self):
        p = C.LOG_PATH or os.path.join(os.path.dirname(C.config_path()), "run.log")
        try:
            if os.path.exists(p):
                os.startfile(p)
            else:
                self.status.configure(text="还没有日志", fg=MUTED)
        except Exception:
            pass

    def _elevate(self):
        if w.relaunch_as_admin():
            C.log("用户点了提权，正在重启")
            self._quit()
        else:
            self.status.configure(text="提权被取消", fg=AMBER)

    # ---------------- 热键与长按 ----------------

    def _apply_hotkeys(self, wait=False):
        if not self._hotkeys:
            return
        mapping = {}
        # hid 0 留给「全部停止」：先放进去，冲突时宁可牺牲任务热键
        sk = int(self.cfg["stop_hotkey"] or 0)
        if sk and sk not in w.X_BUTTON_VKS:
            mapping[0] = (sk, int(self.cfg["stop_mods"] or 0))
        pk = int(self.cfg["pause_hotkey"] or 0)
        if pk and pk not in w.X_BUTTON_VKS:
            mapping[PAUSE_HID] = (pk, int(self.cfg["pause_mods"] or 0))
        kh = int(self.cfg["kill_hotkey"] or 0)
        if kh and kh not in w.X_BUTTON_VKS:
            mapping[KILL_HID] = (kh, int(self.cfg["kill_mods"] or 0))
        if self._pick_armed:
            # 选应用快捷键只在弹窗活着时占用；其它时候绝不占着 ↓
            pv = int(self.cfg["app_pick_hotkey"] or 0)
            if pv and pv not in w.X_BUTTON_VKS:
                mapping[PICK_HID] = (pv, int(self.cfg["app_pick_mods"] or 0))
        mapping.update(self.manager.hotkey_map())
        # RegisterHotKey 不支持鼠标键：侧键热键改由 HoldWatcher 触发
        self._mouse_hotkeys = {hid: pair for hid, pair in mapping.items()
                               if pair[0] in w.X_BUTTON_VKS}
        keyboard = {hid: pair for hid, pair in mapping.items()
                    if pair[0] not in w.X_BUTTON_VKS}
        self._hotkeys.apply(keyboard, wait=wait)
        self._refresh_watch()
        self.root.after(350, self._warn_conflicts)

    def _warn_conflicts(self):
        conflicts = getattr(self.manager, "conflicts", None) or []
        if conflicts:
            a, b = conflicts[0]
            self.status.configure(
                text="热键冲突：%s 和 %s 都设成了 %s，后者不生效" % (
                    a.name, b.name, vk_name(a.data["hotkey"],
                                            a.data.get("hotkey_mods"))), fg=AMBER)
        failed = getattr(self._hotkeys, "failed", {}) if self._hotkeys else {}
        if failed:
            idx = sorted(failed)[0]
            pair = failed[idx]
            if idx == 0:
                self.status.configure(
                    text="急停键 %s 被别的程序占用了，点底部「急停」换一个"
                         % vk_name(pair), fg=AMBER)
            elif idx == PAUSE_HID:
                self.status.configure(
                    text="暂停键 %s 被别的程序占用了，点底部「暂停」换一个"
                         % vk_name(pair), fg=AMBER)
            elif idx == KILL_HID:
                self.status.configure(
                    text="救急键 %s 被别的程序占用了，点底部「金舟救急」换一个"
                         % vk_name(pair), fg=AMBER)
            elif idx == PICK_HID:
                # 选应用快捷键只在「特化应用」弹窗打开时占用，弹窗里会自己提示
                pass
            else:
                self.status.configure(
                    text="热键 %s 被别的程序占用了，换一个"
                         % vk_name(pair), fg=AMBER)
            C.log("热键 %s 注册失败（被占用）" % vk_name(pair))
        else:
            n = len(getattr(self._hotkeys, "_registered", {})) if self._hotkeys else 0
            C.log("热键就绪：%d 个" % n)

    def _on_hotkey(self, hid):
        # 这个回调跑在热键线程里；tkinter 不是线程安全的，
        # 直接 root.after 有时根本不会被执行，所以统一投递到主线程队列
        try:
            # 前台窗口要在「按下那一刻」就看准：投递到主线程执行可能晚 100ms，
            # 那时用户已经切了窗口的话，特化应用会分错任务 / 选错应用。
            fg = w.foreground_exe()
            hwnd = w.foreground_hwnd()
            # 「不影响打字」是每个任务自己的；这里只抓当下的输入法状态随队列带过去
            typing = w.ime_typing_active()
            self._ui_queue.put_nowait(
                lambda h=hid, f=fg, w0=hwnd, t=typing: self._hotkey_fired(h, f, w0, t))
        except Exception:
            pass

    def _drain_ui(self):
        for _ in range(8):
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                fn()
            except Exception as e:
                C.log("界面命令出错：%r" % (e,))

    def _hotkey_fired(self, hid, fg=None, hwnd=None, typing=None):
        if hid == PICK_HID:
            cb = getattr(self, "_pick_cb", None)
            if cb is not None:
                try:
                    cb(hwnd)
                except Exception as e:
                    C.log("选应用快捷键回调出错：%r" % (e,))
            return
        if hid == KILL_HID:
            self._kill_jz_and_restart()
            return
        if hid == PAUSE_HID:
            self._toggle_pause_all()
            return
        if hid == 0:
            C.log("急停键触发")
            self.stop_all()
            self.status.configure(text="急停：已全部停止", fg=AMBER)
            return
        C.log("热键触发 id=%d" % hid)
        idx = hid - 1
        if not (0 <= idx < len(self.manager.tasks)):
            return
        base = self.manager.tasks[idx]
        if base.data["trigger"] != "hotkey" and base.kind != "macro":
            return
        pair = (base.data["hotkey"], int(base.data.get("hotkey_mods") or 0))
        # 同一个热键可以绑给多个「特化应用」：按当前前台应用分流
        if fg is None:
            fg = w.foreground_exe()
        task = self.manager.resolve_hotkey(pair, fg)
        if task is None:
            C.log("热键 %s：当前前台 %s 没有匹配的特化任务" % (
                vk_name(*pair), fg or "未知"))
            return
        if self._suppressed(task):
            C.log("热键被抑制 id=%d" % hid)
            return
        if (task.kind != "macro" and task.data.get("trigger") != "hold"
                and bool(task.data.get("typing_guard", True))
                and (bool(typing) or w.ime_typing_active())):
            C.log("打字保护：输入法正在打字，忽略热键 id=%d" % hid)
            return
        self.toggle_task(task)

    def _start_hook(self):
        self._hook = w.KeyboardHook(self._on_key_event)
        self._hook.start()
        self._hook.ready.wait(1.0)
        self._watcher = w.HoldWatcher(self._hook, self._hold_down, self._hold_up)
        self._watcher.start()
        self._refresh_watch()

    def _warm_up_ocr(self):
        """后台把文字识别引擎先加载好。

        第一次识别要几百毫秒（加载模型），如果等宏跑到那一步才加载，
        第一轮就会被白白拖慢，看起来像"第一轮慢、后面快"。
        """
        def work():
            try:
                from . import imaging
                if imaging.ocr_available():
                    imaging.ocr_text((0, 0, 16, 16))
                    C.log("文字识别已预热完成")
            except Exception as e:
                C.log("文字识别预热失败：%r" % (e,))

        threading.Thread(target=work, daemon=True).start()

    def _refresh_watch(self):
        if not self._hook:
            return
        w.CHAR_INPUT = str(self.cfg["char_input"] or "key")
        keys = set(self.manager.hold_keys().keys())
        keys.update(pair[0] for pair in self._mouse_hotkeys.values())
        # 抑制键只识别、不拦截：放进监视集合，physical_down 才有它，
        # 但它该怎么传给系统/游戏还怎么传（不能因为设了抑制就让 Alt 全局失效）。
        swallow = {}
        for t in self.manager.tasks:
            sv = int(t.data.get("suppress_vk") or 0)
            if not sv:
                continue
            keys.add(sv)
            # 按住抑制键时按本任务的触发键：合成松开抑制键，再放行真实按键。
            # 只处理单键触发；组合键触发不参与（它不需要还原字符）。
            if t.data.get("trigger") == "hold":
                tk = int(t.data.get("hold_key") or 0)
                mods = int(t.data.get("hold_mods") or 0)
            else:
                tk = int(t.data.get("hotkey") or 0)
                mods = int(t.data.get("hotkey_mods") or 0)
            if tk and not mods and tk not in w.X_BUTTON_VKS:
                swallow.setdefault(tk, set()).add(sv)
        self._hook.swallow_map = swallow
        # 鼠标侧键的急停不走 RegisterHotKey，也要靠钩子
        sk = int(self.cfg["stop_hotkey"] or 0)
        if sk in w.X_BUTTON_VKS:
            keys.add(sk)
        pk = int(self.cfg["pause_hotkey"] or 0)
        if pk in w.X_BUTTON_VKS:
            keys.add(pk)
        kh = int(self.cfg["kill_hotkey"] or 0)
        if kh in w.X_BUTTON_VKS:
            keys.add(kh)
        self._hook.watch_keys(keys)
        self._hook.watch_all = bool(self._picking)

    def _on_key_event(self, vk, down):
        """钩子线程：只记录时间线 + 处理改键捕获。

        按住/松开的启停不在这里做 —— 钩子回调受 GIL 调度影响，主线程一忙
        松开就会晚几十毫秒。交给 HoldWatcher 每 10ms 读一次 physical_down，
        最坏只多打 10ms；它读的状态在钩子层已过滤掉注入事件，
        所以连点器自己连发的 F 不会被误判成松手。
        """
        try:
            TR.add("phys_down" if down else "phys_up")
            TR.add("%s_%02X" % ("down" if down else "up", vk))
            if self._picking:
                mods = w.mod_state() if down else 0
                self._hold_queue.put_nowait((vk, down, mods))
        except Exception:
            pass

    def _hold_down(self, vk):
        """HoldWatcher 线程：物理按下。先看鼠标侧键热键，再看按住任务。"""
        if self._picking:
            return          # 正在改键，别顺手把任务启动了
        # 鼠标侧键的急停键：按一下立刻停全部
        sk = int(self.cfg["stop_hotkey"] or 0)
        if sk and sk in w.X_BUTTON_VKS and vk == sk:
            need = int(self.cfg["stop_mods"] or 0)
            if not need or (w.mod_state() & need) == need:
                self._ui_post(self.stop_all)
                return
        # 鼠标侧键的全局暂停键
        pk = int(self.cfg["pause_hotkey"] or 0)
        if pk and pk in w.X_BUTTON_VKS and vk == pk:
            need = int(self.cfg["pause_mods"] or 0)
            if not need or (w.mod_state() & need) == need:
                self._ui_post(self._toggle_pause_all)
                return
        # 金舟救急：侧键按下瞬间强杀金舟并重启
        kh = int(self.cfg["kill_hotkey"] or 0)
        if kh and kh in w.X_BUTTON_VKS and vk == kh:
            need = int(self.cfg["kill_mods"] or 0)
            if not need or (w.mod_state() & need) == need:
                self._ui_post(self._kill_jz_and_restart)
                return
        # 前台 exe 在按下的这一刻看一眼：侧键热键投递到主线程时可能已经变天
        fg = w.foreground_exe()
        # 鼠标侧键做的「按下切换」热键：RegisterHotKey 不支持鼠标，走钩子轮询
        for hid, pair in list(self._mouse_hotkeys.items()):
            if pair[0] != vk:
                continue
            need = int(pair[1] or 0) & (w.MOD_ALT | w.MOD_CONTROL |
                                        w.MOD_SHIFT | w.MOD_WIN)
            if need and (w.mod_state() & need) != need:
                continue
            self._ui_post(lambda h=hid, f=fg: self._hotkey_fired(h, f))

        # 按住触发的任务：同样按「特化应用」分流，只启动命中的那一批
        state = w.mod_state()
        # 输入法打开且处于中文模式时，哪怕候选窗还没弹出来，按键也会被当打字。
        typing_now = w.ime_typing_active()
        started = []
        for need, _group in self.manager.hold_groups(vk).items():
            if need and (state & need) != need:
                continue
            for task in self.manager.resolve_hold(vk, need, fg):
                if typing_now and bool(task.data.get("typing_guard", True)):
                    TR.add("typing_guard_skip")
                    continue
                if task.running or self._paused or self._suppressed(task):
                    continue
                if task.kind == "macro" and not task.steps:
                    task.load_macro()
                if task.kind != "macro" or task.steps:
                    if self.cfg["refocus"] and self._prev_hwnd:
                        hwnd = self._prev_hwnd
                        self._ui_post(
                            lambda h=hwnd: self.root.after(
                                60, lambda: w.refocus(h)))
                    if task.start():
                        started.append(task)
        self._held_tasks[vk] = started

    def _hold_up(self, vk):
        """松开：只停这次按住启动的任务，别把别的任务（或别的特化项）也停了。"""
        started = self._held_tasks.pop(vk, None)
        if started is None:
            started = self.manager.hold_keys().get(vk, [])
        for task in started:
            task.stop()

    def _suppressed(self, task):
        """按住本任务的「抑制键」时返回 True —— 这次不触发。

        只读 physical_down（钩子层已过滤连点器自己发的键），
        所以抑制键是 Alt 这种也能正确判断，不会被程序自己发的键干扰。
        """
        vk = int(task.data.get("suppress_vk") or 0)
        if not vk:
            return False
        try:
            # 左右 Alt/Ctrl/Shift 的低级钩子键码可能和捕获时不同，用等价比较。
            # _released_suppress 是「已合成松开、但人手仍按着」的抑制键，
            # 必须继续算作抑制状态，否则松开后会开始连点。
            return (any(w.same_key(vk, p) for p in self._hook.physical_down)
                    or any(w.same_key(vk, p)
                           for p in self._hook._released_suppress))
        except Exception:
            return False

    def _drain_hold(self):
        """只处理改键捕获。按住触发的启停由 HoldWatcher 10ms 轮询负责。"""
        for _ in range(32):
            try:
                vk, down, mods = self._hold_queue.get_nowait()
            except queue.Empty:
                return
            if not self._picking:
                continue
            if not down:
                continue                         # 只认按下
            if w.is_modifier(vk) and not self._picking_allow_mod:
                # Alt/Ctrl/Shift/Win 自己只当修饰，提示用户接着按主键
                self.status.configure(
                    text="再按一个键（当前按着 %s）" % _vk_single(vk), fg=BLUE)
                continue
            cb = self._picking
            self._picking = None
            self._picking_allow_mod = False
            self._refresh_watch()
            cb(vk, mods)

    def _start_hotkeys(self):
        self._hotkeys = w.HotkeyManager(self._on_hotkey)
        self._hotkeys.start()
        self._hotkeys.ready.wait(1.0)

    def ask_key(self, callback, hint="按下要用的键", allow_modifier=False):
        """进入按键捕获状态；按下的第一个键会回调给 callback。

        allow_modifier=True 时 Alt/Ctrl/Shift/Win 也能作为结果，
        抑制键需要这个（用户常用 Alt）。
        """
        self._picking = callback
        self._picking_allow_mod = allow_modifier
        self._refresh_watch()
        self.status.configure(text=hint, fg=BLUE)

    def _pick_trigger_key(self, task):
        def done(vk, mods=0):
            if task.data["trigger"] == "hold":
                task.data["hold_key"] = vk
                task.data["hold_mods"] = mods
            else:
                task.data["hotkey"] = vk
                task.data["hotkey_mods"] = mods
            self._save()
            self._apply_hotkeys()
            self._refresh_watch()
            self._refresh_card(task)
            self.status.configure(text="已设为 %s" % vk_name(vk, mods), fg=GREEN)
        self.ask_key(done, "按下「%s」要用的键（%s，键盘或鼠标侧键）" % (
            task.name, "按住触发" if task.data["trigger"] == "hold" else "热键"))

    def _clear_card_key(self, task):
        """卡片上的键名右键：清掉这个任务的触发键。"""
        if task.data["trigger"] == "hold" and task.kind != "macro":
            task.data["hold_key"] = 0
            task.data["hold_mods"] = 0
            what = "按住键"
        else:
            task.data["hotkey"] = 0
            task.data["hotkey_mods"] = 0
            what = "热键"
        self._save()
        self._apply_hotkeys()
        self._refresh_watch()
        self._refresh_card(task)
        self.status.configure(
            text="已清除%s：这个任务只能用卡片上的「开始」启动" % what, fg=AMBER)

    # ---------------- 托盘 ----------------

    def _ui_post(self, fn):
        try:
            self._ui_queue.put_nowait(fn)
        except Exception:
            pass

    def _start_tray(self):
        try:
            self.tray = hudmod.Tray(self._ui_post, self._show_window,
                                    self.stop_all, self._quit)
        except Exception as e:
            C.log("托盘启动失败：%s" % e)
            self.tray = None

    def _show_window(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    # ---------------- 编辑弹窗 ----------------

    def edit_task(self, task):
        TaskEditor(self, task)

    # ---------------- 保存与退出 ----------------

    def _save(self):
        self.cfg.save(self.manager.to_data())

    def _on_close(self):
        """点叉默认收回托盘，不退出程序。

        以前只有任务在跑时才隐藏，没跑就直接退 —— 想切后台必须留个任务，
        很容易误关。现在有托盘就一律隐藏；托盘都没起来才真退。
        """
        if self.tray:
            self.root.withdraw()
            C.log("窗口已最小化到托盘")
            try:
                self.tray.notify("仍在后台运行，右键托盘图标可退出")
            except Exception:
                pass
            return
        self._quit()

    def _quit(self):
        self._closing = True
        try:
            if self.affinity:
                self.affinity.stop()
        except Exception:
            pass
        try:
            if self.jz_guard:
                self.jz_guard.stop()
        except Exception:
            pass
        try:
            self.manager.stop_all()
        except Exception:
            pass
        self._save()
        try:
            if self.hud:
                self.hud.destroy()
        except Exception:
            pass
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        C.log("退出")
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


# ---------------- 任务编辑弹窗 ----------------

KIND_HINT = {
    "key": "按设定间隔反复按同一个键",
    "mouse": "按设定间隔反复点击鼠标",
    "macro": "执行金舟 .jzs 宏，支持找图、找字和成功 / 失败分支",
}


class TaskEditor:
    """任务设置。

    改一项就地刷新，不重建整个窗口 —— 重建会闪一下，还容易丢焦点。
    只有"触发方式"这种会增减行的改动才真重建，重建时保留原位置。
    """

    def __init__(self, app, task, pos=None):
        self.app = app
        self.task = task
        self.sc = app.sc
        self._syncers = []
        self.win = tk.Toplevel(app.root)
        self.win.title("设置 · %s" % task.name)
        self.win.configure(bg=BG)
        self.win.transient(app.root)
        self.win.resizable(True, True)
        self.win._ldq_scale = self.sc
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self.win.bind("<Escape>", lambda e: self._close())
        self._build()
        self._place(pos)
        self.win.grab_set()
        self._dark_bar()
        D.set_window_icon(self.win)

    def s(self, n):
        return max(1, int(round(n * self.sc)))

    def _dark_bar(self):
        try:
            self.win.update_idletasks()
            hwnd = int(self.win.winfo_id())
            root = w.user32.GetAncestor(hwnd, 2) or hwnd
            w.set_dark_title(root)
        except Exception:
            pass

    def _place(self, pos=None):
        self.win.update_idletasks()
        ww = max(self.s(460), self.win.winfo_reqwidth())
        hh = min(self.s(780), self.win.winfo_reqheight())
        if pos:
            x, y = pos
        else:
            sw, sh = w.screen_size()
            x = (sw - ww) // 2
            y = max(20, (sh - hh) // 3)
        self.win.geometry("%dx%d+%d+%d" % (ww, hh, x, y))

    # ---- 结构 ----
    def _build(self):
        outer = tk.Frame(self.win, bg=BG)
        outer.pack(fill="both", expand=True, padx=self.s(16), pady=self.s(14))
        self.body = outer
        t = self.task
        d = t.data

        tk.Label(outer, text=T.KIND_NAMES.get(t.kind, t.kind), bg=BG, fg=BLUE,
                 font=self.app.f_small, anchor="w").pack(fill="x")
        tk.Label(outer, text=t.name, bg=BG, fg=TEXT, font=self.app.f_name,
                 anchor="w").pack(fill="x", pady=(self.s(1), 0))
        tk.Label(outer, text=KIND_HINT.get(t.kind, ""), bg=BG, fg=MUTED,
                 font=self.app.f_small, anchor="w").pack(fill="x",
                                                         pady=(self.s(2), self.s(2)))

        box = self._section("基本")
        self._row(box, "名称", lambda: t.name, self._set_name)
        if t.kind == "macro":
            self._row(box, "触发方式", lambda: "热键切换", self._hint_macro_trigger,
                      arrow=False, tint=MUTED)
        else:
            self._seg(box, "触发方式", ["热键切换", "按住触发"],
                      self._trigger_idx, self._set_trigger)
        if d["trigger"] == "hold" and t.kind != "macro":
            self._row(box, "按住这个键",
                      lambda: (vk_name(d["hold_key"], d.get("hold_mods"))
                               if d.get("hold_key") else "未设置"),
                      self._set_hold_key, on_clear=self._clear_hold_key)
        else:
            self._row(box, "热键",
                      lambda: (vk_name(d["hotkey"], d.get("hotkey_mods"))
                               if d.get("hotkey") else "未设置"),
                      self._set_hotkey, on_clear=self._clear_hotkey)

        self._row(box, "按住不触发",
                  lambda: (vk_name(d["suppress_vk"], d.get("suppress_mods"))
                           if d.get("suppress_vk") else "不设"),
                  self._set_suppress, on_clear=self._clear_suppress)
        self._row(box, "特化应用",
                  lambda: d.get("app_exe") or "默认（不限应用）",
                  self._set_app, on_clear=self._clear_app)

        box = self._section("动作")
        if t.kind == "key":
            self._row(box, "连按的键", lambda: vk_name(d["key_vk"]), self._set_key)
        elif t.kind == "mouse":
            self._seg(box, "鼠标键", ["左键", "右键", "中键"],
                      lambda: {"left": 0, "right": 1, "middle": 2}[d["button"]],
                      self._set_button)
            self._row(box, "锁定坐标", self._pos_text, self._set_pos)
        else:
            self._row(box, "宏文件",
                      lambda: os.path.basename(d["macro_file"]) or "点这里选一个",
                      self._set_macro, tint=BLUE)
            self._row(box, "跑几遍", lambda: str(d["macro_loop"]), self._set_loop)

        if t.kind != "macro":
            self._row(box, "间隔", lambda: "%d 毫秒" % d["interval"],
                      self._set_interval)
            self._row(box, "随机间隔", self._random_text, self._set_random)
            self._row(box, "按下时长",
                      lambda: ("%d 毫秒" % d["press_ms"]) if d["press_ms"] else "最短",
                      self._set_press)

        box = self._section("限制与条件")
        self._row(box, "次数上限",
                  lambda: str(d["limit"]) if d["limit"] else "不限", self._set_limit)
        self._row(box, "只在前台程序", lambda: d["bind_exe"] or "不限", self._set_bind)
        self._seg(box, "显示浮窗", ["开", "关"],
                  lambda: 0 if d["show_hud"] else 1, self._set_hud)
        if t.kind != "macro":
            self._seg(box, "不影响打字", ["开", "关"],
                      lambda: 0 if d.get("typing_guard", True) else 1,
                      self._set_typing_guard)

        if t.kind == "macro":
            self._preview(outer)

        self._footer(outer)

    def _section(self, title):
        tk.Label(self.body, text=title, bg=BG, fg=DIM, font=self.app.f_small,
                 anchor="w").pack(fill="x", pady=(self.s(9), self.s(3)))
        box = tk.Frame(self.body, bg=CARD)
        box.pack(fill="x")
        return box

    def _row(self, box, label, getter, cmd, arrow=True, tint=None, on_clear=None):
        """一行「标签 —— 值 ›」。值用蓝色表示可点；右键清除。"""
        wrap = tk.Frame(box, bg=CARD)
        wrap.pack(fill="x")
        inner = tk.Frame(wrap, bg=CARD)
        inner.pack(fill="x", padx=self.s(11), pady=self.s(8))
        lb = tk.Label(inner, text=label, bg=CARD, fg=TEXT, font=self.app.f_body,
                      anchor="w")
        lb.pack(side="left")
        ar = tk.Label(inner, text="›" if arrow else "", bg=CARD, fg=DIM,
                      font=self.app.f_small)
        ar.pack(side="right", padx=(self.s(4), 0))
        val = tk.Label(inner, text=getter(), bg=CARD, fg=tint or BLUE,
                       font=self.app.f_body, anchor="e", cursor="hand2")
        val.pack(side="right")

        def click(_e):
            cmd()

        for wgt in (val, ar):
            wgt.bind("<Button-1>", click)
            if on_clear:
                wgt.bind("<Button-3>", lambda e: on_clear())
        if arrow:
            val.bind("<Enter>", lambda e: val.configure(fg=TEXT))
            val.bind("<Leave>", lambda e: val.configure(fg=tint or BLUE))

        self._syncers.append(lambda: val.configure(text=getter()))
        return val

    def _seg(self, box, label, options, index_getter, cmd):
        """分段选择：几个并排的小块，选中的高亮。"""
        wrap = tk.Frame(box, bg=CARD)
        wrap.pack(fill="x")
        inner = tk.Frame(wrap, bg=CARD)
        inner.pack(fill="x", padx=self.s(11), pady=self.s(7))
        tk.Label(inner, text=label, bg=CARD, fg=TEXT, font=self.app.f_body,
                 anchor="w").pack(side="left")
        seg = tk.Frame(inner, bg=CARD)
        seg.pack(side="right")
        chips = []
        for i, text in enumerate(options):
            c = tk.Label(seg, text=text, bg=CARD2, fg=MUTED,
                         font=self.app.f_small, padx=self.s(10), pady=self.s(4),
                         cursor="hand2")
            c.pack(side="left", padx=(self.s(4), 0))
            c.bind("<Button-1>", lambda e, k=i: cmd(k))
            chips.append(c)

        def sync():
            cur = index_getter()
            for i, c in enumerate(chips):
                on = (i == cur)
                c.configure(bg=BLUE if on else CARD2,
                            fg="#ffffff" if on else MUTED)

        self._syncers.append(sync)
        sync()

    def _preview(self, parent):
        box = tk.Frame(parent, bg=CARD)
        box.pack(fill="both", expand=True, pady=(self.s(9), 0))
        head = tk.Frame(box, bg=CARD)
        head.pack(fill="x", padx=self.s(11), pady=(self.s(8), self.s(4)))
        lines = self.task.macro_lines()
        tk.Label(head, text="动作预览（%d 个）" % len(lines), bg=CARD, fg=DIM,
                 font=self.app.f_small, anchor="w").pack(side="left")
        test = tk.Label(head, text="测试识别", bg=CARD2, fg=AMBER,
                        font=self.app.f_small, padx=self.s(9), pady=self.s(3),
                        cursor="hand2")
        test.pack(side="right")
        test.bind("<Button-1>", lambda e: self._selfcheck())

        if lines:
            wrap = tk.Frame(box, bg=CARD2)
            wrap.pack(fill="both", expand=True, padx=self.s(10),
                      pady=(0, self.s(10)))
            txt = tk.Text(wrap, height=min(9, len(lines)), bg=CARD2, fg="#b8bdc5",
                          font=self.app.f_mono, bd=0, highlightthickness=0,
                          wrap="none", padx=self.s(8), pady=self.s(6))
            sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview,
                               style="Thin.Vertical.TScrollbar")
            txt.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            txt.pack(side="left", fill="both", expand=True)
            txt.insert("1.0", "\n".join(lines))
            txt.configure(state="disabled")
        else:
            tk.Label(box, text=self.task.macro_error or "还没有动作", bg=CARD,
                     fg=AMBER, font=self.app.f_small, anchor="w").pack(
                fill="x", padx=self.s(11), pady=(0, self.s(10)))

    def _footer(self, parent):
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill="x", pady=(self.s(14), 0))

        ok = tk.Label(bar, text="完成", bg=GREEN, fg="#0b1a10",
                      font=self.app.f_btn, padx=self.s(22), pady=self.s(7),
                      cursor="hand2")
        ok.pack(side="right")
        ok.bind("<Button-1>", lambda e: self._close())

        rm = tk.Label(bar, text="删除这个任务", bg=BG, fg=RED,
                      font=self.app.f_small, padx=self.s(2), pady=self.s(7),
                      cursor="hand2")
        rm.pack(side="left")
        rm.bind("<Button-1>", lambda e: self._delete())

    # ---- 刷新 ----
    def _sync(self):
        for fn in self._syncers:
            try:
                fn()
            except Exception:
                pass
        self.app._save()
        self.app._apply_hotkeys()
        self.app._refresh_watch()
        self.app._refresh_card(self.task)

    def _reopen(self):
        """只有会增减行的时候才真重建，记住原位置免得窗口乱跳。"""
        try:
            pos = (self.win.winfo_x(), self.win.winfo_y())
        except Exception:
            pos = None
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()
        TaskEditor(self.app, self.task, pos)

    def _close(self):
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()

    def _delete(self):
        self._close()
        self.app.remove_task(self.task)

    # ---- 展示 ----
    def _hint_macro_trigger(self):
        self.app.status.configure(
            text="宏固定用热键切换：按住触发会在松手那一刻把宏掐断",
            fg=AMBER)

    def _trigger_idx(self):
        return 1 if self.task.data["trigger"] == "hold" else 0

    def _random_text(self):
        d = self.task.data
        if not d["random_on"]:
            return "关"
        return "%d ~ %d 毫秒" % (min(d["rand_min"], d["rand_max"]),
                                max(d["rand_min"], d["rand_max"]))

    def _pos_text(self):
        d = self.task.data
        if not d["lock_pos"]:
            return "关"
        return "(%d, %d)" % (d["pos_x"], d["pos_y"])

    # ---- 设置回调 ----
    def _set_name(self):
        v = D.ask_text(self.win, "改个名字", "只影响显示，不影响功能。",
                       self.task.data["name"])
        if v:
            self.task.data["name"] = v
            self.win.title("设置 · %s" % v)
            self._sync()
            self._reopen()

    def _set_trigger(self, idx):
        self.task.data["trigger"] = "hold" if idx else "hotkey"
        self._sync()
        self._reopen()

    def _set_hotkey(self):
        self.win.grab_release()

        def cb(vk, mods=0):
            self.task.data["hotkey"] = vk
            self.task.data["hotkey_mods"] = mods
            self._sync()
            self._reopen()

        self.app.ask_key(cb, "按下「%s」的新热键（可以先按住 Alt/Ctrl/Shift）"
                         % self.task.name)

    def _set_hold_key(self):
        self.win.grab_release()

        def cb(vk, mods=0):
            self.task.data["hold_key"] = vk
            self.task.data["hold_mods"] = mods
            self._sync()
            self._reopen()

        self.app.ask_key(cb, "按下「%s」的按住键（键盘或鼠标侧键，可先按住 Alt/Ctrl/Shift）"
                         % self.task.name)

    def _set_key(self):
        self.win.grab_release()

        def cb(vk, mods=0):
            # 连点的键不吃修饰位：它就是要反复敲的那个键本身
            self.task.data["key_vk"] = vk
            self._sync()
            self._reopen()

        self.app.ask_key(cb, "按下要连按的键（键盘键或鼠标侧键）")

    def _set_suppress(self):
        """设置「按住不触发」的抑制键；再按一次同一个键取消。"""
        self.win.grab_release()
        cur = int(self.task.data.get("suppress_vk") or 0)

        def cb(vk, mods=0):
            if vk == cur:
                self.task.data["suppress_vk"] = 0
                self.task.data["suppress_mods"] = 0
            else:
                self.task.data["suppress_vk"] = vk
                # 抑制键只看它自己是否被按住，不叠加修饰位
                self.task.data["suppress_mods"] = 0
            self._sync()
            self._reopen()

        self.app.ask_key(
            cb,
            "按下「%s」的抑制键：按住它时本任务不触发。"
            "再按一次当前键取消，右键点这一行也能清除。" % self.task.name,
            allow_modifier=True)

    def _clear_hold_key(self):
        self.task.data["hold_key"] = 0
        self.task.data["hold_mods"] = 0
        self._sync()
        self._reopen()
        self.app.status.configure(
            text="已清除按住键：这个任务只能用卡片上的「开始」启动", fg=AMBER)

    def _clear_hotkey(self):
        self.task.data["hotkey"] = 0
        self.task.data["hotkey_mods"] = 0
        self._sync()
        self._reopen()
        self.app.status.configure(
            text="已清除热键：这个任务只能用卡片上的「开始」启动", fg=AMBER)

    def _clear_suppress(self):
        self.task.data["suppress_vk"] = 0
        self.task.data["suppress_mods"] = 0
        self._sync()
        self._reopen()
        self.app.status.configure(text="已清除抑制键", fg=MUTED)

    def _set_app(self):
        """选「特化应用」：只在前台是它时按这个键才轮到本任务。

        不选 = 默认项：当前前台不是同热键下其他任务指定的应用时生效。
        """
        self.win.grab_release()
        cur = (self.task.data.get("app_exe") or "").strip()
        chooser = getattr(self.app, "choose_app", None)
        try:
            if chooser is not None:
                r = chooser(self.win, cur)
            else:
                r = D.choose_app(self.win, w.list_apps(), cur)
        finally:
            try:
                self.win.grab_set()
                # 用选应用快捷键时人是在别的窗口里按的：选完把设置页拉回前台
                self.win.lift()
                self.win.focus_force()
            except Exception:
                pass
        if r is None:
            return
        self.task.data["app_exe"] = r
        self._sync()
        if r:
            self.app.status.configure(
                text="特化应用：只有 %s 在前台时，这个热键才归「%s」"
                     % (r, self.task.name), fg=GREEN)
        else:
            self.app.status.configure(
                text="已设为默认项：前台不是其他特化应用时生效", fg=MUTED)

    def _clear_app(self):
        self.task.data["app_exe"] = ""
        self._sync()
        self.app.status.configure(
            text="已清除特化应用：「%s」作为默认项" % self.task.name, fg=MUTED)

    def _set_button(self, idx):
        self.task.data["button"] = ["left", "right", "middle"][idx]
        self._sync()

    def _set_pos(self):
        d = self.task.data
        if d["lock_pos"]:
            d["lock_pos"] = False
        else:
            x, y = w.cursor_pos()
            d["pos_x"], d["pos_y"] = x, y
            d["lock_pos"] = True
            self.app.status.configure(
                text="已锁定到当前鼠标位置 (%d, %d) —— 把鼠标放到要点的位置再点这一行"
                     % (x, y), fg=GREEN)
        self._sync()

    def _set_interval(self):
        v = D.ask_number(self.win, "间隔", "两次动作之间隔多久。越小越快。",
                         self.task.data["interval"], 1, 60000)
        if v:
            self.task.data["interval"] = v
            self._sync()

    def _set_random(self):
        d = self.task.data
        if d["random_on"]:
            d["random_on"] = False
            self._sync()
            return
        v = D.ask_number(self.win, "随机下限", "在这个区间里随机取一个间隔，看起来更像真人。",
                         d["rand_min"], 1, 60000)
        if not v:
            return
        v2 = D.ask_number(self.win, "随机上限", "上限要不小于下限。",
                          d["rand_max"], v, 60000)
        if not v2:
            return
        d["rand_min"], d["rand_max"], d["random_on"] = v, v2, True
        self._sync()

    def _set_press(self):
        v = D.ask_number(self.win, "按下时长",
                         "每次按下保持多久。填 0 表示最短，一般是几毫秒。",
                         self.task.data["press_ms"], 0, 5000)
        if v is not None:
            self.task.data["press_ms"] = v
            self._sync()

    def _set_limit(self):
        v = D.ask_number(self.win, "次数上限", "跑够这么多次自动停。填 0 表示不限。",
                         self.task.data["limit"], 0, 100000000,
                         suffix="次")
        if v is not None:
            self.task.data["limit"] = v
            self._sync()

    def _set_bind(self):
        v = D.ask_text(self.win, "只在某个程序前台时生效",
                       "填程序名，例如 YuanShen.exe。留空表示不管前台是谁都跑。",
                       self.task.data["bind_exe"])
        if v is not None:
            self.task.data["bind_exe"] = v.strip()
            self._sync()

    def _set_hud(self, idx):
        self.task.data["show_hud"] = (idx == 0)
        self._sync()

    def _set_typing_guard(self, idx):
        on = (idx == 0)
        setter = getattr(self.task, "set_typing_guard", None)
        if setter is not None:
            setter(on)             # 同时在跑的按住任务也立刻按新值判断
        else:
            self.task.data["typing_guard"] = on
        self._sync()
        self.app.status.configure(
            text="不影响打字：%s（输入法正在打字时「%s」自动让路）" % (
                "开" if on else "关", self.task.name),
            fg=GREEN if on else MUTED)

    def _set_macro(self):
        self.win.grab_release()
        p = filedialog.askopenfilename(
            parent=self.win, title="选择金舟宏",
            filetypes=[("金舟宏", "*.jzs *.jzmacro"), ("所有文件", "*.*")])
        if not p:
            self.win.grab_set()
            return
        self.task.data["macro_file"] = p
        self.task.load_macro()
        if self.task.macro_error:
            self.app.status.configure(text="宏加载失败：%s" % self.task.macro_error,
                                      fg=RED)
        self._sync()
        self._reopen()

    def _set_loop(self):
        v = D.ask_number(self.win, "跑几遍", "整套宏重复执行多少次。",
                         self.task.data["macro_loop"], 1, 100000, suffix="遍")
        if v:
            self.task.data["macro_loop"] = v
            self._sync()

    def _selfcheck(self):
        """把宏里的识别动作各跑一次，让用户亲眼看到识别到底读到什么。"""
        self.win.grab_release()
        steps = self.task.steps or []
        if not steps:
            self.task.load_macro()
            steps = self.task.steps or []
        if not steps:
            D.alert(self.win, "测试识别",
                    "这个宏还没加载成功，先选一个宏文件。")
            self.win.grab_set()
            return
        shot_dir = os.path.join(C.base_dir(), "识别自检")
        try:
            results = jzmacro.selfcheck(steps, self.task.base_dir, shot_dir)
        except Exception as e:
            D.alert(self.win, "测试识别", "自检出错：%s" % e)
            self.win.grab_set()
            return
        if not results:
            D.alert(self.win, "测试识别",
                    "这个宏里没有识别动作（找图 / 找字 / 找色 / 比色），"
                    "所以没有可测的东西。")
            self.win.grab_set()
            return
        SelfCheckWindow(self.app, self.win, results, shot_dir)
        self.win.grab_set()


class SelfCheckWindow:
    """识别自检结果：每一步认得什么、过没过，配截图目录。"""

    def __init__(self, app, parent, results, shot_dir):
        self.sc = app.sc
        self.win = tk.Toplevel(parent)
        self.win.title("识别自检")
        self.win.configure(bg=BG)
        self.win.transient(parent)
        self.win._ldq_scale = self.sc
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        outer = tk.Frame(self.win, bg=BG)
        outer.pack(fill="both", expand=True, padx=self.s(16), pady=self.s(14))

        ok_n = sum(1 for r in results if r["ok"])
        tk.Label(outer, text="识别自检", bg=BG, fg=TEXT,
                 font=app.f_name, anchor="w").pack(fill="x")
        tk.Label(outer,
                 text="%d 个识别动作，%d 个通过。下面是每一步实际读到的内容。"
                      % (len(results), ok_n),
                 bg=BG, fg=MUTED, font=app.f_small, anchor="w").pack(
            fill="x", pady=(self.s(2), self.s(10)))

        box = tk.Frame(outer, bg=CARD)
        box.pack(fill="both", expand=True)
        txt = tk.Text(box, height=min(16, len(results) * 3 + 2), bg=CARD,
                      fg=TEXT, font=app.f_mono, bd=0, highlightthickness=0,
                      wrap="word", padx=self.s(10), pady=self.s(8))
        sb = ttk.Scrollbar(box, orient="vertical", command=txt.yview,
                           style="Thin.Vertical.TScrollbar")
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)

        for r in results:
            txt.insert("end", "第 %d 步 · %s\n" % (r["idx"], r["name"]))
            txt.insert("end", "  想找：%s\n" % (r["want"] or "（空）"))
            txt.insert("end", "  区域：(%d, %d) - (%d, %d)\n" % tuple(r["region"]))
            if r["got"]:
                txt.insert("end", "  读到：%s\n" % r["got"].strip())
            txt.insert("end", "  结果：%s\n\n" % (
                "通过" if r["ok"] else "失败 —— " + r["note"]))
            txt.tag_add("head", "end-5l", "end-4l")
        txt.tag_configure("head", foreground=BLUE)
        txt.configure(state="disabled")

        bar = tk.Frame(outer, bg=BG)
        bar.pack(fill="x", pady=(self.s(10), 0))
        ok = tk.Label(bar, text="知道了", bg=GREEN, fg="#0b1a10",
                      font=app.f_btn, padx=self.s(20), pady=self.s(7),
                      cursor="hand2")
        ok.pack(side="right")
        ok.bind("<Button-1>", lambda e: self._close())
        if shot_dir and os.path.isdir(shot_dir):
            op = tk.Label(bar, text="打开截图文件夹", bg=CARD2, fg=AMBER,
                          font=app.f_body, padx=self.s(14), pady=self.s(7),
                          cursor="hand2")
            op.pack(side="right", padx=(0, self.s(8)))
            op.bind("<Button-1>", lambda e: self._open_dir(shot_dir))
            tk.Label(bar, text="截图存在 %s" % shot_dir, bg=BG, fg=DIM,
                     font=app.f_small).pack(side="left")

        self.win.update_idletasks()
        ww = max(self.s(560), self.win.winfo_reqwidth())
        hh = min(self.s(620), self.win.winfo_reqheight())
        sw, sh = w.screen_size()
        self.win.geometry("%dx%d+%d+%d" % (ww, hh, (sw - ww) // 2,
                                           max(20, (sh - hh) // 4)))
        self.win.grab_set()
        try:
            self.win.update_idletasks()
            hwnd = int(self.win.winfo_id())
            root = w.user32.GetAncestor(hwnd, 2) or hwnd
            w.set_dark_title(root)
        except Exception:
            pass

    def s(self, n):
        return max(1, int(round(n * self.sc)))

    def _open_dir(self, path):
        try:
            os.startfile(path)
        except Exception:
            pass

    def _close(self):
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()
