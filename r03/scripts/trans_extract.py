#!/usr/bin/env python3
"""Read-only scientific literature extractor, segmenter, and anchor miner for r03 v2.

Scans $INPUT (case.json, task.md, PDF/MD/TXT/TeX/DOCX), segments source text into
stable paragraph IDs (P001..PNNN) with cross-page continuation merging, extracts
fidelity anchors and candidate terminology, and writes ONLY:
  - $WORK/trans_index.json
  - $WORK/trans_workbench.md

Strictly read-only on $INPUT and $OUTPUT (never creates or modifies result.json).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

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
SUPPORTED_EXTS: frozenset[str] = frozenset({".pdf", ".md", ".markdown", ".txt", ".tex", ".latex", ".docx"})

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

ACRONYM_DEF_RE = re.compile(r"\b([A-Z]?[a-z][A-Za-z\-]+(?:\s+[A-Za-z\-]+){1,5})\s*\(([A-Z][A-Z0-9\-/]{1,12})\)")
KEEP_TOKEN_RE = re.compile(
    r"\b(?:[A-Z][a-zA-Z0-9]*[-_][A-Za-z0-9.\-]+|[A-Z]{2,}[0-9]+[A-Za-z0-9\-]*|(?:RoBERTa|BERT|GPT-\d+[a-z]*|LLaMA[-\d]*|Qwen[-\d.]*|Claude|Gemini|ResNet[-\d]*|Transformer|ViT|CLIP|BLIP|T5|BART|LoRA|QLoRA|AdamW|ImageNet|CIFAR-\d+|GLUE|SQuAD|BLEU(?:-\d+)?|ROUGE(?:-[L12])?|BERTScore|AUC|AUROC|RMSE|MAE|MSE|F1(?:-score)?|p95|p99))\b"
)
EN_PHRASE_STOP = frozenset({
    "the", "a", "an", "and", "or", "of", "in", "on", "for", "to", "with", "by", "from", "as", "at",
    "that", "this", "these", "those", "which", "we", "our", "they", "their", "it", "its", "is", "are",
    "was", "were", "be", "been", "has", "have", "had", "can", "could", "may", "might", "will", "would",
    "such", "more", "most", "other", "than", "into", "over", "between", "under", "section", "table",
    "figure", "fig", "eq", "equation", "however", "therefore", "moreover", "furthermore", "although",
    "while", "where", "when", "during",
})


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
            return raw.decode(enc)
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


def _make_unit(
    source_file: str,
    file_type: str,
    section: str,
    unit_type: str,
    text: str,
    page: int | None = None,
    line_start: int | None = None,
    line_end: int | None = None,
) -> dict[str, Any]:
    return {
        "source_file": source_file,
        "file_type": file_type,
        "section": section,
        "unit_type": unit_type,
        "page_start": page,
        "page_end": page,
        "line_start": line_start,
        "line_end": line_end,
        "cross_page_continuation": False,
        "continuation_note": "",
        "text": text,
    }


def _infer_is_file_field(name: str, spec: dict[str, Any]) -> bool:
    lname, desc, ftype = name.lower(), str(spec.get("description", "")).lower(), str(spec.get("type", "")).lower()
    if ftype not in ("", "string", "str", "any"):
        return False
    if any(t in lname for t in ("file", "path", "doc", "markdown", "md_path", "output_file", "translation_file", "bilingual_file", "deliverable", "artifact")):
        return True
    return any(ext in desc for ext in (".md", ".txt", ".tex", ".json", ".docx", "file path", "deliverable"))


def _walk_contract_dict(raw: Any, fields: dict[str, dict[str, Any]], required: set[str], nested_schemas: dict[str, Any]) -> None:
    if not isinstance(raw, dict):
        return
    for wk in ("output_contract", "contract", "output_schema", "result_schema", "schema", "json_schema"):
        if isinstance(raw.get(wk), dict):
            _walk_contract_dict(raw[wk], fields, required, nested_schemas)
    for item in raw.get("allOf", []) if isinstance(raw.get("allOf"), list) else []:
        _walk_contract_dict(item, fields, required, nested_schemas)
    for r in raw.get("required", []) if isinstance(raw.get("required"), list) else []:
        if isinstance(r, str) and r not in META_CONTRACT_KEYS:
            required.add(r)
    if isinstance(raw.get("properties"), dict):
        for k, v in raw["properties"].items():
            if isinstance(k, str) and k not in META_CONTRACT_KEYS:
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
                if isinstance(k, str) and k not in META_CONTRACT_KEYS:
                    spec = dict(v) if isinstance(v, dict) else {"type": v if isinstance(v, str) else "any"}
                    fields[k] = spec
                    if spec.get("required") is True or lk == "direct_fields":
                        required.add(k)
                    if isinstance(spec.get("properties"), dict) or isinstance(spec.get("items"), dict):
                        nested_schemas[k] = spec
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item not in META_CONTRACT_KEYS:
                    fields.setdefault(item, {"type": "any"})
                    required.add(item)
                elif isinstance(item, dict):
                    fn = item.get("name") or item.get("field") or item.get("key")
                    if isinstance(fn, str) and fn not in META_CONTRACT_KEYS:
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
    case_id = case_data.get("case_id") if isinstance(case_data, dict) else ""
    return {
        "case_id": case_id if isinstance(case_id, str) else "",
        "required_fields": sorted(required),
        "fields": normalized_fields,
        "file_fields": file_fields,
        "inline_text_candidates": inline_text_candidates,
        "nested_schemas": nested_schemas,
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

    return {
        "direction": direction,
        "mode": mode,
        "explicit_files": explicit_files,
        "translate_references": bool(re.search(r"(翻译参考文献|translate\s+references|连同参考文献)", low)),
        "glossary_hints": glossary_hints[:40],
        "section_scope": section_scope,
    }


def _page_garble_stats(text: str) -> dict[str, Any]:
    non_ws = re.sub(r"\s+", "", text)
    n_chars = len(non_ws)
    bad = text.count("\ufffd") + len(PUA_RE.findall(text)) + len(CID_RE.findall(text))
    ratio = (bad / max(n_chars, 1)) if n_chars else 0.0
    unreadable = n_chars < 30 or (bad >= 5 and ratio > 0.08)
    reason = "too_few_chars_likely_scanned_or_blank" if n_chars < 30 else (f"high_garble_ratio({bad}/{n_chars})" if unreadable else "")
    return {"non_ws_chars": n_chars, "garble_count": bad, "garble_ratio": round(ratio, 4), "unreadable": unreadable, "reason": reason}


def _order_fitz_blocks(page: Any) -> list[str]:
    """Order PDF text blocks cleanly, handling 1-column and 2-column academic layouts."""
    text_blocks: list[tuple[float, float, float, float, str]] = []
    for b in page.get_text("blocks") or []:
        if len(b) >= 7 and b[6] != 0:
            continue
        txt = str(b[4]).strip()
        if txt:
            text_blocks.append((float(b[0]), float(b[1]), float(b[2]), float(b[3]), txt))
    if not text_blocks:
        return []
    mid = (float(page.rect.width) if page.rect else 600.0) * 0.5
    left = [b for b in text_blocks if b[2] <= mid + 18.0]
    right = [b for b in text_blocks if b[0] >= mid - 18.0]
    if len(left) >= 2 and len(right) >= 2:
        spanning = [b for b in text_blocks if b not in left and b not in right]
        y_split = min(x[1] for x in left + right) + 20
        top_span = sorted([b for b in spanning if b[1] < y_split], key=lambda b: b[1])
        bot_span = sorted([b for b in spanning if b not in top_span], key=lambda b: b[1])
        ordered = top_span + sorted(left, key=lambda b: b[1]) + sorted(right, key=lambda b: b[1]) + bot_span
    else:
        ordered = sorted(text_blocks, key=lambda b: (round(b[1] / 6.0), b[0]))
    return [b[4] for b in ordered]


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
            blocks = _order_fitz_blocks(page)
            raw_text = "\n\n".join(blocks) if blocks else (page.get_text("text") or "")
            pages.append({"page": idx, "raw_text": raw_text, "blocks": blocks})
        doc.close()
    except Exception:
        pages = []

    if not pages:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                backend = "pdfplumber"
                for idx, page in enumerate(pdf.pages, start=1):
                    pages.append({"page": idx, "raw_text": page.extract_text() or "", "blocks": []})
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


def _ends_complete_sentence(text: str) -> bool:
    s = text.strip()
    return not s or s[-1] in ".!?。！？:：;；]）】\"'”"


def _starts_continuation(text: str) -> bool:
    s = text.lstrip()
    return bool(s) and not _is_heading_line(s) and not _is_caption_text(s) and bool(re.match(r"^[a-z0-9(\[,;]", s))


def segment_pdf_source(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    pages, backend = read_pdf_pages(path)
    unreadable_pages: list[dict[str, Any]] = []
    raw_units: list[dict[str, Any]] = []
    current_section = "Front Matter"

    for pinfo in pages:
        pno, stats = pinfo["page"], pinfo["stats"]
        if stats["unreadable"]:
            unreadable_pages.append({"source_file": path.name, "page": pno, "reason": stats["reason"], "non_ws_chars": stats["non_ws_chars"], "garble_count": stats["garble_count"]})
            if stats["non_ws_chars"] == 0:
                continue
        blocks = pinfo["blocks"] if pinfo["blocks"] else re.split(r"\n\s*\n", pinfo["raw_text"])
        for blk in blocks:
            txt = _clean_pdf_block(blk)
            if not txt:
                continue
            utype = "paragraph"
            if _is_heading_line(txt):
                utype = "heading"
                current_section = re.sub(r"^#+\s*", "", txt)[:100]
            elif _is_caption_text(txt):
                utype = "caption"
            elif "references" in current_section.lower() or "参考文献" in current_section:
                utype = "references"
            raw_units.append(_make_unit(path.name, "pdf", current_section, utype, txt, page=pno))

    merged: list[dict[str, Any]] = []
    for unit in raw_units:
        if (
            merged and merged[-1]["unit_type"] == "paragraph" and unit["unit_type"] == "paragraph"
            and unit["page_start"] == merged[-1]["page_end"] + 1
            and not _ends_complete_sentence(merged[-1]["text"])
            and (_starts_continuation(unit["text"]) or merged[-1]["text"].endswith("-"))
        ):
            prev = merged[-1]
            if prev["text"].endswith("-") and re.match(r"^[a-z]", unit["text"]):
                prev["text"] = prev["text"][:-1] + unit["text"]
            else:
                sep = "" if detect_lang_hint(prev["text"]) == "zh" and detect_lang_hint(unit["text"]) == "zh" else " "
                prev["text"] = prev["text"] + sep + unit["text"]
            prev["page_end"] = unit["page_end"]
            prev["cross_page_continuation"] = True
            prev["continuation_note"] = f"merged p.{prev['page_start']}->p.{prev['page_end']}"
        else:
            merged.append(unit)
    return merged, unreadable_pages, backend


def segment_markdown_or_txt(path: Path, ftype: str) -> list[dict[str, Any]]:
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
            units.append(_make_unit(path.name, ftype, current_section, "code", "\n".join(buf), line_start=start_ln, line_end=i))
            continue
        if "|" in stripped and i + 1 < n and re.match(r"^\|?\s*:?-{2,}:?\s*(?:\||$)", lines[i + 1].strip()):
            start_ln, buf = i + 1, [lines[i]]
            i += 1
            while i < n and "|" in lines[i] and lines[i].strip():
                buf.append(lines[i])
                i += 1
            units.append(_make_unit(path.name, ftype, current_section, "table", "\n".join(buf), line_start=start_ln, line_end=i))
            continue
        mh = MD_HEADING_RE.match(stripped)
        if mh or _is_heading_line(stripped):
            current_section = (mh.group(2).strip() if mh else stripped)[:100]
            units.append(_make_unit(path.name, ftype, current_section, "heading", stripped, line_start=i + 1, line_end=i + 1))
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
        utype = "caption" if _is_caption_text(text) else ("references" if "references" in current_section.lower() or "参考文献" in current_section else "paragraph")
        units.append(_make_unit(path.name, ftype, current_section, utype, text, line_start=start_ln, line_end=i))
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


def segment_latex_source(path: Path) -> list[dict[str, Any]]:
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
            current_section = msec.group(1).strip()[:100]
            units.append(_make_unit(path.name, "tex", current_section, "heading", clean_ln, line_start=i + 1, line_end=i + 1))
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
            utype = "paragraph"
            if env in ("equation", "equation*", "align", "align*", "gather", "gather*", "multline", "multline*"):
                utype = "equation"
            elif env in ("table", "table*", "tabular", "tabularx"):
                utype = "table"
            elif env in ("figure", "figure*"):
                utype = "caption"
            elif env in ("verbatim", "lstlisting", "minted"):
                utype = "code"
            elif env == "thebibliography":
                utype = "references"
            elif env == "abstract":
                current_section = "Abstract"
            units.append(_make_unit(path.name, "tex", current_section, utype, text, line_start=start_ln, line_end=i))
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
        utype = "references" if "reference" in current_section.lower() or "bibliography" in current_section.lower() else "paragraph"
        units.append(_make_unit(path.name, "tex", current_section, utype, "\n".join(buf), line_start=start_ln, line_end=i))
    return units


def segment_docx_source(path: Path) -> list[dict[str, Any]]:
    """Read DOCX paragraphs and tables in exact document order using stdlib zipfile + ElementTree."""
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
            is_heading = "heading" in pstyle.lower() or _is_heading_line(txt)
            utype = "heading" if is_heading else ("caption" if _is_caption_text(txt) else "paragraph")
            if is_heading:
                current_section = txt[:100]
            elif "references" in current_section.lower() or "参考文献" in current_section:
                utype = "references"
            units.append(_make_unit(path.name, "docx", current_section, utype, txt, line_start=idx, line_end=idx))
        elif child.tag == f"{w_ns}tbl":
            idx += 1
            rows = []
            for tr in child.findall(f"{w_ns}tr"):
                cells = [" ".join(x for x in ("".join(t.text or "" for t in p.iter(f"{w_ns}t")).strip() for p in tc.findall(f"{w_ns}p")) if x).replace("|", "\\|") for tc in tr.findall(f"{w_ns}tc")]
                if cells:
                    rows.append(cells)
            if rows:
                ncols = max(len(r) for r in rows)
                norm = [r + [""] * (ncols - len(r)) for r in rows]
                md = ["| " + " | ".join(norm[0]) + " |", "| " + " | ".join(["---"] * ncols) + " |"] + ["| " + " | ".join(r) + " |" for r in norm[1:]]
                units.append(_make_unit(path.name, "docx", current_section, "table", "\n".join(md), line_start=idx, line_end=idx))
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
    hedge_cues = [m.group(0) for m in EN_HEDGE_RE.finditer(no_cites)] + [m.group(0) for m in ZH_HEDGE_RE.finditer(no_cites)]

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


def mine_candidate_terms(units: list[dict[str, Any]], task_hints: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Mine acronym definitions, keep-original identifiers, and repeated multi-word terms."""
    candidates: dict[str, dict[str, Any]] = {}

    def _add(term: str, category: str, pid: str, keep_orig: bool = False, suggested: str = "") -> None:
        key = term.lower()
        if key not in candidates:
            candidates[key] = {"term": term, "category": category, "keep_original": keep_orig, "suggested_target": suggested, "count": 0, "pids": []}
        candidates[key]["count"] += 1
        if pid and pid not in candidates[key]["pids"]:
            candidates[key]["pids"].append(pid)

    for h in task_hints:
        _add(h["source"], "task_specified", "", keep_orig=False, suggested=h["target"])

    ngram_counts: Counter[str] = Counter()
    ngram_pids: dict[str, list[str]] = defaultdict(list)
    ngram_canon: dict[str, str] = {}

    for u in units:
        if u["unit_type"] in ("code", "equation", "references"):
            continue
        pid, txt = u["pid"], u["text"]
        for m in ACRONYM_DEF_RE.finditer(txt):
            _add(f"{re.sub(r'\\s+', ' ', m.group(1).strip())} ({m.group(2).strip()})", "acronym_definition", pid)
        for m in KEEP_TOKEN_RE.finditer(txt):
            tok = m.group(0).strip()
            if len(tok) >= 3:
                _add(tok, "keep_original_entity", pid, keep_orig=True, suggested=tok)
        words = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", txt)
        for n in (2, 3):
            for idx in range(len(words) - n + 1):
                span = words[idx : idx + n]
                low = [w.lower() for w in span]
                if low[0] in EN_PHRASE_STOP or low[-1] in EN_PHRASE_STOP or any(w in ("http", "https", "www") for w in low):
                    continue
                key = " ".join(low)
                ngram_counts[key] += 1
                ngram_canon.setdefault(key, " ".join(span))
                if pid not in ngram_pids[key]:
                    ngram_pids[key].append(pid)

    for key, cnt in ngram_counts.most_common(60):
        if cnt >= 2 and key not in candidates:
            candidates[key] = {"term": ngram_canon[key], "category": "repeated_ngram", "keep_original": False, "suggested_target": "", "count": cnt, "pids": ngram_pids[key][:15]}

    rank = {"task_specified": 0, "acronym_definition": 1}
    return sorted(candidates.values(), key=lambda x: (rank.get(x["category"], 2), -x["count"], x["term"].lower()))[:50]


