# 同条件公平对照与本地回归自评方案

本指南用于客观验证本 `r10` Skill 相较无 Skill 基线模型的质量增益，并固化正例、警告例与负例的自动化回归基线。

---

## 一、同条件公平 A/B 对照协议

为避免“跑分自嗨”，对照评测必须严格锁定以下条件：

1. **同输入与同契约**：基线组（Baseline，仅给原始 `case.json` + `task.md` + 文献文件）与实验组（`r10` Skill，按 `SKILL.md` 两步调用）使用完全相同的输入目录与 `output_contract`。
2. **同模型与同预算**：两组使用相同推理模型、相同最大输出长度与相同墙钟超时上限。
3. **盲评打分**：隐藏组别标识，将两组的 `result.json` 与笔记正文交由独立评审按下方 100 分量表逐项打分。

### 5 类基准评测场景

| 场景编号 | 输入特征 | 重点考察维度 |
|---|---|---|
| S1 单篇 PDF 精读 | 含非标准节序、图表及未报告超参 | 原章节骨架对齐（对得上）、未报告项标注 |
| S2 多篇横向综合 | ≥2 篇跨格式文献（如 PDF + MD + CSV） | 横向对比矩阵、共同条件下公平比较 |
| S3 已有笔记核改 | 含错漏数字与缺失锚点的草稿笔记 | 纠偏精准度、逐字引文补齐（找得回） |
| S4 含扫描页缺口 | PDF 含 1–2 页空白/扫描页 | `unreadable_page` 诚实记入 `uncertainty`，不猜数 |
| S5 混合格式+嵌套契约 | DOCX + BibTeX + 复杂 JSON Schema | 契约零报错、`format`/`file` 元信息不误判 |

---

## 二、100 分盲评量表（紧扣题面四大维度）

| 核心维度 | 分值 | 细化验收判据 |
|---|---|---|
| **1. 对得上** | 25 分 | 笔记骨架与原论文章节顺序/层级一致（12 分）；写明节间论证承接（5 分）；多篇场景先建横向对比矩阵而非逐篇堆砌（8 分） |
| **2. 留得住** | 25 分 | 覆盖研究问题、数据、方法、发现、局限等六要素（10 分）；每条主发现显式绑定前提条件（数据集/分母/基线/预算）（10 分）；负结果与 `not_reported` 诚实标注（5 分） |
| **3. 找得回** | 25 分 | 核心结论与数字均附细粒度锚点（文件名+节号+页码/行号/表号）（12 分）；逐字短引能在原文命中（8 分）；派生计算透明且可复算（5 分） |
| **4. 用得上** | 25 分 | 人读笔记与机读 `result.json` 口径 100% 一致（10 分）；三层声音（实证/作者推测/读者评注）清晰分离（8 分）；术语别名表、标签与后续问题可直接复用（7 分） |

**晋级门槛**：实验组总分须显著高于基线组（建议 ≥ +15 分），且在“前提条件绑定”与“可回查锚点命中率”两项不得出现单项退化。

---

## 三、自动化回归测试矩阵（`_tests/test_r10_v2.py`）

每次修改脚本或方法论后，运行单元测试验证三类场景 100% 符合预期：

| 测试类别 | 覆盖用例 | 期望行为 |
|---|---|---|
| **抽取器（`extract_lit.py`）** | `properties`/`direct_fields`/`output_fields`/`fields`/`schema`/`allOf` 契约；MD/TXT/CSV/BibTeX/DOCX/PDF（含扫描页）；已有 `result.json` | 不把 `format`/`file`/`title` 当必填字段；准确构建章节树与 `unreadable_pages`；对 `$OUTPUT/result.json` 零副作用 |
| **正例（`verify_notes.py`）** | 外置笔记契约、内联正文契约、含一步派生数值（差值/增幅/比例）与合理舍入 | 退出码 `0`、`errors == []`、`derived > 0`、`unverified == 0`、忽略英文正文词与锚点行号 |
| **警告例（`verify_notes.py`）** | 缺前提条件、漏章节、可疑无来源数字、未命中引文、越界页码、多篇缺对比矩阵 | 退出码保持 `0`，准确输出对应 `warnings[].code` 提醒 |
| **负例与只读（`verify_notes.py`）** | 坏 JSON、`case_id` 错误、必填缺失、类型错配（含 `bool` 冒充 `int`）、`enum` 违背、文件缺失/空文件、未闭合代码围栏、LaTeX 环境错配、乱码（`\ufffd`/PUA/`(cid:)`） | 退出码 `1`，准确命中对应 `errors[].code`；代码块内 LaTeX 不误杀；`result.json` 与笔记 SHA-256 前后完全不变 |

---

## 四、发版前静态核验命令

```bash
# 1. 确认无字节码污染跑通全部单元测试
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest ../_tests/test_r10_v2.py -v

# 2. 验证包内严格 8 文件、无 __pycache__、无 evals/、语法无误
find . -maxdepth 3 -not -path '*/.*' | sort
PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile scripts/extract_lit.py scripts/verify_notes.py

# 3. 本地端到端验证两步调用零副作用（工作目录独立于正式输出）
PYTHONDONTWRITEBYTECODE=1 python3 scripts/extract_lit.py --input /tmp/case/in --work /tmp/case/work --output /tmp/case/out
PYTHONDONTWRITEBYTECODE=1 python3 scripts/verify_notes.py --input /tmp/case/in --work /tmp/case/work --output /tmp/case/out
```
