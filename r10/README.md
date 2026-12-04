# r10 文献总结与结构化笔记（v2.1.0）

独立、精炼、工程硬核的学术文献精读与多文献横向综合 Skill。紧扣**对得上**（原章节树与真实论证脉络）、**留得住**（5 大学科核查、五问卡片、前提条件与负结果）、**找得回**（格式原生锚点与逐字短引）、**用得上**（人机同源、三层声音分离、别名知识点与后续问题）四大准则。

## 一、8 文件架构

| 文件 | 核心职责 |
|---|---|
| `SKILL.md` | 核心手册（v2.1.0）：四步闭环+早落盘规则、5 大学科核查、五问卡片、定量核查与原生锚点 |
| `README.md` | 架构概览、4 份专职工作区说明、命令行覆盖与分级门禁说明 |
| `GITHUB_URL.txt` | 公开仓库地址与入口文件（`https://github.com/edgeflyer/skills/tree/main/r10` 与 `SKILL.md`） |
| `examples/end_to_end_example.md` | 完整端到端示范：早落盘半成品 → 终稿 `success`、多学科定量与双契约对照 |
| `references/notes_rubric_and_patterns.md` | 5 大学科核查表、五问卡片、多篇横向对比矩阵与格式原生锚点规范 |
| `references/self_eval_benchmark.md` | 同条件公平 A/B 对照协议、100 分盲评量表与正/警/负自动化回归矩阵 |
| `scripts/extract_lit.py` | 只读抽取与 4 份工作区构建器（含 HTML/JATS XML 解析与独立图表汇总结算） |
| `scripts/verify_notes.py` | 只读校验器：`depth <= 1` 顶层硬门禁、严格 JSON 与路径逃逸拦截、科研质量告警 |

## 二、标准四步执行流程

支持 `PYTHONDONTWRITEBYTECODE=1` 与环境变量（`CASE_INPUT_DIR`、`CASE_WORK_DIR`、`CASE_OUTPUT_DIR`）或 CLI 覆盖：

```bash
# 1. 只读抽取 4 份专职工作区 + lit_index.json（绝不触碰 $OUTPUT）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/extract_lit.py \
  --input /input --work /app/work --output /app/output

# 2. 先写非空外置骨架或内联正文，再原子落盘 result.json（合规时先写 partial）
# 3. 精读补全后定级终稿（未阻断主结论即 success，缺口入 uncertainty）

# 4. 只读验收写入 $WORK/verify_report.json，并通读完整报告
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/verify_notes.py \
  --input /input --work /app/work --output /app/output
```

非沙箱目录执行可用技能根目录下同名脚本（同接口，无外置路径字段可加 `--notes`）。

## 三、v2.1.0 核心工程特性

1. **4 份专职工作区 + `lit_index.json`（及 `verify_report.json`）**：
   - `contract_summary.json`：解包 `case_id`、`output_contract` 顶层字段与 `companion_files`，过滤元信息键。
   - `paper_outline.json`：恢复原章节树与唯一节 ID（`S1:s001`），过滤页眉页脚、目录重影与参考文献子条目。
   - `clean_paper.md`：去噪后附原生锚点（`[S1 p.3, ¶2]`、`[S2 L10-18]`、`[S3 #p12]`、`[S4 /sections/0]`；默认 80k 截断，余部见 `lit_index.json`）。
   - `tables_and_figures.md`：汇总 PDF/MD/CSV/DOCX/HTML/JATS XML 表格、脚注、前 80 题注与前 100 数字行，截断余项见 `lit_index.json`。
2. **严格 `depth <= 1` 顶层硬门禁**：
   - **硬阻断 `errors[]`（退出码 1）**：`result.json` 缺失、非法 JSON、重复键、`NaN`/`Infinity`/`1e999`、根非对象、`case_id` 异常、顶层契约违背（兼容 `uncertainty` 为数组或对象）、交付文件越界/缺失/为空、乱码与代码围栏/LaTeX 错配。
   - **非阻断 `warnings[]`（退出码 0）**：全部 `depth > 1` 嵌套字段细节，以及章节对齐、五问卡片、前提绑定、三层声音、分源页码与 `closest_snippet` 回查、数字核查与对比矩阵检查。

## 四、本地单元测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest ../_tests/test_r10_v2.py -v
```
