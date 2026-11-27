#!/usr/bin/env python3
"""把 notes.json 渲染成人读版 notes.md（论文卡片表、按章节要点、发现清单、知识点表），保证两者内容同源。

用法：python3 render_notes.py --notes notes.json --out notes.md [--outline outline.json] [--title "论文题名"]
锚点显示为 [p.5 · S1-p5-b3] 或 [S1 · 段落 ID]；状态显示为 已报告 / 未报告 / 不明确。
"""
import argparse
import json
import os
import sys

STATUS = {"reported": "已报告", "not_reported": "未报告", "unclear": "不明确"}
CARD = [("research_question", "研究问题"), ("data", "数据/样本"), ("methods", "方法与条件"),
        ("key_findings", "主要发现"), ("limitations", "局限"), ("conclusion", "结论")]
ATTR = {"this_study": "本文", "cited_work": "引用他人"}
OPTIONAL_SECTIONS = {"conflicts": "材料内的口径冲突", "unreported_items": "论文未报告的信息"}
KNOWN_KEYS = {"paper_card", "section_notes", "findings", "knowledge_points", *OPTIONAL_SECTIONS}
ANCHOR_FIELDS = {"source_id", "unit_id", "page", "paragraph_id", "quote"}


def anchor(a):
    if not isinstance(a, dict):
        return ""
    parts = []
    if a.get("page") is not None:
        parts.append("p.%s" % a["page"])
    loc = a.get("unit_id") or (("%s · %s" % (a.get("source_id"), a["paragraph_id"])) if a.get("paragraph_id") else None)
    if loc:
        parts.append(str(loc))
    return "[%s]" % " · ".join(parts) if parts else ""


def anchors(lst):
    return " ".join(dict.fromkeys(filter(None, (anchor(a) for a in (lst or [])))))


def cell(v):
    if v is None:
        return "—"
    if isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    return str(v).replace("|", "\\|").replace("\n", " ")


def render_extra(value, depth=0, key=None):
    if isinstance(value, dict) and value.keys() <= ANCHOR_FIELDS:
        value = anchor(value) or value
    prefix = "  " * depth + ("- " + cell(key) if key else "-")
    if isinstance(value, (dict, list)) and value:
        if key is not None:
            yield prefix
            depth += 1
        items = value.items() if isinstance(value, dict) else (("", item) for item in value)
        seen = set()
        for name, item in items:
            if not name and isinstance(item, dict) and item.keys() <= ANCHOR_FIELDS:
                location = anchor(item)
                if location and location in seen:
                    continue
                seen.add(location)
            yield from render_extra(item, depth, name)
    else:
        yield prefix + (" · " if key else " ") + cell(value)


def read_notes(path):
    with open(path, "rb") as handle:
        data = handle.read()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return json.loads(text.lstrip("\ufeff"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--notes", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--outline")
    ap.add_argument("--title", default="")
    a = ap.parse_args()
    if not os.path.isfile(a.notes):
        ap.error("找不到输入文件 %s" % a.notes)
    n = read_notes(a.notes)
    L = ["# 论文笔记%s" % ("：" + a.title if a.title else ""), ""]
    card = n.get("paper_card") or {}
    L += ["## 论文卡片", "", "| 字段 | 状态 | 内容 | 出处 |", "|---|---|---|---|"]
    labels = dict(CARD)
    for k in dict.fromkeys([*labels, *card]):
        label = cell(labels.get(k, k))
        f = card.get(k)
        if not isinstance(f, dict) or not f.keys() & {"value", "status", "anchors", "reviewer_notes"}:
            f = {"value": f}
        L.append("| %s | %s | %s | %s |" % (label, STATUS.get(f.get("status"), cell(f.get("status"))),
                                           cell(f.get("value")), anchors(f.get("anchors"))))
        if f.get("reviewer_notes"):
            basis = anchors(f.get("reviewer_anchors")) or f.get("reviewer_basis") or "笔记者判断（无原文出处）"
            L.append("| %s（笔记者判断） | 需人工确认 | %s | %s |" % (
                label, cell(f.get("reviewer_notes")), cell(basis)))
    L.append("")
    L += ["## 按章节笔记", ""]
    for s in n.get("section_notes") or []:
        L.append("### %s" % (s.get("title") or s.get("sec_id")))
        for p in s.get("points") or []:
            cond = "（条件：%s）" % p["conditions"] if p.get("conditions") else ""
            who = ATTR.get(p.get("attribution"), "")
            L.append("- %s%s%s %s" % ("【%s】" % who if who else "", p.get("text", ""), cond, anchors(p.get("anchors"))))
        L.append("")
    if n.get("findings"):
        L += ["## 主要发现（含成立条件）", "", "| # | 发现 | 成立条件 | 出处 |", "|---|---|---|---|"]
        for i, f in enumerate(n["findings"], 1):
            L.append("| %d | %s | %s | %s |" % (i, cell(f.get("finding")), cell(f.get("conditions")), anchors(f.get("anchors"))))
        L.append("")
    if n.get("knowledge_points"):
        L += ["## 知识点", "", "| 术语 | 别名/缩写 | 定义 | 出处 |", "|---|---|---|---|"]
        for k in n["knowledge_points"]:
            L.append("| %s | %s | %s | %s |" % (cell(k.get("term")), cell(", ".join(k.get("aliases") or [])),
                                               cell(k.get("definition")), anchors(k.get("anchors"))))
        L.append("")
    for key, label in OPTIONAL_SECTIONS.items():
        if n.get(key):
            L += ["## %s" % label, ""] + ["- %s" % cell(x) for x in n[key]] + [""]
    for key, value in n.items():
        if key not in KNOWN_KEYS:
            L += ["## %s" % cell(key), "", *render_extra(value), ""]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print("已生成 %s（%d 行）" % (a.out, len(L)))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
