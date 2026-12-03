# 字段字典（r15 文件格式）

执行者写 `$W/nodes.jsonl`、`$W/edges.jsonl`、`$W/alignment.json`、`$W/queries.json`；r15_finish.py 校验后输出 `graph.json`、`nodes.jsonl`、`edges.jsonl`、`queries.json`、`queries_results.json` 与导出文件。字段类型与枚举以 kg_build.py/kg_query.py 的校验为准（脚本 --help 可看参数）。

## nodes.jsonl（每行一个节点；graph.json.nodes 同构）

| 字段 | 类型 | 说明 |
|---|---|---|
| node_id | string 必填 | 全局唯一；kg_build 按此派生出边 `I-<node_id>` |
| label | string 必填 | 原文用语 |
| type | string 必填 | 见 rules.md 词表 |
| scope | `instance`/`concept` 必填 | concept 的 source_id 必须为 null；instance 必须有 source_id 和证据 |
| source_id | string/null | 论文 ID（manifest 里的 id，或 source_index 的 S1…） |
| aliases | string[] | 别名、缩写、全称 |
| instance_of | string/null | 指向 concept 节点 |
| attributes | object | 数值/条件键值，值必须出现在 quote 里 |
| evidence | object[] 必填(instance) | 每条 5 键：source_id、paragraph_id、unit_id、page、quote |

## edges.jsonl（每行一条边；graph.json.edges 同构 + 派生边）

| 字段 | 类型 | 说明 |
|---|---|---|
| edge_id | string 必填 | 全局唯一（派生边为 `I-<node_id>`，原边不要占用） |
| head / tail | string 必填 | 节点 ID；方向与原文一致 |
| relation | string 必填 | 见 rules.md 词表 |
| conditions | object | 适用条件（数值、指标、切分等），值必须出现在 quote 里 |
| polarity | `positive`/`negative` | 默认 positive；否定结果用 negative |
| evidence_strength | `direct`/`indirect`/`reported_from_cited` | 默认 direct |
| source_id | string/null | 同篇边写来源；跨篇 supports/contradicts/compares_with 写 null |
| evidence | object[] 必填 | 同节点证据 5 键；跨篇边两篇各一条 |
| derived | bool（kg_build 生成） | 派生的 is_instance_of 边 |

## alignment.json（graph.json.alignment 同构）

| 字段 | 类型 | 说明 |
|---|---|---|
| decision | `merge`/`not_merge` | 决定 |
| nodes | string[] | 涉及的实例节点 |
| into | string/null | merge 时必须指向 concept 节点 |
| basis | string | 依据或差异（merge 必填，kg_build 校验） |
| note | string | 备注 |

## queries.json（每行一个查询对象，数组）

| 字段 | 类型 | 说明 |
|---|---|---|
| query_id | string | 唯一编号 |
| question | string | 自然语言问题 |
| answer | string 可选 | 一句结论，引用节点/边 ID（finish 提示补写） |
| match | object | `{"head": {过滤}, "relation"/"relations": […], "tail": {过滤}}` |
| neighbors | object | `{"node": {过滤}, "depth": n, "relations": […]}` |
| path | object | `{"from": {过滤}, "to": {过滤}, "max_hops": n, "relations": […]}` |
| shared_concepts | object | `{"sources": ["primary", "secondary"]}` |
| edge_where | object 可选 | 点号路径过滤边属性，如 `{"conditions.metric": "RMSE"}` |
| group_by | string 可选 | 点号路径分组，如 `"conditions.split"` |

节点过滤键（match/neighbors/path/shared 通用）：`node_id`、`label_contains`（也查 aliases）、`type`、`scope`、`source_id`。

## queries_results.json（kg_query 输出，数组）

| 字段 | 类型 | 说明 |
|---|---|---|
| query_id / question / spec | 同查询 | spec 回填匹配对象 |
| n_results | int | 命中条数 |
| results | object[] | 完整子图（match: {edge,head,tail}；neighbors: {nodes,edges}；path: {nodes,edges,hops}；shared_concepts: {concept,instances}） |
| evidence | object[] | 命中节点/边的证据定位+quote |
| empty_reason | string/null | 空结果原因 |
| error | string 可选 | 查询定义无效时标出，其余查询照常执行 |
| groups | object 可选 | group_by 分组结果 |

## graph.json（交付主图谱）

```json
{"sources": […逐篇来源元数据…], "nodes": […], "edges": […含派生边…],
 "alignment": […], "stats": {"nodes": n, "edges": n, "by_type": {…}, "by_relation": {…}, "by_source": {…}}}
```

## result.json（精简视图，目标 < 40 KB）

| 字段 | 说明 |
|---|---|
| case_id | 沿用输入 case_id |
| 契约字段 | nodes/edges/alignment_decisions/queries/source_audit 等自动映射契约原名；契约要求 array 时放精简数组（证据只留定位与逐字前缀短引），要求 string 时放文件引用 |
| status / status_reason | success/partial/unknown/refused |
| uncertainty | material_missing、not_reported、conflicts、tool_failures、budget_incomplete 等 |
| verification | finalize 从 checks/*.json 汇总（每项 pass/errors/warnings + contract_coverage） |
| audit_file | "audit.json" |
| graph_summary | 文件引用、counts（nodes/edges/concepts/instances/cross_source_edges/contradicts/negative_edges/alignment_merge/alignment_not_merge/queries…）、by_source/by_type/by_relation、cross_source_edge_ids、top_nodes、replay、compaction 说明；超大图还有 truncated（nodes_shown/edges_shown/full_files） |

audit.json：artifacts（path/bytes/sha256）、self_check（各脚本 counts/errors/top_issues）、provenance（input_files、skill 版本、工具、用时）、change_log、human_confirm。

## 导出文件（kg_export 生成）

`graph.graphml`（GraphML）、`nodes.csv`/`edges.csv`（含 evidence_summary 列）、`graph.dot`（DOT）、`graph.svg`、`graph.png`、`graph.pdf`（预览三件套，总真实生成且非空）。
