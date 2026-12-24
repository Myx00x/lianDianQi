# -*- coding: utf-8 -*-
"""Win32 底层封装：输入注入、键鼠钩子、全局热键、窗口信息、权限。"""

import ctypes
import ctypes.wintypes as wt
import os
import queue
import sys
import threading
import time

from . import trace as TR

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")
imm32 = ctypes.WinDLL("imm32", use_last_error=True)

# ---------------- 常量 ----------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

# 鼠标侧键在程序里统一当成虚拟键：XBUTTON1=后退键(4)、XBUTTON2=前进键(5)
VK_XBUTTON1 = 0x05
VK_XBUTTON2 = 0x06
X_BUTTON_VKS = (VK_XBUTTON1, VK_XBUTTON2)

WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_PING = WM_APP + 1
PM_NOREMOVE = 0x0000
MOD_NOREPEAT = 0x4000

# 修饰键位，和 RegisterHotKey 的 MOD_* 完全一致，直接拿去用
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

VK_ALT = 0x12
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C

# 这些键只当修饰，自己不能当热键主键
MODIFIER_VKS = {VK_ALT, VK_CONTROL, VK_SHIFT, VK_LWIN, VK_RWIN,
                0xA0, 0xA1,     # 左右 Shift
                0xA2, 0xA3,     # 左右 Ctrl
                0xA4, 0xA5}     # 左右 Alt

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01

# 自家发出的按键带这个标记，钩子据此跳过，避免"长按 F 连点 F"把自己判成松手
MAGIC = 0x1A2B3C4D

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0x90, 0x91, 0xA3, 0xA5,
}

# 鼠标键名到标志位
BTN_DOWN = {"left": MOUSEEVENTF_LEFTDOWN,
            "right": MOUSEEVENTF_RIGHTDOWN,
            "middle": MOUSEEVENTF_MIDDLEDOWN}
BTN_UP = {"left": MOUSEEVENTF_LEFTUP,
          "right": MOUSEEVENTF_RIGHTUP,
          "middle": MOUSEEVENTF_MIDDLEUP}

# ---------------- 结构体 ----------------

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)

# ---------------- 原型声明 ----------------

