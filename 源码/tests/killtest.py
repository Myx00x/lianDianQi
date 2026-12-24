# -*- coding: utf-8 -*-
"""金舟救急键（侧键5 强杀并重启）自测。

注意：绝不真杀金舟进程，全部用 mock 替换强杀/重启函数。

用法：python tests/killtest.py
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["killtest", "--no-elevate"]

from app import win32 as w            # noqa: E402
import app.jzwatch as JW              # noqa: E402
import app.ui as UIMOD                # noqa: E402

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
CALLS = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def pump(root, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        try:
            root._drain_ui()
        except Exception:
            pass
        time.sleep(0.01)


class FakeGuard:
    def kill_and_restart(self):
        CALLS.append(("guard",))
        return [111, 222], 333


def fake_module_kill(hint="", log=None):
    CALLS.append(("module", hint))
    return [444], 555


def main():
    a = UIMOD.App()
    a.root.withdraw()

    # mock 掉真正的强杀，测试期间绝不碰金舟进程
    JW.kill_and_restart = fake_module_kill

    check("救急键 id 不和急停/暂停/任务冲突",
          UIMOD.KILL_HID not in (0, 1, UIMOD.PAUSE_HID),
          "KILL_HID=%d" % UIMOD.KILL_HID)

    check("默认救急键是侧键5",
          int(a.cfg["kill_hotkey"]) == 0x06 and int(a.cfg["kill_mods"]) == 0,
          "%02X" % a.cfg["kill_hotkey"])
    check("侧键5在程序里是 VK_XBUTTON2 且属于鼠标键",
          0x06 in w.X_BUTTON_VKS and w.VK_XBUTTON2 == 0x06)
    check("底部有救急 chip", hasattr(a, "kill_hot_btn"))
    check("默认 chip 显示侧键5", "05" in a.kill_hot_btn.cget("text").replace("0x", "") or
          "侧键" in a.kill_hot_btn.cget("text") or
          "5" in a.kill_hot_btn.cget("text"),
          a.kill_hot_btn.cget("text"))

    # 钩子监视集合里要有侧键5
    watch = a._hook.watch
    check("侧键5已在钩子监视集合中", 0x06 in watch, "watch=%s" % sorted(watch))

    # 有守护时：走守护的 kill_and_restart（它内部会清 _proc 避免重复重启）
    CALLS.clear()
    a.jz_guard = FakeGuard()
    a._kill_jz_and_restart()
    check("有守护时走守护的强杀重启", CALLS[-1] == ("guard",), str(CALLS))

    # 没守护时：走模块级 kill_and_restart（同样用现有 launch）
    CALLS.clear()
    a.jz_guard = None
    a._kill_jz_and_restart()
    check("无守护时走模块级强杀重启", CALLS and CALLS[-1][0] == "module", str(CALLS))

    # 热键分发（键盘键也能当救急键）
    CALLS.clear()
    a._hotkey_fired(UIMOD.KILL_HID)
    check("KILL_HID 热键触发救急", CALLS and CALLS[-1][0] == "module", str(CALLS))

    # 侧键5走 HoldWatcher → _hold_down → _ui_post
    CALLS.clear()
    a._hold_down(0x06)
    pump(a.root, 0.3)
    check("按下侧键5触发强杀重启", CALLS and CALLS[-1][0] == "module", str(CALLS))

    # 别的侧键不该触发
    CALLS.clear()
    a._hold_down(0x05)
    pump(a.root, 0.2)
    check("侧键4不触发救急", not CALLS, str(CALLS))

    # 强杀失败不能抛异常到界面线程
    def boom(hint="", log=None):
        raise RuntimeError("模拟失败")
    JW.kill_and_restart = boom
    a.jz_guard = None
    try:
        a._kill_jz_and_restart()
        check("强杀出错不抛到界面线程", True)
    except Exception as e:
        check("强杀出错不抛到界面线程", False, repr(e))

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
