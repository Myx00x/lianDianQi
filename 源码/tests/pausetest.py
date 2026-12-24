# -*- coding: utf-8 -*-
"""全局暂停功能自测。

用法：python tests/pausetest.py

验证：暂停键热键分发、停掉所有任务、锁定所有启动入口、
      恢复后能重新启动、toast 1 秒消失且不抢焦点。
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["pausetest", "--no-elevate"]

from app import win32 as w            # noqa: E402

SENT = []
w.key_event = lambda vk, up, sc=False: SENT.append(("key", vk, up))
w.key_down = lambda vk, sc=False: SENT.append(("kd", vk))
w.key_up = lambda vk, sc=False: SENT.append(("ku", vk))
w.tap_key = lambda vk, sc=False, hold_ms=2: SENT.append(("tap", vk))
w.mouse_event = lambda f, d=0: SENT.append(("me", f, d))
w.mouse_btn_down = lambda b: SENT.append(("md", b))
w.mouse_btn_up = lambda b: SENT.append(("mu", b))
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


def pump(root, seconds):
    """让 Tk 事件循环跑一会儿，响应式地等待。"""
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.01)


def main():
    from app.ui import App, PAUSE_HID
    from app import toast as TST

    a = App()
    a.root.withdraw()                  # 测试时别把窗口弹到用户面前
    check("主窗口建立", a.root.winfo_exists())
    check("暂停热键 id 不和急停/任务冲突", PAUSE_HID not in (0, 1))

    # 默认配置
    check("默认暂停键是 Ctrl+F11",
          int(a.cfg["pause_hotkey"]) == 0x7A and int(a.cfg["pause_mods"]) == 2,
          "%02X / %d" % (a.cfg["pause_hotkey"], a.cfg["pause_mods"]))

    # 热键表里应有暂停键，且 id 为 999
    hot = a._hotkeys._registered if a._hotkeys else {}
    check("暂停键已注册到热键表", PAUSE_HID in hot,
          "已注册 %s" % {k: v for k, v in hot.items() if k == PAUSE_HID})

    # 造一个键任务和一个宏任务
    while len(a.manager.tasks) > 1:
        a.manager.remove(a.manager.tasks[-1])
    t_key = a.manager.tasks[0]
    t_key.data.update({"kind": "key", "name": "测试键", "interval": 15,
                       "limit": 0, "key_vk": 0x41, "trigger": "hotkey",
                       "hotkey": 0x70})
    a._apply_hotkeys()

    from app import jzmacro
    t_macro = a.manager.add("macro")
    t_macro.data.update({"name": "测试宏", "trigger": "hotkey", "hotkey": 0x72})
    # 复用 uitest 里能跑通的 3 动作宏，第二步加长等待保证检查时还在跑
    demo = [
        {"act": 0, "key": 0, "withkey": 0, "ext1": 100, "ext2": 100,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""},
        {"act": 3, "key": 0x41, "withkey": 0, "ext1": 3, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 5000, "notes": ""},
        {"act": 15, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""},
    ]
    t_macro.steps = demo
    t_macro.base_dir = ""          # 现有 uitest 也要显式设，默认 None 会让宏起不来
    a._apply_hotkeys()
    pump(a.root, 0.2)

    # 先让两个任务都跑起来
    a.toggle_task(t_key)
    a.toggle_task(t_macro)
    pump(a.root, 0.1)
    check("暂停前两个任务都在跑",
          t_key.running and t_macro.running,
          "key=%s macro=%s" % (t_key.running, t_macro.running))

    # 按暂停键（走热键分发路径）
    a._hotkey_fired(PAUSE_HID)
    pump(a.root, 0.1)
    check("按暂停键后进入暂停态", a._paused)
    check("暂停后所有任务都停了",
          not t_key.running and not t_macro.running,
          "key=%s macro=%s" % (t_key.running, t_macro.running))
    check("暂停后按钮文字变了", "暂停中" in a.pause_hot_btn.cget("text"),
          a.pause_hot_btn.cget("text"))

    # 暂停期间：热键启动宏无效
    macro_hid = 1
    for hid, pair in a.manager.hotkey_map().items():
        if pair[0] == 0x72:
            macro_hid = hid
    a._hotkey_fired(macro_hid)
    pump(a.root, 0.1)
    check("暂停期间按宏热键不启动", not t_macro.running)

    # 暂停期间：点开始按钮也无效
    a.toggle_task(t_key)
    pump(a.root, 0.1)
    check("暂停期间点开始也不启动", not t_key.running)

    # toast：不抢焦点、1 秒后消失
    top_before = set(a.root.winfo_children())
    a._show_toast("暂停开始")
    top_after = set(a.root.winfo_children())
    new = list(top_after - top_before)
    check("弹出提示窗口", len(new) == 1, "新增 %d 个窗口" % len(new))
    if new:
        t = new[0]
        check("提示窗口是 Toplevel", isinstance(t, TST.Toast))
        with open(os.path.join(ROOT, "app", "toast.py"), encoding="utf-8") as f:
            toast_src = f.read()
        check("提示窗口不调 focus/grab（不会切走游戏）",
              ".focus_force(" not in toast_src and ".grab_set(" not in toast_src)
        pump(a.root, 1.3)
        check("提示 1 秒后消失", not t.winfo_exists())

    # 再按一次恢复
    a._hotkey_fired(PAUSE_HID)
    pump(a.root, 0.1)
    check("再按一次恢复", not a._paused)
    a.toggle_task(t_key)
    pump(a.root, 0.1)
    check("恢复后可以重新启动", t_key.running)

    a.stop_all()
    a._quit()

    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  失败：", f)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
