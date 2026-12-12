"""Interruptions must never authorize a repeated, ambiguous or redirected action."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import produce as p, road, shop_resume
from gk.agent.actions import Failed
from gk.config import CONFIG
from test_produce import FakeProduceRun, _el, _view


def capture(name):
    path = CONFIG.data / "produce/reviews" / f"20261212-reopen-{name}.json"
    if not path.is_file():
        pytest.skip(f"requires {name} capture")
    return path


def test_multiple_transient_losses_then_a_stale_dialog(monkeypatch):
    """One controller, several dropped marker reads, exactly two verified follow-up actions."""
    hits = []
    frames = []
    current = {}

    async def frame():
        return frames.pop(0) if frames else current["frame"]

    run = SimpleNamespace(frame=frame, service=SimpleNamespace(reader=lambda f: current["payload"]),
                          poke=lambda *pt: asyncio.sleep(0, result=hits.append(pt)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))

    async def check():
        for name, meant in (("w7t3", "ステップの基本+"), ("w7t6", "発勝負")):
            path = capture(name)
            payload = json.loads(path.read_text())["payload"]
            view = shop_resume.scene(path)
            saved = cv2.imread(str(path.with_suffix(".jpg")))
            x = next(e.centre[0] for e in view.elements if e.text == "SELECT") * saved.shape[1]
            current.update(payload=payload, frame=saved)
            # An unreadable capture twice on each turn, then the actual selected frame.
            frames.extend([saved * 0, saved * 0])
            before = len(hits)
            await road._confirm_lift(run, x, meant)
            assert not frames and len(hits) == before + 1
        current["payload"]["elements"].append({"kind": "dialog", "text": "確認", "box": view.elements[0].box})
        frames.extend([saved * 0] * 4)
        with pytest.raises(Failed):
            await road._confirm_lift(run, x, meant)
        assert len(hits) == 2
    asyncio.run(check())


def test_w5_misclassified_spending_body_never_becomes_another_preview():
    view = shop_resume.scene(capture("w5_delete_modal"))
    state = p.ProduceState("w5", dry_run=False, p_points=330)
    state.pending_delete = ("ステージングの基本", "modal", view.ts - 1)
    run = FakeProduceRun([])
    report = asyncio.run(p._scout_live_scene(run, view, state, 4, p.ProduceGuard()))
    assert report["planned_tap"] is None and report["recommendation"]["action"] == "stop_unverified_delete"
    assert not state.pending_delete and state.p_points == 330 and not run.taps


def test_body_does_not_inherit_a_card_title_from_a_background_tile():
    view = shop_resume.scene(capture("w5_delete_modal"))
    target = "ステージングの基本"
    st = p.ProduceState("w5", p_points=330, deck=[target, "眠気"])
    prompt = next(e for e in view.elements if "カードを削除" in e.text)
    receipt = next(e for e in view.elements if e.text == "→")
    confirm = next(e for e in view.elements if e.kind == "button" and e.state == "primary")
    # Simulate an independent, unambiguous modal classification. The original
    # frame lacks this evidence and cannot authorize deletion (previous test).
    confirm.text = "削除"
    view.elements.append(_el("dialog", "スキルカード削除確認", prompt.box[0], prompt.box[1], prompt.box[2],
                             confirm.box[1] - prompt.box[1]))
    assert p._verified_delete_receipt(view, target, st, confirm.text) == 100
    for text, replacement in ((target, "不明"), (target, target + "+"), ("230", "200"), ("→", ""),
                              ("330", "331"), ("230", "")):
        bad = deepcopy(view)
        elem = next(e for e in bad.all("text") if e.text == text and e.centre[1] > prompt.centre[1])
        elem.text = replacement
        assert p._verified_delete_receipt(bad, target, st, confirm.text) is None
    assert receipt.text == "→" and st.p_points == 330


@pytest.mark.parametrize("name", ["", "未知", "ステップの基本+", "ステージングの基本"])
def test_missing_or_wrong_confirmation_does_not_authorize_repeated_spending(name):
    target = "ステップの基本"
    state = p.ProduceState("delete", dry_run=False, deck=[target, target, "眠気"], p_points=350)
    state.pending_delete = (target, "modal", 1)
    view = _view(_el("dialog", "スキルカード削除確認", .05, .3, .9, .45),
                 _el("tile", target), _el("text", name, .2, .42),
                 _el("text", "相談 所持Pポイント 350", .2, .58),
                 _el("button", "キャンセル", .12, .8, state="secondary"),
                 _el("button", "削除", .52, .8, state="primary"), ts=2)
    for next_name in (name, target):
        view.all("text")[0].text = next_name
        view.ts += 1
        report = asyncio.run(p._scout_live_scene(FakeProduceRun([]), view, state, 4, p.ProduceGuard()))
        assert report["recommendation"]["action"] == "stop_unverified_delete"
        assert not report["planned_tap"] and not state.pending_delete
    assert state.deck.count(target) == 2 and not state.consult_delete_count and state.p_points == 350


def test_pending_deletion_cannot_redirect_to_a_different_dialog():
    state = p.ProduceState("delete", dry_run=False, deck=["ステップの基本", "眠気"], p_points=350)
    state.pending_delete = (state.deck[0], "modal", 1)
    view = _view(_el("dialog", "休み確認"), _el("button", "休む", state="primary"), ts=2)
    report = asyncio.run(p._scout_live_scene(FakeProduceRun([]), view, state, 4, p.ProduceGuard()))
    assert not report["planned_tap"] and not state.pending_delete
    assert report["recommendation"]["action"] == "stop_unverified_delete"
