#!/usr/bin/env python3


import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field, replace
import io
import json
import os
from pathlib import Path
import re
import shutil
from statistics import median
import struct
import subprocess
import sys
import tempfile
import time
from typing import Optional
import unicodedata
from xml.etree import ElementTree as ET


try:
    import fitz
except ImportError:
    fitz = None

if fitz is not None and not hasattr(fitz, "Document"):
    fitz = None


try:
    import pypdf
except ImportError:
    pypdf = None


def page_ranges(value):
    ranges = []
    for part in value.split(","):
        match = re.fullmatch(r"\s*([0-9]+)(?:\s*-\s*([0-9]+))?\s*", part)
        if not match:
            raise argparse.ArgumentTypeError("页码格式应为 1-3,5")
        start, end = int(match[1]), int(match[2] or match[1])
        if start < 1 or end < start:
            raise argparse.ArgumentTypeError("页码必须为正，且区间起点不能大于终点")
        ranges.append((start, end))
    return ranges


def selected_pages(ranges, total, parser):
    if ranges is None:
        return range(1, total + 1)
    if any(end > total for _, end in ranges):
        parser.error("所选页码超过 PDF 的 {} 页".format(total))
    return sorted({page for start, end in ranges for page in range(start, end + 1)})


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


def dehyphenate(text):
    return re.sub(
        r"-[ \t]*\r?\n[ \t]*([^\W\d_])",
        lambda match: match[1] if match[1].islower() else match[0],
        text,
    )


