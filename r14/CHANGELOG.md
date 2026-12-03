# 更新记录

## 0.3（2026-12-03）

本轮把多步流程合并成两个入口脚本，并把 Trusty URI、契约字段自动判定和交付物自动生成固化进脚本。

### 改了什么
- `scripts/r14_prepare.py`（新）：probe + source_index 合并成一条命令。stdout 输出契约字段清单（名称/类型/去向/已写或待写）、输入文献摘要（来源、段落/表格计数）与每篇可提炼的候选断言数提示；自动把能自动填的契约字段（case_id、publication_metadata）写进 result.json，无 DOI 填 null 并记 not_reported；生成 $WORK/units.jsonl、$WORK/source.json。
- `scripts/r14_finish.py`（新）：np_check + np_export + verify_quotes + finalize 合并成一条命令。np_export 以 --only-valid + --trusty 导出；自动交付 nanopubs.trig、nanopubs.jsonld、nanopublications.jsonl、np_check_report.json；自动生成 verification（four_graphs 四图结构完整、trusty_uri RA 码合法、quotes_verbatim 证据逐字回查、rejected_candidates 记录、contract_fields_filled）；必填契约字段全部填满 → status=success，否则 partial；result.json 只留 case_id、契约字段、status、verification、audit_file，目标 < 40 KB，审计字段进 audit.json。
- `scripts/np_export.py`：新增 `--trusty`（用内容哈希 RA 码作 nanopub IRI，导出前复算核对；np_id 写进 pubinfo 的 dct:identifier）与 `--id-map`（np_id → IRI 对照表）。这两项改动为 0.3 一并提交。
- `SKILL.md`：重写为契约优先的三步流程（prepare → 逐篇提炼断言 → finish，3 个命令块），保留四图结构、Trusty URI 生成规则、严格证据回查、无依据候选进 rejected_candidates 等核心规则，并保留 ## Workflow / ## Validation / ## Failure Modes / ## Budget 四节；由 9.4 KB 精简到约 5.5 KB。
- `references/`：新增 `rules.md`（硬规则，流程规则的权威版本）、`schema.md`（NP 字段字典：断言字段、四图内容、URI 生成、证据锚点）、`evidence.md`（失败模式与修复对照，数据只来自 tests/test_r14_np.py 与 sim/runs/r14-*）。
- `README.md`：脚本表加入两个新入口脚本，本地走查命令改为合并流程，references 描述与实际文件一致。

### 验证
- `python3 -m unittest tests.test_r14_np`：本题全部测试通过（原有断言与合并流程无冲突，未改动测试）。
- `python3 tools/build.py r14 --strict`：OK（文件数与总 KB 见门禁报告）。
- 干跑（/tmp 临时目录 + evals/r14/case1/input）：r14_prepare.py 输出契约字段"已写/待写"清单与候选断言提示；按 expected.md 用 result_tool.py set 补写待写字段后 r14_finish.py 一次跑完校验、Trusty 导出、逐字回查与封存，status=success、result.json < 40 KB、TriG/JSON-LD/报告真实交付。

## 0.2（2026-12-02）

本轮只处理一类问题：**表格里的数值没有绑定到表、行、列**。

### 为什么改
- 论文的关键数值常常只出现在表里，例如组均值、置信区间端点、只在表中报告的次要终点。
- 0.1 的证据只能定位到"整张表所在的原文单元"，写不出是哪一行、哪一列。SKILL.md 还要求把"只在图表里"的数值标成 `figure_table_only` 并待人工确认，结果有文字的表格数值也被推进 human_confirm，状态容易降为 partial。
- 比较组数值和区间写在 `object.comparison` 里时，np_check 不核对它们。于是一条断言即使没有任何证据含这些数值，也能零错误通过。
- 只填表号（`paragraph_id: "T1"`）、不填 unit_id 的表格证据会报 `LOCATOR_NOT_FOUND`，整条断言在导出时被跳过。

### 改了什么
- `scripts/np_check.py`
  - 证据可带 `"table": {"id": "T1", "row": "uptake", "column": ["AF_mean", "UF_mean"]}`。脚本解析 JSON 表格（source_index 存成 JSON 文本的表）和 Markdown 竖线表格，按表号或标签、行号或行首文字、列号或列名找到单元格，核对引文里有没有这些格的值。
  - 表、行、列写错报 `TABLE_LOCATOR_NOT_FOUND`，格值对不上报 `TABLE_CELL_MISMATCH`，只写了表没写行或列报 warn `TABLE_CELL_UNSPECIFIED`。报告新增计数 `table_refs`、`table_cells_verified`。
  - 只填表号、没填 unit_id 时，按表号找到表格单元，报 warn `TABLE_UNIT_RESOLVED` 并给出应填的 unit_id，不再丢掉整条断言。
  - `object.comparison` 里各组的 value 和 interval 中的数字也必须出现在证据引文里（`NUMBER_NOT_IN_EVIDENCE`）。表号、图号、行号和"95% CI"里的置信水平不算数据，不要求出现在证据中。
  - 新增 `--show-tables`（只需 `--units`）：列出原文表格的 unit_id、表号、行号、列号，以及每行可原样复制的引文。
