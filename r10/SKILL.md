---
name: paper-structured-notes
description: 文献总结与结构化笔记。把一篇真实论文整理成跟论文自身章节和论证顺序对齐的结构化笔记：论文卡片（研究问题、数据、方法与条件、主要发现、局限、结论，每项标明已报告/未报告/不明确）、逐节要点、带成立条件的发现、可检索的知识点（术语、缩写、变量），每条关键笔记都带原文锚点（章节、节内段号、论文自带段落编号、表格行、页码或行号，加逐字短引），笔记文末附证据索引，由脚本核对引文、数字和章节覆盖。用于论文精读笔记、论文卡片、章节摘要、知识点提取、可复核的文献笔记等任务。
metadata:
  version: "0.2.0"
---

# 文献总结与结构化笔记

**原则**：笔记骨架跟论文自己的章节走，不套 IMRaD 模板；每个结论都带上让它成立的条件（人群/样本、分母、时间窗、对照、数据集、实验设置）；每条关键笔记能回到具体页码或段落和原句；论文没写的写"未报告"，不推测；区分"本文结果"和"引用他人"。

## 运行约定（每一步都适用）

- **脚本目录**：下文的 `$S` 指 `/skills/weekly-skill/scripts`。shell 变量不会跨调用保留，所以每次执行命令都以 `S=/skills/weekly-skill/scripts; W=/app/work;` 开头。若该目录不存在，先运行 `ls -d /skills/*/scripts` 找到实际路径，后续命令都换成它。所有脚本都支持 `--help`。
- **目录**：只读 `/input`；草稿和中间文件放 `$W`（`/app/work`）；交付物放 `/app/output`，其中必须有 `result.json`。
- **事实来源**：只依据输入文件。材料里没有的数值、文献、元数据、软件状态一律不补，标成缺失或未报告。
- **task.md 和契约优先**：task.md 指定的文件名、格式、范围、目标规范，以及 case.json 契约里的字段名，优先于本 Skill 的默认做法。**下文命令里 `--field xxx` 的 xxx 和交付文件名都只是默认值**：契约里有含义相同的字段（例如默认 `merge_decisions`、契约 `dedup_decisions`），就把命令里的字段名换成契约的；task.md 要求的文件名（例如 `article.md`、`translation.md`）就用它的。
- **预算**：每个案例 64 次模型请求、900 秒、单次回复 16k token（含思考）。能合并的命令用 `&&` 合成一次调用；长内容分块写成文件，**不要在一次回复里输出整个 JSON 或整篇稿件**；不要整份读取大文件，用 `show_units.py`、`head`、`grep` 只取需要的部分。
- **时间闸门**：随时 `python3 $S/common/clock.py` 查看阶段。≤150 秒必须把第一份真实结果写进 result.json；660 秒后不再扩大范围；780 秒后只修检查报出的 error；840 秒前必须运行 finalize。
- **写结果**用 `python3 $S/common/result_tool.py`：
  - `deliver 文件或目录 ... [--to 子目录] [--field 字段] --desc "说明"`：复制到 `/app/output`、登记为产物，并可同时把 JSON/JSONL 内容写进 result.json 的字段（**交付文件一律用它，不要手工 cp**）
  - `set 字段 --file X.json`、`append 字段 --file X.jsonl`、`merge --file X.json`（字段名用契约里的原名）
  - `note material_missing|not_reported|conflict|tool_failure|budget_incomplete|human_confirm|change "说明" --where "位置"`
  - `status success|partial|unknown|refused --reason "原因"`
- **状态含义**：success＝task.md 要求的全部完成、自检通过、没有影响主要结论的未决项；partial＝有缺项，或主要结果依赖暂定/估测/待人工确认的内容（reason 写清是哪些）；unknown＝材料不足以作出判断；refused＝要求越界或会导致编造（写明理由）。拿不准时用 partial。
- **记录改动**：每做一处实质修改、合并、暂定映射、删除，都用 `note change` 记一条（做了什么、为什么、在哪里），不要只在最后写一句总结。
- **证据格式**（所有引用原文的地方统一用这 5 个键）：`{"source_id": "S1", "unit_id": "S1-p3-b12", "page": 3, "paragraph_id": null, "quote": "原文逐字短引"}`。PDF 来源填 unit_id 和 page；JSON/XML 来源填 paragraph_id，page 写 null（不编页码）。quote 必须从 `units.jsonl` 里**原样复制**（≤300 字符，不跨段、不带行号前缀）。只来自 .bib/.ris 等书目文件、不在 units.jsonl 里的文字，写进 `basis` 文字说明，**不要放进 quote**。
- **看原文**：`python3 $S/common/show_units.py --section 方法` / `--page 3` / `--grep 关键词` / `--from-order 40 --to-order 80`，每行是 `unit_id | 页码 | 类型 | 段落ID | 原文`，可直接复制定位和引文。

