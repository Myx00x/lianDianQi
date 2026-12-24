# -*- coding: utf-8 -*-
"""分析 hold.log：看「物理按下→开始」和「物理松开→停止」各花了多久。

用法：
    python tools/hold_log.py 产物\\hold.log
    python tools/hold_log.py 产物\\hold.log --raw     # 打印原始时间线

hold.log 每行：<perf_counter 时间戳> <标签>
标签：phys_down / phys_up / task_start / task_stop / fire_down / fire_up / worker_exit
"""

import sys


def load(path):
    out = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) != 2:
                continue
            try:
                out.append((float(parts[0]), parts[1]))
            except ValueError:
                pass
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    path = sys.argv[1]
    raw = "--raw" in sys.argv
    ev = load(path)
    if not ev:
        print("没有记录。确认程序是 v2.3.4，且按过设置成「按住触发」的键。")
        return

    if raw:
        t0 = ev[0][0]
        for t, tag in ev:
            print("%9.2f ms  %s" % ((t - t0) * 1000, tag))
        return

    print("事件数：%d，时长 %.2f 秒" % (len(ev), ev[-1][0] - ev[0][0]))
    pending_down = None
    pending_up = None
    start_delays = []
    stop_delays = []
    fires = 0
    for t, tag in ev:
        if tag == "phys_down":
            pending_down = t
            fires = 0
        elif tag == "task_start" and pending_down is not None:
            start_delays.append((t - pending_down) * 1000)
            pending_down = None
        elif tag == "phys_up":
            pending_up = t
        elif tag == "task_stop" and pending_up is not None:
            stop_delays.append((t - pending_up) * 1000)
            pending_up = None
        elif tag == "fire_down":
            fires += 1

    def show(name, vals):
        if not vals:
            print("%s：没有配对记录" % name)
            return
        vals = sorted(vals)
        print("%s：%d 次，平均 %.1f ms，中位 %.1f ms，最大 %.1f ms" % (
            name, len(vals), sum(vals) / len(vals),
            vals[len(vals) // 2], vals[-1]))

    print()
    show("按下→开始", start_delays)
    show("松开→停止", stop_delays)
    print()
    print("判断标准：松开→停止 应该 ≤ 10~15ms。")
    print("如果 phys_up 到 task_stop 很大，是轮询/调度问题；")
    print("如果 phys_up 本身离你松手很远，是钩子回调被拖慢。")


if __name__ == "__main__":
    main()
