# Apexcam M80 Air – what the camera can do, and how apexwatch uses it

Sources: the official Apexcam M80 Air manuals (4K30 and 4K60 editions, apexcam.com), the Jieli Wi-Fi video SDK
documentation, and the open-source `jl-dv-viewer` interoperability client.  Things marked **verified** come from
those documents or from tests against a protocol simulator; things marked **assumed** must be confirmed with your
unit using `apexwatch probe`.

## Facts from the manual (verified)

| Item | Value |
|---|---|
| Video modes | 4K/60 (4K60 edition), 4K/30, 4K/30 (9:16), 1080P120, 1080P60, 1080P30 |
| Loop recording | Off / 1 min / 3 min / 5 min (overwrites the oldest file on the microSD card when full) |
| **Motion detection** | **none** – the camera has no motion-detection setting; apexwatch does it on the computer |
| Wi-Fi | camera is an access point; press the **Up/Wi-Fi** button; SSID `Action Cam-xxxx` (older firmware shows `Live DV`); password `12345678` |
| App | **Apex DV** (new manual) / **Live DV** (older manual, Android package `com.dlk.IPCamViewer`) – live preview, playback, settings, file download |
| Ports | Type-C USB (charging/data), micro-HDMI out (1080p) on the 4K30 edition, microSD (8–64 GB FAT32) |
| Power | removable 1350 mAh battery; the manual says: *when using the camera as a dashcam, remove the battery and use a 5V/1A charger* |
| Car Mode | On/Off – the camera powers on when external power is applied and off when it is removed |
| Auto power-off | Off / 1 / 3 / 5 min (default **3 min**) |
| Screensaver | 30 s / 1 min / 3 min |
| Date & time | synced from the app on connect (apexwatch does the same via `DATE_TIME`) |
| FM Version menu | shows brand / model / version / date (your `jl35ip79r_4.2.8` string lives here) |

`jl35…` is the fingerprint of a **Jieli (Zhuhai Jieli Technology) action-camera SoC**, the chip family behind the
Live DV / Apex DV / DVRunning apps.  Those apps all speak the same Wi-Fi protocol ("CTP"), which is what
`camera.type: jieli_ctp` implements.

## Camera settings for 24/7 operation (set these on the camera)

1. **Power Off → Off** (otherwise the camera shuts down after 3 minutes of "inactivity").
2. **Screensaver → 3 min** (the screen can sleep; streaming continues).
3. **Car Mode → On** – then the camera boots by itself whenever USB power returns after an outage.
4. **Loop Recording → 5 min** *only if you keep a microSD card in as a local backup*; apexwatch does not need the card.
   With no card the camera reports `SD_STATUS online=0` and still streams live video, which is exactly what we want.
5. Run from a **5V/1A–2A USB supply**; follow the manual and remove the battery for permanent installs (heat/swelling).
6. **Date Stamp → On** if you want burned-in timestamps (apexwatch also names files by time).
7. Press the **Up/Wi-Fi button** once after power-on so the access point is up.  On a power cycle the Wi-Fi may come
   back off; if your firmware does not remember it, a cheap smart plug that power-cycles + Car Mode gets the camera
   booted, and then a press is still needed – that is the one thing that cannot be automated from the computer side.
   (Check whether your firmware re-enables Wi-Fi automatically; some Jieli builds do.)

## How the live video reaches the computer

### Path A – Wi-Fi, Jieli CTP protocol (`camera.type: jieli_ctp`, default)

* The computer joins the camera's Wi-Fi; the camera is `192.168.1.1`.
* TCP **3333**: control.  apexwatch sends `APP_ACCESS`, syncs time, sends `OPEN_RT_STREAM {format:0,w,h,fps}` and a
  `CTP_KEEP_ALIVE` every 10 s (the camera advertises a 30–60 s timeout).
* Video: the camera sends JPEG frames chopped into 20-byte-header chunks over **UDP** to the computer; apexwatch
  reassembles them (`udp_port: 2224`).  A TCP variant on port **2229** exists in the SDK and is available with
  `transport: tcp` (**assumed**, untested on hardware).
* Resolution: the SDK documents live-stream sizes 640×480, 1280×720 and 1920×1080 (**verified** in docs);
  1280×720 at 25 fps ≈ 7–8 Mbit/s MJPEG.  Request what you like; the camera echoes what it actually uses and
  apexwatch logs it at start.
* The `format: 1` (H.264) stream exists in the SDK but is **not** implemented here (MJPEG is what motion detection and
  motionEye want anyway).

**Caveat:** the exact Apex DV build on firmware 4.2.8 has not been captured on the wire by the author.  The protocol
is the documented Jieli one and the simulator-based tests pass; `apexwatch probe` tells you in 10 seconds whether your
unit answers (it prints the camera's own NOTIFY state, including SSID, UUID, battery, SD and video parameters).

### Path B – USB (`camera.type: ffmpeg`, `url: /dev/video0` or `video=...`)

Many Jieli action cams show a *Mass Storage / PC Camera* chooser when plugged into a computer over USB.  The M80 Air
manual does not list it, so treat it as **assumed**.  If yours does, it appears as a UVC webcam (`/dev/video0` on
Linux, a DirectShow device on Windows) and `apexwatch probe` lists it.  USB has two advantages: it also powers the
camera, and the computer keeps its normal Wi-Fi/internet.  On WSL2 you need `usbipd-win` to pass the device through
(docs/WSL.md).

### Path C – HDMI (`camera.type: ffmpeg`, `url: /dev/video0`)

micro-HDMI out → a cheap USB HDMI capture stick (UVC).  Always works, highest quality, no Wi-Fi involved; the camera
must be in live-view/record mode for HDMI to output.  The 4K60 edition manual does not list an HDMI port – check your unit.

### Path D – RTSP / HTTP (`camera.type: ffmpeg`, `url: rtsp://...`)

Not documented for this camera; `apexwatch probe` checks port 554 anyway so other cameras you add later just work.

## Why "no SD card" still records 24/7

The camera never writes anything itself.  apexwatch keeps a rolling pre-roll buffer in memory, and when the motion
detector fires it writes pre-roll + motion + post-roll to disk on the computer, then fans the clip out to every
destination.  The camera's own loop-recording is irrelevant to this (the manual's "only the last N minutes are saved
when you press the shutter" behaviour only concerns the microSD card).
