# 端到端完整示范（自包含合成样例，v2.1.0）

本示范展示从含并列指标、表格数值、零结果及他引干扰的文献片段出发，通过四步闭环完成**只读建台 → 早落盘与原子拆解 → 四图与 Trusty URI 导出 → 双形态 `result.json` 交付与 `depth <= 1` 门禁体检**。

---

## 1. 模拟输入与四文件工作区（`np_ingest.py` 产出）

输入含 `case.json`（`case_id="case-demo-file"`, `status.enum=["success","partial","failed"]`）与 `study_alpha.md`（缺 DOI，本地 URN `urn:local:doc:a1b2c3d4e5f6...`）。运行 `PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/np_ingest.py` 后，`/app/work` 生成 4 个文件：
- `contract_summary.json`、`np_index.json`；
- `clean_paper.md`：含原生锚点 `[study_alpha.md | L1-L8 | §3.1]`：
  > "Prior work reported that Compound Z suppresses IL-6 in murine models [12]. In our 8-week randomized trial (n = 60 randomized, ITT n = 60), Formulation F1 and Formulation F2 changed CRP from baseline by -34.0% (p = 0.004 vs placebo) and -12.0% (p = 0.21 vs placebo), respectively. Serum albumin showed no significant change under Formulation F1 (Table 1)."
- `tables_and_metadata.md`：汇总 `urn:local:doc:a1b2c3d4e5f6...` 及 Table 1 逐格坐标（F1 组内 `-34.0%`、相对安慰剂 `-2.0%` 净差 `-32.0` 个百分点）：

| Metric | Placebo (n=20) | Formulation F1 (n=20) | Formulation F2 (n=20) |
|---|---|---|---|
| CRP change (%) | -2.0 | -34.0 | -12.0 |
| Albumin (g/dL) | 4.1 | 4.2 | 4.1 |

---

## 2. 原子拆解与归属甄别（`/app/work/assertions.jsonl`）

1. **`np-001`（本文正向实证 + 表内逐格锚点）**：`(Formulation F1, decreases, CRP)`，`polarity="positive"`, `certainty="observed"`, `attribution="original_finding"`, `value="-32.0 pp vs placebo (-34.0%)"`, `conditions="8-week randomized trial, ITT n=60, vs placebo"`, `evidence_type="table"`, `table={"id": "Table 1", "row": "CRP change (%)", "column": "Formulation F1 (n=20)", "value": "-34.0"}`, `line=3`, `quote="Formulation F1 and Formulation F2 changed CRP from baseline by -34.0% (p = 0.004 vs placebo) and -12.0% (p = 0.21 vs placebo), respectively."`
2. **`np-002`（`respectively` 拆分出的零结果 + 否定重化）**：`(Formulation F2, decreases, CRP)`，`polarity="negative"`, `is_null_result=true`, `certainty="observed"`, `attribution="original_finding"`, `conditions="8-week randomized trial, ITT n=60, vs placebo, p=0.21"`, `line=3`，保留为负向重化节点且绝不输出裸正向三元组。
3. **`np-003`（表内零结果，写法 B 防双重否定）**：`(Formulation F1, no_significant_effect_on, Serum albumin)`，`polarity="positive"`, `is_null_result=true`, `table={"id": "Table 1", "row": "Albumin (g/dL)", "column": "Formulation F1 (n=20)", "value": "4.2"}`。
4. **`np-004`（他引背景句）**：`(Compound Z, inhibits, IL-6)`，`polarity="positive"`, `attribution="cited_work"`。
5. **`rejected_candidates`**：`{"candidate": "Formulation F1 reduces mortality", "reason": "not_reported_in_source"}`。

---

## 3. 四命名图 TriG 导出节选（`np-002` 重化 Statement + Trusty URI）

```turtle
@prefix np: <http://www.nanopub.org/nschema#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix dct: <http://purl.org/dc/terms/> .
@prefix npvocab: <https://w3id.org/np/vocab/> .
@prefix npprop: <https://w3id.org/np/prop/> .
@prefix ex: <https://w3id.org/np/trusty/> .

ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#Head {
    ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0 a np:Nanopublication ;
        np:hasAssertion ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#assertion ;
        np:hasProvenance ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#provenance ;
        np:hasPublicationInfo ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#pubinfo .
}

ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#assertion {
    ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#statement a rdf:Statement ;
        rdf:subject "Formulation F2" ;
        rdf:predicate npvocab:decreases ;
        rdf:object "CRP" ;
        npprop:polarity "negative" ;
        npprop:negated true ;
        npprop:isNullResult true ;
        npprop:conditions "8-week randomized trial, n=60 patients, vs placebo, p=0.21" .
}

ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#provenance {
    ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#assertion
        prov:wasDerivedFrom <urn:local:doc:a1b2c3d4e5f6...> ;
        npprop:evidenceQuote "Formulation F1 and Formulation F2 changed CRP from baseline by -34.0% (p = 0.004 vs placebo) and -12.0% (p = 0.21 vs placebo), respectively." ;
        npprop:evidenceType "table" ; npprop:line "3" ; npprop:section "3.1" ;
        npprop:tableId "Table 1" ; npprop:tableRow "CRP change (%)" ; npprop:tableColumn "Formulation F2 (n=20)" .
}

ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0#pubinfo {
    ex:RA9kLmP2xQ7vN8bC4dF1gH3jK5mN7pQ9rS2tU4vW6xY8zA0 dct:created "2026-12-04T00:00:00Z" ;
        dct:identifier "np-002" ; npprop:attribution "original_finding" .
}
```

---

## 4. 两种 `result.json` 交付契约示意（路径须在 `/app/output/` 内）

### 形态 A：文件型契约
```json
{
  "case_id": "case-demo-file",
  "status": "success",
  "nanopub_trig_path": "/app/output/nanopubs.trig",
  "nanopub_jsonld_path": "/app/output/nanopubs.jsonld",
  "publication_metadata": {"title": null, "authors": [], "year": null, "doi": null, "local_urn": "urn:local:doc:a1b2c3d4e5f6..."},
  "rejected_candidates": [{"candidate": "Formulation F1 reduces mortality", "reason": "not_reported_in_source"}],
  "uncertainty": ["未提供 DOI 与年份，已使用本地 URN。"]
}
```

### 形态 B：内联型契约
```json
{
  "case_id": "case-demo-inline",
  "status": "success",
  "nanopublications": [{
    "np_id": "np-001", "trusty_uri": "https://w3id.org/np/trusty/RA...",
    "subject": "Formulation F1", "predicate": "decreases", "object": "CRP",
    "polarity": "positive", "certainty": "observed", "attribution": "original_finding",
    "conditions": "8-week randomized trial, n=60 patients, vs placebo",
    "evidence": {
      "source": "study_alpha.md", "line": 3, "section": "3.1",
      "quote": "Formulation F1 and Formulation F2 changed CRP from baseline by -34.0% (p = 0.004 vs placebo) and -12.0% (p = 0.21 vs placebo), respectively.",
      "table": {"id": "Table 1", "row": "CRP change (%)", "column": "Formulation F1 (n=20)", "value": "-34.0"}
    }
  }],
  "uncertainty": {"missing_metadata": ["doi", "year"]}
}
```
