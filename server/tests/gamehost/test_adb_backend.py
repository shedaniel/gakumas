"""Unit tests for the Android ADB gamehost backend, scrcpy wire protocol, and headless Grabber IPC."""
from __future__ import annotations

import asyncio
import socket
import struct
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from gk.agent import frames
from gk.config import Config
from gk.gamehost import adb, main as gh_main
from gk.gamehost.capture import AUD, Region, START


# ---------------------------------------------------------------------------
# ADB output parsing
# ---------------------------------------------------------------------------

def test_parse_adb_devices_and_select_serial():
    out = (
        "* daemon not running; starting now at tcp:5037\n"
        "List of devices attached\n"
        "3B163W00GNN00000\tdevice\n"
        "OFFLINE123\toffline\n"
        "UNAUTH456\tunauthorized\n"
    )
    devs = adb.parse_adb_devices(out)
    assert devs == ["3B163W00GNN00000"]
    assert adb.select_serial("", devs) == "3B163W00GNN00000"
    assert adb.select_serial("3B163W00GNN00000", devs) == "3B163W00GNN00000"
    assert adb.select_serial("MISSING", devs) is None
    assert adb.select_serial("", []) is None


def test_parse_battery_oplus_dual_section():
    out = """Current OPLUS Battery Service state:
  PhoneTemp: 300
  level: 50
Current Battery Service state:
  AC powered: false
  USB powered: true
  Wireless powered: false
  level: 98
  temperature: 305
"""
    bat = adb.parse_battery(out)
    assert bat == {"battery_level": 98, "temperature_c": 30.5, "charging": True}


def test_parse_display_wm_power_and_focus():
    assert adb.parse_wm_size("Physical size: 1216x2640\n") == ((1216, 2640), None)
    assert adb.parse_wm_size("Physical size: 1216x2640\nOverride size: 1080x1920\n") == ((1216, 2640), (1080, 1920))
    assert adb.parse_cutout_top("cutout DisplayCutout{insets=Rect(0, 135 - 0, 0) waterfall=...}") == 135
    assert adb.parse_rotation("DisplayInfo{... rotation 1, state ON}") == 1
    assert adb.parse_screen_on("  mWakefulness=Awake\n") is True
    assert adb.parse_screen_on("  mWakefulness=Asleep\n") is False
    focus = "  mCurrentFocus=Window{3a53782 u0 com.bandainamcoent.idolmaster_gakuen/com.unity3d.player.UnityPlayerActivity}"
    assert adb.parse_focused_package(focus) == "com.bandainamcoent.idolmaster_gakuen"


def test_parse_gestural_nav_enabled():
    gestural_on = (
        "android\n"
        "[x] com.android.internal.systemui.navbar.gestural\n"
        "[ ] com.android.internal.systemui.navbar.threebutton\n"
    )
    threebutton_on = (
        "android\n"
        "[ ] com.android.internal.systemui.navbar.gestural\n"
        "[x] com.android.internal.systemui.navbar.threebutton\n"
    )
    narrow_only = (
        "android\n"
        "[x] com.android.internal.systemui.navbar.gestural_narrow_back\n"
    )
    assert adb.parse_gestural_nav_enabled(gestural_on) is True
    assert adb.parse_gestural_nav_enabled(threebutton_on) is False
    assert adb.parse_gestural_nav_enabled(narrow_only) is False


def test_parse_coloros_hide_navbar():
    assert adb.parse_coloros_hide_navbar("3\n") == "3"
    assert adb.parse_coloros_hide_navbar("1") == "1"
    assert adb.parse_coloros_hide_navbar("0\n") is None
    assert adb.parse_coloros_hide_navbar("null\n") is None
    assert adb.parse_coloros_hide_navbar("") is None
    assert adb.parse_coloros_hide_navbar("error") is None


