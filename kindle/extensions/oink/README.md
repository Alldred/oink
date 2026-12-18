# Oink KUAL extension

Kindle-side client for the Oink e-ink dashboard.

Target device: **Kindle Basic, 7th generation (WP63GW), firmware 5.12.2.2**, with a jailbreak and KUAL installed.

## Install

1. Connect the Kindle over USB.
2. Copy this entire `oink` folder to:

   ```text
   /mnt/us/extensions/oink/
   ```

   On the USB mount that usually appears as:

   ```text
   extensions/oink/
   ```

3. Edit `config.sh` and set the PNG URL. GitHub Pages:

   ```sh
   DASHBOARD_URL="https://YOUR_GITHUB_USERNAME.github.io/oink/dashboard.png"
   REFRESH_SECONDS=300
   ```

   Or the Raspberry Pi on the home network ([`deploy/README-pi.md`](../../../deploy/README-pi.md)). Use the Pi's LAN address:

   ```sh
   DASHBOARD_URL="http://192.168.1.50:8790/dashboard.png"
   REFRESH_SECONDS=60
   ```

4. Eject the Kindle safely.
5. Open **KUAL** → **Oink**.

## Menu

| Item | Action |
| --- | --- |
| **Start Oink** | Start the background refresh loop, keep the device awake, download + display |
| **Refresh now** | Ask the running loop to refresh, or start Oink if stopped |
| **Stop Oink** | Stop the loop, re-enable the screensaver, clear the painted image, return Home |

**To exit while the dashboard is showing, briefly press the physical power button once.** Oink stops downloading, restores the Kindle interface and returns Home. Allow a few seconds for Home to restart. No long press or reboot is needed by the new exit path. KUAL is unavailable while the Kindle interface is suspended, so its Stop menu is an alternative for use when accessible, rather than the main exit control.

**Start closes KUAL by design** (`exitmenu`). Before suspending the Kindle interface, Oink checks that its independent power-button listener is ready. If the listener cannot start, it leaves the interface running. If the listener later exits, Oink restores Home. If you only ever see Home, check `logs/oink.log` for an unavailable exit button or failed download.

Polls the PNG URL every **5 minutes** by default (`REFRESH_SECONDS`) so a delayed GitHub Actions publish does not leave a long gap. On the Pi host, set this to **60 seconds** so each redraw is picked up. After each paint, Oink overlays the device clock (`HH:MM`) top-right on the date-header line via `eips` text (`CLOCK_OVERLAY=1`, `CLOCK_ROW=1`). Column is auto-chosen for a small right-edge inset; set `CLOCK_COL` in `config.sh` to override. Interim re-paints redraw it too, so the clock stays visible and updates about once a minute.

To install this exit fix, stop the old version first. If it is already trapping you in the dashboard, reboot once, then connect USB. Copy all five scripts (`common.sh`, `start.sh`, `update.sh`, `stop.sh`, and the new `power-button.sh`) into `extensions/oink/`, preserving your existing `config.sh`. Eject safely, then use **KUAL → Oink → Start Oink**. The new code only takes effect after restarting Oink; copying files does not update an already running loop.

## Files

| Path | Purpose |
| --- | --- |
| `config.xml` / `menu.json` | KUAL extension metadata |
| `config.sh` | URL + refresh interval |
| `common.sh` | Shared helpers (download, validate, display, keep-awake) |
| `start.sh` | Background loop |
| `power-button.sh` | Independent physical-button exit listener |
| `update.sh` | Request a refresh, or start Oink |
| `stop.sh` | Clean shutdown |
| `cache/dashboard.png` | Last good image (created at runtime) |
| `logs/oink.log` | Runtime log (created at runtime) |
| `oink.pid` | Daemon PID file (created at runtime) |

## How the image is displayed

Oink paints the PNG with the stock Kindle utility **`eips`**:

```sh
eips -g /mnt/us/extensions/oink/cache/dashboard.png
eips -f -g /mnt/us/extensions/oink/cache/dashboard.png   # full refresh
```

