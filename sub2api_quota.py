"""Read provider quota from the owner's Sub2API host, without local OAuth copies."""
from __future__ import annotations

import base64
import datetime as dt
import json
import math
import os
import re
import shlex
import subprocess
import time
from pathlib import Path


CONFIG_PATH = Path.home() / ".cache/ai-quota-monitor/sub2api.json"
REMOTE_SCRIPT = Path(__file__).with_name("scripts") / "sub2api_quota_snapshot.py"
COLLECTORS = {
    "openai": {"codex_auth"}, "kimi": {"kimi_mine", "kimi_shared"},
    "minimax": {"minimax"},
}
PRO_PLAN_LABELS = {"pro": "Pro", "prolite": "Pro", "promax": "Pro"}


class ConfigError(ValueError):
    """Only fixed, non-secret diagnostics cross this boundary."""


def load_config(path: Path | None = None) -> dict | None:
    path = path or Path(os.environ.get("QUOTA_SUB2API_CONFIG", str(CONFIG_PATH)))
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError
        if data.get("enabled") is False:
            return None
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", data.get("ssh_host", "")):
            raise ValueError
        accounts = data.get("accounts")
        if not isinstance(accounts, list) or not 1 <= len(accounts) <= 16:
            raise ValueError
        ids, names = set(), set()
        remote_accounts = []
        for account in accounts:
            # Ignore the old mapping without changing the user's private file.
            if account.get("platform") == "antigravity" and account.get("collector") == "antigravity":
                continue
            account_id, name = account.get("id"), account.get("name")
            if type(account_id) is not int or account_id <= 0 or account_id in ids:
                raise ValueError
            if not isinstance(name, str) or not name.strip() or len(name) > 200 or re.search(r"[\x00-\x1f]", name) or name in names:
                raise ValueError
            if account.get("collector") not in COLLECTORS.get(account.get("platform"), set()):
                raise ValueError
            ids.add(account_id); names.add(name)
            remote_accounts.append(account)
        unmapped = data.get("unmapped_accounts", [])
        if not isinstance(unmapped, list):
            raise ValueError
        remote_unmapped = []
        for account in unmapped:
            if account.get("collector") == "antigravity":
                continue
            name = account.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > 200 or re.search(r"[\x00-\x1f]", name) or name in names:
                raise ValueError
            if account.get("collector") not in set().union(*COLLECTORS.values()):
                raise ValueError
            names.add(name)
            remote_unmapped.append(account)
        return {**data, "accounts": remote_accounts, "unmapped_accounts": remote_unmapped}
    except (OSError, ValueError, TypeError, AttributeError):
        raise ConfigError("Sub2API 监控配置无效") from None


def _epoch(value) -> float | None:
    if isinstance(value, bool):
        raise ValueError
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        date = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError
        number = date.timestamp()
    else:
        raise ValueError
    if not math.isfinite(number) or number < 0:
        raise ValueError
    return number


