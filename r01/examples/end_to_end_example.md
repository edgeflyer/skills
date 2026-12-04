# 端到端完整实操范例（r01 v2.1.0）

本范例展示如何处理一份包含**双栏排版、跨页续段、两层表头跨页续表、带上下标公式与无文字层扫描附页**的 5 页科研论文 `marsh-stage.pdf`，先后经过专职工作区构建、早落盘保护、定向核查、最终定稿（覆盖**文件型**与**全内联型**两种契约）与 `verify_pdf_pro.py` 体检通过。

---

## 一、输入场景与契约结构

- `/input/marsh-stage.pdf`：5 页双栏水文测量论文（印刷页码 `41–44` 对应物理第 1–4 页；第 5 页为纯位图扫描图版 `Plate S1`，无文字层）。
- `/input/task.md`：要求交付全文 Markdown `article.md`（或全内联 `blocks`）并回答 3 个问题：
  - `Q1`：对比实验共包含多少组配对分钟数？
  - `Q2`：Table 1 中窗口 `W06` 校正后的平均绝对误差（MAE）及其单位是多少？
  - `Q3`：第 5 页图版中的传感器型号序列号是多少？

---

## 二、第 1 步：只读解析与工作区扫描

执行一条命令构建 `/app/work` 专职工作区（全程不触碰 `/app/output/result.json`）：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/parse_pdf_pro.py \
  --input /input --work /app/work --output /app/output
```

stdout 输出摘要：
```text
== contract_summary (output_contract, 6 fields) ==
  case_id            string   req=True
  article            string   req=True
  answers            array    req=True
  unreadable_regions array    req=True
  uncertainty        object   req=True
  status             string   req=True
== parse_status=partial | pdfs=1 | pages=5 | unreadable=1 | continuations=1 | tables=1 | equations=2 ==
  unreadable: S1 p.5 (no_text_layer_and_no_ocr) -> previews/page-005.png
