import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import quota_report


CSV_HEADER = ["ts", "name", "status", "used_pct", "used_text", "reset", "fiveh_text"]


def setUpModule():
    global _public_filter_test_dir, _public_filter_patch
    _public_filter_test_dir = tempfile.TemporaryDirectory()
    config = Path(_public_filter_test_dir.name) / "public-hidden-accounts.json"
    config.write_text(json.dumps({"codex_emails": ["test@example.invalid"]}), encoding="utf-8")
    _public_filter_patch = mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config)
    _public_filter_patch.start()


def tearDownModule():
    _public_filter_patch.stop()
    _public_filter_test_dir.cleanup()


class AntigravityQuotaTests(unittest.TestCase):
    def test_claude_gpt_group_is_hidden_from_history(self):
        rows = [
            {"name": "Antigravity · Claude/GPT 组", "status": "ok", "used_pct": 6.0},
            {"name": "Antigravity · Gemini 组", "status": "ok", "used_pct": 68.0},
        ]

        names = [r["name"] for r in quota_report._visible_quota_rows(rows)]

        self.assertEqual(names, ["Antigravity · Gemini 组"])

    def test_claude_gpt_shared_pool_is_hidden_for_every_account(self):
        pool = quota_report.agy_quota.CLAUDE_LABEL
        gemini = quota_report.agy_quota.GEMINI_LABEL
        rows = [
            {"name": pool, "status": "ok", "used_pct": 100.0},
            {"name": f"{pool} · one@example.invalid", "status": "ok", "used_pct": 50.0},
            {"name": f"{gemini} · one@example.invalid", "status": "ok", "used_pct": 82.4},
            {"name": f"{gemini} · two@example.invalid", "status": "ok", "used_pct": 0.0},
        ]

        names = [r["name"] for r in quota_report._visible_quota_rows(rows)]

        self.assertEqual(names, [
            f"{gemini} · one@example.invalid",
            f"{gemini} · two@example.invalid",
        ])

    def test_missing_cli_window_is_not_advertised_as_unlimited(self):
        row = {"name": quota_report.agy_quota.GEMINI_LABEL, "status": "ok",
               "source": quota_report.agy_quota.SOURCE, "used_pct": 22, "used_text": "22%",
               "note": "5h 窗口暂无有效数据"}
        card = quota_report._card(row)
        self.assertIn("5h 窗口暂无有效数据", card)
        self.assertNotIn("无 5 小时短时窗口限制", card)

        row.update(used_pct=None, fiveh_pct=80, fiveh_text="80%", note="周窗口暂无有效数据")
        card = quota_report._card(row)
        self.assertIn("周窗口暂无有效数据", card)
        self.assertNotIn("不设额外周总额度上限", card)


class CollectionRetryTests(unittest.TestCase):
    def test_publish_health_gate_stops_before_writing_multiple_failures(self):
        rows = [
            {"name": "网络来源", "status": "查询失败"},
            {"name": "缓存来源", "status": "ok", "stale": True},
        ]
        argv = [
            "quota_report.py",
            "--log",
            "--html",
            "--public-html",
            "docs/index.html",
            "--max-unhealthy",
            "1",
        ]

        with (
            mock.patch.object(quota_report.sys, "argv", argv),
            mock.patch.object(quota_report, "collect", return_value=rows),
            mock.patch.object(quota_report, "append_log") as append_log,
            mock.patch.object(quota_report, "render_html") as render_html,
            mock.patch.object(quota_report, "render_public_site") as render_public_site,
        ):
            result = quota_report.main()

        self.assertEqual(result, 2)
        append_log.assert_not_called()
        render_html.assert_not_called()
        render_public_site.assert_not_called()


class DailyDeltaTests(unittest.TestCase):
    def _daily_rows(self, snapshots, day="2026-08-20"):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "quota-log.csv"
            with log_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_HEADER)
                writer.writerows(snapshots)
            with mock.patch.object(quota_report, "LOG_CSV", log_path):
                days = quota_report._daily_deltas()
        return next(rows for date, rows in days if date == day)

    def test_stale_and_failed_samples_do_not_change_daily_consumption(self):
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "MiniMax", "ok", "10", "10%", "08-25 00:00", ""],
            ["2026-08-20T10:31:00", "MiniMax", "ok", "15", "15%", "08-25 00:00", ""],
            ["2026-08-20T20:31:00", "MiniMax", "stale", "99", "99%", "08-25 00:00", ""],
            ["2026-08-20T21:31:00", "MiniMax", "error", "99", "99%", "08-25 00:00", ""],
        ])
        self.assertEqual(rows, [
            {"name": "MiniMax", "delta": 5.0, "reset": False, "partial": False},
        ])

    def test_window_kind_change_does_not_count_as_daily_consumption(self):
        # Kimi 从周窗改成月窗：两种口径不是同一条曲线，不能算出假消耗。
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "Kimi · 本人", "ok", "0", "0%", "08-23 01:18", "", "week"],
            ["2026-08-20T10:31:00", "Kimi · 本人", "ok", "0", "0%", "08-23 01:18", "", "week"],
            ["2026-08-20T11:31:00", "Kimi · 本人", "ok", "62", "62%", "2027-01-02 01:18", "", "month"],
            ["2026-08-20T20:31:00", "Kimi · 本人", "ok", "63", "63%", "2027-01-02 01:18", "", "month"],
        ])

        by_name = {row["name"]: row for row in rows}
        self.assertEqual(len(rows), 2)
        self.assertEqual(by_name["Kimi · 本人"]["delta"], 1.0)
        self.assertTrue(by_name["Kimi · 本人"]["partial"])

    def test_month_kind_series_uses_same_series_on_previous_day(self):
        # 只有月窗口径（非 week）的源跨天连续时，前一日末次快照要按同一 series 取；
        # 旧实现按显示名查，遇到前一日只有月窗行时会 KeyError，或误取同日残留的周窗曲线。
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "Kimi · 本人", "ok", "60", "60%", "2027-01-02 01:18", "", "week"],
            ["2026-08-19T23:40:00", "Kimi · 本人", "ok", "62", "62%", "2027-01-02 01:18", "", "month"],
            ["2026-08-20T23:30:00", "Kimi · 本人", "ok", "65", "65%", "2027-01-02 01:18", "", "month"],
        ])
        self.assertEqual(rows, [
            {"name": "Kimi · 本人", "delta": 3.0, "reset": False, "partial": False},
        ])

    def test_month_kind_series_only_snapshot_does_not_crash_history(self):
        rows = self._daily_rows([
            ["2026-08-19T23:30:00", "Kimi · 本人", "ok", "62", "62%", "2027-01-02 01:18", "", "month"],
            ["2026-08-20T23:30:00", "Kimi · 本人", "ok", "65", "65%", "2027-01-02 01:18", "", "month"],
        ])
        self.assertEqual(rows, [
            {"name": "Kimi · 本人", "delta": 3.0, "reset": False, "partial": False},
        ])

    def test_reset_day_counts_usage_before_and_after_windows_roll_over(self):
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "Codex · Win", "ok", "75", "75%", "08-20 13:38", ""],
            ["2026-08-20T09:31:00", "Codex · Win", "ok", "75", "75%", "08-20 13:38", ""],
            ["2026-08-20T13:31:00", "Codex · Win", "ok", "100", "100%", "08-20 13:38", ""],
            ["2026-08-20T14:31:00", "Codex · Win", "ok", "0", "0%", "08-27 13:51", ""],
            ["2026-08-20T20:31:00", "Codex · Win", "ok", "26", "26%", "08-27 13:51", ""],
        ])

        self.assertEqual(rows, [{
            "name": "Codex · Win",
            "delta": 51.0,
            "reset": True,
            "partial": False,
        }])

    def test_reset_day_counts_post_reset_usage_when_old_window_was_full(self):
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "Codex · Mac", "ok", "100", "100%", "08-20 11:36", ""],
            ["2026-08-20T11:31:00", "Codex · Mac", "ok", "100", "100%", "08-20 11:36", ""],
            ["2026-08-20T12:31:00", "Codex · Mac", "ok", "1", "1%", "08-27 12:22", ""],
            ["2026-08-20T20:31:00", "Codex · Mac", "ok", "7", "7%", "08-27 12:22", ""],
        ])

        self.assertEqual(rows[0]["delta"], 7.0)
        self.assertTrue(rows[0]["reset"])

    def test_same_window_source_jitter_is_not_treated_as_a_reset(self):
        rows = self._daily_rows([
            ["2026-08-20T13:31:00", "Codex · Mac", "ok", "100", "100%", "08-21 11:36", ""],
            ["2026-08-20T14:31:00", "Codex · Mac", "ok", "89", "89%", "08-21 11:36", ""],
            ["2026-08-20T15:31:00", "Codex · Mac", "ok", "100", "100%", "08-21 11:36", ""],
        ])

        self.assertEqual(rows[0]["delta"], 0.0)
        self.assertFalse(rows[0]["reset"])
        self.assertTrue(rows[0]["partial"])

    def test_missing_calendar_days_do_not_get_charged_to_the_next_recorded_day(self):
        rows = self._daily_rows([
            ["2026-08-17T23:31:00", "Kimi · 本人", "ok", "10", "10%", "08-23 01:18", ""],
            ["2026-08-20T09:31:00", "Kimi · 本人", "ok", "30", "30%", "08-23 01:18", ""],
            ["2026-08-20T20:31:00", "Kimi · 本人", "ok", "35", "35%", "08-23 01:18", ""],
        ])

        self.assertEqual(rows[0]["delta"], 5.0)
        self.assertTrue(rows[0]["partial"])

    def test_antigravity_shared_pool_starts_its_own_history(self):
        pool = quota_report.agy_quota.GEMINI_LABEL
        rows = self._daily_rows([
            ("2026-08-19T23:30:00", "Gemini 4 Hydrogen", "ok", 20, "20%", "08-23 10:00", ""),
            ("2026-08-20T09:30:00", pool, "ok", 70, "70%", "08-23 10:00", ""),
            ("2026-08-20T10:30:00", pool, "ok", 72, "72%", "08-23 10:00", ""),
        ])
        self.assertEqual(rows, [{"name": pool, "delta": 2.0, "reset": False, "partial": True}])

    def test_grok_sources_are_hidden_from_daily_history(self):
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "Grok · SuperGrok", "ok", "0", "0%", "08-31 00:00", ""],
            ["2026-08-20T20:31:00", "Grok · SuperGrok", "ok", "8", "8%", "08-31 00:00", ""],
            ["2026-08-19T23:31:00", "Codex · Mac", "ok", "4", "4%", "09-01 22:18", ""],
            ["2026-08-20T20:31:00", "Codex · Mac", "ok", "6", "6%", "09-01 22:18", ""],
        ])
        names = [row["name"] for row in rows]
        self.assertIn("Codex · Mac", names)
        self.assertTrue(all("grok" not in name.lower() for name in names))

    def test_doubao_is_hidden_from_history_without_changing_other_usage(self):
        rows = self._daily_rows([
            ["2026-08-19T23:31:00", "豆包 · 标准套餐", "ok", "10", "10%", "08-24 00:00", ""],
            ["2026-08-20T20:31:00", "豆包 · 标准套餐", "ok", "18", "18%", "08-24 00:00", ""],
            ["2026-08-19T23:31:00", "Codex · Mac", "ok", "4", "4%", "09-01 22:18", ""],
            ["2026-08-20T20:31:00", "Codex · Mac", "ok", "6", "6%", "09-01 22:18", ""],
        ])
        self.assertEqual(rows, [
            {"name": "Codex · Mac", "delta": 2.0, "reset": False, "partial": False},
        ])

    def test_history_html_shows_consumption_on_a_reset_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "quota-log.csv"
            with log_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_HEADER)
                writer.writerows([
                    ["2026-08-19T23:31:00", "Codex · Win", "ok", "75", "75%", "08-20 13:38", ""],
                    ["2026-08-20T13:31:00", "Codex · Win", "ok", "100", "100%", "08-20 13:38", ""],
                    ["2026-08-20T14:31:00", "Codex · Win", "ok", "0", "0%", "08-27 13:51", ""],
                    ["2026-08-20T20:31:00", "Codex · Win", "ok", "26", "26%", "08-27 13:51", ""],
                ])
            with mock.patch.object(quota_report, "LOG_CSV", log_path):
                html = quota_report._history_html(public=False)

        self.assertIn("+51%", html)
        self.assertIn("↺", html)


