"""Offline W17 payment chain. Unrecorded views are explicit reconstructions.

Run the actual action loop, Python vision checks and Rust training guard.
Only transport, ranking samples, opening checkpoint and battle execution are replaced.
"""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil

import cv2
import pytest

from gk.agent import produce as p, training_debit
from gk.config import CONFIG
from test_produce import FakeProduceRun


def record(stamp):
    path = next((CONFIG.data / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json"), None)
    if not path:
        pytest.skip("missing training ledger " + stamp)
    return json.loads(path.read_text())


def archived(name):
    path = CONFIG.data / "produce/reviews" / ("20261212-" + name + ".json")
    if not path.is_file() or not path.with_suffix(".jpg").is_file():
        pytest.skip("missing paired training frame " + name)
    return p._as_view(json.loads(path.read_text())["payload"]), cv2.imread(str(path.with_suffix(".jpg")))


def variant(view, texts):
    return replace(view, elements=[replace(e,text=texts.get(e.text,e.text))
                                   for e in view.elements if texts.get(e.text,e.text) is not None])


def journey():
    """Use each saved pair as-is except where noted in the fixture recipe."""
    scenes = {n: archived("w17"+n) for n in (
        "custom","picker","selected","debit","after","post","plus","third","thirdreceipt",
        "remaining","presence","presence2","presence3","zeroresult")}
    # Reconstruct the initial unselected grid from the same visible card row.
    grid, frame = scenes["custom"]
    header = grid.find("カスタマイズメニュー")
    scenes["grid"] = replace(grid, elements=[
        replace(e, state="dim") if e.text=="カスタマイズ" else e for e in grid.elements
        if e.text in ("特別指導","270","カスタマイズ","×終了","33/36") or
        "カスタマイズ可能" in e.text or (e.kind=="tile" and e.centre[1]>header.centre[1])]), frame
    # Same selected option as the retained Lv2 preview, one previous level.
    third, frame = scenes["third"]
    second = variant(third, {"160":"200","好調5ターン":"好調4ターン","好調6ターン":"好調5ターン",
                             "あと2回":"あと3回","合計あと1回":"合計あと2回"})
    fee = scenes["selected"][0].find("-70")
    scenes["second_selected"] = replace(second,elements=[*second.elements,replace(fee,text="-40")]),frame
    # The other three success overlays have recorded prices and payment actions,
    # but only the first has a screenshot with the acknowledgment still visible.
    success, frame = scenes["after"]
    for key, before, name in [("ack2","200","楽観的+"), ("ack3","160","楽観的+"), ("ack4","120","存在感+")]:
        scenes[key] = variant(success, {"270":before, "-70":None if key=="ack3" else "-40",
                                       "楽観的+をカスタマイズしました": name+"をカスタマイズしました"}),frame
    # Reconstruct the exhausted first picker by removing the now unavailable
    # lower preview and copying the dim Execute state from the real last picker.
    single = variant(third, {"160":"120","好調5ターン":"好調6ターン","合計あと1回":None})
    after_tile = max(single.all("tile"),key=lambda e:e.centre[1])
    title = single.find("カスタマイズメニュー")
    execute = scenes["zeroresult"][0].find("実行する")
    scenes["finished"] = replace(single,elements=[
        execute if e.text=="実行する" else e for e in single.elements
        if not (after_tile.box[1]-.1*after_tile.box[3] <= e.centre[1] < title.box[1])]),scenes["third"][1]
    # The second card's unselected picker precedes the photographed selected one.
    active, frame = scenes["presence2"]
    lower = max(active.all("tile"), key=lambda e:e.centre[1])
    empty = scenes["post"][0].find("メニューを選択してください")
    header = active.find("カスタマイズメニュー")
    scenes["presence1"] = replace(active,elements=[empty,*[
        execute if e.text=="実行する" else e for e in active.elements if e.text!="-40" and
        not (lower.box[1]-.1*lower.box[3] <= e.centre[1] < header.box[1])]]),frame
    # The transient signed fee disappears before the final return to the list.
    scenes["settled"] = variant(scenes["zeroresult"][0], {"-40":None}),scenes["zeroresult"][1]
    scenes["exit"] = variant(scenes["remaining"][0], {"120":"80",
        "カスタマイズ可能スキルカード あと1枚":"カスタマイズ可能スキルカード あと0枚"}),scenes["remaining"][1]
    scenes["final"] = archived("w18hud")
    return scenes


ROUTE = json.loads((Path(__file__).parent/"fixtures/training_journey.json").read_text())
ORDER = ROUTE["sequence"].split()


class Replay(FakeProduceRun):
    def __init__(self, path, scenes, order):
        self.frames = [scenes[k][1] for k in order]
        self.current = 0
        self.order = order
        count = len(order) - order.count("blur") - sum(order.count(k) >= 2 for k in ("debit","plus","thirdreceipt","presence3"))
        super().__init__([replace(deepcopy(scenes[k][0]),ts=100+i) for i,k in enumerate(order)],
                         args={"dry_run":"0","max_steps":str(count)},data_dir=path)

    async def scene(self,*args,**kwargs):
        self.current = self.idx
        return await super().scene(*args,**kwargs)

    async def frame(self):
        return self.frames[self.current].copy()


def play(tmp_path, monkeypatch, order, scenes):
    (tmp_path/"master").mkdir()
    shutil.copyfile(CONFIG.data/"master/customs.json",tmp_path/"master/customs.json")
    initial = record(ROUTE["opening"])
    sample = p.ProduceState.from_dict(initial)
    run = Replay(tmp_path, scenes, order)
    ledger = []
    observations = []
    handoffs = []
    original_scout = p._scout_live_scene
    # Reuse the original simulation estimates from before each level.
    scores = {}
    for stamp in ROUTE["ranking_samples"]:
        event = next(h for h in record(stamp)["history"] if (h.get("training") or {}).get("ranked"))
        scores[event["p_points"]] = {(r["target"],r["candidate"]):r["delta_vs_base"]
                                      for r in event["training"]["ranked"]}

    async def observe(r, view, state, deals, guard):
        if not ledger:
            for field in ("week","idol","plan","p_points","deck","stats","final_visit_confirmed",
                          "midterm_result","items","drinks","stamina","max_stamina","campaign_origin",
                          "challenge_triggers","setup_challenge_equipped"):
                setattr(state, field, deepcopy(getattr(sample,field)))
        ledger.append(state)
        report = await original_scout(r, view, state, deals, guard)
        choice = (report.get("recommendation") or {}).get("best") or {}
        observations.append((r.order[r.current],state.p_points,choice.get("kind"),choice.get("reason")))
        return report

    def rankings(cfg,name,variants,**kwargs):
        assert len(cfg["deck"]) == len(sample.deck)
        table = scores[ledger[-1].p_points]
        return [p.produce_pick.PickEval(label,0,0 if label=="keep_current" else table[name,label],.5,0)
                for label,_ in variants]

    async def handoff(r,think,**kwargs):
        handoffs.append(kwargs["battle_spec"])
        return "offline final"

    monkeypatch.setattr(p, "_scout_live_scene",observe)
    monkeypatch.setattr(p.produce_pick,"rank_customs",rankings)
    monkeypatch.setattr(p.road,"play_battle",handoff)
    monkeypatch.setattr(p,"SETTLE_FAST_S",0)
    monkeypatch.setattr(p,"UNKNOWN_LOADING_RETRY_SLEEP_S",0)
    assert training_debit.typed_guard()
    result = asyncio.run(p.produce_play(run))
    return ledger[-1], run.taps, handoffs, (result, observations)


def check_route(state,taps,handoffs,diagnostics):
    assert len(handoffs)==1, diagnostics
    spec, = handoffs
    assert spec["week"]==18 and spec["kind"]=="final"
    assert len(spec["deck"])==26 and spec["deck"].count("楽観的+")==2
    assert state.p_points==80 and not state.training_execution
    assert state.custom_card_slots == {"楽観的+":[4,6],"存在感+":[2,6]}
    assert spec["custom_receipts"]==state.custom_receipts
    cfg = state.to_state_cfg()
    per_copy = cfg["custom_instances"]
    assert len(per_copy) == 2 and not cfg["custom"] and not cfg.get("custom_unresolved")
    assert {cfg["deck"][int(i)]: (row["slot"], row["record"]["pick_counts"])
            for i,row in per_copy.items()} == {"楽観的+":([4,6],[0,2,1]),"存在感+":([2,6],[1,0])}
    assert state.custom_receipts["楽観的+"]["copies"]==2
    assert state.custom_receipts["存在感+"]["copies"]==1
    actions = [h for h in state.history if h.get("planned_tap")]
    actual = []
    kinds = []
    for event in actions:
        best=event["recommendation"]["best"]
        kinds.append(best["kind"])
        if best["kind"]=="confirm_customize":
            name = best["target"]
            actual.append([name,state.custom_card_slots[name],best["variant"]["pick_counts"],
                           event["p_points"],best["cost"],event["p_points"]-best["cost"]])
    assert actual == ROUTE["payments"]
    assert len(taps)==len(kinds) and kinds == (
        "select_custom_card tap_customize select_custom_option tap_customize_confirm confirm_customize "
        "ack_custom_receipt select_custom_option tap_customize_confirm confirm_customize ack_custom_receipt "
        "tap_customize_confirm confirm_customize ack_custom_receipt cancel_custom_picker select_custom_card "
        "tap_customize select_custom_option tap_customize_confirm confirm_customize ack_custom_receipt "
        "cancel_custom_picker exit").split(), diagnostics
    assert all(b<=a for (_,a,*_), (_,b,*_) in zip(diagnostics[1],diagnostics[1][1:])), diagnostics


def test_two_trained_copies_enter_final_once(tmp_path, monkeypatch):
    check_route(*play(tmp_path,monkeypatch,ORDER,journey()))


def test_repeated_menus_partial_debit_and_delayed_receipts(tmp_path, monkeypatch):
    scenes = journey()
    scenes["blank"] = replace(scenes["selected"][0],elements=[]), scenes["selected"][1]
    scenes["blur"] = variant(scenes["debit"][0],{"実行後":None}),scenes["debit"][1]
    order = " ".join(ORDER)
    for old,new in (
        ("custom picker","custom custom picker"),
        ("selected debit debit","selected selected blank debit blur debit debit"),
        ("debit after post","debit debit selected after after post"),
        ("plus ack2","plus plus ack2 ack2"),
        ("thirdreceipt ack3","thirdreceipt ack3 ack3"),
        ("presence presence1","presence presence presence1"),
        ("presence3 ack4","presence3 presence3 ack4 ack4"),
        ("exit final","exit exit exit final"),
    ):
        order = order.replace(old,new)
    check_route(*play(tmp_path,monkeypatch,order.split(),scenes))


@pytest.mark.parametrize("mutation", ["changed_price", "changed_card", "lost_ack", "wrong_ack", "stale_balance"])
def test_unproven_training_never_charges_again_or_enters_final(tmp_path, monkeypatch, mutation):
    scenes = journey()
    if mutation in ("changed_price","changed_card"):
        key = "debit" if mutation == "changed_price" else "custom"
        view,frame = scenes[key]
        if mutation == "changed_price":
            scenes[key] = variant(view, {"-70":"-80","70":"80","200":"190"}),frame
        else:
            # A different card in the originally selected slot.
            view = deepcopy(view)
            scenes[key] = view, frame
            target = next(e for e in view.all("tile") if e.text=="楽観的" and p._slot_key(e.centre)==[4,6])
            target.text = "スリリング"
        order = ["grid","custom","picker","selected","debit","debit","debit","debit","debit"]
    else:
        prefix=ORDER[:ORDER.index("after")]
        if mutation == "stale_balance":
            scenes["old"] = variant(scenes["post"][0],{"200":"270"}),scenes["post"][1]
            order = prefix + ["after"] + ["old"]*4
        else:
            scenes["wrong"] = variant(scenes["after"][0],
                {"楽観的+をカスタマイズしました":"存在感+をカスタマイズしました"}), scenes["after"][1]
            order = prefix + ["wrong" if mutation=="wrong_ack" else "post"]*4
    state, taps, handoffs, _ = play(tmp_path,monkeypatch,order,scenes)
    debits = [why for _,why,_ in taps if why.startswith("confirm verified training at ")]
    charged = mutation not in ("changed_price","changed_card")
    assert len(debits) == int(charged)
    assert state.p_points == (200 if charged else 270)
    assert bool(state.custom_receipts) == (mutation=="stale_balance")
    assert not state.training_execution and not state.training_authorization and not handoffs
