# 端到端完整示例：双篇光催化文献图谱构建、早落盘与增量更新（v2.1）

> **声明**：以下输入数据、中间产物与输出 JSON 均为构造的通用科研示例，仅用于演示本 Skill 四个工具的完整协同方式与交付格式，不代表任何正式评测案例结果。

---

## 一、示例场景与 `output_contract`

输入目录 `/input` 包含：
- `corpus-manifest.json`（2 篇光催化降解论文：`primary` 哈希匹配、`secondary` 模拟哈希不符）
- `primary-material.json`、`secondary-material.json`、`secondary-publisher.xml`（用于逐段交叉核对）、`material.json`（汇总索引，根级 DOI 属 `primary`）
- `case.json`（`case_id: "demo-photocat-01"`，要求必填字段 `case_id`, `nodes`, `edges`, `alignment_decisions`, `queries`, `source_audit`, `status`, `uncertainty`）与 `task.md`

---

## 二、第 1 步：`kg_ingest.py` 只读盘点、表格指标抽提与阅读

```bash
S=/skills/weekly-skill/scripts; W=/app/work
python3 $S/kg_ingest.py --input /input --work $W
```

简报输出节选：
```text
== 1/3 契约与任务（只读盘点，不触碰 /app/output/result.json）==
case_id: demo-photocat-01
output_contract（来自 output_contract，allows_extra=True，status_enum=None）字段 8 个：
  - case_id (string，必填) ...
  - nodes (array，必填) ...
  - edges (array，必填) ...
...
== 3/3 语料索引、来源审计与阅读命令 ==
工作区写入：/app/work/{contract_summary.json, units.jsonl, sources.json, source_audit.json, corpus_map.json, clean_corpus.md, tables_and_metrics.md, ingest_meta.json}
来源 primary：primary-material.json 的 SHA-256 与 manifest 一致；文件内 DOI 与 manifest 一致
来源 secondary：secondary-material.json 的 SHA-256 与 manifest 登记值不符；出版方 XML 2/2 个同 ID 段落与正文文本一致；正文已用出版方 XML 逐段交叉核对，证据可按 paragraph_id 复核
- primary  doi=10.1000/photocat.2024.01  3 段 / 298 字（order 0–2）
  整篇直读：S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_ingest.py --show --work $W --source primary --from-order 0 --to-order 2 --max-chars 16000
- secondary  doi=10.1000/photocat.2025.09  2 段 / 165 字（order 3–4）
  整篇直读：S=/skills/weekly-skill/scripts; W=/app/work; python3 $S/kg_ingest.py --show --work $W --source secondary --from-order 3 --to-order 4 --max-chars 16000
```

先检查 `/app/work/contract_summary.json`（确认 `status_enum` 是否锁定）和 `/app/work/tables_and_metrics.md`（核对全部表格行与带单位指标），此时 `/app/output/` 保持完全洁净，脚本未创建或写入任何 `result.json`。

---

## 三、第 2 步：构建图谱与跨篇对齐（`$W` 下文件）

### 1. `$W/nodes.jsonl`（概念对齐 + 实例隔离 + 5 键证据）
```json
{"node_id":"C_TIO2","label":"TiO2 photocatalyst","type":"Material","scope":"concept","source_id":null,"aliases":["titanium dioxide"],"instance_of":null,"attributes":{},"evidence":[{"source_id":"primary","unit_id":"primary:p-0001","page":null,"paragraph_id":"p-0001","quote":"titanium dioxide"},{"source_id":"secondary","unit_id":"secondary:sec2-p1","page":null,"paragraph_id":"sec2-p1","quote":"TiO2"}]}
{"node_id":"N_P1_CAT","label":"anatase TiO2 nanoparticles (25 nm)","type":"Material","scope":"instance","source_id":"primary","aliases":[],"instance_of":"C_TIO2","attributes":{"crystal_phase":"anatase","particle_size":"25 nm"},"evidence":[{"source_id":"primary","unit_id":"primary:p-0002","page":null,"paragraph_id":"p-0002","quote":"anatase TiO2 nanoparticles (25 nm)"}]}
{"node_id":"N_P1_TASK","label":"methylene blue degradation","type":"Task","scope":"instance","source_id":"primary","aliases":[],"instance_of":null,"attributes":{"light":"UV irradiation","rate_constant":"0.12 min-1"},"evidence":[{"source_id":"primary","unit_id":"primary:p-0002","page":null,"paragraph_id":"p-0002","quote":"methylene blue degradation under UV irradiation"}]}
{"node_id":"N_P2_CAT","label":"commercial P25 TiO2","type":"Material","scope":"instance","source_id":"secondary","aliases":["P25"],"instance_of":"C_TIO2","attributes":{"grade":"commercial P25"},"evidence":[{"source_id":"secondary","unit_id":"secondary:sec2-p1","page":null,"paragraph_id":"sec2-p1","quote":"commercial P25 TiO2"}]}
{"node_id":"N_P2_TASK","label":"rhodamine B degradation","type":"Task","scope":"instance","source_id":"secondary","aliases":[],"instance_of":null,"attributes":{"light":"visible light","co_catalyst":"none"},"evidence":[{"source_id":"secondary","unit_id":"secondary:sec2-p1","page":null,"paragraph_id":"sec2-p1","quote":"degrade rhodamine B under visible light"}]}
```