def test_adb_display_disables_and_restores_gestural_nav_under_wm_size(tmp_path: Path, monkeypatch):
    calls: list[tuple[str | None, tuple[str, ...]]] = []
    overlay_list = (
        b"android\n"
        b"[x] com.android.internal.systemui.navbar.gestural\n"
        b"[ ] com.android.internal.systemui.navbar.threebutton\n"
    )
    health_out = (
        b"CPH2723\n__SEP__\n16\n__SEP__\n36\n__SEP__\n"
        b"Physical size: 1216x2640\n__SEP__\n"
        b"Current Battery Service state:\n  level: 95\n  temperature: 300\n  USB powered: true\n__SEP__\n"
        b"  mWakefulness=Awake\n__SEP__\n"
        b"  DisplayCutout{insets=Rect(0, 135 - 0, 0)} rotation 0\n"
    )

    async def fake_run_adb(serial: str | None, *args: str, timeout: float = 10.0):
        del timeout
        calls.append((serial, args))
        if args == ("devices",):
            return 0, b"List of devices attached\nTEST123\tdevice\n", b""
        if args[:1] == ("shell",) and len(args) == 2 and "__SEP__" in args[1]:
            return 0, health_out, b""
        if args == ("shell", "cmd", "overlay", "list", "android"):
            return 0, overlay_list, b""
        if args == ("shell", "settings", "get", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING):
            return 0, b"3\n", b""
        return 0, b"", b""

    monkeypatch.setattr(adb, "_run_adb", fake_run_adb)

    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb", adb_wm_size="1080x1920")
    disp = adb.AdbDisplay(cfg)
    asyncio.run(disp.ensure())

    assert disp._wm_size_applied is True
    assert disp._gesture_nav_disabled is True
    assert disp._prev_coloros_hide_navbar == "3"
    assert ("TEST123", ("shell", "wm", "size", "1080x1920")) in calls
    assert ("TEST123", ("shell", "cmd", "overlay", "list", "android")) in calls
    assert (
        "TEST123",
        ("shell", "cmd", "overlay", "enable-exclusive", adb.NAVBAR_THREEBUTTON_OVERLAY),
    ) in calls
    assert (
        "TEST123",
        ("shell", "settings", "put", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING, "0"),
    ) in calls

    calls.clear()
    asyncio.run(disp.cleanup())

    assert disp._wm_size_applied is False
    assert disp._gesture_nav_disabled is False
    assert disp._prev_coloros_hide_navbar is None
    assert calls == [
        ("TEST123", ("shell", "wm", "size", "reset")),
        ("TEST123", ("shell", "settings", "put", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING, "3")),
        ("TEST123", ("shell", "cmd", "overlay", "enable-exclusive", adb.NAVBAR_GESTURAL_OVERLAY)),
    ]


def test_adb_display_disables_coloros_hide_navbar_even_when_threebutton_already_enabled(tmp_path: Path, monkeypatch):
    """On ColorOS, `threebutton` overlay may already be `[x]` while `hide_navigationbar_enable=3`
    still keeps `homegesture_displayid_0` active in `InputDispatcherExtImpl`. `ensure()` must still
    set `hide_navigationbar_enable=0` and `cleanup()` must restore `3` without toggling overlays.
    """
    calls: list[tuple[str | None, tuple[str, ...]]] = []
    overlay_list = (
        b"android\n"
        b"[ ] com.android.internal.systemui.navbar.gestural\n"
        b"[x] com.android.internal.systemui.navbar.threebutton\n"
    )
    health_out = (
        b"CPH2723\n__SEP__\n16\n__SEP__\n36\n__SEP__\n"
        b"Physical size: 1216x2640\n__SEP__\n"
        b"Current Battery Service state:\n  level: 95\n__SEP__\n"
        b"  mWakefulness=Awake\n__SEP__\n"
        b"  rotation 0\n"
    )

    async def fake_run_adb(serial: str | None, *args: str, timeout: float = 10.0):
        del timeout
        calls.append((serial, args))
        if args == ("devices",):
            return 0, b"List of devices attached\nTEST123\tdevice\n", b""
        if args[:1] == ("shell",) and len(args) == 2 and "__SEP__" in args[1]:
            return 0, health_out, b""
        if args == ("shell", "cmd", "overlay", "list", "android"):
            return 0, overlay_list, b""
        if args == ("shell", "settings", "get", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING):
            return 0, b"3\n", b""
        return 0, b"", b""

    monkeypatch.setattr(adb, "_run_adb", fake_run_adb)

    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb", adb_wm_size="1080x1920")
    disp = adb.AdbDisplay(cfg)
    asyncio.run(disp.ensure())
    assert disp._gesture_nav_disabled is False
    assert disp._prev_coloros_hide_navbar == "3"
    assert not any("enable-exclusive" in a for _, a in calls)
    assert (
        "TEST123",
        ("shell", "settings", "put", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING, "0"),
    ) in calls

    calls.clear()
    asyncio.run(disp.cleanup())
    assert disp._prev_coloros_hide_navbar is None
    assert calls == [
        ("TEST123", ("shell", "wm", "size", "reset")),
        ("TEST123", ("shell", "settings", "put", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING, "3")),
    ]


