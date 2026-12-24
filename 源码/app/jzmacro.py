# -*- coding: utf-8 -*-
"""金舟连点器宏（.jzs / .jzmacro）的解析与执行。

格式来源（逆向 jzmacro 的 protobuf 定义）：
    ScriptData: 1 version / 2 type / 3 dataList / 4 strext / 5 level
    ActionItem: 1 action / 2 key / 3 withkey / 4-7 ext1..ext4
                8 strext1 / 9 strext2 / 10 loop / 11 sleep / 12 notes

动作编号见 ACT_NAMES。字段含义按实际宏与编辑器代码对齐：
    · 点击的 key 是 MOUSEEVENTF 标志位（2/4 左键按下抬起、6 完整点击、
      8/16 右键、32/64 中键）
    · 移动的 ext1/ext2 是坐标，ext3/ext4 是抖动范围
    · 找图/找色/找字的 ext1..ext4 是搜索区域，key 是相似度，
      loop 是查找次数（0=一直找），sleep 是间隔，strext1 是目标，
      strext2 是 JSON：{"findSuccess":{...},"findFailed":{...}}
"""

import hashlib
import json
import os
import random
import subprocess
import threading
import time
import webbrowser

from . import win32 as w

ACT_NAMES = {
    0: "移动", 1: "点击", 2: "滚轮", 3: "按键", 4: "输入文本", 5: "组合键",
    6: "找图", 7: "找色", 8: "找字", 9: "比色", 10: "等待", 11: "随机等待",
    12: "鼠标回放", 13: "循环", 14: "跳转", 15: "结束", 16: "结束进程",
    17: "打开网页", 18: "打开文件", 19: "关机", 20: "插入宏", 50: "窗口区域",
}

# 本程序能执行的动作
SUPPORTED = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 20}

# withkey 掩码的位序（与金舟一致）：从高位到低位
MOD_BITS = [
    (0x80, 0xA1),   # 右 Shift
    (0x40, 0xA3),   # 右 Ctrl
    (0x20, 0x5C),   # 右 Win
    (0x10, 0xA5),   # 右 Alt
    (0x08, 0xA4),   # 左 Alt
    (0x04, 0x5B),   # 左 Win
    (0x02, 0xA2),   # 左 Ctrl
    (0x01, 0xA0),   # 左 Shift
]


def mod_keys(mask):
    return [vk for bit, vk in MOD_BITS if mask & bit]


# ---------------- protobuf 解析 ----------------

def _pb_varint(d, i):
    r = 0
    s = 0
    while True:
        b = d[i]
        i += 1
        r |= (b & 0x7F) << s
        if not b & 0x80:
            return r, i
        s += 7


def _pb_fields(d):
    i = 0
    out = []
    while i < len(d):
        tag, i = _pb_varint(d, i)
        f, wt = tag >> 3, tag & 7
        if wt == 0:
            v, i = _pb_varint(d, i)
            out.append((f, v))
        elif wt == 2:
            n, i = _pb_varint(d, i)
            out.append((f, d[i:i + n]))
            i += n
        elif wt == 5:
            out.append((f, d[i:i + 4]))
            i += 4
        elif wt == 1:
            out.append((f, d[i:i + 8]))
            i += 8
        else:
            break
    return out


def _pb_str(v):
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else ""


def parse_text(data):
    steps = []
    meta = {}
    for f, v in _pb_fields(data):
        if f == 1:
            meta["version"] = v
        elif f == 2:
            meta["type"] = v
        elif f == 3:
            s = {"act": 0, "key": 0, "withkey": 0, "ext1": 0, "ext2": 0,
                 "ext3": 0, "ext4": 0, "strext1": "", "strext2": "",
                 "loop": 0, "sleep": 0, "notes": ""}
            for af, av in _pb_fields(v):
                if af == 1:
                    s["act"] = av
                elif af == 2:
                    s["key"] = av
                elif af == 3:
                    s["withkey"] = av
                elif af == 4:
                    s["ext1"] = av
                elif af == 5:
                    s["ext2"] = av
                elif af == 6:
                    s["ext3"] = av
                elif af == 7:
                    s["ext4"] = av
                elif af == 8:
                    s["strext1"] = _pb_str(av)
                elif af == 9:
                    s["strext2"] = _pb_str(av)
                elif af == 10:
                    s["loop"] = av
                elif af == 11:
                    s["sleep"] = av
                elif af == 12:
                    s["notes"] = _pb_str(av)
            steps.append(s)
        elif f == 4:
            meta["strext"] = _pb_str(v)
        elif f == 5:
            meta["level"] = v
    return steps, meta


# ---------------- 读取宏文件 ----------------

def _cache_root():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "LianDianQi", "macro_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _unpack_jzs(path):
    """把 .jzs 解到缓存目录（保留图片），返回解包目录。"""
    try:
        st = os.stat(path)
        sig = "%s|%d|%d" % (os.path.abspath(path), st.st_size, int(st.st_mtime))
    except OSError:
        sig = os.path.abspath(path)
    key = hashlib.md5(sig.encode("utf-8")).hexdigest()[:12]
    out = os.path.join(_cache_root(), key)
    marker = os.path.join(out, ".done")
    if os.path.exists(marker):
        return out
    try:
        import py7zr
    except ImportError:
        raise ValueError("缺少解压组件，请先用 7-Zip 解开 .jzs，再选里面的 .jzmacro")
    os.makedirs(out, exist_ok=True)
    with py7zr.SevenZipFile(path) as z:
        z.extractall(path=out)
    with open(marker, "w", encoding="utf-8") as f:
        f.write(os.path.basename(path))
    return out


