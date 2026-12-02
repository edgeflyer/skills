#!/usr/bin/env python3


import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import unicodedata
from xml.etree import ElementTree as ET


try:
    import fitz
except ImportError:
    fitz = None

if fitz is not None and not hasattr(fitz, "Document"):
    fitz = None


try:
    import pdfplumber
except ImportError:
    pdfplumber = None


# 编号后紧跟小写单词或中文引述动词的是正文句（"Table 1 lists …"、"表1 列出了 …"），不当作表题注
TABLE_CAPTION = re.compile(r"^(?:Table\s+\d+|表\s*\d+)(?!\d)(?!(?-i:[a-z]?\s+[a-z]))"
                           r"(?!\s*(?:展示|显示|表明|给出|列出|列举|比较|对比|总结|汇总|概括|说明|描述|呈现|反映|"
                           r"记录|所示|可见|中|为|是|和|与|及|、))", re.IGNORECASE)
TABLE_END = re.compile(r"^(?:Notes?\s*[:.]|注\s*[:：]|Fig(?:ure)?\.?\s+\d+|图\s*\d+)", re.IGNORECASE)
NUMERIC_CELL = re.compile(r"[<>≤≥≈±$\s+−\-\d.,%eE]+")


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


def flatten_lines(text):
    return " ".join(dehyphenate(text).splitlines()).strip()


def union_bbox(boxes):
    boxes = list(boxes)
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def issue(severity, code, message, **where):
    return {"severity": severity, "code": code, "message": message, "where": where}


def write_report(path, script, counts, issues, **details):
    ok = all(item["severity"] != "error" for item in issues)
    write_json(path, {"script": script, "ok": ok, "counts": counts, "issues": issues, **details})


def caption_for(box, labels):
    x0, y0, x1, y1 = box
    nearby = []
    for label_box, value in labels:
        if not TABLE_CAPTION.match(value):
            continue
        lx0, ly0, lx1, ly1 = label_box
        if min(x1, lx1) <= max(x0, lx0):
            continue
        if 0 <= y0 - ly1 <= 40:
            nearby.append((y0 - ly1, 0, lx0, value))
        elif 0 <= ly0 - y1 <= 40:
            nearby.append((ly0 - y1, 1, lx0, value))
    return min(nearby)[-1] if nearby else None


def fitz_labels(page):
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        lines = sorted(block.get("lines", []), key=lambda line: (line["bbox"][1], line["bbox"][0]))
        yield from caption_lines([
            (line["bbox"], "".join(span["text"] for span in line["spans"]).strip())
            for line in lines
        ])


def caption_lines(lines):
    for index, (box, value) in enumerate(lines):
        if not TABLE_CAPTION.match(value):
            continue
        label = [(box, value)]
        for next_box, next_value in lines[index + 1:]:
            last = label[-1][0]
            height = last[3] - last[1]
            if (not next_value or TABLE_CAPTION.match(next_value) or abs(next_box[0] - box[0]) > 12
                    or not 0.6 * height <= next_box[1] - last[1] <= 1.5 * height):
                break
            label.append((next_box, next_value))
        yield union_bbox(bbox for bbox, _ in label), flatten_lines("\n".join(text for _, text in label))


def plumber_labels(words):
    words = sorted(words, key=lambda word: (word["top"], word["x0"]))
    line = []
    for word in words:
        if line and (abs(word["top"] - line[0]["top"]) > 3 or word["x0"] - line[-1]["x1"] > 20):
            yield word_line(line)
            line = []
        line.append(word)
    if line:
        yield word_line(line)


def word_line(line):
    line = sorted(line, key=lambda word: word["x0"])
    return (union_bbox((word["x0"], word["top"], word["x1"], word["bottom"]) for word in line),
            " ".join(word["text"] for word in line))


def cell_text(cell):
    return " ".join(line.strip() for line in cell.strip().splitlines()) if cell is not None else ""


def clean_rows(rows, n_cols=0):
    rows = [[cell_text(cell) for cell in row] for row in rows]
    n_cols = max([n_cols] + [len(row) for row in rows])
    return [row + [""] * (n_cols - len(row)) for row in rows], n_cols


def infer_header(rows):
    if not rows:
        return None
    # A change from labels to numeric values in the same column marks the end of the header.
    for index, row in enumerate(rows):
        numeric = [col for col, value in enumerate(row)
                   if NUMERIC_CELL.fullmatch(value) and any(char.isdigit() for char in value)]
        if numeric:
            if any(re.search(r"[^\W\d_]", earlier[col]) for earlier in rows[:index] for col in numeric):
                return index
            break
    # Group labels can occupy just the first cell of a span, above a full row of labels.
    for index, row in enumerate(rows[:-1]):
        if all(row):
            if index:
                return index + 1
            break
    return None


