"""Game audio checks over /ws/media.

  audio.py viewer <ws url> <seconds> [out.opus] [--playout]
      Joins as a viewer with audio on (and a tiny JPEG video, to keep the encode cheap). Prints the
      Opus packet rate, capture→arrival age and arrival gaps, and writes the packets to an Ogg Opus
      file you can play or inspect (`ffmpeg -i out.opus -af volumedetect -f null -`).
      Add --playout to replay packet arrival times against the web scheduler using Node.
      e.g. audio.py viewer ws://127.0.0.1:7000/ws/media 10 /tmp/game.opus

  audio.py host
      A capture-only game host for a test gateway: no game, no display start, no input. Run a
      second gateway (`GK_PORT=7010 gk-gateway`), then `GK_PORT=7010 GK_AUDIO_SOURCE=lavfi:sine=440
      audio.py host`, then the viewer against :7010. Leaves gk-gamehost and the game alone.

Run with the server venv: server/.venv/bin/python tools/latency/audio.py …
"""

import asyncio
import json
from pathlib import Path
import statistics
import subprocess
import struct
import sys
import time
import urllib.parse
import zlib

import websockets

KIND_OPUS = 5
HEADER = struct.Struct("<BBHHd")


def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else r << 1
        table.append(r & 0xFFFFFFFF)
    return table


CRC = _crc_table()


def ogg_page(serial: int, seq: int, granule: int, packet: bytes, flags: int) -> bytes:
    lacing = [255] * (len(packet) // 255) + [len(packet) % 255]
    head = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, serial, seq, 0, len(lacing)) + bytes(lacing)
    page = bytearray(head + packet)
    crc = 0
    for b in page:
        crc = ((crc << 8) ^ CRC[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    page[22:26] = struct.pack("<I", crc)
    return bytes(page)


def write_opus(path: str, packets: list[bytes]) -> None:
    serial = zlib.crc32(path.encode())
    pages = [
        ogg_page(serial, 0, 0, b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0), 2),
        ogg_page(serial, 1, 0, b"OpusTags" + struct.pack("<I", 2) + b"gk" + struct.pack("<I", 0), 0),
    ]
    granule = 312
    for i, p in enumerate(packets):
        granule += 960  # 20 ms frames
        pages.append(ogg_page(serial, i + 2, granule, p, 4 if i == len(packets) - 1 else 0))
    with open(path, "wb") as f:
        f.write(b"".join(pages))


async def viewer(url: str, seconds: float, out: str | None, playout: bool = False) -> None:
    settings = {"codec": "jpeg", "fps": 5, "scale": 0.25, "jpegQuality": 20, "auto": False, "audio": True}
    packets, ages, arrivals = [], [], []
    async with websockets.connect(f"{url}?s={urllib.parse.quote(json.dumps(settings))}", max_size=None) as ws:
        t0 = time.time()
        while time.time() - t0 < seconds:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except TimeoutError:
                continue
            if isinstance(m, str):
                continue
            kind, _flags, _w, _h, ts = HEADER.unpack_from(m)
            await ws.send(json.dumps({"ack": ts}))
            if kind != KIND_OPUS:
                continue
            now = time.time()
            packets.append(m[HEADER.size:])
            ages.append((now - ts) * 1000)
            arrivals.append(time.monotonic())
    if not packets:
        print("no audio packets")
        return
    gaps = [(b - a) * 1000 for a, b in zip(arrivals, arrivals[1:])]
    span = arrivals[-1] - arrivals[0] or 1
    print(f"{len(packets)} packets, {len(packets) / span:.1f}/s, "
          f"{sum(map(len, packets)) * 8 / span / 1000:.0f} kbps")
    print(f"age ms: median {statistics.median(ages):.1f}, p90 {sorted(ages)[int(len(ages) * 0.9)]:.1f}, "
          f"max {max(ages):.1f}")
    if gaps:
        print(f"gap ms: median {statistics.median(gaps):.1f}, max {max(gaps):.1f}")
    if playout:
        subprocess.run(
            ["node", str(Path(__file__).with_name("audio_playout.mjs"))],
            input=json.dumps([at - arrivals[0] for at in arrivals]), text=True, check=True,
        )
    if out:
        write_opus(out, packets)
        print(f"wrote {out}")


async def host() -> None:
    from gk.config import CONFIG
    from gk.gamehost.capture import Capture
    from gk.proto import BUS_STREAM, envelope, pack_media

    ws_box: list = [None]

    async def on_frame(sid, kind, flags, data, size, ts):
        if ws_box[0] is not None:
            await ws_box[0].send(BUS_STREAM.pack(sid) + pack_media(kind, flags, size[0], size[1], ts, data))

    async def on_change():
        if ws_box[0] is not None:
            await ws_box[0].send(envelope("status", {"capture": cap.status()}))

    cap = Capture(CONFIG, on_frame, on_change)
    run = asyncio.create_task(cap.run())
    async with websockets.connect(CONFIG.bus_url + "?role=gamehost", max_size=None, compression=None) as ws:
        ws_box[0] = ws
        print(f"test host on {CONFIG.bus_url}, audio from {CONFIG.audio_source}", flush=True)
        async for raw in ws:
            if not isinstance(raw, str):
                continue
            msg = json.loads(raw)
            p = msg.get("payload") or {}
            if msg.get("topic") == "stream-open":
                cap.open(int(p["id"]), p.get("settings") or {})
            elif msg.get("topic") == "stream-settings":
                cap.configure(int(p["id"]), p.get("settings") or {})
            elif msg.get("topic") == "stream-close":
                cap.close(int(p["id"]))
    run.cancel()


def main() -> None:
    if sys.argv[1:2] == ["viewer"]:
        args = [arg for arg in sys.argv[4:] if arg != "--playout"]
        asyncio.run(viewer(sys.argv[2], float(sys.argv[3]), args[0] if args else None, "--playout" in sys.argv[4:]))
    elif sys.argv[1:2] == ["host"]:
        asyncio.run(host())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
