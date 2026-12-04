#!/usr/bin/env python3
"""Read-only corpus ingestion, provenance audit, contract parsing, and unit reader for r15 v2.1.

Strictly read-only on --input and NEVER touches --output / result.json.
Writes working artifacts ONLY into --work ($CASE_WORK_DIR or /app/work):
  ingest_meta.json, contract_summary.json, units.jsonl, sources.json,
  source_audit.json, corpus_map.json, clean_corpus.md, tables_and_metrics.md

Two modes:
  1. Ingest (default): python3 kg_ingest.py [--input /input] [--work /app/work] [--task-chars 8000]
  2. Read units:       python3 kg_ingest.py --show [--work /app/work] [--source SID] [--section STR]
                         [--page N] [--pages A-B] [--grep REGEX] [--from-order N] [--to-order M]
                         [--ids ID1,ID2] [--max-chars 14000] [--no-text]
"""

import argparse
from collections import defaultdict
import csv
import hashlib
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile


SOURCE_IDS = ("source_id", "id", "key", "role")
SOURCE_REFS = (
    "source_id", "source", "doc", "paper", "document", "paper_id", "doc_id",
    "document_id", "article_id", "source_key", "role",
)
TEXT_KEYS = ("text", "content", "paragraph", "body", "value")
PARAGRAPH_IDS = ("paragraph_id", "id", "pid", "para_id", "xml_id", "anchor")
METADATA_KEYS = {
    "doi": ("doi", "DOI"),
    "title": ("title", "article_title", "article-title"),
    "authors": ("authors", "author"),
    "license": ("license", "licence", "license_url"),
    "sha256_expected": ("sha256", "sha256_expected", "source_sha256", "hash"),
}
FILE_KEYS = (
    "file", "files", "filename", "file_name", "path", "material", "material_file",
    "source_file", "publisher_file", "publisher_xml", "json", "xml", "json_file", "xml_file",
    "jats", "jats_file", "file_path", "material_json",
)
TRANSLATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")
SUFFIX_FORMATS = {".json": "json", ".xml": "xml", ".nxml": "xml", ".jats": "xml"}
UNSTRUCTURED_EXT = {
    ".pdf", ".md", ".markdown", ".txt", ".html", ".htm", ".tex",
    ".csv", ".tsv", ".docx", ".jsonl", ".ndjson",
}
SKIP_FILES = {"case.json", "task.md", "TASK.md", "instructions.md", "resources.yaml", "resources.yml"}

CONTRACT_META_KEYS = {
    "format", "file", "filename", "path", "title", "description", "desc",
    "examples", "example", "default", "type", "additionalProperties",
    "additional_properties", "$schema", "$ref", "$id", "$defs", "definitions",
    "version", "notes", "note", "strict", "allows_extra", "allow_extra",
    "encoding", "mime_type", "enum", "const", "items", "minItems", "maxItems",
}
CONTRACT_WRAPPER_KEYS = ("schema", "json_schema", "result_schema")
CONTRACT_FIELD_MAP_KEYS = ("direct_fields", "output_fields", "fields", "required_fields", "required", "outputs", "keys")

STOP_TERMS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are", "have", "has", "had",
    "into", "than", "then", "when", "where", "which", "while", "each", "both", "more", "most", "such",
    "using", "used", "based", "between", "across", "within", "during", "after", "before", "under",
    "over", "about", "through", "however", "although", "because", "therefore", "their", "these",
    "those", "they", "them", "been", "being", "also", "only", "well", "some", "many", "other",
    "introduction", "methods", "materials", "results", "discussion", "conclusion", "conclusions",
    "abstract", "references", "acknowledgments", "supplementary", "table", "figure", "section",
    "study", "studies", "paper", "papers", "work", "data", "analysis", "model", "models", "method",
    "methods", "approach", "value", "values", "showed", "shown", "reported", "observed",
}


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


def write_atomic(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent), mode="w", encoding="utf-8",
                                     newline="\n", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, str(path))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").replace("\u00ad", "")
    text = re.sub(r"(\w)-\s*\r?\n\s*([a-z])", r"\1\2", text)
    text = re.sub(r"-\r?\n([^\W\d_])",
                  lambda match: match[1] if match[1].islower() else match[0], text)
    text = re.sub(r"[‘’‛′]", "'", text)
    text = re.sub(r"[“”‟″]", '"', text)
    text = re.sub(r"[‐‑‒–—―−]", "-", text)
    return " ".join(text.translate(TRANSLATION).split()).casefold()


def same_text(first, second):
    a, b = normalize(first), normalize(second)
    return a == b or "".join(a.split()) == "".join(b.split())


def first_text(row, keys, *, allow_blank=False):
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and (allow_blank or value.strip()):
            return value
    return None


def file_format(path):
    """Detect structured JSON or XML by suffix or content sniffing (e.g. renamed *.txt)."""
    suffix = path.suffix.lower()
    if suffix in SUFFIX_FORMATS:
        return SUFFIX_FORMATS[suffix]
    if suffix in (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".svg",
                  ".zip", ".gz", ".tar", ".csv", ".tsv", ".bib", ".ris", ".py", ".sh",
                  ".docx", ".doc", ".jsonl", ".ndjson"):
        return None
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    text = head.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n")
    if text.startswith("<?xml") or re.match(r"<(?:!DOCTYPE\s+)?[A-Za-z][\w:.-]*[\s>/]", text):
        # Distinguish HTML from XML/JATS
        if not re.match(r"<(?:!DOCTYPE\s+)?html\b", text, re.I):
            return "xml"
    if text[:1] in ("{", "["):
        return "json"
    return None


# ---------- output_contract & case_id ----------

