#!/usr/bin/env bash
# Join the camera's Wi-Fi on a dedicated adapter WITHOUT losing internet on your other link.
# Usage: scripts/wifi-camera.sh "Action Cam-1A2B" [password] [wlan-interface]
# Requires NetworkManager (nmcli).  Internet (for Telegram/ntfy/Drive) stays on Ethernet / the other adapter
# because the camera connection is created with ipv4.never-default (no default route through the camera).
set -euo pipefail
SSID="${1:?ssid}"; PASS="${2:-12345678}"; IFACE="${3:-}"
CON="apexcam-wifi"
if nmcli -t -f NAME con show | grep -qx "$CON"; then nmcli con delete "$CON" >/dev/null; fi
args=(con add type wifi con-name "$CON" ssid "$SSID" wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PASS"
      ipv4.never-default yes ipv6.never-default yes ipv4.dns-priority 100 connection.autoconnect yes
      connection.autoconnect-retries 0)
[ -n "$IFACE" ] && args+=(ifname "$IFACE")
nmcli "${args[@]}"
nmcli con up "$CON"
echo "connected to $SSID; camera should answer at 192.168.1.1"
ping -c1 -W2 192.168.1.1 >/dev/null && echo "ping ok" || echo "no ping reply (some firmware ignores ping; try: apexwatch probe)"
