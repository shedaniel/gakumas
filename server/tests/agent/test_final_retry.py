"""The final-only retry budget is durable, independent of attempt outcome, and spent before input."""
import asyncio
import json
import time

import pytest

from gk.agent import final_retry as retry, produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El
from test_produce import FakeProduceRun, _el, _view


IDOL = "葛城リーリヤ【Agitato】"
TICKET = "再挑戦チケット×1"


def ranking(cost=retry.FREE, *extra, shift=0., failed=False):
    return _view(
        _el("text", "不合格" if failed else "合格", .05, .1),
        _el("text", "1st 紫雲清夏 384,400Pt", .08, .2),
        _el("text", "2nd 有村麻央 207,000Pt", .08, .3),
        _el("text", "葛城リーリヤ" if failed else "3rd 葛城リーリヤ 175,135Pt", .08, .75 if failed else .4),
        _el("button", "ログ", .71, .75 if failed else .4, state="dim"),
        _el("text", "3rd 篠澤広 174,000Pt" if failed else "4th 篠澤広 78,400Pt", .08, .5),
        _el("text", "5th 赤羽カオリ 56,626Pt", .08, .6),
        _el("button", "再挑戦", .08 + shift, .86, .19, .05, state="secondary"),
        _el("button", "次へ", .42, .87, .3, .05, state="primary"),
        _el("text", cost, .06, .8),
        *extra, ts=time.time(),
    )


def confirm(*extra):
    return _view(
        _el("dialog", "再挑戦確認", .1, .45),
        _el("text", "再挑戦チケットを1枚消費して再挑戦しますか？", .2, .58),
        _el("button", "キャンセル", .12, .88, state="secondary"),
        _el("button", "再挑戦", .55, .88, state="primary"),
        *extra, ts=time.time(),
    )


def setup(*, dry=False, **stage_edits):
    st = produce.ProduceState("segment", idol=IDOL, week=17, dry_run=dry, campaign_origin="original-start",
                              stats={"vo": 1361, "da": 928, "vi": 2422})
    st.last_battle_spec = {"kind": "final", "week": 18, "turns": 12}
    started = time.time() - 2
    cfg = dict(idol=IDOL, mults={"vo": 11.3, "da": 9.24, "vi": 19.85}, stage_key="produce-final", saved=time.time(), from_turn=1,
               stamina=42, deck=["存在感+"], rules={"items": []}, drinks=["初星水"],
               turns=["vo", "da", "vi"]*4, challenge_items=["テスト"], challenge_triggers={"every3": 1})
    cfg.update(stage_edits)
    retry.capture(st, cfg, {"is_lesson": False, "outcome": "合格"}, started)
    return st


def forecast(context, observed):
    assert observed["semantics"] == "last"
    assert "challenge_items" not in context["config"]
    return dict(retry=True, reason="positive lower bound", semantics="last", delta=900, lower_gain=330,
                midterm_included=True, current_evaluation=17000, score_is_bound=False,
                scenarios=[dict(ss_plus_probability=.4, worse_probability=.25),
                           dict(ss_plus_probability=.6, worse_probability=.2)])


class Fresh(FakeProduceRun):
    async def scene(self, *args, **kwargs):
        view = await super().scene(*args, **kwargs)
        view.ts = time.time()
        return view


def plan(st, root, view, next_view=None):
    run = Fresh([next_view or ranking()])
    report = {"screen": "setup_modal" if "再挑戦確認" in retry._texts(view) else "exam_ranking",
              "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, root, st, ProduceGuard(), view, report))
    return report, fresh


def authorize(st, root, report, fresh, guard=None):
    tap = report["planned_tap"]
    el = produce._el_for_planned_tap(fresh, tap)
    return retry.authorize(root, st, guard or ProduceGuard(), fresh, el, tap["point"])


def test_free_retry_uses_new_controls_once_and_survives_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    report, fresh = plan(st, tmp_path, ranking(), ranking(shift=.1))
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "再挑戦").centre)
    assert report["retry_review"]["forecast"]["ss_plus_range"] == [.4, .6]
    assert report["retry_review"]["forecast"]["worse_range"] == [.2, .25]
    other = setup()
    other_report, other_fresh = plan(other, tmp_path, ranking())
    assert authorize(st, tmp_path, report, fresh)["payment"]["amount"] == 0
    assert st.retry_entry == {"stamina": 42, "drinks": ["初星水"]}
    with pytest.raises(GuardBlocked):
        authorize(other, tmp_path, other_report, other_fresh)
    restarted = produce.ProduceState.from_dict(st.to_dict())
    assert restarted.campaign_origin == st.campaign_origin and not restarted.retry_context
    another = setup()
    another.run_id = "restart"
    assert plan(another, tmp_path, ranking())[0]["planned_tap"] is None
    with pytest.raises(GuardBlocked):
        ProduceGuard().check_tap(fresh, "再挑戦", "generic")


def test_ticket_confirmation_requires_the_same_pending_reservation(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    report, fresh = plan(st, tmp_path, ranking(TICKET), ranking(TICKET))
    assert authorize(st, tmp_path, report, fresh)["payment"]["amount"] == 1
    modal, fresh = plan(st, tmp_path, confirm(), confirm())
    assert modal["recommendation"]["action"] == "confirm_final_ticket"
    assert authorize(st, tmp_path, modal, fresh)["phase"] == "confirm"
    assert not st.retry_context
    assert len(list((tmp_path / "produce/retries").glob("*.json"))) == 2
    assert plan(setup(), tmp_path, confirm(), confirm())[0]["planned_tap"] is None


@pytest.mark.parametrize("cost", ["", "あと0回", "再挑戦チケット×2", "再挑戦チケット×10", "ジュエル50",
                                  "再挑戦チケット購入", "チケット不足", "本日あと0回無料"])
def test_unverified_payment_has_no_action(monkeypatch, tmp_path, cost):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    report, _ = plan(setup(), tmp_path, ranking(cost), ranking(cost))
    assert report["planned_tap"] is None
    assert not (tmp_path / "produce/retries").exists()


def test_wrong_stage_or_identity_is_never_eligible():
    for kwargs in (dict(stage_key="produce-midterm"), dict(is_lesson=True), dict(idol="葛城リーリヤ"),
                   dict(idol="葛城リーリヤ【白線】"), dict(from_turn=2), dict(saved=1),
                   dict(turns=["vi"]*10), dict(turns=["?"]*12), dict(dry=True)):
        st = setup(**kwargs)
        assert not st.retry_context


def test_unreadable_or_changed_result_cannot_spend(monkeypatch, tmp_path):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    for extra in ("中間試験", "再挑戦チケットを購入", "ショップ", "あと0回", "プロデュース終了", "無料"):
        assert plan(setup(), tmp_path, ranking(retry.FREE, _el("text", extra)))[0]["planned_tap"] is None
    unreadable = ranking()
    unreadable.elements = [e for e in unreadable.elements if not e.text.startswith("1st")]
    for new in (unreadable, ranking(TICKET), ranking(failed=True), ranking(retry.FREE, _el("button", "再挑戦"))):
        assert plan(setup(), tmp_path, ranking(), new)[0]["planned_tap"] is None
    st = setup()
    st.retry_context["outcome"] = "不合格"
    report, _ = plan(st, tmp_path, ranking(failed=True), ranking(failed=True))
    assert report["retry_review"]["observed"]["score"] is None
    assert report["retry_review"]["observed"]["rank"] == 4


def test_failed_exit_warning_is_not_ticket_confirmation(monkeypatch, tmp_path):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    report, fresh = plan(st, tmp_path, ranking(TICKET), ranking(TICKET))
    authorize(st, tmp_path, report, fresh)
    warning = confirm(_el("text", "再挑戦が可能ですが本当に終了しますか？"))
    assert plan(st, tmp_path, warning, confirm())[0]["planned_tap"] is None


def test_decline_non_positive_or_wrong_semantics(tmp_path, monkeypatch):
    for update in ({"lower_gain": 0}, {"lower_gain": -10}, {"delta": 0}, {"semantics": "best"}, {"retry": False}):
        monkeypatch.setattr(retry, "_evaluate", lambda c, o, u=update: {**forecast(c, o), **u})
        report, _ = plan(setup(), tmp_path, ranking())
        assert report["planned_tap"]["label"] == "次へ"
        assert not (tmp_path / "produce/retries").exists()
    decision = dict(forecast({"config": {}}, {"semantics": "last"}), midterm_included=False)
    assert "SS+ unavailable" in retry.summarize(decision, 3)


def test_midterm_identity_and_score_capture():
    st = setup()
    st.last_battle_spec = {"kind": "midterm", "week": 10}
    retry.remember_midterm(st, ranking())
    assert st.midterm_result is None  # A stale midterm spec cannot relabel a final-week screen.
    st.week = st.midterm_week
    retry.remember_midterm(st, ranking())
    assert st.midterm_result == {"midterm_score": 175135, "midterm_rank": 3}
    assert produce.ProduceState.from_dict(st.to_dict()).midterm_result == st.midterm_result


@pytest.mark.parametrize("extra", [{"drinks": ["unrecognized"]}, {"rules": {"partial": ["unread effect"]}},
                                     {"deck_read": {"complete": False, "opening": True}}])
def test_unplayable_opening_setup_blocks_before_spending(tmp_path, monkeypatch, extra):
    def never(*args):
        raise AssertionError("unplayable stage reached the policy")
    monkeypatch.setattr(retry, "_evaluate", never)
    report, _ = plan(setup(**extra), tmp_path, ranking())
    assert report["planned_tap"] is None
    assert not (tmp_path / "produce/retries").exists()


@pytest.mark.parametrize("drink", ["初星黒酢", "ほっと緑茶"])
def test_supported_pile_drinks_allowed_in_final_retry(tmp_path, monkeypatch, drink):
    st = setup(drinks=[drink])
    assert st.retry_context is not None
    assert st.retry_context["restriction"] is None


def test_controller_retries_only_once_and_restores_opening_inventory(tmp_path, monkeypatch):
    calls = []
    def start(_dir, state, _screen):
        state.campaign_origin = "verified-run"
        state.week = state.total_weeks
        state.stats = {"vo": 1361, "da": 928, "vi": 2422}
    async def battle(r, think, **kw):
        calls.append((kw["drinks"],kw["battle_spec"]["kind"]))
        r.battle_result = {
            "outcome":"合格", "stamina":9, "is_lesson":False, "drinks":[],
            "entry":{"mults":{"vo":11.3, "da":9.24, "vi":19.85}, "stage_key":"produce-final", "idol":IDOL, "from_turn":1, "turns":["vo","da","vi"]*4,
                     "deck":["存在感+"], "rules":{"items":[]}, "stamina":42, "drinks":["初星水"], "saved":time.time()},
        }
        return "合格"
    monkeypatch.setattr(produce, "_resume_challenge", start)
    monkeypatch.setattr(produce.road, "play_battle", battle)
    monkeypatch.setattr(retry, "_evaluate", forecast)
    hud = _view(_el("text","最終試験",.2,.12), _el("text","残りターン 12",.05,.04),
                _el("button","SKIP",.85,.58))
    r = Fresh([hud, ranking(), ranking(shift=.1), hud, ranking()],
              args={"dry_run":"0", "idol":IDOL, "max_steps":"4"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    assert [a[0] for a in r.taps] == ["再挑戦", "次へ"]
    assert calls == [([], "final"), (["初星水"], "final")]
    saved = json.loads(next((tmp_path / "produce/runs").glob("*.json")).read_text())
    assert saved["history"][1]["final_retry"]["forecast"]["ss_plus_range"] == [.4,.6]
    assert len(list((tmp_path / "produce/retries").glob("*.json"))) == 1


def test_eligibility_holds_for_unverified_stages_and_failed_exit_screen(monkeypatch, tmp_path):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    st.campaign_origin = "other"
    assert plan(st, tmp_path, ranking())[0]["planned_tap"] is None
    unavailable = ranking(TICKET, _el("text", "所持枚数0枚"))
    assert plan(setup(), tmp_path, unavailable)[0]["planned_tap"] is None
    old = setup()
    old.retry_context["finished"] -= 91
    assert plan(old, tmp_path, ranking())[0]["planned_tap"] is None
    assert not (tmp_path / "produce/retries").exists()


def test_no_grade_retention_floor_veto_when_expectedly_better():
    decision = forecast({"config": {}}, {"semantics": "last"})
    decision["current_evaluation"] = 18100
    for s in decision["scenarios"]:
        s["ss_plus_probability"] = 0.5
        s["sss_probability"] = 0.2
    retry.summarize(decision, 2)
    assert decision["retry"] is True
    assert decision["ss_plus_range"] == [0.5, 0.5]
    assert decision["sss_range"] == [0.2, 0.2]


@pytest.mark.parametrize("cur_eval,rank,ss_prob,sss_prob", [
    (16500, 3, 0.30, 0.05),   # < 18,000
    (18650, 2, 0.50, 0.20),   # 18,000-19,999 (SS+) with ss_plus_probability < 1.0
    (20500, 1, 0.80, 0.40),   # >= 20,000 (SSS) with ss_plus_probability < 1.0 and sss_probability < 1.0
])
@pytest.mark.parametrize("cost,expected_amount", [
    (retry.FREE, 0),
    (TICKET, 1),
])
def test_retry_approves_positive_ev_across_all_tiers_and_non_jewel_payments(
    tmp_path, monkeypatch, cur_eval, rank, ss_prob, sss_prob, cost, expected_amount
):
    """POLICY[RETRY-03]: approve verified non-jewel retries (free or ticket) whenever
    lower_gain > 0 at <18,000, 18,000-19,999 (SS+), and >=20,000 (SSS), with no
    SS+/SSS retention floor vetoes."""
    def make_decision(c, o):
        return dict(
            retry=True, reason="positive lower bound", semantics="last",
            delta=900.0, lower_gain=330.0, midterm_included=True,
            current_evaluation=cur_eval, score_is_bound=False,
            scenarios=[
                {"ss_plus_probability": ss_prob, "sss_probability": sss_prob, "worse_probability": 0.25},
                {"ss_plus_probability": min(1.0, ss_prob + 0.1), "sss_probability": min(1.0, sss_prob + 0.1),
                 "worse_probability": 0.20},
            ],
        )

    monkeypatch.setattr(retry, "_evaluate", make_decision)
    st = setup()
    report, fresh = plan(st, tmp_path, ranking(cost), ranking(cost))
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    assert report["retry_review"]["forecast"]["ss_plus_range"] == [ss_prob, min(1.0, ss_prob + 0.1)]
    assert report["retry_review"]["forecast"]["sss_range"] == [sss_prob, min(1.0, sss_prob + 0.1)]
    assert authorize(st, tmp_path, report, fresh)["payment"]["amount"] == expected_amount


def test_retry_declines_non_positive_ev_enforces_one_per_produce_and_blocks_jewels(tmp_path, monkeypatch):
    """POLICY[RETRY-03]: non-positive lower_gain declines retry, per-produce cap is strictly
    1 retry across free and ticket attempts, and jewel spend remains strictly forbidden."""
    def ev_decision(cur_eval, lower_gain):
        return dict(
            retry=lower_gain > 0, reason="forecast", semantics="last",
            delta=200.0 if lower_gain > 0 else -50.0, lower_gain=lower_gain,
            midterm_included=True, current_evaluation=cur_eval, score_is_bound=False,
            scenarios=[{"ss_plus_probability": 1.0, "sss_probability": 1.0, "worse_probability": 0.0}],
        )

    # 1. Non-positive lower_gain declines retry across all tiers and payment types.
    for cur_eval in (16500, 18650, 20500):
        for lg in (0.0, -150.0):
            monkeypatch.setattr(retry, "_evaluate", lambda c, o, e=cur_eval, g=lg: ev_decision(e, g))
            for cost in (retry.FREE, TICKET):
                report, _ = plan(setup(), tmp_path, ranking(cost), ranking(cost))
                assert report["recommendation"]["action"] == "keep_final"
                assert report["planned_tap"]["label"] == "次へ"
    assert not (tmp_path / "produce/retries").exists()

    # 2. Jewel spend remains strictly forbidden even with huge positive EV.
    monkeypatch.setattr(retry, "_evaluate", lambda c, o: ev_decision(16500, 1500.0))
    for jewel_cost in ("ジュエル50", "ジュエルを50消費して再挑戦"):
        report, _ = plan(setup(), tmp_path, ranking(jewel_cost), ranking(jewel_cost))
        assert report["planned_tap"] is None
        assert report["recommendation"]["action"] == "stop_final_retry"
    assert not (tmp_path / "produce/retries").exists()

    # 3. Strictly at most 1 retry per produce (across free and ticket).
    st1 = setup()
    rep1, fresh1 = plan(st1, tmp_path, ranking(retry.FREE), ranking(retry.FREE))
    assert rep1["recommendation"]["action"] == "retry_final"
    # Pre-plan a second attempt for the same campaign_origin before authorizing the first.
    st2_ticket = setup()
    rep2_ticket, fresh2_ticket = plan(st2_ticket, tmp_path, ranking(TICKET), ranking(TICKET))
    assert authorize(st1, tmp_path, rep1, fresh1)["payment"]["amount"] == 0
    # Second authorize on the same produce (even with ticket) is blocked by the durable claim.
    with pytest.raises(GuardBlocked):
        authorize(st2_ticket, tmp_path, rep2_ticket, fresh2_ticket)
    # Subsequent review() calls on the same produce (free or ticket) plan no retry.
    for cost in (retry.FREE, TICKET):
        rep_after, _ = plan(setup(), tmp_path, ranking(cost), ranking(cost))
        assert rep_after["planned_tap"] is None


def test_dry_run_never_consumes_permission(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    report, fresh = plan(st, tmp_path, ranking())
    st.dry_run = True
    with pytest.raises(GuardBlocked):
        authorize(st, tmp_path, report, fresh)
    run = Fresh([ranking()], args={"dry_run": "1", "max_steps": "1", "idol": IDOL}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(run))
    assert not run.taps and not (tmp_path / "produce/retries").exists()


def test_linked_opening_requires_same_run_and_actual_first_turn():
    from pathlib import Path

    data=Path(__file__).resolve().parents[3]/"data"
    run=next((data/"produce/runs").glob("20261212-190334-*.json"),None)
    trace=next((data/"road/traces").glob("*1797101489.jsonl"),None)
    if not run or not trace:
        pytest.skip("requires the W18 final and linked campaign")
    state=produce.ProduceState.from_dict(json.loads(run.read_text()))
    source=json.loads(trace.with_suffix(".config.json").read_text())
    scope=(state.campaign_origin,tuple(state.campaign_sources))
    entry, start=retry.linked_opening(data,state,trace.name,source,scope)
    assert start <= entry["saved"] and entry["from_turn"]==1
    assert len(entry["deck"])==26 and len(entry["drinks"])==2
    assert entry["stamina"]==36 and len(entry["custom_instances"])==2
    assert not retry.linked_opening(data,state,trace.name,source,("different",scope[1]))
    assert not retry.linked_opening(data,state,trace.name,source,(scope[0],scope[1][-1:]))
    assert not retry.linked_opening(data,state,trace.name,dict(source,mults={}),scope)
    assert not retry.linked_opening(data,state,trace.name,dict(source,turns=[]),scope)
    state.custom_receipts={}
    assert not retry.linked_opening(data,state,trace.name,source,scope)


def test_linked_final_recovers_only_a_completely_verified_hidden_prefix():
    from pathlib import Path
    from gk.exam import traces

    data = Path(__file__).resolve().parents[3] / "data"
    run = next((data/"produce/runs").glob("20261212-192336-*.json"), None)
    trace = next((data/"road/traces").glob("*1797101489.jsonl"), None)
    if not run or not trace:
        pytest.skip("requires T12 campaign evidence")
    state = produce.ProduceState.from_dict(json.loads(run.read_text()))
    opening = json.loads(traces.snapshot_path(trace).read_text())
    current = dict(opening, from_turn=12, turns=["?"]*11+["vi"])
    scope = state.campaign_origin, tuple(state.campaign_sources)
    rows, _ = traces.read_file(trace)
    assert retry._verified_final_schedule(opening, current, rows)
    matched, _ = retry.linked_opening(data, state, trace.name, current, scope)
    assert matched["deck_read"]["opening"] and len(matched["deck"]) == 26
    assert len(matched["drinks"]) == 2 and matched["stamina"] == 36
    assert matched["turns"] == opening["turns"] and current["turns"][0] == "?"
    for invalid in (dict(current, turns=["?"]*12), dict(current, from_turn=11),
                    dict(current, turns=["?"]*11+["da"]), dict(current, idol="unrelated"),
                    dict(current, challenge={}), dict(current, turns=["da"]+["?"]*10+["vi"])):
        assert not retry.linked_opening(data, state, trace.name, invalid, scope)
    for change in ({"turn": 3}, {"turn_agent": 0}, {"type":"da"}, {"mult":1466},
                   {"play": None}, {"turns_left":11}):
        conflict = [dict(rows[0], **change), *rows[1:]]
        assert not retry._verified_final_schedule(opening, current, conflict)
    missing = [row for row in rows if row["turn"] != 6]
    assert not retry._verified_final_schedule(opening, current, missing)
    assert not retry.linked_opening(data,state,trace.name,current,(scope[0], scope[1][:-1]))
    state.campaign_sources.pop(-2)
    modified = state.campaign_origin, tuple(state.campaign_sources)
    assert not retry.linked_opening(data,state,trace.name,current,modified)


def test_road_trace_preserves_existing_opening_config_on_resume(tmp_path):
    """When a battle crashes on Turn 1 before writing row 0, <trace>.config.json already holds
    the authentic Turn-1 opening config. A resumed battle's first `trace()` call must NOT clobber it."""
    from types import SimpleNamespace
    from gk.agent import road
    from gk.exam import traces

    trace_name = "test-produce-final-1798467316.jsonl"
    traces_dir = tmp_path / "road/traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    cfg_path = traces.snapshot_path(trace_path)
    original_cfg = {"from_turn": 1, "stamina": 45, "drinks": ["初星黒酢", "ブーストエキス"],
                    "deck_read": {"opening": True, "complete": True}}
    cfg_path.write_text(json.dumps(original_cfg, ensure_ascii=False))

    resumed_cfg = {"from_turn": 1, "stamina": 43, "drinks": ["ブーストエキス"],
                   "deck_read": {"opening": False, "complete": True}}
    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        args={"idol": "test"},
        road_trace=trace_name,
        road_saved=resumed_cfg,
        road_memset=None,
    )
    road.trace(r, {"kind": "resume", "t": 1798468300.0, "turn": 1, "turns_left": 12, "replayed": 0})
    assert trace_path.is_file()
    assert json.loads(cfg_path.read_text()) == original_cfg


def test_linked_opening_turn1_pre_row0_resume(tmp_path):
    """linked_opening recovers the parent's Turn-1 opening config when the parent crashed before
    row 0 and the child resumed on Turn 1 with a resume mark before row 0, and fails closed otherwise."""
    from gk.exam import traces

    origin = "20261228-110403-初-legend-葛城リーリヤ_Agitato_"
    parent_id = "20261228-141212-初-legend-葛城リーリヤ_Agitato_"
    child_id = "20261228-143019-初-legend-葛城リーリヤ_Agitato_"
    idol = "葛城リーリヤ【Agitato】"
    trace_name = f"{idol}-produce-final-1798467316.jsonl"
    turns = ["vi", "da", "vi", "vo", "vi", "vi", "vo", "da", "da", "vo", "da", "vi"]
    mults = {"vo": 12.23, "da": 15.65, "vi": 19.85}
    deck = [f"card_{i}" for i in range(6)]

    opening_cfg = {
        "stage_key": "produce-final",
        "idol": idol,
        "from_turn": 1,
        "saved": 1798467316.0,
        "stamina": 45,
        "drinks": ["初星黒酢", "ブーストエキス"],
        "deck": deck,
        "mults": mults,
        "turns": turns,
        "challenge": None,
        "custom_instances": {},
        "deck_read": {
            "opening": True, "complete": True, "source": "piles", "turn_at_scan": 1,
            "tab_count": len(deck), "observed_count": len(deck),
        },
    }
    current_cfg = dict(opening_cfg, saved=1798468296.0, stamina=43, drinks=["ブーストエキス"],
                       deck_read=dict(opening_cfg["deck_read"], opening=False))

    runs_path = tmp_path / "produce/runs"
    runs_path.mkdir(parents=True)
    parent_run = {
        "run_id": parent_id, "campaign_origin": origin, "campaign_parent": None,
        "campaign_sources": [], "idol": idol, "dry_run": False, "status": "failed",
        "started_at": 1798467132.0, "updated_at": 1798467335.0,
        "stamina": 45, "drinks": ["初星黒酢", "ブーストエキス"], "deck": deck,
        "last_battle_spec": {"kind": "final"},
        "history": [{"screen": "lesson_or_exam"}],
    }
    (runs_path / f"{parent_id}.json").write_text(json.dumps(parent_run, ensure_ascii=False))

    traces_dir = tmp_path / "road/traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    traces.snapshot_path(trace_path).write_text(json.dumps(opening_cfg, ensure_ascii=False))
    trace_rows = [
        {"kind": "resume", "t": 1798468300.0, "turn": 1, "turns_left": 12, "replayed": 0},
        {"t": 1798468320.0, "turn": 1, "turns_left": 12, "type": "vi", "mult": 1985,
         "hud": {"hp": 43, "score": 0}, "play": "SKIP"},
    ]
    trace_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in trace_rows) + "\n")

    state = produce.ProduceState(
        run_id=child_id, idol=idol, started_at=1798468219.0,
        campaign_origin=origin, campaign_parent=parent_id, campaign_sources=[parent_id],
    )
    scope = (origin, (parent_id,))
    recovered = retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope)
    assert recovered is not None
    entry, started = recovered
    assert entry["stamina"] == 45
    assert entry["drinks"] == ["初星黒酢", "ブーストエキス"]
    assert entry["deck_read"]["opening"] is True
    assert started == parent_run["started_at"]

    # Fail closed if the Turn-1 resume mark is absent.
    trace_path.write_text(json.dumps(trace_rows[1], ensure_ascii=False) + "\n")
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None

    # Fail closed if the opening deck scan itself was incomplete.
    trace_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in trace_rows) + "\n")
    bad_opening = dict(opening_cfg, deck_read=dict(opening_cfg["deck_read"], complete=False))
    traces.snapshot_path(trace_path).write_text(json.dumps(bad_opening, ensure_ascii=False))
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None


