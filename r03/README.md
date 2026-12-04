# r03 — 科研文献翻译 Skill（v2.1.0 混合确定性强核版）

面向出版级科研文献翻译（`EN <-> ZH`）的 14 文件混合强核 Skill：**完整保留 6 个确定性干活引擎 + 彻底脱离 `common/` 黑盒 + 全中文学术翻译方法论 + 只读总控门禁**。

## 一、14 文件架构

```text
r03/
├── SKILL.md                              # 全中文核心手册（四步闭环 + 早落盘 + 五大翻译模块）
├── README.md                             # 架构总览与命令行快速上手
├── GITHUB_URL.txt                        # 公开仓库地址与 SKILL.md 指针
├── examples/
│   └── end_to_end_example.md             # 端到端中文示范（含表格/掩码/术语锁/双模 result.json）
├── references/
│   ├── trans_rubric_and_patterns.md      # 多学科术语/保留矩阵/表格公式规范/去机翻腔句式表
│   └── self_eval_benchmark.md            # 同条件 A/B 公平对照与正/警/负回归验收方案
└── scripts/
    ├── segment.py                        # [复用] 确定性分段、跨页断句合并与分批引擎
    ├── mask.py                           # [复用] 公式/引文/URL/DOI 占位掩码 (⟦M1⟧) 与还原引擎
    ├── glossary.py                       # [复用] 缩写挖掘、术语抽取与例外核查引擎
    ├── batch.py                          # [复用] 按批展开掩码正文与命中术语表
    ├── assemble.py                       # [复用] 段落级双语 Markdown 与 alignment.json 拼装器
    ├── trans_check.py                    # [复用] 数字/引文/公式/否定/限定/表格逐格质检器
    ├── trans_extract.py                  # [总控] 只读多格式解析 + 4 份工作区文件 + --assemble
    └── trans_verify.py                   # [门禁] 严格只读 JSON、depth <= 1 硬门禁与全局体检
```

## 二、四大评分支柱与只读门禁

1. **术语稳**：`trans_extract.py` 汇总候选术语与缩写至 `$WORK/tables_and_terms.md`，先冻结 `/app/work/glossary.json` 再分批翻译；支持 `exceptions` 区分一词多义。
2. **段落全**：原生支持 `PDF`（`fitz`→`pdfplumber`→`pdftotext` 含双栏与表格）、`MD`、`TXT`、`LaTeX`、`HTML/JATS XML` 与 `DOCX`，由 `segment.py` 生成 `P001..PNNN` 并合并跨页断句。
3. **关系准**：`mask.py` 用 `⟦M1⟧` 保护公式/引文/URL，还原后由 `trans_check.py` 与 `trans_verify.py` 核查数字单位、表格行列与缺失格、否定与 Hedging（兼容全角及 `Figure 1 ↔ 图 1`）。
4. **只读安全与 `depth <= 1` 门禁**：`trans_extract.py` 绝不碰 `/app/output/result.json`；`trans_verify.py` 仅写 `$WORK/verify_report.json`，执行严格 JSON（拒重复键与 `NaN`）、路径逃逸与残留占位符拦截（`RESIDUAL_PLACEHOLDER`）及 `depth <= 1` 顶层硬门禁（嵌套问题全归 `warnings[]`，退出码 0）。

## 三、四步命令行速览（Harbor 路径）

```bash
# 1. 只读抽取（生成 4 份工作区文件 + 4 份引擎数据）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/trans_extract.py --input /input --work /app/work --output /app/output
# 2. 先锁 glossary.json，再展开掩码批次（stdout 打印模板，由代理写 trans_B01.json）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/batch.py --segments /app/work/segments.json --masked /app/work/masked.json --glossary /app/work/glossary.json --batch B01
# 3. 还原占位符 + 拼装对照 + 质检（写 /app/work，须核对 checks/*.json）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/trans_extract.py --assemble --work /app/work
# 4. 交付后运行严格只读体检
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/trans_verify.py --input /input --work /app/work --output /app/output
```
