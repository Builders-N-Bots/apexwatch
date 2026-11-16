#!/usr/bin/env bash
# apexwatch installer for Debian/Ubuntu/Raspberry Pi OS and WSL2 (Ubuntu).
# Creates a venv, installs ffmpeg, installs apexwatch, writes config.yaml, optional systemd service.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${APP_DIR}/.venv"
CONFIG="${APEXWATCH_CONFIG:-${APP_DIR}/config.yaml}"

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }

if ! command -v python3 >/dev/null; then
  say "installing python3"; sudo apt-get update && sudo apt-get install -y python3 python3-venv python3-pip
fi
if ! command -v ffmpeg >/dev/null; then
  say "installing ffmpeg (needed for mp4/h264 clips and RTSP/USB sources)"
  sudo apt-get update && sudo apt-get install -y ffmpeg
fi
python3 -c 'import venv' 2>/dev/null || sudo apt-get install -y python3-venv

say "creating virtualenv at ${VENV}"
python3 -m venv "${VENV}"
"${VENV}/bin/pip" install --upgrade pip wheel >/dev/null
"${VENV}/bin/pip" install -e "${APP_DIR}"

if [ ! -f "${CONFIG}" ]; then
  say "writing ${CONFIG} from config.example.yaml"
  cp "${APP_DIR}/config.example.yaml" "${CONFIG}"
fi

say "installed. Commands:"
echo "  ${VENV}/bin/apexwatch probe                # find the camera (join its Wi-Fi first)"
echo "  ${VENV}/bin/apexwatch run -c ${CONFIG}     # run in the foreground"
echo
if [ "${1:-}" = "--service" ]; then
  if command -v systemctl >/dev/null && [ -d /run/systemd/system ]; then
    say "installing systemd service"
    sed -e "s#__APP_DIR__#${APP_DIR}#g" -e "s#__USER__#$(id -un)#g" -e "s#__CONFIG__#${CONFIG}#g" \
      "${APP_DIR}/deploy/systemd/apexwatch.service" | sudo tee /etc/systemd/system/apexwatch.service >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable --now apexwatch
    say "service running: sudo systemctl status apexwatch ; journalctl -u apexwatch -f"
  else
    echo "systemd not available (WSL without systemd?). See docs/WSL.md for the Task Scheduler alternative."
  fi
fi
