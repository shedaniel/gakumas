import asyncio
import shutil
import subprocess

import pytest

from gk.config import Config
from gk.gamehost import audio


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_opus_packets_from_ffmpeg():
    cmd = audio.opus_cmd(Config(audio_source="lavfi:sine=440:duration=1"), 64)
    cmd.remove("-re")
    ogg = subprocess.run(cmd, capture_output=True, check=True).stdout

    async def parse():
        r = asyncio.StreamReader()
        r.feed_data(ogg)
        r.feed_eof()
        out = []
        try:
            async for packet, key in audio.ogg_packets(r):
                out.append((packet, key))
        except asyncio.IncompleteReadError:
            pass
        return out

    packets = asyncio.run(parse())
    assert 49 <= len(packets) <= 51  # 1 s of 20 ms frames
    assert all(key for _, key in packets)
    assert not any(p.startswith((b"OpusHead", b"OpusTags")) for p, _ in packets)


def test_gateway_audio_never_touches_video_keyframe_wait():
    from gk.gateway.app import MediaClient
    from gk.proto import FLAG_KEY, KIND_H264, KIND_OPUS, pack_media

    c = MediaClient(None, 1, {})
    c.offer(pack_media(KIND_H264, FLAG_KEY, 8, 8, 1.0, b"k"), KIND_H264, FLAG_KEY)
    c.offer(pack_media(KIND_OPUS, FLAG_KEY, 0, 0, 1.01, b"a"), KIND_OPUS, FLAG_KEY)
    c.offer(pack_media(KIND_H264, 0, 8, 8, 1.02, b"d"), KIND_H264, 0)
    assert c.q.qsize() == 3 and not c.need_key and c.kind == KIND_H264
