# 项目进度

## 当前状态

- 通过 SSH 读取 6 个 Sub2API 账号（OpenAI ×3、MiniMax ×1 与 Kimi ×2 的凭据），通过本机 Antigravity Manager 的账号文件读取其接管的 3 个 Google 账号的 Gemini 共享额度池（管理器不可用时回落到已登录 `agy` CLI），私有映射位于 `~/.cache/ai-quota-monitor/sub2api.json`（权限 `0600`）。说明见 [Sub2API 额度接入](docs/sub2api-quota.md)。
- Kimi 额度自 2026-12-24 起直连官方 `coding/v1/usages`：本机 Kimi Code Bar / Kimi Code CLI 已登录凭据优先（`kimi_quota.py`，过期令牌跳过、不刷新不改写），其余账号用 Sub2API 保存的 Key 在服务器侧查询。Kimi 只有月额度与 5 小时窗，官方遗留的 7 天窗口不再采用；展示层按 `window_kind` 区分「本周额度／本月额度」。
- MiniMax 额度自 2026-12-25 起直连官方 `coding_plan/remains`（用 Sub2API 保存的官方 Key，主机限定官方域名），取 `general` 额度池的 5 小时窗与周窗，`video` 额度池不计入；不再经过 Sub2API 的账号额度接口。
- Antigravity 的 Claude / GPT-OSS 共享池仍在 `collect_manager` 中读取，但由展示层 `_quota_hidden` 统一隐藏（卡片、每日消耗与历史同步过滤），自 2026-11-29 起不在公开页出现。
- 旧本机采集器（豆包 Chrome DOM、Grok、本机 CLI 采集及 `QUOTA_SOURCE=local` 分支）已全部移除；历史底账中停用/隐藏账号通过展示层过滤保留历史隔离。
- 财务盘点与公开脱敏映射统一由 `~/.cache/ai-quota-monitor/finance.json`（权限 `0600`）驱动：公开页面（概览、每日消耗、订阅账单）对邮箱、实名、银行名与私有账号标识全量脱敏，源码不含硬编码昵称。
- 订阅账单页卡片与近期到期 KPI 已纳入非 AI 服务续费监测（如 `ikuuu` 到期提醒）。

## 最近完成

- 2026-12-26 00:50 仓库体积收敛与回归：按主人指示删除 `.tmp/am-src` 剩余上游源码树与 `.tmp/am-fix/backup`，只保留 `.tmp/am-fix/fix.patch`（修改 Antigravity Manager 更新器那份补丁）；项目由清理前 3.4 GB 降到 38 MB（本体 35 MB，其中 `.git` 占 35 MB）；`python3 -B -m unittest discover -s tests -q` 185 项全部通过。
- 2026-12-25 23:01 本机工具环境一轮排查与修复：① 按用户决定卸载 CC Switch（4.0.42）：先优雅退出让其清理 Live 接管（确认 Claude Desktop 配置/钥匙串无残留），再把 `/Applications/CC Switch.app`、`~/.cc-switch`、`~/Library/Application Support|Caches|Preferences|WebKit` 相关文件全部移入 `~/.Trash/CC-Switch-uninstall-20261225-2259/`（699 MB，可从废纸篓恢复），并清掉 Homebrew cask 台账残留（`brew uninstall --cask cc-switch`）；顺带确认只有它属于与 Antigravity Manager 同类的 Tauri 更新器代理风险，卸载后无需打补丁；② 修复 `claude update` 失败：删除 `~/.local/bin/claude` 与 `~/.local/lib/node_modules/@anthropic-ai/claude-code` 旧重复安装（2.1.330，已移入 `~/.Trash/claude-duplicate-install-20261225-2259/`），在 `~/.npmrc` 的 `allow-scripts` 追加 `@anthropic-ai/claude-code` 并执行 `node install.cjs` 补装 native binary；默认 `~/.nvm/.../bin/claude` 恢复可用并实测 `claude update` 从 2.1.347 升到 2.1.358；`harness_scan.sh` 现在正常读到 claude 版本（此前报 native binary not installed）；agy 的 skipped 是运行中实例被 busy 守卫跳过（设计行为）；③ 修复 `~/.local/bin/ops-daily-git.py` 的 launchd 同步失败（原备份在 `.tmp/ops-daily-git-fix/ops-daily-git.py.bak`）：环境变量缺失时解析 `scutil --proxy` 系统代理供 git HTTPS 使用，SSH 改走 `ssh.github.com:443` 并沿用 `github.com` 主机指纹，fetch/push 增加 3 次退避重试；用同 launchd 最小环境实测两仓库同步成功（exit 0）；④ Clash Verge 两条 `no-mad-sub.one` 订阅间歇更新失败，属订阅源 HTTP/2 协议错误与异常响应，非本机代码问题，未改。

