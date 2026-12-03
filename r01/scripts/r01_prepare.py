#!/usr/bin/env python3
"""r01 一条命令完成机械步骤：probe → pdf_layout → pdf_tables → pdf_audit → render_pages → 组装并交付。

用法：
  python3 r01_prepare.py [PDF] [--pages 1-5] [--ocr auto|off|force] [--md-name article.md] [--no-render]

做的事（都是机械步骤，判断留给模型）：
1. 没有 $CASE_WORK_DIR/probe.json 时先运行 common/probe.py（读 output_contract、写 result.json 骨架）。
   页眉页脚不进 blocks 字段（它们在 page_inventory 的 headers/footers 和交付的 blocks.jsonl 里）。
2. 依次运行版面解析、表格抽取、逐页审计、页面渲染（前 3 页 + 含表格/公式/无文字层的页，最多 8 页）。
   某一步失败时打印首条错误并继续，后面能做的照做。
3. 由 blocks.jsonl / tables.json / pages.json 组装精简结构，写到 $CASE_WORK_DIR/r01/：
   blocks_slim.json（每块只留 unit_id、kind、page、bbox、section、text 及必要的续接/上下标/题注键）、
   tables_logical.json（续表合并后的逻辑表：题注、两层表头展开后的列名、数据行、表注、分段定位）、
   equations.json、figures.json、page_inventory.json、structure.json、unreadable_regions.json、
   questions.json（task.md 里识别出的问题骨架，供作答）。
4. 按契约字段名和说明把能确定的字段写进 result.json（数组/对象内联，字符串写交付文件路径）；
   契约没点名的结构写进交付文件 structure.json。parse_status 和 unreadable_regions 也写进 result.json。
5. 交付：Markdown 全文（task.md 点名的 .md 文件名优先）、blocks.jsonl、tables.json、tables/*.csv、
   page_inventory.json、structure.json、previews/。
6. status 先记 partial（原因以 [r01_prepare] 开头），r01_finish.py 收尾时按契约字段重新判定。
stdout：契约字段清单（名称/类型/去向/是否已填）、逐页文字层与覆盖率、异常页、续接、表格、公式、问题。
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, "common")
if not os.path.isdir(COMMON):  # 仓库布局：r01/scripts 与 common/ 同在仓库根下
    COMMON = os.path.join(os.path.dirname(os.path.dirname(HERE)), "common")
MARK = "[r01_prepare]"
BBOX_NOTE = "PDF 点坐标，左上角为原点，[x0, y0, x1, y1]"
SLIM_KEEP = ("level", "continued_from", "continues_in", "figure_caption", "ocr", "ocr_conf", "confidence")
CAPTION_LABEL = re.compile(r"^\s*((?:Fig(?:ure)?s?\.?|Table|Plate|Scheme|Algorithm|Chart|Exhibit|图|表)\s*"
                           r"(?:S|A)?[0-9]+[A-Za-z]?)", re.I)
REF_LABEL = re.compile(r"\b((?:Fig(?:ure)?s?\.?|Table|Plate|Scheme)\s*(?:S|A)?[0-9]+[A-Za-z]?)\b")
NOTE_START = re.compile(r"^\s*(Notes?\b|Source[s]?\b|注[:：]|资料来源|数据来源|[a-z*†‡§]\s*[,.):：]|[a-z*†‡§]\s+\S)")
PRINTED_PAGE = re.compile(r"^\s*(?:Page\s+|p\.\s*|第\s*)?([0-9]{1,4}|[ivxlcdm]{1,7}|[A-Z]?S?[0-9]{1,3})(?:\s*页)?\s*$", re.I)
EQ_NUMBER = re.compile(r"\(\s*([0-9]+[a-z]?|[A-Z]?[0-9]+(?:\.[0-9]+)?)\s*\)\s*$")


def env_dir(name, default):
    return os.environ.get(name) or default


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj, indent=1):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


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


def run(cmd, timeout=300):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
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


# ---------- 组装 ----------

def slim_block(b):
    kind = b.get("kind")
    out = {"unit_id": b.get("unit_id"), "kind": kind, "page": b.get("page"), "bbox": rint(b.get("bbox")),
           "section": None if kind == "header_footer" else b.get("section"), "text": b.get("text", "")}
    if b.get("text_markup") and b.get("text_markup") != b.get("text"):
        out["text_markup"] = b["text_markup"]
    for k in SLIM_KEEP:
        if b.get(k) not in (None, "", [], False):
            out[k] = b[k]
    return out


def flatten_columns(header_rows, n_cols):
    """多层表头展开：上层空格向右继承（合并单元格），同列各层用 " / " 连接。"""
    if not header_rows:
        return ["col%d" % (i + 1) for i in range(n_cols)], []
    filled = []
    for row in header_rows:
        row = list(row) + [""] * (n_cols - len(row))
        cur, new = "", []
        for i, c in enumerate(row[:n_cols]):
            c = (c or "").strip()
            if c:
                cur = c
            new.append(c if (c or len(header_rows) == 1 or row is header_rows[-1]) else cur)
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


def find_table_block(blocks, page, bbox):
    best, score = None, 0.0
    for b in blocks:
        if b.get("page") == page and b.get("kind") == "table":
            s = overlap(b.get("bbox"), bbox) + overlap(bbox, b.get("bbox"))
            if s > score:
                best, score = b, s
    return best


def find_caption_block(blocks, page, caption):
    if not caption:
        return None
    for b in blocks:
        if b.get("page") == page and b.get("kind") == "caption" and b.get("text", "").strip() == caption.strip():
            return b
    for b in blocks:
        if b.get("page") == page and b.get("kind") == "caption" and caption.strip()[:20] in b.get("text", ""):
            return b
    return None


def table_notes(blocks, table_block):
    """表注：阅读顺序上紧跟表格块、以 Note/注/上标字母开头的块（最多 3 块）。"""
    if not table_block:
        return []
    idx = next((i for i, b in enumerate(blocks) if b.get("unit_id") == table_block.get("unit_id")), None)
    notes = []
    if idx is None:
        return notes
    for b in blocks[idx + 1: idx + 4]:
        if b.get("kind") == "header_footer":
            continue
        if b.get("page") != table_block.get("page") or b.get("kind") not in ("paragraph", "footnote", "table_note"):
            break
        if not NOTE_START.match(b.get("text", "")):
            break
        notes.append({"unit_id": b.get("unit_id"), "page": b.get("page"), "bbox": rint(b.get("bbox")),
                      "text": b.get("text", "")})
    return notes


def logical_tables(raw, blocks):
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
            tb = find_table_block(blocks, p.get("page"), p.get("bbox"))
            cb = find_caption_block(blocks, p.get("page"), p.get("caption"))
            seg = {"segment": k + 1, "page": p.get("page"), "bbox": rint(p.get("bbox")),
                   "table_unit_id": tb.get("unit_id") if tb else None,
                   "caption_unit_id": cb.get("unit_id") if cb else None,
                   "caption": p.get("caption"), "data_rows": [start, start + n_data - 1] if n_data else []}
            if k > 0 and p_hr:
                seg["repeated_header"] = True
            segs.append(seg)
            start += n_data
        last_tb = find_table_block(blocks, parts[-1].get("page"), parts[-1].get("bbox")) if parts else None
        notes = table_notes(blocks, last_tb)
        if len(parts) > 1:
            for p in parts[:-1]:
                for n in table_notes(blocks, find_table_block(blocks, p.get("page"), p.get("bbox"))):
                    if n not in notes:
                        notes.insert(0, n)
        cap = t.get("caption") or ""
        m = CAPTION_LABEL.match(cap)
        item = {"table_id": tid, "label": m.group(1) if m else None, "caption": cap or None,
                "columns": columns, "header_rows": rows[:hr], "rows": data,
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
        num = m.group(1) if m else None
        expr = EQ_NUMBER.sub("", mk).strip() if num else mk.strip()
        eqs.append({"number": "(%s)" % num if num else None, "expression": expr, "text": raw,
                    "unit_id": b.get("unit_id"), "page": b.get("page"), "bbox": rint(b.get("bbox")),
                    "section": b.get("section")})
    return eqs


def figures_from(blocks, pages):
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
        figs.append({"label": label, "caption": b.get("text"), "unit_id": b.get("unit_id"), "page": b.get("page"),
                     "caption_bbox": rint(b.get("bbox")), "region_bbox": rint(region),
                     "figure_text_unit_ids": [x.get("unit_id") for x in inner]})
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
        sections.append({"level": h.get("level") or 1, "number": m.group(1).rstrip(".") if m else None,
                         "title": m.group(2) if m else txt, "unit_id": h.get("unit_id"), "page": h.get("page"),
                         "bbox": rint(h.get("bbox"))})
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
    refs = [{"unit_id": b.get("unit_id"), "page": b.get("page"), "text": b.get("text")}
            for b in blocks if b.get("kind") == "reference"]
    notes = [{"unit_id": b.get("unit_id"), "page": b.get("page"), "bbox": rint(b.get("bbox")), "text": b.get("text")}
             for b in blocks if b.get("kind") == "footnote"]
    return {"title": {"unit_id": title.get("unit_id"), "page": title.get("page"), "text": title.get("text")}
            if title else None, "front_matter": front, "abstract": abstract, "keywords": keywords,
            "sections": sections, "footnotes": notes, "references": refs}


def page_inventory_from(pages, blocks, audit, previews):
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
        item = {"page": n, "printed_page": printed, "size": rint([p.get("width"), p.get("height")]),
                "columns": p.get("columns"), "text_layer": bool(p.get("has_text_layer")),
                "ocr": bool(p.get("ocr_used")), "coverage": cov.get(n), "extraction": status,
                "n_blocks": len(bl), "block_range": [bl[0].get("unit_id"), bl[-1].get("unit_id")] if bl else None,
                "content": sec[:12], "kinds": kinds, "headers": heads, "footers": foots}
        if n in previews:
            item["preview"] = previews[n]
        inv.append(item)
    return inv


def uncaptioned_refs(blocks):
    """正文提到、但没有对应题注的图表标签（常见于只有图像的附页）。"""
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


def unreadable_from(pages, audit, previews, blocks):
    cov = {p.get("page"): p.get("coverage") for p in (audit or {}).get("pages", [])}
    refs = uncaptioned_refs(blocks)
    out = []
    for p in pages:
        n = p.get("page")
        reason = p.get("unreadable")
        if not reason and cov.get(n) is not None and cov[n] < 0.9:
            reason = "low_coverage"
        if not reason:
            continue
        item = {"page": n, "bbox": rint([0, 0, p.get("width") or 0, p.get("height") or 0]) if p.get("unreadable")
                else None, "reason": reason}
        if reason == "no_text_layer_and_no_ocr":
            item["detail"] = "整页没有文字层，环境没有可用 OCR；文字未抽取，未凭图推断内容"
            item["handoff"] = "按预览人工识读，或在有 tesseract 的环境运行 pdf_layout.py --ocr force --pages %d" % n
        elif reason == "low_coverage":
            item["detail"] = "提取覆盖率 %.2f < 0.90，可能漏了旋转文字、文本框或边注" % cov[n]
            item["handoff"] = "pdftotext -layout -f %d -l %d PDF - 对照补录" % (n, n)
        else:
            item["detail"] = reason
        if n in previews:
            item["preview"] = previews[n]
        if p.get("unreadable") and refs:
            item["possible_refs"] = refs[:5]
        out.append(item)
    return out


# ---------- 契约映射 ----------

def classify(field):
    """契约字段 → 自动结构的键（None 表示需要模型自己写）。"""
    n = field["name"].lower()
    d = (field.get("description") or "").lower()
    t = field.get("type")
    if n in ("case_id", "status", "status_reason", "uncertainty", "evidence", "verification"):
        return None
    if t in ("integer", "number", "boolean"):
        return None
    if re.search(r"answer|qa\b|\bqa_|question|count|num_|_num\b|total_|^has_|^is_|check|verif|summary|analysis", n):
        return None
    if re.search(r"page_?(inventory|status|map|list|info)|^pages?$|页清单|逐页", n + " " + d) and "markdown" not in d:
        return "page_inventory"
    if re.search(r"table", n):
        return "tables"
    if re.search(r"equation|formula|math", n):
        return "equations"
    if re.search(r"figure|image|plate", n):
        return "figures"
    if re.search(r"block|unit|paragraph|segment|chunk|reading_order", n):
        return "blocks"
    if re.search(r"reference|bibliograph|citation", n):
        return "references"
    if re.search(r"footnote", n):
        return "footnotes"
    if re.search(r"section|heading|outline|toc|hierarchy", n):
        return "sections"
    if re.search(r"unreadable|illegible", n):
        return "unreadable_regions"
    if re.search(r"abstract", n):
        return "abstract"
    if re.search(r"^(meta|metadata|document_meta|front_?matter|bibliographic)$", n):
        return "meta"
    if re.search(r"structure", n):
        return "structure"
    if t == "string" and (re.search(r"article|markdown|^md|full_?text|document|^text_path", n) or
                          re.search(r"markdown|\.md\b|通读|全文", d)):
        return "markdown"
    return None


def md_name_from(task_md, contract_fields, override):
    if override:
        return override
    skip_md = ("task.md", "readme.md", "skill.md", "changelog.md")
    for m in re.finditer(r"`([^`\s/]+\.md)`", task_md or ""):
        if m.group(1).lower() not in skip_md:
            return m.group(1)
    for m in re.finditer(r"(?<![/\w.-])([A-Za-z0-9_.-]+\.md)\b", task_md or ""):
        if m.group(1).lower() not in skip_md:
            return m.group(1)
    for f in contract_fields:
        m = re.search(r"([A-Za-z0-9_.-]+\.md)\b", f.get("description") or "")
        if m and m.group(1).lower() not in skip_md:
            return m.group(1)
    for f in contract_fields:
        if classify(f) == "markdown" and re.match(r"^[a-z][a-z0-9_]*$", f["name"]):
            return f["name"] + ".md"
    return "document.md"


def questions_from(task_md):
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
    return [{"id": "Q%d" % (i + 1), "question": q, "answer": None,
             "evidence": [{"page": None, "unit_id": None, "quote": ""}]} for i, q in enumerate(qs)]


def named_files(task_md):
    names = []
    for m in re.finditer(r"`([^`\s/]+\.(?:md|json|jsonl|csv|tsv|txt|html|xml|tex|bib))`", task_md or ""):
        n = m.group(1)
        if n.lower() not in ("task.md", "case.json", "result.json") and n not in names:
            names.append(n)
    return names


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", nargs="?", help="默认取输入目录里的 PDF（task.md 点名的优先）")
    ap.add_argument("--pages", help="只解析这些页，如 1-5,8")
    ap.add_argument("--ocr", choices=("auto", "off", "force"), default="auto")
    ap.add_argument("--ocr-lang", default="eng")
    ap.add_argument("--md-name", help="Markdown 全文的交付文件名（默认按 task.md / 契约推断）")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--backend", choices=("auto", "pymupdf", "pdftotext"), default="auto",
                    help="版面解析后端（默认自动：有 PyMuPDF 用它，否则 pdftotext）")
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    a = ap.parse_args()
    W, O = a.work, a.output
    R = os.path.join(W, "r01")
    for d in (W, O, R, os.path.join(W, "checks")):
        os.makedirs(d, exist_ok=True)
    py = sys.executable
    failures = []

    probe_path = os.path.join(W, "probe.json")
    if not os.path.isfile(probe_path):
        rc, out, err = run([py, os.path.join(COMMON, "probe.py"), "--input", a.input, "--work", W, "--output", O])
        if rc != 0:
            failures.append("probe: " + first_error(err))
    probe = load_json(probe_path, {}) or {}
    contract = probe.get("contract") or {"fields": []}
    fields = contract.get("fields") or []
    task_md = ""
    if probe.get("task_md") and os.path.isfile(probe["task_md"]):
        task_md = open(probe["task_md"], encoding="utf-8", errors="replace").read()

    pdf = a.pdf
    if not pdf:
        cands = sorted(set(glob.glob(os.path.join(a.input, "**", "*.pdf"), recursive=True) +
                           glob.glob(os.path.join(a.input, "**", "*.PDF"), recursive=True)))
        named = [c for c in cands if os.path.basename(c) in (task_md or "")]
        pdf = (named or cands or [None])[0]
        if len(cands) > 1:
            others = [os.path.basename(c) for c in cands if c != pdf]
            print("注意：输入里有 %d 个 PDF，本次处理 %s（其余：%s）；其他的用 r01_prepare.py <PDF> 另跑（换 --work 子目录）"
                  % (len(cands), os.path.basename(pdf), ", ".join(others[:5])))
    if not pdf or not os.path.isfile(pdf):
        print("!! 没找到 PDF（输入目录 %s）。读 task.md 确认材料；没有 PDF 就按契约如实写 status 和原因。" % a.input)
        sys.exit(2)

    pages_arg = ["--pages", a.pages] if a.pages else []
    rc, out, err = run([py, os.path.join(HERE, "pdf_layout.py"), pdf, "--out-dir", R, "--ocr", a.ocr,
                        "--ocr-lang", a.ocr_lang, "--backend", a.backend,
                        "--report", os.path.join(W, "checks", "pdf_layout.json")] + pages_arg,
                       timeout=420)
    layout_out = out
    if rc != 0:
        failures.append("pdf_layout: " + first_error(err))
    tb_backend = {"auto": "auto", "pymupdf": "pymupdf", "pdftotext": "words"}[a.backend]
    rc, out, err = run([py, os.path.join(HERE, "pdf_tables.py"), pdf, "--out-dir", R, "--backend", tb_backend,
                        "--report", os.path.join(W, "checks", "pdf_tables.json")] + pages_arg, timeout=240)
    if rc != 0:
        failures.append("pdf_tables: " + first_error(err))
    blocks_path = os.path.join(R, "blocks.jsonl")
    tables_path = os.path.join(R, "tables.json")
    if os.path.isfile(blocks_path):
        cmd = [py, os.path.join(HERE, "pdf_audit.py"), "--pdf", pdf, "--blocks", blocks_path,
               "--report", os.path.join(W, "checks", "pdf_audit.json")]
        if os.path.isfile(tables_path):
            cmd += ["--tables", tables_path]
        rc, out, err = run(cmd, timeout=180)
        if rc != 0:
            failures.append("pdf_audit: " + first_error(err))
        shutil.copyfile(blocks_path, os.path.join(W, "units.jsonl"))

    blocks = load_jsonl(blocks_path)
    pages = load_json(os.path.join(R, "pages.json"), []) or []
    audit = load_json(os.path.join(W, "checks", "pdf_audit.json"), {}) or {}
    raw_tables = load_json(tables_path, []) or []
    layout_rep = load_json(os.path.join(W, "checks", "pdf_layout.json"), {}) or {}

    # 渲染：前 3 页 + 有表格/公式/无文字层/低覆盖率的页，最多 8 页
    previews = {}
    if not a.no_render and pages:
        want = [p["page"] for p in pages[:3]]
        cov = {p.get("page"): p.get("coverage") for p in audit.get("pages", [])}
        for p in pages:
            if p.get("unreadable") or (cov.get(p["page"]) is not None and cov[p["page"]] < 0.9):
                want.append(p["page"])
        want += [b["page"] for b in blocks if b.get("kind") in ("table", "equation")]
        want = sorted(set(want))[:8]
        pv = os.path.join(R, "previews")
        rc, out, err = run([py, os.path.join(HERE, "render_pages.py"), pdf, "--pages", ",".join(map(str, want)),
                            "--dpi", "90", "--out-dir", pv], timeout=180)
        if rc != 0:
            failures.append("render_pages: " + first_error(err))
        for f in sorted(glob.glob(os.path.join(pv, "page-*.png"))):
            m = re.search(r"page-0*([0-9]+)\.png$", f)
            if m:
                previews[int(m.group(1))] = "previews/" + os.path.basename(f)

    # 页眉页脚不属于阅读顺序：完整记在 page_inventory 的 headers/footers 和 blocks.jsonl，blocks 字段里不重复
    slim = [slim_block(b) for b in blocks if b.get("kind") != "header_footer"]
    tables = logical_tables(raw_tables, blocks)
    eqs = equations_from(blocks)
    figs = figures_from(blocks, pages)
    struct = structure_from(blocks) if blocks else {}
    inv = page_inventory_from(pages, blocks, audit, previews)
    unread = unreadable_from(pages, audit, previews, blocks)
    questions = questions_from(task_md)
    text_pages = [p["page"] for p in pages if p.get("has_text_layer") and not p.get("unreadable")]
    ocr_pages = [p["page"] for p in pages if p.get("ocr_used")]
    bad_pages = [u["page"] for u in unread]
    pstate = "failed" if not blocks else ("partial" if bad_pages or failures else "ok")
    parse_status = {"value": pstate, "pages_total": len(pages), "pages_with_text": page_list(text_pages) or None,
                    "pages_ocr": page_list(ocr_pages) or None, "pages_unreadable": page_list(bad_pages) or None,
                    "backend": (pages[0].get("backend") if pages else None), "bbox_units": BBOX_NOTE,
                    "blocks_scope": "blocks 按阅读顺序，不含页眉页脚（%d 块，见 page_inventory 的 headers/footers）"
                    % sum(1 for b in blocks if b.get("kind") == "header_footer")}
    if failures:
        parse_status["tool_failures"] = failures
    auto = {"blocks": slim, "tables": tables, "equations": eqs, "figures": figs, "page_inventory": inv,
            "sections": struct.get("sections"), "references": struct.get("references"),
            "footnotes": struct.get("footnotes"), "abstract": struct.get("abstract"),
            "meta": {k: struct.get(k) for k in ("title", "front_matter", "keywords")},
            "structure": struct, "unreadable_regions": unread}
    save_json(os.path.join(R, "blocks_slim.json"), slim)
    save_json(os.path.join(R, "tables_logical.json"), tables)
    save_json(os.path.join(R, "equations.json"), eqs)
    save_json(os.path.join(R, "figures.json"), figs)
    save_json(os.path.join(R, "page_inventory.json"), inv)
    save_json(os.path.join(R, "structure.json"), dict(struct, figures=figs, equations=eqs))
    save_json(os.path.join(R, "unreadable_regions.json"), unread)
    save_json(os.path.join(R, "questions.json"), questions)

    # ---- 交付 ----
    md_name = md_name_from(task_md, fields, a.md_name)
    arts = []

    def deliver(src, name, desc):
        if not os.path.exists(src):
            return None
        dest = os.path.join(O, name)
        if os.path.isdir(src):
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copyfile(src, dest)
        arts.append({"path": name, "desc": desc})
        return name

    deliver(os.path.join(R, "document.md"), md_name, "按阅读顺序的结构化全文（每块前有 <!-- unit_id --> 锚点）")
    deliver(blocks_path, "blocks.jsonl", "全部区块原始记录（页码、坐标、类型、阅读序号、章节、逐字原文）")
    want_tables_file = any(classify(f) == "tables" and f.get("type") == "string" for f in fields)
    if tables or want_tables_file:
        deliver(os.path.join(R, "tables_logical.json"), "tables.json", "逻辑表（续表已合并，含表头层级、数据行、表注、分段定位）")
    if tables:
        deliver(os.path.join(R, "tables"), "tables", "每张表（含合并后的续表）的 CSV")
    deliver(os.path.join(R, "page_inventory.json"), "page_inventory.json", "逐页清单（印刷页码、栏数、文字层、覆盖率、页眉页脚、内容范围）")
    deliver(os.path.join(R, "structure.json"), "structure.json", "标题、署名单位、摘要、章节树、图、公式、脚注、参考文献")
    if previews:
        deliver(os.path.join(R, "previews"), "previews", "页面渲染预览（PNG，90 dpi）")

    # ---- 写 result.json ----
    rp = os.path.join(O, "result.json")
    r = load_json(rp, None)
    if not isinstance(r, dict):
        r = {"case_id": probe.get("case_id")}
    all_unreadable = bool(pages) and not blocks and len(unread) >= len(pages)
    plan = []
    for f in fields:
        name, t = f["name"], f.get("type")
        if name in ("case_id",):
            plan.append((name, t, "已写" if r.get("case_id") else "缺", r.get("case_id")))
            continue
        key = classify(f)
        if key == "markdown":
            r[name] = md_name
            plan.append((name, t, "已写", "%s（Markdown 全文）" % md_name))
        elif key and auto.get(key) not in (None, [], {}):
            val = auto[key]
            if t == "string":
                fname = {"blocks": "blocks.jsonl", "tables": "tables.json", "page_inventory": "page_inventory.json"}.get(
                    key, "structure.json")
                r[name] = fname
                plan.append((name, t, "已写", "文件 %s" % fname))
            else:
                if t == "object" and isinstance(val, list):
                    val = {"items": val, "count": len(val)}
                r[name] = val
                plan.append((name, t, "已写", "%s：%s 项（脚本自动，待核对）" % (key, len(val))))
        elif key:
            if key in ("tables", "equations", "figures", "footnotes", "references", "unreadable_regions"):
                if t == "string":
                    fname = {"tables": "tables.json", "page_inventory": "page_inventory.json"}.get(key, "structure.json")
                    r[name] = fname
                    plan.append((name, t, "已写", "文件 %s（原文未检出此类元素，已写空结构）" % fname))
                elif t == "object":
                    r[name] = {"items": [], "count": 0}
                    plan.append((name, t, "已写", "%s：原文未检出（已写空对象，核对确无此类元素时保持即可）" % key))
                elif t in ("array", None):
                    r[name] = []
                    plan.append((name, t, "已写", "%s：原文未检出（已写 []，核对确无此类元素时保持即可）" % key))
                else:
                    plan.append((name, t, "空", "%s：脚本没有找到内容，核对后如实写“不存在/未报告”" % key))
            elif key == "blocks" and all_unreadable:
                if t == "string":
                    r[name] = "blocks.jsonl"
                    plan.append((name, t, "已写", "文件 blocks.jsonl（全扫描无文字层 PDF，不可读页已登记）"))
                elif t == "object":
                    r[name] = {"items": [], "count": 0}
                    plan.append((name, t, "已写", "blocks：全扫描无文字层 PDF，原文无文字块（已写空对象，不可读页已登记）"))
                else:
                    r[name] = []
                    plan.append((name, t, "已写", "blocks：全扫描无文字层 PDF，原文无文字块（已写 []，不可读页已登记在 unreadable_regions）"))
            else:
                plan.append((name, t, "空", "%s：脚本没有找到内容，核对后如实写“不存在/未报告”" % key))
        elif name in ("status", "status_reason"):
            plan.append((name, t, "收尾", "r01_finish.py 按契约字段判定"))
        elif name == "uncertainty":
            plan.append((name, t, "已写", "异常页已登记；作答时再补未报告/冲突项"))
        else:
            plan.append((name, t, "待写", "需要你按 task.md 写（问答类答案每条附 {page, quote}）"))
    r["parse_status"] = parse_status
    r["unreadable_regions"] = unread
    unc = r.get("uncertainty") if isinstance(r.get("uncertainty"), dict) else {}
    for u in unread:
        note = "物理第 %d 页：%s" % (u["page"], u.get("detail") or u["reason"])
        key = "material_missing" if u["reason"] != "low_coverage" else "tool_failures"
        lst = unc.setdefault(key, [])
        if not any(isinstance(x, dict) and x.get("note") == note for x in lst):
            lst.append({"note": note, "where": "page %d（见 unreadable_regions）" % u["page"]})
    for fl in failures:
        lst = unc.setdefault("tool_failures", [])
        if not any(isinstance(x, dict) and x.get("note") == fl for x in lst):
            lst.append({"note": fl})
    r["uncertainty"] = unc
    old = [x for x in (r.get("artifacts") or []) if isinstance(x, dict) and x.get("path") not in {y["path"] for y in arts}]
    r["artifacts"] = old + arts
    if r.get("status") in (None, "", "partial") and (not r.get("status_reason") or
                                                     str(r.get("status_reason", "")).startswith(("骨架", MARK))):
        r["status"] = "partial"
        r["status_reason"] = MARK + " 自动解析已交付，待核对、作答并运行 r01_finish.py"
    save_json(rp, r)

    # ---- stdout ----
    print("== 契约字段（%s，%d 个）：名称 / 类型 / 状态 / 去向 ==" % (contract.get("where") or "未找到契约", len(fields)))
    for name, t, st, how in plan:
        print("  %-16s %-7s %-4s %s" % (name, t or "?", st, how))
    if not fields:
        print("  !! 没找到 output_contract：读 task.md 的输出要求，用 result_tool.py set 写字段")
    nf = named_files(task_md)
    if nf:
        print("task.md 点名的文件：%s（Markdown 已交付为 %s）" % (", ".join(nf), md_name))
    print("== 逐页（页 / 印刷页 / 栏 / 文字层 / 覆盖率 / 块数 / 状态） ==")
    for p in inv:
        print("  %-3s %-6s %-2s %-4s %-6s %-4s %s" % (p["page"], p.get("printed_page") or "-", p.get("columns"),
                                                   "有" if p["text_layer"] else "无",
                                                   "%.2f" % p["coverage"] if p.get("coverage") is not None else "-",
                                                   p["n_blocks"], p["extraction"]))
    if unread:
        print("== 异常页（已写入 unreadable_regions 和 uncertainty；这不是 partial 的理由） ==")
        for u in unread:
            refs = "；正文提到但无题注：%s" % ", ".join("%s(%s)" % (x["label"], x["mentioned_in"])
                                               for x in u.get("possible_refs", [])) if u.get("possible_refs") else ""
            print("  第 %s 页 %s → %s%s" % (u["page"], u["reason"], u.get("preview") or "无预览", refs))
    for c in (layout_rep.get("continuations") or [])[:6]:
        print("续接 %s → %s（%s）：…%s" % (c.get("from"), c.get("to"), c.get("break"), (c.get("joint") or "")[-70:]))
    for t in tables:
        segs = ", ".join("p%s%s" % (s["page"], "(续)" if s["segment"] > 1 else "") for s in t["segments"])
        print("表 %s %s：%d 数据行 × %d 列，表头 %d 层，分段 %s，表注 %d 条" % (
            t["table_id"], (t.get("caption") or "")[:50], t["n_rows"], t["n_cols"], len(t["header_rows"]), segs,
            len(t["notes"])))
    for e in eqs[:8]:
        print("公式 %s p%s %s：%s" % (e["number"] or "(无编号)", e["page"], e["unit_id"], e["expression"][:70]))
    kinds = (layout_rep.get("counts") or {}).get("by_kind") or {}
    if kinds:
        print("块类型：%s" % ", ".join("%s %d" % (k, v) for k, v in kinds.items()))
    if questions:
        print("== task.md 里的问题 %d 个（骨架 %s，作答后 result_tool.py set <契约字段> --file） ==" % (
            len(questions), os.path.join(R, "questions.json")))
        for q in questions[:12]:
            print("  %s %s" % (q["id"], q["question"][:110]))
    for fl in failures:
        print("!! 工具失败：%s" % fl)
    print("下一步：按上表补“待写”字段并核对自动字段；只对异常页定向修补；最后 python3 $S/r01_finish.py")


if __name__ == "__main__":
    main()
