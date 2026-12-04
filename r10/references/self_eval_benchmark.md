# 同条件公平对照与本地回归自评方案（v2.1.0）

本方案用于验证 `r10` v2.1.0 相对无 Skill 基线的实际质量增益，并定义正例、警告例与负例的自动化回归验收基线。

---

## 一、同条件公平 A/B 对照协议

1. **锁定同输入与同契约**：基线组（仅给 `/input/case.json`、`task.md` 与原文）与实验组（加载 `r10` v2.1.0，执行 `extract_lit.py` → 早落盘 → 终稿 → `verify_notes.py`）使用完全相同的输入文件、契约、`model` 与 `64 请求 / 900 秒 / 16384 tokens` 预算。
2. **盲评打分**：隐藏组别后，按下方 100 分量表在 5 类学科场景上逐项盲评。

### 5 类跨学科基准场景

| 场景 | 学科与材料特征 | 重点检验项 |
|---|---|---|
| S1 数据/ML 论文（PDF + 表注） | 含多基线、消融表、负结果与未报告种子 | 基线身份区分、表注读数、早落盘→`success` |
| S2 临床/人群研究（JATS XML） | 含 `#p12`/`#tab1`、ITT vs PP 与失访分母 | 纳排与分母追踪、原生 `#id` 锚点 |
| S3 实验/仪器报告（CSV + DOCX） | 含温压工况与 `<LOD` 检出限 | `<LOD` vs `0` vs `NR` 区分、表格汇总无遗漏 |
| S4 综述 + Meta 分析（XML/PDF） | 含 PRISMA 漏斗、固定/随机合并模型、重复队列与 1 页扫描补件 | 综述 vs 原研究三层区分、不误归为 `existing_notes`、跨篇对比矩阵与 `uncertainty` |
| S5 理论证明 + 内联契约（TeX/JSON） | 含嵌套 Schema（`depth > 1`）与定理假设 | `depth <= 1` 顶层校验不误杀、假设绑定 |

---

## 二、100 分盲评量表（紧扣四大核心维度）

| 核心维度 | 分值 | 细化判据 |
|---|---|---|
| **对得上** | 25 分 | 按 `paper_outline.json` 原章节树与节 ID 组织（12 分）；节间逻辑承接清楚（5 分）；多篇先建对比矩阵而非孤立堆砌（8 分） |
| **留得住** | 25 分 | 五问卡片与学科专项核查齐全（10 分）；每条发现绑定前提条件与分析分母（10 分）；负结果与 `NR`/`<LOD` 诚实标注（5 分） |
| **找得回** | 25 分 | 全部结论与数字附格式原生锚点（`[S1 p.3, ¶2]`/`[S2 L10-18]`/`[S3 #p12]`/`[S4 /sections/0]`）（12 分）；逐字短引命中（8 分）；派生算式透明可复算（5 分） |
| **用得上** | 25 分 | 人读笔记与 `result.json` 100% 同源（10 分）；三层声音分离（8 分）；别名知识点与后续问题可直接复用（7 分） |

---

## 三、自动化回归测试矩阵（`../_tests/test_r10_v2.py`）

| 测试分组 | 覆盖核心行为 | 断言标准 |
|---|---|---|
| **1. `extract_lit.py` 4 文件与多格式** | 输出 `contract_summary.json`、`paper_outline.json`、`clean_paper.md`、`tables_and_figures.md` + `lit_index.json`；解析 HTML / JATS XML（`#p12`/`#tab1`）、PDF、MD、CSV、JSON Pointer、DOCX、BibTeX；过滤目录与参考文献子项；`systematic_review.xml`/`综述.md` 不误判草稿；兼容各类 `output_contract` 与 `$WORK` 防护 | 5 份 `$WORK` 文件齐备；绝不写入/改动 `$OUTPUT/result.json`；元信息键不被误判为必填字段 |
| **2. `verify_notes.py` 顶层门禁与正例** | `depth <= 1` 顶层校验通过；`uncertainty` 兼容数组与对象；**`depth > 1` 嵌套违背及普通嵌套 `metadata.path` 均降级/不阻断**；`findings: null`/整数/超长数字不崩溃；智能数字核查放行一步派生与英文叙述词 | 退出码 `0`、`error_count == 0`；嵌套问题只进入 `warnings[]` 不阻断合法交付 |
| **3. 质量告警与分源回查** | 缺前提、漏章节、可疑无来源数字、未命中引文、跨文献错引、单篇 `[S1 p.8]` 越界页码、无效 `#id`、多篇缺对比矩阵 | 退出码仍为 `0`；`ANCHOR_QUOTE_CHECK` 为未命中引文附 `closest_snippet` 并标出无效分源页码 |
| **4. 负例硬阻断与零副作用** | 坏 JSON、重复键（`RESULT_DUPLICATE_KEY`）、`NaN`/`Infinity`/`1e999`（`RESULT_INVALID_JSON_CONSTANT`）、路径逃逸/URL/空 `notes_file`/缺失 `companion_files`、`case_id` 错配、顶层类型/`enum` 错配、文件缺失/空、乱码、未闭合围栏、LaTeX 错配 | 退出码 `1`，准确命中对应 error code；`result.json` 与笔记 SHA-256 前后不变 |

---

## 四、静态体检命令

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest ../_tests/test_r10_v2.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -c "from pathlib import Path
for p in ('scripts/extract_lit.py', 'scripts/verify_notes.py'):
    compile(Path(p).read_bytes(), p, 'exec')"
```
