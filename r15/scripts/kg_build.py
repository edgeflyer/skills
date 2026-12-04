#!/usr/bin/env python3
"""Validate, incrementally merge, export, and render previews for a literature knowledge graph.

Usage:
  python3 kg_build.py --nodes nodes.jsonl --edges edges.jsonl --units units.jsonl --sources sources.json \
      [--alignment alignment.json] [--base-graph base_graph.json] --out graph.json \
      [--export-dir /app/output] [--report checks/kg_build.json]
"""

import argparse
from collections import Counter, defaultdict
import csv
import difflib
from io import StringIO
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import unicodedata
import xml.etree.ElementTree as ET
import zlib


TYPES = tuple(
    "Researcher Organization Material Sample Method Model Dataset Task Metric "
    "Result Claim Condition Organism Device Concept Software Tool Protocol Finding Site Variable Other".split()
)
RELATIONS = tuple(
    "uses applied_to compares_with outperforms underperforms improves measured_by "
    "evaluated_on has_property has_value part_of causes associated_with supports "
    "contradicts produced_by is_instance_of reports".split()
)
CROSS_SOURCE_RELATIONS = ("compares_with", "contradicts", "supports")
COMPARISON_RELATIONS = ("outperforms", "underperforms", "compares_with", "contradicts")
PAGE_KEYS = ("page", "pdf_page", "page_number")
TRANSLATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")

GRAPHML_NS = "http://graphml.graphdrawing.org/xmlns"
SVG_NS = "http://www.w3.org/2000/svg"
XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
NODE_FIELDS = ("node_id", "label", "type", "scope", "source_id", "aliases", "instance_of", "attributes", "evidence")
EDGE_FIELDS = ("edge_id", "head", "relation", "tail", "source_id", "polarity", "evidence_strength", "derived",
               "conditions", "evidence")
COLORS = ("#83c6ed", "#f6b087", "#9cdbab", "#c8b5ee", "#f0ce75", "#e7a9c8", "#8cd6d4", "#c9bd9d")
CONCEPT_COLOR = "#e2e8f0"


def read_text(path):
    data = Path(path).read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def write_atomic(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent), mode="wb", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.close()
            os.replace(temporary, str(path))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def strip_code_fences(text):
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines)
    return text


def issue(issues, severity, code, message, where):
    issues.append({"severity": severity, "code": code, "message": message, "where": where})


def read_jsonl_lenient(path, issues=None):
    raw = strip_code_fences(read_text(path))
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                rows = []
                if issues is not None:
                    issue(issues, "info", "JSON_ARRAY_ACCEPTED",
                          "{} 为 JSON 数组格式，已自动兼容读取".format(path.name), {"file": path.name})
                for idx, item in enumerate(parsed, 1):
                    if isinstance(item, dict):
                        rows.append(item)
                    elif issues is not None:
                        issue(issues, "error", "JSONL_PARSE_ERROR",
                              "{} 第 {} 项不是 JSON 对象".format(path.name, idx),
                              {"file": path.name, "line": idx})
                return rows
        except ValueError:
            pass

    rows = []
    for line_number, line in enumerate(raw.split("\n"), 1):
        candidate = line.strip()
        if not candidate or candidate in ("[", "]"):
            continue
        row = None
        err = None
        for attempt in (candidate, candidate[:-1].rstrip() if candidate.endswith(",") else None):
            if attempt is None:
                continue
            try:
                parsed = json.loads(attempt)
                if not isinstance(parsed, dict):
                    err = "需要 JSON 对象"
                else:
                    row = parsed
                    err = None
                    break
            except ValueError as exc:
                err = str(exc)
        if row is not None:
            rows.append(row)
        elif issues is not None:
            issue(issues, "error", "JSONL_PARSE_ERROR",
                  "{} 第 {} 行解析失败：{}".format(path.name, line_number, err),
                  {"file": path.name, "line": line_number})
        else:
            raise ValueError("{} 第 {} 行：{}".format(path, line_number, err))
    return rows


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").replace("\u00ad", "")
    text = re.sub(r"(\w)-\s*\r?\n\s*([a-z])", r"\1\2", text)
    text = re.sub(r"-\r?\n([^\W\d_])",
                  lambda match: match[1] if match[1].islower() else match[0], text)
    text = re.sub(r"[‘’‛′]", "'", text)
    text = re.sub(r"[“”‟″]", '"', text)
    text = re.sub(r"[‐‑‒–—―−]", "-", text)
    return " ".join(text.translate(TRANSLATION).split()).casefold()


def normalize_tight(text):
    return re.sub(r"\s+", "", normalize(text))


def closest_match(quote, candidates):
    nq = normalize(quote)
    if not nq:
        return None, 0.0
    best_snippet, best_ratio = None, 0.0
    for raw_text, norm_text, _ in candidates:
        if not norm_text:
            continue
        sm = difflib.SequenceMatcher(None, nq, norm_text, autojunk=False)
        match = sm.find_longest_match(0, len(nq), 0, len(norm_text))
        start = max(0, match.b - match.a)
        cand_norm = norm_text[start:start + len(nq) + 16]
        ratio = difflib.SequenceMatcher(None, nq, cand_norm[:len(nq)]).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            clean_raw = " ".join(raw_text.split())
            if clean_raw and len(norm_text) > 0:
                approx_start = max(0, int(start * len(clean_raw) / len(norm_text)) - 10)
                best_snippet = clean_raw[approx_start:approx_start + max(len(quote) + 40, 140)][:220]
            else:
                best_snippet = cand_norm[:220]
    return best_snippet, round(best_ratio, 3)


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


def index_records(rows, identifier, issues, paged=False, preserved_row_ids=None):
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
        if not paged and not (preserved_row_ids and isinstance(key, str) and key in preserved_row_ids):
            for path in page_fields(row):
                issue(issues, "error", "PAGE_FIELD_FORBIDDEN", "非分页语料不能使用非空页码",
                      dict(where, field=list(path)))
    return index


class UnitIndex(defaultdict):
    paged = False
    sources = None


def index_units(path):
    units = UnitIndex(list)
    units.sources = set()
    for row in read_jsonl_lenient(path):
        source, paragraph = row.get("source_id"), row.get("paragraph_id")
        loc = row.get("loc") or {}
        if paragraph is None and loc.get("type") == "jats_paragraph":
            paragraph = loc.get("value")
        if not (nonempty_text(source) and isinstance(row.get("text"), str)):
            continue
        units.sources.add(source)
        raw = row["text"]
        entry = (raw, normalize(raw), normalize_tight(raw))
        if nonempty_text(paragraph):
            units[source, paragraph].append(entry)
        if nonempty_text(row.get("unit_id")):
            units[source, "unit:" + row["unit_id"]].append(entry)
        if row.get("page") is not None:
            units.paged = True
    return units


