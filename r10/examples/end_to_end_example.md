# 端到端完整示例：早落盘、多学科定量核查与双契约对照

本示例演示 `r10` v2.1.0 的完整闭环：执行 `extract_lit.py` 生成 4 份专职工作区文件 → 尽早落盘合法半成品 → 结合 `tables_and_figures.md` 完成定量精读与终稿 `success` → `verify_notes.py` 严格只读验收（退出码 0）。

---

## 一、第一步：只读抽取与工作区核查

输入目录 `/input` 包含：
- `case.json`：`case_id = "demo-multi-v21"`，契约要求交付 `notes_file = "notes.md"`、`status`、`comparison_summary`、`findings[]`（`finding` / `conditions` / `anchor` / `quote`）与 `uncertainty`。
- `task.md`：“比较 Ortiz et al. (2025, JATS XML) 与 Chen et al. (2024, PDF 含 p.6 扫描页) 的检索增益、表注条件与失效边界。”
- `ortiz2025.xml`（JATS XML，含 `#p12`、`#tab1`）与 `chen2024.pdf`（6 页 PDF，其中 p.6 为扫描页）。

运行抽取：
```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/extract_lit.py \
  --input /input --work /app/work --output /app/output
```
工作区生成 4 份专职文件（+ `lit_index.json`）：
1. `/app/work/contract_summary.json`：必填顶层字段 `["case_id", "status", "notes_file", "comparison_summary", "findings", "uncertainty"]`。
2. `/app/work/paper_outline.json`：`[S1]` `chen2024.pdf`（节 ID `S1:s001`–`S1:s004`，`unreadable_pages: [{"page": 6}]`）与 `[S2]` `ortiz2025.xml`（节 ID `S2:s001`–`S2:s003`）。
3. `/app/work/clean_paper.md`：按章节组织的正文，带格式原生锚点 `[S1 p.3, ¶2]`、`[S2 #p12]`。
4. `/app/work/tables_and_figures.md`：独立列出 `ortiz2025.xml` 的 `[S2 #tab1]` 表格及表注 `Footnote: *Measured under top-k=5, 2-hop graph; cold-start subset excluded from main row.`。

---

## 二、第二步：尽早落盘合法半成品（先写非空正文，再原子落盘 `result.json`）

先创建非空草稿 `/app/output/notes.md`（骨架+已读节），再当且仅当契约允许 `partial` 时写入 `/app/output/result.json`（若契约锁定 `enum: ["success"]` 则先暂存 `/app/work/draft_result.json`）：
```json
{
  "case_id": "demo-multi-v21",
  "status": "partial",
  "notes_file": "notes.md",
  "comparison_summary": "待精读 #tab1 表注与消融后补全。",
  "findings": [],
  "uncertainty": ["正在核查 chen2024.pdf p.6 扫描页与 #tab1 脚注。"]
}
```

---

## 三、第三步：精读终稿交付（`status: "success"`）

### 1. 外置笔记 `/app/output/notes.md`（节选）

