---
name: literature-pdf-parsing
description: 科研文献 PDF 解析与有据问答。先逐条读 output_contract 抠出必填字段和要回答的问题，再用一条命令把论文 PDF（单栏/双栏/多栏、跨页续表、公式、扫描页）解析成按原版面顺序、逐字保真的结构：正文区块、章节、表格（多层表头、续表合并、表注）、公式（编号与上下标）、图题注、脚注、参考文献、逐页清单；每个答案附页码和逐字引文，收尾脚本逐条回查引文、数字和表格单元格。用于 PDF 转结构化结果、阅读顺序修复、表格抽取、公式保真、扫描页标注、基于论文原文回答问题。
metadata:
  version: "0.4.1"
---

# 文献文档解析

**第一件事：逐条读 `/input/case.json` 的 `output_contract`（没有就读 `/input/task.md` 的输出要求），写下每个必填字段的确切名称、期望类型、要交付的文件名，以及 task.md 里要回答的每个问题。** 之后每一步都只为填满并核验这些字段服务。task.md 指定的文件名、格式、页范围优先于本 Skill 的默认值；契约里的字段名一律照抄，不改名、不嵌套。

原则：正文、引文一律取自提取器原文，不改写、不补全；答案只写材料里有的，每条附 `{page, unit_id, quote}`；读不出的地方写明页码、范围和原因，不靠猜。

## 状态含义（两个状态分开记）

- `status`（契约任务是否完成，由 `r01_finish.py` 判定）：必填契约字段都已有效填满、读不出的页已在 `unreadable_regions` 写明原因 → **success**。扫描页、无文字层、原文未报告、图片型表格都是材料缺陷，记进 `uncertainty`，**仍是 success**。`partial` 只用于必填字段缺失、关键工具崩溃且没恢复、预算耗尽主体没做完；`unknown`：材料不足以判断；`refused`：要求越界或会导致编造。
- `parse_status`（解析本身，`r01_prepare.py` 写）：`ok` / `partial`（有无文字层、低覆盖率页）/ `failed`（一页文字也没取到），附各类页码。

## Workflow

每条命令以 `S=/skills/weekly-skill/scripts; W=/app/work;` 开头（变量不跨调用；目录不对就 `ls -d /skills/*/scripts`）。

1. **抠契约（第 1–2 次请求）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/common/probe.py && cat /input/task.md
   ```
   写出清单：字段名 | 类型 | 去向（结果字段 / 交付文件名）| 要回答的问题。PDF 加密时先 `qpdf --decrypt in.pdf /app/work/dec.pdf`，再把 dec.pdf 传给下一步。
2. **一条命令完成机械步骤（150 秒内有第一版结果）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/r01_prepare.py
   ```
   版面解析 → 表格 → 逐页审计 → 渲染预览 → 交付 Markdown 全文（task.md 点名的文件名优先，如 `article.md`）、`blocks.jsonl`、`tables.json`、`tables/*.csv`、`page_inventory.json`、`structure.json`、`previews/`，并把能确定的契约字段直接写进 result.json（blocks、tables、equations、page_inventory、figures、sections、references 等按字段名对应）。stdout 给出每个契约字段的状态（已写 / 待写 / 空）、逐页文字层与覆盖率、异常页、续接、表格、公式和 task.md 里识别出的问题。多个 PDF 时 `r01_prepare.py <PDF>` 指定；只要部分页加 `--pages 3-5`。
3. **优先填满全部契约必填字段**（逐个对照第 1 步清单）
   - **问答类**（answers、qa、findings 等）：用 `show_units.py --grep 关键词` / `--page N` 找原文，每条写成 `{"id","question","answer","evidence":[{"page","unit_id","quote"}]}`；quote 从区块原文逐字复制（≤300 字符，不跨块），答案里的每个数字都要出现在 quote 里。表格类答案再加 `"table","row","column","value"`，四者要和 `tables.json` 一致，quote 引该行所在分段的表格块。原文没有就写 `"answer": "未报告"` 并 `note not_reported`，不推断。骨架在 `$W/r01/questions.json`，写好后 `python3 $S/common/result_tool.py set <契约字段> --file $W/answers.json`。契约要求答案放文件时，文件照写、字段写路径，同时 `set answers --file` 一份并在第 5 步加 `--keep answers`；收尾脚本会把各条证据镜像到根级 `evidence`。
   - **结构类**（已自动写入）：抽查而不是重写。续接接缝逐条读（stdout 的“续接”行）；表格看列名层级、数据行数、表注、分段页码；公式的 `expression` 取 `text_markup`（`n^{−1}`、`p_{a,t}`），编号单列；标题、作者单位、摘要、关键词在 `structure.json`。契约字段名和自动结构不一致时，用 `result_tool.py set <契约字段> --file $W/r01/<对应 json>` 写到契约原名下。
   - **字符串路径字段**：写交付文件的相对路径（prepare 已按契约写好 Markdown 路径）。
