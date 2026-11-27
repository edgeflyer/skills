#!/usr/bin/env python3
"""核对结果里每一条原文短引（quote）是否真的逐字出现在它所指的原文位置。

用法：
  python3 verify_quotes.py [--result /app/output/result.json] [--json 其他.json ...] [--units units.jsonl ...]
                           [--report PATH] [--max-list 15]

- 递归查找 JSON 里所有含 quote / evidence_quote / source_quote 键的对象。
- 定位顺序：unit_id → (source_id, paragraph_id) → (source_id, page) → 同一 source 全文 → 全部原文。
- 比对前按统一规则归一化（NFKC、去软连字符、合并行尾断词、统一引号破折号、压空白、casefold）。
- 找到但不在所指单元、而在别处的，算 WRONG_LOCATOR（warn）；哪里都找不到的算 QUOTE_NOT_FOUND（error），
  并给出最接近的原文片段，方便改正。
报告默认写到 $CASE_WORK_DIR/checks/verify_quotes.json。
"""
import argparse
import difflib
import glob
import json
import os
import re
import sys
import unicodedata

QUOTE_KEYS = ("quote", "evidence_quote", "source_quote")


def env_dir(name, default):
    return os.environ.get(name) or default


def norm(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("­", "")
    s = re.sub(r"(\w)-\s*\n\s*([a-z])", r"\1\2", s)
    s = re.sub(r"[‘’‛′]", "'", s)
    s = re.sub(r"[“”‟″]", '"', s)
    s = re.sub(r"[‐‑‒–—―−]", "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold()


def norm_tight(s):
    """再去掉所有空白，用来兼容 PDF 抽取时多出/少掉的空格。"""
    return re.sub(r"\s+", "", norm(s))


def load_units(paths):
    units = []
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            units.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except OSError:
            print("读不到 %s" % p, file=sys.stderr)
    return units


def walk(obj, path="$"):
    if isinstance(obj, dict):
        qk = next((k for k in QUOTE_KEYS if isinstance(obj.get(k), str) and obj.get(k).strip()), None)
        if qk:
            yield path, obj, qk
        for k, v in obj.items():
            yield from walk(v, "%s.%s" % (path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, "%s[%d]" % (path, i))


def closest(quote, text):
    nq, nt = norm(quote), norm(text)
    if not nq or not nt:
        return None, 0.0
    sm = difflib.SequenceMatcher(None, nq, nt, autojunk=False)
    m = sm.find_longest_match(0, len(nq), 0, len(nt))
    start = max(0, m.b - m.a)
    cand = nt[start:start + len(nq) + 10]
    ratio = difflib.SequenceMatcher(None, nq, cand[:len(nq)]).ratio()
    return cand[:200], round(ratio, 3)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    work = env_dir("CASE_WORK_DIR", "/app/work")
    ap.add_argument("--result", default=os.path.join(env_dir("CASE_OUTPUT_DIR", "/app/output"), "result.json"))
    ap.add_argument("--json", nargs="*", default=[], help="还要核对的其他 JSON/JSONL 文件")
    ap.add_argument("--units", nargs="*", default=None, help="默认：$CASE_WORK_DIR 下所有 *units*.jsonl")
    ap.add_argument("--report", default=os.path.join(work, "checks", "verify_quotes.json"))
    ap.add_argument("--max-list", type=int, default=15)
    a = ap.parse_args()

    upaths = a.units if a.units else sorted(glob.glob(os.path.join(work, "**", "*units*.jsonl"), recursive=True))
    units = load_units(upaths)
    if not units:
        print("没有原文单元可比对（先运行 source_index.py 生成 units.jsonl，或用 --units 指定）", file=sys.stderr)
        sys.exit(1)
    by_uid, by_para, by_page, by_src = {}, {}, {}, {}
    for u in units:
        t = u.get("text") or ""
        if u.get("unit_id"):
            by_uid[str(u["unit_id"])] = t
        sid = str(u.get("source_id")) if u.get("source_id") is not None else None
        pid = u.get("paragraph_id") or ((u.get("loc") or {}).get("value") if (u.get("loc") or {}).get("type") == "jats_paragraph" else None)
        if pid is not None:
            by_para.setdefault((sid, str(pid)), []).append(t)
        if u.get("page") is not None:
            by_page.setdefault((sid, int(u["page"])), []).append(t)
        by_src.setdefault(sid, []).append(t)
    norm_cache = {}

    def has(q, texts):
        nq, tq = norm(q), norm_tight(q)
        for t in texts:
            key = id(t)
            if key not in norm_cache:
                norm_cache[key] = (norm(t), norm_tight(t))
            nt, tt = norm_cache[key]
            if nq in nt or (len(tq) >= 8 and tq in tt):
                return True
        return False

    all_texts = [u.get("text") or "" for u in units]
    docs = []
    extra = [x for x in a.json if os.path.abspath(x) != os.path.abspath(a.result) and os.path.basename(x) != "audit.json"]
    for p in [a.result] + extra:
        if not os.path.isfile(p):
            if p == a.result:
                print("找不到 %s" % p, file=sys.stderr)
            continue
        try:
            if p.endswith(".jsonl"):
                with open(p, encoding="utf-8") as f:
                    docs.append((p, [json.loads(l) for l in f if l.strip()]))
            else:
                docs.append((p, json.load(open(p, encoding="utf-8"))))
        except Exception as e:
            print("解析失败 %s：%s" % (p, e), file=sys.stderr)

    issues, total, ok, wrong_loc = [], 0, 0, 0
    for fname, doc in docs:
        for path, obj, qk in walk(doc):
            total += 1
            q = obj[qk]
            sid = obj.get("source_id")
            sid = str(sid) if sid is not None else None
            target, label = None, None
            if obj.get("unit_id") is not None and str(obj["unit_id"]) in by_uid:
                target, label = [by_uid[str(obj["unit_id"])]], "unit_id=%s" % obj["unit_id"]
            elif obj.get("paragraph_id") is not None and (sid, str(obj["paragraph_id"])) in by_para:
                target, label = by_para[(sid, str(obj["paragraph_id"]))], "%s:%s" % (sid, obj["paragraph_id"])
            elif obj.get("page") is not None and isinstance(obj.get("page"), (int, float, str)) and str(obj.get("page")).isdigit() \
                    and (sid, int(obj["page"])) in by_page:
                target, label = by_page[(sid, int(obj["page"]))], "%s p.%s" % (sid, obj["page"])
            elif sid in by_src:
                target, label = by_src[sid], "source %s 全文" % sid
            where = {"file": os.path.basename(fname), "path": path}
            if obj.get("unit_id") is not None and str(obj["unit_id"]) not in by_uid:
                issues.append({"severity": "warn", "code": "LOCATOR_NOT_FOUND",
                               "message": "unit_id %s 不存在，改为在全文中查找" % obj["unit_id"], "where": where})
            if target is not None and has(q, target):
                ok += 1
                continue
            if has(q, all_texts):
                wrong_loc += 1
                ok += 1
                issues.append({"severity": "warn", "code": "WRONG_LOCATOR",
                               "message": "引文在原文中存在，但不在所指位置 %s" % label, "where": where})
                continue
            best, ratio = None, 0.0
            for t in (target or all_texts)[:400]:
                c, r = closest(q, t)
                if r > ratio:
                    best, ratio = c, r
            issues.append({"severity": "error", "code": "QUOTE_NOT_FOUND",
                           "message": "引文不在原文中：%s" % q[:120],
                           "where": dict(where, locator=label, closest=best, similarity=ratio)})

    rep = {"script": "verify_quotes", "ok": not any(i["severity"] == "error" for i in issues),
           "counts": {"quotes": total, "matched": ok, "unmatched": total - ok, "wrong_locator": wrong_loc,
                      "units_loaded": len(units)},
           "issues": issues}
    os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
    tmp = a.report + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    os.replace(tmp, a.report)
    print("引文核对：共 %d 条，命中 %d，未命中 %d，位置不准 %d（报告 %s）" % (total, ok, total - ok, wrong_loc, a.report))
    for i in [x for x in issues if x["severity"] == "error"][:a.max_list]:
        w = i["where"]
        print("  ✗ %s  %s\n    最接近：%s (相似度 %s)" % (w["path"], i["message"][:100], (w.get("closest") or "")[:100], w.get("similarity")))


if __name__ == "__main__":
    main()
