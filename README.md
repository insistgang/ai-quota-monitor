<p align="center">
  简体中文 · <a href="./README_EN.md">English</a>
</p>

<!-- README_SYNC: source=working-tree; updated=2027-01-01 -->

# <img src="./docs/apple-touch-icon.png" width="34" height="34" alt="Leo"> AI Quota Monitor

[云端看板（需登录）](https://ops.insistgang.top/ai-quota-monitor/) · [每日消耗](https://ops.insistgang.top/ai-quota-monitor/history.html) · [订阅账单](https://ops.insistgang.top/ai-quota-monitor/subscriptions.html) · [公开示例](https://insistgang.top/ai-quota-monitor/demo.html) · [部署与回退](docs/cloud.md)

在一个看板里查看多个 AI 账号的主额度、5 小时窗口和重置时间。Kimi 按月显示，其他已接入来源按周显示。各窗口独立计算，可以看到哪个账号还有余量、哪个已经限流、哪些数据需要核实。

[![合成示例，展示各平台的已用比例、剩余额度和账号状态](docs/assets/demo-overview.png)](https://insistgang.top/ai-quota-monitor/demo.html)

点击左上角的 **Leo 标识** 返回概览。点账号图标或名称查看该账号的每日消耗，点「正常可用」「快刷新 / 关注」或「限流 / 已耗尽」可直接筛选，再点一次取消。统计总览和即将重置的窗口位于账号卡片下方。公开页跨页选择只在当前标签页临时传递已脱敏的显示名，不写入链接。

## 云端运行

阿里云按北京时间**每小时的 30 分采集 9 个账号，每天 08:30 同时更新三页**。点击任何一页右上角的「刷新额度」会立即采集并发布，重复点击共用一轮结果。打开网页只读快照。Mac 关机也不影响云端运行。

| 账号 | 生产环境数据源 |
| --- | --- |
| 3 个 ChatGPT | 中转站的只读额度接口 |
| 3 个 Gemini | 云端 Antigravity Manager 的三个共享池 |
| 2 个 Kimi | Kimi Bar 的两个账号。主账号通过中转站已核验的同账号长期授权查询，副账号使用 Bar 中的 API Key |
| 1 个 MiniMax | 使用从本机迁移的官方 API Key 直连编码套餐用量 |

已切换云端的 Mac 上，`quota-doctor` 查看健康状态，`python3 cloud_client.py latest` 读取最近一轮，`bash scripts/quota-check.sh --check` 实时查询且不发布。`quota-now` 和 `./publish.sh` 更新云端网站。部署、私有配置和故障恢复见 [云端运行说明](docs/cloud.md)。

## 旧地址公开镜像

云端每批发布同时渲染一份**公开镜像**（同样脱敏、同一发布时戳，不含同源刷新控件，页顶指向云端看板）。Mac 上的 `com.leo.quota-mirror` 定时任务每小时第 45 分取回当前批次，写回仓库 `docs/` 三页，有变化才提交并推送 GitHub Pages。安装与手动同步：

```bash
bash scripts/install-mirror-launchd.sh   # 先安装每小时任务
python3 publish_runtime.py --mirror      # 手动执行一次（已由 quota-mirror 包装）
```

镜像内容只来自云端当前发布批次，不会重新采集。Mac 未开机时旧地址停在最后一次同步的快照。

## 先用示例体验

打开[离线演示](https://insistgang.top/ai-quota-monitor/demo.html)即可操作。示例含六个虚构账号、三十天的用量示例和独立账单，无需登录，不读取本机账号、缓存或财务文件。

| 想了解什么 | 试一下 |
| --- | --- |
| 哪个账号还有余量 | 选择 Codex，把排列顺序切到「剩余从高到低」，再选「余量偏低」查看 Demo A |
| 短时限流与用尽有什么不同 | 重置筛选，选择「限流或耗尽」。示例中的 Kimi 本月仍有余量，但 5 小时窗口已满 |
| 为什么有些日期没数字 | 在「每日消耗」选择一个账号，点灰色柱位检查缺少记录的日期 |
| 为什么净支出小于实付 | 在「订阅账单」选择 2026-12。示例实付 129 元，回款 19 元，台账净支出 110 元 |

## 快速开始

只需 Python 3.10 及以上版本和标准库。也可以直接用浏览器打开仓库里的 [docs/demo.html](docs/demo.html)。

```bash
git clone https://github.com/insistgang/ai-quota-monitor.git
cd ai-quota-monitor
python3 quota_report.py --demo
open quota-demo.html
```

最后一行是 macOS 命令。其他平台可双击生成的 HTML 文件。`--demo` 可跟输出路径，生成文件在断网时也能使用。下列截图均来自合成示例。

### 每日消耗

[![近七天有消耗的账号数和每日明细](docs/assets/demo-history.png)](https://insistgang.top/ai-quota-monitor/demo.html#history)

7 天和 30 天以底账最新记录日为终点，按自然日排列。查看全部账号时，图上显示当日有正消耗的账号数。选择单个账号后显示主窗口用量变化，单位为百分点。选择某天可查看明细，再点一次恢复全部。

- 同一账号切换计费周期时，周窗和月窗分开查看。无法确认窗口的旧记录单独标注。
- ↺ 表示跨周期重置，按重置前后分段累计。* 表示缺少连续前值，仅统计当天第一份快照之后的变化。
- 未列出正消耗的日期可能没有可比记录。图中没有为这些日期补填账号消耗。

### 订阅账单

[![月度实付、回款、净支出与当月台账明细](docs/assets/demo-subscriptions.png)](https://insistgang.top/ai-quota-monitor/demo.html#subscriptions)

固定月均来自订阅记录。月度实付和冲抵只读取页面已有的消费台账，按有日期的人民币金额汇总。零元赠额不会增加支出，外币没有明确人民币实扣金额时单列为未计入。上月缺失或任一月份有未识别金额时不显示差额。年费不会重复拆成月扣，预存和未来扣款计划独立展示。

## 旧版本地采集与 GitHub Pages

下列配置适用于未启用 `~/.cache/ai-quota-monitor/cloud.json` 的旧安装。云端部署使用上方运行说明。

公开页展示发布时的脱敏快照。页面时间是快照生成时间，每个账号的数据时间以卡片标注为准。打开网页不会触发采集。额度概览会检查新版本并保留当前筛选，历史和账单页提供更新提示。

要在真实环境采集，还需要先配置 Sub2API 私有映射（`~/.cache/ai-quota-monitor/sub2api.json`，权限 `0600`）。配置缺失时程序会直接报错并以退出码 2 结束，不会拿空数据凑一份快照。配置结构与服务器权限要求见 [Sub2API 额度接入](docs/sub2api-quota.md)。

Antigravity 为可选来源。在同一个系统用户下安装 Antigravity Manager 后即可采集：程序先调用管理器的 `am refresh`（只读额度查询）刷新数据，再读取 `~/.antigravity_tools/` 下的账号文件，每个账号的 Gemini 共享池各成一张卡。管理器不可用时回落到已登录的 `agy` CLI，只显示当前登录账号。

常用命令：

```bash
python3 quota_report.py            # terminal table
python3 quota_report.py --json     # machine-readable output
python3 quota_report.py --log      # append a snapshot to quota-log.csv (daily ledger)
python3 quota_report.py --html     # render quota-dashboard.html
python3 quota_report.py --serve    # local server mode: http://127.0.0.1:8788 with a refresh button
./publish.sh                       # collect + render public pages + push to GitHub Pages
```

其余参数：

| 参数 | 作用 |
| --- | --- |
| `--public-html <路径>` | 生成脱敏公开版页面。会额外写出同目录的 `history.html` 与 `subscriptions.html` |
| `--port <端口>` | 配合 `--serve`，默认 `8788` |
| `--retry-failures <次数>` | 对异常来源额外重试的次数 |
| `--retry-delay <秒>` | 重试间隔，默认 `15` |
| `--max-unhealthy <数量>` | 异常来源超过该数量、且至少一个无缓存可用时取消写入；负数表示不限制 |

## 旧版本地配置

程序本身不带任何凭据。所有私有配置都在本机 `~/.cache/ai-quota-monitor/` 下，权限应为 `0600`，均不进入仓库：

| 文件 | 作用 | 缺失时的行为 |
| --- | --- | --- |
| `sub2api.json` | SSH 别名、账号 ID、平台与看板名称映射 | 命令行报错退出，不写入任何数据 |
| `public-hidden-accounts.json` | 不公开的账号名单 | 停止生成公开页面 |
| `finance.json` | 财务笔记路径与公开脱敏映射 | 公开页生成失败 |
| `last-good.json` | 每个来源最近一次有效快照 | 采集失败时无缓存可用，仍受异常数量门槛限制 |

可用环境变量改路径或行为：

| 环境变量 | 作用 | 默认值 |
| --- | --- | --- |
| `QUOTA_SUB2API_CONFIG` | Sub2API 私有配置路径 | `~/.cache/ai-quota-monitor/sub2api.json` |
| `QUOTA_PUBLIC_HIDDEN_ACCOUNTS` | 公开过滤名单路径 | `~/.cache/ai-quota-monitor/public-hidden-accounts.json` |
| `QUOTA_FINANCE_CONFIG` | 财务私有配置路径 | `~/.cache/ai-quota-monitor/finance.json` |
| `QUOTA_FINANCE_MD` | 财务笔记路径（Markdown） | 由 `finance.json` 中的 `finance_md` 指定 |
| `QUOTA_LAST_GOOD` | 最近成功快照缓存路径 | `~/.cache/ai-quota-monitor/last-good.json` |
| `QUOTA_MONITOR_HOME` | 仓库根目录（launchd 入口用） | `~/Desktop/个人工具/ai-quota-monitor` |
| `QUOTA_RUNTIME_BIN_DIR` | launchd 入口安装目录 | `~/.local/bin` |
| `QUOTA_PYTHON_BIN` | 使用的 Python 解释器 | `python3` |

如果已配置的财务笔记缺失或解析不到任何账单，发布会中止，保留上次公开快照。

## 旧版本地数据源

| 源 | 取数方式 |
|---|---|
| Kimi for Coding（双账号） | 直连 Kimi 官方额度接口 `coding/v1/usages`：本机 Kimi Code Bar / Kimi Code 已登录凭据优先，其余账号用 Sub2API 保存的凭据在服务器侧查询；读取月额度与 5h 窗口，官方遗留的 7 天窗口已不再上报 |
| Codex（OpenAI 账号） | 在服务器内使用 Sub2API 当前凭据 GET 官方用量；按实际窗口时长区分 5h／7 天，Pro 套餐只有周窗时明确标注无 5h 限流 |
| MiniMax | 直连 MiniMax 官方额度接口 `coding_plan/remains`（用 Sub2API 保存的官方 Key）；取 5h 与周窗口，`general` 之外的 video 额度池不计入 |
| Antigravity（Gemini） | 本机 Antigravity Manager 的账号文件，按账号显示实际返回的周窗、5 小时窗及重置时间；管理器数据缺失时回落到已登录 CLI，账号缺少 `quota_groups` 时显式报错并走缓存，不静默漏账号 |
| 非 AI 服务（如 ikuuu） | 从私有财务记录读取到期日期并纳入订阅页与概览紧急提醒 |

旧版本地采集覆盖 6 个 Sub2API 账号（Kimi ×2、Codex ×3、MiniMax ×1，其中 Kimi 与 MiniMax 的额度改为直连官方接口）及 Antigravity Manager 接管的 3 个 Google 账号的 Gemini 共享池，共 9 张卡。同一账号的 Claude / GPT-OSS 共享池仍会被采集，但由展示层统一隐藏，历史记录也不再出现。旧 Antigravity 历史保留，不与新口径混算；豆包已不再接入额度采集，其会员在订阅页显示到期提醒，但不进入额度卡片与每日消耗。

## 旧版定时发布（macOS launchd）

```bash
./scripts/install-launchd-runtime.sh
cp examples/com.leo.quota-report.plist ~/Library/LaunchAgents/
# replace /Users/YOURNAME in the plist with your own path
launchctl load ~/Library/LaunchAgents/com.leo.quota-report.plist
```

默认每天 **9:30–23:30 每小时一次**（共 15 次）。launchd 调用 `~/.local/bin/quota-publish`（不放在文稿目录，避免 macOS TCC 拦截），再由 Python 打开仓库内唯一的 `publish_runtime.py`，执行采集、写 CSV、刷新三个 HTML 页面并推送。手动运行 `publish.sh` 也走同一个 Python 入口，因此没有两份发布逻辑。

几点需要注意：

- plist 里的 `/Users/YOURNAME` 有三处（入口脚本、日志路径），安装时要全部替换成你的用户名
- 入口脚本默认认为仓库在 `~/Desktop/个人工具/ai-quota-monitor`；克隆到别的位置时，用 `QUOTA_MONITOR_HOME` 指过去
- 睡眠期间错过的时间点会在唤醒后补跑；关机期间不会运行，开机后等下一个计划时间
- launchd 的 stdout/stderr 写入 `~/Library/Logs/ai-quota-monitor/`，安装命令会预先创建该目录；入口和日志都不要放进 `Documents`，否则 Mac 重启后可能被 TCC/System Policy 在脚本启动前拦截

## 隐私与安全

- Sub2API 查询在服务器内完成；Kimi 与 MiniMax 的官方 Key 只在服务器侧使用，Kimi 的本机凭据按原样读取、不刷新也不写回；Antigravity 只读取 Antigravity Manager 的账号额度文件和 `am refresh` 的只读刷新结果，不读取或复制 OAuth 凭据（`am list --json` 会带 token，程序不调用）
- 采集结果与日志不包含密钥或登录材料。中转站只返回允许的额度字段，查询无需管理员会话
- 本地静态看板、实时服务和公开网页均默认打码邮箱（如 `f***@163.com`），公开页额外应用 `finance.json` 的 `public_replacements` 剔除实名、银行与私有账号昵称；本地底账保留原始账号标识用于连续统计
- `quota-log.csv`、`quota-dashboard.html` 含你的用量数据，已在 `.gitignore` 排除，不会误传

## 口径与边界

- 主窗口按周或月显示，剩余比例为 100 减去已用比例，最低显示 0%。有效主窗口的平均剩余按账号等权计算，无法折算成统一可用次数。
- 5 小时短窗不计入“每日消耗”，否则同一使用行为会被重复计算
- 主窗剩余不超过 20% 或短窗已用达到 80% 时提醒。只有实际用满才标记耗尽。缓存、过期和读取失败归入关注，单独标为数据待核实，不参与平均值。
- 采集失败时保留最后一份有效快照并标明失败原因，不伪装实时，也不写成 0%
- GitHub 推送先走 HTTPS。遇到连接超时或握手中断，第二次改用 [SSH 443](https://docs.github.com/en/authentication/troubleshooting-ssh/using-ssh-over-the-https-port)，备用连接不可用时最后再试 HTTPS。每次限时 60 秒，失败保留本地提交，等下一个计划任务补发
- 备用连接复用本机 `github.com` 的 SSH 身份和已信任的主机密钥，不自动接受新密钥。仓库拒绝写入或分支冲突时停止，具体时间、连接方式和 Git 报错见 `launchd.stderr.log`

## 技术栈与运行环境

| 组成 | 用在哪里 | 说明 |
| --- | --- | --- |
| Python 3.10+ | `quota_report.py`、`sub2api_quota.py`、`publish_runtime.py` | 只用标准库，不需要 `pip install` |
| Bash | `publish.sh`、`scripts/*.sh` | 手动发布与 launchd 入口 |
| SSH | 本机 → Sub2API 服务器 | 无交互登录，把受限查询脚本送过去执行 |
| Sub2API | 额度来源 | 需服务器上 Python 3、Docker 与读取 `sub2api-db` 的权限 |
| Antigravity Manager / `agy`（可选） | 本机 Antigravity 额度 | 管理器账号文件 + `am refresh` 只读刷新；回落时用 CLI 的原生 JSON 状态命令 |
| macOS launchd | 定时发布 | 每天 9:30–23:30 每小时一次 |
| GitHub Pages | 公开三页 | 从 `main` 分支的 `docs/` 目录构建 |

## 项目结构

```text
ai-quota-monitor/
├── cloud_server.py              # OPS 登录保护下的云端服务
├── cloud_runtime.py             # 每小时采集、定时发布与单批次控制
├── cloud_sources.py             # 9 个账号的并行只读采集
├── cloud_client.py              # 操作端 SSH 查询与发布
├── deploy/                      # 云端和中转站的服务配置
├── quota_report.py              # 汇总额度、每日计算、HTML 生成
├── quota_demo.py                # 离线演示样例
├── dashboard/                   # 内嵌界面样式与交互脚本
├── agy_quota.py                 # 本机 Antigravity 额度（Manager 账号文件 + CLI 回落）
├── kimi_quota.py                # 本机 Kimi 官方额度直连（Kimi Code Bar / Kimi Code 凭据）
├── sub2api_quota.py             # 私有映射、SSH 读取、窗口校验、账号级重试
├── publish_runtime.py           # 区分云端发布和原 GitHub Pages 发布
├── publish.sh                   # 手动发布入口
├── scripts/
│   ├── sub2api_quota_snapshot.py    # 服务器内受限用量查询，不返回凭据
│   ├── quota-publish-launchd.sh     # 安装到 Documents 外的稳定 launchd 入口
│   └── install-launchd-runtime.sh   # 安装入口脚本并创建日志目录
├── docs/
│   ├── index.html               # 额度概览
│   ├── demo.html                # 独立离线演示
│   ├── history.html             # 每日消耗
│   ├── subscriptions.html       # 订阅账单
│   ├── project-design.md        # 数据流、计算口径、容错与隐私设计
│   ├── sub2api-quota.md         # Sub2API 接入、权限边界与配置结构
│   └── assets/                  # README 用的合成演示截图
├── examples/
│   └── com.leo.quota-report.plist  # launchd 计划任务模板
├── tests/                       # 回归测试
├── README.md / README_EN.md     # 中英文说明
├── ROADMAP.md                   # 进度与验证记录
└── LICENSE
```

运行后额外产生两个不入库的产物：`quota-log.csv`（每日底账）和 `quota-dashboard.html`（本地看板），两者都已在 `.gitignore` 中排除。

## 本地开发与测试

```bash
python3 -B -m unittest discover -s tests -q
node --test tests/*.test.cjs
python3 quota_report.py --demo docs/demo.html
python3 -m py_compile quota_report.py agy_quota.py kimi_quota.py sub2api_quota.py publish_runtime.py scripts/sub2api_quota_snapshot.py
bash -n publish.sh scripts/*.sh
```

本地测试覆盖额度计算、CLI 解析、Manager 账号文件读取、Kimi 官方直连、Sub2API 读取与重试、脱敏和发布流程。验收清单见 [项目流程与设计说明](docs/project-design.md)。

> 云端接入核对日期为 2027-01-01。

## License

[MIT](./LICENSE)。仓库同时保留作者本机的用量数据处理逻辑，公开部分只包含经脱敏的额度、账单与汇总。