- 2026-12-25 22:41 修复本机 Antigravity Manager 更新下载失败（`Update download or signature verification failed: error sending request for url (.../am-v0.0.24/Antigravity.Manager_aarch64.app.tar.gz)`）。根因：`detect_system_proxy()` 只读 `HTTPS_PROXY` 等环境变量，Finder 启动的 GUI 进程没有这些变量，而本机系统代理（`scutil --proxy` 指向 `127.0.0.1:7897`）未生效，导致 updater 直连 GitHub 时断时续失败。基于上游 `am-v0.0.24` 源码打两处补丁：`crates/am-core/src/update.rs` 在环境变量缺失时回落解析 macOS `scutil --proxy` 的 HTTP/HTTPS 系统代理（忽略 SOCKS，更新器 reqwest 未启用 socks 特性），并补充解析回归测试；`crates/am-gui/src-tauri/src/updater.rs` 给原生更新下载加最多 3 次尝试（2s/4s 退避，重试时重置进度）。源码补丁与构建产物在 `.tmp/am-src/`、`.tmp/am-fix/fix.patch`（2026-12-26 00:02 清理：删除 `.tmp/am-src/` 内的 `target/` 构建产物与 3 份未打补丁的上游源码副本、4 个源码压缩包；2026-12-26 00:50 按主人指示继续缩小到只留 `.tmp/am-fix/fix.patch`（补丁唯一真源，12 KB），上游源码可按需重新拉取，重建需重新 `cargo build`）；本地构建后替换 `/Applications/Antigravity Manager.app`（0.0.23 → 0.0.24，ad-hoc 签名），原应用备份在 `~/Library/Application Support/Antigravity-Manager-update-backup-0.0.23-manual.app`。验证：`cargo test -p am-core update::tests` 5 项通过；去掉代理环境变量后 `detect_system_proxy()` 返回 `http://127.0.0.1:7897`，同一 reqwest 链路经代理拉取 `updater.json`（200，version 0.0.24）与 `Antigravity.Manager_aarch64.app.tar.gz`（200，11386756 字节）成功；替换后应用以无代理环境变量状态正常启动。

- 2026-12-25 10:00 MiniMax 额度改为直连官方用量接口并发布：绕道 Sub2API 账号额度接口只能拿到 5h 窗，周窗缺失、看板显示「上游未提供总额度窗口」。服务器侧脚本改为读 Sub2API 保存的官方 Key 直连 `https://api.minimaxi.com/v1/api/openplatform/coding_plan/remains`（主机只允许官方域名、路径固定、不再需要管理员 JWT），取 `model_name=general` 的编码套餐条目（`video` 为独立额度池不计入），用 `current_interval_remaining_percent` 与 `current_weekly_remaining_percent` 还原 5 小时窗与周窗（`current_interval_*_count` 自 2026-06-01 起恒为 0）。看板 MiniMax 卡片由「只有 5h 窗」变为「周额度 0%、重置 12-28 00:00 + 5h 限流窗 16%、重置 12-25 10:00」，备注标注「MiniMax 官方 API」。功能提交 `b96ca8b`，发布提交 `17b07d0`，Pages 构建 `built`，回归测试 185 项通过。

