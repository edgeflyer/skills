#!/usr/bin/env python3
"""核对论文笔记的证据和章节覆盖。"""

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import defaultdict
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


def add_issue(issues, severity, code, message, **where):
    issues.append({"severity": severity, "code": code, "message": message, "where": where})


def write_report(path, script, counts, issues):
    report = {
        "script": script,
        "ok": not any(issue["severity"] == "error" for issue in issues),
        "counts": counts,
        "issues": issues,
    }
    write_json(path, report)
    print(", ".join("{}={}".format(key, value) for key, value in counts.items()))
    print("报告：{}".format(path))


def report_path(script):
    return Path(os.environ.get("CASE_WORK_DIR", "/app/work")) / "checks" / (script + ".json")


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


PUNCTUATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"-(?:\r\n?|\n)(?=[^\W\d_])",
                  lambda match: "" if text[match.end()].islower() else match.group(), text)
    text = text.translate(PUNCTUATION)
    return " ".join(text.split()).casefold()


# Keep the unit in the identity. Spaces, TeX unit spacing and equivalent
# decimal/scientific representations do not change the value.
NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<sign>[+-]?)"
    r"(?P<mantissa>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
    r"(?:[eE](?P<exp>[+-]?[0-9]+)"
    r"|\s*(?:\\times|×|\\cdot)\s*10\s*\^\s*"
    r"(?:\{\s*(?P<braced_exp>[+-]?[0-9]+)\s*\}|(?P<plain_exp>[+-]?[0-9]+)))?"
    r"(?:(?:\s|\\[,;: ])*(?P<unit>\\?%|°C|mmHg|mg|kg|nm|ms|GB|K|s|h)"
    r"(?![A-Za-z0-9_]))?(?![A-Za-z0-9_]|\.[0-9])"
)


# 笔记里指向位置的编号不是数据：第 3 节、表 1、Table 2、[1]、§3.2、¶2、p.5、第23行、（1）
REFERENCE_MARK = re.compile(
    r"第\s*\d+(?:\s*[-–—~～至到]\s*\d+)?\s*[行页节章段条列项部分篇]"
    r"|[表图]\s*\d+(?:\.\d+)*[a-z]?"
    r"|(?<![A-Za-z])(?i:tables?|tab\.|figs?\.|figures?|sections?|sec\.|eqs?\.|equations?|appendix|chapters?|pages?|pp?\.|lines?|rows?)"
    r"\s*\d+(?:\.\d+)*[a-z]?(?:\s*[-–—]\s*\d+)?"
    r"|§\s*\d+(?:\.\d+)*|¶\s*\d+"
    r"|\[\s*\d+(?:\s*[,，;；–-]\s*\d+)*\s*\]"
    r"|[（(]\s*\d{1,2}\s*[)）]"
)
# 同一个量的单位写法：原文 44.5 h、笔记 44.5 小时 / hours 视为同一个数
UNIT_ALIASES = {"hours": "h", "hour": "h", "hrs": "h", "hr": "h", "小时": "h", "时": "h",
                "seconds": "s", "second": "s", "sec": "s", "秒": "s", "毫秒": "ms", "milliseconds": "ms",
                "毫克": "mg", "千克": "kg", "公斤": "kg", "纳米": "nm", "℃": "°C", "摄氏度": "°C",
                "毫米汞柱": "mmHg", "百分比": "%"}


def mask_references(text):
    return REFERENCE_MARK.sub(lambda match: " " * len(match.group()), text)


def same_number(value, supported):
    """数值和数量级相同即可；两边都写了单位、且归一后仍不同时才算不同的数。"""
    if value in supported:
        return True
    sign, digits, scale, unit = value
    unit = UNIT_ALIASES.get(unit, unit)
    for other in supported:
        if other[:3] == (sign, digits, scale):
            other_unit = UNIT_ALIASES.get(other[3], other[3])
            if not unit or not other_unit or unit == other_unit:
                return True
    return False


def number_matches(text):
    text = unicodedata.normalize("NFKC", text).translate(PUNCTUATION)
    for match in NUMBER_PATTERN.finditer(text):
        mantissa = match["mantissa"].replace(",", "")
        whole, _, fraction = mantissa.partition(".")
        coefficient = (whole + fraction).lstrip("0")
        digits = coefficient.rstrip("0")
        unit = (match["unit"] or "").lstrip("\\")
        if not digits:
            yield match, ("", "0", 0, unit)
            continue
        exponent = match["exp"] or match["braced_exp"] or match["plain_exp"] or "0"
        scale = int(exponent) - len(fraction) + len(coefficient) - len(digits)
        sign = "-" if match["sign"] == "-" else ""
        yield match, (sign, digits, scale, unit)


