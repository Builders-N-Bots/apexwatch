"""Client for the Jieli "DV" Wi-Fi camera protocol (CTP control + chunked JPEG stream).

This is the protocol spoken by the Apex DV / Live DV family of companion apps
for Jieli-SoC action cameras and dash cams:

* Camera is a Wi-Fi access point, gateway 192.168.1.1.
* TCP 3333  - "CTP" control channel.  Length prefixed frames:
      "CTP:" | u16le cmd_len | cmd | u32le json_len | json
  JSON envelope: {"errno":0,"op":"PUT|GET|NOTIFY","param":{...}}
* After APP_ACCESS the camera pushes a burst of NOTIFY frames with its state
  (SSID, UUID, battery, SD card, video params, firmware ...).
* OPEN_RT_STREAM {"format":"0","w":..,"h":..,"fps":..} starts the live JPEG
  stream.  Video arrives as datagrams (UDP, default) each carrying 1..n chunks:
      u16le type (0x02 = chunk, |0x80 = last chunk of frame)
      u16le chunk_len
      i32le frame_seq, i32le frame_ts, i32le chunk_off, i32le reserved
      chunk bytes
  Reassemble per frame_seq ordered by chunk_off -> one JPEG.
* CTP_KEEP_ALIVE every ~10 s (camera advertises a 30-60 s timeout).

Reference: Jieli Wi-Fi video SDK docs (doc.zh-jieli.com) and the
jl-dv-viewer interoperability client (MIT).  Pure Python, no dependencies.
"""
from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import time
from typing import Callable

from .base import BaseSource, FrameCallback, SourceError

log = logging.getLogger(__name__)

MAGIC = b"CTP:"
HDR = struct.Struct("<HHiiii")  # type, chunk_len, frame_seq, frame_ts, chunk_off, reserved
HDR_LEN = HDR.size  # 20

# Ports documented by the Jieli SDK
PORT_CTP = 3333
PORT_TCP_STREAM = 2229
PORT_UDP_SEND = 2228
PORT_HTTP = 8080
PORT_DISCOVERY = 3889


def encode_ctp(cmd: str, payload: dict | None) -> bytes:
    c = cmd.encode("ascii")
    j = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return MAGIC + struct.pack("<H", len(c)) + c + struct.pack("<I", len(j)) + j


def envelope(op: str, param: dict | None = None, errno: int = 0) -> dict:
    return {"errno": errno, "op": op, "param": param or {}}


class CtpConnection:
    """Blocking CTP control connection with a background reader thread."""

    def __init__(self, host: str, port: int = PORT_CTP, timeout: float = 5.0):
        self.host, self.port = host, port
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(None)
        self._wlock = threading.Lock()
        self.closed = False
        self.state: dict[str, dict] = {}       # last NOTIFY param per command
        self.listeners: list[Callable[[str, dict | None], None]] = []
        self._acks: dict[str, threading.Event] = {}
        self._reader = threading.Thread(target=self._read_loop, name="ctp-reader", daemon=True)
        self._reader.start()

    # -- io ---------------------------------------------------------------
    def send(self, cmd: str, payload: dict | None) -> None:
        data = encode_ctp(cmd, payload)
        with self._wlock:
            self.sock.sendall(data)
        log.debug("ctp -> %s %s", cmd, payload)

    def request(self, cmd: str, payload: dict | None, timeout: float = 3.0) -> dict | None:
        ev = threading.Event()
        self._acks[cmd] = ev
        self.send(cmd, payload)
        ev.wait(timeout)
        self._acks.pop(cmd, None)
        return self.state.get(cmd)

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("CTP socket closed by camera")
            buf.extend(chunk)
        return bytes(buf)

    def _read_loop(self) -> None:
        try:
            while not self.closed:
                # resync on magic
                window = bytearray(self._recv_exact(4))
                while bytes(window) != MAGIC:
                    window = window[1:] + bytearray(self._recv_exact(1))
                (clen,) = struct.unpack("<H", self._recv_exact(2))
                if clen == 0 or clen > 64:
                    continue
                cmd = self._recv_exact(clen).decode("ascii", "replace")
                (jlen,) = struct.unpack("<I", self._recv_exact(4))
                if jlen > 1 << 20:
                    continue
                body = self._recv_exact(jlen) if jlen else b""
                payload: dict | None = None
                if body:
                    try:
                        payload = json.loads(body.decode("utf-8", "replace"))
                    except json.JSONDecodeError:
                        payload = {"raw": body.decode("utf-8", "replace")}
                log.debug("ctp <- %s %s", cmd, payload)
                if isinstance(payload, dict):
                    self.state[cmd] = payload
                else:
                    self.state.setdefault(cmd, {})
                ev = self._acks.get(cmd)
                if ev:
                    ev.set()
                for cb in list(self.listeners):
                    try:
                        cb(cmd, payload)
                    except Exception:
                        log.exception("ctp listener failed")
        except Exception as e:  # noqa: BLE001
            if not self.closed:
                log.debug("ctp reader ended: %s", e)
        finally:
            self.closed = True

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


