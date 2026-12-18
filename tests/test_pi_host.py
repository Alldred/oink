"""Host tests: weather reuse, PNG rendering, and the LAN image server."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pi_host import (  # noqa: E402
    HostConfig,
    cache_is_current,
    generate_once,
    load_config,
    make_server,
    resolve_weather,
)
from weather import build_fixture, save_weather_cache  # noqa: E402

LONDON = ZoneInfo("Europe/London")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class WeatherReuseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "weather-cache.json"
        save_weather_cache(self.cache, build_fixture("calm"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _age(self, modified: datetime, now: datetime, max_age_s: float) -> bool:
        ts = modified.timestamp()
        os.utime(self.cache, (ts, ts))
        return cache_is_current(
            self.cache,
            max_age_s=max_age_s,
            now=now.timestamp(),
            timezone="Europe/London",
        )

    def test_fresh_same_day_cache_is_current(self) -> None:
        now = datetime(2026, 6, 2, 12, 0, tzinfo=LONDON)
        modified = datetime(2026, 6, 2, 11, 50, tzinfo=LONDON)
        self.assertTrue(self._age(modified, now, 900))

    def test_expired_cache_is_refetched(self) -> None:
        now = datetime(2026, 6, 2, 12, 0, tzinfo=LONDON)
        modified = datetime(2026, 6, 2, 11, 0, tzinfo=LONDON)
        self.assertFalse(self._age(modified, now, 900))

    def test_previous_local_day_is_refetched_inside_the_age_window(self) -> None:
        now = datetime(2026, 6, 2, 0, 10, tzinfo=LONDON)
        modified = datetime(2026, 6, 1, 23, 50, tzinfo=LONDON)
        self.assertFalse(self._age(modified, now, 3600))

    def test_missing_cache_is_not_current(self) -> None:
        missing = Path(self.tmp.name) / "missing.json"
        self.assertFalse(
            cache_is_current(missing, max_age_s=900, now=time.time(), timezone="Europe/London")
        )

    def test_resolve_skips_fetch_when_cache_is_current(self) -> None:
        now = datetime(2026, 6, 2, 12, 0, tzinfo=LONDON)
        modified = datetime(2026, 6, 2, 11, 55, tzinfo=LONDON)
        os.utime(self.cache, (modified.timestamp(), modified.timestamp()))

        def fetch(**_kwargs: object) -> tuple[object, bool]:
            raise AssertionError("weather fetch was not expected")

        weather, stale, label = resolve_weather(
            self.cache,
            timezone="Europe/London",
            max_age_s=900,
            now=now.timestamp(),
            fetch=fetch,  # type: ignore[arg-type]
        )
        self.assertEqual(weather.location, "Thornbury")
        self.assertFalse(stale)
        self.assertEqual(label, "cached weather")

    def test_resolve_fetches_when_cache_expired(self) -> None:
        now = datetime(2026, 6, 2, 12, 0, tzinfo=LONDON)
        modified = datetime(2026, 6, 2, 10, 0, tzinfo=LONDON)
        os.utime(self.cache, (modified.timestamp(), modified.timestamp()))
        calls: list[str] = []

        def fetch(*, cache_path: Path, timezone: str) -> tuple[object, bool]:
            calls.append(timezone)
            return build_fixture("mixed"), False

        _weather, stale, label = resolve_weather(
            self.cache,
            timezone="Europe/London",
            max_age_s=900,
            now=now.timestamp(),
            fetch=fetch,  # type: ignore[arg-type]
        )
        self.assertEqual(calls, ["Europe/London"])
        self.assertFalse(stale)
        self.assertEqual(label, "fresh weather")

    def test_unreadable_cache_falls_through_to_fetch(self) -> None:
        self.cache.write_text("not json", encoding="utf-8")
        now = time.time()
        os.utime(self.cache, (now, now))

        def fetch(*, cache_path: Path, timezone: str) -> tuple[object, bool]:
            return build_fixture("calm"), True

        with self.assertLogs("weather.client", level="WARNING"):
            _weather, stale, label = resolve_weather(
                self.cache,
                timezone="Europe/London",
                max_age_s=900,
                now=now,
                fetch=fetch,  # type: ignore[arg-type]
            )
        self.assertTrue(stale)
        self.assertEqual(label, "stale weather cache")

    def test_failed_fetch_waits_for_the_weather_interval(self) -> None:
        now = datetime(2026, 6, 2, 12, 0, tzinfo=LONDON).timestamp()
        modified = datetime(2026, 6, 2, 10, 0, tzinfo=LONDON).timestamp()
        os.utime(self.cache, (modified, modified))
        calls: list[int] = []

        def fetch(*, cache_path: Path, timezone: str) -> tuple[object, bool]:
            calls.append(1)
            return build_fixture("calm"), True

        resolve_weather(
            self.cache,
            timezone="Europe/London",
            max_age_s=900,
            now=now,
            fetch=fetch,  # type: ignore[arg-type]
        )
        resolve_weather(
            self.cache,
            timezone="Europe/London",
            max_age_s=900,
            now=now + 60,
            fetch=fetch,  # type: ignore[arg-type]
        )
        self.assertEqual(calls, [1])
        resolve_weather(
            self.cache,
            timezone="Europe/London",
            max_age_s=900,
            now=now + 901,
            fetch=fetch,  # type: ignore[arg-type]
        )
        self.assertEqual(calls, [1, 1])


class RenderTests(unittest.TestCase):
    def test_generate_writes_kindle_png_from_cache_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "weather-cache.json"
            output = root / "dashboard.png"
            save_weather_cache(cache, build_fixture("calm"))
            config = HostConfig(
                host="127.0.0.1",
                port=8790,
                timezone="Europe/London",
                generate_seconds=60,
                weather_seconds=900,
                output=output,
                weather_cache=cache,
                fonts_dir=ROOT / "fonts",
                assets_dir=ROOT / "assets",
            )

            def fetch(**_kwargs: object) -> tuple[object, bool]:
                raise AssertionError("weather fetch was not expected")

            self.assertTrue(generate_once(config, fetch=fetch))  # type: ignore[arg-type]
            data = output.read_bytes()
            self.assertTrue(data.startswith(PNG_MAGIC))
            self.assertEqual(data[16:24], b"\x00\x00\x02\x58\x00\x00\x03\x20")

    def test_generate_keeps_going_when_weather_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "dashboard.png"
            config = HostConfig(
                host="127.0.0.1",
                port=8790,
                timezone="Europe/London",
                generate_seconds=60,
                weather_seconds=900,
                output=output,
                weather_cache=root / "missing-cache.json",
                fonts_dir=ROOT / "fonts",
                assets_dir=ROOT / "assets",
            )

            def fetch(**_kwargs: object) -> tuple[object, bool]:
                raise RuntimeError("offline")

            with self.assertLogs("oink.pi", level="ERROR"):
                self.assertFalse(generate_once(config, fetch=fetch))  # type: ignore[arg-type]
            self.assertFalse(output.exists())


class ServerTests(unittest.TestCase):
    def test_serves_png_and_rejects_other_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "dashboard.png"
            png.write_bytes(PNG_MAGIC + b"rest-of-file")
            server = make_server("127.0.0.1", 0, png)
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.1},
                daemon=True,
            )
            thread.start()
            port = server.server_address[1]
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/dashboard.png?t=1",
                    timeout=2,
                ) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(response.read(), png.read_bytes())
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                    self.assertEqual(response.read(), b"ok\n")
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/other", timeout=2)
                self.assertEqual(caught.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_missing_png_is_unavailable(self) -> None:
        png = Path(tempfile.gettempdir()) / "oink-missing-dashboard.png"
        server = make_server("127.0.0.1", 0, png)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            daemon=True,
        )
        thread.start()
        port = server.server_address[1]
        try:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/dashboard.png", timeout=2)
            self.assertEqual(caught.exception.code, 503)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class ConfigTests(unittest.TestCase):
    def test_rejects_a_zero_port_and_a_too_fast_redraw(self) -> None:
        with self.assertRaises(ValueError):
            load_config(["--port", "0"])
        with self.assertRaises(ValueError):
            load_config(["--generate-seconds", "1"])
        with self.assertRaises(ValueError):
            load_config(["--weather-seconds", "30"])


if __name__ == "__main__":
    unittest.main()
