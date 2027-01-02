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


def _road24_paused_ranking_scene_payload() -> dict:
    # Exact scene captured from /tmp/road24_paused_scene.json (Idol Road Stage 24 ranking screen
    # where PP-OCR misread the bottom orange `→ 次へ` button as `刁`).
    return {
        "ms": 417,
        "size": [540, 960],
        "misses": 19,
        "elements": [
            {"kind": "text", "box": [0.0426, 0.2625, 0.1463, 0.0635], "text": "1st", "score": 0.986},
            {"kind": "text", "box": [0.2926, 0.2562, 0.2111, 0.0312], "text": "氷渡 香名江", "score": 0.93},
            {"kind": "text", "box": [0.2981, 0.2958, 0.1926, 0.025], "text": "692,035Pt", "score": 0.954},
            {"kind": "text", "box": [0.8463, 0.2802, 0.0685, 0.024], "text": "ログ", "score": 0.996},
            {"kind": "button", "box": [0.2259, 0.5708, 0.5296, 0.0625], "text": "天城さくら", "score": 1.0, "fill": [124, 114, 87], "state": "dim"},
            {"kind": "text", "box": [0.1759, 0.149, 0.037, 0.0177], "text": "位", "score": 0.999},
            {"kind": "text", "box": [0.3, 0.3698, 0.1648, 0.0292], "text": "白草 四音", "score": 0.971},
            {"kind": "text", "box": [0.063, 0.3854, 0.1352, 0.0458], "text": "2nd", "score": 0.973},
            {"kind": "text", "box": [0.2926, 0.4062, 0.2, 0.0302], "text": "215,927Pt", "score": 0.982},
            {"kind": "text", "box": [0.0463, 0.4875, 0.1463, 0.0583], "text": "3rd", "score": 0.957},
            {"kind": "text", "box": [0.2963, 0.4823, 0.1704, 0.0292], "text": "神崎 けい", "score": 0.931},
            {"kind": "text", "box": [0.2981, 0.5208, 0.1944, 0.025], "text": "127,710pt", "score": 0.966},
            {"kind": "text", "box": [0.5, 0.5271, 0.0574, 0.0156], "text": "「", "score": 0.769},
            {"kind": "text", "box": [0.0611, 0.6135, 0.1185, 0.0417], "text": "4th", "score": 0.993},
            {"kind": "text", "box": [0.2963, 0.6323, 0.1741, 0.0281], "text": "39,046Pt", "score": 0.976},
            {"kind": "text", "box": [0.5, 0.6375, 0.0278, 0.0208], "text": "ı", "score": 0.721},
            {"kind": "text", "box": [0.0426, 0.7094, 0.15, 0.0646], "text": "5th", "score": 0.969},
            {"kind": "text", "box": [0.2926, 0.7042, 0.2074, 0.0344], "text": "高円寺レイ", "score": 1.0},
            {"kind": "text", "box": [0.2944, 0.7448, 0.1759, 0.0281], "text": "19,667Pt", "score": 0.953},
            {"kind": "text", "box": [0.2907, 0.8167, 0.2093, 0.0344], "text": "春野 しおり", "score": 0.922},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0625], "text": "刁", "score": 0.829, "fill": [255, 109, 66], "state": "primary"},
        ],
        "ocr_ms": 301,
        "by": "remote",
        "ts": 1798595714.7595406,
    }


