"""Payment decisions require the exact training card, effect and P arithmetic."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.config import CONFIG
from gk.agent import produce as p, training_debit as debit

ROOT = Path(__file__).resolve().parents[3]


def context():
    state = p.ProduceState(run_id="sample", idol="葛城リーリヤ【Agitato】", plan="センス")
    state.campaign_origin = "sample"
    state.final_visit_confirmed = True
    state.week = state.total_weeks - 1
    state.deck = ["楽観的+", "楽観的+"]
    state.p_points = 270
    state.tokubetsu_target_card = "楽観的+"
    state.tokubetsu_target_option = "パラメータ追加"
    state.tokubetsu_selected_slot = [4, 6]
    state.tokubetsu_pending_cost = 70
    step, = (x for x in p._training_steps("楽観的+", state) if x["option_label"] == "パラメータ追加")
    state.tokubetsu_pending_variant = step["record"]
    return state


@pytest.fixture
def payment(monkeypatch):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-debit.json").read_text())
    view = p._as_view({"elements": [dict(row, box=row["box_xywh"], tile_class="card", **{"class":"card"})
                                 for row in rows], "ts": 120})
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    st = context()
    assert debit.verify(view, st, debit.quoted_step(st), object())
    return st, view


@pytest.mark.parametrize(("found","changed"), [
    ("-70", "-80"), ("70", "90"), ("200", "220"), ("270", "280"), ("パラメータ+6", "パラメータ+5"),
    ("楽観的+", "楽観的"), ("楽観的", "静かな意志"), ("メキャンセル", "次へ"), ("実行する", "購入"),
    ("カスタマイズ実行確認", ""), ("パラメータ追加", "集中追加")])
def test_mismatch_blocks(payment, found, changed):
    st, view = payment
    view.elements = [replace(el, text=changed) if el.text == found else el for el in view.elements]
    assert debit.verify(view, st, debit.quoted_step(st), object()) is None


@pytest.mark.parametrize(("name","value"),[("campaign_origin",""),("final_visit_confirmed",False),
                                            ("tokubetsu_selected_slot",None),("p_points",255),
                                            ("tokubetsu_pending_cost",90),("week",9)])
def test_checkpoint_required(payment, name, value):
    st, view = payment
    step = debit.quoted_step(st)
    setattr(st, name, value)
    assert debit.verify(view, st, step, object()) is None


def test_authorization_is_single_use_even_on_failure(payment):
    st, view = payment
    def request():
        run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()))
        return asyncio.run(debit.plan(run, view, st, {"parsed":{}}))["planned_tap"]
    assert request() is None
    match = debit.verify(view, st, debit.quoted_step(st), object())
    st.training_authorization = (view.ts-1, match.centre)
    assert request() is None and st.training_authorization is None
    st.training_authorization = (view.ts, match.centre)
    assert request()["label"] == "実行する"
    assert request() is None
    assert st.p_points == 270 and not st.custom_cards


def test_original_frame_without_mock():
    path = CONFIG.data / "produce/reviews/20261212-w17debit.json"
    if not path.exists() or not path.with_suffix(".jpg").exists():
        pytest.skip("local W17 capture")
    st = context()
    view = p._as_view(json.loads(path.read_text())["payload"])
    result = debit.verify(view, st, debit.quoted_step(st), cv2.imread(str(path.with_suffix(".jpg"))))
    assert result and result.text == "実行する"


@pytest.mark.parametrize("case", ["changed_leader", "same_read", "consumed", "stale", "different_budget", "good"])
def test_immediate_selection_rechecked_before_debit(payment, monkeypatch, case):
    st, view = payment
    step = debit.quoted_step(st)
    second = replace(view, ts=view.ts + int(case!="same_read"))
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view.ts-(31 if case=="stale" else 1),
                                     250 if case=="different_budget" else 270)
    if case == "consumed":
        st.tokubetsu_pending_confirm = None
    monkeypatch.setattr(p, "_rank_training", lambda *_: None if case=="changed_leader" else (step, 1.0))
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()),
                          scene=lambda *_: asyncio.sleep(0, result=second))
    result = asyncio.run(debit.continue_review(run, st, view, 32))
    assert st.tokubetsu_pending_confirm is None
    assert bool(st.training_authorization) == (case == "good")
    assert bool(st.training_cancel_authorization) == (case == "changed_leader")
    payment = asyncio.run(debit.plan(run, result, st, {"parsed":{}}))
    assert payment["screen_info"]["cues"] == [debit.HEADER]
    if case == "good":
        assert payment["planned_tap"] and payment["planned_tap"]["label"] == "実行する"
    elif case == "changed_leader":
        assert payment["recommendation"]["best"]["kind"] == "cancel_superseded_training"
        assert payment["planned_tap"] and payment["planned_tap"]["allow_cancel"] is True
    else:
        assert payment["planned_tap"] is None
    assert st.training_authorization is None
    assert st.training_cancel_authorization is None


def test_only_proven_customization_slots_restore():
    st = context()
    st.custom_cards["楽観的+"] = debit.quoted_step(st)["record"]
    st.custom_card_slots["楽観的+"] = [4, 6]
    saved = st.to_dict()
    restored = p.ProduceState.from_dict(saved)
    assert "custom_card_slots" in p.campaign_state.DURABLE
    assert restored.custom_card_slots == {"楽観的+":[4,6]}
    assert restored.training_authorization is None
    saved["custom_card_slots"] = {"楽観的+":[4, None], "存在感+":[1,2]}
    assert not p.ProduceState.from_dict(saved).custom_card_slots


def level_one():
    st = context()
    name = st.tokubetsu_target_card
    record = st.tokubetsu_pending_variant
    slot = st.tokubetsu_selected_slot
    st.custom_cards[name] = record
    st.custom_card_slots[name] = list(slot)
    st.custom_receipts[name] = {"slot":list(slot),"variant":record,"copies":2}
    st.p_points = 200
    st.tokubetsu_target_option = None
    st.tokubetsu_pending_cost = None
    st.tokubetsu_pending_variant = None
    st.tokubetsu_customize_count = 1
    return st


@pytest.mark.parametrize("invalid",["name","debit","variant","wrong_action","repeated",None])
def test_completion_uses_attested_debit_only(invalid):
    st = level_one()
    st.p_points = 270
    st.custom_receipts.clear()
    name = st.tokubetsu_target_card
    text = ("国民的アイドル+" if invalid=="name" else name)+"をカスタマイズしました"
    decision = {"kind":"confirm_customize" if invalid!="wrong_action" else "tap_customize",
                "target":name, "option":"パラメータ追加", "cost":70,
                "variant":st.custom_cards[name] if invalid!="variant" else {}}
    st.history = [{"recommendation":{"best":decision}, "week":17, "p_points":270,
                   "planned_tap":{"label":"実行する"}}]
    if invalid=="repeated":
        st.history.append({"planned_tap":{"label":text}})
    view = p._as_view({"elements": [
        {"kind": "text", "text": text, "box": [0.16, 0.76, 0.66, 0.03]},
        {"kind": "text", "text": "270", "box": [0.51, 0.07, 0.10, 0.03]},
        {"kind": "text", "text": "-70" if invalid != "debit" else "-80", "box": [0.26, 0.07, 0.09, 0.03]},
    ]})
    reply = debit.collect(view,st)
    assert bool(reply["planned_tap"]) == (not invalid)
    assert st.p_points == (270 if invalid else 200)
    if not invalid:
        assert reply["planned_tap"]["label"] == text
        assert st.custom_receipts[name]["copies"] == 2
        assert p.ProduceState.from_dict(st.to_dict()).custom_receipts == st.custom_receipts


@pytest.mark.parametrize("invalid",["changed_fee","wrong_turn_count","lost_effect",None])
def test_cumulative_receipt(monkeypatch,invalid):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-plus.json").read_text())
    changes = {"changed_fee":("40","80"),"wrong_turn_count":("好調5ターン","好調4ターン"),
               "lost_effect":("パラメータ+6","")}
    if invalid:
        before, after = changes[invalid]
        for row in rows:
            if row.get("text")==before:
                row["text"]=after
    view = p._as_view({"elements": [dict(row, box=row["box_xywh"], **{"class":"card"}) for row in rows], "ts":120})
    monkeypatch.setattr(debit.training,"tile_evidence",lambda *_:(True,False))
    st = level_one()
    step, = (x for x in p._training_steps("楽観的+",st) if x["option_label"]=="好調+")
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_cost = step["cost"]
    el = debit.verify(view, st, step, object())
    if invalid:
        assert el is None
        return
    assert el
    st.training_authorization = (view.ts,el.centre)
    request = asyncio.run(debit.plan(SimpleNamespace(frame=lambda:asyncio.sleep(0,result=object())),
                                     view,st,{"parsed":{}}))
    assert request["planned_tap"]["reason"] == "confirm verified training at 40P 楽観的+ 好調+ 0,1,1"


@pytest.mark.parametrize("positive",[True, False])
def test_repeat_ranks_only_one_changed_copy_against_keeping_current(monkeypatch, positive):
    st = level_one()
    cfg = dict(st.to_state_cfg(), custom={}, custom_instances={"0":{
        "name":"楽観的+", "record":st.custom_cards["楽観的+"], "slot":[4,6], "basis":"exchangeable"}})
    steps = p._training_steps("楽観的+", st)

    def rank(config,name,variants,**kw):
        assert name=="楽観的+" and not config.get("custom_instances") and not config.get("custom")
        assert config["deck"].count(name)==2
        assert variants[-1][0]=="keep_current"
        return [p.produce_pick.PickEval(label, 2000, gain, .8, .01)
                for (label,_),gain in zip(variants,[1200,1800,1400 if positive else 2200])]
    monkeypatch.setattr(p.produce_pick,"rank_customs",rank)
    audit={"ranked":[]}
    result=p._rank_training(cfg,"楽観的+",steps,audit,128)
    assert len(audit["ranked"])==2
    assert "win_rate_vs_base" not in audit["ranked"][0]
    if positive:
        assert result[0]["record"]["pick_counts"]==[0,1,1] and result[1]==400
    else:
        assert result is None


def retained():
    st = level_one()
    name = st.tokubetsu_target_card
    prior = next(step for step in p._training_steps(name,st) if step["option_label"]=="好調+")
    st.custom_cards[name] = prior["record"]
    st.custom_receipts[name]["variant"] = prior["record"]
    st.p_points = 160
    next_level = next(step for step in p._training_steps(name,st) if step["option_label"]=="好調+")
    st.tokubetsu_pending_variant = next_level["record"]
    st.tokubetsu_target_option = next_level["option_label"]
    st.tokubetsu_pending_cost = next_level["cost"]
    def action(kind, label, points, **fields):
        return {"week":17,"screen":"consult","planned_tap":{"label":label},"p_points":points,
                "recommendation":{"best":{"kind":kind,"target":name,"cost":40,**fields}}}
    st.prior_history=[
        action("confirm_customize","実行する",200,option="好調+",variant=prior["record"]),
        action("ack_custom_receipt",name+"をカスタマイズしました",160,balance=160),
        action("tap_customize_confirm","実行する",160,option="好調+",variant=next_level["record"],automatic_preview=True)]
    return st,next_level


@pytest.mark.parametrize("invalid",["different_slot","other_card","lost_ack","changed_effect","stale",
                                   "unsigned_unsupported","missing_flag","other_option","repeated",None])
def test_retained_preview_requires_verified_chain(monkeypatch,invalid):
    st,step=retained()
    rows=json.loads((ROOT/"crates/gk-produce/tests/fixtures/training-retained.json").read_text())
    view=p._as_view({"elements":[dict(row,box=row["box_xywh"],**{"class":"card"}) for row in rows],"ts":120})
    monkeypatch.setattr(debit.training,"tile_evidence",lambda *_:(True,False))
    monkeypatch.setattr(debit,"typed_guard",lambda:invalid!="unsigned_unsupported")
    if invalid=="different_slot":
        st.tokubetsu_selected_slot=[5,6]
    if invalid=="other_card":
        st.prior_history[1]["recommendation"]["best"]["target"]="存在感+"
    if invalid=="lost_ack":
        del st.prior_history[1]
    if invalid=="changed_effect":
        view.elements=[replace(e,text="好調5ターン") if e.text=="好調6ターン" else e for e in view.elements]
    if invalid=="stale":
        st.prior_history[0]["p_points"]=270
    if invalid=="missing_flag":
        st.prior_history[-1]["recommendation"]["best"].pop("automatic_preview")
    if invalid=="other_option":
        st.prior_history[0]["recommendation"]["best"]["option"]="集中+"
    if invalid=="repeated":
        st.history=[st.prior_history[-1]]
    el=debit.verify(view,st,step,object())
    if invalid in ("changed_effect", "unsigned_unsupported"):
        assert el is None
        return
    if invalid:
        assert not debit.automatic_preview(st)
        return
    assert el and debit.automatic_preview(st)
    st.training_authorization=(view.ts,el.centre)
    request=asyncio.run(debit.plan(SimpleNamespace(frame=lambda:asyncio.sleep(0,result=object())),
                                   view,st,{"parsed":{}}))
    reason="confirm verified training at 40P 楽観的+ 好調+ 0,2,1"
    assert request["planned_tap"]["reason"]==reason
    assert st.training_execution==(view.ts,el.centre,reason)
    assert request["recommendation"]["best"]["automatic_preview"]
    assert "training_execution" not in st.to_dict()


def test_no_untyped_debit_even_at_verified_price(payment, monkeypatch):
    state, view = payment
    monkeypatch.setattr(debit, "typed_guard", lambda: False)
    assert debit.verify(view, state, debit.quoted_step(state), object()) is None


def test_catalog_wrap_preserves_observations(payment):
    state, view = payment
    line = view.find("パラメータ+6")
    x, y, w, h = line.box
    line.text = "パラメータ"
    suffix = replace(line, text="+6", box=(x, y+h/2, w, h))
    view.elements.insert(0, suffix)
    joined = debit.receipt_lines(view)
    assert any(e.text == "パラメータ+6" for e in joined.elements)
    assert line.text == "パラメータ" and suffix in view.elements
    suffix.text = "+999"
    assert suffix in debit.receipt_lines(view).elements


def test_receipt_lines_filters_above_header_chrome_and_preserves_safety(payment):
    from gk.agent.scene import El

    st, view = payment
    header = view.find(debit.HEADER)
    above_y = max(0.0, header.box[1] - 0.05)

    # Non-numeric, non-danger secondary background chrome above header is dropped regardless of x.
    for bg_text, x_pos in (("基", 0.72), ("審査基準", 0.73), ("特別指導", 0.04), ("メニュー", 0.50)):
        bg = El("button", (x_pos, above_y, 0.12, 0.03), bg_text, "secondary")
        cleaned = debit.receipt_lines(replace(view, elements=[*view.elements, bg]))
        assert all(e.text != bg_text for e in cleaned.elements)
        assert debit.verify(replace(view, elements=[*view.elements, bg]), st, debit.quoted_step(st), object()) is not None

    # Currency 'P', numeric buttons, modal action labels, and danger buttons are NEVER dropped.
    for kept_text in ("P", "-40", "950 審査基準", "カスタマイズ", "実行する", "ジュエル購入", "リタイア"):
        el = El("button", (0.72, above_y, 0.15, 0.03), kept_text, "secondary")
        cleaned = debit.receipt_lines(replace(view, elements=[*view.elements, el]))
        assert any(e.text == kept_text for e in cleaned.elements)

    # Settings note OCR drift normalizes via ocr_norm.match_canonical.
    for note in ("「メ二ュー>設定」からいつでも変更できます。", "「メニュ>設定」からいつでも変更できます。"):
        note_el = El("text", (0.18, 0.81, 0.62, 0.025), note)
        cleaned = debit.receipt_lines(replace(view, elements=[*view.elements, note_el]))
        assert any(e.text == debit.SETTINGS_NOTE for e in cleaned.elements)


def test_receipt_lines_normalizes_effect_kana_drop_but_blocks_digit_change():
    from gk.agent.scene import El, View

    base = View(
        [
            El("tile", (0.078, 0.403, 0.200, 0.113), "存在感", tile_class="card"),
            El("text", (0.289, 0.400, 0.157, 0.032), "存在感+"),
            El("text", (0.352, 0.428, 0.269, 0.028), "好調消費1タン"),
            El("text", (0.363, 0.451, 0.067, 0.037), "M"),
            El("text", (0.420, 0.456, 0.128, 0.026), "集中+5"),
            El("text", (0.365, 0.484, 0.480, 0.026), "スキルカード使用数追加+1"),
            El("text", (0.320, 0.513, 0.550, 0.027), "手札をすべてレッスン中強化"),
        ],
        ts=10.0,
    )
    cleaned = debit.receipt_lines(base)
    texts = [e.text for e in cleaned.elements if e.kind == "text"]
    assert "好調消費1ターン" in texts
    assert "M" not in texts

    # Digit mismatch ('0タン' vs '1ターン') must never rewrite across digits.
    bad_digit = replace(base, elements=[replace(e, text="好調消費0タン") if e.text == "好調消費1タン" else e for e in base.elements])
    cleaned_bad = debit.receipt_lines(bad_digit)
    assert "好調消費1ターン" not in [e.text for e in cleaned_bad.elements]


def test_authorize_honors_terminal_deals_and_reuses_hub_subset_cache(monkeypatch):
    from unittest.mock import patch
    from gk.agent import terminal

    st = context()
    st.terminal_version = 1
    st.deck = ["楽観的+", "存在感+"]
    st.p_points = 270
    step = debit.quoted_step(st)
    btn = SimpleNamespace(centre=(0.7, 0.8), box=(0.6, 0.77, 0.2, 0.06))
    monkeypatch.setattr(debit, "verify", lambda *a, **kw: btn)
    monkeypatch.setattr(debit, "_measured_cost", lambda *a, **kw: None)

    # 1. Non-terminal fallback keeps the 128-deal floor; terminal_version=1 honors deals=32.
    seen_deals = []
    def fake_rank(cfg, name, steps, audit, deals, *, state=None):
        seen_deals.append((getattr(state, "terminal_version", 0) if state else 0, deals))
        return (step, 500.0)

    with patch.object(p, "_rank_training", side_effect=fake_rank):
        debit.authorize(st, SimpleNamespace(ts=10.0), SimpleNamespace(ts=11.0), object(), 32)
        st_legacy = context()
        st_legacy.terminal_version = 0
        debit.authorize(st_legacy, SimpleNamespace(ts=10.0), SimpleNamespace(ts=11.0), object(), 32)
    assert seen_deals == [(1, 32), (0, 128)]

    # 2. With Hub multi-card report in cache, authorize() projects single-card subset with zero Rust calls.
    steps_rakkan = [s for s in p._training_steps("楽観的+", st) if s["cost"] <= st.p_points and debit.provable_step("楽観的+", st, s)]
    steps_sonzai = [s for s in p._training_steps("存在感+", st) if s["cost"] <= st.p_points and debit.provable_step("存在感+", st, s)]
    hub_actions = [
        ("楽観的+", ("customize", "楽観的+", s["step_label"]), dict(kind="training", picks=s["next_picks"], price=s["cost"]))
        for s in steps_rakkan
    ] + [
        ("存在感+", ("customize", "存在感+", s["step_label"]), dict(kind="training", picks=s["next_picks"], price=s["cost"]))
        for s in steps_sonzai
    ]
    rust_calls = []

    def fake_produce_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        rust_calls.append(req)
        ranked = []
        for idx, ch in enumerate(req["choices"]):
            is_winner = ch.get("kind") == "training" and ch.get("index") == 0 and ch.get("picks") == step["next_picks"]
            delta = 400.0 if is_winner else (0.0 if idx == 0 else 50.0)
            ranked.append({
                "index": idx,
                "mean_grade": 18000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.9 if is_winner else 0.5,
                "paired_se_vs_base": 10.0,
                "seeds_evaluated": req["config"]["deals"],
                "eliminated": False,
            })
        ranked.sort(key=lambda r: (-r["mean_grade"], r["index"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    real_rust = terminal._rust.load()
    fake_rust = type("FakeRust", (), {
        "__getattr__": lambda self, name: getattr(real_rust, name),
        "produce_terminal": staticmethod(fake_produce_terminal),
    })()
    cache = {}
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=fake_rust),
    ):
        tok = terminal._session.set({"cache": cache, "keys": [], "fresh": False, "miss": False})
        try:
            terminal.deck_actions(st, hub_actions, 32, True)
        finally:
            terminal._session.reset(tok)
        assert len(rust_calls) == 1 and rust_calls[0]["config"]["deals"] == 32
        debit.authorize(st, SimpleNamespace(ts=12.0), SimpleNamespace(ts=13.0), object(), 32, cache=cache)
        assert len(rust_calls) == 1
        assert st.training_authorization == (13.0, (0.7, 0.8))


def test_success_lines_uses_anchor_geometry_without_vertical_band():
    from gk.agent.scene import El, View

    # 1. High-Y shifted layout (above old 0.68..0.88 band): split inside suffix ("を" + "カスタマイズしました").
    shifted_split = View([
        El("text", (0.18, 0.22, 0.44, 0.03), "楽観的+を"),
        El("text", (0.26, 0.26, 0.30, 0.03), "カスタマイズしました"),
    ], ts=10.0)
    lines = debit._success_lines(shifted_split)
    assert [e.text for e in lines] == ["楽観的+をカスタマイズしました"]
    assert debit.success(shifted_split)

    # 2. High-Y shifted layout: split right before suffix ("楽観的+" + "をカスタマイズしました"), centered.
    shifted_exact = View([
        El("text", (0.12, 0.20, 0.76, 0.03), "楽観的+"),
        El("text", (0.30, 0.24, 0.40, 0.03), "をカスタマイズしました"),
    ], ts=10.0)
    assert [e.text for e in debit._success_lines(shifted_exact)] == ["楽観的+をカスタマイズしました"]

    # 3. Unrelated text in another column between lines does not break valid adjacent pairing.
    interleaved = View([
        El("text", (0.15, 0.30, 0.45, 0.03), "楽観的+を"),
        El("text", (0.78, 0.32, 0.12, 0.03), "270"),
        El("text", (0.20, 0.34, 0.36, 0.03), "カスタマイズしました"),
    ], ts=10.0)
    assert [e.text for e in debit._success_lines(interleaved)] == ["楽観的+をカスタマイズしました"]

    # 4. Distant lines (> 2.5 * line height) or non-overlapping columns must NOT pair.
    too_far = View([
        El("text", (0.18, 0.15, 0.44, 0.03), "楽観的+を"),
        El("text", (0.20, 0.40, 0.36, 0.03), "カスタマイズしました"),
    ], ts=10.0)
    assert debit._success_lines(too_far) == []
    assert not debit.success(too_far)

    other_col = View([
        El("text", (0.05, 0.30, 0.20, 0.03), "楽観的+を"),
        El("text", (0.60, 0.34, 0.35, 0.03), "カスタマイズしました"),
    ], ts=10.0)
    assert debit._success_lines(other_col) == []

    # 5. collect() settles cleanly on a high-Y shifted wrapped completion screen.
    st = level_one()
    st.p_points = 270
    st.custom_receipts.clear()
    name = st.tokubetsu_target_card
    decision = {
        "kind": "confirm_customize", "target": name, "option": "パラメータ追加", "cost": 70,
        "variant": st.custom_cards[name],
    }
    st.history = [{"recommendation": {"best": decision}, "week": 17, "p_points": 270,
                   "planned_tap": {"label": "実行する"}}]
    collect_view = View([
        El("text", (0.18, 0.22, 0.44, 0.03), f"{name}を"),
        El("text", (0.26, 0.26, 0.30, 0.03), "カスタマイズしました"),
        El("text", (0.50, 0.08, 0.10, 0.03), "270"),
        El("text", (0.08, 0.05, 0.10, 0.03), "-70"),
    ], ts=12.0)
    reply = debit.collect(collect_view, st)
    assert reply["planned_tap"] is not None
    assert reply["planned_tap"]["label"] == f"{name}をカスタマイズしました"
    assert st.p_points == 200
    assert st.custom_receipts[name]["copies"] == 2


def test_training_wait_and_loading_overlay_summary_safe(tmp_path, monkeypatch):
    import shutil
    from gk.agent.scene import El, View
    from test_produce import FakeProduceRun

    w1 = p._training_wait(
        {"screen": "consult", "parsed": {}, "screen_info": {"cues": []}},
        "await matching training completion after payment",
    )
    assert w1["screen_info"] == {
        "cues": [],
        "summary": "await matching training completion after payment",
    }
    assert w1["recommendation"]["best"] == {
        "kind": "wait_training_grid",
        "reason": "await matching training completion after payment",
    }
    assert w1["planned_tap"] is None

    w2 = p._training_wait({"screen": "consult", "parsed": {}}, "await training frame")
    assert w2["screen_info"] == {"cues": [], "summary": "await training frame"}
    assert w2["recommendation"]["best"] == {"kind": "wait_training_grid", "reason": "await training frame"}
    assert w2["planned_tap"] is None

    class _Run(FakeProduceRun):
        tapped_at = 0.0

        async def frame(self):
            return object()

    (tmp_path / "master").mkdir()
    shutil.copyfile(CONFIG.data / "master/customs.json", tmp_path / "master/customs.json")
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(p, "SETTLE_FAST_S", 0)
    monkeypatch.setattr(p, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0)

    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-debit.json").read_text())
    debit_view = p._as_view({"elements": [dict(row, box=row["box_xywh"], **{"class": "card"}) for row in rows], "ts": 120.0})
    st = context()
    match = debit.verify(debit_view, st, debit.quoted_step(st), object())
    assert match is not None
    st.training_authorization = (debit_view.ts, match.centre)
    name = st.tokubetsu_target_card

    loading_view = View([
        El("button", (0.04, 0.02, 0.22, 0.09), "特別指導", "secondary"),
        El("text", (0.35, 0.59, 0.30, 0.03), "カスタマイズメニュー"),
        El("text", (0.30, 0.45, 0.40, 0.04), "NOW LOADING"),
    ], ts=121.0)
    receipt_view = View([
        El("text", (0.18, 0.22, 0.44, 0.03), f"{name}を"),
        El("text", (0.26, 0.26, 0.30, 0.03), "カスタマイズしました"),
        El("text", (0.50, 0.08, 0.10, 0.03), "270"),
        El("text", (0.08, 0.05, 0.10, 0.03), "-70"),
    ], ts=122.0)

    original_scout = p._scout_live_scene
    seeded = False
    observed_state: list[p.ProduceState] = []

    async def observe(r, view, state, deals, guard):
        nonlocal seeded
        if not seeded:
            seeded = True
            for attr in (
                "week", "idol", "plan", "p_points", "deck", "campaign_origin",
                "final_visit_confirmed", "tokubetsu_target_card", "tokubetsu_target_option",
                "tokubetsu_selected_slot", "tokubetsu_pending_cost", "tokubetsu_pending_variant",
                "training_authorization",
            ):
                setattr(state, attr, getattr(st, attr))
        observed_state.append(state)
        return await original_scout(r, view, state, deals, guard)

    monkeypatch.setattr(p, "_scout_live_scene", observe)
    run = _Run([debit_view, loading_view, receipt_view], args={"dry_run": "0", "max_steps": "3"}, data_dir=tmp_path)
    asyncio.run(p.produce_play(run))

    step_logs = [text for _kind, text in run.steps]
    assert any(
        "waiting for loading overlay on consult" in msg
        and "await matching training completion after payment" in msg
        for msg in step_logs
    ), step_logs
    assert [tap[0] for tap in run.taps] == ["実行する", f"{name}をカスタマイズしました"]
    assert observed_state[-1].p_points == 200
    assert observed_state[-1].custom_receipts[name]["copies"] == 2

    async def missing_summary_scout(r, view, state, deals, guard):
        return {
            "screen": "consult",
            "screen_info": {"cues": []},
            "parsed": {},
            "recommendation": {"best": {"kind": "wait_training_grid", "reason": "missing summary fallback"}},
            "planned_tap": None,
        }

    fallback_dir = tmp_path / "fallback"
    monkeypatch.setattr(p, "_scout_live_scene", missing_summary_scout)
    run2 = _Run([loading_view], args={"dry_run": "0", "max_steps": "1"}, data_dir=fallback_dir)
    asyncio.run(p.produce_play(run2))
    assert any(
        "waiting for loading overlay on consult" in msg and "missing summary fallback" in msg
        for _kind, msg in run2.steps
    ), run2.steps


def test_upgraded_tile_label_verifies_and_passes_guard(monkeypatch):
    """W17 特別指導 modal with upgraded tile label (e.g. アドリブ+) verifies and passes ProduceGuard."""
    from gk.agent import produce_guard

    st = p.ProduceState(run_id="sample-adlib", idol="葛城リーリヤ【Agitato】", plan="センス")
    st.campaign_origin = "sample-adlib"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.deck = ["アドリブ+", "スリリング+"]
    st.p_points = 558
    st.tokubetsu_target_card = "アドリブ+"
    st.tokubetsu_target_option = "集中追加"
    st.tokubetsu_selected_slot = [4, 7]
    st.tokubetsu_pending_cost = 70
    step, = (x for x in p._training_steps("アドリブ+", st) if x["option_label"] == "集中追加")
    st.tokubetsu_pending_variant = step["record"]

    view = p._as_view({
        "ts": 200.0,
        "elements": [
            {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70 P", "state": "secondary"},
            {"kind": "button", "box": [0.037, 0.1417, 0.7685, 0.05], "text": "カスタマイズ実行確認", "state": "secondary"},
            {"kind": "button", "box": [0.363, 0.2677, 0.2759, 0.0708], "text": "集中追加", "state": "primary"},
            {"kind": "button", "box": [0.0741, 0.6615, 0.4148, 0.075], "text": "558", "state": "secondary"},
            {"kind": "button", "box": [0.4889, 0.6615, 0.1463, 0.075], "text": "→", "state": "secondary"},
            {"kind": "button", "box": [0.6352, 0.6615, 0.2926, 0.075], "text": "488", "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.876, 0.3556, 0.0625], "text": "メキャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5204, 0.8781, 0.3537, 0.0594], "text": "実行する", "state": "primary"},
            {"kind": "text", "box": [0.4593, 0.0531, 0.1352, 0.0271], "text": "36/45"},
            {"kind": "text", "box": [0.5093, 0.0865, 0.0944, 0.0271], "text": "558"},
            {"kind": "text", "box": [0.087, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
            {"kind": "text", "box": [0.4889, 0.3177, 0.0593, 0.024], "text": "70"},
            {"kind": "text", "box": [0.0778, 0.3573, 0.1185, 0.0292], "text": "実行後"},
            {"kind": "text", "box": [0.2907, 0.4, 0.1963, 0.0312], "text": "アドリブ+"},
            {"kind": "text", "box": [0.3148, 0.426, 0.2667, 0.0302], "text": "パラメータ+9"},
            {"kind": "text", "box": [0.3648, 0.4542, 0.2593, 0.0312], "text": "好調4ターン"},
            {"kind": "text", "box": [0.3704, 0.4865, 0.0593, 0.026], "text": "`"},
            {"kind": "text", "box": [0.4185, 0.4854, 0.1296, 0.025], "text": "集中+2"},
            {"kind": "text", "box": [0.3593, 0.7719, 0.3148, 0.024], "text": "次回以降表示しない"},
            {"kind": "text", "box": [0.187, 0.8104, 0.6278, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"},
            {"kind": "badge", "box": [0.237, 0.45, 0.0222, 0.0115]},
            {"kind": "tile", "box": [0.0778, 0.4042, 0.2, 0.1125], "class": "card", "text": "アドリブ+"},
        ],
    })
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"
    cancel = debit.cancel_control(view, st, step, object())
    assert cancel is not None and cancel.text == "メキャンセル"

    second = replace(view, ts=view.ts + 1.0)
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view.ts - 1.0, 558)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 1.0))
    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        scene=lambda *_: asyncio.sleep(0, result=second),
    )
    reviewed = asyncio.run(debit.continue_review(run, st, view, 32))
    assert st.training_authorization is not None
    rep = asyncio.run(debit.plan(run, reviewed, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(
        reviewed,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
        tuple(rep["planned_tap"]["point"]),
        st,
        CONFIG.data,
    )
    assert dec["decision"] == "allow"

    # Mismatched upgraded card tile must still be rejected.
    wrong = replace(
        view,
        elements=[replace(e, text="スリリング+") if e.kind == "tile" else e for e in view.elements],
    )
    assert debit.verify(wrong, st, step, object()) is None
    assert debit.cancel_control(wrong, st, step, object()) is None


def test_w9_select_badge_confirm_and_wrapped_preview_pass_guard(monkeypatch):
    """W9 SELEC-badge confirm + wrapped 実行後 effect + preview icon/stat glyph pass end-to-end."""
    from gk.agent import produce_guard

    st = p.ProduceState(run_id="sample-otome", idol="葛城リーリヤ【白線】", plan="ロジック")
    st.campaign_origin = "sample-otome"
    st.final_visit_confirmed = False
    st.week = st.midterm_week - 1
    st.deck = ["オトメゴコロ+", "手拍子+"]
    st.p_points = 340
    st.tokubetsu_target_card = "オトメゴコロ+"
    st.tokubetsu_target_option = "好印象+"
    st.tokubetsu_selected_slot = [8, 6]
    st.tokubetsu_pending_cost = 70
    step, = (x for x in p._training_steps("オトメゴコロ+", st) if x["option_label"] == "好印象+")
    st.tokubetsu_pending_variant = step["record"]
    st.history = [
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.84]},
        },
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "SELEC", "point": [0.5, 0.77]},
        },
        {
            "week": st.week,
            "screen": "consult",
            "recommendation": {"best": {"kind": "tap_customize_confirm"}},
            "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
        },
    ]
    assert debit.confirmed_visit(st) is True

    # SELEC confirm after non-特別指導 must still be rejected.
    bad_visit = p.ProduceState.from_dict(st.to_dict())
    bad_visit.history = [
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "consult"},
            "planned_tap": {"label": "相談", "point": [0.5, 0.84]},
        },
        st.history[1],
    ]
    assert debit.confirmed_visit(bad_visit) is False

    view = p._as_view({
        "ts": 320.0,
        "elements": [
            {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70", "state": "secondary"},
            {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
            {"kind": "text", "box": [0.4315, 0.2792, 0.1352, 0.026], "text": "好印象+"},
            {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "70"},
            {"kind": "icon", "box": [0.3685, 0.424, 0.0981, 0.0854], "text": "@"},
            {"kind": "button", "box": [0.0741, 0.6604, 0.4167, 0.075], "text": "340", "state": "secondary"},
            {"kind": "button", "box": [0.4907, 0.6604, 0.1426, 0.075], "text": "→", "state": "secondary"},
            {"kind": "button", "box": [0.6333, 0.6604, 0.2926, 0.075], "text": "270", "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
            {"kind": "text", "box": [0.4574, 0.0531, 0.137, 0.0271], "text": "45/45"},
            {"kind": "text", "box": [0.4074, 0.0927, 0.0333, 0.0167], "text": "P"},
            {"kind": "text", "box": [0.5056, 0.0844, 0.1019, 0.0302], "text": "340"},
            {"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
            {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
            {"kind": "text", "box": [0.2944, 0.4042, 0.2648, 0.025], "text": "オトメゴコロ+"},
            {"kind": "text", "box": [0.3593, 0.4292, 0.1981, 0.025], "text": "やる気消費3"},
            {"kind": "text", "box": [0.3704, 0.4573, 0.0593, 0.025], "text": "の"},
            {"kind": "text", "box": [0.4167, 0.4552, 0.163, 0.0281], "text": "好印象+7"},
            {"kind": "text", "box": [0.413, 0.4854, 0.4315, 0.024], "text": "スキルカード使用数追加+1"},
            {"kind": "text", "box": [0.4185, 0.5125, 0.3722, 0.0271], "text": "好印象が10以上の場合、"},
            {"kind": "text", "box": [0.8648, 0.5125, 0.0481, 0.0271], "text": "好"},
            {"kind": "text", "box": [0.287, 0.5396, 0.1296, 0.0292], "text": "印象+4"},
            {"kind": "text", "box": [0.2926, 0.5698, 0.1426, 0.025], "text": "重複不可"},
            {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
            {"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュ>設定」からいつでも変更できます。"},
            {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "オトメゴコロ"},
            {"kind": "tile", "box": [0.0519, 0.9062, 0.0889, 0.0552], "class": "drink", "text": "ブーストエキス"},
        ],
    })
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    second = replace(view, ts=view.ts + 1.0)
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view.ts - 1.0, 340)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 1.0))
    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        scene=lambda *_: asyncio.sleep(0, result=second),
    )
    reviewed = asyncio.run(debit.continue_review(run, st, view, 16))
    assert st.training_authorization is not None
    rep = asyncio.run(debit.plan(run, reviewed, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(
        reviewed,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
        tuple(rep["planned_tap"]["point"]),
        st,
        CONFIG.data,
    )
    assert dec["decision"] == "allow"

    # Negative guards: wrong wrapped effect digit or wrong balance must still reject.
    bad_effect = replace(
        view,
        elements=[replace(e, text="印象+2") if e.text == "印象+4" else e for e in view.elements],
    )
    assert debit.verify(bad_effect, st, step, object()) is None

    bad_balance = replace(
        view,
        elements=[replace(e, text="280") if e.text == "270" else e for e in view.elements],
    )
    assert debit.verify(bad_balance, st, step, object()) is None


def test_wrapped_option_badge_and_transient_blurred_debit_pass_guard(monkeypatch):
    """2-line wrapped option badge (好印象分パラメー + タ+) and transient *40 HUD blur pass end-to-end."""
    from gk.agent import produce_guard

    st = p.ProduceState(run_id="sample-lovely", idol="葛城リーリヤ【白線】", plan="ロジック")
    st.campaign_origin = "sample-lovely"
    st.final_visit_confirmed = False
    st.week = st.midterm_week - 1
    st.deck = ["ラブリーウインク+", "オトメゴコロ+"]
    st.p_points = 270
    st.tokubetsu_target_card = "ラブリーウインク+"
    st.tokubetsu_target_option = "好印象分パラメータ+"
    st.tokubetsu_selected_slot = [2, 7]
    st.tokubetsu_pending_cost = 40
    step, = (x for x in p._training_steps("ラブリーウインク+", st) if x["option_label"] == "好印象分パラメータ+")
    st.tokubetsu_pending_variant = step["record"]
    st.history = [
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.84]},
        },
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "SELEC", "point": [0.5, 0.77]},
        },
        {
            "week": st.week,
            "screen": "consult",
            "recommendation": {"best": {"kind": "tap_customize_confirm"}},
            "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
        },
    ]

    view = p._as_view({
        "ts": 420.0,
        "elements": [
            {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-40", "state": "secondary"},
            {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
            {"kind": "text", "box": [0.3796, 0.2708, 0.237, 0.025], "text": "好印象分パラメー"},
            {"kind": "text", "box": [0.4685, 0.2885, 0.0648, 0.0229], "text": "タ+"},
            {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "40"},
            {"kind": "button", "box": [0.0741, 0.6604, 0.4185, 0.075], "text": "270", "state": "secondary"},
            {"kind": "button", "box": [0.4926, 0.6604, 0.1389, 0.075], "text": "→", "state": "secondary"},
            {"kind": "button", "box": [0.6315, 0.6604, 0.2944, 0.075], "text": "230", "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
            {"kind": "text", "box": [0.4556, 0.0521, 0.1389, 0.0281], "text": "45/45"},
            {"kind": "text", "box": [0.5056, 0.0844, 0.1019, 0.0312], "text": "270"},
            {"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
            {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
            {"kind": "text", "box": [0.2944, 0.4021, 0.3426, 0.0281], "text": "ラブリーウインク+"},
            {"kind": "text", "box": [0.4148, 0.426, 0.1667, 0.0312], "text": "好印象+5"},
            {"kind": "text", "box": [0.3648, 0.45, 0.063, 0.0365], "text": "に"},
            {"kind": "text", "box": [0.4222, 0.4573, 0.4759, 0.024], "text": "好印象の115%分パラメータ上"},
            {"kind": "text", "box": [0.2926, 0.4854, 0.0444, 0.024], "text": "昇"},
            {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
            {"kind": "text", "box": [0.1852, 0.8094, 0.6296, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"},
            {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "ラブリーウインク"},
            {"kind": "tile", "box": [0.0519, 0.9062, 0.0889, 0.0552], "class": "drink", "text": "ブーストエキス"},
        ],
    })
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    # Blurred top-left HUD debit ('*40 P', '*40') or missing blurred HUD debit
    # is accepted directly when the unblurred modal proves cost, balance, and delta.
    proof = ("tap_customize_confirm", 418.0, 270)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 1.0))
    guard = produce_guard.ProduceGuard()
    blurred_p = replace(
        view,
        ts=419.0,
        elements=[replace(e, text="*40 P") if e.text == "-40" else e for e in view.elements],
    )
    blurred_no_p = replace(
        view,
        ts=420.0,
        elements=[replace(e, text="*40") if e.text == "-40" else e for e in view.elements],
    )
    missing_hud_debit = replace(
        view,
        ts=421.0,
        elements=[e for e in view.elements if e.text != "-40"],
    )
    for first_v, second_v in (
        (blurred_p, blurred_no_p),
        (blurred_no_p, missing_hud_debit),
        (view, replace(view, ts=422.0)),
    ):
        assert debit._incomplete_debit(first_v, st) is False
        assert debit._incomplete_debit(second_v, st) is False
        assert debit.verify(first_v, st, step, object()) is not None
        assert debit.verify(second_v, st, step, object()) is not None
        st.tokubetsu_pending_confirm = proof
        st.training_authorization = None
        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=object()),
            scene=lambda *_, s=second_v: asyncio.sleep(0, result=s),
        )
        reviewed = asyncio.run(debit.continue_review(run, st, first_v, 16))
        assert reviewed is second_v
        assert st.training_authorization is not None
        rep = asyncio.run(p._scout_live_scene(run, reviewed, st, 16, guard))
        assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
        assert rep["planned_tap"]["label"] == "実行する"
        dec = guard.check_training(
            reviewed,
            rep["planned_tap"]["label"],
            rep["planned_tap"]["reason"],
            tuple(rep["planned_tap"]["point"]),
            st,
            CONFIG.data,
        )
        assert dec["decision"] == "allow"

    # Negative guards: wrong signed or blurred debit consumes pending confirm without authorizing.
    for bad_text in ("-80", "-80 P", "*80", "*80 P"):
        wrong_debit = replace(
            view,
            ts=423.0,
            elements=[replace(e, text=bad_text) if e.text == "-40" else e for e in view.elements],
        )
        assert debit._incomplete_debit(wrong_debit, st) is False
        assert debit.verify(wrong_debit, st, step, object()) is None
        st.tokubetsu_pending_confirm = proof
        st.training_authorization = None
        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=object()),
            scene=lambda *_: asyncio.sleep(0, result=replace(wrong_debit, ts=424.0)),
        )
        asyncio.run(debit.continue_review(run, st, wrong_debit, 16))
        assert st.tokubetsu_pending_confirm is None
        assert st.training_authorization is None

    # Negative guards: duplicate debit, modal-placed blurred debit, wrong option/card/balance must reject.
    for mut in (
        lambda els: [*els, replace(els[0], text="*40")],
        lambda els: [replace(e, text="*40", box=(0.0556, 0.25, 0.1, 0.03)) if e.text == "-40" else e for e in els],
        lambda els: [replace(e, text="タ-") if e.text == "タ+" else e for e in els],
        lambda els: [replace(e, text="オトメゴコロ") if e.tile_class == "card" else e for e in els],
        lambda els: [replace(e, text="240") if e.text == "230" else e for e in els],
    ):
        assert debit.verify(replace(view, elements=mut(view.elements)), st, step, object()) is None


def test_adjacent_balance_buttons_without_arrow_pass_guard(monkeypatch):
    """When OCR drops `→`, horizontally adjacent same-row balance buttons pass end-to-end."""
    from gk.agent import produce_guard

    st = p.ProduceState(run_id="sample-tomerarenai", idol="葛城リーリヤ【白線】", plan="ロジック")
    st.campaign_origin = "sample-tomerarenai"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.deck = ["止められない想い+", "オトメゴコロ+"]
    st.p_points = 270
    st.tokubetsu_target_card = "止められない想い+"
    st.tokubetsu_target_option = "好印象+"
    st.tokubetsu_selected_slot = [8, 6]
    st.tokubetsu_pending_cost = 70
    step, = (x for x in p._training_steps("止められない想い+", st) if x["option_label"] == "好印象+")
    st.tokubetsu_pending_variant = step["record"]

    view = p._as_view({
        "ts": 520.0,
        "elements": [
            {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70 P", "state": "secondary"},
            {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
            {"kind": "text", "box": [0.4093, 0.3198, 0.0333, 0.0187], "text": "P"},
            {"kind": "text", "box": [0.4315, 0.2792, 0.1352, 0.026], "text": "好印象+"},
            {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "70"},
            {"kind": "button", "box": [0.0741, 0.6604, 0.4852, 0.075], "text": "270", "state": "secondary"},
            {"kind": "button", "box": [0.5593, 0.6604, 0.3667, 0.075], "text": "200", "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
            {"kind": "text", "box": [0.45, 0.051, 0.1463, 0.0302], "text": "36/45"},
            {"kind": "text", "box": [0.5056, 0.0844, 0.1019, 0.0312], "text": "270"},
            {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
            {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
            {"kind": "text", "box": [0.2907, 0.4021, 0.3463, 0.0271], "text": "止められない想い+"},
            {"kind": "text", "box": [0.3574, 0.4271, 0.1685, 0.0292], "text": "体力消費4"},
            {"kind": "text", "box": [0.3648, 0.4531, 0.2185, 0.0312], "text": "やる気+4"},
            {"kind": "text", "box": [0.4185, 0.4854, 0.1611, 0.025], "text": "好印象+8"},
            {"kind": "text", "box": [0.363, 0.5115, 0.4815, 0.0281], "text": "スキルカード使用数追加+1"},
            {"kind": "text", "box": [0.2944, 0.5417, 0.3685, 0.024], "text": "重複不可レッスン中1回"},
            {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
            {"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"},
            {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "止められない想い"},
        ],
    })
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    assert debit._incomplete_debit(view, st) is False
    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    second = replace(view, ts=view.ts + 1.0)
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view.ts - 1.0, 270)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 1.0))
    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        scene=lambda *_: asyncio.sleep(0, result=second),
    )
    reviewed = asyncio.run(debit.continue_review(run, st, view, 16))
    assert st.training_authorization is not None
    rep = asyncio.run(debit.plan(run, reviewed, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(
        reviewed,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
        tuple(rep["planned_tap"]["point"]),
        st,
        CONFIG.data,
    )
    assert dec["decision"] == "allow"

    # Negative guards: wrong balance, wrong cost, reversed order (200 left of 270),
    # missing from/to, non-adjacent gap, or misaligned y must reject.
    for mut in (
        lambda els: [replace(e, text="210") if e.kind == "button" and e.text == "200" else e for e in els],
        lambda els: [replace(e, text="280") if e.kind == "button" and e.text == "270" else e for e in els],
        lambda els: [replace(e, text="60") if e.kind == "text" and e.text == "70" else e for e in els],
        lambda els: [
            replace(e, text="200") if e.kind == "button" and e.text == "270"
            else (replace(e, text="270") if e.kind == "button" and e.text == "200" else e)
            for e in els
        ],
        lambda els: [e for e in els if not (e.kind == "button" and e.text == "270")],
        lambda els: [e for e in els if not (e.kind == "button" and e.text == "200")],
        lambda els: [
            replace(e, box=(0.6333, 0.6604, 0.2926, 0.075)) if e.kind == "button" and e.text == "200" else e
            for e in els
        ],
        lambda els: [
            replace(e, box=(0.5593, 0.6904, 0.3667, 0.075)) if e.kind == "button" and e.text == "200" else e
            for e in els
        ],
    ):
        assert debit.verify(replace(view, elements=mut(view.elements)), st, step, object()) is None

    # Non-adjacent or missing balance button without `→` is still treated as incomplete.
    gapped = replace(
        view,
        elements=[
            replace(e, box=(0.6333, 0.6604, 0.2926, 0.075)) if e.kind == "button" and e.text == "200" else e
            for e in view.elements
        ],
    )
    assert debit._incomplete_debit(gapped, st) is True
    missing_to = replace(view, elements=[e for e in view.elements if not (e.kind == "button" and e.text == "200")])
    assert debit._incomplete_debit(missing_to, st) is True


def test_superseded_training_choice_cancels_safely_on_resume(payment, monkeypatch):
    """When re-ranking on resume finds a different leading option, prelog cancels safely via ×キャンセル."""
    from gk.agent import produce_guard

    st, view = payment
    step = debit.quoted_step(st)
    second = replace(view, ts=view.ts + 1.0)
    other = next(s for s in p._training_steps(st.tokubetsu_target_card, st) if s["record"] != step["record"])
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (other, 2.0))

    with pytest.raises(debit.SupersededTrainingChoiceError, match="training choice no longer leads"):
        debit.authorize(st, view, second, object(), 16, first_frame=object())
    assert st.training_authorization is None
    assert st.training_cancel_authorization is None

    c1 = debit.cancel_control(view, st, step, object())
    c2 = debit.cancel_control(second, st, step, object())
    assert c1 is not None and c2 is not None and c1.centre == c2.centre

    st.training_cancel_authorization = (second.ts, c2.centre)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()))
    rep = asyncio.run(debit.plan(run, second, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "cancel_superseded_training"
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == c2.text and tap["allow_cancel"] is True
    assert st.training_cancel_authorization is None
    assert st.training_execution is None

    guard = produce_guard.ProduceGuard()
    assert guard.check_tap(second, tap["label"], tap["reason"], allow_cancel=tap["allow_cancel"])["decision"] == "allow"

    # Single-use: a second plan() without fresh authorization must wait.
    rep2 = asyncio.run(debit.plan(run, second, st, {"parsed": {}}))
    assert rep2["planned_tap"] is None

    # Stale timestamp or shifted cancel button must not tap.
    st.training_cancel_authorization = (second.ts - 1.0, c2.centre)
    assert asyncio.run(debit.plan(run, second, st, {"parsed": {}}))["planned_tap"] is None
    st.training_cancel_authorization = (second.ts, (c2.centre[0] + 0.05, c2.centre[1]))
    assert asyncio.run(debit.plan(run, second, st, {"parsed": {}}))["planned_tap"] is None


def test_masterdata_fuzz_sense_logic_anomaly_and_negative_safety(monkeypatch):
    """Fuzz Sense, Logic, and Anomaly cards from masterdata under OCR perturbations + safety negatives."""
    from gk.agent import produce_guard
    from gk.exam import customs

    cat = customs.master_customs()
    if len(cat) < 50:
        pytest.skip("full master/customs.json not present")

    # Parity check: cards with duplicate option labels (e.g. 切磋琢磨+ 成長追加) are rejected by provable_option.
    dup_cards = [
        (k, e)
        for k, e in sorted(cat.items())
        if k.endswith("+")
        and e.get("upgrade") == 1
        and any(
            sum(1 for o2 in (e.get("options") or ()) if o2.get("label") == o.get("label")) > 1
            for o in (e.get("options") or ())
        )
    ]
    assert dup_cards, "expected duplicate-option-label cards in masterdata"
    for _name, entry in dup_cards:
        opts = entry["options"]
        prev = [0] * len(opts)
        for oi, opt in enumerate(opts):
            if sum(1 for o2 in opts if o2.get("label") == opt.get("label")) > 1:
                nxt = list(prev)
                nxt[oi] = 1
                assert debit.provable_option(entry, prev, nxt) is False

    # Representative Sense, Logic, and Anomaly cards covering wrapped options, wrapped effects,
    # blurred/missing HUD debit, arrow-less balance buttons, upgraded tile labels, and icons/pictograms.
    targets = [
        # Sense
        ("ハイタッチ+", "パラメータ+"),
        ("楽観的+", "パラメータ追加"),
        ("アドリブ+", "集中追加"),
        ("静かな意志+", "好調+"),
        # Logic
        ("ラブリーウインク+", "好印象分パラメータ+"),
        ("オトメゴコロ+", "好印象+"),
        ("止められない想い+", "好印象+"),
        ("トキメキ+", "好印象+"),
        # Anomaly
        ("一歩+", "成長追加"),
        ("一心不乱+", "温存+"),
        ("一番高い星+", "成長変更"),
        ("せーのでぱくっ！+", "全力値+"),
    ]

    def _split(s: str, parts: int, min_len: int) -> list[str]:
        if parts <= 1 or len(s) < min_len:
            return [s]
        out = []
        start = 0
        for i in range(parts):
            end = len(s) if i + 1 == parts else ((i + 1) * len(s)) // parts
            chunk = s[start:end]
            if not chunk or chunk.isdigit():
                return [s]
            out.append(chunk)
            start = end
        return out

    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    guard = produce_guard.ProduceGuard()
    st = p.ProduceState(run_id="fuzz-py", idol="葛城リーリヤ【白線】", plan="ロジック")
    st.campaign_origin = "fuzz-py"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.tokubetsu_selected_slot = [1, 1]

    checked = 0
    for idx, (card_name, opt_label) in enumerate(targets):
        entry = cat.get(customs.fold(card_name))
        if not entry:
            continue
        opts = entry["options"]
        oi = next((i for i, o in enumerate(opts) if o["label"] == opt_label), None)
        if oi is None:
            continue
        prev = [0] * len(opts)
        nxt = list(prev)
        nxt[oi] = 1
        assert debit.provable_option(entry, prev, nxt) is True
        var = next(v for v in entry["variants"] if list(v["picks"]) == nxt)
        cost = opts[oi]["points"][0]
        balance = cost + 200
        st.deck = [card_name]
        st.p_points = balance
        step = next(s for s in p._training_steps(card_name, st) if s["next_picks"] == nxt)
        st.tokubetsu_target_card = card_name
        st.tokubetsu_target_option = opt_label
        st.tokubetsu_pending_cost = step["cost"]
        st.tokubetsu_pending_variant = step["record"]

        base = card_name.removesuffix("+")
        hud_mode = idx % 4
        drop_arrow = idx % 3 == 0
        upgraded_tile = idx % 2 == 0
        add_icon = idx % 2 == 1
        add_pictogram = idx % 3 == 1
        wrap_opt = (2, 3, 1)[idx % 3]
        wrap_eff = (3, 2, 1)[idx % 3]

        els = []
        if hud_mode == 0:
            els.append({"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": f"-{cost} P", "state": "secondary"})
        elif hud_mode == 1:
            els.append({"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": f"*{cost}", "state": "secondary"})
        elif hud_mode == 2:
            els.append({"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": f"*{cost} P", "state": "secondary"})
        els.append({"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"})
        els.append({"kind": "text", "box": [0.4556, 0.0521, 0.1389, 0.0281], "text": "45/45"})
        els.append({"kind": "text", "box": [0.5056, 0.0844, 0.1019, 0.0312], "text": str(balance)})
        els.append({"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"})

        opt_frags = _split(opt_label, wrap_opt, wrap_opt * 2)
        for fi, frag in enumerate(opt_frags):
            els.append({"kind": "text", "box": [0.38, 0.252 + fi * 0.018, 0.24, 0.016], "text": frag})
        els.append({"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": str(cost)})
        els.append({"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"})
        els.append({"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": card_name if upgraded_tile else base})
        els.append({"kind": "text", "box": [0.2944, 0.4021, 0.34, 0.024], "text": card_name})
        if add_icon:
            els.append({"kind": "icon", "box": [0.3685, 0.424, 0.0981, 0.0854], "text": "@"})

        line_chunks = [_split(l, wrap_eff, 15 if wrap_eff == 3 else 10) for l in var["lines"]]
        total_rows = sum(len(c) for c in line_chunks)
        step_y = min(0.022, 0.19 / max(total_rows, 1))
        line_h = step_y * 0.82
        y = 0.432
        for li, chunks in enumerate(line_chunks):
            for ci, chunk in enumerate(chunks):
                if add_pictogram and li == 0 and ci == 0 and len(chunks) == 1:
                    els.append({"kind": "text", "box": [0.360, y, 0.045, line_h], "text": "の"})
                    x0 = 0.415
                else:
                    x0 = 0.360 if ci == 0 else 0.295
                els.append({"kind": "text", "box": [x0, y, 0.48, line_h], "text": chunk})
                y += step_y

        flags = [f for f in entry.get("flags", ()) if f in var.get("flags", ())]
        if "unique" in flags:
            els.append({"kind": "text", "box": [0.2944, y + 0.002, 0.14, 0.016], "text": "重複不可"})
        if "once" in flags:
            els.append({"kind": "text", "box": [0.45, y + 0.002, 0.21, 0.016], "text": "レッスン中1回"})

        row_y = 0.6604
        if drop_arrow:
            els.append({"kind": "button", "box": [0.0741, row_y, 0.4852, 0.075], "text": str(balance), "state": "secondary"})
            els.append({"kind": "button", "box": [0.5593, row_y, 0.3667, 0.075], "text": str(balance - cost), "state": "secondary"})
        else:
            els.append({"kind": "button", "box": [0.0741, row_y, 0.4148, 0.075], "text": str(balance), "state": "secondary"})
            els.append({"kind": "button", "box": [0.4889, row_y, 0.1463, 0.075], "text": "→", "state": "secondary"})
            els.append({"kind": "button", "box": [0.6352, row_y, 0.2926, 0.075], "text": str(balance - cost), "state": "secondary"})
        els.append({"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"})
        els.append({"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"})
        els.append({"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"})
        els.append({"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"})

        view = p._as_view({"ts": 100.0 + idx, "elements": els})
        btn = debit.verify(view, st, step, object())
        assert btn is not None and btn.text == "実行する", f"verify failed on {card_name} / {opt_label}"

        levels = ",".join(map(str, nxt))
        reason = f"confirm verified training at {cost}P {card_name} {opt_label} {levels}"
        st.training_execution = (view.ts, btn.centre, reason)
        dec = guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)
        assert dec["decision"] == "allow", f"guard denied {card_name} / {opt_label}"

        # Negative safety checks: wrong cost, wrong balance, wrong card, wrong effect, extra debit.
        first_chunk = line_chunks[0][0]
        for mut in (
            lambda v_els: [replace(e, text=str(cost + 10)) if e.kind == "text" and e.text == str(cost) else e for e in v_els],
            lambda v_els: [replace(e, text=str(balance - cost + 10)) if e.kind == "button" and e.text == str(balance - cost) else e for e in v_els],
            lambda v_els: [replace(e, text="存在しないカード") if e.tile_class == "card" else e for e in v_els],
            lambda v_els: [replace(e, text=first_chunk + "9") if e.kind == "text" and e.text == first_chunk else e for e in v_els],
            lambda v_els: [*v_els, p.El("text", (0.20, 0.05, 0.08, 0.02), "-99")],
        ):
            bad_v = replace(view, elements=mut(view.elements))
            assert debit.verify(bad_v, st, step, object()) is None
        checked += 1

    assert checked >= 10


def test_wait_produce_screen_timeout_and_birthday_commu_recovery(tmp_path):
    """WAIT_PRODUCE_SCREEN_TIMEOUT_S is 25s and post-produce birthday commu recovers cleanly to Home."""
    from gk.agent import produce_guard
    from gk.agent.actions import Failed
    from gk.agent.scene import El, View

    assert p.WAIT_PRODUCE_SCREEN_TIMEOUT_S == 25.0

    class _Run:
        def __init__(self, views):
            self.views = list(views)
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            assert timeout == p.WAIT_PRODUCE_SCREEN_TIMEOUT_S
            return self.views.pop(0)

        async def tap(self, el, reason="", point=None):
            self.taps.append((el.text, reason))
            self.tapped_at += 1.0

        async def step(self, text):
            self.steps.append(text)

        async def home(self):
            raise Failed("no way home from 「篠澤広篠澤広誕生」")

    guard = produce_guard.ProduceGuard()
    st = p.ProduceState(run_id="bday", idol="葛城リーリヤ【白線】", plan="ロジック")
    exc = Failed("no way home from 「篠澤広篠澤広誕生」")

    # 1. Birthday commu with SKIP -> skip confirm modal -> verified plain Home.
    commu_view = View([
        El("text", (0.20, 0.45, 0.60, 0.04), "篠澤広誕生日"),
        El("button", (0.82, 0.04, 0.14, 0.04), "SKIP", "dim"),
    ], ts=10.0)
    skip_modal = View([
        El("dialog", (0.10, 0.30, 0.80, 0.40), "コミュスキップ確認"),
        El("button", (0.55, 0.62, 0.30, 0.05), "スキップ", "primary"),
        El("button", (0.15, 0.62, 0.30, 0.05), "キャンセル", "secondary"),
    ], ts=11.0)
    home_view = View([
        El("button", (0.10, 0.88, 0.15, 0.08), "ホーム", "primary"),
        El("button", (0.05, 0.72, 0.16, 0.05), "ミッション", "secondary"),
        El("button", (0.60, 0.78, 0.32, 0.08), "プロデュース", "primary"),
        El("text", (0.05, 0.90, 0.15, 0.04), "コミュ"),
        El("text", (0.25, 0.90, 0.15, 0.04), "アイドル"),
        El("text", (0.45, 0.90, 0.15, 0.04), "コンテスト"),
        El("text", (0.65, 0.90, 0.15, 0.04), "ガシャ"),
    ], ts=12.0)

    run = _Run([commu_view, skip_modal, home_view])
    outcome = asyncio.run(
        p._recover_post_produce_commu_to_home(
            run, guard=guard, state=st, data_dir=tmp_path, step_idx=99, exc=exc,
        )
    )
    assert outcome["memory_generated"] is True
    assert [t[0] for t in run.taps] == ["SKIP", "スキップ"]

    # 2. Dangerous/spend screen during recovery must NEVER tap and must re-raise.
    danger_view = View([
        El("text", (0.20, 0.35, 0.60, 0.04), "有償ジュエル購入"),
        El("button", (0.82, 0.04, 0.14, 0.04), "SKIP", "primary"),
    ], ts=20.0)
    run_bad = _Run([danger_view])
    with pytest.raises(Failed, match="no way home"):
        asyncio.run(
            p._recover_post_produce_commu_to_home(
                run_bad, guard=guard, state=st, data_dir=tmp_path, step_idx=99, exc=exc,
            )
        )
    assert run_bad.taps == []


def test_w9_confirm_modal_inline_stat_pictogram_box_passes_and_mutations_block(monkeypatch):
    """Exact W9 本番前夜+ confirm modal with padded inline '?' stat-icon box passes; tampered modals stay blocked."""
    from gk.agent import produce_guard, training
    from gk.config import CONFIG

    monkeypatch.setattr(training, "tile_evidence", lambda frame, tile: (True, False))

    elements = [
        {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-40", "state": "secondary"},
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "text", "box": [0.4315, 0.2792, 0.1352, 0.026], "text": "好印象+"},
        {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "40"},
        {"kind": "button", "box": [0.0741, 0.6604, 0.4926, 0.075], "text": "120", "state": "secondary"},
        {"kind": "button", "box": [0.5667, 0.6604, 0.3593, 0.075], "text": "80", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.4593, 0.0531, 0.1352, 0.0271], "text": "45/45"},
        {"kind": "text", "box": [0.413, 0.0948, 0.0241, 0.0125], "text": "P"},
        {"kind": "text", "box": [0.5074, 0.0844, 0.1, 0.0312], "text": "120"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2926, 0.4021, 0.1926, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2926, 0.4281, 0.4093, 0.0271], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.4148, 0.4552, 0.1667, 0.0281], "text": "好印象+6"},
        {"kind": "text", "box": [0.3556, 0.474, 0.0815, 0.0448], "text": "?"},
        {"kind": "text", "box": [0.4185, 0.4854, 0.163, 0.025], "text": "やる気+4"},
        {"kind": "text", "box": [0.2944, 0.5115, 0.2278, 0.0271], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.1852, 0.8094, 0.6296, 0.025], "text": "「メ二ュ>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
        {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "text": "本番前夜", "class": "card", "state": ""},
    ]
    view = p._as_view({"ts": 1797808255.044, "elements": elements})
    st = p.ProduceState(
        run_id="w9-confirm-pictogram",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=120,
        deck=["本番前夜+"],
    )
    st.campaign_origin = "w9-confirm-pictogram"
    st.tokubetsu_target_card = "本番前夜+"
    st.tokubetsu_selected_slot = [1, 1]
    st.history.append({
        "week": 9,
        "screen": "week_schedule",
        "recommendation": {"kind": "special_guidance"},
        "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
    })
    step = next(s for s in p._training_steps("本番前夜+", st) if s["option_label"] == "好印象+")
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    reason = "confirm verified training at 40P 本番前夜+ 好印象+ 0,0,1"
    guard = produce_guard.ProduceGuard()
    st.training_execution = (view.ts, btn.centre, reason)
    dec = guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # Negative safety checks: wrong debit, wrong after-balance, wrong card, wrong effect,
    # and non-training modal header must be rejected by BOTH verify and guard.check_training.
    mutations = [
        ("wrong_debit", lambda els: [replace(e, text="50") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_after_balance", lambda els: [replace(e, text="90") if e.kind == "button" and e.text == "80" else e for e in els]),
        ("wrong_card", lambda els: [replace(e, text="ひと呼吸+") if e.kind == "text" and e.text == "本番前夜+" else e for e in els]),
        ("wrong_effect", lambda els: [replace(e, text="好印象+5") if e.kind == "text" and e.text == "好印象+6" else e for e in els]),
        ("wrong_modal_header", lambda els: [replace(e, text="確認") if e.kind == "button" and e.text == "カスタマイズ実行確認" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view, elements=mut(view.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)

    # Standalone or oversized '?' must NOT be treated as an inline stat pictogram and must stay blocked by the guard.
    for label_mut, mut in (
        ("standalone_question", lambda els: [replace(e, box=(0.3556, 0.545, 0.0815, 0.0448)) if e.text == "?" else e for e in els]),
        ("oversized_question", lambda els: [replace(e, box=(0.315, 0.474, 0.11, 0.0448)) if e.text == "?" else e for e in els]),
    ):
        bad_view = replace(view, elements=mut(view.elements))
        tile = next(e for e in bad_view.all("tile") if e.tile_class == "card")
        q_el = next(e for e in bad_view.elements if e.text == "?")
        assert not training.is_stat_pictogram(q_el, bad_view.elements, tile), f"is_stat_pictogram allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)


def test_w9_lv2_merged_option_pill_and_blocker_scene_verify_and_block_mutations(monkeypatch):
    """W9 本番前夜+ 好印象+ Lv2 (70P, 80->10) passes with merged option+cost pill and blocker scene; mutations stay blocked."""
    from gk.agent import produce_guard, training
    from gk.config import CONFIG

    monkeypatch.setattr(training, "tile_evidence", lambda frame, tile: (True, False))

    # First frame (scene-008): perception merged the primary option pill and 70P cost into one button.
    merged_elements = [
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "button", "box": [0.363, 0.2677, 0.2741, 0.0708], "text": "好印象+ 70", "state": "primary"},
        {"kind": "button", "box": [0.0741, 0.6615, 0.4852, 0.075], "text": "80", "state": "secondary"},
        {"kind": "button", "box": [0.5593, 0.6615, 0.3667, 0.075], "text": "10", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.4741, 0.0573, 0.1167, 0.0208], "text": "45/45"},
        {"kind": "text", "box": [0.5407, 0.0865, 0.063, 0.025], "text": "80"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2926, 0.4021, 0.1926, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2926, 0.4281, 0.4093, 0.0271], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.4167, 0.4573, 0.163, 0.025], "text": "好印象+9"},
        {"kind": "text", "box": [0.4185, 0.4854, 0.1611, 0.025], "text": "やる気+4"},
        {"kind": "text", "box": [0.2944, 0.5115, 0.2278, 0.0271], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.3593, 0.7719, 0.313, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.1889, 0.8104, 0.6241, 0.0229], "text": "「メニュー>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
        {"kind": "tile", "box": [0.0778, 0.4042, 0.2, 0.1125], "text": "本番前夜", "class": "card", "state": ""},
    ]
    # Second / paused frame (blocker_w9_lv2_scene.json): split option text + cost text + inline '?' pictogram.
    blocker_elements = [
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "text", "box": [0.4315, 0.2781, 0.1352, 0.026], "text": "好印象+"},
        {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "70"},
        {"kind": "button", "box": [0.0741, 0.6604, 0.4852, 0.075], "text": "80", "state": "secondary"},
        {"kind": "button", "box": [0.5593, 0.6604, 0.3667, 0.075], "text": "10", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.4667, 0.0542, 0.1241, 0.025], "text": "45/45"},
        {"kind": "text", "box": [0.5389, 0.0865, 0.0648, 0.025], "text": "80"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0741, 0.3573, 0.1222, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2926, 0.4021, 0.1926, 0.0281], "text": "本番前夜+"},
        {"kind": "text", "box": [0.2926, 0.4281, 0.4093, 0.0271], "text": "レッスン開始時手札に入る"},
        {"kind": "text", "box": [0.4148, 0.4552, 0.1667, 0.0281], "text": "好印象+9"},
        {"kind": "text", "box": [0.3556, 0.474, 0.0815, 0.0448], "text": "?"},
        {"kind": "text", "box": [0.4185, 0.4854, 0.163, 0.025], "text": "やる気+4"},
        {"kind": "text", "box": [0.2944, 0.5115, 0.2278, 0.0271], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.1852, 0.8083, 0.6296, 0.026], "text": "「メニュー>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
        {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "text": "本番前夜", "class": "card", "state": ""},
    ]

    first = p._as_view({"ts": 1797809289.005521, "elements": merged_elements})
    later = p._as_view({"ts": 1797809326.3545928, "elements": blocker_elements})

    lv1_variant = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+6"}],
        "source": "master",
        "picks": ["好印象+ Lv1"],
        "pick_counts": [0, 0, 1],
    }
    lv2_variant = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+9"}],
        "source": "master",
        "picks": ["好印象+ Lv2"],
        "pick_counts": [0, 0, 2],
    }
    st = p.ProduceState(
        run_id="w9-lv2-merged-pill",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=80,
        deck=["本番前夜+"],
        custom_cards={"本番前夜+": lv1_variant},
        custom_card_slots={"本番前夜+": [6, 7]},
        custom_receipts={"本番前夜+": {"variant": lv1_variant, "slot": [6, 7], "copies": 1}},
        tokubetsu_customize_count=2,
    )
    st.campaign_origin = "w9-lv2-merged-pill"
    st.tokubetsu_target_card = "本番前夜+"
    st.tokubetsu_selected_slot = [6, 7]
    st.history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
        },
        {
            "week": 9,
            "screen": "consult",
            "p_points": 120,
            "recommendation": {"best": {
                "kind": "confirm_customize", "target": "本番前夜+", "option": "好印象+",
                "variant": lv1_variant, "cost": 40,
            }},
            "planned_tap": {"label": "実行する", "point": [0.6972, 0.90625]},
        },
        {
            "week": 9,
            "screen": "consult",
            "p_points": 80,
            "recommendation": {"best": {
                "kind": "ack_custom_receipt", "target": "本番前夜+", "cost": 40, "balance": 80,
            }},
            "planned_tap": {"label": "本番前夜+をカスタマイズしました", "point": [0.45465, 0.7724]},
        },
        {
            "week": 9,
            "screen": "consult",
            "p_points": 80,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm", "target": "本番前夜+", "option": "好印象+",
                "variant": lv2_variant, "cost": 70, "automatic_preview": True,
            }},
            "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
        },
    ]

    step = next(s for s in p._training_steps("本番前夜+", st) if s["option_label"] == "好印象+")
    assert step["cost"] == 70 and step["record"] == lv2_variant
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    btn_first = debit.verify(first, st, step, object())
    btn_later = debit.verify(later, st, step, object())
    assert btn_first is not None and btn_first.text == "実行する"
    assert btn_later is not None and btn_later.text == "実行する"

    monkeypatch.setattr(p, "_rank_training", lambda *args, **kwargs: [step])
    debit.authorize(st, first, later, object(), 16, first_frame=object())
    assert st.training_authorization == (later.ts, btn_later.centre)

    reason = "confirm verified training at 70P 本番前夜+ 好印象+ 0,0,2"
    guard = produce_guard.ProduceGuard()
    for view, btn in ((first, btn_first), (later, btn_later)):
        st.training_execution = (view.ts, btn.centre, reason)
        dec = guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)
        assert dec["decision"] == "allow"

    # Negative checks on merged pill frame: wrong debit, wrong after-balance, wrong option,
    # stale Lv1 effect, wrong card, trailing garbage digits, and zero cost must all be rejected.
    merged_mutations = [
        ("wrong_debit", lambda els: [replace(e, text="好印象+ 50") if e.text == "好印象+ 70" else e for e in els]),
        ("wrong_after_balance", lambda els: [replace(e, text="20") if e.kind == "button" and e.text == "10" else e for e in els]),
        ("wrong_option", lambda els: [replace(e, text="やる気+ 70") if e.text == "好印象+ 70" else e for e in els]),
        ("stale_lv1_effect", lambda els: [replace(e, text="好印象+6") if e.kind == "text" and e.text == "好印象+9" else e for e in els]),
        ("wrong_card", lambda els: [replace(e, text="ひと呼吸+") if e.kind == "text" and e.text == "本番前夜+" else e for e in els]),
        ("extra_digits", lambda els: [replace(e, text="好印象+ 70 90") if e.text == "好印象+ 70" else e for e in els]),
        ("zero_cost", lambda els: [replace(e, text="好印象+ 0") if e.text == "好印象+ 70" else e for e in els]),
    ]
    for label_mut, mut in merged_mutations:
        bad_view = replace(first, elements=mut(first.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn_first.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn_first.text, reason, btn_first.centre, st, CONFIG.data)

    # Negative checks on blocker_w9_lv2_scene.json: wrong debit, stale Lv1 effect, wrong after-balance.
    blocker_mutations = [
        ("wrong_debit", lambda els: [replace(e, text="40") if e.kind == "text" and e.text == "70" else e for e in els]),
        ("stale_lv1_effect", lambda els: [replace(e, text="好印象+6") if e.kind == "text" and e.text == "好印象+9" else e for e in els]),
        ("wrong_after_balance", lambda els: [replace(e, text="40") if e.kind == "button" and e.text == "10" else e for e in els]),
    ]
    for label_mut, mut in blocker_mutations:
        bad_view = replace(later, elements=mut(later.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn_later.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn_later.text, reason, btn_later.centre, st, CONFIG.data)

    # Stale Lv1 receipt mismatch (receipted pick_counts does not match custom_cards) must fail guard.
    st_stale = replace(
        st,
        custom_receipts={"本番前夜+": {"variant": lv2_variant, "slot": [6, 7], "copies": 1}},
    )
    st_stale.training_execution = (later.ts, btn_later.centre, reason)
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(later, btn_later.text, reason, btn_later.centre, st_stale, CONFIG.data)


def test_w17_kirameki_wrapped_option_confusable_and_mutations_block(monkeypatch):
    """Exact W17 キラメキ+ 好印象分パラメータ+ (40P, 290->250) with wrapped '好印象分パラメー'+'夕+' passes; mutations stay blocked."""
    from gk.agent import produce_guard, training
    from gk.config import CONFIG

    monkeypatch.setattr(training, "tile_evidence", lambda frame, tile: (True, False))

    elements = [
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "text", "box": [0.3796, 0.2708, 0.237, 0.025], "text": "好印象分パラメー"},
        {"kind": "text", "box": [0.4685, 0.2885, 0.0648, 0.0229], "text": "夕+"},
        {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "40"},
        {"kind": "button", "box": [0.0741, 0.6604, 0.4148, 0.075], "text": "290", "state": "secondary"},
        {"kind": "button", "box": [0.4889, 0.6604, 0.1444, 0.075], "text": "→", "state": "secondary"},
        {"kind": "button", "box": [0.6333, 0.6604, 0.2926, 0.075], "text": "250", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.463, 0.0531, 0.1296, 0.0271], "text": "25/45"},
        {"kind": "text", "box": [0.5056, 0.0844, 0.1019, 0.0302], "text": "290"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2907, 0.4021, 0.1944, 0.0281], "text": "キラメキ+"},
        {"kind": "text", "box": [0.2259, 0.4125, 0.0315, 0.0208], "text": "5"},
        {"kind": "text", "box": [0.3667, 0.424, 0.1833, 0.0344], "text": "元気+5"},
        {"kind": "text", "box": [0.3241, 0.4604, 0.0315, 0.0187], "text": "↓"},
        {"kind": "text", "box": [0.4204, 0.4573, 0.4778, 0.024], "text": "好印象の285%分パラメータ上"},
        {"kind": "text", "box": [0.2907, 0.4844, 0.0481, 0.0271], "text": "昇"},
        {"kind": "text", "box": [0.4204, 0.5125, 0.3315, 0.0281], "text": "消費体力增加2ターン"},
        {"kind": "text", "box": [0.4185, 0.5417, 0.1611, 0.025], "text": "好印象+2"},
        {"kind": "text", "box": [0.2963, 0.5719, 0.3667, 0.0208], "text": "重複不可レッスン中1回"},
        {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.1852, 0.8094, 0.6296, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
        {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "text": "キラメキ", "class": "card", "state": ""},
    ]
    view = p._as_view({"ts": 1797814133.3496044, "elements": elements})
    prior_variant = {
        "effects": [{"kind": "add", "to": "好印象+2", "after": "消費体力増加2ターン"}],
        "source": "master",
        "picks": ["好印象追加"],
        "pick_counts": [0, 1, 0],
    }
    st = p.ProduceState(
        run_id="w17-kirameki-wrapped-opt",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        total_weeks=18,
        p_points=290,
        deck=["キラメキ+"],
        custom_cards={"キラメキ+": prior_variant},
        custom_card_slots={"キラメキ+": [8, 7]},
        custom_receipts={"キラメキ+": {"variant": prior_variant, "slot": [8, 7], "copies": 1}},
        tokubetsu_customize_count=1,
        final_visit_confirmed=True,
    )
    st.campaign_origin = "w17-kirameki-wrapped-opt"
    st.tokubetsu_target_card = "キラメキ+"
    st.tokubetsu_selected_slot = [8, 7]

    step = next(s for s in p._training_steps("キラメキ+", st) if s["option_label"] == "好印象分パラメータ+")
    assert step["cost"] == 40 and step["record"]["pick_counts"] == [0, 1, 1]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    reason = "confirm verified training at 40P キラメキ+ 好印象分パラメータ+ 0,1,1"
    guard = produce_guard.ProduceGuard()
    st.training_execution = (view.ts, btn.centre, reason)
    dec = guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # Negative checks: wrong debit, wrong after-balance, wrong option, and wrong effect must all be rejected.
    mutations = [
        ("wrong_debit", lambda els: [replace(e, text="70") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_after_balance", lambda els: [replace(e, text="220") if e.kind == "button" and e.text == "250" else e for e in els]),
        ("wrong_option", lambda els: [replace(e, text="元気") if e.text == "好印象分パラメー" else (replace(e, text="+") if e.text == "夕+" else e) for e in els]),
        ("wrong_option_sign", lambda els: [replace(e, text="夕-") if e.text == "夕+" else e for e in els]),
        ("wrong_effect", lambda els: [replace(e, text="好印象の250%分パラメータ上") if e.text == "好印象の285%分パラメータ上" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view, elements=mut(view.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)


def test_w9_otomegokoro_missing_hud_balance_and_digit_pictogram_receipt(monkeypatch):
    """Live regression (20261221-201058 W9 特別指導): blurred HUD balance `75` dropped by OCR,
    `75 -> 5` split into two adjacent buttons without `→`, wrapped effect line (`好印象が10以上の場合、` + `好` + `印象+4`),
    and inline stat diamond OCR'd as `'6'` left of the wrapped effect line."""
    import asyncio
    from dataclasses import replace
    from gk.agent import produce_guard, training, training_debit as debit
    from gk.config import CONFIG

    monkeypatch.setattr(training, "tile_evidence", lambda frame, tile: (True, False))

    elements = [
        {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70", "state": "secondary"},
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "text", "box": [0.4315, 0.2792, 0.1352, 0.026], "text": "好印象+"},
        {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "70"},
        {"kind": "icon", "box": [0.3685, 0.424, 0.0981, 0.0854], "text": "@"},
        {"kind": "button", "box": [0.0741, 0.6604, 0.4963, 0.075], "text": "75", "state": "secondary"},
        {"kind": "button", "box": [0.5704, 0.6604, 0.3556, 0.075], "text": "5", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.45, 0.051, 0.1463, 0.0302], "text": "32/36"},
        {"kind": "text", "box": [0.413, 0.0948, 0.0241, 0.0135], "text": "P"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2944, 0.4042, 0.2648, 0.025], "text": "オトメゴコロ+"},
        {"kind": "text", "box": [0.3593, 0.4292, 0.1981, 0.025], "text": "やる気消費3"},
        {"kind": "text", "box": [0.3704, 0.4573, 0.0593, 0.025], "text": "の"},
        {"kind": "text", "box": [0.4167, 0.4552, 0.163, 0.0281], "text": "好印象+7"},
        {"kind": "text", "box": [0.4148, 0.4875, 0.4278, 0.0208], "text": "スキルカード使用数追加+1"},
        {"kind": "text", "box": [0.3593, 0.499, 0.0759, 0.0469], "text": "6"},
        {"kind": "text", "box": [0.4185, 0.5125, 0.3722, 0.0271], "text": "好印象が10以上の場合、"},
        {"kind": "text", "box": [0.8648, 0.5125, 0.0481, 0.0271], "text": "好"},
        {"kind": "text", "box": [0.287, 0.5396, 0.1296, 0.0292], "text": "印象+4"},
        {"kind": "text", "box": [0.2926, 0.5698, 0.1426, 0.025], "text": "重複不可"},
        {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.1852, 0.8094, 0.6296, 0.025], "text": "「メ二ュ>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
        {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "text": "オトメゴコロ", "class": "card", "state": ""},
    ]
    view = p._as_view({"ts": 1797884062.0818152, "elements": elements})
    st = p.ProduceState(
        run_id="w9-otomegokoro-missing-hud",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=75,
        deck=["オトメゴコロ+"],
        prior_history=[
            {
                "week": 9,
                "screen": "week_schedule",
                "dry_run": False,
                "planned_tap": {"label": "特別指導", "point": [0.2, 0.6]},
                "recommendation": {"kind": "special_guidance"},
            },
            {
                "week": 9,
                "screen": "consult",
                "dry_run": False,
                "p_points": 75,
                "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
                "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "オトメゴコロ+", "option": "好印象+", "cost": 70}},
            },
        ],
    )
    st.campaign_origin = "w9-otomegokoro-missing-hud"
    st.tokubetsu_target_card = "オトメゴコロ+"
    st.tokubetsu_selected_slot = [6, 6]

    step = next(s for s in p._training_steps("オトメゴコロ+", st) if s["option_label"] == "好印象+")
    assert step["cost"] == 70 and step["record"]["pick_counts"] == [0, 1]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    # Positive: not incomplete, verifies cleanly, and Rust guard allows `実行する`.
    assert debit._incomplete_debit(view, st) is False
    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    reason = "confirm verified training at 70P オトメゴコロ+ 好印象+ 0,1"
    guard = produce_guard.ProduceGuard()
    st.training_execution = (view.ts, btn.centre, reason)
    dec = guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # Positive: plan() with fresh authorization plans `実行する` cleanly.
    class _FakeRun:
        async def frame(self):
            return object()

    st.training_authorization = (view.ts, btn.centre)
    rep = asyncio.run(debit.plan(_FakeRun(), view, st, {"parsed": {}}))
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "実行する"
    assert rep["planned_tap"]["reason"] == reason

    # Negative 1: missing authorization / prior confirm history emits wait_training_grid, never blind confirm.
    st.training_authorization = None
    rep_unauth = asyncio.run(debit.plan(_FakeRun(), view, st, {"parsed": {}}))
    assert rep_unauth["planned_tap"] is None
    assert rep_unauth["recommendation"]["best"]["kind"] == "wait_training_grid"

    # Negative 2: 75 -> 0 wrong arithmetic, wrong card, wrong HUD balance all blocked.
    mutations = [
        ("wrong_after_balance_0", lambda els: [replace(e, text="0") if e.kind == "button" and e.text == "5" else e for e in els]),
        ("wrong_card", lambda els: [replace(e, text="楽観的") if e.tile_class == "card" else e for e in els]),
        ("wrong_hud_off_center", lambda els: [*els, p.El("text", (0.80, 0.0708, 0.0778, 0.0333), "80")]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view, elements=mut(view.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)

    # Negative 3: missing prior confirmed visit history is blocked.
    st_no_hist = replace(st, prior_history=[], history=[])
    assert debit.verify(view, st_no_hist, step, object()) is None
    st_no_hist.training_execution = (view.ts, btn.centre, reason)
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(view, btn.text, reason, btn.centre, st_no_hist, CONFIG.data)


def test_training_menu_picker_and_receipt_fold_kanji_yu_for_katakana_ta(monkeypatch):
    """Run #2 W9 regression: `'好印象分パラメー 夕追加 P 70'` (kanji 夕 U+5915) matches `好印象分パラメータ追加`."""
    import numpy as np
    from gk.agent import training, vision

    st = p.ProduceState(
        run_id="w9-hoshikuzu-yu-ta",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=340,
        deck=["手拍子+", "みんな大好き+", "オトメゴコロ+", "思い出し笑い+", "ふれあい+", "星屑センセーション+", "ラブリーウインク+", "思い出し笑い+"],
        prior_history=[
            {
                "week": 9,
                "screen": "week_schedule",
                "dry_run": False,
                "planned_tap": {"label": "特別指導", "point": [0.2, 0.6]},
                "recommendation": {"kind": "special_guidance"},
            }
        ],
    )
    st.campaign_origin = "w9-hoshikuzu-yu-ta"
    st.tokubetsu_target_card = "星屑センセーション+"
    st.tokubetsu_selected_slot = [4, 7]

    steps = p._training_steps("星屑センセーション+", st)
    param_step = next(s for s in steps if s["option_label"] == "好印象分パラメータ追加")
    assert param_step["cost"] == 70

    # 1. Menu verification (`training.plan_menu`) on the exact W9 seq=1437 scene elements.
    menu_elements = [
        {"kind": "button", "state": "secondary", "text": "特別指導", "box": [0.0444, 0.0187, 0.2222, 0.0917]},
        {"kind": "button", "state": "dim", "text": "340", "box": [0.3889, 0.0729, 0.2222, 0.0333]},
        {"kind": "button", "state": "primary", "text": "好印象+ P 70", "box": [0.0593, 0.3865, 0.2741, 0.0708]},
        {"kind": "button", "state": "primary", "text": "好印象分パラメー 夕追加 P 70", "box": [0.363, 0.3865, 0.2741, 0.0708]},
        {"kind": "button", "state": "primary", "text": "カスタマイズ", "box": [0.3259, 0.8187, 0.35, 0.0583]},
        {"kind": "button", "state": "secondary", "text": "終了", "box": [0.7852, 0.8167, 0.2148, 0.0625]},
        {"kind": "text", "text": "星屑センセーション+", "box": [0.2685, 0.1385, 0.3796, 0.024]},
        {"kind": "text", "text": "やる気消費3", "box": [0.3185, 0.174, 0.187, 0.0271]},
        {"kind": "text", "text": "好印象+7", "box": [0.3796, 0.2021, 0.1407, 0.0219]},
        {"kind": "text", "text": "スキルカード使用数追加+1", "box": [0.3333, 0.2281, 0.4278, 0.0208]},
        {"kind": "text", "text": "スキルカードを引く", "box": [0.2907, 0.2521, 0.3111, 0.024]},
        {"kind": "text", "text": "好印象が10以上の場合、", "box": [0.3796, 0.2771, 0.3315, 0.024]},
        {"kind": "text", "text": "好印象增加", "box": [0.7796, 0.275, 0.163, 0.0271]},
        {"kind": "text", "text": "量增加+50%(5夕ーン)", "box": [0.2667, 0.3042, 0.3333, 0.0208]},
        {"kind": "text", "text": "重複不可レッスン中1回", "box": [0.2648, 0.3281, 0.3333, 0.0208]},
        {"kind": "text", "text": "カスタマイズメニュー", "box": [0.3519, 0.3552, 0.2981, 0.0208]},
        {"kind": "text", "text": "カスタマイズ可能スキルカードあと2枚", "box": [0.2426, 0.7833, 0.5185, 0.0208]},
        {"kind": "tile", "class": "card", "text": "星屑センセーション", "box": [0.05, 0.1417, 0.2037, 0.1146]},
        {"kind": "tile", "class": "card", "text": "星屑センセーション", "box": [0.2889, 0.6208, 0.2, 0.1125]},
    ]
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(vision, "tile_selected", lambda _f, box, margin=1: box[0] > 100 and box[1] > 500)
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (param_step, 807.19))

    view = p._as_view({"ts": 1797895300.0, "elements": menu_elements})
    cs = p.parse_consult_screen(view)
    res = {"parsed": {"training": {"deals": 16, "budget": 340, "visible": [], "candidates": [], "deck_size": len(st.deck), "min_cost": None, "ranked": []}}}
    out = training.plan_menu(view, cs, st, res, frame, 16)
    assert out["planned_tap"] is not None
    assert out["planned_tap"]["label"] == "カスタマイズ"
    assert out["recommendation"]["best"]["kind"] == "tap_customize"
    assert out["recommendation"]["best"]["option"] == "好印象分パラメータ追加"
    assert out["recommendation"]["best"]["cost"] == 70

    # Negative: wrong cost (`80`) or wrong label still blocks.
    for bad_text in ("好印象分パラメー 夕追加 P 80", "好印象分パラメー 夕削除 P 70"):
        bad_els = [dict(e, text=bad_text) if e["text"] == "好印象分パラメー 夕追加 P 70" else e for e in menu_elements]
        bad_view = p._as_view({"ts": 1797895301.0, "elements": bad_els})
        bad_res = {"parsed": {"training": {"deals": 16, "budget": 340, "visible": [], "candidates": [], "deck_size": len(st.deck), "min_cost": None, "ranked": []}}}
        bad_out = training.plan_menu(bad_view, p.parse_consult_screen(bad_view), st, bad_res, frame, 16)
        assert bad_out["planned_tap"] is None
        assert bad_out["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"

    # 2. Confirm-modal receipt pill with `夕` + `P` normalizes cleanly to canonical `好印象分パラメータ追加`.
    st.tokubetsu_target_option = param_step["option_label"]
    st.tokubetsu_pending_variant = param_step["record"]
    st.tokubetsu_pending_cost = param_step["cost"]
    modal_elements = [
        {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.22, 0.14, 0.56, 0.04]},
        {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.08, 0.21, 0.84, 0.025]},
        {"kind": "button", "state": "primary", "text": "好印象分パラメー 夕追加 P 70", "box": [0.28, 0.26, 0.44, 0.08]},
        {"kind": "text", "text": "実行後", "box": [0.08, 0.36, 0.12, 0.03]},
        {"kind": "tile", "class": "card", "text": "星屑センセーション", "box": [0.08, 0.40, 0.20, 0.11]},
        {"kind": "text", "text": "星屑センセーション+", "box": [0.29, 0.40, 0.38, 0.025]},
        {"kind": "button", "state": "secondary", "text": "340", "box": [0.07, 0.66, 0.49, 0.07]},
        {"kind": "button", "state": "secondary", "text": "270", "box": [0.57, 0.66, 0.35, 0.07]},
        {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.12, 0.87, 0.35, 0.06]},
        {"kind": "button", "state": "primary", "text": "実行する", "box": [0.52, 0.87, 0.35, 0.06]},
    ]
    cleaned_modal = debit.receipt_lines(p._as_view({"ts": 1797895302.0, "elements": modal_elements}))
    assert any(e.text == "好印象分パラメータ追加" for e in cleaned_modal.elements)
    assert any(e.kind == "text" and e.text == "70" for e in cleaned_modal.elements)


