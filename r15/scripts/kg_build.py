"""Validate a knowledge graph and add explicitly supported instance links.

Evidence is located by (source_id, paragraph_id) for JSON/JATS corpora, or by (source_id, unit_id) + page for
PDF/plain-text corpora indexed by common/source_index.py. Page fields are rejected only when no unit has a page."""

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


TYPES = tuple("Researcher Organization Material Sample Method Model Dataset Task Metric "
              "Result Claim Condition Organism Device Concept Other".split())
RELATIONS = tuple("uses applied_to compares_with outperforms underperforms improves measured_by "
                  "evaluated_on has_property has_value part_of causes associated_with supports "
                  "contradicts produced_by is_instance_of reports".split())
CROSS_SOURCE_RELATIONS = ("compares_with", "contradicts", "supports")
PAGE_KEYS = ("page", "pdf_page", "page_number")
TRANSLATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")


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


def page_fields(value, path=()):
    if isinstance(value, dict):
        for key, item in value.items():
            current = path + (key,)
            if key in PAGE_KEYS and item is not None:
                yield current
            yield from page_fields(item, current)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from page_fields(item, path + (index,))


def index_records(rows, identifier, issues, paged=False):
    index = {}
    for row in rows:
        key = row.get(identifier)
        where = {identifier: key}
        if not nonempty_text(key):
            issue(issues, "error", "FIELD_MISSING", "缺少有效的 {}".format(identifier), where)
        elif key in index:
            code = "DUPLICATE_NODE_ID" if identifier == "node_id" else "DUPLICATE_EDGE_ID"
            issue(issues, "error", code, "{} 重复".format(identifier), where)
        else:
            index[key] = row
        for path in ([] if paged else page_fields(row)):
            issue(issues, "error", "PAGE_FIELD_FORBIDDEN", "JATS 图谱不能使用非空页码",
                  dict(where, field=list(path)))
    return index


class UnitIndex(defaultdict):
    paged = False


def index_units(path):
    """(source_id, paragraph_id) and (source_id, "unit:" + unit_id) -> normalized texts.

    PDF/plain-text corpora (indexed by common/source_index.py) have no paragraph IDs: their evidence uses
    unit_id + page, so units are also keyed by unit_id. units.paged is True when any unit carries a page."""
    units = UnitIndex(list)
    for _, unit in read_jsonl(path):
        source, paragraph = unit.get("source_id"), unit.get("paragraph_id")
        loc = unit.get("loc") or {}
        if paragraph is None and loc.get("type") == "jats_paragraph":
            paragraph = loc.get("value")
        if not (nonempty_text(source) and isinstance(unit.get("text"), str)):
            continue
        text = normalize(unit["text"])
        if nonempty_text(paragraph):
            units[source, paragraph].append(text)
        if nonempty_text(unit.get("unit_id")):
            units[source, "unit:" + unit["unit_id"]].append(text)
        if unit.get("page") is not None:
            units.paged = True
    return units


def check_evidence(row, where, required, units, counts, issues):
    evidence = row.get("evidence")
    matched_sources = set()
    if required and (not isinstance(evidence, list) or not evidence):
        issue(issues, "error", "MISSING_EVIDENCE", "需要至少一条证据", where)
    if not isinstance(evidence, list):
        return matched_sources
    for position, item in enumerate(evidence, 1):
        counts["evidence"] += 1
        location = dict(where, evidence_index=position)
        if not isinstance(item, dict):
            counts["quotes_unmatched"] += 1
            issue(issues, "error", "LOCATOR_NOT_FOUND", "证据缺少可定位的段落", location)
            continue
        source, paragraph, quote = (item.get(key) for key in ("source_id", "paragraph_id", "quote"))
        if not nonempty_text(paragraph) and nonempty_text(item.get("unit_id")):
            paragraph = "unit:" + item["unit_id"]
        if nonempty_text(row.get("source_id")) and source != row["source_id"]:
            what = "边" if "edge_id" in where else "节点"
            issue(issues, "error", "SOURCE_MISMATCH",
                  "{}与证据的 source_id 不一致（实例只能引自己那篇；跨篇的写到 concept 节点或 source_id 为 null 的跨篇边）".format(what),
                  location)
        candidates = ()
        if nonempty_text(source) and nonempty_text(paragraph):
            candidates = units.get((source, paragraph), ())
        normalized = normalize(quote) if isinstance(quote, str) else ""
        if not candidates:
            issue(issues, "error", "LOCATOR_NOT_FOUND", "未找到证据对应的来源和段落", location)
        elif not normalized or not any(normalized in text for text in candidates):
            issue(issues, "error", "QUOTE_NOT_FOUND", "所指段落中未找到引文", location)
        else:
            counts["quotes_matched"] += 1
            matched_sources.add(source)
            continue
        counts["quotes_unmatched"] += 1
    return matched_sources


