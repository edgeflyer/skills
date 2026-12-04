#!/usr/bin/env python3
"""Strictly read-only layered gatekeeper for result.json and delivered KG artifacts (v2.1).

NEVER creates, modifies, overwrites, or deletes result.json or anything inside --output.
Exit code:
  1 = Hard blockers found (ERRORS strictly at depth <= 1: invalid/strict JSON, case_id mismatch,
      missing/wrong-type/enum-violating top-level contract field, extra top-level field under
      strict contract, path escape or missing/empty declared output file, or text corruption)
  0 = All depth <= 1 hard contract checks passed (all depth > 1 nested items and scientific
      advisory WARNINGS, if any, are printed cleanly)
"""

import argparse
from collections import defaultdict
import difflib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from kg_ingest import case_id_from, contract_from, normalize  # noqa: E402


DELIVERABLE_EXTS = (".json", ".jsonl", ".csv", ".graphml", ".dot", ".svg", ".png", ".pdf", ".sh", ".md", ".txt")
QUOTE_KEYS = ("quote", "evidence_quote", "source_quote")
COMPARISON_RELATIONS = ("outperforms", "underperforms", "compares_with", "contradicts")
CONTEXT_KEYS = ("dataset", "site", "cohort", "metric", "substrate", "light", "task", "workload", "split", "version")
SCENARIO_COND_KEYS = ("dataset", "site", "cohort", "light", "substrate", "task", "workload", "split", "version", "condition", "conditions", "context")
CROSS_SCENARIO_RX = re.compile(r"\b(?:vs\.?|versus|different|distinct)\b|不同|差异|各异", re.I)


def strict_enum_match(val, allowed):
    return any((isinstance(val, bool) is isinstance(x, bool)) and val == x for x in allowed)