def table_record(number, box, caption, rows, columns, method, header_rows):
    return {"page": number, "bbox": list(box), "caption": caption, "n_rows": len(rows),
            "n_cols": columns, "header_rows": header_rows, "rows": rows, "method": method,
            "continued_from": None}


def ruled_tables(page, method, number, labels):
    found = page.find_tables()
    tables = found.tables if method == "pymupdf" else found
    for table in tables:
        rows, columns = clean_rows(table.extract(), getattr(table, "col_count", 0))
        header = getattr(table, "header", None)
        header_rows = infer_header(rows)
        if header_rows is None and header is not None:
            header_rows = int(not header.external and bool(rows))
        yield table_record(number, table.bbox, caption_for(table.bbox, labels),
                           rows, columns, method, header_rows)


def mid_y(box):
    return (box[1] + box[3]) / 2


def visual_rows(words):
    """Cluster words on each baseline, then group words separated by ordinary spaces."""
    if not words:
        return []
    height = median(word[3] - word[1] for word in words)
    groups = []
    for word in sorted(words, key=mid_y):
        if not groups or mid_y(word) - mid_y(groups[-1][0]) > max(2, 0.3 * height):
            groups.append([])
        groups[-1].append(word)
    rows = []
    for group in groups:
        cells = []
        for word in sorted(group, key=lambda item: item[0]):
            if not cells or word[0] - cells[-1][-1][2] > max(4, 0.65 * height):
                cells.append([])
            cells[-1].append(word)
        rows.append([(*union_bbox(cell), " ".join(word[4] for word in cell)) for cell in cells])
    return rows


def column_distance(cell, anchor):
    left = cell[0] - anchor[0]
    right = cell[2] - anchor[2]
    return min(abs(left), abs(right), abs(left + right) / 2)


def column_matches(row, grid, tolerance):
    return [min(range(len(grid)), key=lambda col: column_distance(cell, grid[col]))
            if any(column_distance(cell, anchor) <= tolerance for anchor in grid) else None
            for cell in row]


def table_grid(rows, tolerance, expected):
    candidates = [row for row in rows[:12] if len(row) >= 2 and (not expected or len(row) == expected)]
    best, score = None, (1, 0)
    for grid in candidates:
        support = max((len(set(column_matches(row, grid, tolerance)) - {None})
                       for row in candidates if row is not grid), default=0)
        rank = (support, support - len(grid))
        if rank > score:
            best, score = grid, rank
    return best


def reconstruct_table(rows, start, left, expected=None):
    # Collect only the uninterrupted region immediately below the caption or continuation boundary.
    region = []
    bottom = start
    for source_row in rows:
        row = [cell for cell in source_row if cell[0] >= left and mid_y(cell) > start]
        if not row:
            continue
        box = union_bbox(row)
        height = box[3] - box[1]
        if (box[1] - bottom > (40 if not region else 1.8 * height)
                or TABLE_CAPTION.match(row[0][4]) or TABLE_END.match(row[0][4])):
            break
        region.append(row)
        bottom = box[3]
    if len(region) < 2:
        return None
    height = median(c[3] - c[1] for c in region[0])
    tolerance = max(3, 0.55 * height)
    grid = table_grid(region, tolerance, expected)
    if grid is None:
        return None
    first, last = grid[0][0], grid[-1][2]
    spacing = median(b[0] - a[0] for a, b in zip(grid, grid[1:]))
    edges = [(a[2] + b[0]) / 2 for a, b in zip(grid, grid[1:])]
    matrix, boxes = [], []
    tabular_rows = 0
    for index, row in enumerate(region):
        cells = [cell for cell in row if first - 2 * tolerance <= cell[0] <= last + spacing / 4]
        matches = column_matches(cells, grid, tolerance)
        aligned = len(set(matches) - {None})
        if aligned < 2:
            # A group heading may span columns. Preserve short sparse rows above the grid.
            next_matches = (column_matches(region[index + 1], grid, tolerance)
                            if index + 1 < len(region) else [])
            next_aligned = len(set(next_matches) - {None})
            if (not cells or any(cell[2] > last + spacing / 4 for cell in cells)
                    or next_aligned < 2 or (tabular_rows and aligned == 0)):
                break
        else:
            tabular_rows += 1
        values = [[] for _ in grid]
        for cell, col in zip(cells, matches):
            if col is None:
                col = sum(cell[0] >= edge for edge in edges)
            values[col].append(cell[4])
        matrix.append([" ".join(parts) for parts in values])
        boxes.extend(cells)
    if tabular_rows >= 2:
        return union_bbox(boxes), matrix
    return None


