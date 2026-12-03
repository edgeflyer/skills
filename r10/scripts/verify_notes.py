#!/usr/bin/env python3
"""Read-only contract and academic notes quality validator for r10 v2.

Validates $OUTPUT/result.json and deliverable note files against
$WORK/lit_index.json (or a read-only on-the-fly scan of $INPUT) and case.json.
Writes ONLY $WORK/verify_report.json. Never modifies $OUTPUT/result.json or notes.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import extract_lit  # noqa: E402

PUA_RE, CID_RE = re.compile(r"[\ue000-\uf8ff]"), re.compile(r"\(cid:\d+\)")
VERBATIM_ENVS = frozenset({"verbatim", "verbatim*", "lstlisting", "minted", "comment"})
STRUCT_PREFIX_RE = re.compile(r"(?:^|[\s(\[（,:])(?:p\.?|pp\.?|page|sec\.?|section|fig\.?|figure|table|tab\.?|line|row|col|eq\.?|ref\.?|appendix|chap\.?|§|L\d+\s*-|p\d+\s*-|第|表|图|页|行|节)\s*$", re.I)
ANCHOR_SPAN_RE = re.compile(r"[A-Za-z0-9_.\-]+\.[a-z0-9]{2,5}:(?:L\d+(?:-\d+)?|p\d+|row\d+|para\d+|tbl\d+-r\d+)", re.I)
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z_])[-+]?\d[\d,]*(?:\.\d+)?%?(?![A-Za-z_])")
PAGE_REF_RE = re.compile(r"(?:([A-Za-z0-9_.\-/]+\.pdf)\s*[:|,]\s*)?(?:\bp\.?\s*(\d{1,4})\b|第\s*(\d{1,4})\s*页)", re.I)
QUOTE_BLOCK_RE = re.compile(r"(?:^>\s+(.+)$|(?:quote|verbatim|excerpt|引文|原文)\s*[:：]\s*[\"“]([^\"”]{14,180})[\"”])", re.I | re.M)

CONDITION_KWS = ("condition", "precondition", "dataset", "benchmark", "baseline", "sample", "budget", "setting", "assumption", "scope", "only when", "under ", "when ", "given ", "n=", "n =", "前提", "条件", "数据集", "样本", "基线", "对照", "预算", "设定", "假设", "适用", "仅在", "限制")
SIX_ELEMS = {
    "research_question": ("research question", "objective", "goal", "problem", "研究问题", "核心问题", "研究目标", "动机"),
    "section_structure": ("section", "outline", "structure", "§", "章节", "节次", "论证脉络", "结构"),
    "methods_and_setup": ("method", "methodology", "architecture", "setup", "protocol", "hyperparameter", "baseline", "方法", "机制", "实验设置", "参数", "基线"),
    "empirical_findings": ("finding", "result", "accuracy", "f1", "auc", "significant", "发现", "结果", "指标", "提升", "下降"),
    "preconditions_and_limitations": ("limitation", "precondition", "condition", "caveat", "threat", "failure", "局限", "前提", "适用条件", "失效", "不足"),
    "anchors_and_traceability": ("p.", "table ", "fig.", "anchor", "quote", ":l", ":p", "锚点", "引文", "页", "表", "图"),
}
VOICE_EV = ("原文实证", "this_study", "cited_work", "[evidence]", "reported in", "原文报告")
VOICE_SP = ("作者推测", "author speculation", "future work", "author_claimed", "作者展望", "作者认为")
VOICE_CR = ("读者评注", "reader_observed", "reviewer note", "critique", "读者判断", "审阅评注", "批判")
NON_SUB = frozenset({"references", "bibliography", "acknowledgments", "acknowledgements", "参考文献", "致谢", "document body"})


def _iss(code: str, msg: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": msg, **extra}


def check_type_match(val: Any, expected: str) -> bool:
    if not expected or expected == "any":
        return True
    for p in (x.strip().lower() for x in expected.split("|") if x.strip()):
        if ((p in {"string", "str"} and isinstance(val, str)) or (p in {"boolean", "bool"} and isinstance(val, bool))
                or (p in {"array", "list"} and isinstance(val, list)) or (p in {"object", "dict"} and isinstance(val, dict))
                or (p == "null" and val is None) or (p in {"integer", "int"} and isinstance(val, int) and not isinstance(val, bool))
                or (p in {"number", "float"} and isinstance(val, (int, float)) and not isinstance(val, bool))):
            return True
    return False


def _collect_nested_specs(raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for wk in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema"):
        if isinstance(raw.get(wk), dict):
            out.update(_collect_nested_specs(raw[wk]))
    for sub in raw.get("allOf", []) if isinstance(raw.get("allOf"), list) else []:
        out.update(_collect_nested_specs(sub))
    for k, v in (raw.get("properties") or {}).items() if isinstance(raw.get("properties"), dict) else []:
        if isinstance(k, str) and k not in extract_lit.META_CONTRACT_KEYS and isinstance(v, dict):
            out[k] = v
    for lk in ("direct_fields", "output_fields", "fields"):
        val = raw.get(lk)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str) and k not in extract_lit.META_CONTRACT_KEYS and isinstance(v, dict):
                    out[k] = v
        elif isinstance(val, list):
            for it in val:
                if isinstance(it, dict) and isinstance(it.get("name") or it.get("field") or it.get("key"), str):
                    fn = it.get("name") or it.get("field") or it.get("key")
                    if fn not in extract_lit.META_CONTRACT_KEYS:
                        out[fn] = it
    return out


def _validate_nested(obj: dict[str, Any], schema: dict[str, Any], prefix: str, errors: list[dict[str, Any]]) -> None:
    for r in schema.get("required", []) if isinstance(schema.get("required"), list) else []:
        if isinstance(r, str) and r not in extract_lit.META_CONTRACT_KEYS and obj.get(r) is None:
            errors.append(_iss("CONTRACT_NESTED_REQUIRED_MISSING", f"Nested '{prefix}.{r}' missing.", field=f"{prefix}.{r}"))
    for pk, pv in (schema.get("properties") or {}).items() if isinstance(schema.get("properties"), dict) else []:
        if pk in obj and isinstance(pv, dict):
            if isinstance(t := pv.get("type"), str) and not check_type_match(obj[pk], t):
                errors.append(_iss("CONTRACT_TYPE_MISMATCH", f"Nested '{prefix}.{pk}' expected '{t}'.", field=f"{prefix}.{pk}"))
            if isinstance(pv.get("enum"), list) and obj[pk] not in pv["enum"]:
                errors.append(_iss("CONTRACT_ENUM_VIOLATION", f"Nested '{prefix}.{pk}' not in {pv['enum']}.", field=f"{prefix}.{pk}"))


def validate_contract_recursive(res: dict[str, Any], contract: dict[str, Any], raw_case: dict[str, Any], errors: list[dict[str, Any]]) -> None:
    by_name, raw_specs = {f["name"]: f for f in contract.get("fields", [])}, _collect_nested_specs(raw_case)
    for req in contract.get("required_fields", []):
        if res.get(req) is None:
            errors.append(_iss("CONTRACT_REQUIRED_MISSING", f"Required '{req}' missing or null.", field=req))
    for name, val in res.items():
        if not (spec := by_name.get(name)):
            continue
        if not check_type_match(val, spec.get("type", "any")):
            errors.append(_iss("CONTRACT_TYPE_MISMATCH", f"Field '{name}' expected '{spec.get('type')}', got '{type(val).__name__}'.", field=name)); continue
        if spec.get("enum") and val not in spec["enum"]:
            errors.append(_iss("CONTRACT_ENUM_VIOLATION", f"Field '{name}' value {val!r} not in {spec['enum']}.", field=name))
        if spec.get("const") is not None and val != spec["const"]:
            errors.append(_iss("CONTRACT_CONST_VIOLATION", f"Field '{name}' must equal {spec['const']!r}.", field=name))
        rs = raw_specs.get(name)
        if isinstance(rs, dict) and isinstance(val, dict):
            _validate_nested(val, rs, name, errors)
        elif isinstance(rs, dict) and isinstance(val, list) and isinstance(rs.get("items"), dict):
            it_s = rs["items"]
            for idx, item in enumerate(val):
                if isinstance(item, dict):
                    _validate_nested(item, it_s, f"{name}[{idx}]", errors)
                elif isinstance(it_s.get("type"), str) and not check_type_match(item, it_s["type"]):
                    errors.append(_iss("CONTRACT_TYPE_MISMATCH", f"Item '{name}[{idx}]' expected '{it_s['type']}'.", field=f"{name}[{idx}]"))


def discover_deliverables(res: dict[str, Any], out_dir: Path, work_dir: Path, explicit_notes: str | None) -> list[tuple[str, Path]]:
    cands: list[tuple[str, str]] = [("--notes", explicit_notes)] if explicit_notes else []
    pkeys = {"notes_file", "notes_path", "report_file", "report_path", "output_file", "markdown_file", "file_path", "path"}
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if (kl := k.lower()) in pkeys and isinstance(v, str) and v.strip(): cands.append((k, v.strip()))
                elif kl in {"artifacts", "deliverables", "files", "output_files"} and isinstance(v, list):
                    for it in v:
                        if isinstance(p := (it if isinstance(it, str) else (it.get("path") or it.get("file") or it.get("filename") if isinstance(it, dict) else None)), str) and p.strip():
                            cands.append((kl, p.strip()))
                else: walk(v)
        elif isinstance(node, list):
            for it in node: walk(it)
    walk(res)
    resolved, seen = [], set()
    for sk, raw in cands:
        if raw.startswith(("http://", "https://", "mailto:")): continue
        p = Path(raw)
        p = p.resolve() if p.is_absolute() else next((c for c in ((out_dir / p).resolve(), (work_dir / p).resolve(), p.resolve()) if c.exists()), (out_dir / p).resolve())
        if p not in seen: seen.add(p); resolved.append((sk, p))
    return resolved


def check_text_hygiene(text: str, label: str, errors: list[dict[str, Any]]) -> None:
    rep, pua, cid = text.count("\ufffd"), len(PUA_RE.findall(text)), len(CID_RE.findall(text))
    if rep or pua or cid:
        errors.append(_iss("TEXT_GARBLED", f"Garbled text in {label} (rep={rep}, pua={pua}, cid={cid}).", target=label))
    fc, flen, fline, non_code = None, 0, 0, []
    for idx, ln in enumerate(text.splitlines(), start=1):
        if m := re.match(r"^(`{3,}|~{3,})(.*)$", ln.lstrip()):
            tok, rest = m.group(1), m.group(2)
            if fc is None: fc, flen, fline = tok[0], len(tok), idx; continue
            if tok[0] == fc and len(tok) >= flen and not rest.strip(): fc, flen = None, 0; continue
        if fc is None: non_code.append(ln)
    if fc is not None:
        errors.append(_iss("MARKDOWN_UNCLOSED_FENCE", f"Unclosed Markdown fence at L{fline} in {label}.", target=label))
    cleaned = "\n".join(re.sub(r"(?<!\\)%.*$", "", re.sub(r"`[^`]*`", "", ln)) for ln in non_code)
    stack, skip_env = [], None
    for m in re.finditer(r"\\(begin|end)\{([A-Za-z0-9_*]+)\}", cleaned):
        kind, env = m.group(1), m.group(2)
        if skip_env is not None:
            if kind == "end" and env == skip_env: skip_env = None
            continue
        if kind == "begin":
            if env in VERBATIM_ENVS: skip_env = env
            else: stack.append(env)
        elif not stack: return errors.append(_iss("LATEX_ENV_MISMATCH", f"Unexpected \\end{{{env}}} in {label}.", target=label))
        elif (top := stack.pop()) != env: return errors.append(_iss("LATEX_ENV_MISMATCH", f"LaTeX mismatch in {label}: \\begin{{{top}}} vs \\end{{{env}}}.", target=label))
    if skip_env is not None or stack:
        errors.append(_iss("LATEX_ENV_MISMATCH", f"Unclosed LaTeX env(s) {skip_env or stack} in {label}.", target=label))


def _norm_q(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")).strip().lower()


def _approx_eq(a: float, b: float, tol: float = 0.06) -> bool:
    return math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-4) or (abs(a - b) <= tol and (abs(b) >= 1.0 or abs(a - b) <= 0.015))


def _is_one_step_derived(val: float, src_vals: list[float]) -> bool:
    for s in src_vals:
        if _approx_eq(val, s, 0.11) or any(_approx_eq(val, s * sc, 0.11) for sc in (100.0, 0.01, 1000.0, 0.001)): return True
    pool = src_vals[:220]
    for i, a in enumerate(pool):
        for b in pool[i:]:
            cands = [a + b, a - b, b - a, abs(a - b), a * b]
            if abs(b) > 1e-9: cands.extend([a / b, (a / b) * 100.0, ((a - b) / b) * 100.0, (a - b) / b])
            if abs(a) > 1e-9: cands.extend([b / a, (b / a) * 100.0, ((b - a) / a) * 100.0, (b - a) / a])
            if any(math.isfinite(c) and _approx_eq(val, c, 0.12) for c in cands): return True
    return False


def run_numeric_audit(combined: str, index: dict[str, Any], warnings: list[dict[str, Any]]) -> dict[str, int]:
    vals, raw_strs = [], set()
    for d in index.get("documents", []):
        for u in d.get("units", []):
            for m in NUM_TOKEN_RE.finditer(u.get("text", "")):
                tok = m.group(0).strip(); raw_strs.add(tok); clean = tok.rstrip("%").replace(",", "")
                try: num = float(clean)
                except ValueError: continue
                if math.isfinite(num):
                    vals.append(num)
                    if tok.endswith("%"): vals.append(num / 100.0)
                    elif 0.0 < abs(num) <= 1.0 and "." in clean: vals.append(num * 100.0)
    src_vals = sorted({round(v, 8) for v in vals})
    if not src_vals: return {"checked": 0, "matched": 0, "derived": 0, "unverified": 0}
    checked = matched = derived = 0
    unverified: list[str] = []
    for ln in combined.splitlines():
        if not (s := ln.strip()) or s.startswith(("#", "```")): continue
        sc = ANCHOR_SPAN_RE.sub(" ", re.sub(r"`[^`]*`", " ", s))
        for m in NUM_TOKEN_RE.finditer(sc):
            tok, prefix, suffix = m.group(0), sc[max(0, m.start() - 24) : m.start()], sc[m.end() : min(len(sc), m.end() + 8)]
            if STRUCT_PREFIX_RE.search(prefix) or (re.match(r"^\s*[\.\)]\s", suffix) and not prefix.strip()): continue
            bare = tok.rstrip("%").replace(",", "")
            if re.fullmatch(r"(?:19|20)\d{2}", bare) or re.match(r"^[-/]\d{1,2}", suffix): continue
            if "%" not in tok and "." not in tok and bare.lstrip("+-").isdigit() and abs(int(bare)) <= 20: continue
            try: num = float(bare)
            except ValueError: continue
            if not math.isfinite(num): continue
            checked += 1
            if tok in raw_strs or any(_approx_eq(num, sv, 0.05) for sv in src_vals): matched += 1
            elif _is_one_step_derived(num, src_vals): derived += 1
            elif tok not in unverified: unverified.append(tok)
    if unverified: warnings.append(_iss("NUMERIC_AUDIT", f"{len(unverified)} unverified numeric claim(s): {', '.join(unverified[:8])}.", tokens=unverified[:12]))
    return {"checked": checked, "matched": matched, "derived": derived, "unverified": len(unverified)}


def run_quality_warnings(combined: str, res: dict[str, Any], index: dict[str, Any], warnings: list[dict[str, Any]]) -> dict[str, Any]:
    low = combined.lower()
    lit_secs = [s for s in index.get("sections", []) if s.get("title", "").strip().lower() not in NON_SUB]
    m_pos, uncov = [], []
    for s in lit_secs:
        t, nt = s.get("title", "").strip(), re.sub(r"^\d+(?:\.\d+)*\s*", "", s.get("title", "")).strip().lower()
        pos = low.find(t.lower()) if low.find(t.lower()) >= 0 else (low.find(nt) if len(nt) >= 4 else -1)
        (m_pos.append(pos) if pos >= 0 else uncov.append(t))
    if lit_secs and (len(m_pos) / len(lit_secs) < 0.5 or any(m_pos[i] > m_pos[i + 1] for i in range(len(m_pos) - 1))):
        warnings.append(_iss("SECTION_ALIGNMENT", f"Section alignment: {len(m_pos)}/{len(lit_secs)} covered.", uncovered_sections=uncov[:8]))
    miss_e = [e for e, kws in SIX_ELEMS.items() if not (any(kw in low for kw in kws) or (e == "section_structure" and m_pos and len(m_pos) == len(lit_secs)))]
    if miss_e:
        warnings.append(_iss("COVERAGE_SIX_ELEMENTS", f"Missing element coverage: {', '.join(miss_e)}.", missing=miss_e))
    miss_c = [f"findings[{i}]" for i, it in enumerate(res.get("findings", [])) if isinstance(res.get("findings"), list) and isinstance(it, dict) and len(str(it.get("conditions") or it.get("preconditions") or it.get("condition") or "").strip()) < 4]
    lns, bare, cond = combined.splitlines(), 0, 0
    for i, ln in enumerate(lns):
        if re.search(r"(?:\d+(?:\.\d+)?%|outperform|improves?|提升|下降|优于|达到)", ln, re.I):
            win = " ".join(lns[max(0, i - 1) : min(len(lns), i + 2)]).lower()
            cond += int(any(ck in win for ck in CONDITION_KWS))
            bare += int(not any(ck in win for ck in CONDITION_KWS))
    if miss_c or (bare > 0 and cond == 0):
        warnings.append(_iss("FINDING_CONDITION_BINDING", "Findings lack explicit preconditions.", details=miss_c[:6]))
    if sum(any(m in low for m in grp) for grp in (VOICE_EV, VOICE_SP, VOICE_CR)) < 2:
        warnings.append(_iss("THREE_VOICE_SEPARATION", "Three-voice separation (原文实证 vs 作者推测 vs 读者评注) is weak or missing."))

    corpus_norm = _norm_q("\n".join(u.get("text", "") for d in index.get("documents", []) for u in d.get("units", [])))
    quotes: list[str] = []
    def walk_q(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                quotes.append(v.strip()) if k in {"quote", "verbatim", "excerpt"} and isinstance(v, str) and len(v.strip()) >= 12 else walk_q(v)
        elif isinstance(node, list):
            for x in node:
                walk_q(x)
    walk_q(res)
    for m in QUOTE_BLOCK_RE.finditer(combined):
        q = (m.group(1) or m.group(2) or "").strip().strip('"\'“”‘’')
        if len(q) >= 14 and not q.startswith("["):
            quotes.append(q)
    unmatched_q = [q[:80] for q in quotes[:30] if corpus_norm and len(_norm_q(q)) >= 12 and _norm_q(q) not in corpus_norm]
    pdf_pages = {d["file"]: d["page_count"] for d in index.get("documents", []) if d.get("page_count")}
    max_p, bad_p = (max(pdf_pages.values()) if pdf_pages else None), []
    for m in PAGE_REF_RE.finditer(combined):
        fn, pn = m.group(1), int(m.group(2) or m.group(3))
        if (fn and fn in pdf_pages and pn > pdf_pages[fn]) or (not fn and max_p is not None and pn > max_p):
            bad_p.append(f"{fn or 'p.'}:{pn}")
    if unmatched_q or bad_p:
        warnings.append(_iss("ANCHOR_QUOTE_CHECK", f"Anchor check: {len(unmatched_q)} unmatched quote(s), {len(bad_p)} bad page(s).", unmatched_quotes=unmatched_q[:5], out_of_range_pages=bad_p[:5]))

    num_stats = run_numeric_audit(combined, index, warnings)
    lit_docs = [d for d in index.get("documents", []) if d.get("role") == "literature"]
    if len(lit_docs) >= 2:
        has_tbl = bool(re.search(r"^\s*\|.+\|\s*\n\s*\|(?:\s*:?-+:?\s*\|)+", combined, re.M)) or ("\\begin{tabular}" in combined)
        has_syn = any(k in low for k in ("comparison", "matrix", "across papers", "synthesis", "横向", "对比", "比较矩阵", "综合"))
        cited = sum(1 for d in lit_docs if Path(d["file"]).stem.lower() in low or d["file"].lower() in low)
        if not (has_tbl or (has_syn and cited >= 2)):
            warnings.append(_iss("MULTI_PAPER_NO_SYNTHESIS", f"Input has {len(lit_docs)} papers without a cross-paper comparison matrix."))
    return {"substantive_sections": len(lit_secs), "sections_covered": len(m_pos), "quotes_checked": len(quotes[:30]), "quotes_unmatched": len(unmatched_q), "numeric_audit": num_stats}


def verify(input_dir: Path, work_dir: Path, output_dir: Path, explicit_notes: str | None = None) -> tuple[int, dict[str, Any]]:
    errors, warnings, raw_case = [], [], {}
    if (input_dir / "case.json").exists():
        try:
            if isinstance(ld := json.loads(extract_lit.safe_read_text(input_dir / "case.json")), dict):
                raw_case = ld
        except json.JSONDecodeError:
            pass
    try:
        index = json.loads(extract_lit.safe_read_text(work_dir / "lit_index.json")) if (work_dir / "lit_index.json").exists() else extract_lit.build_index(input_dir)
    except json.JSONDecodeError:
        index = extract_lit.build_index(input_dir)

    res_path, res = output_dir / "result.json", None
    if not res_path.exists(): errors.append(_iss("RESULT_MISSING", f"Required output not found: {res_path}"))
    else:
        try:
            if not isinstance(loaded_res := json.loads(extract_lit.safe_read_text(res_path)), dict): errors.append(_iss("RESULT_NOT_OBJECT", "result.json root must be object."))
            else: res = loaded_res
        except json.JSONDecodeError as exc: errors.append(_iss("RESULT_INVALID_JSON", f"result.json invalid JSON: {exc}"))

    checked_files, q_summary = [], {}
    if res is not None:
        checked_files.append(str(res_path))
        exp_cid, got_cid = str(raw_case.get("case_id") or index.get("case_id") or "").strip(), str(res.get("case_id") or "").strip()
        if not got_cid: errors.append(_iss("CASE_ID_MISSING", "result.json missing non-empty 'case_id'."))
        elif exp_cid and got_cid != exp_cid: errors.append(_iss("CASE_ID_MISMATCH", f"case_id mismatch: expected '{exp_cid}', got '{got_cid}'."))
        validate_contract_recursive(res, index.get("contract") or extract_lit.parse_output_contract(raw_case), raw_case, errors)
        chunks: list[str] = []
        def collect(n: Any) -> None:
            if isinstance(n, str): chunks.append(n)
            elif isinstance(n, list):
                for x in n: collect(x)
            elif isinstance(n, dict):
                for k, v in n.items():
                    if k not in {"case_id", "status"}: collect(v)
        collect(res)
        note_texts = ["\n".join(chunks)]
        for sk, dp in discover_deliverables(res, output_dir, work_dir, explicit_notes):
            if not dp.exists(): errors.append(_iss("DELIVERABLE_FILE_MISSING", f"Deliverable ({sk}) missing: {dp}", target=str(dp))); continue
            checked_files.append(str(dp))
            if not (content := extract_lit.safe_read_text(dp)).strip(): errors.append(_iss("DELIVERABLE_FILE_EMPTY", f"Deliverable ({sk}) empty: {dp}", target=str(dp))); continue
            check_text_hygiene(content, dp.name, errors); note_texts.append(content)
        for k, v in res.items():
            if isinstance(v, str) and len(v) >= 20: check_text_hygiene(v, f"result.json.{k}", errors)
        q_summary = run_quality_warnings("\n\n".join(t for t in note_texts if t.strip()), res, index, warnings)

    code = 1 if errors else 0
    report = {"ok": code == 0, "exit_code": code, "case_id": index.get("case_id", ""), "checked_files": checked_files,
              "error_count": len(errors), "warning_count": len(warnings), "errors": errors, "warnings": warnings, "summary": q_summary}
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "verify_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return code, report


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only validator for r10 outputs.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--notes", default=None, help="Optional explicit external notes file path")
    args = ap.parse_args()
    code, report = verify(Path(args.input), Path(args.work), Path(args.output), explicit_notes=args.notes)
    print(json.dumps({"ok": report["ok"], "exit_code": code, "error_count": report["error_count"], "warning_count": report["warning_count"],
                      "errors": report["errors"][:5], "warnings": report["warnings"][:6], "report_path": str(Path(args.work) / "verify_report.json")}, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
