# 文献翻译（段落级双语对照）

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的 DeepSeek Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 长文一次性翻译：后半段压缩成大意或漏段，术语前后不一，数字、引用编号、否定与限定词在译文中漂移，且无法逐段回查。

本 Skill 的做法：**确定性的工作交给脚本**（解析、核对、计数、格式化），**需要理解的判断交给模型**，并把每一步的依据和自检结果写进结果，便于第三方复核。

## 输入与输出
- **输入**：论文 PDF 或其原文单元、纯文本/Markdown；可附术语表。
- **输出**：bilingual.md（带段号锚点和页码的双语对照）、alignment.json（段级对齐与状态）、glossary.json（术语表与译名依据；某段词义不同时用 `exceptions` 登记例外段号和理由）、review_items（需人工确认）、result.json。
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
| `scripts/segment.py` | 按原文单元切段、合并跨页跨栏续段、切句、按词数分批 |
| `scripts/mask.py` | 公式、引用、URL/DOI 占位符保护与还原 |
| `scripts/glossary.py` | 候选术语抽取；术语表执行率与冲突检查 |
| `scripts/trans_check.py` | 漏段、数字、引用、公式、否定、限定、未译、长度比、术语逐段检查；表格行列数、数字/缺失值单元格逐格核对，表格整表未译；术语冲突 |
| `scripts/assemble.py` | 拼装双语对照 Markdown 和对齐 JSON |
| `scripts/batch.py` | 按批次打印待译文本（已保护占位符）和本批必须使用的术语 |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/source_index.py` | 把 PDF/MD/TeX/DOCX/HTML/JATS/JSON/CSV 切成带定位的原文单元 units.jsonl |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/show_units.py` | 按章节、页码、关键词、阅读序号紧凑打印原文单元 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、补渲染预览、写来源与用时 |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- 仅 Python 标准库。
- 不联网，不调用外部接口。

## 适用范围与限制
脚本检查的是形式保真（数字、引用、术语、否定/限定词是否出现），语义准确仍需模型复核和人工抽查；参考文献列表默认不译。
所有脚本只输出从输入中得到的信息；遇到缺失、冲突、无法判断的情况会如实记录，不会补造数据。

## 自查方法
- 每个检查脚本把结果写到 `$CASE_WORK_DIR/checks/*.json`（`ok`、`counts`、`issues`），`finalize.py` 汇总进 `result.json.self_check`。
- `verify_quotes.py` 保证结果里的每条原文短引都能在原文中逐字找到。
- `references/rubric.md` 是评分对照表（题面考察点 → 证据位置），`examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；改动记录见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json.self_check` 和 `checks/` 里的报告。
