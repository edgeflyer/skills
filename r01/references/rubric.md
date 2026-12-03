# 评分表（r01）

用途：对照题面评分要点自查本 Skill 的产出，也可以直接复用为同类任务的验收清单。
考察点原文摘自题面；“证据位置”指交付物中可以直接核对的文件或字段。

## 一、题面重点关注的四个问题

| 考察点 | 题面要求 | 本 Skill 的做法 | 证据位置 | 自评（达到/部分/未达到） |
|---|---|---|---|---|
| 提得全 | 正文、图表题注、脚注与参考文献能否逐字提取，不漏行、不丢段、不把页眉页脚混进正文。 | 提取器原文逐字输出；页眉页脚单独标记不进正文；题注、脚注、参考文献按类型保留，正文句不误当题注，图内文字单列为 figure_text 不混进正文；pdf_audit 计算逐页覆盖率 | result.json 的 blocks（kind、figure_caption）与 page_inventory（headers/footers、coverage）；Markdown 全文；checks/pdf_audit.json | |
| 排得对 | 双栏、多栏、跨栏与跨页内容能否按原版面顺序输出，不串栏、不错行、不把相邻段落拼成一句。 | 按坐标识别单/双/多栏与通栏块，带内先左后右；跨页/跨栏续接段落自动互链（首行缩进的新段落不连）并在 document.md 合并、保留两个锚点；断词合并，复合词保留连字符 | blocks 的数组顺序、continues_in/continued_from；checks/pdf_layout.json 的 continuations；page_inventory 的 columns | |
| 拆得清 | 章节层级、表格行列与单元格归属、公式上下标与希腊字母能否还原成可继续处理的结构。 | 标题层级、题注、公式编号与上下标（按字号和基线写成 η_{t}、n^{−1}）、表格行列（PyMuPDF find_tables）与续表合并 | structure.json、tables（columns、column_groups、segments、notes）、tables/*.csv、equations（number、expression）；blocks 的 text_markup | |
| 核得回 | 每段文字、每张表格能否指回原文页码与区块，读不出的部分是否如实标注，而不是靠猜补齐。 | 每块带页码、bbox、unit_id；答案附 {page, unit_id, quote} 并由 r01_finish 逐字回查；读不出的页和区域如实标注 | blocks；evidence；verification.quotes_verbatim；unreadable_regions；previews/*.png | |

## 二、通用评分点

| 评分点 | 本 Skill 的做法 | 证据位置 | 自评 |
|---|---|---|---|
| 使用增益·增益可验证性 | r01_finish 的 7 项检查写进 result.json 的 verification；各脚本的 checks/*.json 汇总在 audit.json 的 self_check | result.json → verification；audit.json → self_check | |
| 可靠体验·异常处理 | 缺失、未报告、冲突、工具失败、时间不足分开记录；不编造；status（契约任务）与 parse_status（解析情况）分开 | result.json → uncertainty、status、status_reason、parse_status、unreadable_regions | |
| 实际效果·结果可核验性 | 所有原文引用用统一的 5 键证据格式，收尾时 verify_quotes 逐条核对 | result.json → evidence 及各答案条目内的 evidence；verification.quotes_verbatim、numbers_grounded | |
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
