#!/usr/bin/env python3


import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import sys
import tempfile


ENGLISH_WORD = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def read_text(path):
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            value = path.read_text(encoding=encoding)
            return value[1:] if value.startswith("\ufeff") else value
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as output:
        temporary = output.name
        try:
            output.write(value)
            output.close()
            os.replace(temporary, path)
        finally:
            output.close()
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


ABBREVIATION = re.compile(
    r"(?<!\w)(?i:et\s+al\.|e\.g\.|i\.e\.|Figs?\.|Eqs?\.|vs\.|No\.|Ref\.|cf\.|approx\.)"
    r"|(?<!\w)[A-Z]\.(?=\s+[A-Z])"
    r"|(?<=\d)\.(?=\d)"
)
SENTENCE_END = re.compile(r"""[.?!。？！]+["'”’»」』）)\]】]*""")
HEADING = re.compile(r"^ {0,3}(#+)[ \t]*(.*)$")
SECTION_NUMBER = r"\d+(?:\.\d+)*"
NUMBERED_HEADING = re.compile(r"^(?:#{1,6}\s+)?(" + SECTION_NUMBER + r")(?=\s|[.):、：]|$)")
REFERENCES = re.compile(
    r"^(?:#{1,6}\s+)?(?:" + SECTION_NUMBER + r"\.?\s*)?"
    r"(?i:references?|bibliography|literature\s+cited|works\s+cited|reference\s+list)\s*$|^参考文献\s*$")


def is_references(unit):
    """参考文献节：节名或标题本身是 References / Bibliography / 参考文献。"""
    names = [unit.get("section") or ""]
    if unit.get("kind") in {"heading", "title"}:
        names.append(unit.get("text") or "")
    return any(REFERENCES.match(" ".join(name.split())) for name in names)


def sentences(text, seg_id):
    protected = {
        pos for match in ABBREVIATION.finditer(text)
        for pos in range(match.start(), match.end()) if text[pos] == "."
    }
    parts = []
    start = 0
    for match in SENTENCE_END.finditer(text):
        if match.start() in protected and (len(match[0]) == 1 or match[0][1] not in ".?!。？！"):
            continue
        part = text[start:match.end()].strip()
        if part:
            parts.append(part)
        start = match.end()
    if text[start:].strip():
        parts.append(text[start:].strip())
    return [{"sid": "{}.s{}".format(seg_id, i), "text": part}
            for i, part in enumerate(parts, 1)]


def text_units(text):
    units = []
    section = None
    paragraph = []

    def add(kind, content, first, last, **metadata):
        units.append({"unit_id": "S1-l{}-l{}".format(first, last), "page": None,
                      "source_id": "S1", "section": section, "kind": kind, "text": content,
                      **metadata})

    def finish_paragraph():
        if paragraph:
            add("paragraph", "\n".join(line for _, line in paragraph).strip(),
                paragraph[0][0], paragraph[-1][0])
            paragraph.clear()

    for number, line in enumerate(text.splitlines(), 1):
        heading = HEADING.match(line)
        if heading or not line.strip():
            finish_paragraph()
        if heading:
            section = re.sub(r"\s+#+\s*$", "", heading[2]).strip()
            add("heading", section, number, number, level=len(heading[1]))
        elif line.strip():
            paragraph.append((number, line))
    finish_paragraph()
    return units


def select_units(units, first, last, parser):
    positions = {unit["unit_id"]: index for index, unit in enumerate(units)}
    for name, unit_id in (("--from-unit", first), ("--to-unit", last)):
        if unit_id is not None and unit_id not in positions:
            parser.error("{} 找不到 {}".format(name, unit_id))
    start = positions[first] if first is not None else 0
    stop = positions[last] + 1 if last is not None else len(units)
    if stop < start or (first is not None and last is not None and stop == start):
        parser.error("--from-unit 必须在 --to-unit 之前或与之相同")
    return units[start:stop]


def section_units(units, selectors):
    numbers, prefixes = set(), []
    for key in selectors:
        if re.fullmatch(SECTION_NUMBER + r"\.?", key):
            numbers.add(key.rstrip("."))
        else:
            prefixes.append(key)
    prefixes = tuple(prefixes)
    number_prefixes = tuple(key + "." for key in numbers)
    headings = {}
    by_source = defaultdict(list)
    explicit_titles = set()
    for index, unit in enumerate(units):
        kind = unit["kind"]
        if kind not in {"heading", "title"}:
            continue
        source = unit.get("source_id")
        title = " ".join(unit["text"].split()).casefold()
        match = NUMBERED_HEADING.match(title)
        number = match[1] if match else ""
        title_without_number = title[match.end():].lstrip(" .):、：") if match else title
        level = unit.get("level")
        if type(level) is not int or level < 1:
            level = number.count(".") + 1
        selected = (title.startswith(prefixes) or title_without_number.startswith(prefixes)
                    or number in numbers or number.startswith(number_prefixes))
        headings[index] = level, selected
        if kind == "title":
            explicit_titles.add(source)
        else:
            by_source[source].append((index, level))

    implicit_titles = {entries[0][0] for source, entries in by_source.items()
                       if source not in explicit_titles and len(entries) > 1
                       and entries[0][1] == 1 and all(level == 2 for _, level in entries[1:])}
    active_levels = {}
    for index, unit in enumerate(units):
        source = unit.get("source_id")
        if index in headings:
            level, selected = headings[index]
            if unit["kind"] == "title" or index in implicit_titles:
                active_levels.pop(source, None)
                if selected:
                    yield unit
                continue
            if source in active_levels and level <= active_levels[source]:
                del active_levels[source]
            if selected and source not in active_levels:
                active_levels[source] = level
        if source in active_levels:
            yield unit


