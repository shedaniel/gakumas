"""Checkpoint fidelity across every recorded interruption. No game connection."""
import asyncio
from collections import Counter
from copy import deepcopy
import csv
import itertools
import json
from pathlib import Path
from random import Random

import pytest

from gk.agent import campaign_state as cs, day_reset, legend_reward, produce as p
from gk.config import CONFIG
from test_produce import FakeProduceRun

IDOL = "葛城リーリヤ【Agitato】"
LEDGER = Path(__file__).parent / "fixtures/readiness/interruptions.tsv"


def fresh(**kw):
    return p.ProduceState("next", idol=IDOL, dry_run=False, **kw)


def test_every_recorded_interruption_and_final_checkpoint(tmp_path):
    """Replay cutoff advances only when a saved segment actually existed."""
    source = CONFIG.data / "produce/runs"
    finish = next(source.glob("20261212-201257-*Agitato*.json"), None)
    if not finish:
        pytest.skip("requires December Agitato local campaign")
    with LEDGER.open() as f:
        ledger = list(csv.DictReader(f, delimiter="\t"))
    assert len(ledger) == 85
    raw = {}
    for path in source.glob("20261212-*.json"):
        if not ledger[0]["utc"] <= path.stem[:15] <= finish.stem[:15]:
            continue
        row = json.loads(path.read_text())
        if row["dry_run"] is False:
            assert row["run_id"] == path.stem and row["idol"] == IDOL
            assert path.stem[:15] not in raw
            raw[path.stem[:15]] = row
    assert len(raw) == 74
    for item in raw.values():
        after = p.ProduceState.from_dict(deepcopy(item)).to_dict()
        assert {k: after[k] for k in after.keys() & item.keys()} == {k: item[k] for k in after.keys() & item.keys()}
    traces = tmp_path / "road/traces"
    traces.mkdir(parents=True)
    # These are read only. Do not expose any future saved campaign segments.
    for trace in (CONFIG.data / "road/traces").glob("*-produce-lesson-*.config.json"):
        (traces / trace.name).symlink_to(trace.resolve())
    active = []
    counts = Counter()
    for incident in ledger:
        stamp = incident["utc"]
        if incident["status"] == "prelog":
            assert stamp not in raw and active
            # No checkpoint exists for this start. Re-enter only from its predecessor.
            counts["prelog"] += 1
        else:
            saved = raw[stamp]
            assert saved["status"] == incident["status"]
            active.append(saved["run_id"])
            (p.runs_dir(tmp_path) / (active[-1]+".json")).symlink_to((source / (active[-1]+".json")).resolve())
            counts["saved"] += 1
        target = fresh()
        previous = raw[active[-1][:15]]
        if stamp == "20261212-200548":
            with pytest.raises(ValueError, match="completed"):
                cs.restore(tmp_path, target, expected_id=active[-1])
            day_reset.restore_completed(tmp_path, target, active[-1])
            assert target.post_produce and target.memory_generated and target.final_score == 13607
            assert target.campaign_sources == active[1:]
            assert target.campaign_sources == raw[finish.stem[:15]]["campaign_sources"]
            assert target.prior_history[-1]["screen"] == "result"
            assert target.prior_history[-1]["planned_tap"] is None
        else:
            assert cs.restore(tmp_path, target, expected_id=active[-1]) == active[-1]
        assert target.campaign_parent == active[-1]
        assert target.campaign_origin == previous.get("campaign_origin")
        assert target.campaign_sources == active[-len(target.campaign_sources):]
        assert not target.history and not target.guard_audit and not target.retry_context
        for k in set(cs.DURABLE).intersection(previous) - {"deck", "challenge_triggers", "rest_weeks"}:
            assert getattr(target, k) == previous[k], (stamp, k)
        evidence = target.resume_evidence
        if evidence["drinks"] == "persisted":
            assert target.drinks == previous["drinks"]
        else:
            assert not target.drinks and evidence["drinks"] == "await_battle_read"
            if previous["drinks"]:
                assert evidence["last_known_drinks"] == {"segment": active[-1], "names": previous["drinks"]}
        if previous["deck"] != target.deck:
            proof = evidence["deck"]
            if len(target.deck) > len(previous["deck"]):
                assert proof["opening_count"] == 16 and proof["confidence"] == "matched_opening_counts"
                assert target.deck[16:] == proof["reward_cards"]
                assert target.challenge_triggers == previous["challenge_triggers"]
            else:
                card = (evidence.get("duplicate_receipt") or {}).get("card") or evidence["unique_receipt"]["unique_card"]
                assert Counter(previous["deck"]) == Counter([*target.deck, card])
                assert target.challenge_triggers["cards_acquired"] == previous["challenge_triggers"]["cards_acquired"] - 1
        else:
            assert target.challenge_triggers == previous.get("challenge_triggers", {})
        if target.rest_weeks != previous.get("rest_weeks", []):
            assert target.rest_weeks == [8]
            assert any(r["week"] == 8 and (r.get("planned_tap") or {}).get("label") == "休む"
                       for r in target.prior_history)
    assert counts == {"prelog": 12, "saved": 73}
    (p.runs_dir(tmp_path) / finish.name).symlink_to(finish.resolve())
    with pytest.raises(ValueError, match="completed"):
        cs.restore(tmp_path, fresh(), expected_id=finish.stem)


