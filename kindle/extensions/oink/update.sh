#!/bin/sh
# Request a refresh, starting Oink if it is stopped.

case "$0" in
    /*) _script="$0" ;;
    *) _script="$(pwd)/$0" ;;
esac
OINK_DIR="$(CDPATH= cd -- "$(dirname "$_script")" && pwd)"
# shellcheck disable=SC1091
. "$OINK_DIR/common.sh"

if ! load_config; then
    show_status "Oink: edit config.sh URL"
    sleep 3
    exit 1
fi

# A persistent image needs the UI suspended. Let the daemon own that state
# and its power-button exit instead of leaving an unmonitored frozen UI.
if ! is_running; then
    exec /bin/sh "$OINK_DIR/start.sh"
fi

log "Manual refresh requested"
# The daemon owns downloads/paints, including during power-button shutdown.
: > "$OINK_DIR/REFRESH"
exit 0
