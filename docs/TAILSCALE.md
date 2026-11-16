# Private remote access with Tailscale

Nothing in apexwatch is exposed to the internet; you reach it over your tailnet only.

1. Install Tailscale on the monitoring computer and your phone/laptop (`tailscale up`).
2. Bind the dashboard to the tailnet only (config.yaml):
   ```yaml
   server:
     bind: 100.x.y.z     # the machine's Tailscale IP (tailscale ip -4), or keep 0.0.0.0 and set a username/password
     port: 8080
   ```
3. Open `http://<machine-name>:8080` (MagicDNS) from any device on the tailnet: live view, events, arm/disarm.
   motionEye: `http://<machine-name>:8765`.
4. Optional HTTPS with a real certificate and no port in the URL:
   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8080        # apexwatch
   tailscale serve --bg --https=8765 http://127.0.0.1:8765       # motionEye
   ```
5. ntfy over Tailscale: self-host ntfy on any tailnet machine (`docker run -p 80:80 binwiederhier/ntfy serve`) and
   set `url: http://<ntfy-machine>` in the ntfy destination; the phone app subscribes through Tailscale too –
   alerts never touch a third party.
6. Local folder destination on a NAS: mount the NAS over Tailscale (SMB/NFS) and use `type: local`, or use
   `type: command` with `scp`/`rsync` to a tailnet host.

Notes: the Wi-Fi link to the camera is isolated (no internet) – Tailscale must run on the machine's *other*
network interface (Ethernet / second Wi-Fi adapter / USB tethering).
