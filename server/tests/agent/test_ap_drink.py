from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import actions, ap_drink, produce_guard
from gk.agent.scene import El, View


def _home_view(ap_text: str = "15/100", jewel_text: str = "1,590+") -> View:
    return View(
        [
            El("button", (0.4148, 0.0229, 0.2667, 0.0292), ap_text, "dim"),
            El("button", (0.6963, 0.0229, 0.2667, 0.0292), jewel_text, "dim"),
            El("icon", (0.8296, 0.325, 0.1426, 0.074), "プレゼント"),
            El("icon", (0.8481, 0.4177, 0.1167, 0.075), "ミッション"),
            El("button", (0.2519, 0.7396, 0.4963, 0.1042), "プロデュース", "secondary"),
            El("icon", (0.8074, 0.6885, 0.1481, 0.101), "ショップ"),
        ],
        ts=100.0,
        size=(540, 960),
    )


def _ap_refill_modal_view(
    *,
    include_drink10: bool = True,
    drink10_owned: str = "所持 5",
    drink10_state: str = "primary",
    include_drink_max: bool = True,
    include_jewel_row: bool = True,
    extra_els: list[El] | None = None,
) -> View:
    els: list[El] = [
        El("dialog", (0.05, 0.20, 0.90, 0.60), "AP回復"),
        El("text", (0.35, 0.22, 0.30, 0.04), "AP回復"),
    ]
    if include_drink10:
        els.extend([
            El("text", (0.15, 0.32, 0.35, 0.03), "APドリンク10"),
            El("text", (0.15, 0.35, 0.25, 0.025), drink10_owned),
            El("button", (0.68, 0.32, 0.22, 0.045), "使用する", drink10_state),
        ])
    if include_drink_max:
        els.extend([
            El("text", (0.15, 0.45, 0.35, 0.03), "APドリンクMAX"),
            El("text", (0.15, 0.48, 0.25, 0.025), "所持 3"),
            El("button", (0.68, 0.45, 0.22, 0.045), "使用する", "primary"),
        ])
    if include_jewel_row:
        els.extend([
            El("text", (0.15, 0.58, 0.35, 0.03), "ジュエル"),
            El("text", (0.15, 0.61, 0.25, 0.025), "50個消費"),
            El("button", (0.68, 0.58, 0.22, 0.045), "回復する", "primary"),
        ])
    els.append(El("button", (0.35, 0.72, 0.30, 0.045), "閉じる", "secondary"))
    if extra_els:
        els.extend(extra_els)
    return View(els, ts=101.0, size=(540, 960))


def _confirm_modal_view(body: str = "APドリンク10を1個使用してAPを回復しますか？", *, title: str = "AP回復確認") -> View:
    return View(
        [
            El("dialog", (0.08, 0.30, 0.84, 0.38), title),
            El("text", (0.32, 0.32, 0.36, 0.035), title),
            El("text", (0.14, 0.42, 0.72, 0.05), body),
            El("button", (0.14, 0.58, 0.32, 0.05), "キャンセル", "secondary"),
            El("button", (0.54, 0.58, 0.32, 0.05), "使用する", "primary"),
        ],
        ts=102.0,
        size=(540, 960),
    )


def _complete_modal_view() -> View:
    return View(
        [
            El("dialog", (0.10, 0.32, 0.80, 0.34), "AP回復完了"),
            El("text", (0.32, 0.35, 0.36, 0.035), "AP回復完了"),
            El("text", (0.20, 0.44, 0.60, 0.04), "APを10回復しました"),
            El("button", (0.35, 0.57, 0.30, 0.05), "閉じる", "secondary"),
        ],
        ts=103.0,
        size=(540, 960),
    )


