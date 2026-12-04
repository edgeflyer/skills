# Nanopublication 拆解范式、词表规范与防陷阱手册

本手册提供可复用的建模范式与四图规范，确保产出**拆得细、对得上、追得回、读得懂**。

---

## 一、原子拆解正反对照（“拆得细”）

每条断言仅表达**一个可独立判断真假的经验命题**，发现复合句时须拆解并**复制共同前提条件**：

| 句式特征 | 错误写法（复合杂糅） | 正确拆解（原子化 + 条件复制） |
|---|---|---|
| **`respectively` / 分别句** | `"A and B inhibited X by 42% and 18%, respectively, in HEK293 cells."` | ① `(A, inhibits, X, -42%, cond="HEK293 cells")`<br>② `(B, inhibits, X, -18%, cond="HEK293 cells")` |
| **一因多效（多指标）** | `"T reduced systolic BP by 8 mmHg and LDL by 12% at week 12."` | ① `(T, decreases, systolic BP, -8 mmHg, cond="week 12")`<br>② `(T, decreases, LDL, -12%, cond="week 12")` |
| **多基线对照** | `"Method M outperformed Baseline A (+3.1 F1) and B (+5.4 F1) on TestX."` | 拆为两条独立比较断言，分别绑定对应基线与 `TestX` |
| **机制 + 实证混写** | `"Drug D activates AMPK and thereby lowers glucose, suggesting benefit."` | ① `(D, activates, AMPK, observed)`；② `(D, decreases, glucose, observed)`；推论降为 `suggested` 或备注 |
| **阳性与零结果并列** | `"C improved survival in young mice (p=0.01) but had no effect in aged mice (p=0.64)."` | ① `polarity="positive", cond="young mice, p=0.01"`<br>② `polarity="negative"/null-result, cond="aged mice, p=0.64"`（重化） |

**共同条件复制清单**：物种/细胞系/数据集、样本量（`n`）、时间窗/剂量/预算、对照组/基线名称，绝不可仅写在第一条而遗漏后续子断言。

---

## 二、推荐受控关系词表与领域扩展规范

运行 `python3 /skills/weekly-skill/scripts/np_export.py --dump-vocab` 可输出完整 34 词受控词表 JSON：

| 语义类别 | 推荐关系谓词（`predicate`） | 典型适用场景 |
|---|---|---|
| **方向与量变** | `increases`, `decreases`, `improves`, `reduces`, `outperforms`, `correlates_with`, `positively_correlates_with`, `negatively_correlates_with` | 效应量变化、模型优劣比较、相关性 |
| **生物与因果作用** | `activates`, `inhibits`, `upregulates`, `downregulates`, `binds_to`, `induces`, `suppresses`, `treats`, `causes`, `prevents` | 分子调控、药理抑制/激活、干预结局 |
| **属性与评测归属** | `associated_with`, `risk_factor_for`, `biomarker_for`, `part_of`, `located_in`, `expressed_in`, `measured_in`, `evaluated_on` | 标志物关联、位置定位、数据集评测 |
| **零结果与等效** | `no_significant_effect_on`, `no_significant_difference_from`, `equivalent_to`, `inferior_to` | $p \ge \alpha$ 零结果、严格等效/非劣效检验 |

### 领域扩展原则（不粗暴丢弃有效科学断言）
1. **优先映射**：语义等价时优先选用上述受控词表以增强互通性。
2. **合法扩展**：学科特有关系允许使用规范 `snake_case`（`^[a-z][a-z0-9_]*$`，如 `phosphorylates_at`）或完整本体 URI（如 `http://purl.obolibrary.org/obo/RO_0002211`），导出器映射至 `npvocab:<pred>` 并标 `custom_predicate: true`。
3. **禁止**：禁止含空格/标点的整句作谓词，禁止自定义否定前缀词再配 `polarity="negative"`。

---

## 三、极性 × 确定性矩阵与防双重否定

| 维度 | 允许取值 | 精确语义与判定规则 |
|---|---|---|
| **`polarity`** | `"positive"` | 所陈述关系或显著效应在给定条件下成立 |
| | `"negative"` | 关系**不成立**、未观察到显著效应或统计拒绝（触发重化 `rdf:Statement`） |
| **`certainty`** | `"observed"` | 本文实验数据、统计检验或表格直接实证的结果 |
| | `"suggested"` | 作者基于趋势的谨慎推断（*may indicate*, *suggests*） |
| | `"hypothesized"` | 尚未经本文实验检验的假说或机制猜想 |

