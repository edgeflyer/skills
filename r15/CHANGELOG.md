# 更新记录（r15 文献知识图谱构建）

## 0.3（2026-12-03）

本轮改两类问题：**调用次数太多**（把多轮小步骤合并成两次脚本调用）和 **result.json 太大**（全量图谱内联）。

### 新增 r15_prepare.py / r15_finish.py：两次调用完成全部机械步骤
- **为什么**：旧 SKILL 要求执行者按第 1/2/4 步反复读写中间 JSONL（每篇 4–8 次请求反复构建、每批交付、逐轮核对），请求与时间预算紧张，且机械步骤（建索引、核验、导出、重放）不同执行者做法不一。
- **做了什么**：`r15_prepare.py` 一次合并 probe + task.md 打印 + 语料索引（有 manifest 用 kg_corpus、没有 manifest 的多 PDF/MD/JSON 混合语料用 source_index）+ 来源核验写契约字段；`r15_finish.py` 一次合并 kg_build + kg_query + kg_export + 交付 + 离线重放核对 + 精简 result.json + finalize。两个脚本都只做机械步骤、可重复运行；节点/边/对齐/查询仍由执行者写在 $W 下。
- **兼容性**：kg_build/kg_query/kg_export 的参数与调用链不变，单测与旧仿真数据原样可用。

### result.json 瘦身（目标 < 40 KB）
- **为什么**：旧版把全量图谱内联进 result.json，本地仿真实测 173.9 KB（g2，39 节点/48 边/6 查询）、278.7 KB（t1，32 节点/52 边/3 查询）、326.4 KB（v02b，41 节点/75 边/9 查询），接近平台限制且重复交付同一份数据。
- **规则**：除非契约明确要求，result.json 里 queries 只放精炼结论摘要 + 命中节点/边 ID + 证据引用；nodes/edges 放精简视图（证据只留定位和逐字前缀短引），并新增 `graph_summary`：文件引用、节点数/边数/冲突数/对齐数/Top 节点、重放结论；超大图自动降档为优先子集（概念 + Top 度节点，跨篇/比较/矛盾边优先，graph_summary.truncated 记子集大小）。完整图谱（graph.json、nodes.jsonl、edges.jsonl、queries.json、可视化文件）照常交付到输出目录。
- **实测**：evals/r15/case1 干跑（复用 v02b 的 41 节点/63 边/13 对齐与 9 条查询），result.json 32.3 KB，nodes 24/41、edges 36/75 截断子集 + 完整文件引用。

### finish 自动保证可视化产物真实生成且非空
- kg_export 的 PDF/SVG/PNG 都是标准库可生成的（PNG 逐级降级 matplotlib → dot → rsvg-convert → soffice → 内置光栅器）；finish 现在逐个校验 graph.svg/graph.png/graph.pdf 存在、非空且魔数正确，缺失时自动重跑 kg_export 补渲染，仍缺则记 tool_failure 并把 status 降为 partial（不再带着缺图宣称 success）。

### 状态判定与校验收紧
- kg_build 仍有 error 时 status 自动降为 partial（以前只写 unresolved_checks，仍标 success）；契约要求 string 类型的大表字段自动改写文件引用；r15_prepare 修正骨架里 status=null 不被 setdefault 覆盖的问题。

### 文档重写与拆分
- `SKILL.md` 重写瘦身（10.3 KB → 约 6.5 KB）：契约优先第一句；3 个 bash 块（prepare / 按需查询 / finish）；保留 `## Workflow`、`## Validation`、`## Failure Modes`、`## Budget` 四节；删除反复读写中间 JSONL 的多轮往返描述。
- 新增 `references/rules.md`（实体/关系抽取依据、冲突处理、证据锚点的硬规则）、`references/schema.md`（graph.json/nodes/edges/queries/result.json 字段字典）、`references/evidence.md`（失败模式与修复对照，数据只来自 tests/test_r15_kg.py 与 sim/runs/r15-*，含本版新测量并标注日期环境）。
- `README.md` 与 references 同步；`examples/README.md` 改为展示两次调用流程。

### 对使用者的影响
- 执行者按 3 次调用走流程（prepare → 抽图写 JSONL → finish），不再手工跑 kg_build/kg_query/kg_export 的组合命令（仍可单独运行）；SKILL 删除的细节移到 references。
- result.json 内容变了：大表是精简视图 + graph_summary，评审要核对完整节点/边时读交付的 graph.json、nodes.jsonl、edges.jsonl、queries_results.json。
- status=success 的要求更严（kg_build 0 error、预览齐全、≥3 个查询执行成功）。

## 0.2（2026-11-30）

本轮只改一类问题：**交付物能不能被第三方直接核验**（来源核验、查询重放）。

