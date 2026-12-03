---
name: paper-structured-notes
description: 文献总结与结构化笔记。把一篇论文（PDF、Markdown、TXT、JATS/JSON）整理成跟论文节序对齐的笔记：逐节提要与承接、可比较的论文卡片（每项标已报告/未报告/不明确）、带成立条件的发现、可检索知识点、区分作者自述与读者判断的局限；每条关键笔记带逐字锚点和可回查位置。两次调用完成：盘点建大纲、定位渲染核对交付。
metadata:
  version: "0.3.0"
---

# 文献总结与结构化笔记

**第一件事：逐条读 output_contract。** `r10_prepare.py` 打印“契约字段清单”：每个字段的名称、类型、是否必填、由谁填（notes.json 同名键 / 自动写入 / 系统字段）。task.md 点名的说法优先于本 Skill 的默认值。之后每一步只为填满并核验这些字段。

原则：
1. **节序忠实还原**：section_notes 一节一条，标题和顺序照章节树，不套 IMRaD；“先结果后方法”照搬，`transition` 写明前后论证承接关系。
2. **每条结论带逐字锚点与成立条件**：`A = {"unit_id": "S1-u12", "quote": "从原文复制的一句"}`，unit_id 和原句都从脚本输出复制；数字必须连同**分母、独立分析单位（个体/样本/窗口/独立重复）、时间窗、预算与对照**写进 `conditions`。
3. **分学科精读与定量核查**：
   - 数据/ML 类：核对数据集版本、切分、数据泄漏、硬件/批大小/随机种子与调参预算，区分基线原版 vs 复现；多个组件同时改动时指出归因只能到哪一级。
   - 生物医学/人群/试点类：对照纳排标准、招募数 vs 最终分析分母、失访/退出去向、盲法与协变量。
   - 仪器/物理/材料与理论类：记录校准、批次、工况、检测限（区分检测限、观测为零与未提供）；理论工作沿定义、量词、关键引理与反例保留依据。
   - **负结果与退化行单列**：无改善、退化、失败或成本上升的场景保留原值、误差和作者解释，绝不只抄最好结果；区分原文报告值、读者计算值与读图估计值。
4. **三层限制 + 可证伪复验**：区分 `author_acknowledged`（作者自述，带 quote、`proposed_by: "作者自述"`）、`reader_observed`（读者证实缺口，指明查过的段/表、`proposed_by: "读者判断"`，脚本列进 needs_confirmation）与未检验假设；每个影响结论的缺口给出可操作的复验动作（取什么材料 → 查哪项变量/表项 → 怎样判定是否修订哪条结论）。
5. **没写就写未报告**：卡片字段 `status: not_reported`，写进 `unreported_items`；引用他人的结论标 `attribution: "cited_work"`，不把前人结果混作本文发现。

## Budget
64 次请求、900 秒、单次回复 16k token。第 1 次请求跑 prepare；150–200 秒内写卡片分块并 `--draft` 交草稿；之后每次写 2–3 节；最晚 780 秒最终 finish。每个分块 ≤ 6 KB，要点 ≤ 80 字，每条 1–2 个锚点，quote ≤ 150 字符。

## Workflow
`$S=/skills/weekly-skill/scripts`（不存在就 `ls -d /skills/*/scripts`），`W=${CASE_WORK_DIR:-/app/work}`；只读 `/input`，交付物写进 `/app/output`。

**1. 准备（1 次调用）**
```bash
S=/skills/weekly-skill/scripts; python3 $S/r10_prepare.py
```
打印契约字段清单、task.md、章节树（sec_id、段数、字数、行号/页码、图表），论文不长时逐单元打印全文；写骨架 `$W/parts/00_skeleton.json`（卡片含 task.md 点名的维度，空章节按大纲）。检查章节树有没有把题注、页眉当标题。

