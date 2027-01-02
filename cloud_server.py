#!/usr/bin/env python3
"""Private dashboard origin. Nginx authenticates users before accessing the Unix socket."""
from __future__ import annotations

import argparse
import fcntl
from http.server import BaseHTTPRequestHandler
import json
import logging
import os
from pathlib import Path
import re
import socket
import socketserver
import sys
from urllib.parse import urlsplit

from cloud_runtime import Monitor, PAGES


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version = "Quota"
    sys_version = ""

    def log_message(self, *args):
        pass

    def send_data(self, body: bytes, status: int, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def respond(self, status: int, **fields) -> None:
        self.send_data(json.dumps(fields).encode(), status, "application/json; charset=utf-8")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/api/state":
            self.respond(200, **self.server.monitor.status())
        elif path == "/api/summary":
            summary = self.server.monitor.summary()
            if summary is None:
                self.respond(503, error="no_sample")
            else:
                self.send_data(summary, 200, "text/html; charset=utf-8")
        elif path == "/api/refresh":
            self.respond(405, error="post_required")
        elif path in ("/", *("/" + name for name in PAGES)):
            content = self.server.monitor.page(path[1:] or PAGES[0])
            if content is None:
                self.send_data(
                    '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="15">'
                    '<title>AI 额度监控</title>正在准备首次云端快照，请稍候。'.encode(),
                    503, "text/html; charset=utf-8")
            else:
                self.send_data(content, 200, "text/html; charset=utf-8")
        else:
            self.respond(404, error="not_found")

    def do_POST(self):
        # The proxy caps requests at 1 KiB. Drain small rejected requests too,
        # so a client writing its body separately receives the HTTP error
        # instead of a reset when the Unix socket closes.
        length = self.headers.get("Content-Length", "")
        if (self.headers.get("Transfer-Encoding") is not None
                or self.headers.get_all("Content-Length") != [length]
                or not re.fullmatch("[0-9]{1,4}", length) or int(length) > 1024):
            return self.respond(400, error="invalid_request")
        body = self.rfile.read(int(length))
        if self.path != "/api/refresh":
            return self.respond(404, error="not_found")
        if (self.headers.get_all("Origin") != [self.server.origin]
                or self.headers.get_all("X-Quota-Refresh") != ["1"]
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.respond(403, error="origin")
        if self.headers.get_content_type() != "application/json" or length != "2" or body != b"{}":
            return self.respond(400, error="invalid_request")
        try:
            job, joined = self.server.monitor.trigger(manual=True)
        except BlockingIOError:
            return self.respond(429, error="retry_later")
        self.respond(202, job=job, busy=joined)


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, sock: socket.socket, origin: str, monitor: Monitor):
        super().__init__(sock.getsockname(), Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = sock
        self.origin = origin
        self.monitor = monitor

    def service_actions(self):
        # Also runs with no HTTP requests. A restart catches up only the latest
        # missed slot and never synthesizes quota samples for downtime.
        self.monitor.trigger(manual=False)

    def handle_error(self, request, client_address):
        logging.warning("request ended without a response")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("/etc/ai-quota-monitor"))
    parser.add_argument("--data", type=Path, default=Path("/var/lib/ai-quota-monitor"))
    parser.add_argument("--origin", required=True, help="HTTPS origin without path or trailing slash")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--swarm", action="store_const", dest="workers", const=5,
                      help="concurrent read-only provider workers, no language model calls")
    mode.add_argument("--workers", type=int, choices=range(1, 6), dest="workers",
                      help="cap concurrent provider workers, use 1 for serial diagnosis")
    parser.set_defaults(workers=5)
    args = parser.parse_args()
    if not re.fullmatch(r"https://[a-z0-9.-]+(:[0-9]+)?", args.origin) or not urlsplit(args.origin).hostname:
        parser.error("--origin must be an HTTPS origin")
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        parser.error("one systemd Unix socket required")
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with socket.socket(fileno=3) as sock, (args.data / ".monitor.lock").open("a") as lock:
        if sock.family != socket.AF_UNIX:
            parser.error("only a private Unix socket may serve this dashboard")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monitor = Monitor(args.config, args.data, workers=args.workers)
        with Server(sock, args.origin, monitor) as server:
            server.service_actions()
            server.serve_forever(poll_interval=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
