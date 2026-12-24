# -*- coding: utf-8 -*-
"""自测脚本：把输入注入打桩，只验证调度、计数与识别。

用法：python tests/selftest.py
"""

import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app import jzmacro                      # noqa: E402
from app import tasks as T                   # noqa: E402
from app import win32 as w                   # noqa: E402

try:
    from app import imaging
except Exception:
    imaging = None

SENT = []
PASS = []
FAIL = []


def log_send(kind, *args):
    SENT.append((kind,) + args)


def patch_input():
    """把所有真正会操作系统输入的函数换成记录器。"""
    w.key_event = lambda vk, up, sc=False: log_send("key", vk, up)
    w.key_down = lambda vk, sc=False: log_send("kd", vk)
    w.key_up = lambda vk, sc=False: log_send("ku", vk)
    w.tap_key = lambda vk, sc=False, hold_ms=2: log_send("tap", vk)
    w.type_char = lambda ch: log_send("char", ch) or True
    w.mouse_event = lambda f, d=0: log_send("me", f, d)
    w.mouse_btn_down = lambda b: log_send("md", b)
    w.mouse_btn_up = lambda b: log_send("mu", b)
    w.mouse_wheel = lambda a, v=True: log_send("mw", a, v)
    w.move_to = lambda x, y: log_send("mv", x, y)


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


# ---------------- 用例 ----------------

def test_macro_parse():
    print("\n== 1. 宏解析 ==")
    path = os.environ.get("LDQ_TEST_MACRO", r"D:/桌面/自动接受V2.jzs")
    if not os.path.exists(path):
        print("  （跳过：%s 不存在）" % path)
        return None
    steps, meta, base = jzmacro.load_macro(path)
    check("动作数 = 6", len(steps) == 6, "实际 %d" % len(steps))
    check("第 1 步是找字", steps[0]["act"] == 8)
    check("找字目标为「邀请」", steps[0]["strext1"] == "邀请")
    check("区域为 (1247,56)-(1313,88)",
          (steps[0]["ext1"], steps[0]["ext2"], steps[0]["ext3"], steps[0]["ext4"])
          == (1247, 56, 1313, 88))
    check("第 5 步循环 11 次", steps[4]["act"] == 13 and steps[4]["loop"] == 11)
    check("第 5 步跳回第 2 步", steps[4]["ext1"] == 2)
    for line in jzmacro.describe(steps):
        print("     " + line)
    return steps, base


def test_macro_run(steps, base):
    print("\n== 2. 宏执行（打桩） ==")
    if not steps:
        print("  （跳过）")
        return
    SENT.clear()
    done = []
    r = jzmacro.MacroRunner(steps, base, 1, on_finish=lambda: done.append(1))
    r.run()
    # 1(找字) + 1(按键) + 11×(移动/点击) + 1(结束) = 25；循环从第 3 步开始，不重复按 J
    check("执行次数 = 25", r.count == 25, "实际 %d" % r.count)
    check("完成 1 遍", r.rounds == 1, "实际 %d" % r.rounds)
    check("收到了按键事件", any(s[0] in ("key", "tap") for s in SENT),
          "共 %d 条输入" % len(SENT))
    j_keys = [s for s in SENT if s[0] == "key" and s[1] == 74]
    check("按了 1 次 J 键（循环体不含按键）", len(j_keys) == 2,
          "J 键事件 %d 次" % len(j_keys))
    moves = [s for s in SENT if s[0] == "mv" and s[1] == 1565 and s[2] == 1019]
    check("移动到 (1565,1019)", len(moves) == 11, "实际 %d 次" % len(moves))
    clicks = [s for s in SENT if s[0] == "me" and s[1] == 2]
    check("左键按下 11 次", len(clicks) == 11, "实际 %d 次" % len(clicks))
    check("on_finish 被调用", len(done) == 1)


def test_clicker():
    print("\n== 3. 连按键盘 ==")
    SENT.clear()
    data = dict(T.TASK_DEFAULTS)
    data.update({"kind": "key", "key_vk": 0x46, "interval": 10, "limit": 20})
    worker = T.ClickerWorker(data)
    worker.start()
    worker.join(5)
    check("到达上限 20 次即停", worker.count == 20, "实际 %d" % worker.count)
    check("按键事件成对", len([s for s in SENT if s[0] == "key"]) == 40,
          "实际 %d" % len(SENT))


def test_clicker_mouse():
    print("\n== 4. 连点鼠标 ==")
    SENT.clear()
    data = dict(T.TASK_DEFAULTS)
    data.update({"kind": "mouse", "button": "right", "interval": 10, "limit": 10,
                 "lock_pos": True, "pos_x": 300, "pos_y": 200})
    worker = T.ClickerWorker(data)
    worker.start()
    worker.join(5)
    check("点了 10 次", worker.count == 10, "实际 %d" % worker.count)
    check("锁定了坐标", len([s for s in SENT if s[0] == "mv"
                            and s[1] == 300 and s[2] == 200]) == 10)
    check("用的是右键", len([s for s in SENT if s[0] == "md" and s[1] == "right"]) == 10)


