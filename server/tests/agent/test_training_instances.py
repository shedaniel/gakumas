"""A verified assignment to one 楽観的+ must not change another same-title copy."""
import json
from gk.config import CONFIG

import numpy as np
import pytest

from gk.agent import battle_targets, produce, road, trained_hand
from gk.agent.scene import El, View
from gk.exam import _rust, compiler, customs, instances, produce_pick, rulelang, sim, stage, traces


NAME = "楽観的+"


def record(counts=(0, 0, 1)):
    master = customs.master_customs().get(customs.fold(NAME))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == list(counts))
    return dict(customs.master_variant(master, variant), pick_counts=list(counts))


def cfg(counts=(0, 0, 1)):
    deck = ["楽観的", NAME, NAME]
    edit = record(counts)
    receipts = {NAME: {"variant": edit, "copies": 2, "slot": [4, 6]}}
    opts = instances.config(deck, {NAME: edit}, receipts, slots={NAME: [4, 6]})
    return compiler.compile_stage(dict(deck=deck, turns=["vi"]*3, stamina=30, mults={"vi": 1.0}, **opts))


def test_recorded_w17_one_edit_only():
    path = next((CONFIG.data / "produce/runs").glob("20261212-174250-*.json"), None)
    if not path:
        pytest.skip("local W17 snapshot")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    assert state.deck.count(NAME) == 2 and state.custom_card_slots[NAME] == [4, 6]
    assert state.custom_cards[NAME] == record()
    state.custom_receipts = {NAME: dict(variant=record(), copies=2, slot=[4, 6])}
    config = state.to_state_cfg()
    assert not config["custom"] and len(config["custom_instances"]) == 1
    cards, lib = stage._cards(compiler.compile_stage(config))
    assert [c.name for c in cards] == state.deck
    assert sum(c != lib[c.name] for c in cards) == 1


@pytest.mark.parametrize("counts", [(0, 0, 1), (0, 1, 1), (0, 2, 1)])
def test_release_one_copy_and_cumulative_effects(counts):
    config = cfg(counts)
    assert not config["rules"]["custom"] and list(config["rules"]["custom_instances"]) == ["1"]
    assert not rulelang.is_compiled(dict(config, deck=config["deck"][::-1]))
    with pytest.raises(ValueError):
        compiler.compile_stage(dict(config, deck=[NAME, "楽観的", NAME]))
    cards, lib = stage._cards(config)
    assert cards[1].lines == (f"好調{4+counts[1]}ターン", "好調状態の場合、集中+1", "パラメータ+6")
    assert cards[2] == lib[NAME] and cards[0] == lib["楽観的"]
    m = road.Mirror(config["deck"], [1.0]*3, 30, lib, instances=instances.compiled(config))
    assert m.s.cards == cards
    m.sync_hand([NAME, NAME])
    proof = {"0": dict(name=NAME, custom=False), "1": dict(name=NAME, custom=True)}
    instances.align_hand(m.s, proof)
    assert m.s.hand == [2, 1]
    if getattr(_rust.load(), "CUSTOM_INSTANCES", False):
        assert sim.legal_actions(m.s) == [2, 1, sim.REST]
    for pos, gain in [(0, 0), (1, 1)]:
        hand = [NAME, NAME]
        row = dict(turn=1, turns_left=3, hand=hand, play=NAME, hand_instances=proof, play_slot=pos,
                   hud=dict(score=0, hp=30, genki=0))
        events = traces.run([row], config)
        played = next(e for e in events if e["at"] == "play")
        assert (played["gain"] > 0) == bool(gain)
        assert played["ok"]
    with pytest.raises(ValueError):
        traces.run([dict(row, play_slot=7)], config)
    with pytest.raises(ValueError):
        instances.align_hand(m.s, dict(proof, **{"0": proof["1"]}))


def test_no_name_only_fallback_and_stale_receipts():
    rec = record()
    for receipt in [None, {"variant": rec, "copies": 3, "slot": [4, 6]},
                    {"variant": rec, "copies": 2, "slot": [4, 7]},
                    {"variant": record((0, 1, 1)), "copies": 2, "slot": [4, 6]}]:
        opts = instances.config([NAME, NAME], {NAME: rec}, {NAME: receipt}, slots={NAME: [4, 6]})
        assert opts == {"custom": {}, "custom_unresolved": [NAME]}
    receipt = dict(variant=rec, copies=2, slot=[4, 6])
    texts = ["好調4ターン好調状態の場合、集中+1", "好調4ターン好調状態の場合、集中+1パラメータ+6"]
    opts = instances.config([NAME, NAME], {NAME: rec}, {NAME: receipt}, pile_texts=texts)
    assert opts["custom_instances"]["1"]["basis"] == "pile_text"
    assert instances.config([NAME, NAME], {NAME: rec}, {NAME: receipt},
                            pile_texts=[texts[1]]*2)["custom_unresolved"] == [NAME]
    # Extra uncustomized copy added/upgraded after training (copies=1 -> 2):
    # without pile_texts, binds one exchangeable copy and leaves the new copy uncustomized;
    # with pile_texts, uses an exact single match, falls back to exchangeable when OCR is
    # inconclusive (zero matches), and still fails closed on length mismatch or >1 matches.
    stale_one = dict(variant=rec, copies=1, slot=[4, 6])
    exch = instances.config([NAME, NAME], {NAME: rec}, {NAME: stale_one}, slots={NAME: [4, 6]})
    assert not exch.get("custom_unresolved")
    assert exch["custom"] == {}
    assert exch["custom_instances"] == {"0": {"name": NAME, "record": rec, "slot": [4, 6], "basis": "exchangeable"}}
    resolved = instances.config([NAME, NAME], {NAME: rec}, {NAME: stale_one}, slots={NAME: [4, 6]}, pile_texts=texts)
    assert not resolved.get("custom_unresolved")
    assert resolved["custom_instances"]["1"]["basis"] == "pile_text"
    for bad_texts in ([texts[1]], [texts[1], texts[1]]):
        assert instances.config([NAME, NAME], {NAME: rec}, {NAME: stale_one},
                                slots={NAME: [4, 6]}, pile_texts=bad_texts)["custom_unresolved"] == [NAME]