class AlertTests(unittest.TestCase):
    def test_kimi_alerts_on_five_hour_window_when_monthly_reset_is_far_away(self):
        # Kimi 没有周额度了，月额度离重置还早，短窗快刷新才是该提醒的事。
        now = dt.datetime.now()
        rows = [{
            "name": "Kimi · 本人（948/年）",
            "status": "ok",
            "window_kind": "month",
            "used_pct": 80.0,
            "reset": (now + dt.timedelta(days=20)).strftime("%Y-%m-%d %H:%M"),
            "fiveh_pct": 20.0,
            "fiveh_reset": (now + dt.timedelta(hours=1)).strftime("%m-%d %H:%M"),
        }]

        alerts = quota_report._alerts(rows)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "fiveh")

    def test_kimi_alerts_on_monthly_window_when_it_is_about_to_reset(self):
        now = dt.datetime.now()
        rows = [{
            "name": "Kimi · 本人（948/年）",
            "status": "ok",
            "window_kind": "month",
            "used_pct": 80.0,
            "reset": (now + dt.timedelta(days=2)).strftime("%Y-%m-%d %H:%M"),
            "fiveh_pct": 0.0,
            "fiveh_reset": (now + dt.timedelta(hours=1)).strftime("%m-%d %H:%M"),
        }]

        alerts = quota_report._alerts(rows)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "main")
        self.assertEqual(alerts[0]["window_label"], "月额度")

    def test_non_kimi_sources_keep_five_hour_alerts(self):
        now = dt.datetime.now()
        rows = [{
            "name": "Antigravity · Gemini 组",
            "status": "ok",
            "used_pct": 30.0,
            "reset": (now + dt.timedelta(days=4)).strftime("%m-%d %H:%M"),
            "fiveh_pct": 20.0,
            "fiveh_reset": (now + dt.timedelta(hours=1)).strftime("%m-%d %H:%M"),
        }]

        alerts = quota_report._alerts(rows)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "fiveh")


