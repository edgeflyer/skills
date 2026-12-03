#!/usr/bin/env python3
"""Read-only literature extraction and workbench builder for r10 v2.

Scans $INPUT (case.json, task.md, PDF, MD/TXT/TeX, CSV/TSV, JSON/JSONL, BibTeX,
DOCX, existing drafts), builds a paper-native section tree with provenance anchors,
and writes ONLY $WORK/lit_index.json and $WORK/lit_workbench.md.
Never writes or modifies $OUTPUT/result.json.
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
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

META_CONTRACT_KEYS = frozenset(
    "format file filename filepath path output_file title description examples example version type "
    "$schema $id notes instructions additionalProperties required properties allOf anyOf oneOf "
    "definitions $defs direct_fields output_fields fields required_fields schema json_schema "
    "result_schema output_schema output_contract contract deliverables files enum const items default".split()
)
PRIMARY_EXTS = {".pdf", ".md", ".markdown", ".txt", ".tex", ".latex", ".csv", ".tsv", ".json", ".jsonl", ".bib", ".docx"}
NOTE_HINTS = ("note", "notes", "draft", "summary", "review", "笔记", "草稿", "摘要", "综述")
UNNUMBERED_TOP = frozenset(
    "abstract introduction background related_work preliminaries methodology method methods "
    "materials_and_methods experimental_setup experiments evaluation results results_and_discussion "
    "discussion limitations broader_impact ethics_statement conclusion conclusions future_work "
    "appendix references acknowledgments acknowledgements "
    "摘要 引言 绪论 背景 相关工作 方法 研究方法 实验设置 实验结果 讨论 局限性 结论 参考文献 致谢 附录".replace("_", " ").split()
)
CAPTION_RE = re.compile(r"^(?:(?:Figure|Fig\.?|Table|Tab\.?|Algorithm|Alg\.?)\s*\d+|(?:图|表|算法)\s*\d+)\s*[:：.\-—]", re.I)
NUM_HEAD_RE = re.compile(r"^(\d+(?:\.\d+){0,3})\s+([A-Za-z\u4e00-\u9fff][^\n]{1,95})$")
ROM_HEAD_RE = re.compile(r"^([IVX]{1,5})\.\s+([A-Za-z][^\n]{1,95})$")
ZH_HEAD_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|（[一二三四五六七八九十]+）|第[一二三四五六七八九十\d]+[章节部分])\s*([^\n]{1,90})$")
MD_HEAD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
TEX_HEAD_RE = re.compile(r"^\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\{([^{}]{1,140})\}")
PUA_RE, CID_RE = re.compile(r"[\ue000-\uf8ff]"), re.compile(r"\(cid:\d+\)")
NUM_CLAIM_RE = re.compile(
    r"(?:(?:n|N)\s*=\s*\d[\d,]*|(?:p|P|q)\s*[<=>≤≥]\s*0?\.\d+(?:[eE][+-]?\d+)?|"
    r"(?:R\^?2|r|AUC|F1|BLEU|ROUGE(?:-[L12])?|acc(?:uracy)?|RMSE|MAE|MSE|CI)\s*[:=≈]?\s*[-+]?\d+(?:\.\d+)?%?|"
    r"[-+]?\d[\d,]*(?:\.\d+)?\s*(?:[eE][+-]?\d+)?%|[-+]?\d+(?:\.\d+)?\s*[×xX]\s*10\^?[-+]?\d+|[-+]?\d[\d,]*\.\d+)", re.I,
)


def _u(uid: str, rel: str, text: str, pg: int | None = None, sl: int | None = None, el: int | None = None) -> dict[str, Any]:
    return {"unit_id": uid, "anchor": uid, "file": rel, "page": pg, "start_line": sl, "end_line": el, "text": text}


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


def _merge_field(target: dict[str, dict[str, Any]], name: str, spec: Any, req: bool) -> None:
    if not name or name in META_CONTRACT_KEYS or name.startswith("$"): return
    ent = target.setdefault(name, {"name": name, "type": "any", "required": False, "description": "", "enum": None, "const": None, "nested_required": []})
    ent["required"] = ent["required"] or req
    if isinstance(spec, dict):
        t = spec.get("type")
        ent["type"] = t if (isinstance(t, str) and t) else ("|".join(map(str, t)) if isinstance(t, list) and t else ent["type"])
        if isinstance(d := spec.get("description"), str) and d.strip(): ent["description"] = d.strip()
        if isinstance(e := spec.get("enum"), list) and e: ent["enum"] = e
        if "const" in spec: ent["const"] = spec["const"]
        for nr in (spec.get("required") if isinstance(spec.get("required"), list) else []):
            if isinstance(nr, str) and nr not in META_CONTRACT_KEYS and nr not in ent["nested_required"]: ent["nested_required"].append(nr)
    elif isinstance(spec, str) and (s := spec.strip()):
        is_t = s.lower() in {"string", "str", "number", "float", "integer", "int", "boolean", "bool", "array", "list", "object", "dict"}
        ent["type" if is_t else "description"] = s.lower() if is_t else s


def _walk_contract(node: Any, fields: dict[str, dict[str, Any]], files: list[str]) -> None:
    if not isinstance(node, dict): return
    for wk in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema"): _walk_contract(node.get(wk), fields, files)
    for sub in node.get("allOf") or []: _walk_contract(sub, fields, files)
    reqs = {r for r in (node.get("required") or []) if isinstance(r, str) and r not in META_CONTRACT_KEYS}
    for r in node.get("required_fields") or []:
        if isinstance(r, str) and r not in META_CONTRACT_KEYS: reqs.add(r); _merge_field(fields, r, {}, True)
    for k, v in (node.get("properties") or {}).items() if isinstance(node.get("properties"), dict) else []: _merge_field(fields, k, v, k in reqs)
    for r in reqs - fields.keys(): _merge_field(fields, r, {}, True)
    for lk in ("direct_fields", "output_fields", "fields"):
        val = node.get(lk)
        if isinstance(val, dict):
            for k, v in val.items(): _merge_field(fields, k, v, bool(v.get("required", True)) if isinstance(v, dict) else True)
        elif isinstance(val, list):
            for it in val:
                if isinstance(it, str): _merge_field(fields, it, {}, True)
                elif isinstance(it, dict) and isinstance(fn := (it.get("name") or it.get("field") or it.get("key")), str): _merge_field(fields, fn, it, bool(it.get("required", True)))
    for fk in ("deliverables", "files", "companion_files"):
        for it in node.get(fk) or []:
            if isinstance(p := (it if isinstance(it, str) else (it.get("path") or it.get("file") or it.get("filename") if isinstance(it, dict) else None)), str) and p.strip(): files.append(p.strip())
    for pk in ("file", "filename", "output_file"):
        if isinstance(pv := node.get(pk), str) and pv.strip() and pv.strip() != "result.json": files.append(pv.strip())


def parse_output_contract(case_data: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {}
    files: list[str] = []
    raw = next((case_data[k] for k in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema") if isinstance(case_data.get(k), dict)), None)
    _walk_contract(raw if raw is not None else case_data, fields, files)
    if isinstance(raw, dict) and not fields:
        for k, v in raw.items():
            if k not in META_CONTRACT_KEYS and isinstance(v, (dict, str)):
                _merge_field(fields, k, v, True)
    ordered = list(fields.values())
    return {
        "has_contract": raw is not None or bool(ordered),
        "additional_properties": bool(raw.get("additionalProperties", True)) if isinstance(raw, dict) else True,
        "required_fields": [f["name"] for f in ordered if f["required"]],
        "fields": ordered, "companion_files": list(dict.fromkeys(files)),
    }


def _strip_hf(pages: list[str]) -> list[str]:
    if len(pages) < 3:
        return pages
    fc, lc, sp = Counter(), Counter(), [[ln.strip() for ln in p.splitlines() if ln.strip()] for p in pages]
    for lns in sp:
        if lns:
            fc[lns[0]] += 1; lc[lns[-1]] += 1
    thr = max(3, int(len(pages) * 0.6))
    bf, bl = {k for k, v in fc.items() if v >= thr and len(k) <= 120}, {k for k, v in lc.items() if v >= thr and len(k) <= 120}
    return ["\n".join(lns[1 if (lns and lns[0] in bf) else 0 : (-1 if (lns and lns[-1] in bl) else None)]) for lns in sp]


def extract_pdf(path: Path, rel: str) -> dict[str, Any]:
    pages, backend = [], "none"
    for name in ("fitz", "pdfplumber", "pdftotext"):
        try:
            if name == "fitz":
                import fitz  # type: ignore
                with fitz.open(str(path)) as doc: pages = [pg.get_text("text") or "" for pg in doc]
            elif name == "pdfplumber":
                import pdfplumber  # type: ignore
                with pdfplumber.open(str(path)) as pdf: pages = [(pg.extract_text() or "") for pg in pdf.pages]
            elif shutil.which("pdftotext"):
                pr = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=30, check=False)
                if pr.returncode == 0 and pr.stdout:
                    rp = pr.stdout.split("\x0c")
                    pages = rp[:-1] if rp and not rp[-1].strip() else rp
            if pages: backend = name; break
        except Exception: pass
    units, unread = [], []
    for idx, pt in enumerate(_strip_hf(pages), 1):
        nws, ratio = _garble(pt)
        if reason := ("empty_or_scanned_page" if nws < 15 else (f"garbled_ratio_{ratio}" if ratio > 0.05 else None)):
            unread.append({"file": rel, "page": idx, "anchor": f"{rel}:p{idx}", "reason": reason, "non_ws": nws})
        units.append(_u(f"{rel}:p{idx}", rel, pt.strip(), pg=idx))
    return {"backend": backend, "page_count": len(pages), "units": units, "unreadable_pages": unread}


def extract_text_doc(path: Path, rel: str) -> dict[str, Any]:
    lines, units, blk, bs = safe_read_text(path).splitlines(), [], [], 1
    for i, ln in enumerate(lines, 1):
        if not ln.strip():
            if blk and (body := "\n".join(blk).strip()): units.append(_u(f"{rel}:L{bs}-{i-1}", rel, body, sl=bs, el=i - 1))
            blk, bs = [], i + 1
        else: bs = i if not blk else bs; blk.append(ln)
    if blk and (body := "\n".join(blk).strip()): units.append(_u(f"{rel}:L{bs}-{len(lines)}", rel, body, sl=bs, el=len(lines)))
    return {"backend": "text", "page_count": None, "units": units, "unreadable_pages": []}


def extract_tabular(path: Path, rel: str) -> dict[str, Any]:
    rows = list(csv.reader(io.StringIO(safe_read_text(path)), delimiter="\t" if path.suffix.lower() == ".tsv" else ","))
    hdr = rows[0] if rows else []
    units = [_u(f"{rel}:row1", rel, "Columns: " + " | ".join(hdr), sl=1, el=1)] if hdr else []
    for ri, row in enumerate(rows[1:], 2):
        if pairs := [f"{hdr[c] if c < len(hdr) and hdr[c].strip() else f'col{c+1}'}={v.strip()}" for c, v in enumerate(row) if v.strip()]:
            units.append(_u(f"{rel}:row{ri}", rel, "; ".join(pairs), sl=ri, el=ri))
    return {"backend": "csv", "page_count": None, "units": units, "unreadable_pages": []}


def extract_json_doc(path: Path, rel: str) -> dict[str, Any]:
    text = safe_read_text(path)
    if path.suffix.lower() == ".jsonl":
        return {"backend": "json", "page_count": None, "unreadable_pages": [], "units": [_u(f"{rel}:L{i}", rel, ln.strip(), sl=i, el=i) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]}
    try: obj = json.loads(text)
    except json.JSONDecodeError: return extract_text_doc(path, rel)
    units = ([_u(f"{rel}#{k}", rel, f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}") for k, v in obj.items()]
             if isinstance(obj, dict) else ([_u(f"{rel}[{i}]", rel, json.dumps(it, ensure_ascii=False)) for i, it in enumerate(obj)] if isinstance(obj, list) else []))
    return {"backend": "json", "page_count": None, "units": units, "unreadable_pages": []}


def extract_bibtex(path: Path, rel: str) -> dict[str, Any]:
    text, entries, units, pos = safe_read_text(path), [], [], 0
    n = len(text)
    while pos < n and (at := text.find("@", pos)) != -1:
        if not (m := re.match(r"@([A-Za-z]+)\s*([{(])", text[at:])): pos = at + 1; continue
        et, oc, cc = m.group(1).lower(), m.group(2), ("}" if m.group(2) == "{" else ")")
        depth, sl, i = 0, text[:at].count("\n") + 1, at + m.start(2)
        while i < n:
            depth += (text[i] == oc) - (text[i] == cc)
            if depth == 0: break
            i += 1
        el, raw = text[: i + 1].count("\n") + 1, text[at : i + 1]
        ck = km.group(1) if (km := re.match(r"@[A-Za-z]+\s*[{(]\s*([^,\s]+)\s*,", raw)) else f"entry_{len(entries)+1}"
        fp = {fk: re.sub(r"\s+", " ", next(g for g in fm.groups() if g is not None)).strip()
              for fk in ("title", "author", "year", "journal", "booktitle", "doi", "url")
              if (fm := re.search(rf"\b{fk}\s*=\s*(?:\{{([^{{}}]+)\}}|\"([^\"]+)\"|(\d{{4}}))", raw, re.I | re.S))}
        anc = f"{rel}:L{sl}-{el}"
        entries.append({"entry_type": et, "cite_key": ck, "anchor": anc, **fp})
        units.append(_u(anc, rel, f"@{et}{{{ck}}}: " + "; ".join(f"{k}={v}" for k, v in fp.items()), sl=sl, el=el))
        pos = i + 1
    return {"backend": "bibtex", "page_count": None, "bib_entries": entries, "units": units, "unreadable_pages": []} if units else extract_text_doc(path, rel)


def extract_docx(path: Path, rel: str) -> dict[str, Any]:
    units, hints = [], []
    try:
        with zipfile.ZipFile(path, "r") as zf: root = ET.fromstring(zf.read("word/document.xml"))
    except Exception as exc:
        return {"backend": "docx_error", "page_count": None, "units": [], "unreadable_pages": [{"file": rel, "page": 1, "anchor": rel, "reason": f"docx_error: {exc}"}]}
    ns, pi, ti = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}", 0, 0
    for ch in list(root.find(f"{ns}body") or root):
        if ch.tag == f"{ns}p":
            pi += 1
            if txt := "".join(el.text for el in ch.iter(f"{ns}t") if el.text).strip():
                st_el = ch.find(f"./{ns}pPr/{ns}pStyle")
                st = st_el.attrib.get(f"{ns}val", "") if st_el is not None else ""
                anc = f"{rel}:para{pi}"; units.append(_u(anc, rel, txt, sl=pi, el=pi))
                if (mh := re.match(r"(?:Heading|标题)\s*(\d)", st, re.I)) or st.lower() == "title":
                    hints.append({"unit_id": anc, "level": 1 if st.lower() == "title" else int(mh.group(1)), "title": txt})
        elif ch.tag == f"{ns}tbl":
            ti += 1
            for ri, tr in enumerate(ch.findall(f"./{ns}tr"), 1):
                if rs := " | ".join(" ".join("".join(el.text for el in tc.iter(f"{ns}t") if el.text).split()) for tc in tr.findall(f"./{ns}tc")).strip():
                    units.append(_u(f"{rel}:tbl{ti}-r{ri}", rel, rs, sl=pi, el=pi))
    return {"backend": "docx", "page_count": None, "units": units, "heading_hints": hints, "unreadable_pages": []}


def _classify_heading(line: str, ext: str, hint: int | None = None) -> tuple[int, str] | None:
    s = line.strip()
    if not s or len(s) > 130 or CAPTION_RE.match(s):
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


def build_sections_and_captions(rel: str, ext: str, res: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    secs, caps, hints, cur, in_f = [], [], {h["unit_id"]: h["level"] for h in res.get("heading_hints", [])}, None, False
    for u in res.get("units", []):
        uid, pg, sl = u["unit_id"], u.get("page"), u.get("start_line")
        for off, ln in enumerate(u.get("text", "").splitlines()):
            if (st := ln.strip()).startswith(("```", "~~~")): in_f = not in_f; continue
            if in_f: continue
            if CAPTION_RE.match(st): caps.append({"file": rel, "anchor": uid, "page": pg, "caption": st[:220]}); continue
            if (cls := _classify_heading(st, ext, hints.get(uid) if off == 0 else None)) is not None:
                if cur: secs.append(cur)
                lp = (sl + off) if sl is not None else None
                cur = {"sec_id": f"{Path(rel).stem}-S{len(secs)+1}", "order": len(secs) + 1, "level": cls[0], "title": cls[1],
                       "file": rel, "start_page": pg, "end_page": pg, "start_line": lp, "end_line": u.get("end_line") or lp, "char_count": len(u.get("text", ""))}
            elif cur:
                cur["char_count"] += len(ln)
                if pg is not None: cur["end_page"] = pg
                if u.get("end_line") is not None: cur["end_line"] = u["end_line"]
    if cur: secs.append(cur)
    if not secs and (us := res.get("units")):
        secs.append({"sec_id": f"{Path(rel).stem}-S1", "order": 1, "level": 1, "title": "Document Body", "file": rel, "start_page": us[0].get("page"),
                     "end_page": us[-1].get("page"), "start_line": us[0].get("start_line"), "end_line": us[-1].get("end_line"), "char_count": sum(len(u["text"]) for u in us)})
    return secs, caps


def extract_numeric_facts(units: list[dict[str, Any]], limit: int = 180) -> list[dict[str, Any]]:
    facts, seen = [], set()
    for u in units:
        for ln in u.get("text", "").splitlines():
            if (s := " ".join(ln.split())) and len(s) <= 280:
                for m in NUM_CLAIM_RE.findall(s):
                    if (k := (u["anchor"], m.strip())) not in seen:
                        seen.add(k); facts.append({"anchor": u["anchor"], "token": m.strip(), "context": s[:200]})
                        if len(facts) >= limit: return facts
    return facts


def build_index(input_dir: Path) -> dict[str, Any]:
    case_data: dict[str, Any] = {}
    if (input_dir / "case.json").exists():
        try:
            if isinstance(ld := json.loads(safe_read_text(input_dir / "case.json")), dict): case_data = ld
        except json.JSONDecodeError: pass
    task_text = safe_read_text(input_dir / "task.md").strip() if (input_dir / "task.md").exists() else ""
    src_files = [Path(r) / fn for r, d, fs in os.walk(input_dir) for _ in [d.__setitem__(slice(None), sorted(x for x in d if not x.startswith(".") and x != "__pycache__"))]
                 for fn in sorted(fs) if not fn.startswith(".") and (Path(r) / fn).relative_to(input_dir).as_posix() not in {"case.json", "task.md"} and (Path(r) / fn).suffix.lower() in PRIMARY_EXTS] if input_dir.exists() else []
    ext_map = {".pdf": extract_pdf, ".csv": extract_tabular, ".tsv": extract_tabular, ".json": extract_json_doc, ".jsonl": extract_json_doc, ".bib": extract_bibtex, ".docx": extract_docx}
    docs, secs, caps, unread, nums = [], [], [], [], []
    for path in src_files:
        rel, ext = path.relative_to(input_dir).as_posix(), path.suffix.lower()
        role = "existing_notes" if any(h in path.stem.lower() or f"/{h}" in rel.lower() for h in NOTE_HINTS) else "literature"
        res = ext_map.get(ext, extract_text_doc)(path, rel)
        s_l, c_l = build_sections_and_captions(rel, ext, res)
        units = res.get("units", [])
        docs.append({"file": rel, "ext": ext, "role": role, "sha256": sha256_file(path), "bytes": path.stat().st_size, "backend": res.get("backend", "unknown"),
                     "page_count": res.get("page_count"), "unit_count": len(units), "section_count": len(s_l), "unreadable_pages": res.get("unreadable_pages", []),
                     "bib_entries": res.get("bib_entries", []), "units": units})
        secs.extend(s_l); caps.extend(c_l); unread.extend(res.get("unreadable_pages", [])); nums.extend(extract_numeric_facts(units))
    lit_n, note_n = sum(1 for d in docs if d["role"] == "literature"), sum(1 for d in docs if d["role"] == "existing_notes")
    gaps = [{"type": "unreadable_page", "anchor": up["anchor"], "detail": f"{up['file']} p.{up['page']}: {up['reason']}"} for up in unread]
    gaps.extend({"type": "empty_document", "anchor": d["file"], "detail": f"{d['file']} yielded 0 units"} for d in docs if d["unit_count"] == 0)
    return {"case_id": str(case_data.get("case_id", "")).strip(), "input_dir": str(input_dir), "task_md": task_text, "contract": parse_output_contract(case_data),
            "modes": {"multi_paper_mode": lit_n >= 2, "revision_mode": note_n > 0, "literature_count": lit_n, "existing_notes_count": note_n},
            "documents": docs, "sections": secs, "captions": caps, "numeric_index": nums, "unreadable_pages": unread, "gaps": gaps}


def _span(s: dict[str, Any]) -> str:
    if s["start_page"] is not None:
        return f"p.{s['start_page']}" if s["start_page"] == s["end_page"] else f"p.{s['start_page']}-{s['end_page']}"
    return f"L{s['start_line']}-{s['end_line']}" if s["start_line"] is not None else "-"


def render_workbench(index: dict[str, Any], max_chars: int = 28000) -> str:
    m, c = index["modes"], index["contract"]
    lines = ["# r10 Literature Workbench", "", f"- `case_id`: `{index['case_id'] or '(missing)'}`",
             f"- Modes: `lit={m['literature_count']}`, `multi_paper={m['multi_paper_mode']}`, `revision={m['revision_mode']}`",
             *(["- Multi-paper: build comparison matrix before synthesis."] if m["multi_paper_mode"] else []),
             *(["- Revision: audit existing notes against sources with anchors."] if m["revision_mode"] else []),
             "", "## 1. Output Contract"]
    if c["fields"]:
        lines.extend(["| Field | Type | Req | Notes |", "|---|---|---|---|"] + [f"| `{f['name']}` | `{f['type']}` | `{f['required']}` | {f['description'] or '-'} |" for f in c["fields"]])
    else: lines.append("- No explicit `output_contract`; emit `case_id`, `status`, `summary`, `uncertainty`, and deliverables.")
    if c["companion_files"]: lines.append("- Files: " + ", ".join(f"`{x}`" for x in c["companion_files"]))
    if index["task_md"]: lines.extend(["", "## 2. Task (`task.md`)", index["task_md"][:4000]])
    lines.extend(["", "## 3. Documents & Section Tree"])
    for d in index["documents"]:
        pi = f", p={d['page_count']}" if d["page_count"] is not None else ""
        lines.append(f"- **{d['file']}** (`{d['role']}`, `{d['backend']}`{pi}, `units={d['unit_count']}`)")
    if index["sections"]:
        lines.extend(["", "| # | File | Lvl | Title | Span |", "|---|---|---|---|---|"] + [f"| {s['order']} | `{s['file']}` | H{s['level']} | {s['title']} | {_span(s)} |" for s in index["sections"][:80]])
    for hdr, items, fn in (("## 4. Captions", index["captions"][:40], lambda x: f"- `{x['anchor']}`: {x['caption']}"),
                           ("## 5. Gaps", index["gaps"], lambda x: f"- [{x['type']}] `{x['anchor']}`: {x['detail']}"),
                           ("## 6. Numeric Mentions", index["numeric_index"][:50], lambda x: f"- `{x['anchor']}` (`{x['token']}`): {x['context']}")):
        if items: lines.extend(["", hdr] + [fn(x) for x in items])
    lines.extend(["", "## 7. Anchored Excerpts", ""])
    head, chunks, used = "\n".join(lines), [], 0
    budget = max(2000, max_chars - len(head) - 100)
    for d in index["documents"]:
        if used + len(hdr := f"### File: `{d['file']}` ({d['role']})\n") > budget: break
        chunks.append(hdr); used += len(hdr)
        for u in d["units"]:
            if used + len(snip := f"[{u['anchor']}]\n{u['text']}\n\n") > budget:
                if budget - used > 160: chunks.append(snip[: budget - used - 20] + "\n...[truncated]...\n")
                return head + "".join(chunks)
            chunks.append(snip); used += len(snip)
    return head + "".join(chunks)


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract literature to $WORK.")
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--max-workbench-chars", type=int, default=28000)
    args = ap.parse_args(); wd = Path(args.work); wd.mkdir(parents=True, exist_ok=True)
    idx = build_index(Path(args.input)); ip, wp = wd / "lit_index.json", wd / "lit_workbench.md"
    ip.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
    wp.write_text(render_workbench(idx, max_chars=args.max_workbench_chars), encoding="utf-8")
    print(json.dumps({"case_id": idx["case_id"], "documents": len(idx["documents"]), "sections": len(idx["sections"]),
                      "captions": len(idx["captions"]), "unreadable_pages": len(idx["unreadable_pages"]),
                      "required_fields": idx["contract"]["required_fields"], "multi_paper": idx["modes"]["multi_paper_mode"],
                      "revision": idx["modes"]["revision_mode"], "index": str(ip), "workbench": str(wp)}, ensure_ascii=False))
    return 0


if __name__ == "__main__": sys.exit(main())
