# r10 失败模式与修复对照（证据）

本文件记录 r10 历次运行中真实观察到的失败模式、对应的修复和验证数据。所有数字都来自本仓库里真实存在、亲自读过的文件（tests/test_r10_*.py、sim/runs/r10-*）；自己新跑的测量标注日期与本地环境。执行环境说明：sim/runs 里的是本地仿真（执行者与官方评测 Harness 不同，见各 run 的 summary.json；模型名以 summary.json 为准，本文件不重复），只说明流程可执行、不代表正式得分。

## 已观察到的失败模式

### F1. 出处只有内部编号，读者回不到原文

- 症状：交付的 notes.md 里证据显示为 `[S1-u12]` 这类 unit_id。unit_id 只有配合 `units.jsonl` 才能解读，而 units.jsonl 不在交付物里。
- 实测（本地仿真，2026-11-27，skill 0.1）：`sim/runs/r10-case1-skill-g2/app/output/notes.json` 有 108 条证据，带 locator 的 0 条；`sim/runs/r10-case1-skill-t1/app/output/notes.json` 有 130 条证据，带 locator 的 0 条。
- 同一运行还印证了代价：`sim/runs/r10-case1-skill-t1/app/work/` 里有执行者自己写的 4 个辅助脚本（`adjust_markdown.py`、`base.py`、`complete.py`、`sections.py`），说明缺少定位能力时执行者只能手工补段落号。
- 修复（0.2）：`locate_anchors.py` 给每条证据补 `locator`（`§2 ¶2 · R02 · 第23行`、`§2 · Table 1 行「Usual workflow」 · 第29行`、`§3.2 ¶1 · p.5`）和 `section`。
- 验证（本地仿真，2026-12-02，skill 0.2）：`sim/runs/r10-case1-skill-v02b/app/output/notes.json` 121 条证据全部带 locator，其中 8 条定位到表格行；`work/checks/verify_quotes.json` 242 条引文全部命中，`work/checks/audit_notes.json` ok、0 条 issue。

### F2. result.json 体积失控

- 症状：把整份 notes.json 内联进 result.json，超出交付与阅读预算（SKILL.md 门禁 < 40 KB）。
- 实测：`sim/runs/r10-case1-skill-g2` 的 result.json 88.1 KB、`-t1` 的 64.9 KB（0.1 流程）；`sim/runs/r10-case1-skill-v02b` 的 result.json 97.1 KB（0.2 流程，notes.md 49.1 KB）。三次运行 status 都是 success，说明旧流程没有体积控制。
- 修复（0.3）：`r10_finish.py` 把 notes.json 里与契约同名的键按级别精简后写进 result.json（每条证据只留 locator、unit_id、页码和逐级缩短的短引，长文字截断注明“见 notes.md”），默认契约字段预算 30 KB。
- 验证（本地干跑，2026-12-03，本机 macOS + Python 标准库，`/tmp/r10dry`，输入 evals/r10/case1/input）：result.json 31.7 KB < 40 KB，notes.md 20.7 KB，notes.json 保留完整内容；status=success。

### F3. 读者判断没有和作者自述分开交付

- 症状：局限写进了笔记，但读者自己的推断没有单列出来供人工确认。
- 实测：`sim/runs/r10-case1-skill-v02b/app/output/notes.json` 有 8 条局限（作者自述 5、读者判断 3），但该 run 的 result.json 里 uncertainty 只有 `conflicts`、`not_reported` 两个类别，3 条读者判断没有进任何“需确认”清单。
- 修复（0.3）：`r10_finish.py` 的 derived_uncertainty 把 notes.json 的 unreported_items、conflicts、卡片 reviewer_notes、读者判断局限自动汇总进 uncertainty 的 not_reported / conflicts / needs_confirmation。
- 验证（本地干跑，2026-12-03，同上）：result.json 的 uncertainty 含 not_reported 2 条、conflicts 2 条、needs_confirmation 3 条；测试 `tests/test_r10_flow.py::Flow.test_finish_draft_then_success_and_idempotent` 断言这三种类别都在。

