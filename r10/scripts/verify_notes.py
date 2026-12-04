#!/usr/bin/env python3
"""Read-only contract and academic notes quality validator for r10 v2.1.0.

Validates $OUTPUT/result.json and deliverable note files against
$WORK/lit_index.json (or an on-the-fly read-only scan of $INPUT) and case.json.
Writes ONLY $WORK/verify_report.json. Never modifies $OUTPUT/result.json or notes.

Hard blocking errors[] (exit code 1) are strictly limited to:
  - result.json missing / invalid JSON / NaN-Infinity / duplicate keys / non-object
  - case_id missing or mismatched
  - top-level (depth <= 1) contract violations (missing required, type, enum, const)
  - deliverable files escaping $OUTPUT, missing, or empty
  - garbled text, unclosed Markdown code fences, or mismatched LaTeX environments
ALL nested (depth > 1) contract issues and academic quality checks emit warnings[] (exit 0).
"""
from __future__ import annotations

import argparse
import difflib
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
NATIVE_ANCHOR_RE = re.compile(r"\[S\d+(?::s\d+)?[^\]]{0,60}\]")
OLD_ANCHOR_SPAN_RE = re.compile(r"[A-Za-z0-9_.\-]+\.[a-z0-9]{2,5}:(?:L\d+(?:-\d+)?|p\d+|row\d+|para\d+|tbl\d+-r\d+)", re.I)
STRUCT_PREFIX_RE = re.compile(
    r"(?:^|[\s(\[（,:])(?:p\.?|pp\.?|page|sec\.?|section|fig\.?|figure|table|tab\.?|line|row|col|eq\.?|ref\.?|appendix|chap\.?|§|¶|L\d+\s*-|p\d+\s*-|第|表|图|页|行|节)\s*$",
    re.I,
)
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z_])[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?%?(?![A-Za-z_])")
PAGE_REF_RE = re.compile(
    r"(?:\[(S\d+)\b[^\]\n]{0,30}?\bp\.?\s*(\d{1,4})\b"
    r"|(?:([A-Za-z0-9_.\-/]+\.pdf)\s*[:|,]\s*)?(?:\bp\.?\s*(\d{1,4})\b|第\s*(\d{1,4})\s*页))",
    re.I,
)
ELEM_ID_REF_RE = re.compile(r"\[(S\d+)\s+#([A-Za-z0-9_:\-]+)\]")
QUOTE_BLOCK_RE = re.compile(r"(?:^>\s+(.+)$|(?:quote|verbatim|excerpt|引文|原文)\s*[:：]\s*[\"“]([^\"”]{14,180})[\"”])", re.I | re.M)

CONDITION_KWS = (
    "condition", "precondition", "dataset", "benchmark", "baseline", "sample", "budget",
    "setting", "assumption", "scope", "only when", "under ", "when ", "given ", "n=", "n =",
    "前提", "条件", "数据集", "样本", "基线", "对照", "预算", "设定", "假设", "适用", "仅在", "限制",
)
FIVE_Q_ELEMS: dict[str, tuple[str, ...]] = {
    "research_question": ("research question", "objective", "goal", "problem", "研究问题", "核心问题", "研究目标", "动机"),
    "baselines_and_prior": ("baseline", "prior work", "existing method", "reproduced", "adapted", "基线", "已有方法", "原版", "复现", "对照"),
    "core_mechanism": ("method", "methodology", "architecture", "setup", "protocol", "contribution", "方法", "机制", "改动", "实验设置", "参数"),
    "empirical_findings": ("finding", "result", "accuracy", "f1", "auc", "significant", "negative", "发现", "结果", "指标", "提升", "下降", "反例"),
    "preconditions_and_limitations": ("limitation", "precondition", "condition", "caveat", "threat", "failure", "局限", "前提", "适用条件", "外推", "失效", "不足"),
    "anchors_and_traceability": ("p.", "table ", "fig.", "anchor", "quote", ":l", ":p", "[s", "¶", "#", "锚点", "引文", "页", "表", "图"),
}
VOICE_EV = ("原文实证", "this_study", "cited_work", "[evidence]", "reported in", "原文报告", "本文实证")
VOICE_SP = ("作者推测", "author speculation", "future work", "author_claimed", "作者展望", "作者认为")
VOICE_CR = ("读者评注", "reader_observed", "reviewer note", "critique", "读者判断", "读者推断", "审阅评注", "批判")
NON_SUB = frozenset({"references", "bibliography", "works cited", "acknowledgments", "acknowledgements", "参考文献", "致谢", "document body"})


class StrictJSONError(ValueError):
    def __init__(self, code: str, msg: str) -> None:
        super().__init__(msg)
        self.code = code


def _scan_strict_values(node: Any) -> None:
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, float) and not math.isfinite(cur):
            raise StrictJSONError("RESULT_INVALID_JSON_CONSTANT", f"Disallowed non-finite float in JSON: {cur}")
        if isinstance(cur, str):
            try:
                cur.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise StrictJSONError("RESULT_INVALID_JSON", f"Isolated Unicode surrogate in JSON string: {exc}") from exc
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def load_strict_json(text: str) -> Any:
    """Parse JSON strictly, rejecting NaN/Infinity/1e999, surrogates, and duplicate keys."""
    def reject_const(val: str) -> Any:
        raise StrictJSONError("RESULT_INVALID_JSON_CONSTANT", f"Disallowed non-standard JSON constant: {val}")

    def no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise StrictJSONError("RESULT_DUPLICATE_KEY", f"Duplicate JSON key detected: {k!r}")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(text, parse_constant=reject_const, object_pairs_hook=no_dup_pairs)
        _scan_strict_values(parsed)
        return parsed
    except StrictJSONError:
        raise
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise StrictJSONError("RESULT_INVALID_JSON", f"result.json is invalid JSON: {exc}") from exc


