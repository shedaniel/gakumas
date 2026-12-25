"""Same-deck, same-turn replay of the December Agitato final across Dance shortfalls."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
from statistics import mean, stdev

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT, reconstruct

from gk.exam import _rust, produce_master, produce_pick
from gk.exam.stage import observed_turn_type

KEYS = ("vo", "da", "vi")


def lesson_gains(lesson, k, score):
    # Observed split hypothesis checked independently in agitato_ledger.py.
    raw = min(lesson.perfect_score + 90, score) if score >= lesson.clear_score else max(score//2, 10)
    third, remainder = divmod(max(0, raw - lesson.clear_score), 3)
    return [(third + (min(raw, lesson.clear_score) + remainder) * (t == k)) * factor // 1000
            for t, factor in zip(KEYS, (1180, 1289, 1180), strict=True)]


def scenarios(run, spec):
    """Stat swaps are fixed-total sensitivities. W16 lesson replacements use the inferred split and displayed growth."""
    stats = [run["stats"][k] for k in KEYS]
    deficit = spec.criteria["da"] - stats[1]
    assert stats == [1361, 928, 2422] and deficit == 432
    for shift in (0, 60, 245, 395, deficit - 1, deficit, 455):
        yield f"shift {shift}", [stats[0], stats[1] + shift, stats[2] - shift]

    idol = produce_master.idol_plan(run["idol"])
    normal = produce_master.lesson_spec(16, sp=False, family=idol.family)
    special = produce_master.lesson_spec(16, sp=True, family=idol.family)
    if normal.overflow_split != "equal_all_three" or special.overflow_split != normal.overflow_split:
        raise ValueError("Unexpected W16 overflow rule")
    print("W16 normal/SP clear, PERFECT before +90", [(ls.clear_score, ls.perfect_score)
                                                        for ls in [normal, special]])

    old = lesson_gains(special, "vi", 800)
    for score in (normal.clear_score, 645, normal.perfect_score + 90):
        new = lesson_gains(normal, "da", score)
        yield f"Da W16 {score}", [x - prev + now - lost for x, prev, now, lost
                                  in zip(stats, old, new, [0, 0, 30], strict=True)]


def week_replay(run, stage, spec, args, model, status):
    """Replay both W16 options. Preserve all other observed gains by subtracting estimated Vi gains."""
    import random
    import subprocess

    from gk.exam import compiler, sim

    cards = sim.load_cards()
    grader = ROOT / "target/debug/examples/grade_observation"
    if not grader.exists():
        raise FileNotFoundError("Build the grade_observation example first")
    lesson_deck = list(stage["deck"])
    lesson_deck.remove("バズワード")
    lesson_deck[lesson_deck.index("勢い任せ+")] = "勢い任せ"
    idol = produce_master.idol_plan(run["idol"])
    rivals = stage["rivals_seen"][-1]["rivals"]
    variants = {k: produce_master.lesson_spec(16, sp=(k == "vi"), family=idol.family)
                for k in ("vi", "da")}
    lib, mod = _rust.library(), _rust.load()

    def projected(k, score, loss=30):
        before = lesson_gains(variants["vi"], "vi", 800)
        after = lesson_gains(variants[k], k, score)
        return [run["stats"][t] - old + new - (loss if k == "da" and t == "vi" else 0)
                for t, old, new in zip(KEYS, before, after, strict=True)]

    def meets(stats):
        return all(n >= spec.criteria[k] for k, n in zip(KEYS, stats, strict=True))

    for loss in (0, 30):
        floor = next((n for n in range(395, 721) if meets(projected("da", n, loss))), None)
        print("Vi side gains lost", loss, "Da all criteria at", floor,
              "Da 645 stats", projected("da", 645, loss))
    for n in (395, 600, 645, 720, 800):
        opts = [dict(kind="lesson", stat=k, sp=(k == "vi"), expected_gain=min(n, ls.perfect_score+90),
                     stamina_cost=8 if k == "vi" else 7) for k, ls in variants.items()]
        rec = produce_pick.recommend_week_action(dict(status, lesson_limit_up=90), opts)
        print("same achievable score", n, [(r.stat, round(r.score)) for r in rec.ranked])

    def run_lesson(kind, seed, hp):
        rng = random.Random(seed)
        lesson = variants[kind]
        cap = lesson.perfect_score + 90
        s = sim.new_state([cards[n] for n in lesson_deck], [1.] * lesson.turns, hp, rng,
                          max_stamina=45, lib=cards, start=False, is_lesson=True,
                          clear_score=lesson.clear_score, perfect_score=cap)
        events = {row["turn"]: compiler.compile_text(row["text"])[0] for row in lesson.gimmicks}
        sim.add_stage(s, events, stage["rules"]["items"][:3], [kind]*lesson.turns)
        sim.begin(s, rng)
        assert s.focus == 5
        # For lessons the distilled playout returns its terminal raw score, including
        # any overflow on the finishing card. Only the stat conversion is capped.
        raw, _ = s._exam.playout(seed=seed, model=model)
        return round(raw)

    print("W16 paired draws per HP", args.week_deals)
    for hp, loss, carry in ((30, 30, True), (36, 30, True), (36, 0, False)):
        print("Vi side gains lost", loss, "hold other gains", carry)
        results = {}
        for kind, ls in variants.items():
            sample = []
            for i in range(args.week_deals):
                score = run_lesson(kind, args.seed + 15000 + i, hp)
                stats = projected(kind, score, loss) if carry else [
                    status["stats"][k]+gain for k, gain in zip(KEYS, lesson_gains(variants[kind], kind, score), strict=True)]
                mults = spec.score_mults(*stats)
                final = mod.produce_eval_deck(lib, json.dumps(dict(stage, mults=mults)), deals=1,
                                               seed0=args.seed+30000+i, workers=1, model=model)["scores"][0]
                observation = dict(pre_final_stats=[*stats[:2], stats[2]+37], midterm=dict(score=74393, rank=1),
                                   final_exam=dict(score=round(final), rank=1+sum(v >= final for v in rivals)),
                                   evaluation=run["final_score"])
                grade = json.loads(subprocess.check_output(
                    [grader], input=json.dumps(observation), text=True))["estimated_post_final"]["total"]
                sample.append((score, int(meets(stats)), final, grade))
            results[kind] = sample
            print("HP", hp, kind, "clear/perfect", sum(s[0]>=ls.clear_score for s in sample),
                  sum(s[0]>=ls.perfect_score+90 for s in sample), "mean lesson", round(mean(s[0] for s in sample)),
                  "criteria", sum(s[1] for s in sample), "mean final", round(mean(s[2] for s in sample)),
                  "mean eval", round(mean(s[3] for s in sample)), "SS/SSS", [sum(s[3]>=t for s in sample)
                  for t in (16000, 20000)], flush=True)
        for j in (2, 3):
            delta = [d[j] - v[j] for d, v in zip(results["da"], results["vi"], strict=True)]
            m, ci = mean(delta), 1.96*stdev(delta)/math.sqrt(len(delta))
            print("paired Da minus Vi", "final" if j==2 else "evaluation", round(m),
                  (round(m-ci), round(m+ci)))


def order_replay(stage, spec, args):
    """Compare fixed orders and hypothetical unseen schedules. Never overwrite a recorded turn."""
    import random
    from collections import Counter

    raw = produce_master.load_hajime_legend()
    plans = {}
    for card in raw["idols"].values():
        key = card["audition_difficulty_id"]
        profile = tuple(raw["exams"]["auditions"][key][kind]["battle_config_id"] for kind in ("midterm", "final"))
        plans.setdefault(card["character_id"], set()).add(profile)
        if card["id"] in {"i_card-kllj-3-000", "i_card-kllj-3-022", "i_card-fktn-1-000"}:
            print(card["full_name"], card["id"], "growth", card["growth_rate_permil"], "audition", key)
            for config in profile:
                row = raw["exams"]["battle_configs"][config]
                print(config, row["criteria"], row["weights"], row["turns"])
    print(raw["commit"], "cards, characters, profiles, mixed", len(raw["idols"]), len(plans),
          len(set.union(*plans.values())), sum(len(p) > 1 for p in plans.values()))
    recorded = stage["turns"]
    earlier = next((DATA / "road/traces").glob("*Agitato*1796990358.jsonl"))
    history = [json.loads(line) for line in earlier.read_text().splitlines()]
    end = next(i for i, r in enumerate(history) if r.get("kind") == "final" and r["turn"] == 12)
    start = max(i for i, r in enumerate(history[:end]) if r.get("kind") == "final") + 1
    seen = {r["turn"]: r["type"] for r in history[start:end] if r.get("type")}
    earlier_turns = [seen[i] for i in range(1, 13)]
    assert recorded[-3:] == earlier_turns[-3:] == ["vo", "da", "vi"]
    assert Counter(earlier_turns) == Counter(recorded)
    print("Earlier order", earlier_turns)
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    master = produce_master._rust_master()
    cap = stage["rivals_seen"][-1]["rivals"][0]

    def schedule(seed, lock_first):
        # A separate stream for the unknown prefix, shared across both stat lines.
        body = recorded[:-3].copy()
        if lock_first:
            body = body[1:]
        random.Random(f"final:{seed}").shuffle(body)
        return (recorded[:1] if lock_first else []) + body + recorded[-3:]

    def evaluate(mults, turns, seed, n):
        cfg = dict(stage, mults=mults, exam_kind="final", turn_count=spec.turns)
        if turns is None:
            cfg.pop("turns")  # use Rust exam_turns, with no explicit override
        else:
            cfg["turns"] = turns
        return mod.produce_eval_deck(lib, json.dumps(cfg), deals=n, seed0=seed, workers=1,
                                     model=model, master=master)["scores"]

    def summarize(values, base):
        delta = [v - b for v, b in zip(values, base, strict=True)]
        m = mean(delta)
        half = 1.96 * stdev(delta) / math.sqrt(len(delta))
        return (round(m), round(m-half), round(m+half))

    posted = {}
    for shift in (0, 432):
        mults = spec.score_mults(1361, 928+shift, 2422-shift)
        controls = {"emulator": None, "Dec12": recorded, "earlier": earlier_turns}
        by_order = {label: evaluate(mults, turns, args.seed, args.deals) for label, turns in controls.items()}
        for name, lock in [("Vi first", True), ("free first", False)]:
            by_order[name] = [evaluate(mults, schedule(seed, lock), seed, 1)[0]
                              for seed in range(args.seed, args.seed+args.deals)]
        for name, scores in by_order.items():
            print(shift, name, "mean", round(mean(scores)), "above rival", sum(v > cap for v in scores),
                  "vs emulator", summarize(scores, by_order["emulator"]),
                  "shift effect", summarize(scores, posted[name]) if shift else None, flush=True)
        print("free minus Vi first", summarize(by_order["free first"], by_order["Vi first"]))
        posted = by_order


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", action="store_true", help="compare final schedules only")
    parser.add_argument("--week-deals", type=int, default=128)
    parser.add_argument("--deals", type=int, default=256)
    parser.add_argument("--seed", type=int, default=12161000)
    args = parser.parse_args()
    if min(args.deals, args.week_deals) < 2:
        parser.error("need at least two deals")
    run = json.loads(next((DATA / "produce/runs").glob("20261212-092213-*Agitato*.json")).read_text())
    stage = json.loads((DATA / "produce/reviews/20261212-175135.stage.json").read_text())
    trace = next((DATA / "road/traces").glob("*Agitato*1797067443.jsonl"))
    with contextlib.redirect_stdout(io.StringIO()):
        stage["deck"] = reconstruct(trace, stage)
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    moves = [r for r in rows if r["t"] > stage["saved"] and r.get("play")]
    for row in moves:
        i = row["turn"] - 1
        stage["turns"][i] = observed_turn_type(stage["turns"][i], row["type"], row["mult"], stage["mults"])
    assert stage["turns"] == "vi vi vi vo da vo da vi da vo da vi".split()
    assert len(stage["deck"]) == 25 and moves[0]["statuses"]["集中"]["n"] == 13
    assert moves[0]["statuses"]["パラメータ上昇量増加"]["pct"] == 15
    items = stage["rules"]["items"]
    if len(items) != 5 or any(group[0]["do"] != "unknown" for group in items[-2:]):
        raise ValueError("Expected the two missing Challenge passives in this capture")
    effects = produce_pick.challenge_triggers(
        ["はつぼし手鏡（紫）", "初星名刺ケース（橙）"], {"school_end": 3, "every3": 5})["exam_effects"]
    items[-2:] = [[{"do": "stage_start", "then": effects}]]
    spec = produce_master.exam_spec("final", idol=run["idol"])
    print("criteria", spec.criteria, "deals", args.deals, "seed", args.seed, "turns", stage["turns"])
    if args.orders:
        return order_replay(stage, spec, args)
    print("Recorded W14 and W16 choices (day, recorded week, stats, detected alternatives)")
    for day, step in ((14, 43), (16, 82)):
        ev = run["history"][step-1]
        print(day, ev["week"], ev["stats"], [(r["stat"], r["sp"], r["score"])
              for r in ev["recommendation"]["ranked"] if r["kind"] == "lesson"])
    ev = run["history"][81]
    status = {k: ev[k] for k in ("week", "stats", "stamina", "max_stamina", "p_points")}
    status.update(idol=run["idol"], difficulty="legend", total_weeks=18, midterm_week=10,
                  stat_weights=run["stat_weights"])
    for cap, sp, growth in ((0, False, False), (60, False, False), (90, False, False),
                            (90, True, False), (90, True, True)):
        choices = [dict(kind="lesson", stat=k, sp=sp and k == "vi",
                        stamina_cost=8 if sp and k=="vi" else 7) for k in KEYS]
        if growth:
            status.update(growth_pct=dict(vo=18, da=28.9, vi=18))
        rec = produce_pick.recommend_week_action(dict(status, lesson_limit_up=cap), choices)
        print("W16 recommendation, cap", cap, "Vi SP", sp, "growth", growth,
              [(r.stat, round(r.score, 1)) for r in rec.ranked])

    lib, mod = _rust.library(), _rust.load()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    top = stage["rivals_seen"][-1]["rivals"][0]
    print("score comparisons: stats, multipliers, mean, paired change [95% CI], first over", top)
    for label, stats in scenarios(run, spec):
        mults = spec.score_mults(*stats)
        if label == "shift 0":
            assert mults == stage["mults"]
        scores = mod.produce_eval_deck(
            lib, json.dumps(dict(stage, mults=mults)), deals=args.deals, seed0=args.seed,
            workers=1, model=model)["scores"]
        if label == "shift 0":
            baseline = scores
        paired = [v - b for v, b in zip(scores, baseline, strict=True)]
        delta, half = mean(paired), 1.96 * stdev(paired) / math.sqrt(args.deals)
        print(label, stats, [mults[k] for k in KEYS], round(mean(scores)), round(delta),
              (round(delta - half), round(delta + half)), sum(v > top for v in scores), flush=True)

    week_replay(run, stage, spec, args, model, status)


if __name__ == "__main__":
    main()
