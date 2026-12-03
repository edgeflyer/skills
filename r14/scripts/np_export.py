#!/usr/bin/env python3
"""Deterministic 4-graph Nanopublication exporter (TriG, JSON-LD, JSONL) with Trusty URI.

Strictly preserves 4-graph boundaries (Head, assertion, provenance, pubinfo),
encodes negative/null assertions exclusively via reified rdf:Statement nodes
(never bare positive triples), supports Trusty URI generation & verification,
and never modifies $OUTPUT/result.json.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
from typing import Any

TOOL_URI = "https://w3id.org/np/tool/r14-v2.0.0"
DEFAULT_BASE_URI = "https://w3id.org/np/trusty/"
PLACEHOLDER_NP_URI = "urn:np-placeholder:np"

NS = {
    "np": "http://www.nanopub.org/nschema#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "prov": "http://www.w3.org/ns/prov#",
    "dct": "http://purl.org/dc/terms/",
    "pav": "http://purl.org/pav/",
    "npvocab": "https://w3id.org/np/vocab/",
    "npprop": "https://w3id.org/np/prop/",
    "npres": "https://w3id.org/np/entity/",
}

CONTROLLED_VOCAB: dict[str, list[str]] = {
    "direction_and_magnitude": [
        "increases",
        "decreases",
        "improves",
        "reduces",
        "outperforms",
        "correlates_with",
        "positively_correlates_with",
        "negatively_correlates_with",
        "affects",
        "alters",
    ],
    "biological_and_causal": [
        "activates",
        "inhibits",
        "upregulates",
        "downregulates",
        "binds_to",
        "induces",
        "suppresses",
        "treats",
        "causes",
        "prevents",
        "mediates",
    ],
    "attribute_and_evaluation": [
        "associated_with",
        "risk_factor_for",
        "biomarker_for",
        "part_of",
        "located_in",
        "expressed_in",
        "measured_in",
        "evaluated_on",
        "produces",
    ],
    "null_and_equivalence": [
        "no_significant_effect_on",
        "no_significant_difference_from",
        "equivalent_to",
        "inferior_to",
    ],
}

VOCAB_SET: frozenset[str] = frozenset(p for preds in CONTROLLED_VOCAB.values() for p in preds)
NEGATIVE_PREDICATES: frozenset[str] = frozenset({
    "no_significant_effect_on",
    "no_significant_difference_from",
    "fails_to_improve",
    "not_associated_with",
    "does_not_affect",
})
TRUSTY_SUFFIX_RE = re.compile(r"^RA[A-Za-z0-9_-]{43}$")
SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
FULL_URI_RE = re.compile(r"^(?:https?://|urn:)[^\s<>\"']+$")


def normalize_predicate(raw_pred: str) -> tuple[str, str, bool]:
    """Return (predicate_iri, predicate_label, is_custom). Never drops valid predicates."""
    p = (raw_pred or "").strip()
    if FULL_URI_RE.match(p):
        label = p.rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        return p, label, label not in VOCAB_SET
    if SNAKE_CASE_RE.match(p):
        return f"{NS['npvocab']}{p}", p, p not in VOCAB_SET
    slug = re.sub(r"[^a-z0-9_]+", "_", p.lower()).strip("_") or "related_to"
    if not slug[0].isalpha():
        slug = f"rel_{slug}"
    return f"{NS['npvocab']}{slug}", slug, slug not in VOCAB_SET


def is_negative_or_null(item: dict[str, Any], pred_label: str) -> bool:
    pol = str(item.get("polarity") or "positive").strip().lower()
    if pol == "negative":
        return True
    if bool(item.get("is_null_result")):
        return True
    if pred_label in NEGATIVE_PREDICATES or pred_label.startswith("no_significant_"):
        return True
    return False


def slugify_entity(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
    slug = re.sub(r"[^A-Za-z0-9]+", "_", text.strip()).strip("_")[:40]
    return f"{slug}_{digest}" if slug else f"entity_{digest}"


def entity_iri(text: str) -> str:
    t = (text or "").strip()
    if FULL_URI_RE.match(t):
        return t
    return f"{NS['npres']}{slugify_entity(t)}"


def escape_turtle_str(val: str) -> str:
    return (
        val.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def fmt_rdf_term(term: tuple[str, str, str | None]) -> str:
    """Format a quad term tuple (kind, value, datatype) for Turtle/TriG."""
    kind, val, dtype = term
    if kind == "iri":
        return f"<{val}>"
    lit = f'"{escape_turtle_str(val)}"'
    if dtype:
        if dtype == f"{NS['xsd']}boolean":
            return "true" if val.lower() == "true" else "false"
        return f"{lit}^^<{dtype}>"
    return lit


def fmt_canonical_term(term: tuple[str, str, str | None]) -> str:
    kind, val, dtype = term
    if kind == "iri":
        return f"<{val}>"
    if dtype:
        return f'"{escape_turtle_str(val)}"^^<{dtype}>'
    return f'"{escape_turtle_str(val)}"'


def compute_trusty_suffix(quads: list[tuple[tuple[str, str, str | None], ...]]) -> str:
    """Compute canonical RA + 43-char base64url SHA-256 Trusty URI suffix."""
    lines = sorted({
        f"{fmt_canonical_term(g)} {fmt_canonical_term(s)} {fmt_canonical_term(p)} {fmt_canonical_term(o)} ."
        for (g, s, p, o) in quads
    })
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    b64 = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"RA{b64}"


def _iri(val: str) -> tuple[str, str, str | None]:
    return ("iri", val, None)


def _str_lit(val: Any) -> tuple[str, str, str | None]:
    return ("lit", str(val), None)


def _bool_lit(val: bool) -> tuple[str, str, str | None]:
    return ("lit", "true" if val else "false", f"{NS['xsd']}boolean")


def _typed_lit(val: str, dtype: str) -> tuple[str, str, str | None]:
    return ("lit", val, dtype)


def resolve_doc_uri(item: dict[str, Any], index_data: dict[str, Any] | None, meta_override: dict[str, Any] | None) -> str:
    ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    src = str(ev.get("source") or item.get("source") or "").strip()

    doi = item.get("doi") or ev.get("doi")
    if not doi and meta_override and meta_override.get("doi"):
        doi = meta_override.get("doi")

    matched_doc = None
    if index_data and isinstance(index_data.get("documents"), list):
        for d in index_data["documents"]:
            if src and (d.get("filename") == src or d.get("doc_id") == src):
                matched_doc = d
                break
        if matched_doc is None and len(index_data["documents"]) == 1:
            matched_doc = index_data["documents"][0]

    if not doi and matched_doc:
        doi = (matched_doc.get("metadata") or {}).get("doi")
    if doi:
        clean = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I)
        return f"https://doi.org/{clean}"

    if matched_doc and matched_doc.get("local_urn"):
        return str(matched_doc["local_urn"])
    if meta_override and meta_override.get("local_urn"):
        return str(meta_override["local_urn"])
    if src:
        return f"urn:local:doc:{hashlib.sha256(src.encode('utf-8')).hexdigest()}"
    return f"urn:local:doc:{hashlib.sha256(b'unknown_source').hexdigest()}"


def build_nanopub_quads(
    item: dict[str, Any],
    np_base_iri: str,
    doc_uri: str,
    created_ts: str,
) -> tuple[list[tuple[tuple[str, str, str | None], ...]], dict[str, Any]]:
    """Construct the 4 named-graph quads for one assertion using np_base_iri."""
    g_head = _iri(f"{np_base_iri}#Head")
    g_assert = _iri(f"{np_base_iri}#assertion")
    g_prov = _iri(f"{np_base_iri}#provenance")
    g_pub = _iri(f"{np_base_iri}#pubinfo")
    np_node = _iri(np_base_iri)

    subj_txt = str(item.get("subject") or "").strip()
    pred_raw = str(item.get("predicate") or "").strip()
    obj_txt = str(item.get("object") or "").strip()
    pred_iri, pred_label, is_custom = normalize_predicate(pred_raw)
    neg_or_null = is_negative_or_null(item, pred_label)

    subj_iri = entity_iri(subj_txt)
    obj_iri = entity_iri(obj_txt)
    ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    certainty = str(item.get("certainty") or "observed").strip().lower()
    attribution = str(item.get("attribution") or "original_finding").strip()
    np_id = str(item.get("np_id") or item.get("id") or "np-1")

    quads: list[tuple[tuple[str, str, str | None], ...]] = []

    # 1. Head graph
    quads.extend([
        (g_head, np_node, _iri(f"{NS['rdf']}type"), _iri(f"{NS['np']}Nanopublication")),
        (g_head, np_node, _iri(f"{NS['np']}hasAssertion"), g_assert),
        (g_head, np_node, _iri(f"{NS['np']}hasProvenance"), g_prov),
        (g_head, np_node, _iri(f"{NS['np']}hasPublicationInfo"), g_pub),
    ])

    # 2. Assertion graph
    if neg_or_null:
        stmt_node = _iri(f"{np_base_iri}#statement")
        quads.extend([
            (g_assert, stmt_node, _iri(f"{NS['rdf']}type"), _iri(f"{NS['rdf']}Statement")),
            (g_assert, stmt_node, _iri(f"{NS['rdf']}subject"), _iri(subj_iri)),
            (g_assert, stmt_node, _iri(f"{NS['rdf']}predicate"), _iri(pred_iri)),
            (g_assert, stmt_node, _iri(f"{NS['rdf']}object"), _iri(obj_iri)),
            (g_assert, stmt_node, _iri(f"{NS['rdfs']}label"), _str_lit(f"{subj_txt} | {pred_label} | {obj_txt}")),
            (g_assert, stmt_node, _iri(f"{NS['npprop']}polarity"), _str_lit("negative")),
            (g_assert, stmt_node, _iri(f"{NS['npprop']}negated"), _bool_lit(True)),
            (g_assert, stmt_node, _iri(f"{NS['npprop']}isNullResult"), _bool_lit(bool(item.get("is_null_result", True)))),
        ])
        meta_target = stmt_node
    else:
        quads.extend([
            (g_assert, _iri(subj_iri), _iri(pred_iri), _iri(obj_iri)),
            (g_assert, _iri(subj_iri), _iri(f"{NS['rdfs']}label"), _str_lit(subj_txt)),
            (g_assert, _iri(obj_iri), _iri(f"{NS['rdfs']}label"), _str_lit(obj_txt)),
        ])
        meta_target = g_assert

    if item.get("conditions"):
        quads.append((g_assert, meta_target, _iri(f"{NS['npprop']}conditions"), _str_lit(item["conditions"])))
    if item.get("value") is not None and str(item.get("value")).strip():
        quads.append((g_assert, meta_target, _iri(f"{NS['npprop']}value"), _str_lit(item["value"])))
    if item.get("scope"):
        quads.append((g_assert, meta_target, _iri(f"{NS['npprop']}scope"), _str_lit(item["scope"])))
    quads.append((g_assert, meta_target, _iri(f"{NS['npprop']}certainty"), _str_lit(certainty)))

    # 3. Provenance graph
    quads.append((g_prov, g_assert, _iri(f"{NS['prov']}wasDerivedFrom"), _iri(doc_uri)))
    quote = ev.get("quote") or item.get("quote") or ""
    if quote:
        quads.append((g_prov, g_assert, _iri(f"{NS['npprop']}evidenceQuote"), _str_lit(quote)))
    ev_type = ev.get("evidence_type") or item.get("evidence_type") or ("table" if ev.get("table") else "direct")
    quads.append((g_prov, g_assert, _iri(f"{NS['npprop']}evidenceType"), _str_lit(ev_type)))
    quads.append((g_prov, g_assert, _iri(f"{NS['npprop']}certainty"), _str_lit(certainty)))
    for field_name, prop_name in (("source", "sourceFile"), ("page", "page"), ("section", "section"), ("paragraph", "paragraph")):
        val = ev.get(field_name) if ev.get(field_name) is not None else item.get(field_name)
        if val is not None and str(val).strip() != "":
            quads.append((g_prov, g_assert, _iri(f"{NS['npprop']}{prop_name}"), _str_lit(val)))
    tbl = ev.get("table") if isinstance(ev.get("table"), dict) else None
    if tbl:
        for tkey, prop_name in (("id", "tableId"), ("row", "tableRow"), ("column", "tableColumn"), ("value", "tableValue")):
            if tbl.get(tkey) is not None and str(tbl.get(tkey)).strip() != "":
                quads.append((g_prov, g_assert, _iri(f"{NS['npprop']}{prop_name}"), _str_lit(tbl[tkey])))

    # 4. Pubinfo graph
    quads.extend([
        (g_pub, np_node, _iri(f"{NS['dct']}created"), _typed_lit(created_ts, f"{NS['xsd']}dateTime")),
        (g_pub, np_node, _iri(f"{NS['dct']}identifier"), _str_lit(np_id)),
        (g_pub, np_node, _iri(f"{NS['pav']}createdBy"), _iri(TOOL_URI)),
        (g_pub, np_node, _iri(f"{NS['npprop']}attribution"), _str_lit(attribution)),
    ])

    info = {
        "np_id": np_id,
        "subject": subj_txt,
        "predicate": pred_label,
        "predicate_iri": pred_iri,
        "custom_predicate": is_custom,
        "object": obj_txt,
        "polarity": "negative" if neg_or_null else "positive",
        "is_null_result": neg_or_null,
        "certainty": certainty,
        "attribution": attribution,
        "doc_uri": doc_uri,
        "subject_iri": subj_iri,
        "object_iri": obj_iri,
    }
    return quads, info


def replace_placeholder_uri(
    quads: list[tuple[tuple[str, str, str | None], ...]],
    old_base: str,
    new_base: str,
) -> list[tuple[tuple[str, str, str | None], ...]]:
    def swap(term: tuple[str, str, str | None]) -> tuple[str, str, str | None]:
        k, v, dt_iri = term
        if k == "iri" and v.startswith(old_base):
            return ("iri", new_base + v[len(old_base):], dt_iri)
        return term

    return [(swap(g), swap(s), swap(p), swap(o)) for (g, s, p, o) in quads]


def render_trig(records: list[dict[str, Any]]) -> str:
    lines = [
        f"@prefix {pfx}: <{uri}> ."
        for pfx, uri in NS.items()
    ]
    lines.append("")
    for rec in records:
        quads = rec["quads"]
        by_graph: dict[str, list[tuple[Any, Any, Any]]] = {}
        for g, s, p, o in quads:
            by_graph.setdefault(g[1], []).append((s, p, o))
        for g_iri, triples in by_graph.items():
            lines.append(f"<{g_iri}> {{")
            for s, p, o in triples:
                lines.append(f"    {fmt_rdf_term(s)} {fmt_rdf_term(p)} {fmt_rdf_term(o)} .")
            lines.append("}")
        lines.append("")
    return "\n".join(lines)


def _term_to_jsonld(term: tuple[str, str, str | None]) -> Any:
    k, v, dtype = term
    if k == "iri":
        return {"@id": v}
    if dtype == f"{NS['xsd']}boolean":
        return v.lower() == "true"
    if dtype:
        return {"@value": v, "@type": dtype}
    return v


def render_jsonld(records: list[dict[str, Any]]) -> dict[str, Any]:
    nanopubs_out: list[dict[str, Any]] = []
    for rec in records:
        by_graph: dict[str, dict[str, dict[str, Any]]] = {}
        for g, s, p, o in rec["quads"]:
            g_iri = g[1]
            s_iri = s[1]
            p_iri = p[1]
            g_map = by_graph.setdefault(g_iri, {})
            node = g_map.setdefault(s_iri, {"@id": s_iri})
            val = _term_to_jsonld(o)
            if p_iri == f"{NS['rdf']}type" and isinstance(val, dict) and "@id" in val:
                node.setdefault("@type", []).append(val["@id"])
            else:
                node.setdefault(p_iri, []).append(val)

        graphs = []
        for g_iri, nodes in by_graph.items():
            graphs.append({"@id": g_iri, "@graph": list(nodes.values())})
        nanopubs_out.append({
            "np_id": rec["info"]["np_id"],
            "np_uri": rec["np_uri"],
            "trusty_uri": rec["trusty_uri"],
            "graphs": graphs,
        })
    return {"@context": dict(NS), "nanopublications": nanopubs_out}


def self_check_export(records: list[dict[str, Any]], trig_text: str, jsonld_obj: dict[str, Any], use_trusty: bool) -> list[str]:
    """Verify Trusty hashes, 4-graph completeness, TriG brace balance, and zero bare positive triples on negative assertions."""
    issues: list[str] = []
    if trig_text.count("{") != trig_text.count("}"):
        issues.append("Unbalanced braces in generated TriG")
    if not isinstance(jsonld_obj.get("nanopublications"), list):
        issues.append("Invalid JSON-LD structure")

    for rec in records:
        np_uri = rec["np_uri"]
        info = rec["info"]
        quads = rec["quads"]
        if use_trusty:
            suffix = np_uri.rsplit("/", 1)[-1]
            if not TRUSTY_SUFFIX_RE.match(suffix):
                issues.append(f"Invalid Trusty URI suffix for {info['np_id']}: {suffix}")
            placeholder_quads = replace_placeholder_uri(quads, np_uri, PLACEHOLDER_NP_URI)
            recomputed = compute_trusty_suffix(placeholder_quads)
            if recomputed != suffix:
                issues.append(f"Trusty hash mismatch for {info['np_id']}: {suffix} != {recomputed}")

        graph_names = {g[1].split("#")[-1] for (g, _, _, _) in quads}
        if not {"Head", "assertion", "provenance", "pubinfo"}.issubset(graph_names):
            issues.append(f"Missing required 4 graphs for {info['np_id']}: {graph_names}")

        if info["is_null_result"]:
            for g, s, p, o in quads:
                if g[1].endswith("#assertion") and s[1] == info["subject_iri"] and p[1] == info["predicate_iri"] and o[1] == info["object_iri"]:
                    issues.append(f"Bare positive triple leaked in negative/null assertion {info['np_id']}")

    return issues


def load_assertions(path: pathlib.Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if path.suffix.lower() == ".jsonl" or ("\n" in raw and not raw.startswith("[") and not raw.startswith("{")):
        out: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if line:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
        return out
    parsed = json.loads(raw)
    if isinstance(parsed, list):
        return [x for x in parsed if isinstance(x, dict)]
    if isinstance(parsed, dict):
        for k in ("nanopublications", "assertions", "items"):
            if isinstance(parsed.get(k), list):
                return [x for x in parsed[k] if isinstance(x, dict)]
        return [parsed]
    return []


def export_nanopubs(
    assertions: list[dict[str, Any]],
    index_data: dict[str, Any] | None = None,
    meta_override: dict[str, Any] | None = None,
    base_uri: str = DEFAULT_BASE_URI,
    use_trusty: bool = True,
    created_ts: str | None = None,
) -> tuple[list[dict[str, Any]], str, dict[str, Any], list[dict[str, Any]], list[str]]:
    ts = created_ts or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not base_uri.endswith(("/", "#")):
        base_uri += "/"

    records: list[dict[str, Any]] = []
    jsonl_items: list[dict[str, Any]] = []

    for idx, item in enumerate(assertions, 1):
        work_item = dict(item)
        work_item.setdefault("np_id", f"np-{idx:03d}")
        doc_uri = resolve_doc_uri(work_item, index_data, meta_override)

        if use_trusty:
            p_quads, info = build_nanopub_quads(work_item, PLACEHOLDER_NP_URI, doc_uri, ts)
            suffix = compute_trusty_suffix(p_quads)
            np_uri = f"{base_uri}{suffix}"
            quads = replace_placeholder_uri(p_quads, PLACEHOLDER_NP_URI, np_uri)
            trusty_uri = np_uri
        else:
            np_uri = f"{base_uri}{work_item['np_id']}"
            quads, info = build_nanopub_quads(work_item, np_uri, doc_uri, ts)
            trusty_uri = None

        records.append({
            "np_uri": np_uri,
            "trusty_uri": trusty_uri,
            "quads": quads,
            "info": info,
        })
        norm_item = dict(work_item)
        norm_item.update({
            "np_uri": np_uri,
            "trusty_uri": trusty_uri,
            "predicate_iri": info["predicate_iri"],
            "custom_predicate": info["custom_predicate"],
            "polarity": info["polarity"],
            "is_null_result": info["is_null_result"],
            "doc_uri": doc_uri,
            "created": ts,
        })
        jsonl_items.append(norm_item)

    trig_text = render_trig(records)
    jsonld_obj = render_jsonld(records)
    issues = self_check_export(records, trig_text, jsonld_obj, use_trusty)
    return records, trig_text, jsonld_obj, jsonl_items, issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic 4-graph Nanopublication exporter (TriG / JSON-LD / JSONL).")
    ap.add_argument("--assertions", help="Input assertions JSON/JSONL file")
    ap.add_argument("--index", help="Optional np_index.json for DOI/local_urn resolution")
    ap.add_argument("--metadata", help="Optional metadata JSON override")
    ap.add_argument("--out-dir", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--trig", help="Explicit output path for nanopubs.trig")
    ap.add_argument("--jsonld", help="Explicit output path for nanopubs.jsonld")
    ap.add_argument("--jsonl", help="Explicit output path for nanopublications.jsonl")
    ap.add_argument("--base-uri", default=DEFAULT_BASE_URI)
    ap.add_argument("--no-trusty", action="store_true", help="Disable Trusty URI hashing")
    ap.add_argument("--created", help="Deterministic ISO-8601 UTC timestamp")
    ap.add_argument("--dump-vocab", action="store_true", help="Print recommended controlled relation vocabulary and exit")
    args = ap.parse_args(argv)

    if args.dump_vocab:
        print(json.dumps({"controlled_vocabulary": CONTROLLED_VOCAB, "total": len(VOCAB_SET)}, ensure_ascii=False, indent=2))
        return 0

    if not args.assertions:
        ap.error("--assertions is required unless --dump-vocab is set")

    assertions = load_assertions(pathlib.Path(args.assertions))
    index_data = json.loads(pathlib.Path(args.index).read_text(encoding="utf-8")) if args.index and pathlib.Path(args.index).is_file() else None
    meta_override = json.loads(pathlib.Path(args.metadata).read_text(encoding="utf-8")) if args.metadata and pathlib.Path(args.metadata).is_file() else None

    records, trig_text, jsonld_obj, jsonl_items, issues = export_nanopubs(
        assertions=assertions,
        index_data=index_data,
        meta_override=meta_override,
        base_uri=args.base_uri,
        use_trusty=not args.no_trusty,
        created_ts=args.created,
    )
    if issues:
        print(f"np_export self-check FAILED: {issues}", file=sys.stderr)
        return 1

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    trig_path = pathlib.Path(args.trig) if args.trig else out_dir / "nanopubs.trig"
    jsonld_path = pathlib.Path(args.jsonld) if args.jsonld else out_dir / "nanopubs.jsonld"
    jsonl_path = pathlib.Path(args.jsonl) if args.jsonl else out_dir / "nanopublications.jsonl"

    trig_path.parent.mkdir(parents=True, exist_ok=True)
    jsonld_path.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)

    trig_path.write_text(trig_text, encoding="utf-8")
    jsonld_path.write_text(json.dumps(jsonld_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    jsonl_path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in jsonl_items) + ("\n" if jsonl_items else ""), encoding="utf-8")

    print(
        f"np_export OK | count={len(records)} | trusty={not args.no_trusty} "
        f"| trig={trig_path} | jsonld={jsonld_path} | jsonl={jsonl_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