class HtmlEscapingTests(unittest.TestCase):
    def test_quota_card_escapes_all_dynamic_text(self):
        rendered = quota_report._card({
            "name": '<img src=x onerror="alert(1)">',
            "status": "ok",
            "used_pct": 10.0,
            "used_text": "<script>used</script>",
            "reset": "<b>tomorrow</b>",
            "fiveh_pct": 5.0,
            "fiveh_text": "<i>five</i>",
            "fiveh_reset": "<u>soon</u>",
            "note": "<svg onload=alert(1)>",
        })

        for raw_tag in ("<img", "<script>", "<b>", "<i>", "<u>", "<svg"):
            self.assertNotIn(raw_tag, rendered)
        self.assertIn("重置 &lt;b&gt;tomorrow&lt;/b&gt;", rendered)

    def test_card_escapes_used_text_when_weekly_value_is_missing(self):
        rendered = quota_report._card({
            "name": "X",
            "status": "ok",
            "used_pct": None,
            "used_text": "<script>used</script>",
            "reset": "?",
        })

        self.assertIn("本周已用 &lt;script&gt;used&lt;/script&gt;", rendered)
        self.assertNotIn("<script>", rendered)

    def test_weekly_card_does_not_repeat_used_percentage(self):
        card = quota_report._card({
            "name": quota_report.agy_quota.GEMINI_LABEL,
            "status": "ok",
            "used_pct": 82.4,
            "used_text": "82.4%",
            "reset": "12-03 15:11",
            "fiveh_pct": 0.0,
            "fiveh_text": "0%",
            "fiveh_reset": "11-30 03:30",
        })

        self.assertNotIn("本周已用 82.4%", card)
        self.assertIn("重置 12-03 15:11", card)
        self.assertNotIn("已用 0% · 重置 11-30 03:30", card)
        self.assertIn("重置 11-30 03:30", card)

    def test_pro_weekly_only_card_and_terminal_state_no_fiveh_limit(self):
        row = {
            "name": "Codex · pro@example.invalid",
            "status": "ok",
            "source": "sub2api",
            "used_pct": 62.0,
            "used_text": "62%",
            "reset": "12-10 15:44",
            "fiveh_exempt": True,
            "note": "Sub2API · Pro · 数据 12-06 23:16",
        }
        card = quota_report._card(row)
        self.assertIn("Pro 套餐 · 独立周配额池", card)
        self.assertIn("无 5h 限制", card)
        self.assertIn("只受 7 天周额度约束", card)
        self.assertNotIn("5h 限流窗</span>", card)
        self.assertIn("Pro 套餐无 5h 限流窗", quota_report.render([row]))

    def test_card_with_only_short_window_promotes_to_main_display(self):
        rendered = quota_report._card({
            "name": "MiniMax",
            "status": "ok",
            "used_pct": None,
            "used_text": "未提供",
            "reset": "?",
            "fiveh_pct": 16.0,
            "fiveh_text": "16%",
            "fiveh_reset": "10-27 00:00",
            "fiveh_label": "5h 窗",
            "note": "Sub2API · 数据 10-26 20:09 · 无周额度",
        })
        self.assertNotIn("本周已用 未提供", rendered)
        self.assertNotIn(">—<", rendered)
        self.assertIn(">16%</div>", rendered)
        self.assertIn("剩 84%", rendered)
        self.assertIn("5h 窗周期配额", rendered)
        self.assertIn("重置 10-27 00:00", rendered)
        self.assertNotIn("5h 窗已用 16%", rendered)

    def test_error_card_escapes_name_and_status(self):
        rendered = quota_report._card({
            "name": "<em>source</em>",
            "status": "<script>failed</script>",
        })

        self.assertNotIn("<em>", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;failed&lt;/script&gt;", rendered)

    def test_alert_banner_escapes_dynamic_text(self):
        rendered = quota_report._alerts_html([{
            "name": "<img src=x>",
            "kind": "week",
            "until": "<b>soon</b>",
            "remain": 20.0,
        }])

        self.assertNotIn("<img", rendered)
        self.assertNotIn("<b>soon</b>", rendered)
        self.assertIn("&lt;b&gt;soon&lt;/b&gt;", rendered)

    def test_finance_sections_escape_dynamic_text_but_remain_public(self):
        finance = {
            "subs": [{"name": "<img src=x>", "cost": "<b>99 元</b>", "renewal": "<i>长期</i>"}],
            "ledger": [{"date": "<u>today</u>", "item": "<script>item</script>", "amount": "<b>1 元</b>"}],
            "non_ai": ["<svg onload=alert(1)>"],
            "total_ai": "<strong>99 元/月</strong>",
            "total_all": "<strong>100 元/月</strong>",
        }

        with mock.patch.object(quota_report, "_load_finance", return_value=finance):
            rendered = quota_report._subs_html(public=True)

        for raw_tag in ("<img", "<script>", "<svg", "<strong>", "<u>", "<i>"):
            self.assertNotIn(raw_tag, rendered)
        self.assertIn("&lt;script&gt;item&lt;/script&gt;", rendered)
        self.assertIn("消费台账", rendered)

    def test_history_escapes_source_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "quota-log.csv"
            with log_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_HEADER)
                writer.writerows([
                    ["2026-08<x>09:31:00", "<img src=x>", "ok", "10", "10%", "08-23 01:18", ""],
                    ["2026-08<x>20:31:00", "<img src=x>", "ok", "20", "20%", "08-23 01:18", ""],
                ])
            with mock.patch.object(quota_report, "LOG_CSV", log_path):
                rendered = quota_report._history_html(public=False)

        self.assertNotIn("<img", rendered)
        self.assertNotIn("<x>", rendered)
        self.assertIn("&lt;img src=x&gt;", rendered)
        self.assertIn("08&lt;x&gt;", rendered)


class PrepaidSubscriptionTests(unittest.TestCase):
    FINANCE_TEXT = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| ChatGPT ×2 | 土区订阅 | 150 元/月 | 月付 | 每月 2 日、每月 22 日 | 本人确认 |

## ChatGPT 预存余额与扣费计划（私密）
| 账号 | 记录日期 | 预存余额 | 每次扣费 | 可覆盖的扣费日 | 下次需补款的扣费日 |
|------|----------|----------|----------|----------------|--------------------|
| 私密共享账号 | 2026-07-15 | 800 TRY | 400 TRY | 2026-08-02、2026-09-02 | 2026-10-02 |
| 私密本人账号 | 2026-07-15 | 1,200 TRY | 400 TRY | 2026-07-22、2026-08-22、2026-09-22 | 2026-10-22 |