## 第 0 步：盘点（第 1–2 次请求）

```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/common/probe.py && cat /input/task.md
```
probe 打印输入文件、output_contract 字段和可用工具，并写好 result.json 骨架。读完 task.md 后列出：要交付哪些东西、**契约字段的准确名称**、目标格式、范围、明确的限制。然后（除非本题流程另有说明）建原文索引：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/source_index.py
```
生成 `/app/work/units.jsonl`（带 unit_id、页码、章节的原文单元）。

## 本题流程

### 1. 建大纲（1 次请求）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/section_tree.py --units $W/units.jsonl --source <论文的 source_id> --out $W/outline.json
```
stdout 是论文真实的章节树（含图表题注所在节）。检查：标题有没有误收图表题注、页眉页脚或长句（超过 15 个词）；漏了标题时用 `show_units.py --grep` 找到它。修正写进 `$W/outline.json` 并 `note change`。

### 2. 先交骨架（150 秒内）
按下面的结构写 `$W/notes.json`（键名必须一致，脚本按它核对）：
```json
{"paper_card": {
   "research_question": {"value": "…", "status": "reported|not_reported|unclear", "anchors": [证据]},
   "data": {…}, "methods": {…}, "key_findings": {…}, "limitations": {…, "reviewer_notes": "笔记者判断，可选"}, "conclusion": {…}},
 "section_notes": [{"sec_id": "sec-2", "title": "2 Methods", "purpose": "本节要回答什么、在全文论证中的作用", "points": [
   {"text": "要点（保留原文数字和单位）", "attribution": "this_study|cited_work", "conditions": "成立条件或 null", "anchors": [证据]}],
   "transition": "与前后节的承接（如：本节的纳入规则解释了第 2 节的两个分母）"}],
 "findings": [{"finding": "…", "conditions": "…", "anchors": [证据]}],
 "knowledge_points": [{"term": "…", "aliases": ["…"], "definition": "…", "anchors": [证据]}],
 "conflicts": [], "unreported_items": []}
```
契约或 task.md 要求的其他字段（如顶层 `limitations`、`question`、`scope`，卡片里的 `setting`、`sample`、`metrics`）直接作为 notes.json 的同名键写入，render_notes 会全部渲染，result.json 由 merge 同步。**骨架里就给 probe 列出的每个契约字段放一个同名键**（数组先放 `[]`），只有 `case_id`、`status`、`uncertainty`（由 result_tool 维护）和笔记文件路径字段（下面命令写入）除外——finalize 发现必填字段为空会把 success 降成 partial。契约要求局限数组（如顶层 `limitations`）时每条写 `{"limitation": "…", "proposed_by": "作者自述|读者判断", "basis": "依据", "impact": "影响", "anchors": [证据]}`。
证据用 5 键格式：`{"source_id": "S1", "unit_id": "S1-p5-b3", "page": 5, "paragraph_id": null, "quote": "原文逐字短引"}`（非 PDF 来源 page 为 null）。
unit_id 离开 units.jsonl 就没人看得懂，所以下面的命令先跑 `locate_anchors.py`：它给每条证据补上 `locator`（如 `§2 ¶2 · R02 · 第23行`、`§2 · Table 1 行「Usual workflow」 · 第29行`、`§3.2 ¶1 · p.5`：章节、节内第几段、论文自带的段落编号、表格行、页码或源文件行号）和 `section`。notes.md 的出处显示 locator，文末附“证据索引”（位置 + 逐字短引），读者拿着原文就能逐条回查。这两个键由脚本生成，不要手写；task.md 要求标“段落号或表格行”时，交付物里的 locator 就是答案。
骨架阶段：paper_card 六个字段先填能从摘要和结论确定的部分，其余 status 写 `unclear`；section_notes 按大纲顺序列出各节、points 先空。然后：
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/locate_anchors.py --notes $W/notes.json --units $W/units.jsonl --outline $W/outline.json && python3 $S/render_notes.py --notes $W/notes.json --out $W/notes.md && \
python3 $S/common/result_tool.py deliver $W/notes.md --desc "人读版笔记" && python3 $S/common/result_tool.py deliver $W/notes.json --desc "机读版笔记" && \
python3 $S/common/result_tool.py merge --file $W/notes.json && python3 $S/common/result_tool.py set notes --text notes.md
```
最后一段把笔记文件路径写进契约字段 `notes`；契约里这个字段叫别的名字就换成契约的名字，契约没有笔记路径字段就去掉这一段。

### 3. 逐节精读（每次 1–2 节，按大纲顺序）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/common/show_units.py --sec-id sec-3 --outline $W/outline.json --max-chars 9000
```
- 每条要点从 show_units 的输出里**复制** unit_id、页码和原文短引。结果写成"发现 + 条件 + 证据"，同时加入 `findings`；表格中的结果落到具体行：quote 复制表格里**对应那一行**的开头（含行首单元格，如 `| Usual workflow | 5 | 83 | 72 |`），locator 才会写成"Table 1 行「Usual workflow」"；整张表或跨行的引文只能定位到表。
- 每节写 `purpose`（本节要回答什么）和 `transition`（和前后节怎么接上，例如"先给结果、第 3 节再交代审计规则"）；task.md 对每节另有要求（如"主要观察""与相邻节的关系"）时，用它的说法作为同级键，render 会原样显示。
- **逐项检查常被漏掉的"未报告"**：随访或观察结束后的情况、样本流失/排除的原因、随机化或分组方式、盲法、资助与利益冲突、数据可得性。原文没写的写进 `unreported_items` 并 `note not_reported`。
- 摘要与正文、正文与表格的口径不同时（如招募人数与分析人数），两者都记进 `conflicts` 并 `note conflict`。
- 局限分清：作者自述的写进 paper_card.limitations（带 quote）；你的判断写进 `reviewer_notes`（不带 quote），并 `note human_confirm`。
- 知识点：术语、缩写（全称）、关键变量及定义，带锚点，同义表述合并为 aliases。
- 每精读完 2–3 节，重跑第 2 步的 render 和 deliver 命令更新交付。

