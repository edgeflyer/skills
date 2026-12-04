#!/usr/bin/env python3
"""Deterministic, offline-replayable query engine over a knowledge graph.

Supports 6 operations: match, neighbors, path, shared_concepts, conflicts, compare.
Usage:
  python3 kg_query.py --graph graph.json --queries queries.json --out queries_results.json \
      [--write-runner run_queries.sh] [--expect expected_results.json]
"""

import argparse
from collections import Counter, defaultdict, deque
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile


OPERATIONS = ("match", "neighbors", "path", "shared_concepts", "conflicts", "compare")
FILTERS = ("node_id", "label_contains", "type", "scope", "source_id")
SPEC_KEYS = {
    "match": ("head", "relation", "relations", "tail"),
    "neighbors": ("node", "depth", "relation", "relations"),
    "path": ("from", "to", "max_hops", "relation", "relations"),
    "shared_concepts": ("sources",),
    "conflicts": ("relation", "relations", "cross_source_only", "include_negative"),
    "compare": ("concept", "nodes", "relation", "relations", "group_by_source"),
}
MISSING = object()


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
    with tempfile.NamedTemporaryFile(dir=str(path.parent), mode="w", encoding="utf-8",
                                     newline="\n", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, str(path))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def matches(node, spec):
    for key, value in spec.items():
        if key == "label_contains":
            if not isinstance(value, str):
                raise ValueError("label_contains 必须是字符串")
            raw_aliases = node.get("aliases")
            if isinstance(raw_aliases, list):
                alias_list = raw_aliases
            elif isinstance(raw_aliases, str):
                alias_list = [raw_aliases]
            else:
                alias_list = []
            labels = [node.get("label")] + alias_list
            if not any(isinstance(label, str) and value.casefold() in label.casefold() for label in labels):
                return False
        elif node.get(key) != value:
            return False
    return True


def matching_nodes(nodes, spec):
    if not isinstance(spec, dict) or set(spec).difference(FILTERS):
        raise ValueError("无效的节点过滤器：{}".format(spec))
    return [key for key, node in nodes.items() if matches(node, spec)]


def spec_relations(spec):
    if spec.get("relation") is not None and spec.get("relations") is not None:
        raise ValueError("relation 和 relations 只能写一个")
    return parse_relations(spec.get("relations", spec.get("relation")))


def parse_relations(value):
    if value is None:
        return None
    if isinstance(value, str):
        return {value}
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    raise ValueError("关系过滤器必须是字符串或字符串数组")


def nonnegative_depth(value, key):
    if type(value) is not int or value < 0:
        raise ValueError("{} 必须是非负整数".format(key))
    return value


def dotted_value(value, path):
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isascii() and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def matches_edge(edge, filters):
    for path, expected in filters.items():
        actual = dotted_value(edge, path)
        if actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
            return False
    return True


def group_results(results, path):
    groups = {}
    for item in results:
        value = dotted_value(item, path)
        if value is MISSING and "edge" in item:
            value = dotted_value(item["edge"], path)
        if value is MISSING:
            key = "(缺失)"
        elif isinstance(value, str):
            key = value
        else:
            key = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        groups.setdefault(key, []).append(item)
    return groups


def add_evidence(target, rows, identifier):
    for row in rows:
        for entry in row.get("evidence") or []:
            if not isinstance(entry, dict):
                continue
            fields = {key: entry.get(key) for key in ("source_id", "paragraph_id", "quote")}
            if not (isinstance(fields["paragraph_id"], str) and fields["paragraph_id"].strip()):
                if isinstance(entry.get("unit_id"), str) and entry["unit_id"].strip():
                    fields = {"source_id": fields["source_id"], "unit_id": entry["unit_id"],
                              "page": entry.get("page"), "quote": fields["quote"]}
            if not all(isinstance(fields.get(key), str) and fields[key].strip()
                       for key in ("source_id", "quote")) or not (fields.get("paragraph_id") or fields.get("unit_id")):
                continue
            marker = (identifier, row[identifier], *fields.values())
            target.setdefault(marker, {identifier: row[identifier], **fields})


