# 失败模式与修复对照（r15 evidence）

数据只来自本仓库 `tests/test_r15_kg.py` 与 `sim/runs/r15-*`，均已逐一读核。日期与运行环境如实标注。用途：出现同类症状时对照处置；新修复先落测试再更新本表。

## 1. 已用测试锁定的失败模式（tests/test_r15_kg.py，14 项单测）

| 失败模式 | 现象（测试锁定） | 修复/处置 |
|---|---|---|
| 来源哈希不符 | manifest 登记 secondary 的 sha256 为 `0`*64，实际不符 → kg_corpus 报 `HASH_MISMATCH`，source_audit.hash.status=mismatch（test_sources、test_source_audit） | 每篇一句结论写进 source_audit；正文与出版方 XML 逐段一致时照常建图，不降级证据 |
| 文件内 DOI 与 manifest 冲突 | 把 secondary-material.json 的 doi 改成别的值 → `IDENTITY_CONFLICT`，identity.status=conflict（test_identity_conflict_and_renamed_xml） | 记 uncertainty.conflicts，采用 manifest DOI 并保留告警 |
| 出版方 XML 与正文不一致 | XML 里把 "visible" 改成 "UV" → `XML_TEXT_DIFFERS`，publisher_xml.text_differ=["sec2-p1"] | 以逐篇文件为准；不一致段落在 source_audit 列出 |
| 改名的 XML 按后缀识别丢失 | `secondary-publisher.xml` 改名为 `.txt` 后仍要识别出 2 段 XML（rep.counts.xml_paragraphs=2） | kg_corpus 按内容识别格式，不只看后缀 |
| 坏文件中断整步 | XML 截断 → `XML_PARSE_FAILED`，其余来源照常（by_source {primary:3, secondary:1}）；material.json 截断 → `JSON_PARSE_FAILED`，逐篇文件继续（{primary:3, secondary:2}） | 解析失败只告警，用其余文件继续 |
| 汇总索引根级元数据误归两篇 | material.json 根级 DOI/题名只归 primary（aggregate_index.root_metadata_belongs_to=primary） | `ROOT_METADATA_FIRST_SOURCE_ONLY` 规则 + 单测 |
| 索引副本与逐篇文件文本不一致 | 索引副本给 sec2-p1 加了 "(index copy)" → aggregate_index.text_differ=["sec2-p1"] | 以逐篇文件为准（test_units 断言） |
| 无证据节点/边 | N8 无 evidence → `MISSING_EVIDENCE` | 实例节点与每条边必须有证据 |
| 伪造页码 | JATS 语料里节点带 page=1 → `PAGE_FIELD_FORBIDDEN` | 有组织方段落 ID 时只用 paragraph_id |
| 关系词表外 | edge relation="likes" → `BAD_ENUM` | 只用 rules.md 词表 |
| 证据跨篇错绑 | primary 的实例引 secondary 证据 → `SOURCE_MISMATCH`（test_build_blind_spots） | 实例只引自己那篇；跨篇证据写进 concept 或跨篇边 |
| 引文不在原文 | quote 不是原文句子 → `QUOTE_NOT_FOUND` | 改成原文真实句子或删证据降级结论 |
| 跨篇边只有一篇证据 | E9 contradicts 只引 primary → `CROSS_SOURCE_SINGLE_EVIDENCE` | 跨篇边 source_id=null、两篇各引一句 |
| 对齐引用不存在节点 / 实例互并 | `ALIGNMENT_UNKNOWN_NODE`、`ALIGNMENT_INSTANCE_MERGE`（test_build_blind_spots） | merge 的 into 必须是 concept；不存在节点不能引用 |
| 一条坏查询拖垮全部查询 | 过滤键写错（label）或未知键（hops）→ 只有这两条标 error，其余照常（test_query_isolation_and_path_relations）；全部无效才退出码 1 | kg_query 逐条隔离执行 |
| path 静默忽略 relations | 只走 outperforms 的 P1 空结果且 empty_reason 提到 relations；P2 经 is_instance_of+applied_to 得 3 跳 | path 支持 relations 过滤 |
| 重放不一致 | 篡改 queries_results.json（n_results=99）→ 重放退出码 1，打印"重放不一致：Q2"（test_query_replay） | 重放不一致 = 交付文件不是最新，重跑构建交付 |
| 重放脚本文件名含空格 | "my graph.json" 等文件名可重放（test_runner_quotes_names） | 脚本内文件名加引号 |

## 2. 真实仿真里出现过的失败模式（sim/runs/r15-*）

