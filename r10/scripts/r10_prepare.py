#!/usr/bin/env python3
"""第一步，一次调用：盘点输入（probe）→ 建原文单元索引（source_index）→ 按论文自身标题建章节树（section_tree），
并写好笔记骨架。PDF / Markdown / TXT / TeX / JATS-XML / JSON 都按 source_index 的规则读取。

用法：python3 r10_prepare.py [--input /input] [--work /app/work] [--output /app/output]
                             [--dump-max 16000] [--force-skeleton]

stdout（一次看全）：
  1. 契约字段清单：字段名、类型、是否必填、说明，以及 notes.json 里填它的键；
  2. task.md 全文；
  3. 章节树：sec_id、层级、标题、单元范围、正文段数、字数、页码或行号范围、节内图表；
  4. 论文正文不超过 --dump-max 字符时，逐单元打印“unit_id [位置] 文本”，位置就是 notes.md 里会显示的
     locator（如 §2 ¶2 · R02 · 第23行）；更长的论文只打印前置部分，各节用 show_units.py --sec-id 读。
写出：$WORK/probe.json、units.jsonl、sources.json、outline.json，
      $WORK/parts/00_skeleton.json（笔记骨架：卡片字段、按大纲排好的章节、契约要求的其他键；已存在时不覆盖），
      $OUTPUT/result.json 骨架（probe 写，status=partial）。
"""

import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pathlib import Path  # noqa: E402

import audit_notes  # noqa: E402
from audit_notes import EXCLUDED_HEADING, normalize  # noqa: E402
from locate_anchors import Locator  # noqa: E402
from section_tree import CASE_FILES, build_outline  # noqa: E402

CARD_FIELDS = ("research_question", "data", "methods", "key_findings", "limitations", "conclusion")
# task.md 里出现这些说法时，卡片骨架多给一个同名字段（可比较的研究卡片常要求这些维度）
CARD_EXTRAS = [
    ("setting", r"场景|情境|研究环境|\bsetting\b"),
    ("sample", r"样本|人群|参与者|\bsample\b|\bparticipants\b"),
    ("comparison", r"比较方案|对照组|比较组|\bcomparators?\b|\bcomparison\b"),
    ("metrics", r"指标|结局|终点|\boutcomes?\b|\bmetrics?\b|\bendpoints?\b"),
    ("time_window", r"观测窗口|时间窗|随访|观察期|\btime window\b|\bfollow-?up\b"),
    ("scope", r"适用范围|适用条件|外推|\bscope\b|\bapplicability\b|\bgeneraliz"),
]
# 契约字段 → notes.json 里的键（同名时不必列）
NOTES_KEYS = {"section_notes", "paper_card", "findings", "knowledge_points", "conflicts", "unreported_items",
              "limitations"}
SKIP_CONTRACT = {"case_id", "status", "status_reason", "uncertainty", "verification", "audit_file"}
PATH_HINT = re.compile(r"路径|path|文件|markdown|\.md\b", re.I)


def read_text(path):
    return audit_notes.read_text(Path(path))


def read_units(path):
    return audit_notes.read_units(Path(path))


def write_json(path, value):
    audit_notes.write_json(Path(path), value)


def common_script(name):
    for d in (os.path.join(HERE, "common"), os.path.join(HERE, os.pardir, os.pardir, "common")):
        p = os.path.normpath(os.path.join(d, name))
        if os.path.isfile(p):
            return p
    raise SystemExit("找不到 common/%s（应在 scripts/common/ 下）" % name)


def run(cmd, env):
    p = subprocess.run([sys.executable] + cmd, capture_output=True, text=True, env=env, timeout=600)
    out = [l for l in (p.stdout or "").splitlines() if l.strip()]
    err = [l for l in (p.stderr or "").splitlines() if l.strip() and "Warning" not in l and "utcfromtimestamp" not in l]
    return p.returncode, out, err


def is_path_field(field):
    name = field.get("name") or ""
    return (field.get("type") in ("string", "", None)
            and (name in ("notes", "notes_path", "notes_file", "notes_md", "markdown")
                 or bool(PATH_HINT.search(field.get("description") or ""))))


def empty_for(t):
    return {"array": [], "object": {}, "string": "", "number": None, "integer": None, "boolean": None}.get(t or "", None)


