#!/usr/bin/env python3


import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


try:
    import fitz
except ImportError:
    fitz = None

if fitz is not None and not hasattr(fitz, "Document"):
    fitz = None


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


def count_pages(pdf):
    command = shutil.which("pdfinfo")
    if command is None:
        return None
    result = subprocess.run([command, str(pdf)], capture_output=True, timeout=4,
                            env=dict(os.environ, LC_ALL="C"), check=True)
    match = re.search(rb"^Pages:\s*([0-9]+)", result.stdout, re.MULTILINE)
    return int(match[1]) if match else None


def poppler_render(command, pdf, ranges, dpi, out_dir, is_cairo=False):
    result = []
    deadline = time.monotonic() + 24
    with tempfile.TemporaryDirectory(dir=out_dir) as directory:
        for start, end in ranges:
            prefix = Path(directory) / "page"
            cmd = [command, "-png", "-r", str(dpi), "-f", str(start), "-l", str(end), str(pdf), str(prefix)] if is_cairo \
                else [command, "-f", str(start), "-l", str(end), "-r", str(dpi), "-png", str(pdf), str(prefix)]
            subprocess.run(cmd, capture_output=True, check=True, timeout=max(0.1, deadline - time.monotonic()))
            for path in sorted(prefix.parent.glob("page-*.png")):
                number = int(path.stem.split("-")[-1])
                destination = out_dir / "page-{:03d}.png".format(number)
                os.replace(path, destination)
                result.append((number, destination))
    return [path for _, path in sorted(result)]


def gs_render(command, pdf, numbers, dpi, out_dir):
    result = []
    deadline = time.monotonic() + 24
    with tempfile.TemporaryDirectory(dir=out_dir) as directory:
        for number in numbers:
            tmp = Path(directory) / "page-{:03d}.png".format(number)
            subprocess.run(
                [command, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                 "-r{}".format(dpi), "-dFirstPage={}".format(number), "-dLastPage={}".format(number),
                 "-sOutputFile={}".format(tmp), str(pdf)],
                capture_output=True, check=True, timeout=max(0.1, deadline - time.monotonic()),
            )
            if tmp.is_file():
                destination = out_dir / "page-{:03d}.png".format(number)
                os.replace(tmp, destination)
                result.append((number, destination))
    return [path for _, path in sorted(result)]


def consecutive_ranges(numbers):
    ranges = []
    for number in numbers:
        if ranges and ranges[-1][1] == number - 1:
            ranges[-1] = (ranges[-1][0], number)
        else:
            ranges.append((number, number))
    return ranges


def union_ranges(ranges):
    result = []
    for start, end in sorted(ranges):
        if result and start <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def main():
    parser = argparse.ArgumentParser(description="将 PDF 页渲染为 PNG")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pages", type=page_ranges)
    parser.add_argument("--dpi", type=int, default=110)
    parser.add_argument("--backend", choices=("auto", "fitz", "pdftoppm", "pdftocairo", "gs"), default="auto")
    parser.add_argument("--out-dir", type=Path,
                        default=Path(os.getenv("CASE_WORK_DIR", "/app/work")) / "r01/rendered")
    args = parser.parse_args()
    if args.dpi <= 0:
        parser.error("--dpi 必须是正整数")
    if not args.pdf.is_file():
        parser.error("找不到输入文件 {}".format(args.pdf))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    pdf_resolved = args.pdf.resolve()
    backends = ["fitz", "pdftoppm", "pdftocairo", "gs"] if args.backend == "auto" else [args.backend]
    paths = []
    rendered = False
    last_err = None

    for be in backends:
        if be == "fitz" and fitz is not None:
            try:
                with fitz.open(str(args.pdf)) as pdf:
                    numbers = selected_pages(args.pages, len(pdf), parser) if args.pages else range(1, min(10, len(pdf)) + 1)
                    for number in numbers:
                        path = args.out_dir / "page-{:03d}.png".format(number)
                        with tempfile.TemporaryDirectory(dir=args.out_dir) as directory:
                            temporary = Path(directory) / path.name
                            scale = args.dpi / 72
                            pdf[number - 1].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(str(temporary))
                            os.replace(temporary, path)
                        paths.append(path)
                rendered = True
                break
            except Exception as exc:
                last_err = exc
                continue
        elif be in ("pdftoppm", "pdftocairo"):
            command = shutil.which(be)
            if command is None:
                continue
            try:
                total = count_pages(pdf_resolved)
            except Exception:
                total = None
            if total is None:
                ranges = union_ranges(args.pages) if args.pages else [(1, 10)]
            else:
                numbers = selected_pages(args.pages, total, parser) if args.pages else range(1, min(10, total) + 1)
                ranges = consecutive_ranges(numbers)
            try:
                paths = poppler_render(command, pdf_resolved, ranges, args.dpi, args.out_dir, is_cairo=(be == "pdftocairo"))
                rendered = True
                break
            except Exception as exc:
                last_err = exc
                continue
        elif be == "gs":
            command = shutil.which("gs")
            if command is None:
                continue
            try:
                total = count_pages(pdf_resolved)
            except Exception:
                total = None
            if total is None:
                numbers = sorted({p for s, e in (args.pages or [(1, 10)]) for p in range(s, e + 1)})
            else:
                numbers = list(selected_pages(args.pages, total, parser) if args.pages else range(1, min(10, total) + 1))
            try:
                paths = gs_render(command, pdf_resolved, numbers, args.dpi, args.out_dir)
                rendered = True
                break
            except Exception as exc:
                last_err = exc
                continue

    if not rendered:
        if last_err is not None and args.backend != "auto":
            raise last_err
        print("缺少 PyMuPDF、pdftoppm、pdftocairo 和 gs，渲染 0 页")
        return
    limit = 19 if len(paths) > 20 else 20
    for path in paths[:limit]:
        print(path)
    if len(paths) > limit:
        print("另有 {} 页 → {}".format(len(paths) - limit, args.out_dir))
    elif not paths:
        print("渲染 0 页 → {}".format(args.out_dir))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
