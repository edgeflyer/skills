"""Check nanopublication assertions against indexed source evidence."""

import argparse
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


VOCABULARY = {
    "increases": "增加｜主语使宾语的量或程度升高",
    "decreases": "减少｜主语使宾语的量或程度降低",
    "causes": "导致｜主语是宾语的原因",
    "prevents": "预防｜主语阻止宾语发生",
    "associated_with": "关联｜主语与宾语存在关联",
    "correlated_with": "相关｜主语与宾语的变化具有统计相关性",
    "not_associated_with": "未发现关联｜主语与宾语之间未观察到关联",
    "no_significant_effect_on": "无显著影响｜主语对宾语的影响未达到显著水平",
    "improves": "改善｜主语使宾语的表现或状态改善",
    "worsens": "恶化｜主语使宾语的表现或状态变差",
    "outperforms": "优于｜主语在所指比较中优于宾语",
    "underperforms": "劣于｜主语在所指比较中劣于宾语",
    "comparable_to": "相当｜主语在所指比较中与宾语表现相当",
    "has_property": "具有属性｜主语具有宾语所指的属性",
    "has_value": "具有数值｜主语的值为宾语",
    "measured_by": "由……测量｜主语由宾语所指方法、仪器或指标测量",
    "part_of": "组成部分｜主语是宾语的一部分",
    "located_in": "位于｜主语位于宾语所指位置",
    "interacts_with": "相互作用｜主语与宾语相互作用",
    "binds_to": "结合｜主语与宾语结合",
    "inhibits": "抑制｜主语抑制宾语的活性或过程",
    "activates": "激活｜主语激活宾语",
    "treats": "治疗｜主语用于治疗宾语所指病症",
    "predicts": "预测｜主语预测宾语所指结果",
    "is_a": "属于｜主语属于宾语所指类别",
    "produces": "产生｜主语产生宾语",
    "requires": "需要｜主语需要宾语作为条件、资源或组成",
    "enables": "使……成为可能｜主语为宾语提供实现条件",
}
ENUMS = {
    "polarity": ("positive", "negative"),
    "modality": ("observed", "suggested", "hypothesized"),
    "attribution": ("this_study", "cited_work"),
    "confidence": ("high", "medium", "low"),
    "evidence_type": ("direct", "indirect", "figure_table_only"),
}
TRANSLATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")
NUMBER = re.compile(
    r"(?<![a-z0-9_.])[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?"
    r"|[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:e[+-]?[0-9]+)?"
)
MODAL = re.compile(r"\b(?:may|might|suggest(?:s|ed|ing)?|could|possibly|likely)\b|可能|提示")
VERB = re.compile(
    r"\b(?:is|are|was|were|has|have|had|does|did|can|will|"
    r"(?:reduc|increas|decreas|improv|caus|enhanc|inhibit|activat|prevent|"
    r"lower|rais|affect|chang|show|suggest|us|produc|enabl|requir|treat|"
    r"predict|achiev|bind|worsen|associat|correlat|outperform|underperform|"
    r"measur|compar|observ|report|find|lead|result|remain|yield|induc|suppress|"
    r"differ|support|demonstrat|detect|respond|accelerat)"
    r"(?:e|es|s|ed|d|ing)?|led|found|rose|fell|bound|saw)\b"
    r"|降低|减少|增加|提高|改善|抑制|激活|导致|影响|显示|发现|表明|产生|促进|优于|用于|测量|维持"
)
CONDITION = re.compile(
    r"\b(?:if|when|unless|provided that|under conditions where)\b[^,;，；]*[,，]"
    r"|(?:^|[,，])\s*(?:如果|当|若|在)[^,;，；]*[,，]"
)
CONDITION_START = re.compile(r"\b(?:if|when|unless|provided that|under conditions where)\b|如果|若是")


def read_text(path):
    data = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def read_jsonl(path):
    text = read_text(path)
    for line_number, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("需要 JSON 对象")
            except ValueError as exc:
                raise ValueError("{} 第 {} 行：{}".format(path, line_number, exc)) from exc
            yield line_number, row


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     newline="\n", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"-\r?\n([^\W\d_])",
                  lambda match: match[1] if match[1].islower() else match[0], text)
    return " ".join(text.translate(TRANSLATION).split()).casefold()


