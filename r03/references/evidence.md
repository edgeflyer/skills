# 实际运行记录（r03）

只记录本仓库里可复现的结果：本地案例 `evals/r03/case1`（原创仿真论文：标题、Abstract、§1–§5、Table 1、两条图注、References），本地仿真目录 `sim/runs/r03-case1-skill-*`，以及 `tests/test_r03_trans.py`。本地仿真的执行者是本地命令行代理（模型见各 run 的 `summary.json`，本文件不转述模型名），不是官方评测 Harness，结果只说明流程可执行，不代表正式得分。

## 1. 本地仿真（sim/runs/r03-*）

三次运行都在 `evals/r03/case1` 上完成全部 24 段并交付 `status=success`。result.json 大小是仿真当时的格式（0.3 起紧凑排版后会小得多）。

| 运行 | 用时 | status | result.json | 自检（result.json.self_check，各检查 ok/counts） |
|---|---|---|---|---|
| `r03-case1-skill-g2` | 222 秒 | success | 34,540 字节 | trans_check ok：24/24 段、0 漏、0 数字、2 条 hedge 警告、0 术语错误；unmask ok：24 段 0 缺失 0 意外；verify_quotes ok：4/4 命中（units 63 条） |
| `r03-case1-skill-t1` | 221 秒 | success | 36,713 字节 | trans_check ok：24/24 段、3 条 hedge 警告；mask ok：24 段 0 缺失 0 意外；verify_quotes ok：7/7 命中（units 39 条） |
| `r03-case1-skill-v02` | 401 秒 | success | 35,094 字节 | trans_check ok：24/24 段、1 表、0 表问题、0 警告；unmask ok：24 段 0 缺失 0 意外；verify_quotes ok：5/5 命中（units 39 条） |

- v02 的工作文件（`sim/runs/r03-case1-skill-v02/app/work/`）：segments.json 24 段、1 批（B01，1284 词）、98 句、0 超限批；masked.json 24 段、**9 个占位符**（3 引用 [2]/[2, 3]/[4] + 6 公式）；terms.json 26 条候选；glossary.json 20 条（5 条 task 指定 + 领域术语，`reach` 词性说明写进 note）。
- v02 的 `coverage`：translatable 24 / translated 24 / missing 0 / rate 1.0；scope 记范围外为作者行（S1-u2）、§1（S1-u6..u9）、§3（S1-u18..u21）、References（S1-u34..u35）。
- 表格处置（v02 译文回放）：Table 1 译成同样 4 行×5 列中文表，`29/36`、`0.29`、`—` 原样保留，trans_check 1 表 0 问题；D01（P022）动词 "would reach the clipping limit" 译"达到"、同段名词 "the two new reaches" 译"河段"（TERM_NOT_APPLIED 0 条）。
- g2、t1、v02 的执行者不同、用时不同（221–401 秒），不能互相直接比快慢。

## 2. 失败模式与修复对照（tests/test_r03_trans.py 复现）