def test_multi_copy_pile_texts_exchangeable_fallback_and_contradiction_guard():
    """When deck has 1 trained + N untrained copies and pile_texts is supplied:
    - sum(v is True) == 1 -> exact index with basis='pile_text'
    - sum(v is True) == 0 (inconclusive OCR, zero contradictions) -> indices[0] with basis='exchangeable'
    - sum(v is True) > 1 (contradiction) -> stays custom_unresolved."""
    rec = record()
    stale_one = dict(variant=rec, copies=1, slot=[4, 6])
    deck = ["楽観的", NAME, NAME]
    ordinary_text = "好調4ターン好調状態の場合、集中+1"
    trained_text = "好調4ターン好調状態の場合、集中+1パラメータ+6"

    # Positive exchangeable fallback when pile OCR finds 0 trained matches (inconclusive).
    for inconclusive in (["", "", ""], ["", ordinary_text, ""], ["", ordinary_text, ordinary_text]):
        opts = instances.config(deck, {NAME: rec}, {NAME: stale_one}, slots={NAME: [4, 6]}, pile_texts=inconclusive)
        assert not opts.get("custom_unresolved")
        assert opts["custom"] == {}
        assert opts["custom_instances"] == {
            "1": {"name": NAME, "record": rec, "slot": [4, 6], "basis": "exchangeable"},
        }

    # Exact single match (even if the other copy's OCR was blank) binds that exact index.
    single = instances.config(deck, {NAME: rec}, {NAME: stale_one}, slots={NAME: [4, 6]},
                              pile_texts=["", "", trained_text])
    assert not single.get("custom_unresolved")
    assert single["custom_instances"] == {
        "2": {"name": NAME, "record": rec, "slot": [4, 6], "basis": "pile_text"},
    }

    # Negative contradiction guard: >1 copies matching trained text must stay custom_unresolved.
    contradiction = instances.config(deck, {NAME: rec}, {NAME: stale_one}, slots={NAME: [4, 6]},
                                     pile_texts=["", trained_text, trained_text])
    assert contradiction == {"custom": {}, "custom_unresolved": [NAME]}


def test_second_uncustomized_copy_of_trained_card_binds_single_instance():
    """Reproduce Run #7 W17 相談: buying a 2nd uncustomized 軽い足取り+ after training the 1st copy."""
    from gk.agent import terminal

    card = "軽い足取り+"
    master = customs.master_customs().get(customs.fold(card))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == [1, 1, 1])
    rec = dict(customs.master_variant(master, variant), pick_counts=[1, 1, 1])

    # 1. Live acquisition via state.add_card keeps receipt['copies'] in sync and binds only 1 copy.
    st = produce.ProduceState(
        run_id="test-add-2nd-copy",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        deck=["ステップの基本", card],
        custom_cards={card: rec},
        custom_card_slots={card: [8, 7]},
        custom_receipts={card: {"variant": rec, "slot": [8, 7], "copies": 1}},
    )
    st.add_card(card)
    assert st.deck.count(card) == 2
    assert st.custom_receipts[card]["copies"] == 2
    slots = terminal.custom_slots(st)
    assert slots == {"1": [1, 1, 1]}
    cards, lib = stage._cards(compiler.compile_stage(st.to_state_cfg()))
    assert [c.name for c in cards].count(card) == 2
    assert sum(c.name == card and c != lib[card] for c in cards) == 1
    assert sum(c.name == card and c == lib[card] for c in cards) == 1

    # 2. Restored Run #7 snapshot where deck already has 2 copies while receipt['copies'] == 1:
    # must resolve cleanly without custom_unresolved, leaving the 2nd copy uncustomized.
    st.custom_receipts[card]["copies"] = 1
    assert terminal.custom_slots(st) == {"1": [1, 1, 1]}
    cfg = st.to_state_cfg()
    assert not cfg.get("custom_unresolved")
    assert cfg["custom"] == {}
    assert list(cfg["custom_instances"]) == ["1"]

    # 3. Deleting a copy below receipt['copies'] must STILL fail closed as custom_unresolved.
    st.custom_receipts[card]["copies"] = 2
    assert st.delete_card(card) is True
    assert st.deck.count(card) == 1
    with pytest.raises(ValueError, match="unresolved trained card"):
        terminal.custom_slots(st)


