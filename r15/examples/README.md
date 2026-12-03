# 最小调用示例（r15）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、对齐）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：alignment.json, corpus-manifest.json, edges-jsonl.txt, material.json, nodes-jsonl.txt, primary-material.json, queries.json, secondary-material.json, secondary-publisher-xml.txt
（示例文件按提交平台后缀限制存成 .txt：XML/JSONL 内容不变，kg_corpus 按内容识别格式。）

## 调用步骤（正式流程是 r15_prepare.py + r15_finish.py 各一次）
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r15-work CASE_OUTPUT_DIR=/tmp/r15-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $S/r15_prepare.py                                   # probe + task.md + kg_corpus（写 units/sources/source_audit）
# 模型把样例 nodes/edges 放进 $W/nodes.jsonl、$W/edges.jsonl、$W/alignment.json，再运行：
python3 $S/r15_finish.py                                    # kg_build + kg_query + kg_export + 交付 + 重放 + result.json
```

下面几条是示例生成时单独跑过的中间命令，等价于 finish 内部的步骤（输出一致）：
```bash
python3 $S/kg_corpus.py --input-dir $CASE_INPUT_DIR --out-units $W/units.jsonl --out-sources $W/sources.json  # 同时写 $W/source_audit.json
python3 $S/kg_build.py --nodes $CASE_INPUT_DIR/nodes-jsonl.txt --edges $CASE_INPUT_DIR/edges-jsonl.txt --units $W/units.jsonl --sources $W/sources.json --alignment $CASE_INPUT_DIR/alignment.json --out $W/graph.json
python3 $S/kg_query.py --graph $W/graph.json --queries $CASE_INPUT_DIR/queries.json --out $W/queries_results.json --write-runner $W/run_queries.sh
python3 $S/kg_export.py --graph $W/graph.json --out-dir $W/export
```

## 示意输出
`output/` 下：export__edges-csv.txt, export__graph-graphml.txt, graph.json, queries_results.json, run_queries-sh.txt, source_audit.json, sources.json
