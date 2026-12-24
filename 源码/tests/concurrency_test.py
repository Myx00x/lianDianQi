# -*- coding: utf-8 -*-
"""并发注入回归：多个任务同时跑时不能互相踩。

覆盖：
1. 两个任务点同一个键：按下→松开必须成对，不能 down-down-up-up（会被吞成不点）
2. 不同键互不等待（不能为了安全把并发全串行化）
3. 两个锁坐标的鼠标任务：每次按下的位置必须是自己的坐标（不能被对方挪走光标）
4. 宏「移动 → 点击」与鼠标任务并跑：宏点到自己的坐标
5. 键盘 + 鼠标同时跑：两边都还在正常计数

不真发键鼠，全部桩掉 win32 的注入函数（只留并发锁本身是真的）。

用法：python tests/concurrency_test.py
"""

import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

sys.argv = ["concurrency_test", "--no-elevate"]

from app import tasks as T             # noqa: E402
from app import win32 as w             # noqa: E402
from app import jzmacro                # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def make_data(kind, **kw):
    d = dict(T.TASK_DEFAULTS)
    d["kind"] = kind
    d["trigger"] = "hotkey"
    d["limit"] = 12
    d.update(kw)
    return d


def step(act, **kw):
    s = {"act": act, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "", "loop": 0,
         "sleep": 0, "notes": ""}
    s.update(kw)
    return s


def test_same_key():
    print("\n== 1. 同一个键两个任务 ==")
    ev = []
    lock = threading.Lock()
    old = w.press_vk

    def press(vk, up, sc=False):
        with lock:
            ev.append(("up" if up else "down", vk))

    w.press_vk = press
    try:
        d = make_data("key", key_vk=0x41, interval=15, press_ms=20, limit=12)
        w1 = T.ClickerWorker(d)
        w2 = T.ClickerWorker(dict(d))
        w1.start()
        w2.start()
        w1.join(6)
        w2.join(6)
    finally:
        w.press_vk = old

    check("两个任务都跑完", not w1.is_alive() and not w2.is_alive())
    check("各自都点了 12 次", w1.count == 12 and w2.count == 12,
          "%d / %d" % (w1.count, w2.count))
    down = False
    bad = []
    for i, (kind, vk) in enumerate(ev):
        if kind == "down":
            if down:
                bad.append(i)
            down = True
        else:
            if not down:
                bad.append(i)
            down = False
    check("同一个键没有重叠按下（严格 down-up 成对）", not bad,
          "事件 %d 条，异常位置 %s" % (len(ev), bad[:5]))


def test_diff_keys_parallel():
    print("\n== 2. 不同键互不等待 ==")
    ev = []
    lock = threading.Lock()
    old = w.press_vk

    def press(vk, up, sc=False):
        with lock:
            ev.append(("up" if up else "down", vk, time.perf_counter()))

    w.press_vk = press
    try:
        da = make_data("key", key_vk=0x41, interval=800, press_ms=400, limit=1)
        db = make_data("key", key_vk=0x42, interval=10, press_ms=1, limit=8)
        ta = T.ClickerWorker(da)
        ta.start()
        t0 = time.perf_counter()
        while not any(e[1] == 0x41 for e in list(ev)) and time.perf_counter() - t0 < 1.0:
            time.sleep(0.001)
        tb = T.ClickerWorker(db)
        tb.start()
        tb.join(2)
        ta.join(2)
    finally:
        w.press_vk = old

    a_up = [e[2] for e in ev if e[1] == 0x41 and e[0] == "up"]
    b_up = [e[2] for e in ev if e[1] == 0x42 and e[0] == "up"]
    check("B 的 8 下都点完", tb.count == 8, "count=%d" % tb.count)
    check("A 按着没松时 B 已经点完（没有被 A 卡住）",
          bool(a_up) and bool(b_up) and max(b_up) < a_up[0],
          "B 最后 %s / A 松开 %s" % (
              "%.3f" % (max(b_up) - t0) if b_up else "无",
              "%.3f" % (a_up[0] - t0) if a_up else "无"))


