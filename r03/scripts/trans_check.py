#!/usr/bin/env python3


import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


ENGLISH_WORD = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


CITATION_PATTERN = r"\[\s*\d+(?:\s*[,‐‑‒–—−-]\s*\d+)*\s*\]"
# 与 mask.py 相同：行内公式两端 $ 内侧不能是空白，结尾 $ 后不能是数字（金额 $100 ... $250 不算公式）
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


def dehyphenate(text):
    return re.sub(
        r"-[ \t]*\r?\n[ \t]*([^\W\d_])",
        lambda match: match[1] if match[1].islower() else match[0],
        text,
    )


def normalize_text(text, *, fold_case=True):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = dehyphenate(text).translate(str.maketrans("‘’“”‐‑‒–—−", "''\"\"------"))
    text = " ".join(text.split())
    return text.casefold() if fold_case else text


def issue(severity, code, message, **where):
    return {"severity": severity, "code": code, "message": message, "where": where}


def write_report(path, script, counts, issues, **details):
    ok = all(item["severity"] != "error" for item in issues)
    write_json(path, {"script": script, "ok": ok, "counts": counts, "issues": issues, **details})


def term_form(text):
    """术语匹配用的形式：在 normalize_text 基础上把词内连字符当空格（holdout-block、recorder‐hour 与术语表写法一致）。"""
    return re.sub(r"(?<=\w)-(?=\w)", " ", normalize_text(text))


def term_pattern(term, inflected=False):
    prefix = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", term) else ""
    suffix = r"(?![a-z0-9_])" if re.search(r"[a-z0-9_]$", term) else ""
    endings = r"(?:s|es)?" if inflected and re.search(r"[a-z]$", term) else ""
    return re.compile(prefix + re.escape(term) + endings + suffix)


def term_exceptions(row):
    """术语表条目里的 exceptions：[{"seg_id": "P022", "reason": "此处 reach 是动词'达到'"}]，理由不能为空。"""
    result = {}
    for item in row.get("exceptions") or []:
        if isinstance(item, dict) and item.get("seg_id") and str(item.get("reason") or "").strip():
            result[str(item["seg_id"])] = " ".join(str(item["reason"]).split())
    return result


def check_glossary(segments, translations, glossary):
    entries = {}
    conflicts = set()
    exceptions = {}
    issues = []
    for row in glossary:
        source = row["src"]
        key = term_form(source)
        target = row.get("tgt") or ""
        keep_original = row.get("keep_original", False)
        expected = source if keep_original else target
        signature = (normalize_text(target), normalize_text(expected))
        if key in entries and entries[key][2] != signature and key not in conflicts:
            conflicts.add(key)
            issues.append(issue("error", "GLOSSARY_CONFLICT",
                                "术语 {} 有不同的译法".format(source), term=source))
        entries.setdefault(key, (source, expected, signature, keep_original))
        exceptions.setdefault(key, {}).update(term_exceptions(row))

    rules = []
    for key, (source, expected, signature, keep_original) in entries.items():
        if key and key not in conflicts:
            target = signature[1]
            rules.append((key, source, expected, term_pattern(key, inflected=True),
                          target, term_pattern(term_form(target)) if keep_original else None))
    occurrences = applied = excepted = 0
    for segment in segments:
        if not segment["translate"]:
            continue
        seg_id = segment["seg_id"]
        source_text = term_form(segment["text"])
        target_text = normalize_text(translations.get(seg_id, ""))
        for key, source, expected, pattern, target, kept in rules:
            if not pattern.search(source_text):
                continue
            occurrences += 1
            if target and (kept.search(term_form(target_text)) if kept else target in target_text):
                applied += 1
            elif seg_id in exceptions.get(key, {}):
                # 原文这个词在本段是别的词义（如动词 reach＝达到），按术语表登记的例外不强套译名
                excepted += 1
                issues.append(issue("info", "TERM_EXCEPTION", "术语 {} 在本段不套用 {}：{}".format(
                    source, expected, exceptions[key][seg_id]), seg_id=seg_id))
            else:
                issues.append(issue("error", "TERM_NOT_APPLIED",
                                    "术语 {} 应译为 {}".format(source, expected), seg_id=seg_id))
    return {"terms": len(entries), "occurrences": occurrences, "applied": applied,
            "exceptions": excepted}, issues


