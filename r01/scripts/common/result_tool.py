#!/usr/bin/env python3
"""分块读写 /app/output/result.json，避免一次输出一个巨大的 JSON。

所有写操作都是原子的（写临时文件再替换），超时被杀也不会留下半个文件。
FIELD 支持点号路径（如 self_check.quotes、paper_card.data）。

用法：
  result_tool.py show [--fields]                       看当前结果（--fields 只列字段和大小）
  result_tool.py set FIELD (--json 'JSON' | --file F | --text 'TEXT')   设置字段
  result_tool.py merge --file F.json                   把一个 JSON 对象的顶层键合并进结果
  result_tool.py append FIELD (--json 'JSON' | --file F)   向列表字段追加（F 可以是 JSON 数组或 JSONL）
  result_tool.py status success|partial|unknown|refused --reason "原因"
  result_tool.py note KIND "说明" [--where "位置"]     记一条不确定项/人工确认/修改记录
      KIND: material_missing | not_reported | conflict | tool_failure | budget_incomplete | human_confirm | change
  result_tool.py artifact PATH --desc "说明"          登记一个产物文件（路径相对 /app/output）
  result_tool.py evidence --json '{"source_id":..,"unit_id":..,"quote":..}'   追加一条顶层证据
  result_tool.py deliver SRC [SRC ...] [--to 子目录] [--field FIELD] [--desc "说明"]
      把工作文件复制到 /app/output（目录整体复制），登记为产物；给了 --field 且 SRC 是 JSON/JSONL 时，
      同时把内容写进 result.json 的该字段（只取第一个 SRC）。
"""
import argparse
import json
import os
import shutil
import sys

STATUS = ("success", "partial", "unknown", "refused")
UNC = {"material_missing": "material_missing", "not_reported": "not_reported", "conflict": "conflicts",
       "tool_failure": "tool_failures", "budget_incomplete": "budget_incomplete"}


def out_dir():
    return os.environ.get("CASE_OUTPUT_DIR") or "/app/output"


