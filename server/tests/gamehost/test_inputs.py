"""Unit tests for X11 XTest Injector (`kind: "key"` hold & `kind: "text"` ASCII typing)."""
from __future__ import annotations

from pathlib import Path

import pytest
from Xlib import X, XK

from gk.config import Config
from gk.gamehost import inputs
from gk.gamehost.capture import Region


class FakeDisplay:
    def __init__(self) -> None:
        self.syncs = 0
        self._sym_to_code: dict[int, int] = {
            XK.string_to_keysym("Shift_L"): 50,
            XK.string_to_keysym("BackSpace"): 22,
            XK.string_to_keysym("Return"): 36,
            XK.string_to_keysym("A"): 38,
            XK.string_to_keysym("a"): 38,
            XK.string_to_keysym("b"): 56,
            XK.string_to_keysym("9"): 18,
            XK.string_to_keysym("exclam"): 10,
            XK.string_to_keysym("space"): 65,
        }

    def keysym_to_keycode(self, sym: int) -> int:
        return self._sym_to_code.get(sym, 0)

    def sync(self) -> None:
        self.syncs += 1


def _make_injector(tmp_path: Path, monkeypatch):
    cfg = Config(root=tmp_path, data=tmp_path / "data")
    inj = inputs.Injector(cfg, start_worker=False)
    disp = FakeDisplay()
    inj._d = disp  # type: ignore[assignment]

    events: list[tuple[int, int]] = []
    sleeps: list[float] = []

    def fake_input(d, event_type, detail=0, **_kw):
        assert d is disp
        events.append((event_type, detail))

    monkeypatch.setattr(inputs.xtest, "fake_input", fake_input)
    monkeypatch.setattr(inputs.time, "sleep", lambda sec: sleeps.append(sec))
    return inj, disp, events, sleeps


def test_key_event_holds_before_release(tmp_path: Path, monkeypatch):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)

    inj.handle(reg, {"kind": "key", "key": "BackSpace"})

    assert events == [(X.KeyPress, 22), (X.KeyRelease, 22)]
    assert sleeps == [pytest.approx(inputs.Injector.KEY_HOLD)]
    assert disp.syncs == 2


def test_text_event_wraps_shift_and_paces_keys(tmp_path: Path, monkeypatch):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)

    inj.handle(reg, {"kind": "text", "text": "Ab9!"})

    shift = 50
    assert events == [
        # 'A' (shifted)
        (X.KeyPress, shift),
        (X.KeyPress, 38),
        (X.KeyRelease, 38),
        (X.KeyRelease, shift),
        # 'b' (unshifted)
        (X.KeyPress, 56),
        (X.KeyRelease, 56),
        # '9' (unshifted)
        (X.KeyPress, 18),
        (X.KeyRelease, 18),
        # '!' (shifted)
        (X.KeyPress, shift),
        (X.KeyPress, 10),
        (X.KeyRelease, 10),
        (X.KeyRelease, shift),
    ]
    h = inputs.Injector.KEY_HOLD
    g = inputs.Injector.TEXT_KEY_GAP
    assert sleeps == pytest.approx([h, g, h, g, h, g, h])
    assert disp.syncs == 8


@pytest.mark.parametrize(
    "bad_text",
    [
        "",
        None,
        12345,
        "あいうえ",
        "ABCD\n1234",
        "ABCD\t1234",
        "A" * 65,
        "\x1fABC",
        "\x7fABC",
    ],
)
def test_text_event_rejects_invalid_payloads(tmp_path: Path, monkeypatch, bad_text):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)

    inj.handle(reg, {"kind": "text", "text": bad_text})

    assert events == []
    assert sleeps == []
    assert disp.syncs == 0


def test_text_event_releases_shift_when_keypress_raises(tmp_path: Path, monkeypatch):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)
    shift = 50

    def flaky_input(d, event_type, detail=0, **_kw):
        assert d is disp
        if event_type == X.KeyPress and detail == 38:
            raise RuntimeError("xtest keypress failed")
        events.append((event_type, detail))

    monkeypatch.setattr(inputs.xtest, "fake_input", flaky_input)

    inj.handle(reg, {"kind": "text", "text": "A"})

    assert events == [(X.KeyPress, shift), (X.KeyRelease, shift)]
    assert sleeps == []
    assert disp.syncs == 1
    assert inj._d is None


def test_text_event_releases_key_and_shift_when_sync_raises(tmp_path: Path, monkeypatch):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)
    shift = 50
    sync_calls = 0

    def flaky_sync() -> None:
        nonlocal sync_calls
        sync_calls += 1
        if sync_calls == 1:
            raise RuntimeError("x11 sync failed")
        disp.syncs += 1

    monkeypatch.setattr(disp, "sync", flaky_sync)

    inj.handle(reg, {"kind": "text", "text": "A"})

    assert events == [
        (X.KeyPress, shift),
        (X.KeyPress, 38),
        (X.KeyRelease, 38),
        (X.KeyRelease, shift),
    ]
    assert sleeps == []
    assert disp.syncs == 1
    assert inj._d is None


def test_text_event_rejects_unmapped_char_or_shift_upfront(tmp_path: Path, monkeypatch):
    inj, disp, events, sleeps = _make_injector(tmp_path, monkeypatch)
    reg = Region(0, 0, 540, 960, full=False)

    # '?' ('question') is not in FakeDisplay._sym_to_code; 'b' before it must not be emitted.
    inj.handle(reg, {"kind": "text", "text": "b?"})
    assert events == []
    assert sleeps == []
    assert disp.syncs == 0

    # Missing Shift_L must reject upfront before emitting unshifted leading chars.
    del disp._sym_to_code[XK.string_to_keysym("Shift_L")]
    inj.handle(reg, {"kind": "text", "text": "bA"})
    assert events == []
    assert sleeps == []
    assert disp.syncs == 0