def _percent(value, *, allow_overage: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError
    if not math.isfinite(value) or value < 0 or (value > 100 and not allow_overage):
        raise ValueError
    return round(float(value), 1)


def _when(value: float | None, *, with_year: bool = False) -> str:
    if value is None:
        return "?"
    moment = dt.datetime.fromtimestamp(value)
    return moment.strftime("%Y-%m-%d %H:%M") if with_year else moment.strftime("%m-%d %H:%M")


def _error(account: dict, message: str) -> dict:
    return {"name": account["name"], "status": message, "source": "sub2api", "account_id": account["id"]}


def _windows(platform: str, data: dict) -> tuple[dict, object]:
    windows = {}
    stamp = data.get("fetched_at")
    if platform == "openai":
        limits = data.get("rate_limit") or {}
        for key in ("primary_window", "secondary_window"):
            window = limits.get(key)
            if not isinstance(window, dict):
                continue
            kind = {18000: "short", 604800: "week"}.get(window.get("limit_window_seconds"))
            if kind:
                if kind in windows:
                    raise ValueError
                windows[kind] = (window.get("used_percent"), window.get("reset_at"))
    elif platform in ("kimi", "minimax"):
        if data.get("success") is not True or data.get("credential_valid") is not True:
            raise ValueError
        if data.get("provider", platform) != platform:
            raise ValueError
        window_kinds = {"5h": "short", "monthly": "month"} if platform == "kimi" else {"5h": "short", "weekly": "week"}
        for window in data.get("tiers") or []:
            kind = window_kinds.get(window.get("window"))
            if kind:
                if kind in windows:
                    raise ValueError
                windows[kind] = (window.get("used_percent"), window.get("reset_at"))
    return windows, stamp


def normalize_account(account: dict, snapshot: dict, *, now: float | None = None) -> dict:
    """Only explicit provider windows can become percentages or history samples."""
    now = time.time() if now is None else now
    if snapshot.get("id") != account["id"] or snapshot.get("platform") != account["platform"]:
        return _error(account, "Sub2API 账号响应不匹配")
    status = snapshot.get("http_status")
    if status != 200:
        suffix = f"（HTTP {status}）" if type(status) is int and 100 <= status <= 599 else ""
        return _error(account, "Sub2API 查询失败" + suffix)
    data = snapshot.get("data")
    if not isinstance(data, dict) or data.get("error_code"):
        return _error(account, "Sub2API 上游额度不可用")
    try:
        windows, stamp = _windows(account["platform"], data)
        if not windows:
            return _error(account, "上游未提供可识别额度")
        captured = _epoch(stamp)
        stale = captured is None or not -60 <= now - captured <= 300
        parsed = {}
        expired_short = False
        for kind, (percent, reset) in windows.items():
            percent = _percent(percent, allow_overage=account["platform"] in {"kimi", "minimax"})
            reset = _epoch(reset)
            if kind == "short" and reset is not None and reset <= now and (
                    "week" in windows or "month" in windows):
                expired_short = True
                continue
            parsed[kind] = (percent, reset)
            stale = stale or (reset is not None and reset <= now)
        row = {"name": account["name"], "status": "ok", "source": "sub2api",
               "platform": account["platform"],
               "account_id": account["id"], "captured_at": captured, "stale": stale,
               "used_pct": None, "used_text": "未提供", "reset": "?",
               "window_kind": "week"}
        if data.get("user_id"):
            row["user_id"] = data["user_id"]
        # Kimi 的额度窗口现在是「月总额 + 5 小时窗」，没有周窗了。
        main_kind = "month" if "month" in parsed else ("week" if "week" in parsed else None)
        if main_kind == "month":
            percent, reset = parsed["month"]
            row.update(used_pct=percent, used_text=f"{percent:g}%",
                       reset=_when(reset, with_year=True), window_kind="month")
        elif main_kind == "week":
            percent, reset = parsed["week"]
            row.update(used_pct=percent, used_text=f"{percent:g}%", reset=_when(reset))
        if "short" in parsed:
            percent, reset = parsed["short"]
            row.update(fiveh_pct=percent, fiveh_text=f"{percent:g}%", fiveh_reset=_when(reset))
        notes = [{"kimi": "Kimi 官方 API", "minimax": "MiniMax 官方 API"}.get(account["platform"], "Sub2API"),
                 "数据 " + _when(captured)]
        plan = data.get("plan_type")
        if plan in {"free", "plus", "pro", "prolite", "promax", "team", "business", "enterprise"}:
            notes.insert(1, PRO_PLAN_LABELS.get(plan, plan))
        # Pro 套餐没有 5h 限流窗；仅在响应确实有周窗且没有短窗时标记，避免把缺数据误判为无限制。
        if (account["platform"] == "openai" and plan in PRO_PLAN_LABELS
                and "week" in parsed and "short" not in windows):
            row["fiveh_exempt"] = True
        if main_kind is None:
            notes.append("上游未提供总额度窗口" if account["platform"] == "minimax"
                         else "上游未提供主额度窗口")
        if expired_short:
            notes.append("已隐藏过期短时窗口")
        if stale:
            notes.append("快照过期或窗口待刷新")
        row["note"] = " · ".join(notes)
        return row
    except (TypeError, ValueError, AttributeError, OverflowError, OSError):
        return _error(account, "Sub2API 额度数据无效")


def fetch_snapshot(config: dict, accounts: list[dict]) -> dict:
    request = {"accounts": [{"id": a["id"], "platform": a["platform"]} for a in accounts]}
    encoded = base64.urlsafe_b64encode(json.dumps(request).encode()).decode()
    result = subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         config["ssh_host"], "python3 - " + shlex.quote(encoded)],
        input=REMOTE_SCRIPT.read_text(), text=True, capture_output=True,
        timeout=180, check=True,
    )
    if len(result.stdout) > 4 * 1024 * 1024:
        raise ValueError("response_too_large")
    body = json.loads(result.stdout)
    if not isinstance(body, dict) or body.get("version") != 1 or not isinstance(body.get("accounts"), list):
        raise ValueError("invalid_response")
    return body


def collect(config: dict, *, retry_attempts: int = 0, retry_delay: float = 0,
            now: float | None = None) -> list[dict]:
    """Retry failed or stale reads without re-querying fresh successful accounts."""
    pending = config["accounts"]
    results = {}
    for attempt in range(max(0, retry_attempts) + 1):
        if not pending:
            break
        if attempt and retry_delay > 0:
            time.sleep(retry_delay)
        try:
            body = fetch_snapshot(config, pending)
            snapshots = body.get("accounts", [])
            records = {}
            for snapshot in snapshots:
                if not isinstance(snapshot, dict) or type(snapshot.get("id")) is not int:
                    raise ValueError("invalid_response")
                if snapshot["id"] in records:
                    raise ValueError("duplicate_account")
                records[snapshot["id"]] = snapshot
            for account in pending:
                result = records.get(account["id"], {})
                results[account["id"]] = normalize_account(account, result, now=now)
        except Exception:
            # SSH stderr, exception strings and raw responses may contain credentials.
            for account in pending:
                results[account["id"]] = _error(account, "Sub2API 读取失败（连接或响应异常）")
        pending = [a for a in pending if results[a["id"]]["status"] != "ok" or results[a["id"]].get("stale")]
    rows = [results[account["id"]] for account in config["accounts"]]
    for account in config.get("unmapped_accounts", []):
        rows.append({"name": account["name"], "status": "未接入 Sub2API，未执行本地刷新",
                     "source": "sub2api", "retryable": False})
    return rows
