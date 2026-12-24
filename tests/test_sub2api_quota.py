import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sub2api_quota as quota
import quota_report


NOW = 1800000000


def account(platform="openai", account_id=6):
    return {"id": account_id, "platform": platform, "name": "Codex · test@example.invalid",
            "collector": "codex_auth"}


def snapshot(data, platform="openai", account_id=6):
    return {"id": account_id, "platform": platform, "http_status": 200, "data": data}


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()


def openai_data():
    return {"fetched_at": NOW, "plan_type": "plus", "rate_limit": {
        "primary_window": {"used_percent": 31, "limit_window_seconds": 604800, "reset_at": NOW + 86400},
        "secondary_window": {"used_percent": 9, "limit_window_seconds": 18000, "reset_at": NOW + 3600},
    }}


class NormalizationTests(unittest.TestCase):
    def test_openai_uses_explicit_window_duration_not_position(self):
        row = quota.normalize_account(account(), snapshot(openai_data()), now=NOW)
        self.assertEqual(row["used_pct"], 31)
        self.assertEqual(row["fiveh_pct"], 9)
        self.assertEqual(row["source"], "sub2api")
        self.assertEqual(row["captured_at"], NOW)
        self.assertFalse(row["stale"])

    def test_pro_weekly_only_window_is_explicitly_fiveh_exempt(self):
        data = openai_data()
        data["plan_type"] = "prolite"
        del data["rate_limit"]["secondary_window"]
        row = quota.normalize_account(account(), snapshot(data), now=NOW)
        self.assertTrue(row["fiveh_exempt"])
        self.assertIsNone(row.get("fiveh_pct"))
        self.assertIn("Sub2API · Pro ·", row["note"])
        self.assertNotIn("prolite", row["note"])

    def test_fiveh_exemption_requires_pro_plan_and_no_short_window(self):
        plus_data = openai_data()
        del plus_data["rate_limit"]["secondary_window"]
        plus_row = quota.normalize_account(account(), snapshot(plus_data), now=NOW)
        self.assertNotIn("fiveh_exempt", plus_row)

        pro_data = openai_data()
        pro_data["plan_type"] = "pro"
        pro_row = quota.normalize_account(account(), snapshot(pro_data), now=NOW)
        self.assertNotIn("fiveh_exempt", pro_row)
        self.assertEqual(pro_row["fiveh_pct"], 9)

    def test_unknown_window_is_not_mislabeled_weekly(self):
        data = openai_data()
        data["rate_limit"]["primary_window"]["limit_window_seconds"] = 3600
        row = quota.normalize_account(account(), snapshot(data), now=NOW)
        self.assertIsNone(row["used_pct"])
        self.assertEqual(row["fiveh_pct"], 9)

    def test_minimax_short_window_does_not_invent_weekly_quota(self):
        data = {"success": True, "credential_valid": True, "fetched_at": NOW,
                "tiers": [{"window": "5h", "used_percent": 39, "reset_at": iso(NOW + 3600)}]}
        row = quota.normalize_account(account("minimax", 5), snapshot(data, "minimax", 5), now=NOW)
        self.assertEqual(row["status"], "ok")
        self.assertIsNone(row["used_pct"])
        self.assertEqual(row["fiveh_pct"], 39)
        self.assertIn("总额度", row["note"])

    def test_kimi_uses_monthly_window_and_keeps_fiveh_zero(self):
        data = {"success": True, "credential_valid": True, "fetched_at": NOW, "tiers": [
            {"window": "5h", "used_percent": 0, "reset_at": iso(NOW + 3600)},
            {"window": "monthly", "used_percent": 63, "reset_at": iso(NOW + 30 * 86400)},
        ]}
        row = quota.normalize_account(account("kimi", 3), snapshot(data, "kimi", 3), now=NOW)
        self.assertEqual(row["fiveh_pct"], 0)
        self.assertEqual(row["used_pct"], 63)
        self.assertEqual(row["window_kind"], "month")
        # 月额度跨年时重置时间带年份，避免与本年混淆。
        self.assertRegex(row["reset"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_kimi_weekly_window_is_not_reported_anymore(self):
        data = {"success": True, "credential_valid": True, "fetched_at": NOW, "tiers": [
            {"window": "5h", "used_percent": 4, "reset_at": iso(NOW + 3600)},
            {"window": "weekly", "used_percent": 100, "reset_at": iso(NOW + 86400)},
        ]}
        row = quota.normalize_account(account("kimi", 3), snapshot(data, "kimi", 3), now=NOW)
        self.assertIsNone(row["used_pct"])
        self.assertEqual(row["window_kind"], "week")

    def test_cn_overage_is_preserved_while_progress_bars_are_bounded(self):
        data = {"success": True, "credential_valid": True, "fetched_at": NOW, "tiers": [
            {"window": "5h", "used_percent": 120, "reset_at": iso(NOW + 3600)},
            {"window": "monthly", "used_percent": 105, "reset_at": iso(NOW + 30 * 86400)},
        ]}
        row = quota.normalize_account(account("kimi", 3), snapshot(data, "kimi", 3), now=NOW)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["used_pct"], 105)
        self.assertEqual(quota_report._remain_pct(row), 0)
        page = quota_report._card(row)
        self.assertIn("105%", page)
        self.assertNotIn("width:105", page)
        self.assertNotIn("width:120", page)

    def test_gateway_wallet_is_not_subscription_quota(self):
        row = quota.normalize_account(account(), snapshot({"remaining": 500, "usage": {"today": {"cost": 3}}}), now=NOW)
        self.assertNotEqual(row["status"], "ok")
        self.assertNotIn("used_pct", row)

    def test_invalid_percentages_are_not_reported_as_healthy(self):
        for invalid in (None, True, -1, 101, float("nan"), float("inf"), "not-a-number"):
            data = openai_data()
            data["rate_limit"]["primary_window"]["used_percent"] = invalid
            with self.subTest(value=invalid):
                row = quota.normalize_account(account(), snapshot(data), now=NOW)
                self.assertNotEqual(row["status"], "ok")

    def test_stale_missing_future_and_expired_windows_are_visible(self):
        for stamp in (None, NOW - 301, NOW + 61):
            data = openai_data(); data["fetched_at"] = stamp
            row = quota.normalize_account(account(), snapshot(data), now=NOW)
            self.assertTrue(row["stale"])
        data = openai_data(); data["rate_limit"]["primary_window"]["reset_at"] = NOW - 1
        self.assertTrue(quota.normalize_account(account(), snapshot(data), now=NOW)["stale"])

    def test_expired_short_window_does_not_discard_fresh_weekly_data(self):
        data = openai_data(); data["rate_limit"]["secondary_window"]["reset_at"] = NOW - 1
        row = quota.normalize_account(account(), snapshot(data), now=NOW)
        self.assertEqual(row["used_pct"], 31)
        self.assertNotIn("fiveh_pct", row)
        self.assertFalse(row["stale"])

    def test_http_and_provider_failure_redact_upstream_message(self):
        bad = snapshot({"error": "Bearer never-expose-this-value"}); bad["http_status"] = 401
        row = quota.normalize_account(account(), bad, now=NOW)
        self.assertNotEqual(row["status"], "ok")
        self.assertNotIn("never-expose", json.dumps(row))
        bad = snapshot({"success": False, "credential_valid": False, "error": "private"}, "minimax", 5)
        self.assertNotEqual(quota.normalize_account(account("minimax", 5), bad, now=NOW)["status"], "ok")

    def test_mismatched_identity_cannot_replace_another_account(self):
        bad = snapshot(openai_data(), account_id=7)
        self.assertNotEqual(quota.normalize_account(account(), bad, now=NOW)["status"], "ok")


class ConfigurationAndCollectionTests(unittest.TestCase):
    def config(self):
        return {"version": 1, "ssh_host": "rn-vps", "accounts": [account()], "unmapped_accounts": []}

    def test_missing_config_keeps_existing_collection_available(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(quota.load_config(Path(directory) / "missing.json"))

    def test_valid_config_and_invalid_host_or_account_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(self.config()))
            self.assertEqual(quota.load_config(path)["ssh_host"], "rn-vps")
            for field, value in (("ssh_host", "-oProxyCommand=bad"), ("accounts", [account(), account()])):
                bad = self.config(); bad[field] = value; path.write_text(json.dumps(bad))
                with self.assertRaises(quota.ConfigError):quota.load_config(path)

    def test_legacy_antigravity_mappings_never_reach_ssh(self):
        config = self.config()
        config["accounts"].append({"id": 9, "platform": "antigravity", "collector": "antigravity",
                                   "name": "Antigravity · Gemini 组"})
        config["unmapped_accounts"].append({"collector": "antigravity", "name": "Legacy Antigravity"})
        content = json.dumps(config)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(content, encoding="utf-8")
            loaded = quota.load_config(path)
            self.assertEqual(path.read_text(encoding="utf-8"), content)
        with mock.patch.object(quota, "fetch_snapshot", return_value={"accounts": [snapshot(openai_data())]}) as fetch:
            rows = quota.collect(loaded, now=NOW)
        fetch.assert_called_once_with(loaded, [account()])
        self.assertEqual([row["source"] for row in rows], ["sub2api"])

    def test_no_remote_accounts_performs_no_ssh(self):
        with mock.patch.object(quota, "fetch_snapshot") as fetch:
            self.assertEqual(quota.collect({"accounts": []}, retry_attempts=2), [])
        fetch.assert_not_called()

    def test_retry_only_failed_accounts_and_preserve_missing_local_account(self):
        cfg = self.config(); second = account(account_id=7); second["name"] = "Codex · second@example.invalid"
        cfg["accounts"].append(second)
        cfg["unmapped_accounts"] = [{"name": "Codex · free@example.invalid", "collector": "codex_auth"}]
        good = snapshot(openai_data()); bad = {"id": 7, "platform": "openai", "http_status": 503}
        fixed = snapshot(openai_data(), account_id=7)
        with mock.patch.object(quota, "fetch_snapshot", side_effect=[{"accounts": [good, bad]}, {"accounts": [fixed]}]) as fetch:
            rows = quota.collect(cfg, retry_attempts=1, retry_delay=0, now=NOW)
        self.assertEqual([r["status"] for r in rows[:2]], ["ok", "ok"])
        self.assertEqual([a["id"] for a in fetch.call_args_list[1].args[1]], [7])
        self.assertIn("未接入", rows[2]["status"])
        self.assertFalse(rows[2]["retryable"])

    def test_transport_failure_has_no_secret_or_local_cli_fallback(self):
        with mock.patch.object(quota, "fetch_snapshot", side_effect=RuntimeError("private-key-value")):
            rows = quota.collect(self.config(), now=NOW)
        self.assertNotEqual(rows[0]["status"], "ok")
        self.assertNotIn("private-key-value", json.dumps(rows))

    def test_duplicate_remote_records_are_not_accepted(self):
        good = snapshot(openai_data())
        with mock.patch.object(quota, "fetch_snapshot", return_value={"accounts": [good, good]}):
            rows = quota.collect(self.config(), now=NOW)
        self.assertNotEqual(rows[0]["status"], "ok")


class MonitorIntegrationTests(unittest.TestCase):
    def test_collect_reads_remote_accounts_and_local_cli_independently(self):
        config = {"accounts": [account()]}
        remote_rows = [{"name": "MiniMax", "status": "ok", "source": "sub2api"}]
        local_rows = [{"name": quota_report.agy_quota.GEMINI_LABEL, "status": "ok", "source": "antigravity_cli"}]
        expected = remote_rows + local_rows
        with mock.patch.object(quota_report.sub2api_quota, "load_config", return_value=config), \
             mock.patch.object(quota_report.sub2api_quota, "collect", return_value=remote_rows) as remote_collect, \
             mock.patch.object(quota_report.kimi_quota, "collect", return_value=[]) as kimi_collect, \
             mock.patch.object(quota_report.agy_quota, "collect_manager", return_value=[]) as manager_collect, \
             mock.patch.object(quota_report.agy_quota, "collect", return_value=local_rows) as local_collect:
            self.assertEqual(quota_report.collect(retry_attempts=1, retry_delay=2), expected)
        remote_collect.assert_called_once_with(config, retry_attempts=1, retry_delay=2)
        kimi_collect.assert_called_once_with()
        manager_collect.assert_called_once_with()
        local_collect.assert_called_once_with(retry_attempts=1, retry_delay=2)

    def test_collect_prefers_manager_accounts_over_the_signed_in_cli(self):
        config = {"accounts": [account()]}
        remote_rows = [{"name": "MiniMax", "status": "ok", "source": "sub2api"}]
        manager_rows = [{"name": f"{quota_report.agy_quota.GEMINI_LABEL} · a@example.invalid",
                         "status": "ok", "source": "antigravity_manager"}]
        with mock.patch.object(quota_report.sub2api_quota, "load_config", return_value=config), \
             mock.patch.object(quota_report.sub2api_quota, "collect", return_value=remote_rows), \
             mock.patch.object(quota_report.kimi_quota, "collect", return_value=[]), \
             mock.patch.object(quota_report.agy_quota, "collect_manager", return_value=manager_rows), \
             mock.patch.object(quota_report.agy_quota, "collect") as local_collect:
            rows = quota_report.collect(retry_attempts=1, retry_delay=2)
        local_collect.assert_not_called()
        self.assertEqual([r["name"] for r in rows],
                         ["MiniMax", f"{quota_report.agy_quota.GEMINI_LABEL} · a@example.invalid"])

    def test_invalid_configuration_stops_before_writing_history_or_pages(self):
        with mock.patch.object(quota_report.sys, "argv", ["quota_report.py", "--log", "--html"]), \
             mock.patch.object(quota_report, "collect", side_effect=quota.ConfigError("配置无效")), \
             mock.patch.object(quota_report, "append_log") as append, \
             mock.patch.object(quota_report, "render_html") as render:
            self.assertEqual(quota_report.main(), 2)
        append.assert_not_called(); render.assert_not_called()

    def test_missing_weekly_metric_does_not_enter_daily_consumption(self):
        data = {"success": True, "credential_valid": True, "fetched_at": NOW,
                "tiers": [{"window": "5h", "used_percent": 39, "reset_at": iso(NOW + 3600)}]}
        row = quota.normalize_account(account("minimax", 5), snapshot(data, "minimax", 5), now=NOW)
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(quota_report, "LOG_CSV", Path(directory) / "history.csv"):
            quota_report.append_log([row])
            quota_report.append_log([row])
            self.assertEqual(quota_report._daily_deltas(), [])

    def test_configuration_error_does_not_leave_live_refresh_stuck(self):
        state = {"rows": [{"name": "previous", "status": "ok"}], "updating": True, "last": "previous-time"}
        with mock.patch.object(quota_report, "_STATE", state), \
             mock.patch.object(quota_report, "collect", side_effect=quota.ConfigError("配置无效")), \
             mock.patch.object(quota_report, "append_log") as append:
            quota_report._refresh_state()
        self.assertFalse(state["updating"])
        self.assertTrue(state["rows"][0]["stale"])
        self.assertTrue(state["rows"][0]["cache_fallback"])
        self.assertEqual(state["last"], "previous-time")
        self.assertEqual(state["rows"][0]["name"], "previous")
        append.assert_not_called()


class UnhealthyBudgetTests(unittest.TestCase):
    def test_unmapped_account_does_not_consume_error_budget(self):
        rows = [
            {"name": "A", "status": "ok", "used_pct": 10.0},
            {"name": "B", "status": "未接入 Sub2API，未执行本地刷新", "retryable": False},
        ]
        self.assertEqual(quota_report._unhealthy_rows(rows), [])

    def test_real_failure_still_counts(self):
        rows = [
            {"name": "A", "status": "ok", "used_pct": 10.0},
            {"name": "B", "status": "Sub2API 读取失败（连接或响应异常）"},
        ]
        self.assertEqual([r["name"] for r in quota_report._unhealthy_rows(rows)], ["B"])

    def test_degrade_replaces_failed_source_with_cached_value(self):
        cached = {"A": {"name": "A", "status": "ok", "used_pct": 41.0, "used_text": "41%",
                        "reset": "11-02 14:27", "note": "Sub2API · 数据 10-27 22:38"}}
        rows = [
            {"name": "A", "status": "Sub2API 读取失败（连接或响应异常）"},
            {"name": "B", "status": "未接入 Sub2API，未执行本地刷新", "retryable": False},
        ]
        with mock.patch.object(quota_report, "_load_last_good", return_value=cached):
            out, missing = quota_report._degrade_with_cache(rows)
        self.assertEqual(missing, [])
        self.assertEqual(out[0]["used_pct"], 41.0)
        self.assertTrue(out[0]["stale"])
        self.assertTrue(out[0]["cache_fallback"])
        self.assertIn("沿用上次快照", out[0]["note"])
        self.assertEqual(out[1]["status"], "未接入 Sub2API，未执行本地刷新")

    def test_degrade_reports_missing_cache_and_keeps_abort(self):
        rows = [{"name": "A", "status": "Sub2API 读取失败（连接或响应异常）"}]
        with mock.patch.object(quota_report, "_load_last_good", return_value={}):
            out, missing = quota_report._degrade_with_cache(rows)
        self.assertEqual(missing, ["A"])
        self.assertNotEqual(out[0]["status"], "ok")

    def test_abort_only_when_no_cache_is_available(self):
        rows = [{"name": "A", "status": "Sub2API 读取失败（连接或响应异常）"},
                {"name": "B", "status": "Sub2API 读取失败（连接或响应异常）"}]
        with mock.patch.object(quota_report.sys, "argv",
                               ["quota_report.py", "--log", "--max-unhealthy", "1"]), \
             mock.patch.object(quota_report, "collect", return_value=rows), \
             mock.patch.object(quota_report, "_load_last_good", return_value={}), \
             mock.patch.object(quota_report, "append_log") as append:
            self.assertEqual(quota_report.main(), 2)
        append.assert_not_called()

    def test_degraded_run_publishes_instead_of_aborting(self):
        rows = [{"name": "A", "status": "Sub2API 读取失败（连接或响应异常）"},
                {"name": "B", "status": "Sub2API 读取失败（连接或响应异常）"}]
        cached = {"name": "A", "status": "ok", "used_pct": 41.0, "used_text": "41%",
                  "reset": "11-02 14:27", "note": "Sub2API · 数据 10-27 22:38"}
        with mock.patch.object(quota_report.sys, "argv",
                               ["quota_report.py", "--log", "--max-unhealthy", "1"]), \
             mock.patch.object(quota_report, "collect", return_value=rows), \
             mock.patch.object(quota_report, "_load_last_good",
                               return_value={"A": cached, "B": cached}), \
             mock.patch.object(quota_report, "append_log") as append:
            self.assertEqual(quota_report.main(), 0)
        append.assert_called_once()
        logged = append.call_args.args[0]
        self.assertEqual(logged[0]["used_pct"], 41.0)
        self.assertTrue(logged[0]["stale"])

    def test_fresh_run_records_last_good_snapshot(self):
        rows = [{"name": "A", "status": "ok", "used_pct": 12.0, "used_text": "12%"}]
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(quota_report, "LAST_GOOD_JSON", Path(directory) / "last-good.json"), \
             mock.patch.object(quota_report.sys, "argv",
                               ["quota_report.py", "--max-unhealthy", "1"]), \
             mock.patch.object(quota_report, "collect", return_value=rows), \
             mock.patch.object(quota_report, "render", return_value=""):
            self.assertEqual(quota_report.main(), 0)
            saved = json.loads((Path(directory) / "last-good.json").read_text())
        self.assertEqual(saved["rows"]["A"]["used_pct"], 12.0)


if __name__ == "__main__":
    unittest.main()