## 二、历史充值与一次性消费
| 日期 | 项目 | 金额 | 备注 |
|------|------|------|------|
| 2026-02-02 | Kimi Agent | 948 元 | 年费 |
"""

    def test_private_prepaid_table_does_not_become_public_subscriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(self.FINANCE_TEXT, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                finance = quota_report._load_finance()

        self.assertEqual(len(finance["subs"]), 1)
        self.assertEqual(len(finance["ledger"]), 1)
        self.assertEqual(len(finance["prepaid"]), 2)
        self.assertEqual(finance["prepaid"][0]["balance"], "800 TRY")
        self.assertEqual(finance["prepaid"][1]["next_topup"], "2026-10-22")

    def test_balances_and_plans_are_visible_only_on_local_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(self.FINANCE_TEXT, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report, "LOG_CSV", Path(tmp) / "missing.csv"):
                private_details = ("私密共享账号", "私密本人账号", "800 TRY",
                                   "1,200 TRY", "2026-10-02", "2026-10-22")
                for live in (False, True):
                    local = quota_report.render_html([], live=live)
                    for value in private_details:
                        self.assertIn(value, local)
                    self.assertIn("2026-07-22、2026-08-22、2026-09-22", local)
                    self.assertIn("截至 2026-07-15", local)
                for page in ("all", "overview", "history", "subscriptions"):
                    public = quota_report.render_html([], public=True, page=page)
                    for value in private_details:
                        self.assertNotIn(value, public)

    def test_private_prepaid_details_are_escaped_and_emails_are_masked(self):
        text = self.FINANCE_TEXT.replace("私密本人账号", "<img src=x> owner@example.com")
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                local = quota_report._subs_html(public=False)

        self.assertNotIn("<img", local)
        self.assertNotIn("owner@example.com", local)
        self.assertIn("&lt;img src=x&gt; o***@example.com", local)

    def test_public_prepaid_records_use_only_explicit_public_labels(self):
        text = self.FINANCE_TEXT.replace(
            "| 下次需补款的扣费日 |\n", "| 下次需补款的扣费日 | 公开展示名 |\n",
        ).replace(
            "| 2026-10-02 |\n", "| 2026-10-02 | ChatGPT · 共享账号 |\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report, "LOG_CSV", Path(tmp) / "missing.csv"):
                for page in ("all", "subscriptions"):
                    public = quota_report.render_html([], public=True, page=page)
                    self.assertIn("ChatGPT · 共享账号", public)
                    self.assertIn("800 TRY", public)
                    self.assertIn("2026-10-02", public)
                    self.assertNotIn("私密共享账号", public)
                    self.assertNotIn("私密本人账号", public)
                    self.assertNotIn("1,200 TRY", public)
                    self.assertNotIn("2026-10-22", public)
                local = quota_report._subs_html(public=False)
                self.assertIn("私密共享账号", local)
                self.assertIn("私密本人账号", local)

    def test_public_prepaid_label_is_escaped_and_email_is_masked(self):
        text = self.FINANCE_TEXT.replace(
            "| 下次需补款的扣费日 |\n", "| 下次需补款的扣费日 | 公开展示名 |\n",
        ).replace(
            "| 2026-10-02 |\n", "| 2026-10-02 | <img src=x> public@example.com |\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                public = quota_report._subs_html(public=True)

        self.assertNotIn("<img", public)
        self.assertNotIn("public@example.com", public)
        self.assertNotIn("私密共享账号", public)
        self.assertIn("&lt;img src=x&gt; p***@example.com", public)

    def test_escaped_pipe_in_private_account_cannot_enable_public_display(self):
        text = self.FINANCE_TEXT.replace("私密共享账号", r"私密账号 A \| B")
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                finance = quota_report._load_finance()
                public = quota_report._subs_html(public=True)

        self.assertEqual(finance["prepaid"][0]["name"], "私密账号 A | B")
        self.assertNotIn("800 TRY", public)
        self.assertNotIn("2026-10-02", public)

    def test_extra_cell_without_public_header_cannot_authorize_public_display(self):
        text = self.FINANCE_TEXT.replace(
            "| 2026-10-02 |\n", "| 2026-10-02 | 未授权额外内容 |\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                public = quota_report._subs_html(public=True)

        self.assertNotIn("800 TRY", public)
        self.assertNotIn("未授权额外内容", public)

    def test_private_finance_config_resolves_path_and_masks_public_replacements(self):
        text = (
            self.FINANCE_TEXT
            + "| 2026-11-04 | 好友甲（昵称甲）GPT 合拼分摊 | -240 元 |\n"
            + "| 2026-11-05 | Google Pro | 80 元 |\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            finance_path = root / "finance.md"
            finance_path.write_text(text, encoding="utf-8")
            cfg_path = root / "finance.json"
            cfg_path.write_text(json.dumps({
                "version": 1,
                "finance_md": str(finance_path),
                "public_replacements": {
                    "好友甲": "匿名甲",
                    "好友甲（昵称甲）": "朋友 ",
                },
            }), encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", None), \
                 mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", cfg_path), \
                 mock.patch.dict(quota_report.os.environ, {"QUOTA_FINANCE_MD": ""}):
                public = quota_report._subs_html(public=True)
                local = quota_report._subs_html(public=False)

        self.assertIn("朋友 GPT 合拼分摊", public)
        self.assertNotIn("好友甲", public)
        self.assertNotIn("昵称甲", public)
        self.assertNotIn("匿名甲", public)
        self.assertIn("♊ Google Pro", public)
        self.assertIn("好友甲（昵称甲）GPT 合拼分摊", local)

    def test_env_finance_md_overrides_config_path_while_keeping_public_replacements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_md = root / "env.md"
            cfg_md = root / "cfg.md"
            env_md.write_text(
                self.FINANCE_TEXT + "| 2026-11-04 | 好友甲充值 | 50 元 |\n",
                encoding="utf-8",
            )
            cfg_md.write_text(self.FINANCE_TEXT, encoding="utf-8")
            cfg_path = root / "finance.json"
            cfg_path.write_text(json.dumps({
                "version": 1,
                "finance_md": str(cfg_md),
                "public_replacements": {"好友甲": "朋友"},
            }), encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", None), \
                 mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", cfg_path), \
                 mock.patch.dict(quota_report.os.environ, {"QUOTA_FINANCE_MD": str(env_md)}):
                public = quota_report._subs_html(public=True)

        self.assertIn("朋友充值", public)
        self.assertNotIn("好友甲", public)

    def test_malformed_finance_config_blocks_public_site_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hidden_cfg = root / "public-hidden-accounts.json"
            hidden_cfg.write_text(json.dumps({"codex_emails": ["a@example.com"]}), encoding="utf-8")
            bad_fin_cfg = root / "finance.json"
            bad_fin_cfg.write_text("{invalid-json", encoding="utf-8")
            with mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", hidden_cfg), \
                 mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", bad_fin_cfg):
                with self.assertRaisesRegex(RuntimeError, "财务私有配置"):
                    quota_report.render_public_site([], root / "index.html")
            self.assertFalse((root / "index.html").exists())
            self.assertFalse((root / "subscriptions.html").exists())

    def test_missing_finance_config_and_env_returns_empty_finance(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = Path(tmp) / "missing-finance.json"
            with mock.patch.object(quota_report, "FINANCE_MD", None), \
                 mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", missing_cfg), \
                 mock.patch.dict(quota_report.os.environ, {"QUOTA_FINANCE_MD": ""}):
                fin = quota_report._load_finance()
                html = quota_report._subs_html(public=True)
        self.assertEqual(fin, {"subs": [], "prepaid": [], "ledger": [], "non_ai": [], "total_ai": "", "total_all": ""})
        self.assertEqual(html, "")

    def test_split_cost_headline_and_sub_card_formatting(self):
        self.assertEqual(
            quota_report._split_cost_headline("100 美元/月（实扣人民币 667 元）"),
            ("100 美元/月", "实扣人民币 667 元"),
        )
        self.assertEqual(
            quota_report._split_cost_headline("朋友 付费，不计入本人支出"),
            ("朋友 付费", "不计入本人支出"),
        )
        self.assertEqual(
            quota_report._split_cost_headline("490 元/年"),
            ("490 元/年", ""),
        )
        self.assertEqual(quota_report._sub_provider_meta("DeepSeek API")[0], "deepseek")
        self.assertEqual(quota_report._sub_provider_meta("智谱 ChatGLM")[0], "zhipu")

    def test_subs_html_renders_kpi_countdowns_reversed_ledger_and_nonai_cards(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| ChatGPT Pro | 100 刀 | 100 美元/月（实扣 667 元） | 月付 | 2026-10-27 续订，下次扣费 2026-11-27 | 确认 |
| 朋友 Kimi | 个人 | 朋友 付费，不计入本人支出 | 年付 | 每月 17 日；2027-08-17 到期 | 确认 |
| 智谱 ChatGLM | Coding | 0 元 | 年付 | 2027-05-25 到期 | 确认 |

## 二、历史充值与一次性消费
| 日期 | 项目 | 金额 | 备注 |
|------|------|------|------|
| 2026-02-02 | Kimi Agent | 948 元 | 年费 |
| 2026-11-04 | GPT 分摊结清 | -240.00 元（回款冲抵） | 冲抵 |
| 2026-11-07 | DeepSeek API 获赠算力额度 | 0 元（获赠 1,100 元额度） | 赠额 |

## 四、月度支出估算
- AI 固定订阅合计（本人实付）：约 270 元/月
- 非 AI 固定订阅：
  - iCloud：21 元/月（252 元/年）
  - 百度网盘：会员 2026-10-25 到期。决定不续，Codex 改走本地
  - 视频会员：0 元——手机卡会员活动，白嫖一年
- 固定订阅总额约 **310 元/月**
"""

        class _FixedDate(quota_report.dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 14)

        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report.dt, "date", _FixedDate):
                html = quota_report._subs_html(public=True)

        self.assertIn('class="summary-strip subs-kpi"', html)
        self.assertIn("270 元/月", html)
        self.assertIn("310 元/月", html)
        self.assertIn("最近：ChatGPT Pro（剩 13 天）", html)
        self.assertIn('class="scard sub-card urgent" data-provider="codex"', html)
        self.assertIn("📅 下次扣费 2026-11-27", html)
        self.assertIn('class="scost-main compact free">朋友 付费</div>', html)
        self.assertIn('class="scost-note">不计入本人支出</div>', html)
        self.assertIn('class="scost-main free">0 元</div>', html)
        self.assertLess(html.index("2026-11-04"), html.index("2026-02-02"))
        self.assertIn("<thead><tr><th>日期</th><th>项目</th><th class=\"amt\">金额</th></tr></thead>", html)
        self.assertIn("<td class='amt credit'>-240.00 元（回款冲抵）</td>", html)
        self.assertIn("<td class='amt credit'>0 元（获赠 1,100 元额度）</td>", html)
        self.assertIn("<td class='litem'>⚡ GPT 分摊结清</td>", html)
        self.assertIn("💾 百度网盘", html)
        self.assertIn("<span class='cd neutral'>已停续</span>", html)
        self.assertIn("<span class='cd green'>0 元</span>", html)

    def test_expired_subscription_is_counted_in_kpi_warning(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| 旧订阅 | 月付 | 30 元/月 | 月付 | 2026-11-10 到期 | 确认 |
"""

        class _FixedDate(quota_report.dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 14)

        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report.dt, "date", _FixedDate):
                html = quota_report._subs_html(public=True)

        self.assertIn('<span class="kpi-val">1</span><span class="kpi-sub">最近：旧订阅（已到期）</span>', html)

    def test_reserve_prepaid_pool_and_nonrenewing_sub_render_without_urgent_alarm(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| Google Pro | 土区 | 80 元 | 月付 | 2026-12-05 到期（不续费） | 确认 |

## ChatGPT 预存余额与扣费计划（私密）
| 账号 | 记录日期 | 预存余额 | 每次扣费 | 可覆盖的扣费日 | 下次需补款的扣费日 | 公开展示名 |
|------|----------|----------|----------|----------------|--------------------|------------|
| Apple · 测试账号 | 2026-11-14 | 3,130.07 TRY | — | 原用于 Google Pro，余款留作备用 | 停续留存 | Apple 土区 · 余额池 |
"""

        class _FixedDate(quota_report.dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 14)

        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report.dt, "date", _FixedDate):
                html = quota_report._subs_html(public=True)

        self.assertIn('<span class="kpi-val">0</span><span class="kpi-sub">未来 30 天无临近到期</span>', html)
        self.assertIn('class="scard sub-card" data-provider="gemini"', html)
        self.assertIn("剩 21 天·不续", html)
        self.assertIn("2026-12-05 到期（不续）", html)
        self.assertIn('class="scard prepaid-card" data-provider="apple"', html)
        self.assertIn("余额 3,130.07 TRY", html)
        self.assertIn("<span class='cd neutral'>停续留存</span>", html)
        self.assertIn("暂不自动扣费", html)


