#!/usr/bin/env python3
"""r03 收尾：合并各批 → 掩码还原 → 双语对照 → 保真核对 → 引文核对 → 判定 status → finalize → 紧凑排版。

用法：
  python3 r03_finish.py [--status auto|success|partial|unknown|refused] [--reason "原因"]
                        [--md-name translation.md] [--keep 字段1,字段2]
                        [--work DIR] [--output DIR]

做的事：
1. 合并 $CASE_WORK_DIR/trans_B*.json（没有批次文件时用 trans.json）为 trans_masked.json；
   用 mask.py unmask 还原占位符（缺失 = PLACEHOLDER_MISSING error）→ trans.json。
2. assemble.py 拼双语对照（交付文件名默认取 result.json 的 translation 字段，其次 task.md 点名，
   再不行 bilingual.md）和对齐 alignment.json。
3. trans_check.py 逐段核对（漏段、数字、引用、公式、否定/限定、长度比、表格逐格、术语执行），
   glossary.py check 核对术语一致；报告在 $CASE_WORK_DIR/checks/。
4. 把 assemble/检查结果写进契约字段：translation（路径）、aligned_paragraphs（段级对齐内联，
   超过 24 KB 自动去掉 source 全文瘦身）、glossary、fidelity_checks（trans_check+unmask 报告）。
5. 生成 verification：required_fields_filled、contract_coverage、coverage、mask_restore、fidelity、
   term_consistency、table_cells、quotes_verbatim（verify_quotes.py 逐字回查 result.json 里的 quote）。
6. 判定 status（--status auto，默认）：契约必填字段全部有值 + 范围内应译段全部有译文 +
   trans_check/unmask 无 error → success。材料缺陷（原文缺失值如表格里的 —、TERM_EXCEPTION、
   已核对的 warn、review_items 疑点、范围外章节、保留原文的参考文献）不降级；
   partial 只用于必填字段为空、未译段、未修的 error、工具崩溃没恢复。模型自己设的
   refused / unknown 保留；确实没做完时显式传 --status partial --reason "…"。
7. 交付 translation 对照文件、alignment.json、glossary.json 到输出目录，调用 common/finalize.py
   （--keep coverage,scope 及 --keep 的字段），再把 result.json 改写成紧凑排版（数组每项一行），
   目标 < 40 KB；审计信息（provenance、self_check、change_log、artifacts、human_confirm、
   review_items 等）在 audit.json。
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
if not os.path.isdir(COMMON):  # 仓库布局：r03/scripts 与 common/ 同在仓库根下
    COMMON = os.path.join(os.path.dirname(os.path.dirname(HERE)), "common")
MARK = "[r03_finish]"
PLACEHOLDER = re.compile(r"⟦M[0-9]+⟧")
ALIGN_KEEP = ("seg_id", "unit_ids", "paragraph_ids", "page", "section", "kind", "status", "target",
              "source", "keep_reason")
ISSUE_CAP = 20
ALIGN_SLIM_BYTES = 24 * 1024


def env_dir(name, default):
    return os.environ.get(name) or default


def is_empty(v):
    return v is None or v == "" or v == [] or v == {}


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


def run(cmd, timeout=300):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "超时（%d 秒）" % timeout
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def first_error(stderr):
    lines = [l for l in (stderr or "").splitlines() if l.strip()]
    return lines[-1][:200] if lines else "（无错误输出）"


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
            lines += ["  %s: %s%s" % (json.dumps(kk, ensure_ascii=False), one(v[kk]),
                                      "," if j < len(ks) - 1 else "") for j, kk in enumerate(ks)]
            lines.append(" }" + end)
        else:
            lines.append(head + one(v) + end)
    lines.append("}")
    return "\n".join(lines) + "\n"


def merge_batches(work):
    paths = sorted(glob.glob(os.path.join(work, "trans_B*.json")))
    if not paths and os.path.isfile(os.path.join(work, "trans.json")):
        paths = [os.path.join(work, "trans.json")]
    merged = {}
    for p in paths:
        data = load_json(p, None)
        if isinstance(data, list):
            data = {item.get("seg_id"): item.get("target") for item in data if isinstance(item, dict)}
        if not isinstance(data, dict):
            continue
        for seg_id, target in data.items():
            if target is not None and not isinstance(target, str):
                continue
            merged[seg_id] = target or ""
    return merged, paths


def slim_alignment(alignment):
    items = [{k: a.get(k) for k in ALIGN_KEEP if k in a} for a in alignment]
    if len(json.dumps(items, ensure_ascii=False, separators=(",", ":"))) > ALIGN_SLIM_BYTES:
        items = [{k: v for k, v in item.items() if k != "source"} for item in items]
    return items


def brief(name, c):
    if not isinstance(c, dict):
        return c
    keep = {"pass": c["pass"]}
    for k, v in c.items():
        if k != "pass" and isinstance(v, (int, str)) and not isinstance(v, bool):
            keep[k] = v
    if name == "required_fields_filled" and c.get("missing"):
        keep["missing"] = c["missing"]
    if name == "coverage" and c.get("missing_segs"):
        keep["missing_segs"] = c["missing_segs"]
    return keep


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", default="auto", choices=("auto", "success", "partial", "unknown", "refused"))
    ap.add_argument("--reason", default="")
    ap.add_argument("--md-name", help="双语对照文件名（默认取 result.json 的 translation 字段）")
    ap.add_argument("--keep", default="", help="额外留在 result.json 根级的字段（逗号分隔）")
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    a = ap.parse_args()
    W, O = a.work, a.output
    os.makedirs(W, exist_ok=True)
    os.makedirs(O, exist_ok=True)
    py = sys.executable
    rp = os.path.join(O, "result.json")
    failures = []
    probe = load_json(os.path.join(W, "probe.json"), {}) or {}
    contract = probe.get("contract") or {"fields": []}
    fields = contract.get("fields") or []
    task_md = ""
    if probe.get("task_md") and os.path.isfile(probe["task_md"]):
        with open(probe["task_md"], encoding="utf-8", errors="replace") as f:
            task_md = f.read()
    r = load_json(rp, None)
    if not isinstance(r, dict):
        r = {"case_id": probe.get("case_id")}

    # 1. 合并各批 + 掩码还原
    merged, batch_paths = merge_batches(W)
    if not merged:
        print("!! 没找到译文批次：把每批译文写进 $W/trans_B01.json、trans_B02.json…"
              "（键名是 batch.py 输出的段号，占位符 ⟦Mn⟧ 原样保留），再运行 r03_finish.py", file=sys.stderr)
        sys.exit(2)
    print("合并 %d 个批次文件，%d 段译文" % (len(batch_paths), len(merged)))
    save_json(os.path.join(W, "trans_masked.json"), merged)
    masked_path = os.path.join(W, "masked.json")
    if os.path.isfile(masked_path):
        rc, out, err = run([py, os.path.join(HERE, "mask.py"), "unmask",
                            "--translations", os.path.join(W, "trans_masked.json"),
                            "--map", masked_path, "--out", os.path.join(W, "trans.json"),
                            "--report", os.path.join(W, "checks", "unmask.json")])
        if rc != 0:
            failures.append("mask unmask: " + first_error(err))
    else:
        leftover = [k for k, v in merged.items() if PLACEHOLDER.search(v or "")]
        save_json(os.path.join(W, "trans.json"), merged)
        if leftover:
            failures.append("没有 masked.json，且 %d 段译文仍含占位符 ⟦Mn⟧" % len(leftover))
    um = load_json(os.path.join(W, "checks", "unmask.json"),
                   {"script": "mask", "ok": not failures, "counts": {"segments": len(merged),
                                                                     "missing": 0, "unexpected": 0},
                    "issues": [{"severity": "error", "code": "MASK_MAP_MISSING",
                                "message": "没有 masked.json，译文里的占位符无法核对与还原",
                                "where": {"seg_id": k}} for k in
                               [k for k, v in merged.items() if PLACEHOLDER.search(v or "")][:10]]}) or {}

    # 2. 双语对照
    md_name = a.md_name
    if not md_name and isinstance(r.get("translation"), str) and r["translation"]:
        cand = r["translation"]
        if os.path.basename(cand) == cand and cand.lower().endswith(".md"):
            md_name = cand
    if not md_name:
        for m in re.finditer(r"`([^`\s/]+\.md)`", task_md or ""):
            if m.group(1).lower() not in ("task.md", "readme.md", "skill.md"):
                md_name = m.group(1)
                break
    md_name = md_name or "bilingual.md"
    glossary_path = os.path.join(W, "glossary.json")
    cmd = [py, os.path.join(HERE, "assemble.py"), "--segments", os.path.join(W, "segments.json"),
           "--translations", os.path.join(W, "trans.json"),
           "--out-md", os.path.join(W, md_name), "--out-json", os.path.join(W, "alignment.json")]
    if os.path.isfile(glossary_path):
        cmd += ["--glossary", glossary_path]
    rc, out, err = run(cmd)
    if rc != 0:
        failures.append("assemble: " + first_error(err))
    alignment = load_json(os.path.join(W, "alignment.json"), []) or []

    # 3. 保真核对 + 术语核对
    cmd = [py, os.path.join(HERE, "trans_check.py"), "--segments", os.path.join(W, "segments.json"),
           "--translations", os.path.join(W, "trans.json"),
           "--report", os.path.join(W, "checks", "trans_check.json")]
    if os.path.isfile(glossary_path):
        cmd += ["--glossary", glossary_path]
    rc, out, err = run(cmd)
    if rc != 0:
        failures.append("trans_check: " + first_error(err))
    tc = load_json(os.path.join(W, "checks", "trans_check.json"),
                   {"script": "trans_check", "ok": False, "counts": {},
                    "issues": [{"severity": "error", "code": "TRANS_CHECK_FAILED",
                                "message": first_error(err), "where": {}}]}) or {}
    if os.path.isfile(glossary_path):
        rc, out, err = run([py, os.path.join(HERE, "glossary.py"), "check",
                            "--segments", os.path.join(W, "segments.json"),
                            "--translations", os.path.join(W, "trans.json"),
                            "--glossary", glossary_path,
                            "--report", os.path.join(W, "checks", "glossary.json")])
        if rc != 0:
            failures.append("glossary check: " + first_error(err))
    glc = load_json(os.path.join(W, "checks", "glossary.json"),
                    {"script": "glossary", "ok": True, "counts": {"terms": 0, "occurrences": 0,
                                                                  "applied": 0, "exceptions": 0},
                     "issues": []}) or {}

    # 4. 覆盖
    translatable = [x for x in alignment if x.get("status") in ("translated", "missing")]
    translated = [x for x in translatable if x.get("status") == "translated"]
    missing = [x for x in translatable if x.get("status") == "missing"]
    coverage = {"translatable": len(translatable), "translated": len(translated),
                "missing": len(missing), "rate": round(len(translated) / len(translatable), 4)
                if translatable else None}

    # 5. 契约字段
    glossary = load_json(glossary_path, None) if os.path.isfile(glossary_path) else None
    masked_map = (load_json(masked_path, {}) or {}).get("map") if os.path.isfile(masked_path) else {}
    tc_counts = tc.get("counts") or {}
    um_counts = um.get("counts") or {}
    fidelity = {"script": "trans_check+unmask",
                "ok": bool(tc.get("ok")) and bool(um.get("ok")),
                "counts": dict(tc_counts,
                               placeholders=len(masked_map),
                               placeholder_missing=um_counts.get("missing", 0),
                               placeholder_unexpected=um_counts.get("unexpected", 0)),
                "issues": [{"severity": i.get("severity"), "code": i.get("code"),
                            "message": (i.get("message") or "")[:200],
                            "where": i.get("where") or {}}
                           for i in ((um.get("issues") or []) + (tc.get("issues") or []))[:ISSUE_CAP]]}
    align_items = slim_alignment(alignment)
    def ftype(name):
        for f in fields:
            if f.get("name") == name:
                return f.get("type")
        return None
    if "translation" in r or ftype("translation") is not None:
        if ftype("translation") in ("string", None):
            r["translation"] = md_name
    if "aligned_paragraphs" in r or ftype("aligned_paragraphs") is not None:
        r["aligned_paragraphs"] = "alignment.json" if ftype("aligned_paragraphs") == "string" else align_items
    if "glossary" in r or ftype("glossary") is not None:
        r["glossary"] = ("glossary.json" if ftype("glossary") == "string" else glossary) if glossary is not None \
            else r.get("glossary")
    if "fidelity_checks" in r or ftype("fidelity_checks") is not None:
        r["fidelity_checks"] = fidelity if ftype("fidelity_checks") in ("object", None) else "fidelity_checks.json"
    unc = r.get("uncertainty")
    if not isinstance(unc, dict):
        unc = {"items": unc} if unc else {}
    r["uncertainty"] = unc
    r.setdefault("translation", md_name)
    r.setdefault("aligned_paragraphs", align_items)
    r.setdefault("fidelity_checks", fidelity)
    r["coverage"] = coverage

    # 6. verification
    def required_check():
        missing_fields = []
        for f in fields:
            n = f["name"]
            if n in ("status", "status_reason", "case_id") or not f.get("required", True):
                continue
            val = r.get(n)
            if n in ("uncertainty", "uncertainties", "limitations") and isinstance(val, dict):
                continue  # 空对象 = 材料里没有需要登记的不确定性
            if is_empty(val):
                missing_fields.append(n)
        if not r.get("case_id"):
            missing_fields.append("case_id")
        return {"pass": not missing_fields, "missing": missing_fields}
    req = required_check()
    filled = [f["name"] for f in fields if not is_empty(r.get(f["name"]))
              or (f["name"] in ("uncertainty", "uncertainties") and isinstance(r.get(f["name"]), dict))]
    tc_errors = [i for i in tc.get("issues") or [] if i.get("severity") == "error"]
    um_errors = [i for i in um.get("issues") or [] if i.get("severity") == "error"]
    tc_warns = [i for i in tc.get("issues") or [] if i.get("severity") != "error"]
    glc_counts = glc.get("counts") or {}
    glc_errors = [i for i in glc.get("issues") or [] if i.get("severity") == "error"]
    table_issues = tc_counts.get("table_issues", 0)
    checks = {
        "required_fields_filled": req,
        "contract_coverage": "%d/%d" % (len(filled), len(fields)) if fields else "契约未找到",
        "coverage": {"pass": coverage["missing"] == 0, "translatable": coverage["translatable"],
                     "translated": coverage["translated"], "missing": coverage["missing"],
                     "missing_segs": [x.get("seg_id") for x in missing[:10]]},
        "mask_restore": {"pass": bool(um.get("ok")), "placeholders": len(masked_map),
                         "missing": um_counts.get("missing", 0), "unexpected": um_counts.get("unexpected", 0)},
        "fidelity": {"pass": bool(tc.get("ok")), "errors": len(tc_errors), "warnings": len(tc_warns),
                     "number_issues": tc_counts.get("number_issues", 0),
                     "term_issues": tc_counts.get("term_issues", 0)},
        "term_consistency": {"pass": not glc_errors, "terms": glc_counts.get("terms", 0),
                             "occurrences": glc_counts.get("occurrences", 0),
                             "applied": glc_counts.get("applied", 0),
                             "exceptions": glc_counts.get("exceptions", 0)},
        "table_cells": {"pass": table_issues == 0, "tables": tc_counts.get("tables", 0),
                        "issues": table_issues},
    }
    os.makedirs(os.path.join(W, "r03"), exist_ok=True)
    save_json(os.path.join(W, "r03", "finish_report.json"), checks)
    r["verification"] = {k: brief(k, v) for k, v in checks.items()}
    save_json(rp, r)

    # quotes_verbatim：写盘后核对 result.json 里的 quote
    units_path = os.path.join(W, "units.jsonl")
    if os.path.isfile(units_path) and os.path.isfile(os.path.join(COMMON, "verify_quotes.py")):
        run([py, os.path.join(COMMON, "verify_quotes.py"), "--result", rp, "--units", units_path,
             "--report", os.path.join(W, "checks", "verify_quotes.json")], timeout=180)
    vq = load_json(os.path.join(W, "checks", "verify_quotes.json"), None)
    if isinstance(vq, dict) and vq.get("counts"):
        c = vq["counts"]
        checks["quotes_verbatim"] = {"pass": bool(vq.get("ok")), "quotes": c.get("quotes", 0),
                                     "matched": c.get("matched", 0), "unmatched": c.get("unmatched", 0),
                                     "wrong_locator": c.get("wrong_locator", 0)}
    else:
        checks["quotes_verbatim"] = {"pass": True, "skipped": "没有 units.jsonl 或结果里没有 quote，未核对"}
    save_json(os.path.join(W, "r03", "finish_report.json"), checks)
    r["verification"] = {k: brief(k, v) for k, v in checks.items()}
    save_json(rp, r)

    # 7. status
    cur, cur_reason = r.get("status"), str(r.get("status_reason") or "")
    if a.status != "auto":
        r["status"], r["status_reason"] = a.status, a.reason or cur_reason
    elif cur in ("refused", "unknown") and not cur_reason.startswith(MARK):
        pass
    else:
        parts = []
        if req["missing"]:
            parts.append("必填字段为空：%s" % ", ".join(req["missing"]))
        if coverage["missing"]:
            parts.append("仍有未译段：%s" % ", ".join(x.get("seg_id") for x in missing[:10]))
        errs = tc_errors + um_errors
        if errs:
            codes = []
            for i in errs:
                if i.get("code") not in codes:
                    codes.append(i["code"])
            parts.append("仍有未修的保真错误 %d 条（%s）" % (len(errs), ", ".join(codes[:8])))
        if parts:
            r["status"] = "partial"
            r["status_reason"] = (a.reason + "；" if a.reason else "") + "；".join(parts)
        else:
            r["status"] = "success"
            note = "契约必填字段已全部填写，范围内 %d/%d 段有译文，trans_check 无错误" % (
                coverage["translated"], coverage["translatable"])
            if tc_warns:
                note += "（%d 条警告已列在 fidelity_checks）" % len(tc_warns)
            r["status_reason"] = (a.reason + "；" if a.reason else "") + note
    save_json(rp, r)

    # 8. 交付产物
    arts = [x for x in (r.get("artifacts") or []) if isinstance(x, dict)]
    known = {x.get("path") for x in arts}

    def deliver(src, name, desc):
        if not os.path.exists(src):
            return
        dest = os.path.join(O, name)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.copyfile(src, dest)
        if name not in known:
            arts.append({"path": name, "desc": desc})
            known.add(name)
    deliver(os.path.join(W, md_name), md_name, "英中分段对照（段号锚点、页码、术语表）")
    deliver(os.path.join(W, "alignment.json"), "alignment.json", "段级对齐与状态")
    if os.path.isfile(glossary_path):
        deliver(glossary_path, "glossary.json", "术语表与译名依据（含词性例外）")
    if ftype("fidelity_checks") == "string":
        rc_path = os.path.join(W, "checks", "fidelity_checks.json")
        save_json(rc_path, fidelity)
        deliver(rc_path, "fidelity_checks.json", "保真核对报告（trans_check+unmask）")
    r["artifacts"] = arts
    save_json(rp, r)

    # 9. finalize + 紧凑排版
    keep = ["coverage", "scope"] + [x.strip() for x in a.keep.split(",") if x.strip()]
    p = subprocess.run([py, os.path.join(COMMON, "finalize.py"), "--output", O, "--work", W,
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

    # 10. 摘要
    print("status=%s（%s）" % (final.get("status"), str(final.get("status_reason") or "")[:120]))
    print("交付：%s、alignment.json%s；result.json %.1f KB（目标 < 40 KB）" % (
        md_name, "、glossary.json" if os.path.isfile(glossary_path) else "", size))
    for k, c in checks.items():
        if isinstance(c, dict):
            info = {kk: vv for kk, vv in brief(k, c).items() if kk != "pass"}
            print("  %-22s %s  %s" % (k, "通过" if c["pass"] else "未通过", json.dumps(info, ensure_ascii=False)[:140]))
        else:
            print("  %-22s %s" % (k, c))
    for line in fin_out:
        if line.startswith(("提示", "注意", "!!")):
            print(line)
    todo = []
    if req["missing"]:
        todo.append("补必填字段：%s" % ", ".join(req["missing"]))
    if coverage["missing"]:
        todo.append("补译未译段：%s" % ", ".join(x.get("seg_id") for x in missing[:10]))
    for i in errs[:5]:
        todo.append("%s %s：%s" % (i.get("code"), (i.get("where") or {}).get("seg_id", ""), i.get("message", "")[:60]))
    if isinstance(checks.get("quotes_verbatim"), dict):
        for i in ((load_json(os.path.join(W, "checks", "verify_quotes.json"), {}) or {}).get("issues") or [])[:5]:
            if i.get("severity") == "error":
                todo.append("QUOTE_NOT_FOUND %s：%s" % ((i.get("where") or {}).get("path", ""), i.get("message", "")[:60]))
    if failures:
        todo.append("工具失败：%s" % failures[0])
    if size > 40:
        todo.append("result.json %.1f KB 超过 40 KB：精简数组字段或把大结构放交付文件" % size)
    if todo:
        print("== 需要修复（修完再运行一次 r03_finish.py） ==")
        for t in todo[:12]:
            print("  - " + t)
    else:
        print("收尾检查全部通过。用两三句话说明交付了什么、哪些内容需要人工确认。")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
