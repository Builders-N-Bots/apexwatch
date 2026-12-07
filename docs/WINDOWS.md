# Native Windows 11 Home (no WSL)

apexwatch is plain Python, so it runs natively.  **This path is untested by the author** – everything below is
standard Windows tooling, but please report what breaks.

```powershell
git clone https://github.com/Builders-N-Bots/apexwatch.git; cd apexwatch
Set-ExecutionPolicy -Scope Process Bypass
.\deploy\windows\install.ps1          # python + ffmpeg via winget, venv, config.yaml, firewall rules
# connect Windows Wi-Fi to the camera (Action Cam-xxxx / 12345678), then:
.\.venv\Scripts\apexwatch probe
.\.venv\Scripts\apexwatch run
```

Dashboard: http://localhost:8080  (or the PC's Tailscale IP from anywhere).

* Background at logon: `.\deploy\windows\install-task.ps1` (Scheduled Task, hidden, auto-restart).  Alternatively
  NSSM (`winget install NSSM`; `nssm install apexwatch "C:\path\.venv\Scripts\apexwatch.exe" "run -c C:\path\config.yaml"`).
* Secrets: set user environment variables (`setx TELEGRAM_BOT_TOKEN "123:abc"`) and reference them as
  `${TELEGRAM_BOT_TOKEN}` in config.yaml.
* USB webcam / HDMI capture: `camera.type: ffmpeg`, `url: "video=USB Video"` (names from `apexwatch probe`).
* Wi-Fi auto-reconnect: set `wifi.auto_connect: true` and `wifi.ssid`; apexwatch calls `netsh wlan connect`.
  Create the Wi-Fi profile once by connecting manually so Windows remembers the password.
* Two network adapters (one for the camera AP, one for internet) work natively on Windows.
* motionEye does not run natively on Windows: use the Docker Desktop compose file for it, pointed at
  `http://host.docker.internal:8080/stream.mjpg`, or skip it and use the apexwatch dashboard.
* Local folder destinations take Windows paths: `path: "D:/apexcam"` or a UNC share `"//NAS/cam"`.
