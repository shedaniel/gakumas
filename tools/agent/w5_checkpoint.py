#!/usr/bin/env python3
"""Recover the archived W5 Agitato shop context and price its choices offline. Never sends input."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import produce as p
from gk.agent.scene import View, norm
from gk.config import CONFIG
from gk.exam import produce_master, produce_pick, resolve

IDOL = "葛城リーリヤ【Agitato】"
SEGMENTS = ("101537", "102424", "104807", "105104", "105918", "110428")
STAT_READ = "20261212-101537-offers/1797073504183.json"
SHOP = "20261212-110428-prestop.json"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def scene(path):
    return View.parse(read(path)["payload"])


def shop_key(v: View):
    """Use only observed controls, tile readings, and their directly aligned price tags."""
    info = p.inspect_produce_screen(v)
    cs, hud = p.parse_consult_screen(v), p.parse_week_status(v)
    require(info.kind == "consult" and not info.danger.dangerous and info.danger.in_consult_shop
            and not v.dialog and not cs.selected_name and not cs.is_tokubetsu_shido
            and cs.exit_el and cs.confirm_el and cs.confirm_el.state == "dim"
            and cs.upgrade_el and cs.delete_el, "expected an idle, unselected 相談 shop")
    offers = []
    for tile in v.all("tile"):
        if tile.tile_class not in ("card", "drink") or not tile.text:
            continue
        x, y, w, h = tile.box
        prices = [e for e in v.all("button") if x <= e.centre[0] <= x + w
                  and y+h <= e.centre[1] < y+1.5*h and re.fullmatch(r"P?\d+", norm(e.text))]
        require(len(prices) == 1, "missing or ambiguous price for " + tile.text)
        raw = norm(prices[0].text).removeprefix("P")
        # The two verified sale tags in the archived images have the original amount struck through.
        require(len(raw) <= 3 or raw in ("10070", "5035"), "unexpected joined price")
        amount = {"10070": 70, "5035": 35}.get(raw, int(raw))
        name = resolve.canonical(tile.tile_class, tile.text)
        if tile.tile_class == "card" and any(x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h
                                              for b in v.all("badge")):
            name = name.rstrip("+") + "+"
        offers.append((tile.centre[1], tile.centre[0], tile.tile_class, name, amount))
    cards = [(n, cost) for _, _, k, n, cost in sorted(offers, key=lambda o: o[1]) if k == "card"]
    drinks = [(n, cost) for _, _, k, n, cost in sorted(offers, key=lambda o: o[1]) if k == "drink"]
    require(len(cards) == len(drinks) == 4, "incomplete shop grid")
    return {"hp": hud.stamina, "max_hp": hud.max_stamina, "points": cs.p_points,
            "cards": cards, "drinks": drinks, "upgrade": cs.upgrade_cost, "delete": cs.delete_cost}


def recover(data: Path, verify: Path | None = None):
    """Only this linked archive is eligible. A new session or another idol cannot substitute."""
    archive = data / "produce"
    files = [archive / "runs" / f"20261212-{stamp}-初-legend-葛城リーリヤ_Agitato_.json" for stamp in SEGMENTS]
    logs = [read(f) for f in files]
    for i, (file, log) in enumerate(zip(files, logs)):
        require(log["run_id"] == file.stem and log["idol"] == IDOL and log["plan"] == "センス"
                and log["scenario"] == "初" and log["difficulty"] == "legend" and not log["dry_run"]
                and log["status"] in ("failed", "stopped", "guard_blocked"), "run identity mismatch")
        if i:
            previous = logs[i-1]
            first = log["history"][0]
            require(previous["updated_at"] <= log["started_at"] and previous["week"] == first["week"],
                    "non-contiguous run history")
            if i == 1:
                require(previous["history"][-1]["recommendation"]["kind"] == "class"
                        and first["recommendation"]["kind"] == "confirm_selected", "unlinked class")
            elif i == 2:
                require(first["screen"] == previous["history"][-1]["screen"] == "lesson_or_exam"
                        and log["last_battle_spec"]["turn_type"] == previous["last_battle_spec"]["turn_type"],
                        "unlinked lesson")
            else:
                require(first.get("resume_lesson") == previous["run_id"], "missing resume link")
    saved = logs[-1]
    state = p.ProduceState.from_dict(saved)
    require(state.week == 5 and state.status == "stopped" and not state.post_produce,
            "expected the stopped W5 segment")
    schedule = [e for e in saved["history"] if e["screen"] == "week_schedule"]
    require([e["recommendation"]["kind"] for e in schedule[-2:]] == ["consult", "confirm_selected"]
            and schedule[-2]["planned_tap"]["label"] == "相談", "not the confirmed shop")
    reviews = archive / "reviews"
    shop = shop_key(scene(reviews / SHOP))
    require(shop == shop_key(scene(reviews / "20261212-110428-held.json")), "shop changed before shutdown")
    require((shop["hp"], shop["max_hp"], shop["points"]) == (state.stamina, state.max_stamina, state.p_points),
            "saved stamina or points disagree")
    if verify:
        require(shop == shop_key(scene(verify)), "new shop does not match the archived one")
    pre = scene(reviews / STAT_READ)
    stats = p.parse_week_status(pre)
    require(saved["started_at"] <= pre.ts <= schedule[-2]["ts"] and stats.p_points == state.p_points
            and all(stats.stats.get(k) for k in state.stats), "invalid stat capture")
    original = dict(state.stats)
    # Keep the last read of each non-decreasing stat. The Vi animation was still running.
    for key in state.stats:
        state.stats[key] = max(state.stats[key], stats.stats[key])
    hits = 0
    school_weeks = set()
    for log in logs:
        for e in log["history"]:
            if not e.get("planned_tap"):
                continue
            rec = e.get("recommendation") or {}
            if e["screen"] == "week_schedule" and rec.get("kind") == "confirm_selected":
                if (produce_master.week_schedule(e["week"]) or {}).get("steps") == ["school"]:
                    school_weeks.add(e["week"])
            if (rec.get("action") == "confirm_card" and rec.get("pick")) or rec.get("acquired_card"):
                hits += 1
    require(len(state.deck) < 17 and not state.consult_delete_count and hits >= state.challenge_triggers["cards_acquired"],
            "cannot infer 17-card activation history")
    state.school_weeks = []
    state.challenge_triggers = {}
    for week in sorted(school_weeks):
        state.week = week
        state.note_school_week()
    state.week = saved["week"]
    for _ in range(hits):
        state.note_card_acquired()
    state.clear_consult_visit()
    require(state.lesson_limit_up() == 90 and state.drinks == ["初星水"], "inventory mismatch")
    return state, shop, {"sources": [f.stem for f in files], "recorded_stats": original,
                         "observed_stats": stats.stats, "stat_read": STAT_READ,
                         "uncertainty": "Tracked deck may include temporary 眠気. Re-read piles before relying on counts. "
                                        "Challenge counts are replay estimates from the saved controller events."}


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
    parser.add_argument("--deals", type=int, default=32)
    parser.add_argument("--out", type=Path, help="new offline review JSON, never overwrites")
    args = parser.parse_args()
    state, shop, evidence = recover(CONFIG.data, args.verify_scene)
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