def _archived_ranking(seq):
    from gk.agent import shop_resume
    from gk.config import CONFIG

    path = next((CONFIG.data/"produce/reviews").glob(f"20261212-final-evidence-{seq}-*.json"),None)
    if not path:
        pytest.skip("requires archived failed final ranking")
    return path, shop_resume.scene(path)


def test_clipped_sixth_requires_five_distinct_higher_scores():
    from dataclasses import replace

    ctx = {"character":"葛城リーリヤ", "outcome":"不合格", "stats":[1488,1390,1896]}
    for key in (11031,11032):
        _, view = _archived_ranking(key)
        observed = retry._ranking(view,ctx)
        assert observed["rank"] == 6 and observed["score"] is None
        assert observed["rivals"] == [395627,251696,136457,122306,119360]
        assert retry._payment(view)["currency"] == "free"
        assert retry._control(view,False).text == "再挑戦"
        pts = sorted((e for e in view.elements if retry.road.PT.search(e.text)), key=lambda e:e.centre[1])
        fifth = next(e for e in view.elements if e.text == "5th")
        for replacement in (None, replace(fifth,text="4th")):
            changed = [e for e in view.elements if e != fifth]
            if replacement:
                changed.append(replacement)
            assert retry._ranking(replace(view,elements=changed),ctx)["rank"] == 4
        for bad in (replace(pts[-1],box=pts[-2].box),replace(pts[-1],text="333,333Pt")):
            altered = replace(view,elements=[bad if e==pts[-1] else e for e in view.elements])
            assert retry._ranking(altered,ctx)["rank"] == 4


@pytest.mark.parametrize("ocr", ["次へ", "再挑戦", ""])
def test_keep_final_rechecks_own_next_button_and_cannot_advance_twice(tmp_path, monkeypatch, ocr):
    import cv2
    from types import SimpleNamespace

    _, old = _archived_ranking(11031)
    path, fresh = _archived_ranking(11032)
    image = cv2.imread(str(path.with_suffix(".jpg")))
    assert not any(e.text=="次へ" for e in fresh.all("button"))
    async def read(r,frame,boxes):
        assert frame is image and list(boxes)==["next"]
        return {"next":[{"text":ocr}] if ocr else []}
    monkeypatch.setattr(retry.road,"ocr_regions",read)
    monkeypatch.setattr(retry,"_evaluate",lambda *_: dict(retry=False, reason="keep", semantics="last"))
    state=setup()
    state.retry_context["outcome"]="不合格"
    run=Fresh([fresh])
    run.frame=lambda:asyncio.sleep(0,result=image)
    run.service=SimpleNamespace(reader=True)
    report={"screen":"exam_ranking","planned_tap":None}
    got=asyncio.run(retry.review(run,tmp_path,state,ProduceGuard(),old,report))
    assert not run.taps
    if ocr != "次へ":
        assert not report["planned_tap"]
        return
    assert report["recommendation"]["action"]=="keep_final"
    assert report["planned_tap"]["label"]=="次へ"
    assert got.find("次へ").centre != got.find("再挑戦").centre
    state.history.append(dict(report,week=state.week))
    assert produce._ranking_advanced(state)


def test_passing_final_ranking_without_pass_label_and_extra_turn_schedule():
    """Passing Final Ranking (`3位` laurel, no `"合格"` text, merged `3rd 葛城リーリヤ 207,781Pt` row,
    `2nd` -> `nd`, `次へ` -> `次`) verifies cleanly via `passing_trace`, and `_verified_final_schedule`
    accepts a 13-turn final with `+1` extra turn (`私がスター`).

    Uses the exact step-50 live OCR boxes from `20261218-150414-初-legend-葛城リーリヤ_白線_`.
    """
    from gk.agent.scene import El, View

    v50 = View([
        El("button", (0.037, 0.4302, 0.6333, 0.1042), "3rd 葛城リーリヤ 207,781Pt", "dim"),
        El("button", (0.6704, 0.4302, 0.2926, 0.1042), "ログ", "dim"),
        El("button", (0.037, 0.5427, 0.9259, 0.1042), "4th 篠澤広 124,613 Pt", "dim"),
        El("button", (0.037, 0.6552, 0.2074, 0.1042), "5th", "dim"),
        El("button", (0.2444, 0.6552, 0.7185, 0.1042), "春野 しおり 123,064Pt", "dim"),
        El("button", (0.037, 0.7677, 0.9259, 0.0656), "赤羽カオリ", "dim"),
        El("button", (0.0278, 0.8625, 0.2556, 0.0437), "再挑戦", "secondary"),
        El("button", (0.3259, 0.8562, 0.3519, 0.0583), "次", "primary"),
        El("text", (0.037, 0.2271, 0.1574, 0.0677), "1st"),
        El("text", (0.2926, 0.2219, 0.1741, 0.0344), "紫雲 清夏"),
        El("text", (0.2944, 0.2615, 0.1981, 0.0271), "399,266Pt"),
        El("text", (0.2944, 0.3365, 0.1741, 0.0323), "有村麻央"),
        El("text", (0.1056, 0.3677, 0.0759, 0.024), "nd"),
        El("text", (0.2944, 0.374, 0.1981, 0.0281), "251,479Pt"),
        El("text", (0.0296, 0.8385, 0.2259, 0.024), "本日あと1回無料"),
    ], 100.0)

    # 1. Without `passing_trace` and without `"合格"`, `_passing_ranking_rows_verified`
    # corroborates the full 5-row monotonic ranking (matching `obs_resume`).
    ctx_base = {"character": "葛城リーリヤ", "outcome": "合格", "stats": [1269, 775, 2736]}
    ctx_resume = dict(
        ctx_base,
        passing_trace={"result": "合格", "rank": 3, "score": 207781, "rivals": [399266, 251479, 124613, 123064]},
    )
    obs_resume = retry._ranking(v50, ctx_resume)
    assert obs_resume is not None
    assert obs_resume["rank"] == 3
    assert obs_resume["score"] == 207781
    assert obs_resume["rivals"] == [399266, 251479, 124613, 123064]
    assert retry._ranking(v50, ctx_base) == obs_resume

    # Negative: corrupted/missing boundary ordinal (`5th` dropped) fails closed without `passing_trace`.
    v50_corrupted = View([e for e in v50.elements if e.text != "5th"], 100.0)
    assert retry._ranking(v50_corrupted, ctx_base) is None

    # Negative: outcome mismatch (`不合格` expected vs passing rank 3) still returns None.
    assert retry._ranking(v50, {"character": "葛城リーリヤ", "outcome": "不合格", "stats": [1269, 775, 2736]}) is None

    # 3. `_verified_final_schedule` accepts a 13-turn final where turn 12 adds +1 extra turn (`私がスター`).
    turns = ["vi", "da", "vi", "vo", "vo", "da", "da", "vi", "vi", "vo", "da", "vi"]
    mults = {"vo": 10.62, "da": 7.94, "vi": 21.11}
    opening = {"turns": turns, "from_turn": 1, "mults": mults}
    plays = [
        {"turn": t, "turns_left": 13 - t, "type": turns[t - 1], "mult": round(100 * mults[turns[t - 1]]), "play": "本番前夜+"}
        for t in range(1, 13)
    ]
    plays.append({"turn": 13, "turns_left": 1, "type": "vi", "mult": 2111, "play": "ふれあい+"})
    assert retry._verified_final_schedule(opening, opening, plays) is True

    # Negative: bogus turn 13 with wrong type/mult is rejected.
    bad_plays = plays[:-1] + [{"turn": 13, "turns_left": 1, "type": "vo", "mult": 1062, "play": "ふれあい+"}]
    assert retry._verified_final_schedule(opening, opening, bad_plays) is False


def test_exact_limit_opening_scan_and_leading_one_mult_ocr_allow_retry(monkeypatch, tmp_path):
    """A 28-card opening scan that hit `stop=limit` after observing all 28/28 cards across all
    exact zone counts must not block `final_retry.capture`, and a single leading-`1` HUD OCR
    glitch on a `<1000%` turn (`651` -> `1651`) must still verify in `_verified_final_schedule`."""
    from gk.agent import pile_scan

    zones = {"手札": ["存在感+"], "山札": ["笑顔の基本"] * 22, "捨札": [], "除外": ["セリフの基本"] * 5}
    deck = [c for z in pile_scan.ZONES for c in zones[z]]
    counts = {z: len(v) for z, v in zones.items()}
    exact_limit = dict(
        pile_scan.evidence(dict(zones, counts=counts), 28, 33, False),
        zones=zones, turn_at_scan=1, opening=True, source="piles",
    )
    assert exact_limit["stop"] == "limit" and not exact_limit["complete"]
    st = setup(deck=deck, deck_read=exact_limit)
    assert st.retry_context and st.retry_context["restriction"] is None

    # Truly incomplete scan (27/28) remains blocked.
    short_limit = dict(exact_limit, observed_count=27, observed={**counts, "山札": 19})
    st_short = setup(deck=deck, deck_read=short_limit)
    assert st_short.retry_context and st_short.retry_context["restriction"] == "incomplete opening deck scan"

    # Leading-`1` HUD OCR glitch (`651` -> `1651`) accepted when it cannot collide with another type.
    turns = ["vi", "vi", "vi", "vo", "vi", "da", "da", "da", "vo", "vo", "da", "vi"]
    mults = {"vo": 6.51, "da": 9.18, "vi": 18.23}
    opening = {"turns": turns, "from_turn": 1, "mults": mults}
    plays = [
        {"turn": t, "turns_left": 13 - t, "type": turns[t - 1],
         "mult": 1651 if t == 9 else round(100 * mults[turns[t - 1]]), "play": "存在感+"}
        for t in range(1, 13)
    ]
    assert retry._verified_final_schedule(opening, opening, plays) is True
    # Colliding or arbitrary wrong mult is still rejected.
    bad_mult = [dict(p, mult=918) if p["turn"] == 9 else p for p in plays]
    assert retry._verified_final_schedule(opening, opening, bad_mult) is False

    # Merged `1st <score>Pt <name>` row still verifies clipped 6th place (`rank == 6`).
    merged_sixth = _view(
        _el("text", "不合格", .05, .10),
        _el("text", "1st 392,082Pt 紫雲 清夏", .05, .22, .60, .06),
        _el("text", "256,296pt", .29, .34, .20, .04),
        _el("text", "3rd 150,109Pt 篠澤広", .05, .45, .60, .06),
        _el("text", "赤羽カオリ fth 129,523 pt", .05, .56, .60, .06),
        _el("text", "5th", .05, .66, .12, .05),
        _el("text", "春野 しおり 110,534Pt", .25, .66, .55, .05),
        _el("text", "葛城リーリヤ", .08, .77, .30, .05),
        _el("button", "ログ", .71, .77, .20, .05, state="dim"),
        _el("button", "再挑戦", .08, .86, .19, .05, state="secondary"),
        _el("button", "次へ", .42, .87, .30, .05, state="primary"),
        _el("text", retry.FREE, .06, .80),
        ts=time.time(),
    )
    obs = retry._ranking(merged_sixth, {"character": "葛城リーリヤ", "outcome": "不合格", "stats": [754, 1090, 2655]})
    assert obs is not None and obs["rank"] == 6 and obs["score"] is None
    assert obs["rivals"] == [392082, 256296, 150109, 129523, 110534]