4. **只对异常做定向修补**（详细规则见 `references/rules.md`）
   - `unreadable_regions` 里的页：有 tesseract 时 `python3 $S/pdf_layout.py PDF --pages N --ocr force --out-dir $W/ocr`；没有就保留登记，按预览能确认的标签可写进对应字段并注明“目读预览”，看不清的不写。`possible_refs` 列出正文提到但没有题注的图版（如 Plate S1），在页清单里把该页指回引用处。
   - 低覆盖率页：`pdftotext -layout -f N -l N PDF - | head -80` 对照补录。串栏、误连、题注误判：改对应块并 `result_tool.py note change "…" --where 块ID`。
5. **收尾（780 秒前开始，840 秒前结束）**
   ```bash
   S=/skills/weekly-skill/scripts; python3 $S/r01_finish.py
   ```
   核对引文 → 写 7 项 `verification` → 判定 `status` → finalize（审计信息进 `audit.json`）→ 紧凑排版 result.json。按“需要修复”清单改完再跑一次。确实没做完时用 `--status partial --reason "缺了什么"`。最后用两三句话说明交付了什么、哪些页/项需要人工确认。

## Validation（`r01_finish.py` 自动检查，结果在 result.json 的 `verification`）

1. `required_fields_filled`：契约必填字段都有值，问答条目的 `answer` 不为空（“未报告”算已答）。
2. `contract_coverage`：已填契约字段数 / 契约字段总数。
3. `page_range_valid`：所有 `page` 在 1..总页数内，所有 `unit_id` 都存在。
4. `quotes_verbatim`：每条 quote 能逐字回到所指区块（表格行可省略 `|`）；定位不准时给出正确区块。
5. `numbers_grounded`：答案里的每个数字都能在它自己的 quote 里找到。
6. `table_consistency`：逻辑表每行列数一致，`n_rows`、分段行号与数据行一致；`{table,row,column,value}` 与单元格一致。
7. `missing_info_declared`：无文字层、低覆盖率页都在 `unreadable_regions`/`uncertainty` 登记；答“未报告”时 `uncertainty` 有记录。

另外：result.json 不超过 40 KB（数组每项一行；契约没点名的大结构在交付文件里），根级有 `case_id`、全部契约字段、`status`、`verification`、`audit_file`。

## Failure Modes

| 症状 | 处置 |
|---|---|
| prepare 打印“工具失败”某一步 | 已自动降级（无 PyMuPDF 走 pdftotext，表格走词框）；读首条错误，其余步骤照常，`note tool_failure` |
| 契约字段显示“待写” | 第 3 步手写；问答类按格式附证据；不要因为它改 partial，写完再收尾 |
| 第 N 页无文字层、无 OCR | 已进 `unreadable_regions` 和 `uncertainty`，status 仍按契约判定为 success |
| 续接接缝不通顺 / 漏连 | 改两块的 `continued_from`/`continues_in` 和 Markdown，`note change` |
| 表格列错位、续表没合并 | 依据 `pdftotext -bbox-layout -f N -l N` 的词框改 `tables`，保留 `segments` 页码 |
| 公式上下标丢失 | 用 `text_markup`；没有时对照词框高度，无法还原写进 uncertainty |
| finish 报 QUOTE_NOT_FOUND / 数字不在 quote 里 | 换成 stdout 给出的原文句子，或改答案；不要删掉证据来“通过” |
| result.json 超过 40 KB | 精简问答条目的 quote；契约没点名的结构留在交付文件。长论文里契约要求内联的 `blocks` 本身就大，属正常，不要删改 `blocks[].text` |
| 时间到 780 秒还没收尾 | 停止扩展，立即运行 `r01_finish.py` |

## Budget

每个案例 64 次请求、900 秒、单次回复 16k token。第 1、2 步共 3–4 次请求；问答每题 1–2 次查找；长内容先写文件再 `set`，不在一次回复里输出整个 JSON；看原文用 `python3 $S/common/show_units.py --page N | --grep 正则 | --kind caption,table`，不要 cat 整个 blocks.jsonl。`python3 $S/common/clock.py` 看阶段：660 秒后不扩大范围，780 秒后只修 error 并收尾。

## 参考

- `references/rules.md`：多栏、续接、表格、公式、题注、扫描页、证据锚点的硬规则。
- `references/schema.md`：自动字段（blocks、tables、equations、page_inventory、unreadable_regions、parse_status、verification）的字段字典。
- `references/evidence.md`：本地案例和测试的实际运行记录（失败模式与修复对照）。
- `references/rubric.md`：按题面评分点自查的清单。
