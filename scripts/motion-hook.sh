#!/usr/bin/env bash
# Hook for motion / motionEye: fan a finished movie out to every apexwatch destination.
# motion.conf:   on_movie_end /path/to/apexwatch/scripts/motion-hook.sh %f
# motionEye UI:  Motion Notifications -> Run A Command (end): /path/to/apexwatch/scripts/motion-hook.sh %f
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="${APP_DIR}/.venv/bin/apexwatch"; [ -x "$BIN" ] || BIN="apexwatch"
exec "$BIN" -c "${APEXWATCH_CONFIG:-${APP_DIR}/config.yaml}" notify --file "$1" --event-id "motion-$(date +%s)" >> "${APP_DIR}/motion-hook.log" 2>&1
