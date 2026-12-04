#!/usr/bin/env python3
"""Strictly read-only contract and Nanopublication quality verifier for r14 v2.1.0.

Writes verification report ONLY to $WORK/verify_report.json and never modifies,
overwrites, or deletes any field in $OUTPUT/result.json or deliverable files.
Hard blocking errors[] (exit 1) are strictly scoped to:
  - malformed/duplicate-key/non-standard/non-finite JSON (NaN/Infinity/1e400)
  - missing/mismatched case_id
  - depth <= 1 top-level output_contract violations (missing/type/enum/const)
  - deliverable path escape outside $OUTPUT, missing or empty deliverable files
  - broken TriG/JSON-LD syntax, invalid Trusty URI, garbled text, unclosed code fences
All nested schema checks (depth > 1) and scientific quality checks emit non-blocking warnings[] (exit 0).
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import pathlib
import re
import sys
import tempfile
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from np_export import NEGATIVE_PREDICATES, TRUSTY_SUFFIX_RE, VOCAB_SET  # noqa: E402
from np_ingest import unwrap_output_contract  # noqa: E402

GARBLED_RE = re.compile(r"\ufffd|\(cid:\d+\)")
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z_])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?%?|(?<![A-Za-z0-9_])[-+]?\.\d+(?:[eE][-+]?\d+)?%?")
ATOMICITY_HINT_RE = re.compile(r"\brespectively\b|分别|以及.*各自", re.I)
CITED_CONTEXT_RE = re.compile(r"\b(?:prior work|previous stud(?:y|ies)|earlier work|et al\.)\b|\[\d+\]", re.I)
RDF_STATEMENT_IRI = "http://www.w3.org/1999/02/22-rdf-syntax-ns#Statement"
COMPARATOR_RE = re.compile(r"^\s*(<=|>=|<|>|±|~)\s*")


class DuplicateKeyError(ValueError):
    """Raised when a JSON object contains duplicate keys."""


def _reject_json_constant(val: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {val!r} is forbidden")


def _strict_float(raw: str) -> float:
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite JSON number {raw!r} is forbidden")
    return val


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DuplicateKeyError(f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def json_loads_strict(raw: str) -> Any:
    """Parse strict RFC 8259 JSON rejecting NaN/Infinity, overflow to inf, and duplicate keys."""
    return json.loads(
        raw,
        parse_constant=_reject_json_constant,
        parse_float=_strict_float,
        object_pairs_hook=_reject_duplicate_keys,
    )


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _safe_write_report(work_dir: pathlib.Path, content: str, output_dir: pathlib.Path) -> None:
    target = work_dir / "verify_report.json"
    if target.is_symlink():
        raise RuntimeError(f"Refusing to overwrite symlink: {target}")
    res_path = output_dir / "result.json"
    if res_path.exists() and target.exists():
        rs, ts = res_path.stat(), target.stat()
        if (rs.st_dev, rs.st_ino) == (ts.st_dev, ts.st_ino):
            raise RuntimeError(f"Refusing to write {target}: hardlinked to {res_path}")
    if target.resolve() == res_path.resolve():
        raise RuntimeError(f"Refusing to write {target}: resolves to {res_path}")
    fd, tmp_name = tempfile.mkstemp(prefix=".verify_report.", dir=str(work_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def closest_snippet(quote: str, corpus: str, max_len: int = 220) -> str:
    """Find best matching snippet window in corpus for a missed verbatim quote."""
    qn, cn = norm_ws(quote), norm_ws(corpus)
    if not qn or not cn:
        return ""
    if len(cn) <= max_len:
        return cn
    win = min(max(len(qn), 80), max_len)
    step = max(20, win // 4)
    best_score, best_slice = -1.0, cn[:win]
    q_low = qn.lower()
    for start in range(0, max(1, len(cn) - win + 1), step):
        cand = cn[start:start + win]
        score = difflib.SequenceMatcher(None, q_low, cand.lower()).ratio()
        if score > best_score:
            best_score, best_slice = score, cand
    return best_slice


def _json_equal(a: Any, b: Any) -> bool:
    """JSON Schema equality: bool never equals int/float."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def check_json_type(val: Any, expected: Any, field_name: str = "") -> bool:
    """Strict JSON Schema type check distinguishing bool from int/float; uncertainty accepts list or dict."""
    if field_name == "uncertainty" and isinstance(val, (list, dict)):
        return True
    if isinstance(expected, list):
        return any(check_json_type(val, t, field_name) for t in expected)
    if not isinstance(expected, str):
        return True
    t = expected.lower()
    if t == "string":
        return isinstance(val, str)
    if t == "boolean":
        return isinstance(val, bool)
    if t == "integer":
        if isinstance(val, bool):
            return False
        return isinstance(val, int) or (isinstance(val, float) and math.isfinite(val) and val.is_integer())
    if t == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)
    if t == "array":
        return isinstance(val, list)
    if t == "object":
        return isinstance(val, dict)
    if t == "null":
        return val is None
    return True