def load(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {"_value": obj}
    except Exception as e:
        print("result.json 不是合法 JSON（%s），已备份为 result.json.broken 并从空对象开始" % e, file=sys.stderr)
        os.replace(path, path + ".broken")
        return {}


def save(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_value(a):
    if a.json is not None:
        return json.loads(a.json)
    if a.text is not None:
        return a.text
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            raw = f.read()
        s = raw.strip()
        if a.file.endswith(".jsonl"):
            return [json.loads(l) for l in s.splitlines() if l.strip()]
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            lines = [l for l in s.splitlines() if l.strip()]
            try:
                return [json.loads(l) for l in lines]
            except json.JSONDecodeError:
                return raw
    raise SystemExit("需要 --json、--file 或 --text 之一")


def get_parent(obj, path, create=True):
    parts = path.split(".")
    cur = obj
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            if not create:
                return None, parts[-1]
            cur[p] = {}
        cur = cur[p]
    return cur, parts[-1]


def size_of(v):
    if isinstance(v, list):
        return "list[%d]" % len(v)
    if isinstance(v, dict):
        return "object{%d}" % len(v)
    if v is None:
        return "null"
    s = str(v)
    return "%s(%d字)" % (type(v).__name__, len(s))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "set", "merge", "append", "status", "note", "artifact", "evidence", "deliver"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("arg2", nargs="*")
    ap.add_argument("--to", default="", help="deliver：放到 /app/output 下的子目录")
    ap.add_argument("--field", default=None, help="deliver：同时写入 result.json 的字段")
    ap.add_argument("--json")
    ap.add_argument("--file")
    ap.add_argument("--text")
    ap.add_argument("--reason", default="")
    ap.add_argument("--desc", default="")
    ap.add_argument("--where", default=None)
    ap.add_argument("--fields", action="store_true")
    ap.add_argument("--result", default=None, help="默认 $CASE_OUTPUT_DIR/result.json")
    a = ap.parse_args()
    path = a.result or os.path.join(out_dir(), "result.json")
    r = load(path)

    if a.cmd == "show":
        if a.fields:
            for k, v in r.items():
                print("%-28s %s" % (k, size_of(v)))
        else:
            s = json.dumps(r, ensure_ascii=False, indent=1)
            print(s if len(s) < 6000 else s[:6000] + "\n……（已截断，共 %d 字符；用 --fields 看结构）" % len(s))
        return

    if a.cmd == "set":
        if not a.arg:
            raise SystemExit("需要 FIELD")
        parent, key = get_parent(r, a.arg)
        parent[key] = read_value(a)
        save(path, r)
        print("已设置 %s = %s" % (a.arg, size_of(parent[key])))
    elif a.cmd == "merge":
        v = read_value(a)
        if not isinstance(v, dict):
            raise SystemExit("merge 需要一个 JSON 对象")
        r.update(v)
        save(path, r)
        print("已合并字段：%s" % ", ".join(v.keys()))
    elif a.cmd == "append":
        if not a.arg:
            raise SystemExit("需要 FIELD")
        parent, key = get_parent(r, a.arg)
        cur = parent.get(key)
        if cur is None:
            cur = []
        if not isinstance(cur, list):
            raise SystemExit("%s 不是列表（当前是 %s）" % (a.arg, size_of(cur)))
        v = read_value(a)
        cur.extend(v if isinstance(v, list) else [v])
        parent[key] = cur
        save(path, r)
        print("%s 现在有 %d 项" % (a.arg, len(cur)))
    elif a.cmd == "status":
        if a.arg not in STATUS:
            raise SystemExit("status 只能是 " + " / ".join(STATUS))
        r["status"] = a.arg
        r["status_reason"] = a.reason or r.get("status_reason", "")
        save(path, r)
        print("status = %s（%s）" % (a.arg, r["status_reason"]))
    elif a.cmd == "note":
        kind, text = a.arg, " ".join(a.arg2) if a.arg2 else None
        if not kind or not text:
            raise SystemExit("用法：note KIND \"说明\"")
        item = {"note": text}
        if a.where:
            item["where"] = a.where
        if kind in UNC:
            u = r.get("uncertainty")
            if not isinstance(u, dict):
                u = {"items": u} if u else {}
            u.setdefault(UNC[kind], []).append(item)
            r["uncertainty"] = u
        elif kind == "human_confirm":
            r.setdefault("human_confirm", []).append(item)
        elif kind == "change":
            r.setdefault("change_log", []).append(item)
        else:
            raise SystemExit("KIND 只能是 " + " / ".join(list(UNC) + ["human_confirm", "change"]))
        save(path, r)
        print("已记录 %s：%s" % (kind, text[:80]))
    elif a.cmd == "artifact":
        if not a.arg:
            raise SystemExit("需要 PATH")
        rel = os.path.relpath(a.arg, out_dir()) if os.path.isabs(a.arg) else a.arg
        arts = r.get("artifacts") if isinstance(r.get("artifacts"), list) else []
        arts = [x for x in arts if not (isinstance(x, dict) and x.get("path") == rel)]
        arts.append({"path": rel, "desc": a.desc})
        r["artifacts"] = arts
        save(path, r)
        exists = os.path.exists(os.path.join(out_dir(), rel))
        print("已登记产物 %s%s" % (rel, "" if exists else "（注意：文件还不存在）"))
    elif a.cmd == "deliver":
        srcs = [x for x in [a.arg] + list(a.arg2 or []) if x]
        if not srcs:
            raise SystemExit("用法：deliver SRC [SRC ...] [--to 子目录] [--field FIELD]")
        dest_dir = os.path.join(out_dir(), a.to) if a.to else out_dir()
        os.makedirs(dest_dir, exist_ok=True)
        arts = r.get("artifacts") if isinstance(r.get("artifacts"), list) else []
        done = []
        for src in srcs:
            if not os.path.exists(src):
                print("跳过（不存在）：%s" % src)
                continue
            dest = os.path.join(dest_dir, os.path.basename(src.rstrip("/")))
            if os.path.abspath(src) != os.path.abspath(dest):
                if os.path.isdir(src):
                    shutil.copytree(src, dest, dirs_exist_ok=True)
                else:
                    shutil.copyfile(src, dest)
            rel = os.path.relpath(dest, out_dir())
            arts = [x for x in arts if not (isinstance(x, dict) and x.get("path") == rel)]
            arts.append({"path": rel, "desc": a.desc})
            done.append(rel)
        r["artifacts"] = arts
        if a.field and done:
            first = srcs[0]
            a.file, a.json, a.text = first, None, None
            parent, key = get_parent(r, a.field)
            parent[key] = read_value(a)
        save(path, r)
        print("已交付：%s%s" % (", ".join(done), "；并写入字段 %s" % a.field if a.field and done else ""))
    elif a.cmd == "evidence":
        v = read_value(a)
        r.setdefault("evidence", [])
        r["evidence"].extend(v if isinstance(v, list) else [v])
        save(path, r)
        print("evidence 现在有 %d 条" % len(r["evidence"]))


if __name__ == "__main__":
    main()
