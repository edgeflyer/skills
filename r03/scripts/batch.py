#!/usr/bin/env python3
"""打印一个翻译批次的待译文本（已做占位符保护）和本批命中的术语，供模型逐批翻译。

用法：
  python3 batch.py --segments segments.json --masked masked.json --batch B03 [--glossary glossary.json] [--list]
  --list     只列出所有批次及其段号、词数，不打印正文
输出：本批术语表 → 每段 "### P012 [p.3 · caption]" + 待译文本 → 末尾给出应写入 trans_B03.json 的键名模板。
"""
import argparse
import json
import re
import sys


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--segments", required=True)
    ap.add_argument("--masked", required=True)
    ap.add_argument("--batch")
    ap.add_argument("--glossary")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    seg = load(a.segments)
    segs = {s["seg_id"]: s for s in seg.get("segments", [])}
    masked = {s["seg_id"]: s["masked_text"] for s in load(a.masked).get("segments", [])}
    batches = seg.get("batches", [])
    if a.list or not a.batch:
        for b in batches:
            ids = b.get("seg_ids", [])
            print("%s  %d 段  %s 词  %s … %s" % (b.get("batch_id"), len(ids), b.get("words"), ids[0] if ids else "", ids[-1] if ids else ""))
        return
    b = next((x for x in batches if x.get("batch_id") == a.batch), None)
    if not b:
        print("没有批次 %s" % a.batch, file=sys.stderr)
        sys.exit(2)
    ids = [i for i in b.get("seg_ids", []) if segs.get(i, {}).get("translate", True)]
    gl = load(a.glossary) if a.glossary else []
    text_all = " ".join(segs[i]["text"].lower() for i in ids if i in segs)
    hits = [g for g in gl if g.get("src") and re.search(r"\b%s(?:e?s)?\b" % re.escape(g["src"].lower()), text_all)]
    if hits:
        print("## 本批术语（必须使用）")
        for g in hits:
            print("- %s → %s" % (g["src"], g["src"] if g.get("keep_original") else g.get("tgt")))
        print()
    for i in ids:
        s = segs.get(i, {})
        page = "p.%s · " % s["page"] if s.get("page") is not None else ""
        print("### %s [%s%s]" % (i, page, s.get("kind", "paragraph")))
        print(masked.get(i, s.get("text", "")))
        print()
    skipped = [i for i in b.get("seg_ids", []) if i not in ids]
    if skipped:
        print("（不翻译的段：%s）" % ", ".join(skipped))
    print("写入 trans_%s.json，键名：%s" % (a.batch, json.dumps({i: "" for i in ids}, ensure_ascii=False)))


if __name__ == "__main__":
    main()