user32.SendInput.argtypes = (wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wt.UINT
user32.keybd_event.argtypes = (wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_void_p)
user32.keybd_event.restype = None
user32.mouse_event.argtypes = (wt.DWORD, wt.LONG, wt.LONG, wt.DWORD, ctypes.c_void_p)
user32.mouse_event.restype = None
user32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
user32.MapVirtualKeyW.restype = wt.UINT
user32.VkKeyScanW.argtypes = (ctypes.c_wchar,)
user32.VkKeyScanW.restype = ctypes.c_short
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.SetCursorPos.restype = wt.BOOL
user32.GetCursorPos.argtypes = (ctypes.POINTER(wt.POINT),)
user32.GetCursorPos.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
user32.GetWindowThreadProcessId.restype = wt.DWORD
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = (WNDENUMPROC, wt.LPARAM)
user32.EnumWindows.restype = wt.BOOL
user32.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
user32.FindWindowW.restype = wt.HWND
user32.IsWindowVisible.argtypes = (wt.HWND,)
user32.IsWindowVisible.restype = wt.BOOL
user32.GetWindowTextLengthW.argtypes = (wt.HWND,)
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetWindowTextW.restype = ctypes.c_int
user32.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
user32.AttachThreadInput.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = (wt.HWND,)
user32.SetForegroundWindow.restype = wt.BOOL
user32.IsIconic.argtypes = (wt.HWND,)
user32.IsIconic.restype = wt.BOOL
user32.ShowWindow.argtypes = (wt.HWND, ctypes.c_int)
user32.ShowWindow.restype = wt.BOOL
user32.IsWindow.argtypes = (wt.HWND,)
user32.IsWindow.restype = wt.BOOL
user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
user32.GetWindowRect.restype = wt.BOOL
user32.GetDC.argtypes = (wt.HWND,)
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = (wt.HWND, wt.HDC)
user32.ReleaseDC.restype = ctypes.c_int
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.UnhookWindowsHookEx.argtypes = (wt.HHOOK,)
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.CallNextHookEx.argtypes = (wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
user32.PeekMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = (ctypes.POINTER(wt.MSG),)
user32.DispatchMessageW.argtypes = (ctypes.POINTER(wt.MSG),)
user32.PostThreadMessageW.argtypes = (wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.PostThreadMessageW.restype = wt.BOOL
user32.RegisterHotKey.argtypes = (wt.HWND, ctypes.c_int, wt.UINT, wt.UINT)
user32.RegisterHotKey.restype = wt.BOOL
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.UnregisterHotKey.argtypes = (wt.HWND, ctypes.c_int)
user32.UnregisterHotKey.restype = wt.BOOL
user32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT)
user32.SetWindowPos.restype = wt.BOOL
user32.SetWindowLongW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_long)
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetParent.argtypes = (wt.HWND,)
user32.GetParent.restype = wt.HWND
user32.GetAncestor.argtypes = (wt.HWND, ctypes.c_uint)
user32.GetAncestor.restype = wt.HWND

kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = (wt.HANDLE,)
kernel32.CloseHandle.restype = wt.BOOL
kernel32.GetCurrentThreadId.restype = wt.DWORD

gdi32.CreateCompatibleDC.argtypes = (wt.HDC,)
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = (wt.HDC, ctypes.c_int, ctypes.c_int)
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = (wt.HDC, wt.HGDIOBJ)
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.BitBlt.argtypes = (wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD)
gdi32.BitBlt.restype = wt.BOOL
gdi32.GetDIBits.argtypes = (wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p,
                            ctypes.POINTER(BITMAPINFO), wt.UINT)
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = (wt.HGDIOBJ,)
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = (wt.HDC,)
gdi32.DeleteDC.restype = wt.BOOL
gdi32.GetDeviceCaps.argtypes = (wt.HDC, ctypes.c_int)
gdi32.GetDeviceCaps.restype = ctypes.c_int

shell32.IsUserAnAdmin.restype = wt.BOOL
shell32.ShellExecuteW.argtypes = (wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR,
                                  wt.LPCWSTR, ctypes.c_int)
shell32.ShellExecuteW.restype = ctypes.c_ssize_t

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

# ---------------- 并发输入协调 ----------------
#
# 同时跑多个任务时，系统输入队列只有一条：不协调就会出现两类串台：
#   · 同一个键 / 同一个鼠标键：A 按着还没松，B 也按下、先松 —— down-down-up-up，
#     游戏那边把后一下当成重复按下吞掉（"该点的时候不点"）；
#   · 光标：A 刚把光标移到锁定坐标，B 在按下之前把光标挪走 —— 这一下点到别处。
#
# 约定：不同键 / 不同鼠标键互不等待（并行照旧）；只有同一个物理键或同一个
# 鼠标键才排队。光标只在「移过去 + 按下」这一小段独占，但锁了坐标的点击
# 要一直占到松开为止，免得松开时人已经在别处。

_conc_lock = threading.Lock()
_key_guards = {}           # vk -> RLock
_btn_guards = {}           # "left"/"right"/"middle" -> RLock
_cursor_guard = threading.RLock()
_cursor_epoch = 0          # 每挪一次光标 +1，给宏判断"光标还是不是我放的位置"


def _guard_for(table, key):
    with _conc_lock:
        g = table.get(key)
        if g is None:
            g = table[key] = threading.RLock()
        return g


def key_guard(vk):
    """同一个键的注入互斥（按下→保持→松开整段）。"""
    return _guard_for(_key_guards, int(vk))


def button_guard(btn):
    """同一个鼠标键的注入互斥（按下→保持→松开整段）。"""
    return _guard_for(_btn_guards, str(btn))


def cursor_guard():
    """光标互斥：移动与按下之间不许别的任务挪光标。"""
    return _cursor_guard


def cursor_epoch():
    return _cursor_epoch


_timer_lock = threading.Lock()
_timer_users = 0


def fine_timer_begin():
    """把系统计时精度调到 1ms；按引用计数，最后一个使用者退出才恢复。"""
    global _timer_users
    with _timer_lock:
        if _timer_users == 0:
            try:
                winmm.timeBeginPeriod(1)
            except Exception:
                pass
        _timer_users += 1


def fine_timer_end():
    global _timer_users
    with _timer_lock:
        if _timer_users > 0:
            _timer_users -= 1
            if _timer_users == 0:
                try:
                    winmm.timeEndPeriod(1)
                except Exception:
                    pass


def boost_worker():
    """工作线程提到 ABOVE_NORMAL：多任务并跑时别被界面刷新挤掉拍。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentThread.restype = wt.HANDLE
        k32.SetThreadPriority.argtypes = (wt.HANDLE, ctypes.c_int)
        k32.SetThreadPriority(k32.GetCurrentThread(), 1)
    except Exception:
        pass

# ---------------- 输入注入 ----------------

def send_input(inp):
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def key_event(vk, up, scancode=False):
    """旧输入接口，事件不带附加标记；部分游戏只认这种干净事件。"""
    flags = KEYEVENTF_KEYUP if up else 0
    if scancode:
        flags |= KEYEVENTF_SCANCODE
        if vk in EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        user32.keybd_event(0, user32.MapVirtualKeyW(vk, 0), flags, None)
    else:
        user32.keybd_event(vk & 0xFF, 0, flags, None)


def tap_key(vk, scancode=False, hold_ms=2):
    # 一次完整的敲键：和连点任务点同一个键时也要排队，别穿插
    with key_guard(vk):
        key_event(vk, False, scancode)
        if hold_ms > 0:
            time.sleep(hold_ms / 1000.0)
        key_event(vk, True, scancode)


def _modifier_key(vk, up):
    """合成一个修饰键的 down/up，带 MAGIC 标记，自己的钩子会跳过。"""
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0),
                        KEYEVENTF_KEYUP if up else 0, 0, MAGIC)
    return send_input(inp)


# ---------------- 直接往焦点文本框塞字符 ----------------

WM_CHAR = 0x0102
# 字符输入方式（config.json 的 char_input）：
#   "key"     = 合成松开修饰键 → 发真实按键（带扫描码）→ 按回（默认，游戏/网页都认）
#   "wm"      = 直接 PostMessage WM_CHAR 给焦点控件（不产生真实按键）
#   "unicode" = SendInput Unicode 字符（部分输入框认）
CHAR_INPUT = "key"


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    ]


user32.GetGUIThreadInfo.argtypes = (wt.DWORD, ctypes.POINTER(GUITHREADINFO))
user32.GetGUIThreadInfo.restype = wt.BOOL
user32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.PostMessageW.restype = wt.BOOL
user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetClassNameW.restype = ctypes.c_int


def focus_hwnd():
    """当前焦点控件。GetFocus 跨线程只会返回 0，必须问 GUI 线程信息。"""
    fg = user32.GetForegroundWindow()
    if not fg:
        return None
    tid = user32.GetWindowThreadProcessId(fg, None)
    gui = GUITHREADINFO()
    gui.cbSize = ctypes.sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(tid, ctypes.byref(gui)):
        hwnd = gui.hwndFocus or gui.hwndActive or fg
        return int(hwnd)
    return int(fg)


def window_class(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value or "?"


def send_char_to_focus(ch):
    """直接把字符投进焦点控件的消息队列（PostMessage WM_CHAR）。

    不模拟键盘，所以按住 Alt 也不会被当成 Alt+F，目标程序只会收到
    「输入了一个字符」。用 PostMessage 而不是 SendMessage：钩子回调里
    同步等待别的进程会卡住整条输入链。
    """
    if not ch:
        return False
    hwnd = focus_hwnd()
    if not hwnd:
        TR.add("wmchar_nofocus")
        return False
    cls = window_class(hwnd).replace(" ", "")[:12]
    ok = bool(user32.PostMessageW(hwnd, WM_CHAR, ord(ch), 1))
    TR.add("wmchar_%s_%s" % (cls, "ok" if ok else "fail"))
    return ok


def input_char(ch, vk=0):
    """把一个字符送进前台焦点窗口。

    必须在低级键盘钩子回调**之外**调用：钩子里调 SendInput 会被系统
    当成重入，注入事件可能被直接丢掉（v2.3.8~2.3.10 没反应的根因）。

    三种方式由 CHAR_INPUT 选：
      key     - 合成松开 Alt/Ctrl/Shift → 发真实按键 → 按回（默认）
      wm      - 直接 PostMessage WM_CHAR 给焦点控件
      unicode - SendInput Unicode 字符
    """
    if not ch:
        return False
    if CHAR_INPUT == "wm":
        return send_char_to_focus(ch)

    held = [m for m in (VK_ALT, VK_CONTROL, VK_SHIFT, VK_LWIN, VK_RWIN)
            if user32.GetAsyncKeyState(m) & 0x8000]
    for m in held:
        _modifier_key(m, True)           # 合成松开，退出组合键状态
    if CHAR_INPUT == "key" and vk:
        key_event(vk, False, True)       # 真实按下（带扫描码）
        time.sleep(0.012)
        key_event(vk, True, True)
        ok = True
    else:
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.ki = KEYBDINPUT(0, ord(ch), KEYEVENTF_UNICODE, 0, MAGIC)
        n = send_input(inp)
        inp.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        n += send_input(inp)
        ok = n == 2
    for m in reversed(held):
        _modifier_key(m, False)          # 按回，物理状态不变
    return ok


def same_key(a, b):
    """两个虚拟键码是不是同一个物理键（左右 Alt/Ctrl/Shift 视为同类）。

    低级键盘钩子对修饰键可能报 VK_MENU(0x12)，也可能是 VK_LMENU(0xA4)；
    配置里存的是捕获时那一个，比较时必须等价处理，否则抑制键会时灵时不灵。
    """
    if a == b:
        return True
    groups = ((VK_ALT, 0xA4, 0xA5),
              (VK_CONTROL, 0xA2, 0xA3),
              (VK_SHIFT, 0xA0, 0xA1),
              (VK_LWIN, VK_RWIN))
    return any(a in g and b in g for g in groups)


def char_for_vk(vk):
    """虚拟键 → 该键对应的可打印字符；F1 这类没有字符的返回空串。"""
    ch = user32.MapVirtualKeyW(vk, 2) & 0xFFFF      # MAPVK_VK_TO_CHAR
    if not ch:
        return ""
    if 0x41 <= ch <= 0x5A:                          # 字母：看 Shift / CapsLock
        ch = chr(ch)
        shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
        caps = bool(user32.GetKeyState(0x14) & 1)
        return ch if shift ^ caps else ch.lower()
    if 0x20 <= ch <= 0x7E:
        return chr(ch)
    return ""


def key_down(vk, scancode=False):
    key_event(vk, False, scancode)


def key_up(vk, scancode=False):
    key_event(vk, True, scancode)


def mouse_xbutton(vk, up):
    """鼠标侧键：vk=0x05 对应后退键，0x06 对应前进键。"""
    flag = MOUSEEVENTF_XUP if up else MOUSEEVENTF_XDOWN
    data = XBUTTON1 if vk == VK_XBUTTON1 else XBUTTON2
    user32.mouse_event(flag, 0, 0, data, None)


def press_vk(vk, up, scancode=False):
    """统一按键入口：0x05/0x06 是鼠标侧键，其余走键盘。"""
    if vk in X_BUTTON_VKS:
        mouse_xbutton(vk, up)
    else:
        key_event(vk, up, scancode)


def mouse_event(flag, data=0):
    user32.mouse_event(flag, 0, 0, data, None)


def mouse_btn_down(btn):
    mouse_event(BTN_DOWN.get(btn, MOUSEEVENTF_LEFTDOWN))


def mouse_btn_up(btn):
    mouse_event(BTN_UP.get(btn, MOUSEEVENTF_LEFTUP))


def mouse_click(btn="left"):
    mouse_btn_down(btn)
    mouse_btn_up(btn)


def mouse_wheel(amount, vertical=True):
    """amount 为正朝上/右，负朝下/左；一格 120。"""
    mouse_event(MOUSEEVENTF_WHEEL if vertical else MOUSEEVENTF_HWHEEL, amount)


def move_to(x, y):
    # 持有光标锁再挪：别的任务正在「移过去 + 按下」的原子段里时，这一步得等
    global _cursor_epoch
    with _cursor_guard:
        user32.SetCursorPos(int(x), int(y))
        _cursor_epoch += 1


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def type_char(ch):
    """敲一个字符；返回 False 表示这个字符键盘打不出来。"""
    code = user32.VkKeyScanW(ch)
    if code == -1:
        return False
    vk = code & 0xFF
    shift = (code >> 8) & 0xFF
    need_shift = bool(shift & 1)
    need_ctrl = bool(shift & 2)
    need_alt = bool(shift & 4)
    if need_ctrl:
        key_down(0xA2)
    if need_alt:
        key_down(0xA4)
    if need_shift:
        key_down(0xA0)
    tap_key(vk, hold_ms=2)
    if need_shift:
        key_up(0xA0)
    if need_alt:
        key_up(0xA4)
    if need_ctrl:
        key_up(0xA2)
    return True


# ---------------- 打字保护：输入法是否正在接管输入 ----------------
#
# 只看「候选窗是否可见」会漏掉每次开头的第一下：低级键盘钩子先看到按键，
# 那时输入法还没处理它、候选窗还没弹出来，于是按住连发已经启动。
# 真正的「输入法该出现了」要从焦点控件的输入法上下文问：
#   GetGUIThreadInfo(前台线程).hwndFocus → ImmGetDefaultIMEWnd(焦点)
#   → WM_IME_CONTROL / IMC_GETOPENSTATUS + IMC_GETCONVERSIONMODE。
# 实测（搜狗，2026-12-25）记事本 RichEditD2DPT 和 Tk 文本框：中文模式
# open=1 且 conv 含 IME_CMODE_NATIVE；Ctrl+Space 切到英文直输后 open=0、
# conv=0；空格选词提交后 open 仍为 1。顶层窗体的默认 IME 窗不可靠（记事本
# 顶层恒 open=0），所以必须从焦点的子控件问；游戏/非输入控件没启用输入法时
# open=0，连发照常。候选窗可见仍作为兜底（有些输入法可能不回报 IMM 状态）。

TYPING_GUARD_CLASSES = ("SoPY_Comp", "SoPY_Cand")
WM_IME_CONTROL = 0x0283
IMC_GETCONVERSIONMODE = 0x0001
IMC_GETOPENSTATUS = 0x0005
IME_CMODE_NATIVE = 0x0001
SMTO_ABORTIFHUNG = 0x0002
IME_QUERY_TIMEOUT_MS = 40

imm32.ImmGetDefaultIMEWnd.argtypes = (wt.HWND,)
imm32.ImmGetDefaultIMEWnd.restype = wt.HWND
user32.SendMessageTimeoutW.argtypes = (
    wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
    ctypes.POINTER(ctypes.c_size_t))
user32.SendMessageTimeoutW.restype = wt.LPARAM


def _ime_window_for_focus(hwnd=None):
    """前台线程当前焦点控件关联的默认 IME 窗；拿不到返回 0。"""
    try:
        fg = int(hwnd or user32.GetForegroundWindow() or 0)
        if not fg:
            return 0
        tid = user32.GetWindowThreadProcessId(fg, None)
        if not tid:
            return 0
        target = fg
        gui = GUITHREADINFO()
        gui.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gui)) and gui.hwndFocus:
            target = int(gui.hwndFocus)
        return int(imm32.ImmGetDefaultIMEWnd(target) or 0)
    except Exception:
        return 0


def _ime_control(hime, code):
    """给 IME 默认窗口发 WM_IME_CONTROL；超时/失败返回 None。"""
    try:
        out = ctypes.c_size_t(0)
        ok = user32.SendMessageTimeoutW(
            hime, WM_IME_CONTROL, code, 0, SMTO_ABORTIFHUNG,
            IME_QUERY_TIMEOUT_MS, ctypes.byref(out))
        return int(out.value) if ok else None
    except Exception:
        return None


def ime_native_active(hwnd=None):
    """焦点控件的输入法当前是否打开且处于中文（NATIVE）输入模式。"""
    hime = _ime_window_for_focus(hwnd)
    if not hime:
        return False
    opened = _ime_control(hime, IMC_GETOPENSTATUS)
    if not opened:
        return False
    mode = _ime_control(hime, IMC_GETCONVERSIONMODE)
    if mode is None:
        return True                 # 已打开但读不到模式：宁可保守让路
    return bool(mode & IME_CMODE_NATIVE)


def ime_composing(classes=None):
    """是否有可见的输入法组字/候选窗（搜狗实测 SoPY_Comp；状态条不算）。

    classes 可传自定义类名元组，只给测试做真实窗口探测用。
    """
    for cls in (TYPING_GUARD_CLASSES if classes is None else classes):
        try:
            h = user32.FindWindowW(cls, None)
            if h and user32.IsWindowVisible(h):
                return True
        except Exception:
            continue
    return False


def ime_typing_active(classes=None):
    """输入法此刻会不会把按键当打字：IMM 原生状态为主，可见组字窗兜底。"""
    if classes is None:
        try:
            if ime_native_active():
                return True
        except Exception:
            pass
    return ime_composing(classes)


# ---------------- 窗口与权限 ----------------

def is_admin():
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin():
    """以管理员身份重启自己。返回 True 表示已发起（调用方应退出）。"""
    exe = sys.executable
    if getattr(sys, "frozen", False):
        args = sys.argv[1:]
    else:
        args = [os.path.abspath(sys.argv[0])] + sys.argv[1:]
    params = " ".join('"%s"' % a for a in args)
    try:
        r = shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return r > 32
    except Exception:
        return False


def foreground_hwnd():
    return user32.GetForegroundWindow()


def window_pid(hwnd):
    """窗口所属的进程 id；拿不到返回 0。"""
    if not hwnd:
        return 0
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def window_title(hwnd):
    """窗口标题；拿不到返回空串。"""
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _exe_of_pid(pid):
    """pid → 进程 exe 文件名（不带路径），拿不到返回空串。"""
    if not pid:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        n = wt.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def exe_of_hwnd(hwnd):
    """窗口所属进程的 exe 文件名（不带路径）；拿不到返回空串。"""
    return _exe_of_pid(window_pid(hwnd))


def foreground_exe():
    return exe_of_hwnd(user32.GetForegroundWindow())


def list_apps():
    """当前有可见窗口的应用：[(exe, 窗口标题), ...]，按 exe 去重、按名字排序。

    给「特化应用」选应用用。窗口标题只是给人看个眼熟，真正认的是 exe 文件名。
    """
    found = []
    seen = set()
    my_pid = os.getpid()

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:
                return True             # 连点器自己的窗口（设置页、弹窗）不算应用
            exe = _exe_of_pid(pid.value)
            if not exe:
                return True
            key = exe.lower()
            if key in seen:
                return True
            seen.add(key)
            found.append((exe, title))
        except Exception:
            pass
        return True

    try:
        cb = WNDENUMPROC(_cb)
        user32.EnumWindows(cb, 0)
    except Exception:
        return []
    found.sort(key=lambda x: x[0].lower())
    return found


def refocus(hwnd):
    """把前台切回指定窗口，用于点了开始按钮之后把焦点还给游戏。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    fg = user32.GetForegroundWindow()
    tid_fg = user32.GetWindowThreadProcessId(fg, None)
    tid_me = kernel32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
    ok = bool(user32.SetForegroundWindow(hwnd))
    if attached:
        user32.AttachThreadInput(tid_me, tid_fg, False)
    return ok


def enable_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def dpi_scale():
    try:
        dc = user32.GetDC(0)
        dpi = gdi32.GetDeviceCaps(dc, 88)
        user32.ReleaseDC(0, dc)
        if dpi:
            return max(1.0, dpi / 96.0)
    except Exception:
        pass
    return 1.0


def set_dark_title(hwnd, dark=True, caption_rgb=None):
    """把窗口标题栏换成深色，跟界面配色对上。

    Windows 10 1809+ 支持 DWMWA_USE_IMMERSIVE_DARK_MODE(20)；
    Windows 11 还支持直接指定标题栏颜色(35)。
    """
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    except OSError:
        return
    hwnd = int(hwnd)
    val = ctypes.c_int(1 if dark else 0)
    for attr in (20, 19):          # 20 是新版，19 是旧预览版的编号
        try:
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val),
                                         ctypes.sizeof(val))
        except Exception:
            pass
    if caption_rgb is not None:
        r, g, b = caption_rgb
        # COLORREF 是 0x00BBGGRR
        color = ctypes.c_int(r | (g << 8) | (b << 16))
        try:
            dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color),
                                         ctypes.sizeof(color))
        except Exception:
            pass