- 2026-12-25 09:50 发布推送增加 SSH 443 回落通道：github.com 的 HTTPS 在本机会间歇性 `SSL_ERROR_SYSCALL`，`publish_runtime.py` 的推送改为 HTTPS → SSH 443 → HTTPS 依次尝试，SSH 走 `ssh.github.com:443` 并沿用既有主机指纹与密钥、不改 `~/.ssh`；认证失败、权限不足、仓库不存在等确定性错误不重试直接报错，每次尝试打印传输方式与上游 stderr。提交 `1f1daac`。

- 2026-12-24 22:10 Kimi 额度口径重构并发布：Kimi for Coding 已取消周额度，官方只保留月额度与 5 小时窗，原 Sub2API 账号额度接口仍返回那个一直没用满的遗留 7 天窗口。新增 `kimi_quota.py` 用本机 Kimi Code Bar / Kimi Code 凭据直连官方接口，服务器侧脚本对 kimi 平台改为读 Sub2API 保存的 Key 后直连同一接口（不再需要管理员 JWT）；行结构新增 `window_kind`，终端、卡片、KPI、提醒与每日消耗页按主窗口类型显示「本周额度／本月额度」，月额度重置跨年带年份；底账新增 `window_kind` 列，周窗与月窗分开统计，口径切换当天不产生假消耗。提醒口径随之调整：Kimi 没有周窗后，月额度离重置还远时 5 小时窗快刷新会提示抓紧用。代码提交 `03a0559`，发布提交 `2bf8763`，Pages 构建 `built`。回归测试 175 项通过。

- 2026-12-24 21:47 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：9 行快照全部新鲜（数据时间 21:46—21:47），底账状态全部 `ok`，无失败来源、无旧快照兜底；推送提交 `fc35a41`（首次 push 报 `SSL_ERROR_SYSCALL`，重试后成功），GitHub Pages 构建状态 `built`。

- 2026-12-23 13:38，修复订阅账单页空白：订阅笔记迁移至个人工具 `finance/大模型订阅与消费盘点.md` 后，`~/.cache/ai-quota-monitor/finance.json` 与安装态 launchd plist 的 `QUOTA_FINANCE_MD` 仍指向知识库旧路径，导致订阅数据解析为空并静默发布空 `<main>`。已将 `finance.json` 指向新笔记真源、移除 plist 的 `QUOTA_FINANCE_MD` 覆盖（回归单一配置源并重载任务），并在 `render_public_site` 增加防呆：已配置 `finance_md` 但文件不存在或解析不到订阅/台账时，在写文件前抛错中止发布。新增 2 项回归测试，共 155 项通过。

- 2026-12-13：新增 `--demo [PATH]` 离线首次体验，复用真实卡片与筛选器展示合成的正常、短窗耗尽及失败状态，绕开真实采集、缓存、底账和财务配置。标准库 unittest 153 项通过；本次仅本地验证，未采集或发布。

- 2026-12-07 00:05 修复两项遗留问题：Antigravity Manager 账号缺少 `quota_groups` 时不再静默跳过，而是保留账号并生成明确异常行，由现有最近成功快照缓存与发布健康门槛接管；扁平 `models` 无法可靠还原周窗，不据此猜测额度。中英文 README 目录树的 `CLI` Token 差异通过补全英文 `CLI fallback` 说明消除，README 校验恢复通过。新增 1 项回归测试，测试数 150 → 151。

- 2026-12-06 23:54 按真实上游套餐语义补充 Codex Pro 的 5h 口径：`plan_type` 为 `pro`、`prolite` 或 `promax`，且响应确有周窗、没有短窗时新增 `fiveh_exempt`，终端与卡片明确显示「Pro 套餐无 5h 限流窗」，备注中的 `prolite` 统一显示为 Pro；Plus 只有周窗时不套用该结论，Pro 实际返回短窗时仍按真实短窗展示。未写死账号邮箱，未虚构 5h 百分比。新增 3 项回归测试，测试数 147 → 150，并同步中英文 README、Sub2API 接入与项目设计文档。代码与文档提交 `2400857` 已推送；随后 00:00 定时快照 `8e69e59` 将新文案发布上线。

