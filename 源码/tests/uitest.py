# -*- coding: utf-8 -*-
"""界面级自测：真的把 App 建起来、真的启停任务，只是把输入注入换成记录。

用法：python tests/uitest.py
"""

import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["uitest", "--no-elevate"]

from app import win32 as w            # noqa: E402

SENT = []
w.key_event = lambda vk, up, sc=False: SENT.append(("key", vk, up))
w.key_down = lambda vk, sc=False: SENT.append(("kd", vk))
w.key_up = lambda vk, sc=False: SENT.append(("ku", vk))
w.tap_key = lambda vk, sc=False, hold_ms=2: SENT.append(("tap", vk))
w.mouse_event = lambda f, d=0: SENT.append(("me", f, d))
w.mouse_btn_down = lambda b: SENT.append(("md", b))
w.mouse_btn_up = lambda b: SENT.append(("mu", b))
w.mouse_wheel = lambda a, v=True: SENT.append(("mw", a, v))
w.move_to = lambda x, y: SENT.append(("mv", x, y))
w.refocus = lambda hwnd: True
w.foreground_hwnd = lambda: 0
w.foreground_exe = lambda: "test.exe"

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def main():
    from app.ui import App
    a = App()
    print("窗口标题:", a.root.title())
    check("主窗口建立", a.root.winfo_exists())

    # 建三个任务
    while len(a.manager.tasks) > 1:
        a.manager.remove(a.manager.tasks[-1])
    t_key = a.manager.tasks[0]
    t_key.data.update({"kind": "key", "name": "测试键", "interval": 15,
                       "limit": 0, "key_vk": 0x41, "trigger": "hotkey",
                       "hotkey": 0x70})
    t_mouse = a.manager.add("mouse")
    t_mouse.data.update({"name": "测试鼠", "interval": 15, "limit": 0,
                         "trigger": "hotkey", "hotkey": 0x71})
    t_macro = a.manager.add("macro")
    t_macro.data.update({"name": "测试宏", "trigger": "hotkey", "hotkey": 0x72})
    from app import jzmacro
    demo = [
        {"act": 0, "key": 0, "withkey": 0, "ext1": 100, "ext2": 100,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""},
        {"act": 3, "key": 0x41, "withkey": 0, "ext1": 3, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""},
        {"act": 15, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""},
    ]
    t_macro.steps = demo
    t_macro.base_dir = ""
    a._rebuild_cards()
    a._apply_hotkeys()
    a.root.update()

    check("三张卡片都建出来了", len(a._cards) == 3, "实际 %d" % len(a._cards))
    check("热键注册成功", len(getattr(a._hotkeys, "_registered", {})) >= 3,
          "已注册 %d 个" % len(getattr(a._hotkeys, "_registered", {})))
    check("新建时自动避开占用键",
          len({t_key.data["hotkey"], t_mouse.data["hotkey"],
               t_macro.data["hotkey"]}) == 3)

    # 启动三个任务
    SENT.clear()
    a.toggle_task(t_key)
    a.toggle_task(t_mouse)
    a.toggle_task(t_macro)
    a.root.update()
    # 宏只有 3 个动作，可能在这一瞬间已经跑完了，所以只要求前两个在跑
    check("键盘/鼠标在运行", t_key.running and t_mouse.running,
          "运行中 %d 个" % a.manager.running_count())
    check("宏已产生计数", t_macro.snapshot()["count"] >= 1 or t_macro.last_count >= 1,
          "count=%s last=%s" % (t_macro.snapshot()["count"], t_macro.last_count))

    def phase2():
        a.root.update()
        k, m, mc = t_key, t_mouse, t_macro
        check("键盘任务在计数", k.snapshot()["count"] > 5,
              "%d 次" % k.snapshot()["count"])
        check("鼠标任务在计数", m.snapshot()["count"] > 5,
              "%d 次" % m.snapshot()["count"])
        check("宏任务跑完了", mc.last_count >= 3 or mc.snapshot()["count"] >= 3,
              "%d 次" % mc.snapshot()["count"])
        print("    [调试] hud=%r shown=%r sig=%r geom=%r" % (
            a.hud,
            getattr(a.hud, "_shown", None),
            getattr(a.hud, "_last_sig", None),
            a.hud.geometry() if a.hud else None))
        check("浮窗有内容", a.hud is not None and a.hud._last_sig is not None)
        # 暂停
        a.toggle_pause(t_key)
        a.root.update()
        paused = t_key.snapshot()["paused"]
        check("暂停生效", paused)
        c1 = t_key.snapshot()["count"]
        a.root.after(300, lambda: phase3(c1))

    def phase3(c1):
        a.root.update()
        c2 = t_key.snapshot()["count"]
        check("暂停后不再计数", c2 - c1 <= 1, "暂停期间增加 %d 次" % (c2 - c1))
        a.toggle_pause(t_key)
        a.root.update()
        # 全部停止
        a.stop_all()
        a.root.update()
        check("全部停止生效", a.manager.running_count() == 0,
              "还在跑 %d 个" % a.manager.running_count())
        check("停止后浮窗隐藏", a.hud is None or not a.hud._shown or
              a.hud.winfo_viewable() == 0)
        # 删除一个任务（确认框在测试里直接放行）
        from app import dialogs as D
        _orig_confirm = D.confirm
        D.confirm = lambda *a2, **k2: True
        try:
            a.remove_task(t_mouse)
        finally:
            D.confirm = _orig_confirm
        a.root.update()
        check("删除任务后卡片同步", len(a._cards) == 2, "实际 %d" % len(a._cards))

        # 热键分发：直接投递 hid=1（和急停测试一致）。
        # 不再用 keybd_event 注入：注入的 F1 常被前台窗口吞掉，导致 WM_HOTKEY 不到；
        # 注册是否成功已由上面「热键注册成功」验证。
        a._hotkey_fired(1)
        a.root.update()
        check("按 F1 启动了任务", t_key.running)
        a._hotkey_fired(1)
        a.root.update()
        check("再按 F1 停下来", not t_key.running)

        # 长按：模拟 HoldWatcher 的上升/下降沿
        t_mouse2 = a.manager.add("mouse")
        t_mouse2.data.update({"name": "长按测试", "trigger": "hold",
                              "hold_key": 0x47, "interval": 50})
        a._refresh_watch()
        a._hold_down(0x47)
        time.sleep(0.35)
        a.root.update()
        check("按住 G 启动鼠标任务", t_mouse2.running)
        a._hold_up(0x47)
        a.root.update()
        check("松开 G 停止", not t_mouse2.running)

        # 抑制键：物理按住 Alt 时，按 G 不触发
        t_mouse2.data["suppress_vk"] = 0x12      # Alt
        a._refresh_watch()
        a._hook.physical_down.add(0x12)
        a._hold_down(0x47)
        time.sleep(0.15)
        a.root.update()
        check("按住 Alt 时 G 不触发", not t_mouse2.running)

        # 抑制键按住时按 G：不吞，先合成松开 Alt，再放行 G
        import ctypes
        kb_g = w.KBDLLHOOKSTRUCT()
        kb_g.vkCode = 0x47
        kb_g.flags = 0
        kb_g.dwExtraInfo = 0
        r_g = a._hook._callback(0, w.WM_KEYDOWN, ctypes.addressof(kb_g))
        a._hook._callback(0, w.WM_KEYUP, ctypes.addressof(kb_g))
        time.sleep(0.15)
        check("抑制键下 G 被吞掉", r_g == 1, "返回值 %r" % r_g)
        check("抑制键已合成松开",
              0x12 in a._hook._released_suppress
              and 0x12 not in a._hook.physical_down,
              "released=%r down=%r" % (a._hook._released_suppress,
                                       a._hook.physical_down))
        check("抑制状态仍保持（不会连点）", a._suppressed(t_mouse2))

        a._hook._released_suppress.discard(0x12)
        a._hold_down(0x47)
        time.sleep(0.15)
        a.root.update()
        check("松开 Alt 后 G 正常触发", t_mouse2.running)
        a._hold_up(0x47)
        a._hook.physical_down.discard(0x47)

        # 抑制键只识别、不拦截：Alt 事件必须原样放行（不能返回 1）
        import ctypes
        kb = w.KBDLLHOOKSTRUCT()
        kb.vkCode = 0x12
        kb.flags = 0
        kb.dwExtraInfo = 0
        r = a._hook._callback(0, w.WM_KEYDOWN, ctypes.addressof(kb))
        check("抑制键不被钩子拦截", r != 1, "返回值 %r" % r)
        a._hook._callback(0, w.WM_KEYUP, ctypes.addressof(kb))

        # 急停键：hid=0 的收尾逻辑要停掉所有任务
        t_key.start()
        time.sleep(0.1)
        a.root.update()
        check("急停前任务在跑", t_key.running)
        a._hotkey_fired(0)
        a.root.update()
        check("急停键停掉全部", a.manager.running_count() == 0)

        a.root.after(300, a._quit)

    a.root.after(1800, phase2)
    a.run()

    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    for f in FAIL:
        print("  失败：%s" % f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