class ChunkReassembler:
    """Reassembles the 20-byte-header chunk framing into complete JPEGs."""

    def __init__(self, on_jpeg: Callable[[bytes, int, int], None], max_pending: int = 6):
        self.on_jpeg = on_jpeg
        self.max_pending = max_pending
        self.pending: dict[int, dict[int, bytes]] = {}
        self.done_seq = -1 << 31
        self.bad = 0
        self.frames = 0

    def feed_datagram(self, data: bytes) -> None:
        pos, n = 0, len(data)
        while pos + HDR_LEN <= n:
            typ, clen, seq, ts, off, _res = HDR.unpack_from(data, pos)
            if (typ & 0x7F) != 0x02:
                # audio (type 1) or unknown: skip this datagram
                self.bad += 1
                return
            start = pos + HDR_LEN
            end = min(start + clen, n)
            if end <= start:
                return
            self._add(seq, ts, off, data[start:end], bool(typ & 0x80))
            pos = end

    def feed_stream(self, buf: bytearray) -> None:
        """Parse as many complete chunks as possible from a TCP byte buffer (in place)."""
        while len(buf) >= HDR_LEN:
            typ, clen, seq, ts, off, _res = HDR.unpack_from(buf, 0)
            if (typ & 0x7F) not in (0x01, 0x02) or clen == 0 or clen > 65535:
                # lost sync: drop one byte and retry
                del buf[0]
                self.bad += 1
                continue
            if len(buf) < HDR_LEN + clen:
                return
            body = bytes(buf[HDR_LEN:HDR_LEN + clen])
            del buf[:HDR_LEN + clen]
            if (typ & 0x7F) == 0x02:
                self._add(seq, ts, off, body, bool(typ & 0x80))

    def _add(self, seq: int, ts: int, off: int, body: bytes, last: bool) -> None:
        self.pending.setdefault(seq, {})[off] = body
        if last and seq > self.done_seq:
            chunks = self.pending.pop(seq)
            self.done_seq = seq
            for s in [s for s in self.pending if s < seq]:
                self.pending.pop(s, None)
            jpeg = b"".join(chunks[k] for k in sorted(chunks))
            if len(jpeg) > 4 and jpeg[0] == 0xFF and jpeg[1] == 0xD8:
                eoi = jpeg.rfind(b"\xff\xd9")
                if eoi > 0:
                    jpeg = jpeg[: eoi + 2]
                self.frames += 1
                self.on_jpeg(jpeg, seq, ts)
            else:
                self.bad += 1
        while len(self.pending) > self.max_pending:
            self.pending.pop(min(self.pending))


