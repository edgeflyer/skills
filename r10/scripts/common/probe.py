#!/usr/bin/env python3
"""第 0 步：盘点案例输入、找出 output_contract、探测工具，并写出 result.json 骨架。

用法：
  python3 probe.py [--input /input] [--work /app/work] [--output /app/output] [--no-skeleton]

产出：
  $WORK/probe.json        案例盘点结果（文件清单、契约字段、工具、开始时间）
  $OUTPUT/result.json     骨架（仅当不存在或不是合法 JSON 时写入；契约字段全部占位，status=partial）
stdout：不超过 40 行的摘要，直接告诉智能体下一步该看什么。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

TEXT_EXT = {".md", ".txt", ".tex", ".bib", ".ris", ".enw", ".json", ".jsonl", ".yaml", ".yml", ".csv", ".tsv",
            ".xml", ".html", ".htm", ".py", ".cfg", ".ini", ".toml", ".log", ".sty", ".cls", ".bst", ".r", ".m", ".sh"}
STD_FIELDS = ["status", "status_reason", "evidence", "uncertainty", "change_log", "human_confirm",
              "artifacts", "self_check", "provenance"]
UNCERTAINTY_KEYS = ["material_missing", "not_reported", "conflicts", "tool_failures", "budget_incomplete"]


def env_dir(name, default):
    return os.environ.get(name) or default


def read_text(path, limit=None):
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            with open(path, encoding=enc) as f:
                return f.read(limit) if limit else f.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return None
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(limit) if limit else f.read()


def atomic_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def pdf_pages(path):
    try:
        import fitz  # type: ignore
        with fitz.open(path) as d:
            return d.page_count, bool(d.needs_pass)
    except Exception:
        pass
    if shutil.which("pdfinfo"):
        try:
            out = subprocess.run(["pdfinfo", path], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r"^Pages:\s+(\d+)", out, re.M)
            enc = re.search(r"^Encrypted:\s+yes", out, re.M) is not None
            if m:
                return int(m.group(1)), enc
        except Exception:
            pass
    try:
        from pypdf import PdfReader  # type: ignore
        r = PdfReader(path)
        return len(r.pages), bool(r.is_encrypted)
    except Exception:
        return None, None


def describe(path, root):
    rel = os.path.relpath(path, root)
    ext = os.path.splitext(path)[1].lower()
    try:
        size = os.path.getsize(path)
    except OSError:
        size = None
    info = {"path": rel, "abs": path, "ext": ext, "bytes": size}
    if ext == ".pdf":
        n, enc = pdf_pages(path)
        info.update({"kind": "pdf", "pages": n, "encrypted": enc})
    elif ext in (".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls", ".odt"):
        info["kind"] = "office"
    elif ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".svg", ".eps"):
        info["kind"] = "image"
    elif ext in TEXT_EXT or (size is not None and size < 2_000_000 and is_text(path)):
        txt = read_text(path, 2_000_000) or ""
        info.update({"kind": "text", "lines": txt.count("\n") + (1 if txt and not txt.endswith("\n") else 0),
                     "chars": len(txt)})
        if ext == ".json":
            try:
                obj = json.loads(txt)
                if isinstance(obj, dict):
                    info["json_keys"] = list(obj.keys())[:15]
                elif isinstance(obj, list):
                    info["json_list_len"] = len(obj)
            except Exception:
                info["json_error"] = True
    else:
        info["kind"] = "binary"
    return info


def is_text(path):
    try:
        with open(path, "rb") as f:
            chunk = f.read(4096)
    except OSError:
        return False
    if b"\x00" in chunk:
        return False
    try:
        chunk.decode("utf-8")
        return True
    except UnicodeDecodeError:
        try:
            chunk.decode("gb18030")
            return True
        except UnicodeDecodeError:
            return False


def walk_files(root, limit=2000):
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x not in ("__pycache__", "node_modules"))
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            out.append(os.path.join(d, fn))
            if len(out) >= limit:
                return out
    return out


def find_first(names, dirs):
    for d in dirs:
        for n in names:
            p = os.path.join(d, n)
            if d and os.path.isfile(p):
                return p
    return None


# ---------- output_contract ----------

def find_key(obj, pred, path=""):
    """深度优先找第一个键名满足 pred 的值。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if pred(k):
                return v, (path + "." + k).lstrip(".")
        for k, v in obj.items():
            r = find_key(v, pred, path + "." + str(k))
            if r[1]:
                return r
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            r = find_key(v, pred, "%s[%d]" % (path, i))
            if r[1]:
                return r
    return None, None


def guess_type(desc):
    s = json.dumps(desc, ensure_ascii=False).lower() if not isinstance(desc, str) else desc.lower()
    if re.search(r"\b(array|list)\b|列表|数组|清单|\[\]", s):
        return "array"
    if re.search(r"\b(object|dict|map(ping)?)\b|对象|字典|映射", s):
        return "object"
    if re.search(r"\b(integer|number|float|int)\b|数值|整数", s):
        return "number"
    if re.search(r"\bboolean\b|布尔", s):
        return "boolean"
    if re.search(r"\bstring\b|字符串|文本", s):
        return "string"
    return None