def test_stage_ranking_replays_paused_road24_scene_to_home():
    from gk.agent import road

    views = [View.parse(_road24_paused_ranking_scene_payload())]
    saved = Path("/tmp/road24_paused_scene.json")
    if saved.exists():
        raw = json.loads(saved.read_text())
        views.append(View.parse(raw.get("payload", raw)))

    for v in views:
        assert _is_stage_ranking_result_screen(v)
        assert not produce_guard.classify_danger(v).dangerous
        target = road.road_ranking_next_button(v)
        assert target is not None
        assert target.state == "primary"
        assert norm(target.text) == "刁"
        assert target.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)
        guard = produce_guard.ProduceGuard()
        assert guard.check_tap(v, target.text, "advance Idol Road ranking")["decision"] == "allow"

        perfect = View(_stage24_perfect_clear_elements(), ts=v.ts + 1.0)
        stage_list = View([El("icon", (0.08, 0.925, 0.08, 0.046), "home")], ts=v.ts + 2.0)
        run = FakeHomeRun(
            {
                "ranking": v,
                "perfect": perfect,
                "stage_list": stage_list,
                "home": View(_home_elements(), ts=v.ts + 3.0),
            },
            {
                ("ranking", "刁"): "perfect",
                ("perfect", "→一覧に戻る"): "stage_list",
                ("stage_list", "home"): "home",
            },
        )
        end = asyncio.run(run.home())
        assert end.is_home
        assert [label for label, _ in run.taps] == ["刁", "→一覧に戻る", "home"]


def _wave73y_paused50_follow_confirm_payload() -> dict:
    """Exact post-produce `フォロー確認` rental-follow dialog from Wave 73Y (`speedrun_paused50_scene.json`),
    including the embedded `LOADING` text inside the rental producer profile preview."""
    return {
        "ms": 326,
        "size": [540, 960],
        "misses": 1,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.0948, 0.9259, 0.8115], "text": "フォロー確認", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.0948, 0.7667, 0.05], "text": "フォロー確認", "score": 1.0, "fill": [232, 215, 194], "state": "secondary", "badge": True},
            {"kind": "button", "box": [0.7259, 0.5427, 0.1852, 0.1042], "text": "GRADE", "score": 0.996, "fill": [217, 196, 204], "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "キャンセル", "score": 1.0, "fill": [247, 247, 247], "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "フォローする", "score": 1.0, "fill": [255, 109, 66], "state": "primary"},
            {"kind": "text", "box": [0.3704, 0.026, 0.1426, 0.0427], "text": "年末の", "score": 0.846},
            {"kind": "text", "box": [0.3519, 0.0542, 0.1833, 0.0469], "text": "星学", "score": 0.667},
            {"kind": "text", "box": [0.0722, 0.1719, 0.737, 0.024], "text": "サポートカードをレンタルしたプロデューサーを", "score": 0.999},
            {"kind": "text", "box": [0.0741, 0.2, 0.3, 0.024], "text": "フォローしますか?", "score": 0.941},
            {"kind": "text", "box": [0.1019, 0.2562, 0.1667, 0.0323], "text": "レグルス", "score": 1.0},
            {"kind": "text", "box": [0.0981, 0.2906, 0.237, 0.0229], "text": "よろしくお願いします!", "score": 0.92},
            {"kind": "text", "box": [0.3241, 0.3552, 0.3519, 0.0417], "text": "LOADING", "score": 0.998},
            {"kind": "text", "box": [0.0815, 0.5281, 0.1352, 0.026], "text": "PLv 90", "score": 0.846},
            {"kind": "text", "box": [0.0833, 0.5625, 0.1796, 0.025], "text": "合計ファン数", "score": 0.99},
            {"kind": "text", "box": [0.5333, 0.5531, 0.1556, 0.024], "text": "TOP1000", "score": 0.971},
            {"kind": "text", "box": [0.0778, 0.5833, 0.1926, 0.0312], "text": "5581万人", "score": 1.0},
            {"kind": "text", "box": [0.0852, 0.6219, 0.1741, 0.0219], "text": "所属サークル", "score": 0.992},
            {"kind": "text", "box": [0.0852, 0.6438, 0.3167, 0.0271], "text": "ゆるふわサークル", "score": 0.999},
            {"kind": "text", "box": [0.2778, 0.7104, 0.2019, 0.024], "text": "サポートカード", "score": 0.961},
            {"kind": "text", "box": [0.613, 0.7104, 0.1093, 0.0219], "text": "メモリー", "score": 0.986},
            {"kind": "text", "box": [0.0833, 0.7698, 0.1444, 0.0281], "text": "レンタル", "score": 0.999},
        ],
        "ocr_ms": 149,
        "by": "remote",
        "ts": 1798684517.3385365,
    }