def build_batches(units: list[dict[str, Any]], max_words_per_batch: int = 1200) -> list[dict[str, Any]]:
    batches, cur_pids, cur_words, cur_secs = [], [], 0, []
    for u in units:
        if u["unit_type"] == "references":
            continue
        wc = max(u["word_count"], len(u["text"]) // 2 if u["lang_hint"] == "zh" else 1)
        if cur_pids and cur_words + wc > max_words_per_batch:
            batches.append({"batch_id": f"B{len(batches) + 1:02d}", "pids": cur_pids, "word_estimate": cur_words, "sections": list(dict.fromkeys(cur_secs))})
            cur_pids, cur_words, cur_secs = [], 0, []
        cur_pids.append(u["pid"])
        cur_words += wc
        cur_secs.append(u["section"])
    if cur_pids:
        batches.append({"batch_id": f"B{len(batches) + 1:02d}", "pids": cur_pids, "word_estimate": cur_words, "sections": list(dict.fromkeys(cur_secs))})
    return batches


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
    max_workbench_chars: int = 48000,
) -> dict[str, Any]:
    """Run read-only extraction on input_dir and write artifacts strictly under work_dir."""
    work_dir.mkdir(parents=True, exist_ok=True)
    case_data: dict[str, Any] = {}
    if (input_dir / "case.json").exists():
        try:
            loaded = json.loads(read_text_safe(input_dir / "case.json"))
            if isinstance(loaded, dict):
                case_data = loaded
        except Exception:
            pass
    task_text = read_text_safe(input_dir / "task.md") if (input_dir / "task.md").exists() else ""
    contract, task_meta = parse_case_contract(case_data), parse_task_md(task_text)

    all_units, unreadable_pages, file_manifests = [], [], []
    for fpath in discover_source_files(input_dir):
        ext, backend, units = fpath.suffix.lower(), "stdlib", []
        if ext == ".pdf":
            units, bad_pages, backend = segment_pdf_source(fpath)
            unreadable_pages.extend(bad_pages)
        elif ext in (".md", ".markdown", ".txt"):
            units = segment_markdown_or_txt(fpath, ext.lstrip("."))
        elif ext in (".tex", ".latex"):
            units = segment_latex_source(fpath)
        elif ext == ".docx":
            units = segment_docx_source(fpath)
        file_manifests.append({"file": str(fpath.relative_to(input_dir)), "file_type": ext.lstrip("."), "bytes": fpath.stat().st_size, "sha256": sha256_file(fpath), "backend": backend, "raw_units": len(units)})
        all_units.extend(units)

    active_filters = [s.lower() for s in (sections_filter or task_meta["section_scope"]) if s]
    paragraphs: list[dict[str, Any]] = []
    for idx, u in enumerate(all_units, start=1):
        in_scope = (not active_filters or any(f in u["section"].lower() for f in active_filters)) and not (u["unit_type"] == "references" and not task_meta["translate_references"])
        txt = u["text"]
        anchors = extract_anchors(txt)
        risk_flags = [flag for cond, flag in (
            (u["cross_page_continuation"], "cross_page_merged"),
            (anchors["negation_cues"], "has_negation"),
            (anchors["hedging_cues"], "has_hedging"),
            (anchors["formulas"], "has_formulas"),
            (u["unit_type"] == "table", "table_preserve_structure"),
        ) if cond]
        paragraphs.append({**u, "pid": f"P{idx:03d}", "in_scope": in_scope, "char_count": len(txt), "word_count": len(txt.split()), "lang_hint": detect_lang_hint(txt), "anchors": anchors, "risk_flags": risk_flags})

    in_scope_units = [p for p in paragraphs if p["in_scope"]]
    candidate_terms = mine_candidate_terms(in_scope_units, task_meta["glossary_hints"])
    batches = build_batches(in_scope_units)
    anchor_totals = {k: sum(len(p["anchors"][k]) for p in in_scope_units) for k in ("numbers_and_units", "formulas", "citations", "fig_table_refs", "urls_dois")}

    index_obj = {
        "schema_version": "r03.trans_index.v2",
        "paths": {"input_dir": str(input_dir), "work_dir": str(work_dir), "output_dir": str(output_dir)},
        "contract": contract,
        "task": task_meta,
        "source_files": file_manifests,
        "unreadable_pages": unreadable_pages,
        "stats": {
            "total_paragraphs": len(paragraphs),
            "in_scope_paragraphs": len(in_scope_units),
            "skipped_paragraphs": len(paragraphs) - len(in_scope_units),
            "cross_page_merges": sum(1 for p in paragraphs if p["cross_page_continuation"]),
            "anchor_totals": anchor_totals,
            "batch_count": len(batches),
        },
        "candidate_terms": candidate_terms,
        "batches": batches,
        "paragraphs": paragraphs,
    }
    (work_dir / "trans_index.json").write_text(json.dumps(index_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "trans_workbench.md").write_text(render_workbench_md(index_obj, max_chars=max_workbench_chars), encoding="utf-8")
    return index_obj


def render_workbench_md(index_obj: dict[str, Any], max_chars: int = 48000) -> str:
    c, t, st = index_obj["contract"], index_obj["task"], index_obj["stats"]
    lines = [
        "# r03 Translation Workbench", "",
        "## 1. Runtime Contract & Task Brief",
        f"- `case_id`: `{c['case_id'] or '(none)'}`",
        f"- Direction: `{t['direction']}` | Mode: `{t['mode']}` | Translate references: `{t['translate_references']}`",
        f"- Required fields: {', '.join(f'`{f}`' for f in c['required_fields']) or '(none detected)'}",
        f"- File deliverable fields: {', '.join(f'`{f}`' for f in c['file_fields']) or '(none)'}",
        f"- Inline text candidates: {', '.join(f'`{f}`' for f in c['inline_text_candidates']) or '(none)'}",
        f"- Explicit filenames in task.md: {', '.join(f'`{f}`' for f in t['explicit_files']) or '(none)'}",
        f"- Output path (to write later): `{index_obj['paths']['output_dir']}/result.json`", "",
        "## 2. Corpus Stats & Alerts",
        f"- Paragraphs: {st['in_scope_paragraphs']} in-scope / {st['total_paragraphs']} total (cross-page merges: {st['cross_page_merges']}, batches: {st['batch_count']})",
        f"- Anchor totals: numbers={st['anchor_totals']['numbers_and_units']}, formulas={st['anchor_totals']['formulas']}, citations={st['anchor_totals']['citations']}, fig/tab={st['anchor_totals']['fig_table_refs']}, urls={st['anchor_totals']['urls_dois']}",
    ]
    if index_obj["unreadable_pages"]:
        lines.append("- **UNREADABLE / SCANNED PAGES (log in `uncertainty`)**:")
        for up in index_obj["unreadable_pages"]:
            lines.append(f"  - `{up['source_file']}` p.{up['page']}: {up['reason']} (chars={up['non_ws_chars']})")
    lines.extend(["", "## 3. Candidate Terminology (Freeze Glossary First)", "| Term | Category | Keep Orig | Count | Suggested |", "|---|---|---|---:|---|"])
    for ct in index_obj["candidate_terms"][:30]:
        lines.append(f"| {ct['term'].replace('|', '/')} | {ct['category']} | {'yes' if ct['keep_original'] else 'no'} | {ct['count']} | {ct['suggested_target']} |")
    lines.extend(["", "## 4. Batch Plan"])
    for b in index_obj["batches"]:
        lines.append(f"- `{b['batch_id']}`: {b['pids'][0]}..{b['pids'][-1]} ({len(b['pids'])} units, ~{b['word_estimate']} words) — {', '.join(b['sections'][:4])}")
    lines.extend(["", "## 5. Segmented Paragraphs"])
    cur_len = sum(len(x) + 1 for x in lines)
    for p in index_obj["paragraphs"]:
        loc = f"p.{p['page_start']}" + (f"-{p['page_end']}" if p["page_end"] and p["page_end"] != p["page_start"] else "") if p["page_start"] else f"L{p['line_start']}"
        flags = f" [{', '.join(p['risk_flags'])}]" if p["risk_flags"] else ""
        scope = "" if p["in_scope"] else " (OUT_OF_SCOPE)"
        block = [f"### {p['pid']} ({p['source_file']} {loc} | {p['section']} | {p['unit_type']}{scope}){flags}", p["text"], ""]
        add_len = sum(len(x) + 1 for x in block)
        if cur_len + add_len > max_chars:
            lines.append(f"\n> Truncated remaining paragraphs at {max_chars} chars; read `$WORK/trans_index.json` for full text.\n")
            break
        lines.extend(block)
        cur_len += add_len
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only literature extraction & segmentation for r03 v2.")
    parser.add_argument("--input", default="/input", help="Input directory containing case.json, task.md, and source files.")
    parser.add_argument("--work", default="/app/work", help="Working directory for trans_index.json and trans_workbench.md.")
    parser.add_argument("--output", default="/app/output", help="Output directory (reported only; never modified).")
    parser.add_argument("--sections", default="", help="Optional comma-separated section filter.")
    parser.add_argument("--max-workbench-chars", type=int, default=48000, help="Max chars for trans_workbench.md.")
    args = parser.parse_args(argv)

    sec_filter = [s.strip() for s in args.sections.split(",") if s.strip()] if args.sections else None
    index_obj = extract_workspace(Path(args.input), Path(args.work), Path(args.output), sec_filter, args.max_workbench_chars)
    st = index_obj["stats"]
    print(json.dumps({
        "ok": True, "case_id": index_obj["contract"]["case_id"], "direction": index_obj["task"]["direction"],
        "mode": index_obj["task"]["mode"], "in_scope_paragraphs": st["in_scope_paragraphs"],
        "total_paragraphs": st["total_paragraphs"], "unreadable_pages": len(index_obj["unreadable_pages"]),
        "candidate_terms": len(index_obj["candidate_terms"]), "batches": st["batch_count"],
        "work_files": ["trans_index.json", "trans_workbench.md"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
