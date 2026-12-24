"""Read Kimi for Coding quota directly from the Kimi API with local credentials.

The Kimi Code Bar (menu bar app) and the Kimi Code CLI keep OAuth credentials for
the accounts signed in on this machine. Both talk to the same official endpoint the
bar itself uses::

    GET https://api.kimi.com/coding/v1/usages

That payload carries the two windows the current plans actually have: a rolling
5 hour window (``usages.limit_5h``) and a monthly total (``usages.limit_month_total``).
The legacy top level ``usage`` field still reports an unused 7 day window and is
deliberately ignored - the weekly quota is gone, so reading it would show a window
that no longer exists.

Only quota status is read: no model task is sent and no quota is reset. Tokens are
used as they are stored; expired tokens are skipped instead of being refreshed, so
the credential store of the Kimi apps is never rewritten.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path


SOURCE = "kimi_bar"
USAGES_URL = "https://api.kimi.com/coding/v1/usages"
HTTP_TIMEOUT_SECONDS = 20
MAX_RESPONSE_BYTES = 1 << 20

# 本机可能存放 Kimi OAuth 凭据的位置：菜单栏 App 优先，其次是 CLI 的各套 profile。
BAR_CREDENTIALS = Path("~/Library/Application Support/KimiCodeBar/credentials.json").expanduser()
CLI_CREDENTIAL_STORES = (
    Path("~/.kimi-code/credentials/kimi-code.json"),
    Path("~/.kimi-work/credentials/kimi-code.json"),
    Path("~/.kimi-webbridge/credentials/kimi-code.json"),
)
LOCAL_NAMES = Path(
    os.environ.get("QUOTA_KIMI_LOCAL_NAMES",
                   "~/.cache/ai-quota-monitor/kimi-local.json")
).expanduser()
DEFAULT_LOCAL_NAME = "Kimi · 本机账号"


def _read_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _bar_tokens() -> list[tuple[str, str]]:
    """Read every Kimi account the Kimi Code Bar knows about."""
    payload = _read_json(BAR_CREDENTIALS)
    if not isinstance(payload, dict):
        return []
    accounts = payload.get("accounts")
    if not isinstance(accounts, list):
        return []
    out: list[tuple[str, str]] = []
    for account in accounts:
        if not isinstance(account, dict):
            continue
        if account.get("provider") not in (None, "kimi"):
            continue
        credential = account.get("credential")
        if not isinstance(credential, dict):
            continue
        node = credential.get("oauth", credential)
        if isinstance(node, dict) and "_0" in node:
            node = node["_0"]
        if not isinstance(node, dict):
            continue
        token = node.get("access_token")
        if isinstance(token, str) and token.strip():
            out.append(("Kimi Code Bar", token))
    return out


def _cli_tokens() -> list[tuple[str, str]]:
    """Read the Kimi Code CLI profile stores (same account may appear twice)."""
    out: list[tuple[str, str]] = []
    for store in CLI_CREDENTIAL_STORES:
        payload = _read_json(store.expanduser())
        if not isinstance(payload, dict):
            continue
        token = payload.get("access_token")
        if isinstance(token, str) and token.strip():
            out.append((store.expanduser().parent.parent.name, token))
    return out


def _tokens() -> list[tuple[str, str]]:
    """Deduplicate by token fingerprint, Kimi Code Bar first."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for label, token in _bar_tokens() + _cli_tokens():
        fingerprint = hashlib.sha256(token.encode()).hexdigest()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        out.append((label, token))
    return out


def _fetch_usages(token: str) -> tuple[int | None, object]:
    request = urllib.request.Request(
        USAGES_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "KimiCodeBar",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    try:
        with opener.open(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                return response.status, None
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None


def _ratio_to_pct(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= float(value) <= 1:
        return None
    return round(float(value) * 100, 1)


def _parse_reset(value: object) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone()


def _fmt_reset(moment: dt.datetime, *, with_year: bool) -> str:
    return moment.strftime("%Y-%m-%d %H:%M") if with_year else moment.strftime("%m-%d %H:%M")


def parse_usages(payload: object) -> dict | None:
    """Project the Kimi payload onto the monthly + 5h window contract."""
    if not isinstance(payload, dict):
        return None
    usages = payload.get("usages")
    if not isinstance(usages, dict):
        return None
    month = usages.get("limit_month_total")
    fiveh = usages.get("limit_5h")
    if not isinstance(month, dict) or not isinstance(fiveh, dict):
        return None
    month_pct = _ratio_to_pct(month.get("used_ratio"))
    fiveh_pct = _ratio_to_pct(fiveh.get("used_ratio"))
    month_reset = _parse_reset(month.get("reset_time"))
    fiveh_reset = _parse_reset(fiveh.get("reset_time"))
    if month_pct is None or fiveh_pct is None or month_reset is None or fiveh_reset is None:
        return None
    user_id = None
    wallet = payload.get("booster_wallet")
    if isinstance(wallet, dict) and isinstance(wallet.get("userId"), str):
        user_id = wallet["userId"]
    return {
        "user_id": user_id,
        "month_pct": month_pct,
        "month_reset": month_reset,
        "fiveh_pct": fiveh_pct,
        "fiveh_reset": fiveh_reset,
    }


def _local_names() -> dict[str, str]:
    payload = _read_json(LOCAL_NAMES)
    names: dict[str, str] = {}
    if isinstance(payload, dict):
        entries = payload.get("accounts")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                user_id = entry.get("user_id")
                name = entry.get("name")
                if isinstance(user_id, str) and isinstance(name, str) and name.strip():
                    names[user_id] = name.strip()
    return names


def collect(*, timeout: int = HTTP_TIMEOUT_SECONDS) -> list[dict]:
    """Collect the Kimi accounts signed in on this machine.

    Returns one row per Kimi account that answered with a usable payload. Accounts
    without a local credential simply do not appear; the caller decides how to
    merge them with the accounts only the server knows about.
    """
    del timeout  # 单次请求超时固定为 HTTP_TIMEOUT_SECONDS
    rows: list[dict] = []
    names = _local_names()
    seen_users: set[str] = set()
    for label, token in _tokens():
        status, payload = _fetch_usages(token)
        if status != 200:
            continue
        parsed = parse_usages(payload)
        if parsed is None:
            continue
        user_id = parsed["user_id"]
        if user_id:
            # 同一个账号可能同时存在 App 与 CLI 凭据，按业务账号去重，保留先读到的那份。
            if user_id in seen_users:
                continue
            seen_users.add(user_id)
        name = names.get(user_id or "", DEFAULT_LOCAL_NAME)
        captured = dt.datetime.now()
        row = {
            "name": name,
            "status": "ok",
            "source": SOURCE,
            "platform": "kimi",
            "captured_at": captured.timestamp(),
            "window_kind": "month",
            "used_pct": parsed["month_pct"],
            "used_text": f"{parsed['month_pct']:g}%",
            "reset": _fmt_reset(parsed["month_reset"], with_year=True),
            "fiveh_pct": parsed["fiveh_pct"],
            "fiveh_text": f"{parsed['fiveh_pct']:g}%",
            "fiveh_reset": _fmt_reset(parsed["fiveh_reset"], with_year=False),
            "note": f"Kimi 官方 API · 本机 {label} 凭据 · 数据 {captured:%m-%d %H:%M}",
        }
        if user_id:
            row["user_id"] = user_id
        rows.append(row)
    return rows
