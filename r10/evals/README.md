# 本地题集

每题一个仿真案例（`<题号>/case1/`），用于本地对比"带 Skill"与"不带 Skill"的表现。

- `input/`：案例输入（`case.json` 含 output_contract，`task.md` 是任务说明，其余为材料）。材料为原创仿真内容，不是平台的正式案例。
- `expected.md`：答案要点与陷阱清单（评委用，执行者不可见）。
- `make_inputs.py`：需要时重新生成二进制材料（如 PDF、图片）。提交包里只含文本文件，二进制材料用它生成。
- `sim_notes.md`：本地模拟记录（如有）。

运行模拟：`python3 tools/sim.py <题号> evals/<题号>/case1 [--no-skill]`（需要 Codex CLI；结果在 sim/runs/ 下）。
注意：本地模拟的执行者不是官方 DeepSeek Harness，结果只能说明流程可执行，不能代表正式得分。
