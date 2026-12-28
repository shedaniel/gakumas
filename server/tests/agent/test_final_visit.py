"""Desktop schedule regressions, with no live input or shared model writes."""
import pytest

from gk.agent import final_visit, produce
from gk.exam import _rust
from test_produce import _el, _view

# Separate action boxes from 092213 steps 107 and 109. The rest of the
# schedule is reconstructed. The archive has no complete scene for step 107.
TRAIN = _el("button", "特别指導", .5111, .7281, .2093, .1323)
SHOP = _el("button", "相談", .337, .7573, .0963, .099)
REST = _el("button", "休む", .77, .81, .14, .05)
BUDGET = _el("text", "445", .42, .08, .15, .035)


def schedule(*tiles, budget=BUDGET, week="最終まで 1週", hp="10/45"):
    return _view(_el("text", week, .05, .04), _el("text", hp, .42, .04, .15, .035),
                 _el("text", "Vo 1361", .08, .2), _el("text", "Da 928", .41, .2),
                 _el("text", "Vi 2422", .72, .2), _el("text", "行動を選択してください", .33, .65),
                 *([budget] if budget else []), *tiles)


def state():
    return produce.ProduceState(run_id="offline", idol="葛城リーリヤ【Agitato】", p_points=999,
                                deck=["静かな意志+", "眠気"])


def choice(monkeypatch, winner):
    def evaluate(st, rest_available, deals):
        assert st.p_points == 445 and st.stamina == 10 and rest_available
        return {"winner": winner, "margin": 120, "margin_se": 5, "ranked": []}
    monkeypatch.setattr(final_visit, "forecast", evaluate)
    monkeypatch.setenv("GK_W17_FORECAST", "1")


@pytest.mark.parametrize("winner,tile", [("consult", SHOP), ("special_guidance", TRAIN), ("rest", REST)])
@pytest.mark.parametrize("reverse", [True, False])
def test_final_visit_092213_both_orders_and_latched_confirmation(monkeypatch, winner, tile, reverse):
    choice(monkeypatch, winner)
    st = state()
    opts = [TRAIN, SHOP, REST]
    first = produce.scout_scene(schedule(*(opts[::-1] if reverse else opts)), st)
    assert {o["kind"] for o in first["parsed"]["options"]} == {"consult", "special_guidance", "rest"}
    assert first["planned_tap"]["point"] == list(tile.centre)
    assert first["planned_tap"]["label"] == tile.text
    wrong = SHOP if tile != SHOP else TRAIN
    badge = lambda el: _el("text", "SELECT", el.centre[0] - .04, .87, .08, .03)
    for extras in [[], [badge(wrong)], [badge(tile), badge(wrong)]]:
        assert produce.scout_scene(schedule(*opts, *extras), st)["planned_tap"] is None
    second = produce.scout_scene(schedule(*opts, badge(tile), budget=None), st)
    assert second["recommendation"]["kind"] == "confirm_selected"
    assert second["planned_tap"]["point"] == list(tile.centre)
    # Step 109 used to rerank the still-visible schedule, choosing the other venue.
    assert produce.scout_scene(schedule(SHOP, REST), st)["planned_tap"] is None
    assert produce.scout_scene(schedule(*opts, badge(tile)), st)["planned_tap"] is None
    assert st.rest_weeks == ([17] if winner == "rest" else [])


def test_final_visit_no_guess_or_stale_budget(monkeypatch):
    monkeypatch.setattr(final_visit, "forecast", lambda *_: pytest.fail("ambiguous state reached ranking"))
    selected = _el("button", "特別指導", *TRAIN.box, state="selected")
    for frame in (
        schedule(SHOP, TRAIN, budget=None), schedule(SHOP, TRAIN, _el("text", "Pポイント 330")),
        schedule(TRAIN), schedule(SHOP), schedule(SHOP, selected),
        schedule(SHOP, TRAIN, _el("button", "相談", .05, .76, .1, .05)),
        schedule(SHOP, _el("button", "特別指導", *SHOP.box)),
        schedule(SHOP, TRAIN, week="行動を選択してください"),
    ):
        assert produce.scout_scene(frame, state())["planned_tap"] is None