class _FakeRun:
    def __init__(
        self,
        scenes: list[View],
        *,
        args: dict[str, str] | None = None,
        frame_img: np.ndarray | None = None,
        reader=None,
    ):
        self._scenes = list(scenes)
        self.args = dict(args or {})
        self.taps: list[tuple[El, str, tuple[float, float] | None]] = []
        self.steps: list[str] = []
        self._frame_img = frame_img
        self.service = SimpleNamespace(
            cfg=SimpleNamespace(data=None),
            reader=reader,
            _grabber=None,
            scene_raw=None,
        )

    async def scene(self, want=lambda _v: True, what: str = "", timeout: float = 12.0) -> View:
        while self._scenes:
            v = self._scenes.pop(0)
            if want(v):
                return v
        raise actions.Failed(f"ran out of scenes waiting for {what}")

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None, **kwargs) -> None:
        self.taps.append((el, why, point))

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append(text)

    async def home(self) -> View:
        return await self.scene(lambda v: v.is_home, "home")

    async def frame(self) -> np.ndarray:
        if self._frame_img is None:
            raise actions.Failed("no frame")
        return self._frame_img


def test_procedure_registered_in_actions():
    proc = next((p for p in actions.PROCEDURES if p.id == "ap-drink"), None)
    assert proc is not None
    param_names = [p.name for p in proc.params]
    assert param_names == ["target_ap", "max_drinks", "dry_run"]
    defaults = {p.name: p.default for p in proc.params}
    assert defaults == {"target_ap": "20", "max_drinks": "2", "dry_run": "0"}


def test_already_above_target_ap_is_noop():
    run = _FakeRun([_home_view("25/100")], args={"target_ap": "20"})
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "already 25/100" in res
    assert run.taps == []


def test_dry_run_makes_zero_taps():
    run = _FakeRun([_home_view("15/100")], args={"target_ap": "20", "dry_run": "1"})
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "dry_run" in res
    assert "15/100" in res
    assert run.taps == []


def test_full_ap_drink_flow_prefers_smaller_drink_and_excludes_jewel():
    run = _FakeRun(
        [
            _home_view("15/100"),
            _ap_refill_modal_view(include_drink10=True, include_drink_max=True, include_jewel_row=True),
            _confirm_modal_view("APドリンク10を1個使用してAPを回復しますか？"),
            _complete_modal_view(),
            _home_view("25/100"),
        ],
        args={"target_ap": "20", "max_drinks": "2", "dry_run": "0"},
    )
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "15 -> 25/100" in res
    assert "APドリンク10" in res
    assert len(run.taps) == 4
    # Tap 1: inside AP pill, strictly left of jewel pill (0.6963)
    ap_el, _, ap_pt = run.taps[0]
    assert ap_pt is not None
    assert 0.4148 < ap_pt[0] < 0.6815
    assert ap_pt[0] < 0.6963 - 0.01
    # Tap 2: APドリンク10 row's 使用する (y=0.32), NOT APドリンクMAX (0.45) and NOT ジュエル (0.58)
    assert run.taps[1][0].y0 == pytest.approx(0.32)
    assert "APドリンク10" in run.taps[1][1]
    # Tap 3: confirm 使用する
    assert run.taps[2][0].text == "使用する"
    # Tap 4: close AP回復完了
    assert run.taps[3][0].text == "閉じる"


def test_cropped_ap_ocr_fallback_when_home_reads_slash_100():
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    calls = []

    def fake_reader(crop, *, ocr_only=False):
        calls.append((crop.shape, ocr_only))
        return {"elements": [{"kind": "text", "text": "15/100+", "box": [0.1, 0.1, 0.8, 0.8]}]}

    run = _FakeRun(
        [_home_view("/100")],
        args={"target_ap": "20", "dry_run": "1"},
        frame_img=frame,
        reader=fake_reader,
    )
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "15/100" in res
    assert len(calls) == 1
    assert calls[0][1] is True
    assert run.taps == []


def test_jewel_only_modal_fails_closed():
    v = _ap_refill_modal_view(include_drink10=False, include_drink_max=False, include_jewel_row=True)
    assert ap_drink.select_ap_drink_action(v) is None


