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
    first = produce.scout_scene(view, st)
    assert first["recommendation"]["action"] == "wait_delete"
    assert first["planned_tap"] is None
    result = produce.scout_scene(view, st)
    assert result["recommendation"]["action"] == "cancel_delete"
    assert result["recommendation"]["missing_target"] is True
    assert result["planned_tap"]["point"] == list(view.find("キャンセル").centre)
    assert result["planned_tap"]["missing_delete_target"]
    assert "delete" not in result["recommendation"]
    assert st.deck == before and st.p_points == 420
    assert "consult_delete_request" not in st.to_dict()
    view.elements.append(_el("tile", "眠気", .11, .5, .16, .09))
    chosen = produce.scout_scene(view, st)
    assert chosen["recommendation"]["delete"] == "眠気"
    assert chosen["planned_tap"]["point"] == list(view.elements[-1].centre)
    assert produce.scout_scene(grid("タイミングの基本"), st)["recommendation"]["action"] == "cancel_delete"
    assert produce.scout_scene(grid("眠気"), st)["recommendation"]["action"] == "confirm_delete"


def test_no_downgrade_when_grid_omits_upgrade_badges(monkeypatch):
    st = state()
    def rank(cfg, offers, **kw):
        assert cfg["deck"] == st.deck and "楽観的" not in offers and "大声援" not in offers
        return [produce.produce_pick.PickEval(None, 0, 0, .5, 0)]
    monkeypatch.setattr(produce.produce_pick, "rank_deletions", rank)
    assert produce.scout_scene(grid(), st)["recommendation"]["action"] == "cancel_delete"
    # Unique base-name tile (deck owns `楽観的+` only) may be previewed when its `+` badge is dropped,
    # while confirm strictly requires exact `楽観的+` on the top detail preview.
    st.consult_delete_request = {"target": "楽観的+", "delta_vs_base": 10, "price": 100}
    view = grid()
    sel = produce.scout_scene(view, st)
    assert sel["recommendation"]["action"] == "select_delete"
    assert sel["recommendation"]["delete"] == "楽観的+"
    assert produce.scout_scene(grid("楽観的"), st)["recommendation"]["action"] == "cancel_delete"
    assert produce.scout_scene(grid("楽観的+"), st)["recommendation"]["action"] == "confirm_delete"
    # Ambiguous base-name tile (deck owns BOTH `ステップの基本` and `ステップの基本+`) still refuses
    # to guess without a `+` badge, then selects once the badge is present.
    st.consult_delete_request = {"target": "ステップの基本+", "delta_vs_base": 10, "price": 100}
    ambiguous = grid()
    ambiguous.elements.append(_el("tile", "ステップの基本", .11, .5, .16, .09))
    assert produce.scout_scene(ambiguous, st)["recommendation"]["action"] == "wait_delete"
    assert produce.scout_scene(ambiguous, st)["recommendation"]["action"] == "cancel_delete"
    ambiguous.elements.append(_el("badge", "", *ambiguous.find("ステップの基本", ("tile",)).box))
    assert produce.scout_scene(ambiguous, st)["recommendation"]["delete"] == "ステップの基本+"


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


def test_forecast_uses_only_one_observed_priced_action_then_reprices(monkeypatch):
    from gk.agent import shop_target

    st = state()
    st.week = 13
    st.midterm_result = {"midterm_score": 36833, "midterm_rank": 1}
    tile = _el("tile", "静かな意志", .25, .39, .12, .12)
    shelf = [produce.OfferCandidate("静かな意志", tile.text, 1., tile.box, tile.centre, tile, 110)]
    tagged = shop_target.with_badges(_view(tile, _el("badge", "", *tile.box)), shelf)
    assert tagged[0].name == "静かな意志+" and shelf[0].name == "静かな意志"
    offer = {"kind": "buy_card", "target": "静かな意志+", "price": 110}
    report = {"recommended": offer, "advantage_over_hold": 5.5, "plans": [
        {"actions": [offer, dict(offer, target="覚醒+")], "price": 220, "paths": [{"delta": -20.}]}
    ]}
    monkeypatch.setattr(produce.produce_pick, "shop_forecast", lambda *a, **k: report)
    chosen, audit = shop_target.price(st, [], tagged, [], 10, produce._slot_key)
    assert len(chosen) == 1 and audit == report
    assert chosen[0]["target"] == "静かな意志+" and chosen[0]["price"] == 110 and chosen[0]["plan_cost"] == 220
    assert chosen[0]["point"] == list(tile.centre)
    assert not shop_target.price(st, [], shelf, [], 10, produce._slot_key)[0]
    report["recommended"] = None
    assert not shop_target.price(st, [], tagged, [], 10, produce._slot_key)[0]


