"""The desktop bridge consumes a single-use execution token and rechecks the master."""
import json
from pathlib import Path

import pytest

from gk.agent import produce, produce_guard, training_debit
from gk.config import CONFIG


ROOT = Path(__file__).resolve().parents[3]
NAME = "楽観的+"
DATA = CONFIG.data


def setup_review(source):
    if not (DATA / "master/customs.json").is_file():
        pytest.skip("local training master")
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures" / f"training-{source}.json").read_text())
    view = produce._as_view({"ts": 1234, "elements": [dict(e, box=e["box_xywh"]) for e in rows]})
    st = produce.ProduceState(run_id="test", idol="葛城リーリヤ【Agitato】", plan="センス")
    st.campaign_origin = "parent"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.deck = [NAME, NAME]
    st.p_points = {"debit": 270, "plus": 200, "retained": 160}[source]
    st.tokubetsu_target_card = NAME
    st.tokubetsu_selected_slot = [4, 6]

    def choose(label):
        step, = (s for s in produce._training_steps(NAME, st) if s["option_label"] == label)
        return step

    if source != "debit":
        record = choose("パラメータ追加")["record"]
        st.custom_cards[NAME] = record
        if source == "retained":
            record = choose("好調+")["record"]
            st.custom_cards[NAME] = record
        st.custom_card_slots[NAME] = [4, 6]
        st.custom_receipts[NAME] = {"variant": record, "copies": 2, "slot": [4, 6]}
        st.tokubetsu_customize_count = 1
    step = choose("パラメータ追加" if source == "debit" else "好調+")
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]
    if source == "retained":
        def action(kind, label, budget, **kw):
            return {"screen": "consult", "week": st.week, "p_points": budget, "planned_tap": {"label": label},
                    "recommendation": {"best": dict(target=NAME, cost=40, option="好調+", kind=kind, **kw)}}
        st.prior_history = [
            action("confirm_customize", "実行する", 200, variant=record),
            action("ack_custom_receipt", NAME+"をカスタマイズしました", 160, balance=160),
            action("tap_customize_confirm", "実行する", 160, variant=step["record"], automatic_preview=True),
        ]
        assert training_debit.automatic_preview(st)
    counts = ",".join(map(str, step["record"]["pick_counts"]))
    reason = f"confirm verified training at {step['cost']}P {NAME} {step['option_label']} {counts}"
    point = view.find("実行する").centre
    st.training_execution = (view.ts, point, reason)
    return view, st, point, reason


@pytest.mark.parametrize("source", ["debit", "plus", "retained"])
def test_bound_training_is_one_shot(source):
    if not training_debit.typed_guard():
        pytest.skip("needs the typed training release")
    view, st, point, reason = setup_review(source)
    guard = produce_guard.ProduceGuard()
    def attempt():
        return guard.check_training(view, "実行する", reason, point, st, DATA)
    assert attempt()["decision"] == "allow"
    assert st.training_execution is None and st.to_dict().get("training_execution") is None
    with pytest.raises(produce_guard.GuardBlocked):
        attempt()
    st.training_execution = (view.ts, point, reason)
    st.p_points += 1
    with pytest.raises(produce_guard.GuardBlocked):
        attempt()
    assert st.training_execution is None


@pytest.mark.parametrize("change", ["point", "time", "other_slot", "missing_receipt", "wrong_debit", "wrong_blurred_debit"])
def test_bad_link_never_reaches_execution(change):
    from dataclasses import replace
    from gk.agent.scene import El

    view, st, point, reason = setup_review("retained")
    guard = produce_guard.ProduceGuard()
    if change == "point":
        point = view.find("メキャンセル").centre
    elif change == "time":
        view.ts += 1
    elif change == "other_slot":
        st.tokubetsu_selected_slot = [4, 7]
    elif change == "missing_receipt":
        st.custom_receipts = {}
    elif change == "wrong_debit":
        view = replace(view, elements=[El("button", (0.0556, 0.025, 0.3963, 0.099), "-80", state="secondary"), *view.elements])
    else:
        view = replace(view, elements=[El("button", (0.0556, 0.025, 0.3963, 0.099), "*80 P", state="secondary"), *view.elements])
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(view, "実行する", reason, point, st, DATA)
    assert st.training_execution is None


def test_zero_cost_requires_measured_current_glyph_and_full_receipt():
    import cv2
    from gk.exam import _rust

    if not getattr(_rust.load(), "TRAINING_ZERO_TILE", False):
        pytest.skip("requires zero-cost receipt release")
    path = DATA / "produce/reviews/20261212-w17presence3.json"
    if not path.exists() or not path.with_suffix(".jpg").exists():
        pytest.skip("requires saved W17 second card")
    view = produce._as_view(json.loads(path.read_text())["payload"])
    _, st, _, _ = setup_review("plus")
    # Model the new card independently from the already-trained copy.
    name = "存在感+"
    st.deck.append(name)
    st.p_points = 120
    st.tokubetsu_target_card = name
    st.tokubetsu_target_option = "好調コスト値-"
    st.tokubetsu_selected_slot = [1, 1]
    step, = (s for s in produce._training_steps(name, st) if s["option_label"] == st.tokubetsu_target_option)
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]
    image = cv2.imread(str(path.with_suffix(".jpg")))
    marker = training_debit._measured_cost(view, st, step, image)
    assert marker
    button = training_debit.verify(view, st, step, image)
    assert button is not None
    point = button.centre
    reason = "confirm verified training at 40P 存在感+ 好調コスト値- 1,0"
    guard = produce_guard.ProduceGuard()
    def execute():
        return guard.check_training(view, button.text, reason, point, st, DATA)
    st.training_execution = (view.ts, point, reason, marker)
    assert execute()["decision"] == "allow"
    for missing_or_conflicting in [(), (view.find("カスタマイズ実行確認").box,)]:
        st.training_execution = (view.ts, point, reason, *missing_or_conflicting)
        with pytest.raises(produce_guard.GuardBlocked):
            execute()
    assert st.training_execution is None


@pytest.mark.parametrize("change", ["venue", "label", "week", "dry_run", "price", None])
def test_midterm_training_requires_matching_controller_visit(change):
    view, st, point, reason = setup_review("debit")
    st.final_visit_confirmed = False
    st.week = st.midterm_week - 1
    st.prior_history = [{
        "screen": "week_schedule", "week": st.week - int(change == "week"),
        "dry_run": change == "dry_run",
        "recommendation": {"kind": "consult" if change == "venue" else "special_guidance"},
        "planned_tap": {"label": "相談" if change == "label" else "特別指導"},
    }]
    if change == "price":
        st.tokubetsu_pending_cost += 1
    guard = produce_guard.ProduceGuard()
    if change is None:
        assert guard.check_training(view, "実行する", reason, point, st, DATA)["decision"] == "allow"
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(view, "実行する", reason, point, st, DATA)


def test_w9_wrapped_price_on_picker():
    import cv2

    folder = next(DATA.glob("produce/evidence/20261213-120342-*"), None)
    if not folder:
        pytest.skip("private W9 evidence absent")
    with (folder / "events.jsonl").open() as stream:
        rows = [r for r in map(json.loads, stream) if r["event"] == "scene"]
    view = produce._as_view(rows[-1]["scene"])
    image = cv2.imread(str(folder / rows[-1]["image"]["file"]))
    saved = json.loads((DATA / "produce/runs" / (folder.name + ".json")).read_text())
    st = produce.ProduceState.from_dict(saved)
    choice = saved["history"][1]["recommendation"]["best"]
    st.tokubetsu_target_card = choice["target"]
    st.tokubetsu_target_option = choice["option"]
    st.tokubetsu_selected_slot = [6, 6]
    st.tokubetsu_pending_cost = choice["cost"]
    st.tokubetsu_pending_variant = choice["variant"]

    def plan():
        return produce._plan_tokubetsu_shido(view, produce.parse_consult_screen(view), st, {"parsed": {}},
                                             deals=32, frame=image, pending=None)["recommendation"]["best"]

    assert plan()["kind"] == "tap_customize_confirm"
    view.find("パラメー 40").text = "パラメー 50 タ+"
    assert plan()["kind"] == "wait_training_grid"


