#!/usr/bin/env python3
"""把 notes.json 渲染成人读版 notes.md（论文卡片表、按章节要点、发现清单、知识点表、证据索引），保证两者内容同源。

用法：python3 render_notes.py --notes notes.json --out notes.md [--outline outline.json] [--title "论文题名"]
- 证据先用 locate_anchors.py 补上 locator，显示为 [§2 ¶2 · R02 · 第23行]、[§2 · Table 1 行「Usual workflow」 · 第29行]、
  [§3.2 ¶1 · p.5]；没有 locator 时退回 [p.5 · S1-p5-b3] 或 [S1 · 段落 ID]。
- 章节笔记里除 points 外的键（如 purpose 本节作用、transition 承接）、发现和知识点里的额外键（如 scope 适用范围）
  都会渲染出来，不丢字段；文末“证据索引”逐条列出位置和逐字短引，读者不需要 units.jsonl 就能回查原文。
状态显示为 已报告 / 未报告 / 不明确。
"""
import argparse
import json
import os
import re
import sys

STATUS = {"reported": "已报告", "not_reported": "未报告", "unclear": "不明确"}
CARD = [("research_question", "研究问题"), ("data", "数据/样本"), ("methods", "方法与条件"),
        ("key_findings", "主要发现"), ("limitations", "局限"), ("conclusion", "结论")]
ATTR = {"this_study": "本文", "cited_work": "引用他人"}
OPTIONAL_SECTIONS = {"conflicts": "材料内的口径冲突", "unreported_items": "论文未报告的信息"}
KNOWN_KEYS = {"paper_card", "section_notes", "findings", "knowledge_points", *OPTIONAL_SECTIONS}
ANCHOR_FIELDS = {"source_id", "unit_id", "page", "paragraph_id", "quote", "locator", "section"}
LABELS = {
    # 章节层
    "purpose": "本节作用", "role": "本节作用", "question": "本节问题", "question_addressed": "本节问题",
    "summary": "本节提要", "main_observation": "主要观察", "observations": "主要观察",
    "transition": "承接", "connection": "承接", "relation_to_adjacent": "承接", "bridge": "承接",
    "link_prev": "承接上节", "link_next": "引出下节",
    # 论文卡片的常见扩展字段（task.md 要求“场景、比较方案、观测窗口”等时用）
    "setting": "场景", "sample": "样本", "comparison": "比较方案", "metrics": "指标", "time_window": "观测窗口",
    "results": "结果", "design": "研究设计", "population": "人群/对象", "intervention": "干预",
    # 条目层
    "scope": "适用范围", "applicability": "适用范围", "limits": "限制", "limitation": "局限",
    "category": "类别", "type": "类型", "source": "来源", "notes": "备注", "impact": "影响",
    "proposed_by": "提出者", "raised_by": "提出者", "basis": "依据", "direction": "方向",
    "denominator": "分母", "metric": "指标", "value": "内容", "description": "说明", "item": "事项",
    "reason": "原因", "where": "位置",
    # 顶层
    "limitations": "局限（提出者、证据与影响）", "uncertainty": "不确定事项", "not_reported": "未报告",
    "cannot_determine": "无法判断", "needs_confirmation": "需人工确认", "human_confirm": "需人工确认",
}
SKIP_ITEM_KEYS = {"id", "point_id", "sec_id"}
TRANSITION_LABELS = {"承接", "承接上节", "引出下节"}


def label(key):
    return LABELS.get(key, key)


def is_anchor(value):
    return (isinstance(value, dict) and isinstance(value.get("quote"), str)
            and any(value.get(k) is not None for k in ("unit_id", "page", "paragraph_id", "locator")))


def is_anchor_list(value):
    return isinstance(value, list) and bool(value) and all(is_anchor(x) for x in value)


def is_anchor_key(key, value):
    return key == "anchors" or key.endswith("_anchors") or is_anchor_list(value)


def anchor(a):
    if not isinstance(a, dict):
        return ""
    if a.get("locator"):
        return "[%s]" % a["locator"]
    parts = []
    if a.get("page") is not None:
        parts.append("p.%s" % a["page"])
    loc = a.get("unit_id") or (("%s · %s" % (a.get("source_id"), a["paragraph_id"])) if a.get("paragraph_id") else None)
    if loc:
        parts.append(str(loc))
    return "[%s]" % " · ".join(parts) if parts else ""


def anchors(lst):
    return " ".join(dict.fromkeys(filter(None, (anchor(a) for a in (lst or [])))))


