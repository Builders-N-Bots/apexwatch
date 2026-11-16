# apexwatch

24/7 security monitoring for the **Apexcam M80 Air** (and other Jieli-based Wi-Fi action cameras) – no SD card,
no cloud.  The camera streams live over its own Wi-Fi; a Linux box, WSL2, Docker host or Windows PC runs apexwatch,
which

* **shows the live view** in a browser dashboard and as an MJPEG/RTSP feed for **motion / motionEye**,
* **detects motion** on the computer (the camera has no motion detection of its own),
* **records clips** with configurable pre-roll, post-roll, fixed lengths, max length, cooldown and schedules,
* **fans every clip out** to *all* selected destinations at once – Telegram, ntfy, local/NAS folders, e-mail,
  Google Drive, rclone, webhooks, custom commands – with retries and an on-disk queue,
* is reachable privately through **Tailscale**.

```
camera (Wi-Fi AP 192.168.1.1) ──CTP/UDP──> apexwatch ──> motion detector ──> recorder ──> fan-out ──> Telegram
                                              │                                              ├──> ntfy
                                              ├──> http://host:8080/stream.mjpg (motion/motionEye)   ├──> folder/NAS
                                              ├──> rtsp://host:8554/apexcam (MediaMTX, optional)     ├──> e-mail
                                              └──> dashboard  http://host:8080/                      └──> Google Drive …
```

Read **docs/CAMERA.md** first: it summarises the manual, the settings the camera needs for 24/7 use, and which
connection paths are verified versus assumed for this exact model.

## Quick start (Linux / WSL2 / Raspberry Pi)

```bash
git clone <this repo> apexwatch && cd apexwatch
scripts/install-linux.sh                 # python venv + ffmpeg + config.yaml
# press the camera's Up/Wi-Fi button and join its network (Action Cam-xxxx / 12345678), then:
.venv/bin/apexwatch probe                # talks to the camera, prints its state and a config suggestion
nano config.yaml                         # destinations, recording times, zones ...
.venv/bin/apexwatch test-notify          # check every destination
.venv/bin/apexwatch run                  # dashboard on http://<host>:8080
scripts/install-linux.sh --service       # systemd, start at boot
```

Windows 11 native: `deploy/windows/install.ps1` (docs/WINDOWS.md).  WSL2 specifics: docs/WSL.md.
Docker: `docker compose -f deploy/docker-compose.yml up -d` (apexwatch + motionEye + MediaMTX).

No camera at hand?  `apexwatch simulate` runs a fake camera that speaks the same protocol; point
`camera.host: 127.0.0.1` at it.

## Commands

| Command | Purpose |
|---|---|
| `apexwatch probe [--host 192.168.1.1]` | Find the camera: CTP handshake + 6 s stream sample, HTTP 8080, RTSP 554, USB/HDMI devices; prints a config snippet |
| `apexwatch run` | Run everything (bridge, detection, recording, notifications) |
| `apexwatch notify --file clip.mp4 [--snapshot x.jpg] [--only telegram]` | Send any file to the destinations (motion/motionEye hook) |
| `apexwatch test-notify` | Test message to every destination |
| `apexwatch gdrive-auth` | One-time Google Drive login |
| `apexwatch status` | JSON status of the running instance |
| `apexwatch simulate` | Fake camera for development |

## Recording time settings (config.yaml → `recording`)

| Key | Meaning |
|---|---|
| `mode: event` | clip = `pre_roll_seconds` before motion + motion + `post_roll_seconds` after it stops (capped by `max_clip_seconds`) |
| `mode: fixed` | every trigger records exactly `fixed_seconds` |
| `cooldown_seconds` | pause before the next clip can start |
| `min_clip_seconds` | discard shorter clips |
| `detection.schedule` | only detect inside time windows / weekdays |
| `retention_days`, `retention_max_gb` | automatic cleanup of local recordings |

Detection is tuned with `sensitivity`, `min_changed_percent`, `min_frames`, `background_seconds` and `zones`
(include/exclude rectangles in %).  Watch the live motion bar on the dashboard while tuning.

## motion / motionEye

apexwatch serves the camera as a plain network camera: `http://<host>:8080/stream.mjpg` (MJPEG) or, with
`rtsp_publish.enabled: true` and the MediaMTX container, `rtsp://<host>:8554/apexcam`.  Use apexwatch's recorder,
motionEye's, or both; `deploy/motion/motion.conf` and `deploy/motioneye/README.md` show how to forward motion's
recordings through apexwatch's fan-out with `scripts/motion-hook.sh`.

## HTTP API

`/stream.mjpg` `/snapshot.jpg` `/health` `/api/status` `/api/events` `/api/notifications`
`POST /api/arm` `POST /api/disarm` `POST /api/trigger {"seconds":15}` `POST /api/test-notify` `/recordings/<date>/<file>`
Optional basic auth via `server.username/password`.

## Development

```bash
pip install -e .[dev]
pytest -q            # protocol framing, reassembly, detector, recorder (mp4/mkv/avi), dispatcher, end-to-end with simulator
```

Layout: `apexwatch/sources` (jieli_ctp, ffmpeg, mjpeg_http) · `detect` · `record` · `notify` · `bridge` · `pipeline.py`
· `probe.py` · `simulator/`.

## Status / honesty notes

* The Jieli CTP client follows the vendor SDK documentation and an open-source interoperability client and passes
  end-to-end tests against a protocol simulator; it has **not** yet been run against an M80 Air with firmware
  4.2.8 by the author.  `apexwatch probe` is the first thing to run – it shows exactly what the camera answers.
* Windows-native and the TCP (port 2229) stream transport are untested.
* Everything else (detection, recording, all destinations, dashboard, reconnect) is covered by the test suite.

MIT licensed.