def issue(issues, severity, code, message, where):
    issues.append({"severity": severity, "code": code, "message": message, "where": where})


def report_check(name, path, counts, issues):
    ok = not any(item["severity"] == "error" for item in issues)
    write_json(path, {"script": name, "ok": ok, "counts": counts, "issues": issues})
    print("{} [{}] {}".format(name, "OK" if ok else "ERROR",
                             " ".join("{}={}".format(key, value) for key, value in counts.items())))
    print("报告 {}".format(path))
    for item in sorted(issues, key=lambda item: ("error", "warn", "info").index(item["severity"]))[:3]:
        print("{} {}".format(item["code"], " ".join(item["message"].split())[:180]))


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def vocabulary(path):
    entries = [
        {"name": name, "uri": None, "description": details.split("｜")[0],
         "direction": details.split("｜")[1]}
        for name, details in VOCABULARY.items()
    ]
    merged = {entry["name"]: entry for entry in entries}
    if path:
        for entry in json.loads(read_text(path)):
            name = entry["name"]
            if not nonempty_text(name):
                raise ValueError("词表 name 需要非空字符串")
            merged[name] = {**merged.get(name, {}), **entry}
    return merged


def numbers(text):
    for match in NUMBER.finditer(normalize(str(text))):
        token = match[0]
        try:
            yield Decimal(token.replace(",", "")), token
        except InvalidOperation:
            continue


# 表号、图号、行号和置信水平（"95% CI"、"95% 置信区间"）是引用或设定，不是需要证据支撑的数据。
# 在 normalize 之后匹配：全角括号已变成半角；中文字符算 \w，所以不用 \b。
_REF_EN = r"(?<![a-z])(?:table|tab\.|fig\.?|figure|row|column)(?![a-z])"
_REF_ZH = r"(?:附表|附图|(?:(?<![一-鿿])|(?<=[见如据按从由在详参与和及]))[表图])"
REFERENCE = re.compile(
    r"\((?=[^()]*(?:" + _REF_EN + r"|[表图]\s*[a-z]?[0-9]))[^()]*\)"
    r"|" + _REF_EN + r"\s*[a-z]?[0-9]+[a-z]?(?![a-z0-9])"
    r"|" + _REF_ZH + r"\s*[a-z]?[0-9]+[a-z]?(?![0-9])"
    r"|第\s*[0-9]+\s*(?:行|列|节|章|页|段)"
    r"|(?<![0-9.])[0-9]+(?:\.[0-9]+)?\s*%\s*(?:的\s*)?(?=ci(?![a-z])|confidence|credible|置信|可信)"
)
TABLE_NAME = re.compile(r"^\W*((?:table|tab\.?|附表|表)\s*[a-z]?[0-9]+[a-z]?)(?![0-9])")


def comparison_values(obj):
    """(field, text) pairs of the numbers stated in object.comparison: group values and interval."""
    comparison = obj.get("comparison") if isinstance(obj, dict) else None
    if not isinstance(comparison, dict):
        return []
    pairs = [("object.comparison.interval", comparison.get("interval"))]
    for group in comparison.get("groups") or []:
        if isinstance(group, dict):
            pairs.append(("object.comparison.groups", group.get("value")))
    return pairs


def condition_numbers(value):
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            yield from numbers(value)
        return
    for item in value:
        yield from condition_numbers(item)


def atomicity_suspect(claim):
    text = CONDITION.sub("", normalize(claim))
    text = CONDITION_START.split(text, maxsplit=1)[0]
    if re.search(r"[;；]|[,，]\s*(?:whereas|while)\b|\brespectively\b", text):
        return True
    parts = re.split(r"\band\b|以及|并且", text)
    return any(VERB.search(left) and VERB.search(right)
               for left, right in zip(parts, parts[1:]))