def test_final_visit_only_enabled_tile_and_early_training():
    disabled = _el("button", "相談", *SHOP.box, state="dim")
    assert produce.scout_scene(schedule(disabled, TRAIN), state())["planned_tap"]["label"] == TRAIN.text
    early = produce.scout_scene(schedule(TRAIN, week="中間まで 1週"), state())
    assert early["planned_tap"]["label"] == TRAIN.text
    assert early["recommendation"]["kind"] == "special_guidance"
    assert not early["recommendation"]["action"]["sp"]


def test_final_visit_uncertain_opt_in_and_missing_extension(monkeypatch):
    frame = schedule(SHOP, TRAIN, REST)
    choice(monkeypatch, None)
    assert produce.scout_scene(frame, state())["planned_tap"] is None
    choice(monkeypatch, "consult")
    monkeypatch.delenv("GK_W17_FORECAST")
    report = produce.scout_scene(frame, state())
    assert report["planned_tap"] is None and report["recommendation"]["winner"] == "consult"
    monkeypatch.setenv("GK_W17_FORECAST", "1")
    monkeypatch.delattr(_rust.load(), "produce_final_visit")
    assert produce.scout_scene(frame, state())["planned_tap"] is None


def test_final_visit_selected_state_needs_matching_pick_and_modal(monkeypatch):
    choice(monkeypatch, "consult")
    st = state()
    produce.scout_scene(schedule(SHOP, TRAIN, REST), st)
    wrong = _el("button", "特別指導", *TRAIN.box, state="selected")
    assert produce.scout_scene(schedule(SHOP, wrong), st)["planned_tap"] is None
    selected = _el("button", "相談", *SHOP.box, state="selected")
    assert produce.scout_scene(schedule(selected, TRAIN), st)["planned_tap"]["label"] == SHOP.text
    modal = _view(_el("text", "特別指導開始確認", .1, .62),
                  _el("button", "キャンセル", .126, .875, .356, .062),
                  _el("button", "開始する", .518, .875, .356, .062, state="primary"))
    assert produce.scout_scene(modal, st)["planned_tap"] is None
    exam = _view(_el("button", "最終試験", .3, .75, .4, .08, state="primary"))
    assert produce.scout_scene(exam, st)["planned_tap"]["label"] == "最終試験"


def test_final_visit_rejects_unanchored_rust_index_and_unknown_custom():
    assert produce._week_option_from_rust(schedule(SHOP), {"element_index": 1000}) is None
    st = state()
    st.custom_cards = {"静かな意志+": {"picks": ["unreadable"]}}
    assert produce.scout_scene(schedule(SHOP, TRAIN), st)["planned_tap"] is None


def test_terminal_visit_compares_each_venue_with_exit_and_full_rest(monkeypatch):
    from gk.agent import terminal
    st = state()
    st.max_stamina = 36
    st.stamina = 10
    st.terminal_version = 1
    st.week = 17
    scores = [10, 40, 80, 20]
    seen_counts = []
    seen_adaptive = []
    seen_efforts = []

    def compare(state, choices, count):
        seen_counts.append(count)
        seen_adaptive.append(terminal._adaptive_spec.get())
        seen_efforts.append(terminal.terminal_effort())
        assert choices == [{"kind":"save"}, {"kind":"activity","name":"consult"},
             {"kind":"activity","name":"training"}, {"kind":"event","hp":25}]
        return {"ranked":[{"index":i,"grades":[scores[i]] * count} for i in (2,1,3,0)], "seeds":list(range(count))}

    monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
    monkeypatch.setattr(terminal, "evaluate", compare)
    assert final_visit.forecast(st, True, 32)["winner"] == "special_guidance"
    assert seen_counts[-1] == 64
    assert seen_adaptive[-1] == (128, 1.28, 20.0)
    assert seen_efforts[-1] == "balanced"
    assert terminal._adaptive_spec.get() is None
    assert terminal._effort_floor.get() is None
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "high")
    assert final_visit.forecast(st, True, 32)["winner"] == "special_guidance"
    assert seen_efforts[-1] == "high"
    assert terminal._effort_floor.get() is None
    scores[1] = 80
    assert final_visit.forecast(st, True, 32)["margin"] == 0
    assert seen_counts[-1] == 64
    assert final_visit.forecast(st, True, 128)["deals"] == 128
    assert seen_counts[-1] == 128
    assert seen_adaptive[-1] is None
    # Non-terminal fallback in indexed_forecast retains the 64-deal floor.
    st.terminal_version = 0
    assert final_visit.indexed_forecast(st, True, 32)["deals"] == 64
    assert seen_counts[-1] == 64


