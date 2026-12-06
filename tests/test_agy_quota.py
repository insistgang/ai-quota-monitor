import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agy_quota


NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
BIN = "/example/agy"


def bucket(window, remaining, reset):
    return {"window": window, "remaining_fraction": remaining,
            "reset_time": reset.isoformat().replace("+00:00", "Z")}


WEEK_RESET = NOW + dt.timedelta(days=6)
SHORT_RESET = NOW + dt.timedelta(hours=2)


def groups():
    return [
        {"name": "Gemini Models", "description": "Models within this group: Gemini 4 Carbon, Gemini 4 Argon, Gemini 4 Hydrogen",
         "buckets": [bucket("5h", 0.775, SHORT_RESET), bucket("weekly", 0.96, WEEK_RESET)]},
        {"name": "Claude and GPT models", "description": "Models within this group: Claude Opus 4.6, GPT-OSS 120B",
         "buckets": [bucket("weekly", 1, WEEK_RESET), bucket("5h", 0, SHORT_RESET)]},
        {"name": "Gemini 4 Argon", "description": "For paid Pro plans, Argon quota is separate.",
         "buckets": [bucket("weekly", 0.9899, WEEK_RESET)]},
    ]


def envelope(quota_groups):
    return {"status": "SUCCESS", "num_turns": 0, "usage": {"total_tokens": 0},
            "conversation_id": "private-session", "response": "private-raw-response",
            "command": {"name": "usage", "data": {"groups": quota_groups}}}


def response(quota_groups):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(envelope(quota_groups)))