def test_live_unmodalized_paid_retry_keeps_or_holds_safely_and_resumes(monkeypatch, tmp_path):
    """Live W18 exam_ranking with `あと3回` (daily free retry already spent, no `本日あと1回無料`)
    evaluates the final retry forecast and allows `keep_final` (`次へ`/`次`) when `retry=False`,
    while strictly blocking `retry_final` when `retry=True` and never spending tickets/jewels.
    Resuming a run stopped on `unverified retry button or payment` also recovers cleanly."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    def run6_view(badge="あと3回", next_label="次"):
        return View([
            El("button", (0.037, 0.4302, 0.2074, 0.1052), "3rd", "dim"),
            El("button", (0.2444, 0.4302, 0.4259, 0.1052), "葛城リーリヤ 220,360Pt", "dim"),
            El("button", (0.6704, 0.4302, 0.2926, 0.1052), "ログ", "dim"),
            El("text", (0.2963, 0.5604, 0.2056, 0.0323), "春野 しおり"),
            El("text", (0.2963, 0.599, 0.1944, 0.025), "128,814Pt"),
            El("button", (0.037, 0.7677, 0.9407, 0.0656), "赤羽カオリ", "dim"),
            El("button", (0.0278, 0.8615, 0.2556, 0.0448), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.3519, 0.0583), next_label, "primary"),
            El("text", (0.0389, 0.2281, 0.1537, 0.0656), "1st"),
            El("text", (0.2944, 0.2229, 0.1722, 0.0333), "紫雲 清夏"),
            El("text", (0.2944, 0.2615, 0.1981, 0.0271), "385,631Pt"),
            El("text", (0.2963, 0.3375, 0.1704, 0.0292), "有村麻央"),
            El("text", (0.0981, 0.3667, 0.0852, 0.026), "nd"),
            El("text", (0.2926, 0.3729, 0.2, 0.0312), "252,086Pt"),
            El("text", (0.0407, 0.676, 0.1519, 0.0635), "5th"),
            El("text", (0.2944, 0.6729, 0.137, 0.0333), "篠澤広"),
            El("text", (0.2963, 0.7135, 0.1963, 0.024), "125,804Pt"),
            *([El("text", (0.0278, 0.8375, 0.1259, 0.026), badge)] if badge else []),
        ], time.time())

    keep_dec = lambda c, o: dict(
        retry=False, reason="keep: lower net gain -572.5", semantics="last",
        delta=43.3, lower_gain=-572.5, midterm_included=True, current_evaluation=16514,
        score_is_bound=False, scenarios=[dict(ss_plus_probability=0.125, worse_probability=0.5)],
    )

    # 1. Live review on あと3回 allows keep_final when retry=False.
    monkeypatch.setattr(retry, "_evaluate", keep_dec)
    st_keep = setup()
    report_keep, fresh_keep = plan(st_keep, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert report_keep["recommendation"]["action"] == "keep_final"
    assert report_keep["planned_tap"]["label"] == "次へ"
    assert report_keep["retry_review"]["payment"] == {
        "currency": "retry_allowance", "amount": 1, "display": "あと3回",
    }
    assert ProduceGuard().check_tap(fresh_keep, "次へ", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "produce/retries").exists()

    # 2. Live review on あと3回 plans retry_final when retry=True (0 or 1 retry per produce allowed).
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st_retry = setup()
    report_retry, fresh_retry = plan(st_retry, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert report_retry["recommendation"]["action"] == "retry_final"
    assert report_retry["planned_tap"]["label"] == "再挑戦"
    assert report_retry["planned_tap"]["final_retry"] is True
    assert authorize(st_retry, tmp_path, report_retry, fresh_retry)["payment"] == {
        "currency": "retry_allowance", "amount": 1, "display": "あと3回",
    }
    # Second retry for the same produce is strictly blocked.
    assert plan(setup(), tmp_path, ranking("あと2回"), ranking("あと2回"))[0]["planned_tap"] is None

    # 3. Real Run #6 W18 step-36 parked resume (`unverified retry button or payment`) when local data exists.
    root = CONFIG.data
    run_id = "20261223-094213-初-legend-葛城リーリヤ_Agitato_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        return
    saved = json.loads(source.read_text())
    monkeypatch.setattr(retry, "_claim_path", lambda *_: tmp_path / "unused-claim.json")
    st_res = produce.ProduceState.from_dict(saved)
    st_res.campaign_parent = run_id
    run_res = Fresh([run6_view(), run6_view()])
    guard = ProduceGuard()
    later = asyncio.run(review_resume.recover(run_res, root, st_res, run_id, run6_view(), guard))
    assert st_res.retry_context is not None and not st_res.retry_context.get("keep_only")
    assert st_res.retry_context["passing_trace"]["score"] == 220360

    monkeypatch.setattr(retry, "_evaluate", keep_dec)
    rep_res = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh_res = asyncio.run(retry.review(run_res, root, st_res, guard, later, rep_res))
    assert rep_res["recommendation"]["action"] == "keep_final"
    assert rep_res["planned_tap"]["label"] == "次"
    assert rep_res["planned_tap"]["point"] == list(next(e for e in fresh_res.elements if e.text == "次").centre)
    assert guard.check_tap(fresh_res, "次", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "unused-claim.json").exists()


def test_unverified_final_ranking_dropped_fourth_and_nd_suffix(monkeypatch, tmp_path):
    """Run #7 W18 step-32 `exam_ranking` (rival `2nd` -> `nd`, rival `4th` ordinal omitted,
    merged `'3rd 葛城リーリヤ 178,830Pt ログ'` player row, `1st`/`3rd`/`5th` exact, 5 strictly
    descending Pt rows, `あと3回`) verifies cleanly in `_ranking` without `passing_trace`
    while rejecting contradictory ordinals, non-descending/tied scores, multiple missing
    ordinals, or missing anchor/player ordinals, and never spending on `あと3回`."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    def run7_view(*, merged_player=True, row2_ord="nd", row4_ord="", row4_pt="140,686 Pt",
                  row1_ord="1st", row3_ord="3rd", row5_ord="5th", badge="あと3回"):
        els = []
        if merged_player:
            prefix = f"{row3_ord} " if row3_ord else ""
            els.append(El("button", (0.037, 0.4302, 0.9259, 0.1052),
                          f"{prefix}葛城リーリヤ 178,830Pt ログ", "dim"))
        else:
            if row3_ord:
                els.append(El("button", (0.037, 0.4302, 0.2074, 0.1052), row3_ord, "dim"))
            els.append(El("button", (0.2444, 0.4302, 0.4259, 0.1052), "葛城リーリヤ 178,830Pt", "dim"))
            els.append(El("button", (0.6704, 0.4302, 0.2926, 0.1052), "ログ", "dim"))
        if row4_ord:
            els.append(El("text", (0.04, 0.565, 0.15, 0.06), row4_ord))
        els.extend([
            El("text", (0.2963, 0.5604, 0.1352, 0.0333), "篠澤広"),
            El("text", (0.2981, 0.601, 0.1944, 0.025), row4_pt),
            El("button", (0.0278, 0.8615, 0.2556, 0.0448), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.3519, 0.0583), "次", "primary"),
            *([El("text", (0.037, 0.2292, 0.1556, 0.0667), row1_ord)] if row1_ord else []),
            El("text", (0.2944, 0.2229, 0.1722, 0.0333), "紫雲 清夏"),
            El("text", (0.2944, 0.2615, 0.1981, 0.0271), "390,891Pt"),
            El("text", (0.2981, 0.3375, 0.1685, 0.0292), "有村 麻央"),
            *([El("text", (0.0981, 0.3667, 0.0852, 0.026), row2_ord)] if row2_ord else []),
            El("text", (0.2963, 0.376, 0.1944, 0.025), "255,929Pt"),
            *([El("text", (0.0426, 0.6792, 0.15, 0.0604), row5_ord)] if row5_ord else []),
            El("text", (0.2963, 0.674, 0.2037, 0.0323), "春野 しおり"),
            El("text", (0.2963, 0.7125, 0.1963, 0.025), "120,768Pt"),
            El("text", (0.2926, 0.7865, 0.2074, 0.0312), "赤羽カオリ"),
            *([El("text", (0.0278, 0.8375, 0.1259, 0.026), badge)] if badge else []),
        ])
        return View(els, time.time())

    ctx = {"character": "葛城リーリヤ", "outcome": "合格", "stats": [1063, 1971, 1971]}
    for merged in (True, False):
        obs = retry._ranking(run7_view(merged_player=merged), ctx)
        assert obs is not None
        assert obs["rank"] == 3 and obs["score"] == 178830
        assert obs["rivals"] == [390891, 255929, 140686, 120768]

    # Safety rejections: contradictory ordinals, non-descending/tied scores, >1 missing, missing anchor/player.
    for bad_kwargs in (
        {"row4_ord": "3rd"},
        {"row4_ord": "5th"},
        {"row4_pt": "178,830 Pt"},
        {"row4_pt": "180,000 Pt"},
        {"row4_pt": "120,768 Pt"},
        {"row4_pt": "110,000 Pt"},
        {"row2_ord": ""},
        {"row1_ord": ""},
        {"row3_ord": ""},
        {"row5_ord": ""},
    ):
        assert retry._ranking(run7_view(**bad_kwargs), ctx) is None, bad_kwargs

    # Review on あと3回 keeps safely when retry=False and holds safely when retry=True.
    keep_dec = lambda c, o: dict(
        retry=False, reason="keep: lower net gain -400.0", semantics="last",
        delta=-100.0, lower_gain=-400.0, midterm_included=True, current_evaluation=15800,
        score_is_bound=False, scenarios=[dict(ss_plus_probability=0.0, worse_probability=0.5)],
    )
    monkeypatch.setattr(retry, "_evaluate", keep_dec)
    report_keep, fresh_keep = plan(setup(), tmp_path, run7_view(), run7_view())
    assert report_keep["recommendation"]["action"] == "keep_final"
    assert report_keep["planned_tap"]["label"] == "次"
    assert ProduceGuard().check_tap(fresh_keep, "次", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "produce/retries").exists()

    monkeypatch.setattr(retry, "_evaluate", forecast)
    report_retry, _ = plan(setup(), tmp_path, run7_view(), run7_view())
    assert report_retry["recommendation"]["action"] == "retry_final"
    assert report_retry["planned_tap"]["label"] == "再挑戦"
    assert not (tmp_path / "produce/retries").exists()

    # Real Run #7 parked resume (`unverified final ranking`) when local data exists.
    root = CONFIG.data
    run_id = "20261223-124127-初-legend-葛城リーリヤ_Agitato_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        return
    saved = json.loads(source.read_text())
    monkeypatch.setattr(retry, "_claim_path", lambda *_: tmp_path / "unused-claim-run7.json")
    st_res = produce.ProduceState.from_dict(saved)
    st_res.campaign_parent = run_id
    run_res = Fresh([run7_view(), run7_view()])
    guard = ProduceGuard()
    later = asyncio.run(review_resume.recover(run_res, root, st_res, run_id, run7_view(), guard))
    assert st_res.retry_context is not None and not st_res.retry_context.get("keep_only")
    assert st_res.retry_context["passing_trace"]["score"] == 178830
    monkeypatch.setattr(retry, "_evaluate", keep_dec)
    rep_res = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh_res = asyncio.run(retry.review(run_res, root, st_res, guard, later, rep_res))
    assert rep_res["recommendation"]["action"] == "keep_final"
    assert rep_res["planned_tap"]["label"] == "次"
    assert guard.check_tap(fresh_res, "次", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "unused-claim-run7.json").exists()


def test_w18_reconciled_phantom_custom_copy_keeps_first_place_and_fails_closed(monkeypatch, tmp_path):
    """Run #10 W18 step-47 (`20261224-041436-初-legend-葛城リーリヤ_Agitato_`): pre-battle tracked
    deck had a phantom 3rd `エキサイト+` copy (`spec_deck=3`, `receipt['copies']=3`), so Final
    Exam setup marked `エキサイト+` as `custom_unresolved` (`incomplete final rules`) against the
    verified 2-copy opening pile scan. Post-battle reconciliation lowered `deck` and
    `custom_receipts['エキサイト+']['copies']` to 2. Archived review must resolve the phantom
    copy cleanly and keep 1st place (467,530Pt -> `次へ`), while still failing closed if no
    phantom pre-battle copy existed (e.g. genuine `pile_texts` conflict) or if a copy was deleted."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    root = CONFIG.data
    run_id = "20261224-041436-初-legend-葛城リーリヤ_Agitato_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        pytest.skip("local Run #10 20261224-041436 W18 run absent")
    saved = json.loads(source.read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete final rules",
    }

    def run10_ranking_view():
        return View([
            El("button", (0.037, 0.2052, 0.9259, 0.1042), "葛城リーリヤ 1st 467,530Pt ログ", "dim"),
            El("button", (0.037, 0.3177, 0.9259, 0.1042), "紫雲 清夏 nd 388,443Pt", "dim"),
            El("button", (0.037, 0.4302, 0.2056, 0.1042), "3rd", "dim"),
            El("button", (0.2426, 0.4302, 0.7204, 0.1042), "250,671Pt 有村麻央", "dim"),
            El("button", (0.037, 0.5427, 0.9259, 0.1042), "4th 篠澤広 155,519pt", "dim"),
            El("button", (0.037, 0.7677, 0.9259, 0.0656), "赤羽カオリ", "dim"),
            El("button", (0.0278, 0.8625, 0.2556, 0.0437), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.3519, 0.0583), "次へ", "primary"),
            El("text", (0.0426, 0.6771, 0.1481, 0.0615), "5th"),
            El("text", (0.2926, 0.6708, 0.2093, 0.0375), "春野 しおり"),
            El("text", (0.2963, 0.7135, 0.1963, 0.025), "138,062Pt"),
            El("text", (0.0278, 0.8385, 0.2278, 0.024), retry.FREE),
        ], time.time())

    monkeypatch.setattr(retry, "_claim_path", lambda *_: tmp_path / "unused-claim-run10.json")
    st = produce.ProduceState.from_dict(saved)
    st.campaign_parent = run_id
    guard = ProduceGuard()
    run = Fresh([run10_ranking_view(), run10_ranking_view()])
    later = asyncio.run(review_resume.recover(run, root, st, run_id, run10_ranking_view(), guard))
    assert st.retry_context is not None and st.retry_context.get("restriction") is None
    assert not st.retry_context["config"]["rules"]["partial"]
    assert {r["name"] for r in st.retry_context["config"]["rules"]["custom_instances"].values()} == {
        "エキサイト+", "シュプレヒコール+",
    }
    assert st.retry_context["passing_trace"]["rank"] == 1
    assert st.retry_context["passing_trace"]["score"] == 467530

    monkeypatch.setattr(
        retry, "_evaluate",
        lambda c, o: dict(
            retry=False, reason="keep: mean gain -2400.0", semantics="last",
            delta=-2400.0, lower_gain=-2700.0, midterm_included=True, current_evaluation=21600,
            score_is_bound=False, scenarios=[dict(ss_plus_probability=0.96, worse_probability=0.96)],
        ),
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, root, st, guard, later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次へ"
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "次へ").centre)
    assert guard.check_tap(fresh, "次へ", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "unused-claim-run10.json").exists()

    # Safety: if last_battle_spec['deck'] did NOT have a phantom copy (count == receipt['copies']),
    # an unresolved custom copy (e.g. genuine pile_texts conflict) must STILL fail closed.
    no_phantom = json.loads(json.dumps(saved))
    no_phantom["last_battle_spec"]["deck"].remove("エキサイト+")
    assert no_phantom["last_battle_spec"]["deck"].count("エキサイト+") == 2
    with pytest.raises(ValueError, match="training records changed"):
        review_resume.archived_review(root, produce.ProduceState.from_dict(no_phantom), no_phantom, allow_failed=True)

    # Safety: if a real copy was deleted (saved_deck count < receipt['copies']), fail closed.
    deleted = json.loads(json.dumps(saved))
    deleted["deck"].remove("エキサイト+")
    with pytest.raises(ValueError, match="training records changed"):
        review_resume.archived_review(root, produce.ProduceState.from_dict(deleted), deleted, allow_failed=True)


def test_w18_run12_overtracked_plus_and_dropped_plus_overcount_keeps_second_place_and_fails_closed(
    monkeypatch, tmp_path
):
    """Run #12 W18 (`20261225-101107-初-legend-葛城リーリヤ_白線_`):
    1. W14 card pick over-tracked a 3rd `本番前夜` as `本番前夜+` (`copies=3`), whereas the actual
       deck had `2× 本番前夜+` + `1× 本番前夜`, causing `incomplete final rules`.
    2. W18 opening `read_piles` read `山札` as `19/18` (`28/27`) due to a `+`-dropped scroll
       duplicate (`オトメゴコロ` alongside `オトメゴコロ+`).
    Archived review must deduplicate the unambiguous `+`-dropped overcount, resolve `本番前夜+`
    without losing any trained card, and keep 2nd place (`357,162Pt` -> `次へ`), while failing
    closed on real deletions, missing base-card balance, or ambiguous overcounts."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    root = CONFIG.data
    run_id = "20261225-101107-初-legend-葛城リーリヤ_白線_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        pytest.skip("local Run #12 20261225-101107 W18 run absent")
    saved = json.loads(source.read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete final rules",
    }

    def run12_ranking_view():
        return View([
            El("button", (0.037, 0.2052, 0.2056, 0.1104), "1st", "dim"),
            El("button", (0.2426, 0.2052, 0.7204, 0.1104), "紫雲 清夏 403,613 Pt", "dim"),
            El("button", (0.037, 0.3177, 0.9259, 0.1042), "葛城リーリヤ Znd 357,162Pt ログ", "dim"),
            El("button", (0.037, 0.4302, 0.2074, 0.1042), "3rd", "dim"),
            El("button", (0.2444, 0.4302, 0.7185, 0.1042), "256,378Pt 有村 麻央", "dim"),
            El("button", (0.037, 0.5427, 0.9259, 0.1042), "4th 篠澤広 135,611pt", "dim"),
            El("button", (0.037, 0.6552, 0.2074, 0.1042), "5th", "dim"),
            El("button", (0.2444, 0.6552, 0.7185, 0.1042), "春野 しおり 116,403 Pt", "dim"),
            El("button", (0.037, 0.7677, 0.9259, 0.0656), "赤羽カオリ", "dim"),
            El("button", (0.0278, 0.8625, 0.2556, 0.0437), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.3519, 0.0583), "次へ", "primary"),
            El("text", (0.0296, 0.8385, 0.2259, 0.024), retry.FREE),
        ], time.time())

    monkeypatch.setattr(retry, "_claim_path", lambda *_: tmp_path / "unused-claim-run12.json")
    st = produce.ProduceState.from_dict(saved)
    st.campaign_parent = run_id
    guard = ProduceGuard()
    run = Fresh([run12_ranking_view(), run12_ranking_view()])
    later = asyncio.run(review_resume.recover(run, root, st, run_id, run12_ranking_view(), guard))
    assert st.retry_context is not None and st.retry_context.get("restriction") is None
    assert len(st.retry_context["config"]["deck"]) == 27
    assert not st.retry_context["config"]["rules"]["partial"]
    assert {r["name"] for r in st.retry_context["config"]["rules"]["custom_instances"].values()} == {
        "本番前夜+", "オトメゴコロ+", "思い出し笑い+", "励まし+",
    }
    assert st.retry_context["passing_trace"]["rank"] == 2
    assert st.retry_context["passing_trace"]["score"] == 357162

    monkeypatch.setattr(
        retry, "_evaluate",
        lambda c, o: dict(
            retry=False, reason="keep: limiting recorded turns / resampled opponents, mean gain -680.5, SE 142.0, lower net gain -958.9",
            semantics="last", delta=-680.54, lower_gain=-958.87, midterm_included=True,
            current_evaluation=18846, score_is_bound=False,
            scenarios=[dict(ss_plus_probability=0.71, sss_probability=0.04, worse_probability=0.92)],
        ),
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, root, st, guard, later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次へ"
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "次へ").centre)
    assert guard.check_tap(fresh, "次へ", "keep_final")["decision"] == "allow"
    assert not (tmp_path / "unused-claim-run12.json").exists()

    # Safety 1: if a real copy of 本番前夜+ was deleted (saved_deck count < receipt['copies']), fail closed.
    deleted = json.loads(json.dumps(saved))
    deleted["deck"].remove("本番前夜+")
    with pytest.raises(ValueError, match="unverified initial inventory|training records changed"):
        review_resume.archived_review(root, produce.ProduceState.from_dict(deleted), deleted, allow_failed=True)

    # Safety 2: if saved_deck already had base 本番前夜 (so cfg_deck has no extra base copy to offset
    # the deficit), fail closed rather than masking a missing copy.
    no_base_offset = json.loads(json.dumps(saved))
    idx_other = no_base_offset["deck"].index("トキメキ")
    no_base_offset["deck"][idx_other] = "本番前夜"
    with pytest.raises(ValueError, match="unverified initial inventory|training records changed"):
        review_resume.archived_review(
            root, produce.ProduceState.from_dict(no_base_offset), no_base_offset, allow_failed=True,
        )

    # Safety 3: if tracked deck has an unseen card (base mismatch), _dedupe_dropped_plus_overcount
    # must refuse to repair the 28/27 overcount.
    unseen_tracked = json.loads(json.dumps(saved))
    unseen_tracked["deck"][0] = "魅惑のパフォーマンス+"
    with pytest.raises(ValueError, match="unverified initial inventory"):
        review_resume.archived_review(
            root, produce.ProduceState.from_dict(unseen_tracked), unseen_tracked, allow_failed=True,
        )


