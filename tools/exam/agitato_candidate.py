"""Build and check the separate slot-20 candidate. No game or writer is started."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import agitato_formation_confirmation as confirmation
from agitato_formations import ARCHIVE
from agitato_validation import DATA, ROOT, require
from gk.agent import produce, slot20

CANDIDATE = Path(__file__).with_name("agitato_dance_early.json").resolve()


def candidate():
    confirmation.check_inventory()
    arm = json.loads(ARCHIVE.read_text().splitlines()[-1])
    require(arm["stage"] == "holdout" and arm["arm"] == confirmation.ARM, "unexpected challenger")
    inputs = json.loads((ROOT / "crates/gk-produce/fixtures/agitato/second.json").read_text())
    results = confirmation.replay(confirmation.ARCHIVE)
    config = json.loads(confirmation.ARCHIVE.read_text().splitlines()[0])["candidate"]["config"]
    supports = json.loads((DATA / "inventory/supports.json").read_text())["supports"]
    memories = json.loads((DATA / "inventory/memories.json").read_text())["memories"]
    master = json.loads((DATA / "master/supports.json").read_text())["supports"]
    cards = json.loads((DATA / "master/cards.json").read_text())
    idol = json.loads((DATA / "master/produce_hajime_legend.json").read_text())["idols"]["i_card-kllj-3-022"]
    plan = idol["plan"]
    require(idol["full_name"] == config["idol"] == inputs["idol"], "idol mismatch")
    require([s["source"] for s in config["support"]["battle_upgrades"]] ==
            ["support:" + sid for sid in [*arm["supports"], arm["rental"]]], "different support order")
    rental = inputs["rental"]
    require(rental["id"] == arm["rental"] and arm["rental"] not in arm["supports"], "rental conflict")
    own = []
    for sid in arm["supports"]:
        s, = (row for row in supports if row["id"] == sid)
        own.append({k: s[k] for k in ("id", "name", "plan", "level", "limit_break")})
    for s in own + [rental]:
        m, = (row for row in master if row["id"] == s["id"])
        require(m["name"] == s["name"] and slot20.plan_allows(plan, m["plan"]), "incompatible support")
        require(m["level_caps"][s["limit_break"]] == s["level"], "unexpected support cap")
    require([s["level"] for s in own] == [40, 40, 40, 40, 50] and rental["level"] == 60,
            "different support levels")
    require(len(set(arm["memories"])) == 4, "duplicate memory")
    selected = []
    for idx in arm["memories"]:
        m, = (row for row in memories if row["idx"] == idx)
        c = slot20.memory_card(m)
        skill, = (row for row in cards if row["id"] == c["id"] and row["name"] == c["name"])
        require(slot20.plan_allows(plan, skill["plan"]) and skill["unlock_plv"] <= inputs["producer_level"],
                "incompatible card")
        require(c["produce"] and c["upgraded"] and m["phase"] in ("ProduceStart", "EndAuditionMid"),
                "wrong card or phase")
        aliases = [v["idx"] for v in memories if v["plan"] == m["plan"] and v["phase"] == m["phase"]
                   and slot20.memory_card(v).get("name") == c["name"]]
        require(aliases == [idx], "ambiguous memory with the same plan, phase and card")
        selected.append(dict(idx=idx, plan=m["plan"], idol_card_id=m["idol_card_id"],
                             card=dict(id=c["id"], name=c["name"], after_midterm=m["phase"] == "EndAuditionMid")))
    for late, field in [(False, "memory_cards"), (True, "memory_cards_after_midterm")]:
        names = [m["card"]["name"] for m in selected if m["card"]["after_midterm"] == late]
        require(names == config["support"][field], "different grants")
    require(inputs["challenge"] == config["challenge"]["items"] ==
            produce.produce_master.recommend_challenge_p_items(inputs["idol"])
            and slot20.challenge_lesson_limit(inputs["challenge"]) == 90, "challenge mismatch")
    return dict(idol=inputs["idol"], idol_id=idol["id"], plan=plan, preset_slot=20, supports=own,
                memories=selected, rental_support=rental, challenge=inputs["challenge"],
                producer_level=inputs["producer_level"], assessment=dict(
                    study=confirmation.ARCHIVE.name, arm=confirmation.ARM, starts=512,
                    mean_evaluation=results[confirmation.ARM]["mean_evaluation"],
                    ss_plus=results[confirmation.ARM]["all_starts"]["SS+"],
                    note="The slot reader selects owned supports and memories only. Rental and challenge items are separate."))


async def dry_check(winner):
    # The fake run can only record log messages and has no frame or input transport.
    run = SimpleNamespace(step=AsyncMock())
    state = produce.ProduceState(run_id="offline", idol=winner.idol, plan=winner.plan)
    view = produce.View.parse({"ts": 1, "elements": []})
    for step in ("step2_support", "step3_memory"):
        report = {"parsed": {"step": step}, "recommendation": {"action": "write_slot20"}}
        result = await produce._slot20_hook(run, None, state, report, view, winner.source, DATA, dry_run=True)
        require(result == "slot20_dry_run" and state.slot20_done[step], "setup reader refused candidate")
    require(run.step.await_count == 2, "expected one dry-run preview per picker")


def verify(write=False):
    expected = candidate()
    if write:
        with CANDIDATE.open("x") as f:
            print(json.dumps(expected, ensure_ascii=False, indent=2), file=f)
    require(json.loads(CANDIDATE.read_text()) == expected, "candidate does not match confirmed inventory")
    path = produce._loadout_path(str(CANDIDATE), DATA)
    require(path == CANDIDATE and path != produce._loadout_path("auto", DATA), "unexpected report path")
    winner = slot20.load_winner(path, DATA / "inventory")
    require(not slot20.plan_problems(winner, expected["plan"]), "slot-20 plan guard refused")
    require(produce._norm_idol_text(winner.idol) == produce._norm_idol_text(expected["idol"])
            and expected["preset_slot"] == slot20.TARGET_PRESET, "wrong target")
    require([m["idx"] for m in winner.memories] == [174, 4, 172, 81], "memory mismatch")
    for s, target in zip(winner.supports, expected["supports"], strict=True):
        require(all(s[k] == v for k, v in target.items()), "support mismatch")
    asyncio.run(dry_check(winner))
    print("Slot 20 reader accepted", path)
    print("Owned", [(s["name"], s["level"]) for s in winner.supports])
    print("Memories", [(m["idx"], slot20.memory_card(m)["name"], m["phase"]) for m in winner.memories])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true", help="Create the separate report only if absent.")
    verify(parser.parse_args().create)