def screen_size():
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


# ---------------- 修饰键 ----------------

def mod_state():
    """当前正按着的修饰键，返回 MOD_* 位。"""
    m = 0
    try:
        if user32.GetAsyncKeyState(VK_ALT) & 0x8000:
            m |= MOD_ALT
        if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
            m |= MOD_CONTROL
        if user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
            m |= MOD_SHIFT
        if (user32.GetAsyncKeyState(VK_LWIN) & 0x8000) or \
                (user32.GetAsyncKeyState(VK_RWIN) & 0x8000):
            m |= MOD_WIN
    except Exception:
        pass
    return m


def is_modifier(vk):
    """这个键自己只当修饰键用，不能单独当热键主键。"""
    return vk in MODIFIER_VKS


def combo_text(vk, mods=0):
    """把主键 + 修饰位拼成人看的样子：Alt+J、Ctrl+Shift+K。"""
    parts = []
    if mods & MOD_CONTROL:
        parts.append("Ctrl")
    if mods & MOD_ALT:
        parts.append("Alt")
    if mods & MOD_SHIFT:
        parts.append("Shift")
    if mods & MOD_WIN:
        parts.append("Win")
    parts.append(vk_label(vk))
    return "+".join(parts)


def vk_label(vk):
    """单键的可读名。"""
    if not vk:
        return "未设置"
    named = {
        0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x13: "Pause",
        0x14: "CapsLock", 0x1B: "Esc", 0x20: "空格", 0x21: "PageUp",
        0x22: "PageDown", 0x23: "End", 0x24: "Home",
        0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓",
        0x2C: "PrintScreen", 0x2D: "Insert", 0x2E: "Delete",
        0x6A: "小键盘*", 0x6B: "小键盘+", 0x6D: "小键盘-",
        0x6E: "小键盘.", 0x6F: "小键盘/",
        0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
        0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
    }
    if vk in named:
        return named[vk]
    if 0x70 <= vk <= 0x87:
        return "F%d" % (vk - 0x6F)
    if 0x60 <= vk <= 0x69:
        return "小键盘%d" % (vk - 0x60)
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    return "键%d" % vk