def test_w9_omoidashiwarai_receipt_and_superseded_continue_review(monkeypatch):
    """Run #2 W9 regression: `思い出し笑い+` modal (`に` icon noise + dropped `や` at wrap)
    verifies cleanly, blocks numeric/card/balance mutations, and cancels cleanly when
    `continue_review` raises `SupersededTrainingChoiceError`."""
    import asyncio
    from dataclasses import replace
    from gk.agent import produce_guard, training

    st = p.ProduceState(
        run_id="w9-omoidashiwarai",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=270,
        deck=["手拍子+", "みんな大好き+", "オトメゴコロ+", "思い出し笑い+", "ふれあい+", "星屑センセーション+"],
        prior_history=[
            {
                "week": 9,
                "screen": "week_schedule",
                "dry_run": False,
                "planned_tap": {"label": "特別指導", "point": [0.2, 0.6]},
                "recommendation": {"kind": "special_guidance"},
            }
        ],
    )
    st.campaign_origin = "w9-omoidashiwarai"
    st.tokubetsu_target_card = "思い出し笑い+"
    st.tokubetsu_selected_slot = [8, 6]

    steps = p._training_steps("思い出し笑い+", st)
    step = next(s for s in steps if s["option_label"] == "好印象+")
    assert step["cost"] == 40
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    elements = [
        {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.025, 0.3963, 0.099]},
        {"kind": "text", "text": "45/45", "box": [0.4556, 0.051, 0.1389, 0.0302]},
        {"kind": "text", "text": "270", "box": [0.5019, 0.0823, 0.1074, 0.0344]},
        {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
        {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8222, 0.0208]},
        {"kind": "text", "text": "好印象+", "box": [0.4315, 0.2781, 0.1352, 0.026]},
        {"kind": "text", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
        {"kind": "text", "text": "実行後", "box": [0.0741, 0.3573, 0.1222, 0.0302]},
        {"kind": "tile", "class": "card", "text": "思い出し笑い", "box": [0.0778, 0.4031, 0.2, 0.1125]},
        {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
        {"kind": "text", "text": "思い出し笑い+", "box": [0.2889, 0.4, 0.2759, 0.0323]},
        {"kind": "text", "text": "好印象+5", "box": [0.4167, 0.4271, 0.1648, 0.0292]},
        {"kind": "text", "text": "に", "box": [0.3648, 0.45, 0.063, 0.0365]},
        {"kind": "text", "text": "好印象が3以上の場合、", "box": [0.4185, 0.4562, 0.3519, 0.0271]},
        {"kind": "text", "text": "る気+3", "box": [0.2926, 0.4854, 0.1204, 0.026]},
        {"kind": "button", "state": "secondary", "text": "270", "box": [0.0741, 0.6604, 0.4185, 0.075]},
        {"kind": "button", "state": "secondary", "text": "→", "box": [0.4926, 0.6604, 0.1389, 0.075]},
        {"kind": "button", "state": "secondary", "text": "230", "box": [0.6315, 0.6604, 0.2944, 0.075]},
        {"kind": "text", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
        {"kind": "text", "text": "「メニュー>設定」からいつでも変更できます。", "box": [0.1852, 0.8083, 0.6296, 0.026]},
        {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
        {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
        {"kind": "tile", "class": "drink", "text": "ブーストエキス", "box": [0.0519, 0.9062, 0.087, 0.0552]},
    ]
    view = p._as_view({"ts": 1797896271.6, "elements": elements})
    later = p._as_view({"ts": 1797896273.3, "elements": elements})
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))

    # Positive 1: verify + ProduceGuard.check_training + plan() allow `実行する`.
    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"
    levels = ",".join(map(str, step["record"]["pick_counts"]))
    reason = f"confirm verified training at {step['cost']}P {st.tokubetsu_target_card} {step['option_label']} {levels}"
    guard = produce_guard.ProduceGuard()
    st.training_execution = (view.ts, btn.centre, reason)
    assert guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)["decision"] == "allow"

    class _FakeRun:
        async def frame(self):
            return object()

        async def scene(self, _pred, _msg):
            return later

    st.training_authorization = (view.ts, btn.centre)
    rep = asyncio.run(debit.plan(_FakeRun(), view, st, {"parsed": {}}))
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "実行する"
    assert rep["planned_tap"]["reason"] == reason

    # Positive 2: continue_review authorizes `cancel_superseded_training` instead of stalling
    # when re-ranking raises `SupersededTrainingChoiceError`.
    other_step = next(s for s in steps if s["option_label"] == "好印象分パラメータ追加")
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (other_step, 966.0))
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1797896270.9, 270)
    returned = asyncio.run(debit.continue_review(_FakeRun(), st, view, 16))
    assert returned.ts == later.ts
    assert st.training_cancel_authorization is not None
    cancel_rep = asyncio.run(debit.plan(_FakeRun(), returned, st, {"parsed": {}}))
    assert cancel_rep["recommendation"]["best"]["kind"] == "cancel_superseded_training"
    assert cancel_rep["planned_tap"]["label"] == "×キャンセル"
    assert cancel_rep["planned_tap"]["allow_cancel"] is True

    # Negative mutations: wrong number (`+2` vs `+3`), wrong cost, wrong card, wrong balance -> blocked.
    mutations = [
        ("wrong_number", lambda els: [replace(e, text="る気+2") if e.text == "る気+3" else e for e in els]),
        ("wrong_cost", lambda els: [replace(e, text="50") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_card", lambda els: [replace(e, text="楽観的") if e.tile_class == "card" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="220") if e.kind == "button" and e.text == "230" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view, elements=mut(view.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)


def test_w17_tebyoshi_lv2_seq76_blurred_hud_wrap_and_enrich_guard(monkeypatch):
    """Run #3 W17 regression (seq 63/76): `手拍子+ 好印象分パラメータ+ Lv2` (`40P`, `350 -> 310`)
    with wrapped option pill, wrapped effect line, arrowless balance row, and blurred HUD `3S0`
    verifies in both Python and Rust, resists wrong 2x OCR digits in `enrich_view`, and rejects
    every card/option/cost/balance/effect/HUD mutation."""
    import numpy as np
    from gk.agent import produce_guard, training

    st = p.ProduceState(
        run_id="w17-tebyoshi-lv2",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        total_weeks=18,
        midterm_week=10,
        p_points=350,
        deck=["手拍子+", "みんな大好き+", "止められない想い+", "ラブリーウインク+"],
    )
    st.campaign_origin = "w17-tebyoshi-lv2"
    st.final_visit_confirmed = True
    st.tokubetsu_target_card = "手拍子+"
    st.tokubetsu_selected_slot = [2, 6]
    # State after Lv1 + 好印象追加 (`pick_counts = [1, 0, 1]`), now quoting Lv2 (`[2, 0, 1]`).
    lv1_plus_add = {
        "effects": [
            {"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"},
            {"kind": "add", "to": "好印象+2", "after": "好印象の235%分パラメータ上昇"},
        ],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1 + 好印象追加"],
        "pick_counts": [1, 0, 1],
    }
    st.custom_cards["手拍子+"] = dict(lv1_plus_add)
    st.custom_card_slots["手拍子+"] = [2, 6]
    st.custom_receipts["手拍子+"] = {"variant": dict(lv1_plus_add), "slot": [2, 6], "copies": 1}
    st.tokubetsu_customize_count = 2

    step = next(
        s for s in p._training_steps("手拍子+", st)
        if s["option_label"] == "好印象分パラメータ+"
    )
    assert step["cost"] == 40
    assert step["record"]["pick_counts"] == [2, 0, 1]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    def make_elements(hud_text: str):
        return [
            {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.0344, 0.3963, 0.099]},
            {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
            {"kind": "text", "text": "好印象分パラメー", "box": [0.3796, 0.2708, 0.237, 0.025]},
            {"kind": "text", "text": "タ+", "box": [0.4685, 0.2885, 0.0648, 0.0229]},
            {"kind": "text", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
            {"kind": "button", "state": "secondary", "text": "350", "box": [0.0741, 0.6604, 0.4852, 0.075]},
            {"kind": "button", "state": "secondary", "text": "310", "box": [0.5593, 0.6604, 0.3667, 0.075]},
            {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
            {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.3519, 0.0583]},
            {"kind": "text", "text": "45/45", "box": [0.4481, 0.0646, 0.1481, 0.025]},
            {"kind": "text", "text": hud_text, "box": [0.5019, 0.0948, 0.1056, 0.0302]},
            {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8204, 0.0208]},
            {"kind": "text", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
            {"kind": "text", "text": "手拍子+", "box": [0.287, 0.4, 0.1593, 0.0323]},
            {"kind": "text", "text": "好印象の270%分パラメータ上", "box": [0.4185, 0.4281, 0.4815, 0.0271]},
            {"kind": "text", "text": "昇", "box": [0.2907, 0.4552, 0.05, 0.0281]},
            {"kind": "text", "text": "好印象+2", "box": [0.3648, 0.4844, 0.2167, 0.0281]},
            {"kind": "text", "text": "レッスン中1回", "box": [0.2963, 0.5135, 0.2278, 0.025]},
            {"kind": "text", "text": "次回以降表示しない", "box": [0.3593, 0.7729, 0.3111, 0.0208]},
            {"kind": "text", "text": "「メ二ュー>設定」からいつでも変更できます。", "box": [0.187, 0.8104, 0.6259, 0.0229]},
            {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "class": "card", "text": "手拍子", "box": [0.0778, 0.4031, 0.2, 0.1125]},
        ]

    view_seq63 = p._as_view({"ts": 1797916422.14, "elements": make_elements("3S0")})
    view_seq76 = p._as_view({"ts": 1797916428.55, "elements": make_elements("350")})
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (step, 460.62))

    # 1. Both seq 63 (`3S0`) and seq 76 (`350`) verify cleanly in Python and Rust.
    levels = ",".join(map(str, step["record"]["pick_counts"]))
    reason = f"confirm verified training at {step['cost']}P {st.tokubetsu_target_card} {step['option_label']} {levels}"
    guard = produce_guard.ProduceGuard()
    for view in (view_seq63, view_seq76):
        assert not debit._incomplete_debit(view, st)
        btn = debit.verify(view, st, step, object())
        assert btn is not None and btn.text == "実行する"
        st.training_execution = (view.ts, btn.centre, reason)
        assert guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)["decision"] == "allow"

    # 2. continue_review on seq 63 (`3S0`) -> seq 76 (`350`) authorizes cleanly even if 2x OCR
    #    would return a bogus digit string (`380`), and plan() emits `confirm_customize`.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    fake_run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        scene=lambda _pred, _msg: asyncio.sleep(0, result=view_seq76),
        service=SimpleNamespace(reader=lambda _img: {"elements": [{"text": "380"}]}),
    )
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view_seq63.ts - 1.0, 350)
    returned = asyncio.run(debit.continue_review(fake_run, st, view_seq63, 16))
    assert returned.ts == view_seq76.ts
    assert st.training_authorization is not None
    rep = asyncio.run(debit.plan(fake_run, returned, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"
    assert rep["planned_tap"]["reason"] == reason

    # 3. A non-foldable blurred HUD (`3?0`) where 2x OCR returns a wrong digit (`380`)
    #    must stay incomplete and preserve `tokubetsu_pending_confirm` instead of burning proof.
    view_garbled = p._as_view({"ts": 1797916422.50, "elements": make_elements("3?0")})
    proof = ("tap_customize_confirm", view_garbled.ts - 1.0, 350)
    st.tokubetsu_pending_confirm = proof
    ret_garbled = asyncio.run(debit.continue_review(fake_run, st, view_garbled, 16))
    assert ret_garbled.ts == view_garbled.ts
    assert st.tokubetsu_pending_confirm == proof
    assert st.training_authorization is None

    # 4. Negative mutations: wrong HUD, off-center HUD, pure letter, wrong cost/balance/effect/card.
    btn = debit.verify(view_seq76, st, step, object())
    mutations = [
        ("hud_garbled", lambda els: [replace(e, text="3?0") if e.kind == "text" and e.text == "350" else e for e in els]),
        ("hud_leading_zero", lambda els: [replace(e, text="O50") if e.kind == "text" and e.text == "350" else e for e in els]),
        ("hud_pure_letter", lambda els: [replace(e, text="S") if e.kind == "text" and e.text == "350" else e for e in els]),
        ("hud_off_center", lambda els: [replace(e, text="3S0", box=(0.80, 0.0948, 0.1056, 0.0302)) if e.kind == "text" and e.text == "350" else e for e in els]),
        ("wrong_cost", lambda els: [replace(e, text="50") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="300") if e.kind == "button" and e.text == "310" else e for e in els]),
        ("wrong_effect_pct", lambda els: [replace(e, text="好印象の260%分パラメータ上") if e.text == "好印象の270%分パラメータ上" else e for e in els]),
        ("wrong_effect_add", lambda els: [replace(e, text="好印象+3") if e.text == "好印象+2" else e for e in els]),
        ("wrong_card", lambda els: [replace(e, text="楽観的") if e.tile_class == "card" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view_seq76, elements=mut(view_seq76.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)


def test_w9_hitokokyu_blurred_hud_so_for_50_verifies_strictly(monkeypatch):
    """Run #8 W9 `特別指導` (`20261223-161559-初-legend-葛城リーリヤ_Agitato_`, seq 68731):
    top-center HUD P-balance `50` OCR'd as `'SO'` (both digits confusable: `S→5`, `O→0`)
    must verify cleanly in Python + Rust while keeping single-letter, leading-zero, and
    modal-tamper guards strict.
    """
    from dataclasses import replace
    from types import SimpleNamespace
    import numpy as np
    from gk.agent import produce_guard, training

    st = p.ProduceState(
        run_id="run8-w9-so",
        campaign_origin="origin-run8",
        week=9,
        midterm_week=10,
        total_weeks=18,
        p_points=50,
        deck=["ひと呼吸+", "スポットライト+", "深呼吸+"],
        tokubetsu_target_card="ひと呼吸+",
        tokubetsu_selected_slot=[2, 7],
    )
    st.prior_history = [
        {"week": 9, "screen": "week_schedule", "dry_run": False,
         "recommendation": {"kind": "special_guidance"},
         "planned_tap": {"label": "特別指導", "point": [0.5, 0.6]}},
    ]
    step = next(
        s for s in p._training_steps("ひと呼吸+", st)
        if s["option_label"] == "集中+"
    )
    assert step["cost"] == 40
    assert step["record"]["pick_counts"] == [0, 0, 1]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    def make_elements(hud_text: str):
        return [
            {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.025, 0.3963, 0.099]},
            {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
            {"kind": "text", "text": "集中+", "box": [0.4463, 0.2792, 0.1056, 0.026]},
            {"kind": "text", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
            {"kind": "button", "state": "secondary", "text": "50", "box": [0.0741, 0.6604, 0.4111, 0.075]},
            {"kind": "button", "state": "secondary", "text": "→", "box": [0.4852, 0.6604, 0.1537, 0.075]},
            {"kind": "button", "state": "secondary", "text": "10", "box": [0.6389, 0.6604, 0.287, 0.075]},
            {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
            {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
            {"kind": "text", "text": "29/45", "box": [0.463, 0.0521, 0.1296, 0.0281]},
            {"kind": "text", "text": hud_text, "box": [0.537, 0.0854, 0.0685, 0.0281]},
            {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8222, 0.0208]},
            {"kind": "text", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
            {"kind": "text", "text": "ひと呼吸+", "box": [0.2907, 0.401, 0.1944, 0.0292]},
            {"kind": "text", "text": "好調4ターン", "box": [0.363, 0.424, 0.2611, 0.0344]},
            {"kind": "text", "text": "集中+6", "box": [0.4185, 0.4552, 0.1315, 0.0292]},
            {"kind": "text", "text": "重複不可レッスン中1回", "box": [0.2926, 0.4865, 0.3704, 0.024]},
            {"kind": "text", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
            {"kind": "text", "text": "「メ二ュ>設定」からいつでも変更できます。", "box": [0.1852, 0.8083, 0.6296, 0.026]},
            {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "class": "card", "text": "ひと呼吸", "box": [0.0778, 0.4031, 0.2, 0.1125]},
        ]

    view_so_1 = p._as_view({"ts": 1798042741.76, "elements": make_elements("SO")})
    view_so_2 = p._as_view({"ts": 1798042742.76, "elements": make_elements("SO")})
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (step, 1212.31))

    levels = ",".join(map(str, step["record"]["pick_counts"]))
    reason = f"confirm verified training at {step['cost']}P {st.tokubetsu_target_card} {step['option_label']} {levels}"
    guard = produce_guard.ProduceGuard()

    assert not debit._incomplete_debit(view_so_1, st)
    btn = debit.verify(view_so_1, st, step, object())
    assert btn is not None and btn.text == "実行する"
    st.training_execution = (view_so_1.ts, btn.centre, reason)
    assert guard.check_training(view_so_1, btn.text, reason, btn.centre, st, CONFIG.data)["decision"] == "allow"

    # continue_review + plan end-to-end with 'SO' in both frames.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    fake_run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        scene=lambda _pred, _msg: asyncio.sleep(0, result=view_so_2),
        service=SimpleNamespace(reader=lambda _img: {"elements": []}),
    )
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view_so_1.ts - 1.0, 50)
    returned = asyncio.run(debit.continue_review(fake_run, st, view_so_1, 16))
    assert returned.ts == view_so_2.ts
    assert st.training_authorization is not None
    rep = asyncio.run(debit.plan(fake_run, returned, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"
    assert rep["planned_tap"]["reason"] == reason

    # Negative mutations: single-char pure letters, leading zeros, conflicting folds, off-center, tamper.
    mutations = [
        ("hud_single_S", lambda els: [replace(e, text="S") if e.kind == "text" and e.text == "SO" else e for e in els]),
        ("hud_single_O", lambda els: [replace(e, text="O") if e.kind == "text" and e.text == "SO" else e for e in els]),
        ("hud_leading_zero", lambda els: [replace(e, text="OO") if e.kind == "text" and e.text == "SO" else e for e in els]),
        ("hud_garbled", lambda els: [replace(e, text="5?") if e.kind == "text" and e.text == "SO" else e for e in els]),
        ("hud_off_center", lambda els: [replace(e, box=(0.80, 0.0854, 0.0685, 0.0281)) if e.kind == "text" and e.text == "SO" else e for e in els]),
        ("wrong_cost", lambda els: [replace(e, text="30") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="20") if e.kind == "button" and e.text == "10" else e for e in els]),
        ("wrong_effect", lambda els: [replace(e, text="集中+5") if e.text == "集中+6" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view_so_1, elements=mut(view_so_1.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st, CONFIG.data)


def test_run15_w9_yurufuwa_wrapped_sign_and_custom_count_icon(monkeypatch):
    """Live Run #15 W9 (`ゆるふわおしゃべり+` → `元気分パラメータ+`, 40P, 510 → 470):
    wrapped `+` + fee `P` + blurred `S10` + in-tile customization-count icon `'3'`."""
    from dataclasses import replace
    from gk.agent import produce_guard

    st = p.ProduceState(
        run_id="run15-w9-yurufuwa",
        scenario="初",
        difficulty="legend",
        idol="花海佑芽【The Rolling Riceball】",
        plan="ロジック",
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=510,
        deck=["ゆるふわおしゃべり+", "距離感の基本+"],
        campaign_origin="run15-origin",
        tokubetsu_target_card="ゆるふわおしゃべり+",
        tokubetsu_selected_slot=[6, 6],
        custom_cards={
            "ゆるふわおしゃべり+": {
                "effects": [{"kind": "value", "line": "やる気+4", "to": "やる気+6"}],
                "source": "master",
                "picks": ["やる気+ Lv2"],
                "pick_counts": [0, 2, 0],
            }
        },
        custom_card_slots={"ゆるふわおしゃべり+": [6, 6]},
        custom_receipts={
            "ゆるふわおしゃべり+": {
                "variant": {
                    "effects": [{"kind": "value", "line": "やる気+4", "to": "やる気+6"}],
                    "source": "master",
                    "picks": ["やる気+ Lv2"],
                    "pick_counts": [0, 2, 0],
                },
                "slot": [6, 6],
                "copies": 1,
            }
        },
    )
    st.prior_history = [
        {"week": 9, "screen": "week_schedule", "dry_run": False,
         "recommendation": {"kind": "special_guidance"},
         "planned_tap": {"label": "特別指導", "point": [0.5, 0.6]}},
    ]
    step = next(
        s for s in p._training_steps("ゆるふわおしゃべり+", st)
        if s["option_label"] == "元気分パラメータ+"
    )
    assert step["cost"] == 40
    assert step["record"]["pick_counts"] == [0, 2, 1]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    elements = [
        {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.025, 0.3296, 0.099]},
        {"kind": "button", "state": "secondary", "text": "P", "box": [0.3852, 0.025, 0.0667, 0.099]},
        {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
        {"kind": "text", "text": "元気分パラメータ", "box": [0.3796, 0.2698, 0.237, 0.025]},
        {"kind": "text", "text": "P", "box": [0.4074, 0.3198, 0.0352, 0.0187]},
        {"kind": "text", "text": "+", "box": [0.487, 0.2938, 0.0259, 0.0146]},
        {"kind": "text", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
        {"kind": "icon", "text": "3", "box": [0.1185, 0.4344, 0.0778, 0.0594], "badge": True},
        {"kind": "button", "state": "secondary", "text": "510", "box": [0.0741, 0.6604, 0.4148, 0.075]},
        {"kind": "button", "state": "secondary", "text": "→", "box": [0.4889, 0.6604, 0.1444, 0.075]},
        {"kind": "button", "state": "secondary", "text": "470", "box": [0.6333, 0.6604, 0.2926, 0.075]},
        {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
        {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
        {"kind": "text", "text": "S10", "box": [0.5056, 0.0844, 0.1037, 0.0302]},
        {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0833, 0.2167, 0.8259, 0.024]},
        {"kind": "text", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
        {"kind": "text", "text": "ゆるふわおしゃべり+", "box": [0.2926, 0.4021, 0.387, 0.0271]},
        {"kind": "text", "text": "体力消費4", "box": [0.3593, 0.4271, 0.1685, 0.0281]},
        {"kind": "text", "text": "やる気+6", "box": [0.3648, 0.4531, 0.2204, 0.0312]},
        {"kind": "text", "text": "元気の100%分パラメータ上昇", "box": [0.4111, 0.4844, 0.4852, 0.0271]},
        {"kind": "text", "text": "レッスン中1回", "box": [0.2963, 0.5135, 0.2278, 0.024]},
        {"kind": "text", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
        {"kind": "text", "text": "「メニュー>設定」からいつでも変更できます。", "box": [0.1852, 0.8083, 0.6296, 0.026]},
        {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
        {"kind": "tile", "class": "card", "text": "ゆるふわおしゃべり", "box": [0.0778, 0.4031, 0.2, 0.1125]},
    ]
    view = p._as_view({"ts": 1798284708.34, "elements": elements})
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    reason = "confirm verified training at 40P ゆるふわおしゃべり+ 元気分パラメータ+ 0,2,1"
    guard = produce_guard.ProduceGuard()
    btn = debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"
    st.training_execution = (view.ts, btn.centre, reason)
    assert guard.check_training(view, btn.text, reason, btn.centre, st, CONFIG.data)["decision"] == "allow"

    for label_mut, mut in [
        ("wrong_sign", lambda els: [replace(e, text="-") if e.text == "+" else e for e in els]),
        ("wrong_custom_count", lambda els: [replace(e, text="2") if e.kind == "icon" and e.text == "3" else e for e in els]),
        ("icon_outside_tile", lambda els: [replace(e, box=(0.30, 0.4344, 0.0778, 0.0594)) if e.kind == "icon" else e for e in els]),
        ("wrong_cost", lambda els: [replace(e, text="70") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("missing_arrow", lambda els: [e for e in els if e.text != "→"]),
    ]:
        bad = replace(view, elements=mut(view.elements))
        st.training_execution = (bad.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked, match="unverified training"):
            guard.check_training(bad, btn.text, reason, btn.centre, st, CONFIG.data)


def test_run15_w17_wakuwaku_secondary_pill_and_mid_clause_icon_live_and_resume(monkeypatch, tmp_path):
    """Live Run #15 W17 (`ワクワクが止まらない+` → `開始時手札に入る`, 70P, 710 → 640):
    secondary merged option-cost pill (`開始時手札に入る P 70`) + mid-clause inline card-type
    icon (`以降、Mメンタルスキルカード使`) + dropped `→` arrow, both live-step and post-restore."""
    import copy
    import numpy as np
    from gk.agent import produce_guard, training

    # 1. Unit checks for mid-clause inline stat/card-type icon stripping.
    assert training.strip_inline_stat_icons("以降、Mメンタルスキルカード使") == "以降、メンタルスキルカード使"
    assert training.strip_inline_stat_icons("使用時、今やる気+1") == "使用時、やる気+1"
    for untouched in (
        "以降、MMメンタルスキルカード使",
        "以降、Pメンタルスキルカード使",
        "以降、非メンタルスキルカード使",
        "以降、3やる気+1",
        "以降、+やる気+1",
        "以降、絶好調2ターン",
    ):
        assert training.strip_inline_stat_icons(untouched) == untouched

    def make_elements():
        return [
            {"kind": "button", "state": "secondary", "text": "-70 P", "box": [0.0556, 0.025, 0.3963, 0.099]},
            {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
            {"kind": "button", "state": "secondary", "text": "開始時手札に入る P 70", "box": [0.3519, 0.2625, 0.2981, 0.0865]},
            {"kind": "button", "state": "secondary", "text": "710", "box": [0.0741, 0.6604, 0.4852, 0.075]},
            {"kind": "button", "state": "secondary", "text": "640", "box": [0.5593, 0.6604, 0.3667, 0.075]},
            {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
            {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
            {"kind": "text", "text": "32/44", "box": [0.4481, 0.051, 0.15, 0.0302]},
            {"kind": "text", "text": "710", "box": [0.5037, 0.0844, 0.1037, 0.0312]},
            {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8204, 0.0208]},
            {"kind": "text", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
            {"kind": "text", "text": "ワクワクが止まらない+", "box": [0.2944, 0.4031, 0.4222, 0.0271]},
            {"kind": "text", "text": "レッスン開始時手札に入る", "box": [0.2944, 0.4281, 0.4074, 0.0271]},
            {"kind": "text", "text": "やる気+5", "box": [0.3611, 0.4542, 0.2204, 0.0302]},
            {"kind": "text", "text": "以降、Mメンタルスキルカード使", "box": [0.3167, 0.4813, 0.587, 0.0333]},
            {"kind": "text", "text": "用時、", "box": [0.2926, 0.5125, 0.1, 0.0271]},
            {"kind": "text", "text": "やる気+1", "box": [0.4537, 0.5135, 0.1593, 0.025]},
            {"kind": "text", "text": "重複不可レッスン中1回", "box": [0.2944, 0.5417, 0.3704, 0.024]},
            {"kind": "text", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
            {"kind": "text", "text": "「メニュー>設定」からいつでも変更できます。", "box": [0.187, 0.8094, 0.6278, 0.025]},
            {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "class": "card", "text": "ワクワクが止まらない", "box": [0.0778, 0.4031, 0.2, 0.1125]},
        ]

    view1 = p._as_view({"ts": 1798292164.55, "elements": make_elements()})
    view2 = p._as_view({"ts": 1798292165.55, "elements": make_elements()})
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))

    st_live = p.ProduceState(
        run_id="run15-w17-live",
        scenario="初",
        difficulty="legend",
        idol="花海佑芽【The Rolling Riceball】",
        plan="ロジック",
        dry_run=False,
        week=17,
        total_weeks=18,
        midterm_week=10,
        stamina=32,
        max_stamina=44,
        p_points=710,
        stats={"vo": 1823, "da": 1372, "vi": 1116},
        deck=["ワクワクが止まらない+", "届いて！+"],
        items=[],
        drinks=[],
        campaign_origin="run15-origin",
        final_visit_confirmed=True,
        tokubetsu_customize_count=1,
        tokubetsu_target_card="ワクワクが止まらない+",
        tokubetsu_selected_slot=[2, 6],
    )
    step = next(
        s for s in p._training_steps("ワクワクが止まらない+", st_live)
        if s["option_label"] == "開始時手札に入る"
    )
    assert step["cost"] == 70
    assert step["record"]["pick_counts"] == [1, 0, 0]
    st_live.tokubetsu_target_option = step["option_label"]
    st_live.tokubetsu_pending_variant = copy.deepcopy(step["record"])
    st_live.tokubetsu_pending_cost = step["cost"]

    reason = "confirm verified training at 70P ワクワクが止まらない+ 開始時手札に入る 1,0,0"
    guard = produce_guard.ProduceGuard()
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (step, 1091.81))

    # 2. Live-step path: continue_review -> plan -> ProduceGuard.check_training.
    fake_run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        scene=lambda _pred, _msg: asyncio.sleep(0, result=view2),
        service=SimpleNamespace(reader=lambda _img: {"elements": []}),
    )
    st_live.tokubetsu_pending_confirm = ("tap_customize_confirm", view1.ts - 1.0, 710)
    returned = asyncio.run(debit.continue_review(fake_run, st_live, view1, 16))
    assert returned.ts == view2.ts
    assert st_live.training_authorization is not None
    rep_live = asyncio.run(debit.plan(fake_run, returned, st_live, {"parsed": {}}))
    assert rep_live["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert rep_live["planned_tap"]["reason"] == reason
    dec_live = guard.check_training(
        returned,
        rep_live["planned_tap"]["label"],
        rep_live["planned_tap"]["reason"],
        tuple(rep_live["planned_tap"]["point"]),
        st_live,
        CONFIG.data,
    )
    assert dec_live["decision"] == "allow"

    # 3. Post-restore resume path: _restore_training_menu (campaign_state.restore) ->
    # authorize_async -> _scout_live_scene -> ProduceGuard.check_training.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    parent_id = "20261226-123655-run15-parent"
    child_id = "20261226-133518-run15-child"
    parent_history = [
        {
            "step": 221, "week": 17, "screen": "consult", "p_points": 710, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_card", "target": "ワクワクが止まらない+",
                "option": "開始時手札に入る", "cost": 70, "slot": [2, 6],
            }},
            "planned_tap": {"label": "ワクワクが止まらない", "point": [0.22, 0.61]},
        },
        {
            "step": 222, "week": 17, "screen": "consult", "p_points": 710, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize", "target": "ワクワクが止まらない+",
                "option": "開始時手札に入る", "cost": 70, "slot": [2, 6],
            }},
            "planned_tap": {"label": "カスタマイズ", "point": [0.69, 0.85]},
        },
        {
            "step": 223, "week": 17, "screen": "consult", "p_points": 710, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_option", "target": "ワクワクが止まらない+",
                "option": "開始時手札に入る", "cost": 70, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "開始時手札に入る", "point": [0.22, 0.68]},
        },
    ]
    child_history = [
        {
            "step": 1, "week": 17, "screen": "consult", "p_points": 710, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm", "target": "ワクワクが止まらない+",
                "option": "開始時手札に入る", "cost": 70, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
        },
        {
            "step": 2, "week": 17, "screen": "consult", "p_points": 710, "dry_run": False,
            "recommendation": {"best": {"kind": "wait_training_grid", "reason": "fresh training receipt required"}},
            "planned_tap": None,
        },
    ]
    for rid, origin, parent, sources, hist, started, updated in (
        (parent_id, parent_id, None, [], parent_history, 1798290000.0, 1798292000.0),
        (child_id, parent_id, parent_id, [parent_id], child_history, 1798292118.0, 1798292148.0),
    ):
        saved_st = p.ProduceState(
            run_id=rid,
            scenario="初",
            difficulty="legend",
            idol="花海佑芽【The Rolling Riceball】",
            plan="ロジック",
            dry_run=False,
            week=17,
            total_weeks=18,
            midterm_week=10,
            stamina=32,
            max_stamina=44,
            p_points=710,
            stats={"vo": 1823, "da": 1372, "vi": 1116},
            deck=["ワクワクが止まらない+", "届いて！+"],
            items=[],
            drinks=[],
            campaign_origin=origin,
            campaign_parent=parent,
            campaign_sources=sources,
            final_visit_confirmed=True,
            tokubetsu_customize_count=1,
            history=hist,
        )
        row = saved_st.to_dict()
        row["status"] = "stopped"
        row["started_at"] = started
        row["updated_at"] = updated
        (runs_dir / f"{rid}.json").write_text(json.dumps(row, ensure_ascii=False))

    st_resumed = p.ProduceState("run15-w17-resumed", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    p._restore_training_menu(tmp_path, st_resumed, child_id, (view1, view2))
    assert st_resumed.tokubetsu_target_card == "ワクワクが止まらない+"
    assert st_resumed.tokubetsu_target_option == "開始時手札に入る"
    assert st_resumed.tokubetsu_pending_cost == 70
    asyncio.run(debit.authorize_async(fake_run, st_resumed, view1, view2, frame, 16, first_frame=frame))
    rep_resumed = asyncio.run(p._scout_live_scene(fake_run, view2, st_resumed, 16, guard))
    assert rep_resumed["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert rep_resumed["planned_tap"]["reason"] == reason
    dec_resumed = guard.check_training(
        view2,
        rep_resumed["planned_tap"]["label"],
        rep_resumed["planned_tap"]["reason"],
        tuple(rep_resumed["planned_tap"]["point"]),
        st_resumed,
        CONFIG.data,
    )
    assert dec_resumed["decision"] == "allow"

    # 4. Stale / missing authorization still fails closed with "fresh training receipt required".
    btn = debit.verify(view1, st_live, step, frame)
    assert btn is not None and btn.text == "実行する"
    st_live.training_authorization = (view1.ts - 1.0, btn.centre)
    rep_stale = asyncio.run(debit.plan(fake_run, view1, st_live, {"parsed": {}}))
    assert rep_stale["planned_tap"] is None
    assert rep_stale["recommendation"]["best"]["reason"] == "fresh training receipt required"

    # 5. Fail-closed negative mutations: payment, option pill, inline icon, and effect tampering.
    mutations = [
        ("wrong_cost", lambda els: [replace(e, text="開始時手札に入る P 40") if e.text == "開始時手札に入る P 70" else e for e in els]),
        ("wrong_option", lambda els: [replace(e, text="やる気+ P 70") if e.text == "開始時手札に入る P 70" else e for e in els]),
        ("zero_cost", lambda els: [replace(e, text="開始時手札に入る P 0") if e.text == "開始時手札に入る P 70" else e for e in els]),
        ("extra_digits", lambda els: [replace(e, text="開始時手札に入る P 70 90") if e.text == "開始時手札に入る P 70" else e for e in els]),
        ("dim_pill", lambda els: [replace(e, state="dim") if e.text == "開始時手札に入る P 70" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="630") if e.kind == "button" and e.text == "640" else e for e in els]),
        ("wrong_debit_projection", lambda els: [replace(e, text="-80 P") if e.text == "-70 P" else e for e in els]),
        ("wrong_effect_digit", lambda els: [replace(e, text="やる気+2") if e.text == "やる気+1" else e for e in els]),
        ("double_inline_icon", lambda els: [replace(e, text="以降、MMメンタルスキルカード使") if e.text == "以降、Mメンタルスキルカード使" else e for e in els]),
        ("p_inline_icon", lambda els: [replace(e, text="以降、Pメンタルスキルカード使") if e.text == "以降、Mメンタルスキルカード使" else e for e in els]),
        ("wrong_card_type_effect", lambda els: [replace(e, text="以降、Aアクティブスキルカード使") if e.text == "以降、Mメンタルスキルカード使" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view1, elements=mut(view1.elements))
        assert debit.verify(bad_view, st_live, step, frame) is None, f"verify allowed {label_mut}"
        st_live.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st_live, CONFIG.data)


def test_run16_w9_sonzaikan_zero_cost_and_tall_unique_icon(monkeypatch, tmp_path):
    """Run #16 W9 存在感+ 好調コスト値- (40P, 150->110): half-pixel zero glyph & tall icon 重複不可."""
    import copy
    import cv2
    import numpy as np
    from pathlib import Path
    from gk.agent import produce_guard, training

    def make_elements():
        return [
            {"kind": "button", "state": "secondary", "text": "-40", "box": [0.0556, 0.025, 0.3963, 0.099]},
            {"kind": "button", "state": "secondary", "text": "カスタマイズ実行確認", "box": [0.037, 0.1417, 0.7667, 0.049]},
            {"kind": "text", "text": "好調コスト値-", "box": [0.3833, 0.2781, 0.2315, 0.0281]},
            {"kind": "text", "text": "40", "box": [0.4889, 0.3167, 0.0593, 0.025]},
            {"kind": "icon", "text": "重複不可", "badge": True, "box": [0.2907, 0.424, 0.1389, 0.0854]},
            {"kind": "button", "state": "secondary", "text": "150", "box": [0.0741, 0.6604, 0.4185, 0.075]},
            {"kind": "button", "state": "secondary", "text": "→", "box": [0.4926, 0.6604, 0.1407, 0.075]},
            {"kind": "button", "state": "secondary", "text": "110", "box": [0.6333, 0.6604, 0.2926, 0.075]},
            {"kind": "button", "state": "secondary", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0625]},
            {"kind": "button", "state": "primary", "text": "実行する", "box": [0.5222, 0.8771, 0.35, 0.0583]},
            {"kind": "text", "text": "45/45", "box": [0.4593, 0.0531, 0.1352, 0.0271]},
            {"kind": "text", "text": "P", "box": [0.413, 0.0948, 0.0241, 0.0125]},
            {"kind": "text", "text": "150", "box": [0.5056, 0.0844, 0.1019, 0.0312]},
            {"kind": "text", "text": "Pポイントを消費して以下のカスタマイズを実行します", "box": [0.0852, 0.2188, 0.8204, 0.0208]},
            {"kind": "text", "text": "実行後", "box": [0.0759, 0.3573, 0.1204, 0.0302]},
            {"kind": "text", "text": "存在感+", "box": [0.287, 0.4, 0.1593, 0.0323]},
            {"kind": "text", "text": "集中+5", "box": [0.3722, 0.4271, 0.1759, 0.0292]},
            {"kind": "text", "text": "スキルカード使用数追加+1", "box": [0.3667, 0.4573, 0.4778, 0.024]},
            {"kind": "text", "text": "次回以降表示しない", "box": [0.3574, 0.7708, 0.3148, 0.024]},
            {"kind": "text", "text": "「メ二ュ>設定」からいつでも変更できます。", "box": [0.1852, 0.8083, 0.6296, 0.026]},
            {"kind": "badge", "text": "", "box": [0.237, 0.45, 0.0204, 0.0115]},
            {"kind": "tile", "class": "card", "text": "存在感", "box": [0.0778, 0.4031, 0.2, 0.1125]},
        ]

    view1 = p._as_view({"ts": 1798304832.68, "elements": make_elements()})
    view2 = p._as_view({"ts": 1798304833.68, "elements": make_elements()})

    # Synthesize a 540x960 frame with the free-cost '0' glyph placed at half-pixel offset
    # (82.5, 84.5) inside the 108x108 card tile (exact Run #16 W9 sub-pixel phase shift).
    ref_path = Path(training.__file__).parent / "refs/training/free-cost.png"
    shape = cv2.imread(str(ref_path), cv2.IMREAD_GRAYSCALE)
    assert shape is not None
    tile_hi = np.full((216, 216), 140, dtype=np.uint8)
    glyph_hi = cv2.resize(shape, (shape.shape[1] * 2, shape.shape[0] * 2), interpolation=cv2.INTER_CUBIC)
    tile_hi[169:169 + glyph_hi.shape[0], 165:165 + glyph_hi.shape[1]] = glyph_hi
    tile_lo = cv2.resize(tile_hi, (108, 108), interpolation=cv2.INTER_AREA)
    frame1 = np.full((960, 540, 3), 140, dtype=np.uint8)
    frame1[387:387 + 108, 42:42 + 108] = cv2.cvtColor(tile_lo, cv2.COLOR_GRAY2BGR)
    frame2 = frame1.copy()
    frame3 = frame1.copy()

    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))

    # 1. Sub-pixel zero_cost_glyph succeeds on the half-pixel shifted tile, fails when blanked.
    tile_el = next(e for e in view1.all("tile") if e.tile_class == "card")
    zero_box = training.zero_cost_glyph(frame1, tile_el)
    assert zero_box is not None
    blank_frame = np.full_like(frame1, 140)
    assert training.zero_cost_glyph(blank_frame, tile_el) is None

    # 2. receipt_lines converts tall icon 重複不可 -> text with trimmed cy below スキルカード使用数追加+1.
    rview = debit.receipt_lines(view1)
    unique_els = [e for e in rview.elements if e.text == "重複不可"]
    last_eff = next(e for e in rview.elements if e.text == "スキルカード使用数追加+1")
    assert len(unique_els) == 1
    assert unique_els[0].kind == "text"
    assert unique_els[0].centre[1] > last_eff.centre[1]

    w9_visit_history = [
        {
            "step": 29, "week": 9, "screen": "week_schedule", "p_points": 150, "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
        },
        {
            "step": 33, "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_card", "target": "存在感+",
                "option": "好調コスト値-", "cost": 40, "slot": [6, 6],
            }},
            "planned_tap": {"label": "存在感", "point": [0.61, 0.61]},
        },
        {
            "step": 34, "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize", "target": "存在感+",
                "option": "好調コスト値-", "cost": 40, "slot": [6, 6],
            }},
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785]},
        },
    ]

    st_live = p.ProduceState(
        run_id="run16-w9-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=150,
        stats={"vo": 253, "da": 841, "vi": 906},
        deck=["存在感+"],
        items=[],
        drinks=[],
        campaign_origin="run16-origin",
        tokubetsu_target_card="存在感+",
        tokubetsu_selected_slot=[6, 6],
        history=copy.deepcopy(w9_visit_history),
    )
    step = next(
        s for s in p._training_steps("存在感+", st_live)
        if s["option_label"] == "好調コスト値-"
    )
    assert step["cost"] == 40
    assert step["record"]["pick_counts"] == [1, 0]
    st_live.tokubetsu_target_option = step["option_label"]
    st_live.tokubetsu_pending_variant = copy.deepcopy(step["record"])
    st_live.tokubetsu_pending_cost = step["cost"]

    reason = "confirm verified training at 40P 存在感+ 好調コスト値- 1,0"
    guard = produce_guard.ProduceGuard()
    monkeypatch.setattr(p, "_rank_training", lambda *_, **__: (step, 19130.19))

    # 3. Live-step path: continue_review -> plan -> ProduceGuard.check_training.
    frames_live = iter([frame1, frame2, frame3])
    fake_run_live = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=next(frames_live)),
        scene=lambda _pred, _msg: asyncio.sleep(0, result=view2),
        service=SimpleNamespace(reader=lambda _img: {"elements": []}),
    )
    st_live.tokubetsu_pending_confirm = ("tap_customize_confirm", view1.ts - 1.0, 150)
    returned = asyncio.run(debit.continue_review(fake_run_live, st_live, view1, 16))
    assert returned.ts == view2.ts
    assert st_live.training_authorization is not None
    assert len(st_live.training_authorization) == 3
    rep_live = asyncio.run(debit.plan(fake_run_live, returned, st_live, {"parsed": {}}))
    assert rep_live["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert rep_live["planned_tap"]["reason"] == reason
    dec_live = guard.check_training(
        returned,
        rep_live["planned_tap"]["label"],
        rep_live["planned_tap"]["reason"],
        tuple(rep_live["planned_tap"]["point"]),
        st_live,
        CONFIG.data,
    )
    assert dec_live["decision"] == "allow"

    # 4. Post-restore resume path: _restore_training_menu -> authorize_async -> _scout_live_scene -> check_training.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    seg_id = "20261226-170358-run16-w9"
    seg_history = copy.deepcopy(w9_visit_history) + [
        {
            "step": 35, "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_option", "target": "存在感+",
                "option": "好調コスト値-", "cost": 40, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "好調コスト値-", "point": [0.22, 0.68]},
        },
        {
            "step": 36, "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm", "target": "存在感+",
                "option": "好調コスト値-", "cost": 40, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
        },
        {
            "step": 37, "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {"kind": "wait_training_grid", "reason": "fresh training receipt required"}},
            "planned_tap": None,
        },
    ]
    saved_st = p.ProduceState(
        run_id=seg_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=150,
        stats={"vo": 253, "da": 841, "vi": 906},
        deck=["存在感+"],
        items=[],
        drinks=[],
        campaign_origin=seg_id,
        history=seg_history,
    )
    row = saved_st.to_dict()
    row["status"] = "stopped"
    row["started_at"] = 1798304700.0
    row["updated_at"] = 1798304802.0
    (runs_dir / f"{seg_id}.json").write_text(json.dumps(row, ensure_ascii=False))

    st_resumed = p.ProduceState("run16-w9-resumed", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    p._restore_training_menu(tmp_path, st_resumed, seg_id, (view1, view2))
    assert st_resumed.tokubetsu_target_card == "存在感+"
    assert st_resumed.tokubetsu_target_option == "好調コスト値-"
    assert st_resumed.tokubetsu_pending_cost == 40
    fake_run_resume = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame3.copy()),
        step=lambda _msg: asyncio.sleep(0),
        campaign_estimates={},
    )
    asyncio.run(debit.authorize_async(fake_run_resume, st_resumed, view1, view2, frame2.copy(), 16, first_frame=frame1.copy()))
    rep_resumed = asyncio.run(p._scout_live_scene(fake_run_resume, view2, st_resumed, 16, guard))
    assert rep_resumed["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert rep_resumed["planned_tap"]["reason"] == reason
    dec_resumed = guard.check_training(
        view2,
        rep_resumed["planned_tap"]["label"],
        rep_resumed["planned_tap"]["reason"],
        tuple(rep_resumed["planned_tap"]["point"]),
        st_resumed,
        CONFIG.data,
    )
    assert dec_resumed["decision"] == "allow"

    # 5. Stale authorization & same-frame / blank-glyph authorization still fail closed.
    btn = debit.verify(view1, st_live, step, frame1)
    assert btn is not None and btn.text == "実行する"
    st_live.training_authorization = (view1.ts - 1.0, btn.centre, zero_box)
    rep_stale = asyncio.run(debit.plan(fake_run_resume, view1, st_live, {"parsed": {}}))
    assert rep_stale["planned_tap"] is None
    assert rep_stale["recommendation"]["best"]["reason"] == "fresh training receipt required"
    with pytest.raises(ValueError, match="cost icon was not stable"):
        debit.authorize(st_live, view1, view2, frame1, 16, first_frame=frame1)
    with pytest.raises(ValueError, match="unverified training debit or effect"):
        debit.authorize(st_live, view1, view2, blank_frame, 16, first_frame=frame1)

    # 6. Fail-closed negative mutations: payment, option, effect, and flag icon tampering.
    mutations = [
        ("wrong_cost", lambda els: [replace(e, text="50") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_option", lambda els: [replace(e, text="スキルカード強化追加") if e.text == "好調コスト値-" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="100") if e.kind == "button" and e.text == "110" else e for e in els]),
        ("wrong_debit_projection", lambda els: [replace(e, text="-50") if e.text == "-40" else e for e in els]),
        ("wrong_effect_digit", lambda els: [replace(e, text="集中+6") if e.text == "集中+5" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view1, elements=mut(view1.elements))
        assert debit.verify(bad_view, st_live, step, frame1) is None, f"verify allowed {label_mut}"
        st_live.training_execution = (bad_view.ts, btn.centre, reason, zero_box)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st_live, CONFIG.data)

    # Guard must still reject missing 重複不可 (zero_tile requires unique flag) and wrong flag icon レッスン中1回.
    for label_mut, mut in (
        ("missing_unique_flag", lambda els: [e for e in els if e.text != "重複不可"]),
        ("wrong_once_flag_icon", lambda els: [replace(e, text="レッスン中1回") if e.text == "重複不可" else e for e in els]),
    ):
        bad_view = replace(view1, elements=mut(view1.elements))
        st_live.training_execution = (bad_view.ts, btn.centre, reason, zero_box)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st_live, CONFIG.data)


def test_run16_w9_miwaku_maxed_card_slot_shift_live_and_resume(monkeypatch, tmp_path):
    """Wave 57E (Live Run #16 W9): customizing a maxed card (`存在感+`, max=1) at slot [6, 6]
    vacates that customizable grid slot on `一覧に戻る`, shifting `魅惑の視線+` into [6, 6].
    `ProduceGuard.check_training` must allow `魅惑の視線+` (live & post-restore) while still
    blocking unmaxed same-visit slot collisions, unconfirmed receipts, and tampered modals."""
    import asyncio
    import copy
    from types import SimpleNamespace
    from gk.agent import produce_guard

    if not debit.typed_guard():
        pytest.skip("needs typed training release")

    sonzaikan_var = {
        "effects": [{"kind": "value", "line": "好調消費1ターン", "to": "好調消費0ターン"}],
        "source": "master",
        "picks": ["好調コスト値-"],
        "pick_counts": [1, 0],
    }
    miwaku_var = {
        "effects": [{"kind": "value", "line": "集中消費3", "to": "集中消費2"}],
        "source": "master",
        "picks": ["集中コスト値-"],
        "pick_counts": [1, 0],
    }

    def make_view(ts: float):
        return p._as_view({
            "ts": ts,
            "elements": [
                {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-40", "state": "secondary"},
                {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
                {"kind": "text", "box": [0.387, 0.2792, 0.2259, 0.025], "text": "集中コスト値-"},
                {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "40"},
                {"kind": "button", "box": [0.0741, 0.6604, 0.4926, 0.075], "text": "110", "state": "secondary"},
                {"kind": "button", "box": [0.5667, 0.6604, 0.3593, 0.075], "text": "70", "state": "secondary"},
                {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
                {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
                {"kind": "text", "box": [0.4593, 0.0521, 0.1352, 0.0281], "text": "45/45"},
                {"kind": "text", "box": [0.413, 0.0948, 0.0241, 0.0125], "text": "P"},
                {"kind": "text", "box": [0.5037, 0.0813, 0.1056, 0.0365], "text": "110"},
                {"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
                {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
                {"kind": "text", "box": [0.2889, 0.4021, 0.2315, 0.0281], "text": "魅惑の視線+"},
                {"kind": "text", "box": [0.3574, 0.4271, 0.1685, 0.0281], "text": "集中消費2"},
                {"kind": "text", "box": [0.4185, 0.4573, 0.2333, 0.025], "text": "絶好調5タン"},
                {"kind": "text", "box": [0.4222, 0.4844, 0.3315, 0.0271], "text": "消費体力減少5ターン"},
                {"kind": "text", "box": [0.3648, 0.5115, 0.4815, 0.0281], "text": "スキルカード使用数追加+1"},
                {"kind": "text", "box": [0.2944, 0.5417, 0.3685, 0.024], "text": "重複不可レッスン中1回"},
                {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
                {"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュー>設定」からいつでも変更できます。"},
                {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
                {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "魅惑の視線"},
            ],
        })

    view1 = make_view(1798310373.0)
    view2 = make_view(1798310374.0)
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    w9_history = [
        {
            "week": 9, "screen": "week_schedule", "p_points": 150, "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {"kind": "select_custom_card", "target": "存在感+", "option": "好調コスト値-", "slot": [6, 6]}},
            "planned_tap": {"label": "存在感", "point": [0.612, 0.552]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 150, "dry_run": False,
            "recommendation": {"best": {"kind": "confirm_customize", "target": "存在感+", "option": "好調コスト値-", "cost": 40, "variant": copy.deepcopy(sonzaikan_var)}},
            "planned_tap": {"label": "実行する", "point": [0.697, 0.906]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "存在感+", "cost": 40, "balance": 110}},
            "planned_tap": {"label": "存在感+をカスタマイズしました", "point": [0.437, 0.772]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "cancel_custom_picker", "target": "存在感+"}},
            "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "select_custom_card", "target": "魅惑の視線+", "option": "集中コスト値-", "cost": 40, "slot": [6, 6]}},
            "planned_tap": {"label": "魅惑の視線", "point": [0.611, 0.552]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "tap_customize", "target": "魅惑の視線+", "option": "集中コスト値-", "cost": 40, "slot": [6, 6]}},
            "planned_tap": {"label": "カスタマイズ", "point": [0.501, 0.848]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "select_custom_option", "target": "魅惑の視線+", "option": "集中コスト値-", "cost": 40, "variant": copy.deepcopy(miwaku_var)}},
            "planned_tap": {"label": "集中コスト値-", "point": [0.194, 0.654]},
        },
        {
            "week": 9, "screen": "consult", "p_points": 110, "dry_run": False,
            "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "魅惑の視線+", "option": "集中コスト値-", "cost": 40, "variant": copy.deepcopy(miwaku_var)}},
            "planned_tap": {"label": "実行する", "point": [0.690, 0.847]},
        },
    ]

    # 1. Live-in-session check.
    st_live = p.ProduceState(
        run_id="run16-w9b-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=110,
        stats={"vo": 253, "da": 841, "vi": 906},
        deck=["存在感+", "魅惑の視線+", "楽観的+"],
        items=[],
        drinks=[],
        campaign_origin="run16-origin",
        custom_cards={"存在感+": copy.deepcopy(sonzaikan_var)},
        custom_card_slots={"存在感+": [6, 6]},
        custom_receipts={"存在感+": {"variant": copy.deepcopy(sonzaikan_var), "slot": [6, 6], "copies": 1}},
        tokubetsu_customize_count=1,
        tokubetsu_target_card="魅惑の視線+",
        tokubetsu_selected_slot=[6, 6],
        tokubetsu_target_option="集中コスト値-",
        tokubetsu_pending_cost=40,
        tokubetsu_pending_variant=copy.deepcopy(miwaku_var),
        prior_history=copy.deepcopy(w9_history),
    )
    step = debit.quoted_step(st_live)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 449.31))
    reason = "confirm verified training at 40P 魅惑の視線+ 集中コスト値- 1,0"
    guard = produce_guard.ProduceGuard()
    fake_run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        step=lambda _msg: asyncio.sleep(0),
        campaign_estimates={},
    )
    asyncio.run(debit.authorize_async(fake_run, st_live, view1, view2, object(), 16, first_frame=object()))
    rep_live = asyncio.run(p._scout_live_scene(fake_run, view2, st_live, 16, guard))
    assert rep_live["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert rep_live["planned_tap"]["reason"] == reason
    dec_live = guard.check_training(
        view2,
        rep_live["planned_tap"]["label"],
        rep_live["planned_tap"]["reason"],
        tuple(rep_live["planned_tap"]["point"]),
        st_live,
        CONFIG.data,
    )
    assert dec_live["decision"] == "allow"

    # 2. Post-campaign_state.restore + _restore_training_menu check.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    seg_id = "20261226-183809-test-w9b"
    saved_st = copy.deepcopy(st_live)
    saved_st.run_id = seg_id
    saved_st.campaign_origin = seg_id
    saved_st.tokubetsu_target_card = None
    saved_st.tokubetsu_selected_slot = None
    saved_st.tokubetsu_target_option = None
    saved_st.tokubetsu_pending_cost = None
    saved_st.tokubetsu_pending_variant = None
    saved_st.history = copy.deepcopy(w9_history)
    saved_st.prior_history = []
    row = saved_st.to_dict()
    row["status"] = "guard_blocked"
    row["started_at"] = 1798310289.0
    row["updated_at"] = 1798310347.0
    (runs_dir / f"{seg_id}.json").write_text(json.dumps(row, ensure_ascii=False))

    st_resumed = p.ProduceState("run16-w9b-resumed", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    p._restore_training_menu(tmp_path, st_resumed, seg_id, (view1, view2))
    assert st_resumed.tokubetsu_target_card == "魅惑の視線+"
    assert st_resumed.tokubetsu_selected_slot == [6, 6]
    asyncio.run(debit.authorize_async(fake_run, st_resumed, view1, view2, object(), 16, first_frame=object()))
    rep_resumed = asyncio.run(p._scout_live_scene(fake_run, view2, st_resumed, 16, guard))
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    dec_resumed = guard.check_training(
        view2,
        rep_resumed["planned_tap"]["label"],
        rep_resumed["planned_tap"]["reason"],
        tuple(rep_resumed["planned_tap"]["point"]),
        st_resumed,
        CONFIG.data,
    )
    assert dec_resumed["decision"] == "allow"

    # 3. Fail-closed negative mutations.
    btn = debit.verify(view2, st_live, step, object())
    assert btn is not None and btn.text == "実行する"

    # 3a. Unmaxed card (`楽観的+`, max=2, pick_counts=[1, 0]) still occupies [6, 6] in the same visit.
    rakkanteki_step = next(s for s in p._training_steps("楽観的+", st_live) if s["option_label"] == "パラメータ追加")
    st_unmaxed = copy.deepcopy(st_live)
    st_unmaxed.custom_cards = {"楽観的+": copy.deepcopy(rakkanteki_step["record"])}
    st_unmaxed.custom_card_slots = {"楽観的+": [6, 6]}
    st_unmaxed.custom_receipts = {"楽観的+": {"variant": copy.deepcopy(rakkanteki_step["record"]), "slot": [6, 6], "copies": 1}}
    st_unmaxed.prior_history = [
        {**ev, "recommendation": {"best": {**ev["recommendation"]["best"], "target": "楽観的+"}}}
        if (ev.get("recommendation") or {}).get("best", {}).get("target") == "存在感+"
        else ev
        for ev in copy.deepcopy(w9_history)
    ]
    st_unmaxed.training_execution = (view2.ts, btn.centre, reason)
    with pytest.raises(produce_guard.GuardBlocked, match="training receipt conflicts with slot"):
        guard.check_training(view2, btn.text, reason, btn.centre, st_unmaxed, CONFIG.data)

    # 3b. Maxed card at [6, 6] without confirmed receipt still blocks.
    for mut_name, mut_st in [
        ("missing_receipt", lambda s: setattr(s, "custom_receipts", {})),
        ("wrong_receipt_copies", lambda s: s.custom_receipts["存在感+"].__setitem__("copies", 2)),
        ("corrupted_pick_counts", lambda s: (
            s.custom_cards["存在感+"].__setitem__("pick_counts", [0, 0]),
            s.custom_receipts["存在感+"]["variant"].__setitem__("pick_counts", [0, 0]),
        )),
        ("target_in_slots", lambda s: s.custom_card_slots.__setitem__("魅惑の視線+", [2, 6])),
        ("target_in_receipts", lambda s: s.custom_receipts.__setitem__("魅惑の視線+", {"variant": copy.deepcopy(miwaku_var), "slot": [2, 6], "copies": 1})),
    ]:
        bad_st = copy.deepcopy(st_live)
        mut_st(bad_st)
        bad_st.training_execution = (view2.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked, match="training receipt conflicts with slot"):
            guard.check_training(view2, btn.text, reason, btn.centre, bad_st, CONFIG.data)

    # 3c. Receipt tampering still blocks fail-closed.
    for mut in (
        lambda els: [replace(e, text="70") if e.kind == "text" and e.text == "40" else e for e in els],
        lambda els: [replace(e, text="100") if e.kind == "button" and e.text == "110" else e for e in els],
        lambda els: [replace(e, text="集中消費1") if e.text == "集中消費2" else e for e in els],
    ):
        bad_view = replace(view2, elements=mut(view2.elements))
        st_live.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, btn.text, reason, btn.centre, st_live, CONFIG.data)


def test_w17_corroborated_title_ocr_drop_small_kana_passes_and_fails_closed(monkeypatch, tmp_path):
    """Wave 57J: W17 `カスタマイズ実行確認` reconciles a 1-char dropped small kana (`シプレヒコール+`)
    to `シュプレヒコール+` only when strictly corroborated by card tile `ref`, exact single `+`
    suffix, <=1-edit distance, and unique card_db match; all tamper/mismatch cases fail closed."""
    import copy
    from gk.agent import produce_guard

    elements = [
        {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-40", "state": "secondary"},
        {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
        {"kind": "text", "box": [0.387, 0.2792, 0.2259, 0.025], "text": "集中コスト値-"},
        {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.025], "text": "40"},
        {"kind": "button", "box": [0.0741, 0.6604, 0.4148, 0.075], "text": "490", "state": "secondary"},
        {"kind": "button", "box": [0.4889, 0.6604, 0.1444, 0.075], "text": "→", "state": "secondary"},
        {"kind": "button", "box": [0.6333, 0.6604, 0.2926, 0.075], "text": "450", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
        {"kind": "text", "box": [0.4593, 0.0521, 0.1352, 0.0281], "text": "45/45"},
        {"kind": "text", "box": [0.5074, 0.0833, 0.0981, 0.0312], "text": "490"},
        {"kind": "text", "box": [0.0852, 0.2188, 0.8204, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
        {"kind": "text", "box": [0.0759, 0.3563, 0.1204, 0.0302], "text": "実行後"},
        {"kind": "text", "box": [0.2944, 0.4021, 0.3426, 0.0281], "text": "シプレヒコール+"},
        {"kind": "text", "box": [0.3556, 0.4271, 0.1704, 0.0281], "text": "集中消費1"},
        {"kind": "text", "box": [0.3185, 0.4531, 0.263, 0.0302], "text": "パラメータ+6"},
        {"kind": "text", "box": [0.3667, 0.4854, 0.2537, 0.025], "text": "好調3ターン"},
        {"kind": "text", "box": [0.363, 0.5115, 0.4815, 0.0281], "text": "スキルカード使用数追加+1"},
        {"kind": "text", "box": [0.2926, 0.5417, 0.1426, 0.025], "text": "重複不可"},
        {"kind": "text", "box": [0.3574, 0.7708, 0.3148, 0.024], "text": "次回以降表示しない"},
        {"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュ>設定」からいつでも変更できます。"},
        {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115]},
        {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "シュプレヒコール",
         "ref": {"kind": "card", "id": 126}, "score": 0.934},
    ]
    view1 = p._as_view({"elements": elements, "ts": 1000.0})
    view2 = replace(view1, ts=1000.5)
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))

    st = p.ProduceState("run16-w17-test", scenario="初", difficulty="legend",
                        idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    st.campaign_origin = "run16-w17-test"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.p_points = 490
    st.deck = ["シュプレヒコール+", "楽観的+"]
    st.tokubetsu_target_card = "シュプレヒコール+"
    st.tokubetsu_selected_slot = [2, 6]
    step = next(s for s in p._training_steps("シュプレヒコール+", st) if s["option_label"] == "集中コスト値-")
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_cost = step["cost"]
    st.tokubetsu_pending_variant = copy.deepcopy(step["record"])
    w17_history = [
        {"week": 17, "screen": "consult", "p_points": 490, "dry_run": False,
         "planned_tap": {"label": "シュプレヒコール+", "point": [0.2, 0.6]},
         "recommendation": {"best": {"kind": "select_custom_card", "target": "シュプレヒコール+",
                                     "slot": [2, 6], "option": "集中コスト値-", "cost": 40}}},
        {"week": 17, "screen": "consult", "p_points": 490, "dry_run": False,
         "planned_tap": {"label": "カスタマイズ", "point": [0.69, 0.85]},
         "recommendation": {"best": {"kind": "tap_customize", "target": "シュプレヒコール+",
                                     "slot": [2, 6], "option": "集中コスト値-", "cost": 40}}},
        {"week": 17, "screen": "consult", "p_points": 490, "dry_run": False,
         "planned_tap": {"label": "集中コスト値-", "point": [0.35, 0.52]},
         "recommendation": {"best": {"kind": "select_custom_option", "target": "シュプレヒコール+",
                                     "option": "集中コスト値-", "cost": 40,
                                     "variant": copy.deepcopy(step["record"])}}},
        {"week": 17, "screen": "consult", "p_points": 490, "dry_run": False,
         "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
         "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "シュプレヒコール+",
                                     "option": "集中コスト値-", "cost": 40,
                                     "variant": copy.deepcopy(step["record"])}}},
    ]
    st.prior_history = copy.deepcopy(w17_history)
    monkeypatch.setattr(p, "_rank_training", lambda *a, **kw: (step, 629.0))

    # 1. Positive live-in-session check: receipt_lines, verify, authorize_async, _scout_live_scene, ProduceGuard.
    cleaned = debit.receipt_lines(view2)
    assert any(e.kind == "text" and e.text == "シュプレヒコール+" for e in cleaned.elements)
    fake_run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        scene=lambda *a, **kw: asyncio.sleep(0, result=view2),
        service=SimpleNamespace(reader=None),
    )
    guard = produce_guard.ProduceGuard()
    asyncio.run(debit.authorize_async(fake_run, st, view1, view2, object(), 16, first_frame=object()))
    rep = asyncio.run(p._scout_live_scene(fake_run, view2, st, 16, guard))
    assert rep["planned_tap"] and rep["planned_tap"]["label"] == "実行する"
    reason = rep["planned_tap"]["reason"]
    dec = guard.check_training(view2, rep["planned_tap"]["label"], reason, tuple(rep["planned_tap"]["point"]), st, CONFIG.data)
    assert dec["decision"] == "allow"

    # 2. Positive post-campaign_state.restore + _restore_training_menu check.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    seg_id = "20261226-220021-test-w17"
    saved = copy.deepcopy(st)
    saved.run_id = seg_id
    saved.campaign_origin = seg_id
    saved.tokubetsu_target_card = None
    saved.tokubetsu_selected_slot = None
    saved.tokubetsu_target_option = None
    saved.tokubetsu_pending_cost = None
    saved.tokubetsu_pending_variant = None
    saved.history = copy.deepcopy(w17_history)
    saved.prior_history = []
    row = saved.to_dict()
    row["status"] = "stopped"
    row["started_at"] = 1798322700.0
    row["updated_at"] = 1798322766.0
    (runs_dir / f"{seg_id}.json").write_text(json.dumps(row, ensure_ascii=False))

    st_resumed = p.ProduceState("run16-w17-resumed", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    p._restore_training_menu(tmp_path, st_resumed, seg_id, (view1, view2))
    assert st_resumed.tokubetsu_target_card == "シュプレヒコール+"
    assert st_resumed.tokubetsu_selected_slot == [2, 6]
    asyncio.run(debit.authorize_async(fake_run, st_resumed, view1, view2, object(), 16, first_frame=object()))
    rep_resumed = asyncio.run(p._scout_live_scene(fake_run, view2, st_resumed, 16, guard))
    assert rep_resumed["planned_tap"] and rep_resumed["planned_tap"]["label"] == "実行する"
    dec_resumed = guard.check_training(
        view2,
        rep_resumed["planned_tap"]["label"],
        rep_resumed["planned_tap"]["reason"],
        tuple(rep_resumed["planned_tap"]["point"]),
        st_resumed,
        CONFIG.data,
    )
    assert dec_resumed["decision"] == "allow"

    # 3. Fail-closed negative mutations (both verify() and Rust guard_check_training must block).
    exec_el = debit._only(view2, "実行する")
    assert exec_el is not None
    negative_mutations = [
        ("missing_plus_corrupted", lambda els: [replace(e, text="シプレヒコール") if e.text == "シプレヒコール+" else e for e in els]),
        ("missing_plus_exact", lambda els: [replace(e, text="シュプレヒコール") if e.text == "シプレヒコール+" else e for e in els]),
        ("double_plus", lambda els: [replace(e, text="シプレヒコール++") if e.text == "シプレヒコール+" else e for e in els]),
        ("missing_tile_ref", lambda els: [replace(e, ref=None) if e.kind == "tile" else e for e in els]),
        ("empty_tile_ref", lambda els: [replace(e, ref={}) if e.kind == "tile" else e for e in els]),
        ("drink_tile_ref", lambda els: [replace(e, ref={"kind": "drink", "id": 126}) if e.kind == "tile" else e for e in els]),
        ("none_tile_ref_id", lambda els: [replace(e, ref={"kind": "card", "id": None}) if e.kind == "tile" else e for e in els]),
        ("bool_tile_ref_id", lambda els: [replace(e, ref={"kind": "card", "id": True}) if e.kind == "tile" else e for e in els]),
        ("neg_tile_ref_id", lambda els: [replace(e, ref={"kind": "card", "id": -1}) if e.kind == "tile" else e for e in els]),
        ("mismatched_tile_card", lambda els: [replace(e, text="楽観的", ref={"kind": "card", "id": 5}) if e.kind == "tile" else e for e in els]),
        ("wrong_card_title", lambda els: [replace(e, text="楽観的+") if e.text == "シプレヒコール+" else e for e in els]),
        ("truncated_title_dist_gt_1", lambda els: [replace(e, text="シプレヒコ+") if e.text == "シプレヒコール+" else e for e in els]),
        ("wrong_option", lambda els: [replace(e, text="スキルカード強化追加") if e.text == "集中コスト値-" else e for e in els]),
        ("wrong_fee", lambda els: [replace(e, text="70") if e.kind == "text" and e.text == "40" else e for e in els]),
        ("wrong_balance", lambda els: [replace(e, text="440") if e.kind == "button" and e.text == "450" else e for e in els]),
        ("wrong_effect", lambda els: [replace(e, text="集中消費2") if e.text == "集中消費1" else e for e in els]),
    ]
    for label, mutate in negative_mutations:
        bad_view = replace(view2, elements=mutate(view2.elements))
        assert debit.verify(bad_view, st, step, object()) is None, f"verify should block: {label}"
        st.training_execution = (bad_view.ts, exec_el.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, exec_el.text, reason, exec_el.centre, st, CONFIG.data)

    # 4. Stale/blank frame (`tile_evidence` returns None) must still fail closed.
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: None)
    assert debit.verify(view2, st, step, object()) is None


def test_stacked_modal_and_collect_accept_in_tile_stamina_cost_badge_and_fail_closed(monkeypatch):
    """Wave 58P: On `カスタマイズ実行確認` and completion receipt for stacked `ファンシーチャーム+`
    ([1,0,0] -> [1,0,1], `好印象+`, 40P, 290 -> 250), a single unstyled `-4` stamina heart inside
    the card tile's bottom-right corner normalizes to `4` for Rust `guard_check_training` and is
    ignored by `collect()`; floating, `P`-suffixed, wrong-cost, button, or duplicate badges fail closed."""
    import copy
    from gk.agent import produce_guard

    prior_variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }
    st = p.ProduceState(
        "run18-w9-modal-test",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    st.campaign_origin = "run18-w9-modal-test"
    st.week = 9
    st.midterm_week = 10
    st.total_weeks = 18
    st.p_points = 290
    st.deck = ["ファンシーチャーム+", "アピールの基本"]
    st.custom_cards = {"ファンシーチャーム+": copy.deepcopy(prior_variant)}
    st.custom_card_slots = {"ファンシーチャーム+": [6, 7]}
    st.custom_receipts = {
        "ファンシーチャーム+": {
            "variant": copy.deepcopy(prior_variant),
            "slot": [6, 7],
            "copies": 1,
        },
    }
    st.tokubetsu_customize_count = 1
    st.tokubetsu_target_card = "ファンシーチャーム+"
    st.tokubetsu_selected_slot = [6, 7]
    step = next(s for s in p._training_steps("ファンシーチャーム+", st) if s["option_label"] == "好印象+")
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_cost = step["cost"]
    st.tokubetsu_pending_variant = copy.deepcopy(step["record"])
    st.prior_history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "week": 9,
            "screen": "consult",
            "p_points": 290,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "ack_custom_receipt",
                    "target": "ファンシーチャーム+",
                    "cost": 70,
                    "balance": 290,
                },
            },
            "planned_tap": {"label": "ファンシーチャーム+をカスタマイズしました", "point": [0.5, 0.78]},
        },
    ]

    tile_box = (0.08, 0.50, 0.20, 0.115)
    stamina_box = (
        tile_box[0] + 0.7545 * tile_box[2],
        tile_box[1] + 0.781 * tile_box[3],
        0.1816 * tile_box[2],
        0.136 * tile_box[3],
    )

    def _modal_view(stamina_els: list[p.El]) -> p.View:
        return p.View(
            [
                p.El("button", (0.2352, 0.075, 0.1519, 0.0292), "-40", "secondary"),
                p.El("text", (0.45, 0.075, 0.10, 0.03), "290"),
                p.El("button", (0.25, 0.20, 0.50, 0.04), "カスタマイズ実行確認", "secondary"),
                p.El("text", (0.10, 0.27, 0.80, 0.03), "Pポイントを消費して以下のカスタマイズを実行します"),
                p.El("button", (0.36, 0.33, 0.28, 0.06), "好印象+", "primary"),
                p.El("text", (0.46, 0.40, 0.08, 0.03), "40"),
                p.El("text", (0.45, 0.45, 0.10, 0.03), "実行後"),
                p.El("tile", tile_box, "ファンシーチャーム", tile_class="card", ref={"kind": "card", "id": 172}),
                p.El("text", (0.30, 0.50, 0.38, 0.027), "ファンシーチャーム+"),
                p.El("text", (0.30, 0.535, 0.40, 0.025), "レッスン開始時手札に入る"),
                p.El("text", (0.30, 0.565, 0.17, 0.025), "好印象+6"),
                p.El("text", (0.30, 0.595, 0.50, 0.025), "以降、メンタルスキルカード使用"),
                p.El("text", (0.30, 0.625, 0.30, 0.025), "時、好印象+1"),
                p.El("text", (0.30, 0.655, 0.37, 0.024), "重複不可レッスン中1回"),
                p.El("button", (0.32, 0.72, 0.10, 0.035), "290", "secondary"),
                p.El("button", (0.47, 0.72, 0.06, 0.035), "→", "secondary"),
                p.El("button", (0.58, 0.72, 0.10, 0.035), "250", "secondary"),
                p.El("button", (0.15, 0.80, 0.30, 0.06), "キャンセル", "secondary"),
                p.El("button", (0.55, 0.80, 0.30, 0.06), "実行する", "primary"),
                *stamina_els,
            ],
            1798351220.0,
        )

    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    guard = produce_guard.ProduceGuard()
    reason = "confirm verified training at 40P ファンシーチャーム+ 好印象+ 1,0,1"

    # 1. Positive: in-tile `-4` normalizes to `4` and passes both verify() and ProduceGuard.
    ok_view = _modal_view([p.El("text", stamina_box, "-4")])
    cleaned = debit.receipt_lines(ok_view)
    badge, = (e for e in cleaned.elements if e.kind == "text" and e.text == "4")
    # Wave 72M trims the minus sign, leaving the right-aligned digit.
    x, y, w, h = stamina_box
    assert badge.box == pytest.approx((x + w / 2, y, w / 2, h))
    exec_el = debit.verify(ok_view, st, step, object())
    assert exec_el is not None and exec_el.text == "実行する"
    st.training_execution = (ok_view.ts, exec_el.centre, reason)
    dec = guard.check_training(ok_view, exec_el.text, reason, exec_el.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # 2. Fail-closed negatives: outside tile, P-suffixed, wrong stamina, button, duplicate.
    for label, bad_stamina in (
        ("outside_tile", [p.El("text", (0.31, stamina_box[1], stamina_box[2], stamina_box[3]), "-4")]),
        ("p_suffix", [p.El("text", stamina_box, "-4P")]),
        ("wrong_stamina", [p.El("text", stamina_box, "-7")]),
        ("button_kind", [p.El("button", stamina_box, "-4", "secondary")]),
        ("duplicate", [
            p.El("text", stamina_box, "-4"),
            p.El("text", (tile_box[0] + 0.70 * tile_box[2], tile_box[1] + 0.72 * tile_box[3], stamina_box[2], stamina_box[3]), "-4"),
        ]),
    ):
        bad_view = _modal_view(bad_stamina)
        assert debit.verify(bad_view, st, step, object()) is None, f"verify should block: {label}"
        st.training_execution = (bad_view.ts, exec_el.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, exec_el.text, reason, exec_el.centre, st, CONFIG.data)

    # 3. Completion popup `collect()` ignores a single verified in-tile `-4`, fails closed on floating `-4`.
    st_collect = copy.deepcopy(st)
    st_collect.custom_cards["ファンシーチャーム+"] = copy.deepcopy(step["record"])
    st_collect.history = [
        {
            "week": 9,
            "screen": "consult",
            "p_points": 290,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_customize",
                    "target": "ファンシーチャーム+",
                    "option": "好印象+",
                    "variant": copy.deepcopy(step["record"]),
                    "cost": 40,
                },
            },
            "planned_tap": {"label": "実行する", "point": [0.70, 0.83]},
        },
    ]

    def _collect_view(extra_el: p.El) -> p.View:
        return p.View(
            [
                p.El("button", (0.2352, 0.075, 0.1519, 0.0292), "-40", "secondary"),
                p.El("text", (0.45, 0.075, 0.10, 0.03), "290"),
                p.El("tile", tile_box, "ファンシーチャーム", tile_class="card"),
                p.El("text", (0.20, 0.75, 0.60, 0.03), "ファンシーチャーム+をカスタマイズしました"),
                extra_el,
            ],
            1798351225.0,
        )

    rep_ok = debit.collect(_collect_view(p.El("text", stamina_box, "-4")), copy.deepcopy(st_collect))
    assert rep_ok["planned_tap"] is not None
    assert rep_ok["recommendation"]["best"]["kind"] == "ack_custom_receipt"
    assert rep_ok["recommendation"]["best"]["balance"] == 250

    rep_bad = debit.collect(
        _collect_view(p.El("text", (0.31, stamina_box[1], stamina_box[2], stamina_box[3]), "-4")),
        copy.deepcopy(st_collect),
    )
    assert rep_bad["planned_tap"] is None
    assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"


def test_run18_w9_merged_top_left_p_button_allows_and_fails_closed(monkeypatch):
    """Wave 58Q: On `カスタマイズ実行確認` for `ファンシーチャーム+` ([1,0,0] -> [1,0,1], `好印象+`,
    40P, 290 -> 250), a single blurred top-left merged secondary button (`特別指導` + `-40` + `P`)
    whose OCR dropped `-40` leaving only `"P"` misaligned with the top-center HUD balance is
    dropped by `receipt_lines()` so `ProduceGuard.check_training()` allows `実行する`, while
    right-side, duplicate, primary, text-kind, detached, non-overlapping, wrong-debit, and
    modal-mismatch variants all fail closed."""
    import copy
    from gk.agent import produce_guard

    prior_variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }
    st = p.ProduceState(
        "run18-w9b-guard-test",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    st.campaign_origin = "run18-w9b-guard-test"
    st.week = 9
    st.midterm_week = 10
    st.total_weeks = 18
    st.p_points = 290
    st.deck = ["ファンシーチャーム+", "アピールの基本"]
    st.custom_cards = {"ファンシーチャーム+": copy.deepcopy(prior_variant)}
    st.custom_card_slots = {"ファンシーチャーム+": [6, 7]}
    st.custom_receipts = {
        "ファンシーチャーム+": {
            "variant": copy.deepcopy(prior_variant),
            "slot": [6, 7],
            "copies": 1,
        },
    }
    st.tokubetsu_customize_count = 1
    st.tokubetsu_target_card = "ファンシーチャーム+"
    st.tokubetsu_selected_slot = [6, 7]
    step = next(s for s in p._training_steps("ファンシーチャーム+", st) if s["option_label"] == "好印象+")
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_cost = step["cost"]
    st.tokubetsu_pending_variant = copy.deepcopy(step["record"])
    st.prior_history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "week": 9,
            "screen": "consult",
            "p_points": 290,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "ack_custom_receipt",
                    "target": "ファンシーチャーム+",
                    "cost": 70,
                    "balance": 290,
                },
            },
            "planned_tap": {"label": "ファンシーチャーム+をカスタマイズしました", "point": [0.5, 0.78]},
        },
    ]

    def _w9b_view(top_els: list[p.El], *, include_hud: bool = True, overrides: dict[str, str] | None = None) -> p.View:
        els = [
            *top_els,
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", "secondary"),
            p.El("text", (0.4074, 0.3198, 0.0352, 0.0187), "P"),
            p.El("text", (0.4315, 0.2792, 0.1352, 0.026), "好印象+"),
            p.El("text", (0.4889, 0.3167, 0.0593, 0.025), "40"),
            p.El("button", (0.0741, 0.6604, 0.4852, 0.075), "290", "secondary"),
            p.El("button", (0.5593, 0.6604, 0.3667, 0.075), "250", "secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", "primary"),
            p.El("text", (0.4556, 0.0531, 0.1389, 0.026), "36/36"),
            *(
                [p.El("text", (0.5056, 0.0844, 0.1019, 0.0312), "290")]
                if include_hud
                else []
            ),
            p.El("text", (0.0852, 0.2188, 0.8222, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"),
            p.El("text", (0.0741, 0.3573, 0.1222, 0.0302), "実行後"),
            p.El("text", (0.2926, 0.399, 0.3852, 0.0302), "ファンシーチャーム+"),
            p.El("text", (0.2963, 0.4281, 0.4056, 0.0271), "レッスン開始時手札に入る", badge=True),
            p.El("text", (0.363, 0.4531, 0.2204, 0.0312), "好印象+6"),
            p.El("text", (0.3167, 0.4823, 0.587, 0.0312), "以降、Mメンタルスキルカード使"),
            p.El("text", (0.2926, 0.5125, 0.0963, 0.0271), "用時、"),
            p.El("text", (0.45, 0.5115, 0.1648, 0.0292), "好印象+1"),
            p.El("text", (0.2907, 0.5385, 0.3759, 0.0292), "重複不可レッスン中1回"),
            p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            p.El("text", (0.187, 0.8083, 0.6278, 0.026), "「メニュ>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), "ファンシーチャーム", tile_class="card", ref={"kind": "card", "id": 172}),
        ]
        if overrides:
            els = [replace(e, text=overrides[e.text]) if e.text in overrides else e for e in els]
        return p.View(els, 1798352582.4852757)

    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    guard = produce_guard.ProduceGuard()
    reason = "confirm verified training at 40P ファンシーチャーム+ 好印象+ 1,0,1"
    merged_p = p.El("button", (0.0556, 0.025, 0.3963, 0.099), "P", "secondary")
    merged_star = p.El("button", (0.0556, 0.025, 0.3963, 0.099), "*40 P", "secondary")

    # 1. Positive cases: live-blocked `"P"`, saved `"*40 P"`, and `"P"` with dropped HUD balance.
    for label, view in (
        ("merged_p_with_hud", _w9b_view([merged_p], include_hud=True)),
        ("merged_star_40_p", _w9b_view([merged_star], include_hud=True)),
        ("merged_p_no_hud", _w9b_view([merged_p], include_hud=False)),
    ):
        exec_el = debit.verify(view, st, step, object())
        assert exec_el is not None and exec_el.text == "実行する", label
        st.training_execution = (view.ts, exec_el.centre, reason)
        dec = guard.check_training(view, exec_el.text, reason, exec_el.centre, st, CONFIG.data)
        assert dec["decision"] == "allow", label

    # 2. Fail-closed negatives on above-header `"P"` geometry/state/duplication/wrong-debit.
    exec_centre = (0.5222 + 0.35 / 2, 0.8771 + 0.0583 / 2)
    for label, bad_top in (
        ("duplicate_p", [merged_p, p.El("button", (0.72, 0.05, 0.08, 0.03), "P", "secondary")]),
        ("right_side_p", [p.El("button", (0.72, 0.05, 0.15, 0.08), "P", "secondary")]),
        ("primary_p", [p.El("button", (0.0556, 0.025, 0.3963, 0.099), "P", "primary")]),
        ("text_kind_misaligned_p", [p.El("text", (0.0556, 0.025, 0.3963, 0.099), "P")]),
        ("detached_far_left_p", [p.El("button", (0.02, 0.025, 0.20, 0.099), "P", "secondary")]),
        ("non_overlapping_y_p", [p.El("button", (0.0556, 0.01, 0.3963, 0.06), "P", "secondary")]),
        ("wrong_debit_80p", [p.El("button", (0.0556, 0.025, 0.3963, 0.099), "*80 P", "secondary")]),
    ):
        bad_view = _w9b_view(bad_top, include_hud=True)
        st.training_execution = (bad_view.ts, exec_centre, reason)
        with pytest.raises(produce_guard.GuardBlocked, match="unverified training payment"), pytest.MonkeyPatch.context():
            guard.check_training(bad_view, "実行する", reason, exec_centre, st, CONFIG.data)

    # 3. Fail-closed negatives on modal payload (wrong card/option/fee/balance/effect/card-type).
    for label, overrides in (
        ("wrong_card", {"ファンシーチャーム+": "存在感+"}),
        ("wrong_option", {"好印象+": "開始時手札に入る"}),
        ("wrong_fee", {"40": "70"}),
        ("wrong_after_balance", {"250": "220"}),
        ("wrong_effect_digit", {"好印象+6": "好印象+7"}),
        ("wrong_card_type", {"以降、Mメンタルスキルカード使": "以降、Aアクティブスキルカード使"}),
    ):
        bad_view = _w9b_view([merged_p], include_hud=True, overrides=overrides)
        assert debit.verify(bad_view, st, step, object()) is None, label
        st.training_execution = (bad_view.ts, exec_centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, "実行する", reason, exec_centre, st, CONFIG.data)


def test_run18_w9_yumemigokochi_zero_cost_debit_and_guard(monkeypatch):
    """Wave 58R: Follow-up `カスタマイズ実行確認` modal for `ゆめみごこち+` (`好印象コスト値-`,
    `40P`, `250 -> 210`, `好印象消費0` omitted with `0` tile glyph) must pass `_measured_cost`,
    `verify`, `authorize`, `plan`, and Rust `guard_check_training`, while rejecting missing
    glyph, wrong effect, wrong cost, or missing `重複不可`."""
    import numpy as np
    from gk.agent import produce_guard, training

    st = p.ProduceState(
        run_id="run18-w9c-debit",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=250,
        deck=["ゆめみごこち+"],
        campaign_origin="origin-run18",
        history=[
            {
                "step": 1,
                "week": 9,
                "screen": "week_schedule",
                "p_points": 250,
                "dry_run": False,
                "recommendation": {"kind": "special_guidance"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.5]},
            },
        ],
    )
    st.tokubetsu_target_card = "ゆめみごこち+"
    st.tokubetsu_target_option = "好印象コスト値-"
    st.tokubetsu_selected_slot = [0, 0]
    st.tokubetsu_pending_cost = 40
    step = next(s for s in p._training_steps("ゆめみごこち+", st) if s["option_label"] == "好印象コスト値-")
    st.tokubetsu_pending_variant = step["record"]

    tile_box = (0.0722, 0.4406, 0.2037, 0.1146)
    zero_box = (0.2287, 0.5307, 0.0241, 0.0156)

    def _modal_view(
        ts: float = 1798354020.0,
        *,
        include_unique: bool = True,
        yaruki: str = "やる気+5",
        cost: str = "40",
        after_p: str = "210",
    ) -> p.View:
        els = [
            p.El("button", (0.28, 0.16, 0.44, 0.045), debit.HEADER, "secondary"),
            p.El("text", (0.10, 0.22, 0.80, 0.03), debit.PROMPT),
            p.El("button", (0.36, 0.28, 0.28, 0.05), "好印象コスト値-", "primary"),
            p.El("text", (0.47, 0.34, 0.06, 0.024), cost),
            p.El("text", (0.44, 0.39, 0.12, 0.025), "実行後"),
            p.El("tile", tile_box, "ゆめみごこち", tile_class="card", ref={"kind": "card", "id": 178}),
            p.El("text", (0.2296, 0.5312, 0.0222, 0.0146), "0"),
            p.El("text", (0.29, 0.445, 0.27, 0.028), "ゆめみごこち+"),
            p.El("text", (0.35, 0.485, 0.20, 0.028), yaruki),
            p.El("text", (0.35, 0.515, 0.46, 0.026), "şスキルカード使用数追加+1"),
            p.El("button", (0.18, 0.66, 0.18, 0.05), "250", "secondary"),
            p.El("button", (0.45, 0.66, 0.10, 0.05), "→", "secondary"),
            p.El("button", (0.64, 0.66, 0.18, 0.05), after_p, "secondary"),
            p.El("button", (0.12, 0.87, 0.35, 0.058), "キャンセル", "secondary"),
            p.El("button", (0.52, 0.87, 0.35, 0.058), "実行する", "primary"),
        ]
        if include_unique:
            els.append(p.El("text", (0.29, 0.555, 0.14, 0.022), "重複不可"))
        return p.View(els, ts)

    v1 = _modal_view(1798354020.0)
    v2 = _modal_view(1798354021.0)
    f1 = np.zeros((960, 540, 3), dtype=np.uint8)
    f2 = np.zeros((960, 540, 3), dtype=np.uint8)
    f3 = np.zeros((960, 540, 3), dtype=np.uint8)

    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "zero_cost_glyph", lambda f, _t: zero_box if f is not None and f.shape == (960, 540, 3) else None)
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 880.0))

    assert debit.provable_step("ゆめみごこち+", st, step) is True
    assert debit._measured_cost(v1, st, step, f1) == zero_box
    exec_el = debit.verify(v1, st, step, f1)
    assert exec_el is not None and exec_el.text == "実行する"

    debit.authorize(st, v1, v2, f2, 16, first_frame=f1)
    assert st.training_authorization == (v2.ts, exec_el.centre, zero_box)

    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f3))
    rep = asyncio.run(debit.plan(run, v2, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"
    assert st.training_execution[3] == zero_box

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(
        v2,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
        tuple(rep["planned_tap"]["point"]),
        st,
        CONFIG.data,
    )
    assert dec["decision"] == "allow"

    # Negative: missing zero_cost_glyph (None) is rejected by debit and Rust guard.
    assert debit._measured_cost(v1, st, step, None) is None
    assert debit.verify(v1, st, step, None) is None
    st.training_execution = (v2.ts, exec_el.centre, rep["planned_tap"]["reason"], None)
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(v2, "実行する", rep["planned_tap"]["reason"], exec_el.centre, st, CONFIG.data)

    # Negative: wrong remaining effect or wrong cost fails both debit.verify and Rust guard_check_training.
    for bad_v in (
        _modal_view(1798354022.0, yaruki="やる気+6"),
        _modal_view(1798354022.0, cost="50", after_p="200"),
    ):
        assert debit.verify(bad_v, st, step, f1) is None
        st.training_execution = (bad_v.ts, exec_el.centre, rep["planned_tap"]["reason"], zero_box)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_v, "実行する", rep["planned_tap"]["reason"], exec_el.centre, st, CONFIG.data)

    # Negative: missing 重複不可 fails Rust guard_check_training.
    bad_unique_v = _modal_view(1798354022.0, include_unique=False)
    st.training_execution = (bad_unique_v.ts, exec_el.centre, rep["planned_tap"]["reason"], zero_box)
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(bad_unique_v, "実行する", rep["planned_tap"]["reason"], exec_el.centre, st, CONFIG.data)


def test_run18_w9_yumemigokochi_live_modal_layout_and_guard(monkeypatch):
    """Wave 58S: Exact Run #18 W9 `カスタマイズ実行確認` live layout (`-40` above header,
    blurred HUD `2S0`/`250` + `P`, header sparkle `+`, merged pill `好印象コスト値- 40`,
    `250 -> 210`, `×キャンセル`, `実行する`, `ゆめみごこち+` + `0` tile glyph + `重複不可`,
    `「メ二ュ>設定」`) verifies and passes Rust `guard_check_training`, while rejecting
    conflicting debits, wrong price/balance/card, missing `0` glyph, and danger cues."""
    import numpy as np
    from gk.agent import produce_guard, training

    st = p.ProduceState(
        run_id="run18-w9d-debit",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        p_points=250,
        deck=["ゆめみごこち+", "オトメゴコロ+"],
        campaign_origin="origin-run18",
        history=[
            {
                "step": 1,
                "week": 9,
                "screen": "week_schedule",
                "p_points": 250,
                "dry_run": False,
                "recommendation": {"kind": "special_guidance"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.5]},
            },
        ],
    )
    st.tokubetsu_target_card = "ゆめみごこち+"
    st.tokubetsu_target_option = "好印象コスト値-"
    st.tokubetsu_selected_slot = [1, 1]
    st.tokubetsu_pending_cost = 40
    step = next(s for s in p._training_steps("ゆめみごこち+", st) if s["option_label"] == "好印象コスト値-")
    st.tokubetsu_pending_variant = step["record"]

    zero_box = (0.2306, 0.4917, 0.0241, 0.0151)

    def _live_modal(
        ts: float,
        *,
        hud_balance: str = "2S0",
        above_debit: str = "-40",
        pill_text: str = "好印象コスト値- 40",
        after_p: str = "210",
        card_title: str = "ゆめみごこち+",
        tile_text: str = "ゆめみごこち",
        include_sparkle: bool = True,
        extra: list[p.El] | None = None,
    ) -> p.View:
        els = [
            p.El("button", (0.0556, 0.025, 0.3963, 0.099), above_debit, "secondary"),
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), debit.HEADER, "secondary"),
            p.El("button", (0.3519, 0.2625, 0.2981, 0.0865), pill_text, "secondary"),
            p.El("button", (0.0741, 0.6604, 0.4185, 0.075), "250", "secondary"),
            p.El("button", (0.4926, 0.6604, 0.1389, 0.075), "→", "secondary"),
            p.El("button", (0.6315, 0.6604, 0.2944, 0.075), after_p, "secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", "primary"),
            p.El("text", (0.4556, 0.0531, 0.1389, 0.026), "36/36"),
            p.El("text", (0.4074, 0.0927, 0.0333, 0.0167), "P"),
            p.El("text", (0.5056, 0.0844, 0.1019, 0.0312), hud_balance),
            p.El("text", (0.0852, 0.2188, 0.8204, 0.0208), debit.PROMPT),
            p.El("text", (0.0741, 0.3573, 0.1222, 0.0302), "実行後"),
            p.El("text", (0.2944, 0.4031, 0.2667, 0.025), card_title),
            p.El("text", (0.4148, 0.426, 0.1667, 0.0312), "やる気+5"),
            p.El("text", (0.3648, 0.4573, 0.4796, 0.024), "スキルカード使用数追加+1"),
            p.El("text", (0.2315, 0.4927, 0.0241, 0.0135), "0"),
            p.El("text", (0.2926, 0.4875, 0.1389, 0.0219), "重複不可"),
            p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            p.El("text", (0.1852, 0.8083, 0.6296, 0.026), "「メ二ュ>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), tile_text, tile_class="card", ref={"kind": "card", "id": 178}),
        ]
        if include_sparkle:
            els.append(p.El("text", (0.0333, 0.1594, 0.0259, 0.0146), "+"))
        if extra:
            els.extend(extra)
        return p.View(els, ts)

    v1 = _live_modal(1798359144.41, hud_balance="250", include_sparkle=False)
    v2 = _live_modal(1798359146.30, hud_balance="2S0", include_sparkle=True)
    f1 = np.zeros((960, 540, 3), dtype=np.uint8)
    f2 = np.zeros((960, 540, 3), dtype=np.uint8)
    f3 = np.zeros((960, 540, 3), dtype=np.uint8)

    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "zero_cost_glyph", lambda f, _t: zero_box if f is not None and f.shape == (960, 540, 3) else None)
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 880.0))

    exec_el = debit.verify(v2, st, step, f2)
    assert exec_el is not None and exec_el.text == "実行する"
    debit.authorize(st, v1, v2, f2, 16, first_frame=f1)
    assert st.training_authorization == (v2.ts, exec_el.centre, zero_box)

    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f3))
    rep = asyncio.run(debit.plan(run, v2, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"
    reason = rep["planned_tap"]["reason"]
    assert reason == "confirm verified training at 40P ゆめみごこち+ 好印象コスト値- 1,0"

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(v2, "実行する", reason, exec_el.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # Negative fail-closed mutations must all be rejected by both verify() and check_training().
    for label, bad_view in (
        ("conflicting_debit", _live_modal(1798359147.0, above_debit="-50")),
        ("wrong_fee", _live_modal(1798359147.0, pill_text="好印象コスト値- 50")),
        ("wrong_after_balance", _live_modal(1798359147.0, after_p="220")),
        ("wrong_card", _live_modal(1798359147.0, card_title="オトメゴコロ+", tile_text="オトメゴコロ")),
        ("jewel_danger", _live_modal(1798359147.0, extra=[p.El("text", (0.30, 0.72, 0.40, 0.03), "ジュエルを消費")])),
    ):
        assert debit.verify(bad_view, st, step, f2) is None, label
        st.training_execution = (bad_view.ts, exec_el.centre, reason, zero_box)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, "実行する", reason, exec_el.centre, st, CONFIG.data)

    # Missing zero_tile proof in execution token must fail Rust guard_check_training.
    st.training_execution = (v2.ts, exec_el.centre, reason)
    with pytest.raises(produce_guard.GuardBlocked):
        guard.check_training(v2, "実行する", reason, exec_el.centre, st, CONFIG.data)


def test_training_debit_run24_single_kanji_ocr_misread_and_fail_closed(monkeypatch):
    """Live Run #24 W9 特別指導 (`立ち位置チェック+` `パラメータ上昇回数+`, 300 -> 200):
    PP-OCRv5 misread `上昇回数+` as `上鼻回数+`. Bounded single-CJK-kanji edit-distance
    matching against the card's masterdata options must verify uniquely while wrong
    options, 2-char corruptions, sign mismatches, and wrong P-point deltas fail closed."""
    from dataclasses import replace
    from types import SimpleNamespace
    import asyncio
    import json
    import numpy as np
    from gk.agent import produce_guard, training
    from gk.config import CONFIG
    from gk.exam import customs, _rust

    st = p.ProduceState(
        run_id="r-run24-w9-ocr",
        week=9,
        p_points=300,
        deck=["立ち位置チェック+"],
        midterm_week=10,
        total_weeks=18,
    )
    st.campaign_origin = "r-run24-origin"
    st.prior_history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "p_points": 300,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
        },
    ]
    st.tokubetsu_target_card = "立ち位置チェック+"
    st.tokubetsu_selected_slot = [4, 6]
    st.tokubetsu_target_option = "パラメータ上昇回数+"
    st.tokubetsu_pending_cost = 100
    step = next(
        s for s in p._training_steps("立ち位置チェック+", st)
        if s["option_label"] == "パラメータ上昇回数+"
    )
    st.tokubetsu_pending_variant = step["record"]

    def _run24_modal(
        ts: float,
        *,
        opt_line1: str = "パラメータ",
        opt_line2: str = "上鼻回数+",
        fee: str = "100",
        after_p: str = "200",
        above_debit: str = "-100",
    ) -> p.View:
        return p.View(
            [
                p.El("button", (0.0556, 0.025, 0.3963, 0.099), above_debit, "secondary"),
                p.El("button", (0.037, 0.1417, 0.7667, 0.049), debit.HEADER, "secondary"),
                p.El("text", (0.4222, 0.2719, 0.1519, 0.025), opt_line1),
                p.El("text", (0.4278, 0.2854, 0.1444, 0.0271), opt_line2),
                p.El("text", (0.4815, 0.3167, 0.0759, 0.024), fee),
                p.El("button", (0.0759, 0.4021, 0.2056, 0.1156), "15", "secondary", badge=True),
                p.El("icon", (0.3204, 0.4375, 0.2833, 0.0719), "パラメータ+40"),
                p.El("button", (0.0741, 0.6604, 0.4852, 0.075), "300", "secondary"),
                p.El("button", (0.5593, 0.6604, 0.3667, 0.075), after_p, "secondary"),
                p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
                p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", "primary"),
                p.El("text", (0.4574, 0.0531, 0.137, 0.0271), "45/45"),
                p.El("text", (0.413, 0.0938, 0.0259, 0.0146), "P"),
                p.El("text", (0.5056, 0.0844, 0.1019, 0.0302), "300"),
                p.El("text", (0.0852, 0.2188, 0.8204, 0.0208), debit.PROMPT),
                p.El("text", (0.0759, 0.3573, 0.1204, 0.0302), "実行後"),
                p.El("text", (0.0759, 0.4031, 0.1222, 0.0281), "40×2"),
                p.El("text", (0.2907, 0.4021, 0.3463, 0.0281), "立ち位置チェック+"),
                p.El("text", (0.3574, 0.4271, 0.1704, 0.0281), "集中消費3"),
                p.El("text", (0.3667, 0.4552, 0.2019, 0.0281), "元気+15"),
                p.El("text", (0.6852, 0.4854, 0.1796, 0.025), "好調効果を"),
                p.El("text", (0.2926, 0.5135, 0.1481, 0.025), "2倍適用）"),
                p.El("text", (0.463, 0.5125, 0.0963, 0.026), "(2回)"),
                p.El("text", (0.3648, 0.5406, 0.387, 0.0271), "元気增加無効2ターン"),
                p.El("text", (0.2944, 0.5698, 0.2296, 0.025), "レッスン中1回"),
                p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
                p.El("text", (0.187, 0.8094, 0.6278, 0.025), "「メニュ>設定」からいつでも変更できます。"),
                p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
                p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), "立ち位置チェック", tile_class="card", ref={"kind": "card", "id": 127}),
            ],
            ts,
        )

    v1 = _run24_modal(1798497936.66)
    v2 = _run24_modal(1798497937.66)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 705.75))

    exec_el = debit.verify(v2, st, step, frame)
    assert exec_el is not None and exec_el.text == "実行する"
    debit.authorize(st, v1, v2, frame, 16, first_frame=frame)
    assert st.training_authorization == (v2.ts, exec_el.centre)

    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))
    rep = asyncio.run(debit.plan(run, v2, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "confirm_customize"
    assert rep["planned_tap"]["label"] == "実行する"
    reason = rep["planned_tap"]["reason"]
    assert reason == "confirm verified training at 100P 立ち位置チェック+ パラメータ上昇回数+ 0,1,0"

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(v2, "実行する", reason, exec_el.centre, st, CONFIG.data)
    assert dec["decision"] == "allow"

    # Also prove Rust `guard_check_training` itself accepts un-rewritten `パラメータ` + `上鼻回数+`.
    rl = debit.receipt_lines(v2)
    rl_raw_opt = replace(
        rl,
        elements=[
            el
            for e in rl.elements
            for el in (
                [
                    p.El("text", (0.4222, 0.2719, 0.1519, 0.025), "パラメータ"),
                    p.El("text", (0.4278, 0.2854, 0.1444, 0.0271), "上鼻回数+"),
                ]
                if e.text == "パラメータ上昇回数+"
                else [e]
            )
        ],
    )
    master = customs.master_customs()[customs.fold("立ち位置チェック+")]
    quote = dict(
        name="立ち位置チェック+",
        card_id=master["id"],
        previous=[0, 0, 0],
        option="パラメータ上昇回数+",
        next=[0, 1, 0],
        cost=100,
        balance=300,
        automatic_preview=False,
    )
    raw_rust = _rust.load().guard_check_training(
        rl_raw_opt, "実行する", reason, str(CONFIG.data / "master" / "customs.json"),
        json.dumps(quote, ensure_ascii=False),
    )
    assert raw_rust["decision"] == "allow"

    # Negative fail-closed cases: wrong option, 2-char OCR corruption, sign mismatch, wrong P-point delta/fee.
    for label, bad_view in (
        ("wrong_option", _run24_modal(1798497938.0, opt_line1="パラメータ", opt_line2="+")),
        ("two_char_corruption", _run24_modal(1798497938.0, opt_line1="パラメータ", opt_line2="上鼻回教+")),
        ("wrong_sign", _run24_modal(1798497938.0, opt_line1="パラメータ", opt_line2="上昇回数-")),
        ("dropped_sign", _run24_modal(1798497938.0, opt_line1="パラメータ", opt_line2="上昇回数")),
        ("wrong_after_balance", _run24_modal(1798497938.0, after_p="210")),
        ("wrong_fee", _run24_modal(1798497938.0, fee="110")),
        ("wrong_debit_projection", _run24_modal(1798497938.0, above_debit="-110")),
    ):
        assert debit.verify(bad_view, st, step, frame) is None, label
        st.training_execution = (bad_view.ts, exec_el.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, "実行する", reason, exec_el.centre, st, CONFIG.data)


def test_w9_shizukana_ishi_kouchou_modal_and_continue_review_settle_retry(monkeypatch):
    """Live Run #25 W9 `静かな意志+` `好調+` (40P, 310->270, [1,0,0]->[1,1,0]):
    - Raw modal with in-pill `P` left of short option `好調+` passes Rust `guard_check_training`.
    - `continue_review` retries once when `first` is mid-animation / transiently unverified while `later` verifies.
    - Negative fail-closed cases (wrong debit/balance/option, stale third frame) consume proof without authorizing.
    """
    import numpy as np
    from gk.agent import produce_guard, training
    from gk.exam import customs, _rust

    st = p.ProduceState(run_id="sample-run25-kouchou", idol="葛城リーリヤ【Agitato】", plan="センス")
    st.campaign_origin = "sample-run25-kouchou"
    st.week = st.midterm_week - 1
    st.p_points = 310
    st.deck = ["静かな意志+", "アピールの基本"]
    prior_variant = {
        "effects": [{"kind": "add", "to": "元気+9", "after": "好調3ターン"}],
        "source": "master",
        "picks": ["元気追加"],
        "pick_counts": [1, 0, 0],
    }
    st.custom_cards["静かな意志+"] = dict(prior_variant)
    st.custom_card_slots["静かな意志+"] = [4, 6]
    st.custom_receipts["静かな意志+"] = {"variant": dict(prior_variant), "slot": [4, 6], "copies": 1}
    st.tokubetsu_target_card = "静かな意志+"
    st.tokubetsu_target_option = "好調+"
    st.tokubetsu_selected_slot = [4, 6]
    step, = (s for s in p._training_steps("静かな意志+", st) if s["option_label"] == "好調+")
    st.tokubetsu_pending_cost = step["cost"]
    st.tokubetsu_pending_variant = step["record"]
    st.history = [
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.84]},
        },
        {
            "week": st.week,
            "screen": "week_schedule",
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "SELECT", "point": [0.5, 0.84]},
        },
    ]

    def _run25_modal(
        ts: float,
        *,
        opt: str = "好調+",
        fee: str = "40",
        after_p: str = "270",
        above_debit: str = "-40",
        confirm_box: tuple[float, float, float, float] = (0.5222, 0.8771, 0.35, 0.0583),
        include_confirm: bool = True,
        include_opt: bool = True,
    ) -> p.View:
        els = [
            p.El("button", (0.0556, 0.025, 0.3259, 0.099), above_debit, state="secondary"),
            p.El("button", (0.3815, 0.025, 0.0704, 0.099), "P", state="secondary"),
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", state="secondary"),
            p.El("text", (0.413, 0.3219, 0.0259, 0.0156), "P"),
            p.El("text", (0.4889, 0.3167, 0.0593, 0.025), fee),
            p.El("button", (0.0741, 0.6604, 0.4185, 0.075), "310", state="secondary"),
            p.El("button", (0.4926, 0.6604, 0.1389, 0.075), "→", state="secondary"),
            p.El("button", (0.6315, 0.6604, 0.2944, 0.075), after_p, state="secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary"),
            p.El("text", (0.4481, 0.0531, 0.15, 0.0281), "11/36"),
            p.El("text", (0.5037, 0.0844, 0.1037, 0.0302), "310"),
            p.El("text", (0.0852, 0.2188, 0.8222, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"),
            p.El("text", (0.0759, 0.3573, 0.1204, 0.0302), "実行後"),
            p.El("text", (0.287, 0.401, 0.237, 0.0312), "静かな意志+"),
            p.El("text", (0.2926, 0.4281, 0.4093, 0.0271), "レッスン開始時手札に入る", badge=True),
            p.El("text", (0.4204, 0.4562, 0.1278, 0.026), "集中+4"),
            p.El("text", (0.4167, 0.4833, 0.2037, 0.0281), "好調4ターン"),
            p.El("text", (0.3667, 0.5094, 0.1796, 0.0312), "元気+9"),
            p.El("text", (0.2981, 0.5417, 0.2259, 0.024), "レッスン中1回"),
            p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            p.El("text", (0.187, 0.8094, 0.6278, 0.025), "「メニュー>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), "静かな意志", tile_class="card", ref={"kind": "card", "id": 159}),
            p.El("tile", (0.0519, 0.9062, 0.087, 0.0552), "ブーストエキス", tile_class="drink", ref={"kind": "drink", "id": 11}),
        ]
        if include_opt:
            els.append(p.El("text", (0.4444, 0.2771, 0.1093, 0.0302), opt))
        if include_confirm:
            els.append(p.El("button", confirm_box, "実行する", state="primary"))
        return p.View(els, ts)

    frame_good = np.zeros((960, 540, 3), dtype=np.uint8)
    frame_fading = np.ones((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda f, _t: None if f is frame_fading else (True, False),
    )
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 2261.25))

    # 1. Raw modal passes Rust `guard_check_training` directly (with in-pill `P` left of `好調+`).
    settled = _run25_modal(1798506412.0)
    reason = "confirm verified training at 40P 静かな意志+ 好調+ 1,1,0"
    master = customs.master_customs()[customs.fold("静かな意志+")]
    quote = dict(
        name="静かな意志+",
        card_id=master["id"],
        previous=[1, 0, 0],
        option="好調+",
        next=[1, 1, 0],
        cost=40,
        balance=310,
        automatic_preview=False,
    )
    raw_rust = _rust.load().guard_check_training(
        settled, "実行する", reason, str(CONFIG.data / "master" / "customs.json"),
        json.dumps(quote, ensure_ascii=False),
    )
    assert raw_rust["decision"] == "allow"

    # 2. Missing `実行する` on frame 1 is treated as incomplete debit so `proof` is preserved.
    assert debit._incomplete_debit(_run25_modal(1798506410.0, include_confirm=False), st) is True

    # 3. Transiently unverified `first` (fade-in, dropped option, or shifted confirm box) + settled `later` + `third`
    #    recovers via one bounded settle retry inside `continue_review` and passes `plan` + `check_training`.
    guard = produce_guard.ProduceGuard()
    for label, first_v, first_f in (
        ("fading_first", _run25_modal(1798506410.0), frame_fading),
        ("dropped_opt_first", _run25_modal(1798506410.0, include_opt=False), frame_good),
        ("shifted_btn_first", _run25_modal(1798506410.0, confirm_box=(0.5222, 0.8500, 0.35, 0.0583)), frame_good),
    ):
        later_v = _run25_modal(1798506411.0)
        third_v = _run25_modal(1798506412.0)
        scenes = iter([later_v, third_v])
        frames = iter([first_f, frame_good, frame_good])
        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=next(frames)),
            scene=lambda *_: asyncio.sleep(0, result=next(scenes)),
        )
        st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798506409.0, 310)
        st.training_authorization = None
        reviewed = asyncio.run(debit.continue_review(run, st, first_v, 16))
        assert reviewed is third_v, label
        assert st.training_authorization is not None, label
        assert st.tokubetsu_pending_confirm is None, label
        run_plan = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame_good))
        rep = asyncio.run(debit.plan(run_plan, reviewed, st, {"parsed": {}}))
        assert rep["recommendation"]["best"]["kind"] == "confirm_customize", label
        assert rep["planned_tap"]["label"] == "実行する", label
        dec = guard.check_training(
            reviewed,
            rep["planned_tap"]["label"],
            rep["planned_tap"]["reason"],
            tuple(rep["planned_tap"]["point"]),
            st,
            CONFIG.data,
        )
        assert dec["decision"] == "allow", label

    # 4. Negative fail-closed: if `later` is invalid (wrong balance/debit/option), do NOT retry a third scene.
    for bad_later in (
        _run25_modal(1798506411.0, after_p="280"),
        _run25_modal(1798506411.0, above_debit="-80"),
        _run25_modal(1798506411.0, opt="集中+"),
    ):
        scene_calls = 0

        async def _scene(*_):
            nonlocal scene_calls
            scene_calls += 1
            return bad_later

        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=frame_good),
            scene=_scene,
        )
        st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798506409.0, 310)
        st.training_authorization = None
        asyncio.run(debit.continue_review(run, st, _run25_modal(1798506410.0, include_opt=False), 16))
        assert scene_calls == 1
        assert st.tokubetsu_pending_confirm is None
        assert st.training_authorization is None

    # 5. Negative fail-closed: if `third` fails verify or exceeds the 30s window, consume proof without authorizing.
    for bad_third in (
        _run25_modal(1798506412.0, after_p="280"),
        _run25_modal(1798506445.0),
    ):
        scenes = iter([_run25_modal(1798506411.0), bad_third])
        frames = iter([frame_fading, frame_good, frame_good])
        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=next(frames)),
            scene=lambda *_: asyncio.sleep(0, result=next(scenes)),
        )
        st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798506409.0, 310)
        st.training_authorization = None
        asyncio.run(debit.continue_review(run, st, _run25_modal(1798506410.0), 16))
        assert st.tokubetsu_pending_confirm is None
        assert st.training_authorization is None