### 4. 核对
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/audit_notes.py --notes $W/notes.json --units $W/units.jsonl --outline $W/outline.json --report $W/checks/audit_notes.json
```
修掉 error（QUOTE_NOT_FOUND、LOCATOR_NOT_FOUND、NUMBER_NOT_IN_ANCHOR、UNANCHORED、FIELD_STATUS_MISSING、UNKNOWN_SECTION）。NUMBER_NOT_IN_ANCHOR 的意思是这条笔记的数字在它的证据里找不到，补上含该数字的那段证据（如招募数在 A01、R01，不在 R02）；"第 3 节""表 1""[1]""§2 ¶2"这类位置编号不算数字，单位写中文（44.5 小时）也不算错。warn 也要处理：SECTION_NOT_COVERED（任一级有正文的节缺笔记，写在父节里也算）补笔记或说明为何不需要；UNANCHORED（要点、发现、知识点没有证据）补证据；FINDING_WITHOUT_CONDITIONS 补条件或写明原文未给出。修完再跑一次第 2 步的整条命令，保证 notes.md、notes.json、result.json 一致。

### 5. result.json
`merge` 已把 notes.json 的各字段写进结果。契约字段名不同（如 `summary`、`card`）时，用 `result_tool.py set <契约字段> --file` 写到契约字段名下。可机器判定的内容（数字、锚点、章节覆盖）和需要人工确认的内容（reviewer_notes、外推）已分开存放。

## 异常处置
| 情况 | 处理 |
|---|---|
| 扫描件、加密、双栏错序 | 先用 `show_units.py --page N` 检查顺序；不可读部分写 material_missing |
| 图表或公式缺失 | 只记录题注和正文中的描述，标 not_reported |
| 超长论文 | 先保证卡片和结果节完整，其余节 `note budget_incomplete` |
| 非中文论文 | 笔记用 task 要求的语言，quote 保留原文 |
| 无标准章节（短讯、综述） | 按论文实际标题建树，不硬造 Methods/Results |

## 常见失分（务必避免）
- 写成一段通读摘要；笔记顺序和论文章节对不上。
- 只给数值，丢掉人群、分母、时间窗、对照等成立条件。
- 出处只写"见方法部分"或只给内部编号（如 S1-u12），读者没法回到原文的段落、表格行和原句。
- 把引言里引用的他人结论当成本文发现；把未报告的细节写成已报告。

## 收尾（最后 3 次请求，780–840 秒之间开始）

1. 核对引文（交付物里含 quote 的 JSON/JSONL 也一并核对）：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/verify_quotes.py --json /app/output/*.json*
```
   `QUOTE_NOT_FOUND` 要么改成原文里真实存在的句子（stdout 给出了最接近的原文），要么删掉该证据并把结论降级；`WRONG_LOCATOR` 改正 unit_id/页码。
2. 封存：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/finalize.py
```
   finalize 会补齐缺失的契约字段、汇总所有检查结果到 `self_check`、登记产物、补渲染预览、写入来源哈希和用时。
3. 最后用两三句话说明：交付了什么、哪些没完成、哪些需要人工确认。