def test_adb_display_skips_gesture_nav_switch_when_already_threebutton_or_disabled(tmp_path: Path, monkeypatch):
    calls: list[tuple[str | None, tuple[str, ...]]] = []
    overlay_list = (
        b"android\n"
        b"[ ] com.android.internal.systemui.navbar.gestural\n"
        b"[x] com.android.internal.systemui.navbar.threebutton\n"
    )
    health_out = (
        b"CPH2723\n__SEP__\n16\n__SEP__\n36\n__SEP__\n"
        b"Physical size: 1216x2640\n__SEP__\n"
        b"Current Battery Service state:\n  level: 95\n__SEP__\n"
        b"  mWakefulness=Awake\n__SEP__\n"
        b"  rotation 0\n"
    )

    async def fake_run_adb(serial: str | None, *args: str, timeout: float = 10.0):
        del timeout
        calls.append((serial, args))
        if args == ("devices",):
            return 0, b"List of devices attached\nTEST123\tdevice\n", b""
        if args[:1] == ("shell",) and len(args) == 2 and "__SEP__" in args[1]:
            return 0, health_out, b""
        if args == ("shell", "cmd", "overlay", "list", "android"):
            return 0, overlay_list, b""
        if args == ("shell", "settings", "get", "secure", adb.COLOROS_HIDE_NAVBAR_SETTING):
            return 0, b"null\n", b""
        return 0, b"", b""

    monkeypatch.setattr(adb, "_run_adb", fake_run_adb)

    # 1. Already on threebutton + non-ColorOS (`null`) -> no enable-exclusive or settings put
    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb", adb_wm_size="1080x1920")
    disp = adb.AdbDisplay(cfg)
    asyncio.run(disp.ensure())
    assert disp._wm_size_applied is True
    assert disp._gesture_nav_disabled is False
    assert disp._prev_coloros_hide_navbar is None
    assert not any("enable-exclusive" in a for _, a in calls)
    assert not any("put" in a for _, a in calls)
    calls.clear()
    asyncio.run(disp.cleanup())
    assert calls == [("TEST123", ("shell", "wm", "size", "reset"))]

    # 2. GK_ADB_DISABLE_GESTURE_NAV=0 -> never queries overlays or settings
    calls.clear()
    cfg_opt_out = Config(
        root=tmp_path,
        data=tmp_path / "data",
        backend="adb",
        adb_wm_size="1080x1920",
        adb_disable_gesture_nav=False,
    )
    disp2 = adb.AdbDisplay(cfg_opt_out)
    asyncio.run(disp2.ensure())
    assert disp2._wm_size_applied is True
    assert disp2._gesture_nav_disabled is False
    assert disp2._prev_coloros_hide_navbar is None
    assert not any("overlay" in a for _, a in calls)
    assert not any("settings" in a for _, a in calls)


# ---------------------------------------------------------------------------
# H.264 Annex-B splitter & normalizer
# ---------------------------------------------------------------------------

def test_split_annex_b_nals_mixed_start_codes():
    sps = b"\x67\x64\x00\x20\xac"
    pps = b"\x68\xee\x3c\x80"
    idr = b"\x65\xb8\x40\xa7"
    buf = b"\x00\x00\x00\x01" + sps + b"\x00\x00\x01" + pps + b"\x00\x00\x00\x01" + idr
    assert adb.split_annex_b_nals(buf) == [sps, pps, idr]


def test_h264_normalizer_caches_params_and_prepends_on_keyframe():
    norm = adb.H264Normalizer()
    sps = b"\x67\x64\x00\x20"
    pps = b"\x68\xee\x3c\x80"
    idr = b"\x65\xb8\x40\xa7"
    pframe = b"\x41\xe2\x21\x8f"

    # Config packet only caches SPS/PPS and emits no access unit
    au, key = norm.process(START + sps + START + pps, is_config=True, is_key=False)
    assert au is None and key is False
    assert norm.params == [sps, pps]

    # IDR keyframe without inline SPS/PPS gets AUD + SPS + PPS + IDR
    au, key = norm.process(START + idr, is_config=False, is_key=True)
    assert key is True
    assert au == AUD + START + sps + START + pps + START + idr
    assert norm.last_keyframe == au

    # Keyframe that ALREADY carries SPS is not duplicated; existing AUD is stripped
    au2, key2 = norm.process(AUD + START + sps + START + pps + START + idr, is_config=False, is_key=True)
    assert key2 is True
    assert au2 == AUD + START + sps + START + pps + START + idr

    # P-frame gets AUD + slice and key=False
    au3, key3 = norm.process(START + pframe, is_config=False, is_key=False)
    assert key3 is False
    assert au3 == AUD + START + pframe


