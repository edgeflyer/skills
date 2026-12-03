# 硬规则（r01 文献文档解析）

SKILL.md 的 Workflow 第 3、4 步按这些规则核对和修补。每条都写了“脚本已做什么”和“模型要做什么”，避免重复劳动。

## 1. 契约与状态

| 规则 | 说明 |
|---|---|
| 契约字段照抄 | 字段名、类型、文件名以 `output_contract` 和 task.md 为准；`r01_prepare.py` 只按字段名和说明自动对应，对应不上的显示“待写”。 |
| 数组/对象内联，字符串写路径 | 契约要求 array/object 的字段内联写入 result.json；要求 string 的写交付文件的相对路径（如 `article.md`）。 |
| status 与 parse_status 分开 | `parse_status` 如实记录解析情况（ok/partial/failed）；`status` 只看契约任务：必填字段都有效填满 → success。扫描页、无文字层、原文未报告、图片型表格是材料缺陷，写进 `uncertainty`，不改 status。 |
| partial 的唯一理由 | 必填字段缺失、关键工具崩溃且没恢复、预算耗尽主体没做完。reason 写清缺了什么。 |

## 2. 阅读顺序与多栏

| 规则 | 脚本已做 | 模型要做 |
|---|---|---|
| 通栏块（标题、署名、摘要、跨栏图表）先读，再左栏、后右栏 | `pdf_layout.py` 按坐标分栏、带内先左后右 | 抽查每页第一块和换栏处是否连贯 |
| 页眉、页脚、印刷页码不进正文 | 标为 `header_footer`；不进 `blocks` 字段，记在 `page_inventory` 的 `headers`/`footers`，印刷页码写 `printed_page` | 印刷页码和物理页序不一致时两者都保留 |
| 跨页、跨栏续接段落 | 前块无句末标点、后块小写或汉字续写且首行不缩进时互链 `continues_in`/`continued_from`，Markdown 合并成一段并保留两个锚点 | 逐条读 stdout 的“续接”行；漏连、误连就改这两个字段并 `note change` |
| 行尾连字符 | 按本文档用词判断：复合词（`low-frequency`、`5-fold`、`COVID-19`）保留，排版断字合并 | 搜可疑连写词，对照 `pdftotext -f N -l N` 的原行 |

## 3. 表格

| 规则 | 说明 |
|---|---|
| 逻辑表 | 跨页续表合并成一张，`segments` 记每段的页码、bbox、表格块和题注块 unit_id、数据行号范围；第二段带“(continued)”题注时保留在 `segments[1].caption`。 |
| 多层表头 | `header_rows` 保留原始各层；`columns` 把上层合并单元格向右继承后用“ / ”连接（如 `Mean absolute error (cm) / Raw`）；`column_groups` 记上层分组覆盖的列。 |
| 重复表头不算数据行 | 续表页重复的表头去掉，`n_rows` 只数数据行。 |
| 表注 | 紧跟表格、以 Note/注/上标字母开头的块写进 `notes`（带 unit_id、页码）。 |
| 单元格答案 | 问答里引用表格时写 `table`、`row`（行首单元格或 1 起的行号）、`column`（列名或其末层）、`value`，四者必须与 `tables` 一致；quote 引该行所在分段的表格块，可省略单元格分隔符。 |
| 图片型表格 | 只给位置和题注，标 `image_table`，不编单元格。 |

## 4. 公式与特殊字符

| 规则 | 说明 |
|---|---|
| 上下标 | `text` 是提取器原文（上下标被压平，如 `ηt`、`n−1`）；`text_markup` 按字号和基线还原（`η_{t}`、`p_{a,t}`、`n^{−1}`）。`equations[].expression` 取 `text_markup` 去掉编号。 |
| 编号 | 行尾 `(1)`、`(2a)` 单独写进 `number`；没有编号写 null，不编。 |
| 符号保真 | 保留希腊字母、运算符（−、×、Σ、≤）和绝对值竖线；原版没写的求和上下限不补。 |

## 5. 题注、图和脚注

| 规则 | 说明 |
|---|---|
| 题注 | 编号后接标点、大写词或括号的才是题注（`Figure 1. …`、`Table 1 (continued)`、`图 2. …`）；“Figure 1 shows …”“图1 展示了…”是正文。 |
| 图内文字 | 坐标轴、图例、图内标签标成 `figure_text` 并指向题注（`figure_caption`）；`figures[].region_bbox` 是题注和图内文字的外接框。 |
| 脚注 | `footnote` 排在本页正文之后；带 †、* 的作者脚注要能对应到署名处的同一符号。 |

## 6. 扫描页、无文字层页、异常文件

| 情况 | 处理 |
|---|---|
| 无文字层、有 tesseract | `pdf_layout.py --ocr auto` 自动 OCR，块带 `ocr` 和置信度；置信度 < 60 的写 human_confirm。 |
| 无文字层、无 OCR | 页面进 `unreadable_regions`（原因 `no_text_layer_and_no_ocr`、整页 bbox、预览路径、接手方式）和 `uncertainty.material_missing`；`page_inventory` 仍登记这一页。正文提到但没有题注的图版（`possible_refs`，如 Plate S1）就是这页的候选，把页清单指回引用处。按预览能确认的标签可以写，注明“目读预览”；看不清的不写，不凭图推断数值。 |
| 低覆盖率（< 0.90） | 进 `unreadable_regions`（原因 `low_coverage`），用 `pdftotext -layout` 对照补录漏掉的旋转文字、文本框、边注。 |
| 乱码字体 | 保留原样，页状态 `garbled`，必要时 OCR 该页对照。 |
| 加密 PDF | `qpdf --decrypt` 后再解析；打不开就 `status refused` 或 `partial` 并写明原因。 |

## 7. 证据锚点

- 每条答案的证据写 `{"page", "unit_id", "quote"}`（可加 `source_id`、`paragraph_id`）。`unit_id` 形如 `S1-p3-b8`（第 3 页第 8 块），Markdown 全文里有同名锚点 `<!-- S1-p3-b8 -->`。
- quote 从区块原文逐字复制，≤300 字符，不跨块，不改标点和大小写。
- 答案里的每个数字都要出现在它自己的 quote 里；单位换算、四舍五入后的数字不算原文数字。
- 坐标一律是 PDF 点，左上角为原点，`[x0, y0, x1, y1]`。
