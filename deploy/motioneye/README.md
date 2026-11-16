# motionEye with apexwatch

1. Start motionEye (docker compose service `motioneye`, or `pip install motioneye` per its docs).
2. Open `http://<host>:8765` (admin, empty password), **Add Camera**:
   - Camera Type: **Network Camera**
   - URL: `http://<host-ip>:8080/stream.mjpg`  (the apexwatch bridge; use the Docker host's LAN/Tailscale IP, not 127.0.0.1, from inside the container)
   - Leave username/password empty unless you set `server.username/password` in config.yaml.
3. Motion detection in motionEye is optional (apexwatch already records); if you use motionEye's own
   detection + recording, forward its clips through apexwatch's fan-out:
   **Motion Notifications → Run A Command (end of motion)**: `/opt/apexwatch/scripts/motion-hook.sh %f`
   (inside the container the repo is mounted at `/opt/apexwatch`; install the venv there or point BIN to `apexwatch`.)
4. Expose motionEye over Tailscale: `tailscale serve --bg --https=8765 http://127.0.0.1:8765` (see docs/TAILSCALE.md).
