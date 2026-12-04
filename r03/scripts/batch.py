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
    # 与 trans_check.py 用同一套匹配（Unicode 连字符归一、词内连字符当空格、复数），翻译前提示的术语就是之后要核对的术语
    from trans_check import term_form, term_pattern
    text_all = " ".join(term_form(segs[i]["text"]) for i in ids if i in segs)
    hits = [g for g in gl if g.get("src") and term_pattern(term_form(g["src"]), inflected=True).search(text_all)]
    if hits:
        print("## 本批术语（必须使用）")
        for g in hits:
            print("- %s → %s" % (g["src"], g["src"] if g.get("keep_original") else g.get("tgt")))
        print()
    for i in ids:
        s = segs.get(i, {})
        page = "p.%s · " % s["page"] if s.get("page") is not None else ""
        print("### %s [%s%s]" % (i, page, s.get("kind", "paragraph")))
        if s.get("kind") == "table" or len(re.findall(r"(?m)^\s*\|.*\|\s*$", s.get("text", ""))) >= 2:
            print("（表格：译成同样行数、列数的 Markdown 表格；只译表头和含文字的单元格，"
                  "数字、符号、—、空单元格原样保留，不补值）")
        print(masked.get(i, s.get("text", "")))
        print()
    skipped = [i for i in b.get("seg_ids", []) if i not in ids]
    if skipped:
        print("（不翻译的段：%s）" % ", ".join(skipped))
    print("写入 trans_%s.json，键名：%s" % (a.batch, json.dumps({i: "" for i in ids}, ensure_ascii=False)))


if __name__ == "__main__":
    main()