@pytest.mark.parametrize("segment,after", [("120505", "280"), ("120658", "240")])
def test_w9_settings_hint_does_not_change_the_guarded_debit(segment, after):
    folder = next(DATA.glob(f"produce/evidence/20261213-{segment}-*"), None)
    if not folder:
        pytest.skip("private W9 payment absent")
    with (folder / "events.jsonl").open() as stream:
        rows = [r for r in map(json.loads, stream) if r["event"] == "scene"]
    view = produce._as_view(rows[-1]["scene"])
    state = produce.ProduceState.from_dict(json.loads((DATA / "produce/runs" / (folder.name + ".json")).read_text()))
    selection = next(DATA.glob("produce/runs/20261213-115841-*.json"))
    state.prior_history = json.loads(selection.read_text())["history"]
    review = state.history[-1]["recommendation"]["best"]
    state.tokubetsu_target_card = review["target"]
    state.tokubetsu_target_option = review["option"]
    state.tokubetsu_pending_cost = review["cost"]
    state.tokubetsu_pending_variant = review["variant"]
    state.tokubetsu_selected_slot = [6, 6]
    point = view.find("実行する").centre
    levels = ",".join(map(str, review["variant"]["pick_counts"]))
    reason = f"confirm verified training at {review['cost']}P {review['target']} {review['option']} {levels}"
    guard = produce_guard.ProduceGuard()

    def attempt():
        state.training_execution = (view.ts, point, reason)
        return guard.check_training(view, "実行する", reason, point, state, DATA)

    assert attempt()["decision"] == "allow"
    if segment == "120658":
        currency = next(e for e in view.all("button") if e.text == "P")
        original = currency.box
        currency.box = view.find("実行する").box
        with pytest.raises(produce_guard.GuardBlocked):
            attempt()
        currency.box = original
    view.find(after).text = "279"
    with pytest.raises(produce_guard.GuardBlocked):
        attempt()


