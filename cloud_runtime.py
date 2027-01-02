"""Single-writer cloud collector, ledger and atomic three-page publication."""
from __future__ import annotations

import datetime as dt
import fcntl
import json
import logging
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid
from zoneinfo import ZoneInfo

import cloud_sources
import quota_report as report

BJT = ZoneInfo("Asia/Shanghai")
FORMAT = "%Y-%m-%d %H:%M:%S"
PAGES = ("index.html", "history.html", "subscriptions.html")
# 同一批次额外渲染的公开镜像页（旧 GitHub Pages 的同步目标）。
MIRROR_DIR = "mirror"
TOTAL = cloud_sources.TOTAL
LOG = logging.getLogger("quota")


def read_mirror_pages(data: Path) -> dict:
    """返回当前发布批次的公开镜像三页，只读已由云端验证过的版本。"""
    state = json.loads((data / "state.json").read_text(encoding="utf-8"))
    release = state.get("release")
    published_at = state.get("published_at")
    if not re.fullmatch("[0-9a-f]{32}", release or "") or not published_at:
        raise ValueError("云端已发布页面不完整")
    base = data / "pages" / release / MIRROR_DIR
    pages = {}
    for name in PAGES:
        page = (base / name).read_text(encoding="utf-8")
        if (f'name="quota-generated-at" content="{published_at}"' not in page
                or "quotaRefresh" in page or not page.endswith("</html>")):
            raise ValueError("云端公开镜像不完整")
        pages[name] = page
    return {"release": release, "published_at": published_at, "pages": pages}


def now_bjt() -> dt.datetime:
    return dt.datetime.now(BJT)


def schedule(now: dt.datetime) -> tuple[str, str]:
    """Latest hourly slot and latest daily publication deadline, both in Beijing."""
    if now.tzinfo is None:
        raise ValueError("timezone required")
    local = now.astimezone(BJT)
    slot = local.replace(minute=30, second=0, microsecond=0)
    if slot > local:
        slot -= dt.timedelta(hours=1)
    publish = slot.replace(hour=8)
    if publish > slot:
        publish -= dt.timedelta(days=1)
    return slot.strftime(FORMAT), publish.strftime(FORMAT)


def configure_paths(directory: Path, data: Path) -> None:
    """Pin all private inputs outside the release, including the legacy renderer."""
    os.environ["TZ"] = BJT.key
    time.tzset()
    report.LOG_CSV = data / "quota-log.csv"
    report.LAST_GOOD_JSON = data / "last-good.json"
    report.FINANCE_CONFIG_PATH = directory / "finance.json"
    report.FINANCE_MD = directory / "subscriptions.md"
    report.PUBLIC_HIDDEN_ACCOUNTS_PATH = directory / "public-hidden-accounts.json"


def fresh(row: dict) -> bool:
    return row.get("status") == "ok" and not row.get("stale") and not row.get("cache_fallback")


