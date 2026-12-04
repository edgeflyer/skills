#!/usr/bin/env python3
"""Strictly read-only contract & scientific quality verifier for r01 v2.1.0.

Reads $OUTPUT/result.json, /input/case.json, and workspace artifacts in $WORK,
and writes $WORK/verify_report.json. NEVER modifies or deletes result.json or
any file in --output.

Exit code policy:
  1 (hard errors[]): ONLY top-level (depth <= 1) contract/JSON/ID defects,
    output path escape / missing / empty deliverables, unclosed code fences,
    malformed/unclosed LaTeX environments, or widespread garbled text.
  0 (warnings[] allowed): ALL nested (depth > 1) schema checks, verbatim quote
    anchoring, page/unit_id validity, smart numerical grounding (with one-step
    derived & rounding tolerance), table cell consistency, and missing-info
    declaration checks are non-blocking warnings.
"""
import argparse
from difflib import SequenceMatcher
import json
import math
import os
import re
import sys
import tempfile
import unicodedata

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import parse_pdf_pro as ppp  # noqa: E402

ANSWER_KEYS = ("answer", "value", "result", "claim", "finding", "conclusion", "statement")
EMPTY_ANSWER = re.compile(r"^\s*$")
NOT_REPORTED = re.compile(
    r"未报告|未说明|未提及|无法判断|不存在|not\s+(?:reported|stated|given|available|found)|"
    r"unknown|cannot be determined|n/?a\b",
    re.I,
)
UID_RE = re.compile(r"^S\d+-p\d+-b\d+$")
ALLOW_EMPTY_LIST = re.compile(
    r"table|equation|formula|math|figure|image|plate|footnote|reference|bibliograph|unreadable|illegible",
    re.I,
)
NOT_EMPTY_GUARD = re.compile(r"answer|qa\b|\bqa_|question|block|page", re.I)
BLOCKS_FIELD_RE = re.compile(r"block|unit|paragraph|segment|chunk|reading_order", re.I)
UNCERTAINTY_KEYS = {"uncertainty", "uncertainties", "limitations", "warnings", "conflicts"}
DELIVERABLE_EXT = re.compile(
    r"\.(?:md|markdown|json|jsonl|csv|tsv|txt|html|xml|tex|bib|png|jpe?g|svg|pdf|ya?ml|xlsx|docx)$",
    re.I,
)
PATH_FIELD_NAME = re.compile(
    r"(?:^|_)(?:path|file|filepath|md|markdown|article|document|report|csv|tsv|json|jsonl|html)$",
    re.I,
)
URI_PREFIX = re.compile(r"^(?:https?|ftp|mailto|doi|urn):", re.I)
MD_OR_TXT_EXT = re.compile(r"\.(?:md|markdown|txt)$", re.I)
SCI_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])([-−+]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:[×xX*]\s*10\s*\^?\s*\{?([-−+]?\d+)\}?|[eE]([-−+]?\d+)|%)?"
)
TEX_CMD_RE = re.compile(r"\\(begin|end)\{([A-Za-z0-9_*]+)\}")


def env_dir(name, default):
    return os.environ.get(name) or default