def evidence_key(item):
    if not isinstance(item, dict):
        return ("raw", json.dumps(item, ensure_ascii=False, sort_keys=True, default=str))
    q = item.get("quote")
    q_norm = normalize(q) if isinstance(q, str) else str(q)
    return (
        item.get("source_id") if isinstance(item.get("source_id"), str) else str(item.get("source_id")),
        item.get("paragraph_id") if isinstance(item.get("paragraph_id"), str) else str(item.get("paragraph_id")),
        item.get("unit_id") if isinstance(item.get("unit_id"), str) else str(item.get("unit_id")),
        item.get("page") if isinstance(item.get("page"), (int, str, type(None))) else str(item.get("page")),
        q_norm,
    )


def merge_evidence_lists(old_ev, new_ev):
    out, seen = [], set()
    for item in list(old_ev or []) + list(new_ev or []):
        k = evidence_key(item)
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def quote_matches_candidates(quote, candidates):
    nq = normalize(quote)
    if not nq:
        return False
    tq = normalize_tight(quote)
    for _, norm_text, tight_text in candidates:
        if nq in norm_text or (len(tq) >= 8 and tq in tight_text):
            return True
    return False


def check_evidence(row, where, required, units, counts, issues, preserved_ev_keys=None):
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
                  "{}与证据的 source_id 不一致（实例只能引自己那篇）".format(what), location)
        if preserved_ev_keys is not None and evidence_key(item) in preserved_ev_keys and nonempty_text(quote):
            counts["quotes_matched"] += 1
            counts["base_preserved_evidence"] = counts.get("base_preserved_evidence", 0) + 1
            if nonempty_text(source):
                matched_sources.add(source)
            continue
        candidates = units.get((source, paragraph), ()) if (nonempty_text(source) and nonempty_text(paragraph)) else ()
        if not candidates:
            issue(issues, "error", "LOCATOR_NOT_FOUND", "未找到证据对应的来源和段落", location)
        elif not isinstance(quote, str) or not quote_matches_candidates(quote, candidates):
            snippet, sim = closest_match(quote if isinstance(quote, str) else "", candidates)
            loc_with_hint = dict(location)
            if snippet is not None:
                loc_with_hint["closest_snippet"] = snippet
                loc_with_hint["similarity"] = sim
                msg = "所指段落中未找到引文；最接近原文({:.2f})：{}".format(sim, snippet[:140])
            else:
                msg = "所指段落中未找到引文"
            issue(issues, "error", "QUOTE_NOT_FOUND", msg, loc_with_hint)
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
        if target is not None and not isinstance(target, str):
            issue(issues, "error", "BAD_ALIGNMENT", "对齐记录 into 必须是字符串或 null", {"alignment_index": position})
            continue
        where = {"node_id": target, "alignment_index": position}
        check_enums(record, {"decision": ("merge", "not_merge")}, where, issues)
        if record.get("decision") == "merge" and not nonempty_text(record.get("basis")):
            issue(issues, "error", "ALIGNMENT_NO_BASIS", "合并决定缺少依据", where)
        if "nodes" in record and not isinstance(record.get("nodes"), list):
            issue(issues, "error", "BAD_ALIGNMENT", "对齐记录 nodes 必须是数组", where)
            continue
        members = record.get("nodes") if isinstance(record.get("nodes"), list) else []
        identifiers = [item for item in members if nonempty_text(item)]
        if nonempty_text(target):
            identifiers.append(target)
        missing = [item for item in dict.fromkeys(identifiers) if item not in index]
        if missing:
            issue(issues, "error", "ALIGNMENT_UNKNOWN_NODE",
                  "对齐记录引用了不存在的节点：{}".format("、".join(missing)), where)
        sources = {index[item].get("source_id") for item in members if nonempty_text(item) and item in index
                   and index[item].get("scope") == "instance"}
        if (record.get("decision") == "merge" and len(sources) > 1 and nonempty_text(target) and target in index
                and index[target].get("scope") != "concept"):
            issue(issues, "error", "ALIGNMENT_INSTANCE_MERGE",
                  "不同论文的实例不能并成一个实例：into 必须是 concept 节点", where)
        pairs.update(frozenset(pair) for pair in combinations(dict.fromkeys(identifiers), 2))
    return pairs


def check_nodes(nodes, index, edge_index, alignment, units, counts, issues, preserved_ev_keys=None):
    supported_concepts = set()
    derived = []
    duplicates = defaultdict(list)
    for node in nodes:
        identifier, scope, source = (node.get(key) for key in ("node_id", "scope", "source_id"))
        where = {"node_id": identifier}
        node_type = node.get("type")
        if not nonempty_text(node_type):
            issue(issues, "error", "FIELD_MISSING", "缺少有效的 type", where)
        elif node_type not in TYPES:
            issue(issues, "warn", "CUSTOM_NODE_TYPE",
                  "type={} 不在默认推荐词表内，已保留".format(node_type), where)
        check_enums(node, {"scope": ("instance", "concept")}, where, issues)
        check_evidence(node, where, scope == "instance", units, counts, issues, preserved_ev_keys=preserved_ev_keys)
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
                    issue(issues, "error", "DUPLICATE_EDGE_ID", "原边占用了派生边 ID", dict(where, edge_id=derived_id))
                else:
                    derived.append({
                        "edge_id": derived_id, "head": identifier, "relation": "is_instance_of",
                        "tail": parent, "conditions": {}, "polarity": "positive", "source_id": source,
                        "evidence": node.get("evidence") or [], "derived": True,
                    })

        label = node.get("label")
        if not nonempty_text(label):
            issue(issues, "error", "FIELD_MISSING", "缺少有效的 label", where)
        if scope == "instance" and nonempty_text(identifier) and nonempty_text(source) and nonempty_text(label) and nonempty_text(node_type):
            prior = duplicates[source, label.casefold(), node_type]
            for other in prior:
                if identifier != other and frozenset((identifier, other)) not in alignment:
                    issue(issues, "warn", "POSSIBLE_DUPLICATE", "同来源、同类型、同名节点 {}".format(other), where)
                    break
            prior.append(identifier)

    for identifier, node in index.items():
        if node.get("scope") == "concept" and identifier not in supported_concepts and not node.get("evidence"):
            issue(issues, "warn", "CONCEPT_UNSUPPORTED", "concept 没有 instance 或证据", {"node_id": identifier})
    return derived


