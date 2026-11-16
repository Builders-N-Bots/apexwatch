"""HTTP bridge: live MJPEG stream + snapshot + JSON API + dashboard.

Endpoints
  /                 dashboard (live view, events, status, arm/disarm)
  /stream.mjpg      multipart/x-mixed-replace MJPEG   <- point motion / motionEye here
  /snapshot.jpg     latest frame
  /health           200 "ok" when frames are flowing (503 otherwise)
  /api/status       JSON status
  /api/events       JSON recent events
  /api/arm  /api/disarm   (POST) toggle detection
  /api/test-notify  (POST) send a test notification to every destination
  /recordings/...   serves the recordings folder
"""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlparse

from ..frames import Frame, reencode_jpeg

if TYPE_CHECKING:
    from ..pipeline import Pipeline

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class LatestFrame:
    """Thread-safe holder for the most recent frame with a condition for stream clients."""

    def __init__(self) -> None:
        self.frame: Frame | None = None
        self.cond = threading.Condition()

    def set(self, f: Frame) -> None:
        with self.cond:
            self.frame = f
            self.cond.notify_all()

    def wait(self, last_seq: int, timeout: float = 2.0) -> Frame | None:
        with self.cond:
            if self.frame is None or self.frame.seq == last_seq:
                self.cond.wait(timeout)
            return self.frame


class BridgeServer:
    def __init__(self, pipeline: "Pipeline", bind: str = "0.0.0.0", port: int = 8080, username: str | None = None,
                 password: str | None = None, stream_fps: int = 0, stream_quality: int = 0):
        self.pipeline = pipeline
        self.latest = LatestFrame()
        self.bind, self.port = bind, port
        self.auth = base64.b64encode(f"{username}:{password}".encode()).decode() if username else None
        self.stream_fps = stream_fps
        self.stream_quality = stream_quality
        self.clients = 0
        self._srv: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def on_frame(self, f: Frame) -> None:
        self.latest.set(f)

    def start(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            bridge = server

            def log_message(self, fmt, *args):  # route to logging at DEBUG
                log.debug("http %s - %s", self.address_string(), fmt % args)

            # ---- helpers -----------------------------------------------------
            def _authorized(self) -> bool:
                if not self.bridge.auth:
                    return True
                h = self.headers.get("Authorization", "")
                if h == f"Basic {self.bridge.auth}":
                    return True
                self.send_response(HTTPStatus.UNAUTHORIZED)
                self.send_header("WWW-Authenticate", 'Basic realm="apexwatch"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False

            def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, obj, code: int = 200) -> None:
                self._send(code, json.dumps(obj, default=str).encode(), "application/json")

            # ---- routes ------------------------------------------------------
            def do_HEAD(self):  # noqa: N802
                self.do_GET()

            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    return
                path = urlparse(self.path).path
                p = self.bridge.pipeline
                try:
                    if path in ("/", "/index.html"):
                        self._send(200, (WEB_DIR / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
                    elif path == "/stream.mjpg" or path == "/stream":
                        self._stream()
                    elif path == "/snapshot.jpg":
                        f = self.bridge.latest.frame
                        if f is None:
                            self._send(503, b"no frame yet")
                        else:
                            self._send(200, f.jpeg, "image/jpeg")
                    elif path == "/health":
                        ok = p.healthy()
                        self._send(200 if ok else 503, b"ok" if ok else b"no video")
                    elif path == "/api/status":
                        self._json(p.status())
                    elif path == "/api/events":
                        self._json([e.as_dict() for e in reversed(p.recorder.events)])
                    elif path == "/api/notifications":
                        self._json(list(reversed(p.dispatcher.history)))
                    elif path.startswith("/recordings/"):
                        self._file(path[len("/recordings/"):])
                    else:
                        self._send(404, b"not found")
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_POST(self):  # noqa: N802
                if not self._authorized():
                    return
                path = urlparse(self.path).path
                p = self.bridge.pipeline
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                try:
                    if path == "/api/arm":
                        p.set_armed(True)
                        self._json({"armed": True})
                    elif path == "/api/disarm":
                        p.set_armed(False)
                        self._json({"armed": False})
                    elif path == "/api/test-notify":
                        res = p.test_notify()
                        self._json(res)
                    elif path == "/api/trigger":
                        p.manual_trigger(float(json.loads(body or b"{}").get("seconds", 0) or 0))
                        self._json({"triggered": True})
                    else:
                        self._send(404, b"not found")
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _file(self, rel: str) -> None:
                root = self.bridge.pipeline.recorder.data_dir.resolve()
                target = (root / unquote(rel)).resolve()
                if root not in target.parents and target != root:
                    self._send(403, b"forbidden")
                    return
                if not target.is_file():
                    self._send(404, b"not found")
                    return
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                size = target.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.end_headers()
                if self.command == "HEAD":
                    return
                with open(target, "rb") as f:
                    while True:
                        chunk = f.read(1 << 16)
                        if not chunk:
                            break
                        self.wfile.write(chunk)

            def _stream(self) -> None:
                b = self.bridge
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=apexframe")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                b.clients += 1
                last_seq = -1
                min_dt = 1.0 / b.stream_fps if b.stream_fps else 0.0
                last_sent = 0.0
                try:
                    while True:
                        f = b.latest.wait(last_seq)
                        if f is None or f.seq == last_seq:
                            if not b.pipeline.running:
                                break
                            continue
                        last_seq = f.seq
                        now = time.time()
                        if min_dt and now - last_sent < min_dt:
                            continue
                        last_sent = now
                        data = f.jpeg
                        if b.stream_quality:
                            data = reencode_jpeg(data, b.stream_quality)
                        self.wfile.write(b"--apexframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    b.clients -= 1

        self._srv = ThreadingHTTPServer((self.bind, self.port), Handler)
        self._srv.daemon_threads = True
        self._thread = threading.Thread(target=self._srv.serve_forever, name="http-bridge", daemon=True)
        self._thread.start()
        log.info("bridge listening on http://%s:%d/  (stream: /stream.mjpg)", self.bind, self.port)

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
