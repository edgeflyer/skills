# Self-Evaluation Benchmark & Regression Protocol (r03)

Protocol for fair same-condition A/B evaluation against baseline translations and automated positive/warning/negative verification.

---

## 1. Fair Same-Condition A/B Evaluation Protocol

When benchmarking `r03` against a baseline (e.g., direct zero-shot prompting or a legacy translation pipeline):
1. **Identical inputs & budget**: Run both conditions on the same `/input` corpus (`PDF`, `LaTeX`, `DOCX`, `MD`), identical `case.json` `output_contract`, and identical model/time budget.
2. **Independent scoring**: Score outputs blindly on the 4-pillar rubric (0–100 total) plus `trans_verify.py` objective counts (`errors`, `warnings`, paragraph coverage, anchor retention, term consistency).
3. **Hard vs. soft separation**: Any contract breach or malformed output (`exit_code == 1`) is an automatic fail regardless of prose fluency.

### Quantitative 4-Pillar Scorecard (100 Points)

| Pillar | Weight | Objective Metrics | Pass Threshold |
|---|---:|---|---|
| **术语稳 (Terminology)** | 25 | Glossary execution rate (`applied / expected`), zero unlogged intra-paper split terms, keep-original compliance | >= 95% consistency |
| **段落全 (Completeness)** | 25 | In-scope paragraph coverage (`translated / total`), cross-page merge accuracy, table cell alignment | 100% coverage, 0 duplicates |
| **关系准 (Fidelity)** | 30 | Retention of numbers/units/p-values, formulas, citations, fig/tab refs, negation polarity, hedging strength | >= 98% anchor conservation |
| **可核验 & 地道度 (Audit & Polish)** | 20 | `pid`/page traceability, honest `uncertainty` on unreadable pages, absence of translationese | 0 fabricated claims; all gaps flagged |

---

## 2. Three-Tier Automated Regression Suite

The out-of-package suite (`_tests/test_r03_v2.py`) validates both `trans_extract.py` and `trans_verify.py` under `PYTHONDONTWRITEBYTECODE=1` with SHA-256 read-only verification on `result.json` and deliverables.

### Tier A: Positive Cases (Expected: `exit_code == 0`, `errors == 0`, `warnings == 0`)
1. **Multi-format extraction (`trans_extract.py`)**:
   - `MD` / `TXT` with fenced code & pipe tables;
   - `LaTeX (.tex)` with `\section`, `\begin{equation}`, `\cite{}`, and `%` comments;
   - Synthetic `DOCX` (`word/document.xml`) preserving paragraph and table order;
   - Synthetic multi-page `PDF` (`PyMuPDF`) testing **cross-page hyphenated paragraph merging** (`p.1 -> p.2`) and **scanned/blank page detection** (`p.3`);
   - Verify `$OUTPUT/result.json` is never created or modified.
2. **File-deliverable contract (`trans_verify.py`)**:
   - All required fields present, `case_id` matches, `uncertainty: []`, external bilingual `.md` covers `P001..PNNN`, localizes `Figure 1 -> 图 1` and `(Smith et al., 2023) -> （Smith 等，2023）`, uses full-width numbers `９５％` without triggering false warnings.
3. **Inline contract (`trans_verify.py`)**:
   - `aligned_paragraphs` inline in `result.json`, `uncertainty: {}` (dict compatibility), glossary enforced.

### Tier B: Quality & Conservation Warning Cases (Expected: `exit_code == 0`, `errors == 0`, specific `warnings`)
- `MISSING_PARAGRAPHS`: Omit `P002` from deliverable.
- `TERM_INCONSISTENCY`: Translate a glossary-locked term differently in one paragraph without logging `exceptions`.
- `NUMBER_MISSING` / `CITATION_MISSING`: Drop `31.4%` or `[2]` from translation.
- `UNTRANSLATED_BLOCK`: Copy a >= 80-char source paragraph verbatim without translating.
- `NEGATION_MAYBE_LOST`: Drop negation cue (`does not` -> positive claim).
- `UNREADABLE_PAGES_UNACKNOWLEDGED`: Input PDF contains a blank/scanned page while `result.json` leaves `uncertainty` and `review_items` empty.

### Tier C: Hard Blocking Error Cases (Expected: `exit_code == 1`, `errors >= 1`)
- `RESULT_MISSING` / `RESULT_INVALID_JSON` / `RESULT_ROOT_NOT_OBJECT`;
- `CASE_ID_MISMATCH` / `CONTRACT_REQUIRED_MISSING` / `CONTRACT_TYPE_MISMATCH` / `CONTRACT_ENUM_VIOLATION` / `CONTRACT_CONST_VIOLATION`;
- `DELIVERABLE_MISSING` / `DELIVERABLE_EMPTY`;
- `GARBLED_TEXT` (`\ufffd` / `(cid:12)`), `UNCLOSED_CODE_FENCE`, and `LATEX_ENV_MISMATCH` (unclosed `\begin{equation}` or mismatched `\end{align}`).