def test_mouse_positions():
    print("\n== 3. 两个锁坐标的鼠标任务 ==")
    cur = [None]
    downs = []
    tl = threading.local()
    old_m, old_d, old_u = w.move_to, w.mouse_btn_down, w.mouse_btn_up

    def move(x, y):
        # 桩也要像真的 move_to 一样：持光标锁、挪完记一次 epoch
        with w.cursor_guard():
            tl.moved = (x, y)
            cur[0] = (x, y)
            time.sleep(0.003)    # 放大「移完 → 按下」之间的窗口
            w._cursor_epoch += 1

    def down(btn):
        downs.append((threading.current_thread().name, getattr(tl, "moved", None),
                      cur[0]))

    def up(btn):
        pass

    w.move_to, w.mouse_btn_down, w.mouse_btn_up = move, down, up
    try:
        d1 = make_data("mouse", button="left", lock_pos=True, pos_x=10,
                       pos_y=10, interval=15, press_ms=0, limit=8)
        d2 = make_data("mouse", button="left", lock_pos=True, pos_x=200,
                       pos_y=200, interval=15, press_ms=0, limit=8)
        w1 = T.ClickerWorker(d1)
        w2 = T.ClickerWorker(d2)
        w1.name = "wk-a"
        w2.name = "wk-b"
        w1.start()
        w2.start()
        w1.join(6)
        w2.join(6)
    finally:
        w.move_to, w.mouse_btn_down, w.mouse_btn_up = old_m, old_d, old_u

    wrong_cur = [x for x in downs if x[1] != x[2]]
    wrong_pos = [x for x in downs
                 if x[0] == "wk-a" and x[1] != (10, 10)
                 or x[0] == "wk-b" and x[1] != (200, 200)]
    check("两个任务都点了 8 下", w1.count == 8 and w2.count == 8,
          "%d / %d" % (w1.count, w2.count))
    check("按下时光标还在自己移到的位置", not wrong_cur,
          "共 %d 下，位置被挪走 %d 下：%s" % (
              len(downs), len(wrong_cur), wrong_cur[:3]))
    check("每次都落在自己的锁定坐标", not wrong_pos,
          "落错 %d 下：%s" % (len(wrong_pos), wrong_pos[:3]))


def test_macro_click_with_mouse_task():
    print("\n== 4. 宏的移动→点击 vs 鼠标任务 ==")
    cur = [None]
    macro_downs = []
    tl = threading.local()
    old_m, old_mo, old_d, old_u = (w.move_to, w.mouse_event,
                                   w.mouse_btn_down, w.mouse_btn_up)

    def move(x, y):
        with w.cursor_guard():
            tl.moved = (x, y)
            cur[0] = (x, y)
            time.sleep(0.004)
            w._cursor_epoch += 1

    def mouse_event(flag, data=0):
        if flag & w.MOUSEEVENTF_LEFTDOWN:
            macro_downs.append((getattr(tl, "moved", None), cur[0]))

    def down(btn):
        pass

    def up(btn):
        pass

    w.move_to, w.mouse_event = move, mouse_event
    w.mouse_btn_down, w.mouse_btn_up = down, up
    try:
        clickers = []
        for px in (10, 600):
            d = make_data("mouse", button="left", lock_pos=True, pos_x=px,
                          pos_y=px, interval=3, press_ms=0, limit=400)
            c = T.ClickerWorker(d)
            c.start()
            clickers.append(c)
        time.sleep(0.05)         # 让连点任务先跑起来、光标一直在被挪

        steps = [step(0, ext1=300, ext2=300), step(1, key=6)]
        r = jzmacro.MacroRunner(steps, "", 1)
        r.pacer.wait_turn = lambda evt: True
        r.pacer.mark = lambda ms: None
        r.run()
    finally:
        for c in clickers:
            c.stop()
        for c in clickers:
            c.join(2)
        w.move_to, w.mouse_event = old_m, old_mo
        w.mouse_btn_down, w.mouse_btn_up = old_d, old_u

    bad = [x for x in macro_downs if x[0] != (300, 300) or x[1] != (300, 300)]
    check("宏确实点了一下", len(macro_downs) >= 1,
          "记录 %d 次" % len(macro_downs))
    check("宏点击时没被鼠标任务挪走光标", not bad,
          "跑偏 %d 次：%s" % (len(bad), bad[:3]))


def test_key_and_mouse_together():
    print("\n== 5. 键盘 + 鼠标同时跑 ==")
    old_press = w.press_vk
    old_m, old_d, old_u = w.move_to, w.mouse_btn_down, w.mouse_btn_up
    key_ev, mouse_ev = [], []
    lock = threading.Lock()

    def press(vk, up, sc=False):
        with lock:
            key_ev.append(time.perf_counter())

    def move(x, y):
        pass

    def down(btn):
        with lock:
            mouse_ev.append(time.perf_counter())

    def up(btn):
        pass

    w.press_vk = press
    w.move_to, w.mouse_btn_down, w.mouse_btn_up = move, down, up
    try:
        dk = make_data("key", key_vk=0x41, interval=5, press_ms=1, limit=40)
        dm = make_data("mouse", button="left", lock_pos=True, pos_x=50,
                       pos_y=50, interval=5, press_ms=1, limit=40)
        tk_ = T.ClickerWorker(dk)
        tm_ = T.ClickerWorker(dm)
        t0 = time.perf_counter()
        tk_.start()
        tm_.start()
        tk_.join(5)
        tm_.join(5)
        took = time.perf_counter() - t0
    finally:
        w.press_vk = old_press
        w.move_to, w.mouse_btn_down, w.mouse_btn_up = old_m, old_d, old_u

    check("键盘点满 40 次", tk_.count == 40, "count=%d" % tk_.count)
    check("鼠标点满 40 次", tm_.count == 40, "count=%d" % tm_.count)
    check("两边都在按自己的节奏走（总耗时正常）", took < 2.0, "耗时 %.2fs" % took)


