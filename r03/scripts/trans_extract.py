#!/usr/bin/env python3
"""Read-only scientific literature orchestrator for r03 v2.1.0.

Scans $INPUT (case.json, task.md, PDF/MD/TXT/TeX/HTML/JATS-XML/DOCX),
integrates segment.py, mask.py, glossary.py, assemble.py, and trans_check.py,
and writes ONLY under $WORK:
  - units.jsonl, segments.json, masked.json, terms.json
  - contract_summary.json, trans_index.json, trans_workbench.md, tables_and_terms.md

Strictly read-only on $INPUT and $OUTPUT (never creates or modifies result.json).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import assemble as mod_assemble  # noqa: E402
import glossary as mod_glossary  # noqa: E402
import mask as mod_mask  # noqa: E402
import segment as mod_segment  # noqa: E402
import trans_check as mod_trans_check  # noqa: E402

META_CONTRACT_KEYS: frozenset[str] = frozenset({
    "$schema", "$id", "$ref", "$defs", "definitions", "type", "title", "description",
    "properties", "required", "additionalProperties", "allOf", "anyOf", "oneOf",
    "not", "items", "enum", "const", "default", "examples", "format", "minimum",
    "maximum", "minLength", "maxLength", "minItems", "maxItems", "pattern",
    "nullable", "readOnly", "writeOnly", "output_contract", "contract",
    "output_schema", "result_schema", "schema", "json_schema", "direct_fields",
    "output_fields", "fields",
})
SKIP_INPUT_FILES: frozenset[str] = frozenset({"case.json", "task.md", "prompt.md", "rubric.md", "readme.md"})
SUPPORTED_EXTS: frozenset[str] = frozenset({
    ".pdf", ".md", ".markdown", ".txt", ".tex", ".latex", ".docx", ".html", ".htm", ".xml", ".nxml",
})

PUA_RE = re.compile(r"[\ue000-\uf8ff]")
CID_RE = re.compile(r"\(cid:\d+\)")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
TEX_SEC_RE = re.compile(r"\\(?:part|chapter|(?:sub){0,2}section|paragraph)\*?\{([^{}]+)\}")
TEX_BEGIN_RE = re.compile(r"\\begin\{([A-Za-z0-9_*]+)\}")

INLINE_MATH_RE = re.compile(
    r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<!\\)\$(?!\s*\d+(?:[.,]\d+)*(?:\s|$))([^$\n]{1,300}?)(?<!\\)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]",
    re.DOTALL,
)
TEX_MATH_ENV_RE = re.compile(
    r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}(.+?)\\end\{\1\}",
    re.DOTALL,
)
NUMERIC_CITE_RE = re.compile(r"\[(\d{1,4}(?:\s*[-–,;\s]\s*\d{1,4})*)\]")
TEX_CITE_RE = re.compile(r"\\cite(?:p|t|alp|alt|author|year|num)?\*?(?:\[[^\]]*\])?\{([^}]+)\}")
AUTHOR_YEAR_CITE_RE = re.compile(
    r"[(\（]([A-Z][A-Za-z'\-]+(?:\s+(?:et\s+al\.|&|and)\s+[A-Z][A-Za-z'\-]+|\s+et\s+al\.)?,?\s*(?:19|20)\d{2}[a-z]?(?:\s*;\s*[A-Z][A-Za-z'\-]+[^)\）]{0,40}(?:19|20)\d{2}[a-z]?)*)[)\）]"
)
FIG_TABLE_REF_RE = re.compile(
    r"(?:\b(Figures?|Figs?\.?|Tables?|Tabs?\.?|Equations?|Eqs?\.?|Algorithms?|Algs?\.?|Appendix|Apps?\.?|Sections?|Secs?\.?)\s*([A-Z]?\d+(?:\.\d+)*[a-z]?)"
    r"|(图|表|公式|式|算法|附录|第)\s*([A-Z]?\d+(?:\.\d+)*[a-z]?)(?:\s*(?:节|章))?)",
    re.IGNORECASE,
)
URL_DOI_RE = re.compile(
    r"(?:https?://[^\s<>\"'）)\]]+|doi:\s*10\.\d{4,9}/[^\s,;\"')>\]]+|\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+|\barXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?)",
    re.IGNORECASE,
)
CODE_SPAN_RE = re.compile(r"```[\s\S]*?```|`[^`\n]{1,120}`")
NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z_\\])([-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?)"
    r"(?:\s*(%|‰|pp|pts?|ms|μs|ns|s|min|h|Hz|kHz|MHz|GHz|KB|MB|GB|TB|nm|μm|mm|cm|m|km|mg|g|kg|mol|mmol|mL|L|K|°C|℃|V|mV|A|mA|W|kW|Pa|kPa|MPa|GPa|eV|keV|MeV|GeV|rpm|fps|dB|tokens?|epochs?|steps?|layers?|params?))?"
    r"(?![A-Za-z_])"
)
P_VALUE_RE = re.compile(r"\bp\s*([<>=≤≥])\s*(0?\.\d+(?:[eE][-+]?\d+)?)", re.IGNORECASE)

EN_NEGATION_RE = re.compile(
    r"\b(not|no|never|neither|nor|none|nothing|nowhere|hardly|scarcely|barely|seldom|rarely|without|lack(?:s|ed|ing)?|fail(?:s|ed|ing)?\s+to|unable\s+to|cannot|can't|won't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|haven't|hasn't|hadn't|shouldn't|wouldn't|couldn't)\b",
    re.IGNORECASE,
)
ZH_NEGATION_RE = re.compile(r"(没有|未|未能|并非|绝非|不是|不再|不能|无法|难以|几乎不|很少|缺乏|缺少|不含|无关|不具有|不显著|未见|并未|绝不|切勿|严禁)")
EN_HEDGE_RE = re.compile(
    r"\b(may|might|could|would|suggest(?:s|ed|ing)?|indicat(?:e|es|ed|ing)|appear(?:s|ed)?\s+to|seem(?:s|ed)?\s+to|tend(?:s|ed)?\s+to|likely|probably|possibly|potentially|roughly|approximately|marginally|preliminary|tentative(?:ly)?|plausible)\b",
    re.IGNORECASE,
)
ZH_HEDGE_RE = re.compile(r"(可能|或许|似乎|倾向于|表明|提示|暗示|初步|大约|约|近似|边缘显著|边际显著|有待进一步|尚不明确|在一定程度上)")

KEEP_TOKEN_RE = re.compile(
    r"\b(?:[A-Z][a-zA-Z0-9]*[-_][A-Za-z0-9.\-]+|[A-Z]{2,}[0-9]+[A-Za-z0-9\-]*|(?:RoBERTa|BERT|GPT-\d+[a-z]*|LLaMA[-\d]*|Qwen[-\d.]*|Claude|Gemini|ResNet[-\d]*|Transformer|ViT|CLIP|BLIP|T5|BART|LoRA|QLoRA|AdamW|ImageNet|CIFAR-\d+|GLUE|SQuAD|BLEU(?:-\d+)?|ROUGE(?:-[L12])?|BERTScore|AUC|AUROC|RMSE|MAE|MSE|F1(?:-score)?|p95|p99))\b"
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text_safe(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            return text[1:] if text.startswith("\ufeff") else text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_lang_hint(text: str) -> str:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk == 0 and latin == 0:
        return "neutral"
    if cjk > latin * 0.4:
        return "zh" if latin < cjk * 1.5 else "mixed"
    return "en" if latin >= cjk else "mixed"


def _infer_is_file_field(name: str, spec: dict[str, Any]) -> bool:
    lname, desc, ftype = name.lower(), str(spec.get("description", "")).lower(), str(spec.get("type", "")).lower()
    if ftype not in ("", "string", "str", "any"):
        return False
    if any(t in lname for t in ("file", "path", "doc", "markdown", "md_path", "output_file", "translation_file", "bilingual_file", "deliverable", "artifact")):
        return True
    return any(ext in desc for ext in (".md", ".txt", ".tex", ".json", ".docx", "file path", "deliverable"))


PROPERTY_SKIP_KEYS: frozenset[str] = frozenset({"$schema", "$id", "$ref", "$defs", "definitions"})


def _walk_contract_dict(raw: Any, fields: dict[str, dict[str, Any]], required: set[str], nested_schemas: dict[str, Any]) -> None:
    if not isinstance(raw, dict):
        return
    for wk in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema"):
        if isinstance(raw.get(wk), dict):
            _walk_contract_dict(raw[wk], fields, required, nested_schemas)
    for item in raw.get("allOf", []) if isinstance(raw.get("allOf"), list) else []:
        _walk_contract_dict(item, fields, required, nested_schemas)
    for r in raw.get("required", []) if isinstance(raw.get("required"), list) else []:
        if isinstance(r, str) and r not in PROPERTY_SKIP_KEYS:
            required.add(r)
    if isinstance(raw.get("properties"), dict):
        for k, v in raw["properties"].items():
            if isinstance(k, str) and k not in PROPERTY_SKIP_KEYS:
                spec = dict(v) if isinstance(v, dict) else {"type": "any"}
                fields[k] = spec
                if spec.get("required") is True:
                    required.add(k)
                if isinstance(spec.get("properties"), dict) or isinstance(spec.get("items"), dict):
                    nested_schemas[k] = spec
    for lk in ("direct_fields", "output_fields", "fields"):
        val = raw.get(lk)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str) and k not in PROPERTY_SKIP_KEYS:
                    spec = dict(v) if isinstance(v, dict) else {"type": v if isinstance(v, str) else "any"}
                    fields[k] = spec
                    if spec.get("required") is True or lk == "direct_fields":
                        required.add(k)
                    if isinstance(spec.get("properties"), dict) or isinstance(spec.get("items"), dict):
                        nested_schemas[k] = spec
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item not in PROPERTY_SKIP_KEYS:
                    fields.setdefault(item, {"type": "any"})
                    required.add(item)
                elif isinstance(item, dict):
                    fn = item.get("name") or item.get("field") or item.get("key")
                    if isinstance(fn, str) and fn not in PROPERTY_SKIP_KEYS:
                        spec = dict(item)
                        fields[fn] = spec
                        if spec.get("required", True) is not False:
                            required.add(fn)
                        if isinstance(spec.get("properties"), dict) or isinstance(spec.get("items"), dict):
                            nested_schemas[fn] = spec


def parse_case_contract(case_data: dict[str, Any]) -> dict[str, Any]:
    """Parse case.json output_contract into normalized field specs and requirements."""
    fields: dict[str, dict[str, Any]] = {}
    required: set[str] = set()
    nested_schemas: dict[str, Any] = {}
    if isinstance(case_data, dict):
        _walk_contract_dict(case_data, fields, required, nested_schemas)

    normalized_fields: dict[str, dict[str, Any]] = {}
    file_fields: list[str] = []
    inline_text_candidates: list[str] = []
    for fname, spec in fields.items():
        ftype = str(spec.get("type", "any"))
        is_file = _infer_is_file_field(fname, spec)
        if is_file:
            file_fields.append(fname)
        elif ftype.lower() in ("string", "str") and any(k in fname.lower() for k in ("translation", "translated", "bilingual", "content", "body", "text", "summary")):
            inline_text_candidates.append(fname)
        entry: dict[str, Any] = {
            "type": ftype,
            "required": fname in required,
            "enum": spec.get("enum") if isinstance(spec.get("enum"), list) else None,
            "description": str(spec.get("description", ""))[:240],
            "is_file_field": is_file,
        }
        if "const" in spec:
            entry["const"] = spec["const"]
        normalized_fields[fname] = entry

    status_spec = normalized_fields.get("status", {})
    status_enum = status_spec.get("enum") if isinstance(status_spec.get("enum"), list) else []
    status_enum_locked_success = (status_enum == ["success"]) or (status_spec.get("const") == "success")
    case_id = case_data.get("case_id") if isinstance(case_data, dict) else ""
    return {
        "case_id": case_id if isinstance(case_id, str) else "",
        "required_fields": sorted(required),
        "fields": normalized_fields,
        "file_fields": file_fields,
        "inline_text_candidates": inline_text_candidates,
        "nested_schemas": nested_schemas,
        "status_enum": status_enum,
        "status_enum_locked_success": status_enum_locked_success,
    }


def parse_task_md(task_text: str) -> dict[str, Any]:
    """Extract translation direction, mode, deliverables, scope, and glossary hints from task.md."""
    low = task_text.lower()
    direction = "auto"
    if re.search(r"(英译汉|英译中|英文.{0,8}中文|english\s*(?:to|->|→)\s*chinese|into\s+chinese|翻译成中文|译为中文)", low):
        direction = "en->zh"
    elif re.search(r"(汉译英|中译英|中文.{0,8}英文|chinese\s*(?:to|->|→)\s*english|into\s+english|翻译成英文|译为英文)", low):
        direction = "zh->en"

    mode = "monolingual"
    if re.search(r"(双语对照|双语|bilingual|parallel\s+text|paragraph-by-paragraph)", low):
        mode = "bilingual"
    elif re.search(r"(latex|tex\s*源码|保留\s*tex|preserve\s+latex|\.tex)", low):
        mode = "latex_preserve"
    elif re.search(r"(审校|润色|校对|revise|proofread|polish|revision)", low):
        mode = "revision"

    explicit_files: list[str] = []
    for m in re.finditer(r"`?([A-Za-z0-9_.\-/]+\.(?:md|txt|tex|json|docx))`?", task_text):
        cand = m.group(1)
        if cand not in ("case.json", "task.md") and cand not in explicit_files:
            explicit_files.append(cand)

    glossary_hints: list[dict[str, str]] = []
    for line in task_text.splitlines():
        m_arrow = re.match(r"^[-*]\s+([A-Za-z0-9\-\s/]+?)\s*(?:->|→|=>|：|:)\s*([^\n]{1,60})$", line.strip())
        if m_arrow:
            src, tgt = m_arrow.group(1).strip(), m_arrow.group(2).strip()
            if 1 < len(src) <= 60 and src.lower() not in ("output", "input", "note"):
                glossary_hints.append({"source": src, "target": tgt})

    section_scope: list[str] = []
    m_sec = re.search(r"(?:only\s+translate|仅翻译|翻译范围|sections?)\s*[:：]\s*([^\n]+)", task_text, re.IGNORECASE)
    if m_sec:
        section_scope = [x.strip() for x in re.split(r"[,，、;；]+", m_sec.group(1)) if x.strip()]

    neg_refs = re.search(r"(?:不|勿|不要|无需|不用|do\s+not|don't|never|without|skip)\s*(?:翻译|译)?\s*(?:参考文献|references?)", low)
    pos_refs = re.search(r"(?:翻译参考文献|translate\s+references|连同参考文献)", low)
    return {
        "direction": direction,
        "mode": mode,
        "explicit_files": explicit_files,
        "translate_references": bool(pos_refs and not neg_refs),
        "glossary_hints": glossary_hints[:40],
        "section_scope": section_scope,
    }


def _format_md_table(rows: list[list[str]]) -> str:
    cleaned = [[re.sub(r"\s+", " ", str(c or "").strip()).replace("|", "\\|") for c in r] for r in rows]
    cleaned = [r for r in cleaned if any(r)]
    if len(cleaned) < 2:
        return ""
    ncols = max(len(r) for r in cleaned)
    norm = [r + [""] * (ncols - len(r)) for r in cleaned]
    lines = ["| " + " | ".join(norm[0]) + " |", "| " + " | ".join(["---"] * ncols) + " |"]
    lines.extend("| " + " | ".join(r) + " |" for r in norm[1:])
    return "\n".join(lines)


def _page_garble_stats(text: str) -> dict[str, Any]:
    non_ws = re.sub(r"\s+", "", text)
    n_chars = len(non_ws)
    bad = text.count("\ufffd") + len(PUA_RE.findall(text)) + len(CID_RE.findall(text))
    ratio = (bad / max(n_chars, 1)) if n_chars else 0.0
    unreadable = n_chars < 30 or (bad >= 5 and ratio > 0.08)
    reason = "too_few_chars_likely_scanned_or_blank" if n_chars < 30 else (f"high_garble_ratio({bad}/{n_chars})" if unreadable else "")
    return {"non_ws_chars": n_chars, "garble_count": bad, "garble_ratio": round(ratio, 4), "unreadable": unreadable, "reason": reason}


def _order_fitz_items(page: Any, table_items: list[tuple[float, float, float, float, str, str]], table_bboxes: list[tuple[float, float, float, float]]) -> list[tuple[str, str]]:
    """Order PDF text blocks and tables in 1-col or 2-col layout without losing column order."""
    items: list[tuple[float, float, float, float, str, str]] = list(table_items)
    for b in page.get_text("blocks") or []:
        if len(b) >= 7 and b[6] != 0:
            continue
        x0, y0, x1, y1, txt = float(b[0]), float(b[1]), float(b[2]), float(b[3]), str(b[4]).strip()
        if not txt:
            continue
        cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        if any(tb[0] - 2 <= cx <= tb[2] + 2 and tb[1] - 2 <= cy <= tb[3] + 2 for tb in table_bboxes):
            continue
        items.append((x0, y0, x1, y1, txt, "text"))
    if not items:
        return []
    mid = (float(page.rect.width) if page.rect else 600.0) * 0.5
    left = [b for b in items if b[2] <= mid + 18.0]
    right = [b for b in items if b[0] >= mid - 18.0]
    if len(left) >= 2 and len(right) >= 2:
        spanning = [b for b in items if b not in left and b not in right]
        y_split = min(x[1] for x in left + right) + 20
        top_span = sorted([b for b in spanning if b[1] < y_split], key=lambda b: b[1])
        bot_span = sorted([b for b in spanning if b not in top_span], key=lambda b: b[1])
        ordered = top_span + sorted(left, key=lambda b: b[1]) + sorted(right, key=lambda b: b[1]) + bot_span
    else:
        ordered = sorted(items, key=lambda b: (round(b[1] / 6.0), b[0]))
    return [(b[4], b[5]) for b in ordered]


def _strip_running_headers_footers(pages: list[dict[str, Any]]) -> None:
    if len(pages) < 3:
        return
    top_counts, bot_counts = Counter(), Counter()
    for p in pages:
        lines = [ln.strip() for ln in p["raw_text"].splitlines() if ln.strip()]
        if lines and len(lines[0]) <= 100:
            top_counts[re.sub(r"\d+", "#", lines[0])] += 1
        if len(lines) > 1 and len(lines[-1]) <= 100:
            bot_counts[re.sub(r"\d+", "#", lines[-1])] += 1
    rep_tops = {k for k, v in top_counts.items() if v >= 3}
    rep_bots = {k for k, v in bot_counts.items() if v >= 3}
    if not rep_tops and not rep_bots:
        return
    for p in pages:
        lines = p["raw_text"].splitlines()
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and re.sub(r"\d+", "#", lines[0].strip()) in rep_tops:
            lines.pop(0)
        if lines and re.sub(r"\d+", "#", lines[-1].strip()) in rep_bots:
            lines.pop()
        p["raw_text"] = "\n".join(lines)


def read_pdf_pages(path: Path) -> tuple[list[dict[str, Any]], str]:
    """Read PDF pages using fitz -> pdfplumber -> pdftotext cascade."""
    pages: list[dict[str, Any]] = []
    backend = "none"
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        backend = "fitz"
        for idx, page in enumerate(doc, start=1):
            table_items: list[tuple[float, float, float, float, str, str]] = []
            table_bboxes: list[tuple[float, float, float, float]] = []
            try:
                tf = page.find_tables()
                for tab in getattr(tf, "tables", []) or []:
                    md = _format_md_table(tab.extract() or [])
                    if md:
                        bbox = tuple(float(v) for v in tab.bbox[:4])
                        table_bboxes.append(bbox)  # type: ignore[arg-type]
                        table_items.append((bbox[0], bbox[1], bbox[2], bbox[3], md, "table"))
            except Exception:
                pass
            ordered_blocks = _order_fitz_items(page, table_items, table_bboxes)
            raw_text = "\n\n".join(x[0] for x in ordered_blocks) if ordered_blocks else (page.get_text("text") or "")
            pages.append({"page": idx, "raw_text": raw_text, "blocks": ordered_blocks})
        doc.close()
    except Exception:
        pages = []

    if not pages:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                backend = "pdfplumber"
                for idx, page in enumerate(pdf.pages, start=1):
                    blocks: list[tuple[str, str]] = []
                    raw_text = page.extract_text() or ""
                    for blk in re.split(r"\n\s*\n", raw_text):
                        if blk.strip():
                            blocks.append((blk.strip(), "text"))
                    for tbl in page.extract_tables() or []:
                        md = _format_md_table(tbl)
                        if md:
                            blocks.append((md, "table"))
                    pages.append({"page": idx, "raw_text": raw_text, "blocks": blocks})
        except Exception:
            pages = []

    if not pages:
        pdftotext_bin = shutil.which("pdftotext")
        if pdftotext_bin:
            try:
                res = subprocess.run([pdftotext_bin, "-layout", str(path), "-"], capture_output=True, text=True, timeout=30, check=False)
                if res.returncode == 0:
                    backend = "pdftotext"
                    chunks = res.stdout.split("\f")
                    if chunks and not chunks[-1].strip():
                        chunks.pop()
                    pages = [{"page": idx, "raw_text": ch, "blocks": []} for idx, ch in enumerate(chunks, start=1)]
            except Exception:
                pages = []

    _strip_running_headers_footers(pages)
    for p in pages:
        p["stats"] = _page_garble_stats(p["raw_text"])
    return pages, backend


def _clean_pdf_block(text: str) -> str:
    out_parts: list[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if out_parts and out_parts[-1].endswith("-") and re.match(r"^[a-z]", s):
            out_parts[-1] = out_parts[-1][:-1] + s
        elif out_parts and detect_lang_hint(out_parts[-1]) == "zh" and detect_lang_hint(s) == "zh":
            out_parts[-1] += s
        else:
            out_parts.append(s)
    return " ".join(out_parts) if detect_lang_hint(" ".join(out_parts)) != "zh" else "".join(out_parts)


def _is_heading_line(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 120:
        return False
    if MD_HEADING_RE.match(s):
        return True
    if re.match(r"^(?:\d+(?:\.\d+){0,3}|[IVX]+)\s+[A-Z][A-Za-z0-9\-:\s]{2,80}$", s) and not s.endswith("."):
        return True
    if s.lower() in {"abstract", "introduction", "related work", "method", "methods", "methodology", "experiments", "results", "discussion", "conclusion", "conclusions", "references", "acknowledgments", "acknowledgements", "appendix", "摘要", "引言", "相关工作", "方法", "实验", "结果", "讨论", "结论", "参考文献", "致谢"}:
        return True
    return bool(re.match(r"^第[一二三四五六七八九十\d]+[章节部分]\s+\S+", s))


def _is_caption_text(text: str) -> bool:
    return bool(re.match(r"^(?:Figure|Fig\.?|Table|Tab\.?|Algorithm|图|表|算法)\s*[A-Z]?\d+", text.strip(), re.IGNORECASE))


def _make_raw_unit(
    source_id: str,
    source_file: str,
    file_type: str,
    section: str,
    kind: str,
    text: str,
    page: int | None = None,
    line_start: int | None = None,
    line_end: int | None = None,
    level: int | None = None,
) -> dict[str, Any]:
    loc = f"p{page}" if page is not None else f"l{line_start or 0}-l{line_end or 0}"
    u: dict[str, Any] = {
        "unit_id": "",
        "loc_tag": loc,
        "source_id": source_id,
        "source_file": source_file,
        "file_type": file_type,
        "page": page,
        "line_start": line_start,
        "line_end": line_end,
        "section": section,
        "kind": kind,
        "text": text,
    }
    if level is not None:
        u["level"] = level
    return u


def read_pdf_units(path: Path, source_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    pages, backend = read_pdf_pages(path)
    unreadable_pages: list[dict[str, Any]] = []
    units: list[dict[str, Any]] = []
    current_section = "Front Matter"
    for pinfo in pages:
        pno, stats = pinfo["page"], pinfo["stats"]
        if stats["unreadable"]:
            unreadable_pages.append({"source_file": path.name, "page": pno, "reason": stats["reason"], "non_ws_chars": stats["non_ws_chars"], "garble_count": stats["garble_count"]})
            if stats["non_ws_chars"] == 0:
                continue
        blocks = pinfo["blocks"] if pinfo["blocks"] else [(b, "text") for b in re.split(r"\n\s*\n", pinfo["raw_text"])]
        for raw_blk, bkind in blocks:
            if bkind == "table":
                units.append(_make_raw_unit(source_id, path.name, "pdf", current_section, "table", raw_blk, page=pno))
                continue
            txt = _clean_pdf_block(raw_blk)
            if not txt:
                continue
            if _is_heading_line(txt):
                mh = MD_HEADING_RE.match(txt)
                lvl = len(mh.group(1)) if mh else 1
                clean_h = re.sub(r"^#+\s*", "", txt)[:120]
                current_section = clean_h
                units.append(_make_raw_unit(source_id, path.name, "pdf", current_section, "heading", clean_h, page=pno, level=lvl))
            elif _is_caption_text(txt):
                units.append(_make_raw_unit(source_id, path.name, "pdf", current_section, "caption", txt, page=pno))
            else:
                units.append(_make_raw_unit(source_id, path.name, "pdf", current_section, "paragraph", txt, page=pno))
    return units, unreadable_pages, backend


def read_markdown_or_txt_units(path: Path, source_id: str, ftype: str) -> list[dict[str, Any]]:
    lines = read_text_safe(path).splitlines()
    units: list[dict[str, Any]] = []
    current_section, i, n = "Document Start", 0, len(lines)
    while i < n:
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence, start_ln, buf = stripped[:3], i + 1, [lines[i]]
            i += 1
            while i < n:
                buf.append(lines[i])
                if lines[i].strip().startswith(fence):
                    i += 1
                    break
                i += 1
            units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "code", "\n".join(buf), line_start=start_ln, line_end=i))
            continue
        if "|" in stripped and not MD_HEADING_RE.match(stripped) and i + 1 < n and re.match(r"^\|?\s*:?-{2,}:?\s*(?:\||$)", lines[i + 1].strip()):
            start_ln, buf = i + 1, [lines[i]]
            i += 1
            while i < n and "|" in lines[i] and lines[i].strip() and not MD_HEADING_RE.match(lines[i].strip()):
                buf.append(lines[i])
                i += 1
            # Normalize rows without outer '|' so trans_check.table_rows matches uniformly
            norm_buf = [
                ln.strip() if ln.strip().startswith("|") and ln.strip().endswith("|") else "| " + ln.strip().strip("|") + " |"
                for ln in buf
            ]
            units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "table", "\n".join(norm_buf), line_start=start_ln, line_end=i))
            continue
        mh = MD_HEADING_RE.match(stripped)
        if mh or _is_heading_line(stripped):
            clean_h = (mh.group(2).strip() if mh else stripped)[:120]
            lvl = len(mh.group(1)) if mh else 1
            current_section = clean_h
            units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "heading", clean_h, line_start=i + 1, line_end=i + 1, level=lvl))
            i += 1
            continue
        start_ln, buf = i + 1, [lines[i].rstrip()]
        i += 1
        while i < n:
            ns = lines[i].strip()
            if not ns or ns.startswith("```") or ns.startswith("~~~") or MD_HEADING_RE.match(ns):
                break
            if "|" in ns and i + 1 < n and re.match(r"^\|?\s*:?-{2,}:?\s*(?:\||$)", lines[i + 1].strip()):
                break
            buf.append(lines[i].rstrip())
            i += 1
        text = "\n".join(buf).strip()
        kind = "caption" if _is_caption_text(text) else "paragraph"
        units.append(_make_raw_unit(source_id, path.name, ftype, current_section, kind, text, line_start=start_ln, line_end=i))
    return units


def _strip_tex_comment_line(line: str) -> str:
    out: list[str] = []
    escaped = False
    for ch in line:
        if escaped:
            out.append(ch)
            escaped = False
        elif ch == "\\":
            out.append(ch)
            escaped = True
        elif ch == "%":
            break
        else:
            out.append(ch)
    return "".join(out)


def read_latex_units(path: Path, source_id: str) -> list[dict[str, Any]]:
    raw_lines = read_text_safe(path).splitlines()
    units: list[dict[str, Any]] = []
    current_section, i, n = "Preamble / Title", 0, len(raw_lines)
    while i < n:
        clean_ln = _strip_tex_comment_line(raw_lines[i]).strip()
        if not clean_ln:
            i += 1
            continue
        msec = TEX_SEC_RE.search(clean_ln)
        if msec and len(clean_ln) < 180:
            current_section = msec.group(1).strip()[:120]
            units.append(_make_raw_unit(source_id, path.name, "tex", current_section, "heading", clean_ln, line_start=i + 1, line_end=i + 1, level=2 if "sub" in clean_ln else 1))
            i += 1
            continue
        mb = TEX_BEGIN_RE.match(clean_ln)
        if mb and mb.group(1) != "document":
            env, start_ln, buf = mb.group(1), i + 1, [clean_ln]
            bpat, epat = rf"\\begin\{{{re.escape(env)}\}}", rf"\\end\{{{re.escape(env)}\}}"
            depth = len(re.findall(bpat, clean_ln)) - len(re.findall(epat, clean_ln))
            i += 1
            while i < n and depth > 0:
                cl = _strip_tex_comment_line(raw_lines[i]).rstrip()
                buf.append(cl)
                depth += len(re.findall(bpat, cl)) - len(re.findall(epat, cl))
                i += 1
            text = "\n".join(x for x in buf if x.strip() or env in ("verbatim", "lstlisting"))
            kind = "paragraph"
            if env in ("equation", "equation*", "align", "align*", "gather", "gather*", "multline", "multline*"):
                kind = "equation"
            elif env in ("table", "table*", "tabular", "tabularx"):
                kind = "table"
            elif env in ("figure", "figure*"):
                kind = "caption"
            elif env in ("verbatim", "lstlisting", "minted"):
                kind = "code"
            elif env == "thebibliography":
                current_section = "References"
            elif env == "abstract":
                current_section = "Abstract"
            units.append(_make_raw_unit(source_id, path.name, "tex", current_section, kind, text, line_start=start_ln, line_end=i))
            continue
        if clean_ln in (r"\begin{document}", r"\end{document}"):
            i += 1
            continue
        start_ln, buf = i + 1, [clean_ln]
        i += 1
        while i < n:
            cl = _strip_tex_comment_line(raw_lines[i]).strip()
            if not cl or TEX_SEC_RE.search(cl) or TEX_BEGIN_RE.match(cl) or cl == r"\end{document}":
                break
            buf.append(cl)
            i += 1
        units.append(_make_raw_unit(source_id, path.name, "tex", current_section, "paragraph", "\n".join(buf), line_start=start_ln, line_end=i))
    return units


def read_docx_units(path: Path, source_id: str) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return units
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{w_ns}body")
    if body is None:
        return units
    current_section, idx = "Document Start", 0
    for child in body:
        if child.tag == f"{w_ns}p":
            idx += 1
            txt = "".join(t.text or "" for t in child.iter(f"{w_ns}t")).strip()
            if not txt:
                continue
            pstyle = ""
            ppr = child.find(f"{w_ns}pPr")
            ps = ppr.find(f"{w_ns}pStyle") if ppr is not None else None
            if ps is not None:
                pstyle = ps.attrib.get(f"{w_ns}val", "")
            is_h = "heading" in pstyle.lower() or _is_heading_line(txt)
            kind = "heading" if is_h else ("caption" if _is_caption_text(txt) else "paragraph")
            if is_h:
                current_section = txt[:120]
            units.append(_make_raw_unit(source_id, path.name, "docx", current_section, kind, txt, line_start=idx, line_end=idx, level=1 if is_h else None))
        elif child.tag == f"{w_ns}tbl":
            idx += 1
            rows = []
            for tr in child.findall(f"{w_ns}tr"):
                cells = [" ".join(x for x in ("".join(t.text or "" for t in p.iter(f"{w_ns}t")).strip() for p in tc.findall(f"{w_ns}p")) if x) for tc in tr.findall(f"{w_ns}tc")]
                if cells:
                    rows.append(cells)
            md = _format_md_table(rows)
            if md:
                units.append(_make_raw_unit(source_id, path.name, "docx", current_section, "table", md, line_start=idx, line_end=idx))
    return units


class _SimpleHTMLDocParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, str, int]] = []
        self._skip_depth = 0
        self._tag_stack: list[str] = []
        self._buf: list[str] = []
        self._in_table = False
        self._rows: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cell_buf: list[str] = []
        self._in_cell = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "table":
            self._flush_text()
            self._in_table, self._rows = True, []
        elif self._in_table and t == "tr":
            self._cur_row = []
        elif self._in_table and t in ("td", "th"):
            self._in_cell, self._cell_buf = True, []
        elif not self._in_table and t in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "figcaption", "pre"):
            self._flush_text()
            self._tag_stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript") and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if self._in_table and t in ("td", "th") and self._in_cell:
            self._cur_row.append(re.sub(r"\s+", " ", "".join(self._cell_buf)).strip())
            self._in_cell = False
        elif self._in_table and t == "tr":
            if self._cur_row:
                self._rows.append(self._cur_row)
        elif self._in_table and t == "table":
            md = _format_md_table(self._rows)
            if md:
                self.items.append(("table", md, 0))
            self._in_table, self._rows = False, []
        elif not self._in_table and self._tag_stack and self._tag_stack[-1] == t:
            self._flush_text(t)
            self._tag_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_cell:
            self._cell_buf.append(data)
        elif self._tag_stack:
            self._buf.append(data)

    def _flush_text(self, tag: str = "") -> None:
        txt = "".join(self._buf).strip()
        self._buf.clear()
        if not txt:
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.items.append(("heading", re.sub(r"\s+", " ", txt), int(tag[1])))
        elif tag == "figcaption":
            self.items.append(("caption", re.sub(r"\s+", " ", txt), 0))
        elif tag == "pre":
            self.items.append(("code", f"```\n{txt}\n```", 0))
        else:
            self.items.append(("paragraph", re.sub(r"\s+", " ", txt), 0))


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def read_html_or_xml_units(path: Path, source_id: str, ftype: str) -> list[dict[str, Any]]:
    raw = read_text_safe(path)
    units: list[dict[str, Any]] = []
    if ftype in ("xml", "nxml") and ("<article" in raw[:800].lower() or "<jats:" in raw[:800].lower() or "<front>" in raw[:1200].lower()):
        try:
            root = ET.fromstring(raw)
            current_section = "Front Matter"
            idx = 0

            def _txt(el: ET.Element) -> str:
                return re.sub(r"\s+", " ", "".join(el.itertext())).strip()

            def _walk_jats(el: ET.Element) -> None:
                nonlocal current_section, idx
                lt = _local_tag(el.tag)
                if lt in ("article-title", "title"):
                    t = _txt(el)
                    if t:
                        idx += 1
                        current_section = t[:120]
                        units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "heading", t, line_start=idx, line_end=idx, level=1 if lt == "article-title" else 2))
                    return
                if lt == "abstract":
                    current_section = "Abstract"
                    for ch in el:
                        _walk_jats(ch)
                    return
                if lt == "ref-list":
                    current_section = "References"
                    for ref in el:
                        if _local_tag(ref.tag) == "ref":
                            rt = _txt(ref)
                            if rt:
                                idx += 1
                                units.append(_make_raw_unit(source_id, path.name, ftype, "References", "paragraph", rt, line_start=idx, line_end=idx))
                    return
                if lt == "table":
                    rows = []
                    for tr in el.iter():
                        if _local_tag(tr.tag) == "tr":
                            row = [_txt(c) for c in tr if _local_tag(c.tag) in ("th", "td")]
                            if row:
                                rows.append(row)
                    md = _format_md_table(rows)
                    if md:
                        idx += 1
                        units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "table", md, line_start=idx, line_end=idx))
                    return
                if lt == "caption":
                    t = _txt(el)
                    if t:
                        idx += 1
                        units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "caption", t, line_start=idx, line_end=idx))
                    return
                if lt == "p":
                    t = _txt(el)
                    if t:
                        idx += 1
                        kind = "caption" if _is_caption_text(t) else "paragraph"
                        units.append(_make_raw_unit(source_id, path.name, ftype, current_section, kind, t, line_start=idx, line_end=idx))
                    return
                for ch in el:
                    _walk_jats(ch)

            _walk_jats(root)
            if units:
                return units
        except ET.ParseError:
            pass

    parser = _SimpleHTMLDocParser()
    parser.feed(raw)
    parser.close()
    current_section = "Document Start"
    for idx, (kind, text, lvl) in enumerate(parser.items, start=1):
        if kind == "heading":
            current_section = text[:120]
            units.append(_make_raw_unit(source_id, path.name, ftype, current_section, "heading", text, line_start=idx, line_end=idx, level=lvl))
        else:
            k = "caption" if (kind == "paragraph" and _is_caption_text(text)) else kind
            units.append(_make_raw_unit(source_id, path.name, ftype, current_section, k, text, line_start=idx, line_end=idx))
    return units


def normalize_fig_table_kind(raw_kind: str) -> str:
    k = raw_kind.lower().rstrip(".")
    if k in ("fig", "figs", "figure", "figures", "图"):
        return "fig"
    if k in ("tab", "tabs", "table", "tables", "表"):
        return "table"
    if k in ("eq", "eqs", "equation", "equations", "公式", "式"):
        return "eq"
    if k in ("alg", "algs", "algorithm", "algorithms", "算法"):
        return "alg"
    if k in ("app", "apps", "appendix", "附录"):
        return "app"
    return "sec"


def extract_anchors(text: str) -> dict[str, Any]:
    """Extract conserved anchors (numbers, formulas, citations, fig/table refs, URLs, cues)."""
    code_blocks = [m.group(0) for m in CODE_SPAN_RE.finditer(text)]
    prose = CODE_SPAN_RE.sub(" ", text)
    formulas = [m.group(0).strip() for m in TEX_MATH_ENV_RE.finditer(prose)]
    for m in INLINE_MATH_RE.finditer(prose):
        if any(g is not None and g.strip() for g in m.groups()):
            formulas.append(m.group(0).strip())

    no_math = INLINE_MATH_RE.sub(" ", TEX_MATH_ENV_RE.sub(" ", prose))
    citations: list[str] = []
    for m in TEX_CITE_RE.finditer(no_math):
        citations.extend(f"tex:{k.strip()}" for k in m.group(1).split(",") if k.strip())
    for m in NUMERIC_CITE_RE.finditer(no_math):
        for p in (x.strip() for x in re.split(r"[,;]", m.group(1).strip()) if x.strip()):
            rm = re.match(r"^(\d+)\s*[-–]\s*(\d+)$", p)
            if rm and int(rm.group(1)) <= int(rm.group(2)) <= int(rm.group(1)) + 20:
                citations.extend(f"[{x}]" for x in range(int(rm.group(1)), int(rm.group(2)) + 1))
            else:
                citations.extend(f"[{num}]" for num in re.findall(r"\d+", p))
    for m in AUTHOR_YEAR_CITE_RE.finditer(no_math):
        citations.append(m.group(1).strip())

    fig_table_refs: list[dict[str, str]] = []
    seen_ft: set[tuple[str, str]] = set()
    for m in FIG_TABLE_REF_RE.finditer(no_math):
        kind = normalize_fig_table_kind(m.group(1) or m.group(3) or "")
        num = (m.group(2) or m.group(4) or "").strip()
        if num and (kind, num) not in seen_ft:
            seen_ft.add((kind, num))
            fig_table_refs.append({"kind": kind, "number": num, "raw": m.group(0).strip()})

    urls_dois = [m.group(0).rstrip(".,;:") for m in URL_DOI_RE.finditer(text)]
    no_cites = NUMERIC_CITE_RE.sub(" ", URL_DOI_RE.sub(" ", no_math))
    numbers_and_units = [f"p{m.group(1)}{m.group(2)}" for m in P_VALUE_RE.finditer(no_cites)]
    numbers_and_units.extend(f"{m.group(1).replace(',', '')}{m.group(2) or ''}" for m in NUM_UNIT_RE.finditer(no_cites))
    neg_cues = [m.group(0) for m in EN_NEGATION_RE.finditer(no_cites)] + [m.group(0) for m in ZH_NEGATION_RE.finditer(no_cites)]
    no_may_month = mod_trans_check.MONTH_MAY.sub(" ", no_cites)
    hedge_cues = [m.group(0) for m in EN_HEDGE_RE.finditer(no_may_month)] + [m.group(0) for m in ZH_HEDGE_RE.finditer(no_may_month)]

    return {
        "numbers_and_units": list(dict.fromkeys(numbers_and_units))[:40],
        "formulas": formulas[:25],
        "citations": list(dict.fromkeys(citations))[:30],
        "fig_table_refs": fig_table_refs[:20],
        "urls_dois": list(dict.fromkeys(urls_dois))[:15],
        "code_blocks": code_blocks[:15],
        "negation_cues": list(dict.fromkeys(neg_cues))[:15],
        "hedging_cues": list(dict.fromkeys(hedge_cues))[:15],
    }


def _build_candidate_terms(segments: list[dict[str, Any]], glossary_terms: list[dict[str, Any]], task_hints: list[dict[str, str]]) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}

    def _add(src: str, category: str, count: int, keep_orig: bool = False, suggested: str = "", abbr: str | None = None, first_seg: str = "") -> None:
        key = src.lower()
        if key not in candidates:
            candidates[key] = {"term": src, "category": category, "keep_original": keep_orig, "suggested_target": suggested, "abbr": abbr, "count": count, "first_seg": first_seg}
        else:
            candidates[key]["count"] = max(candidates[key]["count"], count)
            if suggested and not candidates[key]["suggested_target"]:
                candidates[key]["suggested_target"] = suggested

    for h in task_hints:
        _add(h["source"], "task_specified", 1, keep_orig=False, suggested=h["target"])
    for g in glossary_terms:
        cat = "acronym_definition" if g.get("abbr") else "glossary_candidate"
        _add(g["src"], cat, g.get("count", 1), keep_orig=False, abbr=g.get("abbr"), first_seg=g.get("first_seg", ""))
    for seg in segments:
        if not seg.get("translate", True) or seg.get("kind") in ("code", "equation"):
            continue
        for m in KEEP_TOKEN_RE.finditer(seg["text"]):
            tok = m.group(0).strip()
            if len(tok) >= 3:
                _add(tok, "keep_original_entity", 1, keep_orig=True, suggested=tok, first_seg=seg["seg_id"])

    rank = {"task_specified": 0, "acronym_definition": 1, "glossary_candidate": 2, "keep_original_entity": 3}
    return sorted(candidates.values(), key=lambda x: (rank.get(x["category"], 9), -x["count"], x["term"].lower()))[:60]


def discover_source_files(input_dir: Path) -> list[Path]:
    if not input_dir.exists():
        return []
    out: list[Path] = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(input_dir).parts):
            continue
        if p.name.lower() in SKIP_INPUT_FILES and p.parent == input_dir:
            continue
        if p.suffix.lower() in SUPPORTED_EXTS:
            out.append(p)
    return out


def extract_workspace(
    input_dir: Path,
    work_dir: Path,
    output_dir: Path,
    sections_filter: list[str] | None = None,
    max_words: int = 1400,
    translate_references: bool | None = None,
    max_workbench_chars: int = 48000,
    write_files: bool = True,
) -> dict[str, Any]:
    """Run read-only extraction and write ONLY under work_dir when write_files=True."""
    if write_files:
        work_dir.mkdir(parents=True, exist_ok=True)
    case_data: dict[str, Any] = {}
    case_error = ""
    if (input_dir / "case.json").exists():
        try:
            loaded = json.loads(read_text_safe(input_dir / "case.json"))
            if isinstance(loaded, dict):
                case_data = loaded
            else:
                case_error = "case.json root is not an object"
        except Exception as exc:
            case_error = f"case.json parse error: {exc}"

    task_text = read_text_safe(input_dir / "task.md") if (input_dir / "task.md").exists() else ""
    contract = parse_case_contract(case_data)
    task_meta = parse_task_md(task_text)
    do_refs = task_meta["translate_references"] if translate_references is None else translate_references

    all_units: list[dict[str, Any]] = []
    unreadable_pages: list[dict[str, Any]] = []
    file_manifests: list[dict[str, Any]] = []

    for s_idx, fpath in enumerate(discover_source_files(input_dir), start=1):
        sid, ext, backend, units = f"S{s_idx}", fpath.suffix.lower(), "stdlib", []
        if ext == ".pdf":
            units, bad_pages, backend = read_pdf_units(fpath, sid)
            unreadable_pages.extend(bad_pages)
        elif ext in (".md", ".markdown", ".txt"):
            units = read_markdown_or_txt_units(fpath, sid, ext.lstrip("."))
        elif ext in (".tex", ".latex"):
            units = read_latex_units(fpath, sid)
        elif ext == ".docx":
            units = read_docx_units(fpath, sid)
        elif ext in (".html", ".htm", ".xml", ".nxml"):
            units = read_html_or_xml_units(fpath, sid, ext.lstrip("."))
        file_manifests.append({
            "source_id": sid,
            "file": str(fpath.relative_to(input_dir)),
            "file_type": ext.lstrip("."),
            "bytes": fpath.stat().st_size,
            "sha256": sha256_file(fpath),
            "backend": backend,
            "raw_units": len(units),
        })
        all_units.extend(units)

    for order_idx, u in enumerate(all_units, start=1):
        u["order"] = order_idx
        u["unit_id"] = f"{u['source_id']}-u{order_idx:04d}-{u['loc_tag']}"

    if write_files:
        (work_dir / "units.jsonl").write_text(
            "\n".join(json.dumps(u, ensure_ascii=False) for u in all_units) + ("\n" if all_units else ""),
            encoding="utf-8",
        )

    selected_units = list(all_units)
    section_filter_warning = ""
    active_filters = [s.lower() for s in (sections_filter or task_meta["section_scope"]) if s]
    if active_filters:
        selectors = [" ".join(k.split()).casefold() for k in active_filters]
        included_ids = {u["unit_id"] for u in mod_segment.section_units(all_units, selectors)}
        if included_ids:
            selected_units = [u for u in all_units if u["unit_id"] in included_ids]
            do_refs = do_refs or any(mod_segment.REFERENCES.match(k) for k in selectors)
        else:
            section_filter_warning = f"Section filter {active_filters} matched 0 units; kept all units as fallback."

    segments = mod_segment.build_segments(selected_units, merge=True, translate_references=do_refs)
    batches = mod_segment.make_batches(segments, max_words)
    unit_by_id = {u["unit_id"]: u for u in all_units}

    # Mask placeholders via mask.py engine
    masked_obj = mod_mask.mask(segments)
    masked_map = {m["seg_id"]: m["masked_text"] for m in masked_obj["segments"]}

    # Extract candidate terms via glossary.py engine
    raw_terms = mod_glossary.extract_terms(segments, top=60)
    candidate_terms = _build_candidate_terms(segments, raw_terms, task_meta["glossary_hints"])

    # Enrich segments with page ranges, cross-page flag, table shape, and anchors
    enriched_segments: list[dict[str, Any]] = []
    tables_summary: list[dict[str, Any]] = []
    for seg in segments:
        sid = seg["seg_id"]
        src_units = [unit_by_id[uid] for uid in seg["unit_ids"] if uid in unit_by_id]
        pages = [u["page"] for u in src_units if u.get("page") is not None]
        p_start, p_end = (min(pages), max(pages)) if pages else (seg.get("page"), seg.get("page"))
        l_starts = [u["line_start"] for u in src_units if u.get("line_start") is not None]
        l_ends = [u["line_end"] for u in src_units if u.get("line_end") is not None]
        cross_page = bool(len(seg["unit_ids"]) > 1 and p_start is not None and p_end is not None and p_start != p_end)
        anchors = extract_anchors(seg["text"])
        trows = mod_trans_check.table_rows(seg["text"])
        risk_flags = [flag for cond, flag in (
            (cross_page, "cross_page_merged"),
            (len(seg["unit_ids"]) > 1 and not cross_page, "merged_units"),
            (anchors["negation_cues"], "has_negation"),
            (anchors["hedging_cues"], "has_hedging"),
            (anchors["formulas"], "has_formulas"),
            (bool(trows), "table_preserve_structure"),
        ) if cond]
        if trows:
            tables_summary.append({
                "seg_id": sid,
                "page": p_start,
                "section": seg.get("section") or "",
                "rows": len(trows),
                "cols": max(len(r) for r in trows),
                "preview": seg["text"],
            })
        enriched_segments.append({
            **seg,
            "pid": sid,
            "source_file": src_units[0]["source_file"] if src_units else "",
            "file_type": src_units[0]["file_type"] if src_units else "",
            "page_start": p_start,
            "page_end": p_end,
            "line_start": min(l_starts) if l_starts else None,
            "line_end": max(l_ends) if l_ends else None,
            "cross_page_continuation": cross_page,
            "in_scope": seg["translate"],
            "masked_text": masked_map.get(sid, seg["text"]),
            "lang_hint": detect_lang_hint(seg["text"]),
            "anchors": anchors,
            "risk_flags": risk_flags,
        })

    seg_counts = {
        "segments": len(segments),
        "batches": len(batches),
        "translatable": sum(1 for s in segments if s["translate"]),
        "references_kept": sum(1 for s in segments if s.get("keep_reason") == "references"),
        "sentences": sum(len(s["sentences"]) for s in segments),
        "oversize_batches": sum(1 for b in batches if b["words"] > max_words),
    }

    contract_summary = {
        "schema_version": "r03.contract_summary.v2.1",
        "paths": {"input_dir": str(input_dir), "work_dir": str(work_dir), "output_dir": str(output_dir)},
        "case_parse_error": case_error,
        "contract": contract,
        "task": task_meta,
    }
    if write_files:
        (work_dir / "segments.json").write_text(json.dumps({"segments": segments, "batches": batches, "counts": seg_counts}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (work_dir / "masked.json").write_text(json.dumps(masked_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (work_dir / "terms.json").write_text(json.dumps(raw_terms, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (work_dir / "contract_summary.json").write_text(json.dumps(contract_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    anchor_totals = {k: sum(len(s["anchors"][k]) for s in enriched_segments if s["in_scope"]) for k in ("numbers_and_units", "formulas", "citations", "fig_table_refs", "urls_dois")}
    trans_index = {
        "schema_version": "r03.trans_index.v2.1",
        "paths": contract_summary["paths"],
        "case_parse_error": case_error,
        "section_filter_warning": section_filter_warning,
        "contract": contract,
        "task": task_meta,
        "source_files": file_manifests,
        "unreadable_pages": unreadable_pages,
        "stats": {
            "total_paragraphs": len(enriched_segments),
            "in_scope_paragraphs": seg_counts["translatable"],
            "skipped_paragraphs": len(enriched_segments) - seg_counts["translatable"],
            "cross_page_merges": sum(1 for s in enriched_segments if s["cross_page_continuation"]),
            "mask_placeholders": len(masked_obj["map"]),
            "tables_count": len(tables_summary),
            "anchor_totals": anchor_totals,
            "batch_count": len(batches),
        },
        "mask_map": masked_obj["map"],
        "tables": tables_summary,
        "candidate_terms": candidate_terms,
        "batches": batches,
        "paragraphs": enriched_segments,
    }
    if write_files:
        (work_dir / "trans_index.json").write_text(json.dumps(trans_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (work_dir / "tables_and_terms.md").write_text(render_tables_and_terms_md(trans_index), encoding="utf-8")
        (work_dir / "trans_workbench.md").write_text(render_workbench_md(trans_index, max_chars=max_workbench_chars), encoding="utf-8")
    return trans_index


def render_tables_and_terms_md(index_obj: dict[str, Any]) -> str:
    lines = [
        "# 原文表格与候选术语汇总 (tables_and_terms)",
        "",
        "## 一、待锁定候选术语表（先锁译名再翻译）",
        "| 候选术语 / 原文 | 类别 | 原样保留 | 频次 | 首现段 | 建议/任务指定译名 |",
        "|---|---|---|---:|---|---|",
    ]
    for ct in index_obj["candidate_terms"]:
        lines.append(
            f"| {ct['term'].replace('|', '/')} | {ct['category']} | {'是' if ct['keep_original'] else '否'} | {ct['count']} | {ct.get('first_seg') or '-'} | {ct.get('suggested_target') or ''} |"
        )
    lines.extend(["", "## 二、原文表格清单（译文须保持相同行列数，数字与 `—`/缺失值原样保留）"])
    if not index_obj["tables"]:
        lines.append("_未检测到 Markdown 管道表格。_")
    else:
        for tbl in index_obj["tables"]:
            loc = f"p.{tbl['page']}" if tbl["page"] is not None else "正文"
            lines.extend([
                f"### {tbl['seg_id']} ({loc} | {tbl['section'] or '-'} | {tbl['rows']}行×{tbl['cols']}列)",
                tbl["preview"],
                "",
            ])
    return "\n".join(lines) + "\n"


def render_workbench_md(index_obj: dict[str, Any], max_chars: int = 48000) -> str:
    c, t, st = index_obj["contract"], index_obj["task"], index_obj["stats"]
    lines = [
        "# r03 科研文献翻译工作台 (trans_workbench)",
        "",
        "## 1. 运行时契约与早落盘提醒",
        f"- `case_id`: `{c['case_id'] or '(none)'}` | 语向: `{t['direction']}` | 模式: `{t['mode']}` | 翻译参考文献: `{t['translate_references']}`",
        f"- 必填顶层字段: {', '.join(f'`{f}`' for f in c['required_fields']) or '(未检测到)'}",
        f"- 文件交付字段: {', '.join(f'`{f}`' for f in c['file_fields']) or '(无)'} | 内联候选字段: {', '.join(f'`{f}`' for f in c['inline_text_candidates']) or '(无)'}",
        f"- `status` 允许枚举: `{c['status_enum'] or '(未限制)'}` | **enum 锁定 success**: `{c['status_enum_locked_success']}`",
        f"- `task.md` 提及文件名: {', '.join(f'`{f}`' for f in t['explicit_files']) or '(无)'}",
        "- **下一步常用命令**：",
        "  - 展开单批：`PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/batch.py --segments $WORK/segments.json --masked $WORK/masked.json --glossary $WORK/glossary.json --batch B01`",
        "  - 合并还原核查：`PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/trans_extract.py --assemble --work $WORK`",
        "",
        "## 2. 语料统计与风险告警",
        f"- 段落数: 待译 {st['in_scope_paragraphs']} / 总计 {st['total_paragraphs']}（跨页合并: {st['cross_page_merges']}，批次数: {st['batch_count']}，占位掩码: {st['mask_placeholders']}，表格: {st['tables_count']}）",
        f"- 锚点统计: 数值={st['anchor_totals']['numbers_and_units']}, 公式={st['anchor_totals']['formulas']}, 引文={st['anchor_totals']['citations']}, 图表引用={st['anchor_totals']['fig_table_refs']}, URL/DOI={st['anchor_totals']['urls_dois']}",
    ]
    if index_obj["unreadable_pages"]:
        lines.append("- **不可读/扫描页（须如实写入 `uncertainty`）**：")
        for up in index_obj["unreadable_pages"]:
            lines.append(f"  - `{up['source_file']}` p.{up['page']}: {up['reason']} (chars={up['non_ws_chars']})")
    lines.extend(["", "## 3. 批次分配与掩码段落正文"])
    seg_by_id = {p["pid"]: p for p in index_obj["paragraphs"]}
    cur_len = sum(len(x) + 1 for x in lines)
    truncated = False
    for b in index_obj["batches"]:
        b_hdr = f"### 批次 {b['batch_id']}（{len(b['seg_ids'])} 段，约 {b['words']} 词）"
        lines.append(b_hdr)
        cur_len += len(b_hdr) + 1
        for pid in b["seg_ids"]:
            p = seg_by_id[pid]
            loc = f"p.{p['page_start']}" + (f"-{p['page_end']}" if p["page_end"] and p["page_end"] != p["page_start"] else "") if p["page_start"] else f"L{p['line_start']}"
            flags = f" [{', '.join(p['risk_flags'])}]" if p["risk_flags"] else ""
            scope = "" if p["in_scope"] else " (OUT_OF_SCOPE/KEEP_ORIG)"
            block = [f"#### {pid} ({p['source_file']} {loc} | {p['section']} | {p['kind']}{scope}){flags}", p["masked_text"], ""]
            add_len = sum(len(x) + 1 for x in block)
            if cur_len + add_len > max_chars:
                lines.append(f"\n> 工作台已在 {max_chars} 字符处截断；完整段落请读 `$WORK/trans_index.json` 或运行 `/skills/weekly-skill/scripts/batch.py --segments $WORK/segments.json --masked $WORK/masked.json --batch {b['batch_id']}`。\n")
                truncated = True
                break
            lines.extend(block)
            cur_len += add_len
        if truncated:
            break
    return "\n".join(lines)


def run_assemble_pipeline(
    work_dir: Path,
    translations_path: Path | None = None,
    glossary_path: Path | None = None,
    out_md_path: Path | None = None,
) -> dict[str, Any]:
    """Merge trans_B*.json (or translations_path), unmask, assemble bilingual MD/JSON, and run trans_check."""
    seg_path = work_dir / "segments.json"
    masked_path = work_dir / "masked.json"
    if not seg_path.is_file() or not masked_path.is_file():
        raise FileNotFoundError(f"Missing segments.json or masked.json in {work_dir}")

    if translations_path is None:
        merged_trans: dict[str, str] = {}
        for bf in sorted(work_dir.glob("trans_B*.json")):
            data = json.loads(read_text_safe(bf))
            if isinstance(data, dict):
                for k, v in data.items():
                    merged_trans[str(k)] = "" if v is None else str(v)
        if not merged_trans:
            raise FileNotFoundError(f"No trans_B*.json found in {work_dir} and --translations not provided")
        translations_path = work_dir / "translations_merged.json"
        translations_path.write_text(json.dumps(merged_trans, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    raw_trans = mod_mask.read_translations(translations_path)
    masked_data = json.loads(read_text_safe(masked_path))
    unmasked_trans, mask_issues = mod_mask.unmask(raw_trans, masked_data)
    unmasked_path = work_dir / "unmasked.json"
    unmasked_path.write_text(json.dumps(unmasked_trans, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    checks_dir = work_dir / "checks"
    checks_dir.mkdir(parents=True, exist_ok=True)
    mask_report_path = checks_dir / "mask.json"
    mod_mask.write_report(
        mask_report_path,
        "mask",
        {
            "segments": len(unmasked_trans),
            "missing": sum(1 for i in mask_issues if i["code"] == "PLACEHOLDER_MISSING"),
            "unexpected": sum(1 for i in mask_issues if i["code"] == "PLACEHOLDER_UNEXPECTED"),
        },
        mask_issues,
    )

    out_md = out_md_path or (work_dir / "bilingual_assembled.md")
    if out_md.name == "result.json":
        raise ValueError("--out-md cannot overwrite result.json")
    out_json = work_dir / "alignment.json"
    cmd_asm = [
        sys.executable, str(Path(_THIS_DIR) / "assemble.py"),
        "--segments", str(seg_path),
        "--translations", str(unmasked_path),
        "--out-md", str(out_md),
        "--out-json", str(out_json),
    ]
    g_file = glossary_path if (glossary_path and glossary_path.is_file()) else (work_dir / "glossary.json" if (work_dir / "glossary.json").is_file() else None)
    if g_file is not None:
        cmd_asm.extend(["--glossary", str(g_file)])
    no_bc_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(cmd_asm, check=True, capture_output=True, text=True, env=no_bc_env)

    tc_report = checks_dir / "trans_check.json"
    cmd_tc = [
        sys.executable, str(Path(_THIS_DIR) / "trans_check.py"),
        "--segments", str(seg_path),
        "--translations", str(unmasked_path),
        "--report", str(tc_report),
    ]
    if g_file is not None:
        cmd_tc.extend(["--glossary", str(g_file)])
    subprocess.run(cmd_tc, check=True, capture_output=True, text=True, env=no_bc_env)

    mask_rep_obj = json.loads(read_text_safe(mask_report_path))
    tc_rep_obj = json.loads(read_text_safe(tc_report))
    return {
        "ok": bool(mask_rep_obj.get("ok", False)) and bool(tc_rep_obj.get("ok", False)),
        "mode": "assemble",
        "unmasked_json": str(unmasked_path),
        "alignment_json": str(out_json),
        "out_md": str(out_md),
        "mask_report": str(mask_report_path),
        "trans_check_report": str(tc_report),
        "mask_ok": bool(mask_rep_obj.get("ok", False)),
        "trans_check_ok": bool(tc_rep_obj.get("ok", False)),
        "mask_issues": len(mask_issues),
        "trans_check_issues": len(tc_rep_obj.get("issues", [])),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only literature extraction & assemble helper for r03 v2.1.0.")
    parser.add_argument("--input", default=os.getenv("CASE_INPUT_DIR", "/input"), help="Input directory.")
    parser.add_argument("--work", default=os.getenv("CASE_WORK_DIR", "/app/work"), help="Working directory.")
    parser.add_argument("--output", default=os.getenv("CASE_OUTPUT_DIR", "/app/output"), help="Output directory (never modified by extract).")
    parser.add_argument("--sections", default="", help="Optional comma-separated section filter.")
    parser.add_argument("--max-words", type=int, default=1400, help="Target max words per batch.")
    parser.add_argument("--translate-references", action="store_true", help="Include References section for translation.")
    parser.add_argument("--max-workbench-chars", type=int, default=48000, help="Max chars for trans_workbench.md.")
    parser.add_argument("--assemble", action="store_true", help="Unmask + assemble bilingual MD/JSON + run trans_check in $WORK.")
    parser.add_argument("--translations", default="", help="Optional translations JSON path for --assemble.")
    parser.add_argument("--glossary", default="", help="Optional glossary JSON path for --assemble.")
    parser.add_argument("--out-md", default="", help="Optional assembled Markdown path (defaults to $WORK/bilingual_assembled.md).")
    args = parser.parse_args(argv)

    work_dir = Path(args.work)
    if args.assemble:
        res = run_assemble_pipeline(
            work_dir=work_dir,
            translations_path=Path(args.translations) if args.translations else None,
            glossary_path=Path(args.glossary) if args.glossary else None,
            out_md_path=Path(args.out_md) if args.out_md else None,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0

    sec_filter = [s.strip() for s in args.sections.split(",") if s.strip()] if args.sections else None
    index_obj = extract_workspace(
        input_dir=Path(args.input),
        work_dir=work_dir,
        output_dir=Path(args.output),
        sections_filter=sec_filter,
        max_words=args.max_words,
        translate_references=True if args.translate_references else None,
        max_workbench_chars=args.max_workbench_chars,
    )
    st = index_obj["stats"]
    print(json.dumps({
        "ok": True,
        "case_id": index_obj["contract"]["case_id"],
        "direction": index_obj["task"]["direction"],
        "mode": index_obj["task"]["mode"],
        "status_enum_locked_success": index_obj["contract"]["status_enum_locked_success"],
        "in_scope_paragraphs": st["in_scope_paragraphs"],
        "total_paragraphs": st["total_paragraphs"],
        "mask_placeholders": st["mask_placeholders"],
        "tables_count": st["tables_count"],
        "unreadable_pages": len(index_obj["unreadable_pages"]),
        "candidate_terms": len(index_obj["candidate_terms"]),
        "batches": st["batch_count"],
        "work_files": ["contract_summary.json", "trans_index.json", "trans_workbench.md", "tables_and_terms.md", "units.jsonl", "segments.json", "masked.json", "terms.json"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
