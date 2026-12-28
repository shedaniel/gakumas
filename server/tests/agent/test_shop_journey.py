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
    cost.text = f"P {price}"
    label = source.find("ステージングの基本", ("text",))
    label.text = selected or "スキルカードが選択されていません"
    assert len(names) <= len(tiles)
    return _view(header, cancel, confirm, cost, label, *tiles[:len(names)])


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

    def replay(case, *views, budget=None, deck=None, paid_upgrades=0):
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