class AgQuotaTests(unittest.TestCase):
    def setUp(self):
        which = mock.patch.object(agy_quota.shutil, "which", return_value=BIN)
        self.which = which.start()
        self.addCleanup(which.stop)

    def test_fixed_cli_command_reads_every_reported_group(self):
        with mock.patch.object(agy_quota.subprocess, "run", return_value=response(groups())) as run:
            rows = agy_quota.collect(retry_attempts=2)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], [BIN, "--print", "/usage", "--output-format", "json"])
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["cwd"], Path.home())
        self.assertEqual(run.call_args.kwargs["timeout"], 30)
        self.assertEqual([r["name"] for r in rows],
                         [agy_quota.GEMINI_LABEL, agy_quota.CLAUDE_LABEL, agy_quota.ARGON_LABEL])
        self.assertEqual((rows[0]["used_pct"], rows[0]["fiveh_pct"]), (4.0, 22.5))
        self.assertEqual((rows[1]["used_pct"], rows[1]["fiveh_pct"]), (0.0, 100.0))
        self.assertEqual(rows[2]["used_pct"], 1.0)
        self.assertNotIn("fiveh_pct", rows[2])
        self.assertEqual(rows[0]["reset"], WEEK_RESET.astimezone().strftime("%m-%d %H:%M"))
        self.assertEqual(rows[0]["fiveh_reset"], SHORT_RESET.astimezone().strftime("%m-%d %H:%M"))
        self.assertIn("Gemini 4 Carbon、Gemini 4 Argon、Gemini 4 Hydrogen", rows[0]["note"])
        self.assertIn("Claude Opus 4.6、GPT-OSS 120B", rows[1]["note"])
        self.assertNotIn("private-", json.dumps(rows))

    def test_missing_optional_group_is_not_reported_as_failure(self):
        with mock.patch.object(agy_quota.subprocess, "run", return_value=response(groups()[:2])):
            rows = agy_quota.collect()
        self.assertEqual([r["name"] for r in rows], [agy_quota.GEMINI_LABEL, agy_quota.CLAUDE_LABEL])
        self.assertTrue(all(r["status"] == "ok" for r in rows))

    def test_unknown_group_is_hidden_instead_of_leaking_internal_names(self):
        extra = {"name": "Internal Experiment Bucket", "buckets": [bucket("weekly", 0.5, WEEK_RESET)]}
        with mock.patch.object(agy_quota.subprocess, "run", return_value=response(groups() + [extra])):
            rows = agy_quota.collect()
        self.assertEqual(len(rows), 3)
        self.assertNotIn("Internal", json.dumps(rows))

    def test_unsupported_or_agent_generated_reply_never_retried_or_stored(self):
        for overrides in ({"num_turns": 1}, {"usage": {"total_tokens": 10}}, {"command": {"name": "status"}}):
            with self.subTest(overrides=overrides):
                stdout = json.dumps({**envelope(groups()), **overrides})
                result = subprocess.CompletedProcess([], 0, stdout=stdout)
                with mock.patch.object(agy_quota.subprocess, "run", return_value=result) as run:
                    rows = agy_quota.collect(retry_attempts=2)
                self.assertEqual(run.call_count, 3)
                self.assertEqual(len(rows), 1)
                self.assertNotEqual(rows[0]["status"], "ok")
                self.assertNotIn("used_pct", rows[0])
                self.assertNotIn("private-", json.dumps(rows))

    def test_expired_short_window_keeps_valid_weekly_window(self):
        group = groups()[0]
        group["buckets"][0] = bucket("5h", 0, NOW - dt.timedelta(seconds=1))
        row = agy_quota._group_row(group, agy_quota.GEMINI_LABEL, NOW)
        self.assertEqual(row["used_pct"], 4)
        self.assertNotIn("fiveh_pct", row)
        self.assertIn("5h 窗口暂无有效数据", row["note"])

    def test_bad_weekly_window_is_unknown_not_zero(self):
        for remaining, reset in ((None, WEEK_RESET), (True, WEEK_RESET), (float("nan"), WEEK_RESET),
                                 (-0.5, WEEK_RESET), (1.5, WEEK_RESET), (0.98, WEEK_RESET.replace(tzinfo=None)),
                                 (0.98, NOW - dt.timedelta(seconds=1))):
            with self.subTest(remaining=remaining, reset=reset):
                group = groups()[0]
                group["buckets"][1] = bucket("weekly", remaining, reset)
                row = agy_quota._group_row(group, agy_quota.GEMINI_LABEL, NOW)
                self.assertIsNone(row["used_pct"])
                self.assertEqual(row["fiveh_pct"], 22.5)
                self.assertIn("周窗口暂无有效数据", row["note"])

    def test_ambiguous_duplicate_window_is_not_guessed(self):
        group = groups()[0]
        group["buckets"].append(bucket("weekly", 0.0, WEEK_RESET))
        self.assertIsNone(agy_quota._group_row(group, agy_quota.GEMINI_LABEL, NOW))

    def test_retry_recovers_after_a_failed_first_call(self):
        failure = subprocess.CompletedProcess([], 1, stdout="")
        with mock.patch.object(agy_quota.subprocess, "run",
                               side_effect=[failure, response(groups())]) as run:
            rows = agy_quota.collect(retry_attempts=2)
        self.assertEqual(run.call_count, 2)
        self.assertEqual([row["used_pct"] for row in rows], [4.0, 0.0, 1.0])

    def test_duplicate_group_name_keeps_the_first_reading(self):
        gemini, claude, argon = groups()
        again = {**gemini, "buckets": [bucket("weekly", 0.11, WEEK_RESET)]}
        with mock.patch.object(agy_quota.subprocess, "run", return_value=response([gemini, claude, argon, again])):
            rows = agy_quota.collect()
        self.assertEqual([row["used_pct"] for row in rows], [4.0, 0.0, 1.0])

    def test_cli_timeout_has_no_upstream_details_or_numeric_quotas(self):
        error = subprocess.TimeoutExpired([BIN], 30, output="private-stdout")
        with mock.patch.object(agy_quota.subprocess, "run", side_effect=error) as run:
            rows = agy_quota.collect(retry_attempts=1)
        self.assertEqual(run.call_count, 2)
        self.assertNotEqual(rows[0]["status"], "ok")
        self.assertNotIn("used_pct", rows[0])
        self.assertNotIn("private-", json.dumps(rows))

    def test_no_cli_keeps_sub2api_only_usage_optional(self):
        self.which.return_value = None
        with mock.patch.object(agy_quota.subprocess, "run") as run:
            self.assertEqual(agy_quota.collect(), [])
        run.assert_not_called()

    def test_model_list_never_copies_an_unexpected_description(self):
        group = groups()[0]
        group["description"] = "Models within this group: Gemini 4 Argon, secret@example.invalid"
        row = agy_quota._group_row(group, agy_quota.GEMINI_LABEL, NOW)
        self.assertEqual(row["used_pct"], 4)
        self.assertNotIn("secret", row["note"])