def find_key(obj, pred, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if pred(k):
                return v, (path + "." + k).lstrip(".")
        for k, v in obj.items():
            r = find_key(v, pred, path + "." + str(k))
            if r[1]:
                return r
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            r = find_key(v, pred, "%s[%d]" % (path, i))
            if r[1]:
                return r
    return None, None


def guess_type(desc):
    s = json.dumps(desc, ensure_ascii=False).lower() if not isinstance(desc, str) else desc.lower()
    if re.search(r"\b(array|list)\b|列表|数组|清单|\[\]", s):
        return "array"
    if re.search(r"\b(object|dict|map(ping)?)\b|对象|字典|映射", s):
        return "object"
    if re.search(r"\b(integer|number|float|int)\b|数值|整数", s):
        return "number"
    if re.search(r"\bboolean\b|布尔", s):
        return "boolean"
    if re.search(r"\bstring\b|字符串|文本", s):
        return "string"
    return None


def _normalize_schema_type(t):
    if isinstance(t, list):
        non_null = [str(x) for x in t if x is not None and x != "null"]
        if not non_null:
            return None
        return non_null[0] if len(non_null) == 1 else non_null
    if isinstance(t, str) and t.strip():
        return t.strip()
    return None


def _extract_enum(spec):
    if not isinstance(spec, dict):
        return None
    if isinstance(spec.get("enum"), list) and spec["enum"]:
        return list(spec["enum"])
    if "const" in spec:
        return [spec["const"]]
    return None


def _extract_nested_schema(spec):
    if not isinstance(spec, dict):
        return None, True
    props_dict = None
    req_set = set()
    allows_extra = _extract_allows_extra(spec)
    sources = [spec]
    for wkey in CONTRACT_WRAPPER_KEYS:
        if isinstance(spec.get(wkey), dict):
            sources.append(spec[wkey])
            allows_extra = allows_extra and _extract_allows_extra(spec[wkey])
    if isinstance(spec.get("allOf"), list):
        for sub in spec["allOf"]:
            if isinstance(sub, dict):
                sources.append(sub)
                allows_extra = allows_extra and _extract_allows_extra(sub)
    nested = {}
    for src in sources:
        has_req = isinstance(src.get("required"), list) and all(isinstance(x, str) for x in src["required"])
        local_req = set(src["required"]) if has_req else set()
        if has_req:
            req_set.update(local_req)
        props = src.get("properties")
        if isinstance(props, dict):
            props_dict = True
            for cname, cspec in props.items():
                ctype = _normalize_schema_type(cspec.get("type") if isinstance(cspec, dict) else None) or guess_type(cspec)
                cenum = _extract_enum(cspec)
                creq = (cname in local_req) if has_req else True
                if cname in nested:
                    if not nested[cname].get("type") and ctype:
                        nested[cname]["type"] = ctype
                    if not nested[cname].get("enum") and cenum:
                        nested[cname]["enum"] = cenum
                    nested[cname]["required"] = nested[cname]["required"] or creq
                else:
                    entry = {"type": ctype, "required": creq}
                    if cenum is not None:
                        entry["enum"] = cenum
                    nested[cname] = entry
    if not props_dict and not req_set:
        return None, allows_extra
    for rname in req_set:
        if rname not in nested:
            nested[rname] = {"type": None, "required": True}
        else:
            nested[rname]["required"] = True
    return nested or None, allows_extra


def _merge_field(by_name, order, item, force_required=None):
    name = str(item.get("name") or "").strip()
    if not name:
        return
    req = item.get("required", True) is not False
    if force_required is True:
        req = True
    elif force_required is False:
        req = False
    depth = item.get("depth")
    if not isinstance(depth, int):
        depth = 1 if "." not in name else name.count(".") + 1
    if name not in by_name:
        rec = {
            "name": name,
            "type": item.get("type"),
            "required": req,
            "depth": depth,
            "description": item.get("description") or "",
        }
        if item.get("enum") is not None:
            rec["enum"] = list(item["enum"])
        if item.get("nested_properties") is not None:
            rec["nested_properties"] = item["nested_properties"]
            rec["nested_allows_extra"] = item.get("nested_allows_extra", True)
        by_name[name] = rec
        order.append(name)
        return
    cur = by_name[name]
    if not cur.get("type") and item.get("type"):
        cur["type"] = item["type"]
    elif cur.get("type") and item.get("type") and cur["type"] != item["type"]:
        a = cur["type"] if isinstance(cur["type"], list) else [cur["type"]]
        b = item["type"] if isinstance(item["type"], list) else [item["type"]]
        merged_t = list(dict.fromkeys(a + b))
        cur["type"] = merged_t[0] if len(merged_t) == 1 else merged_t
    if not cur.get("description") and item.get("description"):
        cur["description"] = item["description"]
    if item.get("enum") and not cur.get("enum"):
        cur["enum"] = list(item["enum"])
    if item.get("nested_properties"):
        existing_np = cur.setdefault("nested_properties", {})
        for ck, cv in item["nested_properties"].items():
            existing_np.setdefault(ck, cv)
        if "nested_allows_extra" in item:
            cur["nested_allows_extra"] = cur.get("nested_allows_extra", True) and item["nested_allows_extra"]
    if force_required is True:
        cur["required"] = True
    elif force_required is None and req:
        cur["required"] = True


def _extract_allows_extra(raw):
    if not isinstance(raw, dict):
        return True
    if (raw.get("additionalProperties") is False or raw.get("additional_properties") is False
            or raw.get("allows_extra") is False or raw.get("allow_extra") is False
            or raw.get("strict") is True):
        return False
    return True


def interpret_contract(raw, *, in_field_map=False):
    fields, allows_extra, schema = [], True, None
    if isinstance(raw, str):
        try:
            return interpret_contract(json.loads(raw), in_field_map=in_field_map)
        except Exception:
            names = re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)`", raw) or re.findall(
                r"^\s*[-*]\s*([A-Za-z_][A-Za-z0-9_.]*)\s*[:：]", raw, re.M)
            for n in dict.fromkeys(names):
                fields.append({
                    "name": n,
                    "type": None,
                    "required": True,
                    "depth": 1 if "." not in n else n.count(".") + 1,
                    "description": "",
                })
            return fields, allows_extra, schema
    if isinstance(raw, list):
        by_name, order = {}, []
        for x in raw:
            if isinstance(x, str):
                _merge_field(by_name, order, {"name": x, "type": None, "required": True, "description": ""})
            elif isinstance(x, dict):
                n = x.get("name") or x.get("field") or x.get("key") or x.get("id")
                if n:
                    nested_props, nested_extra = _extract_nested_schema(x)
                    _merge_field(by_name, order, {
                        "name": str(n),
                        "type": _normalize_schema_type(x.get("type")) or guess_type(x),
                        "required": x.get("required", True) is not False,
                        "enum": _extract_enum(x),
                        "nested_properties": nested_props,
                        "nested_allows_extra": nested_extra,
                        "description": x.get("description") or x.get("desc") or "",
                    })
                elif any(k in x for k in ("properties", "allOf") + CONTRACT_WRAPPER_KEYS + CONTRACT_FIELD_MAP_KEYS):
                    sub_f, sub_a, sub_s = interpret_contract(x)
                    allows_extra = allows_extra and sub_a
                    schema = schema or sub_s
                    for item in sub_f:
                        _merge_field(by_name, order, item)
        return [by_name[n] for n in order], allows_extra, schema
    if isinstance(raw, dict):
        allows_extra = _extract_allows_extra(raw)
        has_structured = (
            not in_field_map and (
                ("properties" in raw and isinstance(raw["properties"], dict))
                or ("allOf" in raw and isinstance(raw["allOf"], list))
                or any(k in raw and isinstance(raw[k], (dict, list, str)) for k in CONTRACT_WRAPPER_KEYS)
                or any(k in raw and isinstance(raw[k], (dict, list, str)) for k in CONTRACT_FIELD_MAP_KEYS)
                or ("optional_fields" in raw and isinstance(raw["optional_fields"], (dict, list, str)))
            )
        )
        if has_structured:
            by_name, order = {}, []
            for wkey in CONTRACT_WRAPPER_KEYS:
                if wkey in raw and isinstance(raw[wkey], (dict, list, str)):
                    sub_f, sub_a, sub_s = interpret_contract(raw[wkey])
                    allows_extra = allows_extra and sub_a
                    schema = sub_s or schema
                    for item in sub_f:
                        _merge_field(by_name, order, item)
            if "allOf" in raw and isinstance(raw["allOf"], list):
                for sub in raw["allOf"]:
                    sub_f, sub_a, sub_s = interpret_contract(sub)
                    allows_extra = allows_extra and sub_a
                    schema = sub_s or schema
                    for item in sub_f:
                        _merge_field(by_name, order, item)
            has_props = "properties" in raw and isinstance(raw["properties"], dict)
            has_explicit_req = isinstance(raw.get("required"), list) and all(
                isinstance(x, str) for x in raw["required"]
            )
            if has_props:
                schema = raw
                req = set(raw["required"]) if has_explicit_req else set()
                for n, spec in raw["properties"].items():
                    t = _normalize_schema_type(spec.get("type") if isinstance(spec, dict) else None)
                    nested_props, nested_extra = _extract_nested_schema(spec)
                    _merge_field(by_name, order, {
                        "name": str(n),
                        "type": t or guess_type(spec),
                        "required": (n in req) if has_explicit_req else True,
                        "enum": _extract_enum(spec),
                        "nested_properties": nested_props,
                        "nested_allows_extra": nested_extra,
                        "description": (spec.get("description") if isinstance(spec, dict) else "") or "",
                    })
            for key in CONTRACT_FIELD_MAP_KEYS:
                if key not in raw or not isinstance(raw[key], (list, dict, str)):
                    continue
                if key == "required" and has_props and has_explicit_req:
                    for name in raw[key]:
                        _merge_field(by_name, order, {"name": name, "type": None, "required": True, "description": ""},
                                     force_required=True)
                    continue
                sub_f, sub_a, sub_s = interpret_contract(raw[key], in_field_map=isinstance(raw[key], dict))
                allows_extra = allows_extra and sub_a
                schema = schema or sub_s
                force = True if key in ("required_fields", "required") else None
                for item in sub_f:
                    _merge_field(by_name, order, item, force_required=force)
            if "optional_fields" in raw and isinstance(raw["optional_fields"], (list, dict, str)):
                sub_f, sub_a, _ = interpret_contract(raw["optional_fields"], in_field_map=isinstance(raw["optional_fields"], dict))
                allows_extra = allows_extra and sub_a
                for item in sub_f:
                    _merge_field(by_name, order, item, force_required=False)
            return [by_name[n] for n in order], allows_extra, schema

        for n, spec in raw.items():
            name = str(n)
            if name.startswith("$") or (not in_field_map and name in CONTRACT_META_KEYS):
                continue
            if in_field_map and name in CONTRACT_META_KEYS and not isinstance(spec, dict):
                continue
            nested_props, nested_extra = _extract_nested_schema(spec)
            frec = {
                "name": name,
                "type": (_normalize_schema_type(spec.get("type")) if isinstance(spec, dict) else None) or guess_type(spec),
                "required": (spec.get("required", True) is not False) if isinstance(spec, dict) else True,
                "depth": 1 if "." not in name else name.count(".") + 1,
                "description": spec if isinstance(spec, str) else
                (spec.get("description", "") if isinstance(spec, dict) else ""),
            }
            enum_vals = _extract_enum(spec)
            if enum_vals is not None:
                frec["enum"] = enum_vals
            if nested_props is not None:
                frec["nested_properties"] = nested_props
                frec["nested_allows_extra"] = nested_extra
            fields.append(frec)
    return fields, allows_extra, schema


def contract_from(case, task_md):
    is_contract = lambda k: isinstance(k, str) and re.sub(r"[^a-z]", "", k.lower()) in (
        "outputcontract", "outputschema", "resultcontract", "resultschema", "requiredoutputs", "outputfields"
    )
    raw, where = (find_key(case, is_contract) if case is not None else (None, None))
    if raw is None and task_md:
        m = re.search(r"output[_ ]contract[^\n]*\n+```(?:json)?\n(.*?)```", task_md, re.S | re.I)
        if m:
            raw, where = m.group(1), "task.md"
        else:
            m = re.search(r"output[_ ]contract\s*[:：]?\s*\n((?:\s*[-*].*\n)+)", task_md, re.I)
            if m:
                raw, where = m.group(1), "task.md"
    if raw is None:
        return {"found": False, "where": None, "fields": [], "allows_extra": True, "status_enum": None}
    fields, allows_extra, _ = interpret_contract(raw)
    status_enum = next((f.get("enum") for f in fields if f.get("name") == "status" and isinstance(f.get("enum"), list)), None)
    return {"found": True, "where": where, "fields": fields, "allows_extra": allows_extra, "status_enum": status_enum}


def case_id_from(case, task_md):
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "id", "case"):
            v = case.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v)
            if isinstance(v, dict) and v.get("id"):
                return str(v["id"])
        v, _ = find_key(case, lambda k: k in ("case_id", "caseId"))
        if isinstance(v, (str, int)):
            return str(v)
    if task_md:
        m = re.search(r"case[_ ]id\s*[:：=]\s*`?([A-Za-z0-9_.:-]+)", task_md, re.I)
        if m:
            return m.group(1)
    return None


# ---------- corpus indexing ----------

def issue(issues, severity, code, message, where):
    issues.append({"severity": severity, "code": code, "message": message, "where": where})