def normalize_text(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = dehyphenate(text).translate(str.maketrans("‘’“”‐‑‒–—−", "''\"\"------"))
    return " ".join(text.split()).casefold()


def is_cjk(char):
    code = ord(char)
    return (0x2E80 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0x3000 <= code <= 0x303F
            or 0xFF00 <= code <= 0xFFEF or 0x20000 <= code <= 0x2FA1F)


def flatten_lines(text):
    """合并行：西文行之间加空格，中日韩文字两侧换行直接相连。"""
    out = ""
    for line in dehyphenate(text).splitlines():
        line = line.strip()
        if not line:
            continue
        if out and not (is_cjk(out[-1]) or is_cjk(line[0])):
            out += " "
        out += line
    return out.strip()


def union_bbox(boxes):
    boxes = list(boxes)
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def text_layer_stats(text):
    total = garbled = 0
    for char in text:
        if not char.isspace():
            total += 1
            garbled += char == "\ufffd" or unicodedata.category(char) == "Co"
    ratio = garbled / total if total else 0.0
    return total, ratio, total >= 20 and ratio <= 0.3


def issue(severity, code, message, **where):
    return {"severity": severity, "code": code, "message": message, "where": where}


def write_report(path, script, counts, issues, **details):
    ok = all(item["severity"] != "error" for item in issues)
    write_json(path, {"script": script, "ok": ok, "counts": counts, "issues": issues, **details})


@dataclass
class Line:
    bbox: tuple
    text: str
    size: Optional[float] = None
    bold: bool = False
    note_marker: bool = False


@dataclass
class Block:
    bbox: tuple
    text: str
    lines: list = field(default_factory=list)
    size: Optional[float] = None
    bold: bool = False
    kind: str = "paragraph"
    level: Optional[int] = None
    column: int = 0
    band: int = 0
    spanning: bool = False
    ocr_conf: Optional[float] = None
    split_before: bool = False


CAPTION = re.compile(r"^(?:Figure\s+\d+|Fig\.\s*\d+|Table\s+\d+|[图表]\s*\d+)", re.IGNORECASE)
TABLE_CAPTION = re.compile(r"^(?:Table\s+\d+|表\s*\d+)", re.IGNORECASE)
NOTE_MARKER = re.compile(r"^[†‡*§¶⁰¹²³⁴⁵⁶⁷⁸⁹]")
NUMBERED = re.compile(r"^(?P<number>\d+(?:\.\d+)*|[IVXLCDM]+\.|[A-Z]\.)(?:[.)]?\s+|[、）]\s*)")
PAGE_NUMBER = re.compile(r"(?:page\s+)?[-–—]?\s*\d+\s*[-–—]?", re.IGNORECASE)
REFERENCE = re.compile(r"(?<!\S)\[\d+\]")
FORMULA_NUMBER = re.compile(r"[（(]\s*\d+(?:[.-]\d+)*[a-z]?\s*[）)]\s*$")
REFERENCE_NAMES = {"references", "bibliography", "literature cited", "参考文献"}
SECTION_NAMES = REFERENCE_NAMES | {
    "abstract", "summary", "introduction", "background", "related work",
    "method", "methods", "methodology", "materials and methods", "materials & methods",
    "experimental methods", "experimental setup", "experiments", "results", "discussion",
    "results and discussion", "conclusion", "conclusions", "acknowledgments", "acknowledgements",
    "supplementary material", "supplementary materials", "supplementary information",
    "data availability", "funding", "limitations", "appendix",
    "摘要", "引言", "绪论", "背景", "方法", "材料与方法", "实验", "结果", "讨论",
    "结果与讨论", "结论", "致谢", "附录", "补充材料",
}


def block_from_lines(lines, kind="paragraph", ocr_conf=None):
    ordered = sorted(lines, key=lambda line: (line.bbox[1], line.bbox[0]))
    fonts = [line.size for line in ordered if line.size is not None]
    return Block(
        bbox=union_bbox(line.bbox for line in ordered),
        text=flatten_lines("\n".join(line.text for line in ordered)), lines=ordered,
        size=max(fonts) if fonts else None, bold=any(line.bold for line in ordered), kind=kind,
        ocr_conf=ocr_conf,
    )


def pdf_line(item):
    spans = [span for span in item["spans"] if span["text"].strip()]
    # Keep space-only spans in the emitted text. Font metadata uses visible spans.
    text = "".join(span["text"] for span in item["spans"]).strip()
    if not text:
        return None
    largest = max(spans, key=lambda span: span["size"])
    bold = bool(largest["flags"] & 16) or "bold" in largest["font"].lower()
    first = spans[0]
    note_marker = bool(first["flags"] & 1 and re.match(r"\d", first["text"].lstrip()))
    return Line(tuple(item["bbox"]), text, largest["size"], bold, note_marker)


def fitz_blocks(page, width):
    defaults = getattr(fitz, "TEXTFLAGS_DICT", None)
    options = {"flags": defaults & ~fitz.TEXT_PRESERVE_IMAGES} if defaults is not None else {}
    blocks = []
    for native in page.get_text("dict", **options)["blocks"]:
        lines = [line for line in map(pdf_line, native.get("lines", [])) if line is not None]
        if lines:
            blocks.extend(split_native_block(lines, width))
    return blocks


def fits_inside(box, bounds, tolerance=1):
    return all(bounds[i] - tolerance <= box[i] for i in (0, 1)) and all(
        box[i] <= bounds[i] + tolerance for i in (2, 3)
    )


def cell_text(cell):
    return " ".join(line.strip() for line in cell.strip().splitlines()) if cell is not None else ""


def integrate_tables(page, blocks):
    if not hasattr(page, "find_tables") or not blocks:
        return blocks
    tables = []
    for table in page.find_tables().tables:
        rows = table.extract()
        width = max([table.col_count] + [len(row) for row in rows])
        cells = [[cell_text(cell) for cell in row] for row in rows]
        table_text = "\n".join(" | ".join(row + [""] * (width - len(row))) for row in cells)
        if any(cell for row in cells for cell in row):
            tables.append(Block(tuple(table.bbox), table_text, kind="table"))
    keep = []
    for block in blocks:
        lines = [line for line in block.lines
                 if not any(fits_inside(line.bbox, table.bbox) for table in tables)]
        if len(lines) == len(block.lines):
            keep.append(block)
        elif lines:
            keep.append(block_from_lines(lines))
    return keep + tables


def page_info(number, width, height, backend, raw):
    chars, ratio, has_text = text_layer_stats(raw)
    return {"page": number, "width": width, "height": height, "backend": backend,
            "has_text_layer": has_text, "chars": chars, "garbled_ratio": ratio,
            "columns": 1, "header_footer_blocks": 0, "ocr_used": False, "unreadable": None}


def extract_fitz(pdf, args, parser, process_page, issues):
    with fitz.open(str(pdf)) as document:
        for number in selected_pages(args.pages, len(document), parser):
            page = document[number - 1]
            bounds = page.rect * page.derotation_matrix
            blocks = fitz_blocks(page, bounds.width)
            raw = "\n".join(line.text for block in blocks for line in block.lines)
            info = page_info(number, bounds.width, bounds.height, "pymupdf", raw)
            blocks = process_page(info, blocks, page)
            if not info["ocr_used"]:
                try:
                    blocks = integrate_tables(page, blocks)
                except (RuntimeError, ValueError):
                    issues.append(issue("warn", "TABLE_EXTRACTION_FAILED", "本页的表格识别失败",
                                        page=number))
            yield info, blocks


def extract_poppler(pdf, args, parser, command, process_page):
    output = subprocess.run([command, "-enc", "UTF-8", "-bbox-layout", str(pdf), "-"],
                            capture_output=True, timeout=20, check=True)
    root = ET.fromstring(output.stdout)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    pages = list(root.iter("page"))
    for number in selected_pages(args.pages, len(pages), parser):
        page = pages[number - 1]
        blocks = []
        for block in page.iter("block"):
            lines = []
            for line in block.iter("line"):
                words = list(line.iter("word"))
                text = " ".join(word.text or "" for word in words).strip()
                if text:
                    bounds = tuple(float(line.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
                    note_marker = (
                        len(words) >= 2 and (words[0].text or "").isdigit()
                        and float(words[0].get("yMax")) < float(words[1].get("yMax")) - 0.2 * (bounds[3] - bounds[1])
                    )
                    lines.append(Line(bounds, text, bounds[3] - bounds[1], note_marker=note_marker))
            if lines:
                blocks.append(block_from_lines(lines))
        raw = "\n".join(line.text for block in blocks for line in block.lines)
        info = page_info(number, float(page.attrib["width"]), float(page.attrib["height"]), "pdftotext", raw)
        blocks = collect_table_rows(blocks, info["width"])
        yield info, process_page(info, blocks, None)


def same_row(first, second):
    overlap = min(first[3], second[3]) - max(first[1], second[1])
    return overlap >= 0.6 * min(first[3] - first[1], second[3] - second[1])


def collect_table_rows(blocks, width):
    # Poppler emits the cells of a wide table as independent blocks across the gutter.
    # Regroup successive rows after a caption so they do not hide the prose columns.
    ordered = sorted(blocks, key=lambda block: (block.bbox[1], block.bbox[0]))
    consumed, tables = set(), []
    for i, caption in enumerate(ordered):
        if not TABLE_CAPTION.match(caption.text):
            continue
        start = i + 1
        rows = []
        bottom = caption.bbox[3]
        while start < len(ordered):
            first = ordered[start]
            if (len(first.lines) != 1 or first.bbox[0] < caption.bbox[0] - 12
                    or first.bbox[1] - bottom > 2 * caption.size
                    or TABLE_CAPTION.match(first.text)):
                break
            end = start + 1
            while end < len(ordered) and same_row(first.bbox, ordered[end].bbox):
                end += 1
            cells = sorted(ordered[start:end], key=lambda block: block.bbox[0])
            if (len(cells) < 3 or any(len(cell.lines) != 1 for cell in cells)
                    or cells[-1].bbox[2] - cells[0].bbox[0] <= 0.60 * width):
                break
            rows.append(cells)
            bottom = max(cell.bbox[3] for cell in cells)
            start = end
        if len(rows) >= 2:
            text = "\n".join(" | ".join(cell.text for cell in row) for row in rows)
            tables.append(Block(union_bbox(cell.bbox for row in rows for cell in row), text, kind="table"))
            consumed.update(range(i + 1, start))
    return [block for i, block in enumerate(ordered) if i not in consumed] + tables


def extract_pypdf(pdf, args, parser, process_page):
    with pdf.open("rb") as source:
        document = pypdf.PdfReader(source)
        for number in selected_pages(args.pages, len(document.pages), parser):
            page = document.pages[number - 1]
            raw = page.extract_text() or ""
            width, height = float(page.cropbox.width), float(page.cropbox.height)
            info = page_info(number, width, height, "pypdf", raw)
            text = flatten_lines(raw)
            blocks = [Block((0, 0, width, height), text, kind="other")] if text else []
            yield info, process_page(info, blocks, None)


def ocr_lines(output, project):
    groups = {}
    reader = csv.DictReader(io.StringIO(output.decode("utf-8", errors="replace")),
                            delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        word = (row.get("text") or "").strip()
        if not word or row.get("level") != "5":
            continue
        block_key = (row["block_num"], row["par_num"])
        lines, confidence = groups.setdefault(block_key, ({}, []))
        x, y = int(row["left"]), int(row["top"])
        bounds = (x, y, x + int(row["width"]), y + int(row["height"]))
        lines.setdefault(row["line_num"], []).append((word, project(bounds)))
        score = float(row["conf"])
        if score >= 0:
            confidence.append(score)
    result = []
    for lines, confidence in groups.values():
        values = [Line(union_bbox(bounds for _, bounds in line), " ".join(word for word, _ in line))
                  for line in lines.values()]
        average = round(sum(confidence) / len(confidence), 2) if confidence else None
        result.append(block_from_lines(values, ocr_conf=average))
    return result


def render_ocr_image(pdf, info, page, ppm, image, remaining):
    if page is not None:
        scale = 300 / 72
        page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(str(image))
        display_width, display_height = page.rect.width, page.rect.height
    else:
        number = str(info["page"])
        subprocess.run([ppm, "-f", number, "-l", number, "-r", "300", "-singlefile", "-png",
                        str(pdf), str(image.with_suffix(""))],
                       capture_output=True, check=True, timeout=remaining())
        display_width, display_height = info["width"], info["height"]

    with image.open("rb") as source:
        width, height = struct.unpack(">II", source.read(24)[16:24])

    def project(box):
        projected = (box[0] * display_width / width, box[1] * display_height / height,
                     box[2] * display_width / width, box[3] * display_height / height)
        if page is not None and page.rotation:
            return tuple(fitz.Rect(projected) * page.derotation_matrix)
        return projected

    return project


def ocr_processor(pdf, args, issues, deadline):
    tesseract = shutil.which("tesseract") if args.ocr != "off" else None
    ppm = shutil.which("pdftoppm") if tesseract else None
    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("OCR 超过本次运行的时间预算")
        return min(seconds, 10)

    def process_page(info, blocks, page):
        needs_ocr = args.ocr == "force" or (args.ocr == "auto" and not info["has_text_layer"])
        reason = "no_text_layer"
        if needs_ocr:
            if not tesseract:
                reason = "no_text_layer_and_no_ocr"
            elif page is None and ppm is None:
                reason = "no_ocr_renderer"
            else:
                try:
                    remaining()
                    with tempfile.TemporaryDirectory() as directory:
                        image = Path(directory) / "page.png"
                        project = render_ocr_image(pdf, info, page, ppm, image, remaining)
                        result = subprocess.run([tesseract, str(image), "stdout", "-l", args.ocr_lang, "tsv"],
                                                capture_output=True, check=True, timeout=remaining())
                        recovered = ocr_lines(result.stdout, project)
                    if recovered:
                        info["ocr_used"] = True
                        return recovered
                    reason = "ocr_no_text"
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, struct.error):
                    reason = "ocr_failed"
            if info["has_text_layer"]:
                issues.append(issue("warn", "OCR_FAILED", "未取得 OCR 文字，保留原文字层",
                                    page=info["page"], reason=reason))
        if not info["has_text_layer"]:
            info["unreadable"] = reason
            issues.append(issue("warn", "PAGE_UNREADABLE", "页面无法取得可用文字",
                                page=info["page"], reason=reason))
        return blocks

    return process_page


def mark_headers(pages):
    occurrences = defaultdict(set)
    candidates = []
    for info, blocks in pages:
        height = info["height"]
        for block in blocks:
            if block.kind != "paragraph":
                continue
            if block.bbox[3] <= height * 0.08:
                edge = "top"
            elif block.bbox[1] >= height * 0.92:
                edge = "bottom"
            else:
                continue
            value = normalize_text(block.text)
            if PAGE_NUMBER.fullmatch(value):
                block.kind = "header_footer"
                continue
            key = (edge, " ".join(re.sub(r"\d+", "", value).split()))
            if key[1]:
                occurrences[key].add(info["page"])
                candidates.append((block, key))
    for block, key in candidates:
        count = len(occurrences[key])
        if count >= 2 and count * 2 >= len(pages):
            block.kind = "header_footer"


def heading_name(text):
    return normalize_text(NUMBERED.sub("", text, count=1)).rstrip(" .:：。")


def body_font_size(pages):
    sizes = []
    for _, blocks in pages:
        for block in blocks:
            if block.kind == "paragraph" and not CAPTION.match(block.text):
                for line in block.lines:
                    if line.size is not None:
                        sizes.extend([line.size] * len(line.text.strip()))
    return median(sizes) if sizes else None


def starts_note(line):
    return line.note_marker or NOTE_MARKER.match(line.text)


def split_sized_blocks(blocks, body_size):
    if body_size is None:
        return blocks
    result = []
    large_size = body_size * 1.1
    for block in blocks:
        if block.kind != "paragraph" or len(block.lines) < 2:
            result.append(block)
            continue
        start = 0
        for i, (before, after) in enumerate(zip(block.lines, block.lines[1:]), 1):
            if before.size is None or after.size is None or same_row(before.bbox, after.bbox):
                continue
            size_jump = (before.size >= large_size) != (after.size >= large_size)
            note_start = starts_note(after) and after.size < body_size <= before.size
            if size_jump or note_start:
                part = block_from_lines(block.lines[start:i])
                part.split_before = start > 0
                result.append(part)
                start = i
        if start:
            part = block_from_lines(block.lines[start:])
            part.split_before = True
            result.append(part)
        else:
            result.append(block)
    return result


def mark_footnotes(info, blocks, body_size):
    if body_size is None:
        return
    height = info["height"]
    footer_top = min((block.bbox[1] for block in blocks
                      if block.kind == "header_footer" and block.bbox[1] >= 0.65 * height),
                     default=height)
    notes, body_bottom = [], 0
    for block in blocks:
        if block.kind == "header_footer":
            continue
        if (block.kind == "paragraph" and block.lines and block.size is not None
                and block.size < body_size and starts_note(block.lines[0])
                and 0.65 * height <= block.bbox[1] and block.bbox[3] <= footer_top):
            notes.append(block)
        elif block.bbox[1] < min(footer_top, 0.92 * height):
            body_bottom = max(body_bottom, block.bbox[3])
    for block in notes:
        if body_bottom <= block.bbox[1]:
            block.kind = "footnote"


def join_equation_numbers(blocks, width):
    paired = set()
    for number in blocks:
        if number.kind != "paragraph" or not FORMULA_NUMBER.fullmatch(number.text):
            continue
        candidates = [block for block in blocks
                      if block.kind == "paragraph" and is_equation(block.text)
                      and not FORMULA_NUMBER.search(block.text)
                      and 0 <= number.bbox[0] - block.bbox[2] <= 0.4 * width
                      and same_row(number.bbox, block.bbox)]
        if candidates:
            expression = max(candidates, key=lambda block: block.bbox[2])
            expression.text += " " + number.text
            expression.bbox = union_bbox((expression.bbox, number.bbox))
            paired.add(id(number))
    return [block for block in blocks if id(block) not in paired]


def mark_kinds(pages, body_size):
    for _, blocks in pages:
        for block in blocks:
            if block.kind != "paragraph":
                continue
            if CAPTION.match(block.text):
                block.kind = "caption"
            elif not REFERENCE.match(block.text) and is_equation(block.text):
                block.kind = "equation"

    for info, blocks in pages:
        if info["page"] == 1:
            candidates = [block for block in blocks if block.size is not None
                          and block.kind == "paragraph"]
            if candidates:
                title = min(candidates, key=lambda block: (-block.size, block.bbox[1], block.bbox[0]))
                if body_size is None or title.size >= body_size * 1.1:
                    title.kind = "title"

    for _, blocks in pages:
        for block in blocks:
            if block.kind != "paragraph":
                continue
            number = NUMBERED.match(block.text)
            name = heading_name(block.text)
            if block.text.rstrip().endswith(("。", "！", "？", "；", "，")) or len(block.text) > 200:
                continue
            relative_size = block.size / body_size if body_size and block.size else 0
            if (name in SECTION_NAMES or re.fullmatch(r"appendix(?: [a-z0-9]+)?", name)
                    or (number and len(block.lines) == 1 and len(block.text.split()) <= 12
                        and (block.bold or relative_size >= 1.02))
                    or relative_size >= 1.15):
                block.kind = "heading"
                block.level = 1 + number["number"].count(".") if number and number["number"][0].isdigit() else 1


def gutter_candidates(blocks, width, fraction):
    x_sorted = sorted(blocks, key=lambda block: block.bbox[0])
    right_edge = x_sorted[0].bbox[2]
    expected = width * fraction
    candidates = []
    for block in x_sorted[1:]:
        x0, _, x1, _ = block.bbox
        if x0 - right_edge >= width * 0.008:
            gutter = min(max(expected, right_edge), x0)
            if abs(gutter - expected) <= width * 0.14:
                candidates.append((abs(gutter - expected), -(x0 - right_edge), (x0 + right_edge) / 2))
        right_edge = max(right_edge, x1)
    return [gutter for _, _, gutter in sorted(candidates)]


def form_columns(blocks, gutters):
    groups = [[] for _ in range(len(gutters) + 1)]
    for block in blocks:
        groups[sum(block.bbox[0] > gutter for gutter in gutters)].append(block)
    if not all(groups):
        return None
    intervals = [(min(block.bbox[1] for block in group), max(block.bbox[3] for block in group))
                 for group in groups]
    heights = [line.bbox[3] - line.bbox[1] for block in blocks for line in block.lines]
    slack = (median(heights) if heights else 12) * 1.5
    if any(min(left[1], right[1]) + slack < max(left[0], right[0])
           for left, right in zip(intervals, intervals[1:])):
        return None
    return groups


def column_groups(blocks, width):
    if len(blocks) < 2:
        return [blocks]
    if len(blocks) >= 3:
        for left in gutter_candidates(blocks, width, 1 / 3):
            for right in gutter_candidates(blocks, width, 2 / 3):
                if right - left >= width * 0.16:
                    groups = form_columns(blocks, (left, right))
                    if groups:
                        return groups
    for gutter in gutter_candidates(blocks, width, 0.5):
        groups = form_columns(blocks, (gutter,))
        if groups:
            return groups
    return [blocks]


def split_native_block(lines, width):
    # MuPDF sometimes groups separate columns at the same baseline into one block.
    ordered = sorted(lines, key=lambda line: (line.bbox[1], line.bbox[0]))
    for first, second in zip(ordered, ordered[1:]):
        left, right = sorted((first.bbox, second.bbox))
        height = min(left[3] - left[1], right[3] - right[1])
        if abs(left[1] - right[1]) <= height * 0.45 and right[0] - left[2] >= height * 1.5:
            groups = column_groups([block_from_lines([line]) for line in ordered], width)
            return [block_from_lines([block.lines[0] for block in group]) for group in groups]
    return [block_from_lines(ordered)]


def reading_order(blocks, width, height):
    result, band, notes, footers = [], [], [], []
    columns = 1
    band_id = 0
    tables = [block for block in blocks if block.kind == "table"]

    def finish_band():
        nonlocal columns, band_id
        groups = column_groups(band, width)
        columns = max(columns, len(groups))
        for number, group in enumerate(groups):
            for block in sorted(group, key=lambda item: (item.bbox[1], item.bbox[0])):
                block.column, block.band = number, band_id
                result.append(block)
        band.clear()
        band_id += 1

    for block in sorted(blocks, key=lambda item: (item.bbox[1], item.bbox[0])):
        if block.kind == "footnote":
            notes.append(block)
            continue
        if block.kind == "header_footer" and block.bbox[1] >= 0.65 * height:
            footers.append(block)
            continue
        block.spanning = block.bbox[2] - block.bbox[0] > 0.60 * width
        if not block.spanning and block.kind == "caption" and TABLE_CAPTION.match(block.text):
            x0, y0, x1, y1 = block.bbox
            nearby = [(max(y0 - bottom, top - y1), right - left)
                      for left, top, right, bottom in (table.bbox for table in tables)
                      if min(x1, right) > max(x0, left) and 0 <= max(y0 - bottom, top - y1) <= 40]
            if nearby:
                block.spanning = min(nearby)[1] > 0.60 * width
        if block.spanning or block.kind in {"title", "header_footer"}:
            finish_band()
            block.band = band_id
            result.append(block)
            band_id += 1
        else:
            band.append(block)
    finish_band()
    return result + notes + footers, columns


def is_equation(text):
    chars = [char for char in text if not char.isspace()]
    signs = sum(unicodedata.category(char) == "Sm" or char in "=+−*/^<>"
                for char in chars)
    if FORMULA_NUMBER.search(text) and (signs or (len(text) <= 120 and len(text.split()) <= 12)):
        return True
    return bool(chars) and signs / len(chars) >= 0.20


PARAGRAPH_END = tuple(".!?。！？：:；;")
LIST_START = re.compile(r"^\s*([-•·▪●*]|\(?\d{1,2}[.)、]|[（(][一二三四五六七八九十\d]+[）)]|[一二三四五六七八九十]+、)\s*")


def adjacent_paragraphs(first, second, column_right=None, single_column=False):
    """判断两块是否是同一段落被拆开的连续行。

    规则：同带同栏、字号相近、后块不比前块缩进；行间距不超过 1.25 倍行高（兼容 1.5–2 倍行距）。
    间距较大或上一行是写到栏右侧之前就结束的短行时，要求上一行"写满"才算续行；
    句末之后若出现新句且间距大于正常行距，也保留段落边界。
    """
    same_band = single_column or first.band == second.band or (first.spanning and second.spanning)
    if (first.kind != "paragraph" or second.kind != "paragraph" or not same_band or second.split_before
            or (not single_column and first.column != second.column)
            or first.size is None or second.size is None or abs(first.size - second.size) >= 0.5):
        return False
    size = max(first.size, second.size)
    dx = second.bbox[0] - first.bbox[0]
    if dx >= 3 or -dx > 2.5 * size:
        return False
    if LIST_START.match(second.text):
        return False
    last_line = first.lines[-1].bbox
    line_height = last_line[3] - last_line[1]
    gap = second.bbox[1] - first.bbox[3]
    if gap < -0.5 * line_height or gap >= 1.25 * line_height:
        return False
    right = column_right if column_right is not None else first.bbox[2]
    full = last_line[2] >= right - 2 * size
    ends = first.text.rstrip().endswith(PARAGRAPH_END)
    if not full and ends:
        return False
    start = second.text.lstrip("\"'“‘（(")[:1]
    if ends and start and (start.isupper() or is_cjk(start)):
        line_gaps = [after.bbox[1] - before.bbox[3]
                     for before, after in zip(first.lines, first.lines[1:])
                     if not same_row(before.bbox, after.bbox)]
        normal_gap = median(line_gaps) if line_gaps else 0
        if gap > normal_gap + 0.2 * line_height:
            return False
    if gap >= 0.8 * line_height and not full:
        return False
    return True


def merge_paragraphs(blocks, single_column=False):
    """单栏页面忽略"带"和"栏"的划分（整行宽的正文行会被标成通栏块，但它们是同一栏的连续行）。"""
    key_of = (lambda b: 0) if single_column else (lambda b: (b.band, b.column))
    right = {}
    for block in blocks:
        if block.kind == "paragraph":
            key = key_of(block)
            right[key] = max(right.get(key, block.bbox[2]), block.bbox[2])
    result = []
    for block in blocks:
        if result and adjacent_paragraphs(result[-1], block, right.get(key_of(result[-1])), single_column):
            before = result[-1]
            joined = block_from_lines(before.lines + block.lines)
            joined.column, joined.band = before.column, before.band
            joined.spanning = before.spanning and block.spanning
            result[-1] = joined
        else:
            result.append(block)
    return result


def split_references(block):
    offsets = []
    position = 0
    for line in block.lines:
        end = position + len(line.text)
        offsets.append((position, end, line.bbox))
        position = end + 1
    native = "\n".join(line.text for line in block.lines) if block.lines else block.text
    markers = list(REFERENCE.finditer(native))
    if len(markers) < 2:
        yield block
        return
    cuts = [0] + [marker.start() for marker in markers[1:]] + [len(native)]
    for start, end in zip(cuts, cuts[1:]):
        bounds = [box for left, right, box in offsets if left < end and start < right]
        yield replace(block, text=flatten_lines(native[start:end]),
                      bbox=union_bbox(bounds) if bounds else block.bbox)


def make_units(pdf, pages):
    result = []
    section = None
    in_references = False
    for info, blocks in pages:
        ordered, columns = reading_order(blocks, info["width"], info["height"])
        info["columns"] = columns
        info["header_footer_blocks"] = sum(block.kind == "header_footer" for block in ordered)
        for block in ordered:
            if block.kind in {"heading", "title"}:
                in_references = block.kind == "heading" and heading_name(block.text) in REFERENCE_NAMES
            if in_references and block.kind == "paragraph":
                block.kind = "reference"

        number = 0
        for block in merge_paragraphs(ordered, single_column=columns == 1):
            if block.kind in {"heading", "title"}:
                section = block.text
            parts = split_references(block) if block.kind == "reference" else (block,)
            for part in parts:
                number += 1
                location = "p{}-b{}".format(info["page"], number)
                unit = {"unit_id": "S1-" + location, "source_id": "S1", "source_file": str(pdf),
                        "kind": part.kind, "page": info["page"], "bbox": list(part.bbox),
                        "section": section, "order": len(result), "text": part.text,
                        "loc": {"type": "pdf_block", "value": location}}
                if part.level is not None:
                    unit["level"] = part.level
                if info["ocr_used"]:
                    unit.update(ocr=True, ocr_conf=part.ocr_conf)
                result.append(unit)
    return result


def markdown(units):
    parts = []
    for block in units:
        kind, content = block["kind"], block["text"]
        if kind == "header_footer":
            continue
        if kind == "title":
            content = "# " + content
        elif kind == "heading":
            content = "#" * (block["level"] + 1) + " " + content
        elif kind == "caption":
            content = "*" + content + "*"
        elif kind == "equation":
            fence = "\x60" * max([3] + [len(run) + 1 for run in re.findall(r"\x60+", content)])
            content = "{}text\n{}\n{}".format(fence, content, fence)
        parts.append("<!-- {} -->\n{}".format(block["unit_id"], content))
    return "\n\n".join(parts) + ("\n" if parts else "")


def extract_pages(pdf, args, parser, issues):
    command = shutil.which("pdftotext")
    available = {"pymupdf": fitz is not None, "pdftotext": command is not None, "pypdf": pypdf is not None}
    choices = available if args.backend == "auto" else [args.backend]
    deadline = time.monotonic() + 27
    for backend in choices:
        if not available[backend]:
            continue
        attempt_issues = []
        process_page = ocr_processor(pdf, args, attempt_issues, deadline)
        try:
            if backend == "pymupdf":
                pages = list(extract_fitz(pdf, args, parser, process_page, attempt_issues))
            elif backend == "pdftotext":
                pages = list(extract_poppler(pdf, args, parser, command, process_page))
            else:
                attempt_issues.append(issue("warn", "LAYOUT_BACKEND_DEGRADED", "pypdf 仅能提取整页文字"))
                pages = list(extract_pypdf(pdf, args, parser, process_page))
        except Exception as exc:
            issues.append(issue("warn", "LAYOUT_EXTRACTION_FAILED", " ".join(str(exc).split()), backend=backend))
            continue
        issues.extend(attempt_issues)
        return pages
    issues.append(issue("error", "LAYOUT_BACKEND_DEGRADED", "没有可用的 PDF 原文提取结果", backend=args.backend))
    return []


def main():
    work = Path(os.getenv("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description="提取 PDF 原文块、阅读顺序和页级状态")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=work / "r01")
    parser.add_argument("--pages", type=page_ranges)
    parser.add_argument("--ocr", choices=("auto", "off", "force"), default="auto")
    parser.add_argument("--ocr-lang", default="eng")
    parser.add_argument("--backend", choices=("auto", "pymupdf", "pdftotext", "pypdf"), default="auto")
    parser.add_argument("--report", type=Path, default=work / "checks/pdf_layout.json")
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error("找不到输入文件 {}".format(args.pdf))
    paths = [args.out_dir / name for name in ("blocks.jsonl", "document.md", "pages.json")]
    if args.report.resolve() in {path.resolve() for path in paths}:
        parser.error("--report 必须与布局输出文件分开")

    pdf = args.pdf.resolve()
    issues = []
    pages = extract_pages(pdf, args, parser, issues)
    mark_headers(pages)
    body_size = body_font_size(pages)
    for index, (info, blocks) in enumerate(pages):
        blocks = split_sized_blocks(blocks, body_size)
        mark_footnotes(info, blocks, body_size)
        pages[index] = info, join_equation_numbers(blocks, info["width"])
    mark_kinds(pages, body_size)
    units = make_units(pdf, pages)
    metadata = [info for info, _ in pages]
    write_text(args.out_dir / "blocks.jsonl",
               "".join(json.dumps(unit, ensure_ascii=False) + "\n" for unit in units))
    write_text(args.out_dir / "document.md", markdown(units))
    write_json(args.out_dir / "pages.json", metadata)
    counts = {"pages": len(pages), "blocks": len(units),
              "by_kind": dict(Counter(unit["kind"] for unit in units)),
              "unreadable_pages": sum(info["unreadable"] is not None for info in metadata),
              "ocr_pages": sum(info["ocr_used"] for info in metadata)}
    write_report(args.report, "pdf_layout", counts, issues)
    print("{} 页、{} 块，{} 页不可读 → {}".format(
        counts["pages"], counts["blocks"], counts["unreadable_pages"], args.out_dir))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
