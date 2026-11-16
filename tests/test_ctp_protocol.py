import json
import struct

from apexwatch.sources.jieli_ctp import HDR, MAGIC, ChunkReassembler, encode_ctp


def test_encode_ctp_framing():
    data = encode_ctp("APP_ACCESS", {"errno": 0, "op": "PUT", "param": {"ver": "1", "type": "0"}})
    assert data[:4] == MAGIC
    clen = struct.unpack("<H", data[4:6])[0]
    assert data[6:6 + clen] == b"APP_ACCESS"
    jlen = struct.unpack("<I", data[6 + clen:10 + clen])[0]
    body = json.loads(data[10 + clen:10 + clen + jlen])
    assert body["op"] == "PUT" and body["param"]["ver"] == "1"
    assert encode_ctp("CTP_KEEP_ALIVE", None).endswith(b"\x00\x00\x00\x00")


def _chunks(jpeg: bytes, seq: int, size: int):
    parts = [jpeg[i:i + size] for i in range(0, len(jpeg), size)]
    out = []
    off = 0
    for i, p in enumerate(parts):
        typ = 0x02 | (0x80 if i == len(parts) - 1 else 0)
        out.append(HDR.pack(typ, len(p), seq, 1234, off, 0) + p)
        off += len(p)
    return out


def test_reassembler_multi_chunk_datagrams_and_padding():
    jpeg = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 20 + b"\xff\xd9"
    got = []
    r = ChunkReassembler(lambda j, s, t: got.append((s, j)))
    chunks = _chunks(jpeg, 7, 1400)
    # pack several chunks per datagram like the camera, add trailing padding after EOI chunk
    r.feed_datagram(b"".join(chunks[:3]))
    r.feed_datagram(b"".join(chunks[3:]) + b"\x00\x00")
    assert len(got) == 1 and got[0][0] == 7 and got[0][1] == jpeg


def test_reassembler_out_of_order_and_stale_drop():
    jpeg_a = b"\xff\xd8" + b"A" * 3000 + b"\xff\xd9"
    jpeg_b = b"\xff\xd8" + b"B" * 3000 + b"\xff\xd9"
    got = []
    r = ChunkReassembler(lambda j, s, t: got.append(s))
    a = _chunks(jpeg_a, 1, 1000)
    b = _chunks(jpeg_b, 2, 1000)
    r.feed_datagram(a[1])          # middle first
    r.feed_datagram(b[0])
    r.feed_datagram(a[0])
    r.feed_datagram(a[3])          # last chunk of A -> deliver A
    assert got == [1]
    r.feed_datagram(b[1]); r.feed_datagram(b[2]); r.feed_datagram(b[3])
    assert got == [1, 2]
    assert r.pending == {}


def test_reassembler_tcp_stream_resync():
    jpeg = b"\xff\xd8" + b"Z" * 2500 + b"\xff\xd9"
    got = []
    r = ChunkReassembler(lambda j, s, t: got.append(j))
    stream = bytearray(b"garbage!!" + b"".join(_chunks(jpeg, 3, 900)))
    r.feed_stream(stream)
    assert got == [jpeg]
