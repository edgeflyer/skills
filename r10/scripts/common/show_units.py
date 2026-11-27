#!/usr/bin/env python3
"""按条件紧凑地打印原文单元，省去逐个 grep/读大文件的请求和 token。

用法：
  python3 show_units.py [--units $WORK/units.jsonl] [--section 文字] [--sec-id sec-3 --outline outline.json]
                        [--page 3] [--pages 3-5] [--kind paragraph,caption] [--grep 正则]
                        [--from-order 10 --to-order 40] [--ids id1,id2] [--max-chars 8000] [--no-text]
每行输出：unit_id | p.页 | kind | 段落ID | 文本。超过 --max-chars 时截断并提示下一次从哪个 order 继续。
"""
import argparse
import json
import os
import re
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    work = os.environ.get("CASE_WORK_DIR") or "/app/work"
    ap.add_argument("--units", default=os.path.join(work, "units.jsonl"))
    ap.add_argument("--section", help="章节标题包含该文字（不区分大小写）")
    ap.add_argument("--sec-id", help="outline.json 里的 sec_id（需要 --outline）")
    ap.add_argument("--outline", default=os.path.join(work, "outline.json"))
    ap.add_argument("--page", type=int)
    ap.add_argument("--pages", help="页码范围，如 3-5")
    ap.add_argument("--kind", help="逗号分隔，如 paragraph,caption")
    ap.add_argument("--grep", help="文本匹配的正则（不区分大小写）")
    ap.add_argument("--from-order", type=int)
    ap.add_argument("--to-order", type=int)
    ap.add_argument("--ids", help="逗号分隔的 unit_id")
    ap.add_argument("--source", help="只看某个 source_id")
    ap.add_argument("--max-chars", type=int, default=8000)
    ap.add_argument("--no-text", action="store_true", help="只列定位，不打印文本")
    a = ap.parse_args()

    try:
        with open(a.units, encoding="utf-8") as f:
            units = [json.loads(l) for l in f if l.strip()]
    except OSError:
        print("读不到 %s" % a.units, file=sys.stderr)
        sys.exit(1)
    units.sort(key=lambda u: u.get("order", 0))
    keep_ids = set(a.ids.split(",")) if a.ids else None
    if a.sec_id:
        try:
            outline = json.load(open(a.outline, encoding="utf-8"))
            sec = next(s for s in outline.get("sections", []) if s.get("sec_id") == a.sec_id)
            keep_ids = (keep_ids or set()) | set(sec.get("unit_ids", []))
        except (OSError, StopIteration, ValueError):
            print("outline 里找不到 %s" % a.sec_id, file=sys.stderr)
            sys.exit(1)
    lo = hi = None
    if a.pages:
        m = re.match(r"(\d+)\s*-\s*(\d+)", a.pages)
        lo, hi = (int(m.group(1)), int(m.group(2))) if m else (None, None)
    kinds = set(a.kind.split(",")) if a.kind else None
    rx = re.compile(a.grep, re.I) if a.grep else None
    out, used, last = [], 0, None
    for u in units:
        if keep_ids is not None and u.get("unit_id") not in keep_ids:
            continue
        if a.section and a.section.lower() not in (u.get("section") or "").lower():
            continue
        if a.page is not None and u.get("page") != a.page:
            continue
        if lo is not None and (u.get("page") is None or not lo <= u["page"] <= hi):
            continue
        if kinds and u.get("kind") not in kinds:
            continue
        if a.source and str(u.get("source_id")) != a.source:
            continue
        o = u.get("order", 0)
        if a.from_order is not None and o < a.from_order:
            continue
        if a.to_order is not None and o > a.to_order:
            continue
        if rx and not rx.search(u.get("text") or ""):
            continue
        pid = u.get("paragraph_id") or ""
        line = "%s | p.%s | %s | %s" % (u.get("unit_id"), u.get("page") if u.get("page") is not None else "-",
                                       u.get("kind"), pid)
        if not a.no_text:
            line += " | " + (u.get("text") or "")
        if used + len(line) > a.max_chars and out:
            print("\n".join(out))
            print("……已截断；从 --from-order %d 继续" % o)
            return
        out.append(line)
        used += len(line)
        last = o
    print("\n".join(out) if out else "（没有匹配的单元）")


if __name__ == "__main__":
    main()
