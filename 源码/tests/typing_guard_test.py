# -*- coding: utf-8 -*-
"""「不影响打字」（打字保护）回归测试（v2.3.19 起：每个任务独立）。

覆盖：
1. 输入法状态检测：IMM 原生 open+中文模式为主、可见组字窗兜底；没有任何全局开关
2. 按住任务：
   - 输入法处于中文输入（哪怕候选窗还没弹）→ 本任务不启动 / 运行中自动停
   - 同开多个按住任务，一个关保护照常连发、另一个开保护让路（互相独立）
   - 改单个任务的开关，已在跑的 worker 立刻按新值判断
   - 热键切换任务不被 worker 停；宏不走这里
3. 鼠标按住同理
4. App 分发：按住入口 / 热键入口（按下时和主线程处理时都算）各看本任务开关
5. 设置页面：每任务一行「不影响打字」，默认开、可单独切换；底部无全局 chip

不发真实键鼠（注入全桩掉），用桩模拟输入法状态。真实 IME 探针见「怎么验证」。

用法：python tests/typing_guard_test.py
"""

import os
import queue
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["typing_guard_test", "--no-elevate"]

from app import config as C             # noqa: E402
from app import tasks as T              # noqa: E402
from app import win32 as w              # noqa: E402
from app import ui as U                 # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


class Env:
    """临时把 w.ime_typing_active 换成可控输入法状态，离开还原。"""

    def __init__(self, active=False):
        self.state = {"active": active}

    def __enter__(self):
        self.old = w.ime_typing_active
        w.ime_typing_active = lambda *a, **k: bool(self.state["active"])
        return self

    def __exit__(self, *exc):
        w.ime_typing_active = self.old


def mk(name, **kw):
    d = {"id": "", "kind": "key", "name": name, "trigger": "hotkey", "hotkey": 0x70}
    d.update(kw)
    return d


def wait_until(fn, timeout=1.5):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if fn():
            return True
        time.sleep(0.001)
    return bool(fn())


def test_defaults_and_detect():
    print("\n== 1. 默认值、每任务独立与输入法状态判定 ==")
    check("没有任何全局 typing_guard 设置", "typing_guard" not in C.GLOBAL_DEFAULTS,
          repr(sorted(C.GLOBAL_DEFAULTS)))
    check("任务默认开启不影响打字", T.TASK_DEFAULTS.get("typing_guard") is True)
    old = object.__new__(C.Config)
    old.global_ = {}
    check("旧配置里的全局字段读不到了", old["typing_guard"] is None)
    check("已没有全局开关函数/标记",
          not hasattr(w, "set_typing_guard") and not hasattr(w, "_TYPING_GUARD")
          and not hasattr(U.App, "_toggle_typing_guard"))
    check("检测类仍含搜狗组字窗 SoPY_Comp", "SoPY_Comp" in w.TYPING_GUARD_CLASSES)
    check("状态条 SoPY_Status 不算组字窗", "SoPY_Status" not in w.TYPING_GUARD_CLASSES)
    check("真实可见的顶层窗口能被认出来（桌面 Progman/任务栏）",
          w.ime_composing(("Progman", "Shell_TrayWnd", "__LDQ_NO_SUCH__")) is True)
    check("不存在的窗口类 → False",
          w.ime_composing(("__LDQ_NO_SUCH_CLASS__",)) is False)

    # ---- ime_native_active：读不到焦点 IME 窗 / 打开位 / 中文模式位 ----
    old_focus = w._ime_window_for_focus
    old_ctl = w._ime_control
    calls = []

    def run_native(open_val, mode_val, hime=0x1234):
        calls.clear()

        def fake_focus(hwnd=None):
            calls.append(("focus", hwnd))
            return hime

        def fake_ctl(h, code):
            calls.append(("ctl", h, code))
            return {w.IMC_GETOPENSTATUS: open_val, w.IMC_GETCONVERSIONMODE: mode_val}[code]

        w._ime_window_for_focus = fake_focus
        w._ime_control = fake_ctl
        try:
            return w.ime_native_active()
        finally:
            w._ime_window_for_focus = old_focus
            w._ime_control = old_ctl

    check("焦点 IME：open=1 且中文模式(0x401) → 正在用输入法", run_native(1, 0x401) is True)
    check("焦点 IME：open=1 且 NATIVE 位(0x1) → True", run_native(1, 0x1) is True)
    check("英文/直输：open=0（NATIVE 位还在也不算）→ False", run_native(0, 0x401) is False)
    check("open=1 但处于英文模式(无 NATIVE 位) → False", run_native(1, 0x0) is False)
    check("open=1 但读不到转换模式 → 保守让路 True", run_native(1, None) is True)
    check("找不到焦点 IME 窗 → False 且不盲发消息", run_native(1, 0x401, hime=0) is False
          and not any(c[0] == "ctl" for c in calls), repr(calls))
    calls.clear()
    # 取证消息顺序：先问 OPENSTATUS，再问 CONVERSIONMODE
    got = run_native(1, 0x401)
    check("判定读取 焦点IME窗 的 OPENSTATUS + CONVERSIONMODE",
          got is True and ("ctl", 0x1234, w.IMC_GETOPENSTATUS) in calls
          and ("ctl", 0x1234, w.IMC_GETCONVERSIONMODE) in calls, repr(calls))

    # ---- ime_typing_active：原生状态为主，可见组字窗兜底 ----
    old_native, old_comp = w.ime_native_active, w.ime_composing
    try:
        def set_state(native, comp):
            w.ime_native_active = lambda hwnd=None: native
            w.ime_composing = lambda classes=None: comp

        set_state(True, False)
        check("候选窗还没弹，但焦点输入法已是中文 → 已算正在打字",
              w.ime_typing_active() is True)
        set_state(False, True)
        check("原生状态读不到/关闭，但组字窗可见 → 兜底算正在打字",
              w.ime_typing_active() is True)
        set_state(True, True)
        check("两者都命中 → 正在打字", w.ime_typing_active() is True)
        set_state(False, False)
        check("输入法英文/未启用且无候选窗 → 不该出现，正常放行",
              w.ime_typing_active() is False)
        check("直接指定 classes 时只查窗（不掺宿主当前输入法状态）",
              w.ime_typing_active(("__LDQ_NO_SUCH_CLASS__",)) is False)
    finally:
        w.ime_native_active, w.ime_composing = old_native, old_comp