**2. 写笔记分块**：heredoc 写 `$W/parts/NN_名字.json`，按文件名顺序拼装，后写覆盖先写；section_notes 按 sec_id 合并。顺序：`10_card.json`（卡片、局限、知识点、未报告、冲突）→ 立即 `--draft` → `20_secs.json`、`21_secs.json`…（每个 2–3 节）。
```json
{"paper_card": {"research_question": {"value": "…", "status": "reported|not_reported|unclear", "anchors": [A]},
   "limitations": {"value": "作者自述…", "status": "reported", "anchors": [A], "reviewer_notes": "读者判断…"}},
 "section_notes": [{"sec_id": "sec-4", "title": "2. Observed handoff patterns", "purpose": "本节回答什么", "transition": "承接",
   "points": [{"text": "要点（保留数字和单位）", "attribution": "this_study|cited_work", "conditions": "分母/时间窗/对照", "anchors": [A]}]}],
 "limitations": [{"limitation": "…", "proposed_by": "作者自述|读者判断", "anchors": [A]}]}
```
表格结果复制对应那一行（含行首单元格），位置精确到“Table 1 行「Usual workflow」”。常漏的未报告项：观察结束后的去向、排除原因、分组方式、盲法、资助与利益冲突、数据可得性；口径不同记 conflicts。

**3. 逐节读原文**（prepare 没打印全文或要回看时）
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/show_units.py --sec-id sec-3 --max-chars 9000
```

**4. 收尾（可反复运行）**
```bash
S=/skills/weekly-skill/scripts; python3 $S/r10_finish.py
```
一次完成：拼装 → 补 locator → 渲染 notes.md（含证据索引）→ 核对 → 交付 → 契约字段精简写进 result.json → finalize（verify_quotes）。按 ✗ 改分块再跑。材料问题另记：`python3 $S/common/result_tool.py note material_missing "说明" --where "p.3"`。

## Validation
- finish 打印 `核对（audit_notes）：error 0`、`检查 verify_quotes 通过`；QUOTE_NOT_FOUND、NUMBER_NOT_IN_ANCHOR 为 0。每个有正文的节都有要点（无 SECTION_NOT_COVERED），section_notes 顺序与章节树一致。
- 卡片字段 status 合法、reported 有锚点，task.md 点名的维度都有同名字段（setting、sample、comparison、metrics、time_window、scope…）；finding 都有 conditions；局限都有 proposed_by，读者判断进 needs_confirmation。
- finish 末行 `status=success`；result.json 根级有 case_id、全部契约字段、status、verification、audit_file，< 40 KB；notes.md 存在、文末有“证据索引”。
- 状态：success = 必填契约字段填满且核对通过；材料缺陷记 uncertainty 不降级。partial = 必填缺失 / 工具崩溃 / 没写完；unknown = 材料不足；refused = 越界或会编造。`--draft` 记 partial。

## Failure Modes
| 症状 | 处置 |
|---|---|
| 章节树没有标题，或题注、页眉被当标题 | `show_units.py --grep` 找真实标题；按实际结构写，`note material_missing` 说明 |
| 扫描页 / 无文字层 / 加密 | uncertainty 记页码和原因，仍 success |
| 双栏错序、跨页断段 | `show_units.py --page N` 核对顺序；quote 仍逐字复制单元内的句子 |
| QUOTE_NOT_FOUND / LOCATOR_NOT_FOUND | 从 show_units 输出重抄 unit_id 和原句，不跨段、不改标点 |
| NUMBER_NOT_IN_ANCHOR | 补一个含此数字的锚点；数字写法与原文一致（two/five 别写成 2/5；日期如 3 April 至 28 May；节引用写 §3.1） |
| finish 提示分块“不是合法 JSON，已跳过” | 只重写那个分块 |
| 契约字段名和笔记键不同 / 提示“契约字段未填” | 分块里用契约原名写；或 `r10_finish.py --map 契约字段=笔记键` |
| 超长论文或 660 秒时还有节没写 | 先保证卡片、结果节、局限完整，其余节写 purpose + 1 条要点；780 秒直接 finish |
| finish 提示用了高级别精简 | 正常：完整内容在 notes.json / notes.md |

字段字典见 `references/schema.md`，硬规则见 `references/rules.md`。
