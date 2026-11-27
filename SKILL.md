---
name: llm-task-cost-bench
description: Run standardized multi-turn Coding Agent and Long-Context/IFEval benchmarks across enterprise internal LLMs, cloud MaaS Token APIs, and Subscription Credits plans to measure real Cost Per Qualified Task (CPQT in RMB), cache hit rates, TTFT, and HTTP 429 limits.
---

# LLM Task Cost Benchmark (`llm-task-cost-bench`)

当用户希望在公司电脑上对比**内部大模型 / 网关**与外部候选供应商（阿里云百炼、火山方舟、腾讯云、智谱等，含按量 Token 与 Credits 订阅套餐）**完成同一批真实任务的实际人民币花费（CPQT）**时，按以下流程执行：

## Agent 自动化执行指南

1. **检查与配置连接信息（不把密钥写入受管文件）**
   - 若 `.env` 不存在，复制 `.env.example` 为 `.env`（已被 `.gitignore` 忽略）。
   - 若需自定义模型名、价格或企业折扣率，复制 `config/providers.example.json` 为 `config/providers.local.json`（同样已被 `.gitignore` 忽略，`run_benchmark.py` 会优先自动读取 `providers.local.json`）。
   - 测试公司自有大模型/内网网关时，在 `.env` 中填入：
     - `COMPANY_LLM_BASE_URL`（如 `http://internal-llm-gateway.company.local/v1`）
     - `COMPANY_LLM_API_KEY`
     - `COMPANY_LLM_MODEL`

2. **（推荐）从公司本地代码仓库自动抽取 3～10 道真实历史 Bug 修复题**
   - 如用户希望用公司真实业务代码压测，可在公司本地仓库中查找近期带单元测试的修复提交（`git log --grep="fix" -n 10 --oneline`）。
   - 将任务追加进 `tasks/coding_tasks.json`，结构参考 `tasks/custom_repo_task.example.json`：
     - `repo_path`：公司本地仓库路径
     - `commit`：Bug 修复**前一个提交**（`fix_commit~1`）
     - `judge_command`：验收测试命令（如 `pytest tests/xxx.py -q`、`go test ./...`、`npm test`）
   - 评测器会自动使用 `git worktree add --detach` 在临时目录运行，绝不修改或污染原业务仓库。

3. **执行实测并解读 CPQT 报告**
   - 先跑自检确认环境正常：`python3 run_benchmark.py --demo-sim`（Windows 下可用 `python run_benchmark.py --demo-sim`）。
   - 跑真实评测：`python3 run_benchmark.py`（针对 Credits 套餐可附带 `--credits-delta '{"provider_id": 实扣积分数}'`）。
   - 读取生成的 `results/latest_cpqt_report.md` 与 `results/latest_summary.json`，重点向用户汇报：
     1. **CPQT（单合格任务真实完结成本，元/题）**——包含失败重试损耗后的真实性价比；
     2. **一次验收通过率（Pass Rate）**与多轮平均轮数；
     3. **实测前缀缓存命中率（Cache Hit Rate）**（对照厂商宣传值）；
     4. **首字延迟（TTFT）与 429 滚动限流次数**。