def test_worker_guard():
    print("\n== 2. 按住任务：每任务独立让路 / 自动停 / 即时生效 ==")
    old_press = w.press_vk
    ev = []
    w.press_vk = lambda vk, up, sc=False: ev.append((vk, up))
    try:
        with Env(active=True) as env:
            logs = []
            base = T.TASK_DEFAULTS.copy()
            base.update({"kind": "key", "name": "跳跃", "trigger": "hold",
                         "key_vk": 0x20, "interval": 5, "press_ms": 1,
                         "limit": 5, "typing_guard": True})
            wk = T.ClickerWorker(dict(base), log=logs.append)
            wk.start(); wk.join(2.0)
            check("输入法正在打字：按住任务从不启动（不发键、不计数）",
                  not wk.is_alive() and wk.count == 0 and len(ev) == 0,
                  "count=%d ev=%d" % (wk.count, len(ev)))
            check("标记为被打字保护停下", wk.stopped_by_typing is True)
            check("日志写明是打字保护让路",
                  any("打字保护" in m and "正在打字" in m and "跳跃" in m for m in logs),
                  repr(logs))

            # 同一个 manager/同时刻：一个开保护让路，另一个关保护的照常跑
            ev.clear()
            d_on = dict(base); d_on.update({"name": "开保护", "typing_guard": True})
            d_off = dict(base); d_off.update({"name": "关保护", "typing_guard": False})
            wk_on, wk_off = T.ClickerWorker(d_on), T.ClickerWorker(d_off)
            wk_on.start(); wk_off.start()
            wk_on.join(2.0); wk_off.join(2.0)
            check("同时跑两个按住任务：开保护的 0 下并让路",
                  wk_on.count == 0 and wk_on.stopped_by_typing is True,
                  "count=%d" % wk_on.count)
            check("另一个关了保护的任务独立照常连发（5 次 / 10 个键事件）",
                  wk_off.count == 5 and len(ev) == 10 and wk_off.stopped_by_typing is False,
                  "count=%d ev=%d" % (wk_off.count, len(ev)))

            # 热键切换任务：不受输入法打字影响
            ev.clear()
            dh = dict(base); dh.update({"trigger": "hotkey", "name": "联机"})
            wk4 = T.ClickerWorker(dh)
            wk4.start(); wk4.join(2.0)
            check("热键切换任务不会被输入法打字打断",
                  not wk4.is_alive() and wk4.count == 5
                  and wk4.stopped_by_typing is False,
                  "count=%d stop=%s" % (wk4.count, wk4.stopped_by_typing))

            # 运行中才进入输入法中文模式 → 下一拍前自动停，之后不再发
            ev.clear()
            env.state["active"] = False
            dm = dict(base); dm.update({"name": "运行中转英文", "limit": 0,
                                        "interval": 10, "press_ms": 1})
            logs2 = []
            wk5 = T.ClickerWorker(dm, log=logs2.append)
            wk5.start()
            check("输入法处于英文/未启用时正常在点",
                  wait_until(lambda: wk5.count >= 3, 1.0), "count=%d" % wk5.count)
            env.state["active"] = True
            stopped = wait_until(lambda: not wk5.is_alive(), 1.0)
            c_now, n_ev = wk5.count, len(ev)
            time.sleep(0.06)
            check("输入法一进入中文（哪怕候选窗未出），运行中的按住任务自动停",
                  stopped and wk5.stopped_by_typing is True, "count=%d" % c_now)
            check("停下后不再多发一下",
                  wk5.count == c_now and len(ev) == n_ev,
                  "count %d→%d ev %d→%d" % (c_now, wk5.count, n_ev, len(ev)))
            env.state["active"] = False
            time.sleep(0.06)
            check("切回英文后不会自己复活（要重新按键）", wk5.count == c_now)
            check("运行中让路也写日志",
                  any("打字保护" in m and "正在打字" in m for m in logs2), repr(logs2))

            # 单个任务的设置改动能即时作用于已经在跑的 worker
            ev.clear()
            env.state["active"] = True
            dtt = dict(base); dtt.update({"name": "运行中改单任务开关", "limit": 0,
                                           "interval": 8, "typing_guard": False})
            task = T.Task(dtt)
            task.start()
            check("关保护的任务在中文输入模式下也能正常跑",
                  wait_until(lambda: task.worker.count >= 3, 1.0),
                  "count=%d" % task.worker.count)
            task.set_typing_guard(True)
            wk_t = task.worker
            stopped = wait_until(lambda: not wk_t.is_alive(), 1.0)
            c_now, n_ev = wk_t.count, len(ev)
            time.sleep(0.05)
            check("把本任务改成「不影响打字=开」→ 已在跑的立刻停下且不再发",
                  task.data["typing_guard"] is True and wk_t.d["typing_guard"] is True
                  and stopped and wk_t.stopped_by_typing is True
                  and wk_t.count == c_now and len(ev) == n_ev,
                  "stopped=%s count=%d→%d ev=%d→%d" % (
                      stopped, c_now, wk_t.count, n_ev, len(ev)))
            task.set_typing_guard(False)
            check("关掉只改本任务数据，不会让已停的 worker 复活",
                  task.data["typing_guard"] is False and wk_t.d["typing_guard"] is False
                  and wk_t.count == c_now and not wk_t.is_alive())
    finally:
        w.press_vk = old_press