- 2026-12-06 23:16 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：9 行快照全部新鲜（数据时间 23:16），无失败来源、无旧快照兜底；推送提交 `b7fa474`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物 SHA-256 逐一一致。当轮唯一 5h 窗满载来源为 Kimi · 本人（948/年）（已用 100%，23:18 重置）。

- 2026-12-05 19:30 launchd 定时发布正常执行并推送提交 `0331051`，GitHub Pages 构建状态 `built`；19:59 手动只查（`scripts/quota-check.sh`，不写底账、不推送）显示 9 行来源全部新鲜。

- 2026-12-05 13:33 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：8 行快照全部新鲜（数据时间 13:33），无失败来源、无旧快照兜底；推送提交 `5437766`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物 SHA-256 逐一一致。同轮发现采集层缺口：Antigravity Manager 的 `jief1099@gmail.com` 账号文件在 12-03 13:00 至 12-05 19:00 期间缺少 `quota_groups` 字段（只剩扁平 `models` 列表），而 `collect_manager` 以该字段为准，导致该账号被静默丢弃且不产生任何失败提示（公开页由 9 行降为 8 行）；19:30 快照起管理器恢复写入该字段，账号重新出现（9 行）。该缺口属待修复的采集容错问题。

- 2026-12-01：管理器刷新失败时，缓存行会显示刷新失败并标记为过期，即使缓存时间仍在三小时内。使用近期缓存与失败刷新的隔离样例验证。

- 2026-11-30 00:50 手动执行额度采集与发布，生成 9 行快照并推送提交 `b00012c`；采集输出未报告失败或缓存，Manager 的异常检测缺口仍待修复。

- 2026-11-29 23:24 按本人要求只展示 3 个 Antigravity Gemini 账号，并做一轮卡片 UI 优化：`_quota_hidden` 增加 `Claude / GPT-OSS · 共享额度` 前缀过滤（仅展示层，采集不变，每日消耗与历史同步隐藏），公开页从 12 张回到 9 张；卡片主 meta 行去掉与大号百分比重复的“本周已用 X%”，5h 子框同样只留重置时间；共享模型清单只列前 3 个并附“等 N 个”，避免同一行卡片高矮不齐；`.name` 预留两行高度，使同一行的百分比与进度条对齐。新增 3 项回归测试（共享池隐藏、百分比不重复、模型清单摘要），测试数 143 → 147。代码提交 `f54b807`，随后的发布快照提交 `d98d452`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物 SHA-256 一致。

- 2026-11-29 22:05 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布，本次使用工作区尚未提交的 Antigravity Manager 采集改写（`agy_quota.py` 新增 `collect_manager`、`quota_report.py` 改为优先读管理器账号文件）：Antigravity 侧由 CLI 的 3 个匿名额度组变为 3 个 Google 账号 × 2 个共享池共 6 行，公开页来源总数 9 → 12 行。12 行全部新鲜（数据时间 11-29 22:01—22:02），无失败来源、无旧快照兜底；生成 22:02 快照，推送提交 `9579618`（前两次 push 报 `SSL_ERROR_SYSCALL`，第三次成功），GitHub Pages 构建状态 `built`，线上三页与本地发布产物 SHA-256 一致。源端既有缺项保持：Codex · phwdrvocd09162@hotmail.com 无 5h 行、MiniMax 无周额度，均上游不提供。该采集改写当时仅在工作区，已于 23:24 随 `f54b807` 入库。

- 2026-11-22 15:25 先只查（`scripts/quota-check.sh`，不写底账、不推送）后手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：9 个来源（Sub2API 6 个账号 + Antigravity CLI 3 个额度组）全部新鲜（数据时间 15:25），无失败来源、无旧快照兜底；生成 15:25 快照，推送提交 `05b38b5`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物 SHA-256 逐一一致。仍有两处源端缺项：Gemini · 4 Argon 无 5h 窗口数据（Antigravity CLI 对该组不提供 5h 桶）、Codex · phwdrvocd09162@hotmail.com 无 5h 行（上游未提供），均非采集失败。本次未改动采集代码。

