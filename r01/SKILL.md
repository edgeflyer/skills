---
name: literature-pdf-parsing
description: 科研文献 PDF 解析。把真实论文 PDF（单栏、双栏、多栏、跨页表格、公式、扫描页）解析成按原版面顺序排列、逐字保真、结构化的结果：标题、作者单位、摘要、章节层级、段落、图表题注、表格（行列与单元格）、公式及编号、脚注、参考文献；每个区块都指回页码和坐标，读不出的部分如实标注。用于 PDF 转结构化文本、阅读顺序修复、表格抽取、公式与特殊字符保真、扫描件 OCR 等任务。
metadata:
  version: "0.3.0"
---

# 文献文档解析

**原则**：正文文字一律取自提取器原文，**不改写、不润色、不补全**；模型只负责核对顺序、类型、层级和表格结构，以及按 task.md 组织输出。读不出的地方标注原因和位置，绝不猜。

## 运行约定（每一步都适用）

- **脚本目录**：下文的 `$S` 指 `/skills/weekly-skill/scripts`。shell 变量不会跨调用保留，所以每次执行命令都以 `S=/skills/weekly-skill/scripts; W=/app/work;` 开头。若该目录不存在，先运行 `ls -d /skills/*/scripts` 找到实际路径，后续命令都换成它。所有脚本都支持 `--help`。
- **目录**：只读 `/input`；草稿和中间文件放 `$W`（`/app/work`）；交付物放 `/app/output`，其中必须有 `result.json`。
- **事实来源**：只依据输入文件。材料里没有的数值、文献、元数据、软件状态一律不补，标成缺失或未报告。
- **task.md 和契约优先**：task.md 指定的文件名、格式、范围、目标规范，以及 case.json 契约里的字段名，优先于本 Skill 的默认做法。**下文命令里 `--field xxx` 的 xxx 和交付文件名都只是默认值**：契约里有含义相同的字段（例如默认 `merge_decisions`、契约 `dedup_decisions`），就把命令里的字段名换成契约的；task.md 要求的文件名（例如 `article.md`、`translation.md`）就用它的。
- **预算**：每个案例 64 次模型请求、900 秒、单次回复 16k token（含思考）。能合并的命令用 `&&` 合成一次调用；长内容分块写成文件，**不要在一次回复里输出整个 JSON 或整篇稿件**；不要整份读取大文件，用 `show_units.py`、`head`、`grep` 只取需要的部分。
- **时间闸门**：随时 `python3 $S/common/clock.py` 查看阶段。≤150 秒必须把第一份真实结果写进 result.json；660 秒后不再扩大范围；780 秒后只修检查报出的 error；840 秒前必须运行 finalize。
- **写结果**用 `python3 $S/common/result_tool.py`：
  - `deliver 文件或目录 ... [--to 子目录] [--field 字段] --desc "说明"`：复制到 `/app/output`、登记为产物，并可同时把 JSON/JSONL 内容写进 result.json 的字段（**交付文件一律用它，不要手工 cp**）
  - `set 字段 --file X.json`、`append 字段 --file X.jsonl`、`merge --file X.json`（字段名用契约里的原名）
  - `note material_missing|not_reported|conflict|tool_failure|budget_incomplete|human_confirm|change "说明" --where "位置"`
  - `status success|partial|unknown|refused --reason "原因"`
- **状态含义**：success＝task.md 要求的全部完成、自检通过、没有影响主要结论的未决项；partial＝有缺项，或主要结果依赖暂定/估测/待人工确认的内容（reason 写清是哪些）；unknown＝材料不足以作出判断；refused＝要求越界或会导致编造（写明理由）。拿不准时用 partial。
- **记录改动**：每做一处实质修改、合并、暂定映射、删除，都用 `note change` 记一条（做了什么、为什么、在哪里），不要只在最后写一句总结。
- **证据格式**（所有引用原文的地方统一用这 5 个键）：`{"source_id": "S1", "unit_id": "S1-p3-b12", "page": 3, "paragraph_id": null, "quote": "原文逐字短引"}`。PDF 来源填 unit_id 和 page；JSON/XML 来源填 paragraph_id，page 写 null（不编页码）。quote 必须从 `units.jsonl` 里**原样复制**（≤300 字符，不跨段、不带行号前缀）。只来自 .bib/.ris 等书目文件、不在 units.jsonl 里的文字，写进 `basis` 文字说明，**不要放进 quote**。
- **看原文**：`python3 $S/common/show_units.py --section 方法` / `--page 3` / `--grep 关键词` / `--from-order 40 --to-order 80`，每行是 `unit_id | 页码 | 类型 | 段落ID | 原文`，可直接复制定位和引文。

## 第 0 步：盘点（第 1–2 次请求）

