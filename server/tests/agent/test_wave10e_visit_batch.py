"""Wave 10E tests: visit-level terminal.shop cache, batched 特別指導 ranking, and ocr_norm consolidation."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from gk.agent import produce, terminal, upgrade_receipt
from gk.agent.actions import Failed
from gk.agent.produce import ProduceState
from gk.agent.scene import El, View


# ───────────────────────────── Task 1: visit-level terminal.shop cache ─────────────────────────────

def _make_shop_fixtures(card_pt=(0.20, 0.42), card_label="存在感", del_pt=(0.70, 0.75), up_pt=(0.25, 0.75),
                        card_price=50, up_price=100, del_price=100):
    cs = NS(
        upgrade_el=El("button", (up_pt[0] - 0.15, up_pt[1] - 0.03, 0.30, 0.06), f"強化 {up_price}", "secondary"),
        upgrade_cost=up_price,
        delete_el=El("button", (del_pt[0] - 0.15, del_pt[1] - 0.03, 0.30, 0.06), f"削除 {del_price}", "secondary"),
        delete_cost=del_price,
    )
    cards = [
        NS(name="存在感", price=card_price, el=El("tile", (card_pt[0] - 0.08, card_pt[1] - 0.05, 0.16, 0.10), card_label, "", False, "card")),
        NS(name="ハイタッチ", price=60, el=El("tile", (0.42, 0.37, 0.16, 0.10), "ハイタッチ", "", False, "card")),
    ]
    return cs, cards


def test_shop_visit_cache_reuses_report_across_cancel_retries_and_rebinds_coords():
    st = ProduceState(
        "visit-cache",
        week=13,
        p_points=250,
        deck=["ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "ひと呼吸+", "ハイタッチ+", "覚醒"],
        terminal_version=1,
    )
    cs1, cards1 = _make_shop_fixtures()
    eval_calls = []

    def fake_evaluate(state, choices, deals):
        eval_calls.append(list(choices))
        # Score hierarchy: delete ステップの基本 (15000) > upgrade 覚醒 (14800) > buy 存在感 (14500)
        # > save (14000) > everything else (13500).
        ranked = []
        for idx, ch in enumerate(choices):
            grade = 13500.0
            if ch["kind"] == "save":
                grade = 14000.0
            elif ch["kind"] == "delete" and state.deck[ch["index"]] == "ステップの基本":
                grade = 15000.0
            elif ch["kind"] == "upgrade" and state.deck[ch["index"]] == "覚醒":
                grade = 14800.0
            elif ch["kind"] == "card" and ch["name"] == "存在感":
                grade = 14500.0
            ranked.append({
                "index": idx,
                "mean_grade": grade,
                "delta_vs_base": grade - 14000.0,
                "win_rate_vs_base": 0.9 if grade > 14000.0 else 0.5,
                "paired_se_vs_base": 12.5,
                "seeds_evaluated": deals,
            })
        ranked.sort(key=lambda r: -r["mean_grade"])
        return {
            "best_index": ranked[0]["index"],
            "ranked": ranked,
            "choices": list(choices),
            "seeds": list(range(deals)),
            "horizon": 18,
            "plans": ["hold_plan_preserved"],
        }

    with patch.object(terminal, "evaluate", fake_evaluate):
        # Step 1: initial shop evaluation picks delete ステップの基本 (+1000).
        best1, rep1, opts1 = terminal.shop(st, cs1, cards1, [], 16, list)
        assert len(eval_calls) == 1
        assert best1[0]["kind"] == "delete" and best1[0]["target"] == "ステップの基本"
        assert best1[0]["delta_vs_base"] == 1000.0
        assert rep1["plans"] == ["hold_plan_preserved"]

        # Step 2: delete ステップの基本 cancelled (per-target skip) -> instant cache hit picks upgrade 覚醒 (+800).
        st.mark_consult_target_unavailable("delete", "ステップの基本")
        cs2, cards2 = _make_shop_fixtures(up_pt=(0.27, 0.76))
        best2, rep2, opts2 = terminal.shop(st, cs2, cards2, [], 16, list)
        assert len(eval_calls) == 1
        assert best2[0]["kind"] == "upgrade" and best2[0]["target"] == "覚醒"
        assert best2[0]["delta_vs_base"] == 800.0
        assert best2[0]["point"] == pytest.approx([0.27, 0.76])  # fresh-frame rebind
        assert rep2["plans"] == ["hold_plan_preserved"]
        assert len(rep2["choices"]) == len(opts2)

        # Step 3: upgrade cancelled (action-level skip) -> instant cache hit picks buy_card 存在感 (+500).
        st.consult_skip_actions.add("upgrade")
        cs3, cards3 = _make_shop_fixtures(card_pt=(0.21, 0.43), card_label="存在感")
        best3, rep3, opts3 = terminal.shop(st, cs3, cards3, [], 16, list)
        assert len(eval_calls) == 1
        assert best3[0]["kind"] == "buy_card" and best3[0]["target"] == "存在感"
        assert best3[0]["delta_vs_base"] == 500.0
        assert best3[0]["point"] == pytest.approx([0.21, 0.43])  # fresh-frame rebind
        assert all(o["kind"] != "upgrade" for o in opts3)
        assert rep3["choices"][rep3["best_index"]] == {"kind": "card", "name": "存在感", "price": 50}


def test_shop_visit_cache_invalidates_on_state_shelf_or_visit_clear():
    st = ProduceState(
        "visit-invalidate",
        week=13,
        p_points=250,
        deck=["ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "ひと呼吸+", "ハイタッチ+", "覚醒"],
        terminal_version=1,
    )
    cs, cards = _make_shop_fixtures()
    calls = 0

    def fake_evaluate(state, choices, deals):
        nonlocal calls
        calls += 1
        return {
            "best_index": 0,
            "ranked": [{"index": i, "mean_grade": 14000.0 - i} for i in range(len(choices))],
        }

    with patch.object(terminal, "evaluate", fake_evaluate):
        terminal.shop(st, cs, cards, [], 8, list)
        assert calls == 1

        # Same state + shelf -> hit.
        terminal.shop(st, cs, cards, [], 8, list)
        assert calls == 1

        # Balance change -> miss.
        st.p_points = 200
        terminal.shop(st, cs, cards, [], 8, list)
        assert calls == 2

        # Deck change -> miss.
        st.deck.append("ひと呼吸")
        terminal.shop(st, cs, cards, [], 8, list)
        assert calls == 3

        # Shelf card price change -> miss.
        cs_p, cards_p = _make_shop_fixtures(card_price=55)
        terminal.shop(st, cs_p, cards_p, [], 8, list)
        assert calls == 4

        # Service price change -> miss.
        cs_s, cards_s = _make_shop_fixtures(card_price=55, del_price=125)
        terminal.shop(st, cs_s, cards_s, [], 8, list)
        assert calls == 5

        # clear_consult_visit wipes cache -> miss even on identical state + shelf.
        st.clear_consult_visit()
        terminal.shop(st, cs_s, cards_s, [], 8, list)
        assert calls == 6


def test_shop_visit_cache_falls_back_when_eliminated_option_beats_remaining_survivors():
    st = ProduceState(
        "visit-elim",
        week=13,
        p_points=250,
        deck=["ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "ひと呼吸+", "ハイタッチ+", "覚醒"],
        terminal_version=1,
    )
    cs, cards = _make_shop_fixtures()
    calls = 0

    def fake_evaluate(state, choices, deals):
        nonlocal calls
        calls += 1
        ranked = []
        for idx, ch in enumerate(choices):
            if ch["kind"] == "save":
                ranked.append({"index": idx, "mean_grade": 14000.0, "seeds_evaluated": 16, "eliminated": False})
            elif ch["kind"] == "delete":
                ranked.append({"index": idx, "mean_grade": 15000.0, "seeds_evaluated": 16, "eliminated": False})
            elif ch["kind"] == "card" and ch["name"] == "存在感":
                # Eliminated in Stage 1 on call 1, but had higher grade than save!
                ranked.append({
                    "index": idx,
                    "mean_grade": 14400.0,
                    "seeds_evaluated": 6 if calls == 1 else 16,
                    "eliminated": calls == 1,
                })
            else:
                ranked.append({"index": idx, "mean_grade": 13500.0, "seeds_evaluated": 6, "eliminated": True})
        ranked.sort(key=lambda r: (r["eliminated"], -r["seeds_evaluated"], -r["mean_grade"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    with patch.object(terminal, "evaluate", fake_evaluate):
        best1, _, _ = terminal.shop(st, cs, cards, [], 16, list)
        assert calls == 1 and best1[0]["kind"] == "delete"

        # Cancelling all deletes leaves save (14000) vs eliminated 存在感 (14400) -> falls back to fresh evaluate.
        st.consult_skip_actions.add("delete")
        st.consult_skip_actions.add("upgrade")
        best2, _, _ = terminal.shop(st, cs, cards, [], 16, list)
        assert calls == 2 and best2[0]["kind"] == "buy_card" and best2[0]["target"] == "存在感"


def test_shop_visit_cache_falls_back_on_stage1_positive_delta_below_stage2_mean():
    st = ProduceState(
        "visit-elim-delta",
        week=13,
        p_points=250,
        deck=["ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "ひと呼吸+", "ハイタッチ+", "覚醒"],
        terminal_version=1,
    )
    cs, cards = _make_shop_fixtures()
    calls = 0

    def fake_evaluate(state, choices, deals):
        nonlocal calls
        calls += 1
        ranked = []
        for idx, ch in enumerate(choices):
            if ch["kind"] == "save":
                ranked.append({
                    "index": idx,
                    "mean_grade": 14000.0,
                    "delta_vs_base": 0.0,
                    "paired_se_vs_base": 0.0,
                    "seeds_evaluated": 16,
                    "eliminated": False,
                })
            elif ch["kind"] == "delete":
                ranked.append({
                    "index": idx,
                    "mean_grade": 15000.0,
                    "delta_vs_base": 1000.0,
                    "paired_se_vs_base": 80.0,
                    "seeds_evaluated": 16,
                    "eliminated": False,
                })
            elif ch["kind"] == "card" and ch["name"] == "存在感":
                # Stage-1 greedy eval has lower raw mean_grade than Stage-2 save (13700 < 14000)
                # yet positive paired delta_vs_base (+700 vs Stage-1 save) on call 1.
                ranked.append({
                    "index": idx,
                    "mean_grade": 13700.0 if calls == 1 else 14700.0,
                    "delta_vs_base": 700.0,
                    "paired_se_vs_base": 100.0,
                    "seeds_evaluated": 6 if calls == 1 else 16,
                    "eliminated": calls == 1,
                })
            else:
                ranked.append({
                    "index": idx,
                    "mean_grade": 12800.0,
                    "delta_vs_base": -200.0,
                    "paired_se_vs_base": 50.0,
                    "seeds_evaluated": 6,
                    "eliminated": True,
                })
        ranked.sort(key=lambda r: (r["eliminated"], -r["seeds_evaluated"], -r["mean_grade"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    with patch.object(terminal, "evaluate", fake_evaluate):
        best1, _, _ = terminal.shop(st, cs, cards, [], 16, list)
        assert calls == 1 and best1[0]["kind"] == "delete"

        st.consult_skip_actions.add("delete")
        st.consult_skip_actions.add("upgrade")
        best2, _, _ = terminal.shop(st, cs, cards, [], 16, list)
        assert calls == 2 and best2[0]["kind"] == "buy_card" and best2[0]["target"] == "存在感"


def test_terminal_scout_shop_visit_cache_and_changed_balance_guard():
    rust_calls = []

    def fake_produce_terminal(master_dir, rules_dir, request_json, setup_json, model):
        req = json.loads(request_json)
        rust_calls.append(req)
        choices = req["choices"]
        ranked = []
        for idx, ch in enumerate(choices):
            grade = 14000.0
            if ch["kind"] == "delete":
                grade = 15000.0
            elif ch["kind"] == "card" and ch["name"] == "存在感":
                grade = 14600.0
            ranked.append({
                "index": idx,
                "mean_grade": grade,
                "delta_vs_base": grade - 14000.0,
                "win_rate_vs_base": 0.8 if grade > 14000.0 else 0.5,
                "paired_se_vs_base": 10.0,
                "seeds_evaluated": len(req["seeds"]),
            })
        ranked.sort(key=lambda r: -r["mean_grade"])
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    async def fake_scout_live_scene(run, view, trial, deals, guard):
        drop = int(getattr(view, "drop_balance", 0) or 0)
        if drop:
            trial.p_points -= drop
        cs, cards = _make_shop_fixtures(card_pt=(view.card_x, 0.42), del_pt=(view.del_x, 0.75))
        best, rep, opts = terminal.shop(trial, cs, cards, [], deals, list)
        top = best[0]
        return {
            "screen": "consult",
            "recommendation": {"best": top, "options": opts, "shop_forecast": rep},
            "planned_tap": {"label": top["label"], "point": top["point"]},
        }

    st = ProduceState(
        "scout-shop-cache",
        week=13,
        p_points=250,
        deck=["ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "ひと呼吸+", "ハイタッチ+", "覚醒"],
        terminal_version=1,
        growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
    )
    guard = NS(classify=lambda v: NS(dangerous=False))

    async def step(text):
        pass

    async def fresh_same(want, what):
        v = NS(ts=time.time() + 1, card_x=0.20, del_x=0.71, drop_balance=False)
        assert want(v)
        return v

    drift_calls = 0

    async def fresh_changed_balance(want, what):
        nonlocal drift_calls
        drift_calls += 1
        v = NS(ts=time.time() + drift_calls, card_x=0.20, del_x=0.71, drop_balance=10 * drift_calls)
        assert want(v)
        return v

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=NS(produce_terminal=fake_produce_terminal)),
        patch.object(produce, "_scout_live_scene", fake_scout_live_scene),
    ):
        # Step 1: cold visit runs produce_terminal once and rebinds fresh target.
        run = NS(scene=fresh_same, step=step)
        v1 = NS(ts=1.0, card_x=0.20, del_x=0.70, drop_balance=False)
        fresh1, rep1 = asyncio.run(terminal.scout(run, v1, st, 8, guard))
        assert len(rust_calls) == 1
        assert rep1["recommendation"]["best"]["kind"] == "delete"
        assert rep1["planned_tap"]["point"][0] == pytest.approx(0.71)

        # Step 2: cancel delete -> Step 3 hits visit cache with ZERO additional produce_terminal calls!
        st.consult_skip_actions.add("delete")
        v3 = NS(ts=fresh1.ts + 1.0, card_x=0.21, del_x=0.71, drop_balance=False)
        out3, rep3 = asyncio.run(terminal.scout(run, v3, st, 8, guard))
        assert len(rust_calls) == 1
        assert out3 is v3
        assert rep3["recommendation"]["best"]["kind"] == "buy_card"
        assert rep3["recommendation"]["best"]["target"] == "存在感"
        assert rep3["planned_tap"]["point"][0] == pytest.approx(0.21)

        # Step 4: persistent balance drift past replan limit raises Failed without mutating st_bad!
        st_bad = ProduceState(
            "scout-shop-bad",
            week=13,
            p_points=250,
            deck=list(st.deck),
            terminal_version=1,
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        )
        run_bad = NS(scene=fresh_changed_balance, step=step)
        with pytest.raises(Failed):
            asyncio.run(terminal.scout(run_bad, v1, st_bad, 8, guard))
        assert st_bad.p_points == 250
        assert len(rust_calls) == 1 + 1 + terminal._INPUT_CHANGE_REPLAN_LIMIT


# ───────────────────────────── Task 2: batched 特別指導 ranking ─────────────────────────────

def _training_hub_view(*cards, balance=370, with_upgrade=True):
    els = [
        El("text", (0.52, 0.08, 0.35, 0.03), f"所持Pポイント {balance}"),
        El("button", (0.04, 0.02, 0.22, 0.09), "特別指導", "secondary"),
        El("text", (0.10, 0.30, 0.80, 0.02), "カスタマイズするスキルカードを1つ選んでください"),
        El("button", (0.32, 0.82, 0.36, 0.06), "カスタマイズ", "dim"),
        El("button", (0.78, 0.82, 0.22, 0.06), "×終了", "secondary"),
    ]
    if with_upgrade:
        els.append(El("button", (0.04, 0.82, 0.24, 0.06), "強化 100", "secondary"))
    for i, name in enumerate(cards):
        els.append(El("tile", (0.067 + 0.222 * (i % 4), 0.497 + 0.125 * (i // 4), 0.20, 0.1125), name, "", False, "card"))
    return View(els, ts=100.0)


@pytest.mark.parametrize("winner_mode", ["customize", "upgrade", "exit", "ignore_eliminated"])
def test_tokubetsu_shido_batches_all_cards_and_upgrades_in_one_evaluate_call(winner_mode):
    tiles = ["存在感+", "ひと呼吸+", "アドリブ+"]
    deck = [*tiles, "覚醒", "ステップの基本", "眠気"]
    st = ProduceState(
        "batch-training",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=9,
        p_points=370,
        deck=list(deck),
        terminal_version=1,
    )
    view = _training_hub_view(*tiles, balance=370, with_upgrade=True)
    eval_calls = []

    def fake_evaluate(state, choices, deals):
        eval_calls.append(list(choices))
        ranked = []
        for idx, ch in enumerate(choices):
            grade = 14000.0
            eliminated = False
            if ch["kind"] == "save":
                grade = 14000.0
            elif ch["kind"] == "training":
                card_name = state.deck[ch["index"]]
                if winner_mode == "customize" and card_name == "アドリブ+" and ch["picks"] == [1, 0, 0]:
                    grade = 14900.0
                elif winner_mode == "customize" and card_name == "ひと呼吸+":
                    grade = 14400.0
                elif winner_mode == "upgrade":
                    grade = 14300.0
                elif winner_mode == "exit":
                    grade = 13900.0
                elif winner_mode == "ignore_eliminated":
                    # Noisy Stage-1 eliminated option has higher grade than Stage-2 winner ひと呼吸+!
                    if card_name == "アドリブ+":
                        grade = 15200.0
                        eliminated = True
                    elif card_name == "ひと呼吸+" and ch["picks"] == [0, 1, 0]:
                        grade = 14500.0
                    else:
                        grade = 13950.0
            elif ch["kind"] == "upgrade":
                card_name = state.deck[ch["index"]]
                if winner_mode == "upgrade" and card_name == "覚醒":
                    grade = 15100.0
                elif winner_mode == "exit":
                    grade = 13800.0
                else:
                    grade = 14200.0
            ranked.append({
                "index": idx,
                "mean_grade": grade,
                "delta_vs_base": grade - 14000.0,
                "win_rate_vs_base": 0.9 if grade > 14000.0 else 0.5,
                "paired_se_vs_base": 15.0,
                "seeds_evaluated": 8 if eliminated else deals,
                "eliminated": eliminated,
            })
        ranked.sort(key=lambda r: (r["eliminated"], -r["seeds_evaluated"], -r["mean_grade"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked, "choices": list(choices)}

    with patch.object(terminal, "evaluate", fake_evaluate):
        report = produce.scout_scene(view, st, deals=128)

    # ONE single produce_terminal / evaluate call for the entire hub!
    assert len(eval_calls) == 1
    choices = eval_calls[0]
    assert choices[0] == {"kind": "save"}
    training_cards_seen = {deck[ch["index"]] for ch in choices if ch["kind"] == "training"}
    upgrade_cards_seen = {deck[ch["index"]] for ch in choices if ch["kind"] == "upgrade"}
    assert training_cards_seen == set(tiles)
    assert upgrade_cards_seen == {"覚醒", "ステップの基本"}

    audit = report["parsed"]["training"]
    assert audit["min_cost"] == 20
    assert "terminal" in audit
    best = report["recommendation"]["best"]
    if winner_mode == "customize":
        assert best["kind"] == "select_custom_card" and best["target"] == "アドリブ+"
        assert best["delta_vs_base"] == 900.0
        # POLICY[DESKTOP-05]: hub options keep at most one preferred variant per card + upgrade.
        custom_targets = [o["target"] for o in report["recommendation"]["options"] if o["kind"] == "customize"]
        assert len(custom_targets) == len(set(custom_targets))
    elif winner_mode == "upgrade":
        assert best["kind"] == "upgrade" and best["target"] == "覚醒"
        assert best["delta_vs_base"] == 1100.0
        assert report["planned_tap"]["label"] == "強化 100"
    elif winner_mode == "exit":
        assert best["kind"] == "exit" and best["reason"] == "no positive training gain"
        assert report["planned_tap"]["label"] == "×終了"
    elif winner_mode == "ignore_eliminated":
        assert best["kind"] == "select_custom_card" and best["target"] == "ひと呼吸+"
        assert best["delta_vs_base"] == 500.0


# ───────────────────────────── Task 3: ocr_norm consolidation ─────────────────────────────

def test_consolidated_ocr_norm_helpers():
    # terminal._norm_tap_label folds coin glyphs, P prefixes, and dash variants.
    assert terminal._norm_tap_label("削除 ©100") == terminal._norm_tap_label("削除 100")
    assert terminal._norm_tap_label("削除 ☃100") == terminal._norm_tap_label("削除 P 100")
    assert terminal._norm_tap_label("強化 ℗100") == terminal._norm_tap_label("強化 ? 100")
    assert terminal._norm_tap_label("ハイ一タッチ") == terminal._norm_tap_label("ハイ—タッチ")

    # upgrade_receipt._preview_prices reads coin-prefixed and split coin+digit pills via ocr_norm.
    confirm_el = El("button", (0.50, 0.80, 0.30, 0.06), "強化", "primary")
    for text in ("P 100", "℗100", "©100", "☃100", "？ 100", "¥100"):
        v = View([confirm_el, El("button", (0.55, 0.86, 0.20, 0.04), text, "secondary")], 1.0)
        assert upgrade_receipt._preview_prices(v, confirm_el) == [100]
    v_split = View([
        confirm_el,
        El("button", (0.55, 0.86, 0.05, 0.04), "☃", "dim"),
        El("text", (0.61, 0.86, 0.10, 0.04), "100"),
    ], 1.0)
    assert upgrade_receipt._preview_prices(v_split, confirm_el) == [100]
    v_neg = View([confirm_el, El("button", (0.05, 0.02, 0.20, 0.05), "-100 P", "secondary")], 1.0)
    assert upgrade_receipt._preview_prices(v_neg, confirm_el) == []

    # produce._normalize_consult_prices strips coin glyphs via ocr_norm.strip_icon_glyphs.
    tile = El("tile", (0.10, 0.40, 0.18, 0.10), "存在感", "", False, "card")
    v_shop = View([
        tile,
        El("button", (0.10, 0.52, 0.18, 0.04), "☃ 105", "secondary"),
    ], 1.0)
    normed = produce._normalize_consult_prices(v_shop)
    assert normed.all("button")[0].text == "105"

    v_text_pill = View([
        tile,
        El("text", (0.12, 0.52, 0.12, 0.03), "℗ 95"),
    ], 1.0)
    normed2 = produce._normalize_consult_prices(v_text_pill)
    assert any(e.kind == "button" and e.text == "95" for e in normed2.elements)