class JieliCtpSource(BaseSource):
    name = "jieli_ctp"

    def __init__(
        self,
        on_frame: FrameCallback,
        host: str = "192.168.1.1",
        ctp_port: int = PORT_CTP,
        udp_port: int = 2224,
        transport: str = "udp",
        width: int = 1280,
        height: int = 720,
        fps: int = 25,
        fmt: int = 0,
        keepalive_seconds: float = 10.0,
        stale_seconds: float = 5.0,
        **kw,
    ):
        super().__init__(on_frame, **kw)
        self.host, self.ctp_port, self.udp_port = host, ctp_port, udp_port
        self.transport = transport
        self.width, self.height, self.fps, self.fmt = width, height, fps, fmt
        self.keepalive_seconds = keepalive_seconds
        self.stale_seconds = stale_seconds
        self.ctp: CtpConnection | None = None

    # ------------------------------------------------------------------
    def handshake(self, ctp: CtpConnection) -> None:
        ctp.request("APP_ACCESS", envelope("PUT", {"ver": "20906", "type": "0"}))
        time.sleep(0.3)  # let the NOTIFY burst land so we can log camera info
        ctp.send("DATE_TIME", envelope("PUT", {"date": time.strftime("%Y%m%d%H%M%S")}))
        ctp.send("LANGUAGE", envelope("PUT", {"lag": "0"}))
        self.info = self.summarize_state(ctp.state)
        log.info("[jieli_ctp] camera: %s", self.info)

    @staticmethod
    def summarize_state(state: dict) -> dict:
        def p(cmd: str, key: str):
            v = state.get(cmd) or {}
            return (v.get("param") or {}).get(key)
        return {
            "ssid": p("AP_SSID_INFO", "ssid"),
            "uuid": p("UUID", "uuid"),
            "firmware": p("DEV_FIRMWARE_VERSION", "ver") or p("APP_ACCESS", "ver"),
            "battery_level": p("BAT_STATUS", "level"),
            "sd_online": p("SD_STATUS", "online"),
            "video_param": (state.get("VIDEO_PARAM") or {}).get("param"),
            "keepalive_timeout_ms": p("KEEP_ALIVE_INTERVAL", "timeout"),
            "notify_commands": sorted(state.keys()),
        }

    def _open_stream(self, ctp: CtpConnection) -> None:
        param = {"format": str(self.fmt), "w": str(self.width), "h": str(self.height), "fps": str(self.fps)}
        resp = ctp.request("OPEN_RT_STREAM", envelope("PUT", param), timeout=4.0)
        log.info("[jieli_ctp] OPEN_RT_STREAM -> %s", resp)
        if resp and resp.get("errno") not in (0, None):
            raise SourceError(f"camera refused OPEN_RT_STREAM: {resp}")

    def _run_once(self) -> None:
        ctp = CtpConnection(self.host, self.ctp_port)
        self.ctp = ctp
        try:
            self.handshake(ctp)
            if self.transport == "tcp":
                self._stream_tcp(ctp)
            else:
                self._stream_udp(ctp)
        finally:
            try:
                ctp.send("CLOSE_RT_STREAM", envelope("PUT", {}))
            except Exception:
                pass
            ctp.close()
            self.ctp = None

    # -- UDP transport ----------------------------------------------------
    def _stream_udp(self, ctp: CtpConnection) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        try:
            sock.bind(("", self.udp_port))
        except OSError:
            sock.bind(("", 0))
        local_port = sock.getsockname()[1]
        sock.settimeout(1.0)
        # Punch a hole (NAT/WSL2) and let the camera learn our address/port.
        for p in (PORT_UDP_SEND, PORT_TCP_STREAM, self.udp_port):
            try:
                sock.sendto(b"\x00", (self.host, p))
            except OSError:
                pass
        log.info("[jieli_ctp] UDP listening on %d", local_port)
        self._open_stream(ctp)
        ras = ChunkReassembler(lambda j, s, t: self._emit(j))
        self._loop(ctp, lambda: self._pump_udp(sock, ras), ras)
        sock.close()

    def _pump_udp(self, sock: socket.socket, ras: ChunkReassembler) -> bool:
        try:
            data, _ = sock.recvfrom(65535)
        except socket.timeout:
            return False
        except ConnectionResetError:
            # Windows reports an ICMP "port unreachable" (e.g. for a hole-punch packet) as an error
            # on the next recvfrom; it says nothing about the video stream, so keep listening.
            return False
        ras.feed_datagram(data)
        return True

    # -- TCP transport (port 2229, experimental) --------------------------
    def _stream_tcp(self, ctp: CtpConnection) -> None:
        s = socket.create_connection((self.host, PORT_TCP_STREAM), timeout=5)
        s.settimeout(1.0)
        log.info("[jieli_ctp] TCP stream socket connected to %s:%d", self.host, PORT_TCP_STREAM)
        self._open_stream(ctp)
        ras = ChunkReassembler(lambda j, st, t: self._emit(j))
        buf = bytearray()

        def pump() -> bool:
            try:
                d = s.recv(65536)
            except socket.timeout:
                return False
            if not d:
                raise ConnectionError("TCP stream closed")
            buf.extend(d)
            ras.feed_stream(buf)
            return True

        try:
            self._loop(ctp, pump, ras)
        finally:
            s.close()

    # -- common loop --------------------------------------------------------
    def _loop(self, ctp: CtpConnection, pump: Callable[[], bool], ras: ChunkReassembler) -> None:
        last_ka = time.time()
        last_data = time.time()
        first = True
        while not self.stopping():
            if ctp.closed:
                raise ConnectionError("CTP control channel closed")
            if pump():
                last_data = time.time()
                if first and ras.frames:
                    first = False
                    self.connected = True
                    log.info("[jieli_ctp] receiving video")
            now = time.time()
            if now - last_ka >= self.keepalive_seconds:
                ctp.send("CTP_KEEP_ALIVE", envelope("PUT", {}))
                last_ka = now
            if now - last_data > self.stale_seconds:
                raise SourceError(f"no video data for {self.stale_seconds:.0f}s")

    # -- helpers used by probe --------------------------------------------
    def status(self) -> dict:
        d = super().status()
        d["host"] = self.host
        d["transport"] = self.transport
        return d