def _iss(code: str, msg: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": msg, **extra}


def _json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def check_type_match(val: Any, expected: str, field_name: str = "") -> bool:
    if not expected or expected == "any":
        return True
    parts = [x.strip().lower() for x in expected.split("|") if x.strip()]
    if field_name == "uncertainty" and isinstance(val, (list, dict)) and any(p in {"array", "list", "object", "dict"} for p in parts):
        return True
    for p in parts:
        if ((p in {"string", "str"} and isinstance(val, str))
                or (p in {"boolean", "bool"} and isinstance(val, bool))
                or (p in {"array", "list"} and isinstance(val, list))
                or (p in {"object", "dict"} and isinstance(val, dict))
                or (p == "null" and val is None)
                or (p in {"integer", "int"} and isinstance(val, int) and not isinstance(val, bool))
                or (p in {"number", "float"} and isinstance(val, (int, float)) and not isinstance(val, bool))):
            return True
    return False


def _collect_nested_specs(raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for wk in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema"):
        out.update(_collect_nested_specs(raw.get(wk)))
    for sub in (raw.get("allOf") if isinstance(raw.get("allOf"), list) else []):
        out.update(_collect_nested_specs(sub))
    for k, v in (raw.get("properties") or {}).items() if isinstance(raw.get("properties"), dict) else []:
        if isinstance(k, str) and not k.startswith("$") and isinstance(v, dict):
            out[k] = v.get("schema") if isinstance(v.get("schema"), dict) else v
    for lk in ("direct_fields", "output_fields", "fields"):
        val = raw.get(lk)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str) and k not in extract_lit.META_CONTRACT_KEYS and isinstance(v, dict):
                    out[k] = v.get("schema") if isinstance(v.get("schema"), dict) else v
        elif isinstance(val, list):
            for it in val:
                if isinstance(it, dict) and isinstance(fn := (it.get("name") or it.get("field") or it.get("key")), str) and fn not in extract_lit.META_CONTRACT_KEYS:
                    out[fn] = it.get("schema") if isinstance(it.get("schema"), dict) else it
    return out


def _validate_nested_as_warnings(obj: Any, schema: dict[str, Any], prefix: str, warnings: list[dict[str, Any]]) -> None:
    """Validate depth > 1 nested objects/arrays recursively into non-blocking warnings[] only."""
    if not isinstance(schema, dict):
        return
    if isinstance(schema.get("allOf"), list):
        for sub in schema["allOf"]:
            if isinstance(sub, dict): _validate_nested_as_warnings(obj, sub, prefix, warnings)
    def _chk_val(val: Any, sch: dict[str, Any], path: str, name: str = "") -> bool:
        t = sch.get("type")
        ts = t if isinstance(t, str) else ("|".join(map(str, t)) if isinstance(t, list) else "")
        if ts and not check_type_match(val, ts, name):
            warnings.append(_iss("CONTRACT_NESTED_TYPE_MISMATCH", f"Nested '{path}' expected '{ts}', got '{type(val).__name__}'.", field=path)); return False
        if isinstance(sch.get("enum"), list) and not any(_json_equal(val, e) for e in sch["enum"]):
            warnings.append(_iss("CONTRACT_NESTED_ENUM_VIOLATION", f"Nested '{path}' not in {sch['enum']}.", field=path)); return False
        if "const" in sch and not _json_equal(val, sch["const"]):
            warnings.append(_iss("CONTRACT_NESTED_CONST_VIOLATION", f"Nested '{path}' must equal {sch['const']!r}.", field=path)); return False
        return True
    if isinstance(obj, dict):
        for r in (schema.get("required") if isinstance(schema.get("required"), list) else []):
            if isinstance(r, str) and not r.startswith("$") and (r not in obj or obj.get(r) is None):
                warnings.append(_iss("CONTRACT_NESTED_REQUIRED_MISSING", f"Nested '{prefix}.{r}' missing or null.", field=f"{prefix}.{r}"))
        for pk, pv in (schema.get("properties") or {}).items() if isinstance(schema.get("properties"), dict) else []:
            if pk in obj and isinstance(pv, dict) and _chk_val(obj[pk], pv, f"{prefix}.{pk}", pk):
                _validate_nested_as_warnings(obj[pk], pv, f"{prefix}.{pk}", warnings)
    elif isinstance(obj, list) and isinstance(it_s := schema.get("items"), dict):
        for idx, item in enumerate(obj):
            if _chk_val(item, it_s, f"{prefix}[{idx}]") and isinstance(item, (dict, list)):
                _validate_nested_as_warnings(item, it_s, f"{prefix}[{idx}]", warnings)


def validate_contract(res: dict[str, Any], contract: dict[str, Any], raw_case: dict[str, Any], errors: list[dict[str, Any]], warnings: list[dict[str, Any]]) -> None:
    """Enforce hard errors ONLY at top level (depth <= 1); demote all depth > 1 issues to warnings."""
    by_name, raw_specs = {f["name"]: f for f in contract.get("fields", [])}, _collect_nested_specs(raw_case)
    for req in contract.get("required_fields", []):
        if req not in res or res.get(req) is None:
            errors.append(_iss("CONTRACT_REQUIRED_MISSING", f"Required top-level field '{req}' missing or null.", field=req))
    allow_addl = contract.get("additional_properties", True)
    for name, val in res.items():
        if not (spec := by_name.get(name)):
            if not allow_addl and contract.get("has_contract") and by_name:
                errors.append(_iss("CONTRACT_ADDITIONAL_PROPERTY", f"Unexpected top-level field '{name}' disallowed by additionalProperties=false.", field=name))
            continue
        if not check_type_match(val, spec.get("type", "any"), name):
            errors.append(_iss("CONTRACT_TYPE_MISMATCH", f"Top-level field '{name}' expected '{spec.get('type')}', got '{type(val).__name__}'.", field=name))
            continue
        if spec.get("enum") and not any(_json_equal(val, e) for e in spec["enum"]):
            errors.append(_iss("CONTRACT_ENUM_VIOLATION", f"Top-level field '{name}' value {val!r} not in {spec['enum']}.", field=name))
        if (spec.get("has_const") or spec.get("const") is not None) and not _json_equal(val, spec.get("const")):
            errors.append(_iss("CONTRACT_CONST_VIOLATION", f"Top-level field '{name}' must equal {spec['const']!r}.", field=name))
        if isinstance(rs := raw_specs.get(name), dict) and isinstance(val, (dict, list)):
            _validate_nested_as_warnings(val, rs, name, warnings)


def discover_deliverables(res: dict[str, Any], out_dir: Path, explicit_notes: str | None, contract: dict[str, Any] | None = None) -> list[tuple[str, str, Path, bool]]:
    """Collect declared deliverable paths ONLY from CLI, contract, and top-level (depth <= 1) keys."""
    cands: list[tuple[str, str]] = [("--notes", explicit_notes)] if explicit_notes is not None else []
    if isinstance(contract, dict):
        for cf in contract.get("companion_files", []):
            if isinstance(cf, str) and cf.strip():
                cands.append(("contract.companion_files", cf.strip()))
    pkeys = {"notes_file", "notes_path", "report_file", "report_path", "output_file", "markdown_file", "file_path", "path"}
    c_fields = {f["name"] for f in (contract or {}).get("fields", []) if isinstance(f, dict) and isinstance(f.get("name"), str)}
    for k, v in res.items():
        kl = k.lower()
        if (kl in pkeys or kl in c_fields and kl.endswith(("_file", "_path"))) and isinstance(v, str):
            cands.append((k, v.strip()))
        elif kl in {"artifacts", "deliverables", "files", "output_files"} and isinstance(v, list):
            for it in v:
                if isinstance(p := (it if isinstance(it, str) else (it.get("path") or it.get("file") or it.get("filename") if isinstance(it, dict) else None)), str):
                    cands.append((kl, p.strip()))

    out_root = out_dir.resolve()
    resolved, seen = [], set()
    for sk, raw in cands:
        if not raw:
            resolved.append((sk, raw, out_root / "__EMPTY__", True))
            continue
        if raw.startswith(("http://", "https://", "mailto:")):
            resolved.append((sk, raw, Path(raw), False))
            continue
        p = Path(raw)
        cand = p.resolve() if p.is_absolute() else (out_root / p).resolve()
        in_bounds = cand != out_root and cand.is_relative_to(out_root)
        if (sk, cand) not in seen:
            seen.add((sk, cand))
            resolved.append((sk, raw, cand, in_bounds))
    return resolved


def check_text_hygiene(text: str, label: str, errors: list[dict[str, Any]]) -> None:
    rep, pua, cid = text.count("\ufffd"), len(PUA_RE.findall(text)), len(CID_RE.findall(text))
    if rep or pua or cid:
        errors.append(_iss("TEXT_GARBLED", f"Garbled text in {label} (rep={rep}, pua={pua}, cid={cid}).", target=label))
    fc, flen, fline, non_code = None, 0, 0, []
    for idx, ln in enumerate(text.splitlines(), 1):
        if m := re.match(r"^(`{3,}|~{3,})(.*)$", ln.lstrip()):
            tok, rest = m.group(1), m.group(2)
            if fc is None:
                fc, flen, fline = tok[0], len(tok), idx; continue
            if tok[0] == fc and len(tok) >= flen and not rest.strip():
                fc, flen = None, 0; continue
        if fc is None:
            non_code.append(ln)
    if fc is not None:
        errors.append(_iss("MARKDOWN_UNCLOSED_FENCE", f"Unclosed Markdown fence at L{fline} in {label}.", target=label))
    cleaned = "\n".join(re.sub(r"(?<!\\)%.*$", "", re.sub(r"`[^`]*`", "", ln)) for ln in non_code)
    stack, skip_env = [], None
    for m in re.finditer(r"\\(begin|end)\{([A-Za-z0-9_*]+)\}", cleaned):
        kind, env = m.group(1), m.group(2)
        if skip_env is not None:
            if kind == "end" and env == skip_env:
                skip_env = None
            continue
        if kind == "begin":
            if env in VERBATIM_ENVS:
                skip_env = env
            else:
                stack.append(env)
        elif not stack:
            errors.append(_iss("LATEX_ENV_MISMATCH", f"Unexpected \\end{{{env}}} in {label}.", target=label)); return
        elif (top := stack.pop()) != env:
            errors.append(_iss("LATEX_ENV_MISMATCH", f"LaTeX mismatch in {label}: \\begin{{{top}}} vs \\end{{{env}}}.", target=label)); return
    if skip_env is not None or stack:
        errors.append(_iss("LATEX_ENV_MISMATCH", f"Unclosed LaTeX env(s) {skip_env or stack} in {label}.", target=label))


def _norm_q(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")).strip().lower()


def _find_closest_snippet(query: str, units: list[dict[str, Any]]) -> dict[str, str] | None:
    if not units:
        return None
    q_norm = _norm_q(query)
    q_toks = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", q_norm))
    best_score, best_unit, best_sent = -1.0, None, ""
    for u in units:
        txt = u.get("text", "")
        for seg in re.split(r"(?<=[.!?。！？\n])\s+", txt):
            seg_s = " ".join(seg.split())
            if len(seg_s) < 10:
                continue
            sn = _norm_q(seg_s)
            s_toks = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", sn))
            ov = len(q_toks & s_toks) / max(1, len(q_toks | s_toks))
            seq = difflib.SequenceMatcher(None, q_norm[:120], sn[:140]).ratio()
            sc = 0.55 * ov + 0.45 * seq
            if sc > best_score:
                best_score, best_unit, best_sent = sc, u.get("anchor", ""), seg_s[:180]
    if best_unit and best_score >= 0.15:
        return {"anchor": best_unit, "snippet": best_sent, "similarity": f"{best_score:.2f}"}
    return None


def _approx_eq(a: float, b: float, tol: float = 0.06) -> bool:
    if abs(b) < 1.0 and abs(a) < 1.0:
        return math.isclose(a, b, rel_tol=0.015, abs_tol=0.0015)
    return math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-4) or abs(a - b) <= tol


def _is_one_step_derived(val: float, src_vals: list[float]) -> bool:
    for s in src_vals:
        if _approx_eq(val, s, 0.11) or any(_approx_eq(val, s * sc, 0.11) for sc in (100.0, 0.01, 1000.0, 0.001)):
            return True
    pool = src_vals[:240]
    for i, a in enumerate(pool):
        for b in pool[i:]:
            cands = [a + b, a - b, b - a, abs(a - b), a * b]
            if abs(b) > 1e-9:
                cands.extend([a / b, (a / b) * 100.0, ((a - b) / b) * 100.0, (a - b) / b])
            if abs(a) > 1e-9:
                cands.extend([b / a, (b / a) * 100.0, ((b - a) / a) * 100.0, (b - a) / a])
            if any(math.isfinite(c) and _approx_eq(val, c, 0.12) for c in cands):
                return True
    return False


def _parse_num_token(tok: str) -> tuple[float | None, str]:
    clean = tok.rstrip("%").replace(",", "")
    if not clean or len(clean) > 40:
        return None, clean
    try:
        num = float(clean)
    except ValueError:
        return None, clean
    return (num if math.isfinite(num) else None), clean


def run_numeric_audit(combined: str, index: dict[str, Any], warnings: list[dict[str, Any]], res: dict[str, Any] | None = None) -> dict[str, int]:
    lit_docs = [d for d in index.get("documents", []) if d.get("role", "literature") != "existing_notes"] or list(index.get("documents", []))
    vals, raw_strs, by_sid_vals = [], set(), {}
    for d in lit_docs:
        sid = d.get("source_id", "")
        svals = by_sid_vals.setdefault(sid, [])
        for u in d.get("units", []):
            ut = u.get("text", "")
            for m in NUM_TOKEN_RE.finditer(ut):
                tok = m.group(0).strip()
                ls = ut.rfind("\n", 0, m.start()) + 1
                pref, suff = ut[max(ls, m.start() - 18) : m.start()], ut[m.end() : min(len(ut), m.end() + 6)]
                if STRUCT_PREFIX_RE.search(pref) or (re.match(r"^\s*\.\s", suff) and not pref.strip().lstrip("#")):
                    continue
                num, clean = _parse_num_token(tok)
                if num is None:
                    continue
                raw_strs.add(tok)
                vals.append(num); svals.append(num)
                if tok.endswith("%"):
                    vals.append(num / 100.0); svals.append(num / 100.0)
                elif 0.0 < abs(num) <= 1.0 and ("." in clean or "e" in clean.lower()):
                    vals.append(num * 100.0); svals.append(num * 100.0)
    src_vals = sorted({round(v, 10) for v in vals})
    if not src_vals:
        return {"checked": 0, "matched": 0, "derived": 0, "unverified": 0}
    checked = matched = derived = 0
    unverified: list[str] = []

    def _audit_num(tok: str, num: float, line_sids: list[str]) -> None:
        nonlocal checked, matched, derived
        checked += 1
        local_pool = [v for s in line_sids for v in by_sid_vals.get(s, [])] or src_vals
        if tok in raw_strs or any(_approx_eq(num, sv, 0.05) for sv in local_pool) or any(_approx_eq(num, sv, 0.05) for sv in src_vals):
            matched += 1
        elif _is_one_step_derived(num, sorted({round(v, 10) for v in local_pool}) or src_vals) or _is_one_step_derived(num, src_vals):
            derived += 1
        elif tok not in unverified:
            unverified.append(tok)

    for ln in combined.splitlines():
        if not (s := ln.strip()) or s.startswith(("#", "```")):
            continue
        line_sids = re.findall(r"\[(S\d+)\b", s)
        sc = NATIVE_ANCHOR_RE.sub(" ", OLD_ANCHOR_SPAN_RE.sub(" ", re.sub(r"`[^`]*`", " ", s)))
        for m in NUM_TOKEN_RE.finditer(sc):
            tok, prefix, suffix = m.group(0), sc[max(0, m.start() - 24) : m.start()], sc[m.end() : min(len(sc), m.end() + 8)]
            if STRUCT_PREFIX_RE.search(prefix) or (re.match(r"^\s*[\.\)]\s", suffix) and not prefix.strip()):
                continue
            bare = tok.rstrip("%").replace(",", "")
            if re.fullmatch(r"(?:19|20)\d{2}", bare) or re.match(r"^[-/]\d{1,2}", suffix):
                continue
            if "%" not in tok and "." not in tok and "e" not in tok.lower() and bare.lstrip("+-").isdigit() and len(bare) <= 4 and abs(int(bare)) <= 20:
                continue
            num, _ = _parse_num_token(tok)
            if num is None:
                continue
            _audit_num(tok, num, line_sids)

    if isinstance(res, dict):
        stack: list[Any] = [v for k, v in res.items() if k not in {"case_id", "status"}]
        while stack:
            cur = stack.pop()
            if isinstance(cur, (int, float)) and not isinstance(cur, bool) and math.isfinite(cur):
                if isinstance(cur, int) and (abs(cur) <= 20 or 1900 <= cur <= 2099):
                    continue
                _audit_num(str(cur), float(cur), [])
            elif isinstance(cur, dict):
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)

    if unverified:
        warnings.append(_iss("NUMERIC_AUDIT", f"{len(unverified)} unverified numeric claim(s): {', '.join(unverified[:8])}.", tokens=unverified[:12]))
    return {"checked": checked, "matched": matched, "derived": derived, "unverified": len(unverified)}


