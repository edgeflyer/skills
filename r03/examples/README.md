# 最小调用示例（r03）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：glossary.json, trans.json, units-jsonl.txt

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r03-work CASE_OUTPUT_DIR=/tmp/r03-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $S/r03_prepare.py --input $CASE_INPUT_DIR --work $W --output $CASE_OUTPUT_DIR
python3 $S/batch.py --segments $W/segments.json --masked $W/masked.json --glossary $CASE_INPUT_DIR/glossary.json --batch B01
# 把译文写入 trans_B01.json（占位符 ⟦Mn⟧ 原样保留）
python3 $S/r03_finish.py --work $W --output $CASE_OUTPUT_DIR
```

## 分步调用（旧脚本仍可独立使用）
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r03-work CASE_OUTPUT_DIR=/tmp/r03-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $S/segment.py --units $CASE_INPUT_DIR/units-jsonl.txt --out $W/segments.json --max-words 30
python3 $S/mask.py mask --segments $W/segments.json --out $W/masked.json
python3 $S/batch.py --segments $W/segments.json --masked $W/masked.json --glossary $CASE_INPUT_DIR/glossary.json --batch B01
python3 $S/trans_check.py --segments $W/segments.json --translations $CASE_INPUT_DIR/trans.json --glossary $CASE_INPUT_DIR/glossary.json --report $W/checks/trans_check.json
python3 $S/assemble.py --segments $W/segments.json --translations $CASE_INPUT_DIR/trans.json --glossary $CASE_INPUT_DIR/glossary.json --out-md $W/bilingual.md --out-json $W/alignment.json
```

## 示意输出
`output/` 下：alignment.json, bilingual.md, checks__trans_check.json, masked.json, segments.json
