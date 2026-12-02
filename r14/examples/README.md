# 最小调用示例（r14）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：assertions-jsonl.txt, source.json, units-jsonl.txt

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r14-work CASE_OUTPUT_DIR=/tmp/r14-out
S=$PWD/scripts; W=$CASE_WORK_DIR
# 示例文件按提交平台的后缀限制存成 .txt：units-jsonl.txt 即 units.jsonl，assertions-jsonl.txt 即 assertions.jsonl。脚本按内容读取，不看后缀
python3 $S/np_check.py --units $CASE_INPUT_DIR/units-jsonl.txt --show-tables  # 表号、行号、列号和可原样复制的 quote
python3 $S/np_check.py --assertions $CASE_INPUT_DIR/assertions-jsonl.txt --units $CASE_INPUT_DIR/units-jsonl.txt --source $CASE_INPUT_DIR/source.json --report $W/checks/np_check.json
python3 $S/np_export.py --assertions $CASE_INPUT_DIR/assertions-jsonl.txt --source $CASE_INPUT_DIR/source.json --created 2026-11-27T00:00:00Z --out-trig $W/nanopubs.trig --out-jsonld $W/nanopubs.jsonld
# 实际运行导出的文件名仍是 nanopubs.trig 和 nanopubs.jsonld；output/ 里的 nanopubs-trig.txt、nanopubs-jsonld.txt 是这两个文件改名后的副本
```

## 示意输出
`output/` 下：checks__np_check.json, nanopubs-jsonld.txt, nanopubs-trig.txt, show_tables.txt
