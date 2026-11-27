---
name: literature-translation
description: 科研文献翻译。把论文（全文或指定段落区间）译成段落级双语对照：固定段号与原文一一对应，跨页跨栏续段自动拼接，术语表先抽取锁定再全篇强制执行，公式、引用编号、URL/DOI 用占位符保护，译后由脚本核对漏段、数字单位、引用、公式、否定与限定词、术语一致性，并给出需人工确认的清单。用于论文翻译、术语一致性、长文分段翻译、双语对照、译文核验等任务。
metadata:
  version: "0.2.0"
---

# 文献翻译

**原则**：准确优先于通顺。术语全篇一个译名；数字、单位、公式、引用编号原样保留；否定、限定（may/might/suggest）、比较、因果、让步关系不能丢或改强弱；每段译文都能指回原文段号。译不准的地方明确标出，不含糊带过。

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

## 本题流程

### 1. 切段、抽术语、写第一版（2–3 次请求）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/segment.py --units $W/units.jsonl --out $W/segments.json --max-words 1600 && \
python3 $S/glossary.py extract --segments $W/segments.json --out $W/terms.json --top 60 && \
python3 $S/mask.py mask --segments $W/segments.json --out $W/masked.json && \
python3 $S/batch.py --segments $W/segments.json --masked $W/masked.json --list && head -c 3000 $W/terms.json
```
- segment.py 加 `--source <论文的 source_id>`（只翻论文本身，不含 task.md）。task.md 只要求部分章节时加 `--sections "Abstract,2,4"`（按标题开头或节号匹配，可以不连续，子节自动包含）；只要求一段连续区间时用 `--from-unit/--to-unit`。
- 批数控制在 8 批以内：论文很长时把 `--max-words` 提到 2000–2200。
- 结合 terms.json 的候选（挑出出现 ≥2 次的领域术语，一般 10–25 条）和 task.md 给定的术语表，写 `$W/glossary.json`：`[{"src": "attention mechanism", "tgt": "注意力机制", "keep_original": false, "note": "依据"}]`。task 给定的译名必须照用；领域惯用译名优先；基因名、软件名、模型名、缩写（BERT、ResNet）用 `keep_original: true`；首次出现的缩写译为"中文全称（英文缩写）"。
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/common/result_tool.py deliver $W/glossary.json --field glossary --desc "术语表（含译名依据）"
```

### 2. 分批翻译（每批一次请求读 + 一次写）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/batch.py --segments $W/segments.json --masked $W/masked.json --glossary $W/glossary.json --batch B01
```
- 按 B01、B02……顺序，把译文写到 `$W/trans_B01.json`（键名就是 batch.py 最后一行给出的段号）。**占位符 `⟦M3⟧` 原样放在译文中对应的位置**。
- 学术书面语，不增不减；不加译者解释（需要解释的写进 review_items）；`translate: false` 的段（公式、表格）不翻译。
- 衔接：每批开头参考上一批最后一段的译文。
- 每 2–3 批合并还原并更新交付（第一批完成后就做一次，150 秒内有第一版）：
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 -c "import json,glob;d={};[d.update(json.load(open(f,encoding='utf-8'))) for f in sorted(glob.glob('$W/trans_B*.json'))];json.dump(d,open('$W/trans_masked.json','w',encoding='utf-8'),ensure_ascii=False)" && \
python3 $S/mask.py unmask --translations $W/trans_masked.json --map $W/masked.json --out $W/trans.json --report $W/checks/unmask.json && \
python3 $S/assemble.py --segments $W/segments.json --translations $W/trans.json --glossary $W/glossary.json --out-md $W/bilingual.md --out-json $W/alignment.json && \
python3 $S/common/result_tool.py deliver $W/bilingual.md --desc "双语对照（段号锚点、页码）" && python3 $S/common/result_tool.py deliver $W/alignment.json --field aligned_paragraphs --desc "段级对齐"
```
- 交付文件名以 task.md 为准（例如要求 `translation.md` 就把 `--out-md` 改成 `$W/translation.md`，deliver 也用这个名字）。
- 时间不够时按优先级保证：标题、摘要、各节标题、结论、图表题注 → 其余正文；未译段在 alignment.json 中为 `missing`，`note budget_incomplete` 写清段号区间，status=partial。

### 3. 全部译完（或到 660 秒）后检查并返修
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/trans_check.py --segments $W/segments.json --translations $W/trans.json --glossary $W/glossary.json --report $W/checks/trans_check.json
```
- `MISSING_SEGMENT`、`NUMBER_MISSING`、`CITATION_MISMATCH`、`FORMULA_MISMATCH`、`PLACEHOLDER_MISSING`、`TERM_NOT_APPLIED`：在对应的 `trans_Bxx.json` 里逐段修正，再重跑第 2 步的合并命令和本步检查。
- `NEGATION_MAYBE_LOST`、`HEDGE_MAYBE_LOST` 是提示（warn）：回到原句判断；确实丢了就改，没丢（如用"并非""尚不能"表达）就保留，并在 review_items 里写 `{"seg_id", "issue_code", "reason"}` 说明已核对。
- 原文残缺、公式/表格是图片、术语多义无法确定、原文本身有错：写入 `$W/review.json`（`[{"seg_id", "issue", "suggestion"}]`），`result_tool.py set review_items --file $W/review.json`，并 `note human_confirm`。

### 4. result.json
契约没有规定时，建议字段：`scope`（翻译范围、段数）、`aligned_paragraphs`、`glossary`、`coverage`（应译/已译/未译段数，assemble 的 stdout 有）、`fidelity_checks`（`set fidelity_checks --file $W/checks/trans_check.json`）、`review_items`。

## 异常处置
| 情况 | 处理 |
|---|---|
| 文字层缺失、扫描模糊 | 可读部分照常译；不可读段写 material_missing，标【原文不可读】 |
| 公式、表格是图片 | 不翻译其内容，标注位置 |
| 参考文献无法解析 | 参考文献列表默认不译（保留原文），除非 task 要求 |
| 原文残缺、语言混杂 | 按原样处理并写 review_items |
| 术语表内部冲突 | 用 task 给定的；无法决定的写 human_confirm |

## 常见失分（务必避免）
- 一次性翻译长文导致后半段压缩成大意、漏段或重复。
- 同一术语在标题、正文、图注里译法不同。
- "not significant"、"may"、"at least" 等限定被译丢或改强；数字、单位、引用编号漂移。
- 没有段号对照，无法回查。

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
