"""Fake Jieli-DV camera for development and tests.

Implements the CTP control channel on TCP (default 3333) and streams synthetic
JPEG frames over UDP using the 20-byte chunk framing.  A "moving blob" can be
toggled to exercise motion detection.  Run standalone:

    python -m apexwatch.simulator.jieli_sim --port 3333 --udp-dest-port 2224

(If port 3333 is privileged/busy use another and set camera.ctp_port.)
"""
from __future__ import annotations

import argparse
import json
import logging
import socket
import struct
import threading
import time

from ..frames import make_test_jpeg
from ..sources.jieli_ctp import HDR, MAGIC, encode_ctp

log = logging.getLogger("jieli_sim")


class JieliSimulator:
    def __init__(self, host: str = "127.0.0.1", port: int = 3333, udp_dest_port: int = 2224, fps: int = 10,
                 width: int = 640, height: int = 360, chunk: int = 1400):
        self.host, self.port, self.udp_dest_port = host, port, udp_dest_port
        self.fps, self.width, self.height, self.chunk = fps, width, height, chunk
        self.motion = False          # when True the blob moves every frame
        self.blob_pos = [50, 50]
        self._stop = threading.Event()
        self._srv: socket.socket | None = None
        self.clients: list[socket.socket] = []
        self.frames_sent = 0
        self.keepalives = 0
        self.stream_to: tuple[str, int] | None = None
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._udp_hello = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._threads: list[threading.Thread] = []
        self.state_notifies = {
            "KEEP_ALIVE_INTERVAL": {"timeout": "60000"},
            "SD_STATUS": {"online": "0"},
            "BAT_STATUS": {"level": "4"},
            "UUID": {"uuid": "simulated-0000-0000-0000-aabbccddeeff"},
            "AP_SSID_INFO": {"ssid": "Action Cam-SIM", "pwd": "(null)"},
            "VIDEO_PARAM": {"w": "640", "h": "480", "format": "0", "fps": "25", "rate": "8000"},
            "DEV_FIRMWARE_VERSION": {"ver": "jl35ip79r_4.2.8-sim"},
        }

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((self.host, self.port))
        self._srv.listen(2)
        self._srv.settimeout(0.5)
        self.port = self._srv.getsockname()[1]
        # listen on 2228 for hole-punch hellos so we learn the client's real UDP port
        try:
            self._udp_hello.bind((self.host, 2228))
            self._udp_hello.settimeout(0.5)
            t = threading.Thread(target=self._hello_loop, daemon=True)
            t.start()
            self._threads.append(t)
        except OSError:
            pass
        t = threading.Thread(target=self._accept_loop, name="sim-accept", daemon=True)
        t.start()
        self._threads.append(t)
        log.info("simulator listening on %s:%d", self.host, self.port)

    def stop(self) -> None:
        self._stop.set()
        for c in list(self.clients):
            try:
                c.close()
            except OSError:
                pass
        if self._srv:
            self._srv.close()
        self._udp.close()
        self._udp_hello.close()

    def _hello_loop(self) -> None:
        while not self._stop.is_set():
            try:
                _, addr = self._udp_hello.recvfrom(64)
                self.stream_to = addr
                log.info("hello from %s -> streaming there", addr)
            except (socket.timeout, OSError):
                continue

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                c, addr = self._srv.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                return
            self.clients.append(c)
            threading.Thread(target=self._client, args=(c, addr), daemon=True).start()

    # -- CTP ------------------------------------------------------------------
    def _send(self, c: socket.socket, cmd: str, payload: dict | None) -> None:
        c.sendall(encode_ctp(cmd, payload))

    def _client(self, c: socket.socket, addr) -> None:
        log.info("client %s connected", addr)
        streaming = threading.Event()
        try:
            c.settimeout(90)
            while not self._stop.is_set():
                magic = self._recv(c, 4)
                if magic != MAGIC:
                    continue
                (clen,) = struct.unpack("<H", self._recv(c, 2))
                cmd = self._recv(c, clen).decode()
                (jlen,) = struct.unpack("<I", self._recv(c, 4))
                payload = json.loads(self._recv(c, jlen)) if jlen else {}
                param = payload.get("param", {}) if isinstance(payload, dict) else {}
                if cmd == "APP_ACCESS":
                    self._send(c, "APP_ACCESS", {"errno": 0, "op": "NOTIFY", "param": {"type": "0", "ver": param.get("ver", "0")}})
                    for k, v in self.state_notifies.items():
                        self._send(c, k, {"errno": 0, "op": "NOTIFY", "param": v})
                elif cmd == "OPEN_RT_STREAM":
                    w, h, fps = int(param.get("w", 640)), int(param.get("h", 360)), int(param.get("fps", 10))
                    self._send(c, "OPEN_RT_STREAM", {"errno": 0, "op": "NOTIFY",
                                                      "param": {"format": "0", "w": str(w), "h": str(h), "fps": str(fps), "rate": "8000"}})
                    if not streaming.is_set():
                        streaming.set()
                        dest = self.stream_to or (addr[0], self.udp_dest_port)
                        threading.Thread(target=self._stream_loop, args=(dest, streaming), daemon=True).start()
                elif cmd == "CLOSE_RT_STREAM":
                    streaming.clear()
                    self._send(c, "CLOSE_RT_STREAM", {"errno": 0, "op": "NOTIFY", "param": {"status": "0"}})
                elif cmd == "CTP_KEEP_ALIVE":
                    self.keepalives += 1
                    self._send(c, "CTP_KEEP_ALIVE", None)
                else:
                    self._send(c, cmd, {"errno": 0, "op": "NOTIFY", "param": param})
        except (ConnectionError, OSError, socket.timeout):
            pass
        finally:
            streaming.clear()
            log.info("client %s gone", addr)
            try:
                self.clients.remove(c)
            except ValueError:
                pass
            c.close()

    @staticmethod
    def _recv(c: socket.socket, n: int) -> bytes:
        b = bytearray()
        while len(b) < n:
            d = c.recv(n - len(b))
            if not d:
                raise ConnectionError
            b.extend(d)
        return bytes(b)

    # -- stream -----------------------------------------------------------
    def _stream_loop(self, dest: tuple[str, int], streaming: threading.Event) -> None:
        log.info("streaming UDP to %s", dest)
        seq = 0
        period = 1.0 / self.fps
        while streaming.is_set() and not self._stop.is_set():
            t0 = time.time()
            if self.motion:
                self.blob_pos[0] = (self.blob_pos[0] + 37) % max(1, self.width - self.width // 6)
                self.blob_pos[1] = (self.blob_pos[1] + 23) % max(1, self.height - self.height // 6)
            jpeg = make_test_jpeg(self.width, self.height, seq, tuple(self.blob_pos))
            self._send_frame(dest, jpeg, seq)
            seq += 1
            self.frames_sent += 1
            time.sleep(max(0.0, period - (time.time() - t0)))

    def _send_frame(self, dest: tuple[str, int], jpeg: bytes, seq: int) -> None:
        ts = int(time.time() * 1000) & 0x7FFFFFFF
        chunks = [jpeg[i:i + self.chunk] for i in range(0, len(jpeg), self.chunk)]
        off = 0
        datagram = bytearray()
        for i, body in enumerate(chunks):
            typ = 0x0002 | (0x0080 if i == len(chunks) - 1 else 0)
            datagram += HDR.pack(typ, len(body), seq, ts, off, 0) + body
            off += len(body)
            # pack ~3 chunks per datagram like the real camera does
            if len(datagram) > 4000 or i == len(chunks) - 1:
                try:
                    self._udp.sendto(bytes(datagram), dest)
                except OSError:
                    pass
                datagram = bytearray()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Fake Jieli-DV camera")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3333)
    ap.add_argument("--udp-dest-port", type=int, default=2224)
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--motion-every", type=float, default=20.0, help="seconds between simulated motion bursts (0=never)")
    ap.add_argument("--motion-length", type=float, default=5.0)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    sim = JieliSimulator(args.host, args.port, args.udp_dest_port, args.fps)
    sim.start()
    try:
        while True:
            if args.motion_every:
                time.sleep(args.motion_every)
                log.info("motion ON")
                sim.motion = True
                time.sleep(args.motion_length)
                sim.motion = False
                log.info("motion OFF")
            else:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        sim.stop()


if __name__ == "__main__":
    main()