# ---------------- CPU 亲和性 ----------------

class _PROC_PERF(ctypes.Structure):
    _fields_ = [
        ("IdleTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("DpcTime", ctypes.c_longlong),
        ("InterruptTime", ctypes.c_longlong),
        ("InterruptCount", wt.ULONG),
    ]


def core_loads():
    """采样两次，返回每个逻辑核的占用率（0~1）。

    用 NtQuerySystemInformation 的 SystemProcessorPerformanceInformation，
    它给的是每个核的累计时间，取两次差值才能算出瞬时占用。
    """
    try:
        ntdll = ctypes.WinDLL("ntdll")
    except OSError:
        return []
    n = 64
    buf = (_PROC_PERF * n)()

    def snap():
        size = ctypes.c_ulong(0)
        ntdll.NtQuerySystemInformation(
            8, ctypes.byref(buf), ctypes.sizeof(buf), ctypes.byref(size))
        cnt = size.value // ctypes.sizeof(_PROC_PERF)
        return [(buf[i].IdleTime, buf[i].KernelTime + buf[i].UserTime)
                for i in range(cnt)]

    a = snap()
    if not a:
        return []
    time.sleep(0.2)
    b = snap()
    out = []
    for i in range(min(len(a), len(b))):
        idle = b[i][0] - a[i][0]
        total = b[i][1] - a[i][1]
        if total <= 0:
            out.append(0.0)
        else:
            out.append(max(0.0, min(1.0, 1.0 - idle / float(total))))
    return out


def set_affinity(mask):
    kernel32.SetProcessAffinityMask.argtypes = (wt.HANDLE, ctypes.c_size_t)
    kernel32.SetProcessAffinityMask.restype = wt.BOOL
    kernel32.GetCurrentProcess.restype = wt.HANDLE
    return bool(kernel32.SetProcessAffinityMask(
        kernel32.GetCurrentProcess(), ctypes.c_size_t(mask)))


def get_affinity():
    """返回 (进程掩码, 系统掩码)。"""
    kernel32.GetProcessAffinityMask.argtypes = (
        wt.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t))
    kernel32.GetProcessAffinityMask.restype = wt.BOOL
    kernel32.GetCurrentProcess.restype = wt.HANDLE
    p = ctypes.c_size_t(0)
    s = ctypes.c_size_t(0)
    ok = kernel32.GetProcessAffinityMask(kernel32.GetCurrentProcess(),
                                         ctypes.byref(p), ctypes.byref(s))
    return (p.value, s.value) if ok else (0, 0)


