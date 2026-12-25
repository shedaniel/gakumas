"""Offline paired evaluation of archived Agitato menus. Never opens the game."""
import json
from math import sqrt
from pathlib import Path
from statistics import mean, stdev
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent.produce import ProduceState
from gk.config import CONFIG
from gk.exam import produce_pick as pick


def archive(stamp):
    path, = (CONFIG.data / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
    return json.loads(path.read_text())


def step(run, number):
    return next(h for h in run["history"] if h["step"] == number)


def menus():
    # Each shelf record saved one top target per service. Compare that shortlist
    # only, including the contemporaneous price estimate, never the later receipt.
    shop = archive("162741")
    for label, prior, number in [("W13a", archive("162346"), 4), ("W13b", shop, 8)]:
        h = step(shop, number)
        assert prior["p_points"] == h["p_points"] and prior["stats"] == h["stats"]
        yield label, ProduceState.from_dict(prior).to_state_cfg(), h, "shop"

    # Rebuild from W14 entry, offer_deck and the pre-choice HUD. Do not import
    # the later class reward, W16 stats or duplicated W15 confirmation.
    st = ProduceState.from_dict(archive("163243"))
    for stamp, number, drinks in [
        ("164107", 29, ["厳選初星マキアート", "パワフル漢方ドリンク"]),
        ("170708", 3, ["厳選初星マキアート", "アイスコーヒー"]),
    ]:
        h = step(archive(stamp), number)
        deck = list(h["offer_deck"])
        if h["week"] == 16:
            assert deck[-2:] == ["始まりの合図+"] * 2
            deck.pop()
        assert deck[:-1] == st.deck
        st.add_card(deck[-1])
        assert st.deck == deck
        st.week, st.stats, st.drinks = h["week"], h["stats"], drinks
        st.stamina, st.max_stamina = h["stamina"], h["max_stamina"]
        yield f"W{st.week}", st.to_state_cfg(), h, "reward"

    training = archive("171938")
    h = step(training, 1)
    assert h["p_points"] == training["p_points"] == 270 and not training["custom_cards"]
    yield "W17", ProduceState.from_dict(training).to_state_cfg(), h, "custom"


def compare_menu(cfg, h, kind, by_grade, seed):
    spec = dict(cfg, forecast=dict(cfg["forecast"], rank_by_evaluation=by_grade))
    opts = dict(seed0=seed, deals=32, workers=1, policy_path=CONFIG.data / "models/q_v2.npz")
    rec = h["recommendation"]
    if kind == "reward":
        names = [r["candidate"] for r in rec["ranked"]]
        rows = pick.rank_card_picks(spec, names, allow_skip=False, **opts)
        return {r.candidate: r for r in rows}
    if kind == "custom":
        variants = {r["candidate"]: {"effects": r["effects"]} for r in rec["options"]
                    if 0 < r["cost"] <= h["p_points"]}
        rows = pick.rank_customs(spec, rec["best"]["target"], variants, **opts)
        return {r.candidate or "hold": r for r in rows}

    actions = {}
    for option in rec["options"]:
        if not 0 < option["price"] <= h["p_points"]:
            continue
        service = option["kind"]
        rank = {"delete": pick.rank_deletions, "upgrade": pick.rank_upgrades,
                "buy_card": pick.rank_card_picks, "buy_drink": pick.rank_drink_picks}[service]
        for row in rank(spec, [option["target"]], **opts):
            key = f"{service}/{row.candidate}" if row.candidate else "hold"
            actions[key] = row
    if by_grade:
        assert len({r.mean_score - r.delta_vs_base for r in actions.values()}) == 1
    return actions


def main():
    # Repeated choices on independent 32-deal batches. Check each pair on
    # fresh matched draws, even when both rankers kept the same target.
    for j, (label, cfg, h, kind) in enumerate(menus()):
        changes, deltas = [], []
        for i in range(16):
            seed = 41300000 + 10000 * j + 100 * i
            choices = []
            for flag in (False, True):
                rows = compare_menu(cfg, h, kind, flag, seed)
                if flag:
                    assert all(r.produce_forecast["mean"] == r.mean_score for r in rows.values())
                choices.append(max(rows, key=lambda k: rows[k].delta_vs_base))
            a, b = choices
            check = compare_menu(cfg, h, kind, True, seed + 50)
            deltas.append(check[b].mean_score - check[a].mean_score)
            if a != b:
                changes.append((a, b))
        # t(15) for independent paired block differences, including unchanged choices.
        margin = 2.132 * stdev(deltas) / sqrt(len(deltas))
        print(label, h["p_points"], "P", len(changes), "of 16 changed", changes,
              "held-out mean ± 95%", round(mean(deltas), 1), round(margin, 1), flush=True)


if __name__ == "__main__":
    main()
