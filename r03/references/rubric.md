# 评分表（r03）

用途：对照题面评分要点自查本 Skill 的产出，也可以直接复用为同类任务的验收清单。
考察点原文摘自题面；“证据位置”指交付物中可以直接核对的文件或字段。

## 一、题面重点关注的四个问题

| 考察点 | 题面要求 | 本 Skill 的做法 | 证据位置 | 自评（达到/部分/未达到） |
|---|---|---|---|---|
| 术语稳 | 同一术语在标题、摘要、正文、图注和结论中是否始终使用同一译名，术语表能否被真正执行而不是写在提示里。 | 先抽候选术语并锁定 glossary.json，每批只带本批命中术语；trans_check 逐段查术语执行率 | glossary.json；checks/trans_check.json 的 term_issues | |
| 段落全 | 长文跨页、跨栏、跨章节时是否不漏段、不重复、不错位，段号能否与原文一一对应。 | 固定段号、跨页续段合并、分批不拆段；assemble 统计应译/已译/未译 | alignment.json 的 status；coverage | |
| 关系准 | 指代对象、否定与限定条件、因果与让步关系、数字单位、公式与文献编号是否与原文一致。 | 公式、引用、URL 用占位符保护；逐段核对数字、引用、公式、否定、限定词 | checks/trans_check.json、checks/mask.json | |
| 可核验 | 每段译文能否指回原文并说明译法依据，译不准的部分是否被明确标注而不是含混处理。 | 每段带段号、页码、原文单元 ID；疑难译法写 review_items | bilingual.md 锚点；alignment.json；review_items | |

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
