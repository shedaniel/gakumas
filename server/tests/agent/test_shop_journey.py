"""Offline controller journeys. Only _capture and HISTORY are archive reads.

The shop assessment is fixed to isolate execution from scoring variance. Picker
layouts and counterfactuals below are constructed from the archived controls.
"""
import asyncio
import json
from copy import deepcopy
from pathlib import Path

import pytest

from gk.agent import produce as p
from gk.agent.scene import El, View
from test_produce import FakeProduceRun, _el, _view

ROOT = Path(__file__).parent / "fixtures/shop_journey"
HISTORY = json.loads((ROOT / "history.json").read_text())
W5, DELETE, UPGRADE = "134007", "162741", "163243"
START = {W5: "2", DELETE: "8", UPGRADE: "7"}
EVENTS = {key: row["events"] for key, row in HISTORY.items()}


def _capture(name):
    return p._as_view(json.loads((ROOT / f"20261212-{name}.json").read_text())["payload"])


def _deck(case):
    # The second W13 segment starts with the first segment's unchanged deck.
    return HISTORY[W5 if case == W5 else DELETE]["end_deck"].copy()


def _start(case):
    return EVENTS[case][START[case]]


def _shop(case, *, budget=None):
    view = _capture("reopen-shop2")
    view.find("330").text = str(_start(case)["p_points"] if budget is None else budget)
    return view


def _picker(case, selected=None, *, names=None, price=100):
    request = _start(case)["best"]
    title = "強化" if case == UPGRADE else "削除"
    source = _capture("reopen-w5_delete")
    # Reuse detected grid boxes, leaving out the (separate) selected preview icon.
    tiles = source.all("tile")[1:]
    # Complete the short last row using a recorded column and row.
    right = max(tiles, key=lambda t: t.centre[0])
    bottom = max(tiles, key=lambda t: t.centre[1])
    tiles.append(_el("tile", "", right.box[0], bottom.box[1], *right.box[2:]))
    if names is None:
        names = [request["target"], "タイミングの基本", "思考の基本"]
    for tile, name in zip(tiles, names):
        tile.text = name
    header, cancel, confirm, cost = [e for e in source.all("button")
                                     if e.text in ("区削除", "キャンセル", "削除", "P 100")]
    header.text = confirm.text = title
    confirm.state = "primary" if selected else "dim"
    controls = [header, cancel, confirm]
    if price is not None:
        cost.text = f"P {price}"
        controls.append(cost)
    label = source.find("ステージングの基本", ("text",))
    label.text = selected or "スキルカードが選択されていません"
    assert len(names) <= len(tiles)
    return _view(*controls, label, *tiles[:len(names)])


def _payment(case):
    view = _capture("w13delete")
    # A counterfactual card cannot inherit タイミングの基本's printed effects.
    effects = {"5", "元気+5", "絶好調1ターン", "レッスン中1回", "強化確認"}
    view.elements = [e for e in view.elements if e.text not in effects]
    for e in view.elements:
        if e.text == "タイミングの基本":
            e.text = _start(case)["best"]["target"]
        if case == W5:
            e.text = {"420": "330", "320": "230"}.get(e.text, e.text)
        if case == UPGRADE:
            e.text = e.text.replace("削除", "強化")
            e.text = {"420": "320", "320": "220"}.get(e.text, e.text)
    if case == UPGRADE:
        # The source is a deletion dialog. Supply the second title from the upgrade layout.
        title = [e for e in view.all("text") if e.text == _start(case)["best"]["target"]][-1]
        x, y, w, h = title.box
        view.elements.append(_el("text", title.text + "+", x, (y + view.find("→").box[1]) / 2, w, h))
    return view


def _ledger(state):
    return state.deck.copy(), state.p_points, state.consult_delete_count, state.consult_upgrade_count


@pytest.fixture
def play(tmp_path, monkeypatch):
    original_scout = p._scout_live_scene

    def replay(case, *views, budget=None, deck=None, paid_upgrades=0, weeks=None):
        start = _start(case)
        request = start["best"]
        before = []

        def seed(state):
            state.campaign_origin = "offline"
            state.week = start["week"]
            state.deck = _deck(case) if deck is None else deck.copy()
            state.p_points = start["p_points"] if budget is None else budget
            state.consult_upgrade_count = paid_upgrades

        async def observe(r, view, state, deals, guard):
            if not before:
                seed(state)
            if weeks is not None:
                state.week = weeks[len(before)]
            before.append(_ledger(state))
            return await original_scout(r, view, state, deals, guard)

        def rank(cfg, *args, **kwargs):
            assert not args, "partial grid must not replace the shop assessment"
            assert cfg["deck"] == _deck(case)
            return [p.produce_pick.PickEval(request["target"], 0, request["delta_vs_base"], .5, 0)]

        monkeypatch.setattr(p, "_scout_live_scene", observe)
        for name in ("card_picks", "drink_picks", "deletions", "upgrades"):
            monkeypatch.setattr(p.produce_pick, "rank_" + name, lambda *a, **kw: [])
        monkeypatch.setattr(p.produce_pick, "rank_upgrades" if case == UPGRADE else "rank_deletions", rank)

        scenes = [deepcopy(v) for v in views]
        for i, v in enumerate(scenes):
            v.ts = 100 + i
        run = FakeProduceRun(scenes, args={"dry_run": "0", "max_steps": str(len(scenes))}, data_dir=tmp_path)
        summary = asyncio.run(p.produce_play(run))
        saved = json.loads(next((tmp_path / "produce/runs").glob("*.json")).read_text())
        assert not run.drags and not saved.get("guard_block"), summary
        labels = [label for label, _, _ in run.taps]
        ledger = (saved["deck"], saved["p_points"], saved["consult_delete_count"], saved["consult_upgrade_count"])
        return labels, before, ledger

    return replay


@pytest.mark.parametrize("case", [W5, DELETE])
def test_partial_delete_grid_returns_to_shop_once(play, case):
    ranking = EVENTS[case]["3" if case == W5 else "9"]["ranking"]
    assert _start(case)["best"]["target"] not in ranking
    if case == W5:
        assert "楽観的" in ranking and "楽観的+" in _deck(case)
    grid = _picker(case, names=[name for name in ranking if name])
    returned = _capture("reopen-shop_after_cancel") if case == W5 else _shop(case)
    # Wave 9C waits 1 frame when a ranked target is missing before cancelling.
    taps, before, final = play(case, _shop(case), grid, grid, returned)
    assert taps == ["削除 100", "キャンセル", "×終了"]
    assert before == [final] * 4 and final == (_deck(case), _start(case)["p_points"], 0, 0)


@pytest.mark.parametrize("case", [W5, DELETE, UPGRADE])
def test_exact_purchase_once_even_if_dialog_lingers(play, case):
    target = _start(case)["best"]["target"]
    payment = _payment(case)
    taps, before, final = play(case, _shop(case), _picker(case), _picker(case, target), payment, payment)
    label = "強化" if case == UPGRADE else "削除"
    assert taps == [label + " 100", target, label, label]
    budget = _start(case)["p_points"]
    expected = _deck(case)
    assert before[:4] == [(expected, budget, 0, 0)] * 4
    assert before[4:] == [final]  # the repeated frame sees the committed result
    if case == UPGRADE:
        expected[expected.index(target)] = target + "+"
    else:
        expected.remove(target)
    assert final == (expected, budget - 100, int(case != UPGRADE), int(case == UPGRADE))
    if case == UPGRADE:
        assert p.produce_master.consult_cost("upgrade", count=final[3]) == 125


