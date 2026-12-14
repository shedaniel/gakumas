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


@pytest.mark.parametrize("change", ["point", "time", "other_slot", "missing_receipt", "stale_proof"])
def test_bad_link_never_reaches_execution(change):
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
    else:
        st.prior_history.pop()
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
