"""An unverified grid cannot redirect an evaluated shop purchase or deletion."""
from copy import deepcopy

import pytest

from gk.agent import produce
from test_produce import _el, _view


def state():
    return produce.ProduceState("new", idol="葛城リーリヤ【Agitato】", dry_run=False, campaign_origin="first",
                                deck=["眠気", "タイミングの基本", "楽観的+", "大声援+", "ステップの基本",
                                      "ステップの基本+", "思考の基本", "無自覚チャーム+"], p_points=420)


def grid(title=None):
    return _view(_el("button", "削除", .01, .02),
                 _el("button", "キャンセル", .12, .88, state="secondary"),
                 _el("button", "削除", .52, .88, state="primary" if title else "dim"),
                 _el("text", title or "スキルカードが選択されていません", .3, .14),
                 _el("tile", "タイミングの基本", .11, .35, .16, .09),
                 _el("tile", "楽観的", .31, .35, .16, .09),
                 _el("tile", "大声援", .52, .35, .16, .09),
                 _el("tile", "思考の基本", .72, .35, .16, .09))


def test_w13_missing_target_returns_to_shop_without_substituting(monkeypatch):
    st = state()
    st.consult_delete_request = {"kind": "delete", "target": "眠気", "price": 100, "delta_vs_base": 4105.81}
    monkeypatch.setattr(produce.produce_pick, "rank_deletions", lambda *a, **kw: pytest.fail("repriced partial grid"))
    before = deepcopy(st.deck)
    view = grid()
    result = produce.scout_scene(view, st)
    assert result["recommendation"]["action"] == "cancel_delete"
    assert result["planned_tap"]["point"] == list(view.find("キャンセル").centre)
    assert result["planned_tap"]["missing_delete_target"]
    assert "delete" not in result["recommendation"]
    assert st.deck == before and st.p_points == 420
    assert "consult_delete_request" not in st.to_dict()
    view.elements.append(_el("tile", "眠気", .11, .5, .16, .09))
    chosen = produce.scout_scene(view, st)
    assert chosen["recommendation"]["delete"] == "眠気"
    assert chosen["planned_tap"]["point"] == list(view.elements[-1].centre)
    assert not produce.scout_scene(grid("タイミングの基本"), st)["planned_tap"]
    assert produce.scout_scene(grid("眠気"), st)["recommendation"]["action"] == "confirm_delete"


def test_no_downgrade_when_grid_omits_upgrade_badges(monkeypatch):
    st = state()
    def rank(cfg, offers, **kw):
        assert cfg["deck"] == st.deck and "楽観的" not in offers and "大声援" not in offers
        return [produce.produce_pick.PickEval(None, 0, 0, .5, 0)]
    monkeypatch.setattr(produce.produce_pick, "rank_deletions", rank)
    assert produce.scout_scene(grid(), st)["recommendation"]["action"] == "cancel_delete"
    st.consult_delete_request = {"target": "楽観的+", "delta_vs_base": 10, "price": 100}
    view = grid()
    assert produce.scout_scene(view, st)["recommendation"]["action"] == "cancel_delete"
    view.elements.append(_el("badge", "", *view.find("楽観的", ("tile",)).box))
    assert produce.scout_scene(view, st)["recommendation"]["delete"] == "楽観的+"


def test_unowned_exchange_modal_cannot_confirm_in_live_campaign():
    modal = _view(_el("dialog", "交換確認", .03, .46, .92, .44),
                  _el("button", "交換確認", .03, .46, .76, .05, state="dim"),
                  _el("text", "Pポイントを使用して交換しますか？", .06, .54, .56, .03),
                  _el("button", "キャンセル", .12, .87, .35, .06, state="secondary"),
                  _el("button", "交換", .51, .87, .35, .06, state="primary"))
    st = state()
    assert produce.scout_scene(modal, st)["planned_tap"] is None
    st.consult_selected_target = dict(item_kind="buy_card", target="大声援+", price=100)
    assert produce.scout_scene(modal, st)["planned_tap"] is None