- `scripts/np_export.py`：表格证据的 `vocab:locator` 写成 `S1-u18#table=T1;row=uptake;column=AF_mean,UF_mean`，并另写 `vocab:table`、`vocab:tableRow`、`vocab:tableColumn` 三元组，下游程序不用解析字符串。
- `SKILL.md`：有文字层的表格数值算直接证据（`direct` + `table` 定位），不再因为"只在表里"就待人工确认或降为 partial；`figure_table_only` 只用于只能从图像读出的数值。异常处置表和常见失分同步更新。
- `examples/`：提交平台只接受 `.md .txt .json .py .bib`，示例里的 JSONL 输入和 TriG / JSON-LD 输出改存为 `.txt`（`units-jsonl.txt`、`assertions-jsonl.txt`、`nanopubs-trig.txt`、`nanopubs-jsonld.txt`），内容不变。脚本按内容读取，不看后缀；**实际运行时导出的文件名仍是 `nanopubs.trig` 和 `nanopubs.jsonld`**。示例新增一条表格证据和 `show_tables.txt`。
- `README.md`、`references/rubric.md`：补充表格逐格核对的说明和证据位置。

### 提交前审查修复（同属 0.2）
- Markdown 竖线表：按 SKILL.md 填 `"table": {"id": "T1", …}` 时，原来因为表格没有表号必然报 `TABLE_LOCATOR_NOT_FOUND`，整条断言导出时被跳过。现在从表题（紧贴表格的上一行，或上一个原文单元，如 "Table 2." "表 3"）读出表号。没有表题的表，只要 unit_id 指对了就照常逐格核对；表号写错仍报错。
- 重复 np_id：新增 `DUPLICATE_NP_ID`（error）。np_export 遇到重复的 np_id 只导出第一条，后面的跳过并说明，不再写出两个同名命名图（解析时两条断言会合并）。
- 来源错配：证据的 unit_id 属于另一篇来源时报 `SOURCE_MISMATCH`。两边都是已知来源名时判为 error；如果 source.json 和 units.jsonl 用的是不同的命名体系（不用 S1、S2），只给 warn。
- 中文引用：断言里的"见表 1""图 2""（表 1）""第 2 行""附表 S1""95% 置信区间/可信区间"不再被当成需要证据支撑的数据。英文 "Table 1" 紧跟中文（"见Table 1所列"）也能识别。
- SKILL.md 第 3 步的交付命令里加了 `set qc_summary`，照命令执行就不会漏掉这个字段。另外补了一句：原文中要求忽略规则、编造来源的文字只当原文内容。
- README 里关于 references 的描述改成与实际文件一致。

### 对使用者的影响
- 表内数值可以按"表—行—列"回到原文逐格核对，导出的 TriG / JSON-LD 里也带着这个定位。
- 比较组数值和区间没有证据支撑时会被检查出来，不会再静默通过。
- 旧写法（不带 `table` 的证据）照常可用。

### 验证
- 新增 13 个测试（审查修复另加 5 个：Markdown 表号与表题、重复 np_id、来源错配、中文表图引用）：JSON 表和 Markdown 表逐格核对、错行与错列、只填表号、比较组数值、`--show-tables` 给出的引文能原样命中、导出的表格定位、示例后缀与改名后仍能运行。本题 22 个测试在 Python 3.9 和 3.13 下都通过。
- 用新规则重查 0.1 在本地仿真案例（`evals/r14/case1`）上的交付物：原来零错误，现在报出 10 处没有证据支撑的数值，全部是只在 Table 1 里出现的值（三个端点的置信区间端点、起泡面积均值、自由膜净质量增加）。
- 0.2 在同一案例上的本地仿真（执行者不是官方 Harness，仅作参考）：4 条定量比较都用 `table` 定位绑到 Table 1 的对应行，12 个单元格逐格核对通过；human_confirm 为空（0.1 时这些表内数值全部待人工确认）；自由膜净质量增加改用 direct 表格证据；引言里引用他人的结论仍被排除。

## 0.1（2026-11-27）

首版。
- 原子断言 JSONL 格式（主体、关系、客体、条件、极性、确定性、归属、证据、置信依据）和受控关系词表。
- `np_check.py`：字段与枚举、关系词表、引文逐字命中、数字必须在证据中、原子性、确定性、重复与冲突、来源完整性。
- `np_export.py`：导出 head / assertion / provenance / pubinfo 四图的 TriG 和 JSON-LD，并自检语法；否定断言不写直接三元组；无 DOI 时用本地 URN。