@pytest.mark.parametrize("debit", [125, 150])
def test_free_w10_upgrade_preserves_w17_shop_price(play, debit):
    free = EVENTS[UPGRADE]["8"]["tap"]
    target = _start(UPGRADE)["best"]["target"]
    deck = _deck(UPGRADE)
    deck[deck.index(free + "+")] = free
    reward = _picker(UPGRADE, free, names=[free], price=None)
    shop = _shop(UPGRADE, budget=480)
    shop.find("強化 100").text = "強化 125"
    payment = _payment(UPGRADE)
    payment.find("320").text = "480"
    payment.find("220").text = str(480 - debit)

    taps, before, final = play(
        UPGRADE, reward, shop, _picker(UPGRADE, price=125), _picker(UPGRADE, target, price=125), payment,
        budget=480, deck=deck, paid_upgrades=1, weeks=[10, 17, 17, 17, 17],
    )
    assert before[0] == (deck, 480, 0, 1)
    assert before[1:] == [(_deck(UPGRADE), 480, 0, 1)] * 4
    assert taps[:4] == ["強化", "強化 125", target, "強化"]
    if debit == 125:
        assert taps[4:] == ["強化"]
        expected = _deck(UPGRADE)
        expected[expected.index(target)] = target + "+"
        assert final == (expected, 355, 0, 2)
        assert p.produce_master.consult_cost("upgrade", count=final[3]) == 150
    else:
        assert taps[4:] == ["キャンセル"]
        assert final == before[-1]


def test_archive_distinguishes_cancellation_charge_and_free_reward():
    early, deletion, upgrade = (EVENTS[case] for case in (W5, DELETE, UPGRADE))
    assert early["2"]["best"]["target"] == "楽観的+"
    assert early["3"]["tap"] == early["4"]["delete"] == "ステージングの基本"
    assert [early[str(i)]["tap"] for i in range(5, 9)] == ["ステージングの基本"] * 4
    assert p.parse_consult_screen(_capture("reopen-shop_after_cancel")).p_points == early["2"]["p_points"] == 330
    assert deletion["8"]["best"]["target"] == "眠気"
    assert deletion["9"]["tap"] == deletion["10"]["delete"] == "タイミングの基本"
    assert deletion["11"]["tap"] is None and deletion["11"]["action"] == "stop_unverified_delete"
    assert deletion["11"]["p_points"] == upgrade["1"]["p_points"] == 420
    assert upgrade["6"]["best"] == upgrade["7"]["best"]
    assert upgrade["7"]["best"]["target"] == "成功への道筋"
    assert all(_start(case)["best"]["price"] == 100 for case in START)
    assert [upgrade[i]["tap"] for i in ("8", "9")] == ["至高のエンタメ", "ポーズの基本"]
    assert upgrade["10"]["upgrade"] == upgrade["11"]["upgrade"] == "タイミングの基本"
    assert upgrade["12"]["tap"] == "タイミングの基本を強化しました"
    assert (upgrade["7"]["p_points"], upgrade["13"]["p_points"]) == (320, 220)
    assert [upgrade[i]["best"]["target"] for i in ("13", "14", "15")] == ["静かな意志", "静かな意志+", "静かな意志+"]
    assert upgrade["15"]["best"]["price"] == 110
    assert upgrade["16"]["p_points"] == upgrade["19"]["p_points"] == upgrade["25"]["p_points"] == 110
    assert upgrade["25"]["tap"] == "成功への道筋を強化しました"
    assert "タイミングの基本+" in HISTORY[UPGRADE]["end_deck"]
    assert "成功への道筋" in HISTORY[UPGRADE]["end_deck"]  # stale even after the free popup


@pytest.mark.parametrize("step", ["8", "9"])
def test_upgrade_uses_original_choice_in_both_archived_rankings(play, step):
    names = EVENTS[UPGRADE][step]["ranking"]
    target = _start(UPGRADE)["best"]["target"]
    assert names[0] != target and target in names
    taps, before, final = play(UPGRADE, _shop(UPGRADE), _picker(UPGRADE, names=names))
    assert taps == ["強化 100", target]
    assert before == [final] * 2 and final == (_deck(UPGRADE), 320, 0, 0)


@pytest.mark.parametrize("case", [W5, DELETE, UPGRADE])
def test_changed_preview_cancels_and_does_not_reopen_service(play, case):
    target = _start(case)["best"]["target"]
    if case == W5:
        wrong = _capture("reopen-w5_delete")
    else:
        wrong = _picker(case, EVENTS[case]["10"][_start(case)["best"]["kind"]])
    taps, before, final = play(case, _shop(case), _picker(case), wrong, _shop(case))
    assert taps == ["強化 100" if case == UPGRADE else "削除 100", target, "キャンセル", "×終了"]
    assert before == [final] * 4 and final == (_deck(case), _start(case)["p_points"], 0, 0)


@pytest.mark.parametrize("case", [DELETE, UPGRADE])
def test_insufficient_displayed_budget_overrides_old_balance(play, case):
    taps, _, final = play(case, _shop(case, budget=99))
    assert taps == ["×終了"] and final == (_deck(case), 99, 0, 0)


@pytest.mark.parametrize("case", [DELETE, UPGRADE])
def test_price_change_at_selected_preview_cannot_authorize_payment(play, case):
    target = _start(case)["best"]["target"]
    taps, before, final = play(case, _shop(case), _picker(case), _picker(case, target, price=125))
    assert taps[:2] == ["強化 100" if case == UPGRADE else "削除 100", target]
    assert taps[2:] in ([], ["キャンセル"])
    assert before == [final] * 3 and final == (_deck(case), _start(case)["p_points"], 0, 0)


@pytest.mark.parametrize("case", [DELETE, UPGRADE])
@pytest.mark.parametrize("fault", ["wrong_card", "extra_title", "wrong_level", "stale_balance", "wrong_debit", "two_confirms"])
def test_payment_must_agree_even_after_matching_preview(play, case, fault):
    target = _start(case)["best"]["target"]
    balance = _start(case)["p_points"]
    label = "強化" if case == UPGRADE else "削除"
    payment = _payment(case)
    title = [e for e in payment.all("text") if e.text == target][-1]
    if fault == "wrong_card":
        if case == DELETE:
            payment = _capture("w13delete")
        else:
            title.text = EVENTS[UPGRADE]["11"]["upgrade"]
    elif fault == "wrong_level":
        title.text += "+"
    elif fault == "extra_title":
        payment.elements.append(_el("text", "思考の基本", *title.box))
    elif fault == "stale_balance":
        payment.find(str(balance)).text = str(balance + 10)
        payment.find(str(balance - 100)).text = str(balance - 90)
    elif fault == "wrong_debit":
        payment.find(str(balance - 100)).text = str(balance - 125)
    elif fault == "two_confirms":
        payment.elements.append(deepcopy(next(e for e in payment.all("button") if e.state == "primary")))
    taps, before, final = play(case, _shop(case), _picker(case), _picker(case, target), payment)
    assert taps[:3] == [label + " 100", target, label]
    assert taps[3:] in ([], ["キャンセル"])
    assert before == [final] * 4 and final == (_deck(case), balance, 0, 0)


def test_w5_no_payment_from_unreadable_button_or_background_cards(play):
    target = _start(W5)["best"]["target"]
    modal = _capture("reopen-w5_delete_modal")
    taps, before, final = play(W5, _shop(W5), _picker(W5), _picker(W5, target), modal)
    assert taps[:3] == ["削除 100", target, "削除"]
    assert taps[3:] in ([], ["X キャンセル"])
    assert before == [final] * 4 and final == (_deck(W5), 330, 0, 0)


