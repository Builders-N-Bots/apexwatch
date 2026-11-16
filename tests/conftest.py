import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class _Recorder(BaseHTTPRequestHandler):
    """Fake endpoint used as ntfy / Telegram / webhook target: records every request."""
    store: list = []

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.store.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "len": len(body),
                           "body": body[:200]})
        if "/bot" in self.path:  # telegram api shape
            out = json.dumps({"ok": True, "result": {}}).encode()
        else:
            out = json.dumps({"id": "x", "event": "message"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_POST = _handle
    do_PUT = _handle
    do_GET = _handle

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_http():
    _Recorder.store = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}", _Recorder.store
    srv.shutdown()