def load_macro(path):
    """读宏文件，返回 (steps, meta, base_dir)。base_dir 用于解析图片相对路径。"""
    if not path or not os.path.exists(path):
        raise ValueError("宏文件不存在：%s" % path)
    base_dir = os.path.dirname(os.path.abspath(path))
    if path.lower().endswith(".jzs"):
        base_dir = _unpack_jzs(path)
        target = None
        for root, _dirs, files in os.walk(base_dir):
            for fn in files:
                if fn.lower().endswith(".jzmacro"):
                    target = os.path.join(root, fn)
                    break
            if target:
                break
        if not target:
            raise ValueError("这个包里没有 .jzmacro 脚本")
        with open(target, "rb") as f:
            data = f.read()
    else:
        with open(path, "rb") as f:
            data = f.read()
    steps, meta = parse_text(data)
    return steps, meta, base_dir


def resolve_path(base_dir, p):
    """宏里存的图片路径可能是绝对路径，也可能相对包目录。"""
    if not p:
        return ""
    p = p.replace("\\", os.sep).replace("/", os.sep)
    if os.path.isabs(p):
        return p
    cand = os.path.join(base_dir, p)
    if os.path.exists(cand):
        return cand
    # 有些宏存的是包内的扁平文件名
    for root, _dirs, files in os.walk(base_dir):
        for fn in files:
            if fn.lower() == os.path.basename(p).lower():
                return os.path.join(root, fn)
    return cand


def parse_branch(strext2):
    """解析 strext2 里的成功/失败分支配置。"""
    out = {"ok": {}, "fail": {}}
    if not strext2:
        return out
    try:
        obj = json.loads(strext2)
    except Exception:
        return out
    if isinstance(obj, dict):
        ok = obj.get("findSuccess") or {}
        bad = obj.get("findFailed") or {}
        if isinstance(ok, dict):
            out["ok"] = ok
        if isinstance(bad, dict):
            out["fail"] = bad
    return out


# ---------------- 执行 ----------------

class _Pacer:
    """绝对时间表节拍器。

    每个动作登记"这一拍应停留多久"，下一拍的目标时刻 = 上一拍目标 + 停留时长。
    动作本身的执行耗时（发键、移鼠标）会自动从等待里扣掉，所以不会像
    "执行完再 sleep" 那样一拍一拍把误差累起来。

    落后超过 50ms 就重设基准：宁可丢几拍也不补发，补发只会让后面全乱。
    """

    def __init__(self):
        self.next_at = 0.0
        self.late = 0
        self._last = 0.0
        self._iv = []            # 最近的实际拍间隔（秒）

    def reset(self):
        self.next_at = 0.0
        self._last = 0.0
        self._iv = []

    def wait_turn(self, stop_evt):
        """等到本拍该开始的时刻。返回 False 表示中途被停止。"""
        if not self.next_at:
            return True
        while True:
            remain = self.next_at - time.perf_counter()
            if remain <= 0:
                return True
            if remain > 0.003:
                if stop_evt.wait(remain - 0.002):
                    return False
            else:
                # 最后 2 毫秒自旋：系统睡眠的调度精度到不了 1 毫秒以内
                if stop_evt.is_set():
                    return False
                time.sleep(0)      # 让出 GIL，别和同时跑的任务互相拖慢

    def begin(self):
        """记录本拍开始时刻，顺便统计实际间隔。"""
        now = time.perf_counter()
        if self._last:
            dt = now - self._last
            if 0.0002 < dt < 2.0:
                self._iv.append(dt)
                if len(self._iv) > 240:
                    self._iv = self._iv[-180:]
        self._last = now
        return now

    def mark(self, duration_ms):
        """登记这一拍之后的停留时长，推进目标时刻。"""
        d = max(0.0, float(duration_ms or 0)) / 1000.0
        now = time.perf_counter()
        if d <= 0:
            self.next_at = now
            return
        base = self.next_at or now
        target = base + d
        if target < now and (now - target) > 0.05:
            self.late += 1
            target = now + d
        self.next_at = target

    def stats(self):
        """返回 (平均间隔毫秒, 抖动标准差毫秒, 样本数)。"""
        if not self._iv:
            return 0.0, 0.0, 0
        n = len(self._iv)
        avg = sum(self._iv) / n
        var = sum((x - avg) ** 2 for x in self._iv) / n
        return avg * 1000.0, (var ** 0.5) * 1000.0, n