def summarize_subgraph(operation, results, nodes):
    nids, eids, lines = [], [], []

    def add_n(x):
        if x and x not in nids:
            nids.append(x)

    def add_e(x):
        if x and x not in eids:
            eids.append(x)

    def label_of(nid):
        n = nodes.get(nid) or {}
        return "{}({})".format(n.get("label") or nid, nid)

    for item in results:
        if operation in ("match", "conflicts"):
            e = item["edge"]
            add_e(e.get("edge_id"))
            add_n(e.get("head"))
            add_n(e.get("tail"))
            raw_conds = e.get("conditions")
            cond = "；".join("{}={}".format(k, v) for k, v in (raw_conds.items() if isinstance(raw_conds, dict) else ()))
            lines.append("{} —{}{}→ {} [{}]".format(
                label_of(e.get("head")), e.get("relation"),
                "(否定)" if e.get("polarity") == "negative" else "",
                label_of(e.get("tail")),
                "{}{}".format(e.get("edge_id"), "；" + cond if cond else ""),
            ))
        elif operation == "shared_concepts":
            c = item["concept"]
            add_n(c.get("node_id"))
            parts = []
            for src, ids in (item.get("instances") or {}).items():
                for x in ids:
                    add_n(x)
                parts.append("{}→{}".format(src, "、".join(label_of(x) for x in ids)))
            lines.append("概念 {}：{}".format(label_of(c.get("node_id")), "；".join(parts)))
        elif operation == "path":
            for n in item.get("nodes") or []:
                add_n(n.get("node_id"))
            steps = []
            for e in item.get("edges") or []:
                add_e(e.get("edge_id"))
                arrow = "—{}→".format(e.get("relation")) if e.get("direction") != "backward" else "←{}—".format(e.get("relation"))
                steps.append("{} {}".format(label_of(e.get("from")), arrow))
            if item.get("nodes"):
                steps.append(label_of(item["nodes"][-1].get("node_id")))
            lines.append("{} 跳：{}".format(item.get("hops", 0), " ".join(steps)))
        elif operation == "neighbors":
            for n in item.get("nodes") or []:
                add_n(n.get("node_id"))
            rels = Counter(e.get("relation") for e in item.get("edges") or [])
            for e in item.get("edges") or []:
                add_e(e.get("edge_id"))
            lines.append("{} 节点 / {} 边；关系 {}".format(
                len(item.get("nodes") or []), len(item.get("edges") or []),
                "、".join("{}×{}".format(k, v) for k, v in rels.most_common()),
            ))
        elif operation == "compare":
            entries = item.get("entries") or ([item] if "node" in item else [])
            for entry in entries:
                n = entry.get("node") or {}
                add_n(n.get("node_id"))
                for rel_row in entry.get("relations") or []:
                    add_e(rel_row.get("edge_id"))
                attrs = json.dumps(n.get("attributes") or {}, ensure_ascii=False)
                lines.append("[{}] {} attrs={} ({} 条相关边)".format(
                    n.get("source_id"), label_of(n.get("node_id")), attrs, len(entry.get("relations") or []),
                ))
    return {"node_ids": nids, "edge_ids": eids, "summary_lines": lines}