def test_battle_reconcile_syncs_trained_receipt_copies_without_weakening_delete_guard(monkeypatch):
    """Reproduce Run #10 W14: battle opening reconcile drops a phantom 3rd エキサイト+ copy (3 -> 2)."""
    import asyncio
    from gk.agent import terminal
    from test_produce import FakeProduceRun

    card = "エキサイト+"
    master = customs.master_customs().get(customs.fold(card))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == [1, 1, 1])
    rec = dict(customs.master_variant(master, variant), pick_counts=[1, 1, 1])

    st = produce.ProduceState(
        run_id="test-battle-reconcile-copies",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=14,
        deck=["ステップの基本", card, "一発勝負", card, card],
        custom_cards={card: rec},
        custom_card_slots={card: [6, 6]},
        custom_receipts={card: {"variant": rec, "slot": [6, 6], "copies": 3}},
    )

    async def battle_two_copies(run, *args, **kwargs):
        run.battle_result = {
            "deck": ["ステップの基本", card, "一発勝負", "一発勝負", card],
            "deck_read": {
                "opening": True,
                "complete": True,
                "source": "piles",
                "turn_at_scan": 1,
                "tab_count": 5,
                "permanent_inventory": {"status": "verified_opening", "count": 5},
            },
            "read_deck_complete": True,
        }
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", battle_two_copies)
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))
    assert st.deck.count(card) == 2
    assert st.custom_receipts[card]["copies"] == 2
    assert terminal.custom_slots(st) == {"1": [1, 1, 1]}

    # If a battle scan drops ALL copies of a trained card (2 -> 0), never lower copies: fail closed.
    async def battle_zero_copies(run, *args, **kwargs):
        run.battle_result = {
            "deck": ["ステップの基本", "一発勝負", "一発勝負"],
            "deck_read": {
                "opening": True,
                "complete": True,
                "source": "piles",
                "turn_at_scan": 1,
                "tab_count": 3,
                "permanent_inventory": {"status": "verified_opening", "count": 3},
            },
            "read_deck_complete": True,
        }
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", battle_zero_copies)
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))
    assert st.deck.count(card) == 0
    assert st.custom_receipts[card]["copies"] == 2
    with pytest.raises(ValueError, match="unresolved trained card"):
        terminal.custom_slots(st)


def test_final_handoff_resolves_phantom_custom_copy_for_retry_capture(monkeypatch):
    """Live-forward W18 final exam: when battle opening reconcile drops a phantom 3rd
    エキサイト+ copy (3 -> 2), `_run_battle_handoff` recompiles the final retry capture
    so `restriction` clears from `incomplete final rules` to None."""
    import asyncio
    import time
    from test_produce import FakeProduceRun

    card = "エキサイト+"
    master = customs.master_customs().get(customs.fold(card))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == [1, 1, 1])
    rec = dict(customs.master_variant(master, variant), pick_counts=[1, 1, 1])

    st = produce.ProduceState(
        run_id="test-final-handoff-phantom",
        campaign_origin="origin-final-phantom",
        idol="葛城リーリヤ【Agitato】",
        scenario="初",
        difficulty="legend",
        plan="センス",
        dry_run=False,
        week=18,
        total_weeks=18,
        stamina=45,
        max_stamina=45,
        stats={"vo": 1157, "da": 1467, "vi": 2241},
        deck=["ステップの基本", card, "一発勝負", card, card],
        custom_cards={card: rec},
        custom_card_slots={card: [6, 6]},
        custom_receipts={card: {"variant": rec, "slot": [6, 6], "copies": 3}},
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
    )
    read_deck = ["ステップの基本", card, "一発勝負", "一発勝負", card]
    unresolved_opts = instances.config(read_deck, st.custom_cards, st.custom_receipts, slots=st.custom_card_slots)
    assert unresolved_opts.get("custom_unresolved") == [card]
    entry = compiler.compile_stage({
        "stage_key": "produce-final",
        "idol": st.idol,
        "is_lesson": False,
        "from_turn": 1,
        "saved": time.time(),
        "stamina": 45,
        "turns": ["vi"] * 12,
        "mults": {"vo": 11.73, "da": 15.12, "vi": 21.96},
        "drinks": [],
        "deck": read_deck,
        "deck_read": {
            "opening": True,
            "complete": True,
            "source": "piles",
            "turn_at_scan": 1,
            "tab_count": 5,
            "counts": {"手札": 3, "山札": 2, "捨札": 0, "除外": 0},
            "observed": {"手札": 3, "山札": 2, "捨札": 0, "除外": 0},
            "observed_count": 5,
            "permanent_inventory": {"status": "verified_opening", "count": 5},
        },
        **unresolved_opts,
    })
    assert entry["rules"]["partial"] == [f"{card} (unverified training copy)"]

    async def battle_final(run, *args, **kwargs):
        entry["saved"] = time.time()
        run.battle_result = {
            "is_lesson": False,
            "outcome": "合格",
            "entry": entry,
            "deck": read_deck,
            "deck_read": entry["deck_read"],
            "read_deck_complete": True,
        }
        return "合格"

    monkeypatch.setattr(produce.road, "play_battle", battle_final)
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), st, is_lesson=False))
    assert st.deck.count(card) == 2
    assert st.custom_receipts[card]["copies"] == 2
    assert st.retry_context is not None
    assert st.retry_context["restriction"] is None
    assert not st.retry_context["config"]["rules"]["partial"]
    assert {r["name"] for r in st.retry_context["config"]["rules"]["custom_instances"].values()} == {card}


