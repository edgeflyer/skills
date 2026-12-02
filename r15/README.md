# 文献知识图谱构建

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的 DeepSeek Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 按字符串把两篇论文的同名样品/模型/数据集合并，把第一篇的 DOI 套到第二篇，编造页码，列出查询却不实际执行。

本 Skill 的做法：**确定性的工作交给脚本**（解析、核对、计数、格式化），**需要理解的判断交给模型**，并把每一步的依据和自检结果写进结果，便于第三方复核。

## 输入与输出
- **输入**：多篇论文的 JSON/JATS（如 corpus-manifest.json、material.json、primary/secondary-material.json、publisher XML），或 PDF。
- **输出**：graph.json（节点、边、对齐决定、统计）、queries_results.json（实际执行的查询、结果子图、证据、空结果原因）、export/（GraphML、CSV、DOT、PNG/SVG 预览）、result.json。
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
| `scripts/kg_corpus.py` | 自适应解析多篇语料（JSON/JATS 按内容识别），按篇分来源；输出 `source_audit.json`：DOI 身份、manifest 哈希、出版方 XML 与正文逐段比对、汇总索引归属 |
| `scripts/kg_build.py` | 节点/边/对齐的完整性与证据校验，派生 is_instance_of 边，禁止页码字段 |
| `scripts/kg_query.py` | match / neighbors / path / shared_concepts 四类查询的执行器；`--write-runner` 生成离线重放脚本，`--expect` 与已交付结果逐项比较 |
| `scripts/kg_export.py` | 导出 GraphML/CSV/DOT 与渲染预览 |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/source_index.py` | 把 PDF/MD/TeX/DOCX/HTML/JATS/JSON/CSV 切成带定位的原文单元 units.jsonl |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/show_units.py` | 按章节、页码、关键词、阅读序号紧凑打印原文单元 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、补渲染预览、写来源与用时 |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- 仅 Python 标准库；可选 matplotlib 或 graphviz dot 生成 PNG。
- 不联网，不调用外部接口。

## 适用范围与限制
实体与关系由模型抽取，脚本负责证据和结构约束；查询语言只覆盖常用模式。
所有脚本只输出从输入中得到的信息；遇到缺失、冲突、无法判断的情况会如实记录，不会补造数据。

## 自查方法
- 每个检查脚本把结果写到 `$CASE_WORK_DIR/checks/*.json`（`ok`、`counts`、`issues`），`finalize.py` 汇总进 `result.json.self_check`。
- `verify_quotes.py` 保证结果里的每条原文短引都能在原文中逐字找到。
- `references/rubric.md` 是评分表（题面考察点对应到交付物里可核对的文件或字段），节点、边、对齐、查询的字段格式见 `SKILL.md`；`examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；每版改了什么、为什么改见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json.self_check` 和 `checks/` 里的报告。