def contract_plan(fields):
    """每个契约字段由谁来填：notes.json 的同名键、r10_finish 写入的笔记路径，或系统字段。"""
    plan = []
    for f in fields:
        name = f.get("name")
        if name in SKIP_CONTRACT:
            how = "系统字段（r10_finish / finalize 维护）"
        elif is_path_field(f) and name not in NOTES_KEYS:
            how = "r10_finish 自动写入 \"notes.md\""
        else:
            how = "notes.json 的 %s 键" % name
        plan.append((f, how))
    return plan


def card_extras(task_text):
    return [key for key, pattern in CARD_EXTRAS if re.search(pattern, task_text or "", re.I)]


def skeleton(outline, fields, task_text):
    sections = outline.get("sections") or []
    top = [s for s in sections if s.get("parent") is None]
    wrapper = top[0]["sec_id"] if len(top) == 1 and len(sections) > 1 else None
    by_id = {s["sec_id"]: s for s in sections}

    def excluded(sec):
        while sec is not None:
            if EXCLUDED_HEADING.match(normalize(sec.get("title") or "")):
                return True
            sec = by_id.get(sec.get("parent"))
        return False

    card = {k: {"value": "", "status": "unclear", "anchors": []} for k in CARD_FIELDS}
    for k in card_extras(task_text):
        card.setdefault(k, {"value": "", "status": "unclear", "anchors": []})
    notes = {
        "paper_card": card,
        "section_notes": [{"sec_id": s["sec_id"], "title": " ".join(s["title"].lstrip("#").split()),
                           "purpose": "", "points": [], "transition": ""}
                          for s in sections if s["sec_id"] != wrapper and not excluded(s)],
        "findings": [], "knowledge_points": [], "limitations": [], "conflicts": [], "unreported_items": [],
    }
    for f, how in contract_plan(fields):
        if how.startswith("notes.json") and f["name"] not in notes:
            notes[f["name"]] = empty_for(f.get("type"))
    return notes