def test_post_shop_free_reward_updates_only_earned_card(play):
    event = EVENTS[UPGRADE]["25"]
    deck = HISTORY[UPGRADE]["end_deck"].copy()
    reward = _view(_el("text", event["tap"]))
    taps, before, final = play(UPGRADE, reward, budget=event["p_points"], deck=deck, paid_upgrades=1)
    assert taps == [event["tap"]]
    assert before == [(deck, 110, 0, 1)]
    deck[deck.index("成功への道筋")] = "成功への道筋+"
    assert final == (deck, 110, 0, 1)


def test_upgrade_badge_disqualifies_the_base_tile(play):
    picker = _picker(UPGRADE)
    target = _start(UPGRADE)["best"]["target"]
    tile = picker.find(target, ("tile",))
    picker.elements.append(_el("badge", "", *tile.box))
    # Wave 9C waits 1 frame when a ranked upgrade target is missing before cancelling.
    taps, before, final = play(UPGRADE, _shop(UPGRADE), picker, picker, _shop(UPGRADE))
    assert taps == ["強化 100", "キャンセル", "×終了"]
    assert before == [final] * 4 and final == (_deck(UPGRADE), 320, 0, 0)


def test_w5_changed_level_in_preview_cannot_remove_base_copy(play):
    base = _start(W5)["best"]["target"].removesuffix("+")
    assert base in _deck(W5) and base + "+" in _deck(W5)
    taps, before, final = play(W5, _shop(W5), _picker(W5), _picker(W5, base), _shop(W5))
    assert taps == ["削除 100", base + "+", "キャンセル", "×終了"]
    assert before == [final] * 4 and final == (_deck(W5), 330, 0, 0)


def test_wrong_upgrade_payment_backs_out_of_selected_picker_without_retry(play):
    target = _start(UPGRADE)["best"]["target"]
    actual = EVENTS[UPGRADE]["11"]["upgrade"]
    payment = _payment(UPGRADE)
    for e in payment.elements:
        if e.text == target:
            e.text = actual
    taps, before, final = play(
        UPGRADE, _shop(UPGRADE), _picker(UPGRADE), _picker(UPGRADE, target),
        payment, _picker(UPGRADE, actual), _shop(UPGRADE),
    )
    assert taps == ["強化 100", target, "強化", "キャンセル", "キャンセル", "×終了"]
    assert before == [final] * 6 and final == (_deck(UPGRADE), 320, 0, 0)


def test_interrupted_w13_payment_cancels_both_layers_and_preserves_deck(tmp_path):
    from gk.agent import shop_cancel

    state = p.ProduceState("offline", campaign_origin="offline", week=13, deck=_deck(DELETE),
                           p_points=420, dry_run=False)
    for row in EVENTS[DELETE].values():
        state.prior_history.append({
            "screen": row["screen"], "week": row["week"],
            "recommendation": {k: row[k] for k in ("best", "action", "delete") if k in row},
            "planned_tap": {"label": row["tap"]} if row["tap"] else None,
        })
    first = _capture("w13delete")
    # No second captured read. Simulate a fresh identical frame, then the
    # underlying selected picker and the unchanged balance observed at #1.
    scenes = [deepcopy(first), _picker(DELETE, EVENTS[DELETE]["10"]["delete"]), _shop(DELETE)]
    for i, scene in enumerate(scenes, 1):
        scene.ts = first.ts + i
    run = FakeProduceRun(scenes, data_dir=tmp_path)
    result = asyncio.run(shop_cancel.recover(run, p.ProduceGuard(), first, state))
    assert result is scenes[-1] and p.parse_consult_screen(result).p_points == 420
    assert [t[0] for t in run.taps] == ["キャンセル", "キャンセル"]
    assert "delete" in state.consult_skip_actions
    assert _ledger(state) == (_deck(DELETE), 420, 0, 0)


@pytest.mark.parametrize("case", [DELETE, UPGRADE])
def test_picker_cost_increase_prevents_selection(play, case):
    taps, before, final = play(case, _shop(case), _picker(case, price=125))
    assert taps[:1] == ["強化 100" if case == UPGRADE else "削除 100"]
    assert taps[1:] in ([], ["キャンセル"])
    assert before == [final] * 2 and final == (_deck(case), _start(case)["p_points"], 0, 0)


def test_w13_card_selection_cannot_silently_change_upgrade_level(monkeypatch):
    # The 110 P exchange at #13-15 is separate from the 100 P upgrade.
    offer = EVENTS[UPGRADE]["13"]["best"]
    selected = EVENTS[UPGRADE]["14"]["best"]
    shop = _shop(UPGRADE, budget=220)
    tile = shop.find("ひと呼吸", ("tile",))
    tile.text = offer["target"]
    price = min((e for e in shop.all("button") if e.text == "100"),
                key=lambda e: abs(e.centre[0] - tile.centre[0]))
    price.text = str(offer["price"])
    shop.find("交換する").state = "primary"
    heading = shop.find("Pポイントと交換するものを選んでください")
    heading.text = selected["target"]
    deck = HISTORY[UPGRADE]["end_deck"].copy()
    deck.remove(selected["target"])  # before the exchange, after the 100 P upgrade
    state = p.ProduceState("offline", campaign_origin="offline", week=13, deck=deck.copy(),
                           p_points=220, consult_upgrade_count=1, consult_selected_target=deepcopy(offer))
    for name in ("card_picks", "drink_picks", "deletions", "upgrades"):
        monkeypatch.setattr(p.produce_pick, "rank_" + name, lambda *a, **kw: [])
    assert p.parse_consult_screen(shop).selected_name == "静かな意志+"
    assert p.scout_scene(shop, state)["planned_tap"] is None
    assert _ledger(state) == (deck, 220, 0, 1)


def test_merged_deletion_panel_requires_its_own_icon_and_exact_balance():
    from gk.agent import shop_cancel
    import os

    data = Path(os.environ.get("GK_DATA", "../data"))
    source = next(data.glob("produce/runs/20261213-114945-*.json"), None)
    if not source:
        pytest.skip("private W8 archive absent")
    with (data / "produce/evidence" / source.stem / "events.jsonl").open() as events:
        for row in map(json.loads, events):
            if row["event"] == "scene":
                scene = row["scene"]
    view = p._as_view(scene)
    saved = json.loads(source.read_text())
    state = p.ProduceState("test", idol=saved["idol"], plan=saved["plan"], dry_run=False)
    state.week = saved["week"]
    state.prior_history = saved["history"]
    state.campaign_origin = saved["campaign_origin"]
    state.deck = saved["deck"]
    state.p_points = saved["p_points"]
    state.consult_delete_count = saved["consult_delete_count"]
    state.consult_delete_request = state.prior_history[-4]["recommendation"]["best"]
    assert shop_cancel.payment(view, state)
    def cost():
        return p._verified_delete_receipt(view, "視線の基本", state, "削除")
    assert cost() == 125
    view.find("225").text = "220"
    assert cost() is None
    view.find("220").text = "225"
    panel = next(e for e in view.all("button") if "元気+" in e.text)
    printed = panel.text
    panel.text = printed.replace("視線の基本", "視線の基本+")
    assert cost() is None
    panel.text = printed
    icon = next(e for e in view.all("tile") if e.text == "視線の基本" and e.centre[1] > view.find("Pポイント").centre[1])
    icon.text = "思考の基本"
    assert cost() is None


