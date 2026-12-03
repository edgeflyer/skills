# 失败模式与修复对照（r14）

**数据口径**：本文件只引用两类可亲自复核的数据——`tests/test_r14_np.py` 的断言与代码（2026-12-03 读自仓库当前工作树）和 `sim/runs/r14-*` 三个本地仿真交付物（读自各运行目录的 result.json / checks/*.json）。背景脉络参考 `docs/handoff/r14.md`，但数字均在 sim/runs 里逐一核实。本地仿真的执行者是 agy（本地环境），不是官方评测 Harness，结果只作参考。

## 一、测试证实的失败模式与修复（tests/test_r14_np.py）

| 失败模式 | 表现（测试与错误码） | 修复 |
|---|---|---|
| 表内数值未绑定到 表/行/列 | `R14Table.wrong_row`：table 行写错（hr 行 drug 列）→ `TABLE_CELL_MISMATCH`，报告 ok=false | 证据写 `table: {id, row, column}`，np_check 按行首文字/列名定位逐格核对 |
| 表里没有所指列 | `R14Table.wrong_column`（column=dose）→ `TABLE_LOCATOR_NOT_FOUND` | 列名从 `np_check.py --units … --show-tables` 输出原样取 |
| 只填表号、不填 unit_id | `R14Table.table_id_only`（unit=None, paragraph="Table 1"）→ 报 `TABLE_UNIT_RESOLVED`（warn）并给出应填 unit_id，仍 ok | 把提示的 unit_id 填进证据；表号不再导致整条断言被跳过 |
| 比较组数值/区间只在 object.comparison 里、quote 没有 | `R14Table.comparison_unbound`：interval "95% CI −10.1 to −6.9 mmHg" → 4 条 `NUMBER_NOT_IN_EVIDENCE`（132.4、140.9、−10.1、−6.9）；表号、行号、"95"置信水平不误报 | quote 补表格行（含各格值），或把区间写进带数字的原文句 |
| Markdown 表无表题 | `R14Review.md_anonymous`（unit_id 指对）→ ok，table_cells_verified=2 | 无表题按 unit_id 放行，逐格核对照常 |
| 表题在表格上一单元 | `R14Review.md_caption_unit`（表 3 题注与表格分属两个单元）→ ok，`TABLE_UNIT_RESOLVED`，cells=2 | np_check 从上一单元读表号 |
| 表号写错 | `R14Review.md_wrong_id`（表 T2 写 T1）→ `TABLE_LOCATOR_NOT_FOUND` | 表号以 --show-tables 输出为准 |
| np_id 重复 | `R14Review.duplicate_id` → `DUPLICATE_NP_ID`（error）；np_export 只导出第一条（stdout "导出 1 条，跳过 1 条"，TriG 里 `/NP030#Head> {` 只出现 1 次） | 每条断言唯一 np_id |
| unit_id 与 source_id 属不同来源 | `R14Review.cross_source` → `SOURCE_MISMATCH`（error）；两套命名体系不同时只给 warn（named 仍 ok） | 证据 source_id 与 unit 所属来源保持一致 |
| 断言数字与 quote 不符 | `R14.bad`（NP101：9.5 vs 8.5）→ `NUMBER_NOT_IN_EVIDENCE` | 数字以原文为准，或换数字相符的 quote |
| quote 不在所指单元 | `R14.bad`（NP103："Drug X cures hypertension completely"）→ `QUOTE_NOT_FOUND` | quote 从 units.jsonl 原样复制 |
| 词表外谓词 | `R14.bad`（NP102：likes）→ `UNKNOWN_PREDICATE` | 从 `--dump-vocab` 选关系词 |
| 一条断言含并列谓语 | `R14.bad`（NP104：and）→ `ATOMICITY_SUSPECT` | 拆成两条 |
| quote 有不确定措辞却标 observed | `R14.bad`（NP105：may lower）→ `MODALITY_MISMATCH`，且与 NP003 极性相反 → `CONFLICTING_ASSERTIONS` | modality 改 suggested；冲突断言两条都保留并 note conflict |
| 中文"见表 1""图 2""第 2 行""95% 置信区间"被当数据 | `R14Review.chinese_refs` → 不再报 `NUMBER_NOT_IN_EVIDENCE` | REFERENCE 规则已把表图号、行号、置信水平排除在"需证据的数字"之外 |

基准对照组（同一文件）：`R14.test_good_passes`——3 条断言 quotes_matched=3、quotes_unmatched=0；`R14Table.test_json_and_markdown_cells_verified`——JSON 表 + Markdown 表 table_refs=2、table_cells_verified=4；`R14.test_trig_structure`——NP001 四图齐全、DOI IRI、prov:wasDerivedFrom、断言原文逐字出现在 TriG；`R14.test_negative_has_no_direct_triple`——否定断言只写 Statement 描述；`R14.test_no_doi_uses_urn`——缺 DOI 时 TriG 用 `urn:local:doc:`。

## 二、本地仿真数字（sim/runs/r14-*）

| 指标 | r14-case1-skill-g2（0.1 流程） | r14-case1-skill-v02（0.2 流程） |
|---|---|---|
| 执行者 / 用时 / status | agy（本地环境）/ 265 秒 / success | agy（本地环境）/ 534 秒 / success |
| 断言 / 证据数 | 9 / 46 | 8 / 52 |
| np_check | ok；quotes_matched 46、quotes_unmatched 0；仅 SOURCE_INCOMPLETE（缺 doi）1 条 warn | ok；quotes_matched 52、quotes_unmatched 0；table_refs 4、table_cells_verified 12；仅 SOURCE_INCOMPLETE 1 条 warn |
| verify_quotes | 共 92 条，命中 92，未命中 0，位置不准 0，units_loaded 19 | 共 106 条，命中 106，未命中 0，位置不准 0，units_loaded 20 |
| 表内数值的处理 | 自由膜断言（NP004）证据是 figure_table_only，quote 只有 "Free-film mass gains are reported in Table 1."，不含 0.62/0.91；human_confirm 1 条，把 NP001–NP004 的表内数值与 CI（0.7% vs 0.9%、−0.6 to 0.2 个百分点、0.62% vs 0.91%、−1.8 to −0.8 mm、0.5 to 1.9 MPa）留给人工复核 | 4 条定量比较都带 `table: {id: T1, row: …, column: [AF_mean, UF_mean, difference_ci]}`；human_confirm 为空 |
| rejected_candidates | 5 条 | 2 条（intro-02 两条他引：35% 氯离子扩散系数下降、片状颗粒延长传输路径） |
| 交付大小 | — | result.json 41031 字节、nanopubs.trig 76038 字节、nanopubs.jsonld 112328 字节、assertions.jsonl 26053 字节（均为当时交付物，未按 0.3 的 <40 KB 目标压缩） |
| 来源元数据 | — | doi=null；sha256 20988892a0cfacd0268aee18ebe925ed9c8496dfa49b3c6bb6bd1d8726e49ecf；local_urn=urn:local:doc:20988892… |

## 三、结论

1. 0.1 → 0.2 的主要改进（表格证据逐格核对）在本地仿真上可验证：同一案例上，0.1 的 4 个端点表内数值全部待人工确认、自由膜数值没有证据；0.2 全部成为 direct 表格证据并逐格核对通过（table_cells_verified 12），human_confirm 清空。
2. 缺 DOI 是本地案例材料的真实缺口，两轮都只以 warn 记录（SOURCE_INCOMPLETE），并用本地 URN 导出，没有编造 DOI。
3. 本地仿真执行者不是官方评测 Harness，以上数字只证明流程在本地环境跑通，不代表官方评测成绩。
