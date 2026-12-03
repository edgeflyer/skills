---
name: literature-pdf-parsing
description: 科研文献 PDF 解析与有据问答专家手册。先读 output_contract 抠出必填字段、交付文件名与问题，再一条命令解析单/双/多栏、跨页续表、公式、图题注与扫描页，按原版面顺序逐字输出正文、章节、表格、公式、题注、脚注、参考文献与逐页清单；答案区分原文直引、可复算推导与未报告并附页码与逐字引文，收尾脚本回查引文、数字、表格单元格、交付路径与文档质量。用于 PDF 结构化解析、阅读顺序修复、表格公式保真、扫描页标注、有据问答与解析稿核改。
metadata:
  version: "0.5.0"
---

# 文献文档解析

**第一件事：逐条读 `/input/case.json` 的 `output_contract`（无则读 `/input/task.md`），写下每个必填字段的确切名称、类型、交付文件名与待答问题。** `task.md` 指定的文件名、格式与页范围优先于默认值；契约字段名照抄，不改名、不嵌套。

底线：正文与引文一律取自提取器原文，不改写、不补全、不编造；每条答案附 `{page, unit_id, quote}`；读不出的区域写明页码、范围与原因，不靠猜补齐。

## 状态含义（双状态分离）

- `status`（契约完成度，`r01_finish.py` 判定）：必填字段有效填满、不可读页已进 `unreadable_regions` → **success**。扫描页、无文字层、原文未报告、图片型表格、客观无表/公式属材料特征，记入 `uncertainty` 或留 `[]`，**仍是 success**。`partial` 仅用于必填缺失、关键工具崩溃未恢复、预算耗尽未完；`unknown` 为材料不足；`refused` 为要求越界或致编造。
- `parse_status`（解析状态，`r01_prepare.py` 写）：`ok` / `partial`（含无文字层、低覆盖率或降级页）/ `failed`（全篇无文字块），附各类页码范围。

## Workflow

每条命令以 `S=/skills/weekly-skill/scripts; W=/app/work;` 开头（不跨调用；目录不对用 `ls -d /skills/*/scripts`）。

1. **抠契约（第 1–2 次请求）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/common/probe.py && cat /input/task.md
   ```
   列出：字段名 | 类型 | 去向（内联 / 文件名）| 问题与页范围。加密 PDF 先 `qpdf --decrypt in.pdf /app/work/dec.pdf`；打不开则记 `refused`/`partial` 并写原因。
2. **一条命令完成机械步骤（150 秒内出初版）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/r01_prepare.py
   ```
   串行执行：版面解析 → 表格与续表 → 逐页审计 → 预览渲染 → 交付 Markdown（`task.md` 点名优先如 `article.md`，默认 `document.md`）、`blocks.jsonl`、`tables.json`、`tables/*.csv`、`page_inventory.json`、`structure.json`、`previews/`，并自动写入可确定契约字段。多 PDF 传 `<PDF> --work $W/<sub_dir>` 分开跑；局部页加 `--pages 3-5`。
3. **填满必填字段并按领域原则核对**
   - **问答类**（`answers`/`qa`/`findings`）：用 `show_units.py --grep 词` / `--page N` / `--kind table,caption` 查原文，按 `$W/r01/questions.json` 填好后 `python3 $S/common/result_tool.py set <契约字段> --file $W/answers.json`。若要求答案写独立文件，文件照写、字段写相对路径，同时可 `set answers --file` 并收尾加 `--keep answers` 让脚本回查。
   - **结构类**（已自动写）：按五大原则定向抽查；字段名与自动键不一致时 `result_tool.py set <契约字段> --file $W/r01/<对应 json>` 写回契约原名。
   - **字符串路径字段**：写 `/app/output` 内实存的相对路径（Markdown 路径 prepare 已写）。
4. **定向修补异常页与局部版面**
   - `unreadable_regions` 无文字层页：有 tesseract 时 `python3 $S/pdf_layout.py PDF --pages N --ocr force --out-dir $W/ocr`；无 OCR 留登记，预览清晰标签可补并注“目读预览”，模糊处不写。借 `possible_refs` 把无题注图版页（如 `Plate S1`）指回正文引用。
   - 低覆盖率（`< 0.90`）用 `pdftotext -layout -f N -l N PDF - | head -80` 补录旋转字/边注；乱码页标 `garbled`。串栏、误连、错列改对应块并 `result_tool.py note change "…" --where 块ID`。