def test_selected_shop_reprices_the_verified_upgrade():
    import cv2
    from gk.agent import shop_target
    from gk.config import CONFIG
    from types import SimpleNamespace

    source = next(CONFIG.data.glob("produce/runs/20261213-172035-*.json"), None)
    if not source:
        pytest.skip("private W17 shop preview absent")
    state = p.ProduceState.from_dict(json.loads(source.read_text()))
    state.prior_history, state.history = state.history, []
    folder = CONFIG.data/"produce/evidence"/source.stem
    with (folder/"events.jsonl").open() as log:
        rows = [r for r in map(json.loads, log) if r["event"] == "scene"][-2:]
    views = [p._as_view(row["scene"]) for row in rows]
    frames = [cv2.imread(str(folder/row["image"]["file"])) for row in rows]
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frames.pop(0)),
                          scene=lambda *args: asyncio.sleep(0, result=views[1]))
    asyncio.run(shop_target.resume_preview(run, views[0], state))
    pending = state.consult_selected_target
    assert [(name,price) for name,price,_ in pending["review_stock"]] == [
        ("魅惑のパフォーマンス+",105), ("始まりの合図+",110), ("情熱ターン+",110), ("天真爛漫",100)]
    assert state.consult_skip_actions == {"upgrade","delete"}
    state.p_points -= 1
    with pytest.raises(ValueError):
        shop_target.selected_stock(views[1], None, state, pending)


def test_saved_upgrade_payment_requires_ordered_titles():
    from gk.agent import upgrade_receipt
    from gk.config import CONFIG

    log = next(CONFIG.data.glob("produce/evidence/20261213-172035-*/events.jsonl"), None)
    if not log:
        pytest.skip("private W17 upgrade payment absent")
    with log.open() as events:
        view = p._as_view(next(r["scene"] for r in map(json.loads, events) if r["seq"] == 70))
    name = "鳴り止まない拍手"
    state = p.ProduceState("offline", week=17, p_points=550, deck=[name])
    state.consult_upgrade_request = dict(target=name, phase="payment", ts=view.ts-1, price=100)
    view.elements.reverse()

    def decision():
        result = {}
        upgrade_receipt.plan(view, state, None, result)
        return result["recommendation"]

    payment = decision()
    assert payment == dict(action="pay_upgrade", upgrade=name, price=100)
    before, = [e for e in view.all("text") if e.text == name and e.centre[1] > upgrade_receipt.debit_prompt(view)[0].centre[1]]
    after, = [e for e in view.all("text") if e.text == name + "+"]
    before.box, after.box = after.box, before.box
    assert decision()["action"] == "cancel_upgrade"
    view.elements.remove(after)
    assert decision()["action"] == "cancel_upgrade"
    upgrade_receipt.record(state, payment, view.ts)
    assert _ledger(state) == ([name + "+"], 450, 0, 1)


@pytest.mark.parametrize("winner", ["buy_card", "buy_drink", "upgrade", "delete", "exit"])
def test_newly_verified_preview_can_change_shop_action(monkeypatch, winner):
    import cv2
    from gk.agent import terminal
    from gk.config import CONFIG

    source = next(CONFIG.data.glob("produce/runs/20261213-172035-*.json"), None)
    if not source:
        pytest.skip("private selected shop archive absent")
    state = p.ProduceState.from_dict(json.loads(source.read_text()))
    state.week = 13
    state.final_visit_confirmed = False
    state.drinks = state.drinks[:2]  # leave an open slot under the live 3/3 P-drink limit
    state.consult_selected_target = next(row["recommendation"]["best"] for row in reversed(state.history)
                                         if row.get("planned_tap"))
    folder = CONFIG.data / "produce/evidence" / source.stem
    with (folder / "events.jsonl").open() as log:
        frames = [r for r in map(json.loads, log) if r["event"] == "scene"][-2:]

    def compare(st, cs, cards, drinks, deals, slot_key):
        assert [(c.name, c.price) for c in cards] == [
            ("魅惑のパフォーマンス+", 105), ("始まりの合図+", 110), ("情熱ターン+", 110), ("天真爛漫", 100)]
        assert len(drinks) == 4
        if winner == "exit":
            return [], {}, []
        el = {"buy_card": cards[0].el, "buy_drink": drinks[0].el,
              "upgrade": cs.upgrade_el, "delete": cs.delete_el}[winner]
        return [dict(kind=winner, slot=slot_key(el.centre), label=el.text, point=list(el.centre))], {}, []

    monkeypatch.setattr(terminal, "shop", compare)
    def read(row):
        return p.scout_scene(row["scene"], state, training_frame=cv2.imread(str(folder / row["image"]["file"])))

    assert read(frames[0])["planned_tap"] is None
    result = read(frames[1])
    assert result["recommendation"]["best"]["kind"] == winner
    assert result["planned_tap"]["label"] != "交換する"


def test_consult_post_receipt_transition_waits_and_fails_closed():
    """Post-receipt dimmed/missing 相談 exit button uses wait_shop_transition within 8s and fails closed otherwise."""
    base_view = _shop(W5, budget=73)
    base_view.ts = 1000.0

    def _dim_exit(view, *, drop=False):
        cloned = deepcopy(view)
        exit_el = p._consult_exit_button(cloned)
        assert exit_el is not None
        if drop:
            cloned.elements = [e for e in cloned.elements if e is not exit_el]
        else:
            exit_el.state = "dim"
        return cloned

    def _state_with_last(ev):
        st = p.ProduceState(
            "run21-w17",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            week=17,
            p_points=73,
            stamina=45,
            max_stamina=45,
            deck=["軌道修正+"],
            campaign_origin="20261228-110403-初-legend-葛城リーリヤ_Agitato_",
            campaign_parent="20261228-132029-初-legend-葛城リーリヤ_Agitato_",
        )
        if ev is not None:
            st.history.append(ev)
        return st

    card_receipt_ev = {
        "ts": 1000.0,
        "step": 1,
        "screen": "popup_reward",
        "week": 17,
        "recommendation": {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "軌道修正+",
        },
        "planned_tap": {
            "label": "} 軌道修正+",
            "point": [0.5, 0.68],
            "reason": "acknowledge confirmed 相談 card 軌道修正+",
        },
    }
    delete_receipt_ev = {
        "ts": 1000.0,
        "step": 1,
        "screen": "popup_reward",
        "week": 17,
        "recommendation": {
            "action": "dismiss_popup",
            "cues": ["を削除しました"],
        },
        "planned_tap": {
            "label": "ファンサを削除しました",
            "point": [0.5, 0.77],
            "reason": "dismiss reward popup (を削除しました)",
        },
    }

    # Positive: within 8.0s of dismissing a confirmed 相談 card/delete receipt, dim or missing 終了 -> wait_shop_transition.
    for ev in (card_receipt_ev, delete_receipt_ev):
        for drop in (False, True):
            for dt in (2.34, 5.60, 8.0):
                v = _dim_exit(base_view, drop=drop)
                v.ts = 1000.0 + dt
                res = p.scout_scene(v, _state_with_last(ev))
                assert res["screen"] == "consult"
                assert res["planned_tap"] is None
                assert res["recommendation"] == {
                    "action": "wait_shop_transition",
                    "reason": "awaiting 相談 post-receipt transition",
                }

    # Fail-closed negatives: stale (>8s), clock skew (<0), wrong week, unrelated popup, or no prior tap -> wait_shop.
    negatives = [
        (card_receipt_ev, 1008.1),
        (card_receipt_ev, 999.9),
        ({**card_receipt_ev, "week": 16}, 1002.0),
        (
            {
                "ts": 1000.0,
                "step": 1,
                "screen": "popup_reward",
                "week": 17,
                "recommendation": {"action": "dismiss_popup"},
                "planned_tap": {"label": "OK", "point": [0.5, 0.7], "reason": "dismiss generic popup"},
            },
            1002.0,
        ),
        (None, 1002.0),
    ]
    for ev, ts in negatives:
        v = _dim_exit(base_view, drop=False)
        v.ts = ts
        res = p.scout_scene(v, _state_with_last(ev))
        assert res["screen"] == "consult"
        assert res["planned_tap"] is None
        assert res["recommendation"] == {
            "action": "wait_shop",
            "reason": "awaiting 相談 overlay or transition",
        }