def _step(act, **kw):
    s = {"act": act, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""}
    s.update(kw)
    return s


# 不依赖识别的小宏，用于并行测试
DEMO_STEPS = [
    _step(0, ext1=100, ext2=100),
    _step(3, key=0x41, ext1=3),
    _step(15),
]


def test_parallel(steps, base):
    print("\n== 5. 三种模式同时运行 ==")
    SENT.clear()
    mgr = T.TaskManager([
        {"kind": "key", "name": "键", "key_vk": 0x41, "interval": 8, "limit": 15},
        {"kind": "mouse", "name": "鼠", "button": "left", "interval": 8, "limit": 15},
    ])
    mt = T.Task({"kind": "macro", "name": "宏", "macro_file": ""})
    mt.steps = DEMO_STEPS
    mt.base_dir = ""
    mgr.tasks.append(mt)
    for t in mgr.tasks:
        t.start()
    time.sleep(2.0)
    for t in mgr.tasks:
        t.stop()
    time.sleep(0.4)
    k, m, mc = mgr.tasks
    check("键盘任务跑满 15 次", k.last_count == 15, "实际 %d" % k.last_count)
    check("鼠标任务跑满 15 次", m.last_count == 15, "实际 %d" % m.last_count)
    check("宏任务执行 3 个动作", mc.last_count == 3, "实际 %d" % mc.last_count)
    check("三个任务互不干扰", k.last_count and m.last_count and mc.last_count)


def test_find_image():
    print("\n== 6. 找图 ==")
    if not imaging or not imaging.has_numpy():
        print("  （跳过：没有 numpy）")
        return
    # 用合成图算，不依赖抓屏时桌面上正好有什么
    try:
        import numpy as np
    except Exception:
        print("  （跳过：没有 numpy）")
        return
    rng = np.random.default_rng(1234)
    hay = rng.integers(0, 255, (300, 400, 3), dtype=np.uint8)
    tmpl = hay[120:160, 240:300].copy()
    orig = imaging.grab
    try:
        imaging.grab = lambda x1, y1, x2, y2: hay[max(0, y1):y2, max(0, x1):x2].copy()
        pos = imaging.find_image((0, 0, 400, 300), tmpl, 0.92)
        expect = (240 + 30, 120 + 20)
        check("找到自己截出来的模板", pos is not None, "结果 %s" % (pos,))
        if pos:
            check("位置误差 <= 2px",
                  abs(pos[0] - expect[0]) <= 2 and abs(pos[1] - expect[1]) <= 2,
                  "期望 %s 实际 %s" % (expect, pos))
        other = rng.integers(0, 255, (40, 60, 3), dtype=np.uint8)
        pos2 = imaging.find_image((0, 0, 400, 150), other, 0.98)
        check("不相关的图找不到", pos2 is None, "结果 %s" % (pos2,))
    finally:
        imaging.grab = orig


def test_find_color():
    print("\n== 7. 找色 / 比色 ==")
    if not imaging or not imaging.has_numpy():
        print("  （跳过：没有 numpy）")
        return
    arr = imaging.grab(500, 300, 600, 400)
    if arr is None:
        print("  （跳过：截图失败）")
        return
    px = arr[50, 50]
    rgb = (int(px[0]), int(px[1]), int(px[2]))
    pos = imaging.find_color((500, 300, 600, 400), rgb, 2)
    check("找到屏幕上的实际颜色", pos is not None, "颜色 %s" % (rgb,))
    check("比色命中中心点", imaging.match_color(550, 350, rgb, 12))
    check("比色对离谱颜色不命中", not imaging.match_color(550, 350, (255 - rgb[0],
                                                                 255 - rgb[1],
                                                                 255 - rgb[2]), 2))
    check("颜色字符串解析", imaging.parse_color("#1a2b3c") == (26, 43, 60)
          and imaging.parse_color("10,20,30") == (10, 20, 30))


def test_ocr():
    print("\n== 8. 文字识别 ==")
    ok = imaging and imaging.ocr_available()
    print("  能力：%s" % ("可用" if ok else "不可用（会按识别成功跳过找字）"))


def main():
    print("连点器 v2 自测")
    patch_input()
    steps = base = None
    got = test_macro_parse()
    if got:
        steps, base = got
    test_macro_run(steps, base)
    test_clicker()
    test_clicker_mouse()
    test_parallel(steps, base)
    test_find_image()
    test_find_color()
    test_ocr()

    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  失败：%s" % f)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
