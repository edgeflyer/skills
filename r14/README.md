# Nanopublication 构建与核验 Skill（r14 v2.1.0）

面向多学科科研文献与实证报告的结构化 Nanopublication 构建技能，围绕**“拆得细 / 对得上 / 追得回 / 读得懂”**四大核心指标打造，采用四文件工作区 + 三脚本透明解耦流水线。

---

## 核心升级与工程特性（v2.1.0）

1. **专职四文件只读工作区（`np_ingest.py`）**：
   - 在 `$WORK` 清晰产出 `contract_summary.json`（递归解包任意 `output_contract` 并过滤元信息键、检测 `status_locked_to_success`）、`np_index.json`、`clean_paper.md`（带页码/行号/节号原生锚点，覆盖 PDF/MD/TXT/HTML/JATS XML/DOCX/BibTeX/CSV/TSV/JSON）与独立的 `tables_and_metadata.md`（逐表逐格坐标 + 表注/单位 + 文献元数据 + `urn:local:doc:<sha256>`）。
2. **五大学科原子拆解与早落盘保护**：
   - 覆盖 ML 基准、临床 RCT/队列、物理化学材料（`<LOD` 与工况）、生物湿实验与理论定理反例；内置防超时“早落盘”与 `enum: ["success"]` 草案保护规则。
3. **四图标准序列化与 Trusty URI（`np_export.py`）**：
   - 严格分离 `Head`、`assertion`、`provenance`、`pubinfo` 四图；否定/零结果仅输出重化 `rdf:Statement`（零裸正向三元组泄漏）；支持 Trusty URI（`RA`+43 位复算核对）与自定义 `snake_case`/URI 谓词。
4. **严格只读 + `depth <= 1` 顶层硬门禁（`np_verify.py`）**：
   - 严格 JSON 解析（拒绝 `NaN`/`Infinity` 与重复键）与 `/app/output/` 路径收敛校验；硬错误（退出码 1）严格限于 `depth <= 1` 顶层契约与文件/语法损坏，全部嵌套子项（`depth > 1`）及引文/表值/派生数/原子性/防双重否定审查均作非阻断 `warnings[]`（退出码 0）。

---

## 九文件极简结构

```text
r14/
├── SKILL.md                             # v2.1.0 核心专家手册与四步闭环
├── README.md                            # 项目说明与四步用法
├── GITHUB_URL.txt                       # 公开仓库地址与入口声明
├── examples/end_to_end_example.md       # 端到端合成示范（含双契约与重化）
├── references/np_rubric_and_patterns.md # 拆解范式、34词受控词表与四图模板
├── references/self_eval_benchmark.md    # 同条件 A/B 评测与回归验收基线
└── scripts/
    ├── np_ingest.py                     # 只读提取与 4 文件工作区构建器
    ├── np_export.py                     # 确定性四图 TriG/JSON-LD/JSONL + Trusty URI
    └── np_verify.py                     # 严格只读 depth<=1 门禁与科研质量体检器
```

---

## 四步透明执行命令

```bash
# 1. 只读建台：在 /app/work 生成 contract_summary.json、np_index.json、clean_paper.md、tables_and_metadata.md
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/np_ingest.py

# 2. 早落盘防超时：导出首批原子断言四图，并写阶段版（或 enum 锁定时写 /app/work/draft_result.json）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/np_export.py \
  --assertions /app/work/assertions.jsonl --index /app/work/np_index.json --out-dir /app/output

# 3. 补全重导出与终版交付：全量补齐后重跑 np_export.py，按 contract_summary.json 写入 /app/output/result.json
# 4. 只读门禁复验：校验 depth<=1 契约、严格 JSON、四图语法与科研质量（写 /app/work/verify_report.json）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/np_verify.py
```

- 三步脚本共用 `CASE_INPUT_DIR` / `CASE_WORK_DIR` / `CASE_OUTPUT_DIR`（支持 `--input`/`--work`/`--output` 覆盖），且**绝不改写 `/app/output/result.json`**；查看推荐词表：`python3 /skills/weekly-skill/scripts/np_export.py --dump-vocab`。
