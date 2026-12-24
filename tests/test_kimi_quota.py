import datetime as dt
import unittest
from unittest import mock

import kimi_quota


USAGES_PAYLOAD = {
    # 顶层 usage 是官方遗留的 7 天窗口（一直没用满），必须被忽略。
    "usage": {"limit": "100", "remaining": "100", "resetTime": "2026-12-27T17:18:38.140785Z"},
    "limits": [{
        "window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
        "detail": {"limit": "100", "used": "14", "remaining": "86",
                   "resetTime": "2026-12-24T18:18:38.140785Z"},
    }],
    "booster_wallet": {"userId": "cnk6v7ucp7f6hkudhhb0"},
    "usages": {
        "limit_5h": {"used_ratio": 0.137, "reset_time": "2026-12-24T18:18:37Z"},
        "limit_month_total": {"used_ratio": 0.6263, "reset_time": "2027-01-01T17:18:48Z"},
        "limit_month_code": {"used_ratio": 0.6263, "reset_time": "2027-01-01T17:18:48Z"},
    },
}


class ParseTests(unittest.TestCase):
    def test_monthly_and_five_hour_windows_are_extracted(self):
        parsed = kimi_quota.parse_usages(USAGES_PAYLOAD)
        self.assertEqual(parsed["user_id"], "cnk6v7ucp7f6hkudhhb0")
        self.assertEqual(parsed["month_pct"], 62.6)
        self.assertEqual(parsed["fiveh_pct"], 13.7)
        self.assertEqual(parsed["month_reset"].year, 2027)
        self.assertEqual(parsed["month_reset"].month, 1)

    def test_legacy_weekly_field_is_not_used(self):
        parsed = kimi_quota.parse_usages(USAGES_PAYLOAD)
        self.assertNotIn("week", parsed)
        self.assertNotIn("weekly", parsed)

    def test_missing_windows_are_rejected(self):
        for payload in (None, {}, {"usages": {}},
                        {"usages": {"limit_5h": {"used_ratio": 0.1, "reset_time": "2026-12-24T18:18:37Z"}}}):
            with self.subTest(payload=payload):
                self.assertIsNone(kimi_quota.parse_usages(payload))

    def test_out_of_range_ratios_are_rejected(self):
        payload = {"usages": {
            "limit_5h": {"used_ratio": 1.4, "reset_time": "2026-12-24T18:18:37Z"},
            "limit_month_total": {"used_ratio": 0.2, "reset_time": "2027-01-01T17:18:48Z"},
        }}
        self.assertIsNone(kimi_quota.parse_usages(payload))


class CollectTests(unittest.TestCase):
    def test_collect_returns_month_row_for_local_account(self):
        with mock.patch.object(kimi_quota, "_tokens", return_value=[("Kimi Code Bar", "token-a")]), \
             mock.patch.object(kimi_quota, "_fetch_usages", return_value=(200, USAGES_PAYLOAD)):
            rows = kimi_quota.collect()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], kimi_quota.SOURCE)
        self.assertEqual(row["window_kind"], "month")
        self.assertEqual(row["used_pct"], 62.6)
        self.assertRegex(row["reset"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertIn("Kimi 官方 API", row["note"])

    def test_same_account_in_two_stores_is_deduplicated(self):
        with mock.patch.object(kimi_quota, "_tokens",
                               return_value=[("Kimi Code Bar", "token-a"), (".kimi-code", "token-b")]), \
             mock.patch.object(kimi_quota, "_fetch_usages", return_value=(200, USAGES_PAYLOAD)):
            rows = kimi_quota.collect()
        self.assertEqual(len(rows), 1)

    def test_expired_token_is_skipped(self):
        with mock.patch.object(kimi_quota, "_tokens", return_value=[("Kimi Code Bar", "token-a")]), \
             mock.patch.object(kimi_quota, "_fetch_usages", return_value=(401, None)):
            self.assertEqual(kimi_quota.collect(), [])

    def test_local_name_mapping_overrides_default(self):
        mapping = {"accounts": [{"user_id": "cnk6v7ucp7f6hkudhhb0", "name": "Kimi · 本人（948/年）"}]}
        with mock.patch.object(kimi_quota, "_tokens", return_value=[("Kimi Code Bar", "token-a")]), \
             mock.patch.object(kimi_quota, "_fetch_usages", return_value=(200, USAGES_PAYLOAD)), \
             mock.patch.object(kimi_quota, "_read_json", return_value=mapping):
            rows = kimi_quota.collect()
        self.assertEqual(rows[0]["name"], "Kimi · 本人（948/年）")


if __name__ == "__main__":
    unittest.main()
