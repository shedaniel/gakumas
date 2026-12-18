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
    second = produce.scout_scene(frame, st)
    assert second["recommendation"]["action"] == "cancel_reroll"
    assert second["planned_tap"]["label"] == "X キャンセル"


def test_reroll_token_never_survives_stale_or_intervening_scene():
    for ts in (9., 10., 26.):
        st = produce.ProduceState(run_id="rr", pending_reroll=(10., 5))
        rep = produce.scout_scene(_reroll_dialog(_el("text", "あと5回", .4, .5), ts=ts), st)
        assert rep["recommendation"]["action"] == "cancel_reroll"
        assert rep["planned_tap"]["label"] == "X キャンセル"
    st = produce.ProduceState(run_id="rr", pending_reroll=(10., 5))
    produce.scout_scene(_view(_el("text", "NOW LOADING", .3, .5), ts=10.5), st)
    rep_after = produce.scout_scene(_reroll_dialog(_el("text", "あと5回", .4, .5)), st)
    assert rep_after["recommendation"]["action"] == "cancel_reroll"
    assert rep_after["planned_tap"]["label"] == "X キャンセル"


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


def test_post_tap_ts_uses_tap_clock_only_when_same_domain():
    assert produce._post_tap_ts(1797507609.34, 1797507636.34) == pytest.approx(1797507636.34)
    assert produce._post_tap_ts(10.0, 35.0) == pytest.approx(35.0)
    assert produce._post_tap_ts(10.0, 0.0) == pytest.approx(10.0)
    assert produce._post_tap_ts(10.0, 1797507636.34) == pytest.approx(10.0)
    assert produce._post_tap_ts(100.0, 98.0) == pytest.approx(100.0)


