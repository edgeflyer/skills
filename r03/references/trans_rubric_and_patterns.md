# 科研文献翻译细则、句式重构表与校验映射手册（r03 v2.1.0）

本手册汇总跨学科术语消歧、命名保留矩阵、公式与表格单元格细则、八类去机翻腔句式重构模式及校验码处置表。

---

## 一、多学科高频术语与多义词陷阱表

在 `/app/work/glossary.json` 锁定本学科名词义项；若同篇出现动词或跨学科义项，务必在 `exceptions` 登记 `seg_id` 与原因：

| 原词 | AI / 计算机义 | 生物医学义 | 物理 / 工程义 | 常见多义陷阱（须记 `exceptions`） |
|---|---|---|---|---|
| `robustness` | 鲁棒性 / 稳健性（全篇择一） | 稳健性 / 抗干扰性 | 稳定性 / 鲁棒性 | 切勿混用“鲁棒性”与“健壮性” |
| `resolution` | 分辨率 | 分辨率 /（炎症）消退 | 分辨率 / 解析度 | 讨论中作“解决 / 决议” |
| `sensitivity` | 敏感度 / 灵敏度 | 灵敏度（真阳性率） | 灵敏度 | 社科文本常译“敏感性” |
| `control` | 控制 / 对照 | 对照组 | 控制律 | `control for` → “控制混杂因素” |
| `express` | 表达 / 显式 | （基因）表达 | 表达 | 副词 `expressly` → “明确地” |
| `reach` | 达到（动词） | — | 河段（水文名词） | 同篇兼有“河段”与动词“达到” |
| `agent` | 智能体 | 制剂 / 病原体 | 作用剂 / 介质 | `funding agency` 是“资助机构” |
| `yield` | 产生 / 得到 | 产率 / 产出 | 屈服（`yield stress`） | 不可混淆“屈服强度”与“产率” |
| `bias` | 偏置（数学）/ 偏见 | 偏倚（流行病学） | 偏置电压 | 双义并存时按节在 `note` 注明 |

---

## 二、实体与符号原样保留矩阵（`keep_original`）

| 实体类别 | 策略 | 示例 | 格式要求 |
|---|---|---|---|
| 模型与架构 | 原样保留 | `Transformer`、`ResNet-50`、`RoBERTa-large`、`XGBoost` | 大小写、连字符、版本号零改动 |
| 数据集与基准 | 原样保留 | `ImageNet-1K`、`MIMIC-IV`、`GLUE`、`MMLU`、`WMT-22` | 不译专有基准名称 |
| 指标与统计量 | 原样保留 | `BLEU-4`、`ROUGE-L`、`AUROC`、`F1`、`RMSE`、`p95` | 单位 `ms`、`GFLOPs` 原样保留 |
| 公式与算子 | 占位/原样 | `$\mathcal{L}_{\text{KL}}$`、`$\alpha = 0.05$`、`softmax` | 字符级零改动 |
| 代码与参数 | 原样保留 | `` `learning_rate=3e-4` ``、`--fp16`、`forward()` | 保留反引号与符号 |
| SI 物理单位 | 保留国际符号 | `12.5 mg/kg`、`37 °C`、`4.2 GPa`、`m⁻²`、`hour⁻¹` | 禁止擅自换算或拆散幂次 |
| 核心概念首现 | 译名+英文 | `因果推断（Causal Inference, CI）` | 首现后全文统一简称 |

---

## 三、公式与表格单元格翻译规范

1. **公式保护**：行内与独立公式在 `mask.py` 中替换为 `⟦M1⟧`，翻译时仅调整其在汉语句式中的语序（如“由式 ⟦M1⟧ 可得……”），不得拆改令牌；`translate: false` 的独立公式段由 `assemble.py` 自动保留原文。
2. **表格红线（对应 `trans_check.check_table`）**：
   - 译文表格行列数与分隔行 `| --- |` 须与原文 100% 一致（否则报 `TABLE_SHAPE_MISMATCH`）。
   - 缺失值标记 `—`、`–`、`N/A`、`NA`、`ND`、`n.d.`、`NR`、`nil` 绝不可补成数字（否则报 `TABLE_CELL_CHANGED`）。
   - 纯数字与符号格（`0.748`、`+22.2%`、`±0.03`）原样保留；表头与文字单元格须译出，不可整表照抄（否则报 `TABLE_NOT_TRANSLATED`）。

