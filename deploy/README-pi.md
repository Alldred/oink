# Run Oink on the Raspberry Pi

Oink still produces one 600×800 PNG. The Kindle downloads it over Wi-Fi and paints it with `eips`, the same way it does today. On the Pi, Oink redraws that file about once a minute and fetches Thornbury weather about every 15 minutes, then reuses the forecast for the frames in between. The minute redraw moves the clock and the chart marker. The animal and the whimsy line stay put until the date or the hour changes.

This is the same machine as Foxy (`badger-pi` in the Foxy guide). Oink has its own checkout, systemd service, update timer, and GitHub deploy key. It listens on port **8790**. Foxy stays on `127.0.0.1:8787`.

The Pi follows `main` on GitHub. Push the version you want it to run before the first clone.

Examples use `stuart` and `badger-pi`. Replace them with your username and hostname. Commands labelled **Pi** run over SSH. Commands labelled **Mac** run in Terminal on the Mac.

## 1. Give the Pi read-only access to Oink

On the Pi, keep the Foxy key as it is and add a second key for this repository:

```sh
mkdir -p ~/.ssh
chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/oink_github -C "badger-pi Oink GitHub" -N ""
cat ~/.ssh/oink_github.pub
```

On GitHub open `Alldred/oink` → **Settings** → **Deploy keys** → **Add deploy key**. Paste the public key and leave write access unchecked.

On the Pi, add this to `~/.ssh/config` and keep the existing Foxy entry:

```sshconfig
Host github-oink
    HostName github.com
    User git
    IdentityFile ~/.ssh/oink_github
    IdentitiesOnly yes
```

```sh
chmod 600 ~/.ssh/config
```

On the first connection, compare the host fingerprint with GitHub's published SSH fingerprints before accepting it:

```sh
ssh -T git@github-oink
```

## 2. Clone Oink and install Pillow

On the Pi:

```sh
sudo apt update
sudo apt install git python3 python3-venv python3-pip ca-certificates
git clone --branch main git@github-oink:Alldred/oink.git ~/oink
cd ~/oink
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

The service expects the checkout at `/home/<username>/oink` and the virtualenv at `~/oink/.venv`.

## 3. Start at boot

`badger-pi` runs Oink as a user service, which needs no sudo. Linger is enabled, so it still starts at boot after a power cut. From `~/oink` on the Pi:

```sh
mkdir -p ~/.config/systemd/user
cp deploy/user/oink.service deploy/user/oink-update.service deploy/user/oink-update.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now oink.service
loginctl enable-linger "$USER"
systemctl --user status oink.service --no-pager
```

If the process exits, systemd starts it again 15 seconds later. `systemctl --user stop oink.service` stays stopped.

The same service can instead be installed system-wide, matching Foxy:

```sh
sudo cp deploy/oink@.service deploy/oink-update@.service deploy/oink-update@.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now "oink@$USER.service"
```

The first lines in the log are the listen address and a suggested Kindle URL:

```sh
journalctl --user -u oink.service -n 40 --no-pager
```

Confirm the image from the Pi itself. A `200` means the PNG is being served.

```sh
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8790/dashboard.png
```

From the Mac, on the same Wi-Fi, open `http://<pi-lan-ip>:8790/dashboard.png`. Check the address with `hostname -I` on the Pi. Use the home-network address (usually `192.168…` or `10.…`). An address starting with `100.` is Tailscale. The Kindle uses the home-network address on the same Wi-Fi as the Pi.

Reserve that address in the router so the Kindle URL stays valid. Port 8790 stays on the home LAN. Skip router port forwarding.

Redraw and weather intervals are `OINK_GENERATE_SECONDS` (60) and `OINK_WEATHER_SECONDS` (900) in `deploy/oink@.service`. After editing the unit, copy it to `/etc/systemd/system/` again, then:

```sh
systemctl --user daemon-reload
systemctl --user restart oink.service
```

## 4. Point the Kindle at the Pi

On the Kindle, in `extensions/oink/config.sh`:

```sh
DASHBOARD_URL="http://192.168.1.50:8790/dashboard.png"
REFRESH_SECONDS=60
```

Use the Pi's reserved LAN address. Exit Oink with a short press of the power button, then **KUAL → Oink → Start Oink**, so the running loop picks up both the URL and the 60-second download. The corner clock already repaints about once a minute from the device itself. The 60-second download is what moves the chart marker.

Logs on the Kindle: `extensions/oink/logs/oink.log`.

GitHub Pages can keep publishing in the background. The Kindle loads only the URL in `config.sh`.

## 5. Check GitHub and restart

On the Pi, from `~/oink`:

```sh
systemctl --user enable --now oink-update.timer
systemctl --user list-timers --all 'oink-update*'
```

The timer waits 3 minutes after boot, then runs every 5 minutes. It fetches `main`. When the remote is a fast-forward, it runs `tests/` in a temporary checkout. If the tests pass and the Pi has no local edits to tracked files, it fast-forwards and signals the dashboard process. systemd starts that process again on the new code. A failed test, a dirty checkout, or a commit that tracks `.env`, `run/`, or `data/` leaves the running version in place.

The image and the weather cache are written to `run/`, which Git ignores, so normal operation does not block an update.

Watch an update with:

```sh
journalctl --user -u oink-update.service -n 40 --no-pager
```

## Maintenance

```sh
systemctl --user restart oink.service
journalctl --user -u oink.service -f
```

Ctrl-C leaves the log view. A one-shot view is `journalctl --user -u oink.service -n 100 --no-pager`.

Code updates arrive through the timer. Unit-file changes do not. After editing anything in `deploy/user/`, copy the changed units to `~/.config/systemd/user/`, run `systemctl --user daemon-reload`, and restart the service or timer you changed.

To follow a branch other than `main`, change `--branch` in `deploy/user/oink-update.service`, copy the unit again, and check out that branch in `~/oink`.

## Troubleshooting

- `curl` to port 8790 fails: `systemctl --user status oink.service` and the journal. Pillow and the fonts live in the checkout; rerun the venv install in step 2 if the journal says a module or font is missing.
- The journal never prints a Kindle URL: run `hostname -I` and use the LAN address.
- The Kindle still shows the GitHub Pages image: `DASHBOARD_URL` in the Kindle `config.sh` is the Pi URL, and Oink was started again after the edit.
- The Kindle log says the download failed: the Kindle and the Pi are on the same network, and the address is the LAN address rather than a Tailscale `100.` address. Open the same URL from the Mac on that Wi-Fi.
- Updates say the checkout has local changes: leave tracked files as `git pull` would expect them. `git status` in `~/oink` should show only ignored paths such as `.venv/` and `run/`.
- Port already in use: `sudo ss -ltnp 'sport = :8790'`. Oink's managed service leaves other listeners alone.
