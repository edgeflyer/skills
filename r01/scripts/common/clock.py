#!/usr/bin/env python3
"""报告从 probe.py 运行起已经过去多少秒，以及按 900 秒预算现在处在哪个阶段。

用法：python3 clock.py [--budget 900]
阶段：
  <150s   出第一版：尽快把有真实内容的结果写进 result.json
  <660s   扩充：分批补全，每批写回
  <780s   收口：不再扩大范围，只修检查报出的问题
  <840s   封存：马上运行 finalize.py
  ≥840s   立即运行 finalize.py，然后结束
"""
import argparse
import json
import os
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget", type=int, default=900)
    a = ap.parse_args()
    work = os.environ.get("CASE_WORK_DIR") or "/app/work"
    try:
        start = json.load(open(os.path.join(work, "probe.json"), encoding="utf-8"))["start_ts"]
    except Exception:
        print("没有 probe.json，先运行 probe.py")
        return
    el = time.time() - start
    left = a.budget - el
    if el < 150:
        phase = "出第一版：尽快把有真实内容的结果写进 result.json"
    elif el < 660:
        phase = "扩充：分批补全，每批写回 result.json"
    elif el < 780:
        phase = "收口：不再扩大范围，只修检查报出的 error"
    elif el < 840:
        phase = "封存：现在运行 finalize.py"
    else:
        phase = "超时边缘：立即运行 finalize.py 并结束"
    print("已用 %d 秒，剩 %d 秒。阶段：%s" % (el, max(0, left), phase))


if __name__ == "__main__":
    main()