def test_run21_w17_consult_post_receipt_survives_five_settling_frames_and_resumes(tmp_path):
    """Run #21 W17 post-receipt settling survives >4 dimmed frames and resumes cleanly via resume_campaign."""
    import shutil
    import time

    from gk.agent import campaign_state
    from gk.config import CONFIG

    scene_path = Path("/tmp/run21_agitato_w18b_scene.json")
    run_id = "20261228-135507-初-legend-葛城リーリヤ_Agitato_"
    src_runs = CONFIG.data / "produce/runs"
    if not (scene_path.is_file() and (src_runs / f"{run_id}.json").is_file()):
        pytest.skip("Run #21 W17 saved scene or checkpoint absent")

    # Build an isolated copy of ONLY the Run #21 lineage up to and including run_id
    # (never newer segments), so restore and resume_campaign never depend on live CONFIG.data.
    isolated = tmp_path / "data"
    dst_runs = isolated / "produce/runs"
    dst_runs.mkdir(parents=True)
    cur_id, seen = run_id, set()
    while cur_id and cur_id not in seen:
        seen.add(cur_id)
        seg_json = src_runs / f"{cur_id}.json"
        if not seg_json.is_file():
            pytest.skip(f"Run #21 lineage segment absent: {cur_id}")
        shutil.copy2(seg_json, dst_runs / seg_json.name)
        seg_jsonl = src_runs / f"{cur_id}.jsonl"
        if seg_jsonl.is_file():
            shutil.copy2(seg_jsonl, dst_runs / seg_jsonl.name)
        cur_id = json.loads(seg_json.read_text()).get("campaign_parent")

    # 1. Verify direct scout_scene replay on the settled W17 consult scene allows tapping 終了.
    settled = p._as_view(json.loads(scene_path.read_text())["payload"])
    st = p.ProduceState("replay")
    campaign_state.restore(isolated, st, expected_id=run_id)
    res = p.scout_scene(settled, st)
    assert res["screen"] == "consult"
    assert res["planned_tap"] is not None
    assert res["planned_tap"]["label"] == "終了"
    guard = p.ProduceGuard()
    assert guard.check_tap(settled, res["planned_tap"]["label"], res["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Verify 5 consecutive dimmed post-receipt frames (steps 2-6, > NO_PLANNED_TAP_MAX_STREAK=4)
    #    return wait_shop_transition without tripping the 4-frame stall stop, then settled frame taps 終了.
    receipt_ts = next(ev["ts"] for ev in reversed(st.prior_history) if ev.get("planned_tap"))
    for dt in (2.34, 3.37, 4.32, 5.60, 6.80):
        dimmed = deepcopy(settled)
        p._consult_exit_button(dimmed).state = "dim"
        dimmed.ts = receipt_ts + dt
        step_res = p.scout_scene(dimmed, st)
        assert step_res["planned_tap"] is None
        assert step_res["recommendation"] == {
            "action": "wait_shop_transition",
            "reason": "awaiting 相談 post-receipt transition",
        }

    # 3. Verify resume_campaign on the isolated lineage copy (never mutating live data/produce/runs/).
    class _Fresh(FakeProduceRun):
        async def scene(self, *args, **kwargs):
            view = deepcopy(await super().scene(*args, **kwargs))
            view.ts = time.time()
            return view

    dry_run = _Fresh(
        [deepcopy(settled) for _ in range(3)],
        args={"resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=isolated,
    )
    assert asyncio.run(p.produce_play(dry_run)) == "dry_run: matching campaign checkpoint"

    live_sim = _Fresh(
        [deepcopy(settled) for _ in range(6)],
        args={"resume_campaign": run_id, "dry_run": "0", "max_steps": "1"},
        data_dir=isolated,
    )
    summary = asyncio.run(p.produce_play(live_sim))
    assert "reached max_steps=1" in summary
    assert len(live_sim.taps) == 1
    assert live_sim.taps[0][0] == "終了"


def _run23_upgrade_confirm_view(
    *,
    ts: float = 1798486886.0,
    card: str = "ステップの基本",
    price: str | None = "100",
    include_dialog: bool = False,
) -> p.View:
    """Inlined Run #23 W13 `相談` `upgrade_pick` (`強化確認`) fixture from `/tmp/run23_agitato_final_scene.json`."""
    elements = [
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        _el("button", "3", 0.8778, 0.0833, 0.0741, 0.0385, state="dim"),
        _el("button", "強化確認", 0.0481, 0.2073, 0.2074, 0.0385, state="secondary"),
        _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "☃", 0.5222, 0.8771, 0.1185, 0.0583, state="primary"),
        _el("button", "強化", 0.6407, 0.8771, 0.2333, 0.0583, state="primary"),
        _el("button", "P", 0.6, 0.925, 0.1926, 0.025, state="dim"),
        _el("text", card, 0.263, 0.0781, 0.2981, 0.0344),
        _el("text", "パラメータ+6", 0.2889, 0.1177, 0.2648, 0.0302),
        _el("text", "好調2ターン", 0.287, 0.1458, 0.3074, 0.0312),
        _el("text", "レッスン中1回", 0.2667, 0.176, 0.2315, 0.0281),
        _el("text", f"{card}+", 0.2648, 0.3135, 0.3222, 0.0312),
        _el("text", "パラメータ+8", 0.2926, 0.3542, 0.2593, 0.025),
        _el("text", "好調3ターン", 0.287, 0.3792, 0.3074, 0.0312),
        _el("text", "レッスン中1回", 0.2667, 0.4094, 0.2315, 0.0281),
        _el("badge", "", 0.2093, 0.3646, 0.0204, 0.0115),
        p.El("tile", (0.05, 0.0854, 0.2, 0.1125), card, "", False, "card"),
        p.El("tile", (0.05, 0.3187, 0.2, 0.1125), card, "", False, "card"),
        p.El("tile", (0.1093, 0.5437, 0.1685, 0.0938), "ステップの基本", "", False, "card"),
        p.El("tile", (0.3111, 0.5448, 0.1704, 0.0938), "エキサイト", "", False, "card"),
        p.El("tile", (0.113, 0.6594, 0.1648, 0.0927), "視線の基本", "", False, "card"),
        p.El("tile", (0.5185, 0.6594, 0.1667, 0.0927), "深呼吸", "", False, "card"),
    ]
    if price is not None:
        elements.append(_el("text", price, 0.6352, 0.9229, 0.1259, 0.0292))
    if include_dialog:
        elements.append(_el("dialog", "確認", 0.08, 0.25, 0.84, 0.50))
    return _view(*elements, ts=ts)


def _run23_upgrade_payment_modal(
    *,
    ts: float = 1798486889.0,
    before_card: str = "ステップの基本",
    after_card: str = "ステップの基本+",
    p_before: str = "460",
    p_after: str = "360",
) -> p.View:
    """Paid upgrade confirmation modal (`Pポイントを使用してスキルカードを強化しますか?`) for Run #23 W13."""
    return _view(
        _el("text", "スキルカード強化", 0.32, 0.20, 0.36, 0.03),
        _el("text", "Pポイントを使用してスキルカードを強化しますか?", 0.12, 0.25, 0.76, 0.03),
        _el("text", before_card, 0.28, 0.34, 0.30, 0.03),
        _el("text", after_card, 0.28, 0.48, 0.32, 0.03),
        _el("text", p_before, 0.36, 0.61, 0.08, 0.03),
        _el("text", "→", 0.48, 0.61, 0.04, 0.03),
        _el("text", p_after, 0.56, 0.61, 0.08, 0.03),
        _el("button", "キャンセル", 0.12, 0.70, 0.34, 0.06, state="secondary"),
        _el("button", "強化", 0.54, 0.70, 0.34, 0.06, state="primary"),
        ts=ts,
    )


def test_wave63c_upgrade_payment_phase_waits_for_prompt_and_fails_closed_on_mismatches():
    """Wave 63C: `phase=='payment'` must wait when `debit_prompt` has not appeared yet (even if
    the preview price pill is occluded/dropped), then strictly verify target & debit once open."""
    from gk.agent import upgrade_receipt

    st = p.ProduceState(
        "wave63c-pay",
        week=13,
        p_points=460,
        deck=["深呼吸", "ステップの基本", "視線の基本", "エキサイト"],
        consult_upgrade_count=0,
    )
    v_preview = _run23_upgrade_confirm_view(ts=1000.0)
    st.consult_upgrade_request = {"target": "ステップの基本", "price": 100, "ts": 999.0, "phase": "preview"}

    # 1. Preview phase confirms 強化 (`preview_upgrade`) and passes ProduceGuard.
    r_prev = p.scout_scene(v_preview, st)
    assert r_prev["screen"] == "upgrade_pick"
    assert r_prev["recommendation"] == {"upgrade": "ステップの基本", "action": "preview_upgrade", "price": 100}
    assert r_prev["planned_tap"] is not None and r_prev["planned_tap"]["label"] == "強化"
    assert p.ProduceGuard().check_tap(v_preview, "強化", r_prev["planned_tap"]["reason"])["decision"] == "allow"
    upgrade_receipt.record(st, r_prev["recommendation"], v_preview.ts)
    assert st.consult_upgrade_request["phase"] == "payment"

    # 2. Transition frame in `phase=='payment'` where `debit_prompt` is absent AND price pill is dropped:
    #    must wait cleanly (`wait_upgrade`), never cancel as unverified upgrade.
    v_transition = _run23_upgrade_confirm_view(ts=1001.1, price=None)
    r_wait = p.scout_scene(v_transition, st)
    assert r_wait["recommendation"] == {"action": "wait_upgrade", "target": "ステップの基本"}
    assert r_wait["planned_tap"] is None
    assert "upgrade" not in st.consult_skip_actions

    # 3. Payment modal appears with exact target + balance (460 -> 360): confirms `pay_upgrade`.
    v_pay = _run23_upgrade_payment_modal(ts=1002.2)
    r_pay = p.scout_scene(v_pay, st)
    assert r_pay["recommendation"] == {"upgrade": "ステップの基本", "action": "pay_upgrade", "price": 100}
    assert r_pay["planned_tap"] is not None and r_pay["planned_tap"]["label"] == "強化"
    upgrade_receipt.record(st, r_pay["recommendation"], v_pay.ts)
    assert st.p_points == 360
    assert st.consult_upgrade_count == 1
    assert "ステップの基本+" in st.deck and "ステップの基本" not in st.deck

    # 4. Negative fail-closed checks: wrong card or wrong price in preview OR payment modal still cancels.
    for label, view_bad, phase, expect_payment_layer in (
        ("preview_wrong_card", _run23_upgrade_confirm_view(ts=1000.0, card="視線の基本"), "preview", False),
        ("preview_wrong_price", _run23_upgrade_confirm_view(ts=1000.0, price="150"), "preview", False),
        ("payment_wrong_card", _run23_upgrade_payment_modal(ts=1002.2, before_card="視線の基本", after_card="視線の基本+"), "payment", True),
        ("payment_wrong_price", _run23_upgrade_payment_modal(ts=1002.2, p_after="310"), "payment", True),
    ):
        st_bad = p.ProduceState(
            f"wave63c-{label}",
            week=13,
            p_points=460,
            deck=["深呼吸", "ステップの基本", "視線の基本", "エキサイト"],
            consult_upgrade_count=0,
        )
        st_bad.consult_upgrade_request = {"target": "ステップの基本", "price": 100, "ts": view_bad.ts - 1.0, "phase": phase}
        r_bad = p.scout_scene(view_bad, st_bad)
        assert r_bad["recommendation"]["action"] == "cancel_upgrade", (label, r_bad)
        assert r_bad["recommendation"]["payment_layer"] is expect_payment_layer, (label, r_bad)
        assert r_bad["planned_tap"] is not None and r_bad["planned_tap"]["label"] == "キャンセル", (label, r_bad)


def test_wave63c_skipped_upgrade_pick_backs_out_instead_of_stalling():
    """Wave 63C: when `'upgrade' in st.consult_skip_actions` on `upgrade_pick`, tap `キャンセル`
    to exit cleanly instead of stalling with `planned_tap=None`; fail closed if a dialog is open."""
    st = p.ProduceState(
        "wave63c-skip-backout",
        week=13,
        p_points=460,
        deck=["深呼吸", "ステップの基本", "視線の基本"],
    )
    st.consult_skip_actions.add("upgrade")

    v = _run23_upgrade_confirm_view(ts=1000.0)
    res = p.scout_scene(v, st)
    assert res["screen"] == "upgrade_pick"
    assert res["recommendation"] == {"action": "cancel_upgrade", "upgrade": None}
    assert res["planned_tap"] is not None
    assert res["planned_tap"]["label"] == "キャンセル"
    assert res["planned_tap"]["missing_upgrade_target"] is True
    assert p.ProduceGuard().check_tap(v, "キャンセル", res["planned_tap"]["reason"], allow_cancel=True)["decision"] == "allow"

    # With an open dialog, fail closed (`wait_upgrade`, no tap).
    v_dlg = _run23_upgrade_confirm_view(ts=1001.0, include_dialog=True)
    res_dlg = p.scout_scene(v_dlg, st)
    assert res_dlg["planned_tap"] is None


def test_wave63c_resume_campaign_recovers_spurious_payment_cancel_and_rejects_mismatches(tmp_path):
    """Wave 63C: `resume_campaign` from Run #23's exact `consult -> select_upgrade -> preview_upgrade
    -> cancel_upgrade(payment_layer=False)` sequence recovers `phase='preview'`, confirms `強化`,
    and strictly rejects wrong card or wrong price."""
    runs_dir = p.runs_dir(tmp_path)
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = "20261228-193304-初-legend-auto"
    history = [
        {
            "ts": 100.0,
            "step": 53,
            "screen": "consult",
            "week": 13,
            "p_points": 460,
            "recommendation": {
                "best": {
                    "kind": "upgrade",
                    "target": "ステップの基本",
                    "price": 100,
                    "label": "☃ 強化 100",
                    "point": [0.28, 0.76],
                    "delta_vs_base": 1490.75,
                    "terminal": True,
                }
            },
            "planned_tap": {"label": "☃ 強化 100", "point": [0.28, 0.76], "reason": "相談 upgrade ステップの基本"},
        },
        {
            "ts": 102.0,
            "step": 55,
            "screen": "upgrade_pick",
            "week": 13,
            "p_points": 460,
            "recommendation": {"action": "select_upgrade", "upgrade": "ステップの基本", "price": 100},
            "planned_tap": {"label": "ステップの基本", "point": [0.19, 0.59], "reason": "select_upgrade ステップの基本 (100 P)"},
        },
        {
            "ts": 103.0,
            "step": 56,
            "screen": "upgrade_pick",
            "week": 13,
            "p_points": 460,
            "recommendation": {"action": "preview_upgrade", "upgrade": "ステップの基本", "price": 100},
            "planned_tap": {"label": "強化", "point": [0.76, 0.91], "reason": "preview_upgrade ステップの基本 (100 P)"},
        },
        {
            "ts": 104.0,
            "step": 57,
            "screen": "upgrade_pick",
            "week": 13,
            "p_points": 460,
            "recommendation": {"action": "cancel_upgrade", "target": "ステップの基本", "payment_layer": False},
            "planned_tap": {"label": "キャンセル", "point": [0.30, 0.91], "reason": "cancel unverified upgrade", "missing_upgrade_target": True},
        },
    ]
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "idol": "",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 13,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 460,
                "stats": {"vo": 645, "da": 600, "vi": 1364},
                "deck": ["深呼吸", "ステップの基本", "視線の基本", "エキサイト"],
                "items": ["天性の才能"],
                "drinks": ["スタミナ爆発ドリンク"],
                "consult_upgrade_count": 0,
                "consult_delete_count": 1,
                "campaign_origin": run_id,
                "started_at": 90.0,
                "updated_at": 105.0,
                "history": history,
            },
            ensure_ascii=False,
        )
    )

    v1 = _run23_upgrade_confirm_view(ts=200.0)
    v2 = _run23_upgrade_confirm_view(ts=201.0)
    base_args = {
        "scenario": "初",
        "difficulty": "legend",
        "plan": "センス",
        "resume_campaign": run_id,
        "max_steps": "1",
    }

    r_dry = FakeProduceRun([deepcopy(v1), deepcopy(v2)], args={**base_args, "dry_run": "1"}, data_dir=tmp_path)
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    # Negative fail-closed: wrong card selected or wrong price must refuse recovery with zero taps.
    for label, kwargs in (
        ("wrong_card", {"card": "視線の基本"}),
        ("wrong_price", {"price": "150"}),
    ):
        vb1 = _run23_upgrade_confirm_view(ts=200.0, **kwargs)
        vb2 = _run23_upgrade_confirm_view(ts=201.0, **kwargs)
        r_bad = FakeProduceRun([vb1, vb2], args={**base_args, "dry_run": "0"}, data_dir=tmp_path)
        bad_summary = asyncio.run(p.produce_play(r_bad))
        assert "stopped safely: unverified paid upgrade_pick" in bad_summary, (label, bad_summary)
        assert r_bad.taps == [], (label, r_bad.taps)

    r_live = FakeProduceRun([deepcopy(v1), deepcopy(v2)], args={**base_args, "dry_run": "0"}, data_dir=tmp_path)
    summary = asyncio.run(p.produce_play(r_live))
    assert "reached max_steps=1" in summary
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "強化"