def test_run26_w17_leading_stroke_tile_and_title_dash_receipt(monkeypatch):
    """Wave 67M: Live Run #26 W17 `一発勝負+` (`パラメータ追加`, 70P, 225->155) replay & fail-closed guards.

    Root causes fixed in `training_debit.receipt_lines()`:
    1. When a leading `一` is clipped from the card tile (`発勝負`), `training.card_title("発勝負")`
       resolves to the same card (`一発勝負 == base`); previously `not training.card_title(tile.text)`
       skipped restoring `tile.text` to `base`, causing Rust `guard_check_training` to reject.
    2. When PP-OCR double-detects the leading horizontal stroke of `一発勝負+` as a tiny aligned
       `—` box directly left of `title`, `receipt_lines()` excluded `title` from `peers` when
       calling `training.is_stat_pictogram()`, leaving `—` as an unexpected effect row.
    """
    import numpy as np
    from gk.agent import produce_guard, training
    from gk.exam import customs, _rust

    st = p.ProduceState(run_id="sample-run26-w17-ippatsu", idol="氷渡香名江【メタモルフォーゼ】", plan="センス")
    st.campaign_origin = "sample-run26-w17-ippatsu"
    st.week = st.total_weeks - 1
    st.final_visit_confirmed = True
    st.p_points = 225
    st.deck = ["一発勝負+", "ハイタッチ+"]
    step = next(
        s for s in p._training_steps("一発勝負+", st)
        if s["option_label"] == "パラメータ追加" and s["cost"] == 70
    )
    st.tokubetsu_target_card = "一発勝負+"
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_selected_slot = [6, 7]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    def _run26_modal(
        ts: float,
        *,
        fee: str = "70",
        after_p: str = "155",
        tile_text: str = "発勝負",
        title_text: str = "一発勝負+",
        dash_text: str | None = "—",
        dash_box: tuple[float, float, float, float] = (0.3019, 0.4073, 0.037, 0.0167),
        include_prompt: bool = True,
        extra: list[p.El] | None = None,
    ) -> p.View:
        els = [
            p.El("button", (0.0556, 0.025, 0.3963, 0.099), "-70", state="secondary"),
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", state="secondary"),
            p.El("text", (0.3759, 0.2792, 0.25, 0.025), "パラメータ追加"),
            p.El("text", (0.4889, 0.3167, 0.0593, 0.024), fee),
            p.El("button", (0.0741, 0.6604, 0.4852, 0.075), "225", state="secondary"),
            p.El("button", (0.5593, 0.6604, 0.3667, 0.075), after_p, state="secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary"),
            p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", state="primary"),
            p.El("text", (0.45, 0.0521, 0.1481, 0.0281), "30/30"),
            p.El("text", (0.4074, 0.0927, 0.0333, 0.0167), "P"),
            p.El("text", (0.5093, 0.0865, 0.0907, 0.0271), "225"),
            p.El("text", (0.0759, 0.3573, 0.1204, 0.0302), "実行後"),
            p.El("text", (0.3204, 0.401, 0.1667, 0.0292), title_text),
            p.El("text", (0.3667, 0.4271, 0.1833, 0.0292), "集中+8"),
            p.El("text", (0.3667, 0.4573, 0.4778, 0.024), "スキルカード使用数追加+1"),
            p.El("text", (0.3241, 0.4875, 0.3389, 0.0208), "スキルカードを引く"),
            p.El("text", (0.3519, 0.5135, 0.4815, 0.024), "眠気を山札のランダムな位置に"),
            p.El("text", (0.2889, 0.5396, 0.0852, 0.0281), "生成"),
            p.El("text", (0.3204, 0.5698, 0.2593, 0.025), "パラメータ+6"),
            p.El("text", (0.2926, 0.5958, 0.3704, 0.0271), "重複不可レッスン中1回"),
            p.El("text", (0.3593, 0.7729, 0.3111, 0.0208), "次回以降表示しない"),
            p.El("text", (0.187, 0.8094, 0.6278, 0.025), "「メニュ>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), tile_text, tile_class="card", ref={"kind": "card", "id": 165}),
        ]
        if include_prompt:
            els.append(p.El("text", (0.0852, 0.2188, 0.8222, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"))
        if dash_text is not None:
            els.append(p.El("text", dash_box, dash_text))
        if extra:
            els.extend(extra)
        return p.View(els, ts)

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda *_a, **_kw: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 1268.625))

    reason = "confirm verified training at 70P 一発勝負+ パラメータ追加 0,1"
    master = customs.master_customs()[customs.fold("一発勝負+")]
    quote_json = json.dumps(
        dict(
            name="一発勝負+",
            card_id=master["id"],
            previous=[0, 0],
            option="パラメータ追加",
            next=[0, 1],
            cost=70,
            balance=225,
            automatic_preview=False,
        ),
        ensure_ascii=False,
    )
    customs_path = str(CONFIG.data / "master" / "customs.json")

    # 1. Exact Run #26 W17 scene (and dash slightly above title cy) allows end-to-end.
    guard = produce_guard.ProduceGuard()
    for tag, dbox in (
        ("exact_run26", (0.3019, 0.4073, 0.037, 0.0167)),
        ("dash_above_title_cy", (0.3019, 0.4050, 0.037, 0.0167)),
    ):
        v1 = _run26_modal(1798538514.0, dash_box=dbox)
        v2 = _run26_modal(1798538515.0, dash_box=dbox)
        cleaned = debit.receipt_lines(v1)
        assert [e.text for e in cleaned.all("tile") if e.tile_class == "card"] == ["一発勝負"], tag
        assert not any(e.text == "—" for e in cleaned.elements), tag
        scenes = iter([v2])
        frames = iter([frame, frame])
        run = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=next(frames)),
            scene=lambda *_: asyncio.sleep(0, result=next(scenes)),
        )
        st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798538512.0, 225)
        st.training_authorization = None
        reviewed = asyncio.run(debit.continue_review(run, st, v1, 16))
        assert reviewed is v2, tag
        run_plan = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))
        rep = asyncio.run(debit.plan(run_plan, reviewed, st, {"parsed": {}}))
        assert rep["planned_tap"]["label"] == "実行する", tag
        assert rep["planned_tap"]["reason"] == reason, tag
        dec = guard.check_training(
            reviewed,
            rep["planned_tap"]["label"],
            rep["planned_tap"]["reason"],
            tuple(rep["planned_tap"]["point"]),
            st,
            CONFIG.data,
        )
        assert dec["decision"] == "allow", tag

    # 2. Negative fail-closed cases: wrong balance math, wrong cost, wrong card, jewel/shop cue,
    #    missing prompt, and non-icon tokens next to title must all remain blocked.
    negatives = [
        ("wrong_balance_math", _run26_modal(1798538520.0, after_p="150"), "blind_confirm"),
        ("wrong_cost", _run26_modal(1798538520.0, fee="100"), "blind_confirm"),
        ("wrong_card_tile", _run26_modal(1798538520.0, tile_text="ハイタッチ"), "blind_confirm"),
        ("wrong_card_title", _run26_modal(1798538520.0, title_text="ハイタッチ+"), "blind_confirm"),
        (
            "jewel_cue",
            _run26_modal(1798538520.0, extra=[p.El("text", (0.1, 0.25, 0.3, 0.025), "無償ジュエル")]),
            "jewel_spend",
        ),
        (
            "shop_cue",
            _run26_modal(1798538520.0, extra=[p.El("text", (0.1, 0.25, 0.3, 0.025), "ジュエルショップ")]),
            "jewel_spend",
        ),
        ("missing_prompt", _run26_modal(1798538520.0, include_prompt=False), "blind_confirm"),
        ("non_icon_digit_left_of_title", _run26_modal(1798538520.0, dash_text="7"), "blind_confirm"),
        ("non_icon_kanji_left_of_title", _run26_modal(1798538520.0, dash_text="一"), "blind_confirm"),
        ("non_icon_currency_left_of_title", _run26_modal(1798538520.0, dash_text="P"), "blind_confirm"),
    ]
    for label, bad_view, expected_cat in negatives:
        cleaned_bad = debit.receipt_lines(bad_view)
        if not label.startswith("non_icon_"):
            assert debit.verify(bad_view, st, step, frame) is None, label
        raw = _rust.load().guard_check_training(
            cleaned_bad, "実行する", reason, customs_path, quote_json
        )
        assert not raw["allowed"], label
        assert raw["decision"] == "block", label
        assert raw["category"] == expected_cat, (label, raw)


