# -*- coding: utf-8 -*-
"""任务系统：连按键盘 / 连点鼠标 / 跑宏，每个任务独立线程、独立热键、独立设置。

三者可以同时运行：每个任务自己一个执行体，谁都不影响谁。
"""

import random
import threading
import time
import uuid

from . import jzmacro
from . import trace as TR
from . import win32 as w

KIND_NAMES = {"key": "连按键盘", "mouse": "连点鼠标", "macro": "跑宏"}

TASK_DEFAULTS = {
    "id": "",
    "kind": "key",
    "name": "",
    "enabled": True,
    "trigger": "hotkey",        # hotkey=按一下开关；hold=按住才跑
    "typing_guard": True,       # 不影响打字（每任务独立）：输入法接管时让路
    "hotkey": 0x70,             # 默认 F1
    "hotkey_mods": 0,           # Alt/Ctrl/Shift/Win 位，0 表示单键
    "hold_key": 0x46,           # 默认 F
    "hold_mods": 0,
    "suppress_vk": 0,           # 按住这个键时本任务不触发（0=不设）
    "suppress_mods": 0,
    "bind_exe": "",             # 只在这个程序在前台时生效
    "app_exe": "",              # 特化应用：只在它位于前台时响应热键；空=默认项
    "show_hud": True,
    # 键盘 / 鼠标
    "key_vk": 0x46,
    "button": "left",
    "lock_pos": False,
    "pos_x": 0,
    "pos_y": 0,
    "interval": 33,
    "random_on": False,
    "rand_min": 166,
    "rand_max": 178,
    "limit": 0,
    "press_ms": 0,
    "scancode": False,
    # 宏
    "macro_file": "",
    "macro_loop": 1,
}


def new_task(kind, used_names=None):
    d = dict(TASK_DEFAULTS)
    d["kind"] = kind
    # 用随机串做 id：连续新建时用时间戳会撞车，卡片会互相覆盖
    d["id"] = "t" + uuid.uuid4().hex[:10]
    base = KIND_NAMES.get(kind, kind)
    n = 1
    names = used_names or set()
    while "%s %d" % (base, n) in names:
        n += 1
    d["name"] = "%s %d" % (base, n)
    if kind == "mouse":
        d["interval"] = 100
        d["trigger"] = "hold"
    if kind == "macro":
        d["trigger"] = "hotkey"
    return d


def _app_key(task):
    """任务的「特化应用」归一化（小写 exe 名）；空串 = 默认项。"""
    return (task.data.get("app_exe") or "").strip().lower()


# ---------------- 执行体 ----------------

