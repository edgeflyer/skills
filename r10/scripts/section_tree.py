#!/usr/bin/env python3
"""按原文单元生成章节树。"""

import argparse
from collections import Counter
import json
import os
import re
import sys
import tempfile
from pathlib import Path


def read_text(path):
    data = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            value = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        value = data.decode("utf-8", errors="replace")
    if value.startswith("\ufeff"):
        value = value[1:]
    return value.replace("\r\n", "\n").replace("\r", "\n")


def write_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(value)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_units(path):
    units = []
    for line_number, line in enumerate(read_text(path).split("\n"), 1):
        if not line.strip():
            continue
        try:
            units.append(json.loads(line))
        except ValueError as error:
            raise ValueError("{} 第 {} 行：{}".format(path, line_number, error)) from error
    return units


REFERENCE_NUMBER = r"[A-Za-z]?\d+(?:[.-]\d+)*[A-Za-z]?(?:\([A-Za-z]\))?"
FIGURE_TABLE_PATTERN = (
    r"(?<!\w)(?i:figs?\.|figures?|tables?|tab\.)\s+" + REFERENCE_NUMBER + r"(?!\w)"
    r"|[图表圖]\s*" + REFERENCE_NUMBER
)


HEADING_NUMBER = re.compile(r"^\s*(?:#{1,6}\s+)?(\d+(?:\.\d+)*)(?=\s|[.)、]|$)")
CAPTION_LABEL = re.compile(r"^\s*(?:[*_]{1,3})?(?:(?i:supplementary)\s+)?(?P<label>"
                           + FIGURE_TABLE_PATTERN + r")")
TABLE_SEPARATOR = re.compile(r"\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)*\s*\|?")
FLATTENED_ROW_BREAK = re.compile(r"(?<=\|)[ \t]+(?=\|)")
CASE_FILES = {"task.md", "case.json", "resources.yaml", "resources.yml"}
STDOUT_LIMIT = 20


def heading_level(unit):
    level = unit.get("level")
    if type(level) is int and level > 0:
        return level
    number = HEADING_NUMBER.match(unit["text"])
    return number[1].count(".") + 1 if number else 1


def is_pipe_table(text):
    lines = text.splitlines()
    if len(lines) == 1 and lines[0].strip().startswith("|"):
        # The source index can flatten Markdown blocks while retaining each row's outer pipes.
        lines = FLATTENED_ROW_BREAK.split(lines[0])
    return any("|" in header and "|" in separator and TABLE_SEPARATOR.fullmatch(separator.strip())
               for header, separator in zip(lines, lines[1:]))


def build_outline(units, source=None):
    units = sorted(units, key=lambda entry: entry.get("order", 0))
    if source is None:
        units = [unit for unit in units if os.path.basename(unit.get("source_file") or "").casefold()
                 not in CASE_FILES]
        counts = Counter(unit.get("source_id") for unit in units)
        if counts:
            source = counts.most_common(1)[0][0]

    sections = []
    figures_tables = []
    front_matter = []
    stack = []
    for unit in units:
        if unit.get("source_id") != source:
            continue
        uid, kind = unit["unit_id"], unit["kind"]
        page = unit.get("page")
        if kind == "heading":
            level = heading_level(unit)
            while stack and stack[-1]["level"] >= level:
                stack.pop()
            section = {
                "sec_id": "sec-{}".format(len(sections) + 1), "title": unit["text"], "level": level,
                "parent": stack[-1]["sec_id"] if stack else None, "unit_ids": [],
                "n_paragraphs": 0, "pages": set(), "first_unit": uid,
            }
            sections.append(section)
            stack.append(section)
        section = stack[-1] if stack and kind != "title" else None
        if section is None:
            front_matter.append(uid)
        else:
            section["unit_ids"].append(uid)
            section["n_paragraphs"] += kind == "paragraph"
            if page is not None:
                section["pages"].add(page)
        if kind in {"table", "caption"} or is_pipe_table(unit["text"]):
            label = CAPTION_LABEL.match(unit["text"])
            figures_tables.append({
                "unit_id": uid, "kind": "caption" if kind == "caption" else "table",
                "label": label["label"] if label else None,
                "caption": unit["text"], "page": page,
                "sec_id": section["sec_id"] if section else None,
            })
    for section in sections:
        section["pages"] = sorted(section["pages"]) or None
    return {"sections": sections, "figures_tables": figures_tables, "front_matter_unit_ids": front_matter}


def main():
    work = Path(os.environ.get("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description="按阅读顺序从原文单元生成章节树。")
    parser.add_argument("--units", required=True, type=Path)
    parser.add_argument("--source", help="指定 source_id，默认选取单元最多的论文来源")
    parser.add_argument("--out", type=Path, default=work / "outline.json")
    args = parser.parse_args()
    outline = build_outline(read_units(args.units), args.source)
    write_json(args.out, outline)
    sections = outline["sections"]
    limit = STDOUT_LIMIT - (len(sections) > STDOUT_LIMIT)
    for section in sections[:limit]:
        indent = "  " * min(section["level"] - 1, 12)
        print("{}{} {}".format(indent, section["sec_id"], " ".join(section["title"].split())))
    if len(sections) > limit:
        print("… 省略 {} 节，完整大纲见 {}".format(len(sections) - limit, args.out))
    elif not sections:
        print("无章节，大纲：{}".format(args.out))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
