"""Sequential multi-buy W17 shop P-point spend optimization using gk_py.produce_terminal."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import time

from gk.exam import _rust, rulelang


def extract_initial_shelf(choices: list[dict]) -> tuple[list[tuple[str, int]], list[tuple[str, int]], int | None, int | None]:
    cards: list[tuple[str, int]] = []
    drinks_seen: set[tuple[str, int]] = set()
    drinks: list[tuple[str, int]] = []
    upgrade_price: int | None = None
    delete_price: int | None = None
    for ch in choices:
        kind = ch["kind"]
        if kind == "card":
            cards.append((ch["name"], int(ch["price"])))
        elif kind == "drink":
            pair = (ch["name"], int(ch["price"]))
            if pair not in drinks_seen:
                drinks_seen.add(pair)
                drinks.append(pair)
        elif kind == "upgrade" and upgrade_price is None:
            upgrade_price = int(ch["price"])
        elif kind == "delete" and delete_price is None:
            delete_price = int(ch["price"])
    return cards, drinks, upgrade_price, delete_price


def build_choices(
    p_points: int,
    deck: list[str],
    drinks: list[str],
    custom_slots: dict[str, list[int]],
    avail_cards: list[tuple[str, int]],
    avail_drinks: list[tuple[str, int]],
    upgrade_price: int | None,
    delete_price: int | None,
    used_upgrade: bool,
    used_delete: bool,
    card_db: dict,
) -> list[dict]:
    choices: list[dict] = [{"kind": "save"}]
    for name, price in avail_cards:
        if price <= p_points:
            choices.append({"kind": "card", "name": name, "price": price})

    for name, price in avail_drinks:
        if price > p_points:
            continue
        if len(drinks) >= 3:
            for slot in range(len(drinks)):
                choices.append({"kind": "drink", "name": name, "index": slot, "price": price})
        else:
            choices.append({"kind": "drink", "name": name, "price": price})

    custom_names = {deck[int(idx)] for idx in custom_slots if int(idx) < len(deck)}
    if not used_upgrade and upgrade_price is not None and upgrade_price <= p_points:
        for name in dict.fromkeys(deck):
            if name in custom_names and deck.count(name) > 1:
                continue
            if name.endswith("+") or (name + "+") not in card_db:
                continue
            choices.append({"kind": "upgrade", "index": deck.index(name), "price": upgrade_price})

    if not used_delete and delete_price is not None and delete_price <= p_points and len(deck) > 6:
        for name in dict.fromkeys(deck):
            if name in custom_names and deck.count(name) > 1:
                continue
            choices.append({"kind": "delete", "index": deck.index(name), "price": delete_price})

    return choices


def describe_choice(choice: dict, deck: list[str], drinks: list[str]) -> str:
    kind = choice["kind"]
    if kind == "save":
        return "Save (exit shop)"
    if kind == "card":
        return f"Buy card {choice['name']} ({choice['price']}P)"
    if kind == "drink":
        idx = choice.get("index")
        if idx is not None and 0 <= idx < len(drinks):
            return f"Buy drink {choice['name']} replacing {drinks[idx]}[{idx}] ({choice['price']}P)"
        return f"Buy drink {choice['name']} ({choice['price']}P)"
    if kind == "upgrade":
        idx = choice["index"]
        return f"Upgrade {deck[idx]}[{idx}] -> {deck[idx]}+ ({choice['price']}P)"
    if kind == "delete":
        idx = choice["index"]
        return f"Delete {deck[idx]}[{idx}] ({choice['price']}P)"
    return json.dumps(choice, ensure_ascii=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "tmp/wave4-baseline/w17_shop.json",
    )
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--no-race-choices", action="store_true")
    parser.add_argument("--no-reuse-step1", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    if "GK_PY_SO" not in os.environ:
        default_so = Path(__file__).resolve().parents[2] / "target/release/libgk_py.so"
        if default_so.is_file():
            os.environ["GK_PY_SO"] = str(default_so)

    base = json.loads(args.baseline.read_text())
    mod = _rust.load()
    model = mod.PyDistillModel.load(base["model"])
    card_db = rulelang.card_db()

    req = deepcopy(base["request"])
    setup_json = json.dumps(base["setup"], ensure_ascii=False)
    avail_cards, avail_drinks, upgrade_price, delete_price = extract_initial_shelf(req["choices"])
    used_upgrade = False
    used_delete = False
    race_choices = not args.no_race_choices

    steps: list[dict] = []
    step = 0
    while True:
        step += 1
        choices = build_choices(
            p_points=req["p_points"],
            deck=req["deck"],
            drinks=req["drinks"],
            custom_slots=req["custom_slots"],
            avail_cards=avail_cards,
            avail_drinks=avail_drinks,
            upgrade_price=upgrade_price,
            delete_price=delete_price,
            used_upgrade=used_upgrade,
            used_delete=used_delete,
            card_db=card_db,
        )
        if len(choices) <= 1:
            steps.append(
                dict(
                    step=step,
                    p_points_before=req["p_points"],
                    p_points_after=req["p_points"],
                    action="Save (no affordable choices remaining)",
                    choice={"kind": "save"},
                    num_choices=1,
                    save_mean=None,
                    best_mean=None,
                    delta_vs_save=0.0,
                    passes=None,
                    elapsed_s=0.0,
                )
            )
            break

        t0 = time.perf_counter()
        if step == 1 and not args.no_reuse_step1 and choices == base["request"]["choices"]:
            ranked = base["ranked"]
            best_idx = int(base["best_index"])
            reused = True
        else:
            step_req = deepcopy(req)
            step_req["choices"] = choices
            step_req["workers"] = args.workers
            if race_choices:
                step_req["race_choices"] = True
            res = mod.produce_terminal(
                base["master"],
                base["rules"],
                json.dumps(step_req, ensure_ascii=False),
                setup_json,
                model,
            )
            ranked = res["ranked"]
            best_idx = int(res["best_index"])
            reused = False
        dt = time.perf_counter() - t0

        by_idx = {int(r["index"]): r for r in ranked}
        save_row = by_idx[0]
        best_row = by_idx[best_idx]
        best_choice = choices[best_idx]
        price = int(best_choice.get("price", 0))
        label = describe_choice(best_choice, req["deck"], req["drinks"])
        delta = float(best_row["mean_grade"]) - float(save_row["mean_grade"])

        top5 = []
        for r in ranked[:5]:
            ci = int(r["index"])
            top5.append(
                dict(
                    index=ci,
                    label=describe_choice(choices[ci], req["deck"], req["drinks"]),
                    choice=choices[ci],
                    mean_grade=round(float(r["mean_grade"]), 2),
                    delta_vs_save=round(float(r["mean_grade"]) - float(save_row["mean_grade"]), 2),
                    passes=int(r["passes"]),
                    seeds_evaluated=int(r.get("seeds_evaluated", len(r["grades"]))),
                )
            )

        entry = dict(
            step=step,
            p_points_before=req["p_points"],
            p_points_after=req["p_points"] - price,
            action=label,
            choice=best_choice,
            num_choices=len(choices),
            save_mean=round(float(save_row["mean_grade"]), 2),
            best_mean=round(float(best_row["mean_grade"]), 2),
            delta_vs_save=round(delta, 2),
            passes=int(best_row["passes"]),
            seeds_total=len(req["seeds"]),
            seeds_evaluated=sum(int(r.get("seeds_evaluated", len(r["grades"]))) for r in ranked),
            reused_baseline=reused,
            elapsed_s=round(dt, 2),
            top5=top5,
        )
        steps.append(entry)
        print(
            f"Step {step}: P={req['p_points']} -> {req['p_points'] - price} | {label} | "
            f"mean={entry['best_mean']:.2f} vs save={entry['save_mean']:.2f} "
            f"(+{entry['delta_vs_save']:.2f}, {entry['passes']}/{entry['seeds_total']} pass, "
            f"{entry['num_choices']} opts, {dt:.1f}s{' reused' if reused else ''})",
            flush=True,
        )

        if best_idx == 0 or delta <= 0.0:
            break

        # Apply the chosen action cleanly before evaluating the next purchase.
        req["p_points"] -= price
        kind = best_choice["kind"]
        if kind == "card":
            req["deck"].append(best_choice["name"])
            avail_cards.remove((best_choice["name"], price))
            req["triggers"]["cards_acquired"] = int(req["triggers"].get("cards_acquired", 0)) + 1
        elif kind == "drink":
            slot = best_choice.get("index")
            if slot is None:
                req["drinks"].append(best_choice["name"])
            else:
                req["drinks"][int(slot)] = best_choice["name"]
            avail_drinks.remove((best_choice["name"], price))
        elif kind == "upgrade":
            idx = int(best_choice["index"])
            req["deck"][idx] = req["deck"][idx] + "+"
            req["upgrade_count"] = int(req.get("upgrade_count", 0)) + 1
            used_upgrade = True
        elif kind == "delete":
            idx = int(best_choice["index"])
            del req["deck"][idx]
            new_custom = {}
            for k, v in req["custom_slots"].items():
                ki = int(k)
                if ki < idx:
                    new_custom[str(ki)] = v
                elif ki > idx:
                    new_custom[str(ki - 1)] = v
            req["custom_slots"] = new_custom
            req["delete_count"] = int(req.get("delete_count", 0)) + 1
            used_delete = True

    out_obj = dict(
        baseline=str(args.baseline),
        initial_p_points=base["request"]["p_points"],
        final_p_points=req["p_points"],
        initial_save_mean=steps[0]["save_mean"],
        final_deck=req["deck"],
        final_drinks=req["drinks"],
        steps=steps,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
