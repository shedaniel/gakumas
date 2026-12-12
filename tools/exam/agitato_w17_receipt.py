"""Replay the archived W17 venue score with one paired W15 card receipt corrected."""
from pathlib import Path
import json
import sys
from time import perf_counter
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from gk.agent import campaign_state, final_visit, produce
from gk.config import CONFIG


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-deals", type=int, choices=(32, 64), default=32,
                        help="32 from the actual launch or 64 for the sensitivity")
    args = parser.parse_args()
    data = CONFIG.data
    path, = (data/"produce/runs").glob("20261212-170708-*Agitato*.json")
    old = produce.ProduceState.from_dict(json.loads(path.read_text()))
    stored = next(e["recommendation"] for e in old.history if (e.get("recommendation") or {}).get("ranked") and
                  (e.get("recommendation") or {}).get("kind") == "special_guidance")
    chain = [json.loads((path.parent/(name+".json")).read_text()) for name in [*old.campaign_sources, old.run_id]]
    corrected = produce.ProduceState.from_dict(old.to_dict())
    proof = campaign_state._verified_banner_duplicate(data, chain, corrected)
    print("receipt", proof, flush=True)
    rarities = {e["name"]: e["rarity"] for e in json.loads((data/"master/cards.json").read_text())}
    assert proof and len(corrected.deck) == 26 and len(old.deck) == 27
    for label, st in (("corrected", corrected), ("control", old)):
        print(label, Counter(rarities[n] for n in st.deck), st.challenge_triggers, flush=True)
        started = perf_counter()
        result = final_visit.forecast(st, True, args.candidate_deals, seed=stored["seed"])
        print(label, result, round(perf_counter()-started, 2), flush=True)
        if label == "control":
            print("exact control", stored["ranked"] == result["ranked"])
            if args.candidate_deals == 32 and result["ranked"] != stored["ranked"]:
                raise ValueError("control no longer matches the archived pricing model")


if __name__ == "__main__":
    main()
