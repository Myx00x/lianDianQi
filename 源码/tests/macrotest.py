# -*- coding: utf-8 -*-
"""宏语义 + 真实识别环境测试。

分段：
  A. 步号语义 —— 分支跳转、跳转动作、循环动作、多分支多轮回、等待精度
  B. 文字比对 —— OCR 认错字时还能不能判对
  C. 真实环境 —— 造一块模拟画面，真截图、真识别，跑用户那份联机匹配宏
  D. 找图相似度 —— 按百分比门槛判定的边界

用法：python tests/macrotest.py
"""

import ctypes
import json
import os
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app import imaging                       # noqa: E402
from app import jzmacro                       # noqa: E402
from app import win32 as w                    # noqa: E402

PASS = []
FAIL = []
SENT = []

# 用户那份联机匹配宏、以及它识别的那块区域
MATCH_MACRO = os.environ.get("LDQ_MATCH_MACRO", r"D:/桌面/联机匹配无识别+自动进入V4.jzs")
MATCH_REGION = (2230, 1335, 2386, 1376)


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def patch_input():
    w.key_event = lambda vk, up, sc=False: SENT.append(("key", vk, up))
    w.key_down = lambda vk, sc=False: SENT.append(("kd", vk))
    w.key_up = lambda vk, sc=False: SENT.append(("ku", vk))
    w.tap_key = lambda vk, sc=False, hold_ms=2: SENT.append(("tap", vk))
    w.type_char = lambda ch: SENT.append(("char", ch)) or True
    w.mouse_event = lambda f, d=0: SENT.append(("me", f, d))
    w.mouse_btn_down = lambda b: SENT.append(("md", b))
    w.mouse_btn_up = lambda b: SENT.append(("mu", b))
    w.mouse_wheel = lambda a, v=True: SENT.append(("mw", a, v))
    w.move_to = lambda x, y: SENT.append(("mv", x, y))


def _step(act, **kw):
    s = {"act": act, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
         "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
         "loop": 0, "sleep": 0, "notes": ""}
    s.update(kw)
    return s


def find_step(want, ok, bad, **kw):
    return _step(8, strext1=want, ext1=0, ext2=0, ext3=9, ext4=9, loop=1,
                 strext2=json.dumps({"findSuccess": ok, "findFailed": bad}), **kw)


# ---------------- A. 步号语义 ----------------

def run_steps(steps, finds=None, cap=60):
    """跑一遍宏，返回 (经过的步号, 日志)。finds 是识别结果队列，None 表示没找到。

    有些用例本身就会原地打转（比如跳回自己），到 cap 步就主动停，免得跑满上限。
    """
    finds = list(finds or [])
    trace, logs = [], []
    holder = {}

    def on_step(i, s):
        trace.append(i)
        if len(trace) >= cap:
            holder["r"].stop()

    r = jzmacro.MacroRunner(steps, "", 1, log=logs.append, on_step=on_step)
    holder["r"] = r
    r._wait = lambda ms: None
    r.pacer.mark = lambda ms: None
    r.pacer.wait_turn = lambda evt: True
    r._do_find = lambda s: finds.pop(0) if finds else None
    r.run()
    return trace, logs, r


def branch_steps(bad_step):
    ok = {"actType": 0, "jumpType": 0, "jumpStep": 0}
    bad = {"jumpType": 3, "jumpStep": bad_step, "nSleep": 0}
    return [
        find_step("目标", ok, bad),
        _step(15),
        _step(15),
        _step(15),
    ]


