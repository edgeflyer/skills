# 同条件自评基准与三层回归验收方案（r03 v2.1.0）

本基准用于验证 `r03 v2.1.0`（6 个确定性干活脚本 + 全中文专家方法论 + 只读总控门禁）在真实科研文献任务上的质量增益，以及本地正/警/负三层自动化回归验收。

---

## 一、公平同条件 A/B 对照协议

在对比基线模型（无 Skill 裸提示）与加载 `r03 v2.1.0` 时，必须保证：
1. **输入、契约与预算同条件**：同一套 `/input` 原文献（覆盖双栏 PDF、LaTeX、DOCX、HTML/JATS XML 与 Markdown）、同一份 `case.json` `output_contract`、同一模型与相同请求/时间上限。
2. **客观脚本指标 + 盲评四维打分**：先跑 `trans_verify.py` 获取客观计数（`errors`、`warnings`、段落覆盖率、占位符还原率、术语命中率、表格格数一致率），再按 100 分四维量表盲评。
3. **硬门禁一票否决**：凡出现 `trans_verify.py` 退出码 `1`（缺顶层字段、坏 JSON、越界路径、未还原 `⟦M1⟧` 占位符或 LaTeX 环境错配），无论译文多流畅一律判为不合格。

### 四维量化评分卡（满分 100 分）

| 评估维度 | 权重 | 核心观测指标 | 合格阈值 |
|---|---:|---|---|
| **术语稳（Terminology）** | 25 | 术语表执行率（`applied / occurrences`）、跨摘要/正文/图注零分裂、合法多义例外登记率 | >= 95% 一致率 |
| **段落全（Completeness）** | 25 | 待译段覆盖率（`translated / translatable`）、跨页合并准确率、表格行列与缺失值保持率 | 100% 覆盖、0 重复段 |
| **关系准（Fidelity）** | 30 | 数字/单位/CI/p 值保留率、公式/引文/图表号守恒、否定极性与 Hedging 强度一致率 | >= 98% 锚点守恒 |
| **可核验与地道度（Audit & Polish）** | 20 | `pid`/页码溯源完整度、扫描页诚实写入 `uncertainty`、无“机翻腔”生硬直译 | 0 编造数据，缺口全标出 |

---

## 二、三层自动化回归测试矩阵（`_tests/test_r03_v2.py`）

包外回归测试使用 `PYTHONDONTWRITEBYTECODE=1` 运行，并通过 SHA-256 校验验证全程零副作用：

### 第一层：全格式抽取与编排链路（`trans_extract.py` + 6 个复用引擎）
1. **多格式覆盖**：同时解析 `Markdown`（代码围栏 + 管道表）、`TXT`、`LaTeX`（`%` 注释过滤与 `\%` 保留）、`HTML/JATS XML`、`DOCX`（段落与表格顺序）以及合成多页 `PDF`（第 1–2 页跨页连字符断词合并 + 第 3 页空白/扫描页检测）。
2. **工作区文件完整性**：确认产出 `contract_summary.json`（含 `status_enum_locked_success`）、`trans_index.json`、`trans_workbench.md`、`tables_and_terms.md` 以及 `units.jsonl`、`segments.json`、`masked.json`、`terms.json`，且绝不创建或触碰 `/app/output/result.json`。
3. **掩码-拼装-质检闭环**：验证 `--assemble` 合并 `trans_B*.json` 后正确还原 `⟦M1⟧`，生成 `alignment.json`、`bilingual_assembled.md` 与 `checks/trans_check.json`。

### 第二层：正例与 `depth <= 1` 门禁边界（预期退出码 `0`）
1. **文件交付契约 + 内联交付契约**：验证 `uncertainty: []` 与 `uncertainty: {}` 双兼容；验证 `Figure 1 → 图 1`、`(Smith et al., 2023) → （Smith 等，2023）` 及全角数字 `９５％` 均零误报；SHA-256 验证 `result.json` 与交付文件在校验前后字节完全一致。
2. **嵌套深度门禁验证（`depth > 1` 仅作 warning）**：当 `result.json` 顶层（`depth <= 1`）合法，但嵌套子对象或数组元素（`depth > 1`）缺失字段、类型或枚举不符时，`trans_verify.py` 必须将问题归入 `warnings[]`（`CONTRACT_NESTED_*`）并返回 **退出码 0**，绝不升级为硬错误。

### 第三层：质量告警（退出码 `0`）与硬阻断错误（退出码 `1`）
- **质量与守恒告警（Exit 0）**：`MISSING_PARAGRAPHS`、`TERM_INCONSISTENCY`、`NUMBER_MISSING`、`CITATION_MISSING`、`TABLE_SHAPE_MISMATCH`、`TABLE_CELL_CHANGED`、`UNTRANSLATED_BLOCK`、`NEGATION_MAYBE_LOST`、`UNREADABLE_PAGES_UNACKNOWLEDGED`。
- **硬阻断错误（Exit 1）**：`RESULT_MISSING`、`RESULT_INVALID_JSON`、`RESULT_DUPLICATE_KEY`、`RESULT_NON_FINITE_NUMBER`、`RESULT_ROOT_NOT_OBJECT`、`CASE_ID_MISMATCH`、`CONTRACT_REQUIRED_MISSING`、`CONTRACT_TYPE_MISMATCH`、`CONTRACT_ENUM_VIOLATION`、`CONTRACT_CONST_VIOLATION`、`DELIVERABLE_PATH_ESCAPE`、`DELIVERABLE_MISSING`、`DELIVERABLE_EMPTY`、`GARBLED_TEXT`、`UNCLOSED_CODE_FENCE`、`LATEX_ENV_MISMATCH`、`RESIDUAL_PLACEHOLDER`（`⟦M1⟧` 及 `[[EQ_1]]`）。
