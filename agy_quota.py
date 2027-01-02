"""Read shared quota windows for the Antigravity accounts on this machine.

Two read-only sources, both reporting the same group/window structure:

- the signed-in ``agy`` CLI (``agy --print /usage --output-format json``),
  which only knows the account the IDE is currently signed in with;
- the Antigravity Manager account files under ``~/.antigravity_tools``,
  which keep the last observed quota of every Google account the manager owns.

Both only issue quota status reads: no model task is sent and no quota is reset.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path


SOURCE = "antigravity_cli"
MANAGER_SOURCE = "antigravity_manager"
SOURCES = (SOURCE, MANAGER_SOURCE)
GEMINI_LABEL = "Gemini · 共享额度"
ARGON_LABEL = "Gemini · 4 Argon"
CLAUDE_LABEL = "Claude / GPT-OSS · 共享额度"
UNKNOWN_LABEL = "Antigravity · CLI"
MANAGER_DIRNAME = ".antigravity_tools"
MANAGER_BIN_ENV = "ANTIGRAVITY_MANAGER_BIN"
MANAGER_APP_BIN = "/Applications/Antigravity Manager.app/Contents/MacOS/am"
MANAGER_REFRESH_TIMEOUT = 120
MANAGER_STALE_AFTER = dt.timedelta(hours=3)
# 卡片脚注只列前几个模型名，避免长清单把同一行的卡片撑成不同高度。
NOTE_MODEL_LIMIT = 3
_MODEL_NAME = re.compile(r"(?:Gemini |Claude |GPT-OSS |Orchestrator )[A-Za-z0-9.() -]{1,55}")


def _display_label(group_name: str) -> str | None:
    """Map a model group onto a stable dashboard label; unknown groups stay hidden."""
    low = group_name.casefold()
    if "argon" in low:
        return ARGON_LABEL
    if "gemini" in low:
        return GEMINI_LABEL
    if "claude" in low or "gpt" in low:
        return CLAUDE_LABEL
    return None


def _usage_groups(payload: object) -> list:
    # An unknown slash command may be treated as an agent prompt. Never use or
    # retry a normal model response; require the CLI's zero-turn usage envelope.
    if not isinstance(payload, dict) or payload.get("status") != "SUCCESS":
        raise ValueError("invalid quota envelope")
    command = payload.get("command")
    usage = payload.get("usage")
    if (type(payload.get("num_turns")) is not int or payload["num_turns"] != 0
            or not isinstance(usage, dict) or type(usage.get("total_tokens")) is not int
            or usage["total_tokens"] != 0
            or not isinstance(command, dict) or command.get("name") != "usage"):
        raise ValueError("not a CLI usage response")
    data = command.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ValueError("missing quota groups")
    return data["groups"]


def _group_row(
    group: dict,
    name: str,
    captured: dt.datetime,
    *,
    source: str = SOURCE,
    source_label: str = "Antigravity CLI",
    data_time: dt.datetime | None = None,
) -> dict | None:
    buckets = group.get("buckets")
    if not isinstance(buckets, list):
        return None
    windows = {}
    seen = set()
    for bucket in buckets:
        if not isinstance(bucket, dict) or bucket.get("window") not in ("weekly", "5h"):
            continue
        window = bucket["window"]
        if window in seen:
            return None  # Ambiguous bucket: do not silently choose one.
        seen.add(window)
        remaining = bucket.get("remaining_fraction")
        reset_time = bucket.get("reset_time")
        if type(remaining) not in (int, float) or not 0 <= remaining <= 1 or not isinstance(reset_time, str):
            continue
        try:
            reset = dt.datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
            if reset.tzinfo is not None and reset > captured:
                windows[window] = (round((1 - remaining) * 100, 1), reset.astimezone().strftime("%m-%d %H:%M"))
        except (ValueError, OverflowError, OSError):
            continue
    if not windows:
        return None

    row = {"name": name, "status": "ok", "source": source, "captured_at": captured.timestamp(),
           "used_pct": None, "used_text": "未提供", "reset": "?"}
    stamp = data_time or captured
    note = [f"{source_label} · 数据 {stamp.astimezone():%m-%d %H:%M}"]
    if "weekly" in windows:
        used, reset = windows["weekly"]
        row.update(used_pct=used, used_text=f"{used:g}%", reset=reset)
    else:
        note.append("周窗口暂无有效数据")
    if "5h" in windows:
        used, reset = windows["5h"]
        row.update(fiveh_pct=used, fiveh_text=f"{used:g}%", fiveh_reset=reset)
    else:
        note.append("5h 窗口暂无有效数据")

    description = group.get("description")
    prefix = "Models within this group: "
    if isinstance(description, str) and len(description) <= 1024 and description.startswith(prefix):
        models = [model.strip() for model in description[len(prefix):].split(",")]
        if models and all(_MODEL_NAME.fullmatch(model) for model in models):
            shown = "、".join(models[:NOTE_MODEL_LIMIT])
            if len(models) > NOTE_MODEL_LIMIT:
                shown += f" 等 {len(models)} 个"
            note.append("共享模型：" + shown)
    row["note"] = " · ".join(note)
    return row


def collect(*, retry_attempts: int = 0, retry_delay: float = 0) -> list[dict]:
    """Collect the groups the CLI actually reports; absence of agy keeps Sub2API-only setups intact."""
    home = Path.home()
    agy = shutil.which("agy") or shutil.which(str(home / ".local/bin/agy"))
    if not agy:
        return []
    rows: dict[str, dict] = {}
    for attempt in range(max(0, retry_attempts) + 1):
        if attempt and retry_delay > 0:
            time.sleep(retry_delay)
        try:
            result = subprocess.run(
                [agy, "--print", "/usage", "--output-format", "json"],
                cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, encoding="utf-8", timeout=30,
            )
        except subprocess.TimeoutExpired:
            continue
        except (OSError, UnicodeError):
            break
        if result.returncode != 0:
            continue
        try:
            groups = _usage_groups(json.loads(result.stdout))
        except ValueError:
            continue  # Unsupported or unexpected output; never fall back to a prompt.
        captured = dt.datetime.now(dt.timezone.utc)
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("name"), str):
                continue
            label = _display_label(group["name"])
            if label is None or label in rows:
                continue
            row = _group_row(group, label, captured)
            if row is not None:
                rows[label] = row
        if rows:
            break
    if not rows:
        return [{"name": UNKNOWN_LABEL, "source": SOURCE,
                 "status": "Antigravity CLI 未返回有效额度"}]
    return list(rows.values())


# ---------- Antigravity Manager 账号文件 ----------

def _manager_dir() -> Path:
    return Path.home() / MANAGER_DIRNAME


def _manager_bin() -> str | None:
    """Locate the Antigravity Manager CLI; it lives inside the app bundle, not on PATH."""
    override = os.environ.get(MANAGER_BIN_ENV)
    if override:
        return override if Path(override).is_file() else None
    default = Path(MANAGER_APP_BIN)
    return str(default) if default.is_file() else None


def refresh_manager_quota(*, timeout: int = MANAGER_REFRESH_TIMEOUT) -> bool:
    """Ask Antigravity Manager to re-read every account's quota.

    The command only queries quota status; it sends no model task and resets no quota.
    Its stdout is discarded on purpose: the manager can echo account details.
    """
    binary = _manager_bin()
    if not binary:
        return False
    try:
        result = subprocess.run(
            [binary, "refresh"], cwd=Path.home(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, encoding="utf-8",
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError, UnicodeError):
        return False
    return result.returncode == 0


def _read_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _epoch_to_utc(value: object) -> dt.datetime | None:
    """Convert an epoch timestamp (seconds or milliseconds) into an aware UTC datetime."""
    if type(value) not in (int, float):
        return None
    seconds = float(value)
    if seconds > 1e11:  # 毫秒时间戳
        seconds /= 1000.0
    try:
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _manager_data_time(quota: dict) -> dt.datetime | None:
    stamp = _epoch_to_utc(quota.get("last_updated"))
    if stamp is not None:
        return stamp
    for group in quota.get("quota_groups") or []:
        if not isinstance(group, dict):
            continue
        for bucket in group.get("buckets") or []:
            if isinstance(bucket, dict):
                stamp = _epoch_to_utc(bucket.get("observed_at"))
                if stamp is not None:
                    return stamp
    return None


def collect_manager(*, manager_dir: Path | None = None, refresh: bool = True) -> list[dict]:
    """Collect the quota the Antigravity Manager keeps for every account it owns.

    The manager stores one file per account under ``~/.antigravity_tools/accounts/``;
    its payload mirrors the CLI usage envelope (group → weekly / 5h buckets), so the
    same window validation applies. Accounts marked disabled are skipped: the manager
    will not route to them either.

    ``refresh`` first asks the manager to re-read the quotas, so the files are current.
    When that fails the files are still read, and rows older than three hours are
    marked as expired instead of pretending to be live.
    """
    base = Path(manager_dir) if manager_dir is not None else _manager_dir()
    refresh_failed = False
    if refresh:
        refresh_failed = not refresh_manager_quota()
    index = _read_json(base / "accounts.json")
    if not isinstance(index, dict):
        return []
    accounts = index.get("accounts")
    if not isinstance(accounts, list):
        return []
    current_id = index.get("current_account_id")
    captured = dt.datetime.now(dt.timezone.utc)
    rows: list[dict] = []
    for account in accounts:
        if not isinstance(account, dict) or account.get("disabled") is True:
            continue
        account_id = account.get("id")
        email = account.get("email")
        if not isinstance(account_id, str) or not isinstance(email, str) or "@" not in email:
            continue
        data = _read_json(base / "accounts" / f"{account_id}.json")
        if not isinstance(data, dict):
            continue
        quota = data.get("quota")
        if not isinstance(quota, dict):
            continue
        groups = quota.get("quota_groups")
        if not isinstance(groups, list):
            # 扁平 models 没有可靠的周窗信息，不能猜测补齐；产出异常行，让缓存降级与发布健康门槛接管。
            rows.append({"name": f"{GEMINI_LABEL} · {email}", "source": MANAGER_SOURCE,
                         "status": "Antigravity Manager 未返回额度分组（缺少 quota_groups）"})
            continue
        data_time = _manager_data_time(quota)
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = group.get("display_name")
            if not isinstance(group_name, str):
                continue
            label = _display_label(group_name)
            if label is None:
                continue
            row = _group_row(
                {"name": group_name, "description": group.get("description"),
                 "buckets": group.get("buckets")},
                f"{label} · {email}", captured,
                source=MANAGER_SOURCE, source_label="Antigravity Manager", data_time=data_time,
            )
            if row is None:
                continue
            # Cloud collection checks each account independently, including when
            # "am refresh" exits nonzero because just one account failed.
            row["observed_at"] = data_time.timestamp() if data_time else None
            if account_id == current_id:
                row["note"] = f"当前活动账号 · {row['note']}"
            if data_time is not None and captured - data_time > MANAGER_STALE_AFTER:
                # 管理器数据过期：标为 stale 并退出异常预算，避免整轮发布被旧数据拖停。
                row["stale"] = True
                row["retryable"] = False
                row["note"] = f"管理器数据超过 3 小时未刷新 · {row['note']}"
            if refresh_failed:
                # 保留管理器的本地值，但明确显示本次刷新失败，不把缓存当作新鲜数据。
                row["stale"] = True
                row["retryable"] = False
                row["note"] = f"管理器刷新失败，沿用本地缓存 · {row['note']}"
            rows.append(row)
    return rows
