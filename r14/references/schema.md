# NP 字段字典（r14）

本文件是断言、来源、导出四图与证据锚点的字段字典；与 `np_check.py`、`np_export.py` 的实现一致。

## 1. assertions.jsonl（每行一条断言，JSONL）

| 字段 | 类型 | 说明 |
|---|---|---|
| `np_id` | string | 每条唯一（NP001…）；导出的命名图与 np_id → IRI 对照按它取名 |
| `claim_text` | string | 一句话断言，只表达一件可判真假的事 |
| `subject` | object | `{label, type}`：主体原文用语与类别（如 Intervention） |
| `predicate` | string | 关系词表名（np_check --dump-vocab：increases/decreases/causes/prevents/associated_with/no_significant_effect_on/…，共 28 个） |
| `object` | object | `{label, value, unit, comparison?}`；非数值客体 value=null、unit=null。`comparison`：`{statistic, groups: [{label, value}], interval, test}`，两组数值不拼字符串 |
| `conditions` | object | 条件键值对（人群、剂量、时间、样本、对照、环境）；没有条件写 `{}`；里面的数字必须出现在证据 quote 里 |
| `polarity` | string | `positive` / `negative`（关系词已含否定时仍写 positive） |
| `modality` | string | `observed` / `suggested` / `hypothesized` |
| `attribution` | string | `this_study` / `cited_work` |
| `evidence` | array | 见 §4 证据锚点；每条断言 ≥1 条 |
| `confidence` | string | `high` / `medium` / `low` |
| `confidence_basis` | string | 依据（主要终点、RCT、p 值、表格核对等） |
| `np_uri` | string | r14_finish 写入：导出的 nanopub IRI（Trusty URI 或 base-uri + np_id） |

## 2. source.json / publication_metadata（一条来源记录）

| 字段 | 说明 |
|---|---|
| `source_id` | 与 units.jsonl 一致的来源名（如 S1） |
| `document_id` | 材料自带的文档标识（如 coatings-afuf-2024）；没有则留 source_id |
| `doi` | 材料给的 DOI；没有填 null（导出用本地 URN） |
| `title` / `authors` / `year` / `version` | 全部取自输入材料，不编造 |
| `language` / `url` | 可选；没有不填或 null |
| `sha256` | 输入文件 SHA-256（probe.json input_hashes / sources.json） |
| `local_urn` | 无 DOI 时：`urn:local:doc:<sha256>` |

## 3. 导出四图（nanopubs.trig / nanopubs.jsonld，每条断言一组）

默认 base URI `http://example.org/np/`，`vocab#` 是本题自定义属性命名空间。

| 图 | 内容 |
|---|---|
| `<iri>#Head` | `rdf:type np:Nanopublication`；`np:hasAssertion / hasProvenance / hasPublicationInfo` 指向另三图 |
| `<iri>#assertion` | 主体/客体节点（rdfs:label、vocab:value/unit）、vocab:comparison 节点与组值；rdf:Statement 节点写 rdf:subject/predicate/object、rdfs:comment=claim_text、vocab:polarity/modality/condition；polarity=positive 时才写 主体→关系→客体 直接三元组 |
| `<iri>#provenance` | 每条证据一个 prov:Entity：prov:value=quote、prov:wasDerivedFrom=文献 IRI、vocab:locator（如 `S1-u18#table=T1;row=undercut;column=AF_mean,UF_mean`）、vocab:table/tableRow/tableColumn、vocab:evidenceType；断言图再 prov:wasDerivedFrom 证据节点；vocab:attribution/confidence/confidenceBasis |
| `<iri>#pubinfo` | `dct:created`（xsd:dateTime）、`dct:creator`、`pav:version`、`dct:source` 文献 IRI 及该文献的 dct:title/creator/date、pav:version；启用 Trusty 时另写 `dct:identifier`=np_id |

## 4. 证据锚点（evidence 项）

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_id` | string | 来源名（与 source.json 一致） |
| `unit_id` | string | 首选定位：units.jsonl 的单元（如 S1-u9） |
| `page` | number/null | PDF 页码；JSON/XML 材料写 null，不编页码 |
| `paragraph_id` | string/null | 段落 id（如 results-01）或表号 |
| `table` | object/null | `{id, row, column[]}`：表号、行首文字、列名；np_check 逐格核对 |
| `quote` | string | 从该单元原样复制的最短支撑原文（≤400 字符，含断言全部数字） |
| `evidence_type` | string | `direct`（原文直接支撑）/ `indirect`（推出结论，如方法条件）/ `figure_table_only`（仅图像可读，需 human_confirm） |

定位顺序：unit_id → (source_id, paragraph_id) → (source_id, page) → 表号查表单元；verify_quotes 按同一顺序回查。

## 5. result.json 契约字段（以 output_contract 为准，r14 题面默认）

`case_id`、`publication_metadata`（§2 记录）、`nanopublications`（导出的断言数组，含 np_uri）、`rejected_candidates`（未收录候选：claim_text/reason/位置）、`qc_summary`（np_check 报告：ok/counts/issues）、`status`、`uncertainty`（not_reported/conflicts/tool_failures/material_missing/budget_incomplete 分列）；finish 另写 `verification`（four_graphs/trusty_uri/quotes_verbatim/rejected_candidates/contract_fields_filled）与 `audit_file`。

## 6. URI 生成规则

- DOI：`https://doi.org/` + 规范化 DOI（剥掉 `doi:`、`https://doi.org/` 前缀，百分号编码受限字符）。
- 无 DOI：`urn:local:doc:<sha256>`；无 sha256 用标题 SHA-256。
- Trusty URI（默认）：`<base-uri>RA` + 43 位 base64url（SHA-256 去补位）＝45 字符；对四图全部四元组按 图/主/谓/宾 排序去重序列化后取哈希，导出前复算一致；np_id 存进 pubinfo 的 dct:identifier，对照表在 $WORK/np_id_map.json。