def test_branch():
    print("\n== A1. 识别分支的落点 ==")
    trace, logs, _ = run_steps(branch_steps(2), finds=[None])
    check("失败跳到「第 3 步」= 下标 2", trace[:2] == [0, 2], "轨迹 %s" % trace)

    trace, logs, _ = run_steps(branch_steps(0), finds=[None])
    check("失败跳到「第 1 步」= 下标 0（0 是有效值，不是没设）",
          trace[:2] == [0, 0], "轨迹前 2 个 %s" % trace[:2])

    trace, logs, _ = run_steps(branch_steps(3), finds=[None])
    check("失败跳到「第 4 步」= 下标 3", trace[:2] == [0, 3], "轨迹 %s" % trace)

    trace, logs, _ = run_steps(branch_steps(2), finds=[(5, 5)])
    check("成功走下一步（不跳）", trace[:2] == [0, 1], "轨迹 %s" % trace)

    ok = {"actType": 0, "jumpType": 3, "jumpStep": 2}
    bad = {"jumpType": 0, "jumpStep": 0}
    steps = [find_step("目标", ok, bad), _step(15), _step(15), _step(15)]
    trace, logs, _ = run_steps(steps, finds=[(5, 5)])
    check("成功分支也能按 0 基跳", trace[:2] == [0, 2], "轨迹 %s" % trace)


def test_goto():
    print("\n== A2. 跳转动作 ==")
    steps = [_step(14, ext1=1), _step(15), _step(15)]
    trace, logs, _ = run_steps(steps)
    check("ext1=1 → 第 2 步", trace[:2] == [0, 1], "轨迹 %s" % trace)

    steps = [_step(14, ext1=2), _step(15), _step(15)]
    trace, logs, _ = run_steps(steps)
    check("ext1=2 → 第 3 步", trace[:2] == [0, 2], "轨迹 %s" % trace)

    steps = [_step(14, ext1=0), _step(15)]
    trace, logs, _ = run_steps(steps, cap=6)
    check("ext1=0 → 回第 1 步（原地循环直到被截断）",
          trace == [0] * 6, "轨迹 %s" % trace)


def test_loop():
    print("\n== A3. 循环动作 ==")
    steps = [
        _step(0, ext1=1),                    # 0
        _step(1, key=6),                     # 1 循环体
        _step(13, ext1=1, loop=3, ext2=0),   # 2 回第 2 步 ×3
        _step(15),                           # 3
    ]
    trace, logs, _ = run_steps(steps)
    check("循环体从第 2 步开始、共 3 轮", trace == [0, 1, 2, 1, 2, 1, 2, 3],
          "轨迹 %s" % trace)

    steps = [
        _step(0, ext1=1),                    # 0
        _step(1, key=6),                     # 1
        _step(13, ext1=0, loop=1, ext2=1),   # 2 循环结束就结束全部
        _step(15),                           # 3
    ]
    trace, logs, _ = run_steps(steps)
    check("循环结束后「结束全部」", trace == [0, 1, 2], "轨迹 %s" % trace)

    steps = [
        _step(0, ext1=1),                    # 0
        _step(1, key=6),                     # 1
        _step(13, ext1=1, loop=1, ext2=3, ext3=3),  # 2 结束后去第 4 步
        _step(15),                           # 3
        _step(15),                           # 4
    ]
    trace, logs, _ = run_steps(steps)
    check("循环结束后「跳到指定步」", trace == [0, 1, 2, 3], "轨迹 %s" % trace)


def test_loop_infinite():
    print("\n== A4. 无限循环 ==")
    steps = [_step(0, ext1=1), _step(13, ext1=0, loop=0), _step(15)]
    r = jzmacro.MacroRunner(steps, "", 1)
    r._wait = lambda ms: None
    r.pacer.mark = lambda ms: None
    r.start()
    time.sleep(0.4)
    r.stop()
    r.join(2)
    check("loop=0 一直在转（不是只跑一次）", r.count > 100, "执行 %d 次" % r.count)
    check("停止后线程退出", not r.is_alive())


