# 科研知识图谱本体建模、对齐边界与查询模式参考

> 本文档供 Agent 在处理复杂跨篇文献、争议结论或异构 `output_contract` 时按需查阅，所有示例均保持领域无关，不绑定特定评测用例。

---

## 一、实体抽取与粒度设计模式

### 1. 多学科节点类型与核心字段选择
| 学科 / 科研对象类别 | 推荐 `type` | 常见核心 `attributes`（必须可在 `quote` 中核对） |
|---|---|---|
| 物理/材料（催化剂 / 试剂 / 合金 / 仪器） | `Material` / `Sample` / `Device` | 粒径、晶型、掺杂比例、批号、供应商、纯度、温度/波段与单位 |
| ML/系统（算法 / 架构 / 实验方案 / 工作负载） | `Method` / `Model` / `Software` / `Protocol` | 超参数、输入特征、消融变体名、工作负载、`params`/`budget` |
| 生物/临床（队列 / 物种 / 分组 / 位点） | `Organism` / `Sample` / `Dataset` / `Site` | 公开版本号、切分名称、时间跨度、纳入排除、**分母与样本量 `n`** |
| 评估指标、数值结果与结论 | `Metric` / `Result` / `Claim` / `Finding` | 物理/统计单位、优化方向（越高/越低越好）、置信区间或 `p` 值 |
| 实验环境 / 约束边界 | `Condition` / `Variable` | 光波段、温度、pH、采样季节、硬件规格、缺失说明（未报告） |

### 2. 防止四类常见抽取偏差
1. **将综述转述当作者实测**：引言中出现 `"Smith et al. (2020) reported 85% accuracy..."` 必须标注 `evidence_strength: "reported_from_cited"`，绝不能连成当前论文的方法表现。
2. **丢失实验条件、分母与单位**：`"achieved 0.74"` 缺少单位、分母和切分信息毫无科研复用价值；先对照 `/app/work/tables_and_metrics.md` 核对每张表与表注，把 `"0.74"` 的单位（如 `°C`、`min-1`、`%`）、样本量 `n` 与实验切分挂在 `attributes` 或边的 `conditions` 上。
3. **同词异义 / 变体未拆分**：同一篇论文里 `Model-Base` 与 `Model-Base + Attention` 是两个消融实例，不能共用同一 `node_id`。
4. **跨篇抄引文**：`instance` 节点的 `evidence` 只能引用自己 `source_id` 所属论文的段落；跨篇共享出处只允许写在 `scope: "concept", source_id: null` 节点或跨篇边上。

---

## 二、跨篇实体对齐决策目录

1. **必须概念对齐（`decision: "merge"`, `into: <concept_id>`）**：
   - 两篇论文使用同一通用方法名或数学定义（全称与简称对应，如 `Harmonic Regression` ↔ `HR`、`Convolutional Neural Network` ↔ `CNN`）。
   - 两篇论文明确指向同一公开版本号的标准数据集/基准发布（需在正文中核对到明确版本号或 accession）。
   - 两篇论文使用同一标准评价指标（如 `F1-score`、`pooled RMSE`）。
2. **必须实例隔离（`decision: "not_merge"`, `into: null`）**：
   - 两篇论文使用同名材料或方法，但物理样品制备方法、商业等级、传感器型号或训练参数不同。
   - 两篇论文都用泛称（如 `"field observations"`、`"clinical cohort"`、`"local benchmark"`），实际采样地区、时间窗、实验动物/人群或评价统计量不同。
   - 同名指标在两篇中采用不同聚合口径（例如“按站点先求均值再汇总” vs “全部样本池化计算”）。
3. **跨篇冲突（`contradicts`）与不同场景适用性差异的界限**：
   - **建 `contradicts` 边的前提**：双方比较对象、数据集版本、切分掩码、评价指标四者完全可比，但报告级结论方向相反。
   - **不建同条件 `contradicts` 边的情形**：两篇分别在各自独立的本地采集集/临床队列/工作负载下得出不同优胜方法——这反映的是场景适用性差异，应各自分别保留本地比较边，并对“跨场景总体排名”诚实标记为“无法判断”（乱连跨场景 `contradicts` 或在 `conditions` 写 `"A vs B"` 会触发 `/skills/weekly-skill/scripts/kg_check.py` 的 `INCOMPARABLE_CONTRADICTS` 告警）。

---

## 三、规范谓词与条件限定设计

- **谓词简短原则**：`relation` 始终用 1–3 个单词的 `snake_case`（如 `outperforms`、`evaluated_on`、`measured_by`、`contradicts`、`supports`、`causes`、`part_of`），把时间、温度、切分、统计量等修饰语放进 `conditions` 对象，而不是写成 `"outperforms_on_dataset_x_under_uv"`。
- **对比边必带 `conditions`**：凡 `outperforms`、`underperforms`、`compares_with`、`contradicts`，必须附带至少一项 `conditions`（如 `{"dataset": "...", "metric": "..."}`），否则 `kg_check.py` 会发出 `COMPARISON_NO_CONDITIONS` 提醒。

---

## 四、6 类图谱查询高分设计模式

| 查询类型 | 适用科研问题 | 关键参数与技巧 |
|---|---|---|
| `shared_concepts` | 盘点多篇论文共同涉及的数据发布、方法与指标 | `{"sources": ["S1", "S2"]}`，一键提取所有共享概念及各自实例映射 |
| `compare` | **按概念或节点集合分源对比属性与实验条件** | `{"concept": {"label_contains": "TiO2"}, "group_by_source": true}`，直接返回各来源实例、属性及全部关联边 |
| `match` | 检索特定条件下的优劣/应用/测量关系 | 支持 `edge_where`（如 `{"conditions.metric": "RMSE"}`）与 `group_by` 分组统计 |
| `conflicts` | 专门提取跨篇矛盾或本地否定发现 | `{"relations": ["contradicts", "supports"], "cross_source_only": true, "include_negative": true}` |
| `path` | 验证通过共享概念桥接跨篇实体的多跳推理链 | `{"from": {...}, "to": {...}, "max_hops": 4, "relations": ["is_instance_of", "applied_to"]}` |
| `neighbors` | 查看核心方法或数据集周围的局部证据子图 | `{"node": {"node_id": "N1"}, "depth": 2}` |

> **边界空结果准则**：若任务询问“能否在共同发布之外做出跨篇排名”，应构造一个精准受限的查询验证图谱中确实不存在合法路径或边，保留 `n_results: 0` 与 `empty_reason`，并在 `answer` 中阐明证据边界。

---

## 五、交付前快速防踩坑自检

1. 检查 `case_id` 是否与 `/input/case.json` 一致，JSON 严格合法（无重复键、无 `NaN`/`Infinity`）；
2. 逐项核对 `output_contract`（可查 `/app/work/contract_summary.json`）：`depth <= 1` 必填字段无 `null` 且符合类型与 `enum`（`status` 锁定时先备份至 `/app/work/draft_result.json`），`allows_extra: false` 时不出现未声明顶层键，`uncertainty` 与契约要求（`object` 或 `array`）类型一致；
3. 检查 `artifacts` 登记的每个文件与路径引用是否均位于 `/app/output` 内（不逃逸）、真实存在且非 0 字节；
4. 运行 `/skills/weekly-skill/scripts/kg_check.py` 确认 `EXIT: 0`，并将重要科研告警（核心引文未命中、悬空边、不可比冲突、重放不一致）清零。
