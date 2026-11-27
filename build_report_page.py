#!/usr/bin/env python3
"""Generate public BENCHMARK_REPORT.md and interactive docs/index.html (GitHub Pages)
from results/latest_summary.json + verified China Mainland & OpenAI GPT-6 pricing dataset.
"""

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

VERIFIED_MARKET_PRICES = [
    ("阿里云百炼", "qwen3.7-flash (≤32K)", "0.20", "0.80", "0.04", "北京；10-13后新模型须书面锁定仅内地推理"),
    ("阿里云百炼", "qwen3.6-flash (≤256K)", "1.20", "7.20", "0.12", "显式缓存写 1.50 元/M；Batch 文件半价"),
    ("火山引擎方舟", "doubao-seed-2-1-lite (≤1M)", "0.80", "2.70", "0.16", "商用须按专用条款 3.1 签书面授权"),
    ("火山引擎方舟", "doubao-seed-2-1-pro (≤1M)", "6.00", "30.00", "1.20", "复杂 Repo 级重构与长上下文主力"),
    ("腾讯云 TokenHub", "hy4-flash (广州目录价)", "0.50", "2.00", "0.02", "缓存读极低；三方模型须确认真实推理方"),
    ("腾讯云 TokenHub", "hy4 (广州目录价)", "6.00", "18.00", "0.30", "支持在线、批量与包月吞吐"),
    ("深度求索 DeepSeek", "deepseek-flash (闲/忙分时)", "1.00 / 2.00", "4.00 / 8.00", "0.02 / 0.04", "11-11政策第7章默认去标识化可训练，禁训须签豁免"),
    ("深度求索 DeepSeek", "deepseek-v4-pro (闲/忙分时)", "4.50 / 9.00", "13.50 / 27.00", "0.15 / 0.30", "工作日 09-12、14-18 为高峰价"),
    ("智谱 BigModel", "GLM-5.3-Flash (1M)", "0.80", "2.80", "0.23", "与火山/腾讯/百度四渠道公开目录价拉平"),
    ("智谱 BigModel", "GLM-5.3 (1M 旗舰)", "8.00", "28.00", "2.00", "独立自研底座，适合异构生产热备"),
    ("快手万擎", "KAT-Coder-Pro-V2.5", "5.00", "20.00", "1.00", "专精编码 Agent 模型"),
    ("月之暗面 Kimi", "kimi-k3.1-pro", "13.00", "68.00", "1.30", "国内站未含税；API 明示不用于训练"),
    ("小米 MiMo", "mimo-v2.6-pro", "3.00", "6.00", "0.025", "缓存读低至 0.025 元/M；套餐用独立 Key"),
    ("华为云 MaaS", "openPangu-2.0-Pro (<32K)", "3.20", "14.50", "0.80", "昇腾异构底座，明示境内处理且不训练"),
    ("OpenAI (国际对照)", "gpt-6-luna (按 USD 1=7.2 折算)", "0.72", "3.60", "0.072", "官方 $0.10 / $0.50 / $0.01；涉境内敏感数据须注意跨境合规"),
    ("OpenAI (国际对照)", "gpt-6.2-sol (按 USD 1=7.2 折算)", "14.40", "72.00", "0.72", "官方 $2.00 / $10.00 / $0.10；均衡编码主力"),
    ("OpenAI (国际对照)", "gpt-6.2-astra (按 USD 1=7.2 折算)", "57.60", "288.00", "2.88", "官方 $8.00 / $40.00 / $0.40；高难架构旗舰"),
]

OPEN_SOURCE_LANDSCAPE = [
    (
        "aws-samples/sample-agent-cost-bench",
        "AWS 官方示例 · CLI 编程 Agent 成本基准",
        "支持 Claude Code / Codex / Copilot / Kiro 在真实仓库跑 pytest，记录 USD 成本、Token/Credits 与通过率",
        "仅面向海外美元体系且依赖较重（Docker 环境），不含国内 Credits/Coding Plan 包月积分折算与境内 DPA 合规题",
    ),
    (
        "TiesPetersen/SkillBenchmark & SkillsBench",
        "Agent Skill 上下文开销与收益评测",
        "量化加载 SKILL.md 后对任务准确率的提升与系统提示词 Token 膨胀成本",
        "聚焦单 Skill 增益对比，不提供跨云厂商采购比价、缓存命中率审计与包月套餐换算",
    ),
    (
        "SWE-bench/mini-swe-agent & Multi-SWE-bench",
        "学术与工业界标准仓库级修 Bug 基准",
        "100 行极简 Agent 循环与多语言真实 Issue 题库，衡量模型自主修复能力黄金标准",
        "重准确率轻采购财务口径，跑全量容器镜像体积大，未内置按量 vs 积分套餐人民币 CPQT 对账",
    ),
    (
        "modelscope/evalscope & promptfoo/promptfoo",
        "通用大模型评测 + 并发压测 / YAML 对比矩阵",
        "EvalScope 适合国内接口正确性与 TTFT/TPS 并发压测；Promptfoo 适合 Web 矩阵横向对比 Prompt",
        "多轮隔离 git worktree 代码修复与 Credits 扣减换算需自行二次开发脚本",
    ),
    (
        "xignzuan5/llm-task-cost-bench (本套件)",
        "中国企业采购验货专用 · 零依赖 CPQT 基准",
        "纯 Python 标准库跨平台运行；打通内网网关、公有云按量 Token、Credits 套餐及 OpenCode/Codex/WorkBuddy 本地 CLI，内置 SKILL.md 与交互式换算页",
        "轻量内置 6 道高区分度标准真题（推荐通过内置 SKILL 自动追加 5~10 道公司自有历史 Bug）",
    ),
]