### 2. `$W/edges.jsonl`（规范有向谓词 + 条件限定 + 极性）
```json
{"edge_id":"E1","head":"N_P1_CAT","relation":"applied_to","tail":"N_P1_TASK","conditions":{"light":"UV irradiation","rate_constant":"0.12 min-1"},"polarity":"positive","evidence_strength":"direct","source_id":"primary","evidence":[{"source_id":"primary","unit_id":"primary:p-0002","page":null,"paragraph_id":"p-0002","quote":"applied them to methylene blue degradation under UV irradiation"}]}
{"edge_id":"E2","head":"N_P2_CAT","relation":"applied_to","tail":"N_P2_TASK","conditions":{"light":"visible light"},"polarity":"negative","evidence_strength":"direct","source_id":"secondary","evidence":[{"source_id":"secondary","unit_id":"secondary:sec2-p2","page":null,"paragraph_id":"sec2-p2","quote":"The P25 catalyst showed no significant activity without a co-catalyst."}]}
```

### 3. `$W/alignment.json`
```json
[
  {
    "decision": "merge",
    "nodes": ["N_P1_CAT", "N_P2_CAT"],
    "into": "C_TIO2",
    "basis": "两篇均研究 TiO2 光催化剂通用概念，在概念层对齐至 C_TIO2",
    "note": "物理样品仍各自独立建实例"
  },
  {
    "decision": "not_merge",
    "nodes": ["N_P1_CAT", "N_P2_CAT"],
    "into": null,
    "basis": "前者为自制 25 nm 锐钛矿纳米颗粒（UV/亚甲基蓝），后者为商用 P25（可见光/罗丹明 B），样品、底物与光波段均不同",
    "note": "严禁跨篇合并实验实例"
  }
]
```

运行建图与导出预览：
```bash
S=/skills/weekly-skill/scripts; W=/app/work; O=/app/output
python3 $S/kg_build.py --nodes $W/nodes.jsonl --edges $W/edges.jsonl --units $W/units.jsonl --sources $W/sources.json --alignment $W/alignment.json --out $O/graph.json --export-dir $O
```
输出 `kg_build [OK] nodes=5 edges=2 evidence=8 quotes_matched=8 quotes_unmatched=0`，并生成 `graph.json`、`graph.graphml`、`nodes.csv`、`edges.csv`、`graph.dot`、`graph.svg`、`graph.png`、`graph.pdf`。

---

## 四、第 3 步：执行 6 类查询并检验离线重放

