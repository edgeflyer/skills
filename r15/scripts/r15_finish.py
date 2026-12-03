#!/usr/bin/env python3
"""r15 收尾（一次调用，可重复运行）：建图校验 → 执行查询 → 导出与预览 → 交付 → 离线重放 → 写精简 result.json → finalize。

合并 kg_build + kg_query + kg_export + 交付 + 重放核对 + verify_quotes/finalize（由 finalize 调用）。只做机械步骤：
节点、边、对齐、查询和查询结论都由模型写在 $W 下的文件里，脚本不改写内容。

用法：python3 r15_finish.py [--work /app/work] [--output /app/output] [--status success|partial|unknown|refused
                             --reason "原因"] [--field-map role=契约字段,...] [--max-kb 37] [--no-finalize]

读（$W = /app/work）：nodes.jsonl  edges.jsonl  alignment.json  queries.json（可在每条里加 "answer"）
       units.jsonl  sources.json  source_audit.json（r15_prepare.py 生成）
写到 /app/output：
  graph.json  nodes.jsonl  edges.jsonl  alignment.json  queries.json  queries_results.json（完整子图与证据）
  kg_query.py  run_queries.sh（sh run_queries.sh 离线重放并逐项比对）  sources.json  source_audit.json
  graph.graphml  nodes.csv  edges.csv  graph.dot  graph.svg  graph.png  graph.pdf（可视化产物总真实生成且非空）
  result.json（精简，目标 < 40 KB，预算 --max-kb）：
    契约字段（nodes/edges/alignment_decisions/queries/source_audit 自动映射到契约原名）。契约要求 array 时写精简数组：
      证据只留定位（和逐字前缀短引文），queries 只留问题、结论摘要、命中的节点/边 ID、证据引用；超大图自动只放
      概念节点 + Top 度节点、跨篇/比较/矛盾边优先的子集。契约要求 string 时写文件引用。
    graph_summary：图谱文件引用、计数（节点/边/冲突/对齐/查询）、Top 节点、重放结论；
    verification + audit_file：finalize 生成；audit.json 放改动记录、产物清单、自检明细。
退出码：0 = 已交付（看 stdout 的 status）；1 = 输入文件损坏，图没建成（按提示修好后重跑）。
"""
import argparse
from collections import Counter
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from r15_prepare import (COMMON, compact_source_audit, contract_fields, load_json, parse_map,  # noqa: E402
                         resolve_fields, save_json, env_dir, add_note)

DEFAULT_QUERIES = [
    {"query_id": "Q1", "question": "各篇共有哪些概念？各自对应哪个实例？", "shared_concepts": {"sources": []}},
    {"query_id": "Q2", "question": "图中有哪些比较或优劣关系？", "match": {"head": {}, "relations": [
        "outperforms", "underperforms", "compares_with", "improves"], "tail": {}}},
    {"query_id": "Q3", "question": "两篇之间有没有相互印证或矛盾的结论？", "match": {"head": {}, "relations": [
        "contradicts", "supports"], "tail": {}}},
]
# 精简档位，从宽到严：选第一个能让 result.json 落在预算内的档位。q/nq=边/节点引文最多字符（0=只留定位），
# ev=每项证据条数（跨篇的每篇至少一条），keys/val=attributes、conditions 最多保留的键数和值长度，
# alias=别名个数，attrs=保留 attributes 的节点（all/key/none），lean=不放派生 is_instance_of 边，
# cap_nodes/cap_edges=节点/边只保留优先子集（概念+Top 度节点；跨篇/比较/矛盾边优先），其余在 graph_summary.truncated 记统计
LEVELS = (
    {"q": 160, "nq": 160, "ev": 2, "keys": 12, "val": 80, "alias": 4, "attrs": "all", "lines": 4, "basis": 200},
    {"q": 100, "nq": 100, "ev": 1, "keys": 8, "val": 50, "alias": 3, "attrs": "all", "lines": 3, "basis": 160},
    {"q": 80, "nq": 60, "ev": 1, "keys": 6, "val": 40, "alias": 2, "attrs": "key", "lines": 3, "basis": 120},
    {"q": 60, "nq": 0, "ev": 1, "keys": 5, "val": 32, "alias": 1, "attrs": "none", "lines": 2, "basis": 100},
    {"q": 0, "nq": 0, "ev": 1, "keys": 4, "val": 28, "alias": 0, "attrs": "none", "lines": 2, "basis": 80,
     "label": 60, "lean": True},
    {"q": 0, "nq": 0, "ev": 1, "keys": 3, "val": 24, "alias": 0, "attrs": "none", "lines": 1, "basis": 60,
     "label": 48, "lean": True, "cap_nodes": 24, "cap_edges": 36},
)
KEY_TYPES = ("Result", "Claim", "Dataset", "Metric", "Condition")
KEY_RELATIONS = ("contradicts", "supports", "compares_with", "outperforms", "underperforms", "improves")
FULL_FILES = ["graph.json", "nodes.jsonl", "edges.jsonl"]
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PDF_MAGIC = b"%PDF-"


