#!/usr/bin/env python3
"""Recover the archived W5 Agitato shop context and price its choices offline. Never sends input."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import produce as p
from gk.agent.shop_resume import build_receipt, read, recover_archive
from gk.config import CONFIG
from gk.exam import produce_pick

IDOL = "葛城リーリヤ【Agitato】"
SEGMENTS = ("101537", "102424", "104807", "105104", "105918", "110428")
STAT_READ = "20261212-101537-offers/1797073504183.json"
SHOP = "20261212-110428-prestop.json"


def recover(data: Path, verify: Path | None = None):
    archive = data / "produce"
    run_ids = [f"20261212-{stamp}-初-legend-葛城リーリヤ_Agitato_" for stamp in SEGMENTS]
    receipt = build_receipt(archive, run_ids, ["20261212-110428-held.json", SHOP], STAT_READ)
    state, shop, evidence = recover_archive(archive, receipt, IDOL, verify=verify)
    return state, shop, evidence


def price(state, shop, copies, deals):
    cfg = state.to_state_cfg()
    cfg["deck"] = [c for c in cfg["deck"] if c != "眠気"] + ["眠気"] * copies
    options = []
    for kind, score, price in [
        ("card", produce_pick.rank_card_picks, dict(shop["cards"])),
        ("drink", produce_pick.rank_drink_picks, dict(shop["drinks"])),
        ("upgrade", produce_pick.rank_upgrades, shop["upgrade"]),
        ("delete", produce_pick.rank_deletions, shop["delete"]),
    ]:
        args = [list(price)] if isinstance(price, dict) else []
        for ev in score(cfg, *args, deals=deals, workers=2):
            if ev.candidate is None:
                continue
            cost = price.get(ev.candidate) if isinstance(price, dict) else price
            if cost is not None and 0 < cost <= state.p_points:
                options.append(dict(kind=kind, target=ev.candidate, price=cost,
                                    delta=round(ev.delta_vs_base, 2), se=round(ev.se, 2)))
    return sorted(options, key=lambda row: -row["delta"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-scene", type=Path, help="additional archived gateway scene to compare")
    parser.add_argument("--receipt", type=Path, help="also write a separate evidence manifest, never overwrites")
    parser.add_argument("--deals", type=int, default=32)
    parser.add_argument("--out", type=Path, help="new offline review JSON, never overwrites")
    args = parser.parse_args()
    state, shop, evidence = recover(CONFIG.data, args.verify_scene)
    if args.receipt:
        with args.receipt.open("x", encoding="utf-8") as f:
            json.dump(evidence["receipt"], f, ensure_ascii=False, indent=2)
    print(state.stats, state.stamina, state.max_stamina, state.p_points, state.challenge_triggers, shop, flush=True)
    results = {}
    for copies in range(1, Counter(state.deck)["眠気"]+1):
        results[copies] = price(state, shop, copies, args.deals)
        print(copies, results[copies][:3], flush=True)
    if args.out:
        snapshot = state.to_dict()
        for key in ("history", "guard_audit"):
            snapshot.pop(key)
        with args.out.open("x", encoding="utf-8") as f:
            json.dump({"offline_only": True, "evidence": evidence, "state": snapshot, "shop": shop,
                       "deals": args.deals, "ranked_by_sleep_count": results}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
