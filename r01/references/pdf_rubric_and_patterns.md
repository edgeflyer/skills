# 文献解析核对清单与跨学科异常模式库

本参考文件提供 5 个核心核查模板，供精读 `/app/work/clean_document.md`、`/app/work/tables_and_equations.md` 及消解 `/app/work/verify_report.json` 警告时逐项对照。

---

## 一、多栏版面与阅读顺序核对模板

| 检查点 | 目标现象 | 常见错误症状 | 修复依据与核查动作 |
|---|---|---|---|
| 通栏与分栏边界 | 标题、作者、摘要通栏先读，正文先左栏后右栏 | 右栏首行混入左栏段尾；三栏学术简报中间栏被跳过 | 对照 `page_inventory.json` 的 `columns` 与 `blocks.jsonl` 中 `bbox[0]` 横坐标；若串栏，拆按水平带重排 |
| 页眉页脚与行号 | 期刊名、页眉页码、行号标为 `header_footer` 不进正文 | 评审稿左边缘行号 `1 2 3 ...` 被拼进正文句中，或奇数/偶数页眉打断跨页续段 | 在 `clean_document.md` 搜孤立连续数字或重复期刊抬头；保留 `printed_page` 与物理 `page` 双映射 |
| 跨栏/跨页续接 | 前段无句末标点 + 后段小写/汉字 + 无首行缩进 → 合并并留双锚点 | 漏连导致整句腰斩；或前页末尾漏标点而下页首行缩进的新段被强行拼成一句 | 核查 `structure.json` 的 `continuations` 列表；重点看 `break` 字段与 `joint` 接缝语义是否通顺 |
| 行尾连字符 | 排版断字合并（`inter-polation` → `interpolation`），复合词保留（`5-fold`、`low-frequency`、`COVID-19`） | 复合词被错合并成 `5fold`/`lowfrequency`/`COVID19`，或断词留多余 `-` | 在 `clean_document.md` 搜索异常连写长词，用 `pdftotext -f N -l N PDF -` 核对原始行尾 |
| 脚注与作者对应 | `*`、`†`、`‡` 通信脚注排在本页正文最后 | 脚注插在两栏中间，或上标符号丢失导致无法匹配通信作者 | 检查每页末段之后 `kind == "footnote"` 区块与正文首页署名处符号是否一致 |

---

## 二、复杂表格与跨页续表核对模板

1. **多层表头检查**：核对 `tables_and_equations.md` 中列名是否已按 `父列 / 子列` 显式展开（例如 `95% CI / Lower`、`95% CI / Upper`），避免两列同名 `Lower`/`Upper` 造成歧义。
2. **跨页续表核对三要素**：
   - 逻辑表 `segments` 中每一段的 `page` 与 `table_unit_id` 是否连续对应；
   - 第 2 页起重复印出的表头是否已从 `rows` 数据行中剔除（`n_rows` 不虚高）；
   - 末段 `data_rows[1]` 是否等于 `n_rows`，且每行长度均等于 `n_cols`。
3. **表注与特殊符号检查（防掉坑必查）**：
   - 核对表格正下方紧邻段落中以 `Note`、`Source`、`Abbreviations`、`注：` 或上标字母开头的行是否均收入 `Table Notes`；
   - 确认答案中是否已正确套用表注里的缩放倍率（`×10³`、`%`、`per 1000`）、检验阈值（`* p < 0.05`）和方向记号（`↑`/`↓`）；
   - 原文中的 `—`、`–`、`N/A`、`<LOD`、`<0.001` 一律原样保留，绝不改写为 `0`。

---

## 三、公式、图题注与扫描页处理模板

### 1. 公式保真核对
- 检查 `tables_and_equations.md` 下半部分全部公式：
  - `expression` 是否取自 `text_markup`（例如 `x_{i,t}`、`R^{2}`、`n^{−1}`），而非压平后的 `xit`、`R2`、`n-1`；
  - 行尾编号 `(1)`、`(2a)` 是否已分离进 `number` 而没有残留在 `expression` 末尾；
  - 希腊字母（`α, β, γ, θ, λ, μ, σ, η, Δ, Σ`）与负号 `−`（U+2212）是否因字体映射丢失或变乱码 `\ufffd`。