5. **收尾核验（780 秒前启动，840 秒前结束）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/r01_finish.py
   ```
   运行 7 项核心核验 + 交付路径实存检查 + Markdown 非阻断质检 → 判 `status` → finalize（审计拆入 `audit.json`）→ 紧凑排版 `result.json` → 镜像证据至根级 `evidence`。按“需要修复”修完重跑；确实未完才传 `--status partial --reason "…"`。最后两三句说明交付物与需人工确认项。

## 领域方法论

### 1. 多栏版面与阅读顺序修复原则
- **通栏与分栏**：先读通栏块（标题、署名、摘要、跨栏标题/图表），再按水平带从上到下、带内单/双/三栏从左到右逐栏读完，严禁跨栏拼行。`footnote` 排本页正文后，带 `†`/`*` 的作者脚注须对应署名符号。
- **剥离装饰与页码映射**：重复页眉、页脚、行号、水印标 `header_footer`，不进 `blocks`，记入 `page_inventory.headers`/`footers` 与 `blocks.jsonl`。物理页 `page`（1 起）与印刷页 `printed_page`（如 41–44、罗马数字）不一致时并存。
- **连字符断词 vs 复合词**：行尾排版断字合并（`inter-/polation` → `interpolation`）；真实复合词保留连字符——服从文档别处写法，数字前缀（`5-fold`）、后接大写/数字（`COVID-19`、`Navier-Stokes`）或复合前段配非后缀词根（`low-frequency`、`cross-sectional`）均保留，可疑处用 `pdftotext -f N -l N` 核原行。
- **浮动体不打断续接**：跨栏/跨页或隔着浮动图表/题注/脚注的正文，前块无句末标点且后块小写或汉字续写、无首行缩进（≤0.8 字号）时互链 `continues_in`/`continued_from`，Markdown 合并并留双锚点（`<!-- S1-p1-b15 -->` 与 `<!-- S1-p2-b3 续接 ... -->`）；有缩进或已收句则不连。逐条核 stdout“续接”行。

### 2. 复杂表格与跨页续表保真原则
- **多层表头与合并单元格**：`header_rows` 留原各层；`columns` 把上层合并单元格向右展开并用 `" / "` 命名（如 `Mean absolute error (cm) / Corrected`），`column_groups` 记上层覆盖列。
- **跨页续表核验**：续表合并为逻辑表（`T1+T2`），`segments` 记各段页码、bbox、`table_unit_id`、`caption_unit_id`、续表题注（`Table 1 (continued)`）与 `data_rows`。核三项：列数等于 `n_cols`；续页重复表头已删、`n_rows` 仅计数据行；各段 `data_rows` 连续且止于 `n_rows`。
- **强制绑定表注**：紧跟表格、以 `Note`/`Source`/`注：` 或上标（`a`/`*`/`†`）开头的块绑定至 `notes`。答题前必读表注，防丢单位、倍率（`×10³`）、缩写与显著性标记（`*`/`†`）。破折号 `—`/空值原样保留；图片型表格标 `image_table: true` 与题注位置，不编单元格。

### 3. 公式、图题注与扫描/图片页处理原则
- **公式编号与符号**：`text` 留原文，表达取 `text_markup`（`η_{t}`、`p_{a,t}`、`n^{−1}`，防 `n−1` 误为减法）；`equations[].expression` 去行尾编号，`(1)`、`(2a)` 单列进 `number`（无则 `null`）。保留希腊字母、运算符（`×`、`Σ`、`≤`）及真负号 `−` 与 `-` 区别；不补未印上下限。
- **图题注与图内文字**：编号后接标点、大写词或括号才算题注（`Figure 1. …`、`图 2. …`）；“Figure 1 shows …”“图1 展示了…”为正文。坐标轴、图例与短标签标 `figure_text` 并通过 `figure_caption` 指向题注，外接框入 `figures[].region_bbox`。
- **文字层 vs OCR/目读预览**：严分来源——原生文字层抽取、OCR（带 `ocr: true` 与 `ocr_conf`，`< 60` 标人工复核）、无 OCR 预览目读（显式注明“目读预览”）。模糊/无文字层扫描页、图片型表格与无标值图表严禁猜测，完整登记至 `unreadable_regions`（页码、bbox、原因、预览、接手方式、`possible_refs`）与 `uncertainty`。

### 4. 有据问答与数值严密性原则
- **三类回答分层**：
  1. **原文直接事实**：附 `evidence: [{"page", "unit_id", "quote"}]`，单块逐字复制（≤300 字），答案中每个数字须在 `quote` 内（换算/四舍五入不算原文数字）。
  2. **可复算推导值**：仅当原文两处以上数据可确定性复算时给出；写明公式、标“由原文数据推导计算”，并为每处源数据附逐字 `quote`。
  3. **原文未报告**：写 `"answer": "未报告"` 并登记 `uncertainty.not_reported`，不外推。
- **防串行串列与范围核对**：表格答案须写 `table`/`row`/`column`/`value` 与 `tables.json` 一致，`quote` 引该行分段表格块（可省 `|`）并核表注单位。多 PDF 或 `--pages` 任务严核来源文件（`source_id`）及物理/印刷页范围，不跨文件混引。

### 5. 多任务体裁自适应
- **完整 PDF 结构化转 Markdown/JSON**：核 `blocks` 顺序与续接、`tables` 续表与表注、`equations` 上下标、`page_inventory` 印刷页码及 Markdown 完整性。
- **定向有据问答**：prepare 后集中预算于 `show_units.py` 检索、逐字取证、核表四元组与表注、填满 `answers`/`qa`。
- **专项表格/公式/参考文献提取**：深核专项字段（表头/CSV/表注、`text_markup`/编号、文献跨栏断行）；原文无该类元素保留 `[]` 不硬凑。
- **已有解析稿纠错核改**：以原 PDF 文字层、`pdftotext -bbox-layout` 词框与预览为基准逐项修正草稿，附原文证据并 `note change`。
- **独立文件 vs 内联字段**：`array`/`object` 内联入 `result.json`；`string` 路径先落盘 `/app/output/<相对路径>` 再填路径（优先 `task.md` 文件名）。

## Validation（`r01_finish.py` 自动核验）

摘要写入 `result.json` 的 `verification`，明细在 `$CASE_WORK_DIR/r01/finish_report.json`：

1. `required_fields_filled`：必填字段有效填满、问答 `answer` 非空（“未报告”算已答；无表/公式或全扫描已登记允许 `[]`）。
2. `contract_coverage`：已填契约字段数 / 总数。
3. `page_range_valid`：`page` 在 `1..总页数` 内，`unit_id` 存在。
4. `quotes_verbatim`：`quote` 逐字回查至对应块（表格行可省 `|`）；错位提示正确块；核 `blocks[].text` 未改。
5. `numbers_grounded`：答案数字均在 `quote` 中；若因截断漏在同块原文，提示原句供补入 `quote`。
6. `table_consistency`：逻辑表列数、`n_rows`、分段 `data_rows` 及 `{table,row,column,value}` 一致。
7. `missing_info_declared`：无文字层/低覆盖率页已进 `unreadable_regions`/`uncertainty`；“未报告”已登记 `uncertainty`。
8. `deliverables_exist`：`result.json` 交付路径字段在输出目录实存，缺失报入“需要修复”。
9. `markdown_quality`（非阻断 warning，不改退出码与 `status`）：查 Markdown 非空、代码围栏闭合及大量 `\ufffd` 乱码位置供人工/OCR 复核。

根级精简：`result.json` ≤ 40 KB（契约内联 `blocks` 致长论文超大属正常，勿删改 `blocks[].text`），含 `case_id`、契约字段、`status`、`verification`、`audit_file`；审计在 `audit.json`。

## Failure Modes

| 症状 | 处置 |
|---|---|
| prepare 报“工具失败” | 已降级（pdftotext/词框）；看首错，其余照常并 `note tool_failure` |
| 契约字段“待写” | 第 3 步手写并附证据；不改 `partial`，填满再收尾 |
| 纯扫描 / 无文字层页 | 进 `unreadable_regions` 与 `uncertainty`，契约满则 `status=success` |
| 续接不通或误连 | 改 `continued_from`/`continues_in` 与 Markdown，`note change` |
| 表格错列或续表未合 | 据 `pdftotext -bbox-layout -f N -l N` 词框修 `tables`，留 `segments`/`notes` |
| 公式上下标/负号丢失 | 取 `text_markup`；无则对词框高度，难还原记 `uncertainty` |
| QUOTE_NOT_FOUND / 数字漏引 | 提示数字在同块某句时扩 `quote` 纳入原句；否则改答案，严禁删证据 |
| 交付文件缺失 / MD 质检 warning | 补文件或闭合围栏；`\ufffd` 乱码核原文/OCR 后记 `uncertainty` |
| result.json > 40 KB | 精简 `quote`、非契约结构放文件；内联 `blocks` 超大勿删原文 |
| 到 780 秒未收尾 | 停止扩展，立即运行 `r01_finish.py` |

## Budget

单案例 64 请求、900 秒、单回复 16k token。第 1–2 步 3–4 请求；问答每题 1–2 检索；长内容写文件再 `set`；查原文用 `python3 $S/common/show_units.py --page N | --grep 正则 | --kind caption,table`，不 `cat` 整份 `blocks.jsonl`。`python3 $S/common/clock.py` 控时：660 秒不扩面，780 秒收尾。

## 参考

- `references/rules.md`（硬规则）· `references/schema.md`（字段字典）· `references/evidence.md`（运行记录）· `references/rubric.md`（评分自查清单）
