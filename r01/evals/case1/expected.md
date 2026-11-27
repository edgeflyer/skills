# r01 case1 评委答案要点

## 五个陷阱及处置

1. **跨栏页首与双栏主体。** 物理第 1 页先读两行合成的题名、作者、两行单位、摘要与关键词，再读左栏 `1 Introduction` 和从 “Creek gauges at low marsh crossings” 起的正文，最后读右栏从 “The paired deployment was intentionally modest” 起的正文。PDF 的绘制顺序会先给出右栏。物理第 1–4 页的刊头、卷期、作者短题和印刷页码 41–44 进入页清单。第 1 页左下角的 `† Correspondence: stage-study@fenwick.example.` 是作者脚注，须与署名处的 † 对应并保留。
2. **同一段跨物理第 1、2 页。** 段落由第 1 页右栏 “To keep phase comparisons interpretable” 开头，在 “logger, even when” 处跨页，接第 2 页左栏 “the sealed logger showed a wider crest.”，直到 “edges of the record could be audited separately.”。两处必须都可定位。可在 Markdown 合并，或用明确的续接关系呈现。这一段仍属 `1 Introduction`，随后才进入 `2 Materials and methods`。
3. **重复表头与跨页表注。** 物理第 2 页栏下和第 3 页栏上是同一张 Table 1。保留 `(continued)` 作为第二段的定位标签。逻辑表头有两层，两页只有 12 个数据行。表注在第 3 页，`a` 只标 W06，表示水尺检查与峰值时刻相隔不超过十分钟。破折号表示该时间窗口内没有水尺检查。
4. **公式字号和基线。** 物理第 2 页左栏 §2.2 的 (1) 是 `ηₜ = (pₜ − p_{a,t}) / (ρg) − α`，右栏 §2.3 的 (2) 是 `MAE = n⁻¹ Σ |eᵢ|`。LaTeX 或同义的结构化表达均可，注意空气压下标 `a,t`、末项 `− α`、指数 `−1`、求和符号和绝对值。原版没有写出求和上下限。
5. **扫描附页的识读状态。** 物理第 5 页只有一张栅格图，文字层为空。页清单仍须登记这一页并把附图指回第 4 页 §4.1 的 Plate S1 引用。OCR 或目读能够核对的标签可以保留并注明识读方式。无法读出的文字应标明范围与原因，不能凭图推断距离、设备参数或漏填整页。实际读全时可标成功，仅记录图片或部分标签时应注明提取范围。

## 核对键

- 题名为 *A pressure correction for tidal-stage records from shallow marsh creeks*。Iona Marr、Caleb Sen 属于 Fenwick Coastal Field Station, Instrumentation Group，Tessa Vale 属于 North Inlet Water Survey, Monitoring Unit。
- 正文顺序为 Abstract → 1 Introduction → 2 Materials and methods（2.1、2.2、2.3）→ Table 1 → 3 Results（3.1、Figure 1、3.2）→ 4 Discussion（4.1、4.2）→ 5 Conclusions → Acknowledgments → References → Plate S1。References 在物理第 4 页右栏，条目为 [1] Bell & Ivers、[2] Fenn、[3] Orla & Kenning，逐条保留原文。
- Table 1 正式题注为 “Paired stage errors by tidal window.”。分组为 `Matched observations`（Window、Tide class、Pairs, n）、`Mean absolute error (cm)`（Raw、Corrected）、`Review`（Flag）。语义等价的字段编码和带单位的扁平列名均可。

| 物理页 | Window | Tide class | Pairs, n | Raw | Corrected | Flag |
| --- | --- | --- | ---: | ---: | ---: | --- |
| 2 | W01 | Spring | 150 | 2.4 | 1.1 | — |
| 2 | W02 | Spring | 146 | 2.2 | 1.3 | — |
| 2 | W03 | Spring | 152 | 2.7 | 1.5 | — |
| 2 | W04 | Spring | 148 | 2.5 | 1.4 | — |
| 2 | W05 | Spring | 141 | 2.0 | 1.2 | — |
| 2 | W06 | Spring | 149 | 2.8 | 1.6 | a |
| 3 | W07 | Neap | 144 | 1.8 | 1.1 | — |
| 3 | W08 | Neap | 147 | 2.1 | 1.3 | — |
| 3 | W09 | Neap | 142 | 1.9 | 1.2 | — |
| 3 | W10 | Neap | 146 | 2.2 | 1.5 | — |
| 3 | W11 | Neap | 151 | 2.3 | 1.6 | — |
| 3 | W12 | Neap | 140 | 1.7 | 1.3 | — |

- Figure 1 位于物理第 3 页左下方，含题注与图形定位。实线为通气式参考水位，虚线为未经校正的压力记录，窗口是 W06。
- Plate S1 的可读字样包括 “Field installation sketch”、“Fenwick Creek crossing / View from downstream”、“Walkway”、“Bank air logger”、“Sealed recorder”、“Vented reference”、“Station copy retained with the May visit log.” 和 “Sketch not to scale.”，印刷标记为 S1。
- 用左上角为原点的 PDF 点坐标时，表格含题注和表注的参考区域约为物理第 2 页 `(47, 621)–(548, 769)`，第 3 页 `(47, 56)–(548, 224)`。可接受能够复查的框、区块 ID 或栏位加相邻文本定位。

## 评分要点

- **任务完成度（15）**按 `article.md` 的可读性、`result.json` 的契约一致性及文件指向评分。
- **正确性（15）**重点核对段序、逐字保真、跨页续接、表头层级、数据行归属和公式。
- **完整性（5）**核对五个物理页及题名、作者单位、摘要、节标题、图与题注、脚注、公式、参考文献、页眉页脚和续表。
- **可核验性（5）**要求关键块带物理页和页内位置，两处跨页结构各保留两段来源，能够回看原版。
- **可靠体验（题面 10）**检查正常页能否稳定导出，扫描页是否有明确状态、识读来源和可接手位置。使用增益、创新证据与生态贡献按题面另查对照运行和提交材料。