```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/common/probe.py && cat /input/task.md
```
probe 打印输入文件、output_contract 字段和可用工具，并写好 result.json 骨架。读完 task.md 后列出：要交付哪些东西、**契约字段的准确名称**、目标格式、范围、明确的限制。然后（除非本题流程另有说明）建原文索引：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/source_index.py
```
生成 `/app/work/units.jsonl`（带 unit_id、页码、章节的原文单元）。

**本题第 0 步只运行 probe.py，不运行 source_index.py**（版面解析会生成更准确的原文单元）。若 probe 显示 PDF `加密`：先试 `qpdf --decrypt in.pdf $W/dec.pdf`（无密码保护时可行）；仍打不开就 `status refused` 或 `partial`，写明原因后直接收尾。

## 本题流程

下文 `PDF` 是 /input 下的论文 PDF 路径。task.md 只要求部分页或某类元素时，在命令里加 `--pages 3-5`。

### 1. 版面解析并交付第一版（150 秒内）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/pdf_layout.py PDF --out-dir $W/r01 --ocr auto --report $W/checks/pdf_layout.json && \
python3 $S/pdf_tables.py PDF --out-dir $W/r01 --report $W/checks/pdf_tables.json && \
python3 $S/pdf_audit.py --pdf PDF --blocks $W/r01/blocks.jsonl --tables $W/r01/tables.json --report $W/checks/pdf_audit.json && \
cp $W/r01/blocks.jsonl $W/units.jsonl && python3 $S/render_pages.py PDF --pages 1-3 --dpi 90 --out-dir $W/r01/previews && \
python3 $S/common/result_tool.py deliver $W/r01/document.md --desc "按阅读顺序的结构化全文（带区块锚点）" && python3 $S/common/result_tool.py deliver $W/r01/tables.json --desc "表格结构（行列、表头层数、续表合并）" && \
python3 $S/common/result_tool.py deliver $W/r01/pages.json --desc "逐页信息（栏数、文字层、乱码率、解析后端）" && python3 $S/common/result_tool.py deliver $W/r01/previews --desc "页面渲染预览" && \
python3 $S/common/result_tool.py deliver $W/r01/tables --desc "每张表的 CSV" && python3 $S/common/result_tool.py deliver $W/r01/blocks.jsonl --field blocks --desc "全部区块（页码、坐标、类型、阅读序号、章节、原文）"
```
- task.md 指定了全文文件名（如 `article.md`）时，交付前 `cp $W/r01/document.md $W/r01/<指定名>` 再 deliver 那个文件。
- 产物：`document.md`（带区块锚点 `<!-- S1-p3-b12 -->` 的结构化全文）、`blocks.jsonl`、`pages.json`（每页栏数、文字层、乱码率、是否 OCR、后端）、`tables.json` + `tables/*.csv`、`previews/`。
- 契约字段名不同（如 `content`、`sections`）时，用 `result_tool.py set <契约字段> --file ...` 写到契约字段名下。

### 2. 质量核对（逐页看问题，不逐字重写）
先看 pdf_audit 的 stdout 和 `pages.json`，按问题逐项处理：
- `LOW_COVERAGE`（某页提取覆盖率 <90%）：`pdftotext -layout -f N -l N PDF - | head -80` 对照，找漏掉的内容（旋转文字、文本框、页边注）；在 `coverage_gaps` 字段记录页码、位置和漏掉的原文（这是对照来源，不作为 quote 证据）。
- 跨页/跨栏续接：pdf_layout 已自动互链（前块没有句末标点、后块以小写西文或汉字接着写且首行不缩进，中间只隔页眉页脚、脚注或图表），前块写 `continues_in`、后块写 `continued_from`，document.md 已合并成一段并保留两个锚点；stdout 的"续接"行和 `checks/pdf_layout.json` 的 `continuations` 列出每处接缝。逐条读接缝是否通顺；漏连（如后块以大写专有名词开头）或误连（如不缩进排版里前段恰好没写句号、下一段以小写开头）时，改 blocks 这两个字段和 document.md，并 `note change`。
- 行尾连字符：脚本已按本文档用词判断——别处写过 `multi-scale` 就保留连字符，`low-`/`cross-`/`state-of-` 这类复合词保留，`inter-`/`polation` 这类排版断字合并，连字符前是数字（`5-fold`）或后面是大写、数字（`COVID-19`）保留。抽查时在 document.md 里搜可疑的连写词（如 `lowfrequency`、`multistep`），对照 `pdftotext -f N -l N PDF -` 的原行；与原文不符时改 `text` 并 `note change`。
- 阅读顺序：用 `show_units.py --page N --no-text` 看块序，再抽查相邻块是否连贯（左栏末尾应接右栏开头，跨页段落应接下一页）。发现串栏时，在 `order_corrections` 字段写"第 N 页块 X 应在块 Y 之后，依据：坐标"，并在 document.md 中调整对应段落的位置。
- 表格：核对 n_rows×n_cols、表头、合并单元格、续表（`continued_from`）；单元格错位时依据坐标（`pdftotext -bbox-layout -f N -l N`）修正 tables.json 并写 change_log。表格是图片时标 `image_table`，不编造单元格。
- 公式：块的 `text_markup` 已按字号和基线把上下标写成 `η_{t}`、`p_{a,t}`、`n^{−1}`（`text` 仍是提取器原文，上下标在里面被压平成 `ηt`、`n−1`）。`equations` 的表达式以 `text_markup` 为准，不要把 `n^{−1}` 读成 n−1；PyMuPDF 按字号和基线判断，pdftotext 后端按词框高度和底边判断，两者结果一致；没有 `text_markup` 的公式块（OCR 页，或公式里确实没有上下标）对照 `pdftotext -bbox-layout -f N -l N` 的词框高度核对。保留希腊字母、运算符和公式编号；无法可靠还原的写进 `unreadable_regions`。
- 题注和图内文字：只有编号后接标点、大写词或括号的才是题注（`Figure 1. …`、`Fig. 2 Water …`、`Table 1 (continued)`、`图 2. …`）；“Figure 1 shows …”“Table 2 lists …”“图1 展示了…”“表1 列出了…”这种正文句是 `paragraph`，留在正文里。图题注旁（题注在图下方时看上方，在图上方时看下方）的坐标轴刻度、图例、图内标签标成 `figure_text`（带 `figure_caption` 指向题注；“Note:”“Keywords:”“注：”开头的行和离题注很远的块不算），document.md 里合成题注前的一行“图内文字”引用，不混进正文。用 `show_units.py --kind caption,figure_text` 抽查；把正文误标成图内文字或漏标的，改 `kind` 并 `note change`。
- 有表格、公式的页面补渲染预览：`python3 $S/render_pages.py PDF --pages 5,7 --dpi 90 --out-dir $W/r01/previews` 后重新 deliver previews。能查看图片时可对照预览，不能时以坐标和 pdftotext 为准，不要声称"已看图确认"。