class ClickerWorker(threading.Thread):
    """连按键盘 / 连点鼠标的执行体。用绝对时间排拍，不累积漂移。"""

    def __init__(self, data, on_finish=None, log=None):
        super().__init__(daemon=True)
        self.d = dict(data)
        self.on_finish = on_finish
        self.log = log or (lambda m: None)
        self._stop_evt = threading.Event()
        self._pause_evt = threading.Event()
        self._lock = threading.Lock()
        self.count = 0
        self.started_at = 0.0
        self.ended_at = 0.0
        self._stamps = []
        self._iv = []          # 最近每拍的实际间隔（秒），用来看抖
        self._last_tick = 0.0
        self.stopped_by_typing = False

    def stop(self):
        self._stop_evt.set()
        self._pause_evt.clear()

    def toggle_pause(self):
        if self._pause_evt.is_set():
            self._pause_evt.clear()
        else:
            self._pause_evt.set()
        return self._pause_evt.is_set()

    def snapshot(self):
        with self._lock:
            now = time.perf_counter()
            elapsed = (self.ended_at or now) - self.started_at
            window = min(1.0, max(0.15, elapsed))
            recent = [t for t in self._stamps if now - t <= window]
            return {
                "count": self.count,
                "cps": (len(recent) / window) if not self.ended_at else
                       (self.count / max(0.15, elapsed)),
                "elapsed": max(0.0, elapsed),
                "paused": self._pause_evt.is_set(),
                "step": 0,
                "total": 0,
                "current": "",
                "avg_ms": self._avg_ms(),
                "jitter_ms": self._jitter_ms(),
                "samples": len(self._iv),
            }

    def _avg_ms(self):
        if not self._iv:
            return 0.0
        return sum(self._iv) / len(self._iv) * 1000.0

    def _jitter_ms(self):
        n = len(self._iv)
        if n < 2:
            return 0.0
        avg = sum(self._iv) / n
        var = sum((x - avg) ** 2 for x in self._iv) / n
        return (var ** 0.5) * 1000.0

    def _interval(self):
        d = self.d
        if d["random_on"]:
            lo = max(1, min(d["rand_min"], d["rand_max"]))
            hi = max(lo, max(d["rand_min"], d["rand_max"]))
            return random.randint(lo, hi) / 1000.0
        return max(1, d["interval"]) / 1000.0

    @staticmethod
    def _sleep_until(deadline, stop_evt):
        while not stop_evt.is_set():
            remain = deadline - time.perf_counter()
            if remain <= 0:
                return True
            if remain > 0.004:
                stop_evt.wait(remain - 0.002)
            else:
                time.sleep(0)

    def _match_window(self):
        want = (self.d["bind_exe"] or "").strip().lower()
        if not want:
            return True
        return w.foreground_exe().lower() == want

    def _typing_blocked(self):
        """不影响打字：只保护「按住触发」且本任务开了这项。

        输入法处于打字状态（中文输入打开，或组字窗可见）时让路；热键切换任务
        (trigger=hotkey) 不在这里停，否则正在跑的连点会被打断、结束后又突然恢复。
        只看本任务的 typing_guard，没有全局开关。
        """
        d = self.d
        if d.get("trigger") != "hold" or not bool(d.get("typing_guard", True)):
            return False
        try:
            return bool(w.ime_typing_active())
        except Exception:
            return False

    def _fire(self, gap):
        if self._stop_evt.is_set():
            return False
        d = self.d
        want = max(1, d["press_ms"]) / 1000.0 if d["press_ms"] else min(0.002, gap * 0.4)
        hold = min(want, max(0.0005, gap * 0.5))
        sc = bool(d["scancode"])
        if d["kind"] == "key":
            vk = d["key_vk"]
            # 同一个键的「按下→保持→松开」是一整段，多个任务点同一个键时排队，
            # 不然会 down-down-up-up 把后一下吞掉
            with w.key_guard(vk):
                TR.add("fire_down")
                w.press_vk(vk, False, sc)
                try:
                    if hold > 0:
                        self._stop_evt.wait(hold)   # 松开时立刻打断，但 up 照样发
                finally:
                    TR.add("fire_up")
                    w.press_vk(vk, True, sc)
        else:
            btn = d["button"]
            # 拿锁顺序固定：鼠标键 → 光标（宏那边也按这个顺序拿，不会互相卡死）
            lock_pos = bool(d["lock_pos"])
            with w.button_guard(btn):
                cur = w.cursor_guard() if lock_pos else None
                if cur is not None:
                    cur.acquire()
                try:
                    if lock_pos:
                        w.move_to(d["pos_x"], d["pos_y"])
                    TR.add("fire_down")
                    w.mouse_btn_down(btn)
                    try:
                        if hold > 0:
                            self._stop_evt.wait(hold)
                    finally:
                        TR.add("fire_up")
                        w.mouse_btn_up(btn)
                finally:
                    if cur is not None:
                        cur.release()
        return True

    def run(self):
        w.fine_timer_begin()
        w.boost_worker()
        d = self.d
        limit = max(0, d["limit"])
        self.started_at = time.perf_counter()
        next_at = self.started_at
        try:
            while not self._stop_evt.is_set():
                if self._typing_blocked():
                    self.stopped_by_typing = True
                    TR.add("typing_guard_stop")
                    self.log("打字保护：输入法正在打字，「%s」已让路（不影响打字）"
                             % (d.get("name") or "按住任务"))
                    break
                if self._pause_evt.is_set():
                    self._stop_evt.wait(0.05)
                    next_at = time.perf_counter()
                    continue
                if not self._match_window():
                    self._stop_evt.wait(0.12)
                    next_at = time.perf_counter()
                    continue

                gap = self._interval()
                tick = time.perf_counter()
                if self._last_tick:
                    dt = tick - self._last_tick
                    if 0.0002 < dt < 2.0:
                        self._iv.append(dt)
                        if len(self._iv) > 240:
                            self._iv = self._iv[-180:]
                self._last_tick = tick
                if not self._fire(gap):
                    break
                now = time.perf_counter()
                with self._lock:
                    self.count += 1
                    self._stamps.append(now)
                    if len(self._stamps) > 400:
                        del self._stamps[:200]
                    n = self.count
                if limit and n >= limit:
                    break
                next_at += gap
                if next_at < now - 0.05:
                    next_at = now
                self._sleep_until(next_at, self._stop_evt)
        finally:
            self.ended_at = time.perf_counter()
            TR.add("worker_exit")
            w.fine_timer_end()
            if self.on_finish:
                try:
                    self.on_finish()
                except Exception:
                    pass