def run_quality_warnings(combined: str, res: dict[str, Any], index: dict[str, Any], warnings: list[dict[str, Any]]) -> dict[str, Any]:
    low = combined.lower()
    lit_secs = [s for s in index.get("sections", []) if isinstance(s, dict) and str(s.get("title", "")).strip().lower() not in NON_SUB]
    m_pos, uncov = [], []
    for s in lit_secs:
        t, nt = str(s.get("title", "")).strip(), re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", str(s.get("title", ""))).strip().lower()
        pos = low.find(t.lower()) if low.find(t.lower()) >= 0 else (low.find(nt) if len(nt) >= 4 else -1)
        (m_pos.append(pos) if pos >= 0 else uncov.append(t))
    if lit_secs and (len(m_pos) / len(lit_secs) < 0.5 or any(m_pos[i] > m_pos[i + 1] for i in range(len(m_pos) - 1))):
        warnings.append(_iss("SECTION_ALIGNMENT", f"Section alignment: {len(m_pos)}/{len(lit_secs)} covered.", uncovered_sections=uncov[:8]))

    miss_e = [e for e, kws in FIVE_Q_ELEMS.items() if not (any(kw in low for kw in kws) or (e == "core_mechanism" and m_pos))]
    if miss_e:
        warnings.append(_iss("FIVE_QUESTION_COVERAGE", f"Missing 5-question card / traceability coverage: {', '.join(miss_e)}.", missing=miss_e))

    raw_findings = res.get("findings")
    miss_c = [
        f"findings[{i}]"
        for i, it in (enumerate(raw_findings) if isinstance(raw_findings, list) else [])
        if isinstance(it, dict) and len(str(it.get("conditions") or it.get("preconditions") or it.get("condition") or "").strip()) < 4
    ]
    lns, bare, cond = combined.splitlines(), 0, 0
    for i, ln in enumerate(lns):
        if re.search(r"(?:\d+(?:\.\d+)?%|outperform|improves?|提升|下降|优于|达到)", ln, re.I):
            win = " ".join(lns[max(0, i - 1) : min(len(lns), i + 2)]).lower()
            cond += int(any(ck in win for ck in CONDITION_KWS))
            bare += int(not any(ck in win for ck in CONDITION_KWS))
    if miss_c or (bare > 0 and cond == 0):
        warnings.append(_iss("FINDING_CONDITION_BINDING", "Findings lack explicit preconditions (dataset, sample, baseline, or setting).", details=miss_c[:6]))

    if sum(any(m in low for m in grp) for grp in (VOICE_EV, VOICE_SP, VOICE_CR)) < 2:
        warnings.append(_iss("THREE_VOICE_SEPARATION", "Three-voice separation (本文实证/原文引述 vs 作者推测 vs 读者评注) is weak or missing."))

    docs = [d for d in index.get("documents", []) if isinstance(d, dict)]
    all_units = [u for d in docs for u in d.get("units", []) if isinstance(u, dict)]
    units_by_sid = {d.get("source_id", ""): [u for u in d.get("units", []) if isinstance(u, dict)] for d in docs if d.get("source_id")}
    corpus_by_sid = {sid: _norm_q("\n".join(u.get("text", "") for u in us)) for sid, us in units_by_sid.items()}
    corpus_norm = _norm_q("\n".join(u.get("text", "") for u in all_units))

    quotes_with_sid: list[tuple[str | None, str]] = []
    def walk_q(node: Any, cur_sid: str | None = None) -> None:
        if isinstance(node, dict):
            anc_m = re.search(r"\[(S\d+)\b", str(node.get("anchor", "")))
            nsid = anc_m.group(1) if anc_m else cur_sid
            for k, v in node.items():
                if k in {"quote", "verbatim", "excerpt"} and isinstance(v, str) and len(v.strip()) >= 12:
                    quotes_with_sid.append((nsid, v.strip()))
                else:
                    walk_q(v, nsid)
        elif isinstance(node, list):
            for x in node:
                walk_q(x, cur_sid)
    walk_q(res)
    for m in QUOTE_BLOCK_RE.finditer(combined):
        q = (m.group(1) or m.group(2) or "").strip().strip('"\'“”‘’')
        if len(q) >= 14 and not q.startswith("["):
            line_start = combined.rfind("\n", 0, m.start()) + 1
            prev_line = combined[max(0, combined.rfind("\n", 0, max(0, line_start - 1))) : line_start]
            sm = re.search(r"\[(S\d+)\b", combined[line_start : m.end()] + " " + prev_line)
            quotes_with_sid.append((sm.group(1) if sm else None, q))

    unmatched_details: list[dict[str, Any]] = []
    for qsid, q in quotes_with_sid[:30]:
        nq = _norm_q(q)
        if len(nq) < 12 or not corpus_norm: continue
        tc = corpus_by_sid.get(qsid, corpus_norm) if qsid and qsid in corpus_by_sid else corpus_norm
        tu = units_by_sid.get(qsid, all_units) if qsid and qsid in units_by_sid else all_units
        if nq not in tc:
            item: dict[str, Any] = {"quote": q[:90]}
            if qsid and qsid in corpus_by_sid and nq in corpus_norm: item["reason"] = f"quote_not_in_cited_source_{qsid}"
            if closest := _find_closest_snippet(q, tu): item["closest_snippet"] = closest
            unmatched_details.append(item)

    pdf_pages = {d["file"]: d["page_count"] for d in docs if d.get("page_count") and d.get("file")}
    sid_pages = {d["source_id"]: d["page_count"] for d in docs if d.get("page_count") and d.get("source_id")}
    src_eids = {d["source_id"]: set(d.get("element_ids", [])) for d in docs if d.get("element_ids") and d.get("source_id")}
    max_p, bad_refs = (max(pdf_pages.values()) if pdf_pages else None), []
    for m in PAGE_REF_RE.finditer(combined):
        sm, ps, fm, pf, pz = m.groups()
        if sm and ps:
            if (sp := sid_pages.get(sm)) is not None and not (1 <= (pn := int(ps)) <= sp): bad_refs.append(f"[{sm} p.{pn}]")
        else:
            pn = int(pf or pz)
            if (fm and fm in pdf_pages and not (1 <= pn <= pdf_pages[fm])) or (not fm and max_p is not None and not (1 <= pn <= max_p)):
                bad_refs.append(f"{fm or 'p.'}:{pn}")
    for m in ELEM_ID_REF_RE.finditer(combined):
        if m.group(1) in src_eids and m.group(2) not in src_eids[m.group(1)]: bad_refs.append(f"[{m.group(1)} #{m.group(2)}]")
    if unmatched_details or bad_refs:
        warnings.append(_iss("ANCHOR_QUOTE_CHECK", f"Anchor check: {len(unmatched_details)} unmatched quote(s), {len(bad_refs)} invalid page/id ref(s).", unmatched_quotes=unmatched_details[:5], invalid_refs=bad_refs[:6]))

    num_stats = run_numeric_audit(combined, index, warnings, res=res)
    lit_docs = [d for d in docs if d.get("role") == "literature"]
    if len(lit_docs) >= 2:
        has_tbl = bool(re.search(r"^\s*\|.+\|\s*\n\s*\|(?:\s*:?-+:?\s*\|)+", combined, re.M)) or ("\\begin{tabular}" in combined)
        has_syn = any(k in low for k in ("comparison", "matrix", "across papers", "synthesis", "横向", "对比", "比较矩阵", "综合"))
        cited = sum(1 for d in lit_docs if Path(d["file"]).stem.lower() in low or d["file"].lower() in low or d.get("source_id", "").lower() in low)
        if not (has_tbl or (has_syn and cited >= 2)):
            warnings.append(_iss("MULTI_PAPER_NO_SYNTHESIS", f"Input has {len(lit_docs)} papers without a cross-paper comparison matrix."))
    return {"substantive_sections": len(lit_secs), "sections_covered": len(m_pos), "quotes_checked": len(quotes_with_sid[:30]), "quotes_unmatched": len(unmatched_details), "numeric_audit": num_stats}


