#!/usr/bin/env python3
"""把输入材料切成带稳定定位的原文单元（units.jsonl），供引用、核对和定位使用。

用法：
  python3 source_index.py [--input /input | FILE ...] [--out $WORK/units.jsonl] [--sources $WORK/sources.json]
                          [--max-pages 80] [--skip case.json,task.md]

支持：PDF（PyMuPDF → pdftotext → pypdf 逐级降级；双栏按栏排序；标题、题注、页眉页脚识别）、
Markdown/纯文本、LaTeX、DOCX、HTML、JATS/XML（保留段落 id）、JSON（自动发现段落数组）、CSV/TSV。
每个单元：unit_id、source_id、source_file、kind、page、bbox、section、order、text、loc（见 docs/INTERFACES.md）。
不认识的二进制文件跳过并在 stdout 说明。BibTeX/RIS 等文献库文件跳过（由各题专用脚本处理）。
"""
import argparse
import hashlib
import html
import html.parser
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

CAPTION_RE = re.compile(r"^\s*(fig\.?|figure|table|tab\.|scheme|图|表)\s*[0-9IVX]+", re.I)
HEAD_WORDS = {"abstract", "introduction", "background", "related work", "methods", "method", "methodology",
              "materials and methods", "experiments", "experimental setup", "results", "discussion", "conclusion",
              "conclusions", "references", "bibliography", "acknowledgments", "acknowledgements", "appendix",
              "limitations", "摘要", "引言", "前言", "相关工作", "方法", "实验", "结果", "讨论", "结论", "参考文献", "致谢", "附录"}
NUM_HEAD_RE = re.compile(r"^\s*((\d+(\.\d+){0,3})|[IVX]{1,5}\.|[A-H]\.)\s+\S")
SKIP_EXT = {".bib", ".ris", ".enw", ".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".eps", ".zip",
            ".gz", ".tar", ".pyc", ".so", ".bin", ".npy", ".pt", ".pkl", ".h5", ".cls", ".sty", ".bst"}
TEXT_LIKE = ("text", "content", "paragraph", "body", "value", "abstract")
ID_LIKE = ("paragraph_id", "para_id", "pid", "id", "xml_id", "anchor")


def env_dir(name, default):
    return os.environ.get(name) or default