- 2026-11-22 13:26 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：9 个来源（Sub2API 6 个账号 + Antigravity CLI 3 个额度组）全部新鲜（数据时间 13:24），无失败来源、无旧快照兜底；生成 13:24 快照，推送提交 `0fc5c4d`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物哈希一致。本次未改动采集代码。

- 2026-11-22 02:44 提交并推送 `ROADMAP.md` 后再次手动发布：生成 02:43 快照，推送提交 `85c253b`，9 个来源全部新鲜；GitHub Pages 构建状态 `built`，线上三页与本地发布产物逐字一致。

- 2026-11-22 02:12 手动执行 `scripts/quota-check.sh --publish` 完成一次采集与公开发布：9 个来源（Sub2API 6 个账号 + Antigravity CLI 3 个额度组）全部新鲜，无失败来源、无旧快照兜底；生成 02:10 快照，推送提交 `c0a29fd`，GitHub Pages 构建状态 `built`，线上三页与本地发布产物逐字一致。本次未改动采集代码。

- 2026-11-21 00:35 按本人确认处理订阅口径：豆包会员保留使用至 2026-12-15、到期不续，订阅页恢复显示其到期提醒（额度卡片与每日消耗仍过滤）；Google AI Pro（土区）12-05 到期不续，到期时再定。拆分订阅页与额度页的过滤规则，新增回归测试。

- 2026-11-18 21:52 按本人确认更新 Gemini 会员口径：土区 Google AI Pro 到期日改为 **2026-12-05**；11-18 凌晨免费兑换的 18 个月 Gemini Ultra 20 于同日 16:00 掉费后切回 Pro，未实际生效。订阅页不再显示 2028-03-11。

- 2026-11-18 16:55 Antigravity 改为按 CLI 实际返回的模型组逐组成卡：Gemini、Claude / GPT-OSS 共享池各带周窗与 5 小时窗，Gemini 4 Argon 作为独立周额度单独显示。

- 2026-11-18 14:49 Antigravity 改用本机 CLI 原生额度命令；不再查询已移除的服务器账号。两个共享池分别显示周窗与 5 小时窗，旧分模型历史单独保留。

- 2026-11-17 19:19 按根目录 `日记.md` 的 11-17 记录新增 CodeBuddy（WorkBuddy 接入）年费 672 元：订阅页同步年费、2027-11-17 推算到期日和“自动续费未确认”边界，不与已有 Kimi 年费重复计收；AI 固定月均更新为 996 元、含非 AI 合计 1036 元，历史台账增至 25 笔。同步知识库订阅盘点，新增订阅解析回归测试并更新中英文测试计数。

- 2026-11-15 13:51 按 README 编写规范重写中英文 README（面向第一次了解项目的读者）：新增「主要功能」「配置」「技术栈与运行环境」三节，补全部 CLI 参数表、私有配置与环境变量表、测试按文件分布明细与「文档最后核对」时间；逐项对照代码后修正 `finance.json` 缺失时的行为描述（实为公开页生成失败，而非只缺订阅内容），并补写 launchd 入口依赖 `QUOTA_MONITOR_HOME` 指向仓库根目录的前提。
- 2026-11-15 06:23 重拍 README 三张页面截图：由 1280×900 视口截图改为整页截图，额度概览从缺 6 张卡片变为完整页面（含 KPI 条、快刷新提醒、9 张卡片与最近两日消耗），每日消耗与订阅账单同样改为整页；为符合公众号图片不超过 2000px 的约束，概览缩放为 1421×2000、订阅账单 1145×2000、每日消耗保持 1440×1799，均为 82 质量 JPEG。

## 最近验证

