"""Paired medal effects on the recorded second Agitato final. No game transport."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
import json
import math
from pathlib import Path
import random
from statistics import mean, stdev
import subprocess
import time

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_search import run, wilson
from produce_deck_review import DATA, ROOT
from gk.exam import resolve, sim, stage

TRACE = "*Agitato*1797101489"
BASE = ("actual", "filter", "good", "both")


def capture():
    path, = (DATA/"road/traces").glob(TRACE+".config.json")
    cfg = json.loads(path.read_text())
    assert cfg["stage_key"] == "produce-final" and cfg["from_turn"] == 1
    read = cfg["deck_read"]
    assert read["opening"] and read["complete"] and read["tab_count"] == len(cfg["deck"]) == 26
    assert read["zones"]["手札"] + read["zones"]["山札"] == cfg["deck"]
    assert not read["zones"]["除外"] and not cfg["rules"]["partial"]
    assert cfg["stamina"] == 36 and cfg["mults"] == dict(vo=13.74, da=14.66, vi=19.82)
    cards, lib = stage._cards(cfg)
    assert Counter(c.rarity for c in cards) == {"N":6, "R":5, "SR":10, "SSR":4, "legend":1}
    assert [i for i,c in enumerate(cards) if c != lib[c.name]] == [13,20]
    assert "好調6ターン" in cards[20].lines and "好調消費0ターン" in cards[13].lines
    check = cfg["rules"]["items"][0][0]["then"][0]
    assert check["cond"] == dict(test="deck_rarity_ge", value=21, name="R")
    assert check["then"] == [dict(do="gain", res="good", amount=5), dict(do="zone",op="remove_basic")]
    return cfg


def opening(cfg, seed, arm, extra=None):
    cards, lib = stage._cards(cfg)
    items = deepcopy(cfg["rules"]["items"])
    if arm in ("filter", "good", "both"):
        # Apply one or both components with no inventory or rarity change.
        start = items[0][0]
        good, remove = start["then"][0]["then"]
        start["then"] = {"filter":[remove], "good":[good], "both":[good,remove]}[arm]
    elif arm == "extra":
        card = lib[extra]
        assert card.rarity != "N" and (not card.unique or card.name not in cfg["deck"])
        cards.append(card)
    elif arm != "actual":
        raise ValueError(arm)
    rng = random.Random(seed)
    lib_drinks = sim.load_drinks()
    held = [lib_drinks[resolve.rules_canonical("drink",name) or name] for name in cfg["drinks"]]
    s = sim.new_state(cards, [cfg["mults"][t] for t in cfg["turns"]], cfg["stamina"], rng,
                      max_stamina=36, lib=lib, start=False, drinks=held)
    sim.add_stage(s,cfg["rules"]["events"],items,cfg["turns"],extra_draw=cfg["extra_draw"])
    sim.set_battle_utility(s,cfg["battle_utility"])
    sim.begin(s,rng)
    assert len(s.drinks)==2 and s.focus==8 and s.pct["score_boost"][0][0] == 15
    assert s.good == (5 if arm in ("good","both","extra") else 0)
    excluded = [s.cards[n].name for n in s.removed]
    assert len(excluded) == (5 if arm in ("filter","both","extra") else 0)
    assert all("基本" in name for name in excluded)
    return s


def grade(score, rank):
    data = dict(pre_final_stats=[1488,1390,1896],midterm=dict(score=36833,rank=1),
                final_exam=dict(score=score,rank=rank),evaluation=0)
    p = subprocess.check_output([ROOT/"target/debug/examples/grade_observation"],
                                input=json.dumps(data),text=True)
    return json.loads(p)["estimated_post_final"]["total"]


def pair(cfg, seed, arms, budget, extra):
    sr = random.Random(f"field:{seed}")
    opponents = [sr.randint(r["min"],r["max"]) for r in cfg["reference"]["rivals"]]
    row = dict(seed=seed, opponents=opponents, budget=budget, extra_card=extra)
    for arm in arms:
        s = opening(cfg,seed,arm,extra)
        result = run(s,seed ^ 0xAD170,budget,False)
        score = round(result["score"])
        rank = 1 + sum(n>score for n in opponents)
        row[arm] = dict(score=score,rank=rank,evaluation=grade(score,rank))
    return row


def interval(xs):
    m = mean(xs)
    margin = 1.96*stdev(xs)/math.sqrt(len(xs))
    return f"{m:,.0f} [{m-margin:,.0f}, {m+margin:,.0f}]"


def summary(rows,arms):
    print("pairs",len(rows),"seed",rows[0]["seed"],"budget",rows[0]["budget"])
    for arm in arms:
        ss = sum(r[arm]["evaluation"]>=18000 for r in rows)
        print(arm, "mean score", interval([r[arm]["score"] for r in rows]),
              "mean grade", interval([r[arm]["evaluation"] for r in rows]),
              "pass",sum(r[arm]["rank"]<=3 for r in rows),
              "SS or better",sum(r[arm]["evaluation"]>=16000 for r in rows),
              "SS+ count",ss,"Wilson %",wilson(ss,len(rows)),
              "SSS count",sum(r[arm]["evaluation"]>=20000 for r in rows))
    contrasts = [(name,"actual") for name in arms[1:]] + [("both","good"),("both","filter")]
    if "extra" in arms:
        contrasts.append(("extra","both"))
    for a,b in contrasts:
        print(a,"minus",b,
              "points", interval([r[a]["score"]-r[b]["score"] for r in rows]),
              "grade",interval([r[a]["evaluation"]-r[b]["evaluation"] for r in rows]),
              "wins",sum(r[a]["evaluation"]>r[b]["evaluation"] for r in rows),
              "SS+ added/lost",sum(r[a]["evaluation"]>=18000>r[b]["evaluation"] for r in rows),
              sum(r[b]["evaluation"]>=18000>r[a]["evaluation"] for r in rows))


def audit(cfg):
    """Check the exact route, qualifying purchase, hand log and material rules."""
    def load(stamp):
        path, = (DATA / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
        row = json.loads(path.read_text())
        assert row["run_id"] == path.stem and row["idol"] == cfg["idol"] and not row["dry_run"]
        return row

    shop, after, training, current = map(load, ("134007","135100","184231","190334"))
    assert current["stats"] == dict(vo=1488, da=1390, vi=1896)
    assert current["midterm_result"] == dict(midterm_rank=1, midterm_score=36833)
    assert all(run["run_id"] in current["campaign_sources"] for run in [shop, after, training])
    assert shop["p_points"] == after["p_points"] == 330 and training["p_points"] == 80
    buy, = [item for item in shop["history"][0]["recommendation"]["options"]
            if item["kind"] == "buy_card" and item["target"] == "情熱ターン"]
    assert buy["price"] == 50 and buy["target"] not in cfg["deck"]
    candidates = [c["name"] for c in json.loads((DATA / "master/cards.json").read_text())
                  if c["plan"] in ("センス", "フリー") and c["type"] == "active"
                  and "パラメータ+11" in c["lines"] and not c["upgrade"]
                  and 6 in (c["stamina"],c["force_stamina"])]
    assert candidates == [buy["target"]]
    for arm in BASE + ("extra",):
        state = opening(cfg,12911000,arm,buy["target"])
        print(arm,"good", state.good,"excluded",[state.cards[i].name for i in state.removed])
    print("W5 option", buy["target"], buy["price"], "P")
    trace, = (DATA / "road/traces").glob(TRACE + ".jsonl")
    rows = list(map(json.loads,trace.read_text().splitlines()))
    first = rows[0]["statuses"]
    assert first["集中"]["n"] == 8 and first["好調"]["n"] == 0
    assert first["パラメータ上昇量増加"]["pct"] == 15
    for row in rows:
        if row.get("play"):
            print("T", row["turn"], row["hand"], "->", row["play"], "HUD", row["hud"].get("score"))
        elif row.get("kind") == "final":
            print("first attempt", row)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pairs",type=int,default=32)
    p.add_argument("--seed",type=int,default=12911000)
    p.add_argument("--rollouts",type=int,default=128)
    p.add_argument("--seconds",type=int,default=180)
    p.add_argument("--extra")
    p.add_argument("--audit", action="store_true", help="verify archive and openings without search")
    p.add_argument("--output",type=Path)
    p.add_argument("--reports",nargs="+",type=Path)
    p.add_argument("--observed-field",action="store_true",
                   help="regrade saved simulations against all five recorded first-attempt rivals")
    p.add_argument("--extend",type=Path,help="replay one extra card against completed control rows")
    a=p.parse_args()
    if a.audit:
        return audit(capture())
    if a.reports:
        rows=[json.loads(line) for path in a.reports for line in path.read_text().splitlines()]
        assert len(set(r["seed"] for r in rows))==len(rows)
        assert len(set((r["budget"],r["extra_card"]) for r in rows))==1
        if len(rows) < 2:
            p.error("at least two completed trials are required")
        arms = BASE + (("extra",) if rows[0]["extra_card"] else ())
        if a.observed_field:
            trace, = (DATA / "road/traces").glob(TRACE + ".jsonl")
            result, = [r for r in map(json.loads,trace.read_text().splitlines()) if r.get("kind") == "final"]
            field = result["rivals"]
            assert len(field) == 5 and field == sorted(field,reverse=True)
            print("Fixed original rival scores", field)
            for row in rows:
                for arm in arms:
                    score = row[arm]["score"]
                    place = 1 + sum(n > score for n in field)
                    row[arm].update(rank=place, evaluation=grade(score, place))
        return summary(rows,arms)
    if a.observed_field:
        p.error("--observed-field requires --reports")
    if a.pairs < 2 or a.rollouts < 1:
        p.error("need two or more pairs and a positive rollout budget")
    cfg=capture()
    if a.extend:
        if not a.extra or not a.output:
            p.error("--extend requires --extra and a fresh --output")
        rows = []
        started = time.monotonic()
        with a.output.open("x") as out:
            for line in a.extend.read_text().splitlines():
                previous=json.loads(line)
                assert previous["extra_card"] is None and all(arm in previous for arm in BASE)
                added=pair(cfg,previous["seed"],("extra",),previous["budget"],a.extra)
                assert previous["opponents"] == added["opponents"]
                rows.append({**previous,**added})
                print(json.dumps(rows[-1],ensure_ascii=False),file=out,flush=True)
                if len(rows)>=2 and time.monotonic()-started>a.seconds:
                    break
        return summary(rows,BASE+("extra",))
    arms=BASE+(("extra",) if a.extra else ())
    start=time.monotonic()
    rows=[]
    with a.output.open("x") if a.output else nullcontext() as out:
        for seed in range(a.seed,a.seed+a.pairs):
            row=pair(cfg,seed,arms,a.rollouts,a.extra)
            rows.append(row)
            if out:
                print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
            if len(rows)>=2 and time.monotonic()-start>a.seconds:
                break
    print("elapsed",round(time.monotonic()-start,2))
    summary(rows,arms)


if __name__ == "__main__":
    main()
