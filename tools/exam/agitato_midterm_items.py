"""One-worker, paired conditional final rollouts for the three archived midterm choices."""
from collections import Counter
from copy import deepcopy
import json
from math import sqrt
import os
from pathlib import Path
from statistics import mean, stdev
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from gk.agent import produce
from gk.agent.scene import norm
from gk.exam import produce_pick
from gk.exam.stage import observed_turn_type

DATA = Path(os.environ.get("GK_DATA", ROOT / "data"))
# Historical offers and battle cards, then a separate deck with the simulator's
# six mature Sense proxies. These model activation, not the likely future draw.
LATE = ["最高傑作", "覚醒+", "始まりの合図", "準備運動+", "バズワード", "なりきりデビル+", "エキサイト+"]
PROXY = ["最高傑作", "始まりの合図+", "バランス感覚+", "深呼吸+", "アドリブ+", "情熱ターン+", "ハイタッチ+"]


def load(path):
    return json.loads(path.read_text())


def check():
    state = produce.ProduceState.from_dict(load(next((DATA/"produce/runs").glob("20261212-155535-*Agitato*.json"))))
    stage = load(DATA/"produce/reviews/20261212-175135.stage.json")
    card_db = {e["name"]: e["rarity"] for e in load(DATA/"master/cards.json")}
    item_db = {norm(e["name"]): e["name"] for e in load(DATA/"master/items.json")}
    tiles = load(DATA/"produce/reviews/20261212-w10reward15.json")["payload"]["elements"]
    items = [item_db[norm(e["text"])] for e in tiles if e["kind"] == "tile" and e.get("class") == "item"]
    assert items == ["はつぼしメダル（橙）", "ガラスはつみ（橙）", "はつぼし記章"]
    assert len(state.deck) == 20 and not state.drinks and state.max_stamina == 36
    assert state.midterm_result == {"midterm_score": 36833, "midterm_rank": 1}
    corrected = list(stage["turns"])
    for line in next((DATA/"road/traces").glob("*Agitato*1797067443.jsonl")).read_text().splitlines():
        row = json.loads(line)
        if row.get("play") and row["t"] > stage["saved"]:
            i = row["turn"]-1
            corrected[i] = observed_turn_type(corrected[i], row["type"], row["mult"], stage["mults"])
    assert Counter(corrected) == {"vo": 3, "da": 4, "vi": 5}
    print("choices", items, "observed order", corrected, "pre-battle order", stage["turns"], flush=True)

    def compare(label, additions, hp, turns, seed, deals, update):
        s = deepcopy(state)
        for card in additions:
            s.add_card(card)
        rare = sum(card_db[n] != "N" for n in s.deck)
        assert rare == 14 + len(additions)
        if not update:
            s.challenge_triggers = state.challenge_triggers
        cfg = dict(s.to_state_cfg(lesson_week=18), turns=turns, mults=stage["mults"], stamina=hp)
        values = [produce_pick.eval_deck(dict(cfg, items=[*s.items, name]), deals=deals,
                                        seed0=seed, workers=1)["scores"] for name in items]
        if rare < 21:
            assert values[0] == values[1] == values[2]
        def paired(a, b):
            ds = [x-y for x, y in zip(a, b, strict=True)]
            return (round(mean(ds)), round(1.96 * stdev(ds)/sqrt(len(ds))))
        print(label, "deals", deals, "R+", rare, "HP", hp, "means", [round(mean(v)) for v in values],
              "medal minus glass and badge, delta and 95% half-width",
              [paired(values[0], v) for v in values[1:]], flush=True)

    for idx, future in enumerate((LATE, PROXY)):
        for hp in (36, 29):
            compare(("late", "proxy")[idx], future, hp, corrected, 12280000+idx*10000, 256, True)
    for hp, count in ((36, 7), (29, 7), (36, 0), (36, 6)):
        compare("initial", LATE[:count], hp, stage["turns"], 12270000, 128, False)


def legend_holdout():
    state = produce.ProduceState.from_dict(load(next((DATA/"produce/runs").glob("20261212-160120-*Agitato*.json"))))
    acquired = load(next((DATA/"produce/runs").glob("20261212-160414-*Agitato*.json")))
    offer = next(e for e in acquired["history"] if (e.get("recommendation") or {}).get("legend"))
    assert state.deck == offer["offer_deck"]
    candidates = [v["candidate"] for v in offer["recommendation"]["ranked"]]
    cfg = state.to_state_cfg()
    assert cfg["exam_kind"] == "final" and not cfg["drinks"]
    print("saved", [(row["candidate"], row["mean_score"]) for row in offer["recommendation"]["ranked"]])
    opts = dict(workers=1, deals=128, seed0=12392000)
    rows = produce_pick.rank_card_picks(cfg, candidates, allow_skip=False, **opts)
    print("fresh paired ranking", [(row.candidate, round(row.mean_score)) for row in rows], flush=True)
    values = [produce_pick.eval_deck(dict(cfg, deck=state.deck+[name]), **opts)["scores"] for name in candidates[:2]]
    diffs = [x-y for x, y in zip(*values, strict=True)]
    print("raw final means", [round(mean(y)) for y in values], "difference ±95% half-width",
          round(mean(diffs)), round(1.96*stdev(diffs)/sqrt(len(diffs))))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legend", action="store_true", help="check the saved Legend grid on held-out deals")
    if parser.parse_args().legend:
        legend_holdout()
    else:
        check()
