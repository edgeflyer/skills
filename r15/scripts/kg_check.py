#!/usr/bin/env python3
"""Strictly read-only layered gatekeeper for result.json and delivered KG artifacts.

NEVER creates, modifies, overwrites, or deletes result.json or anything inside --output.
Exit code:
  1 = Hard blockers found (ERRORS: invalid JSON, case_id mismatch, missing/wrong-type contract field,
      extra field under strict contract, missing/empty declared output file, or text corruption)
  0 = All hard contract checks passed (scientific advisory WARNINGS, if any, are printed cleanly)
"""

import argparse
from collections import defaultdict
import difflib
import json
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
    if not contract.get("found") and (work_dir / "ingest_meta.json").is_file():
        try:
            meta = json.loads(read_text(work_dir / "ingest_meta.json"))
            if isinstance(meta.get("contract"), dict):
                contract = meta["contract"]
        except Exception:
            pass
    cid = case_id_from(case_obj, task_md)
    if cid is None and (work_dir / "ingest_meta.json").is_file():
        try:
            cid = json.loads(read_text(work_dir / "ingest_meta.json")).get("case_id")
        except Exception:
            pass
    return contract, cid


# ---------- Tier 1 & Tier 2 checks ----------

def type_matches(value, expected):
    if expected is None or expected == "":
        return value is not None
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


def check_text_corruption(obj, path="$"):
    problems = []

    def scan(val, cur, key_name=None):
        if isinstance(val, str):
            if "\x00" in val or val.count("\ufffd") >= 3:
                problems.append(("TEXT_CORRUPTION", cur, "包含 NUL 字节或连续替换乱码字符"))
            if key_name in QUOTE_KEYS:
                return
            fence_lines = [ln for ln in val.splitlines() if ln.lstrip().startswith("```")]
            if len(fence_lines) % 2 == 1:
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
    for raw_t, norm_t, _ in candidates[:200]:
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


def check_quotes_and_locators(targets, units_idx, warnings):
    by_uid = units_idx["by_uid"]
    by_para = units_idx["by_para"]
    by_src = units_idx["by_src"]
    pages_by_src = units_idx["pages_by_src"]
    all_entries = [e for lst in by_src.values() for e in lst]

    for fname, doc in targets:
        for path, obj, qk in walk_quote_objs(doc):
            q = obj[qk]
            sid = str(obj["source_id"]) if obj.get("source_id") is not None else None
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
            if pid is not None and (sid, str(pid)) in by_para:
                cands = by_para[(sid, str(pid))]
            elif uid is not None and str(uid) in by_uid:
                cands = [by_uid[str(uid)]]
            elif pid is not None or uid is not None:
                warnings.append(("LOCATOR_OUT_OF_BOUNDS", "{}:{}".format(fname, path),
                                 "定位 ({}, paragraph_id={}, unit_id={}) 未在原文单元中找到".format(sid, pid, uid)))
                cands = by_src.get(sid) or all_entries
            else:
                cands = by_src.get(sid) or all_entries

            nq, tq = normalize(q), normalize_tight(q)
            hit = any(nq in nt or (len(tq) >= 8 and tq in tt) for _, nt, tt in cands)
            if not hit:
                snip, sim = closest_snippet(q, cands)
                msg = "引文未在所指原文命中：{}".format(q[:100])
                if snip:
                    msg += "；最接近原文({:.2f})：{}".format(sim, snip[:140])
                warnings.append(("QUOTE_NOT_FOUND", "{}:{}".format(fname, path), msg))


def inspect_graph_structure(result_obj, graph_obj, warnings):
    sources_of_graphs = []
    if isinstance(graph_obj, dict) and isinstance(graph_obj.get("nodes"), list) and isinstance(graph_obj.get("edges"), list):
        sources_of_graphs.append(("graph.json", graph_obj))
    if isinstance(result_obj.get("nodes"), list) and isinstance(result_obj.get("edges"), list):
        sources_of_graphs.append(("result.json", result_obj))
    elif isinstance(result_obj.get("graph"), dict) and isinstance(result_obj["graph"].get("nodes"), list) and isinstance(result_obj["graph"].get("edges"), list):
        sources_of_graphs.append(("result.json.graph", result_obj["graph"]))

    for label, g in sources_of_graphs:
        node_map = {n.get("node_id"): n for n in g["nodes"] if isinstance(n, dict) and n.get("node_id")}
        for n in g["nodes"]:
            if not isinstance(n, dict):
                continue
            if n.get("scope") == "instance" and isinstance(n.get("evidence"), list):
                ev_srcs = {e.get("source_id") for e in n["evidence"] if isinstance(e, dict) and e.get("source_id")}
                if len(ev_srcs) > 1 or (n.get("source_id") and ev_srcs and ev_srcs != {n["source_id"]}):
                    warnings.append(("SUSPECT_INSTANCE_MERGE", "{}:node:{}".format(label, n.get("node_id")),
                                     "instance 节点引用了多篇或他篇来源证据：{}".format(sorted(ev_srcs))))
        for e in g["edges"]:
            if not isinstance(e, dict):
                continue
            eid = e.get("edge_id")
            h, t = e.get("head"), e.get("tail")
            if h not in node_map or t not in node_map:
                warnings.append(("DANGLING_EDGE", "{}:edge:{}".format(label, eid),
                                 "悬空边（head={} 或 tail={} 不在节点集中）".format(h, t)))
            elif h == t:
                warnings.append(("SELF_LOOP", "{}:edge:{}".format(label, eid), "边指向节点自身"))
            rel = e.get("relation") or ""
            if isinstance(rel, str) and (len(rel) > 40 or len(rel.split()) > 4):
                warnings.append(("OVERLONG_PREDICATE", "{}:edge:{}".format(label, eid),
                                 "谓词过长：{}".format(rel[:60])))
            if rel in COMPARISON_RELATIONS and not e.get("conditions"):
                warnings.append(("COMPARISON_NO_CONDITIONS", "{}:edge:{}".format(label, eid),
                                 "比较/冲突边 {} 缺少 conditions".format(rel)))

        align = g.get("alignment") or result_obj.get("alignment_decisions") or result_obj.get("alignment") or []
        if isinstance(align, list):
            for idx, rec in enumerate(align):
                if not isinstance(rec, dict) or rec.get("decision") != "merge":
                    continue
                target = rec.get("into")
                members = rec.get("nodes") if isinstance(rec.get("nodes"), list) else []
                srcs = {node_map[m].get("source_id") for m in members if m in node_map and node_map[m].get("scope") == "instance"}
                if len(srcs) > 1 and target in node_map and node_map[target].get("scope") != "concept":
                    warnings.append(("SUSPECT_INSTANCE_MERGE", "{}:alignment[{}]".format(label, idx),
                                     "不同来源实例并入了非 concept 节点 {}".format(target)))


