# 文献知识图谱构建（r15 v2）

> 面向科研文献知识图谱任务的“零黑盒、高杠杆”独立 Skill（入口：[SKILL.md](SKILL.md)）。完全脱离历史公共模板包袱，由 4 个互不干扰的 Python 标准库工具与一套科研知识图谱专家方法论组成。

## 设计哲学：契约归模型，工具做硬活

旧式框架常强行接管 `result.json`、按预设字段名猜映射、或因固定大小阈值暴力截断图谱内容。本版从第一性原理彻底重构：

- **契约控制权完全归还模型**：无论任务要求扁平字段、`graph: {nodes, edges}` 嵌套结构、`allows_extra: false` 严格模式，还是数组/对象形态的 `uncertainty`，模型直接按 `/input/case.json` 的 `output_contract` 精准构造 `/app/output/result.json`。
- **只读工具绝不改写结果**：`kg_ingest.py` 与 `kg_check.py` 对 `/app/output/result.json` 严格只读零副作用，不拆分官方未要求的 `audit.json`。
- **确定性硬活交给标准库脚本**：仅靠 Python ≥ 3.8 标准库即可完成语料审计、弹性图谱验证、增量更新、6 类可重放查询与 SVG/PDF/PNG 渲染，无任何外部依赖。

## 文件清单（共 10 个纯净文本文件）

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 专家方法论与 4 工具速查（Agent 运行入口） |
| `README.md` | 架构说明与快速开始 |
| `GITHUB_URL.txt` | 公开仓库地址 |
| `examples/end_to_end_example.md` | 通用科研场景端到端完整示范（含增量更新与异构契约） |
| `references/kg_rubric_and_patterns.md` | 本体建模、跨篇对齐边界、查询模式与防陷阱参考 |
| `references/self_eval_benchmark.md` | 本地同条件对照评估与正/警/负回归验收方案 |
| `scripts/kg_ingest.py` | 只读语料索引（Manifest/JATS/XML/PDF/MD）、来源哈希与 XML 交叉审计、内建 `--show` 阅读器 |
| `scripts/kg_build.py` | 弹性 JSONL/数组校验、近似引文片段提示、`--base-graph` 增量合并、GraphML/CSV/DOT/SVG/PDF/PNG 导出 |
| `scripts/kg_query.py` | 6 类图查询（`match`/`neighbors`/`path`/`shared_concepts`/`conflicts`/`compare`）+ `run_queries.sh` 离线重放 |
| `scripts/kg_check.py` | 只读分层体检门禁（Tier 1 硬阻断退 1 / Tier 2 科研告警退 0） |

## 快速开始

```bash
export CASE_INPUT_DIR=/path/to/input CASE_WORK_DIR=/tmp/work CASE_OUTPUT_DIR=/tmp/out
S=/path/to/r15/scripts

# 1. 只读盘点语料、核验来源并按需阅读原文
python3 $S/kg_ingest.py --input $CASE_INPUT_DIR --work $CASE_WORK_DIR
python3 $S/kg_ingest.py --show --work $CASE_WORK_DIR --source primary --max-chars 16000

# 2. 校验图谱（增量更新加 --base-graph）并导出可视化预览
python3 $S/kg_build.py --nodes $CASE_WORK_DIR/nodes.jsonl --edges $CASE_WORK_DIR/edges.jsonl \
  --units $CASE_WORK_DIR/units.jsonl --sources $CASE_WORK_DIR/sources.json \
  --alignment $CASE_WORK_DIR/alignment.json --out $CASE_OUTPUT_DIR/graph.json --export-dir $CASE_OUTPUT_DIR

# 3. 执行离线可重放查询（含 compare / conflicts）
python3 $S/kg_query.py --graph $CASE_OUTPUT_DIR/graph.json --queries $CASE_OUTPUT_DIR/queries.json \
  --out $CASE_OUTPUT_DIR/queries_results.json --write-runner $CASE_OUTPUT_DIR/run_queries.sh
cp $S/kg_query.py $CASE_OUTPUT_DIR/kg_query.py && (cd $CASE_OUTPUT_DIR && sh run_queries.sh)

# 4. 模型按契约写完 result.json 后执行只读分层体检
python3 $S/kg_check.py --result $CASE_OUTPUT_DIR/result.json --input $CASE_INPUT_DIR --work $CASE_WORK_DIR --output $CASE_OUTPUT_DIR
```

## 依赖与适用边界

- 运行环境：Python ≥ 3.8（零第三方硬依赖；存在 `matplotlib`/`graphviz` 时自动增强 PNG 渲染，缺失时无缝降级标准库内置光栅器与纯 Python PDF/SVG）。
- 边界声明：不联网、不补造未报告数值；遇到扫描版缺失、哈希不符或证据不足时客观保留在 `uncertainty` 与 `source_audit` 中。