def test_mouse_hold_guard():
    print("\n== 3. 按住触发的鼠标连点同样按本任务开关让路 ==")
    old_dn, old_up = w.mouse_btn_down, w.mouse_btn_up
    ev = []
    w.mouse_btn_down = lambda b: ev.append(("dn", b))
    w.mouse_btn_up = lambda b: ev.append(("up", b))
    try:
        with Env(active=True):
            base = T.TASK_DEFAULTS.copy()
            base.update({"kind": "mouse", "name": "按住鼠标", "trigger": "hold",
                         "button": "left", "interval": 5, "press_ms": 1,
                         "limit": 3, "typing_guard": True})
            wk = T.ClickerWorker(dict(base))
            wk.start(); wk.join(2.0)
            check("输入法打字中按住鼠标任务不点也不按",
                  not wk.is_alive() and wk.count == 0 and not ev,
                  "count=%d ev=%r" % (wk.count, ev))
            check("鼠标按住任务也标 stopped_by_typing", wk.stopped_by_typing is True)

            ev.clear()
            d2 = dict(base); d2.update({"typing_guard": False, "name": "按住鼠标(关保护)"})
            wk2 = T.ClickerWorker(d2)
            wk2.start(); wk2.join(2.0)
            check("单独关掉该鼠标任务的保护 → 照常按下/松开 3 次",
                  not wk2.is_alive() and wk2.count == 3 and len(ev) == 6,
                  "count=%d ev=%r" % (wk2.count, ev))
    finally:
        w.mouse_btn_down, w.mouse_btn_up = old_dn, old_up


