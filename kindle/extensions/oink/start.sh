#!/bin/sh
# Start Oink: suspend the Kindle UI, keep awake, refresh the dashboard loop.
#
# Usage:
#   /bin/sh /mnt/us/extensions/oink/start.sh

case "$0" in
    /*) _script="$0" ;;
    *) _script="$(pwd)/$0" ;;
esac
OINK_DIR="$(CDPATH= cd -- "$(dirname "$_script")" && pwd)"
# shellcheck disable=SC1091
. "$OINK_DIR/common.sh"

launch_daemon() {
    trap '' HUP

    if command -v setsid >/dev/null 2>&1; then
        setsid /bin/sh "$OINK_DIR/start.sh" --daemon </dev/null >/dev/null 2>&1 &
    elif command -v nohup >/dev/null 2>&1; then
        nohup /bin/sh "$OINK_DIR/start.sh" --daemon </dev/null >/dev/null 2>&1 &
    else
        /bin/sh "$OINK_DIR/start.sh" --daemon </dev/null >/dev/null 2>&1 &
    fi
}

# --- launcher (runs under KUAL) ---
if [ "$1" != "--daemon" ]; then
    if is_running; then
        log "Start requested but Oink is already running (pid $(cat "$PID_FILE"))"
        if [ -f "$DASHBOARD_FILE" ]; then
            display_dashboard 1 || true
        else
            show_splash
        fi
        sleep 1
        exit 0
    fi

    if ! load_config; then
        show_status "Oink: edit config.sh URL"
        sleep 3
        exit 1
    fi

    show_splash
    log "Launching Oink daemon"
    launch_daemon
    sleep 1
    exit 0
fi

# --- daemon ---
# Do not use set -e here: a single failed lipc/wget/eips must not kill the loop.
trap '' HUP

if ! load_config; then
    show_status "Oink: bad config"
    exit 1
fi

if is_running; then
    _existing="$(cat "$PID_FILE")"
    if [ "$_existing" != "$$" ]; then
        log "Daemon not starting; already running as pid $_existing"
        exit 0
    fi
fi

write_pid
_UI_TAKEN=0
_BUTTON_PID=""
_DOWNLOAD_PID=""
_BUTTON_READY="$CACHE_DIR/power-button.$$.ready"
_BUTTON_REASON="$CACHE_DIR/power-button.$$.reason"
_DOWNLOAD_RESULT="$CACHE_DIR/download.$$.result"

daemon_cleanup() {
    trap - 0
    trap '' TERM INT USR1
    for _child in "$_BUTTON_PID" "$_DOWNLOAD_PID"; do
        if [ -n "$_child" ]; then
            kill "$_child" 2>/dev/null || true
            wait "$_child" 2>/dev/null || true
        fi
    done
    # If the listener was forcibly killed it could not reap its blocking read.
    if [ -f "$_BUTTON_READY.reader" ]; then
        _reader="$(cat "$_BUTTON_READY.reader")"
        case "$_reader" in
            ''|*[!0-9]*|0|1) ;;
            *) kill "$_reader" 2>/dev/null || true ;;
        esac
    fi
    if [ "$_UI_TAKEN" = 1 ]; then
        resume_kindle_ui || log "WARN: resume_kindle_ui reported failure"
        eips -c 2>>"$LOG_FILE" || /usr/sbin/eips -c 2>>"$LOG_FILE" || true
        sleep 1
        return_to_kindle_home || true
    fi
    rm -f "$_BUTTON_READY" "$_BUTTON_READY.reader" "$_BUTTON_REASON" "$_DOWNLOAD_RESULT" "$OINK_DIR/STOP" "$OINK_DIR/REFRESH"
    [ -z "$_BUTTON_PID" ] || rm -f "/tmp/oink-power-button.$_BUTTON_PID.event"
    remove_pid
    log "Oink stopped"
}
trap daemon_cleanup 0
trap 'self_stop "termination signal"' TERM INT
trap 'self_stop "$(cat "$_BUTTON_REASON" 2>/dev/null || echo "power-button listener stopped")"' USR1

check_exit_requests() {
    if ! kill -0 "$_BUTTON_PID" 2>/dev/null; then
        self_stop "power-button listener lost"
    fi
    _stop_reason="$(should_self_stop || true)"
    if [ -n "$_stop_reason" ]; then
        self_stop "$_stop_reason"
    fi
}

# Wait on an asynchronous download so the exit button can interrupt even a
# slow Wi-Fi connection. The child also reaps its active network command.
download_once() {
    (
        _NETWORK_PID=""
        trap 'if [ -n "$_NETWORK_PID" ]; then kill "$_NETWORK_PID" 2>/dev/null; wait "$_NETWORK_PID" 2>/dev/null; fi; exit 1' TERM INT
        download_dashboard
    ) > "$_DOWNLOAD_RESULT" &
    _DOWNLOAD_PID=$!
    # Also check STOP/USB and listener liveness while the network is busy.
    while kill -0 "$_DOWNLOAD_PID" 2>/dev/null; do
        check_exit_requests
        sleep 1
    done
    wait "$_DOWNLOAD_PID" || true
    _DOWNLOAD_PID=""
    _dl="$(cat "$_DOWNLOAD_RESULT" 2>/dev/null || echo fail)"
}

log "Oink started (pid $$, refresh=${REFRESH_SECONDS}s, repaint=${REPAINT_SECONDS}s, url=$DASHBOARD_URL)"

# Never take away KUAL unless an independent on-device exit is available.
_button_device="$(find_power_button)"
if [ -z "$_button_device" ]; then
    log "ERROR: power button not found; leaving Kindle interface running"
    show_status "Oink: exit button unavailable"
    exit 1
fi
/bin/sh "$OINK_DIR/power-button.sh" "$$" "$_button_device" &
_BUTTON_PID=$!
_ready_wait=0
while [ ! -f "$_BUTTON_READY" ] && [ "$_ready_wait" -lt 5 ]; do
    sleep 1
    _ready_wait=$((_ready_wait + 1))
done
if [ ! -f "$_BUTTON_READY" ] || ! kill -0 "$_BUTTON_PID" 2>/dev/null; then
    log "ERROR: power-button listener unavailable; leaving Kindle interface running"
    show_status "Oink: exit button unavailable"
    exit 1
fi
log "Power-button exit ready on $_button_device"

# Let KUAL exit and Home draw once, then take the UI down so it cannot cover us.
sleep 2
check_exit_requests
_UI_TAKEN=1
suspend_kindle_ui
show_splash
show_status "Press power to exit Oink"
# Brief pause so the splash is actually visible on e-ink before we replace it.
sleep 1

# Leave the splash with a full refresh onto the last-good dashboard (if any),
# so startup never sits on splash through a slow/failed download, and splash
# ink is fully cleared rather than ghosting under a partial paint.
_have_cache=0
if [ -f "$DASHBOARD_FILE" ]; then
    log "Full refresh from cache after splash"
    display_dashboard 1 || true
    _have_cache=1
fi

download_once
case "$_dl" in
    new)
        log "Initial download: new image"
        display_dashboard 1 || true
        ;;
    same)
        log "Initial download: unchanged"
        # Already full-refreshed from cache above; if this is a first-ever
        # install with no prior cache path, paint now.
        if [ "$_have_cache" -eq 0 ]; then
            display_dashboard 1 || true
        fi
        ;;
    *)
        log "Initial download failed; keeping post-splash image if present"
        if [ "$_have_cache" -eq 0 ]; then
            if [ -f "$DASHBOARD_FILE" ]; then
                display_dashboard 1 || true
            else
                show_status "Oink: download failed"
            fi
        fi
        ;;
esac

_elapsed=0
_since_paint=0
# Poll often enough that plugging into a computer stops Oink quickly, without
# re-painting the e-ink every few seconds.
_POLL_SECONDS=5
while true; do
    sleep "$_POLL_SECONDS" || sleep 5
    _elapsed=$((_elapsed + _POLL_SECONDS))
    _since_paint=$((_since_paint + _POLL_SECONDS))

    check_exit_requests

    if [ -f "$OINK_DIR/REFRESH" ]; then
        rm -f "$OINK_DIR/REFRESH"
        _elapsed=$REFRESH_SECONDS
        _since_paint=$REPAINT_SECONDS
    fi

    if [ "$_since_paint" -lt "$REPAINT_SECONDS" ]; then
        continue
    fi
    _since_paint=0

    prevent_screensaver || true

    if [ "$_elapsed" -ge "$REFRESH_SECONDS" ]; then
        _elapsed=0
        log "Refresh tick"
        download_once
        case "$_dl" in
            new)
                _full="$(next_full_refresh_flag || echo 1)"
                display_dashboard "$_full" || true
                ;;
            same)
                log "Remote unchanged; re-painting cache"
                display_dashboard 0 || true
                ;;
            *)
                log "Refresh failed; re-painting cache"
                if [ -f "$DASHBOARD_FILE" ]; then
                    display_dashboard 0 || true
                fi
                ;;
        esac
    else
        # Re-paint cache so any unexpected UI flash is overwritten quickly.
        if [ -f "$DASHBOARD_FILE" ]; then
            display_dashboard 0 || true
        fi
    fi
done
