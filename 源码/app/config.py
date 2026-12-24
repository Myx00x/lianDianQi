# -*- coding: utf-8 -*-
"""配置读写 + 旧版（v1 单任务）配置自动迁移。"""

import json
import os
import sys
import time

APP_NAME = "连点器"
APP_VER = "2.3.19"

GLOBAL_DEFAULTS = {
    "hud": True,
    "hud_corner": 3,          # 0 左上 / 1 右上 / 2 左下 / 3 右下
    "hud_click_through": True,
    "refocus": True,          # 开始连点时把焦点还给上一个窗口
    "scancode": False,        # 发键走扫描码（个别游戏只认这个）
    "char_input": "key",      # 抑制键下的字符输入：key/wm/unicode
    "cpu_spread": True,       # 自动绑到最闲的核心，别跟游戏抢
    "start_minimized": False,
    "jz_guard": True,         # 金舟崩了自动拉起（只在异常退出时）
    "jz_exe": "",             # 金舟主程序路径，空=自动找
    "stop_hotkey": 0x7B,      # 急停键：按一下立刻停掉所有任务（0=不设）
    "stop_mods": 2,           # 默认 Ctrl+F12，单 F12 容易被别的程序占用
    "pause_hotkey": 0x7A,     # 全局暂停键：按一下停掉所有宏并锁定，再按一下恢复
    "pause_mods": 2,          # 默认 Ctrl+F11（和急停 Ctrl+F12 相邻，好记）
    "kill_hotkey": 0x06,      # 金舟救急：侧键5（前进键）瞬间强杀金舟并重启
    "kill_mods": 0,           # 侧键不配修饰键
    "app_pick_hotkey": 0x28,  # 「特化应用」弹窗里：切到目标窗口按一下 = 选中它
    "app_pick_mods": 0,       # 默认 ↓，只在弹窗打开期间占用
}

LOG_PATH = None


def base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config_path():
    base = base_dir()
    if os.access(base, os.W_OK):
        return os.path.join(base, "config.json")
    d = os.path.join(os.environ.get("APPDATA", base), "LianDianQi")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "config.json")


def log(msg):
    """记一行运行日志，出问题时好对照。"""
    global LOG_PATH
    try:
        if LOG_PATH is None:
            LOG_PATH = os.path.join(os.path.dirname(config_path()), "run.log")
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 300 * 1024:
                os.remove(LOG_PATH)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _migrate_v1(raw):
    """旧版是单任务配置（有 mode 字段），转成一个任务。"""
    kind = raw.get("mode", "key")
    if kind not in ("key", "mouse", "macro"):
        kind = "key"
    task = {
        "kind": kind,
        "name": {"key": "连按键盘 1", "mouse": "连点鼠标 1", "macro": "跑宏 1"}[kind],
        "trigger": raw.get("trigger", "toggle"),
        "hotkey": raw.get("hotkey_vk", 0x70),
        "hold_key": raw.get("hold_vk", 0x46),
        "bind_exe": raw.get("bind_exe", ""),
        "show_hud": raw.get("show_hud", True),
        "key_vk": raw.get("key_vk", 0x46),
        "button": raw.get("mouse_button", "left"),
        "lock_pos": raw.get("lock_pos", False),
        "pos_x": raw.get("pos_x", 0),
        "pos_y": raw.get("pos_y", 0),
        "interval": raw.get("interval", 33),
        "random_on": raw.get("random_on", False),
        "rand_min": raw.get("rand_min", 166),
        "rand_max": raw.get("rand_max", 178),
        "limit": raw.get("limit", 0),
        "press_ms": raw.get("hold", 0),
        "scancode": raw.get("scancode", False),
        "macro_file": raw.get("macro_file", ""),
        "macro_loop": raw.get("macro_loop", 1),
    }
    if task["trigger"] == "toggle":
        task["trigger"] = "hotkey"
    g = {
        "hud": raw.get("show_hud", True),
        "hud_corner": raw.get("hud_corner", 3),
        "hud_click_through": raw.get("hud_click_through", True),
        "refocus": True,
        "scancode": raw.get("scancode", False),
        "start_minimized": False,
    }
    return {"version": 2, "global": g, "tasks": [task]}


class Config:
    def __init__(self):
        self.path = config_path()
        self.global_ = dict(GLOBAL_DEFAULTS)
        self.tasks = []
        self.load()

    def load(self):
        raw = None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            return
        if "tasks" in raw:
            g = raw.get("global") or {}
            for k, v in GLOBAL_DEFAULTS.items():
                if k in g and isinstance(g[k], type(v)):
                    self.global_[k] = g[k]
                elif k in g and isinstance(v, int) and isinstance(g[k], (int, float)):
                    self.global_[k] = int(g[k])
            self.tasks = raw.get("tasks") or []
        elif "mode" in raw:
            migrated = _migrate_v1(raw)
            self.global_.update(migrated["global"])
            self.tasks = migrated["tasks"]
            log("已把旧版配置迁移为多任务格式")

    def save(self, tasks_data):
        data = {"version": 2, "global": self.global_, "tasks": tasks_data}
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log("配置保存失败：%s" % e)

    def __getitem__(self, k):
        return self.global_.get(k, GLOBAL_DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.global_[k] = v
