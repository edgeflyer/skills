# r10 硬规则

本文件是 r10 的硬规则：违反任一条都会导致核对报错、结果降级或内容不可复核。SKILL.md 是流程入口，本文件是规则本身；两者冲突时以本文件为准。

## 1. 契约优先

- 笔记的一切结构以 case.json 的 `output_contract` 为准。`r10_prepare.py` 打印的“契约字段清单”列出每个字段的名称、类型、是否必填、由谁填。
- 契约必填字段必须全部填满，否则 `r10_finish.py` 把 status 记为 `partial` 并写明缺什么。
- 契约字段名与 notes.json 的键不同名时，用 `--map 契约字段=笔记键` 桥接；不要擅自改名或只写“等价内容”。
- task.md 点名的输出文件名和说法（如“场景、比较方案、观测窗口”）优先于本 Skill 的默认值。

## 2. 不编造、只引用

- 每条结论必须有原文出处：`anchors` 里至少一条 `{"unit_id": …, "quote": "…"}`，unit_id 和 quote 必须原样复制自 prepare / show_units 的输出。
- quote 必须逐字出现在 unit_id 所指的原文单元里，不跨段、不改标点、不意译。核对脚本会逐条比对，不命中即报 `QUOTE_NOT_FOUND`。
- 笔记文字里的每一个数字都必须能被该条的证据支持：锚点的 quote 或锚点所在原文单元里要有同一个数（单位写法不同、数量级相同算同一个数）。否则报 `NUMBER_NOT_IN_ANCHOR`。
  - 数字写法与原文一致：原文拼写的 two/five/eight，笔记里写 2/5/8 会报错；日期按原文写法（如 3 April 至 28 May，不要写 ISO 日期 2023-05-28，零填充月份数拆不出对应原文数字）；节引用写 `§3.1` 形式。
  - 位置编号不算数据：“第 3 节”“Table 1”“[1]”“§3.2”“¶2”“p.5”“第23行”“（1）”都被脚本当作引用标记跳过。
- 原文没有的内容只能写进 `unreported_items`（未报告）或 `uncertainty`（无法判断），不能当成事实写进要点、发现或卡片。

## 3. 节序忠实还原

- section_notes 一节一条，标题和顺序照章节树（outline.json），不套 IMRaD 模板。“先结果后方法”等非常规顺序照搬，`transition` 写明本节与前后节的承接关系。
- 章节树来自论文自身的标题，不由笔记作者重排。树有问题（题注、页眉被当标题）先查 `show_units.py --grep`，再按真实结构写，并 `note material_missing` 说明。
- 每个有正文的节都要有要点（`SECTION_NOT_COVERED` 是警告，但主体节大面积缺要点时 finish 记 partial）。

## 4. 作者自述 ≠ 读者判断

- 作者在论文里写的局限：`proposed_by: "作者自述"`，必须带 quote 证据。
- 你的推断（论文没直说、由材料推理出来的限制或风险）：`proposed_by: "读者判断"`（或写进卡片字段的 `reviewer_notes`），必须写明依据（basis），并如实说清影响的方向与大小能否从本文确定。
- 读者判断会被收进 uncertainty 的 `needs_confirmation`（需人工确认），不得伪装成论文的结论。
- 引用他人结论（如论文引用既往报告）标 `attribution: "cited_work"`。

## 5. 没写就写未报告

- 论文卡片每个字段必须给出状态：`reported`（有原文出处）/ `not_reported`（原文没有）/ `unclear`（不明确）。`reported` 的字段必须有 anchors。
- 逐项查常漏的未报告项：观察结束后的去向、排除原因、分组方式、盲法、资助与利益冲突、数据可得性。摘要与正文口径不同（招募数 vs 分析数）记进 `conflicts`。

## 6. 状态语义（由 finish 判定，也可手工覆盖）

- `success`：契约必填字段填满且核对通过。材料本身的缺陷（扫描页、原文未报告、摘要与正文口径不同）记进 uncertainty，**不降级**。
- `partial`：必填契约字段缺失、关键工具崩溃没恢复、或预算耗尽主体没写完；reason 写清缺什么。
- `unknown`：材料不足以判断；`refused`：要求越界或会导致编造。
- `--draft` 记 partial（草稿交付）；`--status` / `--reason` 可手工覆盖。

## 7. 预算与分块

- 官方预算：64 次请求、900 秒、单次回复 16k token。第 1 次请求跑 prepare；150–200 秒内写卡片分块并 `--draft` 交草稿；之后每次回复写 2–3 节；最晚 780 秒跑最终 finish。
- 每个分块 ≤ 6 KB；要点一两句（≤ 80 字）；每条 1–2 个锚点；quote 只截需要的那一句（≤ 150 字符）。
- 笔记永远通过 `$W/parts/NN_名字.json` 分块修改，按文件名顺序拼装；result.json 里是笔记的精简视图，完整内容以 notes.md / notes.json 为准。

## 8. 确定性交给脚本，判断交给模型

- 解析、索引、定位、核对、渲染、封存由脚本完成（r10_prepare / show_units / r10_finish / common 下各工具），模型不手写这些步骤，也不要复制脚本输出去“再造”一份交付物。
- 需要理解的内容（提什么要点、归谁提出、承接关系、成立条件）由模型写进分块；每条都带证据，脚本负责验证。
- 交付后 result.json 根级必须有 case_id、全部契约字段、status、verification、audit_file；核对与引文验证的结果在 verification 与 self_check 里，供第三方复核。
