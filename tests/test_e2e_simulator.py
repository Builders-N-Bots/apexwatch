"""End-to-end: simulated Jieli camera -> CTP client -> detector -> recorder -> notifications -> HTTP bridge."""
import json
import socket
import time
import urllib.request

import pytest

from apexwatch.config import load_config
from apexwatch.simulator.jieli_sim import JieliSimulator


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def sim():
    s = JieliSimulator("127.0.0.1", 0, udp_dest_port=_free_port(), fps=10, width=640, height=360)
    s.start()
    yield s
    s.stop()


def test_pipeline_end_to_end(tmp_path, sim, fake_http):
    base, store = fake_http
    http_port = _free_port()
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(f"""
general: {{ name: simcam, data_dir: "{tmp_path.as_posix()}/rec" }}
camera: {{ type: jieli_ctp, host: 127.0.0.1, ctp_port: {sim.port}, udp_port: {sim.udp_dest_port}, width: 640, height: 360, fps: 10, stale_seconds: 4 }}
detection: {{ analysis_width: 160, min_changed_percent: 1.0, min_frames: 2 }}
recording: {{ pre_roll_seconds: 1, post_roll_seconds: 1, min_clip_seconds: 0.5, cooldown_seconds: 0, container: avi, encode: copy }}
notifications:
  retry_attempts: 1
  destinations:
    - {{ type: local, name: disk, path: "{tmp_path.as_posix()}/out" }}
    - {{ type: ntfy, name: ntfy, url: "{base}", topic: alerts }}
    - {{ type: webhook, name: hook, url: "{base}/hook" }}
server: {{ port: {http_port}, bind: 127.0.0.1 }}
""")
    cfg = load_config(cfg_path)
    from apexwatch.pipeline import Pipeline
    p = Pipeline(cfg)
    p.start()
    try:
        t0 = time.time()
        while not p.source.connected and time.time() - t0 < 15:
            time.sleep(0.2)
        assert p.source.connected, p.source.last_error
        assert p.source.info["ssid"] == "Action Cam-SIM"
        assert p.source.info["firmware"] == "jl35ip79r_4.2.8-sim"
        time.sleep(2.5)                      # learn background
        assert not p.motion
        # bridge serves snapshot/stream/status
        snap = urllib.request.urlopen(f"http://127.0.0.1:{http_port}/snapshot.jpg", timeout=5).read()
        assert snap[:2] == b"\xff\xd8"
        with urllib.request.urlopen(f"http://127.0.0.1:{http_port}/stream.mjpg", timeout=5) as r:
            chunk = r.read(20000)
        assert b"--apexframe" in chunk and b"Content-Type: image/jpeg" in chunk
        st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{http_port}/api/status", timeout=5).read())
        assert st["source"]["connected"] and st["fps"] > 5
        assert urllib.request.urlopen(f"http://127.0.0.1:{http_port}/health", timeout=5).status == 200
        # simulate 3 s of motion
        sim.motion = True
        time.sleep(3)
        assert p.motion or p.recorder.recording
        sim.motion = False
        t0 = time.time()
        while len(p.recorder.events) < 1 and time.time() - t0 < 20:
            time.sleep(0.2)
        assert p.recorder.events, "no event recorded"
        ev = p.recorder.events[0]
        assert ev.video_path.exists() and ev.duration >= 3
        # all destinations got it
        t0 = time.time()
        while p.dispatcher.stats["sent"] < 3 and time.time() - t0 < 20:
            time.sleep(0.2)
        assert p.dispatcher.stats == {"sent": 3, "failed": 0, "queued": 0}
        assert any(f.suffix == ".avi" for f in (tmp_path / "out").rglob("*"))
        assert {r["path"] for r in store} == {"/alerts", "/hook"}
        evs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{http_port}/api/events", timeout=5).read())
        assert evs[0]["id"] == ev.id
        assert sim.keepalives >= 0
    finally:
        p.stop()


def test_source_reconnects_after_camera_restart(sim):
    from apexwatch.sources import build_source
    frames = []
    src = build_source({"type": "jieli_ctp", "host": "127.0.0.1", "ctp_port": sim.port, "udp_port": sim.udp_dest_port,
                        "width": 640, "height": 360, "fps": 10, "stale_seconds": 2, "reconnect_min_seconds": 1,
                        "reconnect_max_seconds": 1}, frames.append)
    src.start()
    t0 = time.time()
    while len(frames) < 5 and time.time() - t0 < 10:
        time.sleep(0.1)
    assert len(frames) >= 5
    # kill the camera side
    for c in list(sim.clients):
        c.close()
    sim.clients.clear()
    n = len(frames)
    time.sleep(1)
    t0 = time.time()
    while len(frames) < n + 10 and time.time() - t0 < 15:
        time.sleep(0.2)
    src.stop()
    assert len(frames) >= n + 10, "did not resume after reconnect"
