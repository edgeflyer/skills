---
name: nanopublication-builder
description: Nanopublication 构建与校验。把论文结论拆成可独立判断真假的原子断言（主体-关系-客体，含条件、极性、确定性），为每条绑定逐字可回查的原文证据与来源元数据，导出四图 TriG / JSON-LD（默认 Trusty URI），并用脚本核对引文、数值、原子性、重复与冲突。
metadata:
  version: "0.3.0"
---

# Nanopublication 构建

**契约优先**：先看 prepare 输出的契约字段清单（名称/类型/已写或待写），每一步只为填满并核验这些字段；字段名、类型、文件名为准。流程三步：**prepare（盘点+建索引）→ 逐篇提炼断言 → finish（校验+导出+封存）**。

## Workflow

### 第 1 步 prepare（1 次请求）
```bash
S=/skills/weekly-skill/scripts; python3 $S/r14_prepare.py
```
一条命令跑完 probe 与 source_index：stdout 列出契约字段（已写/待写）、输入文献摘要（段落/表格计数）与候选断言数提示；自动把 case_id、publication_metadata 写入 result.json 并生成 $W/units.jsonl、$W/source.json；材料没有的字段（如 DOI）填 null + not_reported，不编造。

### 第 2 步 逐篇提炼断言（主体工作，每批 5–10 条）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/np_check.py --units $W/units.jsonl --show-tables; \
python3 $S/common/show_units.py --section Results; \
python3 $S/np_check.py --assertions $W/assertions.jsonl --units $W/units.jsonl --source $W/source.json --report $W/checks/np_check.json
```
断言字段见 references/schema.md。核心规则（硬规则见 references/rules.md）：
- **四图结构**：每条断言导出 head / assertion / provenance / pubinfo 四个命名图（断言本体三元组、证据与来源 prov:wasDerivedFrom、发布信息），由 np_export 生成，不手写 RDF。
- **Trusty URI**：np_export --trusty 默认开启——以占位符生成四图，对"图/主语/谓语/宾语"排序去重后取 SHA-256，base64url 去补位加前缀 RA（45 字符）作 nanopub IRI，复算核对；np_id 写入 pubinfo 的 dct:identifier。无 DOI 时文献 IRI 用 `urn:local:doc:<sha256>`，不编造 URL。
- **严格证据回查**：每条断言必须逐字回到原文——quote 从 units.jsonl 原样复制；断言里每个数字（comparison 组值、区间端点、conditions 数字）都要出现在某条 quote 里；表内数值按 `table: {id, row, column}` 逐格核对，有文字层的表是 direct 证据，仅图像可读才 figure_table_only + human_confirm。
- **无依据候选进 rejected_candidates**：找不到支撑的候选写进 $W/rejected.jsonl（claim_text、reason、位置），不硬配证据、不改结论；引自他人的结论 attribution=cited_work，task 只要本文发现时不导出。
- 拆分：并列/对比/respectively 逐条拆开，条件复制到每一条。
- 极性/语气：关系词含否定（no_significant_effect_on 等）时 polarity 写 positive；原文 may/suggest/提示 → suggested，假设 → hypothesized，实测 → observed；"未检出差异"≠"等效"。关系从 `np_check.py --dump-vocab` 词表里选。
- 每批跑上面的 np_check 修 error（QUOTE_NOT_FOUND、NUMBER_NOT_IN_EVIDENCE、UNKNOWN_PREDICATE、TABLE_CELL_MISMATCH、TABLE_LOCATOR_NOT_FOUND、DUPLICATE_NP_ID、SOURCE_MISMATCH…）；ATOMICITY_SUSPECT 要么拆开、要么在 confidence_basis 说明；CONFLICTING_ASSERTIONS 两条都保留并 note conflict。

### 第 3 步 finish（780 秒前开始）
```bash
S=/skills/weekly-skill/scripts; python3 $S/r14_finish.py
```
合并 np_check + np_export（--only-valid + --trusty）+ verify_quotes + finalize：自动交付 nanopubs.trig、nanopubs.jsonld、nanopublications.jsonl、np_check_report.json；生成 verification（四图结构 / Trusty URI / 证据逐字回查 / rejected_candidates / 契约填满）；**必填契约字段全部填满 → status=success**，否则 partial；result.json 只留 case_id、契约字段、status、verification、audit_file（目标 < 40 KB），审计字段进 audit.json。stdout 列出被跳过的 np_id：修好重跑，或移入 rejected.jsonl。契约字段也可用 `result_tool.py set/deliver` 补写。

## Validation

- 必填契约字段全部有值、类型与契约一致；材料没有的填 null 并记 not_reported。
- 每条 quote 逐字命中原文（np_check quotes_matched == 证据数；verify_quotes 0 未命中）；断言里每个数字都在 quote 里；表格格值与 表/行/列 一致。
- TriG 与 JSON-LD 每条断言都含 head/assertion/provenance/pubinfo 四图；Trusty URI 为 RA+43 位 base64url 且复算一致；否定断言只写 Statement 描述，不写直接三元组。
- verification 各项 pass；result.json < 40 KB；status 与契约一致（材料缺口记 uncertainty，不降级）。

## Failure Modes

| 症状 | 处置 |
|---|---|
| np_check 报 error | 按代码逐一修：引文换原文原句、数字补进 quote、谓词换词表、表格补 表/行/列 |
| 无依据候选 | 移入 rejected.jsonl（带位置与理由），不硬编证据 |
| 数值只在表里 | direct + table {id,row,column}，quote 含该行格值；仅图像可读才 figure_table_only + human_confirm |
| 缺 DOI / 来源字段 | 填 null + not_reported；导出用本地 URN，不编造 DOI/URL |
| 导出跳过断言 | finish stdout 列出 np_id：修 error 重跑，或移入 rejected.jsonl |
| 扫描件无文字层 | 用可读部分；不可读页记 material_missing，status 仍按契约判定 |

## Budget

64 次请求、900 秒：0–150 秒 prepare；150–720 秒逐篇提炼断言、每批 np_check（660 秒后不再新增断言）；720–840 秒 r14_finish.py；840–900 秒只修 error 并解释交付。时钟：`python3 $S/common/clock.py`。
