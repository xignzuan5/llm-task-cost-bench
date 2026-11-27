# 2027 大模型采购防坑指南与同题完结成本（CPQT）实测报告（国内主流模型 vs GPT-6 系列）

> [!WARNING]
> **数据校验中，暂勿用于采购定标：2026-11-26 版的计量、验收判分和部分单价依据（免费通道按假设单价折算）正在复核修正，修正后的结果会替换本页。**

> **数据状态**：真实在线多轮实测（生成时间：2026-11-26T22:57:16） ｜ **在线交互式报告与换算器**：打开仓库 [`docs/index.html`](./docs/index.html)（或访问 GitHub Pages）即可在线试算

## 一、核心结论：为什么不能按「每百万 Token 单价」或「Credits 数量」直接采购？

在 AI Coding（多轮仓库级 Agent）与企业长文档场景下，直接对比各家官网目录单价或月租套餐（Coding Plan / WorkBuddy / 豆包工作等）里的 `Credits（积分/额度）` 极易踩坑：

1. **各家 `Credits` 是互不通约的内部折算币**：智谱按公开权重公式 `(输入×K_in + 缓存×K_cache + 输出×K_out)/10000` 扣积分；阿里云百炼 Token Plan 按模型档位、思考模式与联网插件动态折算且**自然月清零**；火山方舟 Coding Plan 按 **5 小时滚动窗口请求数**限流；桌面端办公/研发助手（如 WorkBuddy / WorkBuddy AI、豆包工作额度）则把工具调用与上下文打包进内部额度池。不同平台的 `1000 Credits` 毫无可比性。
2. **Agent 系统提示词底座高达 1.5 万～2.8 万 Token，前缀缓存命中率决定生死**：实测表明，现代 CLI 编程助手（如 OpenCode / Codex / Claude Code / WorkBuddy）仅系统指令与工具定义在首轮就占 **1.5 万～2.8 万输入 Token**；多轮修 Bug（4～15 步）单题累计输入常达 **10 万～50 万 Token**，其中 **74%～92% 为重复前缀**。缓存命中单价差 5～10 倍，实际账单就差数倍。
3. **失败重试与隐式思考链（Reasoning）全部由买方买单**：单价便宜但需要 10 多轮空转试错甚至最终未过单测的模型，或者开启超高思考档位（`xhigh`）输出上万隐藏推理 Token 的模型，其**单个合格任务真实完结成本（CPQT）**往往远超预期。

因此，本报告与配套开源评测套件采用统一的黄金采购标尺 **CPQT（Cost Per Qualified Task）**：

$$\text{CPQT（元 / 合格任务）} = \frac{\text{测试集实际总花费（含失败题、重试空转与思考链计费）}}{\text{一次性自动通过隐藏单元测试与硬性规则验收的题数}}$$

---

## 二、同题实测总榜（6 款国内外模型 × 6 道多轮工程与合规真题）

> 注：OpenAI GPT-6 系列按官方 API 公开美元目录价（USD 1 = RMB 7.20）折算同口径人民币成本，与国内轻量/编码模型同场对照。

| 排名 | 测试模型与通道 | 计费折算口径 | 通过数/总数 | 通过率 | 总输入 Token | 实测缓存命中率 | 计费输出(含思考) Token | 整轮总花费(元) | **单合格任务成本 CPQT(元)** |
| :---: | --- | :---: | :---: | :---: | ---: | :---: | ---: | ---: | ---: |
| 1 | **OpenAI GPT-6-Luna (实测·按官方USD折算)** (`gpt-6-luna`) | 按量Token | 6/6 | 100.0% | 692,466 | 79.9% | 5,843 (思考 769) | ¥0.1612 | **¥0.0269** |
| 2 | **小米 MiMo-V2.6-Flash (实测·按官方单价折算)** (`opencode/mimo-v2.6-flash-free`) | 按量Token | 6/6 | 100.0% | 972,739 | 80.3% | 14,439 | ¥0.2193 | **¥0.0366** |
| 3 | **Nemotron-3.5-Lightning (实测·按高速轻量价折算)** (`opencode/nemotron-3.5-lightning-free`) | 按量Token | 5/6 | 83.3% | 2,040,020 | 84.0% | 45,004 (思考 29,358) | ¥0.6618 | **¥0.1324** |
| 4 | **OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算)** (`opencode/big-pickle`) | 按量Token | 6/6 | 100.0% | 943,142 | 74.1% | 10,178 (思考 6,473) | ¥0.8495 | **¥0.1416** |
| 5 | **OpenAI GPT-6.2-Sol (实测·按官方USD折算)** (`gpt-6.2-sol`) | 按量Token | 6/6 | 100.0% | 737,386 | 76.1% | 3,302 (思考 172) | ¥3.1813 | **¥0.5302** |
| 6 | **OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算)** (`gpt-6.2-astra`) | 按量Token | 6/6 | 100.0% | 580,394 | 83.7% | 2,690 | ¥7.6106 | **¥1.2684** |

