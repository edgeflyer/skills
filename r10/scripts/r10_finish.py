#!/usr/bin/env python3
"""收尾，一次调用：拼装笔记分块 → 补可回查位置（locate_anchors）→ 渲染 notes.md（render_notes）→ 核对引文、数字、
章节覆盖（audit_notes）→ 交付 notes.md / notes.json → 把契约字段精简后写进 result.json → finalize（含 verify_quotes）。
可以反复运行；每次都从 parts/ 重新拼装，结果一致。

用法：python3 r10_finish.py [--draft] [--status auto|success|partial|unknown|refused] [--reason "原因"]
                            [--map 契约字段=notes键 ...] [--budget-kb 30] [--title "论文题名"]
                            [--work /app/work] [--output /app/output]

笔记来源：$WORK/parts/*.json 按文件名顺序拼成 $WORK/notes.json（00_skeleton.json 由 r10_prepare 生成）。
  - 字典逐键合并，后面的分块覆盖前面的同名键；paper_card 的每个字段整体替换；
  - section_notes 按 sec_id 合并（同一节后写的键覆盖骨架），顺序跟大纲走；
  - 其他列表（findings、knowledge_points、limitations、conflicts、unreported_items 等）按分块顺序拼接并去重。
  改笔记就改对应的分块再运行本脚本。没有 parts/ 目录、或 notes.json 在上次拼装后被直接改过时，直接用 notes.json。
result.json：notes.json 里与契约字段同名的键精简后内联（每条证据只留 locator、unit_id、页码和 ≤160 字符的短引，
  每处最多 3 条），超出 --budget-kb 时逐级再压（短引更短、每处证据更少、长文字截断并注明“全文见 notes.md”）；
  契约里的笔记路径字段（如 notes）写 "notes.md"；未报告、口径冲突、读者判断汇总进 uncertainty。
状态：--draft 记 partial（草稿）；auto 时必填契约字段都有内容即 success，否则 partial 并写明缺什么。
  核对出的 error 不改变状态，但会列出来，应改掉再运行一次。
"""

import argparse
import copy
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import audit_notes  # noqa: E402
import locate_anchors  # noqa: E402
import render_notes  # noqa: E402
from section_tree import build_outline  # noqa: E402

SYSTEM_FIELDS = {"case_id", "status", "status_reason", "uncertainty", "verification", "audit_file"}
PATH_NAMES = {"notes", "notes_path", "notes_file", "notes_md", "markdown", "notes_markdown"}
PATH_HINT = re.compile(r"路径|path|文件|markdown|\.md\b", re.I)
# 逐级精简：(每处最多几条证据, 短引字符数, 长文字截断字符数, 每节最多几条要点)
LEVELS = [(3, 160, None, None), (2, 120, None, None), (2, 100, 320, None), (1, 80, 220, None), (1, 60, 160, 4),
          (1, 50, 120, 3), (1, 40, 90, 2)]
STATE = "finish_state.json"


def load_json(path, default=None):
    try:
        return json.loads(audit_notes.read_text(Path(path)))
    except (OSError, ValueError):
        return default


def save_json(path, value):
    audit_notes.write_json(Path(path), value)


def common_script(name):
    for d in (os.path.join(HERE, "common"), os.path.join(HERE, os.pardir, os.pardir, "common")):
        p = os.path.normpath(os.path.join(d, name))
        if os.path.isfile(p):
            return p
    raise SystemExit("找不到 common/%s（应在 scripts/common/ 下）" % name)


