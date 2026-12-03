# r10 字段字典（notes.json / paper_card / result.json）

笔记的机读版是 `notes.json`；人读版 `notes.md` 由它渲染（render_notes.py），两者同源。result.json 里是笔记的精简视图（只含契约字段），完整字段在 notes.json / notes.md。

## 锚点（anchors 里的每条证据）

```json
{"source_id": "S1", "unit_id": "S1-u12", "page": null, "paragraph_id": null,
 "quote": "原文逐字一句", "locator": "§2 ¶2 · R02 · 第23行", "section": "2. Observed handoff patterns"}
```

- 手写只需 `unit_id` + `quote`（PDF/JATS 来源也可写 `page` / `paragraph_id`）；`locator` 和 `section` 由 r10_finish（locate_anchors.py）自动补。
- `quote` 必须逐字出现在 unit_id 所指单元里。表格结果复制对应那一行（含行首单元格），locator 会精确到“Table 1 行「Usual workflow」”。
- locator 格式：章节号或节名、节内第几段（¶，只数正文段）、论文自带段落编号（R02、[1]）、表格行、页码（p.5，PDF）或源文件行号（第23行，Markdown/TeX）或段落 ID（段落 a2，JATS）。

## notes.json 顶层键

| 键 | 类型 | 说明 |
|---|---|---|
| `paper_card` | object | 可跨论文比较的研究卡片，字段见下 |
| `section_notes` | array | 按论文节序的笔记，一节一条，见下 |
| `findings` | array | 带成立条件的发现 |
| `knowledge_points` | array | 可检索知识点 |
| `limitations` | array | 局限（提出者、证据、影响） |
| `unreported_items` | array | 原文未报告的信息 |
| `conflicts` | array | 材料内的口径冲突 |
| （其他） | — | 契约点名的其他键（名称以契约为准） |

## paper_card 字段

基础字段：`research_question`（研究问题）、`data`（数据/样本）、`methods`（方法与条件）、`key_findings`（主要发现）、`limitations`（局限）、`conclusion`（结论）。

task.md 提到以下说法时，骨架自动加同名字段：`setting`（场景）、`sample`（样本）、`comparison`（比较方案）、`metrics`（指标）、`time_window`（观测窗口）、`scope`（适用范围）。

每个字段的写法：

```json
"data": {"value": "…", "status": "reported|not_reported|unclear", "anchors": [锚点],
         "reviewer_notes": "读者判断（可选）", "reviewer_anchors": [锚点]}
```

- `status: reported` 必须有 anchors；`not_reported` 表示原文没有；`unclear` 表示不明确。
- `value` 写文字；数字连同分母、时间窗、对照、样本一起写。
- `reviewer_notes` 是读者判断，渲染为“需人工确认”行，并进 uncertainty.needs_confirmation。

## section_notes 条目

```json
{"sec_id": "sec-4", "title": "2. Observed handoff patterns",
 "purpose": "本节回答什么", "question": "task.md 点名的说法（可选）",
 "main_observation": "主要观察（可选）",
 "points": [{"text": "要点（保留数字和单位）", "attribution": "this_study|cited_work",
             "conditions": "分母/时间窗/对照", "anchors": [锚点]}],
 "transition": "与前后节的承接"}
```

- `sec_id` 来自骨架（00_skeleton.json），标题和顺序照章节树，不套 IMRaD。
- 章节层除 points 外的键（purpose、question、transition 等）都会渲染进 notes.md；`*_anchors`（如 `purpose_anchors`）同样被核对。
- `attribution` 取值 `this_study`（本文）或 `cited_work`（引用他人）。

## findings / knowledge_points / limitations

```json
"findings": [{"finding": "…", "conditions": "成立条件", "denominator": "分母（可选）", "anchors": [锚点]}]
"knowledge_points": [{"term": "…", "aliases": ["缩写/同义"], "definition": "…", "scope": "适用限制", "anchors": [锚点]}]
"limitations": [{"limitation": "…", "proposed_by": "作者自述|读者判断", "basis": "依据", "impact": "影响", "anchors": [锚点]}]
```

- finding 必须有 conditions（成立条件）；缺了报 warn。
- knowledge_point 用稳定术语，aliases 收缩写和同义表述，scope 写适用限制。
- limitation 的 `proposed_by` 区分作者自述与读者判断（见 rules.md 第 4 条）；读者判断进 uncertainty.needs_confirmation。

## unreported_items / conflicts

```json
"unreported_items": [{"item": "随访结束后的去向", "where": "§3.2"}]
"conflicts": [{"note": "摘要 12 个分馆 vs 分析 10 个", "anchors": [锚点, 锚点]}]
```

两者会汇总进 result.json 的 uncertainty（not_reported / conflicts）。

## result.json（交付后根级字段）

| 字段 | 说明 |
|---|---|
| `case_id` | 沿用输入 case.json 的 case_id |
| 契约字段 | output_contract 点名的全部字段；notes.json 同名键的精简视图（每条证据只留 locator、unit_id、页码和 ≤160 字符短引；超预算逐级再压） |
| 笔记路径字段 | 契约里类型为 string 且说明含“路径/文件/Markdown”的字段（如 `notes`）写 `"notes.md"` |
| `status` | success / partial / unknown / refused |
| `status_reason` | 状态原因 |
| `uncertainty` | 按类别：material_missing、not_reported、conflicts、tool_failures、budget_incomplete、needs_confirmation |
| `evidence` | 顶层证据（如有） |
| `verification` | 精简的核对汇总（必填字段、契约覆盖、audit_notes、verify_quotes 各检查是否通过） |
| `audit_file` | `"audit.json"` |

- 大小必须 < 40 KB（默认契约字段预算 30 KB，超出逐级压缩；完整内容见 notes.md / notes.json）。
- 审计类字段（provenance、self_check、change_log、artifacts、human_confirm）由 finalize 移到 `audit.json`；`self_check` 里有各检查脚本的 ok、counts 和前几条问题。

## 工作区文件（$CASE_WORK_DIR）

| 文件 | 谁写 | 说明 |
|---|---|---|
| `probe.json` | probe.py | 输入盘点、output_contract、工具探测 |
| `units.jsonl` | source_index.py | 原文单元（unit_id、source_id、kind、page、loc、order、text），引用的来源 |
| `outline.json` | r10_prepare.py | 论文章节树（sec_id、title、level、parent、unit_ids、n_paragraphs、pages、figures_tables） |
| `parts/00_skeleton.json` | r10_prepare.py | 笔记骨架（卡片字段、空章节、契约键） |
| `parts/NN_*.json` | 模型 | 笔记分块，按文件名顺序拼装 |
| `notes.json` / `notes.md` | r10_finish.py | 拼装、定位、渲染后的笔记 |
| `checks/*.json` | 各检查脚本 | audit_notes、verify_quotes 的报告 |
