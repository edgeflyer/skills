# 本地公平对照评测与回归验收基准（r15 v2.1）

> 用于在提交前验证本 Skill 相对于无 Skill 基础 Agent 的真实增益，以及四个独立工具在正例、告警例和硬阻断负例上的稳定性。

---

## 一、同输入公平对照协议（白板 Agent vs Skill Agent）

### 1. 对照环境一致性要求
- **相同输入包**：完全相同的 `/input` 目录（`case.json`、`task.md` 及全部语料文件），不向参赛 Skill 提供任何额外提示或预期答案。
- **相同预算上限**：单案例 64 次模型请求、900 秒总耗时、单次回复 16,384 tokens。
- **独立重放验证**：评测端只依赖最终 `/app/output/` 下的 `result.json`、`graph.json`、`queries.json`、`queries_results.json`、`kg_query.py` 与 `run_queries.sh`，不依赖工作区临时缓存。

### 2. 五大核心对照考察点（预期拉开差距来源）
| 维度 | 白板 Agent 常见失分 | 加载本 Skill 预期增益 |
|---|---|---|
| **来源归属与审计** | 误把汇总索引根级 DOI/题名套用到第二篇；忽略哈希或 XML 差异 | `kg_ingest.py` 自动隔离根级元数据，输出逐段 XML 交叉核对报告，零串位 |
| **跨篇对齐边界** | 把同名不同样品、不同现场集强行合并或直接做无据跨篇排名 | 严格执行“概念层对齐、实例层隔离”，`alignment` 显式列出 `merge`/`not_merge` 依据 |
| **证据可核验性** | 引文凭记忆改写或编造虚拟 PDF 页码，第三方无法回查原文 | `kg_build.py` + `kg_check.py` 逐条校验定位与逐字引文，未命中即给 `closest_snippet` |
| **查询真实可重放** | 只在文档里口头回答问题，或写出写死答案的伪查询脚本 | `kg_query.py` 在图上真实执行 6 类查询并附 `run_queries.sh`，离线重放 100% 一致 |
| **契约精准适配** | 漏填嵌套契约、严格模式下多写无关字段或强行截断大图谱 | 模型自主按契约完整组装 `result.json`，经 `kg_check.py` 只读门禁零副作用验收 |

---

## 二、正 / 警 / 负三态回归验收矩阵

任何对脚本或文档的迭代，均须通过以下三态回归测试（由外部测试集 `_tests/test_r15_v2.py` 锁定）：

### 1. 正例（期望：`kg_build` OK、`sh run_queries.sh` 重放一致、`kg_check.py` 退出码 `0` 且 0 WARN）
- **多形态与多学科语料**：双篇 Manifest + JATS XML（含 `<table-wrap>`）+ 汇总索引（含改名 `.txt` XML 嗅探、损坏单文件降级）；无 Manifest 的 PDF / DOCX / CSV / TSV / JSONL / HTML / Markdown 混合语料；完整产出 `$WORK/{contract_summary.json, clean_corpus.md, tables_and_metrics.md}`。
- **增量更新**：传入 `--base-graph` 合并新论文，保留底图 `node_id`，正确生成 `incremental_changes` 与 `change_records`。
- **异构 `output_contract`**：扁平契约、嵌套 `graph: {nodes, edges}` 契约、`direct_fields` 含元信息键、`additionalProperties: false` 与顶层 `enum` 锁定、`uncertainty` 为数组或对象两种形态；嵌套字段（`depth > 1`）违例只记入 `warnings[]`（退出码仍为 `0`）。
- **只读零副作用**：运行 `kg_ingest.py` 与 `kg_check.py` 前后，`/app/output/result.json` 字节级哈希完全不变，且不产生任何 `audit.json`。

### 2. 科研告警例与嵌套检查（期望：`kg_check.py` 退出码 `0`，但精确报告对应 `WARN`）
- `NESTED_FIELD_MISSING` / `NESTED_TYPE_MISMATCH` / `NESTED_ENUM_VIOLATION` / `NESTED_EXTRA_FIELD`（所有 `depth > 1` 嵌套契约问题）
- `INCOMPARABLE_CONTRADICTS`（不同场景/数据集/队列/指标下误建同条件 `contradicts` 边）
- `QUOTE_NOT_FOUND`（携带 `closest_snippet` 与相似度）
- `LOCATOR_OUT_OF_BOUNDS`（不存在的段落 ID，或非分页语料出现非空 `page`）
- `DANGLING_EDGE` 与 `SELF_LOOP`
- `OVERLONG_PREDICATE`（超过 4 词或 40 字符的自然语言谓词）
- `COMPARISON_NO_CONDITIONS`（比较/冲突边未填写 `conditions`）
- `SUSPECT_INSTANCE_MERGE`（多来源实例并入非 `concept` 节点，或单 `instance` 节点混引多篇证据）
- `REPLAY_INCONSISTENT`（修改 `queries_results.json` 后重放失配）
- `PREVIEW_MISSING`（输出目录有图谱但无有效 PDF/PNG 预览）

### 3. 硬阻断负例（期望：`kg_check.py` 退出码 `1`，精确报告对应 `ERROR`）
- `BAD_JSON`（`result.json` 缺失、语法损坏、顶层非 JSON 对象、重复键或含 `NaN`/`Infinity`）
- `CASE_ID_MISSING` / `CASE_ID_MISMATCH`
- `REQUIRED_FIELD_MISSING`、`TYPE_MISMATCH` 与 `ENUM_VIOLATION`（严格限于 `depth <= 1` 顶层字段）
- `EXTRA_FIELD_FORBIDDEN`（严格契约下存在未声明顶层字段）
- `DECLARED_FILE_ESCAPE` / `DECLARED_FILE_MISSING` / `DECLARED_FILE_EMPTY`（声明文件路径逃出 `/app/output`、缺失或为 0 字节）
- `TEXT_CORRUPTION`（含 NUL/连续乱码 `\ufffd`、未闭合 Markdown 代码围栏、不匹配 LaTeX `\begin`/`\end` 环境）
