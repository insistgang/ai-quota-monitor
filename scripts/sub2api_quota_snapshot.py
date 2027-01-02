#!/usr/bin/env python3
"""Read bounded quota snapshots from the deployed Sub2API instance.

This helper sends GET requests only. Sub2API may persist its normal quota
snapshots or maintain its own OAuth credentials while servicing those reads;
the helper never implements credential refresh, model-generation, or reset calls.
"""

import base64
import datetime as dt
import json
import math
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed


ALLOWED_PLATFORMS = {"openai", "kimi", "minimax"}
MAX_ACCOUNTS = 16
MAX_BIGINT = (1 << 63) - 1
MAX_INPUT_BYTES = 8192
MAX_RESPONSE_BYTES = 1 << 20
MAX_WORKERS = 4
SQL_TIMEOUT_SECONDS = 10
HTTP_TIMEOUT_SECONDS = 30
OPENAI_USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
# Kimi 额度直接向官方接口读取：Sub2API 只保管账号凭据，不再做额度口径转换。
KIMI_USAGES_HOST = "https://api.kimi.com"
KIMI_USAGES_PATH = "/coding/v1/usages"
# MiniMax 同样直连官方额度接口，只允许官方域名，路径固定。
MINIMAX_REMAINS_PATH = "/api/openplatform/coding_plan/remains"
MINIMAX_ALLOWED_HOSTS = {
    "api.minimaxi.com", "api.minimax.io", "www.minimax.cn", "www.minimax.io",
}

class RequestFailure(Exception):
    """A safe, output-ready error code with no upstream body or URL details."""

    def __init__(self, code, http_status=None):
        super().__init__(code)
        self.code = code
        self.http_status = http_status


def parse_request_argument(argument):
    if not isinstance(argument, str) or not argument or len(argument) > MAX_INPUT_BYTES:
        raise ValueError("invalid_input")
    try:
        padded = argument + ("=" * (-len(argument) % 4))
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        request = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("invalid_input") from None

    if not isinstance(request, dict) or set(request) != {"accounts"}:
        raise ValueError("invalid_input")
    accounts = request["accounts"]
    if not isinstance(accounts, list) or not 1 <= len(accounts) <= MAX_ACCOUNTS:
        raise ValueError("invalid_input")

    normalized = []
    seen_ids = set()
    for account in accounts:
        if not isinstance(account, dict) or set(account) != {"id", "platform"}:
            raise ValueError("invalid_input")
        account_id = account["id"]
        platform = account["platform"]
        if type(account_id) is not int or not 1 <= account_id <= MAX_BIGINT:
            raise ValueError("invalid_input")
        if not isinstance(platform, str) or platform not in ALLOWED_PLATFORMS:
            raise ValueError("invalid_input")
        if account_id in seen_ids:
            raise ValueError("invalid_input")
        seen_ids.add(account_id)
        normalized.append({"id": account_id, "platform": platform})
    return normalized


def route_for(account_id, platform):
    # Keep OpenAI on the direct read-only usage endpoint. The generic OpenAI
    # account-usage route can run a model probe and the admin quota handler can
    # notify auto-reset. The helper itself performs no such writes or refreshes.
    if platform == "openai":
        return OPENAI_USAGE_URL
    if platform == "kimi":
        # Kimi 走官方额度接口，路径在拿到账号凭据后拼装。
        return KIMI_USAGES_HOST + KIMI_USAGES_PATH
    if platform == "minimax":
        # MiniMax 走官方额度接口，主机在拿到账号 base_url 后确定。
        return MINIMAX_REMAINS_PATH
    raise ValueError("invalid_input")


def _kimi_credential(account_id, sql_runner):
    """Load the Kimi account credential; the host is fixed to the official API."""
    query = (
        "SELECT json_build_object('api_key', credentials->>'api_key') "
        f"FROM accounts WHERE id={account_id} AND platform='kimi' "
        "AND deleted_at IS NULL LIMIT 1;"
    )
    rows = sql_runner(query)
    if not rows or not isinstance(rows[0], dict):
        raise ValueError("missing_credential")
    credential = rows[0]
    api_key = credential.get("api_key")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("missing_credential")
    return api_key