class EmailPrivacyTests(unittest.TestCase):
    def test_static_live_and_public_pages_mask_cards_notes_errors_and_alerts(self):
        rows = [
            {"name": "Codex · first@163.com", "status": "ok", "used_pct": 16,
             "used_text": "16%", "reset": "10-10 11:30",
             "note": "当前活跃：owner+tag@example.com"},
            {"name": "Codex · second@hotmail.com",
             "status": "登录失败：second@hotmail.com"},
        ]
        alerts = [{"name": "Codex · first@163.com", "kind": "week",
                   "until": "1 小时后", "remain": 84}]
        with mock.patch.object(quota_report, "_alerts", return_value=alerts):
            for options in ({}, {"live": True}, {"public": True}):
                with self.subTest(options=options):
                    page = quota_report.render_html(rows, page="overview", **options)
                    for email in ("first@163.com", "owner+tag@example.com",
                                  "second@hotmail.com"):
                        self.assertNotIn(email, page)
                    for masked in ("f***@163.com", "o***@example.com", "s***@hotmail.com"):
                        self.assertIn(masked, page)
        self.assertEqual(rows[0]["name"], "Codex · first@163.com")
        self.assertEqual(rows[0]["note"], "当前活跃：owner+tag@example.com")

    def test_history_masks_labels_attributes_and_filter_options(self):
        history = [("2026-10-04", [
            {"name": "Codex · first@163.com", "delta": 5, "reset": False, "partial": False},
            {"name": "Codex · second@hotmail.com", "delta": 0, "reset": True, "partial": False},
        ])]
        with mock.patch.object(quota_report, "_daily_deltas", return_value=history):
            for public in (False, True):
                with self.subTest(public=public):
                    page = quota_report._history_html(public=public, controls=True)
                    for raw, masked in (("first@163.com", "f***@163.com"),
                                        ("second@hotmail.com", "s***@hotmail.com")):
                        self.assertNotIn(raw, page)
                        self.assertIn(f'data-source="Codex · {masked}"', page)
                        self.assertIn(f'<option value="Codex · {masked}">', page)

    def test_subscription_pages_mask_emails_before_html_escaping(self):
        finance = {
            "subs": [{"name": "Codex · first@163.com", "cost": "99 元/月",
                      "renewal": "<b>o@x.co</b>"}],
            "ledger": [{"date": "2026-10-04", "item": "充值 first@163.com", "amount": "10 元"}],
            "non_ai": ["会员 second@hotmail.com"], "total_ai": "", "total_all": "",
        }
        with mock.patch.object(quota_report, "_load_finance", return_value=finance):
            for public in (False, True):
                with self.subTest(public=public):
                    page = quota_report.render_html([], public=public, page="subscriptions")
                    for email in ("first@163.com", "o@x.co", "second@hotmail.com"):
                        self.assertNotIn(email, page)
                    self.assertIn("&lt;b&gt;o***@x.co&lt;/b&gt;", page)


class PageSplitTests(unittest.TestCase):
    def test_public_site_refuses_missing_or_invalid_account_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "public-hidden-accounts.json"
            for content in (None, "{not-json}",
                            json.dumps({"codex_emails": ["not-an-email"]}),
                            json.dumps({"codex_emails": ["valid@example.com", 123]})):
                if content is not None:
                    config.write_text(content, encoding="utf-8")
                with mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config):
                    with self.assertRaisesRegex(RuntimeError, "公开过滤配置"):
                        quota_report.render_public_site([], root / "index.html")
                self.assertFalse((root / "index.html").exists())

    def test_public_render_refuses_missing_account_filter_even_without_output_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "missing.json"
            rows = [{"name": "Codex · 1private@qq.com", "status": "ok",
                     "used_pct": 10, "used_text": "10%", "reset": "?"}]
            with mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config):
                with self.assertRaisesRegex(RuntimeError, "公开过滤配置"):
                    quota_report.render_html(rows, public=True, page="overview")

    def test_public_site_aborts_when_configured_finance_md_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hidden_cfg = root / "public-hidden-accounts.json"
            hidden_cfg.write_text(json.dumps({"codex_emails": ["a@example.com"]}), encoding="utf-8")
            missing_md = root / "missing-finance.md"
            fin_cfg = root / "finance.json"
            fin_cfg.write_text(json.dumps({"version": 1, "finance_md": str(missing_md)}), encoding="utf-8")
            with (mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", hidden_cfg),
                  mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", fin_cfg),
                  mock.patch.object(quota_report, "FINANCE_MD", None),
                  mock.patch.dict(quota_report.os.environ, {"QUOTA_FINANCE_MD": ""})):
                with self.assertRaisesRegex(RuntimeError, "财务订阅笔记不存在"):
                    quota_report.render_public_site([], root / "index.html")
            self.assertFalse((root / "index.html").exists())
            self.assertFalse((root / "history.html").exists())
            self.assertFalse((root / "subscriptions.html").exists())

    def test_public_site_aborts_when_finance_md_yields_no_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hidden_cfg = root / "public-hidden-accounts.json"
            hidden_cfg.write_text(json.dumps({"codex_emails": ["a@example.com"]}), encoding="utf-8")
            md = root / "finance.md"
            md.write_text("# 空模板\n\n没有订阅章节\n", encoding="utf-8")
            fin_cfg = root / "finance.json"
            fin_cfg.write_text(json.dumps({"version": 1, "finance_md": str(md)}), encoding="utf-8")
            with (mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", hidden_cfg),
                  mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", fin_cfg),
                  mock.patch.object(quota_report, "FINANCE_MD", None),
                  mock.patch.dict(quota_report.os.environ, {"QUOTA_FINANCE_MD": ""})):
                with self.assertRaisesRegex(RuntimeError, "未解析到订阅或台账"):
                    quota_report.render_public_site([], root / "index.html")
            self.assertFalse((root / "index.html").exists())
            self.assertFalse((root / "subscriptions.html").exists())

    def test_public_site_splits_overview_history_and_subscriptions(self):
        snapshots = []
        for day, start, end in (
            ("2026-08-18", 10, 15),
            ("2026-08-19", 15, 22),
            ("2026-08-20", 22, 31),
        ):
            snapshots.extend([
                [f"{day}T09:31:00", "Kimi · 本人", "ok", str(start), f"{start}%", "08-24 01:18", ""],
                [f"{day}T20:31:00", "Kimi · 本人", "ok", str(end), f"{end}%", "08-24 01:18", ""],
            ])

        finance = {
            "subs": [{"name": "Kimi", "cost": "99 元/月", "renewal": "每月 2 日"}],
            "ledger": [{"date": "2026-08-01", "item": "测试充值", "amount": "10 元"}],
            "non_ai": ["iCloud：6 元/月"],
            "total_ai": "99 元/月",
            "total_all": "105 元/月",
        }
        quota_rows = [{
            "name": "Kimi · 本人（948/年）",
            "status": "ok",
            "used_pct": 31.0,
            "used_text": "31/100",
            "reset": "08-24 01:18",
        }]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "public-hidden-accounts.json"
            config.write_text(json.dumps({"codex_emails": ["test@example.invalid"]}), encoding="utf-8")
            log_path = root / "quota-log.csv"
            with log_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_HEADER)
                writer.writerows(snapshots)
            with (
                mock.patch.object(quota_report, "LOG_CSV", log_path),
                mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config),
                mock.patch.object(quota_report, "_load_finance", return_value=finance),
            ):
                quota_report.render_public_site(quota_rows, root / "index.html")

            overview = (root / "index.html").read_text(encoding="utf-8")
            history = (root / "history.html").read_text(encoding="utf-8")
            subscriptions = (root / "subscriptions.html").read_text(encoding="utf-8")

        for page in (overview, history, subscriptions):
            self.assertIn('href="index.html"', page)
            self.assertIn('href="history.html"', page)
            self.assertIn('href="subscriptions.html"', page)
            self.assertIn("有新数据", page)

        self.assertIn("08-20", overview)
        self.assertIn("08-19", overview)
        self.assertNotIn("08-18", overview)
        self.assertNotIn("消费台账", overview)

        self.assertIn("08-18", history)
        self.assertIn('data-days="7"', history)
        self.assertIn('data-days="30"', history)
        self.assertIn('id="sourceFilter"', history)

        self.assertIn("消费台账", subscriptions)
        self.assertIn("iCloud：6 元/月", subscriptions)
        self.assertNotIn("每日消耗（周计数口径）", subscriptions)


