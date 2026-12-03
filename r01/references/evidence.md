# 实际运行记录（r01）

只记录本仓库里可复现的结果：本地案例 `evals/r01/case1`（5 页仿真论文：双栏、跨页段落、跨页续表、两条公式、无文字层附页），本地仿真目录 `sim/runs/r01-case1-skill-*`，以及 `tests/` 里的测试。本地仿真的执行者不是官方 DeepSeek Harness，结果只说明流程可执行，不代表正式得分。

## 1. 旧版本地仿真暴露的问题（macOS 本机，本地命令行代理执行者，沙箱 Python 无 PyMuPDF，走 pdftotext 后端）

| 运行 | 版本 | 用时 | status | result.json | 现象 |
|---|---|---|---|---|---|
| `sim/runs/r01-case1-skill-v02b` | 0.2.0 | 407 秒 | partial | 109,305 字节，25 个根字段 | `blocks` 一项 47,851 字节；第 5 页无文字层、无 OCR → 整篇 partial |
| `sim/runs/r01-case1-skill-v03` | 0.3.0 | 393 秒 | partial | 114,654 字节，24 个根字段 | `blocks` 47,417 字节；`page_inventory`、`equations`、`structure` 由模型手工整理；同样因第 5 页记 partial |

## 2. 失败模式与 0.4 的修复对照

| 失败模式（出处） | 0.4 的做法 | 复现 |
|---|---|---|
| 一页扫描附图让整篇 partial（上表两次运行） | status 与 parse_status 分开；不可读页进 `unreadable_regions` | `tests/test_r01_prepare.py` 的 `test_finish_status_size_and_split` |
| result.json 110 KB 级、每块重复源文件绝对路径和浮点坐标（上表） | 精简区块键、bbox 取整、页眉页脚移到 `page_inventory`、审计字段进 `audit.json`、紧凑排版 | 同上，断言 < 35 KB |
| 逐页清单、公式、逻辑表靠模型手工整理（v03） | `r01_prepare.py` 自动组装并按契约字段名写入 | `test_contract_fields_written_by_prepare`、`test_logical_table`、`test_equations`、`test_page_inventory_and_unreadable` |
| 答案数字、表格单元格、引文定位无人回查 | `r01_finish.py` 的 7 项检查 | `QAChecks.test_flawed_answers_are_caught`：改错的数字、改写的引文、引错续表分段（应为 `S1-p2-b19`）都被指出 |

## 3. 0.4 脚本级干跑（2026-12-03，macOS，Python 3.13 + PyMuPDF 1.27.2，不含模型步骤）

本地案例 `evals/r01/case1/input`：`r01_prepare.py` 约 7 秒，`r01_finish.py` 约 1.5 秒；契约 8/8 字段填满，status=success，parse_status=partial（第 5 页），result.json 30.3 KB，7 项检查全部通过；逻辑表 Table 1 合并为 12 数据行、两层表头、表注 1 条，分段页 2、3；公式 (1)(2) 带上下标；印刷页码 41–44；第 5 页的候选引用为 Plate S1（S1-p4-b9）。pdftotext 后端下逻辑表、公式、续接结果相同。

## 4. 测试

`tests/test_r01_prepare.py` 25 个测试在 `/usr/bin/python3`（3.9，PyMuPDF 1.26.5）和 `python3.13` 下都通过；连同版面、段落、表格、图表文字、连字符等既有测试共 103 个，两个版本都通过。`examples/` 是用合成样例 PDF 实际跑通 prepare → 作答 → finish 的结果（status=success，7 项检查全过）。复现：

```bash
python3 -m unittest tests.test_r01_prepare -v
```