def canonical(value):
    if isinstance(value, str):
        return normalize(value)
    if isinstance(value, dict):
        return {normalize(key): canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical(item) for item in value]
    return value


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def json_tables(value, found):
    """Collect objects shaped like {"id", "label", "columns", "rows"} from parsed JSON."""
    if isinstance(value, dict):
        rows = value.get("rows")
        if isinstance(rows, list) and rows:
            columns = []
            for column in value.get("columns") or []:
                if isinstance(column, dict):
                    key = cell_text(column.get("id") or column.get("label"))
                    columns.append((key, cell_text(column.get("label") or key)))
                else:
                    columns.append((cell_text(column), cell_text(column)))
            parsed = []
            for position, row in enumerate(rows, 1):
                if isinstance(row, dict):
                    cells = {str(key): cell_text(item) for key, item in row.items()}
                elif isinstance(row, list):
                    keys = [key for key, _ in columns] + [str(index) for index in range(len(columns) + 1, len(row) + 1)]
                    cells = dict(zip(keys, (cell_text(item) for item in row)))
                else:
                    continue
                for key in cells:
                    if key != "id" and all(key != known for known, _ in columns):
                        columns.append((key, key))
                first = next((item for key, item in cells.items() if key != "id"), "")
                parsed.append({"id": cells.get("id") or first or str(position), "cells": cells, "json": row})
            found.append({"id": cell_text(value.get("id")), "label": cell_text(value.get("label")),
                          "columns": columns, "rows": parsed})
            return
        for item in value.values():
            json_tables(item, found)
    elif isinstance(value, list):
        for item in value:
            json_tables(item, found)


def table_name(text):
    """'Table 1' / '表 1' from the first line of a caption, or ''."""
    for line in (text or "").split("\n"):
        if line.strip() and not line.strip().startswith("|"):
            match = TABLE_NAME.match(normalize(line))
            return match[1] if match else ""
    return ""


def markdown_table(raw, caption=""):
    lines = [line.strip() for line in raw.split("\n") if line.strip().startswith("|")]
    if len(lines) < 2:
        return []
    # 表题可能和表格在同一单元（紧贴表格的上一行），也可能是上一个原文单元
    name = table_name(raw) or table_name(caption)
    label = next((line.strip() for line in (raw + "\n" + (caption or "")).split("\n")
                  if line.strip() and not line.strip().startswith("|")), "") if name else ""

    def split(line):
        return [cell.strip() for cell in line.strip("|").split("|")]

    header = [cell or str(index) for index, cell in enumerate(split(lines[0]), 1)]
    rows = []
    for line in lines[1:]:
        if re.fullmatch(r"[|:\-\s]+", line):
            continue
        cells = split(line)
        keys = header + [str(index) for index in range(len(header) + 1, len(cells) + 1)]
        rows.append({"id": cells[0] if cells else "", "cells": dict(zip(keys, cells)), "json": None})
    return [{"id": name, "label": label[:120], "columns": [(key, key) for key in header], "rows": rows}] if rows else []


_TABLE_CACHE = {}


def parse_tables(raw, caption=""):
    """Tables in one source unit: JSON tables (source_index keeps them as JSON text) or Markdown pipe tables."""
    key = (raw, caption or "")
    if key not in _TABLE_CACHE:
        found = []
        stripped = raw.strip()
        if stripped[:1] in ("[", "{"):
            try:
                json_tables(json.loads(stripped), found)
            except ValueError:
                pass
        _TABLE_CACHE[key] = found or markdown_table(raw, caption)
    return _TABLE_CACHE[key]


def entry_tables(entry):
    return parse_tables(entry[2], entry[4])


def table_key(value):
    return re.sub(r"^(?:table|tab\.?|附表|表|t)\s*", "", normalize(cell_text(value)))


def table_matches(table, wanted, anonymous=False):
    """Whether `wanted` (T1 / Table 1 / 表 1) names this table. A table with neither id nor label
    matches only when `anonymous` is set, i.e. the evidence already pointed at its unit."""
    if not nonempty_text(cell_text(wanted)):
        return True
    names = {table_key(table[key]) for key in ("id", "label") if nonempty_text(table[key])}
    return table_key(wanted) in names if names else anonymous


def find_row(table, wanted):
    wanted = normalize(cell_text(wanted))
    rows = table["rows"]
    for test in (lambda row: normalize(row["id"]) == wanted,
                 lambda row: any(normalize(item) == wanted for item in row["cells"].values()),
                 lambda row: any(normalize(item).startswith(wanted) for item in row["cells"].values())):
        hits = [row for row in rows if test(row)]
        if hits:
            return hits[0]
    return None