# ---------------------------------------------------------------------------
# Viewport crop & coordinate inverse-mapping math
# ---------------------------------------------------------------------------

def test_compute_device_crop_cph2723_and_overrides():
    # CPH2723 1216x2640 (19.5:9) with 135px top cutout -> centered 1216x2160 at y=240 (>= 135)
    assert adb.compute_device_crop("auto", 1216, 2640, cutout_top=135) == (0, 240, 1216, 2160)
    # Already exact 9:16 (e.g. wm size 1080x1920) -> no crop
    assert adb.compute_device_crop("auto", 1080, 1920, cutout_top=0) is None
    # Cutout larger than centered top margin shifts crop down cleanly below cutout
    assert adb.compute_device_crop("auto", 1080, 2080, cutout_top=120) == (0, 120, 1080, 1920)
    # Explicit x,y,w,h and scrcpy w:h:x:y syntaxes
    assert adb.compute_device_crop("10,200,1200,2132", 1216, 2640) == (10, 200, 1200, 2132)
    assert adb.compute_device_crop("1216:2160:0:240", 1216, 2640) == (0, 240, 1216, 2160)
    assert adb.compute_device_crop("host-auto", 1216, 2640) is None
    assert adb.compute_device_crop("none", 1216, 2640) is None


def test_viewport_transform_device_cropped_portrait_and_landscape():
    # Portrait: device-cropped 1216x2160@0,240 scaled to exact 540x960 by scrcpy
    tf_p = adb.ViewportTransform.from_video(
        540, 960, crop_spec="auto", physical_size=(1216, 2640), device_crop_portrait=(0, 240, 1216, 2160)
    )
    assert tf_p.region() == Region(0, 0, 540, 960, full=False)
    assert tf_p.video_crop == (0, 0, 540, 960)
    assert tf_p.viewport_rect_physical() == {"x": 0, "y": 240, "w": 1216, "h": 2160}
    assert tf_p.norm_to_video_px(0.0, 0.0) == (0, 0)
    assert tf_p.norm_to_video_px(1.0, 1.0) == (539, 959)
    assert tf_p.norm_to_video_px(0.5, 0.5) == (270, 480)
    assert tf_p.norm_to_physical_px(0.0, 0.0) == (0, 240)
    assert tf_p.norm_to_physical_px(0.5, 0.5) == (608, 1320)
    assert tf_p.norm_to_physical_px(1.0, 1.0) == (1215, 2399)

    # Landscape rotation: scrcpy transposes crop -> video 960x540, canonical 960x540
    tf_l = adb.ViewportTransform.from_video(
        960, 540, crop_spec="auto", physical_size=(1216, 2640), device_crop_portrait=(0, 240, 1216, 2160)
    )
    assert tf_l.region() == Region(0, 0, 960, 540, full=False)
    assert tf_l.viewport_rect_physical() == {"x": 240, "y": 0, "w": 2160, "h": 1216}
    assert tf_l.norm_to_video_px(0.5, 0.5) == (480, 270)
    assert tf_l.norm_to_physical_px(0.0, 0.0) == (240, 0)
    assert tf_l.norm_to_physical_px(1.0, 1.0) == (2399, 1215)


