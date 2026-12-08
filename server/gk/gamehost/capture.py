"""Screen capture: ffmpeg x11grab of the game window region.

Two outputs run side by side:
- the live stream for browsers: H.264, HEVC or VP9 from the VAAPI encoder (inter-frame, so a
  static screen costs a few hundred bytes per frame), or CPU JPEG, with settings that can change
  at runtime. The video codecs come out of ffmpeg in containers with length-prefixed frames
  (FLV for H.264/HEVC, IVF for VP9), so each frame leaves the moment it is encoded. H.264 and
  HEVC are rewritten to Annex B for the browsers;
- a low-rate JPEG snapshot for /api/frame.jpg and scripts.

Each stream with audio on also runs its own Opus encoder of the game's sound (see audio.py), so a
viewer turning audio on or off never restarts its video.

Wine runs without a window manager, so the game's top-level window is a direct child of the
root. When no game window is mapped the whole screen is captured at half size.
"""

import asyncio
import logging
import time
from dataclasses import asdict, dataclass, replace
from typing import AsyncIterator, Awaitable, Callable, Literal

from Xlib import X, display as xdisplay
from Xlib.error import XError

from gk.config import Config
from gk.gamehost import audio
from gk.proto import FLAG_KEY, FLAG_SNAPSHOT, KIND_H264, KIND_HEVC, KIND_JPEG, KIND_OPUS, KIND_VP9, SNAPSHOT_STREAM

log = logging.getLogger(__name__)

VAAPI_DEVICE = "/dev/dri/renderD128"
START = b"\x00\x00\x00\x01"
AUD = START + b"\x09\xf0"
SNAPSHOT_FPS = 2

FrameSink = Callable[[int, int, int, bytes, tuple[int, int], float], Awaitable[None]]  # stream id first


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    w: int
    h: int
    full: bool = False  # whole screen fallback


@dataclass(frozen=True)
class StreamSettings:
    codec: Literal["h264", "hevc", "vp9", "jpeg"] = "h264"
    fps: int = 30
    scale: float = 1.0
    bitrate_kbps: int = 2500  # video codec target; the ceiling when auto is on
    jpeg_quality: int = 5  # ffmpeg -q:v, 2 (best) .. 31
    auto: bool = True  # adapt bitrate (h264) or quality (jpeg) to congestion reports

    @staticmethod
    def parse(raw: dict, base: "StreamSettings") -> "StreamSettings":
        codec = raw.get("codec", base.codec)
        return StreamSettings(
            codec=codec if codec in ("h264", "hevc", "vp9", "jpeg") else base.codec,
            fps=min(60, max(5, int(raw.get("fps", base.fps)))),
            scale=min(1.0, max(0.25, float(raw.get("scale", base.scale)))),
            bitrate_kbps=min(20000, max(200, int(raw.get("bitrateKbps", base.bitrate_kbps)))),
            jpeg_quality=min(31, max(2, int(raw.get("jpegQuality", base.jpeg_quality)))),
            auto=bool(raw.get("auto", base.auto)),
        )

    def as_dict(self) -> dict:
        return {
            "codec": self.codec, "fps": self.fps, "scale": self.scale,
            "bitrateKbps": self.bitrate_kbps, "jpegQuality": self.jpeg_quality, "auto": self.auto,
        }


def find_game_region(d: xdisplay.Display) -> Region:
    root = d.screen().root
    for win in root.query_tree().children:
        try:
            attrs = win.get_attributes()
            if attrs.map_state != X.IsViewable or attrs.override_redirect:
                continue
            g = win.get_geometry()
            name = win.get_wm_name() or ""
            klass = win.get_wm_class() or ()
        except XError:
            continue
        if g.width < 200 or g.height < 200:
            continue
        if "gakumas" in name.lower() or any("gakumas" in c.lower() for c in klass):
            return Region(g.x, g.y, g.width - g.width % 2, g.height - g.height % 2)
    scr = d.screen()
    return Region(0, 0, scr.width_in_pixels, scr.height_in_pixels, full=True)


