"""Game audio: the game's PipeWire output, captured from a null sink and encoded to Opus per viewer.

Wine (DW-Proton) plays through its native PipeWire driver. WirePlumber links the game's streams to
the default sink, which is `gk-game`, a null sink this module creates (lingering, so it outlives the
game host). ffmpeg records the sink's monitor through pipewire-pulse and encodes 20 ms Opus packets
in Ogg pages of one packet each, so each packet leaves the moment it is encoded.

GK_AUDIO_SOURCE overrides the input: a pulse source name, or `lavfi:<graph>` for a test tone."""

import asyncio
import logging
import shutil
from typing import AsyncIterator

from gk.config import Config

log = logging.getLogger(__name__)

SINK = "gk-game"
SINK_PROPS = (
    "{ factory.name=support.null-audio-sink node.name=gk-game node.description=gakumas "
    "media.class=Audio/Sink object.linger=true audio.rate=48000 audio.channels=2 audio.position=[FL FR] "
    "priority.session=2000 priority.driver=2000 monitor.channel-volumes=true }"
)
RATE = 48000
FRAME_MS = 20


async def _run(*cmd: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode(errors="replace")


async def ensure_sink() -> str | None:
    """Creates the gk-game null sink in the PipeWire daemon unless it exists. Returns an error or None."""
    if not shutil.which("pw-cli"):
        return "pw-cli not found"
    code, out = await _run("pw-cli", "ls", "Node")
    if code:
        return f"pw-cli ls: {out.strip()[-200:]}"
    if f'node.name = "{SINK}"' in out:
        return None
    code, out = await _run("pw-cli", "create-node", "adapter", SINK_PROPS)
    if code or "Error" in out:
        return f"pw-cli create-node: {out.strip()[-200:]}"
    log.info("created PipeWire null sink %s", SINK)
    return None


def opus_cmd(cfg: Config, kbps: int) -> list[str]:
    src = cfg.audio_source
    if src.startswith("lavfi:"):
        inp = ["-re", "-f", "lavfi", "-i", src[len("lavfi:"):]]
    else:
        # fragment_size: 10 ms of s16 stereo, so pulse hands over small chunks instead of its 2 s default.
        inp = ["-f", "pulse", "-fragment_size", str(RATE // 100 * 4), "-sample_rate", str(RATE), "-channels", "2",
               "-name", "gk-gamehost", "-i", src]
    return [
        "ffmpeg", "-loglevel", "error", "-nostdin", *inp,
        "-ac", "2", "-ar", str(RATE),
        "-c:a", "libopus", "-b:a", f"{kbps}k", "-application", "lowdelay", "-frame_duration", str(FRAME_MS),
        "-flush_packets", "1", "-f", "ogg", "-page_duration", str(FRAME_MS * 1000), "-",
    ]


async def ogg_packets(out: asyncio.StreamReader) -> AsyncIterator[tuple[bytes, bool]]:
    """Opus packets from an Ogg stream, without the OpusHead and OpusTags headers. Every one is a keyframe."""
    partial = b""
    while True:
        head = await out.readexactly(27)
        if head[:4] != b"OggS":
            raise asyncio.IncompleteReadError(head, None)
        lacing = await out.readexactly(head[26])
        body = await out.readexactly(sum(lacing))
        i = 0
        for n in lacing:
            partial += body[i:i + n]
            i += n
            if n < 255:
                packet, partial = partial, b""
                if packet and not packet.startswith((b"OpusHead", b"OpusTags")):
                    yield packet, True
