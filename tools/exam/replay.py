#!/usr/bin/env python3
"""Replay a whole road battle in the engine from turn 1, free-running, and compare with the HUD per turn.

    server/.venv/bin/python tools/exam/replay.py --trace '氷渡香名江-19-*' [--drop-event 15 --drop-event 17]
        [--skip T:card[=other] ...] [--sync-status] [--think SECONDS]

Unlike fidelity.py (which re-syncs the mirror to every HUD read, so it checks one step at a time), this
keeps the engine's own 体力 / 元気 / score / statuses from the start and only takes the hand from the
trace (the draws are luck) and the card that really left the hand. So it shows where the engine's
battle drifts from the game's and by how much, turn by turn. `--drop-event` removes an event turn from
the stage config (a schedule misread), `--skip T:card` marks a play that did not land and `--skip T:card=other` one
whose tap played another card (fidelity.py notes those), `--sync-status` re-syncs 集中 / 好調 / 絶好調 to each turn's status list (score stays free); `--think S`
runs the search for S seconds at each decision of the replayed battle and prints its ranking, flagging a
real play the engine rates below its best (what a decision was worth under the current rules).
GK_DATA picks the data directory.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fidelity import STATUS, Mirror, played, read_value, status_value  # noqa: E402
from gk.exam import search, sim  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402


def run(rows: list[dict], config: dict, skips: dict[tuple[int, str], str], sync_status: bool,
        think: float = 0.0) -> list[dict]:
    m = Mirror(config, 0)
    s = m.s
    s.stamina = s.max_stamina = int(config.get("stamina") or 30)
    m.observe_turn(rows[0], 1)
    sim.begin(s, m.rng)
    s.deck += s.hand
    s.hand = []
    out = []
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        while row["turn"] > s.turn:
            m.observe_turn(row, s.turn + 1)
            m.end_turn()
        st = row.get("statuses")
        if st is not None and (i == 0 or rows[i - 1]["turn"] != row["turn"]):
            game = {n: read_value(st[n], w) if n in st else 0 for n, (k, w) in STATUS.items()}
            eng = {n: status_value(s, k) for n, (k, w) in STATUS.items()}
            out.append(dict(turn=row["turn"], at="start", hud=row["hud"].get("score"), engine=s.score,
                            status={n: (eng[n], game[n]) for n in STATUS if eng[n] or game[n]}))
            if sync_status:
                for n, attr in (("集中", "focus"), ("好調", "good"), ("絶好調", "perfect")):
                    if game.get(n) is not None:
                        setattr(s, attr, game[n])
        m.observe_turn(row)
        hand = m.sync_hand(row["hand"])
        s.turn_over = s.done = False
        s.plays_left = max(1, s.plays_left)
        p = played(row, nxt)
        if p is not None and (row["turn"], p) in skips:
            p = skips[(row["turn"], p)]
            if p and p not in [s.cards[x].name for x in hand]:
                hand = m.sync_hand(row["hand"] + [p])
        if not p:
            continue
        act = sim.REST if p == "SKIP" else next(
            (x for x in hand if s.cards[x].name == p or s.cards[x].name.startswith(p)), None)
        if act is None:
            continue
        if think and len(sim.legal_actions(s)) > 1:
            stats = search.evaluate(s.copy(), think, rng=random.Random(row["turn"] * 100 + i), workers=2)
            name = lambda x: "SKIP" if x == sim.REST else s.cards[x].name
            ranked = sorted(stats.items(), key=lambda kv: -kv[1][0])
            real = next((v[0] for x, v in stats.items() if x == act or name(x) == p), None)
            out.append(dict(at="search", best=name(ranked[0][0]), best_mean=ranked[0][1][0], real=real,
                            ranked=[(name(x), round(v[0])) for x, v in ranked[:4]]))
        before = s.score
        ok = act == sim.REST or sim.playable(s, act)
        s.forced = tuple(None if c == "なし" else c for _, c in row.get("choices") or ())  # the popup's answers
        sim.apply(s, act, m.rng)
        s.forced = ()
        out.append(dict(turn=row["turn"], at="play", card=p, ok=ok, gain=s.score - before, engine=s.score,
                        hud_next=nxt["hud"].get("score") if nxt else None))
        if nxt is not None and nxt["turn"] == row["turn"]:
            s.turn_over = False
    while not s.done and s.turn <= len(s.mults):
        before = s.score
        m.end_turn()
        out.append(dict(turn=s.turn - 1, at="end", gain=s.score - before, engine=s.score))
        if s.turn > len(s.mults):
            break
    out.append(dict(at="final", engine=s.score))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--trace", required=True, help="glob over trace file names (the first match)")
    ap.add_argument("--drop-event", type=int, action="append", default=[])
    ap.add_argument("--skip", action="append", default=[],
                    help="T:card, a play that did not land; T:card=other, the tap played another card")
    ap.add_argument("--sync-status", action="store_true")
    ap.add_argument("--reference", action="store_true",
                    help="use the stage's master data events (its `reference` block) instead of the read")
    ap.add_argument("--think", type=float, default=0.0,
                    help="seconds of search at each decision: the engine's best play and the real play's mean")
    a = ap.parse_args()
    data = Path(a.data)
    os.environ.setdefault("GK_DATA", str(data))
    path = sorted((data / "road" / "traces").glob(a.trace + ("" if a.trace.endswith(".jsonl") else ".jsonl")))[0]
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    cfg = json.loads((data / "road" / "stages" / f"{path.stem.rsplit('-', 1)[0]}.json").read_text())
    if a.reference:
        from gk.exam.master import with_reference

        cfg = with_reference(cfg)
    for t in a.drop_event:
        cfg["events"].pop(str(t), None)
    cfg.pop("rules", None)
    config = compile_stage(cfg)
    skips = {}
    for x in a.skip:
        t, card = x.split(":", 1)
        card, _, instead = card.partition("=")
        skips[(int(t), card)] = instead

    print(path.name)
    for r in run(rows, config, skips, a.sync_status, a.think):
        if r["at"] == "start":
            st = " ".join(f"{n}{e:g}" + ("" if e == g else f"(game {g})") for n, (e, g) in r["status"].items())
            print(f"T{r['turn']:>2} start  engine {r['engine']:>8}  HUD {r['hud'] if r['hud'] is not None else '-':>8}  {st}")
        elif r["at"] == "play":
            print(f"         {r['card']:<14} +{r['gain']:<7} → {r['engine']:>8}" + ("" if r["ok"] else "  (engine: not playable)"))
        elif r["at"] == "search":
            flag = "" if r["real"] is None or r["real"] >= r["best_mean"] - 1 else f"  ← real play {r['real']:.0f}"
            print(f"         search: {', '.join(f'{n}={v}' for n, v in r['ranked'])}{flag}")
        elif r["at"] == "end":
            print(f"T{r['turn']:>2} end    +{r['gain']} → {r['engine']}")
        else:
            print(f"final engine {r['engine']}")


if __name__ == "__main__":
    main()
