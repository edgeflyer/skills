#!/usr/bin/env python3
"""Strictly read-only contract and Nanopublication quality verifier for r14 v2.0.0.

Writes verification report ONLY to $WORK/verify_report.json and never modifies,
overwrites, or deletes any field in $OUTPUT/result.json or deliverable files.
Exit code 1 on blocking errors[]; exit code 0 when errors[] is empty (even if
non-blocking scientific quality warnings[] are emitted).
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import pathlib
import re
import sys
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from np_export import NEGATIVE_PREDICATES, TRUSTY_SUFFIX_RE, VOCAB_SET  # noqa: E402
from np_ingest import unwrap_output_contract  # noqa: E402

GARBLED_RE = re.compile(r"\ufffd|\(cid:\d+\)")
TRUSTY_CANDIDATE_RE = re.compile(r"(?:https?://\S+/|urn:[^\s#]+#|#)([A-Za-z0-9_-]{30,})(?:[#>\s\"']|$)")
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:\.\d+)?%?")
ENGLISH_NUM_WORDS = frozenset({
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
    "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million", "first", "second", "third",
})
ATOMICITY_HINT_RE = re.compile(r"\brespectively\b|分别|以及.*各自", re.I)
CITED_CONTEXT_RE = re.compile(r"\b(?:prior work|previous stud(?:y|ies)|earlier work|et al\.)\b|\[\d+\]", re.I)


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def closest_snippet(quote: str, corpus: str, max_len: int = 220) -> str:
    """Find best matching snippet window in corpus for a missed verbatim quote."""
    qn = norm_ws(quote)
    cn = norm_ws(corpus)
    if not qn or not cn:
        return ""
    if len(cn) <= max_len:
        return cn
    win = min(max(len(qn), 80), max_len)
    step = max(20, win // 4)
    best_score = -1.0
    best_slice = cn[:win]
    q_low = qn.lower()
    for start in range(0, max(1, len(cn) - win + 1), step):
        cand = cn[start:start + win]
        score = difflib.SequenceMatcher(None, q_low, cand.lower()).ratio()
        if score > best_score:
            best_score = score
            best_slice = cand
    return best_slice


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
        return isinstance(val, int) and not isinstance(val, bool)
    if t == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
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
    errors: list[dict[str, Any]],
) -> None:
    if not isinstance(schema, dict):
        return
    field_leaf = path.rsplit(".", 1)[-1]
    if "type" in schema and not check_json_type(obj, schema["type"], field_leaf):
        errors.append({
            "code": "TYPE_MISMATCH",
            "path": path,
            "message": f"Expected type {schema['type']!r}, got {type(obj).__name__}",
        })
        return
    if "const" in schema and obj != schema["const"]:
        errors.append({
            "code": "CONST_VIOLATION",
            "path": path,
            "message": f"Value {obj!r} does not match const {schema['const']!r}",
        })
    if "enum" in schema and isinstance(schema["enum"], list) and obj not in schema["enum"]:
        errors.append({
            "code": "ENUM_VIOLATION",
            "path": path,
            "message": f"Value {obj!r} not in enum {schema['enum']!r}",
        })
    if isinstance(obj, dict) and isinstance(schema.get("properties"), dict):
        req = set(schema.get("required") or [])
        for rk in sorted(req):
            if rk not in obj:
                errors.append({
                    "code": "MISSING_REQUIRED_FIELD",
                    "path": f"{path}.{rk}",
                    "message": f"Missing required nested field '{rk}'",
                })
        for pk, pschema in schema["properties"].items():
            if pk in obj and isinstance(pschema, dict):
                validate_schema_node(obj[pk], pschema, f"{path}.{pk}", errors)


def validate_contract(
    result_obj: dict[str, Any],
    contract: dict[str, Any],
    errors: list[dict[str, Any]],
) -> None:
    req_fields = contract.get("required_fields") or []
    field_schemas = contract.get("field_schemas") or {}
    add_props = contract.get("additional_properties")

    for rf in req_fields:
        if rf not in result_obj:
            errors.append({
                "code": "MISSING_REQUIRED_FIELD",
                "path": rf,
                "message": f"Required output_contract field '{rf}' is missing from result.json",
            })

    if add_props is False:
        allowed = set(contract.get("all_fields") or [])
        for k in result_obj:
            if k not in allowed:
                errors.append({
                    "code": "UNEXPECTED_FIELD",
                    "path": k,
                    "message": f"Field '{k}' is not allowed when additionalProperties=false",
                })

    for field, schema in field_schemas.items():
        if field in result_obj and isinstance(schema, dict):
            validate_schema_node(result_obj[field], schema, field, errors)


def scan_strings_for_text_issues(obj: Any, path: str, errors: list[dict[str, Any]]) -> None:
    if isinstance(obj, str):
        if GARBLED_RE.search(obj):
            errors.append({
                "code": "GARBLED_TEXT",
                "path": path,
                "message": "Detected replacement char (\\ufffd) or PDF CID glyph leakage",
            })
        if obj.count("```") % 2 != 0:
            errors.append({
                "code": "UNCLOSED_CODE_FENCE",
                "path": path,
                "message": "Unclosed Markdown triple-backtick code fence in string field",
            })
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            scan_strings_for_text_issues(item, f"{path}[{i}]", errors)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            scan_strings_for_text_issues(v, f"{path}.{k}", errors)


def resolve_declared_file(raw_path: str, output_dir: pathlib.Path, work_dir: pathlib.Path) -> pathlib.Path:
    p = pathlib.Path(raw_path)
    if p.is_absolute():
        return p
    if (output_dir / p).exists():
        return output_dir / p
    if (work_dir / p).exists():
        return work_dir / p
    return output_dir / p


def collect_deliverable_paths(
    result_obj: dict[str, Any],
    output_dir: pathlib.Path,
    work_dir: pathlib.Path,
    explicit_trig: str | None,
    explicit_jsonld: str | None,
    explicit_assertions: str | None,
) -> list[tuple[str, pathlib.Path]]:
    found: list[tuple[str, pathlib.Path]] = []
    seen: set[pathlib.Path] = set()

    def add(label: str, path: pathlib.Path) -> None:
        rp = path.resolve()
        if rp not in seen:
            seen.add(rp)
            found.append((label, path))

    def walk(node: Any, key_hint: str = "") -> None:
        leaf_key = re.sub(r"\[\d+\]$", "", key_hint).rsplit(".", 1)[-1].lower()
        if leaf_key in {"source", "source_file", "filename", "doc_id", "quote", "citation", "evidence", "publication_metadata", "rejected_candidates"}:
            return
        if isinstance(node, str):
            s = node.strip()
            looks_like_path = (
                leaf_key.endswith(("_path", "_file", "trig", "jsonld", "jsonl"))
                or s.startswith("/app/output/")
            )
            if looks_like_path and s:
                add(key_hint or s, resolve_declared_file(s, output_dir, work_dir))
        elif isinstance(node, list):
            for i, x in enumerate(node):
                walk(x, f"{key_hint}[{i}]")
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)

    walk(result_obj)
    if explicit_trig:
        add("--trig", pathlib.Path(explicit_trig))
    if explicit_jsonld:
        add("--jsonld", pathlib.Path(explicit_jsonld))
    if explicit_assertions:
        add("--assertions", pathlib.Path(explicit_assertions))
    return found


def check_trig_file(path: pathlib.Path, errors: list[dict[str, Any]]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if GARBLED_RE.search(text):
        errors.append({"code": "GARBLED_TEXT", "path": str(path), "message": "Garbled text in TriG file"})

    # Check balanced braces outside double-quoted strings
    depth = 0
    in_str = False
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    errors.append({"code": "TRIG_UNBALANCED_BRACES", "path": str(path), "message": "Unexpected '}' in TriG"})
                    return
    if depth != 0 or in_str:
        errors.append({"code": "TRIG_UNBALANCED_BRACES", "path": str(path), "message": "Unbalanced braces or unclosed literal in TriG"})

    for gname in ("#Head", "#assertion", "#provenance", "#pubinfo"):
        if gname not in text:
            errors.append({"code": "TRIG_MISSING_GRAPHS", "path": str(path), "message": f"TriG missing required graph '{gname}'"})

    for m in re.finditer(r"https?://[^\s<>\"']*trusty/([A-Za-z0-9_-]+)", text):
        suf = m.group(1).split("#", 1)[0]
        if not TRUSTY_SUFFIX_RE.match(suf):
            errors.append({"code": "INVALID_TRUSTY_URI", "path": str(path), "message": f"Malformed Trusty URI suffix '{suf}'"})
            break

    # Detect negative/null assertion graph containing bare positive triple outside rdf:Statement
    for blk in re.finditer(r"<([^>]+#assertion)>\s*\{(.*?)\}", text, re.S):
        body = blk.group(2)
        if ("npprop:negated true" in body or '"negative"' in body) and "rdf:Statement" not in body:
            errors.append({
                "code": "NEGATIVE_MISSING_REIFICATION",
                "path": str(path),
                "message": f"Negative assertion graph <{blk.group(1)}> lacks rdf:Statement reification",
            })


def check_jsonld_file(path: pathlib.Path, errors: list[dict[str, Any]]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if GARBLED_RE.search(text):
        errors.append({"code": "GARBLED_TEXT", "path": str(path), "message": "Garbled text in JSON-LD file"})
    try:
        data = json.loads(text)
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
            g_tags = {str(g.get("@id", "")).split("#")[-1] for g in graphs if isinstance(g, dict)}
            if not {"Head", "assertion", "provenance", "pubinfo"}.issubset(g_tags):
                errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": f"Item {idx} missing 4 required graphs: {sorted(g_tags)}"})
    elif isinstance(data.get("@graph"), list):
        g_tags = {str(g.get("@id", "")).split("#")[-1] for g in data["@graph"] if isinstance(g, dict)}
        if not {"Head", "assertion", "provenance", "pubinfo"}.issubset(g_tags):
            errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": f"@graph missing 4 required graphs: {sorted(g_tags)}"})
    else:
        errors.append({"code": "JSONLD_MISSING_GRAPHS", "path": str(path), "message": "JSON-LD lacks 'nanopublications' or '@graph'"})


def extract_numeric_values(text: str) -> list[float]:
    vals: list[float] = []
    for tok in NUM_TOKEN_RE.findall(text or ""):
        clean = tok.rstrip("%")
        try:
            vals.append(float(clean))
        except ValueError:
            pass
    return vals


def is_one_step_derived(target: float, base_nums: list[float]) -> bool:
    """Recognize one-step differences, sums, ratios, relative % changes, means, and rounding."""
    if not base_nums:
        return False
    tol = max(0.05, abs(target) * 0.015)
    for b in base_nums:
        if abs(target - b) <= tol or abs(abs(target) - abs(b)) <= tol:
            return True
        if abs(target - round(b)) <= 0.51 and abs(target - b) <= 0.51:
            return True
    if len(base_nums) > 30:
        base_nums = base_nums[:30]
    for i in range(len(base_nums)):
        a = base_nums[i]
        for j in range(len(base_nums)):
            if i == j:
                continue
            b = base_nums[j]
            cands = [a - b, a + b, a * b, (a + b) / 2.0]
            if abs(b) > 1e-9:
                cands.extend([a / b, (a - b) / b * 100.0, ((a - b) / abs(b)) * 100.0])
            for c in cands:
                if abs(target - c) <= tol or abs(abs(target) - abs(c)) <= tol:
                    return True
    return False


def gather_assertions(
    result_obj: dict[str, Any],
    output_dir: pathlib.Path,
    work_dir: pathlib.Path,
    explicit_assertions: str | None,
) -> list[dict[str, Any]]:
    for k in ("nanopublications", "assertions", "claims"):
        if isinstance(result_obj.get(k), list):
            return [x for x in result_obj[k] if isinstance(x, dict)]

    cand_paths: list[pathlib.Path] = []
    if explicit_assertions:
        cand_paths.append(pathlib.Path(explicit_assertions))
    for k in ("assertions_path", "nanopub_jsonl_path", "nanopublications_path"):
        if isinstance(result_obj.get(k), str):
            cand_paths.append(resolve_declared_file(result_obj[k], output_dir, work_dir))
    cand_paths.extend([
        output_dir / "nanopublications.jsonl",
        work_dir / "assertions.jsonl",
        work_dir / "assertions.json",
    ])
    for cp in cand_paths:
        if cp.is_file() and cp.stat().st_size > 0:
            raw = cp.read_text(encoding="utf-8", errors="replace").strip()
            try:
                if cp.suffix.lower() == ".jsonl":
                    return [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
                loaded = json.loads(raw)
                if isinstance(loaded, list):
                    return [x for x in loaded if isinstance(x, dict)]
                if isinstance(loaded, dict):
                    for k in ("nanopublications", "assertions", "items"):
                        if isinstance(loaded.get(k), list):
                            return [x for x in loaded[k] if isinstance(x, dict)]
            except Exception:
                pass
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

    quotes_checked = 0
    quotes_matched = 0
    tables_checked = 0
    tables_verified = 0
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

        # 1. Verbatim quote check
        quote = str(ev.get("quote") or a.get("quote") or "").strip()
        if quote:
            quotes_checked += 1
            if doc_corpus and norm_ws(quote) in norm_ws(doc_corpus):
                quotes_matched += 1
            elif doc_corpus:
                warnings.append({
                    "code": "QUOTE_NOT_FOUND",
                    "np_id": np_id,
                    "message": "Verbatim quote not found in source text",
                    "closest_snippet": closest_snippet(quote, doc_corpus),
                })

        # 2. Page bounds & scanned page check
        page_val = ev.get("page") if ev.get("page") is not None else a.get("page")
        if isinstance(page_val, int) and not isinstance(page_val, bool) and matched_doc:
            pcount = matched_doc.get("page_count")
            if isinstance(pcount, int) and (page_val < 1 or page_val > pcount):
                warnings.append({
                    "code": "PAGE_OUT_OF_BOUNDS",
                    "np_id": np_id,
                    "message": f"Page {page_val} outside document bounds [1..{pcount}]",
                })
            if page_val in (matched_doc.get("unreadable_pages") or []):
                warnings.append({
                    "code": "QUOTE_ON_UNREADABLE_PAGE",
                    "np_id": np_id,
                    "message": f"Evidence references scanned/unreadable page {page_val}",
                })

        # 3. Table cell verification
        tbl = ev.get("table") if isinstance(ev.get("table"), dict) else None
        table_corpus = ""
        if tbl and all_tables:
            tables_checked += 1
            tid = str(tbl.get("id") or "").strip().lower()
            row_q = str(tbl.get("row") or "").strip().lower()
            col_q = str(tbl.get("column") or "").strip().lower()
            val_q = str(tbl.get("value") or "").strip()
            cand_tables = [t for t in all_tables if not tid or str(t.get("id", "")).strip().lower() == tid]
            cell_ok = False
            for t in cand_tables:
                table_corpus += " " + " ".join(t.get("raw_lines") or [])
                for r in t.get("rows") or []:
                    rlabel = str(r.get("row_label") or "").strip().lower()
                    if row_q and row_q not in rlabel and rlabel not in row_q:
                        continue
                    for ck, cv in (r.get("cells") or {}).items():
                        if col_q and col_q not in ck.lower() and ck.lower() not in col_q:
                            continue
                        if not val_q or norm_ws(val_q) in norm_ws(str(cv)) or norm_ws(str(cv)) in norm_ws(val_q):
                            cell_ok = True
                            break
                    if cell_ok:
                        break
                if cell_ok:
                    break
            if cell_ok:
                tables_verified += 1
            else:
                warnings.append({
                    "code": "TABLE_CELL_MISMATCH",
                    "np_id": np_id,
                    "message": f"Could not verify table cell {tbl}",
                })

        # 4. Smart number check (skip English words, recognize one-step derivations)
        claim_text = " ".join(
            str(a.get(k) or "") for k in ("subject", "object", "value", "conditions", "claim", "statement")
        )
        # Check non-word numeric literals in assertion fields against quote + table + doc
        claim_nums = extract_numeric_values(claim_text)
        ev_source_text = f"{quote} {table_corpus}"
        if matched_doc and page_val and isinstance(matched_doc.get("pages"), list):
            for pg in matched_doc["pages"]:
                if pg.get("page") == page_val:
                    ev_source_text += " " + (pg.get("text") or "")
        elif doc_corpus and not quote:
            ev_source_text += " " + doc_corpus
        elif all_tables and not table_corpus:
            ev_source_text += " " + " ".join(" ".join(t.get("raw_lines") or []) for t in all_tables)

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
                warnings.append({
                    "code": "NUMBER_NOT_IN_EVIDENCE",
                    "np_id": np_id,
                    "message": f"Numeric value {cn:g} not found or directly derivable from cited evidence",
                })

        # 5. Atomicity review
        atom_target = " ".join(str(a.get(k) or "") for k in ("subject", "object", "claim", "statement"))
        if ATOMICITY_HINT_RE.search(atom_target) or (quote and ATOMICITY_HINT_RE.search(quote) and quote_usage.get(norm_ws(quote), 0) == 1):
            warnings.append({
                "code": "ATOMICITY_SUSPECT",
                "np_id": np_id,
                "message": "Assertion or unsplit quote contains parallel comparison hint ('respectively'/分别)",
            })

        # 6. Semantic consistency (double negation, custom predicate, duplicate/conflict, cited_work)
        pred = str(a.get("predicate") or "").strip()
        pol = str(a.get("polarity") or "positive").strip().lower()
        is_neg_pred = pred in NEGATIVE_PREDICATES or pred.startswith(("no_significant_", "fails_to_", "not_", "without_", "lacks_"))
        if pol == "negative" and is_neg_pred:
            warnings.append({
                "code": "DOUBLE_NEGATION_SUSPECT",
                "np_id": np_id,
                "message": f"Negative predicate '{pred}' combined with polarity='negative' risks double negation",
            })
        if pred and pred not in VOCAB_SET and not pred.startswith(("http://", "https://", "urn:")):
            warnings.append({
                "code": "CUSTOM_PREDICATE",
                "np_id": np_id,
                "message": f"Predicate '{pred}' is a custom domain extension outside recommended vocab",
            })

        spo_key = (str(a.get("subject") or "").strip().lower(), pred.lower(), str(a.get("object") or "").strip().lower())
        prev_pols = spo_seen.setdefault(spo_key, [])
        if prev_pols:
            kind = "CONFLICTING_ASSERTION" if any(p != pol for p in prev_pols) else "DUPLICATE_ASSERTION"
            warnings.append({
                "code": "DUPLICATE_OR_CONFLICTING_ASSERTION",
                "np_id": np_id,
                "message": f"{kind}: repeated/conflicting (S, P, O) = {spo_key}",
            })
        prev_pols.append(pol)

        attr = str(a.get("attribution") or "").strip()
        if quote and CITED_CONTEXT_RE.search(quote) and attr != "cited_work":
            warnings.append({
                "code": "CITED_WORK_ATTRIBUTION",
                "np_id": np_id,
                "message": "Quote shows citation markers (e.g., 'prior work', 'et al.', '[n]') but attribution != 'cited_work'",
            })

        if isinstance(a.get("trusty_uri"), str) and a["trusty_uri"]:
            suf = a["trusty_uri"].rsplit("/", 1)[-1].split("#", 1)[0]
            if not TRUSTY_SUFFIX_RE.match(suf):
                warnings.append({
                    "code": "INVALID_TRUSTY_URI_INLINE",
                    "np_id": np_id,
                    "message": f"Inline trusty_uri has non-standard suffix '{suf}'",
                })

    # 7. Metadata / scanned page / rejected_candidates reminders
    for d in docs:
        if not (d.get("metadata") or {}).get("doi"):
            warnings.append({
                "code": "MISSING_DOI_USE_URN",
                "message": f"Document '{d.get('filename')}' lacks DOI; verify provenance uses {d.get('local_urn')}",
            })
        if d.get("unreadable_pages"):
            warnings.append({
                "code": "SCANNED_PAGES_PRESENT",
                "message": f"Document '{d.get('filename')}' has unreadable/scanned pages {d['unreadable_pages']}; ensure uncertainty records this",
            })

    if "rejected_candidates" not in result_obj and assertions:
        warnings.append({
            "code": "NO_REJECTED_CANDIDATES_FIELD",
            "message": "Consider recording unsupported/ambiguous candidates in 'rejected_candidates' when applicable",
        })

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
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    case_path = input_dir / "case.json"
    case_data: dict[str, Any] = {}
    if case_path.is_file():
        try:
            loaded = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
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
        raw_res = result_path.read_text(encoding="utf-8", errors="replace")
        if GARBLED_RE.search(raw_res):
            errors.append({"code": "GARBLED_TEXT", "path": str(result_path), "message": "Garbled text detected in result.json"})
        try:
            parsed = json.loads(raw_res)
            if not isinstance(parsed, dict):
                errors.append({"code": "RESULT_NOT_OBJECT", "path": str(result_path), "message": "result.json root must be a JSON object"})
            else:
                result_obj = parsed
        except Exception as exc:
            errors.append({"code": "RESULT_INVALID_JSON", "path": str(result_path), "message": f"Invalid JSON in result.json: {exc}"})

    if result_obj is not None:
        if not result_obj.get("case_id"):
            errors.append({"code": "CASE_ID_MISSING", "path": "case_id", "message": "result.json missing case_id"})
        elif expected_case_id and result_obj.get("case_id") != expected_case_id:
            errors.append({
                "code": "CASE_ID_MISMATCH",
                "path": "case_id",
                "message": f"case_id '{result_obj.get('case_id')}' != expected '{expected_case_id}'",
            })

        validate_contract(result_obj, contract, errors)
        scan_strings_for_text_issues(result_obj, "result", errors)

        deliverables = collect_deliverable_paths(
            result_obj, output_dir, work_dir, explicit_trig, explicit_jsonld, explicit_assertions
        )
        for label, dpath in deliverables:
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
        metrics = {
            "assertions_checked": 0,
            "quotes_checked": 0,
            "quotes_matched": 0,
            "tables_checked": 0,
            "tables_verified": 0,
            "number_checks": {"verified": 0, "derived": 0, "unverified": 0},
        }

    report = {
        "verify_version": "2.0.0",
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "metrics": metrics,
    }
    (work_dir / "verify_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return (0 if len(errors) == 0 else 1), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Strictly read-only Nanopublication contract and quality verifier.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--assertions", help="Optional assertions JSON/JSONL override")
    ap.add_argument("--trig", help="Optional TriG file override")
    ap.add_argument("--jsonld", help="Optional JSON-LD file override")
    args = ap.parse_args(argv)

    code, report = run_verify(
        pathlib.Path(args.input),
        pathlib.Path(args.work),
        pathlib.Path(args.output),
        explicit_assertions=args.assertions,
        explicit_trig=args.trig,
        explicit_jsonld=args.jsonld,
    )
    print(
        f"np_verify {'PASS' if code == 0 else 'FAIL'} | errors={len(report['errors'])} "
        f"| warnings={len(report['warnings'])} | metrics={json.dumps(report['metrics'])}"
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