@pytest.mark.parametrize(
    "bad_body",
    [
        "ジュエルを50個消費してAPを回復しますか？",
        "無償ジュエルを使用してAPを回復しますか？",
        "有償ジュエルを使用してAPを回復しますか？",
        "APドリンク10とジュエルを消費しますか？",
        "石を50個消費してAP回復しますか？",
        "APドリンク10を購入しますか？",
        "課金してAP回復しますか？",
        "ショップでAPドリンク10を購入しますか？",
        "APドリンク10 ¥480",
        "APドリンク10 ￥480",
        "APドリンク10 500円",
        "APドリンク10 JPY 500",
        "APドリンク10 USD 5",
    ],
)
def test_confirm_modal_rejects_jewel_and_money_cues(bad_body: str):
    v = _confirm_modal_view(bad_body)
    assert ap_drink.is_ap_drink_confirm_modal(v) is False
    assert ap_drink.find_ap_drink_confirm_button(v) is None


def test_zero_owned_or_dim_drink10_falls_back_to_drink_max():
    v_zero = _ap_refill_modal_view(include_drink10=True, drink10_owned="所持 0", include_drink_max=True)
    sel = ap_drink.select_ap_drink_action(v_zero)
    assert sel is not None
    assert sel[0] == "APドリンクMAX"

    v_dim = _ap_refill_modal_view(include_drink10=True, drink10_state="dim", include_drink_max=True)
    sel2 = ap_drink.select_ap_drink_action(v_dim)
    assert sel2 is not None
    assert sel2[0] == "APドリンクMAX"


def test_produce_guard_still_blocks_ap_refill_unchanged():
    v = _ap_refill_modal_view()
    report = produce_guard.classify_danger(v)
    assert report.dangerous is True
    assert "ap_refill" in report.categories
    with pytest.raises(produce_guard.GuardBlocked):
        produce_guard.check_tap(v, "使用する", "must still block in produce")