def check_edges(edges, index, units, counts, issues, preserved_ev_keys=None):
    for edge in edges:
        where = {"edge_id": edge.get("edge_id")}
        relation = edge.get("relation")
        if not nonempty_text(relation):
            issue(issues, "error", "FIELD_MISSING", "缺少有效的 relation", where)
        else:
            if relation not in RELATIONS:
                issue(issues, "warn", "CUSTOM_RELATION",
                      "relation={} 不在默认推荐词表内，已保留".format(relation), where)
            if len(relation.strip()) > 40 or len(relation.strip().replace("_", " ").split()) > 4:
                issue(issues, "warn", "OVERLONG_PREDICATE",
                      "谓词过长（建议改为简短规范 snake_case）：{}".format(relation[:60]), where)

        if edge.get("polarity") is None:
            edge["polarity"] = "positive"
        elif edge.get("polarity") not in ("positive", "negative"):
            issue(issues, "warn", "CUSTOM_POLARITY", "polarity={} 已保留".format(edge.get("polarity")), where)

        if edge.get("evidence_strength") is None:
            edge["evidence_strength"] = "direct"
        elif edge.get("evidence_strength") not in ("direct", "indirect", "reported_from_cited"):
            issue(issues, "warn", "CUSTOM_EVIDENCE_STRENGTH",
                  "evidence_strength={} 已保留".format(edge.get("evidence_strength")), where)

        conds = edge.get("conditions")
        if relation in COMPARISON_RELATIONS and not (isinstance(conds, dict) and conds):
            issue(issues, "warn", "COMPARISON_NO_CONDITIONS",
                  "比较/冲突边 {} 缺少非空对象型 conditions 限定条件".format(relation), where)

        matched_sources = check_evidence(edge, where, True, units, counts, issues, preserved_ev_keys=preserved_ev_keys)
        source = edge.get("source_id")
        if source is None and relation in CROSS_SOURCE_RELATIONS:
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
            if edge.get("head") == edge.get("tail"):
                issue(issues, "warn", "SELF_LOOP", "边指向节点自身（自环）", where)
            crosses = (head.get("scope") == tail.get("scope") == "instance" and
                       nonempty_text(head.get("source_id")) and nonempty_text(tail.get("source_id")) and
                       head["source_id"] != tail["source_id"])
            if crosses and relation not in CROSS_SOURCE_RELATIONS:
                counts["cross_source_edges"] += 1
                issue(issues, "warn", "CROSS_SOURCE_EDGE", "关系连接两个不同来源的 instance 节点", where)
            elif crosses and source is not None and len(matched_sources) < 2:
                counts["cross_source_edges"] += 1
                issue(issues, "warn", "CROSS_SOURCE_SINGLE_EVIDENCE",
                      "跨篇 {} 边只有 {} 一篇的证据".format(relation, source), where)


def merge_incremental(base, new_sources, new_nodes, new_edges, new_alignment, issues):
    if not isinstance(base, dict):
        raise ValueError("--base-graph 顶层必须是 JSON 对象")
    merged_sources, seen_src = [], set()
    for src in list(base.get("sources") or []) + list(new_sources or []):
        if isinstance(src, dict):
            sid = src.get("source_id")
            if sid and sid not in seen_src:
                seen_src.add(sid)
                merged_sources.append(src)
            elif not sid:
                merged_sources.append(src)

    base_nodes = [dict(n) for n in (base.get("nodes") or []) if isinstance(n, dict)]
    base_edges = [dict(e) for e in (base.get("edges") or []) if isinstance(e, dict) and not e.get("derived")]
    base_align = list(base.get("alignment") or [])

    preserved_ev_keys = set()
    preserved_row_ids = set()
    for row in base_nodes + base_edges:
        rid = row.get("node_id") or row.get("edge_id")
        if nonempty_text(rid):
            preserved_row_ids.add(rid)
        if isinstance(row.get("evidence"), list):
            for ev_item in row["evidence"]:
                preserved_ev_keys.add(evidence_key(ev_item))

    node_map, merged_nodes = {}, []
    for n in base_nodes:
        nid = n.get("node_id")
        if nonempty_text(nid) and nid not in node_map:
            node_map[nid] = n
            merged_nodes.append(n)

    added_nodes, updated_nodes = [], []
    for n in new_nodes:
        nid = n.get("node_id")
        if nonempty_text(nid) and nid in node_map:
            cur = node_map[nid]
            if cur.get("scope") != n.get("scope") or cur.get("source_id") != n.get("source_id"):
                issue(issues, "error", "INCREMENTAL_NODE_CONFLICT",
                      "增量更新节点 {} 与底图 scope/source_id 冲突".format(nid), {"node_id": nid})
                continue
            cur_aliases = cur.get("aliases") if isinstance(cur.get("aliases"), list) else []
            new_aliases = n.get("aliases") if isinstance(n.get("aliases"), list) else []
            cur["aliases"] = list(dict.fromkeys([str(x) for x in cur_aliases + new_aliases if x is not None]))
            attrs = dict(cur.get("attributes")) if isinstance(cur.get("attributes"), dict) else {}
            if isinstance(n.get("attributes"), dict):
                attrs.update(n["attributes"])
            cur["attributes"] = attrs
            cur["evidence"] = merge_evidence_lists(cur.get("evidence"), n.get("evidence"))
            if cur.get("instance_of") is None and n.get("instance_of") is not None:
                cur["instance_of"] = n.get("instance_of")
            updated_nodes.append(nid)
        else:
            if nonempty_text(nid):
                node_map[nid] = n
                added_nodes.append(nid)
            merged_nodes.append(n)

    edge_map, merged_edges = {}, []
    for e in base_edges:
        eid = e.get("edge_id")
        if nonempty_text(eid) and eid not in edge_map:
            edge_map[eid] = e
            merged_edges.append(e)

    added_edges, updated_edges = [], []
    for e in new_edges:
        eid = e.get("edge_id")
        if nonempty_text(eid) and eid in edge_map:
            cur = edge_map[eid]
            if (cur.get("head") != e.get("head") or cur.get("tail") != e.get("tail")
                    or cur.get("relation") != e.get("relation")
                    or cur.get("source_id") != e.get("source_id")
                    or (e.get("polarity") is not None and cur.get("polarity") not in (None, e.get("polarity")))):
                issue(issues, "error", "INCREMENTAL_EDGE_CONFLICT",
                      "增量更新边 {} 与底图 head/tail/relation/source_id/polarity 冲突".format(eid), {"edge_id": eid})
                continue
            conds = dict(cur.get("conditions")) if isinstance(cur.get("conditions"), dict) else {}
            if isinstance(e.get("conditions"), dict):
                conds.update(e["conditions"])
            cur["conditions"] = conds
            cur["evidence"] = merge_evidence_lists(cur.get("evidence"), e.get("evidence"))
            updated_edges.append(eid)
        else:
            if nonempty_text(eid):
                edge_map[eid] = e
                added_edges.append(eid)
            merged_edges.append(e)

    merged_align = list(base_align)
    seen_align = {
        (a.get("decision"), tuple(str(x) for x in (a.get("nodes") or [])) if isinstance(a.get("nodes"), list) else (), a.get("into"))
        for a in base_align if isinstance(a, dict)
    }
    added_align = 0
    for a in new_alignment:
        if not isinstance(a, dict):
            merged_align.append(a)
            continue
        key = (a.get("decision"), tuple(str(x) for x in (a.get("nodes") or [])) if isinstance(a.get("nodes"), list) else (), a.get("into"))
        if key not in seen_align:
            seen_align.add(key)
            merged_align.append(a)
            added_align += 1

    new_conflicts = [e.get("edge_id") for e in new_edges
                     if e.get("edge_id") in added_edges and (e.get("relation") == "contradicts" or e.get("polarity") == "negative")]
    summary_text = (
        "增量更新：保留底图 {} 节点 / {} 边；新增 {} 节点、更新 {} 节点；新增 {} 边、更新 {} 边；新增对齐 {} 条"
        .format(len(base_nodes), len(base_edges), len(added_nodes), len(updated_nodes),
                len(added_edges), len(updated_edges), added_align)
    )
    if new_conflicts:
        summary_text += "；新发现冲突/否定边：{}".format("、".join(new_conflicts))

    changes = {
        "base_nodes": len(base_nodes), "base_edges": len(base_edges),
        "added_nodes": added_nodes, "updated_nodes": updated_nodes,
        "added_edges": added_edges, "updated_edges": updated_edges,
        "added_alignments": added_align, "new_conflicts": new_conflicts,
        "change_records": [{
            "type": "incremental_update", "summary": summary_text,
            "added_nodes": added_nodes, "updated_nodes": updated_nodes,
            "added_edges": added_edges, "updated_edges": updated_edges,
            "added_alignments": added_align, "new_conflicts": new_conflicts,
        }],
    }
    return merged_sources, merged_nodes, merged_edges, merged_align, changes, preserved_ev_keys, preserved_row_ids


