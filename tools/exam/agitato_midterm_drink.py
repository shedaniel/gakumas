"""Reconstruct the Agitato midterm T7 order tie and price withholding whey. Offline, one worker."""
from __future__ import annotations

import json
from pathlib import Path
import random
from statistics import mean, stdev
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import produce, road  # noqa: E402
from gk.exam import _rust, produce_pick, search, sim, traces  # noqa: E402

DATA = ROOT / "data"
MODEL = DATA / "models/q_v2.npz"
WHEY = "初星ホエイプロテイン"
BOLD = "大胆不敵+"


def position():
    path, = (DATA / "road/traces").glob("*-produce-midterm-1797087333.jsonl")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, _ = traces.read_file(path)
    index = next(i for i, r in enumerate(rows) if r["turn"] == 7 and r["play"] == "drink:" + WHEY)
    row = rows[index]
    mirror = road.Mirror(cfg["deck"], [cfg["mults"][k] for k in cfg["turns"]],
                         row["hud"]["hp"], road.load_cards(), drinks=row["drink_slots"])
    mirror.s.turn = row["turn"]
    road.resume_mirror(mirror, rows[:index], cfg, row["turn"], row["turns_left"])
    s = mirror.s
    s.score, s.turn_types = row["hud"]["score"], cfg["turns"]
    mirror.sync_status(row["statuses"], row["hud"]["hp"], row["hud"]["genki"])
    mirror.sync_hand(row["hand"])
    s.drinks = road.resolve_drinks(row["drink_slots"])
    sim.set_battle_utility(s, cfg["battle_utility"])
    assert [s.cards[i].name for i in s.hand] == row["hand"]
    # The historical mirror reset a clipped 好調 row. Keep that recorded state
    # as a separate control and retain the corrected replay counter here.
    assert s.good == 33 and row["sim_before"]["good"] == 0
    assert json.loads(json.dumps(road.trace_state(s))) == dict(row["sim_before"], good=s.good)
    assert cfg["battle_utility"]["drink_weight"] == 0 and not s.is_lesson
    return s, cfg, row


def paired(s, cfg, row):
    drink = sim.drink_action(row["drink_slot"])
    card, = [i for i in s.hand if s.cards[i].name == BOLD]
    differences, retained = [], []

    def evaluate(t, seed):
        # Same world count per action even after removing one legal candidate.
        return search.evaluate(t, rng=random.Random(seed), workers=1, solver="race:elim0=9999",
                               objective="mean", policy_path=MODEL,
                               max_rollouts=128 * len(sim.legal_actions(t)))

    for seed in range(3040, 3046):
        normal = evaluate(s, seed)
        assert len(normal.samples[drink]) == len(normal.samples[card]) == 128
        assert normal.samples[drink] == normal.samples[card]
        assert normal.traces[drink] == normal.traces[card]
        assert abs((normal[drink][0] - normal[card][0]) - 1e-6) < 1e-9

        # Distilled rollout_actions_distilled suppresses drinks only for a positive
        # weight in exams. A small negative marker measures the unused count at
        # terminal_utility without changing that branch. Check all turn scores too.
        instrumented = s.copy()
        sim.set_battle_utility(instrumented, dict(cfg["battle_utility"], drink_weight=-.01))
        counted = evaluate(instrumented, seed)
        assert normal.traces[card] == counted.traces[card]
        for before, after in zip(normal.samples[card], counted.samples[card], strict=True):
            count = (before - after) * 100
            assert abs(count - round(count)) < 1e-6
            retained.append(round(count))
        saved = s.copy()
        saved.drinks[row["drink_slot"]] = None
        hold = evaluate(saved, seed)
        differences.extend(a-b for a, b in zip(normal.samples[card], hold.samples[card], strict=True))
    return dict(pairs=len(differences), held_any_after_card=sum(k > 0 for k in retained),
                spend_minus_hold=mean(differences), paired_se=stdev(differences)/len(differences)**.5)


def carry(cfg, row, first_offer):
    snapshot, = (DATA / "produce/runs").glob("20261212-152259-*Agitato*.json")
    state = produce.ProduceState.from_dict(json.loads(snapshot.read_text()))
    out = []
    for stats in (state.stats, dict(vo=1361, da=928, vi=2422)):
        state.stats = stats
        # The reserve API counts the current week. W12 counts lesson rewards alone,
        # W11 also models an ordinary 活動支給 choice. Neither assumes W13 stock.
        stage = state.to_state_cfg(lesson_week=first_offer)
        stage.update(deck=cfg["deck"], drinks=row["drink_slots"])
        mod, lib, spec_json, master = produce_pick._stage_payload(stage)
        model = _rust.resolve_policy_model(MODEL, all_plans=True)
        runs = [mod.produce_drink_reserve(lib, spec_json, model=model, master=master, workers=1,
                                         deals=32, seed0=seed) for seed in (5000, 16000, 27000)]
        offers = [w for w in (11, 12, 14, 16) if w >= first_offer]
        assert all(r["offer_weeks"] == offers and r["capacity"] == 3 for r in runs)
        for i, name in enumerate(row["drink_slots"]):
            values = [2.1 * r["drink_values"][i] for r in runs]
            out.append(dict(stats=stats, drink=name, offer_weeks=offers, raw_grade=mean(2.1*r["exam_values"][i] for r in runs),
                            net_grade=mean(values), net_batches=values,
                            replacement_chance=mean(r["replacement_chance"][i] for r in runs)))
    return out


if __name__ == "__main__":
    if not MODEL.is_file():
        raise SystemExit(f"Missing {MODEL}")
    s, cfg, row = position()
    historical = s.copy()
    historical.good = row["sim_before"]["good"]
    print(json.dumps(dict(logged=row["ranked"][:2], comparison=paired(historical, cfg, row),
                          corrected=paired(s, cfg, row), carry=carry(cfg, row, 12) + carry(cfg, row, 11)),
                     ensure_ascii=False, indent=2))