def test_multi_drink_loop_reaches_target_ap():
    run = _FakeRun(
        [
            _home_view("5/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view("APドリンク10を1個使用してAPを回復しますか？"),
            _complete_modal_view(),
            _home_view("15/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view("APドリンク10を1個使用してAPを回復しますか？"),
            _complete_modal_view(),
            _home_view("25/100"),
        ],
        args={"target_ap": "20", "max_drinks": "2", "dry_run": "0"},
    )
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "5 -> 25/100" in res
    assert res.count("APドリンク10") == 2


def test_direct_completion_without_confirm_modal():
    run = _FakeRun(
        [
            _home_view("12/100"),
            _ap_refill_modal_view(),
            _complete_modal_view(),
            _home_view("22/100"),
        ],
        args={"target_ap": "20", "max_drinks": "2"},
    )
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "12 -> 22/100" in res
    assert len(run.taps) == 3


def test_aborts_if_ap_does_not_increase_after_drink():
    run = _FakeRun(
        [
            _home_view("10/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view(),
            _complete_modal_view(),
            _home_view("10/100"),
        ],
        args={"target_ap": "20", "max_drinks": "2"},
    )
    with pytest.raises(actions.Failed, match="did not increase"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run))


def test_aborts_if_max_drinks_exhausted_below_target():
    run = _FakeRun(
        [
            _home_view("5/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view(),
            _complete_modal_view(),
            _home_view("15/100"),
        ],
        args={"target_ap": "20", "max_drinks": "1"},
    )
    with pytest.raises(actions.Failed, match="still < 20"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run))


@pytest.mark.parametrize(
    "forbidden_text",
    [
        "ショップへ移動",
        "課金して購入",
        "ジュエル購入",
        "ガシャを引く",
        "¥480",
        "￥980",
        "500円",
        "JPY 500",
        "USD 4.99",
    ],
)
def test_ap_refill_modal_rejects_shop_billing_currency_cues(forbidden_text: str):
    v = _ap_refill_modal_view(
        extra_els=[El("text", (0.20, 0.66, 0.60, 0.03), forbidden_text)]
    )
    assert ap_drink.is_ap_refill_modal(v) is False
    assert ap_drink.select_ap_drink_action(v) is None


def test_drink_row_overlapping_jewel_row_is_rejected():
    v = View(
        [
            El("dialog", (0.05, 0.20, 0.90, 0.60), "AP回復"),
            El("text", (0.15, 0.35, 0.30, 0.03), "APドリンク10"),
            El("text", (0.45, 0.36, 0.20, 0.03), "ジュエル50"),
            El("button", (0.68, 0.35, 0.22, 0.045), "使用する", "primary"),
            El("button", (0.35, 0.72, 0.30, 0.045), "閉じる", "secondary"),
        ],
        ts=101.0,
        size=(540, 960),
    )
    assert ap_drink.select_ap_drink_action(v) is None


def test_confirm_modal_requires_ap_drink_text_and_non_dim_button():
    no_drink = _confirm_modal_view("APを回復しますか？")
    assert ap_drink.is_ap_drink_confirm_modal(no_drink) is False
    assert ap_drink.find_ap_drink_confirm_button(no_drink) is None

    dim_confirm = View(
        [
            El("dialog", (0.08, 0.30, 0.84, 0.38), "AP回復確認"),
            El("text", (0.14, 0.42, 0.72, 0.05), "APドリンク10を使用しますか？"),
            El("button", (0.14, 0.58, 0.32, 0.05), "キャンセル", "secondary"),
            El("button", (0.54, 0.58, 0.32, 0.05), "使用する", "dim"),
        ],
        ts=102.0,
        size=(540, 960),
    )
    assert ap_drink.is_ap_drink_confirm_modal(dim_confirm) is False
    assert ap_drink.find_ap_drink_confirm_button(dim_confirm) is None


def test_live_jewel_confirm_modal_aborts_before_tapping_confirm():
    run = _FakeRun(
        [
            _home_view("15/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view("無償ジュエルを50個消費してAPを回復しますか？"),
        ],
        args={"target_ap": "20"},
    )
    with pytest.raises(actions.Failed, match="safety guard aborted"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run))
    # Never tapped confirm (only opened AP回復 and tapped APドリンク10 row)
    assert len(run.taps) == 2


def test_home_explicit_plus_button_and_jewel_overlap_guard():
    v = View(
        [
            El("button", (0.41, 0.02, 0.22, 0.03), "15/100", "dim"),
            El("button", (0.635, 0.02, 0.03, 0.03), "+", "primary"),
            El("button", (0.70, 0.02, 0.26, 0.03), "1,590+", "dim"),
            El("icon", (0.83, 0.32, 0.14, 0.07), "プレゼント"),
            El("button", (0.25, 0.74, 0.50, 0.10), "プロデュース", "secondary"),
        ],
        ts=100.0,
    )
    ap_pill = ap_drink.find_home_ap_pill(v)
    assert ap_pill is not None
    target = ap_drink.home_ap_plus_target(v, ap_pill)
    assert target is not None
    el, pt = target
    assert el.text == "+"
    assert pt[0] < 0.70 - 0.01

    # Overlapping jewel pill right on top of AP pill right edge fails closed.
    v_overlap = View(
        [
            El("button", (0.41, 0.02, 0.26, 0.03), "15/100", "dim"),
            El("button", (0.62, 0.02, 0.26, 0.03), "1,590+", "dim"),
            El("icon", (0.83, 0.32, 0.14, 0.07), "プレゼント"),
            El("button", (0.25, 0.74, 0.50, 0.10), "プロデュース", "secondary"),
        ],
        ts=100.0,
    )
    ap_pill2 = ap_drink.find_home_ap_pill(v_overlap)
    assert ap_pill2 is not None
    assert ap_drink.home_ap_plus_target(v_overlap, ap_pill2) is None


def test_invalid_args_and_snapshot_on_failure(tmp_path):
    run_bad = _FakeRun([_home_view("15/100")], args={"target_ap": "0"})
    with pytest.raises(actions.Failed, match="invalid target_ap"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run_bad))

    run_bad_bool = _FakeRun([_home_view("15/100")], args={"dry_run": "maybe"})
    with pytest.raises(actions.Failed, match="invalid boolean"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run_bad_bool))

    run_snap = _FakeRun(
        [_home_view("15/100"), _ap_refill_modal_view(include_drink10=False, include_drink_max=False)],
        args={"target_ap": "20"},
    )
    run_snap.service.cfg.data = str(tmp_path)
    with pytest.raises(actions.Failed, match="snapshot="):
        asyncio.run(ap_drink.restore_ap_with_drinks(run_snap))
    saved = list((tmp_path / "produce" / "reviews").glob("ap-drink-*-no-safe-drink.json"))
    assert len(saved) == 1