def test_final_handoff_resolves_overtracked_plus_copy_for_retry_capture(monkeypatch):
    """Live-forward W18 final exam: when an uncustomized base copy was over-tracked as `+`
    (`state.deck` has `3× 本番前夜+`, `copies=3`), `reconcile_opening` keeps `3× 本番前夜+`
    (never demoting `+` -> base), while the verified opening scan has `2× 本番前夜+` + `1× 本番前夜`.
    `_run_battle_handoff` must still resolve `本番前夜+` into `custom_instances` for retry capture,
    and fail closed if `0` copies of `本番前夜+` remain or no base copy offsets the deficit."""
    import asyncio
    import time
    from test_produce import FakeProduceRun

    card = "本番前夜+"
    base = "本番前夜"
    master = customs.master_customs().get(customs.fold(card))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == [0, 0, 2])
    rec = dict(customs.master_variant(master, variant), pick_counts=[0, 0, 2])

    def make_state():
        return produce.ProduceState(
            run_id="test-final-handoff-overtracked-plus",
            campaign_origin="origin-final-overtracked-plus",
            idol="葛城リーリヤ【白線】",
            scenario="初",
            difficulty="legend",
            plan="ロジック",
            dry_run=False,
            week=18,
            total_weeks=18,
            stamina=45,
            max_stamina=45,
            stats={"vo": 906, "da": 1700, "vi": 2121},
            deck=["笑顔の基本+", card, card, card, "アイドル魂+"],
            custom_cards={card: rec},
            custom_card_slots={card: [8, 6]},
            custom_receipts={card: {"variant": rec, "slot": [8, 6], "copies": 3}},
            last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        )

    read_deck = [card, card, base, "アイドル魂+", "笑顔の基本+"]
    st = make_state()
    unresolved_opts = instances.config(read_deck, st.custom_cards, st.custom_receipts, slots=st.custom_card_slots)
    assert unresolved_opts.get("custom_unresolved") == [card]
    entry = compiler.compile_stage({
        "stage_key": "produce-final",
        "idol": st.idol,
        "is_lesson": False,
        "from_turn": 1,
        "saved": time.time(),
        "stamina": 45,
        "turns": ["vi"] * 12,
        "mults": {"vo": 9.0, "da": 17.0, "vi": 21.0},
        "drinks": [],
        "deck": read_deck,
        "deck_read": {
            "opening": True,
            "complete": True,
            "source": "piles",
            "turn_at_scan": 1,
            "tab_count": 5,
            "counts": {"手札": 4, "山札": 1, "捨札": 0, "除外": 0},
            "observed": {"手札": 4, "山札": 1, "捨札": 0, "除外": 0},
            "observed_count": 5,
            "permanent_inventory": {"status": "verified_opening", "count": 5},
        },
        **unresolved_opts,
    })

    async def battle_final(run, *args, **kwargs):
        entry["saved"] = time.time()
        run.battle_result = {
            "is_lesson": False,
            "outcome": "合格",
            "entry": entry,
            "deck": read_deck,
            "deck_read": entry["deck_read"],
            "read_deck_complete": True,
        }
        return "合格"

    monkeypatch.setattr(produce.road, "play_battle", battle_final)
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), st, is_lesson=False))
    assert st.retry_context is not None
    assert st.retry_context["restriction"] is None
    assert not st.retry_context["config"]["rules"]["partial"]
    assert {r["name"] for r in st.retry_context["config"]["rules"]["custom_instances"].values()} == {card}

    # Fail-closed: if 0 copies of the trained `+` card remain in the opening scan, stay restricted.
    st_zero = make_state()
    zero_deck = [base, base, base, "アイドル魂+", "笑顔の基本+"]
    zero_opts = instances.config(zero_deck, st_zero.custom_cards, st_zero.custom_receipts, slots=st_zero.custom_card_slots)
    zero_entry = compiler.compile_stage({
        **{k: v for k, v in entry.items() if k not in ("rules", "custom_instances", "custom_unresolved", "deck")},
        "deck": zero_deck,
        **zero_opts,
    })

    async def battle_zero(run, *args, **kwargs):
        zero_entry["saved"] = time.time()
        run.battle_result = {
            "is_lesson": False,
            "outcome": "合格",
            "entry": zero_entry,
            "deck": zero_deck,
            "deck_read": zero_entry["deck_read"],
            "read_deck_complete": True,
        }
        return "合格"

    monkeypatch.setattr(produce.road, "play_battle", battle_zero)
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), st_zero, is_lesson=False))
    assert st_zero.retry_context is not None
    assert st_zero.retry_context["restriction"] == "incomplete final rules"


def test_parse_piles_drops_unambiguous_dropped_plus_scroll_duplicate():
    """Overlapping scroll pages can drop `+` on one read of an upgraded card (e.g. `X+` then `X`).
    `parse_piles` drops the unambiguous excess base duplicate to match the zone header count,
    and refuses to drop when multiple base/plus pairs make the overcount ambiguous."""
    names = ["オトメゴコロ+", "オトメゴコロ", "成長痛+", "成長痛", "励まし+"]
    # Page 1 reads header 山札(3), オトメゴコロ+, 成長痛+; Page 2 overlaps with オトメゴコロ (dropped +) and 励まし+.
    pages = [
        [
            {"text": "山札(3)", "box": [30, 120, 100, 30]},
            {"text": "オトメゴコロ+", "box": [130, 200, 150, 30]},
            {"text": "成長痛+", "box": [130, 320, 150, 30]},
        ],
        [
            {"text": "オトメゴコロ", "box": [130, 200, 150, 30]},
            {"text": "励まし+", "box": [130, 320, 150, 30]},
        ],
    ]
    piles = road.parse_piles(pages, names)
    assert piles["counts"]["山札"] == 3
    assert piles["山札"] == ["オトメゴコロ+", "成長痛+", "励まし+"]

    # Ambiguous: 2 base cards whose `+` is also present, but overcount is only 1 -> fail closed (keep all 4).
    ambiguous_pages = [
        [
            {"text": "山札(3)", "box": [30, 120, 100, 30]},
            {"text": "オトメゴコロ+", "box": [130, 200, 150, 30]},
            {"text": "成長痛+", "box": [130, 320, 150, 30]},
        ],
        [
            {"text": "オトメゴコロ", "box": [130, 200, 150, 30]},
            {"text": "成長痛", "box": [130, 320, 150, 30]},
        ],
    ]
    ambiguous = road.parse_piles(ambiguous_pages, names)
    assert len(ambiguous["山札"]) == 4