class FakeDispatchApp:
    def __init__(self, manager):
        self.manager = manager
        self.cfg = {"stop_hotkey": 0, "stop_mods": 0, "pause_hotkey": 0,
                    "pause_mods": 0, "kill_hotkey": 0, "kill_mods": 0,
                    "refocus": False}
        self._picking = False
        self._mouse_hotkeys = {}
        self._paused = False
        self._prev_hwnd = 0
        self._held_tasks = {}
        self.root = None
        self.toggled = []
        self._ui_queue = queue.Queue()

    def _suppressed(self, task):
        return False

    def _ui_post(self, fn):
        fn()

    def toggle_task(self, task):
        self.toggled.append(task)

    def _hotkey_fired(self, hid, fg=None, hwnd=None, typing=None):
        return U.App._hotkey_fired(self, hid, fg, hwnd, typing)


def test_app_dispatch():
    print("\n== 4. App 分发入口：按住 / 热键各看本任务开关 ==")
    old_fg, old_mods = w.foreground_exe, w.mod_state
    try:
        w.foreground_exe = lambda: "YuanShen.exe"
        w.mod_state = lambda: 0
        with Env(active=True) as env:
            # ---- 按住：两个任务同键同应用，一个关保护 ----
            m = T.TaskManager([
                mk("跳跃", kind="key", trigger="hold", hold_key=0x20,
                   app_exe="YuanShen.exe", typing_guard=True),
                mk("备注关", kind="key", trigger="hold", hold_key=0x20,
                   app_exe="YuanShen.exe", typing_guard=False, key_vk=0x56),
            ])
            started, stopped = [], []
            for t in m.tasks:
                t.start = lambda _t=t: (started.append(_t) or True)
                t.stop = lambda _t=t: stopped.append(_t)
            app = FakeDispatchApp(m)
            U.App._hold_down(app, 0x20)
            check("输入法打字中：仅「不影响打字=关」的按住任务启动",
                  started == [m.tasks[1]], repr([t.name for t in started]))
            U.App._hold_up(app, 0x20)
            check("松开只停启动过的那个", stopped == [m.tasks[1]],
                  repr([t.name for t in stopped]))

            started.clear(); stopped.clear()
            m.tasks[1].data["typing_guard"] = True
            U.App._hold_down(app, 0x20)
            check("两个任务都开保护时都不启动", started == [], repr(started))
            U.App._hold_up(app, 0x20)
            check("被挡下的一次不会在松开时误停别的任务", stopped == [], repr(stopped))
            check("挡下后清了按住记录", app._held_tasks == {})

            env.state["active"] = False
            U.App._hold_down(app, 0x20)
            check("输入法不该出现（英文/未启用）→ 按住任务正常启动",
                  started == [m.tasks[0], m.tasks[1]],
                  repr([t.name for t in started]))
            U.App._hold_up(app, 0x20)
            started.clear(); stopped.clear()

            # ---- 热键切换：开关在每个任务自己身上 ----
            env.state["active"] = True
            for label, tg, blocked in (("开", True, True), ("关", False, False)):
                mm = T.TaskManager([mk("联机-" + label, hotkey=0x69,
                                       trigger="hotkey", app_exe="YuanShen.exe",
                                       typing_guard=tg)])
                app2 = FakeDispatchApp(mm)
                hid = list(mm.hotkey_map().keys())[0]
                U.App._hotkey_fired(app2, hid, "YuanShen.exe")
                check("输入法打字中按热键：不影响打字=%s → %s" % (
                    label, "忽略" if blocked else "照常切换"),
                    (app2.toggled == []) if blocked else (app2.toggled == [mm.tasks[0]]),
                    repr([t.name for t in app2.toggled]))

            mm = T.TaskManager([mk("宏", kind="macro", hotkey=0x72,
                                   app_exe="YuanShen.exe", typing_guard=True)])
            appm = FakeDispatchApp(mm)
            hid = list(mm.hotkey_map().keys())[0]
            U.App._hotkey_fired(appm, hid, "YuanShen.exe")
            check("输入法打字中宏热键不被打字保护拦", appm.toggled == [mm.tasks[0]])

            # 按下那一刻（热键线程）与处理那一刻（主线程）任一在打字都忽略
            mm = T.TaskManager([mk("联机", hotkey=0x69, trigger="hotkey",
                                   app_exe="YuanShen.exe", typing_guard=True)])
            app3 = FakeDispatchApp(mm)
            hid = list(mm.hotkey_map().keys())[0]
            env.state["active"] = False
            U.App._hotkey_fired(app3, hid, "YuanShen.exe", typing=True)
            check("按下时输入法正接管（即使此刻已切英文）→ 热键被忽略",
                  app3.toggled == [], repr(app3.toggled))
            env.state["active"] = True
            U.App._hotkey_fired(app3, hid, "YuanShen.exe", typing=False)
            check("按下时没接管、处理时已进入中文 → 也忽略",
                  app3.toggled == [], repr(app3.toggled))
            env.state["active"] = False
            U.App._hotkey_fired(app3, hid, "YuanShen.exe", typing=False)
            check("按下和处理时都没在打字 → 热键照常",
                  app3.toggled == [mm.tasks[0]])

            # _on_hotkey 热键线程抓的是当下输入法状态，不是 120ms 后主线程再读
            app3.toggled.clear()
            env.state["active"] = True
            U.App._on_hotkey(app3, hid)
            env.state["active"] = False      # 投递之后、主线程处理之前切英文
            check("热键回调已把按下时的打字状态入队", app3._ui_queue.qsize() == 1)
            app3._ui_queue.get_nowait()()
            check("按下时中文输入 → 即使处理时英文也不切换热键任务",
                  app3.toggled == [], repr(app3.toggled))
    finally:
        w.foreground_exe, w.mod_state = old_fg, old_mods