def strict_json_loads(raw_text):
    """Parse JSON strictly: reject NaN/Infinity/overflow and duplicate keys at any nesting depth."""
    def reject_const(tok):
        raise ValueError("不允许非标准 JSON 常量 {}".format(tok))

    def strict_float(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError("不允许浮点数溢出或非有限值 {}".format(s))
        return v

    def no_dup_pairs(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("存在重复 JSON 键 {!r}".format(k))
            obj[k] = v
        return obj

    return json.loads(raw_text, parse_constant=reject_const, parse_float=strict_float, object_pairs_hook=no_dup_pairs)


def is_within_dir(target, base_dir):
    try:
        target.relative_to(base_dir)
        return True
    except ValueError:
        return False


def env_dir(name, default):
    return os.environ.get(name) or default


def read_text(path):
    data = Path(path).read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def normalize_tight(text):
    return re.sub(r"\s+", "", normalize(text))


def load_contract_and_case_id(input_dir, work_dir):
    case_path = input_dir / "case.json"
    task_path = next((input_dir / n for n in ("task.md", "TASK.md", "instructions.md") if (input_dir / n).is_file()), None)
    case_obj = None
    if case_path.is_file():
        try:
            case_obj = json.loads(read_text(case_path))
        except Exception:
            case_obj = None
    task_md = read_text(task_path) if task_path else None
    contract = contract_from(case_obj, task_md)
    if not contract.get("found"):
        for fname in ("contract_summary.json", "ingest_meta.json"):
            fpath = work_dir / fname
            if fpath.is_file():
                try:
                    data = json.loads(read_text(fpath))
                    cand = data.get("contract") if fname == "ingest_meta.json" else data
                    if isinstance(cand, dict) and cand.get("fields") is not None:
                        contract = cand
                        break
                except Exception:
                    pass
    cid = case_id_from(case_obj, task_md)
    if cid is None:
        for fname in ("contract_summary.json", "ingest_meta.json"):
            fpath = work_dir / fname
            if fpath.is_file():
                try:
                    cid = json.loads(read_text(fpath)).get("case_id")
                    if cid is not None:
                        break
                except Exception:
                    pass
    return contract, cid


# ---------- Tier 1 & Tier 2 checks ----------

def type_matches(value, expected):
    if expected is None or expected == "":
        return value is not None
    if isinstance(expected, list):
        return any(type_matches(value, item) for item in expected)
    t = str(expected).lower()
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t in ("number", "float"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return True


def check_nested_contract_fields(result_obj, contract, warnings):
    """Validate all depth > 1 schema constraints strictly as Tier-2 advisories (NEVER Tier-1 errors)."""
    for f in contract.get("fields", []):
        name = f["name"]
        depth = f.get("depth")
        if depth is None:
            depth = 1 if "." not in name else name.count(".") + 1
        if depth > 1 and "." in name:
            cur = result_obj
            missing = False
            for part in name.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    missing = True
                    break
            if missing or cur is None:
                if f.get("required", True):
                    warnings.append(("NESTED_FIELD_MISSING", "$." + name,
                                     "缺少嵌套契约字段 {}".format(name)))
            elif not type_matches(cur, f.get("type")):
                warnings.append(("NESTED_TYPE_MISMATCH", "$." + name,
                                 "嵌套字段 {} 期望类型 {}，实际为 {}".format(name, f.get("type"), type(cur).__name__)))
            elif isinstance(f.get("enum"), list) and not strict_enum_match(cur, f["enum"]):
                warnings.append(("NESTED_ENUM_VIOLATION", "$." + name,
                                 "嵌套字段 {} 值 {!r} 不在允许枚举 {} 中".format(name, cur, f["enum"])))
            continue

        nested = f.get("nested_properties")
        val = result_obj.get(name)
        if isinstance(nested, dict) and isinstance(val, dict):
            for cname, cspec in nested.items():
                creq = cspec.get("required", True)
                ctype = cspec.get("type")
                cenum = cspec.get("enum")
                cpath = "$.{}.{}".format(name, cname)
                if cname not in val or val[cname] is None:
                    if creq:
                        warnings.append(("NESTED_FIELD_MISSING", cpath,
                                         "缺少嵌套字段 {}.{}".format(name, cname)))
                elif not type_matches(val[cname], ctype):
                    warnings.append(("NESTED_TYPE_MISMATCH", cpath,
                                     "嵌套字段 {}.{} 期望类型 {}，实际为 {}".format(
                                         name, cname, ctype, type(val[cname]).__name__)))
                elif isinstance(cenum, list) and not strict_enum_match(val[cname], cenum):
                    warnings.append(("NESTED_ENUM_VIOLATION", cpath,
                                     "嵌套字段 {}.{} 值 {!r} 不在允许枚举 {} 中".format(
                                         name, cname, val[cname], cenum)))
            if f.get("nested_allows_extra") is False:
                extras = sorted(k for k in val if k not in nested)
                if extras:
                    warnings.append(("NESTED_EXTRA_FIELD", "$." + name,
                                     "嵌套对象 {} 包含未声明键：{}".format(name, ", ".join(extras))))


def _has_unclosed_fence(val):
    open_char, open_len = None, 0
    for ln in val.splitlines():
        s = ln.lstrip()
        m = re.match(r"^(`{3,}|~{3,})(.*)$", s)
        if not m:
            continue
        marker, rest = m.group(1), m.group(2)
        ch, clen = marker[0], len(marker)
        if open_char is None:
            open_char, open_len = ch, clen
        elif ch == open_char and clen >= open_len and not rest.strip():
            open_char, open_len = None, 0
    return open_char is not None


def check_text_corruption(obj, path="$"):
    problems = []

    def scan(val, cur, key_name=None):
        if isinstance(val, str):
            if "\x00" in val or val.count("\ufffd") >= 3:
                problems.append(("TEXT_CORRUPTION", cur, "包含 NUL 字节或连续替换乱码字符"))
            if key_name in QUOTE_KEYS:
                return
            if _has_unclosed_fence(val):
                problems.append(("TEXT_CORRUPTION", cur, "存在未闭合的 Markdown 代码围栏 ```"))
            opens = re.findall(r"\\begin\{([A-Za-z0-9*]+)\}", val)
            closes = re.findall(r"\\end\{([A-Za-z0-9*]+)\}", val)
            if opens or closes:
                stack = []
                mismatch = False
                for m in re.finditer(r"\\(begin|end)\{([A-Za-z0-9*]+)\}", val):
                    kind, env = m.group(1), m.group(2)
                    if kind == "begin":
                        stack.append(env)
                    else:
                        if not stack or stack[-1] != env:
                            mismatch = True
                            break
                        stack.pop()
                if mismatch or stack:
                    problems.append(("TEXT_CORRUPTION", cur, "存在未闭合或不匹配的 LaTeX 环境标签"))
        elif isinstance(val, dict):
            for k, v in val.items():
                scan(v, "{}.{}".format(cur, k), key_name=k)
        elif isinstance(val, list):
            for i, v in enumerate(val):
                scan(v, "{}[{}]".format(cur, i), key_name=key_name)

    scan(obj, path)
    return problems


def looks_like_deliverable_path(text):
    if not isinstance(text, str):
        return False
    s = text.strip()
    if not s or len(s) > 200 or "\n" in s or " " in s:
        return False
    return s.lower().endswith(DELIVERABLE_EXTS)


def collect_declared_files(result_obj, contract, input_dir=None, output_dir=None):
    declared = []
    if isinstance(result_obj.get("artifacts"), list):
        for idx, item in enumerate(result_obj["artifacts"]):
            if isinstance(item, str) and item.strip():
                declared.append(("$.artifacts[{}]".format(idx), item.strip(), True))
            elif isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
                declared.append(("$.artifacts[{}].path".format(idx), item["path"].strip(), True))

    string_contract_fields = {f["name"] for f in contract.get("fields", []) if f.get("type") == "string"}
    input_hint_words = ("source", "input", "corpus", "manifest")
    for key, val in result_obj.items():
        if key in ("case_id", "status", "status_reason"):
            continue
        is_input_meta = any(w in key.casefold() for w in input_hint_words)
        if isinstance(val, str) and (key in string_contract_fields or key.endswith(("_file", "_path", "_script"))) and looks_like_deliverable_path(val):
            if not is_input_meta:
                declared.append(("$.{}".format(key), val.strip(), False))
        elif isinstance(val, dict) and not is_input_meta and isinstance(val.get("file"), str) and looks_like_deliverable_path(val["file"]):
            declared.append(("$.{}.file".format(key), val["file"].strip(), False))

    filtered = []
    for loc, rel, strict_art in declared:
        if (not strict_art and input_dir is not None and output_dir is not None
                and (input_dir / rel).is_file() and not (output_dir / rel).exists()):
            continue
        filtered.append((loc, rel))
    return filtered


def load_units_index(units_path):
    by_uid, by_para, by_src, pages_by_src = {}, defaultdict(list), defaultdict(list), defaultdict(set)
    paged = False
    with open(str(units_path), encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            try:
                u = json.loads(s)
            except ValueError:
                continue
            text = u.get("text") or ""
            raw_entry = (text, normalize(text), normalize_tight(text))
            sid = str(u.get("source_id")) if u.get("source_id") is not None else None
            if u.get("unit_id"):
                by_uid[str(u["unit_id"])] = raw_entry
            pid = u.get("paragraph_id") or ((u.get("loc") or {}).get("value")
                                          if (u.get("loc") or {}).get("type") == "jats_paragraph" else None)
            if pid is not None:
                by_para[(sid, str(pid))].append(raw_entry)
            if u.get("page") is not None:
                paged = True
                if sid is not None:
                    pages_by_src[sid].add(int(u["page"]))
            if sid is not None:
                by_src[sid].append(raw_entry)
    return {"by_uid": by_uid, "by_para": by_para, "by_src": by_src, "pages_by_src": pages_by_src, "paged": paged}


def closest_snippet(quote, candidates):
    nq = normalize(quote)
    if not nq:
        return None, 0.0
    best, best_r = None, 0.0
    for raw_t, norm_t, _ in candidates:
        if not norm_t:
            continue
        sm = difflib.SequenceMatcher(None, nq, norm_t, autojunk=False)
        m = sm.find_longest_match(0, len(nq), 0, len(norm_t))
        start = max(0, m.b - m.a)
        cand = norm_t[start:start + len(nq) + 16]
        r = difflib.SequenceMatcher(None, nq, cand[:len(nq)]).ratio()
        if r > best_r:
            best_r = r
            clean = " ".join(raw_t.split())
            if clean and len(norm_t) > 0:
                pos = max(0, int(start * len(clean) / len(norm_t)) - 10)
                best = clean[pos:pos + max(len(quote) + 40, 140)][:200]
            else:
                best = cand[:200]
    return best, round(best_r, 3)


def walk_quote_objs(obj, path="$"):
    if isinstance(obj, dict):
        qk = next((k for k in QUOTE_KEYS if isinstance(obj.get(k), str) and obj.get(k).strip()), None)
        if qk:
            yield path, obj, qk
        for k, v in obj.items():
            yield from walk_quote_objs(v, "{}.{}".format(path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_quote_objs(v, "{}[{}]".format(path, i))


def check_quotes_and_locators(targets, units_idx, warnings, warn_meta=None):
    by_uid = units_idx["by_uid"]
    by_para = units_idx["by_para"]
    by_src = units_idx["by_src"]
    pages_by_src = units_idx["pages_by_src"]
    all_entries = [e for lst in by_src.values() for e in lst]

    for fname, doc in targets:
        for path, obj, qk in walk_quote_objs(doc):
            q = obj[qk]
            raw_sid = obj.get("source_id")
            sid = str(raw_sid) if raw_sid is not None else None
            uid = obj.get("unit_id")
            pid = obj.get("paragraph_id")
            page = obj.get("page")

            if page is not None:
                if not units_idx["paged"]:
                    warnings.append(("LOCATOR_OUT_OF_BOUNDS", "{}:{}".format(fname, path),
                                     "非分页语料存在非空 page={}".format(page)))
                elif sid in pages_by_src and isinstance(page, int) and page not in pages_by_src[sid]:
                    warnings.append(("LOCATOR_OUT_OF_BOUNDS", "{}:{}".format(fname, path),
                                     "来源 {} 不存在 page={}".format(sid, page)))

            cands = None
            para_cands = by_para.get((sid, str(pid))) if pid is not None else None
            uid_entry = by_uid.get(str(uid)) if uid is not None else None
            if para_cands is not None and uid_entry is not None:
                if not any(uid_entry[1] == entry[1] for entry in para_cands):
                    warnings.append(("LOCATOR_OUT_OF_BOUNDS", "{}:{}".format(fname, path),
                                     "unit_id={} 与 (source_id={}, paragraph_id={}) 指向不同单元".format(uid, sid, pid)))
                cands = para_cands
            elif para_cands is not None:
                cands = para_cands
            elif uid_entry is not None:
                cands = [uid_entry]
            elif pid is not None or uid is not None:
                warnings.append(("LOCATOR_OUT_OF_BOUNDS", "{}:{}".format(fname, path),
                                 "定位 ({}, paragraph_id={}, unit_id={}) 未在原文单元中找到".format(sid, pid, uid)))
                cands = by_src.get(sid, []) if sid is not None else all_entries
            else:
                cands = by_src.get(sid, []) if sid is not None else all_entries

            nq, tq = normalize(q), normalize_tight(q)
            hit = any(nq in nt or (len(tq) >= 8 and tq in tt) for _, nt, tt in cands)
            if not hit:
                search_pool = cands or (by_src.get(sid, []) if sid is not None else all_entries)
                snip, sim = closest_snippet(q, search_pool)
                msg = "引文未在所指原文命中：{}".format(q[:100])
                if snip:
                    msg += "；最接近原文({:.2f})：{}".format(sim, snip[:140])
                w_idx = len(warnings)
                warnings.append(("QUOTE_NOT_FOUND", "{}:{}".format(fname, path), msg))
                if warn_meta is not None:
                    warn_meta[w_idx] = {
                        "closest_snippet": snip,
                        "similarity": sim,
                        "locator": {"source_id": sid, "paragraph_id": pid, "unit_id": uid, "page": page},
                    }


def inspect_graph_structure(result_obj, graph_obj, warnings):
    sources_of_graphs = []
    if isinstance(graph_obj, dict) and isinstance(graph_obj.get("nodes"), list) and isinstance(graph_obj.get("edges"), list):
        sources_of_graphs.append(("graph.json", graph_obj))
    if isinstance(result_obj.get("nodes"), list) and isinstance(result_obj.get("edges"), list):
        sources_of_graphs.append(("result.json", result_obj))
    elif isinstance(result_obj.get("graph"), dict) and isinstance(result_obj["graph"].get("nodes"), list) and isinstance(result_obj["graph"].get("edges"), list):
        sources_of_graphs.append(("result.json.graph", result_obj["graph"]))

    for label, g in sources_of_graphs:
        node_map = {n["node_id"]: n for n in g["nodes"] if isinstance(n, dict) and isinstance(n.get("node_id"), str) and n["node_id"]}
        linked_ctx = defaultdict(dict)
        for edge in g["edges"]:
            if not isinstance(edge, dict) or edge.get("relation") in ("is_instance_of", "contradicts"):
                continue
            eh, et = edge.get("head"), edge.get("tail")
            if not (isinstance(eh, str) and isinstance(et, str)):
                continue
            for src_id, dst_id in ((eh, et), (et, eh)):
                if src_id in node_map and dst_id in node_map:
                    dst = node_map[dst_id]
                    dtype = str(dst.get("type") or "").casefold()
                    if dst.get("scope") == "instance" and dtype in ("dataset", "site", "task", "metric", "condition"):
                        linked_ctx[src_id].setdefault(dtype, []).append(dst)
        for n in g["nodes"]:
            if not isinstance(n, dict):
                continue
            if n.get("scope") == "instance" and isinstance(n.get("evidence"), list):
                ev_srcs = {e["source_id"] for e in n["evidence"] if isinstance(e, dict) and isinstance(e.get("source_id"), str) and e["source_id"]}
                nsid = n.get("source_id")
                if len(ev_srcs) > 1 or (isinstance(nsid, str) and nsid and ev_srcs and ev_srcs != {nsid}):
                    warnings.append(("SUSPECT_INSTANCE_MERGE", "{}:node:{}".format(label, n.get("node_id")),
                                     "instance 节点引用了多篇或他篇来源证据：{}".format(sorted(ev_srcs))))
        for e in g["edges"]:
            if not isinstance(e, dict):
                continue
            eid = e.get("edge_id")
            h, t = e.get("head"), e.get("tail")
            if not isinstance(h, str) or not isinstance(t, str) or h not in node_map or t not in node_map:
                warnings.append(("DANGLING_EDGE", "{}:edge:{}".format(label, eid),
                                 "悬空边（head={} 或 tail={} 不在节点集中）".format(h, t)))
            elif h == t:
                warnings.append(("SELF_LOOP", "{}:edge:{}".format(label, eid), "边指向节点自身"))
            rel = e.get("relation") or ""
            if isinstance(rel, str) and (len(rel.strip()) > 40 or len(rel.strip().replace("_", " ").split()) > 4):
                warnings.append(("OVERLONG_PREDICATE", "{}:edge:{}".format(label, eid),
                                 "谓词过长：{}".format(rel[:60])))
            conds_raw = e.get("conditions")
            if rel in COMPARISON_RELATIONS and not (isinstance(conds_raw, dict) and conds_raw):
                warnings.append(("COMPARISON_NO_CONDITIONS", "{}:edge:{}".format(label, eid),
                                 "比较/冲突边 {} 缺少非空对象型 conditions".format(rel)))
            if rel == "contradicts" and isinstance(h, str) and isinstance(t, str) and h in node_map and t in node_map:
                conds = conds_raw if isinstance(conds_raw, dict) else {}
                incomp_reason = None
                for ck, cv in conds.items():
                    ck_low = str(ck).casefold()
                    if isinstance(cv, str) and CROSS_SCENARIO_RX.search(cv):
                        if (any(k in ck_low for k in SCENARIO_COND_KEYS)
                                or (ck_low == "metric" and ("different" in cv.casefold() or "不同" in cv))):
                            incomp_reason = "conditions.{}={!r} 疑似对比不同条件/场景而非同条件冲突".format(ck, cv)
                            break
                if not incomp_reason:
                    hn, tn = node_map[h], node_map[t]
                    if (hn.get("scope") == "instance" and tn.get("scope") == "instance"
                            and isinstance(hn.get("source_id"), str) and isinstance(tn.get("source_id"), str)
                            and hn["source_id"] and tn["source_id"]
                            and hn["source_id"] != tn["source_id"]):
                        ha = hn.get("attributes") if isinstance(hn.get("attributes"), dict) else {}
                        ta = tn.get("attributes") if isinstance(tn.get("attributes"), dict) else {}
                        for ck in CONTEXT_KEYS:
                            hv = next((v for k, v in ha.items() if ck in str(k).casefold() and isinstance(v, str)), None)
                            tv = next((v for k, v in ta.items() if ck in str(k).casefold() and isinstance(v, str)), None)
                            if hv and tv and normalize(hv) != normalize(tv):
                                incomp_reason = "两端实例属性 {} 不一致（{} vs {}），疑似不可比场景误建 contradicts".format(ck, hv, tv)
                                break
                        if not incomp_reason:
                            for ctx_t in ("dataset", "site", "task", "metric"):
                                hl = linked_ctx.get(h, {}).get(ctx_t, [])
                                tl = linked_ctx.get(t, {}).get(ctx_t, [])
                                if len(hl) == 1 and len(tl) == 1:
                                    hc, tc = hl[0].get("instance_of"), tl[0].get("instance_of")
                                    if hc and tc and hc == tc:
                                        continue
                                    hlbl, tlbl = str(hl[0].get("label") or ""), str(tl[0].get("label") or "")
                                    if hlbl and tlbl and normalize(hlbl) != normalize(tlbl):
                                        incomp_reason = "两端关联 {} 实例不同（{} vs {}），疑似不可比场景误建 contradicts".format(ctx_t, hlbl, tlbl)
                                        break
                if incomp_reason:
                    warnings.append(("INCOMPARABLE_CONTRADICTS", "{}:edge:{}".format(label, eid), incomp_reason))

        align = g.get("alignment") or result_obj.get("alignment_decisions") or result_obj.get("alignment") or []
        if isinstance(align, list):
            for idx, rec in enumerate(align):
                if not isinstance(rec, dict) or rec.get("decision") != "merge":
                    continue
                target = rec.get("into")
                members = rec.get("nodes") if isinstance(rec.get("nodes"), list) else []
                srcs = {
                    node_map[m].get("source_id")
                    for m in members
                    if isinstance(m, str) and m in node_map and node_map[m].get("scope") == "instance"
                    and isinstance(node_map[m].get("source_id"), str)
                }
                if (len(srcs) > 1 and isinstance(target, str) and target in node_map
                        and node_map[target].get("scope") != "concept"):
                    warnings.append(("SUSPECT_INSTANCE_MERGE", "{}:alignment[{}]".format(label, idx),
                                     "不同来源实例并入了非 concept 节点 {}".format(target)))


def check_replay_and_previews(output_dir, warnings):
    runner = output_dir / "run_queries.sh"
    if runner.is_file():
        trusted_query = Path(HERE) / "kg_query.py"
        g_path = output_dir / "graph.json"
        q_path = output_dir / "queries.json"
        r_path = output_dir / "queries_results.json"
        if not (g_path.is_file() and q_path.is_file() and r_path.is_file()):
            warnings.append(("REPLAY_INCONSISTENT", str(runner.name),
                             "存在 run_queries.sh 但缺少 graph.json / queries.json / queries_results.json"))
        else:
            try:
                with tempfile.TemporaryDirectory(prefix="kg_check_replay_") as tmp_dir:
                    out_tmp = Path(tmp_dir) / "rerun.json"
                    env = dict(os.environ, TMPDIR=tmp_dir, PYTHONDONTWRITEBYTECODE="1")
                    proc = subprocess.run(
                        [sys.executable, str(trusted_query), "--graph", str(g_path),
                         "--queries", str(q_path), "--out", str(out_tmp), "--expect", str(r_path)],
                        cwd=tmp_dir, env=env, capture_output=True, text=True, timeout=60,
                    )
                    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
                    if proc.returncode != 0 or "重放一致" not in out:
                        warnings.append(("REPLAY_INCONSISTENT", str(runner.name),
                                         "离线查询重放未通过：{}".format(" ".join(out.split())[:160])))
            except subprocess.TimeoutExpired:
                warnings.append(("REPLAY_INCONSISTENT", str(runner.name), "离线查询重放超时（60s）"))

    has_graph_artifact = any((output_dir / name).is_file() for name in ("graph.json", "graph.dot", "graph.svg"))
    if has_graph_artifact:
        pdf_ok = False
        png_ok = False
        pdf_p = output_dir / "graph.pdf"
        png_p = output_dir / "graph.png"
        if pdf_p.is_file() and pdf_p.stat().st_size >= 100:
            with pdf_p.open("rb") as f:
                pdf_ok = f.read(5) == b"%PDF-"
        if png_p.is_file() and png_p.stat().st_size >= 60:
            with png_p.open("rb") as f:
                png_ok = f.read(8) == b"\x89PNG\r\n\x1a\n"
        if not (pdf_ok or png_ok):
            warnings.append(("PREVIEW_MISSING", str(output_dir),
                             "输出目录存在图谱文件但缺少有效的 graph.pdf / graph.png 预览"))


def run_check(args):
    result_path = args.result.resolve()
    output_dir = (args.output or result_path.parent).resolve()
    input_dir = args.input.resolve()
    work_dir = args.work.resolve()

    if args.report is not None:
        rep_resolved = args.report.resolve()
        same_as_result = (rep_resolved == result_path or (
            rep_resolved.exists() and result_path.exists() and os.path.samefile(str(rep_resolved), str(result_path))
        ))
        if same_as_result or is_within_dir(rep_resolved, output_dir):
            print("kg_check: --report 不得写入 --output 目录或覆盖 result.json", file=sys.stderr)
            return 1

    errors = []
    warnings = []
    warn_meta = {}
    contract, expected_cid = load_contract_and_case_id(input_dir, work_dir)

    result_obj = None
    if not result_path.is_file():
        errors.append(("BAD_JSON", str(result_path), "result.json 不存在"))
    else:
        try:
            result_obj = strict_json_loads(read_text(result_path))
            if not isinstance(result_obj, dict):
                errors.append(("BAD_JSON", "$", "result.json 顶层必须是 JSON 对象"))
                result_obj = None
        except Exception as exc:
            errors.append(("BAD_JSON", str(result_path), "严格 JSON 解析失败：{}".format(exc)))

    if result_obj is not None:
        actual_cid = result_obj.get("case_id")
        if expected_cid:
            if not actual_cid:
                errors.append(("CASE_ID_MISSING", "$.case_id", "缺少 case_id（期望：{}）".format(expected_cid)))
            elif str(actual_cid) != str(expected_cid):
                errors.append(("CASE_ID_MISMATCH", "$.case_id",
                               "case_id={} 与输入期望 {} 不符".format(actual_cid, expected_cid)))
        elif "case_id" not in result_obj or not result_obj.get("case_id"):
            errors.append(("CASE_ID_MISSING", "$.case_id", "缺少 case_id"))

        top_fields = [f for f in contract.get("fields", []) if f.get("depth", 1) <= 1 and "." not in f["name"]]
        dotted_roots = {f["name"].split(".", 1)[0] for f in contract.get("fields", []) if "." in f["name"]}
        contract_names = {f["name"] for f in top_fields} | dotted_roots
        for f in top_fields:
            name = f["name"]
            req = f.get("required", True)
            expected_type = f.get("type")
            enum_vals = f.get("enum")
            if name not in result_obj or result_obj[name] is None:
                if req:
                    errors.append(("REQUIRED_FIELD_MISSING", "$." + name, "缺少必填契约字段 {}".format(name)))
            elif not type_matches(result_obj[name], expected_type):
                errors.append(("TYPE_MISMATCH", "$." + name,
                               "字段 {} 期望类型 {}，实际为 {}".format(name, expected_type, type(result_obj[name]).__name__)))
            elif isinstance(enum_vals, list) and not strict_enum_match(result_obj[name], enum_vals):
                errors.append(("ENUM_VIOLATION", "$." + name,
                               "字段 {} 值 {!r} 违背契约枚举 {}".format(name, result_obj[name], enum_vals)))

        if not contract.get("allows_extra", True):
            allowed = contract_names | {"case_id"}
            extras = sorted(k for k in result_obj if k not in allowed)
            if extras:
                errors.append(("EXTRA_FIELD_FORBIDDEN", "$",
                               "契约禁止额外字段（additionalProperties=false）：{}".format(", ".join(extras))))

        for loc, rel in collect_declared_files(result_obj, contract, input_dir=input_dir, output_dir=output_dir):
            try:
                target = (output_dir / rel).resolve()
            except (OSError, ValueError) as exc:
                errors.append(("DECLARED_FILE_ESCAPE", loc, "声明的交付文件路径非法（{}）：{}".format(rel, exc)))
                continue
            if os.path.isabs(rel) or not is_within_dir(target, output_dir):
                errors.append(("DECLARED_FILE_ESCAPE", loc, "声明的交付文件路径逃出输出目录：{}".format(rel)))
            elif not target.is_file():
                errors.append(("DECLARED_FILE_MISSING", loc, "声明的交付文件不存在：{}".format(rel)))
            elif target.stat().st_size == 0:
                errors.append(("DECLARED_FILE_EMPTY", loc, "声明的交付文件为空（0 字节）：{}".format(rel)))

        for code, path, msg in check_text_corruption(result_obj):
            errors.append((code, path, msg))

        # Tier 2: depth > 1 nested fields & scientific advisories (NEVER cause exit 1)
        check_nested_contract_fields(result_obj, contract, warnings)

        # Tier 2 scientific advisories
        graph_obj = None
        graph_path = args.graph or (output_dir / "graph.json")
        if graph_path and graph_path.is_file():
            try:
                graph_obj = strict_json_loads(read_text(graph_path))
            except Exception as exc:
                warnings.append(("GRAPH_JSON_INVALID", str(graph_path.name), "graph.json 严格解析警告：{}".format(exc)))
                graph_obj = None

        inspect_graph_structure(result_obj, graph_obj, warnings)

        units_path = args.units or (work_dir / "units.jsonl")
        if units_path and units_path.is_file():
            units_idx = load_units_index(units_path)
            targets = [("result.json", result_obj)]
            if graph_obj is not None:
                targets.append(("graph.json", graph_obj))
            check_quotes_and_locators(targets, units_idx, warnings, warn_meta=warn_meta)

        check_replay_and_previews(output_dir, warnings)

    print("ERRORS (hard blockers): {}".format(len(errors)))
    for code, path, msg in errors[:15]:
        print("  [ERROR] {} {} :: {}".format(code, path, msg))
    print("WARNINGS (scientific advisory): {}".format(len(warnings)))
    for code, path, msg in warnings[:15]:
        print("  [WARN]  {} {} :: {}".format(code, path, msg))
    exit_code = 1 if errors else 0
    print("EXIT: {}".format(exit_code))

    if args.report is not None:
        warn_rows = []
        for idx, (c, p, m) in enumerate(warnings):
            item = {"code": c, "path": p, "message": m}
            if idx in warn_meta:
                item.update(warn_meta[idx])
            warn_rows.append(item)
        rep = {
            "ok": not errors,
            "exit_code": exit_code,
            "errors": [{"code": c, "path": p, "message": m} for c, p, m in errors],
            "warnings": warn_rows,
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(rep, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        with tempfile.NamedTemporaryFile(dir=str(args.report.parent), mode="w", encoding="utf-8",
                                         newline="\n", delete=False) as tf:
            tmp_rep = tf.name
            try:
                tf.write(payload)
                tf.close()
                os.replace(tmp_rep, str(args.report))
            finally:
                if os.path.exists(tmp_rep):
                    os.unlink(tmp_rep)
    return exit_code


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--result", type=Path, default=Path(env_dir("CASE_OUTPUT_DIR", "/app/output")) / "result.json")
    ap.add_argument("--input", type=Path, default=Path(env_dir("CASE_INPUT_DIR", "/input")))
    ap.add_argument("--work", type=Path, default=Path(env_dir("CASE_WORK_DIR", "/app/work")))
    ap.add_argument("--output", type=Path, default=None)
    ap.add_argument("--units", type=Path, default=None)
    ap.add_argument("--graph", type=Path, default=None)
    ap.add_argument("--report", type=Path, default=None, help="可选只读报告路径（必须在 --output 之外）")
    args = ap.parse_args()
    return run_check(args)


if __name__ == "__main__":
    sys.exit(main())
