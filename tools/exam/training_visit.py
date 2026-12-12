"""Export the saved W17 stage to training_replay. No controller or game access."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent.produce import ProduceState
from gk.config import CONFIG
from gk.exam import customs, produce_pick


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=32)
    parser.add_argument("--seed", type=int, default=5000)
    parser.add_argument("--focus", type=int, default=11)
    parser.add_argument("--after-add", action="store_true",
                        help="use the settled 200 P picker and restrict offers to that copy")
    parser.add_argument("--single", action="store_true", help="limit each copy to one edit")
    parser.add_argument("--screen", type=Path, help="earlier training_replay output for a held-out comparison")
    parser.add_argument("--rows", type=int, nargs="+", help="zero-based screened ranks, reference first")
    args = parser.parse_args()
    if bool(args.screen) != bool(args.rows):
        parser.error("supply --screen and --rows together")
    path, = (CONFIG.data / "produce/runs").glob("20261212-171938-*Agitato*.json")
    state = ProduceState.from_dict(json.loads(path.read_text()))
    if (state.p_points != 270 or len(state.deck) != 26 or state.custom_cards
            or state.deck[11:13] != ["楽観的+"] * 2 or args.focus not in (11, 12)):
        raise ValueError("expected unedited W17 Agitato 26-card snapshot")
    stage = produce_pick.normalize_state_cfg(state.to_state_cfg())
    stage.pop("forecast", None)
    rules = stage.pop("rules")
    for key in ("events", "items", "custom"):
        stage[key] = rules[key]
    catalog = customs.master_customs()
    menus = []
    for index, name in enumerate(stage["deck"]):
        entry = catalog.get(name, {})
        if entry.get("options") and entry["upgrade"] == 1:
            prices = [o["points"] for o in entry["options"]]
            menus.append(dict(index=index, name=name, picks=[0] * len(prices), prices=prices,
                              remaining=1 if args.single else entry["max"]))
    request = dict(menus=menus, budget=state.p_points, cards_left=2, focus=args.focus)
    if args.after_add:
        # Reconstruct the successful first edit visible in 20261212-w17post.jpg.
        # Other card slots are deliberately excluded until their menus are known.
        request.update(budget=200, cards_left=1, menus=[
            dict(index=args.focus, name="楽観的+", picks=[0, 0, 1],
                 prices=[[40, 40], [40, 40], []], remaining=1 if args.single else 2)
        ])
    if args.screen:
        screen = json.loads(args.screen.read_text())
        prev = screen["options"]
        if max(prev["seed0"], args.seed) < min(prev["seed0"] + prev["deals"], args.seed + args.deals):
            parser.error("held-out seeds overlap the screening sample")
        shortlist = [screen["ranked"][i]["edits"] for i in args.rows]
        request.update(shortlist=shortlist, reference=shortlist[0])
    challenge = stage.pop("challenge_items")
    json.dump(dict(stage=stage, challenge_items=challenge, request=request,
                   options=dict(seed0=args.seed, deals=args.deals, workers=1)), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