def test_final_visit_omits_noop_rest_when_pre_exam_recovery_fills_stamina(monkeypatch):
    from gk.agent import terminal

    # Run #17 W17: 37/45 HP -> 37 + floor(45 * 700 / 1000) = 68 >= 45 -> rest is a mathematical no-op.
    seen_rest_flags = []

    def fake_forecast(st, rest_available, deals):
        seen_rest_flags.append((st.stamina, st.max_stamina, rest_available))
        return {"winner": "special_guidance", "margin": 120.0, "margin_se": 15.0, "ranked": []}

    monkeypatch.setattr(final_visit, "forecast", fake_forecast)
    monkeypatch.setenv("GK_W17_FORECAST", "1")

    # High HP (37/45) and exact boundary (14/45: 14 + 31 == 45) omit rest.
    for hp in ("37/45", "14/45"):
        st = state()
        report = produce.scout_scene(schedule(SHOP, TRAIN, REST, hp=hp), st)
        assert report["planned_tap"]["label"] == TRAIN.text
        assert seen_rest_flags[-1][2] is False

    # Low HP (13/45: 13 + 31 == 44 < 45) keeps rest selectable.
    st_low = state()
    report_low = produce.scout_scene(schedule(SHOP, TRAIN, REST, hp="13/45"), st_low)
    assert report_low["planned_tap"]["label"] == TRAIN.text
    assert seen_rest_flags[-1] == (13, 45, True)

    # Direct indexed_forecast also omits rest when HP + pre_exam_recovery >= max_stamina.
    st_direct = state()
    st_direct.terminal_version = 1
    st_direct.week = 17
    st_direct.stamina = 37
    st_direct.max_stamina = 45
    seen_choices = []

    def compare(st_arg, choices, count):
        seen_choices.append(choices)
        return {
            "ranked": [
                {"index": 2, "grades": [20000.0] * count},
                {"index": 1, "grades": [19900.0] * count},
                {"index": 0, "grades": [19500.0] * count},
            ],
            "seeds": list(range(count)),
        }

    monkeypatch.setattr(terminal, "evaluate", compare)
    res = final_visit.indexed_forecast(st_direct, True, 32)
    assert res["winner"] == "special_guidance"
    assert [c["kind"] for c in seen_choices[-1]] == ["save", "activity", "activity"]
    assert all(r["kind"] != "rest" for r in res["ranked"])

    # If only one venue is active alongside a no-op rest, select that sole venue directly without MC.
    monkeypatch.setattr(final_visit, "forecast", lambda *_: pytest.fail("should not MC vs no-op rest"))
    dim_shop = _el("button", "相談", *SHOP.box, state="dim")
    st_sole = state()
    report_sole = produce.scout_scene(schedule(dim_shop, TRAIN, REST, hp="37/45"), st_sole)
    assert report_sole["planned_tap"]["label"] == TRAIN.text
    assert report_sole["recommendation"]["kind"] == "special_guidance"


