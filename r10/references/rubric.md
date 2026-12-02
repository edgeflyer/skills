# 评分表（r10）

用途：对照题面评分要点自查本 Skill 的产出，也可以直接复用为同类任务的验收清单。
考察点原文摘自题面；“证据位置”指交付物中可以直接核对的文件或字段。

## 一、题面重点关注的四个问题

| 考察点 | 题面要求 | 本 Skill 的做法 | 证据位置 | 自评（达到/部分/未达到） |
|---|---|---|---|---|
| 对得上 | 摘要与笔记的骨架是否与论文自身的章节和论证顺序一致，而不是套用通用摘要模板。 | 按论文自身标题建章节树，笔记按大纲顺序；audit_notes 查顺序和覆盖 | outline.json；section_notes；checks/audit_notes.json | |
| 留得住 | 研究问题、数据、方法条件、主要发现和局限是否都被记录，尤其是让结论成立的前提条件。 | 论文卡片六个字段标 reported/not_reported/unclear；发现写成'发现+条件+证据' | paper_card；findings 的 conditions | |
| 找得回 | 每条关键笔记能否指回原文的具体章节、段落、页码或图表，而不是只给一个笼统出处。 | 每条要点带 5 键证据，脚本核对引文与数字都在锚点中；locate_anchors 把证据换算成读者可回查的位置（章节、节内段号、论文自带段落编号、表格行、页码/行号），notes.md 文末附证据索引 | anchors 的 locator；notes.md 证据索引；checks/audit_notes.json 的 quotes_matched | |
| 用得上 | 笔记是否可检索、可比较、可继续加工，能被下一次阅读或写作直接使用。 | 机读 notes.json 与人读 notes.md 同源；知识点含别名 | notes.json、notes.md、knowledge_points | |

## 二、通用评分点

| 评分点 | 本 Skill 的做法 | 证据位置 | 自评 |
|---|---|---|---|
| 使用增益·增益可验证性 | 每个检查脚本把可数结果写进 checks/*.json，finalize 汇总到 result.json.self_check | result.json → self_check（各脚本 ok、counts、前 5 条问题） | |
| 可靠体验·异常处理 | 缺失、未报告、冲突、工具失败、时间不足分开记录；不编造；状态四选一 | result.json → uncertainty、human_confirm、status、status_reason | |
| 实际效果·结果可核验性 | 所有原文引用用统一的 5 键证据格式，收尾时 verify_quotes 逐条核对 | result.json → evidence 及各字段内的 evidence；self_check.verify_quotes | |
| 可复核与溯源 | 记录输入文件哈希、工具版本、Skill 版本、用时；所有产物登记 | result.json → provenance、artifacts | |

## 三、题面评分维度（原文）

| 维度 | 分值 | 评分点 |
|---|---|---|
| 实际效果 | 40 | 任务完成度 15 分；结果正确性 15 分；结果完整性 5 分；结果可核验性 5 分 |
| 使用增益 | 25 | 质量增益 15 分；效率增益 5 分；增益可验证性 5 分 |
| 创新增益 | 15 | 新增能力 5 分；方法改进 5 分；创新证据 5 分 |
| 可靠体验 | 10 | 调用与易用性 3 分；运行稳定性 4 分；异常处理 3 分 |
| 生态贡献 | 10 | 文档完整性 3 分；资源可复用性 4 分；分享推广价值 3 分 |

## 四、使用方法

1. 运行本 Skill 得到 /app/output/result.json 和产物；
2. 按第一、二部分逐行打开“证据位置”核对，填写自评；
3. 对“部分/未达到”的行，查看 result.json 的 uncertainty 与 human_confirm，确认是材料所限还是流程问题。