PAPER_FIELDS = ("research_question", "data", "methods", "key_findings", "limitations", "conclusion")
PAPER_STATUSES = ("reported", "not_reported", "unclear")
EXCLUDED_HEADING = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+)*[.、)]?\s*)?"
    r"(?:references?|bibliography|literature cited|works cited|"
    r"acknowledg(?:e)?ments?|参考文献|参考资料|致谢|鳴謝|鸣谢)(?:\b|$|[：:])"
)


def is_anchor_key(key):
    return key == "anchors" or key.endswith("_anchors")


def item_objects(value, path="$"):
    if isinstance(value, dict):
        yield value, path
        for key, item in value.items():
            if not is_anchor_key(key):
                yield from item_objects(item, "{}.{}".format(path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value, 1):
            yield from item_objects(item, "{}[{}]".format(path, index))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


class EvidenceAudit:
    def __init__(self, units):
        self.by_id = {}
        self.by_page = defaultdict(list)
        self.by_paragraph = defaultdict(list)
        self.text = {}
        self.numbers = {}
        for unit in units:
            uid = unit["unit_id"]
            source = unit.get("source_id")
            loc = unit.get("loc") or {}
            self.by_id[uid] = unit
            self.text[uid] = normalize(unit["text"])
            if source and unit.get("page") is not None:
                self.by_page[(source, unit["page"])].append(uid)
            if source and loc.get("type") == "jats_paragraph" and loc.get("value") is not None:
                self.by_paragraph[(source, loc["value"])].append(uid)

    def locate(self, anchor):
        uid, source = anchor.get("unit_id"), anchor.get("source_id")
        if uid:
            return [uid] if uid in self.by_id else []
        if source and anchor.get("paragraph_id") is not None:
            return self.by_paragraph.get((source, anchor["paragraph_id"]), [])
        if source and anchor.get("page") is not None:
            return self.by_page.get((source, anchor["page"]), [])
        return []

    def check_anchor(self, anchor, count, issues, where):
        if not isinstance(anchor, dict):
            anchor = {}
        candidates = self.locate(anchor)
        where.update({key: anchor[key] for key in ("unit_id", "source_id", "paragraph_id", "page")
                      if anchor.get(key) is not None})
        count["anchors"] += 1
        if not candidates:
            count["quotes_unmatched"] += 1
            add_issue(issues, "error", "LOCATOR_NOT_FOUND", "找不到证据所指的原文单元", **where)
            return set()

        raw_quote = anchor["quote"] if nonempty(anchor.get("quote")) else ""
        quote = normalize(raw_quote)
        matched = [uid for uid in candidates if quote and quote in self.text[uid]]
        if matched:
            count["quotes_matched"] += 1
        else:
            count["quotes_unmatched"] += 1
            add_issue(issues, "error", "QUOTE_NOT_FOUND", "引文未在证据所指的原文中命中", **where)

        values = {value for _, value in number_matches(raw_quote)} if matched else set()
        for uid in matched or (candidates if len(candidates) == 1 else []):
            if uid not in self.numbers:
                self.numbers[uid] = {value for _, value in number_matches(self.by_id[uid]["text"])}
            values.update(self.numbers[uid])
        return values


def check_paper_card(card, issues):
    for field in PAPER_FIELDS:
        entry = card.get(field) if isinstance(card, dict) else None
        if not isinstance(entry, dict) or entry.get("status") not in PAPER_STATUSES:
            add_issue(issues, "error", "FIELD_STATUS_MISSING", "论文卡字段缺失或状态无效", field=field)
        elif entry["status"] == "reported" and not entry.get("anchors"):
            add_issue(issues, "error", "UNANCHORED", "已报告的论文卡字段缺少证据", field=field)


def check_anchors(notes, evidence, counts, issues):
    for item, path in item_objects(notes):
        supported_numbers = set()
        has_anchor = False
        # anchors 以及 purpose_anchors、reviewer_anchors 等所有 *_anchors 都要核对
        for key, anchors in item.items():
            if not is_anchor_key(key) or not isinstance(anchors, list):
                continue
            for index, anchor in enumerate(anchors, 1):
                has_anchor = True
                where = {"path": path, "anchor_index": index}
                if key != "anchors":
                    where["anchor_key"] = key
                supported_numbers.update(evidence.check_anchor(anchor, counts, issues, where))
        # 论文卡片里标为未报告/不明确且没有证据的字段，文字里的数字是在描述缺了什么，不要求出处
        if not has_anchor and item.get("status") in ("not_reported", "unclear"):
            continue
        for key in ("value", "text", "finding"):
            if nonempty(item.get(key)):
                for match, value in number_matches(mask_references(item[key])):
                    if not same_number(value, supported_numbers):
                        add_issue(issues, "error", "NUMBER_NOT_IN_ANCHOR",
                                  "该笔记的证据中没有数字 {}".format(match.group()),
                                  path=path, field=key, number=match.group())


def check_unanchored_items(notes, issues):
    """要点、发现、知识点都应带证据；缺了报 warn，提醒补上。"""
    groups = [("findings", notes.get("findings")), ("knowledge_points", notes.get("knowledge_points"))]
    for index, section in enumerate(notes.get("section_notes") or [], 1):
        if isinstance(section, dict):
            groups.append(("section_notes[{}].points".format(index), section.get("points")))
    for name, items in groups:
        for index, item in enumerate(items if isinstance(items, list) else [], 1):
            if isinstance(item, dict) and not any(is_anchor_key(k) and v for k, v in item.items()):
                add_issue(issues, "warn", "UNANCHORED", "该条笔记没有原文证据",
                          path="$.{}[{}]".format(name, index))


def check_sections(section_notes, sections, counts, issues):
    positions = {section["sec_id"]: index for index, section in enumerate(sections)}
    seen = set()
    furthest = -1
    warned_about_order = False
    for index, section in enumerate(section_notes, 1):
        sid = section.get("sec_id")
        points = section.get("points") or []
        if not isinstance(sid, str) or sid not in positions:
            add_issue(issues, "error", "UNKNOWN_SECTION", "大纲中没有该章节", sec_id=sid,
                      section_note=index)
        else:
            position = positions[sid]
            if position < furthest and not warned_about_order:
                add_issue(issues, "warn", "ORDER_MISMATCH", "章节笔记的顺序与大纲不一致",
                          sec_id=sid, section_note=index)
                warned_about_order = True
            furthest = max(furthest, position)
            if any(nonempty(point.get("text")) for point in points):
                seen.add(sid)
        for point_index, point in enumerate(points, 1):
            if point.get("attribution") not in ("this_study", "cited_work"):
                add_issue(issues, "warn", "ATTRIBUTION_MISSING", "笔记点缺少有效的成果归属",
                          sec_id=sid, section_note=index, point=point_index)
    counts["sections_covered"] = len(seen)
    by_id = {section["sec_id"]: section for section in sections}
    top = [section for section in sections if section.get("parent") is None]
    # 题名被索引成唯一的顶层标题、正文各节都挂在它下面时，它只是题名，不算正文章节
    wrapper = top[0]["sec_id"] if len(top) == 1 and len(sections) > 1 else None

    def lineage(section):
        while section is not None:
            yield section["sec_id"]
            section = by_id.get(section.get("parent"))

    covered = set()
    for sid in seen:
        covered.update(lineage(by_id[sid]))      # 写了子节，父节也算覆盖
    for section in sections:
        sid = section["sec_id"]
        if sid == wrapper or section["n_paragraphs"] < 1 or sid in covered:
            continue
        if any(ancestor in seen and ancestor != wrapper for ancestor in lineage(section)):
            continue                              # 在父节笔记里一并写过
        if any(EXCLUDED_HEADING.match(normalize(by_id[a]["title"])) for a in lineage(section)):
            continue
        add_issue(issues, "warn", "SECTION_NOT_COVERED", "有正文段落的章节缺少笔记",
                  sec_id=sid, title=section["title"], level=section["level"])


def audit(notes, units, outline):
    sections = outline["sections"]
    findings = notes.get("findings") or []
    counts = dict(anchors=0, quotes_matched=0, quotes_unmatched=0, sections=len(sections),
                  sections_covered=0, findings=len(findings), findings_with_conditions=0)
    issues = []
    check_paper_card(notes.get("paper_card") or {}, issues)
    check_anchors(notes, EvidenceAudit(units), counts, issues)
    check_unanchored_items(notes, issues)
    check_sections(notes.get("section_notes") or [], sections, counts, issues)
    for index, finding in enumerate(findings, 1):
        if nonempty(finding.get("conditions")):
            counts["findings_with_conditions"] += 1
        else:
            add_issue(issues, "warn", "FINDING_WITHOUT_CONDITIONS", "发现缺少成立条件", finding=index)
    return counts, issues


def main():
    parser = argparse.ArgumentParser(description="核对研究笔记的原文证据、章节覆盖和发现条件。")
    parser.add_argument("--notes", required=True, type=Path)
    parser.add_argument("--units", required=True, type=Path)
    parser.add_argument("--outline", required=True, type=Path)
    parser.add_argument("--report", type=Path, default=report_path("audit_notes"))
    args = parser.parse_args()
    notes = json.loads(read_text(args.notes))
    outline = json.loads(read_text(args.outline))
    counts, issues = audit(notes, read_units(args.units), outline)
    write_report(args.report, "audit_notes", counts, issues)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
