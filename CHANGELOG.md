# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0-alpha.1] - 2026-12-07

First public pre-release. **Not yet verified on a physical Apexcam M80 Air**: please run
`apexwatch probe` and file a camera compatibility report.

### Added
- Jieli "CTP" Wi-Fi client for Apex DV / Live DV cameras (TCP 3333 control, UDP JPEG stream, keep-alive, auto-reconnect).
- ffmpeg source (RTSP, HTTP, USB webcams, HDMI capture, Windows DirectShow) and HTTP MJPEG source.
- Motion detection with sensitivity, zones, weekly schedules and arm/disarm.
- Event and fixed-length recording with pre-roll, post-roll, max length, cooldown and retention; MP4/MKV/AVI.
- Fan-out notifications to any number of destinations: Telegram, ntfy, local/NAS folders, e-mail, Google Drive,
  rclone, webhooks and custom commands, with retries and an on-disk queue.
- Web dashboard, MJPEG stream for motion/motionEye, JSON API, optional RTSP relay.
- `probe`, `notify`, `test-notify`, `gdrive-auth` and `simulate` commands.
- Linux/WSL installer with systemd service, Docker Compose (apexwatch + motionEye + MediaMTX), Windows installer.

### Fixed
- Windows: an ICMP "port unreachable" reply no longer interrupts the UDP video stream.
- Python 3.10: ffmpeg clips (mp4/mkv) failed to finalise with "flush of closed file".

[Unreleased]: https://github.com/Builders-N-Bots/apexwatch/compare/v0.1.0-alpha.1...HEAD
[0.1.0-alpha.1]: https://github.com/Builders-N-Bots/apexwatch/releases/tag/v0.1.0-alpha.1
