#!/usr/bin/env python3
"""r14 第 1 步：probe + source_index 合并成一条命令，完成案例盘点、原文索引与契约字段预填。

用法：
  python3 r14_prepare.py [--input /input] [--work /app/work] [--output /app/output] [--source X.json]

做的事：
1. 跑 common/probe.py：识别 output_contract、写 result.json 骨架、记录输入哈希与工具；
2. 跑 common/source_index.py：生成 $WORK/units.jsonl（带 unit_id/段落/章节定位）与 $WORK/sources.json；
3. 把能自动填的契约字段写进 result.json：case_id、publication_metadata（取自输入材料的题名/作者/
   年份/版本，或 --source 指定的 source.json），并同步生成 $WORK/source.json（np_check/np_export 用）；
   材料没有的字段（如 DOI）填 null，并在 uncertainty 记 not_reported，不编造。
stdout：
  - 契约字段清单：名称 / 类型 / 去向 / 已写或待写；
  - 输入文献摘要：来源文件、段落/表格/标题计数、表格行数；
  - 每篇文献可提炼的候选断言数提示（启发式，按段落与表格行数估计）。
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def env_dir(name, default):
    return os.environ.get(name) or default


def find_common(*names):
    """common/ 脚本在仓库里是 <root>/common/，打包后是 scripts/common/。"""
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


def atomic(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def is_empty(value):
    return value is None or value == "" or value == [] or value == {}


def run_script(path, args, timeout=600):
    """跑一个子脚本，透传其 stdout，失败时把 stderr 打出来。"""
    cmd = [sys.executable, path] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.returncode != 0 and proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc


def find_paper(input_dir):
    """在输入目录里找第一篇像论文的 JSON（顶层有 title 和 authors），返回 (元数据, 相对路径)。"""
    if not os.path.isdir(input_dir):
        return None, None
    for name in sorted(os.listdir(input_dir)):
        if not name.lower().endswith(".json") or name in ("case.json",):
            continue
        path = os.path.join(input_dir, name)
        obj = load_json(path)
        if not isinstance(obj, dict) or not isinstance(obj.get("title"), str):
            continue
        if not isinstance(obj.get("authors"), list):
            continue
        meta = {"source_id": obj.get("source_id") or os.path.splitext(name)[0],
                "title": obj["title"], "authors": obj["authors"],
                "year": obj.get("year"), "version": obj.get("version"),
                "language": obj.get("language"), "doi": obj.get("doi"), "url": obj.get("url")}
        return meta, name
    return None, None


def match_source_file(sources, basename, sha256):
    """sources.json 里与该论文文件对应的来源记录（source_index 指定的 source_id）。"""
    for entry in sources:
        if basename and os.path.basename(str(entry.get("file") or "")) == basename:
            return entry
    for entry in sources:
        if sha256 and entry.get("sha256") == sha256:
            return entry
    return None


def build_source_record(meta, probe, sources, paper_path):
    """source.json / publication_metadata 共用的一条来源记录。"""
    hashes = (probe or {}).get("input_hashes") or {}
    sha = hashes.get(paper_path) if paper_path else None
    matched = match_source_file(sources, os.path.basename(paper_path) if paper_path else None, sha)
    record = {
        "source_id": (matched or {}).get("source_id") or meta.get("source_id"),
        "document_id": meta.get("source_id"),
        "doi": meta.get("doi"),
        "title": meta.get("title"),
        "authors": meta.get("authors"),
        "year": meta.get("year"),
        "version": meta.get("version"),
        "language": meta.get("language"),
        "url": meta.get("url"),
        "sha256": sha or (matched or {}).get("sha256"),
    }
    for key in ("language", "url", "sha256", "version", "year"):
        if record.get(key) is None:
            record.pop(key, None)
    if record.get("sha256") and not record.get("doi"):
        record["local_urn"] = "urn:local:doc:" + record["sha256"]
    return record


def read_source_file(path):
    rows = load_json(path)
    if isinstance(rows, list):
        rows = [row for row in rows if isinstance(row, dict)]
        if not rows:
            return None, []
        return rows[0], rows[1:]
    return (rows if isinstance(rows, dict) else None), []


def table_rows(units):
    """用 np_check 的解析逻辑统计表格行数（复用同一套解析，口径一致）。"""
    sys.path.insert(0, HERE)
    try:
        import np_check  # 同一目录
    except Exception:
        return 0
    total = 0
    previous = {}
    for unit in units:
        text = unit.get("text") or ""
        source = unit.get("source_id")
        for table in np_check.parse_tables(text, previous.get(source, "")):
            total += len(table.get("rows") or [])
        previous[source] = text
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=env_dir("CASE_INPUT_DIR", "/input"))
    ap.add_argument("--work", default=env_dir("CASE_WORK_DIR", "/app/work"))
    ap.add_argument("--output", default=env_dir("CASE_OUTPUT_DIR", "/app/output"))
    ap.add_argument("--source", help="可选：现成的 source.json（跳过输入材料自动识别）")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.output, exist_ok=True)

    probe_py = find_common("probe.py")
    index_py = find_common("source_index.py")
    if not probe_py or not index_py:
        print("找不到 common/probe.py 或 common/source_index.py", file=sys.stderr)
        return 1

    t0 = time.time()
    print("== 1. probe（盘点输入、output_contract、result.json 骨架）==")
    run_script(probe_py, ["--input", a.input, "--work", a.work, "--output", a.output])
    print()
    print("== 2. source_index（切分原文单元）==")
    run_script(index_py, ["--input", a.input, "--out", os.path.join(a.work, "units.jsonl"),
                          "--sources", os.path.join(a.work, "sources.json")])
    print()

    probe = load_json(os.path.join(a.work, "probe.json")) or {}
    sources = load_json(os.path.join(a.work, "sources.json"))
    sources = sources if isinstance(sources, list) else []
    units_path = os.path.join(a.work, "units.jsonl")
    units = []
    try:
        with open(units_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    units.append(json.loads(line))
    except OSError:
        units = []

    result_path = os.path.join(a.output, "result.json")
    result = load_json(result_path)
    if not isinstance(result, dict):
        result = {}

    contract = (probe.get("contract") or {}).get("fields") or []
    if not contract:
        print("!! probe 没找到 output_contract：契约字段清单为空，请读 task.md 后用 result_tool.py set 补写")
        contract = []

    # ---- 来源元数据：--source 优先，其次输入材料自动识别 ----
    record = None
    paper_path = None
    note_doi = None
    if a.source:
        record, extra = read_source_file(a.source)
        if record and extra:
            print("source.json 有 %d 条来源，publication_metadata 取第一条（%s），其余 %d 条请手工并入"
                  % (len(extra) + 1, record.get("source_id"), len(extra)))
        elif record:
            paper_path = os.path.basename(a.source)
    else:
        meta, paper_path = find_paper(a.input)
        if meta:
            record = build_source_record(meta, probe, sources, paper_path)
            if record.get("doi") is None:
                note_doi = ("输入材料 %s 未提供论文 DOI 与外部 URL；导出用本地 URN %s"
                            % (paper_path, record.get("local_urn") or "urn:local:doc:<sha256>"))
    if record and a.source:
        # --source 给的记录也补 local_urn（np_export 无 DOI 时回退用它）
        if not record.get("doi") and record.get("sha256") and not record.get("local_urn"):
            record["local_urn"] = "urn:local:doc:" + record["sha256"]
        if record.get("doi") is None:
            note_doi = ("输入材料未提供论文 DOI；导出用本地 URN %s"
                        % (record.get("local_urn") or "urn:local:doc:<sha256>"))

    # ---- 写 source.json（np_check / np_export 用）----
    if record and not os.path.isfile(os.path.join(a.work, "source.json")):
        atomic(os.path.join(a.work, "source.json"), record)
        print("已生成 $WORK/source.json（source_id=%s）" % record.get("source_id"))
    elif record:
        print("$WORK/source.json 已存在，未覆盖（如需更新请改后重跑）")

    # ---- 自动填契约字段 ----
    if record:
        result["publication_metadata"] = record
    cid = probe.get("case_id")
    if cid:
        result["case_id"] = cid
    if note_doi:
        unc = result.get("uncertainty")
        if not isinstance(unc, dict):
            unc = {}
        unc.setdefault("not_reported", [])
        if not any(isinstance(x, dict) and x.get("note") == note_doi for x in unc["not_reported"]):
            unc["not_reported"].append({"note": note_doi, "where": paper_path or "input"})
        result["uncertainty"] = unc
    atomic(result_path, result)

    # ---- 契约字段清单 ----
    print("== 3. 契约字段（去向：result.json 根级）==")
    for field in contract:
        name = field.get("name") or "?"
        ftype = field.get("type") or "?"
        required = "必填" if field.get("required", True) else "可选"
        if name in ("case_id", "publication_metadata") and not is_empty(result.get(name)):
            state = "已写"
        elif name in result and not is_empty(result.get(name)):
            state = "已写"
        else:
            state = "待写"
        if state == "待写" and name == "status":
            state = "待写（r14_finish.py 按契约判定）"
        print("  %-22s %-8s %-4s %s" % (name, ftype, required, state))
    print()

    # ---- 输入文献摘要与候选断言提示 ----
    print("== 4. 输入文献摘要与候选断言提示 ==")
    task_like = {os.path.basename(str(p)) for p in (probe.get("task_md"), probe.get("case_json")) if p}
    task_like |= {"task.md", "task", "instructions.md", "case.json"}
    by_source = {}
    for unit in units:
        source = unit.get("source_id") or "?"
        by_source.setdefault(source, []).append(unit)
    order = [entry.get("source_id") for entry in sources]
    for key in sorted(by_source, key=lambda k: order.index(k) if k in order else len(order)):
        group = by_source[key]
        kinds = {}
        for unit in group:
            kinds[unit.get("kind") or "other"] = kinds.get(unit.get("kind") or "other", 0) + 1
        rows = table_rows(group)
        paragraphs = kinds.get("paragraph", 0)
        file_info = next((s for s in sources if s.get("source_id") == key), {})
        file_name = file_info.get("file") or "?"
        kind_str = "、".join("%s %d" % (kind, count) for kind, count in sorted(kinds.items()))
        base = max(paragraphs, 1)
        hint_min, hint_max = base, 3 * (base + rows)
        print("  %s  %s" % (key, file_name))
        print("      原文单元 %d：%s（表格行 %d）" % (len(group), kind_str or "无", rows))
        if os.path.basename(str(file_name)) in task_like or not paragraphs:
            print("      任务/案例说明文件，不是候选论文来源")
        else:
            print("      候选断言提示（启发式）：约 %d–%d 条；先按每个结果段 1–2 条起步，逐句拆分并列/对比"
                  % (hint_min, hint_max))
    if not by_source:
        print("  （units.jsonl 为空：检查输入目录）")
    print()
    show_units = find_common("show_units.py")
    print("== 5. 下一步 ==")
    print("  1) 读 task.md 全文与契约字段说明；")
    print("  2) 逐篇提炼断言：%s --section Results 读原文，" % (show_units or "python3 $S/common/show_units.py"))
    print("     断言追加到 $WORK/assertions.jsonl（字段见 references/schema.md），")
    print("     无依据候选写 $WORK/rejected.jsonl；")
    print("  3) %s/r14_finish.py 校验、导出、封存。" % HERE)
    print("用时 %.1f 秒" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
