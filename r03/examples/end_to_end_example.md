# End-to-End Walkthrough: Scientific Literature Translation (r03)

EN->ZH example from segmented source (`P001`–`P004`) to frozen glossary, bilingual output, `review_items`, and **file-based** vs. **inline** `result.json` contracts.

---

## 1. Extracted Segments (`$WORK/trans_workbench.md`)

- **P001 (p.1 | Abstract)**:
  > Retrieval-Augmented Generation (RAG) mitigates factual hallucinations in large language models, yet dense retrievers do not always generalize to specialized biomedical queries without domain adaptation [1, 2].
- **P002 (p.1-2 | Methods) `[cross_page_merged, has_hedging]`**:
  > As shown in Figure 1, our hybrid router combines BM25 lexical matching with a frozen `RoBERTa-base` encoder ($\tau = 0.07$), which appears to reduce latency by 31.4% (95% CI [28.1%, 34.7%], $p < 0.001$) on BioASQ-10b.
- **P003 (p.2 | Methods | Table)**:
  > | Model | BioASQ-10b F1 | Latency (ms) | Notes |
  > | --- | --- | --- | --- |
  > | BM25 | 0.612 | 14.2 | — |
  > | Hybrid Router (Ours) | 0.748 | 21.5 | +22.2% rel. |
- **P004 (p.3 | Appendix | Caption)**:
  > Figure A1: Qualitative error breakdown on scanned clinical notes (see unreadable scan on p. 4).

---

## 2. Frozen Glossary (Locked Pre-Translation)

| Source Term | Locked Target | Rule |
|---|---|---|
| `Retrieval-Augmented Generation (RAG)` | `检索增强生成（Retrieval-Augmented Generation, RAG）` | First mention full; thereafter `RAG` |
| `factual hallucination` | `事实性幻觉` | Uniform across all sections |
| `dense retriever` | `稠密检索器` | Distinguish from `BM25` |
| `domain adaptation` | `领域自适应` | Uniform across paper |
| `hybrid router` | `混合路由器` | Capitalized only in table header |
| `RoBERTa-base`, `BM25`, `BioASQ-10b` | *(keep original)* | Model / dataset identifiers |

---

## 3. Deliverable (`bilingual_translation.md`)

```markdown
### [P001] (paper.pdf p.1 | Abstract)
> **Source**: Retrieval-Augmented Generation (RAG) mitigates factual hallucinations in large language models, yet dense retrievers do not always generalize to specialized biomedical queries without domain adaptation [1, 2].

**译文**：检索增强生成（Retrieval-Augmented Generation, RAG）能够缓解大语言模型中的事实性幻觉，但在缺乏领域自适应的情况下，稠密检索器在专业生物医学查询上并非总能有效泛化 [1, 2]。

### [P002] (paper.pdf p.1-2 | Methods)
> **Source**: As shown in Figure 1, our hybrid router combines BM25 lexical matching with a frozen `RoBERTa-base` encoder ($\tau = 0.07$), which appears to reduce latency by 31.4% (95% CI [28.1%, 34.7%], $p < 0.001$) on BioASQ-10b.

**译文**：如图 1 所示，本文提出的混合路由器将 BM25 词法匹配与冻结参数的 `RoBERTa-base` 编码器（$\tau = 0.07$）相结合；初步结果表明，该方法在 BioASQ-10b 上似乎可将延迟降低 31.4%（95% CI [28.1%, 34.7%]，$p < 0.001$）。

### [P003] (paper.pdf p.2 | Methods | Table)
| 模型 (Model) | BioASQ-10b F1 | 延迟 (ms) | 备注 |
| --- | --- | --- | --- |
| BM25 | 0.612 | 14.2 | — |
| 混合路由器（本文方法） | 0.748 | 21.5 | 相对提升 +22.2% |

### [P004] (paper.pdf p.3 | Appendix)
**译文**：图 A1：扫描版临床病历的定性错误分布（注：原文献第 4 页扫描件字符不可读，未作补译）。
```

---

## 4. `result.json` Contract Variants

### Variant A: File-Based Deliverable (`/app/output/result.json`)
```json
{
  "case_id": "r03_biomed_rag_01",
  "status": "success",
  "translation_file": "/app/output/bilingual_translation.md",
  "glossary": [
    {"source": "Retrieval-Augmented Generation", "target": "检索增强生成"},
    {"source": "dense retriever", "target": "稠密检索器"},
    {"source": "RoBERTa-base", "target": "RoBERTa-base", "keep_original": true}
  ],
  "review_items": [
    {"pid": "P002", "issue": "hedging_calibration", "note": "Rendered 'appears to reduce' as '似乎可将延迟降低' to avoid overclaiming."}
  ],
  "uncertainty": [
    {"source": "paper.pdf:p.4", "reason": "Scanned page < 30 chars; Appendix A1 figure text omitted rather than guessed."}
  ]
}
```

### Variant B: Inline Deliverable (`/app/output/result.json`)
```json
{
  "case_id": "r03_biomed_rag_01",
  "status": "success",
  "aligned_paragraphs": [
    {"pid": "P001", "translation": "检索增强生成（Retrieval-Augmented Generation, RAG）能够缓解大语言模型中的事实性幻觉，但在缺乏领域自适应的情况下，稠密检索器在专业生物医学查询上并非总能有效泛化 [1, 2]。"},
    {"pid": "P002", "translation": "如图 1 所示，本文提出的混合路由器将 BM25 词法匹配与冻结参数的 `RoBERTa-base` 编码器（$\tau = 0.07$）相结合；初步结果表明，该方法在 BioASQ-10b 上似乎可将延迟降低 31.4%（95% CI [28.1%, 34.7%]，$p < 0.001$）。"}
  ],
  "review_items": [],
  "uncertainty": {}
}
```