### 实测关键发现解读

- **轻量高命中率模型的极致性价比**：在常规边界条件修复、高精度账单结算、主备退避状态机与合规文本审计任务上，国产/海外新一代 Flash/Luna 级模型（如 `MiMo-V2.6-Flash`、`gpt-6-luna`）一旦达到高一次通过率且配合 **75%+ 前缀缓存命中率**，单合格任务完结成本可压低至 **¥0.02～¥0.06 / 题**。
- **旗舰大模型切忌“全量无差别路由”**：旗舰级模型（如 `gpt-6.2-sol`、`gpt-6.2-astra` 或国内 Pro/Max 旗舰）单题完结成本通常达到轻量模型的 **15～80 倍**。企业网关必须实施**复杂度分级路由（80% 常规任务走 Flash/Lite 主力，仅 20% 跨文件疑难架构重构升级至旗舰模型）**。
- **多轮空转与单测未过的隐性损耗**：一旦模型在单道题上陷入 10+ 步反复修改或最终未能通过隐藏单测（如部分轻量模型在严格边界条件或 IFEval 多重硬约束上失分），不仅浪费数十万输入 Token，更会直接拉高整批任务的真实 CPQT。

### 逐题实测遥测明细（交互步数 / 真实缓存命中 / 思考链 / 耗时 / 验收状态）