def set_click_through(hwnd, enable=True):
    """让悬浮窗不挡鼠标点击。"""
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enable:
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
    else:
        style &= ~(WS_EX_TRANSPARENT)
        style |= WS_EX_LAYERED
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)


# ---------------- 键鼠钩子 ----------------

class KeyboardHook(threading.Thread):
    """低级键鼠钩子（键盘 + 鼠标侧键），维护「人手真实按下」的状态。

    回调运行在钩子线程里，只做最轻的事（更新一个 set + 投递改键队列），
    否则系统会因为超时把钩子摘掉。

    `physical_down` 只包含真实人手按下的键：
      · SendInput / keybd_event 注入的事件带 INJECTED 标志，直接跳过；
      · 连点器自己发的 F 不会把物理 F 的按住状态弄丢。
    """

    def __init__(self, on_event):
        super().__init__(daemon=True)
        self.on_event = on_event          # on_event(vk, is_down)，只给改键捕获用
        self.watch = set()
        self.watch_all = False            # 改热键时临时打开，收所有键
        self._lock = threading.Lock()
        self._held = set()
        self._mouse_held = set()
        self.physical_down = set()        # 真实按下的键（键盘 + 鼠标侧键）
        # 触发键 -> 能抑制它的键：{F: {Alt}}
        # 按住抑制键时按触发键：合成松开抑制键，然后放行这一下真实按键。
        self.swallow_map = {}
        # 已经被合成松开、但人手还按着的抑制键（抑制状态继续保持）
        self._released_suppress = set()
        # 被吞掉的触发键（down 入队重放，up 跟着吞）
        self._swallowed_down = set()
        # 松开抑制键 + 重放按键必须在钩子外做（钩子里注入会被系统丢弃）
        self.release_queue = queue.Queue()
        self.ready = threading.Event()
        self._proc = HOOKPROC(self._callback)
        self._mouse_proc = HOOKPROC(self._mouse_callback)
        self._hook = None
        self._mouse_hook = None
        self._tid = 0                 # 钩子线程 id，给看门狗投递 WM_PING
        self._stop_evt = threading.Event()

    @staticmethod
    def _clear_like(container, vk):
        """按「同类物理键」清理（0x12/0xA4/0xA5 都算 Alt）。

        修饰键的 down/up 键码可能不一致：配置存 VK_LMENU(0xA4)，
        人手松开时钩子却报 VK_MENU(0x12)。用精确 discard 会永远清不掉，
        于是抑制状态永久残留，设了抑制键的任务从此再也不触发。
        """
        n = 0
        for k in list(container):
            if same_key(k, vk):
                container.discard(k)
                n += 1
        return n

    def watch_keys(self, vks):
        """只观察这些键的物理按下状态，不拦截任何键。"""
        with self._lock:
            self.watch = set(v for v in vks if v)

    def _suppress_vks_for(self, vk):
        """按下 vk 时，当前正按住（或已合成松开）的抑制键列表。"""
        svs = self.swallow_map.get(vk)
        if not svs:
            return []
        out = []
        for s in svs:
            if any(same_key(s, p) for p in self.physical_down):
                out.append(s)
            elif any(same_key(s, p) for p in self._released_suppress):
                out.append(s)
        return out

    def _callback(self, code, wparam, lparam):
        try:
            if code == HC_ACTION:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                synthetic = kb.dwExtraInfo == MAGIC or bool(kb.flags & LLKHF_INJECTED)
                vk = kb.vkCode
                if not synthetic:
                    # 按住抑制键时按了触发键：钩子只入队并吞掉这一下，
                    # 由钩子外的 _release_worker 松开抑制键、再重放真实按键。
                    # 不能在钩子里注入：系统会把重入的注入事件丢掉。
                    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        svs = self._suppress_vks_for(vk)
                        if svs:
                            if vk not in self._swallowed_down:
                                self._swallowed_down.add(vk)
                                self.release_queue.put((svs, vk))
                                TR.add("suppress_%02X_queued" % vk)
                            return 1
                    elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                        if vk in self._swallowed_down:
                            self._swallowed_down.discard(vk)
                            return 1
                    # 松开无条件处理：即使 watch_all 已经关掉，也要把
                    # _held / physical_down 里的残留清干净，否则会一直
                    # 以为键还按着。
                    if wparam in (WM_KEYUP, WM_SYSKEYUP):
                        # 关键：必须按同类键清理，否则 Alt 的抑制状态永久残留，
                        # 有抑制键的任务（键盘连点）就再也不会启动。
                        self._clear_like(self._released_suppress, vk)
                        was_held = self._clear_like(self._held, vk)
                        self._clear_like(self.physical_down, vk)
                        if was_held:
                            self.on_event(vk, False)
                    elif wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        with self._lock:
                            watched = self.watch_all or vk in self.watch
                        if watched and vk not in self._held:
                            self._held.add(vk)
                            self.physical_down.add(vk)
                            self.on_event(vk, True)
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _mouse_callback(self, code, wparam, lparam):
        try:
            if code == HC_ACTION and wparam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
                ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (ms.flags & LLMHF_INJECTED):
                    xbtn = (ms.mouseData >> 16) & 0xFFFF
                    if xbtn in (XBUTTON1, XBUTTON2):
                        vk = VK_XBUTTON1 if xbtn == XBUTTON1 else VK_XBUTTON2
                        if wparam == WM_XBUTTONUP:
                            self._released_suppress.discard(vk)
                            if vk in self._mouse_held:
                                self._mouse_held.discard(vk)
                                self.physical_down.discard(vk)
                                self.on_event(vk, False)
                        else:
                            with self._lock:
                                watched = self.watch_all or vk in self.watch
                            if watched and vk not in self._mouse_held:
                                self._mouse_held.add(vk)
                                self.physical_down.add(vk)
                                self.on_event(vk, True)
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    @staticmethod
    def _boost():
        """钩子/轮询线程要比 UI 线程先跑，否则松开会被 Tk 刷新拖后。"""
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentThread.restype = wt.HANDLE
            k32.SetThreadPriority.argtypes = (wt.HANDLE, ctypes.c_int)
            k32.SetThreadPriority(k32.GetCurrentThread(), 15)   # TIME_CRITICAL
        except Exception:
            pass

    def _release_worker(self):
        """钩子外：松开抑制键，再重放一次真实按键。"""
        while True:
            try:
                svs, vk = self.release_queue.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                for s in svs:
                    if s in X_BUTTON_VKS:
                        continue        # 侧键不是修饰键，不影响字符输入
                    if any(same_key(s, p) for p in self._released_suppress):
                        continue        # 已经松过了
                    _modifier_key(s, True)
                    # s 可能是 0xA4，而 physical_down 里是 0x12；
                    # 精确 discard 会漏掉，导致抑制状态永远不解除。
                    self._clear_like(self.physical_down, s)
                    self._released_suppress.add(s)
                    TR.add("suppress_%02X_released" % s)
                key_event(vk, False, True)      # 重放真实按键（带扫描码）
                time.sleep(0.012)
                key_event(vk, True, True)
                TR.add("suppress_%02X_replay" % vk)
            except Exception:
                TR.add("suppress_%02X_replay_err" % vk)

    def _install(self):
        """安装（或重装）键鼠钩子。"""
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
        if self._mouse_hook:
            user32.UnhookWindowsHookEx(self._mouse_hook)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, None, 0)
        return bool(self._hook and self._mouse_hook)

    def _watchdog(self):
        """长时间不用、锁屏或睡眠恢复后，系统可能静默摘掉低级钩子。

        每 30 秒让钩子线程在它**自己的消息循环里**重装一次，
        这样不会在回调中途卸载（那会死锁），也不会丢鼠标热键。
        """
        while not self._stop_evt.wait(30):
            if self._tid and self.is_alive():
                user32.PostThreadMessageW(self._tid, WM_PING, 0, 0)

    def stop(self):
        self._stop_evt.set()
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def run(self):
        self._boost()
        self._tid = kernel32.GetCurrentThreadId()
        threading.Thread(target=self._release_worker, daemon=True).start()
        msg = wt.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._install()
        self.ready.set()
        threading.Thread(target=self._watchdog, daemon=True).start()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r <= 0:
                break
            if msg.message == WM_PING:
                self._install()      # 在钩子线程自己的循环里重装，安全
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


