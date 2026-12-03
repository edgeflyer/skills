# 评分表（r15）

用途：对照题面评分要点自查本 Skill 的产出，也可以直接复用为同类任务的验收清单。
考察点原文摘自题面；“证据位置”指交付物中可以直接核对的文件或字段。

## 一、题面重点关注的四个问题

| 考察点 | 题面要求 | 本 Skill 的做法 | 证据位置 | 自评（达到/部分/未达到） |
|---|---|---|---|---|
| 抽得准 | 实体是否对应论文里真实出现的科研对象（研究者、材料、方法、任务、指标、结论），而不是模型凭常识补全的概念。 | 实体 label 用原文措辞，实例节点必须带证据；kg_build 校验证据与段落 | nodes；checks/kg_build.json | |
| 连得对 | 关系类型、方向和适用条件是否与原文一致，没有把共现、综述转述或推测当成直接证据。 | 关系受控词表，方向与原文一致，条件和极性单列，转述他人工作单独标注 | edges 的 relation、conditions、polarity、evidence_strength | |
| 对得齐 | 同一对象在不同论文中的别名、缩写、大小写和同名冲突是否被正确处理，既不产生重复节点，也不把不同对象错误合并。 | 概念层对齐、实例层隔离（is_instance_of），合并与不合并都写依据；同篇多格式不算跨篇 | alignment_decisions；graph.json | |
| 查得到、回得去 | 图谱能否回答真实查询，并且每个节点和每条边都能回到论文的具体位置和原文片段。 | 查询执行器真实运行 ≥3 个查询，返回子图、证据和空结果原因；位置只用段落 ID | queries_results.json；export/（GraphML、CSV、DOT、预览图） | |

## 二、通用评分点

| 评分点 | 本 Skill 的做法 | 证据位置 | 自评 |
|---|---|---|---|
| 使用增益·增益可验证性 | 每个检查脚本把可数结果写进 checks/*.json，finalize 汇总到 result.json.verification 与 audit.json.self_check | result.json → verification；audit.json → self_check（各脚本 ok、counts、前 5 条问题） | |
| 可靠体验·异常处理 | 缺失、未报告、冲突、工具失败、时间不足分开记录；不编造；状态四选一 | result.json → uncertainty、human_confirm、status、status_reason | |
| 实际效果·结果可核验性 | 所有原文引用用统一的 5 键证据格式，收尾时 verify_quotes 逐条核对 | result.json → evidence 及各字段内的 evidence；audit.json → self_check.verify_quotes | |
| 可复核与溯源 | 记录输入文件哈希、工具版本、Skill 版本、用时；所有产物登记 | audit.json → provenance、artifacts | |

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
3. 对“部分/未达到”的行，查看 result.json 的 uncertainty 与 audit.json 的 human_confirm，确认是材料所限还是流程问题。