def section_stats(outline, units, locator):
    by_id = {u["unit_id"]: u for u in units}
    rows = []
    tables = {}
    for ft in outline.get("figures_tables") or []:
        tables.setdefault(ft.get("sec_id"), []).append(ft.get("label") or ft.get("unit_id"))
    for s in outline.get("sections") or []:
        ids = [i for i in s.get("unit_ids") or [] if i in by_id]
        chars = sum(len(by_id[i].get("text") or "") for i in ids)
        span = ""
        if s.get("pages"):
            span = "p.%s" % (s["pages"][0] if len(s["pages"]) == 1 else "%s–%s" % (s["pages"][0], s["pages"][-1]))
        else:
            lines = [str((by_id[i].get("loc") or {}).get("value") or "") for i in ids
                     if (by_id[i].get("loc") or {}).get("type") == "line_range"]
            if lines:
                span = "第%s–%s行" % (lines[0].split("-")[0], lines[-1].split("-")[-1])
        rows.append((s, ids, chars, span, tables.get(s["sec_id"], [])))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=os.environ.get("CASE_INPUT_DIR") or "/input")
    ap.add_argument("--work", default=os.environ.get("CASE_WORK_DIR") or "/app/work")
    ap.add_argument("--output", default=os.environ.get("CASE_OUTPUT_DIR") or "/app/output")
    ap.add_argument("--dump-max", type=int, default=16000, help="正文不超过这么多字符时逐单元打印全文")
    ap.add_argument("--force-skeleton", action="store_true", help="覆盖已有的 parts/00_skeleton.json")
    a = ap.parse_args()
    env = dict(os.environ, CASE_INPUT_DIR=a.input, CASE_WORK_DIR=a.work, CASE_OUTPUT_DIR=a.output)
    os.makedirs(a.work, exist_ok=True)

    code, out, err = run([common_script("probe.py"), "--input", a.input, "--work", a.work, "--output", a.output], env)
    print("== 1. 输入与契约（probe）")
    for line in out:
        if not line.startswith("下一步"):
            print("  " + line)
    if code:
        print("probe 失败：%s" % " ".join(err[-3:]), file=sys.stderr)
        raise SystemExit(code)
    probe = json.loads(read_text(os.path.join(a.work, "probe.json")))
    fields = (probe.get("contract") or {}).get("fields") or []
    print("契约字段清单（先全部填满；notes.json 里的同名键由 r10_finish 精简后写进 result.json）：")
    for f, how in contract_plan(fields):
        print("  - %s [%s%s] %s → %s" % (f.get("name"), f.get("type") or "?", "，必填" if f.get("required", True) else "",
                                         " ".join((f.get("description") or "").split())[:60], how))
    if not fields:
        print("  （没找到 output_contract：按 task.md 的要求命名字段，至少交 notes / section_notes / paper_card）")

    task_text = ""
    if probe.get("task_md"):
        task_text = read_text(probe["task_md"]) or ""
        print("\n== 2. task.md")
        print(task_text.strip()[:4000])

    units_path = os.path.join(a.work, "units.jsonl")
    code, out, err = run([common_script("source_index.py"), "--input", a.input, "--out", units_path,
                          "--sources", os.path.join(a.work, "sources.json")], env)
    print("\n== 3. 原文单元（source_index）")
    for line in out[:6]:
        print("  " + line)
    if code or not os.path.isfile(units_path):
        print("source_index 失败：%s" % " ".join(err[-3:]), file=sys.stderr)
        raise SystemExit(code or 1)

    units = read_units(units_path)
    outline = build_outline(units)
    write_json(os.path.join(a.work, "outline.json"), outline)
    main_ids = {i for s in outline["sections"] for i in s["unit_ids"]} | set(outline["front_matter_unit_ids"])
    main_units = [u for u in sorted(units, key=lambda u: u.get("order", 0)) if u["unit_id"] in main_ids]
    sources = sorted({u.get("source_id") for u in main_units})
    locator = Locator(units, outline)
    rows = section_stats(outline, units, locator)
    total = sum(len(u.get("text") or "") for u in main_units)
    print("\n== 4. 章节树（论文自身的节序；%s，%d 个单元，%d 字符）" % ("/".join(map(str, sources)) or "无", len(main_units), total))
    if not rows:
        print("  没有识别到标题：按段落顺序记笔记，section_notes 用一个 sec_id 为 null 的条目或按主题分组，并 note material_missing")
    for s, ids, chars, span, tabs in rows:
        indent = "  " * min(max(s["level"] - 1, 0), 6)
        rng = "%s…%s" % (ids[0], ids[-1]) if len(ids) > 1 else (ids[0] if ids else "-")
        extra = "；图表 %s" % ", ".join(tabs[:4]) if tabs else ""
        print("  %s%s %s ｜%s｜%d 段 %d 字 %s%s" % (indent, s["sec_id"], " ".join(s["title"].lstrip("#").split())[:80],
                                                 rng, s["n_paragraphs"], chars, span, extra))
    if outline.get("front_matter_unit_ids"):
        print("  前置部分（题名、作者等）：%d 个单元" % len(outline["front_matter_unit_ids"]))

    parts = os.path.join(a.work, "parts")
    sk_path = os.path.join(parts, "00_skeleton.json")
    if a.force_skeleton or not os.path.isfile(sk_path):
        write_json(sk_path, skeleton(outline, fields, task_text))
        print("\n笔记骨架已写：%s（卡片 %s 个字段，章节 %d 个）" % (
            sk_path, len(json.loads(read_text(sk_path))["paper_card"]),
            len(json.loads(read_text(sk_path))["section_notes"])))
    else:
        print("\n笔记骨架已存在，未覆盖：%s" % sk_path)

    if total <= a.dump_max:
        print("\n== 5. 全文（unit_id [位置] 文本；位置即 notes.md 将显示的 locator）")
        for u in main_units:
            found = locator.describe({"unit_id": u["unit_id"], "quote": ""}) or {}
            print("%s [%s] %s" % (u["unit_id"], found.get("locator", ""), " ".join((u.get("text") or "").split())))
    else:
        print("\n== 5. 正文较长（%d 字符）：前置部分如下，各节用 show_units.py --sec-id 逐节读" % total)
        shown = 0
        for uid in outline.get("front_matter_unit_ids") or []:
            u = locator.by_id.get(uid)
            if u and shown < 3000:
                text = " ".join((u.get("text") or "").split())
                print("%s %s" % (uid, text[:1500]))
                shown += len(text)
    print("\n下一步：把笔记写进 %s/parts/ 下的 JSON 分块（见 SKILL.md），然后运行 r10_finish.py --draft" % a.work)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
