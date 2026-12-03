---
name: literature-knowledge-graph
description: 文献知识图谱构建。从一篇或多篇真实论文（JSON/JATS XML/PDF/MD）中抽取实体和带方向、条件的关系，每个节点和边绑定论文、段落 ID 与原文短引；按"概念层对齐、实例层隔离"处理跨篇别名与同名不同物；逐篇核验来源（DOI、manifest 哈希、出版方 XML 比对）；实际执行至少 3 个查询并返回子图和证据，交付可离线重放的查询脚本。用于构建文献知识图谱、跨论文实体对齐、证据可回溯的图谱查询。
metadata:
  version: "0.3.0"
---

# 文献知识图谱构建

**契约优先**：先逐条列出 output_contract 的**全部必填字段**（名称、类型、交付文件名），之后每一步只为填满并核验这些字段；task.md 指定的文件名与格式优先。

**原则**：每个实例节点、每条边都回到"哪篇论文、哪个段落、哪句原话"。同一通用术语（"TiO2"、"ResNet"）在两篇论文里通常指**不同的样品、实例或条件**：概念可合并，实例绝不合并；无证据不建边；共现、综述转述、推测不是直接证据。

## Workflow

三步：prepare 建索引 → 逐篇抽图写 `$W/nodes.jsonl`、`$W/edges.jsonl`、`$W/alignment.json` → finish 收尾。格式见 references/schema.md，规则见 references/rules.md，失败案例见 references/evidence.md。

### 1. prepare（1 次调用）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/r15_prepare.py
```
- 合并 probe + task.md 打印 + 语料索引 + 来源核验。有 corpus-manifest.json 用 kg_corpus.py 按组织方段落 ID 建索引（逐篇文件为准，**根级 DOI/题名/作者只属第一篇**；某篇没段落但有 PDF/文本时自动补单元）；无 manifest 的多文件语料每个文件一个来源，证据用 unit_id（PDF 加真实 page）。
- 写 `$W/source_audit.json`（身份、哈希、XML 逐段比对、索引归属）并精简写进契约的来源核验字段；哈希不符、DOI 冲突、XML 不一致记 `uncertainty.conflicts`（材料问题不降级）。stdout 列出契约字段（收尾自动写、需 `result_tool.py set` 的标出）和逐篇阅读命令。

### 2. 抽图与按需查询（150 秒内交出第一批）
- 按 stdout 的 show_units.py 命令逐篇读，按 task.md 主题抽实体与关系，**追加**写 JSONL。位置只用组织方段落 ID（`paragraph_id`，不写页码）；PDF 篇用 unit_id + page。label、属性、极性、证据强度等字段格式见 references/schema.md，抽多少、合不合并的硬规则见 references/rules.md。
- 跨篇对齐：同名/别名相同才列候选——同一通用概念 → 新建 concept 节点（source_id=null，两篇各引一句），两边实例 `instance_of` 指向它；同名但对象不同或证据不足 → 不合并。每决定写 alignment.json 附 basis。两篇结论印证/冲突建跨篇边（source_id=null，两篇各引一句），不合成数值、不替作者裁决。
- 写 `$W/queries.json`（task.md 给了就用它的；每条加 `"answer": "一句结论，引用节点/边 ID"`），至少 3 个：跨篇共有概念、比较/结果、边界（可能无结果）各一个。查询一律由 kg_query.py 执行，不写死结论的脚本。中途校验（可选，收尾会再跑）：
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_build.py --nodes $W/nodes.jsonl --edges $W/edges.jsonl --units $W/units.jsonl --sources $W/sources.json --alignment $W/alignment.json --out $W/graph.json && \
python3 $S/kg_query.py --graph $W/graph.json --queries $W/queries.json --out $W/queries_results.json --write-runner $W/run_queries.sh
```

### 3. finish（收尾一次调用，可重复运行）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/r15_finish.py
```
一次完成：kg_build 校验并派生 is_instance_of 边 → kg_query 执行全部查询 → kg_export 导出 GraphML/CSV/DOT 与 SVG/PNG/PDF（缺失自动补渲染）→ 交付并离线重放（须"重放一致"，否则重跑）→ 写精简 result.json → finalize 封存。
- **result.json 瘦身**：queries 只放结论摘要 + 命中节点/边 ID + 证据引用；nodes/edges 是精简视图（证据只留定位和逐字前缀短引），完整图谱正常交付为 graph.json、nodes.jsonl、edges.jsonl、queries_results.json；graph_summary 记节点数/边数/冲突数/Top 节点与文件引用；超大图只放概念 + Top 度节点与关键边子集。目标 result.json < 40 KB。
- 缺 queries.json 自动写 3 个通用查询并标 partial；kg_build 有 error、预览缺失、查询 <3 个时自动 partial。

## Validation

- result.json < 40 KB；根级含 case_id + 契约字段 + status + verification + audit_file；audit.json 含 self_check、artifacts、provenance。必填字段全有值且类型对；数字都能在 quote 里找到；kg_build 0 error；verification 全 pass；重放一致；graph.svg/graph.png/graph.pdf 存在且非空。
- 干跑复核：单测全过；evals/r15/case1 干跑 result.json < 40 KB、status=success。

## Failure Modes

| 症状 | 处置 |
|---|---|
| 哈希不符、DOI 冲突、XML 不一致 | source_audit 有逐篇结论，记 uncertainty.conflicts；核对一致的照常建图 |
| 某篇无法解析 / 没有段落 | 用可解析部分建图，material_missing，partial |
| 同名但对象不同 | 不合并，写 not_merge 和差异 |
| 关系证据冲突 | 两条边都保留并标 polarity/条件，记 conflict |
| 查询无结果 | 保留空结果和 empty_reason，不为有结果改查询 |
| QUOTE_NOT_FOUND | 改成原文真实句子（stdout 给了最接近原文）或删证据降级结论 |
| 预览缺失/为空 | finish 自动重渲染；仍缺则 tool_failure + partial |
| result.json 超 40 KB | finish 自动逐档精简；仍超用 --max-kb 调小重跑 |
| 图像像素、补充附件、底层数据未提供 | 不推断数值，写 not_reported |

## Budget

每个案例 64 次请求、900 秒、单次回复 16k token：150 秒内交出第一批节点/边，660 秒后不扩范围，780 秒后只修 error，840 秒前运行 finish。命令用 `&&` 合成一次调用；不在一次回复里输出整个 JSON 或整篇原文（用 show_units.py 取片段）。
`$S` 是 `/skills/weekly-skill/scripts`；变量不跨调用保留，每条命令以 `S=…; W=…` 开头。只读 /input，中间放 /app/work，交付放 /app/output。写结果用 `result_tool.py`；证据统一 5 键 `{source_id, unit_id, page, paragraph_id, quote}`，quote 从 units.jsonl 原样复制（≤300 字符，不跨段）。