| 模型通道 | 题目 ID | 题型 | 结果 | 步数/轮数 | 总输入 Token | 缓存命中 Token | 计费输出(含思考) Token | 耗时(s) |
| --- | --- | :---: | :---: | :---: | ---: | ---: | ---: | ---: |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 4 | 120,039 | 96,000 | 1,262 (0) | 32.1 |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 6 | 180,695 | 156,032 | 1,117 (0) | 31.5 |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 6 | 186,825 | 159,872 | 3,757 (0) | 82.4 |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `code-04-ndjson-sanitizer` | coding_agent | ✅ PASS | 11 | 365,641 | 335,616 | 5,306 (0) | 121.3 |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 91,643 | 25,856 | 662 (0) | 36.0 |
| 小米 MiMo-V2.6-Flash (实测·按官方单价折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 1 | 27,896 | 7,424 | 2,335 (0) | 40.2 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 7 | 206,567 | 174,848 | 1,444 (709) | 41.4 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 7 | 205,826 | 173,824 | 1,606 (744) | 35.0 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 6 | 176,059 | 144,384 | 1,963 (1,061) | 38.6 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `code-04-ndjson-sanitizer` | coding_agent | ✅ PASS | 8 | 239,404 | 205,824 | 3,405 (2,646) | 46.1 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 88,313 | 0 | 873 (685) | 35.2 |
| OpenCode Big-Pickle 编码模型 (实测·按旗舰编码价折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 1 | 26,973 | 0 | 887 (628) | 11.6 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 15 | 578,614 | 528,000 | 7,376 (3,275) | 91.1 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 9 | 309,996 | 268,224 | 3,083 (1,289) | 33.2 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 8 | 314,427 | 270,336 | 10,496 (7,306) | 65.5 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `code-04-ndjson-sanitizer` | coding_agent | ❌ FAIL | 10 | 361,510 | 316,800 | 5,029 (2,541) | 36.3 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 105,011 | 0 | 8,767 (8,536) | 67.4 |
| Nemotron-3.5-Lightning (实测·按高速轻量价折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 10 | 370,462 | 329,472 | 10,253 (6,411) | 56.3 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 3 | 116,646 | 86,144 | 870 (90) | 36.5 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 4 | 123,541 | 106,496 | 2,293 (160) | 60.5 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 5 | 168,570 | 152,832 | 1,062 (185) | 47.7 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `code-04-ndjson-sanitizer` | coding_agent | ✅ PASS | 3 | 121,580 | 92,160 | 1,010 (334) | 44.1 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 141,437 | 104,064 | 292 (0) | 44.2 |
| OpenAI GPT-6-Luna (实测·按官方USD折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 1 | 20,692 | 11,392 | 316 (0) | 17.9 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 6 | 165,145 | 142,720 | 668 (48) | 35.6 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 4 | 128,273 | 107,776 | 694 (22) | 33.6 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 5 | 102,014 | 54,656 | 606 (59) | 31.3 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `code-04-ndjson-sanitizer` | coding_agent | ✅ PASS | 4 | 133,925 | 111,360 | 638 (43) | 43.0 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 180,782 | 130,816 | 369 (0) | 42.1 |
| OpenAI GPT-6.2-Sol (实测·按官方USD折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 1 | 27,247 | 13,696 | 327 (0) | 17.9 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `code-01-sliding-window` | coding_agent | ✅ PASS | 4 | 101,190 | 88,832 | 555 (0) | 41.5 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `code-02-prefix-cache-ledger` | coding_agent | ✅ PASS | 4 | 101,858 | 89,472 | 608 (0) | 36.2 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `code-03-retry-failover` | coding_agent | ✅ PASS | 4 | 100,305 | 88,192 | 438 (0) | 35.3 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `code-04-ndjson-sanitizer` | coding_agent | ✅ PASS | 4 | 100,496 | 88,320 | 446 (0) | 34.7 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `office-01-longdoc-cache-dpa` | office_multiturn_cache | ✅ PASS | 3 | 153,797 | 117,504 | 343 (0) | 42.8 |
| OpenAI GPT-6.2-Astra 旗舰 (实测·按官方USD折算) | `office-02-ifeval-strict-brief` | office_ifeval | ✅ PASS | 1 | 22,748 | 13,696 | 300 (0) | 20.8 |

---

## 三、全网同类开源成本评测项目与 Agent Skill 全景对比

如果你在寻找业界已有的开源评测工具或 Agent Skill，目前主流方案与本仓库的定位差异如下：

| 开源项目 / Skill | 核心定位 | 优势亮点 | 企业国内采购场景局限 / 差异 |
| --- | --- | --- | --- |
| **aws-samples/sample-agent-cost-bench** | AWS 官方示例 · CLI 编程 Agent 成本基准 | 支持 Claude Code / Codex / Copilot / Kiro 在真实仓库跑 pytest，记录 USD 成本、Token/Credits 与通过率 | 仅面向海外美元体系且依赖较重（Docker 环境），不含国内 Credits/Coding Plan 包月积分折算与境内 DPA 合规题 |
| **TiesPetersen/SkillBenchmark & SkillsBench** | Agent Skill 上下文开销与收益评测 | 量化加载 SKILL.md 后对任务准确率的提升与系统提示词 Token 膨胀成本 | 聚焦单 Skill 增益对比，不提供跨云厂商采购比价、缓存命中率审计与包月套餐换算 |
| **SWE-bench/mini-swe-agent & Multi-SWE-bench** | 学术与工业界标准仓库级修 Bug 基准 | 100 行极简 Agent 循环与多语言真实 Issue 题库，衡量模型自主修复能力黄金标准 | 重准确率轻采购财务口径，跑全量容器镜像体积大，未内置按量 vs 积分套餐人民币 CPQT 对账 |
| **modelscope/evalscope & promptfoo/promptfoo** | 通用大模型评测 + 并发压测 / YAML 对比矩阵 | EvalScope 适合国内接口正确性与 TTFT/TPS 并发压测；Promptfoo 适合 Web 矩阵横向对比 Prompt | 多轮隔离 git worktree 代码修复与 Credits 扣减换算需自行二次开发脚本 |
| **xignzuan5/llm-task-cost-bench (本套件)** | 中国企业采购验货专用 · 零依赖 CPQT 基准 | 纯 Python 标准库跨平台运行；打通内网网关、公有云按量 Token、Credits 套餐及 OpenCode/Codex/WorkBuddy 本地 CLI，内置 SKILL.md 与交互式换算页 | 轻量内置 6 道高区分度标准真题（推荐通过内置 SKILL 自动追加 5~10 道公司自有历史 Bug） |

---

## 四、中国大陆主流渠道与 OpenAI GPT-6 公开目录单价横比

单位统一折算为：**人民币元 / 百万 Token**（未含企业框架折扣；OpenAI 按 USD 1 = RMB 7.20 折算供参考）：

| 供应渠道 | 代表型号与适用档位 | 未命中输入 | 计费输出 | 缓存命中输入 | 采购签约排雷提示 |
| --- | --- | ---: | ---: | ---: | --- |
| 阿里云百炼 | `qwen3.7-flash (≤32K)` | 0.20 | 0.80 | 0.04 | 北京；10-13后新模型须书面锁定仅内地推理 |
| 阿里云百炼 | `qwen3.6-flash (≤256K)` | 1.20 | 7.20 | 0.12 | 显式缓存写 1.50 元/M；Batch 文件半价 |
| 火山引擎方舟 | `doubao-seed-2-1-lite (≤1M)` | 0.80 | 2.70 | 0.16 | 商用须按专用条款 3.1 签书面授权 |
| 火山引擎方舟 | `doubao-seed-2-1-pro (≤1M)` | 6.00 | 30.00 | 1.20 | 复杂 Repo 级重构与长上下文主力 |
| 腾讯云 TokenHub | `hy4-flash (广州目录价)` | 0.50 | 2.00 | 0.02 | 缓存读极低；三方模型须确认真实推理方 |
| 腾讯云 TokenHub | `hy4 (广州目录价)` | 6.00 | 18.00 | 0.30 | 支持在线、批量与包月吞吐 |
| 深度求索 DeepSeek | `deepseek-flash (闲/忙分时)` | 1.00 / 2.00 | 4.00 / 8.00 | 0.02 / 0.04 | 11-11政策第7章默认去标识化可训练，禁训须签豁免 |
| 深度求索 DeepSeek | `deepseek-v4-pro (闲/忙分时)` | 4.50 / 9.00 | 13.50 / 27.00 | 0.15 / 0.30 | 工作日 09-12、14-18 为高峰价 |
| 智谱 BigModel | `GLM-5.3-Flash (1M)` | 0.80 | 2.80 | 0.23 | 与火山/腾讯/百度四渠道公开目录价拉平 |
| 智谱 BigModel | `GLM-5.3 (1M 旗舰)` | 8.00 | 28.00 | 2.00 | 独立自研底座，适合异构生产热备 |
| 快手万擎 | `KAT-Coder-Pro-V2.5` | 5.00 | 20.00 | 1.00 | 专精编码 Agent 模型 |
| 月之暗面 Kimi | `kimi-k3.1-pro` | 13.00 | 68.00 | 1.30 | 国内站未含税；API 明示不用于训练 |
| 小米 MiMo | `mimo-v2.6-pro` | 3.00 | 6.00 | 0.025 | 缓存读低至 0.025 元/M；套餐用独立 Key |
| 华为云 MaaS | `openPangu-2.0-Pro (<32K)` | 3.20 | 14.50 | 0.80 | 昇腾异构底座，明示境内处理且不训练 |
| OpenAI (国际对照) | `gpt-6-luna (按 USD 1=7.2 折算)` | 0.72 | 3.60 | 0.072 | 官方 $0.10 / $0.50 / $0.01；涉境内敏感数据须注意跨境合规 |
| OpenAI (国际对照) | `gpt-6.2-sol (按 USD 1=7.2 折算)` | 14.40 | 72.00 | 0.72 | 官方 $2.00 / $10.00 / $0.10；均衡编码主力 |
| OpenAI (国际对照) | `gpt-6.2-astra (按 USD 1=7.2 折算)` | 57.60 | 288.00 | 2.88 | 官方 $8.00 / $40.00 / $0.40；高难架构旗舰 |

---

## 五、直接发起企业采购合同的 5 条必备风控条款

1. **官降同步联动（上封顶、下随行）**：合同期锁死单价不涨；一旦供应商官网公开目录价下调，自动按 `最新目录价 × 合同折扣率` 与 `原合同折后价` 孰低结算，防止 2027 年行业降价导致长约倒挂。
2. **跨模型人民币通用金额池（拒签单模型/按月清零包）**：最低消费承诺仅锁预计用量的 40%～50%（其余按月实耗后付费），且必须支持跨自研/准入三方模型及年内新迭代版本通兑。
3. **100% 中国大陆境内物理驻留锁定（法务一票否决）**：在 DPA 附件中强制关闭“跨境弹性算力区”（如部分平台默认可溢出至香港/新加坡节点），主备推理、前缀缓存、审计日志物理锁定中国大陆境内。
4. **绝对零训练与关闭异常回流人工调阅（法务一票否决）**：明确源代码、提示词、缓存及**加密/去标识化衍生数据**严禁用于模型训练、微调、蒸馏或评测集扩充，优先覆盖平台通用隐私政策。
5. **退役提前 ≥90 天通知＋同价无损平替＋防“假双源”披露**：要求书面披露各端点底层真实推理主体（防止主备两个云渠道背后共用同一原厂上游），短周期 LTS 快照停服时须免费提供能力不降且单价不涨的接替型号。

---

## 六、如何在公司电脑或自有业务代码库上复现本报告？

支持公司内网大模型网关（vLLM / OneAPI / LiteLLM）、各大云厂商 API、以及本地已登录的 CLI 工具（`opencode`、`codex`、`workbuddy`）：

```bash
git clone https://github.com/xignzuan5/llm-task-cost-bench.git
cd llm-task-cost-bench
cp .env.example .env   # 填入公司内网模型或候选云厂商测试 Key（纯本地 CLI 驱动无需填 Key）
python3 run_benchmark.py && python3 build_report_page.py
```
