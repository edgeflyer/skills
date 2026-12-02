---
name: literature-knowledge-graph
description: 文献知识图谱构建。从一篇或多篇真实论文（JSON/JATS XML/PDF 文本）中抽取研究者、材料、方法、任务、指标、结果等实体和带方向、条件的关系，每个节点和边都绑定论文标识、段落 ID 和原文短引；按"概念层对齐、实例层隔离"处理跨篇别名与同名不同物，记录合并与不合并的依据；逐篇核验来源（DOI、manifest 哈希、出版方 XML 逐段比对）；实际执行至少 3 个查询并返回子图和证据，交付可离线重放并自动比对的查询脚本；导出 JSON/GraphML/CSV/DOT 和渲染预览。用于构建文献知识图谱、跨论文实体对齐、证据可回溯的图谱查询。
metadata:
  version: "0.2.0"
---

# 文献知识图谱构建

**原则**：图里每个实例节点、每条边都必须能回到"哪篇论文、哪个段落、哪句原话"。同一个通用术语（如 "TiO2"、"ResNet"）在两篇论文里通常指**不同的样品、模型实例、数据集或实验条件**：概念可以合并，实例绝不合并。没有证据的关系不建；共现、综述转述、推测不能当直接证据。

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

**本题第 0 步只运行 probe.py**：输入有 corpus-manifest.json / material.json 等时用下面的 kg_corpus.py 建索引；只有当输入是 PDF 等其他格式时才运行 source_index.py。

## 本题流程

### 1. 建语料索引（1 次请求）
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_corpus.py --input-dir /input --out-units $W/units.jsonl --out-sources $W/sources.json --report $W/checks/kg_corpus.json && \
echo '[]' > $W/alignment.json && : > $W/nodes.jsonl && : > $W/edges.jsonl && \
python3 $S/common/result_tool.py set source_audit --file $W/source_audit.json && python3 $S/common/result_tool.py set sources --file $W/sources.json
```
- 脚本按篇分 source_id（取 manifest 里的 id），以逐篇文件为准；JSON/XML 按内容识别，某个文件解析失败只告警、用其余文件继续。
- 脚本同时写 `$W/source_audit.json`：每篇的 DOI 身份（manifest 与文件自带的是否一致）、manifest 哈希是否一致、出版方 XML 与正文**逐段比对**、汇总索引的归属与一致性。上面的命令把它写进 `source_audit`；契约里来源核验字段叫别的名字（如 `provenance_audit`、`source_verification`）就换成契约的名字。
- stdout 每篇打印一行“来源 xx：…”结论。出现哈希不符、DOI 冲突或 XML 文本不一致时，把那行结论原样用 `note conflict` 记一条；段落 ID 和文本已交叉核对一致的那篇照常建图，不因哈希问题降级证据。
- **根级 DOI/题名/作者只属于第一篇**；第二篇的元数据取 manifest 或它自己的文件。
- 位置一律用组织方段落 ID（`paragraph_id`），**不写页码**；同一篇的 JSON 和 XML 是同一来源，不算跨篇证据。
- 输入只有 PDF 时改用 `python3 $S/common/source_index.py`，证据用 unit_id + page。

### 2. 逐篇抽取（每篇 4–8 次请求，150 秒内交出第一批）
每次读 10–15 个段落：`python3 $S/common/show_units.py --source <source_id> --from-order N --max-chars 9000`。按 task.md 指定的主题、实体类型和关系类型，写成 JSONL **追加**到 `$W/nodes.jsonl` 和 `$W/edges.jsonl`：
```json
{"node_id": "N12", "label": "原文用语", "type": "Material|Method|Dataset|Task|Metric|Result|Sample|Model|Researcher|Organization|Condition|Organism|Device|Claim|Concept|Other",
 "scope": "instance", "source_id": "primary", "aliases": [], "instance_of": null, "attributes": {"粒径": "25 nm"},
 "evidence": [{"source_id": "primary", "unit_id": null, "page": null, "paragraph_id": "p-0002", "quote": "原文短引"}]}
{"edge_id": "E7", "head": "N12", "relation": "uses|applied_to|compares_with|outperforms|underperforms|improves|measured_by|evaluated_on|has_property|has_value|part_of|causes|associated_with|supports|contradicts|produced_by|reports",
 "tail": "N3", "conditions": {"温度": "300 K"}, "polarity": "positive|negative", "evidence_strength": "direct|indirect|reported_from_cited",
 "source_id": "primary", "evidence": [{…同上…}]}
```
- label 用原文措辞；数值、条件放 attributes/conditions，且必须出现在 quote 里；否定结果（"no significant…"）用 polarity=negative；作者转述他人工作的用 `reported_from_cited`；方向与原文一致（A outperforms B 的 head 是 A）。node_id/edge_id 全局唯一。
- 每批写完立即构建并交付，修掉 error：
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_build.py --nodes $W/nodes.jsonl --edges $W/edges.jsonl --units $W/units.jsonl --sources $W/sources.json --alignment $W/alignment.json --out $W/graph.json --report $W/checks/kg_build.json && \
python3 $S/common/result_tool.py deliver $W/graph.json --desc "知识图谱（节点、边、对齐、统计）"
```

