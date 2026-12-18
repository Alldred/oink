"""Exercise the real shell lifecycle with simulated Kindle commands/input.

Run: python3 -m unittest discover -s kindle/tests -v
No Kindle services or network connections are used.
"""

import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]


class KindleExitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="oink-exit-")
        self.root = Path(self.temp.name)
        self.app = self.root / "oink"
        shutil.copytree(ROOT / "kindle/extensions/oink", self.app,
                        ignore=shutil.ignore_patterns("cache", "logs", "*.pid"))
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.trace = self.root / "trace"
        self.fifo = self.root / "power-input"
        os.mkfifo(self.fifo)
        # Keep the simulated input stream open between individual events.
        self.input_fd = os.open(self.fifo, os.O_RDWR | os.O_NONBLOCK)
        self.process = None
        self.env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin",
                        TEST_ROOT=str(self.root), TRACE=str(self.trace),
                        DOWNLOAD_MODE="hang", FIXTURE_PNG=str(ROOT / "public/dashboard.png"))
        self.command("sleep", 'exec /bin/sleep 0.03')
        for command in ("start", "stop", "lipc-set-prop", "eips"):
            self.command(command, f'echo "{command} $*" >> "$TRACE"')
        self.command("lipc-get-prop", 'echo CONNECTED')
        self.command("wget", '''
echo $$ > "$TEST_ROOT/network.pid"
echo download >> "$TRACE"
case "$DOWNLOAD_MODE" in
    hang) exec /bin/sleep 60 ;;
    fail) exit 1 ;;
esac
while [ "$#" -gt 0 ]; do
    if [ "$1" = -O ]; then cp "$FIXTURE_PNG" "$2"; exit; fi
    shift
done
exit 1
''')
        self.configure()

    def command(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def configure(self, device=None):
        (self.app / "config.sh").write_text(f'''
DASHBOARD_URL="https://example.invalid/dashboard.png"
REFRESH_SECONDS=999999
REPAINT_SECONDS=60
FULL_REFRESH_EVERY=12
STOP_FRAMEWORK=1
QUIT_ON_USB=0
CLOCK_OVERLAY=0
POWER_BUTTON_DEVICE="{self.fifo if device is None else device}"
''')

    def tearDown(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=2)
        os.close(self.input_fd)
        self.temp.cleanup()

    def wait_for(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail(f"Timed out. Trace: {self.trace_text()}\nLog: {self.log_text()}")

    def trace_text(self):
        return self.trace.read_text() if self.trace.exists() else ""

    def log_text(self):
        path = self.app / "logs/oink.log"
        return path.read_text() if path.exists() else ""

    def launch(self):
        self.process = subprocess.Popen(["/bin/sh", str(self.app / "start.sh"), "--daemon"],
                                        env=self.env, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True)

    def running_download(self):
        self.launch()
        self.wait_for(lambda: "download" in self.trace_text())

    def send_event(self, event_type=1, code=116, value=1):
        os.write(self.input_fd, struct.pack("<IIHHi", 1, 0, event_type, code, value))

    def assert_restored(self):
        self.process.wait(timeout=4)
        trace = self.trace_text()
        self.assertIn("stop framework", trace)
        self.assertIn("start framework", trace)
        self.assertIn("com.lab126.powerd preventScreenSaver 0", trace)
        self.assertIn("app://com.lab126.booklet.home", trace)
        self.assertFalse((self.app / "oink.pid").exists())
        self.assertFalse((self.app / "cache/ui_suspended").exists())
        self.assertFalse(list((self.app / "cache").glob("power-button.*")))
        # The blocking downloader must be reaped, rather than orphaned.
        network_pid = int((self.root / "network.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(network_pid, 0)

    def test_short_power_press_exits_during_blocked_download(self):
        self.running_download()
        self.send_event()
        self.assert_restored()
        self.assertIn("Self-stop: power button", self.log_text())

    def test_release_repeat_sync_and_other_keys_do_not_exit(self):
        self.running_download()
        for event in ((1, 116, 0), (1, 116, 2), (0, 0, 0), (1, 102, 1)):
            self.send_event(*event)
        time.sleep(0.15)
        self.assertIsNone(self.process.poll())
        self.send_event()
        self.assert_restored()

    def test_term_restores_home_and_reaps_blocking_children(self):
        self.running_download()
        ready = next((self.app / "cache").glob("power-button.*.ready"))
        listener_pid = int(ready.read_text())
        self.process.terminate()
        self.assert_restored()
        with self.assertRaises(ProcessLookupError):
            os.kill(listener_pid, 0)

    def test_missing_button_leaves_kindle_interface_running(self):
        self.configure(device=self.root / "missing")
        self.launch()
        self.assertEqual(self.process.wait(timeout=4), 1)
        self.assertNotIn("stop framework", self.trace_text())
        self.assertFalse((self.app / "oink.pid").exists())

    def test_unreadable_stream_at_startup_never_suspends_interface(self):
        empty_input = self.root / "empty-input"
        empty_input.touch()
        self.configure(device=empty_input)
        self.launch()
        self.process.wait(timeout=4)
        self.assertNotIn("stop framework", self.trace_text())
        self.assertFalse((self.app / "oink.pid").exists())

    def test_listener_failure_restores_home(self):
        self.running_download()
        # Truncated input simulates a device read failure.
        os.write(self.input_fd, b"bad")
        self.assert_restored()
        self.assertIn("power-button listener stopped", self.log_text())

    def test_terminated_listener_restores_home_during_download(self):
        self.running_download()
        ready = next((self.app / "cache").glob("power-button.*.ready"))
        os.kill(int(ready.read_text()), signal.SIGTERM)
        self.assert_restored()

    def test_killed_listener_restores_home_during_download(self):
        self.running_download()
        ready = next((self.app / "cache").glob("power-button.*.ready"))
        os.kill(int(ready.read_text()), signal.SIGKILL)
        self.assert_restored()

    def test_stop_file_is_handled_during_blocked_download(self):
        self.running_download()
        (self.app / "STOP").touch()
        self.assert_restored()
        self.assertIn("Self-stop: STOP file", self.log_text())

    def test_refresh_now_when_stopped_delegates_to_start(self):
        (self.app / "start.sh").write_text('#!/bin/sh\necho delegated >> "$TRACE"\n')
        subprocess.run(["/bin/sh", str(self.app / "update.sh")], env=self.env,
                       check=True, timeout=4)
        self.assertIn("delegated", self.trace_text())
        self.assertNotIn("stop framework", self.trace_text())

    def test_running_refresh_is_processed_by_daemon(self):
        self.env["DOWNLOAD_MODE"] = "ok"
        self.running_download()
        self.wait_for(lambda: "Initial download: new image" in self.log_text())
        subprocess.run(["/bin/sh", str(self.app / "update.sh")], env=self.env,
                       check=True, timeout=4)
        self.wait_for(lambda: self.trace_text().count("download\n") >= 2)
        self.assertFalse((self.app / "REFRESH").exists())
        self.send_event()
        self.assert_restored()

    def test_stop_script_uses_daemon_cleanup_once(self):
        self.running_download()
        subprocess.run(["/bin/sh", str(self.app / "stop.sh")], env=self.env,
                       check=True, timeout=4)
        self.assert_restored()
        self.assertEqual(self.trace_text().count("start framework\n"), 1)


if __name__ == "__main__":
    unittest.main()