# ---------- export & visualization ----------

def evidence_summary(row):
    parts = []
    for item in (row.get("evidence") or [])[:3]:
        if not isinstance(item, dict):
            continue
        source = item.get("source_id") or ""
        paragraph = item.get("paragraph_id") or item.get("unit_id") or ""
        location = ":".join(str(value) for value in (source, paragraph) if value)
        quote = " ".join(str(item.get("quote") or "").split())
        if len(quote) > 100:
            quote = quote[:99] + "…"
        parts.append(" ".join(value for value in (location, quote) if value))
    return " | ".join(parts)


def field_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def csv_text(rows, fields):
    handle = StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=(*fields, "evidence_summary"), lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({**{key: field_text(row.get(key)) for key in fields},
                         "evidence_summary": evidence_summary(row)})
    return handle.getvalue()


def graphml_ids(rows, field, prefix):
    raw = {row[field] for row in rows}
    used = set()
    for index, row in enumerate(rows):
        value = row[field]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.:-]*", value) and value not in used:
            identifier = value
        else:
            identifier = "{}{}".format(prefix, index)
            while identifier in raw or identifier in used:
                identifier += "_"
        used.add(identifier)
        yield identifier


def graphml_text(nodes, edges):
    root = ET.Element("graphml", {"xmlns": GRAPHML_NS})
    fields = {
        "node": ("node_id", "label", "type", "scope", "source_id", "evidence"),
        "edge": ("edge_id", "relation", "source_id", "polarity", "evidence"),
    }
    for kind, attributes in fields.items():
        for name in attributes:
            ET.SubElement(root, "key", {"id": kind + "_" + name, "for": kind,
                                        "attr.name": name, "attr.type": "string"})

    def add_data(element, kind, row):
        for name in fields[kind]:
            value = evidence_summary(row) if name == "evidence" else field_text(row.get(name))
            ET.SubElement(element, "data", key=kind + "_" + name).text = XML_ILLEGAL.sub("\ufffd", value)

    graph = ET.SubElement(root, "graph", id="G", edgedefault="directed")
    ids = {}
    for row, identifier in zip(nodes, graphml_ids(nodes, "node_id", "node_")):
        ids[row["node_id"]] = identifier
        add_data(ET.SubElement(graph, "node", id=identifier), "node", row)
    for row, identifier in zip(edges, graphml_ids(edges, "edge_id", "edge_")):
        element = ET.SubElement(graph, "edge", id=identifier, source=ids[row["head"]], target=ids[row["tail"]])
        add_data(element, "edge", row)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def dot_value(value):
    value = XML_ILLEGAL.sub("\ufffd", field_text(value))
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\n") + '"'


def source_colors(nodes):
    sources = dict.fromkeys(node["source_id"] for node in nodes if isinstance(node.get("source_id"), str))
    colors = {source: COLORS[index % len(COLORS)] for index, source in enumerate(sources)}
    colors[None] = CONCEPT_COLOR
    return colors


def node_color(node, colors):
    if node.get("scope") == "concept":
        return CONCEPT_COLOR
    value = node.get("source_id")
    return colors[value] if isinstance(value, str) and value in colors else colors[None]


def edge_style(edge):
    relation = edge.get("relation")
    if relation == "contradicts":
        return "#dc2626", "dashed", 1.8
    if relation == "supports":
        return "#16a34a", "solid", 1.5
    if relation == "is_instance_of" or edge.get("derived"):
        return "#94a3b8", "dotted", 0.9
    if edge.get("polarity") == "negative":
        return "#d97706", "dashed", 1.4
    return "#475569", "solid", 1.1