class MacroRunner(threading.Thread):
    """执行一套宏动作。可被随时停止，支持暂停。"""

    def __init__(self, steps, base_dir, loop, on_finish=None, log=None, on_step=None):
        super().__init__(daemon=True)
        self.steps = steps
        self.base_dir = base_dir
        self.loop = max(1, int(loop or 1))
        self.on_finish = on_finish
        self.log = log or (lambda m: None)
        self.on_step = on_step
        self._stop_evt = threading.Event()
        self._pause_evt = threading.Event()
        self._lock = threading.Lock()
        self.count = 0
        self.rounds = 0
        self.skipped = 0
        self.fails = 0
        self.step_index = 0
        self.step_total = len(steps)
        self.current = ""
        self.started_at = 0.0
        self.ended_at = 0.0
        self._loops = {}
        self._sub_cache = {}
        self._sub_depth = 0
        # 记录"按下还没抬起"的键和鼠标键：宏被中途停掉时要把它们抬起来，
        # 否则左键会一直按着不松，鼠标和游戏都会卡住
        self._pressed_mouse = set()
        self._pressed_keys = set()
        # 占着的输入锁（同一个键 / 同一个鼠标键要排队，跨步的按下→抬起也不能放）
        self._held_key_guards = set()
        self._held_btn_guards = set()
        # 上一次「移动」到的坐标：点击步在锁里补回来，免得中途被别的任务挪走
        self._cursor_xy = None
        self._cursor_epoch = -1
        self._end_all = False
        self._found_pos = None
        self.pacer = _Pacer()
        self._diag_said = set()      # 已提示过的识别失败步骤，避免刷屏
        self._ok_said = set()        # 成功分支同理，只说一次
        self.last_find = None
        self._last_got = ""
        self._trace = 0

    # ---- 对外 ----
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
            elapsed = max(0.2, (self.ended_at or now) - self.started_at)
            out = {
                "count": self.count,
                "rounds": self.rounds,
                "cps": self.count / elapsed,
                "step": self.step_index,
                "total": self.step_total,
                "current": self.current,
                "skipped": self.skipped,
                "fails": self.fails,
            }
        avg, sd, n = self.pacer.stats()
        out["avg_ms"] = avg
        out["jitter_ms"] = sd
        out["samples"] = n
        out["late"] = self.pacer.late
        return out

    # ---- 内部 ----
    def _wait(self, ms):
        """高精度等待：大段时间交给系统睡，最后 2 毫秒自旋补足。"""
        ms = max(0, ms)
        if not ms:
            return
        end = time.perf_counter() + ms / 1000.0
        while not self._stop_evt.is_set():
            remain = end - time.perf_counter()
            if remain <= 0:
                return
            if remain > 0.003:
                if self._stop_evt.wait(remain - 0.002):
                    return
            else:
                time.sleep(0)      # 让出 GIL，多任务并跑时别互相空转

    def _jitter(self, v):
        return random.randint(-v, v) if v else 0

    def _sleep_step(self, ms):
        self._wait(ms)

    def _region(self, s):
        """识别区域，裁到屏幕范围内。

        宏里存的是录宏那一刻的绝对坐标；窗口挪了位置它就会越界，
        越界以后抓出来是黑的，识别必然失败，所以这里先夹一下。
        """
        x1, y1, x2, y2 = s["ext1"], s["ext2"], s["ext3"], s["ext4"]
        sw, sh = w.screen_size()
        if x2 <= x1 or y2 <= y1:
            return (0, 0, sw, sh)
        x1 = max(0, min(int(x1), sw - 1))
        y1 = max(0, min(int(y1), sh - 1))
        x2 = max(x1 + 1, min(int(x2), sw))
        y2 = max(y1 + 1, min(int(y2), sh))
        return (x1, y1, x2, y2)

    def _do_find(self, s):
        """找图 / 找色 / 找字 / 比色。返回找到的坐标或 None。"""
        from . import imaging
        act = s["act"]
        region = self._region(s)
        self._last_got = ""
        if act == 6:
            path = resolve_path(self.base_dir, s["strext1"])
            sim = s["key"]
            sim = sim / 100.0 if sim > 1 else (sim or 0.9)
            return imaging.find_image(region, path, max(0.3, min(1.0, sim)))
        if act == 7:
            rgb = imaging.parse_color(s["strext1"])
            tol = s["key"] or 12
            return imaging.find_color(region, rgb, tol)
        if act == 8:
            text = s["strext1"]
            if not text:
                return None
            got = imaging.ocr_text(region)
            self._last_got = got
            if not got:
                # 没有 OCR 结果时退回：把目标当成图片路径试试
                if text.lower().endswith((".png", ".bmp", ".jpg")):
                    p = resolve_path(self.base_dir, text)
                    return imaging.find_image(region, p, 0.85)
                return None
            if imaging.text_hit(text, got):
                return ((region[0] + region[2]) // 2, (region[1] + region[3]) // 2)
            return None
        if act == 9:
            rgb = imaging.parse_color(s["strext1"])
            tol = s["key"] or 12
            ok = imaging.match_color(s["ext1"], s["ext2"], rgb, tol)
            return (s["ext1"], s["ext2"]) if ok else None
        return None

    # ---- 并发输入协调 ----
    def _acquire_key_guard(self, vk):
        vk = int(vk)
        if vk not in self._held_key_guards:
            w.key_guard(vk).acquire()
            self._held_key_guards.add(vk)

    def _release_key_guard(self, vk):
        vk = int(vk)
        if vk in self._held_key_guards:
            self._held_key_guards.discard(vk)
            w.key_guard(vk).release()

    def _acquire_btn_guard(self, btn):
        btn = str(btn)
        if btn not in self._held_btn_guards:
            w.button_guard(btn).acquire()
            self._held_btn_guards.add(btn)

    def _release_btn_guard(self, btn):
        btn = str(btn)
        if btn in self._held_btn_guards:
            self._held_btn_guards.discard(btn)
            w.button_guard(btn).release()

    def _release_guards(self):
        for btn in list(self._held_btn_guards):
            self._release_btn_guard(btn)
        for vk in list(self._held_key_guards):
            self._release_key_guard(vk)

    @staticmethod
    def _mask_buttons(mask):
        """鼠标事件标志里涉及到的按钮名（按固定顺序）。"""
        out = []
        for down, up, btn in ((w.MOUSEEVENTF_LEFTDOWN, w.MOUSEEVENTF_LEFTUP, "left"),
                              (w.MOUSEEVENTF_RIGHTDOWN, w.MOUSEEVENTF_RIGHTUP, "right"),
                              (w.MOUSEEVENTF_MIDDLEDOWN, w.MOUSEEVENTF_MIDDLEUP, "middle")):
            if mask & (down | up):
                out.append(btn)
        return out

    def _apply_mods(self, mask, down):
        for vk in mod_keys(mask):
            if down:
                self._acquire_key_guard(vk)
                w.key_down(vk)
            else:
                try:
                    w.key_up(vk)
                finally:
                    self._release_key_guard(vk)

    def _click_with_mods(self, flag_mask, mod_mask, at=None):
        """点击一下（有坐标时先移过去再按）。

        并发约定：拿锁顺序固定为 修饰键 → 鼠标键 → 光标，和连点任务一致，
        这样谁都不会拿着后一个锁等前一个锁。

        没给坐标时用上一次「移动」步的坐标：光标从那时起没被别人挪过就
        不多挪一次（保持原来的事件序列）；被别人挪过才补移回来。
        """
        implicit = at is None
        if at is None:
            at = self._cursor_xy
        btns = self._mask_buttons(flag_mask)
        if mod_mask:
            self._apply_mods(mod_mask, True)
            time.sleep(0.01)
        got = []
        cur = None
        try:
            for btn in btns:
                g = w.button_guard(btn)
                g.acquire()
                got.append(g)
            if at is not None:
                cur = w.cursor_guard()
                cur.acquire()
                need_move = (not implicit) or self._cursor_epoch != w.cursor_epoch()
                if need_move:
                    w.move_to(at[0], at[1])
                    self._cursor_epoch = w.cursor_epoch()
                    time.sleep(0.008)
            for bit, btn in ((w.MOUSEEVENTF_LEFTDOWN, "left"),
                             (w.MOUSEEVENTF_RIGHTDOWN, "right"),
                             (w.MOUSEEVENTF_MIDDLEDOWN, "middle")):
                if flag_mask & bit:
                    w.mouse_event(bit)
                    self._pressed_mouse.add(btn)
            for bit, btn in ((w.MOUSEEVENTF_LEFTUP, "left"),
                             (w.MOUSEEVENTF_RIGHTUP, "right"),
                             (w.MOUSEEVENTF_MIDDLEUP, "middle")):
                if flag_mask & bit:
                    w.mouse_event(bit)
                    self._pressed_mouse.discard(btn)
        finally:
            if cur is not None:
                cur.release()
            for g in reversed(got):
                g.release()
            if mod_mask:
                time.sleep(0.01)
                self._apply_mods(mod_mask, False)

    def _release_all(self):
        """把还按着的键和鼠标全部抬起来，并放掉占着的输入锁。"""
        for btn in list(self._pressed_mouse):
            try:
                w.mouse_event(w.BTN_UP.get(btn, w.MOUSEEVENTF_LEFTUP))
            except Exception:
                pass
        self._pressed_mouse.clear()
        for vk in list(self._pressed_keys):
            try:
                w.key_event(vk, True)
            except Exception:
                pass
        self._pressed_keys.clear()
        self._release_guards()

    def _click_at(self, x, y, mod_mask=0, double=False):
        self._cursor_xy = (x, y)
        full = w.MOUSEEVENTF_LEFTDOWN | w.MOUSEEVENTF_LEFTUP
        self._click_with_mods(full, mod_mask, at=(x, y))
        if double:
            time.sleep(0.03)
            self._click_with_mods(full, mod_mask)

    def run_step(self, s):
        act = s["act"]
        if act == 0:
            x = s["ext1"] + self._jitter(s["ext3"])
            y = s["ext2"] + self._jitter(s["ext4"])
            w.move_to(x, y)
            self._cursor_xy = (x, y)
            self._cursor_epoch = w.cursor_epoch()
        elif act == 1:
            mask = s["key"] or (w.MOUSEEVENTF_LEFTDOWN | w.MOUSEEVENTF_LEFTUP)
            double = (s["ext1"] == 2 and mask == (w.MOUSEEVENTF_LEFTDOWN | w.MOUSEEVENTF_LEFTUP))
            self._click_with_mods(mask, s["withkey"])
            if double:
                time.sleep(0.03)
                self._click_with_mods(mask, s["withkey"])
        elif act == 2:
            vertical = (s["ext1"] != 0)
            amount = s["key"] or s["ext2"] or 1
            direction = -1 if s["ext3"] else 1
            w.mouse_wheel(amount * 120 * direction, vertical)
        elif act == 3:
            ct = s["ext1"] or 3
            sc = bool(s["withkey"] & 4)
            if ct & 1:
                self._acquire_key_guard(s["key"])
                w.key_event(s["key"], False, sc)
                self._pressed_keys.add(s["key"])
            if ct & 2:
                try:
                    w.key_event(s["key"], True, sc)
                finally:
                    self._release_key_guard(s["key"])
                self._pressed_keys.discard(s["key"])
        elif act == 4:
            times = max(1, s["loop"] or 1)
            for _ in range(times):
                self._type_text(s["strext1"])
        elif act == 5:
            mods = mod_keys(s["withkey"])
            ct = s["ext1"] or 3
            for vk in mods:
                self._acquire_key_guard(vk)
                w.key_down(vk)
            time.sleep(0.01)
            if ct & 1:
                self._acquire_key_guard(s["key"])
                w.key_event(s["key"], False)
                self._pressed_keys.add(s["key"])
            if ct & 2:
                try:
                    w.key_event(s["key"], True)
                finally:
                    self._release_key_guard(s["key"])
                self._pressed_keys.discard(s["key"])
            time.sleep(0.01)
            for vk in reversed(mods):
                try:
                    w.key_up(vk)
                finally:
                    self._release_key_guard(vk)
        elif act == 12:
            self._replay_record(s["strext1"])
        elif act == 20:
            self._play_sub(s["strext1"])
        elif act == 16:
            name = (s["strext1"] or "").strip()
            if name:
                try:
                    if not name.lower().endswith(".exe"):
                        name += ".exe"
                    subprocess.run(["taskkill", "/IM", name, "/F"],
                                   creationflags=0x08000000,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except Exception:
                    pass
        elif act == 17:
            url = (s["strext1"] or "").strip()
            if url:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
        elif act == 18:
            p = resolve_path(self.base_dir, s["strext1"])
            if p and os.path.exists(p):
                try:
                    os.startfile(p)
                except Exception:
                    pass

    def _replay_record(self, data):
        """回放鼠标录制数据。

        金舟的录制类别：1=等待 2=移动 4=点击 8=滚轮 16=键盘。
        数据是 JSON 数组，格式对不上就整段跳过。
        """
        if not data:
            return
        try:
            items = json.loads(data)
        except Exception:
            return
        if not isinstance(items, list):
            return
        for it in items:
            if self._stop_evt.is_set():
                return
            if not isinstance(it, dict):
                continue
            kind = it.get("type") or it.get("action") or 0
            try:
                if kind == 1:
                    self._wait(it.get("time") or it.get("sleep") or 0)
                elif kind == 2:
                    x, y = it.get("x", 0), it.get("y", 0)
                    w.move_to(x, y)
                    self._cursor_xy = (x, y)
                    self._cursor_epoch = w.cursor_epoch()
                elif kind == 4:
                    self._click_with_mods(
                        it.get("key") or
                        (w.MOUSEEVENTF_LEFTDOWN | w.MOUSEEVENTF_LEFTUP), 0)
                elif kind == 8:
                    w.mouse_wheel(it.get("key") or it.get("amount") or 120)
                elif kind == 16:
                    vk = it.get("key") or 0
                    if vk:
                        self._acquire_key_guard(vk)
                        try:
                            w.key_event(vk, False)
                            time.sleep(0.008)
                            w.key_event(vk, True)
                        finally:
                            self._release_key_guard(vk)
            except Exception:
                continue

    def _type_text(self, text):
        """逐字模拟输入；中文这种打不出来的走剪贴板粘贴。"""
        if not text:
            return
        buf = []
        for ch in text:
            if ch == "\n":
                if buf:
                    self._flush_clip("".join(buf))
                    buf = []
                w.tap_key(0x0D)
                continue
            if w.user32.VkKeyScanW(ch) == -1:
                buf.append(ch)
                continue
            if buf:
                self._flush_clip("".join(buf))
                buf = []
            w.type_char(ch)
            time.sleep(0.01)
        if buf:
            self._flush_clip("".join(buf))

    def _flush_clip(self, text):
        """用剪贴板把打不出来的字符粘进去。"""
        try:
            import tkinter as tk
            r = tk.Tk()
            r.withdraw()
            r.clipboard_clear()
            r.clipboard_append(text)
            r.update()
            r.destroy()
            time.sleep(0.03)
            w.key_down(0xA2)
            w.tap_key(0x56)
            w.key_up(0xA2)
            time.sleep(0.05)
        except Exception:
            pass

    def _handle_find(self, s, idx):
        """处理识别类动作，返回 (next_idx, jumped)。"""
        from . import imaging
        act = s["act"]
        capable = True
        why = ""
        if act == 6:
            path = resolve_path(self.base_dir, s["strext1"])
            capable = imaging.has_numpy() and bool(path) and os.path.exists(path)
            why = "图片不存在或缺少图像组件"
        elif act in (7, 9):
            capable = imaging.has_numpy()
            why = "缺少图像组件"
        elif act == 8:
            capable = imaging.ocr_available()
            why = "系统文字识别不可用"
            if not capable:
                p = resolve_path(self.base_dir, s["strext1"])
                if p.lower().endswith((".png", ".bmp", ".jpg")) and os.path.exists(p):
                    capable = imaging.has_numpy()
                    why = ""
        if not capable:
            # 能力不足时按"识别成功"继续，免得整套宏卡死在这一步
            with self._lock:
                self.skipped += 1
            self.log("第 %d 步（%s）跳过：%s，已按识别成功继续" % (
                idx + 1, ACT_NAMES.get(act, act), why))
            return idx + 1, True

        branch = parse_branch(s["strext2"])
        ok_cfg = branch["ok"]
        bad_cfg = branch["fail"]
        region = self._region(s)
        tries = s["loop"] or 0
        gap = max(80, s["sleep"] or 150)
        # loop=0 表示"一直找"：给 6 秒预算，找不到就走失败分支，
        # 免得整套宏永远卡在这一步（按停止随时能中断）
        deadline = time.perf_counter() + (6.0 if not tries else 600.0)
        pos = None
        attempt = 0
        while not self._stop_evt.is_set():
            pos = self._do_find(s)
            if pos:
                break
            attempt += 1
            if tries and attempt >= tries:
                break
            if time.perf_counter() > deadline:
                self.log("第 %d 步查找超时，转失败分支" % (idx + 1))
                break
            self._wait(gap)
            if self._stop_evt.is_set():
                break
        if self._stop_evt.is_set():
            return idx + 1, False

        if pos:
            self._found_pos = pos
            self.last_find = {
                "idx": idx + 1, "act": act, "want": s["strext1"],
                "got": self._last_got, "region": region, "ok": True,
            }
            act_type = ok_cfg.get("actType", 1) or 1
            mod = 0
            if act_type in (1, 2, 3, 4):
                x, y = pos
                if act_type == 1:
                    self._click_at(x, y, mod)
                elif act_type == 2:
                    # 移过去 + 按下是原子的；按下的按钮锁一直占到后续的「抬起」步
                    self._acquire_btn_guard("left")
                    with w.cursor_guard():
                        w.move_to(x, y)
                        self._cursor_epoch = w.cursor_epoch()
                        w.mouse_event(w.MOUSEEVENTF_LEFTDOWN)
                    self._pressed_mouse.add("left")
                    self._cursor_xy = (x, y)
                elif act_type == 3:
                    with w.cursor_guard():
                        w.move_to(x, y)
                        self._cursor_epoch = w.cursor_epoch()
                    w.mouse_event(w.MOUSEEVENTF_LEFTUP)
                    self._pressed_mouse.discard("left")
                    self._release_btn_guard("left")
                    self._cursor_xy = (x, y)
                elif act_type == 4:
                    self._click_at(x, y, mod, double=True)
            nxt_idx, jumped = self._jump(idx, ok_cfg, len(self.steps))
            if ok_cfg.get("jumpType") == 1:
                self._end_all = True
            if idx not in self._ok_said:
                self._ok_said.add(idx)
                self.log("第 %d 步 %s「%s」→ 找到了，走成功分支 → 下一步第 %d 步" % (
                    idx + 1, ACT_NAMES.get(act, "识别"), s["strext1"],
                    nxt_idx + 1))
            return nxt_idx, jumped
        # 未找到：把"实际看到了什么"记下来，否则用户只能看到宏在原地打转
        with self._lock:
            self.fails += 1
        nxt_idx, jumped = self._jump(idx, bad_cfg, len(self.steps))
        if bad_cfg.get("jumpType") == 1:
            self._end_all = True
        if idx not in self._diag_said:
            self._diag_said.add(idx)
            self.log("%s → 走失败分支 → 第 %d 步" % (
                self._why_missed(s, idx, region), nxt_idx + 1))
        self.last_find = {
            "idx": idx + 1, "act": act, "want": s["strext1"],
            "got": self._last_got, "region": region, "ok": False,
        }
        wait_ms = bad_cfg.get("nSleep", 0) or 0
        if wait_ms:
            self._wait(wait_ms)
        return nxt_idx, jumped

    def _why_missed(self, s, idx, region):
        """把识别失败的原因说清楚，方便用户自己判断是坐标歪了还是识别坏了。"""
        act = s["act"]
        name = ACT_NAMES.get(act, "识别")
        want = s["strext1"]
        area = "(%d,%d)-(%d,%d)" % tuple(region)
        if act == 8:
            got = (self._last_got or "").strip()
            if not got:
                return ("第 %d 步 找字「%s」失败：区域 %s 里没认出任何文字"
                        "（字太小、区域偏了，或画面被遮挡）" % (idx + 1, want, area))
            return ("第 %d 步 找字「%s」失败：区域 %s 实际认出的是「%s」"
                    "（坐标可能偏了，或当前界面不对）" % (idx + 1, want, area, got))
        if act == 6:
            path = resolve_path(self.base_dir, want)
            if not os.path.exists(path):
                return "第 %d 步 找图失败：图片文件不存在 %s" % (idx + 1, path)
            return ("第 %d 步 找图「%s」失败：区域 %s 里没找到这张图"
                    "（相似度门槛 %.2f，可放宽，也可能画面变了）"
                    % (idx + 1, os.path.basename(want), area,
                       (s["key"] / 100.0 if s["key"] > 1 else (s["key"] or 0.9))))
        if act == 7:
            return "第 %d 步 找色失败：区域 %s 里没有颜色 %s" % (
                idx + 1, area, want)
        if act == 9:
            return "第 %d 步 比色失败：点 (%d,%d) 不是颜色 %s" % (
                idx + 1, s["ext1"], s["ext2"], want)
        return "第 %d 步 %s 失败：区域 %s" % (idx + 1, name, area)

    def _jump(self, idx, cfg, total):
        """按分支配置决定下一步。返回 (next_idx, 是否跳转)。

        分支里的 jumpStep 存的是 0 基下标：编辑器里选"第 N 步"，保存时存 N-1。
        所以 0 是第 1 步（不是"没设"），落点不能再减 1 —— 减了会少走一步，
        典型症状是"该去第 8 步却落在第 7 步"，然后一路循环回开头。
        """
        jt = cfg.get("jumpType", 0)
        js = cfg.get("jumpStep", 0) or 0
        if jt == 0:
            return idx + 1, True
        if jt == 1:
            return total, True
        if jt == 2:
            return 0, True
        if jt == 3:
            if js < 0:
                return 0, True
            if js >= total:
                return total, True
            return js, True
        return idx + 1, True

    def _run_steps(self, steps):
        """执行一串动作，直到跑完、遇到结束或被停止。

        时间以绝对时间表推进：每拍开始前先等到目标时刻，动作执行完只登记
        "这一拍停留多久"，不在这里再睡一遍。这样动作本身的耗时就从等待里
        扣掉了，不会越跑越慢。
        """
        loops = {}
        idx = 0
        guard = 0
        total = len(steps)
        while idx < total and not self._stop_evt.is_set():
            while self._pause_evt.is_set() and not self._stop_evt.is_set():
                self._stop_evt.wait(0.04)
            if self._stop_evt.is_set():
                break
            guard += 1
            if guard > 500000:
                self.log("宏执行次数超限，已中止（可能是循环写成了死环）")
                break

            # 等到这一拍该开始的时刻再动手
            if not self.pacer.wait_turn(self._stop_evt):
                break
            self.pacer.begin()

            s = steps[idx]
            act = s["act"]
            with self._lock:
                self.step_index = idx + 1
                self.current = ACT_NAMES.get(act, "动作%d" % act)
            if self.on_step:
                try:
                    self.on_step(idx, s)
                except Exception:
                    pass

            # 头 30 步记进日志：宏如果走成了死循环，一眼就能看出来
            self._trace += 1
            if self._trace <= 30:
                self.log("  第 %d 步 %s%s" % (
                    idx + 1, ACT_NAMES.get(act, "动作%d" % act),
                    (" · " + (s["strext1"] or "")[:16]) if s["strext1"] else ""))

            nxt = idx + 1
            dur = s["sleep"]

            if act == 15:
                with self._lock:
                    self.count += 1
                self.pacer.mark(dur)
                break
            if act == 13:
                # 循环：ext1 = 循环体起始步（0 基），loop = 次数（0 表示一直循环），
                # ext2 = 循环结束后的去向（0 继续 / 1 结束全部 / 2 回开头 / 3 跳到 ext3）
                times = s["loop"]
                done = loops.get(idx, 0)
                if times <= 0 or done + 1 < times:
                    loops[idx] = done + 1
                    target = s["ext1"]
                    if 0 <= target < total:
                        nxt = target
                else:
                    loops.pop(idx, None)
                    end_mode = s["ext2"]
                    if end_mode == 1:
                        nxt = total
                        self._end_all = True
                    elif end_mode == 2:
                        nxt = 0
                    elif end_mode == 3:
                        t = s["ext3"]
                        nxt = t if 0 <= t < total else idx + 1
            elif act == 14:
                # 跳转：ext1 是 0 基的目标步号，0 就是第 1 步
                target = s["ext1"]
                nxt = target if 0 <= target < total else total
            elif act in (6, 7, 8, 9):
                nxt, _ = self._handle_find(s, idx)
                with self._lock:
                    self.count += 1
            elif act in (10, 11):
                if act == 10:
                    ms = s["ext1"] or s["sleep"] or 0
                else:
                    lo = min(s["ext1"], s["ext2"])
                    hi = max(s["ext1"], s["ext2"])
                    ms = random.randint(lo, hi) if hi > lo else lo
                # 等待动作本身就是这一拍的全部内容
                dur = ms
                with self._lock:
                    self.count += 1
            elif act not in SUPPORTED:
                with self._lock:
                    self.skipped += 1
            else:
                try:
                    self.run_step(s)
                except Exception as e:
                    self.log("动作 %d 执行出错：%s" % (idx + 1, e))
                with self._lock:
                    self.count += 1

            self.pacer.mark(dur)
            idx = nxt

    def _play_sub(self, rel_path):
        """act=20（界面上叫"视频回放"）：实际是嵌套调用包里的另一个宏。"""
        if not rel_path or self._sub_depth >= 4:
            return
        if rel_path not in self._sub_cache:
            p = resolve_path(self.base_dir, rel_path)
            try:
                self._sub_cache[rel_path] = load_macro(p)[0]
            except Exception as e:
                self.log("子宏加载失败 %s：%s" % (rel_path, e))
                self._sub_cache[rel_path] = None
        sub = self._sub_cache.get(rel_path)
        if not sub:
            return
        self._sub_depth += 1
        try:
            self._run_steps(sub)
        finally:
            self._sub_depth -= 1

    def run(self):
        w.fine_timer_begin()
        w.boost_worker()
        self.started_at = time.perf_counter()
        try:
            for _ in range(self.loop):
                if self._stop_evt.is_set():
                    break
                self._trace = 0
                self._run_steps(self.steps)
                with self._lock:
                    self.rounds += 1
                if self._end_all:
                    break
        finally:
            self._release_all()
            self.ended_at = time.perf_counter()
            w.fine_timer_end()
            if self.on_finish:
                try:
                    self.on_finish()
                except Exception:
                    pass


def describe(steps):
    """把动作列表转成可读文本，用于界面预览。"""
    out = []
    for i, s in enumerate(steps):
        name = ACT_NAMES.get(s["act"], "动作%d" % s["act"])
        bits = []
        a = s["act"]
        if a == 0:
            bits.append("(%d, %d)" % (s["ext1"], s["ext2"]))
        elif a == 1:
            m = s["key"]
            btn = "左键" if m in (2, 4, 6) else ("右键" if m in (8, 16, 24) else
                                                ("中键" if m in (32, 64, 96) else "键%d" % m))
            bits.append(btn)
        elif a == 2:
            bits.append("%s %d 格" % ("垂直" if s["ext1"] else "水平", s["key"] or s["ext2"]))
        elif a in (3, 5):
            bits.append("VK %d" % s["key"])
        elif a == 4:
            bits.append("「%s」" % s["strext1"][:12])
        elif a in (6, 7, 8, 9):
            bits.append("「%s」于 (%d,%d)-(%d,%d)" % (
                os.path.basename(s["strext1"])[:16] if s["act"] == 6 else s["strext1"][:12],
                s["ext1"], s["ext2"], s["ext3"], s["ext4"]))
        elif a == 10:
            bits.append("%d ms" % (s["ext1"] or s["sleep"]))
        elif a == 11:
            bits.append("%d~%d ms" % (min(s["ext1"], s["ext2"]), max(s["ext1"], s["ext2"])))
        elif a == 13:
            bits.append("回第 %d 步 ×%s" % (
                s["ext1"] + 1, "无限" if s["loop"] <= 0 else s["loop"]))
            if s["ext2"] == 1:
                bits.append("后结束")
            elif s["ext2"] == 2:
                bits.append("后回第 1 步")
            elif s["ext2"] == 3:
                bits.append("后去第 %d 步" % (s["ext3"] + 1))
        elif a == 14:
            bits.append("到第 %d 步" % (s["ext1"] + 1))
        elif a == 17:
            bits.append(s["strext1"][:24])
        elif a == 18:
            bits.append(os.path.basename(s["strext1"])[:24])
        elif a == 16:
            bits.append(s["strext1"][:20])
        elif a == 20:
            bits.append("「%s」" % os.path.basename(s["strext1"])[:24])
        if s["sleep"] and a not in (10, 11, 13, 14, 15):
            bits.append("等 %dms" % s["sleep"])
        out.append("%2d. %-6s %s" % (i + 1, name, " ".join(bits)))
    return out


def selfcheck(steps, base_dir, shot_dir=None, only_idx=None):
    """把宏里的识别动作各跑一次，返回逐条结果。

    用户点「测试识别」就看这个：不跑动作、不发按键，只截图 + 识别，
    告诉他每一步看到的是什么、到底是不是识别坏了。
    """
    from . import imaging

    out = []
    for i, s in enumerate(steps):
        if s["act"] not in (6, 7, 8, 9):
            continue
        if only_idx is not None and i != only_idx:
            continue
        region = _clamp_region(s)
        item = {
            "idx": i + 1,
            "act": s["act"],
            "name": ACT_NAMES.get(s["act"], "识别"),
            "want": s["strext1"],
            "region": region,
            "got": "",
            "ok": False,
            "note": "",
            "shot": "",
            "similarity": None,
        }
        try:
            arr = imaging.grab(*region)
        except Exception as e:
            item["note"] = "截图失败：%s" % e
            out.append(item)
            continue
        if arr is None:
            item["note"] = "这块区域截不到图（可能在屏幕外）"
            out.append(item)
            continue
        if shot_dir and imaging.Image is not None:
            try:
                os.makedirs(shot_dir, exist_ok=True)
                fn = os.path.join(shot_dir, "第%02d步_%s.png" % (i + 1, item["name"]))
                imaging.Image.fromarray(arr).save(fn)
                item["shot"] = fn
            except Exception:
                pass
        try:
            if s["act"] == 8:
                item["got"] = imaging.ocr_text(region)
                item["ok"] = imaging.text_hit(s["strext1"], item["got"])
                if not item["got"]:
                    item["note"] = "没认出任何文字"
                elif not item["ok"]:
                    item["note"] = "认出了字，但不是要找的那串"
                else:
                    item["note"] = "找到了"
            elif s["act"] == 6:
                pth = resolve_path(base_dir, s["strext1"])
                if not os.path.exists(pth):
                    item["note"] = "图片文件不存在"
                else:
                    sim = s["key"] / 100.0 if s["key"] > 1 else (s["key"] or 0.9)
                    pos = imaging.find_image(region, pth, max(0.3, sim))
                    item["ok"] = bool(pos)
                    item["note"] = ("在 (%d, %d) 找到" % pos) if pos else \
                        "没找到（门槛 %.2f，可放宽到 0.8 试试）" % sim
            elif s["act"] == 7:
                rgb = imaging.parse_color(s["strext1"])
                pos = imaging.find_color(region, rgb, s["key"] or 12)
                item["ok"] = bool(pos)
                item["note"] = ("在 (%d, %d) 找到" % pos) if pos else "区域里没有这个颜色"
            elif s["act"] == 9:
                rgb = imaging.parse_color(s["strext1"])
                ok = imaging.match_color(s["ext1"], s["ext2"], rgb, s["key"] or 12)
                item["ok"] = ok
                item["note"] = "颜色一致" if ok else "颜色不一致"
        except Exception as e:
            item["note"] = "识别出错：%s" % e
        out.append(item)
    return out


def _clamp_region(s):
    """和 MacroRunner._region 一样的裁剪逻辑，供自检用。"""
    from . import win32 as _w
    x1, y1, x2, y2 = s["ext1"], s["ext2"], s["ext3"], s["ext4"]
    sw, sh = _w.screen_size()
    if x2 <= x1 or y2 <= y1:
        return (0, 0, sw, sh)
    x1 = max(0, min(int(x1), sw - 1))
    y1 = max(0, min(int(y1), sh - 1))
    x2 = max(x1 + 1, min(int(x2), sw))
    y2 = max(y1 + 1, min(int(y2), sh))
    return (x1, y1, x2, y2)