### 2. 图题注与图内文字核对
- 排查 `structure.json` 的 `figures`：确认 `"Figure 1 shows ..."`、`"表 2 列出了..."` 等正文叙述句未被误收入 `figures`；确认纯位图附图（无文字层页面）未因 `figure_text` 贪心扩大范围而把上方的页顶日期或普通段落误划入图标签。

### 3. 扫描页 / 图片表 / 图表目读规范
- 对 `page_inventory.json` 中 `pages` 标记为 `no_text_layer_and_no_ocr`、`low_coverage` 或 `garbled` 的页面：
  1. 若环境存在 `tesseract`，用 `PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/pdf_layout.py "$PDF" --pages N --ocr force --ocr-lang eng --out-dir /app/work/ocr` 尝试 OCR；置信度 `< 60` 的文本附带人工复核提醒。
  2. 无 OCR 时查看 `previews/page-NNN.png`（缺页可用 `/skills/weekly-skill/scripts/render_pages.py "$PDF" --pages N --dpi 120 --out-dir /app/work/previews_extra` 补渲染）：清晰可读的标题、图例文字、坐标轴标签或图片表头可补充摘录并**必须注明 `"来源：目读预览 page-NNN.png"`**；模糊数字或纯曲线趋势点严禁肉眼估读！
  3. 对正文提及但未抓到独立题注的标签（`structure.json` 中的 `possible_refs`，如 `Plate S1`），在 `unreadable_regions` 和 `uncertainty` 中建立对应关联。

---

## 四、有据问答取证与派生复算模板

```json
{
  "id": "Q_direct",
  "question": "实验组与对照组的总样本量分别是多少？",
  "answer": "实验组 120 例，对照组 118 例，合计 238 例（由原文两数相加推导计算：120 + 118 = 238）。",
  "evidence": [
    {"page": 2, "unit_id": "S1-p2-b5", "quote": "We enrolled 120 patients in the intervention arm."},
    {"page": 2, "unit_id": "S1-p2-b6", "quote": "The control arm comprised 118 matched participants."}
  ]
}
```

**自检口诀**：
- **原文直引**：答案里的每个阿拉伯数字/百分比/科学计数法，是否都已出现在 `quote` 里？若仅漏在 `unit_id` 同块别句，立即扩展 `quote` 纳入该原句（消解 `NUMBER_IN_UNIT_NOT_QUOTE` 警告）。
- **一步派生**：若涉及求和、差值、比值、百分比变化、均值或常规四舍五入，是否列明了计算式并把每个源数字所在句都附进了 `evidence`？
- **未报告**：材料真未提供或位于不可读扫描页时，是否明确答 `"未报告"` 并在 `uncertainty` 中登记对应条目？
- **防误操作**：对 `verify_report.json` 的任何 `warning`，**严禁通过删掉 `evidence` 或删掉答案数字来“消警”**，必须回到 `/app/work/blocks.jsonl` 或 `tables_logical.json` 核实修正。

---

## 五、四类任务体裁快速核对清单

1. **完整 PDF 转 Markdown/JSON**：确认 `clean_document.md` 无页眉混入、双栏不串栏、跨页续接完整、所有交付文件真实存在于 `/app/output/` 且无未闭合围栏或乱码替换符。
2. **定向有据问答**：核实 `contract_summary.json` 中 `task_questions` 全覆盖、表内数值已核表注倍率与方向、多 PDF 来源按 `source_id` 隔离。
3. **专项表格/公式提取**：确认多层表头均以 `父列 / 子列` 展开、跨页续表已去重表头且行号连续、公式编号与 `text_markup` 上下标无丢失；原文确无时合法保留 `[]`。
4. **已有解析稿纠错核改**：对照 `/app/work/blocks.jsonl` 与 `pdftotext -bbox-layout` 逐项修补草稿错漏，并附回溯引文。