def test_selected_upgrade_must_win_a_new_comparison_on_a_fresh_read(monkeypatch):
    from test_shop_journey import _shop, UPGRADE
    st = state()
    shop = _shop(UPGRADE, budget=220)
    tile = shop.find("ひと呼吸", ("tile",))
    tile.text = "静かな意志"
    shop.find("交換する").state = "primary"
    shop.find("Pポイントと交換するものを選んでください").text = "静かな意志+"
    parsed = produce.parse_consult_screen(shop)
    offer = next(c for c in parsed.cards if c.el is tile)
    st.consult_selected_target = {"kind": "buy_card", "target": offer.name, "price": offer.price,
                                  "slot": produce._slot_key(offer.point)}
    for method in ("rank_drink_picks", "rank_upgrades", "rank_deletions"):
        monkeypatch.setattr(produce.produce_pick, method, lambda *a, **k: [])
    monkeypatch.setattr(produce.produce_pick, "rank_card_picks", lambda *a, **kw: [])
    assert not produce.scout_scene(shop, st)["planned_tap"]
    shop.ts += 1
    assert not produce.scout_scene(shop, st)["planned_tap"]
    assert st.consult_selected_target["target"] == "静かな意志"
    def reprice(cfg, offers, **kw):
        assert "静かな意志+" in offers
        return [produce.produce_pick.PickEval("静かな意志+", 100, 10, .8, 1)]
    monkeypatch.setattr(produce.produce_pick, "rank_card_picks", reprice)
    shop.ts += 1
    result = produce.scout_scene(shop, st)
    assert result["recommendation"]["best"]["target"] == "静かな意志+"
    assert result["planned_tap"]["label"] == "交換する"
    assert result["parsed"]["reviewed_upgrade"]["price"] == offer.price


def test_real_w13_release_forecast_respects_budget_and_activation():
    import json
    from gk.config import CONFIG
    from gk.exam import _rust
    snap = next((CONFIG.data/"produce/runs").glob("20261212-162741-*Agitato*.json"), None)
    if not snap or not hasattr(_rust.load(), "produce_shop_forecast"):
        pytest.skip("requires W13 archive and built shop forecast")
    st = produce.ProduceState.from_dict(json.loads(snap.read_text()))
    shelf = [{"kind": "buy_card", "target": "静かな意志", "price": 110},
             {"kind": "buy_card", "target": "覚醒+", "price": 130},
             {"kind": "delete", "target": "タイミングの基本", "price": 100},
             {"kind": "delete", "target": "眠気", "price": 100}]
    for budget, ceiling in ((100, 19), (230, 20), (240, 21)):
        report = produce.produce_pick.shop_forecast(st.to_state_cfg(), budget, shelf, deals=16, workers=1)
        assert report["rare"] == 16 and report["threshold"] == 21
        assert report["reward_weeks"] == [14, 15, 16] and report["scheduled_ceiling"] == 19
        assert report["affordable_ceiling"] == ceiling
        if ceiling == 21:
            bundle, = [plan for plan in report["plans"] if len(plan["actions"]) == 2]
            assert [path["active"] for path in bundle["paths"]] == [False, False, False, True]
            assert all(plan["price"] <= budget for plan in report["plans"])
        else:
            assert not report["plans"]


def test_shop_target_price_fails_closed_when_forecast_has_no_plans(monkeypatch):
    from gk.agent import shop_target

    st = state()
    st.week = 13
    st.midterm_result = {"midterm_score": 36833, "midterm_rank": 1}
    tile = _el("tile", "静かな意志", .25, .39, .12, .12)
    shelf = [produce.OfferCandidate("静かな意志", tile.text, 1., tile.box, tile.centre, tile, 110)]
    ranked = [{"kind": "buy_card", "target": "静かな意志", "price": 110, "delta_vs_base": 50.0}]
    monkeypatch.setattr(produce.produce_pick, "shop_forecast", lambda *a, **k: {"plans": [], "recommended": None})
    chosen, audit = shop_target.price(st, ranked, shelf, [], 10, produce._slot_key)
    assert chosen == []
    assert audit == {"plans": [], "recommended": None}
