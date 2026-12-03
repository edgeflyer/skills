#!/usr/bin/env python3
"""r03 一条命令完成机械步骤：probe → source_index → segment → 术语候选 → 掩码 → 批次清单 → 写契约字段。

用法：
  python3 r03_prepare.py [--source S1] [--sections "Abstract,2,4"] [--from-unit U --to-unit U]
                         [--max-words 1600] [--top 60] [--translate-references] [--reindex]
                         [--md-name translation.md] [--input DIR] [--work DIR] [--output DIR]

做的事（判断都留给模型）：
1. 没有 $CASE_WORK_DIR/probe.json 时先运行 common/probe.py（读 output_contract、写 result.json 骨架）。
2. 没有 $CASE_WORK_DIR/units.jsonl 时运行 common/source_index.py 建原文单元索引（--reindex 强制重建）。
3. 自动挑论文的 source_id（排除 task.md/case.json，取单元数最多的来源；--source 覆盖），
   运行 segment.py 切段、分批（--sections/--from-unit/--to-unit/--max-words 透传；
   References 默认保留原文）。一个单元都没选中时退出码 2。
4. glossary.py extract → terms.json 术语候选；mask.py mask → masked.json
   （公式、引用、URL/DOI 占位符保护）；batch.py --list 打印批次清单。
5. 从 task.md 的译名表（含"英文/中文"类表头的 Markdown 表格）解析指定术语，写进 $CASE_WORK_DIR/glossary.json
   （文件已存在时不覆盖，模型可继续加领域术语和 exceptions）。
6. 把能自动填的契约字段写进 result.json：case_id、translation（双语对照的交付文件路径）、
   glossary（task 指定术语，契约要求 string 时写 glossary.json 路径）、scope（翻译范围）；
   aligned_paragraphs / fidelity_checks / status 由 r03_finish.py 收尾时写入，不确定的字段标"待写"。
7. status 先记 partial（原因以 [r03_prepare] 开头），r03_finish.py 按契约字段重新判定。

stdout：契约字段清单（名称/类型/已写|待写/去向）、段数与批次数、掩码统计（引用/公式/链接）、术语候选。
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, "common")
if not os.path.isdir(COMMON):  # 仓库布局：r03/scripts 与 common/ 同在仓库根下
    COMMON = os.path.join(os.path.dirname(os.path.dirname(HERE)), "common")
MARK = "[r03_prepare]"
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
MD_EXT = re.compile(r"\.(md|markdown|txt)$", re.I)


def env_dir(name, default):
    return os.environ.get(name) or default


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


def md_name_from(task_md, input_files, override):
    if override:
        return override
    skip = {"task.md", "readme.md", "skill.md", "case.json"}
    skip |= {os.path.basename(f.get("path") or "") for f in input_files}  # 输入材料本身不是交付名
    for m in re.finditer(r"`([^`\s/]+\.md)`", task_md or ""):
        if m.group(1).lower() not in skip:
            return m.group(1)
    return "bilingual.md"


def pick_source(sources, task_md_path, args_source):
    """自动挑论文的 source_id：排除 task.md/case.json 之类的说明文件，取单元数最多的来源。"""
    if args_source:
        return args_source
    exclude = {"case.json", "task.md", "instructions.md"}
    if task_md_path:
        exclude.add(os.path.basename(task_md_path))
    cands = [s for s in sources if s.get("units") and os.path.basename(s.get("file") or "") not in exclude]
    if not cands:
        return None
    cands.sort(key=lambda s: (-(s.get("units") or 0), s.get("file") or ""))
    return cands[0]["source_id"]


def parse_task_glossary(task_md):
    """从 task.md 的译名表解析指定术语：表头含 英文/中文（English/译名/译法）类词，行是 EN | 中文。"""
    terms, seen = [], set()
    lines = (task_md or "").splitlines()
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            i += 1
            continue
        block = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            block.append(lines[i])
            i += 1
        rows = []
        for ln in block:
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(cells) >= 2 and not all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in cells):
                rows.append(cells)
        if len(rows) < 2:
            continue
        header = rows[0]
        if not any(re.search(r"英文|english|source|原文|术语|term", c, re.I) for c in header):
            continue
        if not any(re.search(r"中文|译名|译法|译文|translation|target|翻译", c, re.I) for c in header):
            continue
        for r in rows[1:]:
            for j in range(len(r) - 1):
                src, tgt = r[j], r[j + 1]
                if (src and tgt and not HAN.search(src) and HAN.search(tgt)
                        and len(src.split()) <= 8 and src not in seen):
                    seen.add(src)
                    terms.append({"src": src, "tgt": tgt, "keep_original": False,
                                  "note": "task.md 指定译名"})
                    break
        if terms:
            break  # 只取第一个含译名的表
    return terms


def mask_categories(mapping):
    """掩码占位符按类别计数：引用（[3]、(Author, 2020)）、公式、链接（URL/DOI）、其他。"""
    cats = {"citation": 0, "formula": 0, "link": 0, "other": 0}
    for fragment in mapping.values():
        if re.match(r"^\[\s*\d", fragment) or re.match(r"^\([^)]*,\s*\d{4}[a-z]?\)$", fragment, re.I):
            cats["citation"] += 1
        elif "$" in fragment or "\\(" in fragment:
            cats["formula"] += 1
        elif re.match(r"(?i)(https?://|ftp://|www\.)", fragment) or re.match(r"10\.\d{4,9}/", fragment):
            cats["link"] += 1
        else:
            cats["other"] += 1
    return cats


def classify(field):
    """契约字段 → 自动结构（None 表示模型自己写）。"""
    n = field["name"].lower()
    t = field.get("type")
    if n in ("case_id", "status", "status_reason"):
        return "system"
    if t in ("integer", "number", "boolean"):
        return None
    if re.search(r"answer|qa\b|\bqa_|question|count|num_|_num\b|total_|^has_|^is_|summary|analysis", n):
        return None
    if re.search(r"translat|bilingual|parallel", n):
        return "md" if t in ("string", None) else "md-inline"
    if re.search(r"glossary|term|dictionary|lexicon", n):
        return "glossary"
    if re.search(r"align|paragraph|segment|unit", n):
        return "align"
    if re.search(r"fidelity|check|qualit|verif|coverage", n):
        return "checks"
    if re.search(r"uncertain|risk|issue|confirm", n):
        return "uncertainty"
    return None


def unit_ranges(units, sid, wanted):
    """某 source 下被选中的 unit_id 的紧凑区间（S1-u2..S1-u9）。"""
    by_section = {}
    order = {}
    for u in units:
        if u.get("source_id") != sid:
            continue
        order[u["unit_id"]] = len(order)
        if u["unit_id"] in wanted:
            by_section.setdefault(u.get("section") or "（无节名）", []).append(u["unit_id"])
    out = {}
    for section, ids in by_section.items():
        ids.sort(key=lambda x: order.get(x, 0))
        first = last = ids[0]
        parts = []
        for uid in ids[1:]:
            if order.get(uid, 0) == order.get(last, 0) + 1:
                last = uid
            else:
                parts.append(first if first == last else "{}..{}".format(first, last))
                first = last = uid
        parts.append(first if first == last else "{}..{}".format(first, last))
        out[section] = parts
    return out


def build_scope(segments, units, sources, sid):
    included = []
    for s in segments:
        if s.get("section") and s["section"] not in included:
            included.append(s["section"])
    wanted = {uid for s in segments for uid in s["unit_ids"]}
    excluded = {}
    for u in units:
        if u.get("source_id") != sid or u["unit_id"] in wanted:
            continue
        sec = u.get("section") or "（无节名）"
        excluded.setdefault(sec, []).append(u["unit_id"])
    excluded = {k: sorted(v, key=lambda x: x) for k, v in excluded.items()}
    src_file = next((s.get("file") for s in sources if s.get("source_id") == sid), None)
    return {"source_id": sid, "source_file": os.path.basename(src_file) if src_file else None,
            "included_sections": included,
            "excluded_sections": ["{}（{}）".format(k, ", ".join(v)) for k, v in excluded.items()],
            "unit_count": len(wanted),
            "segment_range": "{}-{}".format(segments[0]["seg_id"], segments[-1]["seg_id"]) if segments else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", help="论文的 source_id（默认自动挑：排除 task.md，取单元数最多的来源）")
    ap.add_argument("--sections", help="只翻指定章节：标题前缀或节号，逗号分隔，可不连续")
    ap.add_argument("--from-unit")
    ap.add_argument("--to-unit")
    ap.add_argument("--max-words", type=int, default=1400, help="每批词数上限（长文 2000–2200，勿再高）")
    ap.add_argument("--top", type=int, default=60, help="术语候选条数")
    ap.add_argument("--translate-references", action="store_true", help="参考文献列表也翻译")
    ap.add_argument("--reindex", action="store_true", help="强制重建 units.jsonl")
    ap.add_argument("--md-name", help="双语对照的交付文件名（默认按 task.md 推断，再不行 bilingual.md）")
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    a = ap.parse_args()
    W, O = a.work, a.output
    for d in (W, O, os.path.join(W, "checks")):
        os.makedirs(d, exist_ok=True)
    py = sys.executable
    failures = []

    # 1. probe（没有 probe.json 才跑；result.json 骨架由它写）
    probe_path = os.path.join(W, "probe.json")
    if not os.path.isfile(probe_path):
        rc, out, err = run([py, os.path.join(COMMON, "probe.py"),
                            "--input", a.input, "--work", W, "--output", O])
        if rc != 0:
            failures.append("probe: " + first_error(err))
    probe = load_json(probe_path, {}) or {}
    contract = probe.get("contract") or {"fields": []}
    fields = contract.get("fields") or []
    task_md = ""
    if probe.get("task_md") and os.path.isfile(probe["task_md"]):
        with open(probe["task_md"], encoding="utf-8", errors="replace") as f:
            task_md = f.read()

    # 2. source_index
    units_path = os.path.join(W, "units.jsonl")
    if not os.path.isfile(units_path) or a.reindex:
        rc, out, err = run([py, os.path.join(COMMON, "source_index.py"),
                            "--input", a.input, "--out", units_path,
                            "--sources", os.path.join(W, "sources.json")], timeout=420)
        if rc != 0:
            failures.append("source_index: " + first_error(err))
    if not os.path.isdir(a.input):
        print("!! 输入目录不存在：%s（用 --input 指定，或设 CASE_INPUT_DIR）" % a.input)
        sys.exit(2)
    sources = load_json(os.path.join(W, "sources.json"), []) or []
    sid = pick_source(sources, probe.get("task_md"), a.source)
    if sid is None:
        print("!! 没找到可翻译的原文来源（sources.json 里除了 task.md/case.json 没有带单元的来源）。"
              "确认输入材料后重跑，或显式 --source S1。", file=sys.stderr)
        sys.exit(2)

    # 3. segment
    seg_path = os.path.join(W, "segments.json")
    cmd = [py, os.path.join(HERE, "segment.py"), "--units", units_path, "--source", sid,
           "--out", seg_path, "--max-words", str(a.max_words)]
    if a.sections:
        cmd += ["--sections", a.sections]
    if a.from_unit:
        cmd += ["--from-unit", a.from_unit]
    if a.to_unit:
        cmd += ["--to-unit", a.to_unit]
    if a.translate_references:
        cmd += ["--translate-references"]
    rc, out, err = run(cmd)
    if rc != 0:
        failures.append("segment: " + (err.strip().splitlines() or [""])[0])
    segments = load_json(seg_path, {}) or {}
    segs = segments.get("segments") or []
    counts = segments.get("counts") or {}

    # 4. 术语候选 + 掩码 + 批次清单
    terms = []
    if segs:
        rc, out, err = run([py, os.path.join(HERE, "glossary.py"), "extract",
                            "--segments", seg_path, "--out", os.path.join(W, "terms.json"),
                            "--top", str(a.top)])
        if rc != 0:
            failures.append("glossary extract: " + first_error(err))
        terms = load_json(os.path.join(W, "terms.json"), []) or []
        rc, out, err = run([py, os.path.join(HERE, "mask.py"), "mask",
                            "--segments", seg_path, "--out", os.path.join(W, "masked.json")])
        if rc != 0:
            failures.append("mask: " + first_error(err))
        rc, out, err = run([py, os.path.join(HERE, "batch.py"), "--segments", seg_path,
                            "--masked", os.path.join(W, "masked.json"), "--list"])
        batch_out = out
        if rc != 0:
            failures.append("batch --list: " + first_error(err))
    else:
        batch_out = ""

    # 5. task.md 指定术语 → glossary.json（已存在则不覆盖，模型可继续加领域术语和 exceptions）
    parsed = parse_task_glossary(task_md)
    glossary_path = os.path.join(W, "glossary.json")
    if parsed and not os.path.isfile(glossary_path):
        save_json(glossary_path, parsed)
    glossary = load_json(glossary_path, None)

    # 6. 写能自动填的契约字段
    md_name = md_name_from(task_md, probe.get("files") or [], a.md_name)
    rp = os.path.join(O, "result.json")
    r = load_json(rp, None)
    if not isinstance(r, dict):
        r = {"case_id": probe.get("case_id")}
    plan = []
    for f in fields:
        name, t = f["name"], f.get("type")
        if name == "case_id":
            plan.append((name, t, "已写" if r.get("case_id") else "待写",
                         str(r.get("case_id")) if r.get("case_id") else "probe 没找到 case_id，用 result_tool.py set 补"))
            continue
        key = classify(f)
        if key == "md":
            r[name] = md_name
            plan.append((name, t, "已写", "路径 %s（文件由 r03_finish.py 生成并交付）" % md_name))
        elif key == "md-inline":
            plan.append((name, t, "待写", "契约要求内联译文内容，不写路径；模型写入或改契约理解"))
        elif key == "glossary":
            if isinstance(glossary, list) and glossary:
                note = "task.md 指定译名" if parsed and not os.path.isfile(glossary_path) else "文件内容（模型可继续加领域术语和 exceptions）"
                r[name] = "glossary.json" if t == "string" else glossary
                plan.append((name, t, "已写", "%d 条（%s）" % (len(glossary), note)))
            else:
                plan.append((name, t, "待写", "写 $W/glossary.json（task 指定译名 + 领域术语）后 result_tool.py set %s --file" % name))
        elif key == "align":
            plan.append((name, t, "待写", "由 r03_finish.py 自动写入（assemble 输出的段级对齐）"))
        elif key == "checks":
            plan.append((name, t, "待写", "由 r03_finish.py 自动写入（trans_check+unmask 报告）"))
        elif key == "uncertainty":
            plan.append((name, t, "待写", "骨架已占位 {}；按材料实际情况用 result_tool.py set 补条目（--file JSON）"))
        elif key == "system":
            plan.append((name, t, "待写", "由 r03_finish.py 按契约字段判定"))
        else:
            plan.append((name, t, "待写", "需要你按 task.md 写（quote/证据必须逐字来自原文）"))
    if not fields:
        r.setdefault("translation", md_name)
    if segs:
        r["scope"] = build_scope(segs, read_units(units_path), sources, sid)
    if r.get("status") in (None, "", "partial") and (not r.get("status_reason") or
                                                     str(r.get("status_reason", "")).startswith(("骨架", MARK))):
        r["status"] = "partial"
        r["status_reason"] = MARK + " 分段、术语候选、掩码与批次已就绪，待分批翻译并运行 r03_finish.py"
    save_json(rp, r)

    # 7. stdout 摘要
    print("== 契约字段（%s，%d 个）：名称 / 类型 / 状态 / 去向 ==" % (contract.get("where") or "未找到契约", len(fields)))
    for name, t, st, how in plan:
        print("  %-18s %-8s %-4s %s" % (name, t or "?", st, how))
    if not fields:
        print("  !! 没找到 output_contract：读 task.md 的输出要求，用 result_tool.py set 写字段")
    if segs:
        refs = counts.get("references_kept") or 0
        print("== 分段与批次 ==")
        print("  原文来源：%s（%s）→ %d 段（待译 %d，参考文献 %d 段保留原文），%d 批，%d 批超词数上限" % (
            sid, (sources and next((s.get("file") for s in sources if s.get("source_id") == sid), "")) or "?",
            counts.get("segments", 0), counts.get("translatable", 0), refs,
            counts.get("batches", 0), counts.get("oversize_batches", 0)))
        print(batch_out.rstrip())
        masked = load_json(os.path.join(W, "masked.json"), {}) or {}
        mapping = masked.get("map") or {}
        cats = mask_categories(mapping)
        print("== 掩码统计 ==")
        print("  %d 个占位符：引用 %d、公式 %d、链接 %d、其他 %d（翻译时占位符原样放在译文对应位置，"
              "还原时放回原文）" % (len(mapping), cats["citation"], cats["formula"], cats["link"], cats["other"]))
        print("== 术语 ==")
        print("  task.md 指定译名 %d 条%s；候选 %d 条（挑出现 ≥2 次的领域术语，一般 10–25 条，"
              "连同 task 指定译名写进 $W/glossary.json）" % (
            len(parsed), "，已写进 $W/glossary.json" if parsed else "",
            len(terms)))
        for term in terms[:12]:
            abbr = "（缩写 %s）" % term["abbr"] if term.get("abbr") else ""
            print("    - %-28s %d 次%s" % (term["src"][:28], term.get("count", 0), abbr))
        if parsed:
            for term in parsed:
                print("    + %-28s → %s（task 指定，必须照用）" % (term["src"][:28], term["tgt"]))
    else:
        print("!! segment 没有产出：检查 --source/--sections，或按 SKILL.md 的异常处置记录 material_missing")
    for fl in failures:
        print("!! 工具失败：%s" % fl)
    if not failures:
        print("下一步：1) 挑术语写 $W/glossary.json 并 result_tool.py set glossary --file；"
              "2) python3 $S/batch.py --segments $W/segments.json --masked $W/masked.json "
              "--glossary $W/glossary.json --batch B01 逐批翻译；3) python3 $S/r03_finish.py")


def read_units(path):
    units = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        units.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return units


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