def digest(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


# ---------------------------------------------------------------- 拼装
def item_key(item):
    if isinstance(item, dict):
        for k in ("term", "finding", "limitation", "item", "text", "note", "description"):
            if isinstance(item.get(k), str) and item[k].strip():
                return (k, " ".join(item[k].split()).casefold())
    return ("json", json.dumps(item, ensure_ascii=False, sort_keys=True))


def merge_sections(base, extra):
    out = [dict(s) if isinstance(s, dict) else s for s in base]
    index = {s.get("sec_id"): i for i, s in enumerate(out) if isinstance(s, dict) and s.get("sec_id")}
    for s in extra:
        sid = s.get("sec_id") if isinstance(s, dict) else None
        if sid in index:
            base = out[index[sid]]
            merged = {"sec_id": sid, "title": s.get("title") or base.get("title")}
            merged.update(s)
            for k, v in base.items():      # 骨架里有、分块没写的键（如空的 purpose）排在后面
                merged.setdefault(k, v)
            out[index[sid]] = merged
        else:
            if sid:
                index[sid] = len(out)
            out.append(s)
    return out


def merge_part(notes, part):
    for k, v in part.items():
        cur = notes.get(k)
        if k == "section_notes" and isinstance(v, list):
            notes[k] = merge_sections(cur if isinstance(cur, list) else [], v)
        elif isinstance(v, dict) and isinstance(cur, dict):
            cur.update(v)          # paper_card 等：字段整体替换
        elif isinstance(v, list) and isinstance(cur, list):
            seen = {item_key(x) for x in cur}
            for x in v:
                if item_key(x) not in seen:
                    seen.add(item_key(x))
                    cur.append(x)
        else:
            notes[k] = copy.deepcopy(v)
    return notes


def order_sections(notes, outline):
    pos = {s["sec_id"]: i for i, s in enumerate(outline.get("sections") or [])}
    secs = notes.get("section_notes")
    if isinstance(secs, list):
        notes["section_notes"] = sorted(secs, key=lambda s: pos.get(s.get("sec_id") if isinstance(s, dict) else None,
                                                                     len(pos)))


def assemble(work, outline, state):
    parts_dir = os.path.join(work, "parts")
    notes_path = os.path.join(work, "notes.json")
    files = sorted(glob.glob(os.path.join(parts_dir, "*.json")))
    manual = state.get("manual") or not files
    if files and not manual and os.path.isfile(notes_path) and state.get("assembled") \
            and digest(notes_path) != state["assembled"]:
        manual = True
        print("注意：notes.json 在上次拼装后被直接修改，本次起直接使用 notes.json（parts/ 不再拼装）")
    if manual:
        notes = load_json(notes_path)
        if not isinstance(notes, dict):
            raise SystemExit("没有可用的笔记：%s 不存在或不是 JSON 对象，parts/ 也没有分块" % notes_path)
        state["manual"] = True
        return notes, "notes.json（直接编辑）"
    notes, bad = {}, []
    for p in files:
        part = load_json(p)
        if not isinstance(part, dict):
            bad.append(os.path.basename(p))
            continue
        merge_part(notes, part)
    if bad:
        print("!! 以下分块不是合法 JSON 对象，已跳过，请修好后重跑：%s" % ", ".join(bad))
    order_sections(notes, outline)
    return notes, "parts/ %d 个分块" % (len(files) - len(bad))


# ---------------------------------------------------------------- 精简
def is_anchor(v):
    return (isinstance(v, dict) and isinstance(v.get("quote"), str)
            and any(v.get(k) is not None for k in ("unit_id", "page", "paragraph_id", "locator")))


def cut(text, limit, tail=""):
    text = " ".join(str(text).split())
    if limit is None or len(text) <= limit:
        return text
    head = text[:limit]
    stop = max(head.rfind(x) for x in ("。", "；", ". ", "; ", "，", ", ", " "))
    return (head[:stop + 1] if stop > limit * 0.6 else head).rstrip() + tail


def slim_anchor(a, qlim):
    out = {}
    for k in ("locator", "unit_id", "page", "paragraph_id"):
        if a.get(k) is not None:
            out[k] = a[k]
    if not out.get("unit_id") and a.get("source_id") is not None:
        out["source_id"] = a["source_id"]
    out["quote"] = cut(a["quote"], qlim)   # 前缀截断，仍能在原文中逐字找到
    return out


def slim(value, level, key=None):
    maxa, qlim, tlim, maxp = level
    if is_anchor(value):
        return slim_anchor(value, qlim)
    if isinstance(value, list):
        if value and all(is_anchor(x) for x in value):
            seen, out = set(), []
            for a in value:
                k = (a.get("unit_id"), a.get("page"), " ".join(a["quote"].split())[:qlim])
                if k not in seen:
                    seen.add(k)
                    out.append(slim_anchor(a, qlim))
            return out[:maxa]
        items = [slim(x, level) for x in value if x not in (None, "", [], {})]
        if key == "points" and maxp and len(items) > maxp:
            items = items[:maxp] + [{"text": "另有 %d 条要点，全文见 notes.md" % (len(items) - maxp)}]
        return items
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "section" or v in (None, "", [], {}) and k not in ("value", "status"):
                continue
            out[k] = slim(v, level, k)
        return out
    if isinstance(value, str) and tlim and key not in ("status", "sec_id", "title", "unit_id", "locator"):
        return cut(value, tlim, "…（见 notes.md）")
    return value


def size_kb(value):
    return len(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")) / 1024


# ---------------------------------------------------------------- 契约与不确定项
def contract_fields(work):
    probe = load_json(os.path.join(work, "probe.json"), {}) or {}
    return probe, (probe.get("contract") or {}).get("fields") or []


def is_path_field(f):
    return (f.get("type") in ("string", "", None)
            and (f.get("name") in PATH_NAMES or bool(PATH_HINT.search(f.get("description") or ""))))


def text_of(item, detail=True):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for k in ("note", "item", "text", "description", "issue", "conflict", "field", "limitation", "finding"):
            if isinstance(item.get(k), str) and item[k].strip():
                rest = [str(item[x]) for x in ("reason", "detail") if detail and isinstance(item.get(x), str)]
                return "；".join([item[k]] + rest)
        return render_notes.text_of(item)
    return str(item)


def where_of(item):
    if not isinstance(item, (dict, list)):
        return None
    locs = list(dict.fromkeys(a.get("locator") or a.get("unit_id") for a in render_notes.all_anchors(item)
                              if a.get("locator") or a.get("unit_id")))
    if locs:
        return "；".join(locs[:3])
    if isinstance(item, dict) and isinstance(item.get("where"), str):
        return item["where"]
    return None


def derived_uncertainty(notes):
    """notes.json 里的未报告项、口径冲突、读者判断 → uncertainty 的三个类别。"""
    out = {"not_reported": [], "conflicts": [], "needs_confirmation": []}

    def add(kind, note, where=None):
        note = cut(note, 160, "…")
        if note:
            out[kind].append(dict({"note": note}, **({"where": where} if where else {})))

    for x in notes.get("unreported_items") or []:
        add("not_reported", text_of(x), where_of(x))
    for x in notes.get("conflicts") or []:
        add("conflicts", text_of(x), where_of(x))
    card = notes.get("paper_card") if isinstance(notes.get("paper_card"), dict) else {}
    for k, f in card.items():
        if not isinstance(f, dict):
            continue
        if f.get("status") == "not_reported":
            add("not_reported", "论文卡片 %s：%s" % (k, text_of(f.get("value") or "原文未报告")), "paper_card.%s" % k)
        if f.get("reviewer_notes"):
            add("needs_confirmation", "读者判断（%s）：%s" % (k, text_of(f["reviewer_notes"])), "paper_card.%s" % k)
    for i, x in enumerate(notes.get("limitations") or [], 1):
        if isinstance(x, dict) and re.search(r"读者|笔记者|reader|reviewer", str(x.get("proposed_by") or x.get("raised_by") or "")):
            add("needs_confirmation", "读者判断的局限：%s" % text_of(x, detail=False), "limitations[%d]" % i)
    return {k: v for k, v in out.items() if v}


def merge_uncertainty(result, derived, state):
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        unc = {"items": unc} if unc else {}
    old = {(k, n) for k, n in (tuple(x) for x in state.get("derived") or [])}
    for k, items in list(unc.items()):
        if isinstance(items, list):
            unc[k] = [x for x in items if not (isinstance(x, dict) and (k, x.get("note")) in old)]
    new = []
    for k, items in derived.items():
        have = {x.get("note") for x in unc.get(k) or [] if isinstance(x, dict)}
        for x in items:
            if x["note"] not in have:
                unc.setdefault(k, []).append(x)
                new.append([k, x["note"]])
    state["derived"] = new
    result["uncertainty"] = {k: v for k, v in unc.items() if v not in ([], {}, None, "")}


# ---------------------------------------------------------------- 主流程
def required_empty(result, fields):
    return [f["name"] for f in fields if f.get("required", True) and f["name"] not in ("status", "uncertainty")
            and result.get(f["name"]) in (None, "", [], {})]


def body_sections(outline):
    """需要笔记的正文节：有正文段，不是包住全文的题名节，也不在参考文献、致谢之下。"""
    sections = outline.get("sections") or []
    by_id = {x["sec_id"]: x for x in sections}
    top = [x for x in sections if x.get("parent") is None]
    wrapper = top[0]["sec_id"] if len(top) == 1 and len(sections) > 1 else None

    def excluded(x):
        while x is not None:
            if audit_notes.EXCLUDED_HEADING.match(audit_notes.normalize(x.get("title") or "")):
                return True
            x = by_id.get(x.get("parent"))
        return False
    return [x["sec_id"] for x in sections if x.get("n_paragraphs", 0) >= 1 and x["sec_id"] != wrapper and not excluded(x)]


def card_progress(notes):
    card = notes.get("paper_card") if isinstance(notes.get("paper_card"), dict) else {}
    secs = [s for s in notes.get("section_notes") or [] if isinstance(s, dict)]
    filled = sum(1 for s in secs if s.get("points"))
    return card, secs, filled


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR") or "/app/work")
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR") or "/app/output")
    ap.add_argument("--draft", action="store_true", help="草稿交付：status 记 partial（逐节精读未完成）")
    ap.add_argument("--status", default="auto", choices=["auto", "success", "partial", "unknown", "refused"])
    ap.add_argument("--reason", default="")
    ap.add_argument("--map", action="append", default=[], help="契约字段=notes键，契约字段名和笔记键不同时用")
    ap.add_argument("--budget-kb", type=float, default=30.0, help="result.json 里契约字段合计的目标大小")
    ap.add_argument("--title", default="")
    ap.add_argument("--no-finalize", action="store_true", help="只拼装、渲染和核对，不改 result.json")
    a = ap.parse_args()
    work, output = a.work, a.output
    os.makedirs(output, exist_ok=True)
    state_path = os.path.join(work, STATE)
    state = load_json(state_path, {}) or {}

    # 1. 大纲与拼装
    units_path = os.path.join(work, "units.jsonl")
    if not os.path.isfile(units_path):
        raise SystemExit("缺 %s：先运行 r10_prepare.py" % units_path)
    units = audit_notes.read_units(Path(units_path))
    outline = load_json(os.path.join(work, "outline.json"))
    if not isinstance(outline, dict) or "sections" not in outline:
        outline = build_outline(units)
        save_json(os.path.join(work, "outline.json"), outline)
    notes, source = assemble(work, outline, state)

    # 2. 位置、渲染、核对
    counts = locate_anchors.locate(notes, units, outline)
    notes_json = os.path.join(work, "notes.json")
    save_json(notes_json, notes)
    if not state.get("manual"):
        state["assembled"] = digest(notes_json)
    md = os.path.join(work, "notes.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("\n".join(render_notes.render(notes, a.title)))
    acounts, issues = audit_notes.audit(notes, units, outline)
    report = os.path.join(work, "checks", "audit_notes.json")
    save_json(report, {"script": "audit_notes", "ok": not any(i["severity"] == "error" for i in issues),
                       "counts": acounts, "issues": issues})
    card, secs, filled = card_progress(notes)
    print("笔记：来自 %s；卡片 %d 个字段，章节 %d 个（有要点的 %d 个），发现 %d，知识点 %d，局限 %d" % (
        source, len(card), len(secs), filled, len(notes.get("findings") or []),
        len(notes.get("knowledge_points") or []), len(notes.get("limitations") or [])))
    print("位置：证据 %d 条，定位 %d，表格行 %d，找不到 %d" % (counts["anchors"], counts["located"], counts["table_rows"],
                                                  counts["unlocated"]))
    errs = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] != "error"]
    print("核对（audit_notes）：error %d，warn %d；引文命中 %d/%d，章节覆盖 %d/%d" % (
        len(errs), len(warns), acounts["quotes_matched"], acounts["anchors"], acounts["sections_covered"],
        acounts["sections"]))
    for i in (errs + warns)[:14]:
        where = ", ".join("%s=%s" % (k, v) for k, v in i["where"].items() if k != "anchor_index")[:110]
        print("  %s %s %s｜%s" % ("✗" if i["severity"] == "error" else "·", i["code"], i["message"], where))
    if len(errs) + len(warns) > 14:
        print("  …其余见 %s" % report)

    # 3. 交付文件
    shutil.copyfile(md, os.path.join(output, "notes.md"))
    shutil.copyfile(notes_json, os.path.join(output, "notes.json"))
    if a.no_finalize:
        save_json(state_path, state)
        print("已交付 notes.md、notes.json（--no-finalize：未改 result.json）")
        return

    # 4. result.json
    probe, fields = contract_fields(work)
    rp = os.path.join(output, "result.json")
    result = load_json(rp, {}) or {}
    if not isinstance(result, dict):
        result = {}
    audit_back = load_json(os.path.join(output, "audit.json"), {}) or {}
    arts = result.get("artifacts") if isinstance(result.get("artifacts"), list) else \
        (audit_back.get("artifacts") if isinstance(audit_back.get("artifacts"), list) else [])
    arts = [x for x in arts if not (isinstance(x, dict) and x.get("path") in ("notes.md", "notes.json"))]
    arts += [{"path": "notes.md", "desc": "人读版笔记：论文卡片、按章节要点、发现、知识点、局限、证据索引"},
             {"path": "notes.json", "desc": "机读版笔记全文（每条证据带 locator 和逐字短引）；result.json 是它的精简视图"}]
    result["artifacts"] = arts
    mapping = dict(x.split("=", 1) for x in a.map if "=" in x)
    names = [f["name"] for f in fields] or ["notes", "section_notes", "paper_card", "knowledge_points", "limitations"]
    plan, missing_keys = {}, []
    for f in fields or [{"name": n, "type": "string" if n == "notes" else None} for n in names]:
        n = f["name"]
        if n in SYSTEM_FIELDS:
            continue
        key = mapping.get(n, n)
        if key in notes and notes[key] not in (None, "", [], {}):
            plan[n] = notes[key]
        elif is_path_field(f):
            result[n] = "notes.md"
        elif result.get(n) in (None, "", [], {}):
            missing_keys.append(n + ("（还是空的）" if key in notes else "（没有同名键）"))
    level_used = 0
    for i, level in enumerate(LEVELS):
        slimmed = {n: slim(v, level, n) for n, v in plan.items()}
        level_used = i
        if size_kb(slimmed) <= a.budget_kb:
            break
    result.update(slimmed if plan else {})
    merge_uncertainty(result, derived_uncertainty(notes), state)
    change = {"note": "r10_finish：%s 拼装笔记，证据定位 %d/%d，渲染 notes.md，核对 error %d / warn %d；result.json 契约字段为"
                      "notes.json 的精简视图（第 %d 级，%.1f KB）" % (source, counts["located"], counts["anchors"], len(errs),
                                                                 len(warns), level_used, size_kb(slimmed if plan else {}))}
    log = result.get("change_log") if isinstance(result.get("change_log"), list) else []
    result["change_log"] = [x for x in log if not (isinstance(x, dict) and str(x.get("note", "")).startswith("r10_finish："))] \
        + [change]

    empty = required_empty(result, fields)
    body = body_sections(outline)
    uncovered = [i["where"].get("sec_id") for i in issues if i["code"] == "SECTION_NOT_COVERED"]
    if a.draft:
        result["status"] = "partial"
        result["status_reason"] = a.reason or "草稿：骨架已交付，逐节精读还在进行（%d/%d 节有要点）" % (filled, len(secs))
    elif a.status != "auto":
        result["status"] = a.status
        result["status_reason"] = a.reason or result.get("status_reason") or ""
    elif empty:
        result["status"] = "partial"
        result["status_reason"] = "必填契约字段为空：%s" % ", ".join(empty)
    elif body and (len(body) - len(uncovered)) * 2 < len(body):
        result["status"] = "partial"
        result["status_reason"] = "主体没写完：%d 个正文节中 %d 个还没有要点（%s）" % (
            len(body), len(uncovered), ", ".join(uncovered[:8]))
    else:
        result["status"] = "success"
        result["status_reason"] = a.reason or "笔记已按论文节序完成（%d/%d 节有要点），契约字段齐全；完整笔记见 notes.md / notes.json" % (
            filled, len(secs))
    save_json(rp, result)
    save_json(state_path, state)
    if isinstance(audit_back.get("change_log"), list):   # 旧的 r10_finish 记录不再随 finalize 合并回来
        audit_back["change_log"] = [x for x in audit_back["change_log"]
                                    if not (isinstance(x, dict) and str(x.get("note", "")).startswith("r10_finish："))]
        save_json(os.path.join(output, "audit.json"), audit_back)

    # 5. finalize（含 verify_quotes）
    p = subprocess.run([sys.executable, common_script("finalize.py"), "--output", output, "--work", work],
                       capture_output=True, text=True, timeout=300,
                       env=dict(os.environ, CASE_WORK_DIR=work, CASE_OUTPUT_DIR=output))
    lines = [l for l in (p.stdout or "").splitlines() if l.strip()]
    for line in lines:
        if line.startswith(("result.json", "!!", "提示：以下", "检查", "注意")):
            print(line)
    if p.returncode:
        print("finalize 失败：%s" % " ".join((p.stderr or "").strip().splitlines()[-3:]))
    vq = load_json(os.path.join(work, "checks", "verify_quotes.json"), {}) or {}
    bad = [i for i in vq.get("issues") or [] if i.get("severity") == "error"]
    for i in bad[:6]:
        w = i.get("where") or {}
        print("  ✗ 引文 %s %s｜最接近：%s" % (w.get("file"), w.get("path"), (w.get("closest") or "")[:80]))
    if plan and level_used:
        print("提示：result.json 用了第 %d 级精简（共 %d 级），完整内容在 notes.json；要点写短些可以少压缩" % (
            level_used, len(LEVELS) - 1))
    if missing_keys:
        print("!! 契约字段未填：%s（在分块里写同名键；名字不同用 --map 契约字段=笔记键）" % ", ".join(missing_keys))
    final = load_json(rp, {}) or {}
    print("status=%s；%s" % (final.get("status"), final.get("status_reason", "")[:120]))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
