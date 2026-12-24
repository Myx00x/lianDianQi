# -*- coding: utf-8 -*-
"""开机自启 + 无提示提权。

程序 exe 本身是普通权限（asInvoker），这样被任何程序用 CreateProcess
拉起都不会报 740。真正需要管理员时，走这个计划任务：

    连点器开机自启   （ONLOGON + 最高权限）

它同时干两件事：
  · 登录时把程序以管理员身份拉起来（开机自启）
  · 被别的程序启动时，普通权限实例用 `schtasks /Run` 触发它，
    管理员实例起来后普通实例退出 —— 整个过程不弹 UAC

只有任务还没建好的第一次，才会退回到 ShellExecuteW("runas") 弹一次 UAC。

开关语义：
  · 开启自启 = 任务 ENABLE
  · 关闭自启 = 任务 DISABLE（任务保留，`/Run` 仍可用，提权能力不丢）
"""

import json
import os
import subprocess
import sys
import time

TASK_NAME = "连点器开机自启"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "LianDianQi"
VBS_NAME = "连点器自启.vbs"

_NO_WINDOW = 0x08000000

_status_cache = {"at": 0.0, "val": None}
_state_cache = {"at": 0.0, "val": None}


# ---------------- 基础 ----------------

def target_path():
    """该自启哪个文件：打包后是 exe 本身，源码运行则取 pythonw + 脚本。"""
    if getattr(sys, "frozen", False):
        return sys.executable
    exe = sys.executable or ""
    if exe.lower().endswith("python.exe"):
        alt = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(alt):
            exe = alt
    script = sys.argv[0] if sys.argv and sys.argv[0] else ""
    if script.startswith("-") or not os.path.exists(script):
        return exe
    if exe and script:
        return '"%s" "%s"' % (exe, os.path.abspath(script))
    return exe


def _exe_key(tgt):
    """只取真实文件路径，用来判断任务是不是还指着当前这个 exe。"""
    t = (tgt or "").strip()
    if t.startswith('"'):
        i = t.find('"', 1)
        if i > 0:
            return os.path.normcase(os.path.abspath(t[1:i]))
    return os.path.normcase(os.path.abspath(t)) if t else ""


def _state_path():
    try:
        from .config import config_path
        return os.path.join(os.path.dirname(config_path()), "autostart.json")
    except Exception:
        return os.path.join(os.environ.get("APPDATA", ""),
                            "LianDianQi", "autostart.json")


def _load_state():
    """{enabled: bool, target: str}；读不到就返回空字典。"""
    now = time.time()
    if _state_cache["val"] is not None and now - _state_cache["at"] < 2.0:
        return dict(_state_cache["val"])
    raw = {}
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    _state_cache["val"] = dict(raw)
    _state_cache["at"] = now
    return dict(raw)


def _save_state(st):
    _state_cache["val"] = dict(st)
    _state_cache["at"] = time.time()
    try:
        p = _state_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _run(args):
    try:
        p = subprocess.run(args, capture_output=True, timeout=25,
                           creationflags=_NO_WINDOW)
        out = (p.stdout or b"").decode("gbk", "replace")
        err = (p.stderr or b"").decode("gbk", "replace")
        return p.returncode, (out + err).strip()
    except Exception as e:
        return -1, str(e)


# ---------------- 计划任务 ----------------

def _task_file():
    """计划任务建成后会在系统 Tasks 目录里留一个同名文件。"""
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                        "System32", "Tasks", TASK_NAME)


def _task_exists():
    """只看文件，不调 schtasks —— 状态每 200ms 刷一次，调命令行太贵。"""
    try:
        return os.path.exists(_task_file())
    except Exception:
        return False


def _create_task(tgt):
    """创建/刷新 ONLOGON + 最高权限任务。需要管理员。"""
    tr = tgt if tgt.startswith('"') else '"%s"' % tgt
    return _run(["schtasks", "/Create", "/TN", TASK_NAME,
                 "/TR", tr, "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"])


def _set_enabled(on):
    if not _task_exists():
        return 0, ""
    return _run(["schtasks", "/Change", "/TN", TASK_NAME,
                 "/ENABLE" if on else "/DISABLE"])


def run_elevate_task():
    """普通权限实例调用：让计划任务把管理员实例拉起来。

    普通用户运行自己名下的任务不需要额外权限；任务配置了 HIGHEST，
    拉起来的进程直接是管理员，不弹 UAC。
    """
    if not _task_exists():
        return False
    code, _msg = _run(["schtasks", "/Run", "/TN", TASK_NAME])
    return code == 0


def ensure_elevate_task():
    """管理员实例启动时调用：保证任务存在、指向当前 exe、状态正确。

    返回 (ok, 说明)。失败不阻塞程序启动 —— 大不了下次退回 UAC。
    """
    tgt = target_path()
    if not tgt:
        return False, "取不到程序路径"
    key = _exe_key(tgt)
    st = _load_state()
    exists = _task_exists()

    if not exists:
        # 第一次建：如果之前用 VBS/注册表开过自启，就当成启用
        was_on = bool(st.get("enabled")) or _vbs_exists() or bool(_reg_value())
        code, msg = _create_task(tgt)
        if code != 0:
            return False, msg or "schtasks /Create 失败"
        _set_enabled(was_on)
        st["enabled"] = was_on
    elif st.get("target") != key:
        # exe 被挪过位置：任务里的路径失效，重建
        was_on = bool(st.get("enabled", True))
        code, msg = _create_task(tgt)
        if code != 0:
            return False, msg or "schtasks /Create 失败"
        _set_enabled(was_on)
        st["enabled"] = was_on
    else:
        # 路径没变，只恢复用户选的开/关状态
        enabled = bool(st.get("enabled", True))
        _set_enabled(enabled)
        st["enabled"] = enabled

    st["target"] = key
    _save_state(st)
    _status_cache["val"] = None
    return True, ""