def validate_schema_node(
    obj: Any,
    schema: dict[str, Any],
    path: str,
    depth: int,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    """Validate schema node: depth <= 1 emits blocking errors[]; depth > 1 emits non-blocking warnings[]."""
    if not isinstance(schema, dict):
        return
    target = errors if depth <= 1 else warnings
    prefix = "" if depth <= 1 else "NESTED_"
    field_leaf = re.sub(r"\[\d+\]$", "", path).rsplit(".", 1)[-1]

    if "type" in schema and not check_json_type(obj, schema["type"], field_leaf):
        target.append({
            "code": f"{prefix}TYPE_MISMATCH",
            "path": path,
            "message": f"Expected type {schema['type']!r}, got {type(obj).__name__}",
        })
        return
    if "const" in schema and not _json_equal(obj, schema["const"]):
        target.append({
            "code": f"{prefix}CONST_VIOLATION",
            "path": path,
            "message": f"Value {obj!r} does not match const {schema['const']!r}",
        })
    if "enum" in schema and isinstance(schema["enum"], list) and not any(_json_equal(obj, e) for e in schema["enum"]):
        target.append({
            "code": f"{prefix}ENUM_VIOLATION",
            "path": path,
            "message": f"Value {obj!r} not in enum {schema['enum']!r}",
        })

    if isinstance(obj, dict) and isinstance(schema.get("properties"), dict):
        raw_req = schema.get("required")
        req = {x for x in raw_req if isinstance(x, str)} if isinstance(raw_req, list) else set()
        for rk in sorted(req):
            if rk not in obj:
                warnings.append({
                    "code": "NESTED_MISSING_FIELD",
                    "path": f"{path}.{rk}",
                    "message": f"Missing nested required field '{rk}'",
                })
        for pk, pschema in schema["properties"].items():
            if pk in obj and isinstance(pschema, dict):
                validate_schema_node(obj[pk], pschema, f"{path}.{pk}", depth + 1, errors, warnings)

    if isinstance(obj, list) and isinstance(schema.get("items"), dict):
        item_schema = schema["items"]
        for i, item in enumerate(obj):
            validate_schema_node(item, item_schema, f"{path}[{i}]", depth + 1, errors, warnings)


def validate_contract(
    result_obj: dict[str, Any],
    contract: dict[str, Any],
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    req_fields = contract.get("required_fields") or []
    field_schemas = contract.get("field_schemas") or {}
    add_props = contract.get("additional_properties")

    for rf in req_fields:
        if rf not in result_obj:
            errors.append({"code": "MISSING_REQUIRED_FIELD", "path": rf, "message": f"Required field '{rf}' missing from result.json"})

    if add_props is False:
        allowed = set(contract.get("all_fields") or [])
        for k in result_obj:
            if k not in allowed:
                errors.append({"code": "UNEXPECTED_FIELD", "path": k, "message": f"Field '{k}' not allowed when additionalProperties=false"})

    for field, schema in field_schemas.items():
        if field in result_obj and isinstance(schema, dict):
            validate_schema_node(result_obj[field], schema, field, 1, errors, warnings)


def scan_strings_for_text_issues(obj: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if isinstance(obj, str):
        if GARBLED_RE.search(obj):
            errors.append({"code": "GARBLED_TEXT", "path": path, "message": "Detected replacement char (\\ufffd) or PDF CID glyph leakage"})
        if obj.count("```") % 2 != 0:
            errors.append({"code": "UNCLOSED_CODE_FENCE", "path": path, "message": "Unclosed Markdown triple-backtick code fence"})
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            scan_strings_for_text_issues(item, f"{path}[{i}]", errors)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            scan_strings_for_text_issues(v, f"{path}.{k}", errors)


def resolve_declared_file(raw_path: str, output_dir: pathlib.Path) -> pathlib.Path:
    p = pathlib.Path(raw_path)
    return p if p.is_absolute() else (output_dir / p)


def is_within_dir(child: pathlib.Path, parent: pathlib.Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def collect_deliverable_paths(
    result_obj: dict[str, Any],
    output_dir: pathlib.Path,
    explicit_trig: str | None,
    explicit_jsonld: str | None,
    explicit_assertions: str | None,
) -> list[tuple[str, pathlib.Path, bool]]:
    """Return list of (label, path, enforce_output_containment)."""
    found: list[tuple[str, pathlib.Path, bool]] = []
    seen: set[tuple[pathlib.Path, bool]] = set()
    skip_keys = {"source", "source_file", "filename", "doc_id", "quote", "citation", "evidence", "publication_metadata", "rejected_candidates"}

    def add(label: str, path: pathlib.Path, enforce_containment: bool) -> None:
        rp = path.resolve()
        key = (rp, enforce_containment)
        if key not in seen:
            seen.add(key)
            found.append((label, path, enforce_containment))

    def walk(node: Any, key_hint: str = "") -> None:
        leaf_key = re.sub(r"\[\d+\]$", "", key_hint).rsplit(".", 1)[-1].lower()
        if leaf_key in skip_keys:
            return
        if isinstance(node, str):
            s = node.strip()
            looks_like_path = leaf_key.endswith(("_path", "_file", "trig", "jsonld", "jsonl")) or s.startswith("/app/output/")
            if looks_like_path:
                if not s or "\x00" in s:
                    add(key_hint or "empty", output_dir / "__invalid_empty_path__", True)
                else:
                    add(key_hint or s, resolve_declared_file(s, output_dir), True)
        elif isinstance(node, list):
            for i, x in enumerate(node):
                walk(x, f"{key_hint}[{i}]")
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)

    walk(result_obj)
    for flag, val in (("--trig", explicit_trig), ("--jsonld", explicit_jsonld), ("--assertions", explicit_assertions)):
        if val:
            add(flag, pathlib.Path(val), False)
    return found


def _strip_trig_comments_and_check_braces(text: str) -> tuple[str, bool]:
    """Strip Turtle/TriG # comments outside <...> IRIs and "..." strings; return (stripped, balanced)."""
    out: list[str] = []
    i, n = 0, len(text)
    depth, in_str, in_iri, esc = 0, False, False, False
    while i < n:
        ch = text[i]
        if esc:
            out.append(ch)
            esc = False
            i += 1
            continue
        if in_str:
            out.append(ch)
            if ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if in_iri:
            out.append(ch)
            if ch == ">":
                in_iri = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
        elif ch == "<":
            in_iri = True
            out.append(ch)
        elif ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        else:
            out.append(ch)
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return "".join(out), False
        i += 1
    return "".join(out), (depth == 0 and not in_str and not in_iri)


def check_trig_file(path: pathlib.Path, errors: list[dict[str, Any]]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if GARBLED_RE.search(text):
        errors.append({"code": "GARBLED_TEXT", "path": str(path), "message": "Garbled text in TriG file"})

    stripped, balanced = _strip_trig_comments_and_check_braces(text)
    if not balanced:
        errors.append({"code": "TRIG_UNBALANCED_BRACES", "path": str(path), "message": "Unbalanced braces or unclosed literal/IRI in TriG"})

    graph_blocks = re.findall(r"(?:<([^>]+)>|([A-Za-z_][\w-]*:[A-Za-z0-9_.-]+))\s*\{([^{}]*)\}", stripped, re.S)
    found_tags: set[str] = set()
    for g_iri, g_qname, body in graph_blocks:
        g_ref = g_iri or g_qname
        tag = re.split(r"[#.]", g_ref)[-1]
        if body.strip():
            found_tags.add(tag)
        if tag == "assertion" and ("npprop:negated true" in body or '"negative"' in body or '"null_result"' in body):
            if "rdf:Statement" not in body and RDF_STATEMENT_IRI not in body:
                errors.append({
                    "code": "NEGATIVE_MISSING_REIFICATION",
                    "path": str(path),
                    "message": f"Negative/null assertion graph <{g_ref}> lacks rdf:Statement reification",
                })

    missing_graphs = {"Head", "assertion", "provenance", "pubinfo"} - found_tags
    if missing_graphs:
        errors.append({
            "code": "TRIG_MISSING_GRAPHS",
            "path": str(path),
            "message": f"TriG missing non-empty required graphs: {sorted(missing_graphs)}",
        })

    for m in re.finditer(r"https?://[^\s<>\"']*trusty/([A-Za-z0-9_-]+)", stripped):
        suf = re.split(r"[#.]", m.group(1))[0]
        if not TRUSTY_SUFFIX_RE.match(suf):
            errors.append({"code": "INVALID_TRUSTY_URI", "path": str(path), "message": f"Malformed Trusty URI suffix '{suf}'"})
            break


def check_jsonld_file(path: pathlib.Path, errors: list[dict[str, Any]]) -> None:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if GARBLED_RE.search(text):
        errors.append({"code": "GARBLED_TEXT", "path": str(path), "message": "Garbled text in JSON-LD file"})
    try:
        data = json_loads_strict(text)
    except DuplicateKeyError as exc:
        errors.append({"code": "JSONLD_DUPLICATE_KEY", "path": str(path), "message": str(exc)})
        return
    except Exception as exc:
        errors.append({"code": "INVALID_JSONLD", "path": str(path), "message": f"Invalid JSON-LD: {exc}"})
        return

    if not isinstance(data, dict):
        errors.append({"code": "INVALID_JSONLD", "path": str(path), "message": "JSON-LD root must be an object"})
        return

    nanopubs = data.get("nanopublications")
    if isinstance(nanopubs, list):
        if not nanopubs:
            errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": "JSON-LD nanopublications list is empty"})
        for idx, np_item in enumerate(nanopubs):
            graphs = np_item.get("graphs") if isinstance(np_item, dict) else None
            if not isinstance(graphs, list):
                errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": f"Item {idx} missing graphs list"})
                continue
            g_tags = {re.split(r"[#.]", str(g.get("@id", "")))[-1] for g in graphs if isinstance(g, dict) and g.get("@graph")}
            if not {"Head", "assertion", "provenance", "pubinfo"}.issubset(g_tags):
                errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": f"Item {idx} missing 4 required graphs: {sorted(g_tags)}"})
    elif isinstance(data.get("@graph"), list):
        g_tags = {re.split(r"[#.]", str(g.get("@id", "")))[-1] for g in data["@graph"] if isinstance(g, dict)}
        if not {"Head", "assertion", "provenance", "pubinfo"}.issubset(g_tags):
            errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": f"@graph missing 4 required graphs: {sorted(g_tags)}"})
    else:
        errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": "JSON-LD lacks 'nanopublications' or '@graph'"})


def extract_numeric_values(text: str) -> list[float]:
    cleaned_text = (text or "").replace("\u2212", "-").replace("–", "-")
    vals: list[float] = []
    for tok in NUM_TOKEN_RE.findall(cleaned_text):
        try:
            v = float(tok.rstrip("%").replace(",", ""))
            if math.isfinite(v):
                vals.append(v)
        except ValueError:
            pass
    return vals


def is_one_step_derived(target: float, base_nums: list[float]) -> bool:
    """Recognize one-step differences, sums, ratios, relative % changes, means, and rounding safely."""
    if not base_nums or not math.isfinite(target):
        return False
    tol = max(0.05, abs(target) * 0.015)
    for b in base_nums:
        if not math.isfinite(b):
            continue
        if abs(target - b) <= tol:
            return True
        if abs(b) < 1e15 and abs(target - round(b)) <= 0.51 and abs(target - b) <= 0.51:
            return True
    capped = [x for x in base_nums[:30] if math.isfinite(x)]
    for i, a in enumerate(capped):
        for j, b in enumerate(capped):
            if i == j:
                continue
            cands = [a - b, a + b, a * b, (a + b) / 2.0]
            if abs(b) > 1e-9:
                cands.extend([a / b, (a - b) / b * 100.0, ((a - b) / abs(b)) * 100.0])
            for c in cands:
                if math.isfinite(c) and (abs(target - c) <= tol or abs(target + c) <= tol):
                    return True
    return False


def _cell_value_matches(expected_q: str, actual_cell: str) -> bool:
    eq, ac = norm_ws(expected_q), norm_ws(actual_cell)
    if not eq:
        return True
    if eq == ac:
        return True
    m_eq, m_ac = COMPARATOR_RE.match(eq), COMPARATOR_RE.match(ac)
    if bool(m_eq) != bool(m_ac):
        return False
    if m_eq and m_ac and m_eq.group(1) != m_ac.group(1):
        return False
    return eq in ac or ac in eq


def gather_assertions(
    result_obj: dict[str, Any],
    output_dir: pathlib.Path,
    work_dir: pathlib.Path,
    explicit_assertions: str | None,
) -> list[dict[str, Any]]:
    for k in ("nanopublications", "assertions", "claims"):
        if isinstance(result_obj.get(k), list):
            return [x for x in result_obj[k] if isinstance(x, dict)]

    cand_paths: list[tuple[pathlib.Path, bool]] = []
    if explicit_assertions:
        cand_paths.append((pathlib.Path(explicit_assertions), False))
    for k in ("assertions_path", "nanopub_jsonl_path", "nanopublications_path"):
        if isinstance(result_obj.get(k), str) and result_obj[k].strip():
            cand_paths.append((resolve_declared_file(result_obj[k].strip(), output_dir), True))
    cand_paths.extend([
        (output_dir / "nanopublications.jsonl", True),
        (work_dir / "assertions.jsonl", False),
        (work_dir / "assertions.json", False),
    ])

    for cp, check_out in cand_paths:
        if check_out and not is_within_dir(cp, output_dir):
            continue
        if not cp.is_file() or cp.stat().st_size == 0:
            continue
        raw = cp.read_text(encoding="utf-8-sig", errors="replace").strip()
        try:
            if cp.suffix.lower() == ".jsonl":
                items = [json_loads_strict(ln) for ln in raw.splitlines() if ln.strip()]
                return [x for x in items if isinstance(x, dict)]
            loaded = json_loads_strict(raw)
            if isinstance(loaded, list):
                return [x for x in loaded if isinstance(x, dict)]
            if isinstance(loaded, dict):
                for k in ("nanopublications", "assertions", "items"):
                    if isinstance(loaded.get(k), list):
                        return [x for x in loaded[k] if isinstance(x, dict)]
        except Exception:
            continue
    return []


def verify_scientific_quality(
    result_obj: dict[str, Any],
    assertions: list[dict[str, Any]],
    index_data: dict[str, Any] | None,
    warnings: list[dict[str, Any]],
) -> dict[str, Any]:
    docs = (index_data or {}).get("documents") or []
    all_tables = (index_data or {}).get("all_tables") or []
    full_corpus = "\n".join(d.get("raw_text") or "" for d in docs)

    quotes_checked = quotes_matched = tables_checked = tables_verified = 0
    num_stats = {"verified": 0, "derived": 0, "unverified": 0}
    quote_usage: dict[str, int] = {}
    spo_seen: dict[tuple[str, str, str], list[str]] = {}

    for a in assertions:
        ev = a.get("evidence") if isinstance(a.get("evidence"), dict) else {}
        q = str(ev.get("quote") or a.get("quote") or "").strip()
        if q:
            qn = norm_ws(q)
            quote_usage[qn] = quote_usage.get(qn, 0) + 1

    for idx, a in enumerate(assertions):
        np_id = str(a.get("np_id") or a.get("id") or f"np-{idx+1}")
        ev = a.get("evidence") if isinstance(a.get("evidence"), dict) else {}
        src_name = str(ev.get("source") or a.get("source") or "").strip()
        matched_doc = next((d for d in docs if src_name and (d.get("filename") == src_name or d.get("doc_id") == src_name)), None)
        if matched_doc is None and len(docs) == 1:
            matched_doc = docs[0]
        doc_corpus = (matched_doc.get("raw_text") if matched_doc else None) or full_corpus

        page_val = ev.get("page") if ev.get("page") is not None else a.get("page")
        page_text = ""
        if isinstance(page_val, int) and not isinstance(page_val, bool) and matched_doc:
            pcount = matched_doc.get("page_count")
            if isinstance(pcount, int) and (page_val < 1 or page_val > pcount):
                warnings.append({"code": "PAGE_OUT_OF_BOUNDS", "np_id": np_id, "message": f"Page {page_val} outside [1..{pcount}]"})
            if page_val in (matched_doc.get("unreadable_pages") or []):
                warnings.append({"code": "QUOTE_ON_UNREADABLE_PAGE", "np_id": np_id, "message": f"Evidence cites unreadable page {page_val}"})
            if isinstance(matched_doc.get("pages"), list):
                page_text = next((pg.get("text") or "" for pg in matched_doc["pages"] if pg.get("page") == page_val), "")

        quote = str(ev.get("quote") or a.get("quote") or "").strip()
        if quote:
            quotes_checked += 1
            if doc_corpus and norm_ws(quote) in norm_ws(doc_corpus):
                quotes_matched += 1
                if page_text and norm_ws(quote) not in norm_ws(page_text):
                    warnings.append({"code": "QUOTE_PAGE_MISMATCH", "np_id": np_id, "message": f"Quote found in doc but not on cited page {page_val}"})
            elif doc_corpus:
                warnings.append({
                    "code": "QUOTE_NOT_FOUND",
                    "np_id": np_id,
                    "message": "Verbatim quote not found in source text",
                    "closest_snippet": closest_snippet(quote, doc_corpus),
                })

        tbl = ev.get("table") if isinstance(ev.get("table"), dict) else None
        table_corpus = ""
        if tbl and all_tables:
            tables_checked += 1
            tid = str(tbl.get("id") or "").strip().lower()
            row_q = str(tbl.get("row") or "").strip().lower()
            col_q = str(tbl.get("column") or "").strip().lower()
            val_q = str(tbl.get("value") or "").strip()
            cand_tables = [
                t for t in all_tables
                if (not src_name or t.get("source") == src_name)
                and (not tid or str(t.get("id", "")).strip().lower() == tid)
            ]
            cell_ok = False
            for t in cand_tables:
                table_corpus += " " + " ".join(t.get("raw_lines") or []) + " " + (t.get("footnote") or "")
                for r in t.get("rows") or []:
                    rlabel = str(r.get("row_label") or "").strip().lower()
                    if row_q and row_q not in rlabel and rlabel not in row_q:
                        continue
                    for ck, cv in (r.get("cells") or {}).items():
                        base_ck = re.sub(r"__\d+$", "", ck).lower()
                        if col_q and col_q not in base_ck and base_ck not in col_q:
                            continue
                        if _cell_value_matches(val_q, str(cv)):
                            cell_ok = True
                            break
                    if cell_ok:
                        break
                if cell_ok:
                    break
            if cell_ok:
                tables_verified += 1
            else:
                warnings.append({"code": "TABLE_CELL_MISMATCH", "np_id": np_id, "message": f"Could not verify table cell {tbl}"})

        claim_text = " ".join(str(a.get(k) or "") for k in ("subject", "object", "value", "conditions", "claim", "statement"))
        claim_nums = extract_numeric_values(claim_text)
        ev_source_text = f"{quote} {table_corpus} {page_text}"
        if doc_corpus and not quote and not page_text:
            ev_source_text += " " + doc_corpus

        ev_nums = extract_numeric_values(ev_source_text)
        doc_nums = extract_numeric_values(doc_corpus) if doc_corpus else []
        for cn in claim_nums:
            if any(abs(cn - en) <= max(0.01, abs(cn) * 0.005) for en in ev_nums):
                num_stats["verified"] += 1
            elif is_one_step_derived(cn, ev_nums):
                num_stats["derived"] += 1
            elif any(abs(cn - dn) <= max(0.01, abs(cn) * 0.005) for dn in doc_nums):
                num_stats["verified"] += 1
            else:
                num_stats["unverified"] += 1
                warnings.append({"code": "NUMBER_NOT_IN_EVIDENCE", "np_id": np_id, "message": f"Numeric value {cn:g} not found or directly derivable from cited evidence"})

        atom_target = " ".join(str(a.get(k) or "") for k in ("subject", "object", "claim", "statement"))
        if ATOMICITY_HINT_RE.search(atom_target) or (quote and ATOMICITY_HINT_RE.search(quote) and quote_usage.get(norm_ws(quote), 0) == 1):
            warnings.append({"code": "ATOMICITY_SUSPECT", "np_id": np_id, "message": "Assertion or unsplit quote contains parallel comparison hint ('respectively'/分别)"})

        pred = str(a.get("predicate") or "").strip()
        pol = str(a.get("polarity") or "positive").strip().lower()
        is_neg_pred = pred in NEGATIVE_PREDICATES or pred.startswith(("no_significant_", "fails_to_", "not_", "without_", "lacks_"))
        if pol == "negative" and is_neg_pred:
            warnings.append({"code": "DOUBLE_NEGATION_SUSPECT", "np_id": np_id, "message": f"Negative predicate '{pred}' combined with polarity='negative' risks double negation"})
        if pred and pred not in VOCAB_SET and not pred.startswith(("http://", "https://", "urn:")):
            warnings.append({"code": "CUSTOM_PREDICATE", "np_id": np_id, "message": f"Predicate '{pred}' is a custom domain extension outside recommended vocab"})

        spo_key = (str(a.get("subject") or "").strip().lower(), pred.lower(), str(a.get("object") or "").strip().lower())
        prev_pols = spo_seen.setdefault(spo_key, [])
        if prev_pols:
            kind = "CONFLICTING_ASSERTION" if any(p != pol for p in prev_pols) else "DUPLICATE_ASSERTION"
            warnings.append({"code": "DUPLICATE_OR_CONFLICTING_ASSERTION", "np_id": np_id, "message": f"{kind}: repeated/conflicting (S, P, O) = {spo_key}"})
        prev_pols.append(pol)

        attr = str(a.get("attribution") or "").strip()
        if quote and CITED_CONTEXT_RE.search(quote) and attr != "cited_work":
            warnings.append({"code": "CITED_WORK_ATTRIBUTION", "np_id": np_id, "message": "Quote shows citation markers (e.g., 'prior work', 'et al.', '[n]') but attribution != 'cited_work'"})

        if isinstance(a.get("trusty_uri"), str) and a["trusty_uri"]:
            suf = re.split(r"[/#]", a["trusty_uri"].split("#", 1)[0])[-1]
            if not TRUSTY_SUFFIX_RE.match(suf):
                warnings.append({"code": "INVALID_TRUSTY_URI_INLINE", "np_id": np_id, "message": f"Inline trusty_uri has non-standard suffix '{suf}'"})

    for d in docs:
        if not (d.get("metadata") or {}).get("doi"):
            warnings.append({"code": "MISSING_DOI_USE_URN", "message": f"Document '{d.get('filename')}' lacks DOI; verify provenance uses {d.get('local_urn')}"})
        if d.get("unreadable_pages"):
            warnings.append({"code": "SCANNED_PAGES_PRESENT", "message": f"Document '{d.get('filename')}' has unreadable/scanned pages {d['unreadable_pages']}; ensure uncertainty records this"})

    if "rejected_candidates" not in result_obj and assertions:
        warnings.append({"code": "NO_REJECTED_CANDIDATES_FIELD", "message": "Consider recording unsupported/ambiguous candidates in 'rejected_candidates' when applicable"})

    return {
        "assertions_checked": len(assertions),
        "quotes_checked": quotes_checked,
        "quotes_matched": quotes_matched,
        "tables_checked": tables_checked,
        "tables_verified": tables_verified,
        "number_checks": num_stats,
    }


def run_verify(
    input_dir: pathlib.Path,
    work_dir: pathlib.Path,
    output_dir: pathlib.Path,
    explicit_assertions: str | None = None,
    explicit_trig: str | None = None,
    explicit_jsonld: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run strictly read-only verification and write $WORK/verify_report.json."""
    work_dir.mkdir(parents=True, exist_ok=True)
    if work_dir.resolve() == output_dir.resolve():
        raise RuntimeError("work_dir must be separate from output_dir")
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    case_path = input_dir / "case.json"
    case_data: dict[str, Any] = {}
    if case_path.is_file():
        try:
            loaded = json.loads(case_path.read_text(encoding="utf-8-sig", errors="replace"))
            if isinstance(loaded, dict):
                case_data = loaded
        except Exception as exc:
            warnings.append({"code": "CASE_JSON_UNPARSEABLE", "message": str(exc)})

    expected_case_id = case_data.get("case_id")
    raw_contract = case_data.get("output_contract") if "output_contract" in case_data else case_data
    contract = unwrap_output_contract(raw_contract)

    result_path = output_dir / "result.json"
    result_obj: dict[str, Any] | None = None
    if not result_path.is_file():
        errors.append({"code": "RESULT_MISSING", "path": str(result_path), "message": "result.json does not exist"})
    else:
        raw_res = result_path.read_text(encoding="utf-8-sig", errors="replace")
        if GARBLED_RE.search(raw_res):
            errors.append({"code": "GARBLED_TEXT", "path": str(result_path), "message": "Garbled text detected in result.json"})
        try:
            parsed = json_loads_strict(raw_res)
            if not isinstance(parsed, dict):
                errors.append({"code": "RESULT_NOT_OBJECT", "path": str(result_path), "message": "result.json root must be a JSON object"})
            else:
                result_obj = parsed
        except DuplicateKeyError as exc:
            errors.append({"code": "RESULT_DUPLICATE_KEY", "path": str(result_path), "message": str(exc)})
        except Exception as exc:
            errors.append({"code": "RESULT_INVALID_JSON", "path": str(result_path), "message": f"Invalid strict JSON in result.json: {exc}"})

    if result_obj is not None:
        if not result_obj.get("case_id"):
            errors.append({"code": "CASE_ID_MISSING", "path": "case_id", "message": "result.json missing case_id"})
        elif expected_case_id and result_obj.get("case_id") != expected_case_id:
            errors.append({"code": "CASE_ID_MISMATCH", "path": "case_id", "message": f"case_id '{result_obj.get('case_id')}' != expected '{expected_case_id}'"})

        validate_contract(result_obj, contract, errors, warnings)
        scan_strings_for_text_issues(result_obj, "result", errors)

        deliverables = collect_deliverable_paths(result_obj, output_dir, explicit_trig, explicit_jsonld, explicit_assertions)
        for label, dpath, enforce_containment in deliverables:
            if enforce_containment and not is_within_dir(dpath, output_dir):
                errors.append({
                    "code": "DELIVERABLE_OUTSIDE_OUTPUT",
                    "path": str(dpath),
                    "message": f"Declared deliverable '{label}' resolves outside output dir '{output_dir}'",
                })
                continue
            if not dpath.is_file():
                errors.append({"code": "DELIVERABLE_MISSING", "path": str(dpath), "message": f"Declared deliverable '{label}' missing"})
                continue
            if dpath.stat().st_size == 0:
                errors.append({"code": "DELIVERABLE_EMPTY", "path": str(dpath), "message": f"Declared deliverable '{label}' is empty"})
                continue
            suf = dpath.suffix.lower()
            if suf == ".trig":
                check_trig_file(dpath, errors)
            elif suf == ".jsonld":
                check_jsonld_file(dpath, errors)
            elif suf in (".md", ".txt"):
                txt = dpath.read_text(encoding="utf-8", errors="replace")
                if GARBLED_RE.search(txt):
                    errors.append({"code": "GARBLED_TEXT", "path": str(dpath), "message": "Garbled text in deliverable"})
                if suf == ".md" and txt.count("```") % 2 != 0:
                    errors.append({"code": "UNCLOSED_CODE_FENCE", "path": str(dpath), "message": "Unclosed Markdown code fence"})

        index_path = work_dir / "np_index.json"
        index_data = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else None
        assertions = gather_assertions(result_obj, output_dir, work_dir, explicit_assertions)
        metrics = verify_scientific_quality(result_obj, assertions, index_data, warnings)
    else:
        metrics = {"assertions_checked": 0, "quotes_checked": 0, "quotes_matched": 0, "tables_checked": 0, "tables_verified": 0, "number_checks": {"verified": 0, "derived": 0, "unverified": 0}}

    report = {"verify_version": "2.1.0", "ok": len(errors) == 0, "errors": errors, "warnings": warnings, "metrics": metrics}
    _safe_write_report(work_dir, json.dumps(report, ensure_ascii=False, indent=2), output_dir)
    return (0 if len(errors) == 0 else 1), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Strictly read-only Nanopublication contract and quality verifier v2.1.0.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--assertions", help="Optional assertions JSON/JSONL override")
    ap.add_argument("--trig", help="Optional TriG file override")
    ap.add_argument("--jsonld", help="Optional JSON-LD file override")
    args = ap.parse_args(argv)
    code, report = run_verify(pathlib.Path(args.input), pathlib.Path(args.work), pathlib.Path(args.output), explicit_assertions=args.assertions, explicit_trig=args.trig, explicit_jsonld=args.jsonld)
    print(f"np_verify v2.1.0 {'PASS' if code == 0 else 'FAIL'} | errors={len(report['errors'])} | warnings={len(report['warnings'])} | metrics={json.dumps(report['metrics'])}")
    return code


if __name__ == "__main__":
    sys.exit(main())
