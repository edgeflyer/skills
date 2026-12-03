# 字段字典（r01）

`r01_prepare.py` 自动生成的结构。契约字段名和这里不同时，按契约原名写入（见 SKILL.md 第 3 步）。坐标都是 PDF 点、左上角为原点、`[x0, y0, x1, y1]`，取整。

## 交付文件

| 文件 | 内容 |
|---|---|
| `<task.md 点名的 .md>`（默认 `document.md`） | 按阅读顺序的全文，每块前有 `<!-- unit_id -->` 锚点；续接段落合并成一段并保留两个锚点 |
| `blocks.jsonl` | 全部区块原始记录（含页眉页脚、阅读序号 `order`、原始 bbox） |
| `tables.json`、`tables/*.csv` | 逻辑表（下表 tables）；每张表（含合并后的续表）一个 CSV |
| `page_inventory.json` | 逐页清单（下表 page_inventory） |
| `structure.json` | 标题、署名单位、摘要、关键词、章节树、图、公式、脚注、参考文献 |
| `previews/page-NNN.png` | 前 3 页和含表格/公式/无文字层页的渲染预览（90 dpi） |
| `audit.json` | finalize 写的审计信息：provenance（输入哈希、工具版本、用时）、self_check、artifacts、change_log、human_confirm |

## blocks（数组，阅读顺序，不含页眉页脚）

| 键 | 类型 | 说明 |
|---|---|---|
| `unit_id` | string | `S1-p{页}-b{块}`，与 Markdown 锚点、证据的 unit_id 一致 |
| `kind` | string | title / heading / paragraph / caption / figure_text / table / equation / footnote / reference（只有 pypdf 后端时整页为 other） |
| `page` | int | 物理页号（1 起） |
| `bbox` | int[4] | 块在页内的位置 |
| `section` | string | 所属节名（标题块为自身） |
| `text` | string | 提取器原文，逐字 |
| `level` | int | 仅 heading：层级 |
| `text_markup` | string | 有上下标时：`η_{t}`、`n^{−1}` 形式 |
| `continued_from` / `continues_in` | string | 跨页/跨栏续接的另一块 unit_id |
| `figure_caption` | string | 仅 figure_text：所属图题注的 unit_id |
| `ocr` / `ocr_conf` | bool / number | OCR 得到的块及置信度 |

## tables（数组，逻辑表）

| 键 | 说明 |
|---|---|
| `table_id` | 原始分段 ID，续表合并后形如 `T1+T2` |
| `label` / `caption` | `Table 1` / 正式题注全文 |
| `columns` | 展开后的列名（多层表头用 “ / ” 连接） |
| `column_groups` | 上层表头分组：`{name, columns: [列序号]}` |
| `header_rows` | 原始各层表头 |
| `rows` | 数据行（不含重复表头），单元格为原文字符串；破折号等原样保留 |
| `n_rows` / `n_cols` | 数据行数 / 列数 |
| `notes` | 表注：`{unit_id, page, bbox, text}` |
| `segments` | 每段：`{segment, page, bbox, table_unit_id, caption_unit_id, caption, data_rows: [起, 止], repeated_header}` |
| `csv` | 对应 CSV 路径 |

## equations（数组）

`{number: "(1)" | null, expression: 带上下标的表达式（不含编号）, text: 提取器原文, unit_id, page, bbox, section}`

## page_inventory（数组，每个物理页一项，无文字层的页也有）

| 键 | 说明 |
|---|---|
| `page` / `printed_page` | 物理页号 / 页眉页脚里的印刷页码（没有为 null） |
| `size` / `columns` | 页面宽高 / 栏数 |
| `text_layer` / `ocr` / `coverage` | 有无文字层 / 是否 OCR / 提取覆盖率（相对原始字符数） |
| `extraction` | ok / ocr / low_coverage / garbled / no_text_layer_and_no_ocr 等 |
| `n_blocks` / `block_range` | 本页区块数 / 首末 unit_id |
| `content` | 本页涉及的节（上一页延续的节标“（续）”） |
| `kinds` | 本页各类区块计数 |
| `headers` / `footers` | 页眉、页脚：`{unit_id, text, bbox}` |
| `preview` | 渲染预览路径（渲染过的页） |

## unreadable_regions（数组，根级保留）

`{page, bbox（整页或 null）, reason（no_text_layer_and_no_ocr / low_coverage …）, detail, handoff（人工或工具接手方式）, preview, possible_refs: [{label, mentioned_in}]}`

## parse_status（对象，根级保留）

`{value: ok | partial | failed, pages_total, pages_with_text, pages_ocr, pages_unreadable, backend, bbox_units, blocks_scope, tool_failures}`

## 问答条目（契约要求回答问题时）

```json
{"id": "Q1", "question": "…", "answer": "…",
 "evidence": [{"page": 3, "unit_id": "S1-p3-b8", "quote": "原文逐字"}],
 "table": "Table 1", "row": "W06", "column": "Corrected", "value": "1.6"}
```
`table/row/column/value` 只在答案来自表格时写。原文没有：`"answer": "未报告"`，并在 `uncertainty.not_reported` 记一条。

## verification（对象，`r01_finish.py` 写）

核心检查项：`required_fields_filled`、`contract_coverage`、`page_range_valid`、`quotes_verbatim`、`numbers_grounded`、`table_consistency`、`missing_info_declared`、`deliverables_exist`（交付路径实存检查），以及非阻断自检 `markdown_quality`（仅记录 warning，不降级），每项含 `pass` 与计数；另有 finalize 按 `checks/*.json` 汇总的 `pdf_layout`、`pdf_tables`、`pdf_audit`、`verify_quotes`。明细在 `$CASE_WORK_DIR/r01/finish_report.json`。
