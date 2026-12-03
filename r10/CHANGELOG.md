# 更新记录

## 0.3（2026-12-03）

本版只改一类东西：**把流程从“十几条命令的清单”收敛成“两次调用 + 契约优先”**，并让每次运行自动满足体积与不确定项交付要求。

- **新增 `scripts/r10_prepare.py`**：一次调用完成 probe（盘点 + output_contract）→ source_index（PDF/MD/TXT/TeX/JATS/JSON 原文索引）→ section_tree（按论文自身标题的章节树，不套 IMRaD）→ 打印契约字段清单、task.md、章节树和论文全文（带 locator）→ 写好笔记骨架 `parts/00_skeleton.json`（卡片字段含 task.md 点名的维度、按大纲排好的空章节、契约要求的键）。
  - 为什么：以前执行者要自己按顺序跑 probe、source_index、section_tree 三条命令，还要自己组装骨架；契约字段的填写散落在 SKILL.md 里。题面“对得上”要求骨架与论文节序一致，契约要求每个字段都有人填。
- **新增 `scripts/r10_finish.py`**：一次调用完成 拼装分块（按文件名顺序、按 sec_id 合并、可反复运行）→ locate_anchors → render_notes → audit_notes → 交付 notes.md / notes.json → 契约字段精简后写进 result.json → finalize（含 verify_quotes）。
  - 为什么：以前收尾是 5–6 条命令，顺序错了或漏一步就交付不完整；notes.json 内联进 result.json 后体积失控（本地仿真 0.1/0.2 三次运行的 result.json 实测 64.9–97.1 KB，超出 40 KB 门禁，见 references/evidence.md F2）。现在契约字段按级别精简（默认预算 30 KB），完整内容留在 notes.md / notes.json。
  - 自动汇总 uncertainty：unreported_items、conflicts、卡片 reviewer_notes、读者判断局限自动进 result.json 的 uncertainty（0.2 本地仿真的结果里 3 条读者判断没有进任何“需确认”清单，见 evidence.md F3）。
  - 状态自动判定：必填契约字段填满且核对通过 = success，材料缺陷不降级；必填缺失 / 主体没写完 = partial；`--draft` 记 partial。
- **SKILL.md 重写为契约优先**：第一句就是“逐条读 output_contract”，四个核心规则（节序忠实还原、每条结论带逐字锚点、作者自述 ≠ 读者判断、没写就写未报告），Workflow 只有 3 条命令（prepare / 按需 show_units / finish），并瘦身到 6.5 KB 以内；数字核对的经验（拼写数与原文一致、日期按原文写法、节引用写 §3.1）写进 Failure Modes。
- **新增 references/rules.md（硬规则）、schema.md（字段字典）、evidence.md（失败模式与修复对照）**：README 同步。
- `render_notes.py` 微调：渲染逻辑抽成 `render()` 供 r10_finish 直接调用（命令行接口不变），并给论文卡片的扩展字段（setting、sample、comparison、metrics、time_window、results 等）补中文表头。

对使用者的影响：
- 执行者（Agent）按新 SKILL.md 走：一次 prepare、按骨架写分块、一次 finish；不再需要手工跑 common 下的五六个脚本，也不用手工把字段写回 result.json。
- 契约字段里的笔记路径字段（如 `notes`）由 finish 自动写 `notes.md`，执行者不必再 `result_tool.py set notes`。
- result.json 变成笔记的精简视图（证据只留 locator + 短引），评审要读全文看 notes.md / notes.json；体积稳定在 40 KB 门禁内（本地干跑实测 31.7 KB）。
- 版本号保持 0.3.0。

验证（本地，2026-12-03）：
- `python3 -m unittest tests.test_r10_notes tests.test_r10_flow`：24 个测试全 PASS（1 个跳过：PDF 生成测试需要 PyMuPDF，本机没有）。
- `python3 tools/build.py r10 --strict`：OK。
- 本地干跑（/tmp，输入 evals/r10/case1/input）：prepare 一次出契约清单、章节树、骨架；按 expected.md 写分块后 finish 一次完成——audit_notes error 0 / warn 0，75 条证据全部定位（8 条表格行），verify_quotes 138/138，result.json 31.7 KB、status=success、根级含 case_id + 全部契约字段 + status + verification + audit_file；第一稿笔记的 18 条 NUMBER_NOT_IN_ANCHOR 全部按 Failure Modes 的写法修掉（见 evidence.md F4）。

## 0.2（2026-11-30）

本版只改一类东西：**交付的 notes.md 自己就能逐条核对，并且不丢 task.md 要求的字段**。

- **新增 `scripts/locate_anchors.py`**：给 notes.json 里的每条证据补两个键：
  - `locator`：读者能直接回查的位置，如 `§2 ¶2 · R02 · 第23行`、`§2 · Table 1 行「Usual workflow」 · 第29行`、`§3.2 ¶1 · p.5`。依次是章节号或节名、节内第几段（只数正文段，题注、表格、表注不占段号）、论文自带的段落编号（如 R02、[1]）、表格的具体行、页码（PDF）或源文件行号（Markdown/TeX）或段落 ID（JATS）。
  - `section`：所在章节的完整标题，方便按章节检索。
  - 原来的 5 个证据键不变，脚本可以反复运行。

  为什么改：原来的出处显示为 `[S1-u12]`、`[S1-p5-b3]`。这类内部编号只有配合 `units.jsonl` 才能解读，而 `units.jsonl` 不在交付物里，所以读者和评审拿到 notes.md 后没法回到原文。题面"找得回"要求每条笔记指回具体章节、段落、页码或图表，案例的 task.md 也常要求"标注段落号或表格行"。以前的本地运行里，执行者只能自己写脚本把内部编号替换成段落号。
