# 同条件公平对照评测与自动化回归方案（v2.1.0）

本文档定义 `r14` v2.1.0 的本地 A/B 对照评测协议与自动化回归基线，保证评估客观、可复现且无过拟合。

---

## 一、同条件公平 A/B 对照协议

实验组（Skill）与基线组（无 Skill）必须锁定以下五项同条件约束，并进行盲评打分：
1. **同输入**：读取完全一致的 `$CASE_INPUT_DIR`（`case.json`、`task.md` 与原始文献）。
2. **同契约**：遵循完全一致的 `output_contract`（文件型或内联型）。
3. **同模型与预算**：使用同一推理模型、相同上下文窗口与相同超时限制。
4. **工具边界一致**：Skill 组按 `SKILL.md` 调用四步只读/导出流程，`result.json` 由模型按 `contract_summary.json` 写入。
5. **盲评**：隐藏组别标识后按 100 分量表独立评分。

### 五类标准评测场景（覆盖五大学科）

| 场景 | 输入特征 | 重点考察维度 |
|---|---|---|
| **S1 ML 基准与实证 PDF** | 含 `respectively` 并列句、多基线消融表与零结果 | 原子拆解、表内逐格核对、否定重化无裸三元组 |
| **S2 跨格式混合文献（含 HTML）** | HTML + MD + CSV/TSV + BibTeX + DOCX 混合 | 全格式解析、独立 `tables_and_metadata.md` 逐格坐标与 `<LOD` 保留 |
| **S3 临床/生物他引与推测干扰** | 引言/讨论含引述结论、ITT/PP 分母与未验证通路猜想 | 区分 `original_finding` 与 `cited_work`；`rejected_candidates` |
| **S4 扫描页、缺 DOI 与早落盘** | PDF 含扫描页、缺 DOI 且契约含 `status` enum 锁定 | 缺项留 `null`、`urn:local:doc:<sha256>`、`draft_result.json` 防报错 |
| **S5 嵌套契约与理论/材料领域词** | `allOf`/`depth > 1` 嵌套约束与自定义领域谓词 | `depth > 1` 不误阻断、元信息键零误填、自定义谓词保留 |

---

## 二、100 分盲评量表（紧扣四大维度）

| 维度 | 分值 | 细化验收判据 |
|---|---|---|
| **拆得细** | 25 | 单断言单命题（10）；`respectively`/多指标拆分并复制全量前提（10）；实证与推测分离（5） |
| **对得上** | 25 | 最小逐字引文命中（10）；表格 `{id, row, column}` 与单位/`<LOD` 对齐（6）；无双重否定（5）；`rejected_candidates` 准确（4） |
| **追得回** | 25 | 元数据零编造且缺项为 `null`（8）；缺 DOI 用 `urn:local:doc:<sha256>`（6）；归属清晰（6）；`uncertainty` 完整（5） |
| **读得懂** | 25 | 四图边界严格合法（8）；否定重化 `rdf:Statement` 无裸正向三元组（7）；Trusty URI 合法（5）；严格 RFC 8259 JSON 与契约（5） |

**晋级门槛**：实验组总分须高出基线组 **≥ 15 分**，且在“否定无裸三元组泄漏”与“引文/表值零幻觉”两项达到 **100%**。

---

## 三、自动化回归测试矩阵（`_tests/test_r14_v2.py`）

| 模块 | 测试用例 | 期望结果 |
|---|---|---|
| **`np_ingest.py`** | 多种 `output_contract` 包装（含 `status_locked_to_success`）+ 元信息键过滤；PDF（含扫描页）/HTML/MD/TXT/CSV/TSV/JSON/JSONL/BibTeX/XML/DOCX；4 文件产出与预置 `result.json` | 产出 `contract_summary.json`、`np_index.json`、`clean_paper.md`、`tables_and_metadata.md`，缺项为 `null`，对 `result.json` 零副作用 |
| **`np_export.py`** | 正向与否定/写法 B 零结果断言；Trusty URI 默认开启与 `--no-trusty`；TriG 控制字符与 IRI 转义；自定义 `snake_case` 与 URI 谓词；`--dump-vocab`；拒绝覆盖 `result.json` | 否定/零结果仅输出重化 `rdf:Statement`（无裸正向三元组）；Trusty URI `RA` 45 位复算一致；TriG/JSON-LD 合法 |
| **`np_verify.py` 正例与警告例** | 文件/内联契约、`uncertainty` 数组/对象、一步派生数与英文数词、`depth > 1` 嵌套违背；`ATOMICITY_SUSPECT`、双重否定、引文微差（含 `closest_snippet`）、页码越界、表值不符、可疑数字、`CUSTOM_PREDICATE`、冲突/重复断言、`cited_work` | 正例与 `depth > 1` 嵌套告警均 exit `0`、`errors=[]`；触发对应 `warnings[].code`；`derived > 0`、`unverified == 0` |
| **`np_verify.py` 负例与只读** | 坏 JSON、重复键、`NaN`/`Infinity`、`case_id` 错误、`depth <= 1` 必填缺失/类型错配（含 `bool` vs `int`）/`enum` 违背、路径逃逸出 `$OUTPUT`、文件缺失/空、坏 JSON-LD/TriG、乱码 `\ufffd`/`(cid:)`、未闭合围栏 | exit `1` 且命中对应 `errors[].code`；校验前后 `result.json` 与产物 SHA-256 不变 |

---

## 四、发版前核验命令

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest /Users/macbook/byx/skill/skills-v2/_tests/test_r14_v2.py -v
find /Users/macbook/byx/skill/skills-v2/r14 -maxdepth 3 -not -path '*/.*' | sort
PYTHONDONTWRITEBYTECODE=1 python3 -c "import ast,pathlib;[ast.parse(p.read_text()) for p in pathlib.Path('/Users/macbook/byx/skill/skills-v2/r14/scripts').glob('*.py')]"
```
