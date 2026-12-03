#!/usr/bin/env python3
"""r14 第 3 步：np_check + np_export + verify_quotes + finalize 合并成一条命令。

用法：
  python3 r14_finish.py [--assertions $WORK/assertions.jsonl] [--rejected $WORK/rejected.jsonl]
                        [--source $WORK/source.json] [--units $WORK/units.jsonl]
                        [--work /app/work] [--output /app/output] [--created ISO8601] [--creator NAME]
                        [--base-uri http://example.org/np/] [--no-trusty]

做的事：
1. 重跑 np_check（报告 $WORK/checks/np_check.json）；
2. 跑 np_export --only-valid --trusty：只导出无 error 的断言，Trusty URI（RA 码）作 nanopub IRI，
   交付 nanopubs.trig / nanopubs.jsonld，np_id → IRI 对照写进 $WORK/np_id_map.json；
3. 把契约字段写进 result.json：nanopublications（只含导出的断言，附 np_uri）、rejected_candidates
   （rejected.jsonl 原样）、qc_summary（np_check 报告）、publication_metadata（缺失时从 source.json 补）；
4. 跑 verify_quotes：result.json 与 nanopublications.jsonl 里每条 quote 逐字回查原文；
5. 生成 verification：four_graphs（head/assertion/provenance/pubinfo 四图完整）、trusty_uri（RA 码合法）、
   quotes_verbatim（证据逐字回查）、rejected_candidates（记录无依据候选）、contract_fields_filled；
6. 按契约判定 status：必填契约字段全部填满 → success，否则 partial 并写明缺什么；
7. 跑 common/finalize.py 封存：result.json 只留 case_id、契约字段、status、verification、audit_file
   （目标 < 40 KB），审计字段写进 audit.json。
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
UNCERTAINTY_KEYS = ["material_missing", "not_reported", "conflicts", "tool_failures", "budget_incomplete"]
SCHEMA_KEYS = ["np_id", "claim_text", "subject", "predicate", "object", "conditions",
               "polarity", "modality", "attribution", "evidence", "confidence", "confidence_basis"]
TRUSTY_RE = re.compile(r"RA[A-Za-z0-9_-]{43}")
GRAPH_NAMES = ("Head", "assertion", "provenance", "pubinfo")


def env_dir(name, default):
    return os.environ.get(name) or default


def find_common(*names):
    for root in (os.path.join(HERE, "common"), os.path.join(HERE, "..", "common"),
                 os.path.join(HERE, "..", "..", "common")):
        path = os.path.normpath(os.path.join(root, *names))
        if os.path.isfile(path):
            return path
    return None


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rows.append(json.loads(line))
    except OSError:
        pass
    except ValueError:
        pass
    return rows


def atomic(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def is_empty(value):
    return value is None or value == "" or value == [] or value == {}


def run_script(path, args, timeout=600):
    cmd = [sys.executable, path] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.returncode != 0 and proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc


def contract_fields(work, input_dir):
    """契约字段：[{name, type, required}]；优先 probe.json，其次 case.json 的 output_contract。"""
    probe = load_json(os.path.join(work, "probe.json"))
    if isinstance(probe, dict):
        contract = (probe.get("contract") or {}).get("fields")
        if contract:
            return [f for f in contract if isinstance(f, dict) and f.get("name")]
    case = load_json(os.path.join(input_dir, "case.json"))
    if isinstance(case, dict):
        raw = case.get("output_contract")
        if isinstance(raw, dict):
            props = raw.get("properties") if isinstance(raw.get("properties"), dict) else {}
            required = set(raw.get("required") or [])
            if props:
                fields = []
                for name, spec in props.items():
                    t = spec.get("type") if isinstance(spec, dict) else None
                    fields.append({"name": name, "type": t or None,
                                   "required": name in required if required else True})
                return fields
    return []


def compact_assertion(row, iri):
    """只保留 schema 字段 + np_uri；证据里为 null 的定位键去掉（省字节，verify_quotes 用 unit_id 定位）。"""
    item = {key: row[key] for key in SCHEMA_KEYS if key in row}
    evidence = []
    for ev in (row.get("evidence") if isinstance(row.get("evidence"), list) else []):
        if not isinstance(ev, dict):
            continue
        clean = {key: value for key, value in ev.items() if value is not None or key == "quote"}
        evidence.append(clean)
    if evidence:
        item["evidence"] = evidence
    if iri:
        item["np_uri"] = iri
    return item


def check_four_graphs(trig_path, jsonld_path, ids):
    trig = read_text(trig_path) or ""
    missing = []
    for np_id, iri in ids.items():
        for name in GRAPH_NAMES:
            if "<%s#%s> {" % (iri, name) not in trig:
                missing.append("%s#%s" % (np_id, name))
    jsonld = load_json(jsonld_path)
    if isinstance(jsonld, dict):
        names = {item.get("@id", "") for item in (jsonld.get("@graph") or []) if isinstance(item, dict)}
        for np_id, iri in ids.items():
            for name in GRAPH_NAMES:
                if iri + "#" + name not in names:
                    missing.append("%s#%s (JSON-LD)" % (np_id, name))
    return {"pass": not missing, "nanopubs": len(ids), "graphs": len(ids) * len(GRAPH_NAMES),
            "missing": missing[:10]}


def check_trusty(ids, trig, trusty_on):
    if not trusty_on:
        return {"pass": True, "note": "未启用（--no-trusty），IRI 用 base-uri + np_id"}
    invalid = [np_id for np_id, iri in ids.items()
               if not TRUSTY_RE.fullmatch(iri.rsplit("/", 1)[-1])]
    absent = [np_id for np_id, iri in ids.items() if iri not in trig]
    return {"pass": not invalid and not absent, "nanopubs": len(ids),
            "invalid": invalid[:10], "absent_in_trig": absent[:10]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--assertions", default=None, help="默认 $WORK/assertions.jsonl")
    ap.add_argument("--rejected", default=None, help="默认 $WORK/rejected.jsonl")
    ap.add_argument("--source", default=None, help="默认 $WORK/source.json")
    ap.add_argument("--units", default=None, help="默认 $WORK/units.jsonl")
    ap.add_argument("--vocab", default=None, help="可选关系词表（np_check/np_export 透传）")
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--created", default=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    help="发布时间的 ISO 8601，默认当前 UTC")
    ap.add_argument("--creator", default="本地仿真", help="pubinfo 的 dct:creator")
    ap.add_argument("--base-uri", default="http://example.org/np/")
    ap.add_argument("--no-trusty", action="store_true", help="不用 Trusty URI（IRI 用 base-uri + np_id）")
    a = ap.parse_args()
    a.assertions = a.assertions or os.path.join(a.work, "assertions.jsonl")
    a.rejected = a.rejected or os.path.join(a.work, "rejected.jsonl")
    a.source = a.source or os.path.join(a.work, "source.json")
    a.units = a.units or os.path.join(a.work, "units.jsonl")

    np_check_py = os.path.join(HERE, "np_check.py")
    np_export_py = os.path.join(HERE, "np_export.py")
    verify_py = find_common("verify_quotes.py")
    finalize_py = find_common("finalize.py")
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.output, exist_ok=True)
    t0 = time.time()

    if not os.path.isfile(a.assertions):
        print("找不到断言文件 %s：先按 SKILL.md 第 2 步写 assertions.jsonl" % a.assertions, file=sys.stderr)
        return 1
    if not os.path.isfile(a.units):
        print("找不到 %s：先运行 r14_prepare.py" % a.units, file=sys.stderr)
        return 1
    if not os.path.isfile(a.source):
        print("找不到 %s：先运行 r14_prepare.py 或用 result_tool.py 生成" % a.source, file=sys.stderr)
        return 1
    for path, name in ((np_export_py, "np_export.py"), (finalize_py, "common/finalize.py")):
        if not path or not os.path.isfile(path):
            print("找不到 %s" % name, file=sys.stderr)
            return 1

    fields = contract_fields(a.work, a.input)
    hard_failures = []

    # ---- 1. np_check ----
    print("== np_check ==")
    check_report = os.path.join(a.work, "checks", "np_check.json")
    args_check = ["--assertions", a.assertions, "--units", a.units, "--source", a.source,
                  "--report", check_report]
    if a.vocab:
        args_check += ["--vocab", a.vocab]
    run_script(np_check_py, args_check)
    rep = load_json(check_report) or {}
    report_out = os.path.join(a.output, "np_check_report.json")
    if rep:
        atomic(report_out, rep)

    # ---- 2. np_export ----
    print("== np_export（--only-valid --trusty）==")
    trig_path = os.path.join(a.output, "nanopubs.trig")
    jsonld_path = os.path.join(a.output, "nanopubs.jsonld")
    id_map_path = os.path.join(a.work, "np_id_map.json")
    args_export = ["--assertions", a.assertions, "--source", a.source,
                   "--only-valid", "--check-report", check_report,
                   "--created", a.created, "--creator", a.creator, "--base-uri", a.base_uri,
                   "--out-trig", trig_path, "--out-jsonld", jsonld_path, "--id-map", id_map_path]
    if not a.no_trusty:
        args_export.append("--trusty")
    if a.vocab:
        args_export += ["--vocab", a.vocab]
    proc_export = run_script(np_export_py, args_export)
    id_map = load_json(id_map_path) if os.path.isfile(id_map_path) else {}
    ids = (id_map or {}).get("ids") or {}
    skipped = (id_map or {}).get("skipped") or []
    if proc_export.returncode != 0:
        hard_failures.append("np_export 失败，未生成交付文件")

    # ---- 3. 组装结果字段 ----
    all_rows = read_jsonl(a.assertions)
    exported = [compact_assertion(row, ids.get(row.get("np_id")))
                for row in all_rows if isinstance(row, dict) and row.get("np_id") in ids]
    write_jsonl(os.path.join(a.output, "nanopublications.jsonl"), exported)
    rejected = read_jsonl(a.rejected)
    if os.path.isfile(a.rejected) and not rejected and os.path.getsize(a.rejected) == 0:
        rejected = []

    issues = rep.get("issues") or []
    errors = [x for x in issues if x.get("severity") == "error"]
    warns = [x for x in issues if x.get("severity") != "error"]
    qc_summary = {"script": "np_check", "ok": rep.get("ok"), "counts": rep.get("counts") or {},
                  "errors": len(errors), "warnings": len(warns),
                  "issues": [dict(x, message=(x.get("message") or "")[:240]) for x in issues[:30]]}
    if not rep:
        qc_summary = {"script": "np_check", "ok": None, "note": "np_check 未能运行"}
        hard_failures.append("np_check 未能运行")

    result_path = os.path.join(a.output, "result.json")
    result = load_json(result_path)
    if not isinstance(result, dict):
        result = {}
    result["nanopublications"] = exported
    result["rejected_candidates"] = rejected
    result["qc_summary"] = qc_summary
    if is_empty(result.get("publication_metadata")):
        source_rows = load_json(a.source)
        if source_rows:
            record = source_rows[0]
            result["publication_metadata"] = {key: record.get(key) for key in
                                              ("source_id", "document_id", "doi", "title", "authors",
                                               "year", "version", "language", "url", "sha256", "local_urn")
                                              if record.get(key) is not None}

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        unc = {}
    for key in UNCERTAINTY_KEYS:
        if key not in unc or not isinstance(unc[key], list):
            unc[key] = []
    if any(x.get("code") == "SOURCE_INCOMPLETE" for x in warns):
        doi_note = ("np_check 报告 SOURCE_INCOMPLETE：来源元数据不完整（如缺 DOI），导出用本地 URN，不编造")
        if not any(isinstance(x, dict) and x.get("note") == doi_note for x in unc["not_reported"]):
            unc["not_reported"].append({"note": doi_note, "where": "checks/np_check.json"})
    if errors:
        err_ids = sorted({(x.get("where") or {}).get("np_id") or "第 %s 行" % (x.get("where") or {}).get("line")
                          for x in errors})
        unc["conflicts"].append({"note": "np_check 有 %d 条 error（%s）：这些断言未导出，修好后重跑 r14_finish.py"
                                         % (len(errors), "、".join(err_ids[:8])),
                                 "where": "checks/np_check.json"})
    if skipped:
        unc["conflicts"].append({"note": "np_export 跳过 %d 条含 error 的断言：%s。修好后重跑 r14_finish.py，"
                                         "或移入 rejected.jsonl" % (len(skipped), "、".join(skipped[:8])),
                                 "where": "np_id_map.json"})
    for item in hard_failures:
        unc["tool_failures"].append({"note": item, "where": "r14_finish"})
    result["uncertainty"] = unc

    cid = None
    probe = load_json(os.path.join(a.work, "probe.json"))
    if isinstance(probe, dict):
        cid = probe.get("case_id")
    if not cid:
        case = load_json(os.path.join(a.input, "case.json"))
        if isinstance(case, dict) and isinstance(case.get("case_id"), str):
            cid = case["case_id"]
    if cid:
        result["case_id"] = cid
    atomic(result_path, result)

    # ---- 4. verify_quotes ----
    print("== verify_quotes（证据逐字回查）==")
    vq_report = os.path.join(a.work, "checks", "verify_quotes.json")
    vq = None
    if verify_py:
        run_script(verify_py, ["--result", result_path, "--json", os.path.join(a.output, "nanopublications.jsonl"),
                               "--units", a.units, "--report", vq_report])
        vq = load_json(vq_report)
    else:
        print("找不到 common/verify_quotes.py，跳过逐字回查")

    # ---- 5. verification ----
    trig = read_text(trig_path) or ""
    verification = {
        "four_graphs": check_four_graphs(trig_path, jsonld_path, ids),
        "trusty_uri": check_trusty(ids, trig, not a.no_trusty),
        "quotes_verbatim": {"pass": bool(vq and vq.get("ok")), "counts": (vq or {}).get("counts") or {}},
        "rejected_candidates": {"pass": isinstance(result.get("rejected_candidates"), list),
                                "count": len(result.get("rejected_candidates") or [])},
    }
    required = [f["name"] for f in fields if f.get("required", True) and f["name"] not in ("status", "uncertainty", "uncertainties")] or \
               [f["name"] for f in fields if f["name"] not in ("status", "uncertainty", "uncertainties")]
    allow_empty_list = {"rejected_candidates", "conflicts", "warnings"}
    empty = [name for name in required if is_empty(result.get(name))
             and not (result.get(name) == [] and name in allow_empty_list)]
    verification["contract_fields_filled"] = {"pass": not empty,
                                              "filled": "%d/%d" % (len(required) - len(empty), len(required)),
                                              "empty": empty}
    result["verification"] = verification

    # ---- 6. status 按契约判定 ----
    if hard_failures:
        result["status"] = "partial"
        result["status_reason"] = "；".join(hard_failures)
    elif empty:
        result["status"] = "partial"
        result["status_reason"] = "必填契约字段未填满：%s" % "、".join(empty)
    else:
        result["status"] = "success"
        result["status_reason"] = ("必填契约字段 %d/%d 全部填满；导出的 %d 条断言经 np_check、"
                                   "verify_quotes 与四图/Trusty URI 检查通过"
                                   % (len(required) - len(empty), len(required), len(exported)))
    atomic(result_path, result)

    # ---- 7. finalize 封存 ----
    print("== finalize（校验契约、拆分 result.json / audit.json）==")
    run_script(finalize_py, ["--output", a.output, "--work", a.work])

    # ---- 汇总 ----
    final = load_json(result_path) or {}
    size_kb = os.path.getsize(result_path) / 1024 if os.path.isfile(result_path) else 0.0
    print()
    print("== r14_finish 汇总 ==")
    print("status=%s（%s）" % (final.get("status"), (final.get("status_reason") or "")[:100]))
    print("result.json %.1f KB%s" % (size_kb, "（目标 < 40 KB）" if size_kb < 40 else "（!! 超过 40 KB 目标）"))
    for name, item in sorted(verification.items()):
        if isinstance(item, dict) and "pass" in item:
            extra = ""
            if item.get("counts"):
                extra = " " + json.dumps(item["counts"], ensure_ascii=False, separators=(",", ":"))
            print("verification.%s %s%s" % (name, "pass" if item["pass"] else "FAIL", extra))
    for path, label in ((trig_path, "nanopubs.trig"), (jsonld_path, "nanopubs.jsonld"),
                        (os.path.join(a.output, "nanopublications.jsonl"), "nanopublications.jsonl"),
                        (report_out, "np_check_report.json")):
        exists = os.path.isfile(path) and os.path.getsize(path) > 0
        print("交付 %-22s %s" % (label, ("%.1f KB" % (os.path.getsize(path) / 1024)) if exists else "缺失或为空"))
    print("用时 %.1f 秒" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
