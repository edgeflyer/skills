#!/usr/bin/env python3
"""最后一步：校验并封存 /app/output/result.json。

用法：
  python3 finalize.py [--output /app/output] [--work /app/work] [--no-previews] [--no-verify]
                      [--keep 字段1,字段2]

做的事：
1. result.json 不是合法 JSON → 备份为 .broken，用骨架重建，status 记 partial。
   上一次封存已写过 audit.json 时，先把它合并回来（可重复运行，不丢改动记录和产物说明）。
2. 补 case_id；逐个检查 output_contract 字段：缺失的补 null 并记入 uncertainty；必填字段为 null 且
   status=success → 降为 partial（原因写进 status_reason）。材料本身的缺口（uncertainty 非空）不降级。
3. 若还没核对过引文且存在 units.jsonl，调用同目录的 verify_quotes.py。
4. 把 $WORK/checks/*.json 里各检查脚本的结果汇总进 self_check（ok、计数、前 5 条问题），
   并提炼成紧凑的 verification（每项通过与否和错误/警告数）。
5. 扫描 /app/output 下的文件，登记进 artifacts（保留已有的说明），检查登记了但不存在的文件；
   可编辑的 Office/SVG/DOT 产物没有 PDF/PNG 预览时，尝试用 soffice / rsvg-convert / dot 渲染。
6. provenance：输入文件哈希、Skill 名称与版本、工具版本、开始与封存时间、用时。
7. 拆分：result.json 只留 case_id、契约字段、status、status_reason、uncertainty（去掉空子项）、
   evidence（非空时）、verification、audit_file 和 --keep 点名的字段；provenance、self_check、
   change_log、artifacts、human_confirm 及其他附加字段写进同目录 audit.json。
   契约点名的字段一律留在 result.json。契约禁止额外字段时，result.json 只留契约字段和 case_id。
8. 字段序列化后超过 30 KB 时打印提示。
stdout：最终状态、缺失字段、检查汇总、产物数量、result.json 大小。
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

STD = ["status", "status_reason", "evidence", "uncertainty", "change_log", "human_confirm", "artifacts",
       "self_check", "provenance"]
STATUS = ("success", "partial", "unknown", "refused")
# 默认移到 audit.json 的审计字段（契约点名的除外）
AUDIT_FIELDS = ("provenance", "self_check", "change_log", "artifacts", "human_confirm")
# result.json 根级始终保留的字段（契约允许额外字段时）
ROOT_KEEP = ("case_id", "status", "status_reason", "uncertainty", "evidence", "verification", "verification_summary",
             "audit_file")
BIG_FIELD_BYTES = 30 * 1024
VERIFICATION_MAX_BYTES = 1024
EDITABLE_NEED_PREVIEW = (".docx", ".pptx", ".xlsx", ".odt", ".odp", ".ods", ".doc", ".ppt", ".xls", ".svg", ".dot",
                         ".gv", ".drawio")


def env_dir(name, default):
    return os.environ.get(name) or default


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def skill_meta():
    here = os.path.dirname(os.path.abspath(__file__))
    for root in (os.path.dirname(os.path.dirname(here)), os.path.dirname(here)):
        p = os.path.join(root, "SKILL.md")
        if os.path.isfile(p):
            head = open(p, encoding="utf-8").read(3000)
            name = re.search(r"^name:\s*(.+)$", head, re.M)
            ver = re.search(r"^(?:version|  version):\s*(.+)$", head, re.M)
            return {"skill_name": name.group(1).strip() if name else None,
                    "skill_version": ver.group(1).strip().strip('"') if ver else None, "skill_dir": root}
    return {"skill_name": None, "skill_version": None, "skill_dir": None}


def is_empty(v):
    return v is None or v == "" or v == [] or v == {}


def merge_audit_back(r, audit):
    """把上一次封存写进 audit.json 的字段合并回 result（result 里后写的内容优先，列表按顺序去重拼接）。"""
    if not isinstance(audit, dict):
        return r
    for k, v in audit.items():
        if k == "case_id":
            continue
        if k not in r or r[k] is None:
            r[k] = v
        elif isinstance(v, list) and isinstance(r[k], list):
            seen, merged = set(), []
            for x in v + r[k]:
                key = json.dumps(x, ensure_ascii=False, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    merged.append(x)
            r[k] = merged
        elif isinstance(v, dict) and isinstance(r[k], dict):
            d = dict(v)
            d.update(r[k])
            r[k] = d
    return r


def compact_uncertainty(unc):
    """去掉 uncertainty 里的空子项（空数组、空对象、null、空串）。"""
    if not isinstance(unc, dict):
        return unc
    return {k: v for k, v in unc.items() if not is_empty(v)}


def build_verification(r, sc, contract, req_null):
    """从契约覆盖和 checks/*.json 提炼紧凑的 verification：每项一个通过标志和关键计数。"""
    v = {}
    fields = contract.get("fields", [])
    if fields:
        filled = [f["name"] for f in fields if not is_empty(r.get(f["name"]))]
        v["required_fields_filled"] = not req_null
        v["contract_coverage"] = "%d/%d" % (len(filled), len(fields))
    for name, s in sc.items():
        item = {"pass": bool(s.get("ok"))}
        if s.get("errors"):
            item["errors"] = s["errors"]
        if s.get("warnings"):
            item["warnings"] = s["warnings"]
        v[name] = item
    if len(json.dumps(v, ensure_ascii=False)) > VERIFICATION_MAX_BYTES:
        v = {k: (x["pass"] if isinstance(x, dict) and "pass" in x else x) for k, x in v.items()}
    return v


def render_preview(path, outdir):
    ext = os.path.splitext(path)[1].lower()
    base = os.path.splitext(os.path.basename(path))[0]
    try:
        if ext in (".dot", ".gv") and shutil.which("dot"):
            out = os.path.join(outdir, base + ".png")
            subprocess.run(["dot", "-Tpng", path, "-o", out], timeout=60, capture_output=True)
            return out if os.path.exists(out) else None
        if ext == ".svg" and shutil.which("rsvg-convert"):
            out = os.path.join(outdir, base + ".png")
            subprocess.run(["rsvg-convert", "-o", out, path], timeout=60, capture_output=True)
            if os.path.exists(out):
                return out
        office = shutil.which("soffice") or shutil.which("libreoffice")
        if office and ext != ".dot":
            target = "png" if ext == ".svg" else "pdf"
            subprocess.run([office, "--headless", "--convert-to", target, "--outdir", outdir, path],
                           timeout=120, capture_output=True)
            out = os.path.join(outdir, base + "." + target)
            return out if os.path.exists(out) else None
    except Exception:
        return None
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--no-previews", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--keep", default="", help="逗号分隔：额外留在 result.json 根级的字段（例如 parse_status）")
    a = ap.parse_args()
    os.makedirs(a.output, exist_ok=True)
    rp = os.path.join(a.output, "result.json")
    ap_path = os.path.join(a.output, "audit.json")
    probe = load_json(os.path.join(a.work, "probe.json")) or {}
    contract = probe.get("contract") or {"fields": [], "allows_extra": True}
    keep_extra = {x.strip() for x in a.keep.split(",") if x.strip()}
    warnings = []

    r = load_json(rp) if os.path.isfile(rp) else None
    if not isinstance(r, dict):
        if os.path.isfile(rp):
            os.replace(rp, rp + ".broken")
            warnings.append("result.json 不是合法 JSON 对象，已备份为 result.json.broken 并重建")
        r = {"status": "partial", "status_reason": "result.json 丢失或损坏，由 finalize 重建"}
        r.setdefault("uncertainty", {}).setdefault("tool_failures", []).append(
            {"note": "结果文件丢失或损坏，已重建；之前写入的内容可能不完整"})
    # 再次封存：把上次移到 audit.json 的审计字段合并回来，避免丢改动记录、产物说明和人工确认项
    if os.path.isfile(ap_path):
        r = merge_audit_back(r, load_json(ap_path))
    r.pop("audit_file", None)

    # case_id
    cid = probe.get("case_id")
    if cid and r.get("case_id") not in (cid,):
        if r.get("case_id"):
            warnings.append("case_id %r 与 case.json 的 %r 不一致，已改为后者" % (r.get("case_id"), cid))
        r["case_id"] = cid
    if not r.get("case_id"):
        r["case_id"] = cid
        warnings.append("没有找到 case_id")

    # status
    if r.get("status") not in STATUS:
        warnings.append("status %r 不合法，改为 partial" % r.get("status"))
        r["status"] = "partial"
    r.setdefault("status_reason", "")
    unc = r.get("uncertainty")
    if not isinstance(unc, dict):
        unc = {"items": unc} if unc else {}
    r["uncertainty"] = unc

    # contract fields
    missing, empty = [], []
    for f in contract.get("fields", []):
        n = f["name"]
        if n not in r:
            r[n] = None
            missing.append(n)
        elif r[n] is None or r[n] == "" or r[n] == [] or r[n] == {}:
            empty.append(n)
    if missing:
        unc.setdefault("budget_incomplete", []).append({"note": "以下契约字段未产出，已补空值：%s" % ", ".join(missing)})
    req_null = [f["name"] for f in contract.get("fields", []) if f.get("required", True) and r.get(f["name"]) is None]
    if r["status"] == "success" and req_null:
        r["status"] = "partial"
        r["status_reason"] = (r["status_reason"] + "；" if r["status_reason"] else "") + \
            "必填字段为空：%s" % ", ".join(req_null)

    # verify quotes
    here = os.path.dirname(os.path.abspath(__file__))
    vq = os.path.join(here, "verify_quotes.py")
    units = glob.glob(os.path.join(a.work, "**", "*units*.jsonl"), recursive=True)
    if not a.no_verify and units and os.path.isfile(vq):
        atomic(rp, r)
        extra = [p for p in glob.glob(os.path.join(a.output, "**", "*.json*"), recursive=True)
                 if os.path.basename(p) not in ("result.json", "audit.json") and p.endswith((".json", ".jsonl"))
                 and os.path.getsize(p) < 20_000_000]
        try:
            cmd = [sys.executable, vq, "--result", rp, "--units"] + units
            if extra:
                cmd += ["--json"] + extra
            subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        except Exception as e:
            warnings.append("引文核对没能运行：%s" % e)

    # self_check
    sc = r.get("self_check") if isinstance(r.get("self_check"), dict) else {}
    for p in sorted(glob.glob(os.path.join(a.work, "checks", "*.json"))):
        rep = load_json(p)
        if not isinstance(rep, dict) or "issues" not in rep:
            continue
        name = os.path.splitext(os.path.basename(p))[0]
        errs = [i for i in rep.get("issues", []) if i.get("severity") == "error"]
        sc[name] = {"ok": rep.get("ok", not errs), "counts": rep.get("counts", {}),
                    "errors": len(errs), "warnings": sum(1 for i in rep.get("issues", []) if i.get("severity") == "warn"),
                    "top_issues": [{"code": i.get("code"), "message": (i.get("message") or "")[:160]}
                                   for i in (errs + [i for i in rep.get("issues", []) if i.get("severity") != "error"])[:5]]}
    r["self_check"] = sc
    vrep = load_json(os.path.join(a.work, "checks", "verify_quotes.json"))
    if isinstance(vrep, dict):
        bad = [i for i in vrep.get("issues", []) if i.get("code") == "QUOTE_NOT_FOUND"]
        if bad:
            hc = r.get("human_confirm") if isinstance(r.get("human_confirm"), list) else []
            hc = [x for x in hc if not (isinstance(x, dict) and str(x.get("note", "")).startswith("引文未能在原文中逐字核对"))]
            hc.append({"note": "引文未能在原文中逐字核对（%d 条），请人工复核" % len(bad),
                       "where": [i.get("where", {}).get("path") for i in bad[:20]]})
            r["human_confirm"] = hc

    # artifacts + previews
    declared = {}
    if isinstance(r.get("artifacts"), list):
        for x in r["artifacts"]:
            if isinstance(x, dict) and x.get("path"):
                declared[x["path"]] = x
            elif isinstance(x, str):
                declared[x] = {"path": x}
    files = []
    for d, dirs, fs in os.walk(a.output):
        for fn in fs:
            if fn.endswith((".tmp", ".broken")) or fn in ("result.json", "audit.json"):
                continue
            files.append(os.path.relpath(os.path.join(d, fn), a.output))
    if not a.no_previews:
        stems = {os.path.splitext(f)[0] for f in files if f.lower().endswith((".pdf", ".png"))}
        for f in list(files):
            if f.lower().endswith(EDITABLE_NEED_PREVIEW) and os.path.splitext(f)[0] not in stems:
                out = render_preview(os.path.join(a.output, f), os.path.dirname(os.path.join(a.output, f)))
                if out:
                    rel = os.path.relpath(out, a.output)
                    files.append(rel)
                    declared.setdefault(rel, {"path": rel, "desc": "%s 的渲染预览（finalize 自动生成）" % f})
                else:
                    warnings.append("%s 没有 PDF/PNG 预览，且无法自动渲染" % f)
    # 登记的是目录时，目录下的文件继承目录的说明
    dir_desc = {}
    for p_, x in declared.items():
        if os.path.isdir(os.path.join(a.output, p_)):
            dir_desc[p_.rstrip("/") + "/"] = x.get("desc", "")
    arts = []
    for f in sorted(set(files)):
        full = os.path.join(a.output, f)
        inherited = next((d for prefix, d in dir_desc.items() if f.startswith(prefix)), None)
        item = dict(declared.get(f, {"path": f, "desc": inherited} if inherited else {"path": f}))
        item["bytes"] = os.path.getsize(full)
        item["sha256"] = sha256(full)[:16]
        arts.append(item)
    for p, x in declared.items():
        if p not in files and not os.path.isdir(os.path.join(a.output, p)):
            x = dict(x)
            x["missing"] = True
            arts.append(x)
            warnings.append("登记的产物不存在：%s" % p)
    r["artifacts"] = arts

    # provenance
    now = time.time()
    prov = r.get("provenance") if isinstance(r.get("provenance"), dict) else {}
    prov.update(skill_meta())
    prov.update({"input_files": probe.get("input_hashes", {}), "tools": probe.get("tools", {}),
                 "started_at": probe.get("start_iso"),
                 "finalized_at": datetime.datetime.utcfromtimestamp(now).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "elapsed_seconds": round(now - probe["start_ts"], 1) if probe.get("start_ts") else None})
    r["provenance"] = prov
    if warnings:
        r.setdefault("change_log", [])
        if isinstance(r["change_log"], list):
            r["change_log"].append({"note": "finalize：" + "；".join(warnings[:8])})

    # 契约之外、内容为空的标准字段不保留（空数组会被误读为"没有做"）
    contract_fields = {f["name"]: f for f in contract.get("fields", [])}
    contract_names = set(contract_fields)
    for k in ("evidence", "change_log"):
        if k not in contract_names and r.get(k) in ([], {}, None, ""):
            r.pop(k, None)
    r["uncertainty"] = compact_uncertainty(r.get("uncertainty"))

    # verification：已有的（各题收尾脚本写的）优先，finalize 只补缺的项。
    # 契约点名了 verification，或本题自己用 verification 存别的内容（如列表）时，原字段不动，摘要写进 verification_summary。
    ver = build_verification(r, sc, contract, req_null)
    if "verification" in contract_names or ("verification" in r and not isinstance(r["verification"], dict)):
        old = r.get("verification_summary")
        if isinstance(old, dict):
            ver.update(old)
        r["verification_summary"] = ver
    else:
        if isinstance(r.get("verification"), dict):
            ver.update(r["verification"])
        r["verification"] = ver

    # 拆分 result.json / audit.json
    if not contract.get("allows_extra", True):
        keep = contract_names | {"case_id"}
    elif contract_names:
        keep = contract_names | set(ROOT_KEEP) | keep_extra
    else:
        # 没读到契约时不敢判断哪些是主结果，只移走标准审计字段
        keep = {k for k in r if k not in AUDIT_FIELDS} | keep_extra
    audit = {k: v for k, v in r.items() if k not in keep}
    if audit:
        audit = dict({"case_id": r.get("case_id")}, **audit)
        atomic(ap_path, audit)
        r = {k: v for k, v in r.items() if k in keep}
        if contract.get("allows_extra", True) or "audit_file" in contract_names:
            r["audit_file"] = "audit.json"
    elif os.path.isfile(ap_path):
        os.remove(ap_path)

    atomic(rp, r)

    # summary
    print("result.json 已封存：status=%s%s" % (r.get("status", "(见 audit.json)"),
                                          "（%s）" % r.get("status_reason", "")[:80] if r.get("status_reason") else ""))
    if missing:
        print("!! 缺失的契约字段（已补 null）：%s" % ", ".join(missing))
    if empty:
        print("提示：以下契约字段为空：%s" % ", ".join(empty))
    for name, s in sc.items():
        print("检查 %-16s %s  %s" % (name, "通过" if s["ok"] else "有错误 %d 条" % s["errors"],
                                    json.dumps(s["counts"], ensure_ascii=False)[:120]))
    print("产物 %d 个；用时 %s 秒" % (len(arts), prov.get("elapsed_seconds")))
    size_kb = os.path.getsize(rp) / 1024
    print("result.json %.1f KB%s" % (size_kb, "；审计字段（%s）在 audit.json" % ", ".join(k for k in audit if k != "case_id")
                                      if audit else ""))
    for k, v in r.items():
        n = len(json.dumps(v, ensure_ascii=False).encode("utf-8"))
        if n <= BIG_FIELD_BYTES:
            continue
        t = (contract_fields.get(k) or {}).get("type")
        if k in contract_names and t in ("array", "object"):
            print("提示：契约字段 %s 有 %.0f KB。契约要求它是 %s，已内联保留；"
                  "可精简每一项（去掉重复复制的大段原文或子结构，只留定位和短引文）" % (k, n / 1024, t))
        else:
            print("提示：字段 %s 有 %.0f KB，建议把全文放到交付文件里，"
                  "这里改写文件引用（result_tool.py deliver ... --field %s --ref-only）" % (k, n / 1024, k))
    for w in warnings[:8]:
        print("注意：" + w)


if __name__ == "__main__":
    main()
