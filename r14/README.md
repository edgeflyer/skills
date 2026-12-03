# Nanopublication 构建与校验

> 本目录是一个可被 Agent 调用的 Skill（入口 `SKILL.md`）。主要面向玻尔科学空间的官方评测 Harness，也可以在任何能读写文件、运行 Python 的 Agent 中使用。

## 解决什么问题
基础 Agent 把整段结论塞进一个'断言'，证据贴整段或与断言强度不符，缺来源元数据，导出格式下游程序无法直接解析。

本 Skill 的做法：**确定性的工作交给脚本**（解析、核对、计数、格式化），**需要理解的判断交给模型**，并把每一步的依据和自检结果写进结果，便于第三方复核。

## 输入与输出
- **输入**：论文原文单元与来源元数据；可附候选断言。
- **输出**：assertions.jsonl（原子断言、条件、极性、确定性、归属、证据与位置、置信依据）、nanopubs.trig 与 nanopubs.jsonld（head/assertion/provenance/pubinfo 四图，默认 Trusty URI）、校验报告、result.json。
- `result.json` 统一包含：契约字段、`status`（success / partial / unknown / refused）与原因、`verification`（四图结构 / Trusty URI / 证据逐字回查 / rejected_candidates / 契约字段填满）、`uncertainty`（材料缺失、原文未报告、冲突、工具失败、时间不足分开列）、`audit_file`（审计字段：产物、哈希、用时等在 audit.json）。

## 调用方式
1. **作为 Skill**：把本目录放到 Agent 的 skills 目录（官方评测 Harness 为 `/skills/weekly-skill/`），给出任务（`/input/task.md` 与材料）。Agent 按 `SKILL.md` 的三步流程执行：prepare → 逐篇提炼断言 → finish。
2. **手工运行脚本**：所有脚本都是独立命令行程序，`python3 scripts/<脚本>.py --help` 查看参数。路径默认值可用环境变量覆盖：`CASE_INPUT_DIR`（默认 `/input`）、`CASE_WORK_DIR`（默认 `/app/work`）、`CASE_OUTPUT_DIR`（默认 `/app/output`）。

本地完整走一遍（合并流程）：
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/work CASE_OUTPUT_DIR=/tmp/output
python3 scripts/r14_prepare.py    # probe + source_index：契约字段清单、文献摘要、候选断言数提示
# 按 SKILL.md 第 2 步写 assertions.jsonl / rejected.jsonl（或直接用 examples/input 的示例文件）
python3 scripts/r14_finish.py     # np_check + np_export(Trusty) + verify_quotes + finalize
```

## 脚本
| 脚本 | 作用 |
|---|---|
| `scripts/r14_prepare.py` | 一步跑完 probe 与 source_index：列出契约字段（名称/类型/已写或待写）、输入文献摘要（段落/表格计数）与候选断言数提示；自动写 case_id、publication_metadata 进 result.json，生成 units.jsonl、source.json |
| `scripts/r14_finish.py` | 一步跑完 np_check + np_export（--only-valid + --trusty）+ verify_quotes + finalize：交付 TriG/JSON-LD/报告；生成 verification（四图结构、Trusty URI、证据逐字回查、rejected_candidates）；按契约字段判定 status；result.json 目标 < 40 KB |
| `scripts/np_check.py` | 字段与枚举、关系词表、引文逐字命中、数字必须在证据中、表格证据按表/行/列逐格核对、原子性、确定性、重复与冲突、来源完整性；`--show-tables` 列出原文表格的表号、行号、列号 |
| `scripts/np_export.py` | 序列化为 TriG 与 JSON-LD，自检语法；否定断言不写直接三元组；表格证据写出表/行/列；无 DOI 时用本地 URN；`--trusty` 用内容哈希（RA 码）作 nanopub IRI 并复算核对，np_id 存进 pubinfo 的 dct:identifier |
| `scripts/common/probe.py` | 盘点输入、识别 output_contract、探测工具，写 result.json 骨架 |
| `scripts/common/source_index.py` | 把 PDF/MD/TeX/DOCX/HTML/JATS/JSON/CSV 切成带定位的原文单元 units.jsonl |
| `scripts/common/result_tool.py` | 分字段读写 result.json，交付并登记产物，记录不确定项与状态 |
| `scripts/common/verify_quotes.py` | 逐条核对结果中的原文短引是否逐字出现在所指位置 |
| `scripts/common/clock.py` | 按 900 秒预算报告当前所处阶段 |
| `scripts/common/show_units.py` | 按章节、页码、关键词、阅读序号紧凑打印原文单元 |
| `scripts/common/finalize.py` | 校验契约字段、汇总自检、登记产物、补渲染预览、写来源与用时 |

## 依赖
- Python ≥ 3.8；脚本只用标准库，可选依赖缺失时自动降级。
- 仅 Python 标准库；有 rdflib 时自动用其回读校验。
- 不联网，不调用外部接口。

## 适用范围与限制
关系词表为通用科研关系，领域本体（如 RO、SIO）映射需通过 --vocab 提供；原子性检查是启发式，需模型复核。
所有脚本只输出从输入中得到的信息；遇到缺失、冲突、无法判断的情况会如实记录，不会补造数据。

## 自查方法
- 每个检查脚本把结果写到 `$CASE_WORK_DIR/checks/*.json`（`ok`、`counts`、`issues`），`finalize.py` 汇总进 `result.json` 的 `verification` 与 audit.json 的 self_check。
- `verify_quotes.py` 保证结果里的每条原文短引都能在原文中逐字找到。
- `references/` 下：`rules.md` 硬规则（流程规则的权威版本）、`schema.md` NP 字段字典（断言、四图、URI、证据锚点）、`evidence.md` 失败模式与修复对照（数据只来自 tests/ 与 sim/runs/）、`rubric.md` 评分对照表。`examples/` 有最小调用示例（**示例输出仅为说明接口，不是正式案例结果**）。

## 维护
- 版本见 `SKILL.md` 头部 `metadata.version`；改动记录见 `CHANGELOG.md`。
- 问题反馈与改进：在作品仓库提 issue，附上 `result.json.self_check` 和 `checks/` 里的报告。