def test_midterm_confirmed_visit_and_unselected_grid_resume(tmp_path):
    from gk.agent import campaign_state, training_debit

    run_id = "20261214-232212-synthetic"
    st = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=370,
        deck=["アドリブ+"],
    )
    st.campaign_origin = run_id
    st.final_visit_confirmed = False
    two_tap = [
        {
            "screen": "week_schedule",
            "week": 9,
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8]},
        },
        {
            "screen": "week_schedule",
            "week": 9,
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
    ]
    st.prior_history = list(two_tap)
    assert training_debit.confirmed_visit(st)
    st.prior_history = [*two_tap, {"screen": "consult", "week": 9, "dry_run": False, "planned_tap": {"label": "×終了"}}]
    assert training_debit.confirmed_visit(st)
    for bad in (
        two_tap[1:],
        [{"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "consult"}, "planned_tap": {"label": "特別指導"}}, two_tap[1]],
        [{"screen": "week_schedule", "week": 8, "dry_run": False, "recommendation": {"kind": "special_guidance"}, "planned_tap": {"label": "特別指導"}}, two_tap[1]],
        [{**two_tap[0], "dry_run": True}, two_tap[1]],
    ):
        st.prior_history = bad
        assert not training_debit.confirmed_visit(st)

    st.prior_history = list(two_tap)
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved = st.to_dict()
    saved["status"] = "stopped"
    saved["history"] = list(two_tap)
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    def grid_view(ts):
        return produce._as_view({
            "ts": ts,
            "elements": [
                {"kind": "button", "box": [0.04, 0.02, 0.22, 0.09], "text": "特别指導", "state": "secondary"},
                {"kind": "text", "box": [0.40, 0.07, 0.19, 0.03], "text": "370"},
                {"kind": "text", "box": [0.30, 0.25, 0.40, 0.03], "text": "カスタマイズ可能スキルカード あと2枚"},
                {"kind": "tile", "box": [0.10, 0.35, 0.20, 0.14], "text": "アドリブ+", "tile_class": "card", "state": "primary"},
                {"kind": "button", "box": [0.32, 0.82, 0.35, 0.06], "text": "カスタマイズ", "state": "dim"},
                {"kind": "button", "box": [0.72, 0.90, 0.20, 0.06], "text": "×終了", "state": "secondary"},
            ],
        })

    resumed = produce.ProduceState("resumed", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    produce._restore_training_menu(tmp_path, resumed, run_id, (grid_view(10.0), grid_view(11.0)))
    assert resumed.tokubetsu_customize_count == 0
    assert resumed.tokubetsu_target_card is None

    # A mid-selection grid or a custom menu header cannot use the initial-grid shortcut.
    bad_view = grid_view(11.0)
    bad_view.find("カスタマイズ").state = "primary"
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(tmp_path, produce.ProduceState("resumed2", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False), run_id, (grid_view(10.0), bad_view))


def test_training_stat_pictogram_preview_and_receipt(monkeypatch):
    from unittest.mock import patch
    import numpy as np
    from gk.agent import training, training_debit, vision

    elements = [
        {"kind": "button", "box": [0.044, 0.019, 0.222, 0.092], "text": "特別指導", "state": "secondary"},
        {"kind": "button", "box": [0.387, 0.072, 0.226, 0.034], "text": "370", "state": "secondary"},
        {"kind": "tile", "box": [0.050, 0.143, 0.204, 0.115], "text": "ひと呼吸", "class": "card", "state": ""},
        {"kind": "text", "box": [0.265, 0.138, 0.191, 0.028], "text": "ひと呼吸+"},
        {"kind": "text", "box": [0.343, 0.176, 0.059, 0.024], "text": "😂"},
        {"kind": "text", "box": [0.389, 0.176, 0.204, 0.025], "text": "好調4ターン"},
        {"kind": "text", "box": [0.393, 0.202, 0.130, 0.029], "text": "集中+5"},
        {"kind": "text", "box": [0.265, 0.233, 0.372, 0.024], "text": "重複不可レッスン中1回"},
        {"kind": "text", "box": [0.354, 0.355, 0.296, 0.021], "text": "カスタマイズメニュー"},
        {"kind": "text", "box": [0.115, 0.400, 0.161, 0.025], "text": "コスト値-"},
        {"kind": "text", "box": [0.187, 0.438, 0.057, 0.024], "text": "20"},
        {"kind": "text", "box": [0.428, 0.400, 0.148, 0.025], "text": "元気追加"},
        {"kind": "text", "box": [0.489, 0.438, 0.059, 0.024], "text": "70"},
        {"kind": "button", "box": [0.668, 0.388, 0.274, 0.071], "text": "集中+ 40", "state": "primary"},
        {"kind": "tile", "box": [0.289, 0.622, 0.202, 0.113], "text": "ひと呼吸", "class": "card", "state": ""},
        {"kind": "text", "box": [0.244, 0.785, 0.515, 0.018], "text": "カスタマイズ可能スキルカードあと2枚"},
        {"kind": "button", "box": [0.324, 0.820, 0.354, 0.060], "text": "カスタマイズ", "state": "primary"},
    ]
    view = produce._as_view({"ts": 100.0, "elements": elements})
    preview = view.all("tile")[0]
    assert training._preview_matches(view, preview, "ひと呼吸+", ["好調4ターン", "集中+5"], 0.355)
    # Digit drift, ASCII letters like P, and standalone non-effect symbols remain rejected.
    bad_digit = produce._as_view({"ts": 100.0, "elements": [
        {**e, "text": "好調5ターン"} if e["text"] == "好調4ターン" else e for e in elements
    ]})
    assert not training._preview_matches(bad_digit, bad_digit.all("tile")[0], "ひと呼吸+", ["好調4ターン", "集中+5"], 0.355)
    bad_ascii = produce._as_view({"ts": 100.0, "elements": [
        {**e, "text": "P"} if e["text"] == "😂" else e for e in elements
    ]})
    assert not training._preview_matches(bad_ascii, bad_ascii.all("tile")[0], "ひと呼吸+", ["好調4ターン", "集中+5"], 0.355)
    standalone = produce._as_view({"ts": 100.0, "elements": [
        {**e, "box": [0.27, 0.210, 0.059, 0.024]} if e["text"] == "😂" else e for e in elements
    ]})
    assert not training.is_stat_pictogram(
        next(e for e in standalone.elements if e.text == "😂"), standalone.elements, standalone.all("tile")[0]
    )

    st = produce.ProduceState(
        run_id="menu-emoji",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=370,
        deck=["ひと呼吸+"],
    )
    st.tokubetsu_target_card = "ひと呼吸+"
    st.tokubetsu_selected_slot = [4, 7]
    st.tokubetsu_target_option = "集中+"
    cs = produce.parse_consult_screen(view)
    result = {"parsed": {"training": {"ranked": []}}}
    step = next(s for s in produce._training_steps("ひと呼吸+", st) if s["option_label"] == "集中+")
    with (
        patch.object(training, "tile_evidence", return_value=(True, False)),
        patch.object(vision, "tile_selected", side_effect=lambda frame, box, margin=0: abs(box[1] - 0.622 * 960) < 20),
        patch.object(produce, "_rank_training", return_value=(step, 852.14)),
    ):
        planned = training.plan_menu(view, cs, st, result, np.zeros((960, 540, 3), np.uint8), 32)
    assert planned["recommendation"]["best"]["kind"] == "tap_customize"
    assert planned["planned_tap"]["label"] == "カスタマイズ"

    # receipt_lines strips adjacent stat pictogram before rust guard verification.
    receipt_view = produce._as_view({"ts": 101.0, "elements": [
        {"kind": "tile", "box": [0.050, 0.143, 0.204, 0.115], "text": "ひと呼吸", "class": "card", "state": ""},
        {"kind": "text", "box": [0.265, 0.138, 0.191, 0.028], "text": "ひと呼吸+"},
        {"kind": "text", "box": [0.343, 0.176, 0.059, 0.024], "text": "😂"},
        {"kind": "text", "box": [0.389, 0.176, 0.204, 0.025], "text": "好調4ターン"},
        {"kind": "text", "box": [0.393, 0.202, 0.130, 0.029], "text": "集中+6"},
    ]})
    cleaned = training_debit.receipt_lines(receipt_view)
    assert not any(e.text == "😂" for e in cleaned.elements)
    assert [e.text for e in cleaned.elements if e.kind == "text"] == ["ひと呼吸+", "好調4ターン", "集中+6"]


def test_training_grid_uses_reconciled_deck_and_chosen0_clears_option(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch
    import numpy as np
    from gk.agent import training

    # 1. _plan_tokubetsu_shido passes cfg['deck'] (with upgraded tile) inside eval_state to _rank_training.
    st = produce.ProduceState(
        run_id="sync-grid",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=370,
        deck=["無自覚チャーム", "ひと呼吸+"],
        terminal_version=1,
    )
    grid_el = [
        {"kind": "button", "box": [0.044, 0.019, 0.222, 0.092], "text": "特別指導", "state": "secondary"},
        {"kind": "button", "box": [0.387, 0.072, 0.226, 0.034], "text": "370", "state": "secondary"},
        {"kind": "tile", "box": [0.067, 0.497, 0.200, 0.113], "text": "無自覚チャーム", "class": "card", "state": ""},
        {"kind": "tile", "box": [0.289, 0.622, 0.202, 0.113], "text": "ひと呼吸", "class": "card", "state": ""},
        {"kind": "text", "box": [0.244, 0.785, 0.515, 0.018], "text": "カスタマイズ可能スキルカードあと2枚"},
        {"kind": "button", "box": [0.324, 0.820, 0.354, 0.060], "text": "カスタマイズ", "state": "dim"},
    ]
    v_grid = produce._as_view({"ts": 100.0, "elements": grid_el})
    seen_decks = []
    step = next(s for s in produce._training_steps("ひと呼吸+", st) if s["option_label"] == "元気追加")

    def fake_rank(cfg, name, steps, audit, deals, state=None):
        seen_decks.append(list(state.deck) if state is not None else None)
        return (step, 415.8)

    def fake_tile_evidence(frame, el):
        return (True, "無自覚" in el.text)

    with (
        patch.object(training, "missing_peer", return_value=False),
        patch.object(training, "tile_evidence", side_effect=fake_tile_evidence),
        patch.object(produce, "_rank_training", side_effect=fake_rank),
    ):
        res = produce._plan_tokubetsu_shido(
            v_grid, produce.parse_consult_screen(v_grid), st, {"parsed": {}},
            deals=32, frame=np.zeros((960, 540, 3), np.uint8), pending=None,
        )
    assert res["recommendation"]["best"]["kind"] == "select_custom_card"
    assert seen_decks == [["無自覚チャーム+", "ひと呼吸+"]]
    assert st.deck == ["無自覚チャーム", "ひと呼吸+"]

    # 2. _restore_training_menu leaves tokubetsu_target_option unset when chosen <= 1
    #    (no option row selected yet), matching live tap_customize behavior.
    run_id = "20261215-chosen-test"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    prior_two_tap = [
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "special_guidance"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "confirm_selected"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
    ]
    select_tap = {
        "screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
        "recommendation": {"best": {"kind": "select_custom_card", "target": "ひと呼吸+", "option": "集中+", "cost": 40, "slot": [4, 7]}},
        "planned_tap": {"label": "ひと呼吸", "point": [0.39, 0.678]},
    }
    def write_seg(hist):
        saved = produce.ProduceState(run_id=run_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=9, p_points=370, deck=["無自覚チャーム+", "ひと呼吸+"]).to_dict()
        saved["status"] = "stopped"
        saved["campaign_origin"] = run_id
        saved["history"] = list(hist)
        (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    def menu_view(ts, *, picker=False):
        els = [
            {"kind": "button", "box": [0.044, 0.019, 0.222, 0.092], "text": "特別指導", "state": "secondary"},
            {"kind": "button", "box": [0.387, 0.072, 0.226, 0.034], "text": "370", "state": "secondary"},
            {"kind": "text", "box": [0.265, 0.138, 0.191, 0.028], "text": "ひと呼吸+"},
            {"kind": "text", "box": [0.354, 0.355, 0.296, 0.021], "text": "カスタマイズメニュー"},
        ]
        if picker:
            els.append({"kind": "button", "box": [0.55, 0.88, 0.30, 0.06], "text": "実行する", "state": "dim"})
        else:
            els.append({"kind": "button", "box": [0.324, 0.820, 0.354, 0.060], "text": "カスタマイズ", "state": "primary"})
        return produce._as_view({"ts": ts, "elements": els})

    write_seg([*prior_two_tap, select_tap])
    r0 = produce.ProduceState("r0", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    produce._restore_training_menu(tmp_path, r0, run_id, (menu_view(10.0), menu_view(11.0)))
    assert r0.tokubetsu_target_card == "ひと呼吸+" and r0.tokubetsu_target_option is None

    open_tap = {
        "screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
        "recommendation": {"best": {"kind": "tap_customize", "target": "ひと呼吸+", "option": "集中+", "cost": 40, "slot": [4, 7]}},
        "planned_tap": {"label": "カスタマイズ", "point": [0.50, 0.85]},
    }
    write_seg([*prior_two_tap, select_tap, open_tap])
    r1 = produce.ProduceState("r1", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    produce._restore_training_menu(tmp_path, r1, run_id, (menu_view(10.0, picker=True), menu_view(11.0, picker=True)))
    assert r1.tokubetsu_target_card == "ひと呼吸+" and r1.tokubetsu_target_option is None


def test_training_debit_authorize_uses_terminal_state_and_cache(monkeypatch):
    from types import SimpleNamespace
    from gk.agent import terminal, training_debit

    st = produce.ProduceState(
        run_id="auth-term",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=50,
        deck=["アドリブ+"],
        terminal_version=1,
    )
    st.tokubetsu_target_card = "アドリブ+"
    st.tokubetsu_target_option = "パラメータ+"
    st.tokubetsu_selected_slot = [1, 7]
    step = next(s for s in produce._training_steps("アドリブ+", st) if s["option_label"] == "パラメータ+")
    st.tokubetsu_pending_cost = step["cost"]
    st.tokubetsu_pending_variant = step["record"]

    btn = SimpleNamespace(centre=(0.7, 0.8), box=(0.6, 0.77, 0.2, 0.06))
    cache = {"existing": True}
    seen = []
    monkeypatch.setattr(training_debit, "verify", lambda *a, **kw: btn)
    monkeypatch.setattr(training_debit, "_measured_cost", lambda *a, **kw: None)

    def fake_rank(cfg, name, steps, audit, deals, *, state=None):
        sess = terminal._session.get()
        seen.append((state, [s["cost"] for s in steps], sess["cache"] is cache if sess else False))
        return (step, 500.0)

    monkeypatch.setattr(produce, "_rank_training", fake_rank)
    assert terminal._session.get() is None
    training_debit.authorize(st, SimpleNamespace(ts=10.0), SimpleNamespace(ts=11.0), object(), 32, cache=cache)
    assert terminal._session.get() is None
    assert len(seen) == 1
    assert seen[0][0] is st
    assert all(c <= 50 for c in seen[0][1]) and 70 not in seen[0][1]
    assert seen[0][2] is True
    assert st.training_authorization == (11.0, (0.7, 0.8))


def test_hitokoku_grouped_debit_drink_belt_and_resume_chain(tmp_path, monkeypatch):
    if not (DATA / "master/customs.json").is_file() or not training_debit.typed_guard():
        pytest.skip("requires local training master and typed release")
    raw_els = [
        {"kind": "button", "state": "secondary", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70 P"},
        {"kind": "button", "state": "secondary", "box": [0.037, 0.1417, 0.7685, 0.05], "text": "カスタマイズ実行確認"},
        {"kind": "text", "state": "", "box": [0.4259, 0.2781, 0.15, 0.0281], "text": "元気追加"},
        {"kind": "text", "state": "", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "70"},
        {"kind": "button", "state": "secondary", "box": [0.0741, 0.6615, 0.4148, 0.075], "text": "370"},
        {"kind": "button", "state": "secondary", "box": [0.4889, 0.6615, 0.1463, 0.075], "text": "→"},
        {"kind": "button", "state": "secondary", "box": [0.6352, 0.6615, 0.2926, 0.075], "text": "300"},
        {"kind": "button", "state": "secondary", "box": [0.1259, 0.876, 0.3556, 0.0625], "text": "×キャンセル"},
        {"kind": "button", "state": "primary", "box": [0.5204, 0.8781, 0.3537, 0.0583], "text": "実行する"},
        {"kind": "text", "state": "", "box": [0.4574, 0.0531, 0.137, 0.0271], "text": "45/45"},
        {"kind": "text", "state": "", "box": [0.5, 0.0844, 0.1074, 0.0302], "text": "370"},
        {"kind": "text", "state": "", "box": [0.0852, 0.2188, 0.8241, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "state": "", "box": [0.0759, 0.3573, 0.1204, 0.0292], "text": "実行後"},
        {"kind": "text", "state": "", "box": [0.2926, 0.4021, 0.1944, 0.0292], "text": "ひと呼吸+"},
        {"kind": "text", "state": "", "box": [0.2296, 0.4135, 0.0259, 0.0125], "text": "9"},
        {"kind": "text", "state": "", "box": [0.3222, 0.4313, 0.0407, 0.0219], "text": "↓"},
        {"kind": "text", "state": "", "box": [0.4148, 0.4281, 0.2074, 0.0281], "text": "好調4ターン"},
        {"kind": "text", "state": "", "box": [0.4185, 0.4542, 0.1315, 0.0292], "text": "集中+5"},
        {"kind": "text", "state": "", "box": [0.3722, 0.4844, 0.1778, 0.0281], "text": "元気+9"},
        {"kind": "text", "state": "", "box": [0.2944, 0.5146, 0.3704, 0.024], "text": "重複不可レッスン中1回"},
        {"kind": "text", "state": "", "box": [0.3593, 0.7719, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "state": "", "box": [0.187, 0.8104, 0.6278, 0.025], "text": "「メニュ>設定」からいつでも変更できます。"},
        {"kind": "badge", "state": "", "box": [0.237, 0.45, 0.0222, 0.0115], "text": ""},
        {"kind": "tile", "state": "", "class": "card", "box": [0.0778, 0.4042, 0.2, 0.1125], "text": "ひと呼吸"},
        {"kind": "tile", "state": "", "class": "drink", "box": [0.0519, 0.9094, 0.087, 0.0521], "text": "フレッシュビネガー"},
    ]
    view = produce._as_view({"ts": 100.0, "elements": raw_els})
    later = produce._as_view({"ts": 101.0, "elements": raw_els})
    run_id = "20261215-011346-test"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    variant = {"effects": [{"kind": "add", "to": "元気+9", "after": "集中+5"}], "source": "master", "picks": ["元気追加"], "pick_counts": [0, 1, 0]}
    hist = [
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "special_guidance"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "confirm_selected"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "select_custom_card", "target": "ひと呼吸+", "option": "集中+", "cost": 40, "slot": [4, 7]}},
         "planned_tap": {"label": "ひと呼吸", "point": [0.39, 0.678]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "tap_customize", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "slot": [4, 7]}},
         "planned_tap": {"label": "カスタマイズ", "point": [0.5, 0.85]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "select_custom_option", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "元気追加", "point": [0.5, 0.6646]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "実行する", "point": [0.69, 0.85]}},
    ]
    saved = produce.ProduceState(run_id=run_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=9, p_points=370, deck=["無自覚チャーム+", "ひと呼吸+"]).to_dict()
    saved["status"] = "stopped"
    saved["campaign_origin"] = run_id
    saved["history"] = list(hist)
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    st = produce.ProduceState("r-hitokoku", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    produce._restore_training_menu(tmp_path, st, run_id, (view, later))
    assert st.tokubetsu_target_card == "ひと呼吸+"
    assert st.tokubetsu_target_option == "元気追加"
    assert st.tokubetsu_pending_cost == 70
    assert st.tokubetsu_pending_variant == variant

    # Inconsistent option across the active picker/confirm steps still fails.
    bad_hist = [dict(e) for e in hist]
    bad_hist[-1] = {**hist[-1], "recommendation": {"best": {**hist[-1]["recommendation"]["best"], "option": "集中+"}}}
    saved["history"] = bad_hist
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with pytest.raises(ValueError, match="missing proven training selection"):
        produce._restore_training_menu(tmp_path, produce.ProduceState("r-bad", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False), run_id, (view, later))

    # Receipt verification & typed Rust check pass on the live layout.
    monkeypatch.setattr(training_debit.training, "tile_evidence", lambda *_: (True, False))
    step = training_debit.quoted_step(st)
    btn = training_debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"
    split_els = [e.text for e in training_debit.receipt_lines(view).elements]
    assert "重複不可" in split_els and "レッスン中1回" in split_els
    reason = "confirm verified training at 70P ひと呼吸+ 元気追加 0,1,0"
    st.training_execution = (later.ts, btn.centre, reason)
    audit = produce_guard.ProduceGuard().check_training(later, "実行する", reason, btn.centre, st, DATA)
    assert audit["decision"] == "allow"

    # Completion popup with underlying '-70 P' still settles balance cleanly.
    st.custom_cards["ひと呼吸+"] = dict(variant)
    st.custom_card_slots["ひと呼吸+"] = [4, 7]
    st.history = [{"screen": "consult",
                   "recommendation": {"best": {"kind": "confirm_customize", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
                   "week": 9, "p_points": 370, "planned_tap": {"label": "実行する"}}]
    done_view = produce._as_view({"elements": [
        {"kind": "button", "state": "secondary", "text": "-70 P", "box": [0.0556, 0.025, 0.3963, 0.099]},
        {"kind": "text", "state": "", "text": "370", "box": [0.5, 0.0844, 0.1074, 0.0302]},
        {"kind": "text", "state": "", "text": "ひと呼吸+をカスタマイズしました", "box": [0.2, 0.65, 0.6, 0.04]},
    ]})
    reply = training_debit.collect(done_view, st)
    assert reply["planned_tap"] and st.p_points == 300 and st.custom_receipts["ひと呼吸+"]["slot"] == [4, 7]


def test_authorize_async_offloads_to_thread_and_inits_cache(monkeypatch):
    import asyncio
    import threading
    import time
    from types import SimpleNamespace

    seen = {}
    ticks = []
    loop_thread = None

    def fake_authorize(state, first, later, frame, deals, *, first_frame=None, cache=None):
        seen["thread"] = threading.current_thread()
        seen["cache"] = cache
        time.sleep(0.05)

    monkeypatch.setattr(training_debit, "authorize", fake_authorize)
    st = produce.ProduceState("async-auth", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=9, terminal_version=1)
    run = SimpleNamespace(step=None)

    async def driver():
        nonlocal loop_thread
        loop_thread = threading.current_thread()

        async def ticker():
            for i in range(4):
                ticks.append(i)
                await asyncio.sleep(0.01)

        t = asyncio.create_task(ticker())
        await training_debit.authorize_async(run, st, SimpleNamespace(ts=1.0), SimpleNamespace(ts=2.0), None, 32)
        await t

    asyncio.run(driver())
    assert seen["thread"] is not loop_thread
    assert isinstance(run.campaign_estimates, dict) and seen["cache"] is run.campaign_estimates
    assert len(ticks) == 4


def test_rollback_dropped_confirm_customize_segment(tmp_path):
    import hashlib

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    origin_id = "20261215-rollback-origin"
    parent_id = "20261215-rollback-parent"
    seg_id = "20261215-rollback-seg"
    variant = {"effects": [{"kind": "add", "to": "元気+9", "after": "集中+5"}], "source": "master", "picks": ["元気追加"], "pick_counts": [0, 1, 0]}

    prior_hist = [
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "special_guidance"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "confirm_selected"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "select_custom_card", "target": "ひと呼吸+", "option": "集中+", "cost": 40, "slot": [4, 7]}},
         "planned_tap": {"label": "ひと呼吸", "point": [0.39, 0.678]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "tap_customize", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "slot": [4, 7]}},
         "planned_tap": {"label": "カスタマイズ", "point": [0.5, 0.85]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "select_custom_option", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "元気追加", "point": [0.5, 0.6646]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "実行する", "point": [0.69, 0.85]}},
    ]

    origin = produce.ProduceState(run_id=origin_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=1, p_points=100, deck=["無自覚チャーム+", "ひと呼吸+"]).to_dict()
    origin["status"] = "stopped"
    origin["campaign_origin"] = origin_id
    origin["started_at"] = 100.0
    origin["updated_at"] = 110.0
    origin["history"] = [{"screen": "week_schedule", "week": 1, "dry_run": False}]
    (runs_dir / f"{origin_id}.json").write_text(json.dumps(origin, ensure_ascii=False))

    parent = produce.ProduceState(run_id=parent_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=9, p_points=370, deck=["無自覚チャーム+", "ひと呼吸+"]).to_dict()
    parent["status"] = "stopped"
    parent["campaign_origin"] = origin_id
    parent["campaign_parent"] = origin_id
    parent["campaign_sources"] = [origin_id]
    parent["started_at"] = 200.0
    parent["updated_at"] = 210.0
    parent["history"] = prior_hist
    (runs_dir / f"{parent_id}.json").write_text(json.dumps(parent, ensure_ascii=False))

    seg_hist = [
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "training": {"budget": 370, "deck_size": 21},
         "recommendation": {"best": {"kind": "confirm_customize", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "実行する", "point": [0.697, 0.907]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 300,
         "recommendation": {"best": {"kind": "wait_training_grid", "reason": "fresh training receipt required"}},
         "planned_tap": None},
    ]
    seg = produce.ProduceState(run_id=seg_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False, week=9, p_points=300, deck=["無自覚チャーム+", "ひと呼吸+"], custom_cards={"ひと呼吸+": variant}, custom_card_slots={"ひと呼吸+": [4, 7]}, tokubetsu_customize_count=1).to_dict()
    seg["status"] = "stopped"
    seg["campaign_origin"] = origin_id
    seg["campaign_parent"] = parent_id
    seg["campaign_sources"] = [origin_id, parent_id]
    seg["started_at"] = 300.0
    seg["updated_at"] = 310.0
    seg["history"] = seg_hist
    seg_bytes = json.dumps(seg, ensure_ascii=False).encode("utf-8")
    seg_path = runs_dir / f"{seg_id}.json"
    seg_path.write_bytes(seg_bytes)
    seg_sha = hashlib.sha256(seg_bytes).hexdigest()

    ev_dir = tmp_path / "produce" / "evidence" / seg_id
    ev_dir.mkdir(parents=True)

    def write_ev(rows):
        (ev_dir / "events.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")

    def modal_view(ts):
        return produce._as_view({"ts": ts, "elements": [
            {"kind": "button", "state": "secondary", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70 P"},
            {"kind": "button", "state": "secondary", "box": [0.037, 0.1417, 0.7685, 0.05], "text": "カスタマイズ実行確認"},
            {"kind": "text", "state": "", "box": [0.4259, 0.2781, 0.15, 0.0281], "text": "元気追加"},
            {"kind": "button", "state": "secondary", "box": [0.0741, 0.6615, 0.4148, 0.075], "text": "370"},
            {"kind": "button", "state": "secondary", "box": [0.4889, 0.6615, 0.1463, 0.075], "text": "→"},
            {"kind": "button", "state": "secondary", "box": [0.6352, 0.6615, 0.2926, 0.075], "text": "300"},
            {"kind": "button", "state": "primary", "box": [0.5204, 0.8781, 0.3537, 0.0583], "text": "実行する"},
        ]})

    base_rows = [
        {"seq": 1, "event": "start", "ts": 300.0, "run_id": seg_id, "version": 1, "mode": "full"},
        {"seq": 2, "event": "end", "ts": 310.0, "run_id": seg_id, "status": "stopped", "run_sha256": seg_sha, "dropped": 1, "omitted": {}},
    ]
    write_ev(base_rows)
    st = produce.ProduceState("resumed-ok", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    produce._restore_training_menu(tmp_path, st, seg_id, (modal_view(400.0), modal_view(401.0)))
    assert st.p_points == 370 and st.custom_cards == {} and st.tokubetsu_customize_count == 0
    assert st.tokubetsu_target_card == "ひと呼吸+" and st.tokubetsu_target_option == "元気追加" and st.tokubetsu_pending_cost == 70

    # Refuse rollback on any sent input, dropped != 1, or sha mismatch.
    bad_cases = [
        [
            {"seq": 1, "event": "start", "ts": 300.0, "run_id": seg_id, "version": 1, "mode": "full"},
            {"seq": 2, "event": "sent", "ts": 301.0, "kind": "tap"},
            {"seq": 3, "event": "end", "ts": 310.0, "run_id": seg_id, "status": "stopped", "run_sha256": seg_sha, "dropped": 1, "omitted": {}},
        ],
        [
            {"seq": 1, "event": "start", "ts": 300.0, "run_id": seg_id, "version": 1, "mode": "full"},
            {"seq": 2, "event": "end", "ts": 310.0, "run_id": seg_id, "status": "stopped", "run_sha256": seg_sha, "dropped": 0, "omitted": {}},
        ],
        [
            {"seq": 1, "event": "start", "ts": 300.0, "run_id": seg_id, "version": 1, "mode": "full"},
            {"seq": 2, "event": "end", "ts": 310.0, "run_id": seg_id, "status": "stopped", "run_sha256": "0" * 64, "dropped": 1, "omitted": {}},
        ],
    ]
    for rows in bad_cases:
        write_ev(rows)
        st_bad = produce.ProduceState("resumed-bad", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
        with pytest.raises(ValueError):
            produce._restore_training_menu(tmp_path, st_bad, seg_id, (modal_view(400.0), modal_view(401.0)))


def test_reconcile_unreceipted_training_after_reopen(tmp_path):
    import hashlib

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    parent_id = "20261215-reopen-parent"
    variant = {"effects": [{"kind": "add", "to": "元気+9", "after": "集中+5"}], "source": "master", "picks": ["元気追加"], "pick_counts": [0, 1, 0]}

    prior_hist = [
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "special_guidance"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "week_schedule", "week": 9, "dry_run": False, "recommendation": {"kind": "confirm_selected"}, "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]}},
        {"screen": "consult", "week": 9, "dry_run": False, "p_points": 370,
         "training": {"budget": 370, "deck_size": 21},
         "recommendation": {"best": {"kind": "confirm_customize", "target": "ひと呼吸+", "option": "元気追加", "cost": 70, "variant": variant}},
         "planned_tap": {"label": "実行する", "point": [0.697, 0.907]}},
    ]
    parent_doc = produce.ProduceState(
        run_id=parent_id, scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス",
        dry_run=False, week=9, p_points=300, deck=["無自覚チャーム+", "ひと呼吸+"],
        custom_cards={"ひと呼吸+": variant}, custom_card_slots={"ひと呼吸+": [4, 7]}, tokubetsu_customize_count=1,
    ).to_dict()
    parent_doc["status"] = "stopped"
    parent_doc["history"] = prior_hist
    raw_bytes = json.dumps(parent_doc, ensure_ascii=False).encode("utf-8")
    (runs_dir / f"{parent_id}.json").write_bytes(raw_bytes)
    sha = hashlib.sha256(raw_bytes).hexdigest()

    ev_dir = tmp_path / "produce" / "evidence" / parent_id
    ev_dir.mkdir(parents=True)

    def write_ev(end_sha=sha):
        rows = [
            {"seq": 1, "event": "start", "run_id": parent_id, "mode": "full", "version": 1},
            {"seq": 2, "event": "checkpoint", "step": 0, "snapshot": {"p_points": 370, "custom_cards": {}, "custom_card_slots": {}, "custom_receipts": {}, "tokubetsu_customize_count": 0}},
            {"seq": 3, "event": "end", "run_id": parent_id, "status": "stopped", "run_sha256": end_sha, "dropped": 0},
        ]
        (ev_dir / "events.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")

    write_ev()

    def make_state(*, reopened=True, receipted=False):
        st = produce.ProduceState(
            run_id="cur", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス",
            dry_run=False, week=9, p_points=300, deck=["無自覚チャーム+", "ひと呼吸+"],
            custom_cards={"ひと呼吸+": dict(variant)}, custom_card_slots={"ひと呼吸+": [4, 7]}, tokubetsu_customize_count=1,
        )
        st.campaign_origin = "orig-1"
        st.campaign_parent = parent_id
        st.prior_history = [dict(h) for h in prior_hist]
        st.custom_receipts = {"ひと呼吸+": {"variant": dict(variant), "slot": [4, 7], "copies": 1}} if receipted else {}
        st._reopened_from_title = reopened
        return st

    def grid_view(pts=370, rem=2):
        return produce._as_view({"ts": 100.0, "elements": [
            {"kind": "button", "state": "secondary", "text": "特別指導", "box": [0.04, 0.02, 0.2, 0.08]},
            {"kind": "button", "state": "secondary", "text": str(pts), "box": [0.39, 0.07, 0.22, 0.03]},
            {"kind": "text", "state": "", "text": f"カスタマイズ可能スキルカードあと{rem}枚", "box": [0.2, 0.3, 0.6, 0.03]},
            {"kind": "button", "state": "dim", "text": "カスタマイズ", "box": [0.32, 0.82, 0.35, 0.06]},
        ]})

    st_ok = make_state()
    st_ok.history.append({"screen": "reopen", "week": 9, "planned_tap": {"label": "プロデュース再開"}})
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, st_ok, grid_view(370, 2)) is True
    assert st_ok.p_points == 370 and st_ok.custom_cards == {} and st_ok.tokubetsu_customize_count == 0
    assert training_debit.confirmed_visit(st_ok) is True and training_debit.last_training_action(st_ok) is None
    st_modal = make_state()
    st_modal.history.append({"screen": "setup_modal", "week": 9, "planned_tap": {"label": "再開する"}})
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, st_modal, grid_view(370, 2)) is True
    assert training_debit.confirmed_visit(st_modal) is True
    assert getattr(st_ok, "_reopened_from_title", False) is False

    # Rejects when live HUD shows 300P, あと1枚, already receipted, or sha mismatches.
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, make_state(), grid_view(300, 2)) is False
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, make_state(), grid_view(370, 1)) is False
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, make_state(receipted=True), grid_view(370, 2)) is False
    write_ev("0" * 64)
    st_bad_sha = make_state()
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, st_bad_sha, grid_view(370, 2)) is False
    assert st_bad_sha.p_points == 300


def test_wrapped_inline_icon_cjk_wrap_tail_button_receipt_and_guard(monkeypatch):
    """Wave 42C: drop a tiny 1-char wrap-tail button (e.g. `书` from `[やる気icon] や`)
    once the wrapped line merges into the exact catalogued effect with 1 dropped kana."""
    from unittest.mock import patch
    import numpy as np
    from gk.agent import training
    from gk.exam import customs

    if not (DATA / "master/customs.json").is_file():
        pytest.skip("local training master")
    if not training_debit.typed_guard():
        pytest.skip("rust training guard unavailable")

    # Exact live parked W17 `カスタマイズ実行確認` scene (Run #12 思い出し笑い+ やる気+ 40P).
    base_elements = [
        {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.025, 0.3963, 0.099]},
        {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
        {"kind": "text", "state": "", "text": "やる気+", "box": [0.4315, 0.2792, 0.1352, 0.026]},
        {"kind": "text", "state": "", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
        {"kind": "button", "state": "primary", "text": "书", "box": [0.8259, 0.4594, 0.0593, 0.0229]},
        {"kind": "button", "state": "secondary", "text": "315", "box": [0.0741, 0.6604, 0.4185, 0.075]},
        {"kind": "button", "state": "secondary", "text": "→", "box": [0.4926, 0.6604, 0.1389, 0.075]},
        {"kind": "button", "state": "secondary", "text": "275", "box": [0.6315, 0.6604, 0.2944, 0.075]},
        {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
        {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
        {"kind": "text", "state": "", "text": "45/45", "box": [0.4556, 0.0521, 0.1389, 0.0292]},
        {"kind": "text", "state": "", "text": "315", "box": [0.5037, 0.0844, 0.1019, 0.0302]},
        {"kind": "text", "state": "", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8222, 0.0208]},
        {"kind": "text", "state": "", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
        {"kind": "text", "state": "", "text": "思い出し笑い+", "box": [0.2889, 0.4, 0.2759, 0.0323]},
        {"kind": "text", "state": "", "text": "好印象+5", "box": [0.4167, 0.4271, 0.1648, 0.0292]},
        {"kind": "text", "state": "", "text": "に", "box": [0.3648, 0.45, 0.063, 0.0365]},
        {"kind": "text", "state": "", "text": "好印象が3以上の場合、", "box": [0.4185, 0.4562, 0.3519, 0.0271]},
        {"kind": "text", "state": "", "text": "る気+4", "box": [0.2907, 0.4854, 0.1222, 0.026]},
        {"kind": "text", "state": "", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
        {"kind": "text", "state": "", "text": "「メ二ュ>設定」からいつでも変更できます。", "box": [0.1852, 0.8083, 0.6296, 0.026]},
        {"kind": "badge", "state": "", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
        {"kind": "tile", "state": "", "text": "思い出し笑い", "class": "card", "box": [0.0778, 0.4031, 0.2, 0.1125]},
    ]
    card = "思い出し笑い+"
    entry = customs.master_customs(DATA)[customs.fold(card)]
    prev_variant = next(v for v in entry["variants"] if v["picks"] == [1, 0, 0])
    prev_rec = {**customs.master_variant(entry, prev_variant), "pick_counts": [1, 0, 0]}

    def make_state():
        st = produce.ProduceState(
            run_id="w42c-test",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=17,
            p_points=315,
            deck=[card],
        )
        st.campaign_origin = "orig-w42c"
        st.final_visit_confirmed = True
        st.custom_cards[card] = dict(prev_rec)
        st.custom_card_slots[card] = [0, 0]
        st.custom_receipts[card] = {"variant": dict(prev_rec), "slot": [0, 0], "copies": 1}
        st.tokubetsu_target_card = card
        st.tokubetsu_selected_slot = [0, 0]
        step = next(s for s in produce._training_steps(card, st) if s["option_label"] == "やる気+")
        st.tokubetsu_target_option = step["option_label"]
        st.tokubetsu_pending_variant = step["record"]
        st.tokubetsu_pending_cost = step["cost"]
        return st, step

    view = produce._as_view({"ts": 1798192733.7, "elements": base_elements})
    cleaned = training_debit.receipt_lines(view)
    assert not any(e.text == "书" for e in cleaned.elements)
    assert any(e.text == "好印象が3以上の場合、やる気+4" for e in cleaned.elements)

    st, step = make_state()
    frame = np.zeros((960, 540, 3), np.uint8)
    with patch.object(training, "tile_evidence", return_value=(True, False)):
        execute = training_debit.verify(view, st, step, frame)
    assert execute is not None and execute.text == "実行する"
    reason = f"confirm verified training at {step['cost']}P {card} {step['option_label']} 1,1,0"
    st.training_execution = (view.ts, execute.centre, reason)
    decision = produce_guard.ProduceGuard().check_training(view, execute.text, reason, execute.centre, st, DATA)
    assert decision["decision"] == "allow"

    # Negative guards: ASCII/digit/multi-char buttons, wrong value, or extra button without a dropped kana must fail.
    for mutated in (
        [{**e, "text": "4"} if e["text"] == "书" else e for e in base_elements],
        [{**e, "text": "P"} if e["text"] == "书" else e for e in base_elements],
        [{**e, "text": "購入"} if e["text"] == "书" else e for e in base_elements],
        [{**e, "text": "る気+5"} if e["text"] == "る気+4" else e for e in base_elements],
        [{**e, "text": "好印象が3以上の場合、や"} if e["text"] == "好印象が3以上の場合、" else e for e in base_elements],
    ):
        bad_view = produce._as_view({"ts": 1798192734.0, "elements": mutated})
        st_bad, step_bad = make_state()
        with patch.object(training, "tile_evidence", return_value=(True, False)):
            assert training_debit.verify(bad_view, st_bad, step_bad, frame) is None
        st_bad.training_execution = (bad_view.ts, execute.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            produce_guard.ProduceGuard().check_training(bad_view, "実行する", reason, execute.centre, st_bad, DATA)


def test_preview_matches_strips_single_merged_leading_stat_icon():
    """Wave 48D: strip a single merged leading non-numeric stat-icon OCR glyph
    (e.g. Run #13 W9 `今やる気+5` on 本番前夜+ やる気+ Lv1 preview) while keeping
    wrong values, wrong stat types, digits/signs, currency P, semantic prefixes,
    and multi-char prefixes strictly fail-closed."""
    from gk.agent import training

    # Exact bottom preview card elements from Run #13 W9 (/tmp/run13_ume_w2_scene.json).
    base_elements = [
        {"kind": "tile", "box": [0.05, 0.3667, 0.2037, 0.1146], "class": "card", "text": "本番前夜"},
        {"kind": "text", "box": [0.2648, 0.3625, 0.1907, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2667, 0.399, 0.4037, 0.0271], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.3889, 0.426, 0.1648, 0.0302], "text": "好印象+5"},
        {"kind": "text", "box": [0.337, 0.4552, 0.2148, 0.0271], "text": "今やる気+5"},
        {"kind": "text", "box": [0.2685, 0.4844, 0.2278, 0.026], "text": "レッスン中1回"},
    ]
    expected = ["レッスン開始時手札に入る", "好印象+5", "やる気+5"]

    def matches(effect_text: str, exp: list[str] = expected) -> bool:
        els = [
            {**e, "text": effect_text} if e["text"] == "今やる気+5" else e
            for e in base_elements
        ]
        view = produce._as_view({"ts": 1798206704.84, "elements": els})
        return training._preview_matches(view, view.all("tile")[0], "本番前夜+", exp, 0.5917)

    # Positive: Run #13 W9 exact merged stat-icon glyph, plus other stat-icon tokens & arrow prefix.
    assert matches("今やる気+5")
    assert matches("←今やる気+5")
    assert training.strip_leading_stat_icon("今やる気+5") == "やる気+5"
    assert training.strip_leading_stat_icon("今好印象+5") == "好印象+5"
    assert training.strip_leading_stat_icon("今パラメータ+10") == "パラメータ+10"
    assert training.strip_leading_stat_icon("今消費体力減少2ターン") == "消費体力減少2ターン"

    # Negative fail-closed: wrong value, wrong effect type, multi-char prefix, digits/signs, currency P, trailing garbage.
    for bad in (
        "今やる気+4",
        "今好印象+5",
        "今日やる気+5",
        "1やる気+5",
        "+やる気+5",
        "-やる気+5",
        "Pやる気+5",
        "今やる気+5余",
    ):
        assert not matches(bad), f"expected fail-closed rejection for {bad!r}"

    # Semantic compound prefixes (絶好調, 非全力, 非温存) must never be stripped.
    assert training.strip_leading_stat_icon("絶好調3ターン") == "絶好調3ターン"
    assert training.strip_leading_stat_icon("非全力状態の場合、全力値+2") == "非全力状態の場合、全力値+2"
    assert training.strip_leading_stat_icon("非温存状態の場合、スキルカード使用数追加+1") == "非温存状態の場合、スキルカード使用数追加+1"
    assert not matches("絶好調3ターン", ["レッスン開始時手札に入る", "好印象+5", "好調3ターン"])

    # Shared helper also cleans merged single-glyph leading stat icon in receipt_lines.
    if (DATA / "master/customs.json").is_file():
        receipt_view = produce._as_view({"ts": 1798206705.0, "elements": base_elements})
        cleaned = training_debit.receipt_lines(receipt_view)
        assert any(e.text == "やる気+5" for e in cleaned.elements)
        assert not any(e.text == "今やる気+5" for e in cleaned.elements)


def test_unpaid_preview_switches_option_when_ranking_changes_and_fails_closed(monkeypatch):
    """Wave 48F: on an unpaid カスタマイズメニュー preview (Run #13 W9 `本番前夜+`),
    if ranking changes from `やる気+` to `好印象+`, plan `select_custom_option` for
    `好印象+` (never `実行する`). Fail closed when the new option button is missing,
    ambiguous, unverified, or on a `カスタマイズ実行確認` confirmation modal."""
    import numpy as np
    from unittest.mock import patch
    from gk.agent import training

    if not (DATA / "master/customs.json").is_file():
        pytest.skip("local training master")

    # Exact unpaid カスタマイズメニュー elements from Run #13 W9 (/tmp/run13_ume_w9_scene.json).
    base_elements = [
        {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "特別指導", "state": "secondary"},
        {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基准 300", "state": "secondary"},
        {"kind": "button", "box": [0.3889, 0.0729, 0.2222, 0.0333], "text": "570", "state": "dim"},
        {"kind": "text", "box": [0.1056, 0.6792, 0.0333, 0.0198], "text": "?"},
        {"kind": "text", "box": [0.1148, 0.6385, 0.1593, 0.0281], "text": "コスト値-"},
        {"kind": "text", "box": [0.1852, 0.6781, 0.0574, 0.024], "text": "20"},
        {"kind": "text", "box": [0.4889, 0.6781, 0.0593, 0.024], "text": "40"},
        {"kind": "button", "box": [0.363, 0.6281, 0.2741, 0.0708], "text": "やる気+ ?", "state": "primary"},
        {"kind": "button", "box": [0.6667, 0.6281, 0.2741, 0.0708], "text": "好印象+ ?", "state": "primary"},
        {"kind": "button", "box": [0.7852, 0.7323, 0.2148, 0.0625], "text": "×終了", "state": "secondary"},
        {"kind": "button", "box": [0.5833, 0.7844, 0.213, 0.0396], "text": "合計あと2回", "state": "dim"},
        {"kind": "button", "box": [0.1204, 0.8167, 0.3537, 0.0625], "text": "一覧に戻る", "state": "secondary"},
        {"kind": "button", "box": [0.513, 0.8167, 0.3537, 0.0604], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.4093, 0.0396, 0.1907, 0.0292], "text": "36/44"},
        {"kind": "text", "box": [0.263, 0.0729, 0.087, 0.0312], "text": "-40"},
        {"kind": "text", "box": [0.263, 0.1313, 0.1926, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2667, 0.1698, 0.4037, 0.024], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.3889, 0.1979, 0.163, 0.025], "text": "好印象+5"},
        {"kind": "text", "box": [0.3852, 0.2229, 0.1685, 0.0302], "text": "やる気+4"},
        {"kind": "text", "box": [0.2704, 0.2552, 0.2241, 0.024], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.2648, 0.3625, 0.1907, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2667, 0.399, 0.4037, 0.0271], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.3889, 0.426, 0.1648, 0.0302], "text": "好印象+5"},
        {"kind": "text", "box": [0.337, 0.4552, 0.2148, 0.0271], "text": "今やる気+5"},
        {"kind": "text", "box": [0.2685, 0.4844, 0.2278, 0.026], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.35, 0.5917, 0.2981, 0.0208], "text": "カスタマイズメニュー"},
        {"kind": "text", "box": [0.1259, 0.6104, 0.1333, 0.0219], "text": "あと1回"},
        {"kind": "text", "box": [0.437, 0.6125, 0.1352, 0.0208], "text": "あと2回"},
        {"kind": "text", "box": [0.7389, 0.6115, 0.1333, 0.0219], "text": "あと2回"},
        {"kind": "text", "box": [0.7963, 0.6802, 0.0537, 0.0208], "text": "40"},
        {"kind": "tile", "box": [0.05, 0.1354, 0.2037, 0.1146], "class": "card", "text": "本番前夜"},
        {"kind": "tile", "box": [0.05, 0.3667, 0.2037, 0.1146], "class": "card", "text": "本番前夜"},
    ]

    card = "本番前夜+"

    def make_state():
        st = produce.ProduceState(
            run_id="w48f-test",
            scenario="初",
            difficulty="legend",
            idol="花海佑芽【The Rolling Riceball】",
            plan="ロジック",
            dry_run=False,
            week=9,
            p_points=570,
            deck=[card],
        )
        steps = produce._training_steps(card, st)
        yaruki = next(s for s in steps if s["option_label"] == "やる気+")
        kouinsho = next(s for s in steps if s["option_label"] == "好印象+")
        st.tokubetsu_target_card = card
        st.tokubetsu_selected_slot = [4, 7]
        st.tokubetsu_target_option = yaruki["option_label"]
        st.tokubetsu_pending_variant = yaruki["record"]
        st.tokubetsu_pending_cost = yaruki["cost"]
        return st, yaruki, kouinsho

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    def fake_rank(_cfg, _name, steps, audit, _deals, state=None):
        chosen = next(s for s in steps if s["option_label"] == "好印象+")
        audit["ranked"] = [{"target": _name, "candidate": chosen["option_label"], "delta_vs_base": 2272.38}]
        return chosen, 2272.38

    monkeypatch.setattr(produce, "_rank_training", fake_rank)
    training.clear_rank_cache()

    # 1. Positive: unpaid preview switches cleanly to `好印象+` (`select_custom_option`), NOT `実行する`.
    st, _yaruki, kouinsho = make_state()
    view = produce._as_view({"ts": 1798208200.99, "elements": base_elements})
    guard = produce_guard.ProduceGuard()
    rep = produce.scout_scene(view, st, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    tap = rep["planned_tap"]
    assert best["kind"] == "select_custom_option"
    assert best["option"] == "好印象+"
    assert best["cost"] == kouinsho["cost"]
    assert best["variant"] == kouinsho["record"]
    assert tap is not None and tap["label"] == "好印象+ ?"
    assert tap["label"] != "実行する"
    assert produce._anchored_tap(view, tap) is True
    assert guard.check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"
    assert st.p_points == 570 and not st.custom_cards

    # 2. Negative fail-closed: missing or ambiguous `好印象+` button never taps.
    missing_els = [e for e in base_elements if e["text"] != "好印象+ ?"]
    dup_els = [*base_elements, {"kind": "button", "box": [0.68, 0.635, 0.25, 0.06], "text": "好印象+ ?", "state": "primary"}]
    for els in (missing_els, dup_els):
        st_bad, _, _ = make_state()
        rep_bad = produce.scout_scene(
            produce._as_view({"ts": 1798208201.5, "elements": els}),
            st_bad,
            guard=guard,
            training_frame=frame,
        )
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"

    # 3. Negative fail-closed: non-switchable target (text-only without verified column,
    #    already-selected target, or missing pending preview state) waits with `training ranking changed`.
    text_only_els = [
        {**e, "kind": "text"} if e["text"] == "好印象+ ?" else e
        for e in base_elements
    ]
    st_text, _, _ = make_state()
    rep_text = produce.scout_scene(
        produce._as_view({"ts": 1798208202.0, "elements": text_only_els}),
        st_text,
        guard=guard,
        training_frame=frame,
    )
    assert rep_text["planned_tap"] is None
    assert rep_text["recommendation"]["best"]["reason"] == "training ranking changed"

    st_no_pending, _, _ = make_state()
    st_no_pending.tokubetsu_pending_cost = None
    st_no_pending.tokubetsu_pending_variant = None
    rep_no_pending = produce.scout_scene(view, st_no_pending, guard=guard, training_frame=frame)
    assert rep_no_pending["planned_tap"] is None
    assert rep_no_pending["recommendation"]["best"]["reason"] == "training ranking changed"

    with patch.object(training, "_picker_option_selected", return_value=True):
        st_sel, _, _ = make_state()
        rep_sel = produce.scout_scene(view, st_sel, guard=guard, training_frame=frame)
        assert rep_sel["planned_tap"] is None
        assert rep_sel["recommendation"]["best"]["reason"] == "training ranking changed"

    # 4. Negative fail-closed: on `カスタマイズ実行確認` confirmation modal, never confirm a mismatched option.
    modal_view, st_modal, modal_point, modal_reason = setup_review("debit")
    st_modal.tokubetsu_target_option = "好調+"
    rep_modal = produce.scout_scene(modal_view, st_modal, guard=guard, training_frame=frame)
    assert rep_modal["planned_tap"] is None
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(modal_view, "実行する", modal_reason, modal_point, st_modal, DATA)


def test_option_label_matches_wrapped_trailing_sign_and_fails_closed(monkeypatch):
    """Wave 49C: handle wrapped/dropped trailing `+`/`-` on long カスタマイズメニュー
    option labels (Run #13 W9 `元気な挨拶+`) while failing closed on ambiguous stems,
    short stems, wrong signs, wrong stems, or wrong prices."""
    import numpy as np
    from gk.agent import training, vision

    if not (DATA / "master/customs.json").is_file():
        pytest.skip("local training master")

    genki_labels = ["元気分パラメータ+", "やる気分パラメータ追加", "体力消費コスト値-"]

    # Positive unit checks: dropped trailing +/- on long unambiguous stems (and JP OCR fold).
    assert training._option_label_matches("元気分パラメータ", "元気分パラメータ+", genki_labels)
    assert training._option_label_matches("体力消費コスト値", "体力消費コスト値-", genki_labels)
    assert training._option_label_matches("やる気分パラメー夕追加", "やる気分パラメータ追加", genki_labels)
    assert training._option_label_matches("元気分パラメー夕", "元気分パラメータ+", genki_labels)

    # Negative fail-closed: ambiguous sign-stripped stems MUST NEVER match without the sign.
    for ambiguous in (
        ["パラメータ効果+", "パラメータ効果-"],
        ["パラメータ効果", "パラメータ効果+"],
        ["パラメータ効果", "パラメータ効果-"],
    ):
        for target in ambiguous:
            if target.endswith(("+", "-")):
                assert not training._option_label_matches("パラメータ効果", target, ambiguous)

    # Negative fail-closed: wrong sign, short stem (<4), wrong stem, or missing from all_labels.
    assert not training._option_label_matches("元気分パラメータ-", "元気分パラメータ+", genki_labels)
    assert not training._option_label_matches("体力消費コスト値+", "体力消費コスト値-", genki_labels)
    assert not training._option_label_matches("集中", "集中+", ["集中+", "好調+", "パラメータ追加"])
    assert not training._option_label_matches("やる気", "やる気+", ["やる気+", "好印象+", "コスト値-"])
    assert not training._option_label_matches("好印象分パラメータ", "元気分パラメータ+", genki_labels)
    assert not training._option_label_matches("元気分パラメータ", "元気分パラメータ+", [])

    # Exact Run #13 W9 grid elements (/tmp/run13_ume_w9b_scene.json, 元気な挨拶+ selected).
    base_elements = [
        {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "特別指導", "state": "secondary"},
        {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基准 300", "state": "secondary"},
        {"kind": "button", "box": [0.0593, 0.3865, 0.2741, 0.0708], "text": "元気分パラメータ P 40", "state": "primary"},
        {"kind": "button", "box": [0.363, 0.3865, 0.2741, 0.0708], "text": "やる気分パラメー 夕追加 P 70", "state": "primary"},
        {"kind": "button", "box": [0.6667, 0.3865, 0.2741, 0.0708], "text": "体力消費コスト値 20", "state": "primary"},
        {"kind": "button", "box": [0.3259, 0.8187, 0.35, 0.0583], "text": "カスタマイズ", "state": "primary"},
        {"kind": "button", "box": [0.7852, 0.8167, 0.2148, 0.0625], "text": "×終了", "state": "secondary"},
        {"kind": "text", "box": [0.4481, 0.0385, 0.1519, 0.0292], "text": "36/44"},
        {"kind": "text", "box": [0.5056, 0.0708, 0.1056, 0.0344], "text": "490"},
        {"kind": "text", "box": [0.2574, 0.1333, 0.2389, 0.0333], "text": "元気な挨拶+"},
        {"kind": "text", "box": [0.3315, 0.174, 0.1648, 0.0281], "text": "体力消費3"},
        {"kind": "text", "box": [0.3407, 0.2031, 0.5315, 0.0271], "text": "元気の120％分パラメータ上昇"},
        {"kind": "text", "box": [0.2741, 0.2323, 0.2222, 0.024], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.3537, 0.3573, 0.2944, 0.0177], "text": "カスタマイズメニュー"},
        {"kind": "text", "box": [0.1852, 0.4167, 0.0204, 0.0094], "text": "+"},
        {"kind": "text", "box": [0.2444, 0.7833, 0.5148, 0.0208], "text": "カスタマイズ可能スキルカードあと1枚"},
        {"kind": "tile", "box": [0.05, 0.1417, 0.2037, 0.1146], "class": "card", "text": "元気な挨拶"},
        {"kind": "tile", "box": [0.7333, 0.4958, 0.2, 0.1125], "class": "card", "text": "元気な挨拶"},
    ]

    card = "元気な挨拶+"

    def make_state():
        st = produce.ProduceState(
            run_id="w49c-test",
            scenario="初",
            difficulty="legend",
            idol="花海佑芽【The Rolling Riceball】",
            plan="ロジック",
            dry_run=False,
            week=9,
            p_points=490,
            deck=[card],
            tokubetsu_customize_count=1,
            tokubetsu_target_card=card,
            tokubetsu_selected_slot=[8, 6],
            tokubetsu_target_option="元気分パラメータ+",
        )
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(
        vision,
        "tile_selected",
        lambda _f, box, margin=0: abs(box[0] - 0.7333 * 540) < 15 and abs(box[1] - 0.4958 * 960) < 15,
    )

    def fake_rank(_cfg, _name, steps, audit, _deals, state=None):
        chosen = next(s for s in steps if s["option_label"] == "元気分パラメータ+")
        audit["ranked"] = [{"target": _name, "candidate": chosen["option_label"], "delta_vs_base": 1535.62}]
        return chosen, 1535.62

    monkeypatch.setattr(produce, "_rank_training", fake_rank)
    training.clear_rank_cache()

    guard = produce_guard.ProduceGuard()
    st = make_state()
    view = produce._as_view({"ts": 1798209784.94, "elements": base_elements})
    rep = produce.scout_scene(view, st, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    tap = rep["planned_tap"]
    assert best["kind"] == "tap_customize"
    assert best["target"] == card
    assert best["option"] == "元気分パラメータ+"
    assert best["cost"] == 40
    assert tap is not None and tap["label"] == "カスタマイズ"
    assert produce._anchored_tap(view, tap) is True
    assert guard.check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"

    # Negative fail-closed: wrong cost or wrong stem on any option button still waits.
    for old_text, new_text in (
        ("体力消費コスト値 20", "体力消費コスト値 40"),
        ("元気分パラメータ P 40", "元気分パラメータ P 70"),
        ("元気分パラメータ P 40", "好印象分パラメータ P 40"),
    ):
        mutated = [
            {**e, "text": new_text} if e["text"] == old_text else e
            for e in base_elements
        ]
        rep_bad = produce.scout_scene(
            produce._as_view({"ts": 1798209786.0, "elements": mutated}),
            make_state(),
            guard=guard,
            training_frame=frame,
        )
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"