- 2026-12-25 10:03 `python3 -B -m unittest discover -s tests`：185 项通过；`py_compile`（含 `kimi_quota.py`）、`bash -n`、`git diff --check` 均通过。真实采集确认 9 行全部新鲜：MiniMax 走官方 `coding_plan/remains`（周额度 0%、重置 12-28 00:00，5h 窗 16%、重置 12-25 10:00，备注「MiniMax 官方 API」），Kimi 两账号仍为月额度（本人 63.9%／月重置 2027-01-02 01:18，Andy 15.7%／月重置 2027-01-17 15:17）。GitHub API 核对远端 `main` 为 `17b07d0`，`pages/builds/latest` 为同一 commit 且状态 `built`；`curl` 抓取线上三页与 `docs/` 产物 SHA-256 逐一一致，线上概览快照时间为 2026-12-25 09:59，MiniMax 卡片显示「本周额度（周窗口）」与 5h 限流窗两个窗口。

- 2026-12-24 22:11 `python3 -B -m unittest discover -s tests`：175 项通过；`py_compile`（含 `kimi_quota.py`）、`bash -n`、`git diff --check` 均通过。真实采集确认 9 行全部新鲜：Kimi 本人账号走本机 Kimi Code Bar 凭据（本月已用 63.1%、月重置 2027-01-02 01:18），Kimi 副账号走服务器侧直连（本月已用 15.7%、月重置 2027-01-17 15:17），官方遗留周窗未被采用。GitHub API 核对远端 `main` 为 `2bf8763`，`pages/builds/latest` 为同一 commit 且状态 `built`；`curl` 抓取线上三页与 `docs/` 产物 SHA-256 逐一一致，线上概览快照时间为 2026-12-24 22:10，页面含 2 张「本月额度（月窗口）」卡片，线上每日消耗页未出现口径切换造成的假消耗。

- 2026-12-24 21:55 `git ls-remote` 因 `SSL_ERROR_SYSCALL` 无法连通 github.com，改用 GitHub API 核对：`repos/insistgang/ai-quota-monitor/commits/main` 为 `fc35a41ff3b8576eada6bdd46e773d3f4a2ab3e1`，`pages/builds/latest` 为同一 commit 且状态 `built`。抓取 https://insistgang.top/ai-quota-monitor/ 概览页显示「更新于 2026-12-24 21:47」，与本地发布产物一致。底账 21:47 快照 9 行状态均为 `ok`，其中 Gemini · 共享额度 · insistgang@gmail.com 无 5h 窗口数据属上游未提供，非采集失败或旧数据兜底。

- 2026-12-07 00:05 `python3 -B -m unittest discover -s tests`：151 项通过；Python 编译、Shell 语法、`git diff --check` 均通过；`validate_readme_pair.py --primary README.md --secondary README_EN.md` 返回 PASS。隔离样例确认缺 `quota_groups` 的账号与健康账号同时保留，异常行不含 token 或虚构百分比；真实 Manager 文件读取 5 行全部 `ok`，模拟缺字段异常可按账号名称命中最近成功快照并标记 `cache_fallback` 与 `stale`。

- 2026-12-07 00:01 核对远端 `main` 为 `8e69e5933c217fe9235800e2727fdd35639a994e`，历史包含本次代码提交 `2400857`；GitHub Pages 对 `8e69e59` 的构建状态为 `built`。`curl` 抓取线上三页与本地 `docs/` 产物 SHA-256 逐一一致，线上概览快照时间为 2026-12-07 00:00，实际显示「Pro 套餐 · 独立周配额池」「无 5h 限制」「Sub2API · Pro · 数据 12-07 00:00」，目标完整邮箱命中为 0。
- 2026-12-06 23:54 `python3 -B -m unittest discover -s tests`：150 项通过；相关 Python 编译、Shell 语法与 `git diff --check` 通过。真实读取目标 Codex 账号返回 `plan_type=prolite`、仅 604800 秒周窗，归一化得到 `fiveh_exempt=True` 且无 `fiveh_text`；本地公开页出现「Pro 套餐 · 独立周配额池」「无 5h 限制」「只受 7 天周额度约束」，完整邮箱未出现。中英文 README 校验器仍报改动前已存在的目录树 `CLI` Token 差异，本次未处理。

