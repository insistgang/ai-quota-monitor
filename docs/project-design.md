# AI Quota Monitor：项目流程与设计说明

这个项目把多种 AI 产品互不相同的额度口径，归一化成一个适合个人日常决策的公开仪表盘。核心问题不是“抓到一个百分比”，而是保证这个数字来源明确、刷新时间可信、跨周计算不误导，并且查询本身不消耗模型额度。

## 1. 目标与原则

项目围绕五条原则设计：

1. **总额度优先**：主卡片展示供应商实际提供的主窗口已用和剩余比例（Kimi 为月额度，其余为周额度）；没有主窗口时显示未知。
2. **其他窗口独立展示**：5 小时窗、“当前时段”或模型窗口显示为子进度条，不混入每日主额度消耗。
3. **不发模型任务**：所有查询都是只读接口或无消耗状态探针（如 `agy /usage`），不发送提示词。
4. **宁可明确使用缓存，也不伪装实时**：采集失败时保留最后一份有效数字，但停止提醒并标明失败原因。
5. **公开内容最小化**：只发布经脱敏规则处理后的额度、账单和汇总；凭据、银行/实名、本地会话及详细日志不进入仓库。

## 2. 端到端数据流

```mermaid
flowchart LR
    A[launchd<br/>09:30–23:30 每小时] --> B[~/.local/bin/quota-publish]
    B --> C[publish_runtime.py]
    C --> D[quota_report.py]
    D --> S[Sub2API 服务器<br/>SSH 只读查询]
    D --> A1[本机 Antigravity CLI<br/>JSON 共享额度]
    D --> N1[finance.json<br/>预存与非AI续费/脱敏]
    S --> F[统一额度行]
    A1 --> F
    F --> G[quota-log.csv<br/>本地底账，不入 Git]
    F --> H[docs/index.html]
    F --> I[docs/history.html]
    N1 --> H
    N1 --> I
    N1 --> J[docs/subscriptions.html]
    H --> K[Git 提交与推送]
    I --> K
    J --> K
    K --> L[GitHub Pages]
```

定时入口安装在 `~/.local/bin`，是为了避开 macOS 对 Documents 目录中后台 Shell 脚本的 TCC 限制。它只负责调用仓库内唯一的 Python 发布器；手动执行 `publish.sh` 也进入同一个发布器，避免两套逻辑漂移。

## 3. 各数据源如何取数

| 数据源 | 方式 | 是否产生模型 token | 主要限制 |
|---|---|---:|---|
| Kimi for Coding | 直连官方 `coding/v1/usages`：本机 Kimi Code Bar / Kimi Code 凭据优先，其余账号用 Sub2API 保存的凭据在服务器侧查询 | 否 | 只有月额度与 5h 窗口；过期令牌跳过，不刷新凭据 |
| Codex（OpenAI 多账号） | 在服务器读取 Sub2API 当前凭据，GET 官方用量 | 否 | 不调用会触发模型探针或自动重置的管理路径 |
| MiniMax | 直连官方 `coding_plan/remains`（用 Sub2API 保存的官方 Key，主机限定官方域名） | 否 | 只取 `general` 额度池；缺少周窗口时不补 0% |
| Antigravity | 本机 Antigravity Manager 账号文件（`am refresh` 只读刷新），管理器不可用时回落到 `agy --print "/usage" --output-format json` | 否 | 同一个本机登录用户；按管理器／CLI 返回的模型组显示 |

具体权限、私有配置与只读查询边界见 [Sub2API 额度接入](sub2api-quota.md)。