def dot_text(nodes, edges, colors):
    lines = ['digraph knowledge_graph {', '  graph [overlap=false, rankdir=LR];',
             '  node [shape=box, style=filled];']
    for row in nodes:
        shape = "ellipse" if row.get("scope") == "concept" else "box"
        style = "filled,bold" if row.get("scope") == "concept" else "filled"
        lines.append("  {} [label={}, shape={}, style={}, fillcolor={}, tooltip={}];".format(
            dot_value(row["node_id"]), dot_value(row.get("label")), dot_value(shape), dot_value(style),
            dot_value(node_color(row, colors)), dot_value(evidence_summary(row))))
    for row in edges:
        color, style, _ = edge_style(row)
        lines.append("  {} -> {} [label={}, color={}, style={}, tooltip={}];".format(
            dot_value(row["head"]), dot_value(row["tail"]), dot_value(row.get("relation")),
            dot_value(color), dot_value(style), dot_value(evidence_summary(row))))
    return "\n".join([*lines, "}", ""])


def grouped_layout(nodes):
    size = min(2400, max(720, 220 + 28 * len(nodes)))
    cx, cy = size / 2, size / 2 + 24
    outer_r = max(140, size / 2 - 110)
    inner_r = max(60, outer_r * 0.36)
    concepts = [n for n in nodes if n.get("scope") == "concept"]
    instances = [n for n in nodes if n.get("scope") != "concept"]
    positions = {}
    if concepts:
        if len(concepts) == 1:
            positions[concepts[0]["node_id"]] = (cx, cy)
        else:
            for idx, node in enumerate(concepts):
                angle = math.tau * idx / len(concepts) - math.pi / 2
                positions[node["node_id"]] = (cx + inner_r * math.cos(angle), cy + inner_r * math.sin(angle))
    if instances:
        grouped = defaultdict(list)
        for n in instances:
            grouped[n.get("source_id") or "_unknown"].append(n)
        ordered = []
        for sid in grouped:
            ordered.extend(grouped[sid])
        total = len(ordered)
        for idx, node in enumerate(ordered):
            angle = math.tau * idx / total - math.pi / 2
            positions[node["node_id"]] = (cx + outer_r * math.cos(angle), cy + outer_r * math.sin(angle))
    for node in nodes:
        positions.setdefault(node["node_id"], (cx, cy))
    return size, positions


def edge_shapes(edges, positions):
    for edge in edges:
        start, end = positions[edge["head"]], positions[edge["tail"]]
        distance = math.hypot(end[0] - start[0], end[1] - start[1])
        label = edge.get("relation") or ""
        if distance == 0:
            x, y = start
            yield ((x - 8, y - 6), (x - 32, y - 46), (x + 32, y - 46), (x + 8, y - 6)), (x, y - 39), label, edge
            continue
        dx, dy = (end[0] - start[0]) / distance, (end[1] - start[1]) / distance
        padding = min(14, distance / 3)
        a = (start[0] + dx * padding, start[1] + dy * padding)
        b = (end[0] - dx * padding, end[1] - dy * padding)
        bend = min(17, distance / 6)
        control = ((a[0] + b[0]) / 2 - dy * bend, (a[1] + b[1]) / 2 + dx * bend)
        label_at = ((a[0] + b[0]) / 4 + control[0] / 2, (a[1] + b[1]) / 4 + control[1] / 2)
        yield (a, control, b), label_at, label, edge


def label_lines(node):
    label = " ".join(str(node.get("label") or node["node_id"]).split())
    return textwrap.wrap(label, width=24, max_lines=2, placeholder="…")


def legend_items(colors):
    items = [("Concept", CONCEPT_COLOR)]
    for sid, col in colors.items():
        if sid is not None:
            items.append((str(sid), col))
    return items[:6]


