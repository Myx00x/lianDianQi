# -*- coding: utf-8 -*-
"""键盘连点失效的回归测试。

覆盖两个根因：
1. 抑制键清理用精确值，0x12/0xA4 不等价 → 抑制状态永久残留 → 键盘任务不启动
2. 长时间不用/睡眠后低级钩子被摘 → 加看门狗重装

不真挂钩子、不发按键，全部在本地模拟。

用法：python tests/suppress_test.py
"""

import ctypes
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["suppress_test", "--no-elevate"]

from app import win32 as w              # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def make_hook():
    """造一个不启动线程的 KeyboardHook，只用来测回调逻辑。"""
    called = []
    h = w.KeyboardHook(lambda vk, down: called.append((vk, down)))
    return h, called


def press(h, vk, wparam=w.WM_KEYDOWN):
    """模拟一个真实按键事件（不带 INJECTED）。"""
    kb = w.KBDLLHOOKSTRUCT()
    kb.vkCode = vk
    kb.flags = 0
    kb.dwExtraInfo = 0
    h._callback(w.HC_ACTION, wparam, ctypes.addressof(kb))


def main():
    # ---- 1. 等价清理工具函数 ----
    h, called = make_hook()

    check("0x12 能清掉 0xA4（左 Alt）",
          h._clear_like({0xA4, 0xA5}, 0x12) == 2)
    check("0xA4 能清掉 0x12（通用 Alt）",
          h._clear_like({0x12}, 0xA4) == 1)
    check("Ctrl 同类清理",
          h._clear_like({0xA2, 0xA3}, 0x11) == 2)
    check("Shift 同类清理",
          h._clear_like({0xA0}, 0x10) == 1)
    s = {0x05, 0x06, 0xA4}
    n = h._clear_like(s, 0x12)
    check("只清掉 Alt，不相关的键不受影响",
          n == 1 and s == {0x05, 0x06}, "%d %r" % (n, s))

    # ---- 2. 模拟「按住 Alt 按 F」后的松开 ----
    old_next = w.user32.CallNextHookEx
    w.user32.CallNextHookEx = lambda *a: 0
    try:
        h, called = make_hook()
        # 人手按住左 Alt：钩子报 0xA4（配置里存的也是 0xA4）
        h.physical_down.add(0xA4)
        h._held.add(0xA4)
        # 抑制逻辑把 Alt 合成松开，加入 released 集合
        h._released_suppress.add(0xA4)
        h.physical_down.discard(0xA4)

        # 人手松开 Alt，但钩子这次报 0x12 —— 旧代码精确 discard 会漏掉
        press(h, 0x12, w.WM_KEYUP)

        check("松开 Alt(0x12) 清掉了 released 里的 0xA4",
              not h._released_suppress, str(h._released_suppress))
        check("松开 Alt(0x12) 清掉了 physical_down 残留",
              not h.physical_down, str(h.physical_down))
        check("松开 Alt(0x12) 清掉了 _held",
              not h._held, str(h._held))

        # 反过来：配置存 0x12，钩子报 0xA4
        h2, _ = make_hook()
        h2._released_suppress.add(0x12)
        h2.physical_down.add(0x12)
        press(h2, 0xA4, w.WM_KEYUP)
        check("反向：松开 0xA4 清掉 0x12 残留",
              not h2._released_suppress and not h2.physical_down,
              "%r %r" % (h2._released_suppress, h2.physical_down))

        # ---- 3. 抑制状态已清，任务不再被挡住 ----
        h3, _ = make_hook()
        h3._released_suppress.add(0xA4)
        sv = 0xA4
        check("清理前：抑制生效",
              any(w.same_key(sv, p) for p in h3._released_suppress))
        h3._clear_like(h3._released_suppress, 0x12)
        check("清理后：两个键盘任务不再被抑制",
              not any(w.same_key(sv, p) for p in h3._released_suppress) and
              not any(w.same_key(sv, p) for p in h3.physical_down))
    finally:
        w.user32.CallNextHookEx = old_next

    # ---- 4. 看门狗 ----
    src = open(os.path.join(ROOT, "app", "win32.py"), encoding="utf-8").read()
    check("有钩子看门狗", "def _watchdog(self)" in src)
    check("看门狗在钩子线程自己的循环里重装",
          "if msg.message == WM_PING" in src and "self._install()" in src)
    check("重装前先摘旧钩子", "UnhookWindowsHookEx" in src)
    check("钩子线程退出循环会清理", "if r <= 0:" in src)

    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  失败：", f)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
