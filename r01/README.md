# 文献文档解析（科研 PDF → 结构化结果）

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的 DeepSeek Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 直接线性抽字：双栏串栏、页眉页脚混入正文、表格行列错位、读不出的部分被猜着补齐，而且给不出页码和区块位置。

本 Skill 的做法：**确定性的工作交给脚本**（解析、核对、计数、格式化），**需要理解的判断交给模型**，并把每一步的依据和自检结果写进结果，便于第三方复核。

## 输入与输出
- **输入**：真实论文 PDF（单栏/双栏/多栏、跨页表格、公式、扫描页）。
- **输出**：document.md（按版面顺序的结构化全文，带区块锚点）、blocks.jsonl（每块页码/坐标/类型/章节/原文）、tables.json + CSV、pages.json（每页栏数、文字层、乱码率、OCR）、页面预览 PNG、result.json。
- `result.json` 统一包含：契约字段、`status`（success / partial / unknown / refused）与原因、`evidence`（原文定位与逐字短引）、`uncertainty`（材料缺失、原文未报告、冲突、工具失败、时间不足分开列）、`human_confirm`、`change_log`、`artifacts`、`self_check`（各脚本的计数和问题）、`provenance`（输入哈希、工具版本、用时）。

## 调用方式
1. **作为 Skill**：把本目录放到 Agent 的 skills 目录（DeepSeek Harness 为 `/skills/weekly-skill/`），给出任务（`/input/task.md` 与材料）。Agent 按 `SKILL.md` 的步骤执行。
2. **手工运行脚本**：所有脚本都是独立命令行程序，`python3 scripts/<脚本>.py --help` 查看参数。路径默认值可用环境变量覆盖：`CASE_INPUT_DIR`（默认 `/input`）、`CASE_WORK_DIR`（默认 `/app/work`）、`CASE_OUTPUT_DIR`（默认 `/app/output`）。

本地完整走一遍：
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/work CASE_OUTPUT_DIR=/tmp/output
python3 scripts/common/probe.py && python3 scripts/common/source_index.py
# 按 SKILL.md 的“本题流程”依次运行本题脚本
python3 scripts/common/verify_quotes.py; python3 scripts/common/finalize.py
```

## 脚本
| 脚本 | 作用 |
|---|---|
| `scripts/pdf_layout.py` | 版面解析：栏识别、阅读顺序、页眉页脚、标题层级、题注、参考文献、公式、断词合并（复合词保留连字符）、OCR 降级；跨页/跨栏续接段落自动互链（`continues_in`/`continued_from`，首行缩进的新段落不连）；按字号和基线还原上下标（`text_markup`，如 `η_{t}`、`n^{−1}`）；“Figure 1 shows …”“图1 展示了…”这类正文句不当题注，图内坐标轴和标签标成 `figure_text`（题注在图上方或下方都行） |
| `scripts/pdf_tables.py` | 表格抽取（PyMuPDF find_tables / pdfplumber），题注匹配，跨页续表合并 |
| `scripts/pdf_audit.py` | 逐页覆盖率、重复块、顺序缺口、不可读页、表格行列一致性 |
| `scripts/render_pages.py` | 页面渲染为 PNG，供人工或模型核对 |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/source_index.py` | 把 PDF/MD/TeX/DOCX/HTML/JATS/JSON/CSV 切成带定位的原文单元 units.jsonl |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/show_units.py` | 按章节、页码、关键词、阅读序号紧凑打印原文单元 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、补渲染预览、写来源与用时 |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- PyMuPDF（首选）或 poppler 的 pdftotext/pdftoppm 或 pypdf；可选 pdfplumber、tesseract。
- 不联网，不调用外部接口。

## 适用范围与限制
复杂嵌套表格和图片型表格只能定位、不能可靠还原单元格；公式只保留字符和编号，不转 LaTeX 语义；OCR 依赖镜像中的 tesseract 及语言包。
所有脚本只输出从输入中得到的信息；遇到缺失、冲突、无法判断的情况会如实记录，不会补造数据。

## 自查方法
- 每个检查脚本把结果写到 `$CASE_WORK_DIR/checks/*.json`（`ok`、`counts`、`issues`），`finalize.py` 汇总进 `result.json.self_check`。
- `verify_quotes.py` 保证结果里的每条原文短引都能在原文中逐字找到。
- `references/` 里有字段说明、规则表和评分表，`examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；每版改了什么、为什么改见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json.self_check` 和 `checks/` 里的报告。