def find_column(table, row, wanted):
    wanted = normalize(cell_text(wanted))
    for key, label in table["columns"]:
        if wanted in (normalize(key), normalize(label)) and key in row["cells"]:
            return key
    return next((key for key in row["cells"] if normalize(key) == wanted), None)


def row_quote(row, text):
    """A verbatim fragment of a JSON table row that can be copied as quote, when one exists."""
    if not isinstance(row["json"], dict):
        return None
    fragment = json.dumps(row["json"], ensure_ascii=False)[1:-1]
    return fragment if normalize(fragment) in text else None


class UnitIndex:
    def __init__(self, path):
        self.by_unit = defaultdict(list)
        self.by_paragraph = defaultdict(list)
        self.by_page = defaultdict(list)
        self.tables = defaultdict(list)
        self.sources = set()
        previous = {}
        for _, unit in read_jsonl(path):
            raw = unit.get("text") or ""
            source = unit.get("source_id")
            # entry：(unit_id, 规范化文本, 原文, 来源, 上一个单元的原文——表题常在表格上方单独成段)
            entry = (unit.get("unit_id"), normalize(raw), raw, source, previous.get(source, ""))
            previous[source] = raw
            if nonempty_text(source):
                self.sources.add(source)
            if unit.get("unit_id"):
                self.by_unit[unit["unit_id"]].append(entry)
            paragraph = unit.get("paragraph_id")
            loc = unit.get("loc") or {}
            if not paragraph and loc.get("type") == "jats_paragraph":
                paragraph = loc.get("value")
            if source and paragraph:
                self.by_paragraph[source, paragraph].append(entry)
            if source and unit.get("page") is not None:
                self.by_page[source, unit["page"]].append(entry)
            if unit.get("kind") == "table" or raw.strip()[:1] in ("[", "{", "|"):
                self.tables[source].append(entry)

    def locate(self, evidence):
        source = evidence.get("source_id")
        unit = evidence.get("unit_id")
        paragraph = evidence.get("paragraph_id")
        page = evidence.get("page")
        if nonempty_text(unit):
            return self.by_unit.get(unit, ())
        if nonempty_text(source) and nonempty_text(paragraph):
            return self.by_paragraph.get((source, paragraph), ())
        if nonempty_text(source) and isinstance(page, int) and not isinstance(page, bool):
            return self.by_page.get((source, page), ())
        return ()

    def find_table(self, source, wanted):
        """Table units of one source that hold a table whose id or label is `wanted`."""
        if not nonempty_text(cell_text(wanted)):
            return []
        return [entry for entry in self.tables.get(source, ())
                if any(table_matches(table, wanted) for table in entry_tables(entry))]


def check_table(locator, entries, quote, counts, issues, where):
    """Verify a {"id", "row", "column"} table locator cell by cell against the located unit."""
    counts["table_refs"] += 1
    columns = locator.get("column", locator.get("columns"))
    columns = [columns] if isinstance(columns, (str, int, float)) else columns if isinstance(columns, list) else []
    wanted_row = locator.get("row")
    tables = [table for entry in entries for table in entry_tables(entry)
              if table_matches(table, locator.get("id"), anonymous=True)]
    if not any(entry_tables(entry) for entry in entries):
        # 原文单元不是结构化表格（例如 PDF 文字层里的表）：只能确认行标签在单元里
        if nonempty_text(cell_text(wanted_row)) and not any(normalize(cell_text(wanted_row)) in entry[1] for entry in entries):
            issue(issues, "error", "TABLE_LOCATOR_NOT_FOUND", "所指单元里没有行 {}".format(wanted_row), where)
        return
    if not tables:
        issue(issues, "error", "TABLE_LOCATOR_NOT_FOUND", "所指单元里没有表 {}".format(locator.get("id")), where)
        return
    if not nonempty_text(cell_text(wanted_row)) or not columns:
        issue(issues, "warn", "TABLE_CELL_UNSPECIFIED", "表格证据要写明 row 和 column，才能逐格核对", where)
        if not nonempty_text(cell_text(wanted_row)):
            return
    hits = [(table, row) for table in tables for row in [find_row(table, wanted_row)] if row]
    if not hits:
        issue(issues, "error", "TABLE_LOCATOR_NOT_FOUND", "表 {} 中没有行 {}".format(
            tables[0]["id"] or tables[0]["label"] or "", wanted_row), where)
        return
    table, row = hits[0]
    quote_numbers = {number for number, _ in numbers(quote)}
    for column in columns:
        key = find_column(table, row, column)
        if key is None:
            issue(issues, "error", "TABLE_LOCATOR_NOT_FOUND", "表 {} 中没有列 {}".format(
                table["id"] or table["label"] or "", column), where)
            continue
        value = row["cells"][key]
        cell_numbers = {number for number, _ in numbers(value)}
        if cell_numbers and cell_numbers <= quote_numbers or not cell_numbers and normalize(value) in normalize(quote):
            counts["table_cells_verified"] += 1
        else:
            issue(issues, "error", "TABLE_CELL_MISMATCH", "表 {} 行 {} 列 {} 的值是 {}，引文里没有".format(
                table["id"] or table["label"] or "", row["id"], key, value), where)


