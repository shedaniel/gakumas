"""Matched W13 deletion rollouts with current or conditional additional R+ cards."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from copy import deepcopy
from math import sqrt
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "server"))
from gk.agent import produce
from gk.config import CONFIG
from gk.exam import produce_pick


def run():
    row = json.loads(next((CONFIG.data / "produce/runs").glob("20261212-162741-*Agitato*.json")).read_text())
    s = produce.ProduceState.from_dict(row)
    options = row["history"][8]["recommendation"]["ranked"]
    visible = [SimpleNamespace(name=o["candidate"]) for o in options if o["candidate"]]
    print("picker names", [o.name for o in visible])
    print("reconstructed grid cfg (deduplicated names)", produce._picker_eval_state_cfg(s, visible, filtered=True)["deck"])
    targets = ["眠気", "タイミングの基本", "思考の基本", "ステージングの基本", "ステップの基本"]
    additions = ["静かな意志", "覚醒+", "始まりの合図", "準備運動+", "バズワード"]
    for n, seed, count in [(0,5000,32), (0,12670000,128), (5,12670000,128), (4,12670000,128)]:
        future = deepcopy(s)
        for name in additions[:n]:
            future.add_card(name)
        cfg = future.to_state_cfg()
        trials = dict(deals=count, workers=1, seed0=seed)
        ranked = produce_pick.rank_deletions(cfg, targets, allow_skip=True, **trials)
        print("added", n, "seed", seed, "deals", count,
              [(r.candidate, round(r.delta_vs_base), round(r.se), round(r.win_rate_vs_base, 3)) for r in ranked], flush=True)
        if seed != 5000:
            samples = []
            for target in [None, *targets[:2]]:
                deck = list(cfg["deck"])
                if target:
                    deck.remove(target)
                samples.append(produce_pick.eval_deck(dict(cfg, deck=deck), **trials)["scores"])
            delta = [a-b for a,b in zip(*samples[1:], strict=True)]
            print("raw base, sleepy, timing", [round(mean(x)) for x in samples],
                  "sleepy minus timing ±95%",round(mean(delta)),round(1.96*stdev(delta)/sqrt(len(delta))), flush=True)


if __name__ == "__main__":
    run()