def test_wave73o_consult_confirmed_bought_slots_respects_week_and_confirm_exit():
    """Wave 73O: `consult_confirmed_bought_slots` collects same-week `confirm_exchange` slots
    with `planned_tap` and resets cleanly on `confirm_exit`."""
    rows = [
        {
            "week": 16,
            "planned_tap": {"label": "交換", "point": [0.5, 0.6]},
            "recommendation": {"best": {"kind": "confirm_exchange", "slot": [2, 4]}},
        },
        {
            "week": 17,
            "planned_tap": None,
            "recommendation": {"best": {"kind": "confirm_exchange", "slot": [8, 4]}},
        },
        {
            "week": 17,
            "planned_tap": {"label": "リスタート", "point": [0.39, 0.43]},
            "recommendation": {"best": {"kind": "buy_card", "slot": [4, 4]}},
        },
        {
            "week": 17,
            "planned_tap": {"label": "交換", "point": [0.5, 0.6]},
            "recommendation": {"best": {"kind": "confirm_exchange", "slot": [4, 4]}},
        },
    ]
    assert p.consult_confirmed_bought_slots(rows, 17) == {(4, 4)}

    rows_after_exit = [
        *rows,
        {
            "week": 17,
            "planned_tap": {"label": "終了", "point": [0.7, 0.6]},
            "recommendation": {"best": {"kind": "confirm_exit"}},
        },
        {
            "week": 17,
            "planned_tap": {"label": "交換", "point": [0.5, 0.6]},
            "recommendation": {"best": {"kind": "confirm_exchange", "slot": [6, 4]}},
        },
    ]
    assert p.consult_confirmed_bought_slots(rows_after_exit, 17) == {(6, 4)}


