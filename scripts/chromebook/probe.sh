#!/bin/bash
# Purple Chromebook probe. Run as root from the stick: sudo bash, then bash probe.sh
# Design: docs/plans/chromebook-dev-mode.md
set -u -o pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
LOGS=("$SRC/probe.log" /usr/local/purple/probe.log)
. "$SRC/common.sh"
PROBE="$DEST/probe"

install() {
    log "=== install ==="
    install_python
    step mkdir -p "$PROBE"
    step cp -r "$SRC/voice" "$SRC/probe.py" "$SRC/kms.py" "$PROBE/"
}

finish() {
    show start cras
    show start ui
    log "=== probe finished $(date) ==="
    sync
    # Without frecon there is no terminal to come back to.
    [ -e "$PROBE/frecon_killed" ] && reboot
}

# Detached phase: survives losing the terminal, always brings ChromeOS back.
detached() {
    trap finish EXIT
    rm -f "$PROBE/frecon_killed"
    show stop ui
    step "$PY" -u "$PROBE/probe.py"
}

if [ "${1:-}" = --detached ]; then
    detached
    exit
fi

inventory
install
sync
setsid nohup bash "$SRC/probe.sh" --detached >/dev/null 2>&1 &
echo
echo "Probe running in the background. NOW PRESS Ctrl+Alt+Back (top-row left arrow)."
echo "Watch and listen for the purple screen, CRAS audio and speech. Press keys during the visible"
echo "10-second keyboard prompt at the end; otherwise that result is marked inconclusive. ChromeOS"
echo "comes back within 5 minutes; if the probe had to take the screen by force, the machine reboots."
echo "Do not force power off."
echo "Results: $SRC/probe.log (on the stick) and ${LOGS[1]}"
