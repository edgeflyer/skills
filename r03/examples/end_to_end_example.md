# 端到端中文实战示范：科研文献翻译（r03 v2.1.0）

本例展示从多格式抽取（跨页合并、表格与 `⟦M1⟧` 公式引文掩码）、先锁术语表、早落盘保护、还原拼装到最终 `result.json`（文件型与内联型）的完整闭环。

---

## 一、抽取产物（`$WORK/tables_and_terms.md` 与 `contract_summary.json`）

`/app/work/contract_summary.json` 解析出必填字段 `["case_id", "status", "translation_file", "uncertainty"]`，且 `status_enum_locked_success: true`。掩码分段如下：

- **P001 (p.1 | Abstract | paragraph)**：
  > Retrieval-Augmented Generation (RAG) mitigates factual hallucinations in large language models, yet dense retrievers do not always generalize to specialized clinical queries without domain adaptation [1, 2].
  - 掩码版：`...without domain adaptation ⟦M1⟧.`
- **P002 (p.1-2 | Methods | paragraph) `[cross_page_merged, has_hedging]`**：
  > As shown in Figure 1, our hybrid router combines BM25 lexical matching with a frozen `RoBERTa-base` encoder ($\tau = 0.07$), which appears to reduce latency by 31.4% (95% CI [28.1%, 34.7%], $p < 0.001$) on BioASQ-10b.
  - 掩码版：`...encoder (⟦M2⟧), which appears to reduce latency by 31.4% (95% CI [28.1%, 34.7%], ⟦M3⟧) on BioASQ-10b.`
- **P003 (p.2 | Methods | table)**：
  > | Model | BioASQ-10b F1 | Latency (ms) | Notes |
  > | --- | --- | --- | --- |
  > | BM25 | 0.612 | 14.2 | — |
  > | Hybrid Router (Ours) | 0.748 | 21.5 | +22.2% rel. |
- **P004 (p.3 | Appendix | caption)**：
  > Figure A1: Qualitative error breakdown on scanned clinical notes (see unreadable scan on p. 4).

---

## 二、锁定术语表（`/app/work/glossary.json`）

```json
[
  {"src": "Retrieval-Augmented Generation", "tgt": "检索增强生成", "note": "首现注英文全称与缩写 RAG"},
  {"src": "factual hallucination", "tgt": "事实性幻觉"},
  {"src": "dense retriever", "tgt": "稠密检索器"},
  {"src": "domain adaptation", "tgt": "领域自适应"},
  {"src": "hybrid router", "tgt": "混合路由器"},
  {"src": "RoBERTa-base", "tgt": "RoBERTa-base", "keep_original": true},
  {"src": "BM25", "tgt": "BM25", "keep_original": true}
]
```

---

## 三、阶段早落盘（`status` 枚举锁定防伪造保护）

因 `status_enum_locked_success == true`，完成 `P001`–`P002` 与术语锁定后，先将阶段草稿写入 `/app/work/draft_result.json`（不向 `/app/output/result.json` 写入伪造的 `"status": "success"`）：

```json
{"case_id": "r03_biomed_rag_01", "stage": "draft_b01", "completed_pids": ["P001", "P002"], "pending_pids": ["P003", "P004"]}
```

---

## 四、分批译文（`trans_B01.json`）与还原拼装

`trans_B01.json` 保留 `⟦M1⟧`–`⟦M3⟧` 令牌及同行列数表格：

```json
{
  "P001": "检索增强生成（Retrieval-Augmented Generation, RAG）能够缓解大语言模型中的事实性幻觉，但在缺乏领域自适应的情况下，稠密检索器在专业临床查询上并非总能有效泛化 ⟦M1⟧。",
  "P002": "如图 1 所示，本文提出的混合路由器将 BM25 词法匹配与冻结参数的 `RoBERTa-base` 编码器（⟦M2⟧）相结合；初步结果表明，该方法在 BioASQ-10b 上似乎可将延迟降低 31.4%（95% CI [28.1%, 34.7%]，⟦M3⟧）。",
  "P003": "| 模型 (Model) | BioASQ-10b F1 | 延迟 (ms) | 备注 |\n| --- | --- | --- | --- |\n| BM25 | 0.612 | 14.2 | — |\n| 混合路由器（本文方法） | 0.748 | 21.5 | 相对提升 +22.2% |",
  "P004": "图 A1：扫描版临床病历的定性错误分布（注：原文献第 4 页扫描件字符不可读，未作补译）。"
}
```

执行 `/skills/weekly-skill/scripts/trans_extract.py --assemble --work /app/work` 后，`⟦M1⟧`–`⟦M3⟧` 还原为 `[1, 2]`、`$\tau = 0.07$`、`$p < 0.001$`，生成 `bilingual_assembled.md` 与 `alignment.json`，核对 `checks/mask.json` 与 `checks/trans_check.json` 后写 `/app/output/`（可按 `task.md` 交付**双语对照**或去掉原文块的**纯译文**）。

---

## 五、最终 `/app/output/result.json` 两种契约形态

### 形态 A：文件交付型契约
```json
{
  "case_id": "r03_biomed_rag_01",
  "status": "success",
  "translation_file": "/app/output/bilingual_translation.md",
  "glossary": [
    {"src": "Retrieval-Augmented Generation", "tgt": "检索增强生成"},
    {"src": "dense retriever", "tgt": "稠密检索器"},
    {"src": "RoBERTa-base", "tgt": "RoBERTa-base", "keep_original": true}
  ],
  "review_items": [
    {"pid": "P002", "issue": "hedging_calibration", "note": "'appears to reduce' 译为'似乎可将延迟降低'以保留弱限定。"}
  ],
  "uncertainty": [
    {"source": "paper.pdf:p.4", "reason": "第 4 页扫描件有效字符不足 30，未臆测图 A1 数值。"}
  ]
}
```

### 形态 B：内联正文字段契约（全段 `P001`–`P004` 完整交付）
```json
{
  "case_id": "r03_biomed_rag_01",
  "status": "success",
  "aligned_paragraphs": [
    {"seg_id": "P001", "target": "检索增强生成（RAG）能缓解大模型事实性幻觉，但缺乏领域自适应时稠密检索器在专业临床查询上并非总能泛化 [1, 2]。"},
    {"seg_id": "P002", "target": "如图 1 所示，混合路由器结合 BM25 与冻结参数的 `RoBERTa-base` 编码器（$\\tau = 0.07$），在 BioASQ-10b 上似乎可降延迟 31.4%（95% CI [28.1%, 34.7%]，$p < 0.001$）。"},
    {"seg_id": "P003", "target": "| 模型 (Model) | BioASQ-10b F1 | 延迟 (ms) | 备注 |\n| --- | --- | --- | --- |\n| BM25 | 0.612 | 14.2 | — |\n| 混合路由器（本文） | 0.748 | 21.5 | 相对提升 +22.2% |"},
    {"seg_id": "P004", "target": "图 A1：扫描版临床病历定性错误分布（注：第 4 页扫描件不可读，未作补译）。"}
  ],
  "review_items": [],
  "uncertainty": {"paper.pdf:p.4": "第 4 页扫描件有效字符不足 30，未臆测图 A1 数值。"}
}
```
