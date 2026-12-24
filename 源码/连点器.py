# -*- coding: utf-8 -*-
"""连点器 · 程序入口。

权限策略（和金舟一致）：
  1. exe 本身是「普通权限」启动（asInvoker）—— 这样开机自启、被别的程序
     用 CreateProcess 拉起时都能正常起来，不会直接报 740。
  2. 起来后先看自己是不是管理员；不是的话，优先让「计划任务（最高权限）」
     把自己拉起来，整个过程不弹 UAC。
  3. 只有计划任务还没建好时，才用 ShellExecuteW("runas") 弹一次 UAC。
  4. 管理员实例负责创建 / 维护那个计划任务，之后开机和再被启动都无感。

单实例用命名互斥量，不再靠窗口标题 —— 标题里带版本号，一升级就失效。
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

MUTEX_NAME = "Local\\LianDianQi_Single_v2"
WINDOW_PREFIX = "连点器 v"
ERROR_ALREADY_EXISTS = 183


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _boot_log(msg):
    """界面还没起来时也能留痕，方便查启动阶段的问题。"""
    try:
        p = os.path.join(_base_dir(), "run.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _message(text, title="连点器"):
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MessageBoxW(None, text, title, 0x10)     # MB_ICONERROR
    except Exception:
        pass


def _relaunch_as_admin():
    """返回 ShellExecuteW 的返回值：>32 表示已成功发起。"""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = (wt.HWND, wt.LPCWSTR, wt.LPCWSTR,
                                      wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int)
    shell32.ShellExecuteW.restype = ctypes.c_ssize_t
    exe = sys.executable
    if getattr(sys, "frozen", False):
        args = sys.argv[1:]
    else:
        args = [os.path.abspath(__file__)] + sys.argv[1:]
    params = " ".join('"%s"' % a for a in args)
    try:
        return shell32.ShellExecuteW(None, "runas", exe, params, _base_dir(), 1)
    except Exception as e:
        _boot_log("提权异常：%s" % e)
        return 0


# ---------------- 单实例 ----------------

def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = (wt.LPVOID, wt.BOOL, wt.LPCWSTR)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.OpenMutexW.argtypes = (wt.DWORD, wt.BOOL, wt.LPCWSTR)
    k32.OpenMutexW.restype = wt.HANDLE
    k32.CloseHandle.argtypes = (wt.HANDLE,)
    k32.CloseHandle.restype = wt.BOOL
    return k32


def _create_single():
    """管理员实例调用：拿到句柄说明自己是唯一实例，返回 None 表示已有一个。"""
    try:
        k32 = _kernel32()
        h = k32.CreateMutexW(None, False, MUTEX_NAME)
        if not h:
            return ctypes.c_void_p(1)       # 建不出来就不挡启动
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(h)
            return None
        return h
    except Exception:
        return ctypes.c_void_p(1)


def _admin_instance_running():
    """普通权限实例调用：判断是否已经有管理员实例在跑。"""
    try:
        k32 = _kernel32()
        h = k32.OpenMutexW(0x00100000, False, MUTEX_NAME)   # SYNCHRONIZE
        if h:
            k32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


def _activate_existing():
    """把已经在跑的窗口叫到前面来。标题按前缀匹配，不写死版本号。"""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.EnumWindows.restype = wt.BOOL
        user32.IsWindowVisible.argtypes = (wt.HWND,)
        user32.IsWindowVisible.restype = wt.BOOL
        user32.GetWindowTextLengthW.argtypes = (wt.HWND,)
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.ShowWindow.argtypes = (wt.HWND, ctypes.c_int)
        user32.ShowWindow.restype = wt.BOOL
        user32.SetForegroundWindow.argtypes = (wt.HWND,)
        user32.SetForegroundWindow.restype = wt.BOOL
        found = []

        PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        @PROC
        def cb(hwnd, _lparam):
            # 不要过滤不可见窗口：点叉收进托盘后窗口是隐藏的，
            # 但双击 exe 仍然要能把它叫回来。
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(WINDOW_PREFIX):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows.argtypes = (PROC, wt.LPARAM)
        user32.EnumWindows(cb, 0)
        if found:
            user32.ShowWindow(found[0], 9)          # SW_RESTORE
            user32.SetForegroundWindow(found[0])
            return True
    except Exception:
        pass
    return False


def main():
    import threading

    # 默认 5ms 的 GIL 切换间隔对键盘钩子太粗：主线程一忙，松开事件
    # 就可能晚几毫秒才轮到钩子线程处理，连点会多打一下。降到 1ms。
    try:
        sys.setswitchinterval(0.001)
    except Exception:
        pass

    def _hook_exc(exc_type, exc, tb):
        import traceback
        _boot_log("未捕获异常：\n" + "".join(
            traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = _hook_exc

    def _hook_thread(args):
        _boot_log("线程异常：%r" % (args.exc_value,))

    threading.excepthook = _hook_thread

    sys.path.insert(0, _base_dir())
    _boot_log("启动 frozen=%s admin=%s exe=%s" % (
        bool(getattr(sys, "frozen", False)),
        "是" if _is_admin() else "否",
        sys.executable))

    # ---- 普通权限：先想办法变成管理员，自己不继续跑 ----
    if not _is_admin() and "--no-elevate" not in sys.argv:
        if _admin_instance_running():
            _activate_existing()
            _boot_log("已有管理员实例，激活后退出")
            return

        from app import autostart
        if autostart.run_elevate_task():
            # schtasks /Run 是异步的：等管理员实例把互斥量建出来。
            # PyInstaller 单文件解压要一两秒，这里给 4 秒。
            for _ in range(40):
                time.sleep(0.1)
                if _admin_instance_running():
                    _boot_log("已通过计划任务拉起管理员实例")
                    return
            _boot_log("计划任务已发起，但没等到管理员实例，回退 UAC")

        code = _relaunch_as_admin()
        _boot_log("计划任务不可用，改用 UAC 提权 ShellExecuteW=%s" % code)
        if code > 32:
            return

        _boot_log("提权失败，程序未启动")
        _message("连点器需要管理员权限才能把按键送进游戏。\n\n"
                 "刚才的权限请求被取消，程序没有启动。\n"
                 "请重新打开，并在系统弹窗里点「是」。")
        return

    # ---- 管理员：单实例 + 维护提权任务 ----
    held = None
    if _is_admin():
        held = _create_single()
        if held is None:
            _activate_existing()
            _boot_log("已有实例在运行，激活后退出")
            return
        try:
            from app import autostart
            ok, why = autostart.ensure_elevate_task()
            _boot_log("提权任务检查：%s %s" % (
                "成功" if ok else "失败", (why or "")[:160]))
        except Exception as e:
            _boot_log("提权任务检查异常：%r" % (e,))

    try:
        from app.ui import App
        App().run()
    except Exception:
        import traceback
        _boot_log("启动/运行出错：\n" + traceback.format_exc())
        raise
    _boot_log("主循环结束")


if __name__ == "__main__":
    main()
