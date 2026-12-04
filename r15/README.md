# 文献知识图谱构建（r15 v2.1）

> 面向多学科科研文献知识图谱任务的"零黑盒、高杠杆"独立 Skill（入口：[SKILL.md](SKILL.md)）。由 4 个互不干扰的 Python 标准库工具与多学科科研建模方法论组成。

## 核心架构：契约归模型，工具做确定性硬活

- **契约控制权完全归还模型**：无论任务要求扁平字段、`graph: {nodes, edges}` 嵌套结构、`additionalProperties: false` 与枚举锁定，还是数组/对象形态的 `uncertainty`，模型直接按 `/input/case.json` 的 `output_contract` 精准组装 `/app/output/result.json`。
- **绝对只读不截断**：`kg_ingest.py` 与 `kg_check.py` 对 `/app/output/result.json` 严格只读零副作用；`kg_check.py` 将硬阻断（`exit 1`）严格限定在 `depth <= 1` 顶层契约、严格 JSON 校验、路径防逃逸与文本完整性，所有 `depth > 1` 嵌套检查与图谱科研质量提醒一律降为非阻断 `warnings[]`（`exit 0`）。
- **多学科与全格式零依赖**：仅靠 Python >= 3.8 标准库即可完成 PDF（`fitz`→`pdfplumber`→`pypdf`→`pdftotext`）、JATS XML/HTML、JSON/JSONL、Markdown、CSV/TSV、DOCX 解析、独立表格指标抽取、图谱增量合并、6 类离线可重放查询与 SVG/PDF/PNG 渲染。

## 文件清单（共 10 个纯净文本文件）

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 专家方法论、防超时早落盘与 4 工具速查（Agent 运行入口，v2.1.0） |
| `README.md` | 架构说明与快速开始 |
| `GITHUB_URL.txt` | 公开仓库与 `SKILL.md` 地址 |
| `examples/end_to_end_example.md` | 通用科研场景端到端完整示范（含早落盘、表格核对与增量更新） |
| `references/kg_rubric_and_patterns.md` | 多学科本体建模、跨篇对齐与同条件矛盾界限、查询模式参考 |
| `references/self_eval_benchmark.md` | 本地同条件对照评估与正/警/负回归验收方案 |
| `scripts/kg_ingest.py` | 只读语料索引、`contract_summary.json`、`clean_corpus.md` 与 `tables_and_metrics.md` 抽取及 `--show` 阅读器 |
| `scripts/kg_build.py` | 弹性 JSONL/数组校验、近似引文片段提示、`--base-graph` 增量合并、GraphML/CSV/DOT/SVG/PDF/PNG 导出 |
| `scripts/kg_query.py` | 6 类图查询（`match`/`neighbors`/`path`/`shared_concepts`/`conflicts`/`compare`）+ `run_queries.sh` 离线重放 |
| `scripts/kg_check.py` | 严格只读分层体检（严格 JSON、`depth <= 1` 顶层硬门禁、路径逃逸、跨场景矛盾提醒） |

## 快速开始

```bash
S=/skills/weekly-skill/scripts; W=/app/work; O=/app/output

# 1. 只读盘点语料、导出 contract_summary.json 与 tables_and_metrics.md，并按 corpus_map.json 的 source_id 精读原文
python3 $S/kg_ingest.py --input /input --work $W
python3 $S/kg_ingest.py --show --work $W --source <SID> --max-chars 16000

# 2. 校验图谱（增量更新加 --base-graph）并导出多格式与可视化预览
python3 $S/kg_build.py --nodes $W/nodes.jsonl --edges $W/edges.jsonl \
  --units $W/units.jsonl --sources $W/sources.json \
  --alignment $W/alignment.json --out $O/graph.json --export-dir $O

# 3. 执行离线可重放查询（含 compare / conflicts）
python3 $S/kg_query.py --graph $O/graph.json --queries $O/queries.json \
  --out $O/queries_results.json --write-runner $O/run_queries.sh
cp $S/kg_query.py $O/kg_query.py && (cd $O && sh run_queries.sh)

# 4. 模型按契约写完 result.json 后执行只读 depth <= 1 分层体检
python3 $S/kg_check.py --result $O/result.json --input /input --work $W --output $O
```

## 依赖与边界

- **运行环境**：Python >= 3.8（零第三方硬依赖；存在 `fitz`/`pdfplumber`/`matplotlib`/`graphviz` 时自动增强提取或光栅化）。
- **边界声明**：严格离线不补造未报告数值；不可比场景不强建 `contradicts`；扫描件缺失、哈希不符或证据不足均客观保留在 `uncertainty` 与 `source_audit` 中。