class KnowledgeGraph:
    def __init__(self, graph):
        if not isinstance(graph, dict):
            raise ValueError("graph.json 顶层必须是 JSON 对象")
        raw_nodes = graph.get("nodes")
        raw_edges = graph.get("edges")
        if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
            raise ValueError("graph.json 必须包含 nodes 与 edges 数组")
        self.nodes = {}
        for node in raw_nodes:
            if not isinstance(node, dict):
                continue
            identifier = node.get("node_id")
            if isinstance(identifier, str) and identifier.strip():
                self.nodes.setdefault(identifier, node)

        self.edges = []
        self.adjacency = defaultdict(list)
        for edge in raw_edges:
            if not isinstance(edge, dict):
                continue
            edge_id, head, tail = (edge.get(key) for key in ("edge_id", "head", "tail"))
            if not all(isinstance(key, str) for key in (edge_id, head, tail)):
                continue
            if head not in self.nodes or tail not in self.nodes:
                continue
            index = len(self.edges)
            self.edges.append(edge)
            self.adjacency[head].append((tail, index))
            if head != tail:
                self.adjacency[tail].append((head, index))

        self.instances = defaultdict(lambda: defaultdict(list))
        for key, node in self.nodes.items():
            concept = node.get("instance_of")
            source = node.get("source_id")
            if node.get("scope") == "instance" and isinstance(concept, str) and isinstance(source, str):
                self.instances[concept][source].append(key)

    def match(self, spec, edge_where):
        heads = set(matching_nodes(self.nodes, spec.get("head", {})))
        tails = set(matching_nodes(self.nodes, spec.get("tail", {})))
        relations = spec_relations(spec)
        if not heads:
            return [], "没有节点匹配 head 过滤条件"
        if not tails:
            return [], "没有节点匹配 tail 过滤条件"
        outgoing = [edge for edge in self.edges if edge["head"] in heads]
        if not outgoing:
            return [], "有 head 节点，但这些节点没有出边"
        related = [edge for edge in outgoing if relations is None or edge.get("relation") in relations]
        if not related:
            return [], "有 head 节点但没有 relation={} 的边".format(spec.get("relations", spec.get("relation")))
        results = [
            {"edge": edge, "head": self.nodes[edge["head"]], "tail": self.nodes[edge["tail"]]}
            for edge in related if edge["tail"] in tails
        ]
        if not results:
            return [], "有符合关系的出边，但终点均不匹配 tail 过滤条件"
        results = [item for item in results if matches_edge(item["edge"], edge_where)]
        return results, None if results else "候选边均不匹配 edge_where 过滤条件"

    def neighbors(self, spec, edge_where):
        starts = matching_nodes(self.nodes, spec.get("node", {}))
        depth = nonnegative_depth(spec.get("depth", 1), "depth")
        relations = spec_relations(spec)
        if not starts:
            return [], "没有节点匹配 node 过滤条件"
        reached = set(starts)
        links = set()
        filtered = False
        queue = deque((key, 0) for key in starts)
        while queue:
            key, distance = queue.popleft()
            if distance == depth:
                continue
            for neighbor, index in self.adjacency[key]:
                edge = self.edges[index]
                if relations is not None and edge.get("relation") not in relations:
                    continue
                if not matches_edge(edge, edge_where):
                    filtered = True
                    continue
                links.add(index)
                if neighbor not in reached:
                    reached.add(neighbor)
                    queue.append((neighbor, distance + 1))
        nodes = [node for key, node in self.nodes.items() if key in reached]
        edges = [self.edges[index] for index in sorted(links)]
        if filtered and not edges:
            return [], "邻接边均不匹配 edge_where 过滤条件"
        return [{"nodes": nodes, "edges": edges}], None

    def path(self, spec, edge_where):
        starts = matching_nodes(self.nodes, spec.get("from", {}))
        goals = set(matching_nodes(self.nodes, spec.get("to", {})))
        limit = nonnegative_depth(spec.get("max_hops", 3), "max_hops")
        relations = spec_relations(spec)
        if not starts:
            return [], "没有节点匹配 from 过滤条件"
        if not goals:
            return [], "没有节点匹配 to 过滤条件"
        prior = dict.fromkeys(starts)
        queue = deque((key, 0) for key in starts)
        while queue:
            key, distance = queue.popleft()
            if key in goals:
                return [self.trace_path(key, prior)], None
            if distance == limit:
                continue
            for neighbor, index in self.adjacency[key]:
                edge = self.edges[index]
                if relations is not None and edge.get("relation") not in relations:
                    continue
                if neighbor not in prior and matches_edge(edge, edge_where):
                    prior[neighbor] = (key, index)
                    queue.append((neighbor, distance + 1))
        reason = "from 与 to 匹配的节点之间在 {} 跳内没有路径".format(limit)
        filters = [text for text, used in (("relations", relations is not None), ("edge_where", edge_where)) if used]
        return [], reason + ("（应用 {} 后）".format(" 和 ".join(filters)) if filters else "")

    def trace_path(self, destination, prior):
        current = destination
        nodes = [self.nodes[current]]
        edges = []
        while prior[current] is not None:
            previous, index = prior[current]
            edge = self.edges[index]
            direction = "forward" if edge["head"] == previous else "backward"
            edges.append({**edge, "direction": direction, "from": previous, "to": current})
            current = previous
            nodes.append(self.nodes[current])
        return {"nodes": nodes[::-1], "edges": edges[::-1], "hops": len(edges)}

    def shared_concepts(self, spec, edge_where):
        sources = spec.get("sources")
        if not isinstance(sources, list) or not all(isinstance(source, str) and source for source in sources):
            raise ValueError("sources 必须是来源 ID 数组")
        if not sources:
            return [], "未指定需要比较的来源"
        instances_by_concept = self.instances
        if edge_where:
            links = {(edge["head"], edge["tail"]) for edge in self.edges
                     if edge.get("relation") == "is_instance_of" and matches_edge(edge, edge_where)}
            instances_by_concept = {
                key: {source: [node for node in nodes if (node, key) in links]
                      for source, nodes in instances.items()}
                for key, instances in self.instances.items()
            }
        results = []
        for key, instances in instances_by_concept.items():
            concept = self.nodes.get(key)
            if concept and concept.get("scope") == "concept" and all(instances.get(source) for source in sources):
                results.append({"concept": concept, "instances": {source: instances[source] for source in sources}})
        reason = "没有概念在每个指定来源中都有 instance"
        return results, None if results else reason + ("（应用 edge_where 后）" if edge_where else "")

    def conflicts(self, spec, edge_where):
        relations = spec_relations(spec)
        if relations is None:
            relations = {"contradicts"}
        cross_only = spec.get("cross_source_only", False)
        if not isinstance(cross_only, bool):
            raise ValueError("cross_source_only 必须是布尔值")
        include_negative = spec.get("include_negative", False)
        if not isinstance(include_negative, bool):
            raise ValueError("include_negative 必须是布尔值")
        candidates = []
        for edge in self.edges:
            if edge.get("derived"):
                continue
            hit_rel = edge.get("relation") in relations
            hit_neg = include_negative and edge.get("polarity") == "negative"
            if not (hit_rel or hit_neg):
                continue
            head, tail = self.nodes[edge["head"]], self.nodes[edge["tail"]]
            if cross_only:
                is_cross = (
                    edge.get("source_id") is None
                    or (head.get("source_id") and tail.get("source_id") and head["source_id"] != tail["source_id"])
                )
                if not is_cross:
                    continue
            if matches_edge(edge, edge_where):
                candidates.append({"edge": edge, "head": head, "tail": tail})
        if not candidates:
            return [], "图中没有符合条件的冲突或否定关系边"
        return candidates, None

    def compare(self, spec, edge_where):
        concept_spec = spec.get("concept")
        nodes_spec = spec.get("nodes")
        if concept_spec is None and nodes_spec is None:
            raise ValueError("compare 查询需要指定 concept 或 nodes 过滤器")
        relations = spec_relations(spec)
        group_by_source = spec.get("group_by_source", True)
        if not isinstance(group_by_source, bool):
            raise ValueError("group_by_source 必须是布尔值")

        target_ids = []
        if concept_spec is not None:
            cids = matching_nodes(self.nodes, concept_spec)
            for cid in cids:
                for src, inst_ids in self.instances.get(cid, {}).items():
                    for nid in inst_ids:
                        if nid not in target_ids:
                            target_ids.append(nid)
        if nodes_spec is not None:
            for nid in matching_nodes(self.nodes, nodes_spec):
                if nid not in target_ids:
                    target_ids.append(nid)
        if not target_ids:
            return [], "没有匹配对比目标的节点"

        entries = []
        for nid in target_ids:
            node = self.nodes[nid]
            rel_rows = []
            node_edges = []
            seen_e = set()
            for neighbor, idx in self.adjacency[nid]:
                edge = self.edges[idx]
                eid = edge.get("edge_id")
                if idx in seen_e:
                    continue
                if edge.get("derived") and (relations is None or "is_instance_of" not in relations):
                    continue
                if relations is not None and edge.get("relation") not in relations:
                    continue
                if not matches_edge(edge, edge_where):
                    continue
                seen_e.add(idx)
                node_edges.append(edge)
                direction = "outgoing" if edge["head"] == nid else "incoming"
                other = self.nodes[neighbor]
                rel_rows.append({
                    "edge_id": eid,
                    "direction": direction,
                    "relation": edge.get("relation"),
                    "polarity": edge.get("polarity"),
                    "conditions": edge.get("conditions") if isinstance(edge.get("conditions"), dict) else {},
                    "counterpart": {"node_id": other.get("node_id"), "label": other.get("label"), "type": other.get("type")},
                    "evidence": edge.get("evidence") or [],
                })
            entries.append({"node": node, "relations": rel_rows, "_node_edges": node_edges})

        if group_by_source:
            by_src = {}
            for entry in entries:
                raw_sid = entry["node"].get("source_id")
                is_concept = entry["node"].get("scope") == "concept" and raw_sid is None
                gkey = (True, None) if is_concept else (False, raw_sid if isinstance(raw_sid, str) else json.dumps(raw_sid, ensure_ascii=False, sort_keys=True))
                by_src.setdefault(gkey, []).append(entry)
            grouped = []
            for (is_concept, sid_label), grp in by_src.items():
                grp_edges = []
                seen_ge = set()
                clean_grp = []
                for e_row in grp:
                    for ed in e_row["_node_edges"]:
                        ekey = (ed.get("edge_id"), ed.get("head"), ed.get("tail"), ed.get("relation"))
                        if ekey not in seen_ge:
                            seen_ge.add(ekey)
                            grp_edges.append(ed)
                    clean_grp.append({"node": e_row["node"], "relations": e_row["relations"]})
                grouped.append({
                    "source_id": None if is_concept else sid_label,
                    "is_concept_group": is_concept,
                    "entries": clean_grp,
                    "_edges": grp_edges,
                })
            return grouped, None

        all_edges = []
        seen_ae = set()
        clean_entries = []
        for e_row in entries:
            for ed in e_row["_node_edges"]:
                if ed.get("edge_id") not in seen_ae:
                    seen_ae.add(ed.get("edge_id"))
                    all_edges.append(ed)
            clean_entries.append({"node": e_row["node"], "relations": e_row["relations"]})
        return [{"source_id": None, "entries": clean_entries, "_edges": all_edges}], None

    def query(self, row):
        keys = [operation for operation in OPERATIONS if operation in row]
        if len(keys) != 1 or not isinstance(row[keys[0]], dict):
            raise ValueError("每项查询需要恰好一个查询对象（{}）".format("/".join(OPERATIONS)))
        operation = keys[0]
        spec = row[operation]
        unknown = sorted(set(spec).difference(SPEC_KEYS[operation]))
        if unknown:
            raise ValueError("{} 查询不认识的键：{}（可用：{}）".format(
                operation, "、".join(unknown), "、".join(SPEC_KEYS[operation])))
        edge_where = row.get("edge_where", {})
        group_by = row.get("group_by")
        if not isinstance(edge_where, dict) or not all(all(path.split(".")) for path in edge_where):
            raise ValueError("edge_where 必须是从点号路径到期望值的对象")
        if "group_by" in row and (not isinstance(group_by, str) or not all(group_by.split("."))):
            raise ValueError("group_by 必须是点号路径")
        results, reason = getattr(self, operation)(spec, edge_where)

        evidence = {}
        clean_results = []
        for item in results:
            if operation in ("match", "conflicts"):
                nodes = (item["head"], item["tail"])
                edges = (item["edge"],)
                clean_results.append(item)
            elif operation == "shared_concepts":
                nodes = [item["concept"]]
                nodes.extend(self.nodes[key] for keys_list in item["instances"].values() for key in keys_list)
                edges = []
                clean_results.append(item)
            elif operation == "compare":
                nodes = [entry["node"] for entry in item["entries"]]
                edges = item.get("_edges", [])
                clean_results.append({"source_id": item["source_id"], "entries": item["entries"]})
            else:
                nodes, edges = item["nodes"], item["edges"]
                clean_results.append(item)
            add_evidence(evidence, edges, "edge_id")
            add_evidence(evidence, nodes, "node_id")

        response = {
            "query_id": row.get("query_id"),
            "question": row.get("question"),
            "spec": {operation: spec},
            "n_results": len(clean_results),
            "results": clean_results,
            "subgraph_summary": summarize_subgraph(operation, clean_results, self.nodes),
            "evidence": list(evidence.values()),
            "empty_reason": reason,
        }
        if isinstance(row.get("answer"), str) and row["answer"].strip():
            response["answer"] = row["answer"].strip()
        if "edge_where" in row:
            response["spec"]["edge_where"] = edge_where
        if group_by is not None:
            response["spec"]["group_by"] = group_by
            response["groups"] = group_results(clean_results, group_by)
        return response


