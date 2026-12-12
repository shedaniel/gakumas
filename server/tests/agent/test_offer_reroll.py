"""Skill-card offer reroll: screen count, decision wiring, free-reroll guard gate, live tap flow."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from gk.agent import produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View
from gk.exam import produce_pick

from test_produce import FakeProduceRun, _el, _view


def _offer_scene(*, extra: tuple[El, ...] = (), reroll_state: str = "secondary", names=("国民的アイドル+", "魅惑の視線+", "アピールの基本"), ts=100.0):
    return _view(
        _el("button", "獲得ガイド", 0.746, 0.326, 0.176, 0.031, state="dim"),
        _el("button", "カード除去", 0.07, 0.839, 0.154, 0.036, state="secondary"),
        _el("text", "あと1回", 0.11, 0.80, 0.12, 0.025),
        _el("dialog", "スキルカード獲得", 0.1, 0.08),
        _el("button", names[0], 0.05, 0.45, 0.28, 0.10),
        _el("button", names[1], 0.36, 0.45, 0.28, 0.10),
        _el("button", names[2], 0.67, 0.45, 0.28, 0.10),
        _el("button", "スキップ", 0.20, 0.90, 0.25, 0.04),
        _el("button", "再抽選", 0.772, 0.839, 0.154, 0.036, state=reroll_state),
        *extra,
        ts=ts,
    )


def _fake_decide(action: str, calls: list):
    def fake(cfg, offers, **kw):
        calls.append(kw)
        ranked = [
            {"candidate": None, "mean_score": 100.0, "delta_vs_base": 0.0, "win_rate_vs_base": 0.5, "se": 0.0},
            {"candidate": offers[0], "mean_score": 101.0, "delta_vs_base": 1.0, "win_rate_vs_base": 0.5, "se": 1.0},
        ]
        return {
            "action": action, "pick": offers[0] if action == "take" else None, "best_delta": 1.0,
            "ev_reroll": 9.0, "reserve_cost": 0.0, "threshold": 0.5, "rerolls_left": kw["rerolls_left"],
            "pool_size": 24, "reason": "test", "ranked": ranked,
        }
    return fake


def test_rerolls_left_read_next_to_the_reroll_button_only():
    # `あと1回` on the left belongs to カード除去, so the count is unreadable -> None
    cp = produce.parse_card_offers(_offer_scene())
    assert cp.reroll_el is not None and cp.rerolls_left is None
    cp2 = produce.parse_card_offers(_offer_scene(extra=(_el("text", "あと2回", 0.78, 0.80, 0.12, 0.025),)))
    assert cp2.rerolls_left == 2 and cp2.to_dict()["rerolls_left"] == 2
    assert produce.parse_card_offers(_offer_scene(reroll_state="dim")).rerolls_left == 0


def test_scout_plans_a_guarded_reroll_when_the_decision_says_reroll(monkeypatch):
    calls: list = []
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("reroll", calls))
    st = produce.ProduceState(run_id="t-rr", plan="センス")
    rep = produce.scout_scene(_offer_scene(), st, deals=4)
    assert rep["recommendation"]["action"] == "reroll_offer"
    assert rep["recommendation"]["pick"] is None
    assert rep["planned_tap"]["label"] == "再抽選" and rep["planned_tap"]["card_reroll"] is True
    assert calls[0]["rerolls_left"] == 1 and calls[0]["rerolled_this_page"] == 0  # unreadable count -> run budget 1


def test_take_decision_keeps_normal_pick_and_reports_reroll_value(monkeypatch):
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("take", []))
    rep = produce.scout_scene(_offer_scene(), produce.ProduceState(run_id="t", plan="センス"), deals=4)
    assert rep["recommendation"]["pick"] == "国民的アイドル+"
    assert rep["recommendation"]["reroll"]["action"] == "take"
    assert rep["planned_tap"]["label"] == "国民的アイドル+"


@pytest.mark.parametrize(
    "scene_kw,state_kw,env",
    [
        ({"extra": (_el("text", "ジュエル 50", 0.5, 0.60),)}, {}, None),      # currency cue: never reroll
        ({"extra": (_el("dialog", "再抽選しますか", 0.1, 0.3, 0.8, 0.3),)}, {}, None),
        ({"reroll_state": "dim"}, {}, None),                                   # button dimmed: 0 left
        ({}, {"offer_rerolls_page": 1}, None),                                 # per-page cap
        ({}, {"offer_rerolls_used": 1}, None),                                 # unreadable count, budget spent
        ({}, {}, "0"),                                                          # GK_OFFER_REROLL=0
    ],
)
def test_no_pool_valuation_or_reroll_when_not_allowed(monkeypatch, scene_kw, state_kw, env):
    calls: list = []
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("reroll", calls))
    if env is not None:
        monkeypatch.setenv("GK_OFFER_REROLL", env)
    st = produce.ProduceState(run_id="t", plan="センス", **state_kw)
    rep = produce.scout_scene(_offer_scene(**scene_kw), st, deals=4)
    assert calls == []
    assert rep["recommendation"].get("action") != "reroll_offer"
    assert (rep["planned_tap"] or {}).get("label") != "再抽選"


def test_guarded_tap_reroll_gate_blocks_cost_cues_and_audits():
    guard = ProduceGuard()
    r = FakeProduceRun([_offer_scene()])
    ok = _offer_scene()
    asyncio.run(produce.guarded_tap(r, guard, ok, next(e for e in ok.elements if e.text == "再抽選"), "reroll", dry_run=True, card_reroll=True))
    assert guard.audit_log[-1]["decision"] == "allow"
    bad = _offer_scene(extra=(_el("text", "50 ジュエル", 0.5, 0.60),))
    with pytest.raises(GuardBlocked):
        asyncio.run(produce.guarded_tap(r, guard, bad, next(e for e in bad.elements if e.text == "再抽選"), "reroll", dry_run=True, card_reroll=True))
    assert guard.audit_log[-1]["decision"] == "block"


def test_real_rust_decision_runs_end_to_end():
    st = produce.ProduceState(run_id="t-real", plan="センス")
    rep = produce.scout_scene(_offer_scene(extra=(_el("text", "あと2回", 0.78, 0.80, 0.12, 0.025),)), st, deals=4)
    rr = rep["recommendation"]["reroll"] if rep["recommendation"].get("action") != "reroll_offer" else rep["recommendation"]["reroll"]
    assert rr["rerolls_left"] == 2 and rr["pool_size"] >= 3
    assert rr["action"] in ("take", "skip", "reroll")


def test_live_play_taps_reroll_once_then_picks_from_the_new_offers(tmp_path: Path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("reroll", calls))
    screens = [
        _offer_scene(ts=10.0),
        _offer_scene(ts=11.0, names=("魅惑の視線+", "国民的アイドル+", "アピールの基本")),
        _view(
            _el("text", "プロデュース完了", 0.2, 0.10),
            _el("text", "最終評価 SS", 0.2, 0.30),
            _el("text", "総合評価 21500", 0.2, 0.40),
            _el("button", "完了", 0.35, 0.86),
            ts=13.0,
        ),
    ]
    r = FakeProduceRun(screens, args={"dry_run": "0", "deals": "4", "max_steps": "8"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    labels = [t[0] for t in r.taps]
    assert labels[0] == "再抽選"
    assert labels.count("再抽選") == 1  # per-page cap: the second page never rerolls
    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert any(a["label"] == "再抽選" and a["decision"] == "allow" for a in saved["guard_audit"])
    assert len(calls) == 1


def _reroll_dialog(*extra, ts=11.0):
    return _view(
        _el("button", "スキルカード再抽選確認", .1, .2, .8, .06),
        _el("button", "X キャンセル", .12, .88, .34, .06, state="secondary"),
        _el("button", "再抽選する", .54, .88, .34, .06, state="primary"),
        _el("text", "31/36", .4, .03, .2, .04),
        _el("text", "70", .4, .08, .2, .04),
        *extra, ts=ts,
    )


@pytest.mark.parametrize("count,extra,expected", [
    (5, ("あと5回",), "再抽選する"),
    (5, ("あと4回",), "X キャンセル"),
    (None, ("あと5回",), "X キャンセル"),
    (5, ("あと5回", "50ジュエル"), None),
    (5, ("あと5回", "獲得可能スキルカード"), "X キャンセル"),
    (5, (), "X キャンセル"),
])
def test_reroll_confirmation_needs_two_matching_counts(count, extra, expected):
    st = produce.ProduceState(run_id="rr", pending_reroll=(10.0, count), offer_rerolls_page=1)
    frame = _reroll_dialog(*[_el("text", text, .4, .5) for text in extra])
    report = produce.scout_scene(frame, st)
    if expected is None:
        assert report["screen"] == "danger" and report["planned_tap"] is None
        return
    assert report["screen"] == "card_pick"
    assert report["planned_tap"]["label"] == expected
    assert st.pending_reroll is None
    assert produce.scout_scene(frame, st)["planned_tap"] is None


def test_reroll_token_never_survives_stale_or_intervening_scene():
    for ts in (9., 10., 26.):
        st = produce.ProduceState(run_id="rr", pending_reroll=(10., 5))
        assert produce.scout_scene(_reroll_dialog(_el("text", "あと5回", .4, .5), ts=ts), st)["planned_tap"] is None
    st = produce.ProduceState(run_id="rr", pending_reroll=(10., 5))
    produce.scout_scene(_view(_el("text", "NOW LOADING", .3, .5), ts=10.5), st)
    assert produce.scout_scene(_reroll_dialog(_el("text", "あと5回", .4, .5)), st)["planned_tap"] is None


def test_guarded_reroll_confirmation_checks_modal_then_caps_page(tmp_path, monkeypatch):
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("reroll", []))
    left = _el("text", "あと5回", .78, .8, .12, .025)
    frames = [_offer_scene(extra=(left,), ts=10.), _reroll_dialog(left), _offer_scene(extra=(left,), ts=12.)]
    r = FakeProduceRun(frames, args={"dry_run": "0", "max_steps": "3", "deals": "4"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    assert [t[0] for t in r.taps[:2]] == ["再抽選", "再抽選する"]
    assert len(r.taps) == 3 and "再抽選" not in r.taps[2][0]
    log = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text())
    assert log["guard_audit"][1]["label"] == "再抽選する"