- **`render_notes.py` 不再丢字段**：
  - 章节笔记里除 `points` 以外的键都会显示。`purpose`（本节作用）和 task.md 要求的同类字段排在要点前；`transition`、`connection` 等承接类字段排在要点后，并带上各自的出处。
  - 发现表和知识点表里多出来的键（如 `scope` 适用范围、`denominator` 分母）会自动加列。
  - 顶层的条目列表（如契约要求的 `limitations`）和 `conflicts`、`unreported_items` 改成一条一行：文字在前，出处在后，不再输出 JSON 原文。
  - 文末新增"证据索引"，按原文顺序列出笔记里出现的每个位置和对应的逐字短引。

  为什么改：task.md 要求的"每节解决的问题、与相邻节的关系"和知识点的"适用范围"，以前写进了 notes.json，却不出现在 notes.md 里。题面"对得上"看重章节之间的承接，而评审读的是 notes.md。
- **SKILL.md**：
  - 第 2 步命令改为先跑 `locate_anchors.py` 再渲染。
  - section_notes 的结构里加入 `purpose` 和 `transition`。
  - 引用表格结果时，quote 要复制对应那一行，locator 才能精确到行。
- **核对与契约字段修正**（提交前复查发现的缺陷，都会让执行者白费请求，或让结果被降级）：
  - 契约字段 `notes`（笔记文件路径）：SKILL.md 第 2 步命令末尾加 `result_tool.py set notes --text notes.md`。以前完全照流程执行时，这个字段一直是空的，finalize 会把 success 降成 partial。骨架阶段改为给每个契约字段先放同名键，并给出顶层 `limitations` 数组每条的写法（局限、提出者、依据、影响、证据）。
  - `audit_notes.py` 章节覆盖：以前只检查有正文的一级节。现在检查任一级有正文的节，写在父节或子节里都算覆盖。题名被索引成唯一的顶层标题时，不把它当正文章节。
    - 以前有两种漏报：Markdown 论文"# 题名 + ## 各节"时，各节全部漏报；"3 方法"只含 3.1–3.3 子节时，整章漏报。
  - `audit_notes.py` 证据：以前只核对 `anchors`，`purpose_anchors`、`reviewer_anchors` 等 `*_anchors` 写了不存在的单元或伪造引文都不报错，现在一并核对。要点、发现、知识点没有任何证据时报 warn `UNANCHORED`。
  - `audit_notes.py` 数字核对去掉三类误报：
    - 笔记里的位置编号不再当数据，如"第 3 节、表 1、Table 2、[1]、§3.2、¶2、p.5、第23行、（1）"。
    - 同一个数的单位写法不同不算错，如 44.5 h / hours / 小时、50 s / 秒。两边单位都写了且不同才报，如 8.5 mg 和 8.5 kg。
    - 论文卡片里标为未报告或不明确、且没有证据的字段，不要求文字里的数字有出处。
  - `locate_anchors.py`：表格旁边的正文句（如"Table 2 shows …"）不再被当成这张表的题注。
  - `render_notes.py` 拒绝把 notes.md 写到 notes.json 同一路径。`section_tree.py` 容忍缺少 `order` 的单元。
- **示例文件后缀**：`examples/input/units.jsonl` 改名为 `units-jsonl.txt`，内容不变，仍是每行一个 JSON。平台预检只接受 .md .txt .json .py .bib，脚本按内容读取，不看后缀。示例里也加上了 locate_anchors 这一步，示例输出新增 `notes.json`（带 locator）。

验证：
- 核对修正后，以前三次本地运行的 notes.json 重新核对：都没有新增 error 或 warn。新增测试覆盖题名下的章节覆盖、子节覆盖、单位别名、位置编号、未报告字段、`*_anchors` 核对、无证据条目、表格旁正文句、拒绝覆盖 notes.json。本题共 16 个测试，Python 3.9 和 3.13 下都通过。
- 新增测试覆盖 PDF 来源和 Markdown 来源的 locator，包括论文自带段落编号、表格行、表头、跨行引文只定位到表、表注、文献条目、找不到单元的证据。还覆盖了章节层和条目层字段的渲染、证据索引，以及示例输入能直接运行。Python 3.9 和 3.13 下都通过。
- 拿以前两次本地运行（不同执行者）实际产出的 notes.json 重放：分别有 108 条和 130 条证据，全部定位成功，audit_notes 仍然全部通过；以前缺失的"本节问题"和"承接"都出现在了 notes.md 里。
- 用 0.2 在本地案例上完整跑一遍（本地执行者，不是官方 Harness）：
  - 执行者按新流程跑了 locate_anchors。121 条证据全部带位置，其中 8 条定位到表格行。
  - 每节都显示了"本节问题 / 主要观察 / 承接"。
  - audit_notes 和 verify_quotes 都没有报错。

## 0.1（2026-11-27）

首版：
- `section_tree.py` 按论文自身标题建章节树。
- `audit_notes.py` 核对引文、数字、章节覆盖、卡片字段状态和发现条件。
- `render_notes.py` 由 notes.json 生成 notes.md。
- SKILL.md 规定的流程：大纲 → 骨架 → 逐节精读 → 核对 → 收尾。