def test_run27_w17_inline_icon_glyph_between_wrapped_effect_fragments(monkeypatch):
    """Wave 67S: Live Run #27 W17 `深呼吸+` (`好調+`, 40P, 420->380, picks 0,1,2) replay & fail-closed guards.

    Root cause fixed in `training_debit.receipt_lines()`:
    When PP-OCR emits an inline stat icon (here the `好調` diamond read as `日`) as a separate
    text box between `集中が3以上の場合、` and `好調` on a wrapped effect line (`5ターン` on the
    next row), `training._preview_matches()` applied `training.strip_inline_stat_icons()` to the
    joined line (`集中が3以上の場合、日好調5ターン` -> `集中が3以上の場合、好調5ターン`) and
    passed `verify()`, while `receipt_lines()` only called `strip_inline_stat_icons()` per
    fragment and never on the concatenated `joined_clean`, leaving `日` unmerged so Rust
    `guard_check_training` rejected with `GUARD BLOCKED [blind_confirm]`.
    """
    import numpy as np
    from gk.agent import produce_guard, training
    from gk.exam import customs, _rust

    st = p.ProduceState(run_id="sample-run27-w17-shinkokyu", idol="氷渡香名江【メタモルフォーゼ】", plan="センス")
    st.campaign_origin = "sample-run27-w17-shinkokyu"
    st.week = st.total_weeks - 1
    st.final_visit_confirmed = True
    st.p_points = 420
    st.deck = ["深呼吸+", "ハイタッチ+"]
    entry = customs.master_customs()[customs.fold("深呼吸+")]
    prev_variant = next(v for v in entry["variants"] if v["picks"] == [0, 1, 1])
    prev_record = {**customs.master_variant(entry, prev_variant), "pick_counts": [0, 1, 1]}
    st.custom_cards["深呼吸+"] = prev_record
    st.custom_card_slots["深呼吸+"] = [4, 6]
    st.custom_receipts["深呼吸+"] = {"variant": dict(prev_record), "slot": [4, 6], "copies": 1}

    step = next(
        s for s in p._training_steps("深呼吸+", st)
        if s["option_label"] == "好調+" and s["cost"] == 40 and s["record"]["pick_counts"] == [0, 1, 2]
    )
    st.tokubetsu_target_card = "深呼吸+"
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_selected_slot = [4, 6]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    def _run27_modal(
        ts: float,
        *,
        fee: str = "40",
        after_p: str = "380",
        tile_text: str = "深呼吸",
        title_text: str = "深呼吸+",
        inline_glyph: str | None = "日",
        include_prompt: bool = True,
        extra: list[p.El] | None = None,
    ) -> p.View:
        els = [
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", state="secondary"),
            p.El("text", (0.4444, 0.2771, 0.1093, 0.0302), "好調+"),
            p.El("text", (0.4889, 0.3167, 0.0593, 0.025), fee),
            p.El("button", (0.0741, 0.6604, 0.4185, 0.075), "420", state="secondary"),
            p.El("button", (0.4926, 0.6604, 0.1407, 0.075), "→", state="secondary"),
            p.El("button", (0.6333, 0.6604, 0.2926, 0.075), after_p, state="secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary"),
            p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", state="primary"),
            p.El("text", (0.4556, 0.0531, 0.1407, 0.026), "28/30"),
            p.El("text", (0.5074, 0.0844, 0.1, 0.0312), "420"),
            p.El("text", (0.0741, 0.3573, 0.1222, 0.0302), "実行後"),
            p.El("text", (0.2833, 0.3979, 0.1667, 0.0365), title_text, badge=True),
            p.El("text", (0.4167, 0.4271, 0.1333, 0.0302), "集中+4"),
            p.El("text", (0.4185, 0.4542, 0.3185, 0.0302), "集中が3以上の場合、"),
            p.El("text", (0.8056, 0.4542, 0.087, 0.0312), "好調"),
            p.El("text", (0.2889, 0.4854, 0.1296, 0.025), "5ターン"),
            p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            p.El("text", (0.1852, 0.8083, 0.6296, 0.026), "「メ二ュ>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), tile_text, tile_class="card", ref={"kind": "card", "id": 73}),
        ]
        if include_prompt:
            els.append(p.El("text", (0.0852, 0.2188, 0.8222, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"))
        if inline_glyph is not None:
            els.append(p.El("text", (0.7444, 0.4458, 0.0815, 0.0469), inline_glyph))
        if extra:
            els.extend(extra)
        return p.View(els, ts)

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda *_a, **_kw: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 1673.88))

    reason = "confirm verified training at 40P 深呼吸+ 好調+ 0,1,2"
    quote_json = json.dumps(
        dict(
            name="深呼吸+",
            card_id=entry["id"],
            previous=[0, 1, 1],
            option="好調+",
            next=[0, 1, 2],
            cost=40,
            balance=420,
            automatic_preview=False,
        ),
        ensure_ascii=False,
    )
    customs_path = str(CONFIG.data / "master" / "customs.json")

    # 1. Exact Run #27 W17 scene merges `集中が3以上の場合、` + `日` + `好調` + `5ターン` and allows end-to-end.
    v1 = _run27_modal(1798547100.0)
    v2 = _run27_modal(1798547101.0)
    cleaned = debit.receipt_lines(v1)
    preview_texts = [e.text for e in cleaned.elements if e.kind == "text" and 0.39 <= e.centre[1] <= 0.52]
    assert preview_texts == ["深呼吸+", "集中+4", "集中が3以上の場合、好調5ターン"]
    assert not any(e.text == "日" for e in cleaned.elements)

    ver = debit.verify(v1, st, step, frame)
    assert ver is not None and ver.text == "実行する"

    scenes = iter([v2])
    frames = iter([frame, frame])
    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=next(frames)),
        scene=lambda *_: asyncio.sleep(0, result=next(scenes)),
    )
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798547099.0, 420)
    st.training_authorization = None
    reviewed = asyncio.run(debit.continue_review(run, st, v1, 16))
    assert reviewed is v2
    run_plan = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))
    rep = asyncio.run(debit.plan(run_plan, reviewed, st, {"parsed": {}}))
    assert rep["planned_tap"]["label"] == "実行する"
    assert rep["planned_tap"]["reason"] == reason

    guard = produce_guard.ProduceGuard()
    dec = guard.check_training(
        reviewed,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
        tuple(rep["planned_tap"]["point"]),
        st,
        CONFIG.data,
    )
    assert dec["decision"] == "allow"

    # 2. Negative fail-closed cases: real Japanese text boxes must NOT be dropped, and
    #    wrong balance/cost/card/jewel/shop/prompt must remain strictly blocked.
    negatives = [
        ("protected_prefix_zetsu", _run27_modal(1798547110.0, inline_glyph="絶"), "blind_confirm"),
        ("real_jp_multi_char", _run27_modal(1798547110.0, inline_glyph="確認"), "blind_confirm"),
        ("inline_digit_not_dropped", _run27_modal(1798547110.0, inline_glyph="3"), "blind_confirm"),
        ("inline_currency_not_dropped", _run27_modal(1798547110.0, inline_glyph="P"), "blind_confirm"),
        (
            "extra_real_jp_tail_box",
            _run27_modal(1798547110.0, extra=[p.El("text", (0.43, 0.4854, 0.08, 0.025), "追加")]),
            "blind_confirm",
        ),
        ("wrong_balance_math", _run27_modal(1798547110.0, after_p="370"), "blind_confirm"),
        ("wrong_cost", _run27_modal(1798547110.0, fee="70"), "blind_confirm"),
        ("wrong_card_tile", _run27_modal(1798547110.0, tile_text="ハイタッチ"), "blind_confirm"),
        ("wrong_card_title", _run27_modal(1798547110.0, title_text="ハイタッチ+"), "blind_confirm"),
        (
            "jewel_cue",
            _run27_modal(1798547110.0, extra=[p.El("text", (0.1, 0.25, 0.3, 0.025), "無償ジュエル")]),
            "jewel_spend",
        ),
        (
            "shop_cue",
            _run27_modal(1798547110.0, extra=[p.El("text", (0.1, 0.25, 0.3, 0.025), "ジュエルショップ")]),
            "jewel_spend",
        ),
        ("missing_prompt", _run27_modal(1798547110.0, include_prompt=False), "blind_confirm"),
    ]
    for label, bad_view, expected_cat in negatives:
        cleaned_bad = debit.receipt_lines(bad_view)
        assert debit.verify(bad_view, st, step, frame) is None, label
        raw = _rust.load().guard_check_training(
            cleaned_bad, "実行する", reason, customs_path, quote_json
        )
        assert not raw["allowed"], label
        assert raw["decision"] == "block", label
        assert raw["category"] == expected_cat, (label, raw)