def test_viewport_transform_host_crop_and_inverse_touch():
    # Uncropped full 552x1200 stream from CPH2723, cropped on host to 9:16
    tf = adb.ViewportTransform.from_video(
        552, 1200, crop_spec="host-auto", physical_size=(1216, 2640), device_crop_portrait=None, cutout_top=135
    )
    vx, vy, vw, vh = tf.video_crop
    assert vw == 552 and vh == 981
    assert vx == 0 and vy == (1200 - 981) // 2  # 109 >= scaled cutout (61)
    assert tf.region() == Region(0, 0, 540, 960, full=False)

    # Verify normalize_bgr crops the exact active band and outputs (960, 540, 3)
    src = np.zeros((1200, 552, 3), dtype=np.uint8)
    src[vy:vy + vh, vx:vx + vw] = (10, 120, 240)
    norm = tf.normalize_bgr(src)
    assert norm.shape == (960, 540, 3)
    assert tuple(int(c) for c in norm[0, 0]) == (10, 120, 240)
    assert tuple(int(c) for c in norm[-1, -1]) == (10, 120, 240)

    # Inverse touch mapping lands strictly inside the cropped video region
    assert tf.norm_to_video_px(0.0, 0.0) == (0, vy)
    assert tf.norm_to_video_px(1.0, 1.0) == (551, vy + vh - 1)
    assert tf.norm_to_video_px(0.5, 0.5) == (276, vy + round(0.5 * (vh - 1)))


# ---------------------------------------------------------------------------
# Scrcpy control messages & zero-fling wheel drag
# ---------------------------------------------------------------------------

def test_encode_touch_and_keycode_wire_format():
    pkt = adb.encode_touch_event(adb.ACTION_DOWN, 270, 480, 540, 960)
    assert len(pkt) == 32
    typ, act, pid, x, y, sw, sh, press, abtn, btns = struct.unpack(">BBqiiHHHii", pkt)
    assert (typ, act, pid, x, y, sw, sh, press, abtn, btns) == (
        2, 0, -2, 270, 480, 540, 960, 0xFFFF, 0, 0
    )

    pkt_up = adb.encode_touch_event(adb.ACTION_UP, 270, 480, 540, 960)
    assert struct.unpack(">BBqiiHHHii", pkt_up)[7] == 0

    kpkt = adb.encode_keycode_event(adb.ACTION_DOWN, 4)
    assert len(kpkt) == 14
    assert struct.unpack(">BBiii", kpkt) == (0, 0, 4, 0, 0)

    tpkt = adb.encode_text_event("ABCD1234")
    assert struct.unpack(">BI", tpkt[:5]) == (adb.SC_CONTROL_MSG_TYPE_INJECT_TEXT, 8)
    assert tpkt[5:] == b"ABCD1234"


def test_wheel_drag_strokes_direction_clamping_and_splitting():
    # Positive dy scrolls content up -> finger drags UP (y decreases)
    up = adb.wheel_drag_strokes(0.5, 0.5, dy=2.0, canonical_h=960, px_per_notch=40.0, steps=8)
    assert len(up) == 1
    assert len(up[0]) == 9
    assert up[0][0][1] > up[0][-1][1]
    assert abs((up[0][0][1] - up[0][-1][1]) * 960 - 80.0) < 1e-6

    # Negative dy scrolls content down -> finger drags DOWN (y increases)
    dn = adb.wheel_drag_strokes(0.5, 0.5, dy=-2.0, canonical_h=960, px_per_notch=40.0, steps=8)
    assert len(dn) == 1 and dn[0][0][1] < dn[0][-1][1]

    # Browser WheelEvent deltaY=100 equals 1 notch (40 px)
    browser = adb.wheel_drag_strokes(0.5, 0.5, dy=100.0, canonical_h=960, px_per_notch=40.0, steps=4)
    assert abs((browser[0][0][1] - browser[0][-1][1]) * 960 - 40.0) < 1e-6

    # Large scroll splits into multiple strokes and never violates Android gesture edge margins
    big = adb.wheel_drag_strokes(0.01, 0.99, dy=25.0, canonical_h=960, px_per_notch=40.0, steps=6)
    assert len(big) >= 2
    for stroke in big:
        for sx, sy in stroke:
            assert 0.08 <= sx <= 0.92
            assert 0.08 <= sy <= 0.92


