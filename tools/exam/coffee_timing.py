"""Check the opening Iced Coffee decision on the recorded Agitato final, without input."""
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"server"))
from gk.exam import sim, traces
from gk.agent import road


def main():
    path, = (ROOT / "data/road/traces").glob("*-produce-final-1797101489.jsonl")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, _ = traces.read_file(path)
    start = traces.run(rows[:2], cfg, follow=True, upto=1)[-1]["state"]
    assert rows[0]["play"] == "drink:厳選初星マキアート" and rows[1]["play"] == "静かな意志+"
    slot, = [i for i,d in enumerate(start.drinks) if d and road.name_key(d.name)=="アイスコーヒー"]
    effect, = start.drinks[slot].effects
    assert effect.res=="focus" and effect.amount==3
    # Match the same shuffled piles and random action streams in both orders.
    def play(seed, early):
        s = start.copy()
        sim.shuffle_pile(s, random.Random(seed))
        skill, = [i for i in s.hand if s.cards[i].name == rows[1]["play"]]
        if early:
            sim.apply(s, sim.drink_action(slot), random.Random(seed+10))
            assert (s.turn,s.plays_left,s.stamina,s.focus)==(start.turn,start.plays_left,start.stamina,start.focus+3)
        sim.step(s, skill, random.Random(seed+11))
        if not early:
            sim.apply(s, sim.drink_action(slot), random.Random(seed+10))
        return s
    for seed in range(64):
        a, b = play(seed,True), play(seed,False)
        assert a.turn == b.turn == 2
        assert road.search_key(a)==road.search_key(b)
    print("64 paired equal T2 states",road.trace_state(a))
    # Replay each later card twice from its recorded state, holding its
    # selection, statuses and draw stream fixed. No replacement policy assumed.
    index, = [i for i,row in enumerate(rows) if road.name_key(row["play"] or "")=="DRINK:アイスコーヒー"]
    gains = []
    def compare(i, s, action, event):
        if i==0 or i>=index or action is None or sim.is_drink_action(action):
            return
        a,b=s.copy(),s.copy()
        b.focus += 3
        sim.apply(a,action,random.Random(80+i))
        sim.apply(b,action,random.Random(80+i))
        assert round(a.score)==rows[i]["sim_after"]["score"]
        gains.append((s.turn,rows[i]["play"],b.score-a.score))
    traces.run(rows[:index+1],cfg,follow=True,on_play=compare)
    print(gains,"additional points from earlier +3",sum(x[2] for x in gains))


if __name__ == "__main__":
    main()