# ---------------- 启动文件夹 / 注册表（兜底） ----------------

def startup_dir():
    return os.path.join(os.environ.get("APPDATA", ""),
                        r"Microsoft\Windows\Start Menu\Programs\Startup")


def vbs_path():
    return os.path.join(startup_dir(), VBS_NAME)


def _vbs_exists():
    p = vbs_path()
    return os.path.exists(p) and os.path.getsize(p) > 0


def _write_vbs(tgt):
    d = startup_dir()
    if not os.path.isdir(d):
        return False, "找不到启动文件夹"
    quoted = tgt.replace('"', '""')
    sh = "WScript" + ".Shell"
    body = (
        "' 登录后无窗口启动连点器\r\n"
        "Set sh = CreateObject(\"%s\")\r\n"
        "sh.Run \"%s\", 0, False\r\n" % (sh, quoted)
    )
    try:
        with open(vbs_path(), "w", encoding="mbcs", errors="replace") as f:
            f.write(body)
        return True, ""
    except Exception as e:
        return False, str(e)


def _drop_vbs():
    p = vbs_path()
    if not os.path.exists(p):
        return True
    try:
        import pathlib
        pathlib.Path(p).unlink()
        return True
    except Exception:
        return False


def _reg_value():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _t = winreg.QueryValueEx(k, RUN_VALUE)
            return v or ""
    except Exception:
        return ""


# ---------------- 对外 ----------------

def status(use_cache=True):
    """返回 (是否已启用, 用的是哪种方式, 说明)。"""
    now = time.time()
    if use_cache and _status_cache["val"] and now - _status_cache["at"] < 3.0:
        return _status_cache["val"]
    if _task_exists():
        st = _load_state()
        if bool(st.get("enabled", True)):
            val = (True, "计划任务", "登录后自动启动，不会弹权限确认")
        else:
            val = (False, "", "自启已关；提权任务保留，被其他程序启动时仍无提示")
    elif _vbs_exists():
        val = (True, "启动文件夹", "登录后会启动，首次会请求一次管理员权限")
    elif _reg_value():
        val = (True, "注册表", "登录后会启动，但可能弹一次权限确认")
    else:
        val = (False, "", "")
    _status_cache["at"] = now
    _status_cache["val"] = val
    return val


def enable():
    """打开自启，返回 (成功, 提示)。"""
    tgt = target_path()
    if not tgt:
        return False, "取不到程序路径，无法设置"

    code, msg = _create_task(tgt)
    if code == 0:
        _set_enabled(True)
        st = _load_state()
        st["enabled"] = True
        st["target"] = _exe_key(tgt)
        _save_state(st)
        _status_cache["val"] = None
        return True, "已加入计划任务，下次登录自动启动（不弹权限确认）"

    # 计划任务建不出来：放进启动文件夹
    ok, why = _write_vbs(tgt)
    if ok:
        st = _load_state()
        st["enabled"] = True
        st["target"] = _exe_key(tgt)
        _save_state(st)
        _status_cache["val"] = None
        return True, ("已放进启动文件夹，下次登录自动启动。\n"
                      "这台机器不让用计划任务，所以登录时会请求一次管理员权限，"
                      "点「是」就行。\n计划任务报错：%s" % (msg or "-")[:100])

    # 再不行退回注册表
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, tgt)
        st = _load_state()
        st["enabled"] = True
        st["target"] = _exe_key(tgt)
        _save_state(st)
        _status_cache["val"] = None
        return True, "已写入注册表启动项（登录时会请求一次管理员权限）"
    except Exception as e:
        return False, "设置失败：%s\n（启动文件夹也失败：%s）" % (e, why[:80])


def disable():
    """关闭自启；计划任务保留但禁用，提权能力不丢。"""
    ok = True
    note = []
    st = _load_state()
    st["enabled"] = False
    _save_state(st)

    if _task_exists():
        code, msg = _set_enabled(False)
        if code != 0:
            ok = False
            note.append("计划任务禁用失败：%s" % msg[:80])
        else:
            note.append("已关闭开机自启（提权任务保留）")

    if _vbs_exists():
        if _drop_vbs():
            note.append("已移除启动文件夹里的自启项")
        else:
            ok = False
            note.append("启动文件夹里的自启项删不掉，请手动删除 " + vbs_path())

    if _reg_value():
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_VALUE)
            note.append("已移除注册表启动项")
        except Exception as e:
            ok = False
            note.append("注册表项删除失败：%s" % e)

    if not note:
        note.append("本来就没开启")
    _status_cache["val"] = None
    return ok, "，".join(note)
