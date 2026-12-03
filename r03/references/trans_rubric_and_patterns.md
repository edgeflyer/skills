# Translation Rubric, Domain Patterns & Anti-Pitfall Handbook (r03)

Reference guide for domain-specific terminology choices, keep-original conventions, bilingual syntax restructuring, and automated verification alignment.

---

## 1. Cross-Discipline Terminology & Polysemy Rules

Lock the domain-appropriate sense before batch translation, and log genuine contextual shifts under `glossary.exceptions`:

| Term | AI / ML Sense | Bio / Med Sense | Physics / Eng Sense | General / Verb Trap (Log Exception) |
|---|---|---|---|---|
| `robustness` | 鲁棒性 / 稳健性 (pick 1!) | 稳健性 / 抗干扰能力 | 稳定性 / 鲁棒性 | Do not alternate between 鲁棒性 & 健壮性 |
| `resolution` | 分辨率 | 分辨率 / 消退 (inflammation) | 分辨率 | “解决方案 / 决议” in policy text |
| `sensitivity` | 敏感度 / 灵敏度 | 灵敏度 (TPR) | 灵敏度 | “敏感性” in social science |
| `control` | 控制 / 对照 | 对照组 (control group) | 控制律 | Verb `control for` -> “控制混杂因素” |
| `express` | 表达 / 显式 | 表达 (gene expression) | 表达 | `expressly` -> “明确地” |
| `reach` | 达到 (verb) | — | 河段 (hydrology noun) | Noun vs verb within same paper |
| `agent` | 智能体 (LLM agent) | 制剂 / 病原体 (causative agent) | 作用剂 | `funding agency` ≠ 智能体 |
| `yield` | 产生 / 得到 | 产率 / 产出 | 屈服 (yield stress) | Never confuse 屈服强度 vs 产率 |
| `bias` | 偏置 (math) / 偏见 (fairness) | 偏倚 (epidemiology) | 偏置电压 | Lock per section if dual-sense |

---

## 2. Keep-Original Decision Matrix

| Entity Type | Policy | Example | Formatting Rule |
|---|---|---|---|
| Neural / Statistical Models | Keep original | `BERT-large`, `XGBoost`, `ResNet-50` | Exact capitalization & hyphenation |
| Datasets & Corpora | Keep original | `ImageNet-1K`, `MIMIC-III`, `WMT-22` | Never translate dataset proper names |
| Benchmark Metrics | Keep original | `BLEU-4`, `AUROC`, `F1`, `RMSE`, `p95` | Keep units (`ms`, `GFLOPs`) unspaced/exact |
| Variables & Equations | Keep original | `$L_{\text{KL}}$`, `$\alpha = 0.05$` | Never translate subscripts unless prose |
| Code / CLI / Config Keys | Keep original | `` `learning_rate=3e-4` ``, `--fp16` | Wrap in backticks identically |
| Standard Physical Units | Keep SI symbol | `12.5 mg/kg`, `37 °C`, `4.2 GPa` | Avoid converting `kg` -> `千克` mid-formula |
| Classical Concepts (First Mention) | Translate + parenthetical | `因果推断（Causal Inference）` | Drop parenthetical after first mention |

---

## 3. Eight High-Frequency EN <-> ZH Academic Syntax Patterns

### Pattern 1: Nested Post-Modifying Relative Clauses (EN -> ZH)
- **Trap**: Putting 30-word `which/that` modifiers before the Chinese noun (“……的……的……的结果”).
- **Fix**: Split at the comma or pivot with “该/其中/这一”:
  - EN: `We adopt a sparse attention kernel, which reduces memory complexity from O(N^2) to O(N log N) without degrading perplexity.`
  - ZH: `我们采用稀疏注意力核（sparse attention kernel），该设计在不损害困惑度（perplexity）的前提下，将显存复杂度从 O(N^2) 降至 O(N log N)。`

