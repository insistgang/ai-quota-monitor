"""Deterministic, offline fixtures for all three parts of the dashboard."""
from __future__ import annotations

import datetime as dt

STAMP = "2026-12-27 18:30"


def accounts() -> list[dict]:
    """Return fictional examples covering both periods and all health states."""
    rows = [
        ("Codex · Demo A", 92, 64, "12-29 11:00"),
        ("Codex · Demo B", 27, 12, "01-02 09:00"),
        ("Kimi · Demo C", 56, 100, "2027-01-17 15:00"),
        ("Gemini · Demo D", 43, 36, "01-01 16:00"),
        ("MiniMax · Demo E", 14, 85, "12-31 10:00"),
    ]
    return [
        {"name": name, "status": "ok", "used_pct": used, "used_text": f"{used}%",
         "fiveh_pct": short, "fiveh_text": f"{short}%", "reset": reset,
         "fiveh_reset": "12-27 21:00", "note": "合成演示数据",
         "window_kind": "month" if name.startswith("Kimi") else "week"}
        for name, used, short, reset in rows
    ] + [{"name": "Gemini · Demo F", "status": "演示：来源暂不可用"}]


def days() -> list[tuple[str, list[dict]]]:
    """Include a gap, reset markers, and a partial day without reading the CSV."""
    latest = dt.date.fromisoformat(STAMP[:10])
    rows = accounts()[:-1]
    return [
        ((latest - dt.timedelta(days=offset)).isoformat(), [
            {"name": row["name"], "window_kind": row["window_kind"],
             "delta": (29 - offset) * (index + 3) % 17 + 1,
             "partial": offset in (29, 3),
             "reset": row["window_kind"] == "week" and (offset + index) % 7 == 4}
            for index, row in enumerate(rows) if index < 5 - (offset * 3 % 4)
        ]) for offset in range(30) if offset != 4
    ]


def subscriptions() -> dict:
    """Fictional monthly estimates and a separate posted ledger, in CNY."""
    return {
        "total_ai": "129 元/月", "total_all": "141 元/月",
        "subs": [
            {"name": "ChatGPT · 示例套餐", "cost": "80 元/月", "renewal": "每月 10 日"},
            {"name": "Kimi · 示例套餐", "cost": "49 元/月", "renewal": "每月 18 日"},
            {"name": "MiniMax · 示例账户", "cost": "按量计费", "renewal": "余额不足时手动充值"},
        ],
        "non_ai": ["示例云盘：12 元/月"],
        "ledger": [
            {"date": f"2026-{month:02d}-{day:02d}", "item": item, "amount": amount}
            for month, day, item, amount in [
                (9, 7, "示例充值", "100 元"), (9, 18, "示例订阅", "49 元"),
                (10, 7, "示例充值", "120 元"), (10, 20, "示例退款", "-20 元"),
                (11, 3, "示例充值", "60 元"), (11, 7, "示例订阅", "80 元"),
                (11, 20, "示例赠额", "0 元（获赠 10 元额度）"),
                (12, 10, "示例订阅", "80 元"), (12, 18, "示例订阅", "49 元"),
                (12, 20, "示例回款", "-19 元（回款冲抵）"),
            ]
        ],
    }
