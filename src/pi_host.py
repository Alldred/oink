#!/usr/bin/env python3
"""Render the Oink dashboard on a Raspberry Pi and serve the PNG.

The Kindle keeps downloading a 600×800 PNG and painting it with eips.
This process redraws that file on a short interval and reuses a weather
cache so Open-Meteo is contacted much less often than the image changes.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from layout import build_default_layout
from renderer import DEFAULT_TIMEZONE, Renderer, configure_logging
from weather import WeatherData, fetch_weather_resilient, load_weather_cache

logger = logging.getLogger("oink.pi")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 5_000_000
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8790
DEFAULT_GENERATE_SECONDS = 60
DEFAULT_WEATHER_SECONDS = 15 * 60

WeatherFetch = Callable[..., tuple[WeatherData, bool]]


class HostConfig:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        timezone: str,
        generate_seconds: int,
        weather_seconds: int,
        output: Path,
        weather_cache: Path,
        fonts_dir: Path,
        assets_dir: Path,
        verbose: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.timezone = timezone
        self.generate_seconds = generate_seconds
        self.weather_seconds = weather_seconds
        self.output = output
        self.weather_cache = weather_cache
        self.fonts_dir = fonts_dir
        self.assets_dir = assets_dir
        self.verbose = verbose


class DashboardServer(ThreadingHTTPServer):
    address_family = socket.AF_INET
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False


def cache_is_current(path: Path, *, max_age_s: float, now: float, timezone: str) -> bool:
    """True when a cache file is young enough and still from this local day."""
    try:
        modified = path.stat().st_mtime
    except OSError:
        return False
    if now < modified or now - modified >= max_age_s:
        return False
    tz = ZoneInfo(timezone)
    cached_day = datetime.fromtimestamp(modified, tz).date()
    return cached_day == datetime.fromtimestamp(now, tz).date()


def _stale_flag(cache_path: Path) -> Path:
    return cache_path.with_name(cache_path.name + ".stale")


def resolve_weather(
    cache_path: Path,
    *,
    timezone: str,
    max_age_s: float,
    now: float | None = None,
    fetch: WeatherFetch = fetch_weather_resilient,
) -> tuple[WeatherData, bool, str]:
    """Return weather, whether it is a failed-fetch fallback, and a short label.

    A live fetch that falls back to the cache is remembered for ``max_age_s``,
    so the next redraws reuse it instead of calling Open-Meteo again.
    """
    moment = time.time() if now is None else now
    flag = _stale_flag(cache_path)
    if cache_is_current(cache_path, max_age_s=max_age_s, now=moment, timezone=timezone):
        cached = load_weather_cache(cache_path)
        if cached is not None:
            if flag.is_file():
                return cached, True, "stale weather cache"
            return cached, False, "cached weather"
    weather, stale = fetch(cache_path=cache_path, timezone=timezone)
    if stale:
        try:
            os.utime(cache_path, (moment, moment))
            flag.write_text("1\n", encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not record a failed weather fetch: %s", exc)
    else:
        flag.unlink(missing_ok=True)
    label = "stale weather cache" if stale else "fresh weather"
    return weather, stale, label


def generate_once(config: HostConfig, *, fetch: WeatherFetch = fetch_weather_resilient) -> bool:
    """Draw one dashboard. Keep the previous PNG when this attempt fails."""
    try:
        weather, stale, label = resolve_weather(
            config.weather_cache,
            timezone=config.timezone,
            max_age_s=config.weather_seconds,
            fetch=fetch,
        )
        renderer = Renderer(
            build_default_layout(),
            fonts_dir=config.fonts_dir,
            assets_dir=config.assets_dir,
            timezone=config.timezone,
        )
        # The animal and whimsy line are seeded by the date and hour.
        # Leave them stable so a one-minute redraw only moves the clock.
        renderer.save(
            config.output,
            weather=weather,
            weather_stale=stale,
            weather_cache_path=config.weather_cache,
            random_animal=False,
        )
    except Exception:
        logger.exception("Dashboard generation failed")
        return False
    logger.info("Dashboard updated (%s)", label)
    return True


def make_handler(png_path: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def setup(self) -> None:
            super().setup()
            self.request.settimeout(30)

        def do_GET(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if path == "/dashboard.png":
                self._send_png()
                return
            if path in ("/", "/health"):
                self._send(200, b"ok\n", "text/plain; charset=utf-8")
                return
            self.send_error(404)

        def _send_png(self) -> None:
            try:
                data = png_path.read_bytes()
            except OSError:
                data = b""
            if not data.startswith(PNG_MAGIC) or len(data) > MAX_PNG_BYTES:
                self.send_error(503, "Dashboard not ready")
                return
            self._send(200, data, "image/png")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return

        def log_message(self, fmt: str, *args: object) -> None:
            logger.debug("HTTP " + fmt, *args)

    return Handler


def make_server(host: str, port: int, png_path: Path) -> DashboardServer:
    return DashboardServer((host, port), make_handler(png_path))


def lan_ipv4() -> str | None:
    """Best-effort address on the default route, skipping loopback and Tailscale."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            ip = sock.getsockname()[0]
    except OSError:
        return None
    if ip.startswith("127.") or _is_tailscale(ip):
        return None
    return ip