def build_segments(units, merge, translate_references=False):
    segments = []
    previous = None
    for unit in units:
        kind = unit["kind"]
        if kind == "header_footer":
            continue
        content = unit["text"].strip()
        references = not translate_references and is_references(unit)
        if (merge and previous is not None and kind == previous["kind"] == "paragraph"
                and unit.get("source_id") == previous.get("source_id")
                and unit.get("source_file") == previous.get("source_file")
                and unit.get("section") == previous.get("section")
                and segments[-1]["text"] and segments[-1]["text"][-1] not in ".?!。？！:："
                and content and content[0].islower()):
            segment = segments[-1]
            if segment["text"].endswith("-"):
                segment["text"] = segment["text"][:-1] + content
            else:
                segment["text"] += " " + content
            segment["unit_ids"].append(unit["unit_id"])
        else:
            segment = {
                "seg_id": "P{:03d}".format(len(segments) + 1), "unit_ids": [unit["unit_id"]],
                "paragraph_ids": [],
                "page": unit.get("page"), "section": unit.get("section"), "kind": kind,
                # 表格也要译（表头、文字单元格）；只有独立公式不译。数字和缺失值标记由 trans_check 逐格核对
                # 参考文献列表默认保留原文（--translate-references 或 --sections 点名 References 时才译）
                "translate": kind != "equation" and not references, "text": content,
            }
            if references:
                segment["keep_reason"] = "references"
            if kind == "heading" and unit.get("level") is not None:
                segment["level"] = unit["level"]
            segments.append(segment)
        paragraph_id = unit.get("paragraph_id")
        if paragraph_id not in (None, ""):
            segment["paragraph_ids"].append(paragraph_id)
        previous = unit
    for segment in segments:
        segment["sentences"] = sentences(segment["text"], segment["seg_id"])
    return segments


def make_batches(segments, max_words):
    batches = []
    seg_ids = []
    size = 0  # Count half words so that Han characters can be added exactly.
    for segment in segments:
        text = segment["text"] if segment["translate"] else ""  # 不译的段（公式、参考文献）不占批次词数
        weight = 2 * sum(1 for _ in ENGLISH_WORD.finditer(text)) + len(HAN.findall(text))
        if seg_ids and size + weight > 2 * max_words:
            batches.append({"batch_id": "B{:02d}".format(len(batches) + 1),
                            "seg_ids": seg_ids, "words": (size + 1) // 2})
            seg_ids, size = [], 0
        seg_ids.append(segment["seg_id"])
        size += weight
    if seg_ids:
        batches.append({"batch_id": "B{:02d}".format(len(batches) + 1),
                        "seg_ids": seg_ids, "words": (size + 1) // 2})
    return batches


def main():
    parser = argparse.ArgumentParser(description="生成翻译段、句子和批次")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--units", type=Path)
    source.add_argument("--text", type=Path)
    parser.add_argument("--source", help="只保留指定 source_id 的单元")
    parser.add_argument("--sections", help="只保留指定章节，标题前缀或编号用逗号分隔")
    parser.add_argument("--out", type=Path, default=Path(os.getenv("CASE_WORK_DIR", "/app/work")) / "segments.json")
    parser.add_argument("--max-words", type=int, default=1400)
    parser.add_argument("--from-unit")
    parser.add_argument("--to-unit")
    parser.add_argument("--translate-references", action="store_true",
                        help="参考文献列表也翻译（默认保留原文，标 keep_reason=references）")
    args = parser.parse_args()
    if args.max_words < 1:
        parser.error("--max-words 必须为正整数")
    path = args.units if args.units is not None else args.text
    if not path.is_file():
        parser.error("找不到输入文件 {}".format(path))
    value = read_text(path)
    if args.units is not None:
        units = [json.loads(line) for line in value.split("\n") if line.strip()]
        units.sort(key=lambda unit: unit["order"])
    else:
        units = text_units(value)
    if args.source is not None:
        units = [unit for unit in units if unit.get("source_id") == args.source]
    selected = select_units(units, args.from_unit, args.to_unit, parser)
    translate_references = args.translate_references
    if args.sections is not None:
        selectors = [" ".join(key.split()).casefold() for key in args.sections.split(",") if key.strip()]
        if not selectors:
            parser.error("--sections 需要至少一个标题前缀或编号")
        included = {unit["unit_id"] for unit in section_units(units, selectors)}
        selected = [unit for unit in selected if unit["unit_id"] in included]
        translate_references = translate_references or any(REFERENCES.match(key) for key in selectors)
    if not selected:
        print("没有选中任何原文单元：检查 --source / --sections / --from-unit 是否与 units 里的 source_id、标题一致"
              "（show_units.py 可查看）；若原文是扫描件或没有文字层，按 SKILL.md 的异常处置记录 material_missing",
              file=sys.stderr)
        sys.exit(2)
    segments = build_segments(selected, args.units is not None, translate_references)
    batches = make_batches(segments, args.max_words)
    references = sum(segment.get("keep_reason") == "references" for segment in segments)
    counts = {"segments": len(segments), "batches": len(batches),
              "translatable": sum(segment["translate"] for segment in segments),
              "references_kept": references,
              "sentences": sum(len(segment["sentences"]) for segment in segments),
              "oversize_batches": sum(batch["words"] > args.max_words for batch in batches)}
    write_json(args.out, {"segments": segments, "batches": batches, "counts": counts})
    print("{} 段（待译 {}{}），{} 批（{} 批超限） → {}".format(
        len(segments), counts["translatable"],
        "，参考文献 {} 段保留原文".format(references) if references else "",
        len(batches), counts["oversize_batches"], args.out))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
