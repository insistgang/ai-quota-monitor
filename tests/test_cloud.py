"""Exercise cloud scheduling, provider boundaries and the actual Unix HTTP server offline."""
import csv
import datetime as dt
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import agy_quota
import cloud_client as client
import cloud_runtime as runtime
import cloud_server as web
import cloud_sources as source
import quota_report as report


def inventory():
    return [
        *[dict(name=f"Codex · person{n}@example.invalid", id=n, collector="codex_auth",
               platform="openai", via="relay") for n in range(1, 4)],
        *[dict(name=f"{agy_quota.GEMINI_LABEL} · gem{n}@example.invalid",
               platform="antigravity", via="manager") for n in range(1, 4)],
        dict(name="Kimi · One", id=4, platform="kimi", collector="kimi_mine",
             via="relay", user_id="verified-id"),
        dict(name="Kimi · Two", id=5, platform="kimi", collector="kimi_shared", via="bar"),
        dict(name="MiniMax", id=6, platform="minimax", collector="minimax", via="key"),
    ]


def rows(accounts=None):
    return [dict(name=a["name"], status="ok", source=source.source(a),
                 platform=a["platform"], used_pct=i + 3, used_text=f"{i+3}%", reset="01-08 12:00",
                 captured_at=1798763400, fiveh_pct=12, fiveh_text="12%", fiveh_reset="01-01 13:00",
                 window_kind="month" if a["platform"] == "kimi" else "week")
            for i, a in enumerate(accounts or inventory())]


def fixture(root):
    config = root / "config"
    data = root / "data"
    config.mkdir()
    data.mkdir()
    (config / "accounts.json").write_text(json.dumps(dict(version=1, accounts=inventory())))
    (config / "public-hidden-accounts.json").write_text('{"codex_emails":["hidden@example.invalid"]}')
    (config / "finance.json").write_text('{"version":1,"public_replacements":{"Private label":"Plan"}}')
    (config / "subscriptions.md").write_text("## 一、订阅\n| Private label | - | 20 元/月 | - | 每月 |\n")
    return config, data


def at(stamp):
    return dt.datetime.fromisoformat(stamp).replace(tzinfo=runtime.BJT)