def _is_tailscale(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        first, second = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return first == 100 and 64 <= second <= 127


def run(config: HostConfig, stop: threading.Event, *, fetch: WeatherFetch = fetch_weather_resilient) -> None:
    font = config.fonts_dir / "Nunito-Regular.ttf"
    if not font.is_file():
        raise SystemExit(f"error: bundled font not found at {font}")

    generate_once(config, fetch=fetch)
    try:
        server = make_server(config.host, config.port, config.output)
    except OSError as exc:
        raise SystemExit(f"error: could not listen on {config.host}:{config.port}: {exc}") from exc

    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.5},
        name="oink-http",
        daemon=True,
    )
    thread.start()
    logger.info("Listening on %s:%s", config.host, config.port)
    ip = lan_ipv4()
    if ip:
        logger.info("Kindle URL http://%s:%s/dashboard.png", ip, config.port)
    else:
        logger.info(
            "Set the Kindle URL to http://<pi-lan-ip>:%s/dashboard.png",
            config.port,
        )
    try:
        while not stop.wait(config.generate_seconds):
            generate_once(config, fetch=fetch)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def load_config(argv: list[str] | None = None) -> HostConfig:
    parser = argparse.ArgumentParser(
        description="Render the Oink dashboard and serve dashboard.png on the LAN.",
    )
    parser.add_argument("--host", default=os.environ.get("OINK_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=_env_int("OINK_PORT", DEFAULT_PORT))
    parser.add_argument(
        "--timezone",
        default=os.environ.get("OINK_TIMEZONE", DEFAULT_TIMEZONE),
    )
    parser.add_argument(
        "--generate-seconds",
        type=int,
        default=_env_int("OINK_GENERATE_SECONDS", DEFAULT_GENERATE_SECONDS),
    )
    parser.add_argument(
        "--weather-seconds",
        type=int,
        default=_env_int("OINK_WEATHER_SECONDS", DEFAULT_WEATHER_SECONDS),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(os.environ.get("OINK_OUTPUT", str(ROOT_DIR / "run" / "dashboard.png"))),
    )
    parser.add_argument(
        "--weather-cache",
        type=Path,
        default=Path(os.environ.get("OINK_WEATHER_CACHE", str(ROOT_DIR / "run" / "weather-cache.json"))),
    )
    parser.add_argument(
        "--fonts-dir",
        type=Path,
        default=Path(os.environ.get("OINK_FONTS_DIR", str(ROOT_DIR / "fonts"))),
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        default=_env_flag("OINK_VERBOSE"),
    )
    args = parser.parse_args(argv)
    _check_range("port", args.port, 1, 65535)
    _check_range("generate interval", args.generate_seconds, 5, 86_400)
    _check_range("weather interval", args.weather_seconds, 60, 86_400)
    try:
        ZoneInfo(args.timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone {args.timezone}") from exc
    return HostConfig(
        host=args.host,
        port=args.port,
        timezone=args.timezone,
        generate_seconds=args.generate_seconds,
        weather_seconds=args.weather_seconds,
        output=args.output,
        weather_cache=args.weather_cache,
        fonts_dir=args.fonts_dir,
        assets_dir=ROOT_DIR / "assets",
        verbose=args.verbose,
    )


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _check_range(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")


def main(argv: list[str] | None = None) -> int:
    try:
        config = load_config(argv)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    configure_logging(verbose=config.verbose)
    stop = threading.Event()

    def _stop(signum: int, _frame: object) -> None:
        logger.info("Stopping on signal %s", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run(config, stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
