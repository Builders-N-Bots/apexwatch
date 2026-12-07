import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from apexwatch.frames import Frame, make_test_jpeg
from apexwatch.notify import Dispatcher, Notification, build_destinations
from apexwatch.record import Recorder
from apexwatch.record.avi import AviMjpegWriter


def _feed(rec, n, motion, start_ts, fps=10, blob=(50, 50)):
    ts = start_ts
    for i in range(n):
        rec.push(Frame(make_test_jpeg(320, 240, i, blob), ts=ts), motion, 5.0 if motion else 0.0)
        ts += 1 / fps
    return ts


def _wait_events(rec, n=1, timeout=30):
    t0 = time.time()
    while len(rec.events) < n and time.time() - t0 < timeout:
        time.sleep(0.1)
    return rec.events


@pytest.mark.parametrize("container,encode", [("mp4", "h264"), ("mkv", "copy"), ("avi", "copy")])
def test_recorder_event_mode_with_pre_and_post_roll(tmp_path, container, encode):
    if container != "avi" and not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg missing")
    done = threading.Event()
    rec = Recorder({"pre_roll_seconds": 2, "post_roll_seconds": 1, "max_clip_seconds": 60, "min_clip_seconds": 0.5,
                    "cooldown_seconds": 0, "container": container, "encode": encode, "snapshot": True},
                   tmp_path, "cam", lambda ev: done.set())
    ts = _feed(rec, 30, False, 1000.0)          # 3 s quiet -> ring holds last 2 s (20 frames)
    ts = _feed(rec, 20, True, ts)               # 2 s motion
    _feed(rec, 15, False, ts)                   # 1.5 s quiet -> post-roll (1 s) elapses
    assert done.wait(60)
    ev = rec.events[0]
    assert ev.video_path and ev.video_path.exists() and ev.video_path.stat().st_size > 1000
    assert ev.snapshot_path and ev.snapshot_path.exists()
    assert 4.0 <= ev.duration <= 5.5          # ~2 s pre + 2 s motion + 1 s post
    assert ev.frames >= 50
    if shutil.which("ffprobe"):
        r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries",
                            "stream=nb_read_frames,codec_name", "-of", "csv=p=0", str(ev.video_path)],
                           capture_output=True, text=True)
        codec, nframes = r.stdout.strip().split(",")
        assert int(nframes) >= 45
        assert codec == ("h264" if encode == "h264" else "mjpeg")


def test_recorder_fixed_mode_and_cooldown(tmp_path):
    rec = Recorder({"mode": "fixed", "fixed_seconds": 1, "pre_roll_seconds": 0, "min_clip_seconds": 0,
                    "cooldown_seconds": 2, "container": "avi", "encode": "copy", "snapshot": False},
                   tmp_path, "cam", lambda ev: None)
    ts = _feed(rec, 40, True, 0.0)    # 4 s continuous motion: clip 1 (0-1 s), cooldown 2 s, clip 2 (3-4 s)
    _feed(rec, 5, False, ts)
    evs = _wait_events(rec, 2, 10)
    assert len(evs) == 2
    assert all(0.8 <= e.duration <= 1.3 for e in evs)
    assert evs[1].started - evs[0].ended >= 2.0


def test_avi_writer_is_readable(tmp_path):
    p = tmp_path / "x.avi"
    w = AviMjpegWriter(p, 320, 240, 10)
    for i in range(12):
        w.write(make_test_jpeg(320, 240, i))
    w.close()
    data = p.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"AVI "
    if shutil.which("ffprobe"):
        r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames",
                            "-of", "csv=p=0", str(p)], capture_output=True, text=True)
        assert r.stdout.strip() == "12"


def test_dispatcher_fans_out_to_every_destination(tmp_path, fake_http):
    base, store = fake_http
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00" * 5000)
    snap = tmp_path / "clip.jpg"
    snap.write_bytes(make_test_jpeg(64, 48))
    out1, out2 = tmp_path / "out1", tmp_path / "out2"
    dests = build_destinations([
        {"type": "local", "name": "disk-a", "path": str(out1)},
        {"type": "local", "name": "disk-b", "path": str(out2), "mode": "link", "subfolder_by_date": False},
        {"type": "ntfy", "name": "ntfy", "url": base, "topic": "t1"},
        {"type": "ntfy", "name": "ntfy-snap", "url": base, "topic": "t2", "attach": "snapshot"},
        {"type": "webhook", "name": "hook", "url": base + "/hook", "include_file": "video"},
        {"type": "command", "name": "cmd", "command": [sys.executable, "-c", "import sys; print(sys.argv[1])", "{video}"]},
        {"type": "telegram", "name": "disabled-one", "enabled": False, "bot_token": "", "chat_ids": []},
    ])
    assert [d.name for d in dests] == ["disk-a", "disk-b", "ntfy", "ntfy-snap", "hook", "cmd"]
    d = Dispatcher(dests, retry_attempts=1, retry_backoff=0, queue_file=tmp_path / "q.jsonl")
    n = Notification(title="t", message="m", event_id="e1", timestamp=time.time(), video=video, snapshot=snap)
    res = d.dispatch_sync(n)
    d.shutdown()
    assert all(ok for _, ok, _ in res), res
    assert any(p.name == "clip.mp4" for p in out1.rglob("*"))
    assert (out2 / "clip.mp4").exists() and (out2 / "clip.jpg").exists()
    paths = [r["path"] for r in store]
    assert "/t1" in paths and "/t2" in paths and "/hook" in paths
    t1 = next(r for r in store if r["path"] == "/t1")
    assert t1["headers"].get("Filename") == "clip.mp4" and t1["len"] == 5000
    assert d.stats["sent"] == 6 and d.stats["failed"] == 0


def test_dispatcher_persists_failures_and_retries_on_start(tmp_path):
    q = tmp_path / "q.jsonl"
    dests = build_destinations([{"type": "ntfy", "name": "dead", "url": "http://127.0.0.1:1", "topic": "x"}])
    d = Dispatcher(dests, retry_attempts=2, retry_backoff=0, queue_file=q)
    res = d.dispatch_sync(Notification(title="t", message="m", event_id="e", timestamp=1.0))
    d.shutdown()
    assert not res[0][1]
    assert q.exists() and d.stats["queued"] == 1
    d2 = Dispatcher(dests, retry_attempts=1, retry_backoff=0, queue_file=q)
    assert d2.retry_queue() == 1
    d2.shutdown()


def test_telegram_sends_video_then_photo(tmp_path, fake_http, monkeypatch):
    base, store = fake_http
    from apexwatch.notify import telegram
    video = tmp_path / "v.mp4"; video.write_bytes(b"v" * 100)
    snap = tmp_path / "s.jpg"; snap.write_bytes(b"s" * 10)
    t = telegram.TelegramDestination({"bot_token": "123:abc", "chat_ids": [1, 2], "always_send_snapshot": True})
    t.api = f"{base}/bot123:abc"
    r = t.send(Notification(title="a", message="b", event_id="e", timestamp=1.0, video=video, snapshot=snap))
    assert r == "sent to 2 chat(s)"
    assert [s["path"].rsplit("/", 1)[1] for s in store] == ["sendVideo", "sendPhoto"] * 2
