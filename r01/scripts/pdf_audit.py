#!/usr/bin/env python3


import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata


try:
    import fitz
except ImportError:
    fitz = None

if fitz is not None and not hasattr(fitz, "Document"):
    fitz = None


def read_text(path):
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            value = path.read_text(encoding=encoding)
            return value[1:] if value.startswith("\ufeff") else value
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def read_json(path):
    return json.loads(read_text(path))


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


def raw_pages(pdf):
    if fitz is not None:
        with fitz.open(str(pdf)) as document:
            return {index: page.get_text("text") for index, page in enumerate(document, 1)}
    command = shutil.which("pdftotext")
    if command is None:
        return None
    output = subprocess.run([command, "-enc", "UTF-8", str(pdf.resolve()), "-"],
                            capture_output=True, timeout=20, check=True)
    pages = output.stdout.decode("utf-8", errors="replace").split("\f")
    if pages[-1] == "":
        pages.pop()
    return dict(enumerate(pages, 1))


def nonspace(text):
    return sum(not char.isspace() for char in text)


def audit_blocks(raw, metadata, blocks, issues):
    known = set(blocks) | set(metadata)
    if raw is not None:
        known.update(raw)
    elif not metadata:
        issues.append(issue("warn", "LAYOUT_BACKEND_DEGRADED", "无法确认 PDF 的完整页数及原文字符数"))

    results, coverages, duplicates, unreadable = [], [], 0, 0
    seen = {}
    for number in sorted(known):
        page = blocks.get(number, [])
        ordered = sorted(page, key=lambda block: block["order"])
        if any(next_block["order"] != block["order"] + 1
               for block, next_block in zip(ordered, ordered[1:])):
            issues.append(issue("warn", "ORDER_GAP", "页内阅读顺序编号不连续", page=number))
        text_chars = headers = 0
        for block in ordered:
            if block["kind"] == "header_footer":
                headers += nonspace(block["text"])
                continue
            text_chars += nonspace(block["text"])
            key = normalize_text(block["text"])
            if len(key) <= 30:
                continue
            if key in seen:
                duplicates += 1
                issues.append(issue("warn", "DUPLICATE_BLOCK", "文本与 {} 重复".format(seen[key]),
                                    page=number, unit_id=block["unit_id"]))
            else:
                seen[key] = block["unit_id"]

        coverage = None
        has_layer = metadata.get(number, {}).get("has_text_layer")
        if raw is not None and number in raw:
            total, _, detected = text_layer_stats(raw[number])
            if has_layer is None:
                has_layer = detected
            if total > headers:
                coverage = text_chars / (total - headers)
                coverages.append(coverage)
                if coverage < 0.9:
                    issues.append(issue("warn", "LOW_COVERAGE", "字符覆盖率 {:.3f}".format(coverage),
                                        page=number))
        if has_layer is False and not any(block.get("ocr") for block in ordered):
            unreadable += 1
            issues.append(issue("warn", "PAGE_UNREADABLE", "页面没有可用的文字层或 OCR 块", page=number))
        results.append({"page": number, "coverage": round(coverage, 3) if coverage is not None else None})

    counts = {"pages": len(known), "blocks": sum(len(page) for page in blocks.values()),
              "mean_coverage": round(sum(coverages) / len(coverages), 3) if coverages else None,
              "min_coverage": round(min(coverages), 3) if coverages else None,
              "duplicates": duplicates, "unreadable_pages": unreadable}
    unavailable = [result["page"] for result in results if result["coverage"] is None]
    if unavailable:
        issues.append(issue("info", "COVERAGE_UNAVAILABLE", "部分页面缺少非零的原始字符分母",
                            pages=unavailable))
    return counts, results


def main():
    parser = argparse.ArgumentParser(description="核对 PDF 文字覆盖率、阅读顺序和表格")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--blocks", type=Path, required=True)
    parser.add_argument("--tables", type=Path)
    parser.add_argument("--report", type=Path,
                        default=Path(os.getenv("CASE_WORK_DIR", "/app/work")) / "checks/pdf_audit.json")
    args = parser.parse_args()
    for path in (args.pdf, args.blocks, args.tables):
        if path is not None and not path.is_file():
            parser.error("找不到输入文件 {}".format(path))

    blocks = defaultdict(list)
    for line in read_text(args.blocks).split("\n"):
        if line.strip():
            block = json.loads(line)
            blocks[block["page"]].append(block)
    page_json = args.blocks.with_name("pages.json")
    metadata = {row["page"]: row for row in read_json(page_json)} if page_json.is_file() else {}
    raw = raw_pages(args.pdf)
    issues = []
    counts, pages = audit_blocks(raw, metadata, blocks, issues)
    tables = read_json(args.tables) if args.tables is not None else []
    counts["tables"] = len(tables)
    for table in tables:
        rows = table["rows"]
        n_cols = table.get("n_cols", len(rows[0]) if rows else 0)
        if len(rows) != table.get("n_rows", len(rows)) or any(len(row) != n_cols for row in rows):
            issues.append(issue("warn", "TABLE_RAGGED", "表格实际行列数与声明不一致",
                                page=table["page"], table_id=table["table_id"]))
    write_report(args.report, "pdf_audit", counts, issues, pages=pages)
    print("{} 页、{} 块，平均覆盖率 {}，{} 条问题 → {}".format(
        counts["pages"], counts["blocks"], counts["mean_coverage"], len(issues), args.report))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
