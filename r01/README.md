# 文献文档解析 Skill（r01 v2.1.0）

科研文献 PDF 高保真解析与有据问答工具包。保留久经实战考验的四引擎核心解析模块，彻底剥离黑盒中间层，通过专职工作区索引、早落盘机制与严格只读双档体检，实现单/双/多栏版面恢复、跨页续表合并、公式上下标保真、扫描页标注及跨学科有据问答。

## 目录结构（严格 12 文件精简强核）

```text
r01/
├── SKILL.md                             # v2.1.0 核心方法论与四步执行闭环
├── README.md                            # 本说明文档
├── GITHUB_URL.txt                       # 公开仓库地址与入口声明
├── examples/
│   └── end_to_end_example.md            # 多栏+续表+扫描页+问答端到端完整范例
├── references/
│   ├── pdf_rubric_and_patterns.md       # 评分核对模板与跨学科异常模式库
│   └── self_eval_benchmark.md           # 本地同条件公平对照与正/警/负回归方案
└── scripts/
    ├── pdf_layout.py                    # 版面解析：分栏、阅读顺序、断词、续接、上下标
    ├── pdf_tables.py                    # 表格抽取：多层表头、跨页续表合并、CSV 导出
    ├── pdf_audit.py                     # 逐页覆盖率、重复块与顺序缺口审计
    ├── render_pages.py                  # 页面渲染（fitz -> pdftoppm -> pdftocairo -> gs 兜底）
    ├── parse_pdf_pro.py                 # 只读总控解析与 4 份专职工作区文件构建器
    └── verify_pdf_pro.py                # 严格只读契约与解析质量双档体检器
```

## 快速调用流程（建区 → 合法初稿 → 定稿 → 终检）

```bash
# 1. 只读解析并构建 /app/work 专职工作区（绝不写入 /app/output/result.json）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/parse_pdf_pro.py \
  --input /input --work /app/work --output /app/output

# 2-3. 扫 contract_summary.json 与 page_inventory.json；允许 partial 且必填满时尽早落盘合法初稿，
#      再精读 clean_document.md 与 tables_and_equations.md 完成定向修补、有据问答与最终定稿

# 4. 严格只读体检（硬伤 error 阻断 exit 1，嵌套质量与学术细项 warning 不阻断 exit 0）
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/verify_pdf_pro.py \
  --input /input --work /app/work --output /app/output
```

## 工作区产物说明（`$WORK`）

1. `contract_summary.json`：解包后的 `case_id`、必填/可选字段、`status_enum`、`task.md` 问题列表与推荐文件名（兼容 `properties`、`direct_fields`、`output_fields`、`fields`、`schema`、`json_schema`、`result_schema`、`allOf` 等多种契约包装）。
2. `page_inventory.json` & `structure.json`：含 `parse_status`（`value`）、`pages`（物理/印刷页码、栏数、文字层与覆盖率、页眉页脚）、`unreadable_regions`，以及 `structure.json` 中的 `sections`/`continuations`/`figures`/`equations`/`possible_refs`（多源时含 `sources`）。
3. `clean_document.md` & `blocks.jsonl`：剥离页眉页脚并修复阅读顺序的全文，每块带 `[S1 p.X, bY]` 原生锚点；上下标可选字段在 `text_markup`。
4. `tables_and_equations.md`（及 `tables_logical.json`、`tables/*.csv`、`previews/*.png`）：集中汇总逻辑表（`tables_logical.json` 的 `rows` 仅含数据行，`tables/*.csv` 保留原始表头）与公式（`expression` + 编号）。

## 依赖与适用边界

- 运行环境：Python 3.8+（主控与体检脚本仅用标准库）。
- 可选后端：优先 PyMuPDF（`fitz`），缺失时自动降级至 `pdftotext`、`pdfplumber`、`pdftoppm`/`pdftocairo`/`gs` 与 `pypdf`。
- 扫描页与加密 PDF：环境含 `tesseract` 时可对无文字层页面启用 `--ocr force`；无 OCR 时如实记入 `unreadable_regions` 与 `uncertainty`，绝不凭图猜数。加密 PDF 需先用 `qpdf --decrypt` 解密后解析。