def all_anchors(value):
    if is_anchor(value):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from all_anchors(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_anchors(item)


def cell(v):
    if v is None:
        return "—"
    if isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    return str(v).replace("|", "\\|").replace("\n", " ")


def text_of(value):
    """把条目里的文字部分（不含证据）压成一行，未转义；放进表格或列表前再套 cell()。"""
    if isinstance(value, dict):
        parts = [(k, v) for k, v in value.items()
                 if not is_anchor_key(k, v) and k not in SKIP_ITEM_KEYS and v not in (None, "", [], {})]
        if len(parts) == 1:
            return text_of(parts[0][1])
        return join_parts("%s：%s" % (label(k), text_of(v)) for k, v in parts)
    if isinstance(value, list):
        return join_parts(text_of(x) for x in value if x not in (None, "", [], {}))
    return "—" if value is None else str(value)


def join_parts(parts):
    out = ""
    for part in parts:
        part = part.strip()
        if out:
            out += " " if out[-1] in "。；;！!？?." else "；"
        out += part
    return out


def item_line(item):
    if isinstance(item, dict):
        return ("%s %s" % (cell(text_of(item)), anchors(all_anchors(item)))).rstrip()
    return cell(item)


def extra_keys(items, known):
    keys = []
    for item in items:
        if isinstance(item, dict):
            for k, v in item.items():
                if k not in known and k not in SKIP_ITEM_KEYS and not is_anchor_key(k, v) and k not in keys:
                    keys.append(k)
    return keys


def render_extra(value, depth=0, key=None):
    if isinstance(value, dict) and value.keys() <= ANCHOR_FIELDS:
        value = anchor(value) or value
    prefix = "  " * depth + ("- " + cell(label(key)) if key else "-")
    if isinstance(value, (dict, list)) and value:
        if key is not None:
            yield prefix
            depth += 1
        items = value.items() if isinstance(value, dict) else (("", item) for item in value)
        seen = set()
        for name, item in items:
            if not name and isinstance(item, dict) and item.keys() <= ANCHOR_FIELDS:
                location = anchor(item)
                if location and location in seen:
                    continue
                seen.add(location)
            yield from render_extra(item, depth, name)
    else:
        yield prefix + (" · " if key else " ") + cell(value)


def render_value(value):
    """未登记的顶层键：条目列表一条一行（文字 + 出处）；按类别分组的字典逐组列出；其余按层级展开。"""
    if isinstance(value, list) and value and all(isinstance(x, dict) for x in value) and not is_anchor_list(value):
        return ["- " + item_line(x) for x in value]
    if isinstance(value, dict) and value and all(isinstance(v, list) for v in value.values()):
        out = []
        for k, v in value.items():
            out += ["### %s" % cell(label(k)), ""] + (render_value(v) if v else ["- （无）"]) + [""]
        return out
    return list(render_extra(value))


def natural_key(text):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(text or ""))]


def evidence_index(notes):
    rows = {}
    for a in all_anchors(notes):
        key = (anchor(a), a.get("quote"))
        if key not in rows:
            rows[key] = a
    lines = ["## 证据索引", "",
             "笔记中出现的每个出处及其逐字短引。位置格式：章节号或节名、节内第几段（¶）、论文自带编号、表格行、页码或源文件行号。", "",
             "| 位置 | 原文短引 | 单元 |", "|---|---|---|"]
    for (where, quote), a in sorted(rows.items(), key=lambda kv: (natural_key(kv[1].get("unit_id")), kv[0][0])):
        lines.append("| %s | %s | %s |" % (cell(where.strip("[]")), cell(quote), cell(a.get("unit_id") or a.get("paragraph_id"))))
    return lines + [""] if rows else []


def read_notes(path):
    with open(path, "rb") as handle:
        data = handle.read()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return json.loads(text.lstrip("\ufeff"))


def render_section(s):
    L = ["### %s" % (s.get("title") or s.get("sec_id"))]
    before, after = [], []
    for k, v in s.items():
        if k in ("sec_id", "title", "points") or is_anchor_key(k, v) or v in (None, "", [], {}):
            continue
        own = s.get(k + "_anchors") or (all_anchors(v) if isinstance(v, (dict, list)) else None)
        line = ("- **%s**：%s %s" % (cell(label(k)), cell(text_of(v)), anchors(own))).rstrip()
        (after if label(k) in TRANSITION_LABELS else before).append(line)
    if s.get("anchors"):
        before.append("- 本节出处：%s" % anchors(s["anchors"]))
    L += before
    for p in s.get("points") or []:
        if not isinstance(p, dict):
            L.append("- %s" % cell(p))
            continue
        cond = "（条件：%s）" % p["conditions"] if p.get("conditions") else ""
        who = ATTR.get(p.get("attribution"), "")
        extra = ["%s：%s" % (label(k), cell(text_of(v))) for k, v in p.items()
                 if k not in ("text", "attribution", "conditions") and k not in SKIP_ITEM_KEYS
                 and not is_anchor_key(k, v) and v not in (None, "", [], {})]
        L.append(("- %s%s%s%s %s" % ("【%s】" % who if who else "", p.get("text", ""), cond,
                                    "（%s）" % "；".join(extra) if extra else "",
                                    anchors(all_anchors({k: v for k, v in p.items() if is_anchor_key(k, v)})))).rstrip())
    L += after
    L.append("")
    return L