def read_text(path):
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(s):
    s = unicodedata.normalize("NFC", s or "").replace("­", "")
    s = re.sub(r"(\w)-\n([a-z])", r"\1\2", s)
    s = re.sub(r"[ \t]*\n[ \t]*", " ", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def heading_level(text):
    m = re.match(r"^\s*(\d+(?:\.\d+){0,3})\s", text)
    return m.group(1).count(".") + 1 if m else 1


def looks_heading(text):
    t = text.strip()
    if not t or len(t) > 120 or len(t.split()) > 14:
        return False
    low = re.sub(r"^[\dIVX.\s]+", "", t).strip().rstrip(":：").lower()
    return low in HEAD_WORDS or bool(NUM_HEAD_RE.match(t) and not t.endswith("."))


class Emitter:
    def __init__(self):
        self.units, self.order = [], 0

    def add(self, sid, path, kind, text, page=None, bbox=None, section=None, loc=None, **extra):
        text = (text or "").strip()
        if not text:
            return None
        n = sum(1 for u in self.units if u["source_id"] == sid and u["page"] == page) + 1
        uid = "%s-p%d-b%d" % (sid, page, n) if page is not None else "%s-u%d" % (sid, n)
        u = {"unit_id": uid, "source_id": sid, "source_file": path, "kind": kind, "page": page, "bbox": bbox,
             "section": section, "order": self.order, "text": text, "loc": loc or {"type": "pdf_block", "value": uid}}
        u.update(extra)
        self.units.append(u)
        self.order += 1
        return u


# ---------------- PDF ----------------

def pdf_blocks_fitz(path, max_pages):
    import fitz  # type: ignore
    pages = []
    with fitz.open(path) as doc:
        for pno in range(min(doc.page_count, max_pages)):
            pg = doc[pno]
            W, H = pg.rect.width, pg.rect.height
            blocks = []
            for b in pg.get_text("dict").get("blocks", []):
                if b.get("type") != 0:
                    continue
                lines, sizes, bold = [], [], 0
                for ln in b.get("lines", []):
                    t = "".join(s.get("text", "") for s in ln.get("spans", []))
                    if t.strip():
                        lines.append(t)
                    for s in ln.get("spans", []):
                        if s.get("text", "").strip():
                            sizes.append(s.get("size", 0))
                            bold += 1 if (s.get("flags", 0) & 16 or "bold" in s.get("font", "").lower()) else 0
                if not lines:
                    continue
                txt = "\n".join(lines)
                blocks.append({"bbox": [round(x, 1) for x in b["bbox"]], "text": txt,
                               "size": max(sizes) if sizes else 0, "bold": bold > 0 and bold >= len(sizes) / 2})
            pages.append({"page": pno + 1, "w": W, "h": H, "blocks": blocks})
    return pages


def pdf_blocks_pdftotext(path, max_pages):
    pages = []
    try:
        out = subprocess.run(["pdftotext", "-l", str(max_pages), "-bbox-layout", path, "-"],
                             capture_output=True, text=True, timeout=120).stdout
    except Exception:
        return pages
    out = re.sub(r"<!DOCTYPE[^>]*>", "", out)
    out = re.sub(r'xmlns="[^"]+"', "", out)
    try:
        root = ET.fromstring(out)
    except ET.ParseError:
        return pages
    for i, pg in enumerate(root.iter("page")):
        W, H = float(pg.get("width", 0)), float(pg.get("height", 0))
        blocks = []
        for bl in pg.iter("block"):
            lines = []
            for ln in bl.iter("line"):
                words = [w.text or "" for w in ln.iter("word")]
                if words:
                    lines.append(" ".join(words))
            if lines:
                bb = [float(bl.get(k, 0)) for k in ("xMin", "yMin", "xMax", "yMax")]
                blocks.append({"bbox": [round(x, 1) for x in bb], "text": "\n".join(lines), "size": 0, "bold": False})
        pages.append({"page": i + 1, "w": W, "h": H, "blocks": blocks})
    return pages


def order_page(pg):
    """简化的栏排序：通栏块把页面切成带，带内先左栏后右栏。"""
    W = pg["w"] or 1
    mid = W / 2
    blocks = sorted(pg["blocks"], key=lambda b: (b["bbox"][1], b["bbox"][0]))
    left = [b for b in blocks if b["bbox"][2] <= mid + 5]
    right = [b for b in blocks if b["bbox"][0] >= mid - 5]
    two_col = len(left) >= 2 and len(right) >= 2
    if not two_col:
        return blocks, 1
    out, band = [], []

    def flush():
        band.sort(key=lambda b: (0 if b["bbox"][0] < mid - 5 else 1, b["bbox"][1]))
        out.extend(band)
        band.clear()

    for b in blocks:
        spanning = b["bbox"][0] < mid - 5 and b["bbox"][2] > mid + 5 and (b["bbox"][2] - b["bbox"][0]) > 0.55 * W
        if spanning:
            flush()
            out.append(b)
        else:
            band.append(b)
    flush()
    return out, 2


def index_pdf(path, sid, em, max_pages, notes):
    pages, backend = [], None
    try:
        pages, backend = pdf_blocks_fitz(path, max_pages), "pymupdf"
    except Exception:
        pass
    if not pages and shutil.which("pdftotext"):
        pages, backend = pdf_blocks_pdftotext(path, max_pages), "pdftotext"
    if not pages:
        try:
            from pypdf import PdfReader  # type: ignore
            r = PdfReader(path)
            for i, p in enumerate(r.pages[:max_pages]):
                pages.append({"page": i + 1, "w": 0, "h": 0,
                              "blocks": [{"bbox": None, "text": p.extract_text() or "", "size": 0, "bold": False}]})
            backend = "pypdf"
        except Exception as e:
            notes.append("PDF 无法读取：%s（%s）" % (path, e))
            return {"pages": 0, "backend": None}
    # 页眉页脚：上下 8% 区域、去数字后在多页重复，或是纯页码
    from collections import Counter
    edge = Counter()
    for pg in pages:
        seen = set()
        for b in pg["blocks"]:
            if b["bbox"] and pg["h"] and (b["bbox"][3] < pg["h"] * 0.08 or b["bbox"][1] > pg["h"] * 0.92):
                key = re.sub(r"\d+", "#", b["text"].strip().lower())
                if key not in seen:
                    edge[key] += 1
                    seen.add(key)
    sizes = sorted(b["size"] for pg in pages for b in pg["blocks"] if b["size"])
    body = sizes[len(sizes) // 2] if sizes else 0
    biggest_p1 = max((b["size"] for b in pages[0]["blocks"]), default=0) if pages else 0
    section, in_refs, empty_pages = None, False, []
    for pg in pages:
        blocks, cols = order_page(pg) if pg["w"] else (pg["blocks"], 1)
        if sum(len(b["text"].strip()) for b in blocks) < 20:
            empty_pages.append(pg["page"])
        for b in blocks:
            raw = b["text"]
            text = clean(raw)
            if not text:
                continue
            key = re.sub(r"\d+", "#", raw.strip().lower())
            is_edge = b["bbox"] and pg["h"] and (b["bbox"][3] < pg["h"] * 0.08 or b["bbox"][1] > pg["h"] * 0.92)
            if is_edge and (re.fullmatch(r"[\divxlc\s\-–/of]+", text.lower()) or (edge[key] >= 2 and edge[key] >= len(pages) / 2)):
                kind = "header_footer"
            elif pg["page"] == 1 and b["size"] and b["size"] == biggest_p1 and b["size"] > body * 1.3 and len(text) < 300:
                kind = "title"
            elif CAPTION_RE.match(text):
                kind = "caption"
            elif (b["size"] and body and b["size"] >= body * 1.1 and len(text) < 150) or (b["bold"] and looks_heading(text)) \
                    or (not b["size"] and looks_heading(text)):
                kind = "heading"
            elif in_refs:
                kind = "reference"
            else:
                kind = "paragraph"
            extra = {}
            if kind == "heading":
                section = text
                low = re.sub(r"^[\dIVX.\s]+", "", text).lower()
                in_refs = low.startswith(("references", "bibliography", "参考文献"))
                extra["level"] = heading_level(text)
            em.add(sid, path, kind, text, page=pg["page"], bbox=b["bbox"], section=section, **extra)
    if empty_pages:
        notes.append("%s 第 %s 页几乎没有文字层（可能是扫描页，需要 OCR）" % (os.path.basename(path),
                                                                 ",".join(map(str, empty_pages[:20]))))
    return {"pages": len(pages), "backend": backend, "empty_pages": empty_pages}


# ---------------- text-like ----------------

def index_markdown(path, sid, em, text=None):
    text = read_text(path) if text is None else text
    section, buf, start = None, [], 1
    lines = text.splitlines()

    def flush(end):
        if buf:
            t = "\n".join(buf).strip()
            rows = [l for l in buf if l.strip()]
            is_table = len(rows) >= 2 and sum(1 for l in rows if l.strip().startswith("|")) >= len(rows) - 1
            is_list = len(rows) >= 2 and all(re.match(r"^\s*([-*+]|\d+[.)])\s+", l) for l in rows)
            if is_table or is_list:
                # 表格和列表保留换行，便于后续按行引用和重新渲染
                body = "\n".join(l.rstrip() for l in rows)
                kind = "table" if is_table else "paragraph"
            else:
                body = clean(t)
                kind = "caption" if CAPTION_RE.match(t) else "paragraph"
            em.add(sid, path, kind, body, section=section, loc={"type": "line_range", "value": "%d-%d" % (start, end)})
        buf.clear()

    for i, ln in enumerate(lines, 1):
        m = re.match(r"^(#{1,6})\s+(.*)", ln)
        if m:
            flush(i - 1)
            section = m.group(2).strip()
            em.add(sid, path, "heading", section, section=section, loc={"type": "line_range", "value": "%d-%d" % (i, i)},
                   level=len(m.group(1)))
            start = i + 1
        elif not ln.strip():
            flush(i - 1)
            start = i + 1
        else:
            if not buf:
                start = i
            buf.append(ln)
    flush(len(lines))


def index_tex(path, sid, em):
    raw = read_text(path)
    lines = [re.sub(r"(?<!\\)%.*$", "", l) for l in raw.splitlines()]
    section, buf, start = None, [], 1

    def flush(end):
        if buf:
            t = clean("\n".join(buf))
            if t:
                kind = "equation" if re.match(r"^\\begin\{(equation|align|gather|multline)", t) else "paragraph"
                em.add(sid, path, kind, t, section=section, loc={"type": "line_range", "value": "%d-%d" % (start, end)})
        buf.clear()

    for i, ln in enumerate(lines, 1):
        m = re.match(r"^\s*\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\{(.*)\}", ln)
        if m:
            flush(i - 1)
            section = m.group(2).strip()
            lvl = {"part": 1, "chapter": 1, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}[m.group(1)]
            em.add(sid, path, "heading", section, section=section, loc={"type": "line_range", "value": "%d-%d" % (i, i)}, level=lvl)
            start = i + 1
        elif not ln.strip():
            flush(i - 1)
            start = i + 1
        else:
            if not buf:
                start = i
            buf.append(ln)
    flush(len(lines))


class _HTML(html.parser.HTMLParser):
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "caption", "figcaption", "td", "th", "div", "blockquote", "pre"}

    def __init__(self):
        super().__init__()
        self.items, self.cur, self.tag, self.skip = [], [], None, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in self.BLOCK:
            self._flush()
            self.tag = tag

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1
        if tag in self.BLOCK:
            self._flush()

    def handle_data(self, data):
        if not self.skip:
            self.cur.append(data)

    def _flush(self):
        t = clean("".join(self.cur))
        if t:
            self.items.append((self.tag or "p", t))
        self.cur = []


def index_html(path, sid, em):
    p = _HTML()
    p.feed(read_text(path))
    p._flush()
    section = None
    for tag, t in p.items:
        if re.fullmatch(r"h[1-6]", tag):
            section = t
            em.add(sid, path, "heading", t, section=section, loc={"type": "json_path", "value": tag}, level=int(tag[1]))
        else:
            em.add(sid, path, "caption" if tag in ("caption", "figcaption") else "paragraph", t, section=section,
                   loc={"type": "json_path", "value": tag})


def strip_ns(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def index_xml(path, sid, em):
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        index_markdown(path, sid, em, re.sub(r"<[^>]+>", " ", read_text(path)))
        return

    def text_of(el):
        return clean("".join(el.itertext()))

    def walk(el, section):
        tag = strip_ns(el.tag)
        if tag == "sec":
            title = next((c for c in el if strip_ns(c.tag) == "title"), None)
            if title is not None and text_of(title):
                section = text_of(title)
                em.add(sid, path, "heading", section, section=section,
                       loc={"type": "jats_paragraph", "value": el.get("id") or ""}, paragraph_id=el.get("id"))
        if tag in ("p", "caption", "article-title"):
            t = text_of(el)
            if t:
                kind = {"caption": "caption", "article-title": "title"}.get(tag, "paragraph")
                pid = el.get("id")
                em.add(sid, path, kind, t, section=section,
                       loc={"type": "jats_paragraph" if pid else "json_path", "value": pid or tag}, paragraph_id=pid)
            return
        for c in el:
            walk(c, section)

    walk(root, None)


def index_docx(path, sid, em, notes):
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
    except Exception as e:
        notes.append("DOCX 读取失败 %s：%s" % (path, e))
        return
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = ET.fromstring(xml)
    section = None
    for i, p in enumerate(root.iter(W + "p"), 1):
        t = clean("".join(x.text or "" for x in p.iter(W + "t")))
        if not t:
            continue
        style = p.find("./%spPr/%spStyle" % (W, W))
        sname = (style.get(W + "val") if style is not None else "") or ""
        if re.match(r"(?i)(heading|标题)\s*\d|title", sname):
            section = t
            m = re.search(r"\d", sname)
            em.add(sid, path, "heading", t, section=section, loc={"type": "json_path", "value": "w:p[%d]" % i},
                   level=int(m.group(0)) if m else 1)
        else:
            em.add(sid, path, "caption" if CAPTION_RE.match(t) else "paragraph", t, section=section,
                   loc={"type": "json_path", "value": "w:p[%d]" % i})


def index_json(path, sid, em):
    try:
        obj = json.loads(read_text(path))
    except Exception:
        index_markdown(path, sid, em)
        return
    found = []

    def is_para_list(v):
        return isinstance(v, list) and v and all(isinstance(x, dict) for x in v[:5]) and \
            any(any(k in x for k in TEXT_LIKE) for x in v[:5])

    def walk(o, jpath, section):
        if isinstance(o, dict):
            sec = next((o[k] for k in ("title", "heading", "section", "name") if isinstance(o.get(k), str)), section)
            for k, v in o.items():
                if is_para_list(v):
                    found.append((jpath + "." + k, v, sec))
                else:
                    walk(v, jpath + "." + k, sec)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, "%s[%d]" % (jpath, i), section)

    if is_para_list(obj):
        found.append(("$", obj, None))
    else:
        walk(obj, "$", None)
    if found:
        for jp, lst, sec in found:
            for i, x in enumerate(lst):
                tk = next((k for k in TEXT_LIKE if isinstance(x.get(k), str)), None)
                if not tk:
                    continue
                pid = next((str(x[k]) for k in ID_LIKE if x.get(k) is not None), None)
                s = x.get("section") if isinstance(x.get("section"), str) else sec
                em.add(sid, path, "paragraph", clean(x[tk]), section=s,
                       loc={"type": "jats_paragraph" if pid else "json_path", "value": pid or "%s[%d]" % (jp, i)},
                       paragraph_id=pid)
        # 段落之外的表格、图注等结构化内容也要进索引（数值常只出现在表里）
        covered = {jp for jp, _, _ in found}

        def tables(o, jp):
            if jp in covered:
                return
            if isinstance(o, dict):
                for k, v in o.items():
                    if re.search(r"table|figure|caption|appendix|supplement", str(k), re.I) and v:
                        txt = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                        tid = v.get("id") if isinstance(v, dict) else None
                        em.add(sid, path, "table" if re.search(r"table", str(k), re.I) else "caption", txt[:20000],
                               loc={"type": "json_path", "value": jp + "." + str(k)}, paragraph_id=tid)
                    else:
                        tables(v, jp + "." + str(k))
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    tables(v, "%s[%d]" % (jp, i))

        tables(obj, "$")
        return

    def strings(o, jp):
        if isinstance(o, str) and len(o.strip()) >= 40:
            em.add(sid, path, "paragraph", clean(o), loc={"type": "json_path", "value": jp})
        elif isinstance(o, dict):
            for k, v in o.items():
                strings(v, jp + "." + str(k))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                strings(v, "%s[%d]" % (jp, i))

    strings(obj, "$")


def index_csv(path, sid, em, max_rows=300):
    lines = read_text(path).splitlines()
    for i, ln in enumerate(lines[:max_rows], 1):
        if ln.strip():
            em.add(sid, path, "table", ln, loc={"type": "line_range", "value": "%d-%d" % (i, i)})
    if len(lines) > max_rows:
        em.add(sid, path, "other", "（其余 %d 行未索引）" % (len(lines) - max_rows),
               loc={"type": "line_range", "value": "%d-%d" % (max_rows + 1, len(lines))})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    work = env_dir("CASE_WORK_DIR", "/app/work")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--out", default=os.path.join(work, "units.jsonl"))
    ap.add_argument("--sources", default=os.path.join(work, "sources.json"))
    ap.add_argument("--max-pages", type=int, default=80)
    ap.add_argument("--skip", default="case.json,resources.yaml,resources.yml", help="逗号分隔的文件名，不建索引")
    a = ap.parse_args()

    skip = {s.strip() for s in a.skip.split(",") if s.strip()}
    paths = []
    if a.files:
        paths = [os.path.abspath(p) for p in a.files]
    else:
        for d, dirs, fs in os.walk(a.input):
            dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x != "__pycache__")
            for fn in sorted(fs):
                if not fn.startswith(".") and fn not in skip:
                    paths.append(os.path.join(d, fn))
    em, sources, notes = Emitter(), [], []
    for n, p in enumerate(paths, 1):
        sid = "S%d" % n
        ext = os.path.splitext(p)[1].lower()
        before = len(em.units)
        info = {"source_id": sid, "file": p, "ext": ext}
        try:
            info["sha256"] = sha256(p)
            if ext in SKIP_EXT:
                notes.append("跳过 %s（%s 由专用脚本处理或不是文本）" % (os.path.basename(p), ext))
                continue
            if ext == ".pdf":
                info.update(index_pdf(p, sid, em, a.max_pages, notes))
            elif ext in (".md", ".markdown", ".txt", ".rst"):
                index_markdown(p, sid, em)
            elif ext == ".tex":
                index_tex(p, sid, em)
            elif ext in (".html", ".htm"):
                index_html(p, sid, em)
            elif ext in (".xml", ".nxml", ".jats"):
                index_xml(p, sid, em)
            elif ext == ".docx":
                index_docx(p, sid, em, notes)
            elif ext in (".json",):
                index_json(p, sid, em)
            elif ext in (".csv", ".tsv"):
                index_csv(p, sid, em)
            elif ext in (".py", ".yaml", ".yml", ".log", ".cfg", ".ini", ".toml", ".jsonl", ".sh", ".r"):
                text = read_text(p)
                for i, ln in enumerate(text.splitlines(), 1):
                    if ln.strip():
                        em.add(sid, p, "other", ln.rstrip(), loc={"type": "line_range", "value": "%d-%d" % (i, i)})
            else:
                notes.append("不认识的格式，跳过：%s" % os.path.basename(p))
                continue
        except Exception as e:
            notes.append("索引 %s 失败：%s" % (os.path.basename(p), e))
        info["units"] = len(em.units) - before
        sources.append(info)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    tmp = a.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for u in em.units:
            f.write(json.dumps(u, ensure_ascii=False) + "\n")
    os.replace(tmp, a.out)
    with open(a.sources + ".tmp", "w", encoding="utf-8") as f:
        json.dump(sources, f, ensure_ascii=False, indent=2)
    os.replace(a.sources + ".tmp", a.sources)

    from collections import Counter
    kinds = Counter(u["kind"] for u in em.units)
    print("原文单元 %d 个 → %s" % (len(em.units), a.out))
    for s in sources:
        print("  %s %s：%d 单元%s" % (s["source_id"], os.path.basename(s["file"]), s.get("units", 0),
                                    "，%s 页（%s）" % (s["pages"], s.get("backend")) if "pages" in s else ""))
    print("类型分布：" + ", ".join("%s %d" % kv for kv in kinds.most_common()))
    for n in notes[:10]:
        print("注意：" + n)


if __name__ == "__main__":
    main()