def test_multi_branch():
    print("\n== A5. 多分支 + 循环（用户点名的场景） ==")
    steps = [
        find_step("确认", {"jumpType": 0, "jumpStep": 0},
                  {"jumpType": 3, "jumpStep": 4}),        # 0
        _step(1, key=6),                                  # 1 点击
        _step(13, ext1=1, loop=2, ext2=0),                # 2 回第 2 步 ×2
        _step(14, ext1=5),                                # 3 去第 6 步
        find_step("取消", {"jumpType": 0, "jumpStep": 0},
                  {"jumpType": 3, "jumpStep": 6}),        # 4
        _step(1, key=6),                                  # 5 点击
        _step(15),                                        # 6 结束
    ]
    trace, logs, _ = run_steps(steps, finds=[(5, 5)])
    check("认到「确认」→ 点两轮再跳去结束",
          trace == [0, 1, 2, 1, 2, 3, 5, 6], "轨迹 %s" % trace)

    trace, logs, _ = run_steps(steps, finds=[None, (5, 5)])
    check("没「确认」但有「取消」→ 点取消后结束",
          trace == [0, 4, 5, 6], "轨迹 %s" % trace)

    trace, logs, _ = run_steps(steps, finds=[None, None])
    check("两个都没有 → 直接结束", trace == [0, 4, 6], "轨迹 %s" % trace)


def test_rounds():
    print("\n== A6. 多轮回 ==")
    steps = [_step(0, ext1=1), _step(15)]
    r = jzmacro.MacroRunner(steps, "", 3)
    r._wait = lambda ms: None
    r.pacer.mark = lambda ms: None
    r.pacer.wait_turn = lambda evt: True
    r.run()
    check("loop=3 跑满 3 遍", r.rounds == 3, "实际 %d 遍" % r.rounds)
    check("动作数 = 2×3", r.count == 6, "实际 %d" % r.count)


def test_all_actions():
    print("\n== A7. 全动作类型 ==")
    SENT.clear()
    steps = [
        _step(0, ext1=100, ext2=200, ext3=2, ext4=2),         # 0 移动（带抖动）
        _step(1, key=6, ext1=1),                              # 1 左键单击
        _step(1, key=6, ext1=2),                              # 2 左键双击
        _step(1, key=24),                                     # 3 右键
        _step(1, key=96),                                     # 4 中键
        _step(2, ext1=1, key=3, ext3=0),                      # 5 滚轮
        _step(3, key=0x41, ext1=1),                           # 6 按下 A
        _step(3, key=0x41, ext1=2),                           # 7 抬起 A
        _step(3, key=0x42, ext1=3),                           # 8 按下松开 B
        _step(5, key=0x43, withkey=0x01, ext1=3),             # 9 Shift+C
        _step(7, strext1="#ff0000", key=12,
              ext1=0, ext2=0, ext3=40, ext4=40),              # 10 找色
        _step(9, strext1="#00ff00", ext1=10, ext2=10, key=12),  # 11 比色
        _step(11, ext1=1, ext2=3),                            # 12 随机等待
        _step(15),                                            # 13 结束
    ]
    r = jzmacro.MacroRunner(steps, "", 1)
    r._wait = lambda ms: None
    r.pacer.mark = lambda ms: None
    r.pacer.wait_turn = lambda evt: True
    r.run()
    check("全动作类型跑完不报错", r.count == 14, "计数 %d" % r.count)
    kinds = [x[0] for x in SENT]
    check("移动落在 (100,200) 附近",
          any(x[0] == "mv" and abs(x[1] - 100) <= 2 and abs(x[2] - 200) <= 2
              for x in SENT), "移动事件 %s" % [x for x in SENT if x[0] == "mv"][:2])
    check("左键按了（单击 + 双击）", kinds.count("me") >= 4, "鼠标事件 %d 条" % kinds.count("me"))
    check("按下了 A", any(x[0] == "key" and x[1] == 0x41 and x[2] is False for x in SENT))
    check("抬起了 A", any(x[0] == "key" and x[1] == 0x41 and x[2] is True for x in SENT))
    check("组合键先按住 Shift", any(x[0] == "kd" and x[1] == 0xA0 for x in SENT))
    check("滚轮转了", any(x[0] == "mw" for x in SENT))
    check("找色 / 比色 / 随机等待都走完", r.skipped == 0, "跳过 %d" % r.skipped)