### 关键校验规则
1. **严禁双重否定**：`no_significant_effect_on`、`no_significant_difference_from`、`fails_to_improve` 等自带否定语义的谓词**绝不能**搭配 `polarity="negative"`。推荐统一写为：**正向谓词（如 `affects`）+ `polarity="negative"` + `is_null_result=true`**，或否定谓词 + `polarity="positive"` + `is_null_result=true`；理论反例等实质证伪须显式写 `polarity="negative"` + `is_null_result=false`。三者导出时均生成重化 `rdf:Statement`。
2. **未检出差异 ≠ 等效**：$p = 0.48$ 未拒绝零假设不等于 `equivalent_to`；仅当原文明确开展 Equivalence / Non-inferiority Test（如 TOST）时方可使用 `equivalent_to`。

---

## 四、四命名图标准模板与 Trusty URI

| 命名图 | 职责边界 | 标准三元组约束 |
|---|---|---|
| **`#Head`** | 结构索引 | `<np> a np:Nanopublication ; np:hasAssertion <#assertion> ; np:hasProvenance <#provenance> ; np:hasPublicationInfo <#pubinfo> .` |
| **`#assertion`** | 科学命题 | **正向**：`<S> <P> <O> .` + 条件/数值。<br>**负向/零结果（严禁裸三元组）**：`<#stmt> a rdf:Statement ; rdf:subject <S> ; rdf:predicate <P> ; rdf:object <O> ; npprop:polarity "negative" ; npprop:negated true ; npprop:isNullResult true .` |
| **`#provenance`** | 证据溯源 | `<#assertion> prov:wasDerivedFrom <docURI> ; npprop:evidenceQuote "..." ; npprop:evidenceType "direct"\|"table"\|"figure_table_only" ; npprop:page ... ; npprop:tableId ... ; npprop:tableRow ... ; npprop:tableColumn ... .`（`<docURI>` 取 DOI URI 或 `urn:local:doc:<sha256>`） |
| **`#pubinfo`** | 出版归属 | `<np> dct:created "..."^^xsd:dateTime ; dct:identifier "<np_id>" ; pav:createdBy <tool> ; npprop:attribution "original_finding"\|"cited_work" .` |

**Trusty URI 生成**：用固定占位符构造四图规范四元组 `(g, s, p, o)` → 去重并按字典序排序（UTF-8）→ SHA-256 → URL-safe Base64 去 `=` 得 43 位，加前缀 `RA` 形成 **45 字符后缀**（`^RA[A-Za-z0-9_-]{43}$`）→ 替换 IRI 后二次复算核对。

---

## 五、10 大高频陷阱自查表

1. **复合句未拆**：含 `respectively` / “分别” / 多比较未拆分，或拆分后未核对每条均可独立证伪。
2. **条件丢失**：拆出的后续子断言缺失物种、数据集、样本量或对照组前提，导致脱离适用边界。
3. **裸正向三元组泄漏**：负向或零结果在 `#assertion` 图出现裸 `<S> <P> <O>`，导致三元组库误判为真。
4. **双重否定**：`no_significant_*` 配 `polarity="negative"`，造成负负得正语义反转。
5. **他引冒充本文发现**：将引言或讨论中引用他人文献的结论标为 `original_finding`。
6. **图/表限定词失真**：仅图表可见却标 `direct`，未标 `figure_table_only` 或 `table` 并附表行列坐标。
7. **无据候选硬入主集**：无原文证据、模糊推测或原文未报告的候选未归入 `rejected_candidates`。
8. **编造 DOI 或年份**：原文缺失却凭记忆补全，未填 `null` 并使用 `urn:local:doc:<sha256>`。
9. **契约元信息误填**：将 `format`/`file`/`title`/`description`/`$schema` 当作 `result.json` 顶层字段。
10. **后处理篡改产物**：校验脚本擅自改写或删除 `result.json` 字段（本 Skill 严格只读体检）。

---

## 六、证据粒度与归属边界速查

| 情景 | `attribution` | `evidence_type` | 处理方式 |
|---|---|---|---|
| 正文直述均值与 $p$ 值 | `original_finding` | `direct` | 入主集，绑定最小逐字短引与页码/节号 |
| 核心数值位于结构化表格 | `original_finding` | `table` | 入主集，绑定 `table: {id, row, column, value}` |
| 仅图表可见趋势、无数值 | `original_finding` | `figure_table_only` | 标 `figure_table_only`；无值则入 `rejected_candidates` |
| 引言/讨论引述前人 `[12]` | `cited_work` | `direct` | 标 `cited_work`，与本文发现严格隔离 |
| 讨论段未验证机制推测 | `original_finding` | — | 归入 `rejected_candidates`（`speculation_without_empirical_data`） |