### F4. 数字与锚点对不上（NUMBER_NOT_IN_ANCHOR）

- 症状：笔记文字里的数字在其证据里找不到同一个数。
- 实测（本地干跑第一稿，2026-12-03，同上）：按 expected.md 写的第一稿笔记被 audit_notes 报 18 条 NUMBER_NOT_IN_ANCHOR，全部定位到具体路径和数字，共三类：
  1. 原文拼写的数字被写成阿拉伯数字（原文 "six"/"one"/"five"，笔记写 6/1/5，如 paper_card.sample、§2 R01 要点）；
  2. ISO 日期（2023-05-28 拆出的 05/06、8 周）在原文里没有对应的数字（原文写 "28 May"、"eight calendar weeks"）；
  3. 裸节号引用（见 3.1/3.2/3.3）不在引用标记白名单里（白名单只认“第 3 节”“§3.2”“Table 1”等形式）。
- 修复：按 rules.md 第 2 条改写——数字写法与原文一致（拼写数用汉字或照搬）、日期按原文写法（3 April 至 28 May）、节引用写 §3.1，并给数据类字段补含对应数字的锚点。
- 验证（同一干跑第二稿，2026-12-03）：audit_notes error 0、warn 0，75 条证据 75 条定位、75 条引文命中。测试 `tests/test_r10_notes.py::R10Audit.test_numbers_unit_aliases_references_and_unreported` 固定了单位别名（44.5 h/小时）、位置编号（第 3 节、表 1、Table 2、[1]、§3.2、¶2、p.5、第23行）不误报的行为。

### F5. 章节覆盖与卡片字段漏检

- 症状（0.2 提交前复查发现）：题名被索引成唯一顶层标题时全部正文节漏检；“3 方法”只有子节时整章漏检；`*_anchors`（purpose_anchors 等）和完全无证据的条目不核对；表格旁正文句（"Table 2 shows …"）被当成题注。
- 修复（0.2）：audit_notes.py 检查任一级有正文的节、父节笔记可覆盖子节、核对所有 `*_anchors`、无证据条目报 warn UNANCHORED；locate_anchors.py 用题注规则排除正文句。
- 验证：`tests/test_r10_notes.py` 的 R10Audit（题名下的覆盖、父节覆盖子节、单位别名与引用标记、`*_anchors` 核对）与 R10Locate（表格行定位、表头、表注、正文句不当题注）共 9 个测试；本地 2026-12-03 运行 24 个测试全 PASS（1 个跳过，见下）。

## 环境限制（只在此记录，不改脚本）

- PDF 输入的本地验证受限：本机没有 PyMuPDF（fitz）/pypdf，`tests/test_r10_flow.py::Flow.test_prepare_pdf` 需要 fitz 生成输入，本地跳过（24 个测试中 skipped=1）；本机用 pdftotext 降级链验证过 PDF 路径（2026-12-03，手工生成的两页 PDF：6 个单元、页码定位 p.1/p.2、标题“1 Results”“2 Methods”被识别、节序照原文“结果在前”）。官方运行时提供 PDF 文本工具（fitz），标题/题注/页眉识别按 fitz 路径生效，需在官方环境验证。
- sim/runs 里的执行者不是官方 Harness，用时与请求数不能直接类比；v02b 用时 696 秒、t1 227 秒、g2 341 秒（来自各 run 的 summary.json）。
- 其余格式已验证：Markdown（evals/r10/case1/input/paper.md 干跑）、TXT 与 JSON（tests/test_r10_flow.py）、JATS/XML（2026-12-03 本地干跑，段落 ID 定位“Abstract ¶2 · 段落 a2”）。
- 多格式与节序还原的自动化回归：tests/test_r10_flow.py 覆盖 Markdown/TXT/JSON/PDF 输入与非 IMRaD 节序（“1. Results first”在“2. Methods after results”之前）。