### Pattern 2: Abstract Nominalization & Dummy Subjects (EN -> ZH)
- **Trap**: `It is observed that an improvement in calibration occurs...` -> “被观察到校准的改善发生……”
- **Fix**: Restore concrete subject and verb: `实验观察到，模型校准度显著提升……`

### Pattern 3: `While` / `Whereas` Concession vs. Contrast (EN -> ZH)
- Distinguish temporal (`当……时`), contrastive (`而……则……`), and concessive (`尽管……但……`) uses by checking the main-clause polarity. Never translate contrastive `whereas` as “当……的时候”.

### Pattern 4: Passive Voice with Implicit Agent (EN -> ZH)
- **Trap**: Overusing “被” (`Samples were centrifuged...` -> “样本被离心了”).
- **Fix**: Use topic-first structure: `样本经离心处理后……` or `采用……对样本进行离心`.

### Pattern 5: Partial & Double Negation (EN -> ZH)
- `not A because B` -> “并非因为 B 才 A”（verify negation scope!）
- `cannot be ruled out` -> “尚不能排除”
- `not uncommon` -> “并不少见”（do not simplify away nuance if strength matters）

### Pattern 6: Conditional & Boundary Clauses (EN -> ZH)
- Front-load preconditions: `provided that X holds` -> `前提是 X 成立`；`at the cost of Y` -> `以牺牲 Y 为代价`；`up to 15%` -> `最高可达 15%`（never “达到 15%”）.

### Pattern 7: Chinese Topic-Comment Chain (ZH -> EN)
- **Trap**: Run-on English comma splices mirroring Chinese parataxis.
- **Fix**: Identify the logical relation (causal, sequential, concessive) and connect with explicit subordinators (`Because…`, `Subsequently,…`, `Although…`) or participial clauses.

### Pattern 8: Chinese Verb-Object Strings & Redundant Modifiers (ZH -> EN)
- Compress “进行了深入的分析并取得了较好的效果” -> `conducted a systematic analysis and achieved consistent gains` (avoid empty `better results` without a comparison baseline!).

---

## 4. Mapping the Four Pillars to `trans_verify.py` Checks

| Pillar | What `trans_verify.py` Inspects | Warning / Error Code | Remedy |
|---|---|---|---|
| Contract & Integrity | JSON schema, `case_id`, required fields, non-empty files, UTF-8, code fences, `\begin/\end` | `CONTRACT_*`, `DELIVERABLE_*`, `GARBLED_TEXT`, `UNCLOSED_CODE_FENCE`, `LATEX_ENV_MISMATCH` *(Exit 1)* | Fix missing fields, broken paths, or unclosed environments immediately |
| 术语稳 | Glossary terms applied across aligned `Pxxx` units (respecting `exceptions`) | `TERM_INCONSISTENCY` *(Exit 0)* | Unify split renderings or document POS exception |
| 段落全 | `P001..PNNN` coverage, empty translations, duplicate IDs, verbatim untranslated prose | `MISSING_PARAGRAPHS`, `EMPTY_PARAGRAPH_TRANSLATION`, `DUPLICATE_PARAGRAPH`, `UNTRANSLATED_BLOCK` *(Exit 0)* | Translate omitted/verbatim paragraphs and restore missing markers |
| 关系准 | Numbers, units, p-values, math formulas, citations, fig/tab refs, URLs/DOIs, negation & hedging cues | `NUMBER_MISSING`, `FORMULA_MISSING`, `CITATION_MISSING`, `FIG_TABLE_REF_MISSING`, `URL_DOI_MISSING`, `NEGATION_MAYBE_LOST`, `HEDGING_MAYBE_SHIFTED` *(Exit 0)* | Re-check the flagged `pid`; restore dropped anchors or log verified false positives in `review_items` |
| 可核验 | Scanned/unreadable PDF pages acknowledged in `uncertainty` or `review_items` | `UNREADABLE_PAGES_UNACKNOWLEDGED` *(Exit 0)* | Explicitly cite unreadable page numbers in `uncertainty` |
