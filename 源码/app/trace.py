# -*- coding: utf-8 -*-
"""按住触发的时间线记录。

用途：判断「松开后还在点」到底是
  · 物理按住本来就有那么久，还是
  · 钩子回调 / 线程调度把 stop 拖晚了。

只在排查时打开，正常用不产生文件。写文件放在后台线程，
钩子回调里只做一次队列 put，避免拖慢键盘钩子。
"""

import queue
import threading
import time

_q = queue.SimpleQueue()
_enabled = False
_path = ""


def init(path, enabled=True):
    global _enabled, _path
    _path = path
    _enabled = bool(enabled)
    if _enabled:
        threading.Thread(target=_writer, name="trace", daemon=True).start()


def add(tag, t=None):
    if _enabled:
        _q.put((time.perf_counter() if t is None else t, tag))


def _writer():
    try:
        f = open(_path, "a", encoding="utf-8", buffering=1)
    except Exception:
        return
    while True:
        t, tag = _q.get()
        try:
            f.write("%.6f %s\n" % (t, tag))
        except Exception:
            pass
