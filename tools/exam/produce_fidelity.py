"""Check the 12 December Agitato evidence against the current Rust grader and live picker, offline."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import random
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
DATA = Path(os.environ.get("GK_DATA") or ROOT / "data").resolve()
os.environ.setdefault("GK_DATA", str(DATA))

from produce_deck_review import ALIASES  # noqa: E402
from gk.agent.produce import ProduceState  # noqa: E402
from gk.exam import produce_master, produce_pick, sim  # noqa: E402
from gk.exam.stage import observed_turn_type  # noqa: E402


def one(pattern: str) -> Path:
    matches = list(DATA.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"Expected one {pattern} in {DATA}, got {len(matches)}")
    return matches[0]


def phases(stamp: int) -> list[tuple[list[dict], dict]]:
    """Resume traces can contain several battles. Split on result markers, ignoring the stale filename."""
    path = one(f"road/traces/*Agitato*{stamp}.jsonl")
    out, moves = [], []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if row.get("kind") != "final":
            moves.append(row)
            continue
        if not moves or moves[0]["turn"] != 1:
            raise ValueError(f"Incomplete battle in {path}")
        out.append((moves, row))
        moves = []
    if moves:
        raise ValueError(f"Missing last battle result in {path}")
    return out


def phase_check(moves: list[dict], end: dict) -> dict:
    """An adjacent-step discrepancy can be an OCR resync, input or engine error. It is not a replay."""
    changes = []
    for prev, cur in zip(moves, moves[1:]):
        before, after = prev["sim_after"]["score"], cur["sim_before"]["score"]
        if before != after:
            changes.append({"turn": cur["turn"], "after_play": prev["play"], "expected": before,
                            "next_mirror": after, "next_hud": cur["hud"]["score"]})
    return {"actions": len(moves), "status": end["result"], "mirror": end["mirror"],
            "ranking_score": end["score"] if end["rank"] else None,
            "ranking_minus_mirror": end["score"] - end["mirror"] if end["rank"] else None,
            "score_resyncs": len(changes), "largest_resync": max(
                changes, key=lambda x: abs(x["expected"] - x["next_mirror"]), default=None)}


def item_check(stage: dict, moves: list[dict], midterm_t: float) -> dict:
    """Exercise the recorded reward rule in isolation against both incomplete views of the deck."""
    post = json.loads(one("produce/runs/20261212-085909-*Agitato*.json").read_text())
    reward = next(x for x in post["history"] if x["ts"] > midterm_t
                  and (x.get("recommendation") or {}).get("item") == "ガラスはつみ（橙）")
    name = reward["recommendation"]["item"]
    item = json.loads((ROOT / "server/gk/exam/rules/items.json").read_text())[name]
    if item["rules"] not in stage["rules"]["items"] or reward["ts"] >= stage["saved"]:
        raise ValueError("Observed post-midterm reward not present in the final stage")
    cards = sim.load_cards()

    def probe(deck: list[str]) -> dict:
        rng = random.Random(0)
        state = sim.new_state([cards[n] for n in deck], [stage["mults"][stage["turns"][0]]],
                              stage["stamina"], rng, start=False)
        sim.add_stage(state, items=[item["rules"]])
        sim.begin(state, rng)
        return {"slots": len(deck), "rarities": Counter(cards[n].rarity for n in deck),
                "item_focus": state.focus, "removed": [state.cards[i].name for i in state.removed]}

    inferred = stage["deck"].copy()
    for move in moves:
        for raw in move["hand"]:
            card = ALIASES.get(raw, raw)
            if card not in inferred:
                inferred.append(card)
    return {"item": name, "reward_step": reward["step"], "item_description": item["source_text"],
            "stage_only": probe(stage["deck"]), "including_inferred_hands": probe(inferred),
            "basic_cards_seen_in_final_hands": sorted({n for x in moves for n in x["hand"] if "基本" in n})}


def exam_end_reward(run: dict, result: dict, stats: list[int]) -> dict:
    """Use the post-exam stat popup independently of the evaluation total. The Da OCR has an extra 3."""
    supports = json.loads(one("master/supports.json").read_text())["supports"]
    rental, = [s for s in supports if s["id"] == "s_card-3-0099"]
    event, = [x for x in run["guard_audit"] if x["ts"] > result["t"] and
              "ジュアル上昇+37" in x["screen_summary"] and "15枚以上" in x["screen_summary"]]
    text = event["screen_summary"]
    level, = [level for skill in rental["skills"] if skill["trigger"].startswith("end_audition-")
              for level in skill["levels"] if "15枚以上" in level["text"] and "ビジュアル上昇+37" in level["text"]]
    gain = level["effect"]["min"]
    if ("素敵なお仕事" not in run["items"] or len(run["deck"]) < 15
            or str(stats[2] + gain) not in text.split(" | ") or str(stats[0]) not in text.split(" | ")):
        raise ValueError("Missing corroboration of final rental support bonus")
    return {"support": rental["name"], "effect_level": level["card_level"], "vi_gain": gain,
            "observed_vi": stats[2] + gain, "time": event["ts"]}


def audit(grader: Path | None = None) -> dict:
    run = json.loads(one("produce/runs/20261212-092213-*Agitato*.json").read_text())
    stage = json.loads(one("produce/reviews/20261212-175135.stage.json").read_text())
    w4, w7 = phases(1797064890)
    mid, = phases(1797066028)
    w12, w14, w16, final = phases(1797067443)
    moves, result = final
    schedule = next(x for x in reversed(run["history"])
                    if x["screen"] == "week_schedule" and x["ts"] < moves[0]["t"])
    evaluations = {x["recommendation"]["score"] for x in run["history"]
                   if x["screen"] == "result" and x["ts"] > result["t"]
                   and (x.get("recommendation") or {}).get("score") is not None}
    if (evaluations != {run["final_score"]} or run["dry_run"] or stage["idol"] != run["idol"]
            or not schedule["ts"] < stage["saved"] <= moves[0]["t"]
            or stage["stage_key"] != "produce-final" or mid[1]["turn"] != 10 or result["turn"] != 12
            or stage["rivals_seen"][-1]["ours"] != result["score"]):
        raise ValueError("Inconsistent result, schedule or stage archive")
    for _, exam in [mid, final]:
        if exam["rank"] != 1 + sum(v > exam["score"] for v in exam["rivals"]):
            raise ValueError("Ranking disagrees with observed scores")

    stats = [schedule["stats"][k] for k in ("vo", "da", "vi")]
    end_reward = exam_end_reward(run, result, stats)
    # Post-exam reward precedes placement bonuses. Never feed it into the score multipliers.
    observed = dict(pre_final_stats=[*stats[:2], end_reward["observed_vi"]], midterm=mid[1], final_exam=result, evaluation=run["final_score"])
    audit_grade = subprocess.run(
        [str(grader.resolve())] if grader else [
            "cargo", "run", "-q", "--locked", "-j", "1", "-p", "gk-produce", "--example", "grade_observation",
        ],
        input=json.dumps(observed), stdout=subprocess.PIPE, text=True, cwd=ROOT, check=True,
    )
    grade = json.loads(audit_grade.stdout)
    grade["last_schedule_stats"] = stats
    grade["exam_end_reward"] = end_reward
    grade["observed_post_final_stats"] = None
    state = ProduceState(run_id="offline", idol=run["idol"], plan=run["plan"], deck=stage["deck"],
                         **{k: schedule[k] for k in ("week", "stamina", "max_stamina", "stats")})
    forecast = produce_pick.normalize_state_cfg(state.to_state_cfg())
    ex = produce_master.exam_spec("final", idol=run["idol"])
    if ex is None or not ex.curve:
        raise ValueError("Missing Legend final masterdata")
    measured = ex.score_mults(*stats)
    spec = run["last_battle_spec"]
    top = max(result["rivals"])
    corrected = list(stage["turns"])
    conflicts = []
    for row in moves:
        idx = row["turn"] - 1
        kind = observed_turn_type(corrected[idx], row["type"], row["mult"], stage["mults"])
        if kind and kind != row["type"]:
            conflicts.append(dict(turn=row["turn"], read=row["type"], percent=row["mult"], retained=kind))
        if kind:
            corrected[idx] = kind
    return {
        "grade": grade,
        "post_midterm": item_check(stage, moves, mid[1]["t"]),
        "phases": {key: phase_check(*battle) for key, battle in zip(
            ("W4", "W7", "midterm", "W12", "W14", "W16", "final"),
            (w4, w7, mid, w12, w14, w16, final), strict=True)},
        "final": {
            "picker_stats": forecast["stats"], "picker_mults": forecast["mults"],
            "master_at_last_schedule": measured, "archived_mults": stage["mults"],
            "picker_matches_archive": forecast["mults"] == measured == stage["mults"],
            "picker_turn_override": forecast.get("turns"), "master_weights": ex.weights,
            "archived_turns": Counter(stage["turns"]), "reconciled_turns": Counter(corrected),
            "turn_conflicts": conflicts,
            "picker_stamina": forecast["stamina"], "opening_hud_hp": moves[0]["hud"]["hp"],
            "opening_focus": moves[0]["statuses"]["集中"]["n"],
            "opening_boost_pct": moves[0]["statuses"]["パラメータ上昇量増加"]["pct"],
            "handoff_deck_size": len(spec["deck"]), "archived_deck_size": len(stage["deck"]),
            "resumed_challenge_counts": run["challenge_triggers"], "resumed_rival_mult": spec["rival_mult"],
            "estimated_rival_ceiling": max(r["max"] for r in spec["rivals"]), "observed_top_rival": top,
            "observed_rival_above_ceiling": top > max(r["max"] for r in spec["rivals"]),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--strict", action="store_true", help="fail on unresolved grade, picker or exam discrepancies")
    ap.add_argument("--grader", type=Path, help="use a prebuilt grade_observation executable")
    args = ap.parse_args()
    report = audit(args.grader)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.strict and (report["grade"]["observed_minus_estimate"] or not report["final"]["picker_matches_archive"]
                        or report["final"]["observed_rival_above_ceiling"]
                        or any(x["ranking_minus_mirror"] or x["score_resyncs"] for x in report["phases"].values())):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
