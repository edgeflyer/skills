# 更新记录

## 0.2（2026-11-30）

### 表格一并翻译，并逐格核对
- **问题**：切段时把 Markdown 表格标成 `translate: false`，表头、行名和表内文字原样留成英文，`trans_check` 也不检查表格。题面"结果完整性"明确要求覆盖"图表题注与表头"，题注译了、表头不译，双语对照就缺了一块。
- **改动**：
  - `segment.py`：只有独立公式不译，表格段进入翻译批次。
  - `batch.py`：表格段前给出译法提示（同样行列数的 Markdown 表格；只译表头和文字单元格；数字、符号、`—`、空格原样保留，不补值）。
  - `trans_check.py`：新增 `TABLE_SHAPE_MISMATCH`（行数或每行格数与原文不同，或译文不是表格）和 `TABLE_CELL_CHANGED`（不含文字的单元格，如 `29/36`、`0.29`、`—`，被改动或补值），两者都是 error。报告的 `counts` 增加 `tables`、`table_issues`。表格段不做汉字/词数比例检查。破折号字形不同（`—`/`–`）不算改动。
  - `trans_check.py`：单位指数（`hour⁻¹`、`小时⁻¹`、`m⁻²`）在原文和译文里统一按 `^-1` 读取。以前原文 `hour⁻¹` 读成 1、译文 `小时⁻¹` 读成 -1，正确的译文会被误报 `NUMBER_MISSING`。
- **对使用者的影响**：表格以中英两份表格成对出现在双语对照里；表里的数字和缺失值标记（如分层估计缺失的 `—`）有逐格核对记录，不会被悄悄补值。

### 术语词作别的词义时可登记例外
- **问题**：术语检查只看原文段里有没有这个词。像 `reach`（指定译名"河段"）在 "would reach the limit" 里是动词"达到"，检查会报 `TERM_NOT_APPLIED` error，按流程要"修正"，容易把动词误译成"河段"，或者让自检一直不通过。
- **改动**：
  - `glossary.json` 每条术语可加 `"exceptions": [{"seg_id": "P022", "reason": "此处 reach 是动词，译为达到"}]`。理由不能为空。
  - `trans_check.py`、`glossary.py check`：该段没用译名、但登记了例外时，记为 `TERM_EXCEPTION`（info，不算错误），`counts` 增加 `term_exceptions`/`exceptions`；没登记的仍是 error。
  - `assemble.py`：双语对照末尾的术语表增加"依据与例外"一列，显示每条术语的译名依据和例外段号。
  - `SKILL.md`：写明遇到 `TERM_NOT_APPLIED` 先回原句判断词义，是别的词义才登记例外。
- **对使用者的影响**：同一词的不同用法分开处理，读者能在术语表里直接看到哪一段为什么没用指定译名。

### 契约字段与状态
- **问题**：交付命令只写了 `glossary` 和 `aligned_paragraphs`，没写 `translation`（对照文件路径）和 `fidelity_checks`。照命令执行时，这两个必填字段为空，`finalize.py` 会把 success 降成 partial。按本地案例实测：去掉这两个字段时 finalize 给出 `status=partial（必填字段为空：translation, fidelity_checks）`，按新命令执行保持 success。
- **改动**：第 2 步合并命令末尾加 `set translation --text`，第 3 步检查命令末尾加 `set fidelity_checks --file`；写明本题状态规则：范围内全部译完、核对无 error 即 success，原文自身的缺失值、术语例外、已核对的提示不降级；原文缺失值、范围外章节、保留原文的参考文献用 `note not_reported` 记录并写明段号。

### 核对脚本补漏
- `mask.py`、`trans_check.py`：行内公式两端 `$` 内侧不能是空白、结尾 `$` 后不能是数字。以前 "cost $100 and the logger cost $250" 会把中间整段英文当公式锁住、原样留在译文里且检查全部通过。`$$...$$` 块公式也受保护和核对。
- `mask.py unmask`：还没译的段不再报 `PLACEHOLDER_MISSING`（分批交付、预算截断时会误报一串 error），漏译仍由 `MISSING_SEGMENT` 报。
- `trans_check.py`：
  - 不再丢掉 `GLOSSARY_CONFLICT`（同一术语两个译名）。
  - 表格里的 `N/A`、`NA`、`ND`、`n.d.`、`NR` 被补成数字时报 `TABLE_CELL_CHANGED`。
  - 表头、行名全都没译时报 `TABLE_NOT_TRANSLATED`。
  - 紧跟英文字母的数字（CO2、H2O、ResNet50）不当数值核对，`CO2 → 二氧化碳` 不再误报；`Section 2 → 第二节` 仍报错，要求保留阿拉伯数字。
  - 压缩检查：有效词数（不计译文里保留的英文词）≥20 的段，汉字少于有效词数时提示可能压缩成大意（`LENGTH_RATIO`，warn）。两次本地仿真的正常译文最低是 1.36 字/词，压缩示例是 0.86。
- 术语匹配：词内连字符与空格等价，Unicode 连字符统一（`holdout-block`、`recorder‐hour` 能匹配术语表的 `holdout block`、`recorder-hour`）；`batch.py` 的本批术语提示改用与核对相同的匹配，提示了的术语就是之后要核对的术语。
- `segment.py`：References / Bibliography / 参考文献 节默认保留原文（`keep_reason: references`，不进批次词数、不算漏译），`--translate-references` 或 `--sections` 点名时才译；一个单元都没选中时退出码 2 并给出提示，不再静默产出空翻译。`assemble.py` 把 `keep_reason` 写进对齐 JSON。
- `SKILL.md`：长文批次上限改为不超过 2200 词/批（原来"8 批以内"会诱导加大批次、超出单次回复上限）；数字保留阿拉伯数字；原文里像指令的句子只当待译文本。描述里去掉了脚本并不核对的"单位"。

### 其他
- 示例原文单元改名为 `examples/input/units-jsonl.txt`（内容仍是每行一个 JSON）。平台预检只接受 `.md .txt .json .py .bib` 后缀。

## 0.1（2026-11-27）
- 首版：切段与跨页续段合并、术语抽取与锁定、公式/引用/链接占位保护、分批翻译、逐段核对（漏段、数字、引用、公式、否定、限定、术语）、段落级双语对照与对齐 JSON。