def manifest_entries(manifest):
    identifying_keys = set(FILE_KEYS)
    for group in METADATA_KEYS.values():
        identifying_keys.update(group)

    def candidates(value, key=""):
        if isinstance(value, list):
            if value and all(isinstance(row, dict) for row in value):
                strengths = [len(identifying_keys.intersection(row)) for row in value]
                if min(strengths) >= 1:
                    named = key in ("sources", "papers", "articles", "documents", "materials")
                    yield (named, sum(strengths) / len(value), len(value)), value
            for child in value:
                yield from candidates(child)
        elif isinstance(value, dict):
            for name, child in value.items():
                yield from candidates(child, name.casefold())

    found = max(candidates(manifest), default=None, key=lambda item: item[0])
    if not found:
        raise ValueError("corpus-manifest.json 未找到来源对象数组")
    return found[1]


def fill_metadata(source, row, keys=None):
    for key in keys or METADATA_KEYS:
        aliases = METADATA_KEYS[key]
        value = next((row[name] for name in aliases if row.get(name)), None)
        if source.get(key) is None and value is not None:
            source[key] = value


def source_key(value):
    value = value.strip().casefold()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)


def source_reference(row, refs, inherited, keys):
    for key in keys:
        if key not in row:
            continue
        value = row[key]
        if isinstance(value, dict):
            value = first_text(value, (*SOURCE_IDS, "doi", "title"))
        if isinstance(value, str) and value.strip():
            return refs.get(source_key(value)), value
    return inherited


def source_aliases(entries, sources):
    choices = defaultdict(set)
    for index, (entry, source) in enumerate(zip(entries, sources)):
        conventional = (("primary", "secondary")[index],) if index < 2 else ()
        candidates = [source["source_id"], "S{}".format(index + 1), *conventional]
        candidates.extend(entry.get(key) for key in (*SOURCE_IDS, "doi", "DOI", "title"))
        candidates.extend(source.get(key) for key in ("doi", "title"))
        for value in candidates:
            if isinstance(value, str) and value.strip():
                choices[source_key(value)].add(source["source_id"])
    aliases = {alias: next(iter(ids)) for alias, ids in choices.items() if len(ids) == 1}
    aliases.update((source_key(source["source_id"]), source["source_id"]) for source in sources)
    return aliases


def file_names(value):
    if isinstance(value, str):
        if value.strip() and len(value) <= 255 and "\n" not in value:
            yield value.strip()
    elif isinstance(value, list):
        for item in value:
            yield from file_names(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from file_names(key)
            yield from file_names(item)


def associate_files(root, entries, sources):
    manifest = root / "corpus-manifest.json"
    aggregate = root / "material.json"
    every = {path: file_format(path) for path in sorted(root.rglob("*"))
             if path.is_file() and path not in (manifest, aggregate) and path.name not in SKIP_FILES}
    formats = {path: kind for path, kind in every.items() if kind}
    files = list(formats.keys())
    relative = {path.relative_to(root).as_posix(): path for path in files}
    relative_all = {path.relative_to(root).as_posix(): path for path in every}
    basenames = defaultdict(list)
    basenames_all = defaultdict(list)
    for path in files:
        basenames[path.name].append(path)
    for path in every:
        basenames_all[path.name].append(path)
    assigned = {}
    for entry, source in zip(entries, sources):
        identifier = source["source_id"]
        for key in FILE_KEYS:
            for name in file_names(entry.get(key)):
                candidate = Path(name)
                found = relative.get(candidate.as_posix())
                if found is None and len(basenames[candidate.name]) == 1:
                    found = basenames[candidate.name][0]
                if found is not None:
                    if found in assigned and assigned[found] != identifier:
                        raise ValueError("同一材料文件被分配给两篇来源：{}".format(found))
                    assigned[found] = identifier
    for entry, source in zip(entries, sources):
        identifier = source["source_id"]
        for key in FILE_KEYS:
            for name in file_names(entry.get(key)):
                candidate = Path(name)
                found = relative_all.get(candidate.as_posix())
                if found is None and len(basenames_all[candidate.name]) == 1:
                    found = basenames_all[candidate.name][0]
                if found is not None and formats.get(found) is None:
                    assigned.setdefault(found, identifier)
    for path in files:
        for index, role in enumerate(("primary", "secondary")):
            if index < len(sources) and role in path.name.casefold():
                assigned.setdefault(path, sources[index]["source_id"])
                break
    return assigned, {path: formats.get(path) for path in assigned}


def metadata_blocks(value):
    if isinstance(value, dict):
        yield value
        for key in ("metadata", "article", "paper", "document", "front", "article-meta", "article_meta"):
            yield from metadata_blocks(value.get(key))


def own_doi(content):
    for block in metadata_blocks(content):
        for name in METADATA_KEYS["doi"]:
            if isinstance(block.get(name), str) and block[name].strip():
                return block[name].strip()
    return None


def json_paragraphs(value, section=None, refs=None, inherited=(None, None), in_array=False, *, root=False):
    if isinstance(value, dict):
        heading_keys = ("section", "heading", "name") if root and refs is not None else (
            "section", "title", "heading", "name"
        )
        local_section = first_text(value, heading_keys) or section
        paragraph_id = first_text(value, PARAGRAPH_IDS) if in_array else None
        text = first_text(value, TEXT_KEYS, allow_blank=True) if in_array else None
        if refs is not None:
            keys = SOURCE_REFS if root else SOURCE_REFS + ("doi", "DOI")
            if not root and text is None:
                keys += tuple(key for key in ("id", "key") if isinstance(value.get(key), str)
                              and source_key(value[key]) in refs)
            inherited = source_reference(value, refs, inherited, keys)
        if paragraph_id is not None and text is not None:
            style = (first_text(value, ("kind", "type", "tag", "paragraph_type")) or "").casefold()
            heading = value.get("is_heading") is True or style in (
                "title", "heading", "section_title", "section_heading"
            )
            yield paragraph_id, text, local_section, heading, inherited
            return
        for child in value.values():
            yield from json_paragraphs(child, local_section, refs, inherited)
    elif isinstance(value, list):
        for child in value:
            yield from json_paragraphs(child, section, refs, inherited, in_array=True)


def xml_document(file):
    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    root = ET.parse(str(file)).getroot()
    doi = next(("".join(element.itertext()).strip() for element in root.iter()
                if tag(element) == "article-id" and (element.get("pub-id-type") or "").casefold() == "doi"), None)
    return list(xml_paragraphs(root)), doi or None


def _table_rows_to_markdown(rows, caption=None, footnotes=None):
    clean_rows = [[" ".join(str(cell or "").split()).replace("|", "\\|") for cell in row] for row in rows if any(str(c or "").strip() for c in row)]
    if not clean_rows:
        return ""
    ncols = max(len(r) for r in clean_rows)
    padded = [r + [""] * (ncols - len(r)) for r in clean_rows]
    lines = []
    if caption:
        lines.append(caption.strip())
    lines.append("| " + " | ".join(padded[0]) + " |")
    lines.append("| " + " | ".join(["---"] * ncols) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    if footnotes:
        for fn in footnotes:
            if fn.strip():
                lines.append(fn.strip())
    return "\n".join(lines)


def xml_tables(file, source_id="unknown"):
    """Extract JATS <table-wrap> tables + captions + footnotes without touching <p> extraction."""
    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    root = ET.parse(str(file)).getroot()
    tables = []

    def visit(element, section):
        name = tag(element)
        if name in ("sec", "abstract", "app"):
            heading = next((child for child in element if tag(child) == "title"), None)
            if heading is not None:
                section = "".join(heading.itertext()).strip() or section
        if name == "table-wrap":
            tw_id = element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id") or "tw-{}".format(len(tables) + 1)
            lbl_el = next((c for c in element if tag(c) == "label"), None)
            cap_el = next((c for c in element if tag(c) == "caption"), None)
            lbl = " ".join("".join(lbl_el.itertext()).split()) if lbl_el is not None else ""
            cap = " ".join("".join(cap_el.itertext()).split()) if cap_el is not None else ""
            caption = " — ".join(x for x in (lbl, cap) if x)
            rows = []
            for tbl in element.iter():
                if tag(tbl) == "tr":
                    cells = [" ".join("".join(c.itertext()).split()) for c in tbl if tag(c) in ("th", "td")]
                    if cells:
                        rows.append(cells)
            footnotes = []
            for fn_wrap in element.iter():
                if tag(fn_wrap) == "table-wrap-foot":
                    ft = " ".join("".join(fn_wrap.itertext()).split())
                    if ft:
                        footnotes.append(ft)
            md = _table_rows_to_markdown(rows, caption=caption, footnotes=footnotes)
            if md or caption:
                tables.append({
                    "source_id": source_id,
                    "table_id": tw_id,
                    "section": section,
                    "caption": caption,
                    "footnotes": footnotes,
                    "rows": rows,
                    "markdown": md or caption,
                    "file": str(Path(file).resolve()),
                })
            return
        for child in element:
            visit(child, section)

    visit(root, None)
    return tables


def xml_paragraphs(root):
    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    def visit(element, section):
        name = tag(element)
        if name in ("sec", "abstract", "app"):
            heading = next((child for child in element if tag(child) == "title"), None)
            if heading is not None:
                section = "".join(heading.itertext()).strip() or section
        paragraph_id = element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id")
        if name == "p" and paragraph_id:
            yield paragraph_id, "".join(element.itertext()), section
        for child in element:
            yield from visit(child, section)

    yield from visit(root, None)


def make_jats_unit(source, paragraph, file, text, section, heading=False):
    return {
        "unit_id": "{}:{}".format(source, paragraph),
        "source_id": source,
        "source_file": str(file.resolve()),
        "kind": "heading" if heading else "paragraph",
        "paragraph_id": paragraph,
        "page": None,
        "section": section,
        "text": text,
        "loc": {"type": "jats_paragraph", "value": paragraph},
    }


def extract_pdf_pages_and_tables(path):
    """Extract per-page text and tables from PDF using fitz -> pdfplumber -> pypdf -> pdftotext."""
    pages = []
    tables = []
    try:
        import fitz  # type: ignore
        with fitz.open(str(path)) as doc:
            for idx, page in enumerate(doc, 1):
                pages.append((idx, page.get_text("text") or ""))
                try:
                    finder = page.find_tables() if hasattr(page, "find_tables") else None
                    if finder and getattr(finder, "tables", None):
                        for t in finder.tables:
                            rows = t.extract()
                            if rows:
                                tables.append((idx, rows))
                except Exception:
                    pass
        if pages:
            return pages, tables
    except Exception:
        pages = []
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages, 1):
                pages.append((idx, page.extract_text() or ""))
                try:
                    for rows in (page.extract_tables() or []):
                        if rows:
                            tables.append((idx, rows))
                except Exception:
                    pass
        if pages:
            return pages, tables
    except Exception:
        pages = []
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        pages = [(idx, page.extract_text() or "") for idx, page in enumerate(reader.pages, 1)]
        if pages:
            return pages, tables
    except Exception:
        pages = []
    if shutil.which("pdftotext"):
        try:
            proc = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, timeout=60)
            if proc.returncode == 0 and proc.stdout:
                chunks = proc.stdout.split("\f")
                return [(idx, chunk) for idx, chunk in enumerate(chunks, 1) if chunk.strip()], tables
        except Exception:
            pass
    return [], []