# ---------------- 任务外壳 ----------------

class Task:
    """一个任务的配置与运行状态。"""

    def __init__(self, data, log=None):
        self.data = dict(TASK_DEFAULTS)
        self.data.update(data or {})
        if not self.data.get("id"):
            # 旧版配置里没有 id，补一个，否则卡片和浮窗会互相覆盖
            self.data["id"] = "t" + uuid.uuid4().hex[:10]
        # 宏任务一律走热键：靠"按住"驱动宏，手一松就断在半路，
        # 还会把按下去没抬起的鼠标键留在按下状态
        if self.data.get("kind") == "macro":
            self.data["trigger"] = "hotkey"
        self.log = log or (lambda m: None)
        self.worker = None
        self.last_count = 0
        self.last_avg_ms = 0.0
        self.last_jitter_ms = 0.0
        self.last_cps = 0.0
        self.last_elapsed = 0.0
        self.steps = None
        self.base_dir = ""
        self.macro_error = ""
        self.load_macro()

    # ---- 属性 ----
    @property
    def kind(self):
        return self.data["kind"]

    @property
    def name(self):
        return self.data["name"] or KIND_NAMES.get(self.kind, self.kind)

    @property
    def running(self):
        """点了停止就算停，不等线程真正退出——浮窗和按钮要立刻跟上。"""
        w = self.worker
        if w is None:
            return False
        try:
            if w._stop_evt.is_set():
                return False
        except Exception:
            pass
        return w.is_alive()

    def snapshot(self):
        if self.worker and self.worker.is_alive():
            return self.worker.snapshot()
        return {"count": self.last_count, "cps": self.last_cps,
                "elapsed": self.last_elapsed, "paused": False,
                "step": 0, "total": len(self.steps or []), "current": "",
                "avg_ms": self.last_avg_ms, "jitter_ms": self.last_jitter_ms,
                "samples": 0}

    # ---- 宏 ----
    def load_macro(self):
        self.steps = None
        self.base_dir = ""
        self.macro_error = ""
        if self.kind != "macro":
            return
        path = (self.data["macro_file"] or "").strip()
        if not path:
            self.macro_error = "未选择宏文件"
            return
        try:
            steps, _meta, base = jzmacro.load_macro(path)
            self.steps = steps
            self.base_dir = base
        except Exception as e:
            self.macro_error = str(e)
            self.log("宏加载失败 %s：%s" % (path, e))

    def macro_lines(self):
        if not self.steps:
            return []
        return jzmacro.describe(self.steps)

    # ---- 启停 ----
    def set_typing_guard(self, on):
        """单任务开关；已经在跑的按住任务也立刻按新值判断。"""
        on = bool(on)
        self.data["typing_guard"] = on
        worker = self.worker
        if worker is not None:
            try:
                worker.d["typing_guard"] = on
            except Exception:
                pass

    def start(self):
        if self.running:
            return False
        TR.add("task_start")
        if self.kind == "macro":
            if not self.steps:
                self.load_macro()
                if not self.steps:
                    return False
            self.worker = jzmacro.MacroRunner(
                self.steps, self.base_dir, self.data["macro_loop"],
                on_finish=self._on_finish, log=self.log)
        else:
            self.worker = ClickerWorker(self.data, on_finish=self._on_finish,
                                        log=self.log)
        self.worker.start()
        return True

    def _on_finish(self):
        try:
            if self.worker:
                snap = self.worker.snapshot()
                self.last_count = snap.get("count", 0)
                self.last_cps = snap.get("cps", 0.0)
                self.last_elapsed = snap.get("elapsed", 0.0)
                self.last_avg_ms = snap.get("avg_ms", 0.0) or 0.0
                self.last_jitter_ms = snap.get("jitter_ms", 0.0) or 0.0
                if self.last_avg_ms:
                    self.log("任务「%s」结束，共 %d 次，实测间隔 %.2f ms（抖动 %.2f）"
                             % (self.name, self.last_count, self.last_avg_ms,
                                self.last_jitter_ms))
                else:
                    self.log("任务「%s」结束，共 %d 次" % (self.name, self.last_count))
        except Exception as e:
            self.log("任务「%s」收尾出错：%r" % (self.name, e))

    def stop(self):
        if self.worker and self.worker.is_alive():
            TR.add("task_stop")
            self.worker.stop()
            return True
        return False

    def toggle(self):
        if self.running:
            self.stop()
            return False
        return self.start()

    def toggle_pause(self):
        if self.worker and self.worker.is_alive():
            return self.worker.toggle_pause()
        return False


