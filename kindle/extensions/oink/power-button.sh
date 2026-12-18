#!/bin/sh
# Read the physical power button independently of powerd and the Kindle UI.
# Target: 32-bit little-endian Kindle Basic 7th gen (16-byte input_event).
# No exclusive grab: powerd continues to receive its normal input events.

case "$0" in
    /*) _script="$0" ;;
    *) _script="$(pwd)/$0" ;;
esac
OINK_DIR="$(CDPATH= cd -- "$(dirname "$_script")" && pwd)"
. "$OINK_DIR/common.sh"

_parent="$1"
_device="$2"
case "$_parent" in ''|*[!0-9]*|0|1) exit 1 ;; esac
[ -n "$_device" ] || exit 1

_ready="$CACHE_DIR/power-button.$_parent.ready"
_reader_file="$_ready.reader"
_reason_file="$CACHE_DIR/power-button.$_parent.reason"
_event_file="/tmp/oink-power-button.$$.event"
_reader=""

finish() {
    trap - 0
    trap '' TERM INT
    if [ -n "$_reader" ]; then
        kill "$_reader" 2>/dev/null || true
        wait "$_reader" 2>/dev/null || true
    fi
    rm -f "$_event_file" "$_ready" "$_reader_file"
    # Any loss of the exit control must restore Home. The parent ignores
    # this signal when it is already performing its own cleanup.
    kill -USR1 "$_parent" 2>/dev/null || true
}
trap finish 0
trap 'exit 0' TERM INT
trap '' HUP

echo "power-button listener stopped" > "$_reason_file"
exec 3< "$_device" || exit 1
# The descriptor is open before announcing readiness. Keep it open between
# reads so a press cannot disappear while the next reader is being launched.
echo "$$" > "$_ready"

while true; do
    # Run the blocking read as a child so TERM can interrupt the wait and
    # cleanup can kill/reap it, even when no button events arrive.
    dd bs=16 count=1 <&3 > "$_event_file" 2>/dev/null &
    _reader=$!
    echo "$_reader" > "$_reader_file"
    wait "$_reader" || exit 1
    _reader=""
    _event="$(od -An -v -tx1 "$_event_file" | tr -d ' \n')"
    [ "${#_event}" -eq 32 ] || exit 1
    case "$_event" in
        # timeval (8 bytes), EV_KEY=1, KEY_POWER=116, press value=1.
        # Ignore releases, autorepeats, sync events and all other keys.
        ????????????????0100740001000000)
            echo "power button" > "$_reason_file"
            exit 0
            ;;
    esac
done
