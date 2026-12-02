# 最小调用示例（r01）

> **以下输出是用小样例实际运行脚本得到的示意结果，仅用于说明接口和流程，不是正式评测案例的结果。**
> 模型负责的判断步骤（如逐句核验、翻译、写作）在示例中用预先写好的样例数据代替。

## 输入
`input/` 下：make_sample_pdf.py

## 调用步骤
```bash
export CASE_INPUT_DIR=$PWD/examples/input CASE_WORK_DIR=/tmp/r01-work CASE_OUTPUT_DIR=/tmp/r01-out
S=$PWD/scripts; W=$CASE_WORK_DIR
python3 $CASE_INPUT_DIR/make_sample_pdf.py $W/paper.pdf  # 生成示例 PDF
python3 $S/pdf_layout.py $W/paper.pdf --out-dir $W/r01 --ocr auto
python3 $S/pdf_tables.py $W/paper.pdf --out-dir $W/r01
python3 $S/pdf_audit.py --pdf $W/paper.pdf --blocks $W/r01/blocks.jsonl --tables $W/r01/tables.json --report $W/checks/pdf_audit.json
# 示意输出里的 r01__blocks-jsonl.txt 就是 $W/r01/blocks.jsonl（JSON Lines，每行一个区块），只是换了后缀
```

## 示意输出
`output/` 下：checks__pdf_audit.json, r01__blocks-jsonl.txt, r01__document.md, r01__pages.json, r01__tables.json
