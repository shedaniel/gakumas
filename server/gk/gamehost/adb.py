"""Android ADB backend for gk-gamehost via scrcpy-server.

Replaces X11 (XServer / Game / Capture / Injector) when GK_BACKEND=adb:
- AdbDisplay: ADB device discovery, health polling, optional `wm size` override/reset.
- AdbGame: wakes the phone, launches/monitors/force-stops the game package.
- AdbCapture: runs scrcpy-server on the phone, passes hardware H.264 Annex-B (and optional Opus)
  to browser viewers, decodes BGR frames via a persistent ffmpeg pipe normalized to canonical
  540x960 (portrait) / 960x540 (landscape), and serves lossless BGR crops over a local Unix socket
  so gk-perception and gk-actions run headless with <5ms frame grabs and zero X11 dependency.
- AdbInjector: injects sub-15ms touch/key events over the scrcpy control socket (with adb shell
  fallback) and translates mouse-wheel events into zero-fling touch drags (80ms pre-release hold).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import queue
import random
import re
import shlex
import socket
import struct
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from gk.config import Config
from gk.gamehost.capture import (
    AUD,
    FrameSink,
    Region,
    SNAPSHOT_FPS,
    START,
    Stream,
    StreamSettings,
)
from gk.gamehost.game import GameState
from gk.proto import FLAG_KEY, FLAG_SNAPSHOT, KIND_H264, KIND_JPEG, KIND_OPUS, SNAPSHOT_STREAM

log = logging.getLogger(__name__)

SCRCPY_VERSION = "5.0.1"
SCRCPY_REMOTE_PATH = "/data/local/tmp/scrcpy-server.jar"
SCRCPY_SYSTEM_PATHS = (
    Path("/usr/share/scrcpy/scrcpy-server"),
    Path("/usr/local/share/scrcpy/scrcpy-server"),
)

CANONICAL_PORTRAIT = (540, 960)
CANONICAL_LANDSCAPE = (960, 540)

NAVBAR_GESTURAL_OVERLAY = "com.android.internal.systemui.navbar.gestural"
NAVBAR_THREEBUTTON_OVERLAY = "com.android.internal.systemui.navbar.threebutton"
COLOROS_HIDE_NAVBAR_SETTING = "hide_navigationbar_enable"

# scrcpy v5.0.1 Streamer.java packet flags (64-bit big-endian ptsAndFlags)
PACKET_FLAG_SESSION = 1 << 63
PACKET_FLAG_CONFIG = 1 << 62
PACKET_FLAG_KEY_FRAME = 1 << 61
PACKET_PTS_MASK = (1 << 61) - 1

# scrcpy v5.0.1 ControlMessage.java types
SC_CONTROL_MSG_TYPE_INJECT_KEYCODE = 0
SC_CONTROL_MSG_TYPE_INJECT_TEXT = 1
SC_CONTROL_MSG_TYPE_INJECT_TOUCH_EVENT = 2
SC_CONTROL_MSG_TYPE_BACK_OR_SCREEN_ON = 4
SC_CONTROL_MSG_TYPE_SET_DISPLAY_POWER = 10
SC_CONTROL_MSG_TYPE_RESET_VIDEO = 17

MAX_TEXT_LEN = 64

# Android MotionEvent / KeyEvent actions
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

# scrcpy generic finger pointer ID (-2 signed 64-bit) -> TOOL_TYPE_FINGER / SOURCE_TOUCHSCREEN
POINTER_ID_GENERIC_FINGER = -2

# Control message wire structs (big-endian, matching ControlMessageReader.java)
_TOUCH_STRUCT = struct.Struct(">BBqiiHHHii")
_KEYCODE_STRUCT = struct.Struct(">BBiii")
_TEXT_HDR_STRUCT = struct.Struct(">BI")

# Local Unix frame IPC structs (little-endian)
FRAME_REQ_STRUCT = struct.Struct("<4i")
FRAME_RESP_STRUCT = struct.Struct("<IIIId")
FRAME_STATUS_EMPTY = 0
FRAME_STATUS_OK = 1
FRAME_STATUS_BAD_RECT = 2

KEYCODE_MAP: dict[str, int] = {
    "escape": 4,       # KEYCODE_BACK
    "back": 4,         # KEYCODE_BACK
    "home": 3,         # KEYCODE_HOME
    "return": 66,      # KEYCODE_ENTER
    "enter": 66,       # KEYCODE_ENTER
    "space": 62,       # KEYCODE_SPACE
    "tab": 61,         # KEYCODE_TAB
    "backspace": 67,   # KEYCODE_DEL
    "power": 26,       # KEYCODE_POWER
    "wakeup": 224,     # KEYCODE_WAKEUP
    "volumeup": 24,    # KEYCODE_VOLUME_UP
    "volumedown": 25,  # KEYCODE_VOLUME_DOWN
    "appswitch": 187,  # KEYCODE_APP_SWITCH
    "recents": 187,    # KEYCODE_APP_SWITCH
}


# ---------------------------------------------------------------------------
# Pure parsing, H.264 Annex-B, scrcpy wire encoding, and viewport math
# ---------------------------------------------------------------------------

def resolve_scrcpy_server(cfg: Config) -> tuple[Path, str]:
    """Locate the scrcpy-server jar and infer its version string."""
    candidates: list[Path] = [cfg.scrcpy_server_path]
    bin_dir = cfg.data / "bin"
    candidates.append(bin_dir / f"scrcpy-server-v{SCRCPY_VERSION}")
    if bin_dir.is_dir():
        for p in sorted(bin_dir.glob("scrcpy-server*"), reverse=True):
            if p.is_file() and p not in candidates:
                candidates.append(p)
    candidates.extend(SCRCPY_SYSTEM_PATHS)
    for path in candidates:
        if path and path.is_file():
            m = re.search(r"v(\d+\.\d+(?:\.\d+)?)", path.name)
            return path, (m.group(1) if m else SCRCPY_VERSION)
    raise FileNotFoundError(
        f"scrcpy-server not found (checked {cfg.scrcpy_server_path} and /usr/share/scrcpy/scrcpy-server). "
        f"Download v{SCRCPY_VERSION} from https://github.com/Genymobile/scrcpy/releases/download/"
        f"v{SCRCPY_VERSION}/scrcpy-server-v{SCRCPY_VERSION} into {bin_dir}/"
    )


def parse_adb_devices(output: str) -> list[str]:
    """Return serials of connected online devices from `adb devices` output."""
    serials: list[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def select_serial(configured: str, devices: list[str]) -> str | None:
    """Pick the target ADB serial from online devices."""
    if configured:
        return configured if configured in devices else None
    if not devices:
        return None
    if len(devices) > 1:
        log.warning("multiple ADB devices connected (%s); picking %s (set GK_ADB_SERIAL to pin)", devices, devices[0])
    return devices[0]


def parse_wm_size(output: str) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Parse `wm size` output into (physical_size, override_size)."""
    phys = over = None
    for line in output.splitlines():
        m = re.search(r"Physical size:\s*(\d+)x(\d+)", line)
        if m:
            phys = (int(m.group(1)), int(m.group(2)))
        m = re.search(r"Override size:\s*(\d+)x(\d+)", line)
        if m:
            over = (int(m.group(1)), int(m.group(2)))
    return phys, over


def parse_gestural_nav_enabled(output: str) -> bool:
    """Return True if gestural navigation overlay is enabled in `cmd overlay list android` output."""
    for line in output.splitlines():
        s = line.strip()
        if s.startswith("[x]") and s[3:].strip() == NAVBAR_GESTURAL_OVERLAY:
            return True
    return False


def parse_coloros_hide_navbar(output: str) -> str | None:
    """Return the active ColorOS `settings get secure hide_navigationbar_enable` value if non-zero gesture mode.

    On ColorOS/OPLUS (e.g. CPH2723 / Android 16), `hide_navigationbar_enable=3` keeps
    `InputDispatcherExtImpl` `homegesture_displayid_0` active in `InvalidRegion` even when
    AOSP's `threebutton` overlay (`navigation_mode=0`) is already enabled. Returns None for
    `"0"`, `"null"`, empty, or non-integer output (including non-ColorOS devices).
    """
    val = output.strip()
    if val.isdigit() and int(val) > 0:
        return val
    return None


def parse_battery(output: str) -> dict[str, Any]:
    """Parse `dumpsys battery` (including OPLUS/OnePlus multi-section output)."""
    # Prefer the standard "Current Battery Service state:" section if present.
    section = output
    idx = output.find("Current Battery Service state:")
    if idx >= 0:
        section = output[idx:]
    level: int | None = None
    temp_c: float | None = None
    ac = usb = wireless = False
    for line in section.splitlines():
        s = line.strip()
        if s.startswith("level:"):
            with contextlib.suppress(ValueError):
                level = int(s.split(":", 1)[1].strip())
        elif s.startswith("temperature:"):
            with contextlib.suppress(ValueError):
                temp_c = round(int(s.split(":", 1)[1].strip()) / 10.0, 1)
        elif s.startswith("AC powered:"):
            ac = s.split(":", 1)[1].strip().lower() == "true"
        elif s.startswith("USB powered:"):
            usb = s.split(":", 1)[1].strip().lower() == "true"
        elif s.startswith("Wireless powered:"):
            wireless = s.split(":", 1)[1].strip().lower() == "true"
    return {
        "battery_level": level,
        "temperature_c": temp_c,
        "charging": bool(ac or usb or wireless),
    }