class ScheduleTests(unittest.TestCase):
    def test_beijing_slots_cover_midnight_new_year_and_utc(self):
        self.assertEqual(runtime.schedule(at("2027-01-01 00:29:59")),
                         ("2026-12-31 23:30:00", "2026-12-31 08:30:00"))
        self.assertEqual(runtime.schedule(at("2027-01-01 08:29:59")),
                         ("2027-01-01 07:30:00", "2026-12-31 08:30:00"))
        self.assertEqual(runtime.schedule(dt.datetime.fromisoformat("2027-01-01T00:30:00+00:00")),
                         ("2027-01-01 08:30:00", "2027-01-01 08:30:00"))
        with self.assertRaises(ValueError):
            runtime.schedule(dt.datetime(2027, 1, 1))

    def test_24_distinct_slots_one_publication(self):
        stamps = [runtime.schedule(at(f"2027-01-01 {hour:02d}:30")) for hour in range(24)]
        self.assertEqual(len({s for s, _ in stamps}), 24)
        self.assertEqual([s for s, deadline in stamps if s == deadline], ["2027-01-01 08:30:00"])


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config, _ = fixture(Path(temp.name))
        self.accounts = source.load_inventory(self.config)

    def test_exact_inventory_and_verified_relay_identity_required(self):
        for field, value in (("name", self.accounts[0]["name"]), ("id", 1), ("via", "key"),
                             ("user_id", ""), ("platform", "openai")):
            copy = inventory()
            copy[6][field] = value
            (self.config / "accounts.json").write_text(json.dumps({"version": 1, "accounts": copy}))
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "云端账号配置无效"):
                source.load_inventory(self.config)

    def test_kimi_declared_direct_key_and_distinct_account_routes(self):
        copy = inventory()
        copy[6].update(via="bar")
        (self.config / "accounts.json").write_text(json.dumps({"version": 1, "accounts": copy}))
        self.assertEqual(source.load_inventory(self.config), copy)
        for idx in [6, 7]:
            p = self.config / ("kimi_mine.key" if idx == 6 else "kimi_shared.key")
            p.write_text("local-key-" + str(idx))
            p.chmod(0o600)
            body = {"booster_wallet": {"userId": "verified-id"}, "usages": {
                "limit_month_total": {"used_ratio": 0.37, "reset_time": "2099-01-30T01:00:00Z"},
                "limit_5h": {"used_ratio": 0.17, "reset_time": "2099-01-01T05:00:00Z"}}}
            with mock.patch.object(source.provider, "read_json", return_value=(200, body)) as read:
                result = source.direct(copy[idx], self.config)[0]
            self.assertEqual(read.call_args.args[0], "https://api.kimi.com/coding/v1/usages")
            self.assertEqual(read.call_args.args[1]["Authorization"], "Bearer local-key-" + str(idx))
            self.assertEqual((result["source"], result["window_kind"], result["used_pct"]),
                             ("kimi_bar", "month", 37))
            self.assertNotIn("verified-id", json.dumps(result))
            self.assertNotIn("local-key-", json.dumps(result))

    def test_kimi_wrong_user_is_never_substituted(self):
        account = self.accounts[6]
        with mock.patch.object(source.sub2api_quota, "normalize_account",
                               return_value={"status": "ok", "user_id": "wrong", "used_pct": 1,
                                             "window_kind": "month"}):
            self.assertIn("校验失败", source.normalize(account, {})["status"])

    def test_minimax_direct_key_ingests_only_general_plan_and_rejects_loose_permissions(self):
        key = self.config / "minimax.key"
        key.write_text("fixture-key\n")
        key.chmod(0o644)
        a = self.accounts[-1]
        with mock.patch.object(source.provider, "read_json") as read:
            self.assertNotEqual(source.direct(a, self.config)[0]["status"], "ok")
            read.assert_not_called()
        key.chmod(0o640)
        pool = dict(model_name="general", current_interval_remaining_percent=90, end_time=9999999999000,
                    current_weekly_remaining_percent=33, weekly_end_time=9999999999000)
        with mock.patch.object(source.provider, "read_json", return_value=(200, {
                "model_remains": [dict(pool, model_name="video", current_weekly_remaining_percent=1), pool],
                "unexpected": "private-value"})) as read:
            result = source.direct(a, self.config)[0]
        self.assertEqual(read.call_args.args[0], "https://api.minimaxi.com/v1/api/openplatform/coding_plan/remains")
        self.assertEqual((result["source"], result["used_pct"], result["fiveh_pct"]), ("minimax_api", 67, 10))
        self.assertNotIn("private-value", json.dumps(result))
        self.assertNotIn("fixture-key", json.dumps(result))

    def test_manager_failed_batch_distinguishes_updated_missing_and_stale_users(self):
        group = self.accounts[3:6]
        good, old, _ = rows(group)
        good["note"] = "当前活动账号 · Antigravity Manager"
        good["observed_at"], old["observed_at"] = 1000, 999
        with mock.patch.object(source.time, "time", return_value=1000.5), \
                mock.patch.object(agy_quota, "refresh_manager_quota", return_value=False), \
                mock.patch.object(agy_quota, "collect_manager", return_value=[good, old]) as local:
            results = source.manager(group)
        local.assert_called_once_with(refresh=False)
        self.assertEqual([r["status"] == "ok" for r in results], [True, False, False])
        self.assertEqual(results[0]["captured_at"], 1000)
        self.assertEqual(results[0]["note"], "Antigravity Manager")

    def test_relay_uses_no_remote_arguments_and_rejects_extra_or_duplicate_ids(self):
        group = self.accounts[:3]
        for invalid in ([{"id": 5}], [{"id": 1}, {"id": 1}], [{"id": True}]):
            proc = subprocess.CompletedProcess([], 0, json.dumps(dict(version=1, accounts=invalid)).encode())
            with self.subTest(invalid=invalid), mock.patch.object(source.subprocess, "run", return_value=proc) as run:
                with self.assertRaises(ValueError):
                    source.relay(group, self.config)
                self.assertEqual(run.call_args.args[0][-1], "quota-relay")
                self.assertIn("StrictHostKeyChecking=yes", run.call_args.args[0])
                self.assertNotIn("input", run.call_args.kwargs)

    def test_concurrent_source_failure_isolated_and_no_secret_in_errors(self):
        barrier = threading.Barrier(4, timeout=3)
        def batch(group, *unused):
            barrier.wait()
            return rows(group)
        def direct(a, *unused):
            barrier.wait()
            if a["platform"] == "minimax":
                raise OSError("private-upstream-error")
            return rows([a])
        with mock.patch.object(source, "direct", side_effect=direct), \
                mock.patch.object(source, "relay", side_effect=batch), \
                mock.patch.object(source, "manager", side_effect=batch):
            result = source.collect(self.accounts, self.config)
        self.assertEqual([r["name"] for r in result], [a["name"] for a in self.accounts])
        self.assertEqual(sum(map(runtime.fresh, result)), 8)
        self.assertNotIn("private-upstream", json.dumps(result))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config, self.data = fixture(Path(temp.name))
        self.addCleanup(time.tzset)
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ("LOG_CSV", "LAST_GOOD_JSON", "FINANCE_CONFIG_PATH", "FINANCE_MD", "PUBLIC_HIDDEN_ACCOUNTS_PATH"):
            self.addCleanup(setattr, report, name, getattr(report, name))
        self.monitor = runtime.Monitor(self.config, self.data)
        self.now = at("2027-01-01 07:30:02")
        self.clock = mock.patch.object(runtime, "now_bjt", side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.collector = mock.patch.object(source, "collect", return_value=rows())
        self.collect = self.collector.start()
        self.addCleanup(self.collector.stop)
        real = threading.Thread
        self.jobs = []
        def spawn(*args, **kwargs):
            thread = real(*args, **kwargs)
            self.jobs.append(thread)
            return thread
        stub = mock.patch.object(runtime.threading, "Thread", side_effect=spawn)
        stub.start()
        self.addCleanup(stub.stop)
        self.addCleanup(self.join)

    def join(self):
        for t in self.jobs:
            t.join(5)
            self.assertFalse(t.is_alive())

    def run_job(self, *, manual=False):
        job, busy = self.monitor.trigger(manual=manual)
        self.assertFalse(busy)
        self.join()
        result = self.monitor.status()
        self.assertEqual(result["last_job"], job)
        self.assertFalse(result["updating"])
        return result

    def ledger(self):
        with report.LOG_CSV.open(newline="") as stream:
            return list(csv.DictReader(stream))

    def test_morning_publish_then_hourly_ledger_only_and_restart_dedup(self):
        first = self.run_job()
        self.assertEqual(first["fresh"], 9)
        self.now = at("2027-01-01 08:29:59")
        self.assertIsNone(self.monitor.trigger(manual=False))
        self.now = at("2027-01-01 08:30:05")
        result = self.run_job()
        self.assertEqual(result["published_at"], "2027-01-01 08:30:05")
        for name in runtime.PAGES:
            page = self.monitor.page(name).decode()
            self.assertIn("quotaRefresh", page)
            self.assertIn(result["published_at"], page)
            self.assertNotIn("person1@", page)
            self.assertNotIn("Private label", page)
            self.assertNotIn("verified-id", page)
            self.assertNotIn("checkLatest()", page)
        self.assertIsNone(self.monitor.page("quota-log.csv"))
        pages = [self.monitor.page(name) for name in runtime.PAGES]
        self.now = at("2027-01-01 09:30:06")
        hourly = self.run_job()
        self.assertEqual(hourly["published_at"], result["published_at"])
        self.assertNotEqual(hourly["collected_at"], result["collected_at"])
        self.assertEqual(len(self.ledger()), 27)
        summary = self.monitor.summary().decode()
        self.assertIn('更新于 2027-01-01 09:30:06', summary)
        self.assertIn('监控源总数</span><span class="kpi-val">9</span>', summary)
        self.assertNotIn("@", summary)
        self.assertNotIn("Kimi", summary)
        self.assertNotIn("Private label", summary)
        self.assertEqual(pages, [self.monitor.page(name) for name in runtime.PAGES])
        reboot = runtime.Monitor(self.config, self.data)
        self.assertIsNone(reboot.trigger(manual=False))
        self.assertEqual(reboot.status(), hourly)
        self.assertEqual(self.collect.call_count, 3)

    def test_public_mirror_pages_are_exported_without_refresh(self):
        result = self.run_job()
        exported = runtime.read_mirror_pages(self.data)
        self.assertEqual(exported["release"], self.monitor.state["release"])
        self.assertEqual(exported["published_at"], result["published_at"])
        self.assertEqual(set(exported["pages"]), set(runtime.PAGES))
        for name, page in exported["pages"].items():
            self.assertNotIn("quotaRefresh", page)
            self.assertNotIn("checkLatest()", page)
            self.assertIn(result["published_at"], page)
            self.assertIn("ops.insistgang.top/ai-quota-monitor/", page)
            self.assertNotIn("person1@", page)
            self.assertNotIn("Private label", page)
            # 同一批次、同一发布时戳
            self.assertIn(result["published_at"], self.monitor.page(name).decode())
        # 镜像页一旦带上刷新接口或残缺，导出必须拒绝
        mirror = self.data / "pages" / self.monitor.state["release"] / runtime.MIRROR_DIR
        index = mirror / "index.html"
        original = index.read_text(encoding="utf-8")
        index.write_text(original + "quotaRefresh", encoding="utf-8")
        with self.assertRaises(ValueError):
            runtime.read_mirror_pages(self.data)
        index.write_text(original, encoding="utf-8")
        self.assertEqual(runtime.read_mirror_pages(self.data)["release"], exported["release"])

    def test_broadcasts_a_missed_deadline_only_after_the_grace_period(self):
        self.run_job()
        self.now = at("2027-01-01 08:34:59")
        self.assertFalse(self.monitor.status()["collection_overdue"])
        self.assertFalse(self.monitor.status()["publication_overdue"])
        self.now = at("2027-01-01 08:35:00")
        self.assertTrue(self.monitor.status()["collection_overdue"])
        self.assertTrue(self.monitor.status()["publication_overdue"])
        self.run_job()
        self.assertFalse(self.monitor.status()["publication_overdue"])
        self.now = at("2027-01-01 09:40:00")
        self.assertTrue(self.monitor.status()["collection_overdue"])
        self.assertFalse(self.monitor.status()["publication_overdue"])

    def test_downtime_does_not_invent_records_and_missed_publication_catches_up(self):
        self.run_job()
        self.now = at("2027-01-02 13:04:01")
        result = self.run_job()
        self.assertEqual(result["published_at"], "2027-01-02 13:04:01")
        self.assertEqual(len(self.ledger()), 18)
        self.assertIsNone(self.monitor.trigger(manual=False))

    def test_manual_promotion_of_hourly_job_and_repeated_clicks_use_one_batch(self):
        self.run_job()
        self.now = at("2027-01-01 07:44:01")
        self.monitor.state["slot"] = "2027-01-01 06:30:00"
        started, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            started.set()
            release.wait(4)
            return rows()
        self.collect.side_effect = slow
        try:
            job, joined = self.monitor.trigger(manual=False)
            self.assertFalse(joined)
            self.assertTrue(started.wait(2))
            self.assertFalse(self.monitor.status()["updating"])
            for _ in range(4):
                self.assertEqual(self.monitor.trigger(manual=True), (job, True))
            self.assertTrue(self.monitor.status()["updating"])
            self.assertIsNone(self.monitor.trigger(manual=False))
        finally:
            release.set()
        self.join()
        self.assertEqual(self.collect.call_count, 2)
        self.assertEqual(len(self.ledger()), 18)
        self.assertEqual(self.monitor.status()["published_at"], "2027-01-01 07:44:01")
        with self.assertRaises(BlockingIOError):
            self.monitor.trigger(manual=True)

    def test_failure_uses_original_data_time_and_never_counts_as_fresh(self):
        self.run_job()
        self.now = at("2027-01-01 08:30:06")
        self.collect.return_value = [source.failure(inventory()[0]), *rows()[1:]]
        with self.assertLogs("quota", level="WARNING") as log:
            result = self.run_job()
        self.assertIn("'openai': 1", str(log.output))
        self.assertNotIn("@", str(log.output))
        self.assertEqual((result["outcome"], result["fresh"]), ("partial", 8))
        stored = json.loads((self.data / "latest.json").read_text())["rows"]
        self.assertTrue(stored[0]["cache_fallback"])
        self.assertEqual(stored[0]["captured_at"], rows()[0]["captured_at"])
        self.assertEqual(self.ledger()[-9]["status"], "stale")
        self.assertIn("使用缓存", self.monitor.page("index.html").decode())
        self.assertEqual((self.data / "last-good.json").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("user_id", json.dumps(stored))

    def test_total_failure_retains_site_and_ledger_then_recovers_at_next_hour(self):
        first = self.run_job()
        self.now = at("2027-01-01 08:30:08")
        self.collect.return_value = [source.failure(a) for a in inventory()]
        with self.assertLogs("quota", level="ERROR"):
            result = self.run_job()
        self.assertEqual((result["outcome"], result["fresh"]), ("failed", 0))
        self.assertEqual(result["published_at"], first["published_at"])
        self.assertEqual(len(self.ledger()), 9)
        self.now = at("2027-01-01 09:30:08")
        self.collect.return_value = rows()
        self.assertEqual(self.run_job()["published_at"], "2027-01-01 09:30:08")

    def test_render_failure_keeps_all_three_old_pages_and_redacts_logs(self):
        self.run_job()
        before = [self.monitor.page(name) for name in runtime.PAGES]
        self.now = at("2027-01-01 08:30:04")
        def fail_render(items, index_path, **kwargs):
            index_path.write_text("not for public use")
            raise RuntimeError("private-sensitive-value")
        with mock.patch.object(report, "render_public_site", side_effect=fail_render), \
                self.assertLogs("quota", level="ERROR") as logs:
            result = self.run_job()
        self.assertEqual(result["outcome"], "failed")
        self.assertNotIn("private-sensitive-value", str(logs.output))
        self.assertEqual(before, [self.monitor.page(name) for name in runtime.PAGES])
        self.assertEqual(len(self.ledger()), 18)

    def test_no_private_settings_no_publication(self):
        for name in ("finance.json", "public-hidden-accounts.json", "subscriptions.md"):
            with self.subTest(name=name):
                path = self.config / name
                copy = path.read_bytes()
                path.unlink()
                self.now += dt.timedelta(hours=1)
                with self.assertLogs("quota", level="ERROR"):
                    self.assertEqual(self.run_job()["outcome"], "failed")
                self.assertIsNone(self.monitor.page("index.html"))
                path.write_bytes(copy)

    def test_hidden_inventory_is_not_exposed_even_as_a_widget_total(self):
        (self.config / "public-hidden-accounts.json").write_text(
            '{"codex_emails":["person1@example.invalid"]}')
        with self.assertLogs("quota", level="ERROR"):
            self.assertEqual(self.run_job()["outcome"], "failed")
        self.assertIsNone(self.monitor.page("index.html"))
        self.assertIsNone(self.monitor.summary())

    def test_inspection_cannot_overlap_a_collection(self):
        with (self.data / ".providers.lock").open("a") as lock:
            runtime.fcntl.flock(lock, runtime.fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                runtime.collect_once(inventory(), self.config, self.data, workers=4, inspection=True)
        self.collect.assert_not_called()


class HTTPTests(unittest.TestCase):
    def setUp(self):
        # A short pathname also works on macOS (Unix sockets allow 104 bytes).
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        socket_path = str(Path(temp.name) / "quota.sock")
        unix = socket.socket(socket.AF_UNIX)
        self.addCleanup(unix.close)
        unix.bind(socket_path)
        unix.listen()
        self.origin = "https://ops.example.invalid"
        self.monitor = mock.Mock()
        self.monitor.trigger.return_value = ("job", False)
        self.monitor.status.return_value = {"total": 9}
        self.monitor.page.return_value = b"sample"
        server = web.Server(unix, self.origin, self.monitor)
        self.addCleanup(server.server_close)
        loop = threading.Thread(target=server.serve_forever, args=(0.02,))
        loop.start()
        self.addCleanup(loop.join, 2)
        self.addCleanup(server.shutdown)
        patch = mock.patch.object(client, "SOCKET", socket_path)
        patch.start()
        self.addCleanup(patch.stop)
        self.headers = {"Origin": self.origin, "Content-Type": "application/json", "X-Quota-Refresh": "1"}

    def request(self, method, target, headers=None, body=None):
        connection = client.UnixHTTP("localhost")
        self.addCleanup(connection.close)
        connection.request(method, target, headers=headers or {}, body=body)
        response = connection.getresponse()
        self.assertEqual(response.getheader("Cache-Control"), "private, no-store")
        return response.status, response.read()

    def test_only_expected_pages_and_status_are_visible(self):
        for target in ("/", "/history.html", "/subscriptions.html?x=1", "/index.html"):
            self.assertEqual(self.request("GET", target), (200, b"sample"))
        for target in ("/quota-log.csv", "/state.json", "/accounts.json", "/etc/passwd", "/api/refreshme"):
            self.assertEqual(self.request("GET", target)[0], 404)
        self.assertEqual(self.request("GET", "/api/refresh")[0], 405)
        self.monitor.summary.return_value = None
        self.assertEqual(self.request("GET", "/api/summary")[0], 503)
        self.monitor.summary.return_value = b"totals"
        self.assertEqual(self.request("GET", "/api/summary"), (200, b"totals"))
        self.assertEqual(client.api(self.origin), {"total": 9})
        self.assertFalse(any(c.kwargs.get("manual") for c in self.monitor.trigger.call_args_list))

    def test_refresh_requires_same_origin_post_and_has_no_user_options(self):
        for overrides, code in (({"Origin":"https://other.invalid"}, 403), ({"X-Quota-Refresh":"0"}, 403),
                                ({"Sec-Fetch-Site":"cross-site"}, 403), ({"Content-Type":"text/plain"}, 400)):
            headers = {**self.headers, **overrides}
            self.assertEqual(self.request("POST", "/api/refresh", headers, b"{}")[0], code)
        self.assertEqual(self.request("POST", "/api/refresh", self.headers, b'{"command":"foo"}')[0], 400)
        self.assertEqual(self.request("POST", "/api/refresh?force=1", self.headers, b"{}")[0], 404)
        self.assertFalse(any(c.kwargs.get("manual") for c in self.monitor.trigger.call_args_list))
        self.assertEqual(client.api(self.origin, publish=True), {"job": "job", "busy": False})
        self.monitor.trigger.assert_any_call(manual=True)


class ClientTests(unittest.TestCase):
    def test_config_and_host_validation_and_no_automatic_local_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"cloud.json"
            with mock.patch.dict(os.environ, {"QUOTA_CLOUD_CONFIG": str(path)}):
                self.assertIsNone(client.configured_host())
                path.write_text(json.dumps({"version":1,"ssh_host":"-oInvalid"}))
                with self.assertRaises(client.ConfigError):
                    client.configured_host()
                path.write_text(json.dumps({"version":1,"ssh_host":"test-cloud"}))
                with mock.patch.object(subprocess, "run", side_effect=OSError("private detail")), \
                        mock.patch.object(report.agy_quota, "collect_manager") as local:
                    with self.assertRaises(client.ConfigError) as error:
                        report.collect(cloud_host=client.configured_host())
                    self.assertNotIn("private detail", str(error.exception))
                    local.assert_not_called()

    def test_malformed_remote_data_and_nonfixed_commands_are_rejected(self):
        with mock.patch.object(client.subprocess, "run") as run:
            for host, action in [("--option", "check"), ("some-host", "other")]:
                with self.assertRaises(client.ConfigError):
                    client.remote(host, action)
            run.assert_not_called()
            run.return_value.stdout = b'{"total":9,"rows":[]}'
            with self.assertRaises(client.ConfigError):
                client.remote("test-cloud", "check")

    def test_mirror_export_shape_time_and_size_are_validated(self):
        stamp = "2027-01-02 08:30:08"
        page = f'<html><meta name="quota-generated-at" content="{stamp}">x</html>'
        good = {"release": "a" * 32, "published_at": stamp,
                "pages": {name: page for name in ("index.html", "history.html", "subscriptions.html")}}
        with mock.patch.object(client.subprocess, "run") as run:
            run.return_value.stdout = json.dumps(good).encode()
            self.assertEqual(client.fetch_mirror("test-cloud")["published_at"], stamp)
            command = run.call_args.args[0]
            self.assertEqual(command[:4], ["ssh", "-nT", "-o", "BatchMode=yes"])
            self.assertEqual(command[-1],
                             "cd /opt/ai-quota-monitor/current && "
                             "/usr/bin/python3 -B cloud_client.py --server mirror")
            broken = [
                {**good, "release": "not-a-release"},
                {**good, "pages": {"index.html": page}},
                {**good, "pages": {k: v.replace("</html>", "") for k, v in good["pages"].items()}},
                {**good, "pages": {k: v + "quotaRefresh" for k, v in good["pages"].items()}},
                {**good, "published_at": "2027-01-02 09:00:00"},
            ]
            for payload in broken:
                run.return_value.stdout = json.dumps(payload).encode()
                with self.assertRaises(client.ConfigError):
                    client.fetch_mirror("test-cloud")
            run.return_value.stdout = b"x" * (client.MIRROR_LIMIT + 1)
            with self.assertRaises(client.ConfigError):
                client.fetch_mirror("test-cloud")
        with mock.patch.object(client, "configured_host", return_value=None):
            with self.assertRaises(client.ConfigError):
                client.fetch_mirror()


if __name__ == "__main__":
    unittest.main()
