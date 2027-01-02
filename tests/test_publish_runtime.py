import datetime as dt
import importlib.util
import io
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch


REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHD_ENTRYPOINT = REPO_ROOT / "scripts" / "quota-publish-launchd.sh"
RUNTIME_INSTALLER = REPO_ROOT / "scripts" / "install-launchd-runtime.sh"
LAUNCHD_PLIST = REPO_ROOT / "examples" / "com.leo.quota-report.plist"
PUBLISH_RUNTIME = REPO_ROOT / "publish_runtime.py"


def _load_publish_runtime():
    spec = importlib.util.spec_from_file_location("publish_runtime", PUBLISH_RUNTIME)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 publish_runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_publish_repo(repo: Path, *, index_content: str = "old-index") -> None:
    (repo / "docs").mkdir(parents=True)
    (repo / "quota_report.py").write_text(
        "from pathlib import Path\n"
        "count = Path('report-count.txt')\n"
        "count.write_text(str(int(count.read_text()) + 1) if count.exists() else '1')\n"
        "for name in ('index.html', 'history.html', 'subscriptions.html'):\n"
        "    (Path('docs') / name).write_text(name, encoding='utf-8')\n",
        encoding="utf-8",
    )
    (repo / "docs" / "index.html").write_text(index_content, encoding="utf-8")
    for name in ("history.html", "subscriptions.html"):
        (repo / "docs" / name).write_text(name, encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Quota Test")
    _git(repo, "config", "user.email", "quota@example.invalid")
    _git(repo, "add", "--", "quota_report.py", "docs")
    _git(repo, "commit", "-q", "-m", "initial")


def _add_pending_snapshot(repo: Path) -> str:
    (repo / "docs" / "index.html").write_text("index.html", encoding="utf-8")
    _git(repo, "add", "--", "docs/index.html")
    _git(repo, "commit", "-q", "-m", "pending snapshot")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


class LaunchdEntrypointTests(unittest.TestCase):
    def test_plist_logs_are_written_under_a_tcc_safe_user_library_directory(self):
        self.assertTrue(LAUNCHD_PLIST.is_file(), "缺少 launchd 配置模板")
        config = plistlib.loads(LAUNCHD_PLIST.read_bytes())
        expected_log_dir = Path("/Users/YOURNAME/Library/Logs/ai-quota-monitor")

        for key in ("StandardOutPath", "StandardErrorPath"):
            log_path = Path(config[key])
            self.assertEqual(log_path.parent, expected_log_dir)
            self.assertNotIn("/Documents/", log_path.as_posix())

    def test_entrypoint_delegates_to_python_without_opening_publish_shell_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp)
            runtime = fake_repo / "publish_runtime.py"
            runtime.write_text("# runtime marker\n", encoding="utf-8")
            env = os.environ.copy()
            env.update({
                "QUOTA_MONITOR_HOME": str(fake_repo),
                "QUOTA_PYTHON_BIN": "/bin/echo",
            })

            result = subprocess.run(
                ["/bin/bash", str(LAUNCHD_ENTRYPOINT)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(runtime))

    def test_installer_copies_the_versioned_entrypoint_outside_documents(self):
        self.assertTrue(RUNTIME_INSTALLER.is_file(), "缺少 launchd 入口安装器")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_dir = root / "bin"
            env = os.environ.copy()
            env.update({
                "HOME": str(root / "home"),
                "QUOTA_RUNTIME_BIN_DIR": str(target_dir),
            })

            result = subprocess.run(
                ["/bin/bash", str(RUNTIME_INSTALLER)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

            installed = target_dir / "quota-publish"
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(installed.read_bytes(), LAUNCHD_ENTRYPOINT.read_bytes())
            self.assertEqual(installed.stat().st_mode & 0o777, 0o755)

    def test_installer_creates_default_log_directory_under_isolated_home(self):
        self.assertTrue(RUNTIME_INSTALLER.is_file(), "缺少 launchd 入口安装器")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            target_dir = root / "bin"
            env = os.environ.copy()
            env.update({
                "HOME": str(home),
                "QUOTA_RUNTIME_BIN_DIR": str(target_dir),
            })

            result = subprocess.run(
                ["/bin/bash", str(RUNTIME_INSTALLER)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(
                (home / "Library" / "Logs" / "ai-quota-monitor").is_dir()
            )


class MirrorTests(unittest.TestCase):
    STAMP = "2027-01-02 08:30:08"

    def _repo(self, tmp: str) -> Path:
        repo = Path(tmp)
        (repo / "docs").mkdir()
        for name in ("index.html", "history.html", "subscriptions.html"):
            (repo / "docs" / name).write_text("old", encoding="utf-8")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.name", "Quota Test")
        _git(repo, "config", "user.email", "quota@example.invalid")
        _git(repo, "add", "--", "docs")
        _git(repo, "commit", "-q", "-m", "initial")
        return repo

    def _payload(self) -> dict:
        pages = {
            name: f'<html><meta name="quota-generated-at" content="{self.STAMP}">{name}</html>'
            for name in ("index.html", "history.html", "subscriptions.html")
        }
        return {"release": "a" * 32, "published_at": self.STAMP, "pages": pages}

    def test_mirror_writes_cloud_pages_and_commits_only_the_three_files(self):
        import cloud_client

        publish_runtime = _load_publish_runtime()
        payload = self._payload()
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._repo(tmp)
            (repo / "notes.txt").write_text("dirty\n", encoding="utf-8")
            with patch.object(cloud_client, "fetch_mirror", return_value=payload), \
                    patch.object(publish_runtime, "_push_with_retries") as push:
                changed = publish_runtime.mirror(repo)
            self.assertTrue(changed)
            push.assert_called_once()
            self.assertEqual(
                _git(repo, "show", "--pretty=format:", "--name-only", "HEAD").stdout.splitlines(),
                ["docs/history.html", "docs/index.html", "docs/subscriptions.html"],
            )
            self.assertEqual(
                _git(repo, "log", "-1", "--pretty=%s").stdout.strip(),
                "chore: 每日额度快照 2027-01-02_0830",
            )
            self.assertEqual(_git(repo, "status", "--porcelain").stdout.strip(), "?? notes.txt")
            for name, page in payload["pages"].items():
                self.assertEqual((repo / "docs" / name).read_text(encoding="utf-8"), page)
            with patch.object(cloud_client, "fetch_mirror", return_value=payload), \
                    patch.object(publish_runtime, "_push_with_retries") as again:
                self.assertFalse(publish_runtime.mirror(repo))
            again.assert_not_called()
            self.assertEqual(_git(repo, "rev-list", "--count", "HEAD").stdout.strip(), "2")

    def test_mirror_rejects_a_publication_time_that_is_not_a_cloud_stamp(self):
        import cloud_client

        publish_runtime = _load_publish_runtime()
        payload = {**self._payload(), "published_at": "2027-01-02 08:30"}
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._repo(tmp)
            with patch.object(cloud_client, "fetch_mirror", return_value=payload):
                with self.assertRaises(ValueError):
                    publish_runtime.mirror(repo)
            self.assertEqual(_git(repo, "rev-list", "--count", "HEAD").stdout.strip(), "1")

    def test_mirror_launchd_template_is_hourly_and_tcc_safe(self):
        plist = REPO_ROOT / "examples" / "com.leo.quota-mirror.plist"
        self.assertTrue(plist.is_file(), "缺少公开镜像 launchd 配置模板")
        config = plistlib.loads(plist.read_bytes())
        self.assertEqual(config["Label"], "com.leo.quota-mirror")
        schedule = config["StartCalendarInterval"]
        self.assertEqual(sorted(entry["Hour"] for entry in schedule), list(range(24)))
        self.assertEqual({entry["Minute"] for entry in schedule}, {45})
        self.assertEqual(config["ProgramArguments"][-1], "/Users/YOURNAME/.local/bin/quota-mirror")
        for key in ("StandardOutPath", "StandardErrorPath"):
            self.assertNotIn("/Documents/", config[key])


class PublishRuntimeTests(unittest.TestCase):
    def setUp(self):
        stderr = patch("sys.stderr", new_callable=io.StringIO)
        self.push_log = stderr.start()
        self.addCleanup(stderr.stop)

    def test_tls_failure_switches_to_verified_ssh_for_the_same_repo_only(self):
        runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git = repo / "git"
            git.write_text(
                '#!/bin/sh\n'
                'echo "$*|$GIT_SSH_COMMAND|$GIT_TERMINAL_PROMPT" >> attempts\n'
                'case "$2" in\n'
                '  https:*) echo "fatal: LibreSSL SSL_connect: SSL_ERROR_SYSCALL" >&2; exit 128 ;;\n'
                'esac\n'
            )
            git.chmod(0o755)
            env = {"PATH": str(repo)}
            with patch("time.sleep"):
                runtime._push_with_retries(repo, env)
            first, second = (repo / "attempts").read_text().splitlines()
            self.assertEqual(first, f"push {runtime.PUSH_REMOTE} main||0")
            command, ssh, prompt = second.split("|")
            self.assertEqual(command, "push git@github.com:insistgang/ai-quota-monitor.git main")
            self.assertEqual(prompt, "0")
            for option in ("HostName=ssh.github.com", "Port=443", "HostKeyAlias=github.com",
                           "BatchMode=yes", "StrictHostKeyChecking=yes", "UpdateHostKeys=no"):
                self.assertIn(option, ssh)
            self.assertEqual(env, {"PATH": str(repo)})
            self.assertIn("SSL_ERROR_SYSCALL", self.push_log.getvalue())
            self.assertIn("2/3 via SSH 443", self.push_log.getvalue())
            self.assertRegex(self.push_log.getvalue(), r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2} .*1/3 via HTTPS")

    def test_permanent_https_errors_stop_without_ssh_or_retries(self):
        runtime = _load_publish_runtime()
        for message in ("Authentication failed", "The requested URL returned error: 403",
                        "SSL certificate problem: certificate has expired",
                        "! [rejected] main -> main (non-fast-forward)"):
            with self.subTest(message=message), patch("time.sleep") as sleep, \
                    patch.object(runtime, "_run", side_effect=subprocess.CalledProcessError(
                        128, "git push", stderr=message)) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    runtime._push_with_retries(REPO_ROOT, {})
                run.assert_called_once()
                sleep.assert_not_called()

    def test_missing_ssh_key_returns_to_https_without_ssh_overrides(self):
        runtime = _load_publish_runtime()
        with patch("time.sleep"), patch.object(runtime, "_run", side_effect=[
            subprocess.TimeoutExpired("git push", 60),
            subprocess.CalledProcessError(128, "git push", stderr="Permission denied (publickey)."),
            subprocess.CompletedProcess("git push", 0),
        ]) as run:
            runtime._push_with_retries(REPO_ROOT, {})
        first, second, third = run.call_args_list
        self.assertEqual(first.args[0], ("git", "push", runtime.PUSH_REMOTE, "main"))
        self.assertIn("GIT_SSH_COMMAND", second.kwargs["env"])
        self.assertNotIn("GIT_SSH_COMMAND", first.kwargs["env"])
        self.assertEqual(first, third)

    def test_ssh_remote_refusal_is_not_retried(self):
        runtime = _load_publish_runtime()
        for message in ("ERROR: Permission to owner/repo.git denied to user.",
                        "! [remote rejected] main -> main (protected branch)"):
            with self.subTest(message=message), patch("time.sleep"), \
                    patch.object(runtime, "_run", side_effect=[
                        subprocess.TimeoutExpired("git push", 60),
                        subprocess.CompletedProcess("git push", 1, stderr=message),
                        subprocess.CompletedProcess("git push", 0),
                    ]) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    runtime._push_with_retries(REPO_ROOT, {})
                self.assertEqual(run.call_count, 2)

    def test_timeout_on_another_remote_never_redirects_to_github(self):
        runtime = _load_publish_runtime()
        with patch.object(runtime, "PUSH_REMOTE", "https://example.org/other/repo.git"), \
                patch("time.sleep"), patch.object(runtime, "_run", side_effect=[
                    subprocess.TimeoutExpired("git push", 60),
                    subprocess.CompletedProcess("git push", 0),
                ]) as run:
            runtime._push_with_retries(REPO_ROOT, {})
        self.assertEqual(run.call_args_list[0], run.call_args_list[1])

    def test_runtime_generates_and_commits_only_the_three_public_pages(self):
        self.assertTrue(PUBLISH_RUNTIME.is_file(), "缺少集中式 Python 发布入口")
        publish_runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "docs").mkdir()
            (repo / "quota_report.py").write_text(
                "from pathlib import Path\n"
                "import sys\n"
                "Path('report-args.txt').write_text('\\n'.join(sys.argv[1:]), encoding='utf-8')\n"
                "for name in ('index.html', 'history.html', 'subscriptions.html'):\n"
                "    (Path('docs') / name).write_text(name, encoding='utf-8')\n",
                encoding="utf-8",
            )
            unrelated = repo / "notes.txt"
            unrelated.write_text("before\n", encoding="utf-8")
            _git(repo, "init", "-q", "-b", "main")
            _git(repo, "config", "user.name", "Quota Test")
            _git(repo, "config", "user.email", "quota@example.invalid")
            _git(repo, "add", "--", "quota_report.py", "notes.txt")
            _git(repo, "commit", "-q", "-m", "initial")
            unrelated.write_text("after\n", encoding="utf-8")
            _git(repo, "add", "--", "notes.txt")

            committed = publish_runtime.publish(
                repo,
                push=False,
                now=dt.datetime(2026, 8, 21, 18, 30),
            )

            self.assertTrue(committed)
            changed = _git(
                repo, "show", "--pretty=format:", "--name-only", "HEAD",
            ).stdout.splitlines()
            self.assertEqual(changed, [
                "docs/history.html",
                "docs/index.html",
                "docs/subscriptions.html",
            ])
            self.assertEqual(
                _git(repo, "log", "-1", "--pretty=%s").stdout.strip(),
                "chore: 每日额度快照 2026-08-21_1830",
            )
            self.assertEqual(_git(repo, "rev-list", "--count", "HEAD").stdout.strip(), "2")
            self.assertEqual(
                _git(repo, "diff", "--cached", "--name-only").stdout.strip(),
                "notes.txt",
            )
            self.assertEqual(
                (repo / "report-args.txt").read_text(encoding="utf-8").splitlines(),
                [
                    "--log",
                    "--html",
                    "--public-html",
                    "docs/index.html",
                    "--retry-failures",
                    "2",
                    "--retry-delay",
                    "15",
                    "--max-unhealthy",
                    "1",
                ],
            )

    def test_push_retries_transient_failures_with_timeout_without_regenerating(self):
        publish_runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_publish_repo(repo)
            real_run = publish_runtime._run
            push_attempts = []

            def flaky_run(command, **kwargs):
                if command[:2] == ("git", "push"):
                    push_attempts.append((tuple(command), kwargs))
                    if len(push_attempts) == 1:
                        raise subprocess.CalledProcessError(1, command, stderr="SSL_ERROR_SYSCALL")
                    if len(push_attempts) == 2:
                        raise subprocess.TimeoutExpired(command, kwargs["timeout"])
                    return subprocess.CompletedProcess(command, 0)
                return real_run(command, **kwargs)

            with patch.object(publish_runtime, "_run", side_effect=flaky_run), \
                    patch("time.sleep") as sleep:
                committed = publish_runtime.publish(
                    repo,
                    push=True,
                    now=dt.datetime(2026, 8, 21, 18, 30),
                )

            self.assertTrue(committed)
            self.assertEqual(len(push_attempts), 3)
            self.assertEqual([item[1]["timeout"] for item in push_attempts], [60, 60, 60])
            self.assertEqual(sleep.call_args_list, [call(2), call(2)])
            self.assertEqual((repo / "report-count.txt").read_text(), "1")
            self.assertEqual(
                _git(repo, "log", "-1", "--pretty=%s").stdout.strip(),
                "chore: 每日额度快照 2026-08-21_1830",
            )

    def test_final_push_failure_raises_and_keeps_snapshot_commit(self):
        publish_runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_publish_repo(repo)
            real_run = publish_runtime._run
            push_attempts = []

            def timeout_every_push(command, **kwargs):
                if command[:2] == ("git", "push"):
                    push_attempts.append((tuple(command), kwargs))
                    raise subprocess.TimeoutExpired(command, kwargs["timeout"])
                return real_run(command, **kwargs)

            with patch.object(publish_runtime, "_run", side_effect=timeout_every_push), \
                    patch("time.sleep") as sleep:
                with self.assertRaises(subprocess.TimeoutExpired):
                    publish_runtime.publish(
                        repo,
                        push=True,
                        now=dt.datetime(2026, 8, 21, 18, 30),
                    )

            self.assertEqual(len(push_attempts), 3)
            self.assertEqual(sleep.call_args_list, [call(2), call(2)])
            self.assertEqual((repo / "report-count.txt").read_text(), "1")
            self.assertEqual(
                _git(repo, "log", "-1", "--pretty=%s").stdout.strip(),
                "chore: 每日额度快照 2026-08-21_1830",
            )
            self.assertEqual(_git(repo, "rev-list", "--count", "HEAD").stdout.strip(), "2")
            self.assertEqual(_git(repo, "diff", "--cached", "--name-only").stdout, "")
            self.assertEqual(
                _git(repo, "status", "--porcelain").stdout.strip(),
                "?? report-count.txt",
            )

    def test_unchanged_pages_still_push_existing_commit_when_enabled(self):
        publish_runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_publish_repo(repo)
            pending_head = _add_pending_snapshot(repo)
            real_run = publish_runtime._run
            push_attempts = []

            def record_push(command, **kwargs):
                if command[:2] == ("git", "push"):
                    push_attempts.append((tuple(command), kwargs))
                    return subprocess.CompletedProcess(command, 0)
                return real_run(command, **kwargs)

            with patch.object(publish_runtime, "PUSH_REMOTE", "temporary-remote"), \
                    patch.object(publish_runtime, "_run", side_effect=record_push):
                committed = publish_runtime.publish(repo, push=True)

            self.assertFalse(committed)
            self.assertEqual(_git(repo, "rev-parse", "HEAD").stdout.strip(), pending_head)
            self.assertEqual(len(push_attempts), 1)
            self.assertEqual(
                push_attempts[0][0],
                ("git", "push", "temporary-remote", "main"),
            )
            self.assertNotIn("--force", push_attempts[0][0])
            self.assertEqual((repo / "report-count.txt").read_text(), "1")

    def test_unchanged_pages_with_push_disabled_do_not_attempt_push(self):
        publish_runtime = _load_publish_runtime()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_publish_repo(repo)
            pending_head = _add_pending_snapshot(repo)
            real_run = publish_runtime._run
            push_attempts = []

            def record_push(command, **kwargs):
                if command[:2] == ("git", "push"):
                    push_attempts.append(tuple(command))
                return real_run(command, **kwargs)

            with patch.object(publish_runtime, "_run", side_effect=record_push):
                committed = publish_runtime.publish(repo, push=False)

            self.assertFalse(committed)
            self.assertEqual(push_attempts, [])
            self.assertEqual(_git(repo, "rev-parse", "HEAD").stdout.strip(), pending_head)
            self.assertEqual((repo / "report-count.txt").read_text(), "1")

    def test_runtime_smoke_mode_is_read_only_and_returns_pass_marker(self):
        self.assertTrue(PUBLISH_RUNTIME.is_file(), "缺少集中式 Python 发布入口")
        before = subprocess.run(
            ["git", "status", "--porcelain=v1"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        env = os.environ.copy()
        env["QUOTA_PUBLISH_SMOKE_TEST"] = "1"

        result = subprocess.run(
            [sys.executable, str(PUBLISH_RUNTIME)],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )

        after = subprocess.run(
            ["git", "status", "--porcelain=v1"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "INSTALL_RUNTIME_PASS")
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
