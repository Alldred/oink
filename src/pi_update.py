#!/usr/bin/env python3
"""Check a trusted Git remote, test a fast-forward, and restart Oink.

systemd Restart=always brings the service back after this sends SIGTERM.
A stop from systemctl stays stopped. The pending file records a merged
commit so a later run can restart if this process dies before the signal.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class UpdateError(Exception):
    pass


def command(args: list[str], cwd: Path, timeout: int = 120) -> str:
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=10",
            },
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"{args[0]} could not complete: {exc}") from exc
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise UpdateError(f"{args[0]} failed: {detail}")
    return result.stdout.strip()


def git(root: Path, *args: str) -> str:
    return command(["git", *args], root)


def valid_service(service: str) -> bool:
    """Accept the system instance ``oink@user.service`` and the user ``oink.service``."""
    return service == "oink.service" or re.fullmatch(r"oink@[a-zA-Z0-9_.-]+\.service", service) is not None


def systemctl_argv(service: str) -> list[str]:
    """User services live on the user bus; ``oink@user`` is a system unit."""
    if "@" in service:
        return ["systemctl"]
    return ["systemctl", "--user"]


def valid_branch(branch: str) -> bool:
    return re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_/-]*", branch) is not None and ".." not in branch


def service_pid(service: str) -> int:
    if not valid_service(service):
        raise UpdateError("Invalid Oink service name")
    pid = int(command([*systemctl_argv(service), "show", "-p", "MainPID", "--value", service], Path.cwd()))
    if pid <= 1:
        raise UpdateError(f"{service} is not running")
    return pid


def restart(service: str) -> None:
    pid = service_pid(service)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        raise UpdateError(f"Could not restart {service}: {exc}") from exc


def _is_private(path: str) -> bool:
    if path == ".env" or path.startswith(".env/"):
        return True
    return path in {"run", "data"} or path.startswith("run/") or path.startswith("data/")


def update(root: Path, branch: str, service: str) -> bool:
    if not valid_service(service):
        raise UpdateError("Invalid Oink service name")
    if not valid_branch(branch):
        raise UpdateError("Invalid branch name")
    if not (root / "src" / "pi_host.py").is_file():
        raise UpdateError(f"{root} is not an Oink checkout")

    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir"))
    with (git_dir / "oink-update.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UpdateError("Another update is running") from exc
        if git(root, "symbolic-ref", "--short", "HEAD") != branch:
            raise UpdateError("Checkout is on a different branch")
        if git(root, "status", "--porcelain", "--untracked-files=no"):
            raise UpdateError("Tracked files have local changes; update skipped")

        ref = f"refs/remotes/origin/{branch}"
        git(root, "fetch", "origin", f"+refs/heads/{branch}:{ref}")
        current = git(root, "rev-parse", "HEAD")
        target = git(root, "rev-parse", ref)
        pending = git_dir / "oink-restart-pending"
        if pending.exists() and pending.read_text().strip() == current:
            restart(service)
            pending.unlink()
        if current == target:
            return False

        git(root, "merge-base", "--is-ancestor", current, target)
        paths = git(root, "ls-tree", "-r", "--name-only", target).splitlines()
        if any(_is_private(path) for path in paths):
            raise UpdateError("Remote commit tracks private configuration or runtime files")

        with tempfile.TemporaryDirectory(prefix="oink-update-") as tmp:
            checkout = Path(tmp) / "checkout"
            git(root, "worktree", "add", "--detach", str(checkout), target)
            try:
                command(
                    [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                    checkout,
                    timeout=300,
                )
            finally:
                git(root, "worktree", "remove", "--force", str(checkout))

        if git(root, "rev-parse", "HEAD") != current or git(root, "status", "--porcelain", "--untracked-files=no"):
            raise UpdateError("Checkout changed during testing; update skipped")
        service_pid(service)
        # Write the marker before merging so a crash after the fast-forward
        # still restarts on the next timer run.
        pending.write_text(target)
        git(root, "merge", "--ff-only", target)
        restart(service)
        pending.unlink()
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default="main")
    parser.add_argument("--service", required=True)
    args = parser.parse_args()
    try:
        changed = update(ROOT, args.branch, args.service)
    except (UpdateError, OSError, ValueError) as exc:
        raise SystemExit(f"Oink update failed: {exc}") from exc
    print("Updated Oink and requested restart." if changed else "Oink is up to date.")


if __name__ == "__main__":
    main()
