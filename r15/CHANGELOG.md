# 更新记录（r15 文献知识图谱构建）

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
