#!/bin/bash
# Runs Purple on the bare kernel display of a Developer Mode Chromebook. Everything it needs
# sits beside this file. Run as root.
#   bash purple-run.sh          stage 1, from a shell: stops Chrome, brings ChromeOS back after
#   bash purple-run.sh --job    stage 2, the upstart job in Purple's own boot slot
# PURPLE_MAX_SECONDS=120 ends Purple after that long (a safety net for first runs).
# Design: docs/plans/chromebook-dev-mode.md
set -u
DEST="$(cd "$(dirname "$0")" && pwd)"
RUN_LOG="$DEST/logs/run.log"
UI_READY=/tmp/purple-ui-ready
MODE="${1:-}"

[ "$(id -u)" = 0 ] || { echo "Run as root: sudo bash, then bash $0"; exit 1; }

save_logs() {
    cp /tmp/purple-*.log "$DEST/logs/" 2>/dev/null
    stick="$(cat "$DEST/stick-path" 2>/dev/null)"
    [ -d "$stick" ] && mkdir -p "$stick/logs" && cp "$DEST"/logs/* "$stick/logs/" 2>/dev/null
    sync
}

log_display_state() {
    local tag="$1" p
    echo "=== display state ($tag) ==="
    for p in /sys/class/backlight/*; do
        [ -d "$p" ] || continue
        echo "backlight $(basename "$p"): brightness=$(cat "$p/brightness" 2>/dev/null) actual=$(cat "$p/actual_brightness" 2>/dev/null) max=$(cat "$p/max_brightness" 2>/dev/null) bl_power=$(cat "$p/bl_power" 2>/dev/null)"
    done
    for p in /sys/class/drm/card*-*; do
        [ -d "$p" ] || continue
        echo "drm $(basename "$p"): status=$(cat "$p/status" 2>/dev/null) enabled=$(cat "$p/enabled" 2>/dev/null) dpms=$(cat "$p/dpms" 2>/dev/null)"
    done
}

# The way back to a shell: Chrome returns, and with it the Ctrl+Alt+Forward console.
back_to_chromeos() {
    log_display_state "on-exit"
    save_logs
    if [ "$MODE" = "--job" ]; then
        # ChromeOS R150 has no `frecon` upstart job; leaving Slot C in debug mode
        # must demote KERN-C before rebooting so we return to ChromeOS A/B instead of looping.
        echo "=== leaving slot C ($(date)): demoting KERN-C and rebooting to ChromeOS ==="
        cgpt add -i 6 -P 0 -T 0 -S 0 "$(rootdev -s -d)" && echo "slot C demoted"
        echo "=== to re-enable Purple autoboot from ChromeOS: sudo purple-boot (or install-slot.sh --purple) ==="
        save_logs
        reboot
        return
    fi
    start ui
    sleep 5
    echo "=== finished $(date), ui: $(status ui 2>&1), consoles: $(pgrep -a frecon | tr '\n' ';') ==="
    status ui 2>/dev/null | grep -q "start/running" || reboot
}

run_purple() {
    echo "=== starting $(date) ==="
    log_display_state "pre-purple"
    export HOME="$DEST/home" PURPLE_DISPLAY=kms SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=alsa
    export PURPLE_DEBUG_FLAG="$DEST/debug" PYGAME_HIDE_SUPPORT_PROMPT=1 PATH="$DEST/bin:$PATH"
    export LD_LIBRARY_PATH="$DEST/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    # ChromeOS's glibc lacks strfromf128, which onnxruntime (piper) references.
    export LD_PRELOAD="$DEST/libf128shim.so"
    [ -w "$HOME" ] || echo "WARNING: $HOME is not writable, settings will not save"
    cd "$DEST/app" || return 1
    timeout "${PURPLE_MAX_SECONDS:-0}" "$DEST/python/bin/python3" -m purplecomputer
    echo "purple exited: $?"
}

# Firmware gives a new slot one try; a slot that reached the UI is marked good so it keeps booting.
# Chrome normally announces the login prompt, which the rest of ChromeOS's boot waits for.
when_ui_is_up() {
    for _ in $(seq 120); do
        if [ -e "$UI_READY" ]; then
            log_display_state "ui-ready"
            if [ -e "$DEST/keep-one-try" ]; then
                echo "keep-one-try set: leaving KERN-C successful=0 for safe fallback"
            else
                cgpt add -i 6 -S 1 "$(rootdev -s -d)" && echo "slot marked good"
            fi
            initctl emit --no-wait login-prompt-visible
            return
        fi
        sleep 1
    done
    echo "UI never came up"
}

mkdir -p "$DEST/logs"
rm -f "$UI_READY"
case "$MODE" in
--job)
    exec >>"$RUN_LOG" 2>&1
    # CRAS is started by system-services; it must not gate Purple's display startup.
    pkill -9 frecon || echo "WARNING: frecon did not stop"
    when_ui_is_up &
    run_purple
    # A locked install exits here and upstart respawns Purple. A debug one hands over to
    # ChromeOS A/B so we never bootloop into Slot C.
    [ -e "$DEST/debug" ] || exit 1
    back_to_chromeos
    exec sleep infinity
    ;;
--detached)
    trap back_to_chromeos EXIT
    stop ui
    run_purple
    ;;
*)
    setsid nohup bash "$0" --detached >"$RUN_LOG" 2>&1 &
    echo "Purple is starting. To leave it, hold Ctrl+\\ for 3 seconds. Do not force power off."
    ;;
esac