def _minimax_credential(account_id, sql_runner):
    """Load the MiniMax account credential and the official host it belongs to."""
    query = (
        "SELECT json_build_object('api_key', credentials->>'api_key', "
        "'base_url', credentials->>'base_url') "
        f"FROM accounts WHERE id={account_id} AND platform='minimax' "
        "AND deleted_at IS NULL LIMIT 1;"
    )
    rows = sql_runner(query)
    if not rows or not isinstance(rows[0], dict):
        raise ValueError("missing_credential")
    credential = rows[0]
    api_key = credential.get("api_key")
    base_url = credential.get("base_url")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("missing_credential")
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("missing_credential")
    base = base_url.strip().rstrip("/")
    if base not in {f"https://{host}{suffix}" for host in MINIMAX_ALLOWED_HOSTS for suffix in ("", "/v1")}:
        raise ValueError("unsupported_host")
    return api_key, base


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_json(url, headers):
    """Make one GET with verified TLS, no proxy, no redirect, and bounded body."""
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RequestFailure("response_too_large", response.status)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise RequestFailure("invalid_json", response.status) from None
            if not isinstance(payload, dict):
                raise RequestFailure("invalid_json", response.status)
            return response.status, payload
    except urllib.error.HTTPError as error:
        # Do not read, log, or return the response body: it can contain upstream details.
        raise RequestFailure("http_error", error.code) from None
    except RequestFailure:
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RequestFailure("request_failed") from None


def sql(query):
    """Run a read-only SQL query through the local Sub2API database container."""
    if not isinstance(query, str) or not query.lstrip().upper().startswith("SELECT"):
        raise ValueError("read_only_query_required")
    process = subprocess.run(
        [
            "docker", "exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on",
            "-i", "sub2api-db", "sh", "-c",
            'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qAt -v ON_ERROR_STOP=1',
        ],
        input=query,
        capture_output=True,
        text=True,
        check=True,
        timeout=SQL_TIMEOUT_SECONDS,
    )
    try:
        return [json.loads(line) for line in process.stdout.splitlines() if line]
    except json.JSONDecodeError:
        raise RuntimeError("database_error") from None


def _error_result(account, code, http_status=None):
    return {
        "id": account["id"],
        "platform": account["platform"],
        "http_status": http_status,
        "data": {},
        "error": code,
    }


def _safe_number(value):
    if type(value) is int:
        return True
    return type(value) is float and math.isfinite(value)


def _filter_window(value):
    if not isinstance(value, dict):
        return None
    allowed = ("used_percent", "limit_window_seconds", "reset_after_seconds", "reset_at")
    return {key: value[key] for key in allowed if key in value and _safe_number(value[key])}


def _filter_rate_limit(value):
    if not isinstance(value, dict):
        return None
    result = {}
    for key in ("allowed", "limit_reached"):
        if isinstance(value.get(key), bool):
            result[key] = value[key]
    for key in ("primary_window", "secondary_window"):
        window = _filter_window(value.get(key))
        if window is not None:
            result[key] = window
    return result


def filter_payload(platform, payload, captured_at):
    """Project provider payloads onto the collector's non-secret quota contract."""
    if not isinstance(payload, dict):
        return {}
    if platform == "openai":
        result = {}
        if isinstance(payload.get("plan_type"), str):
            result["plan_type"] = payload["plan_type"]
        rate_limit = _filter_rate_limit(payload.get("rate_limit"))
        if rate_limit is not None:
            result["rate_limit"] = rate_limit
        # The upstream /wham/usage payload has no fetched_at field. Stamp the read.
        result["fetched_at"] = int(captured_at)
        return result

    if platform in ("kimi", "minimax"):
        result = {}
        for key in ("provider", "source"):
            if isinstance(payload.get(key), str):
                result[key] = payload[key]
        for key in ("success", "credential_valid"):
            if isinstance(payload.get(key), bool):
                result[key] = payload[key]
        if isinstance(payload.get("tiers"), list):
            tiers = []
            for tier in payload["tiers"]:
                if not isinstance(tier, dict):
                    continue
                item = {}
                if isinstance(tier.get("window"), str):
                    item["window"] = tier["window"]
                if _safe_number(tier.get("used_percent")):
                    item["used_percent"] = tier["used_percent"]
                if isinstance(tier.get("reset_at"), str):
                    item["reset_at"] = tier["reset_at"]
                if item:
                    tiers.append(item)
            result["tiers"] = tiers
        if platform == "kimi" and isinstance(payload.get("user_id"), str):
            # 业务账号 id（非凭据），用于把同账号的本机直连数据对上号。
            result["user_id"] = payload["user_id"]
        for key in ("fetched_at", "status_code"):
            if type(payload.get(key)) is int:
                result[key] = payload[key]
        return result

    return {}