```markdown
# 多跳问答检索增强策略综合笔记

## 1. 跨文献对比矩阵与五问卡片
| 维度 | Chen et al. (2024) `[S1]` | Ortiz et al. (2025) `[S2]` | 口径差异与可比边界 |
|---|---|---|---|
| Q1 研究问题 | 单轮检索漏检桥接实体 `[S1 p.1, ¶1]` | 无图谱扩展覆盖不足 `[S2 #p1]` | 均聚焦多跳 QA |
| Q2 基线身份 | 自复现 BM25（`reproduced`）`[S1 p.4, tbl1]` | 引用 Chen 2024 原报告数（`external_reported`）`[S2 #tab1]` | Ortiz 未同硬件重跑 Chen 基线 |
| Q3 核心改动 | 迭代重写（$T=3, \tau=0.65$）`[S1 p.3, ¶2]` | 2-hop 实体图扩展 `[S2 #p12]` | 额外建图延迟未报告（`NR`） |
| Q4 主结果与反例 | HotpotQA dev (N=7405, top-k=5) EM ↑ 48.2%；T=4 退化至 46.1% (-2.1 pp) `[S1 p.4, tbl1]` | HotpotQA (N=NR, top-k=5) EM ↑ 53.6%（相对 48.2% 的跨口径算术差 +5.4 pp）；冷启动子集降 8.4 pp `[S2 #tab1]` | 见 `[S2 #tab1]` 表注：主行已剔除冷启动样本，未同子集重跑不可直接当严格增益 |
| Q5 局限与未报告 | 随机种子 `NR`；`[S1 p.6]` 为扫描页不可读 | 评估分母与离线建图延迟 `NR` | 非必答核心缺口已写入 `uncertainty` |

## 2. 原章节脉络逐节精读
### `[S1:s001]` 1. Introduction → `[S1:s003]` 3. Experiments (`chen2024.pdf`)
- **承接**：承接 `[S1:s002]` §2 提出的停止阈值 $\tau=0.65$，`[S1:s003]` §3 验证多轮上限与噪声漂移。
- **[本文实证]**：HotpotQA dev ($N=7,405$, top-k=5, $T=3$) EM 达 48.2% vs 复现 BM25 41.0%（`[S1 p.4, tbl1]`）；第 4 轮强行扩展退化 -2.1 pp 至 46.1%。
  > "On HotpotQA dev (N=7,405) with top-k=5 and T=3, Iter-RAG reaches 48.2% EM."
- **[原文引述前序]**：引述前人单步稠密检索基线（`cited_work`，`[S1 p.2, ¶3]`）。
- **[作者推测]**：作者推测加入重排器可消除第 4 轮噪声（`[S1 p.5, ¶2]`）。
- **[读者推断/评注]**：未报告多随机种子方差；`[S1 p.6]` 为扫描图像页无法抽取。

### `[S2:s002]` 2. Graph Expansion → `[S2:s003]` 3. Evaluation (`ortiz2025.xml`)
- **[本文实证]**：在 HotpotQA (top-k=5, 2-hop，分母 `NR`) 上 EM 达 53.6%（`[S2 #tab1]`）；由 `tables_and_figures.md` 表注可见主行剔除冷启动子集，冷启动域退化 8.4 pp（`[S2 #p12]`）。
  > "Graph-Exp achieves 53.6% EM on HotpotQA under top-k=5 and 2-hop expansion."

## 3. 术语别名、标签与后续问题
- 术语：`精确匹配 (EM) | Exact Match | [S1 p.4, tbl1]`；`图扩展 | Graph-Exp / 2-hop | [S2 #p12]`
- 标签：`#multi-hop-qa` `#baseline-external` `#table-footnote-caveat`
- 后续问题：1) 同一非冷启动子集与延迟预算下重跑 Chen vs Ortiz；2) 人工核验 `[S1 p.6]` 扫描页消融表。
```

### 2. 同源终稿 `/app/output/result.json`
外置文件型终稿更新 `status: "success"` 并保持口径完全同源（若为内联型契约，则把上方笔记与五问卡片直接写入 `result.json` 对应字段）：
```json
{
  "case_id": "demo-multi-v21",
  "status": "success",
  "notes_file": "notes.md",
  "comparison_summary": "在 HotpotQA (top-k=5) 下，Ortiz 2025 EM 报 53.6%，与 Chen 2024 (N=7405, 48.2%) 的跨口径算术差为 +5.4 pp；据 #tab1 脚注，Ortiz 主行剔除了冷启动样本（冷启动域降 8.4 pp）且分母 NR、未重跑 Chen 基线。",
  "findings": [
    {
      "finding": "Iter-RAG 在 HotpotQA dev 达到 48.2% EM（自复现 BM25 41.0%）；T=4 退化至 46.1% (-2.1 pp)",
      "conditions": "HotpotQA dev (N=7405), top-k=5, T=3, 阈值 0.65",
      "anchor": "[S1 p.4, tbl1]",
      "quote": "On HotpotQA dev (N=7,405) with top-k=5 and T=3, Iter-RAG reaches 48.2% EM."
    },
    {
      "finding": "Graph-Exp 在 HotpotQA 达到 53.6% EM；冷启动子集降 8.4 pp",
      "conditions": "HotpotQA (分母 NR), top-k=5, 2-hop 离线图（主行据表注剔除冷启动样本）",
      "anchor": "[S2 #tab1]",
      "quote": "Graph-Exp achieves 53.6% EM on HotpotQA under top-k=5 and 2-hop expansion."
    }
  ],
  "uncertainty": [
    "chen2024.pdf p.6 为扫描图像页（[S1 p.6] unreadable_page），未猜测消融数值。",
    "两篇均未报告随机种子方差（not_reported），ortiz2025.xml 评估分母与离线建图延迟未报告。"
  ]
}
```

---

## 四、第四步：只读验收（读取 `/app/work/verify_report.json`）

```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/verify_notes.py \
  --input /input --work /app/work --output /app/output
```
验收退出码须为 `0`（`error_count == 0`），并通读完整 `/app/work/verify_report.json` 逐条核对 `warnings[]` 与 `numeric_audit`（派生差值 `5.4 = 53.6 - 48.2` 与 `2.1 = 48.2 - 46.1` 仅按实际文本输出判断，脚本全程只读不改交付物）。
