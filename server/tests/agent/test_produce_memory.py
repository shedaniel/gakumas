"""Unit tests for the guarded `produce-memory` procedure and spend safety gates."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from gk.agent import actions, memory_finish, produce
from gk.agent.produce_guard import GuardBlocked
from gk.agent.scene import El, View


def _el(
    kind: str,
    text: str,
    x: float = 0.1,
    y: float = 0.1,
    w: float = 0.3,
    h: float = 0.05,
    state: str = "",
) -> El:
    return El(kind=kind, box=(x, y, w, h), text=text, state=state)


def _view(*els: El, ts: float = 100.0) -> View:
    return View(list(els), ts=ts)


class FakeMemoryRun:
    def __init__(self, views: list[View], *, args: dict[str, str] | None = None):
        self.views = list(views)
        self.idx = 0
        self.args = dict(args or {})
        self.taps: list[tuple[str, tuple[float, float] | None, str]] = []
        self.steps: list[tuple[str, str]] = []
        self.home_calls = 0
        self.service = SimpleNamespace(cfg=None, reader=None)

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        v = self.views[min(self.idx, len(self.views) - 1)]
        if self.idx < len(self.views) - 1:
            self.idx += 1
        return v

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append((kind, text))

    async def tap(
        self,
        el: El,
        why: str,
        point: tuple[float, float] | None = None,
        *,
        hold: float | None = None,
    ) -> None:
        self.taps.append((el.text, point, why))

    async def home(self) -> View:
        self.home_calls += 1
        return _view(
            _el("button", "プレゼント", 0.80, 0.18, 0.15, 0.05),
            _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
            _el("button", "活動費", 0.05, 0.72, 0.15, 0.05),
            _el("button", "コミュ", 0.05, 0.90, 0.15, 0.06),
            _el("button", "アイドル", 0.24, 0.90, 0.15, 0.06),
            _el("button", "ホーム", 0.43, 0.90, 0.15, 0.06),
            _el("button", "コンテスト", 0.62, 0.90, 0.16, 0.06),
            _el("button", "ガシャ", 0.82, 0.90, 0.14, 0.06),
            _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
            ts=999.0,
        )


def test_find_photo_cells_derives_grid_positions_without_hardcoded_coords():
    photo_view = _view(
        _el("text", "メモリーにするフォトを選んでください", 0.20, 0.33, 0.60, 0.02),
        _el("text", "自動撮影", 0.226, 0.385, 0.098, 0.018),
        _el("text", "自動撮影", 0.522, 0.385, 0.096, 0.018),
        _el("button", "自動撮影", 0.796, 0.382, 0.140, 0.038, state="secondary"),
        _el("text", "自動撮影", 0.228, 0.481, 0.096, 0.019),
        _el("text", "自動摄影", 0.515, 0.478, 0.107, 0.024),
        _el("text", "自動撮影", 0.822, 0.482, 0.093, 0.018),
        _el("button", "次へ", 0.335, 0.877, 0.332, 0.058, state="primary"),
    )
    cells = memory_finish.find_photo_cells(photo_view)
    assert len(cells) == 6
    # 6th cell is row 2, col 3 -> tap point inside thumbnail left-below badge.
    badge6, pt6 = cells[5]
    assert badge6.box[0] > 0.8
    assert 0.65 < pt6[0] < 0.90
    assert 0.48 < pt6[1] < 0.57


@pytest.mark.parametrize(
    ("modal_texts", "expect_allowed"),
    [
        (["メモリー再生成確認", "無料でメモリーを再生成しますか？", "あと1回可能"], True),
        (["メモリー再生成確認", "10,000マニーを消費して再生成しますか？"], True),
        (["メモリー再生成確認", "1,000コインを消費して再生成しますか？"], True),
        (["メモリー再生成確認", "メモリー再生成チケットを1枚使用しますか？"], True),
        (["メモリー再生成確認", "メモリー再生成アイテムを消費しますか？"], True),
        (["メモリー再生成確認", "メモリーを再生成しますか？", "所持 12 → 11"], True),
        (["メモリー再生成確認", "メモリーを再生成しますか？", "あと1回"], True),
        (["メモリー再生成確認", "無償ジュエル50個を消費して再生成しますか？"], False),
        (["メモリー再生成確認", "有償ジュエルを消費しますか？"], False),
        (["メモリー再生成確認", "ジュエル不足"], False),
        (["メモリー再生成確認", "マニー不足"], False),
        (["メモリー再生成確認", "¥480"], False),
        (["メモリー再生成確認", "AP回復して実行しますか？"], False),
        (["メモリー再生成確認", "メモリー変換を実行しますか？"], False),
        (["メモリー再生成確認", "選択したメモリーを削除しますか？"], False),
        (["メモリー再生成確認", "再生成前のメモリーは破棄されます"], False),
        (["メモリー再生成確認", "消費: 100"], False),
    ],
)
def test_assess_reroll_confirm_safety(modal_texts: list[str], expect_allowed: bool):
    els = [_el("dialog", modal_texts[0], 0.05, 0.35, 0.90, 0.55)]
    for i, t in enumerate(modal_texts[1:]):
        els.append(_el("text", t, 0.10, 0.48 + 0.05 * i, 0.80, 0.04))
    els.append(_el("button", "× キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"))
    els.append(_el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"))
    allowed, _cost, _reason = memory_finish.assess_reroll_confirm_safety(_view(*els))
    assert allowed is expect_allowed


def test_produce_memory_reroll_cancels_and_aborts_on_jewel_cost(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    detail_a = _view(
        _el("button", "メモリー変換", 0.03, 0.33, 0.24, 0.04, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("text", "あと1回可能", 0.03, 0.86, 0.17, 0.02),
        _el("icon", "再生成", 0.11, 0.83, 0.13, 0.09),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=100.0,
    )
    jewel_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "無償ジュエル100個を消費して再生成しますか？", 0.10, 0.52, 0.80, 0.05),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=101.0,
    )
    run = FakeMemoryRun([detail_a, jewel_modal], args={"mode": "reroll"})
    with pytest.raises(actions.Failed, match="blocked"):
        asyncio.run(memory_finish.produce_memory(run))
    assert [lbl for lbl, _, _ in run.taps] == ["再生成", "キャンセル"]


def test_produce_memory_reroll_pauses_cleanly_on_comparison_screen(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    detail_a = _view(
        _el("button", "メモリー変換", 0.03, 0.33, 0.24, 0.04, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("text", "あと1回可能", 0.03, 0.86, 0.17, 0.02),
        _el("icon", "再生成", 0.11, 0.83, 0.13, 0.09),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=100.0,
    )
    free_modal = _view(
        _el("button", "メモリー再生成確認", 0.04, 0.40, 0.77, 0.05, state="secondary"),
        _el("text", "再生成アイテムを消費し、メモリーを再生成しますか？", 0.07, 0.47, 0.83, 0.02),
        _el("text", "現在のメモリーと再生成後のメモリーのどちらを獲得", 0.07, 0.50, 0.83, 0.02),
        _el("text", "メモリー再生成チケット", 0.37, 0.62, 0.30, 0.03),
        _el("text", "95", 0.42, 0.77, 0.04, 0.02),
        _el("text", "94", 0.68, 0.77, 0.04, 0.02),
        _el("button", "×キャンセル", 0.13, 0.88, 0.36, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.88, 0.35, 0.06, state="primary"),
        ts=101.0,
    )
    assert not memory_finish.has_reroll_comparison(free_modal)
    compare_screen = _view(
        _el("button", "再生成前", 0.12, 0.46, 0.36, 0.04, state="secondary"),
        _el("button", "再生成後", 0.52, 0.46, 0.36, 0.04, state="selected"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=102.0,
    )
    run = FakeMemoryRun([detail_a, free_modal, compare_screen], args={"mode": "reroll"})
    msg = asyncio.run(memory_finish.produce_memory(run))
    assert "paused on 再生成前/再生成後" in msg
    assert [lbl for lbl, _, _ in run.taps] == ["再生成", "再生成する"]


def test_produce_memory_choose_refuses_before_without_comparison_screen():
    detail_only = _view(
        _el("button", "メモリー変換", 0.03, 0.33, 0.24, 0.04, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=100.0,
    )
    run = FakeMemoryRun([detail_only], args={"mode": "choose", "pick": "before"})
    with pytest.raises(actions.Failed, match="pick=before"):
        asyncio.run(memory_finish.produce_memory(run))
    assert run.taps == []


def test_carousel_selected_side_on_live_memory_b_capture():
    import json
    from pathlib import Path
    import cv2

    img_path = Path("/tmp/memory_b.jpg")
    json_path = Path("/tmp/memory_b.json")
    if not img_path.exists() or not json_path.exists():
        pytest.skip("live memory_b capture absent")
    frame = cv2.imread(str(img_path))
    data = json.loads(json_path.read_text(encoding="utf-8"))
    v = _view(*[_el(e["kind"], e["text"], *e["box"], state=e.get("state", "")) for e in data["elements"]])
    assert memory_finish.has_reroll_comparison(v)
    anchor = memory_finish._reroll_carousel_anchor(v)
    assert anchor is not None
    assert memory_finish._carousel_selected_side(frame, anchor) == "after"


def test_produce_memory_registered_in_procedures():
    procs = produce.procedures(lambda *a: a[0], lambda *a, **kw: a[0])
    assert "produce-memory" in procs
    play_spec = next(
        p for p in produce.procedures(lambda *a: a, lambda *a, **kw: (a, kw))
        if p[0] == "produce-play"
    )
    mem_param = next(prm for prm in play_spec[3] if prm[0][0] == "memory")
    assert mem_param[0][2] == "reroll"
    assert mem_param[0][3] == ("reroll", "finish", "pause")


def test_anchor_derived_geometry_works_outside_legacy_fixed_bands():
    # Shifted layout (e.g. aspect-ratio / safe-area shift): badges at y=0.14..0.22, 次へ at y=0.55.
    shifted_photo = _view(
        _el("text", "メモリーにするフォトを選んでください", 0.20, 0.08, 0.60, 0.02),
        _el("text", "自動撮", 0.22, 0.14, 0.10, 0.02),
        _el("text", "自動撮", 0.52, 0.14, 0.10, 0.02),
        _el("text", "自動撮", 0.22, 0.22, 0.10, 0.02),
        _el("text", "自動撮", 0.52, 0.22, 0.10, 0.02),
        _el("button", "次へ", 0.34, 0.55, 0.32, 0.05, state="primary"),
    )
    cells = memory_finish.find_photo_cells(shifted_photo)
    assert len(cells) == 4
    run = FakeMemoryRun([shifted_photo])
    nxt = asyncio.run(memory_finish._next_button(run, shifted_photo))
    assert nxt is not None and nxt.text == "次へ"

    # `_bottom_action_top_y` stops above `再生成1回目` (y=0.779) on comparison screens without hardcoded 0.80/0.84.
    compare_view = _view(
        _el("text", "アビリティ", 0.06, 0.39, 0.18, 0.03),
        _el("text", "再生成1回目", 0.40, 0.779, 0.20, 0.025),
        _el("button", "決定", 0.34, 0.877, 0.33, 0.058, state="primary"),
    )
    ab_el = compare_view.elements[0]
    assert memory_finish._bottom_action_top_y(compare_view, upper_anchor=ab_el) == pytest.approx(0.779)


def test_capture_memory_bundle_inspects_stage_tab_on_comparison_without_tapping_decide(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    comp_prod = _view(
        _el("button", "獲得するメモリーを選択してください", 0.0, 0.0, 1.0, 0.10, state="secondary"),
        _el("button", "プロデュース", 0.13, 0.125, 0.36, 0.04, state="secondary"),
        _el("button", "ステージ", 0.50, 0.125, 0.36, 0.04, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
        _el("text", "鳴り止まない拍手", 0.27, 0.21, 0.32, 0.03),
        _el("text", "アビリティ", 0.06, 0.39, 0.18, 0.03),
        _el("text", "初期Pポイント+40", 0.22, 0.45, 0.30, 0.025),
        _el("text", "再生成1回目", 0.40, 0.78, 0.20, 0.025),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=200.0,
    )
    comp_stage = _view(
        _el("button", "獲得するメモリーを選択してください", 0.0, 0.0, 1.0, 0.10, state="secondary"),
        _el("button", "プロデュース", 0.13, 0.125, 0.36, 0.04, state="secondary"),
        _el("button", "ステージ", 0.50, 0.125, 0.36, 0.04, state="secondary"),
        _el("text", "スキルカード", 0.06, 0.38, 0.21, 0.025),
        _el("tile", "覚醒", 0.07, 0.41, 0.20, 0.11),
        _el("text", "覚醒+", 0.10, 0.53, 0.14, 0.025),
        _el("text", "再生成1回目", 0.40, 0.78, 0.20, 0.025),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=201.0,
    )
    comp_restored = _view(*comp_prod.elements, ts=202.0)

    run = FakeMemoryRun([comp_stage, comp_restored])
    bundle: dict = {}
    out_v = asyncio.run(memory_finish._capture_memory_bundle(run, comp_prod, "memory_b", bundle_out=bundle))
    assert [lbl for lbl, _, _ in run.taps] == ["ステージ", "プロデュース"]
    assert "決定" not in [lbl for lbl, _, _ in run.taps]
    assert "main" in bundle and "stage" in bundle
    assert out_v.ts == 202.0


def test_capture_memory_bundle_allows_scrolled_memory_a_detail_and_blocks_real_danger_modal(monkeypatch):
    import numpy as np

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    class ScrollableMemoryRun(FakeMemoryRun):
        def __init__(self, views: list[View]):
            super().__init__(views)
            self.wheels: list[tuple[float, float, int]] = []

        async def frame(self):
            return np.zeros((960, 540, 3), dtype=np.uint8)

        async def wheel(self, x: float, y: float, delta: int) -> None:
            self.wheels.append((x, y, delta))

    mem_a_top = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.061, 0.524, 0.335, 0.021),
        _el("text", "アビリティ", 0.057, 0.714, 0.174, 0.027),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        ts=300.0,
    )
    # Exact OCR boxes from blocker_memory_danger_scene.json (scrolled Memory A detail).
    mem_a_scrolled = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ダンスSPレッスン開始時、70％の確率で 消費体力減少2ターン", 0.0963, 0.5188, 0.8204, 0.0677, state="secondary"),
        _el("button", "日 初期ボーカル上昇+10", 0.0963, 0.7438, 0.8185, 0.0677, state="secondary"),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "5", 0.1093, 0.2375, 0.0407, 0.0219),
        _el("text", "č+", 0.0852, 0.2552, 0.0667, 0.0271),
        _el("text", "白線", 0.1611, 0.3802, 0.087, 0.0281),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("text", "葛城リーリヤ", 0.163, 0.4031, 0.2889, 0.0312),
        _el("text", "【ロジック専用】ボーカルSPレッスン開始", 0.2426, 0.6, 0.637, 0.024),
        _el("text", "時、50％の確率で", 0.2222, 0.625, 0.2944, 0.0312),
        _el("text", "好印象+3", 0.563, 0.6271, 0.1611, 0.0281),
        _el("text", "初期ダンス上昇+15", 0.2278, 0.6896, 0.3056, 0.024),
        _el("text", "初期Pポイント+20", 0.2259, 0.8396, 0.2963, 0.025),
        _el("text", "あと1回可能", 0.0296, 0.8604, 0.1741, 0.0219),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        _el("tile", "キラメキ", 0.0389, 0.2375, 0.1167, 0.0656),
        ts=301.0,
    )
    mem_a_restored = _view(*mem_a_top.elements, ts=302.0)
    mem_a_stage = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        ts=303.0,
    )
    mem_a_after_stage = _view(*mem_a_top.elements, ts=304.0)

    run = ScrollableMemoryRun([mem_a_scrolled, mem_a_restored, mem_a_stage, mem_a_after_stage])
    bundle: dict = {}
    out_v = asyncio.run(memory_finish._capture_memory_bundle(run, mem_a_top, "memory_a", bundle_out=bundle))
    assert "main" in bundle and "scroll" in bundle and "stage" in bundle
    assert [d for _, _, d in run.wheels] == [6, -8]
    assert [lbl for lbl, _, _ in run.taps] == ["ステージ", "プロデュース"]
    assert out_v.ts == 304.0

    # Negative test: a real メモリー変換 confirmation modal appearing during scroll MUST still block.
    danger_modal_scrolled = _view(
        *mem_a_scrolled.elements,
        _el("dialog", "メモリー変換確認", 0.04, 0.45, 0.92, 0.45),
        _el("button", "キャンセル", 0.13, 0.87, 0.35, 0.06),
        _el("button", "変換する", 0.52, 0.87, 0.35, 0.06),
        ts=305.0,
    )
    bad_run = ScrollableMemoryRun([danger_modal_scrolled])
    with pytest.raises(GuardBlocked, match="danger appeared while reading scrolled memory abilities"):
        asyncio.run(memory_finish._capture_memory_bundle(bad_run, mem_a_top, "memory_a", bundle_out={}))


def test_run_auto_memory_resumes_on_scrolled_memory_a_and_still_aborts_on_real_cost_modal(monkeypatch):
    import numpy as np

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    class ScrollableAutoRun(FakeMemoryRun):
        def __init__(self, views: list[View]):
            super().__init__(views)
            self.wheels: list[tuple[float, float, int]] = []

        async def frame(self):
            return np.zeros((960, 540, 3), dtype=np.uint8)

        async def wheel(self, x: float, y: float, delta: int) -> None:
            self.wheels.append((x, y, delta))

    # Exact OCR boxes from blocker_memory_danger_scene.json (already scrolled Memory A detail).
    scrolled_mem_a = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ダンスSPレッスン開始時、70％の確率で 消費体力減少2ターン", 0.0963, 0.5188, 0.8204, 0.0677, state="secondary"),
        _el("button", "日 初期ボーカル上昇+10", 0.0963, 0.7438, 0.8185, 0.0677, state="secondary"),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "5", 0.1093, 0.2375, 0.0407, 0.0219),
        _el("text", "č+", 0.0852, 0.2552, 0.0667, 0.0271),
        _el("text", "白線", 0.1611, 0.3802, 0.087, 0.0281),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("text", "葛城リーリヤ", 0.163, 0.4031, 0.2889, 0.0312),
        _el("text", "【ロジック専用】ボーカルSPレッスン開始", 0.2426, 0.6, 0.637, 0.024),
        _el("text", "時、50％の確率で", 0.2222, 0.625, 0.2944, 0.0312),
        _el("text", "好印象+3", 0.563, 0.6271, 0.1611, 0.0281),
        _el("text", "初期ダンス上昇+15", 0.2278, 0.6896, 0.3056, 0.024),
        _el("text", "初期Pポイント+20", 0.2259, 0.8396, 0.2963, 0.025),
        _el("text", "あと1回可能", 0.0296, 0.8604, 0.1741, 0.0219),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        _el("tile", "キラメキ", 0.0389, 0.2375, 0.1167, 0.0656),
        ts=400.0,
    )
    assert memory_finish.is_generated_memory_detail(scrolled_mem_a)

    mem_a_top = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("text", "獲得可能スキルカード", 0.061, 0.524, 0.335, 0.021),
        _el("text", "アビリティ", 0.057, 0.714, 0.174, 0.027),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("text", "あと1回可能", 0.0296, 0.8604, 0.1741, 0.0219),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        ts=401.0,
    )
    mem_a_scrolled_again = _view(*scrolled_mem_a.elements, ts=402.0)
    mem_a_restored = _view(*mem_a_top.elements, ts=403.0)
    mem_a_stage = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "あと1回可能", 0.0296, 0.8604, 0.1741, 0.0219),
        _el("text", "メモリーー覧", 0.7278, 0.8938, 0.1833, 0.025),
        ts=404.0,
    )
    mem_a_after_stage = _view(*mem_a_top.elements, ts=405.0)
    # Pause cleanly on free reroll confirm modal -> comparison screen -> keep after -> done.
    reroll_confirm_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.08, 0.32, 0.84, 0.36),
        _el("text", "無料でメモリーを再生成しますか？", 0.15, 0.42, 0.70, 0.04),
        _el("button", "キャンセル", 0.14, 0.60, 0.32, 0.06),
        _el("button", "再生成する", 0.54, 0.60, 0.32, 0.06, state="primary"),
        ts=406.0,
    )
    post_reroll_done = _view(
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.34, 0.025),
        _el("text", "アビリティ", 0.06, 0.71, 0.18, 0.025),
        _el("icon", "再生成", 0.1167, 0.8323, 0.1222, 0.0865, state="dim"),
        _el("text", "あと0回可能", 0.03, 0.86, 0.17, 0.022),
        _el("button", "次へ", 0.335, 0.877, 0.332, 0.058, state="primary"),
        ts=407.0,
    )
    post_complete = _view(
        _el("text", "プロデュース完了", 0.25, 0.15, 0.50, 0.05),
        _el("button", "ホーム", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ts=408.0,
    )

    run = ScrollableAutoRun([
        scrolled_mem_a,
        mem_a_top,
        mem_a_scrolled_again,
        mem_a_restored,
        mem_a_stage,
        mem_a_after_stage,
        reroll_confirm_modal,
        post_reroll_done,
        post_reroll_done,
        post_reroll_done,
        post_complete,
    ])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="reroll"))
    assert "finished produce-memory" in res["summary"]
    assert res["rerolled"] is True
    assert [d for _, _, d in run.wheels[:3]] == [-8, 6, -8]
    assert "再生成" in [lbl for lbl, _, _ in run.taps]

    # Negative test: a genuine 消費 / 確認 modal MUST still abort cleanly on unexpected modal.
    genuine_cost_modal = _view(
        _el("text", "確認", 0.40, 0.34, 0.20, 0.04),
        _el("text", "チケットを1枚消費して続行しますか？", 0.12, 0.45, 0.76, 0.05),
        _el("button", "キャンセル", 0.14, 0.62, 0.32, 0.06),
        _el("button", "OK", 0.54, 0.62, 0.32, 0.06, state="primary"),
        ts=500.0,
    )
    assert not memory_finish.is_generated_memory_detail(genuine_cost_modal)
    bad_run = ScrollableAutoRun([genuine_cost_modal])
    with pytest.raises(actions.Failed, match="aborted auto produce-memory on unexpected modal"):
        asyncio.run(memory_finish.run_auto_memory(bad_run, mode="reroll"))
    assert [lbl for lbl, _, _ in bad_run.taps] == ["キャンセル"]


def test_compare_memories_produce_ev_and_stage_idol_road_tiebreaker():
    # 1. Clear Produce EV advantage (SSR + 初期Pポイント+40 + rainbow param bonus) wins via produce_ev.
    weak_a = {
        "main": _view(
            _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
            _el("text", "アピールの基本", 0.27, 0.22, 0.30, 0.03),
            _el("text", "アビリティ", 0.06, 0.40, 0.18, 0.03),
            _el("text", "ボーカルパラメータボーナス+1.4%", 0.10, 0.48, 0.70, 0.03),
        ),
    }
    strong_b = {
        "main": _view(
            _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
            _el("text", "魅惑のパフォーマンス+", 0.27, 0.22, 0.35, 0.03),
            _el("text", "アビリティ", 0.06, 0.40, 0.18, 0.03),
            _el("text", "初期Pポイント+40", 0.10, 0.45, 0.50, 0.03),
            _el("text", "ビジュアルパラメータボーナス+2.8%", 0.10, 0.52, 0.75, 0.03),
        ),
    }
    res_ev = memory_finish.compare_memories(weak_a, strong_b, plan="センス")
    assert res_ev["pick"] == "after"
    assert res_ev["decided_by"] == "produce_ev"
    assert res_ev["produce_diff"] > res_ev["tie_margin"]
    assert res_ev["within_noise_band"] is False
    assert res_ev["paired_se"] >= 0.0

    # 2. Tied Produce EV -> ステージ tab upgraded `+` & customized cards break the tie for Idol Road.
    same_prod = _view(
        _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
        _el("text", "鳴り止まない拍手", 0.27, 0.22, 0.32, 0.03),
        _el("text", "アビリティ", 0.06, 0.40, 0.18, 0.03),
        _el("text", "ビジュアルパラメータボーナス+2.1%", 0.10, 0.48, 0.70, 0.03),
    )
    stage_plain_a = _view(
        _el("text", "スキルカード", 0.06, 0.38, 0.21, 0.025),
        _el("tile", "アピールの基本", 0.07, 0.41, 0.20, 0.11),
        _el("text", "アピールの基本", 0.07, 0.53, 0.20, 0.025),
        _el("tile", "試行錯誤", 0.29, 0.41, 0.20, 0.11, state="inferred"),
    )
    stage_strong_b = _view(
        _el("text", "スキルカード", 0.06, 0.38, 0.21, 0.025),
        _el("tile", "魅惑のパフォーマンス", 0.07, 0.41, 0.20, 0.11),
        _el("text", "魅惑のパフォーマンス+", 0.07, 0.53, 0.20, 0.025),
        _el("badge", "", 0.23, 0.42, 0.02, 0.015),
        _el("tile", "天真爛漫", 0.29, 0.41, 0.20, 0.11),
        _el("text", "天真爛漫+", 0.29, 0.53, 0.20, 0.025),
    )
    res_tie = memory_finish.compare_memories(
        {"main": same_prod, "stage": stage_plain_a},
        {"main": same_prod, "stage": stage_strong_b},
    )
    assert res_tie["pick"] == "after"
    assert res_tie["decided_by"] == "stage_tiebreaker"
    assert res_tie["stage_detail_b"]["upgraded_count"] == 2
    assert res_tie["stage_detail_b"]["custom_count"] == 1
    assert res_tie["stage_detail_a"]["card_count"] == 1  # inferred empty slot ignored


def test_produce_play_auto_chains_memory_reroll_finish_and_pause(tmp_path, monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)

    photo_no_next = _view(
        _el("text", "メモリーにするフォトを選んでください", 0.20, 0.33, 0.60, 0.02),
        _el("text", "自動撮影", 0.22, 0.38, 0.10, 0.02),
        _el("text", "自動撮影", 0.52, 0.38, 0.10, 0.02),
        _el("button", "端末保存", 0.53, 0.81, 0.16, 0.03, state="secondary"),
        _el("button", "アルバム保存", 0.71, 0.81, 0.22, 0.03, state="secondary"),
        ts=100.0,
    )

    class _Run(FakeMemoryRun):
        def __init__(self, views, *, args, data_dir):
            super().__init__(views, args=args)
            self.service = SimpleNamespace(cfg=SimpleNamespace(data=data_dir), reader=None)
            self.tapped_at = 0.0

    # 1. memory=pause stops immediately with status="memory_pending" and zero 240-retry stalls.
    run_pause = _Run([photo_no_next], args={"dry_run": "0", "memory": "pause", "max_steps": "10"}, data_dir=tmp_path / "pause")
    msg_pause = asyncio.run(produce.produce_play(run_pause))
    assert "memory pending" in msg_pause
    assert run_pause.taps == []
    saved_pause = next((tmp_path / "pause" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8")
    assert '"status":"memory_pending"' in saved_pause

    # 2. Default memory=reroll: if 再生成 modal demands ジュエル, cancels safely and keeps Memory A to Home.
    detail_a = _view(
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "成功への道筋", 0.27, 0.56, 0.25, 0.03),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("text", "あと1回可能", 0.03, 0.86, 0.17, 0.02),
        _el("icon", "再生成", 0.11, 0.83, 0.13, 0.09),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=200.0,
    )
    jewel_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "無償ジュエル100個を消費して再生成しますか？", 0.10, 0.52, 0.80, 0.05),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=201.0,
    )
    detail_a_after_cancel = _view(*detail_a.elements, ts=202.0)
    completion = _view(
        _el("text", "獲得アイテム", 0.30, 0.20, 0.40, 0.04),
        ts=203.0,
    )
    run_jewel = _Run(
        [detail_a, jewel_modal, detail_a_after_cancel, completion],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "jewel",
    )
    msg_jewel = asyncio.run(produce.produce_play(run_jewel))
    assert "produce complete" in msg_jewel
    assert [lbl for lbl, _, _ in run_jewel.taps] == ["再生成", "キャンセル", "次へ"]
    assert run_jewel.home_calls == 1

    # 3. memory=finish skips 再生成 altogether and keeps Memory A cleanly back to Home.
    run_finish = _Run(
        [detail_a, completion],
        args={"dry_run": "0", "memory": "finish", "max_steps": "10"},
        data_dir=tmp_path / "finish",
    )
    msg_finish = asyncio.run(produce.produce_play(run_finish))
    assert "produce complete" in msg_finish
    assert [lbl for lbl, _, _ in run_finish.taps] == ["次へ"]
    assert run_finish.home_calls == 1


def test_run_auto_memory_safety_modal_guards_and_carousel_side_tracking(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    # 1. Unexpected cost/confirm modal with OK must cancel and abort — never tap OK.
    unverified_modal = _view(
        _el("dialog", "確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "消費: 100", 0.10, 0.50, 0.40, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "OK", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=100.0,
    )
    run_modal = FakeMemoryRun([unverified_modal])
    with pytest.raises(actions.Failed, match="unexpected modal"):
        asyncio.run(memory_finish.run_auto_memory(run_modal, mode="reroll"))
    assert [lbl for lbl, _, _ in run_modal.taps] == ["キャンセル"]

    # 2. mode="finish" (want_reroll=False) encountering an open 再生成確認 modal cancels and never confirms.
    reroll_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "無料でメモリーを再生成しますか？", 0.10, 0.50, 0.80, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=100.0,
    )
    detail_a = _view(
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=101.0,
    )
    done = _view(_el("text", "獲得アイテム", 0.30, 0.20, 0.40, 0.04), ts=102.0)
    run_disallowed = FakeMemoryRun([reroll_modal, detail_a, done])
    asyncio.run(memory_finish.run_auto_memory(run_disallowed, mode="finish"))
    assert [lbl for lbl, _, _ in run_disallowed.taps] == ["キャンセル", "次へ"]

    # 3. Lingering 再生成確認 modal after reroll_confirmed=True waits instead of double-confirming.
    detail_reroll = _view(
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "成功への道筋", 0.27, 0.56, 0.25, 0.03),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("text", "あと1回可能", 0.03, 0.86, 0.17, 0.02),
        _el("icon", "再生成", 0.11, 0.83, 0.13, 0.09),
        _el("button", "次へ", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=100.0,
    )
    modal_1 = _view(*reroll_modal.elements, ts=101.0)
    modal_2 = _view(*reroll_modal.elements, ts=102.0)
    comp_after_wait = _view(
        _el("button", "再生成前", 0.12, 0.46, 0.36, 0.04, state="secondary"),
        _el("button", "再生成後", 0.52, 0.46, 0.36, 0.04, state="selected"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "魅惑のパフォーマンス+", 0.27, 0.56, 0.35, 0.03),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("text", "初期Pポイント+40", 0.10, 0.76, 0.35, 0.03),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=103.0,
    )
    run_double = FakeMemoryRun([detail_reroll, modal_1, modal_2, comp_after_wait, done])
    asyncio.run(memory_finish.run_auto_memory(run_double, mode="reroll"))
    taps_double = [lbl for lbl, _, _ in run_double.taps]
    assert taps_double.count("再生成する") == 1

    # 4. Carousel side fallback when _carousel_selected_side returns None flips back to 'after' when B wins.
    carousel_base = [
        _el("button", "獲得するメモリーを選択してください", 0.0, 0.0, 1.0, 0.10, state="secondary"),
        _el("text", "再生成1回目", 0.40, 0.78, 0.20, 0.025),
        _el("button", "<", 0.03, 0.45, 0.05, 0.08, state="secondary"),
        _el("button", ">", 0.92, 0.45, 0.05, 0.08, state="secondary"),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
    ]
    car_b = _view(
        *carousel_base,
        _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
        _el("text", "魅惑のパフォーマンス+", 0.27, 0.22, 0.35, 0.03),
        _el("text", "アビリティ", 0.06, 0.40, 0.18, 0.03),
        _el("text", "初期Pポイント+40", 0.10, 0.45, 0.50, 0.03),
        ts=200.0,
    )
    car_a = _view(
        *carousel_base,
        _el("text", "獲得可能スキルカード", 0.06, 0.18, 0.34, 0.025),
        _el("text", "アピールの基本", 0.27, 0.22, 0.30, 0.03),
        _el("text", "アビリティ", 0.06, 0.40, 0.18, 0.03),
        _el("text", "ボーカルパラメータボーナス+1.4%", 0.10, 0.45, 0.65, 0.03),
        ts=201.0,
    )
    car_b_back = _view(*car_b.elements, ts=202.0)

    class _NoFrameCarouselRun(FakeMemoryRun):
        pass

    run_car = _NoFrameCarouselRun([detail_reroll, free_modal_safe(), car_b, car_a, car_b_back, done])
    res_car = asyncio.run(memory_finish.run_auto_memory(run_car, mode="reroll"))
    assert res_car["picked"] == "after"
    # Taps: 再生成 -> 再生成する -> <(inspect A) -> >(flip back to B!) -> 決定
    assert [lbl for lbl, _, _ in run_car.taps] == ["再生成", "再生成する", "<", ">", "決定"]


def free_modal_safe() -> View:
    return _view(
        _el("button", "メモリー再生成確認", 0.04, 0.40, 0.77, 0.05, state="secondary"),
        _el("text", "再生成アイテムを消費し、メモリーを再生成しますか？", 0.07, 0.47, 0.83, 0.02),
        _el("text", "メモリー再生成チケット", 0.37, 0.62, 0.30, 0.03),
        _el("button", "×キャンセル", 0.13, 0.88, 0.36, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.88, 0.35, 0.06, state="primary"),
        ts=101.0,
    )


def test_produce_memory_handles_run21_memory_result_with_text_next(monkeypatch):
    """Run #21 (`seq=32323`): `produce-memory` cleanly handles Memory result when `次へ` is `kind='text'`."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    run21_detail = _view(
        _el("button", "メモリー変換", 0.0, 0.3031, 1.0, 0.0708, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "中間試験/1次オーディション後に獲得", 0.4204, 0.526, 0.5167, 0.025, state="primary"),
        _el("button", "センスのみ", 0.3278, 0.5969, 0.2315, 0.026, state="secondary"),
        _el("button", "【センス専用】ビジュアルレッスン開始 時、70％の確率で 好調1ターン", 0.0963, 0.7688, 0.8185, 0.0677, state="secondary"),
        _el("text", "次へ", 0.4519, 0.8906, 0.0926, 0.0302),
        _el("text", "プロデュース履歴", 0.7204, 0.3885, 0.237, 0.026),
        _el("text", "獲得可能スキルカード", 0.0611, 0.524, 0.3352, 0.0208),
        _el("text", "天真爛漫+", 0.2722, 0.5552, 0.1926, 0.0281),
        _el("text", "アビリティ", 0.0574, 0.7365, 0.1722, 0.0271),
        _el("text", "あと2回可能", 0.0296, 0.8604, 0.1741, 0.0219),
        _el("text", "再生成", 0.1241, 0.8927, 0.113, 0.026),
        _el("text", "メモリーー覧", 0.7296, 0.8948, 0.1796, 0.024),
        ts=100.0,
    )
    done = _view(
        _el("text", "プロデュース完了", 0.30, 0.20, 0.40, 0.05),
        _el("button", "完了", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=101.0,
    )
    home = _view(
        _el("button", "プレゼント", 0.80, 0.18, 0.15, 0.05),
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "活動費", 0.05, 0.72, 0.15, 0.05),
        _el("button", "コミュ", 0.05, 0.90, 0.15, 0.06),
        _el("button", "アイドル", 0.24, 0.90, 0.15, 0.06),
        _el("button", "ホーム", 0.43, 0.90, 0.15, 0.06),
        _el("button", "コンテスト", 0.62, 0.90, 0.16, 0.06),
        _el("button", "ガシャ", 0.82, 0.90, 0.14, 0.06),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=102.0,
    )

    # 1. mode=finish inspects Memory A (ステージ/プロデュース) + taps `次へ` + `完了` -> Home cleanly.
    run_finish = FakeMemoryRun([run21_detail, run21_detail, run21_detail, done, home], args={"mode": "finish"})
    summary = asyncio.run(memory_finish.produce_memory(run_finish))
    assert "Home verified" in summary
    assert [lbl for lbl, _, _ in run_finish.taps] == ["ステージ", "プロデュース", "次へ", "完了"]

    # 2. mode=reroll inspects Memory A + opens `再生成` without false-positive GuardBlocked on `メモリー変換`.
    comp = _view(
        _el("button", "再生成前", 0.12, 0.46, 0.36, 0.04, state="secondary"),
        _el("button", "再生成後", 0.52, 0.46, 0.36, 0.04, state="selected"),
        _el("text", "獲得可能スキルカード", 0.06, 0.52, 0.33, 0.02),
        _el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        _el("button", "決定", 0.34, 0.88, 0.33, 0.06, state="primary"),
        ts=102.0,
    )
    run_reroll = FakeMemoryRun(
        [run21_detail, run21_detail, run21_detail, free_modal_safe(), comp],
        args={"mode": "reroll"},
    )
    res_reroll = asyncio.run(memory_finish.produce_memory(run_reroll))
    assert "paused on 再生成前/再生成後 choice screen" in res_reroll
    assert [lbl for lbl, _, _ in run_reroll.taps] == ["ステージ", "プロデュース", "再生成", "再生成する"]