def show_tables(units):
    shown = 0
    for source, entries in units.tables.items():
        for entry in entries:
            unit_id, text = entry[0], entry[1]
            for table in entry_tables(entry):
                shown += 1
                print("{} | 来源 {} | 表 {} {}".format(unit_id, source, table["id"] or "-", table["label"]).rstrip())
                print("  列：" + "；".join(key if key == label else "{}={}".format(key, label)
                                           for key, label in table["columns"]))
                for row in table["rows"][:60]:
                    print("  行 {}：{}".format(row["id"], " | ".join(
                        "{}={}".format(key, value) for key, value in row["cells"].items() if key != "id")))
                    fragment = row_quote(row, text)
                    if fragment:
                        print("    可原样复制的 quote：" + fragment)
                if len(table["rows"]) > 60:
                    print("  （其余 {} 行未显示）".format(len(table["rows"]) - 60))
    if not shown:
        print("units.jsonl 里没有可解析的结构化表格（PDF 里的表按普通原文单元引用，table 只写 id 和 row）")
    else:
        print('证据写法：{"source_id": …, "unit_id": "<上面的 unit_id>", "paragraph_id": "<表号>", '
              '"table": {"id": "<表号>", "row": "<行>", "column": ["<列>", …]}, "quote": "<从该单元原样复制，含这些格的值>", '
              '"evidence_type": "direct"}')


def assertion_fields(assertion, where, issues):
    def required(record, key, label, expected=str):
        value = record.get(key)
        present = isinstance(value, expected) and (expected is not str or nonempty_text(value))
        if not present:
            issue(issues, "error", "FIELD_MISSING", "{} 缺失或类型错误".format(label), where)
        return present

    for key in ("np_id", "claim_text", "predicate", "confidence_basis"):
        required(assertion, key, key)
    for key in ("polarity", "modality", "attribution", "confidence"):
        if required(assertion, key, key) and assertion[key] not in ENUMS[key]:
            issue(issues, "error", "BAD_ENUM", "{} 的值非法".format(key), where)
    for key in ("subject", "object"):
        if required(assertion, key, key, dict):
            required(assertion[key], "label", key + ".label")
            if key == "subject":
                required(assertion[key], "type", key + ".type")
    required(assertion, "conditions", "conditions", dict)
    required(assertion, "evidence", "evidence", list)


