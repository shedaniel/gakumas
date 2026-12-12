#!/usr/bin/env python3
"""Replay the W16 decision offline. No controller, inventory or live rule writes."""
import argparse
import json
import random
import shutil
import statistics
import sys
import tempfile
from collections import Counter
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import produce, road
from gk.exam import _rust, produce_pick, rulelang, search, sim, traces

KAMPO = "パワフル漢方ドリンク"


def sample(state, slot, draws, blocks):
    retrieved = Counter()
    for seed in range(draws):
        s = state.copy()
        rng = random.Random(seed)
        sim.shuffle_pile(s, rng)
        sim.apply(s, sim.drink_action(slot), rng)
        retrieved[s.cards[s.hand[-1]].name if len(s.hand) > len(state.hand) else "no draw"] += 1
    if not blocks:
        return {"draws": retrieved}
    samples = {a: [] for a in sim.legal_actions(state)}
    for seed in range(8100, 8100+blocks):
        stats = search.evaluate(state, 1.0, rng=random.Random(seed), max_rollouts=len(samples)*128,
                                objective="lesson", workers=1, solver="race:elim0=9999")
        for a in samples:
            if len(stats.samples[a]) != 128:
                raise ValueError("sample budget changed. Paired comparisons unavailable")
            samples[a].extend(stats.samples[a])
    def gain(x):
        return min(x, state.perfect_score) if x >= state.clear_score else max(x//2, 10)
    spend = samples[sim.drink_action(slot)]
    results = {}
    for action, xs in samples.items():
        diff = [gain(a) - gain(b) for a, b in zip(spend, xs, strict=True)]
        results[road.action_name(state, action)] = {
            "n": len(xs), "lesson": statistics.mean(map(gain, xs)),
            "perfect": statistics.mean(x >= state.perfect_score for x in xs),
            "below_clear": statistics.mean(x < state.clear_score for x in xs),
            "kampo_minus_action": statistics.mean(diff),
            "paired_se": statistics.stdev(diff) / len(diff)**.5,
        }
    return {"draws": retrieved, "actions": results}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--draws", type=int, default=48)
    p.add_argument("--blocks", type=int, default=4, help="128 paired continuations per action in each block")
    p.add_argument("--reserves", action="store_true", help="reprice the held drinks at 8, 64 and 256 deals")
    args = p.parse_args()
    path, = (ROOT/"data/road/traces").glob("*-produce-lesson-1797094067.jsonl")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, _ = traces.read_file(path)
    s = traces.resume_state(rows[:2], cfg)[0]
    if road.trace_state(s) != rows[1]["sim_after"] or s.turn != 2 or (s.clear_score, s.perfect_score) != (395, 720):
        raise ValueError("saved turn does not match the W16 position")
    slot, = [i for i, d in enumerate(s.drinks) if d and d.name == KAMPO]
    target, = [c.name for c in s.cards if "idol-unique" in c.tags]
    if target not in rows[2]["hand"] or target in rows[1]["hand"]:
        raise ValueError("no independent evidence of the signature entering the hand")
    print(json.dumps({"engine": _rust.load().__file__, "target": target, "initial": road.trace_state(s),
                      "saved_value": sim.battle_utility(s)["drink_values"]}, ensure_ascii=False), flush=True)
    fixed = s.copy()
    drink = fixed.drinks[slot]
    fixed.drinks[slot] = replace(drink, effects=(replace(drink.effects[0], name=target), *drink.effects[1:]))
    for label, state in (("engine", s), ("explicit_signature_control", fixed)):
        print(json.dumps({label: sample(state, slot, args.draws, args.blocks)}, ensure_ascii=False), flush=True)
    if not args.reserves:
        return
    run, = (ROOT/"data/produce/runs").glob("20261212-164107-*.json")
    produce_state = produce.ProduceState.from_dict(json.loads(run.read_text()))
    spec = produce_state.to_state_cfg(lesson_week=16)
    spec.update({k: cfg[k] for k in ("deck", "items", "drinks", "custom")})
    mod, lib, payload, master = produce_pick._stage_payload(spec)
    model = _rust.resolve_policy_model(None, all_plans=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "rules"
        shutil.copytree(rulelang.rules_dir(), root)
        db = json.loads((root/"drinks.json").read_text())
        db[KAMPO]["rules"][0]["name"] = target
        (root/"drinks.json").write_text(json.dumps(db, ensure_ascii=False))
        for label, library in (("engine", lib), ("explicit_signature_control", mod.PyLibrary.from_dir(str(root)))):
            for deals, seed in [(8, 5000), (64, 5000), (256, 6000)]:
                reserve = mod.produce_drink_reserve(library, payload, model=model, master=master, workers=1,
                                                     deals=deals, seed0=seed)
                print(json.dumps({label: reserve, "seed": seed}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
