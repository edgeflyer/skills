#!/usr/bin/env python3
"""Strictly read-only contract and translation quality validator for r03 v2.

Validates $OUTPUT/result.json and translation deliverables against $INPUT/case.json
and $WORK/trans_index.json (or an on-the-fly read-only extraction of $INPUT).
Writes ONLY $WORK/verify_report.json. NEVER modifies $OUTPUT/result.json or
any translation deliverable.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import trans_extract as tx  # noqa: E402

PID_MARKER_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,6}\s*)?(?:<!--\s*)?\[?(P\d{3,4})\]?(?:\s*-->)?(?:\s*[:：|\-–—]|\s*\(|\s|$)",
    re.MULTILINE,
)
MD_TABLE_ROW_RE = re.compile(r"^\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|")
VERBATIM_TEX_ENVS = frozenset({"verbatim", "verbatim*", "lstlisting", "minted", "comment"})
FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９．％（）－＋：；，", "0123456789.%()-+:;,")


def _issue(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def _to_halfwidth(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(FULLWIDTH_TRANS)


def _check_type(val: Any, expected: str) -> bool:
    if not expected or expected == "any":
        return True
    for p in (x.strip().lower() for x in expected.split("|") if x.strip()):
        if (p in ("string", "str") and isinstance(val, str)) or (p in ("boolean", "bool") and isinstance(val, bool)) or (p in ("array", "list") and isinstance(val, list)) or (p in ("object", "dict") and isinstance(val, dict)) or (p == "null" and val is None):
            return True
        if p in ("integer", "int") and isinstance(val, int) and not isinstance(val, bool):
            return True
        if p in ("number", "float") and isinstance(val, (int, float)) and not isinstance(val, bool):
            return True
    return False


def _validate_schema_node(val: Any, schema: dict[str, Any], path_label: str, errors: list[dict[str, Any]], is_uncertainty: bool = False) -> None:
    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        if is_uncertainty and isinstance(val, (list, dict)):
            pass
        elif not _check_type(val, expected_type):
            errors.append(_issue("CONTRACT_TYPE_MISMATCH", f"Field '{path_label}' expected type '{expected_type}', got '{type(val).__name__}'.", field=path_label))
            return

    if isinstance(schema.get("enum"), list) and val not in schema["enum"]:
        errors.append(_issue("CONTRACT_ENUM_VIOLATION", f"Field '{path_label}' value {val!r} not in allowed enum {schema['enum']}.", field=path_label))
    if "const" in schema and val != schema["const"]:
        errors.append(_issue("CONTRACT_CONST_VIOLATION", f"Field '{path_label}' value {val!r} does not match required const {schema['const']!r}.", field=path_label))

    if isinstance(val, dict):
        for rk in schema.get("required", []) if isinstance(schema.get("required"), list) else []:
            if isinstance(rk, str) and rk not in tx.META_CONTRACT_KEYS and (rk not in val or val[rk] is None):
                errors.append(_issue("CONTRACT_NESTED_REQUIRED_MISSING", f"Nested required field '{path_label}.{rk}' is missing.", field=f"{path_label}.{rk}"))
        props = schema.get("properties")
        if isinstance(props, dict):
            for pk, pspec in props.items():
                if pk in val and isinstance(pspec, dict) and pk not in tx.META_CONTRACT_KEYS:
                    _validate_schema_node(val[pk], pspec, f"{path_label}.{pk}", errors, is_uncertainty=(pk == "uncertainty"))

    if isinstance(val, list) and isinstance(schema.get("items"), dict):
        for idx, item in enumerate(val[:200]):
            _validate_schema_node(item, schema["items"], f"{path_label}[{idx}]", errors)


def validate_contract(result_obj: dict[str, Any], contract: dict[str, Any], errors: list[dict[str, Any]]) -> None:
    """Validate case_id and recursive output_contract rules on result_obj."""
    expected_cid = contract.get("case_id", "")
    actual_cid = result_obj.get("case_id")
    if expected_cid:
        if not actual_cid:
            errors.append(_issue("CASE_ID_MISSING", f"Missing 'case_id' (expected '{expected_cid}').", field="case_id"))
        elif str(actual_cid) != expected_cid:
            errors.append(_issue("CASE_ID_MISMATCH", f"case_id '{actual_cid}' does not match case.json '{expected_cid}'.", field="case_id"))

    for req_field in contract.get("required_fields", []):
        if req_field not in result_obj or result_obj[req_field] is None:
            errors.append(_issue("CONTRACT_REQUIRED_MISSING", f"Required top-level field '{req_field}' is missing.", field=req_field))
        elif isinstance(result_obj[req_field], str) and not result_obj[req_field].strip():
            errors.append(_issue("CONTRACT_REQUIRED_MISSING", f"Required top-level string field '{req_field}' is empty.", field=req_field))

    fields_spec, nested_schemas = contract.get("fields", {}), contract.get("nested_schemas", {})
    for fname, spec in fields_spec.items():
        if fname not in result_obj:
            continue
        merged_schema = dict(spec)
        if fname in nested_schemas and isinstance(nested_schemas[fname], dict):
            merged_schema.update(nested_schemas[fname])
        _validate_schema_node(result_obj[fname], merged_schema, fname, errors, is_uncertainty=(fname == "uncertainty"))


def _resolve_declared_files(
    result_obj: dict[str, Any],
    contract: dict[str, Any],
    output_dir: Path,
    work_dir: Path,
    explicit_translation: Path | None,
) -> tuple[list[tuple[str, Path]], list[dict[str, Any]]]:
    candidates: list[tuple[str, str]] = []
    file_fields = set(contract.get("file_fields", []))
    for k, v in result_obj.items():
        if isinstance(v, str) and v.strip():
            if k in file_fields or k in ("translation_file", "bilingual_file", "output_file", "deliverable_file", "glossary_file") or (k.endswith(("_file", "_path")) and "." in Path(v).name):
                candidates.append((k, v.strip()))
        elif k in ("artifacts", "deliverables", "files") and isinstance(v, list):
            for idx, item in enumerate(v):
                if isinstance(item, str) and item.strip():
                    candidates.append((f"{k}[{idx}]", item.strip()))
                elif isinstance(item, dict) and isinstance(item.get("path"), str):
                    candidates.append((f"{k}[{idx}].path", item["path"].strip()))

    def _find_path(raw_str: str) -> Path:
        p = Path(raw_str)
        if p.is_absolute():
            return p
        for base in (output_dir, work_dir, output_dir.parent):
            if (base / p).exists():
                return base / p
        return output_dir / p

    resolved, missing_or_empty, seen = [], [], set()
    for field_name, raw_str in candidates:
        p = _find_path(raw_str)
        if not p.exists():
            missing_or_empty.append(_issue("DELIVERABLE_MISSING", f"Declared deliverable '{raw_str}' ({field_name}) does not exist.", field=field_name, path=str(p)))
        elif p.is_file():
            if p.stat().st_size == 0 or not tx.read_text_safe(p).strip():
                missing_or_empty.append(_issue("DELIVERABLE_EMPTY", f"Declared deliverable '{raw_str}' ({field_name}) is empty.", field=field_name, path=str(p)))
            elif p.resolve() not in seen:
                seen.add(p.resolve())
                resolved.append((field_name, p))

    if explicit_translation is not None:
        if not explicit_translation.exists():
            missing_or_empty.append(_issue("DELIVERABLE_MISSING", f"--translation file '{explicit_translation}' does not exist.", path=str(explicit_translation)))
        elif explicit_translation.stat().st_size == 0 or not tx.read_text_safe(explicit_translation).strip():
            missing_or_empty.append(_issue("DELIVERABLE_EMPTY", f"--translation file '{explicit_translation}' is empty.", path=str(explicit_translation)))
        elif explicit_translation.resolve() not in seen:
            seen.add(explicit_translation.resolve())
            resolved.append(("--translation", explicit_translation))

    return resolved, missing_or_empty


def check_text_integrity(text: str, label: str, is_tex: bool, errors: list[dict[str, Any]]) -> None:
    """Check garbled characters, unclosed code fences, and mismatched LaTeX environments."""
    repl, pua, cid, ctrl = text.count("\ufffd"), len(tx.PUA_RE.findall(text)), len(tx.CID_RE.findall(text)), len(tx.CTRL_RE.findall(text))
    if repl or pua or cid or ctrl:
        errors.append(_issue("GARBLED_TEXT", f"Garbled characters detected in {label} (U+FFFD={repl}, PUA={pua}, CID={cid}, CTRL={ctrl}).", source=label))

    lines = text.splitlines()
    if not is_tex:
        fence_char, fence_start = None, 0
        for idx, ln in enumerate(lines, start=1):
            st = ln.strip()
            if st.startswith("```") or st.startswith("~~~"):
                tok = st[:3]
                if fence_char is None:
                    fence_char, fence_start = tok, idx
                elif tok == fence_char:
                    fence_char = None
        if fence_char is not None:
            errors.append(_issue("UNCLOSED_CODE_FENCE", f"Unclosed Markdown code fence '{fence_char}' opened at line {fence_start} in {label}.", source=label, line=fence_start))

    stack: list[tuple[str, int]] = []
    in_fence, fence_tok, in_verbatim = False, "", None
    for lno, raw_ln in enumerate(lines, start=1):
        st = raw_ln.strip()
        if not is_tex:
            if st.startswith("```") or st.startswith("~~~"):
                tok = st[:3]
                if not in_fence:
                    in_fence, fence_tok = True, tok
                elif tok == fence_tok:
                    in_fence = False
                continue
            if in_fence:
                continue
            scan_ln = re.sub(r"`[^`\n]*`", " ", raw_ln)
        else:
            scan_ln = tx._strip_tex_comment_line(raw_ln)

        if in_verbatim:
            if re.search(rf"\\end\{{{re.escape(in_verbatim)}\}}", scan_ln):
                in_verbatim = None
            continue

        for m in re.finditer(r"\\(begin|end)\{([A-Za-z0-9_*]+)\}", scan_ln):
            kind, env = m.group(1), m.group(2)
            if kind == "begin":
                if env in VERBATIM_TEX_ENVS:
                    in_verbatim = env
                    break
                stack.append((env, lno))
            else:
                if not stack:
                    errors.append(_issue("LATEX_ENV_MISMATCH", f"Unexpected \\end{{{env}}} at line {lno} in {label} with empty stack.", source=label, line=lno))
                    return
                top_env, top_ln = stack.pop()
                if top_env != env:
                    errors.append(_issue("LATEX_ENV_MISMATCH", f"Mismatched LaTeX environment in {label}: \\begin{{{top_env}}} (L{top_ln}) closed by \\end{{{env}}} (L{lno}).", source=label, line=lno))
                    return

    if in_verbatim:
        errors.append(_issue("LATEX_ENV_MISMATCH", f"Unclosed LaTeX verbatim environment '{in_verbatim}' in {label}.", source=label))
    elif stack:
        top_env, top_ln = stack[-1]
        errors.append(_issue("LATEX_ENV_MISMATCH", f"Unclosed LaTeX environment \\begin{{{top_env}}} opened at line {top_ln} in {label}.", source=label, line=top_ln))


def _extract_translation_from_bilingual_block(block: str) -> str:
    trans_lines, source_lines, mode = [], [], None
    for ln in block.splitlines():
        s = ln.strip()
        if re.match(r"^(?:[-*]\s*)?(?:\*\*)?(?:原文|Source|Original)(?:\*\*)?\s*[:：]", s, re.IGNORECASE):
            mode = "src"
            rest = re.sub(r"^(?:[-*]\s*)?(?:\*\*)?(?:原文|Source|Original)(?:\*\*)?\s*[:：]\s*", "", s, flags=re.IGNORECASE)
            if rest:
                source_lines.append(rest)
        elif re.match(r"^(?:[-*]\s*)?(?:\*\*)?(?:译文|Translation|Target)(?:\*\*)?\s*[:：]", s, re.IGNORECASE):
            mode = "tgt"
            rest = re.sub(r"^(?:[-*]\s*)?(?:\*\*)?(?:译文|Translation|Target)(?:\*\*)?\s*[:：]\s*", "", s, flags=re.IGNORECASE)
            if rest:
                trans_lines.append(rest)
        elif s.startswith(">") and mode is None:
            source_lines.append(s.lstrip("> "))
        elif mode == "src":
            source_lines.append(s)
        else:
            trans_lines.append(ln)
    return "\n".join(trans_lines).strip() if (trans_lines and source_lines) else block.strip()


def extract_aligned_translations(
    result_obj: dict[str, Any],
    deliverables: list[tuple[str, Path]],
    contract: dict[str, Any],
) -> tuple[dict[str, str], str, list[str]]:
    pid_map: dict[str, str] = {}
    duplicates: list[str] = []
    corpus_parts: list[str] = []

    for key in ("aligned_paragraphs", "paragraphs", "translations", "segments"):
        val = result_obj.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    pid = item.get("pid") or item.get("id") or item.get("unit_id")
                    t_txt = item.get("translation") or item.get("target") or item.get("zh") or item.get("en") or item.get("text") or ""
                    if isinstance(pid, str) and re.match(r"^P\d{3,4}$", pid.strip()):
                        pnorm = pid.strip()
                        if pnorm in pid_map:
                            duplicates.append(pnorm)
                        pid_map[pnorm] = str(t_txt)
        elif isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str) and re.match(r"^P\d{3,4}$", k.strip()):
                    pnorm = k.strip()
                    if pnorm in pid_map:
                        duplicates.append(pnorm)
                    pid_map[pnorm] = str(v if not isinstance(v, dict) else (v.get("translation") or v.get("target") or ""))

    for _, fpath in deliverables:
        content = tx.read_text_safe(fpath)
        corpus_parts.append(content)
        matches = list(PID_MARKER_RE.finditer(content))
        for idx, m in enumerate(matches):
            pid = m.group(1)
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
            tgt_text = _extract_translation_from_bilingual_block(content[m.end():end].strip())
            if pid in pid_map and pid_map[pid].strip():
                duplicates.append(pid)
            else:
                pid_map[pid] = tgt_text

    inline_candidates = list(dict.fromkeys(list(contract.get("inline_text_candidates", [])) + ["translation", "translated_text", "bilingual_markdown", "translated_markdown", "body", "content"]))
    for key in inline_candidates:
        v = result_obj.get(key)
        if isinstance(v, str) and v.strip():
            corpus_parts.append(v)
            if not pid_map:
                matches = list(PID_MARKER_RE.finditer(v))
                for idx, m in enumerate(matches):
                    pid = m.group(1)
                    end = matches[idx + 1].start() if idx + 1 < len(matches) else len(v)
                    if pid in pid_map:
                        duplicates.append(pid)
                    pid_map[pid] = _extract_translation_from_bilingual_block(v[m.end():end].strip())

    if not corpus_parts and pid_map:
        corpus_parts.append("\n\n".join(pid_map.values()))
    return pid_map, "\n\n".join(corpus_parts), sorted(set(duplicates))


def load_glossary(
    explicit_glossary: Path | None,
    result_obj: dict[str, Any],
    work_dir: Path,
    output_dir: Path,
    deliverable_texts: list[str],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []

    def _ingest_json(data: Any) -> None:
        raw_list = (data.get("terms") or data.get("glossary") or data.get("entries")) if isinstance(data, dict) else data
        if isinstance(raw_list, dict):
            for k, v in raw_list.items():
                entries.append({"source": str(k), "target": str(v), "keep_original": str(k) == str(v), "exceptions": []})
        elif isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, dict):
                    src = item.get("source") or item.get("term") or item.get("en") or ""
                    tgt = item.get("target") or item.get("translation") or item.get("zh") or ""
                    if src and (tgt or item.get("keep_original")):
                        ex = item.get("exceptions") or item.get("exception_pids") or []
                        entries.append({"source": str(src), "target": str(tgt or src), "keep_original": bool(item.get("keep_original", False)), "exceptions": [str(x) for x in ex] if isinstance(ex, list) else []})

    if explicit_glossary and explicit_glossary.exists():
        try:
            _ingest_json(json.loads(tx.read_text_safe(explicit_glossary)))
        except Exception:
            pass
    if not entries and "glossary" in result_obj:
        _ingest_json(result_obj["glossary"])
    if not entries:
        for cand in (work_dir / "glossary.json", output_dir / "glossary.json"):
            if cand.exists():
                try:
                    _ingest_json(json.loads(tx.read_text_safe(cand)))
                    if entries:
                        break
                except Exception:
                    pass
    if not entries:
        for txt in deliverable_texts:
            if not re.search(r"(?:术语表|Glossary)", txt, re.IGNORECASE):
                continue
            for ln in txt.splitlines():
                m = MD_TABLE_ROW_RE.match(ln.strip())
                if m:
                    c1, c2 = m.group(1).strip(), m.group(2).strip()
                    if c1 and c2 and not c1.startswith("-") and c1.lower() not in ("term", "source", "english", "原文", "术语"):
                        entries.append({"source": c1, "target": c2, "keep_original": c1 == c2, "exceptions": []})
    return entries


def _normalize_citation_token(tok: str) -> str:
    t = re.sub(r"\s+等\s*", " et al. ", _to_halfwidth(tok).strip())
    return re.sub(r"\s+", " ", re.sub(r"[，,]\s*", ", ", t)).lower()


def _compare_anchors_for_unit(src_unit: dict[str, Any], tgt_text: str, warnings: list[dict[str, Any]]) -> None:
    pid, src_a = src_unit["pid"], src_unit["anchors"]
    tgt_hw = _to_halfwidth(tgt_text)
    tgt_a = tx.extract_anchors(tgt_hw)

    tgt_nums = set(tgt_a["numbers_and_units"])
    tgt_raw_digits = set(re.findall(r"[-+]?\d[\d,]*(?:\.\d+)?", tgt_hw.replace(",", "")))
    missing_nums = []
    for num_tok in src_a["numbers_and_units"]:
        bm = re.match(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", num_tok)
        core = bm.group(0) if bm else num_tok
        if num_tok not in tgt_nums and core not in tgt_raw_digits and num_tok not in tgt_hw:
            missing_nums.append(num_tok)
    if missing_nums:
        warnings.append(_issue("NUMBER_MISSING", f"{pid}: source numeric/unit token(s) missing in translation: {', '.join(missing_nums[:6])}.", pid=pid, missing=missing_nums[:6]))

    if src_a["formulas"]:
        tgt_f_norm = {re.sub(r"\s+", "", f) for f in tgt_a["formulas"]}
        tgt_compact = re.sub(r"\s+", "", tgt_hw)
        missing_f = [f[:48] for f in src_a["formulas"] if re.sub(r"\s+", "", f) not in tgt_f_norm and re.sub(r"\s+", "", f) not in tgt_compact]
        if missing_f:
            warnings.append(_issue("FORMULA_MISSING", f"{pid}: formula(s) may be altered or missing: {', '.join(missing_f[:3])}.", pid=pid, missing=missing_f[:3]))

    if src_a["citations"]:
        tgt_cites = {_normalize_citation_token(c) for c in tgt_a["citations"]}
        missing_c = []
        for c in src_a["citations"]:
            cn = _normalize_citation_token(c)
            if cn in tgt_cites or (c.startswith("[") and c in tgt_hw):
                continue
            m_ay = re.match(r"^([a-z'\-]+).*?((?:19|20)\d{2}[a-z]?)$", cn)
            if m_ay and re.search(rf"{re.escape(m_ay.group(1))}.{{0,25}}{m_ay.group(2)}", tgt_hw, re.IGNORECASE):
                continue
            missing_c.append(c)
        if missing_c:
            warnings.append(_issue("CITATION_MISSING", f"{pid}: citation(s) missing in translation: {', '.join(missing_c[:5])}.", pid=pid, missing=missing_c[:5]))

    if src_a["fig_table_refs"]:
        tgt_ft = {(x["kind"], x["number"].lower()) for x in tgt_a["fig_table_refs"]}
        missing_ft = [r["raw"] for r in src_a["fig_table_refs"] if (r["kind"], r["number"].lower()) not in tgt_ft]
        if missing_ft:
            warnings.append(_issue("FIG_TABLE_REF_MISSING", f"{pid}: figure/table/section reference(s) missing: {', '.join(missing_ft[:4])}.", pid=pid, missing=missing_ft[:4]))

    if src_a["urls_dois"]:
        missing_u = [u for u in src_a["urls_dois"] if u not in tgt_hw]
        if missing_u:
            warnings.append(_issue("URL_DOI_MISSING", f"{pid}: URL/DOI missing in translation: {', '.join(missing_u[:3])}.", pid=pid, missing=missing_u[:3]))

    if src_a["negation_cues"] and not tgt_a["negation_cues"]:
        warnings.append(_issue("NEGATION_MAYBE_LOST", f"{pid}: source has negation cue(s) {src_a['negation_cues'][:3]} but none detected in translation.", pid=pid))
    if src_a["hedging_cues"] and not tgt_a["hedging_cues"]:
        warnings.append(_issue("HEDGING_MAYBE_SHIFTED", f"{pid}: source has hedging cue(s) {src_a['hedging_cues'][:3]} but none detected in translation.", pid=pid))


def _check_glossary_consistency(
    glossary: list[dict[str, Any]],
    in_scope_units: list[dict[str, Any]],
    pid_map: dict[str, str],
    full_corpus: str,
    warnings: list[dict[str, Any]],
) -> dict[str, int]:
    checked, hits = 0, 0
    for g in glossary:
        src, tgt = g["source"].strip(), g["target"].strip()
        if not src or not tgt:
            continue
        checked += 1
        exc = set(g.get("exceptions", []))
        src_pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(src)}(?![A-Za-z0-9_])", re.IGNORECASE)
        if pid_map:
            missing_pids = []
            for u in in_scope_units:
                pid = u["pid"]
                if pid in exc or u["unit_type"] in ("code", "equation"):
                    continue
                if src_pat.search(u["text"]) and pid in pid_map and pid_map[pid].strip():
                    hits += 1
                    if tgt.lower() not in pid_map[pid].lower():
                        missing_pids.append(pid)
            if missing_pids:
                warnings.append(_issue("TERM_INCONSISTENCY", f"Glossary term '{src}' -> '{tgt}' not consistently applied in {', '.join(missing_pids[:6])}.", term=src, expected_target=tgt, pids=missing_pids[:10]))
        elif full_corpus and not g.get("keep_original") and src_pat.search(full_corpus) and tgt.lower() not in full_corpus.lower():
            warnings.append(_issue("TERM_INCONSISTENCY", f"Glossary term '{src}' expected as '{tgt}' was not found in translation output.", term=src, expected_target=tgt))
    return {"glossary_terms": checked, "term_paragraph_hits": hits}


def verify_workspace(
    input_dir: Path,
    work_dir: Path,
    output_dir: Path,
    explicit_translation: Path | None = None,
    explicit_glossary: Path | None = None,
) -> dict[str, Any]:
    """Run read-only validation and write ONLY $WORK/verify_report.json."""
    work_dir.mkdir(parents=True, exist_ok=True)
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    case_data: dict[str, Any] = {}
    if (input_dir / "case.json").exists():
        try:
            loaded = json.loads(tx.read_text_safe(input_dir / "case.json"))
            if isinstance(loaded, dict):
                case_data = loaded
        except Exception:
            pass
    contract = tx.parse_case_contract(case_data)

    index_path = work_dir / "trans_index.json"
    if index_path.exists():
        try:
            index_obj = json.loads(tx.read_text_safe(index_path))
        except Exception:
            index_obj = tx.extract_workspace(input_dir, work_dir, output_dir)
    else:
        index_obj = tx.extract_workspace(input_dir, work_dir, output_dir)

    result_path = output_dir / "result.json"
    result_obj: dict[str, Any] | None = None
    if not result_path.exists():
        errors.append(_issue("RESULT_MISSING", f"Missing required result file: {result_path}", path=str(result_path)))
    else:
        try:
            raw_res = json.loads(tx.read_text_safe(result_path))
            if not isinstance(raw_res, dict):
                errors.append(_issue("RESULT_ROOT_NOT_OBJECT", "result.json root must be a JSON object.", path=str(result_path)))
            else:
                result_obj = raw_res
        except Exception as exc:
            errors.append(_issue("RESULT_INVALID_JSON", f"result.json is not valid JSON: {exc}", path=str(result_path)))

    deliverables: list[tuple[str, Path]] = []
    pid_map: dict[str, str] = {}
    full_corpus = ""
    glossary_stats = {"glossary_terms": 0, "term_paragraph_hits": 0}

    if result_obj is not None:
        validate_contract(result_obj, contract, errors)
        deliverables, deliv_errs = _resolve_declared_files(result_obj, contract, output_dir, work_dir, explicit_translation)
        errors.extend(deliv_errs)

        deliverable_texts: list[str] = []
        for field_name, fpath in deliverables:
            txt = tx.read_text_safe(fpath)
            deliverable_texts.append(txt)
            check_text_integrity(txt, f"{field_name}({fpath.name})", is_tex=fpath.suffix.lower() in (".tex", ".latex"), errors=errors)

        for inline_k in set(contract.get("inline_text_candidates", [])) | {"translation", "translated_text", "bilingual_markdown"}:
            iv = result_obj.get(inline_k)
            if isinstance(iv, str) and iv.strip():
                check_text_integrity(iv, f"result.json.{inline_k}", is_tex=False, errors=errors)

        pid_map, full_corpus, duplicate_pids = extract_aligned_translations(result_obj, deliverables, contract)
        if duplicate_pids:
            warnings.append(_issue("DUPLICATE_PARAGRAPH", f"Duplicate paragraph ID(s) in translation: {', '.join(duplicate_pids[:8])}.", pids=duplicate_pids))

        in_scope_units = [p for p in index_obj.get("paragraphs", []) if p.get("in_scope", True)]
        if pid_map and in_scope_units:
            missing_pids, empty_pids = [], []
            for u in in_scope_units:
                pid = u["pid"]
                if pid not in pid_map:
                    missing_pids.append(pid)
                elif not pid_map[pid].strip():
                    empty_pids.append(pid)
                else:
                    tgt, src = pid_map[pid].strip(), u["text"].strip()
                    if u["unit_type"] in ("paragraph", "caption") and len(src) >= 80 and tgt == src and u.get("lang_hint") in ("en", "zh"):
                        warnings.append(_issue("UNTRANSLATED_BLOCK", f"{pid}: translation is identical to source paragraph ({len(src)} chars).", pid=pid))
                    _compare_anchors_for_unit(u, tgt, warnings)
            if missing_pids:
                warnings.append(_issue("MISSING_PARAGRAPHS", f"{len(missing_pids)}/{len(in_scope_units)} in-scope paragraph(s) missing translation: {', '.join(missing_pids[:10])}.", missing_count=len(missing_pids), pids=missing_pids[:20]))
            if empty_pids:
                warnings.append(_issue("EMPTY_PARAGRAPH_TRANSLATION", f"{len(empty_pids)} paragraph(s) have empty translation: {', '.join(empty_pids[:8])}.", pids=empty_pids[:20]))
        elif in_scope_units and full_corpus.strip():
            src_prose_cnt = sum(1 for u in in_scope_units if u["unit_type"] in ("paragraph", "caption"))
            tgt_blocks = [b.strip() for b in re.split(r"\n\s*\n", full_corpus) if b.strip() and not b.strip().startswith("#")]
            if src_prose_cnt >= 3 and len(tgt_blocks) < max(1, int(src_prose_cnt * 0.6)):
                warnings.append(_issue("MISSING_PARAGRAPHS", f"Translation has {len(tgt_blocks)} non-heading blocks for {src_prose_cnt} source prose paragraphs.", source_paragraphs=src_prose_cnt, target_blocks=len(tgt_blocks)))
            for u in in_scope_units:
                if u["unit_type"] in ("paragraph", "caption") and len(u["text"]) >= 80 and u["text"].strip() in full_corpus and index_obj.get("task", {}).get("mode") != "bilingual":
                    warnings.append(_issue("UNTRANSLATED_BLOCK", f"{u['pid']}: source paragraph appears verbatim in translation.", pid=u["pid"]))

        glossary = load_glossary(explicit_glossary, result_obj, work_dir, output_dir, deliverable_texts)
        if glossary:
            glossary_stats = _check_glossary_consistency(glossary, in_scope_units, pid_map, full_corpus, warnings)

        unreadable = index_obj.get("unreadable_pages", [])
        if unreadable:
            unc, rev = result_obj.get("uncertainty"), result_obj.get("review_items")
            ack_text = json.dumps({"uncertainty": unc, "review_items": rev}, ensure_ascii=False).lower()
            if not (bool(unc) or any(w in ack_text for w in ("scan", "unreadable", "扫描", "不可读", "page", "页"))):
                warnings.append(_issue("UNREADABLE_PAGES_UNACKNOWLEDGED", f"Input has {len(unreadable)} unreadable/scanned page(s) not noted in result.json uncertainty/review_items.", pages=[f"{x['source_file']}:p.{x['page']}" for x in unreadable]))

    exit_code = 1 if errors else 0
    report = {
        "schema_version": "r03.verify_report.v2",
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "counts": {"errors": len(errors), "warnings": len(warnings)},
        "metrics": {
            "in_scope_paragraphs": sum(1 for p in index_obj.get("paragraphs", []) if p.get("in_scope", True)),
            "aligned_paragraphs": len(pid_map),
            "deliverable_files": len(deliverables),
            **glossary_stats,
        },
        "errors": errors,
        "warnings": warnings,
    }
    (work_dir / "verify_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Strictly read-only validator for r03 v2.")
    parser.add_argument("--input", default="/input", help="Input directory containing case.json and source files.")
    parser.add_argument("--work", default="/app/work", help="Working directory for trans_index.json and verify_report.json.")
    parser.add_argument("--output", default="/app/output", help="Output directory containing result.json.")
    parser.add_argument("--translation", default="", help="Optional explicit translation deliverable file path.")
    parser.add_argument("--glossary", default="", help="Optional explicit glossary JSON file path.")
    args = parser.parse_args(argv)

    report = verify_workspace(
        Path(args.input), Path(args.work), Path(args.output),
        Path(args.translation) if args.translation else None,
        Path(args.glossary) if args.glossary else None,
    )
    print(json.dumps({
        "ok": report["ok"], "exit_code": report["exit_code"],
        "errors": report["counts"]["errors"], "warnings": report["counts"]["warnings"],
        "error_codes": [e["code"] for e in report["errors"]],
        "warning_codes": sorted({w["code"] for w in report["warnings"]}),
        "report_path": str(Path(args.work) / "verify_report.json"),
    }, ensure_ascii=False))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