def test_adb_injector_control_socket_wheel_and_fallback(tmp_path: Path, monkeypatch):
    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb")
    disp = adb.AdbDisplay(cfg)
    disp.serial = "TEST123"
    cap = adb.AdbCapture(cfg, disp, on_frame=None, on_change=None)  # type: ignore[arg-type]
    cap._transform = adb.ViewportTransform.from_video(540, 960)

    s_client, s_server = socket.socketpair()
    s_server.settimeout(1.0)
    cap._control_sock = s_client

    sleeps: list[float] = []
    monkeypatch.setattr(adb.time, "sleep", lambda d: sleeps.append(d))

    inj = adb.AdbInjector(cfg, disp, cap, start_worker=False)
    reg = Region(0, 0, 540, 960, full=False)

    # 1. Tap -> DOWN, hold, UP (2 x 32 bytes)
    inj.handle(reg, {"kind": "tap", "x": 0.5, "y": 0.25, "hold": 0.05})
    raw = s_server.recv(64)
    assert len(raw) == 64
    d_pkt = struct.unpack(">BBqiiHHHii", raw[:32])
    u_pkt = struct.unpack(">BBqiiHHHii", raw[32:])
    assert d_pkt[1] == adb.ACTION_DOWN and d_pkt[3:5] == (270, 240)
    assert u_pkt[1] == adb.ACTION_UP and u_pkt[3:5] == (270, 240)
    assert sleeps == [0.05]

    # 2. Wheel -> DOWN + 10*MOVE + 80ms hold + UP (12 x 32 bytes)
    sleeps.clear()
    inj.handle(reg, {"kind": "wheel", "x": 0.5, "y": 0.5, "dy": 1})
    buf = bytearray()
    while len(buf) < 12 * 32:
        buf += s_server.recv(4096)
    actions = [struct.unpack(">BBqiiHHHii", buf[i:i + 32])[1] for i in range(0, len(buf), 32)]
    assert actions[0] == adb.ACTION_DOWN
    assert actions[1:-1] == [adb.ACTION_MOVE] * 10
    assert actions[-1] == adb.ACTION_UP
    assert sleeps[-1] == pytest.approx(adb.AdbInjector.WHEEL_HOLD)

    # 3. Key Escape -> KEYCODE_BACK (4) DOWN + UP
    inj.handle(reg, {"kind": "key", "key": "Escape"})
    kraw = s_server.recv(28)
    assert struct.unpack(">BBiii", kraw[:14]) == (0, adb.ACTION_DOWN, 4, 0, 0)
    assert struct.unpack(">BBiii", kraw[14:]) == (0, adb.ACTION_UP, 4, 0, 0)

    # 3b. Text -> TYPE_INJECT_TEXT (1) + length + UTF-8 bytes
    inj.handle(reg, {"kind": "text", "text": "AB12CD34"})
    traw = s_server.recv(13)
    assert struct.unpack(">BI", traw[:5]) == (1, 8)
    assert traw[5:] == b"AB12CD34"

    # Invalid / non-ASCII text is ignored without writing to socket
    inj.handle(reg, {"kind": "text", "text": "日本語"})
    inj.handle(reg, {"kind": "text", "text": ""})
    inj.handle(reg, {"kind": "text", "text": "A" * 65})

    # 4. Control socket disconnected -> falls back to `adb shell input tap` & `adb shell input text`
    cap._control_sock = None
    s_client.close()
    s_server.close()
    adb_calls: list[tuple[str | None, tuple[str, ...]]] = []
    monkeypatch.setattr(adb, "_run_adb_sync", lambda ser, *a, **_kw: (adb_calls.append((ser, a)) or (0, b"", b"")))
    inj.handle(reg, {"kind": "tap", "x": 0.5, "y": 0.5})
    inj.handle(reg, {"kind": "text", "text": "AB12CD34"})
    inj.handle(reg, {"kind": "text", "text": "hi;rm"})
    inj.handle(reg, {"kind": "text", "text": "hello world"})
    inj.handle(reg, {"kind": "text", "text": "a'b"})
    inj.handle(reg, {"kind": "text", "text": "$(id)"})
    inj.handle(reg, {"kind": "text", "text": "`id`"})
    assert adb_calls == [
        ("TEST123", ("shell", "input", "tap", "270", "480")),
        ("TEST123", ("shell", "input", "text", "AB12CD34")),
        ("TEST123", ("shell", "input", "text", "'hi;rm'")),
        ("TEST123", ("shell", "input", "text", "hello%sworld")),
        ("TEST123", ("shell", "input", "text", "'a'\"'\"'b'")),
        ("TEST123", ("shell", "input", "text", "'$(id)'")),
        ("TEST123", ("shell", "input", "text", "'`id`'")),
    ]