def collect_once(accounts: list[dict], directory: Path, data: Path, *, workers: int,
                 inspection: bool = False) -> list[dict]:
    """Avoid simultaneous Manager writes from the website and CLI inspections."""
    with (data / ".providers.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if inspection else 0))
        return cloud_sources.collect(accounts, directory, workers=workers)


class Monitor:
    """The scheduler and authenticated manual calls share a single in-flight job."""

    def __init__(self, directory: Path, data: Path, *, workers: int = 5):
        self.directory, self.data, self.workers = directory, data, workers
        configure_paths(directory, data)
        self.accounts = cloud_sources.load_inventory(directory)
        self.lock = threading.Lock()
        self.job = None
        self.publish = False
        self.slot = None
        self.last_manual = None
        self.pages = data / "pages"
        self.pages.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.manifest = data / "state.json"
        self.state = json.loads(self.manifest.read_text()) if self.manifest.exists() else {}
        release = self.state.get("release")
        if release and (not re.fullmatch("[0-9a-f]{32}", release)
                        or not all((self.pages / release / page).is_file() for page in PAGES)):
            raise ValueError("云端已发布页面不完整")

    def status(self) -> dict:
        # Allow long-running providers five minutes to finish. The browser may
        # be in a completely different timezone, so only the server decides.
        slot, deadline = schedule(now_bjt() - dt.timedelta(minutes=5))
        with self.lock:
            # An hourly, ledger-only read must not disable the manual button or
            # report that the visible pages have changed.
            visible_job = self.job if self.publish else None
            return {"updating": bool(visible_job), "job": visible_job,
                    "last_job": self.state.get("last_job"), "outcome": self.state.get("outcome"),
                    "fresh": self.state.get("fresh", 0), "total": TOTAL,
                    "collection_overdue": (self.state.get("collected_at") or "") < slot,
                    "publication_overdue": (self.state.get("published_at") or "") < deadline,
                    "collected_at": self.state.get("collected_at"),
                    "published_at": self.state.get("published_at")}

    def page(self, name: str) -> bytes | None:
        if name not in PAGES:
            return None
        with self.lock:
            release = self.state.get("release")
            if not release:
                return None
            return (self.pages / release / name).read_bytes()

    def summary(self) -> bytes | None:
        """Supply the existing OPS quota widget with hourly totals only."""
        try:
            sample = json.loads((self.data / "latest.json").read_text(encoding="utf-8"))
            stamp = dt.datetime.strptime(sample["captured_at"], FORMAT).strftime(FORMAT)
            rows = sample["rows"]
            if [r["name"] for r in rows] != [a["name"] for a in self.accounts]:
                return None
            self._validate_visibility(rows)
            totals = report._summary_strip_html(rows, report._alerts(rows))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return None
        return (f'<div class="ts">更新于 {stamp}</div>' + totals).encode()

    def trigger(self, *, manual: bool, now: dt.datetime | None = None) -> tuple[str, bool] | None:
        """Return (job, joined), or None if an hourly slot is already accounted for."""
        slot, deadline = schedule(now or now_bjt())
        with self.lock:
            due = (self.state.get("slot") or "") < slot
            if not manual and (not due or self.slot == slot):
                return None
            if manual:
                # Debounce repeated clicks only after the previous job completed.
                monotonic = time.monotonic()
                if not self.job and self.last_manual is not None and monotonic - self.last_manual < 10:
                    raise BlockingIOError
                self.last_manual = monotonic
            self.publish = self.publish or manual or (self.state.get("published_at") or "") < deadline
            if due:
                self.slot = slot
            if self.job:
                return self.job, True
            self.job = uuid.uuid4().hex
            thread = threading.Thread(target=self._run, args=(self.job,), name="quota-job",
                                      daemon=False)
            try:
                thread.start()
            except Exception:
                self.job, self.slot, self.publish = None, None, False
                raise
            return self.job, False

    def _record(self, rows: list[dict], stamp: dt.datetime) -> list[dict]:
        """A partial refresh keeps the original capture times. Stale rows never count as usage."""
        good = report._load_last_good()
        for row in rows:
            if fresh(row):
                good[row["name"]] = row
        rows, _ = report._degrade_with_cache(rows)
        # A crash while writing the new CSV cannot truncate the previous ledger.
        pending = self.data / ".ledger.tmp"
        try:
            if report.LOG_CSV.exists():
                shutil.copyfile(report.LOG_CSV, pending)
            else:
                pending.write_bytes(b"")
            pending.chmod(0o600)
            report.append_log(rows, path=pending, timestamp=stamp.replace(tzinfo=None).isoformat(timespec="seconds"))
            pending.replace(report.LOG_CSV)
        finally:
            pending.unlink(missing_ok=True)
        report._write_json_0600(report.LAST_GOOD_JSON, {
            "captured_at": stamp.isoformat(timespec="seconds"),
            "rows": {r["name"]: good[r["name"]] for r in rows if r["name"] in good},
        })
        return rows

    @staticmethod
    def _validate_visibility(rows: list[dict]) -> None:
        hidden = report._public_hidden_codex_names()
        if any(r["name"].casefold() in hidden or report._quota_hidden(r["name"]) for r in rows):
            raise ValueError("云端九账号名单与脱敏规则冲突")

    def _render(self, rows: list[dict], job: str, stamp: str) -> None:
        if not isinstance(report._load_finance_config().get("public_replacements"), dict):
            raise ValueError("缺少公开脱敏配置")
        self._validate_visibility(rows)
        dest = self.pages / job
        dest.mkdir(mode=0o700)
        report.render_public_site(rows, dest / PAGES[0], cloud_stamp=stamp)
        mirror = dest / MIRROR_DIR
        report.render_public_mirror(rows, mirror / PAGES[0], cloud_stamp=stamp)
        for name in PAGES:
            page = (dest / name).read_text(encoding="utf-8")
            if (f'name="quota-generated-at" content="{stamp}"' not in page
                    or "quotaRefresh" not in page or not page.endswith("</html>")):
                raise ValueError("页面生成不完整")
            public = (mirror / name).read_text(encoding="utf-8")
            if (f'name="quota-generated-at" content="{stamp}"' not in public
                    or "quotaRefresh" in public or not public.endswith("</html>")):
                raise ValueError("公开镜像生成不完整")

    def _finish(self, job: str, outcome: str, count: int, stamp: str | None,
                *, published: bool = False) -> None:
        """Caller holds lock. This manifest is the single commit point for all pages."""
        updated = {**self.state, "slot": self.slot or self.state.get("slot"),
                   "last_job": job, "outcome": outcome, "fresh": count}
        if stamp:
            updated.update(collected_at=stamp)
        if published:
            updated.update(release=job, published_at=stamp)
        try:
            report._write_json_0600(self.manifest, updated)
            self.state = updated
        except OSError:
            LOG.error("state write failed; previous publication retained")
            self.state = {**self.state, "slot": updated["slot"], "last_job": job,
                          "outcome": "failed", "fresh": 0}
        finally:
            self.job, self.slot, self.publish = None, None, False
        LOG.info("collection %s fresh=%d/%d published=%s", self.state["outcome"],
                 self.state["fresh"], TOTAL, self.state.get("release") == job)

    def _run(self, job: str) -> None:
        count, stamp = 0, None
        try:
            rows = collect_once(self.accounts, self.directory, self.data, workers=self.workers)
            if [r["name"] for r in rows] != [a["name"] for a in self.accounts]:
                raise ValueError("九账号采集结果不完整")
            count = sum(map(fresh, rows))
            if count != TOTAL:
                # Only fixed provider labels and aggregate counts enter journald.
                LOG.warning("unavailable sources %s", {
                    name: sum(1 for row, a in zip(rows, self.accounts)
                              if a["platform"] == name and not fresh(row))
                    for name in cloud_sources.INVENTORY
                })
            if not count:
                raise ValueError("所有额度来源均失败")
            moment = now_bjt()
            rows = self._record(rows, moment)
            stamp = moment.strftime(FORMAT)
            report._write_json_0600(self.data / "latest.json", {
                "job": job, "rows": rows, "total": TOTAL, "fresh": count, "captured_at": stamp,
            })
            outcome = "ok" if count == TOTAL else "partial"
            with self.lock:
                if not self.publish:
                    self._finish(job, outcome, count, stamp)
                    return
            self._render(rows, job, stamp)
            with self.lock:
                self._finish(job, outcome, count, stamp, published=True)
        except Exception as exc:
            # Do not include config values, URLs or arbitrary exception messages.
            LOG.error("collection stopped at %s", type(exc).__name__)
            with self.lock:
                self._finish(job, "failed", count, stamp)
        finally:
            self._prune()

    def _prune(self) -> None:
        # Keep the active revision and its immediate predecessor for recovery.
        try:
            versions = sorted((p for p in self.pages.iterdir() if re.fullmatch("[0-9a-f]{32}", p.name)),
                              key=lambda p: p.stat().st_mtime, reverse=True)
            with self.lock:
                keep = {self.state.get("release"), self.job}
            for path in versions[2:]:
                if path.name not in keep:
                    shutil.rmtree(path)
        except OSError:
            LOG.warning("could not remove an old revision")
