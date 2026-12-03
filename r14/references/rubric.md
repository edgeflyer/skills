# 评分表（r14）

用途：对照题面评分要点自查本 Skill 的产出，也可以直接复用为同类任务的验收清单。
考察点原文摘自题面；“证据位置”指交付物中可以直接核对的文件或字段。

## 一、题面重点关注的四个问题

| 考察点 | 题面要求 | 本 Skill 的做法 | 证据位置 | 自评（达到/部分/未达到） |
|---|---|---|---|---|
| 拆得细 | 一段结论能否被拆成若干条各自可判断真假的断言，而不是把整段话塞进一个字段。 | 一条断言一个关系，并列/对比/分别句拆开，共同条件复制到每条；ATOMICITY_SUSPECT 提示 | assertions.jsonl；checks/np_check.json | |
| 对得上 | 每条断言能否找到真正支撑它的最小证据片段，并且片段的原文位置可被指出。 | 最短支撑原文，引文逐字核对，数字必须出现在证据中，表内数值按表/行/列逐格核对，限定词与确定性一致 | evidence（含 table 定位）；np_check 的 quotes_matched、table_cells_verified、NUMBER_NOT_IN_EVIDENCE | |
| 追得回 | 断言、证据、论文、作者、年份、版本之间的链路是否完整，他人能否据此回到原文。 | 来源元数据只取自材料，缺 DOI 用本地 URN；provenance 图记录证据与来源 | publication_metadata；nanopubs.trig 的 provenance/pubinfo | |
| 读得懂 | 导出的结构是否符合约定的字段与序列化形态，能否被下游程序直接解析而不需要人工清洗。 | TriG + JSON-LD 四图导出，导出前语法自检；受控关系词表 | nanopubs.trig、nanopubs.jsonld；np_check.py --dump-vocab | |

## 二、通用评分点

| 评分点 | 本 Skill 的做法 | 证据位置 | 自评 |
|---|---|---|---|
| 使用增益·增益可验证性 | 每个检查脚本把可数结果写进 checks/*.json，finalize 汇总进 result.json.verification 与 audit.json.self_check | result.json → verification；audit.json → self_check（各脚本 ok、counts、前 5 条问题） | |
| 可靠体验·异常处理 | 缺失、未报告、冲突、工具失败、时间不足分开记录；不编造；状态四选一 | result.json → uncertainty、human_confirm、status、status_reason | |
| 实际效果·结果可核验性 | 所有原文引用用统一的 5 键证据格式，收尾时 verify_quotes 逐条核对 | result.json → nanopublications[].evidence；verification.quotes_verbatim | |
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
3. 对“部分/未达到”的行，查看 result.json 的 uncertainty 与 human_confirm，确认是材料所限还是流程问题。