def test_adb_injector_horizontal_swipe_under_wm_size_override(tmp_path: Path):
    """Under `wm size 1080x1920` on a `1216x2640` device (`crop=None`, scrcpy video `540x960`),
    an interior horizontal swipe `(0.82, 0.67) -> (0.18, 0.67)` sends `ACTION_DOWN`/`ACTION_MOVE`/
    `ACTION_UP` in `540x960` video coordinates matching scrcpy's `videoSize`.
    """
    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb", adb_wm_size="1080x1920")
    disp = adb.AdbDisplay(cfg)
    disp.serial = "TEST123"
    disp.physical_size = (1216, 2640)
    disp.override_size = (1080, 1920)
    cap = adb.AdbCapture(cfg, disp, on_frame=None, on_change=None)  # type: ignore[arg-type]
    cap._transform = adb.ViewportTransform.from_video(
        540, 960, crop_spec="auto", physical_size=disp.active_size, device_crop_portrait=None
    )

    s_client, s_server = socket.socketpair()
    s_server.settimeout(1.0)
    cap._control_sock = s_client

    inj = adb.AdbInjector(cfg, disp, cap, start_worker=False)
    reg = Region(0, 0, 540, 960, full=False)

    inj.handle(reg, {"kind": "down", "x": 0.82, "y": 0.67})
    inj.handle(reg, {"kind": "move", "x": 0.50, "y": 0.67})
    inj.handle(reg, {"kind": "up", "x": 0.18, "y": 0.67})

    raw = s_server.recv(96)
    s_client.close()
    s_server.close()
    assert len(raw) == 96
    pkts = [struct.unpack(">BBqiiHHHii", raw[i:i + 32]) for i in range(0, 96, 32)]
    assert [p[1] for p in pkts] == [adb.ACTION_DOWN, adb.ACTION_MOVE, adb.ACTION_UP]
    # screen_w, screen_h must match scrcpy video size (540, 960)
    assert all(p[5:7] == (540, 960) for p in pkts)
    assert pkts[0][3:5] == (round(0.82 * 539), round(0.67 * 959))
    assert pkts[1][3:5] == (round(0.50 * 539), round(0.67 * 959))
    assert pkts[2][3:5] == (round(0.18 * 539), round(0.67 * 959))


def test_adb_injector_coalesces_wheel_burst(tmp_path: Path):
    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb")
    disp = adb.AdbDisplay(cfg)
    cap = adb.AdbCapture(cfg, disp, on_frame=None, on_change=None)  # type: ignore[arg-type]
    inj = adb.AdbInjector(cfg, disp, cap, start_worker=False)
    reg = Region(0, 0, 540, 960, full=False)
    inj.submit(reg, {"kind": "wheel", "x": 0.5, "y": 0.5, "dy": 1})
    inj.submit(reg, {"kind": "wheel", "x": 0.5, "y": 0.5, "dy": 1})
    inj.submit(reg, {"kind": "tap", "x": 0.2, "y": 0.3})

    merged = inj._coalesce_wheel({"kind": "wheel", "x": 0.5, "y": 0.5, "dy": 1})
    assert merged["dy"] == 3.0
    # The trailing tap was preserved in _pending and returned next
    nxt_reg, nxt_ev = inj._next_item()
    assert nxt_reg == reg and nxt_ev["kind"] == "tap"


# ---------------------------------------------------------------------------
# Local FrameServer IPC + headless Grabber (zero X11)
# ---------------------------------------------------------------------------

