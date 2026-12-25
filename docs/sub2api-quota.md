# Sub2API 额度接入

监控器从已有 Sub2API 部署取得 Codex 与 MiniMax 的供应商额度，Kimi 改为直连官方额度接口（凭据仍放在 Sub2API，本机已登录的 Kimi Code Bar / Kimi Code 凭据优先），看板名称、CSV 历史、订阅账单和公开账号过滤保持不变。网关 Key 的余额、请求费用与供应商套餐额度各自独立；`/v1/usage` 的账单统计不参与套餐百分比计算。

## 数据流与权限

本机采集器通过已有 SSH 登录，把 `scripts/sub2api_quota_snapshot.py` 作为一次性 Python 脚本发送到服务器执行。服务器需有 Python 3、Docker，以及读取 `sub2api-db` 的管理权限；应用接口为同机 `127.0.0.1:8080`。无需额外服务、公开端口或定时任务。

SQL 连接强制只读。脚本读取数据库持久化的 JWT 签名密钥和管理员身份摘要，在服务器进程内生成 180 秒有效的认证。管理员认证、模型凭据及密码摘要不写入输出，不复制到 Mac。请求限制为固定 GET 路径、固定官方用量地址，不接受任意 URL；不跟随跳转，并保持 HTTPS 证书验证。

MiniMax 直连官方 `https://api.minimaxi.com/v1/api/openplatform/coding_plan/remains`（国际站为 `api.minimax.io`）：服务器侧从 Sub2API 数据库读取该账号保存的官方 Key 后发起一次 GET，主机只允许官方域名，路径固定。官方响应里 `model_name` 为 `general` 的条目才是编码套餐额度，`video` 是独立额度池、不计入；自 2026-06-01 起 `current_interval_*_count` 恒为 0，只有 `current_interval_remaining_percent` 与 `current_weekly_remaining_percent` 可用，分别对应 5 小时窗与周窗。

Kimi 直连官方 `https://api.kimi.com/coding/v1/usages`：服务器侧从 Sub2API 数据库读取该账号保存的 API Key 后发起一次 GET，只读额度状态，不刷新凭据、不发送模型任务、不消费重置券。本机 Kimi Code Bar（`~/Library/Application Support/KimiCodeBar/credentials.json`）与 Kimi Code CLI 已登录的凭据也会被读取，同一账号以本机数据为准（按业务账号 id 对齐）；过期令牌直接跳过，不做刷新，也不改写 App 的凭据文件。官方响应里的 `usages.limit_month_total` 是月额度、`usages.limit_5h` 是 5 小时窗，顶层 `usage` 是官方遗留的 7 天窗口（一直未用满），监控器不采用。

OpenAI 单独在服务器读取 Sub2API 当前账号的访问令牌，向官方 `/backend-api/wham/usage` 发一次 GET。这样可避开管理面板查询可能通知自动重置、通用 usage 可能发送模型探针的路径。监控器不刷新 OpenAI 令牌，也不调用额度重置、重置券消费或模型生成接口。当前部署使用 RN 直连出口；此读取路径不复制本机代理或 OAuth 缓存。

## 私有配置

配置默认位于 `~/.cache/ai-quota-monitor/sub2api.json`，权限应为 `0600`。文件只保存 SSH 别名、账号 ID、平台和原看板名称，不保存密钥。可用 `QUOTA_SUB2API_CONFIG` 指向其他绝对路径。

以下仅为结构示例，账号 ID、SSH 别名和名称需按实际部署填写：

```json
{
  "version": 1,
  "enabled": true,
  "ssh_host": "YOUR_SERVER",
  "accounts": [
    {"id": 101, "platform": "openai", "collector": "codex_auth", "name": "Codex · account@example.invalid"},
    {"id": 102, "platform": "minimax", "collector": "minimax", "name": "MiniMax"}
  ],
  "unmapped_accounts": []
}
```

支持的 collector 为 `codex_auth`、`kimi_mine`、`kimi_shared`、`minimax`。已存在的 `antigravity` 映射会自动跳过；无需手动改配置或把账号加回服务器。Antigravity 独立通过[本机 CLI](project-design.md#3-各数据源如何取数)采集。同一个 Codex collector 可对应多个账号。实际接入时，应先核对服务器账号身份，再复用现有 CSV 中的完整名称；历史仍按名称分组，改名会影响历史曲线的连续性，公开页通过 `finance.json` 的 `public_replacements` 映射脱敏名。

已停用账号不再放入配置，公开过滤名单与公开替换规则继续生效。一个 collector 被配置覆盖后，应列全该来源需要展示的账号。

## 窗口与失败语义

- OpenAI 按明确的 18000／604800 秒窗口区分 5h 与 7 天，不按 primary／secondary 的位置猜测。只有周窗的套餐不会出现虚构的 5h 值。
- OpenAI 的 `plan_type` 为 `pro`、`prolite` 或 `promax`，且响应确有周窗、没有短窗时，行内标记 `fiveh_exempt`：终端和卡片明确显示「Pro 套餐无 5h 限流窗」，备注中的套餐名统一显示为 Pro。Plus 等非 Pro 套餐只有周窗时不套用这个结论；Pro 套餐若实际返回短窗，仍按真实短窗显示。
- Kimi 只采用官方返回的月额度与 5 小时窗，不采用遗留的 7 天窗口；月额度重置时间跨年时带年份显示。MiniMax 只采用本次返回的 `tiers`，不把旧 `extra` 中已缺失的周窗当作刷新成功。允许供应商返回超出 100% 的真实已用值；剩余显示为 0，进度条限制在 100% 内。
- MiniMax 从官方接口取 5h 与周窗口：官方没有返回的窗口不补 0%，卡片退化为只展示 5h 窗口。
- 未返回的周额度显示 `—`，不填成 0%。没有任何可识别窗口、认证失败或数据无效时显示异常。
- 超过五分钟、时间未知、时间明显超前或周窗口已过期的样本标为旧数据。过期短时窗口不会覆盖仍有效的周数据。
- 只重试失败或过期的 Sub2API 账号，新鲜成功账号不会重复请求。Sub2API 来源失败时不会切到本机 CLI。
- 配置损坏时命令行停止写入；实时看板保留旧数据并标为缓存，不更新采集时间或追加历史。

## 使用与配置开关

```bash
python3 quota_report.py --json
python3 quota_report.py --html
```

本项目仍需要有效的 Sub2API 配置；把私有配置的 `enabled` 改为 `false` 会停止整轮采集。不要覆盖 CSV 或公开过滤名单。

本地静态页与公开预览沿用邮箱打码和原有公开授权规则。更换数据源不修改现有 launchd 计划；公开页面继续走原发布流程。

## 验证入口

```bash
python3 -B -m unittest discover -s tests -p 'test_sub2api*.py' -q
python3 -B -m unittest discover -s tests -q
python3 -m py_compile quota_report.py sub2api_quota.py scripts/sub2api_quota_snapshot.py
```

服务器实现与路由核对基于 Sub2API `2380713bfaa6e49783c28d604bc9c2200602e7cc`。升级 Sub2API 后，应重新核对认证与查询副作用，不能把 GET 方法本身当作无模型请求、无重置行为的保证。