FORMULA = re.compile(DISPLAY_PATTERN + "|" + FORMULA_PATTERN)
CITATION = re.compile(CITATION_PATTERN)
NEGATION = re.compile(r"\b(?:not|no|never|without|neither|nor|cannot|none)\b|n't\b|\bnon-")
HEDGE = re.compile(r"\b(?:may|might|possibly|likely|suggests?|appears?|potentially)\b")
COULD = re.compile(r"\bcould\b")
POSSIBILITY_COULD = re.compile(
    r"\bcould\s+(?:not\s+)?(?:well|perhaps|mean|indicate|arise|stem\s+from|"
    r"result\s+from|be\s+due\s+to)\b"
)
CALENDAR_DAY = r"(?:0?[1-9]|[12][0-9]|3[01])(?i:st|nd|rd|th)?"
MONTH_MAY = re.compile(
    r"\b(?:(?i:in|of|on|by|during|from|to|through|until|since|before|after)\s+"
    r"|(?i:mid|early|late)(?:\s*-\s*|\s+))M(?i:ay)\b"
    r"|\bM(?i:ay)\b(?=(?:\s+|[-,]\s*)(?:[0-9]{4}|" + CALENDAR_DAY + r")(?![\w%]|\.[0-9]))"
)

MANTISSA = r"(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
EXPONENT = r"(?:[eE](?P<e>[+-]?[0-9]+)|\s*(?:[×xX]|\\times)\s*10\s*\^\s*(?:\{\s*(?P<brace>[+-]?[0-9]+)\s*\}|(?P<exp>[+-]?[0-9]+)))"
NUMBER = re.compile(
    # 紧跟在英文字母后的数字（CO2、H2O、ResNet50、S1）是名称的一部分，不当作数值核对
    rf"(?P<value>(?:(?<![A-Za-z0-9.])[+-])?(?<![A-Za-z0-9]){MANTISSA}){EXPONENT}?(?P<percent>\s*%)?"
)
SUPERSCRIPT_EXPONENT = re.compile(r"(?<=10)[⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+")
# 单位指数（hour⁻¹、小时⁻¹、m⁻²）：前面是字母或汉字，两边统一读成 ^-1，避免"小时⁻¹"被读成 -1、"hour⁻¹"被读成 1
UNIT_EXPONENT = re.compile(r"(?<=[^\W\d_])[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
DASHES = str.maketrans("‐‑‒–—−", "------")


def numeral_tokens(text):
    text = SUPERSCRIPT_EXPONENT.sub(lambda match: "^" + match[0], text)
    text = UNIT_EXPONENT.sub(lambda match: "^" + match[0], text)
    text = unicodedata.normalize("NFKC", text).translate(DASHES)
    for match in NUMBER.finditer(text):
        value = match["value"].replace(",", "")
        exponent = match["e"] or match["brace"] or match["exp"]
        if exponent is not None:
            value += "e" + exponent
        try:
            value = Decimal(value)
        except InvalidOperation:
            pass
        yield (value, bool(match["percent"])), match[0]


def citation_set(text):
    text = unicodedata.normalize("NFKC", text).translate(DASHES)
    return {"".join(match[0].split()) for match in CITATION.finditer(text)}


TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
TABLE_RULE = re.compile(r"^:?-{3,}:?$")
MISSING_MARK = re.compile(r"(?i)^(?:n/?a|n\.a\.|nd|n\.d\.|nr|n\.r\.|none|nil)$")


def table_rows(text):
    """Markdown 管道表格的数据行（去掉 --- 分隔行），每行是单元格列表；不是表格时返回 []。"""
    rows = []
    for line in text.splitlines():
        if not TABLE_LINE.match(line):
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]
        if not all(TABLE_RULE.match(cell.replace(" ", "")) for cell in cells):
            rows.append(cells)
    return rows if len(rows) >= 2 else []


