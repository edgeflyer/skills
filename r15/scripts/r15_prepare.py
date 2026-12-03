#!/usr/bin/env python3
"""r15 第 1 步（一次调用）：盘点输入、列契约、建语料索引、核验来源，把来源核验写进 result.json。

合并 probe.py + 打印 task.md + kg_corpus.py（有 corpus-manifest.json 时）/ source_index.py（PDF、Markdown、
JSON/XML 等没有 manifest 的多文件语料）。兼容多文件混合输入：
- 有 manifest：按组织方段落 ID 逐篇建索引（manifest 的 id 分 source_id，逐篇文件为准，根级元数据只属第一篇）；
  某篇没有段落但有 PDF/文本文件时自动用 source_index 补建（证据用 unit_id + 真实页码）。
- 无 manifest：每个 PDF/MD/JSON/XML 文件各成一个来源，证据用 unit_id（PDF 再加真实 page）。
只做机械步骤：不抽实体、不判断对齐，模型照常读原文。可重复运行。

用法：python3 r15_prepare.py [--input /input] [--work /app/work] [--output /app/output] [--task-chars 6000]

产出（$W = /app/work）：
  probe.json  units.jsonl  sources.json  source_audit.json  checks/kg_corpus.json 或 checks/source_index.json
  nodes.jsonl、edges.jsonl、alignment.json 的空白起点（已存在就不覆盖）
  /app/output/result.json：status=partial（进行中）、契约里的来源核验字段（默认 source_audit，精简版，全文见 source_audit.json）、
    uncertainty.conflicts（哈希不符、DOI 冲突、出版方 XML 文本不一致）、uncertainty.material_missing（某篇无段落）
stdout：契约字段清单（标出 r15_finish 写入与需要 result_tool.py set 补写的字段）、每篇一行来源结论、冲突提示、逐篇阅读命令。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# 提交包里是 scripts/common/；仓库里是根目录的 common/
COMMON = next((d for d in (os.path.join(HERE, "common"), os.path.join(os.path.dirname(os.path.dirname(HERE)), "common"))
               if os.path.isdir(d)), os.path.join(HERE, "common"))
sys.path.insert(0, HERE)

# 本 Skill 写入 result.json 的五类主结果 → 契约里可能的字段名（按优先级）
ROLE_NAMES = {
    "nodes": ("nodes", "entities", "graph_nodes", "node_list"),
    "edges": ("edges", "relations", "relationships", "graph_edges", "triples", "edge_list"),
    "alignment": ("alignment_decisions", "alignment", "entity_alignment", "alignments", "merge_decisions",
                  "normalization", "entity_normalization"),
    "queries": ("queries", "query_results", "queries_results", "graph_queries", "query_log"),
    "source_audit": ("source_audit", "source_verification", "provenance_audit", "source_check", "sources_audit",
                     "source_provenance", "corpus_audit"),
}
ROLE_HINTS = {"nodes": ("node", "entit"), "edges": ("edge", "relation"), "alignment": ("align", "normaliz", "merge"),
              "queries": ("quer",), "source_audit": ("audit", "verif", "provenance")}
UNSTRUCTURED = (".pdf", ".md", ".markdown", ".txt", ".docx", ".html", ".htm", ".tex")
SKIP_FILES = ("case.json", "task.md", "resources.yaml", "resources.yml")


def env_dir(name, default):
    return os.environ.get(name) or default


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return default


def save_json(path, value):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def contract_fields(work):
    probe = load_json(os.path.join(work, "probe.json"), {}) or {}
    return (probe.get("contract") or {}).get("fields") or [], probe


def resolve_fields(fields, overrides=None):
    """role -> result.json 字段名：契约里有同义字段就用契约原名，否则用默认名。"""
    names = {f.get("name"): f for f in fields if isinstance(f, dict) and f.get("name")}
    used, out = set(), {}
    for role, candidates in ROLE_NAMES.items():
        if overrides and overrides.get(role):
            out[role] = overrides[role]
            used.add(out[role])
            continue
        hit = next((c for c in candidates if c in names and c not in used), None)
        if hit is None:
            hit = next((n for n in names if n not in used and n not in ("case_id", "status", "uncertainty")
                        and any(h in n.casefold() for h in ROLE_HINTS[role])), None)
        out[role] = hit or candidates[0]
        used.add(out[role])
    return out


def parse_map(text):
    pairs = {}
    for part in (text or "").split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip() in ROLE_NAMES and value.strip():
                pairs[key.strip()] = value.strip()
    return pairs


def compact_source_audit(audit):
    """result.json 里的来源核验：每篇身份、哈希、出版方 XML / 汇总索引比对计数和一句结论；全文在 source_audit.json。"""
    if not isinstance(audit, dict):
        return audit
    out = {k: audit.get(k) for k in ("manifest", "corpus_id", "locator_rule") if audit.get(k) is not None}
    agg = audit.get("aggregate_index")
    if isinstance(agg, dict):
        out["aggregate_index"] = {k: v for k, v in agg.items() if k in (
            "file", "root_doi", "root_metadata_belongs_to", "root_doi_matches_first_source",
            "paragraphs_by_source", "paragraphs_without_source", "parse_error") and v not in (None, {}, [])}
    rows = []
    for src in audit.get("sources") or []:
        if not isinstance(src, dict):
            continue
        authors = src.get("authors")
        if isinstance(authors, list) and len(authors) > 4:
            authors = authors[:4] + ["等 %d 人" % len(authors)]
        row = {"source_id": src.get("source_id"), "doi": src.get("doi"), "title": src.get("title"),
               "authors": authors, "license": src.get("license"), "evidence_file": src.get("evidence_file"),
               "paragraphs": src.get("paragraphs")}
        h = src.get("hash")
        if isinstance(h, dict):
            row["hash"] = {"status": h.get("status"), "expected": (h.get("expected") or "")[:16] or None,
                           "actual": (h.get("actual") or "")[:16] or None}
        ident = src.get("identity")
        if isinstance(ident, dict):
            row["identity"] = {"status": ident.get("status"), "manifest_doi": ident.get("manifest_doi")}
        xml = src.get("publisher_xml")
        if isinstance(xml, dict):
            row["publisher_xml"] = {"files": xml.get("files"), "same_id": xml.get("same_id"),
                                    "text_equal": xml.get("text_equal"),
                                    "text_differ": (xml.get("text_differ") or [])[:8],
                                    "xml_only": len(xml.get("xml_only") or []), "json_only": len(xml.get("json_only") or [])}
        agg_src = src.get("aggregate_index")
        if isinstance(agg_src, dict):
            row["aggregate_index"] = {"paragraphs": agg_src.get("paragraphs"), "text_equal": agg_src.get("text_equal"),
                                      "text_differ": (agg_src.get("text_differ") or [])[:8],
                                      "only_in_index": len(agg_src.get("only_in_index") or [])}
        for key in ("pdf_units", "pages", "file", "sha256"):
            if src.get(key) is not None:
                row[key] = src[key][:16] if key == "sha256" else src[key]
        row["assessment"] = src.get("assessment")
        rows.append({k: v for k, v in row.items() if v is not None})
    out["sources"] = rows
    if audit.get("issues"):
        out["issues"] = audit["issues"]
    out["full_file"] = "source_audit.json"
    return out


def add_note(result, kind, note, where):
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        unc = {}
    items = unc.setdefault(kind, [])
    if not any(isinstance(x, dict) and x.get("note") == note for x in items):
        items.append({"note": note, "where": where})
    result["uncertainty"] = unc


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_source_index(files, out_units, out_sources, input_dir=None):
    cmd = [sys.executable, os.path.join(COMMON, "source_index.py")]
    cmd += files if files else ["--input", input_dir, "--skip", ",".join(SKIP_FILES)]
    cmd += ["--out", out_units, "--sources", out_sources]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    lines = (p.stdout or "").strip().splitlines()
    for line in lines[:12]:
        print("  " + line)
    if p.returncode != 0:
        print("  source_index 失败：%s" % " ".join((p.stderr or "").split())[:300])
    return p.returncode == 0


def read_jsonl(path):
    rows = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    return rows


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def unstructured_files(input_dir):
    out = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(files):
            if name in SKIP_FILES or name.startswith("."):
                continue
            if os.path.splitext(name)[1].lower() in UNSTRUCTURED:
                out.append(os.path.join(root, name))
    return out


def manifest_corpus(input_dir, work, issues_out):
    """有 corpus-manifest.json：用 kg_corpus 按组织方段落 ID 建索引；没有段落的那篇再用 PDF/文本补。"""
    import kg_corpus
    args = argparse.Namespace(input_dir=Path(input_dir), out_units=Path(work, "units.jsonl"),
                              out_sources=Path(work, "sources.json"), report=Path(work, "checks", "kg_corpus.json"),
                              out_audit=Path(work, "source_audit.json"))
    kg_corpus.build_corpus(args)
    sources = load_json(os.path.join(work, "sources.json"), []) or []
    audit = load_json(os.path.join(work, "source_audit.json"), {}) or {}
    empty = [s["source_id"] for s in sources if not s.get("paragraphs")]
    loose = unstructured_files(input_dir)
    if not loose:
        return "paragraph_id"
    if not empty:
        print("另有非结构化文件 %s：各篇已有组织方段落 ID，证据一律用段落 ID（不用页码）"
              % "、".join(os.path.basename(p) for p in loose[:5]))
        return "paragraph_id"
    # 把 PDF/文本文件归到没有段落的那篇：manifest 里点名了文件名，或文件名里含 source_id
    manifest = load_json(os.path.join(input_dir, "corpus-manifest.json"), {})
    try:
        entries = kg_corpus.manifest_entries(manifest)
    except Exception:
        entries = []
    named = {}
    for entry, src in zip(entries, sources):
        for name in kg_corpus.file_names(entry):
            named.setdefault(os.path.basename(name), src["source_id"])
    owner = {}
    for path in loose:
        sid = named.get(os.path.basename(path))
        if sid is None:
            sid = next((s for s in empty if s.casefold() in os.path.basename(path).casefold()), None)
        if sid in empty:
            owner[path] = sid
    if not owner:
        print("!! %s 没有可用段落，且找不到属于它的 PDF/文本文件" % "、".join(empty))
        return "paragraph_id"
    extra_units = os.path.join(work, "units_pdf.jsonl")
    extra_sources = os.path.join(work, "sources_pdf.json")
    print("用 source_index 补建 %s 的原文单元（证据用 unit_id + 真实页码）：" % "、".join(sorted(set(owner.values()))))
    if not run_source_index(sorted(owner), extra_units, extra_sources):
        return "paragraph_id"
    units = read_jsonl(os.path.join(work, "units.jsonl"))
    added = read_jsonl(extra_units)
    by_file = {os.path.abspath(p): sid for p, sid in owner.items()}
    counts = {}
    for unit in added:
        sid = by_file.get(os.path.abspath(unit.get("source_file") or ""))
        if sid is None:
            continue
        old_sid = unit.get("source_id")
        uid = unit.get("unit_id")
        if isinstance(old_sid, str) and isinstance(uid, str) and uid.startswith(old_sid + "-"):
            unit["unit_id"] = sid + uid[len(old_sid):]  # 来源改名后 unit_id 前缀跟着改
        unit["source_id"] = sid
        unit["order"] = len(units)
        units.append(unit)
        counts[sid] = counts.get(sid, 0) + 1
    write_jsonl(os.path.join(work, "units.jsonl"), units)
    os.remove(extra_units)
    for s in sources:
        if s["source_id"] in counts:
            s["paragraphs"] = counts[s["source_id"]]
            s["files"] = (s.get("files") or []) + [os.path.relpath(p, input_dir) for p, i in owner.items()
                                                    if i == s["source_id"]]
    save_json(os.path.join(work, "sources.json"), sources)
    for row in audit.get("sources") or []:
        if row.get("source_id") in counts:
            row["pdf_units"] = counts[row["source_id"]]
            row["assessment"] = (row.get("assessment") or "") + "；正文取自 PDF/文本（%d 个单元，证据用 unit_id + 页码）" \
                % counts[row["source_id"]]
    audit["locator_rule"] = "有组织方段落 ID 的篇用 paragraph_id（page 为 null）；只有 PDF/文本的篇用 unit_id + 真实页码"
    save_json(os.path.join(work, "source_audit.json"), audit)
    rep = load_json(os.path.join(work, "checks", "kg_corpus.json"), {})
    if isinstance(rep, dict) and isinstance(rep.get("counts"), dict):
        rep["counts"]["units"] = len(units)
        rep["counts"]["by_source"] = {s["source_id"]: s.get("paragraphs", 0) for s in sources}
        save_json(os.path.join(work, "checks", "kg_corpus.json"), rep)
    issues_out.append("pdf_supplement")
    return "mixed"


def plain_corpus(input_dir, work):
    """没有 manifest：PDF、Markdown、JSON、XML 等交给 source_index（证据用 unit_id，PDF 有真实页码）。"""
    print("没有 corpus-manifest.json：用 source_index 建原文单元")
    ok = run_source_index(None, os.path.join(work, "units.jsonl"), os.path.join(work, "sources.json"), input_dir)
    sources = load_json(os.path.join(work, "sources.json"), []) or []
    units = read_jsonl(os.path.join(work, "units.jsonl"))
    rows, issues = [], []
    for s in sources:
        sid = s.get("source_id")
        mine = [u for u in units if u.get("source_id") == sid]
        pages = sorted({u.get("page") for u in mine if u.get("page") is not None})
        path = s.get("file")
        digest = sha256(path) if path and os.path.isfile(path) else None
        text = "%s：%d 个原文单元%s" % (os.path.basename(path or "?"), len(mine),
                                    "，第 %s–%s 页" % (pages[0], pages[-1]) if pages else "")
        if not mine:
            text += "；无法解析（无文字层或格式不支持），本篇不建图"
            issues.append({"severity": "warn", "code": "SOURCE_EMPTY", "message": "无可用原文单元",
                           "where": {"source_id": sid}})
        rows.append({"source_id": sid, "file": os.path.relpath(path, input_dir) if path else None,
                     "sha256": digest, "paragraphs": len(mine), "pages": len(pages) or None,
                     "hash": {"status": "not_declared"}, "assessment": text})
    audit = {"manifest": None, "locator_rule": "证据用 unit_id；PDF 来源同时写真实页码 page，JSON/XML/文本来源 page 为 null",
             "sources": rows, "issues": sorted({i["code"] for i in issues})}
    save_json(os.path.join(work, "source_audit.json"), audit)
    save_json(os.path.join(work, "checks", "source_index.json"),
              {"script": "source_index", "ok": ok and bool(units), "counts": {"sources": len(sources), "units": len(units)},
               "issues": issues})
    for row in rows:
        print("来源 %s：%s" % (row["source_id"], row["assessment"]))
    return "unit_id"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--task-chars", type=int, default=6000, help="task.md 最多打印的字符数")
    ap.add_argument("--field-map", default="", help="role=契约字段，如 source_audit=provenance_check（一般不用，自动映射）")
    a = ap.parse_args()
    os.makedirs(os.path.join(a.work, "checks"), exist_ok=True)
    os.makedirs(a.output, exist_ok=True)

    # 1. probe：输入清单、契约、result.json 骨架
    print("== 1/4 盘点输入（probe）==")
    p = subprocess.run([sys.executable, os.path.join(COMMON, "probe.py"), "--input", a.input, "--work", a.work,
                        "--output", a.output], capture_output=True, text=True, timeout=120)
    print((p.stdout or "").strip())
    if p.returncode != 0:
        print("!! probe 失败：%s" % " ".join((p.stderr or "").split())[:300])
    fields, probe = contract_fields(a.work)

    # 2. task.md 全文
    task = probe.get("task_md") or (os.path.join(a.input, "task.md") if os.path.isfile(os.path.join(a.input, "task.md"))
                                    else None)
    print("\n== 2/4 task.md ==")
    if task and os.path.isfile(task):
        text = open(task, encoding="utf-8", errors="replace").read()
        print(text[:a.task_chars] + ("\n……（截断，共 %d 字）" % len(text) if len(text) > a.task_chars else ""))
    else:
        print("（没有 task.md）")

    # 3. 语料索引 + 来源核验
    print("\n== 3/4 语料索引与来源核验 ==")
    notes = []
    mode = None
    if os.path.isfile(os.path.join(a.input, "corpus-manifest.json")):
        try:
            mode = manifest_corpus(a.input, a.work, notes)
        except Exception as exc:
            print("!! kg_corpus 失败（%s），改用 source_index" % " ".join(str(exc).split())[:200])
    if mode is None:
        mode = plain_corpus(a.input, a.work)
    for name, initial in (("nodes.jsonl", ""), ("edges.jsonl", ""), ("alignment.json", "[]\n")):
        path = os.path.join(a.work, name)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(initial)

    # 4. 写 result.json：来源核验字段 + 材料问题进 uncertainty（材料问题不降级 status）
    names = resolve_fields(fields, parse_map(a.field_map))
    audit = load_json(os.path.join(a.work, "source_audit.json"), {}) or {}
    shutil.copyfile(os.path.join(a.work, "source_audit.json"), os.path.join(a.output, "source_audit.json"))
    rp = os.path.join(a.output, "result.json")
    result = load_json(rp, {})
    if not isinstance(result, dict):
        result = {}
    result[names["source_audit"]] = compact_source_audit(audit)
    for src in audit.get("sources") or []:
        sid = src.get("source_id")
        where = "source_audit.json → sources[%s]" % sid
        bad_hash = (src.get("hash") or {}).get("status") == "mismatch"
        bad_id = (src.get("identity") or {}).get("status") == "conflict"
        bad_xml = bool((src.get("publisher_xml") or {}).get("text_differ"))
        if bad_hash or bad_id or bad_xml:
            add_note(result, "conflicts", "来源 %s：%s" % (sid, src.get("assessment")), where)
        if not src.get("paragraphs"):
            add_note(result, "material_missing", "来源 %s 没有可解析的正文段落，未进入图谱" % sid, where)
    if not result.get("status"):
        result["status"] = "partial"
    if result.get("status") == "partial" and not result.get("status_reason"):
        result["status_reason"] = "进行中：已建语料索引，尚未建图（r15_finish.py 会按完成情况重写状态）"
    save_json(rp, result)

    print("\n== 4/4 契约字段（用原名；finish 按下表写入）==")
    roles = {v: k for k, v in names.items()}
    for f in fields:
        n = f.get("name")
        tag = "← r15_finish 写入（%s）" % roles[n] if n in roles else (
            "← finish/finalize 写入" if n in ("case_id", "status", "uncertainty") else "!! 需要你用 result_tool.py set 写")
        print("- %s (%s%s) %s  %s" % (n, f.get("type") or "?", "，必填" if f.get("required", True) else "",
                                       (f.get("description") or "")[:60], tag))
    if not fields:
        print("（没读到 output_contract：按 task.md 的输出要求写字段）")
    sources = load_json(os.path.join(a.work, "sources.json"), []) or []
    units = read_jsonl(os.path.join(a.work, "units.jsonl"))
    print("\n语料：%d 篇，%d 个原文单元；证据定位：%s" % (len(sources), len(units), {
        "paragraph_id": "source_id + paragraph_id（无页码，page 写 null）",
        "mixed": "有段落 ID 的篇用 paragraph_id；PDF 篇用 unit_id + page",
        "unit_id": "source_id + unit_id（PDF 再加真实 page）"}[mode]))
    S = "S=/skills/weekly-skill/scripts;"
    for s in sources:
        sid = s.get("source_id")
        orders = [u.get("order") for u in units if u.get("source_id") == sid and isinstance(u.get("order"), int)]
        span = "order %d–%d" % (min(orders), max(orders)) if orders else "无单元"
        print("- %s  doi=%s  %d 段（%s）  %s" % (sid, s.get("doi"), len(orders), span, (s.get("title") or "")[:60]))
        if orders:
            print("  读：%s python3 $S/common/show_units.py --source %s --from-order %d --to-order %d --max-chars 9000"
                  % (S, sid, min(orders), min(orders) + 14))
    conflicts = (result.get("uncertainty") or {}).get("conflicts") or []
    if conflicts:
        print("\n已记入 uncertainty.conflicts（材料问题，不影响 success；交叉核对一致的篇照常建图）：")
        for c in conflicts:
            print("- " + c["note"][:200])
    print("\n下一步：按上面的命令逐篇读，写 $W/nodes.jsonl、$W/edges.jsonl（追加），再运行 r15_finish.py。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