def test_parse_piles_and_instances_config_canonicalize_rule_db_alias():
    """Rule-DB OCR alias spellings (e.g. halfwidth `届いて!+` for canonical `届いて！+`)
    must canonicalize in `parse_piles` and match in `instances.config`, while unrelated
    or missing cards still fail closed into `custom_unresolved`."""
    from gk.exam import compiler, customs, instances

    entry = customs.master_customs()[customs.fold("届いて！+")]
    variant = next(v for v in entry["variants"] if v["picks"] == [1, 0])
    record = {**customs.master_variant(entry, variant), "pick_counts": [1, 0]}
    receipt = {"variant": record, "slot": [8, 7], "copies": 1}

    # 1. `parse_piles` canonicalizes `届いて!+` -> `届いて！+` even when `names` lists the alias first.
    pages = [
        [
            {"text": "山札(2)", "box": [30, 120, 100, 30]},
            {"text": "届いて!+", "box": [130, 200, 150, 30]},
            {"text": "本番前夜+", "box": [130, 320, 150, 30]},
        ],
    ]
    piles = road.parse_piles(pages, ["届いて!+", "届いて！+", "本番前夜+"])
    assert piles["山札"] == ["届いて！+", "本番前夜+"]

    # 2. `instances.config` resolves an alias-spelled deck entry (`届いて!+`) against canonical receipt (`届いて！+`).
    cfg = instances.config(
        ["本番前夜+", "届いて!+"],
        {"届いて！+": record},
        {"届いて！+": receipt},
        slots={"届いて！+": [8, 7]},
    )
    assert not cfg.get("custom_unresolved")
    assert cfg["custom_instances"]["1"]["name"] == "届いて!+"
    compiled = compiler.compile_stage({
        "idol": "花海佑芽【The Rolling Riceball】",
        "deck": ["本番前夜+", "届いて!+"],
        "turns": ["da"] * 12,
        "mults": {"vo": 15.0, "da": 13.0, "vi": 10.0},
        "stamina": 44,
        "items": [],
        "events": {},
        **cfg,
    })
    assert not compiled["rules"]["partial"]
    assert "1" in compiled["rules"]["custom_instances"]

    # 3. Fail closed: an unrelated card or missing copy still lands in `custom_unresolved`.
    missing = instances.config(
        ["本番前夜+"],
        {"届いて！+": record},
        {"届いて！+": receipt},
        slots={"届いて！+": [8, 7]},
    )
    assert missing.get("custom_unresolved") == ["届いて！+"]


def test_tooltip_matches_full_effect_and_marker(monkeypatch):
    frame = np.full((800, 500, 3), 248, np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda f: (50, 200, 400, 170))
    monkeypatch.setattr(battle_targets, "selected_card", lambda f, x: (240, 480) if x == 240 else None)
    monkeypatch.setattr(road, "selected_label", lambda *a: None)
    monkeypatch.setattr(road, "battle_skip_button", lambda v: True)
    def view(name=NAME, added="パラメータ+6"):
        titles = [name, "Mental", "好調4ターン", "好調状態の場合、集中+1", added]
        return View([El("text", (.27, (215+26*i)/800, .45, .02), t) for i,t in enumerate(titles) if t], 1)
    assert trained_hand.preview_copy(frame, view(), 240, NAME, record()) is True
    assert trained_hand.preview_copy(frame, view(NAME + "+"), 240, NAME, record()) is True
    assert trained_hand.preview_copy(frame, view(NAME + "+", added=""), 240, NAME, record()) is None
    assert trained_hand.preview_copy(frame, view("楽観的"), 240, NAME, record()) is None
    assert trained_hand.preview_copy(frame, view(), 350, NAME, record()) is None
    assert trained_hand.preview_copy(frame, view(added="パラメータ+7"), 240, NAME, record()) is None
    assert trained_hand.preview_copy(frame, view(added=""), 240, NAME, record()) is False
    frame[320:332, 172:258] = 60
    assert trained_hand.preview_copy(frame, view(added=""), 240, NAME, record()) is None


def test_release_forecast_and_stale_index():
    if not getattr(_rust.load(), "CUSTOM_INSTANCES", False):
        pytest.skip("requires synchronized extension")
    config = cfg()
    mod, lib, payload, master = produce_pick._stage_payload(config)
    json_input = json.loads(payload)
    assert mod.PyExam.from_stage_json(lib, payload).card_names == config["deck"]
    assert len(produce_pick.eval_deck(config, deals=2, workers=1)["scores"]) == 2
    json_input["rules"]["custom_instances"]["1"]["name"] = "楽観的"
    with pytest.raises(ValueError, match="stale"):
        mod.produce_eval_deck(lib, json.dumps(json_input), deals=2, workers=1, master=master)
    with pytest.raises(ValueError, match="stale"):
        mod.PyExam.from_stage_json(lib, json.dumps(json_input))