class SnapshotFreshnessTests(unittest.TestCase):
    def test_stale_row_is_counted_as_unhealthy(self):
        row = {"name": "MiniMax", "status": "ok", "stale": True}
        self.assertEqual(quota_report._unhealthy_rows([row]), [row])

    def test_cached_snapshot_is_not_logged_as_a_new_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "quota.csv"
            with mock.patch.object(quota_report, "LOG_CSV", log):
                quota_report.append_log([{
                    "name": "MiniMax", "status": "ok", "stale": True,
                    "used_pct": 66, "used_text": "66%",
                }])
            with log.open() as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["status"], "stale")

    def test_cache_fallback_is_flagged_on_the_card(self):
        row = {"name": "MiniMax", "status": "ok", "used_pct": 66,
               "used_text": "66%", "reset": "?", "cache_fallback": True}
        self.assertIn("使用缓存", quota_report._card(row))


class PublicOverviewEmailTests(unittest.TestCase):
    def test_public_page_masks_account_emails(self):
        rows = [{
            "name": "Codex · first@163.com",
            "status": "ok",
            "used_pct": 16.0,
            "used_text": "16%",
            "reset": "10-10 11:30",
        }]

        page = quota_report.render_html(rows, public=True, page="overview")

        self.assertNotIn("first@163.com", page)
        self.assertIn("f***@163.com", page)


class QuotaVisibilityTests(unittest.TestCase):
    def test_only_exact_configured_codex_account_is_hidden_publicly(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "public-hidden-accounts.json"
            config.write_text(json.dumps({"codex_emails": ["1first@qq.com"]}), encoding="utf-8")
            rows = [
                {"name": name, "status": "ok", "used_pct": 10,
                 "used_text": "10%", "reset": "?"}
                for name in ("Codex · 1first@qq.com", "Codex · 1second@qq.com",
                             "MiniMax")
            ]
            with mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config), \
                 mock.patch.object(quota_report, "_daily_deltas", return_value=[]), \
                 mock.patch.object(quota_report, "_load_finance", return_value={
                     "subs": [], "ledger": [], "non_ai": [], "total_ai": "", "total_all": ""}):
                public = quota_report.render_html(rows, public=True, page="overview")
                local = quota_report.render_html(rows, public=False, page="overview")

        self.assertEqual(public.count('class="card"'), 2)
        self.assertEqual(public.count("Codex · 1***@qq.com"), 1)
        self.assertIn("MiniMax", public)
        self.assertEqual(local.count('class="card"'), 3)

    def test_public_history_hides_only_configured_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "public-hidden-accounts.json"
            config.write_text(json.dumps({"codex_emails": ["1first@qq.com"]}), encoding="utf-8")
            log_path = root / "quota-log.csv"
            with log_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_HEADER)
                for name in ("Codex · 1first@qq.com", "Codex · 1second@qq.com",
                             "MiniMax"):
                    writer.writerow(["2026-08-19T23:31:00", name, "ok", "10", "10%", "08-24 00:00", ""])
                    writer.writerow(["2026-08-20T20:31:00", name, "ok", "18", "18%", "08-24 00:00", ""])
            with mock.patch.object(quota_report, "PUBLIC_HIDDEN_ACCOUNTS_PATH", config), \
                 mock.patch.object(quota_report, "LOG_CSV", log_path):
                public_rows = quota_report._daily_deltas(public=True)
                local_rows = quota_report._daily_deltas()

        self.assertEqual(
            {row["name"] for _date, rows in public_rows for row in rows},
            {"Codex · 1second@qq.com", "MiniMax"},
        )
        self.assertEqual(
            {row["name"] for _date, rows in local_rows for row in rows},
            {"Codex · 1first@qq.com", "Codex · 1second@qq.com", "MiniMax"},
        )

    def test_doubao_is_hidden_from_quota_cards_but_kept_in_subscriptions(self):
        names = ["豆包 · 体验套餐", "Kimi", "Codex · doubao@example.com",
                 "MiniMax", "Antigravity · Gemini 组"]
        rows = [{"name": name, "status": "ok", "used_pct": 10,
                 "used_text": "10%", "reset": "?"} for name in names]
        finance = {
            "subs": [{"name": "豆包会员", "cost": "费用待核对", "renewal": "2026-12-15 到期（不续）"},
                     {"name": "MiniMax", "cost": "490 元/年", "renewal": "2027-03-22 到期"}],
            "ledger": [], "non_ai": [], "total_ai": "", "total_all": "",
        }
        with mock.patch.object(quota_report, "_load_finance", return_value=finance), \
             mock.patch.object(quota_report, "_daily_deltas", return_value=[]):
            for public in (False, True):
                page = quota_report.render_html(rows, public=public)
                self.assertNotIn("豆包 · 体验套餐", page)
                for name in ("Kimi", "MiniMax", "Antigravity · Gemini 组"):
                    self.assertIn(name, page)
                self.assertIn("Codex · d***@example.com", page)
                self.assertIn("490 元/年", page)
                # 仍在有效期内的订阅要出现在订阅页，并标明不续费
                self.assertIn("豆包会员", page)
                self.assertIn("2026-12-15 到期（不续）", page)
        self.assertFalse(quota_report._quota_hidden("Codex · doubao@example.com"))
        self.assertTrue(quota_report._quota_hidden("豆包 · 体验套餐"))
        self.assertFalse(quota_report._subscription_hidden("豆包会员"))
        self.assertTrue(quota_report._subscription_hidden("Grok · 体验套餐"))

    def test_subscription_page_still_hides_retired_sources(self):
        finance = {
            "subs": [{"name": "Grok · 体验套餐", "cost": "0 元", "renewal": "2026-01-01 到期"}],
            "ledger": [], "non_ai": [], "total_ai": "", "total_all": "",
        }
        with mock.patch.object(quota_report, "_load_finance", return_value=finance), \
             mock.patch.object(quota_report, "_daily_deltas", return_value=[]):
            page = quota_report.render_html([], public=False, page="subscriptions")
        self.assertNotIn("Grok · 体验套餐", page)


class CollectSourceTests(unittest.TestCase):
    def test_collect_requires_sub2api_config(self):
        with mock.patch.object(quota_report.sub2api_quota, "load_config", return_value=None):
            with self.assertRaises(quota_report.sub2api_quota.ConfigError):
                quota_report.collect()

    def test_collect_hides_retired_rows_without_cli(self):
        cfg = {"accounts": [{"id": 5, "platform": "minimax", "collector": "minimax", "name": "MiniMax"}]}
        rows = [
            {"name": "MiniMax", "status": "ok"},
            {"name": "豆包 · 个人会员", "status": "ok"},
        ]
        with mock.patch.object(quota_report.sub2api_quota, "load_config", return_value=cfg), \
             mock.patch.object(quota_report.sub2api_quota, "collect", return_value=rows), \
             mock.patch.object(quota_report.kimi_quota, "collect", return_value=[]), \
             mock.patch.object(quota_report.agy_quota, "collect_manager", return_value=[]), \
             mock.patch.object(quota_report.agy_quota, "collect", return_value=[]):
            names = [r["name"] for r in quota_report.collect()]

        self.assertEqual(names, ["MiniMax"])


