"""Wire format shared by the gateway, the game host and the web UI (see web/src/lib/proto.ts).

Text messages are JSON envelopes: {"topic", "seq", "ts", "payload"}.
Binary messages are media: a 14-byte little-endian header, then the payload.
  u8 kind (1 = JPEG frame, 2 = H.264 access unit in Annex B, 3 = VP9 frame as IVF carries it,
          4 = HEVC access unit in Annex B, 5 = one Opus packet, 48 kHz stereo, 20 ms; width and height 0),
  u8 flags (bit0 keyframe, bit1 snapshot: a low-rate JPEG for /api/frame.jpg, never sent to browsers),
  u16 width, u16 height, f64 capture time (unix seconds)
"""

import itertools
import json
import math
import struct
import time
from typing import Any

MEDIA_HEADER = struct.Struct("<BBHHd")
# Game host -> gateway media is prefixed with the stream it belongs to (one stream per viewer).
BUS_STREAM = struct.Struct("<I")
SNAPSHOT_STREAM = 0
KIND_JPEG = 1
KIND_H264 = 2
KIND_VP9 = 3
KIND_HEVC = 4
KIND_OPUS = 5
FLAG_KEY = 1
FLAG_SNAPSHOT = 2

_seq = itertools.count(1)


def _finite(x: Any) -> Any:
    """NaN / ±inf as null: json.dumps would write bare NaN, which a browser's JSON.parse rejects (the whole
    message is lost)."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    return x


def envelope(topic: str, payload: Any, **extra: Any) -> str:
    msg = {"topic": topic, "seq": next(_seq), "ts": time.time(), "payload": payload, **extra}
    try:
        return json.dumps(msg, allow_nan=False)
    except ValueError:
        return json.dumps(_finite(msg), allow_nan=False)


def pack_media(kind: int, flags: int, width: int, height: int, ts: float, data: bytes) -> bytes:
    return MEDIA_HEADER.pack(kind, flags, width, height, ts) + data


def unpack_media_header(buf: bytes) -> tuple[int, int, int, int, float]:
    return MEDIA_HEADER.unpack_from(buf)