def test_live_previews_rebind_swapped_copies_and_rank_slots(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from gk.agent.actions import Failed

    config = cfg()
    cards, lib = stage._cards(config)
    mirror = road.Mirror(config["deck"], [1.0]*3, 30, lib, instances=instances.compiled(config))
    mirror.sync_hand([NAME, NAME])
    image = np.zeros((480, 320, 3), dtype=np.uint8)
    hand = [(NAME, 92), (NAME, 230)]
    hud = dict(select=False, skip=True, hp=30, genki=0, score=0, turns_left=3, hand=hand[:], frame=image)
    monkeypatch.setattr(battle_targets, "tooltip", lambda f: None)
    async def noop(*args, **kwargs):
        pass
    run = SimpleNamespace(step=noop)
    async def lift(*args):
        return "ok", NAME
    async def check(r, x, name, record):
        return x == hand[1][1]
    fresh = dict(hud)
    async def ready(*args, **kwargs):
        return fresh
    monkeypatch.setattr(road, "_deselect_lift", noop)
    monkeypatch.setattr(road, "select_card", lift)
    monkeypatch.setattr(trained_hand, "read_preview", check)
    monkeypatch.setattr(road, "wait_ready", ready)
    def identify():
        return asyncio.run(trained_hand.identify(run, mirror.s, hud, hand, [NAME], trained_hand.mixed(config)))
    proof = identify()
    assert mirror.s.hand == [2, 1]
    assert road._playable_card_x(mirror.s, 1, hand, proof) == hand[1][1]
    with pytest.raises(Failed, match="unverified mixed"):
        road._playable_card_x(mirror.s, 1, hand)
    ranked = [(1, (90, 1)), (2, (40, 1))]
    slots = road._ranked_slots(mirror.s, ranked)
    ranking = traces._ranking(mirror.s, mirror.s.hand, road.trace_ranked(mirror.s, ranked, {}), slots)
    assert [r["action"] for r in ranking] == [1, 2]
    fresh["hp"] = 29
    with pytest.raises(Failed, match="hand changed"):
        identify()


def test_extra_same_title_deletion_fails_closed():
    if not getattr(_rust.load(), "CUSTOM_INSTANCES", False):
        pytest.skip("requires synchronized extension")
    config = cfg()
    result = produce_pick.rank_deletions(config, allow_skip=True, workers=1, deals=2)
    assert {row.candidate for row in result} == {None, "楽観的"}


def test_recorded_two_receipts_leave_untrained_twin_unchanged():
    path = next((CONFIG.data / "produce/runs").glob("20261212-184231-*.json"), None)
    if not path:
        pytest.skip("local W17 campaign with both success receipts")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    config = state.to_state_cfg()
    assert not config.get("custom_unresolved")
    assert len(config["custom_instances"]) == 2
    cards, lib = stage._cards(compiler.compile_stage(config))
    edited = [c for c in cards if c != lib[c.name]]
    assert sorted(c.name for c in edited) == sorted([NAME, "存在感+"])
    assert sum(c == lib[NAME] for c in cards) == 1
    presence = next(c for c in edited if c.name == "存在感+")
    assert presence.res_costs == (("good", 0),)
    assert presence.effects == lib["存在感+"].effects
    trained = next(c for c in edited if c.name == NAME)
    assert trained.lines == ("好調6ターン", "好調状態の場合、集中+1", "パラメータ+6")


def test_reanchor_reduced_hand_from_fresh_panel():
    import asyncio,cv2,json
    from types import SimpleNamespace
    from gk.agent import trained_hand
    root=CONFIG.data/"produce/reviews"
    path=root/"20261212-w18copy.json"
    if not path.exists():
        pytest.skip("requires real T11 two-card frame")
    raw=json.loads(path.read_text())["payload"]
    img=cv2.imread(str(path.with_suffix(".jpg")))
    async def frame():
        return img
    r=SimpleNamespace(frame=frame,service=SimpleNamespace(reader=lambda _:raw))
    before={"hand":[("楽観的+",109.505),("ひと呼吸",432.)]}
    after=asyncio.run(trained_hand.current_slots(r,before,[]))["hand"]
    assert [n for n,_ in after]==["楽観的+","ひと呼吸"]
    assert [x for _,x in after]==pytest.approx([189.,352.],abs=2)


def test_same_turn_copy_evidence_cannot_cross_draw_or_substitution():
    from gk.agent import trained_hand
    hand=[("楽観的+",0),("眠気",0)]
    hud=dict(turns_left=1,score=77125,hp=19,genki=9,skip=True)
    proof={"0":{"name":"楽観的+","custom":False}}
    row=dict(turns_left=1,hand=["楽観的+","存在感+","眠気"],hand_count=3,hand_partial=False,
             play_slot=1,play="存在感+",hud={"score":63984},hand_instances=proof,
             sim_after={"stamina":19,"genki":9,"plays_left":1})
    records={"楽観的+":1}
    assert trained_hand.carried_proof(row,hud,hand,records)==proof
    assert not trained_hand.carried_proof(row,dict(hud,turns_left=2),hand,records)
    assert not trained_hand.carried_proof(row,hud,list(reversed(hand)),records)
    assert not trained_hand.carried_proof(dict(row,play="スリリング+",hand=["楽観的+","スリリング+","眠気"]),hud,hand,records)


def test_generated_sleepy_metadata_is_not_a_training_effect(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from gk.agent import road
    from gk.agent.actions import Failed
    from gk.exam import sim
    ordinary=sim.load_cards()["眠気"]
    s=SimpleNamespace(cards=[ordinary,sim.SLEEPY,sim.SLEEPY],hand=[0,1,2],mods=[None]*3,lib={"眠気":ordinary})
    monkeypatch.setattr(sim,"playable",lambda *_:True)
    hand=[("眠気",i) for i in s.hand]
    assert road._playable_card_x(s,1,hand)==hand[1][1]
    s.cards[2]=replace(ordinary,cost=1)
    with pytest.raises(Failed,match="unverified mixed"):
        road._playable_card_x(s,1,hand)


def test_clipped_duration_recovered_from_the_same_lift():
    import asyncio
    import cv2
    import json
    import pytest
    from types import SimpleNamespace
    from gk.agent.reader import Reader
    from gk.agent.scene import View

    path = next(CONFIG.data.glob("road/traces/*1797174397488134743.json"), None)
    if not path:
        pytest.skip("private W12 preview absent")
    saved = json.loads(next(CONFIG.data.glob("produce/runs/20261213-150522-*.json")).read_text())
    raw = json.loads(path.read_text())
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    view = View.parse(raw["scene"])
    record = saved["custom_cards"][raw["meant"]]
    assert trained_hand.preview_copy(frame, view, raw["slot_x"], raw["meant"], record) is None
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    asyncio.run(trained_hand.clipped_duration(run, frame, view))
    assert trained_hand.preview_copy(frame, view, raw["slot_x"], raw["meant"], record) is True
    title = next(e for e in view.elements if e.text == raw["meant"])
    title.text += "+"
    assert trained_hand.preview_copy(frame, view, raw["slot_x"], raw["meant"], record) is True
    title.text += "+"
    assert trained_hand.preview_copy(frame, view, raw["slot_x"], raw["meant"], record) is None


def test_retry_training_suffix_requires_complete_master_effect(monkeypatch):
    import cv2

    trace = next(CONFIG.data.glob("road/traces/*-produce-final-1797184681.jsonl"), None)
    scene = CONFIG.data / "produce/reviews/20261213-175615-T4.json"
    if not trace or not scene.exists() or not scene.with_suffix(".jpg").exists():
        pytest.skip("private retry evidence absent")
    cfg = json.loads(trace.with_suffix(".config.json").read_text())
    row = next(r for r in map(json.loads, trace.read_text().splitlines()) if r.get("play") == "なりきりデビル+")
    assert row["play"] == "なりきりデビル+"
    name = row["hand"][3]
    edit = trained_hand.mixed(cfg)[name]
    payload = json.loads(scene.read_text())
    view = View.parse(dict(payload["payload"], ts=payload["ts"]))
    frame = cv2.imread(str(scene.with_suffix(".jpg")))
    title = next(e.text for e in view.elements if e.text == name + "+")
    assert trained_hand.training_suffix(name, title, edit)
    assert not trained_hand.training_suffix(name, title, dict(edit, unresolved=True))
    assert trained_hand.preview_copy(frame, view, None, name, edit) is None


def test_t4_reinforced_score_preserves_both_trained_effects():
    import cv2
    import json
    from gk.agent.scene import View
    import pytest

    folder = CONFIG.data / "road/traces"
    paths = sorted(folder.glob("*1797184681.lift-*.json"))
    if not paths:
        pytest.skip("private T4 final lifts absent")
    cfg=json.loads(next(folder.glob("*1797184681.config.json")).read_text())
    record=next(r["record"] for r in cfg["custom_instances"].values() if r["name"]=="エキサイト+")
    for path in paths:
        raw=json.loads(path.read_text())
        view=View.parse(raw["scene"])
        if not any(e.text=="スコア+13" for e in view.elements) or raw["meant"] != "エキサイト+":
            continue
        frame=cv2.imread(str(path.with_suffix(".jpg")))
        assert trained_hand.preview_copy(frame,view,raw["slot_x"],raw["meant"],record) is True
        evidence = {}
        assert trained_hand.preview_copy(frame,view,raw["slot_x"],raw["meant"],record,evidence)
        assert evidence == {"battle_score": 13}
        view.find("スコア+13").text = "スコア+12好調1ターン"
        assert trained_hand.preview_copy(frame,view,raw["slot_x"],raw["meant"],record) is None


def test_t9_title_icon_on_the_preview_seam():
    import cv2
    import json
    import pytest
    from gk.agent.scene import View
    folder = CONFIG.data / "road/traces"
    path = next(folder.glob("*1797186674884307664.json"), None)
    if not path:
        pytest.skip("private T9 lift absent")
    cfg = json.loads(next(folder.glob("*1797184681.config.json")).read_text())
    record = next(r["record"] for r in cfg["custom_instances"].values() if r["name"]=="エキサイト+")
    raw = json.loads(path.read_text())
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    view = View.parse(raw["scene"])
    assert trained_hand.preview_copy(frame,view,raw["slot_x"],raw["meant"],record) is False
    view.find("絶好調4タン").text = "絶好調5タン"
    assert trained_hand.preview_copy(frame,view,raw["slot_x"],raw["meant"],record) is None


def test_lifted_standing_position_check_kanji_variant_and_multi_custom_guards(monkeypatch):
    """Run #9 Final Exam regression: PP-OCR reads `元気増加無効2ターン` as `元気增加無効2タン`
    (Chinese variant 增 U+589E instead of Japanese 増 U+5897) on lifted `立ち位置チェック+`
    (customized `[0, 1, 1]`: パラメータ上昇回数+ + 元気+ Lv1, with an ordinary twin in deck).
    Both customized and ordinary copies must verify cleanly, while wrong numbers/missing clauses fail closed."""
    card = "立ち位置チェック+"
    rec = {
        "effects": [
            {"kind": "value", "line": "元気+15", "to": "元気+19"},
            {
                "kind": "change",
                "line": "パラメータ+40（好調効果を2倍適用）",
                "to": "パラメータ+40（好調効果を2倍適用）(2回)",
            },
        ],
        "source": "master",
        "picks": ["パラメータ上昇回数+ + 元気+ Lv1"],
        "pick_counts": [0, 1, 1],
    }
    frame = np.full((960, 540, 3), 248, np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda f: (71, 384, 398, 244))
    monkeypatch.setattr(battle_targets, "selected_card", lambda f, x: (270, 720) if x == 270 else None)
    monkeypatch.setattr(road, "selected_label", lambda *a: None)
    monkeypatch.setattr(road, "battle_skip_button", lambda v: True)

    def make_view(title=card, *, genki="元気+19", wrapped_twice=True, no_genki="元気增加無効2タン", cost_badge="3"):
        # Reproduce exact Run #9 tooltip layout (panel 71, 384, 398, 244 on 540x960 frame).
        rows: list[tuple[float, float, str]] = [
            (270.5, 405.0, title),
            (270.5, 427.5, "Active"),
            (165.0, 455.0, "集中消費3"),
            (178.5, 482.5, genki),
        ]
        if cost_badge:
            rows.append((447.5, 403.0, cost_badge))
        if wrapped_twice:
            rows.extend([
                (158.0, 509.6, "スコア+40"),
                (332.5, 509.6, "好調効果を2倍適"),
                (100.5, 537.0, "用）"),
                (156.5, 536.0, "(2回)"),
            ])
        else:
            rows.extend([
                (162.5, 509.6, "スコア+40"),
                (344.0, 509.6, "好調効果を2倍適用）"),
            ])
        rows.extend([
            (245.0, 564.0, no_genki),
            (174.0, 590.5, "試験・ステージ中1回"),
        ])
        els = [El("text", ((cx - 40) / 540, (cy - 8) / 960, 80 / 540, 16 / 960), text) for cx, cy, text in rows]
        return View(els, 1.0)

    # Customized [0, 1, 1] copy with wrapped `(2回)` and `增` (U+589E) + `2タン` verifies as True.
    assert trained_hand.preview_copy(frame, make_view(), 270, card, rec) is True
    assert trained_hand.preview_copy(frame, make_view(title=card + "+"), 270, card, rec) is True
    # Ordinary twin with `元気+15`, no `(2回)`, and `增` (U+589E) verifies as False.
    assert trained_hand.preview_copy(frame, make_view(genki="元気+15", wrapped_twice=False, cost_badge=""), 270, card, rec) is False
    # Negative safety guards: partial customization, wrong number, wrong duration, or marker conflict must fail closed.
    assert trained_hand.preview_copy(frame, make_view(genki="元気+15", wrapped_twice=True), 270, card, rec) is None
    assert trained_hand.preview_copy(frame, make_view(genki="元気+19", wrapped_twice=False), 270, card, rec) is None
    assert trained_hand.preview_copy(frame, make_view(genki="元気+18", wrapped_twice=True), 270, card, rec) is None
    assert trained_hand.preview_copy(frame, make_view(no_genki="元気增加無効3タン"), 270, card, rec) is None
    assert trained_hand.preview_copy(frame, make_view(title=card + "+", genki="元気+15", wrapped_twice=False), 270, card, rec) is None
    assert trained_hand.preview_copy(frame, make_view(title="立ち位置チェック"), 270, card, rec) is None


def test_run9_final_exam_lifted_standing_position_check_replays():
    import cv2

    folder = CONFIG.data / "road/traces"
    paths = sorted(folder.glob("*1798070929.lift-*.json"))
    run_path = CONFIG.data / "produce/runs/20261224-000646-初-legend-葛城リーリヤ_Agitato_.json"
    if not paths or not run_path.exists():
        pytest.skip("private Run #9 Final Exam lifts absent")
    record = json.loads(run_path.read_text())["custom_cards"]["立ち位置チェック+"]
    seen_custom = 0
    seen_ordinary = 0
    for path in paths:
        raw = json.loads(path.read_text())
        if raw.get("meant") != "立ち位置チェック+":
            continue
        frame = cv2.imread(str(path.with_suffix(".jpg")))
        view = View.parse(raw["scene"])
        verdict = trained_hand.preview_copy(frame, view, raw["slot_x"], raw["meant"], record)
        assert isinstance(verdict, bool), f"unexpected None on {path.name}"
        if verdict:
            seen_custom += 1
        else:
            seen_ordinary += 1
    assert seen_custom >= 5
    assert seen_ordinary >= 8
