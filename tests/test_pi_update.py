"""Git fast-forward updates restart Oink and leave a bad remote unmerged."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pi_update import UpdateError, systemctl_argv, update, valid_service  # noqa: E402


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "checkout"
        self.root.mkdir()
        git(self.root, "init", "-b", "main")
        self.identity(self.root)
        (self.root / "src").mkdir()
        (self.root / "src" / "pi_host.py").write_text("# oink\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_smoke.py").write_text(
            "import unittest\n"
            "class Smoke(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        pass\n",
            encoding="utf-8",
        )
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "initial")
        remote = base / "remote.git"
        git(base, "clone", "--bare", str(self.root), str(remote))
        git(self.root, "remote", "add", "origin", str(remote))
        self.writer = base / "writer"
        git(base, "clone", "--branch", "main", str(remote), str(self.writer))
        self.identity(self.writer)

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def identity(root: Path) -> None:
        git(root, "config", "user.name", "Test")
        git(root, "config", "user.email", "test@example.invalid")

    def push(self, name: str, content: str) -> None:
        path = self.writer / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        git(self.writer, "add", "-f", name)
        git(self.writer, "commit", "-m", "change")
        git(self.writer, "push", "origin", "main")

    @patch("pi_update.restart")
    @patch("pi_update.service_pid", return_value=123)
    def test_fast_forward_and_restart(self, _pid: object, restart: object) -> None:
        self.push("new.txt", "new")
        self.assertTrue(update(self.root, "main", "oink@stuart.service"))
        self.assertEqual((self.root / "new.txt").read_text(encoding="utf-8"), "new")
        restart.assert_called_once_with("oink@stuart.service")  # type: ignore[attr-defined]
        self.assertFalse(update(self.root, "main", "oink@stuart.service"))

    def test_rejects_another_projects_service_name(self) -> None:
        with self.assertRaises(UpdateError):
            update(self.root, "main", "foxy@stuart.service")

    def test_accepts_user_and_system_service_names(self) -> None:
        self.assertTrue(valid_service("oink.service"))
        self.assertTrue(valid_service("oink@stuart.service"))
        self.assertFalse(valid_service("foxy.service"))
        self.assertEqual(systemctl_argv("oink.service"), ["systemctl", "--user"])
        self.assertEqual(systemctl_argv("oink@stuart.service"), ["systemctl"])

    def test_dirty_checkout_and_private_files_are_rejected(self) -> None:
        (self.root / "src" / "pi_host.py").write_text("changed\n", encoding="utf-8")
        with self.assertRaises(UpdateError):
            update(self.root, "main", "oink@stuart.service")
        git(self.root, "restore", "src/pi_host.py")
        self.push(".env", "secret")
        with self.assertRaises(UpdateError):
            update(self.root, "main", "oink@stuart.service")
        self.assertFalse((self.root / ".env").exists())

    def test_tracked_runtime_directory_is_rejected(self) -> None:
        self.push("run/dashboard.png", "png")
        with self.assertRaises(UpdateError):
            update(self.root, "main", "oink@stuart.service")
        self.assertFalse((self.root / "run" / "dashboard.png").exists())

    def test_failing_tests_leave_checkout_unchanged(self) -> None:
        self.push(
            "tests/test_fail.py",
            "import unittest\n"
            "class Failure(unittest.TestCase):\n"
            "    def test_fail(self):\n"
            "        self.fail()\n",
        )
        before = git(self.root, "rev-parse", "HEAD")
        with self.assertRaises(UpdateError):
            update(self.root, "main", "oink@stuart.service")
        self.assertEqual(before, git(self.root, "rev-parse", "HEAD"))

    @patch("pi_update.restart")
    @patch("pi_update.service_pid", return_value=123)
    def test_pending_restart_when_merge_already_applied(self, _pid: object, restart: object) -> None:
        git_dir = Path(git(self.root, "rev-parse", "--absolute-git-dir"))
        head = git(self.root, "rev-parse", "HEAD")
        (git_dir / "oink-restart-pending").write_text(head, encoding="utf-8")
        self.assertFalse(update(self.root, "main", "oink@stuart.service"))
        restart.assert_called_once_with("oink@stuart.service")  # type: ignore[attr-defined]
        self.assertFalse((git_dir / "oink-restart-pending").exists())


if __name__ == "__main__":
    unittest.main()