编写 `$O/queries.json`（示范 `shared_concepts`、`compare`、`conflicts` 与空结果边界）：
```json
[
  {
    "query_id": "Q1",
    "question": "两篇共同涉及哪些概念？各自对应哪一实例？",
    "answer": "共享概念 C_TIO2（TiO2 photocatalyst），在 primary 对应 N_P1_CAT，在 secondary 对应 N_P2_CAT。",
    "shared_concepts": {"sources": ["primary", "secondary"]}
  },
  {
    "query_id": "Q2",
    "question": "分来源对比所有 TiO2 实例的属性、测试底物与光波段条件",
    "answer": "primary 使用 25 nm 锐钛矿 TiO2（UV 光，0.12 min-1，E1）；secondary 使用商用 P25（可见光，无助催化剂时无显著活性，E2）。",
    "compare": {"concept": {"label_contains": "TiO2"}, "group_by_source": true}
  },
  {
    "query_id": "Q3",
    "question": "图谱中有哪些冲突或否定结论？",
    "answer": "不存在同条件跨篇矛盾；仅 secondary 存在本地否定结论 E2（无助催化剂时无显著可见光活性）。",
    "conflicts": {"relations": ["contradicts"], "include_negative": true}
  },
  {
    "query_id": "Q4",
    "question": "是否存在直接跨篇 outperforms 比较边？",
    "answer": "空结果：两篇实验底物、光波段与催化剂制备均不同，无法支持跨篇直接优劣排名。",
    "match": {"head": {"source_id": "primary"}, "relations": ["outperforms"], "tail": {"source_id": "secondary"}}
  }
]
```

执行并重放：
```bash
S=/skills/weekly-skill/scripts; O=/app/output
python3 $S/kg_query.py --graph $O/graph.json --queries $O/queries.json --out $O/queries_results.json --write-runner $O/run_queries.sh
cp $S/kg_query.py $O/kg_query.py && (cd $O && sh run_queries.sh)
# stdout: 重放一致：4 个查询的结果与 queries_results.json 相同
```

---

## 五、可选：增量更新示范（`--base-graph`）

若后续新增第 3 篇论文，只需将新增节点/边写入 `$W/nodes.jsonl` 与 `$W/edges.jsonl` 并指定底图：
```bash
python3 $S/kg_build.py --nodes $W/nodes.jsonl --edges $W/edges.jsonl --units $W/units.jsonl --sources $W/sources.json --alignment $W/alignment.json --base-graph $W/base_graph.json --out $O/graph.json --export-dir $O
```
`graph.json` 会自动保留既有 `node_id` 并附带 `incremental_changes.change_records`。

---

## 六、第 4 步：早落盘半成品、最终完整写入 `result.json` 与只读 `depth <= 1` 验收

若语料篇幅较长，先在完成核心子图后原子写出合法 `partial` 阶段版（若 `contract_summary.json` 中 `status_enum` 仅含 `["success"]`，则先备份至 `/app/work/draft_result.json`，绝不将 `"partial"` 写入受限字段）；全部补齐后按 `output_contract` 精准组装完整 `/app/output/result.json`（不截断任何节点、边或引文）：

```json
{
  "case_id": "demo-photocat-01",
  "nodes": ["...完整 5 个节点..."],
  "edges": ["...完整 4 条边（含 2 条派生 is_instance_of）..."],
  "alignment_decisions": ["...完整 2 条对齐记录..."],
  "queries": ["...完整 4 条查询结果、answer 与 evidence..."],
  "source_audit": {"manifest": "corpus-manifest.json", "sources": ["..."]},
  "sources": ["...2 篇来源元数据..."],
  "change_records": [{"type": "build", "summary": "初始构建 5 节点 / 4 边，离线重放 4/4 一致"}],
  "status": "success",
  "status_reason": "两篇来源核对与图谱构建完成，4 个查询全部执行并离线重放一致；secondary 哈希差异已记入 uncertainty",
  "uncertainty": {
    "conflicts": [
      {
        "note": "secondary-material.json SHA-256 与 manifest 不符，但与出版方 XML 2/2 段逐段一致，不影响建图复核",
        "where": "source_audit.sources[secondary]"
      }
    ]
  },
  "artifacts": [
    {"path": "graph.json", "desc": "完整知识图谱"},
    {"path": "queries_results.json", "desc": "离线查询完整结果"},
    {"path": "run_queries.sh", "desc": "离线重放脚本"},
    {"path": "graph.pdf", "desc": "图谱渲染预览 PDF"},
    {"path": "graph.png", "desc": "图谱渲染预览 PNG"}
  ]
}
```

最后运行只读体检：
```bash
python3 $S/kg_check.py --result $O/result.json --input /input --work $W --output $O
# ERRORS (hard blockers): 0
# WARNINGS (scientific advisory): 0
# EXIT: 0
```
