# 图谱构建硬规则（r15）

脚本只校验结构与证据，**抽什么、合不合并由执行者判断**。以下规则同时用于自查，违反前四条会直接造成 kg_build error 或评分失分。

## 1. 实体抽取依据

- 只抽论文里真实出现的科研对象（研究者、材料、样品、方法、模型、任务、指标、结果、结论、条件、机构、生物、设备），不按常识补全。`label` 用原文措辞（原语言、原文写法）。
- `type` 只能从词表选：`Researcher Organization Material Sample Method Model Dataset Task Metric Result Claim Condition Organism Device Concept Other`。
- 数值、单位、条件放 `attributes`/`conditions`，**且必须出现在该节点/边某条证据的 quote 里**；否定结果（"no significant…"）用 `polarity=negative`；作者转述他人工作用 `evidence_strength=reported_from_cited`。
- 同一篇里同一 source_id + 同名 + 同类型的两个实例要不同 node_id（同对象则合并为一条），否则 kg_build 报 `POSSIBLE_DUPLICATE`。

## 2. 关系抽取依据

- `relation` 只能从词表选：`uses applied_to compares_with outperforms underperforms improves measured_by evaluated_on has_property has_value part_of causes associated_with supports contradicts produced_by reports is_instance_of`（is_instance_of 由 kg_build 按 instance_of 派生，不用手写）。
- 方向与原文一致：原文 "A outperforms B" 的 head 是 A、tail 是 B。条件跟着边走（同一对节点不同条件 = 不同边）。
- 证据等级：作者自己报告的直接结论 `direct`；由数据/方法推出的 `indirect`；综述或引言里转述他人工作 `reported_from_cited`。**共现（同一句里提到）、综述转述、推测都不能当直接证据**建边。
- 每条边必须有证据；跨篇边（`compares_with/contradicts/supports` 连接两篇的实例）`source_id` 写 `null`，证据必须**两篇各引一句**，各带自己的 source_id 和 paragraph_id；只有一篇证据时报 `CROSS_SOURCE_SINGLE_EVIDENCE`。

## 3. 跨篇对齐（概念层对齐、实例层隔离）

- 列候选只按：同名、缩写/全称、大小写或别名相同（跨篇）。同篇的 JSON 与 XML 是同一来源，不算跨篇。
- 每组三选一：
  - **同一通用概念**（通用术语、同一标准数据集、同一方法名）→ 新建 `"scope": "concept", "source_id": null` 概念节点，evidence 两篇各引一句；两边实例把 `instance_of` 指向它；
  - **同名但对象不同**（样品、模型实例、数据划分、实验条件不同）→ 不合并，alignment 写 `not_merge` 和差异；
  - **证据不足** → 不合并，alignment 写 `not_merge` 并说明。
- 每个决定都进 `alignment.json`（decision/into/basis）。**把不同论文的实例并成一个实例节点**是硬错误（kg_build 报 `ALIGNMENT_INSTANCE_MERGE`）。
- 两篇结论相互印证或冲突时，在报告级结论节点间建跨篇 `supports/contradicts/compares_with` 边：**不要把两篇的数值合成一个结论，也不替作者裁决谁对**；各自数值独立保留。

## 4. 证据锚点

- 证据统一 5 键：`{"source_id", "unit_id", "page", "paragraph_id", "quote"}`。有组织方段落 ID 的语料只用 `paragraph_id`、`page` 写 `null`（**不编页码**）；只有 PDF/文本的语料用 `unit_id` + 真实 page。
- `quote` 是从原文原样复制的连续短引（≤300 字符，不跨段），kg_build 会逐条核验它逐字出现在所指段落（否则 `QUOTE_NOT_FOUND`）；verify_quotes 对 result.json 再核一遍。
- 引用路径写成 `文件 + source_id/paragraph_id` 即可；节点/边里不要放没有证据支持的数值。

## 5. 冲突与缺失处置

- 关系证据冲突：两条边都保留，各标 polarity/条件，`note conflict` 记录。
- 材料没有的（图像像素、补充附件、底层数据、未存档快照）：不推断数值，写 `not_reported`；无法判断的跨篇排名写"无法判断"。
- 文献缺失或某篇无法解析：用可解析部分建图，`material_missing` 记录，状态按完成度判定。
- 查询无结果：保留空结果和 `empty_reason`，不为有结果去改查询。
