"""Offline checks of the changed-title → reread → rerank path. No game connection."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from gk.agent import battle_targets, exam_resume, road, trained_hand
from gk.agent.actions import Failed
from gk.agent.scene import El, View
from gk.exam import search, sim


def hand(*labels):
    frame = np.zeros((240, 160, 3), np.uint8)
    return dict(frame=frame, turns_left=7, hp=17, genki=10, type="vi", mult=1982, score=5874,
                hand=[(n, (i+.5)*frame.shape[1]/len(labels)) for i,n in enumerate(labels)],
                skip=True, hand_partial=False, select=False)


def runner(frame):
    return SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock(), tap=AsyncMock(),
                           step=AsyncMock(), service=SimpleNamespace(reader=lambda f: {"elements":[]}))


@pytest.mark.parametrize("change,expected", [
    ("stable","exclude"), ("upgrade","replan"), ("new_card","replan"), ("turn","replan"),
    ("later_score","replan"), ("terminal","replan"),
])
def test_independent_stable_hud_recovery(monkeypatch,change,expected):
    before = hand("眠気","思考の基本","楽観的")
    after = dict(stable=before, upgrade=hand("眠気","思考の基本+","楽観的"),
                 new_card=hand("眠気","ひと呼吸","楽観的"),
                 turn=dict(before,turns_left=6), later_score=dict(before,score=6020),terminal=None)[change]
    run = runner(before["frame"])
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=after))
    monkeypatch.setattr(battle_targets,"tooltip",lambda _: None)
    monkeypatch.setattr(battle_targets,"selected_card",lambda *_: None)
    result = asyncio.run(road.reconsider_exam_lift(run,[],before,before["hand"][1][1]))
    assert result == expected
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


@pytest.mark.parametrize("matches", [True,False])
def test_unreadable_preview_dismisses_only_the_anchored_card(monkeypatch,matches):
    before = hand("眠気","ひと呼吸")
    run = runner(before["frame"])
    x = before["hand"][1][1]
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=before))
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=before))
    monkeypatch.setattr(road,"_deselect_lift",AsyncMock())
    monkeypatch.setattr(battle_targets,"tooltip",lambda _: (1,2,10,15))
    monkeypatch.setattr(battle_targets,"selected_card",lambda f,at: (x,0) if matches and at == x else None)
    result = asyncio.run(road.reconsider_exam_lift(run,[],before,x))
    assert result == ("exclude" if matches else None)
    assert road._deselect_lift.await_count == int(matches)
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


def test_exact_temporary_upgrade_corrects_only_the_observed_slot(monkeypatch):
    before=hand("眠気","思考の基本","楽観的")
    run=runner(before["frame"])
    name,x=before["hand"][1]
    enhanced=name+"+"
    deck=[n for n,_ in before["hand"]]
    slots=[]
    anchor=(before["frame"].shape[1]/2, before["frame"].shape[0]/3)
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("unknown",enhanced)))
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=dict(before,deselect=anchor,select=True)))
    monkeypatch.setattr(road,"nap",AsyncMock())
    monkeypatch.setattr(exam_resume,"preview",lambda *_: (enhanced,x))
    monkeypatch.setattr(battle_targets,"selected_card",lambda f,pos:(pos,0))
    _,verdict,title=asyncio.run(road._checked_selection(run,x,name,deck,deck,slots,[],before,deck))
    assert (verdict,title)==("replan",enhanced)
    assert [n for n,_ in road.apply_verified_slots(before["hand"],slots)] == ["眠気",enhanced,"楽観的"]
    assert deck == ["眠気",name,"楽観的"]
    run.poke.assert_awaited_once_with(*anchor)
    run.tap.assert_not_awaited()


def test_exclusion_retains_another_legal_card_and_only_then_ranks_skip():
    cards=[SimpleNamespace(name=n) for n in ("眠気","思考の基本","楽観的","ひと呼吸")]
    state=SimpleNamespace(cards=cards)
    ranked=search.Stats({i:(100-i,3) for i in range(len(cards))})
    ranked[sim.REST]=(0,1)
    ranked.value={i:m[0] for i,m in ranked.items()}
    refused={c.name:"unverified" for c in cards[:-1]}
    road.drop_refused(state,ranked,refused)
    assert search.best(ranked)==3
    road.drop_refused(state,ranked,{cards[-1].name:"unverified"})
    assert search.best(ranked)==sim.REST


@pytest.mark.parametrize("state",["enabled","dim","ambiguous","dialog"])
def test_fallback_skip_needs_one_live_enabled_control(state):
    skip=El("button",(.1,.2,.1,.07),"SKIP","dim" if state=="dim" else "secondary")
    controls=[skip]
    if state=="ambiguous":
        controls.append(skip)
    if state=="dialog":
        controls.append(El("dialog",skip.box,"confirm"))
    run=SimpleNamespace(_scene=AsyncMock(return_value=View(controls,2.0)),tap=AsyncMock())
    if state=="enabled":
        asyncio.run(road.tap_battle_skip(run))
        assert run.tap.await_args.args[0] is skip
    else:
        with pytest.raises(Failed):
            asyncio.run(road.tap_battle_skip(run))
        run.tap.assert_not_awaited()


def test_mixed_title_disagreement_is_recoverable_without_confirmation(monkeypatch):
    before=hand("楽観的+","思考の基本")
    run=runner(before["frame"])
    name,x=before["hand"][0]
    state=SimpleNamespace(hand=[0,1],cards=[SimpleNamespace(name=n) for n,_ in before["hand"]])
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("wrong","ひと呼吸+")))
    monkeypatch.setattr(battle_targets,"tooltip",lambda _:None)
    with pytest.raises(trained_hand.CardReadMismatch) as mismatch:
        asyncio.run(trained_hand.identify(run,state,before,before["hand"],[name],{name:{}}))
    assert mismatch.value.name == name and mismatch.value.x == x
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


def archive(stamp):
    import cv2
    import json
    from gk.config import CONFIG

    path=next((CONFIG.data/"road/traces").glob(f"*-produce-final-*.lift-{stamp}.json"),None)
    if not path or not path.with_suffix(".jpg").is_file():
        pytest.skip("requires saved final card preview")
    return json.loads(path.read_text()),cv2.imread(str(path.with_suffix(".jpg")))


@pytest.mark.parametrize("stamp", ["1797101906590113385","1797104694181402706"])
def test_recorded_upgrade_corrects_before_any_play(monkeypatch,stamp):
    reading,frame=archive(stamp)
    run=runner(frame)
    run.service.reader=lambda f:reading["scene"]
    target=reading["meant"]
    x=reading["slot_x"]
    deck=[target]
    before=dict(hand=[(target,x)],skip=True,turns_left=7)
    slots=[]
    anchor=(frame.shape[1]/2,frame.shape[0]/3)
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("unknown",target+"+")))
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=dict(before,frame=frame,select=True,deselect=anchor)))
    monkeypatch.setattr(road,"nap",AsyncMock())
    _,verdict,title=asyncio.run(road._checked_selection(run,x,target,deck,deck,slots,[],before,deck))
    assert (verdict,title)==("replan",target+"+")
    assert road.apply_verified_slots(before["hand"],slots)==[(title,x)]
    assert deck==[target]
    run.poke.assert_awaited_once_with(*anchor)
    run.tap.assert_not_awaited()


def test_recorded_ambiguous_lift_can_be_dismissed_once_and_reranked(monkeypatch):
    reading,frame=archive("1797102137886996416")
    run=runner(frame)
    before=hand("眠気",reading["meant"],"楽観的")
    newer=hand("眠気",reading["meant"]+"+","楽観的")
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=newer))
    monkeypatch.setattr(road,"_deselect_lift",AsyncMock())
    result=asyncio.run(road.reconsider_exam_lift(run,[],before,reading["slot_x"]))
    assert result=="replan"
    road._deselect_lift.assert_awaited_once_with(run)
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


def test_trained_hand_identify_accepts_verified_slot_override_and_preserves_hand(monkeypatch):
    """Wave 72N: verified_slots override must satisfy identify() pre-lift and post-deselect checks."""
    before = hand("ゆるふわおしゃべり", "眠気")
    x0 = before["hand"][0][1]
    verified_slots = [(x0, "ゆるふわおしゃべり+")]
    resolved = road.apply_verified_slots(before["hand"], verified_slots)
    assert [n for n, _ in resolved] == ["ゆるふわおしゃべり+", "眠気"]

    run = runner(before["frame"])
    state = SimpleNamespace(
        hand=[0, 1],
        cards=[SimpleNamespace(name=n) for n, _ in resolved],
    )
    records = {"ゆるふわおしゃべり+": {"source": "master", "effects": []}}
    monkeypatch.setattr(battle_targets, "tooltip", lambda _: None)
    monkeypatch.setattr(road, "select_card", AsyncMock(return_value=("ok", "ゆるふわおしゃべり+")))
    monkeypatch.setattr(trained_hand, "read_preview", AsyncMock(return_value=False))
    monkeypatch.setattr(road, "_deselect_lift", AsyncMock())
    monkeypatch.setattr(road, "wait_ready", AsyncMock(return_value=dict(before, hand=list(before["hand"]))))
    monkeypatch.setattr(sim, "align_previews", lambda _s, _p: None)

    proof = asyncio.run(
        trained_hand.identify(
            run, state, before, resolved, ["ゆるふわおしゃべり+", "眠気"], records, verified_slots=verified_slots
        )
    )
    assert proof == {"0": {"name": "ゆるふわおしゃべり+", "custom": False}}
    assert [n for n, _ in resolved] == ["ゆるふわおしゃべり+", "眠気"]
    road._deselect_lift.assert_awaited_once_with(run)


def test_trained_hand_identify_fails_closed_on_unverified_or_changed_hand(monkeypatch):
    """Wave 72N fail-closed negatives: missing/shifted verified_slots or post-deselect hand change must raise."""
    before = hand("ゆるふわおしゃべり", "眠気")
    x0 = before["hand"][0][1]
    verified_slots = [(x0, "ゆるふわおしゃべり+")]
    resolved = road.apply_verified_slots(before["hand"], verified_slots)
    run = runner(before["frame"])
    state = SimpleNamespace(
        hand=[0, 1],
        cards=[SimpleNamespace(name=n) for n, _ in resolved],
    )
    records = {"ゆるふわおしゃべり+": {"source": "master", "effects": []}}
    monkeypatch.setattr(battle_targets, "tooltip", lambda _: None)

    # 1. Without verified_slots, raw hud["hand"] != hand still fails closed.
    with pytest.raises(trained_hand.CardReadMismatch, match="incomplete hand for training preview"):
        asyncio.run(trained_hand.identify(run, state, before, list(resolved), ["ゆるふわおしゃべり+"], records))

    # 2. Shifted verified_slots outside tolerance fails closed.
    with pytest.raises(trained_hand.CardReadMismatch, match="incomplete hand for training preview"):
        asyncio.run(
            trained_hand.identify(
                run, state, before, list(resolved), ["ゆるふわおしゃべり+"], records,
                verified_slots=[(x0 + 80.0, "ゆるふわおしゃべり+")],
            )
        )

    # 3. Post-deselect hand change on another slot fails closed even with verified_slots.
    changed = hand("ゆるふわおしゃべり", "ひと呼吸")
    monkeypatch.setattr(road, "select_card", AsyncMock(return_value=("ok", "ゆるふわおしゃべり+")))
    monkeypatch.setattr(trained_hand, "read_preview", AsyncMock(return_value=False))
    monkeypatch.setattr(road, "_deselect_lift", AsyncMock())
    monkeypatch.setattr(road, "wait_ready", AsyncMock(return_value=changed))
    with pytest.raises(trained_hand.CardReadMismatch, match="hand changed during training preview"):
        asyncio.run(
            trained_hand.identify(
                run, state, before, list(resolved), ["ゆるふわおしゃべり+", "眠気"], records,
                verified_slots=verified_slots,
            )
        )

    # 4. Post-deselect slot shift >= 4% frame width fails closed.
    shifted = dict(before, hand=[(before["hand"][0][0], x0 + before["frame"].shape[1] * 0.06), before["hand"][1]])
    monkeypatch.setattr(road, "wait_ready", AsyncMock(return_value=shifted))
    with pytest.raises(trained_hand.CardReadMismatch, match="hand changed during training preview"):
        asyncio.run(
            trained_hand.identify(
                run, state, before, list(resolved), ["ゆるふわおしゃべり+", "眠気"], records,
                verified_slots=verified_slots,
            )
        )


def test_wave72n_saved_lift_replay_verified_slot_training_preview(monkeypatch):
    """Wave 72N saved-frame replay: W18 Final Turn 6 ゆるふわおしゃべり -> ゆるふわおしゃべり+ converges in 1 pass."""
    import json
    from gk.config import CONFIG

    reading, lift_frame = archive("1798640838197105328")
    cfg_path = next((CONFIG.data / "road/traces").glob("*-produce-final-1798640587.config.json"), None)
    if not cfg_path:
        pytest.skip("requires saved final config")
    cfg = json.loads(cfg_path.read_text())

    slot_x = reading["slot_x"]
    raw_hand = [("ゆるふわおしゃべり", slot_x), ("眠気", 208.0), ("眠気", 332.0), ("眠気", 455.0)]
    blank_frame = np.zeros_like(lift_frame)
    before = {
        "frame": blank_frame,
        "hand": list(raw_hand),
        "hand_partial": False,
        "select": False,
        "skip": (498.0, 586.0),
        "deselect": (270.0, 300.0),
        "turns_left": 7,
        "hp": 37,
        "genki": 1,
        "score": 6536,
        "type": "vi",
        "mult": 1647,
    }

    # Pass 1: _checked_selection verifies ゆるふわおしゃべり+ and records verified_slots.
    run1 = runner(lift_frame)
    run1.service.reader = lambda _f: dict(reading["scene"])
    slots = []
    anchor = (lift_frame.shape[1] / 2, lift_frame.shape[0] / 3)
    monkeypatch.setattr(road, "select_card", AsyncMock(return_value=("unknown", "ゆるふわおしゃべり+")))
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=dict(before, frame=lift_frame, select=True, deselect=anchor)))
    monkeypatch.setattr(road, "nap", AsyncMock())
    _, verdict, title = asyncio.run(
        road._checked_selection(run1, slot_x, "ゆるふわおしゃべり", cfg["deck"], cfg["deck"], slots, [], before, cfg["deck"])
    )
    assert (verdict, title) == ("replan", "ゆるふわおしゃべり+")
    resolved = road.apply_verified_slots(raw_hand, slots)
    assert resolved[0][0] == "ゆるふわおしゃべり+"

    # Pass 2: trained_hand.identify accepts verified_slots and proves the ordinary copy on the saved lift frame.
    mirror = road.Mirror(cfg["deck"], [16.47] * 12, 43, sim.load_cards())
    mirror.sync_hand([n for n, _ in resolved])
    records = trained_hand.lift_targets(cfg)
    assert "ゆるふわおしゃべり+" in records
    run2 = runner(lift_frame)
    run2.service.reader = lambda _f: dict(reading["scene"])
    monkeypatch.setattr(road, "select_card", AsyncMock(return_value=("ok", "ゆるふわおしゃべり+")))
    monkeypatch.setattr(road, "_deselect_lift", AsyncMock())
    monkeypatch.setattr(road, "wait_ready", AsyncMock(return_value=dict(before, hand=list(raw_hand))))
    proof = asyncio.run(
        trained_hand.identify(run2, mirror.s, before, resolved, cfg["deck"], records, verified_slots=slots)
    )
    assert proof == {"0": {"name": "ゆるふわおしゃべり+", "custom": False}}
    assert resolved[0][0] == "ゆるふわおしゃべり+"