def out_size(region: Region, scale: float) -> tuple[int, int]:
    s = scale * (0.5 if region.full else 1.0)
    return max(64, int(region.w * s) // 2 * 2), max(64, int(region.h * s) // 2 * 2)


def _grab_args(cfg: Config, region: Region, fps: int) -> list[str]:
    return [
        "ffmpeg", "-loglevel", "error", "-nostdin",
        "-f", "x11grab", "-draw_mouse", "0", "-framerate", str(fps),
        "-video_size", f"{region.w}x{region.h}", "-grab_x", str(region.x), "-grab_y", str(region.y),
        "-i", cfg.display_name,
    ]


def _vaapi_cmd(cfg: Config, region: Region, s: StreamSettings, bitrate_kbps: int, codec: list[str],
               mux: str) -> list[str]:
    w, h = out_size(region, s.scale)
    vf = "format=nv12,hwupload" + (f",scale_vaapi=w={w}:h={h}" if (w, h) != (region.w, region.h) else "")
    return _grab_args(cfg, region, s.fps) + [
        "-vaapi_device", VAAPI_DEVICE, "-vf", vf, *codec,
        "-async_depth", "1", "-low_power", "1",
        "-g", str(s.fps * 4), "-rc_mode", "VBR",
        "-b:v", f"{bitrate_kbps}k", "-maxrate", f"{int(bitrate_kbps * 1.5)}k",
        "-flush_packets", "1", "-f", mux, "-",
    ]


def h264_cmd(cfg: Config, region: Region, s: StreamSettings, bitrate_kbps: int) -> list[str]:
    # High without B-frames: CABAC and 8x8 transforms, no reordering delay.
    return _vaapi_cmd(cfg, region, s, bitrate_kbps, ["-c:v", "h264_vaapi", "-profile:v", "high", "-bf", "0"], "flv")


def hevc_cmd(cfg: Config, region: Region, s: StreamSettings, bitrate_kbps: int) -> list[str]:
    return _vaapi_cmd(cfg, region, s, bitrate_kbps, ["-c:v", "hevc_vaapi", "-bf", "0"], "flv")


def vp9_cmd(cfg: Config, region: Region, s: StreamSettings, bitrate_kbps: int) -> list[str]:
    return _vaapi_cmd(cfg, region, s, bitrate_kbps, ["-c:v", "vp9_vaapi"], "ivf")


def jpeg_cmd(cfg: Config, region: Region, fps: int, scale: float, quality: int) -> list[str]:
    w, h = out_size(region, scale)
    vf = ["-vf", f"scale={w}:{h}"] if (w, h) != (region.w, region.h) else []
    return _grab_args(cfg, region, fps) + vf + ["-c:v", "mjpeg", "-q:v", str(quality), "-f", "image2pipe", "-"]


async def jpeg_frames(out: asyncio.StreamReader) -> AsyncIterator["Unit"]:
    buf = bytearray()
    while chunk := await out.read(1 << 16):
        buf += chunk
        while (end := buf.find(b"\xff\xd9")) >= 0:
            start = buf.find(b"\xff\xd8")
            if 0 <= start < end:
                yield bytes(buf[start:end + 2]), True
            del buf[:end + 2]


Unit = tuple[bytes, bool]  # one encoded frame, and whether it is a keyframe


def _length_prefixed(data: bytes) -> list[bytes]:
    nals, i = [], 0
    while i + 4 <= len(data):
        n = int.from_bytes(data[i:i + 4], "big")
        nals.append(data[i + 4:i + 4 + n])
        i += 4 + n
    return nals


def _avc_param_sets(record: bytes) -> list[bytes]:
    """SPS and PPS from an AVCDecoderConfigurationRecord."""
    out, i = [], 5
    for count_mask in (0x1F, 0xFF):
        count = record[i] & count_mask
        i += 1
        for _ in range(count):
            n = int.from_bytes(record[i:i + 2], "big")
            out.append(record[i + 2:i + 2 + n])
            i += 2 + n
    return out


def _hevc_param_sets(record: bytes) -> list[bytes]:
    """VPS, SPS and PPS from an HEVCDecoderConfigurationRecord."""
    out, i = [], 23
    for _ in range(record[22]):
        count = int.from_bytes(record[i + 1:i + 3], "big")
        i += 3
        for _ in range(count):
            n = int.from_bytes(record[i:i + 2], "big")
            out.append(record[i + 2:i + 2 + n])
            i += 2 + n
    return out


async def flv_units(out: asyncio.StreamReader) -> AsyncIterator[Unit]:
    """Annex B frames from FLV: legacy AVC tags, or enhanced-FLV 'hvc1' tags for HEVC.

    Keyframes always carry their parameter sets, so any keyframe can start a decoder."""
    await out.readexactly(13)
    params: list[bytes] = []
    while True:
        head = await out.readexactly(11)
        body = await out.readexactly(int.from_bytes(head[1:4], "big"))
        await out.readexactly(4)
        if head[0] != 9 or len(body) < 5:
            continue
        key = (body[0] >> 4) & 0x07 == 1
        if body[0] & 0x80:
            packet, fourcc = body[0] & 0x0F, body[1:5]
            if fourcc != b"hvc1" or packet not in (0, 1, 3):
                continue
            if packet == 0:
                params = _hevc_param_sets(body[5:])
                continue
            nals = _length_prefixed(body[8:] if packet == 1 else body[5:])
            has_params = any(n and (n[0] >> 1) & 0x3F in (32, 33, 34) for n in nals)
            prefix = b""
        else:
            if body[0] & 0x0F != 7:
                continue
            if body[1] == 0:
                params = _avc_param_sets(body[5:])
                continue
            nals = [n for n in _length_prefixed(body[5:]) if n and n[0] & 0x1F != 9]
            has_params = any(n[0] & 0x1F == 7 for n in nals)
            prefix = AUD
        if key and not has_params:
            nals = params + nals
        yield prefix + b"".join(START + n for n in nals if n), key


async def ivf_frames(out: asyncio.StreamReader) -> AsyncIterator[Unit]:
    head = await out.readexactly(32)
    await out.readexactly(int.from_bytes(head[6:8], "little") - 32)
    while True:
        frame_head = await out.readexactly(12)
        frame = await out.readexactly(int.from_bytes(frame_head[0:4], "little"))
        yield frame, is_vp9_keyframe(frame)


def is_vp9_keyframe(frame: bytes) -> bool:
    """Profile 0-2 uncompressed header: marker(2) profile(2) show_existing(1) frame_type(1, 0 = key)."""
    return bool(frame) and frame[0] >> 6 == 2 and not frame[0] & 0x08 and not frame[0] & 0x04


async def run_ffmpeg(cmd: list[str], units: Callable[[asyncio.StreamReader], AsyncIterator[Unit]],
                     emit: Callable[[bytes, bool], Awaitable[None]]) -> str:
    """Runs one encoder until it exits; returns what it wrote to stderr."""
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    assert proc.stdout and proc.stderr
    try:
        try:
            async for frame, key in units(proc.stdout):
                await emit(frame, key)
        except asyncio.IncompleteReadError:
            pass
        err = (await proc.stderr.read()).decode(errors="replace").strip()
        if err:
            log.warning("ffmpeg: %s", err[-500:])
        return err
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()


class Stream:
    """One viewer's encoder: its own settings, and adaptation fed by its own congestion reports.

    Adaptation keeps frame rate and latency first and gives up picture quality to do it: when
    frames take too long to get through, the bitrate drops straight to what the link delivered;
    at the bitrate floor, the picture gets smaller. Every change restarts the encoder (a fresh
    keyframe), so it probes back up slowly."""

    LAG_HIGH_MS = 300  # frames this long in flight mean the link is full
    DOWN_GAP = 3.0  # seconds between steps down
    UP_AFTER = 10.0  # seconds without pressure before stepping back up
    PROBE_AFTER = 8.0  # the same, before this stream has ever been pressured
    START_KBPS = 1000  # new streams start here and probe up, so a slow link never queues a big burst
    BITRATE_FLOOR = 150
    SMALL_FLOOR = 80  # once the picture is at its smallest
    SHRINK = (1.0, 0.75, 0.5)  # extra scale factors once the bitrate is at the floor

    AUDIO_RETRY = 5.0  # seconds between attempts while the audio source is missing

    def __init__(self, sid: int, settings: StreamSettings, audio_on: bool = False):
        self.id = sid
        self.settings = settings
        # Audio has its own encoder, so turning it on or off never restarts the video.
        self.audio = audio_on
        self.audio_task: asyncio.Task | None = None
        self.audio_window: list[tuple[float, int]] = []
        self.bitrate_kbps = min(settings.bitrate_kbps, self.START_KBPS)  # effective, after adaptation
        self.jpeg_quality = settings.jpeg_quality
        self.shrink = 0  # index into SHRINK
        self.out_size: tuple[int, int] = (0, 0)
        self.task: asyncio.Task | None = None
        self.restart = True
        self._calm_since = time.time()
        self._changed_at = 0.0
        self._settled = False
        self._window: list[tuple[float, int]] = []

    @property
    def effective(self) -> StreamSettings:
        """The settings the encoder actually runs with."""
        return replace(self.settings, scale=self.settings.scale * self.SHRINK[self.shrink])

    def configure(self, raw: dict) -> None:
        self.audio = bool(raw.get("audio", self.audio))
        new = StreamSettings.parse(raw, self.settings)
        if new != self.settings:
            self.settings = new
            self.bitrate_kbps = min(new.bitrate_kbps, max(self.bitrate_kbps, self.START_KBPS))
            self.jpeg_quality = new.jpeg_quality
            self.shrink = 0
            self.restart = True

    def congestion(self, lag_ms: int, goodput_kbps: int | None) -> None:
        """Called about every second with what the gateway saw for this viewer.

        Only lag counts: the gateway drops frames only once lag is high, and the frames it then
        skips while waiting for the next keyframe are a consequence, not new pressure."""
        s = self.settings
        if not s.auto:
            return
        now = time.time()
        up_after = self.UP_AFTER if self._settled else self.PROBE_AFTER
        if lag_ms > self.LAG_HIGH_MS:
            self._calm_since = now
            self._settled = True
            if now - self._changed_at < self.DOWN_GAP or not self._step_down(goodput_kbps):
                return
        elif now - self._calm_since > up_after and now - self._changed_at > up_after:
            self._calm_since = now
            if not self._step_up():
                return
        else:
            return
        self._changed_at = now
        self.restart = True
        log.info("stream %d adapts: bitrate %sk, q %s, scale x%s (lag %d ms, goodput %s kbps)", self.id,
                 self.bitrate_kbps, self.jpeg_quality, self.SHRINK[self.shrink], lag_ms, goodput_kbps)

    def _step_down(self, goodput_kbps: int | None) -> bool:
        if self.settings.codec == "jpeg":
            if self.jpeg_quality < 20:
                self.jpeg_quality = min(20, self.jpeg_quality + 4)
                return True
        elif self.bitrate_kbps > self.BITRATE_FLOOR:
            target = self.bitrate_kbps * 0.7
            if goodput_kbps:
                target = min(self.bitrate_kbps * 0.9, goodput_kbps * 0.8)
            self.bitrate_kbps = max(self.BITRATE_FLOOR, int(target))
            return True
        if self.shrink < len(self.SHRINK) - 1:
            self.shrink += 1
            return True
        if self.settings.codec != "jpeg" and self.bitrate_kbps > self.SMALL_FLOOR:
            self.bitrate_kbps = max(self.SMALL_FLOOR, int(self.bitrate_kbps * 0.75))
            return True
        return False

    def _step_up(self) -> bool:
        if self.settings.codec != "jpeg" and self.bitrate_kbps < self.BITRATE_FLOOR:
            self.bitrate_kbps = min(self.BITRATE_FLOOR, int(self.bitrate_kbps * 1.3))
            return True
        if self.shrink:
            self.shrink -= 1
            return True
        s = self.settings
        if s.codec == "jpeg" and self.jpeg_quality > s.jpeg_quality:
            self.jpeg_quality = max(s.jpeg_quality, self.jpeg_quality - 2)
            return True
        if s.codec != "jpeg" and self.bitrate_kbps < s.bitrate_kbps:
            self.bitrate_kbps = min(s.bitrate_kbps, int(self.bitrate_kbps * (1.3 if self._settled else 1.5)))
            return True
        return False

    def record(self, ts: float, nbytes: int) -> None:
        self._window.append((ts, nbytes))

    def status(self) -> dict:
        now = time.time()
        self._window = [(t, n) for t, n in self._window if now - t < 2.0]
        self.audio_window = [(t, n) for t, n in self.audio_window if now - t < 2.0]
        return {
            "audio": self.audio,
            "audioKbps": round(sum(n for _, n in self.audio_window) * 8 / 2.0 / 1000),
            "settings": self.settings.as_dict(),
            "effective": {"bitrateKbps": self.bitrate_kbps, "jpegQuality": self.jpeg_quality,
                          "scale": self.effective.scale},
            "size": list(self.out_size),
            "fps": round(len(self._window) / 2.0, 1),
            "kbps": round(sum(n for _, n in self._window) * 8 / 2.0 / 1000),
        }


class Capture:
    """Finds the game window and runs one encoder per open stream, plus the shared snapshot feed.

    Streams are opened and closed by the gateway, one per viewer; nothing is encoded without viewers."""

    def __init__(self, cfg: Config, on_frame: FrameSink, on_change):
        self.cfg = cfg
        self.on_frame = on_frame
        self.on_change = on_change
        self.region: Region | None = None
        self.streams: dict[int, Stream] = {}
        self.audio_error: str | None = None
        self._wake = asyncio.Event()

    def open(self, sid: int, raw: dict) -> None:
        if sid in self.streams:
            self.streams[sid].configure(raw)
        else:
            self.streams[sid] = Stream(sid, StreamSettings.parse(raw, StreamSettings()), bool(raw.get("audio")))
        self._wake.set()

    def close(self, sid: int) -> None:
        st = self.streams.pop(sid, None)
        if st and st.task:
            st.task.cancel()
        if st and st.audio_task:
            st.audio_task.cancel()
        self._wake.set()

    def close_all(self) -> None:
        for sid in list(self.streams):
            self.close(sid)

    def configure(self, sid: int, raw: dict) -> None:
        if st := self.streams.get(sid):
            st.configure(raw)
            self._wake.set()

    def congestion(self, sid: int, lag_ms: int, goodput_kbps: int | None) -> None:
        if st := self.streams.get(sid):
            st.congestion(lag_ms, goodput_kbps)
            if st.restart:
                self._wake.set()

    def status(self) -> dict:
        r = self.region
        return {
            "region": asdict(r) if r else None,
            "audio": {"source": self.cfg.audio_source, "error": self.audio_error},
            "streams": {str(sid): st.status() for sid, st in self.streams.items()},
        }

    async def _stream(self, st: Stream, region: Region) -> None:
        s = st.effective
        size = out_size(region, s.scale)
        st.out_size = size
        kind, cmd, units = {
            "h264": (KIND_H264, h264_cmd, flv_units),
            "hevc": (KIND_HEVC, hevc_cmd, flv_units),
            "vp9": (KIND_VP9, vp9_cmd, ivf_frames),
        }.get(s.codec, (KIND_JPEG, None, jpeg_frames))

        async def emit(frame: bytes, key: bool) -> None:
            ts = time.time()
            st.record(ts, len(frame))
            await self.on_frame(st.id, kind, FLAG_KEY if key else 0, frame, size, ts)

        log.info("stream %d: %s, bitrate %sk, q %s", st.id, s, st.bitrate_kbps, st.jpeg_quality)
        if cmd:
            await run_ffmpeg(cmd(self.cfg, region, s, st.bitrate_kbps), units, emit)
        else:
            await run_ffmpeg(jpeg_cmd(self.cfg, region, s.fps, s.scale, st.jpeg_quality), units, emit)

    async def _audio(self, st: Stream) -> None:
        """This viewer's Opus encoder, kept running (and retried) while its audio is on."""
        while True:
            if not self.cfg.audio_source.startswith("lavfi:"):
                self.audio_error = await audio.ensure_sink()

            async def emit(packet: bytes, _key: bool) -> None:
                ts = time.time()
                st.audio_window.append((ts, len(packet)))
                self.audio_error = None
                await self.on_frame(st.id, KIND_OPUS, FLAG_KEY, packet, (0, 0), ts)

            log.info("stream %d: audio from %s", st.id, self.cfg.audio_source)
            started = time.time()
            err = await run_ffmpeg(audio.opus_cmd(self.cfg, self.cfg.audio_kbps), audio.ogg_packets, emit)
            if err:
                self.audio_error = err[-200:]
            if time.time() - started < Stream.AUDIO_RETRY:
                await asyncio.sleep(Stream.AUDIO_RETRY)

    async def _snapshots(self, region: Region) -> None:
        size = out_size(region, 1.0)

        async def emit(jpg: bytes, _key: bool) -> None:
            await self.on_frame(SNAPSHOT_STREAM, KIND_JPEG, FLAG_SNAPSHOT | FLAG_KEY, jpg, size, time.time())

        await run_ffmpeg(jpeg_cmd(self.cfg, region, SNAPSHOT_FPS, 1.0, 4), jpeg_frames, emit)

    async def run(self) -> None:
        d: xdisplay.Display | None = None
        snapshots: asyncio.Task | None = None
        pending: Region | None = None
        while True:
            try:
                if d is None:
                    d = xdisplay.Display(self.cfg.display_name)
                region = find_game_region(d)
            except Exception as e:  # display not up yet, or it went away
                log.debug("capture: no display (%s)", e)
                d = None
                region = None
            if region != self.region and region != pending:
                pending = region  # windows flicker during resizes; wait one more poll
            else:
                pending = None
                moved = region != self.region
                if moved or (snapshots and snapshots.done()):
                    if snapshots:
                        snapshots.cancel()
                    snapshots = asyncio.create_task(self._snapshots(region)) if region else None
                    if moved:
                        log.info("game window %s", region)
                self.region = region
                changed = moved
                for st in self.streams.values():
                    if st.audio and not st.audio_task:
                        st.audio_task = asyncio.create_task(self._audio(st))
                        changed = True
                    elif not st.audio and st.audio_task:
                        st.audio_task.cancel()
                        st.audio_task = None
                    if st.task and (moved or st.restart):
                        st.task.cancel()
                        st.task = None
                    if region and (not st.task or st.task.done()):
                        st.restart = False
                        st.task = asyncio.create_task(self._stream(st, region))
                        changed = True
                if changed:
                    await self.on_change()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1.0)
            except TimeoutError:
                pass
