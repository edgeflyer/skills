# 端到端完整示例：双篇文献横向综合与结构化笔记

本示例展示一次完整双篇综合任务从输入解析到只读验收的全过程：忠实还原各文献章节骨架、显式绑定前提条件、透明列出一步派生值、分离三层声音，并保持 Markdown 笔记与 `result.json` 同源一致。

---

## 一、输入与运行抽取

输入目录 `/input` 包含：
- `case.json`：`case_id = "demo-rag-02"`，契约要求交付 `notes_file = "notes.md"`、`status`、`comparison_summary`、`findings[]`（每项含 `finding` / `conditions` / `anchor` / `quote`）与 `uncertainty[]`。
- `task.md`：“比较 Chen et al. (2024) 与 Ortiz et al. (2025) 在多跳问答上的检索增强策略、前提条件与失效边界。”
- `chen2024.md`（Markdown 原文）与 `ortiz2025.pdf`（8 页 PDF，其中第 7 页为扫描图片页）。

执行第一步抽取脚本：
```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/extract_lit.py \
  --input /input --work /app/work --output /app/output
```

工作台 `$WORK/lit_workbench.md` 自动提示：
- `multi_paper_mode=True`（2 篇文献，需先建立横向对比矩阵）
- `gaps`：`[unreadable_page] ortiz2025.pdf:p7: empty_or_scanned_page`

---

## 二、结构化交付笔记（`/app/output/notes.md` 节选）

```markdown
# 多跳问答检索增强策略文献综合笔记

## 1. 跨文献统一对比矩阵（Multi-Paper Synthesis）

| 维度 | Chen et al. (2024) | Ortiz et al. (2025) | 差异与冲突分析 |
|---|---|---|---|
| 核心机制 | 迭代重检索（Iter-RAG） | 单次图扩展检索（Graph-Exp） | Iter-RAG 多轮查询开销更高，Graph-Exp 依赖离线实体图质量 |
| 主数据集与样本量 | HotpotQA dev (N=7,405) | MuSiQue val (N=2,417) 与 HotpotQA (N=7,405) | 同在 HotpotQA 上可直接比较；MuSiQue 为 Ortiz 独有 |
| 主指标（EM ↑） | 48.2%（前提：top-k=5, ≤3 轮） | 53.6%（前提：top-k=5, 2-hop 图） | HotpotQA 绝对差值 Δ = 53.6% - 48.2% = +5.4 pp（一步派生） |
| 退化 / 失败边界 | 第 3 轮后噪声累积致 EM 降 2.1 pp | 无实体链接覆盖域下降 8.4 pp | 各自失效前提互不相同 |
| 关键未报告项 | 随机种子未报告（not_reported） | 建图延迟与 p.7 消融表扫描不可读 | 已全部记入 uncertainty |

## 2. 分篇章节骨架精读

### 2.1 Chen et al. (2024) (`chen2024.md`)
- **§1 Introduction** (`chen2024.md:L1-18`)：针对单次检索漏检桥接实体的瓶颈，提出迭代改写查询。
- **§2 Iterative Query Rewriting** (`chen2024.md:L19-46`，承接 §1)：定义停止阈值 $\tau=0.65$ 与最大轮数 $T=3$。
- **§3 Experiments & Ablations** (`chen2024.md:L47-88`)：
  - **[原文实证 | this_study]**：HotpotQA dev ($N=7,405$)、`top-k=5`、最多 3 轮下 EM 达 `48.2%`（BM25 单轮 `41.0%`）；第 4 轮强行扩展降至 `46.1%`（`chen2024.md:L55-68`）。
    > "On HotpotQA dev (N=7,405) with top-k=5 and T=3, Iter-RAG reaches 48.2% EM."
  - **[作者推测]**：作者认为加重排器可消除第 4 轮噪声（`chen2024.md:L82-85`）。
  - **[读者评注]**：未报告随机种子方差与延迟，复现需补测成本。

### 2.2 Ortiz et al. (2025) (`ortiz2025.pdf`)
- **§1 Motivation** (`ortiz2025.pdf | §1 | p.1`) → **§2 Entity Graph Indexing** (`p.2-3`) → **§3 Multi-Hop Evaluation** (`p.4-6`) → **§4 Limitations** (`p.8`)。
- **[原文实证 | this_study]**：在 HotpotQA ($N=7,405$)、`top-k=5`、2-hop 邻域扩展下 EM 达 `53.6%`（`ortiz2025.pdf | §3.1 | p.5 | Table 2`）；在未建图冷启动子集上降幅达 `8.4 pp`（`p.6`）。
  > "Graph-Exp achieves 53.6% EM on HotpotQA under top-k=5 and 2-hop expansion."
- **[读者评注]**：`ortiz2025.pdf:p7` 为扫描图像页无法抽取消融细节，需人工核对原 PDF。

## 3. 术语别名表与后续问题清单

| 标准术语 | 原文写法 / 别名 | 首次锚点 |
|---|---|---|
| 精确匹配（EM） | Exact Match / EM | `chen2024.md:L52` |
| 迭代重检索 | Iter-RAG / Iterative Rewriting | `chen2024.md:L19` |
| 图扩展检索 | Graph-Exp / 2-hop Expansion | `ortiz2025.pdf:p2` |

- **可检索标签**：`#multi-hop-qa` `#rag` `#graph-retrieval` `#ablation-gap`
- **后续复核问题**：(1) 补齐 `ortiz2025.pdf:p7` 扫描页消融表；(2) 同等端到端延迟预算下 Iter-RAG vs Graph-Exp 谁更优？
```

---

## 三、同源 `result.json` 与只读验收

写入 `/app/output/result.json`（与 `notes.md` 口径 100% 一致）：
```json
{
  "case_id": "demo-rag-02",
  "status": "success",
  "notes_file": "notes.md",
  "comparison_summary": "在 HotpotQA (N=7,405, top-k=5) 共有条件下，Ortiz 2025 (53.6% EM) 较 Chen 2024 (48.2% EM) 高 +5.4 pp（一步派生差值），但 Ortiz 依赖离线实体图且冷启动域下降 8.4 pp。",
  "findings": [
    {
      "finding": "Iter-RAG 在 HotpotQA 达到 48.2% EM（BM25 单轮基线 41.0%）",
      "conditions": "HotpotQA dev (N=7,405), top-k=5, 最大轮数 T=3；T=4 时退化至 46.1%",
      "anchor": "chen2024.md:L55-68",
      "quote": "On HotpotQA dev (N=7,405) with top-k=5 and T=3, Iter-RAG reaches 48.2% EM."
    },
    {
      "finding": "Graph-Exp 在 HotpotQA 达到 53.6% EM",
      "conditions": "HotpotQA (N=7,405), top-k=5, 2-hop 离线实体图扩展；无图冷启动子集降 8.4 pp",
      "anchor": "ortiz2025.pdf | §3.1 | p.5 | Table 2",
      "quote": "Graph-Exp achieves 53.6% EM on HotpotQA under top-k=5 and 2-hop expansion."
    }
  ],
  "uncertainty": [
    "chen2024.md 未报告随机种子与多次运行方差（not_reported）。",
    "ortiz2025.pdf:p7 为扫描图像页（unreadable_page），消融细节缺失未作猜测。"
  ]
}
```

运行第二步只读验收：
```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/verify_notes.py \
  --input /input --work /app/work --output /app/output
```
输出 `{"ok": true, "exit_code": 0, "error_count": 0, "warning_count": 0, ...}`，`5.4`（`53.6 - 48.2`）自动识别为 `derived`，零修改正式交付物。