def manager_group(name="Gemini Models",
                 description="Models within this group: Gemini 4 Hydrogen, Gemini 3.8 Flash",
                 weekly=None, fiveh=None):
    buckets = []
    if weekly is not None:
        buckets.append({"window": "weekly", "remaining_fraction": weekly[0], "reset_time": weekly[1]})
    if fiveh is not None:
        buckets.append({"window": "5h", "remaining_fraction": fiveh[0], "reset_time": fiveh[1]})
    return {"display_name": name, "description": description, "buckets": buckets}


class AgManagerQuotaTests(unittest.TestCase):
    """Antigravity Manager 的本地账号文件：覆盖管理器接管的全部账号。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.base / "accounts").mkdir()

    def write_account(self, account_id, email, groups, *, disabled=False, last_updated=None):
        quota = {"quota_groups": groups, "last_updated": last_updated or int(NOW.timestamp())}
        (self.base / "accounts" / f"{account_id}.json").write_text(
            json.dumps({"id": account_id, "email": email, "token": "private-token",
                        "quota": quota}), encoding="utf-8")
        return {"id": account_id, "email": email, "disabled": disabled}

    def write_index(self, accounts, current_id=None):
        (self.base / "accounts.json").write_text(
            json.dumps({"version": "2.0", "accounts": accounts,
                        "current_account_id": current_id}), encoding="utf-8")

    def test_every_managed_account_gets_its_own_row(self):
        first = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.35, WEEK_RESET.isoformat().replace("+00:00", "Z")),
                          fiveh=(0.75, SHORT_RESET.isoformat().replace("+00:00", "Z"))),
            manager_group(name="Claude and GPT models",
                          description="Models within this group: Claude Sonnet 4.6, GPT-OSS 120B",
                          weekly=(1.0, WEEK_RESET.isoformat().replace("+00:00", "Z"))),
        ])
        second = self.write_account("a2", "two@example.invalid", [
            manager_group(weekly=(1.0, WEEK_RESET.isoformat().replace("+00:00", "Z"))),
        ])
        self.write_index([first, second])

        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)

        self.assertEqual([r["name"] for r in rows], [
            f"{agy_quota.GEMINI_LABEL} · one@example.invalid",
            f"{agy_quota.CLAUDE_LABEL} · one@example.invalid",
            f"{agy_quota.GEMINI_LABEL} · two@example.invalid",
        ])
        self.assertTrue(all(r["source"] == agy_quota.MANAGER_SOURCE for r in rows))
        self.assertEqual((rows[0]["used_pct"], rows[0]["fiveh_pct"]), (65.0, 25.0))
        self.assertEqual(rows[0]["reset"], WEEK_RESET.astimezone().strftime("%m-%d %H:%M"))
        self.assertIn("Antigravity Manager", rows[0]["note"])
        self.assertNotIn("private-token", json.dumps(rows))

    def test_long_model_list_is_summarised_in_note(self):
        models = "Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Argon, Gemini 4 Hydrogen"
        row = agy_quota._group_row(
            {"name": "Gemini 4 models", "description": f"Models within this group: {models}",
             "buckets": [{"window": "weekly", "remaining_fraction": 0.5,
                          "reset_time": "2026-12-03T15:11:00Z"}]},
            agy_quota.GEMINI_LABEL,
            dt.datetime(2026, 11, 29, 22, 0, tzinfo=dt.timezone.utc),
        )

        self.assertIsNotNone(row)
        self.assertIn("共享模型：Gemini 4 Neon、Gemini 4 Carbon、Gemini 4 Argon 等 4 个", row["note"])

    def test_current_account_is_marked(self):
        account = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))])
        self.write_index([account], current_id="a1")
        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)
        self.assertTrue(rows[0]["note"].startswith("当前活动账号"))

    def test_disabled_account_is_skipped(self):
        active = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))])
        off = self.write_account("a2", "two@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))], disabled=True)
        self.write_index([active, off])
        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)
        self.assertEqual([r["name"] for r in rows],
                         [f"{agy_quota.GEMINI_LABEL} · one@example.invalid"])

    def test_unknown_group_stays_hidden(self):
        account = self.write_account("a1", "one@example.invalid", [
            manager_group(name="Internal Experiment Bucket",
                          description="Models within this group: Gemini 4 Hydrogen",
                          weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))])
        self.write_index([account])
        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)
        self.assertEqual(rows, [])

    def test_expired_short_window_is_dropped(self):
        account = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")),
                          fiveh=(0.0, (NOW - dt.timedelta(seconds=1)).isoformat().replace("+00:00", "Z")))])
        self.write_index([account])
        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)
        self.assertEqual(rows[0]["used_pct"], 50.0)
        self.assertNotIn("fiveh_pct", rows[0])

    def test_missing_quota_groups_keeps_the_account_as_an_explicit_error(self):
        healthy = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))])
        broken = self.write_account("a2", "two@example.invalid", [])
        broken_path = self.base / "accounts" / "a2.json"
        payload = json.loads(broken_path.read_text(encoding="utf-8"))
        del payload["quota"]["quota_groups"]
        payload["quota"]["models"] = [{
            "display_name": "Gemini 4 Neon", "percentage": 86,
            "reset_time": SHORT_RESET.isoformat().replace("+00:00", "Z"),
        }]
        broken_path.write_text(json.dumps(payload), encoding="utf-8")
        self.write_index([healthy, broken])

        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["status"], "ok")
        self.assertEqual(rows[1]["name"], f"{agy_quota.GEMINI_LABEL} · two@example.invalid")
        self.assertEqual(rows[1]["source"], agy_quota.MANAGER_SOURCE)
        self.assertIn("缺少 quota_groups", rows[1]["status"])
        self.assertNotIn("used_pct", rows[1])
        self.assertNotIn("private-token", json.dumps(rows))

    def test_missing_or_broken_manager_files_return_no_rows(self):
        self.assertEqual(agy_quota.collect_manager(manager_dir=self.base / "absent", refresh=False), [])
        (self.base / "accounts.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(agy_quota.collect_manager(manager_dir=self.base, refresh=False), [])

    def test_old_manager_data_is_marked_expired_and_keeps_the_budget(self):
        old = NOW - dt.timedelta(hours=5)
        account = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, (old + dt.timedelta(days=2)).isoformat().replace("+00:00", "Z")))],
            last_updated=int(old.timestamp()))
        self.write_index([account])
        rows = agy_quota.collect_manager(manager_dir=self.base, refresh=False)
        self.assertTrue(rows[0]["stale"])
        self.assertFalse(rows[0]["retryable"])
        self.assertIn("超过 3 小时未刷新", rows[0]["note"])

    def test_refresh_failure_marks_recent_stored_rows_stale(self):
        account = self.write_account("a1", "one@example.invalid", [
            manager_group(weekly=(0.5, WEEK_RESET.isoformat().replace("+00:00", "Z")))])
        self.write_index([account])
        with mock.patch.object(agy_quota, "refresh_manager_quota", return_value=False) as refresh:
            rows = agy_quota.collect_manager(manager_dir=self.base)
        refresh.assert_called_once_with()
        self.assertEqual(len(rows), 1)
        self.assertIs(rows[0].get("stale"), True)
        self.assertIs(rows[0].get("retryable"), False)
        self.assertIn("管理器刷新失败", rows[0]["note"])


class AgManagerRefreshTests(unittest.TestCase):
    def test_missing_manager_binary_is_reported_as_no_refresh(self):
        with mock.patch.object(agy_quota, "_manager_bin", return_value=None):
            self.assertFalse(agy_quota.refresh_manager_quota())

    def test_refresh_runs_the_manager_cli_without_leaking_its_output(self):
        result = subprocess.CompletedProcess([], 0, stdout="private-account-details")
        with mock.patch.object(agy_quota, "_manager_bin", return_value="/example/am"), \
             mock.patch.object(agy_quota.subprocess, "run", return_value=result) as run:
            self.assertTrue(agy_quota.refresh_manager_quota())
        self.assertEqual(run.call_args.args[0], ["/example/am", "refresh"])
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("private-account-details", str(run.call_args.kwargs.get("stdout")))


if __name__ == "__main__":
    unittest.main()
