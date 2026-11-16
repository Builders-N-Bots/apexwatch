# Troubleshooting

**`apexwatch probe` says nothing answered**
* Is the computer actually on the camera's Wi-Fi? `ip addr` / `ipconfig` should show `192.168.1.x` on that adapter.
* Press the Up/Wi-Fi button on the camera; the screen shows the SSID.  Only one client at a time is typical – close the phone app.
* Some firmware ignores ping; a closed TCP 3333 after joining the Wi-Fi means a different protocol: try the USB webcam
  path (`/dev/video*`), or capture the phone app's traffic (Wireshark on a hotspot) and open an issue with the ports you see.

**Connected, handshake OK, but 0 frames (UDP)**
* Firewall: allow inbound UDP on `camera.udp_port` (2224).  Windows: `install.ps1` adds the rule; Linux: `sudo ufw allow 2224/udp`.
* WSL2 NAT: switch to mirrored networking (docs/WSL.md) or `transport: tcp`.
* Try `transport: tcp` (port 2229).

**Frames arrive but the picture is garbage / decode errors climb**
* Wi-Fi packet loss.  Move the computer/adapter closer; lower `width/height/fps` (640×480 is bulletproof);
  `decode_errors` in the dashboard shows how many frames were dropped.

**Stream stops after N minutes**
* Camera *Power Off* must be **Off**, and *Screensaver* is harmless.  apexwatch sends keep-alives every 10 s.
* The camera reboots on power glitches – set *Car Mode: On* so it comes back; apexwatch reconnects with backoff forever.

**Too many / too few events**
* Raise `min_changed_percent` (e.g. 3) or `sensitivity` (e.g. 35) for fewer; lower them for more.
* Exclude trees/roads with `zones` (`mode: exclude`); limit to a door with an `include` zone.
* `min_frames: 3` ignores single-frame flashes; `background_seconds` higher makes lighting changes count longer.
* Night/IR flicker: `frame_skip: 1` and `sensitivity: 40`.
* Watch the motion bar on the dashboard (`changed_percent`) while walking through the scene and set the threshold
  just under what you see.

**Clips are huge** → `encode: h264` (needs ffmpeg) instead of `copy`; raise `h264_crf` to 26–28.
**No ffmpeg** → clips are written as MJPEG `.avi` automatically (big but playable everywhere).

**Telegram "Request Entity Too Large"** → clip over 50 MB: lower `max_clip_seconds` or `max_attachment_mb: 45` so the
snapshot is sent instead.

**Notifications fail while the camera Wi-Fi is connected** → the machine has no internet on that adapter.  Use a
second adapter (Ethernet/USB Wi-Fi) and `scripts/wifi-camera.sh` which creates the camera connection with
`never-default` so internet stays on the other link.

**Logs**: `journalctl -u apexwatch -f`, or `general.log_file`, `--log-level DEBUG` prints every CTP command.
