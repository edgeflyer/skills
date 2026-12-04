#!/usr/bin/env python3
"""Read-only input extractor and 4-file Nanopublication workspace builder for r14 v2.1.0.

Parses case.json (including nested output_contract/allOf variants), task.md, and
multi-format scientific documents (PDF, Markdown, TXT, HTML, JSON/JSONL,
CSV/TSV, BibTeX, XML/JATS, DOCX) into 4 dedicated files under $WORK:
  1. $WORK/contract_summary.json
  2. $WORK/np_index.json
  3. $WORK/clean_paper.md
  4. $WORK/tables_and_metadata.md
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
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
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
    return path.read_text(encoding="utf-8-sig", errors="replace")


def clean_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", raw.strip(), flags=re.I)
    m = DOI_RE.search(s)
    return m.group(1).rstrip(".,;)]}>\"'") if m else None


def _safe_write_work(work_dir: pathlib.Path, filename: str, content: str, output_dir: pathlib.Path) -> None:
    """Atomically write a file inside work_dir while refusing symlinks or aliasing output_dir/result.json."""
    target = work_dir / filename
    if target.is_symlink():
        raise RuntimeError(f"Refusing to overwrite symlink in work_dir: {target}")
    res_path = output_dir / "result.json"
    if res_path.exists() and target.exists():
        rs, ts = res_path.stat(), target.stat()
        if (rs.st_dev, rs.st_ino) == (ts.st_dev, ts.st_ino):
            raise RuntimeError(f"Refusing to write {target}: hardlinked to {res_path}")
    if target.resolve() == res_path.resolve():
        raise RuntimeError(f"Refusing to write {target}: resolves to {res_path}")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{filename}.", dir=str(work_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _rows_to_table(
    tid: str,
    header: list[str],
    data_rows: list[list[str]],
    source_name: str,
    page: int | None = None,
    raw_lines: list[str] | None = None,
    caption: str | None = None,
    footnote: str | None = None,
) -> dict[str, Any]:
    """Build a uniform structured table dictionary preserving duplicate headers and wide rows."""
    raw_cols = [str(c or "").strip() for c in header]
    max_width = max([len(raw_cols)] + [len(r) for r in data_rows]) if (raw_cols or data_rows) else 0
    while len(raw_cols) < max_width:
        raw_cols.append(f"col_{len(raw_cols) + 1}")

    seen_cols: dict[str, int] = {}
    cols: list[str] = []
    for c in raw_cols:
        base = c or "col"
        cnt = seen_cols.get(base, 0) + 1
        seen_cols[base] = cnt
        cols.append(base if cnt == 1 else f"{base}__{cnt}")

    rows: list[dict[str, Any]] = []
    for idx, r in enumerate(data_rows, 1):
        vals = [str(c or "").strip() for c in r]
        while len(vals) < len(cols):
            vals.append("")
        rows.append({
            "row_index": idx,
            "row_label": vals[0] if vals else "",
            "cells": {cols[k]: vals[k] for k in range(len(cols))},
            "ordered_cells": vals,
            "raw_line": raw_lines[idx] if raw_lines and idx < len(raw_lines) else " | ".join(vals),
        })
    return {
        "id": tid,
        "source": source_name,
        "page": page,
        "caption": caption.strip() if caption else None,
        "footnote": footnote.strip() if footnote else None,
        "columns": cols,
        "rows": rows,
        "raw_lines": raw_lines or ([" | ".join(cols)] + [" | ".join(str(c or "").strip() for c in r) for r in data_rows]),
    }


def _merge_field_spec(target: dict[str, dict[str, Any]], name: str, spec: Any) -> None:
    if not name or name in META_KEYS:
        return
    entry = target.setdefault(name, {})
    if isinstance(spec, dict):
        for k in ("type", "enum", "const", "description", "items", "format", "properties"):
            if k not in spec:
                continue
            if k == "enum" and isinstance(entry.get("enum"), list) and isinstance(spec["enum"], list):
                entry["enum"] = [x for x in entry["enum"] if x in spec["enum"]]
            elif k == "properties" and isinstance(entry.get("properties"), dict) and isinstance(spec["properties"], dict):
                merged_props = dict(entry["properties"])
                merged_props.update(spec["properties"])
                entry["properties"] = merged_props
            elif k not in entry:
                entry[k] = spec[k]
        if isinstance(spec.get("required"), list):
            prev_req = entry.get("required") if isinstance(entry.get("required"), list) else []
            entry["required"] = list(dict.fromkeys([*prev_req, *[x for x in spec["required"] if isinstance(x, str)]]))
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
    """Recursively unwrap arbitrary output_contract wrappers while intersecting allOf constraints."""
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
            additional_properties = False if additional_properties is False else node["additionalProperties"]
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
                if k not in field_schemas:
                    field_schemas[k] = {}
                if isinstance(v, dict):
                    # Preserve explicit property even if key overlaps META_KEYS when defined as schema object
                    entry = field_schemas[k]
                    for sk in ("type", "enum", "const", "description", "items", "format", "properties"):
                        if sk not in v:
                            continue
                        if sk == "enum" and isinstance(entry.get("enum"), list) and isinstance(v["enum"], list):
                            entry["enum"] = [x for x in entry["enum"] if x in v["enum"]]
                        elif sk == "properties" and isinstance(entry.get("properties"), dict) and isinstance(v["properties"], dict):
                            mp = dict(entry["properties"])
                            mp.update(v["properties"])
                            entry["properties"] = mp
                        elif sk not in entry:
                            entry[sk] = v[sk]
                    if isinstance(v.get("required"), list):
                        pr = entry.get("required") if isinstance(entry.get("required"), list) else []
                        entry["required"] = list(dict.fromkeys([*pr, *[x for x in v["required"] if isinstance(x, str)]]))

        for rk in ("required", "required_fields"):
            if isinstance(node.get(rk), list):
                for rf in node[rk]:
                    if isinstance(rf, str) and rf.strip() and (rf not in META_KEYS or rf in field_schemas):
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

    status_spec = field_schemas.get("status") if isinstance(field_schemas.get("status"), dict) else {}
    status_enum = status_spec.get("enum") if isinstance(status_spec.get("enum"), list) else None
    status_const = status_spec.get("const")
    status_locked_to_success = (status_enum == ["success"]) or (status_const == "success")

    return {
        "required_fields": required_fields,
        "optional_fields": [f for f in all_fields if f not in required_set],
        "all_fields": all_fields,
        "field_schemas": field_schemas,
        "additional_properties": additional_properties,
        "status_enum": status_enum,
        "status_locked_to_success": status_locked_to_success,
        "hints": hints,
    }


def extract_text_metadata(text: str) -> dict[str, Any]:
    """Extract metadata from header lines without misattributing reference-list DOIs."""
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    lines = text.splitlines()
    header_slice = "\n".join(lines[:45])
    for line in lines[:45]:
        m_kv = re.match(r"^(title|authors?|year|journal|venue|booktitle|doi)\s*:\s*(.+)$", line.strip(), re.I)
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
    if not meta["doi"]:
        m_doi = DOI_RE.search(header_slice)
        if m_doi:
            meta["doi"] = clean_doi(m_doi.group(1))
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
                tid, caption = f"Table {t_idx}", None
                if i > 0 and lines[i - 1].strip():
                    prev = lines[i - 1].strip()
                    mc = re.search(r"(Table\s+\d+)", prev, re.I)
                    if mc:
                        tid, caption = mc.group(1), prev
                footnote = None
                if j < len(lines) and re.match(r"^(?:Note|Notes|Footnote|注|<LOD|Abbreviations)\s*[:：]", lines[j].strip(), re.I):
                    footnote = lines[j].strip()
                tables.append(_rows_to_table(tid, header, data_rows, source_name, page, raw_lines=[lines[i]] + raw_lines[2:], caption=caption, footnote=footnote))
                i = j
                continue
        i += 1
    return tables


def parse_markdown_or_txt(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    text = read_text_utf8(path)
    lines = text.splitlines()
    sections, paragraphs = [], []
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


class _SciHTMLParser(HTMLParser):
    """Stdlib HTML parser with nested table stack and implicit closing tag handling."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.meta_tags: list[tuple[str, str]] = []
        self.title_buf: list[str] = []
        self.in_title = False
        self.headings: list[tuple[int, str]] = []
        self.cur_heading_lvl: int | None = None
        self.heading_buf: list[str] = []
        self.paragraphs: list[tuple[str, str]] = []
        self.cur_sec = "Document"
        self.in_para = False
        self.para_buf: list[str] = []
        self.tables: list[dict[str, Any]] = []
        self.table_stack: list[dict[str, Any]] = []
        self.all_text: list[str] = []

    def _close_cell(self, tbl: dict[str, Any]) -> None:
        if tbl["in_cell"] and tbl["cur_row"] is not None:
            tbl["cur_row"].append(re.sub(r"\s+", " ", "".join(tbl["cell_buf"])).strip())
            tbl["in_cell"] = False
            tbl["cell_buf"] = []

    def _close_row(self, tbl: dict[str, Any]) -> None:
        self._close_cell(tbl)
        if tbl["cur_row"] is not None:
            if any(tbl["cur_row"]):
                if tbl["in_tfoot"]:
                    extra = " | ".join(tbl["cur_row"])
                    tbl["footnote"] = (tbl["footnote"] + " " + extra).strip()
                else:
                    tbl["rows"].append(tbl["cur_row"])
                    self.all_text.append(" | ".join(tbl["cur_row"]))
            tbl["cur_row"] = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg"):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if t == "meta":
            name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            content = attr_map.get("content") or ""
            if name and content:
                self.meta_tags.append((name, content.strip()))
        elif t == "title":
            self.in_title = True
            self.title_buf = []
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.cur_heading_lvl = int(t[1])
            self.heading_buf = []
        elif t in ("p", "li", "blockquote") and not self.table_stack:
            self.in_para = True
            self.para_buf = []
        elif t == "table":
            self.table_stack.append({
                "id": attr_map.get("id") or f"Table {len(self.tables) + len(self.table_stack) + 1}",
                "caption": "", "footnote": "", "rows": [],
                "in_caption": False, "caption_buf": [],
                "in_tfoot": False, "tfoot_buf": [],
                "cur_row": None, "in_cell": False, "cell_buf": [],
            })
        elif self.table_stack:
            tbl = self.table_stack[-1]
            if t == "caption":
                tbl["in_caption"] = True
                tbl["caption_buf"] = []
            elif t == "tfoot":
                self._close_row(tbl)
                tbl["in_tfoot"] = True
                tbl["tfoot_buf"] = []
            elif t == "tr":
                self._close_row(tbl)
                tbl["cur_row"] = []
            elif t in ("th", "td"):
                if tbl["cur_row"] is None:
                    tbl["cur_row"] = []
                self._close_cell(tbl)
                tbl["in_cell"] = True
                tbl["cell_buf"] = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg") and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if t == "title" and self.in_title:
            self.in_title = False
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6") and self.cur_heading_lvl is not None:
            ht = re.sub(r"\s+", " ", "".join(self.heading_buf)).strip()
            if ht:
                self.cur_sec = ht
                self.headings.append((self.cur_heading_lvl, ht))
                self.all_text.append(ht)
            self.cur_heading_lvl = None
        elif t in ("p", "li", "blockquote") and self.in_para and not self.table_stack:
            pt = re.sub(r"\s+", " ", "".join(self.para_buf)).strip()
            if pt:
                self.paragraphs.append((self.cur_sec, pt))
                self.all_text.append(pt)
            self.in_para = False
        elif self.table_stack:
            tbl = self.table_stack[-1]
            if t == "caption" and tbl["in_caption"]:
                tbl["caption"] = re.sub(r"\s+", " ", "".join(tbl["caption_buf"])).strip()
                tbl["in_caption"] = False
            elif t == "tfoot" and tbl["in_tfoot"]:
                self._close_row(tbl)
                extra = re.sub(r"\s+", " ", "".join(tbl["tfoot_buf"])).strip()
                if extra:
                    tbl["footnote"] = (tbl["footnote"] + " " + extra).strip()
                tbl["in_tfoot"] = False
            elif t in ("th", "td"):
                self._close_cell(tbl)
            elif t == "tr":
                self._close_row(tbl)
            elif t == "table":
                self._close_row(tbl)
                finished = self.table_stack.pop()
                self.tables.append(finished)

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        if self.in_title:
            self.title_buf.append(data)
        if self.cur_heading_lvl is not None:
            self.heading_buf.append(data)
        elif self.table_stack:
            tbl = self.table_stack[-1]
            if tbl["in_caption"]:
                tbl["caption_buf"].append(data)
            elif tbl["in_cell"]:
                tbl["cell_buf"].append(data)
            elif tbl["in_tfoot"]:
                tbl["tfoot_buf"].append(data)
        elif self.in_para:
            self.para_buf.append(data)