RUNNER = """#!/bin/sh
# 离线重放图谱查询（只需 Python 3 标准库）：在本目录运行 sh {runner}
cd "$(dirname "$0")" || exit 1
SCRIPT="./kg_query.py"
[ -f "$SCRIPT" ] || SCRIPT="/skills/weekly-skill/scripts/kg_query.py"
OUT_TMP="${{TMPDIR:-/tmp}}/kg_query.rerun.$$.json"
trap 'rm -f "$OUT_TMP"' EXIT
python3 "$SCRIPT" --graph {graph_q} --queries {queries_q} --out "$OUT_TMP" --expect {results_q}
"""


def _strict_json_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a.keys()) == set(b.keys()) and all(_strict_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_strict_json_equal(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def compare_results(results, expected_path):
    expected = json.loads(read_text(expected_path))
    current = json.loads(json.dumps(results, ensure_ascii=False))
    if not isinstance(expected, list):
        return ["(文件不是查询结果数组)"]
    differ = []
    if len(current) != len(expected):
        for index in range(min(len(current), len(expected)), max(len(current), len(expected))):
            row = current[index] if index < len(current) else expected[index]
            label = row.get("query_id") if isinstance(row, dict) else None
            differ.append(str(label if label is not None else "#{}".format(index + 1)))
    for index in range(min(len(current), len(expected))):
        mine, theirs = current[index], expected[index]
        if not _strict_json_equal(mine, theirs):
            row = mine if isinstance(mine, dict) else theirs
            label = row.get("query_id") if isinstance(row, dict) else None
            differ.append(str(label if label is not None else "#{}".format(index + 1)))
    return differ


def run_queries(graph, queries):
    results, failed, seen, duplicates = [], [], set(), []
    for position, row in enumerate(queries, 1):
        identifier = row.get("query_id") if isinstance(row, dict) else None
        if identifier is None:
            identifier = "#{}".format(position)
        key = json.dumps(identifier, ensure_ascii=False, sort_keys=True)
        if key in seen:
            duplicates.append(str(identifier))
        seen.add(key)
        try:
            if not isinstance(row, dict):
                raise ValueError("查询需要 JSON 对象")
            results.append(graph.query(row))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            reason = " ".join(str(exc).split()) or type(exc).__name__
            failed.append((str(identifier), reason))
            results.append({
                "query_id": identifier,
                "question": row.get("question") if isinstance(row, dict) else None,
                "spec": row if isinstance(row, dict) else None,
                "n_results": 0,
                "results": [],
                "subgraph_summary": {"node_ids": [], "edge_ids": [], "summary_lines": []},
                "evidence": [],
                "empty_reason": None,
                "error": "查询定义无效：" + reason,
            })
    return results, failed, duplicates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expect", type=Path, help="与已交付结果逐项比对，不一致时退出码为 1")
    parser.add_argument("--write-runner", type=Path, help="写出可离线重放脚本 run_queries.sh")
    args = parser.parse_args()
    if args.out.name == "result.json":
        parser.error("--out 不得指向 result.json")
    if args.write_runner and args.write_runner.name == "result.json":
        parser.error("--write-runner 不得指向 result.json")
    if args.expect and args.out.resolve() == args.expect.resolve():
        parser.error("--out 与 --expect 不得指向同一文件")
    try:
        graph = KnowledgeGraph(json.loads(read_text(args.graph)))
        queries = json.loads(read_text(args.queries))
        if not isinstance(queries, list):
            raise ValueError("queries 需要 JSON 数组")
        results, failed, duplicates = run_queries(graph, queries)
        if args.expect:
            differ = compare_results(results, args.expect)
            if differ:
                print("重放不一致：{} 与 {} 不同".format("、".join(differ[:10]), args.expect.name))
                write_json(args.out, results)
                return 1
            print("重放一致：{} 个查询的结果与 {} 相同".format(len(results), args.expect.name))
        write_json(args.out, results)
        limit = 19 if len(results) > 20 else len(results)
        for row in results[:limit]:
            status = "失败：" + row["error"] if row.get("error") else row["n_results"]
            print("{} {}".format(" ".join(str(row["query_id"]).split()), status))
        if len(results) > limit:
            print("其余 {} 条查询见 {}".format(len(results) - limit, args.out))
        if duplicates:
            print("警告：query_id 重复 {}，请改成唯一编号".format("、".join(duplicates[:10])))
        if failed:
            print("有 {} 条查询定义无效，已在结果中标 error，其余照常执行".format(len(failed)))
        if args.write_runner:
            base_dir = args.write_runner.resolve().parent
            g_rel = os.path.relpath(str(args.graph.resolve()), str(base_dir))
            q_rel = os.path.relpath(str(args.queries.resolve()), str(base_dir))
            r_rel = os.path.relpath(str(args.out.resolve()), str(base_dir))
            write_atomic(args.write_runner, RUNNER.format(
                runner=args.write_runner.name, graph=g_rel, queries=q_rel,
                results=r_rel, graph_q=shlex.quote(g_rel),
                queries_q=shlex.quote(q_rel), results_q=shlex.quote(r_rel)))
            print("重放脚本 {}".format(args.write_runner))
        if queries and len(failed) == len(queries):
            print("kg_query: 全部查询定义都无效，见 {}".format(args.out), file=sys.stderr)
            return 1
    except Exception as exc:
        print("kg_query: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