def interpret_contract(raw):
    """把各种写法的 output_contract 统一成 [{name, type, required, description}]。"""
    fields, allows_extra, schema = [], True, None
    if isinstance(raw, str):
        try:
            return interpret_contract(json.loads(raw))
        except Exception:
            names = re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)`", raw) or re.findall(r"^\s*[-*]\s*([A-Za-z_][A-Za-z0-9_]*)\s*[:：]", raw, re.M)
            for n in dict.fromkeys(names):
                fields.append({"name": n, "type": None, "required": True, "description": ""})
            return fields, allows_extra, schema
    if isinstance(raw, list):
        for x in raw:
            if isinstance(x, str):
                fields.append({"name": x, "type": None, "required": True, "description": ""})
            elif isinstance(x, dict):
                n = x.get("name") or x.get("field") or x.get("key") or x.get("id")
                if n:
                    fields.append({"name": str(n), "type": x.get("type") or guess_type(x),
                                   "required": x.get("required", True) is not False,
                                   "description": x.get("description") or x.get("desc") or ""})
        return fields, allows_extra, schema
    if isinstance(raw, dict):
        if "properties" in raw and isinstance(raw["properties"], dict):
            schema = raw
            req = set(raw.get("required") or [])
            allows_extra = raw.get("additionalProperties", True) is not False
            for n, spec in raw["properties"].items():
                t = spec.get("type") if isinstance(spec, dict) else None
                if isinstance(t, list):
                    t = next((x for x in t if x != "null"), None)
                fields.append({"name": n, "type": t or guess_type(spec), "required": (n in req) if req else True,
                               "description": (spec.get("description") if isinstance(spec, dict) else "") or ""})
            return fields, allows_extra, schema
        for key in ("fields", "required_fields", "required", "outputs", "keys"):
            if key in raw and isinstance(raw[key], (list, dict)):
                f2, a2, s2 = interpret_contract(raw[key])
                if f2:
                    return f2, a2, s2
        for n, spec in raw.items():
            fields.append({"name": str(n), "type": (spec.get("type") if isinstance(spec, dict) else None) or guess_type(spec),
                           "required": True, "description": spec if isinstance(spec, str) else
                           (spec.get("description", "") if isinstance(spec, dict) else "")})
    return fields, allows_extra, schema


def contract_from(case, task_md):
    is_contract = lambda k: isinstance(k, str) and re.sub(r"[^a-z]", "", k.lower()) in (
        "outputcontract", "outputschema", "resultcontract", "resultschema", "requiredoutputs", "outputfields")
    raw, where = (find_key(case, is_contract) if case is not None else (None, None))
    if raw is None and task_md:
        m = re.search(r"output[_ ]contract[^\n]*\n+```(?:json)?\n(.*?)```", task_md, re.S | re.I)
        if m:
            raw, where = m.group(1), "task.md"
        else:
            m = re.search(r"output[_ ]contract\s*[:：]?\s*\n((?:\s*[-*].*\n)+)", task_md, re.I)
            if m:
                raw, where = m.group(1), "task.md"
    if raw is None:
        return {"found": False, "where": None, "fields": [], "allows_extra": True, "raw": None}
    fields, allows_extra, schema = interpret_contract(raw)
    return {"found": True, "where": where, "fields": fields, "allows_extra": allows_extra,
            "raw": raw if len(json.dumps(raw, ensure_ascii=False)) < 20000 else "(too long, see case.json)"}


def case_id_from(case, task_md, input_dir):
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "id", "case"):
            v = case.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v)
            if isinstance(v, dict) and v.get("id"):
                return str(v["id"])
        v, _ = find_key(case, lambda k: k in ("case_id", "caseId"))
        if isinstance(v, (str, int)):
            return str(v)
    if task_md:
        m = re.search(r"case[_ ]id\s*[:：=]\s*`?([A-Za-z0-9_.:-]+)", task_md, re.I)
        if m:
            return m.group(1)
    return None


def placeholder(t):
    return {"array": [], "object": {}, "string": None, "number": None, "boolean": None}.get(t, None)


# ---------- tools ----------