def check_evidence(assertion, units, sources, counts, issues, where):
    evidence = assertion.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        issue(issues, "error", "NO_EVIDENCE", "断言没有证据", where)
        return set()
    if all(isinstance(item, dict) and item.get("evidence_type") == "figure_table_only" for item in evidence):
        issue(issues, "warn", "EVIDENCE_FIGURE_ONLY", "全部证据只能从图像读出，需人工确认", where)

    supported_numbers = set()
    for position, item in enumerate(evidence, 1):
        location = dict(where, evidence_index=position)
        counts["evidence"] += 1
        if not isinstance(item, dict):
            issue(issues, "error", "FIELD_MISSING", "evidence 项需要 JSON 对象", location)
            counts["quotes_unmatched"] += 1
            continue
        for key in ("source_id", "quote", "evidence_type"):
            if not nonempty_text(item.get(key)):
                issue(issues, "error", "FIELD_MISSING", "evidence.{} 缺失或类型错误".format(key), location)
        if nonempty_text(item.get("evidence_type")) and item["evidence_type"] not in ENUMS["evidence_type"]:
            issue(issues, "error", "BAD_ENUM", "evidence_type 的值非法", location)
        source = item.get("source_id")
        if sources is not None and nonempty_text(source) and source not in sources:
            issue(issues, "error", "UNKNOWN_SOURCE", "未知来源 {}".format(source), location)

        locator = item.get("table")
        if locator is not None and not isinstance(locator, dict):
            issue(issues, "error", "FIELD_MISSING", "evidence.table 需要 JSON 对象", location)
            locator = None
        candidates = units.locate(item)
        owners = {entry[3] for entry in candidates if nonempty_text(entry[3])}
        if nonempty_text(source) and owners and source not in owners:
            # unit_id 属于另一篇来源。两边都是已知来源名时是真错配；命名体系不同（如 source.json 不用 S1）只提醒
            known = source in units.sources or (sources is not None and owners & sources)
            issue(issues, "error" if known else "warn", "SOURCE_MISMATCH",
                  "unit_id {} 属于来源 {}，证据写的 source_id 是 {}".format(
                      item.get("unit_id"), "、".join(sorted(owners)), source), location)
        if not candidates:
            # 常见写法：paragraph_id 填表号（T1 / Table 1），unit_id 留空
            wanted = (locator or {}).get("id") or item.get("paragraph_id")
            candidates = units.find_table(source, wanted)
            if candidates:
                issue(issues, "warn", "TABLE_UNIT_RESOLVED", "按表号 {} 找到原文单元 {}，请把 unit_id 填成它".format(
                    wanted, ", ".join(str(entry[0]) for entry in candidates)), location)
        quote = item.get("quote")
        normalized = normalize(quote) if isinstance(quote, str) else ""
        if locator is not None and candidates:
            check_table(locator, candidates, quote if isinstance(quote, str) else "", counts, issues, location)
        if normalized and any(normalized in entry[1] for entry in candidates):
            counts["quotes_matched"] += 1
        else:
            counts["quotes_unmatched"] += 1
            if not candidates:
                issue(issues, "error", "LOCATOR_NOT_FOUND", "未找到证据定位对应的原文单元", location)
            else:
                issue(issues, "error", "QUOTE_NOT_FOUND", "所指原文单元中未找到引文", location)

        if isinstance(quote, str):
            supported_numbers.update(number for number, _ in numbers(quote))
            if len(quote) > 400:
                issue(issues, "warn", "EVIDENCE_NOT_MINIMAL", "引文超过 400 字符", location)
            if assertion.get("modality") == "observed" and MODAL.search(normalized):
                issue(issues, "warn", "MODALITY_MISMATCH", "证据有不确定措辞，断言标为 observed", location)
    return supported_numbers


