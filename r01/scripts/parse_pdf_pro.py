#!/usr/bin/env python3
"""Read-only PDF orchestrator & v2.1 dedicated workspace builder for r01.

Runs core PDF extraction engines (pdf_layout, pdf_tables, pdf_audit, render_pages)
and writes 4 dedicated workspace files into --work:
  1. $WORK/contract_summary.json
  2. $WORK/page_inventory.json  (+ $WORK/structure.json)
  3. $WORK/clean_document.md    (+ $WORK/blocks.jsonl)
  4. $WORK/tables_and_equations.md (+ $WORK/tables_logical.json, $WORK/tables/*.csv, $WORK/previews/*.png)

Strictly read-only with respect to --output: NEVER creates, modifies, or deletes
/app/output/result.json or any file under --output.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))

META_KEYS = {
    "format", "file", "title", "description", "examples", "example",
    "type", "required", "additionalproperties", "$schema", "$id",
    "definitions", "$defs", "notes", "version", "properties",
    "allof", "anyof", "oneof", "items", "enum", "const", "default",
    "nullable", "minitems", "maxitems", "minimum", "maximum", "pattern",
}

CAPTION_LABEL = re.compile(
    r"^\s*((?:Fig(?:ure)?s?\.?|Table|Plate|Scheme|Algorithm|Chart|Exhibit|图|表)\s*"
    r"(?:S|A)?[0-9]+[A-Za-z]?)",
    re.I,
)
REF_LABEL = re.compile(r"\b((?:Fig(?:ure)?s?\.?|Table|Plate|Scheme)\s*(?:S|A)?[0-9]+[A-Za-z]?)\b")
NOTE_START = re.compile(r"^\s*(Notes?\b|Source[s]?\b|注[:：]|资料来源|数据来源|[a-z*†‡§]\s*[,.):：]|[a-z*†‡§]\s+\S)")
PRINTED_PAGE = re.compile(r"^\s*(?:Page\s+|p\.\s*|第\s*)?([0-9]{1,4}|[ivxlcdm]{1,7}|[A-Z]?S?[0-9]{1,3})(?:\s*页)?\s*$", re.I)
EQ_NUMBER = re.compile(r"(?:\(\s*([0-9]+[a-z]?|[A-Z]?[0-9]+(?:\.[0-9]+)?)\s*\)|（\s*([0-9]+[a-z]?|[A-Z]?[0-9]+(?:\.[0-9]+)?)\s*）)\s*$")
HYPHEN_END_RE = re.compile(r"([A-Za-z0-9]+)-\n([A-Za-z])")


def env_dir(name, default):
    return os.environ.get(name) or default


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(path):
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def atomic_write_text(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_json(path, obj, indent=2):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def run_sub(cmd, timeout=300, tmp_dir=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if tmp_dir:
        os.makedirs(tmp_dir, exist_ok=True)
        env["TMPDIR"] = tmp_dir
        env["TEMP"] = tmp_dir
        env["TMP"] = tmp_dir
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "超时（%d 秒）" % timeout
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def first_error(stderr):
    lines = [l for l in (stderr or "").splitlines() if l.strip() and "pymupdf_layout" not in l]
    return lines[-1][:200] if lines else "（无错误输出）"


def rint(b):
    return [int(round(x)) for x in b] if isinstance(b, (list, tuple)) else b


def union(boxes):
    boxes = [b for b in boxes if isinstance(b, (list, tuple)) and len(b) == 4]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def overlap(a, b):
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    area = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    return w * h / area


def page_list(nums):
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else "%d-%d" % (nums[i], nums[j]))
        i = j + 1
    return ",".join(out)


# ---------- Contract Unpacking ----------

def _merge_field_spec(fields_map, order_list, name, spec, req_flag=None):
    if not name or not isinstance(name, str):
        return
    if name not in fields_map:
        fields_map[name] = {"name": name, "type": None, "required": False, "description": ""}
        order_list.append(name)
    cur = fields_map[name]
    if isinstance(spec, dict):
        if spec.get("type"):
            cur["type"] = spec["type"]
        if spec.get("description"):
            cur["description"] = spec["description"]
        if "enum" in spec and isinstance(spec["enum"], list):
            if "enum" in cur and isinstance(cur["enum"], list):
                inter = [x for x in cur["enum"] if x in spec["enum"]]
                cur["enum"] = inter if inter else spec["enum"]
            else:
                cur["enum"] = list(spec["enum"])
        if "const" in spec:
            cur["const"] = spec["const"]
        if "required" in spec and isinstance(spec["required"], bool):
            cur["required"] = cur["required"] or spec["required"]
            cur["_explicit_req"] = True
        if "items" in spec and isinstance(spec["items"], dict):
            cur["items"] = spec["items"]
        if "properties" in spec and isinstance(spec["properties"], dict):
            cur["properties"] = spec["properties"]
        if "required" in spec and isinstance(spec["required"], list):
            cur["nested_required"] = spec["required"]
    if req_flag is True:
        cur["required"] = True
        cur["_explicit_req"] = True


def _unpack_schema_node(node, fields_map, order_list, depth=0):
    if not isinstance(node, dict) or depth > 6:
        return
    for wrap_key in ("schema", "json_schema", "result_schema", "output_contract"):
        sub = node.get(wrap_key)
        if isinstance(sub, dict):
            _unpack_schema_node(sub, fields_map, order_list, depth + 1)

    for comb_key in ("allOf", "anyOf", "oneOf"):
        comb = node.get(comb_key)
        if isinstance(comb, list):
            for item in comb:
                if isinstance(item, dict):
                    _unpack_schema_node(item, fields_map, order_list, depth + 1)

    req_set = set()
    for rk in ("required", "required_fields"):
        rv = node.get(rk)
        if isinstance(rv, list):
            for item in rv:
                if isinstance(item, str):
                    req_set.add(item)
                elif isinstance(item, dict) and item.get("name"):
                    req_set.add(item["name"])
                    _merge_field_spec(fields_map, order_list, item["name"], item, req_flag=True)

    props = node.get("properties")
    if isinstance(props, dict):
        for fname, fspec in props.items():
            _merge_field_spec(fields_map, order_list, fname, fspec, req_flag=(fname in req_set))

    for list_key in ("fields", "direct_fields", "output_fields"):
        lv = node.get(list_key)
        if isinstance(lv, list):
            for item in lv:
                if isinstance(item, str):
                    _merge_field_spec(fields_map, order_list, item, {}, req_flag=(item in req_set or list_key == "direct_fields"))
                elif isinstance(item, dict) and item.get("name"):
                    _merge_field_spec(
                        fields_map,
                        order_list,
                        item["name"],
                        item,
                        req_flag=(item.get("required") if isinstance(item.get("required"), bool) else (item["name"] in req_set)),
                    )
        elif isinstance(lv, dict):
            for fname, fspec in lv.items():
                if fname.lower() in {"required", "properties", "description", "format", "type"} and not isinstance(fspec, dict):
                    continue
                if isinstance(fspec, dict):
                    _merge_field_spec(fields_map, order_list, fname, fspec, req_flag=(fname in req_set))
                else:
                    _merge_field_spec(fields_map, order_list, fname, {"type": fspec if isinstance(fspec, str) else None}, req_flag=(fname in req_set))

    # Flat field mapping fallback (only when node looks like a direct field map, never emit metadata keys)
    if not any(k in node for k in ("properties", "fields", "direct_fields", "output_fields", "schema", "json_schema", "result_schema", "allOf")):
        for k, v in node.items():
            if k.lower() in META_KEYS:
                continue
            if isinstance(v, dict) and any(mk in v for mk in ("type", "description", "enum", "const", "required", "items", "properties")):
                _merge_field_spec(fields_map, order_list, k, v, req_flag=(k in req_set))

    for rname in req_set:
        _merge_field_spec(fields_map, order_list, rname, {}, req_flag=True)


def questions_from_task(task_md):
    qs = []
    for line in (task_md or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        s2 = re.sub(r"^(?:[-*]|\d+[.)、]|[（(]\d+[)）]|Q\d+[:：.]|问题\s*\d+[:：.]?)\s*", "", s)
        if re.search(r"[?？]\s*$", s2) or re.match(r"^(Q\d+|问题\s*\d+)", s):
            for part in re.split(r"(?<=[?？])\s+", s2):
                if re.search(r"[?？]\s*$", part) and len(part) > 4:
                    qs.append(part.strip())
    return [{"id": "Q%d" % (i + 1), "question": q} for i, q in enumerate(qs)]


def named_files_from_task(task_md):
    names = []
    skip = {"task.md", "case.json", "result.json", "readme.md", "skill.md", "changelog.md"}
    for m in re.finditer(r"`([^`\s/]+\.(?:md|json|jsonl|csv|tsv|txt|html|xml|tex|bib))`", task_md or ""):
        n = m.group(1)
        if n.lower() not in skip and n not in names:
            names.append(n)
    for m in re.finditer(r"(?<![/\w.-])([A-Za-z0-9_.-]+\.(?:md|json|jsonl|csv|tsv|txt))\b", task_md or ""):
        n = m.group(1)
        if n.lower() not in skip and n not in names:
            names.append(n)
    return names


def md_name_from(task_md, fields):
    skip_md = ("task.md", "readme.md", "skill.md", "changelog.md")
    for m in re.finditer(r"`([^`\s/]+\.md)`", task_md or ""):
        if m.group(1).lower() not in skip_md:
            return m.group(1)
    for m in re.finditer(r"(?<![/\w.-])([A-Za-z0-9_.-]+\.md)\b", task_md or ""):
        if m.group(1).lower() not in skip_md:
            return m.group(1)
    for f in fields:
        m = re.search(r"([A-Za-z0-9_.-]+\.md)\b", f.get("description") or "")
        if m and m.group(1).lower() not in skip_md:
            return m.group(1)
    for f in fields:
        if f.get("type") == "string" and re.search(r"article|markdown|^md|full_?text|document", f["name"], re.I):
            if re.match(r"^[a-z][a-z0-9_]*$", f["name"]):
                return f["name"] + ".md"
    return "document.md"


def extract_contract(case_obj, task_md):
    case_id = case_obj.get("case_id") if isinstance(case_obj, dict) else None
    raw_contract = case_obj.get("output_contract") if isinstance(case_obj, dict) else None
    where = "output_contract" if raw_contract else ("case.json" if isinstance(case_obj, dict) and case_obj else "task.md")
    fields_map, order_list = {}, []
    if isinstance(raw_contract, dict):
        _unpack_schema_node(raw_contract, fields_map, order_list)
    elif isinstance(case_obj, dict):
        for alt in ("schema", "json_schema", "result_schema", "direct_fields", "output_fields", "fields"):
            if alt in case_obj:
                _unpack_schema_node({alt: case_obj[alt], "required": case_obj.get("required")}, fields_map, order_list)

    fields = [fields_map[k] for k in order_list]
    if fields and not any(f.get("_explicit_req") for f in fields):
        for f in fields:
            f["required"] = True
    for f in fields:
        f.pop("_explicit_req", None)

    status_enum = None
    for f in fields:
        if f["name"] == "status":
            if "const" in f:
                status_enum = [f["const"]]
            elif "enum" in f:
                status_enum = list(f["enum"])

    return {
        "case_id": case_id,
        "contract_where": where,
        "status_enum": status_enum,
        "fields": fields,
        "required_fields": [f["name"] for f in fields if f.get("required")],
        "optional_fields": [f["name"] for f in fields if not f.get("required")],
        "task_questions": questions_from_task(task_md),
        "named_files": named_files_from_task(task_md),
        "recommended_md_name": md_name_from(task_md, fields),
    }


# ---------- PDF Discovery & Encryption Check ----------

def is_pdf_encrypted(pdf_path):
    try:
        import fitz  # noqa: WPS433
        if hasattr(fitz, "Document"):
            with fitz.open(pdf_path) as doc:
                return bool(doc.needs_pass)
    except Exception:
        pass
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        try:
            p = subprocess.run([pdfinfo, pdf_path], capture_output=True, text=True, timeout=5)
            if re.search(r"^Encrypted:\s*yes", p.stdout, re.M | re.I):
                return True
        except Exception:
            pass
    return False


def discover_pdfs(input_dir, explicit_pdfs, task_md):
    if explicit_pdfs:
        out = []
        for p in explicit_pdfs:
            rp = os.path.abspath(p)
            if rp not in out:
                out.append(rp)
        return out
    cands = sorted(set(
        glob.glob(os.path.join(input_dir, "**", "*.pdf"), recursive=True)
        + glob.glob(os.path.join(input_dir, "**", "*.PDF"), recursive=True)
    ))
    named = [c for c in cands if os.path.basename(c) in (task_md or "")]
    others = [c for c in cands if c not in named]
    return named + others


def _parse_pages_arg(pages_spec, total_pages):
    if not pages_spec:
        return None
    keep = set()
    for part in str(pages_spec).split(","):
        m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not m:
            continue
        s, e = int(m.group(1)), int(m.group(2) or m.group(1))
        for p in range(max(1, s), min(total_pages, e) + 1):
            keep.add(p)
    return keep


def fallback_pdftotext_pages(pdf_path, pages_spec=None):
    cmd = shutil.which("pdftotext")
    if not cmd:
        return [], []
    rc, out, _ = run_sub([cmd, "-enc", "UTF-8", os.path.abspath(pdf_path), "-"], timeout=30)
    if rc != 0:
        return [], []
    raw_pages = out.split("\f")
    if raw_pages and raw_pages[-1] == "":
        raw_pages.pop()
    selected = _parse_pages_arg(pages_spec, len(raw_pages))
    pages, units = [], []
    for pno, txt in enumerate(raw_pages, 1):
        if selected is not None and pno not in selected:
            continue
        clean = txt.strip()
        pages.append({
            "page": pno, "width": 595, "height": 842, "backend": "pdftotext_raw",
            "has_text_layer": bool(clean), "garbled_ratio": 0.0, "columns": 1,
            "header_footer_blocks": 0, "ocr_used": False,
            "unreadable": None if clean else "no_text_layer_and_no_ocr",
        })
        if clean:
            for idx, para in enumerate(re.split(r"\n\s*\n+", clean), 1):
                p_txt = " ".join(para.split())
                if not p_txt:
                    continue
                units.append({
                    "unit_id": "S1-p%d-b%d" % (pno, idx), "source_id": "S1",
                    "source_file": os.path.abspath(pdf_path), "kind": "paragraph",
                    "page": pno, "bbox": [50, 50, 545, 792], "section": None,
                    "order": len(units), "text": p_txt,
                })
    return pages, units


# ---------- Structural Assembly ----------

def flatten_columns(header_rows, n_cols):
    if not header_rows:
        return ["col%d" % (i + 1) for i in range(n_cols)], []
    filled = []
    for ridx, row in enumerate(header_rows):
        row = list(row) + [""] * (n_cols - len(row))
        cur, new = "", []
        is_last = ridx == len(header_rows) - 1
        for c in row[:n_cols]:
            c = (c or "").strip()
            if c:
                cur = c
            new.append(c if (c or len(header_rows) == 1 or is_last) else cur)
        filled.append(new)
    cols, groups = [], []
    for i in range(n_cols):
        parts = []
        for r in filled:
            if r[i] and (not parts or parts[-1] != r[i]):
                parts.append(r[i])
        cols.append(" / ".join(parts) if parts else "col%d" % (i + 1))
    if len(filled) > 1:
        top = filled[0]
        i = 0
        while i < n_cols:
            j = i
            while j + 1 < n_cols and top[j + 1] == top[i]:
                j += 1
            if top[i]:
                groups.append({"name": top[i], "columns": list(range(i, j + 1))})
            i = j + 1
    return cols, groups


def find_table_block(blocks, source_id, page, bbox):
    best, score = None, 0.0
    for b in blocks:
        if b.get("source_id", "S1") == source_id and b.get("page") == page and b.get("kind") == "table":
            s = overlap(b.get("bbox"), bbox) + overlap(bbox, b.get("bbox"))
            if s > score:
                best, score = b, s
    return best


def find_caption_block(blocks, source_id, page, caption):
    if not caption:
        return None
    for b in blocks:
        if b.get("source_id", "S1") == source_id and b.get("page") == page and b.get("kind") == "caption":
            if b.get("text", "").strip() == caption.strip():
                return b
    for b in blocks:
        if b.get("source_id", "S1") == source_id and b.get("page") == page and b.get("kind") == "caption":
            if caption.strip()[:20] in b.get("text", ""):
                return b
    return None


def table_notes(blocks, table_block):
    if not table_block:
        return []
    idx = next((i for i, b in enumerate(blocks) if b.get("unit_id") == table_block.get("unit_id")), None)
    notes = []
    if idx is None:
        return notes
    for b in blocks[idx + 1: idx + 4]:
        if b.get("kind") == "header_footer":
            continue
        if b.get("source_id", "S1") != table_block.get("source_id", "S1") or b.get("page") != table_block.get("page"):
            break
        if b.get("kind") not in ("paragraph", "footnote", "table_note"):
            break
        if not NOTE_START.match(b.get("text", "")):
            break
        notes.append({"unit_id": b.get("unit_id"), "page": b.get("page"), "bbox": rint(b.get("bbox")),
                      "text": b.get("text", "")})
    return notes


def logical_tables(raw, blocks, source_id="S1", id_prefix=""):
    raw = raw if isinstance(raw, list) else (raw or {}).get("tables", []) if isinstance(raw, dict) else []
    merged_parts = set()
    for t in raw:
        if t.get("merged"):
            merged_parts.update(str(t.get("table_id", "")).split("+"))
    by_id = {t.get("table_id"): t for t in raw}
    out = []
    for t in raw:
        tid = t.get("table_id")
        if not t.get("merged") and tid in merged_parts:
            continue
        parts = [by_id[p] for p in str(tid).split("+") if p in by_id] if t.get("merged") else [t]
        hr = int(t.get("header_rows") or 0)
        rows = t.get("rows") or []
        n_cols = int(t.get("n_cols") or (max(len(r) for r in rows) if rows else 0))
        columns, groups = flatten_columns(rows[:hr], n_cols)
        data = rows[hr:]
        segs, start = [], 1
        for k, p in enumerate(parts):
            p_hr = int(p.get("header_rows") or 0)
            n_data = max(0, len(p.get("rows") or []) - p_hr)
            tb = find_table_block(blocks, source_id, p.get("page"), p.get("bbox"))
            cb = find_caption_block(blocks, source_id, p.get("page"), p.get("caption"))
            seg = {"segment": k + 1, "page": p.get("page"), "bbox": rint(p.get("bbox")),
                   "table_unit_id": tb.get("unit_id") if tb else None,
                   "caption_unit_id": cb.get("unit_id") if cb else None,
                   "caption": p.get("caption"), "data_rows": [start, start + n_data - 1] if n_data else []}
            if k > 0 and p_hr:
                seg["repeated_header"] = True
            segs.append(seg)
            start += n_data
        last_tb = find_table_block(blocks, source_id, parts[-1].get("page"), parts[-1].get("bbox")) if parts else None
        notes = table_notes(blocks, last_tb)
        if len(parts) > 1:
            for p in parts[:-1]:
                for n in table_notes(blocks, find_table_block(blocks, source_id, p.get("page"), p.get("bbox"))):
                    if n not in notes:
                        notes.insert(0, n)
        cap = t.get("caption") or ""
        m = CAPTION_LABEL.match(cap)
        full_tid = "%s%s" % (id_prefix, tid)
        item = {"table_id": full_tid, "source_id": source_id, "label": m.group(1) if m else None,
                "caption": cap or None, "columns": columns, "header_rows": rows[:hr], "rows": data,
                "n_rows": len(data), "n_cols": n_cols, "notes": notes, "segments": segs}
        if groups:
            item["column_groups"] = groups
        if t.get("csv"):
            item["csv"] = t["csv"]
        if t.get("image_table") or t.get("method") == "image":
            item["image_table"] = True
        out.append(item)
    return out


def equations_from(blocks):
    eqs = []
    for b in blocks:
        if b.get("kind") != "equation":
            continue
        raw = b.get("text", "")
        mk = b.get("text_markup") or raw
        m = EQ_NUMBER.search(raw) or EQ_NUMBER.search(mk)
        num = (m.group(1) or m.group(2)) if m else None
        expr = EQ_NUMBER.sub("", mk).strip() if num else mk.strip()
        eqs.append({
            "number": "(%s)" % num if num else None,
            "expression": expr,
            "text": raw,
            "source_id": b.get("source_id", "S1"),
            "unit_id": b.get("unit_id"),
            "page": b.get("page"),
            "bbox": rint(b.get("bbox")),
            "section": b.get("section"),
        })
    return eqs


def figures_from(blocks):
    figs, by_cap = [], {}
    for b in blocks:
        if b.get("kind") == "figure_text" and b.get("figure_caption"):
            by_cap.setdefault(b["figure_caption"], []).append(b)
    for b in blocks:
        if b.get("kind") != "caption":
            continue
        m = CAPTION_LABEL.match(b.get("text", ""))
        label = m.group(1) if m else None
        if label and re.match(r"^(Table|表)", label, re.I):
            continue
        inner = by_cap.get(b.get("unit_id"), [])
        region = union([x.get("bbox") for x in inner] + [b.get("bbox")])
        figs.append({
            "source_id": b.get("source_id", "S1"),
            "label": label,
            "caption": b.get("text"),
            "unit_id": b.get("unit_id"),
            "page": b.get("page"),
            "caption_bbox": rint(b.get("bbox")),
            "region_bbox": rint(region),
            "figure_text_unit_ids": [x.get("unit_id") for x in inner],
        })
    return figs


def structure_from(blocks):
    title = next((b for b in blocks if b.get("kind") == "title"), None)
    headings = [b for b in blocks if b.get("kind") == "heading"]
    first_heading_order = blocks.index(headings[0]) if headings else len(blocks)
    tidx = blocks.index(title) if title else -1
    front = [{"unit_id": b.get("unit_id"), "page": b.get("page"), "text": b.get("text")}
             for b in blocks[tidx + 1:first_heading_order] if b.get("kind") in ("paragraph", "author", "affiliation")]
    sections = []
    for h in headings:
        txt = h.get("text", "").strip()
        m = re.match(r"^((?:[0-9]+\.)*[0-9]+|[IVX]+\.|[A-Z]\.)\s+(.+)$", txt)
        sections.append({
            "source_id": h.get("source_id", "S1"),
            "level": h.get("level") or 1,
            "number": m.group(1).rstrip(".") if m else None,
            "title": m.group(2) if m else txt,
            "unit_id": h.get("unit_id"),
            "page": h.get("page"),
            "bbox": rint(h.get("bbox")),
        })
    abstract, keywords = [], None
    in_abs = False
    for b in blocks:
        if b.get("kind") == "heading":
            in_abs = bool(re.match(r"^\s*(abstract|summary|摘\s*要)\s*$", b.get("text", ""), re.I))
            continue
        t = b.get("text", "")
        if re.match(r"^\s*(key\s*words?|index terms|关键词)\s*[:：—-]", t, re.I):
            keywords = {"unit_id": b.get("unit_id"), "page": b.get("page"), "text": t}
            in_abs = False
            continue
        if in_abs and b.get("kind") == "paragraph":
            abstract.append({"unit_id": b.get("unit_id"), "page": b.get("page"), "text": t})
    if not abstract:
        for b in blocks:
            m = re.match(r"^\s*(Abstract|摘\s*要)\s*[.:：—-]\s*(.+)", b.get("text", ""), re.I | re.S)
            if m:
                abstract.append({"unit_id": b.get("unit_id"), "page": b.get("page"), "text": b.get("text")})
                break
    refs = [{"source_id": b.get("source_id", "S1"), "unit_id": b.get("unit_id"), "page": b.get("page"), "text": b.get("text")}
            for b in blocks if b.get("kind") == "reference"]
    notes = [{"source_id": b.get("source_id", "S1"), "unit_id": b.get("unit_id"), "page": b.get("page"),
              "bbox": rint(b.get("bbox")), "text": b.get("text")}
             for b in blocks if b.get("kind") == "footnote"]
    return {
        "title": {"unit_id": title.get("unit_id"), "page": title.get("page"), "text": title.get("text")} if title else None,
        "front_matter": front, "abstract": abstract, "keywords": keywords,
        "sections": sections, "footnotes": notes, "references": refs,
    }


def uncaptioned_refs(blocks):
    caps = set()
    for b in blocks:
        if b.get("kind") == "caption":
            m = CAPTION_LABEL.match(b.get("text", ""))
            if m:
                caps.add(re.sub(r"\s+", " ", m.group(1)).lower().replace("figure", "fig").replace("fig.", "fig"))
    found = {}
    for b in blocks:
        if b.get("kind") not in ("paragraph", "footnote"):
            continue
        for m in REF_LABEL.finditer(b.get("text", "")):
            lab = re.sub(r"\s+", " ", m.group(1))
            key = lab.lower().replace("figure", "fig").replace("fig.", "fig").replace("figs", "fig")
            if key not in caps:
                found.setdefault(lab, b.get("unit_id"))
    return [{"label": k, "mentioned_in": v} for k, v in found.items()]


def page_inventory_from(pages, blocks, audit, previews, source_id="S1", source_file=""):
    cov = {p.get("page"): p.get("coverage") for p in (audit or {}).get("pages", [])}
    by_page = {}
    for b in blocks:
        by_page.setdefault(b.get("page"), []).append(b)
    inv = []
    for p in pages:
        n = p.get("page")
        bl = by_page.get(n, [])
        h = float(p.get("height") or 842)
        heads = [{"unit_id": b.get("unit_id"), "text": b.get("text"), "bbox": rint(b.get("bbox"))}
                 for b in bl if b.get("kind") == "header_footer" and (b.get("bbox") or [0, 0, 0, 0])[1] < h / 2]
        foots = [{"unit_id": b.get("unit_id"), "text": b.get("text"), "bbox": rint(b.get("bbox"))}
                 for b in bl if b.get("kind") == "header_footer" and (b.get("bbox") or [0, 0, 0, 0])[1] >= h / 2]
        printed = None
        for x in foots + heads:
            m = PRINTED_PAGE.match(x.get("text") or "")
            if m:
                printed = m.group(1)
                break
        body = [b for b in bl if b.get("kind") != "header_footer"]
        sec = []
        if body and body[0].get("section") and body[0].get("kind") != "heading":
            sec.append(body[0]["section"] + "（续）")
        sec += [b.get("text") for b in body if b.get("kind") in ("heading", "title")]
        kinds = {}
        for b in body:
            kinds[b.get("kind")] = kinds.get(b.get("kind"), 0) + 1
        if p.get("unreadable"):
            status = p["unreadable"]
        elif p.get("ocr_used"):
            status = "ocr"
        elif cov.get(n) is not None and cov[n] < 0.9:
            status = "low_coverage"
        elif (p.get("garbled_ratio") or 0) > 0.1:
            status = "garbled"
        else:
            status = "ok"
        item = {
            "source_id": source_id, "source_file": source_file,
            "page": n, "printed_page": printed,
            "size": rint([p.get("width"), p.get("height")]),
            "columns": p.get("columns"),
            "text_layer": bool(p.get("has_text_layer")),
            "ocr": bool(p.get("ocr_used")),
            "coverage": cov.get(n), "extraction": status,
            "n_blocks": len(bl),
            "block_range": [bl[0].get("unit_id"), bl[-1].get("unit_id")] if bl else None,
            "content": sec[:12], "kinds": kinds,
            "headers": heads, "footers": foots,
        }
        if n in previews:
            item["preview"] = previews[n]
        inv.append(item)
    return inv


def unreadable_from(pages, audit, previews, blocks, source_id="S1", source_file=""):
    cov = {p.get("page"): p.get("coverage") for p in (audit or {}).get("pages", [])}
    refs = uncaptioned_refs(blocks)
    out = []
    for p in pages:
        n = p.get("page")
        reason = p.get("unreadable")
        if not reason and cov.get(n) is not None and cov[n] < 0.9:
            reason = "low_coverage"
        elif not reason and (p.get("garbled_ratio") or 0) > 0.1:
            reason = "garbled"
        if not reason:
            continue
        item = {
            "source_id": source_id, "source_file": source_file,
            "page": n,
            "bbox": rint([0, 0, p.get("width") or 0, p.get("height") or 0]) if (p.get("unreadable") or reason == "garbled") else None,
            "reason": reason,
        }
        if reason == "no_text_layer_and_no_ocr":
            item["detail"] = "整页没有文字层，环境没有可用 OCR；文字未抽取，未凭图推断内容"
            item["handoff"] = "按预览人工识读，或在有 tesseract 的环境运行 /skills/weekly-skill/scripts/pdf_layout.py \"$PDF\" --ocr force --pages %d" % n
        elif reason == "low_coverage":
            item["detail"] = "提取覆盖率 %.2f < 0.90，可能漏了旋转文字、文本框或边注" % cov[n]
            item["handoff"] = "pdftotext -layout -f %d -l %d \"$PDF\" - 对照补录" % (n, n)
        elif reason == "garbled":
            item["detail"] = "页面文字层乱码比例 %.2f > 0.10，建议 OCR 或对照预览核对" % (p.get("garbled_ratio") or 0)
            item["handoff"] = "/skills/weekly-skill/scripts/pdf_layout.py \"$PDF\" --ocr force --pages %d 或对照预览核对" % n
        else:
            item["detail"] = reason
        if n in previews:
            item["preview"] = previews[n]
        if p.get("unreadable") and refs:
            item["possible_refs"] = refs[:5]
        out.append(item)
    return out


# ---------- Clean Workspace Markdown Rendering ----------

def _join_continuation(a, b):
    a, b = (a or "").rstrip(), (b or "").lstrip()
    if a.endswith("-") and len(a) >= 2 and a[-2].isalpha() and b[:1].islower():
        return a[:-1] + b
    if re.search(r"[\u4e00-\u9fff]$", a) and re.match(r"^[\u4e00-\u9fff]", b):
        return a + b
    return a + " " + b


def _anchor_tag(unit):
    uid = unit.get("unit_id") or ""
    sid = unit.get("source_id") or "S1"
    pg = unit.get("page")
    m = re.search(r"-b(\d+)$", uid)
    blk = ("b" + m.group(1)) if m else uid
    return "[%s p.%s, %s]" % (sid, pg, blk)


def render_clean_document(sources_blocks, unreadable_regions):
    """Render de-noised reading-order Markdown with native [S1 p.X, bY] anchors."""
    parts = []
    multi = len(sources_blocks) > 1
    unread_by_src = {}
    for u in unreadable_regions:
        unread_by_src.setdefault(u.get("source_id", "S1"), []).append(u)

    for src_id, src_file, units in sources_blocks:
        if multi:
            parts.append("# Source %s: %s" % (src_id, os.path.basename(src_file)))
        by_id = {u.get("unit_id"): u for u in units if u.get("unit_id")}
        fig_run = []

        def flush_fig():
            if fig_run:
                anchors = " ".join(_anchor_tag(u) for u in fig_run)
                labels = " | ".join((u.get("text_markup") or u.get("text") or "").strip() for u in fig_run)
                parts.append("%s\n> Figure labels: %s" % (anchors, labels))
                fig_run.clear()

        for b in units:
            kind = b.get("kind")
            if kind == "header_footer" or b.get("continued_from"):
                continue
            if kind == "figure_text":
                fig_run.append(b)
                continue
            flush_fig()
            anchors = [_anchor_tag(b)]
            content = (b.get("text_markup") or b.get("text") or "").strip()
            nxt = b.get("continues_in")
            visited = {b.get("unit_id")}
            while nxt and nxt in by_id and nxt not in visited:
                visited.add(nxt)
                nb = by_id[nxt]
                anchors.append(_anchor_tag(nb))
                content = _join_continuation(content, nb.get("text_markup") or nb.get("text") or "")
                nxt = nb.get("continues_in")
            anchor_line = " ".join(anchors)
            if kind == "title":
                parts.append("%s\n# %s" % (anchor_line, content))
            elif kind == "heading":
                lvl = min(6, max(2, int(b.get("level") or 1) + 1))
                parts.append("%s\n%s %s" % (anchor_line, "#" * lvl, content))
            elif kind == "caption":
                parts.append("%s\n*%s*" % (anchor_line, content))
            elif kind == "equation":
                parts.append("%s\n```math\n%s\n```" % (anchor_line, content))
            else:
                parts.append("%s\n%s" % (anchor_line, content))
        flush_fig()
        for u in unread_by_src.get(src_id, []):
            parts.append("[%s p.%s, unreadable] > Unreadable page/region (%s): %s%s" % (
                src_id, u.get("page"), u.get("reason"), u.get("detail") or "",
                (" | preview: " + u["preview"]) if u.get("preview") else "",
            ))
    return ("\n\n".join(parts) + "\n") if parts else ""


def _esc_md_cell(val):
    return str(val if val is not None else "").replace("\r\n", " ").replace("\n", " ").replace("|", "\\|").strip()


def render_tables_and_equations_md(tables, equations):
    lines = ["# Tables and Equations Summary", ""]
    lines.append("## Tables (%d)" % len(tables))
    lines.append("")
    if not tables:
        lines.append("_No tables detected in the parsed PDF(s)._")
        lines.append("")
    for t in tables:
        title = t.get("label") or t.get("table_id")
        cap = t.get("caption") or "(no caption)"
        segs = ", ".join("p.%s(%s)" % (s.get("page"), s.get("table_unit_id") or "-") for s in (t.get("segments") or []))
        lines.append("### %s — %s" % (title, cap))
        lines.append("- `table_id`: `%s` | `source_id`: `%s` | rows: %d | cols: %d | segments: %s%s%s" % (
            t.get("table_id"), t.get("source_id", "S1"), t.get("n_rows", 0), t.get("n_cols", 0),
            segs or "-", (" | csv: `%s`" % t["csv"]) if t.get("csv") else "",
            " | image_table: true" if t.get("image_table") else "",
        ))
        cols = t.get("columns") or []
        if cols:
            lines.append("")
            lines.append("| Row# | " + " | ".join(_esc_md_cell(c) for c in cols) + " |")
            lines.append("| --- | " + " | ".join("---" for _ in cols) + " |")
            for idx, row in enumerate(t.get("rows") or [], 1):
                padded = list(row) + [""] * max(0, len(cols) - len(row))
                lines.append("| %d | " % idx + " | ".join(_esc_md_cell(c) for c in padded[:len(cols)]) + " |")
        if t.get("notes"):
            lines.append("")
            lines.append("**Table Notes (MUST read before citing values):**")
            for n in t["notes"]:
                lines.append("- `[%s p.%s]` %s" % (n.get("unit_id"), n.get("page"), n.get("text")))
        lines.append("")

    lines.append("## Equations (%d)" % len(equations))
    lines.append("")
    if not equations:
        lines.append("_No standalone numbered/displayed equations detected in the parsed PDF(s)._")
        lines.append("")
    for eq in equations:
        num = eq.get("number") or "(unnumbered)"
        lines.append("- **%s** `[%s p.%s]` (%s): `%s`" % (
            num, eq.get("unit_id"), eq.get("page"), eq.get("section") or "-", eq.get("expression"),
        ))
        if eq.get("text") and eq.get("text") != eq.get("expression"):
            lines.append("  - raw: `%s`" % eq["text"])
    lines.append("")
    return "\n".join(lines)


def rewrite_source_prefix(obj_list, src_id):
    if src_id == "S1":
        return
    pat = re.compile(r"^S1-(p\d+-b\d+)$")
    for item in obj_list:
        if not isinstance(item, dict):
            continue
        item["source_id"] = src_id
        for k in ("unit_id", "continued_from", "continues_in", "figure_caption"):
            v = item.get(k)
            if isinstance(v, str):
                item[k] = pat.sub(src_id + r"-\1", v)


# ---------- Main Pipeline ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"),
                    help="Read-only symmetry flag; parse_pdf_pro.py never writes to --output")
    ap.add_argument("--pdf", action="append", help="Optional explicit PDF path(s)")
    ap.add_argument("--pages", help="Optional page range filter, e.g. 1-5,8")
    ap.add_argument("--ocr", choices=("auto", "off", "force"), default="auto")
    ap.add_argument("--ocr-lang", default="eng")
    ap.add_argument("--backend", choices=("auto", "pymupdf", "pdftotext"), default="auto")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()

    W = os.path.realpath(os.path.abspath(a.work))
    O_real = os.path.realpath(os.path.abspath(a.output))
    if W == O_real or W.startswith(O_real + os.sep):
        raise SystemExit("Safety check: --work (%s) must be isolated from --output (%s)" % (W, O_real))
    os.makedirs(W, exist_ok=True)
    sub_tmp = os.path.join(W, "_tmp")
    os.makedirs(sub_tmp, exist_ok=True)
    py = sys.executable

    case_path = os.path.join(a.input, "case.json")
    task_path = os.path.join(a.input, "task.md")
    case_obj = load_json(case_path, {}) or {}
    task_md = open(task_path, encoding="utf-8", errors="replace").read() if os.path.isfile(task_path) else ""
    contract_summary = extract_contract(case_obj, task_md)

    pdfs = discover_pdfs(a.input, a.pdf, task_md)
    tool_failures = []
    pdf_files_meta = []
    all_blocks = []
    sources_blocks = []
    sources_struct = []
    all_pages_inv = []
    all_unread = []
    all_tables = []
    all_continuations = []
    all_possible_refs = []
    pages_total = 0
    text_pages_count = 0
    ocr_pages_count = 0
    backends_used = []

    if not pdfs:
        tool_failures.append("no_pdf_found_in_%s" % a.input)

    previews_dir = os.path.join(W, "previews")
    tables_dir = os.path.join(W, "tables")
    os.makedirs(tables_dir, exist_ok=True)
    staging_root = os.path.join(W, "_staging")
    os.makedirs(staging_root, exist_ok=True)

    def copy_atomic(src_f, dst_f):
        parent = os.path.dirname(os.path.abspath(dst_f))
        os.makedirs(parent, exist_ok=True)
        fd, tmp_p = tempfile.mkstemp(prefix=".copy_", dir=parent)
        os.close(fd)
        try:
            shutil.copyfile(src_f, tmp_p)
            os.replace(tmp_p, dst_f)
        finally:
            if os.path.exists(tmp_p):
                os.unlink(tmp_p)

    for idx, pdf_path in enumerate(pdfs, 1):
        src_id = "S%d" % idx
        if not os.path.isfile(pdf_path):
            tool_failures.append("%s: missing file %s" % (src_id, pdf_path))
            pdf_files_meta.append({"source_id": src_id, "path": pdf_path, "exists": False})
            continue
        encrypted = is_pdf_encrypted(pdf_path)
        if encrypted:
            msg = "%s (%s) is password-encrypted; run qpdf --decrypt in.pdf /app/work/dec.pdf" % (src_id, os.path.basename(pdf_path))
            tool_failures.append(msg)
            pdf_files_meta.append({"source_id": src_id, "path": pdf_path, "encrypted": True, "remediation": msg})
            continue

        stage = tempfile.mkdtemp(prefix=src_id + "_", dir=staging_root)
        checks_dir = os.path.join(stage, "checks")
        os.makedirs(checks_dir, exist_ok=True)
        pages_arg = ["--pages", a.pages] if a.pages else []

        # 1. pdf_layout (with graceful fallback to pdftotext backend / raw pdftotext)
        rc, _, err = run_sub(
            [py, os.path.join(HERE, "pdf_layout.py"), pdf_path, "--out-dir", stage,
             "--ocr", a.ocr, "--ocr-lang", a.ocr_lang, "--backend", a.backend,
             "--report", os.path.join(checks_dir, "pdf_layout.json")] + pages_arg,
            timeout=420, tmp_dir=sub_tmp,
        )
        if rc != 0 and a.backend == "auto":
            tool_failures.append("%s pdf_layout(auto): %s -> fallback pdftotext" % (src_id, first_error(err)))
            stage_fb = tempfile.mkdtemp(prefix=src_id + "_fb_", dir=staging_root)
            checks_dir = os.path.join(stage_fb, "checks")
            os.makedirs(checks_dir, exist_ok=True)
            stage = stage_fb
            rc, _, err = run_sub(
                [py, os.path.join(HERE, "pdf_layout.py"), pdf_path, "--out-dir", stage,
                 "--ocr", a.ocr, "--ocr-lang", a.ocr_lang, "--backend", "pdftotext",
                 "--report", os.path.join(checks_dir, "pdf_layout.json")] + pages_arg,
                timeout=420, tmp_dir=sub_tmp,
            )
        if rc != 0:
            tool_failures.append("%s pdf_layout: %s" % (src_id, first_error(err)))

        blocks_path = os.path.join(stage, "blocks.jsonl")
        pages_path = os.path.join(stage, "pages.json")
        src_blocks = load_jsonl(blocks_path)
        src_pages = load_json(pages_path, []) or []
        if not src_pages and not src_blocks:
            src_pages, src_blocks = fallback_pdftotext_pages(pdf_path, pages_spec=a.pages)
            if src_pages:
                tool_failures.append("%s used raw pdftotext fallback" % src_id)

        # 2. pdf_tables
        tb_backend = {"auto": "auto", "pymupdf": "pymupdf", "pdftotext": "words"}[a.backend]
        rc_t, _, err_t = run_sub(
            [py, os.path.join(HERE, "pdf_tables.py"), pdf_path, "--out-dir", stage,
             "--backend", tb_backend, "--report", os.path.join(checks_dir, "pdf_tables.json")] + pages_arg,
            timeout=240, tmp_dir=sub_tmp,
        )
        if rc_t != 0 and tb_backend == "auto":
            tool_failures.append("%s pdf_tables(auto): %s -> fallback words" % (src_id, first_error(err_t)))
            rc_t, _, err_t = run_sub(
                [py, os.path.join(HERE, "pdf_tables.py"), pdf_path, "--out-dir", stage,
                 "--backend", "words", "--report", os.path.join(checks_dir, "pdf_tables.json")] + pages_arg,
                timeout=240, tmp_dir=sub_tmp,
            )
        if rc_t != 0:
            tool_failures.append("%s pdf_tables: %s" % (src_id, first_error(err_t)))

        # 3. pdf_audit
        tables_path = os.path.join(stage, "tables.json")
        audit = {}
        if os.path.isfile(blocks_path):
            cmd_a = [py, os.path.join(HERE, "pdf_audit.py"), "--pdf", pdf_path, "--blocks", blocks_path,
                     "--report", os.path.join(checks_dir, "pdf_audit.json")]
            if os.path.isfile(tables_path):
                cmd_a += ["--tables", tables_path]
            rc_a, _, err_a = run_sub(cmd_a, timeout=180, tmp_dir=sub_tmp)
            if rc_a != 0:
                tool_failures.append("%s pdf_audit: %s" % (src_id, first_error(err_a)))
            audit = load_json(os.path.join(checks_dir, "pdf_audit.json"), {}) or {}

        rewrite_source_prefix(src_blocks, src_id)

        # 4. render_pages (up to 8 key pages)
        previews = {}
        if not a.no_render and src_pages:
            want = [p["page"] for p in src_pages[:3]]
            cov = {p.get("page"): p.get("coverage") for p in audit.get("pages", [])}
            for p in src_pages:
                if p.get("unreadable") or (cov.get(p["page"]) is not None and cov[p["page"]] < 0.9):
                    want.append(p["page"])
            want += [b["page"] for b in src_blocks if b.get("kind") in ("table", "equation")]
            want = sorted(set(want))[:8]
            if want:
                pv_stage = os.path.join(stage, "previews")
                rc_r, _, err_r = run_sub(
                    [py, os.path.join(HERE, "render_pages.py"), pdf_path,
                     "--pages", ",".join(map(str, want)), "--dpi", "90", "--out-dir", pv_stage],
                    timeout=180, tmp_dir=sub_tmp,
                )
                if rc_r != 0:
                    tool_failures.append("%s render_pages: %s" % (src_id, first_error(err_r)))
                os.makedirs(previews_dir, exist_ok=True)
                for fpath in sorted(glob.glob(os.path.join(pv_stage, "page-*.png"))):
                    m = re.search(r"page-0*([0-9]+)\.png$", fpath)
                    if m:
                        pno = int(m.group(1))
                        out_name = os.path.basename(fpath) if len(pdfs) == 1 else "%s_%s" % (src_id, os.path.basename(fpath))
                        copy_atomic(fpath, os.path.join(previews_dir, out_name))
                        previews[pno] = "previews/" + out_name

        raw_tables = load_json(tables_path, []) or []
        id_prefix = "" if len(pdfs) == 1 else (src_id + "_")
        src_tables = logical_tables(raw_tables, src_blocks, source_id=src_id, id_prefix=id_prefix)
        for st in src_tables:
            if st.get("csv"):
                csv_src = os.path.join(stage, st["csv"])
                if os.path.isfile(csv_src):
                    csv_name = os.path.basename(csv_src) if len(pdfs) == 1 else "%s_%s" % (src_id, os.path.basename(csv_src))
                    copy_atomic(csv_src, os.path.join(tables_dir, csv_name))
                    st["csv"] = "tables/" + csv_name

        layout_rep = load_json(os.path.join(checks_dir, "pdf_layout.json"), {}) or {}
        for c in (layout_rep.get("continuations") or []):
            cc = dict(c, source_id=src_id)
            if src_id != "S1":
                for ck in ("from", "to"):
                    if isinstance(cc.get(ck), str):
                        cc[ck] = re.sub(r"^S1-", src_id + "-", cc[ck])
            all_continuations.append(cc)

        src_inv = page_inventory_from(src_pages, src_blocks, audit, previews, source_id=src_id, source_file=pdf_path)
        src_unread = unreadable_from(src_pages, audit, previews, src_blocks, source_id=src_id, source_file=pdf_path)
        src_refs = uncaptioned_refs(src_blocks)
        for rf in src_refs:
            all_possible_refs.append(dict(rf, source_id=src_id))
        if src_blocks:
            sources_struct.append(dict(structure_from(src_blocks), source_id=src_id, source_file=pdf_path, possible_refs=src_refs))

        all_blocks.extend(src_blocks)
        sources_blocks.append((src_id, pdf_path, src_blocks))
        all_pages_inv.extend(src_inv)
        all_unread.extend(src_unread)
        all_tables.extend(src_tables)

        pages_total += len(src_pages)
        text_pages_count += sum(1 for p in src_pages if p.get("has_text_layer") and not p.get("unreadable"))
        ocr_pages_count += sum(1 for p in src_pages if p.get("ocr_used"))
        be = src_pages[0].get("backend") if src_pages else None
        if be and be not in backends_used:
            backends_used.append(be)

        pdf_files_meta.append({
            "source_id": src_id, "path": pdf_path, "basename": os.path.basename(pdf_path),
            "encrypted": False, "pages": len(src_pages), "blocks": len(src_blocks),
            "tables": len(src_tables), "unreadable_pages": [u["page"] for u in src_unread],
        })

    eqs = equations_from(all_blocks)
    figs = figures_from(all_blocks)
    struct = structure_from(all_blocks) if all_blocks else {
        "title": None, "front_matter": [], "abstract": [], "keywords": None,
        "sections": [], "footnotes": [], "references": [],
    }
    possible_refs = all_possible_refs

    all_pages_scanned = bool(pages_total) and not all_blocks and len(all_unread) >= pages_total
    pstate = "failed" if (not all_blocks and not all_pages_scanned) else ("partial" if all_unread or tool_failures else "ok")
    parse_status = {
        "value": pstate,
        "all_unreadable": all_pages_scanned,
        "pages_total": pages_total,
        "pages_with_text_count": text_pages_count,
        "pages_ocr_count": ocr_pages_count,
        "pages_unreadable_count": len(all_unread),
        "backend": backends_used[0] if len(backends_used) == 1 else (backends_used or None),
        "tool_failures": tool_failures,
    }

    contract_summary["pdf_files"] = pdf_files_meta
    contract_summary["tool_failures"] = tool_failures

    page_inventory_doc = {
        "parse_status": parse_status,
        "pages": all_pages_inv,
        "unreadable_regions": all_unread,
    }
    structure_doc = dict(
        struct,
        parse_status=parse_status,
        unreadable_regions=all_unread,
        continuations=all_continuations,
        figures=figs,
        equations=eqs,
        possible_refs=possible_refs,
        sources=sources_struct,
    )

    # Write 4 dedicated workspace files + supporting structured indices in $WORK
    atomic_write_json(os.path.join(W, "contract_summary.json"), contract_summary)
    atomic_write_json(os.path.join(W, "page_inventory.json"), page_inventory_doc)
    atomic_write_json(os.path.join(W, "structure.json"), structure_doc)
    atomic_write_text(os.path.join(W, "blocks.jsonl"),
                      "".join(json.dumps(b, ensure_ascii=False) + "\n" for b in all_blocks))
    atomic_write_text(os.path.join(W, "clean_document.md"),
                      render_clean_document(sources_blocks, all_unread))
    atomic_write_json(os.path.join(W, "tables_logical.json"), all_tables)
    atomic_write_text(os.path.join(W, "tables_and_equations.md"),
                      render_tables_and_equations_md(all_tables, eqs))

    # Compact stdout summary
    print("== contract_summary (%s, %d fields) ==" % (contract_summary["contract_where"], len(contract_summary["fields"])))
    for f in contract_summary["fields"]:
        print("  %-18s %-8s req=%s" % (f["name"], f.get("type") or "?", f.get("required")))
    if contract_summary.get("status_enum"):
        print("  status_enum: %s" % contract_summary["status_enum"])
    if contract_summary["task_questions"]:
        print("  task_questions (%d): %s" % (
            len(contract_summary["task_questions"]),
            "; ".join("%s=%s" % (q["id"], q["question"][:60]) for q in contract_summary["task_questions"][:6]),
        ))
    print("== parse_status=%s | pdfs=%d | pages=%d | unreadable=%d | continuations=%d | tables=%d | equations=%d ==" % (
        pstate, len(pdfs), pages_total, len(all_unread), len(all_continuations), len(all_tables), len(eqs),
    ))
    for u in all_unread:
        print("  unreadable: %s p.%s (%s) -> %s" % (u.get("source_id"), u.get("page"), u.get("reason"), u.get("preview") or "no-preview"))
    if tool_failures:
        print("  tool_failures: %s" % " | ".join(tool_failures[:5]))
    print("== workspace ready ==")
    print("  1. %s" % os.path.join(W, "contract_summary.json"))
    print("  2. %s (+ structure.json)" % os.path.join(W, "page_inventory.json"))
    print("  3. %s (+ blocks.jsonl)" % os.path.join(W, "clean_document.md"))
    print("  4. %s (+ tables_logical.json, tables/*.csv)" % os.path.join(W, "tables_and_equations.md"))


if __name__ == "__main__":
    main()