def _read_strict_utf8_confined(path: Path, root: Path) -> str:
    if path.is_symlink(): raise PermissionError(f"Symlink disallowed in output dir: {path}")
    resolved = path.resolve()
    if resolved != root and not resolved.is_relative_to(root): raise PermissionError(f"Path escapes root {root}: {resolved}")
    if not resolved.is_file(): raise FileNotFoundError(f"Not a regular file: {resolved}")
    return resolved.read_bytes().decode("utf-8")


def verify(input_dir: Path, work_dir: Path, output_dir: Path, explicit_notes: str | None = None) -> tuple[int, dict[str, Any]]:
    errors, warnings, raw_case, index = [], [], {}, {}
    if (input_dir / "case.json").is_file():
        try:
            if isinstance(ld := json.loads(extract_lit.safe_read_text(input_dir / "case.json")), dict): raw_case = ld
        except Exception: pass
    if (work_dir / "lit_index.json").is_file():
        try:
            li = json.loads(extract_lit.safe_read_text(work_dir / "lit_index.json"))
            if isinstance(li, dict) and isinstance(li.get("documents"), list): index = li
        except Exception: index = {}
    if not index: index = extract_lit.build_index(input_dir)

    fresh_contract = extract_lit.parse_output_contract(raw_case) if raw_case else (index.get("contract") if isinstance(index.get("contract"), dict) else {})
    out_root, res_path, res = output_dir.resolve(), output_dir / "result.json", None
    if not res_path.exists() and not res_path.is_symlink():
        errors.append(_iss("RESULT_MISSING", f"Required output not found: {res_path}"))
    else:
        try:
            loaded = load_strict_json(_read_strict_utf8_confined(res_path, out_root))
            if not isinstance(loaded, dict): errors.append(_iss("RESULT_NOT_OBJECT", "result.json root must be a JSON object."))
            else: res = loaded
        except StrictJSONError as exc: errors.append(_iss(exc.code, str(exc)))
        except (PermissionError, FileNotFoundError, UnicodeDecodeError, OSError) as exc: errors.append(_iss("RESULT_INVALID_READ", f"Cannot safely read result.json: {exc}"))

    checked_files, q_summary = [], {}
    if res is not None:
        checked_files.append(str(res_path))
        exp_cid, got_cid = str(raw_case.get("case_id") or index.get("case_id") or "").strip(), res.get("case_id")
        if got_cid is None or (isinstance(got_cid, str) and not got_cid.strip()):
            errors.append(_iss("CASE_ID_MISSING", "result.json missing non-empty 'case_id'."))
        elif not isinstance(got_cid, str):
            errors.append(_iss("CASE_ID_MISMATCH", f"case_id must be string, got '{type(got_cid).__name__}'."))
        elif exp_cid and got_cid.strip() != exp_cid:
            errors.append(_iss("CASE_ID_MISMATCH", f"case_id mismatch: expected '{exp_cid}', got '{got_cid.strip()}'."))

        validate_contract(res, fresh_contract, raw_case, errors, warnings)
        chunks: list[str] = []
        def collect(n: Any) -> None:
            if isinstance(n, str): chunks.append(n)
            elif isinstance(n, list): [collect(x) for x in n]
            elif isinstance(n, dict): [collect(v) for k, v in n.items() if k not in {"case_id", "status"}]
        collect(res)
        note_texts = ["\n".join(chunks)]

        for sk, raw_p, dp, in_bounds in discover_deliverables(res, output_dir, explicit_notes, contract=fresh_contract):
            if not in_bounds:
                errors.append(_iss("DELIVERABLE_PATH_ESCAPE", f"Deliverable ({sk}) escapes output directory or is remote URL: {raw_p}", target=raw_p)); continue
            if dp.name == "__EMPTY__" or dp.is_symlink() or not dp.is_file():
                errors.append(_iss("DELIVERABLE_FILE_MISSING", f"Deliverable ({sk}) missing or non-regular: {raw_p or dp}", target=str(dp))); continue
            checked_files.append(str(dp))
            try: content = _read_strict_utf8_confined(dp, out_root)
            except (PermissionError, UnicodeDecodeError, OSError) as exc:
                errors.append(_iss("DELIVERABLE_READ_ERROR", f"Deliverable ({sk}) unreadable UTF-8 regular file: {exc}", target=str(dp))); continue
            if not content.strip():
                errors.append(_iss("DELIVERABLE_FILE_EMPTY", f"Deliverable ({sk}) empty: {dp}", target=str(dp))); continue
            check_text_hygiene(content, dp.name, errors); note_texts.append(content)

        for k, v in res.items():
            if isinstance(v, str) and len(v) >= 20: check_text_hygiene(v, f"result.json.{k}", errors)
        q_summary = run_quality_warnings("\n\n".join(t for t in note_texts if t.strip()), res, index, warnings)

    code = 1 if errors else 0
    report = {
        "ok": code == 0, "exit_code": code, "case_id": str(raw_case.get("case_id") or index.get("case_id") or "").strip(),
        "checked_files": checked_files, "error_count": len(errors), "warning_count": len(warnings),
        "errors": errors, "warnings": warnings, "summary": q_summary,
    }
    if work_dir.is_symlink(): raise PermissionError(f"Refusing symlink work dir: {work_dir}")
    wr = work_dir.resolve()
    if wr == out_root or wr.is_relative_to(out_root): raise PermissionError(f"$WORK ({wr}) must not overlap or reside inside $OUTPUT ({out_root}).")
    work_dir.mkdir(parents=True, exist_ok=True)
    extract_lit._atomic_write_text(work_dir / "verify_report.json", json.dumps(report, ensure_ascii=False, indent=2))
    return code, report


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only validator for r10 v2.1.0 outputs.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--notes", default=None, help="Optional explicit external notes path inside $OUTPUT")
    args = ap.parse_args()
    code, report = verify(Path(args.input), Path(args.work), Path(args.output), explicit_notes=args.notes)
    print(json.dumps({
        "ok": report["ok"], "exit_code": code, "error_count": report["error_count"],
        "warning_count": report["warning_count"], "errors": report["errors"][:5],
        "warnings": report["warnings"][:6], "report_path": str(Path(args.work) / "verify_report.json"),
    }, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