def parse_cutout_top(output: str) -> int:
    """Extract top display cutout inset in pixels from `dumpsys display`."""
    m = re.search(r"DisplayCutout\{insets=Rect\(\d+,\s*(\d+)\s*-", output)
    return int(m.group(1)) if m else 0


def parse_rotation(output: str) -> int:
    """Extract current display rotation (0..3) from `dumpsys display`."""
    m = re.search(r"\brotation\s+([0-3])\b", output)
    if m:
        return int(m.group(1))
    m = re.search(r"ROTATION_(\d+)", output)
    if m:
        val = int(m.group(1))
        return {0: 0, 90: 1, 180: 2, 270: 3}.get(val, 0)
    return 0


def parse_screen_on(power_output: str) -> bool:
    """Detect whether the phone display is awake/on from `dumpsys power`."""
    if "mWakefulness=Awake" in power_output or "Display Power: state=ON" in power_output:
        return True
    if "mWakefulness=Asleep" in power_output or "mWakefulness=Dozing" in power_output:
        return False
    return "state=ON" in power_output


def parse_focused_package(window_output: str) -> str | None:
    """Extract the currently focused Android package name from `dumpsys window`."""
    for pat in (
        r"mCurrentFocus=Window\{[^\}]*\s+u\d+\s+([a-zA-Z0-9_.]+)/",
        r"mFocusedApp=ActivityRecord\{[^\}]*\s+u\d+\s+([a-zA-Z0-9_.]+)/",
        r"mResumedActivity:.*?\s+u\d+\s+([a-zA-Z0-9_.]+)/",
    ):
        m = re.search(pat, window_output)
        if m:
            return m.group(1)
    return None


def split_annex_b_nals(data: bytes) -> list[bytes]:
    """Split an Annex-B byte buffer on 3-byte or 4-byte start codes into raw NAL units."""
    n = len(data)
    starts: list[tuple[int, int]] = []
    i = 0
    while i < n - 2:
        if data[i] == 0 and data[i + 1] == 0:
            if data[i + 2] == 1:
                starts.append((i, i + 3))
                i += 3
                continue
            if i + 3 < n and data[i + 2] == 0 and data[i + 3] == 1:
                starts.append((i, i + 4))
                i += 4
                continue
        i += 1
    nals: list[bytes] = []
    for idx, (_sc, payload_start) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else n
        if payload_start < end:
            nals.append(data[payload_start:end])
    return nals


class H264Normalizer:
    """Caches SPS/PPS from scrcpy config packets and emits WebCodecs/MSE-ready Annex-B access units."""

    def __init__(self) -> None:
        self.sps: bytes | None = None
        self.pps: bytes | None = None
        self.last_keyframe: bytes | None = None

    def reset(self) -> None:
        self.sps = None
        self.pps = None
        self.last_keyframe = None

    @property
    def params(self) -> list[bytes]:
        return [p for p in (self.sps, self.pps) if p]

    def process(self, payload: bytes, is_config: bool, is_key: bool) -> tuple[bytes | None, bool]:
        """Process one scrcpy video packet. Returns (annex_b_au_or_None, is_keyframe)."""
        nals = [n for n in split_annex_b_nals(payload) if n and (n[0] & 0x1F) != 9]
        if not nals:
            return None, False
        for nal in nals:
            nt = nal[0] & 0x1F
            if nt == 7:
                self.sps = nal
            elif nt == 8:
                self.pps = nal
        has_vcl = any((n[0] & 0x1F) in (1, 2, 3, 4, 5) for n in nals)
        if is_config and not has_vcl:
            return None, False
        key = bool(is_key or any((n[0] & 0x1F) == 5 for n in nals))
        has_sps = any((n[0] & 0x1F) == 7 for n in nals)
        if key and not has_sps and self.params:
            nals = self.params + nals
        au = AUD + b"".join(START + n for n in nals)
        if key:
            self.last_keyframe = au
        return au, key


def encode_touch_event(
    action: int,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    pointer_id: int = POINTER_ID_GENERIC_FINGER,
    pressure: float | None = None,
) -> bytes:
    """Encode a scrcpy v5.0.1 TYPE_INJECT_TOUCH_EVENT (32 bytes, big-endian)."""
    if pressure is None:
        pressure = 0.0 if action == ACTION_UP else 1.0
    p_u16 = min(0xFFFF, max(0, round(pressure * 0xFFFF)))
    return _TOUCH_STRUCT.pack(
        SC_CONTROL_MSG_TYPE_INJECT_TOUCH_EVENT,
        action & 0xFF,
        pointer_id,
        int(x),
        int(y),
        int(screen_w) & 0xFFFF,
        int(screen_h) & 0xFFFF,
        p_u16,
        0,
        0,
    )


def encode_keycode_event(action: int, keycode: int, repeat: int = 0, meta_state: int = 0) -> bytes:
    """Encode a scrcpy v5.0.1 TYPE_INJECT_KEYCODE (14 bytes, big-endian)."""
    return _KEYCODE_STRUCT.pack(
        SC_CONTROL_MSG_TYPE_INJECT_KEYCODE,
        action & 0xFF,
        int(keycode),
        int(repeat),
        int(meta_state),
    )


def encode_text_event(text: str) -> bytes:
    """Encode a scrcpy v5.0.1 TYPE_INJECT_TEXT control message (`>BI` + UTF-8 bytes)."""
    raw = text.encode("utf-8")
    return _TEXT_HDR_STRUCT.pack(SC_CONTROL_MSG_TYPE_INJECT_TEXT, len(raw)) + raw


def _escape_adb_input_text(text: str) -> str:
    """Safely format printable ASCII text for `adb shell input text`."""
    if re.fullmatch(r"[A-Za-z0-9._-]+", text):
        return text
    return shlex.quote(text.replace(" ", "%s"))


def encode_reset_video() -> bytes:
    """Encode a scrcpy v5.0.1 TYPE_RESET_VIDEO control message."""
    return bytes([SC_CONTROL_MSG_TYPE_RESET_VIDEO])