def fixed_cell(cell):
    """不含任何文字的单元格（数字、符号、—、空格）：翻译时必须原样保留。"""
    value = unicodedata.normalize("NFKC", cell).translate(DASHES)
    return "".join(value.split())


def check_table(source, target, seg_id):
    rows = table_rows(source)
    if not rows:
        return []
    got = table_rows(target)
    shape = [len(row) for row in rows]
    if [len(row) for row in got] != shape:
        return [issue("error", "TABLE_SHAPE_MISMATCH",
                      "原文表格 {} 行（每行 {} 格），译文 {}".format(
                          len(rows), "/".join(map(str, sorted(set(shape)))),
                          "{} 行（每行 {} 格）".format(len(got), "/".join(map(str, sorted({len(r) for r in got}))))
                          if got else "不是 Markdown 表格"), seg_id=seg_id)]
    issues = []
    text_cells = unchanged = 0
    for r, (row, new) in enumerate(zip(rows, got), 1):
        for c, (cell, value) in enumerate(zip(row, new), 1):
            if MISSING_MARK.match(fixed_cell(cell)):
                # N/A、NA、ND、n.d.、NR：可以译成"不适用""未检出"，但不能补成数值
                if re.search(r"\d", value):
                    issues.append(issue("error", "TABLE_CELL_CHANGED",
                                        "第 {} 行第 {} 格是缺失值标记“{}”，译文补成了“{}”".format(r, c, cell, value),
                                        seg_id=seg_id))
                continue
            if any(char.isalpha() for char in cell):
                if re.search(r"[A-Za-z]{2,}", cell):
                    text_cells += 1
                    unchanged += fixed_cell(cell).casefold() == fixed_cell(value).casefold()
                continue
            if fixed_cell(cell) != fixed_cell(value):
                issues.append(issue("error", "TABLE_CELL_CHANGED",
                                    "第 {} 行第 {} 格应原样保留“{}”，译文为“{}”".format(r, c, cell, value),
                                    seg_id=seg_id))
    if text_cells >= 2 and unchanged == text_cells:
        issues.append(issue("error", "TABLE_NOT_TRANSLATED",
                            "表格的 {} 个文字单元格（表头、行名等）都与原文相同，没有翻译".format(text_cells),
                            seg_id=seg_id))
    return issues


def check_segment(source, target, seg_id):
    issues = []
    table = bool(table_rows(source))
    numbers = Counter(key for key, _ in numeral_tokens(target))
    missing = {}
    for key, label in numeral_tokens(source):
        if numbers[key]:
            numbers[key] -= 1
        else:
            missing.setdefault(key, label)
    for label in missing.values():
        issues.append(issue("error", "NUMBER_MISSING", "译文缺少原文数字 " + label, seg_id=seg_id))
    citations = citation_set(source)
    target_citations = citation_set(target)
    if citations != target_citations:
        details = []
        if citations - target_citations:
            details.append("缺少 " + "、".join(sorted(citations - target_citations)))
        if target_citations - citations:
            details.append("多出 " + "、".join(sorted(target_citations - citations)))
        issues.append(issue("error", "CITATION_MISMATCH", "方括号引文" + "，".join(details), seg_id=seg_id))

    target_formulas = Counter(FORMULA.findall(target))
    for formula, count in Counter(FORMULA.findall(source)).items():
        if target_formulas[formula] < count:
            issues.append(issue("error", "FORMULA_MISMATCH", "译文缺少原样公式 " + formula, seg_id=seg_id))

    original = normalize_text(source, fold_case=False)
    if NEGATION.search(original.casefold()) and not re.search("不|未|无|没|非|否|勿|禁止|缺乏|难以", target):
        issues.append(issue("warn", "NEGATION_MAYBE_LOST", "译文可能遗漏否定", seg_id=seg_id))
    hedge_source = MONTH_MAY.sub(" ", original).casefold()
    could_lost = COULD.search(hedge_source) and (
        POSSIBILITY_COULD.search(hedge_source) or not re.search("能|可以|可|得以", target)
    )
    if (HEDGE.search(hedge_source) or could_lost) and not re.search(
            "可能|或许|也许|似乎|提示|推测|潜在|有望", target):
        issues.append(issue("warn", "HEDGE_MAYBE_LOST", "译文可能遗漏限定", seg_id=seg_id))

    source_words = len(ENGLISH_WORD.findall(source))
    source_letters = sum(char.isalpha() for char in source)
    source_ascii = len(re.findall("[A-Za-z]", source))
    if source_words and 2 * source_ascii > source_letters:
        target_size = sum(not char.isspace() for char in target)
        if len(re.findall("[A-Za-z]", target)) > 0.6 * target_size:
            issues.append(issue("warn", "UNTRANSLATED", "译文中英文字母超过 60%", seg_id=seg_id))
        ratio = len(HAN.findall(target)) / source_words
        # 压缩成大意的检查：不计译文里原样保留的英文词（人名、变量、型号），正常英译中约 1.3–2.1 字/词
        kept = {word.casefold() for word in ENGLISH_WORD.findall(target)}
        effective = sum(word.casefold() not in kept for word in ENGLISH_WORD.findall(source))
        condensed = effective >= 20 and len(HAN.findall(target)) < effective
        if not table and (condensed or not 0.6 <= ratio <= 4.0):
            issues.append(issue("warn", "LENGTH_RATIO",
                                "译文汉字数 / 原文英文词数为 {:.2f}{}".format(
                                    ratio, "，可能压缩成大意或漏句，请逐句对照" if condensed or ratio < 0.6 else ""),
                                seg_id=seg_id))
    return issues