def test_timer_refcount():
    print("\n== 6. 1ms 计时精度引用计数 ==")
    calls = {"begin": 0, "end": 0}

    class FakeWinmm:
        @staticmethod
        def timeBeginPeriod(n):
            calls["begin"] += 1

        @staticmethod
        def timeEndPeriod(n):
            calls["end"] += 1

    old = w.winmm
    w.winmm = FakeWinmm
    w._timer_users = 0
    try:
        w.fine_timer_begin()
        w.fine_timer_begin()
        check("两次开始只调一次 timeBeginPeriod", calls["begin"] == 1,
              "begin=%d" % calls["begin"])
        w.fine_timer_end()
        check("还剩一个用时不停表", calls["end"] == 0, "end=%d" % calls["end"])
        w.fine_timer_end()
        check("最后一个退出才调 timeEndPeriod", calls["end"] == 1,
              "end=%d" % calls["end"])
    finally:
        w.winmm = old
        w._timer_users = 0


def test_key_mouse_cadence():
    """用户实机报的那一对：联机（键盘 R 191ms / 按 33ms）+ 连点鼠标 1（左键 23ms / 按 10ms）。

    实测旧打包版没有这一轮并发改动。这里锁住新代码的行为：鼠标高频连点时，
    键盘任务自己的节拍不能被拖慢、不能缺拍。
    """
    print("\n== 7. 联机(R 191ms/33ms) + 连点鼠标1(左键 23ms/10ms) 节拍 ==")
    old_press = w.press_vk
    old_m, old_d, old_u = w.move_to, w.mouse_btn_down, w.mouse_btn_up
    ev = {"R_down": [], "R_up": [], "M_down": [], "M_up": []}
    lock = threading.Lock()

    def press(vk, up, sc=False):
        with lock:
            ev["R_up" if up else "R_down"].append(time.perf_counter())

    def move(x, y):
        pass

    def down(btn):
        with lock:
            ev["M_down"].append(time.perf_counter())

    def up(btn):
        with lock:
            ev["M_up"].append(time.perf_counter())

    w.press_vk = press
    w.move_to, w.mouse_btn_down, w.mouse_btn_up = move, down, up
    try:
        dk = make_data("key", key_vk=0x52, interval=191, press_ms=33, limit=0)
        dm = make_data("mouse", button="left", lock_pos=False, interval=23,
                       press_ms=10, limit=0)
        tk_ = T.ClickerWorker(dk)
        tm_ = T.ClickerWorker(dm)
        tk_.start()
        tm_.start()
        time.sleep(2.8)
        tk_.stop()
        tm_.stop()
        tk_.join(2)
        tm_.join(2)
    finally:
        w.press_vk = old_press
        w.move_to, w.mouse_btn_down, w.mouse_btn_up = old_m, old_d, old_u

    rd = ev["R_down"]
    gaps = [(b - a) * 1000.0 for a, b in zip(rd, rd[1:])]
    holds = [(b - a) * 1000.0 for a, b in zip(ev["R_down"], ev["R_up"])]
    avg = sum(gaps) / len(gaps) if gaps else 0.0
    check("键盘至少按了 12 下", len(rd) >= 12, "count=%d" % len(rd))
    check("平均节拍仍在 191ms 附近", 187.0 <= avg <= 195.0,
          "平均 %.2fms 误差 %.2fms" % (avg, avg - 191.0))
    check("中间没有缺拍（最大间隔 < 300ms）", bool(gaps) and max(gaps) < 300.0,
          "最小 %.1fms 最大 %.1fms" % (min(gaps) if gaps else 0, max(gaps) if gaps else 0))
    med_hold = sorted(holds)[len(holds) // 2] if holds else 0.0
    check("每一下按住约 33ms（没被鼠标任务挤短/拉长）", 29.0 <= med_hold <= 45.0,
          "中位 %.1fms" % med_hold)
    check("鼠标同时也在正常连点（至少 95 下）", len(ev["M_down"]) >= 95,
          "M count=%d" % len(ev["M_down"]))


def main():
    test_same_key()
    test_diff_keys_parallel()
    test_mouse_positions()
    test_macro_click_with_mouse_task()
    test_key_and_mouse_together()
    test_timer_refcount()
    test_key_mouse_cadence()
    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("  失败：", FAIL)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