def test_edge():
    print("\n== A8. 边界情况 ==")
    r = jzmacro.MacroRunner([], "", 1)
    r.run()
    check("空宏不崩、计 0", r.count == 0 and r.rounds == 1, "count=%d" % r.count)

    r = jzmacro.MacroRunner([_step(15)], "", 1)
    r.run()
    check("单步宏正常结束", r.count == 1)

    steps = [find_step("不存在", {"jumpType": 0, "jumpStep": 0},
                       {"jumpType": 1, "jumpStep": 0})]
    trace, logs, r = run_steps(steps, finds=[None])
    check("单个识别步失败后收尾", trace == [0] and r.fails == 1, "轨迹 %s" % trace)

    steps = [
        _step(0, ext1=1),
        _step(13, ext1=0, loop=5, ext2=1),
    ]
    trace, logs, _ = run_steps(steps, cap=100)
    check("循环回第 1 步转满 5 轮后结束", trace.count(1) == 5, "轨迹 %s" % trace)


def test_timing():
    print("\n== A9. 等待精度（用户点名的场景） ==")
    for iv in (33, 100, 250):
        steps = [_step(10, ext1=iv, sleep=iv) for _ in range(15)] + [_step(15)]
        r = jzmacro.MacroRunner(steps, "", 1)
        r.run()
        avg, sd, n = r.pacer.stats()
        check("%d ms 平均误差 ≤ 2 ms" % iv, abs(avg - iv) <= 2.0,
              "实测 %.2f ms，抖动 %.2f，样本 %d" % (avg, sd, n))


# ---------------- B. 文字比对 ----------------

def test_text_hit():
    print("\n== B. 文字比对容错 ==")
    cases = [
        ("单人挑战", "单人挑占", True, "形近字认错"),
        ("单人挑战", "单 人 挑 战", True, "OCR 插空格"),
        ("单人挑战", "单人挑", True, "吃掉一个字"),
        ("单人挑战", "点击单人挑战", True, "前后有别的字"),
        ("单人挑战", "单人模式", False, "完全不同的词"),
        ("单人挑战", "", False, "什么都没认出来"),
        ("确认", "确以", False, "两个字的目标不放宽"),
        ("确认", "请点击确认", True, "两个字严格包含"),
        ("点击空白区域继续", "点击空白区域", True, "长句缺两个字"),
        ("开始营业", "开始营", True, "四缺一"),
        ("开始营业", "开始经营", False, "换了两个字，不能算命中"),
        ("开始营业", "停止营业", False, "反义词不能算命中"),
    ]
    for want, got, expect, why in cases:
        ok = imaging.text_hit(want, got)
        check("「%s」对「%s」→ %s" % (want, got, "命中" if expect else "不命中"),
              ok == expect, "（%s）" % why)


# ---------------- C. 真实环境 ----------------