def check_enums(row, enums, where, issues):
    for key, permitted in enums.items():
        if row.get(key) not in permitted:
            issue(issues, "error", "BAD_ENUM", "{} 的值非法".format(key), where)


def alignment_pairs(alignment, index, issues):
    pairs = set()
    if not isinstance(alignment, list):
        issue(issues, "error", "BAD_ALIGNMENT", "alignment 需要 JSON 数组", {})
        return pairs
    for position, record in enumerate(alignment, 1):
        if not isinstance(record, dict):
            issue(issues, "error", "BAD_ALIGNMENT", "对齐记录需要 JSON 对象", {"alignment_index": position})
            continue
        target = record.get("into")
        where = {"node_id": target, "alignment_index": position}
        check_enums(record, {"decision": ("merge", "not_merge")}, where, issues)
        if record.get("decision") == "merge" and not nonempty_text(record.get("basis")):
            issue(issues, "error", "ALIGNMENT_NO_BASIS", "合并决定缺少依据", where)
        members = record.get("nodes") if isinstance(record.get("nodes"), list) else []
        identifiers = [item for item in members if nonempty_text(item)]
        if nonempty_text(target):
            identifiers.append(target)
        missing = [item for item in dict.fromkeys(identifiers) if item not in index]
        if missing:
            issue(issues, "error", "ALIGNMENT_UNKNOWN_NODE", "对齐记录引用了不存在的节点：{}".format("、".join(missing)),
                  where)
        sources = {index[item].get("source_id") for item in members if nonempty_text(item) and item in index
                   and index[item].get("scope") == "instance"}
        if (record.get("decision") == "merge" and len(sources) > 1 and nonempty_text(target) and target in index
                and index[target].get("scope") != "concept"):
            issue(issues, "error", "ALIGNMENT_INSTANCE_MERGE",
                  "不同论文的实例不能并成一个实例：into 必须是 concept 节点，两边实例用 instance_of 指向它", where)
        pairs.update(frozenset(pair) for pair in combinations(dict.fromkeys(identifiers), 2))
    return pairs


def check_nodes(nodes, index, edge_index, alignment, units, counts, issues):
    supported_concepts = set()
    derived = []
    duplicates = defaultdict(list)
    for node in nodes:
        identifier, scope, source = (node.get(key) for key in ("node_id", "scope", "source_id"))
        where = {"node_id": identifier}
        check_enums(node, {"type": TYPES, "scope": ("instance", "concept")}, where, issues)
        check_evidence(node, where, scope == "instance", units, counts, issues)
        if scope == "instance" and not nonempty_text(source):
            issue(issues, "error", "FIELD_MISSING", "instance 节点缺少 source_id", where)
        if scope == "concept" and source is not None:
            issue(issues, "error", "SOURCE_MISMATCH", "concept 节点的 source_id 必须为空", where)

        parent = node.get("instance_of")
        if parent is not None:
            concept = index.get(parent, {}) if nonempty_text(parent) else {}
            if concept.get("scope") != "concept":
                issue(issues, "error", "BAD_INSTANCE_OF", "instance_of 须指向 concept 节点", where)
            elif scope == "instance" and nonempty_text(identifier) and index.get(identifier) is node:
                supported_concepts.add(parent)
                derived_id = "I-" + identifier
                if derived_id in edge_index:
                    issue(issues, "error", "DUPLICATE_EDGE_ID", "原边占用了派生边 ID",
                          dict(where, edge_id=derived_id))
                else:
                    derived.append({
                        "edge_id": derived_id, "head": identifier, "relation": "is_instance_of",
                        "tail": parent, "conditions": {}, "polarity": "positive", "source_id": source,
                        "evidence": node.get("evidence") or [], "derived": True,
                    })

        label = node.get("label")
        if not nonempty_text(label):
            issue(issues, "error", "FIELD_MISSING", "缺少有效的 label", where)
        if (scope == "instance" and nonempty_text(identifier) and nonempty_text(source)
                and nonempty_text(label) and node.get("type") in TYPES):
            prior = duplicates[source, label.casefold(), node["type"]]
            for other in prior:
                if identifier != other and frozenset((identifier, other)) not in alignment:
                    issue(issues, "warn", "POSSIBLE_DUPLICATE", "同来源、同类型、同名节点 {}".format(other), where)
                    break
            prior.append(identifier)

    for identifier, node in index.items():
        if node.get("scope") == "concept" and identifier not in supported_concepts and not node.get("evidence"):
            issue(issues, "warn", "CONCEPT_UNSUPPORTED", "concept 没有 instance 或证据", {"node_id": identifier})
    return derived