def test_slashless_post_drink_home_ap_pill_replay_and_fail_closed(tmp_path):
    """Replay live post-drink Home where OCR drops `/` from `36/100` -> `100` left of `1,590+`."""
    post_drink_home = View(
        [
            El("button", (0.4148, 0.0229, 0.2667, 0.0292), "100", "dim"),
            El("button", (0.6963, 0.0229, 0.2667, 0.0292), "1,590+", "dim"),
            El("button", (0.037, 0.0208, 0.15, 0.0833), "P 6", "secondary"),
            El("icon", (0.8296, 0.326, 0.1426, 0.074), "プレゼント"),
            El("button", (0.2519, 0.7396, 0.4963, 0.1042), "プロデュース", "secondary"),
            El("text", (0.3278, 0.4865, 0.3426, 0.0271), "持ち物を使用しました"),
        ],
        ts=1798687781.67,
        size=(540, 960),
    )
    ap_pill = ap_drink.find_home_ap_pill(post_drink_home)
    assert ap_pill is not None
    assert ap_pill.text == "100"
    assert ap_pill.box == pytest.approx((0.4148, 0.0229, 0.2667, 0.0292))

    # Without the corroborated jewel pill to its right, slashless `100` must fail closed.
    no_jewel = View(
        [e for e in post_drink_home.elements if e.text != "1,590+"],
        ts=post_drink_home.ts,
        size=post_drink_home.size,
    )
    assert ap_drink.find_home_ap_pill(no_jewel) is None

    # End-to-end replay: 15/100 -> APドリンク10 -> post-drink slashless `100` verified via 3x crop -> 36/100.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    crop_calls = []

    def fake_reader(crop, *, ocr_only=False):
        crop_calls.append((crop.shape, ocr_only))
        return {"elements": [{"kind": "text", "text": "36/100+", "box": [0.1, 0.1, 0.8, 0.8]}]}

    run = _FakeRun(
        [
            _home_view("15/100"),
            _ap_refill_modal_view(),
            _confirm_modal_view("APドリンク10を1個使用してAPを回復しますか？"),
            _complete_modal_view(),
            post_drink_home,
        ],
        args={"target_ap": "20", "max_drinks": "2"},
        frame_img=frame,
        reader=fake_reader,
    )
    run.service.cfg.data = str(tmp_path)
    res = asyncio.run(ap_drink.restore_ap_with_drinks(run))
    assert "15 -> 36/100" in res
    assert len(crop_calls) == 1
    assert crop_calls[0][1] is True

    # If 3x cropped OCR still fails to confirm `XX/100`, it must fail closed (never guess).
    run_bad_ocr = _FakeRun(
        [post_drink_home],
        args={"target_ap": "20"},
        frame_img=frame,
        reader=lambda crop, *, ocr_only=False: {"elements": [{"kind": "text", "text": "100", "box": [0.1, 0.1, 0.8, 0.8]}]},
    )
    run_bad_ocr.service.cfg.data = str(tmp_path)
    with pytest.raises(actions.Failed, match="could not parse current AP"):
        asyncio.run(ap_drink.restore_ap_with_drinks(run_bad_ocr))
