# r10 文献总结与结构化笔记（v2）

独立、精简、工程硬核的学术文献精读与多文献综合 Skill。严格遵循四大评价准则：**对得上**（忠实原文章节骨架）、**留得住**（发现绑定前提条件与局限）、**找得回**（细粒度定位锚点与逐字短引）、**用得上**（人机同源一致、三层声音分离、术语别名与后续问题清单）。

## 一、8 文件极简架构

| 文件 | 职责与定位 |
|---|---|
| `SKILL.md` | 核心方法论与执行手册：四模式自适应、体裁映射、三元组、锚点、三层声音与状态判定 |
| `README.md` | 架构概览、两步命令行调用、环境变量路径覆盖与本地验收指南 |
| `GITHUB_URL.txt` | 仓库源地址 |
| `examples/end_to_end_example.md` | 完整双篇端到端示范：输入契约 → 工作台 → 结构化笔记 → 同源 `result.json` → 校验通过 |
| `references/notes_rubric_and_patterns.md` | 单篇/多篇/核改结构模板、多格式锚点规范、三层声音对照表与 10 大高频陷阱 |
| `references/self_eval_benchmark.md` | 本地同条件公平 A/B 对照方案、5 类评测场景、100 分盲评量表与回归核验清单 |
| `scripts/extract_lit.py` | 只读文献提取与工作台构建器（仅写 `$WORK/lit_index.json` 与 `lit_workbench.md`） |
| `scripts/verify_notes.py` | 严格只读契约与学术质量校验器（仅写 `$WORK/verify_report.json`，退出码 0/1） |

## 二、两步标准执行流程

支持 `PYTHONDONTWRITEBYTECODE=1` 无字节码运行，默认路径支持环境变量与 CLI 参数双重覆盖：

- `--input` / `CASE_INPUT_DIR`（默认 `/input`）
- `--work` / `CASE_WORK_DIR`（默认 `/app/work`）
- `--output` / `CASE_OUTPUT_DIR`（默认 `/app/output`）

```bash
# 第一步：只读提取文献并构建工作台（绝不触碰 $OUTPUT/result.json）
PYTHONDONTWRITEBYTECODE=1 python3 scripts/extract_lit.py \
  --input /input --work /app/work --output /app/output

# 第二步：模型精读 $WORK/lit_workbench.md 与原文后，直接写出交付笔记与 $OUTPUT/result.json

# 第三步：严格只读验收（绝不修改 result.json 或笔记正文）
PYTHONDONTWRITEBYTECODE=1 python3 scripts/verify_notes.py \
  --input /input --work /app/work --output /app/output
```

若交付为外置笔记文件（如 `/app/output/notes.md`）且未在 `result.json` 路径字段中显式命名，可追加 `--notes /app/output/notes.md`。

## 三、核心工程特性

1. **只读零副作用**：两脚本绝不新建、改写、重排或删除 `$OUTPUT/result.json` 及已有笔记文件。
2. **全格式抽取**：PDF（`fitz` → `pdfplumber` → `pdftotext` 级联 + 页眉页脚剥离 + 扫描页告警）、MD/TXT/TeX、CSV/TSV、JSON/JSONL、BibTeX 与 DOCX（标准库 `zipfile` + `xml.etree.ElementTree`）。
3. **契约深度解析**：兼容 JSON Schema（`properties`/`required`/`allOf`/`enum`/`const`）与 `direct_fields`/`output_fields`/`fields`/`schema`，过滤 `format`、`file`、`title`、`description`、`examples` 等元信息键。
4. **分层门禁**：
   - **硬阻断 `errors[]`（退出码 1）**：`result.json` 缺失/坏 JSON、`case_id` 缺失或不一致、契约必填/类型/`enum` 违背、声明文件缺失或空文件、乱码、未闭合围栏、LaTeX 环境错配。
   - **非阻断 `warnings[]`（退出码 0）**：六要素覆盖、章节顺序对齐、前提条件绑定、三层声音分离、引文与页码回查、智能数字核查（放行一步派生与常规舍入）、多篇横向综合检查。

## 四、本地单元测试

在包外测试目录运行全量单元测试（无 `__pycache__` 污染）：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest ../_tests/test_r10_v2.py -v
```