| 失败模式 | 症状（测试） | 修复（0.2/0.3 脚本行为） |
|---|---|---|
| 表格整段不译 | `R03Tables.test_untranslated_table_is_missing`：表格段无译文 → MISSING_SEGMENT | 表格段 translate=true、进批次，trans_check 按段报漏译 |
| 表格译成散文 | `test_table_shape_and_cells`：散文替代表格 → TABLE_SHAPE_MISMATCH | 要求同样行列数的 Markdown 表格 |
| 缺失值被补数 | `test_table_shape_and_cells` / `test_table_missing_marks_and_untranslated`：`—` 补 0.29、`N/A` 补 0.25 → TABLE_CELL_CHANGED（报"第 2 行第 4 格"）；`—`/`–` 字形互换不算改动 | 逐格核对，缺失值标记只能译成文字不能补数值 |
| 整表未译 | `test_table_missing_marks_and_untranslated`：表头行名全部与原文相同 → TABLE_NOT_TRANSLATED；只有 BERT/GPT 专名保留不算 | 只认文字单元格全部未译 |
| 术语多词性 | `test_term_exception`：动词 reach 段登记 exceptions → TERM_EXCEPTION（info，glossary check 记 exceptions 1）；理由为空 → TERM_NOT_APPLIED；登记错段 → 仍 TERM_NOT_APPLIED | exceptions 必须 seg_id 精确 + reason 非空 |
| 术语冲突 | `test_glossary_conflict_and_hyphen_variants`：同一术语两个译名 → GLOSSARY_CONFLICT + TERM_NOT_APPLIED；`holdout-block`/`recorder‐hour` 能匹配术语表的连字符变体，batch.py 提示与核对同一套匹配 | trans_check 不再吞掉冲突，连字符/Unicode 归一后匹配 |
| 金额被当公式锁住 | `test_currency_not_formula_and_display_math`："$100 and the logger cost $250" 全文不被锁；`$$E = mc^2$$`、`$x_t$` 进掩码；该例共 4 个占位符；译文丢公式 → FORMULA_MISMATCH | mask/trans_check 同一套公式判定 |
| 未译段误报占位符缺失 | `test_unmask_skips_untranslated`：只译 P1 时 P2 不报 PLACEHOLDER_MISSING；译了但丢占位符 → PLACEHOLDER_MISSING | unmask 对空译文跳过，漏译由 MISSING_SEGMENT 报 |
| 名称内数字误报/压缩大意 | `test_numbers_inside_names_and_condensed`：CO2→二氧化碳、H2O 不误报；`Section 2`→"第二节"仍报 NUMBER_MISSING；有效词数 ≥20 的段汉字明显偏少 → LENGTH_RATIO（"压缩"） | 紧跟字母的数字不当数值；压缩检查不计译文保留的英文词 |
| References 默认保留 | `test_references_kept_and_empty_selection`：References 节 2 段 keep_reason=references、不算漏译；`--sections Nonexistent` 退出码 2 并提示，不产出空结果 | 保留原文、空选择显式报错 |

## 3. 0.3 脚本级干跑（2026-12-03，macOS，Python 3.12.14，不含模型步骤）

`evals/r03/case1/input` + `/tmp` 工作目录，照 SKILL.md 三步跑（译文批次用 v02 仿真的 `trans_B01.json`，占位符与本次掩码一致；glossary/uncertainty/review_items/evidence 按 expected.md 要点补，quote 逐字取自 manuscript.md）：

- `r03_prepare.py --sections "…标题,Abstract,2,4,5"`：24 段、1 批（B01，1284 词）、9 个占位符（引用 3、公式 6、链接 0）、26 条术语候选、task.md 指定术语 5 条自动解析；stdout 契约字段清单 7 个字段（已写 3、待写 4）。新掩码 map 与 v02 的 masked.json 完全一致。
- `r03_finish.py`：status=success；result.json **26,522 字节（25.9 KB）**，根级 case_id + 7 个契约字段 + status + verification + audit_file；verification 8 项全部 pass（coverage 24/24、mask_restore 9 占位符、fidelity 0 错误 0 警告、term_consistency 20 术语 94 命中 94 执行、table_cells 1 表 0 问题、quotes_verbatim 4/4）；交付 translation.md 18,829 字节、alignment.json 22,103 字节、glossary.json 3,387 字节；audit.json 4,286 字节（provenance/self_check/artifacts/human_confirm/review_items 3 条）。
- 对照：v02 同案例同译文的 result.json 是 35,094 字节 → 0.3 紧凑排版与瘦身省 8,572 字节（约 8.4 KB）。

## 4. 测试

`tests/test_r03_trans.py` 19 个测试（R03 7 + R03Tables 4 + R03ReviewFixes 6 + R03MergedFlow 2）在 Python 3.12.14 下全部通过，含 r03_prepare/r03_finish 的端到端用例（契约字段写入、占位符还原、verification、audit.json）。复现：

```bash
python3 -m unittest tests.test_r03_trans -v
```
