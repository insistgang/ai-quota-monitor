#!/usr/bin/env python3
"""Push validated cloud mirror pages directly from the cloud host to GitHub Pages."""
from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

PAGES = {
    "index.html": "docs/index.html",
    "history.html": "docs/history.html",
    "subscriptions.html": "docs/subscriptions.html",
}
RELEASE_RE = re.compile(r"[0-9a-f]{32}")
STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
SLUG_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
GIT_TIMEOUT_SECONDS = 60
RETRY_DELAY_SECONDS = 2


def read_validated_mirror(data_dir: Path) -> tuple[str, str, dict[str, str]]:
    state = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    release = state.get("release")
    published_at = state.get("published_at")
    if not isinstance(release, str) or not RELEASE_RE.fullmatch(release):
        raise ValueError("missing or invalid release in state.json")
    if not isinstance(published_at, str) or not STAMP_RE.fullmatch(published_at):
        raise ValueError("missing or invalid published_at in state.json")
    base = data_dir / "pages" / release / "mirror"
    pages: dict[str, str] = {}
    for name in PAGES:
        text = (base / name).read_text(encoding="utf-8")
        if (f'name="quota-generated-at" content="{published_at}"' not in text
                or "quotaRefresh" in text or not text.endswith("</html>")):
            raise ValueError(f"invalid mirror page: {name}")
        pages[name] = text
    return release, published_at, pages


def _ssh_command(key_path: Path, known_hosts: Path) -> str:
    return " ".join(shlex.quote(part) for part in (
        "ssh",
        "-i", str(key_path),
        "-o", "IdentitiesOnly=yes",
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "BatchMode=yes",
        "-o", "UpdateHostKeys=no",
        "-o", "ConnectTimeout=10",
    ))


def _remotes(repo_slug: str, remote_override: str | None = None) -> list[tuple[str, str]]:
    if remote_override:
        return [("custom", remote_override)]
    if not SLUG_RE.fullmatch(repo_slug):
        raise ValueError(f"invalid repository slug: {repo_slug!r}")
    return [
        ("SSH 22", f"git@github.com:{repo_slug}.git"),
        ("SSH 443", f"ssh://git@ssh.github.com:443/{repo_slug}.git"),
        ("SSH 443 retry", f"ssh://git@ssh.github.com:443/{repo_slug}.git"),
    ]


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float = GIT_TIMEOUT_SECONDS,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=check,
    )


def _git_with_fallback(
    make_args,
    *,
    cwd: Path,
    env: dict[str, str],
    remotes: list[tuple[str, str]],
) -> None:
    last_error: Exception | None = None
    for idx, (label, remote) in enumerate(remotes):
        try:
            _run_git(make_args(remote), cwd=cwd, env=env)
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            last_error = exc
            stderr = (getattr(exc, "stderr", "") or "").strip()
            print(f"[mirror] {label} failed: {stderr or type(exc).__name__}",
                  file=sys.stderr, flush=True)
            if idx < len(remotes) - 1:
                time.sleep(RETRY_DELAY_SECONDS)
    assert last_error is not None
    raise last_error


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def sync_mirror(
    *,
    data_dir: Path,
    state_dir: Path,
    repo_slug: str = "",
    key_path: Path | None = None,
    known_hosts: Path | None = None,
    git_name: str = "ai-quota-mirror",
    git_email: str = "ai-quota-mirror@users.noreply.github.com",
    remote_override: str | None = None,
    force: bool = False,
) -> str:
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state_dir / ".sync.lock").open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        release, published_at, pages = read_validated_mirror(data_dir)
        marker = state_dir / "last-release"
        if not force and marker.is_file() and marker.read_text(encoding="utf-8").strip() == release:
            return f"unchanged {release}"

        remotes = _remotes(repo_slug, remote_override=remote_override)
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        if not remote_override:
            if not key_path or not key_path.is_file() or not known_hosts or not known_hosts.is_file():
                raise FileNotFoundError("mirror SSH key or known_hosts missing")
            env["GIT_SSH_COMMAND"] = _ssh_command(key_path, known_hosts)

        repo_dir = state_dir / "repo"
        if not (repo_dir / ".git").is_dir():
            repo_dir.mkdir(parents=True, exist_ok=True)
            _run_git(["init", "-q", "-b", "main"], cwd=repo_dir, env=env)
        _run_git(["config", "user.name", git_name], cwd=repo_dir, env=env)
        _run_git(["config", "user.email", git_email], cwd=repo_dir, env=env)

        _git_with_fallback(
            lambda remote: ["fetch", "--depth=1", "--quiet", remote, "main"],
            cwd=repo_dir,
            env=env,
            remotes=remotes,
        )
        _run_git(["reset", "--hard", "-q", "FETCH_HEAD"], cwd=repo_dir, env=env)
        _run_git(["clean", "-fdq"], cwd=repo_dir, env=env)

        changed = False
        for name, rel in PAGES.items():
            target = repo_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file() or target.read_text(encoding="utf-8") != pages[name]:
                target.write_text(pages[name], encoding="utf-8")
                changed = True

        if not changed:
            _write_atomic(marker, release + "\n")
            return f"already-synced {published_at} {release}"

        targets = list(PAGES.values())
        _run_git(["add", "--", *targets], cwd=repo_dir, env=env)
        staged = _run_git(["diff", "--cached", "--quiet", "--", *targets],
                          cwd=repo_dir, env=env, check=False)
        if staged.returncode == 0:
            _write_atomic(marker, release + "\n")
            return f"already-synced {published_at} {release}"
        if staged.returncode != 1:
            raise subprocess.CalledProcessError(staged.returncode, staged.args)

        label = dt.datetime.strptime(published_at, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d_%H%M")
        _run_git(
            ["commit", "-q", "-m", f"chore: 每日额度快照 {label}", "--only", "--", *targets],
            cwd=repo_dir,
            env=env,
        )
        _git_with_fallback(
            lambda remote: ["push", remote, "HEAD:refs/heads/main"],
            cwd=repo_dir,
            env=env,
            remotes=remotes,
        )
        sha = _run_git(["rev-parse", "--short", "HEAD"], cwd=repo_dir, env=env).stdout.strip()
        _write_atomic(marker, release + "\n")
        return f"pushed {published_at} {sha}"


def main() -> int:
    force = "--force" in sys.argv[1:]
    try:
        result = sync_mirror(
            data_dir=Path(os.environ.get("QUOTA_DATA_DIR", "/var/lib/ai-quota-monitor")),
            state_dir=Path(os.environ.get("QUOTA_MIRROR_STATE_DIR", "/var/lib/ai-quota-mirror")),
            repo_slug=os.environ.get("QUOTA_MIRROR_REPO_SLUG", "").strip(),
            key_path=Path(os.environ.get("QUOTA_MIRROR_KEY", "/etc/ai-quota-monitor/github-mirror.key")),
            known_hosts=Path(os.environ.get("QUOTA_MIRROR_KNOWN_HOSTS", "/etc/ai-quota-monitor/github-known-hosts")),
            git_name=os.environ.get("QUOTA_MIRROR_GIT_NAME", "ai-quota-mirror").strip() or "ai-quota-mirror",
            git_email=(os.environ.get("QUOTA_MIRROR_GIT_EMAIL", "ai-quota-mirror@users.noreply.github.com").strip()
                       or "ai-quota-mirror@users.noreply.github.com"),
            force=force,
        )
    except Exception as exc:  # noqa: BLE001 - systemd journald summary
        print(f"mirror sync failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    print(f"mirror {result}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