def test_ui_per_task():
    print("\n== 5. 设置页面：每个连点独立「不影响打字」 ==")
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

    def texts(wd):
        out = []
        for ch in wd.winfo_children():
            try:
                if isinstance(ch, tk.Label):
                    out.append(ch.cget("text"))
            except Exception:
                pass
            out.extend(texts(ch))
        return out

    t = T.Task({"id": "tguard", "kind": "key", "name": "跳跃",
                "trigger": "hold", "hold_key": 0x20})
    t_other = T.Task({"id": "tother", "kind": "key", "name": "另一个连点",
                      "trigger": "hold", "hold_key": 0x46})
    ed = U.TaskEditor(fa, t)
    try:
        root.update()
        ts = texts(ed.win)
        check("任务设置里有「不影响打字」项", "不影响打字" in ts, repr(ts[-14:]))
        check("该项默认值为开（新任务 data 默认 True）",
              t.data["typing_guard"] is True and "开" in ts)
        ed._set_typing_guard(1)       # 选「关」（_seg 0=开、1=关）
        root.update()
        check("切到关 → 只改这个任务 typing_guard=False",
              t.data["typing_guard"] is False, repr(t.data.get("typing_guard")))
        check("另一个连点任务不受影响，仍默认开",
              t_other.data["typing_guard"] is True)
        check("状态栏说明关的是这个任务",
              "不影响打字：关" in fa.status.cget("text")
              and "跳跃" in fa.status.cget("text"), repr(fa.status.cget("text")))
        ed._set_typing_guard(0)       # 选「开」
        check("切回开 → typing_guard=True", t.data["typing_guard"] is True)
        check("底部已无全局打字保护按钮", not hasattr(fa, "typing_btn"))
    finally:
        try:
            ed._close()
        except Exception:
            pass
        root.destroy()


def main():
    test_defaults_and_detect()
    test_worker_guard()
    test_mouse_hold_guard()
    test_app_dispatch()
    test_ui_per_task()
    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  失败：", f)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
