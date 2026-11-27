# 最小调用示例（r14）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：assertions.jsonl, source.json, units.jsonl

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r14-work CASE_OUTPUT_DIR=/tmp/r14-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $S/np_check.py --assertions $CASE_INPUT_DIR/assertions.jsonl --units $CASE_INPUT_DIR/units.jsonl --source $CASE_INPUT_DIR/source.json --report $W/checks/np_check.json
python3 $S/np_export.py --assertions $CASE_INPUT_DIR/assertions.jsonl --source $CASE_INPUT_DIR/source.json --created 2026-11-27T00:00:00Z --out-trig $W/nanopubs.trig --out-jsonld $W/nanopubs.jsonld
```

## 示意输出
`output/` 下：checks__np_check.json, nanopubs.jsonld, nanopubs.trig
