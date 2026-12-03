# Nanopublication 构建与核验 Skill（r14 v2.0.0）

面向科研文献与实证报告的结构化 Nanopublication 构建技能，围绕**“拆得细 / 对得上 / 追得回 / 读得懂”**四大核心指标设计，采用完全解耦、零黑箱、只读校验的三脚本透明流水线。

---

## 核心能力与设计原则

1. **拆得细（原子化拆解）**：坚持“单条断言 = 单个可独立证伪命题”，拆解 `respectively`/“分别”/多指标/多基线并列句，并将共同条件（物种、数据集、样本量、时间点、基线）复制到每条子断言。
2. **对得上（最小逐字证据与表内逐格定位）**：每条断言绑定最小逐字短引及页码、章节或表格 `{id, row, column}` 坐标；严格区分本文实证（`original_finding`）与他引（`cited_work`），区分 `direct`/`table`/`figure_table_only`；无据候选进入 `rejected_candidates`。
3. **追得回（零编造溯源链）**：文献元数据仅取自输入材料，缺项填 `null` 绝不猜补或编造 DOI，缺 DOI 使用确定性 `urn:local:doc:<sha256>`；扫描页或缺失项诚实记入 `uncertainty`。
4. **读得懂（四图序列化与 Trusty URI）**：严格分离 `Head`、`assertion`、`provenance`、`pubinfo` 四图；否定/零结果断言采用重化 `rdf:Statement` 导出，**绝不输出裸正向三元组**；默认生成 `RA` + 43 位 base64url 的 Trusty URI 并校验 TriG/JSON-LD 语法。

---

## 九文件极简强核结构

```text
r14/
├── SKILL.md                             # 核心方法论与三步透明流（v2.0.0）
├── README.md                            # 项目概述与快速上手
├── GITHUB_URL.txt                       # 公开仓库与入口声明
├── examples/end_to_end_example.md       # 自包含端到端示范（正负重化与双契约）
├── references/
│   ├── np_rubric_and_patterns.md        # 拆解范式、词表规范、四图模板与防陷阱
│   └── self_eval_benchmark.md           # 同条件 A/B 评测与回归验收基线
└── scripts/
    ├── np_ingest.py                     # 只读多格式提取与工作台（不碰 result.json）
    ├── np_export.py                     # 四图 TriG/JSON-LD/JSONL + Trusty URI 导出
    └── np_verify.py                     # 严格只读契约与科学质量体检（零副作用）
```

---

## 三步透明工作流

```bash
# 1. 只读解析输入文献与 case.json 契约，生成工作台
PYTHONDONTWRITEBYTECODE=1 python3 scripts/np_ingest.py

# 2. 精读原文提炼 assertions.jsonl 后导出四图产物，并按契约写入 /app/output/result.json
PYTHONDONTWRITEBYTECODE=1 python3 scripts/np_export.py \
  --assertions /app/work/assertions.jsonl \
  --index /app/work/np_index.json \
  --out-dir /app/output

# 3. 严格只读体检（契约、四图语法、Trusty URI、引文、表值、数值派生、原子性与双重否定）
PYTHONDONTWRITEBYTECODE=1 python3 scripts/np_verify.py
```

- `/app/output/result.json` 由执行 Agent 对照 `np_workbench.md` 展示的 `output_contract` 直接精准写入，三个脚本均**绝不改写 `result.json`**。
- 运行 `python3 scripts/np_export.py --dump-vocab` 可查看推荐受控关系词表；自定义 `snake_case` 或完整 URI 谓词同样受支持。
