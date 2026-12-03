# 最小调用示例（r01）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：case.json, make_sample_pdf.py, task.md

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r01-work CASE_OUTPUT_DIR=/tmp/r01-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $CASE_INPUT_DIR/make_sample_pdf.py $W/paper.pdf  # 生成示例 PDF（第 4 页是没有文字层的图像页）
python3 $S/r01_prepare.py $W/paper.pdf  # 一步：解析、交付、按契约写字段，打印字段清单、逐页状态和问题
# 模型作答（示例用预先写好的 $W/answers.json 代替）：每条附 {page, unit_id, quote}，表格答案加 table/row/column/value
python3 $S/common/result_tool.py set answers --file $W/answers.json
python3 $S/r01_finish.py  # 7 项检查、判定 status、finalize、紧凑排版 result.json
```

## 示意输出
`output/` 下：answers.json, article.md, finish_stdout.txt, prepare_stdout.txt, result.json