def parse_html(path: pathlib.Path, source_name: str) -> dict[str, Any]:
    raw_html = read_text_utf8(path)
    parser = _SciHTMLParser()
    parser.feed(raw_html)
    parser.close()
    # Flush any unclosed tables
    while parser.table_stack:
        tbl = parser.table_stack.pop()
        parser._close_row(tbl)
        parser.tables.append(tbl)

    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    for name, val in parser.meta_tags:
        if name in ("citation_title", "dc.title") and not meta["title"]:
            meta["title"] = val
        elif name in ("citation_author", "dc.creator", "author"):
            meta["authors"].append(val)
        elif name in ("citation_publication_date", "citation_date", "dc.date") and not meta["year"]:
            ym = YEAR_RE.search(val)
            if ym:
                meta["year"] = int(ym.group(1))
        elif name in ("citation_journal_title", "citation_conference_title") and not meta["venue"]:
            meta["venue"] = val
        elif name in ("citation_doi", "dc.identifier") and not meta["doi"]:
            meta["doi"] = clean_doi(val)

    title_str = re.sub(r"\s+", " ", "".join(parser.title_buf)).strip()
    if not meta["title"] and title_str:
        meta["title"] = title_str

    tables: list[dict[str, Any]] = []
    for idx, t in enumerate(parser.tables, 1):
        rows = t["rows"]
        if not rows:
            continue
        cap, tid = t["caption"], t["id"]
        if cap:
            mc = re.search(r"(Table\s+\d+)", cap, re.I)
            if mc:
                tid = mc.group(1)
        elif not tid.startswith("Table "):
            tid = f"Table {idx}"
        tables.append(_rows_to_table(tid, rows[0], rows[1:], source_name, caption=cap, footnote=t["footnote"]))

    raw_text = "\n".join(parser.all_text)
    tm = extract_text_metadata(raw_text)
    for k in ("title", "year", "venue", "doi"):
        meta[k] = meta[k] or tm[k]
    meta["authors"] = meta["authors"] or tm["authors"]

    return {
        "format": "html",
        "metadata": meta,
        "page_count": None,
        "unreadable_pages": [],
        "sections": [{"level": lvl, "title": title, "line": None, "page": None} for lvl, title in parser.headings],
        "paragraphs": [{"section": sec, "page": None, "line_start": i, "line_end": i, "text": txt} for i, (sec, txt) in enumerate(parser.paragraphs, 1)],
        "tables": tables,
        "raw_text": raw_text,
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
    if path.suffix.lower() == ".jsonl":
        for ln in text.splitlines():
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    records.append(obj)
            except Exception:
                continue
    else:
        try:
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
    sections, paragraphs, tables = [], [], []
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

    # Collect both <table-wrap> tables and any bare <table> not inside a <table-wrap>
    wrapped_tables: set[int] = set()
    t_idx = 0
    for tw in root.iter():
        if _local_tag(tw.tag) == "table-wrap":
            for desc in tw.iter():
                if _local_tag(desc.tag) == "table":
                    wrapped_tables.add(id(desc))
            t_idx += 1
            lbl = next((_xml_text(c) for c in tw if _local_tag(c.tag) == "label"), "")
            cap = next((_xml_text(c) for c in tw if _local_tag(c.tag) == "caption"), "")
            foot = next((_xml_text(c) for c in tw if _local_tag(c.tag) == "table-wrap-foot"), "")
            tid = lbl or tw.attrib.get("id") or f"Table {t_idx}"
            tr_rows = [[_xml_text(c) for c in tr if _local_tag(c.tag) in ("th", "td")] for tr in tw.iter() if _local_tag(tr.tag) == "tr"]
            tr_rows = [r for r in tr_rows if r]
            if tr_rows:
                tables.append(_rows_to_table(tid, tr_rows[0], tr_rows[1:], source_name, caption=cap or None, footnote=foot or None))
    for tb in root.iter():
        if _local_tag(tb.tag) == "table" and id(tb) not in wrapped_tables:
            t_idx += 1
            tid = tb.attrib.get("id") or f"Table {t_idx}"
            tr_rows = [[_xml_text(c) for c in tr if _local_tag(c.tag) in ("th", "td")] for tr in tb.iter() if _local_tag(tr.tag) == "tr"]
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


def parse_docx(path: pathlib.Path, source_name: str, warnings: list[str]) -> dict[str, Any]:
    meta: dict[str, Any] = {"title": None, "authors": [], "year": None, "venue": None, "doi": None}
    sections, paragraphs, tables, raw_parts = [], [], [], []
    try:
        zf_ctx = zipfile.ZipFile(path, "r")
    except Exception as exc:
        warnings.append(f"Failed to open DOCX {source_name}: {exc}")
        return {"format": "docx", "metadata": meta, "page_count": None, "unreadable_pages": [], "sections": [], "paragraphs": [], "tables": [], "raw_text": ""}

    with zf_ctx as zf:
        if "docProps/core.xml" in zf.namelist():
            try:
                core = ET.fromstring(zf.read("docProps/core.xml"))
                for el in core.iter():
                    lt, val = _local_tag(el.tag), _xml_text(el)
                    if lt == "title" and val and not meta["title"]:
                        meta["title"] = val
                    elif lt == "creator" and val and not meta["authors"]:
                        meta["authors"] = [a.strip() for a in re.split(r"[;,]", val) if a.strip()]
            except Exception:
                pass
        if "word/document.xml" not in zf.namelist():
            warnings.append(f"DOCX {source_name} missing word/document.xml")
            return {"format": "docx", "metadata": meta, "page_count": None, "unreadable_pages": [], "sections": [], "paragraphs": [], "tables": [], "raw_text": ""}
        try:
            doc_xml = ET.fromstring(zf.read("word/document.xml"))
        except Exception as exc:
            warnings.append(f"Corrupt word/document.xml in {source_name}: {exc}")
            return {"format": "docx", "metadata": meta, "page_count": None, "unreadable_pages": [], "sections": [], "paragraphs": [], "tables": [], "raw_text": ""}

        body = next((c for c in doc_xml if _local_tag(c.tag) == "body"), doc_xml)
        cur_sec, t_idx, prev_caption = "Document", 0, None

        def visit_docx_elem(elem: ET.Element) -> None:
            nonlocal cur_sec, t_idx, prev_caption
            lt = _local_tag(elem.tag)
            if lt == "p":
                txt = _xml_text(elem)
                if not txt:
                    return
                raw_parts.append(txt)
                style = next((next(iter(ps.attrib.values()), "") for ppr in elem if _local_tag(ppr.tag) == "pPr" for ps in ppr if _local_tag(ps.tag) == "pStyle"), "")
                if re.search(r"heading\s*\d|title", style, re.I):
                    cur_sec = txt
                    sections.append({"level": 1, "title": cur_sec, "line": len(raw_parts), "page": None})
                else:
                    paragraphs.append({"section": cur_sec, "page": None, "line_start": len(raw_parts), "line_end": len(raw_parts), "text": txt})
                prev_caption = txt if re.match(r"^Table\s+\d+", txt, re.I) else None
            elif lt == "tbl":
                t_idx += 1
                tr_rows = [[_xml_text(tc) for tc in tr if _local_tag(tc.tag) == "tc"] for tr in elem if _local_tag(tr.tag) == "tr"]
                tr_rows = [r for r in tr_rows if r]
                if tr_rows:
                    tid = f"Table {t_idx}"
                    if prev_caption:
                        mc = re.search(r"(Table\s+\d+)", prev_caption, re.I)
                        if mc:
                            tid = mc.group(1)
                    tables.append(_rows_to_table(tid, tr_rows[0], tr_rows[1:], source_name, caption=prev_caption))
                    raw_parts.extend(" | ".join(r) for r in tr_rows)
                prev_caption = None
            else:
                # Recurse into content controls (<w:sdt>, <w:sdtContent>, etc.)
                for ch in elem:
                    visit_docx_elem(ch)

        for child in body:
            visit_docx_elem(child)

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
    need_table_fallback = False

    try:
        import fitz  # type: ignore
        tmp_pages, tmp_tables = [], []
        doc = fitz.open(str(path))
        pm = doc.metadata or {}
        meta["title"] = str(pm["title"]).strip() or None if pm.get("title") else None
        if pm.get("author"):
            meta["authors"] = [a.strip() for a in re.split(r"[;,]", str(pm["author"])) if a.strip()]
        t_counter = 0
        for idx, page in enumerate(doc, 1):
            tmp_pages.append({"page": idx, "text": page.get_text("text") or ""})
            if hasattr(page, "find_tables"):
                try:
                    for tab in getattr(page.find_tables(), "tables", []):
                        ext = tab.extract()
                        if ext and len(ext) >= 2:
                            t_counter += 1
                            tmp_tables.append(_rows_to_table(f"Table {t_counter}", ext[0], ext[1:], source_name, page=idx))
                except Exception:
                    need_table_fallback = True
            else:
                need_table_fallback = True
        doc.close()
        pages, tables = tmp_pages, tmp_tables
    except Exception:
        pages, tables = [], []

    if not pages or (need_table_fallback and not tables):
        try:
            import pdfplumber  # type: ignore
            tmp_pages, tmp_tables = [], []
            with pdfplumber.open(str(path)) as pdf:
                t_counter = 0
                for idx, page in enumerate(pdf.pages, 1):
                    if not pages:
                        tmp_pages.append({"page": idx, "text": page.extract_text() or ""})
                    for ext in page.extract_tables() or []:
                        if ext and len(ext) >= 2:
                            t_counter += 1
                            tmp_tables.append(_rows_to_table(f"Table {t_counter}", ext[0], ext[1:], source_name, page=idx))
            if not pages:
                pages = tmp_pages
            if not tables and tmp_tables:
                tables = tmp_tables
        except Exception:
            pass

    if not pages:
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
    elif ext in (".html", ".htm"):
        parsed = parse_html(path, src)
    elif ext in (".csv", ".tsv"):
        parsed = parse_csv_or_tsv(path, src)
    elif ext in (".json", ".jsonl"):
        parsed = parse_json_or_jsonl(path, src)
    elif ext == ".bib":
        parsed = parse_bibtex(path)
    elif ext in (".xml", ".nxml", ".jats"):
        parsed = parse_xml_or_jats(path, src)
    elif ext == ".docx":
        parsed = parse_docx(path, src, warnings)
    else:
        parsed = parse_markdown_or_txt(path, src)
    parsed.update({"doc_id": path.stem, "filename": src, "path": str(path), "sha256": file_hash, "local_urn": f"urn:local:doc:{file_hash}"})
    return parsed


def build_clean_paper_md(index: dict[str, Any]) -> str:
    """Render clean full-text Markdown with native page/line/section anchors."""
    lines = [
        f"# Clean Paper & Task Context (`case_id`: `{index['case_id']}`)",
        "",
        "## Task Prompt (`task.md`)",
        index["task_text"].strip() or "_(no task.md provided)_",
        "",
    ]
    for d in index["documents"]:
        lines.append(f"## Document: `{d['filename']}` (`{d['format']}`, URN: `{d['local_urn']}`)")
        if d.get("unreadable_pages"):
            lines.append(f"> [UNREADABLE/SCANNED PAGES]: {d['unreadable_pages']} (record in `uncertainty`, do not fabricate)")
        if d.get("format") == "pdf" and isinstance(d.get("pages"), list):
            for pg in d["pages"]:
                pno = pg["page"]
                if pno in d.get("unreadable_pages", []):
                    lines.append(f"\n### [{d['filename']} | p.{pno}] [UNREADABLE/SCANNED PAGE {pno}]")
                else:
                    lines.append(f"\n### [{d['filename']} | p.{pno}]")
                    lines.append((pg.get("text") or "").strip())
        elif d.get("paragraphs"):
            for p in d["paragraphs"]:
                if p.get("line_start") and p.get("line_end"):
                    anchor = f"[{d['filename']} | L{p['line_start']}-L{p['line_end']} | §{p.get('section', 'Document')}]"
                else:
                    anchor = f"[{d['filename']} | §{p.get('section', 'Document')}]"
                lines.append(f"\n**{anchor}**\n{p['text']}")
        else:
            lines.append((d.get("raw_text") or "").strip())
        lines.append("")
    if index["warnings"]:
        lines.extend(["## Ingest Warnings"] + [f"- {w}" for w in index["warnings"]])
    return "\n".join(lines) + "\n"


def _md_cell_esc(val: str) -> str:
    return val.replace("|", "\\|").replace("\n", " ").strip()


def build_tables_and_metadata_md(index: dict[str, Any]) -> str:
    """Render standalone exhaustive summary of all metadata and every table cell coordinate."""
    lines = [
        f"# Tables & Document Metadata (`case_id`: `{index['case_id']}`)",
        "",
        "## 1. Document Provenance & Metadata (Zero-Fabrication)",
        "",
        "| File | Format | Title | Authors | Year | Venue | DOI | Local URN / SHA-256 | Unreadable Pages |",
        "|---|---|---|---|---:|---|---|---|---|",
    ]
    for d in index["documents"]:
        m = d["metadata"]
        authors = "; ".join(m.get("authors") or []) or "[]"
        lines.append(
            f"| `{d['filename']}` | `{d['format']}` | {_md_cell_esc(repr(m.get('title')))} | {_md_cell_esc(authors)} | {m.get('year')} | "
            f"{_md_cell_esc(repr(m.get('venue')))} | {_md_cell_esc(repr(m.get('doi')))} | `{d['local_urn']}` | {d.get('unreadable_pages') or []} |"
        )
    lines.extend(["", "## 2. Exhaustive Structured Tables (Cell-by-Cell Coordinates)"])
    if not index["all_tables"]:
        lines.append("\n_(no structured tables detected in input documents)_")
    for t in index["all_tables"]:
        lines.append(f"\n### {t['source']} :: {t['id']} (page={t.get('page')})")
        if t.get("caption"):
            lines.append(f"- **Caption**: {t['caption']}")
        if t.get("footnote"):
            lines.append(f"- **Footnote / Units**: {t['footnote']}")
        lines.append(f"- **Columns**: `{t['columns']}`")
        for r in t["rows"]:
            r_lbl = r.get("row_label") or f"row_{r['row_index']}"
            lines.append(f"- **Row {r['row_index']} (`{r_lbl}`)**:")
            ordered = r.get("ordered_cells") or [r["cells"].get(c, "") for c in t["columns"]]
            for col_idx, col_name in enumerate(t["columns"]):
                cell_val = ordered[col_idx] if col_idx < len(ordered) else ""
                lines.append(f"  - `({t['id']}, row={r_lbl!r}, column={col_name!r})` = `{cell_val}`")
    return "\n".join(lines) + "\n"


def run_ingest(input_dir: pathlib.Path, work_dir: pathlib.Path, output_dir: pathlib.Path) -> dict[str, Any]:
    """Run read-only ingestion from input_dir into 4 $WORK files (never touching output_dir)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    if work_dir.resolve() == output_dir.resolve():
        raise RuntimeError("work_dir must be separate from output_dir")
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
            try:
                doc = ingest_document(p, warnings)
                docs.append(doc)
                all_tables.extend(doc.get("tables", []))
            except Exception as exc:
                warnings.append(f"Failed to ingest {p.name}: {exc}")

    index = {
        "ingest_version": "2.1.0",
        "case_id": case_id,
        "task_text": task_text,
        "output_contract": contract,
        "documents": docs,
        "all_tables": all_tables,
        "warnings": warnings,
    }
    contract_summary = {
        "ingest_version": "2.1.0",
        "case_id": case_id,
        "output_contract": contract,
        "status_enum": contract["status_enum"],
        "status_locked_to_success": contract["status_locked_to_success"],
        "document_count": len(docs),
        "table_count": len(all_tables),
        "warnings": warnings,
    }
    _safe_write_work(work_dir, "contract_summary.json", json.dumps(contract_summary, ensure_ascii=False, indent=2), output_dir)
    _safe_write_work(work_dir, "np_index.json", json.dumps(index, ensure_ascii=False, indent=2), output_dir)
    _safe_write_work(work_dir, "clean_paper.md", build_clean_paper_md(index), output_dir)
    _safe_write_work(work_dir, "tables_and_metadata.md", build_tables_and_metadata_md(index), output_dir)
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only input extractor for r14 Nanopublication skill v2.1.0.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    args = ap.parse_args(argv)
    index = run_ingest(pathlib.Path(args.input), pathlib.Path(args.work), pathlib.Path(args.output))
    c = index["output_contract"]
    print(
        f"np_ingest v2.1.0 OK | case_id={index['case_id']} | docs={len(index['documents'])} "
        f"| tables={len(index['all_tables'])} | required={c['required_fields']} "
        f"| status_locked_to_success={c['status_locked_to_success']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
