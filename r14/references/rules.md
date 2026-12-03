# 硬规则（r14）

本文件是流程规则的唯一权威版本；SKILL.md 只做摘要，冲突时以本文件为准。

## 契约与状态

1. **契约优先**：result.json 根级必须包含 output_contract 的全部必填字段，名称与类型照契约原样；契约点名的字段一律留在 result.json，其余审计字段由 finalize 写进 audit.json。
2. **status 判定**：必填契约字段全部填满 → `success`；有必填字段为空 → `partial` 并写明缺什么。材料本身的缺口（缺 DOI、扫描页、未报告）记进 uncertainty，不降级。
3. **result.json < 40 KB**：长内容（断言全文、报告全文）放交付文件，result.json 里只留可核验的紧凑形式。
4. **不编造**：DOI、作者、年份、版本、URL 只能来自输入材料；找不到填 null 并记 not_reported。断言、数值、证据一律来自原文，禁止补造。

## 断言与证据

5. **原子性**：一条断言只说一件可判真假的事；并列（and/以及）、对比（whereas/而）、respectively 拆成多条，共同条件复制到每条。
6. **严格证据回查**：每条断言至少一条证据，quote 从 units.jsonl 原样复制并逐字命中（np_check 与 verify_quotes 双重核对）；断言里每个数字（object.value、object.comparison 的组值与区间端点、conditions 里的数字）必须出现在某条 quote 里。
7. **表格证据**：表内数值按 `table: {id, row, column}` 定位，np_check 逐格核对；有文字层的表是 direct 证据，不因为"只在表里"就标 figure_table_only 或降 partial；只有数值只能从图像读出时才 figure_table_only + human_confirm（写明图号）。
8. **无依据候选进 rejected_candidates**：找不到支撑、引文对不上的候选写进 rejected.jsonl（claim_text、reason、source_id、位置），移出 assertions；不硬配证据，不改写结论凑数。
9. **归属**：本文实测发现 attribution=this_study；引自他人工作的结论 attribution=cited_work，task 只要求本文发现时不导出这类断言。
10. **极性/语气**：关系词本身含否定（no_significant_effect_on、not_associated_with）时 polarity 写 positive，避免双重否定；原文 may/suggest/提示 → suggested，作者假设 → hypothesized，实测数据 → observed；"未检出差异"不等于"等效"，不写 comparable_to。
11. **关系词表**：predicate 只能来自 `np_check.py --dump-vocab`（或 --vocab 提供的词表），词表外的谓词报 UNKNOWN_PREDICATE。

## 导出与 URI

12. **四图结构**：每条断言导出 head / assertion / provenance / pubinfo 四个命名图；assertion 图含 rdf:Statement（subject/predicate/object、polarity、modality、conditions）；provenance 图每条证据一个 prov:Entity（prov:value=quote、prov:wasDerivedFrom 文献 IRI、vocab:locator/table/tableRow/tableColumn）；pubinfo 图写 dct:created/creator/source、pav:version。否定断言只写 Statement 描述，不写直接三元组。
13. **Trusty URI 生成规则**：以占位符生成四图 → 对四元组按"图/主语/谓语/宾语"排序去重序列化 → SHA-256 → base64url 去补位 → 前缀 RA（共 45 字符）→ 替换占位符；必须复算一致才导出。内容任何一处改动都会改变码；np_id 写进 pubinfo 的 dct:identifier，np_id → IRI 对照写进 np_id_map.json。
14. **文献 IRI**：有 DOI 用 `https://doi.org/<doi>`（剥掉前缀再规范化）；无 DOI 用 `urn:local:doc:<sha256>`（无 sha256 时用标题哈希），不编造 URL。
15. **导出只含通过校验的断言**：np_export --only-valid 跳过含 error 的断言并列出 np_id；被跳过的要么修好重跑，要么移入 rejected.jsonl。

## 校验与交付

16. **verification 自动生成**：finish 写入 result.json——four_graphs（四图完整）、trusty_uri（RA 码合法且出现在 TriG）、quotes_verbatim（verify_quotes 全部命中）、rejected_candidates（字段为列表且有记录）、contract_fields_filled（必填字段填满比例）。
17. **交付文件**：nanopubs.trig、nanopubs.jsonld、nanopublications.jsonl、np_check_report.json 必须真实存在且非空（np_check_report.json 至少含 counts）。