### 来源核验一步到位：`kg_corpus.py` 输出 `source_audit.json`
- **为什么**：题面的输入修订明确要求"根 DOI/题名/作者只属于第一篇"、manifest 登记了每篇的来源哈希、出版方 XML 留作核对。以前脚本只在 `sources.json` 里给出哈希对错，DOI 身份核对、XML 与正文逐段比对、汇总索引的归属都要执行者自己拼，不同执行者写法差别很大（有的写进 `sources`，有的另起 `source_audit`），弱一些的执行者容易漏项或写错。
- **做了什么**：
  - 每篇一条记录：manifest 的 DOI 与文件自带 DOI（JSON 元数据、JATS `article-id`）是否一致；manifest 哈希与实际 SHA-256 是否一致；出版方 XML 与正文 JSON 同 ID 段落逐段比对（比较时忽略空白，行内公式和上下标被线性化后也能对上），列出不一致、只在 XML 或只在 JSON 的段落；汇总索引 `material.json` 中归入本篇的段落数及与逐篇文件的一致性；以及一句可直接引用的结论（`assessment`）。
  - 汇总索引的根级 DOI/题名记为第一篇，并核对是否与 manifest 第一篇的 DOI 相同。
  - stdout 每篇打印一行结论，SKILL.md 第 1 步直接把这个对象写进契约的来源核验字段，并要求哈希不符、DOI 冲突、XML 文本不一致时用 `note conflict` 记录。
  - 新增告警：`IDENTITY_CONFLICT`、`XML_TEXT_DIFFERS`、`SOURCE_EMPTY`。
- **验证**：在本地仿真案例上，脚本输出与评分参考的来源核对表一致（主篇哈希一致；次篇哈希不符，但出版方 XML 16/16 段与正文一致，DOI 一致；汇总索引根级元数据归主篇）。新增单测覆盖哈希不符、DOI 冲突、XML 文本不一致。

### 查询可离线重放：`kg_query.py --write-runner / --expect`
- **为什么**：任务常要求"可离线运行的查询脚本"，"重跑查询脚本可得到与报告一致的结果"也是可核验性的检查点。以前流程只交付 `queries.json`，查询脚本靠执行者临场处理：本地仿真里有一次执行者自己写了把查询逻辑写死的 `query_graph.py`，换个问题就不能用。
- **做了什么**：`--write-runner` 生成 `run_queries.sh`（相对路径，只需 Python 标准库）；`--expect` 把重跑结果与已交付的 `queries_results.json` 逐项比较，不一致时退出码为 1 并列出查询编号。SKILL.md 第 4 步把 `kg_query.py`、`queries.json`、`run_queries.sh` 一起交付，并在交付目录里实际重放一次，必须打印"重放一致"。
- **验证**：单测在临时目录里只放交付的这几个文件，重放结果一致；篡改一条结果后重放报出该查询编号。本地仿真中执行者按新步骤交付了这套文件，在交付目录里独立重放 9 个查询，结果一致。

### 输入格式按内容识别；坏文件不再中断
- `kg_corpus.py` 以前按后缀认 `.json`/`.xml`，现在 `.json`/`.xml` 照旧，其他文本文件按内容识别（例如改名为 `.txt` 的 JATS XML）。manifest 里写的任意文件名都能关联。
- 某个材料文件解析失败（XML 截断、JSON 损坏）时只记 `XML_PARSE_FAILED`/`JSON_PARSE_FAILED` 告警，用其余文件（如汇总索引）继续建索引，而不是整步失败。
- 示例文件改用平台预检允许的后缀：`secondary-publisher-xml.txt`、`nodes-jsonl.txt`、`edges-jsonl.txt`、`export__graph-graphml.txt`、`export__edges-csv.txt`，并新增示例输出 `source_audit.json` 和 `run_queries-sh.txt`。

### 复测后补的健壮性与校验（同属 0.2，提交前完成）
两轮独立复测（正常 / 边界 / 对抗 / 复杂输入）找到的问题，都是脚本在异常输入下的漏洞，不改正常流程：
- `kg_query.py`：一条查询定义写错（如过滤键写成 `label`）以前会让整个脚本退出，所有查询都不出结果；现在每条单独执行，写错的那条在结果里标 `error` 并打印原因，其余照常，只有全部无效时才返回非零。查询对象里出现不认识的键会报错，而不是静默忽略；`path` 支持 `relations` 过滤（以前会静默忽略，走出不该走的边）；`relation`/`relations` 在三类查询里通用。重复的 `query_id` 会告警，重放改为按顺序逐条比对；`run_queries.sh` 里的文件名加了引号。
- `kg_build.py`：实例节点引用了别的论文的证据，以前不报，现在报 `SOURCE_MISMATCH`；两端属于不同论文的 `contradicts`/`supports`/`compares_with` 边若只有一篇证据，告警 `CROSS_SOURCE_SINGLE_EVIDENCE`；对齐记录引用不存在的节点报 `ALIGNMENT_UNKNOWN_NODE`，把不同论文的实例并进一个实例节点报 `ALIGNMENT_INSTANCE_MERGE`。这些正是题面"抽得准、对得齐"最容易失分的错误，以前能以 `ok: true` 通过。
- `kg_corpus.py`：汇总索引 `material.json` 损坏时只告警、用逐篇文件继续（以前整步退出）。
- **验证**：新增 4 项单测；用以前 3 次仿真的真实图谱回放，新校验在正常产物上零告警，查询结果与当时交付的逐项一致。

## 0.1（2026-11-27）
- 首版：`kg_corpus.py` 按组织方段落 ID 建多篇语料索引并核对哈希；`kg_build.py` 校验节点、边、对齐和证据（引文必须逐字出现在所指段落，禁止页码字段），派生 `is_instance_of` 边；`kg_query.py` 支持 match / neighbors / path / shared_concepts 四类查询；`kg_export.py` 导出 GraphML/CSV/DOT 和预览图。
- 方法：概念层对齐、实例层隔离；跨篇支持/矛盾边要求两篇各有可核对证据。