def main():
    work = Path(os.getenv("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description="核查译文段落、数字、引文及术语")
    parser.add_argument("--segments", type=Path, required=True)
    parser.add_argument("--translations", type=Path, required=True)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--report", type=Path, default=work / "checks/trans_check.json")
    args = parser.parse_args()
    for path in (args.segments, args.translations, args.glossary):
        if path is not None and not path.is_file():
            parser.error("找不到输入文件 {}".format(path))
    segments = read_json(args.segments)["segments"]
    translations = read_translations(args.translations)
    known = {segment["seg_id"] for segment in segments}
    issues = [issue("warn", "UNKNOWN_SEGMENT", "译文段 ID 不在原文中", seg_id=seg_id)
              for seg_id in translations if seg_id not in known]
    translated = missing = tables = 0
    for segment in segments:
        if not segment["translate"]:
            continue
        seg_id = segment["seg_id"]
        target = translations.get(seg_id, "")
        tables += bool(table_rows(segment["text"]))
        if target.strip():
            translated += 1
            issues.extend(check_segment(segment["text"], target, seg_id))
            issues.extend(check_table(segment["text"], target, seg_id))
        else:
            missing += 1
            issues.append(issue("error", "MISSING_SEGMENT", "没有译文", seg_id=seg_id))
    if args.glossary is not None:
        _, term_issues = check_glossary(segments, translations, read_json(args.glossary))
        issues.extend(item for item in term_issues
                      if item["code"] in {"TERM_NOT_APPLIED", "TERM_EXCEPTION", "GLOSSARY_CONFLICT"})
    tally = Counter(item["code"] for item in issues)
    counts = {"segments": translated + missing, "translated": translated, "missing": missing,
              "number_issues": tally["NUMBER_MISSING"], "negation_warnings": tally["NEGATION_MAYBE_LOST"],
              "hedge_warnings": tally["HEDGE_MAYBE_LOST"], "term_issues": tally["TERM_NOT_APPLIED"],
              "term_exceptions": tally["TERM_EXCEPTION"], "glossary_conflicts": tally["GLOSSARY_CONFLICT"],
              "tables": tables, "table_issues": tally["TABLE_SHAPE_MISMATCH"] + tally["TABLE_CELL_CHANGED"]
              + tally["TABLE_NOT_TRANSLATED"]}
    write_report(args.report, "trans_check", counts, issues)
    print("已译 {}/{}，{} 条问题 → {}".format(translated, counts["segments"], len(issues), args.report))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
