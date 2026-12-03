# 最小调用示例（r10）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

本示例演示底层脚本在**预先切好的原文单元**上的用法（section_tree → audit_notes → locate_anchors → render_notes）。给一篇真实论文（PDF/MD/TXT/JATS/JSON）跑完整流程时用 r10 的两个入口：`python3 scripts/r10_prepare.py`（盘点 + 索引 + 章节树 + 笔记骨架）和 `python3 scripts/r10_finish.py`（拼装 + 定位 + 渲染 + 核对 + 交付），见 SKILL.md 与仓库 tests/test_r10_flow.py、evals/r10/case1。

## 输入
`input/` 下：notes.json, units-jsonl.txt（units-jsonl.txt 每行一个 JSON 单元）

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r10-work CASE_OUTPUT_DIR=/tmp/r10-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $S/section_tree.py --units $CASE_INPUT_DIR/units-jsonl.txt --out $W/outline.json
python3 $S/audit_notes.py --notes $CASE_INPUT_DIR/notes.json --units $CASE_INPUT_DIR/units-jsonl.txt --outline $W/outline.json --report $W/checks/audit_notes.json
python3 $S/locate_anchors.py --notes $CASE_INPUT_DIR/notes.json --units $CASE_INPUT_DIR/units-jsonl.txt --outline $W/outline.json --out $W/notes.json
python3 $S/render_notes.py --notes $W/notes.json --out $W/notes.md
```

## 示意输出
`output/` 下：checks__audit_notes.json, notes.json, notes.md, outline.json