def test_wave73o_popup_reward_direct_resume_replays_consult_bought_slots(tmp_path):
    """Wave 73O: direct `popup_reward` resume replays same-week `相談` bought slots so
    returning to `相談` never re-taps an already-purchased (`交換済`) slot."""
    runs_dir = p.runs_dir(tmp_path)
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = "20261230-222022-初-legend-wave73o"
    history = [
        {
            "ts": 100.0,
            "step": 131,
            "screen": "consult",
            "week": 17,
            "p_points": 610,
            "recommendation": {
                "best": {
                    "kind": "confirm_exchange",
                    "target": "リスタート+",
                    "price": 100,
                    "slot": [4, 4],
                }
            },
            "planned_tap": {"label": "交換", "point": [0.65, 0.65], "reason": "confirm 相談 P-point exchange"},
        },
        {
            "ts": 110.0,
            "step": 143,
            "screen": "upgrade_pick",
            "week": 17,
            "p_points": 510,
            "recommendation": {"action": "pay_upgrade", "upgrade": "私がスター", "price": 100},
            "planned_tap": {"label": "強化", "point": [0.65, 0.65], "reason": "pay_upgrade 私がスター (100 P)"},
        },
    ]
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "idol": "",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "ロジック",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 17,
                "total_weeks": 18,
                "stamina": 14,
                "max_stamina": 30,
                "p_points": 410,
                "stats": {"vo": 1476, "da": 1150, "vi": 1561},
                "deck": ["笑顔の基本", "私がスター+", "リスタート+"],
                "items": [],
                "drinks": [],
                "consult_upgrade_count": 1,
                "consult_delete_count": 0,
                "campaign_origin": run_id,
                "started_at": 90.0,
                "updated_at": 115.0,
                "history": history,
            },
            ensure_ascii=False,
        )
    )

    popup_view = View([
        El("text", (0.20, 0.76, 0.60, 0.03), text="私がスターを強化しました", score=0.99),
        El("text", (0.35, 0.88, 0.30, 0.03), text="タップして次へ", score=0.99),
    ], ts=200.0)
    r_live = FakeProduceRun(
        [popup_view],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "plan": "ロジック",
            "resume_campaign": run_id,
            "max_steps": "1",
            "dry_run": "0",
        },
        data_dir=tmp_path,
    )
    captured: list[list[list[int]]] = []
    orig_scout = p.scout_scene

    def _spy_scout(view, state, **kwargs):
        captured.append(deepcopy(state.consult_bought_slots))
        return orig_scout(view, state, **kwargs)

    orig_attr = p.scout_scene
    p.scout_scene = _spy_scout
    try:
        summary = asyncio.run(p.produce_play(r_live))
    finally:
        p.scout_scene = orig_attr
    assert "reached max_steps=1" in summary
    assert captured and captured[0] == [[4, 4]]