def _kimi_payload(payload, captured_at):
    """Project the official Kimi usage payload onto the collector's window contract."""
    if not isinstance(payload, dict):
        return None
    usages = payload.get("usages")
    if not isinstance(usages, dict):
        return None
    month = usages.get("limit_month_total")
    fiveh = usages.get("limit_5h")
    if not isinstance(month, dict) or not isinstance(fiveh, dict):
        return None

    def tier(entry, window):
        ratio = entry.get("used_ratio")
        reset_at = entry.get("reset_time")
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
            return None
        if not math.isfinite(float(ratio)) or not 0 <= float(ratio) <= 1:
            return None
        if not isinstance(reset_at, str) or not reset_at:
            return None
        return {"window": window, "used_percent": round(float(ratio) * 100, 1),
                "reset_at": reset_at}

    month_tier = tier(month, "monthly")
    fiveh_tier = tier(fiveh, "5h")
    if month_tier is None or fiveh_tier is None:
        return None
    result = {"provider": "kimi", "success": True, "credential_valid": True,
              "tiers": [fiveh_tier, month_tier], "fetched_at": int(captured_at)}
    wallet = payload.get("booster_wallet")
    if isinstance(wallet, dict) and isinstance(wallet.get("userId"), str):
        result["user_id"] = wallet["userId"]
    return result


def _minimax_payload(payload, captured_at):
    """Project the official MiniMax usage payload onto the collector's window contract.

    The response lists one entry per model pool; ``video`` is a separate pool and
    is skipped, ``general`` carries the coding plan windows. Since 2026-06-01 the
    count fields are always zero, so the remaining percentages are the only signal.
    """
    if not isinstance(payload, dict):
        return None
    response = payload.get("base_resp")
    if isinstance(response, dict) and response.get("status_code") not in (0, None):
        return None
    remains = payload.get("model_remains")
    if not isinstance(remains, list):
        return None
    entry = None
    for item in remains:
        if isinstance(item, dict) and item.get("model_name") == "general":
            entry = item
            break
    if entry is None:
        return None

    def tier(percent_key, end_key, window):
        percent = entry.get(percent_key)
        end_time = entry.get(end_key)
        if isinstance(percent, bool) or not isinstance(percent, (int, float)):
            return None
        if not math.isfinite(float(percent)) or not 0 <= float(percent) <= 100:
            return None
        if isinstance(end_time, bool) or not isinstance(end_time, int):
            return None
        reset = dt.datetime.fromtimestamp(end_time / 1000, dt.timezone.utc)
        return {"window": window, "used_percent": round(100 - float(percent), 1),
                "reset_at": reset.strftime("%Y-%m-%dT%H:%M:%SZ")}

    tiers = []
    for tier_item in (tier("current_interval_remaining_percent", "end_time", "5h"),
                      tier("current_weekly_remaining_percent", "weekly_end_time", "weekly")):
        if tier_item is not None:
            tiers.append(tier_item)
    if not tiers:
        return None
    return {"provider": "minimax", "source": "coding_plan", "success": True,
            "credential_valid": True, "tiers": tiers, "fetched_at": int(captured_at)}


def _lookup_accounts(accounts, sql_runner):
    ids = ",".join(str(account["id"]) for account in accounts)
    query = (
        "SELECT json_build_object('id', id, 'platform', platform) "
        f"FROM accounts WHERE id IN ({ids}) AND deleted_at IS NULL ORDER BY id;"
    )
    rows = sql_runner(query)
    found = {}
    for row in rows:
        if isinstance(row, dict) and type(row.get("id")) is int and isinstance(row.get("platform"), str):
            found[row["id"]] = row["platform"]
    return found


def _load_openai_credentials(account_id, sql_runner):
    query = (
        "SELECT json_build_object('access_token', credentials->>'access_token', "
        "'chatgpt_account_id', credentials->>'chatgpt_account_id') "
        f"FROM accounts WHERE id={account_id} AND platform='openai' "
        "AND deleted_at IS NULL LIMIT 1;"
    )
    rows = sql_runner(query)
    if not rows or not isinstance(rows[0], dict):
        raise ValueError("missing_credential")
    credentials = rows[0]
    token = credentials.get("access_token")
    chatgpt_account_id = credentials.get("chatgpt_account_id")
    if not isinstance(token, str) or not token.strip() or not isinstance(chatgpt_account_id, str) or not chatgpt_account_id.strip():
        raise ValueError("missing_credential")
    return token, chatgpt_account_id


