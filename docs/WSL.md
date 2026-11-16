# Running on Windows 11 with WSL2 (Ubuntu)

WSL2 works well for the Linux side (motion/motionEye, Docker, systemd).  Two networking details matter:

## 1. The camera's Wi-Fi

The camera is a Wi-Fi access point.  **Windows** connects to it (Settings → Wi-Fi → `Action Cam-xxxx`, password
`12345678`).  Windows then loses internet on that adapter, so for notifications you need a second link:
Ethernet for internet + the laptop Wi-Fi for the camera, or a USB Wi-Fi dongle (~$10) for the camera.

Windows lets both be connected at once; the camera network has no gateway to the internet, so Windows keeps routing
internet traffic over the other adapter automatically.

## 2. Reaching 192.168.1.1 from inside WSL2 (and getting UDP video back)

Pick one:

**a) Mirrored networking (recommended, Windows 11 22H2+)** – WSL shares the Windows network stack, so
`192.168.1.1` and the UDP stream just work and the dashboard is reachable on the Windows IP.
Create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
networkingMode=mirrored
dnsTunneling=true
autoProxy=true
```

then `wsl --shutdown` and start again.  Also allow inbound in the Windows firewall for WSL:
`New-NetFirewallHyperVRule -Name apexwatch -DisplayName apexwatch -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol TCP -LocalPorts 8080`
(PowerShell as admin) – and the same with `-Protocol UDP -LocalPorts 2224`.

**b) Default NAT networking** – outbound TCP to 192.168.1.1 works out of the box.  apexwatch sends a few
"hello" UDP packets to the camera first so the NAT creates a mapping and the camera's UDP video flows back in
(that is why `udp_port` can be anything).  If the stream still does not arrive, use `transport: tcp` in
config.yaml, or run apexwatch natively on Windows (docs/WINDOWS.md) and point motionEye in WSL at
`http://<windows-ip>:8080/stream.mjpg`.

To reach the WSL dashboard from the LAN/Tailscale under NAT mode, port-forward in PowerShell (admin):
`netsh interface portproxy add v4tov4 listenport=8080 listenaddress=0.0.0.0 connectport=8080 connectaddress=$(wsl hostname -I | %{$_.Trim()})`

## 3. USB (webcam / HDMI capture) in WSL2

USB devices need `usbipd-win`: `winget install usbipd`, then `usbipd list`, `usbipd bind --busid <id>` (admin,
once) and `usbipd attach --wsl --busid <id>` each boot.  Inside WSL the device appears as `/dev/video0`
(`sudo apt install v4l-utils; v4l2-ctl --list-devices`).

## 4. Keep it running

* WSL with systemd (`/etc/wsl.conf`: `[boot]\nsystemd=true`) → `scripts/install-linux.sh --service`.
* Make WSL start at logon: Task Scheduler → run `wsl.exe -d Ubuntu --exec /bin/true` at logon, or simply
  install apexwatch natively on Windows (docs/WINDOWS.md) and use WSL only for motionEye.
* Windows sleep stops everything – set the PC to never sleep when plugged in.

## 5. Tailscale

Install Tailscale on Windows (not inside WSL) in mirrored mode; or inside WSL (`curl -fsSL https://tailscale.com/install.sh | sh`)
in NAT mode with the portproxy above.  See docs/TAILSCALE.md.
