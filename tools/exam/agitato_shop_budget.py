"""Bounded retrospective W5/W13 pricing with an explicit later training budget. No game access."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import argparse
import sys

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "server"))

from gk.agent.produce import ProduceState
from gk.exam import produce_pick, rulelang


def read(stamp):
    path, = (DATA/"produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
    return json.loads(path.read_text())


def eligible(deck):
    cards = rulelang.load_cards()
    return sum(cards[n].rarity.upper() in ("R", "SR", "SSR", "LEGEND") for n in deck)


def current_shop():
    w5, w13 = [ProduceState.from_dict(read(stamp)).to_state_cfg() for stamp in ("134007", "162741")]
    assert (w5["week"],eligible(w5["deck"]),w13["week"],eligible(w13["deck"])) == (5,8,13,16)
    acts = [dict(kind=k,target=n,price=p) for k,n,p in (
        ("buy_card","静かな意志+",110), ("upgrade","タイミングの基本",100),
        ("delete","眠気",100), ("buy_drink","厳選初星マキアート",100))]
    first = [dict(kind="buy_card",target="情熱ターン",price=50)]
    assert produce_pick.shop_forecast(w5,330,first,deals=2,workers=1) is None
    print("W5 R+ count",eligible(w5["deck"]),"no medal forecast")
    for early, price in ((None,0), ("情熱ターン",50), ("トークタイム+",100)):
        spec = deepcopy(w13)
        if early:
            spec["deck"] = produce_pick._add_card_to_deck(spec["deck"], early)
            counts = spec["challenge_triggers"]
            updated = produce_pick.challenge_triggers(spec["challenge_items"], counts,
                                                       event="card",deck_len=len(spec["deck"]))
            spec["challenge_triggers"] = {k:updated[k] for k in counts}
        res = produce_pick.shop_forecast(spec,420-price,acts,deals=32,workers=1)
        assert res and res["reward_weeks"]==[14,15,16]
        choice = res["plans"][0]["paths"][-1] if res["plans"] else None
        print("W13",early,"R+",res["rare"],"ceiling",res["affordable_ceiling"],
              "recommended",res["recommended"],"max future count path",choice)


def budget():
    """How much P would be left under the same later expenses and rewards?"""
    first = read("134007")["history"][0]
    card, = [o for o in first["recommendation"]["options"] if o["kind"] == "buy_card"]
    assert (first["p_points"], card["target"], card["price"]) == (330, "情熱ターン", 50)
    balances = [read(stamp)["p_points"] for stamp in ("162741", "163243", "171938", "184231")]
    assert balances == [420, 110, 270, 80]
    price = card["price"]
    print("W5 observed", first["p_points"], "after conditional purchase", first["p_points"]-price)
    print("Same later transactions, actual balances", balances)
    print("With earlier card", [p-price for p in balances])
    print("W17 actual training spend", balances[2]-balances[3])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast", action="store_true",
                        help="also replay the W13 32-deal shelf with and without an earlier addition")
    args = parser.parse_args()
    budget()
    if args.forecast:
        current_shop()
