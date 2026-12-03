# 文献文档解析（科研 PDF → 结构化结果 + 有据问答）

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的 DeepSeek Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 直接线性抽字：双栏串栏、页眉页脚混入正文、表格行列错位、续表被拆成两张表、公式上下标被压平、读不出的部分被猜着补齐，答案给不出页码和原文。

本 Skill 的做法：**先读契约**（逐条列出 `output_contract` 的必填字段和 task.md 要回答的问题），**机械步骤一条命令做完**（`r01_prepare.py`：版面解析、表格、审计、渲染、组装契约字段），**判断交给模型**（核对、作答、定向修补），**收尾脚本逐条回查**（`r01_finish.py`：引文逐字、数字、表格单元格、页码、异常页登记）。

## 输入与输出
- **输入**：`/input/case.json`（含 `output_contract`）、`/input/task.md`、论文 PDF（单栏/双栏/多栏、跨页表格、公式、扫描页）。
- **交付文件**（`/app/output`）：Markdown 全文（task.md 点名的文件名，默认 `document.md`，每块带 `<!-- unit_id -->` 锚点）、`blocks.jsonl`、`tables.json` + `tables/*.csv`、`page_inventory.json`、`structure.json`、`previews/*.png`、`result.json`、`audit.json`。
- **result.json**：`case_id` + 全部契约字段 + `status`/`status_reason` + `uncertainty` + `parse_status` + `unreadable_regions` + `verification`（7 项检查）+ `audit_file`；问答证据镜像在根级 `evidence`。来源哈希、工具版本、用时、产物清单、自检明细、改动记录在 `audit.json`。字段含义见 `references/schema.md`。
- **两个状态**：`status` 只看契约任务是否完成（必填字段都有效填满 → success）；`parse_status`（ok/partial/failed）如实记录扫描页、无文字层页。材料缺陷不把 status 降成 partial。

## 调用方式
1. **作为 Skill**：把本目录放到 Agent 的 skills 目录（DeepSeek Harness 为 `/skills/weekly-skill/`），给出 `/input` 下的任务和材料，Agent 按 `SKILL.md` 的 Workflow 执行。
2. **手工运行**：路径默认值可用环境变量覆盖：`CASE_INPUT_DIR`（默认 `/input`）、`CASE_WORK_DIR`（默认 `/app/work`）、`CASE_OUTPUT_DIR`（默认 `/app/output`）。

```bash
export CASE_INPUT_DIR=/path/to/case/input CASE_WORK_DIR=/tmp/r01-work CASE_OUTPUT_DIR=/tmp/r01-out
python3 scripts/r01_prepare.py            # probe + 解析 + 交付 + 写契约字段；打印字段清单和逐页状态
# （模型或人工：按 stdout 的“待写”字段作答，核对自动字段，见 SKILL.md 第 3–4 步）
python3 scripts/r01_finish.py             # 7 项检查 + status 判定 + finalize + 紧凑 result.json
```
`examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 脚本
| 脚本 | 作用 |
|---|---|
| `scripts/r01_prepare.py` | 一条命令：probe → pdf_layout → pdf_tables → pdf_audit → render_pages → 组装 blocks / 逻辑表 / 公式 / 图 / 逐页清单 / 章节结构 / 不可读区域，按契约字段名写进 result.json 并交付文件；识别 task.md 里的问题并生成作答骨架 |
| `scripts/r01_finish.py` | 收尾：引文逐字核对、7 项核心 verification + 交付路径实存检查 + Markdown 非阻断质检、status 判定、调用 finalize（`--keep parse_status,unreadable_regions`）、result.json 紧凑排版（数组每项一行） |
| `scripts/pdf_layout.py` | 版面解析：栏识别、阅读顺序、页眉页脚、标题层级、题注、参考文献、公式、断词合并（复合词保留连字符）、OCR 降级；跨页/跨栏续接互链；按字号和基线还原上下标（`text_markup`）；正文句不当题注，图内文字标 `figure_text` |
| `scripts/pdf_tables.py` | 表格抽取（PyMuPDF find_tables / pdfplumber / 词框），题注匹配，跨页续表合并 |
| `scripts/pdf_audit.py` | 逐页覆盖率、重复块、顺序缺口、不可读页、表格行列一致性 |
| `scripts/render_pages.py` | 页面渲染为 PNG，供人工或模型核对 |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/show_units.py` | 按页码、类型、关键词紧凑打印区块原文 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、拆分 result.json / audit.json |
| `scripts/common/source_index.py` | 通用的原文切分工具（本题不用，版面解析直接生成区块） |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- PyMuPDF（首选）或 poppler 的 pdftotext/pdftoppm 或 pypdf；可选 pdfplumber、tesseract、qpdf。
- 不联网，不调用外部接口。

## 适用范围与限制
- 复杂嵌套表格和图片型表格只能定位、不能可靠还原单元格；公式只还原字符、上下标和编号，不转 LaTeX 语义。
- OCR 依赖镜像中的 tesseract 及语言包；没有时扫描页如实登记为不可读，不凭图推断。
- 契约字段按名称和说明自动对应（blocks、tables、equations、page_inventory、figures、sections、references 等）；对应不上的字段由模型按 task.md 手写。
- 所有脚本只输出从输入中得到的信息；缺失、冲突、无法判断的情况如实记录，不补造数据。

## 自查方法
- `r01_finish.py` 的 7 项检查（`required_fields_filled`、`contract_coverage`、`page_range_valid`、`quotes_verbatim`、`numbers_grounded`、`table_consistency`、`missing_info_declared`）写在 result.json 的 `verification`，明细在 `$CASE_WORK_DIR/r01/finish_report.json`；各解析脚本的检查报告在 `$CASE_WORK_DIR/checks/*.json`，汇总在 `audit.json` 的 `self_check`。
- `references/` 里有：`rules.md`（多栏、续接、表格、公式、题注、扫描页、证据锚点的硬规则）、`schema.md`（字段字典）、`evidence.md`（本地案例和测试的实际运行记录）、`rubric.md`（按题面评分点自查的清单）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；每版改了什么、为什么改见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json` 的 `verification`、`audit.json` 和 `checks/` 里的报告。
