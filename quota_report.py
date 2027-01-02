#!/usr/bin/env python3
"""quota_report.py — AI 额度监控表（查询用量，不发送模型任务或主动重置额度）

Codex、MiniMax 通过 Sub2API 读取；Kimi 直连 Kimi 官方额度接口（服务器侧用 Sub2API 保存的凭据，
本机 Kimi Code Bar / Kimi Code 凭据优先）；Antigravity 共享额度优先读取本机 Antigravity Manager
的账号文件（覆盖管理器接管的全部 Google 账号），管理器数据缺失时回落到已登录的 agy CLI。

用法：
  python3 quota_report.py            # 终端表格
  python3 quota_report.py --json     # 机器可读
  python3 quota_report.py --log      # 追加快照到 quota-log.csv
  python3 quota_report.py --html     # 生成 quota-dashboard.html
  python3 quota_report.py --serve    # 本地实时刷新服务（127.0.0.1:8788）
安全：永不打印任何 key/token；网页统一打码邮箱并应用私有脱敏映射。
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import html
import json
import os
import re
import sys
import threading
from pathlib import Path

import agy_quota
import cloud_client
import kimi_quota
import sub2api_quota

HOME = Path.home()
LOG_CSV = Path(os.environ.get("QUOTA_LOG_CSV", Path(__file__).with_name("quota-log.csv")))
PUBLIC_HIDDEN_ACCOUNTS_PATH = Path(os.environ.get(
    "QUOTA_PUBLIC_HIDDEN_ACCOUNTS",
    str(HOME / ".cache/ai-quota-monitor/public-hidden-accounts.json"),
))
LAST_GOOD_JSON = Path(os.environ.get(
    "QUOTA_LAST_GOOD",
    str(HOME / ".cache/ai-quota-monitor/last-good.json"),
))


# ---------- 本地缓存读写 ----------


def _write_json_0600(path: Path, payload: dict, *, indent: int | None = 2) -> None:
    """原子写入权限为 0600 的本地 JSON 缓存，防止中途中断破坏或过宽权限暴露。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=indent) + "\n",
            encoding="utf-8",
        )
        temp_path.chmod(0o600)
        temp_path.replace(path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


# ---------- 数据源 ----------


def _unhealthy_rows(rows: list[dict]) -> list[dict]:
    """统计需要重试或阻断写入的来源。

    明确标记 retryable=False 的来源（配置里未接入 Sub2API 的账号）是既定状态，
    不是本次采集故障，不计入异常预算——否则容错额度会被永久占满。
    """
    return [
        row for row in rows
        if row.get("retryable") is not False
        and (row.get("status") != "ok" or row.get("stale"))
    ]


def _save_last_good(rows: list[dict]) -> None:
    """更新成功来源，同时保留本轮仍在使用的缓存，不把旧数据重新标为新鲜。"""
    fresh = {r["name"]: r for r in rows if r.get("status") == "ok" and not r.get("stale")}
    if not fresh:
        return
    reused = {r["name"] for r in rows if r.get("cache_fallback")}
    if reused:
        fresh.update({name: row for name, row in _load_last_good().items() if name in reused and name not in fresh})
    try:
        _write_json_0600(
            LAST_GOOD_JSON,
            {"captured_at": dt.datetime.now().isoformat(timespec="seconds"), "rows": fresh},
            indent=None,
        )
    except OSError:
        pass


def _load_last_good() -> dict:
    try:
        data = json.loads(LAST_GOOD_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get("rows") if isinstance(data, dict) else None
    return rows if isinstance(rows, dict) else {}


def _degrade_with_cache(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """把本次读取失败的来源换成上次成功值，明确标注过期；返回 (行, 无缓存可用者)。"""
    cached = _load_last_good()
    out: list[dict] = []
    missing: list[str] = []
    for row in rows:
        if row.get("status") == "ok" and not row.get("stale"):
            out.append(row)
            continue
        if row.get("retryable") is False:
            out.append(row)  # 既定未接入，不属于本次故障
            continue
        name = row.get("name") or ""
        old = cached.get(name)
        if (not isinstance(old, dict) or old.get("source") != row.get("source")
                or (old.get("used_pct") is None and old.get("fiveh_pct") is None)):
            out.append(row)
            missing.append(name)
            continue
        out.append({
            **old,
            "status": "ok",
            "stale": True,
            "cache_fallback": True,
            "note": f"{old.get('note', '')} · 本次刷新失败，沿用上次快照",
        })
    return out, missing


def _quota_hidden(name: str | None) -> bool:
    """隐藏已下线的 Grok、已停用的 Antigravity 组、已移除的豆包，以及不再对外展示的
    Antigravity Claude / GPT-OSS 共享池；历史展示同步过滤。"""
    lowered = (name or "").strip().lower()
    return (
        "grok" in lowered
        or ("antigravity" in lowered and "claude" in lowered and "gemini" not in lowered)
        or ("豆包" in lowered and "codex" not in lowered)
        or lowered.startswith(agy_quota.CLAUDE_LABEL.casefold())
    )


def _subscription_hidden(name: str | None) -> bool:
    """订阅页只过滤已下线的来源；仍在有效期内的订阅（如豆包）要显示到期提醒。"""
    lowered = (name or "").strip().lower()
    return "grok" in lowered or ("antigravity" in lowered and "claude" in lowered and "gemini" not in lowered)


def _public_hidden_codex_names() -> set[str]:
    """从本机私有配置读取不公开的 Codex 账号，公开仓库不保存完整标识。"""
    try:
        data = json.loads(PUBLIC_HIDDEN_ACCOUNTS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("公开过滤配置缺失或不可读") from exc
    emails = data.get("codex_emails") if isinstance(data, dict) else None
    if not isinstance(emails, list) or not emails:
        raise RuntimeError("公开过滤配置缺少账号列表")
    if any(
        not isinstance(email, str)
        or re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()) is None
        for email in emails
    ):
        raise RuntimeError("公开过滤配置包含无效邮箱")
    return {f"Codex · {email.strip()}".casefold() for email in emails}


def _visible_quota_rows(rows: list[dict]) -> list[dict]:
    return [row for row in rows if not _quota_hidden(row.get("name"))]


def _merge_kimi_local(rows: list[dict], local_rows: list[dict]) -> list[dict]:
    """把本机 Kimi Code Bar 的直连数据并到服务器侧账号上。

    同一个业务账号（user_id）在两边都有时以本机凭据为准；本机独有的账号直接新增一张卡。
    """
    if not local_rows:
        return rows
    by_user = {row["user_id"]: row for row in local_rows if row.get("user_id")}
    merged: list[dict] = []
    used: set[str] = set()
    for row in rows:
        user_id = row.get("user_id")
        local = by_user.get(user_id) if (user_id and row.get("platform") == "kimi") else None
        if local is None:
            merged.append(row)
            continue
        used.add(user_id)
        for key in ("used_pct", "used_text", "reset", "fiveh_pct", "fiveh_text",
                    "fiveh_reset", "window_kind", "captured_at", "note"):
            if key in local:
                row[key] = local[key]
        row["source"] = local.get("source", row.get("source"))
        merged.append(row)
    for local in local_rows:
        if local.get("user_id") and local["user_id"] in used:
            continue
        merged.append(local)
    return merged


def collect(*, retry_attempts: int = 0, retry_delay: float = 0,
            cloud_host: str | None = None) -> list[dict]:
    if cloud_host:
        return cloud_client.remote(cloud_host, "check")["rows"]
    config = sub2api_quota.load_config()
    if config is None:
        raise sub2api_quota.ConfigError("尚未配置 Sub2API 额度数据源")
    rows = sub2api_quota.collect(config, retry_attempts=retry_attempts, retry_delay=retry_delay)
    # 本机 Kimi Code Bar / Kimi Code CLI 已登录的账号：直接读官方额度接口。
    rows = _merge_kimi_local(rows, kimi_quota.collect())
    agy_rows = agy_quota.collect_manager()
    if not agy_rows:
        # 管理器没有可用账号数据时，才回落到当前登录账号的 CLI 额度。
        agy_rows = agy_quota.collect(retry_attempts=retry_attempts, retry_delay=retry_delay)
    rows += agy_rows
    return _visible_quota_rows(rows)


# ---------- 排序 / 刷新提醒 ----------

_MONTHS = {n: i for i, n in enumerate(
    "January February March April May June July August September "
    "October November December".split(), 1)}
_WEEKLY_SOON_H = 36
# 月额度要到点才作废，提前 3 天提醒即可；周额度仍按 36 小时判断。
_MONTH_SOON_H = 72
_FIVEH_SOON_H = 3


def _remain_pct(r: dict, key: str | None = None) -> float | None:
    if key is not None:
        pct = r.get(key)
        return max(0.0, min(100.0, 100.0 - float(pct))) if pct is not None else None
    pct = r.get("used_pct")
    if pct is not None:
        return max(0.0, min(100.0, 100.0 - float(pct)))
    fp = r.get("fiveh_pct")
    if fp is not None:
        return max(0.0, min(100.0, 100.0 - float(fp)))
    return None


def _window_kind(r: dict) -> str:
    """主窗口类型：week 周额度 / month 月额度。Kimi 现在是月额度。"""
    return "month" if r.get("window_kind") == "month" else "week"


def _window_label(r: dict) -> str:
    return "月额度" if _window_kind(r) == "month" else "周额度"


def _window_period(r: dict) -> str:
    return "本月" if _window_kind(r) == "month" else "本周"


def _window_reset_word(r: dict) -> str:
    return "月重置" if _window_kind(r) == "month" else "周重置"


def _resolve_reset_dt(now: dt.datetime, month: int, day: int, hh: int, mm: int) -> dt.datetime | None:
    try:
        d = now.replace(month=month, day=day, hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        return None
    if d < now - dt.timedelta(days=2):
        try:
            d = d.replace(year=now.year + 1)
        except ValueError:
            pass
    return d


def _parse_reset(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    raw = str(s).strip()
    now = dt.datetime.now()
    # 月额度跨年时带年份，避免与本年的同月同日混淆。
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", raw)
    if m:
        year, month, day, hh, mm = (int(x) for x in m.groups())
        try:
            return dt.datetime(year, month, day, hh, mm)
        except ValueError:
            return None
    m = re.search(r"(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", raw)
    if m:
        month, day, hh, mm = (int(x) for x in m.groups())
        return _resolve_reset_dt(now, month, day, hh, mm)
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s+(\d{1,2}):(\d{2})", raw)
    if m:
        mon = _MONTHS.get(m.group(1))
        if not mon:
            return None
        day, hh, mm = int(m.group(2)), int(m.group(3)), int(m.group(4))
        return _resolve_reset_dt(now, mon, day, hh, mm)
    return None


def _fmt_until(when: dt.datetime, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    secs = (when - now).total_seconds()
    if secs <= 0:
        return "已到点"
    hours = secs / 3600
    if hours < 1:
        return f"{max(1, int(secs // 60))} 分钟后"
    if hours < 24:
        return f"{hours:.0f} 小时后"
    if hours < 48:
        return "明天 " + when.strftime("%H:%M")
    return when.strftime("%m-%d %H:%M")


def _sort_rows(rows: list[dict]) -> list[dict]:
    """主额度剩余从小到大；查失败的放最后。"""
    def key(r: dict):
        ok = r.get("status") == "ok"
        rem = _remain_pct(r)
        return (0 if ok else 1, rem if rem is not None else 999.0, r.get("name") or "")
    return sorted(rows, key=key)


def _alerts(rows: list[dict]) -> list[dict]:
    """还剩额度、且窗口快刷新 → 提醒抓紧用。主额度窗优先于 5h 窗。"""
    now = dt.datetime.now()
    out: list[dict] = []
    for r in rows:
        if r.get("status") != "ok" or r.get("stale") or r.get("cache_fallback"):
            continue
        if _quota_hidden(r.get("name")):
            continue
        kind = _window_kind(r)
        main_rem = _remain_pct(r, "used_pct")
        mr = _parse_reset(r.get("reset"))
        hit_main = False
        if main_rem is not None and main_rem > 3 and mr is not None:
            hours = (mr - now).total_seconds() / 3600
            soon_h = _MONTH_SOON_H if kind == "month" else _WEEKLY_SOON_H
            if 0 <= hours <= soon_h:
                out.append({
                    "name": r["name"],
                    "kind": "main",
                    "window_label": _window_label(r),
                    "remain": main_rem,
                    "when": mr,
                    "until": _fmt_until(mr, now),
                })
                hit_main = True
        if hit_main:
            continue
        # 主额度接近耗尽时，不再鼓励使用短时窗口。
        if main_rem is not None and main_rem <= 3:
            continue
        f_rem = _remain_pct(r, "fiveh_pct")
        fr = _parse_reset(r.get("fiveh_reset"))
        if f_rem is not None and f_rem > 10 and fr is not None:
            hours = (fr - now).total_seconds() / 3600
            if 0 <= hours <= _FIVEH_SOON_H:
                out.append({
                    "name": r["name"],
                    "kind": "fiveh",
                    "window_label": r.get("fiveh_label", "5h 窗"),
                    "remain": f_rem,
                    "when": fr,
                    "until": _fmt_until(fr, now),
                })
    out.sort(key=lambda a: a["when"])
    return out


def _alerts_text(alerts: list[dict]) -> list[str]:
    if not alerts:
        return []
    lines = ["# 快刷新 · 剩余额度抓紧用", ""]
    for a in alerts:
        window = a.get("window_label", "5h 窗")
        lines.append(
            f"- **{a['name']}**：{window} {a['until']}刷新，还剩 {a['remain']:.0f}%"
        )
    lines.append("")
    return lines


def _html_text(value: object) -> str:
    """所有网页动态文本先打码邮箱，再转义；本地底账保留原始账号标识。"""
    return html.escape(_mask_email(value), quote=True)


def _alerts_html(alerts: list[dict]) -> str:
    if not alerts:
        return ""
    items = "".join(
        f"<li><span class='alert-name'><b>{_html_text(a['name'])}</b></span>"
        f"<span class='alert-detail'>"
        f"<span class='alert-win'>{_html_text(a.get('window_label', '5h 窗'))}</span>"
        f"<span class='alert-time'>{_html_text(a['until'])}刷新</span>"
        f"<strong class='alert-rem'>还剩 {a['remain']:.0f}%</strong></span></li>"
        for a in alerts
    )
    return f"""<div class="alertband"><h3>即将重置的窗口</h3><ul>{items}</ul></div>"""


# ---------- 输出 ----------

def render(rows: list[dict], *, stamp: str | None = None) -> str:
    rows = _sort_rows(_visible_quota_rows(rows))
    alerts = _alerts(rows)
    stamp = stamp or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# AI 额度快照 {stamp} · 按剩余从小到大", ""]
    for r in rows:
        if r.get("status") != "ok":
            lines.append(f"- **{r['name']}**：{r['status']}")
            continue
        rem = _remain_pct(r)
        if r.get("used_pct") is None and r.get("fiveh_text"):
            window_label = r.get("fiveh_label", "5h 窗")
            rem_s = f"，剩 {rem:g}%" if rem is not None else ""
            s = f"- **{r['name']}**：{window_label}已用 {r['fiveh_text']}{rem_s}，重置 {r.get('fiveh_reset', '?')}"
            if r.get("note"):
                s += f"，{r['note']}"
            lines.append(s)
            continue
        rem_s = ""
        if rem is not None and f"剩 {rem:g}%" not in str(r.get("used_text") or ""):
            rem_s = f"，剩 {rem:g}%"
        s = f"- **{r['name']}**：{_window_period(r)}已用 {r['used_text']}"
        if r.get("used_pct") is not None and "%" not in str(r["used_text"]):
            s += f"（{r['used_pct']}%）"
        s += rem_s
        s += f"，{_window_reset_word(r)} {r.get('reset', '?')}"
        if r.get("fiveh_text"):
            window_label = r.get("fiveh_label", "5h 窗")
            s += f"，{window_label}已用 {r['fiveh_text']}（重置 {r.get('fiveh_reset', '?')}）"
        elif r.get("fiveh_exempt"):
            s += "，Pro 套餐无 5h 限流窗"
        if r.get("note"):
            s += f"，{r['note']}"
        lines.append(s)
    extra = _alerts_text(alerts)
    if extra:
        lines.append("")
        lines.extend(extra)
    return "\n".join(lines)


def _color(pct) -> str:
    if pct is None:
        return "#8b949e"
    if pct < 50:
        return "#3fb950"
    if pct < 80:
        return "#d29922"
    if pct < 95:
        return "#f0883e"
    return "#f85149"


def _provider_meta(raw_name: str) -> tuple[str, str, str]:
    low = (raw_name or "").lower()
    if "codex" in low:
        return ("codex", "OpenAI · Codex", "⚡")
    if raw_name.startswith(agy_quota.CLAUDE_LABEL):
        return ("claude", "Google Antigravity", "🎭")
    if "claude" in low:
        return ("claude", "Anthropic · Claude", "🎭")
    if "argon" in low:
        return ("argon", "Google · Argon", "♊")
    if "gemini" in low or "antigravity" in low:
        return ("gemini", "Google · Gemini", "✨")
    if "kimi" in low:
        return ("kimi", "Moonshot · Kimi", "🌙")
    if "minimax" in low:
        return ("minimax", "MiniMax · Coding", "🎬")
    return ("other", "AI 额度", "🤖")


def _quota_level(row: dict, alert: bool = False) -> str:
    """Classify a source once for the status pill, summary and account filters."""
    remaining = _remain_pct(row, "used_pct")
    short = row.get("fiveh_pct")
    if (row.get("status") != "ok" or row.get("stale") or row.get("cache_fallback")
            or (remaining is None and short is None)):
        return "unknown"
    if remaining == 0 or (short is not None and short >= 100):
        return "limited"
    if (remaining is not None and remaining <= 20) or (short is not None and short >= 80):
        return "low"
    return "soon" if alert else "ok"


def _card(r: dict, alert: dict | None = None) -> str:
    name = _html_text(r["name"])
    level = _quota_level(r, bool(alert))
    pkey, pbadge, _ = _provider_meta(r["name"])
    if r.get("status") != "ok":
        return f"""<div class="card" data-provider="{pkey}" data-state="attn" data-health="unknown"><div class="top"><div class="title-wrap"><span class="pbadge">{pbadge}</span><span class="name">{name}</span></div>
<span class="pill stale">数据异常</span></div><div class="msg">{_html_text(r['status'])}</div></div>"""
    rem = _remain_pct(r)
    has_short = r.get("fiveh_pct") is not None or bool(r.get("fiveh_text"))
    # 没有总额度、只有短时/5h 窗口的模型（如 MiniMax）：主卡片直接展示短时窗口，避免显示空的"已用 未提供"
    if r.get("used_pct") is None and has_short:
        pct = r.get("fiveh_pct")
        pct_txt = _html_text(r.get("fiveh_text") or f"{pct:g}%")
        rem_txt = f"剩 {rem:g}%" if rem is not None else ""
        c = _color(pct)
        window_label = _html_text(r.get("fiveh_label", "5h 窗"))
        win_tag_label = f"⏱️ {window_label}周期配额"
        meta_line = f"重置 {_html_text(r.get('fiveh_reset', '?'))}"
        fiveh = ""
        if r.get("source") not in agy_quota.SOURCES:
            fiveh = (
                '<div class="sub-box single-win">'
                '<div class="sub-head"><span class="sub">♾️ 周期配额模式</span>'
                '<span class="sub-tag">滚动短窗</span></div>'
                '<div class="meta">未提供主窗口数据，仅展示已知的短时额度。</div></div>'
            )
    else:
        pct = r.get("used_pct")
        pct_txt = f"{pct:g}%" if pct is not None else "—"
        rem_txt = f"剩 {rem:g}%" if rem is not None else ""
        c = _color(pct)
        win_tag_label = "本月额度（月窗口）" if _window_kind(r) == "month" else "本周额度（周窗口）"
        reset_txt = _html_text(r.get("reset", "?"))
        # 大号百分比已展示用量，meta 行不再重复，只留重置时间；无主额度时才退回用量文案。
        meta_line = (
            f"重置 {reset_txt}"
            if pct is not None
            else f"{_window_period(r)}已用 {_html_text(r.get('used_text', '?'))} · 重置 {reset_txt}"
        )
        fiveh = ""
        if has_short:
            fp = r.get("fiveh_pct")
            fc = _color(fp)
            f_rem = _remain_pct(r, "fiveh_pct")
            f_rem_badge = f"<span class='sub-rem'>剩 {f_rem:g}%</span>" if f_rem is not None else ""
            f_pct_badge = f"<span class='sub-pct' style='color:{fc}'>{fp:g}%</span>" if fp is not None else ""
            f_exh = " exhausted" if (fp is not None and fp >= 100) else ""
            f_meta = (
                f"重置 {_html_text(r.get('fiveh_reset', '?'))}"
                if fp is not None
                else f"已用 {_html_text(r['fiveh_text'])} · 重置 {_html_text(r.get('fiveh_reset', '?'))}"
            )
            raw_fiveh_label = r.get("fiveh_label", "5h 窗")
            fiveh_title = (
                "5h 限流窗"
                if raw_fiveh_label == "5h 窗"
                else f"{_html_text(raw_fiveh_label)}（5h 限流窗）"
            )
            fiveh = f"""<div class="sub-box{f_exh}"><div class="sub-head"><span class="sub">⚡ {fiveh_title}</span><span class="sub-stats">{f_pct_badge}{f_rem_badge}</span></div>
<div class="bar small"><div class="fill" style="width:{min(100, max(0, fp or 0))}%;background:{fc}"></div></div>
<div class="meta">{f_meta}</div></div>"""
        elif r.get("fiveh_exempt"):
            fiveh = (
                '<div class="sub-box single-win">'
                '<div class="sub-head"><span class="sub">♾️ Pro 套餐 · 独立周配额池</span>'
                '<span class="sub-tag">无 5h 限制</span></div>'
                '<div class="meta">只受 7 天周额度约束，无 5 小时短时窗口限制</div></div>'
            )
        elif r.get("source") not in agy_quota.SOURCES:
            fiveh = (
                '<div class="sub-box single-win">'
                '<div class="sub">5h 窗口未提供</div>'
                '<div class="meta">当前快照无法判断短时额度。</div></div>'
            )
    note = f"<div class='meta dim'>{_html_text(r['note'])}</div>" if r.get("note") else ""
    urgent = " urgent" if alert else ""
    if level == "unknown":
        label = "使用缓存" if r.get("cache_fallback") else "快照过期" if r.get("stale") else "数据缺失"
        pill = f"<span class='pill stale'>{label}</span>"
    elif level == "limited":
        label = "已用完" if _remain_pct(r, "used_pct") == 0 else "5h 已满"
        pill = f"<span class='pill bad'>{label}</span>"
    elif level == "low":
        label = "5h 余量低" if (r.get("fiveh_pct") or 0) >= 80 else "余量低"
        pill = f"<span class='pill warn'>{label}</span>"
    else:
        pill = "<span class='pill warn'>临近重置</span>" if alert else "<span class='pill ok'>正常</span>"
    card_state = "ok" if level == "ok" else "attn"
    return f"""<div class="card{urgent}" data-provider="{pkey}" data-state="{card_state}" data-health="{level}"><div class="top"><div class="title-wrap"><span class="pbadge">{pbadge}</span><span class="name">{name}</span></div>
{pill}</div>
<div class="win-label">{win_tag_label}</div>
<div class="stat-row"><div class="pct" style="color:{c}">{pct_txt}</div>
<div class="remain">{rem_txt}</div></div>
<div class="bar"><div class="fill" style="width:{min(100, max(0, pct or 0))}%;background:{c}"></div></div>
<div class="meta main-meta">{meta_line}</div>
{fiveh}{note}</div>"""


def _summary_strip_html(rows: list[dict], alerts: list[dict]) -> str:
    if not rows:
        return ""
    total = len(rows)
    alert_names = {a["name"] for a in alerts}
    levels = [_quota_level(row, row.get("name") in alert_names) for row in rows]
    exhausted = levels.count("limited")
    healthy = levels.count("ok")
    unknown = levels.count("unknown")
    warn_count = total - exhausted - healthy
    dual_count = sum(row.get("fiveh_pct") is not None and row.get("used_pct") is not None
                     for row in rows)
    rem_vals = [_remain_pct(row, "used_pct") for row, level in zip(rows, levels)
                if level != "unknown" and row.get("used_pct") is not None]
    avg_rem = f"{sum(rem_vals) / len(rem_vals):.0f}%" if rem_vals else "—"
    return (
        '<div class="summary-strip" aria-label="额度概览统计">'
        f'<div class="kpi"><span class="kpi-label">监控源总数</span><span class="kpi-val">{total}</span><span class="kpi-sub">其中 {dual_count} 个有双窗口</span></div>'
        f'<div class="kpi ok"><span class="kpi-label">正常可用</span><span class="kpi-val">{healthy}</span><span class="kpi-sub">已报告窗口余量充足</span></div>'
        f'<div class="kpi warn"><span class="kpi-label">快刷新 / 关注</span><span class="kpi-val">{warn_count}</span><span class="kpi-sub">其中数据待核实 {unknown} 项</span></div>'
        f'<div class="kpi bad"><span class="kpi-label">限流 / 已耗尽</span><span class="kpi-val">{exhausted}</span><span class="kpi-sub">主额度用尽或 5h 满载</span></div>'
        f'<div class="kpi accent"><span class="kpi-label">平均剩余</span><span class="kpi-val">{avg_rem}</span><span class="kpi-sub">有效主窗口等权平均</span></div>'
        '</div>'
    )


_finance_md = os.environ.get("QUOTA_FINANCE_MD", "").strip()
FINANCE_MD = Path(_finance_md) if _finance_md else None
FINANCE_CONFIG_PATH = Path(os.environ.get(
    "QUOTA_FINANCE_CONFIG",
    str(HOME / ".cache/ai-quota-monitor/finance.json"),
))


def _load_finance_config(path: Path | None = None) -> dict:
    """读取本机私有财务配置（笔记路径与公开脱敏映射）；不存在时返回空配置。"""
    config_path = path or FINANCE_CONFIG_PATH
    if not config_path.exists():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        version = data.get("version", 1)
        if type(version) is not int or version != 1:
            raise ValueError
        finance_md = data.get("finance_md")
        if finance_md is not None and not isinstance(finance_md, str):
            raise ValueError
        replacements = data.get("public_replacements")
        if replacements is not None:
            if not isinstance(replacements, dict) or any(
                not isinstance(k, str) or not k or not isinstance(v, str)
                for k, v in replacements.items()
            ):
                raise ValueError
        return data
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("财务私有配置缺失或格式无效") from exc


def _resolve_finance_md(config: dict | None = None) -> Path | None:
    if FINANCE_MD is not None:
        return FINANCE_MD
    env_path = os.environ.get("QUOTA_FINANCE_MD", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    cfg = _load_finance_config() if config is None else config
    raw = cfg.get("finance_md", "") if isinstance(cfg, dict) else ""
    return Path(raw.strip()).expanduser() if isinstance(raw, str) and raw.strip() else None


def _strip_md(s: str) -> str:
    return s.replace("**", "").replace("~~", "").strip()


def _load_finance() -> dict:
    """解析订阅、私有预存余额、历史充值、非 AI 订阅与合计口径。"""
    out = {"subs": [], "prepaid": [], "ledger": [], "non_ai": [], "total_ai": "", "total_all": ""}
    finance_path = _resolve_finance_md()
    if finance_path is None:
        return out
    try:
        text = finance_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return out
    section = ""
    prepaid_public_column = None
    in_non_ai = False
    for line in text.splitlines():
        if line.startswith("## 一、"):
            in_non_ai = False
            section = "subs"; continue
        if line.startswith("## 二、"):
            in_non_ai = False
            section = "ledger"; continue
        if line == "## ChatGPT 预存余额与扣费计划（私密）":
            in_non_ai = False
            prepaid_public_column = None
            section = "prepaid"; continue
        if line.startswith("## "):
            in_non_ai = False
            if section in ("subs", "prepaid", "ledger"):
                section = ""
        if section and line.startswith("|") and "---" not in line:
            cells = [
                _strip_md(c.replace(r"\|", "|"))
                for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))
            ]
            if section == "prepaid" and cells[0] == "账号":
                prepaid_public_column = (
                    cells.index("公开展示名", 6) if "公开展示名" in cells[6:] else None
                )
            if section == "subs" and len(cells) >= 5 and cells[0] != "产品":
                if "已停用" not in cells[1] and "已停用" not in cells[0]:
                    out["subs"].append({"name": cells[0], "cost": cells[2], "renewal": cells[4]})
            elif section == "ledger" and len(cells) >= 3 and cells[0] != "日期":
                out["ledger"].append({"date": cells[0], "item": cells[1], "amount": cells[2]})
            elif section == "prepaid" and len(cells) >= 6 and cells[0] != "账号":
                account = dict(zip(
                    ("name", "as_of", "balance", "debit", "covered", "next_topup"), cells[:6],
                ))
                account["public_name"] = (
                    cells[prepaid_public_column]
                    if prepaid_public_column is not None and len(cells) > prepaid_public_column
                    else ""
                )
                out["prepaid"].append(account)
        m = re.search(r"(?<!非 )AI 固定订阅合计（本人实付）：约\s*([\d.]+\s*元/月)", line)
        if m:
            out["total_ai"] = m.group(1)
        m2 = re.search(r"固定订阅总额约\s*\**([\d.]+\s*元/月)", line)
        if m2:
            out["total_all"] = m2.group(1)
        if re.match(r"^\s*-\s*\*{0,2}非 AI 固定订阅\*{0,2}：", line):
            in_non_ai = True
            continue
        if in_non_ai:
            if line.strip().startswith("- ") and not line.startswith((" ", "\t")):
                in_non_ai = False
            elif line.startswith((" ", "\t")):
                sub_item = re.match(r"^\s*-\s*([^：]+)：(.+)$", line)
                if sub_item:
                    out["non_ai"].append(
                        f"{_strip_md(sub_item.group(1))}：{_strip_md(sub_item.group(2))}"
                    )
                    continue
        m3 = re.match(
            r"^\s*-\s*(iCloud|得到会员|得到大脑会员|微信读书|百度网盘|视频会员|ikuuu[^：]*)：(.+)$",
            line,
        )
        if m3:
            out["non_ai"].append(f"{m3.group(1)}：{_strip_md(m3.group(2))}")
    return out


_SVC_ICONS = [
    ("ChatGPT", "⚡"), ("Codex", "⚡"), ("GPT", "⚡"), ("Kimi", "🌙"),
    ("Gemini", "♊"), ("Google", "♊"), ("MiniMax", "🎬"), ("智谱", "🧠"),
    ("ChatGLM", "🧠"), ("Grok", "🚀"), ("中转", "🔀"), ("DeepSeek", "🔍"),
    ("Claude", "🎭"), ("土区", "🪙"), ("TRY", "🪙"), ("VPS", "🖥️"),
    ("云服务器", "🖥️"), ("域名", "🌐"), ("节点", "🌐"), ("ikuuu", "🌐"),
    ("科学上网", "🌐"), ("ReadPaper", "📄"),
    ("iCloud", "☁️"), ("得到", "🎧"), ("微信读书", "📚"), ("百度网盘", "💾"),
    ("视频", "📺"),
]

_SUB_PROVIDERS = (
    ("chatgpt", "codex", "⚡ OpenAI · ChatGPT"),
    ("codex", "codex", "⚡ OpenAI · Codex"),
    ("kimi", "kimi", "🌙 Moonshot · Kimi"),
    ("gemini", "gemini", "♊ Google · Gemini"),
    ("google", "gemini", "♊ Google"),
    ("minimax", "minimax", "🎬 MiniMax"),
    ("智谱", "zhipu", "🧠 智谱 AI"),
    ("chatglm", "zhipu", "🧠 智谱 AI"),
    ("中转", "proxy", "🔀 第三方中转"),
    ("deepseek", "deepseek", "🔍 DeepSeek"),
    ("claude", "claude", "🎭 Anthropic · Claude"),
)


def _svc_icon(name: str) -> str:
    for k, v in _SVC_ICONS:
        if k.lower() in name.lower():
            return v
    return "📦"


def _sub_provider_meta(name: str) -> tuple[str, str]:
    lowered = name.lower()
    for needle, key, badge in _SUB_PROVIDERS:
        if needle in lowered:
            return key, badge
    return "", "📦 订阅服务"


def _split_cost_headline(cost: str) -> tuple[str, str]:
    """把长括号说明或补充说明拆离主价格，避免大字号金额区折行过长。"""
    text = cost.strip()
    m = re.fullmatch(r"([^（(]+?)\s*[（(](.+)[）)]", text)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    if (len(text) > 16 or "不计入" in text) and "，" in text:
        head, rest = text.split("，", 1)
        return head.strip(), rest.strip()
    return text, ""


def _short_renewal(s: str) -> str:
    """把冗长的刷新/到期描述收成一行：每月 X/Y 日 + 到期或下次扣费日。"""
    days = re.findall(r"每月\s*(\d+)\s*日", s)
    expiry = re.search(r"(\d{4}-\d{2}-\d{2})\s*(?:到期|续费)", s)
    next_debit = re.search(r"下次扣费\s*(\d{4}-\d{2}-\d{2})", s)
    parts = []
    if days:
        parts.append("每月 " + "/".join(days) + " 日")
    if expiry:
        exp_text = expiry.group(1) + " 到期"
        if "不续" in s:
            exp_text += "（不续）"
        parts.append(exp_text)
    elif next_debit:
        parts.append("下次扣费 " + next_debit.group(1))
    if parts:
        return "；".join(parts)
    return s if len(s) <= 20 else s[:19] + "…"


def _extract_expiry_date(text: str) -> str | None:
    m = re.search(r"(\d{4}-\d{2}-\d{2})\s*(?:到期|续费)|下次扣费\s*(\d{4}-\d{2}-\d{2})", text)
    return (m.group(1) or m.group(2)) if m else None


def _days_left(expiry: str) -> int | None:
    try:
        return (dt.date.fromisoformat(expiry) - dt.date.today()).days
    except Exception:  # noqa: BLE001
        return None


def _countdown_pill(expiry: str | None) -> str:
    if not expiry:
        return ""
    d = _days_left(expiry)
    if d is None:
        return ""
    if d < 0:
        return "<span class='cd red'>已到期</span>"
    if d < 30:
        cls = "red"
    elif d < 60:
        cls = "yellow"
    else:
        cls = "green"
    return f"<span class='cd {cls}'>剩 {d} 天</span>"


def _sub_status_pill(expiry: str | None, cost: str, renewal: str) -> str:
    if "不续" in renewal:
        d = _days_left(expiry) if expiry else None
        if d is not None and d >= 0:
            return f"<span class='cd neutral'>剩 {d} 天·不续</span>"
        return "<span class='cd neutral'>已停续</span>"
    pill = _countdown_pill(expiry)
    if pill:
        return pill
    combined = f"{cost} {renewal}"
    if any(word in combined for word in ("按量", "余额", "耗尽")):
        return "<span class='cd neutral'>按量余额</span>"
    if "每月" in renewal:
        return "<span class='cd neutral'>周期自动续</span>"
    return ""


def _nonai_expiry_days(desc: str) -> int | None:
    """提取在续非 AI 订阅的剩余天数；已停续或 0 元白嫖不计入临近到期告警。"""
    if "不续" in desc or "已到期" in desc or desc.startswith("0 元") or "白嫖" in desc:
        return None
    expiry = _extract_expiry_date(desc)
    return _days_left(expiry) if expiry else None


def _subs_kpi_strip_html(
    fin: dict,
    visible_subs: list[dict],
    prepaid_accounts: list[dict],
    pub,
) -> str:
    expiring: list[tuple[int, str]] = []
    for sub in visible_subs:
        renewal_text = pub(sub["renewal"])
        if "不续" in renewal_text:
            continue
        expiry = _extract_expiry_date(renewal_text)
        if not expiry:
            continue
        days = _days_left(expiry)
        if days is not None and days < 30:
            expiring.append((days, pub(sub["name"]).split("（", 1)[0].strip()))
    for raw in fin.get("non_ai", []):
        text = pub(raw)
        title, desc = text.split("：", 1) if "：" in text else (text, "")
        days = _nonai_expiry_days(desc)
        if days is not None and days < 30:
            expiring.append((days, title.split("（", 1)[0].strip()))
    expiring.sort()

    ai_val = _html_text(pub(fin["total_ai"])) if fin.get("total_ai") else "—"
    all_val = _html_text(pub(fin["total_all"])) if fin.get("total_all") else "—"
    exp_cls = "warn" if expiring else "ok"
    if expiring:
        days_hint = "已到期" if expiring[0][0] < 0 else f"剩 {expiring[0][0]} 天"
        exp_sub = f"最近：{_html_text(expiring[0][1])}（{days_hint}）"
    else:
        exp_sub = "未来 30 天无临近到期"
    ledger = fin.get("ledger", [])
    latest_date = next(
        (str(item.get("date", "")).strip() for item in reversed(ledger) if item.get("date")),
        "",
    )
    if prepaid_accounts and latest_date:
        ledger_sub = f"预存计划 {len(prepaid_accounts)} 账号 · 最新 {latest_date}"
    elif latest_date:
        ledger_sub = f"最新记录 {latest_date}"
    else:
        ledger_sub = "暂无充值台账"

    return (
        '<div class="summary-strip subs-kpi" aria-label="订阅账单汇总">'
        f'<div class="kpi accent"><span class="kpi-label">AI 固定月均</span><span class="kpi-val">{ai_val}</span>'
        f'<span class="kpi-sub">在用列表 {len(visible_subs)} 项（含共享/按量）</span></div>'
        f'<div class="kpi"><span class="kpi-label">含非 AI 合计</span><span class="kpi-val">{all_val}</span>'
        f'<span class="kpi-sub">非 AI 固定订阅 {len(fin.get("non_ai", []))} 项</span></div>'
        f'<div class="kpi {exp_cls}"><span class="kpi-label">30 天内到期 / 扣费</span>'
        f'<span class="kpi-val">{len(expiring)}</span><span class="kpi-sub">{exp_sub}</span></div>'
        f'<div class="kpi"><span class="kpi-label">历史消费台账</span><span class="kpi-val">{len(ledger)} 笔</span>'
        f'<span class="kpi-sub">{_html_text(ledger_sub)}</span></div>'
        '</div>'
    )


def _sub_card_html(sub: dict, pub) -> str:
    name, cost, renewal = pub(sub["name"]), pub(sub["cost"]), pub(sub["renewal"])
    provider_key, badge = _sub_provider_meta(name)
    provider_attr = f' data-provider="{provider_key}"' if provider_key else ""
    expiry = _extract_expiry_date(renewal)
    days = _days_left(expiry) if expiry else None
    urgent_cls = " urgent" if days is not None and days < 30 and "不续" not in renewal else ""
    pill = _sub_status_pill(expiry, cost, renewal)

    headline, note = _split_cost_headline(cost)
    cost_cls = "scost-main"
    if headline in {"0", "0 元"}:
        cost_cls += " free"
    elif "免费" in headline or ("付费" in headline and "不计入" in cost):
        cost_cls += " compact free"
    elif len(headline) > 22:
        cost_cls += " compact long"
    elif len(headline) > 13:
        cost_cls += " compact"
    note_html = f'<div class="scost-note">{_html_text(note)}</div>' if note else ""

    return (
        f'<div class="scard sub-card{urgent_cls}"{provider_attr}>'
        f'<div class="top"><div class="title-wrap"><span class="pbadge">{_html_text(badge)}</span>'
        f'<div class="sname">{_html_text(name)}</div></div>{pill}</div>'
        f'<div class="{cost_cls}">{_html_text(headline)}</div>'
        f'{note_html}'
        f'<div class="meta dim">📅 {_html_text(_short_renewal(renewal))}</div>'
        '</div>'
    )


def _prepaid_cards_html(prepaid_accounts: list[dict], pub) -> str:
    if not prepaid_accounts:
        return ""
    cards = []
    for account in prepaid_accounts:
        raw_name = account.get("name", "")
        acct_name = pub(raw_name)
        is_apple = "apple" in f"{raw_name} {acct_name}".lower()
        provider_key, badge = (
            ("apple", "🍎 Apple · 土区余额池")
            if is_apple else ("codex", "⚡ OpenAI · 土区预存池")
        )
        as_of = pub(account["as_of"])
        debit = pub(account["debit"]).strip()
        covered = pub(account["covered"]).strip()
        next_topup = pub(account["next_topup"]).strip()
        has_schedule = debit not in ("", "—", "-", "无", "暂停")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", next_topup):
            pill = _countdown_pill(next_topup)
            foot_html = f'<div class="meta dim">⏳ 需在 {_html_text(next_topup)} 扣费前补款</div>'
        else:
            label = next_topup if next_topup and next_topup not in ("—", "-") else "余额留存"
            pill = f"<span class='cd neutral'>{_html_text(label)}</span>"
            foot_html = '<div class="meta dim">📌 暂无自动扣费计划</div>'
        smeta = (
            f"截至 {_html_text(as_of)} · 每次扣费 {_html_text(debit)}"
            if has_schedule else f"截至 {_html_text(as_of)} · 暂不自动扣费"
        )
        box_label = "可覆盖扣费" if has_schedule else "用途备注"
        cards.append(
            f'<div class="scard prepaid-card" data-provider="{provider_key}">'
            f'<div class="top"><div class="title-wrap"><span class="pbadge">{badge}</span>'
            f'<div class="sname">{_html_text(acct_name)}</div></div>{pill}</div>'
            f'<div class="scost-main">余额 {_html_text(pub(account["balance"]))}</div>'
            f'<div class="smeta">{smeta}</div>'
            f'<div class="sub-box"><div class="meta">{box_label}：{_html_text(covered)}</div></div>'
            f'{foot_html}</div>'
        )
    return (
        '<div class="section-head"><h2>💰 土区预存余额与扣费计划</h2>'
        f'<span class="section-count">{len(prepaid_accounts)} 个账号</span></div>'
        f'<div class="prepaid-grid">{"".join(cards)}</div>'
        '<div class="sub">TRY 为土耳其里拉。余额为所示日期的人工记录；扣费计划按每次金额不变估算，未来扣款尚未记为支出。</div>'
    )


def _ledger_table_html(ledger: list[dict], pub) -> str:
    rows_html = []
    limit = 8
    recent_items = list(reversed(ledger))
    for idx, item in enumerate(recent_items):
        amount = pub(item["amount"])
        raw_amt = amount.strip()
        if raw_amt.startswith("-") or any(k in raw_amt for k in ("回款", "冲抵", "获赠")):
            amt_cls = "amt credit"
        elif raw_amt in {"0", "0 元"} or raw_amt.startswith("0 元"):
            amt_cls = "amt zero"
        else:
            amt_cls = "amt"
        extra_attr = ' class="ledger-extra" hidden' if idx >= limit else ""
        rows_html.append(
            f"<tr{extra_attr}><td class='ldate'>{_html_text(item['date'])}</td>"
            f"<td class='litem'>{_svc_icon(item['item'])} {_html_text(pub(item['item']))}</td>"
            f"<td class='{amt_cls}'>{_html_text(amount)}</td></tr>"
        )
    toggle_html = ""
    if len(recent_items) > limit:
        toggle_html = (
            f'<div class="ledger-footer">'
            f'<button type="button" class="ledger-toggle" id="ledgerToggle" aria-expanded="false" '
            f'data-total="{len(recent_items)}" data-limit="{limit}">'
            f'展开全部 {len(recent_items)} 笔明细 ↓</button></div>'
            '<script>(()=>{const btn=document.getElementById("ledgerToggle");if(!btn)return;'
            'let expanded=false;btn.addEventListener("click",()=>{'
            'expanded=!expanded;btn.setAttribute("aria-expanded",String(expanded));'
            'document.querySelectorAll("tr.ledger-extra").forEach(tr=>{tr.hidden=!expanded;});'
            'btn.textContent=expanded?"收起历史明细 ↑":`展开全部 ${btn.dataset.total} 笔明细 ↓`;'
            '});})();</script>'
        )
    return (
        '<div class="section-head"><h2>📒 消费台账（历史充值）</h2>'
        f'<span class="section-count">共 {len(ledger)} 笔 · 按时间倒序</span></div>'
        '<div class="table-wrap"><table class="ledger">'
        '<thead><tr><th>日期</th><th>项目</th><th class="amt">金额</th></tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>{toggle_html}'
    )


def _ordered_replacements(cfg: dict | None) -> list[tuple[str, str]]:
    return sorted(
        ((cfg or {}).get("public_replacements") or {}).items(),
        key=lambda kv: len(kv[0]),
        reverse=True,
    )


def _apply_replacements(text: str, replacements: list[tuple[str, str]]) -> str:
    out = text
    for src, dst in replacements:
        out = out.replace(src, dst)
    return out


def _nonai_cards_html(non_ai: list[str], pub) -> str:
    cards = []
    for raw in non_ai:
        text = pub(raw)
        title, desc = text.split("：", 1) if "：" in text else (text, "")
        days = _nonai_expiry_days(desc)
        if "不续" in desc or "已到期" in desc:
            pill = "<span class='cd neutral'>已停续</span>"
        elif desc.startswith("0 元") or "白嫖" in desc:
            pill = "<span class='cd green'>0 元</span>"
        else:
            pill = _countdown_pill(_extract_expiry_date(desc))
        urgent_cls = " urgent" if days is not None and days < 30 else ""
        desc_html = f'<div class="nonai-desc">{_html_text(desc)}</div>' if desc else ""
        cards.append(
            f'<article class="scard nonai-card{urgent_cls}" aria-label="{_html_text(text)}">'
            f'<div class="top"><div class="sname">{_svc_icon(title)} {_html_text(title)}</div>{pill}</div>'
            f'{desc_html}</article>'
        )
    return (
        '<div class="section-head"><h2>🧾 非 AI 固定订阅</h2>'
        f'<span class="section-count">共 {len(non_ai)} 项</span></div>'
        f'<div class="grid nonai-grid">{"".join(cards)}</div>'
    )


def _subs_html(
    public: bool,
    replacements: list[tuple[str, str]] | None = None,
) -> str:
    fin = _load_finance()
    cfg = _load_finance_config() if (public and replacements is None) else {}
    return _render_subscriptions(fin, public, replacements, cfg)


def _render_subscriptions(fin: dict, public: bool, replacements=None, cfg=None) -> str:
    """Render a loaded finance view or the isolated synthetic fixture."""
    prepaid_accounts = fin.get("prepaid", [])
    if public:
        prepaid_accounts = [
            {**account, "name": account["public_name"]}
            for account in prepaid_accounts if account.get("public_name")
        ]
    if not fin["subs"] and not fin["ledger"] and not prepaid_accounts and not fin.get("non_ai"):
        return ""

    active_replacements = (
        replacements if replacements is not None else _ordered_replacements(cfg)
    ) if public else []

    def pub(s: str) -> str:
        return _apply_replacements(s, active_replacements) if public else s

    visible_subs = [r for r in fin["subs"] if not _subscription_hidden(r["name"])]
    kpi_strip = _subs_kpi_strip_html(fin, visible_subs, prepaid_accounts, pub)
    sub_cards = "".join(_sub_card_html(r, pub) for r in visible_subs)
    prepaid_html = _prepaid_cards_html(prepaid_accounts, pub)
    ledger_html = _ledger_table_html(fin["ledger"], pub)
    nonai_html = _nonai_cards_html(fin["non_ai"], pub)

    return (
        f'{kpi_strip}'
        '<div class="section-head"><h2>💳 订阅 · 到期 · 续费</h2>'
        f'<span class="section-count">共 {len(visible_subs)} 项</span></div>'
        f'<div class="grid">{sub_cards}</div>'
        f'{prepaid_html}'
        f'{nonai_html}'
        f'{ledger_html}'
    )


PUBLIC_LABELS = {"Kimi · 本人（948/年）": "Kimi · 主账号"}

_HIST_PUBLIC = {"Kimi · 本人": "Kimi · 主账号"}


def _mask_email(text) -> str:
    """网页不暴露完整邮箱：保留首字符，其余打码。"""
    return re.sub(r"([\w.+-])[\w.+-]*(?=@)", r"\1***", str(text))


def _public_name(
    name: str,
    replacements: list[tuple[str, str]] | None = None,
) -> str:
    mapped = PUBLIC_LABELS.get(name, _HIST_PUBLIC.get(name, name))
    if replacements:
        mapped = _apply_replacements(mapped, replacements)
    return _mask_email(mapped)


def _reset_marker_minutes(raw: str | None) -> int | None:
    """把周期重置标记归一化为闰年内分钟数，不依赖日志采集年份。"""
    if not raw:
        return None
    s = str(raw).strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", s)
    if m:
        month, day, hh, mm = (int(x) for x in m.groups()[1:])
    else:
        m = re.search(r"(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", s)
        if m:
            month, day, hh, mm = (int(x) for x in m.groups())
        else:
            m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s+(\d{1,2}):(\d{2})", s)
            if not m or m.group(1) not in _MONTHS:
                return None
            month = _MONTHS[m.group(1)]
            day, hh, mm = (int(x) for x in m.groups()[1:])
    try:
        marker = dt.datetime(2000, month, day, hh, mm)
    except ValueError:
        return None
    return int((marker - dt.datetime(2000, 1, 1)).total_seconds() // 60)


def _is_window_reset(previous: tuple[str, float, str], current: tuple[str, float, str]) -> bool:
    """判断相邻快照间是否跨过主额度窗口；优先使用重置时间，缺失时才看明显回落。"""
    _, previous_pct, previous_reset = previous
    _, current_pct, current_reset = current
    previous_marker = _reset_marker_minutes(previous_reset)
    current_marker = _reset_marker_minutes(current_reset)
    if previous_marker is not None and current_marker is not None:
        minutes_per_leap_year = 366 * 24 * 60
        advance = (current_marker - previous_marker) % minutes_per_leap_year
        # 周额度约 7 天、月额度约 28~31 天，都算一次周期重置。
        if 5 * 24 * 60 <= advance <= 9 * 24 * 60:
            return True
        return 26 * 24 * 60 <= advance <= 32 * 24 * 60
    return previous_pct - current_pct >= 20.0


def _daily_deltas(days: int = 7, *, public: bool = False, include_window: bool = False) -> list[tuple[str, list[dict]]]:
    """从 LOG_CSV 计算每源每日消耗（主额度计数口径）。

    普通日为当天末次快照 − 前一日末次快照；跨周期重置时按重置前、后两段相加。
    底账首日或快照中断后的首日无连续前值，从当天首次快照起算（partial 标记）。
    返回 [(日期, [行...]), ...]，新日期在前。
    """
    if not LOG_CSV.exists():
        return []
    hidden_names = _public_hidden_codex_names() if public else set()
    by_day: dict[str, dict[str, list[tuple[str, float, str]]]] = {}
    dates_by_name: dict[str, list[str]] = {}
    series_names: dict[str, str] = {}
    kinds: dict[str, str] = {}
    with open(LOG_CSV, encoding="utf-8") as f:
        for r in csv.reader(f):
            if len(r) < 4 or not r[0] or not r[0][0].isdigit() or r[2] != "ok":
                continue
            try:
                pct = float(r[3])
            except ValueError:
                continue
            name = r[1].split("（")[0].strip()  # 合并标签改名（如 Kimi 本人 99/月→948/年）
            if not (0 <= pct < float("inf")):
                continue
            if name == "Gemini · Cloud (Claude)":
                name = "Gemini · Claude"
            elif name == "Gemini · 3.8 Flash":
                name = "Gemini 4 Hydrogen"
            if _quota_hidden(name) or name.casefold() in hidden_names:
                continue
            day_str = r[0][:10]
            reset = r[5] if len(r) > 5 else ""
            # 窗口类型不同的快照不是同一条曲线（Kimi 从周窗改成月窗），分开统计避免算出假消耗。
            kind = r[7] if len(r) > 7 and r[7] else "week"
            series = name if kind == "week" else f"{name}\u0000{kind}"
            day_map = by_day.setdefault(day_str, {})
            if series not in day_map:
                day_map[series] = []
                dates_by_name.setdefault(series, []).append(day_str)
                series_names[series] = name
                kinds[series] = kind
            day_map[series].append((r[0], pct, reset))
    prev_day_for: dict[tuple[str, str], str] = {}
    for series, day_list in dates_by_name.items():
        sorted_days = sorted(day_list)
        for prev_d, curr_d in zip(sorted_days, sorted_days[1:]):
            prev_day_for[(curr_d, series)] = prev_d
    dates = sorted(by_day, reverse=True)[:days]
    out = []
    for d in dates:
        rows = []
        for series, snaps in sorted(by_day[d].items()):
            name = series_names[series]
            snaps.sort()
            previous_day = prev_day_for.get((d, series))
            try:
                is_consecutive = (
                    previous_day is not None
                    and dt.date.fromisoformat(d) - dt.date.fromisoformat(previous_day) == dt.timedelta(days=1)
                )
            except ValueError:
                is_consecutive = False
            if is_consecutive:
                # 前一日末次快照必须取同一条曲线（同类 window_kind），不能按显示名查。
                previous = sorted(by_day[previous_day][series])[-1]
                sequence = [previous, *snaps]
                partial = False
            else:
                if len(snaps) < 2:
                    continue
                sequence = snaps
                partial = True

            delta = 0.0
            segment_start = sequence[0][1]
            reset = False
            for previous, current in zip(sequence, sequence[1:]):
                if _is_window_reset(previous, current):
                    delta += max(0.0, previous[1] - segment_start)
                    segment_start = 0.0
                    reset = True
            delta += max(0.0, sequence[-1][1] - segment_start)
            rows.append({"name": name, "delta": round(delta, 1),
                         **({"window_kind": kinds[series]} if include_window else {}),
                         "reset": reset, "partial": partial})
        out.append((d, rows))
    return out


def _history_html(public: bool, days: int = 7, controls: bool = False,
                  more_href: str = "",
                  replacements: list[tuple[str, str]] | None = None) -> str:
    """每日消耗柱状图：按天分块，源按消耗降序，纯 CSS 横条。"""
    history_days = _daily_deltas(days=days, public=public, include_window=True)
    return _render_history(history_days, public, days, controls, more_href, replacements)


def _render_history(history_days, public, days, controls, more_href="", replacements=None):
    """Render visible deltas by calendar day. Keep gaps instead of stretching time."""

    if not history_days:
        return '<p class="no-data">暂无连续的用量记录。</p>' if controls else ""
    if public and replacements is None:
        replacements = _ordered_replacements(_load_finance_config())
    blocks = []
    source_names: set[str] = set()
    for index, (d, rows) in enumerate(history_days):
        try:
            day_index = (dt.date.fromisoformat(history_days[0][0]) - dt.date.fromisoformat(d)).days
        except ValueError:
            day_index = index
        if day_index >= days:
            continue
        shown = [r for r in rows if r["delta"] > 0.05]
        resets = [r for r in rows if r["reset"] and r["delta"] <= 0.05]
        lines = []
        if shown:
            mx = max(r["delta"] for r in shown)
            for r in sorted(shown, key=lambda x: -x["delta"]):
                name = _public_name(r["name"], replacements) if public else r["name"]
                source_names.add(name)
                w = max(3, round(r["delta"] / mx * 100))
                kind = "month" if r.get("window_kind") == "month" else "week"
                tags = ("*" if r["partial"] else "") + (" ↺" if r["reset"] else "")
                lines.append(
                    f'<div class="hrow" data-source="{_html_text(name)}" data-kind="{kind}">'
                    f'<span class="hname" title="{_html_text(name)}">{_html_text(name)}</span>'
                    f'<div class="hbar"><div class="hfill" style="width:{w}%"></div></div>'
                    f'<span class="hval">+{r["delta"]:g}%{tags}</span></div>')
        else:
            lines.append('<div class="hrow dim">当日未记录到消耗</div>')
        for r in resets:
            kind = "month" if r.get("window_kind") == "month" else "week"
            name = _public_name(r["name"], replacements) if public else r["name"]
            source_names.add(name)
            lines.append(
                f'<div class="hrow dim" data-source="{_html_text(name)}" data-kind="{kind}">'
                f'{_html_text(name)} ↺ 周期重置</div>')
        day_meta = f'<span class="hdate-meta">{len(shown)} 项有消耗</span>' if shown else ""
        blocks.append(
            f'<div class="hday" data-day-index="{day_index}" data-date="{_html_text(d)}">'
            f'<div class="hdate"><span class="hdate-day">{_html_text(d[5:])}</span>{day_meta}</div>'
            f'{"".join(lines)}</div>')

    tools = ""
    if controls:
        options = "".join(
            f'<option value="{_html_text(name)}">{_html_text(name)}</option>'
            for name in sorted(source_names)
        )
        tools = f'''<div class="history-tools">
<div class="range-switch" aria-label="历史范围">
<button type="button" class="active" data-days="7">最近 7 天</button>
<button type="button" data-days="30">最近 30 天</button>
</div>
<label class="source-filter">账号
<select id="sourceFilter"><option value="">全部账号</option>{options}</select>
</label></div>'''
    more = (
        f'<a class="more-link" href="{_html_text(more_href)}">查看 30 天完整记录 →</a>'
        if more_href else ""
    )
    empty_box = (
        '<div id="historyEmpty" class="hday" hidden>'
        '<div class="hrow dim">所选时间范围内暂无该账号消耗记录</div></div>'
        if controls else ""
    )
    return ('<div class="section-head"><h2>📊 每日消耗（主额度口径）</h2>' + more + '</div>'
            + tools + "".join(blocks) + empty_box
            + '<div class="sub">每日用量按主窗口已用比例的变化计算，单位为百分点。↺ 表示跨周期重置，重置前后分段相加。'
              '* 表示仅计入当天首次快照后的用量。5 小时窗口不计入。'
              '横条相对当日最大值缩放。</div>')


def _nav_html(active: str) -> str:
    links = (
        ("overview", "index.html", "额度概览"),
        ("history", "history.html", "每日消耗"),
        ("subscriptions", "subscriptions.html", "订阅账单"),
    )
    items = []
    for key, href, label in links:
        current = ' class="active" aria-current="page"' if key == active else ""
        items.append(f'<a href="{href}"{current}>{label}</a>')
    return '<nav class="nav" aria-label="页面导航">' + "".join(items) + "</nav>"


def _freshness_html(now: str, *, auto_update: bool = False) -> str:
    """概览页原位更新；其他页保留筛选和阅读状态，并提示新版。"""
    return f'''<div id="updateNotice" class="update-notice" data-current="{_html_text(now)}" hidden>
发现有新数据 <button type="button" id="reloadLatest">点击更新</button></div>
<script>
(()=>{{
  const notice=document.getElementById('updateNotice');
  let current=notice.dataset.current;
  let checking=false;
  async function checkLatest(){{
    if(checking || document.hidden) return;
    checking=true;
    try{{
      const url=new URL(location.href);
      url.searchParams.set('_quota_check',Math.floor(Date.now()/60000));
      const response=await fetch(url,{{cache:'no-store',signal:AbortSignal.timeout(15000)}});
      if(!response.ok) return;
      const updated=new DOMParser().parseFromString(await response.text(),'text/html');
      const latest=updated.querySelector('meta[name="quota-generated-at"]')?.content;
      if(!latest || latest<=current) return;
      const content=document.getElementById('quotaContent');
      const replacement=updated.getElementById('quotaContent');
      const timestamp=updated.querySelector('.ts');
      if({str(auto_update).lower()} && content && replacement && timestamp){{
        const scrollY=window.scrollY;
        const active=document.activeElement;
        const restore=content.contains(active) ? active.id : '';
        content.replaceChildren(...replacement.childNodes);
        document.querySelector('.ts').textContent=timestamp.textContent;
        document.title=updated.title;
        document.querySelector('meta[name="quota-generated-at"]').content=latest;
        current=latest;
        notice.dataset.current=latest;
        notice.hidden=true;
        window.__applyOverviewFilter?.();
        const control=restore && document.getElementById(restore);
        if(control) {{
          control.focus({{preventScroll:true}});
        }}
        window.scrollTo(0,scrollY);
      }}else{{
        notice.hidden=false;
      }}
    }}catch(_error){{}}finally{{checking=false;}}
  }}
  document.getElementById('reloadLatest').addEventListener('click',()=>{{
    const url=new URL(location.href);
    url.searchParams.set('_quota_check',Date.now());
    location.replace(url);
  }});
  document.addEventListener('visibilitychange',()=>{{if(!document.hidden) checkLatest();}});
  setInterval(checkLatest,60*1000);
  checkLatest();
}})();
</script>'''


def _account_tools() -> str:
    """Leave room for provider filters and preserve the original sorting controls."""
    return """<div class="account-tools">
<select id="accountStatus" aria-label="按状态筛选">
<option value="all">全部状态</option><option value="ok">正常</option>
<option value="low">余量偏低</option><option value="soon">临近重置</option>
<option value="limited">限流或耗尽</option><option value="unknown">数据待核实</option></select>
<select id="accountOrder" aria-label="排列顺序">
<option value="asc">剩余从低到高</option><option value="desc">剩余从高到低</option>
<option value="short">5h 已用优先</option><option value="name">按账号名称</option></select>
<button type="button" id="accountReset" title="重置筛选和排序"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 10a8 8 0 1 1 1 7M4 4v6h6"/></svg>重置</button></div>"""


def _overview_filter_bar(visible_rows: list[dict], alerts: list[dict]) -> str:
    if not visible_rows:
        return ""
    alert_names = {a.get("name") for a in alerts}
    counts: dict[str, int] = {}
    attn_count = 0
    for r in visible_rows:
        pkey, _, _ = _provider_meta(r.get("name", ""))
        group_key = "gemini" if pkey in {"gemini", "argon"} else pkey
        counts[group_key] = counts.get(group_key, 0) + 1
        if _quota_level(r, r.get("name") in alert_names) != "ok":
            attn_count += 1
    buttons = [
        f'<button type="button" class="filter-pill active" data-filter="all">全部 ({len(visible_rows)})</button>'
    ]
    if attn_count:
        buttons.append(
            f'<button type="button" class="filter-pill warn" data-filter="attn">全部提醒 ({attn_count})</button>'
        )
    for key, label in (
        ("codex", "Codex"),
        ("kimi", "Kimi"),
        ("gemini", "Gemini"),
        ("claude", "Claude"),
        ("minimax", "MiniMax"),
    ):
        if counts.get(key):
            buttons.append(
                f'<button type="button" class="filter-pill" data-filter="{key}">{label} ({counts[key]})</button>'
            )
    return _toolbar(f'<div class="filter-bar" role="toolbar" aria-label="按模型筛选">{"".join(buttons)}</div>')


def _toolbar(providers: str) -> str:
    """Keep all non-search filters available above the account list."""
    return (f'<div class="toolbar">{providers}{_account_tools()}</div>'
            '<div id="matchInfo" role="status" hidden></div>')


def _overview_footer(summary: str, alerts: str) -> str:
    """Place both full-account panels at the end of the overview."""
    if not summary and not alerts:
        return ""
    return (
        '<section class="overview-footer" aria-label="全部账号概况">'
        '<div class="summary-heading"><h2>统计总览</h2><span>全部账号</span></div>'
        f'{summary}{alerts}</section>'
    )


def _recent_block(history: str) -> str:
    """Keep the latest daily details available just before the overall statistics."""
    return f'<section class="recent">{history}</section>' if history else ""



def _asset(name: str) -> str:
    """Inline application assets so downloaded snapshots continue to work offline."""
    return (Path(__file__).parent / "dashboard" / name).read_text(encoding="utf-8")


def _mark_url(filename: str, *, embedded: bool) -> str:
    """Keep Leo's mark available in a standalone report without a network request."""
    if not embedded:
        return filename
    image = (Path(__file__).parent / "docs" / filename).read_bytes()
    return "data:image/png;base64," + base64.b64encode(image).decode("ascii")


CLOUD_SITE_URL = "https://ops.insistgang.top/ai-quota-monitor/"
PAGE_FILES = {"overview": "index.html", "history": "history.html", "subscriptions": "subscriptions.html"}


def _mirror_notice(page: str) -> str:
    """公开镜像页顶部指向云端看板的入口，镜像本身不提供刷新接口。"""
    href = CLOUD_SITE_URL + ("" if page == "overview" else PAGE_FILES[page])
    return (
        '<div class="mirror-note" style="margin:14px 0 0;padding:10px 14px;'
        'border:1px solid rgba(255,255,255,.14);border-radius:12px;font-size:12.5px;'
        'line-height:1.6;color:#c9d1d9;background:rgba(56,139,253,.08)">'
        '本页是云端每日快照的公开镜像，内容随云端发布同步。实时额度与手动刷新请到'
        f'<a href="{href}" target="_blank" rel="noopener noreferrer" style="color:#58a6ff">'
        '云端看板（需登录）↗</a>。</div>'
    )


def _dashboard_page(*, page: str, now: str, title: str, heading: str,
                    detail: str, content: str, demo: bool, public: bool,
                    site_icons: bool = False, cloud: bool = False,
                    mirror: bool = False) -> str:
    """Assemble a report strictly from its visible markup and static assets."""
    split = page != "all"
    home = "index.html" if split else "#overview"
    mark = _mark_url("apple-touch-icon.png", embedded=not site_icons)
    favicon = _mark_url("favicon-32.png", embedded=not site_icons)
    notice = _mirror_notice(page) if mirror else ""
    navigation = _nav_html(page) if split else (
        '<nav class="nav" aria-label="页面导航">'
        '<a href="#overview">额度概览</a><a href="#history">每日消耗</a>'
        '<a href="#subscriptions">订阅账单</a></nav>'
    )
    freshness = (_freshness_html(now, auto_update=page == "overview")
                 if split and not cloud and not mirror else "")
    interface = _asset("interface.js")
    scripts = []
    style = _asset("page.css")
    if page in ("all", "overview"):
        scripts.append(_asset("overview.js"))
    if page in ("all", "history"):
        scripts.append(_asset("history.js"))
    if page in ("all", "subscriptions"):
        scripts.append(_asset("cost.js"))
        style += _asset("cost.css")
    if not split:
        scripts.append(_asset("tabs.js"))
    if cloud:
        style += _asset("cloud-refresh.css")
        scripts.append(_asset("cloud-refresh.js"))
    script = "\n".join(scripts)
    info = ("公开镜像 · 北京时间" if mirror else "云端快照 · 北京时间" if cloud
            else "合成数据" if demo else "公开快照" if public else "本机看板")
    stamp = "示例时间" if demo else "更新于"
    favicon_ico = '<link rel="icon" href="favicon.ico" sizes="16x16 32x32 48x48">' if site_icons else ""
    return f"""<!doctype html><html lang="zh-CN" data-theme="dark"><head><meta charset="utf-8">
<title>{title} · {now}</title><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="quota-generated-at" content="{now}">
<meta name="theme-color" content="#101521">
<script>{interface}</script>
{favicon_ico}
<link rel="icon" type="image/png" sizes="32x32" href="{favicon}">
<link rel="apple-touch-icon" sizes="180x180" href="{mark}">
<style>{style}</style></head><body>
<div class="mast-bg"><header class="mast"><a class="brand" href="{home}" aria-label="Leo · Quota Monitor，返回额度概览">
<img src="{mark}" width="34" height="34" alt="Leo" class="leo-mark"><span>Quota Monitor</span></a>
{navigation}<div class="links"><a href="https://github.com/insistgang/ai-quota-monitor" target="_blank" rel="noopener noreferrer">GitHub ↗</a><button class="theme-button" type="button" title="切换主题" aria-label="切换主题"></button></div></header></div>
<header class="page-head"><h1>{heading}</h1>
<div class="ts">{stamp} {now} · {info} · {detail}</div></header>
{notice}<main id="quotaContent">{content}</main>
{freshness}
<script>{script}</script>
</body></html>"""


def render_html(rows: list[dict], path: Path | None = None, live: bool = False,
                public: bool = False, page: str = "all", demo: bool = False,
                *, cloud_stamp: str | None = None, mirror: bool = False) -> str:
    if cloud_stamp is not None:
        if not public or live or demo or page == "all":
            raise ValueError("cloud pages require the redacted three-page renderer")
        dt.datetime.strptime(cloud_stamp, "%Y-%m-%d %H:%M:%S")
    if mirror and cloud_stamp is None:
        raise ValueError("mirror pages require the cloud publication time")
    if demo and (public or live or page != "all"):
        raise ValueError("demo is a standalone local page")
    if page not in {"all", "overview", "history", "subscriptions"}:
        raise ValueError(f"unknown dashboard page: {page}")
    hidden_names = _public_hidden_codex_names() if public else set()
    replacements = _ordered_replacements(_load_finance_config()) if public else []
    now = cloud_stamp or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    if demo:
        import quota_demo
        now = quota_demo.STAMP

    if page in {"all", "overview"}:
        visible_rows = _visible_quota_rows(rows)
        if public:
            visible_rows = [
                row for row in visible_rows
                if (row.get("name") or "").casefold() not in hidden_names
            ]
        visible_rows = _sort_rows(list(visible_rows))
        if public:
            visible_rows = [
                {
                    **r,
                    "name": _public_name(r["name"], replacements),
                    **({"note": _apply_replacements(r["note"], replacements)} if r.get("note") else {}),
                    **({"status": _apply_replacements(r["status"], replacements)} if r.get("status") else {}),
                }
                for r in visible_rows
            ]
        alerts = [] if demo else _alerts(visible_rows)
        alert_by_name = {a["name"]: a for a in alerts}
        cards = "".join(_card(r, alert_by_name.get(r["name"])) for r in visible_rows)
        banner = _alerts_html(alerts)
        summary_strip = _summary_strip_html(visible_rows, alerts)
        filter_bar = _overview_filter_bar(visible_rows, alerts)
        live_ui = """
<div style="margin:14px 0"><button id="rb" onclick="doRefresh()" style="background:linear-gradient(180deg,#2ea043 0%,#238636 100%);color:#fff;border:1px solid rgba(255,255,255,.15);border-radius:10px;padding:8px 18px;font-size:13.5px;font-weight:600;cursor:pointer;box-shadow:0 4px 12px rgba(35,134,54,.3)">🔄 立即刷新全部额度</button>
<span id="st" style="font-size:12.5px;color:#8b949e;margin-left:10px"></span></div>
<script>
async function doRefresh(){
  const st=document.getElementById('st');st.textContent=' 查询中（约1分钟，期间可切走）…';
  document.getElementById('rb').disabled=true;
  try{await fetch('/api/refresh');poll();}catch(e){st.textContent=' 仅本地服务模式可刷新';document.getElementById('rb').disabled=false;}
}
async function poll(){
  try{const r=await fetch('/api/state');const d=await r.json();
    if(d.updating){setTimeout(poll,2000);}else{location.reload();}
  }catch(e){setTimeout(poll,3000);}
}
</script>""" if live else ""
        overview = (
            f'{live_ui}{filter_bar}'
            f'<div class="grid account-grid">{cards}</div>'
        )

    if page == "overview":
        heading = title = "AI 额度监控"
        detail = "百分比表示已用额度"
        recent = _history_html(public, days=2, more_href="history.html", replacements=replacements)
        content = overview + _recent_block(recent) + _overview_footer(summary_strip, banner)
    elif page == "history":
        heading = "每日消耗"
        title = "每日消耗 · AI 额度监控"
        detail = "按主额度窗口计算"
        content = _history_html(public, days=30, controls=True, replacements=replacements)
    elif page == "subscriptions":
        heading = "订阅账单"
        title = "订阅账单 · AI 额度监控"
        detail = "固定月均与历史充值分开统计"
        content = _subs_html(public, replacements=replacements)
    else:
        if demo:
            history = _render_history(quota_demo.days(), False, 30, True)
            subs = _render_subscriptions(quota_demo.subscriptions(), False)
        else:
            history = _history_html(public, days=30, controls=True, replacements=replacements)
            subs = _subs_html(public, replacements=replacements)
        heading = title = "AI 额度监控" + (" · DEMO" if demo else "")
        detail = "离线" if demo else "百分比表示已用额度"
        overview += _overview_footer(summary_strip, banner)
        content = "".join(
            f'<section id="{key}" class="local-tab">{view or "暂无记录"}</section>'
            for key, view in (("overview", overview), ("history", history), ("subscriptions", subs))
        )
    html = _dashboard_page(page=page, now=now, title=title, heading=heading,
                           detail=detail, content=content or "暂无记录", demo=demo, public=public,
                           cloud=cloud_stamp is not None and not mirror,
                           mirror=mirror,
                           site_icons=bool(public and path and page != "all" and
                                           path.resolve().parent == Path(__file__).resolve().parent / "docs"))
    if path is not None:
        path.write_text(html, encoding="utf-8")
    return html


def render_public_site(rows: list[dict], index_path: Path, *, cloud_stamp: str | None = None,
                       mirror: bool = False) -> None:
    """生成脱敏三页。仅 ops 云端页面启用同源刷新接口，公开镜像不带刷新控件。"""
    _public_hidden_codex_names()
    cfg = _load_finance_config()
    finance_path = _resolve_finance_md(cfg)
    if finance_path is not None:
        # 已显式指定订阅笔记路径却读不到或解析为空时，中止发布，避免静默推送空白订阅页。
        if not finance_path.is_file():
            raise RuntimeError(
                f"财务订阅笔记不存在，已取消公开页发布：{finance_path.name}"
            )
        fin = _load_finance()
        if not (fin["subs"] or fin["ledger"] or fin["prepaid"]):
            raise RuntimeError(
                f"财务订阅笔记未解析到订阅或台账，已取消公开页发布：{finance_path.name}"
            )
    index_path.parent.mkdir(parents=True, exist_ok=True)
    pages = {
        "overview": index_path,
        "history": index_path.with_name("history.html"),
        "subscriptions": index_path.with_name("subscriptions.html"),
    }
    for page, path in pages.items():
        render_html(rows, path, public=True, page=page, cloud_stamp=cloud_stamp, mirror=mirror)


def render_public_mirror(rows: list[dict], index_path: Path, *, cloud_stamp: str) -> None:
    """公开镜像：同一批云端快照的脱敏三页，只能由云端发布时戳渲染。"""
    if cloud_stamp is None:
        raise ValueError("mirror pages require the cloud publication time")
    render_public_site(rows, index_path, cloud_stamp=cloud_stamp, mirror=True)


# ---------- 本地服务模式 ----------

_STATE: dict = {"rows": [], "updating": False, "last": None}
_STATE_LOCK = threading.Lock()


def _refresh_state(log: bool = True) -> None:
    try:
        try:
            rows = collect(cloud_host=cloud_client.configured_host())
        except sub2api_quota.ConfigError as exc:
            with _STATE_LOCK:
                if not _STATE["rows"]:
                    _STATE["rows"] = [{"name": "Sub2API", "status": str(exc)}]
                else:
                    _STATE["rows"] = [
                        {**row, "stale": True, "cache_fallback": True,
                         "note": "配置无效，保留上次快照"}
                        if row.get("status") == "ok" else row
                        for row in _STATE["rows"]
                    ]
            return
        except Exception as exc:  # noqa: BLE001
            with _STATE_LOCK:
                if not _STATE["rows"]:
                    _STATE["rows"] = [{"name": "监控服务", "status": f"刷新失败: {type(exc).__name__}"}]
                else:
                    _STATE["rows"] = [
                        {**row, "stale": True, "cache_fallback": True,
                         "note": "本次刷新失败，沿用上次快照"}
                        if row.get("status") == "ok" else row
                        for row in _STATE["rows"]
                    ]
            return
        if _unhealthy_rows(rows):
            rows, _ = _degrade_with_cache(rows)
        _save_last_good(rows)
        with _STATE_LOCK:
            _STATE["rows"] = rows
            _STATE["last"] = dt.datetime.now().isoformat(timespec="seconds")
        if log:
            append_log(rows)
        try:
            render_html(rows, Path(__file__).with_name("quota-dashboard.html"))
        except Exception:  # noqa: BLE001
            pass
    finally:
        with _STATE_LOCK:
            _STATE["updating"] = False


def serve(port: int = 8788) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def _send(self, body: str, ctype: str = "text/html; charset=utf-8", code: int = 200):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/refresh"):
                with _STATE_LOCK:
                    busy = _STATE["updating"]
                    if not busy:
                        _STATE["updating"] = True
                if not busy:
                    threading.Thread(target=_refresh_state, daemon=True).start()
                self._send(json.dumps({"ok": True, "busy": busy}), "application/json")
            elif self.path.startswith("/api/state"):
                with _STATE_LOCK:
                    self._send(json.dumps({"updating": _STATE["updating"], "last": _STATE["last"]}),
                               "application/json")
            else:
                with _STATE_LOCK:
                    rows = list(_STATE["rows"])
                if not rows:
                    self._send("<meta charset='utf-8'><body style='background:#0d1117;color:#e6edf3;font-family:sans-serif;padding:40px'>"
                               "首次查询进行中，约 1 分钟…<script>setTimeout(()=>location.reload(),5000)</script>")
                else:
                    self._send(render_html(rows, live=True))

        def log_message(self, *a):  # 静默
            pass

    with _STATE_LOCK:
        _STATE["updating"] = True
    threading.Thread(target=_refresh_state, kwargs={"log": True}, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    print(f"🤖 额度监控服务已启动：{url}（Ctrl+C 停止）")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def append_log(rows: list[dict], *, path: Path | None = None, timestamp: str | None = None) -> None:
    path = path or LOG_CSV
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "name", "status", "used_pct", "used_text", "reset", "fiveh_text",
                        "window_kind"])
        ts = timestamp or dt.datetime.now().isoformat(timespec="seconds")
        for r in rows:
            status = "stale" if r.get("stale") else r["status"]
            w.writerow([ts, r["name"], status, r.get("used_pct", ""),
                        r.get("used_text", ""), r.get("reset", ""), r.get("fiveh_text", ""),
                        r.get("window_kind", "week")])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", nargs="?", const="quota-demo.html", metavar="PATH",
                    help="生成离线合成数据演示（默认 quota-demo.html），不读取账号或账单")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--log", action="store_true", help="追加快照到 quota-log.csv")
    ap.add_argument("--html", action="store_true", help="生成 quota-dashboard.html 仪表盘")
    ap.add_argument("--retry-failures", type=int, default=0, help="异常来源的额外重试次数")
    ap.add_argument("--retry-delay", type=float, default=15, help="异常来源重试前等待秒数")
    ap.add_argument(
        "--max-unhealthy",
        type=int,
        default=-1,
        help="异常来源数超过此值且有来源无缓存时取消写入；负数表示不限制",
    )
    ap.add_argument("--serve", action="store_true", help="启动本地服务，网页上可直接刷新查询")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--public-html", type=str, default="", help="生成脱敏公开版页面到指定路径")
    args = ap.parse_args()
    if args.demo is not None:
        if args.serve or args.log or args.html or args.public_html or args.json:
            ap.error("--demo cannot be combined with collection/output options")
        import quota_demo
        rows = quota_demo.accounts()
        out = Path(args.demo)
        out.parent.mkdir(parents=True, exist_ok=True)
        render_html(rows, out, demo=True)
        print(f"demo: {out.resolve()}")
        return 0
    if args.serve:
        serve(args.port)
        return 0
    try:
        rows = collect(
            cloud_host=cloud_client.configured_host(),
            retry_attempts=max(0, args.retry_failures),
            retry_delay=max(0, args.retry_delay),
        )
    except sub2api_quota.ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    unhealthy = _unhealthy_rows(rows)
    if unhealthy:
        rows, missing = _degrade_with_cache(rows)
        if args.max_unhealthy >= 0 and len(unhealthy) > args.max_unhealthy and missing:
            print(f"额度采集重试后仍有 {len(missing)} 个来源无缓存可用，取消本次写入", file=sys.stderr)
            return 2
        if reused := len(unhealthy) - len(missing):
            print(f"{reused} 个来源本次刷新失败，沿用上次成功快照", file=sys.stderr)
    _save_last_good(rows)
    if args.log:
        append_log(rows)
    if args.html:
        out = Path(__file__).with_name("quota-dashboard.html")
        render_html(rows, out)
        print(f"dashboard: {out}")
    if args.public_html:
        p = Path(args.public_html)
        render_public_site(rows, p)
        print(f"public: {p}, {p.with_name('history.html')}, {p.with_name('subscriptions.html')}")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        print(render(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
