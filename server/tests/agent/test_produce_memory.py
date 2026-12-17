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