def check_assertions(args, vocab, units, sources, issues):
    counts = dict.fromkeys(("assertions", "evidence", "quotes_matched", "quotes_unmatched",
                           "table_refs", "table_cells_verified", "atomicity_warnings", "duplicates"), 0)
    seen = defaultdict(dict)
    id_lines = {}
    for line, assertion in read_jsonl(args.assertions):
        counts["assertions"] += 1
        where = {"np_id": assertion.get("np_id"), "line": line}
        assertion_fields(assertion, where, issues)
        np_id = assertion.get("np_id")
        if nonempty_text(np_id):
            if np_id in id_lines:
                # np_id 决定导出的命名图 IRI，重复会让两条断言的图合并
                issue(issues, "error", "DUPLICATE_NP_ID",
                      "np_id 与第 {} 行相同，每条断言要用不同的 np_id".format(id_lines[np_id]), where)
            else:
                id_lines[np_id] = line
        predicate = assertion.get("predicate")
        if nonempty_text(predicate) and predicate not in vocab:
            issue(issues, "error", "UNKNOWN_PREDICATE", "未知谓词 {}".format(predicate), where)
        polarity = assertion.get("polarity")
        if polarity == "negative" and predicate in ("no_significant_effect_on", "not_associated_with"):
            issue(issues, "warn", "DOUBLE_NEGATION", "谓词已含否定，polarity 又标为 negative", where)
        supported_numbers = check_evidence(assertion, units, sources, counts, issues, where)

        claim = assertion.get("claim_text")
        if nonempty_text(claim) and atomicity_suspect(claim):
            counts["atomicity_warnings"] += 1
            issue(issues, "warn", "ATOMICITY_SUSPECT", "断言疑似包含并列谓语", where)
        obj = assertion.get("object")
        value = obj.get("value") if isinstance(obj, dict) else None
        needed = {}
        for field, text in [("claim_text", claim), ("object.value", value)] + comparison_values(obj):
            if isinstance(text, (str, int, float)) and not isinstance(text, bool):
                for number, token in numbers(REFERENCE.sub(" ", normalize(str(text)))):
                    needed.setdefault(number, (token, field))
        for number, (token, field) in needed.items():
            if number not in supported_numbers:
                issue(issues, "error", "NUMBER_NOT_IN_EVIDENCE", "证据未出现数字 {}（{}）".format(token, field), where)

        conditions = assertion.get("conditions")
        if isinstance(conditions, dict):
            for key, data in conditions.items():
                values = {}
                for number, token in condition_numbers(data):
                    values.setdefault(number, token)
                for number, token in values.items():
                    if number not in supported_numbers:
                        issue(issues, "warn", "CONDITION_NUMBER_NOT_IN_EVIDENCE",
                              "条件 {} 的数字 {} 未出现在证据引文中".format(key, token),
                              dict(where, condition=key))

        core = [assertion.get("subject"), predicate, obj, conditions]
        if (isinstance(core[0], dict) and nonempty_text(predicate) and isinstance(obj, dict)
                and isinstance(core[3], dict) and polarity in ENUMS["polarity"]):
            signature = json.dumps(canonical(core), ensure_ascii=False, sort_keys=True)
            prior = seen[signature]
            if polarity in prior:
                counts["duplicates"] += 1
                issue(issues, "error", "DUPLICATE_ASSERTION", "与 {} 重复".format(prior[polarity]), where)
            opposite = "negative" if polarity == "positive" else "positive"
            if opposite in prior:
                issue(issues, "warn", "CONFLICTING_ASSERTIONS", "与 {} 的极性相反".format(prior[opposite]), where)
            prior.setdefault(polarity, assertion.get("np_id") or "第 {} 行".format(line))
    return counts


def load_sources(path, issues):
    if path is None:
        return None
    rows = json.loads(read_text(path))
    sources = set()
    for row in rows if isinstance(rows, list) else [rows]:
        source = row.get("source_id")
        if nonempty_text(source):
            sources.add(source)
        missing = [key for key in ("doi", "year", "authors", "title")
                   if not row.get(key) or isinstance(row[key], str) and not row[key].strip()]
        if missing:
            issue(issues, "warn", "SOURCE_INCOMPLETE", "来源缺少 {}".format("、".join(missing)),
                  {"source_id": source})
    return sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assertions", type=Path)
    parser.add_argument("--units", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--vocab", type=Path)
    parser.add_argument("--report", type=Path, default=Path(os.getenv("CASE_WORK_DIR", "/app/work"))
                        / "checks" / "np_check.json")
    parser.add_argument("--dump-vocab", action="store_true", help="将合并后的词表输出为 JSON")
    parser.add_argument("--show-tables", action="store_true",
                        help="只需 --units：列出原文里可解析的表格（unit_id、表号、行号、列号、可原样复制的 quote）")
    args = parser.parse_args()
    if args.show_tables and args.units is None:
        parser.error("--show-tables 需要 --units")
    if not (args.dump_vocab or args.show_tables) and (args.assertions is None or args.units is None):
        parser.error("--assertions 和 --units 必须一并提供")
    try:
        vocab = vocabulary(args.vocab)
        if args.dump_vocab:
            print(json.dumps(list(vocab.values()), ensure_ascii=False))
            return 0
        issues = []
        units = UnitIndex(args.units)
        if args.show_tables:
            show_tables(units)
            return 0
        sources = load_sources(args.source, issues)
        counts = check_assertions(args, vocab, units, sources, issues)
        report_check("np_check", args.report, counts, issues)
    except Exception as exc:
        print("np_check: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