def check_edges(edges, index, units, counts, issues):
    enums = {"relation": RELATIONS, "polarity": ("positive", "negative"),
             "evidence_strength": ("direct", "indirect", "reported_from_cited")}
    for edge in edges:
        where = {"edge_id": edge.get("edge_id")}
        check_enums(edge, enums, where, issues)
        matched_sources = check_evidence(edge, where, True, units, counts, issues)
        source = edge.get("source_id")
        if source is None and edge.get("relation") in CROSS_SOURCE_RELATIONS:
            if isinstance(edge.get("evidence"), list) and edge["evidence"] and len(matched_sources) < 2:
                issue(issues, "error", "MISSING_EVIDENCE", "跨来源边需要至少两个来源的可核对证据", where)
        elif not nonempty_text(source):
            issue(issues, "error", "SOURCE_REQUIRED", "边缺少 source_id", where)
        endpoints = {}
        for key in ("head", "tail"):
            identifier = edge.get(key)
            if not nonempty_text(identifier) or identifier not in index:
                issue(issues, "error", "DANGLING_EDGE", "{} 指向不存在的节点".format(key), where)
            else:
                endpoints[key] = index[identifier]
        if len(endpoints) == 2:
            head, tail = endpoints["head"], endpoints["tail"]
            crosses = (head.get("scope") == tail.get("scope") == "instance" and
                       nonempty_text(head.get("source_id")) and nonempty_text(tail.get("source_id")) and
                       head["source_id"] != tail["source_id"])
            if crosses and edge.get("relation") not in CROSS_SOURCE_RELATIONS:
                counts["cross_source_edges"] += 1
                issue(issues, "warn", "CROSS_SOURCE_EDGE", "关系连接两个不同来源的 instance 节点", where)
            elif crosses and source is not None and len(matched_sources) < 2:
                counts["cross_source_edges"] += 1
                issue(issues, "warn", "CROSS_SOURCE_SINGLE_EVIDENCE",
                      "跨篇 {} 边只有 {} 一篇的证据：若是两篇报告相互印证或冲突，source_id 写 null、两篇各引一句；"
                      "若确是 {} 作者自己的比较陈述，可保留".format(edge.get("relation"), source, source), where)


def frequencies(rows, key):
    return dict(Counter(row[key] for row in rows if nonempty_text(row.get(key))))


def build(args):
    units = index_units(args.units)
    nodes = [row for _, row in read_jsonl(args.nodes)]
    edges = [row for _, row in read_jsonl(args.edges)]
    sources = json.loads(read_text(args.sources))
    if args.alignment and args.alignment.exists():
        alignment = json.loads(read_text(args.alignment) or "[]")
    else:
        alignment = []
        if args.alignment:
            print("提示：{} 不存在，按无对齐记录处理".format(args.alignment))
    counts = {"nodes": len(nodes), "edges": len(edges), "evidence": 0,
              "quotes_matched": 0, "quotes_unmatched": 0, "cross_source_edges": 0}
    issues = []
    index = index_records(nodes, "node_id", issues, units.paged)
    edge_index = index_records(edges, "edge_id", issues, units.paged)
    pairs = alignment_pairs(alignment, index, issues)
    derived = check_nodes(nodes, index, edge_index, pairs, units, counts, issues)
    check_edges(edges, index, units, counts, issues)
    edges.extend(derived)
    stats = {"nodes": len(nodes), "edges": len(edges), "by_type": frequencies(nodes, "type"),
             "by_relation": frequencies(edges, "relation"), "by_source": frequencies(nodes, "source_id")}
    write_json(args.out, {"sources": sources, "nodes": nodes, "edges": edges,
                          "alignment": alignment, "stats": stats})
    report_check("kg_build", args.report, counts, issues)
    print("图谱 {}".format(args.out))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("--nodes", "--edges", "--units", "--sources", "--out"):
        parser.add_argument(key, type=Path, required=True)
    parser.add_argument("--alignment", type=Path)
    parser.add_argument("--report", type=Path, default=Path(os.getenv("CASE_WORK_DIR", "/app/work"))
                        / "checks" / "kg_build.json")
    args = parser.parse_args()
    if args.out.resolve() == args.report.resolve():
        parser.error("--out 和 --report 路径必须不同")
    try:
        build(args)
    except Exception as exc:
        print("kg_build: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
