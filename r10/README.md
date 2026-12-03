# 文献总结与结构化笔记

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的官方评测 Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 写成一段通读摘要：骨架和论文章节对不上，结论丢掉人群/分母/时间窗等成立条件，出处只有'见方法部分'。

本 Skill 的做法：**确定性的工作交给脚本**（解析、核对、计数、格式化），**需要理解的判断交给模型**，并把每一步的依据和自检结果写进结果，便于第三方复核。

## 输入与输出
- **输入**：一篇论文（PDF、Markdown、JATS 等，经 source_index 切成原文单元）。
- **输出**：notes.md（论文卡片、按章节要点（含本节作用与承接）、发现清单、知识点表，每条出处写成可回查的位置，如 `§2 ¶2 · R02 · 第23行`、`§2 · Table 1 行「Usual workflow」`、`§3.2 ¶1 · p.5`，文末附证据索引）、notes.json（机读版）、outline.json（论文真实章节树）、result.json。
- `result.json` 统一包含：契约字段、`status`（success / partial / unknown / refused）与原因、`evidence`（原文定位与逐字短引）、`uncertainty`（材料缺失、原文未报告、冲突、工具失败、时间不足、需人工确认分开列）、`verification`（核对汇总）、`audit_file`；审计类字段（`human_confirm`、`change_log`、`artifacts`、`self_check`、`provenance`）由 finalize 封存到同目录 `audit.json`。

## 调用方式
1. **作为 Skill**：把本目录放到 Agent 的 skills 目录（官方评测 Harness 为 `/skills/weekly-skill/`），给出任务（`/input/task.md` 与材料）。Agent 按 `SKILL.md` 的步骤执行：一次 `r10_prepare.py` 盘点、建索引、出章节树和笔记骨架；模型按骨架写笔记分块；一次 `r10_finish.py` 完成定位、渲染、核对和交付。
2. **手工运行脚本**：所有脚本都是独立命令行程序，`python3 scripts/<脚本>.py --help` 查看参数。路径默认值可用环境变量覆盖：`CASE_INPUT_DIR`（默认 `/input`）、`CASE_WORK_DIR`（默认 `/app/work`）、`CASE_OUTPUT_DIR`（默认 `/app/output`）。

本地完整走一遍：
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/work CASE_OUTPUT_DIR=/tmp/output
python3 scripts/r10_prepare.py   # 盘点 + 原文索引 + 章节树 + 笔记骨架
# 按 SKILL.md 第 2 步把笔记写进 $CASE_WORK_DIR/parts/*.json
python3 scripts/r10_finish.py    # 拼装 + 定位 + 渲染 + 核对 + 交付（可反复运行）
```

## 脚本
| 脚本 | 作用 |
|---|---|
| `scripts/r10_prepare.py` | 一次调用完成 probe、source_index、section_tree，打印契约字段清单、task.md、章节树与论文全文（带 locator），写好笔记骨架 `parts/00_skeleton.json` |
| `scripts/r10_finish.py` | 一次调用完成：拼装笔记分块 → 补 locator → 渲染 notes.md（含证据索引）→ 核对引文、数字、章节覆盖 → 交付 notes.md / notes.json → 契约字段精简写入 result.json → finalize（含 verify_quotes）。可反复运行 |
| `scripts/section_tree.py` | 按论文自身标题建章节树，归属段落和图表题注 |
| `scripts/locate_anchors.py` | 给每条证据补可读位置 locator（章节、节内段号、论文自带段落编号、表格行、页码/行号）和所在章节 |
| `scripts/audit_notes.py` | 锚点逐字核对、数字必须在锚点中、章节覆盖与顺序、卡片字段状态、发现是否带条件 |
| `scripts/render_notes.py` | 由 notes.json 生成人读版 notes.md（不丢章节层和条目层的额外字段，文末附证据索引），保证两者同源 |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/source_index.py` | 把 PDF/MD/TeX/DOCX/HTML/JATS/JSON/CSV 切成带定位的原文单元 units.jsonl |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/show_units.py` | 按章节、页码、关键词、阅读序号紧凑打印原文单元 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、补渲染预览、写来源与用时 |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- 仅 Python 标准库（PDF 解析见 common/source_index.py 的降级链）。
- 不联网，不调用外部接口。

## 适用范围与限制
章节识别依赖原文单元中的标题判定；扫描件需先 OCR。局限评价等判断性内容需人工确认。
所有脚本只输出从输入中得到的信息；遇到缺失、冲突、无法判断的情况会如实记录，不会补造数据。

## 自查方法
- 每个检查脚本把结果写到 `$CASE_WORK_DIR/checks/*.json`（`ok`、`counts`、`issues`），`finalize.py` 汇总进 `result.json.self_check`（封存后见 audit.json）。
- `verify_quotes.py` 保证结果里的每条原文短引都能在原文中逐字找到。
- `references/rubric.md` 是对照题面逐条自查的评分表；`references/rules.md` 是硬规则；`references/schema.md` 是 notes.json / paper_card / result.json 的字段字典；`references/evidence.md` 记录失败模式与修复对照（数据来自 tests/test_r10_*.py 与 sim/runs/r10-*）。
- `examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；每版改了什么、为什么改见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json.self_check` 和 `checks/` 里的报告。