---

## 四、八类“去机翻腔”中英文句式重构模式

1. **嵌套定语拆分（EN→ZH）**：把逗号后的长 `which/that` 从句拆为“该设计…… / 其中……”顺承分句，避免“……的……的……的结果”。
   - EN: `We adopt a sparse kernel, which cuts memory from O(N^2) to O(N log N) without hurting perplexity.`
   - ZH: `我们采用稀疏核，该设计在不损害困惑度的前提下，将显存复杂度从 O(N^2) 降至 O(N log N)。`
2. **抽象名词化动（EN→ZH）**：`It was observed that an enhancement occurred...` → `实验观察到，性能显著提升……`。
3. **`While` / `Whereas` 辨析（EN→ZH）**：区分时间同步（“当……时”）、对比（“而……则……”）与让步（“尽管……但……”）。
4. **被动去“被”字（EN→ZH）**：`Samples were centrifuged at 3000 rpm...` → `样本在 3000 rpm 下离心处理后……`。
5. **部分与双重否定（EN→ZH）**：`not A because B` 核查作用域（“并非因为 B 才 A”）；`cannot be ruled out` → “尚不能排除”。
6. **前提与上限前置（EN→ZH）**：`provided that X holds` → “前提是 X 成立……”；`up to 15%` → “最高可达 15%”。
7. **意合流水句显性连接（ZH→EN）**：将汉语逗号粘连改写为 `Because…`、`Whereas…`、`Subsequently,…` 或分词从句。
8. **学术动宾精准化（ZH→EN）**：把“取得了较好效果”升级为 `achieved consistent gains over the baseline`。

---

## 五、校验码与处置速查（`trans_verify.py`）

| 级别 | 校验码 | 原因与修复策略 |
|---|---|---|
| **硬错误 (Exit 1)** | `RESULT_INVALID_JSON` / `RESULT_DUPLICATE_KEY` / `RESULT_NON_FINITE_NUMBER` | JSON 语法错、重复键或 `NaN`/`Infinity`；用标准 JSON 重序列化 |
| **硬错误 (Exit 1)** | `CONTRACT_REQUIRED_MISSING` / `CONTRACT_TYPE_MISMATCH` / `CONTRACT_ENUM_VIOLATION` / `CASE_ID_MISMATCH` | 顶层（`depth <= 1`）必填字段、类型、枚举或 `case_id` 违约；对照 `contract_summary.json` |
| **硬错误 (Exit 1)** | `DELIVERABLE_PATH_ESCAPE` / `DELIVERABLE_MISSING` / `DELIVERABLE_EMPTY` | 声明文件越界出 `/app/output`、不存在或为空；修正路径并写实内容 |
| **硬错误 (Exit 1)** | `GARBLED_TEXT` / `UNCLOSED_CODE_FENCE` / `LATEX_ENV_MISMATCH` / `RESIDUAL_PLACEHOLDER` | 乱码、未闭合围栏、`\begin/\end` 错配或残留 `⟦M1⟧`/`[[EQ_1]]`；先还原再修复 |
| **告警 (Exit 0)** | `CONTRACT_NESTED_*` (`depth > 1`) | 嵌套子项问题（不阻断退出码，按需规范） |
| **告警 (Exit 0)** | `MISSING_PARAGRAPHS` / `DUPLICATE_PARAGRAPH` / `UNTRANSLATED_BLOCK` | 漏段、重段或整段照抄未译 |
| **告警 (Exit 0)** | `TERM_INCONSISTENCY` / `TABLE_*` / `NUMBER_MISSING` / `CITATION_MISSING` | 术语分裂、表格变动、数字或引文遗漏 |
| **告警 (Exit 0)** | `NEGATION_MAYBE_LOST` / `HEDGING_MAYBE_SHIFTED` / `UNREADABLE_PAGES_UNACKNOWLEDGED` | 疑似丢否定/限定或未在 `uncertainty` 登记扫描页 |
