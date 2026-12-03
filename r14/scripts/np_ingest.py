#!/usr/bin/env python3
"""Read-only input extractor and Nanopublication workbench builder for r14 v2.0.0.

Parses case.json (including nested output_contract variants), task.md, and
multi-format scientific documents (PDF, Markdown, TXT, JSON/JSONL, CSV/TSV,
BibTeX, XML/JATS, DOCX) into $WORK/np_index.json and $WORK/np_workbench.md.
Strictly read-only with respect to $OUTPUT/result.json.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

META_KEYS = frozenset({"format", "file", "title", "description", "examples", "$schema", "$ref"})
SCHEMA_CONTROL_KEYS = frozenset({
    "type", "properties", "required", "additionalProperties", "allOf", "anyOf", "oneOf",
    "items", "enum", "const", "default", "schema", "json_schema", "result_schema",
    "direct_fields", "output_fields", "fields", "required_fields", "outputs", "keys", "output_contract",
})
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
PDF_UNREADABLE_MIN_CHARS = 25


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text_utf8(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def clean_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", raw.strip(), flags=re.I)
    m = DOI_RE.search(s)
    return m.group(1).rstrip(".,;)]}>\"'") if m else None


def _rows_to_table(
    tid: str,
    header: list[str],
    data_rows: list[list[str]],
    source_name: str,
    page: int | None = None,
    raw_lines: list[str] | None = None,
) -> dict[str, Any]:
    """Build a uniform structured table dictionary from header + cell rows."""
    cols = [str(c or "").strip() for c in header]
    rows: list[dict[str, Any]] = []
    for idx, r in enumerate(data_rows, 1):
        vals = [str(c or "").strip() for c in r]
        while len(vals) < len(cols):
            vals.append("")
        rows.append({
            "row_index": idx,
            "row_label": vals[0] if vals else "",
            "cells": {cols[k]: vals[k] for k in range(len(cols))},
            "raw_line": raw_lines[idx] if raw_lines and idx < len(raw_lines) else " | ".join(vals),
        })
    return {
        "id": tid,
        "source": source_name,
        "page": page,
        "columns": cols,
        "rows": rows,
        "raw_lines": raw_lines or ([" | ".join(cols)] + [" | ".join(str(c or "").strip() for c in r) for r in data_rows]),
    }


def _merge_field_spec(target: dict[str, dict[str, Any]], name: str, spec: Any) -> None:
    if not name or name in META_KEYS:
        return
    entry = target.setdefault(name, {})
    if isinstance(spec, dict):
        for k in ("type", "enum", "const", "description", "items", "format"):
            if k in spec and k not in entry:
                entry[k] = spec[k]
    elif isinstance(spec, str) and "type" not in entry:
        entry["type"] = spec


def _add_field_list(items: Any, field_schemas: dict[str, dict[str, Any]], required_set: set[str], mark_req: bool) -> None:
    if isinstance(items, list):
        for item in items:
            if isinstance(item, str):
                name = item.strip()
                if name and name not in META_KEYS:
                    _merge_field_spec(field_schemas, name, {})
                    if mark_req:
                        required_set.add(name)
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("field") or item.get("key") or "").strip()
                if name and name not in META_KEYS:
                    _merge_field_spec(field_schemas, name, item)
                    if mark_req or item.get("required") is True:
                        required_set.add(name)
    elif isinstance(items, dict):
        for k, v in items.items():
            if k in META_KEYS or k in SCHEMA_CONTROL_KEYS:
                continue
            _merge_field_spec(field_schemas, k, v)
            if mark_req or (isinstance(v, dict) and v.get("required") is True):
                required_set.add(k)


def unwrap_output_contract(raw_contract: Any) -> dict[str, Any]:
    """Recursively unwrap arbitrary output_contract wrappers while filtering metadata keys."""
    field_schemas: dict[str, dict[str, Any]] = {}
    required_set: set[str] = set()
    hints: dict[str, Any] = {}
    additional_properties: bool | None = None

    def visit(node: Any) -> None:
        nonlocal additional_properties
        if node is None:
            return
        if isinstance(node, list):
            _add_field_list(node, field_schemas, required_set, mark_req=True)
            return
        if not isinstance(node, dict):
            return

        for mk in META_KEYS:
            if mk in node and mk not in hints:
                hints[mk] = node[mk]
        if isinstance(node.get("additionalProperties"), bool):
            additional_properties = node["additionalProperties"]
        if isinstance(node.get("allOf"), list):
            for sub in node["allOf"]:
                visit(sub)
        for wk in ("output_contract", "schema", "json_schema", "result_schema"):
            if isinstance(node.get(wk), (dict, list)):
                visit(node[wk])

        props = node.get("properties")
        if isinstance(props, dict):
            for k, v in props.items():
                if (k in META_KEYS and not isinstance(v, dict)) or k in {"$schema", "$ref"}:
                    continue
                field_schemas.setdefault(k, {})
                if isinstance(v, dict):
                    for sk in ("type", "enum", "const", "description", "items", "format", "properties", "required"):
                        if sk in v:
                            field_schemas[k][sk] = v[sk]

        for rk in ("required", "required_fields"):
            if isinstance(node.get(rk), list):
                for rf in node[rk]:
                    if isinstance(rf, str) and rf.strip() and rf not in META_KEYS:
                        required_set.add(rf.strip())
                        field_schemas.setdefault(rf.strip(), {})

        has_req_list = "required" in node or "required_fields" in node
        for lk in ("direct_fields", "output_fields", "fields", "outputs", "keys"):
            if lk in node:
                _add_field_list(node[lk], field_schemas, required_set, mark_req=not has_req_list)

        has_struct = any(k in node for k in (
            "properties", "allOf", "schema", "json_schema", "result_schema",
            "direct_fields", "output_fields", "fields", "outputs", "keys", "output_contract",
        ))
        if not has_struct:
            for k, v in node.items():
                if k not in META_KEYS and k not in SCHEMA_CONTROL_KEYS:
                    _merge_field_spec(field_schemas, k, v)
                    required_set.add(k)

    visit(raw_contract)
    all_fields = list(field_schemas.keys())
    required_fields = [f for f in all_fields if f in required_set]
    for f in sorted(required_set):
        if f not in field_schemas:
            field_schemas[f] = {}
            all_fields.append(f)
            required_fields.append(f)
    return {
        "required_fields": required_fields,
        "optional_fields": [f for f in all_fields if f not in required_set],
        "all_fields": all_fields,
        "field_schemas": field_schemas,
        "additional_properties": additional_properties,
        "hints": hints,
    }


def extract_text_metadata(text: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    m_doi = DOI_RE.search(text)
    if m_doi:
        meta["doi"] = clean_doi(m_doi.group(1))
    lines = text.splitlines()
    for line in lines[:45]:
        s = line.strip()
        m_kv = re.match(r"^(title|authors?|year|journal|venue|booktitle|doi)\s*:\s*(.+)$", s, re.I)
        if not m_kv:
            continue
        kl, vs = m_kv.group(1).lower(), m_kv.group(2).strip().strip("\"'")
        if not vs:
            continue
        if kl == "title" and not meta["title"]:
            meta["title"] = vs
        elif kl.startswith("author") and not meta["authors"]:
            meta["authors"] = [a.strip() for a in re.split(r"[;,]", vs) if a.strip()]
        elif kl == "year" and not meta["year"]:
            ym = YEAR_RE.search(vs)
            if ym:
                meta["year"] = int(ym.group(1))
        elif kl in ("journal", "venue", "booktitle") and not meta["venue"]:
            meta["venue"] = vs
        elif kl == "doi" and not meta["doi"]:
            meta["doi"] = clean_doi(vs)
    return meta


def parse_markdown_tables(lines: list[str], source_name: str, page: int | None = None) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    i, t_idx = 0, 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.endswith("|") and "|" in line[1:-1]:
            if i + 1 < len(lines) and re.match(r"^\|\s*[-:]+(\s*\|\s*[-:]+)+\s*\|?$", lines[i + 1].strip()):
                t_idx += 1
                header = [c.strip() for c in line.strip("|").split("|")]
                data_rows: list[list[str]] = []
                raw_lines = [lines[i], lines[i + 1]]
                j = i + 2
                while j < len(lines) and lines[j].strip().startswith("|") and "|" in lines[j].strip()[1:]:
                    raw_lines.append(lines[j])
                    data_rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                    j += 1
                tid = f"Table {t_idx}"
                if i > 0:
                    mc = re.search(r"(Table\s+\d+)", lines[i - 1], re.I)
                    if mc:
                        tid = mc.group(1)
                tables.append(_rows_to_table(tid, header, data_rows, source_name, page, raw_lines=[lines[i]] + raw_lines[2:]))
                i = j
                continue
        i += 1
    return tables


def parse_markdown_or_txt(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    text = read_text_utf8(path)
    lines = text.splitlines()
    sections: list[dict[str, Any]] = []
    paragraphs: list[dict[str, Any]] = []
    cur_sec, cur_buf, cur_start = "Document", [], 1

    def flush(end_line: int) -> None:
        nonlocal cur_buf
        joined = "\n".join(cur_buf).strip()
        if joined:
            paragraphs.append({"section": cur_sec, "page": None, "line_start": cur_start, "line_end": end_line, "text": joined})
        cur_buf = []

    for idx, line in enumerate(lines, 1):
        mh = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if mh:
            flush(idx - 1)
            cur_sec = mh.group(2).strip()
            sections.append({"level": len(mh.group(1)), "title": cur_sec, "line": idx, "page": None})
            cur_start = idx + 1
        elif not line.strip():
            flush(idx - 1)
            cur_start = idx + 1
        else:
            if not cur_buf:
                cur_start = idx
            cur_buf.append(line)
    flush(len(lines))
    return {
        "format": path.suffix.lstrip(".").lower() or "txt",
        "metadata": extract_text_metadata(text),
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": parse_markdown_tables(lines, source_name),
        "raw_text": text,
    }


def parse_csv_or_tsv(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    text = read_text_utf8(path)
    raw_lines = text.splitlines()
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    all_rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    tables = [_rows_to_table("Table 1", all_rows[0], all_rows[1:], source_name, raw_lines=raw_lines)] if all_rows else []
    return {
        "format": path.suffix.lstrip(".").lower(),
        "metadata": extract_text_metadata(text),
        "page_count": None,
        "unreadable_pages": [],
        "sections": [],
        "paragraphs": [{"section": "TableData", "page": None, "line_start": 1, "line_end": len(raw_lines), "text": text}],
        "tables": tables,
        "raw_text": text,
    }


def parse_json_or_jsonl(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    text = read_text_utf8(path)
    records: list[dict[str, Any]] = []
    try:
        if path.suffix.lower() == ".jsonl":
            records = [json.loads(ln) for ln in text.splitlines() if ln.strip() and isinstance(json.loads(ln), dict)]
        else:
            obj = json.loads(text)
            if isinstance(obj, list):
                records = [x for x in obj if isinstance(x, dict)]
            elif isinstance(obj, dict):
                records = next((v for v in obj.values() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)), [])
    except Exception:
        records = []
    tables = []
    if records:
        cols = list(dict.fromkeys(k for r in records for k in r.keys()))
        rows = [[str(r.get(c, "")) for c in cols] for r in records]
        tables.append(_rows_to_table("Table 1", cols, rows, source_name, raw_lines=text.splitlines()))
    return {
        "format": path.suffix.lstrip(".").lower(),
        "metadata": extract_text_metadata(text),
        "page_count": None,
        "unreadable_pages": [],
        "sections": [],
        "paragraphs": [{"section": "JSONData", "page": None, "line_start": 1, "line_end": len(text.splitlines()), "text": text}],
        "tables": tables,
        "raw_text": text,
    }


def parse_bibtex(path: pathlib.Path) -> dict[str, Any]:
    text = read_text_utf8(path)
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    entries = [f"{m.group(1)}:{m.group(2)}" for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text)]
    for field in ("title", "author", "year", "journal", "booktitle", "doi"):
        m = re.search(rf"\b{field}\s*=\s*(?:\{{([^{{}}]+)\}}|\"([^\"]+)\"|(\d{{4}}))", text, re.I)
        val = (m.group(1) or m.group(2) or m.group(3) or "").strip() if m else ""
        if not val:
            continue
        if field == "title" and not meta["title"]:
            meta["title"] = re.sub(r"\s+", " ", val)
        elif field == "author" and not meta["authors"]:
            meta["authors"] = [a.strip() for a in re.split(r"\s+and\s+", val, flags=re.I) if a.strip()]
        elif field == "year" and not meta["year"]:
            ym = YEAR_RE.search(val)
            if ym:
                meta["year"] = int(ym.group(1))
        elif field in ("journal", "booktitle") and not meta["venue"]:
            meta["venue"] = val
        elif field == "doi" and not meta["doi"]:
            meta["doi"] = clean_doi(val)
    return {
        "format": "bib",
        "metadata": meta,
        "page_count": None,
        "unreadable_pages": [],
        "sections": [{"level": 1, "title": e, "line": 1, "page": None} for e in entries],
        "paragraphs": [{"section": "BibTeX", "page": None, "line_start": 1, "line_end": len(text.splitlines()), "text": text}],
        "tables": [],
        "raw_text": text,
    }


def _xml_text(elem: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip() if elem is not None else ""


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1]


def parse_xml_or_jats(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    text = read_text_utf8(path)
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    sections: list[dict[str, Any]] = []
    paragraphs: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return parse_markdown_or_txt(path, source_name)

    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "article-title" and not meta["title"]:
            meta["title"] = _xml_text(el) or None
        elif lt == "journal-title" and not meta["venue"]:
            meta["venue"] = _xml_text(el) or None
        elif lt == "article-id" and el.attrib.get("pub-id-type") == "doi" and not meta["doi"]:
            meta["doi"] = clean_doi(_xml_text(el))
        elif lt == "pub-date" and not meta["year"]:
            for child in el:
                if _local_tag(child.tag) == "year":
                    ym = YEAR_RE.search(_xml_text(child))
                    if ym:
                        meta["year"] = int(ym.group(1))
                        break
        elif lt == "contrib" and el.attrib.get("contrib-type", "author") == "author":
            sn = next((_xml_text(c) for c in el.iter() if _local_tag(c.tag) == "surname"), "")
            gn = next((_xml_text(c) for c in el.iter() if _local_tag(c.tag) == "given-names"), "")
            full = f"{gn} {sn}".strip()
            if full:
                meta["authors"].append(full)

    for sec in root.iter():
        if _local_tag(sec.tag) == "sec":
            st = next((_xml_text(c) for c in sec if _local_tag(c.tag) == "title"), "Section") or "Section"
            sections.append({"level": 1, "title": st, "line": None, "page": None})
            for child in sec:
                if _local_tag(child.tag) == "p" and _xml_text(child):
                    paragraphs.append({"section": st, "page": None, "line_start": None, "line_end": None, "text": _xml_text(child)})
    if not paragraphs:
        paragraphs = [
            {"section": "Body", "page": None, "line_start": None, "line_end": None, "text": _xml_text(el)}
            for el in root.iter() if _local_tag(el.tag) == "p" and _xml_text(el)
        ]

    has_tw = any(_local_tag(p.tag) == "table-wrap" for p in root.iter())
    t_idx = 0
    for tw in root.iter():
        lt = _local_tag(tw.tag)
        if lt == "table-wrap" or (lt == "table" and not has_tw):
            t_idx += 1
            lbl = next((_xml_text(c) for c in tw if _local_tag(c.tag) == "label"), "")
            tid = lbl or tw.attrib.get("id") or f"Table {t_idx}"
            tr_rows = [
                [_xml_text(c) for c in tr if _local_tag(c.tag) in ("th", "td")]
                for tr in tw.iter() if _local_tag(tr.tag) == "tr"
            ]
            tr_rows = [r for r in tr_rows if r]
            if tr_rows:
                tables.append(_rows_to_table(tid, tr_rows[0], tr_rows[1:], source_name))

    return {
        "format": path.suffix.lstrip(".").lower(),
        "metadata": meta,
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": tables,
        "raw_text": "\n".join(p["text"] for p in paragraphs) or _xml_text(root),
    }


def parse_docx(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    sections, paragraphs, tables, raw_parts = [], [], [], []
    with zipfile.ZipFile(path, "r") as zf:
        if "docProps/core.xml" in zf.namelist():
            try:
                core = ET.fromstring(zf.read("docProps/core.xml"))
                for el in core.iter():
                    lt, val = _local_tag(el.tag), _xml_text(el)
                    if lt == "title" and val and not meta["title"]:
                        meta["title"] = val
                    elif lt == "creator" and val and not meta["authors"]:
                        meta["authors"] = [a.strip() for a in re.split(r"[;,]", val) if a.strip()]
                    elif lt == "created" and val and not meta["year"]:
                        ym = YEAR_RE.search(val)
                        if ym:
                            meta["year"] = int(ym.group(1))
            except Exception:
                pass

        doc_xml = ET.fromstring(zf.read("word/document.xml"))
        body = next((c for c in doc_xml if _local_tag(c.tag) == "body"), doc_xml)
        cur_sec, t_idx = "Document", 0
        for child in body:
            lt = _local_tag(child.tag)
            if lt == "p":
                txt = _xml_text(child)
                if not txt:
                    continue
                raw_parts.append(txt)
                style = next((next(iter(ps.attrib.values()), "") for ppr in child if _local_tag(ppr.tag) == "pPr" for ps in ppr if _local_tag(ps.tag) == "pStyle"), "")
                if re.search(r"heading\s*\d|title", style, re.I):
                    cur_sec = txt
                    sections.append({"level": 1, "title": cur_sec, "line": len(raw_parts), "page": None})
                else:
                    paragraphs.append({"section": cur_sec, "page": None, "line_start": len(raw_parts), "line_end": len(raw_parts), "text": txt})
            elif lt == "tbl":
                t_idx += 1
                tr_rows = [[_xml_text(tc) for tc in tr if _local_tag(tc.tag) == "tc"] for tr in child if _local_tag(tr.tag) == "tr"]
                tr_rows = [r for r in tr_rows if r]
                if tr_rows:
                    tables.append(_rows_to_table(f"Table {t_idx}", tr_rows[0], tr_rows[1:], source_name))
                    raw_parts.extend(" | ".join(r) for r in tr_rows)

    raw_text = "\n".join(raw_parts)
    tm = extract_text_metadata(raw_text)
    for k in ("title", "year", "venue", "doi"):
        meta[k] = meta[k] or tm[k]
    meta["authors"] = meta["authors"] or tm["authors"]
    return {"format": "docx", "metadata": meta, "page_count": None, "unreadable_pages": [], "sections": sections, "paragraphs": paragraphs, "tables": tables, "raw_text": raw_text}


def _extract_pdf_pages(path: pathlib.Path, source_name: str, warnings: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}

    try:
        import fitz  # type: ignore
        doc = fitz.open(str(path))
        pm = doc.metadata or {}
        meta["title"] = str(pm["title"]).strip() or None if pm.get("title") else None
        if pm.get("author"):
            meta["authors"] = [a.strip() for a in re.split(r"[;,]", str(pm["author"])) if a.strip()]
        t_counter = 0
        for idx, page in enumerate(doc, 1):
            pages.append({"page": idx, "text": page.get_text("text") or ""})
            if hasattr(page, "find_tables"):
                try:
                    for tab in getattr(page.find_tables(), "tables", []):
                        ext = tab.extract()
                        if ext and len(ext) >= 2:
                            t_counter += 1
                            tables.append(_rows_to_table(f"Table {t_counter}", ext[0], ext[1:], source_name, page=idx))
                except Exception:
                    pass
        doc.close()
        return pages, tables, meta
    except Exception:
        pass

    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(path)) as pdf:
            t_counter = 0
            for idx, page in enumerate(pdf.pages, 1):
                pages.append({"page": idx, "text": page.extract_text() or ""})
                for ext in page.extract_tables() or []:
                    if ext and len(ext) >= 2:
                        t_counter += 1
                        tables.append(_rows_to_table(f"Table {t_counter}", ext[0], ext[1:], source_name, page=idx))
        return pages, tables, meta
    except Exception:
        pass

    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run([pdftotext_bin, "-layout", str(path), "-"], capture_output=True, text=True, check=True)
            chunks = proc.stdout.split("\f")
            if chunks and not chunks[-1].strip():
                chunks = chunks[:-1]
            pages = [{"page": idx, "text": chunk} for idx, chunk in enumerate(chunks, 1)]
        except Exception as exc:
            warnings.append(f"pdftotext failed on {source_name}: {exc}")
    else:
        warnings.append(f"No PDF extractor available for {source_name}")
    return pages, tables, meta


def parse_pdf(path: pathlib.Path, source_name: str, warnings: list[str]) -> dict[str, Any]:
    pages, tables, meta = _extract_pdf_pages(path, source_name, warnings)
    unreadable_pages, paragraphs, sections, raw_parts = [], [], [], []
    for p in pages:
        pno, txt = p["page"], p["text"]
        raw_parts.append(txt)
        if len(txt.strip()) < PDF_UNREADABLE_MIN_CHARS:
            unreadable_pages.append(pno)
            continue
        tables.extend(parse_markdown_tables(txt.splitlines(), source_name, page=pno))
        for block in re.split(r"\n\s*\n", txt):
            cleaned = block.strip()
            if not cleaned:
                continue
            fl = cleaned.splitlines()[0].strip()
            if len(fl) < 90 and re.match(r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z]|Abstract|Introduction|Methods|Results|Discussion|Conclusion)", fl):
                sections.append({"level": 1, "title": fl, "line": None, "page": pno})
            paragraphs.append({"section": sections[-1]["title"] if sections else f"Page {pno}", "page": pno, "line_start": None, "line_end": None, "text": cleaned})

    raw_text = "\n\n".join(raw_parts)
    tm = extract_text_metadata(raw_text)
    for k in ("title", "year", "venue", "doi"):
        meta[k] = meta[k] or tm[k]
    meta["authors"] = meta["authors"] or tm["authors"]
    return {"format": "pdf", "metadata": meta, "page_count": len(pages), "unreadable_pages": unreadable_pages, "sections": sections, "paragraphs": paragraphs, "tables": tables, "pages": pages, "raw_text": raw_text}


def ingest_document(path: pathlib.Path, warnings: list[str]) -> dict[str, Any]:
    ext = path.suffix.lower()
    src = path.name
    file_hash = sha256_file(path)
    if ext == ".pdf":
        parsed = parse_pdf(path, src, warnings)
    elif ext in (".csv", ".tsv"):
        parsed = parse_csv_or_tsv(path, src)
    elif ext in (".json", ".jsonl"):
        parsed = parse_json_or_jsonl(path, src)
    elif ext == ".bib":
        parsed = parse_bibtex(path)
    elif ext in (".xml", ".nxml", ".jats"):
        parsed = parse_xml_or_jats(path, src)
    elif ext == ".docx":
        parsed = parse_docx(path, src)
    else:
        parsed = parse_markdown_or_txt(path, src)
    parsed.update({"doc_id": path.stem, "filename": src, "path": str(path), "sha256": file_hash, "local_urn": f"urn:local:doc:{file_hash}"})
    return parsed


def build_workbench_md(index: dict[str, Any]) -> str:
    lines = [
        f"# Nanopublication Workbench (`case_id`: `{index['case_id']}`)",
        "",
        "## 1. Runtime `output_contract`",
        f"- **Required fields**: `{index['output_contract']['required_fields']}`",
        f"- **Optional fields**: `{index['output_contract']['optional_fields']}`",
        f"- **Contract hints**: `{json.dumps(index['output_contract']['hints'], ensure_ascii=False)}`",
        "",
        "## 2. Task Prompt (`task.md`)",
        index["task_text"].strip() or "_(no task.md provided)_",
        "",
        "## 3. Input Documents & Metadata",
    ]
    for d in index["documents"]:
        m = d["metadata"]
        lines.append(f"- **{d['filename']}** (`{d['format']}`, sha256=`{d['sha256'][:12]}...`, URN=`{d['local_urn']}`)")
        lines.append(f"  - metadata: title={m['title']!r}, authors={m['authors']}, year={m['year']}, venue={m['venue']!r}, doi={m['doi']!r}")
        if d.get("page_count") is not None:
            lines.append(f"  - pages={d['page_count']}, unreadable_pages={d['unreadable_pages']}")
        lines.append(f"  - sections={len(d['sections'])}, paragraphs={len(d['paragraphs'])}, tables={len(d['tables'])}")
    if index["all_tables"]:
        lines.extend(["", "## 4. Structured Tables Preview"])
        for t in index["all_tables"][:12]:
            lines.append(f"- **{t['source']} :: {t['id']}** (page={t['page']}), columns={t['columns']}, rows={len(t['rows'])}")
            for r in t["rows"][:5]:
                lines.append(f"  - row `{r['row_label']}`: {json.dumps(r['cells'], ensure_ascii=False)}")
    if index["warnings"]:
        lines.extend(["", "## 5. Ingest Warnings"] + [f"- {w}" for w in index["warnings"]])
    return "\n".join(lines) + "\n"


def run_ingest(input_dir: pathlib.Path, work_dir: pathlib.Path, output_dir: pathlib.Path) -> dict[str, Any]:
    """Run read-only ingestion from input_dir into work_dir (never touching output_dir)."""
    _ = output_dir
    work_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    case_path = input_dir / "case.json"
    case_data: dict[str, Any] = {}
    if case_path.is_file():
        try:
            loaded = json.loads(read_text_utf8(case_path))
            if isinstance(loaded, dict):
                case_data = loaded
            else:
                warnings.append("case.json root is not a JSON object")
        except Exception as exc:
            warnings.append(f"Failed to parse case.json: {exc}")
    else:
        warnings.append("case.json not found in input directory")

    case_id = str(case_data.get("case_id") or "unknown_case")
    contract = unwrap_output_contract(case_data.get("output_contract") if "output_contract" in case_data else case_data)
    task_path = input_dir / "task.md"
    task_text = read_text_utf8(task_path) if task_path.is_file() else ""

    docs, all_tables = [], []
    if input_dir.is_dir():
        for p in sorted(input_dir.rglob("*")):
            if not p.is_file() or p.name.startswith("."):
                continue
            if p.resolve() in {case_path.resolve(), task_path.resolve()}:
                continue
            doc = ingest_document(p, warnings)
            docs.append(doc)
            all_tables.extend(doc.get("tables", []))

    index = {
        "ingest_version": "2.0.0",
        "case_id": case_id,
        "task_text": task_text,
        "output_contract": contract,
        "documents": docs,
        "all_tables": all_tables,
        "warnings": warnings,
    }
    (work_dir / "np_index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "np_workbench.md").write_text(build_workbench_md(index), encoding="utf-8")
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only input extractor for r14 Nanopublication skill.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    args = ap.parse_args(argv)
    index = run_ingest(pathlib.Path(args.input), pathlib.Path(args.work), pathlib.Path(args.output))
    print(f"np_ingest OK | case_id={index['case_id']} | docs={len(index['documents'])} | tables={len(index['all_tables'])} | required_fields={index['output_contract']['required_fields']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
