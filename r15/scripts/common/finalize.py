#!/usr/bin/env python3
"""最后一步：校验并封存 /app/output/result.json。

用法：
  python3 finalize.py [--output /app/output] [--work /app/work] [--no-previews] [--no-verify]

做的事：
1. result.json 不是合法 JSON → 备份为 .broken，用骨架重建，status 记 partial。
2. 补 case_id；逐个检查 output_contract 字段：缺失的补 null 并记入 uncertainty；必填字段为 null 且
   status=success → 降为 partial（原因写进 status_reason）。
3. 若还没核对过引文且存在 units.jsonl，调用同目录的 verify_quotes.py。
4. 把 $WORK/checks/*.json 里各检查脚本的结果汇总进 self_check（ok、计数、前 5 条问题）。
5. 扫描 /app/output 下的文件，登记进 artifacts（保留已有的说明），检查登记了但不存在的文件；
   可编辑的 Office/SVG/DOT 产物没有 PDF/PNG 预览时，尝试用 soffice / rsvg-convert / dot 渲染。
6. provenance：输入文件哈希、Skill 名称与版本、工具版本、开始与封存时间、用时。
7. 契约禁止额外字段时，把附加字段移到 audit.json。
stdout：最终状态、缺失字段、检查汇总、产物数量。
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
    a = ap.parse_args()
    os.makedirs(a.output, exist_ok=True)
    rp = os.path.join(a.output, "result.json")
    probe = load_json(os.path.join(a.work, "probe.json")) or {}
    contract = probe.get("contract") or {"fields": [], "allows_extra": True}
    warnings = []

    r = load_json(rp) if os.path.isfile(rp) else None
    if not isinstance(r, dict):
        if os.path.isfile(rp):
            os.replace(rp, rp + ".broken")
            warnings.append("result.json 不是合法 JSON 对象，已备份为 result.json.broken 并重建")
        r = {"status": "partial", "status_reason": "result.json 丢失或损坏，由 finalize 重建"}
        r.setdefault("uncertainty", {}).setdefault("tool_failures", []).append(
            {"note": "结果文件丢失或损坏，已重建；之前写入的内容可能不完整"})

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
    contract_names = {f["name"] for f in contract.get("fields", [])}
    for k in ("evidence", "change_log"):
        if k not in contract_names and r.get(k) in ([], {}, None, ""):
            r.pop(k, None)

    # extras → audit.json if contract forbids
    if not contract.get("allows_extra", True):
        names = {f["name"] for f in contract.get("fields", [])} | {"case_id"}
        audit = {k: v for k, v in r.items() if k not in names}
        r = {k: v for k, v in r.items() if k in names}
        atomic(os.path.join(a.output, "audit.json"), audit)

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
    for w in warnings[:8]:
        print("注意：" + w)


if __name__ == "__main__":
    main()
