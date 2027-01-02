"""Operator CLI over the owner's existing SSH login. No provider secret leaves the server."""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

from sub2api_quota import ConfigError

CONFIG = Path("/etc/ai-quota-monitor")
DATA = Path("/var/lib/ai-quota-monitor")
SOCKET = "/run/ai-quota-monitor.sock"
ACTIONS = ("check", "publish", "status", "latest")
# 仅经 SSH 的只读导出，不参与 provider 采集。
SERVER_ACTIONS = (*ACTIONS, "mirror")
MIRROR_LIMIT = 4 * 1024 * 1024


def configured_host() -> str | None:
    path = Path(os.environ.get("QUOTA_CLOUD_CONFIG", "~/.cache/ai-quota-monitor/cloud.json")).expanduser()
    if not path.exists():
        return None
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if cfg.get("enabled") is False:
            return None
        if cfg["version"] == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", cfg["ssh_host"]):
            return cfg["ssh_host"]
    except (ValueError, TypeError, AttributeError, OSError, KeyError):
        pass
    raise ConfigError("云端连接配置无效")


def remote(host: str, action: str) -> dict:
    if action not in ACTIONS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", host):
        raise ConfigError("无效的云端请求")
    # Only the check command talks to providers. Run it under the same service
    # identity. The root-only operator path never exposes raw rows over HTTP.
    prefix = "runuser -u ai-quota -- " if action == "check" else ""
    command = ("cd /opt/ai-quota-monitor/current && " + prefix
               + "/usr/bin/python3 -B cloud_client.py --server " + action)
    try:
        proc = subprocess.run(
            ["ssh", "-nT", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
             "-o", "ConnectTimeout=10", host, command],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=210, check=True)
        if len(proc.stdout) > 256 * 1024:
            raise ValueError
        result = json.loads(proc.stdout)
        if (not isinstance(result, dict) or result.get("total") != 9
                or type(result.get("fresh")) is not int or not 0 <= result["fresh"] <= 9):
            raise ValueError
        if action != "status":
            rows = result["rows"]
            if not isinstance(rows, list) or len(rows) != 9 or len({r["name"] for r in rows}) != 9:
                raise ValueError
        return result
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        raise ConfigError("云端额度请求失败，请运行 quota-doctor 检查服务状态") from None


def fetch_mirror(host: str | None = None) -> dict:
    """取回云端当前发布批次的公开镜像三页，供旧 GitHub Pages 镜像使用。"""
    host = host or configured_host()
    if not host or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", host):
        raise ConfigError("尚未配置云端额度服务")
    command = ("cd /opt/ai-quota-monitor/current && "
               "/usr/bin/python3 -B cloud_client.py --server mirror")
    try:
        proc = subprocess.run(
            ["ssh", "-nT", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
             "-o", "ConnectTimeout=10", host, command],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90, check=True)
        if not proc.stdout or len(proc.stdout) > MIRROR_LIMIT:
            raise ValueError
        result = json.loads(proc.stdout)
        if (not isinstance(result, dict) or not re.fullmatch(r"[0-9a-f]{32}", result.get("release") or "")
                or not isinstance(result.get("published_at"), str)):
            raise ValueError
        pages = result.get("pages")
        if not isinstance(pages, dict) or set(pages) != {"index.html", "history.html", "subscriptions.html"}:
            raise ValueError
        for name, page in pages.items():
            if (not isinstance(page, str) or not page.endswith("</html>")
                    or f'name="quota-generated-at" content="{result["published_at"]}"' not in page
                    or "quotaRefresh" in page):
                raise ValueError
        return result
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        raise ConfigError("云端公开镜像请求失败，请运行 quota-doctor 检查服务状态") from None


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect(SOCKET)


def api(origin: str, *, publish: bool = False) -> dict:
    conn = UnixHTTP("localhost")
    try:
        if publish:
            conn.request("POST", "/api/refresh", body=b"{}", headers={
                "Content-Type": "application/json", "X-Quota-Refresh": "1", "Origin": origin})
        else:
            conn.request("GET", "/api/state")
        response = conn.getresponse()
        if response.status != (202 if publish else 200):
            raise ValueError
        return json.loads(response.read(16384))
    finally:
        conn.close()


def server_action(action: str) -> dict:
    import cloud_runtime as runtime
    import cloud_sources as sources
    import quota_report as report

    settings = dict(line.split("=", 1) for line in (CONFIG / "service.env").read_text().splitlines()
                    if line and not line.startswith("#") and "=" in line)
    runtime.configure_paths(CONFIG, DATA)
    if action == "check":
        for key in ("ANTIGRAVITY_MANAGER_BIN", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
            if key in settings:
                os.environ[key] = settings[key]
        accounts = sources.load_inventory(CONFIG)
        rows = runtime.collect_once(accounts, CONFIG, DATA, workers=5, inspection=True)
        rows, _ = report._degrade_with_cache(rows)
        return {"rows": rows, "total": sources.TOTAL, "fresh": sum(map(runtime.fresh, rows))}
    if action == "mirror":
        return runtime.read_mirror_pages(DATA)
    origin = settings["QUOTA_ORIGIN"]
    if action == "status":
        return api(origin)
    if action == "publish":
        job = api(origin, publish=True)["job"]
        end = time.monotonic() + 180
        while time.monotonic() < end:
            result = api(origin)
            if result["last_job"] == job:
                if result["outcome"] == "failed":
                    raise ValueError
                break
            time.sleep(1)
        else:
            raise TimeoutError
    snapshot = json.loads((DATA / "latest.json").read_text(encoding="utf-8"))
    if action == "publish" and snapshot["job"] != job:
        raise ValueError
    return snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=SERVER_ACTIONS)
    parser.add_argument("--server", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.server:
        os.umask(0o077)
        try:
            print(json.dumps(server_action(args.action), ensure_ascii=False, allow_nan=False))
            return 0
        except Exception:
            print("云端操作失败", file=sys.stderr)
            return 2
    try:
        host = configured_host()
        if not host:
            raise ConfigError("尚未配置云端额度服务")
        if args.action == "mirror":
            mirror = fetch_mirror(host)
            pages = mirror["pages"]
            print("云端公开镜像", mirror["published_at"], mirror["release"],
                  "·", " ".join(f"{name} {len(page)}B" for name, page in pages.items()))
            return 0
        result = remote(host, args.action)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.action == "status":
        print("云端最近采集", result.get("collected_at") or "暂无", "·",
              f'{result["fresh"]}/{result["total"]}', "· 最近发布", result.get("published_at") or "暂无")
        if result.get("collection_overdue") or result.get("publication_overdue"):
            print("采集或发布已延迟，请检查云端服务", file=sys.stderr)
            return 1
        return 0 if result.get("outcome") == "ok" else 1
    import quota_report as report
    if args.action in ("publish", "latest"):
        print("云端已发布" if args.action == "publish" else "云端最近采集", result["captured_at"])
    # A cached result must never claim the time of this local invocation.
    print(report.render(result["rows"], stamp=result.get("captured_at")))
    return 0 if result.get("fresh") == result["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
