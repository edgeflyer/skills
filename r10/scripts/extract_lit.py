#!/usr/bin/env python3
"""Read-only literature extraction and 4-file workbench builder for r10 v2.1.0.

Scans $INPUT (case.json, task.md, PDF, HTML, JATS XML, MD/TXT/TeX, CSV/TSV,
JSON/JSONL, BibTeX, DOCX, existing drafts) and writes ONLY to $WORK:
  1. $WORK/contract_summary.json  - unpacked case_id, top-level contract & files
  2. $WORK/paper_outline.json     - denoised paper-native outline (S1:s001 IDs)
  3. $WORK/clean_paper.md         - denoised reading text with native anchors
  4. $WORK/tables_and_figures.md  - centralized tables, footnotes, captions & metrics
  5. $WORK/lit_index.json         - complete machine-readable index for verify_notes.py

Strictly read-only on $INPUT and $OUTPUT. Never creates or modifies $OUTPUT/result.json.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

META_CONTRACT_KEYS = frozenset(
    "format file filename filepath path output_file title description examples example version type "
    "$schema $id notes instructions additionalProperties required properties allOf anyOf oneOf "
    "definitions $defs direct_fields output_fields fields required_fields schema json_schema "
    "result_schema output_schema output_contract contract deliverables files companion_files enum const items default".split()
)
WRAPPER_KEYS = ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema")

PRIMARY_EXTS = {
    ".pdf", ".md", ".markdown", ".txt", ".tex", ".latex",
    ".csv", ".tsv", ".json", ".jsonl", ".bib", ".docx",
    ".html", ".htm", ".xml", ".nxml", ".jats",
}
DRAFT_HINTS = ("existing_notes", "existing_draft", "user_draft", "user_notes", "my_notes", "note", "notes", "draft", "笔记", "初稿", "草稿")
REVIEW_HINTS = ("literature_review", "systematic_review", "scoping_review", "meta_analysis", "meta-analysis", "survey", "文献综述", "系统综述", "综述")
REF_HEAD_TITLES = frozenset({"references", "bibliography", "works cited", "literature cited", "参考文献", "引用文献"})
UNNUMBERED_TOP = frozenset(
    w.replace("_", " ")
    for w in (
        "abstract introduction background related_work preliminaries methodology method methods "
        "materials_and_methods experimental_setup experiments evaluation results results_and_discussion "
        "discussion limitations broader_impact ethics_statement conclusion conclusions future_work "
        "appendix references bibliography acknowledgments acknowledgements "
        "摘要 引言 绪论 背景 相关工作 方法 研究方法 实验设置 实验结果 讨论 局限性 结论 参考文献 致谢 附录"
    ).split()
)

CAPTION_RE = re.compile(r"^(?:(?:Figure|Fig\.?|Table|Tab\.?|Algorithm|Alg\.?|Supplementary\s+(?:Table|Figure))\s*\d*[A-Za-z]?|(?:图|表|算法|附表|附图)\s*\d+)\s*[:：.\-—]", re.I)
TABLE_NOTE_RE = re.compile(r"^(?:Note|Notes|Footnote|Abbreviations?|Legend|注|说明)\s*[:：]", re.I)
TOC_LINE_RE = re.compile(r"^.{2,90}(?:\.{3,}|…{2,}|_{3,}|\s{4,})\s*\d{1,4}$")
NUM_HEAD_RE = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+([A-Za-z\u4e00-\u9fff][^\n]{1,95})$")
ROM_HEAD_RE = re.compile(r"^([IVX]{1,5})\.\s+([A-Za-z][^\n]{1,95})$")
ZH_HEAD_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|（[一二三四五六七八九十]+）|第[一二三四五六七八九十\d]+[章节部分])\s*([^\n]{1,90})$")
MD_HEAD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
TEX_HEAD_RE = re.compile(r"^\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\{([^{}]{1,140})\}")
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
PUA_RE, CID_RE = re.compile(r"[\ue000-\uf8ff]"), re.compile(r"\(cid:\d+\)")
NUM_CLAIM_RE = re.compile(
    r"(?:(?:n|N)\s*=\s*\d[\d,]*|(?:p|P|q)\s*[<=>≤≥]\s*(?:0?\.\d+|\.\d+)(?:[eE][+-]?\d+)?|"
    r"(?:R\^?2|r|AUC|F1|BLEU|ROUGE(?:-[L12])?|acc(?:uracy)?|RMSE|MAE|MSE|CI|HR|OR|RR)\s*[:=≈]?\s*[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?%?|"
    r"[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)\s*(?:[eE][+-]?\d+)?%|[-+]?\d+(?:\.\d+)?\s*[×xX]\s*10\^?[-+]?\d+|"
    r"[-+]?\d+(?:\.\d+)?\s*[±]\s*\d+(?:\.\d+)?|[-+]?\d[\d,]*\.\d+(?:[eE][+-]?\d+)?)", re.I,
)


def _u(uid: str, anchor: str, rel: str, text: str, pg: int | None = None, sl: int | None = None, el: int | None = None, elem_id: str | None = None) -> dict[str, Any]:
    return {"unit_id": uid, "anchor": anchor, "file": rel, "page": pg, "start_line": sl, "end_line": el, "elem_id": elem_id, "text": text}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for ch in iter(lambda: fh.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def safe_read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def _garble(text: str) -> tuple[int, float]:
    nws = sum(1 for ch in text if not ch.isspace())
    return (0, 0.0) if not nws else (nws, round((text.count("\ufffd") + len(PUA_RE.findall(text)) + len(CID_RE.findall(text))) / nws, 4))


def _merge_field(target: dict[str, dict[str, Any]], name: str, spec: Any, req: bool, from_properties: bool = False) -> None:
    if not name or name.startswith("$"):
        return
    if not from_properties and name in META_CONTRACT_KEYS:
        return
    ent = target.setdefault(
        name,
        {"name": name, "type": "any", "required": False, "description": "", "enum": None, "has_const": False, "const": None, "nested_required": []},
    )
    ent["required"] = ent["required"] or req
    if isinstance(spec, dict) and isinstance(spec.get("schema"), dict):
        merged_spec = {**spec["schema"], **{k: v for k, v in spec.items() if k != "schema"}}
        spec = merged_spec
    if isinstance(spec, dict):
        t = spec.get("type")
        new_t = t if (isinstance(t, str) and t) else ("|".join(map(str, t)) if isinstance(t, list) and t else "")
        if new_t and (ent["type"] == "any" or ent["type"] == new_t):
            ent["type"] = new_t
        elif new_t and new_t not in ent["type"].split("|"):
            ent["type"] = f"{ent['type']}|{new_t}"
        if isinstance(d := spec.get("description"), str) and d.strip():
            ent["description"] = d.strip()
        if isinstance(e := spec.get("enum"), list) and e:
            ent["enum"] = e if ent["enum"] is None else [x for x in ent["enum"] if x in e]
        if "const" in spec:
            ent["has_const"] = True
            ent["const"] = spec["const"]
        for nr in (spec.get("required") if isinstance(spec.get("required"), list) else []):
            if isinstance(nr, str) and not nr.startswith("$") and nr not in ent["nested_required"]:
                ent["nested_required"].append(nr)
    elif isinstance(spec, str) and (s := spec.strip()):
        is_t = s.lower() in {"string", "str", "number", "float", "integer", "int", "boolean", "bool", "array", "list", "object", "dict"}
        ent["type" if is_t else "description"] = s.lower() if is_t else s


def _walk_contract(node: Any, fields: dict[str, dict[str, Any]], files: list[str], addl: list[bool]) -> None:
    if not isinstance(node, dict):
        return
    if "additionalProperties" in node and isinstance(node["additionalProperties"], bool):
        addl.append(node["additionalProperties"])
    for wk in WRAPPER_KEYS:
        _walk_contract(node.get(wk), fields, files, addl)
    for sub in (node.get("allOf") if isinstance(node.get("allOf"), list) else []):
        _walk_contract(sub, fields, files, addl)
    reqs = {r for r in (node.get("required") if isinstance(node.get("required"), list) else []) if isinstance(r, str) and not r.startswith("$")}
    for r in (node.get("required_fields") if isinstance(node.get("required_fields"), list) else []):
        if isinstance(r, str) and r not in META_CONTRACT_KEYS and not r.startswith("$"):
            reqs.add(r)
            _merge_field(fields, r, {}, True)
    for k, v in (node.get("properties") or {}).items() if isinstance(node.get("properties"), dict) else []:
        if isinstance(k, str):
            _merge_field(fields, k, v, k in reqs, from_properties=True)
    for r in reqs:
        _merge_field(fields, r, {}, True, from_properties=(r in fields))
    for lk in ("direct_fields", "output_fields", "fields"):
        val = node.get(lk)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str):
                    is_req = bool(v.get("required", True)) if isinstance(v, dict) else True
                    _merge_field(fields, k, v, is_req or (k in reqs))
        elif isinstance(val, list):
            for it in val:
                if isinstance(it, str):
                    _merge_field(fields, it, {}, True)
                elif isinstance(it, dict) and isinstance(fn := (it.get("name") or it.get("field") or it.get("key")), str):
                    _merge_field(fields, fn, it, bool(it.get("required", True)) or (fn in reqs))
    for fk in ("deliverables", "files", "companion_files"):
        for it in (node.get(fk) if isinstance(node.get(fk), list) else []):
            if isinstance(p := (it if isinstance(it, str) else (it.get("path") or it.get("file") or it.get("filename") if isinstance(it, dict) else None)), str) and p.strip():
                files.append(p.strip())
    for pk in ("file", "filename", "output_file"):
        if isinstance(pv := node.get(pk), str) and pv.strip() and pv.strip() != "result.json":
            files.append(pv.strip())


def parse_output_contract(case_data: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {}
    files: list[str] = []
    addl: list[bool] = []
    raw = next((case_data[k] for k in WRAPPER_KEYS if isinstance(case_data.get(k), dict)), None)
    _walk_contract(raw if raw is not None else case_data, fields, files, addl)
    if isinstance(raw, dict) and not fields:
        for k, v in raw.items():
            if k not in META_CONTRACT_KEYS and isinstance(v, (dict, str)):
                _merge_field(fields, k, v, True)
    ordered = list(fields.values())
    return {
        "has_contract": raw is not None or bool(ordered),
        "additional_properties": (False not in addl) if addl else True,
        "required_fields": [f["name"] for f in ordered if f["required"]],
        "optional_fields": [f["name"] for f in ordered if not f["required"]],
        "fields": ordered,
        "companion_files": list(dict.fromkeys(files)),
    }


def _strip_hf(pages: list[str]) -> list[str]:
    if len(pages) < 3:
        return pages
    fc, lc, rp = Counter(), Counter(), [p.splitlines() for p in pages]
    for lns in rp:
        if ne := [ln.strip() for ln in lns if ln.strip()]:
            fc[ne[0]] += 1; lc[ne[-1]] += 1
    thr = max(3, int(len(pages) * 0.6))
    bf, bl = {k for k, v in fc.items() if v >= thr and len(k) <= 120}, {k for k, v in lc.items() if v >= thr and len(k) <= 120}
    out = []
    for lns in rp:
        ne_idx = [i for i, ln in enumerate(lns) if ln.strip()]
        if not ne_idx:
            out.append("\n".join(lns)); continue
        drop = ({ne_idx[0]} if lns[ne_idx[0]].strip() in bf else set()) | ({ne_idx[-1]} if lns[ne_idx[-1]].strip() in bl else set())
        out.append("\n".join(ln for i, ln in enumerate(lns) if i not in drop))
    return out


def _rows_to_md(rows: list[list[str]]) -> str:
    cr = [[" ".join(str(c or "").split()).replace("|", "\\|") for c in r] for r in rows if any(str(c or "").strip() for c in r)]
    if not cr:
        return ""
    nc = max(len(r) for r in cr)
    nm = [r + [""] * (nc - len(r)) for r in cr]
    return "\n".join(["| " + " | ".join(nm[0]) + " |", "|" + "|".join(["---"] * nc) + "|", *("| " + " | ".join(r) + " |" for r in nm[1:])])


def extract_pdf(path: Path, rel: str, sid: str) -> dict[str, Any]:
    cands: list[tuple[str, list[str], list[dict[str, Any]]]] = []
    for name in ("fitz", "pdfplumber", "pdftotext"):
        cp, ct = [], []
        try:
            if name == "fitz":
                import fitz  # type: ignore
                with fitz.open(str(path)) as doc:
                    for pi, pg in enumerate(doc, 1):
                        cp.append(pg.get_text("text") or "")
                        if hasattr(pg, "find_tables"):
                            try:
                                for ti, tab in enumerate(pg.find_tables().tables, 1):
                                    if md := _rows_to_md(tab.extract()):
                                        ct.append({"source_id": sid, "file": rel, "anchor": f"[{sid} p.{pi}, tbl{ti}]", "caption": f"PDF Table (p.{pi})", "footnote": "", "markdown": md})
                            except Exception: pass
            elif name == "pdfplumber":
                import pdfplumber  # type: ignore
                with pdfplumber.open(str(path)) as pdf:
                    for pi, pg in enumerate(pdf.pages, 1):
                        cp.append(pg.extract_text() or "")
                        try:
                            for ti, raw_tbl in enumerate(pg.extract_tables() or [], 1):
                                if md := _rows_to_md(raw_tbl):
                                    ct.append({"source_id": sid, "file": rel, "anchor": f"[{sid} p.{pi}, tbl{ti}]", "caption": f"PDF Table (p.{pi})", "footnote": "", "markdown": md})
                        except Exception: pass
            elif shutil.which("pdftotext"):
                pr = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=30, check=False)
                if pr.returncode == 0 and pr.stdout:
                    rp = pr.stdout.split("\x0c")
                    cp = rp[:-1] if rp and not rp[-1].strip() else rp
        except Exception:
            cp, ct = [], []
        if cp:
            cands.append((name, cp, ct))

    backend, pages, tables = "none", [], []
    if cands:
        best = max(cands, key=lambda x: (sum(1 for p in x[1] if len(p.strip()) >= 15), len(x[1])))
        backend, pages, tables = best[0], list(best[1]), list(best[2])
        for bn, cp, ct in cands:
            if bn == backend: continue
            for idx in range(min(len(pages), len(cp))):
                if len(pages[idx].strip()) < 15 and len(cp[idx].strip()) >= 15:
                    pages[idx] = cp[idx]
                    if bn not in backend: backend = f"{backend}+{bn}"
            if not tables and ct: tables = list(ct)

    units, unread = [], []
    for pi, pt in enumerate(_strip_hf(pages), 1):
        nws, ratio = _garble(pt)
        if reason := ("empty_or_scanned_page" if nws < 15 else (f"garbled_ratio_{ratio}" if ratio > 0.05 else None)):
            unread.append({"file": rel, "page": pi, "anchor": f"[{sid} p.{pi}]", "reason": reason, "non_ws": nws})
        paras = [blk.strip() for blk in re.split(r"\n\s*\n", pt) if blk.strip()]
        if not paras:
            units.append(_u(f"{sid}:p{pi}", f"[{sid} p.{pi}]", rel, pt.strip(), pg=pi))
        else:
            units.extend(_u(f"{sid}:p{pi}:para{pj}", f"[{sid} p.{pi}, ¶{pj}]", rel, para, pg=pi) for pj, para in enumerate(paras, 1))
    return {"backend": backend, "page_count": len(pages), "units": units, "tables": tables, "unreadable_pages": unread}


def _extract_md_tables(lines: list[str], rel: str, sid: str) -> list[dict[str, Any]]:
    tables, i, n, in_fence = [], 0, len(lines), False
    sep_re = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*(?::?-{2,}:?\s*\|?)?\s*$")
    while i + 1 < n:
        if lines[i].strip().startswith(("```", "~~~")):
            in_fence = not in_fence; i += 1; continue
        if not in_fence and "|" in lines[i] and sep_re.match(lines[i + 1]):
            st, j = i, i + 2
            while j < n and "|" in lines[j] and lines[j].strip() and not lines[j].strip().startswith(("```", "~~~")): j += 1
            cap = lines[st - 1].strip() if st > 0 and CAPTION_RE.match(lines[st - 1].strip()) else ""
            fl = []
            while j + len(fl) < n and TABLE_NOTE_RE.match(lines[j + len(fl)].strip()): fl.append(lines[j + len(fl)].strip())
            tables.append({"source_id": sid, "file": rel, "anchor": f"[{sid} L{st+1}-{j}]", "caption": cap, "footnote": " ".join(fl), "markdown": "\n".join(lines[st:j])})
            i = j + len(fl)
        else:
            i += 1
    return tables


def extract_text_doc(path: Path, rel: str, sid: str) -> dict[str, Any]:
    lines = safe_read_text(path).splitlines()
    units, blk, bs = [], [], 1
    for i, ln in enumerate(lines, 1):
        if not ln.strip():
            if blk and (body := "\n".join(blk).strip()):
                units.append(_u(f"{sid}:L{bs}-{i-1}", f"[{sid} L{bs}-{i-1}]", rel, body, sl=bs, el=i - 1))
            blk, bs = [], i + 1
        else:
            bs = i if not blk else bs; blk.append(ln)
    if blk and (body := "\n".join(blk).strip()):
        units.append(_u(f"{sid}:L{bs}-{len(lines)}", f"[{sid} L{bs}-{len(lines)}]", rel, body, sl=bs, el=len(lines)))
    return {"backend": "text", "page_count": None, "units": units, "tables": _extract_md_tables(lines, rel, sid), "unreadable_pages": []}


def extract_tabular(path: Path, rel: str, sid: str) -> dict[str, Any]:
    rows = list(csv.reader(io.StringIO(safe_read_text(path)), delimiter="\t" if path.suffix.lower() == ".tsv" else ","))
    hdr = rows[0] if rows else []
    units = [_u(f"{sid}:row1", f"[{sid} row1]", rel, "Columns: " + " | ".join(hdr), sl=1, el=1)] if hdr else []
    for ri, row in enumerate(rows[1:], 2):
        if pairs := [f"{hdr[c] if c < len(hdr) and hdr[c].strip() else f'col{c+1}'}={v.strip()}" for c, v in enumerate(row) if v.strip()]:
            units.append(_u(f"{sid}:row{ri}", f"[{sid} row{ri}]", rel, "; ".join(pairs), sl=ri, el=ri))
    md = _rows_to_md(rows[:80])
    total_data_rows = max(0, len(rows) - 1)
    trunc_note = f" (showing first 79 of {total_data_rows} data rows; full rows in lit_index.json)" if len(rows) > 80 else ""
    tbls = [{"source_id": sid, "file": rel, "anchor": f"[{sid} row1-{len(rows)}]", "caption": f"Tabular data ({rel}, {total_data_rows} rows){trunc_note}", "footnote": "", "markdown": md}] if md else []
    return {"backend": "csv", "page_count": None, "units": units, "tables": tbls, "unreadable_pages": []}


def extract_json_doc(path: Path, rel: str, sid: str) -> dict[str, Any]:
    text = safe_read_text(path)
    if path.suffix.lower() == ".jsonl":
        units = [_u(f"{sid}:L{i}", f"[{sid} L{i}]", rel, ln.strip(), sl=i, el=i) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]
        return {"backend": "json", "page_count": None, "units": units, "tables": [], "unreadable_pages": []}
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return extract_text_doc(path, rel, sid)
    units: list[dict[str, Any]] = []
    def walk_ptr(val: Any, ptr: str) -> None:
        if isinstance(val, dict):
            for k, v in val.items():
                kp = f"{ptr}/{str(k).replace('~', '~0').replace('/', '~1')}"
                if isinstance(v, (dict, list)) and len(json.dumps(v, ensure_ascii=False)) > 220:
                    walk_ptr(v, kp)
                else:
                    vs = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
                    units.append(_u(f"{sid}:{kp}", f"[{sid} {kp}]", rel, f"{k}: {vs}"))
        elif isinstance(val, list):
            for idx, it in enumerate(val):
                ip = f"{ptr}/{idx}"
                if isinstance(it, (dict, list)) and len(json.dumps(it, ensure_ascii=False)) > 220:
                    walk_ptr(it, ip)
                else:
                    units.append(_u(f"{sid}:{ip}", f"[{sid} {ip}]", rel, json.dumps(it, ensure_ascii=False)))
        else:
            units.append(_u(f"{sid}:{ptr or '/'}", f"[{sid} {ptr or '/'}]", rel, str(val)))
    walk_ptr(obj, "")
    return {"backend": "json", "page_count": None, "units": units, "tables": [], "unreadable_pages": []}


def extract_bibtex(path: Path, rel: str, sid: str) -> dict[str, Any]:
    text, entries, units, pos = safe_read_text(path), [], [], 0
    n = len(text)
    while pos < n and (at := text.find("@", pos)) != -1:
        if not (m := re.match(r"@([A-Za-z]+)\s*([{(])", text[at:])):
            pos = at + 1; continue
        et, oc, cc = m.group(1).lower(), m.group(2), ("}" if m.group(2) == "{" else ")")
        depth, sl, i = 0, text[:at].count("\n") + 1, at + m.start(2)
        while i < n:
            depth += (text[i] == oc) - (text[i] == cc)
            if depth == 0:
                break
            i += 1
        el, raw = text[: i + 1].count("\n") + 1, text[at : i + 1]
        ck = km.group(1) if (km := re.match(r"@[A-Za-z]+\s*[{(]\s*([^,\s]+)\s*,", raw)) else f"entry_{len(entries)+1}"
        fp = {fk: re.sub(r"\s+", " ", next(g for g in fm.groups() if g is not None)).strip()
              for fk in ("title", "author", "year", "journal", "booktitle", "doi", "url")
              if (fm := re.search(rf"\b{fk}\s*=\s*(?:\{{([^{{}}]+)\}}|\"([^\"]+)\"|(\d{{4}}))", raw, re.I | re.S))}
        anc = f"[{sid} L{sl}-{el}]"
        entries.append({"entry_type": et, "cite_key": ck, "anchor": anc, **fp})
        units.append(_u(f"{sid}:L{sl}-{el}", anc, rel, f"@{et}{{{ck}}}: " + "; ".join(f"{k}={v}" for k, v in fp.items()), sl=sl, el=el))
        pos = i + 1
    return {"backend": "bibtex", "page_count": None, "bib_entries": entries, "units": units, "tables": [], "unreadable_pages": []} if units else extract_text_doc(path, rel, sid)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _xml_text(el: ET.Element) -> str:
    return " ".join("".join(el.itertext()).split())


def extract_docx(path: Path, rel: str, sid: str) -> dict[str, Any]:
    units, hints, tables, max_xml = [], [], [], 25 * 1024 * 1024
    try:
        with zipfile.ZipFile(path, "r") as zf:
            info = zf.getinfo("word/document.xml")
            if info.file_size > max_xml:
                raise ValueError(f"word/document.xml exceeds {max_xml} bytes")
            root = ET.fromstring(zf.read(info))
            extra_notes = [(zp, zf.read(zf.getinfo(zp))) for zp in ("word/footnotes.xml", "word/endnotes.xml") if zp in zf.namelist() and zf.getinfo(zp).file_size <= max_xml]
    except Exception as exc:
        return {"backend": "docx_error", "page_count": None, "units": [], "tables": [], "unreadable_pages": [{"file": rel, "page": 1, "anchor": f"[{sid}]", "reason": f"docx_error: {exc}"}]}

    pi, ti = 0, 0

    def _tc_text(tc: ET.Element) -> str:
        parts = ["".join(e.text for e in c.iter() if _local(e.tag) == "t" and e.text).strip() if _local(c.tag) == "p" else _xml_text(c) for c in tc if _local(c.tag) != "tbl"]
        return " ".join(" ".join(p for p in parts if p).split())

    def _parse_tbl(tbl_el: ET.Element) -> None:
        nonlocal ti
        ti += 1; cti = ti; rows_raw: list[list[str]] = []
        for ri, tr in enumerate([c for c in tbl_el if _local(c.tag) == "tr"], 1):
            tcs = [c for c in tr if _local(c.tag) == "tc"]
            cells = [_tc_text(tc) for tc in tcs]
            if cells:
                rows_raw.append(cells)
            if rs := " | ".join(cells).strip():
                units.append(_u(f"{sid}:tbl{cti}-r{ri}", f"[{sid} tbl{cti}-r{ri}]", rel, rs, sl=pi, el=pi))
            for tc in tcs:
                for nested in [c for c in tc if _local(c.tag) == "tbl"]:
                    _parse_tbl(nested)
        if md := _rows_to_md(rows_raw):
            tables.append({"source_id": sid, "file": rel, "anchor": f"[{sid} tbl{cti}]", "caption": f"DOCX Table {cti}", "footnote": "", "markdown": md})

    def walk_docx(node: ET.Element) -> None:
        nonlocal pi
        for ch in node:
            lt = _local(ch.tag)
            if lt == "p":
                pi += 1
                if txt := "".join(e.text for e in ch.iter() if _local(e.tag) == "t" and e.text).strip():
                    st = next((next((v for k, v in sub.attrib.items() if _local(k) == "val"), "") for sub in ch.iter() if _local(sub.tag) == "pstyle"), "")
                    uid = f"{sid}:para{pi}"
                    units.append(_u(uid, f"[{sid} para{pi}]", rel, txt, sl=pi, el=pi))
                    if (mh := re.match(r"(?:Heading|标题)\s*(\d)", st, re.I)) or st.lower() == "title":
                        hints.append({"unit_id": uid, "level": 1 if st.lower() == "title" else int(mh.group(1)), "title": txt})
            elif lt == "tbl":
                _parse_tbl(ch)
            elif lt in {"sdt", "sdtcontent", "body"}:
                walk_docx(ch)

    walk_docx(next((c for c in root if _local(c.tag) == "body"), root))
    for _, raw_b in extra_notes:
        try:
            for el in ET.fromstring(raw_b).iter():
                if _local(el.tag) in {"footnote", "endnote"}:
                    nid = next((v for k, v in el.attrib.items() if _local(k) == "id"), "")
                    if nid and nid not in {"-1", "0"} and (nt := _xml_text(el)):
                        pi += 1; units.append(_u(f"{sid}:fn{nid}", f"[{sid} fn{nid}]", rel, nt, sl=pi, el=pi))
        except ET.ParseError:
            pass
    return {"backend": "docx", "page_count": None, "units": units, "heading_hints": hints, "tables": tables, "unreadable_pages": []}


def _get_xml_id(el: ET.Element) -> str | None:
    return el.attrib.get("id") or el.attrib.get("{http://www.w3.org/XML/1998/namespace}id")


def extract_jats_xml(path: Path, rel: str, sid: str) -> dict[str, Any]:
    try:
        root = ET.fromstring(path.read_bytes())
    except ET.ParseError as exc:
        fb = extract_html(path, rel, sid)
        fb.setdefault("unreadable_pages", []).append({"file": rel, "page": 1, "anchor": f"[{sid}]", "reason": f"jats_xml_parse_fallback_html: {exc}"})
        return fb

    units, hints, tables, caps, elem_ids = [], [], [], [], set()
    p_cnt, tw_cnt, fig_cnt = 0, 0, 0

    def add_unit(el: ET.Element, txt: str, fallback: str) -> str:
        eid = _get_xml_id(el)
        if eid:
            elem_ids.add(eid)
        uid, anc = (f"{sid}:#{eid}" if eid else f"{sid}:{fallback}"), (f"[{sid} #{eid}]" if eid else f"[{sid} {fallback}]")
        units.append(_u(uid, anc, rel, txt, elem_id=eid))
        return uid

    def parse_tw(tw: ET.Element) -> None:
        nonlocal tw_cnt
        tw_cnt += 1; idx = tw_cnt
        eid = _get_xml_id(tw)
        if eid: elem_ids.add(eid)
        lbl = next((_xml_text(c) for c in tw if _local(c.tag) == "label"), f"Table {idx}")
        cap = next((_xml_text(c) for c in tw if _local(c.tag) == "caption"), "")
        foot = " ".join(_xml_text(c) for c in tw.iter() if _local(c.tag) in {"table-wrap-foot", "fn"})
        rows = [[_xml_text(td) for td in tr if _local(td.tag) in {"th", "td"}] for tbl in tw.iter() if _local(tbl.tag) == "table" for tr in tbl.iter() if _local(tr.tag) == "tr"]
        rows = [r for r in rows if r]
        anc, full_cap = (f"[{sid} #{eid}]" if eid else f"[{sid} tbl{idx}]"), f"{lbl}: {cap}".strip(": ")
        if full_cap:
            caps.append({"file": rel, "anchor": anc, "page": None, "caption": full_cap[:240]})
        if md := _rows_to_md(rows):
            tables.append({"source_id": sid, "file": rel, "anchor": anc, "caption": full_cap, "footnote": foot[:1200], "markdown": md})
            add_unit(tw, f"{full_cap}\n{md}" + (f"\nNote: {foot}" if foot else ""), f"tbl{idx}")
        else:
            add_unit(tw, (full_cap or f"Table {idx} (graphic/unstructured table-wrap)") + (f"\nNote: {foot[:400]}" if foot else ""), f"tbl{idx}")

    def parse_fig(node: ET.Element) -> None:
        nonlocal fig_cnt
        fig_cnt += 1; idx = fig_cnt
        eid = _get_xml_id(node)
        if eid: elem_ids.add(eid)
        lbl = next((_xml_text(c) for c in node if _local(c.tag) == "label"), f"Figure {idx}")
        cap = next((_xml_text(c) for c in node if _local(c.tag) == "caption"), "")
        anc = f"[{sid} #{eid}]" if eid else f"[{sid} fig{idx}]"
        if cap_txt := f"{lbl}: {cap}".strip(": "):
            caps.append({"file": rel, "anchor": anc, "page": None, "caption": cap_txt[:240]})
            add_unit(node, cap_txt, f"fig{idx}")

    def walk(node: ET.Element, depth: int = 1) -> None:
        nonlocal p_cnt
        lt = _local(node.tag)
        if lt == "ref-list": return
        if lt == "table-wrap": parse_tw(node); return
        if lt == "fig": parse_fig(node); return
        if lt in {"sec", "abstract"}:
            t_el = next((c for c in node if _local(c.tag) == "title"), None)
            title = _xml_text(t_el) if t_el is not None else ("Abstract" if lt == "abstract" else "")
            if title:
                hints.append({"unit_id": add_unit(node, title, f"sec{len(hints)+1}"), "level": min(4, depth), "title": title})
            for ch in node:
                if ch is not t_el: walk(ch, depth + 1)
            return
        if lt == "article-title":
            if t := _xml_text(node):
                hints.append({"unit_id": add_unit(node, t, "title"), "level": 1, "title": t})
            return
        if lt == "p":
            embedded = [c for c in node.iter() if c is not node and _local(c.tag) in {"table-wrap", "fig"}]
            if txt := _xml_text(node):
                p_cnt += 1; add_unit(node, txt, f"p{p_cnt}")
            for sub in embedded:
                parse_tw(sub) if _local(sub.tag) == "table-wrap" else parse_fig(sub)
            return
        for ch in node:
            walk(ch, depth)

    walk(root)
    return {"backend": "jats_xml", "page_count": None, "units": units, "heading_hints": hints,
            "tables": tables, "captions": caps, "element_ids": sorted(elem_ids), "unreadable_pages": []}


class _MiniHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth, self.blocks, self.tables, self.elem_ids = 0, [], [], []
        self._cur_tag: str | None = None
        self._cur_id: str | None = None
        self._buf: list[str] = []
        self._tbl_stack: list[dict[str, Any]] = []

    def _close_cell(self, ctx: dict[str, Any]) -> None:
        if ctx["in_cell"]:
            ctx["cur_row"].append((" ".join("".join(ctx["cell_buf"]).split()), ctx["cs"], ctx["rs"]))
            ctx["in_cell"], ctx["cell_buf"] = False, []

    def _close_row(self, ctx: dict[str, Any]) -> None:
        self._close_cell(ctx)
        if ctx["cur_row"]:
            if ctx["in_tfoot"]:
                if ft := " | ".join(c[0] for c in ctx["cur_row"] if c[0]): ctx["foot"].append(ft)
            else:
                ctx["rows"].append(ctx["cur_row"])
            ctx["cur_row"] = []

    def _expand_grid(self, raw_rows: list[list[tuple[str, int, int]]]) -> list[list[str]]:
        grid, pending = [], {}
        for ri, row in enumerate(raw_rows):
            out_row, ci = [], 0
            for txt, cs, rs in row:
                while (ri, ci) in pending: out_row.append(pending.pop((ri, ci))); ci += 1
                csc, rsc = max(1, min(cs, 20)), max(1, min(rs, 20))
                for dc in range(csc):
                    out_row.append(txt if dc == 0 else "")
                    for dr in range(1, rsc): pending[(ri + dr, ci + dc)] = txt if dc == 0 else ""
                ci += csc
            while (ri, ci) in pending: out_row.append(pending.pop((ri, ci))); ci += 1
            if out_row: grid.append(out_row)
        return grid

    def _finalize_table(self) -> None:
        if not self._tbl_stack: return
        ctx = self._tbl_stack.pop(); self._close_row(ctx)
        self.tables.append({"id": ctx["id"], "caption": " ".join("".join(ctx["cap"]).split()), "footnote": " ".join("".join(ctx["foot"]).split()), "rows": self._expand_grid(ctx["rows"])})

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t, ad = tag.lower(), dict(attrs)
        if eid := ad.get("id"): self.elem_ids.append(eid)
        if t in {"script", "style", "nav", "noscript"}: self.skip_depth += 1; return
        if self.skip_depth: return
        if t == "table":
            self._tbl_stack.append({"id": eid, "cap": [], "foot": [], "rows": [], "cur_row": [], "cell_buf": [], "in_cell": False, "in_cap": False, "in_tfoot": False, "cs": 1, "rs": 1})
        elif self._tbl_stack:
            ctx = self._tbl_stack[-1]
            if t == "caption": ctx["in_cap"] = True
            elif t == "tfoot": self._close_row(ctx); ctx["in_tfoot"] = True
            elif t in {"thead", "tbody"}: self._close_row(ctx); ctx["in_tfoot"] = False
            elif t == "tr": self._close_row(ctx)
            elif t in {"td", "th"}:
                self._close_cell(ctx)
                try: cs = int(ad.get("colspan") or 1)
                except ValueError: cs = 1
                try: rs = int(ad.get("rowspan") or 1)
                except ValueError: rs = 1
                ctx["in_cell"], ctx["cell_buf"], ctx["cs"], ctx["rs"] = True, [], cs, rs
        elif t in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "figcaption"}:
            self._cur_tag, self._cur_id, self._buf = t, eid, []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "nav", "noscript"}: self.skip_depth = max(0, self.skip_depth - 1); return
        if self.skip_depth: return
        if self._tbl_stack:
            ctx = self._tbl_stack[-1]
            if t == "caption": ctx["in_cap"] = False
            elif t == "tfoot": self._close_row(ctx); ctx["in_tfoot"] = False
            elif t in {"td", "th"}: self._close_cell(ctx)
            elif t == "tr": self._close_row(ctx)
            elif t == "table": self._finalize_table()
        elif t == self._cur_tag:
            if txt := " ".join("".join(self._buf).split()): self.blocks.append((t, self._cur_id, txt))
            self._cur_tag, self._buf = None, []

    def handle_data(self, data: str) -> None:
        if self.skip_depth: return
        if self._tbl_stack:
            ctx = self._tbl_stack[-1]
            if ctx["in_cell"]: ctx["cell_buf"].append(data)
            elif ctx["in_cap"]: ctx["cap"].append(data)
        elif self._cur_tag:
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        while self._tbl_stack: self._finalize_table()


def extract_html(path: Path, rel: str, sid: str) -> dict[str, Any]:
    parser = _MiniHTMLParser()
    try: parser.feed(safe_read_text(path)); parser.close()
    except Exception: pass
    units, hints, tables, caps, p_cnt = [], [], [], [], 0
    for tag, eid, txt in parser.blocks:
        if tag.startswith("h") and len(tag) == 2 and tag[1].isdigit():
            uid, anc = (f"{sid}:#{eid}" if eid else f"{sid}:h{len(hints)+1}"), (f"[{sid} #{eid}]" if eid else f"[{sid} h{len(hints)+1}]")
            units.append(_u(uid, anc, rel, txt, elem_id=eid)); hints.append({"unit_id": uid, "level": min(4, int(tag[1])), "title": txt})
        elif tag == "figcaption":
            anc = f"[{sid} #{eid}]" if eid else f"[{sid} fig{len(caps)+1}]"
            caps.append({"file": rel, "anchor": anc, "page": None, "caption": txt[:240]})
            units.append(_u(f"{sid}:#{eid}" if eid else f"{sid}:fig{len(caps)}", anc, rel, txt, elem_id=eid))
        else:
            p_cnt += 1
            uid, anc = (f"{sid}:#{eid}" if eid else f"{sid}:p{p_cnt}"), (f"[{sid} #{eid}]" if eid else f"[{sid} p{p_cnt}]")
            units.append(_u(uid, anc, rel, txt, elem_id=eid))
    for ti, tb in enumerate(parser.tables, 1):
        eid, anc = tb["id"], (f"[{sid} #{tb['id']}]" if tb["id"] else f"[{sid} tbl{ti}]")
        if md := _rows_to_md(tb["rows"]):
            tables.append({"source_id": sid, "file": rel, "anchor": anc, "caption": tb["caption"] or f"HTML Table {ti}", "footnote": tb["footnote"][:1200], "markdown": md})
            units.append(_u(f"{sid}:#{eid}" if eid else f"{sid}:tbl{ti}", anc, rel, f"{tb['caption']}\n{md}".strip(), elem_id=eid))
    return {"backend": "html", "page_count": None, "units": units, "heading_hints": hints,
            "tables": tables, "captions": caps, "element_ids": sorted(set(parser.elem_ids)), "unreadable_pages": []}


def _classify_heading(line: str, ext: str, hint: int | None = None) -> tuple[int, str] | None:
    s = line.strip()
    if not s or len(s) > 130 or CAPTION_RE.match(s) or TOC_LINE_RE.match(s):
        return None
    if hint is not None:
        return hint, s
    if m := MD_HEAD_RE.match(s):
        return len(m.group(1)), m.group(2).strip()
    if ext in {".tex", ".latex"} and (mt := TEX_HEAD_RE.match(s)):
        return {"part": 1, "chapter": 1, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}.get(mt.group(1), 2), mt.group(2).strip()
    if (mn := NUM_HEAD_RE.match(s)) and not mn.group(2).strip().endswith(".") and len(mn.group(2).split()) <= 14 and not re.match(r"^(?:19|20)\d{2}$", mn.group(1)):
        return min(4, mn.group(1).count(".") + 1), f"{mn.group(1)} {mn.group(2).strip()}"
    if (mr := ROM_HEAD_RE.match(s)) and len(mr.group(2).split()) <= 12:
        return 1, f"{mr.group(1)}. {mr.group(2).strip()}"
    if (mz := ZH_HEAD_RE.match(s)) and len(mz.group(1)) <= 40:
        return (2 if s.startswith("（") else 1), s
    low = re.sub(r"[:：]+$", "", s).strip().lower()
    return (1, re.sub(r"[:：]+$", "", s).strip()) if low in UNNUMBERED_TOP else None


def build_sections_and_captions(rel: str, ext: str, sid: str, res: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    secs, caps = [], list(res.get("captions", []))
    hints = {h["unit_id"]: h["level"] for h in res.get("heading_hints", [])}
    cur: dict[str, Any] | None = None
    in_fence = False
    in_refs = False
    for u in res.get("units", []):
        uid, pg, sl = u["unit_id"], u.get("page"), u.get("start_line")
        for off, ln in enumerate(u.get("text", "").splitlines()):
            st = ln.strip()
            if st.startswith(("```", "~~~")):
                in_fence = not in_fence; continue
            if in_fence or TOC_LINE_RE.match(st):
                continue
            if CAPTION_RE.match(st):
                caps.append({"file": rel, "anchor": u["anchor"], "page": pg, "caption": st[:240]})
                continue
            if (cls := _classify_heading(st, ext, hints.get(uid) if off == 0 else None)) is not None:
                norm_title = re.sub(r"^\d+(?:\.\d+)*\s*", "", cls[1]).strip().lower()
                if in_refs and cls[0] > 1:
                    continue  # Ignore numbered bibliography entries inside References
                in_refs = norm_title in REF_HEAD_TITLES
                if cur:
                    secs.append(cur)
                lp = (sl + off) if sl is not None else None
                sec_id = f"{sid}:s{len(secs)+1:03d}"
                cur = {
                    "sec_id": sec_id, "source_id": sid, "order": len(secs) + 1, "level": cls[0],
                    "title": cls[1], "file": rel, "anchor": u["anchor"],
                    "start_page": pg, "end_page": pg, "start_line": lp,
                    "end_line": u.get("end_line") or lp, "unit_ids": [uid], "char_count": len(u["text"]),
                }
            elif cur:
                if uid not in cur["unit_ids"]:
                    cur["unit_ids"].append(uid)
                cur["char_count"] += len(ln)
                if pg is not None: cur["end_page"] = pg
                if u.get("end_line") is not None: cur["end_line"] = u["end_line"]
    if cur:
        secs.append(cur)
    if not secs and (us := res.get("units")):
        secs.append({
            "sec_id": f"{sid}:s001", "source_id": sid, "order": 1, "level": 1, "title": "Document Body",
            "file": rel, "anchor": us[0]["anchor"], "start_page": us[0].get("page"), "end_page": us[-1].get("page"),
            "start_line": us[0].get("start_line"), "end_line": us[-1].get("end_line"),
            "unit_ids": [u["unit_id"] for u in us], "char_count": sum(len(u["text"]) for u in us),
        })
    dedup_caps, seen_c = [], set()
    for c in caps:
        ck = (c.get("anchor", ""), c.get("caption", ""))
        if ck not in seen_c:
            seen_c.add(ck)
            dedup_caps.append(c)
    return secs, dedup_caps


def extract_numeric_facts(units: list[dict[str, Any]], limit: int = 200) -> list[dict[str, Any]]:
    facts, seen = [], set()
    for u in units:
        for ln in u.get("text", "").splitlines():
            if (s := " ".join(ln.split())) and len(s) <= 300:
                for m in NUM_CLAIM_RE.findall(s):
                    if (k := (u["anchor"], m.strip())) not in seen:
                        seen.add(k); facts.append({"anchor": u["anchor"], "token": m.strip(), "context": s[:220]})
                        if len(facts) >= limit:
                            return facts
    return facts


def _classify_source_role(rel: str, path: Path) -> str:
    low_rel = rel.lower()
    low_stem = path.stem.lower()
    if any(r in low_rel for r in REVIEW_HINTS) and not any(d in low_stem for d in ("draft", "my_notes", "user_notes", "初稿", "草稿")):
        return "literature"
    if any(re.search(rf"(?:^|[_\-\s/]){re.escape(h)}(?:$|[_\-\s/])", f"{low_stem} /{low_rel}") or h in low_stem for h in DRAFT_HINTS):
        return "existing_notes"
    return "literature"


def build_index(input_dir: Path) -> dict[str, Any]:
    case_data: dict[str, Any] = {}
    in_root = input_dir.resolve()
    cp = input_dir / "case.json"
    if cp.is_file() and cp.resolve().is_relative_to(in_root):
        try:
            if isinstance(ld := json.loads(safe_read_text(cp)), dict): case_data = ld
        except Exception: pass
    tp, task_text = input_dir / "task.md", ""
    if tp.is_file() and tp.resolve().is_relative_to(in_root):
        try: task_text = safe_read_text(tp).strip()
        except Exception: pass
    src_files: list[Path] = []
    if input_dir.exists():
        for r, d, fs in os.walk(input_dir, followlinks=False):
            d[:] = sorted(x for x in d if not x.startswith(".") and x != "__pycache__")
            for fn in sorted(fs):
                if fn.startswith("."): continue
                cand = Path(r) / fn
                try: res_p = cand.resolve()
                except OSError: continue
                if res_p.is_relative_to(in_root) and res_p.is_file() and cand.relative_to(input_dir).as_posix() not in {"case.json", "task.md"} and cand.suffix.lower() in PRIMARY_EXTS:
                    src_files.append(cand)

    ext_map = {
        ".pdf": extract_pdf, ".csv": extract_tabular, ".tsv": extract_tabular,
        ".json": extract_json_doc, ".jsonl": extract_json_doc, ".bib": extract_bibtex,
        ".docx": extract_docx, ".html": extract_html, ".htm": extract_html,
        ".xml": extract_jats_xml, ".nxml": extract_jats_xml, ".jats": extract_jats_xml,
    }
    docs, secs, caps, tbls, unread, nums, io_gaps = [], [], [], [], [], [], []
    for idx, path in enumerate(src_files, 1):
        sid, rel, ext = f"S{idx}", path.relative_to(input_dir).as_posix(), path.suffix.lower()
        role = _classify_source_role(rel, path)
        try:
            res = ext_map.get(ext, extract_text_doc)(path, rel, sid)
            fhash, fsize = sha256_file(path), path.stat().st_size
        except Exception as exc:
            res = {"backend": "read_error", "page_count": None, "units": [], "tables": [], "unreadable_pages": []}
            fhash, fsize = "", 0
            io_gaps.append({"type": "read_error", "anchor": f"[{sid}]", "detail": f"{rel}: {exc}"})
        s_l, c_l = build_sections_and_captions(rel, ext, sid, res)
        units = res.get("units", [])
        dois = list(dict.fromkeys(DOI_RE.findall("\n".join(u["text"] for u in units[:3]))))[:6]
        docs.append({
            "source_id": sid, "file": rel, "ext": ext, "role": role, "sha256": fhash, "bytes": fsize,
            "backend": res.get("backend", "unknown"), "page_count": res.get("page_count"),
            "unit_count": len(units), "section_count": len(s_l), "doi_candidates": dois,
            "element_ids": res.get("element_ids", []), "unreadable_pages": res.get("unreadable_pages", []),
            "bib_entries": res.get("bib_entries", []), "units": units,
        })
        secs.extend(s_l); caps.extend(c_l); tbls.extend(res.get("tables", []))
        unread.extend(res.get("unreadable_pages", [])); nums.extend(extract_numeric_facts(units))

    lit_n, note_n = sum(1 for d in docs if d["role"] == "literature"), sum(1 for d in docs if d["role"] == "existing_notes")
    gaps = list(io_gaps) + [{"type": "unreadable_page", "anchor": up["anchor"], "detail": f"{up['file']} p.{up['page']}: {up['reason']}"} for up in unread]
    gaps.extend({"type": "empty_document", "anchor": f"[{d['source_id']}]", "detail": f"{d['file']} yielded 0 units"} for d in docs if d["unit_count"] == 0)
    return {
        "case_id": str(case_data.get("case_id", "")).strip(), "input_dir": str(input_dir),
        "task_md": task_text, "contract": parse_output_contract(case_data),
        "modes": {"multi_paper_mode": lit_n >= 2, "revision_mode": note_n > 0, "literature_count": lit_n, "existing_notes_count": note_n},
        "documents": docs, "sections": secs, "tables": tbls, "captions": caps,
        "numeric_index": nums, "unreadable_pages": unread, "gaps": gaps,
    }


def render_clean_paper(index: dict[str, Any], max_chars: int = 80000) -> str:
    m = index["modes"]
    lines = [
        "# Clean Paper Reading Text", "",
        f"- `case_id`: `{index['case_id'] or '(missing)'}`",
        f"- Modes: `lit={m['literature_count']}`, `multi_paper={m['multi_paper_mode']}`, `revision={m['revision_mode']}`",
    ]
    if index["gaps"]:
        lines.extend(["", "## Extraction Gaps / Unreadable Pages"] + [f"- [{g['type']}] `{g['anchor']}`: {g['detail']}" for g in index["gaps"]])

    sec_by_first_uid: dict[str, list[dict[str, Any]]] = {}
    for s in index["sections"]:
        uids = s.get("unit_ids") or []
        if uids:
            sec_by_first_uid.setdefault(uids[0], []).append(s)

    used = sum(len(x) + 1 for x in lines)
    for d in index["documents"]:
        hdr = f"\n---\n\n# [{d['source_id']}] {d['file']} (`role={d['role']}`, `backend={d['backend']}`)"
        if used + len(hdr) > max_chars:
            break
        lines.append(hdr); used += len(hdr) + 1
        for u in d["units"]:
            for s in sec_by_first_uid.get(u["unit_id"], []):
                sh = f"\n{'#' * min(4, s['level'] + 1)} [{s['sec_id']}] {s['title']}"
                lines.append(sh); used += len(sh) + 1
            block = f"{u['anchor']} {u['text']}\n"
            if used + len(block) > max_chars:
                lines.append("\n...[clean_paper truncated at budget; read lit_index.json for remaining units]...")
                return "\n".join(lines)
            lines.append(block); used += len(block) + 1
    return "\n".join(lines)


def render_tables_and_figures(index: dict[str, Any]) -> str:
    lines = ["# Tables, Captions & Quantitative Metrics Compendium", "", f"- `case_id`: `{index['case_id'] or '(missing)'}`", "", "## 1. Extracted Tables"]
    if index["tables"]:
        for i, tb in enumerate(index["tables"], 1):
            lines.append(f"\n### Table {i} {tb['anchor']} — `{tb['file']}`")
            if tb.get("caption"): lines.append(f"- **Caption**: {tb['caption']}")
            if tb.get("footnote"): lines.append(f"- **Footnote**: {tb['footnote']}")
            lines.extend(["", tb["markdown"], ""])
    else:
        lines.append("- (No structured tables extracted; inspect numeric lines below and clean_paper.md.)")
    lines.extend(["", "## 2. Figure & Table Captions"] + (
        [f"- {c['anchor']} (`{c['file']}`): {c['caption']}" for c in index["captions"][:80]]
        + ([f"- ...(showing first 80 of {len(index['captions'])} captions; full list in lit_index.json)..."] if len(index["captions"]) > 80 else [])
        if index["captions"] else ["- (No explicit captions detected.)"]
    ))
    lines.extend(["", "## 3. High-Density Quantitative Lines"] + (
        [f"- {nf['anchor']} (`{nf['token']}`): {nf['context']}" for nf in index["numeric_index"][:100]]
        + ([f"- ...(showing first 100 of {len(index['numeric_index'])} numeric lines; full index in lit_index.json)..."] if len(index["numeric_index"]) > 100 else [])
        if index["numeric_index"] else ["- (No quantitative metric patterns extracted.)"]
    ))
    return "\n".join(lines)


def _atomic_write_text(target: Path, content: str) -> None:
    if target.is_symlink(): raise PermissionError(f"Refusing to overwrite symlink in work dir: {target}")
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)


def write_work_artifacts(index: dict[str, Any], work_dir: Path, max_chars: int = 80000, output_dir: Path | None = None) -> dict[str, str]:
    if work_dir.is_symlink(): raise PermissionError(f"Refusing symlink work dir: {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    if output_dir is not None and ((wr := work_dir.resolve()) == (oroot := output_dir.resolve()) or wr.is_relative_to(oroot)):
        raise PermissionError(f"$WORK ({wr}) must not overlap or reside inside $OUTPUT ({oroot}).")
    cs = {"case_id": index["case_id"], "modes": index["modes"], **index["contract"], "task_md_excerpt": index["task_md"][:3000]}
    po = {
        "case_id": index["case_id"],
        "sources": [{k: d[k] for k in ("source_id", "file", "role", "ext", "backend", "page_count", "sha256", "doi_candidates", "unreadable_pages")} for d in index["documents"]],
        "sections": [{k: v for k, v in s.items() if k != "unit_ids"} for s in index["sections"]],
        "gaps": index["gaps"],
    }
    paths = {n: work_dir / fn for n, fn in [("contract_summary", "contract_summary.json"), ("paper_outline", "paper_outline.json"), ("clean_paper", "clean_paper.md"), ("tables_and_figures", "tables_and_figures.md"), ("lit_index", "lit_index.json")]}
    _atomic_write_text(paths["contract_summary"], json.dumps(cs, ensure_ascii=False, indent=2))
    _atomic_write_text(paths["paper_outline"], json.dumps(po, ensure_ascii=False, indent=2))
    _atomic_write_text(paths["clean_paper"], render_clean_paper(index, max_chars=max_chars))
    _atomic_write_text(paths["tables_and_figures"], render_tables_and_figures(index))
    _atomic_write_text(paths["lit_index"], json.dumps(index, ensure_ascii=False, indent=2))
    return {k: str(v) for k, v in paths.items()}


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only literature extraction to $WORK (4 specialized files + lit_index.json).")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--max-clean-chars", type=int, default=80000)
    args = ap.parse_args()
    idx = build_index(Path(args.input))
    wpaths = write_work_artifacts(idx, Path(args.work), max_chars=args.max_clean_chars, output_dir=Path(args.output))
    print(json.dumps({
        "case_id": idx["case_id"], "sources": len(idx["documents"]), "sections": len(idx["sections"]),
        "tables": len(idx["tables"]), "captions": len(idx["captions"]),
        "unreadable_pages": len(idx["unreadable_pages"]), "required_fields": idx["contract"]["required_fields"],
        "multi_paper": idx["modes"]["multi_paper_mode"], "revision": idx["modes"]["revision_mode"],
        "work_files": wpaths,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
