# 字段字典（r03）

契约字段名和这里不一致时按契约原名写入。工作文件都在 `$CASE_WORK_DIR`（默认 `/app/work`），交付物在 `$CASE_OUTPUT_DIR`（默认 `/app/output`）。

## 工作文件（prepare/finish 的中间产物）

| 文件 | 内容 |
|---|---|
| `probe.json` | probe 的盘点：case_id、契约字段、输入文件与哈希、工具版本、开始时间 |
| `units.jsonl` | source_index 的原文单元：`unit_id`、`source_id`、`source_file`、`kind`、`page`、`bbox`、`section`、`order`、`text`、`loc` |
| `sources.json` | 各来源文件清单（source_id、file、sha256、units 数） |
| `segments.json` | `{"segments": [...], "batches": [...], "counts": {...}}` |
| `segments[].seg_id` | `P001` 起固定段号，与原文一一对应（跨页跨栏续段拼接后只占一个段号，unit_ids 记全部来源单元） |
| `segments[]` 其他键 | `unit_ids`、`paragraph_ids`、`page`、`section`、`kind`（heading/paragraph/caption/table/equation/…）、`translate`（独立公式、保留原文的参考文献为 false）、`keep_reason`（references）、`text`、`sentences`（`sid` 形如 `P022.s1`） |
| `batches[].batch_id` | `B01` 起；`seg_ids`、`words`（本批词数） |
| `counts` | `segments`、`batches`、`translatable`、`references_kept`、`sentences`、`oversize_batches` |
| `terms.json` | 术语候选：`src`、`count`、`first_seg`、`abbr`（缩写展开） |
| `masked.json` | `{"segments": [{seg_id, masked_text}], "map": {"⟦M1⟧": 原文片段}}`；片段是公式、引用、URL/DOI 原文 |
| `glossary.json` | 术语表条目（下）；prepare 先写 task 指定译名，模型补领域术语和 exceptions |
| `trans_B01.json` … | 每批译文：段号 → 带占位符的译文 |
| `trans_masked.json` / `trans.json` | finish 合并后的带占位符译文 / unmask 还原后的译文 |
| `checks/*.json` | 各检查报告（下） |
| `r03/finish_report.json` | finish 的 8 项检查明细 |

## glossary 条目（契约字段 `glossary`，数组内联）

```json
{"src": "reach", "tgt": "河段", "keep_original": false, "note": "task.md 指定译名；仅用于名词河段",
 "exceptions": [{"seg_id": "P022", "reason": "此处 reach 是动词，译为达到"}]}
```
`keep_original: true` 用于基因名、软件名、模型名、缩写（BERT、ResNet）。exceptions 的理由不能为空。

## 契约字段（`r03_prepare` / `r03_finish` 自动写）

| 字段 | 类型 | 谁写 | 内容 |
|---|---|---|---|
| `case_id` | string | probe | 沿用 case.json 的 case_id |
| `translation` | string | prepare 写路径，finish 交付 | 双语对照 Markdown 的相对路径（文件名以 task.md 为准，默认 bilingual.md） |
| `aligned_paragraphs` | array | finish | 段级对齐：`seg_id`、`unit_ids`、`paragraph_ids`、`page`、`section`、`kind`、`source`、`target`、`status`（translated / missing / not_translated）、`keep_reason`；超 24 KB 自动去掉 source |
| `glossary` | array | prepare（task 指定译名）+ 模型补 | 术语表条目（上） |
| `fidelity_checks` | object | finish | trans_check+unmask 报告：`script`、`ok`、`counts`、`issues`（最多 20 条，message ≤200 字符） |
| `status` / `status_reason` | string | finish | success / partial / unknown / refused 及原因 |
| `uncertainty` | object | 模型写，finish 保留 | 子键：`material_missing`、`not_reported`、`conflicts`、`tool_failures`、`budget_incomplete`；空对象 = 材料里没有需要登记的不确定性 |

## fidelity_checks.counts（键字典）

`segments`、`translated`、`missing`、`number_issues`、`negation_warnings`、`hedge_warnings`、`term_issues`、`term_exceptions`、`glossary_conflicts`、`tables`、`table_issues`、`placeholders`、`placeholder_missing`、`placeholder_unexpected`。

## checks/*.json 报告（`{script, ok, counts, issues}`）

| 报告 | 检查内容 | 主要 code |
|---|---|---|
| `unmask.json`（script=mask） | 占位符还原 | PLACEHOLDER_MISSING（error）、PLACEHOLDER_UNEXPECTED（warn） |
| `trans_check.json` | 漏段、数字、引用、公式、否定/限定、长度比、表格、术语 | MISSING_SEGMENT / NUMBER_MISSING / CITATION_MISMATCH / FORMULA_MISMATCH / TABLE_SHAPE_MISMATCH / TABLE_CELL_CHANGED / TABLE_NOT_TRANSLATED / TERM_NOT_APPLIED（error）；UNKNOWN_SEGMENT / NEGATION_MAYBE_LOST / HEDGE_MAYBE_LOST / LENGTH_RATIO / UNTRANSLATED（warn）；TERM_EXCEPTION（info） |
| `glossary.json`（script=glossary） | 术语执行率与冲突 | GLOSSARY_CONFLICT、TERM_NOT_APPLIED（error）、TERM_EXCEPTION（info） |
| `verify_quotes.json` | 结果里每条 quote 逐字回查原文 | QUOTE_NOT_FOUND（error）、WRONG_LOCATOR / LOCATOR_NOT_FOUND（warn） |

## verification（对象，`r03_finish.py` 写，finalize 补脚本项）

八项（每项 `{pass, 计数}`）：`required_fields_filled`（必填字段缺失清单）、`contract_coverage`（"已填/总数"）、`coverage`（translatable/translated/missing/missing_segs）、`mask_restore`（placeholders/missing/unexpected）、`fidelity`（errors/warnings/number_issues/term_issues）、`term_consistency`（terms/occurrences/applied/exceptions）、`table_cells`（tables/issues）、`quotes_verbatim`（quotes/matched/unmatched/wrong_locator）；finalize 另按 checks/*.json 补 `trans_check`、`unmask`、`glossary`、`verify_quotes` 四项。

## 根级辅助字段

| 字段 | 谁写 | 内容 |
|---|---|---|
| `scope` | prepare | 翻译范围：`source_id`、`source_file`、`included_sections`、`excluded_sections`（含单元区间）、`unit_count`、`segment_range` |
| `coverage` | finish | `translatable`、`translated`、`missing`、`rate` |
| `evidence` | 模型 | 5 键证据条目（见 rules.md §7），verify_quotes 逐条回查 |
| `verification` / `audit_file` | finish / finalize | 检查摘要 / "audit.json" |

## audit.json（finalize 写）

`provenance`（输入哈希、工具版本、Skill 名与版本、起止时间、用时）、`self_check`（各检查 ok/counts/前 5 条问题）、`change_log`、`artifacts`（path/desc/bytes/sha256）、`human_confirm`、`review_items` 等审计字段。