def test_w08_noop_rest_hits_sole_legal_option_and_respects_rest_triggers(monkeypatch):
    import json
    from gk.agent import terminal
    from gk.exam import master as gk_master

    # W08 (中間まで 2週): consult + rest at 14/45 HP -> rest is a no-op -> sole_legal_option (consult).
    monkeypatch.setattr(terminal, "activity", lambda *_: pytest.fail("W08 no-op rest should not run MC"))
    st_w8 = state()
    st_w8.terminal_version = 1
    st_w8.week = 8
    w8_frame = schedule(SHOP, REST, week="中間まで 2週", hp="14/45")
    rep = produce.scout_scene(w8_frame, st_w8)
    assert rep["recommendation"]["kind"] == "consult"
    assert rep["parsed"]["terminal"]["skipped"] is True
    assert rep["parsed"]["terminal"]["reason"] == "sole_legal_option"

    # W08 at 13/45 HP (13 + 31 == 44 < 45): rest is NOT a no-op -> both options reach terminal.activity.
    seen_opts = []

    def fake_activity(st_arg, opts, deals):
        seen_opts.append([o["kind"] for o in opts])
        from gk.exam import produce_pick
        sole = opts[0]
        sc = produce_pick.WeekActionScore(sole, sole["kind"], None, False, 1.0, "mc")
        return produce_pick.WeekRecommendation(sole, sole["kind"], None, 1.0, "mc", (sc,)), {"best_index": 0}

    monkeypatch.setattr(terminal, "activity", fake_activity)
    st_low = state()
    st_low.terminal_version = 1
    st_low.week = 8
    produce.scout_scene(schedule(SHOP, REST, week="中間まで 2週", hp="13/45"), st_low)
    assert seen_opts[-1] == ["consult", "rest"]

    # Active start_refresh support trigger prevents pruning at W08 even at 37/45 HP.
    sup_path = gk_master.master_dir() / "supports.json"
    if sup_path.is_file():
        raw = json.loads(sup_path.read_text(encoding="utf-8"))
        rows = raw.get("supports", raw) if isinstance(raw, dict) else raw
        rest_sup = next(
            (
                sc for sc in rows
                if isinstance(sc, dict)
                and any(
                    str(sk.get("trigger") or "") in ("start_refresh", "p_trigger-start_refresh")
                    for sk in (sc.get("skills") or ())
                    if isinstance(sk, dict)
                )
            ),
            None,
        )
        if rest_sup is not None:
            st_trig = state()
            st_trig.terminal_version = 1
            st_trig.week = 8
            st_trig.terminal_setup = {"supports": [{"id": rest_sup["id"], "name": rest_sup["name"]}]}
            produce.scout_scene(schedule(SHOP, REST, week="中間まで 2週", hp="37/45"), st_trig)
            assert seen_opts[-1] == ["consult", "rest"]


def test_w17_dance_confirmation_needs_the_actual_number():
    import json
    from gk.config import CONFIG

    source = next(CONFIG.data.glob("produce/runs/20261213-163723-*.json"), None)
    if not source:
        pytest.skip("private W17 venue offer absent")
    st = produce.ProduceState.from_dict(json.loads(source.read_text()))
    with (CONFIG.data/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        rows = [r for r in map(json.loads, log) if r["event"] == "scene"]
    for row in rows[-3:]:
        view = produce._as_view(row["scene"])
        ws = produce.parse_week_status(view)
        assert final_visit.corroborated_stats(view, st, ws)
        if ws.stats["da"] is None:
            view.find("2020").text = "2010"
            assert not final_visit.corroborated_stats(view, st, ws)


def test_legacy_forecast_supplies_deck_indices_and_compatible_titles(monkeypatch):
    import json
    from types import SimpleNamespace

    st = state()
    st.custom_cards = {"静かな意志+": {"pick_counts": [1, 0]}}
    monkeypatch.setattr(final_visit.produce_master, "stale", lambda _: False)
    monkeypatch.setattr(_rust, "resolve_policy_model", lambda *args, **kwargs: object())
    def evaluate(master, rules, payload, **kwargs):
        return json.loads(payload)
    monkeypatch.setattr(_rust, "load", lambda: SimpleNamespace(produce_final_visit=evaluate))
    request = final_visit.forecast(st, False, 4)
    assert request["custom_slots"] == {"0": [1, 0]}
    assert request["custom_picks"] == {"静かな意志+": [1, 0]}


def test_indexed_forecast_rejects_non_finite_grades(monkeypatch):
    from gk.agent import terminal

    st = state()
    st.max_stamina = 36
    st.stamina = 17
    st.terminal_version = 1
    st.week = 17
    monkeypatch.setattr(
        terminal,
        "evaluate",
        lambda *_a, **_kw: {
            "ranked": [
                {"index": 0, "grades": [10.0, 10.0]},
                {"index": 1, "grades": [float("nan"), 40.0]},
                {"index": 2, "grades": [80.0, 80.0]},
            ],
            "seeds": [0, 1],
        },
    )
    with pytest.raises(ValueError, match="incomplete venue comparison"):
        final_visit.indexed_forecast(st, False, 2)