```

随后依次读取工作区四文件完成全景核查：
1. `/app/work/contract_summary.json`：确认 `case_id="r01-demo-01"`、`status_enum=["success", "partial", "unknown", "refused"]`、推荐文件名 `article.md`。
2. `/app/work/page_inventory.json`：确认物理页 1–4 文字层完整（覆盖率 0.99–1.00），物理第 5 页 `extraction="no_text_layer_and_no_ocr"` 且 `structure.json` 的 `possible_refs` 提示正文 `S1-p4-b9` 提到过 `Plate S1`。
3. `/app/work/clean_document.md`：抽查第 1 页双栏阅读顺序（左栏 `S1-p1-b10` 先于右栏 `S1-p1-b13`）、第 1→2 页跨页续接段 `[S1 p.1, b15] [S1 p.2, b3]` 拼接平滑、连字符复合词 `tidal-stage` 与 `low-frequency` 保留正确。
4. `/app/work/tables_and_equations.md`：集中核对逻辑表 `T1+T2`（Table 1 跨第 2–3 页合并，12 条数据行；`tables_logical.json` 中 `rows` 仅含数据行，`tables/T1+T2.csv` 保留原始表头，`columns` 含 `"Mean absolute error (cm) / Corrected"`，表注 `Note.` 位于 `S1-p3-b5`）及公式 `(1)` `p_{a,t}`（`S1-p2-b10`）、`(2)` `n^{−1}`。

---

## 三、第 2 步：尽早落盘合法半成品（防超时保底）

因契约允许 `"status": "partial"`，在完成 `article.md` 初稿核对并拿到首批高把握回答后立即先落盘并原子写入合规阶段性 `result.json`（注意：**即使写 `partial`，必填 `answers` 也必须包含有效初答条目而非 `[]`**；若遇到 `status` 被 `enum: ["success"]` 锁定的契约，则草稿留在 `/app/work/draft_result.json`）：

```json
{
  "case_id": "r01-demo-01",
  "article": "article.md",
  "answers": [
    {
      "id": "Q1",
      "question": "对比实验共包含多少组配对分钟数？",
      "answer": "1,756 paired minutes（早落盘已确认，其余题项继续核查）",
      "evidence": [{"page": 3, "unit_id": "S1-p3-b8", "quote": "The comparison included 1,756 paired minutes."}]
    }
  ],
  "unreadable_regions": [
    {"page": 5, "reason": "no_text_layer_and_no_ocr", "preview": "previews/page-005.png"}
  ],
  "uncertainty": {"material_missing": ["第 5 页为无文字层扫描页，正文引用对应 Plate S1"]},
  "status": "partial"
}
```

---

## 四、第 3 步：完成有据问答与两种契约最终定稿

- `Q1`（原文直引）：`clean_document.md` `[S1 p.3, b8]` 含 `"The comparison included 1,756 paired minutes."`，逐字引用。
- `Q2`（表注与单位）：`tables_and_equations.md` 表 `T1+T2` 列头为 `Mean absolute error (cm) / Corrected`，第 6 行 `W06` 位于 `S1-p2-b19`，值为 `1.6`（表注无额外倍率缩放），故答 `"1.6 cm"` 并附四元组。
- `Q3`（扫描页未报告）：第 5 页无文字层且无 OCR，预览图 `previews/page-005.png` 无法辨认序列号，答 `"未报告"` 并在 `uncertainty.not_reported` 登记。

### 2. 变体 A：文件型契约最终 `/app/output/result.json`

```json
{
  "case_id": "r01-demo-01",
  "article": "article.md",
  "answers": [
    {"id": "Q1", "question": "对比实验共包含多少组配对分钟数？", "answer": "1,756 paired minutes",
     "evidence": [{"page": 3, "unit_id": "S1-p3-b8", "quote": "The comparison included 1,756 paired minutes."}]},
    {"id": "Q2", "question": "Window W06 校正后的 MAE 及单位？", "answer": "1.6 cm（表列头 Mean absolute error (cm) / Corrected）",
     "table": "Table 1", "row": "W06", "column": "Corrected", "value": "1.6",
     "evidence": [{"page": 2, "unit_id": "S1-p2-b19", "quote": "W06 | Spring | 149 | 2.8 | 1.6 | a"}]},
    {"id": "Q3", "question": "第 5 页传感器序列号？", "answer": "未报告（物理第 5 页为无文字层扫描页且无 OCR）", "evidence": []}
  ],
  "unreadable_regions": [
    {"page": 5, "bbox": [0, 0, 595, 842], "reason": "no_text_layer_and_no_ocr", "preview": "previews/page-005.png",
     "possible_refs": [{"label": "Plate S1", "mentioned_in": "S1-p4-b9"}]}
  ],
  "uncertainty": {
    "material_missing": ["第 5 页无文字层且无 OCR，对应正文 Plate S1 (S1-p4-b9)"],
    "not_reported": ["Q3 位于不可读第 5 页，未在文本层报告"]
  },
  "status": "success"
}
```

### 3. 变体 B：全内联型契约最终 `/app/output/result.json` 示例

契约要求内联 `blocks`、`tables`、`equations`、`page_inventory` 且 `uncertainty` 为数组时，直接从 `/app/work/` 内联写入 `/app/output/result.json`：

```json
{
  "case_id": "r01-inline-02",
  "blocks": [{"unit_id": "S1-p1-b2", "kind": "title", "page": 1, "bbox": [72, 60, 520, 84], "section": "...", "text": "..."}],
  "tables": [{"table_id": "T1+T2", "label": "Table 1", "columns": ["Window", "Season", "n", "Mean absolute error (cm) / Raw", "Mean absolute error (cm) / Corrected", "Note"], "rows": [["W01", "Spring", "150", "2.4", "1.1", "—"], ["W07", "Autumn", "146", "2.9", "1.5", "b"]], "n_rows": 2, "n_cols": 6, "segments": [{"segment": 1, "page": 2, "table_unit_id": "S1-p2-b19", "data_rows": [1, 1]}, {"segment": 2, "page": 3, "table_unit_id": "S1-p3-b4", "data_rows": [2, 2]}]}],
  "equations": [{"number": "(1)", "expression": "η_{t} = (p_{t} − p_{a,t}) / (ρg) − α", "unit_id": "S1-p2-b10", "page": 2}],
  "page_inventory": [{"page": 1, "printed_page": "41", "columns": 2, "text_layer": true, "coverage": 0.99, "extraction": "ok"}],
  "unreadable_regions": [{"page": 5, "reason": "no_text_layer_and_no_ocr"}],
  "uncertainty": [{"type": "material_missing", "page": 5, "note": "第 5 页无文字层扫描页"}],
  "status": "success"
}
```

---

## 五、第 4 步：只读体检清零 error

```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/verify_pdf_pro.py \
  --input /input --work /app/work --output /app/output
```

预期输出：
```text
verify_pdf_pro: ok=True errors=0 warnings=0 report=/app/work/verify_report.json
```

`errors=0` 且 `warnings=0`（退出码 `0`），即完成高保真、可溯源的端到端交付。