Antigravity 不再经过 Sub2API，也不驱动终端界面。采集器只接受 [CLI 原生额度命令](https://antigravity.google/docs/cli/commands/usage/)的零回合、零 token 结构化结果，按实际窗口把剩余占比换算为已用百分比。CLI 报告的每个模型组单独成卡：Gemini 与 Claude / GPT-OSS 共享池有周窗和 5 小时窗，Gemini 4 Argon 是独立的周额度，不并入 Gemini 组。旧 Sub2API 分模型快照不与新口径相减。未返回或已过期的窗口不猜测，也不标为无限额。

豆包 DOM 等停用来源的历史记录仍由展示层过滤。豆包会员仍有效时，其订阅卡片会出现在订阅页并显示到期提醒，但不进入额度概览与每日消耗。

所有适配器最终输出统一字段：来源名称、状态、主窗口类型（周／月）、主窗口已用百分比与重置时间，以及可选的短时窗口百分比和重置时间。Codex 的 Pro 套餐（`plan_type` 为 `pro`、`prolite` 或 `promax`）在上游只返回周窗时额外输出 `fiveh_exempt`，公开展示为「Pro 套餐无 5h 限流窗」；缺少周窗或实际返回短窗时不设置该标记。动态文本进入 HTML 前统一打码邮箱、按 `finance.json` 应用 `public_replacements` 公开替换规则并转义；本地静态看板、实时服务和公开页均遵循脱敏隔离规则，本地底账中的账号标识保持连续。

## 4. 额度与提醒口径

### 总额度

- 主百分比是主窗口已用：Kimi 是“本月已用”，其余来源是“本周已用”；剩余量按 `100 - used_pct` 计算。
- 卡片按主窗口剩余从少到多排列，最需要处理的账号靠前。
- 百分比必须有限且非负；CN 供应商允许的超额值保留真实数字，进度条限制在 100% 内，剩余为 0。其他来源仍要求 `0–100`；缺失与非法值不会填成 0%。

### 短时窗口

- Codex、Kimi、MiniMax、Antigravity 等来源可显示 5 小时窗。MiniMax 的 5 小时窗与周窗由官方 `general` 额度池给出。
- 短时窗口不计入“每日消耗”，否则会把同一使用行为重复计算。
- Kimi 没有周窗口了，月额度离重置还远时，5 小时窗快刷新会提示“抓紧用”，用掉当前窗口的剩余额度。
- 主窗口剩余不超过 3% 时暂停短窗使用提醒。主窗口剩余不超过 20% 或 5h 已用达到 80% 标为余量低，达到 100% 才标为限流或用尽。异常、缓存和过期状态单独标记，归入关注且不参与平均值。

### 每日消耗

- 普通日：当天最后一份主窗口快照减去前一天最后一份主窗口快照。
- 周期重置日（周额度约 7 天、月额度约 28~31 天）：把重置前消耗和重置后消耗分段相加。
- 快照中断或缺少自然日时，只从当天第一份可信快照开始计算，避免把数日用量全部记到恢复当天。
- 同一窗口内偶发的数值回跳视为数据抖动，不伪造一次周期重置。

## 5. 页面拆分

- `docs/demo.html` 是使用 `quota_demo.py` 合成数据生成的离线演示，三个页签共用同一份文件。手动执行 `python3 quota_report.py --demo docs/demo.html` 更新，不参与真实账号的自动采集和快照提交。
- `dashboard/` 中的脚本和样式由 Python 内嵌进页面。账号筛选在浏览器内完成。趋势图基于按自然日排列的可见记录，全选显示有正消耗的账号数，选择单个账号后按窗口类型分别显示百分点变化。首次升级沿用以前已发布的记录，无法由当日公开卡片确认的窗口另列为「窗口待核对」。
- 月度净支出按当前页面有日期的人民币台账计算，合计实付减去冲抵。未明确实付人民币的外币记录不折算。任一月含未确认金额或缺上月记录时不比较。固定月均、预存和未来扣款不并入该合计。


- `docs/index.html`：额度概览、短时窗口、紧急提醒和最近两天摘要。
- `docs/history.html`：7/30 天切换、账号筛选和每日消耗。
- `docs/subscriptions.html`：AI 订阅、近期到期 KPI（含 `ikuuu` 等非 AI 续费预警）、历史充值与 ChatGPT 预存计划。

ChatGPT 预存余额与非 AI 服务（如 `ikuuu`）到期信息从私有财务笔记读取，笔记路径、授权展示名及 `public_replacements` 公开脱敏规则通过 `QUOTA_FINANCE_MD` 或本机私有配置 `~/.cache/ai-quota-monitor/finance.json`（权限 `0600`）提供，不写入公开仓库。每条预存记录包含账号、记录日期、余额、每次扣费、可覆盖的扣费日和下次需补款的扣费日；余额是人工核对的日期快照，未来扣款仅作为计划，不自动记为已发生支出。默认只显示在本地静态看板和实时服务中；用户明确授权公开的条目可填写可选的“公开展示名”列，公开订阅页仅使用该展示名及余额、日期字段，不输出原始账号名。未填写公开展示名的条目仍仅在本地显示。

拆成三个页面是为了避免单页持续增长后难以浏览，也让额度决策、历史分析和账单盘点各自保持清晰。

已下线或未付费的账号不再接入监控；公开过滤名单位于本机权限为 `0600` 的 `~/.cache/ai-quota-monitor/public-hidden-accounts.json`；缺失或无效时停止生成公开页面。其他来源、授权公开的余额计划及非 AI 续费服务继续展示。

## 6. 定时、睡眠、断网与发布

- 当前 LaunchAgent 使用 `StartCalendarInterval`，每天 09:30–23:30 每小时运行一次。
- Mac 睡眠期间错过多个时间点，唤醒后通常合并补跑一次，而不是逐小时补齐。
- Mac 关机期间不会运行；当前 `RunAtLoad=false`，开机登录后等待下一个计划时间。
- 没有网络时 launchd 仍会启动，但联网数据源或 GitHub 推送可能失败；下一个有网的计划任务会再次尝试，并推送本地尚未同步的提交。
- 只有三个公开 HTML 页面会进入自动快照提交；发布器不会顺带提交用户已经暂存的其他文件。
- 推送先用 HTTPS。遇到网络超时、TLS 握手中断等临时错误，第二次使用同一仓库的 `ssh.github.com:443`，备用连接失败时最后再试 HTTPS。每次最多 60 秒，重试间隔 2 秒，期间不重复采集或提交。SSH 只为本次命令指定连接参数，严格核对本机已信任的 `github.com` 主机密钥。

## 7. 隐私与安全边界

公开仓库包含用户明确选择公开的额度与费用汇总，但以下内容不会发布：

- API key、Cookie、登录 Token、Authorization header；
- 真实姓名、银行卡/开户行名称、家庭称呼与未打码邮箱（公开页通过 `public_replacements` 与邮箱掩码剔除）；
- `quota-log.csv` 与本地 `quota-dashboard.html`；
- CLI 会话原文、SSH 私钥和本机配置（`sub2api.json`、`finance.json`、`public-hidden-accounts.json`）。

## 8. 失败处理

| 场景 | 页面行为 |
|---|---|
| 单个数据源不可用 | 保留其他成功账号；公开发布仍受既有异常数量门槛限制 |
| Sub2API 配置损坏 | 命令行停止写入；实时看板保留上次快照并标为缓存 |
| Sub2API 账号读取失败 | 只重试该账号；仍失败且存在最近快照缓存时降级保留缓存，不写成 0% 样本 |
| Antigravity CLI 不可用 | 未安装时跳过。查询失败时标为异常，有本机额度组的成功快照时标为缓存；不读取旧 Sub2API 分模型数据 |
| Manager 账号缺少 `quota_groups` | 保留该账号并生成明确异常行，不根据扁平 `models` 猜测周窗；存在最近成功快照时降级为缓存，无缓存时由发布健康门槛处理，不再静默漏账号 |
| 页面动态文本含 HTML | 输出前转义，避免注入公开页面 |
| GitHub 推送失败 | 仓库明确拒绝写入或分支冲突时停止。记录每次尝试的时间、连接方式与 Git 报错，保留本地提交供后续计划任务补发 |

## 9. 测试与验收

```bash
python3 -m unittest discover -s tests -q
python3 -m py_compile quota_report.py agy_quota.py sub2api_quota.py publish_runtime.py scripts/sub2api_quota_snapshot.py
bash -n publish.sh scripts/*.sh
```

关键运行时验收包括：

- launchd smoke 输出 `INSTALL_RUNTIME_PASS` 且退出码为 0；
- 完整 launchd 流程必须生成三页、提交、推送，并由 GitHub Pages 构建同一提交；
- 线上页面的生成时间与额度字段必须和提交内容一致，且公开产物零明文邮箱/实名/银行名泄露。

## 10. 主要文件

- [`quota_report.py`](../quota_report.py)：汇总额度、每日计算和 HTML 生成。
- [`agy_quota.py`](../agy_quota.py)：读取本机 Antigravity Manager 各账号额度，校验 5 小时窗与周窗。
- [`kimi_quota.py`](../kimi_quota.py)：用本机 Kimi Code Bar / Kimi Code 凭据直连 Kimi 官方额度接口，取月额度与 5 小时窗。
- [`sub2api_quota.py`](../sub2api_quota.py)：私有映射、SSH 读取、窗口校验和账号级重试。
- [`scripts/sub2api_quota_snapshot.py`](../scripts/sub2api_quota_snapshot.py)：服务器内受限用量查询，不返回凭据。
- [`publish_runtime.py`](../publish_runtime.py)：唯一的生成、提交和推送流程。
- [`publish.sh`](../publish.sh)：手动发布入口。
- [`scripts/quota-publish-launchd.sh`](../scripts/quota-publish-launchd.sh)：安装到 Documents 外的稳定 launchd 入口。
- [`tests/`](../tests/)：额度计算、隐私、HTML 转义、运行时和发布回归测试。

项目选择的是“可解释、可验证的个人自动化”，而不是追求不可审计的全自动抓取：每一个数字都能说明来源，每一次降级都能在页面上看见，每一个定时发布步骤都能用本地测试和远端提交复核。
