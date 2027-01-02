<p align="center">
  <a href="./README.md">简体中文</a> · English
</p>

<!-- README_SYNC: source=working-tree; updated=2027-01-01 -->

# <img src="./docs/apple-touch-icon.png" width="34" height="34" alt="Leo"> AI Quota Monitor

[Cloud dashboard (sign-in required)](https://ops.insistgang.top/ai-quota-monitor/) · [Daily usage](https://ops.insistgang.top/ai-quota-monitor/history.html) · [Subscriptions](https://ops.insistgang.top/ai-quota-monitor/subscriptions.html) · [Public demo](https://insistgang.top/ai-quota-monitor/demo.html) · [Deployment and rollback](docs/cloud.md)

Check remaining quota, five-hour limits and reset times across AI accounts. The main window is monthly for Kimi and weekly for the other supported providers. The dashboard separates active limits from missing or stale data.

[![Synthetic dashboard with usage rings, remaining quota and provider filters](docs/assets/demo-overview.png)](https://insistgang.top/ai-quota-monitor/demo.html)

Select the **Leo mark** to return to the overview. Select an account icon or name to view its daily usage, or select a status total to filter the cards. Select it again to clear the filter. Account totals and reset reminders follow the cards. The public site passes the masked display label temporarily within the current tab and keeps it out of the URL.

## Cloud deployment

The Alibaba Cloud service collects nine accounts at **30 minutes past every hour, Beijing time**, and publishes all three pages at **08:30**. The top-right 刷新额度 button collects and publishes immediately. Concurrent requests join the same run. Opening a page only reads the published snapshot. The server operates independently of the Mac.

| Accounts | Production source |
| --- | --- |
| 3 ChatGPT | Read-only quota feed from the relay |
| 3 Gemini | Three shared pools managed by Antigravity Manager on Linux |
| 2 Kimi | The two Kimi Bar accounts. The primary uses the verified matching account key on the relay. The secondary uses its Bar API key |
| 1 MiniMax | The official coding plan API using the key migrated from the Mac |

After cutover, `quota-doctor` checks service health, `python3 cloud_client.py latest` reads the latest sample, and `bash scripts/quota-check.sh --check` requests a live inspection without publishing. `quota-now` and `./publish.sh` refresh the cloud site. See the [cloud operations guide](docs/cloud.md) for setup, private files and recovery.

## Public mirror on the old address

Each cloud release also renders a **public mirror** batch: same redaction, same publication timestamp, no same-origin refresh control, and a notice linking to the cloud dashboard. On the operator Mac, the hourly `com.leo.quota-mirror` job at minute 45 reads the current release, rewrites the three `docs/` pages, and commits and pushes GitHub Pages only when they changed. Install or run it by hand:

```bash
bash scripts/install-mirror-launchd.sh   # install the hourly job first
python3 publish_runtime.py --mirror      # run one sync (wrapped by quota-mirror)
```

The mirror only reads the current cloud release and never recollects providers. While the Mac is offline, the old address keeps the last synced snapshot.

## Try the example first

The [interactive demo](https://insistgang.top/ai-quota-monitor/demo.html) contains six fictional accounts, a 30-day calendar and a sample ledger. It requires no sign-in and reads no local accounts, caches or financial files. The interface is in Chinese.

| Question | Try this |
| --- | --- |
| Which account has room left? | Select Codex, sort by remaining quota descending and select 余量偏低 to see Demo A. |
| Can a short window run out first? | Reset the filters and select 限流或耗尽. The example Kimi account still has monthly quota but its five-hour window is full. |
| Why is a date empty? | In 每日消耗, select an account and inspect the gray slot for a missing day. |
| Why is net spend lower? | Select 2026-12 in 订阅账单. The sample records CNY 129 in charges and CNY 19 in offsets, giving CNY 110 net. |

## Quick start

Python 3.10+ and its standard library are sufficient. You can also open [docs/demo.html](docs/demo.html) directly in a browser.

```bash
git clone https://github.com/insistgang/ai-quota-monitor.git
cd ai-quota-monitor
python3 quota_report.py --demo
open quota-demo.html
```

The last line is for macOS. On other platforms, double-click the generated file. Pass a path after `--demo` to choose the destination. The file works offline. All screenshots here use synthetic data.

### Daily usage

[![Seven days of active account counts with daily details](docs/assets/demo-history.png)](https://insistgang.top/ai-quota-monitor/demo.html#history)

The 7- and 30-day views use calendar days ending on the latest ledger date. The combined chart counts accounts with positive observed usage. Select one account to see changes in percentage points of its main allowance. Select a bar to inspect a date, then select it again to clear the date filter.

- Weekly and monthly windows are separate. Historical entries with ambiguous windows are labeled separately.
- ↺ indicates a reset. Usage is calculated in segments before and after it. An asterisk means only changes since the first snapshot of that day are included.
- Blank slots may lack comparable readings. The chart does not fill in account usage for them.

### Subscriptions and billing

[![Monthly charges, offsets, net spend and dated ledger entries](docs/assets/demo-subscriptions.png)](https://insistgang.top/ai-quota-monitor/demo.html#subscriptions)

Recurring estimates come from the subscription notes. The monthly analysis only uses dated CNY amounts in the displayed ledger. Zero-cost gifts add no spend. Foreign amounts without explicit CNY charges are excluded. A comparison requires consecutive months with recognized amounts. Annual charges are counted once. Prepaid balances and future payment schedules stay separate.

## Legacy local collection and GitHub Pages

The following setup applies to installations without an enabled `~/.cache/ai-quota-monitor/cloud.json`. For cloud deployments, see the operations guide above.

The public pages show masked snapshots. The page timestamp is the generation time. Each card can show a separate source timestamp. Opening a page never starts collection. The overview preserves filters when a new snapshot arrives. History and subscription pages offer a reload prompt.

To collect real data you also need the private Sub2API mapping at `~/.cache/ai-quota-monitor/sub2api.json` (mode `0600`). When it is missing, the program fails loudly with exit code 2 instead of publishing an empty snapshot. The configuration structure and the server permissions are described in [Sub2API quota access](docs/sub2api-quota.md) (Chinese).

Antigravity is optional. Install Antigravity Manager as the system user running the monitor; no Sub2API account is needed for this source. The monitor calls the manager's `am refresh` (a read-only quota query), then reads the account files under `~/.antigravity_tools/`, giving each account a card for its Gemini shared pool. When the manager is unavailable it falls back to the signed-in `agy` CLI, which only reports the currently active account.

Common commands:

```bash
python3 quota_report.py            # terminal table
python3 quota_report.py --json     # machine-readable output
python3 quota_report.py --log      # append a snapshot to quota-log.csv (daily ledger)
python3 quota_report.py --html     # render quota-dashboard.html
python3 quota_report.py --serve    # local server mode: http://127.0.0.1:8788 with a refresh button
./publish.sh                       # collect + render public pages + push to GitHub Pages
```

The remaining flags:

| Flag | What it does |
| --- | --- |
| `--public-html <path>` | Renders the masked public pages; also writes `history.html` and `subscriptions.html` next to it |
| `--port <port>` | Used with `--serve`, default `8788` |
| `--retry-failures <n>` | Extra retries for unhealthy sources |
| `--retry-delay <seconds>` | Delay between retries, default `15` |
| `--max-unhealthy <n>` | Cancel this write when more than n sources failed and at least one has no usable cache; a negative value disables the limit |

## Legacy local configuration

The program ships without any credentials. Every private configuration lives under `~/.cache/ai-quota-monitor/` on your machine with mode `0600`, and none of them enters the repository:

| File | Purpose | Behaviour when missing |
| --- | --- | --- |
| `sub2api.json` | SSH alias, account IDs, platforms and display names | The command fails and exits without writing anything |
| `public-hidden-accounts.json` | Accounts that must not be published | Public page generation stops |
| `finance.json` | Path to the finance note and the public masking map | Public page generation stops |
| `last-good.json` | The last valid snapshot for each source | Failed reads have no fallback and are still subject to the failure limit |

Paths and behaviour can be overridden with environment variables:

| Variable | Purpose | Default |
| --- | --- | --- |
| `QUOTA_SUB2API_CONFIG` | Path to the Sub2API config | `~/.cache/ai-quota-monitor/sub2api.json` |
| `QUOTA_PUBLIC_HIDDEN_ACCOUNTS` | Path to the hidden-account list | `~/.cache/ai-quota-monitor/public-hidden-accounts.json` |
| `QUOTA_FINANCE_CONFIG` | Path to the finance config | `~/.cache/ai-quota-monitor/finance.json` |
| `QUOTA_FINANCE_MD` | Path to the finance note (Markdown) | The `finance_md` field inside `finance.json` |
| `QUOTA_LAST_GOOD` | Path to the last successful snapshot cache | `~/.cache/ai-quota-monitor/last-good.json` |
| `QUOTA_MONITOR_HOME` | Repository root (used by the launchd entry) | `~/Desktop/个人工具/ai-quota-monitor` |
| `QUOTA_RUNTIME_BIN_DIR` | Where the launchd entry is installed | `~/.local/bin` |
| `QUOTA_PYTHON_BIN` | Python interpreter to use | `python3` |

If the configured finance note is missing or yields no billing records, publication stops and retains the last public snapshot.

## Legacy local sources

| Source | How it is read |
|---|---|
| Kimi for Coding (two accounts) | The official Kimi quota endpoint `coding/v1/usages`: local Kimi Code Bar / Kimi Code credentials first, the remaining accounts queried on the server with the credentials stored in Sub2API; reads the monthly limit and the 5h window, the legacy 7-day window is no longer reported |
| Codex (OpenAI accounts) | Official usage endpoint using the current Sub2API credentials inside the server; 5h and 7-day windows are separated by their real duration, and Pro plans with only a weekly window are explicitly marked as having no 5h rate limit |
| MiniMax | The official MiniMax quota endpoint `coding_plan/remains` with the official key stored in Sub2API; reads the 5h and weekly windows, the video pool is not part of the coding plan |
| Antigravity (Gemini) | Account files of the local Antigravity Manager, per account, using the weekly and 5-hour windows and reset times it actually reports; falls back to the signed-in CLI, while an account missing `quota_groups` becomes an explicit error and uses the cache instead of silently disappearing |
| Non-AI services (such as `ikuuu`) | Expiry dates read from the private finance notes, surfaced on the subscriptions page and in urgent reminders |

The legacy local workflow covers six Sub2API accounts (Kimi ×2, Codex ×3, MiniMax ×1, with the Kimi and MiniMax quotas read straight from the official endpoints) and the Gemini shared pool of the three Google accounts owned by Antigravity Manager — nine cards in total. The Claude / GPT-OSS pool of each account is still collected but hidden by the display layer, so it no longer appears in history either. Older Antigravity history stays separate from the new readings. Doubao is no longer collected for quota, but its membership still shows its expiry on the subscriptions page — it does not appear on the quota board or in daily spend.

## Legacy macOS scheduling (launchd)

```bash
./scripts/install-launchd-runtime.sh
cp examples/com.leo.quota-report.plist ~/Library/LaunchAgents/
# replace /Users/YOURNAME in the plist with your own path
launchctl load ~/Library/LaunchAgents/com.leo.quota-report.plist
```

By default it runs **hourly from 9:30 to 23:30** (15 runs a day). launchd calls `~/.local/bin/quota-publish` (deliberately not in a Documents folder, to avoid macOS TCC interception), which opens the single `publish_runtime.py` inside the repository and runs collection, CSV writing, the three HTML pages and the push. Running `./publish.sh` by hand enters the same Python entry point, so there is exactly one publishing path.

A few things to know:

- `/Users/YOURNAME` appears three times in the plist (entry script and both log paths); replace all of them
- The entry script assumes the repository lives in `~/Desktop/个人工具/ai-quota-monitor`; if you cloned it elsewhere, point `QUOTA_MONITOR_HOME` at it
- Missed runs while the Mac sleeps are caught up after wake; during shutdown nothing runs, and the next scheduled time takes over after login
- launchd writes stdout/stderr to `~/Library/Logs/ai-quota-monitor/`, which the install command creates for you. Keep the entry point and the logs out of `Documents`, otherwise macOS TCC/System Policy can block the script before it even starts

## Privacy and security

- Sub2API queries run inside the server; the official Kimi and MiniMax keys are only used on the server side, and the local Kimi credentials are read as they are — never refreshed or written back; Antigravity only reads the Antigravity Manager account files and the result of the read-only `am refresh`, never the OAuth credentials (`am list --json` carries tokens and is not called)
- The collector keeps keys and sign-in material out of logs and snapshots. The relay only returns approved quota fields and needs no administrator session
- The local dashboard, the live server and the public pages mask emails by default (for example `f***@163.com`); public pages additionally apply `public_replacements` from `finance.json` to strip real names, bank names and private account nicknames, while the local ledger keeps the original identifiers for continuous statistics
- `quota-log.csv` and `quota-dashboard.html` contain your usage data and are excluded by `.gitignore`, so they cannot leak into the repository

## Semantics and limits

- The main window is weekly or monthly. Remaining quota is 100 minus usage, floored at zero. The mean gives equal weight to fresh main windows and cannot be converted into a combined request count.
- The 5-hour window never counts towards "daily spend", otherwise one usage burst would be counted twice
- The watch list includes main windows at 20% remaining or less and short windows at 80% usage or more. Only full windows count as exhausted. Cached, stale and failed sources need verification and are excluded from the mean.
- When collection fails, the last valid snapshot is kept and labelled with the failure reason — no pretending to be live, and no writing it as 0%
- GitHub pushes start over HTTPS. On a connection timeout or interrupted handshake, the second attempt uses [SSH on port 443](https://docs.github.com/en/authentication/troubleshooting-ssh/using-ssh-over-the-https-port). If that connection is unavailable, the final attempt uses HTTPS. Each attempt has a 60-second timeout. The next scheduled run picks up any unsent commits.
- The fallback uses the local SSH identity and trusted host key for `github.com`. It never accepts new keys automatically. Repository access denials and branch conflicts stop the push. See `launchd.stderr.log` for timestamps, transports and Git errors.

## Tech stack and requirements

| Piece | Where it is used | Notes |
| --- | --- | --- |
| Python 3.10+ | `quota_report.py`, `sub2api_quota.py`, `publish_runtime.py` | Standard library only, no `pip install` |
| Bash | `publish.sh`, `scripts/*.sh` | Manual publishing and the launchd entry |
| SSH | From your machine to the Sub2API server | Non-interactive login that runs the restricted query script there |
| Sub2API | The quota source | The server needs Python 3, Docker and permission to read `sub2api-db` |
| Antigravity Manager / `agy` (optional) | Local Antigravity quota | Manager account files plus a read-only `am refresh`; the CLI is the fallback |
| macOS launchd | Scheduled publishing | Hourly from 9:30 to 23:30 |
| GitHub Pages | The three public pages | Built from the `docs/` directory of the `main` branch |

## Repository layout

```text
ai-quota-monitor/
├── cloud_server.py              # private site behind OPS sign-in
├── cloud_runtime.py             # collection, publishing and job coordination
├── cloud_sources.py             # concurrent reads for nine accounts
├── cloud_client.py              # SSH inspection and publishing client
├── deploy/                      # cloud and relay service definitions
├── quota_report.py              # quota aggregation, daily math, HTML rendering
├── quota_demo.py                # synthetic demo fixtures
├── dashboard/                   # inline page styles and scripts
├── agy_quota.py                 # local Antigravity quotas (Manager account files + CLI fallback)
├── kimi_quota.py                # direct Kimi quota reads with local Kimi Code Bar / Kimi Code credentials
├── sub2api_quota.py             # private mapping, SSH reads, window validation, per-account retry
├── publish_runtime.py           # the single render, commit and push flow
├── publish.sh                   # manual publishing entry point
├── scripts/
│   ├── sub2api_quota_snapshot.py    # restricted usage query inside the server, returns no credentials
│   ├── quota-publish-launchd.sh     # stable launchd entry point outside Documents
│   └── install-launchd-runtime.sh   # installs the entry script and creates the log directory
├── docs/
│   ├── index.html               # quota overview
│   ├── demo.html                # standalone offline demo
│   ├── history.html             # daily spend
│   ├── subscriptions.html       # subscriptions and billing
│   ├── project-design.md        # data flow, calculation rules, failure handling and privacy design
│   ├── sub2api-quota.md         # Sub2API access, permission boundary and configuration structure
│   └── assets/                  # demo screenshots used by this README
├── examples/
│   └── com.leo.quota-report.plist  # launchd schedule template
├── tests/                       # regression tests
├── README.md / README_EN.md     # Chinese and English documentation
├── ROADMAP.md                   # progress and verification log
└── LICENSE
```

Two runtime artifacts are not tracked: `quota-log.csv` (the daily ledger) and `quota-dashboard.html` (the local dashboard). Both are excluded by `.gitignore`.

## Development and tests

```bash
python3 -B -m unittest discover -s tests -q
node --test tests/*.test.cjs
python3 quota_report.py --demo docs/demo.html
python3 -m py_compile quota_report.py agy_quota.py kimi_quota.py sub2api_quota.py publish_runtime.py scripts/sub2api_quota_snapshot.py
bash -n publish.sh scripts/*.sh
```

The tests cover quota calculations, CLI decoding, manager account-file reads, the direct Kimi reads, Sub2API reads and retries, masking and publishing. The acceptance checklist lives in [project design notes](docs/project-design.md) (Chinese).

> Data source documentation last reviewed: 2027-01-01.

## License

[MIT](./LICENSE). The repository also keeps the author's local usage-data pipeline; everything published is masked quota, billing and totals only.
