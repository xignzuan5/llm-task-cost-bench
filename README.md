# llm-task-cost-bench — 大模型采购验货：同题完结成本（CPQT）实测基准套件

> **零第三方依赖 · 跨平台（macOS / Linux / Windows Python 3.9+） · 同时支持「公司内网大模型」「公有云按量 Token API」与「Credits / Coding Plan 月租套餐」同场比价**

在大模型企业采购与内部网关选型中，各家厂商的 **`Credits（积分）` 折算黑盒不统一、分词器（Tokenizer）膨胀率不同、思维链（Reasoning）隐式计费以及多轮 Agent 试错重试**，导致“每百万 Token 目录单价低”往往不等于实际省钱。

本套件通过在隔离沙箱中对所有候选通道运行**完全相同的一组多轮仓库级代码修复任务 + 多轮长文本缓存任务 + IFEval 硬约束任务**，将不同计费模式统一拉齐到唯一的采购决策标尺——**CPQT（Cost Per Qualified Task，单合格任务真实人民币完结成本）**：

$$\text{CPQT（元 / 合格任务）} = \frac{\text{整轮实际总花费（含失败题与多轮重试损耗）}}{\text{一次性自动通过单元测试与确定性规则验收的任务数}}$$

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

### 2. 配置公司大模型与外部候选厂商 Key（`.env` 自动加载）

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

# 接入外部采购候选厂商按量 API：
BAILIAN_API_KEY=sk-xxx
ARK_API_KEY=xxx
TENCENT_API_KEY=sk-xxx
ZHIPU_API_KEY=xxx
```

如需调整各模型的协议单价或商务书面折扣率（如 85 折），可复制 `config/providers.example.json` 为 `config/providers.local.json` 修改，评测器会自动优先读取 `providers.local.json`。

### 3. 一键执行实测并生成对比报告

```bash
python3 run_benchmark.py
```

运行完成后自动在 `results/` 下生成三份报告：
- `results/latest_cpqt_report.md`：按 **CPQT 单合格任务成本从低到高排序**的 Markdown 决策表；
- `results/latest_cpqt_report.csv`：可直接用 Excel 打开或导入内部评标表的 CSV 明细；
- `results/latest_summary.json`：含每道题轮数、输入/缓存命中/输出/思考 Token、TTFT 首字延迟与 429 限流次数的完整 JSON。

---

## 二、如何对比 `Credits / Coding Plan` 月租积分套餐？

针对阿里云百炼 Token Plan、智谱 GLM Coding Plan、火山 Coding Plan 等积分/请求包月制套餐，无需拆解其内部积分权重公式：

1. 在 `config/providers.local.json` 中将对应 `credits_plan` 条目的 `"enabled"` 设为 `true`，并将 `"monthly_plan_rmb"` 设为**常规连续包月原价**（切勿使用首月 9.9 元引流价）；
2. 开跑前记录供应商控制台剩余积分 $C_0$，跑完本套测试题后记录剩余积分 $C_1$；
3. 将实扣积分差值 $(C_0 - C_1)$ 传入 `--credits-delta`，自动折算为单合格任务人民币成本：

```bash
python3 run_benchmark.py --only-provider bailian_token_plan --credits-delta '{"bailian_token_plan": 185}'
```

---

## 三、接入公司自有代码仓库的真实历史 Bug（推荐）

内置基准集包含 **6 道开箱即用标准题**：
- **4 道多轮 Coding Agent 仓库修复题**（`tasks/coding_tasks.json` + `seed_repo/`：滑动时间窗限流边界、前缀缓存与思考链高精度对账、主备指数退避与 4xx 短路、递归敏感信息脱敏 NDJSON）；
- **1 道长文本连续 3 轮合规排雷题**（`office-01`：专门检验多轮对话下各家真实前缀缓存命中率是否虚标）；
- **1 道 IFEval 五重硬约束简报题**（`office-02`：纯代码规则客观判卷）。

若你在公司电脑上使用 AI 助手（Claude Code / Cursor / Codex / Antigravity 等）打开本仓库，本仓库已内置 **`AGENTS.md`** 与 **`SKILL.md`**——你可以直接对 AI 助手说：

> “帮我从本地业务仓库挑 5 个最近修好且带单测的 commit 加进 `tasks/coding_tasks.json`，然后跑一遍公司内部模型和百炼/火山的 CPQT 成本对比。”

评测器会通过 `git worktree add --detach` 在临时隔离目录检出修复前版本并跑单测，**绝不触碰或污染公司原业务仓库**。

---

## 四、可选扩展：Promptfoo Web 看板与飞书表格回写

- **Promptfoo 可视化对比矩阵**（需安装 Node.js）：
  ```bash
  npx promptfoo@latest eval -c promptfooconfig.yaml
  npx promptfoo@latest view
  ```
- **飞书电子表格一键回写**（本机已安装并登录 `lark-cli` 时可选）：
  在 `.env` 中填入 `FEISHU_SPREADSHEET_TOKEN=<你的飞书表格Token>`，执行 `python3 sync_to_feishu.py` 即可自动创建/更新带在线公式校验的 `单任务成本实测CPQT` 子表。
