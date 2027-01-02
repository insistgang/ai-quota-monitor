# 云端额度看板

[登录 OPS 查看额度](https://ops.insistgang.top/ai-quota-monitor/) · [每日消耗](https://ops.insistgang.top/ai-quota-monitor/history.html) · [订阅账单](https://ops.insistgang.top/ai-quota-monitor/subscriptions.html)

## 使用

时间均按北京时间。账号卡片的「数据」是来源观测时间，页头「更新于」是三页共同的快照时间。两者可能不同。

| 操作 | 采集 | 写入云端底账 | 更新三页 |
| --- | --- | --- | --- |
| 每小时的 30 分，包括凌晨 | 9 个账号 | 是 | 仅每日 08:30，或补发错过的定时版本 |
| 页面右上角「刷新额度」、`quota-now`、`./publish.sh` | 9 个账号 | 是 | 立即 |
| `bash scripts/quota-check.sh --check` | 9 个账号 | 否 | 否 |
| `python3 cloud_client.py latest` | 读取最近一次采集 | 否 | 否 |
| `quota-doctor` | 只读服务状态 | 否 | 否 |
| 打开页面、回到前台、页面每分钟检查版本 | 只读已发布版本 | 否 | 否 |

查询会更新 Manager 自身的额度文件。`--check` 也会尝试更新操作端的最近成功缓存。网页刷新、定时采集和命令行发布共用一个云端任务。重复点击合并，间隔过短返回 429。采集期间关闭页面，任务仍会完成。重新打开页面即可查看结果。浏览器会保留当前页面、筛选条件、日期和账单展开状态。

生产部署使用 `--swarm` 并行执行固定的只读采集任务。中转站和 Manager 分别批量读取各自账号，两个直连请求独立执行。使用 `--workers 1` 可以串行诊断。采集不调用语言模型，不发送提示词，不消费额度重置券。

OPS 总台的额度摘要通过 `/feed-cache/f/quota` 获取最近一次采集的汇总，沿用原有的统计字段和登录校验，只传递时间和计数。它按小时变化，独立看板的三页仍遵守 08:30 和手动发布规则。总台自身的外链和日历由另一个项目维护。

## 9 个账号

| 来源 | 云端读取方式 | 校验 |
| --- | --- | --- |
| 3 个 ChatGPT / Codex | 通过中转站的受限 SSH 入口查询供给方用量 | 按账号 ID、平台和窗口时长匹配。只有周窗的 Pro 账号不补造短窗 |
| 3 个 Gemini | 阿里云运行与 Mac 同版的 Linux `am refresh`，读取 Antigravity Manager 的三个 Gemini 共享池 | 对照每个账号的实际观测时间，未刷新的文件不能计为本轮成功 |
| Kimi 主账号 | Kimi Bar 采用短期 OAuth 登录。云端通过中转站已保存的同账号长期 API Key 查询 Kimi 官方接口 | 迁移时比对业务用户 ID、月窗和 5 小时窗的用量及重置时间。此后每轮比对用户 ID |
| Kimi 副账号 | 使用 Kimi Bar 已配置的 API Key，阿里云直连官方额度接口 | 只采纳月窗和 5 小时窗，按固定映射进入原历史曲线 |
| 1 个 MiniMax | 使用原 Mac 上的 MiniMax 官方 API Key，阿里云直连 `coding_plan/remains` | 只取 `general` 的周窗和 5 小时窗 |

实际账号名称只存在于私有配置和私有底账。使用 [映射示例](../examples/cloud-accounts.example.json) 时替换所有占位值，尤其要保持历史名称一致。Kimi 的两条映射也可全部设为 `via=bar`，分别提供 `kimi_mine.key` 和 `kimi_shared.key`。从中转站移出某个账号时同步调整中转站只读清单。主账号在新 Key 能返回业务用户 ID 时继续校验该 ID。桌面短期登录和浏览器 Cookie 不作为云端配置。

## 部署边界

- `/opt/ai-quota-monitor/current` 指向只读程序版本。`scripts/deploy-cloud.sh` 按文件清单上传程序、界面资源和服务定义。它不会上传 Git 历史、私有目录、桌面缓存、导出的账号备份或本机 SSH 私钥。
- `/etc/ai-quota-monitor/` 由 root 管理，目录权限 `0750`，组为 `ai-quota`。`accounts.json`、`finance.json`、`public-hidden-accounts.json`、`subscriptions.md`、`service.env`、直连 Key 和 SSH 连接配置均在此处，应用只读，文件权限 `0640`。Key 文件各为单行，不要将 Key 写入命令行、仓库、浏览器或日志。
- `/var/lib/ai-quota-monitor/` 仅服务用户可读写，权限 `0700`。这里保存 Manager 自有目录、专用中转站身份、`quota-log.csv`、`last-good.json`、`latest.json`、`state.json` 和版本化页面。历史导入保留旧记录，原先七列的历史按旧算法记为周窗，已有第八列的记录保留原窗口。
- 账单来源是云端 `subscriptions.md`。迁移只带入页面使用的订阅、台账、汇总、非 AI 续费和授权展示的预存信息，迁移时核对脱敏后的订阅页与原结果一致。以后在服务器更新此文件和所需脱敏映射。Mac 上的财务笔记不会自动覆盖云端。
- Nginx 的 HTTPS 路径 `/ai-quota-monitor/` 继承 OPS 的登录校验。网页服务只接收 `/run/ai-quota-monitor.sock` 的请求，未开放新的公网端口。网页只能读取三页、匿名统计和刷新状态。刷新要求同源 POST、固定请求头和空 JSON 对象，不能传入账号、脚本或目标地址。
- `cloud_server.py` 的服务循环按 `Asia/Shanghai` 判断最近的整小时半点。systemd 负责进程自启与重启。只开启 socket 无法保证无访客时准点采集，`ai-quota-monitor.service` 和 `ai-quota-monitor.socket` 都必须启用。重启后只补当前遗漏时段，不回填离线期间的虚拟用量。
- 旧 GitHub Pages 作为公开镜像。云端发布不调用 Git、不修改旧 Pages，也不向浏览器提供 SSH、API Key 或原始账号文件。每批发布在 `pages/<release>/mirror/` 额外渲染一份脱敏三页：同一时戳、无同源刷新控件，页顶指向云端看板。镜像页只经 `cloud_client.py --server mirror`（SSH 只读导出）读取。

### 公开镜像同步（旧 GitHub Pages）

推荐在云端由独立 systemd 单元 `ai-quota-mirror.path` / `ai-quota-mirror.timer` 触发 `deploy/cloud/sync-github-mirror.py`：监听 `/var/lib/ai-quota-monitor/state.json`，仅当 `release` 变化时读取已验证的 `mirror/` 三页，通过仅限本仓库的 Deploy Key（`/etc/ai-quota-monitor/github-mirror.key`，`root` 独占，`ai-quota` 服务用户不可读）推送至 GitHub `main`，无需 Mac 开机。

若改由操作 Mac 同步，也可安装 `com.leo.quota-mirror`，每小时第 45 分取回云端当前发布批次，覆盖 `docs/index.html`、`docs/history.html`、`docs/subscriptions.html`，内容有变化才 `git commit --only` 并推送 GitHub Pages。两种方式不要同时启用。

```bash
bash scripts/install-mirror-launchd.sh   # 安装 /Users/<user>/.local/bin/quota-mirror 与 plist
launchctl kickstart "gui/$(id -u)/com.leo.quota-mirror"   # 立即跑一次
python3 cloud_client.py mirror           # 只查看当前批次时戳与页面大小
python3 publish_runtime.py --mirror      # 手动同步（等同 launchd 入口）
```

日志在 `~/Library/Logs/ai-quota-monitor/mirror.stdout.log` 与 `mirror.stderr.log`。镜像页由云端生成后不可再改写，导出端会拒绝带 `quotaRefresh` 或时戳不符的页面。Mac 未开机时旧地址停在最后一次同步的快照，下次开机后的第一个第 45 分会补齐。

## 部署与维护

### 首次准备

1. 使用支持 Python 3.10+、时区数据、systemd、OpenSSH 和 Nginx 的 Linux 主机。建立系统用户及同名组 `ai-quota`，主目录为 `/var/lib/ai-quota-monitor`，登录 shell 设为 `/usr/sbin/nologin`。创建上述私有目录。部署前备份现有底账和配置。
2. 从 [Antigravity Manager 发布页](https://github.com/lbjlaq/Antigravity-Manager/releases/tag/antigravity-manager) 获取与桌面匹配、经校验的 Linux CLI。在服务账号下使用管理器提供的登录或导入功能，确认三账号的 `am refresh` 均可用。迁移临时文件只在受保护的临时目录中存在，导入后及时清除。不要运行会打印完整凭据的列表命令。
3. `service.env` 至少设置 `QUOTA_ORIGIN=https://ops.insistgang.top` 和 `ANTIGRAVITY_MANAGER_BIN` 的实际绝对路径。若 Manager 需要出口代理，可配置服务器已有的本机回环代理及 `NO_PROXY=localhost,127.0.0.1`。Kimi 和 MiniMax 官方接口仍使用直连。
4. 按上表准备私有映射和 Key，保持 `finance.json` 中显式的 `public_replacements` 映射和 `public-hidden-accounts.json` 的过滤名单。云端会拒绝发布与隐藏名单冲突的九账号清单。脱敏配置无效或账单无法解析时，不切换页面。
5. 在云端服务用户下生成独立的 SSH 身份，仅将公钥用于下述中转站入口。`relay.conf` 的固定别名为 `quota-relay`，指定 `User ai-quota-feed`、`IdentityFile`、`IdentitiesOnly yes`、`UserKnownHostsFile` 和 `StrictHostKeyChecking yes`。通过已经信任的管理通道核对并固定主机公钥。

### 中转站入口

在原有 Sub2API 主机的私有临时目录中放置 [deploy/relay](../deploy/relay/) 下的文件、[查询脚本](../scripts/sub2api_quota_snapshot.py)、云端服务公钥 `relay.pub`、仅含云端实际出口 IP 的 `client-ip` 及 `accounts.json`。这里的 `accounts.json` 是**仅限中转站**的数组，每项只含 `id` 和 `platform`，应与云端 `via=relay` 的记录完全一致。

```json
[{"id":101,"platform":"openai"},{"id":102,"platform":"openai"},{"id":103,"platform":"openai"},{"id":104,"platform":"kimi"}]
```

用管理权限运行 `bash install.sh`。入口按来源 IP 和强制命令约束专用公钥。无特权的 `ai-quota-feed` 用户只能向本机 Unix socket 读取一次固定的额度结果，不加入 Docker 组，不接收远端脚本或账号参数。systemd 按连接调用固定查询脚本，SQL 强制只读，不读取管理员签名材料。安装器遇到不同的既有身份会停止，密钥轮换需单独安排。日常更新云端程序无需重装该入口。

### 部署应用

在已配置管理 SSH 别名的操作端运行。首次接入 OPS 或修改 Nginx 片段时才执行第二行，它会备份原站配置并通过 `nginx -t` 后平滑加载。

```bash
./scripts/deploy-cloud.sh aliyun
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes aliyun 'bash -s' < deploy/cloud/connect-ops.sh
```

曾部署过 `projects.insistgang.top` 旧镜像的主机，可以执行 `ssh aliyun 'bash -s' < deploy/cloud/redirect-legacy.sh`。脚本只对旧镜像的看板根路径及三个 HTML 入口做 302 跳转，保留原始文件和其余路径。原 Nginx 配置位于 `/opt/ai-quota-monitor/legacy-backup-*`。它不修改 DNS 或 GitHub Pages。

随后在 Mac 切换本机入口。安装器先读取云端健康状态，成功后备份原命令与 plist，停用 `com.leo.quota-report`，并写入私有 `cloud.json`。已迁移的 Mac 不需要重复运行安装器。

```bash
./scripts/install-cloud-client.sh aliyun
quota-doctor
python3 cloud_client.py latest
```

### 排查与回退

```bash
ssh aliyun 'systemctl is-enabled ai-quota-monitor.service ai-quota-monitor.socket'
ssh aliyun 'systemctl is-active ai-quota-monitor.service ai-quota-monitor.socket'
ssh aliyun 'journalctl -u ai-quota-monitor.service -n 20 --no-pager -o cat'
ssh aliyun 'curl -fsS --unix-socket /run/ai-quota-monitor.sock http://localhost/api/state'
```

- 对照 `collected_at` 和 `published_at` 区分本轮入账与对外发布。延迟超过 5 分钟会有提示。`outcome=partial` 时看卡片的缓存标记和日志中按平台统计的失败数。只读取服务状态不会触发采集。
- 一张卡失败时保留同来源的最近成功值和原时间，标为缓存。没有缓存时显示失败。陈旧样本不参加消耗计算。整批失败时保留原页面和底账。三个页面全部验证后才原子切换版本。
- 程序回退时将 `current` 原子指回已验证的旧发布目录，并重新启动服务。若改过服务单元，同步恢复对应的 `.service` 和 `.socket` 后执行 `systemctl daemon-reload`。Nginx 原配置在 `/opt/ai-quota-monitor/nginx-backup-*`。先核验配置再 reload。
- 公开镜像异常时先 `launchctl bootout "gui/$(id -u)/com.leo.quota-mirror"` 停用任务，旧 GitHub Pages 保留上一份已推送快照；云端看板不受影响。Mac 已关机的场景下，开机后第一个第 45 分会补上。
- 切回旧 Mac 发布链路前，先停止云端服务与 socket，恢复 `~/.cache/ai-quota-monitor/before-cloud.*` 中备份的命令、原 plist 和原有配置。新装的 `cloud.json` 可改名留存。再对 `gui/用户UID/com.leo.quota-report` 执行 `launchctl enable` 并加载原 plist。旧模式会向 GitHub 推送，切换前先确认需要恢复公开发布。

### 回归验证

```bash
python3 -B -m unittest discover -s tests -q
node --test tests/*.test.cjs
BROWSER_CHANNEL=chrome node --test tests/*.browser.cjs
```

浏览器回归需要本机已有 Playwright 和 Chrome，使用合成卡片与模拟接口。生产验收还需核对匿名访问被拦截、登录后三页时间一致、按钮能产生一批九条记录、只查不更新页面、次小时采集只入账以及每日发布时点。

## 首次迁移验收记录

2027 年 1 月 1 日，北京时间。

- 原底账 16,867 条记录逐行校验一致，9 个账号沿用原历史名称。订阅页按原脱敏规则渲染后与迁移前一致。
- 01:30 至 09:30 的 9 轮计划采集共写入 81 条有效记录，每轮均为 ChatGPT 3、Gemini 3、Kimi 2、MiniMax 1。观察期间云端服务没有重启。
- 08:30:09 三页同时切换版本。09:30:10 的新采集只更新底账和 OPS 摘要，登录后确认三页仍显示 08:30:09。旧 Mac 计划任务保持停用。
- 登录后的网页按钮和 `quota-now` 均完成过 9/9 刷新。三个并发请求合并为一轮，底账增加九条。匿名读取页面、查看刷新状态、读取总台摘要及提交刷新均收到 HTTP 401。
- 共通过 217 项 Python 测试、31 项 Node 测试和 5 项浏览器回归。云端 23 项专用测试另在部署主机的 Python 3.10 下通过。