def test_durable_roundtrip_many_restarts_and_zero_values(tmp_path):
    rng = Random(2048)
    st = fresh()
    st.campaign_origin = st.run_id
    for i in range(25):
        st.week = min(i + 1, 18)
        st.status = rng.choice(["failed", "running", "stopped", "guard_blocked"])
        st.deck = rng.choices(["楽観的+", "楽観的", "眠気", "存在感+"], k=17)
        st.items = ["天性の才能"] if i % 2 else []
        st.drinks = ["初星水"] * (i % 4)
        st.stat_weights = dict.fromkeys(("vo", "da", "vi"), 1.0)
        st.stamina = rng.randrange(31) if i % 2 else 0
        st.p_points = rng.randrange(701) if i % 2 else 0
        st.offer_rerolls_page = i % 2
        st.tokubetsu_customize_count = i % 3
        st.midterm_result = {"midterm_rank": 1, "midterm_score": 36833} if st.week > 10 else None
        st.history = [{"screen": "card_pick", "week": st.week}]
        p.save_run(tmp_path, st)
        target = fresh(pending_change=("眠気", "preview", 1., ()), pending_reroll=(1., 2),
                       training_authorization=("test",), retry_context={"pending": True},
                       consult_pending_confirm={"tap": "削除"}, tokubetsu_pending_confirm=("exit", 1., 2))
        target.run_id = f"next-{i}"
        cs.restore(tmp_path, target, expected_id=st.run_id)
        assert not any((target.pending_change, target.pending_reroll, target.training_authorization,
                        target.retry_context, target.consult_pending_confirm, target.tokubetsu_pending_confirm))
        for key in (*cs.DURABLE, "drinks"):
            assert getattr(target, key) == getattr(st, key), (i, key)
        assert len(target.prior_history) == i + 1 and not target.history
        st = target


def test_loading_and_reentry_do_not_double_count_a_card(tmp_path):
    st = fresh(week=15)
    st.run_id = st.campaign_origin = "pick"
    before = list(st.deck)
    st.add_card("始まりの合図+")
    st.history = [{"screen":"card_pick", "week":15, "planned_tap":{"label":"受け取る"},
                   "offer_deck":before, "recommendation":{"action":"confirm_card", "pick":"始まりの合図+"}}]
    p.save_run(tmp_path, st)
    target = fresh()
    cs.restore(tmp_path, target, expected_id=st.run_id)
    target.history = [{"week":15, "screen":"unknown", "wait_kind":"loading/transition"},
                      {"week":15, "screen":"popup_reward", "recommendation":{"action":"wait_reward_transition"}}]
    assert legend_reward.is_receipt(target, "始まりの合図+")
    assert not legend_reward.is_receipt(target, "始まりの合図")
    target.history.append({"week":15, "screen":"week_schedule"})
    assert not legend_reward.is_receipt(target, "始まりの合図+")


def test_opening_copy_order_and_temporary_upgrades():
    known = ["楽観的", "楽観的+", "存在感+", "眠気"]
    for perm in itertools.permutations(["楽観的+", "楽観的+", "存在感", "眠気", "天真爛漫"]):
        assert cs.reconcile_opening(known, perm) == known + ["天真爛漫"]
    assert cs.reconcile_opening(known, ["楽観的+", "存在感+", "眠気"]) == known


def test_original_battle_handoff_retains_inventory(monkeypatch):
    st = fresh(deck=["楽観的", "存在感+", "眠気"], items=["仲良しアルバム"])
    original = st.deck.copy()
    async def battle(run, *args, **kwargs):
        run.battle_result = {"deck": ["存在感", "楽観的+", "眠気"], "items": ["天性の才能"],
                             "deck_read":{"opening":True}, "read_deck_complete":True}
        return "PERFECT"
    monkeypatch.setattr(p.road, "play_battle", battle)
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))
    assert st.deck == original and "仲良しアルバム" in st.items


@pytest.mark.parametrize("alter", [
    {"campaign_origin":"missing"},
    {"custom_card_slots":{"楽観的+":[1, 0]}},
    {"custom_receipts":{"楽観的+": {"copies": 1}}},
])
def test_lost_provenance_cannot_silently_reset_state(tmp_path, alter):
    st = fresh(campaign_origin="next")
    path = p.save_run(tmp_path, st)
    path.write_text(json.dumps(dict(st.to_dict(), **alter)))
    target = fresh()
    target.run_id = "later"
    before = target.to_dict()
    with pytest.raises(ValueError):
        cs.restore(tmp_path, target, expected_id=st.run_id)
    assert target.to_dict() == before


def test_last_known_drinks_survive_repeated_recovery_only_as_evidence(tmp_path):
    st = fresh(drinks=["初星水", "初星水"])
    st.campaign_origin = st.run_id
    expected = {"segment": st.run_id, "names": list(st.drinks)}
    for i in range(3):
        p.save_run(tmp_path, st)
        target = fresh()
        target.run_id = f"later-{i}"
        cs.restore(tmp_path, target, expected_id=st.run_id, interrupted_battle=True)
        assert target.resume_evidence["last_known_drinks"] == expected
        assert target.drinks == []
        assert target.to_state_cfg()["drinks"] == []
        st = target


def test_old_archive_does_not_gain_a_false_empty_source_chain():
    raw = fresh().to_dict()
    raw.pop("campaign_parent")
    raw.pop("campaign_sources")
    raw["campaign_origin"] = "verified-older-run"
    for _ in range(3):
        raw = p.ProduceState.from_dict(raw).to_dict()
        assert "campaign_sources" not in raw and "campaign_parent" not in raw
        assert raw["campaign_origin"] == "verified-older-run"
    st = p.ProduceState.from_dict(raw)
    st.campaign_parent = "previous"
    st.campaign_sources = ["verified-older-run", "previous"]
    assert st.to_dict()["campaign_sources"] == st.campaign_sources