- 2026-12-06 23:19 核对远端 `main` 为 `b7fa474db3fff3759d331cec6f0c1283bef724a6`（23:16 快照），GitHub Pages 最新构建 commit 为 `b7fa474`、状态 `built`；`curl` 抓取 https://insistgang.top/ai-quota-monitor/ 三页与 `docs/index.html`、`docs/history.html`、`docs/subscriptions.html` 的 SHA-256 逐一一致，线上概览快照时间为 2026-12-06 23:16；底账本轮新增 9 行，状态全部为 `ok`、无 `stale` 行，线上无「使用缓存」样式卡片。

- 2026-12-05 19:59 核对远端 `main` 为 `033105148169e676a145518c6c850bc3658237ae`（19:30 定时快照），GitHub Pages 最新构建 commit 为 `0331051`、状态 `built`；`curl` 抓取线上概览与 `docs/index.html` 的 SHA-256 一致，线上快照时间为 2026-12-05 19:30；底账 19:30 快照为 9 行且 `jief1099@gmail.com` 已重新出现。

- 2026-12-05 13:34 核对远端 `main` 为 `54377667a31504dc61a938d7ee1091959ca3b14a`，GitHub Pages 最新构建 commit 为 `5437766`、状态 `built`；`curl` 抓取 https://insistgang.top/ai-quota-monitor/ 三页与 `docs/index.html`、`docs/history.html`、`docs/subscriptions.html` 的 SHA-256 逐一一致，线上概览快照时间为 2026-12-05 13:33。

- 2026-11-30 00:50 核对远端 `main` 为 `b00012c`，GitHub Pages 构建状态为 `built`，线上概览快照时间为 00:50；本次未逐页核对哈希。

- 2026-11-29 23:25 UI 改版验收：147 项回归测试、`py_compile`、`bash -n` 均通过；本地预览截图确认卡片标题预留两行、同一行百分比与进度条对齐、主 meta 不再重复周用量；`grep` 确认 `docs/index.html` 与 `docs/history.html` 中 `Claude / GPT-OSS` 出现次数均为 0。`git ls-remote` 确认远端 main 为 `d98d452b864122c8996e39cab856c16466644290`；`gh api` 显示该 commit 的 Pages 构建 `built`；`curl` 抓取线上三页与 `docs/` 产物 SHA-256 逐一一致，线上快照时间 2026-11-29 23:24。快照本轮 9 行均新鲜（数据时间 11-29 23:24），无失败来源、无旧快照兜底。

- 2026-11-29 22:06 `--publish` 单轮采集未出现来源失败或「沿用上次快照」提示，12 行数据时间同为 11-29 22:01—22:02，底账新增 12 行。`git ls-remote` 确认远端 `refs/heads/main` 为 `9579618def3d7877aaa2084c61f0b2c8cc552074`；`gh api repos/insistgang/ai-quota-monitor/pages/builds/latest` 返回该 commit、状态 `built`（14:03:55Z building → 14:04:33Z built）；`curl` 抓取 https://insistgang.top/ai-quota-monitor/ 三页与 `docs/` 对应产物 SHA-256 逐一一致，线上概览快照时间为 2026-11-29 22:02。

- 2026-11-22 15:25 只查与 `--publish` 两轮采集均未出现来源失败或「沿用上次快照」提示，9 个来源数据时间同为 11-22 15:25；底账增至 11598 行（本次快照新增 9 行）。`gh api` 确认最新 Pages 构建 commit 为 `05b38b5`、状态 `built`（15:25:44 building → 15:26:19 built）；`curl` 抓取 https://insistgang.top/ai-quota-monitor/ 三页与 `docs/index.html`、`docs/history.html`、`docs/subscriptions.html` 的 SHA-256 逐一一致，线上概览快照时间为 2026-11-22 15:25。提交前工作区仅剩本 ROADMAP 一处待提交改动，已随本次提交一并写入。

- 2026-11-22 02:44 `85c253b` 推送后轮询 Pages 最新构建约 1 分钟转为 `built`；`curl` 抓取 https://insistgang.top/ai-quota-monitor/ 三页与 `docs/` 对应产物逐字一致，线上概览快照时间为 2026-11-22 02:43，底账增至 11508 行，工作区干净、无未推送提交。

