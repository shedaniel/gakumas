"""Conditional forecasts through PyO3 and the read-only Produce controller."""
import json

import pytest

from gk.agent import produce
from gk.agent.scene import El, View
from gk.exam import produce_pick


@pytest.fixture
def state(monkeypatch):
    # Exercise both bindings quickly without requiring a trained policy file.
    monkeypatch.setenv("GK_DISTILL_POLICY", "none")
    monkeypatch.setenv("GK_RUST_WORKERS", "1")
    return produce.ProduceState(
        run_id="offline", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", week=17,
        stats={"vo": 1361, "da": 775, "vi": 1737},
        deck=["アピールの基本", "ポーズの基本", "深呼吸", "ファンサ", "軽い足取り",
              "ハイタッチ", "バズワード", "国民的アイドル"] * 2,
        midterm_result={"midterm_score": 36833, "midterm_rank": 1},
    )


def test_live_card_rows_do_not_change_recommendation(state):
    view = View([
        El("dialog", (.1, .08, .3, .05), "スキルカード獲得"),
        El("button", (.05, .45, .28, .10), "国民的アイドル+"),
        El("button", (.36, .45, .28, .10), "スタンドプレー"),
        El("button", (.20, .84, .3, .05), "スキップ"),
    ], 100.)
    report = produce.scout_scene(view, state, deals=16)
    assert report["screen"] == "card_pick"
    rows = report["recommendation"]["ranked"]
    assert len(rows) == 3
    for row in rows:
        f = row.pop("produce_forecast")
        assert 8 <= f["n"] <= 16
        assert 0 < f["low"] <= f["mean"] <= f["high"]
        assert f["p10"] <= f["p90"]
    state.midterm_result = None
    control = produce.scout_scene(view, state, deals=16)
    assert report["recommendation"] == control["recommendation"]
    assert report["planned_tap"] == control["planned_tap"]


def test_stage_requirements_and_reroll(state):
    cfg = state.to_state_cfg()
    assert "forecast" in cfg
    assert "forecast" not in state.to_state_cfg(lesson_week=18)
    assert "forecast" not in produce.ProduceState.from_dict({**state.to_dict(), "week": 10}).to_state_cfg()
    state.stats.pop("vi")
    assert "forecast" not in state.to_state_cfg()
    for updates in ({"forecast": None}, {"forecast": {}}, {"forecast": {"midterm_score": -1, "midterm_rank": 1}},
                    {"exam_kind": "midterm"}, {"forecast": {"midterm_score": "?", "midterm_rank": 1}}):
        rows = produce_pick.rank_upgrades({**cfg, **updates}, ["アピールの基本"], deals=8)
        assert rows and not produce_pick.forecast_fields(rows[0])
    tiny = produce_pick.rank_upgrades(cfg, ["アピールの基本"], deals=1)
    assert not produce_pick.forecast_fields(tiny[0])
    result = produce_pick.decide_card_offer(cfg, ["スタンドプレー"], deals=16, rerolls_left=0)
    for row in result["ranked"]:
        ev = produce_pick.pick_row(row)
        assert produce._pick_eval_dict(ev)["produce_forecast"] == row["produce_forecast"]


def test_forecast_tuple_compatibility_and_conditions(state):
    cfg = state.to_state_cfg()
    for ranker, names, size in (
        (produce_pick.rank_upgrades, ["アピールの基本"], 5),
        (produce_pick.rank_deletions, ["アピールの基本"], 5),
        (produce_pick.rank_drink_picks, ["アイスコーヒー"], 8),
    ):
        rows = ranker(cfg, names, deals=16)
        assert rows == ranker(dict(cfg, forecast=None), names, deals=16)
        assert rows and all(len(r) == size for r in rows)
        for row in rows:
            encoded = produce._drink_eval_dict(row) if size == 8 else produce._pick_eval_dict(row)
            assert json.loads(json.dumps(encoded))["produce_forecast"]["n"] >= 8

    def grade(stage):
        row, = produce_pick.rank_upgrades(stage, ["アピールの基本"], deals=8)
        return row.produce_forecast["mean"]

    base = grade(cfg)
    earlier = dict(cfg, forecast={"midterm_rank": 1, "midterm_score": 10000})
    assert base - grade(earlier) == 2454 - 1100
    state.stats["da"] += 500
    assert grade(state.to_state_cfg()) > base
    state.stats["da"] -= 500
    state.week = 14
    assert grade(state.to_state_cfg()) > base


def test_customs_skip_pairs_and_legacy_tuple(state):
    cfg = state.to_state_cfg()
    variants = [("パラメータ+", ["パラメータ+24"])]
    ranked = produce_pick.rank_customs(cfg, "ファンサ", variants, deals=8)
    assert ranked == produce_pick.rank_customs(dict(cfg, forecast=None), "ファンサ", variants, deals=8)
    assert {r.candidate for r in ranked} == {None, "パラメータ+"}
    for row in ranked:
        assert produce._pick_eval_dict(row)["produce_forecast"]["n"] == 8
    plain = produce_pick.pick_row(("old", 1, 2, .5, 1))
    assert len(plain) == 5 and "produce_forecast" not in produce._pick_eval_dict(plain)
