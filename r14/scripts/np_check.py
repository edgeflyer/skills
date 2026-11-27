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


class UnitIndex:
    def __init__(self, path):
        self.by_unit = defaultdict(list)
        self.by_paragraph = defaultdict(list)
        self.by_page = defaultdict(list)
        for _, unit in read_jsonl(path):
            text = normalize(unit.get("text") or "")
            source = unit.get("source_id")
            if unit.get("unit_id"):
                self.by_unit[unit["unit_id"]].append(text)
            paragraph = unit.get("paragraph_id")
            loc = unit.get("loc") or {}
            if not paragraph and loc.get("type") == "jats_paragraph":
                paragraph = loc.get("value")
            if source and paragraph:
                self.by_paragraph[source, paragraph].append(text)
            if source and unit.get("page") is not None:
                self.by_page[source, unit["page"]].append(text)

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
        issue(issues, "warn", "EVIDENCE_FIGURE_ONLY", "全部证据均来自图表", where)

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

        candidates = units.locate(item)
        quote = item.get("quote")
        normalized = normalize(quote) if isinstance(quote, str) else ""
        if normalized and any(normalized in text for text in candidates):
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
                           "atomicity_warnings", "duplicates"), 0)
    seen = defaultdict(dict)
    for line, assertion in read_jsonl(args.assertions):
        counts["assertions"] += 1
        where = {"np_id": assertion.get("np_id"), "line": line}
        assertion_fields(assertion, where, issues)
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
        for text in (claim, value):
            if isinstance(text, (str, int, float)) and not isinstance(text, bool):
                for number, token in numbers(text):
                    needed.setdefault(number, token)
        for number, token in needed.items():
            if number not in supported_numbers:
                issue(issues, "error", "NUMBER_NOT_IN_EVIDENCE", "证据未出现数字 {}".format(token), where)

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
    args = parser.parse_args()
    if not args.dump_vocab and (args.assertions is None or args.units is None):
        parser.error("--assertions 和 --units 必须一并提供")
    try:
        vocab = vocabulary(args.vocab)
        if args.dump_vocab:
            print(json.dumps(list(vocab.values()), ensure_ascii=False))
            return 0
        issues = []
        units = UnitIndex(args.units)
        sources = load_sources(args.source, issues)
        counts = check_assertions(args, vocab, units, sources, issues)
        report_check("np_check", args.report, counts, issues)
    except Exception as exc:
        print("np_check: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