### 3. 跨篇对齐
- 列候选：同名、缩写/全称、大小写或别名相同的跨篇节点（`grep -i '"label": "tio2' $W/nodes.jsonl`）。
- 每组三选一：
  - 同一个概念（通用术语、同一标准数据集名称）→ 在 nodes.jsonl 新建 `"scope": "concept", "source_id": null` 的概念节点（evidence 可引两篇各一句），两边实例把 `instance_of` 改成它；
  - 同名但不同对象（样品、模型实例、数据划分、实验条件不同）→ 不合并；
  - 证据不足 → 不合并并 human_confirm。
- 每个决定都写进 `$W/alignment.json`：`[{"decision": "merge|not_merge", "nodes": ["N2", "N31"], "into": "N40"或null, "basis": "具体依据或差异", "note": ""}]`。
- 两篇结论相互印证或冲突时，可在两边的结果节点之间建 `supports`/`contradicts`/`compares_with` 边：这类跨篇边写 `"source_id": null`，evidence 两篇各引一句（各自带自己的 source_id 和 paragraph_id）；**不要把两篇的数值合成一个结论**，也不要替作者裁决谁对。重跑第 2 步的构建命令。

### 4. 执行查询（≥3 个，真实运行）
写 `$W/queries.json`（task.md 给了查询就用它的）。四种查询格式：
```json
[{"query_id": "Q1", "question": "两篇共有哪些概念及各自的实例？", "shared_concepts": {"sources": ["primary", "secondary"]}},
 {"query_id": "Q2", "question": "哪些方法优于基线？", "match": {"head": {"type": "Method"}, "relation": "outperforms", "tail": {}}},
 {"query_id": "Q3", "question": "第二篇的 P25 与哪些实体相连？", "neighbors": {"node": {"label_contains": "P25", "source_id": "secondary"}, "depth": 1}},
 {"query_id": "Q4", "question": "A 与 B 之间有关联路径吗？", "path": {"from": {"label_contains": "A"}, "to": {"label_contains": "B"}, "max_hops": 3}}]
```
节点过滤键：`node_id`、`label_contains`（也查 aliases）、`type`、`scope`、`source_id`。match 查询还可以加 `"edge_where": {"conditions.metric": "MAE"}` 过滤边的属性、`"group_by": "conditions.split"` 分组返回；neighbors / path 可加 `"relations": ["outperforms"]` 只沿这些关系走。**查询一律用 kg_query.py 执行**。至少包含：一个跨篇共有概念的查询、一个比较/结果查询、一个可能无结果或证据冲突的边界查询。
```bash
S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_query.py --graph $W/graph.json --queries $W/queries.json --out $W/queries_results.json --write-runner $W/run_queries.sh && \
python3 $S/kg_export.py --graph $W/graph.json --out-dir $W/export && \
python3 $S/common/result_tool.py deliver $W/queries_results.json --field queries --desc "实际执行的查询、结果子图与证据" && \
python3 $S/common/result_tool.py deliver $W/export --desc "GraphML/CSV/DOT 导出与预览图（graph.pdf 总会生成）" && python3 $S/common/result_tool.py deliver $W/alignment.json --desc "跨篇对齐的合并与不合并决定" && \
python3 $S/common/result_tool.py deliver $W/queries.json $S/kg_query.py $W/run_queries.sh --desc "离线查询脚本：sh run_queries.sh 用 kg_query.py 在 graph.json 上重放 queries.json，并与 queries_results.json 逐项比较" && \
sh /app/output/run_queries.sh
```
- 最后一行必须打印“重放一致”。不一致说明 `/app/output/graph.json` 不是最新的：重跑第 2 步的构建交付命令，再跑本步。
- 某条查询打印“失败：查询定义无效…”时，其余查询已照常执行；按提示改 queries.json 里那一条（过滤键只能用上面列的几个），再跑本步。
- task 要求“查询脚本”时，交付的就是上面这套（kg_query.py + queries.json + run_queries.sh），不要另写把查询或结论写死的脚本。
- 空结果保留并看 `empty_reason`，不要为了有结果去改查询。

### 5. result.json
再把图谱主体写进结果：`result_tool.py set alignment_decisions --file $W/alignment.json`，以及 `set nodes --file $W/nodes.jsonl`、`set edges --file $W/edges.jsonl`（契约字段名不同时按契约）。来源核验第 1 步已写入。建议字段还有：`schema`（使用的实体与关系类型）、`conflicts_and_unreported`、`stats`（graph.json 里的统计）。

## 异常处置
| 情况 | 处理 |
|---|---|
| 文献缺失或某篇无法解析 | 用可用的部分建图，缺失写 material_missing，partial |
| manifest 哈希不符、文件内 DOI 冲突 | source_audit 里有逐篇结论；note conflict 引用它；正文与出版方 XML 逐段一致的照常建图 |
| 实体同名但对象不同 | 不合并，alignment 写 not_merge 和差异 |
| 关系证据冲突 | 两条边都保留并标 polarity/条件，写 note conflict |
| 查询无结果 | 保留空结果和 empty_reason |
| 图像像素、补充附件、底层数据未提供 | 不推断其中的数值，写 not_reported |

## 常见失分（务必避免）
- 把第一篇的 DOI/作者套到第二篇；给证据编 PDF 页码。
- 按字符串把两篇的同名样品/模型/数据集合成一个节点，或把不同条件下的数值合成一个结论。
- 列了查询却没执行，或查询结果靠描述而非脚本输出。
- 边没有方向和条件，或只有"相关"没有原文证据。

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
