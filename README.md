# Oink

Full-screen e-ink dashboard for a jailbroken Kindle. GitHub Actions generates a PNG, publishes it to GitHub Pages, and a KUAL extension downloads and paints it with `eips`.
Vibecoded.

Target: Kindle Basic 7th gen (WP63GW), 600×800, firmware 5.12.x, KUAL required.

## Generate locally

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python src/generate_dashboard.py
```

Writes `public/dashboard.png` with today's date and Thornbury weather (Open-Meteo). Optional: `--timezone Europe/London`.

Stress-test with synthetic data (no network):

```sh
python src/generate_dashboard.py --test
python src/generate_dashboard.py --test calm
python src/generate_dashboard.py --test mixed
python src/generate_dashboard.py --tests detail
```

Fixtures: `stress` (UV 11, late heavy rain), `calm`, `mixed`. Writes `public/dashboard-<fixture>.png` by default.

`detail` uses the stress fixture and writes a frame every 15 minutes from 00:00–23:45 into `public/dashboard-detail/` (96 PNGs) so you can scrub the now-marker across the day.

## Publish

1. Push to GitHub.
2. **Settings → Pages → Source: GitHub Actions**.
3. Deploy the Cloudflare scheduler in [`cloudflare-scheduler/`](cloudflare-scheduler/) so builds run on a reliable ~15-minute cron (GitHub’s own `schedule` trigger is best-effort and often skips). Or run **Build and publish dashboard** manually via Actions → **Run workflow**.
4. Image URL: `https://YOUR_USER.github.io/oink/dashboard.png`

Full scheduler setup (token permissions, Wrangler, secrets, testing): [`cloudflare-scheduler/README.md`](cloudflare-scheduler/README.md).

## Raspberry Pi

A Pi on the home network can render the same PNG: about once a minute, reusing each weather fetch for 15 minutes. The Kindle still downloads that file. The service starts again after a power cut, and a timer fast-forwards `main` from GitHub and restarts Oink when the tests pass.

Setup: [`deploy/README-pi.md`](deploy/README-pi.md). Image URL: `http://<pi-lan-ip>:8790/dashboard.png`.

## Kindle

1. Copy `kindle/extensions/oink/` to the Kindle as `extensions/oink/`.
2. Set `DASHBOARD_URL` in `extensions/oink/config.sh`.
3. **KUAL → Oink → Start Oink**.

Brand artwork lives in [`assets/`](assets/) (`logo.png`, splash source). Regenerate the on-device splash with `python src/generate_splash.py`.

KUAL menu: Start / Refresh now / Stop. **While Oink is showing, briefly press the physical power button to exit and restore Home.** The new exit listener needs validation on the physical Kindle; see the installation and check steps in [`kindle/extensions/oink/README.md`](kindle/extensions/oink/README.md). Logs: `extensions/oink/logs/oink.log`.

Keep the Kindle on USB power for always-on use. Stop restores screensaver behaviour; uninstall by deleting `extensions/oink/`.

## Add a widget

Subclass `Widget` in `src/widgets/`, export it, place it in `build_default_layout()` in `src/layout.py`.

## Licence

MIT — see [`LICENSE`](LICENSE). Nunito (SIL OFL) and DejaVu fonts under `fonts/` keep their upstream licences.
