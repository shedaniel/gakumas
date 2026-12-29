"""Unit tests for Run.home() stage ranking result screen handling (Wave 67A)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from gk.agent import produce_guard
from gk.agent.actions import (
    Failed,
    Run,
    _is_stage_ranking_result_screen,
    _stage_clear_return_button,
    _stage_ranking_target,
)
from gk.agent.scene import El, View, norm


def _stage24_ranking_elements(
    *,
    bottom_btn: El | None = El("button", (0.3222, 0.875, 0.3556, 0.0625), "7", "primary"),
    extra: list[El] | None = None,
) -> list[El]:
    els = [
        El("text", (0.06, 0.27, 0.12, 0.04), "1st"),
        El("text", (0.30, 0.29, 0.22, 0.03), "1,326,124 Pt"),
        El("button", (0.83, 0.27, 0.10, 0.03), "ログ"),
        El("text", (0.06, 0.39, 0.12, 0.04), "2nd"),
        El("text", (0.30, 0.41, 0.20, 0.03), "216,017 Pt"),
        El("text", (0.06, 0.50, 0.12, 0.04), "3rd"),
        El("text", (0.30, 0.52, 0.20, 0.03), "127,560 Pt"),
        El("text", (0.06, 0.61, 0.12, 0.04), "4th"),
        El("text", (0.30, 0.63, 0.18, 0.03), "39,288 Pt"),
        El("text", (0.06, 0.72, 0.12, 0.04), "5th"),
        El("text", (0.30, 0.74, 0.18, 0.03), "19,589 Pt"),
    ]
    if bottom_btn is not None:
        els.append(bottom_btn)
    if extra:
        els.extend(extra)
    return els


def _home_elements() -> list[El]:
    return [
        El("button", (0.1, 0.6, 0.3, 0.05), "プロデュース"),
        El("button", (0.8, 0.1, 0.1, 0.05), "ミッション"),
    ]


def _reward_popup_elements() -> list[El]:
    return [
        El("dialog", (0.1, 0.3, 0.8, 0.4), "報酬獲得"),
        El("button", (0.35, 0.62, 0.3, 0.05), "閉じる"),
    ]


def _orange_pill_frame() -> np.ndarray:
    """Synthetic 960x540 BGR frame with a vivid-orange bottom pill matching Stage 24."""
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    # HSV (12, 230, 250) -> BGR vivid orange
    bgr = cv2.cvtColor(np.array([[[12, 230, 250]]], dtype=np.uint8), cv2.COLOR_HSV2BGR)[0, 0]
    cv2.rectangle(frame, (174, 840), (366, 900), tuple(int(c) for c in bgr), -1)
    return frame


class FakeHomeRun:
    """Minimal Run stub for driving Run.home() over scripted View transitions."""

    def __init__(self, screens: dict[str, View], moves: dict[tuple[str, str], str], *, frame: np.ndarray | None = None):
        self.screens = screens
        self.moves = moves
        self.screen = next(iter(screens))
        self.taps: list[tuple[str, tuple[float, float]]] = []
        self.steps: list[str] = []
        self.tapped_at = 0.0
        self._frame = frame

    async def scene(self, want=lambda v: True, what="the screen", timeout=12.0) -> View:
        v = self.screens[self.screen]
        if want(v):
            return v
        raise Failed(f"waited {timeout:.0f} s for {what}, saw {self.screen}")

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append(text)

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        label = norm(el.text)
        self.taps.append((label, point or el.centre))
        self.screen = self.moves.get((self.screen, label), self.screen)

    async def round_close(self) -> bool:
        return False

    home = Run.home
    close_dialog = Run.close_dialog


class FakeHomeRunWithFrame(FakeHomeRun):
    async def frame(self) -> np.ndarray | None:
        return self._frame


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def _fast_sleep(_delay: float) -> None:
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)


def test_home_taps_garbled_primary_button_on_stage_ranking_result_and_closes_reward():
    ranking = View(_stage24_ranking_elements(), ts=1.0)
    assert _is_stage_ranking_result_screen(ranking)

    run = FakeHomeRun(
        {
            "ranking": ranking,
            "reward": View(_reward_popup_elements(), ts=2.0),
            "home": View(_home_elements(), ts=3.0),
        },
        {
            ("ranking", "7"): "reward",
            ("reward", "閉じる"): "home",
        },
    )
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["7", "閉じる"]
    assert run.taps[0][1] == pytest.approx((0.5, 0.90625), abs=1e-3)


def test_home_uses_orange_button_detector_when_frame_available():
    # Even when the detector/OCR omits the button element completely, contest.orange_button finds it.
    ranking = View(_stage24_ranking_elements(bottom_btn=None), ts=1.0)
    assert _is_stage_ranking_result_screen(ranking)

    run = FakeHomeRunWithFrame(
        {
            "ranking": ranking,
            "home": View(_home_elements(), ts=2.0),
        },
        {("ranking", "次へ/終了"): "home"},
        frame=_orange_pill_frame(),
    )
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["次へ/終了"]
    assert run.taps[0][1][1] >= 0.85


def test_home_taps_readable_next_button_on_stage_ranking_result():
    ranking = View(
        _stage24_ranking_elements(
            bottom_btn=El("button", (0.32, 0.875, 0.36, 0.06), "→ 次へ", "primary"),
        ),
        ts=1.0,
    )
    run = FakeHomeRun(
        {"ranking": ranking, "home": View(_home_elements(), ts=2.0)},
        {("ranking", "→次へ"): "home"},
    )
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["→次へ"]


def test_stage_ranking_rejects_open_dialog():
    ranking_with_dialog = View(
        _stage24_ranking_elements(
            extra=[El("dialog", (0.1, 0.3, 0.8, 0.4), "確認")],
        ),
        ts=1.0,
    )
    assert not _is_stage_ranking_result_screen(ranking_with_dialog)
    run = FakeHomeRun({"ranking": ranking_with_dialog}, {})
    assert asyncio.run(_stage_ranking_target(run, ranking_with_dialog)) is None


@pytest.mark.parametrize("danger_text", ["ジュエルを消費", "購入確認", "データ削除"])
def test_stage_ranking_rejects_danger_screen(danger_text: str):
    dangerous = View(
        _stage24_ranking_elements(
            extra=[El("text", (0.2, 0.12, 0.6, 0.04), danger_text)],
        ),
        ts=1.0,
    )
    assert not _is_stage_ranking_result_screen(dangerous)
    run = FakeHomeRun({"ranking": dangerous}, {})
    assert asyncio.run(_stage_ranking_target(run, dangerous)) is None
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert run.taps == []


@pytest.mark.parametrize("forbidden_label", ["再挑戦", "購入", "交換", "削除"])
def test_stage_ranking_rejects_forbidden_buttons(forbidden_label: str):
    with_forbidden = View(
        _stage24_ranking_elements(
            extra=[El("button", (0.08, 0.875, 0.22, 0.06), forbidden_label)],
        ),
        ts=1.0,
    )
    assert not _is_stage_ranking_result_screen(with_forbidden)
    run = FakeHomeRun({"ranking": with_forbidden}, {})
    assert asyncio.run(_stage_ranking_target(run, with_forbidden)) is None
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert run.taps == []


def test_stage_ranking_rejects_missing_ordinals_or_pt_or_cue():
    # Only 1 ordinal rank
    one_rank = View(
        [
            El("text", (0.06, 0.27, 0.12, 0.04), "1st"),
            El("text", (0.30, 0.29, 0.22, 0.03), "1,326,124 Pt"),
            El("text", (0.30, 0.41, 0.20, 0.03), "216,017 Pt"),
            El("button", (0.83, 0.27, 0.10, 0.03), "ログ"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "7", "primary"),
        ],
        ts=1.0,
    )
    # Only 1 Pt entry
    one_pt = View(
        [
            El("text", (0.06, 0.27, 0.12, 0.04), "1st"),
            El("text", (0.06, 0.39, 0.12, 0.04), "2nd"),
            El("text", (0.30, 0.29, 0.22, 0.03), "1,326,124 Pt"),
            El("button", (0.83, 0.27, 0.10, 0.03), "ログ"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "7", "primary"),
        ],
        ts=1.0,
    )
    # Missing ログ/順位/結果
    no_cue = View(
        [
            El("text", (0.06, 0.27, 0.12, 0.04), "1st"),
            El("text", (0.06, 0.39, 0.12, 0.04), "2nd"),
            El("text", (0.30, 0.29, 0.22, 0.03), "1,326,124 Pt"),
            El("text", (0.30, 0.41, 0.20, 0.03), "216,017 Pt"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "7", "primary"),
        ],
        ts=1.0,
    )
    for bad in (one_rank, one_pt, no_cue):
        assert not _is_stage_ranking_result_screen(bad)
        run = FakeHomeRun({"bad": bad}, {})
        with pytest.raises(Failed):
            asyncio.run(run.home())
        assert run.taps == []


def test_stage_ranking_does_not_tap_without_bottom_primary_button():
    no_btn = View(_stage24_ranking_elements(bottom_btn=None), ts=1.0)
    run = FakeHomeRunWithFrame({"ranking": no_btn}, {}, frame=np.zeros((960, 540, 3), dtype=np.uint8))
    assert asyncio.run(_stage_ranking_target(run, no_btn)) is None
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert run.taps == []


def test_stage_ranking_rejects_in_battle_screen():
    battle = View(
        _stage24_ranking_elements(
            extra=[
                El("text", (0.05, 0.05, 0.2, 0.03), "残りターン"),
                El("button", (0.85, 0.58, 0.1, 0.04), "SKIP"),
            ],
        ),
        ts=1.0,
    )
    assert not _is_stage_ranking_result_screen(battle)


def _stage24_perfect_clear_elements(
    *,
    return_btn: El | None = El("button", (0.3222, 0.875, 0.3556, 0.0625), "→ 一覧に戻る", "primary"),
    retry_btn: El | None = El("button", (0.0296, 0.8802, 0.2593, 0.0531), "再挑戦", "secondary"),
    banner: str | None = "PERFECT",
    extra: list[El] | None = None,
) -> list[El]:
    els: list[El] = [El("text", (0.41, 0.30, 0.18, 0.06), "24")]
    if banner is not None:
        els.append(El("text", (0.19, 0.14, 0.62, 0.06), banner))
    if retry_btn is not None:
        els.append(retry_btn)
    if return_btn is not None:
        els.append(return_btn)
    if extra:
        els.extend(extra)
    return els


def test_home_taps_return_to_list_on_stage_perfect_clear_never_retry():
    perfect = View(_stage24_perfect_clear_elements(), ts=1.0)
    target = _stage_clear_return_button(perfect)
    assert target is not None
    assert "一覧に戻る" in norm(target.text)
    assert "再挑戦" not in norm(target.text)

    stage_list = View([El("icon", (0.08, 0.925, 0.08, 0.046), "home")], ts=2.0)
    run = FakeHomeRun(
        {
            "perfect": perfect,
            "stage_list": stage_list,
            "home": View(_home_elements(), ts=3.0),
        },
        {
            ("perfect", "→一覧に戻る"): "stage_list",
            ("stage_list", "home"): "home",
        },
    )
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["→一覧に戻る", "home"]
    assert all("再挑戦" not in label for label, _ in run.taps)


@pytest.mark.parametrize("banner", ["CLEAR", "FAIL", None])
def test_stage_clear_return_accepts_clear_fail_or_retry_corroboration(banner: str | None):
    view = View(_stage24_perfect_clear_elements(banner=banner), ts=1.0)
    target = _stage_clear_return_button(view)
    assert target is not None
    assert "一覧に戻る" in norm(target.text)


def test_stage_clear_return_rejects_open_dialog():
    with_dialog = View(
        _stage24_perfect_clear_elements(
            extra=[El("dialog", (0.1, 0.3, 0.8, 0.4), "確認")],
        ),
        ts=1.0,
    )
    assert _stage_clear_return_button(with_dialog) is None


@pytest.mark.parametrize("danger_text", ["ジュエルを消費", "購入確認", "ガシャを引く", "データ削除", "¥1,500"])
def test_stage_clear_return_rejects_danger_cues(danger_text: str):
    dangerous = View(
        _stage24_perfect_clear_elements(
            extra=[El("text", (0.2, 0.12, 0.6, 0.04), danger_text)],
        ),
        ts=1.0,
    )
    assert _stage_clear_return_button(dangerous) is None
    run = FakeHomeRun({"perfect": dangerous}, {})
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert run.taps == []


def test_stage_clear_return_does_not_tap_when_return_button_missing():
    missing_return = View(_stage24_perfect_clear_elements(return_btn=None), ts=1.0)
    assert _stage_clear_return_button(missing_return) is None
    run = FakeHomeRun({"perfect": missing_return}, {})
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert run.taps == []


def test_stage_clear_return_rejects_non_primary_or_uncorroborated_return_button():
    non_primary = View(
        _stage24_perfect_clear_elements(
            return_btn=El("button", (0.3222, 0.875, 0.3556, 0.0625), "一覧に戻る", "secondary"),
        ),
        ts=1.0,
    )
    uncorroborated = View(
        _stage24_perfect_clear_elements(banner=None, retry_btn=None),
        ts=1.0,
    )
    assert _stage_clear_return_button(non_primary) is None
    assert _stage_clear_return_button(uncorroborated) is None


def test_stage_clear_return_rejects_bare_modoru_label():
    bare_back = View(
        _stage24_perfect_clear_elements(
            return_btn=El("button", (0.3259, 0.8771, 0.3519, 0.0583), "戻る", "primary"),
        ),
        ts=1.0,
    )
    assert _stage_clear_return_button(bare_back) is None


def _road24_perfect_clipped_scene_payload() -> dict:
    """Exact live `/api/scene` payload from `/tmp/road24_perfect_scene.json` (seq 16404)
    where the leading `→` icon clipped `一` from `一覧に戻る` -> `覧に戻る`."""
    return {
        "ms": 281,
        "size": [540, 960],
        "misses": 1,
        "elements": [
            {
                "kind": "button",
                "box": [0.0278, 0.8833, 0.2556, 0.0437],
                "text": "再挑戦",
                "score": 0.98,
                "fill": [247, 248, 247],
                "state": "secondary",
            },
            {
                "kind": "button",
                "box": [0.3259, 0.8771, 0.3519, 0.0583],
                "text": "覧に戻る",
                "score": 1.0,
                "fill": [255, 109, 66],
                "state": "primary",
            },
            {
                "kind": "text",
                "box": [0.1815, 0.1323, 0.6333, 0.0792],
                "text": "PERFECT",
                "score": 0.999,
            },
        ],
        "ocr_ms": 146,
        "by": "remote",
        "ts": 1798526783.508574,
    }


def test_stage_clear_return_replays_clipped_ocr_saved_scene():
    views = [View.parse(_road24_perfect_clipped_scene_payload())]
    saved = Path("/tmp/road24_perfect_scene.json")
    if saved.exists():
        raw = json.loads(saved.read_text())
        views.append(View.parse(raw.get("payload", raw)))

    for v in views:
        assert not produce_guard.classify_danger(v).dangerous
        target = _stage_clear_return_button(v)
        assert target is not None
        assert target.state == "primary"
        assert norm(target.text) == "覧に戻る"
        assert "再挑戦" not in norm(target.text)
        assert target.box == pytest.approx((0.3259, 0.8771, 0.3519, 0.0583), abs=1e-4)
        assert produce_guard.check_tap(v, target.text, "return to stage list")["decision"] == "allow"

        stage_list = View([El("icon", (0.08, 0.925, 0.08, 0.046), "home")], ts=v.ts + 1.0)
        run = FakeHomeRun(
            {
                "perfect": v,
                "stage_list": stage_list,
                "home": View(_home_elements(), ts=v.ts + 2.0),
            },
            {
                ("perfect", "覧に戻る"): "stage_list",
                ("stage_list", "home"): "home",
            },
        )
        end = asyncio.run(run.home())
        assert end.is_home
        assert [label for label, _ in run.taps] == ["覧に戻る", "home"]
        assert all("再挑戦" not in label for label, _ in run.taps)