def _wave73o_consult_preview_view(*, ts: float, preview_name: str = "星屑センセーション+") -> View:
    preview_base = preview_name.removesuffix("+")
    return View([
        El("dialog", (0.0, 0.8896, 1.0, 0.1104), score=1.0),
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), text="相談", state="secondary", score=1.0),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), text="410", state="dim", score=0.999),
        El("text", (0.2889, 0.1385, 0.3778, 0.024), text=preview_name, score=0.982),
        El("tile", (0.0667, 0.1385, 0.2037, 0.1146), text=preview_base, tile_class="card", score=0.968),
        El("tile", (0.0907, 0.376, 0.1759, 0.099), text="200％スマイル", tile_class="card", score=0.841),
        El("tile", (0.3, 0.376, 0.1815, 0.1), text="リスタート", tile_class="card", score=0.486),
        El("tile", (0.5185, 0.376, 0.1759, 0.099), text="星屑センセーション", tile_class="card", score=0.812),
        El("tile", (0.7333, 0.376, 0.1778, 0.1), text="ラブリーウインク", tile_class="card", score=0.715),
        El("button", (0.1556, 0.4823, 0.1185, 0.025), text="70", state="secondary", score=0.997),
        El("button", (0.2963, 0.4823, 0.1926, 0.025), text="100", state="secondary", score=0.991),
        El("button", (0.5093, 0.4813, 0.1963, 0.026), text="150", state="secondary", score=0.997),
        El("button", (0.7259, 0.4823, 0.1926, 0.025), text="110", state="secondary", score=0.999),
        El("button", (0.3352, 0.8187, 0.3315, 0.0583), text="交換する", state="primary", score=1.0),
        El("button", (0.7852, 0.8167, 0.2148, 0.0625), text="終了", state="secondary", score=1.0),
    ], ts=ts)


def test_wave73o_resume_preview_skips_inert_bought_slot_and_fails_closed(monkeypatch):
    """Wave 73O: `shop_target.resume_preview()` skips trailing inert taps on already
    `confirm_exchange`-bought slots to verify the active preview selection, while strictly
    rejecting unconfirmed slots, post-`confirm_exit` slots, and mismatched previews."""
    from gk.agent import shop_target, training

    # Stub tile_evidence so the test is fully isolated (no /tmp frame dependency).
    def _fake_tile_evidence(_frame, el):
        upgraded = el.text in ("リスタート", "星屑センセーション", "ラブリーウインク")
        return (upgraded, False)

    monkeypatch.setattr(training, "tile_evidence", _fake_tile_evidence)

    v1 = _wave73o_consult_preview_view(ts=1000.0, preview_name="星屑センセーション+")
    v2 = _wave73o_consult_preview_view(ts=1001.0, preview_name="星屑センセーション+")

    class _Run:
        def __init__(self, second: View):
            self._second = second

        async def frame(self):
            return object()

        async def scene(self, pred, _desc):
            assert pred(self._second)
            return self._second

    base_history = [
        {
            "step": 131,
            "screen": "consult",
            "week": 17,
            "p_points": 610,
            "recommendation": {
                "best": {"kind": "confirm_exchange", "target": "リスタート+", "price": 100, "slot": [4, 4]}
            },
            "planned_tap": {"label": "交換", "point": [0.65, 0.65]},
        },
        {
            "step": 3,
            "screen": "consult",
            "week": 17,
            "p_points": 410,
            "recommendation": {
                "best": {
                    "kind": "buy_card",
                    "target": "星屑センセーション",
                    "price": 150,
                    "slot": [6, 4],
                    "terminal": True,
                }
            },
            "planned_tap": {"label": "星屑センセーション", "point": [0.6093, 0.426]},
        },
        {
            "step": 5,
            "screen": "consult",
            "week": 17,
            "p_points": 410,
            "recommendation": {
                "best": {
                    "kind": "buy_card",
                    "target": "リスタート+",
                    "price": 100,
                    "slot": [4, 4],
                    "terminal": True,
                }
            },
            "planned_tap": {"label": "リスタート", "point": [0.39265, 0.426]},
        },
    ]

    # 1. Positive: trailing inert tap on confirmed-bought [4, 4] is skipped -> verifies [6, 4].
    st = p.ProduceState("wave73o-ok", week=17, p_points=410, terminal_version="v1")
    st.prior_history = deepcopy(base_history)
    resumed = asyncio.run(shop_target.resume_preview(_Run(v2), v1, st))
    assert resumed is v2
    assert st.consult_bought_slots == [[4, 4]]
    assert st.consult_selected_target is not None
    assert st.consult_selected_target["target"] == "星屑センセーション"
    assert st.consult_selected_target["slot"] == [6, 4]
    cs = p.parse_consult_screen(resumed)
    assert p.ProduceGuard().check_tap(resumed, cs.confirm_el, "tap 交換する")["decision"] == "allow"

    # 2. Negative fail-closed: trailing tap on an UNCONFIRMED slot [8, 4] must NOT be skipped.
    st_unconfirmed = p.ProduceState("wave73o-unconfirmed", week=17, p_points=410, terminal_version="v1")
    st_unconfirmed.prior_history = deepcopy(base_history)
    st_unconfirmed.prior_history[-1]["recommendation"]["best"] = {
        "kind": "buy_card",
        "target": "ラブリーウインク+",
        "price": 110,
        "slot": [8, 4],
        "terminal": True,
    }
    st_unconfirmed.prior_history[-1]["planned_tap"] = {"label": "ラブリーウインク", "point": [0.8222, 0.426]}
    with pytest.raises(ValueError, match="selected offer changed"):
        asyncio.run(shop_target.resume_preview(_Run(v2), v1, st_unconfirmed))

    # 3. Negative fail-closed: intervening `confirm_exit` resets confirmed bought slots -> [4, 4] not skipped.
    st_exited = p.ProduceState("wave73o-exited", week=17, p_points=410, terminal_version="v1")
    st_exited.prior_history = [
        base_history[0],
        {
            "step": 132,
            "screen": "consult",
            "week": 17,
            "p_points": 510,
            "recommendation": {"best": {"kind": "confirm_exit"}},
            "planned_tap": {"label": "終了", "point": [0.7, 0.6]},
        },
        *deepcopy(base_history[1:]),
    ]
    with pytest.raises(ValueError, match="selected offer changed"):
        asyncio.run(shop_target.resume_preview(_Run(v2), v1, st_exited))

    # 4. Negative fail-closed: even after skipping [4, 4], mismatched preview still fails closed.
    v1_bad = _wave73o_consult_preview_view(ts=1000.0, preview_name="ラブリーウインク+")
    v2_bad = _wave73o_consult_preview_view(ts=1001.0, preview_name="ラブリーウインク+")
    st_bad_prev = p.ProduceState("wave73o-bad-preview", week=17, p_points=410, terminal_version="v1")
    st_bad_prev.prior_history = deepcopy(base_history)
    with pytest.raises(ValueError, match="selected offer changed"):
        asyncio.run(shop_target.resume_preview(_Run(v2_bad), v1_bad, st_bad_prev))