def test_wave73y_follow_confirm_replays_to_home_via_cancel(tmp_path):
    """Wave 73Y saved-frame replay (`tmp_path`-isolated): `Run.home()` does not treat `フォロー確認`
    with an embedded `LOADING` preview as a waiting screen, declines via `キャンセル` (never
    `フォローする`), passes `ProduceGuard().check_tap == 'allow'`, and reaches Home."""
    from gk.agent import actions

    scene_file = tmp_path / "paused50_scene.json"
    scene_file.write_text(json.dumps({"payload": _wave73y_paused50_follow_confirm_payload()}), encoding="utf-8")
    raw = json.loads(scene_file.read_text(encoding="utf-8"))
    v = View.parse(raw["payload"])

    assert actions._is_waiting_screen(v) is False
    cancel = actions._follow_confirm_cancel_button(v)
    assert cancel is not None
    assert cancel.text == "キャンセル"
    assert cancel.box == pytest.approx((0.1259, 0.875, 0.3556, 0.0625), abs=1e-4)
    assert produce_guard.ProduceGuard().check_tap(v, cancel.text, "decline rental follow")["decision"] == "allow"

    run = FakeHomeRun(
        {
            "follow_confirm": v,
            "home": View(_home_elements(), ts=v.ts + 1.0),
        },
        {("follow_confirm", "キャンセル"): "home"},
    )
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["キャンセル"]

    # Variant: dialog frame dropped by OCR + `×キャンセル` prefix still declines safely via cancel.
    no_dialog_els = [
        {**e, "text": "×キャンセル"} if e.get("text") == "キャンセル" else e
        for e in raw["payload"]["elements"]
        if e.get("kind") != "dialog" and e.get("text") != "フォロー確認"
    ]
    v_no_dialog = View.parse({**raw["payload"], "elements": no_dialog_els})
    assert actions._is_waiting_screen(v_no_dialog) is False
    cancel2 = actions._follow_confirm_cancel_button(v_no_dialog)
    assert cancel2 is not None and cancel2.text == "×キャンセル"
    run2 = FakeHomeRun(
        {
            "follow_confirm": v_no_dialog,
            "home": View(_home_elements(), ts=v.ts + 2.0),
        },
        {("follow_confirm", "×キャンセル"): "home"},
    )
    assert asyncio.run(run2.home()).is_home
    assert [label for label, _ in run2.taps] == ["×キャンセル"]


def test_wave73y_waiting_screen_preserves_true_loading_comic():
    """A genuine loading screen (comic panel `dialog` + `LOADING` text, no action buttons)
    is still recognized as a waiting screen."""
    from gk.agent import actions

    loading_v = View(
        [
            El("dialog", (0.08, 0.20, 0.84, 0.45), "Tips"),
            El("text", (0.35, 0.82, 0.30, 0.04), "LOADING"),
        ],
        ts=10.0,
    )
    assert actions._is_waiting_screen(loading_v) is True