# ---------------- 管理器 ----------------

class TaskManager:
    """统一管理所有任务：增删、启停、热键表、长按表。"""

    def __init__(self, tasks_data=None, log=None):
        self.log = log or (lambda m: None)
        self.tasks = []
        for d in (tasks_data or []):
            self.tasks.append(Task(d, log=self.log))
        if not self.tasks:
            self.tasks.append(Task(new_task("key"), log=self.log))

    def to_data(self):
        return [dict(t.data) for t in self.tasks]

    def names(self):
        return set(t.name for t in self.tasks)

    def add(self, kind):
        d = new_task(kind, self.names())
        # 自动避开已被占用的键，免得新建出来就冲突
        used_hot = set(t.data["hotkey"] for t in self.tasks if t.data["hotkey"])
        used_hold = set(t.data["hold_key"] for t in self.tasks if t.data["hold_key"])
        for vk in range(0x70, 0x88):          # F1..F24
            if vk not in used_hot:
                d["hotkey"] = vk
                break
        for vk in range(0x46, 0x5A):          # F..Z
            if vk not in used_hold:
                d["hold_key"] = vk
                break
        t = Task(d, log=self.log)
        self.tasks.append(t)
        return t

    def remove(self, task):
        if task in self.tasks:
            task.stop()
            self.tasks.remove(task)

    def stop_all(self):
        for t in self.tasks:
            t.stop()

    def running_count(self):
        return sum(1 for t in self.tasks if t.running)

    def hotkey_map(self):
        """{hid: (vk, mods)}，hid 用任务序号 + 1。

        同一个组合可以给多个任务共用 —— 按「特化应用」分流：指定了应用的
        优先，没指定的是默认项。只有组合和应用都撞车（比如两个都是默认项，
        或两个都指定同一个应用）才算冲突，后者不生效。
        宏任务一律走热键：它要跑完一整遍，不适合"松开就停"。
        """
        out = {}
        used = {}
        primary = {}
        self.conflicts = []
        for i, t in enumerate(self.tasks):
            if t.data["trigger"] != "hotkey" and t.kind != "macro":
                continue
            vk = t.data["hotkey"]
            if not vk:
                continue
            pair = (vk, int(t.data.get("hotkey_mods") or 0))
            key = (pair, _app_key(t))
            if key in used:
                self.conflicts.append((t, used[key]))
                continue
            used[key] = t
            if pair not in primary:
                primary[pair] = i + 1
        for pair, hid in primary.items():
            out[hid] = pair
        return out

    def resolve_hotkey(self, pair, fg_exe=""):
        """同一个热键组合里，按当前前台应用选出这次该触发的任务。

        规则：前台 exe 正好有特化任务 → 用它；否则用没选应用的默认项；
        两者都没有 → None（这个键在当前应用里不响应）。
        """
        fg = (fg_exe or "").strip().lower()
        exact = None
        default = None
        seen = set()
        for t in self.tasks:
            if t.data["trigger"] != "hotkey" and t.kind != "macro":
                continue
            if not t.data["hotkey"]:
                continue
            if (t.data["hotkey"], int(t.data.get("hotkey_mods") or 0)) != pair:
                continue
            key = _app_key(t)
            if key in seen:
                continue            # 同一个应用重复绑定，靠后的已判冲突
            seen.add(key)
            if key:
                if key == fg and exact is None:
                    exact = t
            elif default is None:
                default = t
        return exact or default

    def hold_keys(self):
        """{vk: [task...]}，所有需要监听按住的任务。

        宏不在此列：靠"按住"驱动宏，手一松宏就断在半路，
        还会把按下去没抬起的鼠标键留在按下状态。
        """
        out = {}
        for t in self.tasks:
            if t.data["trigger"] != "hold" or t.kind == "macro":
                continue
            vk = t.data["hold_key"]
            if vk:
                out.setdefault(vk, []).append(t)
        return out

    def hold_groups(self, vk):
        """{mods: [task...]}：同一个按住键按修饰位分组。"""
        out = {}
        for t in self.tasks:
            if t.data["trigger"] != "hold" or t.kind == "macro":
                continue
            if t.data["hold_key"] != vk:
                continue
            mods = int(t.data.get("hold_mods") or 0)
            out.setdefault(mods, []).append(t)
        return out

    def resolve_hold(self, vk, mods=0, fg_exe=""):
        """按住触发同样按「特化应用」分流：命中特化的只跑特化的，否则跑默认项。"""
        fg = (fg_exe or "").strip().lower()
        group = self.hold_groups(vk).get(int(mods or 0), [])
        exact = [t for t in group if _app_key(t) and _app_key(t) == fg]
        if exact:
            return exact
        return [t for t in group if not _app_key(t)]