class HoldWatcher(threading.Thread):
    """每 10ms 看一眼 `hook.physical_down`，按上升/下降沿触发启停。

    为什么不直接在钩子回调里启停（v2.3.2 的做法）：
      · 钩子回调受 GIL 调度影响，主线程忙的时候松开事件会晚几十毫秒；
      · 轮询线程高优先级、只读一个 set，醒来就能立刻发现松开，
        最坏多打 10ms，而不是几十毫秒。
    只认 `physical_down`（钩子层已过滤注入事件），所以连点器自己
    连发的 F 不会被当成松手。
    """

    def __init__(self, hook, on_down, on_up, interval=0.01):
        super().__init__(daemon=True, name="hold-watch")
        self.hook = hook
        self.on_down = on_down
        self.on_up = on_up
        self.interval = interval
        self._stop_evt = threading.Event()
        self.ready = threading.Event()

    def run(self):
        KeyboardHook._boost()
        fine_timer_begin()                  # 让 10ms 的 wait 真的接近 10ms
        prev = set()
        self.ready.set()
        try:
            while not self._stop_evt.is_set():
                cur = set(self.hook.physical_down)
                for vk in cur - prev:
                    try:
                        self.on_down(vk)
                    except Exception:
                        pass
                for vk in prev - cur:
                    try:
                        self.on_up(vk)
                    except Exception:
                        pass
                prev = cur
                self._stop_evt.wait(self.interval)
        finally:
            fine_timer_end()

    def stop(self):
        self._stop_evt.set()