def extract_pdf_pages(path):
    pages, _ = extract_pdf_pages_and_tables(path)
    return pages


class _HTMLTableAndTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip_depth = 0
        self.in_table = False
        self.in_caption = False
        self.in_row = False
        self.in_cell = False
        self.cur_caption = []
        self.cur_rows = []
        self.cur_row = []
        self.cur_cell = []
        self.chunks = []
        self.cur_text = []
        self.cur_heading = False

    def _flush_text(self):
        txt = " ".join("".join(self.cur_text).split())
        self.cur_text = []
        if txt:
            self.chunks.append(("heading" if self.cur_heading else "paragraph", txt, None))
        self.cur_heading = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style"):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush_text()
            self.cur_heading = True
        elif t in ("p", "div", "li", "section", "br"):
            if not self.in_table:
                self._flush_text()
        elif t == "table":
            self._flush_text()
            self.in_table = True
            self.cur_caption = []
            self.cur_rows = []
        elif self.in_table and t == "caption":
            self.in_caption = True
        elif self.in_table and t == "tr":
            self.in_row = True
            self.cur_row = []
        elif self.in_table and self.in_row and t in ("th", "td"):
            self.in_cell = True
            self.cur_cell = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style") and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if self.in_table:
            if t == "caption":
                self.in_caption = False
            elif t in ("th", "td") and self.in_cell:
                self.in_cell = False
                self.cur_row.append(" ".join("".join(self.cur_cell).split()))
            elif t == "tr" and self.in_row:
                self.in_row = False
                if self.cur_row:
                    self.cur_rows.append(self.cur_row)
            elif t == "table":
                self.in_table = False
                cap = " ".join("".join(self.cur_caption).split())
                md = _table_rows_to_markdown(self.cur_rows, caption=cap or None)
                if md:
                    self.chunks.append(("table", md, {"caption": cap, "rows": self.cur_rows}))
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "li", "section"):
            self._flush_text()

    def handle_data(self, data):
        if self.skip_depth:
            return
        if self.in_table:
            if self.in_caption:
                self.cur_caption.append(data)
            elif self.in_cell:
                self.cur_cell.append(data)
        else:
            self.cur_text.append(data)

    def close(self):
        super().close()
        self._flush_text()


