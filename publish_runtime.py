#!/usr/bin/env python3
"""Canonical quota publishing workflow shared by launchd and publish.sh."""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence


REPO_ROOT = Path(__file__).resolve().parent
PUBLIC_PAGES = (
    "docs/index.html",
    "docs/history.html",
    "docs/subscriptions.html",
)
MIRROR_FILES = {"index.html": "docs/index.html", "history.html": "docs/history.html",
                "subscriptions.html": "docs/subscriptions.html"}
MIRROR_STAMP = re.compile("\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}")
PUSH_REMOTE = "https://github.com/insistgang/ai-quota-monitor.git"
COLLECT_RETRY_ATTEMPTS = 2
COLLECT_RETRY_DELAY_SECONDS = 15
MAX_UNHEALTHY_SOURCES = 1
PUSH_RETRY_ATTEMPTS = 3
PUSH_RETRY_DELAY_SECONDS = 2
PUSH_TIMEOUT_SECONDS = 60
# Use the existing github.com identity and host key, without changing ~/.ssh.
GITHUB_SSH_COMMAND = (
    "ssh -o HostName=ssh.github.com -o Port=443 -o HostKeyAlias=github.com "
    "-o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ConnectTimeout=10"
)


def _runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    user_home = Path(env.get("HOME") or Path.home())
    preferred_bins = [
        user_home / ".local" / "bin",
    ]
    node_root = user_home / ".nvm" / "versions" / "node"
    node_bins = sorted(node_root.glob("*/bin")) if node_root.is_dir() else []
    if node_bins:
        preferred_bins.append(node_bins[-1])
    preferred_bins.extend((
        Path("/opt/homebrew/bin"),
        Path("/usr/bin"),
        Path("/bin"),
    ))
    existing_path = env.get("PATH", "")
    env["PATH"] = ":".join(
        [*(str(path) for path in preferred_bins), existing_path]
    ).rstrip(":")
    env["TERM"] = "xterm-256color"
    return env


def _run(
    command: Sequence[str],
    *,
    repo: Path,
    env: dict[str, str],
    check: bool = True,
    timeout: float | None = None,
    capture_stderr: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        cwd=repo,
        env=env,
        check=check,
        text=True,
        timeout=timeout,
        stderr=subprocess.PIPE if capture_stderr else None,
    )


def _retryable_push_error(stderr: str, *, use_ssh: bool) -> bool:
    error = stderr.lower()
    if any(marker in error for marker in (
        "[rejected]", "[remote rejected]", "error: permission to ", "repository not found",
        "authentication failed", "ssl certificate problem", "certificate verification failed",
    )):
        return False
    # The optional SSH route may lack a usable key or a non-interactive agent.
    if use_ssh:
        return True
    return any(marker in error for marker in (
        "ssl_error_syscall", "ssl connection timeout", "tls connect error",
        "failed to connect", "could not resolve host", "connection reset",
        "timed out", "empty reply from server", "connection was terminated",
        "the requested url returned error: 50",
    ))