class FakeScreen:
    """在识别区域上盖一块白底画面，用来模拟游戏界面。

    tkinter 的 -topmost 在这台机器上不一定压得住别的窗口，所以每次刷新
    都用 SetWindowPos 再顶一次，否则截图会抓到后面的窗口内容。
    """

    def __init__(self, region, font_size=26):
        import tkinter as tk
        self.region = region
        self.font_size = font_size
        x1, y1, x2, y2 = region
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry("%dx%d+%d+%d" % (x2 - x1, y2 - y1, x1, y1))
        self.root.attributes("-topmost", True)
        self.cv = tk.Canvas(self.root, bg="#ffffff", highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.root.update()
        self._top()

    def _top(self):
        try:
            hwnd = w.user32.GetAncestor(self.root.winfo_id(), 2)   # GA_ROOT
            w.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
        except Exception:
            try:
                self.root.lift()
            except Exception:
                pass
        try:
            self.root.update()
        except Exception:
            pass

    def show(self, text=None):
        self.cv.delete("all")
        if text:
            self.cv.create_text((self.region[2] - self.region[0]) // 2,
                                (self.region[3] - self.region[1]) // 2,
                                text=text,
                                font=("Microsoft YaHei", self.font_size),
                                fill="#000000")
        self.root.update()
        self._top()
        time.sleep(0.35)
        self._top()

    def blank(self):
        """截图均值接近纯白，说明这块区域确实被我们盖住了。"""
        arr = imaging.grab(*self.region)
        return arr is not None and float(arr.mean()) > 200

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def test_real_macro():
    print("\n== C. 真实画面 + 用户那份联机匹配宏 ==")
    if not os.path.exists(MATCH_MACRO):
        print("  （跳过：%s 不存在）" % MATCH_MACRO)
        return
    if not imaging.ocr_available():
        print("  （跳过：文字识别不可用）")
        return

    steps, meta, base = jzmacro.load_macro(MATCH_MACRO)
    check("宏载入 8 步", len(steps) == 8, "实际 %d" % len(steps))

    screen = FakeScreen(MATCH_REGION)
    try:
        screen.show(None)
        check("模拟画面确实盖住了识别区域", screen.blank())

        # --- 画面里看得到「单人挑战」：应该走成功分支，回开头接着等 ---
        screen.show("单人挑战")
        got = imaging.ocr_text(MATCH_REGION)
        check("模拟画面能认出「单人挑战」", imaging.text_hit("单人挑战", got), repr(got))

        logs, subs, trace = [], [], []
        r = jzmacro.MacroRunner(steps, base, 1, log=logs.append,
                                on_step=lambda i, s: trace.append(i))
        r._play_sub = lambda p: subs.append(p)
        SENT.clear()
        r.start()
        time.sleep(2.0)
        r.stop()
        r.join(3)
        joined = "\n".join(logs)
        check("有字时走成功分支", "找到了，走成功分支" in joined,
              "日志片段：%s" % [l for l in logs if "成功" in l][:1])
        check("有字时不该插自动接受", not subs, "子宏调用 %s" % subs)
        check("成功分支经过第 6 步", 5 in trace, "经过的步号 %s" % sorted(set(trace)))

        # --- 画面里没有字（已经在加载）：应该走失败分支，进第 8 步 ---
        screen.show(None)
        got2 = imaging.ocr_text(MATCH_REGION)
        check("空白画面认不出字", not imaging.text_hit("单人挑战", got2), repr(got2))

        logs2, subs2, trace2 = [], [], []
        r2 = jzmacro.MacroRunner(steps, base, 1, log=logs2.append,
                                 on_step=lambda i, s: trace2.append(i))
        r2._play_sub = lambda p: subs2.append(p)
        SENT.clear()
        r2.start()
        time.sleep(2.0)
        r2.stop()
        r2.join(3)
        joined2 = "\n".join(logs2)
        check("没字时走失败分支", "走失败分支" in joined2,
              "日志片段：%s" % [l for l in logs2 if "失败" in l][:1])
        check("没字时进了第 8 步", 7 in trace2, "经过的步号 %s" % sorted(set(trace2)))
        check("真的去调自动接受了", any("自动接受" in s for s in subs2),
              "子宏调用 %s" % subs2)
    finally:
        screen.close()


def test_sub_macro():
    print("\n== C2. 自动接受子宏 ==")
    if not os.path.exists(MATCH_MACRO):
        print("  （跳过）")
        return
    _steps, _meta, base = jzmacro.load_macro(MATCH_MACRO)
    sub_path = os.path.join(base, "自动接受V4.jzs")
    check("子宏文件存在", os.path.exists(sub_path), sub_path)
    if not os.path.exists(sub_path):
        return
    sub, _m, sbase = jzmacro.load_macro(sub_path)
    check("子宏 6 步", len(sub) == 6, "实际 %d" % len(sub))
    check("子宏循环从第 3 步开始", sub[4]["act"] == 13 and sub[4]["ext1"] == 2,
          "ext1=%d" % sub[4]["ext1"])
    SENT.clear()
    r = jzmacro.MacroRunner(sub, sbase, 1)
    r._wait = lambda ms: None
    r.pacer.mark = lambda ms: None
    r.pacer.wait_turn = lambda evt: True
    r._do_find = lambda s: None          # 找不到图，按顺序往下走
    r.run()
    moves = [x for x in SENT if x[0] == "mv" and x[1] == 1565 and x[2] == 1019]
    check("子宏点了 11 次邀请位", len(moves) == 11, "实际 %d" % len(moves))
    j_keys = [x for x in SENT if x[0] == "key" and x[1] == 89]
    check("子宏只按了 1 次 Y（循环不重复按）", len(j_keys) == 2,
          "Y 键事件 %d 条" % len(j_keys))


# ---------------- D. 找图相似度 ----------------

def test_image_similarity():
    print("\n== D. 找图相似度门槛（用户点名的场景） ==")
    try:
        import numpy as np
        from PIL import Image
    except Exception as e:
        print("  （跳过：缺组件 %s）" % e)
        return

    base = np.zeros((100, 160, 3), np.uint8)
    base[:50, :80] = (30, 30, 30)
    base[:50, 80:] = (80, 80, 80)
    base[50:, :80] = (180, 180, 180)
    base[50:, 80:] = (230, 230, 230)

    near = base.copy()
    near[50:, 80:] = (220, 220, 220)        # 平均灰度差 2.5 → 约 99%
    far = base.copy()
    far[50:, 80:] = (100, 100, 100)         # 平均灰度差 32.5 → 约 87%

    tmpl_path = os.path.join(tempfile.gettempdir(), "ldq_sim_tmpl.png")
    Image.fromarray(base).save(tmpl_path)

    orig_grab = imaging.grab
    try:
        cases = [
            ("画面一模一样", base, 0.99, True),
            ("画面轻微变化", near, 0.95, True),
            ("画面明显变化", far, 0.90, False),
            ("画面明显变化但放宽门槛", far, 0.85, True),
        ]
        for name, scene, sim, expect in cases:
            imaging.grab = (lambda x1, y1, x2, y2, _s=scene:
                            _s[max(0, y1):y2, max(0, x1):x2].copy())
            pos = imaging.find_image((0, 0, 160, 100), base, sim)
            check("%s（门槛 %.0f%%）" % (name, sim * 100), bool(pos) == expect,
                  "结果 %s" % (pos,))

        # 宏里的找图：key=88 就是 88% 门槛
        imaging.grab = (lambda x1, y1, x2, y2, _s=far:
                        _s[max(0, y1):y2, max(0, x1):x2].copy())
        steps = [
            _step(6, strext1=tmpl_path, key=88, ext1=0, ext2=0, ext3=160, ext4=100,
                  loop=1, strext2=json.dumps({
                      "findSuccess": {"jumpType": 0, "jumpStep": 0},
                      "findFailed": {"jumpType": 3, "jumpStep": 2}})),
            _step(15), _step(15),
        ]
        # 宏层面：用真实找图，不桩 _do_find
        r = jzmacro.MacroRunner(steps, "", 1)
        got_trace = []
        r.on_step = lambda i, s: got_trace.append(i)
        r._wait = lambda ms: None
        r.pacer.mark = lambda ms: None
        r.pacer.wait_turn = lambda evt: True
        r.run()
        check("宏里 88% 门槛挡住 87% 的画面 → 走失败分支",
              got_trace[:2] == [0, 2], "轨迹 %s" % got_trace)
    finally:
        imaging.grab = orig_grab
        try:
            os.remove(tmpl_path)
        except Exception:
            pass


def main():
    print("连点器 · 宏语义与识别测试")
    patch_input()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    test_branch()
    test_goto()
    test_loop()
    test_loop_infinite()
    test_multi_branch()
    test_rounds()
    test_all_actions()
    test_edge()
    test_timing()
    test_text_hit()
    test_real_macro()
    test_sub_macro()
    test_image_similarity()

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