### 3. 扫描页和异常
- 脚注（`kind: footnote`）排在本页正文之后；带 † 等标记的作者脚注，在结果里写明它对应的署名位置。
- `has_text_layer: false` 的页：有 tesseract 时已自动 OCR（块带 `ocr: true` 和置信度），置信度 <60 的块写 human_confirm。没有 OCR 工具 → 该页进 `unreadable_regions`（原因 `no_text_layer_and_no_ocr`），status=partial。
- 乱码字体（`garbled_ratio` 高）、页码错乱（印刷页码与文件页序不同）、损坏文件：分别写清现象、影响范围和处理方式（`note tool_failure` 或 `note material_missing`）。

### 4. result.json
契约没有规定时，建议字段：
- `document_meta`：页数、各页栏数、是否扫描、是否加密、使用的解析后端（取自 pages.json）
- `structure`：标题、作者与单位、摘要、章节树（层级、编号、起止区块和页码）——用 `show_units.py --kind title,heading` 获取后整理
- `blocks`：按阅读顺序的区块列表（已在第 1 步写入）
- `tables`、`figures`（题注、页码、位置，以及 `figure_caption` 指向它的图内文字块 unit_id）、`equations`（编号、原文 `text`、带上下标的 `text_markup`、unit_id、页码和 bbox）、`footnotes`、`references`
- `unreadable_regions`、`coverage`（每页覆盖率，取自 pdf_audit 报告）、`order_corrections`、`coverage_gaps`

## 异常处置
| 情况 | 处理 |
|---|---|
| 加密 PDF | 试 qpdf 解密；不行则 refused/partial，说明原因 |
| 无文字层扫描件 | OCR；无 OCR 工具则标 unreadable，partial |
| 图片型表格 | 标 image_table，给出页码和位置，不编造单元格 |
| 乱码字体 | 保留原样并标 garbled，必要时 OCR 该页对照 |
| 页码错乱 | 同时记录文件页序和印刷页码 |

## 常见失分（务必避免）
- 把双栏按行拼接（左右栏串句）；页眉页脚、行号混进正文。
- 用模型"重写"全文导致措辞、数字、符号与原文不一致。
- 表格行列错位、合并单元格丢失、续表被拆成两张无关的表。
- 读不出的地方用常识补齐；给不出页码和区块位置。

## 收尾（最后 3 次请求，780–840 秒之间开始）

1. 核对引文（交付物里含 quote 的 JSON/JSONL 也一并核对）：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/verify_quotes.py --json /app/output/*.json*
```
   `QUOTE_NOT_FOUND` 要么改成原文里真实存在的句子（stdout 给出了最接近的原文），要么删掉该证据并把结论降级；`WRONG_LOCATOR` 改正 unit_id/页码。
2. 封存：
```bash
S=/skills/weekly-skill/scripts; python3 $S/common/finalize.py
```
   finalize 会补齐缺失的契约字段、汇总所有检查结果到 `self_check`、登记产物、补渲染预览、写入来源哈希和用时。
3. 最后用两三句话说明：交付了什么、哪些没完成、哪些需要人工确认。
