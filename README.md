# llm-task-cost-bench — 大模型采购验货：同题完结成本（CPQT）实测基准套件

> [!WARNING]
> **数据校验中，暂勿用于采购定标：2026-11-26 版的计量、验收判分和部分单价依据（免费通道按假设单价折算）正在复核修正，修正后的结果会替换本页。**

> **零第三方依赖 · 跨平台（macOS / Linux / Windows Python 3.9+） · 同时支持「公司内网大模型」「公有云按量 Token API」「Credits / Coding Plan 月租套餐」与本地 CLI（OpenCode / Codex / WorkBuddy）同场比价**

- 📊 **[查看 6 款国内外模型（含 MiMo / GPT-6 Luna·Sol·Astra）完整实测报告 `BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md)**
- 🧮 **[打开交互式报告页与 Token/Credits 换算器 `docs/index.html`](./docs/index.html)**（若启用 GitHub Pages 可访问 `https://xignzuan5.github.io/llm-task-cost-bench/`）

在大模型企业采购与内部网关选型中，各家厂商的 **`Credits（积分/额度）` 折算黑盒不统一、分词器（Tokenizer）膨胀率不同、思维链（Reasoning）隐式计费以及多轮 Agent 试错重试**，导致“每百万 Token 目录单价低”往往不等于实际省钱。

本套件通过在隔离沙箱中对所有候选通道运行**完全相同的一组多轮仓库级代码修复任务 + 多轮长文本缓存任务 + IFEval 硬约束任务**，将不同计费模式统一拉齐到唯一的采购决策标尺——**CPQT（Cost Per Qualified Task，单合格任务真实人民币完结成本）**：

$$\text{CPQT（元 / 合格任务）} = \frac{\text{整轮实际总花费（含失败题、重试损耗与思考链计费）}}{\text{一次性自动通过单元测试与确定性规则验收的任务数}}$$

---

## 一、快速上手（在公司电脑下载即测）

### 1. 克隆仓库并运行 5 秒离线沙箱自检

无需 `pip install` 任何依赖，克隆后直接运行自检确认本机 Python 与 Git 环境正常：

```bash
git clone https://github.com/xignzuan5/llm-task-cost-bench.git
cd llm-task-cost-bench

# macOS / Linux:
python3 run_benchmark.py --demo-sim

# Windows (PowerShell / CMD):
python run_benchmark.py --demo-sim
```

### 2. 配置公司大模型、云厂商 API 或本地 CLI 驱动

复制 `.env.example` 为 `.env`（已被 `.gitignore` 保护，不会泄露密钥）：

```bash
cp .env.example .env
```

在 `.env` 中按需填入你要对比的通道（填哪几个就自动测哪几个，未填自动跳过）：

```ini
# 接入公司内网大模型 / vLLM / OneAPI / LiteLLM 统一网关：
COMPANY_LLM_BASE_URL=http://your-internal-gateway.company.local/v1
COMPANY_LLM_API_KEY=sk-internal-xxx
COMPANY_LLM_MODEL=deepseek-v3-internal

# 接入外部采购候选厂商按量 API（含豆包火山方舟、百炼、腾讯云、智谱等）：
BAILIAN_API_KEY=sk-xxx
ARK_API_KEY=xxx
TENCENT_API_KEY=sk-xxx
ZHIPU_API_KEY=xxx
```

本套件原生内置 **4 种执行驱动（Driver）**，可在 `config/providers.local.json` 中自由混搭：
1. `openai_http`：任意 OpenAI 兼容 HTTP 接口（公司私有化模型、百炼、火山方舟豆包、腾讯云、智谱、DeepSeek、Ollama 等）；
2. `opencode_cli`：调用本地 `opencode run --format json` 实测真实 CLI 编程 Agent 的逐步缓存读写与思考 Token；
3. `codex_cli`：调用本地 OpenAI `codex exec --json` 实测 GPT-5 / GPT-6 系列模型在仓库沙箱中的真实多轮消耗；
4. `workbuddy_cli`：调用本地已登录的 WorkBuddy / WorkBuddy AI（`codebuddy -p --output-format json`）无头模式实测企业桌面助手额度消耗。

### 3. 一键执行实测并生成报告与可视化网页

```bash
python3 run_benchmark.py && python3 build_report_page.py
```

运行完成后自动生成：
- `BENCHMARK_REPORT.md` 与 `docs/index.html`：公开可分享的深度防坑报告与交互式换算网页；
- `results/latest_cpqt_report.md` & `results/latest_cpqt_report.csv`：可直接导入 Excel 或内部评标表的决策表；
- `results/latest_summary.json`：含每道题轮数、输入/缓存命中/输出/思考 Token、TTFT 首字延迟与 429 限流次数的完整遥测数据。

---

## 二、如何对比 `Credits / Coding Plan / WorkBuddy / 豆包工作` 订阅额度套餐？

针对阿里云百炼 Token Plan、智谱 GLM Coding Plan、火山豆包 Coding Plan、WorkBuddy / WorkBuddy AI 等积分或月度额度包，无需拆解其内部积分权重黑盒：

1. 在 `config/providers.local.json` 中将对应 `credits_plan` 条目的 `"enabled"` 设为 `true`，并将 `"monthly_plan_rmb"` 设为**常规连续包月原价**（切勿使用首月 9.9 元引流价）；
2. 开跑前记录控制台或客户端剩余额度/积分 $C_0$，跑完本套测试题后记录剩余额度 $C_1$；
3. 将实扣差值 $(C_0 - C_1)$ 传入 `--credits-delta`，自动折算为单合格任务人民币成本：

```bash
python3 run_benchmark.py --only-provider bailian_token_plan --credits-delta '{"bailian_token_plan": 185}'
```

---

## 三、接入公司自有代码仓库的真实历史 Bug（推荐）

内置基准集包含 **6 道开箱即用标准题**（4 道多轮仓库 Bug 修复 + 1 道连续 3 轮长文本 DPA 合规缓存压测 + 1 道 IFEval 五重硬约束简报）。

若你在公司电脑上使用 AI 助手（Claude Code / Cursor / Codex / Antigravity / WorkBuddy 等）打开本仓库，仓库已内置 **`AGENTS.md`** 与 **`SKILL.md`**——直接对 AI 助手说：

> “帮我从本地业务仓库挑 5 个最近修好且带单测的 commit 加进 `tasks/coding_tasks.json`，然后跑一遍公司内部模型和外部候选模型的 CPQT 成本对比。”

评测器通过 `git worktree add --detach` 在临时隔离目录检出修复前版本并跑单测，**绝不触碰或污染公司原业务仓库**。

---

## 四、全网同类开源项目与 Skill 横向对照

| 开源项目 / Skill | 定位 | 与本套件 (`llm-task-cost-bench`) 的互补与差异 |
| --- | --- | --- |
| **`aws-samples/sample-agent-cost-bench`** | AWS 官方 CLI 编程助手成本评测示例 | 测 Claude Code / Codex / Copilot 的美元成本与 pytest 通过率；依赖 Docker，不含国内 `Credits` 月租折算与境内 DPA 合规题 |
| **`TiesPetersen/SkillBenchmark`** | Agent `SKILL.md` 上下文通胀与增益评测 | 专测加载 Skill 前后的 Token 膨胀率与准确率变化；非跨供应商采购比价工具 |
| **`SWE-bench/mini-swe-agent` / `Multi-SWE-bench`** | 学术与工业界仓库级修 Bug 权威基准 | 评测模型上限的黄金题库；容器重，未内置按量 vs 包月积分人民币 CPQT 采购财务核算 |
| **`modelscope/evalscope` / `promptfoo`** | 通用评测框架 + 并发 TTFT/TPS 压测 | 建议用 `evalscope perf` 压测网关并发限流，用本套件测多轮 Agent 真实完结单价 CPQT |
