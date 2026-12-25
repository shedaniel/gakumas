"""Enumerate the actual affordable late-game customizations on one 楽観的+."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT/"server"))
from gk.agent.produce import ProduceState
from gk.config import CONFIG
from gk.exam import customs, produce_pick


def main():
    path, = (CONFIG.data/"produce/runs").glob("20261212-171938-*Agitato*.json")
    state = ProduceState.from_dict(json.loads(path.read_text()))
    card = "楽観的+"
    assert state.p_points == 270 and len(state.deck) == 26 and len(state.drinks) == 2
    assert state.deck.count(card) == 2 and not state.custom_cards
    entry = customs.master_customs()[card]
    paid = {}
    config = state.to_state_cfg()
    config.pop("forecast", None)
    for row in entry["variants"]:
        key = tuple(row["picks"])
        if not 0 < sum(key) <= entry["max"]:
            continue
        cost = sum(sum(option["points"][:level]) for option, level in zip(entry["options"], key, strict=True))
        if cost <= state.p_points:
            paid[str(key)] = cost, row
    print("Observed HP, stats, drinks", state.stamina, state.stats, state.drinks, flush=True)
    print("Single copy, master variants", len(paid), flush=True)
    for seed, deals in ((5000, 64), (12397000, 128)):
        rows = produce_pick.rank_customs(config, card, {k: v for k, (_, v) in paid.items()}, deals=deals,
                                         seed0=seed, workers=1, allow_skip=True)
        assert {row.candidate for row in rows} == {None, *paid}
        print(seed, deals, flush=True)
        for r in rows:
            print(r.candidate, paid.get(r.candidate, (0, None))[0], round(r.mean_score, 1),
                  round(r.delta_vs_base, 1), round(r.se, 1), round(r.win_rate_vs_base, 3), flush=True)


if __name__ == "__main__":
    main()