@pytest.mark.parametrize(
    ("title", "body", "confirm_text"),
    [
        ("ジュエル購入確認", "ジュエルを100消費して購入しますか?", "購入する"),
        ("AP回復確認", "AP回復しますか?", "回復する"),
        ("リタイア確認", "プロデュースをあきらめる?", "あきらめる"),
        ("メモリー削除確認", "メモリーを削除しますか?", "削除する"),
        ("ショップ購入確認", "ショップで購入しますか? ¥480", "購入"),
    ],
)
def test_wave73y_dangerous_confirm_dialogs_fail_closed(title: str, body: str, confirm_text: str):
    """Danger/jewel/shop/AP/discard/abandon confirmation dialogs must fail closed in both
    `_follow_confirm_cancel_button()` and `Run.home()` / `Run.close_dialog()` with zero taps."""
    from gk.agent import actions

    v = View(
        [
            El("dialog", (0.05, 0.25, 0.90, 0.55), title),
            El("text", (0.10, 0.40, 0.80, 0.05), body),
            El("button", (0.12, 0.80, 0.35, 0.06), "キャンセル", state="secondary"),
            El("button", (0.52, 0.80, 0.35, 0.06), confirm_text, state="primary"),
        ],
        ts=20.0,
    )
    assert actions._follow_confirm_cancel_button(v) is None
    run = FakeHomeRun({"danger": v}, {})
    with pytest.raises(actions.Failed, match="refusing to dismiss dangerous dialog"):
        asyncio.run(run.home())
    assert run.taps == []

    # Dialog-less dangerous confirmation must also never hit the `使用期限確認` fallback.
    v_nodlg = View([e for e in v.elements if e.kind != "dialog"], ts=21.0)
    assert actions._follow_confirm_cancel_button(v_nodlg) is None
    run_nodlg = FakeHomeRun({"danger": v_nodlg}, {})
    with pytest.raises(actions.Failed, match="no way home"):
        asyncio.run(run_nodlg.home())
    assert run_nodlg.taps == []


def test_wave73y_follow_confirm_never_taps_follow_when_cancel_missing_or_dim():
    """If `キャンセル` is missing or dimmed on `フォロー確認`, fail closed and never tap `フォローする`."""
    from gk.agent import actions

    payload = _wave73y_paused50_follow_confirm_payload()
    no_cancel = View.parse({
        **payload,
        "elements": [
            e for e in payload["elements"]
            if e.get("text") not in ("キャンセル", "LOADING")
        ],
    })
    assert actions._follow_confirm_cancel_button(no_cancel) is None
    run = FakeHomeRun({"follow": no_cancel}, {})
    with pytest.raises(actions.Failed, match="has no 閉じる"):
        asyncio.run(run.home())
    assert run.taps == []

    dim_cancel = View.parse({
        **payload,
        "elements": [
            {**e, "state": "dim"} if e.get("text") == "キャンセル" else e
            for e in payload["elements"]
        ],
    })
    assert actions._follow_confirm_cancel_button(dim_cancel) is None


class _SequentialHomeRun:
    """Minimal Run stub serving an ordered list of Views to `Run.home()`."""

    def __init__(self, views: list[View]):
        self._views = list(views)
        self.taps: list[tuple[str, tuple[float, float]]] = []
        self.steps: list[str] = []
        self.tapped_at = 0.0
        self.reads = 0

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        self.reads += 1
        assert self._views, f"ran out of scripted views while waiting for {what}"
        v = self._views.pop(0) if len(self._views) > 1 else self._views[0]
        if want(v):
            return v
        raise Failed(f"waited {timeout:.0f} s for {what}, saw {v.name}")

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append(text)

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        self.taps.append((norm(el.text), point or el.centre))

    async def round_close(self) -> bool:
        return False

    home = Run.home
    close_dialog = Run.close_dialog


def _contest_lobby_home_icon(ts: float = 1.0) -> View:
    return View([El("icon", (0.0815, 0.925, 0.0778, 0.0458), "home")], ts=ts)


