#!/usr/bin/env python3


import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import tempfile


CITATION_PATTERN = r"\[\s*\d+(?:\s*[,‐‑‒–—−-]\s*\d+)*\s*\]"
# 行内公式 $...$：开头 $ 后不是空白，结尾 $ 前不是空白、后面不是数字（排除 "$100 and ... $250" 这类金额）
FORMULA_PATTERN = r"(?<![\\$])\$(?![\s$])(?:\\[^\n]|[^\\$\n])+?(?<!\s)\$(?![$\d])"
DISPLAY_PATTERN = r"(?<!\\)\$\$(?:\\.|[^$\\])+?\$\$"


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


def read_translations(path):
    data = read_json(path)
    if isinstance(data, list):
        data = {item["seg_id"]: item["target"] for item in data}
    if not isinstance(data, dict) or any(
        target is not None and not isinstance(target, str) for target in data.values()
    ):
        raise ValueError("译文必须是段 ID 到文本的映射，或包含 seg_id、target 的列表")
    return {seg_id: target or "" for seg_id, target in data.items()}


def issue(severity, code, message, **where):
    return {"severity": severity, "code": code, "message": message, "where": where}


def write_report(path, script, counts, issues, **details):
    ok = all(item["severity"] != "error" for item in issues)
    write_json(path, {"script": script, "ok": ok, "counts": counts, "issues": issues, **details})


PLACEHOLDER = r"⟦M[0-9]+⟧"
YEAR = r"(?:1\d{3}|2\d{3})[a-z]?"
SURNAME = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
AUTHOR = rf"{SURNAME}(?:\s+&)?(?:\s+(?:{SURNAME}\s+&|{SURNAME}))*?(?:\s+et\s+al\.)?"
AUTHOR_YEAR = rf"{AUTHOR}\s*,\s*{YEAR}"
AUTHOR_CITATION = rf"\(\s*{AUTHOR_YEAR}(?:\s*;\s*{AUTHOR_YEAR})*\s*\)"
URL = r"(?i:https?://|ftp://|www\.)"
DOI = r"(?<!\w)10\.\d{4,9}/"
LINK_BODY = r"""[^\s<>"“”‘’。，、；：！？（）【】《》⟦⟧]+"""
PROTECTED = re.compile(
    rf"(?P<link>(?:{URL}|{DOI}){LINK_BODY})|{DISPLAY_PATTERN}|{FORMULA_PATTERN}"
    rf"|\\\([^\n]*?\\\)|{CITATION_PATTERN}|{AUTHOR_CITATION}|{PLACEHOLDER}"
)
PLACEHOLDERS = re.compile(PLACEHOLDER)


def split_link(link):
    end = len(link)
    closing = {")": "(", "]": "[", "}": "{"}
    counts = Counter(link)
    while end:
        char = link[end - 1]
        if char in ".,;:!?'":
            end -= 1
        elif char in closing and counts[char] > counts[closing[char]]:
            counts[char] -= 1
            end -= 1
        else:
            break
    return link[:end], link[end:]


def mask(segments):
    result, mapping = [], {}

    def replace(match):
        fragment, suffix = split_link(match[0]) if match.group("link") else (match[0], "")
        if not fragment:
            return suffix
        token = "⟦M{}⟧".format(len(mapping) + 1)
        mapping[token] = fragment
        return token + suffix

    for segment in segments:
        if segment["translate"]:
            result.append({"seg_id": segment["seg_id"],
                           "masked_text": PROTECTED.sub(replace, segment["text"])})
    return {"segments": result, "map": mapping}


def unmask(translations, masked):
    mapping = masked["map"]
    expected = {segment["seg_id"]: set(PLACEHOLDERS.findall(segment["masked_text"]))
                for segment in masked["segments"]}
    issues, result = [], {}
    for seg_id in dict.fromkeys([*expected, *translations]):
        target = translations.get(seg_id, "")
        if not target.strip():
            # 还没译的段（分批交付、预算截断）不查占位符；漏译由 trans_check 的 MISSING_SEGMENT 报
            if seg_id in translations:
                result[seg_id] = target
            continue
        wanted = expected.get(seg_id, set())
        found = Counter(PLACEHOLDERS.findall(target))
        for token in sorted(wanted.difference(found), key=lambda item: (len(item), item)):
            issues.append(issue("error", "PLACEHOLDER_MISSING", "译文缺少占位符 " + token,
                                seg_id=seg_id))
        for token, count in found.items():
            if token not in wanted or token not in mapping or count > 1:
                issues.append(issue("warn", "PLACEHOLDER_UNEXPECTED",
                                    "占位符 {} 意外出现（{} 次）".format(token, count), seg_id=seg_id))
        if seg_id in translations:
            result[seg_id] = PLACEHOLDERS.sub(
                lambda match: mapping.get(match[0], match[0]) if match[0] in wanted else match[0],
                target,
            )
    return result, issues


def main():
    parser = argparse.ArgumentParser(description="保护和还原公式、引文以及链接")
    subs = parser.add_subparsers(dest="action", required=True)
    masking = subs.add_parser("mask", help="生成带占位符的原文")
    masking.add_argument("--segments", type=Path, required=True)
    masking.add_argument("--out", type=Path, required=True)
    restoring = subs.add_parser("unmask", help="检查占位符并还原译文")
    restoring.add_argument("--translations", type=Path, required=True)
    restoring.add_argument("--map", type=Path, required=True)
    restoring.add_argument("--out", type=Path, required=True)
    restoring.add_argument("--report", type=Path,
                           default=Path(os.getenv("CASE_WORK_DIR", "/app/work")) / "checks/mask.json")
    args = parser.parse_args()
    inputs = (args.segments,) if args.action == "mask" else (args.translations, args.map)
    for path in inputs:
        if not path.is_file():
            parser.error("找不到输入文件 {}".format(path))
    if args.action == "mask":
        result = mask(read_json(args.segments)["segments"])
        write_json(args.out, result)
        print("{} 段，{} 个占位符 → {}".format(len(result["segments"]), len(result["map"]), args.out))
    else:
        if args.report.resolve() == args.out.resolve():
            parser.error("--report 和 --out 必须指向不同文件")
        result, issues = unmask(read_translations(args.translations), read_json(args.map))
        write_json(args.out, result)
        counts = {"segments": len(result),
                  "missing": sum(item["code"] == "PLACEHOLDER_MISSING" for item in issues),
                  "unexpected": sum(item["code"] == "PLACEHOLDER_UNEXPECTED" for item in issues)}
        write_report(args.report, "mask", counts, issues)
        print("{} 段 → {}，{} 条问题 → {}".format(len(result), args.out, len(issues), args.report))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