def coordinate_tables(words, labels, number, method, height, previous):
    rows = visual_rows(words)
    for box, label in labels:
        result = reconstruct_table(rows, box[3], box[0] - max(12, 2 * (box[3] - box[1])))
        if result:
            bounds, matrix = result
            yield table_record(number, bounds, label, matrix, len(matrix[0]), method, infer_header(matrix))

    if previous:
        bounds = previous["bbox"]
        top_rows = [row for row in rows if row[0][1] <= height * 0.12]
        for first in top_rows:
            x0, y0, _, _, _ = first[0]
            if len(first) < 2 or abs(x0 - bounds[0]) > 20:
                continue
            result = reconstruct_table(rows, y0, bounds[0] - 20, previous["n_cols"])
            if result:
                box, matrix = result
                # A named table at this location belongs to the caption pass.
                if caption_for(box, labels) is None:
                    yield table_record(number, box, None, matrix, len(matrix[0]), method, infer_header(matrix))
                break


def overlap_table(first, second):
    a, b = first["bbox"], second["bbox"]
    return (min(a[2], b[2]) > max(a[0], b[0])
            and min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1]))


def collect_tables(native, reconstructed):
    tables = list(native)
    for table in reconstructed:
        match = next((i for i, other in enumerate(tables) if overlap_table(other, table)), None)
        if match is None:
            tables.append(table)
        elif (table["n_cols"] == tables[match]["n_cols"] and table["n_rows"] > tables[match]["n_rows"]
              and table["bbox"][1] < tables[match]["bbox"][1]):
            # Horizontal rules can omit a tier of labels above the first complete grid row.
            tables[match] = table
    return sorted(tables, key=lambda item: (item["bbox"][1], item["bbox"][0]))


def mark_continuations(pages):
    for number, (height, tables) in pages.items():
        if not tables or number + 1 not in pages:
            continue
        next_height, next_tables = pages[number + 1]
        if not next_tables:
            continue
        before, after = tables[-1], next_tables[0]
        caption = after["caption"]
        if (height - before["bbox"][3] <= height * 0.12 and after["bbox"][1] <= next_height * 0.12
                and before["n_cols"] == after["n_cols"]
                and (not caption or re.search(r"\bcontinued\b|续", caption, re.IGNORECASE))):
            after["continued_from"] = before["table_id"]


def normalize_rows(rows):
    return [[normalize_text(cell) for cell in row] for row in rows]


def merged_tables(tables):
    followers = {table["continued_from"]: table for table in tables if table["continued_from"]}
    for first in tables:
        if first["continued_from"] or first["table_id"] not in followers:
            continue
        header_size = first["header_rows"] or 0
        head = {tuple(row) for row in normalize_rows(first["rows"][:header_size])}
        rows = list(first["rows"])
        ids = [first["table_id"]]
        while ids[-1] in followers:
            part = followers[ids[-1]]
            ids.append(part["table_id"])
            normalized = [tuple(row) for row in normalize_rows(part["rows"])]
            header_end = part["header_rows"] or 0
            while header_end < len(normalized) and normalized[header_end] in head:
                header_end += 1
            rows.extend(row for i, row in enumerate(part["rows"])
                        if i >= header_end or normalized[i] not in head)
        yield dict(first, table_id="+".join(ids), rows=rows, n_rows=len(rows), merged=True)


def read_poppler_pages(pdf, args, parser, command):
    result = subprocess.run([command, "-enc", "UTF-8", "-bbox-layout", str(pdf), "-"],
                            capture_output=True, check=True, timeout=20)
    root = ET.fromstring(result.stdout)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    pages = list(root.iter("page"))

    def bounds(node):
        return tuple(float(node.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))

    for number in selected_pages(args.pages, len(pages), parser):
        page = pages[number - 1]
        words = [(*bounds(word), word.text) for word in page.iter("word") if word.text]
        labels = []
        for block in page.iter("block"):
            lines = [(bounds(line), " ".join(word.text for word in line.iter("word") if word.text))
                     for line in block.iter("line")]
            labels.extend(caption_lines(lines))
        yield number, float(page.attrib["height"]), labels, words, []


