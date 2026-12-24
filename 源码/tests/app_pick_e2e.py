# -*- coding: utf-8 -*-
"""端到端：真的建 App、真的开「特化应用」弹窗、真的按 ↓（全局热键）、
真的把另一个进程的窗口切到前台，看它是不是被选中并写进配置。

流程：
1. 起一个独立的 pythonw 进程显示一个标题为 LDQ_PICK_TARGET 的窗口（目标应用）
2. 打开任务的 TaskEditor → 点「特化应用」→ 进入模态弹窗（真 wait_window）
3. 把目标窗口切到前台，注入 ↓：应走 WM_HOTKEY → _on_hotkey → 弹窗选中
4. 校验 task.data["app_exe"]、config.json、PICK_HID 已注销
5. 弹窗关闭后再按 ↓：不应再触发选应用回调（↓ 还回系统）

会短暂弹几个窗口、实际注册/注销 ↓；跑前备份 config.json，结束后原样写回。

用法：python tests/app_pick_e2e.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["app_pick_e2e", "--no-elevate"]

from app import config as C          # noqa: E402
from app import win32 as w            # noqa: E402
import app.ui as U                    # noqa: E402

PASS, FAIL = [], []
TITLE = "LDQ_PICK_TARGET"
VK_DOWN = 0x28


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [通过] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [失败] %s %s" % (name, detail))


def write_target_script():
    p = os.path.join(tempfile.gettempdir(), "ldq_pick_target.py")
    lines = [
        "# -*- coding: utf-8 -*-",
        "import tkinter as tk",
        "root = tk.Tk()",
        "root.title(%r)" % TITLE,
        "root.geometry('360x160+80+80')",
        "tk.Label(root, text='LDQ pick target window').pack(fill='both', expand=True)",
        "root.mainloop()",
    ]
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return p


def main():
    cfgp = C.config_path()
    raw_backup = None
    if os.path.exists(cfgp):
        with open(cfgp, "rb") as f:
            raw_backup = f.read()

    a = U.App()

    def restore_config():
        try:
            if raw_backup is not None:
                with open(cfgp, "wb") as f:
                    f.write(raw_backup)
        except Exception:
            print("  还原 config.json 失败：", traceback.format_exc())

    # 准备一条任务（不启动它，只编辑它的特化应用）
    task = a.manager.tasks[0]
    task.data.update({"kind": "key", "name": "E2E特化", "trigger": "hotkey",
                      "hotkey": 0x86, "hotkey_mods": 0, "key_vk": 0x41,
                      "interval": 50, "limit": 0, "app_exe": ""})
    a._apply_hotkeys(wait=True)
    print("热键就绪；准备起目标窗口")

    # 目标进程用 venv 的 pythonw.exe（exe 名和我们的 python.exe 不同）
    pyw = os.path.join(os.path.dirname(ROOT), "venv", "Scripts", "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    expected_exe = os.path.basename(pyw).lower()
    script = write_target_script()
    proc = subprocess.Popen([pyw, script])

    st = {"hwnd": 0, "ed": None, "dlg": None, "returned": False,
          "finished": False, "t0": time.time(), "tries": 0}
    try:
        user32 = w.user32
        user32.FindWindowW.argtypes = (w.wt.LPCWSTR, w.wt.LPCWSTR)
        user32.FindWindowW.restype = w.wt.HWND

        def find_hwnd():
            try:
                return int(user32.FindWindowW(None, TITLE) or 0)
            except Exception:
                return 0

        def finish():
            if st["finished"]:
                return
            st["finished"] = True
            try:
                if st["ed"] is not None:
                    st["ed"]._close()
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
            try:
                a.root.after(120, a._quit)
            except Exception:
                pass

        def watchdog():
            if st["finished"] or st["returned"]:
                return
            check("15 秒内弹窗被快捷键选中并关闭（没有超时）", False,
                  "foreground=%r" % (w.foreground_exe(),))
            dlg = st.get("dlg")
            try:
                if dlg is not None:
                    dlg.cancel()
            except Exception:
                pass
            a.root.after(500, finish)

        def wait_target():
            hwnd = find_hwnd()
            if not hwnd:
                if time.time() - st["t0"] < 12:
                    a.root.after(150, wait_target)
                else:
                    check("目标窗口出现（独立进程的 Tk 窗口）", False, str(pyw))
                    finish()
                return
            st["hwnd"] = hwnd
            check("目标窗口出现（独立进程的 Tk 窗口）", True, "hwnd=%s" % hwnd)
            exc = w.exe_of_hwnd(hwnd)
            check("exe_of_hwnd 认出了目标进程的 exe", exc.lower() == expected_exe,
                  "%r vs %r" % (exc, expected_exe))
            check("目标窗口不属于本进程", w.window_pid(hwnd) != os.getpid())

            ed = U.TaskEditor(a, task)
            st["ed"] = ed
            a.root.after(700, inside_dialog)
            try:
                ed._set_app()             # 真·模态：在 wait_window 里等
            except Exception:
                traceback.print_exc()
                check("TaskEditor._set_app() 正常返回", False)
            st["returned"] = True
            check("快捷键选中后 _set_app() 返回", True,
                  "用了 %.2fs" % (time.time() - st["t0"]))
            a.root.after(150, after_dialog)

        def inside_dialog():
            cb = getattr(a, "_pick_cb", None)
            dlg = getattr(cb, "__self__", None) if cb else None
            st["dlg"] = dlg
            ok = dlg is not None and attrs_has(dlg, "pick_foreground")
            check("「特化应用」弹窗已打开且挂着选应用快捷键回调", ok)
            reg = getattr(a._hotkeys, "_registered", {})
            check("弹窗打开期间 PICK_HID 已注册到 ↓", reg.get(U.PICK_HID) == (VK_DOWN, 0),
                  repr(reg.get(U.PICK_HID)))
            if not ok:
                a.root.after(200, finish)
                return
            check("弹窗文字里写出了快捷键 ↓",
                  any("↓" in (t or "") for t in label_texts(dlg.top)))
            st["fg_before_refocus"] = w.foreground_exe()
            # 本进程不是“刚收到输入”的进程时 SetForegroundWindow 常被系统挡下；
            # 先敲一下 Alt（合成的也算一次输入）解锁，再切前台。
            for _ in range(5):
                w.key_event(0x12, False)
                w.key_event(0x12, True)
                w.refocus(st["hwnd"])
                time.sleep(0.12)
                if int(w.foreground_hwnd() or 0) == st["hwnd"]:
                    break
            a.root.after(350, press_down)

        def press_down():
            hwnd = st["hwnd"]
            fg_h = int(w.foreground_hwnd() or 0)
            if fg_h != hwnd and st["tries"] < 4:
                st["tries"] += 1
                w.key_event(0x12, False)
                w.key_event(0x12, True)
                w.refocus(hwnd)
                a.root.after(250, press_down)
                return
            check("目标窗口已切到前台（真的换焦点）", fg_h == hwnd,
                  "foreground_hwnd=%s exe=%r" % (fg_h, w.foreground_exe()))
            w.key_event(VK_DOWN, False)
            w.key_event(VK_DOWN, True)
            print("  已注入 ↓，等主线程处理 WM_HOTKEY ...")

        def after_dialog():
            check("选中的 exe 写进了 task.data['app_exe']",
                  (task.data.get("app_exe") or "").lower() == expected_exe,
                  repr(task.data.get("app_exe")))
            check("选完 _pick_armed 已复位、回调已清空",
                  not a._pick_armed and getattr(a, "_pick_cb", None) is None)
            reg = getattr(a._hotkeys, "_registered", {})
            check("关窗后 PICK_HID 已从 _registered 注销",
                  U.PICK_HID not in reg, repr(reg.get(U.PICK_HID)))
            try:
                saved = json.load(open(cfgp, encoding="utf-8"))
                got = [t.get("app_exe") for t in saved.get("tasks", [])
                       if t.get("name") == "E2E特化"]
                check("选中的特化应用已落盘 config.json",
                      bool(got) and (got[0] or "").lower() == expected_exe, repr(got))
            except Exception:
                traceback.print_exc()
                check("能读回 config.json", False)

            hits = []
            orig = a._hotkeys.on_hotkey

            def spy(hid):
                hits.append(hid)
                return orig(hid)

            a._hotkeys.on_hotkey = spy

            def check_released():
                check("关窗后再按 ↓ 不再回调 PICK_HID（↓ 还给了系统）",
                      U.PICK_HID not in hits, repr(hits))
                a._hotkeys.on_hotkey = orig
                a.root.after(80, task_hotkey_part1)

            # 此时前台多半是设置窗（focus_force 拉回来的）；↓ 已是普通按键
            w.key_event(VK_DOWN, False)
            w.key_event(VK_DOWN, True)
            a.root.after(500, check_released)

        # ---- 真按任务热键（F23）：特化应用不匹配就什么也不做，匹配才触发 ----
        def task_hotkey_part1():
            check("任务热键已注册（F23）",
                  (0x86, 0) in getattr(a._hotkeys, "_registered", {}).values(),
                  repr(a._hotkeys._registered))
            st["orig_toggle"] = a.toggle_task
            st["toggled"] = []
            a.toggle_task = lambda t: st["toggled"].append(t)
            try:
                st["ed"].win.lift()
                st["ed"].win.focus_force()
            except Exception:
                pass
            a.root.after(250, task_hotkey_ours)

        def task_hotkey_ours():
            st["toggled"].clear()
            st["fg_ours"] = w.foreground_exe()
            w.key_event(0x86, False)
            w.key_event(0x86, True)
            a.root.after(450, task_hotkey_ours_check)

        def task_hotkey_ours_check():
            check("前台是连点器自己（不是特化应用）→ 特化热键不响应",
                  st["toggled"] == [], "fg=%r toggled=%r" % (
                      st.get("fg_ours"), [t.name for t in st["toggled"]]))
            for _ in range(5):
                w.key_event(0x12, False)
                w.key_event(0x12, True)
                w.refocus(st["hwnd"])
                time.sleep(0.12)
                if int(w.foreground_hwnd() or 0) == st["hwnd"]:
                    break
            a.root.after(200, task_hotkey_target)

        def task_hotkey_target():
            check("把特化应用的窗口切到前台", int(w.foreground_hwnd() or 0) == st["hwnd"],
                  "fg_exe=%r" % (w.foreground_exe(),))
            st["toggled"].clear()
            w.key_event(0x86, False)
            w.key_event(0x86, True)
            a.root.after(450, task_hotkey_target_check)

        def task_hotkey_target_check():
            check("前台是特化应用时，同一个热键正常触发", st["toggled"] == [task],
                  repr([t.name for t in st["toggled"]]))
            a.toggle_task = st["orig_toggle"]
            finish()

        a.root.after(500, wait_target)
        a.root.after(15000, watchdog)
        a.root.mainloop()
    finally:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
        restore_config()

    print("\n==================== 结果 ====================")
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("  失败：", FAIL)
        return 1
    return 0


def attrs_has(obj, name):
    return callable(getattr(obj, name, None))


def label_texts(widget):
    import tkinter as tk
    out = []
    for ch in widget.winfo_children():
        try:
            if isinstance(ch, tk.Label):
                out.append(ch.cget("text"))
        except Exception:
            pass
        out.extend(label_texts(ch))
    return out


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