def preview_valid(path, magic, min_bytes):
    """文件存在、足够大且魔数正确（可视化产物非空校验）。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(len(magic) if magic else 4)
            return os.path.getsize(path) >= min_bytes and (not magic or head == magic)
    except OSError:
        return False


def svg_nonempty(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(64).lstrip().startswith((b"<?xml", b"<svg"))
    except OSError:
        return False


STATUS = ("success", "partial", "unknown", "refused")


def short(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def quote_prefix(quote, limit):
    """逐字前缀（不加省略号），截断后仍能在原文里逐字找到。"""
    quote = " ".join(str(quote or "").split())
    if len(quote) <= limit:
        return quote
    cut = quote[:limit]
    space = cut.rfind(" ")
    return cut[:space] if space > limit * 0.6 else cut


def compact_evidence(items, limit, count):
    rows = [x for x in (items or []) if isinstance(x, dict)]
    by_source, rest = [], []
    seen = set()
    for x in rows:  # 跨篇证据先保证每篇至少一条
        (rest if x.get("source_id") in seen else by_source).append(x)
        seen.add(x.get("source_id"))
    out = []
    for x in (by_source + rest)[:max(count, len(by_source))]:
        e = {"source_id": x.get("source_id")}
        if x.get("paragraph_id"):
            e["paragraph_id"] = x["paragraph_id"]
        else:
            if x.get("unit_id"):
                e["unit_id"] = x["unit_id"]
            if x.get("page") is not None:
                e["page"] = x["page"]
        if limit:
            e["quote"] = quote_prefix(x.get("quote"), limit)
        out.append(e)
    return out


def slim_map(value, keys, length):
    if not isinstance(value, dict):
        return value
    return {k: (short(v, length) if isinstance(v, str) else v) for k, v in list(value.items())[:keys]}


def compact_node(n, lv):
    row = {k: n.get(k) for k in ("node_id", "label", "type", "scope", "source_id")}
    row["label"] = short(row["label"], lv.get("label", 90))
    if n.get("instance_of"):
        row["instance_of"] = n["instance_of"]
    if n.get("aliases") and lv["alias"]:
        row["aliases"] = [short(x, 40) for x in n["aliases"][:lv["alias"]]]
    keep_attrs = lv["attrs"] == "all" or (lv["attrs"] == "key" and n.get("type") in KEY_TYPES)
    if n.get("attributes") and keep_attrs:
        row["attributes"] = slim_map(n["attributes"], lv["keys"], lv["val"])
    row["evidence"] = compact_evidence(n.get("evidence"), lv["nq"], lv["ev"])
    return row


def compact_edge(e, lv):
    row = {k: e.get(k) for k in ("edge_id", "head", "relation", "tail")}
    if e.get("derived"):  # 派生 is_instance_of 边：证据就是 head 节点的证据
        row["derived"] = True
        return row
    if e.get("conditions"):
        row["conditions"] = slim_map(e["conditions"], lv["keys"], lv["val"])
    if e.get("polarity") not in (None, "positive"):
        row["polarity"] = e["polarity"]
    if e.get("evidence_strength") not in (None, "direct"):
        row["evidence_strength"] = e["evidence_strength"]
    row["source_id"] = e.get("source_id")
    row["evidence"] = compact_evidence(e.get("evidence"), lv["q"], lv["ev"])
    return row


def cap_tables(nodes, edges, lv):
    """最严档位下 result.json 只放优先子集：全部概念节点 + Top 度实例节点；跨篇/比较/矛盾边优先。"""
    cap_nodes, cap_edges = lv.get("cap_nodes"), lv.get("cap_edges")
    keep_edges = [e for e in edges if not (lv.get("lean") and e.get("derived"))]
    if not cap_nodes:
        return nodes, keep_edges, None
    degree = Counter()
    for e in edges:
        if not e.get("derived"):
            degree[e.get("head")] += 1
            degree[e.get("tail")] += 1
    concepts = [n for n in nodes if n.get("scope") == "concept"]
    rest = sorted((n for n in nodes if n.get("scope") != "concept"),
                  key=lambda n: (-degree.get(n.get("node_id"), 0), nodes.index(n)))
    shown = concepts + rest[:max(0, cap_nodes - len(concepts))]
    ids = {n.get("node_id") for n in shown}
    cand = [(i, e) for i, e in enumerate(keep_edges)
            if e.get("head") in ids and e.get("tail") in ids]
    key = [(i, e) for i, e in cand if e.get("source_id") is None or e.get("relation") in KEY_RELATIONS]
    other = [(i, e) for i, e in cand if i not in {i for i, _ in key}]
    shown_edges = [e for _, e in (key + other)[:cap_edges]]
    truncated = {"nodes_total": len(nodes), "nodes_shown": len(shown),
                 "edges_total": len(edges), "edges_shown": len(shown_edges),
                 "full_files": FULL_FILES}
    return shown, shown_edges, truncated


def compact_alignment(alignment, labels, basis=200):
    out = []
    for a in alignment if isinstance(alignment, list) else []:
        if not isinstance(a, dict):
            continue
        row = {k: a.get(k) for k in ("decision", "nodes", "into")}
        ids = [x for x in (a.get("nodes") or []) if isinstance(x, str)]
        row["labels"] = [short(labels.get(x, ""), 40) for x in ids]
        row["basis"] = short(a.get("basis"), basis)
        if a.get("note") and basis >= 120:
            row["note"] = short(a["note"], 80)
        out.append(row)
    return out


def node_name(node):
    return "%s(%s)" % (short(node.get("label"), 48), node.get("node_id"))


def loc(e):
    ev = [x for x in (e.get("evidence") or []) if isinstance(x, dict)]
    return "、".join("%s:%s" % (x.get("source_id"), x.get("paragraph_id") or x.get("unit_id")) for x in ev[:2])


def summarize(res, nodes, keep=4):
    """一条查询的机械摘要（最多 5 行）和命中的节点/边 ID。"""
    spec = res.get("spec") or {}
    op = next((k for k in ("match", "neighbors", "path", "shared_concepts") if k in spec), None)
    lines, nids, eids = [], [], []

    def add_node(x):
        if x and x not in nids:
            nids.append(x)

    for item in res.get("results") or []:
        if op == "match":
            e = item["edge"]
            eids.append(e.get("edge_id"))
            add_node(e.get("head"))
            add_node(e.get("tail"))
            cond = "；".join("%s=%s" % (k, short(v, 30)) for k, v in (e.get("conditions") or {}).items())
            lines.append("%s —%s%s→ %s [%s%s%s]" % (
                node_name(item["head"]), e.get("relation"), "(否定)" if e.get("polarity") == "negative" else "",
                node_name(item["tail"]), e.get("edge_id"), "；" + cond if cond else "", "；" + loc(e) if loc(e) else ""))
        elif op == "shared_concepts":
            c = item["concept"]
            add_node(c.get("node_id"))
            parts = []
            for src, ids in (item.get("instances") or {}).items():
                for x in ids:
                    add_node(x)
                parts.append("%s→%s" % (src, "、".join(node_name(nodes.get(x, {"node_id": x})) for x in ids[:3])))
            lines.append("概念 %s：%s" % (node_name(c), "；".join(parts)))
        elif op == "path":
            for n in item.get("nodes") or []:
                add_node(n.get("node_id"))
            steps = []
            for e in item.get("edges") or []:
                eids.append(e.get("edge_id"))
                arrow = "—%s→" % e.get("relation") if e.get("direction") != "backward" else "←%s—" % e.get("relation")
                steps.append("%s %s" % (node_name(nodes.get(e.get("from"), {"node_id": e.get("from")})), arrow))
            if item.get("nodes"):
                steps.append(node_name(item["nodes"][-1]))
            lines.append("%d 跳：%s" % (item.get("hops", 0), " ".join(steps)))
        else:  # neighbors
            for n in item.get("nodes") or []:
                add_node(n.get("node_id"))
            rels = Counter(e.get("relation") for e in item.get("edges") or [])
            for e in item.get("edges") or []:
                eids.append(e.get("edge_id"))
            lines.append("%d 个节点、%d 条边；关系 %s" % (len(item.get("nodes") or []), len(item.get("edges") or []),
                                                 "、".join("%s×%d" % kv for kv in rels.most_common(6))))
    total = len(lines)
    lines = [short(x, 150) for x in lines[:keep]]
    if total > keep:
        lines.append("……共 %d 条，见 queries_results.json" % total)
    return lines, nids, [x for x in dict.fromkeys(eids) if x]


def compact_query(res, row, nodes, lv):
    limit = lv["q"]
    lines, nids, eids = summarize(res, nodes, lv["lines"])
    out = {"query_id": res.get("query_id"), "question": res.get("question"), "query": res.get("spec"),
           "n_results": res.get("n_results", 0)}
    if isinstance(row, dict) and row.get("answer"):
        out["answer"] = short(row["answer"], 300)
    out["result_summary"] = lines
    out["node_ids"] = nids[:6 * lv["lines"]]
    out["edge_ids"] = eids[:6 * lv["lines"]]
    if res.get("groups"):
        out["groups"] = {k: len(v) for k, v in res["groups"].items()}
    ev = []
    for x in (res.get("evidence") or [])[:min(3, lv["lines"] + 1)]:
        e = {k: x[k] for k in ("edge_id", "node_id", "source_id", "paragraph_id", "unit_id", "page") if x.get(k) is not None}
        if limit:
            e["quote"] = quote_prefix(x.get("quote"), min(limit, 80))
        ev.append(e)
    out["evidence"] = ev
    if res.get("empty_reason"):
        out["empty_reason"] = res["empty_reason"]
    if res.get("error"):
        out["error"] = res["error"]
    return out


def dumps_lines(obj):
    """result.json 的紧凑排版：每个顶层字段一行起头，数组每项一行、对象每个子键一行（比 indent=2 小约三成）。"""
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    def block(v, pad):
        if isinstance(v, list) and v and all(isinstance(x, (dict, list)) for x in v):
            return "[\n" + ",\n".join(pad + "  " + one(x) for x in v) + "\n" + pad + "]"
        if isinstance(v, dict) and v and pad == "  ":
            return "{\n" + ",\n".join(pad + "  " + one(k) + ":" + block(x, pad + "  ") for k, x in v.items()) + "\n" + pad + "}"
        return one(v)
    return "{\n" + ",\n".join("  " + one(k) + ":" + block(v, "  ") for k, v in obj.items()) + "\n}\n"


def write_lines(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(dumps_lines(obj))
    os.replace(tmp, path)


def run(cmd, cwd=None, show=12):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=600)
    lines = [x for x in (p.stdout or "").strip().splitlines() if x.strip()]
    for line in lines[:show]:
        print("  " + line)
    if len(lines) > show:
        print("  ……（另 %d 行）" % (len(lines) - show))
    if p.returncode != 0 and p.stderr:
        print("  !! " + " ".join(p.stderr.split())[:400])
    return p.returncode, p.stdout or ""


def graph_summary(graph, alignment, results, replay, level, files, truncated=None):
    nodes, edges = graph.get("nodes") or [], graph.get("edges") or []
    by_id = {n.get("node_id"): n for n in nodes}
    degree = Counter()
    for e in edges:
        if not e.get("derived"):
            degree[e.get("head")] += 1
            degree[e.get("tail")] += 1
    cross = [e.get("edge_id") for e in edges if e.get("source_id") is None and not e.get("derived")]
    decisions = Counter(a.get("decision") for a in alignment if isinstance(a, dict))
    compaction = ("result.json 是精简视图：%s，每项每篇 1 条证据，attributes/conditions 最多 %d 键%s；"
                  "完整节点、边、证据原文和查询子图见 graph.json、nodes.jsonl、edges.jsonl、queries_results.json"
                  % ("边的引文为原文逐字前缀（≤%d 字）" % level["q"] if level["q"] else "证据只留定位（来源+段落）",
                     level["keys"],
                     ("，节点证据只留定位" if not level["nq"] else "") +
                     ("，派生 is_instance_of 边只在 graph.json（节点 instance_of 已表达）" if level.get("lean") else "") +
                     {"all": "", "key": "，只给 %s 节点保留 attributes" % "/".join(KEY_TYPES),
                      "none": "，节点 attributes 只在 graph.json"}[level["attrs"]]))
    if truncated:
        compaction += ("；本档位 nodes/edges 只放优先子集（%d/%d 节点、%d/%d 边：概念节点、Top 度节点，"
                       "跨篇/比较/矛盾边优先），全文见 %s" % (
                           truncated["nodes_shown"], truncated["nodes_total"],
                           truncated["edges_shown"], truncated["edges_total"], "、".join(FULL_FILES)))
    summary = {
        "graph_file": "graph.json",
        "counts": {"nodes": len(nodes), "edges": len(edges), "derived_is_instance_of": sum(1 for e in edges if e.get("derived")),
                   "concepts": sum(1 for n in nodes if n.get("scope") == "concept"),
                   "instances": sum(1 for n in nodes if n.get("scope") == "instance"),
                   "cross_source_edges": len(cross), "contradicts": sum(1 for e in edges if e.get("relation") == "contradicts"),
                   "negative_edges": sum(1 for e in edges if e.get("polarity") == "negative"),
                   "alignment_merge": decisions.get("merge", 0), "alignment_not_merge": decisions.get("not_merge", 0),
                   "queries": len(results), "queries_empty": sum(1 for r in results if not r.get("n_results") and not r.get("error")),
                   "queries_invalid": sum(1 for r in results if r.get("error"))},
        "by_source": (graph.get("stats") or {}).get("by_source"),
        "by_type": (graph.get("stats") or {}).get("by_type"),
        "by_relation": (graph.get("stats") or {}).get("by_relation"),
        "cross_source_edge_ids": cross[:12],
        "top_nodes": [{"node_id": k, "label": short(by_id.get(k, {}).get("label"), 50), "degree": v}
                      for k, v in degree.most_common(5)],
        "replay": replay,
        "compaction": compaction,
        "files": files,
    }
    if truncated:
        summary["truncated"] = truncated
    return summary


def fill_other_fields(result, fields, names, summary, used):
    """契约里另有图谱文件、查询脚本、统计、schema 等字段时，用交付文件填上；其他未填字段打印出来让模型补。"""
    left = []
    for f in fields:
        n, t = f.get("name"), (f.get("type") or "").lower()
        if n in used or n in ("case_id", "status", "uncertainty", "status_reason"):
            continue
        if result.get(n) not in (None, "", [], {}):
            continue
        key = n.casefold()
        value = None
        if "script" in key or "runner" in key:
            value = "run_queries.sh（sh run_queries.sh：kg_query.py 在 graph.json 上重放 queries.json 并比对）"
        elif "graph" in key:
            value = "graph.json" if t == "string" else {"file": "graph.json", **summary["counts"]}
        elif "stat" in key or "summary" in key:
            value = summary["counts"]
        elif "schema" in key or "ontology" in key:
            value = {"node_types": sorted(summary.get("by_type") or {}), "relations": sorted(summary.get("by_relation") or {})}
        elif "export" in key or "artifact" in key or "file" in key or "deliver" in key:
            value = summary["files"]
        if value is not None:
            if t == "string" and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            elif t == "array" and not isinstance(value, list):
                value = [value]
            result[n] = value
        else:
            left.append(n)
    return left


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--status", choices=STATUS, help="覆盖自动判定的状态（一般不用）")
    ap.add_argument("--reason", default="")
    ap.add_argument("--field-map", default="", help="role=契约字段，如 queries=query_results（一般不用，自动映射）")
    ap.add_argument("--max-kb", type=float, default=37.0, help="result.json 预算（KB，按最终紧凑排版估算），默认 37")
    ap.add_argument("--no-finalize", action="store_true")
    a = ap.parse_args()
    W, O = a.work, a.output
    # 子流程（finalize→verify_quotes、kg_export 等）按环境变量取默认路径；显式传参前先让它们一致
    os.environ.setdefault("CASE_WORK_DIR", W)
    os.environ.setdefault("CASE_OUTPUT_DIR", O)
    os.makedirs(os.path.join(W, "checks"), exist_ok=True)
    os.makedirs(O, exist_ok=True)
    py = sys.executable
    for name, initial in (("nodes.jsonl", ""), ("edges.jsonl", ""), ("alignment.json", "[]\n")):
        if not os.path.exists(os.path.join(W, name)):
            with open(os.path.join(W, name), "w", encoding="utf-8") as handle:
                handle.write(initial)
    if not os.path.isfile(os.path.join(W, "units.jsonl")):
        print("!! 没有 %s/units.jsonl：先运行 r15_prepare.py" % W)
        return 1

    # 1. 建图校验
    print("== 1/5 建图校验（kg_build）==")
    code, _ = run([py, os.path.join(HERE, "kg_build.py"), "--nodes", os.path.join(W, "nodes.jsonl"),
                   "--edges", os.path.join(W, "edges.jsonl"), "--units", os.path.join(W, "units.jsonl"),
                   "--sources", os.path.join(W, "sources.json"), "--alignment", os.path.join(W, "alignment.json"),
                   "--out", os.path.join(W, "graph.json"), "--report", os.path.join(W, "checks", "kg_build.json")], show=4)
    if code != 0:
        print("!! 图没建成：按上面的报错修 nodes.jsonl / edges.jsonl / alignment.json（JSONL 每行一个对象），再重跑本脚本")
        return 1
    rep = load_json(os.path.join(W, "checks", "kg_build.json"), {}) or {}
    errors = [i for i in rep.get("issues") or [] if i.get("severity") == "error"]
    warns = [i for i in rep.get("issues") or [] if i.get("severity") == "warn"]
    for i in errors[:10]:
        print("  error %s %s %s" % (i.get("code"), json.dumps(i.get("where"), ensure_ascii=False), i.get("message", "")[:120]))
    if len(errors) > 10:
        print("  ……另 %d 条 error 见 %s/checks/kg_build.json" % (len(errors) - 10, W))
    for i in warns[:5]:
        print("  warn  %s %s" % (i.get("code"), json.dumps(i.get("where"), ensure_ascii=False)))
    graph = load_json(os.path.join(W, "graph.json"), {}) or {}

    # 2. 查询
    print("\n== 2/5 执行查询（kg_query）==")
    qpath = os.path.join(W, "queries.json")
    auto_queries = not os.path.isfile(qpath)
    if auto_queries:
        sources = [s.get("source_id") for s in load_json(os.path.join(W, "sources.json"), []) or [] if s.get("source_id")]
        qs = json.loads(json.dumps(DEFAULT_QUERIES))
        qs[0]["shared_concepts"]["sources"] = sources[:2] if len(sources) >= 2 else sources
        save_json(qpath, qs)
        print("  !! 没有 queries.json：已写 3 个通用查询。按 task.md 的问题改写 %s 后重跑" % qpath)
    run([py, os.path.join(HERE, "kg_query.py"), "--graph", os.path.join(W, "graph.json"), "--queries", qpath,
         "--out", os.path.join(W, "queries_results.json"), "--write-runner", os.path.join(W, "run_queries.sh")], show=25)
    results = load_json(os.path.join(W, "queries_results.json"), []) or []
    qrows = load_json(qpath, []) or []
    qrows = qrows if isinstance(qrows, list) else []

    # 3. 导出与预览（直接写到交付目录）
    print("\n== 3/5 导出与预览（kg_export）==")
    run([py, os.path.join(HERE, "kg_export.py"), "--graph", os.path.join(W, "graph.json"), "--out-dir", O], show=0)
    previews = [x for x in ("graph.png", "graph.pdf", "graph.svg") if os.path.isfile(os.path.join(O, x))]
    exports = [x for x in ("graph.graphml", "nodes.csv", "edges.csv", "graph.dot") if os.path.isfile(os.path.join(O, x))]
    png_ok = preview_valid(os.path.join(O, "graph.png"), PNG_MAGIC, 60)
    pdf_ok = preview_valid(os.path.join(O, "graph.pdf"), PDF_MAGIC, 100)
    svg_ok = preview_valid(os.path.join(O, "graph.svg"), b"", 60) and svg_nonempty(os.path.join(O, "graph.svg"))
    if not (png_ok and pdf_ok and svg_ok):
        print("  !! 可视化产物不完整（png=%s pdf=%s svg=%s），重跑 kg_export 补渲染" % (png_ok, pdf_ok, svg_ok))
        run([py, os.path.join(HERE, "kg_export.py"), "--graph", os.path.join(W, "graph.json"), "--out-dir", O], show=0)
        png_ok = preview_valid(os.path.join(O, "graph.png"), PNG_MAGIC, 60)
        pdf_ok = preview_valid(os.path.join(O, "graph.pdf"), PDF_MAGIC, 100)
        svg_ok = preview_valid(os.path.join(O, "graph.svg"), b"", 60) and svg_nonempty(os.path.join(O, "graph.svg"))
    print("  导出 %s；预览 %s" % ("、".join(exports), "、".join(previews) or "无"))
    save_json(os.path.join(W, "checks", "kg_export.json"),
              {"script": "kg_export", "ok": png_ok and pdf_ok and svg_ok, "counts": {"png": png_ok, "pdf": pdf_ok, "svg": svg_ok, "exports": len(exports) + len(previews)},
               "issues": [] if (png_ok and pdf_ok and svg_ok) else [
                   {"severity": "error", "code": "PREVIEW_MISSING",
                                                        "message": "可视化产物缺失或为空（png=%s pdf=%s svg=%s）" % (png_ok, pdf_ok, svg_ok), "where": {}}]})

    # 4. 交付 + 离线重放
    print("\n== 4/5 交付与离线重放 ==")
    delivered = []
    for name in ("graph.json", "nodes.jsonl", "edges.jsonl", "alignment.json", "queries.json", "queries_results.json",
                 "run_queries.sh", "sources.json", "source_audit.json"):
        src = os.path.join(W, name)
        if os.path.isfile(src):
            shutil.copyfile(src, os.path.join(O, name))
            delivered.append(name)
    shutil.copyfile(os.path.join(HERE, "kg_query.py"), os.path.join(O, "kg_query.py"))
    code, out = run(["sh", "run_queries.sh"], cwd=O, show=3)
    replay_line = next((x for x in out.splitlines() if x.startswith("重放")), "重放未运行")
    replay_ok = code == 0 and replay_line.startswith("重放一致")
    invalid = [r.get("query_id") for r in results if r.get("error")]
    q_issues = [{"severity": "error", "code": "QUERY_INVALID", "message": r.get("error", "")[:160],
                 "where": {"query_id": r.get("query_id")}} for r in results if r.get("error")]
    if not replay_ok:
        q_issues.append({"severity": "error", "code": "REPLAY_MISMATCH", "message": replay_line, "where": {}})
    save_json(os.path.join(W, "checks", "kg_query.json"),
              {"script": "kg_query", "ok": not q_issues, "counts": {
                  "queries": len(results), "executed": len(results) - len(invalid),
                  "empty": sum(1 for r in results if not r.get("n_results") and not r.get("error")),
                  "replay_consistent": replay_ok}, "issues": q_issues})

    # 5. result.json
    print("\n== 5/5 写 result.json 并封存 ==")
    fields, _ = contract_fields(W)
    names = resolve_fields(fields, parse_map(a.field_map))
    rp = os.path.join(O, "result.json")
    result = load_json(rp, {})
    if not isinstance(result, dict):
        result = {}
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    by_id = {n.get("node_id"): n for n in nodes}
    labels = {k: v.get("label") for k, v in by_id.items()}
    alignment = graph.get("alignment") if isinstance(graph.get("alignment"), list) else []
    rows_by_id = {r.get("query_id"): r for r in qrows if isinstance(r, dict)}
    files = {"graph": "graph.json", "nodes": "nodes.jsonl", "edges": "edges.jsonl", "alignment": "alignment.json",
             "queries": "queries.json", "query_results": "queries_results.json",
             "replay": "sh run_queries.sh（kg_query.py + queries.json + queries_results.json）",
             "exports": exports, "previews": previews, "source_audit": "source_audit.json", "sources": "sources.json"}
    audit = load_json(os.path.join(W, "source_audit.json"), {}) or {}
    keep_names = [names[k] for k in ("nodes", "edges", "alignment", "queries", "source_audit")]
    budget = a.max_kb * 1024
    # 契约要求大表字段是 string 时写文件引用，否则写精简数组（queries 只放结论摘要+证据引用，nodes/edges 精简视图）
    field_types = {f.get("name"): (f.get("type") or "") for f in fields if isinstance(f, dict) and f.get("name")}
    ref_files = {"nodes": "nodes.jsonl", "edges": "edges.jsonl", "alignment": "alignment.json",
                 "queries": "queries_results.json"}
    chosen = None
    for lv in LEVELS:
        trial = dict(result)
        shown_nodes, shown_edges, truncated = cap_tables(nodes, edges, lv)
        trial[names["nodes"]] = (ref_files["nodes"] if field_types.get(names["nodes"]) == "string"
                                 else [compact_node(n, lv) for n in shown_nodes])
        trial[names["edges"]] = (ref_files["edges"] if field_types.get(names["edges"]) == "string"
                                 else [compact_edge(e, lv) for e in shown_edges])
        trial[names["alignment"]] = (ref_files["alignment"] if field_types.get(names["alignment"]) == "string"
                                     else compact_alignment(alignment, labels, lv["basis"]))
        trial[names["queries"]] = (ref_files["queries"] if field_types.get(names["queries"]) == "string"
                                   else [compact_query(r, rows_by_id.get(r.get("query_id")), by_id, lv) for r in results])
        trial[names["source_audit"]] = compact_source_audit(audit)
        trial["graph_summary"] = graph_summary(graph, alignment, results, replay_line, lv, files, truncated)
        if lv.get("lean"):
            for k in ("by_type", "by_relation"):
                trial["graph_summary"].pop(k, None)
        main_part = {k: trial.get(k) for k in ["case_id"] + keep_names + ["status", "status_reason", "uncertainty",
                                                                          "graph_summary"]}
        size = len(dumps_lines(main_part).encode("utf-8")) + 1200  # verification、audit_file 等约 1 KB
        chosen = (trial, lv, size)
        if size <= budget:
            break
    result, lv, size = chosen
    capped = "、节点截断 %d/%d、边截断 %d/%d" % (result["graph_summary"]["truncated"]["nodes_shown"],
                                                result["graph_summary"]["truncated"]["nodes_total"],
                                                result["graph_summary"]["truncated"]["edges_shown"],
                                                result["graph_summary"]["truncated"]["edges_total"]) \
        if result["graph_summary"].get("truncated") else ""
    print("  精简档位：引文 ≤%d 字、attributes/conditions ≤%d 键、节点 attributes=%s%s；预计 %.1f KB（预算 %.0f KB）%s" % (
        lv["q"], lv["keys"], lv["attrs"], capped, size / 1024, a.max_kb,
        "" if size <= budget else " !! 仍超预算：图太大，完整内容见 graph.json"))
    summary = result["graph_summary"]
    left = fill_other_fields(result, fields, names, summary, set(keep_names))

    # 状态：材料问题只进 uncertainty，不降级；partial 只用于图/查询/可视化没做出来
    executed = len(results) - len(invalid)
    previews_bad = not (png_ok and pdf_ok and svg_ok)
    if errors:
        add_note(result, "unresolved_checks", "kg_build 仍有 %d 条 error（%s），对应节点/边的证据需人工复核" % (
            len(errors), "、".join(sorted({i.get("code") for i in errors}))), "audit.json → self_check.kg_build")
    if auto_queries:
        reason = "未按 task.md 写查询，只执行了自动生成的 3 个通用查询"
        status = "partial"
    elif not nodes or not edges:
        reason, status = "图谱为空：nodes.jsonl / edges.jsonl 没有内容", "partial"
    elif errors:
        reason, status = "kg_build 仍有 %d 条 error：%s（修好后重跑本脚本）" % (
            len(errors), "、".join(sorted({i.get("code") for i in errors}))[:80]), "partial"
    elif previews_bad:
        reason, status = "可视化产物缺失或为空（png=%s pdf=%s svg=%s）" % (png_ok, pdf_ok, svg_ok), "partial"
    elif executed < 3:
        reason, status = "只有 %d 个查询成功执行（要求 ≥3）" % executed, "partial"
    else:
        status = "success"
        reason = "图谱 %d 节点 / %d 边（%d 条跨篇边），对齐决定 %d 条，%d 个查询已执行；%s" % (
            len(nodes), len(edges), summary["counts"]["cross_source_edges"], len(alignment), executed, replay_line)
    if a.status:
        status, reason = a.status, a.reason or reason
    result["status"], result["status_reason"] = status, reason
    arts = [x for x in (result.get("artifacts") or []) if isinstance(x, dict)]
    have = {x.get("path") for x in arts}
    desc = {"graph.json": "知识图谱（节点、边、派生 is_instance_of 边、对齐、统计、来源）",
            "nodes.jsonl": "节点原始记录（完整证据）", "edges.jsonl": "边原始记录（完整证据）",
            "alignment.json": "跨篇对齐的合并与不合并决定", "queries.json": "查询定义（含结论 answer）",
            "queries_results.json": "实际执行的查询：完整结果子图与证据", "run_queries.sh": "离线重放脚本：sh run_queries.sh",
            "kg_query.py": "查询执行器（标准库）", "sources.json": "逐篇来源元数据", "source_audit.json": "来源核验全文",
            "graph.graphml": "GraphML 导出", "nodes.csv": "节点表", "edges.csv": "边表", "graph.dot": "DOT 导出",
            "graph.svg": "SVG 矢量图", "graph.png": "图谱预览 PNG", "graph.pdf": "图谱预览 PDF"}
    for name in delivered + ["kg_query.py"] + exports + previews:
        if name not in have:
            arts.append({"path": name, "desc": desc.get(name, "")})
    result["artifacts"] = arts
    save_json(rp, result)

    if not a.no_finalize:
        run([py, os.path.join(COMMON, "finalize.py"), "--output", O, "--work", W, "--keep", "graph_summary"], show=14)
    final = load_json(rp, {}) or {}
    write_lines(rp, final)  # finalize 用 indent=2 写；改成每项一行的紧凑排版，内容不变
    kb = os.path.getsize(rp) / 1024
    print("\n结果：status=%s；result.json %.1f KB；节点 %d、边 %d、查询 %d（成功 %d）；%s" % (
        final.get("status"), kb, len(nodes), len(edges), len(results), executed, replay_line))
    for r in results:
        line = summarize(r, by_id)[0]
        print("  %s n=%s %s%s" % (r.get("query_id"), r.get("n_results"),
                                   ("失败：" + r["error"]) if r.get("error") else (line[0] if line else "空：%s" % r.get("empty_reason")),
                                   "" if rows_by_id.get(r.get("query_id"), {}).get("answer") else "  ← 缺 answer"))
    todo = []
    if errors:
        todo.append("修 kg_build 的 %d 条 error（见上），重跑本脚本" % len(errors))
    if invalid:
        todo.append("改 queries.json 里无效的查询 %s，重跑本脚本" % "、".join(map(str, invalid)))
    if any(not rows_by_id.get(r.get("query_id"), {}).get("answer") for r in results):
        todo.append("在 queries.json 每条查询里加 \"answer\": \"一句结论，引用节点/边 ID\"，重跑本脚本")
    if left:
        todo.append("契约字段 %s 还没填：用 result_tool.py set 写，再运行 finalize.py" % "、".join(left))
    if kb > 40:
        todo.append("result.json 超过 40 KB：用 --max-kb 调小预算重跑")
    print("下一步：" + ("；".join(todo) if todo else "无，已完成"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