This is documented on the [MobileRead Eips wiki](https://wiki.mobileread.com/wiki/Eips) and is the standard approach used by other Kindle dashboard projects on firmware 5.x.

**Oink does not open the web browser.** The Kindle downloads a PNG over Wi-Fi and paints it directly to the framebuffer.

### Verified vs assumed commands

See comments at the top of `common.sh`. In short:

- **Verified:** `eips -g`, `eips -f -g`, `eips -c`, `lipc-set-prop com.lab126.powerd preventScreenSaver`
- **Assumed on this device:** `wget` on `PATH`, optional `appmgrd` home booklet launch on Stop
- **Needs physical-device validation:** short-press exit. The listener discovers the Wario `max77696-onkey` input device and reads 16-byte, little-endian Linux input events (`KEY_POWER`, press value `1`). It does not exclusively grab the device or use screensaver events, which the keep-awake setting suppresses. The approach follows [KOReader's direct Linux input handling](https://github.com/koreader/koreader-base/blob/master/input/input.c). An explicit `POWER_BUTTON_DEVICE` path in `config.sh` can override discovery if needed.

Confirm framebuffer size once over SSH:

```sh
eips -i
```

You should see a 600×800 panel on WP63GW.

## Keep-awake / screensaver

While running, Oink sets:

```sh
lipc-set-prop com.lab126.powerd preventScreenSaver 1
```

On Stop it sets the property back to `0`. This is a **runtime, reversible** setting — no permanent system modification.

By default, Oink **stops the Kindle framework** (`STOP_FRAMEWORK=1`) so Home cannot cover the dashboard. The independent power-button listener continues running. On a short power-button press, normal termination, STOP-file request or detected USB drive mode, Oink stops its children, starts the framework again and re-enables the screensaver. Startup requires a working listener, and loss of that listener also restores Home. An uncatchable kill of the main daemon or a system failure still requires the recovery options below.

Setting `STOP_FRAMEWORK=0` tries a lighter pillow/mesquite freeze. This still suspends the Kindle interface and still requires the independent exit listener.

### Optional screensaver packages

If you later want the dashboard as a *true* Kindle screensaver (shown when the device sleeps) rather than an always-on loop, community packages such as **linkss / Online Screensaver** are an alternative architecture. They are **not required** for Oink and are a different design. Prefer Oink’s keep-awake loop when the Kindle stays on power.

## Logging

Log file:

```text
/mnt/us/extensions/oink/logs/oink.log
```

Over USB:

```text
extensions/oink/logs/oink.log
```

## Verify the daemon

Over SSH (USBNetwork):

```sh
cat /mnt/us/extensions/oink/oink.pid
ps | grep oink
kill -0 "$(cat /mnt/us/extensions/oink/oink.pid)" && echo running
```

## USB drive mode

With `QUIT_ON_USB=1` (default), Oink checks for USB mass-storage / drive mode every few seconds, including while downloading, and restores the framework when detected. A plain wall charger does **not** trigger this — always-on USB power is fine. If the computer cannot mount the drive while the framework is stopped, briefly press the power button to exit Oink before connecting USB.

After unplugging, start Oink again from KUAL.

Disable with `QUIT_ON_USB=0` in `config.sh` if you prefer to Stop manually.

## Stop over USB if KUAL is unavailable

1. With the new scripts installed, briefly press the power button and wait for Home.
2. If the Kindle drive is accessible over USB, create an empty file named `STOP` inside `extensions/oink/` — the daemon checks for it every few seconds, including during a download, and shuts down.
3. Or over SSH: `sh /mnt/us/extensions/oink/stop.sh`
4. If nothing else works, reboot. Oink does not permanently disable the framework; after reboot you may still want:

   ```sh
   rm -f /mnt/us/extensions/oink/oink.pid
   lipc-set-prop com.lab126.powerd preventScreenSaver 0
   ```

## Uninstall

1. Exit Oink with a short power-button press (or via `stop.sh`).
2. Delete `/mnt/us/extensions/oink/` (the whole folder).
3. No reboot is required.

## Safety

- Installed Oink files live under `/mnt/us` (userstore); the button reader also uses a temporary event file under `/tmp`.
- No `mntroot rw` or cron under `/etc`. Framework suspension is temporary and restored on a handled exit.
- Failed downloads never replace the last good PNG (HTML error pages are rejected).

## Local lifecycle tests

From the repository root:

```sh
python3 -m unittest discover -s kindle/tests -v
```

These run the real shell scripts with simulated Kindle commands and binary power-button events. They cover exiting during a stalled download, ignored release/repeat events, termination cleanup, listener failures, STOP requests and manual refresh ownership. They do not establish that the physical input device emits the expected events on this Kindle. After installation, start Oink and verify one short power-button press restores Home before leaving it running unattended.
