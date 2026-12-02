#!/usr/bin/env python3
"""给 notes.json 里的每条证据补上人能直接回查的位置（locator）和所在章节（section）。

用法：python3 locate_anchors.py --notes notes.json --units units.jsonl [--outline outline.json] [--out 另存路径]

unit_id（如 S1-u14、S1-p5-b3）只有配合 units.jsonl 才能解读，而 units.jsonl 不在交付物里。
本脚本按 unit_id（或页码/段落 ID + 引文）找到原文单元，生成形如
  §2 ¶2 · R02 · 第23行
  §2 · Table 1 行「Usual workflow」 · 第29行
  §3.2 ¶1 · p.5
的位置串：章节号或节名、节内第几段、论文自带的段落编号（如 R02、[1]）、表格的具体行、
页码（PDF）或源文件行号（Markdown/TeX）或段落 ID（JATS）。
结果写回每条证据的 locator 和 section 两个键（原有 5 个键不动，可反复运行）。
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audit_notes import normalize, read_text, read_units, write_json  # noqa: E402
from section_tree import (CAPTION_LABEL, FLATTENED_ROW_BREAK, TABLE_SEPARATOR,  # noqa: E402
                          build_outline)

# 论文自带的段落编号：**R02.**、A01.、(M3)、[1] 之类，放在段首
PARAGRAPH_LABEL = re.compile(
    r"^\s*(?:[*_]{1,3}\s*)?(?:\((?P<p>[A-Z][A-Za-z]{0,3}-?\d{1,3}[a-z]?)\)"
    r"|(?P<l>[A-Z][A-Za-z]{0,3}-?\d{1,3}[a-z]?)[.:)]"
    r"|(?P<b>\[\d{1,3}\]))(?:\s*[*_]{1,3})?(?=\s)"
)
SECTION_NUMBER = re.compile(r"^\s*(?:#{1,6}\s+)?(\d+(?:\.\d+)*)[.、)]?(?=\s|$)")
KIND_NAMES = {"table": "表格", "caption": "题注", "list": "列表", "reference": "文献条目",
              "heading": "节标题", "title": "题名", "equation": "公式", "footnote": "脚注"}


def section_short(title):
    if not title:
        return "前置部分"
    number = SECTION_NUMBER.match(title)
    if number:
        return "§" + number[1]
    title = " ".join(title.lstrip("#").split())
    return title if len(title) <= 24 else title[:24] + "…"


CAPTION_TAIL = re.compile(r"(?P<note>\s+(?i:notes?))?\s*[*_]{0,3}\s*[.:：]")


def caption_label(text, kind):
    """题注的标签（Table 1、Figure 2、Table 1 note）；正文里以“Table 1 shows”开头的句子不算。"""
    match = CAPTION_LABEL.match(text)
    if not match:
        return None
    tail = CAPTION_TAIL.match(text, match.end())
    if kind != "caption" and not tail:
        return None
    label = " ".join(match["label"].split())
    return label + (" note" if tail and tail["note"] else "")


def table_rows(text):
    lines = text.split("\n")
    if len(lines) == 1 and lines[0].strip().startswith("|"):
        lines = FLATTENED_ROW_BREAK.split(lines[0])
    return lines


def is_table(unit):
    text = unit.get("text") or ""
    return unit.get("kind") == "table" or (unit.get("kind") != "caption" and text.lstrip().startswith("|")
                                           and len(table_rows(text)) > 2)


def first_cell(row):
    cells = [c.strip().strip("*_").strip() for c in re.split(r"\||\t| {2,}", row.strip())]
    cells = [c for c in cells if c]
    return cells[0] if cells else None


class Locator:
    def __init__(self, units, outline):
        self.units = sorted(units, key=lambda u: u.get("order", 0))
        self.by_id = {u["unit_id"]: u for u in self.units}
        self.index = {u["unit_id"]: i for i, u in enumerate(self.units)}
        self.norm = {}
        self.section_of = {}
        self.paragraph_no = {}
        for section in outline.get("sections") or []:
            count = 0
            for uid in section.get("unit_ids") or []:
                self.section_of[uid] = section
                unit = self.by_id.get(uid)
                # 只数正文段：表格、题注（Table 1.、Figure 2:）不占段号，和读者数段的方式一致
                if (unit is not None and unit.get("kind") == "paragraph" and not is_table(unit)
                        and not caption_label(unit.get("text") or "", "paragraph")):
                    count += 1
                    self.paragraph_no[uid] = count

    def text(self, uid):
        if uid not in self.norm:
            self.norm[uid] = normalize(self.by_id[uid].get("text") or "")
        return self.norm[uid]

    def candidates(self, anchor):
        uid, source = anchor.get("unit_id"), anchor.get("source_id")
        if uid:
            return [uid] if uid in self.by_id else []
        if anchor.get("paragraph_id") is not None:
            pid = str(anchor["paragraph_id"])
            return [u["unit_id"] for u in self.units if (not source or u.get("source_id") == source)
                    and str((u.get("loc") or {}).get("value")) == pid
                    and (u.get("loc") or {}).get("type") == "jats_paragraph"]
        if anchor.get("page") is not None:
            return [u["unit_id"] for u in self.units if (not source or u.get("source_id") == source)
                    and u.get("page") == anchor["page"]]
        return []

    def table_label(self, uid):
        unit, position = self.by_id[uid], self.index[uid]
        section = self.section_of.get(uid)
        for offset in (-1, -2, 1, 2, -3, 3):
            j = position + offset
            if 0 <= j < len(self.units):
                other = self.units[j]
                if other.get("source_id") != unit.get("source_id"):
                    continue
                if section is not None and self.section_of.get(other["unit_id"]) is not section:
                    continue
                # 用 caption_label 而不是裸正则：正文句“Table 2 shows …”不是这张表的题注
                label = caption_label(other.get("text") or "", other.get("kind") or "paragraph")
                if label and not label.endswith(" note"):
                    return label
        return None

    def table_row(self, unit, quote):
        rows = table_rows(unit.get("text") or "")
        if not quote or len(rows) < 2:
            return None, None
        hits = [i for i, row in enumerate(rows)
                if not TABLE_SEPARATOR.fullmatch(row.strip()) and quote in normalize(row)]
        if len(hits) != 1:
            return None, None
        i = hits[0]
        return ("表头" if i == 0 else first_cell(rows[i])), i

    def describe(self, anchor):
        quote = normalize(anchor.get("quote") or "") if isinstance(anchor.get("quote"), str) else ""
        found = self.candidates(anchor)
        if not found:
            return None
        matched = [uid for uid in found if quote and quote in self.text(uid)]
        if not matched and len(found) > 1:
            return None
        uid = (matched or found)[0]
        unit = self.by_id[uid]
        section = self.section_of.get(uid)
        title = " ".join((section or {}).get("title", "").lstrip("#").split()) or None
        kind = unit.get("kind") or "paragraph"
        loc = unit.get("loc") or {}
        parts = []
        own = PARAGRAPH_LABEL.match(unit.get("text") or "")
        caption = caption_label(unit.get("text") or "", kind)
        row_label = row_index = None
        if is_table(unit):
            parts.append(section_short(title))
            label = self.table_label(uid) or "表格"
            row_label, row_index = self.table_row(unit, quote)
            parts.append(label + (" 行「%s」" % row_label if row_label else ""))
        elif caption and kind in ("caption", "paragraph"):
            parts.append(section_short(title))
            parts.append(caption)
        elif kind == "paragraph" and uid in self.paragraph_no:
            parts.append("%s ¶%d" % (section_short(title), self.paragraph_no[uid]))
        else:
            parts.append("%s %s" % (section_short(title), KIND_NAMES.get(kind, kind)))
        if own and not caption:
            parts.append(own["p"] or own["l"] or own["b"])
        if unit.get("page") is not None:
            parts.append("p.%s" % unit["page"])
        elif loc.get("type") == "line_range" and loc.get("value"):
            start, _, end = str(loc["value"]).partition("-")
            if row_index is not None and start.isdigit():
                parts.append("第%d行" % (int(start) + row_index))
            elif end and end != start:
                parts.append("第%s–%s行" % (start, end))
            else:
                parts.append("第%s行" % start)
        elif loc.get("type") == "jats_paragraph" and loc.get("value") is not None:
            parts.append("段落 %s" % loc["value"])
        return {"section": title or "前置部分", "locator": " · ".join(parts)}


def walk_anchors(value):
    if isinstance(value, dict):
        if isinstance(value.get("quote"), str) and any(value.get(k) is not None for k in
                                                       ("unit_id", "page", "paragraph_id")):
            yield value
            return
        for item in value.values():
            yield from walk_anchors(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_anchors(item)


def locate(notes, units, outline=None):
    locator = Locator(units, outline or build_outline(units))
    counts = {"anchors": 0, "located": 0, "with_own_label": 0, "table_rows": 0, "unlocated": 0}
    for anchor in walk_anchors(notes):
        counts["anchors"] += 1
        found = locator.describe(anchor)
        if found is None:
            counts["unlocated"] += 1
            anchor.pop("locator", None)
            continue
        anchor.update(found)
        counts["located"] += 1
        counts["table_rows"] += "行「" in found["locator"]
        counts["with_own_label"] += bool(re.search(r" · (?:[A-Z][A-Za-z]{0,3}-?\d|\[\d)", found["locator"]))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--notes", required=True, type=Path)
    parser.add_argument("--units", required=True, type=Path)
    parser.add_argument("--outline", type=Path, help="section_tree.py 的输出；缺省时现场生成")
    parser.add_argument("--out", type=Path, help="另存路径；缺省时写回 --notes")
    args = parser.parse_args()
    notes = json.loads(read_text(args.notes))
    units = read_units(args.units)
    outline = json.loads(read_text(args.outline)) if args.outline and args.outline.is_file() else None
    counts = locate(notes, units, outline)
    write_json(args.out or args.notes, notes)
    print(", ".join("{}={}".format(k, v) for k, v in counts.items()))
    if counts["unlocated"]:
        print("有 {} 条证据找不到原文单元（unit_id 写错或缺页码/段落 ID），audit_notes 会报出具体位置".format(
            counts["unlocated"]))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