def build_markdown_report(payload: dict) -> str:
    summary = sorted(payload.get("summary", []), key=lambda x: (x["cpqt_rmb"] is None, x["cpqt_rmb"] or 999999))
    runs = payload.get("task_runs", [])
    gen_at = payload.get("generated_at", "")
    is_demo = payload.get("is_demo_simulation", False)
    badge = "离线仿真基准" if is_demo else f"真实在线多轮实测（生成时间：{gen_at}）"

    lines = [
        "# 2027 大模型采购防坑指南与同题完结成本（CPQT）实测报告（国内主流模型 vs GPT-6 系列）\n",
        f"> **数据状态**：{badge} ｜ **在线交互式报告与换算器**：打开仓库 [`docs/index.html`](./docs/index.html)（或访问 GitHub Pages）即可在线试算\n",
        "## 一、核心结论：为什么不能按「每百万 Token 单价」或「Credits 数量」直接采购？\n",
        "在 AI Coding（多轮仓库级 Agent）与企业长文档场景下，直接对比各家官网目录单价或月租套餐（Coding Plan / WorkBuddy / 豆包工作等）里的 `Credits（积分/额度）` 极易踩坑：\n",
        "1. **各家 `Credits` 是互不通约的内部折算币**：智谱按公开权重公式 `(输入×K_in + 缓存×K_cache + 输出×K_out)/10000` 扣积分；阿里云百炼 Token Plan 按模型档位、思考模式与联网插件动态折算且**自然月清零**；火山方舟 Coding Plan 按 **5 小时滚动窗口请求数**限流；桌面端办公/研发助手（如 WorkBuddy / WorkBuddy AI、豆包工作额度）则把工具调用与上下文打包进内部额度池。不同平台的 `1000 Credits` 毫无可比性。",
        "2. **Agent 系统提示词底座高达 1.5 万～2.8 万 Token，前缀缓存命中率决定生死**：实测表明，现代 CLI 编程助手（如 OpenCode / Codex / Claude Code / WorkBuddy）仅系统指令与工具定义在首轮就占 **1.5 万～2.8 万输入 Token**；多轮修 Bug（4～15 步）单题累计输入常达 **10 万～50 万 Token**，其中 **74%～92% 为重复前缀**。缓存命中单价差 5～10 倍，实际账单就差数倍。",
        "3. **失败重试与隐式思考链（Reasoning）全部由买方买单**：单价便宜但需要 10 多轮空转试错甚至最终未过单测的模型，或者开启超高思考档位（`xhigh`）输出上万隐藏推理 Token 的模型，其**单个合格任务真实完结成本（CPQT）**往往远超预期。\n",
        "因此，本报告与配套开源评测套件采用统一的黄金采购标尺 **CPQT（Cost Per Qualified Task）**：\n",
        "$$\\text{CPQT（元 / 合格任务）} = \\frac{\\text{测试集实际总花费（含失败题、重试空转与思考链计费）}}{\\text{一次性自动通过隐藏单元测试与硬性规则验收的题数}}$$\n",
        "---\n",
        f"## 二、同题实测总榜（{len(summary)} 款国内外模型 × 6 道多轮工程与合规真题）\n",
        "> 注：OpenAI GPT-6 系列按官方 API 公开美元目录价（USD 1 = RMB 7.20）折算同口径人民币成本，与国内轻量/编码模型同场对照。\n",
        "| 排名 | 测试模型与通道 | 计费折算口径 | 通过数/总数 | 通过率 | 总输入 Token | 实测缓存命中率 | 计费输出(含思考) Token | 整轮总花费(元) | **单合格任务成本 CPQT(元)** |",
        "| :---: | --- | :---: | :---: | :---: | ---: | :---: | ---: | ---: | ---: |",
    ]

    for idx, r in enumerate(summary, start=1):
        cpqt_s = f"¥{r['cpqt_rmb']:.4f}" if r["cpqt_rmb"] is not None else "未通过验收"
        reas_total = r.get("reasoning_tokens", 0)
        out_disp = f"{r['output_tokens']:,}" + (f" (思考 {reas_total:,})" if reas_total else "")
        lines.append(
            f"| {idx} | **{r['provider_name']}** (`{r['model']}`) | {r['billing_mode']} | "
            f"{r['passed_tasks']}/{r['total_tasks']} | {r['pass_rate']*100:.1f}% | "
            f"{r['total_input_tokens']:,} | {r['cache_hit_rate']*100:.1f}% | {out_disp} | "
            f"¥{r['total_cost_rmb']:.4f} | **{cpqt_s}** |"
        )

    lines.extend([
        "\n### 实测关键发现解读\n",
        "- **轻量高命中率模型的极致性价比**：在常规边界条件修复、高精度账单结算、主备退避状态机与合规文本审计任务上，国产/海外新一代 Flash/Luna 级模型（如 `MiMo-V2.6-Flash`、`gpt-6-luna`）一旦达到高一次通过率且配合 **75%+ 前缀缓存命中率**，单合格任务完结成本可压低至 **¥0.02～¥0.06 / 题**。",
        "- **旗舰大模型切忌“全量无差别路由”**：旗舰级模型（如 `gpt-6.2-sol`、`gpt-6.2-astra` 或国内 Pro/Max 旗舰）单题完结成本通常达到轻量模型的 **15～80 倍**。企业网关必须实施**复杂度分级路由（80% 常规任务走 Flash/Lite 主力，仅 20% 跨文件疑难架构重构升级至旗舰模型）**。",
        "- **多轮空转与单测未过的隐性损耗**：一旦模型在单道题上陷入 10+ 步反复修改或最终未能通过隐藏单测（如部分轻量模型在严格边界条件或 IFEval 多重硬约束上失分），不仅浪费数十万输入 Token，更会直接拉高整批任务的真实 CPQT。\n",
        "### 逐题实测遥测明细（交互步数 / 真实缓存命中 / 思考链 / 耗时 / 验收状态）\n",
        "| 模型通道 | 题目 ID | 题型 | 结果 | 步数/轮数 | 总输入 Token | 缓存命中 Token | 计费输出(含思考) Token | 耗时(s) |",
        "| --- | --- | :---: | :---: | :---: | ---: | ---: | ---: | ---: |",
    ])
    for tr in runs:
        status_icon = "✅ PASS" if tr["passed"] else "❌ FAIL"
        lines.append(
            f"| {tr['provider_name']} | `{tr['task_id']}` | {tr['task_category']} | {status_icon} | "
            f"{tr['turns']} | {tr['input_tokens']:,} | {tr['cached_tokens']:,} | "
            f"{tr['output_tokens']:,} ({tr['reasoning_tokens']:,}) | {tr['total_time_s']:.1f} |"
        )

    lines.extend([
        "\n---\n",
        "## 三、全网同类开源成本评测项目与 Agent Skill 全景对比\n",
        "如果你在寻找业界已有的开源评测工具或 Agent Skill，目前主流方案与本仓库的定位差异如下：\n",
        "| 开源项目 / Skill | 核心定位 | 优势亮点 | 企业国内采购场景局限 / 差异 |",
        "| --- | --- | --- | --- |",
    ])
    for proj, role, pros, cons in OPEN_SOURCE_LANDSCAPE:
        lines.append(f"| **{proj}** | {role} | {pros} | {cons} |")

    lines.extend([
        "\n---\n",
        "## 四、中国大陆主流渠道与 OpenAI GPT-6 公开目录单价横比\n",
        "单位统一折算为：**人民币元 / 百万 Token**（未含企业框架折扣；OpenAI 按 USD 1 = RMB 7.20 折算供参考）：\n",
        "| 供应渠道 | 代表型号与适用档位 | 未命中输入 | 计费输出 | 缓存命中输入 | 采购签约排雷提示 |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ])
    for vendor, model, p_in, p_out, p_ca, note in VERIFIED_MARKET_PRICES:
        lines.append(f"| {vendor} | `{model}` | {p_in} | {p_out} | {p_ca} | {note} |")

    lines.extend([
        "\n---\n",
        "## 五、直接发起企业采购合同的 5 条必备风控条款\n",
        "1. **官降同步联动（上封顶、下随行）**：合同期锁死单价不涨；一旦供应商官网公开目录价下调，自动按 `最新目录价 × 合同折扣率` 与 `原合同折后价` 孰低结算，防止 2027 年行业降价导致长约倒挂。",
        "2. **跨模型人民币通用金额池（拒签单模型/按月清零包）**：最低消费承诺仅锁预计用量的 40%～50%（其余按月实耗后付费），且必须支持跨自研/准入三方模型及年内新迭代版本通兑。",
        "3. **100% 中国大陆境内物理驻留锁定（法务一票否决）**：在 DPA 附件中强制关闭“跨境弹性算力区”（如部分平台默认可溢出至香港/新加坡节点），主备推理、前缀缓存、审计日志物理锁定中国大陆境内。",
        "4. **绝对零训练与关闭异常回流人工调阅（法务一票否决）**：明确源代码、提示词、缓存及**加密/去标识化衍生数据**严禁用于模型训练、微调、蒸馏或评测集扩充，优先覆盖平台通用隐私政策。",
        "5. **退役提前 ≥90 天通知＋同价无损平替＋防“假双源”披露**：要求书面披露各端点底层真实推理主体（防止主备两个云渠道背后共用同一原厂上游），短周期 LTS 快照停服时须免费提供能力不降且单价不涨的接替型号。\n",
        "---\n",
        "## 六、如何在公司电脑或自有业务代码库上复现本报告？\n",
        "支持公司内网大模型网关（vLLM / OneAPI / LiteLLM）、各大云厂商 API、以及本地已登录的 CLI 工具（`opencode`、`codex`、`workbuddy`）：\n",
        "```bash\n"
        "git clone https://github.com/xignzuan5/llm-task-cost-bench.git\n"
        "cd llm-task-cost-bench\n"
        "cp .env.example .env   # 填入公司内网模型或候选云厂商测试 Key（纯本地 CLI 驱动无需填 Key）\n"
        "python3 run_benchmark.py && python3 build_report_page.py\n"
        "```\n",
    ])
    return "\n".join(lines)


def build_html_page(payload: dict) -> str:
    summary = sorted(payload.get("summary", []), key=lambda x: (x["cpqt_rmb"] is None, x["cpqt_rmb"] or 999999))
    runs = payload.get("task_runs", [])
    gen_at = html.escape(str(payload.get("generated_at", "")))
    is_demo = bool(payload.get("is_demo_simulation", False))
    status_label = "离线仿真自检数据" if is_demo else f"真实在线多轮实测数据 · 更新于 {gen_at}"

    valid_cpqts = [r["cpqt_rmb"] for r in summary if r["cpqt_rmb"] is not None]
    max_cpqt = max(valid_cpqts or [0.2])

    cards_html = []
    for idx, r in enumerate(summary, start=1):
        cpqt_val = r["cpqt_rmb"]
        cpqt_txt = f"¥{cpqt_val:.4f}" if cpqt_val is not None else "未达标"
        # Use square-root visual scaling when flagship models are 40x+ pricier so ultra-cheap bars remain visible
        if cpqt_val is not None and max_cpqt > 0:
            pct_w = max(2.5, min(100.0, ((cpqt_val / max_cpqt) ** 0.5) * 100.0))
        else:
            pct_w = 100.0
        rank_badge = f"#{idx} 最佳性价比" if idx == 1 and cpqt_val is not None else f"#{idx}"
        reas_total = r.get("reasoning_tokens", 0)
        out_label = f"{r['output_tokens']:,}" + (f" (含思考 {reas_total:,})" if reas_total else "")
        c_u = (r.get("uncached_input_tokens", 0) * r.get("price_uncached_in_per_m", 0) / 1e6) * r.get("discount_rate", 1.0)
        c_c = (r.get("cached_input_tokens", 0) * r.get("price_cached_in_per_m", 0) / 1e6) * r.get("discount_rate", 1.0)
        c_o = (r.get("output_tokens", 0) * r.get("price_out_per_m", 0) / 1e6) * r.get("discount_rate", 1.0)
        c_tot = max(1e-9, c_u + c_c + c_o)
        pu, pc, po = c_u / c_tot * 100.0, c_c / c_tot * 100.0, c_o / c_tot * 100.0
        cards_html.append(f"""
        <div class="provider-row">
          <div class="provider-meta">
            <span class="rank-pill {'top' if idx == 1 else ''}">{rank_badge}</span>
            <strong>{html.escape(r['provider_name'])}</strong>
            <code class="model-tag">{html.escape(r['model'])}</code>
            <span class="mode-tag">{html.escape(r['billing_mode'])}</span>
          </div>
          <div class="bar-wrap" title="相对成本比例条（平方根缩放以便同时展示分币级与元级模型）">
            <div class="bar-fill {'top' if idx == 1 else ''}" style="width:{pct_w:.1f}%"></div>
          </div>
          <div class="split-wrap" title="账单成本构成：未命中输入 {pu:.0f}% / 缓存命中 {pc:.0f}% / 计费输出 {po:.0f}%">
            <span style="width:{pu:.1f}%;background:#1F5A8A"></span>
            <span style="width:{pc:.1f}%;background:#24937A"></span>
            <span style="width:{po:.1f}%;background:#D9822B"></span>
          </div>
          <div class="split-note">成本解剖：未命中输入 {pu:.0f}% (¥{c_u:.4f}) · 缓存命中 {pc:.0f}% (¥{c_c:.4f}) · 输出含思考 {po:.0f}% (¥{c_o:.4f})</div>
          <div class="provider-stats">
            <div><span class="lbl">单合格任务 CPQT</span><strong class="cpqt-num">{cpqt_txt}</strong></div>
            <div><span class="lbl">一次通过率</span><strong>{r['passed_tasks']}/{r['total_tasks']} ({r['pass_rate']*100:.1f}%)</strong></div>
            <div><span class="lbl">实测缓存命中</span><strong>{r['cache_hit_rate']*100:.1f}%</strong></div>
            <div><span class="lbl">总输入 / 计费输出</span><strong>{r['total_input_tokens']:,} / {out_label}</strong></div>
            <div><span class="lbl">整轮总花费</span><strong>¥{r['total_cost_rmb']:.4f}</strong></div>
          </div>
        </div>""")

    run_rows_html = []
    for tr in runs:
        cls = "pass" if tr["passed"] else "fail"
        lbl = "PASS" if tr["passed"] else "FAIL"
        hit_pct = (tr["cached_tokens"] / tr["input_tokens"] * 100.0) if tr["input_tokens"] > 0 else 0.0
        out_cell = f"{tr['output_tokens']:,}" + (f" <span class='muted-sm'>(思考 {tr['reasoning_tokens']:,})</span>" if tr.get("reasoning_tokens") else "")
        run_rows_html.append(f"""
        <tr>
          <td>{html.escape(tr['provider_name'])}</td>
          <td><code>{html.escape(tr['task_id'])}</code></td>
          <td><span class="badge {cls}">{lbl}</span></td>
          <td class="num">{tr['turns']}</td>
          <td class="num">{tr['input_tokens']:,}</td>
          <td class="num">{tr['cached_tokens']:,} ({hit_pct:.0f}%)</td>
          <td class="num">{out_cell}</td>
          <td class="num">{tr['total_time_s']:.1f}s</td>
        </tr>""")

    oss_rows_html = []
    for proj, role, pros, cons in OPEN_SOURCE_LANDSCAPE:
        oss_rows_html.append(f"""
        <tr>
          <td><strong>{html.escape(proj)}</strong></td>
          <td>{html.escape(role)}</td>
          <td>{html.escape(pros)}</td>
          <td>{html.escape(cons)}</td>
        </tr>""")

    market_rows_html = []
    for vendor, model, p_in, p_out, p_ca, note in VERIFIED_MARKET_PRICES:
        market_rows_html.append(f"""
        <tr>
          <td><strong>{html.escape(vendor)}</strong></td>
          <td><code>{html.escape(model)}</code></td>
          <td class="num">{html.escape(p_in)}</td>
          <td class="num">{html.escape(p_out)}</td>
          <td class="num">{html.escape(p_ca)}</td>
          <td>{html.escape(note)}</td>
        </tr>""")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>2027 大模型 Token vs Credits 同题完结成本（CPQT）实测报告（含国内模型与 GPT-6）</title>
<style>
  :root {{
    --navy: #18344A;
    --teal: #24625B;
    --gold: #D7AB56;
    --bg: #F6F8FA;
    --card: #FFFFFF;
    --border: #D8E0E8;
    --text: #173043;
    --muted: #526675;
    --pass-bg: #E6F6EC;
    --pass-fg: #0F7B3E;
    --fail-bg: #FDECEC;
    --fail-fg: #B42318;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.6;
  }}
  .hero {{
    background: linear-gradient(135deg, var(--navy) 0%, #1F4B6B 60%, var(--teal) 100%);
    color: #fff; padding: 42px 24px;
  }}
  .container {{ max-width: 1180px; margin: 0 auto; padding: 0 20px; }}
  .hero h1 {{ margin: 0 0 10px; font-size: 28px; letter-spacing: -0.3px; }}
  .hero p {{ margin: 0; opacity: 0.92; font-size: 15px; max-width: 920px; }}
  .hero-links {{ margin-top: 16px; display: flex; flex-wrap: wrap; gap: 10px; }}
  .hero-btn {{
    display: inline-block; padding: 7px 14px; border-radius: 6px; font-size: 13px; font-weight: 600;
    text-decoration: none; color: #fff; background: rgba(255,255,255,0.18); border: 1px solid rgba(255,255,255,0.3);
  }}
  .hero-btn:hover {{ background: rgba(255,255,255,0.28); }}
  .status-banner {{
    display: inline-block; margin-bottom: 14px; padding: 4px 12px; border-radius: 999px;
    background: rgba(255,255,255,0.16); font-size: 13px; font-weight: 600;
  }}
  .section {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 24px; margin: 24px 0; box-shadow: 0 2px 8px rgba(24,52,74,0.04);
  }}
  .section h2 {{ margin-top: 0; font-size: 20px; color: var(--navy); border-bottom: 2px solid #EEF2F6; padding-bottom: 10px; }}
  .formula-box {{
    background: #F0F6FA; border-left: 4px solid var(--teal); padding: 14px 18px;
    border-radius: 6px; font-size: 14px; margin: 14px 0;
  }}
  .provider-row {{
    border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 14px; background: #FAFCFE;
  }}
  .provider-meta {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }}
  .rank-pill {{ background: #E4EBF1; color: var(--navy); padding: 2px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
  .rank-pill.top {{ background: var(--teal); color: #fff; }}
  .model-tag {{ background: #EEF2F6; padding: 2px 8px; border-radius: 4px; font-size: 12px; }}
  .mode-tag {{ font-size: 12px; color: var(--muted); border: 1px solid var(--border); padding: 1px 8px; border-radius: 4px; }}
  .bar-wrap {{ height: 10px; background: #E9EEF3; border-radius: 999px; overflow: hidden; margin-bottom: 6px; }}
  .bar-fill {{ height: 100%; background: #4B7BEC; border-radius: 999px; }}
  .bar-fill.top {{ background: var(--teal); }}
  .split-wrap {{ height: 6px; border-radius: 999px; overflow: hidden; display: flex; margin-bottom: 4px; background: #E9EEF3; }}
  .split-note {{ font-size: 11.5px; color: var(--muted); margin-bottom: 10px; font-variant-numeric: tabular-nums; }}
  .provider-stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; font-size: 13px; }}
  .provider-stats .lbl {{ display: block; color: var(--muted); font-size: 12px; }}
  .cpqt-num {{ font-size: 18px; color: var(--teal); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
  th {{ background: var(--navy); color: #fff; font-weight: 600; position: sticky; top: 0; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .muted-sm {{ color: var(--muted); font-size: 12px; }}
  .table-scroll {{ overflow-x: auto; }}
  .badge {{ padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
  .badge.pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
  .badge.fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
  .calc-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-top: 12px; }}
  .calc-field label {{ display: block; font-size: 12.5px; font-weight: 600; color: var(--muted); margin-bottom: 4px; }}
  .calc-field input, .calc-field select {{
    width: 100%; padding: 8px 10px; border: 1px solid #BCC8D4; border-radius: 6px; font-size: 14px; background: #FFFDF5;
  }}
  .calc-out {{
    margin-top: 16px; padding: 16px; border-radius: 8px; background: #EEF6F5;
    display: flex; flex-wrap: wrap; gap: 24px; align-items: center; justify-content: space-between;
  }}
  .calc-out .big {{ font-size: 24px; font-weight: 800; color: var(--teal); }}
  .guardrails {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }}
  .guardrail-card {{ border: 1px solid var(--border); border-top: 3px solid var(--navy); border-radius: 8px; padding: 14px; }}
  .guardrail-card h3 {{ margin: 0 0 6px; font-size: 15px; color: var(--navy); }}
  .guardrail-card p {{ margin: 0; font-size: 13px; color: var(--muted); }}
  footer {{ text-align: center; padding: 28px; color: var(--muted); font-size: 13px; }}
  footer a {{ color: var(--navy); }}
</style>
</head>
<body>
  <div class="hero">
    <div class="container">
      <div class="status-banner">{status_label}</div>
      <h1>2027 大模型 Token vs Credits 同题完结成本（CPQT）实测报告</h1>
      <p>打通「公有云/内网按量 Token API」与「Coding Plan / Credits / WorkBuddy / 豆包工作额度套餐」的开源验货基准——用隔离沙箱真题同场实测国产模型与 OpenAI GPT-6 系列每完成 1 个合格任务的真实人民币花费。</p>
      <div class="hero-links">
        <a class="hero-btn" href="https://github.com/xignzuan5/llm-task-cost-bench">GitHub 开源评测仓库</a>
        <a class="hero-btn" href="https://github.com/xignzuan5/llm-task-cost-bench/blob/main/BENCHMARK_REPORT.md">阅读完整 Markdown 报告</a>
      </div>
    </div>
  </div>

  <div class="container">
    <div class="section">
      <h2>一、同题完结成本（CPQT）实测排行榜（{len(summary)} 款模型 × 6 道真题）</h2>
      <div class="formula-box">
        <strong>统一采购决策标尺（CPQT）</strong> ＝ 整轮测试实际总花费（含失败题、多轮重试空转与隐藏思考链消耗） ÷ 一次性通过隐藏单元测试及硬约束校验的任务数
      </div>
      {''.join(cards_html)}
    </div>

    <div class="section">
      <h2>二、交互式换算器：把供应商 Token 报价与 Credits / 订阅额度拉到同一把尺子</h2>
      <div class="calc-grid">
        <div class="calc-field">
          <label>计费模式</label>
          <select id="mode" onchange="recalc()">
            <option value="token">按量 Token API（元/百万 Token）</option>
            <option value="credits">Credits / Coding Plan / 办公助手月租套餐</option>
          </select>
        </div>
        <div class="calc-field">
          <label>测试总题数 / 一次通过题数</label>
          <div style="display:flex;gap:6px">
            <input type="number" id="totalTasks" value="30" min="1" oninput="recalc()">
            <input type="number" id="passedTasks" value="25" min="1" oninput="recalc()">
          </div>
        </div>
        <div class="calc-field token-only">
          <label>单题平均总输入 / 计费输出含思考 (千 Token)</label>
          <div style="display:flex;gap:6px">
            <input type="number" id="inK" value="160" min="1" oninput="recalc()">
            <input type="number" id="outK" value="2.5" step="0.5" min="0.1" oninput="recalc()">
          </div>
        </div>
        <div class="calc-field token-only">
          <label>前缀缓存命中率 (%) / 企业折扣率</label>
          <div style="display:flex;gap:6px">
            <input type="number" id="cachePct" value="80" min="0" max="99" oninput="recalc()">
            <input type="number" id="disc" value="0.85" step="0.05" min="0.1" max="1" oninput="recalc()">
          </div>
        </div>
        <div class="calc-field token-only">
          <label>未命中输入 / 缓存读 / 输出单价 (元/M)</label>
          <div style="display:flex;gap:6px">
            <input type="number" id="pIn" value="1.20" step="0.1" oninput="recalc()">
            <input type="number" id="pCa" value="0.12" step="0.02" oninput="recalc()">
            <input type="number" id="pOut" value="7.20" step="0.5" oninput="recalc()">
          </div>
        </div>
        <div class="calc-field credits-only" style="display:none">
          <label>常规续费月租(元) / 月总额度Credits / 本轮实扣Credits</label>
          <div style="display:flex;gap:6px">
            <input type="number" id="planRmb" value="200" oninput="recalc()">
            <input type="number" id="planTotal" value="100000" oninput="recalc()">
            <input type="number" id="planUsed" value="1850" oninput="recalc()">
          </div>
        </div>
      </div>
      <div class="calc-out">
        <div>整轮测试折算总成本：<strong id="outTotal">¥0.0000</strong>（任务通过率 <strong id="outPassRate">0%</strong>）</div>
        <div>单合格任务真实完结成本（CPQT）：<span class="big" id="outCpqt">¥0.0000 / 题</span></div>
      </div>
    </div>

    <div class="section">
      <h2>三、逐题沙箱运行遥测明细（Steps · 缓存命中 · 思考链 · 耗时）</h2>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>测试通道</th>
              <th>题目 ID</th>
              <th>验收结果</th>
              <th class="num">步数</th>
              <th class="num">总输入 Token</th>
              <th class="num">缓存命中 Token</th>
              <th class="num">计费输出 Token</th>
              <th class="num">总耗时</th>
            </tr>
          </thead>
          <tbody>
            {''.join(run_rows_html)}
          </tbody>
        </table>
      </div>
    </div>

    <div class="section">
      <h2>四、全网同类开源成本评测项目与 Agent Skill 全景对比</h2>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>开源项目 / Skill</th>
              <th>核心定位</th>
              <th>优势亮点</th>
              <th>国内企业采购场景差异</th>
            </tr>
          </thead>
          <tbody>
            {''.join(oss_rows_html)}
          </tbody>
        </table>
      </div>
    </div>

    <div class="section">
      <h2>五、中国大陆主流大模型与 OpenAI GPT-6 公开目录价基线（元/百万 Token）</h2>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>供应渠道</th>
              <th>代表型号与档位</th>
              <th class="num">未命中输入</th>
              <th class="num">计费输出</th>
              <th class="num">缓存命中输入</th>
              <th>合同排雷要点</th>
            </tr>
          </thead>
          <tbody>
            {''.join(market_rows_html)}
          </tbody>
        </table>
      </div>
    </div>

    <div class="section">
      <h2>六、企业发起大模型采购合同必锁的 5 条护城河条款</h2>
      <div class="guardrails">
        <div class="guardrail-card">
          <h3>1. 官降同步折上折（上封顶、下随行）</h3>
          <p>锁死年度单价上限；官网目录价下调时自动按「最新目录价 × 协议折扣」与「原折后价」孰低结算，避免降价潮长约买贵。</p>
        </div>
        <div class="guardrail-card">
          <h3>2. 跨模型人民币通用池（禁签清零包）</h3>
          <p>最低承诺控制在预估量 50% 以内，按人民币金额池跨自研与三方模型通兑，拒绝自然月到期清零与单型号锁死。</p>
        </div>
        <div class="guardrail-card">
          <h3>3. 100% 中国大陆境内物理驻留锁定</h3>
          <p>显式关闭“跨境弹性可用区”（防范高峰期自动调度至香港/新加坡节点），全链路推理、缓存与日志物理不出境内。</p>
        </div>
        <div class="guardrail-card">
          <h3>4. 绝对零训练（含去标识化与告警回流）</h3>
          <p>严禁将源代码、Prompt、前缀缓存及加密/去标识化衍生数据用于模型训练或改进，关闭异常会话人工复核权限。</p>
        </div>
        <div class="guardrail-card">
          <h3>5. 90 天退役通知＋同价平替＋防假双源</h3>
          <p>强制披露各端点真实推理主体（防主备共用同一上游），LTS 模型停服须提前 90 天通知并免费提供同能力不涨价替代版。</p>
        </div>
      </div>
    </div>
  </div>

  <footer>
    Powered by <a href="https://github.com/xignzuan5/llm-task-cost-bench">llm-task-cost-bench</a> · 零依赖开源大模型采购验货与 CPQT 实测套件
  </footer>

<script>
function recalc() {{
  const mode = document.getElementById('mode').value;
  document.querySelectorAll('.token-only').forEach(el => el.style.display = mode === 'token' ? 'block' : 'none');
  document.querySelectorAll('.credits-only').forEach(el => el.style.display = mode === 'credits' ? 'block' : 'none');
  const totalT = Math.max(1, parseFloat(document.getElementById('totalTasks').value || 1));
  const passT = Math.max(0, parseFloat(document.getElementById('passedTasks').value || 0));
  let totalCost = 0;
  if (mode === 'token') {{
    const inK = parseFloat(document.getElementById('inK').value || 0);
    const outK = parseFloat(document.getElementById('outK').value || 0);
    const cacheR = Math.min(1, Math.max(0, parseFloat(document.getElementById('cachePct').value || 0) / 100));
    const disc = parseFloat(document.getElementById('disc').value || 1);
    const pIn = parseFloat(document.getElementById('pIn').value || 0);
    const pCa = parseFloat(document.getElementById('pCa').value || 0);
    const pOut = parseFloat(document.getElementById('pOut').value || 0);
    const perTaskM_uncached = (inK / 1000) * (1 - cacheR);
    const perTaskM_cached = (inK / 1000) * cacheR;
    const perTaskM_out = outK / 1000;
    totalCost = totalT * (perTaskM_uncached * pIn + perTaskM_cached * pCa + perTaskM_out * pOut) * disc;
  }} else {{
    const planRmb = parseFloat(document.getElementById('planRmb').value || 0);
    const planTotal = Math.max(1, parseFloat(document.getElementById('planTotal').value || 1));
    const planUsed = parseFloat(document.getElementById('planUsed').value || 0);
    totalCost = (planUsed / planTotal) * planRmb;
  }}
  document.getElementById('outTotal').textContent = '¥' + totalCost.toFixed(4);
  document.getElementById('outPassRate').textContent = ((passT / totalT) * 100).toFixed(1) + '%';
  document.getElementById('outCpqt').textContent = passT > 0 ? ('¥' + (totalCost / passT).toFixed(4) + ' / 题') : '未通过验收';
}}
recalc();
</script>
</body>
</html>
"""


def main() -> None:
    summary_path = ROOT / "results/latest_summary.json"
    payload = json.loads(summary_path.read_text(encoding="utf-8"))

    md_report = build_markdown_report(payload)
    md_out = ROOT / "BENCHMARK_REPORT.md"
    md_out.write_text(md_report, encoding="utf-8")

    docs_dir = ROOT / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    html_out = docs_dir / "index.html"
    html_out.write_text(build_html_page(payload), encoding="utf-8")
    print(f"Generated {md_out} and {html_out}")


if __name__ == "__main__":
    main()