class AffinityKeeper(threading.Thread):
    """定期把本进程绑到当前最闲的几个核上，尽量不跟游戏抢。

    只在系统允许的核里挑（有些环境会限制），核数很少时干脆不动，
    免得把本来就紧张的机器绑死。
    """

    def __init__(self, log=None, keep=2, interval=15.0):
        super().__init__(daemon=True)
        self.log = log or (lambda m: None)
        self.keep = keep
        self.interval = interval
        self._stop_evt = threading.Event()
        self.current = 0
        self.cores = []

    def stop(self):
        self._stop_evt.set()

    def run(self):
        if self._stop_evt.wait(2.5):
            return
        while not self._stop_evt.is_set():
            try:
                self._tick()
            except Exception as e:
                self.log("CPU 亲和性调整失败：%r" % (e,))
            if self._stop_evt.wait(self.interval):
                return

    def _tick(self):
        loads = w.core_loads()
        n = len(loads)
        if n <= 2:
            return
        _proc, sysmask = w.get_affinity()
        if not sysmask:
            return
        allowed = [i for i in range(n) if sysmask & (1 << i)]
        if len(allowed) <= 2:
            return
        k = min(self.keep, max(1, len(allowed) - 1))
        best = sorted(allowed, key=lambda i: loads[i])[:k]
        mask = 0
        for i in best:
            mask |= (1 << i)
        if mask != self.current:
            if w.set_affinity(mask):
                self.current = mask
                self.cores = best
                self.log("CPU 绑到核心 %s（当时占用 %s）" % (
                    "+".join(str(i) for i in best),
                    " ".join("%.0f%%" % (loads[i] * 100) for i in best)))
