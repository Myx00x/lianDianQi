# -*- coding: utf-8 -*-
"""金舟守护：JZMouseClick.exe 崩了就重新拉起。

判断"崩了"靠退出码，不靠"进程没了"——
用户手动关掉金舟时退出码是 0，不会被拉起；
只有异常退出（0xC0000409 之类）才重启。

用户明确要求：不弹窗、不置顶、不切连点器的页面，
所以这里只做后台线程，任何界面动作都不做。
"""

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes as wt

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
SYNCHRONIZE = 0x00100000
MAX_PATH = 260

# 用户自己关窗口/关进程时可能出现，别当成崩溃
NORMAL_CODES = {0, 0xC000013A}

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = (wt.HANDLE, ctypes.c_void_p)
kernel32.Process32FirstW.restype = wt.BOOL
kernel32.Process32NextW.argtypes = (wt.HANDLE, ctypes.c_void_p)
kernel32.Process32NextW.restype = wt.BOOL
kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.GetExitCodeProcess.argtypes = (wt.HANDLE, ctypes.POINTER(wt.DWORD))
kernel32.GetExitCodeProcess.restype = wt.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = (
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = (wt.HANDLE,)
kernel32.CloseHandle.restype = wt.BOOL
kernel32.TerminateProcess.argtypes = (wt.HANDLE, wt.UINT)
kernel32.TerminateProcess.restype = wt.BOOL


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * MAX_PATH),
    ]


EXE_NAME = "JZMouseClick.exe"
DEFAULT_EXE = os.path.join(
    os.environ.get("APPDATA", ""), "jinzhousoft", "JZMouseClick", EXE_NAME)


def _snapshot():
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return None
    return snap


def _iter_entries():
    """只比 exe 名，不碰 OpenProcess，轮询开销小。"""
    snap = _snapshot()
    if not snap:
        return
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            yield pe.th32ProcessID, pe.szExeFile
            ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snap)


def pids_of(name=EXE_NAME):
    low = name.lower()
    return [pid for pid, exe in _iter_entries() if exe.lower() == low]


def _proc_path(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def find_exe(hint=""):
    """优先用用户指定的路径，其次正在跑的进程，最后默认安装位置。"""
    if hint and os.path.isfile(hint):
        return hint
    for pid in pids_of():
        p = _proc_path(pid)
        if p and os.path.isfile(p):
            return p
    if os.path.isfile(DEFAULT_EXE):
        return DEFAULT_EXE
    return ""


def _open_waiter(pid):
    h = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
                             False, pid)
    return h or 0


def _exit_code(handle):
    code = wt.DWORD()
    if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
        return code.value
    return None


def launch(exe):
    """最普通的启动方式，等价于在资源管理器里双击。
    不抢前台、不最大化、不传任何参数。"""
    if not exe or not os.path.isfile(exe):
        return 0
    try:
        p = subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True)
        return p.pid
    except Exception:
        return 0


def kill_all():
    """强杀所有金舟进程。

    失控时进程可能已经不响应消息，CloseMainWindow 没用，只能 TerminateProcess。
    退出码给 1（非正常），这样现有守护的退出码判据也能识别。
    """
    killed = []
    for pid in pids_of():
        h = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not h:
            continue
        try:
            if kernel32.TerminateProcess(h, 1):
                killed.append(pid)
        finally:
            kernel32.CloseHandle(h)
    return killed


def kill_and_restart(exe_hint="", log=None):
    """守护没开时用的强杀 + 重启，重启仍走现有的 launch。"""
    log = log or (lambda _m: None)
    killed = kill_all()
    exe = find_exe(exe_hint)
    pid = launch(exe)
    log("金舟救急：强杀 %d 个进程，重启 PID %s" % (len(killed), pid or "失败"))
    return killed, pid


class Guard(threading.Thread):
    """后台线程。开关打开时由界面创建，关掉时 stop()。"""

    def __init__(self, exe_hint="", log=None):
        super().__init__(daemon=True, name="jz-guard")
        self._halt = threading.Event()
        self._log = log or (lambda _m: None)
        self.exe = find_exe(exe_hint)
        self.restarts = 0
        self.last_restart = 0.0
        self.last_code = None
        self.last_error = ""
        self._proc = {}          # pid -> handle，进程活着时一直握着

    def stop(self):
        self._halt.set()

    # ---- 主循环 ----
    def run(self):
        while not self._halt.wait(1.5):
            try:
                self._scan()
            except Exception as e:
                self.last_error = repr(e)

    def _scan(self):
        pids = pids_of()
        seen = set(pids)

        # 新冒出来的进程：握个句柄，等它死了才能拿退出码
        for pid in pids:
            if pid not in self._proc:
                h = _open_waiter(pid)
                if h:
                    self._proc[pid] = h

        # 已经消失的：读退出码，只有异常退出才重启
        for pid, handle in list(self._proc.items()):
            if pid in seen:
                continue
            code = _exit_code(handle)
            kernel32.CloseHandle(handle)
            del self._proc[pid]
            if code is None:
                continue
            self.last_code = code
            if code in NORMAL_CODES:
                self._log("金舟正常退出（code=0x%X），不重启" % code)
                continue
            self._restart(code)

    def _restart(self, code):
        now = time.time()
        if now - self.last_restart < 10:
            return                    # 一次崩溃会带走多个进程，只重启一遍
        if not self.exe or not os.path.isfile(self.exe):
            self.exe = find_exe()
        if not self.exe:
            self.last_error = "找不到金舟主程序"
            self._log("金舟崩了（code=0x%X），但找不到主程序路径" % code)
            return
        pid = launch(self.exe)
        self.last_restart = now
        if pid:
            self.restarts += 1
            self.last_error = ""
            self._log("金舟崩了（code=0x%X），已自动重启（PID %d）" % (code, pid))
        else:
            self.last_error = "启动失败"
            self._log("金舟崩了（code=0x%X），重启失败" % code)

    def kill_and_restart(self):
        """失控救急：强杀 + 用现有 launch 重启。

        强杀会给退出码 1，守护主循环本来会把它当崩溃再重启一次。
        这里先把被杀的 pid 从 _proc 里摘掉、并刷新 last_restart，
        避免重复重启（也避开 _restart 的 10 秒节流把这次启动吞掉）。
        """
        killed = kill_all()
        for pid in killed:
            h = self._proc.pop(pid, None)
            if h:
                kernel32.CloseHandle(h)
        self.last_restart = time.time()
        if not self.exe or not os.path.isfile(self.exe):
            self.exe = find_exe()
        pid = launch(self.exe)
        if pid:
            self.restarts += 1
            self.last_error = ""
        self._log("金舟救急：强杀 %d 个进程，重启 PID %s" % (len(killed), pid or "失败"))
        return killed, pid
