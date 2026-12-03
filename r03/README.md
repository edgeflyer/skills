# r03 — Scientific Literature Translation Skill

A self-contained, engineering-hardened skill for publication-grade academic literature translation (`EN <-> ZH`), engineered around strict terminology locking, paragraph-level completeness, logical/quantitative conservation, and verifiable auditability.

## Architecture (8-File Lean Core)

```text
r03/
├── SKILL.md                              # Core translation methodology & 2-step workflow
├── README.md                             # Overview, quickstart & design guarantees
├── GITHUB_URL.txt                        # Upstream skill repository pointer
├── examples/
│   └── end_to_end_example.md             # Multi-paragraph EN->ZH walkthrough & result.json forms
├── references/
│   ├── trans_rubric_and_patterns.md      # Discipline rules, keep-original matrix & syntax patterns
│   └── self_eval_benchmark.md            # Fair A/B benchmark & pos/warn/neg regression protocol
└── scripts/
    ├── trans_extract.py                  # Read-only parser, segmenter, anchor & term miner
    └── trans_verify.py                   # Read-only contract & translation conservation validator
```

## Four Core Quality Pillars

1. **术语稳 (Terminology Stability)**: Candidate terms and acronym definitions are mined upfront; a canonical glossary is frozen before batch translation and verified against every paragraph (with explicit support for polysemy/POS exceptions).
2. **段落全 (Paragraph Completeness)**: Source files (`PDF`, `MD`, `TXT`, `LaTeX .tex`, `DOCX`) are segmented into stable IDs (`P001..PNNN`) with cross-page continuation merging, two-column reading order recovery, and table/caption preservation.
3. **关系准 (Fidelity Conservation)**: Every paragraph carries extracted anchors for numbers, units, p-values, equations, citations (`[n]`, `\cite{}`, author-year), figure/table references, URLs/DOIs, negation cues, and hedging strength, validated post-translation with EN<->ZH localization awareness.
4. **可核验 (Verifiability & Honesty)**: Unreadable/scanned PDF pages, garbled encodings, suspected source typos, and ambiguous terms are surfaced explicitly in `review_items` and `uncertainty` rather than guessed silently.

## Quickstart (Read-Only Tooling)

```bash
# Step 1: Extract source segments, contract fields, anchors & candidate terms
PYTHONDONTWRITEBYTECODE=1 python3 scripts/trans_extract.py \
  --input /input --work /app/work --output /app/output

# Step 2: (Agent performs glossary lock + batch translation -> writes deliverables & /app/output/result.json)

# Step 3: Validate contract & translation conservation (strictly read-only on /app/output)
PYTHONDONTWRITEBYTECODE=1 python3 scripts/trans_verify.py \
  --input /input --work /app/work --output /app/output
```

## Read-Only & Clean-Directory Guarantees

- **`trans_extract.py`** writes only `$WORK/trans_index.json` and `$WORK/trans_workbench.md`; it never creates or touches `$OUTPUT/result.json`.
- **`trans_verify.py`** writes only `$WORK/verify_report.json`; it never mutates or deletes any field in `$OUTPUT/result.json` or any deliverable file.
- **Exit semantics**: Blocking contract/structural errors (`RESULT_MISSING`, `CASE_ID_MISMATCH`, missing required fields, empty deliverables, garbled text, unclosed code fences, mismatched `\begin/\end`) exit with code `1`; non-blocking quality/conservation warnings exit with code `0`.
- **Zero-dependency core**: Works out of the box with Python 3 standard library (`DOCX`, `LaTeX`, `MD`, `TXT`); `PDF` extraction cascades gracefully across `PyMuPDF (fitz)` -> `pdfplumber` -> `pdftotext`.
