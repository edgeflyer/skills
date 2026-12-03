#!/usr/bin/env python3
"""r01 收尾：引文核对 → 7 项 verification → 判定 status → finalize → 紧凑排版 result.json。

用法：
  python3 r01_finish.py [--status auto|success|partial|unknown|refused] [--reason "原因"] [--keep 字段1,字段2]

7 项核心检查 + 交付路径实存检查 + Markdown 非阻断质检（写进 result.json 的 verification，明细在 $CASE_WORK_DIR/r01/finish_report.json）：
  required_fields_filled  契约必填字段都有值；问答类条目的 answer 不为空
  contract_coverage       已填契约字段数 / 契约字段总数
  page_range_valid        所有 page 在 1..总页数内，所有 unit_id 都存在
  quotes_verbatim         每条 quote 都能逐字回到原文（verify_quotes.py）；blocks 文本与提取器原文一致
  numbers_grounded        带 quote 的答案里，每个数字都能在它的 quote 里找到（若在对应 unit_id 原文里，给出精确原句提示）
  table_consistency       逻辑表每行列数一致、n_rows 与分段行号一致；{table,row,column,value} 与表格单元格一致
  missing_info_declared   无文字层/低覆盖率页都在 unreadable_regions 或 uncertainty 里登记；答“未报告”时 uncertainty 有记录
  deliverables_exist      result.json 中指向交付文件的字符串路径字段均在输出目录真实存在
  markdown_quality        非阻断自检（仅记 warning）：交付 Markdown 非空、代码块围栏闭合、无大量 \ufffd 乱码替换符
status（--status auto，默认）：必填字段都填满 → success；否则 partial 并写明缺了什么。
  材料缺陷（扫描页、无文字层、原文未报告）不降级，记在 parse_status / unreadable_regions / uncertainty。
  模型此前自己设的 refused / unknown 保留；确实没做完时显式传 --status partial --reason "…"。
最后调用 common/finalize.py（--keep parse_status,unreadable_regions 及 --keep 的字段），再把 result.json
改写成紧凑排版（数组每项一行），内容不变。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, "common")
if not os.path.isdir(COMMON):  # 仓库布局：r01/scripts 与 common/ 同在仓库根下
    COMMON = os.path.join(os.path.dirname(os.path.dirname(HERE)), "common")
MARK = "[r01_prepare]"
ANSWER_KEYS = ("answer", "value", "result", "claim", "finding", "conclusion", "statement")
EMPTY_ANSWER = re.compile(r"^\s*$")
NOT_REPORTED = re.compile(r"未报告|未说明|未提及|无法判断|不存在|not\s+(?:reported|stated|given|available|found)|"
                          r"unknown|cannot be determined|n/?a\b", re.I)
NUM = re.compile(r"(?<![A-Za-z0-9_])[-−]?\d+(?:[.,]\d+)*")
UID = re.compile(r"^S\d+-p\d+-b\d+$")
AUTO_FIELDS_SKIP_NUMBERS = ("blocks", "page_inventory")
ALLOW_EMPTY_LIST = re.compile(r"table|equation|formula|math|figure|image|plate|footnote|reference|bibliograph|unreadable|illegible", re.I)
NOT_EMPTY_GUARD = re.compile(r"answer|qa\b|\bqa_|question|block|page", re.I)
BLOCKS_FIELD_RE = re.compile(r"block|unit|paragraph|segment|chunk|reading_order", re.I)
DELIVERABLE_EXT = re.compile(
    r"\.(?:md|markdown|json|jsonl|csv|tsv|txt|html|xml|tex|bib|png|jpe?g|svg|pdf|ya?ml|xlsx|docx)$", re.I
)
PATH_FIELD_NAME = re.compile(
    r"(?:^|_)(?:path|file|filepath|md|markdown|article|document|report|csv|tsv|json|jsonl|html|dir|folder)$", re.I
)
URI_PREFIX = re.compile(r"^(?:https?|ftp|mailto|doi|urn):", re.I)
MD_EXT = re.compile(r"\.(?:md|markdown)$", re.I)
MD_ANCHOR = re.compile(r"<!--\s*(S\d+-p\d+-b\d+)\b")


def is_valid_empty_collection(name, val):
    if name in ("uncertainty", "uncertainties", "limitations", "warnings", "conflicts") and val in ({}, []):
        return True
    return val == [] and bool(ALLOW_EMPTY_LIST.search(name)) and not bool(NOT_EMPTY_GUARD.search(name))


def is_all_pages_unreadable(r):
    ps = r.get("parse_status")
    if not isinstance(ps, dict):
        return False
    total = ps.get("pages_total")
    if not isinstance(total, int) or total <= 0:
        return False
    if ps.get("pages_with_text") or ps.get("pages_ocr"):
        return False
    unread = r.get("unreadable_regions")
    return isinstance(unread, list) and len(unread) >= total


def env_dir(name, default):
    return os.environ.get(name) or default


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(path):
    out = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    return out


def norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[‐‑‒–—―−]", "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold()


def is_empty(v):
    return v is None or v == "" or v == [] or v == {}


def walk(obj, path="$"):
    yield path, obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, "%s.%s" % (path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, "%s[%d]" % (path, i))


def quotes_of(d):
    """一个答案对象自带的 quote（直接键，或 evidence 列表/对象里的）。"""
    qs = []
    if isinstance(d.get("quote"), str):
        qs.append(d)
    ev = d.get("evidence")
    if isinstance(ev, dict):
        ev = [ev]
    if isinstance(ev, list):
        qs += [e for e in ev if isinstance(e, dict) and isinstance(e.get("quote"), str)]
    return qs


def answer_text(d):
    for k in ANSWER_KEYS:
        v = d.get(k)
        if isinstance(v, (str, int, float)) and not isinstance(v, bool):
            return k, str(v)
    return None, None


def numbers(s):
    out = []
    for m in NUM.finditer(s or ""):
        x = m.group(0).replace("−", "-")
        out.append(x)
    return out


def num_in(x, text):
    t = norm(text)
    cands = {x, x.lstrip("-"), x.replace(",", ""), x.lstrip("-").replace(",", "")}
    for c in cands:
        if not c:
            continue
        if re.search(r"(?<![0-9])%s(?![0-9])" % re.escape(c), t) or \
                re.search(r"(?<![0-9])%s(?![0-9])" % re.escape(c), t.replace(",", "")):
            return True
    return False


# ---------- 7 项检查 ----------

def check_required(r, fields):
    missing, empty_answers = [], []
    all_unreadable = is_all_pages_unreadable(r)
    for f in fields:
        n = f["name"]
        if n in ("status", "status_reason", "case_id") or not f.get("required", True):
            continue
        val = r.get(n)
        if is_valid_empty_collection(n, val):
            continue
        if all_unreadable and val == [] and BLOCKS_FIELD_RE.search(n) and not re.search(r"answer|qa\b|\bqa_|question", n, re.I):
            continue
        if is_empty(val):
            missing.append(n)
            continue
        for path, d in walk(val, "$." + n):
            if isinstance(d, dict) and "answer" in d and (d["answer"] is None or
                                                        (isinstance(d["answer"], str) and EMPTY_ANSWER.match(d["answer"]))):
                empty_answers.append(path)
    if not r.get("case_id"):
        missing.append("case_id")
    return {"pass": not missing and not empty_answers, "missing": missing, "empty_answers": empty_answers[:10]}


def check_pages(r, names, n_pages, uids):
    bad, checked = [], 0
    for n in names:
        for path, d in walk(r.get(n), "$." + n):
            if not isinstance(d, dict):
                continue
            p = d.get("page")
            if p is not None and not isinstance(p, bool):
                checked += 1
                try:
                    ok = n_pages is None or 1 <= int(p) <= n_pages
                except (TypeError, ValueError):
                    ok = False
                if not ok:
                    bad.append("%s.page=%s" % (path, p))
            for k in ("unit_id", "table_unit_id", "caption_unit_id", "continued_from", "continues_in", "figure_caption"):
                u = d.get(k)
                if isinstance(u, str) and UID.match(u):
                    checked += 1
                    if uids and u not in uids:
                        bad.append("%s.%s=%s" % (path, k, u))
    return {"pass": not bad, "checked": checked, "bad": bad[:10]}


def resolve(obj, path):
    """按 verify_quotes 报告里的 $.a[1].b 路径取对象。"""
    cur = obj
    for key, idx in re.findall(r"\.([^.\[\]]+)|\[(\d+)\]", path[1:] if path.startswith("$") else path):
        try:
            cur = cur[int(idx)] if idx else cur[key]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return cur


def table_row_match(q, unit):
    """表格行引文：去掉单元格分隔符 | 后能在区块原文里逐字找到，也算逐字。"""
    if not unit:
        return False
    flat = lambda x: re.sub(r"\s+", " ", norm(x).replace("|", " ")).strip()
    return bool(flat(q)) and flat(q) in flat(unit.get("text"))


def locate(q, units_by_id):
    """在全部区块里找这条引文真正所在的块（逐字或表格行去掉 |）。"""
    nq = norm(q)
    for u in units_by_id.values():
        if nq and (nq in norm(u.get("text")) or table_row_match(q, u)):
            return "%s（第 %s 页）" % (u.get("unit_id"), u.get("page"))
    return None


def check_quotes(work, output, r, names, units_by_id):
    rep_path = os.path.join(work, "checks", "verify_quotes.json")
    units = [os.path.join(work, "units.jsonl")]
    rp = os.path.join(output, "result.json")
    if os.path.isfile(units[0]) and os.path.isfile(os.path.join(COMMON, "verify_quotes.py")):
        subprocess.run([sys.executable, os.path.join(COMMON, "verify_quotes.py"), "--result", rp, "--units"] + units +
                       ["--report", rep_path], capture_output=True, text=True, timeout=180)
    rep = load_json(rep_path, {}) or {}
    c = rep.get("counts") or {}
    nf, seen, table_rows, wrong = [], set(), 0, []
    for i in rep.get("issues", []):
        if i.get("code") != "QUOTE_NOT_FOUND":
            continue
        obj = resolve(r, (i.get("where") or {}).get("path") or "")
        if isinstance(obj, dict) and table_row_match(obj.get("quote", ""), units_by_id.get(obj.get("unit_id"))):
            table_rows += 1
            continue
        if isinstance(obj, dict):
            elsewhere = [u for u in units_by_id.values() if u.get("kind") == "table" and
                         table_row_match(obj.get("quote", ""), u)]
            if elsewhere:
                table_rows += 1
                wrong.append({"path": i["where"].get("path"), "quote": obj.get("quote", "")[:80],
                              "should_be": "%s（第 %s 页）" % (elsewhere[0].get("unit_id"), elsewhere[0].get("page"))})
                continue
        key = i.get("message")
        if key in seen:
            continue
        seen.add(key)
        nf.append(i)
    edited = []
    for n in names:
        v = r.get(n)
        if isinstance(v, list) and v and isinstance(v[0], dict) and "text" in v[0] and "kind" in v[0]:
            for b in v:
                u = units_by_id.get(b.get("unit_id"))
                if u is not None and norm(u.get("text")) != norm(b.get("text")):
                    edited.append(b.get("unit_id"))
    wl = []
    for i in rep.get("issues", []):
        if i.get("code") != "WRONG_LOCATOR":
            continue
        path = (i.get("where") or {}).get("path") or ""
        obj = resolve(r, path)
        q = obj.get("quote", "") if isinstance(obj, dict) else ""
        wl.append({"path": path, "quote": q[:80], "should_be": locate(q, units_by_id) or i.get("message", "")[:80]})
    wrong = [w for w in wrong if not w["path"].startswith("$.evidence[")] + \
        [w for w in wl if not (w["path"] or "").startswith("$.evidence[")]
    return {"pass": not nf, "quotes": c.get("quotes", 0), "not_found": len(nf),
            "wrong_locator": len(wrong), "wrong_list": wrong[:8], "table_row_quotes": table_rows,
            "blocks_text_edited": len(edited),
            "not_found_list": [{"path": (i.get("where") or {}).get("path"), "quote": i.get("message", "")[:100],
                                "closest": ((i.get("where") or {}).get("closest") or "")[:100]} for i in nf[:8]],
            "edited_list": edited[:10]}


def find_number_sentence(x, text):
    """从区块原文中定位包含数字 x 的所在原句/原行，便于提示把原句纳入 quote。"""
    if not text:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or not num_in(x, line):
            continue
        parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z\u4e00-\u9fff(\[\"“])|(?<=[。！？])", line)
        for seg in parts:
            seg = seg.strip()
            if seg and num_in(x, seg):
                return seg[:140]
        return line[:140]
    return None


def check_numbers(r, names, units_by_id):
    checked, bad, in_unit_hints = 0, [], []
    for n in names:
        if n in AUTO_FIELDS_SKIP_NUMBERS:
            continue
        for path, d in walk(r.get(n), "$." + n):
            if not isinstance(d, dict):
                continue
            qs = quotes_of(d)
            if not qs:
                continue
            k, ans = answer_text(d)
            if not ans or (k == "value" and "quote" in d and ans == d.get("quote")):
                continue
            src = " ".join(q.get("quote", "") for q in qs)
            uids = []
            for q in qs:
                u = q.get("unit_id")
                if isinstance(u, str) and u not in uids:
                    uids.append(u)
            if isinstance(d.get("unit_id"), str) and d["unit_id"] not in uids:
                uids.append(d["unit_id"])
            for x in numbers(ans):
                checked += 1
                if not num_in(x, src):
                    found_uid, found_sent = None, None
                    for uid in uids:
                        u = (units_by_id or {}).get(uid)
                        if u and num_in(x, u.get("text", "")):
                            found_uid = uid
                            found_sent = find_number_sentence(x, u.get("text", ""))
                            break
                    if found_uid:
                        hint = {"path": "%s.%s" % (path, k), "number": x, "unit_id": found_uid,
                                "sentence": found_sent or ""}
                        in_unit_hints.append(hint)
                        bad.append("%s.%s: %s（存在于 %s 原文，请把该原句纳入 quote：%s）" % (
                            path, k, x, found_uid, (found_sent or "")[:100]))
                    else:
                        bad.append("%s.%s: %s" % (path, k, x))
    out = {"pass": not bad, "checked": checked, "ungrounded": bad[:10]}
    if in_unit_hints:
        out["in_unit"] = len(in_unit_hints)
        out["in_unit_hints"] = in_unit_hints[:10]
    return out


def find_table(tables, ref):
    ref_n = norm(ref)
    for t in tables:
        for k in ("table_id", "label", "caption"):
            if t.get(k) and (norm(t[k]) == ref_n or (k != "caption" and ref_n and ref_n in norm(t[k]))):
                return t
    for t in tables:
        if t.get("caption") and ref_n and norm(t["caption"]).startswith(ref_n):
            return t
    return None


def find_col(t, col):
    if isinstance(col, int) and not isinstance(col, bool):
        return col if 0 <= col < len(t.get("columns") or []) else None
    c = norm(col)
    cols = [norm(x) for x in (t.get("columns") or [])]
    for i, x in enumerate(cols):
        if x == c or x.split(" / ")[-1] == c:
            return i
    hits = [i for i, x in enumerate(cols) if c and c in x]
    return hits[0] if len(hits) == 1 else None


def find_row(t, row):
    rows = t.get("rows") or []
    if isinstance(row, int) and not isinstance(row, bool):
        return row - 1 if 1 <= row <= len(rows) else None
    rn = norm(row)
    hits = [i for i, x in enumerate(rows) if x and norm(x[0]) == rn]
    if len(hits) == 1:
        return hits[0]
    hits = [i for i, x in enumerate(rows) if any(norm(c) == rn for c in x)]
    return hits[0] if len(hits) == 1 else None


def check_tables(r, names, ref_tables=None):
    problems, tables, checked = [], [], 0
    for n in names:
        for path, d in walk(r.get(n), "$." + n):
            if isinstance(d, dict) and isinstance(d.get("rows"), list) and ("columns" in d or "n_cols" in d):
                tables.append(d)
                ncol = len(d.get("columns") or []) or d.get("n_cols")
                for i, row in enumerate(d["rows"]):
                    if isinstance(row, list) and ncol and len(row) != ncol:
                        problems.append("%s 第 %d 行 %d 列，应为 %d" % (d.get("table_id") or path, i + 1, len(row), ncol))
                if d.get("n_rows") is not None and d["n_rows"] != len(d["rows"]):
                    problems.append("%s n_rows=%s 与数据行 %d 不符" % (d.get("table_id") or path, d["n_rows"], len(d["rows"])))
                segs = [s for s in (d.get("segments") or []) if isinstance(s, dict) and s.get("data_rows")]
                if segs:
                    last = segs[-1]["data_rows"][-1] if segs[-1]["data_rows"] else None
                    if last is not None and last != len(d["rows"]):
                        problems.append("%s 分段行号止于 %s，数据行 %d" % (d.get("table_id") or path, last, len(d["rows"])))
    own = len(tables)
    known = {(t.get("table_id"), t.get("caption")) for t in tables}
    tables += [t for t in (ref_tables or []) if isinstance(t, dict) and (t.get("table_id"), t.get("caption")) not in known]
    for n in names:
        for path, d in walk(r.get(n), "$." + n):
            if not isinstance(d, dict):
                continue
            tref = d.get("table") or d.get("table_id")
            if not tref or "row" not in d or "column" not in d or "value" not in d or "rows" in d:
                continue
            checked += 1
            t = find_table(tables, str(tref))
            if t is None:
                problems.append("%s：找不到表 %s" % (path, tref))
                continue
            ri, ci = find_row(t, d["row"]), find_col(t, d["column"])
            if ri is None or ci is None:
                problems.append("%s：表 %s 里定位不到 行=%s 列=%s" % (path, tref, d["row"], d["column"]))
                continue
            cell = t["rows"][ri][ci] if ci < len(t["rows"][ri]) else None
            if norm(cell) != norm(d["value"]):
                problems.append("%s：值 %s 与表格单元格 %s 不符" % (path, d["value"], cell))
    return {"pass": not problems, "tables": len(tables), "in_result": own, "cell_refs": checked,
            "problems": problems[:10]}


def check_missing(r, pages, names):
    bad_pages = [p.get("page") for p in pages if p.get("unreadable")]
    text = json.dumps({"u": r.get("unreadable_regions"), "unc": r.get("uncertainty"),
                       "inv": [x for n in names for x in (r.get(n) or []) if isinstance(r.get(n), list)
                               and isinstance(x, dict) and x.get("extraction") not in (None, "ok")]},
                      ensure_ascii=False)
    undeclared = []
    for p in bad_pages:
        declared = any(isinstance(u, dict) and u.get("page") == p for u in (r.get("unreadable_regions") or [])) or \
            re.search(r"(第\s*%d\s*页|page\s*%d\b|p\.?\s*%d\b)" % (p, p, p), text, re.I)
        if not declared:
            undeclared.append(p)
    nr_answers = 0
    for n in names:
        for path, d in walk(r.get(n), "$." + n):
            if isinstance(d, dict):
                k, ans = answer_text(d)
                if ans and NOT_REPORTED.search(ans):
                    nr_answers += 1
    unc = r.get("uncertainty") if isinstance(r.get("uncertainty"), dict) else {}
    nr_declared = nr_answers == 0 or any(not is_empty(v) for k, v in unc.items())
    return {"pass": not undeclared and nr_declared, "unreadable_pages": bad_pages, "undeclared_pages": undeclared,
            "not_reported_answers": nr_answers, "uncertainty_has_entries": nr_declared}


def check_deliverables(r, fields, all_names, output):
    """检查 result.json 中指向交付文件的字符串路径字段是否在输出目录中真实存在。"""
    field_meta = {f["name"]: f for f in (fields or []) if isinstance(f, dict) and f.get("name")}
    checked, missing = [], []
    skip = {"case_id", "status", "status_reason", "audit_file"}
    for n in all_names:
        if n in skip:
            continue
        val = r.get(n)
        if not isinstance(val, str):
            continue
        s = val.strip()
        if not s or "\n" in s or "\r" in s or len(s) > 240 or URI_PREFIX.match(s) or NOT_REPORTED.fullmatch(s):
            continue
        f = field_meta.get(n) or {}
        desc = (f.get("description") or "").lower()
        looks_like_file = bool(DELIVERABLE_EXT.search(s)) and not re.search(r"\s", s)
        looks_like_path_field = bool(PATH_FIELD_NAME.search(n) or
                                     re.search(r"路径|文件名|交付.*文件|\.md\b|\.json\b|\.csv\b|file\s*path", desc))
        is_simple_path = bool(re.match(r"^[A-Za-z0-9_./-]+$", s)) and ("/" in s or "." in s)
        if looks_like_file or (looks_like_path_field and is_simple_path):
            checked.append({"field": n, "path": s})
            full = s if os.path.isabs(s) else os.path.join(output, s)
            if not os.path.exists(full):
                missing.append("%s -> %s" % (n, s))
    return {"pass": not missing, "checked": len(checked), "missing": missing[:10], "paths": checked[:20]}


def check_markdown_quality(r, deliv_check, output):
    """非阻断自检：对已交付 Markdown 全文查非空、代码块围栏闭合与大量乱码替换符（\\ufffd）。"""
    cands, seen = [], set()

    def add_md(rel):
        if not isinstance(rel, str) or not MD_EXT.search(rel.strip()):
            return
        rel = rel.strip()
        full = rel if os.path.isabs(rel) else os.path.join(output, rel)
        if not os.path.isfile(full):
            return
        key = os.path.realpath(full)
        if key not in seen:
            seen.add(key)
            cands.append((rel, full))

    for item in (deliv_check or {}).get("paths") or []:
        add_md(item.get("path"))
    for art in (r.get("artifacts") or []):
        if isinstance(art, dict):
            add_md(art.get("path"))
    if not cands:
        add_md("document.md")

    warnings = []
    for rel, full in cands:
        try:
            with open(full, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except Exception as e:  # noqa: BLE001
            warnings.append({"file": rel, "code": "READ_ERROR", "line": 1, "message": "%s 无法读取：%s" % (rel, e)})
            continue
        if not text.strip():
            warnings.append({"file": rel, "code": "EMPTY_MARKDOWN", "line": 1, "message": "%s 内容为空" % rel})
            continue
        open_fence = None
        last_uid = None
        repl_lines = []
        for lineno, line in enumerate(text.splitlines(), 1):
            m_anchor = MD_ANCHOR.search(line)
            if m_anchor:
                last_uid = m_anchor.group(1)
            if "\ufffd" in line:
                repl_lines.append((lineno, line.count("\ufffd"), last_uid))
            lead = len(line) - len(line.lstrip(" "))
            if lead <= 3:
                s = line[lead:]
                if open_fence is None:
                    mf = re.match(r"^(`{3,}|~{3,})", s)
                    if mf:
                        ch, ln = mf.group(1)[0], len(mf.group(1))
                        if ch == "~" or "`" not in s[ln:]:
                            open_fence = (ch, ln, lineno)
                else:
                    ch, ln, _ = open_fence
                    if re.match(r"^%s{%d,}[ \t]*$" % (re.escape(ch), ln), s):
                        open_fence = None
        if open_fence is not None:
            _, _, start_line = open_fence
            warnings.append({"file": rel, "code": "UNCLOSED_CODE_FENCE", "line": start_line,
                             "message": "%s 第 %d 行起的代码块围栏未闭合" % (rel, start_line)})
        total_repl = sum(cnt for _, cnt, _ in repl_lines)
        if total_repl >= 3:
            locs = [("第%d行(%s)" % (ln, uid) if uid else "第%d行" % ln) for ln, _, uid in repl_lines[:5]]
            warnings.append({
                "file": rel,
                "code": "GARBLED_REPLACEMENT_CHARS",
                "count": total_repl,
                "lines": [ln for ln, _, _ in repl_lines[:10]],
                "unit_ids": sorted({uid for _, _, uid in repl_lines if uid})[:10],
                "message": "%s 含 %d 处乱码替换符（\\ufffd），位于 %s，建议对照原 PDF 或 OCR 复核"
                           % (rel, total_repl, "、".join(locs)),
            })
    out = {"pass": True, "non_blocking": True, "files_checked": len(cands), "warnings": len(warnings)}
    if warnings:
        out["warning_list"] = warnings[:10]
    return out


# ---------- 紧凑排版 ----------

def compact_dump(r):
    one = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    lines = ["{"]
    keys = list(r.keys())
    for i, k in enumerate(keys):
        v = r[k]
        end = "," if i < len(keys) - 1 else ""
        head = " %s: " % json.dumps(k, ensure_ascii=False)
        if isinstance(v, list) and v and len(one(v)) > 160:
            lines.append(head + "[")
            lines += ["  " + one(x) + ("," if j < len(v) - 1 else "") for j, x in enumerate(v)]
            lines.append(" ]" + end)
        elif isinstance(v, dict) and v and len(one(v)) > 300:
            lines.append(head + "{")
            ks = list(v.keys())
            lines += ["  %s: %s%s" % (json.dumps(kk, ensure_ascii=False), one(v[kk]), "," if j < len(ks) - 1 else "")
                      for j, kk in enumerate(ks)]
            lines.append(" }" + end)
        else:
            lines.append(head + one(v) + end)
    lines.append("}")
    return "\n".join(lines) + "\n"


def mirror_evidence(r, names):
    if "evidence" in names:
        return 0
    ev, seen = [], set()
    for n in names:
        if n in AUTO_FIELDS_SKIP_NUMBERS:
            continue
        for path, d in walk(r.get(n), "$." + n):
            if isinstance(d, dict) and isinstance(d.get("quote"), str) and d.get("quote").strip():
                item = {k: d.get(k) for k in ("source_id", "unit_id", "page", "paragraph_id", "quote") if k in d}
                item["for"] = path
                key = (item.get("unit_id"), item.get("page"), item["quote"])
                if key not in seen:
                    seen.add(key)
                    ev.append(item)
    if ev:
        old = [x for x in (r.get("evidence") or []) if isinstance(x, dict) and not x.get("for")]
        r["evidence"] = old + ev[:40]
    return len(ev)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", default="auto", choices=("auto", "success", "partial", "unknown", "refused"))
    ap.add_argument("--reason", default="")
    ap.add_argument("--keep", default="", help="额外留在 result.json 根级的字段（逗号分隔）")
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    a = ap.parse_args()
    W, O = a.work, a.output
    rp = os.path.join(O, "result.json")
    probe = load_json(os.path.join(W, "probe.json"), {}) or {}
    fields = (probe.get("contract") or {}).get("fields") or []
    names = [f["name"] for f in fields if f["name"] not in ("case_id", "status", "status_reason")]
    r = load_json(rp, None)
    if not isinstance(r, dict):
        print("!! result.json 缺失或不是合法 JSON，交给 finalize 重建")
        r = {}
    pages = load_json(os.path.join(W, "r01", "pages.json"), []) or []
    n_pages = len(pages) or None
    units = load_jsonl(os.path.join(W, "units.jsonl"))
    units_by_id = {u.get("unit_id"): u for u in units if u.get("unit_id")}
    extra_names = [k for k in ("unreadable_regions", "evidence") if k in r and k not in names]
    all_names = names + extra_names
    if not fields:
        all_names = [k for k in r if k not in ("case_id", "status", "status_reason", "artifacts", "provenance",
                                                "self_check", "change_log", "human_confirm", "verification")]

    n_mirror = mirror_evidence(r, names)
    with open(rp + ".tmp", "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    os.replace(rp + ".tmp", rp)

    req = check_required(r, fields)
    all_unreadable = is_all_pages_unreadable(r)
    filled = [
        f["name"] for f in fields
        if not is_empty(r.get(f["name"]))
        or is_valid_empty_collection(f["name"], r.get(f["name"]))
        or (all_unreadable and r.get(f["name"]) == [] and BLOCKS_FIELD_RE.search(f["name"])
            and not re.search(r"answer|qa\b|\bqa_|question", f["name"], re.I))
    ]
    deliv = check_deliverables(r, fields, all_names, O)
    md_qual = check_markdown_quality(r, deliv, O)
    checks = {
        "required_fields_filled": req,
        "contract_coverage": "%d/%d" % (len(filled), len(fields)) if fields else "契约未找到",
        "page_range_valid": check_pages(r, all_names, n_pages, set(units_by_id)),
        "quotes_verbatim": check_quotes(W, O, r, all_names, units_by_id),
        "numbers_grounded": check_numbers(r, all_names, units_by_id),
        "table_consistency": check_tables(r, all_names, load_json(os.path.join(W, "r01", "tables_logical.json"), [])),
        "missing_info_declared": check_missing(r, pages, all_names),
        "deliverables_exist": deliv,
        "markdown_quality": md_qual,
    }
    os.makedirs(os.path.join(W, "r01"), exist_ok=True)
    with open(os.path.join(W, "r01", "finish_report.json"), "w", encoding="utf-8") as f:
        json.dump(checks, f, ensure_ascii=False, indent=1)

    def brief(name, c):
        if not isinstance(c, dict):
            return c
        keep = {"pass": c["pass"]}
        for k, v in c.items():
            if k != "pass" and isinstance(v, (int, str)) and not isinstance(v, bool):
                keep[k] = v
        if name == "required_fields_filled" and c.get("missing"):
            keep["missing"] = c["missing"]
        if name == "missing_info_declared" and c.get("unreadable_pages"):
            keep["unreadable_pages"] = c["unreadable_pages"]
        if name == "deliverables_exist" and c.get("missing"):
            keep["missing"] = c["missing"]
        if name == "markdown_quality" and c.get("warning_list"):
            keep["warning_messages"] = [w["message"] for w in c["warning_list"][:5]]
        return keep

    # 每次重建：上一轮 finalize 写的脚本检查项会被 finalize 按 checks/*.json 重新生成，不能留旧值
    r["verification"] = {k: brief(k, v) for k, v in checks.items()}

    # status
    cur, cur_reason = r.get("status"), str(r.get("status_reason") or "")
    ps = (r.get("parse_status") or {}).get("value") if isinstance(r.get("parse_status"), dict) else r.get("parse_status")
    if a.status != "auto":
        r["status"], r["status_reason"] = a.status, a.reason or cur_reason
    elif cur in ("refused", "unknown") and not cur_reason.startswith(MARK):
        pass
    elif req["pass"]:
        r["status"] = "success"
        tail = ""
        if ps and ps != "ok":
            pg = (r.get("parse_status") or {}).get("pages_unreadable") if isinstance(r.get("parse_status"), dict) else None
            tail = "；parse_status=%s%s，已在 unreadable_regions/uncertainty 说明" % (ps, "（第 %s 页）" % pg if pg else "")
        r["status_reason"] = (a.reason + "；" if a.reason else "") + "契约必填字段已全部填写并通过收尾检查" + tail
    else:
        r["status"] = "partial"
        parts = []
        if req["missing"]:
            parts.append("必填字段为空：%s" % ", ".join(req["missing"]))
        if req["empty_answers"]:
            parts.append("%d 条答案为空" % len(req["empty_answers"]))
        r["status_reason"] = (a.reason + "；" if a.reason else "") + "；".join(parts)
    with open(rp + ".tmp", "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    os.replace(rp + ".tmp", rp)

    keep = ["parse_status", "unreadable_regions"] + [x.strip() for x in a.keep.split(",") if x.strip()]
    p = subprocess.run([sys.executable, os.path.join(COMMON, "finalize.py"), "--output", O, "--work", W,
                        "--keep", ",".join(keep)], capture_output=True, text=True, timeout=300)
    fin_out = [l for l in p.stdout.splitlines() if not l.startswith("检查 ") and "result.json " not in l]
    if p.returncode != 0:
        print("!! finalize 失败：%s" % (p.stderr.strip().splitlines() or ["?"])[-1])

    final = load_json(rp, None)
    if isinstance(final, dict):
        text = compact_dump(final)
        if json.loads(text) == final:
            with open(rp + ".tmp", "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(rp + ".tmp", rp)
    final = final or {}
    size = os.path.getsize(rp) / 1024 if os.path.isfile(rp) else 0

    print("status=%s（%s）" % (final.get("status"), str(final.get("status_reason") or "")[:120]))
    print("parse_status=%s；result.json %.1f KB（数组每项一行）；审计字段在 audit.json" % (ps, size))
    for k, c in checks.items():
        if isinstance(c, dict):
            info = {kk: vv for kk, vv in brief(k, c).items() if kk != "pass"}
            print("  %-22s %s  %s" % (k, "通过" if c["pass"] else "未通过", json.dumps(info, ensure_ascii=False)[:150]))
        else:
            print("  %-22s %s" % (k, c))
    for line in fin_out:
        if line.startswith(("提示", "注意", "!!")):
            print(line)
    todo = []
    if req["missing"] or req["empty_answers"]:
        todo.append("补必填字段/答案：%s" % ", ".join(req["missing"] + req["empty_answers"][:5]))
    for x in checks["quotes_verbatim"]["not_found_list"]:
        todo.append("QUOTE_NOT_FOUND %s：%s → 改成原文：%s" % (x["path"], x["quote"][:60], x["closest"][:60]))
    for x in checks["quotes_verbatim"]["wrong_list"][:5]:
        todo.append("定位不准 %s：%s → %s" % (x["path"], x["quote"][:50], x["should_be"]))
    for x in checks["numbers_grounded"]["ungrounded"][:5]:
        todo.append("数字不在 quote 里：%s" % x)
    for x in checks["table_consistency"]["problems"][:5]:
        todo.append("表格：%s" % x)
    for x in checks["page_range_valid"]["bad"][:5]:
        todo.append("定位无效：%s" % x)
    if checks["missing_info_declared"]["undeclared_pages"]:
        todo.append("异常页未登记：%s（写进 unreadable_regions）" % checks["missing_info_declared"]["undeclared_pages"])
    for x in checks["deliverables_exist"]["missing"][:5]:
        todo.append("交付文件缺失：%s（请检查输出目录并补齐）" % x)
    for w in checks["markdown_quality"].get("warning_list", [])[:5]:
        print("提示（非阻断/Markdown 质检）：%s" % w["message"])
    blocks_kb = 0.0
    for f in fields:
        fn = f["name"]
        if isinstance(r.get(fn), list) and re.search(r"block|unit|paragraph|segment|chunk|reading_order", fn, re.I):
            blocks_kb += len(json.dumps(r[fn], ensure_ascii=False)) / 1024.0
    if size > 40:
        if blocks_kb >= 28.0 and (size - blocks_kb) <= 25.0:
            print("提示：result.json %.1f KB（其中契约内联的区块字段占 %.1f KB，长论文属正常，切勿删改 blocks[].text）" % (size, blocks_kb))
        else:
            todo.append("result.json 超过 40 KB：精简数组每项（去掉重复原文），契约没点名的大结构放交付文件")
    if n_mirror:
        print("根级 evidence 镜像了 %d 条答案证据" % min(n_mirror, 40))
    if todo:
        print("== 需要修复（修完再运行一次 r01_finish.py） ==")
        for t in todo[:12]:
            print("  - " + t)
    else:
        print("收尾检查全部通过。用两三句话说明交付了什么、哪些页/项需要人工确认。")


if __name__ == "__main__":
    main()