def _request_headers(account, sql_runner):
    if account["platform"] == "openai":
        access_token, chatgpt_account_id = _load_openai_credentials(account["id"], sql_runner)
        return {
            "Authorization": "Bearer " + access_token,
            "ChatGPT-Account-Id": chatgpt_account_id,
            "User-Agent": "codex_cli_rs/0.134.0",
            "OpenAI-Beta": "codex-1",
            "originator": "Codex Desktop",
            "Accept": "application/json",
        }
    raise ValueError("invalid_input")


def _fetch_account(account, sql_runner, http_reader, captured_at):
    try:
        if account["platform"] == "minimax":
            api_key, host = _minimax_credential(account["id"], sql_runner)
            status, body = http_reader(
                host + route_for(account["id"], "minimax"),
                {"Authorization": "Bearer " + api_key, "Accept": "application/json"},
            )
            if type(status) is not int:
                raise RequestFailure("request_failed")
            payload = _minimax_payload(body, captured_at)
            if payload is None:
                return _error_result(account, "no_quota_windows", status)
            return {
                "id": account["id"],
                "platform": account["platform"],
                "http_status": status,
                "data": filter_payload("minimax", payload, captured_at),
            }
        if account["platform"] == "kimi":
            api_key = _kimi_credential(account["id"], sql_runner)
            status, body = http_reader(
                route_for(account["id"], "kimi"),
                {"Authorization": "Bearer " + api_key, "Accept": "application/json"},
            )
            if type(status) is not int:
                raise RequestFailure("request_failed")
            payload = _kimi_payload(body, captured_at)
            if payload is None:
                return _error_result(account, "no_quota_windows", status)
            return {
                "id": account["id"],
                "platform": account["platform"],
                "http_status": status,
                "data": filter_payload("kimi", payload, captured_at),
            }
        headers = _request_headers(account, sql_runner)
        status, body = http_reader(route_for(account["id"], account["platform"]), headers)
        if type(status) is not int:
            raise RequestFailure("request_failed")
        if not isinstance(body, dict):
            return _error_result(account, "invalid_json", status)
        data = filter_payload(account["platform"], body, captured_at)
        if "error" in body:
            return _error_result(account, "api_error", status)
        if not data.get("rate_limit"):
            return _error_result(account, "quota_unavailable", status)
        return {
            "id": account["id"],
            "platform": account["platform"],
            "http_status": status,
            "data": data,
        }
    except RequestFailure as error:
        return _error_result(account, error.code, error.http_status)
    except ValueError as error:
        code = str(error)
        if code not in {"missing_credential", "unsupported_host"}:
            code = "database_error"
        return _error_result(account, code)
    except Exception:
        # Never serialize exception strings: subprocess/upstream errors may carry secrets.
        return _error_result(account, "request_failed")


def collect(argument, *, sql_runner=sql, http_reader=read_json, now=time.time):
    accounts = parse_request_argument(argument)
    captured_at = int(now())
    results = {}
    try:
        account_platforms = _lookup_accounts(accounts, sql_runner)
    except Exception:
        account_platforms = None

    if account_platforms is None:
        return {
            "version": 1,
            "captured_at": captured_at,
            "accounts": [_error_result(account, "database_error") for account in accounts],
        }

    valid_accounts = []
    for account in accounts:
        actual_platform = account_platforms.get(account["id"])
        if actual_platform is None:
            results[account["id"]] = _error_result(account, "account_not_found")
        elif actual_platform != account["platform"]:
            results[account["id"]] = _error_result(account, "platform_mismatch")
        else:
            valid_accounts.append(account)

    if valid_accounts:
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(valid_accounts))) as executor:
            futures = {
                executor.submit(_fetch_account, account, sql_runner, http_reader, captured_at): account
                for account in valid_accounts
            }
            for future in as_completed(futures):
                account = futures[future]
                try:
                    results[account["id"]] = future.result()
                except Exception:
                    results[account["id"]] = _error_result(account, "request_failed")

    return {
        "version": 1,
        "captured_at": captured_at,
        "accounts": [results[account["id"]] for account in accounts],
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if len(argv) != 1:
            raise ValueError("invalid_input")
        output = collect(argv[0])
    except ValueError:
        output = {"version": 1, "captured_at": int(time.time()), "accounts": [], "error": "invalid_input"}
    except Exception:
        output = {"version": 1, "captured_at": int(time.time()), "accounts": [], "error": "internal_error"}
    print(json.dumps(output, separators=(",", ":")))
    return 0 if "error" not in output else 2


if __name__ == "__main__":
    raise SystemExit(main())