def test_frame_server_and_headless_grabber_ipc(monkeypatch):
    # Ensure Grabber NEVER opens an X11 display in ADB mode
    def _forbid_x11(*_a, **_kw):
        raise AssertionError("X11 Display must not be opened in ADB mode")

    monkeypatch.setattr(frames.display, "Display", _forbid_x11)

    # Use a short /tmp dir so Unix socket path stays well below Linux's 108-byte limit
    with tempfile.TemporaryDirectory(prefix="gk-adb-") as td:
        sock_path = Path(td) / "frame.sock"
        current: list[tuple[np.ndarray | None, float]] = [(None, 0.0)]

        ready = threading.Event()
        stop_loop = threading.Event()
        loop_holder: list[asyncio.AbstractEventLoop] = []

        def run_server():
            loop = asyncio.new_event_loop()
            loop_holder.append(loop)
            asyncio.set_event_loop(loop)
            srv = adb.FrameServer(sock_path, lambda: current[0])

            async def _main():
                await srv.start()
                ready.set()
                while not stop_loop.is_set():
                    await asyncio.sleep(0.01)
                await srv.stop()

            loop.run_until_complete(_main())
            loop.close()

        t = threading.Thread(target=run_server, daemon=True)
        t.start()
        assert ready.wait(timeout=3.0)

        try:
            cfg = Config(data=Path(td), backend="adb", adb_frame_socket=sock_path)
            g = frames.Grabber(cfg, screencap_fallback=False)
            assert g._d is None

            # Before first frame decoded -> returns None cleanly
            assert g.grab() is None

            # Publish a synthetic 540x960 BGR frame with distinct pixel coordinates
            img = np.zeros((960, 540, 3), dtype=np.uint8)
            img[:, :, 0] = np.arange(540, dtype=np.uint8)[None, :] % 251
            img[:, :, 1] = np.arange(960, dtype=np.uint8)[:, None] % 251
            img[:, :, 2] = 77
            current[0] = (img, time.time())

            got = g.grab()
            assert got is not None
            assert got.shape == (960, 540, 3)
            assert np.array_equal(got, img)
            assert g.region == frames.Region(0, 0, 540, 960)

            # Partial crop grab returns exact slice
            sub = g.grab(part=(20, 40, 120, 80))
            assert sub is not None
            assert sub.shape == (80, 120, 3)
            assert np.array_equal(sub, img[40:120, 20:140])

            # Out-of-bounds crop returns None cleanly
            assert g.grab(part=(500, 900, 100, 100)) is None

            # Auto-detection: even with backend="x11", an active adb_frame_socket switches Grabber to IPC
            g_auto = frames.Grabber(Config(data=Path(td), backend="x11", adb_frame_socket=sock_path), screencap_fallback=False)
            assert g_auto._d is None
            got2 = g_auto.grab(part=(0, 0, 32, 32))
            assert got2 is not None and np.array_equal(got2, img[:32, :32])

            g.close()
            g_auto.close()
        finally:
            stop_loop.set()
            t.join(timeout=3.0)
            assert not sock_path.exists()


# ---------------------------------------------------------------------------
# GameHost backend switching & status schema
# ---------------------------------------------------------------------------

def test_gamehost_backend_switching(tmp_path: Path, monkeypatch):
    # Guard X11 classes so ADB mode cannot touch them
    def _forbid(*_a, **_kw):
        raise AssertionError("X11 backend must not be instantiated when backend='adb'")

    monkeypatch.setattr(gh_main, "XServer", _forbid)
    monkeypatch.setattr(gh_main, "Game", _forbid)
    monkeypatch.setattr(gh_main, "Capture", _forbid)
    monkeypatch.setattr(gh_main, "Injector", _forbid)

    cfg = Config(root=tmp_path, data=tmp_path / "data", backend="adb", adb_serial="3B163W00GNN00000")
    host = gh_main.GameHost(cfg)
    assert isinstance(host.x, adb.AdbDisplay)
    assert isinstance(host.game, adb.AdbGame)
    assert isinstance(host.capture, adb.AdbCapture)
    assert isinstance(host.injector, adb.AdbInjector)

    host.x._alive = True
    host.x.model = "CPH2723"
    host.x.battery_level = 99
    host.x.temperature_c = 30.5
    host.x.charging = True
    host.x.screen_on = True
    host.x.physical_size = (1216, 2640)
    host.capture._transform = adb.ViewportTransform.from_video(
        540, 960, physical_size=(1216, 2640), device_crop_portrait=(0, 240, 1216, 2160)
    )
    host.capture.region = host.capture._transform.region()

    st = host.status()
    assert st["display"]["name"] == "adb:3B163W00GNN00000"
    assert st["display"]["alive"] is True
    assert st["display"]["backend"] == "adb"
    assert st["display"]["model"] == "CPH2723"
    assert st["display"]["battery_level"] == 99
    assert st["display"]["temperature_c"] == 30.5
    assert st["display"]["charging"] is True
    assert st["display"]["screen_on"] is True
    assert st["display"]["physical_size"] == [1216, 2640]
    assert st["display"]["viewport_rect"] == {"x": 0, "y": 240, "w": 1216, "h": 2160}
    assert st["capture"]["region"] == {"x": 0, "y": 0, "w": 540, "h": 960, "full": False}
    assert st["game"]["state"] == "stopped"

    with pytest.raises(ValueError, match="unsupported GK_BACKEND"):
        gh_main.GameHost(Config(root=tmp_path, data=tmp_path / "data", backend="bogus"))