def compute_device_crop(
    crop_spec: str, phys_w: int, phys_h: int, cutout_top: int = 0
) -> tuple[int, int, int, int] | None:
    """Compute portrait physical crop rect (x, y, w, h) for scrcpy-server `crop=w:h:x:y`.

    Returns None when no device-side crop should be passed to scrcpy-server.
    """
    spec = (crop_spec or "auto").strip().lower()
    if spec in ("none", "full", "stretch", "host-auto", "host"):
        return None
    if phys_w <= 0 or phys_h <= 0:
        return None
    pw, ph = (phys_w, phys_h) if phys_h >= phys_w else (phys_h, phys_w)
    if spec == "auto":
        aspect = pw / ph
        target = 9.0 / 16.0
        if abs(aspect - target) <= 0.015:
            return None
        if aspect < target:
            cw = pw - (pw % 4)
            ch = min(ph, round(cw * 16.0 / 9.0) // 4 * 4)
            cx = ((pw - cw) // 2) & ~1
            cy = ((ph - ch) // 2) & ~1
            if cutout_top > 0 and cy < cutout_top and cutout_top + ch <= ph:
                cy = (cutout_top + 1) & ~1
        else:
            ch = ph - (ph % 4)
            cw = min(pw, round(ch * 9.0 / 16.0) // 4 * 4)
            cx = ((pw - cw) // 2) & ~1
            cy = ((ph - ch) // 2) & ~1
        return (cx, cy, cw, ch)
    if "," in spec:
        parts = [int(p.strip()) for p in spec.split(",")]
        if len(parts) == 4:
            x, y, w, h = parts
            return (max(0, x), max(0, y), max(4, min(w, pw - x)), max(4, min(h, ph - y)))
    if ":" in spec:
        # scrcpy native syntax: width:height:x:y
        parts = [int(p.strip()) for p in spec.split(":")]
        if len(parts) == 4:
            w, h, x, y = parts
            return (max(0, x), max(0, y), max(4, min(w, pw - x)), max(4, min(h, ph - y)))
    log.warning("invalid GK_ADB_CROP=%r; ignoring", crop_spec)
    return None


@dataclass(frozen=True)
class ViewportTransform:
    """Bidirectional mapping between scrcpy video frames, physical pixels, and canonical 540x960 / 960x540."""

    video_w: int
    video_h: int
    canonical_w: int
    canonical_h: int
    video_crop: tuple[int, int, int, int]  # (x, y, w, h) in video space
    physical_size: tuple[int, int]         # oriented (w, h)
    device_crop: tuple[int, int, int, int] | None = None  # oriented (x, y, w, h) in physical space

    @classmethod
    def from_video(
        cls,
        video_w: int,
        video_h: int,
        *,
        crop_spec: str = "auto",
        physical_size: tuple[int, int] | None = None,
        device_crop_portrait: tuple[int, int, int, int] | None = None,
        cutout_top: int = 0,
    ) -> "ViewportTransform":
        portrait = video_h >= video_w
        cw, ch = CANONICAL_PORTRAIT if portrait else CANONICAL_LANDSCAPE
        if physical_size is not None:
            pw, ph = physical_size
            oriented_phys = (min(pw, ph), max(pw, ph)) if portrait else (max(pw, ph), min(pw, ph))
        else:
            oriented_phys = (video_w, video_h)

        oriented_dev_crop: tuple[int, int, int, int] | None = None
        if device_crop_portrait is not None:
            dx, dy, dw, dh = device_crop_portrait
            oriented_dev_crop = (dx, dy, dw, dh) if portrait else (dy, dx, dh, dw)

        # Compute host-side crop inside the decoded video frame if its aspect ratio isn't 9:16 / 16:9.
        spec = (crop_spec or "auto").strip().lower()
        target_ar = cw / ch
        video_ar = video_w / max(1, video_h)
        if spec in ("none", "full", "stretch") or abs(video_ar - target_ar) <= 0.015:
            vcrop = (0, 0, video_w, video_h)
        else:
            if video_ar < target_ar:
                vw = video_w
                vh = min(video_h, round(vw / target_ar))
                vx = 0
                vy = (video_h - vh) // 2
                if portrait and cutout_top > 0 and oriented_phys[1] > 0:
                    cut_v = round(cutout_top * video_h / oriented_phys[1])
                    if vy < cut_v and cut_v + vh <= video_h:
                        vy = cut_v
            else:
                vh = video_h
                vw = min(video_w, round(vh * target_ar))
                vx = (video_w - vw) // 2
                vy = 0
            vcrop = (vx, vy, vw, vh)

        return cls(
            video_w=video_w,
            video_h=video_h,
            canonical_w=cw,
            canonical_h=ch,
            video_crop=vcrop,
            physical_size=oriented_phys,
            device_crop=oriented_dev_crop,
        )

    def region(self) -> Region:
        return Region(0, 0, self.canonical_w, self.canonical_h, full=False)

    def viewport_rect_physical(self) -> dict[str, int]:
        """Active game viewport in oriented physical pixels."""
        base_x, base_y, base_w, base_h = (
            self.device_crop if self.device_crop is not None else (0, 0, self.physical_size[0], self.physical_size[1])
        )
        vx, vy, vw, vh = self.video_crop
        px = base_x + round(vx * base_w / max(1, self.video_w))
        py = base_y + round(vy * base_h / max(1, self.video_h))
        pw = round(vw * base_w / max(1, self.video_w))
        ph = round(vh * base_h / max(1, self.video_h))
        return {"x": px, "y": py, "w": pw, "h": ph}

    def normalize_bgr(self, frame: np.ndarray) -> np.ndarray:
        """Crop and scale a decoded BGR frame to canonical 540x960 (or 960x540)."""
        vx, vy, vw, vh = self.video_crop
        fh, fw = frame.shape[:2]
        if (vx, vy, vw, vh) != (0, 0, fw, fh):
            x0 = max(0, min(vx, fw - 1))
            y0 = max(0, min(vy, fh - 1))
            x1 = max(x0 + 1, min(vx + vw, fw))
            y1 = max(y0 + 1, min(vy + vh, fh))
            cropped = frame[y0:y1, x0:x1]
        else:
            cropped = frame
        if cropped.shape[1] == self.canonical_w and cropped.shape[0] == self.canonical_h:
            return np.ascontiguousarray(cropped)
        interp = cv2.INTER_AREA if cropped.shape[1] > self.canonical_w else cv2.INTER_LINEAR
        return np.ascontiguousarray(cv2.resize(cropped, (self.canonical_w, self.canonical_h), interpolation=interp))

    def norm_to_video_px(self, x_norm: float, y_norm: float) -> tuple[int, int]:
        """Inverse map normalized [0..1] canonical coordinates to scrcpy video pixels."""
        x = min(max(float(x_norm), 0.0), 1.0)
        y = min(max(float(y_norm), 0.0), 1.0)
        vx, vy, vw, vh = self.video_crop
        px = vx + round(x * max(0, vw - 1))
        py = vy + round(y * max(0, vh - 1))
        return min(max(px, 0), self.video_w - 1), min(max(py, 0), self.video_h - 1)

    def norm_to_physical_px(self, x_norm: float, y_norm: float) -> tuple[int, int]:
        """Inverse map normalized [0..1] canonical coordinates to physical display pixels."""
        x = min(max(float(x_norm), 0.0), 1.0)
        y = min(max(float(y_norm), 0.0), 1.0)
        vp = self.viewport_rect_physical()
        px = vp["x"] + round(x * max(0, vp["w"] - 1))
        py = vp["y"] + round(y * max(0, vp["h"] - 1))
        return (
            min(max(px, 0), max(0, self.physical_size[0] - 1)),
            min(max(py, 0), max(0, self.physical_size[1] - 1)),
        )


def wheel_drag_strokes(
    x: float,
    y: float,
    dy: float,
    *,
    canonical_h: int = 960,
    px_per_notch: float = 40.0,
    steps: int = 10,
    max_stroke_frac: float = 0.42,
    edge_margin: float = 0.08,
    is_browser_delta: bool | None = None,
) -> list[list[tuple[float, float]]]:
    """Translate a wheel delta into one or more interpolated touch-drag strokes.

    Positive `dy` scrolls content upward (towards later items -> finger drags up, y decreases).
    Negative `dy` scrolls content downward (towards earlier items -> finger drags down, y increases).
    Endpoints stay within [edge_margin, 1 - edge_margin] so Android edge gestures never trigger.
    """
    if dy == 0:
        return []
    sign = 1.0 if dy > 0 else -1.0
    # Browser WheelEvent sends ~100 per notch; gk-actions sends 1 per notch.
    if is_browser_delta is True or (is_browser_delta is None and abs(dy) >= 50.0):
        notches = abs(dy) / 100.0
    else:
        notches = abs(dy)
    total_frac = (notches * px_per_notch) / max(1, canonical_h)
    nx = min(max(float(x), edge_margin), 1.0 - edge_margin)
    base_y = min(max(float(y), edge_margin), 1.0 - edge_margin)
    lo, hi = edge_margin, 1.0 - edge_margin
    span = max(0.05, min(max_stroke_frac, hi - lo))

    strokes: list[list[tuple[float, float]]] = []
    remaining = total_frac
    n_steps = max(2, int(steps))
    while remaining > 1e-4:
        dist = min(remaining, span)
        remaining -= dist
        if sign > 0:
            # Drag finger UP (y decreases)
            y0 = min(hi, max(lo + dist, base_y + dist * 0.5))
            y1 = max(lo, y0 - dist)
        else:
            # Drag finger DOWN (y increases)
            y0 = max(lo, min(hi - dist, base_y - dist * 0.5))
            y1 = min(hi, y0 + dist)
        pts = [(nx, y0 + (y1 - y0) * (i / n_steps)) for i in range(n_steps + 1)]
        strokes.append(pts)
    return strokes


# ---------------------------------------------------------------------------
# Async & sync ADB command helpers
# ---------------------------------------------------------------------------

async def _run_adb(serial: str | None, *args: str, timeout: float = 10.0) -> tuple[int, bytes, bytes]:
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    return proc.returncode or 0, out, err


def _run_adb_sync(serial: str | None, *args: str, timeout: float = 5.0) -> tuple[int, bytes, bytes]:
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    res = subprocess.run(cmd, capture_output=True, timeout=timeout)
    return res.returncode, res.stdout, res.stderr


# ---------------------------------------------------------------------------
# Local Unix domain socket server for lossless BGR frame grabs (<5ms)
# ---------------------------------------------------------------------------

class FrameServer:
    """Serves the latest canonical BGR frame (full or cropped) over a local Unix socket."""

    def __init__(self, socket_path: Path, get_frame):
        self.socket_path = socket_path
        self._get_frame = get_frame  # () -> tuple[np.ndarray | None, float]
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(self._handle_client, path=str(self.socket_path))
        log.info("adb frame IPC listening on %s", self.socket_path)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        with contextlib.suppress(FileNotFoundError):
            self.socket_path.unlink()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                raw = await reader.readexactly(FRAME_REQ_STRUCT.size)
                rx, ry, rw, rh = FRAME_REQ_STRUCT.unpack(raw)
                frame, ts = self._get_frame()
                if frame is None:
                    writer.write(FRAME_RESP_STRUCT.pack(FRAME_STATUS_EMPTY, 0, 0, 0, 0.0))
                    await writer.drain()
                    continue
                fh, fw = frame.shape[:2]
                if rw <= 0 or rh <= 0:
                    sub = frame
                else:
                    if rx < 0 or ry < 0 or rx + rw > fw or ry + rh > fh:
                        writer.write(FRAME_RESP_STRUCT.pack(FRAME_STATUS_BAD_RECT, fw, fh, 3, ts))
                        await writer.drain()
                        continue
                    sub = np.ascontiguousarray(frame[ry:ry + rh, rx:rx + rw])
                sh, sw = sub.shape[:2]
                writer.write(FRAME_RESP_STRUCT.pack(FRAME_STATUS_OK, sw, sh, 3, ts))
                writer.write(memoryview(sub).cast("B"))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


# ---------------------------------------------------------------------------
# Persistent low-latency H.264 -> BGR decoder subprocess
# ---------------------------------------------------------------------------

class H264Decoder:
    """Persistent ffmpeg subprocess decoding H.264 Annex-B into raw BGR24 frames."""

    def __init__(self, width: int, height: int, on_bgr) -> None:
        self.width = width
        self.height = height
        self._frame_bytes = width * height * 3
        self._on_bgr = on_bgr
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._closed = False
        self.decoded_frames = 0

    def start(self) -> None:
        cmd = [
            "ffmpeg",
            "-loglevel", "error",
            "-nostdin",
            "-avioflags", "direct",
            "-flags", "low_delay",
            "-probesize", "32",
            "-analyzeduration", "0",
            "-threads", "1",
            "-f", "h264",
            "-i", "pipe:0",
            "-fps_mode", "passthrough",
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "-flush_packets", "1",
            "pipe:1",
        ]
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        self._reader = threading.Thread(target=self._read_loop, name="adb-h264-dec", daemon=True)
        self._reader.start()

    def feed(self, data: bytes) -> bool:
        if self._closed or self._proc is None or self._proc.stdin is None:
            return False
        with self._write_lock:
            if self._closed or self._proc is None or self._proc.stdin is None:
                return False
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
                return True
            except OSError:
                return False

    def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        out = self._proc.stdout
        size = self._frame_bytes
        while not self._closed:
            buf = bytearray(size)
            mv = memoryview(buf)
            got = 0
            while got < size:
                n = out.readinto(mv[got:])
                if not n:
                    return
                got += n
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(self.height, self.width, 3)
            self.decoded_frames += 1
            try:
                self._on_bgr(arr, time.time())
            except Exception:
                log.exception("adb decoder frame callback failed")

    def close(self) -> None:
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        with self._write_lock:
            if proc.stdin:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(timeout=1.0)
        if proc.stdout:
            with contextlib.suppress(Exception):
                proc.stdout.close()
        if proc.stderr:
            with contextlib.suppress(Exception):
                err = proc.stderr.read().decode(errors="replace").strip()
                proc.stderr.close()
                if err:
                    log.debug("adb h264 decoder stderr: %s", err[-300:])


# ---------------------------------------------------------------------------
# AdbDisplay: device discovery, health monitoring, and optional wm size
# ---------------------------------------------------------------------------

class AdbDisplay:
    """Owns the ADB device connection and phone health metadata (replaces XServer in ADB mode)."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.serial: str | None = cfg.adb_serial or None
        self._alive: bool = False
        self._wm_size_applied: bool = False
        self._gesture_nav_disabled: bool = False
        self._prev_coloros_hide_navbar: str | None = None
        self.model: str = ""
        self.android_version: str = ""
        self.sdk_int: int | None = None
        self.battery_level: int | None = None
        self.temperature_c: float | None = None
        self.charging: bool = False
        self.screen_on: bool = False
        self.physical_size: tuple[int, int] | None = None
        self.override_size: tuple[int, int] | None = None
        self.cutout_top: int = 0
        self.rotation: int = 0

    @property
    def alive(self) -> bool:
        return self._alive

    @property
    def active_size(self) -> tuple[int, int] | None:
        return self.override_size or self.physical_size

    async def discover(self) -> str | None:
        rc, out, _ = await _run_adb(None, "devices", timeout=5.0)
        if rc != 0:
            self._alive = False
            return None
        devices = parse_adb_devices(out.decode(errors="replace"))
        serial = select_serial(self.cfg.adb_serial, devices)
        self.serial = serial
        self._alive = serial is not None
        return serial

    async def refresh_health(self) -> bool:
        serial = await self.discover()
        if not serial:
            return False
        script = (
            "getprop ro.product.model; echo __SEP__; "
            "getprop ro.build.version.release; echo __SEP__; "
            "getprop ro.build.version.sdk; echo __SEP__; "
            "wm size; echo __SEP__; "
            "dumpsys battery; echo __SEP__; "
            "dumpsys power | grep -E 'mWakefulness|Display Power'; echo __SEP__; "
            "dumpsys display | grep -E 'DisplayCutout|mBaseDisplayInfo|rotation [0-3]' | head -n 6"
        )
        try:
            rc, out, _ = await _run_adb(serial, "shell", script, timeout=6.0)
        except Exception as e:
            log.debug("adb health probe failed: %s", e)
            self._alive = False
            return False
        if rc != 0:
            self._alive = False
            return False
        parts = out.decode(errors="replace").split("__SEP__")
        if len(parts) >= 7:
            self.model = parts[0].strip()
            self.android_version = parts[1].strip()
            with contextlib.suppress(ValueError):
                self.sdk_int = int(parts[2].strip())
            phys, over = parse_wm_size(parts[3])
            if phys:
                self.physical_size = phys
            self.override_size = over
            bat = parse_battery(parts[4])
            self.battery_level = bat["battery_level"]
            self.temperature_c = bat["temperature_c"]
            self.charging = bat["charging"]
            self.screen_on = parse_screen_on(parts[5])
            self.cutout_top = parse_cutout_top(parts[6])
            self.rotation = parse_rotation(parts[6])
        self._alive = True
        return True

    async def ensure(self) -> None:
        """Discover the Android device, probe its health, and apply optional `wm size` override."""
        ok = await self.refresh_health()
        if not ok:
            log.warning("no online ADB device yet (GK_ADB_SERIAL=%r); will keep retrying", self.cfg.adb_serial)
            return
        wm = self.cfg.adb_wm_size.strip().lower()
        if wm and wm not in ("none", "auto", "off", "reset"):
            if re.fullmatch(r"\d+x\d+", wm):
                rc, _, err = await _run_adb(self.serial, "shell", "wm", "size", wm, timeout=5.0)
                if rc == 0:
                    self._wm_size_applied = True
                    log.info("applied wm size %s on %s", wm, self.serial)
                    await self.refresh_health()
                    if self.cfg.adb_disable_gesture_nav:
                        await self._disable_gesture_nav()
                else:
                    log.warning("wm size %s failed: %s", wm, err.decode(errors="replace").strip())
            else:
                log.warning("ignoring invalid GK_ADB_WM_SIZE=%r (expected WxH)", self.cfg.adb_wm_size)

    async def _disable_gesture_nav(self) -> None:
        """Switch gestural nav to 3-button while `wm size` override is active.

        Works around ColorOS `InputDispatcherExtImpl` testing untransformed physical touch
        coordinates against logical `homegesture_displayid_0` bounds (which creates a
        horizontal touch dead band around y_norm in [0.748, 0.778]).

        Handles both the AOSP navbar overlay (`gestural` -> `threebutton`) and ColorOS's
        vendor secure setting (`hide_navigationbar_enable` -> `0`), because ColorOS can
        keep `homegesture_displayid_0` active in `InvalidRegion` when
        `hide_navigationbar_enable=3` even if `threebutton` overlay is already enabled.
        """
        if not self.serial:
            return
        try:
            rc, out, err = await _run_adb(
                self.serial, "shell", "cmd", "overlay", "list", "android", timeout=5.0
            )
        except Exception as e:
            log.warning("failed to inspect navbar overlays on %s: %s", self.serial, e)
            rc, out, err = -1, b"", b""
        if rc == 0 and parse_gestural_nav_enabled(out.decode(errors="replace")):
            try:
                rc2, _, err2 = await _run_adb(
                    self.serial, "shell", "cmd", "overlay", "enable-exclusive", NAVBAR_THREEBUTTON_OVERLAY, timeout=5.0
                )
            except Exception as e:
                log.warning("failed to switch navbar overlay to threebutton on %s: %s", self.serial, e)
            else:
                if rc2 == 0:
                    self._gesture_nav_disabled = True
                    log.info(
                        "switched navbar overlay %s -> %s on %s",
                        NAVBAR_GESTURAL_OVERLAY,
                        NAVBAR_THREEBUTTON_OVERLAY,
                        self.serial,
                    )
                else:
                    log.warning(
                        "cmd overlay enable-exclusive %s failed on %s: %s",
                        NAVBAR_THREEBUTTON_OVERLAY,
                        self.serial,
                        err2.decode(errors="replace").strip(),
                    )
        elif rc > 0:
            log.warning("cmd overlay list android failed on %s: %s", self.serial, err.decode(errors="replace").strip())

        try:
            rc_s, out_s, err_s = await _run_adb(
                self.serial, "shell", "settings", "get", "secure", COLOROS_HIDE_NAVBAR_SETTING, timeout=5.0
            )
        except Exception as e:
            log.warning("failed to inspect ColorOS %s on %s: %s", COLOROS_HIDE_NAVBAR_SETTING, self.serial, e)
            return
        if rc_s != 0:
            log.debug(
                "settings get secure %s failed on %s: %s",
                COLOROS_HIDE_NAVBAR_SETTING,
                self.serial,
                err_s.decode(errors="replace").strip(),
            )
            return
        prev_val = parse_coloros_hide_navbar(out_s.decode(errors="replace"))
        if prev_val is None:
            return
        try:
            rc_p, _, err_p = await _run_adb(
                self.serial, "shell", "settings", "put", "secure", COLOROS_HIDE_NAVBAR_SETTING, "0", timeout=5.0
            )
        except Exception as e:
            log.warning("failed to set ColorOS %s=0 on %s: %s", COLOROS_HIDE_NAVBAR_SETTING, self.serial, e)
            return
        if rc_p == 0:
            self._prev_coloros_hide_navbar = prev_val
            log.info(
                "switched ColorOS secure %s %s -> 0 on %s",
                COLOROS_HIDE_NAVBAR_SETTING,
                prev_val,
                self.serial,
            )
        else:
            log.warning(
                "settings put secure %s 0 failed on %s: %s",
                COLOROS_HIDE_NAVBAR_SETTING,
                self.serial,
                err_p.decode(errors="replace").strip(),
            )

    async def cleanup(self) -> None:
        """Reset `wm size` and restore gestural nav overlay/setting on shutdown if this process changed them."""
        if self._wm_size_applied and self.serial:
            with contextlib.suppress(Exception):
                await _run_adb(self.serial, "shell", "wm", "size", "reset", timeout=5.0)
                log.info("reset wm size on %s", self.serial)
            self._wm_size_applied = False
        if self._prev_coloros_hide_navbar is not None and self.serial:
            prev_val = self._prev_coloros_hide_navbar
            with contextlib.suppress(Exception):
                await _run_adb(
                    self.serial,
                    "shell",
                    "settings",
                    "put",
                    "secure",
                    COLOROS_HIDE_NAVBAR_SETTING,
                    prev_val,
                    timeout=5.0,
                )
                log.info("restored ColorOS secure %s=%s on %s", COLOROS_HIDE_NAVBAR_SETTING, prev_val, self.serial)
            self._prev_coloros_hide_navbar = None
        if self._gesture_nav_disabled and self.serial:
            with contextlib.suppress(Exception):
                await _run_adb(
                    self.serial,
                    "shell",
                    "cmd",
                    "overlay",
                    "enable-exclusive",
                    NAVBAR_GESTURAL_OVERLAY,
                    timeout=5.0,
                )
                log.info("restored navbar overlay %s on %s", NAVBAR_GESTURAL_OVERLAY, self.serial)
            self._gesture_nav_disabled = False

    def status_dict(self, viewport_rect: dict[str, int] | None = None) -> dict[str, Any]:
        return {
            "name": f"adb:{self.serial or 'disconnected'}",
            "alive": self._alive,
            "backend": "adb",
            "serial": self.serial,
            "model": self.model or None,
            "android_version": self.android_version or None,
            "battery_level": self.battery_level,
            "temperature_c": self.temperature_c,
            "charging": self.charging,
            "screen_on": self.screen_on,
            "physical_size": list(self.physical_size) if self.physical_size else None,
            "override_size": list(self.override_size) if self.override_size else None,
            "cutout_top": self.cutout_top,
            "viewport_rect": viewport_rect,
        }


# ---------------------------------------------------------------------------
# AdbGame: Android package lifecycle & supervision
# ---------------------------------------------------------------------------

class AdbGame:
    """Supervises the Android game package on the connected phone (replaces Game in ADB mode)."""

    QUICK_DEATH = 30.0
    MAX_QUICK_DEATHS = 4
    HEALTH_POLL_S = 10.0

    def __init__(self, cfg: Config, display: AdbDisplay, on_change) -> None:
        self.cfg = cfg
        self.display = display
        self.on_change = on_change
        self.s = GameState()
        self.want_running = False
        self.focused: bool = False
        self._wake = asyncio.Event()
        self._quick_deaths = 0
        self._last_health = 0.0

    async def _set(self, **kw: Any) -> None:
        for k, v in kw.items():
            setattr(self.s, k, v)
        await self.on_change(self.s.as_dict())

    def start(self, update: bool = False) -> None:
        del update
        self.want_running = True
        self._quick_deaths = 0
        self._wake.set()

    def stop(self) -> None:
        self.want_running = False
        self._wake.set()

    async def _pid_and_focus(self) -> tuple[int | None, bool]:
        serial = self.display.serial
        if not serial or not self.display.alive:
            return None, False
        pkg = self.cfg.adb_package
        script = (
            f"pidof {pkg}; echo __SEP__; "
            "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -n 4"
        )
        try:
            rc, out, _ = await _run_adb(serial, "shell", script, timeout=5.0)
        except Exception:
            return None, False
        if rc != 0:
            return None, False
        parts = out.decode(errors="replace").split("__SEP__")
        pid = None
        if parts and parts[0].strip():
            pids = [int(tok) for tok in parts[0].strip().split() if tok.isdigit()]
            if pids:
                pid = max(pids)
        focus_pkg = parse_focused_package(parts[1]) if len(parts) > 1 else None
        return pid, (focus_pkg == pkg)

    async def _launch(self) -> int | None:
        serial = self.display.serial
        if not serial:
            return None
        pkg = self.cfg.adb_package
        log.info("launching Android package %s on %s", pkg, serial)
        try:
            await _run_adb(serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP", timeout=5.0)
            await _run_adb(serial, "shell", "svc", "power", "stayon", "usb", timeout=5.0)
            rc, _, err = await _run_adb(
                serial, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1", timeout=10.0
            )
            if rc != 0:
                log.warning("monkey launch returned %d: %s", rc, err.decode(errors="replace").strip())
        except Exception as e:
            log.warning("adb launch failed: %s", e)
            return None
        deadline = time.time() + 25.0
        while time.time() < deadline and self.want_running:
            pid, focused = await self._pid_and_focus()
            self.focused = focused
            if pid is not None:
                return pid
            await asyncio.sleep(0.5)
        return None

    async def kill(self) -> None:
        serial = self.display.serial
        if not serial:
            return
        with contextlib.suppress(Exception):
            await _run_adb(serial, "shell", "am", "force-stop", self.cfg.adb_package, timeout=5.0)

    async def run(self) -> None:
        if not self.display.alive:
            await self.display.refresh_health()
        pid, focused = await self._pid_and_focus()
        self.focused = focused
        if pid is not None:
            self.want_running = True
            await self._set(state="running", pid=pid, started_at=time.time())
        while True:
            now = time.time()
            if not self.display.alive or now - self._last_health >= self.HEALTH_POLL_S:
                self._last_health = now
                was_alive = self.display.alive
                await self.display.refresh_health()
                if self.display.alive != was_alive:
                    await self.on_change(self.s.as_dict())

            if self.display.alive:
                if self.want_running and self.s.state != "running":
                    await self._set(state="launching", pid=None)
                    pid = await self._launch()
                    if pid is None:
                        await self._set(state="failed", last_exit="adb launch failed")
                        self.want_running = False
                        continue
                    await self._set(state="running", pid=pid, started_at=time.time())
                elif self.s.state == "running":
                    pid, focused = await self._pid_and_focus()
                    self.focused = focused
                    if not self.want_running:
                        await self.kill()
                        await self._set(state="stopped", pid=None, last_exit="stopped by user")
                        continue
                    if pid is None:
                        lived = time.time() - (self.s.started_at or time.time())
                        self._quick_deaths = self._quick_deaths + 1 if lived < self.QUICK_DEATH else 0
                        msg = f"exited after {lived:.0f}s"
                        log.warning("android game %s", msg)
                        if self.s.autorestart and self._quick_deaths < self.MAX_QUICK_DEATHS:
                            await self._set(state="exited", pid=None, last_exit=msg, restarts=self.s.restarts + 1)
                            await asyncio.sleep(min(60, 5 * 2 ** self._quick_deaths))
                        else:
                            self.want_running = False
                            await self._set(
                                state="failed" if self._quick_deaths else "stopped", pid=None, last_exit=msg
                            )
                        continue
                    if pid != self.s.pid:
                        await self._set(pid=pid)

            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=2.0)
            except TimeoutError:
                pass


# ---------------------------------------------------------------------------
# AdbCapture: scrcpy-server video/audio + ffmpeg BGR decode + FrameServer
# ---------------------------------------------------------------------------

def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _jpeg_q_to_cv(ffmpeg_q: int) -> int:
    """Map ffmpeg -q:v (2 best .. 31 worst) to OpenCV JPEG quality (95 .. 30)."""
    q = min(31, max(2, int(ffmpeg_q)))
    return max(30, min(95, round(95 - (q - 2) * (65.0 / 29.0))))


class AdbCapture:
    """Runs scrcpy-server on the phone and feeds browser viewers, snapshots, and local Grabber IPC."""

    RECONNECT_DELAY = 2.0

    def __init__(self, cfg: Config, display: AdbDisplay, on_frame: FrameSink, on_change) -> None:
        self.cfg = cfg
        self.display = display
        self.on_frame = on_frame
        self.on_change = on_change
        self.region: Region | None = None
        self.streams: dict[int, Stream] = {}
        self.audio_error: str | None = None
        self._wake = asyncio.Event()
        self._stop_ev = asyncio.Event()

        # Shared state with AdbInjector and FrameServer (protected by _state_lock)
        self._state_lock = threading.Lock()
        self._transform: ViewportTransform | None = None
        self._control_sock: socket.socket | None = None
        self._latest_bgr: np.ndarray | None = None
        self._latest_ts: float = 0.0
        self._device_crop_portrait: tuple[int, int, int, int] | None = None
        self._h264_norm = H264Normalizer()
        self._decoder: H264Decoder | None = None
        self._frame_server = FrameServer(cfg.adb_frame_socket, self.latest_frame)

        # Runtime stats
        self.video_packets = 0
        self.decoded_frames = 0
        self._server_proc: asyncio.subprocess.Process | None = None
        self._forwarded_port: int | None = None
        self._forwarded_serial: str | None = None
        self._active_scid: str | None = None
        self._active_writers: list[asyncio.StreamWriter] = []

    @property
    def transform(self) -> ViewportTransform | None:
        with self._state_lock:
            return self._transform

    @property
    def control_socket(self) -> socket.socket | None:
        with self._state_lock:
            return self._control_sock

    def latest_frame(self) -> tuple[np.ndarray | None, float]:
        with self._state_lock:
            return self._latest_bgr, self._latest_ts

    def _set_bgr(self, raw_bgr: np.ndarray, ts: float) -> None:
        with self._state_lock:
            tf = self._transform
        norm = tf.normalize_bgr(raw_bgr) if tf is not None else np.ascontiguousarray(raw_bgr)
        with self._state_lock:
            self._latest_bgr = norm
            self._latest_ts = ts
            self.decoded_frames += 1

    def grab_screencap_bgr(self) -> np.ndarray | None:
        """Emergency fallback via `adb exec-out screencap -p` if H.264 stream hasn't decoded yet."""
        serial = self.display.serial
        if not serial:
            return None
        try:
            rc, out, _ = _run_adb_sync(serial, "exec-out", "screencap", "-p", timeout=5.0)
        except Exception:
            return None
        if rc != 0 or not out:
            return None
        img = cv2.imdecode(np.frombuffer(out, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        tf = self.transform or ViewportTransform.from_video(
            w, h, crop_spec=self.cfg.adb_crop, physical_size=self.display.active_size, cutout_top=self.display.cutout_top
        )
        return tf.normalize_bgr(img)

    # -- Stream management (matches Capture interface) ----------------------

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
            st.restart = False  # single shared hardware encoder from phone

    def status(self) -> dict[str, Any]:
        r = self.region
        tf = self.transform
        return {
            "region": asdict(r) if r else None,
            "audio": {"source": "scrcpy:opus" if self.cfg.adb_audio else "disabled", "error": self.audio_error},
            "streams": {str(sid): st.status() for sid, st in self.streams.items()},
            "adb": {
                "videoSize": [tf.video_w, tf.video_h] if tf else None,
                "videoPackets": self.video_packets,
                "decodedFrames": self.decoded_frames,
                "frameSocket": str(self.cfg.adb_frame_socket),
            },
        }

    # -- Snapshot & JPEG viewer emitters ------------------------------------

    async def _snapshot_loop(self) -> None:
        interval = 1.0 / SNAPSHOT_FPS
        while not self._stop_ev.is_set():
            frame, ts = self.latest_frame()
            if frame is not None:
                ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                if ok:
                    h, w = frame.shape[:2]
                    await self.on_frame(SNAPSHOT_STREAM, KIND_JPEG, FLAG_SNAPSHOT | FLAG_KEY, enc.tobytes(), (w, h), ts)
            await asyncio.sleep(interval)

    async def _jpeg_viewers_loop(self) -> None:
        last_sent: dict[int, float] = {}
        while not self._stop_ev.is_set():
            now = time.monotonic()
            frame, ts = self.latest_frame()
            if frame is not None:
                for sid, st in list(self.streams.items()):
                    if st.settings.codec != "jpeg":
                        continue
                    period = 1.0 / max(1, st.settings.fps)
                    if now - last_sent.get(sid, 0.0) < period:
                        continue
                    last_sent[sid] = now
                    img = frame
                    scale = st.effective.scale
                    if scale < 0.99:
                        h, w = img.shape[:2]
                        nw, nh = max(64, int(w * scale) // 2 * 2), max(64, int(h * scale) // 2 * 2)
                        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
                    q = _jpeg_q_to_cv(st.jpeg_quality)
                    ok, enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), q])
                    if ok:
                        jpg = enc.tobytes()
                        h, w = img.shape[:2]
                        st.out_size = (w, h)
                        st.record(ts, len(jpg))
                        await self.on_frame(sid, KIND_JPEG, FLAG_KEY, jpg, (w, h), ts)
            await asyncio.sleep(0.02)

    # -- scrcpy-server session lifecycle ------------------------------------

    def _build_scrcpy_cmd(
        self, serial: str, version: str, scid_hex: str, dev_crop: tuple[int, int, int, int] | None, use_audio: bool
    ) -> list[str]:
        codec_opts = "i-frame-interval=2,repeat-previous-frame-after=100000"
        args = [
            "adb", "-s", serial, "shell",
            f"CLASSPATH={SCRCPY_REMOTE_PATH}",
            "app_process", "/", "com.genymobile.scrcpy.Server", version,
            f"scid={scid_hex}",
            "tunnel_forward=true",
            "video=true",
            f"audio={'true' if use_audio else 'false'}",
            "control=true",
            "video_codec=h264",
            f"max_fps={self.cfg.fps}",
            f"max_size={self.cfg.adb_max_size}",
            "min_size_alignment=4",
            f"video_bit_rate={self.cfg.adb_bitrate_kbps * 1000}",
            f"video_codec_options={codec_opts}",
            "cleanup=false",
            "power_on=false",
            "stay_awake=false",
            "clipboard_autosync=false",
        ]
        if use_audio:
            args.extend(["audio_codec=opus", f"audio_bit_rate={self.cfg.audio_kbps * 1000}"])
        if dev_crop is not None:
            cx, cy, cw, ch = dev_crop
            args.append(f"crop={cw}:{ch}:{cx}:{cy}")
        return args

    async def _connect_scrcpy_socket(self, port: int, expect_dummy: bool) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        deadline = time.monotonic() + 5.0
        last_err: Exception | None = None
        while time.monotonic() < deadline and not self._stop_ev.is_set():
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                if expect_dummy:
                    dummy = await asyncio.wait_for(reader.readexactly(1), timeout=1.5)
                    if len(dummy) == 1:
                        return reader, writer
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()
                else:
                    return reader, writer
            except Exception as e:
                last_err = e
            await asyncio.sleep(0.05)
        raise ConnectionError(f"failed to connect to scrcpy socket on port {port}: {last_err}")

    def _restart_decoder(self, width: int, height: int) -> None:
        if self._decoder is not None:
            self._decoder.close()
        dec = H264Decoder(width, height, self._set_bgr)
        dec.start()
        self._decoder = dec

    async def _audio_loop(self, reader: asyncio.StreamReader) -> None:
        try:
            codec_id = await asyncio.wait_for(reader.readexactly(4), timeout=5.0)
            if codec_id in (b"\x00\x00\x00\x00", b"\x00\x00\x00\x01"):
                self.audio_error = "device audio disabled"
                log.info("scrcpy audio disabled by device (%r)", codec_id)
                return
            if codec_id != b"opus":
                self.audio_error = f"unexpected audio codec {codec_id!r}"
                return
            self.audio_error = None
            while not self._stop_ev.is_set():
                hdr = await reader.readexactly(12)
                pts_flags, size = struct.unpack(">QI", hdr)
                if pts_flags & PACKET_FLAG_SESSION:
                    continue
                payload = await reader.readexactly(size)
                if pts_flags & PACKET_FLAG_CONFIG:
                    continue
                ts = time.time()
                for sid, st in list(self.streams.items()):
                    if st.audio:
                        st.audio_window.append((ts, len(payload)))
                        await self.on_frame(sid, KIND_OPUS, FLAG_KEY, payload, (0, 0), ts)
        except (asyncio.IncompleteReadError, ConnectionError, TimeoutError, asyncio.CancelledError):
            pass

    async def _cleanup_session(
        self,
        writers: list[asyncio.StreamWriter],
        ctrl_sock: socket.socket | None,
        audio_task: asyncio.Task | None,
        proc: asyncio.subprocess.Process | None,
        serial: str,
        port: int,
        scid_hex: str,
    ) -> None:
        if audio_task and not audio_task.done():
            audio_task.cancel()
            with contextlib.suppress(Exception):
                await audio_task
        # Close sockets FIRST so scrcpy-server's control reader sees EOF and exits cleanly on-device.
        with self._state_lock:
            if self._control_sock is ctrl_sock:
                self._control_sock = None
        if ctrl_sock is not None:
            with contextlib.suppress(Exception):
                ctrl_sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(Exception):
                ctrl_sock.close()
        for w in writers:
            with contextlib.suppress(Exception):
                w.close()
                await w.wait_closed()
        self._active_writers = []
        if self._decoder is not None:
            self._decoder.close()
            self._decoder = None
        if proc is not None and proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(Exception):
                        await proc.wait()
                # Belt-and-suspenders: ensure the remote app_process exited if host adb shell was terminated.
                with contextlib.suppress(Exception):
                    await _run_adb(serial, "shell", "pkill", "-f", f"scid={scid_hex}", timeout=3.0)
        self._server_proc = None
        self._active_scid = None
        with contextlib.suppress(Exception):
            await _run_adb(serial, "forward", "--remove", f"tcp:{port}", timeout=3.0)
        self._forwarded_port = None
        self._forwarded_serial = None

    async def _run_session(self, serial: str) -> None:
        jar_path, version = resolve_scrcpy_server(self.cfg)
        rc, _, err = await _run_adb(serial, "push", str(jar_path), SCRCPY_REMOTE_PATH, timeout=15.0)
        if rc != 0:
            raise RuntimeError(f"adb push scrcpy-server failed: {err.decode(errors='replace').strip()}")

        phys = self.display.active_size
        dev_crop = (
            compute_device_crop(self.cfg.adb_crop, phys[0], phys[1], self.display.cutout_top) if phys else None
        )
        self._device_crop_portrait = dev_crop

        scid = random.randint(1, 0x7FFFFFFF)
        scid_hex = f"{scid:08x}"
        self._active_scid = scid_hex
        port = _pick_free_port()
        rc, _, err = await _run_adb(serial, "forward", f"tcp:{port}", f"localabstract:scrcpy_{scid_hex}", timeout=5.0)
        if rc != 0:
            raise RuntimeError(f"adb forward failed: {err.decode(errors='replace').strip()}")
        self._forwarded_port = port
        self._forwarded_serial = serial

        use_audio = bool(self.cfg.adb_audio)
        cmd = self._build_scrcpy_cmd(serial, version, scid_hex, dev_crop, use_audio)
        log.info("starting scrcpy-server v%s on %s (port %d, crop=%s, audio=%s)", version, serial, port, dev_crop, use_audio)
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        self._server_proc = proc

        writers: list[asyncio.StreamWriter] = []
        self._active_writers = writers
        ctrl_sock: socket.socket | None = None
        audio_task: asyncio.Task | None = None
        try:
            v_reader, v_writer = await self._connect_scrcpy_socket(port, expect_dummy=True)
            writers.append(v_writer)
            a_reader: asyncio.StreamReader | None = None
            if use_audio:
                a_reader, a_writer = await self._connect_scrcpy_socket(port, expect_dummy=False)
                writers.append(a_writer)
            # Connect control socket as a blocking stdlib socket for synchronous low-latency writes from AdbInjector
            ctrl_sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
            ctrl_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._state_lock:
                self._control_sock = ctrl_sock

            dev_meta = await asyncio.wait_for(v_reader.readexactly(64), timeout=5.0)
            dev_name = dev_meta.split(b"\x00", 1)[0].decode(errors="replace")
            v_codec = await asyncio.wait_for(v_reader.readexactly(4), timeout=5.0)
            if v_codec != b"h264":
                raise RuntimeError(f"unexpected scrcpy video codec {v_codec!r}")
            log.info("scrcpy connected: device=%r codec=h264", dev_name)

            if a_reader is not None:
                audio_task = asyncio.create_task(self._audio_loop(a_reader))

            self._h264_norm.reset()
            while not self._stop_ev.is_set():
                hdr = await v_reader.readexactly(12)
                pts_flags, size = struct.unpack(">QI", hdr)
                if pts_flags & PACKET_FLAG_SESSION:
                    _flags, w, h = struct.unpack(">III", hdr)
                    tf = ViewportTransform.from_video(
                        w,
                        h,
                        crop_spec=self.cfg.adb_crop,
                        physical_size=self.display.active_size,
                        device_crop_portrait=dev_crop,
                        cutout_top=self.display.cutout_top,
                    )
                    new_region = tf.region()
                    with self._state_lock:
                        self._transform = tf
                    self._h264_norm.reset()
                    self._restart_decoder(w, h)
                    region_changed = new_region != self.region
                    self.region = new_region
                    log.info(
                        "scrcpy video session %dx%d -> canonical %dx%d (crop=%s)",
                        w, h, tf.canonical_w, tf.canonical_h, tf.video_crop,
                    )
                    if region_changed:
                        await self.on_change()
                    continue

                is_cfg = bool(pts_flags & PACKET_FLAG_CONFIG)
                is_key = bool(pts_flags & PACKET_FLAG_KEY_FRAME)
                payload = await v_reader.readexactly(size)
                self.video_packets += 1

                # Feed raw Annex-B straight to our persistent ffmpeg BGR decoder
                if self._decoder is not None:
                    self._decoder.feed(payload)

                au, key = self._h264_norm.process(payload, is_cfg, is_key)
                if au is None:
                    continue
                tf = self.transform
                out_sz = (tf.video_w, tf.video_h) if tf else (CANONICAL_PORTRAIT[0], CANONICAL_PORTRAIT[1])
                ts = time.time()
                flags = FLAG_KEY if key else 0
                for sid, st in list(self.streams.items()):
                    if st.settings.codec == "jpeg":
                        continue
                    st.out_size = out_sz
                    st.record(ts, len(au))
                    await self.on_frame(sid, KIND_H264, flags, au, out_sz, ts)
        finally:
            await self._cleanup_session(writers, ctrl_sock, audio_task, proc, serial, port, scid_hex)

    async def stop(self) -> None:
        self._stop_ev.set()
        self._wake.set()
        # Close active sockets first to trigger clean EOF exit in scrcpy-server
        with self._state_lock:
            ctrl = self._control_sock
            self._control_sock = None
        if ctrl is not None:
            with contextlib.suppress(Exception):
                ctrl.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(Exception):
                ctrl.close()
        for w in list(self._active_writers):
            with contextlib.suppress(Exception):
                w.close()
        if self._decoder is not None:
            self._decoder.close()
            self._decoder = None
        if self._server_proc is not None and self._server_proc.returncode is None:
            try:
                await asyncio.wait_for(self._server_proc.wait(), timeout=1.5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self._server_proc.terminate()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._server_proc.wait(), timeout=1.5)
                if self._active_scid and self._forwarded_serial:
                    with contextlib.suppress(Exception):
                        await _run_adb(
                            self._forwarded_serial, "shell", "pkill", "-f", f"scid={self._active_scid}", timeout=3.0
                        )
        if self._forwarded_port is not None and self._forwarded_serial:
            with contextlib.suppress(Exception):
                await _run_adb(self._forwarded_serial, "forward", "--remove", f"tcp:{self._forwarded_port}", timeout=3.0)
            self._forwarded_port = None
        await self._frame_server.stop()

    async def run(self) -> None:
        await self._frame_server.start()
        snap_task = asyncio.create_task(self._snapshot_loop())
        jpeg_task = asyncio.create_task(self._jpeg_viewers_loop())
        try:
            while not self._stop_ev.is_set():
                serial = self.display.serial
                if not serial or not self.display.alive:
                    await self.display.refresh_health()
                    serial = self.display.serial
                if not serial or not self.display.alive:
                    if self.region is not None:
                        self.region = None
                        await self.on_change()
                    await asyncio.sleep(self.RECONNECT_DELAY)
                    continue
                try:
                    await self._run_session(serial)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    if not self._stop_ev.is_set():
                        log.warning("scrcpy session ended (%s); reconnecting in %.1fs", e, self.RECONNECT_DELAY)
                if not self._stop_ev.is_set():
                    await asyncio.sleep(self.RECONNECT_DELAY)
        finally:
            snap_task.cancel()
            jpeg_task.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(snap_task, jpeg_task, return_exceptions=True)
            await self.stop()


# ---------------------------------------------------------------------------
# AdbInjector: scrcpy control-socket touch & key injection (+ adb fallback)
# ---------------------------------------------------------------------------

class AdbInjector:
    """Injects touch, zero-fling scroll drags, and key events onto the Android device."""

    TAP_HOLD = 0.06
    WHEEL_HOLD = 0.08          # 80ms hold before ACTION_UP eliminates Unity inertial fling
    WHEEL_STEP_S = 0.012       # 12ms per interpolated drag step
    WHEEL_COALESCE_S = 0.020   # merge rapid same-direction wheel bursts from gk-actions

    def __init__(self, cfg: Config, display: AdbDisplay, capture: AdbCapture, start_worker: bool = True) -> None:
        self.cfg = cfg
        self.display = display
        self.capture = capture
        self._lock = threading.Lock()
        self.down = False
        self._last_pos: tuple[float, float] = (0.5, 0.5)
        self._drag_start: tuple[float, float] | None = None
        self._queue: queue.Queue[tuple[Region | None, dict]] = queue.Queue()
        self._pending: tuple[Region | None, dict] | None = None
        if start_worker:
            threading.Thread(target=self._drain, name="adb-input", daemon=True).start()

    def submit(self, region: Region | None, ev: dict) -> None:
        """Non-blocking; events are injected in order on the adb-input thread."""
        self._queue.put((region, ev))

    def _next_item(self) -> tuple[Region | None, dict]:
        if self._pending is not None:
            item = self._pending
            self._pending = None
            return item
        return self._queue.get()

    def _drain(self) -> None:
        while True:
            region, ev = self._next_item()
            if ev.get("kind") == "wheel":
                ev = self._coalesce_wheel(ev)
            self.handle(region, ev)

    def _coalesce_wheel(self, first: dict) -> dict:
        """Merge rapid back-to-back same-direction wheel events into one smooth drag."""
        dy = float(first.get("dy", 0))
        if dy == 0:
            return first
        sign = 1 if dy > 0 else -1
        x = first.get("x")
        y = first.get("y")
        total_dy = dy
        deadline = time.monotonic() + self.WHEEL_COALESCE_S
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                nxt_region, nxt_ev = self._queue.get(timeout=rem)
            except queue.Empty:
                break
            if (
                nxt_ev.get("kind") == "wheel"
                and (1 if float(nxt_ev.get("dy", 0)) > 0 else -1) == sign
                and nxt_ev.get("x") == x
                and nxt_ev.get("y") == y
            ):
                total_dy += float(nxt_ev.get("dy", 0))
                deadline = time.monotonic() + self.WHEEL_COALESCE_S
            else:
                self._pending = (nxt_region, nxt_ev)
                break
        merged = dict(first)
        merged["dy"] = total_dy
        return merged

    def _send_ctrl(self, payload: bytes) -> bool:
        sock = self.capture.control_socket
        if sock is None:
            return False
        try:
            sock.sendall(payload)
            return True
        except OSError as e:
            log.debug("scrcpy control socket write failed (%s); falling back to adb shell", e)
            return False

    def _to_video(self, region: Region, x: float, y: float) -> tuple[int, int, int, int]:
        tf = self.capture.transform
        if tf is not None:
            vx, vy = tf.norm_to_video_px(x, y)
            return vx, vy, tf.video_w, tf.video_h
        vx = round(min(max(x, 0.0), 1.0) * max(0, region.w - 1))
        vy = round(min(max(y, 0.0), 1.0) * max(0, region.h - 1))
        return vx, vy, region.w, region.h

    def _to_phys(self, region: Region, x: float, y: float) -> tuple[int, int]:
        tf = self.capture.transform
        if tf is not None:
            return tf.norm_to_physical_px(x, y)
        return (
            round(min(max(x, 0.0), 1.0) * max(0, region.w - 1)),
            round(min(max(y, 0.0), 1.0) * max(0, region.h - 1)),
        )

    def _adb_shell(self, *args: str) -> None:
        serial = self.display.serial
        if not serial:
            return
        try:
            _run_adb_sync(serial, "shell", *args, timeout=5.0)
        except Exception as e:
            log.warning("adb shell input fallback failed: %s", e)

    def handle(self, region: Region | None, ev: dict) -> None:
        if region is None:
            return
        with self._lock:
            try:
                self._handle(region, ev)
            except Exception:
                log.exception("adb input failed")

    def _handle(self, region: Region, ev: dict) -> None:
        kind = ev.get("kind")
        if kind in ("down", "move", "up", "tap"):
            nx, ny = float(ev["x"]), float(ev["y"])
            self._last_pos = (nx, ny)
            vx, vy, sw, sh = self._to_video(region, nx, ny)
            if kind == "tap":
                hold = ev.get("hold")
                hold_s = min(max(float(hold), 0.02), 0.5) if hold is not None else self.TAP_HOLD
                if self._send_ctrl(encode_touch_event(ACTION_DOWN, vx, vy, sw, sh)):
                    time.sleep(hold_s)
                    self._send_ctrl(encode_touch_event(ACTION_UP, vx, vy, sw, sh))
                else:
                    px, py = self._to_phys(region, nx, ny)
                    self._adb_shell("input", "tap", str(px), str(py))
            elif kind == "down":
                self.down = True
                self._drag_start = (nx, ny)
                self._send_ctrl(encode_touch_event(ACTION_DOWN, vx, vy, sw, sh))
            elif kind == "move":
                if self.down:
                    self._send_ctrl(encode_touch_event(ACTION_MOVE, vx, vy, sw, sh))
            elif kind == "up":
                if self.down:
                    self.down = False
                    if not self._send_ctrl(encode_touch_event(ACTION_UP, vx, vy, sw, sh)) and self._drag_start:
                        x0, y0 = self._to_phys(region, *self._drag_start)
                        x1, y1 = self._to_phys(region, nx, ny)
                        self._adb_shell("input", "swipe", str(x0), str(y0), str(x1), str(y1), "150")
                    self._drag_start = None
        elif kind == "wheel":
            dy = float(ev.get("dy", 0))
            if dy == 0:
                return
            wx = float(ev["x"]) if ev.get("x") is not None else self._last_pos[0]
            wy = float(ev["y"]) if ev.get("y") is not None else self._last_pos[1]
            is_browser = False if ev.get("source") == "action" else None
            strokes = wheel_drag_strokes(wx, wy, dy, canonical_h=region.h, is_browser_delta=is_browser)
            for pts in strokes:
                vx0, vy0, sw, sh = self._to_video(region, *pts[0])
                if self._send_ctrl(encode_touch_event(ACTION_DOWN, vx0, vy0, sw, sh)):
                    for pt in pts[1:]:
                        time.sleep(self.WHEEL_STEP_S)
                        vx, vy, sw, sh = self._to_video(region, *pt)
                        self._send_ctrl(encode_touch_event(ACTION_MOVE, vx, vy, sw, sh))
                    # Hold stationary before releasing so Unity's ScrollRect sees zero release velocity.
                    time.sleep(self.WHEEL_HOLD)
                    vx_end, vy_end, sw, sh = self._to_video(region, *pts[-1])
                    self._send_ctrl(encode_touch_event(ACTION_UP, vx_end, vy_end, sw, sh))
                else:
                    x0, y0 = self._to_phys(region, *pts[0])
                    x1, y1 = self._to_phys(region, *pts[-1])
                    self._adb_shell("input", "swipe", str(x0), str(y0), str(x1), str(y1), "250")
        elif kind == "key":
            raw_key = str(ev.get("key", "")).strip()
            code = KEYCODE_MAP.get(raw_key.lower())
            if code is None:
                log.warning("unmapped Android key %r", raw_key)
                return
            if self._send_ctrl(encode_keycode_event(ACTION_DOWN, code)):
                self._send_ctrl(encode_keycode_event(ACTION_UP, code))
            else:
                self._adb_shell("input", "keyevent", str(code))
        elif kind == "text":
            raw_text = ev.get("text")
            if (
                not isinstance(raw_text, str)
                or not raw_text
                or len(raw_text) > MAX_TEXT_LEN
                or any(not (0x20 <= ord(ch) <= 0x7E) for ch in raw_text)
            ):
                log.warning("invalid adb text input payload %r", raw_text)
                return
            if not self._send_ctrl(encode_text_event(raw_text)):
                self._adb_shell("input", "text", _escape_adb_input_text(raw_text))
        else:
            log.warning("unknown adb input kind %r", kind)