def test_run29_w9_tall_inline_icon_row_reassign_and_resume(monkeypatch, tmp_path):
    """Wave 70P: Live Run #29 W9 `深呼吸+` (`好調+ Lv1`, 40P, 660->620) replay & fail-closed guards.

    Root causes fixed:
    1. When the inline stat icon (`日`, h=0.0469) exceeds `1.6 * typ_h` (`0.04672`),
       `rust_group_preview_rows` attached it to row 0 (`[集中+3, 日]`) instead of row 1
       (`cy=0.4698`), causing `receipt_lines()` to start its merge on `日` and inherit
       `日`'s tall right-side box so `_preview_matches` and Rust `guard_check_training`
       merged both effect lines into one row. `training.group_preview_rows()` now reassigns
       tall fragments to their closest vertically overlapping non-overlapping row, and
       `receipt_lines()` uses the real text row's box when a merge starts on a stripped
       1-char inline icon glyph.
    2. `training_debit.transition_wait()` now preserves `tokubetsu_pending_confirm` while
       the delayed customize picker (`is_custom_picker`, even without `カスタマイズメニュー`)
       remains visible within the original 30s/balance window before the modal opens.
    """
    import copy
    import numpy as np
    from test_produce import FakeProduceRun
    from gk.agent import training
    from gk.config import CONFIG
    from gk.exam import _rust, customs

    run_id = "20261229-220628-run29-w9-test"
    entry = customs.master_customs()[customs.fold("深呼吸+")]

    st_seed = p.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="氷渡香名江【メタモルフォーゼ】",
        plan="センス",
        dry_run=False,
        week=9,
        total_weeks=18,
        midterm_week=10,
        stamina=24,
        max_stamina=30,
        p_points=660,
        stats={"vo": 815, "da": 328, "vi": 713},
        deck=["深呼吸+", "ハイタッチ+"],
        items=[],
        drinks=[],
        campaign_origin=run_id,
    )
    step = next(
        s for s in p._training_steps("深呼吸+", st_seed)
        if s["option_label"] == "好調+" and s["cost"] == 40 and s["record"]["pick_counts"] == [0, 0, 1]
    )

    def _run29_modal(
        ts: float,
        *,
        fee: str = "40",
        after_p: str = "620",
        tile_text: str = "深呼吸",
        title_text: str = "深呼吸+",
        inline_glyph: str | None = "日",
        include_prompt: bool = True,
        extra: list[p.El] | None = None,
    ) -> p.View:
        els = [
            p.El("button", (0.0556, 0.025, 0.3963, 0.099), "-40", state="secondary"),
            p.El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", state="secondary"),
            p.El("text", (0.4444, 0.2771, 0.1093, 0.0302), "好調+"),
            p.El("text", (0.4889, 0.3167, 0.0593, 0.025), fee),
            p.El("button", (0.0741, 0.6604, 0.4852, 0.075), "660", state="secondary"),
            p.El("button", (0.5593, 0.6604, 0.3667, 0.075), after_p, state="secondary"),
            p.El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary"),
            p.El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", state="primary"),
            p.El("text", (0.4685, 0.0542, 0.1278, 0.025), "24/30"),
            p.El("text", (0.413, 0.0948, 0.0241, 0.0125), "P"),
            p.El("text", (0.5074, 0.0844, 0.1, 0.0302), "660"),
            p.El("text", (0.0741, 0.3573, 0.1222, 0.0302), "実行後"),
            p.El("text", (0.2833, 0.3979, 0.1648, 0.0365), title_text, badge=True),
            p.El("text", (0.4167, 0.4271, 0.1315, 0.0292), "集中+3"),
            p.El("text", (0.4222, 0.4562, 0.3148, 0.0271), "集中が3以上の場合、"),
            p.El("text", (0.8056, 0.4542, 0.087, 0.0312), "好調"),
            p.El("text", (0.2889, 0.4854, 0.1296, 0.025), "4ターン"),
            p.El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            p.El("text", (0.1852, 0.8083, 0.6296, 0.026), "「メ二ュ>設定」からいつでも変更できます。"),
            p.El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            p.El("tile", (0.0778, 0.4031, 0.2, 0.1125), tile_text, tile_class="card", ref={"kind": "card", "id": 73}),
        ]
        if include_prompt:
            els.append(p.El("text", (0.0852, 0.2188, 0.8204, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"))
        if inline_glyph is not None:
            els.append(p.El("text", (0.7444, 0.4458, 0.0815, 0.0469), inline_glyph))
        if extra:
            els.extend(extra)
        return p.View(els, ts)

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda *_a, **_kw: (True, False))
    monkeypatch.setattr(p, "_rank_training", lambda *_a, **_kw: (step, 1987.88))

    # 1. Exact Run #29 W9 scene reassigns tall `日` to row 1 and merges cleanly with normal box height.
    v1 = _run29_modal(1798583481.0)
    v2 = _run29_modal(1798583482.0)
    cleaned = debit.receipt_lines(v1)
    preview_els = [e for e in cleaned.elements if e.kind == "text" and 0.39 <= e.centre[1] <= 0.52]
    assert [e.text for e in preview_els] == ["深呼吸+", "集中+3", "集中が3以上の場合、好調4ターン"]
    assert preview_els[2].box[3] < 0.035  # real text row box, never `日`'s tall 0.0469 box
    assert not any(e.text == "日" for e in cleaned.elements)

    # 2. Full `produce_play(resume_campaign=...)` from paused Run #29 history (step 327 tap_customize_confirm
    #    -> step 328 unresolved training dialog -> steps 329-331 fresh training receipt required) recovers
    #    cleanly and executes the guarded `実行する` tap.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    (tmp_path / "master").symlink_to(CONFIG.data / "master")

    st_seed.history = [
        {
            "step": 322, "week": 9, "screen": "week_schedule", "p_points": 660, "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.70, 0.84], "reason": "pre-exam shop value"},
        },
        {
            "step": 324, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_card", "target": "深呼吸+", "option": "好調+",
                "cost": 40, "slot": [4, 6],
            }},
            "planned_tap": {"label": "深呼吸", "point": [0.40, 0.60]},
            "training": {"budget": 660, "deck_size": 2},
        },
        {
            "step": 325, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize", "target": "深呼吸+", "option": "好調+",
                "cost": 40, "slot": [4, 6],
            }},
            "planned_tap": {"label": "カスタマイズ", "point": [0.50, 0.85]},
            "training": {"budget": 660, "deck_size": 2},
        },
        {
            "step": 326, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {
                "kind": "select_custom_option", "target": "深呼吸+", "option": "好調+",
                "cost": 40, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "好調+", "point": [0.50, 0.70]},
            "training": {"budget": 660, "deck_size": 2},
        },
        {
            "step": 327, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm", "target": "深呼吸+", "option": "好調+",
                "cost": 40, "variant": copy.deepcopy(step["record"]),
            }},
            "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
            "training": {"budget": 660, "deck_size": 2},
        },
        {
            "step": 328, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {"kind": "wait_training_grid", "reason": "unresolved training dialog"}},
            "planned_tap": None,
        },
        {
            "step": 329, "week": 9, "screen": "consult", "p_points": 660, "dry_run": False,
            "recommendation": {"best": {"kind": "wait_training_grid", "reason": "fresh training receipt required"}},
            "planned_tap": None,
        },
    ]
    saved_row = st_seed.to_dict()
    saved_row["status"] = "stopped"
    saved_row["started_at"] = 1798580000.0
    saved_row["updated_at"] = 1798583347.0
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved_row, ensure_ascii=False))

    class _Run(FakeProduceRun):
        tapped_at = 0.0

        async def frame(self):
            return frame

    monkeypatch.setattr(p, "SETTLE_FAST_S", 0)
    monkeypatch.setattr(p, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0)
    run = _Run(
        [v1, v2],
        args={"dry_run": "0", "max_steps": "1", "deals": "16", "resume_campaign": run_id},
        data_dir=tmp_path,
    )
    res = asyncio.run(p.produce_play(run))
    assert len(run.taps) == 1, (res, run.steps)
    assert run.taps[0][0] == "実行する"
    assert abs(run.taps[0][2][0] - 0.6972) < 1e-3 and abs(run.taps[0][2][1] - 0.90625) < 1e-3

    # 3. `transition_wait` preserves `tokubetsu_pending_confirm` on a delayed customize picker
    #    (without `カスタマイズメニュー`) within 30s & matching balance, but fails closed on
    #    stale proof, balance mismatch, or a generic `カスタマイズ確認` dialog.
    st_tw = p.ProduceState.from_dict(saved_row)
    st_tw.tokubetsu_pending_confirm = ("tap_customize_confirm", 1798583343.0, 660)
    delayed_picker = p.View(
        [
            p.El("text", (0.05, 0.03, 0.20, 0.03), "特別指導"),
            p.El("text", (0.50, 0.08, 0.10, 0.03), "660"),
            p.El("tile", (0.08, 0.25, 0.19, 0.10), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
            p.El("text", (0.30, 0.25, 0.20, 0.03), "深呼吸+"),
            p.El("button", (0.10, 0.55, 0.55, 0.07), "パラメータ追加", state="secondary"),
            p.El("text", (0.72, 0.57, 0.16, 0.03), "P 70"),
            p.El("button", (0.10, 0.63, 0.55, 0.07), "好調+", state="primary"),
            p.El("text", (0.72, 0.65, 0.16, 0.03), "P 40"),
            p.El("button", (0.126, 0.875, 0.356, 0.062), "キャンセル", state="secondary"),
            p.El("button", (0.518, 0.875, 0.356, 0.062), "実行する", state="primary"),
        ],
        1798583344.6,
    )
    assert p.parse_consult_screen(delayed_picker).is_custom_picker
    assert debit.transition_wait(st_tw, delayed_picker) == "await training debit after selection"
    assert debit.transition_wait(st_tw, p.View(delayed_picker.elements, 1798583380.0)) is None
    st_tw.p_points = 620
    assert debit.transition_wait(st_tw, delayed_picker) is None
    st_tw.p_points = 660
    dlg_view = p.View(
        [*delayed_picker.elements, p.El("dialog", (0.1, 0.6, 0.8, 0.05), "カスタマイズ確認")],
        1798583344.6,
    )
    assert debit.transition_wait(st_tw, dlg_view) is None

    # 4. Fail-closed negative mutations on Run #29 modal: both `verify()` and Rust `guard_check_training` block.
    st_neg = p.ProduceState.from_dict(saved_row)
    st_neg.tokubetsu_target_card = "深呼吸+"
    st_neg.tokubetsu_target_option = step["option_label"]
    st_neg.tokubetsu_selected_slot = [4, 6]
    st_neg.tokubetsu_pending_variant = step["record"]
    st_neg.tokubetsu_pending_cost = step["cost"]
    reason = "confirm verified training at 40P 深呼吸+ 好調+ 0,0,1"
    quote_json = json.dumps(
        dict(
            name="深呼吸+",
            card_id=entry["id"],
            previous=[0, 0, 0],
            option="好調+",
            next=[0, 0, 1],
            cost=40,
            balance=660,
            automatic_preview=False,
        ),
        ensure_ascii=False,
    )
    customs_path = str(CONFIG.data / "master" / "customs.json")
    negatives = [
        ("protected_prefix_zetsu", _run29_modal(1798583490.0, inline_glyph="絶"), "blind_confirm"),
        ("real_jp_multi_char", _run29_modal(1798583490.0, inline_glyph="確認"), "blind_confirm"),
        ("inline_digit_not_dropped", _run29_modal(1798583490.0, inline_glyph="3"), "blind_confirm"),
        ("inline_currency_not_dropped", _run29_modal(1798583490.0, inline_glyph="P"), "blind_confirm"),
        ("wrong_balance_math", _run29_modal(1798583490.0, after_p="610"), "blind_confirm"),
        ("wrong_cost", _run29_modal(1798583490.0, fee="70"), "blind_confirm"),
        ("wrong_card_tile", _run29_modal(1798583490.0, tile_text="ハイタッチ"), "blind_confirm"),
        ("wrong_card_title", _run29_modal(1798583490.0, title_text="ハイタッチ+"), "blind_confirm"),
        (
            "jewel_cue",
            _run29_modal(1798583490.0, extra=[p.El("text", (0.1, 0.25, 0.3, 0.025), "無償ジュエル")]),
            "jewel_spend",
        ),
        ("missing_prompt", _run29_modal(1798583490.0, include_prompt=False), "blind_confirm"),
    ]
    for label, bad_view, expected_cat in negatives:
        cleaned_bad = debit.receipt_lines(bad_view)
        assert debit.verify(bad_view, st_neg, step, frame) is None, label
        raw = _rust.load().guard_check_training(
            cleaned_bad, "実行する", reason, customs_path, quote_json
        )
        assert not raw["allowed"], label
        assert raw["decision"] == "block", label
        assert raw["category"] == expected_cat, (label, raw)


def test_opening_panel_wait_requires_matching_pending_review(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    data = json.loads((Path(__file__).with_name("fixtures") / "training_review.json").read_text())
    opening, view = (p.View.parse(data[key]) for key in ("opening", "first"))
    last = data["history"][-1]
    st = p.ProduceState(
        run_id="review", dry_run=False, week=last["week"], p_points=last["p_points"],
        history=data["history"], tokubetsu_target_option=last["recommendation"]["best"]["option"],
    )
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", data["sent_at"], st.p_points)
    assert debit.transition_wait(st, opening) == "await training debit after selection"
    header = next(e for e in opening.elements if e.text.endswith(debit.HEADER))
    for label in (debit.PROMPT, "実行後", st.tokubetsu_target_option, header.text):
        incomplete = replace(opening, elements=[e for e in opening.elements if e.text != label])
        assert debit.transition_wait(st, incomplete) is None
    assert debit.transition_wait(st, replace(opening, elements=[*opening.elements, view.find("実行する")])) is None
    for proof in (None, ("exit", opening.ts - 1, st.p_points),
                  ("tap_customize_confirm", opening.ts - 31, st.p_points),
                  ("tap_customize_confirm", opening.ts - 1, st.p_points + 1)):
        st.tokubetsu_pending_confirm = proof
        assert debit.transition_wait(st, opening) is None
        assert asyncio.run(debit.continue_review(object(), st, view, 16)) is view
        assert st.training_authorization is st.training_execution is None