def read_native_pages(pdf, args, parser, method, issues):
    if method == "pymupdf":
        document = fitz.open(str(pdf))
    else:
        document = pdfplumber.open(pdf)
    with document:
        pages = document if method == "pymupdf" else document.pages
        for number in selected_pages(args.pages, len(pages), parser):
            page = pages[number - 1]
            if method == "pymupdf":
                height = (page.rect * page.derotation_matrix).height
                labels = list(fitz_labels(page))
                words = [word[:5] for word in page.get_text("words")]
            else:
                height = page.height
                raw = page.extract_words()
                labels = [(box, label) for box, label in plumber_labels(raw) if TABLE_CAPTION.match(label)]
                words = [(word["x0"], word["top"], word["x1"], word["bottom"], word["text"]) for word in raw]
            try:
                native = list(ruled_tables(page, method, number, labels))
            except (RuntimeError, ValueError) as exc:
                issues.append(issue("warn", "TABLE_EXTRACTION_FAILED", " ".join(str(exc).split()),
                                    page=number, backend=method))
                native = []
            yield number, height, labels, words, native


def extract_pages(pdf, args, parser, issues):
    command = shutil.which("pdftotext")
    available = {"pymupdf": fitz is not None and hasattr(fitz.Page, "find_tables"),
                 "pdfplumber": pdfplumber is not None, "words": command is not None}
    choices = available if args.backend == "auto" else [args.backend]
    for method in choices:
        if not available[method]:
            continue
        pages, attempt_issues = {}, []
        try:
            extracted = (read_poppler_pages(pdf, args, parser, command) if method == "words"
                         else read_native_pages(pdf, args, parser, method, attempt_issues))
            for number, height, labels, words, native in extracted:
                previous_height, previous_tables = pages.get(number - 1, (0, []))
                previous = previous_tables[-1] if previous_tables else None
                if previous and previous_height - previous["bbox"][3] > 0.12 * previous_height:
                    previous = None
                reconstructed = coordinate_tables(words, labels, number, method, height, previous)
                pages[number] = height, collect_tables(native, reconstructed)
        except Exception as exc:
            issues.append(issue("warn", "TABLE_EXTRACTION_FAILED", " ".join(str(exc).split()), backend=method))
            continue
        issues.extend(attempt_issues)
        return pages
    issues.append(issue("warn", "TABLE_EXTRACTOR_UNAVAILABLE", "没有可用的 PDF 表格提取结果", backend=args.backend))
    return {}


def main():
    work = Path(os.getenv("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description="提取 PDF 表格、题注和续表")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pages", type=page_ranges)
    parser.add_argument("--out-dir", type=Path, default=work / "r01")
    parser.add_argument("--backend", choices=("auto", "pymupdf", "pdfplumber", "words"), default="auto")
    parser.add_argument("--report", type=Path, default=work / "checks/pdf_tables.json")
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error("找不到输入文件 {}".format(args.pdf))
    if args.report.resolve() == (args.out_dir / "tables.json").resolve():
        parser.error("--report 必须与 tables.json 分开")

    issues = []
    pages = extract_pages(args.pdf.resolve(), args, parser, issues)

    tables = [table for _, page in pages.values() for table in page]
    for number, table in enumerate(tables, 1):
        table["table_id"] = "T{}".format(number)
        if table["header_rows"] is None:
            issues.append(issue("info", "TABLE_HEADER_UNKNOWN", "未能确定表头行数",
                                page=table["page"], table_id=table["table_id"]))
    mark_continuations(pages)
    merged = list(merged_tables(tables))
    if args.report.resolve() in {
        (args.out_dir / "tables" / (table["table_id"] + ".csv")).resolve() for table in tables + merged
    }:
        parser.error("--report 必须与 CSV 输出文件分开")
    for table in tables + merged:
        relative = "tables/{}.csv".format(table["table_id"])
        buffer = io.StringIO(newline="")
        csv.writer(buffer).writerows(table["rows"])
        write_text(args.out_dir / relative, buffer.getvalue())
        table["csv"] = relative

    write_json(args.out_dir / "tables.json", tables + merged)
    counts = {"pages": len(pages), "tables": len(tables), "merged": len(merged),
              "continued": sum(table["continued_from"] is not None for table in tables)}
    write_report(args.report, "pdf_tables", counts, issues)
    print("{} 个表格，{} 个合并结果 → {}".format(len(tables), len(merged), args.out_dir / "tables.json"))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