@pytest.mark.parametrize(
    "fade_view",
    [
        # Top-left PLv circle OCR'd as a single button `"6"` (exact `no way home from 「6」` case).
        View([El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary")], ts=2.0),
        # Top-bar numeric HUD fade-in (`6`, `93/100 +`, `5,970 +`, `04:58`).
        View(
            [
                El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
                El("button", (0.4148, 0.0229, 0.2667, 0.0292), "93/100 +", "dim"),
                El("text", (0.7833, 0.0229, 0.1722, 0.0281), "5,970 +"),
                El("text", (0.4926, 0.0042, 0.0963, 0.0208), "04:58"),
            ],
            ts=2.0,
        ),
        # Partial Idle Home with `61 PI` + `プロデュース` before `ミッション`/`プレゼント` fade in.
        View(
            [
                El("button", (0.0315, 0.0177, 0.1611, 0.0896), "61 PI", "secondary"),
                El("button", (0.2519, 0.7417, 0.4963, 0.1021), "プロデュース", "secondary"),
                El("text", (0.3259, 0.6625, 0.3333, 0.026), "親愛度LVを17にしよう"),
            ],
            ts=2.0,
        ),
        # Post-`home`-tap fade-in with `"6"` + passive home banner copy before `プロデュース` appears.
        View(
            [
                El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
                El("button", (0.0407, 0.2208, 0.163, 0.0333), "ta+", "dim"),
                El("text", (0.2759, 0.6594, 0.1704, 0.076), "キャンペーン中"),
                El("text", (0.8204, 0.6417, 0.1074, 0.0219), "期間限定"),
            ],
            ts=2.0,
        ),
    ],
)
def test_wave78m_home_settles_through_numeric_and_partial_home_fade_in_after_home_tap(fade_view: View):
    """Wave 78M: tapping `home` from Contest (`「?」`) into transient `「6」` / partial Home
    fade-in frames (including optional `LOADING`) waits boundedly and settles onto Idle Home."""
    loading = View([El("text", (0.35, 0.82, 0.30, 0.04), "LOADING")], ts=1.5)
    settled_home = View(_home_elements(), ts=4.0)
    run = _SequentialHomeRun([_contest_lobby_home_icon(ts=1.0), loading, fade_view, settled_home])
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["home"]


def test_wave78m_home_settles_when_entered_directly_on_numeric_6_fade_in():
    """Direct `Run.home()` entry on a bare `「6」` fade-in frame settles onto Idle Home with zero taps."""
    fade_6 = View([El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary")], ts=1.0)
    settled_home = View(_home_elements(), ts=2.0)
    run = _SequentialHomeRun([fade_6, fade_6, settled_home])
    end = asyncio.run(run.home())
    assert end.is_home
    assert run.taps == []
    assert run.reads == 3


def test_wave78m_partial_home_with_menu_icon_waits_instead_of_tapping_info_button():
    """If `menu` fades in on partial Idle Home (`6` + `プロデュース` + `menu`, before `ミッション`/
    `プレゼント`), `Run.home()` must wait for Home to settle instead of tapping `home (by position)`."""
    partial_home_with_menu = View(
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("button", (0.2519, 0.7417, 0.4963, 0.1021), "プロデュース", "secondary"),
            El("icon", (0.8704, 0.9292, 0.0704, 0.0396), "menu"),
        ],
        ts=2.0,
    )
    run = _SequentialHomeRun([
        _contest_lobby_home_icon(ts=1.0),
        partial_home_with_menu,
        View(_home_elements(), ts=3.0),
    ])
    end = asyncio.run(run.home())
    assert end.is_home
    assert [label for label, _ in run.taps] == ["home"]


def test_wave78m_persistent_stuck_6_screen_fails_closed_after_bounded_waits():
    """A truly stuck `「6」` screen that never reaches Home aborts cleanly after bounded waits with zero taps."""
    from gk.agent import actions

    stuck_6 = View([El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary")], ts=2.0)
    run = _SequentialHomeRun([_contest_lobby_home_icon(ts=1.0), stuck_6])
    with pytest.raises(Failed, match="no way home from 「6」"):
        asyncio.run(run.home())
    assert [label for label, _ in run.taps] == ["home"]
    # 1 initial contest read + _HOME_TRANSIENT_MAX_WAITS transient waits + 1 final failing read.
    assert run.reads == 1 + actions._HOME_TRANSIENT_MAX_WAITS + 1


def test_wave78m_non_home_action_button_or_title_fails_immediately_even_after_home_tap():
    """Even after tapping `home`, a stuck non-home screen with an unfamiliar action button or real
    sub-screen title fails closed immediately (zero transition waits, zero extra taps)."""
    stuck_with_6_and_btn = View(
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("button", (0.30, 0.70, 0.40, 0.06), "詳細を見る", "secondary"),
        ],
        ts=2.0,
    )
    run1 = _SequentialHomeRun([_contest_lobby_home_icon(ts=1.0), stuck_with_6_and_btn])
    with pytest.raises(Failed, match="no way home from 「6」"):
        asyncio.run(run1.home())
    assert [label for label, _ in run1.taps] == ["home"]
    assert run1.reads == 2  # failed immediately on the first post-tap read

    stuck_named = View(
        [
            El("text", (0.08, 0.03, 0.25, 0.03), "謎の画面"),
            El("text", (0.20, 0.40, 0.60, 0.04), "進行不可"),
            El("text", (0.20, 0.50, 0.60, 0.04), "再起動してください"),
            El("text", (0.20, 0.60, 0.60, 0.04), "サポートまで"),
        ],
        ts=2.0,
    )
    run2 = _SequentialHomeRun([_contest_lobby_home_icon(ts=1.0), stuck_named])
    with pytest.raises(Failed, match="no way home from 「謎の画面」"):
        asyncio.run(run2.home())
    assert [label for label, _ in run2.taps] == ["home"]
    assert run2.reads == 2


@pytest.mark.parametrize(
    "danger_els",
    [
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("text", (0.15, 0.40, 0.70, 0.04), "有償ジュエルを消費して購入しますか"),
        ],
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("text", (0.20, 0.45, 0.50, 0.04), "パック価格 ¥480"),
        ],
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("button", (0.35, 0.75, 0.30, 0.06), "購入する", "primary"),
        ],
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("text", (0.20, 0.45, 0.60, 0.04), "メモリー削除"),
        ],
        [
            El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary"),
            El("text", (0.20, 0.45, 0.60, 0.04), "メンテナンス中"),
        ],
        [
            El("dialog", (0.05, 0.25, 0.90, 0.50), "ジュエル購入確認"),
            El("text", (0.15, 0.40, 0.70, 0.04), "ジュエルを100消費して購入しますか?"),
            El("button", (0.12, 0.68, 0.35, 0.06), "キャンセル", "secondary"),
            El("button", (0.52, 0.68, 0.35, 0.06), "購入する", "primary"),
        ],
    ],
)
def test_wave78m_dangerous_and_modal_screens_fail_closed_immediately_after_home_tap(danger_els: list[El]):
    """Dangerous, jewel, price, purchase, destructive, maintenance, and confirm screens fail closed
    immediately with zero transition waits and zero taps on the dangerous screen."""
    danger_v = View(danger_els, ts=2.0)
    run = _SequentialHomeRun([_contest_lobby_home_icon(ts=1.0), danger_v])
    with pytest.raises(Failed):
        asyncio.run(run.home())
    assert [label for label, _ in run.taps] == ["home"]
    assert run.reads == 2


def test_wave78m_menu_fallback_derives_anchor_relative_home_box():
    """On a real non-home sub-screen with only a bottom-right `menu` icon, `Run.home()` derives the
    home target anchor-relatively via `nav_home_from_menu(menu)` instead of hardcoded coordinates."""
    from gk.agent.scene import nav_home_from_menu

    menu = El("icon", (0.85, 0.91, 0.08, 0.04), "menu")
    sub_screen = View(
        [
            El("text", (0.08, 0.03, 0.25, 0.03), "イベント"),
            menu,
        ],
        ts=1.0,
    )
    run = _SequentialHomeRun([sub_screen, View(_home_elements(), ts=2.0)])
    end = asyncio.run(run.home())
    assert end.is_home
    assert len(run.taps) == 1
    assert run.taps[0][0] == "home(byposition)"
    assert run.taps[0][1] == pytest.approx(nav_home_from_menu(menu).centre, abs=1e-4)