class AuditBugFixTests(unittest.TestCase):
    def test_fiveh_only_source_is_not_treated_as_weekly_quota_or_weekly_exhausted(self):
        now = dt.datetime.now()
        rows = [
            {
                "name": "Codex · test@example.com",
                "status": "ok",
                "used_pct": 20.0,
                "used_text": "20%",
                "reset": (now + dt.timedelta(days=5)).strftime("%m-%d %H:%M"),
            },
            {
                "name": "MiniMax",
                "status": "ok",
                "used_pct": None,
                "used_text": "未提供",
                "reset": "?",
                "fiveh_pct": 85.0,
                "fiveh_text": "85%",
                "fiveh_reset": (now + dt.timedelta(hours=1)).strftime("%m-%d %H:%M"),
            },
            {
                "name": "MiniMax Full",
                "status": "ok",
                "used_pct": None,
                "used_text": "未提供",
                "reset": "?",
                "fiveh_pct": 100.0,
                "fiveh_text": "100%",
                "fiveh_reset": (now + dt.timedelta(hours=2)).strftime("%m-%d %H:%M"),
            },
        ]
        alerts = quota_report._alerts(rows)
        self.assertEqual([a["name"] for a in alerts], ["MiniMax"])
        full_card = quota_report._card(rows[2])
        self.assertIn("5h 已满", full_card)
        self.assertNotIn("已用完", full_card)
        near_full_card = quota_report._card({**rows[1], "fiveh_pct": 98.0, "fiveh_text": "98%"})
        self.assertNotIn("已用完", near_full_card)
        strip = quota_report._summary_strip_html(rows, alerts)
        # 平均剩余仅统计真实有主额度的账号（Codex 剩 80%），不被 MiniMax 5h 剩余稀释
        self.assertIn('<span class="kpi-label">平均剩余</span><span class="kpi-val">80%</span>', strip)

    def test_last_good_cache_uses_0600_and_preserves_a_failed_cli_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            last_path = Path(tmp) / "last-good.json"
            pool = {"name": quota_report.agy_quota.GEMINI_LABEL, "source": quota_report.agy_quota.SOURCE,
                    "status": "ok", "captured_at": 1800000000, "used_pct": 22}
            fresh = {"name": "MiniMax", "status": "ok", "fiveh_pct": 12}
            failure = {"name": pool["name"], "source": pool["source"], "status": "no quota"}
            with mock.patch.object(quota_report, "LAST_GOOD_JSON", last_path), \
                 mock.patch.object(quota_report.sys, "argv", ["quota_report.py", "--log", "--max-unhealthy", "1"]), \
                 mock.patch.object(quota_report, "collect", return_value=[fresh, failure]), \
                 mock.patch.object(quota_report, "append_log") as append, \
                 mock.patch.object(quota_report, "render", return_value=""):
                quota_report._save_last_good([pool])
                self.assertEqual(quota_report.main(), 0)
                self.assertEqual(quota_report._load_last_good(), {fresh["name"]: fresh, pool["name"]: pool})
                self.assertTrue(append.call_args.args[0][1]["cache_fallback"])
                self.assertTrue(append.call_args.args[0][1]["stale"])
            self.assertEqual(last_path.stat().st_mode & 0o777, 0o600)

    def test_refresh_state_always_clears_updating_flag_on_unexpected_exception(self):
        state = {"rows": [{"name": "MiniMax", "status": "ok"}], "updating": True, "last": "2026-11-14T12:00:00"}
        with mock.patch.object(quota_report, "_STATE", state), \
             mock.patch.object(quota_report, "collect", side_effect=RuntimeError("boom")):
            quota_report._refresh_state(log=False)
        self.assertFalse(state["updating"])
        self.assertTrue(state["rows"][0]["stale"])
        self.assertTrue(state["rows"][0]["cache_fallback"])

    def test_history_and_subscriptions_pages_skip_unused_overview_card_rendering(self):
        rows = [{"name": "MiniMax", "status": "ok", "used_pct": 10.0, "used_text": "10%", "reset": "?"}]
        with mock.patch.object(quota_report, "_card", side_effect=AssertionError("should skip cards")), \
             mock.patch.object(quota_report, "_alerts", side_effect=AssertionError("should skip alerts")), \
             mock.patch.object(quota_report, "_daily_deltas", return_value=[]):
            html_h = quota_report.render_html(rows, public=True, page="history")
            html_s = quota_report.render_html(rows, public=True, page="subscriptions")
        self.assertIn("每日消耗", html_h)
        self.assertIn("订阅账单", html_s)

    def test_history_controls_include_empty_state_placeholder(self):
        history = [("2026-11-14", [{"name": "MiniMax", "delta": 5.0, "reset": False, "partial": False}])]
        with mock.patch.object(quota_report, "_daily_deltas", return_value=history):
            page = quota_report.render_html([], public=False, page="history")
        self.assertIn('id="historyEmpty"', page)
        self.assertIn("emptyBox.hidden=visibleDays>0", page)

    def test_non_ai_includes_ikuuu_with_urgent_expiry_and_kpi_warning(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| ChatGPT | 月付 | 150 元/月 | 月付 | 每月 2 日 | 确认 |

## 四、月度支出估算
- **AI 固定订阅合计（本人实付）：约 150 元/月**
  - 内部明细：不该进入非 AI
- **非 AI 固定订阅**：
  - iCloud：21 元/月
  - ikuuu（科学上网）双账号：**QQ 邮箱账号 2026-11-21 到期**；**网易邮箱账号 2027-06-27 到期**（8/24 好友甲疑似充了三个月）
- **合并口径**：当前已知固定订阅总额约 **171 元/月**
"""

        class _FixedDate(quota_report.dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 14)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            finance_path = root / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            cfg_path = root / "finance.json"
            cfg_path.write_text(json.dumps({
                "version": 1,
                "finance_md": str(finance_path),
                "public_replacements": {"好友甲": "亲友"},
            }), encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path), \
                 mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", cfg_path), \
                 mock.patch.object(quota_report.dt, "date", _FixedDate):
                html = quota_report._subs_html(public=True)

        self.assertIn("🌐 ikuuu（科学上网）双账号", html)
        self.assertIn('class="scard nonai-card urgent"', html)
        self.assertIn("<span class='cd red'>剩 7 天</span>", html)
        self.assertIn("最近：ikuuu（剩 7 天）", html)
        self.assertIn("亲友疑似充了三个月", html)
        self.assertNotIn("好友甲", html)
        self.assertNotIn("内部明细", html)

    def test_public_replacements_mask_overview_and_history_labels(self):
        rows = [{
            "name": "Kimi · 私密代号（199/月）",
            "status": "ok",
            "used_pct": 25.0,
            "used_text": "25%",
            "reset": "11-16 15:17",
        }]
        history = [("2026-11-14", [{"name": "Kimi · 私密代号", "delta": 10.0, "reset": False, "partial": False}])]
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "finance.json"
            cfg_path.write_text(json.dumps({
                "version": 1,
                "public_replacements": {
                    "Kimi · 私密代号（199/月）": "Kimi · 副账号",
                    "Kimi · 私密代号": "Kimi · 副账号",
                },
            }), encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_CONFIG_PATH", cfg_path), \
                 mock.patch.object(quota_report, "_daily_deltas", return_value=history):
                overview = quota_report.render_html(rows, public=True, page="overview")
                hist_page = quota_report.render_html([], public=True, page="history")
        for page in (overview, hist_page):
            self.assertIn("Kimi · 副账号", page)
            self.assertNotIn("私密代号", page)

    def test_daily_deltas_merges_legacy_flash_name_into_gemini_4_hydrogen(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "quota-log.csv"
            csv_path.write_text(
                "ts,name,status,used_pct,used_text,reset,fiveh_text\n"
                "2026-11-13T23:30:00,Gemini · 3.8 Flash,ok,10,10%,11-21 09:50,\n"
                "2026-11-14T14:30:00,Gemini 4 Hydrogen,ok,22,22%,11-21 09:50,\n",
                encoding="utf-8",
            )
            with mock.patch.object(quota_report, "LOG_CSV", csv_path), \
                 mock.patch.object(quota_report, "_quota_hidden", return_value=False):
                deltas = dict(quota_report._daily_deltas(days=7, public=False))
        self.assertEqual(deltas["2026-11-14"], [
            {"name": "Gemini 4 Hydrogen", "delta": 12.0, "reset": False, "partial": False}
        ])

    def test_overview_frontend_filter_bar_and_clean_fiveh_label(self):
        rows = [
            {
                "name": "Gemini 4 Hydrogen",
                "status": "ok",
                "used_pct": 16.0,
                "used_text": "16%",
                "reset": "11-21 09:50",
                "fiveh_pct": 47.0,
                "fiveh_text": "47%",
                "fiveh_reset": "11-14 14:51",
                "fiveh_label": "5h 窗",
            },
            {"name": "Codex · a@example.com", "status": "ok", "used_pct": 5.0, "used_text": "5%", "reset": "11-20 10:00"},
            {"name": "Kimi · 主账号", "status": "ok", "used_pct": 25.0, "used_text": "25%", "reset": "11-18 10:00"},
            {"name": "MiniMax", "status": "ok", "used_pct": None, "fiveh_pct": 10.0, "fiveh_text": "10%", "fiveh_reset": "11-14 15:00"},
        ]
        with mock.patch.object(quota_report, "_daily_deltas", return_value=[]):
            html = quota_report.render_html(rows, public=False, page="overview")
        self.assertIn('class="filter-bar"', html)
        self.assertIn('data-filter="gemini"', html)
        self.assertIn("⚡ 5h 限流窗", html)
        self.assertNotIn("5h 窗（5h 限流窗）", html)
        self.assertIn("window.__applyOverviewFilter?.()", html)

    def test_subscriptions_ledger_collapses_after_eight_entries(self):
        ledger = [{"date": f"2026-10-{i:02d}", "item": f"条目 {i}", "amount": "10 元"} for i in range(1, 11)]
        fin = {
            "subs": [{"name": "MiniMax", "cost": "490 元/年", "renewal": "2027-03-22 到期"}],
            "prepaid": [],
            "ledger": ledger,
            "non_ai": ["ikuuu：2026-11-21 到期"],
            "total_ai": "100 元/月",
            "total_all": "120 元/月",
        }
        with mock.patch.object(quota_report, "_load_finance", return_value=fin), \
             mock.patch.object(quota_report, "_quota_hidden", return_value=False):
            html = quota_report.render_html([], public=False, page="subscriptions")
        self.assertIn('id="ledgerToggle"', html)
        self.assertIn("展开全部 10 笔明细 ↓", html)
        self.assertEqual(html.count('class="ledger-extra" hidden'), 2)
        self.assertLess(html.index("🧾 非 AI 固定订阅"), html.index("📒 消费台账（历史充值）"))


class CodeBuddySubscriptionTests(unittest.TestCase):
    def test_annual_subscription_and_payment_are_parsed_and_rendered(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| CodeBuddy（WorkBuddy 接入） | 年费会员 | **672 元/年** | 年付 | **2027-11-17 到期**（按年付推算，自动续费未确认） | 2026-11-17 日记确认 |

## 二、历史充值与一次性消费
| 日期 | 项目 | 金额 | 备注 |
|------|------|------|------|
| 2026-11-17 | CodeBuddy 年费会员（WorkBuddy Key） | **672.00 元** | 年付，自动续费未确认 |

## 四、月度支出估算
- AI 固定订阅合计（本人实付）：约 996 元/月
- 固定订阅总额约 **1036 元/月**
"""
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                finance = quota_report._load_finance()
                html = quota_report._subs_html(public=True)

        self.assertEqual(finance["subs"][0]["cost"], "672 元/年")
        self.assertIn("2027-11-17 到期", finance["subs"][0]["renewal"])
        self.assertIn("自动续费未确认", finance["subs"][0]["renewal"])
        self.assertEqual(finance["ledger"][0]["amount"], "672.00 元")
        self.assertEqual(finance["total_ai"], "996 元/月")
        self.assertEqual(finance["total_all"], "1036 元/月")
        self.assertIn("CodeBuddy（WorkBuddy 接入）", html)
        self.assertIn("CodeBuddy 年费会员（WorkBuddy Key）", html)
        self.assertIn("672.00 元", html)
        self.assertIn("996 元/月", html)
        self.assertIn("1036 元/月", html)


class GoogleAnnualSubscriptionTests(unittest.TestCase):
    """Google 年付是一次付清的额度覆盖，必须解析出到期日且不重复计费。"""

    def test_annual_plan_expiry_is_parsed_and_rendered(self):
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| **Google 年付（姐夫账号）· Antigravity / Gemini 额度** | **Google 年付订阅** | **610.00 元**（本人开通并支付） | **年付，一次付清** | **2027-11-26 到期**（一次付清，期间不再扣费） | 本人确认未来一年额度够用 |

## 二、历史充值与一次性消费
| 日期 | 项目 | 金额 | 备注 |
|------|------|------|------|
| 2026-11-26 | **Google 年付订阅（姐夫账号）· Antigravity 额度** | **610.00 元** | 一次付清，未来一年不再付费 |

## 四、月度支出估算
- AI 固定订阅合计（本人实付）：约 1047 元/月
- 固定订阅总额约 **1097 元/月**
"""
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                finance = quota_report._load_finance()
                html = quota_report._subs_html(public=True)

        google = next(s for s in finance["subs"] if "Google 年付" in s["name"])
        self.assertIn("610.00 元", google["cost"])
        self.assertIn("2027-11-26 到期", google["renewal"])
        self.assertIn("一次付清", google["renewal"])
        self.assertEqual(finance["ledger"][0]["amount"], "610.00 元")
        self.assertEqual(finance["total_ai"], "1047 元/月")
        self.assertIn("2027-11-26 到期", html)
        self.assertIn("610.00 元", html)

    def test_annual_plan_is_not_counted_as_a_monthly_recurring_charge(self):
        """年付只登记一笔实付，订阅页不得把它展开成月度扣费。"""
        finance_text = """## 一、当前在用订阅
| 产品 | 档位/形式 | 费用 | 计费周期 | 刷新/到期时间 | 状态与证据 |
|------|----------|------|----------|--------------|-----------|
| **Google 年付（姐夫账号）· Antigravity / Gemini 额度** | **Google 年付订阅** | **610.00 元** | **年付，一次付清** | **2027-11-26 到期**（一次付清，期间不再扣费） | 本人确认 |

## 二、历史充值与一次性消费
| 日期 | 项目 | 金额 | 备注 |
|------|------|------|------|
| 2026-11-26 | Google 年付订阅 | **610.00 元** | 一次付清 |

## 四、月度支出估算
- AI 固定订阅合计（本人实付）：约 1047 元/月
"""
        with tempfile.TemporaryDirectory() as tmp:
            finance_path = Path(tmp) / "finance.md"
            finance_path.write_text(finance_text, encoding="utf-8")
            with mock.patch.object(quota_report, "FINANCE_MD", finance_path):
                finance = quota_report._load_finance()
                html = quota_report._subs_html(public=True)

        self.assertEqual(1, len(finance["subs"]))
        self.assertEqual(1, len(finance["ledger"]))
        self.assertNotIn("每月", finance["subs"][0]["renewal"])
        self.assertNotIn("下次扣费", html)


class MonthlyWindowTests(unittest.TestCase):
    """Kimi 改成月额度后的展示与合并口径。"""

    def month_row(self, **overrides):
        row = {
            "name": "Kimi · 本人（948/年）",
            "status": "ok",
            "source": "kimi_bar",
            "platform": "kimi",
            "user_id": "cnk6v7ucp7f6hkudhhb0",
            "window_kind": "month",
            "used_pct": 62.6,
            "used_text": "62.6%",
            "reset": "2027-01-02 01:18",
            "fiveh_pct": 13.7,
            "fiveh_text": "13.7%",
            "fiveh_reset": "12-25 02:18",
            "note": "Kimi 官方 API · 本机 Kimi Code Bar 凭据 · 数据 12-24 22:04",
        }
        row.update(overrides)
        return row

    def test_terminal_shows_monthly_wording(self):
        text = quota_report.render([self.month_row()])
        self.assertIn("本月已用 62.6%", text)
        self.assertIn("月重置 2027-01-02 01:18", text)
        self.assertNotIn("本周已用", text)

    def test_card_shows_monthly_window(self):
        card = quota_report._card(self.month_row())
        self.assertIn("本月额度（月窗口）", card)
        self.assertNotIn("本周额度（周窗口）", card)
        self.assertIn("重置 2027-01-02 01:18", card)

    def test_reset_with_year_is_parsed(self):
        parsed = quota_report._parse_reset("2027-01-02 01:18")
        self.assertEqual((parsed.year, parsed.month, parsed.day, parsed.hour), (2027, 1, 2, 1))

    def test_monthly_reset_marker_is_recognized(self):
        previous = ("2026-12-24T22:00:00", 90.0, "2026-12-27 01:18")
        current = ("2027-01-02T01:20:00", 3.0, "2027-01-02 01:18")
        self.assertTrue(quota_report._is_window_reset(previous, current))

    def test_local_row_wins_for_the_same_account(self):
        remote = {"name": "Kimi · 本人（948/年）", "status": "ok", "source": "sub2api",
                  "platform": "kimi", "user_id": "cnk6v7ucp7f6hkudhhb0",
                  "used_pct": 60.0, "used_text": "60%", "reset": "2027-01-02 01:18",
                  "fiveh_pct": 10.0, "fiveh_text": "10%", "fiveh_reset": "12-25 02:18",
                  "window_kind": "month"}
        merged = quota_report._merge_kimi_local([remote], [self.month_row()])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["used_pct"], 62.6)
        self.assertEqual(merged[0]["source"], "kimi_bar")

    def test_local_only_account_becomes_its_own_row(self):
        remote = {"name": "Kimi · Andy（199/月）", "status": "ok", "source": "sub2api",
                  "platform": "kimi", "used_pct": 15.7, "used_text": "15.7%",
                  "reset": "2027-01-17 15:17", "window_kind": "month"}
        merged = quota_report._merge_kimi_local([remote], [self.month_row()])
        self.assertEqual([row["name"] for row in merged],
                         ["Kimi · Andy（199/月）", "Kimi · 本人（948/年）"])


if __name__ == "__main__":
    unittest.main()