@pytest.mark.parametrize(
    "offer_ts,tap_ts,dialog_ts,next_ts,mismatched_wall",
    [
        (1797507609.34, 1797507636.34, 1797507637.97, 1797507640.0, False),
        (10.0, 35.0, 36.6, 38.0, False),
        (10.0, 1797507636.34, 11.0, 12.0, True),
    ],
)
def test_slow_decide_uses_tap_ts_so_confirm_reroll_does_not_expire(
    tmp_path: Path, monkeypatch, offer_ts: float, tap_ts: float, dialog_ts: float, next_ts: float, mismatched_wall: bool,
):
    from gk.agent import actions

    calls: list = []
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("reroll", calls))
    left = _el("text", "あと5回", 0.78, 0.8, 0.12, 0.025)
    dialog = _view(
        _el("button", "スキルカード再抽選確認", 0.037, 0.494, 0.767, 0.049, state="dim"),
        _el("button", "× キャンセル", 0.126, 0.875, 0.356, 0.063, state="secondary"),
        _el("button", "再抽選する", 0.522, 0.877, 0.352, 0.058, state="primary"),
        _el("text", "31/36", 0.411, 0.063, 0.187, 0.028),
        _el("text", "110", 0.511, 0.095, 0.098, 0.030),
        _el("text", "プロデュース中にあと5回", 0.415, 0.695, 0.385, 0.018),
        ts=dialog_ts,
    )
    frames = [
        _offer_scene(extra=(left,), ts=offer_ts),
        dialog,
        _offer_scene(extra=(left,), names=("魅惑の視線+", "国民的アイドル+", "アピールの基本"), ts=next_ts),
    ]

    class SlowSimRun(FakeProduceRun):
        def __init__(self, views, **kw):
            super().__init__(views, **kw)
            self.tapped_at = offer_ts - actions.SETTLE_AFTER_TAP

        async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
            v = await super().scene(want, what, timeout)
            if not mismatched_wall:
                assert v.ts >= self.tapped_at + actions.SETTLE_AFTER_TAP
            assert want(v)
            return v

        async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
            if produce._clean(el.text) == "再抽選":
                self.tapped_at = tap_ts
            elif mismatched_wall:
                self.tapped_at = tap_ts
            else:
                self.tapped_at = self.views[min(self.idx - 1, len(self.views) - 1)].ts + 0.05
            await super().tap(el, why, point)

    r = SlowSimRun(frames, args={"dry_run": "0", "max_steps": "3", "deals": "4"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    assert [t[0] for t in r.taps[:2]] == ["再抽選", "再抽選する"]
    assert len(r.taps) == 3 and "再抽選" not in r.taps[2][0]
    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert all((h.get("recommendation") or {}).get("action") != "wait_reroll" for h in saved["history"])
    assert saved["guard_audit"][1]["label"] == "再抽選する"


def _interrupted_reroll_state(
    run_id: str = "20261217-113652-test",
    *,
    week: int = 1,
    offer_rerolls_used: int = 1,
    offer_rerolls_page: int = 1,
    tail_events: list[dict] | None = None,
) -> produce.ProduceState:
    history = (
        list(tail_events)
        if tail_events is not None
        else [
            {
                "ts": 1797507636.27,
                "step": 63,
                "screen": "card_pick",
                "week": week,
                "dry_run": False,
                "recommendation": {"pick": None, "action": "reroll_offer"},
                "planned_tap": {"label": "再抽選", "point": [0.85, 0.86], "card_reroll": True},
            },
            {
                "ts": 1797507639.14,
                "step": 64,
                "screen": "card_pick",
                "week": week,
                "dry_run": False,
                "recommendation": {"action": "wait_reroll", "reason": "no fresh reroll request"},
                "planned_tap": None,
            },
        ]
    )
    return produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=week,
        p_points=110,
        stamina=36,
        max_stamina=36,
        stats={"vo": 195, "da": 203, "vi": 305},
        campaign_origin=run_id,
        offer_rerolls_used=offer_rerolls_used,
        offer_rerolls_page=offer_rerolls_page,
        history=history,
    )


def _live_reroll_modal(ts: float = 200.0, *, cancel_state: str = "secondary", extra: tuple[El, ...] = ()) -> View:
    return _view(
        _el("button", "スキルカード再抽選確認", 0.037, 0.494, 0.767, 0.049, state="dim"),
        _el("button", "× キャンセル", 0.126, 0.875, 0.356, 0.063, state=cancel_state),
        _el("button", "再抽選する", 0.522, 0.877, 0.352, 0.058, state="primary"),
        _el("text", "31/36", 0.411, 0.063, 0.187, 0.028),
        _el("text", "110", 0.511, 0.095, 0.098, 0.030),
        _el("text", "プロデュース中にあと5回", 0.415, 0.695, 0.385, 0.018),
        *extra,
        ts=ts,
    )


def test_resume_campaign_cancels_interrupted_reroll_confirm_and_rolls_back_budget(tmp_path: Path, monkeypatch):
    ckpt = _interrupted_reroll_state()
    produce.save_run(tmp_path, ckpt)
    calls: list = []
    monkeypatch.setattr(produce_pick, "decide_card_offer", _fake_decide("take", calls))
    left = _el("text", "あと5回", 0.78, 0.80, 0.12, 0.025)
    modal1 = _live_reroll_modal(ts=200.0)
    modal2 = _live_reroll_modal(ts=201.0)
    offers = _offer_scene(extra=(left,), ts=202.0)

    base_args = {
        "idol": "葛城リーリヤ【Agitato】",
        "scenario": "初",
        "difficulty": "legend",
        "resume_campaign": ckpt.run_id,
        "deals": "4",
        "max_steps": "1",
    }
    dry_run = FakeProduceRun([modal1, modal2], args={**base_args, "dry_run": "1"}, data_dir=tmp_path)
    dry_out = asyncio.run(produce.produce_play(dry_run))
    assert dry_out == "dry_run: matching unverified reroll confirm, no cancellation sent"
    assert dry_run.taps == []
    assert len(list(produce.runs_dir(tmp_path).glob("*.json"))) == 1

    live_run = FakeProduceRun([modal1, modal2, offers], args={**base_args, "dry_run": "0"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(live_run))
    assert [t[0] for t in live_run.taps] == ["× キャンセル", "国民的アイドル+"]
    assert "再抽選する" not in [t[0] for t in live_run.taps]
    assert calls[0]["rerolls_left"] == 5 and calls[0]["rerolled_this_page"] == 0

    resumed_files = [p for p in produce.runs_dir(tmp_path).glob("*.json") if p.stem != ckpt.run_id]
    assert len(resumed_files) == 1
    saved = json.loads(resumed_files[0].read_text(encoding="utf-8"))
    assert saved["campaign_parent"] == ckpt.run_id
    assert saved["offer_rerolls_used"] == 0
    assert saved["offer_rerolls_page"] == 0
    assert saved["guard_audit"][0]["label"] == "× キャンセル"
    assert saved["guard_audit"][0]["decision"] == "allow"


@pytest.mark.parametrize(
    "case,state_kw,frames_fn",
    [
        (
            "already_confirmed_reroll",
            {
                "tail_events": [
                    {
                        "ts": 100.0,
                        "step": 63,
                        "screen": "card_pick",
                        "week": 1,
                        "dry_run": False,
                        "recommendation": {"action": "reroll_offer"},
                        "planned_tap": {"label": "再抽選"},
                    },
                    {
                        "ts": 101.0,
                        "step": 64,
                        "screen": "card_pick",
                        "week": 1,
                        "dry_run": False,
                        "recommendation": {"action": "confirm_reroll"},
                        "planned_tap": {"label": "再抽選する"},
                    },
                ]
            },
            lambda: [_live_reroll_modal(ts=200.0), _live_reroll_modal(ts=201.0)],
        ),
        (
            "wrong_week_reroll",
            {
                "week": 2,
                "tail_events": [
                    {
                        "ts": 100.0,
                        "step": 63,
                        "screen": "card_pick",
                        "week": 1,
                        "dry_run": False,
                        "recommendation": {"action": "reroll_offer"},
                        "planned_tap": {"label": "再抽選"},
                    },
                    {
                        "ts": 101.0,
                        "step": 64,
                        "screen": "card_pick",
                        "week": 1,
                        "dry_run": False,
                        "recommendation": {"action": "wait_reroll"},
                        "planned_tap": None,
                    },
                ],
            },
            lambda: [_live_reroll_modal(ts=200.0), _live_reroll_modal(ts=201.0)],
        ),
        (
            "second_frame_danger",
            {},
            lambda: [_live_reroll_modal(ts=200.0), _live_reroll_modal(ts=201.0, extra=(_el("text", "50ジュエル", 0.5, 0.6),))],
        ),
        (
            "second_frame_dim_cancel",
            {},
            lambda: [_live_reroll_modal(ts=200.0), _live_reroll_modal(ts=201.0, cancel_state="dim")],
        ),
        (
            "returned_still_reroll_confirm",
            {},
            lambda: [_live_reroll_modal(ts=200.0), _live_reroll_modal(ts=201.0), _live_reroll_modal(ts=202.0)],
        ),
    ],
)
def test_resume_campaign_rejects_unverified_reroll_confirm(tmp_path: Path, case: str, state_kw: dict, frames_fn):
    ckpt = _interrupted_reroll_state(**state_kw)
    produce.save_run(tmp_path, ckpt)
    frames = frames_fn()
    r = FakeProduceRun(
        frames,
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": ckpt.run_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(r))
    assert out.startswith("stopped safely:"), (case, out)
    if case != "returned_still_reroll_confirm":
        assert r.taps == []
    assert "再抽選する" not in [t[0] for t in r.taps]
    assert len(list(produce.runs_dir(tmp_path).glob("*.json"))) == 1


def test_replay_20261217_113652_reroll_confirm_recovery(tmp_path: Path, monkeypatch):
    from gk.agent import terminal
    from gk.config import CONFIG

    run_id = "20261217-113652-初-legend-葛城リーリヤ_Agitato_"
    src_run = CONFIG.data / "produce" / "runs" / f"{run_id}.json"
    src_ev = CONFIG.data / "produce" / "evidence" / run_id / "events.jsonl"
    if not src_run.is_file() or not src_ev.is_file():
        pytest.skip("requires local 20261217-113652 run archive")

    runs = produce.runs_dir(tmp_path)
    (runs / src_run.name).symlink_to(src_run.resolve())
    scenes = [
        produce._as_view(row["scene"])
        for row in (json.loads(ln) for ln in src_ev.read_text(encoding="utf-8").splitlines() if ln.strip())
        if row.get("event") == "scene"
    ]
    offer_view = scenes[-5]
    modal_1 = scenes[-2]
    modal_2 = scenes[-1]
    assert produce.inspect_produce_screen(offer_view).kind == "card_pick"
    assert "reroll_confirm" not in produce.inspect_produce_screen(offer_view).cues
    assert produce.inspect_produce_screen(modal_1).cues == ("reroll_confirm",)
    assert produce.inspect_produce_screen(modal_2).cues == ("reroll_confirm",)
    returned_offers = View(list(offer_view.elements), ts=modal_2.ts + 1.0)

    seen_eval: list[dict] = []

    def fake_evaluate(state, choices, deals):
        seen_eval.append({
            "offer_rerolls_used": state.offer_rerolls_used,
            "offer_rerolls_page": state.offer_rerolls_page,
            "choices": list(choices),
        })
        ranked = [
            {"index": i, "mean_grade": 12400.0 - i * 10.0, "delta_vs_base": -i * 10.0,
             "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.0}
            for i in range(len(choices))
        ]
        return {"choices": list(choices), "ranked": ranked, "best_index": 0}

    monkeypatch.setattr(terminal, "evaluate", fake_evaluate)
    r = FakeProduceRun(
        [modal_1, modal_2, returned_offers],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": run_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["× キャンセル", "軌道修正"]
    assert seen_eval and seen_eval[0]["offer_rerolls_used"] == 0 and seen_eval[0]["offer_rerolls_page"] == 0
    assert any(c.get("kind") == "reroll" for c in seen_eval[0]["choices"])
    resumed_files = [p for p in runs.glob("*.json") if p.stem != run_id]
    assert len(resumed_files) == 1
    saved = json.loads(resumed_files[0].read_text(encoding="utf-8"))
    assert saved["offer_rerolls_used"] == 0 and saved["offer_rerolls_page"] == 0
    assert saved["history"][0]["screen"] == "card_pick"