def test_stamina_advice_text_does_not_block_free_retry_and_real_shortage_still_blocks(monkeypatch, tmp_path):
    """Run #13 W18 Final (`不合格`): Asari-sensei's stamina advice bubble
    (`体力不足になってしまったみたいですね 体力配分に気をつけてみましょう`) must not false-trigger
    the `'不足'` payment block in `_payment(view)`, while genuine currency/ticket/attempt
    shortages (`ジュエル不足`, `再挑戦回数不足`, `チケット不足`, `コイン不足`, lone `不足`)
    remain strictly fail-closed."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    def run13_view(*extra, cost=retry.FREE):
        return View([
            El("button", (0.3222, 0.0979, 0.5815, 0.0542),
               "体力不足になってしまったみたいですね 体力配分に気をつけてみましょう", "secondary"),
            El("button", (0.037, 0.2052, 0.2037, 0.1042), "1st", "dim"),
            El("button", (0.2407, 0.2052, 0.7222, 0.1042), "花海咲季 393,372Pt", "dim"),
            El("text", (0.2944, 0.3354, 0.1741, 0.0323), "月村手毬"),
            El("text", (0.2926, 0.3729, 0.2019, 0.0312), "253,706Pt"),
            El("button", (0.037, 0.4302, 0.9259, 0.1073), "3rd 139,967Pt 葛城リーリヤ", "dim"),
            El("button", (0.037, 0.5427, 0.9259, 0.1073), "久我山ユリ fth 123,518Pt", "dim"),
            El("button", (0.0352, 0.6542, 0.2056, 0.1115), "5th", "dim"),
            El("button", (0.2407, 0.6542, 0.7222, 0.1115), "蔓日ユミ 119,328Pt", "dim"),
            El("button", (0.8315, 0.8052, 0.0963, 0.0271), "ログ", "secondary"),
            El("button", (0.0278, 0.8625, 0.2556, 0.0437), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.35, 0.0583), "次", "primary"),
            El("text", (0.0426, 0.1042, 0.2019, 0.0406), "不合格"),
            El("text", (0.2944, 0.7854, 0.1722, 0.0323), "花海 佑芽"),
            *([El("text", (0.0296, 0.8385, 0.2259, 0.024), cost)] if cost else []),
            *extra,
        ], time.time())

    # Positive: stamina advice + free daily retry badge returns free payment.
    v_free = run13_view()
    assert retry._payment(v_free) == {"currency": "free", "amount": 0, "display": retry.FREE}
    assert retry._control(v_free, False).text == "再挑戦"
    assert ProduceGuard().classify(v_free).dangerous is False

    # Positive: stamina advice + remaining retry count `あと3回` returns retry_allowance payment.
    v_paid = run13_view(cost="あと3回")
    assert retry._payment(v_paid) == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}

    # Negative: real resource/attempt shortages remain strictly blocked, even alongside `体力不足`.
    for bad in ("ジュエル不足", "再挑戦回数不足", "チケット不足", "コイン不足", "不足"):
        assert retry._payment(run13_view(_el("text", bad))) is None, bad
        assert retry._payment(run13_view(_el("text", bad), cost="あと3回")) is None, bad

    # Real Run #13 W18 archived review resume when local data exists:
    # repairs impossible opening `vi=98.84` -> `8.84` and authorizes free retry (`再挑戦`).
    root = CONFIG.data
    run_id = "20261225-162016-初-legend-花海佑芽_The_Rolling_Riceball_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        return
    saved = json.loads(source.read_text())
    monkeypatch.setattr(retry, "_claim_path", lambda *_: tmp_path / "unused-claim-run13.json")
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = produce.ProduceState.from_dict(saved)
    st.campaign_parent = run_id
    guard = ProduceGuard()
    run = Fresh([run13_view(), run13_view()])
    later = asyncio.run(review_resume.recover(run, root, st, run_id, run13_view(), guard))
    assert st.retry_context is not None and st.retry_context.get("restriction") is None
    assert st.retry_context["config"]["mults"] == {"vo": 8.33, "da": 10.97, "vi": 8.84}
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, root, st, guard, later, report))
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    assert report["retry_review"]["payment"] == {"currency": "free", "amount": 0, "display": retry.FREE}
    assert authorize(st, tmp_path, report, fresh, guard=guard)["payment"]["amount"] == 0


def test_clipped_failed_score_bound_uses_lowest_rival_and_trace_score(monkeypatch, tmp_path):
    """Wave 50E Bug 1: clipped `不合格` (`rank >= 4`, `score is None`) must bound
    `current_score_bound` by the lowest visible rival (`119,328`, NOT 3rd-place `139,967`)
    and by the verified final battle trace score (`93,285`) when available, recommending
    `retry_final` when `lower_gain > 0`."""
    from gk.agent.scene import El, View

    # Exact Run #13 W18 step-1 boxes where row 4 bottom (0.6489) and row 5 top (0.6469) touch by 0.002.
    def make_clipped_sixth_view():
        return View([
            El("button", (0.037, 0.2052, 0.2037, 0.1042), "1st", "dim"),
            El("button", (0.2407, 0.2052, 0.7222, 0.1042), "花海 咲季 393,372Pt", "dim"),
            El("text", (0.2944, 0.3354, 0.1759, 0.0333), "月村手毬"),
            El("text", (0.2926, 0.3729, 0.2019, 0.0312), "253,706Pt"),
            El("button", (0.037, 0.4302, 0.9259, 0.1042), "3rd 139,967Pt 葛城リーリヤ", "dim"),
            El("button", (0.037, 0.5427, 0.9259, 0.1062), "久我山ユリ th 123,518pt", "dim"),
            El("button", (0.0352, 0.6469, 0.2056, 0.1187), "5th", "dim"),
            El("button", (0.2407, 0.6469, 0.7222, 0.1187), "蔓日ユミ 119,328Pt", "dim"),
            El("button", (0.8315, 0.8052, 0.0963, 0.0271), "ログ", "secondary"),
            El("button", (0.0278, 0.8625, 0.2556, 0.0437), "再挑戦", "secondary"),
            El("button", (0.3259, 0.8562, 0.35, 0.0583), "次", "primary"),
            El("text", (0.0407, 0.1031, 0.2056, 0.0437), "不合格"),
            El("text", (0.2963, 0.7854, 0.1704, 0.0323), "花海 佑芽"),
            El("text", (0.0296, 0.8385, 0.2259, 0.024), retry.FREE),
        ], time.time())

    clipped_sixth_view = make_clipped_sixth_view()

    # 1. Without trace_score: `_sixth_below_rivals` tolerates the 2px box touch -> rank == 6;
    #    `_bound_failed_observation` bounds by 5th-place 119,328 (NOT 3rd-place 139,967).
    ctx_no_trace = {"character": "花海佑芽", "outcome": "不合格", "stats": [970, 1305, 1156]}
    obs_no_trace = retry._ranking(clipped_sixth_view, ctx_no_trace)
    assert obs_no_trace is not None and obs_no_trace["rank"] == 6 and obs_no_trace["score"] is None
    bounded_rival = retry._bound_failed_observation(dict(obs_no_trace, rank=4))
    assert bounded_rival["rank"] == 6 and bounded_rival["score_max"] == 119328

    # 2. With verified trace_score (93,285): rank == 6 and score_max == 93,285.
    ctx_trace = dict(ctx_no_trace, trace_score=93285)
    obs_trace = retry._ranking(clipped_sixth_view, ctx_trace)
    assert obs_trace is not None and obs_trace["rank"] == 6 and obs_trace["score_max"] == 93285

    # 3. Contradictory passing trace_score on 不合格 is ignored in favor of min(rivals).
    bounded_bad_trace = retry._bound_failed_observation(dict(obs_no_trace, rank=4), trace_score=200000)
    assert bounded_bad_trace["rank"] == 6 and bounded_bad_trace["score_max"] == 119328

    # 4. Full review flow passes bounded observation and recommends retry_final when lower_gain > 0.
    seen_obs = []
    def eval_bound(c, o):
        bounded = retry._bound_failed_observation(o, trace_score=c.get("trace_score"))
        seen_obs.append(bounded)
        assert bounded["rank"] == 6 and bounded["score_max"] == 93285
        return dict(
            retry=True, reason="retry: positive lower bound", semantics="last",
            delta=307.6, lower_gain=154.1, midterm_included=True,
            current_score_bound=93285, current_evaluation=10436, score_is_bound=True,
            scenarios=[{"ss_plus_probability": 0.0, "sss_probability": 0.0, "worse_probability": 0.08}],
        )

    monkeypatch.setattr(retry, "_evaluate", eval_bound)
    st = setup()
    st.idol = "花海佑芽【The Rolling Riceball】"
    st.retry_context["idol"] = st.idol
    st.retry_context["character"] = "花海佑芽"
    st.retry_context["outcome"] = "不合格"
    st.retry_context["trace_score"] = 93285
    report, fresh = plan(st, tmp_path, make_clipped_sixth_view(), make_clipped_sixth_view())
    assert seen_obs and seen_obs[0]["score_max"] == 93285
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    assert authorize(st, tmp_path, report, fresh)["payment"]["amount"] == 0


def test_failed_exit_retry_confirm_modal_free_retry_and_fail_closed_guards(monkeypatch, tmp_path):
    """Wave 50E Bug 2:
    - `再挑戦確認` failed-exit modal with verified `本日あと1回無料` (`free`, `amount=0`) and
      `final_retries_used == 0` plans tapping `再挑戦` with `ProduceGuard` `allow`.
    - Paid/jewel retry (`ジュエル` or `あと3回` without `本日あと1回無料`) or
      `final_retries_used >= 1` fails closed (`planned_tap = None`) and `ProduceGuard`
      keeps generic/paid `再挑戦` strictly blocked."""
    from gk.agent.scene import El, View

    def failed_exit_modal(*extra, free_badge=True, cost_text="あと3回"):
        els = [
            El("button", (0.037, 0.65, 0.7667, 0.049), "再挑戦確認", "dim"),
            El("text", (0.2148, 0.8771, 0.2444, 0.0312), "プロデュース"),
            El("text", (0.2852, 0.9031, 0.0907, 0.0312), "終了"),
            El("button", (0.5185, 0.875, 0.3556, 0.0635), "再挑戦", "secondary"),
            El("text", (0.0481, 0.1104, 0.2074, 0.05), "不合格"),
            El("text", (0.0778, 0.7385, 0.637, 0.024), "再挑戦が可能ですが本当に終了しますか?"),
            El("text", (0.0815, 0.7667, 0.7667, 0.024), "プロデュース終了を選択した場合は失敗となります"),
        ]
        if free_badge:
            els.append(El("button", (0.563, 0.8302, 0.2815, 0.0448), retry.FREE, "primary"))
        if cost_text:
            els.append(El("text", (0.6296, 0.9333, 0.1481, 0.025), cost_text))
        els.extend(extra)
        return View(els, time.time())

    def make_state(*, retries_used=0):
        st = setup()
        st.week = 18
        st.post_produce = True
        st.final_retries_used = retries_used
        st.retry_context["outcome"] = "不合格"
        st.retry_context["trace_score"] = 93285
        st.retry_context["observation"] = {
            "score": None, "rank": 4,
            "rivals": [393372, 253706, 139967, 123518, 119328],
            "semantics": "last", "pre_final_stats": [970, 1305, 1156],
            "midterm_score": 19162, "midterm_rank": 2, "rival_mult": 2.25,
        }
        return st

    class DummyRun:
        data_dir = tmp_path

    def pos_eval(c, o):
        assert o["rank"] == 6 and o["score_max"] == 93285
        return dict(
            retry=True, reason="retry: positive lower bound", semantics="last",
            delta=307.6, lower_gain=154.1, midterm_included=True,
            current_score_bound=93285, current_evaluation=10436, score_is_bound=True,
            scenarios=[{"ss_plus_probability": 0.0, "sss_probability": 0.0, "worse_probability": 0.08}],
        )

    monkeypatch.setattr(retry, "_evaluate", pos_eval)

    # 1. Verified FREE retry with final_retries_used == 0 plans `再挑戦` and passes ProduceGuard.
    guard = ProduceGuard()
    st_free = make_state(retries_used=0)
    v_free = failed_exit_modal()
    rep_free = asyncio.run(produce._scout_live_scene(DummyRun(), v_free, st_free, 16, guard))
    assert rep_free["screen"] == "setup_modal"
    assert rep_free["recommendation"]["action"] == "retry_final"
    tap = rep_free["planned_tap"]
    assert tap is not None and tap["label"] == "再挑戦" and tap["final_retry"] is True
    assert guard.check_tap(v_free, tap["label"], tap["reason"])["decision"] == "allow"
    # Generic unverified tap on `再挑戦` remains strictly blocked!
    with pytest.raises(GuardBlocked):
        guard.check_tap(v_free, "再挑戦", "retry")
    # Durable authorization consumes the single-use claim and increments final_retries_used.
    assert authorize(st_free, tmp_path, rep_free, v_free, guard=guard)["payment"]["amount"] == 0
    assert st_free.final_retries_used == 1

    # 2. Paid/jewel retry (`ジュエル`) fails closed (`planned_tap = None`) and guard blocks `再挑戦`.
    v_jewel = failed_exit_modal(El("text", (0.56, 0.83, 0.25, 0.04), "ジュエル50消費"), free_badge=False)
    rep_jewel = asyncio.run(produce._scout_live_scene(DummyRun(), v_jewel, make_state(retries_used=0), 16, ProduceGuard()))
    assert rep_jewel["planned_tap"] is None
    with pytest.raises(GuardBlocked):
        ProduceGuard().check_tap(v_jewel, "再挑戦", f"{retry.FAILED_EXIT_FREE_RETRY_REASON_PREFIX} (test)")

    # 3. Unmodalized paid retry (`あと3回` without `本日あと1回無料`) fails closed.
    v_paid = failed_exit_modal(free_badge=False, cost_text="あと3回")
    rep_paid = asyncio.run(produce._scout_live_scene(DummyRun(), v_paid, make_state(retries_used=0), 16, ProduceGuard()))
    assert rep_paid["planned_tap"] is None
    with pytest.raises(GuardBlocked):
        ProduceGuard().check_tap(v_paid, "再挑戦", f"{retry.FAILED_EXIT_FREE_RETRY_REASON_PREFIX} (test)")

    # 4. `final_retries_used >= 1` fails closed (`planned_tap = None`), even when `本日あと1回無料` is shown.
    st_used = make_state(retries_used=1)
    rep_used = asyncio.run(produce._scout_live_scene(DummyRun(), failed_exit_modal(), st_used, 16, ProduceGuard()))
    assert rep_used["planned_tap"] is None


def test_wave61o_retry_allowance_and_confirmation_modal_flow(monkeypatch, tmp_path):
    """Wave 61O: `再挑戦` is never jewel-spending; 0 or 1 retry per produce is allowed
    when EV-positive on `あと[1-9]回` (no `本日あと1回無料` badge), and the subsequent
    `再挑戦確認` confirmation modal (in-game ticket modal or remaining-count modal)
    cleanly confirms while jewel/blocked/0-left/multi-ticket screens strictly fail closed."""
    from gk.agent.scene import El, View

    def ingame_ticket_modal(*extra, before="239", after="238", left="3/3"):
        els = [
            El("button", (0.037, 0.4198, 0.7667, 0.049), "再挑戦確認", "dim"),
            El("button", (0.0815, 0.7635, 0.2074, 0.0292), "所持", "primary"),
            El("text", (0.4037, 0.7615, 0.0926, 0.0302), before),
            El("icon", (0.6611, 0.7167, 0.0926, 0.074), after),
            El("button", (0.0815, 0.8052, 0.2981, 0.0292), "残り再挑戦回数", "primary"),
            El("text", (0.6056, 0.8021, 0.0852, 0.0323), left),
            El("button", (0.1278, 0.876, 0.3537, 0.0625), "X キャンセル", "secondary"),
            El("button", (0.5204, 0.8781, 0.3556, 0.0583), "決定", "primary"),
            El("text", (0.087, 0.4969, 0.7926, 0.0208), "再挑戦チケットを消費して、試験に再挑戦しますか?"),
            El("text", (0.0889, 0.5208, 0.7981, 0.0208), "スキルカードを引く順番やライバルの行動が再抽選さ"),
            El("text", (0.0833, 0.5406, 0.1111, 0.026), "れます"),
            El("text", (0.087, 0.5646, 0.7704, 0.025), "プロデュース終了を選択した場合は失敗となります"),
            El("text", (0.3556, 0.6156, 0.2426, 0.024), "再挑戦チケット"),
            *extra,
        ]
        return View(els, time.time())

    def remaining_count_modal(*extra, rem="あと3回"):
        els = [
            El("dialog", (0.1, 0.45, 0.8, 0.05), "再挑戦確認", ""),
            El("text", (0.2, 0.58, 0.6, 0.04), "最終試験を再挑戦しますか？"),
            El("text", (0.2, 0.65, 0.2, 0.03), rem),
            El("button", (0.12, 0.88, 0.3, 0.05), "キャンセル", "secondary"),
            El("button", (0.55, 0.88, 0.3, 0.05), "決定", "primary"),
            *extra,
        ]
        return View(els, time.time())

    monkeypatch.setattr(retry, "_evaluate", forecast)

    # 1. exam_ranking with `あと3回` -> retry_final -> in-game `再挑戦確認` ticket modal -> confirm.
    st = setup()
    rep1, fresh1 = plan(st, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert rep1["recommendation"]["action"] == "retry_final"
    assert rep1["planned_tap"]["label"] == "再挑戦"
    assert authorize(st, tmp_path, rep1, fresh1)["payment"] == {
        "currency": "retry_allowance", "amount": 1, "display": "あと3回",
    }
    assert st.final_retries_used == 1
    assert st.retry_context is not None and st.retry_context.get("pending_ticket") is True

    rep2, fresh2 = plan(st, tmp_path, ingame_ticket_modal(), ingame_ticket_modal())
    assert rep2["recommendation"]["action"] == "confirm_final_ticket"
    assert rep2["planned_tap"]["label"] == "決定"
    assert rep2["planned_tap"]["final_retry"] is True
    assert authorize(st, tmp_path, rep2, fresh2)["phase"] == "confirm"
    assert st.retry_context is None
    assert len(list((tmp_path / "produce/retries").glob("*.json"))) == 2

    # 2. Chained segment with the same campaign_origin cannot retry a 2nd time (in-memory or via claim).
    st_chained = setup()
    st_chained.run_id = "chained-segment"
    st_chained.campaign_parent = "segment"
    st_chained.final_retries_used = 0
    assert retry.retries_used(tmp_path, st_chained) == 1
    rep_second, _ = plan(st_chained, tmp_path, ranking("あと2回"), ranking("あと2回"))
    assert rep_second["planned_tap"] is None

    # 3. Remaining-count `再挑戦確認` modal (`あと3回`, no ticket text) confirms cleanly on a fresh origin.
    st3 = setup()
    st3.campaign_origin = "origin-rem-modal"
    st3.retry_context["origin"] = st3.campaign_origin
    r3_1, f3_1 = plan(st3, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert authorize(st3, tmp_path, r3_1, f3_1)["phase"] == "request"
    r3_2, f3_2 = plan(st3, tmp_path, remaining_count_modal(), remaining_count_modal())
    assert r3_2["recommendation"]["action"] == "confirm_final_ticket"
    assert r3_2["planned_tap"]["label"] == "決定"
    assert authorize(st3, tmp_path, r3_2, f3_2)["phase"] == "confirm"

    # 4. Jewel / blocked / 0-balance / 0-left / multi-ticket confirmation modals strictly fail closed.
    for bad_modal in (
        ingame_ticket_modal(El("text", (0.2, 0.68, 0.3, 0.03), "ジュエル50消費")),
        ingame_ticket_modal(El("text", (0.2, 0.68, 0.3, 0.03), "購入")),
        ingame_ticket_modal(El("text", (0.2, 0.68, 0.3, 0.03), "課金")),
        ingame_ticket_modal(before="0", after="0"),
        ingame_ticket_modal(before="239", after="237"),
        ingame_ticket_modal(left="0/3"),
        remaining_count_modal(El("text", (0.2, 0.7, 0.3, 0.03), "ジュエル")),
        remaining_count_modal(rem="あと0回"),
    ):
        st_bad = setup()
        st_bad.campaign_origin = "origin-bad-modal"
        st_bad.retry_context["origin"] = st_bad.campaign_origin
        st_bad.retry_context.update(
            pending_ticket=True,
            sent=time.time() - 1,
            decision=forecast({"config": {}}, {"semantics": "last"}),
            observation={"rank": 3, "score": 175135, "rivals": [384400, 207000, 78400, 56626]},
            payment={"currency": "retry_allowance", "amount": 1, "display": "あと3回"},
            summary="positive",
        )
        rep_bad, _ = plan(st_bad, tmp_path, bad_modal, bad_modal)
        assert rep_bad["recommendation"]["action"] == "stop_final_retry"
        assert rep_bad["planned_tap"] is None


def test_wave67n_rival_name_with_yen_kanji_does_not_block_retry_and_prices_stay_blocked(monkeypatch, tmp_path):
    """Run #26 W18 Final (`20261229-101534-初-legend-氷渡香名江_メタモルフォーゼ_`, step 52):
    Rival NPC name `高円寺レイ` contains the kanji `円` and must NOT false-trigger the
    real-money currency guard in `final_retry._has_blocked_text`, while actual JPY prices,
    jewel/shop cues, `あと0回`, missing/detached `あとN回` badges, and disabled `再挑戦`
    buttons remain strictly fail-closed."""
    import copy
    from pathlib import Path
    from gk.agent import review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    saved_scene = Path("/tmp/run26_meta_paused11_scene.json")
    if saved_scene.exists():
        base_payload = json.loads(saved_scene.read_text())["payload"]
    else:
        base_payload = {
            "ms": 379, "size": [540, 960], "misses": 17,
            "elements": [
                {"kind": "button", "box": [0.037, 0.3177, 0.9259, 0.1042], "text": "氷渡 香名江 nd 282,792pt ログ", "score": 0.935, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.4302, 0.2074, 0.1042], "text": "3rd", "score": 0.947, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.4302, 0.7185, 0.1042], "text": "前原まりな 263,993Pt", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.5427, 0.9259, 0.1042], "text": "赤羽カオリ fth 138,129Pt", "score": 0.989, "state": "dim"},
                {"kind": "button", "box": [0.0222, 0.6469, 0.2204, 0.1208], "text": "5th", "score": 0.969, "state": "dim"},
                {"kind": "button", "box": [0.2426, 0.6469, 0.2796, 0.1208], "text": "春野 しおり 129,855Pt", "score": 0.938, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.7677, 0.9259, 0.0656], "text": "蓮田なな", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8615, 0.2556, 0.0448], "text": "再挑戦", "score": 0.924, "state": "secondary"},
                {"kind": "button", "box": [0.3259, 0.8562, 0.3519, 0.0583], "text": "次", "score": 1.0, "state": "primary"},
                {"kind": "text", "box": [0.1759, 0.1292, 0.0389, 0.0156], "text": "位", "score": 1.0},
                {"kind": "text", "box": [0.2926, 0.2198, 0.2056, 0.0375], "text": "高円寺レイ", "score": 1.0},
                {"kind": "text", "box": [0.0463, 0.2344, 0.1426, 0.0563], "text": "1st", "score": 0.967},
                {"kind": "text", "box": [0.2963, 0.2635, 0.1963, 0.025], "text": "396,912Pt", "score": 0.981},
                {"kind": "text", "box": [0.0278, 0.8375, 0.1241, 0.026], "text": "あと3回", "score": 0.994},
            ],
        }

    def run26_view(*extra, badge="あと3回", badge_box=None, retry_state="secondary"):
        payload = copy.deepcopy(base_payload)
        payload["ts"] = time.time()
        els = []
        for e in payload["elements"]:
            if e.get("text") == "あと3回":
                if badge is None:
                    continue
                e = dict(e, text=badge)
                if badge_box is not None:
                    e["box"] = list(badge_box)
            elif e.get("text") == "再挑戦":
                e = dict(e, state=retry_state)
            els.append(e)
        for ex in extra:
            els.append({
                "kind": ex.kind, "box": list(ex.box), "text": ex.text,
                "score": 1.0, **({"state": ex.state} if ex.state else {}),
            })
        payload["elements"] = els
        return produce._as_view(payload)

    guard = ProduceGuard()
    v_ok = run26_view()
    assert guard.classify(v_ok).dangerous is False
    assert retry._payment(v_ok) == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}
    btn = retry._control(v_ok, False)
    assert btn is not None and btn.text == "再挑戦"

    # Negative fail-closed checks:
    # 1) `あと0回` or missing badge or detached badge not above `再挑戦`.
    assert retry._payment(run26_view(badge="あと0回")) is None
    assert retry._payment(run26_view(badge=None)) is None
    assert retry._payment(run26_view(badge_box=[0.70, 0.12, 0.1241, 0.026])) is None
    assert retry._payment(run26_view(badge_box=[0.0278, 0.92, 0.1241, 0.026])) is None

    # 2) Disabled `再挑戦` button fails closed in both `_control` and `_payment`.
    for bad_state in ("dim", "disabled"):
        v_dis = run26_view(retry_state=bad_state)
        assert retry._control(v_dis, False) is None
        assert retry._payment(v_dis) is None

    # 3) Jewel / shop / billing / JPY price cues remain strictly blocked.
    for bad_cue in ("ジュエル50", "ジュエル", "購入", "ショップ", "課金",
                    "120円", "1,200円", "0円", "円", "¥120", "￥500", "円税込"):
        v_bad = run26_view(El("text", (0.2, 0.72, 0.3, 0.03), bad_cue))
        assert retry._payment(v_bad) is None, bad_cue

    # 4) Positive synthetic replay (works in any environment without live data):
    #    plans `retry_final` tapping `再挑戦` and authorizes cleanly.
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st_syn = setup()
    st_syn.idol = "氷渡香名江【メタモルフォーゼ】"
    st_syn.retry_context["idol"] = st_syn.idol
    st_syn.retry_context["character"] = "氷渡香名江"
    rep_syn, fresh_syn = plan(st_syn, tmp_path, run26_view(), run26_view())
    assert rep_syn["recommendation"]["action"] == "retry_final"
    assert rep_syn["planned_tap"]["label"] == "再挑戦"
    assert rep_syn["planned_tap"]["final_retry"] is True
    audit_syn = authorize(st_syn, tmp_path, rep_syn, fresh_syn, guard=guard)
    assert audit_syn["decision"] == "allow"
    assert audit_syn["payment"] == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}

    # 5) Real Run #26 W18 archived review resume in isolated `tmp_path` when local data exists:
    root = CONFIG.data
    run_id = "20261229-101534-初-legend-氷渡香名江_メタモルフォーゼ_"
    source = root / "produce/runs" / f"{run_id}.json"
    if not source.exists():
        return
    saved = json.loads(source.read_text())
    claim_unused = tmp_path / "unused-claim-run26.json"
    monkeypatch.setattr(retry, "_claim_path", lambda *_: claim_unused)
    st = produce.ProduceState.from_dict(saved)
    st.campaign_parent = run_id
    st.post_produce = False
    run = Fresh([run26_view(), run26_view()])
    later = asyncio.run(review_resume.recover(run, root, st, run_id, run26_view(), guard))
    assert st.retry_context is not None and st.retry_context.get("restriction") is None
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, root, st, guard, later, report))
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    assert report["retry_review"]["payment"] == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}
    audit = authorize(st, tmp_path, report, fresh, guard=guard)
    assert audit["decision"] == "allow"
    assert claim_unused.exists()


def test_wave72q_ticket_confirm_modal_blurred_bg_and_resume(monkeypatch, tmp_path):
    """Wave 72Q: Blurred background stamina advice above `再挑戦確認` (OCR-garbled
    `体不足になってしまったたいですね`) must not false-trigger the `不足` guard on a
    verified `再挑戦チケット` (`267 → 266`, `3/3`) confirmation modal, while jewel/shop/
    missing-ticket/wrong-decrement/zero-or-missing-remaining cues inside the modal remain
    strictly fail-closed, and `review_resume.confirm_free` resumes a reserved ticket modal."""
    from pathlib import Path
    from gk.agent import review_resume
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    def paused15_modal(*extra, bg="体不足になってしまったたいですね 体力配分にをつてまう",
                       before="267", after="266", left="3/3", include_ticket=True,
                       include_left_ratio=True):
        els = [
            El("button", (0.3315, 0.1104, 0.6074, 0.051), bg, "secondary"),
            El("button", (0.037, 0.4188, 0.7667, 0.05), "再挑戦確認", "dim"),
            El("button", (0.0815, 0.7625, 0.2074, 0.0292), "所持", "primary"),
            El("button", (0.0815, 0.8042, 0.2981, 0.0292), "残り再挑戦回数", "primary"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "X キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.3519, 0.0583), "決定", "primary"),
            El("text", (0.0519, 0.1115, 0.2019, 0.0479), "不合格"),
            El("text", (0.087, 0.4969, 0.7926, 0.0208), "再挑戦チケットを消費して、試験に再挑戦しますか?"),
            El("text", (0.087, 0.5198, 0.7981, 0.0208), "スキルカードを引く順番やライバルの行動が再抽選さ"),
            El("text", (0.0833, 0.5406, 0.1111, 0.026), "れます"),
            El("text", (0.0889, 0.5646, 0.7667, 0.024), "プロデュース終了を選択した場合は失敗となります"),
            El("text", (0.4019, 0.7604, 0.0944, 0.0302), before),
            El("text", (0.5667, 0.7656, 0.0389, 0.0177), "→"),
            El("text", (0.6593, 0.7604, 0.0944, 0.0302), after),
        ]
        if include_ticket:
            els.append(El("text", (0.3556, 0.6135, 0.2426, 0.025), "再挑戦チケット"))
        if include_left_ratio and left is not None:
            els.append(El("text", (0.6037, 0.801, 0.087, 0.0323), left))
        els.extend(extra)
        return View(els, time.time())

    guard = ProduceGuard()

    # 1. Garbled background `体不足` above modal header verifies cleanly.
    v_ok = paused15_modal()
    verified = retry._ticket_confirm_dialog(v_ok)
    assert verified is not None
    assert verified[0].text == "決定"
    assert verified[1] == {
        "currency": "item-produce_continue-1",
        "amount": 1,
        "display": "再挑戦チケット",
        "balance": 267,
    }
    assert retry._payment(v_ok) == verified[1]
    assert retry._control(v_ok, True) is verified[0]
    assert not guard.classify(v_ok).dangerous

    # 2. Full synthetic request -> ticket confirm flow with garbled background.
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    rep1, fresh1 = plan(st, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert rep1["recommendation"]["action"] == "retry_final"
    assert authorize(st, tmp_path, rep1, fresh1, guard=guard)["phase"] == "request"
    rep2, fresh2 = plan(st, tmp_path, paused15_modal(), paused15_modal())
    assert rep2["recommendation"]["action"] == "confirm_final_ticket"
    assert rep2["planned_tap"]["label"] == "決定"
    assert rep2["planned_tap"]["final_retry"] is True
    assert authorize(st, tmp_path, rep2, fresh2, guard=guard)["phase"] == "confirm"

    # 3. Fail-closed negatives inside the modal: jewel/billing/shop/insufficient,
    #    missing ticket label, non-1 decrement, zero/missing remaining retries.
    for bad_cue in ("ジュエル", "ジュエル50", "購入", "ショップ", "有償", "課金",
                    "チケット不足", "不足", "120円", "¥500", "あと0回"):
        v_bad = paused15_modal(El("text", (0.2, 0.68, 0.3, 0.03), bad_cue))
        assert retry._ticket_confirm_dialog(v_bad) is None, bad_cue
        assert retry._payment(v_bad) is None, bad_cue

    for bad_modal in (
        paused15_modal(include_ticket=False),
        paused15_modal(before="267", after="267"),
        paused15_modal(before="267", after="265"),
        paused15_modal(before="0", after="0"),
        paused15_modal(left="0/3"),
        paused15_modal(include_left_ratio=False),
    ):
        assert retry._ticket_confirm_dialog(bad_modal) is None
        assert retry._payment(bad_modal) is None

    # 4. Shared `modal_payment_matches` helper checks.
    assert retry.modal_payment_matches(
        {"currency": "retry_allowance", "amount": 1, "display": "あと3回"},
        {"currency": "item-produce_continue-1", "amount": 1, "display": "再挑戦チケット", "balance": 267},
    )
    assert not retry.modal_payment_matches(
        {"currency": "free", "amount": 0, "display": retry.FREE},
        {"currency": "item-produce_continue-1", "amount": 1, "display": "再挑戦チケット", "balance": 267},
    )
    assert not retry.modal_payment_matches(
        {"currency": "item-produce_continue-1", "amount": 1, "balance": 267},
        {"currency": "item-produce_continue-1", "amount": 1, "balance": 266},
    )

    # 5. Saved-frame `/tmp/speedrun_paused15_scene.json` + live China run resume replay (read-only).
    saved_scene = Path("/tmp/speedrun_paused15_scene.json")
    if saved_scene.exists():
        raw = json.loads(saved_scene.read_text())
        payload = raw["payload"]

        def paused15_view(ts):
            return View(
                [El(e["kind"], tuple(e["box"]), e.get("text", ""), e.get("state", "")) for e in payload["elements"]],
                ts,
            )

        v_disk = paused15_view(time.time())
        assert retry._payment(v_disk) == {
            "currency": "item-produce_continue-1",
            "amount": 1,
            "display": "再挑戦チケット",
            "balance": 267,
        }
        assert not guard.classify(v_disk).dangerous

        root = CONFIG.data
        cid = "20261230-154759-初-legend-倉本千奈_Wonder_Scale_"
        run_file = root / "produce/runs" / f"{cid}.json"
        if run_file.exists():
            saved_run = json.loads(run_file.read_text())
            claim_path = retry._claim_path(root, saved_run["campaign_origin"])
            if claim_path.exists():
                claim_copy = tmp_path / "wave72q-claim.json"
                claim_copy.write_text(claim_path.read_text())
                monkeypatch.setattr(retry, "_claim_path", lambda *_: claim_copy)
                st_live = produce.ProduceState.from_dict(saved_run)
                st_live.run_id = "wave72q-replay"
                st_live.dry_run = False
                st_live.campaign_parent = cid
                st_live.post_produce = False

                class LiveReplayRun:
                    async def scene(self, pred, what="", timeout=18):
                        v = paused15_view(time.time())
                        assert pred(v)
                        return v

                first = paused15_view(time.time() - 2.0)
                later = asyncio.run(review_resume.confirm_free(LiveReplayRun(), root, st_live, cid, first, guard))
                assert st_live.retry_context and st_live.retry_context.get("pending_ticket") is True
                report = {
                    "screen": "setup_modal",
                    "screen_info": {"cues": ["再挑戦確認"], "summary": "再挑戦確認"},
                    "parsed": {},
                    "recommendation": None,
                    "planned_tap": None,
                }
                fresh = asyncio.run(retry.review(LiveReplayRun(), root, st_live, guard, later, report))
                assert report["recommendation"]["action"] == "confirm_final_ticket"
                assert report["planned_tap"]["label"] == "決定"
                assert report["planned_tap"]["final_retry"] is True
                assert not guard.classify(fresh).dangerous
                # Also verify `authorize` writes `.confirmation.json` in isolated `tmp_path`.
                audit = authorize(st_live, tmp_path, report, fresh, guard=guard)
                assert audit["phase"] == "confirm"
                assert claim_copy.with_suffix(".confirmation.json").exists()


def test_wave72r_failed_exit_modal_button_and_resume(tmp_path):
    """Wave 72R: Post-retry failed-exit `再挑戦確認` modal (`あと2回`, `button("プロデュース")`
    with OCR dropping 2nd line `終了`) must plan the anchored left-footer `プロデュース`
    button (NEVER the warning body text at y=0.7787 and NEVER `再挑戦`), resume cleanly
    via `campaign_state.restore` + `review_resume.recover_failed_exit_dismiss`, and fail
    closed on passing exams, danger/jewel overlays, missing footer button, or unspent free retries."""
    from pathlib import Path
    from gk.agent import campaign_state, review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    guard = ProduceGuard()

    def make_paused16_view(ts, *extra, include_btn=True, include_failed=True, free_badge=False):
        els = [
            El("button", (0.037, 0.65, 0.7667, 0.049), "再挑戦確認", "dim"),
            El("text", (0.613, 0.9333, 0.1593, 0.025), "あと2回"),
            El("text", (0.6593, 0.8885, 0.1352, 0.0333), "再挑戦"),
            El("text", (0.0648, 0.2427, 0.1333, 0.0521), "1st"),
            El("text", (0.0778, 0.7385, 0.637, 0.024), "再挑戦が可能ですが本当に終了しますか?"),
            El("text", (0.0815, 0.7667, 0.7667, 0.024), "プロデュース終了を選択した場合は失敗となります"),
        ]
        if include_failed:
            els.append(El("text", (0.0481, 0.1104, 0.2074, 0.049), "不合格"))
        if include_btn:
            els.append(El("button", (0.1259, 0.875, 0.3556, 0.0625), "プロデュース", "secondary"))
        if free_badge:
            els.append(El("button", (0.563, 0.8302, 0.2815, 0.0448), retry.FREE, "primary"))
            els.append(El("button", (0.5185, 0.875, 0.3556, 0.0625), "再挑戦", "secondary"))
        els.extend(extra)
        return View(els, ts)

    class DummyRun:
        service = None
        data_dir = tmp_path

        def __init__(self, next_view=None):
            self._next = next_view

        async def scene(self, pred, what="", timeout=18):
            assert self._next is not None and pred(self._next)
            return self._next

    # 1. Left-footer `button("プロデュース")` is planned (NOT warning body text at y=0.7787).
    v1 = make_paused16_view(1000.0)
    assert retry.is_failed_exit_modal(v1) is True
    assert retry.failed_exit_free_modal(v1) is None
    st = setup()
    st.week = 18
    st.post_produce = True
    st.final_retries_used = 1
    rep = asyncio.run(produce._scout_live_scene(DummyRun(), v1, st, 8, guard))
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"] == {"action": "dismiss_setup_modal", "modal": "再挑戦確認", "capability": {"kind": "advance_result"}}
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "プロデュース"
    assert tap["point"][0] == pytest.approx(0.1259 + 0.3556 / 2, abs=1e-4)
    assert tap["point"][1] == pytest.approx(0.875 + 0.0625 / 2, abs=1e-4)
    assert guard.check_tap(v1, tap["label"], tap["reason"])["decision"] == "allow"

    # 2. Missing footer button: warning body text alone MUST NOT be tapped.
    v_no_btn = make_paused16_view(1001.0, include_btn=False)
    rep_no_btn = asyncio.run(produce._scout_live_scene(DummyRun(), v_no_btn, st, 8, guard))
    assert rep_no_btn["planned_tap"] is None

    # 3. Fail-closed negatives for `is_failed_exit_modal` and danger/jewel screen.
    v_pass = make_paused16_view(1002.0, El("text", (0.0481, 0.1104, 0.2074, 0.049), "合格"), include_failed=False)
    assert retry.is_failed_exit_modal(v_pass) is False
    v_dlg = make_paused16_view(1003.0, El("dialog", (0.1, 0.4, 0.8, 0.2), "確認"))
    assert retry.is_failed_exit_modal(v_dlg) is False
    v_jewel = make_paused16_view(1004.0, El("text", (0.56, 0.83, 0.25, 0.04), "ジュエル50消費"))
    rep_jewel = asyncio.run(produce._scout_live_scene(DummyRun(), v_jewel, st, 8, guard))
    assert rep_jewel["planned_tap"] is None
    with pytest.raises(GuardBlocked):
        guard.check_tap(v_jewel, "再挑戦", "retry")

    # 4. `campaign_state._pending_failed_exit_modal` + `review_resume.recover_failed_exit_dismiss`.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    seg_id = "20261230-160907-初-legend-test"
    saved_row = {
        "run_id": seg_id,
        "status": "stopped",
        "dry_run": False,
        "scenario": "初",
        "difficulty": "legend",
        "idol": st.idol,
        "week": 18,
        "total_weeks": 18,
        "post_produce": True,
        "final_retries_used": 1,
        "campaign_origin": st.campaign_origin,
        "campaign_parent": None,
        "campaign_sources": [],
        "started_at": 900.0,
        "updated_at": 999.0,
        "last_battle_spec": {"kind": "final", "week": 18},
        "history": [
            {"screen": "exam_ranking", "recommendation": {"action": "advance_exam_ranking", "failed": True},
             "planned_tap": {"label": "次", "point": [0.5, 0.88]}},
            {"screen": "exam_ranking", "recommendation": {"action": "wait_exam_transition"}, "planned_tap": None},
            {"screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
             "planned_tap": None},
        ],
    }
    assert campaign_state._pending_failed_exit_modal(saved_row) is True
    assert campaign_state._pending_failed_exit_modal(dict(saved_row, final_retries_used=2)) is False
    bad_pass_row = dict(
        saved_row,
        history=[
            {"screen": "exam_ranking", "final_retry": {"observed": {"rank": 2}},
             "recommendation": {"action": "advance_exam_ranking", "failed": False}},
            {"screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
             "planned_tap": None},
        ],
    )
    assert campaign_state._pending_failed_exit_modal(bad_pass_row) is False

    (runs_dir / f"{seg_id}.json").write_text(json.dumps(saved_row, ensure_ascii=False))
    st_res = produce.ProduceState(run_id="wave72r-resume", scenario="初", difficulty="legend", dry_run=False)
    st_res.idol = st.idol
    st_res.campaign_origin = st.campaign_origin
    st_res.campaign_parent = seg_id
    st_res.final_retries_used = 1
    v2 = make_paused16_view(1005.0)
    later = asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v2), tmp_path, st_res, seg_id, v1, guard))
    assert later is v2 and st_res.post_produce is True and st_res.retry_context is None

    # Must fail closed on passing exam, jewel overlay, changed second frame, or unspent free retry.
    with pytest.raises(ValueError, match="failed-exit modal not verified"):
        asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v2), tmp_path, st_res, seg_id, v_pass, guard))
    with pytest.raises(ValueError, match="failed-exit modal not verified"):
        asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v2), tmp_path, st_res, seg_id, v_jewel, guard))
    with pytest.raises(ValueError, match="failed-exit modal changed"):
        asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v_pass), tmp_path, st_res, seg_id, v1, guard))
    st_free0 = produce.ProduceState(run_id="wave72r-free0", scenario="初", difficulty="legend", dry_run=False)
    st_free0.idol = st.idol
    st_free0.campaign_origin = st.campaign_origin
    st_free0.campaign_parent = seg_id
    st_free0.final_retries_used = 0
    v_free = make_paused16_view(1006.0, free_badge=True)
    with pytest.raises(ValueError, match="free retry available"):
        asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v_free), tmp_path, st_free0, seg_id, v_free, guard))

    # 5. Saved-frame `/tmp/speedrun_paused16_scene.json` + read-only live China run replay
    # (copied into `tmp_path` so later live runs in `CONFIG.data` never break `restore`).
    saved_scene = Path("/tmp/speedrun_paused16_scene.json")
    if saved_scene.exists():
        raw = json.loads(saved_scene.read_text())
        payload = raw["payload"]
        v_disk1 = View.parse(payload)
        v_disk2 = View.parse(dict(payload, ts=payload["ts"] + 1.0))
        root = CONFIG.data
        cid = "20261230-160907-初-legend-倉本千奈_Wonder_Scale_"
        run_file = root / "produce/runs" / f"{cid}.json"
        if run_file.exists():
            iso_root = tmp_path / "wave72r_live"
            iso_runs = iso_root / "produce" / "runs"
            iso_runs.mkdir(parents=True, exist_ok=True)
            saved_live = json.loads(run_file.read_text())
            (iso_runs / f"{cid}.json").write_text(run_file.read_text())
            for src_id in saved_live.get("campaign_sources") or ():
                src_file = root / "produce/runs" / f"{src_id}.json"
                if src_file.exists():
                    (iso_runs / f"{src_id}.json").write_text(src_file.read_text())
            claim_src = retry._claim_path(root, saved_live["campaign_origin"])
            if claim_src.exists():
                claim_dst = retry._claim_path(iso_root, saved_live["campaign_origin"])
                claim_dst.parent.mkdir(parents=True, exist_ok=True)
                claim_dst.write_text(claim_src.read_text())
            st_live = produce.ProduceState(run_id="wave72r-live-replay", scenario="初", difficulty="legend", dry_run=False)
            campaign_state.restore(iso_root, st_live, expected_id=cid)
            assert st_live.campaign_parent == cid
            later_live = asyncio.run(
                review_resume.recover_failed_exit_dismiss(DummyRun(v_disk2), iso_root, st_live, cid, v_disk1, guard)
            )
            rep_live = asyncio.run(produce._scout_live_scene(DummyRun(), later_live, st_live, 8, guard))
            assert rep_live["screen"] == "setup_modal"
            assert rep_live["recommendation"] == {"action": "dismiss_setup_modal", "modal": "再挑戦確認", "capability": {"kind": "advance_result"}}
            assert rep_live["planned_tap"]["label"] == "プロデュース"
            assert rep_live["planned_tap"]["point"][0] == pytest.approx(0.3037, abs=0.002)
            assert rep_live["planned_tap"]["point"][1] == pytest.approx(0.90625, abs=0.002)
            assert guard.check_tap(later_live, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"


def test_wave73c_failed_exit_x_button_and_transition_resume(tmp_path):
    """Wave 73C: Failed-exit `再挑戦確認` modal (`あと3回`, `retries_used == 0`, no free badge)
    where the left footer button OCRs with a leading icon prefix (`X プロデュース 終了`,
    `× プロデュース終了`, `メプロデース終了`) must preserve the raw `button` label so
    `_anchored_tap()` and `_scout_live_scene()` plan it cleanly (`ProduceGuard == 'allow'`),
    and `campaign_state._pending_failed_exit_modal()` must tolerate a transition `setup_modal`
    frame with `recommendation=None` while failing closed on unrelated modals, passing exams,
    jewel overlays, or unspent free retries."""
    from pathlib import Path
    from gk.agent import campaign_state, review_resume
    from gk.agent.scene import El, View
    from gk.config import CONFIG

    guard = ProduceGuard()

    def make_paused28_view(ts, *extra, left_label="X プロデュース 終了", include_failed=True, free_badge=False):
        els = [
            El("button", (0.037, 0.65, 0.7667, 0.049), "再挑戦確認", "dim"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), left_label, "secondary"),
            El("button", (0.5185, 0.875, 0.3556, 0.0625), "再挑戦", "secondary"),
            El("text", (0.0574, 0.2375, 0.1463, 0.0615), "1st"),
            El("text", (0.0778, 0.7385, 0.637, 0.024), "再挑戦が可能ですが本当に終了しますか?"),
            El("text", (0.0815, 0.7656, 0.7648, 0.024), "プロデュース終了を選択した場合は失敗となります"),
            El("text", (0.6296, 0.9333, 0.1407, 0.025), "あと3回"),
        ]
        if include_failed:
            els.append(El("text", (0.0481, 0.1104, 0.2056, 0.05), "不合格"))
        if free_badge:
            els.append(El("button", (0.563, 0.8302, 0.2815, 0.0448), retry.FREE, "primary"))
        els.extend(extra)
        return View(els, ts)

    class DummyRun:
        service = None
        data_dir = tmp_path

        def __init__(self, next_view=None):
            self._next = next_view

        async def scene(self, pred, what="", timeout=18):
            assert self._next is not None and pred(self._next)
            return self._next

    st = setup()
    st.week = 18
    st.post_produce = True
    st.final_retries_used = 0

    # 1. Leading icon-prefix variants on real left-footer `button` preserve exact label & anchor.
    for left_label in ("X プロデュース 終了", "× プロデュース終了", "メプロデース終了"):
        v = make_paused28_view(2000.0, left_label=left_label)
        assert retry.is_failed_exit_modal(v) is True
        assert retry.failed_exit_free_modal(v) is None
        rep = asyncio.run(produce._scout_live_scene(DummyRun(), v, st, 8, guard))
        assert rep["screen"] == "setup_modal"
        assert rep["recommendation"] == {"action": "dismiss_setup_modal", "modal": "再挑戦確認", "capability": {"kind": "advance_result"}}
        tap = rep["planned_tap"]
        assert tap is not None
        assert tap["label"] == left_label
        assert produce._anchored_tap(v, tap) is True
        assert tap["point"][0] == pytest.approx(0.1259 + 0.3556 / 2, abs=1e-4)
        assert tap["point"][1] == pytest.approx(0.875 + 0.0625 / 2, abs=1e-4)
        assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"
        with pytest.raises(GuardBlocked):
            guard.check_tap(v, "再挑戦", "retry")

    # 2. Fail-closed negatives: jewel danger overlay & passing exam.
    v_jewel = make_paused28_view(2001.0, El("text", (0.56, 0.83, 0.25, 0.04), "ジュエル50消費"))
    rep_jewel = asyncio.run(produce._scout_live_scene(DummyRun(), v_jewel, st, 8, guard))
    assert rep_jewel["planned_tap"] is None
    v_pass = make_paused28_view(2002.0, El("text", (0.0481, 0.1104, 0.2056, 0.05), "合格"), include_failed=False)
    assert retry.is_failed_exit_modal(v_pass) is False

    # 3. `campaign_state._pending_failed_exit_modal` accepts transition `recommendation=None`
    #    with `final_retries_used == 0`, and fails closed on unrelated modals or empty `{}` rec.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    seg_id = "20261230-185638-初-legend-test"
    saved_row = {
        "run_id": seg_id,
        "status": "stopped",
        "dry_run": False,
        "scenario": "初",
        "difficulty": "legend",
        "idol": st.idol,
        "week": 18,
        "total_weeks": 18,
        "post_produce": True,
        "final_retries_used": 0,
        "campaign_origin": st.campaign_origin,
        "campaign_parent": None,
        "campaign_sources": [],
        "started_at": 1900.0,
        "updated_at": 1999.0,
        "last_battle_spec": {"kind": "final", "week": 18},
        "history": [
            {"screen": "exam_ranking", "recommendation": {"action": "advance_exam_ranking", "failed": True},
             "planned_tap": {"label": "次へ", "point": [0.5, 0.88]}},
            {"screen": "setup_modal", "recommendation": None, "planned_tap": None},
            {"screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
             "planned_tap": None},
        ],
    }
    assert campaign_state._pending_failed_exit_modal(saved_row) is True

    unrelated_modal_row = dict(
        saved_row,
        history=[
            saved_row["history"][0],
            {"screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "メモリーフォト保存確認"},
             "planned_tap": None},
            saved_row["history"][2],
        ],
    )
    assert campaign_state._pending_failed_exit_modal(unrelated_modal_row) is False

    empty_rec_row = dict(
        saved_row,
        history=[
            saved_row["history"][0],
            {"screen": "setup_modal", "recommendation": {}, "planned_tap": None},
            saved_row["history"][2],
        ],
    )
    assert campaign_state._pending_failed_exit_modal(empty_rec_row) is False

    # 4. `recover_failed_exit_dismiss` succeeds on `あと3回` (`retries_used == 0`, no free badge)
    #    and fails closed when `本日あと1回無料` is present.
    (runs_dir / f"{seg_id}.json").write_text(json.dumps(saved_row, ensure_ascii=False))
    st_res = produce.ProduceState(run_id="wave73c-resume", scenario="初", difficulty="legend", dry_run=False)
    st_res.idol = st.idol
    st_res.campaign_origin = st.campaign_origin
    st_res.campaign_parent = seg_id
    st_res.final_retries_used = 0
    v1 = make_paused28_view(2005.0)
    v2 = make_paused28_view(2006.0)
    later = asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v2), tmp_path, st_res, seg_id, v1, guard))
    assert later is v2 and st_res.post_produce is True and st_res.retry_context is None

    v_free = make_paused28_view(2007.0, free_badge=True)
    with pytest.raises(ValueError, match="free retry available"):
        asyncio.run(review_resume.recover_failed_exit_dismiss(DummyRun(v_free), tmp_path, st_res, seg_id, v_free, guard))

    # 5. Saved-frame `/tmp/speedrun_paused28_scene.json` + read-only live run replay
    #    (isolated in `tmp_path` so later live runs in `CONFIG.data` never affect `restore`).
    saved_scene = Path("/tmp/speedrun_paused28_scene.json")
    if saved_scene.exists():
        raw = json.loads(saved_scene.read_text())
        payload = raw["payload"]
        v_disk1 = View.parse(payload)
        v_disk2 = View.parse(dict(payload, ts=payload["ts"] + 1.0))
        root = CONFIG.data
        cid = "20261230-185638-初-legend-篠澤広_光景_"
        run_file = root / "produce/runs" / f"{cid}.json"
        if run_file.exists():
            iso_root = tmp_path / "wave73c_live"
            iso_runs = iso_root / "produce" / "runs"
            iso_runs.mkdir(parents=True, exist_ok=True)
            saved_live = json.loads(run_file.read_text())
            (iso_runs / f"{cid}.json").write_text(run_file.read_text())
            for src_id in saved_live.get("campaign_sources") or ():
                src_file = root / "produce/runs" / f"{src_id}.json"
                if src_file.exists():
                    (iso_runs / f"{src_id}.json").write_text(src_file.read_text())
            st_live = produce.ProduceState(run_id="wave73c-live-replay", scenario="初", difficulty="legend", dry_run=False)
            campaign_state.restore(iso_root, st_live, expected_id=cid)
            assert st_live.campaign_parent == cid
            assert retry.failed_exit_free_modal(v_disk1) is None
            assert retry.is_failed_exit_modal(v_disk1) is True
            later_live = asyncio.run(
                review_resume.recover_failed_exit_dismiss(DummyRun(v_disk2), iso_root, st_live, cid, v_disk1, guard)
            )
            rep_live = asyncio.run(produce._scout_live_scene(DummyRun(), later_live, st_live, 8, guard))
            assert rep_live["screen"] == "setup_modal"
            assert rep_live["recommendation"] == {"action": "dismiss_setup_modal", "modal": "再挑戦確認", "capability": {"kind": "advance_result"}}
            tap_live = rep_live["planned_tap"]
            assert tap_live is not None
            assert tap_live["label"] == "X プロデュース 終了"
            assert produce._anchored_tap(later_live, tap_live) is True
            assert tap_live["point"][0] == pytest.approx(0.3037, abs=0.002)
            assert tap_live["point"][1] == pytest.approx(0.90625, abs=0.002)
            assert guard.check_tap(later_live, tap_live["label"], tap_live["reason"])["decision"] == "allow"


def test_merged_retry_button_jitter_reread_and_fail_closed(monkeypatch, tmp_path):
    """Wave 73S: transient perception contour-fusion merging `6th` + `あと3回` + `再挑戦`
    into a single `dim` button triggers bounded fresh-scene re-read on unmodalized ranking,
    while keeping genuinely disabled, missing-badge, blocked/jewel, modal, and persistent-merge
    frames strictly fail-closed."""
    from gk.agent import review_resume
    from gk.agent.scene import El, View

    def make_ranking_view(*, merged: bool = False, retry_state: str = "secondary",
                          badge: str | None = "あと3回", extra_els=(), ts: float = 100.0):
        els = [
            El("text", (0.1796, 0.1292, 0.0333, 0.0167), "位"),
            El("button", (0.037, 0.2052, 0.9259, 0.1125), "1st 姫崎 莉波 403,060pt", "dim"),
            El("button", (0.037, 0.3094, 0.9259, 0.1125), "2nd 259,258Pt 月村手毬", "dim"),
            El("button", (0.037, 0.4302, 0.6315, 0.1052), "3rd 葛城 リーリヤ 174,561pt", "dim"),
            El("button", (0.6685, 0.4302, 0.2944, 0.1052), "ログ", "dim"),
            El("text", (0.063, 0.5792, 0.1167, 0.0437), "4th"),
            El("text", (0.2944, 0.599, 0.2019, 0.0281), "143,084Pt"),
            El("text", (0.0407, 0.6771, 0.1519, 0.0615), "5th"),
            El("text", (0.2944, 0.7115, 0.2019, 0.0281), "126,980Pt"),
            El("button", (0.3222, 0.8542, 0.3556, 0.0625), "次へ", "primary"),
        ]
        if merged:
            els.append(El("button", (0.0056, 0.7906, 0.2852, 0.1187), "6th あと3回 再挑戦", "dim"))
        else:
            els.append(El("text", (0.0519, 0.801, 0.1241, 0.0375), "6th"))
            if badge is not None:
                els.append(El("text", (0.0222, 0.8354, 0.1333, 0.0292), badge))
            els.append(El("button", (0.0278, 0.8615, 0.2556, 0.0448), "再挑戦", retry_state))
        els.extend(extra_els)
        return View(els, ts)

    # 1. Pure predicate checks (positive & fail-closed negatives).
    assert retry._is_merged_retry_jitter(make_ranking_view(merged=True)) is True
    assert retry._is_merged_retry_jitter(make_ranking_view(merged=False)) is False
    assert retry._is_merged_retry_jitter(make_ranking_view(merged=False, retry_state="dim")) is False
    assert retry._is_merged_retry_jitter(make_ranking_view(merged=False, badge=None)) is False
    assert retry._is_merged_retry_jitter(
        make_ranking_view(merged=True, extra_els=(El("text", (0.2, 0.8, 0.2, 0.03), "ジュエル50消費"),))
    ) is False
    assert retry._is_merged_retry_jitter(
        make_ranking_view(merged=True, extra_els=(El("text", (0.2, 0.8, 0.2, 0.03), "あと0回"),))
    ) is False
    assert retry._is_merged_retry_jitter(
        make_ranking_view(merged=True, extra_els=(El("text", (0.3, 0.2, 0.2, 0.04), "再挑戦確認"),))
    ) is False
    assert retry._is_merged_retry_jitter(
        make_ranking_view(merged=True, extra_els=(El("dialog", (0.1, 0.2, 0.8, 0.5), ""),))
    ) is False

    # 2. `final_retry.review()` recovers when BOTH entry and post-eval fresh frames hit merged jitter.
    class QueueRun:
        def __init__(self, views):
            self._views = list(views)
        async def scene(self, pred, what="", timeout=18):
            while self._views:
                v = self._views.pop(0)
                await asyncio.sleep(0.002)
                v.ts = time.time()
                if pred(v):
                    return v
            raise TimeoutError("no more scenes")

    guard = ProduceGuard()
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    entry_merged = make_ranking_view(merged=True, ts=time.time() - 0.1)
    run = QueueRun([
        make_ranking_view(merged=False),   # entry reread succeeds
        make_ranking_view(merged=True),    # post-eval fresh hits merged jitter
        make_ranking_view(merged=False),   # post-eval reread succeeds
    ])
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(retry.review(run, tmp_path / "pos", st, guard, entry_merged, report))
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    audit = authorize(st, tmp_path / "pos", report, fresh, guard)
    assert audit["decision"] == "allow"

    # 3. Negative-EV keep path also recovers from merged entry + post-eval frames (`keep_final` -> `次へ`).
    monkeypatch.setattr(
        retry, "_evaluate",
        lambda context, observed: dict(
            retry=False, reason="keep: mean gain -1016.2", semantics="last",
            delta=-1016.2, lower_gain=-1244.2, midterm_included=True,
            current_evaluation=17000, score_is_bound=False,
            scenarios=[dict(ss_plus_probability=0.0, worse_probability=1.0)],
        ),
    )
    st_keep = setup()
    run_keep = QueueRun([
        make_ranking_view(merged=False),
        make_ranking_view(merged=True),
        make_ranking_view(merged=False),
    ])
    rep_keep = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh_keep = asyncio.run(retry.review(run_keep, tmp_path / "keep", st_keep, guard, make_ranking_view(merged=True, ts=time.time() - 0.1), rep_keep))
    assert rep_keep["recommendation"]["action"] == "keep_final"
    assert rep_keep["planned_tap"]["label"] == "次へ"
    tap_el = produce._el_for_planned_tap(fresh_keep, rep_keep["planned_tap"])
    assert guard.check_tap(fresh_keep, tap_el, reason=rep_keep["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Fail-closed: persistent merged frames across all re-reads MUST hold and NEVER tap the `dim` box.
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st_stuck = setup()
    run_stuck = QueueRun([make_ranking_view(merged=True) for _ in range(5)])
    rep_stuck = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    asyncio.run(retry.review(run_stuck, tmp_path / "stuck", st_stuck, guard, make_ranking_view(merged=True, ts=time.time() - 0.1), rep_stuck))
    assert rep_stuck["recommendation"] == {"action": "stop_final_retry", "reason": "unverified retry button or payment"}
    assert rep_stuck["planned_tap"] is None

    # 5. Fail-closed: merged frame followed by a jewel/dangerous frame MUST stop immediately.
    st_danger = setup()
    jewel_view = make_ranking_view(
        merged=False,
        extra_els=(El("text", (0.2, 0.8, 0.2, 0.03), "ジュエル50消費"),),
    )
    run_danger = QueueRun([jewel_view, make_ranking_view(merged=False)])
    rep_danger = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    asyncio.run(retry.review(run_danger, tmp_path / "danger", st_danger, guard, make_ranking_view(merged=True, ts=time.time() - 0.1), rep_danger))
    assert rep_danger["recommendation"]["action"] == "stop_final_retry"
    assert rep_danger["planned_tap"] is None

    # 6. `review_resume._read_verified_resume_views()` recovers when `first` & `later` hit merged jitter,
    #    and fails closed when `later` stays merged.
    st_res = setup()
    run_res = QueueRun([
        make_ranking_view(merged=False),   # reread for `first`
        make_ranking_view(merged=True),    # initial `later` hits merged jitter
        make_ranking_view(merged=False),   # reread for `later`
    ])
    later = asyncio.run(
        review_resume._read_verified_resume_views(
            run_res, make_ranking_view(merged=True, ts=time.time() - 0.1), guard, st_res,
            "final result or retry terms changed", what="verify final ranking",
        )
    )
    assert retry._control(later, False) is not None
    assert retry._payment(later) == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}

    run_res_fail = QueueRun([
        make_ranking_view(merged=False),
        make_ranking_view(merged=True),
        make_ranking_view(merged=True),
        make_ranking_view(merged=True),
        make_ranking_view(merged=True),
        make_ranking_view(merged=True),
    ])
    with pytest.raises(ValueError, match="final result or retry terms changed"):
        asyncio.run(
            review_resume._read_verified_resume_views(
                run_res_fail, make_ranking_view(merged=True, ts=time.time() - 0.1), guard, st_res,
                "final result or retry terms changed", what="verify final ranking",
            )
        )


def test_farm_mode_keeps_ticket_and_rechecks_on_authorization(tmp_path, monkeypatch):
    monkeypatch.setattr(retry, "_evaluate", forecast)
    st = setup()
    st.run_mode = "farm"
    report, _ = plan(st, tmp_path, ranking(TICKET), ranking(TICKET))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次へ"

    pending = setup()
    report, fresh = plan(pending, tmp_path, ranking(TICKET), ranking(TICKET))
    pending.run_mode = "farm"
    with pytest.raises(GuardBlocked):
        authorize(pending, tmp_path, report, fresh)

    st = setup()
    st.run_mode = "farm"
    report, fresh = plan(st, tmp_path, ranking())
    assert authorize(st, tmp_path, report, fresh)["payment"]["currency"] == "free"


def test_linked_opening_resume_chain_bonus_turns_tracked_deck_and_stamina_delta(tmp_path):
    """Wave 76R: `linked_opening` recovers the verified T1 `pile_scan` opening across a
    multi-segment `resume_exam` chain (`S2 -> S2b -> S3`) when:
    - S3 resumes on an added bonus turn (`from_turn=14`, 15 turns total, same-turn dial jump `1 -> 2`),
    - Produce's tracked deck length drifted from the verified T1 `pile_scan` deck, and
    - a battle-start fixed-stamina item shifted opening stamina by ±1,
    while failing closed on wrong campaign, mismatched idol/drinks/mults/customs, >±1 stamina,
    unverified/unrelated deck divergence, or corrupted bonus-turn schedules."""
    from gk.exam import traces

    origin = "20270101-004030-初-legend-test"
    s2_id = "20270101-010957-初-legend-auto"
    s2b_id = "20270101-023231-初-legend-test"
    s3_id = "20270101-025408-初-legend-test"
    idol = "藤田ことね【ガラクタロード】"
    trace_name = f"{idol}-produce-final-1798768397.jsonl"
    turns = ["da", "vo", "da", "vi", "da", "vi", "vo", "da", "da", "vo", "vi", "da"]
    mults = {"vo": 8.66, "da": 18.5, "vi": 15.03}
    drinks = ["パワフル漢方ドリンク", "ミックススムージー", "リカバリドリンク"]
    scanned_deck = [
        "がむしゃら", "ワクワクが止まらない+", "気まぐれハート+",
        "届いて！+", "きらきら紙吹雪+", "ゆめみごこち+",
        "成長痛+", "イメトレ", "伝われ～～～っ！+",
    ]
    tracked_deck = [
        "がむしゃら", "ワクワクが止まらない+", "気まぐれハート+",
        "届いて！+", "きらきら紙吹雪+", "ゆめみごこち+",
        "成長痛+", "イメトレ", "眠気", "おアツイ視線+",
    ]
    variant = {"effects": [{"kind": "value", "line": "やる気消費2", "to": "やる気消費1"}], "source": "master"}
    custom_receipts = {"きらきら紙吹雪+": {"variant": variant, "slot": [2, 7], "copies": 1}}
    custom_instances = {"5": {"name": "きらきら紙吹雪+", "record": variant, "slot": [2, 7], "basis": "pile_text"}}

    opening_cfg = {
        "stage_key": "produce-final",
        "idol": idol,
        "from_turn": 1,
        "saved": 1798768393.0,
        "stamina": 32,
        "drinks": drinks,
        "deck": scanned_deck,
        "mults": mults,
        "turns": turns,
        "challenge": {"items": ["メイクアップミラー"], "counts": {"cards_acquired": 21}},
        "custom_instances": custom_instances,
        "deck_read": {
            "opening": True,
            "complete": True,
            "source": "piles",
            "turn_at_scan": 1,
            "tab_count": len(scanned_deck),
            "observed_count": len(scanned_deck),
            "permanent_inventory": {"status": "unknown", "reason": "inconsistent_opening",
                                    "tracked_count": len(tracked_deck)},
        },
    }
    current_cfg = dict(
        opening_cfg,
        saved=1798772111.0,
        from_turn=14,
        turns=["?"] * 13 + ["da", "da"],
        stamina=29,
        drinks=[],
        deck_read=dict(opening_cfg["deck_read"], opening=False, turn_at_scan=14),
    )

    runs_path = tmp_path / "produce" / "runs"
    runs_path.mkdir(parents=True)
    s2_run = {
        "run_id": s2_id, "campaign_origin": origin, "campaign_parent": origin,
        "campaign_sources": [origin], "idol": idol, "dry_run": False, "status": "failed",
        "started_at": 1798765797.0, "updated_at": 1798768789.0,
        "stamina": 33, "drinks": drinks, "deck": tracked_deck,
        "last_battle_spec": {"kind": "final"},
        "history": [{"screen": "lesson_or_exam"}],
    }
    s2b_run = {
        "run_id": s2b_id, "campaign_origin": origin, "campaign_parent": s2_id,
        "campaign_sources": [origin, s2_id], "idol": idol, "dry_run": False, "status": "failed",
        "started_at": 1798770751.0, "updated_at": 1798770823.0,
        "stamina": 29, "drinks": [], "deck": tracked_deck,
        "last_battle_spec": {"kind": "final"},
        "history": [{"screen": "lesson_or_exam"}],
    }
    (runs_path / f"{s2_id}.json").write_text(json.dumps(s2_run, ensure_ascii=False))
    (runs_path / f"{s2b_id}.json").write_text(json.dumps(s2b_run, ensure_ascii=False))

    traces_dir = tmp_path / "road" / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    snap_path = traces.snapshot_path(trace_path)
    snap_path.write_text(json.dumps(opening_cfg, ensure_ascii=False))

    def build_rows():
        out = [
            {"t": 1798768400.0 + t * 20, "turn": t, "turns_left": 13 - t,
             "type": turns[t - 1], "mult": round(100 * mults[turns[t - 1]]),
             "hud": {"hp": 32, "score": t * 1000}, "play": "イメトレ"}
            for t in range(1, 13)
        ]
        out.extend([
            {"t": 1798768758.0, "turn": 13, "turns_left": 1, "type": "da", "mult": 1850,
             "hud": {"hp": 27, "score": 76148}, "play": "眠気"},
            {"t": 1798768773.0, "turn": 14, "turns_left": 1, "type": "da", "mult": 1850,
             "hud": {"hp": 29, "score": 78350}, "play": "成長痛+"},
            {"kind": "resume", "t": 1798772117.0, "turn": 14, "turns_left": 2},
            {"t": 1798772121.0, "turn": 14, "turns_left": 2, "type": "da", "mult": 1850,
             "hud": {"hp": 29, "score": 78350}, "play": "きらきら紙吹雪+"},
            {"t": 1798772145.0, "turn": 15, "turns_left": 1, "type": "da", "mult": 1850,
             "hud": {"hp": 29, "score": 143267}, "play": "届いて！+"},
        ])
        return out

    trace_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in build_rows()) + "\n")

    state = produce.ProduceState(
        run_id=s3_id, idol=idol, started_at=1798772048.0,
        campaign_origin=origin, campaign_parent=s2b_id,
        campaign_sources=[origin, s2_id, s2b_id],
        custom_receipts=custom_receipts,
    )
    scope = (origin, (origin, s2_id, s2b_id))

    # Positive: S2 -> S2b -> S3 recovers authentic T1 opening with ±1 stamina and tracked/scanned deck delta.
    recovered = retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope)
    assert recovered is not None
    entry, started = recovered
    assert entry["from_turn"] == 1 and entry["stamina"] == 32
    assert len(entry["deck"]) == len(scanned_deck) and entry["drinks"] == drinks
    assert started == s2_run["started_at"]

    # Positive: +1 battle-start stamina delta is also accepted.
    snap_path.write_text(json.dumps(dict(opening_cfg, stamina=34), ensure_ascii=False))
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is not None
    snap_path.write_text(json.dumps(opening_cfg, ensure_ascii=False))

    # Negative (fail-closed): wrong campaign, idol, drinks, custom receipts, or mults.
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, ("wrong-origin", scope[1])) is None
    assert retry.linked_opening(tmp_path, state, trace_name, dict(current_cfg, idol="other"), scope) is None
    assert retry.linked_opening(tmp_path, state, trace_name, dict(current_cfg, mults={"vo": 1, "da": 1, "vi": 1}), scope) is None
    state_no_custom = produce.ProduceState(
        run_id=s3_id, idol=idol, started_at=1798772048.0,
        campaign_origin=origin, campaign_parent=s2b_id, campaign_sources=[origin, s2_id, s2b_id],
    )
    assert retry.linked_opening(tmp_path, state_no_custom, trace_name, current_cfg, scope) is None

    # Negative: stamina delta > 1 fails closed.
    for bad_hp in (31, 35, 0):
        snap_path.write_text(json.dumps(dict(opening_cfg, stamina=bad_hp), ensure_ascii=False))
        assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None
    snap_path.write_text(json.dumps(opening_cfg, ensure_ascii=False))

    # Negative: mismatched drinks fails closed.
    snap_path.write_text(json.dumps(dict(opening_cfg, drinks=drinks[:2]), ensure_ascii=False))
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None
    snap_path.write_text(json.dumps(opening_cfg, ensure_ascii=False))

    # Negative: divergent deck length without verified T1 piles scan, wrong tracked_count, or low overlap fails closed.
    for bad_opening in (
        dict(opening_cfg, deck_read=dict(opening_cfg["deck_read"], source="tracked")),
        dict(opening_cfg, deck_read=dict(opening_cfg["deck_read"], permanent_inventory={"tracked_count": 99})),
        dict(opening_cfg, deck=[f"別カード{i}" for i in range(9)],
             deck_read=dict(opening_cfg["deck_read"], tab_count=9, observed_count=9)),
    ):
        snap_path.write_text(json.dumps(bad_opening, ensure_ascii=False))
        assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None
    snap_path.write_text(json.dumps(opening_cfg, ensure_ascii=False))

    # Negative: corrupted bonus-turn schedule (unproved extra turn, wrong bonus type, or early same-turn jump).
    assert retry.linked_opening(
        tmp_path, state, trace_name, dict(current_cfg, turns=["?"] * 13 + ["da", "da", "da"]), scope
    ) is None
    assert retry.linked_opening(
        tmp_path, state, trace_name, dict(current_cfg, turns=["?"] * 13 + ["vo", "da"]), scope
    ) is None
    early_rows = [r for r in build_rows() if not r.get("kind")]
    bad_early_jump = early_rows[:3] + [
        {"t": 1798768470.0, "turn": 3, "turns_left": 11, "type": "da", "mult": 1850, "play": "イメトレ"},
    ] + early_rows[3:]
    assert retry._verified_final_schedule(opening_cfg, current_cfg, bad_early_jump) is False
    missing_t13 = [r for r in build_rows() if r.get("turn") != 13]
    trace_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in missing_t13) + "\n")
    assert retry.linked_opening(tmp_path, state, trace_name, current_cfg, scope) is None


def _wave77g_retry_intro_views(base_ts: float = 1000.0):
    """Build hermetic views mirroring the Wave 77G W18 post-retry intro & Turn-1 deal."""
    pitem_toast_badge = _view(
        _el("button", "5回発動済み", 0.352, 0.339, 0.20, 0.031, state="primary"),
        _el("button", "以降の試験開始時のみ、 やる気 +1 スコア上昇量増加3%", 0.204, 0.39, 0.593, 0.093, state="secondary"),
        _el("text", "残りターン", 0.009, 0.004, 0.15, 0.022),
        _el("text", "1st", 0.306, 0.005, 0.111, 0.04),
        _el("text", "12", 0.033, 0.054, 0.128, 0.034),
        _el("text", "1583%", 0.143, 0.058, 0.174, 0.037),
        _el("text", "初星名刺ケース (白)", 0.344, 0.305, 0.326, 0.027),
        ts=base_ts,
    )
    intro_frames = [
        _view(
            _el("button", "残りターン", 0.0, 0.0, 0.313, 0.031, state="secondary"),
            _el("button", "ダンス", 0.109, 0.033, 0.198, 0.038, state="dim"),
            _el("text", "12", 0.03, 0.049, 0.118, 0.041),
            _el("text", "1583%", 0.146, 0.06, 0.167, 0.033),
            _el("text", "スキルカード追加発動", 0.13, 0.282, 0.382, 0.033),
            ts=base_ts + 1.0,
        ),
        _view(
            _el("text", "残りターン", 0.011, 0.003, 0.148, 0.025),
            _el("text", "1st", 0.311, 0.009, 0.104, 0.034),
            _el("text", "Znd", 0.496, 0.015, 0.057, 0.015),
            _el("text", "12", 0.037, 0.053, 0.106, 0.035),
            _el("text", "32", 0.794, 0.164, 0.069, 0.028),
            _el("text", "スキルカード追加発動", 0.156, 0.286, 0.378, 0.028),
            ts=base_ts + 2.0,
        ),
        _view(
            _el("button", "1st", 0.278, 0.002, 0.204, 0.129, state="primary"),
            _el("button", "伝われ~~~っ！", 0.37, 0.844, 0.259, 0.041, state="secondary"),
            _el("button", "+", 0.713, 0.903, 0.122, 0.069, state="dim"),
            _el("text", "残りターン", 0.011, 0.003, 0.148, 0.025),
            _el("text", "Znd", 0.5, 0.015, 0.054, 0.015),
            ts=base_ts + 3.0,
        ),
    ]
    ready_t1 = _view(
        _el("button", "1st", 0.278, 0.002, 0.204, 0.129, state="primary"),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058, state="secondary"),
        _el("button", "眠気", 0.069, 0.844, 0.265, 0.042, state="dim"),
        _el("button", "伝われ~~~っ!", 0.37, 0.844, 0.259, 0.041, state="secondary"),
        _el("text", "残りターン", 0.011, 0.003, 0.148, 0.025),
        _el("text", "4th", 0.702, 0.007, 0.069, 0.023),
        _el("text", "ダンス", 0.148, 0.043, 0.089, 0.023),
        _el("text", "12", 0.037, 0.053, 0.106, 0.034),
        _el("text", "1583%", 0.143, 0.058, 0.172, 0.037),
        _el("text", "32", 0.793, 0.164, 0.072, 0.028),
        _el("text", "きらきら紙吹雪", 0.7, 0.859, 0.202, 0.024),
        El("tile", (0.067, 0.691, 0.267, 0.171), "", tile_class="card"),
        El("tile", (0.367, 0.69, 0.267, 0.168), "", tile_class="card"),
        El("tile", (0.667, 0.691, 0.269, 0.166), "", tile_class="card"),
        ts=base_ts + 4.0,
    )
    return pitem_toast_badge, intro_frames, ready_t1


def test_wave77g_post_final_retry_battle_intro_transition_and_fail_closed():
    """Wave 77G: confirmed W18 final retries (ticket modal or direct free) unlock the bounded
    `in-produce transition` budget on battle-intro/Turn-1-deal frames while keeping unconfirmed,
    non-retry, post-handoff, dialog, and unrelated unknown screens strictly fail-closed."""
    guard = ProduceGuard()
    _, intro_frames, _ = _wave77g_retry_intro_views()
    confirm_history = [
        {
            "step": 118, "week": 18, "screen": "lesson_or_exam", "dry_run": False,
            "recommendation": {"action": "handoff_battle"}, "planned_tap": None,
        },
        {
            "step": 119, "week": 18, "screen": "exam_ranking", "dry_run": False,
            "recommendation": {"action": "retry_final", "payment": {"currency": "retry_allowance", "amount": 1}},
            "planned_tap": {"label": "再挑戦", "point": [0.16, 0.88], "final_retry": True},
        },
        {
            "step": 120, "week": 18, "screen": "exam_ranking", "dry_run": False,
            "recommendation": {"action": "wait_exam_transition"}, "planned_tap": None,
        },
        {
            "step": 121, "week": 18, "screen": "setup_modal", "dry_run": False,
            "recommendation": {"action": "confirm_final_ticket", "payment": {"currency": "item-produce_continue-1", "amount": 1}},
            "planned_tap": {"label": "決定", "point": [0.70, 0.91], "final_retry": True},
        },
        {
            "step": 122, "week": 18, "screen": "exam_ranking", "dry_run": False,
            "recommendation": {"action": "wait_exam_transition"}, "planned_tap": None,
        },
        {
            "step": 123, "week": 18, "screen": "unknown", "dry_run": False,
            "wait_kind": "loading/transition", "recommendation": None, "planned_tap": None,
        },
        {
            "step": 124, "week": 18, "screen": "popup_reward", "dry_run": False,
            "recommendation": {"action": "wait_reward_transition", "cues": ["pitem_popup"]}, "planned_tap": None,
        },
    ]
    st_ticket = produce.ProduceState(run_id="w77g-ticket", idol=IDOL, week=18, dry_run=False, history=list(confirm_history))
    pending = produce._pending_campaign_battle_entry(st_ticket, include_current_history=True)
    assert pending == {"kind": "exam", "exam_kind": "final", "final_retry": True, "label": "決定"}
    assert produce._has_cleared_final_exam(st_ticket) is False
    for frame in intro_frames:
        assert produce._is_battle_entry_transition(frame, st_ticket, danger=guard.classify(frame)) is True

    # Direct one-step free retry (no confirm modal) also matches.
    st_free = produce.ProduceState(
        run_id="w77g-free", idol=IDOL, week=18, dry_run=False,
        history=[
            {
                "step": 1, "week": 18, "screen": "exam_ranking", "dry_run": False,
                "recommendation": {"action": "retry_final", "payment": {"currency": "free", "amount": 0}},
                "planned_tap": {"label": "再挑戦", "point": [0.16, 0.88], "final_retry": True},
            },
            {
                "step": 2, "week": 18, "screen": "exam_ranking", "dry_run": False,
                "recommendation": {"action": "wait_exam_transition"}, "planned_tap": None,
            },
        ],
    )
    assert produce._pending_campaign_battle_entry(st_free, include_current_history=True) == {
        "kind": "exam", "exam_kind": "final", "final_retry": True, "label": "再挑戦",
    }
    assert produce._is_battle_entry_transition(intro_frames[2], st_free, danger=guard.classify(intro_frames[2])) is True

    # Fail-closed: unconfirmed non-free retry, keep_final, post-handoff, dry_run, wrong week, dialog, unrelated unknown.
    st_unconfirmed = produce.ProduceState(run_id="w77g-unconf", idol=IDOL, week=18, dry_run=False, history=confirm_history[:3])
    assert produce._pending_campaign_battle_entry(st_unconfirmed, include_current_history=True) is None
    assert produce._is_battle_entry_transition(intro_frames[0], st_unconfirmed, danger=guard.classify(intro_frames[0])) is False

    st_keep = produce.ProduceState(
        run_id="w77g-keep", idol=IDOL, week=18, dry_run=False,
        history=[{
            "step": 1, "week": 18, "screen": "exam_ranking", "dry_run": False,
            "recommendation": {"action": "keep_final"}, "planned_tap": {"label": "次へ", "point": [0.5, 0.88]},
        }],
    )
    assert produce._pending_campaign_battle_entry(st_keep, include_current_history=True) is None
    assert produce._has_cleared_final_exam(st_keep) is True

    st_handed_off = produce.ProduceState(
        run_id="w77g-done", idol=IDOL, week=18, dry_run=False,
        history=[*confirm_history, {"step": 125, "week": 18, "screen": "lesson_or_exam", "dry_run": False,
                                    "recommendation": {"action": "handoff_battle"}, "planned_tap": None}],
    )
    assert produce._pending_campaign_battle_entry(st_handed_off, include_current_history=True) is None

    st_dry = produce.ProduceState(
        run_id="w77g-dry", idol=IDOL, week=18, dry_run=True,
        history=[{**confirm_history[3], "dry_run": True}],
    )
    assert produce._pending_campaign_battle_entry(st_dry, include_current_history=True) is None

    st_midterm = produce.ProduceState(run_id="w77g-w10", idol=IDOL, week=10, dry_run=False, history=list(confirm_history))
    assert produce._pending_campaign_battle_entry(st_midterm, include_current_history=True) is None

    v_dialog = _view(
        _el("dialog", "確認", 0.1, 0.3, 0.8, 0.4),
        _el("text", "残りターン", 0.011, 0.003, 0.148, 0.025),
    )
    assert produce._is_battle_entry_transition(v_dialog, st_ticket, danger=guard.classify(v_dialog)) is False

    v_unrelated = _view(_el("text", "謎の画面", 0.2, 0.4, 0.4, 0.05))
    assert produce._is_battle_entry_transition(v_unrelated, st_ticket, danger=guard.classify(v_unrelated)) is False


def test_wave77g_passive_pitem_toast_primary_trigger_count_badge():
    """Wave 77G: passive P-item toasts carrying a blue `N回発動済み` primary pill badge wait as
    `wait_reward_transition` rather than burning `no_tap_streak`, while any actionable primary
    button (`OK`/`閉じる`) keeps the toast fail-closed."""
    pitem_toast_badge, _, _ = _wave77g_retry_intro_views()
    st = produce.ProduceState(run_id="w77g-toast", idol=IDOL, week=18, dry_run=False)
    rep = produce.scout_scene(pitem_toast_badge, st)
    assert rep["screen"] == "popup_reward"
    assert rep["planned_tap"] is None
    assert rep["recommendation"]["action"] == "wait_reward_transition"
    assert rep["recommendation"]["reason"] == "passive P-item trigger toast"

    with_action_primary = _view(
        *pitem_toast_badge.elements,
        _el("button", "OK", 0.4, 0.88, 0.2, 0.05, state="primary"),
        ts=pitem_toast_badge.ts + 1.0,
    )
    rep_action = produce.scout_scene(with_action_primary, st)
    assert rep_action["recommendation"]["action"] != "wait_reward_transition"


def test_wave77g_in_session_retry_battle_intro_reaches_attempt2_handoff(tmp_path, monkeypatch):
    """Wave 77G: in-session post-`再挑戦`→`決定` battle intro with >4 consecutive `unknown`
    frames waits via `in-produce transition` (never stopping at 4/4) and enters Attempt 2,
    while 4 genuinely unrelated unknown frames still stop safely at 4/4."""
    calls = []

    def start(_dir, state, _screen):
        state.campaign_origin = "w77g-in-session"
        state.week = state.total_weeks
        state.stats = {"vo": 1361, "da": 928, "vi": 2422}

    async def battle(r, think, **kw):
        calls.append((kw["drinks"], kw["battle_spec"]["kind"]))
        r.battle_result = {
            "outcome": "合格", "stamina": 9, "is_lesson": False, "drinks": [],
            "entry": {
                "mults": {"vo": 11.3, "da": 9.24, "vi": 19.85}, "stage_key": "produce-final",
                "idol": IDOL, "from_turn": 1, "turns": ["vo", "da", "vi"] * 4,
                "deck": ["存在感+"], "rules": {"items": []}, "stamina": 42,
                "drinks": ["初星水"], "saved": time.time(),
            },
        }
        return "合格"

    monkeypatch.setattr(produce, "_resume_challenge", start)
    monkeypatch.setattr(produce.road, "play_battle", battle)
    monkeypatch.setattr(retry, "_evaluate", forecast)

    pitem_toast, intro_frames, ready_t1 = _wave77g_retry_intro_views()
    def make_confirm_modal():
        return _view(
            _el("dialog", "再挑戦確認", 0.1, 0.45),
            _el("text", "再挑戦チケットを1枚消費して再挑戦しますか？", 0.2, 0.58),
            _el("button", "キャンセル", 0.12, 0.88, state="secondary"),
            _el("button", "決定", 0.55, 0.88, state="primary"),
            ts=time.time(),
        )
    blank_loading = _view(ts=time.time())
    # 6 consecutive battle-intro / Turn-1-deal frames (> UNKNOWN_STRICT_MAX_RETRIES = 4).
    six_intro = [
        _view(*intro_frames[i % len(intro_frames)].elements, ts=2000.0 + i)
        for i in range(6)
    ]
    r = Fresh(
        [
            ready_t1,
            ranking(TICKET),
            ranking(TICKET, shift=0.05),
            make_confirm_modal(),
            make_confirm_modal(),
            ranking(TICKET),
            blank_loading,
            pitem_toast,
            *six_intro,
            ready_t1,
            ranking(TICKET),
        ],
        args={"dry_run": "0", "idol": IDOL, "max_steps": "20"},
        data_dir=tmp_path,
    )
    asyncio.run(produce.produce_play(r))
    assert [a[0] for a in r.taps] == ["再挑戦", "決定", "次へ"]
    assert calls == [([], "final"), (["初星水"], "final")]
    saved = json.loads(next((tmp_path / "produce/runs").glob("*.json")).read_text())
    intro_rows = [h for h in saved["history"] if h.get("wait_kind") == "in-produce transition"]
    assert len(intro_rows) == 6
    toast_rows = [h for h in saved["history"] if (h.get("recommendation") or {}).get("reason") == "passive P-item trigger toast"]
    assert len(toast_rows) == 1

    # Negative (fail-closed): 4 unrelated unknown screens (no battle intro markers) after confirm still stop at 4/4.
    d_bad = tmp_path / "unrelated_stop"
    calls.clear()
    unrelated = [_view(_el("text", f"不明な画面{i}", 0.2, 0.4, 0.4, 0.05), ts=3000.0 + i) for i in range(5)]
    r_bad = Fresh(
        [
            ready_t1,
            ranking(TICKET),
            ranking(TICKET, shift=0.05),
            make_confirm_modal(),
            make_confirm_modal(),
            *unrelated,
        ],
        args={"dry_run": "0", "idol": IDOL, "max_steps": "15"},
        data_dir=d_bad,
    )
    out_bad = asyncio.run(produce.produce_play(r_bad))
    assert "stopped safely on unknown screen" in out_bad
    assert calls == [([], "final")]


def test_wave77g_resume_campaign_after_confirmed_final_retry_enters_attempt2(tmp_path, monkeypatch):
    """Wave 77G: `resume_campaign` on a run stopped during post-`再挑戦`→`決定` intro enters
    W18 Final Attempt 2 Turn 1 cleanly (with `final_retries_used=1`), while lesson/midterm/Turn-2+
    screens and `resume_exam` fail closed."""
    _, _, ready_t1 = _wave77g_retry_intro_views()
    origin_id = "20270101-095402-初-legend-retry-parent"
    kotone = "藤田ことね【ガラクタロード】"
    parent = produce.ProduceState(
        run_id=origin_id,
        campaign_origin=origin_id,
        idol=kotone,
        plan="ロジック",
        known_plan="ロジック",
        specialty="やる気",
        family="card_play_aggressive",
        dry_run=False,
        status="stopped",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=12,
        max_stamina=33,
        p_points=363,
        stats={"vo": 1103, "da": 1647, "vi": 1869},
        deck=["存在感+"],
        items=["夢中にさせる輝き"],
        drinks=["センブリソーダ"],
        final_retries_used=1,
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        history=[
            {
                "step": 118, "week": 18, "screen": "lesson_or_exam", "dry_run": False,
                "recommendation": {"action": "handoff_battle"}, "planned_tap": None,
            },
            {
                "step": 119, "week": 18, "screen": "exam_ranking", "dry_run": False,
                "recommendation": {"action": "retry_final", "payment": {"currency": "retry_allowance", "amount": 1}},
                "planned_tap": {"label": "再挑戦", "point": [0.16, 0.88], "final_retry": True},
            },
            {
                "step": 121, "week": 18, "screen": "setup_modal", "dry_run": False,
                "recommendation": {"action": "confirm_final_ticket", "payment": {"currency": "item-produce_continue-1", "amount": 1}},
                "planned_tap": {"label": "決定", "point": [0.70, 0.91], "final_retry": True},
            },
            {
                "step": 122, "week": 18, "screen": "exam_ranking", "dry_run": False,
                "recommendation": {"action": "wait_exam_transition"}, "planned_tap": None,
            },
            {
                "step": 124, "week": 18, "screen": "popup_reward", "dry_run": False,
                "recommendation": {"action": "wait_reward_transition", "cues": ["pitem_popup"]}, "planned_tap": None,
            },
            {
                "step": 130, "week": 18, "screen": "unknown", "dry_run": False,
                "wait_kind": "unknown screen", "recommendation": None, "planned_tap": None,
            },
        ],
    )
    produce.save_run(tmp_path, parent)

    # 1. Dry-run preflight matches cleanly.
    r_dry = Fresh(
        [ready_t1],
        args={"dry_run": "1", "idol": kotone, "plan": "ロジック", "resume_campaign": origin_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert asyncio.run(produce.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"

    # 2. Fail-closed: lesson HUD, midterm HUD, Turn-2+ exam, and resume_exam are rejected.
    lesson_hud = _view(
        _el("button", "残りターン数 8", 0.028, 0.022, 0.222, 0.073, state="dim"),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058, state="secondary"),
        _el("text", "CLEARまで", 0.422, 0.073, 0.157, 0.021),
        El("tile", (0.065, 0.69, 0.267, 0.17), "存在感+", tile_class="card"),
        ts=time.time(),
    )
    turn11_hud = _view(
        _el("text", "最終試験", 0.2, 0.12),
        _el("text", "残りターン 11", 0.05, 0.04),
        _el("button", "SKIP", 0.85, 0.58, state="secondary"),
        ts=time.time(),
    )
    for bad_view in (lesson_hud, turn11_hud):
        r_bad = Fresh(
            [bad_view],
            args={"dry_run": "0", "idol": kotone, "plan": "ロジック", "resume_campaign": origin_id, "max_steps": "1"},
            data_dir=tmp_path,
        )
        assert asyncio.run(produce.produce_play(r_bad)) == "stopped safely: expected an in-Produce map or reward"

    r_exam = Fresh(
        [ready_t1],
        args={"dry_run": "0", "idol": kotone, "plan": "ロジック", "resume_exam": origin_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert "exam verification failed" in asyncio.run(produce.produce_play(r_exam))

    # 3. Live resume_campaign enters Attempt 2 Turn 1 and preserves final_retries_used=1.
    handoffs = []

    async def fake_battle(r, think, **kw):
        handoffs.append(kw)
        r.battle_result = {"outcome": "合格", "is_lesson": False, "stamina": 20, "drinks": []}
        return "合格"

    monkeypatch.setattr(produce.road, "play_battle", fake_battle)
    r_live = Fresh(
        [ready_t1],
        args={"dry_run": "0", "idol": kotone, "plan": "ロジック", "resume_campaign": origin_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    asyncio.run(produce.produce_play(r_live))
    assert len(handoffs) == 1
    assert handoffs[0]["is_lesson"] is False
    assert handoffs[0]["battle_spec"]["kind"] == "final"
    assert handoffs[0]["battle_spec"]["week"] == 18
    new_files = sorted((tmp_path / "produce/runs").glob("*.json"), key=lambda p: p.stat().st_mtime)
    resumed_saved = json.loads(new_files[-1].read_text())
    assert resumed_saved["campaign_parent"] == origin_id
    assert resumed_saved["final_retries_used"] == 1


def test_ticket_opportunity_cost_applies_only_to_non_free_retries(monkeypatch, tmp_path):
    """POLICY[RETRY-01]: expiring daily free retries (`本日あと1回無料`) carry zero
    opportunity cost, while single-ticket / remaining-allowance retries (`amount == 1`)
    pass `TICKET_OPPORTUNITY_COST` without mutating `ctx['observation']`."""
    assert retry.TICKET_OPPORTUNITY_COST > 0.0
    assert retry.payment_opportunity_cost({"currency": "free", "amount": 0, "display": retry.FREE}) == 0.0
    assert retry.payment_opportunity_cost({"currency": "item-produce_continue-1", "amount": 1}) == retry.TICKET_OPPORTUNITY_COST
    assert retry.payment_opportunity_cost({"currency": "retry_allowance", "amount": 1, "display": "あと3回"}) == retry.TICKET_OPPORTUNITY_COST

    seen_obs = []

    def marginal_forecast(context, observed):
        seen_obs.append(dict(observed))
        cost = float(observed.get("opportunity_cost", 0.0))
        lower_gain = 400.0 - cost
        return dict(
            retry=lower_gain > 0.0,
            reason=f"marginal gain (cost {cost:.0f})",
            semantics="last",
            delta=700.0,
            lower_gain=lower_gain,
            opportunity_cost=cost,
            midterm_included=True,
            current_evaluation=17000,
            score_is_bound=False,
            scenarios=[
                dict(ss_plus_probability=0.5, worse_probability=0.2),
                dict(ss_plus_probability=0.5, worse_probability=0.2),
            ],
        )

    monkeypatch.setattr(retry, "_evaluate", marginal_forecast)

    # 1. Free daily retry approves marginal +400 Eval LCB and passes zero opportunity cost.
    st_free = setup()
    rep_free, fresh_free = plan(st_free, tmp_path, ranking(retry.FREE), ranking(retry.FREE))
    assert seen_obs[-1].get("opportunity_cost") is None
    assert "opportunity_cost" not in rep_free["retry_review"]["observed"]
    assert rep_free["recommendation"]["action"] == "retry_final"
    assert authorize(st_free, tmp_path, rep_free, fresh_free)["payment"]["amount"] == 0

    # 2. Ticket retry (`再挑戦チケット×1`) rejects the same +400 Eval LCB (`400 - cost <= 0`) and keeps final.
    st_ticket = setup()
    st_ticket.campaign_origin = "ticket-marginal"
    st_ticket.retry_context["origin"] = "ticket-marginal"
    rep_ticket, _ = plan(st_ticket, tmp_path, ranking(TICKET), ranking(TICKET))
    assert seen_obs[-1]["opportunity_cost"] == retry.TICKET_OPPORTUNITY_COST
    assert "opportunity_cost" not in rep_ticket["retry_review"]["observed"]
    assert rep_ticket["recommendation"]["action"] == "keep_final"
    assert rep_ticket["planned_tap"]["label"] == "次へ"

    # 3. Remaining-allowance badge (`あと3回`) also carries TICKET_OPPORTUNITY_COST.
    st_allow = setup()
    st_allow.campaign_origin = "allowance-marginal"
    st_allow.retry_context["origin"] = "allowance-marginal"
    rep_allow, _ = plan(st_allow, tmp_path, ranking("あと3回"), ranking("あと3回"))
    assert seen_obs[-1]["opportunity_cost"] == retry.TICKET_OPPORTUNITY_COST
    assert rep_allow["recommendation"]["action"] == "keep_final"

    # 4. Strong EV rescue (+1500 LCB) still clears TICKET_OPPORTUNITY_COST and authorizes ticket retry.
    def strong_forecast(context, observed):
        cost = float(observed.get("opportunity_cost", 0.0))
        lower_gain = 1500.0 - cost
        return dict(
            retry=lower_gain > 0.0,
            reason=f"strong rescue (cost {cost:.0f})",
            semantics="last",
            delta=2200.0,
            lower_gain=lower_gain,
            opportunity_cost=cost,
            midterm_included=True,
            current_evaluation=15500,
            score_is_bound=False,
            scenarios=[dict(ss_plus_probability=0.8, worse_probability=0.05)],
        )

    monkeypatch.setattr(retry, "_evaluate", strong_forecast)
    st_strong = setup()
    st_strong.campaign_origin = "ticket-strong"
    st_strong.retry_context["origin"] = "ticket-strong"
    rep_strong, fresh_strong = plan(st_strong, tmp_path, ranking(TICKET), ranking(TICKET))
    assert rep_strong["recommendation"]["action"] == "retry_final"
    assert authorize(st_strong, tmp_path, rep_strong, fresh_strong)["payment"]["amount"] == 1


def test_filter_produce_items_drops_stage_only_items():
    """Defense-in-depth in road.py: non-Produce Idol Road/Tower stage items snapped on
    an in-battle P-item scan (such as Run #29's `初星オブジェ（銀）`) are stripped from
    Produce battles and final-retry stage configs while Produce-legal items remain."""
    kept, dropped = produce.road._filter_produce_items(
        {
            "初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）",
            "はつぼしブレスレット": "試験・ステージ開始時、集中+5",
        },
        plan="センス",
    )
    assert dropped == ["初星オブジェ（銀）"]
    assert list(kept.keys()) == ["はつぼしブレスレット"]
