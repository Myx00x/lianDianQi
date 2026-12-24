# -*- coding: utf-8 -*-
"""应用特化回归：同一个热键按当前前台应用分流。

覆盖：
1. 同一热键 + 不同「特化应用」= 不冲突，只注册一次
2. 前台命中特化 → 用特化任务；没命中 → 默认项；连默认项都没有 → 不触发
3. 两个默认项 / 两个同应用特化 → 后者算冲突、不生效
4. 按住触发同样按应用分流（只启动命中的，松开只停这次启动的）
5. 设置页里有「特化应用」一行，值随设置刷新
6. 热键分发 / 按住分发走的是分流后的任务

不真发键鼠、不真启动任务（start/stop 桩掉）。

用法：python tests/specialize_test.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["specialize_test", "--no-elevate"]

from app import tasks as T             # noqa: E402
from app import win32 as w             # noqa: E402
from app import dialogs as D           # noqa: E402
from app import ui as U                # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def mk(name, **kw):
    """造一条任务配置。"""
    d = {"id": "", "kind": "key", "name": name, "trigger": "hotkey",
         "hotkey": 0x70}
    d.update(kw)
    return d


F1 = 0x70
G = 0x47


def test_routing():
    print("\n== 1. 热键分流 ==")
    m = T.TaskManager([
        mk("Chrome 连点", hotkey=F1, app_exe="chrome.exe"),
        mk("默认连点", hotkey=F1, app_exe=""),
        mk("记事本连点", hotkey=F1, app_exe="notepad.exe", key_vk=0x42),
    ])
    hm = m.hotkey_map()
    check("同一热键只注册一次", len(hm) == 1, repr(hm))
    check("组合还是 F1", list(hm.values())[0] == (F1, 0), repr(hm))
    check("不同特化不算冲突", not m.conflicts, repr(m.conflicts))
    pair = (F1, 0)
    check("前台 chrome → chrome 特化", m.resolve_hotkey(pair, "chrome.exe") is m.tasks[0])
    check("前台大小写不敏感", m.resolve_hotkey(pair, "Chrome.EXE") is m.tasks[0])
    check("前台 notepad → notepad 特化",
          m.resolve_hotkey(pair, "notepad.exe") is m.tasks[2])
    check("其他前台 → 默认项", m.resolve_hotkey(pair, "wechat.exe") is m.tasks[1])
    check("前台为空 → 默认项", m.resolve_hotkey(pair, "") is m.tasks[1])

    # 没有默认项：不匹配就不触发
    m2 = T.TaskManager([
        mk("Chrome 连点", hotkey=F1, app_exe="chrome.exe"),
        mk("记事本连点", hotkey=F1, app_exe="notepad.exe"),
    ])
    check("没有默认项时也共用一次注册", len(m2.hotkey_map()) == 1)
    check("没有默认项且不匹配 → 不触发",
          m2.resolve_hotkey(pair, "wechat.exe") is None)
    check("没有默认项但匹配 → 命中特化",
          m2.resolve_hotkey(pair, "notepad.exe") is m2.tasks[1])

    # 两个默认项撞车
    m3 = T.TaskManager([
        mk("默认 1", hotkey=F1),
        mk("默认 2", hotkey=F1),
    ])
    hm3 = m3.hotkey_map()
    check("两个默认项同热键 → 判冲突",
          len(m3.conflicts) == 1 and m3.conflicts[0][0] is m3.tasks[1]
          and m3.conflicts[0][1] is m3.tasks[0], repr(m3.conflicts))
    check("冲突时只给靠前的注册", list(hm3) == [1], repr(hm3))
    check("默认项撞车后者不生效", m3.resolve_hotkey(pair, "x.exe") is m3.tasks[0])

    # 两个任务特化同一个应用
    m4 = T.TaskManager([
        mk("Chrome 1", hotkey=F1, app_exe="chrome.exe"),
        mk("Chrome 2", hotkey=F1, app_exe="chrome.exe"),
    ])
    m4.hotkey_map()
    check("同一应用重复特化 → 判冲突",
          len(m4.conflicts) == 1 and m4.conflicts[0][1] is m4.tasks[0])
    check("同应用重复时只认靠前的",
          m4.resolve_hotkey(pair, "chrome.exe") is m4.tasks[0])

    # 不同热键互不影响
    m5 = T.TaskManager([
        mk("A", hotkey=F1, app_exe="chrome.exe"),
        mk("B", hotkey=0x71, app_exe="chrome.exe"),
    ])
    hm5 = m5.hotkey_map()
    check("同一应用绑不同热键不冲突", not m5.conflicts and len(hm5) == 2)


def test_hold_routing():
    print("\n== 2. 按住触发分流 ==")
    mh = T.TaskManager([
        mk("Chrome 按住", trigger="hold", hold_key=G, app_exe="chrome.exe"),
        mk("默认按住", trigger="hold", hold_key=G, app_exe=""),
        mk("记事本按住", trigger="hold", hold_key=G, app_exe="notepad.exe"),
        mk("Shift 版", trigger="hold", hold_key=G, hold_mods=w.MOD_SHIFT,
           app_exe="chrome.exe"),
    ])
    check("按住键仍在监视表里", G in mh.hold_keys())
    check("按住：chrome → 只命中 chrome 特化",
          mh.resolve_hold(G, 0, "chrome.exe") == [mh.tasks[0]],
          repr([t.name for t in mh.resolve_hold(G, 0, "chrome.exe")]))
    check("按住：notepad → 命中 notepad 特化",
          mh.resolve_hold(G, 0, "notepad.exe") == [mh.tasks[2]])
    check("按住：其他前台 → 默认项",
          mh.resolve_hold(G, 0, "wechat.exe") == [mh.tasks[1]])
    check("按住：带 Shift 单独一组",
          mh.resolve_hold(G, w.MOD_SHIFT, "chrome.exe") == [mh.tasks[3]])
    mh2 = T.TaskManager([
        mk("Chrome 按住", trigger="hold", hold_key=G, app_exe="chrome.exe"),
    ])
    check("按住：没有默认项且不匹配 → 空",
          mh2.resolve_hold(G, 0, "wechat.exe") == [])


def test_hotkey_dispatch():
    print("\n== 3. 热键分发走分流后的任务 ==")
    m = T.TaskManager([
        mk("Chrome 连点", hotkey=F1, app_exe="chrome.exe"),
        mk("默认连点", hotkey=F1, app_exe=""),
    ])
    hid = list(m.hotkey_map().keys())[0]

    class FakeApp:
        def __init__(self):
            self.manager = m
            self.toggled = []

        def _suppressed(self, task):
            return False

        def toggle_task(self, task):
            self.toggled.append(task)

        def _hotkey_fired(self, hid, fg=None, hwnd=None, typing=None):
            return U.App._hotkey_fired(self, hid, fg, hwnd, typing)

    app = FakeApp()
    old_fg = w.foreground_exe
    try:
        w.foreground_exe = lambda: "chrome.exe"
        U.App._hotkey_fired(app, hid)
        check("chrome 前台按 F1 → 触发 chrome 特化",
              app.toggled == [m.tasks[0]],
              repr([t.name for t in app.toggled]))

        app.toggled.clear()
        w.foreground_exe = lambda: "wechat.exe"
        U.App._hotkey_fired(app, hid)
        check("别的应用前台按 F1 → 触发默认项",
              app.toggled == [m.tasks[1]],
              repr([t.name for t in app.toggled]))

        # 没有默认项时，不匹配就什么都不做
        m_none = T.TaskManager([mk("Chrome 连点", hotkey=F1,
                                   app_exe="chrome.exe")])
        app.manager = m_none
        app.toggled.clear()
        hid2 = list(m_none.hotkey_map().keys())[0]
        U.App._hotkey_fired(app, hid2)
        check("不匹配且无默认项 → 不触发任何任务", app.toggled == [])
    finally:
        w.foreground_exe = old_fg


def test_hold_dispatch():
    print("\n== 4. 按住分发：启动/松开只碰命中的 ==")
    m = T.TaskManager([
        mk("Chrome 按住", trigger="hold", hold_key=G, app_exe="chrome.exe"),
        mk("默认按住", trigger="hold", hold_key=G, app_exe=""),
    ])
    started, stopped = [], []
    for t in m.tasks:
        t.start = lambda _t=t: (started.append(_t) or True)
        t.stop = lambda _t=t: stopped.append(_t)

    class FakeHoldApp:
        def __init__(self):
            self.manager = m
            self._picking = False
            self.cfg = {"stop_hotkey": 0, "stop_mods": 0, "pause_hotkey": 0,
                        "pause_mods": 0, "kill_hotkey": 0, "kill_mods": 0,
                        "refocus": False}
            self._mouse_hotkeys = {}
            self._paused = False
            self._prev_hwnd = 0
            self._held_tasks = {}
            self.root = None

        def _suppressed(self, task):
            return False

        def _ui_post(self, fn):
            fn()

    app = FakeHoldApp()
    old_fg, old_mods = w.foreground_exe, w.mod_state
    try:
        w.mod_state = lambda: 0
        w.foreground_exe = lambda: "chrome.exe"
        U.App._hold_down(app, G)
        check("chrome 前台按住 G → 只启动 chrome 特化",
              started == [m.tasks[0]], repr([t.name for t in started]))
        U.App._hold_up(app, G)
        check("松开只停这次启动的（默认项不动）",
              stopped == [m.tasks[0]], repr([t.name for t in stopped]))
        check("松开后按住记录清空", G not in app._held_tasks)

        started.clear()
        stopped.clear()
        w.foreground_exe = lambda: "wechat.exe"
        U.App._hold_down(app, G)
        check("其他应用前台按住 G → 启动默认项",
              started == [m.tasks[1]], repr([t.name for t in started]))
        U.App._hold_up(app, G)
        check("松开停默认项", stopped == [m.tasks[1]])
    finally:
        w.foreground_exe, w.mod_state = old_fg, old_mods


def test_foreground_strict():
    """重点：没选「特化应用」的任务只在匹配的前台才响应热键，否则连按都不按。

    另外验「按下的那一刻」抓前台：投递到主线程时才看前台会晚 100ms，
    这中间切窗口就会分错任务。
    """
    print("\n== 3b. 前台不匹配就不响应（含按下那一刻的 fg 快照） ==")
    import queue
    m0 = T.TaskManager([
        mk("Chrome 连点", hotkey=F1, app_exe="chrome.exe"),
        mk("记事本连点", hotkey=F1, app_exe="notepad.exe"),
    ])
    hm = m0.hotkey_map()
    check("两个特化共用一个热键（注册 1 个）", len(hm) == 1, repr(hm))
    hid = list(hm.keys())[0]

    class FakeApp:
        def __init__(self, manager):
            self.manager = manager
            self.toggled = []
            self._ui_queue = queue.Queue()

        def _suppressed(self, task):
            return False

        def toggle_task(self, task):
            self.toggled.append(task)

        def _hotkey_fired(self, hid, fg=None, hwnd=None, typing=None):
            return U.App._hotkey_fired(self, hid, fg, hwnd, typing)

    app = FakeApp(m0)
    old_fg = w.foreground_exe
    try:
        # 没有默认项：前台不是这两个应用之一，就一个都不触发（不是只少触发）
        for other in ("wechat.exe", "", "chromee.exe", "chrome", "chrome.exe.bak",
                      "notepad", "notepad.exe2"):
            app.toggled.clear()
            w.foreground_exe = lambda v=other: v
            U.App._hotkey_fired(app, hid)
            check("前台=%r → 不响应任何任务" % other, app.toggled == [],
                  repr([t.name for t in app.toggled]))

        # 匹配（大小写不敏感）才轮到对应的那个
        app.toggled.clear()
        w.foreground_exe = lambda: "Chrome.EXE"
        U.App._hotkey_fired(app, hid)
        check("前台 Chrome.EXE → 只触发 Chrome 特化",
              app.toggled == [m0.tasks[0]], repr([t.name for t in app.toggled]))
        app.toggled.clear()
        w.foreground_exe = lambda: "NOTEPAD.EXE"
        U.App._hotkey_fired(app, hid)
        check("前台 NOTEPAD.EXE → 只触发记事本特化",
              app.toggled == [m0.tasks[1]], repr([t.name for t in app.toggled]))

        # 按下那一刻的 fg 快照优先：投递晚到时前台变了也不能跟着变
        app.toggled.clear()
        w.foreground_exe = lambda: "wechat.exe"          # 处理时已经切走
        U.App._hotkey_fired(app, hid, "chrome.exe")       # 按下时是 chrome
        check("用按下那一刻的前台分流（按下后切走也算 chrome）",
              app.toggled == [m0.tasks[0]], repr([t.name for t in app.toggled]))
        app.toggled.clear()
        w.foreground_exe = lambda: "chrome.exe"          # 处理时切到了 chrome
        U.App._hotkey_fired(app, hid, "wechat.exe")       # 按下时并不是 chrome
        check("按下时不是 chrome 的，处理时切到 chrome 也不响应",
              app.toggled == [], repr([t.name for t in app.toggled]))

        # _on_hotkey 在热键线程里就抓 fg，不能等主线程处理时再问
        app.toggled.clear()
        w.foreground_exe = lambda: "chrome.exe"
        old_hwnd = w.foreground_hwnd
        w.foreground_hwnd = lambda: 0
        try:
            U.App._on_hotkey(app, hid)
        finally:
            w.foreground_hwnd = old_hwnd
        w.foreground_exe = lambda: "wechat.exe"          # 之后才切走
        fn = app._ui_queue.get_nowait()
        fn()
        check("_on_hotkey 在按下时就抓好了 fg（投递后切走仍触发 chrome）",
              app.toggled == [m0.tasks[0]], repr([t.name for t in app.toggled]))
    finally:
        w.foreground_exe = old_fg

    # 宏任务同样受「特化应用」约束
    mm = T.TaskManager([
        mk("Chrome 宏", hotkey=F1, app_exe="chrome.exe", kind="macro"),
        mk("默认 连点", hotkey=F1, app_exe=""),
    ])
    check("宏任务也按应用分流：wechat → 默认项",
          mm.resolve_hotkey((F1, 0), "wechat.exe") is mm.tasks[1])
    check("宏任务也按应用分流：chrome → 宏",
          mm.resolve_hotkey((F1, 0), "chrome.exe") is mm.tasks[0])


def test_editor_row():
    print("\n== 5. 设置页「特化应用」行 ==")
    import tkinter as tk
    import tkinter.font as tkfont

    root = tk.Tk()
    root.withdraw()
    root._ldq_scale = 1.0

    class FakeApp:
        pass

    fa = FakeApp()
    fa.root = root
    fa.sc = 1.0
    fa.f_small = tkfont.Font(size=11)
    fa.f_body = tkfont.Font(size=13)
    fa.f_name = tkfont.Font(size=14)
    fa.f_btn = tkfont.Font(size=12)
    fa.f_mono = tkfont.Font(size=12)
    fa.status = tk.Label(root, text="")
    fa._save = lambda: None
    fa._apply_hotkeys = lambda: None
    fa._refresh_watch = lambda: None
    fa._refresh_card = lambda t: None

    t = T.Task({"id": "trow", "kind": "key", "name": "测试任务"})
    ed = U.TaskEditor(fa, t)
    try:
        def texts(w):
            out = []
            for ch in w.winfo_children():
                try:
                    if isinstance(ch, tk.Label):
                        out.append(ch.cget("text"))
                except Exception:
                    pass
                out.extend(texts(ch))
            return out

        root.update()
        ts = texts(ed.win)
        check("有「特化应用」行", "特化应用" in ts, repr(ts[:20]))
        check("默认显示默认（不限应用）", "默认（不限应用）" in ts)

        t.data["app_exe"] = "chrome.exe"
        ed._sync()
        root.update()
        ts2 = texts(ed.win)
        check("设了应用后那一行显示 exe 名", "chrome.exe" in ts2,
              repr([x for x in ts2 if "chrome" in x.lower()]))
    finally:
        try:
            ed._close()
        except Exception:
            pass
        root.destroy()

    check("选择应用弹窗的入口在 dialogs 里", callable(D.choose_app))
    apps = w.list_apps()
    check("list_apps 返回 [(exe, 标题)] 列表",
          isinstance(apps, list) and all(
              isinstance(a, tuple) and len(a) == 2 for a in apps),
          "当前 %d 个应用" % len(apps))


def test_app_picker():
    print("\n== 6. 选择应用弹窗（不阻塞，直接驱动） ==")
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root._ldq_scale = 1.0
    old_finish = D.DarkDialog.finish
    D.DarkDialog.finish = lambda self: None      # 不进入模态等待
    try:
        apps = [("chrome.exe", "Chrome — 主页"), ("notepad.exe", "无标题 - 记事本")]
        d = D.AppPickerDialog(root, apps, "chrome.exe")
        check("第一项是默认项", d._opts[0][0] == "" and "默认" in d._opts[0][1])
        sel = d._lb.curselection()
        check("当前设置的应用被预先选中",
              bool(sel) and d._opts[sel[0]][0] == "chrome.exe", repr(sel))
        d._take()
        check("点确定返回选中的应用", d.result == "chrome.exe", repr(d.result))

        d = D.AppPickerDialog(root, apps, "")
        d._lb.selection_clear(0, "end")
        d._lb.selection_set(0)
        d._take()
        check("选第一项（默认项）返回空串", d.result == "", repr(d.result))

        d = D.AppPickerDialog(root, apps, "old.exe")
        check("已设置但没在运行的应用也列在列表里",
              any(exe == "old.exe" for exe, _ in d._opts),
              repr([e for e, _ in d._opts]))
        d.cancel()
        check("取消返回 None", d.result is None, repr(d.result))
    finally:
        D.DarkDialog.finish = old_finish
        root.destroy()


def main():
    check("TASK_DEFAULTS 里有 app_exe", "app_exe" in T.TASK_DEFAULTS)
    test_routing()
    test_hold_routing()
    test_hotkey_dispatch()
    test_foreground_strict()
    test_hold_dispatch()
    test_editor_row()
    test_app_picker()
    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("  失败：", FAIL)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