def render_table(title, items, columns, known):
    """columns: [(键, 表头)]；known 之外的键自动加列，出处列汇总条目里所有证据。"""
    extras = extra_keys(items, known)
    heads = ["#"] + [h for _, h in columns] + [label(k) for k in extras] + ["出处"]
    L = ["## %s" % title, "", "| %s |" % " | ".join(heads), "|%s" % ("---|" * len(heads))]
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            item = {columns[0][0]: item}
        values = []
        for k, _ in columns:
            v = item.get(k)
            values.append(cell(", ".join(map(str, v)) if isinstance(v, list) and all(isinstance(x, str) for x in v)
                               else (None if v in (None, "", []) else v)))
        values += [cell(text_of(item.get(k)) if item.get(k) not in (None, "", [], {}) else None) for k in extras]
        values.append(anchors(all_anchors({k: v for k, v in item.items() if is_anchor_key(k, v)})))
        L.append("| %d | %s |" % (i, " | ".join(values)))
    return L + [""]


def render(n, title="", index=True):
    """notes 字典 → notes.md 的行列表。"""
    L = ["# 论文笔记%s" % ("：" + title if title else ""), ""]
    card = n.get("paper_card") or {}
    L += ["## 论文卡片", "", "| 字段 | 状态 | 内容 | 出处 |", "|---|---|---|---|"]
    labels = dict(CARD)
    for k in dict.fromkeys([*labels, *card]):
        name = cell(labels.get(k, label(k)))
        f = card.get(k)
        if not isinstance(f, dict) or not f.keys() & {"value", "status", "anchors", "reviewer_notes"}:
            f = {"value": f}
        value = f.get("value")
        L.append("| %s | %s | %s | %s |" % (name, STATUS.get(f.get("status"), cell(f.get("status"))),
                                           cell(text_of(value) if isinstance(value, (dict, list)) and value else value),
                                           anchors(f.get("anchors"))))
        if f.get("reviewer_notes"):
            basis = anchors(f.get("reviewer_anchors")) or f.get("reviewer_basis") or "笔记者判断（无原文出处）"
            L.append("| %s（笔记者判断） | 需人工确认 | %s | %s |" % (
                name, cell(f.get("reviewer_notes")), cell(basis)))
    L.append("")
    L += ["## 按章节笔记", ""]
    for s in n.get("section_notes") or []:
        L += render_section(s if isinstance(s, dict) else {"title": cell(s)})
    if n.get("findings"):
        L += render_table("主要发现（含成立条件）", n["findings"], [("finding", "发现"), ("conditions", "成立条件")],
                          {"finding", "conditions"})
    if n.get("knowledge_points"):
        L += render_table("知识点", n["knowledge_points"],
                          [("term", "术语"), ("aliases", "别名/缩写"), ("definition", "定义")],
                          {"term", "aliases", "definition"})
    for key, heading in OPTIONAL_SECTIONS.items():
        if n.get(key):
            L += ["## %s" % heading, ""] + ["- %s" % item_line(x) for x in n[key]] + [""]
    for key, value in n.items():
        if key not in KNOWN_KEYS:
            L += ["## %s" % cell(label(key)), "", *render_value(value), ""]
    if index:
        L += evidence_index(n)
    return L


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--notes", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--outline")
    ap.add_argument("--title", default="")
    ap.add_argument("--no-index", action="store_true", help="不输出文末证据索引")
    a = ap.parse_args()
    if not os.path.isfile(a.notes):
        ap.error("找不到输入文件 %s" % a.notes)
    if os.path.abspath(a.out) == os.path.abspath(a.notes):
        ap.error("--out 不能和 --notes 是同一个文件（会覆盖 notes.json），请写到 notes.md")
    n = read_notes(a.notes)
    L = render(n, a.title, not a.no_index)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print("已生成 %s（%d 行）" % (a.out, len(L)))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("运行失败：{}".format(" ".join(str(error).splitlines())), file=sys.stderr)
        raise SystemExit(1)
