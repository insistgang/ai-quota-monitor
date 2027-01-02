import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "cloud" / "sync-github-mirror.py"
SPEC = importlib.util.spec_from_file_location("sync_github_mirror", MODULE_PATH)
sync_mod = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(sync_mod)


def _page(stamp: str, title: str, *, extra: str = "") -> str:
    return (
        f'<!doctype html><html><head><meta name="quota-generated-at" content="{stamp}">'
        f"<title>{title}</title></head><body>{extra}</body></html>"
    )


def _write_release(data_dir: Path, release: str, stamp: str, *, corrupt: bool = False) -> None:
    mirror = data_dir / "pages" / release / "mirror"
    mirror.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "history.html", "subscriptions.html"):
        extra = "quotaRefresh" if (corrupt and name == "index.html") else f"{name}-{stamp}"
        (mirror / name).write_text(_page(stamp, name, extra=extra), encoding="utf-8")
    (data_dir / "state.json").write_text(
        json.dumps({"release": release, "published_at": stamp}),
        encoding="utf-8",
    )


class CloudMirrorSyncTests(unittest.TestCase):
    def _init_bare_remote(self, root: Path) -> Path:
        bare = root / "remote.git"
        seed = root / "seed"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
        subprocess.run(["git", "config", "user.name", "tester"], cwd=seed, check=True)
        subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=seed, check=True)
        (seed / "docs").mkdir()
        (seed / "README.md").write_text("# test\n", encoding="utf-8")
        for name in ("index.html", "history.html", "subscriptions.html"):
            (seed / "docs" / name).write_text(_page("2027-01-01 08:30:00", name), encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=seed, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=seed, check=True)
        subprocess.run(["git", "push", "-q", str(bare), "main"], cwd=seed, check=True)
        return bare

    def test_sync_pushes_docs_only_and_skips_same_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare = self._init_bare_remote(root)
            data = root / "data"
            state = root / "state"
            rel1 = "a" * 32
            stamp1 = "2027-01-02 22:05:00"
            _write_release(data, rel1, stamp1)

            first = sync_mod.sync_mirror(data_dir=data, state_dir=state, remote_override=str(bare))
            self.assertTrue(first.startswith(f"pushed {stamp1} "), first)
            self.assertEqual((state / "last-release").read_text(encoding="utf-8").strip(), rel1)

            # Same release is a fast no-op
            second = sync_mod.sync_mirror(data_dir=data, state_dir=state, remote_override=str(bare))
            self.assertEqual(second, f"unchanged {rel1}")

            # Verify commit message and files on bare remote
            log = subprocess.check_output(
                ["git", "--git-dir", str(bare), "log", "-n", "1", "--stat", "main"],
                text=True,
            )
            self.assertIn("chore: 每日额度快照 2027-01-02_2205", log)
            self.assertIn("docs/index.html", log)
            self.assertIn("docs/history.html", log)
            self.assertIn("docs/subscriptions.html", log)

            # New release with identical content does not create empty commit
            rel2 = "b" * 32
            _write_release(data, rel2, stamp1)
            third = sync_mod.sync_mirror(data_dir=data, state_dir=state, remote_override=str(bare))
            self.assertEqual(third, f"already-synced {stamp1} {rel2}")

    def test_rejects_mirror_page_with_refresh_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            _write_release(data, "c" * 32, "2027-01-02 22:05:00", corrupt=True)
            with self.assertRaises(ValueError):
                sync_mod.read_validated_mirror(data)


if __name__ == "__main__":
    unittest.main()
