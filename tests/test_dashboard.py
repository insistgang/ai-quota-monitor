"""Behavior of the presentation layer, with synthetic inputs only."""
import base64
import csv
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import quota_report as report


class DashboardTests(unittest.TestCase):
    def test_unreadable_is_not_exhausted_and_stale_is_not_averaged(self):
        rows = [
            {"name": "A", "status": "unavailable"},
            {"name": "B", "status": "ok", "used_pct": 100, "stale": True},
            {"name": "C", "status": "ok", "used_pct": 20, "fiveh_pct": 86},
            {"name": "D", "status": "ok", "used_pct": 100},
            {"name": "E", "status": "ok", "used_pct": 10},
            {"name": "F", "status": "ok"},
        ]
        self.assertEqual([report._quota_level(row) for row in rows],
                         ["unknown", "unknown", "low", "limited", "ok", "unknown"])
        strip = report._summary_strip_html(rows, [])
        for label, value in [("正常可用", 1), ("快刷新 / 关注", 4),
                             ("限流 / 已耗尽", 1), ("平均剩余", "57%")]:
            self.assertIn(f'>{label}</span><span class="kpi-val">{value}</span>', strip)
        self.assertIn("数据待核实 3", strip)

    def test_attention_count_agrees_with_cards(self):
        rows = [
            {"name": "Codex", "status": "ok", "used_pct": 98},
            {"name": "Kimi", "status": "ok", "used_pct": 30, "fiveh_pct": 80},
            {"name": "MiniMax", "status": "ok", "fiveh_pct": 100, "fiveh_text": "100%"},
            {"name": "Gemini", "status": "ok", "used_pct": 15},
        ]
        self.assertIn("全部提醒 (3)", report._overview_filter_bar(rows, []))
        self.assertNotIn("已用完", report._card(rows[0]))
        for row, level in zip(rows, ("low", "low", "limited", "ok")):
            self.assertIn(f'data-health="{level}"', report._card(row))

    def test_unreported_limits_are_not_inferred(self):
        base = {"name": "Test", "status": "ok"}
        main = report._card({**base, "used_pct": 12})
        self.assertIn("5h 窗口未提供", main)
        self.assertNotIn("无 5h 限制", main)
        short = report._card({**base, "fiveh_pct": 84})
        self.assertIn("84%", short)
        self.assertIn("未提供主窗口数据", short)
        self.assertNotIn("不设额外", short)
        self.assertIn("5h 限流窗", report._card({**base, "fiveh_pct": 25, "used_pct": 55}))

    def test_demo_exercises_all_three_sections_without_a_real_account(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "demo.html"
            with mock.patch.object(report.sys, "argv", ["quota_report.py", "--demo", str(path)]), \
                 mock.patch.object(report, "_daily_deltas", side_effect=AssertionError("CSV")), \
                 mock.patch.object(report, "_load_finance", side_effect=AssertionError("finance")), \
                 mock.patch.object(report, "_load_last_good", side_effect=AssertionError("cache")), \
                 mock.patch.object(report, "_public_hidden_codex_names", side_effect=AssertionError("private")):
                self.assertEqual(report.main(), 0)
            html = path.read_text(encoding="utf-8")
            for expected in ('id="sourceFilter"', 'data-days="30"', 'class="ledger"',
                             'data-health="unknown"', 'data-health="limited"', 'data-health="ok"',
                             'data-kind="month"', 'data-kind="week"', 'id="accountStatus"'):
                self.assertIn(expected, html)
            self.assertNotIn("accountQuery", html)
            self.assertNotIn('type="search"', html)
            self.assertNotIn("fetch(", html)
            self.assertNotIn("quota-log.csv", html)

    def test_overview_summary_and_reset_windows_follow_all_cards_and_daily_data(self):
        row = {"name": "Codex", "status": "ok", "used_pct": 25, "reset": "?"}
        alert = {"name": "Codex", "remain": 75, "until": "1 小时后", "window_label": "周额度"}
        with mock.patch.object(report, "_alerts", return_value=[alert]), \
             mock.patch.object(report, "_history_html", return_value="<p>recent-days</p>"):
            page = report.render_html([row], page="overview")
        blocks = ['class="filter-bar"', 'class="grid account-grid"', 'recent-days',
                  'class="summary-strip"', 'class="alertband"']
        self.assertEqual([page.count(block) for block in blocks], [1] * len(blocks))
        positions = [page.index(block) for block in blocks]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("还剩 75%", page)
        self.assertNotIn("accountQuery", page)
        self.assertNotIn('type="search"', page)

    def test_site_and_portable_icons_use_the_same_assets(self):
        assets = Path(report.__file__).parent / "docs"
        for page in ("overview", "history", "subscriptions"):
            site = report._dashboard_page(
                page=page, now="2026-12-27 12:00", title="Test", heading="Example",
                detail="Sample", content="", demo=False, public=True, site_icons=True)
            self.assertIn('class="brand" href="index.html"', site)
            self.assertIn('data-theme="dark"', site)
            self.assertNotIn('体验示例', site)
            self.assertNotIn('href="demo.html"', site)
            self.assertIn('class="theme-button"', site)
            self.assertIn('href="favicon-32.png"', site)
            self.assertIn('rel="apple-touch-icon" sizes="180x180" href="apple-touch-icon.png"', site)
            self.assertIn('src="apple-touch-icon.png"', site)
        demo = report.render_html([], demo=True)
        for name in ("apple-touch-icon.png", "favicon-32.png"):
            icon = base64.b64encode((assets / name).read_bytes()).decode("ascii")
            self.assertIn("data:image/png;base64," + icon, demo)
        self.assertIn('class="brand" href="#overview"', demo)

    def test_calendar_gaps_and_window_kinds(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                for day, kind in [(1,"week"), (30,"week"), (30,"month")]:
                    for hour, pct in [(9,2), (12,5)]:
                        writer.writerow([f"2026-11-{day:02d}T{hour:02d}:00", "Kimi", "ok",
                                         pct, "", "", "", kind])
            with mock.patch.object(report, "LOG_CSV", path):
                html = report._history_html(False, days=7, controls=True)
            self.assertNotIn("2026-11-01", html)
            self.assertIn('data-kind="week"', html)
            self.assertIn('data-kind="month"', html)
            self.assertIn('data-date="2026-11-30"', html)