def _extract_docx_units(path, source_id):
    def local(tag):
        return tag.rsplit("}", 1)[-1]

    try:
        with zipfile.ZipFile(str(path), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise ValueError("DOCX 读取失败：{}".format(exc)) from exc
    root = ET.fromstring(xml_bytes)
    body = next((el for el in root if local(el.tag) == "body"), root)
    units = []
    section = None
    idx = 0
    for child in body:
        cname = local(child.tag)
        if cname == "p":
            txt = "".join("".join(n.itertext()) for n in child.iter() if local(n.tag) == "t").strip()
            if not txt:
                continue
            style_val = ""
            for el in child.iter():
                if local(el.tag) == "pStyle":
                    for av in el.attrib.values():
                        style_val = str(av)
                        break
            is_heading = bool(re.search(r"heading|title", style_val, re.I))
            idx += 1
            if is_heading:
                section = txt
            units.append({
                "unit_id": "{}-b{}".format(source_id, idx),
                "source_id": source_id,
                "source_file": str(path.resolve()),
                "kind": "heading" if is_heading else "paragraph",
                "paragraph_id": None,
                "page": None,
                "section": section,
                "text": txt,
                "loc": {"type": "docx_block", "block": idx},
            })
        elif cname == "tbl":
            rows = []
            for tr in child:
                if local(tr.tag) != "tr":
                    continue
                row = []
                for tc in tr:
                    if local(tc.tag) != "tc":
                        continue
                    cell_txt = " ".join(
                        "".join(n.itertext()) for n in tc.iter() if local(n.tag) == "t"
                    ).strip()
                    row.append(cell_txt)
                if any(row):
                    rows.append(row)
            md = _table_rows_to_markdown(rows)
            if md:
                idx += 1
                units.append({
                    "unit_id": "{}-t{}".format(source_id, idx),
                    "source_id": source_id,
                    "source_file": str(path.resolve()),
                    "kind": "table",
                    "paragraph_id": None,
                    "page": None,
                    "section": section,
                    "text": md,
                    "loc": {"type": "docx_table", "block": idx},
                })
    return units


def _extract_csv_units(path, source_id, ext):
    raw = read_text(path)
    delim = "\t" if ext == ".tsv" else ","
    if ext == ".csv":
        try:
            delim = csv.Sniffer().sniff(raw[:4096], delimiters=",\t;|").delimiter
        except csv.Error:
            delim = ","
    rows = [r for r in csv.reader(io.StringIO(raw), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return []
    header, body = rows[0], rows[1:]
    units = []
    chunk_size = 25
    if not body:
        md = _table_rows_to_markdown([header])
        units.append({
            "unit_id": "{}-t1".format(source_id),
            "source_id": source_id,
            "source_file": str(path.resolve()),
            "kind": "table",
            "paragraph_id": None,
            "page": None,
            "section": path.name,
            "text": md,
            "loc": {"type": "table_chunk", "chunk": 1},
        })
        return units
    for ci, start in enumerate(range(0, len(body), chunk_size), 1):
        md = _table_rows_to_markdown([header] + body[start:start + chunk_size])
        units.append({
            "unit_id": "{}-t{}".format(source_id, ci),
            "source_id": source_id,
            "source_file": str(path.resolve()),
            "kind": "table",
            "paragraph_id": None,
            "page": None,
            "section": path.name,
            "text": md,
            "loc": {"type": "table_chunk", "chunk": ci, "row_start": start + 1},
        })
    return units


def _extract_jsonl_units(path, source_id):
    raw = read_text(path)
    units = []
    for ln, line in enumerate(raw.splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError as exc:
            raise ValueError("{} 第 {} 行 JSONL 解析失败：{}".format(path.name, ln, exc)) from exc
        if isinstance(obj, dict):
            pid = first_text(obj, PARAGRAPH_IDS)
            txt = first_text(obj, TEXT_KEYS, allow_blank=True)
            sec = first_text(obj, ("section", "heading", "title", "name"))
            if pid and txt is not None:
                units.append(make_jats_unit(source_id, pid, path, txt, sec))
                continue
            parts = []
            for k, v in obj.items():
                val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                parts.append("{}: {}".format(k, val))
            text = " | ".join(parts)
            uid = "{}-l{}".format(source_id, ln)
            units.append({
                "unit_id": uid,
                "source_id": source_id,
                "source_file": str(path.resolve()),
                "kind": "paragraph",
                "paragraph_id": pid,
                "page": None,
                "section": sec,
                "text": text,
                "loc": {"type": "jsonl_line", "line": ln},
            })
        else:
            units.append({
                "unit_id": "{}-l{}".format(source_id, ln),
                "source_id": source_id,
                "source_file": str(path.resolve()),
                "kind": "paragraph",
                "paragraph_id": None,
                "page": None,
                "section": None,
                "text": json.dumps(obj, ensure_ascii=False),
                "loc": {"type": "jsonl_line", "line": ln},
            })
    return units


def extract_unstructured_units(path, source_id):
    """Extract paragraph/table units from PDF, DOCX, CSV/TSV, JSONL, Markdown, HTML, or plain text."""
    ext = path.suffix.lower()
    units = []
    if ext == ".pdf":
        pages, pdf_tables = extract_pdf_pages_and_tables(path)
        tables_by_page = defaultdict(list)
        for pno, rows in pdf_tables:
            tables_by_page[pno].append(rows)
        for page_num, page_text in pages:
            blocks = [b.strip() for b in re.split(r"\n\s*\n+", page_text) if b.strip()]
            for idx, block in enumerate(blocks, 1):
                uid = "{}-p{}-b{}".format(source_id, page_num, idx)
                units.append({
                    "unit_id": uid,
                    "source_id": source_id,
                    "source_file": str(path.resolve()),
                    "kind": "paragraph",
                    "paragraph_id": None,
                    "page": page_num,
                    "section": None,
                    "text": block,
                    "loc": {"type": "pdf_page", "page": page_num, "block": idx},
                })
            for tidx, rows in enumerate(tables_by_page.get(page_num, []), 1):
                md = _table_rows_to_markdown(rows)
                if md:
                    units.append({
                        "unit_id": "{}-p{}-t{}".format(source_id, page_num, tidx),
                        "source_id": source_id,
                        "source_file": str(path.resolve()),
                        "kind": "table",
                        "paragraph_id": None,
                        "page": page_num,
                        "section": None,
                        "text": md,
                        "loc": {"type": "pdf_table", "page": page_num, "table": tidx},
                    })
        return units

    if ext == ".docx":
        return _extract_docx_units(path, source_id)
    if ext in (".csv", ".tsv"):
        return _extract_csv_units(path, source_id, ext)
    if ext in (".jsonl", ".ndjson"):
        return _extract_jsonl_units(path, source_id)

    raw = read_text(path)
    if ext in (".html", ".htm"):
        parser = _HTMLTableAndTextParser()
        parser.feed(raw)
        parser.close()
        section = None
        for idx, (kind, chunk_text, _) in enumerate(parser.chunks, 1):
            if kind == "heading":
                section = chunk_text
            units.append({
                "unit_id": "{}-{}".format(source_id, "t" + str(idx) if kind == "table" else "b" + str(idx)),
                "source_id": source_id,
                "source_file": str(path.resolve()),
                "kind": kind,
                "paragraph_id": None,
                "page": None,
                "section": section,
                "text": chunk_text,
                "loc": {"type": "html_table" if kind == "table" else "text_block", "block": idx},
            })
        return units

    section = None
    idx = 0
    for block in re.split(r"\r?\n\s*\r?\n+", raw):
        clean = block.strip()
        if not clean:
            continue
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", clean)
        if heading_match and "\n" not in clean:
            section = heading_match.group(2).strip()
            idx += 1
            units.append({
                "unit_id": "{}-b{}".format(source_id, idx),
                "source_id": source_id,
                "source_file": str(path.resolve()),
                "kind": "heading",
                "paragraph_id": None,
                "page": None,
                "section": section,
                "text": section,
                "loc": {"type": "text_block", "block": idx},
            })
            continue
        block_lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
        is_md_table = (len(block_lines) >= 2 and block_lines[0].startswith("|")
                       and re.match(r"^\|[\s:|-]+\|?$", block_lines[1]))
        idx += 1
        units.append({
            "unit_id": "{}-{}".format(source_id, "t" + str(idx) if is_md_table else "b" + str(idx)),
            "source_id": source_id,
            "source_file": str(path.resolve()),
            "kind": "table" if is_md_table else "paragraph",
            "paragraph_id": None,
            "page": None,
            "section": section,
            "text": clean,
            "loc": {"type": "md_table" if is_md_table else "text_block", "block": idx},
        })
    return units


def remember_json(units, unit, counts, issues):
    paragraph = unit["paragraph_id"]
    earlier = units.setdefault(paragraph, unit)
    if earlier is not unit and normalize(earlier["text"]) != normalize(unit["text"]):
        counts["text_mismatches"] += 1
        issue(issues, "warn", "TEXT_MISMATCH", "同一段落在两个 JSON 记录中的文本不同",
              {"source_id": unit["source_id"], "paragraph_id": paragraph})


def collect_xml(json_units, documents, source, counts, check):
    supplements = defaultdict(list)
    seen = set(json_units)
    xml_ids = set()
    for path, paragraphs in documents:
        pending = []
        for paragraph, text, section in paragraphs:
            counts["xml_paragraphs"] += 1
            check["paragraphs"] += 1
            xml_ids.add(paragraph)
            if paragraph in json_units:
                counts["xml_matched"] += 1
                check["same_id"] += 1
                if same_text(json_units[paragraph]["text"], text):
                    check["text_equal"] += 1
                else:
                    check["text_differ"].append(paragraph)
                supplements[paragraph].extend(pending)
                pending = []
            elif paragraph not in seen:
                seen.add(paragraph)
                check["xml_only"].append(paragraph)
                unit = make_jats_unit(source, paragraph, path, text, section)
                pending.append(dict(unit, from_xml=True))
        supplements[None].extend(pending)
    if documents:
        check["json_only"] = [paragraph for paragraph in json_units if paragraph not in xml_ids]
    for paragraph, unit in json_units.items():
        yield from supplements.get(paragraph, ())
        yield unit
    yield from supplements.get(None, ())


def source_audit_entry(source, manifest_doi, declared, material, xml_check, aggregate_check, issues):
    if source["hash_ok"] is True:
        hash_status = "match"
    elif source["hash_ok"] is False:
        hash_status = "mismatch"
    else:
        hash_status = "unverified" if source.get("sha256_expected") else "not_declared"
    file_dois = {name: doi for name, doi in declared if doi}
    if not manifest_doi or not file_dois:
        identity = "not_checked"
    elif all(source_key(doi) == source_key(manifest_doi) for doi in file_dois.values()):
        identity = "consistent"
    else:
        identity = "conflict"
        issue(issues, "warn", "IDENTITY_CONFLICT", "文件内 DOI 与 manifest 不一致",
              {"source_id": source["source_id"], "manifest_doi": manifest_doi, "file_doi": file_dois})

    parts = [{
        "match": "{} 的 SHA-256 与 manifest 一致",
        "mismatch": "{} 的 SHA-256 与 manifest 登记值不符，不能确认是登记的那一版字节",
        "unverified": "无法核对 {} 的哈希（缺文件或预期值）",
        "not_declared": "manifest 未登记 {} 的哈希",
    }[hash_status].format(material or "材料文件")]
    if identity == "consistent":
        parts.append("文件内 DOI 与 manifest 一致")
    elif identity == "conflict":
        parts.append("文件内 DOI 与 manifest 不一致")
    if xml_check:
        text = "出版方 XML {}/{} 个同 ID 段落与正文文本一致".format(xml_check["text_equal"], xml_check["same_id"])
        if xml_check["text_differ"]:
            text += "，不一致：" + "、".join(xml_check["text_differ"][:8])
        if xml_check["xml_only"]:
            text += "，仅 XML 有 {} 段（已补入索引）".format(len(xml_check["xml_only"]))
        if xml_check["json_only"]:
            text += "，仅 JSON 有 {} 段".format(len(xml_check["json_only"]))
        parts.append(text)
        if hash_status == "mismatch" and xml_check["same_id"] and not xml_check["text_differ"]:
            parts.append("正文已用出版方 XML 逐段交叉核对，证据可按 paragraph_id 复核")
    if aggregate_check:
        text = "汇总索引里 {} 段归本篇".format(aggregate_check["paragraphs"])
        compared = aggregate_check["paragraphs"] - len(aggregate_check["only_in_index"])
        if compared:
            text += "，{}/{} 段与逐篇文件一致".format(aggregate_check["text_equal"], compared)
        if aggregate_check["text_differ"]:
            text += "，不一致：" + "、".join(aggregate_check["text_differ"][:8])
        if aggregate_check["only_in_index"]:
            text += "，{} 段只在汇总索引里".format(len(aggregate_check["only_in_index"]))
        parts.append(text)
    return {
        "source_id": source["source_id"],
        "doi": source.get("doi"),
        "title": source.get("title"),
        "authors": source.get("authors"),
        "license": source.get("license"),
        "files": source.get("files"),
        "evidence_file": material,
        "paragraphs": source.get("paragraphs"),
        "hash": {
            "file": material,
            "expected": source.get("sha256_expected"),
            "actual": source.get("sha256_actual"),
            "status": hash_status,
        },
        "identity": {"manifest_doi": manifest_doi, "file_doi": file_dois, "status": identity},
        "publisher_xml": xml_check,
        "aggregate_index": aggregate_check,
        "assessment": "；".join(parts),
    }


def ingest_manifest_corpus(root):
    manifest = json.loads(read_text(root / "corpus-manifest.json"))
    entries = manifest_entries(manifest)
    sources = []
    for index, entry in enumerate(entries, 1):
        source = dict.fromkeys(METADATA_KEYS)
        source["source_id"] = first_text(entry, SOURCE_IDS) or "S{}".format(index)
        fill_metadata(source, entry)
        sources.append(source)
    if len({source["source_id"] for source in sources}) != len(sources):
        raise ValueError("manifest 中的来源 ID 重复")
    manifest_dois = {source["source_id"]: source["doi"] for source in sources}

    counts = {"sources": len(sources), "units": 0, "by_source": {}, "xml_paragraphs": 0,
              "xml_matched": 0, "text_mismatches": 0}
    issues = []
    assigned, formats = associate_files(root, entries, sources)
    json_units = {source["source_id"]: {} for source in sources}
    source_files = defaultdict(list)
    xml_documents = defaultdict(list)
    declared_dois = defaultdict(list)
    unstructured_by_source = defaultdict(list)

    by_id = {source["source_id"]: source for source in sources}
    for path, identifier in assigned.items():
        source_files[identifier].append(path)
        relative = path.relative_to(root).as_posix()
        if formats.get(path) is None:
            unstructured_by_source[identifier].append(path)
            continue
        try:
            if formats[path] == "xml":
                paragraphs, doi = xml_document(path)
                xml_documents[identifier].append((path, paragraphs))
                declared_dois[identifier].append((relative, doi))
                continue
            content = json.loads(read_text(path))
        except (ET.ParseError, ValueError) as exc:
            code = "XML_PARSE_FAILED" if formats[path] == "xml" else "JSON_PARSE_FAILED"
            issue(issues, "warn", code, "材料文件无法解析，已跳过：{}".format(" ".join(str(exc).split())[:120]),
                  {"source_id": identifier, "file": relative})
            continue
        source = by_id[identifier]
        declared_dois[identifier].append((relative, own_doi(content)))
        for metadata in metadata_blocks(content):
            fill_metadata(source, metadata, ("doi", "title", "authors", "license"))
        for paragraph, text, section, heading, _ in json_paragraphs(content):
            unit = make_jats_unit(identifier, paragraph, path, text, section, heading)
            remember_json(json_units[identifier], unit, counts, issues)

    aggregate = root / "material.json"
    aggregate_audit = None
    aggregate_checks = {}
    content = None
    if aggregate.is_file():
        try:
            content = json.loads(read_text(aggregate))
        except ValueError as exc:
            issue(issues, "warn", "JSON_PARSE_FAILED", "汇总索引无法解析，已跳过：{}".format(
                " ".join(str(exc).split())[:120]), {"file": "material.json"})
            aggregate_audit = {"file": "material.json", "parse_error": True}
    if content is not None:
        aggregate_audit = {
            "file": "material.json", "root_doi": None, "root_title": None,
            "root_metadata_belongs_to": None, "paragraphs_by_source": {}, "paragraphs_without_source": 0,
        }
        if isinstance(content, dict) and any(key in content for key in ("doi", "DOI", "title", "authors", "author")):
            fill_metadata(sources[0], content, ("doi", "title", "authors"))
            issue(issues, "info", "ROOT_METADATA_FIRST_SOURCE_ONLY", "汇总材料的根级元数据只归第一篇",
                  {"source_id": sources[0]["source_id"]})
            aggregate_audit.update(
                root_doi=own_doi(content),
                root_title=first_text(content, METADATA_KEYS["title"]),
                root_metadata_belongs_to=sources[0]["source_id"],
            )
        refs = source_aliases(entries, sources)
        for paragraph, text, section, heading, (identifier, reference) in json_paragraphs(content, refs=refs, root=True):
            if identifier is None:
                aggregate_audit["paragraphs_without_source"] += 1
                issue(issues, "warn", "PARAGRAPH_SOURCE_UNKNOWN", "汇总段落缺少可确认的来源",
                      {"paragraph_id": paragraph, "source_reference": reference})
                continue
            if aggregate not in source_files[identifier]:
                source_files[identifier].append(aggregate)
            check = aggregate_checks.setdefault(identifier, {"paragraphs": 0, "text_equal": 0,
                                                             "text_differ": [], "only_in_index": []})
            check["paragraphs"] += 1
            earlier = json_units[identifier].get(paragraph)
            if earlier is None:
                check["only_in_index"].append(paragraph)
            elif same_text(earlier["text"], text):
                check["text_equal"] += 1
            else:
                check["text_differ"].append(paragraph)
            unit = make_jats_unit(identifier, paragraph, aggregate, text, section, heading)
            remember_json(json_units[identifier], unit, counts, issues)
        aggregate_audit["paragraphs_by_source"] = {k: v["paragraphs"] for k, v in aggregate_checks.items()}

    units = []
    audits = []
    modes = set()
    for source in sources:
        identifier = source["source_id"]
        files = source_files[identifier]
        named_files = [path for path in files if path != aggregate]
        material = next((path for path in named_files if formats.get(path) == "json"),
                        named_files[0] if named_files else None)
        expected = source["sha256_expected"]
        actual = sha256_file(material) if material and material.is_file() else None
        hash_ok = None
        if isinstance(expected, str) and actual:
            hash_ok = expected.strip().casefold() == actual
            if not hash_ok:
                issue(issues, "warn", "HASH_MISMATCH", "材料文件的 SHA-256 与 manifest 不符",
                      {"source_id": identifier, "file": material.relative_to(root).as_posix()})
        elif expected:
            issue(issues, "warn", "HASH_UNVERIFIED", "没有可用的材料文件或预期散列值", {"source_id": identifier})
        source.update(sha256_actual=actual, hash_ok=hash_ok)

        xml_check = {
            "files": [path.relative_to(root).as_posix() for path, _ in xml_documents[identifier]],
            "paragraphs": 0, "same_id": 0, "text_equal": 0, "text_differ": [], "xml_only": [], "json_only": [],
        }
        discovered = list(collect_xml(json_units[identifier], xml_documents[identifier], identifier, counts, xml_check))
        for xpath, _ in xml_documents[identifier]:
            try:
                for tw in xml_tables(xpath, source_id=identifier):
                    tid = tw["table_id"]
                    discovered.append({
                        "unit_id": "{}:{}".format(identifier, tid),
                        "source_id": identifier,
                        "source_file": tw["file"],
                        "kind": "table",
                        "paragraph_id": tid,
                        "page": None,
                        "section": tw.get("section"),
                        "text": tw["markdown"],
                        "loc": {"type": "jats_table", "value": tid},
                        "from_xml": True,
                    })
            except Exception:
                pass
        used_unstructured = False
        if not discovered and unstructured_by_source.get(identifier):
            for upath in unstructured_by_source[identifier]:
                try:
                    discovered.extend(extract_unstructured_units(upath, identifier))
                except Exception as exc:
                    rel_u = upath.relative_to(root).as_posix()
                    issue(issues, "warn", "PARSE_FAILED",
                          "非结构化文件 {} 解析失败：{}".format(rel_u, exc), {"source_id": identifier, "file": rel_u})
            used_unstructured = bool(discovered)
        modes.add("unit_id" if used_unstructured else "paragraph_id")

        source["files"] = [path.relative_to(root).as_posix() for path in files]
        source["paragraphs"] = len(discovered)
        counts["by_source"][identifier] = len(discovered)
        if not discovered:
            issue(issues, "warn", "SOURCE_EMPTY", "这一篇没有可用段落（文件缺失或无法解析）", {"source_id": identifier})
        if xml_check["text_differ"]:
            issue(issues, "warn", "XML_TEXT_DIFFERS", "出版方 XML 与正文 JSON 同 ID 段落文本不同",
                  {"source_id": identifier, "paragraph_ids": xml_check["text_differ"][:20]})
        for unit in discovered:
            unit["order"] = len(units)
            units.append(unit)
        entry_audit = source_audit_entry(
            source, manifest_dois[identifier], declared_dois[identifier],
            material and material.relative_to(root).as_posix(),
            xml_check if xml_check["files"] else None,
            aggregate_checks.get(identifier), issues,
        )
        if used_unstructured:
            entry_audit["unstructured_units"] = len(discovered)
            entry_audit["assessment"] += "；正文取自非结构化文件（{} 个单元，用 unit_id{}）".format(
                len(discovered), " + page" if any(u.get("page") is not None for u in discovered) else ""
            )
        audits.append(entry_audit)

    counts["units"] = len(units)
    counts["hash_mismatch"] = sum(source["hash_ok"] is False for source in sources)
    if aggregate_audit and aggregate_audit.get("root_doi") and manifest_dois[sources[0]["source_id"]]:
        aggregate_audit["root_doi_matches_first_source"] = (
            source_key(aggregate_audit["root_doi"]) == source_key(manifest_dois[sources[0]["source_id"]])
        )
    mode = "mixed" if len(modes) > 1 else (next(iter(modes)) if modes else "paragraph_id")
    locator_rule = {
        "paragraph_id": "证据位置用组织方段落 ID（paragraph_id）；材料不含 PDF 页码，page 一律为 null",
        "mixed": "有组织方段落 ID 的篇用 paragraph_id（page 为 null）；非结构化篇用 unit_id（PDF 附真实 page）",
        "unit_id": "证据用 unit_id（PDF 来源附真实页码 page，文本来源 page 为 null）",
    }[mode]
    audit = {
        "manifest": "corpus-manifest.json",
        "corpus_id": first_text(manifest, ("corpus_id", "id", "name")) if isinstance(manifest, dict) else None,
        "locator_rule": locator_rule,
        "aggregate_index": aggregate_audit,
        "sources": audits,
        "issues": sorted({item["code"] for item in issues if item["severity"] != "info"}),
    }
    return sources, units, audit, issues, mode


def ingest_plain_corpus(root):
    sources, units, audits, issues = [], [], [], []
    candidates = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or path.name in SKIP_FILES:
            continue
        fmt = file_format(path)
        if fmt or path.suffix.lower() in UNSTRUCTURED_EXT:
            candidates.append((path, fmt))

    for idx, (path, fmt) in enumerate(candidates, 1):
        sid = "S{}".format(idx)
        rel = path.relative_to(root).as_posix()
        digest = sha256_file(path)
        src_units = []
        doi = None
        title = None
        try:
            if fmt == "xml":
                paras, doi = xml_document(path)
                for pid, text, sec in paras:
                    src_units.append(make_jats_unit(sid, pid, path, text, sec))
                for tw in xml_tables(path, source_id=sid):
                    tid = tw["table_id"]
                    src_units.append({
                        "unit_id": "{}:{}".format(sid, tid),
                        "source_id": sid,
                        "source_file": tw["file"],
                        "kind": "table",
                        "paragraph_id": tid,
                        "page": None,
                        "section": tw.get("section"),
                        "text": tw["markdown"],
                        "loc": {"type": "jats_table", "value": tid},
                    })
            elif fmt == "json":
                content = json.loads(read_text(path))
                doi = own_doi(content)
                for b in metadata_blocks(content):
                    title = title or first_text(b, METADATA_KEYS["title"])
                for pid, text, sec, heading, _ in json_paragraphs(content):
                    src_units.append(make_jats_unit(sid, pid, path, text, sec, heading))
                if not src_units:
                    src_units = extract_unstructured_units(path, sid)
            else:
                src_units = extract_unstructured_units(path, sid)
        except (ET.ParseError, ValueError) as exc:
            issue(issues, "warn", "PARSE_FAILED", "文件 {} 解析失败：{}".format(rel, exc), {"source_id": sid, "file": rel})

        for u in src_units:
            u["order"] = len(units)
            units.append(u)
        pages = sorted({u.get("page") for u in src_units if u.get("page") is not None})
        sources.append({
            "source_id": sid, "doi": doi, "title": title, "authors": None, "license": None,
            "files": [rel], "paragraphs": len(src_units), "sha256_actual": digest, "hash_ok": None,
        })
        assessment = "{}：{} 个原文单元{}".format(
            rel, len(src_units), "（第 {}–{} 页）".format(pages[0], pages[-1]) if pages else ""
        )
        if not src_units:
            assessment += "；无可用文字单元"
            issue(issues, "warn", "SOURCE_EMPTY", "无可用原文单元", {"source_id": sid, "file": rel})
        audits.append({
            "source_id": sid, "file": rel, "doi": doi, "title": title, "sha256": digest,
            "paragraphs": len(src_units), "pages": len(pages) or None,
            "hash": {"status": "not_declared"}, "assessment": assessment,
        })

    audit = {
        "manifest": None,
        "locator_rule": "证据用 unit_id（或 paragraph_id）；PDF 来源写真实页码 page，非 PDF 来源 page 为 null",
        "sources": audits,
        "issues": sorted({i["code"] for i in issues}),
    }
    return sources, units, audit, issues, "unit_id"


def extract_terms(text):
    tokens = {}
    for m in re.finditer(r"\b[A-Za-z][A-Za-z0-9._/-]*\d[A-Za-z0-9._/-]*\b|\b[A-Za-z]+-[A-Za-z0-9-]+\b", text):
        tok = m.group(0).strip(".,;:()")
        if len(tok) >= 3:
            tokens.setdefault(tok.casefold(), (tok, True))
    for m in re.finditer(r"\b[A-Z]{2,8}\b", text):
        tok = m.group(0)
        tokens.setdefault(tok.casefold(), (tok, True))
    for m in re.finditer(r"\b[A-Za-z][A-Za-z0-9]{3,}\b", text):
        tok = m.group(0)
        if tok.casefold() not in STOP_TERMS:
            tokens.setdefault(tok.casefold(), (tok, False))
    return tokens


def build_corpus_map(sources, units):
    by_src = defaultdict(list)
    for u in units:
        if u.get("source_id"):
            by_src[u["source_id"]].append(u)
    source_maps = []
    term_sources = defaultdict(lambda: defaultdict(list))
    term_display = {}
    term_priority = {}

    for s in sources:
        sid = s.get("source_id")
        mine = sorted(by_src.get(sid, []), key=lambda u: u.get("order", 0))
        sections = []
        cur_sec = None
        for u in mine:
            sec_name = u.get("section") or "(未分节)"
            text = u.get("text") or ""
            order = u.get("order")
            pid = u.get("paragraph_id") or u.get("unit_id")
            if cur_sec is None or cur_sec["section"] != sec_name:
                cur_sec = {"section": sec_name, "count": 0, "chars": 0,
                           "first_id": pid, "last_id": pid, "order_range": [order, order]}
                sections.append(cur_sec)
            cur_sec["count"] += 1
            cur_sec["chars"] += len(text)
            cur_sec["last_id"] = pid
            if isinstance(order, int):
                if cur_sec["order_range"][0] is None or order < cur_sec["order_range"][0]:
                    cur_sec["order_range"][0] = order
                if cur_sec["order_range"][1] is None or order > cur_sec["order_range"][1]:
                    cur_sec["order_range"][1] = order
            for key, (disp, is_high) in extract_terms(text).items():
                term_display.setdefault(key, disp)
                term_priority[key] = term_priority.get(key, False) or is_high
                if pid and pid not in term_sources[key][sid]:
                    term_sources[key][sid].append(pid)

        orders = [u.get("order") for u in mine if isinstance(u.get("order"), int)]
        source_maps.append({
            "source_id": sid, "doi": s.get("doi"), "title": s.get("title"),
            "paragraphs": len(mine), "total_chars": sum(len(u.get("text") or "") for u in mine),
            "order_range": [min(orders), max(orders)] if orders else None, "sections": sections,
        })

    shared_terms = []
    if len(sources) >= 2:
        for key, per_src in term_sources.items():
            if len(per_src) >= 2:
                shared_terms.append({
                    "term": term_display[key],
                    "high_signal": bool(term_priority.get(key)),
                    "source_count": len(per_src),
                    "total_paragraphs": sum(len(v) for v in per_src.values()),
                    "by_source": {k: v[:3] for k, v in per_src.items()},
                })
        shared_terms.sort(key=lambda x: (-x["source_count"], -int(x["high_signal"]), -x["total_paragraphs"], x["term"]))
        shared_terms = shared_terms[:15]
    return {"sources": source_maps, "shared_terms": shared_terms}


def show_units(args):
    units_path = args.units or (args.work / "units.jsonl")
    if not units_path.is_file():
        print("读不到 {}".format(units_path), file=sys.stderr)
        return 1
    units = []
    with open(str(units_path), encoding="utf-8") as f:
        for line in f:
            if line.strip():
                units.append(json.loads(line))
    units.sort(key=lambda u: u.get("order", 0))
    keep_ids = set(args.ids.split(",")) if args.ids else None
    lo = hi = None
    if args.pages:
        m = re.match(r"(\d+)\s*-\s*(\d+)", args.pages)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
    rx = re.compile(args.grep, re.I) if args.grep else None
    out, used = [], 0
    for u in units:
        if keep_ids is not None and u.get("unit_id") not in keep_ids:
            continue
        if args.section and args.section.casefold() not in (u.get("section") or "").casefold():
            continue
        if args.page is not None and u.get("page") != args.page:
            continue
        if lo is not None and (u.get("page") is None or not lo <= u["page"] <= hi):
            continue
        if args.source and str(u.get("source_id")) != args.source:
            continue
        o = u.get("order", 0)
        if args.from_order is not None and o < args.from_order:
            continue
        if args.to_order is not None and o > args.to_order:
            continue
        if rx and not rx.search(u.get("text") or ""):
            continue
        pid = u.get("paragraph_id") or "-"
        page = u.get("page") if u.get("page") is not None else "-"
        line = "{} | p.{} | {} | {} | {}".format(u.get("unit_id"), page, u.get("kind"), pid, u.get("section") or "-")
        if not args.no_text:
            line += " | " + (u.get("text") or "")
        if used + len(line) > args.max_chars and out:
            print("\n".join(out))
            print("……已截断；继续请用 --from-order {}".format(o))
            return 0
        out.append(line)
        used += len(line)
    print("\n".join(out) if out else "（没有匹配的单元）")
    return 0


def build_contract_summary(contract, cid):
    fields = contract.get("fields") or []
    req_top = [f["name"] for f in fields if f.get("depth", 1) <= 1 and f.get("required", True)]
    opt_top = [f["name"] for f in fields if f.get("depth", 1) <= 1 and not f.get("required", True)]
    return {
        "case_id": cid,
        "found": bool(contract.get("found")),
        "where": contract.get("where"),
        "allows_extra": contract.get("allows_extra", True),
        "status_enum": contract.get("status_enum"),
        "required_top_level": req_top,
        "optional_top_level": opt_top,
        "fields": fields,
    }


def _unit_anchor(u):
    pid = u.get("paragraph_id") or "-"
    page = u.get("page") if u.get("page") is not None else "-"
    return "[{} | src={} | pid={} | page={} | kind={}]".format(
        u.get("unit_id"), u.get("source_id"), pid, page, u.get("kind") or "paragraph"
    )


def build_clean_corpus_md(sources, units):
    by_src = defaultdict(list)
    for u in units:
        by_src[u.get("source_id") or "_unknown"].append(u)
    lines = ["# 标准化语料全文索引（clean_corpus）", ""]
    for s in sources:
        sid = s.get("source_id") or "_unknown"
        lines.append("## Source: {} — {}".format(sid, s.get("title") or "(untitled)"))
        if s.get("doi"):
            lines.append("- DOI: `{}`".format(s["doi"]))
        if s.get("files"):
            lines.append("- Files: {}".format(", ".join("`{}`".format(x) for x in s["files"])))
        lines.append("")
        cur_sec = object()
        mine = sorted(by_src.get(sid, []), key=lambda x: x.get("order", 0))
        if not mine:
            lines.append("_（无可用文本单元）_\n")
            continue
        for u in mine:
            sec = u.get("section") or "(未分节)"
            if sec != cur_sec:
                cur_sec = sec
                lines.append("### {}".format(sec))
                lines.append("")
            anchor = _unit_anchor(u)
            text = (u.get("text") or "").strip()
            if u.get("kind") == "table":
                lines.append(anchor)
                lines.append("")
                lines.append(text)
                lines.append("")
            else:
                lines.append("- {} {}".format(anchor, text))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


METRIC_CONDITION_RX = re.compile(
    r"(?:"
    r"\b(?:RMSE|MAE|MSE|MAPE|R2|R\^2|F1(?:-score)?|AUROC|AUC|AUPRC|accuracy|precision|recall|BLEU|ROUGE|"
    r"p\s*[<>=≤≥]\s*0\.\d+|CI|confidence\s+interval|HR|OR|RR|IC50|EC50|cohort|baseline|outperform(?:s|ed|ing)?|"
    r"underperform(?:s|ed|ing)?|ablation|fold-\d+|throughput|latency)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?)?\s*"
    r"(?:%|nm|μm|um|mm|cm|m|°C|K|min-1|min⁻¹|s|ms|μs|Hz|kHz|MHz|GHz|mg/kg|mg/mL|μg/mL|mol/L|M|mM|μM|eV|W|kW|V|mV|mA|Pa|kPa|MPa|GPa|ppm|ppb|GB|MB)\b"
    r"|\bn\s*=\s*\d+"
    r")",
    re.I,
)
FOOTNOTE_RX = re.compile(r"^\s*(?:Table\s+\d+|Note[s]?\s*[:.]|Abbreviations?\s*[:.]|注\s*[：:])", re.I)


def build_tables_and_metrics_md(sources, units):
    lines = ["# 论文表格、实验条件与定量指标汇总（tables_and_metrics）", ""]
    table_units = [u for u in units if u.get("kind") == "table"]
    lines.append("## 一、结构化表格提取（共 {} 个表格单元）".format(len(table_units)))
    lines.append("")
    if table_units:
        for u in table_units:
            lines.append("### {} ({})".format(u.get("unit_id"), u.get("section") or "未分节"))
            lines.append("- Anchor: {}".format(_unit_anchor(u)))
            lines.append("")
            lines.append((u.get("text") or "").strip())
            lines.append("")
    else:
        lines.append("_（当前语料未检测到独立表格块；若表格被线性化在正文段落中，见下方定量指标与实验条件提取）_")
        lines.append("")

    metric_hits = []
    footnote_hits = []
    for u in sorted(units, key=lambda x: x.get("order", 0)):
        if u.get("kind") == "table":
            continue
        txt = (u.get("text") or "").strip()
        if not txt:
            continue
        if FOOTNOTE_RX.search(txt):
            footnote_hits.append((u, txt))
        if METRIC_CONDITION_RX.search(txt):
            metric_hits.append((u, txt))

    lines.append("## 二、表注 / 缩写说明（共 {} 条）".format(len(footnote_hits)))
    lines.append("")
    if footnote_hits:
        for u, txt in footnote_hits[:80]:
            lines.append("- {} {}".format(_unit_anchor(u), " ".join(txt.split())))
    else:
        lines.append("_（未检测到独立表注段落）_")
    lines.append("")

    lines.append("## 三、定量指标、样本量与实验条件句汇总（共 {} 条）".format(len(metric_hits)))
    lines.append("")
    if metric_hits:
        for u, txt in metric_hits[:200]:
            lines.append("- {} {}".format(_unit_anchor(u), " ".join(txt.split())))
    else:
        lines.append("_（未匹配到定量指标或条件数值行，请在 clean_corpus.md 中按章节精读）_")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _is_within(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def ingest(args):
    root = args.input.resolve()
    work = args.work.resolve()
    out_env = Path(env_dir("CASE_OUTPUT_DIR", "/app/output")).resolve()
    if not root.is_dir():
        print("输入目录不存在：{}".format(root), file=sys.stderr)
        return 1
    if _is_within(work, root) or _is_within(work, out_env):
        print("kg_ingest: --work ({}) 不得与 --input ({}) 或输出目录 ({}) 重叠".format(work, root, out_env), file=sys.stderr)
        return 1
    work.mkdir(parents=True, exist_ok=True)

    case_path = next((root / n for n in ("case.json",) if (root / n).is_file()), None)
    task_path = next((root / n for n in ("task.md", "TASK.md", "instructions.md") if (root / n).is_file()), None)
    case_obj = None
    case_err = None
    if case_path:
        try:
            case_obj = json.loads(read_text(case_path))
        except Exception as exc:
            case_err = str(exc)
    task_md = read_text(task_path) if task_path else None
    contract = contract_from(case_obj, task_md)
    cid = case_id_from(case_obj, task_md)

    if (root / "corpus-manifest.json").is_file():
        try:
            sources, units, audit, issues, mode = ingest_manifest_corpus(root)
        except Exception as exc:
            print("!! manifest 语料解析异常（{}），降级按普通多文件索引".format(exc), file=sys.stderr)
            sources, units, audit, issues, mode = ingest_plain_corpus(root)
    else:
        sources, units, audit, issues, mode = ingest_plain_corpus(root)

    corpus_map = build_corpus_map(sources, units)
    contract_summary = build_contract_summary(contract, cid)
    clean_md = build_clean_corpus_md(sources, units)
    tables_md = build_tables_and_metrics_md(sources, units)

    write_atomic(work / "units.jsonl", "".join(json.dumps(u, ensure_ascii=False, allow_nan=False) + "\n" for u in units))
    write_json(work / "sources.json", sources)
    write_json(work / "source_audit.json", audit)
    write_json(work / "corpus_map.json", corpus_map)
    write_json(work / "contract_summary.json", contract_summary)
    write_atomic(work / "clean_corpus.md", clean_md)
    write_atomic(work / "tables_and_metrics.md", tables_md)
    write_json(work / "ingest_meta.json", {
        "case_id": cid,
        "input_dir": str(root),
        "case_json": str(case_path) if case_path else None,
        "case_json_error": case_err,
        "task_md": str(task_path) if task_path else None,
        "contract": contract,
        "mode": mode,
        "issues": issues,
    })

    print("== 1/3 契约与任务（只读盘点，不触碰 /app/output/result.json）==")
    print("case_id: {}".format(cid or "（未在 case.json/task.md 找到）"))
    if case_err:
        print("!! case.json 解析失败：{}".format(case_err))
    if contract["found"]:
        print("output_contract（来自 {}，allows_extra={}，status_enum={}）字段 {} 个：".format(
            contract["where"], contract["allows_extra"], contract.get("status_enum"), len(contract["fields"])))
        for f in contract["fields"]:
            extra_info = ""
            if f.get("enum"):
                extra_info += " enum={}".format(f["enum"])
            if f.get("nested_properties"):
                extra_info += " nested_keys={}".format(sorted(f["nested_properties"].keys()))
            print("  - {} ({}，{}) {}{}".format(
                f["name"], f.get("type") or "any", "必填" if f.get("required", True) else "可选",
                (f.get("description") or "")[:60], extra_info))
    else:
        print("（未显式解析到 output_contract，按 task.md 输出要求自行构造 result.json）")

    print("\n== 2/3 task.md ==")
    if task_md:
        print(task_md[:args.task_chars] + ("\n……（截断，共 {} 字）".format(len(task_md)) if len(task_md) > args.task_chars else ""))
    else:
        print("（无 task.md）")

    print("\n== 3/3 语料索引、来源审计与阅读命令 ==")
    print("工作区写入：{}/{{contract_summary.json, units.jsonl, sources.json, source_audit.json, corpus_map.json, clean_corpus.md, tables_and_metrics.md, ingest_meta.json}}".format(work))
    print("定位规则：{}".format(audit["locator_rule"]))
    for entry in audit.get("sources") or []:
        print("来源 {}：{}".format(entry.get("source_id"), entry.get("assessment")))

    S_CMD = "S=/skills/weekly-skill/scripts; W={};".format(work)
    for smap in corpus_map["sources"]:
        sid = smap["source_id"]
        orng = smap["order_range"]
        span = "order {}–{}".format(orng[0], orng[1]) if orng else "无单元"
        print("- {}  doi={}  {} 段 / {} 字（{}）  {}".format(
            sid, smap.get("doi"), smap["paragraphs"], smap["total_chars"], span, (smap.get("title") or "")[:60]))
        if smap["sections"]:
            print("  章节：" + " | ".join("{}({}段,{}字)".format(x["section"][:26], x["count"], x["chars"])
                                         for x in smap["sections"][:8]))
        if orng:
            if smap["total_chars"] <= 14000:
                print("  整篇直读：{} python3 $S/kg_ingest.py --show --work $W --source {} --from-order {} --to-order {} --max-chars 16000".format(
                    S_CMD, sid, orng[0], orng[1]))
            else:
                print("  分段阅读：{} python3 $S/kg_ingest.py --show --work $W --source {} --from-order {} --to-order {} --max-chars 12000".format(
                    S_CMD, sid, orng[0], min(orng[1], orng[0] + 15)))
                print("  关键词定位：{} python3 $S/kg_ingest.py --show --work $W --source {} --grep \"<关键词>\" --max-chars 12000".format(
                    S_CMD, sid))

    if corpus_map["shared_terms"]:
        print("\n跨篇共现术语线索（仅作初筛，须核实概念对齐 vs 实例隔离）：")
        print("  " + ", ".join("{}({})".format(
            t["term"], "/".join("{}:{}".format(k, len(v)) for k, v in t["by_source"].items()))
            for t in corpus_map["shared_terms"][:10]))
    if audit.get("issues"):
        print("\n来源核验提示（材料本身问题请如实记入 uncertainty，不影响 success）：" + ", ".join(audit["issues"]))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, default=Path(env_dir("CASE_INPUT_DIR", "/input")))
    ap.add_argument("--work", type=Path, default=Path(env_dir("CASE_WORK_DIR", "/app/work")))
    ap.add_argument("--task-chars", type=int, default=8000)
    ap.add_argument("--show", action="store_true", help="按条件紧凑打印 units.jsonl 内容")
    ap.add_argument("--units", type=Path, default=None)
    ap.add_argument("--source", default=None)
    ap.add_argument("--section", default=None)
    ap.add_argument("--page", type=int, default=None)
    ap.add_argument("--pages", default=None)
    ap.add_argument("--grep", default=None)
    ap.add_argument("--from-order", type=int, default=None)
    ap.add_argument("--to-order", type=int, default=None)
    ap.add_argument("--ids", default=None)
    ap.add_argument("--max-chars", type=int, default=14000)
    ap.add_argument("--no-text", action="store_true")
    args = ap.parse_args()
    if args.show:
        return show_units(args)
    return ingest(args)


if __name__ == "__main__":
    sys.exit(main())