def tool_versions():
    mods = {}
    for m in ("fitz", "pdfplumber", "pypdf", "yaml", "rdflib", "networkx", "matplotlib", "lxml", "docx", "openpyxl",
              "pptx", "bibtexparser", "numpy", "pandas", "PIL"):
        try:
            mod = __import__(m)
            mods[m] = str(getattr(mod, "__version__", getattr(mod, "VersionBind", "ok")))
        except Exception:
            mods[m] = None
    bins = {}
    for b in ("pdftotext", "pdftoppm", "pdfinfo", "tesseract", "xelatex", "pdflatex", "lualatex", "latexmk", "bibtex",
              "biber", "kpsewhich", "fc-list", "soffice", "libreoffice", "pandoc", "dot", "rsvg-convert", "convert"):
        bins[b] = shutil.which(b)
    return {"python": sys.version.split()[0], "modules": mods, "binaries": bins}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--no-skeleton", action="store_true", help="不写 result.json 骨架")
    a = ap.parse_args()

    t0 = time.time()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.output, exist_ok=True)
    prev = None
    pj = os.path.join(a.work, "probe.json")
    if os.path.isfile(pj):
        try:
            prev = json.load(open(pj, encoding="utf-8"))
        except Exception:
            prev = None

    if not os.path.isdir(a.input):
        print("输入目录不存在：%s（用 --input 指定，或设 CASE_INPUT_DIR）" % a.input, file=sys.stderr)
        sys.exit(1)
    files = [describe(p, a.input) for p in walk_files(a.input)]
    search_dirs = [a.input, os.path.join(a.input, "environment"), "/app", "/app/environment", os.getcwd(),
                   os.path.join(os.getcwd(), "environment")]
    case_path = find_first(["case.json"], search_dirs)
    task_path = find_first(["task.md", "TASK.md", "instructions.md"], search_dirs)
    res_path = find_first(["resources.yaml", "resources.yml"], search_dirs)
    case, case_err = None, None
    if case_path:
        try:
            case = json.loads(read_text(case_path))
        except Exception as e:
            case_err = str(e)
    task_md = read_text(task_path) if task_path else None
    contract = contract_from(case, task_md)
    cid = case_id_from(case, task_md, a.input)

    start_ts = (prev or {}).get("start_ts") or t0
    probe = {
        "start_ts": start_ts,
        "start_iso": datetime.datetime.utcfromtimestamp(start_ts).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_dir": a.input, "work_dir": a.work, "output_dir": a.output,
        "case_json": case_path, "case_json_error": case_err, "task_md": task_path, "resources_yaml": res_path,
        "resources_yaml_head": (read_text(res_path) or "")[:3000] if res_path else None,
        "case_id": cid, "contract": contract, "files": files,
        "input_hashes": {f["path"]: sha256(f["abs"]) for f in files if (f.get("bytes") or 0) < 200_000_000},
        "tools": tool_versions(),
    }
    atomic_json(pj, probe)

    # ---- skeleton ----
    rp = os.path.join(a.output, "result.json")
    wrote = False
    existing_ok = False
    if os.path.isfile(rp):
        try:
            json.load(open(rp, encoding="utf-8"))
            existing_ok = True
        except Exception:
            os.replace(rp, rp + ".broken")
    if not a.no_skeleton and not existing_ok:
        sk = {"case_id": cid}
        for f in contract["fields"]:
            if f["name"] != "case_id":
                sk[f["name"]] = placeholder(f["type"])
        extras = {
            "status": "partial", "status_reason": "骨架：任务刚开始，尚未产出结果",
            "evidence": [], "uncertainty": {k: [] for k in UNCERTAINTY_KEYS}, "change_log": [],
            "human_confirm": [], "artifacts": [], "self_check": {}, "provenance": {},
        }
        for k, v in extras.items():
            if k not in sk and (contract["allows_extra"] or k == "status"):
                sk[k] = v
        atomic_json(rp, sk)
        wrote = True

    # ---- summary ----
    print("case_id: %s" % (cid or "（未找到，finalize 前需确认）"))
    print("case.json: %s | task.md: %s | resources.yaml: %s" % (case_path or "无", task_path or "无", res_path or "无"))
    if case_err:
        print("!! case.json 解析失败：%s" % case_err)
    print("输入文件 %d 个：" % len(files))
    for f in files[:15]:
        extra = ""
        if f.get("kind") == "pdf":
            extra = " %s 页%s" % (f.get("pages"), "，加密" if f.get("encrypted") else "")
        elif f.get("kind") == "text":
            extra = " %s 行" % f.get("lines")
        print("  - %s [%s%s]" % (f["path"], f.get("kind"), extra))
    if len(files) > 15:
        print("  …… 其余 %d 个见 probe.json" % (len(files) - 15))
    if contract["found"]:
        names = [f["name"] + ("" if f["required"] else "?") for f in contract["fields"]]
        print("output_contract（来自 %s）字段 %d 个：%s" % (contract["where"], len(names), ", ".join(names)))
        if not contract["allows_extra"]:
            print("!! 契约禁止额外字段：附加信息由 finalize 写到 audit.json")
    else:
        print("!! 没找到 output_contract：读 task.md 的输出要求，用 result_tool.py 把字段写进 result.json")
    tv = probe["tools"]
    have = [k for k, v in tv["modules"].items() if v] + [k for k, v in tv["binaries"].items() if v]
    print("可用工具：%s" % ", ".join(have) if have else "可用工具：仅 Python 标准库")
    print("result.json：%s" % ("已写骨架 " + rp if wrote else "已存在，未覆盖"))
    print("下一步：读 task.md 全文；之后每完成一部分就用 result_tool.py 写回结果。")


if __name__ == "__main__":
    main()
