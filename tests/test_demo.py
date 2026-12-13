"""Offline demo must never access a user's collectors, ledger or configuration."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import quota_report as report


class DemoTests(unittest.TestCase):
    def test_demo_renders_real_cards_without_private_io(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "preview" / "demo.html"
            with mock.patch.object(report.sys, "argv", ["quota_report.py", "--demo", str(target)]):
                with mock.patch.object(report, "collect", side_effect=AssertionError("collector")), \
                     mock.patch.object(report, "_save_last_good", side_effect=AssertionError("cache")), \
                     mock.patch.object(report, "_history_html", side_effect=AssertionError("ledger")), \
                     mock.patch.object(report, "_subs_html", side_effect=AssertionError("finance")), \
                     mock.patch.object(report, "_load_finance_config", side_effect=AssertionError("config")):
                    self.assertEqual(report.main(), 0)
            html = target.read_text(encoding="utf-8")
            for text in ["DEMO", "合成数据", "Codex", "Kimi", "Gemini", "来源暂不可用"]:
                self.assertIn(text, html)
            self.assertNotIn("/api/refresh", html)
            self.assertNotIn("fetch(", html)

    def test_demo_rejects_live_or_logging_options_before_collecting(self):
        for option in ["--serve", "--log", "--html", "--json"]:
            with self.subTest(option=option), \
                 mock.patch.object(report.sys, "argv", ["quota_report.py", "--demo", "demo.html", option]), \
                 mock.patch.object(report, "collect", side_effect=AssertionError("collector")):
                with self.assertRaises(SystemExit) as exc:
                    report.main()
                self.assertEqual(exc.exception.code, 2)
