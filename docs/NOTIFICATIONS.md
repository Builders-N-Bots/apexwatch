# Notification destinations

Every enabled destination receives every event.  There is no limit – list as many as you want, of any type,
including several of the same type.  Deliveries run in parallel; each is retried with backoff; anything that still
fails is queued on disk (`recordings/notify-queue.jsonl`) and re-sent on the next start.

`apexwatch test-notify` sends a test message everywhere; the dashboard has the same button.

## Telegram
1. Talk to **@BotFather** → `/newbot` → copy the token.
2. Start a chat with your bot (or add it to a group), send any message, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and read `chat.id`.
3. ```yaml
   - type: telegram
     bot_token: "${TELEGRAM_BOT_TOKEN}"
     chat_ids: ["123456789", "-100987654321"]
   ```
   Clips ≤ 50 MB are sent as video (streamable in the chat); otherwise the snapshot is sent with the text.

## ntfy
```yaml
- type: ntfy
  url: https://ntfy.sh          # or your own server
  topic: my-secret-topic-name
  token: "tk_..."               # if the server requires auth
  attach: video                 # video | snapshot | none  (ntfy.sh allows ~15 MB attachments; self-hosted is configurable)
  priority: 4
```

## Local folder / NAS / synced folder
```yaml
- type: local
  path: /mnt/nas/cam           # anything mounted: USB disk, SMB/NFS share, Syncthing/Dropbox/OneDrive folder
  mode: copy                   # copy | move | link
```
Recordings are *always* written to `general.data_dir` first; `local` destinations are additional copies.

## E-mail
```yaml
- type: email
  host: smtp.gmail.com
  port: 587
  username: you@gmail.com
  password: "${SMTP_PASS}"     # Gmail: Google Account → Security → App passwords
  from: you@gmail.com
  to: [you@gmail.com, partner@example.com]
  attach_video: true           # subject to max_attachment_mb (Gmail limit 25 MB)
```

## Google Drive
Option 1 – built-in OAuth uploader (no extra software):
1. Google Cloud Console → new project → **Enable** "Google Drive API" → **OAuth consent screen** (External, add
   yourself as a test user) → **Credentials → Create → OAuth client ID → Desktop app** → copy client id/secret.
2. ```yaml
   - type: gdrive
     client_id: "${GDRIVE_CLIENT_ID}"
     client_secret: "${GDRIVE_CLIENT_SECRET}"
     folder_id: "1AbC..."        # from the folder URL; null = My Drive root
   ```
3. `apexwatch gdrive-auth` once (opens a browser; on a headless box copy the URL to any browser on the same machine
   or forward port 8765 with ssh -L).  The refresh token is stored in `~/.config/apexwatch/gdrive-token.json`.

Option 2 – rclone (`rclone config` → Google Drive → `gdrive`):
```yaml
- type: rclone
  remote: "gdrive:apexcam"
```
rclone also covers OneDrive, Dropbox, S3, Backblaze, SFTP, SMB …

## Webhook / command
```yaml
- type: webhook
  url: https://discord.com/api/webhooks/...   # or Home Assistant /api/webhook/<id>, n8n, Gotify ...
  include_file: snapshot
- type: command
  command: ["rsync", "-a", "{video}", "user@nas:/cam/"]
```

## Forwarding motion/motionEye recordings through the same fan-out
`apexwatch notify --file /path/to/clip.mp4 [--snapshot x.jpg]` sends an external file everywhere.
motion: `on_movie_end /opt/apexwatch/scripts/motion-hook.sh %f`.  motionEye: *Run A Command* (end of motion) with
the same script.  `--only telegram --only usb-disk` limits a call to some destinations.
