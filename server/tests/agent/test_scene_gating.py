"""Tests for Run._scene local blank-fade, early-settle, and identical-frame gating."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import actions
from gk.agent.scene import El, View


class _FakeService:
    def __init__(self, frames: list[np.ndarray], views: list[View] | None = None):
        self._frames = list(frames)
        self._frame_idx = 0
        self._views = list(views or [])
        self._view_idx = 0
        self.view: View | None = None
        self.scene_raw: dict = {}
        self.scene_event = asyncio.Event()
        self.game = {"state": "running", "pid": 1}
        self.region = SimpleNamespace(x=0, y=0, w=540, h=960)
        self._grabber = self
        self.read_requests = 0
        self.sent: list[dict] = []

    @property
    def grabber(self):
        return self

    def set_region(self, r):
        self.region = r

    def grab(self, part=None):
        idx = min(self._frame_idx, len(self._frames) - 1)
        self._frame_idx += 1
        f = self._frames[idx]
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    async def send(self, text: str) -> bool:
        self.sent.append(json.loads(text))
        return True

    async def publish_run(self, _r) -> None:
        return None

    async def request_read(self) -> None:
        self.read_requests += 1
        if self._view_idx < len(self._views):
            v = self._views[self._view_idx]
            self._view_idx += 1
            self.view = View(list(v.elements), time.time())
            self.scene_event.set()


def _make_run(service: _FakeService) -> actions.Run:
    proc = actions.Procedure("test", "Test", lambda _r: asyncio.sleep(0))
    return actions.Run(service, proc)


def test_is_blank_transition_frame_strict_dark_ui_safety():
    black = np.zeros((960, 540, 3), dtype=np.uint8)
    near_black = np.full((960, 540, 3), 6, dtype=np.uint8)
    white = np.full((960, 540, 3), 252, dtype=np.uint8)
    assert actions.is_blank_transition_frame(black) is True
    assert actions.is_blank_transition_frame(near_black) is True
    assert actions.is_blank_transition_frame(white) is True

    # Safety guard: a dark UI screen with even a tiny white/gray text patch must NEVER be skipped!
    dark_with_text = np.zeros((960, 540, 3), dtype=np.uint8)
    dark_with_text[880:896, 460:510] = (180, 180, 180)
    assert actions.is_blank_transition_frame(dark_with_text) is False

    # Safety guard: a dark UI screen with a dim colored button (e.g. orange/blue) must NEVER be skipped!
    dark_with_dim_btn = np.zeros((960, 540, 3), dtype=np.uint8)
    dark_with_dim_btn[500:520, 200:260] = (15, 45, 70)
    assert actions.is_blank_transition_frame(dark_with_dim_btn) is False

    # Safety guard: a white screen with dark text must NEVER be skipped!
    white_with_text = np.full((960, 540, 3), 250, dtype=np.uint8)
    white_with_text[400:412, 200:240] = (40, 40, 40)
    assert actions.is_blank_transition_frame(white_with_text) is False


def test_scene_waits_out_black_fade_locally_before_requesting_ocr(monkeypatch):
    black = np.zeros((960, 540, 3), dtype=np.uint8)
    ui = np.full((960, 540, 3), 120, dtype=np.uint8)
    expected_view = View([El("button", (0.4, 0.8, 0.2, 0.06), "次へ", "primary")], 0.0)

    monkeypatch.setattr(actions, "LOCAL_POLL_S", 0.005)
    svc = _FakeService([black, black, ui], [expected_view])
    run = _make_run(svc)

    got = asyncio.run(run.scene(timeout=2.0))
    assert got.find("次へ") is not None
    # Zero wasted OCR requests during the two black frames; exactly 1 request once UI appeared!
    assert svc.read_requests == 1


def test_scene_returns_empty_view_on_sustained_black_fade_without_ocr(monkeypatch):
    black = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(actions, "LOCAL_POLL_S", 0.005)
    monkeypatch.setattr(actions, "BLANK_WAIT_CAP_S", 0.02)

    svc = _FakeService([black], [])
    run = _make_run(svc)

    got = asyncio.run(run.scene(timeout=1.0))
    assert got.elements == []
    assert svc.read_requests == 0


def test_scene_settles_early_after_tap_when_frame_changes_and_stabilizes(monkeypatch):
    before = np.full((960, 540, 3), 80, dtype=np.uint8)
    after = np.full((960, 540, 3), 160, dtype=np.uint8)
    expected_view = View([El("button", (0.4, 0.8, 0.2, 0.06), "決定", "primary")], 0.0)

    monkeypatch.setattr(actions, "SETTLE_AFTER_TAP", 0.60)
    monkeypatch.setattr(actions, "MIN_SETTLE_AFTER_TAP", 0.02)
    monkeypatch.setattr(actions, "LOCAL_POLL_S", 0.01)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0")

    now = [1000.0]
    naps: list[float] = []

    async def fake_nap(_r, sec: float) -> None:
        naps.append(sec)
        now[0] += sec

    monkeypatch.setattr(actions.time, "time", lambda: now[0])
    monkeypatch.setattr(actions, "nap", fake_nap)

    # tap grabs `before`, then _scene grabs `after`, `after` (changed + settled!), then `_wait_non_blank` grabs `after`.
    svc = _FakeService([before, after, after, after], [expected_view])
    run = _make_run(svc)

    async def go():
        await run.tap(El("button", (0.5, 0.5, 0.1, 0.05), "次へ"), "advance")
        return await run.scene(timeout=2.0)

    got = asyncio.run(go())
    assert got.find("決定") is not None
    assert svc.read_requests == 1
    assert svc._frame_idx == 4
    # Deterministic check: settled after MIN_SETTLE_AFTER_TAP + 1 LOCAL_POLL_S (0.03s << 0.60s).
    assert naps == [0.02, 0.01]
    assert sum(naps) < actions.SETTLE_AFTER_TAP
    assert now[0] - run.tapped_at < actions.SETTLE_AFTER_TAP


def test_scene_skips_repeat_ocr_on_identical_frame_until_frame_changes(monkeypatch):
    frame_a = np.full((960, 540, 3), 90, dtype=np.uint8)
    frame_b = np.full((960, 540, 3), 180, dtype=np.uint8)
    view_a = View([El("text", (0.3, 0.5, 0.4, 0.05), "準備中")], 0.0)
    view_b = View([El("button", (0.4, 0.8, 0.2, 0.06), "開始", "primary")], 0.0)

    monkeypatch.setattr(actions, "LOCAL_POLL_S", 0.005)
    monkeypatch.setattr(actions, "SCENE_PREDICATE_RETRY_S", 0.005)

    # First local check: frame_a -> request_read -> view_a (fails want).
    # Retry local polls: frame_a, frame_a (identical -> NO request_read!), then frame_b (changed!) -> request_read -> view_b.
    svc = _FakeService([frame_a, frame_a, frame_a, frame_b, frame_b], [view_a, view_b])
    run = _make_run(svc)

    got = asyncio.run(run.scene(want=lambda v: v.find("開始") is not None, what="start", timeout=2.0))
    assert got.find("開始") is not None
    assert svc.read_requests == 2


def _birthday_commu_elements() -> list[El]:
    """Exact live elements from captured `篠澤広誕生日` auto-launched commu (`after_home_scene.json`)."""
    return [
        El("button", (0.0556, 0.7083, 0.3926, 0.0333), "広", "dim"),
        El("button", (0.787, 0.9177, 0.1759, 0.0396), "早送り", "dim"),
        El("text", (0.1222, 0.0302, 0.0815, 0.0187), "篠澤広"),
        El("text", (0.1222, 0.05, 0.1611, 0.025), "篠澤広誕生"),
        El("text", (0.1037, 0.7625, 0.2204, 0.0281), "もう、限界…"),
        El("text", (0.2481, 0.926, 0.1167, 0.0229), "dSKIP"),
        El("text", (0.6444, 0.9292, 0.0981, 0.0177), "AUTO"),
    ]


def _home_view() -> View:
    return View(
        [
            El("button", (0.62, 0.84, 0.32, 0.08), "プロデュース", "primary"),
            El("text", (0.06, 0.28, 0.14, 0.03), "ミッション"),
            El("text", (0.06, 0.38, 0.14, 0.03), "プレゼント"),
        ],
        0.0,
    )


def test_home_skips_auto_launched_birthday_commu_and_confirms_dialog(monkeypatch):
    ui = np.full((960, 540, 3), 120, dtype=np.uint8)
    commu_view = View(_birthday_commu_elements(), 0.0)
    confirm_dialog = View(
        [
            El("dialog", (0.1, 0.36, 0.8, 0.24), "スキップ確認"),
            El("text", (0.18, 0.44, 0.64, 0.05), "コミュをスキップしますか？"),
            El("button", (0.16, 0.53, 0.3, 0.05), "キャンセル", "secondary"),
            El("button", (0.54, 0.53, 0.3, 0.05), "OK", "primary"),
        ],
        0.0,
    )
    home_view = _home_view()

    monkeypatch.setattr(actions, "SETTLE_AFTER_TAP", 0.0)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0")

    svc = _FakeService([ui], [commu_view, confirm_dialog, home_view])
    run = _make_run(svc)

    got = asyncio.run(run.home())
    assert got.is_home

    taps = [m["payload"] for m in svc.sent if m.get("topic") == "input" and m["payload"].get("kind") == "tap"]
    assert len(taps) == 2
    skip_el = next(e for e in _birthday_commu_elements() if e.text == "dSKIP")
    ok_el = next(e for e in confirm_dialog.elements if e.text == "OK")
    assert taps[0]["x"] == pytest.approx(skip_el.centre[0], abs=1e-4)
    assert taps[0]["y"] == pytest.approx(skip_el.centre[1], abs=1e-4)
    assert taps[1]["x"] == pytest.approx(ok_el.centre[0], abs=1e-4)
    assert taps[1]["y"] == pytest.approx(ok_el.centre[1], abs=1e-4)


@pytest.mark.parametrize("forbidden_cue", ["中間まで", "最終まで", "リタイア", "ジュエル", "購入"])
def test_home_refuses_commu_skip_when_danger_spend_or_produce_cue_present(monkeypatch, forbidden_cue: str):
    ui = np.full((960, 540, 3), 120, dtype=np.uint8)
    els = _birthday_commu_elements() + [El("text", (0.68, 0.04, 0.22, 0.03), forbidden_cue)]
    blocked_view = View(els, 0.0)

    monkeypatch.setattr(actions, "SETTLE_AFTER_TAP", 0.0)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0")

    svc = _FakeService([ui], [blocked_view])
    run = _make_run(svc)

    with pytest.raises(actions.Failed, match="no way home"):
        asyncio.run(run.home())

    taps = [m["payload"] for m in svc.sent if m.get("topic") == "input" and m["payload"].get("kind") == "tap"]
    assert taps == []


@pytest.mark.parametrize(
    ("confirm_label", "confirm_state"),
    [
        ("スキップする", "primary"),
        ("→ スキップ", "primary"),
        ("→ スキップする", "primary"),
        ("✓ OK", "primary"),
        ("決定", "primary"),  # right-side primary fallback on スキップ確認
    ],
)
def test_home_confirms_commu_skip_dialog_variants_over_cancel(
    monkeypatch, confirm_label: str, confirm_state: str
):
    ui = np.full((960, 540, 3), 120, dtype=np.uint8)
    confirm_dialog = View(
        [
            El("dialog", (0.1, 0.36, 0.8, 0.24), "スキップ確認"),
            El("text", (0.18, 0.44, 0.64, 0.05), "コミュをスキップしますか？"),
            El("button", (0.16, 0.53, 0.3, 0.05), "×キャンセル", "secondary"),
            El("button", (0.54, 0.53, 0.3, 0.05), confirm_label, confirm_state),
        ],
        0.0,
    )
    home_view = _home_view()

    monkeypatch.setattr(actions, "SETTLE_AFTER_TAP", 0.0)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0")

    svc = _FakeService([ui], [confirm_dialog, home_view])
    run = _make_run(svc)

    got = asyncio.run(run.home())
    assert got.is_home

    taps = [m["payload"] for m in svc.sent if m.get("topic") == "input" and m["payload"].get("kind") == "tap"]
    assert len(taps) == 1
    confirm_el = next(e for e in confirm_dialog.elements if e.text == confirm_label)
    assert taps[0]["x"] == pytest.approx(confirm_el.centre[0], abs=1e-4)
    assert taps[0]["y"] == pytest.approx(confirm_el.centre[1], abs=1e-4)


@pytest.mark.parametrize("forbidden_cue", ["中間まで", "最終まで", "リタイア", "ジュエル", "購入"])
def test_commu_skip_confirm_refuses_dialog_with_forbidden_cue(forbidden_cue: str):
    dialog = View(
        [
            El("dialog", (0.1, 0.36, 0.8, 0.24), "スキップ確認"),
            El("text", (0.18, 0.44, 0.64, 0.05), f"{forbidden_cue}スキップしますか？"),
            El("button", (0.16, 0.53, 0.3, 0.05), "×キャンセル", "secondary"),
            El("button", (0.54, 0.53, 0.3, 0.05), "スキップする", "primary"),
        ],
        0.0,
    )
    assert actions._commu_skip_confirm_button(dialog) is None