def strict_load_json(path):
    """Parse JSON strictly rejecting NaN/Infinity/overflow floats and duplicate object keys."""
    with open(path, encoding="utf-8") as f:
        raw = f.read()

    def reject_const(c):
        raise ValueError("Non-standard JSON constant %r is forbidden" % c)

    def strict_float(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError("Out-of-range JSON float %r is forbidden" % s)
        return v

    def reject_dup_keys(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("Duplicate JSON key %r" % k)
            obj[k] = v
        return obj

    return json.loads(raw, parse_constant=reject_const, parse_float=strict_float, object_pairs_hook=reject_dup_keys)


def _strict_eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def load_json_lenient(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(path):
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def atomic_write_json(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[‐‑‒–—―−]", "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold()


def is_empty(v):
    return v is None or v == "" or v == [] or v == {}


def walk_nested(obj, path="$", depth=0):
    yield path, obj, depth
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_nested(v, "%s.%s" % (path, k), depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_nested(v, "%s[%d]" % (path, i), depth + 1)


def is_valid_empty_collection(name, val):
    if name.lower() in UNCERTAINTY_KEYS and val in ({}, []):
        return True
    return val == [] and bool(ALLOW_EMPTY_LIST.search(name)) and not bool(NOT_EMPTY_GUARD.search(name))


def type_matches(name, val, expected_type):
    if expected_type is None or val is None:
        return True
    if name.lower() in UNCERTAINTY_KEYS and expected_type in ("object", "array"):
        return isinstance(val, (dict, list))
    if isinstance(expected_type, list):
        return any(type_matches(name, val, t) for t in expected_type)
    if expected_type == "string":
        return isinstance(val, str)
    if expected_type == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected_type == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)
    if expected_type == "boolean":
        return isinstance(val, bool)
    if expected_type == "array":
        return isinstance(val, list)
    if expected_type == "object":
        return isinstance(val, dict)
    return True


def is_all_unreadable(page_inv_doc):
    if not isinstance(page_inv_doc, dict):
        return False
    ps = page_inv_doc.get("parse_status") or {}
    total = ps.get("pages_total") or 0
    return (
        isinstance(total, int)
        and total > 0
        and (ps.get("pages_with_text_count") or 0) == 0
        and (ps.get("pages_ocr_count") or 0) == 0
    )


# ---------- Deliverable Path & Markdown/LaTeX Hard Checks ----------

def looks_like_deliverable_path(field_name, field_spec, val):
    if not isinstance(val, str):
        return False
    s = val.strip()
    if not s or "\n" in s or "\r" in s or len(s) > 240:
        return False
    if URI_PREFIX.match(s) or NOT_REPORTED.fullmatch(s):
        return False
    if field_name in ("case_id", "status", "status_reason"):
        return False
    desc = ((field_spec or {}).get("description") or "").lower()
    has_ext = bool(DELIVERABLE_EXT.search(s)) and not re.search(r"\s", s)
    path_field = bool(PATH_FIELD_NAME.search(field_name) or re.search(
        r"路径|文件名|交付.*文件|\.md\b|\.json\b|\.csv\b|file\s*path", desc
    ))
    has_ext_with_spaces = bool(DELIVERABLE_EXT.search(s))
    simple_rel_or_abs = bool(re.match(r"^[A-Za-z0-9_ ./~:-]+$", s)) and ("/" in s or "." in s or "\\" in s)
    return has_ext or (path_field and (has_ext_with_spaces or simple_rel_or_abs))


def check_deliverables_and_format(r, fields_by_name, output_dir, errors):
    output_real = os.path.realpath(output_dir)
    checked_paths = []
    text_files_to_check = []
    seen_files = set()

    for k, v in r.items():
        if not isinstance(v, str):
            continue
        fspec = fields_by_name.get(k) or {}
        if not looks_like_deliverable_path(k, fspec, v):
            continue
        raw_p = v.strip()
        if ".." in raw_p.replace("\\", "/").split("/"):
            cand_real = os.path.realpath(os.path.join(output_real, raw_p))
            if not (cand_real == output_real or cand_real.startswith(output_real + os.sep)):
                errors.append({"code": "PATH_ESCAPE", "field": k, "path": raw_p,
                               "message": "交付路径 %s=%r 逃出输出目录 %s" % (k, raw_p, output_real)})
                continue
        if os.path.isabs(raw_p):
            cand_real = os.path.realpath(raw_p)
        else:
            cand_real = os.path.realpath(os.path.join(output_real, raw_p))
        if not (cand_real == output_real or cand_real.startswith(output_real + os.sep)):
            errors.append({"code": "PATH_ESCAPE", "field": k, "path": raw_p,
                           "message": "交付路径 %s=%r 逃出输出目录 %s" % (k, raw_p, output_real)})
            continue
        checked_paths.append({"field": k, "path": raw_p, "resolved": cand_real})
        if not os.path.exists(cand_real):
            errors.append({"code": "DELIVERABLE_MISSING", "field": k, "path": raw_p,
                           "message": "声明的交付文件不存在：%s -> %s" % (k, raw_p)})
            continue
        if not os.path.isfile(cand_real):
            errors.append({"code": "DELIVERABLE_NOT_FILE", "field": k, "path": raw_p,
                           "message": "交付路径指向目录而非普通文件：%s -> %s" % (k, raw_p)})
            continue
        if os.path.getsize(cand_real) == 0:
            errors.append({"code": "DELIVERABLE_EMPTY", "field": k, "path": raw_p,
                           "message": "交付文件为空（0 字节）：%s -> %s" % (k, raw_p)})
            continue
        try:
            content = open(cand_real, encoding="utf-8", errors="replace").read()
        except Exception as exc:  # noqa: BLE001
            errors.append({"code": "DELIVERABLE_UNREADABLE", "field": k, "path": raw_p,
                           "message": "无法读取交付文件 %s：%s" % (raw_p, exc)})
            continue
        if not content.strip():
            errors.append({"code": "DELIVERABLE_EMPTY", "field": k, "path": raw_p,
                           "message": "交付文件仅含空白：%s -> %s" % (k, raw_p)})
            continue
        if MD_OR_TXT_EXT.search(raw_p) and cand_real not in seen_files:
            seen_files.add(cand_real)
            text_files_to_check.append((k, raw_p, content))

    for field_name, rel_path, text in text_files_to_check:
        _check_markdown_latex_garbled(field_name, rel_path, text, errors)
    return checked_paths


def _strip_inline_code(line):
    return re.sub(r"`[^`]*`", "", line)


def _check_markdown_latex_garbled(field_name, rel_path, text, errors):
    open_fence = None
    env_stack = []
    display_dollar_open = None
    non_annot_chars = 0
    non_annot_repl = 0

    for lineno, line in enumerate(text.splitlines(), 1):
        lead = len(line) - len(line.lstrip(" "))
        stripped = line[lead:]
        is_fence_line = False
        if lead <= 3:
            if open_fence is None:
                mf = re.match(r"^(`{3,}|~{3,})", stripped)
                if mf:
                    ch, ln = mf.group(1)[0], len(mf.group(1))
                    if ch == "~" or "`" not in stripped[ln:]:
                        open_fence = (ch, ln, lineno)
                        is_fence_line = True
            else:
                ch, ln, _ = open_fence
                if re.match(r"^%s{%d,}[ \t]*$" % (re.escape(ch), ln), stripped):
                    open_fence = None
                    is_fence_line = True

        # Check garbled replacement characters outside explicit unreadable/scan annotations
        if not re.search(r"unreadable|no_text_layer|garbled|扫描|乱码|不可读", line, re.I):
            non_space = sum(1 for c in line if not c.isspace())
            non_annot_chars += non_space
            non_annot_repl += line.count("\ufffd")

        if is_fence_line or open_fence is not None:
            continue

        code_free = _strip_inline_code(line)
        for m in TEX_CMD_RE.finditer(code_free):
            kind, env = m.group(1), m.group(2)
            if kind == "begin":
                env_stack.append((env, lineno))
            else:
                if not env_stack:
                    errors.append({
                        "code": "MALFORMED_LATEX_ENV", "field": field_name, "path": rel_path, "line": lineno,
                        "message": "%s 第 %d 行存在多余的 \\end{%s}" % (rel_path, lineno, env),
                    })
                elif env_stack[-1][0] != env:
                    exp_env, exp_line = env_stack[-1]
                    errors.append({
                        "code": "MALFORMED_LATEX_ENV", "field": field_name, "path": rel_path, "line": lineno,
                        "message": "%s 第 %d 行 LaTeX 环境配对错乱：期望 \\end{%s}（始于第 %d 行），实际为 \\end{%s}"
                                   % (rel_path, lineno, exp_env, exp_line, env),
                    })
                    env_stack.pop()
                else:
                    env_stack.pop()

        # Check unmatched $$ display math delimiters (ignore escaped \$)
        cleaned = re.sub(r"\\\$", "", code_free)
        idx = 0
        while True:
            pos = cleaned.find("$$", idx)
            if pos == -1:
                break
            display_dollar_open = lineno if display_dollar_open is None else None
            idx = pos + 2

    if open_fence is not None:
        errors.append({
            "code": "UNCLOSED_CODE_FENCE", "field": field_name, "path": rel_path, "line": open_fence[2],
            "message": "%s 第 %d 行起的代码块围栏未闭合" % (rel_path, open_fence[2]),
        })
    if env_stack:
        env, start_ln = env_stack[-1]
        errors.append({
            "code": "MALFORMED_LATEX_ENV", "field": field_name, "path": rel_path, "line": start_ln,
            "message": "%s 第 %d 行的 \\begin{%s} 未闭合" % (rel_path, start_ln, env),
        })
    if display_dollar_open is not None:
        errors.append({
            "code": "MALFORMED_LATEX_ENV", "field": field_name, "path": rel_path, "line": display_dollar_open,
            "message": "%s 第 %d 行的块级数学公式定界符 $$ 未闭合" % (rel_path, display_dollar_open),
        })
    if non_annot_repl >= 5 or (non_annot_chars >= 20 and non_annot_repl / max(1, non_annot_chars) > 0.05):
        errors.append({
            "code": "WIDESPREAD_GARBLED_TEXT", "field": field_name, "path": rel_path,
            "count": non_annot_repl,
            "message": "%s 含大面积乱码替换符 \\ufffd（%d 处），超出正常范围" % (rel_path, non_annot_repl),
        })


# ---------- Nested (depth > 1) & Scientific Quality Warnings ----------

def check_nested_schema(r, fields_by_name, warnings):
    for fname, fspec in fields_by_name.items():
        val = r.get(fname)
        if val is None:
            continue
        # 1. Any nested dict having empty answer
        for path, node, depth in walk_nested(val, "$." + fname, depth=1):
            if depth <= 1 or not isinstance(node, dict):
                continue
            if "answer" in node and (node["answer"] is None or (isinstance(node["answer"], str) and EMPTY_ANSWER.match(node["answer"]))):
                warnings.append({"code": "EMPTY_NESTED_ANSWER", "path": path,
                                 "message": "%s 的嵌套 answer 为空" % path})

        # 2. Check schema-declared nested required fields (always warning, never error)
        if isinstance(val, list) and isinstance(fspec.get("items"), dict):
            item_spec = fspec["items"]
            item_req = item_spec.get("required") or []
            item_props = item_spec.get("properties") or {}
            for i, el in enumerate(val):
                if not isinstance(el, dict):
                    continue
                for rk in item_req:
                    if is_empty(el.get(rk)):
                        warnings.append({"code": "NESTED_SCHEMA_WARN", "path": "$.%s[%d].%s" % (fname, i, rk),
                                         "message": "嵌套字段 $.%s[%d].%s 为空" % (fname, i, rk)})
                for pk, ps in item_props.items():
                    if pk in el and isinstance(ps, dict) and ps.get("type"):
                        if not type_matches(pk, el[pk], ps["type"]):
                            warnings.append({"code": "NESTED_SCHEMA_WARN", "path": "$.%s[%d].%s" % (fname, i, pk),
                                             "message": "嵌套字段 $.%s[%d].%s 类型与期望 %s 不符" % (fname, i, pk, ps["type"])})


def table_row_match(q, unit):
    """Table row quote matching: strictly for table blocks, matched line-by-line."""
    if not unit or unit.get("kind") != "table":
        return False
    flat = lambda x: re.sub(r"\s+", " ", norm(x).replace("|", " ")).strip()
    fq = flat(q)
    if not fq:
        return False
    for line in (unit.get("text") or "").splitlines():
        fl = flat(line)
        if fl and fq in fl:
            return True
    return False


def find_closest_block(q, units):
    nq = norm(q)
    if not nq:
        return None
    best_u, best_score = None, 0.0
    q_words = set(nq.split())
    for u in units:
        ut = norm(u.get("text"))
        if not ut:
            continue
        if nq in ut or table_row_match(q, u):
            return u, 1.0
        u_words = set(ut.split())
        jacc = len(q_words & u_words) / max(1, len(q_words | u_words))
        seq = SequenceMatcher(None, nq[:140], ut[:240]).ratio()
        score = 0.55 * jacc + 0.45 * seq
        if score > best_score:
            best_score = score
            best_u = u
    if best_u is not None and best_score >= 0.25:
        return best_u, best_score
    return None


def quotes_of(d):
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


def extract_numeric_tokens(text):
    """Extract Arabic numbers, percentages, and scientific notation values safely."""
    tokens = []
    for m in SCI_NUM_RE.finditer(text or ""):
        raw = m.group(0).strip()
        base_s = m.group(1).replace("−", "-").replace(",", "")
        exp_s = m.group(2) or m.group(3)
        is_pct = raw.endswith("%")
        try:
            base = float(base_s)
            if exp_s is not None:
                exp = int(exp_s.replace("−", "-"))
                if abs(exp) > 300:
                    continue
                val = base * (10.0 ** exp)
            else:
                val = base
        except (ValueError, OverflowError):
            continue
        if not math.isfinite(val):
            continue
        dec = len(base_s.split(".")[1]) if "." in base_s else 0
        tokens.append({"raw": raw, "base": base_s, "val": val, "dec": dec, "pct": is_pct, "has_exp": exp_s is not None})
    return tokens


def num_literal_in(tok, text):
    for st in extract_numeric_tokens(text):
        if st["pct"] == tok["pct"] and st["val"] == tok["val"] and math.isfinite(st["val"]):
            return True
    if tok["has_exp"]:
        return False
    t = norm(text)
    cands = {tok["base"]}
    if tok["base"].startswith("+"):
        cands.add(tok["base"].lstrip("+"))
    for c in cands:
        if not c:
            continue
        pct_tail = r"%" if tok["pct"] else r""
        if re.search(r"(?<![0-9.\-])%s%s(?![0-9.])" % (re.escape(c), pct_tail), t) or \
                re.search(r"(?<![0-9.\-])%s%s(?![0-9.])" % (re.escape(c), pct_tail), t.replace(",", "")):
            return True
    return False


def is_derived_or_rounded(target_tok, source_tokens):
    if not source_tokens:
        return False
    tv = target_tok["val"]
    tol = 0.51 * (10.0 ** (-target_tok["dec"])) + 1e-9

    # 1. Standard rounding from a single source value (e.g., 12.34 -> 12.3 or 12)
    for st in source_tokens:
        if abs(st["val"] - tv) <= max(tol, 1e-6 * max(1.0, abs(tv))):
            return True
        if st["val"] != 0 and abs(st["val"] * 100.0 - tv) <= max(tol, 1e-6 * max(1.0, abs(tv))):
            return True
        if abs(st["val"] / 100.0 - tv) <= max(tol, 1e-6 * max(1.0, abs(tv))):
            return True

    # 2. One-step arithmetic across any pair of source numbers
    vals = [st["val"] for st in source_tokens[:20]]
    n = len(vals)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = vals[i], vals[j]
            cands = [a + b, a - b, b - a, a * b]
            if b != 0:
                cands.extend([a / b, (a / b) * 100.0, ((a - b) / b) * 100.0, ((b - a) / b) * 100.0])
            if a != 0:
                cands.extend([b / a, (b / a) * 100.0, ((b - a) / a) * 100.0, ((a - b) / a) * 100.0])
            for c in cands:
                if math.isfinite(c) and abs(c - tv) <= max(tol, 1e-4 * max(1.0, abs(tv))):
                    return True

    # 3. Mean of >= 2 source values
    if 2 <= n <= 12:
        mean_v = sum(vals) / n
        if abs(mean_v - tv) <= max(tol, 1e-4 * max(1.0, abs(tv))):
            return True
    return False


def find_number_sentence(tok, text):
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or not num_literal_in(tok, line):
            continue
        for seg in re.split(r"(?<=[.!?。！？])\s+(?=[A-Z\u4e00-\u9fff(\[\"“])|(?<=[。！？])", line):
            seg = seg.strip()
            if seg and num_literal_in(tok, seg):
                return seg[:140]
        return line[:140]
    return None


def check_quotes_pages_numbers(r, units, units_by_id, max_pages_by_src, total_pages, warnings):
    stats = {"quotes_checked": 0, "quotes_missing": 0, "pages_checked": 0,
             "numbers_checked": 0, "derived_numbers": 0, "ungrounded_numbers": 0}

    for path, d, depth in walk_nested(r, "$", 0):
        if depth == 0 or not isinstance(d, dict):
            continue
        # Page and unit_id range checks
        p = d.get("page")
        sid = d.get("source_id") if isinstance(d.get("source_id"), str) else None
        if p is not None and not isinstance(p, bool):
            stats["pages_checked"] += 1
            limit = max_pages_by_src.get(sid) if (sid and sid in max_pages_by_src) else total_pages
            try:
                ok = limit is None or limit == 0 or (1 <= int(p) <= limit)
            except (TypeError, ValueError):
                ok = False
            if not ok:
                warnings.append({"code": "PAGE_OUT_OF_RANGE", "path": path + ".page", "value": p,
                                 "message": "%s.page=%s 超出有效页码范围 1..%s" % (path, p, limit)})
        for uk in ("unit_id", "table_unit_id", "caption_unit_id", "continued_from", "continues_in", "figure_caption"):
            uv = d.get(uk)
            if isinstance(uv, str) and UID_RE.match(uv):
                stats["pages_checked"] += 1
                if units_by_id and uv not in units_by_id:
                    warnings.append({"code": "UNIT_ID_NOT_FOUND", "path": "%s.%s" % (path, uk), "unit_id": uv,
                                     "message": "引用的区块 %s=%s 不存在于工作区 blocks.jsonl" % (uk, uv)})
                elif uk == "unit_id":
                    m_u = re.match(r"^(S\d+)-p(\d+)-b\d+$", uv)
                    if m_u:
                        u_sid, u_pg = m_u.group(1), int(m_u.group(2))
                        if (sid and sid != u_sid) or (p is not None and not isinstance(p, bool) and int(p) != u_pg):
                            warnings.append({"code": "LOCATOR_MISMATCH", "path": path, "unit_id": uv,
                                             "message": "%s 定位冲突：source_id/page (%s, %s) 与 unit_id=%s 不一致" % (path, sid, p, uv)})

        # Warn if a factual QA object has a non-empty, non-"未报告" answer with empty evidence
        if "evidence" in d and isinstance(d.get("evidence"), list) and len(d["evidence"]) == 0 and not isinstance(d.get("quote"), str):
            _, qa_ans = answer_text(d)
            if qa_ans and not EMPTY_ANSWER.match(qa_ans) and not NOT_REPORTED.search(qa_ans):
                warnings.append({"code": "EMPTY_EVIDENCE_FOR_FACT", "path": path,
                                 "message": "%s 给出了实质性答案但 evidence 为空" % path})

        # Verbatim quote check
        if isinstance(d.get("quote"), str):
            q = d["quote"].strip()
            if q and units:
                stats["quotes_checked"] += 1
                uid = d.get("unit_id")
                u = units_by_id.get(uid) if uid else None
                nq = norm(q)
                in_target = u is not None and (nq in norm(u.get("text")) or table_row_match(q, u))
                if not in_target:
                    hit = next((cand for cand in units if nq in norm(cand.get("text")) or table_row_match(q, cand)), None)
                    if hit is not None:
                        if uid:
                            warnings.append({
                                "code": "QUOTE_WRONG_LOCATOR", "path": path, "unit_id": uid,
                                "suggested_unit_id": hit.get("unit_id"), "suggested_page": hit.get("page"),
                                "closest_snippet": (hit.get("text") or "")[:140],
                                "message": "%s 的 quote 实际位于 %s（第 %s 页），而非 %s"
                                           % (path, hit.get("unit_id"), hit.get("page"), uid),
                            })
                    else:
                        stats["quotes_missing"] += 1
                        cand_res = find_closest_block(q, units)
                        w = {"code": "QUOTE_NOT_VERBATIM", "path": path, "quote": q[:100],
                             "message": "%s 的 quote 未能在原文逐字匹配" % path}
                        if cand_res:
                            bu, _ = cand_res
                            w["suggested_unit_id"] = bu.get("unit_id")
                            w["suggested_page"] = bu.get("page")
                            w["closest_snippet"] = (bu.get("text") or "")[:140]
                        warnings.append(w)

        # Smart numerical grounding on QA objects
        qs = quotes_of(d)
        if qs:
            k, ans = answer_text(d)
            if ans and not (k == "value" and "quote" in d and ans == d.get("quote")):
                # Strip explicit table/figure/equation label numbers so "Table 1" is not treated as an ungrounded metric
                cleaned_ans = re.sub(r"\b(?:Table|Fig(?:ure)?\.?|Plate|Eq(?:uation)?\.?)\s*S?\d+[A-Za-z]?\b", " ", ans, flags=re.I)
                cleaned_ans = re.sub(r"\bS\d+-p\d+-b\d+\b", " ", cleaned_ans)
                ans_tokens = extract_numeric_tokens(cleaned_ans)
                quote_src = " ".join(q.get("quote", "") for q in qs)
                cited_uids = []
                for q in qs:
                    qu = q.get("unit_id")
                    if isinstance(qu, str) and qu not in cited_uids:
                        cited_uids.append(qu)
                if isinstance(d.get("unit_id"), str) and d["unit_id"] not in cited_uids:
                    cited_uids.append(d["unit_id"])
                unit_texts = []
                for u in cited_uids:
                    ut = (units_by_id.get(u) or {}).get("text", "")
                    if ut and norm(ut) not in norm(quote_src):
                        unit_texts.append(ut)
                source_tokens = extract_numeric_tokens(quote_src + " " + " ".join(unit_texts))

                for tok in ans_tokens:
                    stats["numbers_checked"] += 1
                    if num_literal_in(tok, quote_src):
                        continue
                    found_uid, found_sent = None, None
                    for uid in cited_uids:
                        ut = (units_by_id.get(uid) or {}).get("text", "")
                        if ut and num_literal_in(tok, ut):
                            found_uid = uid
                            found_sent = find_number_sentence(tok, ut)
                            break
                    if found_uid:
                        stats["ungrounded_numbers"] += 1
                        warnings.append({
                            "code": "NUMBER_IN_UNIT_NOT_QUOTE",
                            "path": "%s.%s" % (path, k),
                            "number": tok["raw"],
                            "unit_id": found_uid,
                            "sentence": found_sent or "",
                            "message": "%s.%s 中的数字 %s 未在 quote 中，但存在于 %s 原文，建议将原句纳入 quote：%s"
                                       % (path, k, tok["raw"], found_uid, found_sent or ""),
                        })
                    elif is_derived_or_rounded(tok, source_tokens):
                        stats["derived_numbers"] += 1
                    else:
                        stats["ungrounded_numbers"] += 1
                        warnings.append({
                            "code": "UNGROUNDED_NUMBER",
                            "path": "%s.%s" % (path, k),
                            "number": tok["raw"],
                            "message": "%s.%s 中的数字 %s 未在 quote 或已引原文区块中出现，也非一步派生/常规舍入值"
                                       % (path, k, tok["raw"]),
                        })
    return stats


def _find_table(tables, ref):
    ref_n = norm(ref)
    for t in tables:
        for k in ("table_id", "label", "caption"):
            if t.get(k) and (norm(t[k]) == ref_n or (k != "caption" and ref_n and ref_n in norm(t[k]))):
                return t
    for t in tables:
        if t.get("caption") and ref_n and norm(t["caption"]).startswith(ref_n):
            return t
    return None


def _find_col(t, col):
    if isinstance(col, int) and not isinstance(col, bool):
        return col if 0 <= col < len(t.get("columns") or []) else None
    c = norm(col)
    cols = [norm(x) for x in (t.get("columns") or [])]
    for i, x in enumerate(cols):
        if x == c or x.split(" / ")[-1] == c:
            return i
    hits = [i for i, x in enumerate(cols) if c and c in x]
    return hits[0] if len(hits) == 1 else None


def _find_row(t, row):
    rows = t.get("rows") or []
    if isinstance(row, int) and not isinstance(row, bool):
        return row - 1 if 1 <= row <= len(rows) else None
    rn = norm(row)
    hits = [i for i, x in enumerate(rows) if x and norm(x[0]) == rn]
    if len(hits) == 1:
        return hits[0]
    hits = [i for i, x in enumerate(rows) if any(norm(c) == rn for c in x)]
    return hits[0] if len(hits) == 1 else None


def check_tables_and_missing(r, page_inv_doc, ref_tables, warnings):
    tables = []
    for path, d, _ in walk_nested(r, "$", 0):
        if isinstance(d, dict) and isinstance(d.get("rows"), list) and ("columns" in d or "n_cols" in d):
            tables.append(d)
            cols_val = d.get("columns") if isinstance(d.get("columns"), list) else []
            raw_ncol = len(cols_val) or d.get("n_cols")
            ncol = raw_ncol if (isinstance(raw_ncol, int) and not isinstance(raw_ncol, bool)) else None
            for i, row in enumerate(d["rows"]):
                if isinstance(row, list) and ncol and len(row) != ncol:
                    warnings.append({"code": "TABLE_RAGGED_ROW", "path": path,
                                     "message": "%s 第 %d 行有 %d 列，期望 %d 列" % (d.get("table_id") or path, i + 1, len(row), ncol)})
            if d.get("n_rows") is not None and d["n_rows"] != len(d["rows"]):
                warnings.append({"code": "TABLE_ROW_COUNT_MISMATCH", "path": path,
                                 "message": "%s n_rows=%s 与实际数据行 %d 不符" % (d.get("table_id") or path, d["n_rows"], len(d["rows"]))})
            segs = [s for s in (d.get("segments") or []) if isinstance(s, dict) and isinstance(s.get("data_rows"), list) and s["data_rows"]]
            if segs:
                last = segs[-1]["data_rows"][-1]
                if last is not None and last != len(d["rows"]):
                    warnings.append({"code": "TABLE_SEGMENT_RANGE_MISMATCH", "path": path,
                                     "message": "%s 分段行号止于 %s，数据行 %d" % (d.get("table_id") or path, last, len(d["rows"]))})

    # Prefer workspace reference tables over inline tables to prevent self-consistent fake tables masking real errors
    ws_tables = [t for t in (ref_tables or []) if isinstance(t, dict)]
    known = {(t.get("table_id"), t.get("caption")) for t in ws_tables}
    all_tables = ws_tables + [t for t in tables if (t.get("table_id"), t.get("caption")) not in known]

    cell_refs = 0
    for path, d, _ in walk_nested(r, "$", 0):
        if not isinstance(d, dict):
            continue
        tref = d.get("table") or d.get("table_id")
        if not tref or "row" not in d or "column" not in d or "value" not in d or "rows" in d:
            continue
        cell_refs += 1
        t = _find_table(all_tables, str(tref))
        if t is None:
            warnings.append({"code": "TABLE_REF_NOT_FOUND", "path": path, "message": "%s 找不到表 %s" % (path, tref)})
            continue
        ri, ci = _find_row(t, d["row"]), _find_col(t, d["column"])
        if ri is None or ci is None:
            warnings.append({"code": "TABLE_CELL_NOT_FOUND", "path": path,
                             "message": "%s 表 %s 中无法定位 行=%s 列=%s" % (path, tref, d["row"], d["column"])})
            continue
        row_obj = t["rows"][ri] if (isinstance(t.get("rows"), list) and ri < len(t["rows"])) else None
        cell = row_obj[ci] if (isinstance(row_obj, list) and ci < len(row_obj)) else None
        if norm(cell) != norm(d["value"]):
            warnings.append({"code": "TABLE_CELL_VALUE_MISMATCH", "path": path,
                             "message": "%s 值 %r 与单元格 %r 不符" % (path, d["value"], cell)})

    # Unreadable pages & "未报告" declaration check (supports uncertainty as list OR dict)
    pages = (page_inv_doc.get("pages") if isinstance(page_inv_doc, dict) else None) or []
    unread_pages = [p.get("page") for p in pages if isinstance(p, dict) and isinstance(p.get("page"), int) and p.get("extraction") not in (None, "ok", "ocr")]
    unc = r.get("uncertainty")
    decl_blob = json.dumps({"unreadable_regions": r.get("unreadable_regions"), "uncertainty": unc}, ensure_ascii=False)
    for pg in unread_pages:
        found = any(isinstance(u, dict) and u.get("page") == pg for u in (r.get("unreadable_regions") or [])) or \
            bool(re.search(r"(第\s*%d\s*页|page\s*%d\b|p\.?\s*%d\b)" % (pg, pg, pg), decl_blob, re.I))
        if not found:
            warnings.append({"code": "UNREADABLE_PAGE_UNDECLARED", "page": pg,
                             "message": "异常/扫描第 %d 页未在 unreadable_regions 或 uncertainty 中说明" % pg})

    nr_count = 0
    for _, d, _ in walk_nested(r, "$", 0):
        if isinstance(d, dict):
            _, ans = answer_text(d)
            if ans and NOT_REPORTED.search(ans):
                nr_count += 1
    unc_non_empty = False
    if isinstance(unc, list):
        unc_non_empty = any(not is_empty(x) for x in unc)
    elif isinstance(unc, dict):
        unc_non_empty = any(not is_empty(v) for v in unc.values())
    if nr_count > 0 and not unc_non_empty:
        warnings.append({"code": "NOT_REPORTED_UNDECLARED", "count": nr_count,
                         "message": "存在 %d 条“未报告”答案，但 uncertainty 为空" % nr_count})
    return {"inline_tables": len(tables), "cell_refs_checked": cell_refs, "unreadable_pages": unread_pages, "not_reported_answers": nr_count}


# ---------- Main Verifier ----------

def verify(input_dir, work_dir, output_dir):
    errors, warnings = [], []
    rp = os.path.join(output_dir, "result.json")
    case_obj = load_json_lenient(os.path.join(input_dir, "case.json"), {}) or {}
    task_path = os.path.join(input_dir, "task.md")
    task_md = open(task_path, encoding="utf-8", errors="replace").read() if os.path.isfile(task_path) else ""

    contract = ppp.extract_contract(case_obj, task_md)
    if not contract["fields"]:
        ws_contract = load_json_lenient(os.path.join(work_dir, "contract_summary.json"), {}) or {}
        if ws_contract.get("fields"):
            contract = ws_contract

    fields = contract.get("fields") or []
    fields_by_name = {f["name"]: f for f in fields if isinstance(f, dict) and f.get("name")}
    expected_case_id = contract.get("case_id") or (case_obj.get("case_id") if isinstance(case_obj, dict) else None)

    page_inv_doc = load_json_lenient(os.path.join(work_dir, "page_inventory.json"), {}) or {}
    units = load_jsonl(os.path.join(work_dir, "blocks.jsonl"))
    units_by_id = {u["unit_id"]: u for u in units if isinstance(u, dict) and u.get("unit_id")}
    ref_tables = load_json_lenient(os.path.join(work_dir, "tables_logical.json"), []) or []

    r = None
    if not os.path.isfile(rp):
        errors.append({"code": "RESULT_MISSING", "message": "输出文件缺失：%s" % rp})
    else:
        parsed_ok = False
        try:
            r = strict_load_json(rp)
            parsed_ok = True
        except Exception as exc:  # noqa: BLE001
            errors.append({"code": "INVALID_JSON", "message": "result.json 非合法严格 JSON：%s" % exc})
        if parsed_ok and not isinstance(r, dict):
            errors.append({"code": "ROOT_NOT_OBJECT", "message": "result.json 根节点必须为 JSON object"})
            r = None

    deliverables_checked = []
    q_stats = {}
    t_stats = {}

    if isinstance(r, dict):
        # 1. case_id check
        actual_cid = r.get("case_id")
        if is_empty(actual_cid):
            errors.append({"code": "CASE_ID_MISSING", "message": "顶层必填字段 case_id 缺失或为空"})
        elif expected_case_id and actual_cid != expected_case_id:
            errors.append({"code": "CASE_ID_MISMATCH",
                           "message": "case_id 不一致：期望 %r，实际 %r" % (expected_case_id, actual_cid)})

        # 2. Top-level (depth <= 1) contract checks
        all_unread = is_all_unreadable(page_inv_doc)
        for f in fields:
            fname = f["name"]
            if fname == "case_id":
                continue
            present = fname in r
            val = r.get(fname)
            if f.get("required", True):
                if is_valid_empty_collection(fname, val):
                    pass
                elif all_unread and val == [] and BLOCKS_FIELD_RE.search(fname) and not re.search(r"answer|qa\b|\bqa_|question", fname, re.I):
                    pass
                elif not present or is_empty(val):
                    errors.append({"code": "MISSING_REQUIRED_FIELD", "field": fname,
                                   "message": "顶层必填契约字段缺失或为空：%s" % fname})
                    continue
            if not present or val is None:
                continue
            if not type_matches(fname, val, f.get("type")):
                errors.append({"code": "TOP_LEVEL_TYPE_MISMATCH", "field": fname,
                               "expected": f.get("type"), "actual": type(val).__name__,
                               "message": "顶层字段 %s 类型不符：期望 %s，实际 %s" % (fname, f.get("type"), type(val).__name__)})
            if "const" in f and not _strict_eq(val, f["const"]):
                errors.append({"code": "TOP_LEVEL_CONST_VIOLATION", "field": fname,
                               "message": "顶层字段 %s=%r 违背 const=%r" % (fname, val, f["const"])})
            if "enum" in f and isinstance(f["enum"], list) and not any(_strict_eq(val, e) for e in f["enum"]):
                errors.append({"code": "TOP_LEVEL_ENUM_VIOLATION", "field": fname,
                               "message": "顶层字段 %s=%r 不在允许枚举 %s 内" % (fname, val, f["enum"])})

        # 3. Deliverable paths & hard Markdown/LaTeX/garbled checks
        deliverables_checked = check_deliverables_and_format(r, fields_by_name, output_dir, errors)

        # 4. Non-blocking depth > 1 & scientific quality warnings
        check_nested_schema(r, fields_by_name, warnings)
        max_pages_by_src = {}
        for p in (page_inv_doc.get("pages") or []):
            if isinstance(p, dict) and isinstance(p.get("page"), int):
                sid = p.get("source_id") or "S1"
                max_pages_by_src[sid] = max(max_pages_by_src.get(sid, 0), p["page"])
        total_pages = max(max_pages_by_src.values()) if max_pages_by_src else None
        q_stats = check_quotes_pages_numbers(r, units, units_by_id, max_pages_by_src, total_pages, warnings)
        t_stats = check_tables_and_missing(r, page_inv_doc, ref_tables, warnings)

    report = {
        "ok": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "deliverables_checked": deliverables_checked,
        "stats": dict(q_stats, **t_stats),
    }
    atomic_write_json(os.path.join(work_dir, "verify_report.json"), report)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    a = ap.parse_args()

    rep = verify(a.input, a.work, a.output)
    print("verify_pdf_pro: ok=%s errors=%d warnings=%d report=%s" % (
        rep["ok"], rep["error_count"], rep["warning_count"], os.path.join(a.work, "verify_report.json"),
    ))
    for e in rep["errors"][:15]:
        print("  ERROR [%s] %s" % (e.get("code"), e.get("message")))
    for w in rep["warnings"][:15]:
        print("  WARN  [%s] %s" % (w.get("code"), w.get("message")))
    sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main()
