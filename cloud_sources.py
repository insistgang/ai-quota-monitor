"""Read a fixed inventory of nine quotas. No prompts or model calls are involved."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import subprocess
import time

import agy_quota
import sub2api_quota
from scripts import sub2api_quota_snapshot as provider

INVENTORY = {"openai": 3, "antigravity": 3, "kimi": 2, "minimax": 1}
TOTAL = sum(INVENTORY.values())
DIRECT_KEYS = {"kimi_mine": "kimi_mine.key", "kimi_shared": "kimi_shared.key",
               "minimax": "minimax.key"}
MINIMAX_URL = "https://api.minimaxi.com/v1" + provider.MINIMAX_REMAINS_PATH


def load_inventory(directory: Path) -> list[dict]:
    """Require stable identities even when a provider drops or adds an account."""
    try:
        raw = json.loads((directory / "accounts.json").read_text(encoding="utf-8"))
        accounts = raw["accounts"]
        if raw["version"] != 1 or not isinstance(accounts, list) or len(accounts) != TOTAL:
            raise ValueError
        if Counter(a["platform"] for a in accounts) != INVENTORY:
            raise ValueError
        names, ids, kimi = set(), set(), set()
        for a in accounts:
            name, platform, via = a["name"], a["platform"], a["via"]
            if (not isinstance(name, str) or not name.strip() or len(name) > 200
                    or re.search(r"[\x00-\x1f]", name) or name.casefold() in names):
                raise ValueError
            names.add(name.casefold())
            if platform == "antigravity":
                if via != "manager" or not name.startswith(agy_quota.GEMINI_LABEL + " · "):
                    raise ValueError
                continue
            if type(a["id"]) is not int or not 0 < a["id"] <= provider.MAX_BIGINT or a["id"] in ids:
                raise ValueError
            ids.add(a["id"])
            if a["collector"] not in sub2api_quota.COLLECTORS[platform]:
                raise ValueError
            if platform == "kimi":
                if via not in ("bar", "relay") or a["collector"] in kimi:
                    raise ValueError
                # Only a previously verified Bar identity may use the relay's
                # durable API key in place of a short-lived desktop login.
                if via == "relay" and not (isinstance(a.get("user_id"), str) and a["user_id"].strip()):
                    raise ValueError
                kimi.add(a["collector"])
            elif via != {"minimax": "key", "openai": "relay"}[platform]:
                raise ValueError
        return accounts
    except (KeyError, AttributeError, OSError, TypeError, ValueError):
        raise ValueError("云端账号配置无效，需要 3 个 ChatGPT、3 个 Gemini、2 个 Kimi 和 1 个 MiniMax") from None


def source(a: dict) -> str:
    return {"manager": agy_quota.MANAGER_SOURCE, "key": "minimax_api",
            "bar": "kimi_bar", "relay": "sub2api"}[a["via"]]


def failure(a: dict, message: str = "本次未取得有效额度") -> dict:
    return {"name": a["name"], "source": source(a), "platform": a["platform"],
            "status": message, "window_kind": "month" if a["platform"] == "kimi" else "week"}


def normalize(a: dict, snapshot: dict) -> dict:
    row = sub2api_quota.normalize_account(a, snapshot)
    if row.get("status") != "ok" or row.get("stale"):
        return failure(a)
    if a.get("user_id") and a["user_id"] != row.get("user_id"):
        return failure(a, "Kimi 账号校验失败")
    row.pop("user_id", None)
    row["source"] = source(a)
    if a["platform"] == "kimi":
        if row.get("window_kind") != "month" or row.get("used_pct") is None:
            return failure(a, "Kimi 月额度缺失")
        label = "Kimi Bar 账号 · 中转站授权" if a["via"] == "relay" else "Kimi Bar 账号"
        row["note"] = label + " · " + row["note"]
    return row


def direct(a: dict, directory: Path) -> list[dict]:
    """Read only an explicitly configured plan key, never desktop OAuth stores."""
    path = directory / DIRECT_KEYS[a["collector"]]
    if path.is_symlink() or path.stat().st_mode & 0o037:
        return [failure(a, "额度密钥权限不正确")]
    key = path.read_text(encoding="utf-8").strip()
    if not key or len(key) > 8192 or any(c.isspace() for c in key):
        return [failure(a, "额度密钥配置无效")]
    kimi = a["platform"] == "kimi"
    url = provider.KIMI_USAGES_HOST + provider.KIMI_USAGES_PATH if kimi else MINIMAX_URL
    status, data = provider.read_json(url, {
        "Authorization": "Bearer " + key, "Accept": "application/json",
        "User-Agent": "AI-Quota-Monitor/1.0",
    })
    parse = provider._kimi_payload if kimi else provider._minimax_payload
    return [normalize(a, {"id": a["id"], "platform": a["platform"], "http_status": status,
                          "data": parse(data, int(time.time()))})]


def relay(accounts: list[dict], directory: Path) -> list[dict]:
    """The remote side decides the account list. No shell, script or ID is sent."""
    proc = subprocess.run(
        ["ssh", "-F", str(directory / "relay.conf"), "-nT", "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10", "quota-relay"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=75, check=True,
    )
    if len(proc.stdout) > 128 * 1024:
        raise ValueError
    body = json.loads(proc.stdout)
    if body.get("version") != 1 or not isinstance(body.get("accounts"), list):
        raise ValueError
    records = {}
    allowed = {a["id"] for a in accounts}
    for record in body["accounts"]:
        account_id = record["id"]
        if type(account_id) is not int or account_id not in allowed or account_id in records:
            raise ValueError
        records[account_id] = record
    return [normalize(a, records.get(a["id"], {})) for a in accounts]


def manager(accounts: list[dict]) -> list[dict]:
    # am refresh is a batch operation. A nonzero exit can still leave two
    # successfully updated users. Never promote an old file as a new observation.
    start = int(time.time())
    agy_quota.refresh_manager_quota()
    seen = {}
    for row in agy_quota.collect_manager(refresh=False):
        name = row["name"]
        seen[name] = row if name not in seen else None
    rows = []
    for a in accounts:
        row = seen.get(a["name"])
        moment = row.get("observed_at") if row else None
        if (not row or row.get("status") != "ok" or row.get("stale") or not moment
                or not start <= moment <= time.time() + 5):
            rows.append(failure(a, "Antigravity Manager 未返回本次额度"))
        else:
            # The headless Manager has its own selected account. It cannot tell
            # which account is currently active on a user's desktop.
            note = row.get("note", "").removeprefix("当前活动账号 · ")
            rows.append({**row, "platform": "antigravity", "captured_at": moment, "note": note})
    return rows


def collect(accounts: list[dict], directory: Path, *, workers: int = 5) -> list[dict]:
    """Run independent, bounded read-only tasks and isolate errors by source."""
    groups = [(relay, [a for a in accounts if a["via"] == "relay"], (directory,)),
              (manager, [a for a in accounts if a["via"] == "manager"], ())]
    tasks = [(fn, group, (group, *args)) for fn, group, args in groups]
    tasks.extend((direct, [a], (a, directory)) for a in accounts if a["via"] in ("key", "bar"))
    result = {}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="quota") as pool:
        futures = {pool.submit(fn, *args): group for fn, group, args in tasks}
        for future in as_completed(futures):
            group = futures[future]
            try:
                rows = future.result()
                if [row["name"] for row in rows] != [a["name"] for a in group]:
                    raise ValueError
            except Exception:
                # Never persist command output, credentials, or provider responses.
                rows = [failure(a, "来源暂不可用，稍后重试") for a in group]
            result.update((row["name"], row) for row in rows)
    return [result[a["name"]] for a in accounts]