def _push_with_retries(repo: Path, env: dict[str, str]) -> None:
    https_env = dict(env, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    github = "https://github.com/"
    for attempt in range(PUSH_RETRY_ATTEMPTS):
        use_ssh = attempt == 1 and PUSH_REMOTE.startswith(github)
        remote = PUSH_REMOTE
        push_env = https_env
        if use_ssh:
            remote = "git@github.com:" + PUSH_REMOTE.removeprefix(github)
            push_env = dict(https_env, GIT_SSH_COMMAND=GITHUB_SSH_COMMAND)
        transport = "SSH 443" if use_ssh else "HTTPS"
        print(
            f"{dt.datetime.now().isoformat(timespec='seconds')} [publish] "
            f"git push {attempt + 1}/{PUSH_RETRY_ATTEMPTS} via {transport}",
            file=sys.stderr, flush=True,
        )
        try:
            result = _run(
                ("git", "push", remote, "main"),
                repo=repo,
                env=push_env,
                timeout=PUSH_TIMEOUT_SECONDS,
                check=False,
                capture_stderr=True,
            )
            if result.stderr:
                print(result.stderr.rstrip(), file=sys.stderr)
            result.check_returncode()
            return
        except subprocess.TimeoutExpired:
            print(f"[publish] {transport} timed out after {PUSH_TIMEOUT_SECONDS}s", file=sys.stderr)
            if attempt == PUSH_RETRY_ATTEMPTS - 1:
                raise
        except subprocess.CalledProcessError as exc:
            if attempt == PUSH_RETRY_ATTEMPTS - 1 or not _retryable_push_error(
                exc.stderr or "", use_ssh=use_ssh,
            ):
                raise
        time.sleep(PUSH_RETRY_DELAY_SECONDS)


def publish(
    repo: Path = REPO_ROOT,
    *,
    push: bool = True,
    now: dt.datetime | None = None,
) -> bool:
    """Generate the public pages and commit them; return whether a commit was made."""
    repo = repo.resolve()
    report = repo / "quota_report.py"
    if not report.is_file():
        raise FileNotFoundError(f"quota report missing: {report}")

    env = _runtime_env()
    _run(
        (
            sys.executable,
            str(report),
            "--log",
            "--html",
            "--public-html",
            PUBLIC_PAGES[0],
            "--retry-failures",
            str(COLLECT_RETRY_ATTEMPTS),
            "--retry-delay",
            str(COLLECT_RETRY_DELAY_SECONDS),
            "--max-unhealthy",
            str(MAX_UNHEALTHY_SOURCES),
        ),
        repo=repo,
        env=env,
    )
    _run(("git", "add", "--", *PUBLIC_PAGES), repo=repo, env=env)
    changed = _run(
        ("git", "diff", "--cached", "--quiet", "--", *PUBLIC_PAGES),
        repo=repo,
        env=env,
        check=False,
    )
    committed = False
    if changed.returncode == 1:
        timestamp = (now or dt.datetime.now()).strftime("%Y-%m-%d_%H%M")
        _run(
            (
                "git",
                "commit",
                "-q",
                "-m",
                f"chore: 每日额度快照 {timestamp}",
                "--only",
                "--",
                *PUBLIC_PAGES,
            ),
            repo=repo,
            env=env,
        )
        committed = True
    elif changed.returncode != 0:
        raise subprocess.CalledProcessError(changed.returncode, changed.args)

    if push:
        _push_with_retries(repo, env)
    return committed


def mirror(repo: Path = REPO_ROOT, *, push: bool = True) -> bool:
    """把云端当前发布批次的公开镜像三页写回 docs/，有变化才提交并推送 GitHub Pages。"""
    import cloud_client

    payload = cloud_client.fetch_mirror()
    stamp = payload["published_at"]
    if not isinstance(stamp, str) or not MIRROR_STAMP.fullmatch(stamp):
        raise ValueError(f"invalid publication time: {stamp!r}")
    repo = Path(repo).resolve()
    changed = False
    for name, relative in MIRROR_FILES.items():
        path = repo / relative
        text = payload["pages"][name]
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed = True
    if not changed:
        return False
    env = _runtime_env()
    _run(("git", "add", "--", *PUBLIC_PAGES), repo=repo, env=env)
    staged = _run(
        ("git", "diff", "--cached", "--quiet", "--", *PUBLIC_PAGES),
        repo=repo,
        env=env,
        check=False,
    )
    if staged.returncode == 0:
        return False
    if staged.returncode != 1:
        raise subprocess.CalledProcessError(staged.returncode, staged.args)
    label = dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d_%H%M")
    _run(
        ("git", "commit", "-q", "-m", f"chore: 每日额度快照 {label}",
         "--only", "--", *PUBLIC_PAGES),
        repo=repo,
        env=env,
    )
    if push:
        _push_with_retries(repo, env)
    return True


def runtime_smoke(repo: Path = REPO_ROOT) -> None:
    """Verify launchd can read the runtime and repository without changing state."""
    repo = repo.resolve()
    required = (repo / "quota_report.py", repo / "docs")
    if not required[0].is_file() or not required[1].is_dir():
        raise RuntimeError(f"quota monitor repository incomplete: {repo}")
    subprocess.run(
        ("git", "rev-parse", "--is-inside-work-tree"),
        cwd=repo,
        env=_runtime_env(),
        check=True,
        stdout=subprocess.DEVNULL,
    )
    print("INSTALL_RUNTIME_PASS")


def main() -> int:
    if os.environ.get("QUOTA_PUBLISH_SMOKE_TEST") == "1":
        runtime_smoke()
        return 0
    args = sys.argv[1:]
    if args == ["--mirror"]:
        try:
            changed = mirror()
        except Exception as exc:  # noqa: BLE001 - launchd 只记录失败摘要
            print(f"mirror failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            return 1
        print("mirror pushed" if changed else "mirror unchanged", flush=True)
        return 0
    if args:
        print("usage: publish_runtime.py [--mirror]", file=sys.stderr)
        return 2
    import cloud_client
    try:
        if cloud_client.configured_host():
            return subprocess.call([sys.executable, str(REPO_ROOT / "cloud_client.py"), "publish"])
    except cloud_client.ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    publish()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