def check_replay_and_previews(output_dir, warnings):
    runner = output_dir / "run_queries.sh"
    if runner.is_file():
        with tempfile.TemporaryDirectory(prefix="kg_check_replay_") as tmp_dir:
            env = dict(os.environ, TMPDIR=tmp_dir, PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.run(["sh", runner.name], cwd=str(output_dir), env=env,
                                  capture_output=True, text=True, timeout=60)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if proc.returncode != 0 or "重放一致" not in out:
                warnings.append(("REPLAY_INCONSISTENT", str(runner.name),
                                 "离线查询重放未通过：{}".format(" ".join(out.split())[:160])))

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
        if rep_resolved == result_path or output_dir in rep_resolved.parents:
            print("kg_check: --report 不得写入 --output 目录或覆盖 result.json", file=sys.stderr)
            return 1

    errors = []
    warnings = []
    contract, expected_cid = load_contract_and_case_id(input_dir, work_dir)

    result_obj = None
    if not result_path.is_file():
        errors.append(("BAD_JSON", str(result_path), "result.json 不存在"))
    else:
        try:
            result_obj = json.loads(read_text(result_path))
            if not isinstance(result_obj, dict):
                errors.append(("BAD_JSON", "$", "result.json 顶层必须是 JSON 对象"))
                result_obj = None
        except Exception as exc:
            errors.append(("BAD_JSON", str(result_path), "JSON 解析失败：{}".format(exc)))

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

        contract_names = {f["name"] for f in contract.get("fields", [])}
        for f in contract.get("fields", []):
            name = f["name"]
            req = f.get("required", True)
            expected_type = f.get("type")
            if name not in result_obj or result_obj[name] is None:
                if req:
                    errors.append(("REQUIRED_FIELD_MISSING", "$." + name, "缺少必填契约字段 {}".format(name)))
            elif not type_matches(result_obj[name], expected_type):
                errors.append(("TYPE_MISMATCH", "$." + name,
                               "字段 {} 期望类型 {}，实际为 {}".format(name, expected_type, type(result_obj[name]).__name__)))

        if not contract.get("allows_extra", True):
            allowed = contract_names | {"case_id"}
            extras = sorted(k for k in result_obj if k not in allowed)
            if extras:
                errors.append(("EXTRA_FIELD_FORBIDDEN", "$",
                               "契约禁止额外字段（additionalProperties=false）：{}".format(", ".join(extras))))

        for loc, rel in collect_declared_files(result_obj, contract, input_dir=input_dir, output_dir=output_dir):
            target = (output_dir / rel).resolve()
            if not target.is_file():
                errors.append(("DECLARED_FILE_MISSING", loc, "声明的交付文件不存在：{}".format(rel)))
            elif target.stat().st_size == 0:
                errors.append(("DECLARED_FILE_EMPTY", loc, "声明的交付文件为空（0 字节）：{}".format(rel)))

        for code, path, msg in check_text_corruption(result_obj):
            errors.append((code, path, msg))

        # Tier 2 scientific advisories
        graph_obj = None
        graph_path = args.graph or (output_dir / "graph.json")
        if graph_path and graph_path.is_file():
            try:
                graph_obj = json.loads(read_text(graph_path))
            except Exception:
                graph_obj = None

        inspect_graph_structure(result_obj, graph_obj, warnings)

        units_path = args.units or (work_dir / "units.jsonl")
        if units_path and units_path.is_file():
            units_idx = load_units_index(units_path)
            targets = [("result.json", result_obj)]
            if graph_obj is not None:
                targets.append(("graph.json", graph_obj))
            check_quotes_and_locators(targets, units_idx, warnings)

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
        rep = {
            "ok": not errors,
            "exit_code": exit_code,
            "errors": [{"code": c, "path": p, "message": m} for c, p, m in errors],
            "warnings": [{"code": c, "path": p, "message": m} for c, p, m in warnings],
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with open(str(args.report), "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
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