# ---------------- 全局热键 ----------------

class HotkeyManager(threading.Thread):
    """一个线程统一注册多个全局热键。

    事件通过 self.on_hotkey(hid) 回调抛出（运行在本线程）。
    """

    def __init__(self, on_hotkey):
        super().__init__(daemon=True)
        self.on_hotkey = on_hotkey
        self._tid = 0
        self._pending = []          # [(hid, vk, mods)]
        self._lock = threading.Lock()
        self._registered = {}       # hid -> (vk, mods)
        self.failed = {}            # hid -> (vk, mods)
        self.ready = threading.Event()

    def _wake(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_PING, 0, 0)

    def set_hotkey(self, hid, vk, mods=0):
        """注册或改绑一个热键；vk=0 表示注销。"""
        with self._lock:
            self._pending.append((hid, vk, mods))
        self._wake()

    def apply(self, mapping, wait=False, timeout=1.0):
        """一次性同步全部热键：mapping = {hid: (vk, mods)} 或 {hid: vk}

        wait=True：等热键线程处理完再返回（注册结果看 self._registered /
        self.failed）。只在必须立刻知道某个热键有没有注册上的场合用，
        比如选应用弹窗要告诉用户「快捷键被占用」。
        """
        done = threading.Event() if wait else None
        with self._lock:
            self._pending.append(("__sync__", mapping, done or 0))
        self._wake()
        if done is None:
            return None
        done.wait(timeout)
        return done.is_set()

    @staticmethod
    def _pair(v):
        """允许直接传 vk，也允许传 (vk, mods)。"""
        if isinstance(v, (tuple, list)):
            vk = v[0] if len(v) > 0 else 0
            mods = v[1] if len(v) > 1 else 0
            return int(vk or 0), int(mods or 0)
        return int(v or 0), 0

    def _do(self, hid, vk, mods):
        old = self._registered.pop(hid, None)
        if old:
            user32.UnregisterHotKey(None, hid)
        if vk:
            if user32.RegisterHotKey(None, hid, MOD_NOREPEAT | mods, vk):
                self._registered[hid] = (vk, mods)
                self.failed.pop(hid, None)
            else:
                self.failed[hid] = (vk, mods)

    def _drain(self):
        with self._lock:
            items = self._pending[:]
            self._pending.clear()
        for hid, vk, mods in items:
            if hid == "__sync__":
                done = mods if isinstance(mods, threading.Event) else None
                want = {}
                for h, v in vk.items():
                    want[h] = self._pair(v)
                for h in list(self._registered):
                    if h not in want:
                        user32.UnregisterHotKey(None, h)
                        self._registered.pop(h, None)
                # 已经清除的热键不要再留着"注册失败"的记录，
                # 否则状态栏会一直提示某个早就不用的键被占用
                for h in list(self.failed):
                    if h not in want:
                        self.failed.pop(h, None)
                for h, pair in want.items():
                    if self._registered.get(h) != pair:
                        self._do(h, pair[0], pair[1])
                if done is not None:
                    done.set()
            else:
                self._do(hid, vk, mods)

    def run(self):
        msg = wt.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._tid = kernel32.GetCurrentThreadId()
        self.ready.set()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            if msg.message == WM_HOTKEY:
                try:
                    self.on_hotkey(int(msg.wParam))
                except Exception:
                    pass
            elif msg.message == WM_PING:
                self._drain()
