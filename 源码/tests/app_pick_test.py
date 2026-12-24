# -*- coding: utf-8 -*-
"""「选应用」快捷键（特化应用弹窗里按一下取当前前台窗口）回归测试。

覆盖：
1. AppPickerDialog 打开时挂快捷键、关窗（选中/取消/异常）一定释放
2. 快捷键选前台窗口：别的应用 → 选中它的 exe
3. 前台是连点器自己 / 没有前台窗口 / 读不到 exe → 不选中、弹窗不关、给提示
4. 注册失败（被占用）→ 弹窗里说明，仍可从列表选
5. HotkeyManager 真注册 VK_DOWN（↓）：按下回调、注销后不再回调、wait=True 等得到
6. 配置默认值 app_pick_hotkey=↓ / app_pick_mods=0

不真弹模态窗（把 DarkDialog.finish 桩成 no-op）；HotkeyManager 那节用真实
RegisterHotKey + 注入 ↓，跑完会注销，不影响正常按键。

用法：python tests/app_pick_test.py
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["app_pick_test", "--no-elevate"]

from app import config as C           # noqa: E402
from app import dialogs as D           # noqa: E402
from app import win32 as w             # noqa: E402
from app import ui as U                # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def label_texts(widget):
    import tkinter as tk
    out = []
    for ch in widget.winfo_children():
        try:
            if isinstance(ch, tk.Label):
                out.append(ch.cget("text"))
        except Exception:
            pass
        out.extend(label_texts(ch))
    return out


class FakeFG:
    """前台窗口三件套的桩：foreground_hwnd / window_pid / exe_of_hwnd。"""

    def __init__(self):
        self.hwnd = 0
        self.pid = 0
        self.exe = ""
        self.calls = 0

    def install(self):
        self._old = (w.foreground_hwnd, w.window_pid, w.exe_of_hwnd)

        def fg_hwnd():
            self.calls += 1
            return self.hwnd

        w.foreground_hwnd = fg_hwnd
        w.window_pid = lambda h: self.pid if h == self.hwnd else 0
        w.exe_of_hwnd = lambda h: self.exe if h == self.hwnd else ""

    def uninstall(self):
        w.foreground_hwnd, w.window_pid, w.exe_of_hwnd = self._old


class Arm:
    def __init__(self, ret=True, boom=False):
        self.ret = ret
        self.boom = boom
        self.calls = 0
        self.handler = None

    def __call__(self, handler):
        self.calls += 1
        self.handler = handler
        if self.boom:
            raise RuntimeError("boom")
        return self.ret


def test_config():
    print("\n== 1. 配置默认值 ==")
    check("默认选应用快捷键是 ↓（VK_DOWN=0x28）",
          C.GLOBAL_DEFAULTS.get("app_pick_hotkey") == 0x28,
          repr(C.GLOBAL_DEFAULTS.get("app_pick_hotkey")))
    check("默认不加修饰键", C.GLOBAL_DEFAULTS.get("app_pick_mods") == 0)
    c = object.__new__(C.Config)
    c.global_ = {}
    check("旧配置没有这个键时读出来也是默认 ↓", c["app_pick_hotkey"] == 0x28)


def test_dialog_hotkey_pick():
    print("\n== 2. 弹窗里按快捷键选当前前台窗口 ==")
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root._ldq_scale = 1.0
    old_finish = D.DarkDialog.finish
    D.DarkDialog.finish = lambda self: None
    fg = FakeFG()
    fg.install()
    try:
        rel = []
        arm = Arm(True)
        d = D.AppPickerDialog(root, [("chrome.exe", "Chrome 主页")], "",
                              pick_key="↓", pick_arm=arm,
                              pick_release=lambda: rel.append("rel"))
        ts = label_texts(d.top)
        check("打开时就把快捷键挂上了", arm.calls == 1 and callable(arm.handler))
        check("说明文字里有 ↓ 怎么用",
              any("↓" in t and "前台" in t for t in ts), repr(ts[:4]))
        check("一打开还没选中任何东西", d.result is None)

        # 前台是连点器自己
        fg.hwnd, fg.pid, fg.exe = 0x1111, os.getpid(), "python.exe"
        ok = arm.handler()
        check("前台是连点器自己 → 不选中", ok is False and d.result is None)
        check("此时弹窗不关", bool(d.top.winfo_exists()))
        check("提示先切到目标应用", "连点器自己" in d.hint.cget("text"),
              repr(d.hint.cget("text")))
        check("没选中就不释放快捷键（还能再按）", rel == [])

        # 没有前台窗口
        fg.hwnd, fg.pid, fg.exe = 0, 0, ""
        ok = arm.handler()
        check("没有前台窗口 → 不选中、弹窗不关", ok is False and d.result is None
              and bool(d.top.winfo_exists()))
        check("提示没找到前台窗口", "没找到前台窗口" in d.hint.cget("text"))

        # 读不到程序名
        fg.hwnd, fg.pid, fg.exe = 0x2222, 4242, ""
        ok = arm.handler()
        check("读不到 exe → 不选中、弹窗不关", ok is False and d.result is None
              and bool(d.top.winfo_exists()))
        check("提示读不到程序名", "读不到" in d.hint.cget("text"))

        # 切到真正的目标应用
        fg.hwnd, fg.pid, fg.exe = 0x3333, 4242, "notepad.exe"
        ok = arm.handler()
        check("切到目标应用后按 ↘ 选中它", ok is True and d.result == "notepad.exe",
              repr(d.result))
        check("选完就释放快捷键", rel == ["rel"], repr(rel))
        root.update()
        check("<Destroy> 不会再释放一次", rel == ["rel"], repr(rel))
        try:
            alive = bool(d.top.winfo_exists())
        except Exception:
            alive = False
        check("选完弹窗关闭", not alive)
        n = len(rel)
        check("关窗后再来一下不会重复选中", d.pick_foreground() is False
              and d.result == "notepad.exe" and len(rel) == n)

        # 通过传进来的 hwnd 选择（热键线程按下那一刻抓的窗口）
        rel2 = []
        arm2 = Arm(True)
        d2 = D.AppPickerDialog(root, [], "", pick_key="↓", pick_arm=arm2,
                               pick_release=lambda: rel2.append(1))
        fg.hwnd, fg.pid, fg.exe = 0x4444, 4242, "Code.exe"
        fg.calls = 0
        ok = arm2.handler(0x4444)
        check("用按下时抓到的 hwnd 选中 Code.exe", ok is True and d2.result == "Code.exe",
              repr(d2.result))
        check("传了 hwnd 就不再问一次当前前台", fg.calls == 0, "calls=%d" % fg.calls)
        check("释放是一次性的", rel2 == [1], repr(rel2))

        # 列表点选也会释放
        rel3 = []
        arm3 = Arm(True)
        d3 = D.AppPickerDialog(root, [("chrome.exe", "Chrome")], "", pick_key="↓",
                               pick_arm=arm3, pick_release=lambda: rel3.append(1))
        d3._lb.selection_clear(0, "end")
        d3._lb.selection_set(0)
        d3._take()
        check("从列表选默认项：结果空串 + 释放快捷键",
              d3.result == "" and rel3 == [1], repr((d3.result, rel3)))

        # 取消也会释放
        rel4 = []
        arm4 = Arm(True)
        d4 = D.AppPickerDialog(root, [], "", pick_key="↓", pick_arm=arm4,
                               pick_release=lambda: rel4.append(1))
        d4.cancel()
        root.update()
        check("取消：结果 None + 释放只一次",
              d4.result is None and rel4 == [1], repr(rel4))

        # 没配选应用快捷键：不挂监听
        arm5 = Arm(True)
        d5 = D.AppPickerDialog(root, [], "", pick_key="", pick_arm=arm5)
        check("没配快捷键时不挂监听", arm5.calls == 0)
        d5.cancel()

        # 热键没注册上（被别的程序占了）
        rel6 = []
        d6 = D.AppPickerDialog(root, [], "", pick_key="↓", pick_arm=Arm(False),
                               pick_release=lambda: rel6.append(1))
        check("注册失败时弹窗里说清楚，并告诉还能列表选",
              "没注册上" in d6.hint.cget("text")
              and "列表" in d6.hint.cget("text"), repr(d6.hint.cget("text")))
        d6.cancel()
        check("注册失败也照样释放", rel6 == [1])

        # 挂监听时抛异常：不能拖垮弹窗，也要释放
        rel7 = []
        d7 = D.AppPickerDialog(root, [("chrome.exe", "Chrome")], "",
                               pick_key="↓", pick_arm=Arm(True, boom=True),
                               pick_release=lambda: rel7.append(1))
        check("挂监听抛异常：弹窗照常建出来，提示失败",
              bool(d7.top.winfo_exists()) and "没注册上" in d7.hint.cget("text"))
        d7.cancel()
        check("挂监听抛异常：关窗仍调用释放兜底", rel7 == [1], repr(rel7))
    finally:
        fg.uninstall()
        D.DarkDialog.finish = old_finish
        root.destroy()


def test_choose_app_passthrough():
    print("\n== 3. choose_app 把快捷键参数传下去 ==")
    got = {}

    class FakeDlg:
        def __init__(self, parent, apps=None, current="", sc=None, pick_key="",
                     pick_arm=None, pick_release=None):
            got.update(dict(pick_key=pick_key, arm=pick_arm, rel=pick_release,
                            apps=apps, current=current))
            self.result = "x.exe"

    old = D.AppPickerDialog
    D.AppPickerDialog = FakeDlg
    try:
        fn = lambda: None
        r = D.choose_app("P", [("a.exe", "A")], "cur.exe", pick_key="↓",
                         pick_arm=fn, pick_release=fn)
        check("返回值仍取 result", r == "x.exe")
        check("pick_key 传到了", got.get("pick_key") == "↓")
        check("pick_arm / pick_release 传到了",
              got.get("arm") is fn and got.get("rel") is fn)
        check("apps/current 照旧传", got.get("current") == "cur.exe")
        got.clear()
        D.choose_app("P")
        check("老调用方式（只用 3 个参数）仍兼容",
              got.get("pick_key") == "" and got.get("arm") is None)
    finally:
        D.AppPickerDialog = old


def test_hotkey_manager_real():
    print("\n== 4. 真注册 ↓（VK_DOWN）：按下回调 / 注销后不回调 ==")
    events = []
    hm = w.HotkeyManager(lambda hid: events.append(hid))
    hm.start()
    hm.ready.wait(1.0)

    def press_down():
        w.key_event(0x28, False)
        w.key_event(0x28, True)

    try:
        done = hm.apply({997: (0x28, 0)}, wait=True, timeout=1.0)
        check("apply(wait=True) 真的等到了处理完", bool(done))
        check("PICK_HID 注册上了且就是 ↓",
              hm._registered.get(997) == (0x28, 0), repr(hm._registered))
        events.clear()
        press_down()
        deadline = time.time() + 1.0
        while time.time() < deadline and 997 not in events:
            time.sleep(0.01)
        check("按下 ↓ 收到 WM_HOTKEY → on_hotkey(997)", 997 in events, repr(events))

        # 注销后 ↓ 不能再被吞/再回调
        hm.apply({}, wait=True, timeout=1.0)
        check("注销后 _registered 里没有它", 997 not in hm._registered)
        events.clear()
        press_down()
        time.sleep(0.2)
        check("注销后再按 ↓ 不再回调", 997 not in events, repr(events))

        # 重复注册同一 id（比如再挂一次）不报失败
        hm.apply({997: (0x28, 0)}, wait=True, timeout=1.0)
        events.clear()
        press_down()
        deadline = time.time() + 1.0
        while time.time() < deadline and 997 not in events:
            time.sleep(0.01)
        check("重新挂上后又能触发", 997 in events, repr(events))
        hm.apply({}, wait=True, timeout=1.0)

        # 已经被别的线程/程序占用的键：注册失败要记在 failed 里，不抛异常
        hm2 = w.HotkeyManager(lambda hid: None)
        hm2.start()
        hm2.ready.wait(1.0)
        try:
            hm2.apply({997: (0x28, 0)}, wait=True, timeout=1.0)
            ok2 = hm2._registered.get(997) == (0x28, 0)
            hm.apply({997: (0x28, 0)}, wait=True, timeout=1.0)
            if ok2:
                check("↓ 已被占用时注册失败要进 failed",
                      hm.failed.get(997) == (0x28, 0) and 997 not in hm._registered,
                      repr((hm.failed, hm._registered)))
                check("成功的一方不受影响", hm2._registered.get(997) == (0x28, 0))
            else:
                check("（本机 ↓ 被别的程序占着，跳过占用冲突项）", True)
        finally:
            hm2.apply({}, wait=True, timeout=1.0)
            hm.apply({}, wait=True, timeout=1.0)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("HotkeyManager 真注册测试没有异常", False, repr(e))
    finally:
        try:
            hm.apply({}, wait=True, timeout=1.0)
        except Exception:
            pass


def test_chip_handlers():
    print("\n== 5. 主界面「选应用」按钮：设键 / 拒绝鼠标键 / 恢复默认 ==")

    class Lbl:
        def __init__(self):
            self.text = ""

        def configure(self, **kw):
            if "text" in kw:
                self.text = kw["text"]

    class Fake:
        def __init__(self):
            self.cfg = {"app_pick_hotkey": 0x28, "app_pick_mods": 0}
            self.saved = 0
            self.refreshed = 0
            self.cb = None
            self.hint = ""
            self.status = Lbl()

        def _save(self):
            self.saved += 1

        def _refresh_static(self):
            self.refreshed += 1

        def ask_key(self, cb, hint="", allow_modifier=False):
            self.cb = cb
            self.hint = hint

    f = Fake()
    U.App._set_app_pick_hotkey(f)
    check("点按钮进入等按键状态，提示里写了默认 ↓", callable(f.cb) and "↓" in f.hint,
          repr(f.hint))
    f.cb(0x06, 0)
    check("鼠标侧键不能当选应用键（拒绝 + 配置不变 + 有提示）",
          f.cfg["app_pick_hotkey"] == 0x28 and f.saved == 0
          and "键盘键" in f.status.text, repr(f.status.text))
    f.cb(0x78, 0)
    check("设成 F9：写入配置 + 保存 + 刷新状态栏",
          f.cfg["app_pick_hotkey"] == 0x78 and f.cfg["app_pick_mods"] == 0
          and f.saved == 1 and f.refreshed == 1)
    check("状态栏告诉用户怎么用", "F9" in f.status.text, repr(f.status.text))
    f.cfg["app_pick_mods"] = 4
    U.App._reset_app_pick_hotkey(f)
    check("右键恢复默认 ↓（修饰键也清掉）",
          f.cfg["app_pick_hotkey"] == 0x28 and f.cfg["app_pick_mods"] == 0
          and "↓" in f.status.text, repr(f.status.text))


def main():
    test_config()
    test_dialog_hotkey_pick()
    test_choose_app_passthrough()
    test_hotkey_manager_real()
    test_chip_handlers()
    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("  失败：", FAIL)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