- 2026-11-22 02:12 只查与 `--publish` 两轮采集均未出现来源失败或「沿用上次快照」提示，9 个来源数据时间同为 11-22 02:10；首次线上比对时 Pages 仍为 `building`（线上是 23:30 旧快照），等待构建完成后重新抓取 https://insistgang.top/ai-quota-monitor/ 三页，与 `docs/index.html`、`docs/history.html`、`docs/subscriptions.html` 逐字一致（`cmp`）；`gh api` 确认最新 Pages 构建 commit 为 `c0a29fd`、状态 `built`。

- 2026-11-18 14:49 本机 `agy` 1.5.10 的 `/usage` 返回 0 回合、0 token。14:44 快照含 6 个 Sub2API 账号和 2 个 CLI 共享池，均读取成功，原底账前缀不变。126 项测试、双语 README 校验和 launchd 入口检查通过。

- 2026-11-18 16:55 CLI 的 JSON 同时返回第三个组 Gemini 4 Argon（独立周额度 99.0%），旧实现按固定组名过滤导致漏采。改为动态映射组名后，16:54 快照为 6 个 Sub2API 账号加 3 个额度组，全部新鲜，底账前缀不变；129 项测试与双语 README 校验通过。

- 2026-11-17 19:19 `python3 -B -m unittest discover -s tests -q`：118 项通过；实际财务笔记解析确认年费、日期、合计和公开页内容。提交 `bc82f73` 推送后 GitHub Pages 构建状态 `built`，正式 `subscriptions.html` 可见 CodeBuddy、672.00 元、2027-11-17 到期、996 元/月、1036 元/月及 25 笔台账。本次只更新订阅页，不重新采集或改写其他额度快照。
- 2026-11-15 13:51 `validate_readme_pair.py --primary README.md --secondary README_EN.md`：PASS；`python3 -B -m unittest discover -s tests`：117 项通过（10 + 60 + 30 + 17，按文件核对与 README 描述一致）；README 中的命令、参数、路径与环境变量逐项对照 `quota_report.py`、`sub2api_quota.py`、`publish_runtime.py`、`scripts/*.sh` 与 `examples/com.leo.quota-report.plist` 核验；README 标注的文档最后核对时间为 2026-11-15。
- 2026-11-15 06:23 三张截图由 Playwright 对线上 https://insistgang.top/ai-quota-monitor/ 三个页面以 1440×900 视口、`--full-page` 整页拍摄，逐张人工查看确认内容完整、邮箱已打码、页面无 Grok 字样；像素尺寸用 JPEG SOF 标记解析复核，最大边均不超过 2000px；`validate_readme_pair.py`：PASS。
- 2026-11-15 06:14 线上 https://insistgang.top/ai-quota-monitor/ 三页实测 Grok 命中均为 0；`docs/index.html`、`docs/history.html`、`docs/subscriptions.html` 与线上响应逐字一致（`cmp`），页面生成时间为 2026-11-15 06:13；订阅页消费台账由 25 笔变为 24 笔，历史消费台账 KPI 同步为 24 笔。发布前已备份财务笔记到 `.tmp/finance-note-grok-removal/`，笔记所在 `~/Documents/knowledge` 为 git 仓库可回滚。
- 2026-11-15 06:12 `validate_readme_pair.py --primary README.md --secondary README_EN.md`：PASS；`python3 -B -m unittest discover -s tests`：117 项通过；`git grep -i grok` 在 README.md、README_EN.md、docs/project-design.md 已无命中，采集端四个文件 grep grok 无命中；仓库简介经 `gh api` 复核已更新。代码内剩余 Grok 字样仅三处：展示层名称过滤、订阅页图标映射与对应回归测试，均有保留理由。
- 2026-11-15 06:02 `validate_readme_pair.py --primary README.md --secondary README_EN.md`：PASS（语言互链、同步标记、代码块一致、链接集合一致、代码内技术 Token 一致、本地相对目标均存在）；`python3 -B -m unittest discover -s tests`：117 项通过；README 中的账号数（9）、底账快照区间（2026-08-19 起 1224 次）与测试数量均取自本地实际数据与运行结果。
