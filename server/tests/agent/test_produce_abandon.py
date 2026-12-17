"""Unit tests for the opt-in guarded `produce-abandon` procedure and safety invariants."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from gk.agent import actions, produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard, check_tap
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


def _home_view(*, active: bool = False, ts: float = 100.0) -> View:
    els = [
        _el("button", "プレゼント", 0.80, 0.18, 0.15, 0.05),
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "活動費", 0.05, 0.72, 0.15, 0.05),
        _el("button", "コミュ", 0.05, 0.90, 0.15, 0.06),
        _el("button", "アイドル", 0.24, 0.90, 0.15, 0.06),
        _el("button", "ホーム", 0.43, 0.90, 0.15, 0.06),
        _el("button", "コンテスト", 0.62, 0.90, 0.16, 0.06),
        _el("button", "ガシャ", 0.82, 0.90, 0.14, 0.06),
    ]
    if active:
        els.append(_el("button", "プロデュース中", 0.35, 0.76, 0.30, 0.08, state="primary"))
        els.append(_el("text", "12週目", 0.40, 0.72, 0.20, 0.03))
    else:
        els.append(_el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"))
    return View(els, ts=ts)


class FakeAbandonRun:
    def __init__(self, views: list[View], *, args: dict[str, str] | None = None, home_view: View | None = None):
        self.views = list(views)
        self.idx = 0
        self.args = dict(args or {})
        self.taps: list[tuple[str, str]] = []
        self.steps: list[tuple[str, str]] = []
        self.home_calls = 0
        self._home_view = home_view or _home_view(active=False, ts=999.0)
        self.service = SimpleNamespace(cfg=None)

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        v = self.views[min(self.idx, len(self.views) - 1)]
        if self.idx < len(self.views) - 1:
            self.idx += 1
        return v

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append((kind, text))

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        self.taps.append((el.text, why))

    async def home(self) -> View:
        self.home_calls += 1
        return self._home_view


@pytest.mark.parametrize("args", [{}, {"confirm": "0"}, {"confirm": "true"}, {"confirm": ""}])
def test_produce_abandon_requires_explicit_confirm_1(args):
    run = FakeAbandonRun([_home_view(active=True)], args=args)
    with pytest.raises(actions.Failed, match="confirm=1"):
        asyncio.run(produce.produce_abandon(run))
    assert run.taps == []
    assert run.home_calls == 0


def test_produce_abandon_from_home_via_resume_modal_and_confirm_dialog(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", _no_sleep)
    resume_modal = _view(
        _el("dialog", "プロデュース再開", 0.10, 0.25, 0.80, 0.05),
        _el("text", "進行中のプロデュースを再開しますか？", 0.12, 0.36, 0.76, 0.05),
        _el("button", "あきらめる", 0.12, 0.62, 0.34, 0.06, state="secondary"),
        _el("button", "再開する", 0.54, 0.62, 0.34, 0.06, state="primary"),
        ts=101.0,
    )
    confirm_modal = _view(
        _el("dialog", "あきらめる", 0.10, 0.25, 0.80, 0.05),
        _el("text", "進行中のプロデュースをあきらめますか？", 0.12, 0.36, 0.76, 0.05),
        _el("button", "キャンセル", 0.12, 0.62, 0.34, 0.06, state="secondary"),
        _el("button", "あきらめる", 0.54, 0.62, 0.34, 0.06, state="primary"),
        ts=102.0,
    )
    post_result = _view(
        _el("text", "プロデュース終了", 0.25, 0.20, 0.50, 0.06),
        _el("button", "次へ", 0.35, 0.82, 0.30, 0.06, state="primary"),
        ts=103.0,
    )
    run = FakeAbandonRun(
        [_home_view(active=True, ts=100.0), resume_modal, confirm_modal, post_result],
        args={"confirm": "1"},
        home_view=_home_view(active=False, ts=104.0),
    )
    msg = asyncio.run(produce.produce_abandon(run))
    assert "abandoned active produce" in msg
    assert [lbl for lbl, _ in run.taps] == ["プロデュース中", "あきらめる", "あきらめる"]
    assert run.home_calls == 1


def test_produce_abandon_menu_dialog_with_confirm_wording_not_mistaken_for_confirm(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", _no_sleep)
    in_produce = _view(
        _el("text", "中間まで 3週", 0.05, 0.05, 0.25, 0.04),
        _el("icon", "menu", 0.88, 0.04, 0.08, 0.05),
        ts=100.0,
    )
    # In-produce menu contains both あきらめる and 編成確認 — must NOT set confirmed_abandon yet.
    menu_dialog = _view(
        _el("dialog", "メニュー", 0.10, 0.15, 0.80, 0.05),
        _el("button", "編成確認", 0.15, 0.35, 0.30, 0.06, state="secondary"),
        _el("button", "プロデュースをあきらめる", 0.15, 0.55, 0.70, 0.06, state="secondary"),
        _el("button", "閉じる", 0.30, 0.80, 0.40, 0.06, state="secondary"),
        ts=101.0,
    )
    confirm_dialog = _view(
        _el("dialog", "あきらめる", 0.10, 0.25, 0.80, 0.05),
        _el("text", "プロデュースをあきらめますか？", 0.12, 0.38, 0.76, 0.05),
        _el("button", "キャンセル", 0.12, 0.62, 0.34, 0.06, state="secondary"),
        _el("button", "決定", 0.54, 0.62, 0.34, 0.06, state="primary"),
        ts=102.0,
    )
    assert produce._find_abandon_confirm_button(menu_dialog) is None
    run = FakeAbandonRun(
        [in_produce, menu_dialog, confirm_dialog, _home_view(active=False, ts=103.0)],
        args={"confirm": "1"},
    )
    msg = asyncio.run(produce.produce_abandon(run))
    assert "abandoned active produce" in msg
    assert [lbl for lbl, _ in run.taps] == ["menu", "プロデュースをあきらめる", "決定"]
    assert run.home_calls == 0


def test_produce_abandon_other_device_discard_confirm(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", _no_sleep)
    modal = _view(
        _el("text", "プロデュースデータの破棄", 0.08, 0.32, 0.55, 0.04),
        _el("text", "他の端末でプレイ中のプロデュースデータが存在します。プレイ中のプロデュースデータを破棄してプロデュースを開始しますか？", 0.08, 0.39, 0.84, 0.09),
        _el("button", "キャンセル", 0.12, 0.87, 0.36, 0.07, state="secondary"),
        _el("button", "開始する", 0.51, 0.87, 0.36, 0.07, state="primary"),
        ts=100.0,
    )
    scenario = _view(_el("text", "シナリオ選択", 0.10, 0.04, 0.30, 0.04), ts=101.0)
    run = FakeAbandonRun([modal, scenario], args={"confirm": "1"}, home_view=_home_view(active=False, ts=102.0))
    msg = asyncio.run(produce.produce_abandon(run))
    assert "abandoned active produce" in msg
    assert [lbl for lbl, _ in run.taps] == ["開始する"]
    assert run.home_calls == 1


@pytest.mark.parametrize(
    "danger_view",
    [
        _view(_el("text", "無償ジュエルを消費しますか？"), _el("button", "あきらめる", state="primary")),
        _view(_el("text", "AP回復"), _el("text", "APドリンクを使用して回復しますか？"), _el("button", "回復する", state="primary")),
        _view(_el("text", "プラチナガシャ"), _el("button", "10回引く", state="primary")),
        _view(_el("text", "ジュエルショップ"), _el("text", "¥1,200"), _el("button", "購入", state="primary")),
        _view(_el("text", "獲得量上昇アイテム"), _el("button", "使う", state="primary")),
        _view(_el("dialog", "メモリー削除"), _el("text", "メモリーを削除しますか？"), _el("button", "削除", state="primary")),
        _view(_el("dialog", "メモリー破棄"), _el("text", "選択したメモリー破棄を実行しますか？"), _el("button", "破棄する", state="primary")),
        _view(
            _el("dialog", "あきらめる"),
            _el("text", "プロデュースを中断し、メモリーを破棄しますか？"),
            _el("button", "キャンセル", state="secondary"),
            _el("button", "あきらめる", state="primary"),
        ),
        _view(_el("dialog", "サポートカード変換"), _el("text", "ピース変換しますか？"), _el("button", "変換", state="primary")),
        _view(
            _el("dialog", "あきらめる"),
            _el("text", "石を消費してプロデュースをあきらめますか？"),
            _el("button", "キャンセル", state="secondary"),
            _el("button", "あきらめる", state="primary"),
        ),
    ],
)
def test_produce_abandon_aborts_with_zero_taps_on_any_non_abandon_danger(danger_view):
    run = FakeAbandonRun([danger_view], args={"confirm": "1"})
    with pytest.raises(actions.Failed):
        asyncio.run(produce.produce_abandon(run))
    assert run.taps == []


def test_produce_play_guard_still_hard_blocks_abandon_labels():
    clean_menu = _view(
        _el("dialog", "メニュー", 0.10, 0.15, 0.80, 0.05),
        _el("button", "あきらめる", 0.15, 0.55, 0.70, 0.06, state="secondary"),
        _el("button", "プロデュース中断", 0.15, 0.65, 0.70, 0.06, state="secondary"),
    )
    guard = ProduceGuard(allow_cancel=True)
    for lbl in ("あきらめる", "プロデュースをあきらめる", "プロデュース中断"):
        with pytest.raises(GuardBlocked):
            check_tap(clean_menu, lbl, "mid-run abandon", allow_cancel=True)
        with pytest.raises(GuardBlocked):
            guard.check_tap(clean_menu, lbl, "mid-run abandon", allow_cancel=True)