| 失败模式 | 现象（仿真记录） | 修复 |
|---|---|---|
| 执行者自写把查询写死的脚本 | r15-case1-skill-t1（297 秒，0.1 代流程）交付了自写的 `query_graph.py`，而不是可重放的 kg_query.py + queries.json + run_queries.sh | kg_query `--write-runner`/`--expect` + finish 在交付目录实际重放并比对；v02b 重放"重放一致：9 个查询" |
| result.json 把全量图谱内联导致过大 | 旧版 result.json：g2 173.9 KB（39 节点/48 边/6 查询）、t1 278.7 KB（32 节点/52 边/3 查询）、v02b 326.4 KB（41 节点/75 边/9 查询） | finish 逐档精简 + 截断：queries 只放摘要与证据引用，nodes/edges 精简视图 + graph_summary 文件引用（本版实测见第 3 节） |
| 现场系列被错并 / 同名误合 | v02b（574 秒，status=success，self_check 三项通过）对齐 13 条：STR22-R1.1、block-04、pooled RMSE、HR、LI、任务 6 条 merge 成概念；Northbank/Fenlake 现场数据、两种现场指标、STR22 上的两篇结果与结论 7 条 not_merge；两篇报告级结论间只有一条跨篇 `contradicts`（X_E01，primary p-0011 HR 0.74 °C 优于 LI 0.91 °C ↔ secondary sec3-p1 LI 0.81 °C 优于 HR 0.96 °C） | 概念层对齐、实例层隔离；数值冲突保留两边并记 conflict，不裁决 |
| 会话中断留下空 result.json | r15-case1-skill-v02 在 311 秒中断，result.json 6.1 KB、status=None、nodes=0 | finish 可重复运行，从 $W 文件重做全部机械步骤 |

v02b 的运行计数（本人读核）：kg_corpus counts={sources:2, units:31, primary:15, secondary:16, xml_paragraphs:16, xml_matched:16, text_mismatches:0, hash_mismatch:1}；kg_build counts={nodes:41, edges:63, evidence:131, quotes_matched:131, quotes_unmatched:0}；verify_quotes counts={quotes:910, matched:910, unmatched:0, wrong_locator:0, units_loaded:31}；图共 75 边（63 条手写 + 12 条派生 is_instance_of），3 条跨篇边 X_E01/X_E02/X_E03。secondary 哈希不符但出版方 XML 16/16 段与正文一致、DOI 一致，uncertainty.conflicts 原样引用该结论，未降级 status。

## 3. 本版新测量（2026-12-03，本机 darwin 24.0.0，/usr/bin/python3 3.9.6）

- 干跑：`/tmp` 临时目录 + `evals/r15/case1/input`，用 r15_prepare.py 建索引后复用 v02b 的 nodes/edges/alignment（41 节点/63 边/13 对齐）与 9 条查询（补写 answer），r15_finish.py 收尾：result.json 33 252 字节（32.5 KB，< 40 KB），status=success，verification 全部 pass（contract_coverage=8/8，含 verify_quotes {quotes:586, matched:586, unmatched:0}），audit_file=audit.json，重放"重放一致：9 个查询"；nodes/edges 非全量内联（nodes 24/41、edges 36/75 截断子集 + graph_summary.truncated + full_files 引用）；可视化 graph.svg 35 581 B、graph.png 73 903 B、graph.pdf 20 084 B 全部真实生成且非空。
- 多文件混合干跑：无 manifest 的 MD + JSON + PDF 输入（PDF 由 cupsfilter 生成、pdftotext 提取文字层），r15_prepare.py 得到 4 个来源、11 个原文单元（PDF 带真实页码）；4 节点/1 边 + 3 查询（含 1 条空结果）跑 finish：result.json 5.4 KB、status=success、PNG/PDF/SVG 均生成，kg_build 按 unit_id+page 核对 PDF 证据通过。
- 干跑发现并修复的 bug（2026-12-03 修复，18 项单测覆盖）：
  1. 不设 CASE_WORK_DIR/CASE_OUTPUT_DIR 环境变量时，finalize 调起的 verify_quotes 会按环境变量默认值（/app/work）写报告，导致 self_check 里没有 verify_quotes；r15_finish.py 现在启动时先按 --work/--output 补上这两个环境变量。
  2. manifest 点名 PDF/文本、该篇没有段落时，r15_prepare 补建的 unit_id 仍带 source_index 临时来源前缀（如 S1-p1-b1），证据按新来源写就核对不上；现在来源改名后 unit_id 前缀同步改写（secondary-p1-b1），并同步更新 checks/kg_corpus.json 的 by_source 计数。
  3. kg_corpus 的 associate_files 不把 manifest 点名的非结构化文件归到来源，导致 PDF/文本篇的 manifest 哈希无法核对（只能报"无法核对"）；现在归属并按字节核对哈希，仍不参与段落解析（单测：extra.txt 哈希 mismatch、evidence_file 正确）。