def pdf_bytes(nodes, edges, colors):
    size, positions = grouped_layout(nodes)
    content = ["0.35 0.44 0.52 RG 0.8 w"]

    def pdf_label(label):
        text = " ".join(str(label).split())
        try:
            return "F1", text.encode("cp1252").hex(), len(text) * 4.2
        except UnicodeEncodeError:
            return "F2", text.encode("utf-16-be", errors="replace").hex(), len(text) * 7

    def draw_label(x, y, label, color_rgb="0.12 0.20 0.28"):
        font, encoded, width = label
        content.append("BT /{} 7 Tf {} rg {:.2f} {:.2f} Td <{}> Tj ET".format(
            font, color_rgb, x - width / 2, size - y, encoded))

    lx = 24.0
    for name, hex_col in legend_items(colors):
        rgb = " ".join("{:.3f}".format(int(hex_col[i:i + 2], 16) / 255) for i in (1, 3, 5))
        content.append("{} rg 0.20 0.25 0.32 RG {:.1f} {:.1f} 10 10 re B".format(rgb, lx, size - 28))
        font, encoded, width = pdf_label(name)
        content.append("BT /{} 7 Tf 0.15 0.22 0.30 rg {:.1f} {:.1f} Td <{}> Tj ET".format(
            font, lx + 14, size - 26, encoded))
        lx += width + 26

    shapes = list(edge_shapes(edges, positions))
    for points, _, _, edge in shapes:
        hex_col, style, width = edge_style(edge)
        rgb = " ".join("{:.3f}".format(int(hex_col[i:i + 2], 16) / 255) for i in (1, 3, 5))
        dash = "[4 3] 0 d" if style == "dashed" else ("[1 3] 0 d" if style == "dotted" else "[] 0 d")
        content.append("{} RG {:.2f} w {}".format(rgb, width, dash))
        for index, (x, y) in enumerate(points):
            content.append("{:.2f} {:.2f} {}".format(x, size - y, "l" if index else "m"))
        content.append("S")
    content.append("[] 0 d 0.8 w 0.18 0.24 0.32 RG")
    for _, (x, y), label, edge in shapes:
        hex_col, _, _ = edge_style(edge)
        rgb = " ".join("{:.3f}".format(int(hex_col[i:i + 2], 16) / 255) for i in (1, 3, 5))
        draw_label(x, y - 3, pdf_label(label), color_rgb=rgb)

    for node in nodes:
        x, y = positions[node["node_id"]]
        labels = [pdf_label(line) for line in label_lines(node)]
        width = max((label[2] for label in labels), default=0) + 10
        height = len(labels) * 9 + 6
        color = node_color(node, colors)
        rgb = " ".join("{:.3f}".format(int(color[i:i + 2], 16) / 255) for i in (1, 3, 5))
        stroke_w = "1.4 w" if node.get("scope") == "concept" else "0.7 w"
        content.append("{} {} rg {:.2f} {:.2f} {:.2f} {} re B".format(
            stroke_w, rgb, x - width / 2, size - y - height / 2, width, height))
        for index, label in enumerate(labels):
            draw_label(x, y - height / 2 + 10 + index * 9, label)

    stream = ("\n".join(content) + "\n").encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {} {}] "
         "/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> /Contents 4 0 R >>".format(size, size)).encode("ascii"),
        "<< /Length {} >>\nstream\n".format(len(stream)).encode("ascii") + stream + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H /DescendantFonts [7 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /DW 1000 "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> "
        b"/FontDescriptor << /Type /FontDescriptor /FontName /STSong-Light /Flags 6 "
        b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >> >>",
    ]
    pdf = bytearray(b"%PDF-1.5\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend("{} 0 obj\n".format(number).encode("ascii") + obj + b"\nendobj\n")
    xref = len(pdf)
    count = len(objects) + 1
    pdf.extend("xref\n0 {}\n0000000000 65535 f \n".format(count).encode("ascii"))
    for offset in offsets:
        pdf.extend("{:010d} 00000 n \n".format(offset).encode("ascii"))
    pdf.extend("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{}\n%%EOF\n".format(count, xref).encode("ascii"))
    return bytes(pdf)


GLYPHS = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-_.:/()#", """
111101101101111 010110010010111 111001111100111 111001111001111 101101111001001 111100111001111
111100111101111 111001001001001 111101111101111 111101111001111 010101111101101 110101110101110
011100100100011 110101101101110 111100110100111 111100110100100 011100101101011 101101111101101
111010010010111 001001001101010 101101110101101 100100100100111 101111111101101 110101101101101
010101101101010 110101110100100 010101101110011 110101110101101 011100010001110 111010010010010
101101101101111 101101101101010 101101111111101 101101010101101 101101010010010 111001010100111
000000111000000 000000000000111 000000000000010 000010000010000 001001010100100 010100100100010
010001001001010 101111101111101""".split()))


class Raster:
    def __init__(self, width, height, background=(251, 252, 255)):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(background) * (width * height))

    def dot(self, x, y, color):
        x, y = int(round(x)), int(round(y))
        if 0 <= x < self.width and 0 <= y < self.height:
            offset = (y * self.width + x) * 3
            self.pixels[offset:offset + 3] = bytes(color)

    def line(self, start, end, color, width=1):
        steps = max(1, int(math.hypot(end[0] - start[0], end[1] - start[1])))
        for step in range(steps + 1):
            x = start[0] + (end[0] - start[0]) * step / steps
            y = start[1] + (end[1] - start[1]) * step / steps
            for offset in range(width):
                self.dot(x + offset, y, color)

    def disc(self, center, radius, fill, outline):
        cx, cy = center
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                distance = dx * dx + dy * dy
                if distance <= radius * radius:
                    self.dot(cx + dx, cy + dy, outline if distance > (radius - 1.5) ** 2 else fill)

    def text(self, center, text, color, scale=2):
        text = "".join(char for char in text.upper() if char in GLYPHS or char == " ")
        left = center[0] - len(text) * 4 * scale / 2
        for index, char in enumerate(text):
            bits = GLYPHS.get(char)
            if not bits:
                continue
            for position, bit in enumerate(bits):
                if bit == "1":
                    row, column = divmod(position, 3)
                    for sy in range(scale):
                        for sx in range(scale):
                            self.dot(left + (index * 4 + column) * scale + sx, center[1] + row * scale + sy, color)

    def png(self):
        stride = self.width * 3
        raw = b"".join(b"\x00" + bytes(self.pixels[row * stride:(row + 1) * stride]) for row in range(self.height))

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data +
                    struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def hex_rgb(color):
    return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))


def builtin_png(nodes, edges, colors, size, positions):
    scale = min(1.0, 1400 / size)
    canvas = Raster(int(size * scale), int(size * scale))
    point = lambda xy: (xy[0] * scale, xy[1] * scale)
    for points, _, _, edge in edge_shapes(edges, positions):
        hex_col, _, _ = edge_style(edge)
        edge_color = hex_rgb(hex_col)
        points = [point(xy) for xy in points]
        samples = []
        for step in range(41):
            t = step / 40
            if len(points) == 3:
                (ax, ay), (cx, cy), (bx, by) = points
                samples.append(((1 - t) ** 2 * ax + 2 * (1 - t) * t * cx + t * t * bx,
                                (1 - t) ** 2 * ay + 2 * (1 - t) * t * cy + t * t * by))
            else:
                (ax, ay), (c1x, c1y), (c2x, c2y), (bx, by) = points
                samples.append(((1 - t) ** 3 * ax + 3 * (1 - t) ** 2 * t * c1x + 3 * (1 - t) * t * t * c2x + t ** 3 * bx,
                                (1 - t) ** 3 * ay + 3 * (1 - t) ** 2 * t * c1y + 3 * (1 - t) * t * t * c2y + t ** 3 * by))
        for start, end in zip(samples, samples[1:]):
            canvas.line(start, end, edge_color)
        (px, py), (ex, ey) = samples[-4], samples[-1]
        angle = math.atan2(ey - py, ex - px)
        for turn in (2.6, -2.6):
            canvas.line((ex, ey), (ex + 8 * math.cos(angle + turn), ey + 8 * math.sin(angle + turn)), edge_color, 2)
    for _, label_at, label, _ in edge_shapes(edges, positions):
        x, y = point(label_at)
        canvas.text((x, y - 6), str(label)[:16].replace("_", " "), (90, 104, 120), 1)
    for node in nodes:
        x, y = point(positions[node["node_id"]])
        radius = 11 if node.get("scope") == "concept" else 9
        canvas.disc((int(x), int(y)), radius, hex_rgb(node_color(node, colors)), (30, 41, 59))
        canvas.text((x, y + 14), str(node["node_id"])[:12], (36, 53, 72))
        ascii_label = re.sub(r"[^A-Za-z0-9 ._:/()#-]", "", " ".join(str(node.get("label") or "").split()))[:18]
        if ascii_label.strip():
            canvas.text((x, y + 27), ascii_label.strip(), (90, 105, 120), 1)
    canvas.text((canvas.width / 2, 12), "LITERATURE KG PREVIEW - DETAILS IN GRAPH.JSON AND GRAPH.PDF", (53, 74, 96))
    return canvas.png()


def svg_text(nodes, edges, colors, size, positions):
    root = ET.Element("svg", xmlns=SVG_NS, width=str(size), height=str(size),
                      viewBox="0 0 {0} {0}".format(size))
    ET.SubElement(root, "rect", width="100%", height="100%", fill="#fbfcff")
    defs = ET.SubElement(root, "defs")
    for marker_id, col in (("arrow", "#475569"), ("arrow-red", "#dc2626"), ("arrow-green", "#16a34a"), ("arrow-muted", "#94a3b8")):
        marker = ET.SubElement(defs, "marker", id=marker_id, markerWidth="8", markerHeight="8", refX="7",
                               refY="4", orient="auto", viewBox="0 0 8 8")
        ET.SubElement(marker, "path", d="M0 0 L8 4 L0 8 Z", fill=col)

    def draw_text(x, y, label, color, font_size, anchor="middle"):
        element = ET.SubElement(root, "text", x="{:.2f}".format(x), y="{:.2f}".format(y), fill=color,
                                **{"text-anchor": anchor, "font-family": "sans-serif", "font-size": font_size})
        element.text = XML_ILLEGAL.sub("\ufffd", label)

    lx = 24
    for name, col in legend_items(colors):
        ET.SubElement(root, "rect", x=str(lx), y="14", width="12", height="12", rx="3", fill=col, stroke="#334155")
        draw_text(lx + 18, 24, name, "#1e293b", "11", anchor="start")
        lx += max(72, len(name) * 8 + 32)
    draw_text(size - 20, 24, "dashed=contradicts | green=supports | dotted=is_instance_of", "#64748b", "10", anchor="end")

    shapes = list(edge_shapes(edges, positions))
    for points, _, _, edge in shapes:
        col, style, width = edge_style(edge)
        marker_ref = {"#dc2626": "url(#arrow-red)", "#16a34a": "url(#arrow-green)", "#94a3b8": "url(#arrow-muted)"}.get(col, "url(#arrow)")
        attrs = {"stroke-width": str(width), "marker-end": marker_ref}
        if style == "dashed":
            attrs["stroke-dasharray"] = "6,4"
        elif style == "dotted":
            attrs["stroke-dasharray"] = "2,4"
        pairs = ["{:.2f},{:.2f}".format(x, y) for x, y in points]
        command = "M " + pairs[0] + (" Q " if len(points) == 3 else " C ") + " ".join(pairs[1:])
        ET.SubElement(root, "path", d=command, fill="none", stroke=col, **attrs)
    for _, (x, y), label, edge in shapes:
        col, _, _ = edge_style(edge)
        draw_text(x, y - 4, str(label), col, "10")
    for node in nodes:
        x, y = positions[node["node_id"]]
        is_concept = node.get("scope") == "concept"
        if is_concept:
            ET.SubElement(root, "circle", cx="{:.2f}".format(x), cy="{:.2f}".format(y), r="14",
                          fill="none", stroke="#334155", **{"stroke-dasharray": "3,2", "stroke-width": "1.2"})
        element = ET.SubElement(root, "circle", cx="{:.2f}".format(x), cy="{:.2f}".format(y), r="10",
                                fill=node_color(node, colors), stroke="#1e293b",
                                **{"stroke-width": "1.8" if is_concept else "1.1"})
        ET.SubElement(element, "title").text = XML_ILLEGAL.sub("\ufffd", str(node.get("label") or node["node_id"]))
        for line, label in enumerate(label_lines(node)):
            draw_text(x, y + 24 + 13 * line, label, "#243548", "11")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def matplotlib_preview(path, nodes, edges, colors, size, positions, config):
    original = os.environ.get("MPLCONFIGDIR")
    os.environ["MPLCONFIGDIR"] = str(config)
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.path import Path as PlotPath
        from matplotlib.patches import FancyArrowPatch, Patch
    except ImportError:
        return False
    finally:
        if original is None:
            os.environ.pop("MPLCONFIGDIR", None)
        else:
            os.environ["MPLCONFIGDIR"] = original

    figure = Figure(figsize=(size / 100, size / 100), dpi=100, facecolor="#fbfcff")
    FigureCanvasAgg(figure)
    axes = figure.add_axes((0, 0, 1, 1), xlim=(0, size), ylim=(size, 0))
    axes.set_axis_off()
    axes.set_aspect("equal")
    for points, (x, y), label, edge in edge_shapes(edges, positions):
        col, style, width = edge_style(edge)
        ls = "--" if style == "dashed" else (":" if style == "dotted" else "-")
        code = PlotPath.CURVE3 if len(points) == 3 else PlotPath.CURVE4
        path_shape = PlotPath(points, [PlotPath.MOVETO] + [code] * (len(points) - 1))
        axes.add_patch(FancyArrowPatch(path=path_shape, arrowstyle="-|>", mutation_scale=8,
                                       color=col, linewidth=width, linestyle=ls))
        axes.text(x, y - 4, str(label).replace("$", r"\$"), ha="center", va="bottom", fontsize=7, color=col)
    for node in nodes:
        x, y = positions[node["node_id"]]
        is_concept = node.get("scope") == "concept"
        axes.scatter(x, y, s=190 if is_concept else 140, color=node_color(node, colors),
                     edgecolors="#1e293b", linewidths=1.6 if is_concept else 1.0)
        label = "\n".join(label_lines(node)).replace("$", r"\$")
        axes.text(x, y + 16, label, ha="center", va="top", fontsize=8, color="#243548")
    handles = [Patch(facecolor=col, edgecolor="#1e293b", label=name) for name, col in legend_items(colors)]
    if handles:
        axes.legend(handles=handles, loc="upper left", frameon=True, fontsize=8)
    figure.savefig(str(path), format="png")
    return True


def command_succeeds(executable, args):
    path = shutil.which(executable)
    if not path:
        return False
    try:
        result = subprocess.run([path, *map(str, args)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def valid_png(path):
    try:
        with Path(path).open("rb") as handle:
            return handle.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def render_preview(directory, nodes, edges, colors):
    size, positions = grouped_layout(nodes)
    png = directory / "graph.png"
    svg = directory / "graph.svg"
    with tempfile.TemporaryDirectory(dir=str(directory), prefix=".graph-preview-") as folder:
        tmp = Path(folder).resolve()
        staging = tmp / "graph.png"
        write_atomic(svg, svg_text(nodes, edges, colors, size, positions))
        try:
            painted = matplotlib_preview(staging, nodes, edges, colors, size, positions, tmp / "mpl")
        except Exception:
            painted = False
        if painted and valid_png(staging):
            os.replace(str(staging), str(png))
            return [svg, png]
        if command_succeeds("dot", ("-Tpng", directory / "graph.dot", "-o", staging)) and valid_png(staging):
            os.replace(str(staging), str(png))
            return [svg, png]
        if command_succeeds("rsvg-convert", ("-o", staging, svg)) and valid_png(staging):
            os.replace(str(staging), str(png))
            return [svg, png]
        try:
            write_atomic(staging, builtin_png(nodes, edges, colors, size, positions))
        except Exception:
            pass
        if valid_png(staging):
            os.replace(str(staging), str(png))
            return [svg, png]
    return [svg]


def export_graph(graph, directory):
    nodes_map = {}
    for node in graph["nodes"]:
        identifier = node.get("node_id")
        if isinstance(identifier, str) and identifier.strip():
            nodes_map.setdefault(identifier, node)
    edges = [edge for edge in graph["edges"] if all(isinstance(edge.get(key), str)
             for key in ("head", "tail", "edge_id")) and edge["head"] in nodes_map and edge["tail"] in nodes_map]
    nodes = list(nodes_map.values())
    colors = source_colors(nodes)
    files = {
        "graph.graphml": graphml_text(nodes, edges),
        "nodes.csv": csv_text(nodes, NODE_FIELDS),
        "edges.csv": csv_text(edges, EDGE_FIELDS),
        "graph.dot": dot_text(nodes, edges, colors),
        "graph.pdf": pdf_bytes(nodes, edges, colors),
    }
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        write_atomic(directory / name, content)
    preview = render_preview(directory, nodes, edges, colors)
    return [*(directory / name for name in files), *preview]


def frequencies(rows, key):
    return dict(Counter(row[key] for row in rows if nonempty_text(row.get(key))))


def report_check(name, path, counts, issues):
    ok = not any(item["severity"] == "error" for item in issues)
    if path is not None:
        write_json(path, {"script": name, "ok": ok, "counts": counts, "issues": issues})
    print("{} [{}] {}".format(name, "OK" if ok else "ERROR",
                             " ".join("{}={}".format(key, value) for key, value in counts.items())))
    if path is not None:
        print("报告 {}".format(path))
    order = {"error": 0, "warn": 1, "info": 2}
    for item in sorted(issues, key=lambda item: order.get(item["severity"], 3))[:10]:
        if item["severity"] in ("error", "warn"):
            print("{} [{}] {}".format(item["code"], item["severity"], " ".join(item["message"].split())[:260]))
    return ok


def build(args):
    units = index_units(args.units)
    issues = []
    nodes = read_jsonl_lenient(args.nodes, issues)
    edges = read_jsonl_lenient(args.edges, issues)
    raw_sources = json.loads(strip_code_fences(read_text(args.sources)))
    if isinstance(raw_sources, dict) and isinstance(raw_sources.get("sources"), list):
        sources = raw_sources["sources"]
    elif isinstance(raw_sources, list):
        sources = raw_sources
    else:
        raise ValueError("sources.json 必须是数组或含 sources 列表的对象")
    if args.alignment and args.alignment.exists():
        alignment = json.loads(strip_code_fences(read_text(args.alignment)) or "[]")
    else:
        alignment = []

    incremental_changes = None
    preserved_ev_keys = None
    preserved_row_ids = None
    if args.base_graph is not None:
        if not args.base_graph.is_file():
            raise ValueError("--base-graph 文件不存在：{}".format(args.base_graph))
        base = json.loads(read_text(args.base_graph))
        sources, nodes, edges, alignment, incremental_changes, preserved_ev_keys, preserved_row_ids = merge_incremental(
            base, sources, nodes, edges, alignment, issues
        )
        incremental_changes["base_graph"] = str(args.base_graph)

    counts = {"nodes": len(nodes), "edges": len(edges), "evidence": 0,
              "quotes_matched": 0, "quotes_unmatched": 0, "cross_source_edges": 0}
    index = index_records(nodes, "node_id", issues, units.paged, preserved_row_ids=preserved_row_ids)
    edge_index = index_records(edges, "edge_id", issues, units.paged, preserved_row_ids=preserved_row_ids)
    pairs = alignment_pairs(alignment, index, issues)
    derived = check_nodes(nodes, index, edge_index, pairs, units, counts, issues, preserved_ev_keys=preserved_ev_keys)
    check_edges(edges, index, units, counts, issues, preserved_ev_keys=preserved_ev_keys)
    edges.extend(derived)
    stats = {"nodes": len(nodes), "edges": len(edges), "by_type": frequencies(nodes, "type"),
             "by_relation": frequencies(edges, "relation"), "by_source": frequencies(nodes, "source_id")}
    graph_obj = {"sources": sources, "nodes": nodes, "edges": edges,
                 "alignment": alignment, "stats": stats}
    if incremental_changes is not None:
        graph_obj["incremental_changes"] = incremental_changes
        counts["added_nodes"] = len(incremental_changes["added_nodes"])
        counts["added_edges"] = len(incremental_changes["added_edges"])
    ok = report_check("kg_build", args.report, counts, issues)
    if not ok:
        print("kg_build: 存在构建错误，未覆盖 {}".format(args.out), file=sys.stderr)
        return 1
    write_json(args.out, graph_obj)
    print("图谱 {}".format(args.out))
    if args.export_dir is not None:
        exported = export_graph(graph_obj, args.export_dir)
        print("导出 {} 个文件至 {}".format(len(exported), args.export_dir))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("--nodes", "--edges", "--units", "--sources", "--out"):
        parser.add_argument(key, type=Path, required=True)
    parser.add_argument("--alignment", type=Path)
    parser.add_argument("--base-graph", type=Path, help="已有底图 JSON，启用增量更新模式")
    parser.add_argument("--export-dir", type=Path, default=None, help="同时导出 GraphML/CSV/DOT 与 SVG/PDF/PNG 预览到该目录")
    parser.add_argument("--report", type=Path, default=None, help="校验报告 JSON 路径（默认写到 $CASE_WORK_DIR/checks/kg_build.json 或 --nodes 同级 checks/）")
    args = parser.parse_args()
    if args.report is None:
        work_env = os.getenv("CASE_WORK_DIR")
        base_dir = Path(work_env) if work_env else args.nodes.resolve().parent
        args.report = base_dir / "checks" / "kg_build.json"
    if args.out.name == "result.json" or args.report.name == "result.json":
        parser.error("--out 与 --report 均不得指向 result.json（result.json 由模型按 output_contract 自主写入）")
    if args.out.resolve() == args.report.resolve():
        parser.error("--out 和 --report 路径必须不同")
    try:
        return build(args)
    except Exception as exc:
        print("kg_build: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
