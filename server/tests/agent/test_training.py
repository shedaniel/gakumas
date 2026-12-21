"""Regression tests for 特別指導 grid-vs-menu detection and post-return recovery."""
from __future__ import annotations

import json
import numpy as np
import pytest

from gk.agent import produce, training
from gk.agent.produce_guard import ProduceGuard
from gk.agent.scene import El, View


def _make_return_grid_view(*, ts: float = 100.0, customized_preview: bool = True) -> View:
    """Build a 特別指導 card grid right after returning via 一覧に戻る.

    Matches the live `20261219-210510` step 23 layout: `楽観的+` remains selected in
    the top preview pane with `カスタマイズメニュー` visible and `カスタマイズ` primary,
    while the card grid + `×終了` (and NO `一覧に戻る` / `実行する`) are shown below.
    """
    preview_lines = [
        El("text", (0.263, 0.1354, 0.1574, 0.0323), "楽観的+"),
        El("text", (0.3352, 0.1729, 0.2593, 0.0312), "好調4ターン"),
        El("text", (0.337, 0.201, 0.3204, 0.0302), "好調状態の場合、"),
        El("text", (0.7296, 0.2042, 0.1241, 0.026), "集中+1"),
    ]
    if customized_preview:
        preview_lines.append(El("text", (0.2926, 0.2302, 0.2593, 0.0281), "パラメータ+6"))
    elements = [
        El("button", (0.0444, 0.0292, 0.2222, 0.0917), "特別指導", "secondary"),
        El("button", (0.7352, 0.0292, 0.2222, 0.0917), "審查基準 300", "secondary"),
        El("button", (0.3889, 0.0823, 0.2259, 0.0344), "68", "dim"),
        El("button", (0.0593, 0.3875, 0.2741, 0.0708), "集中+ P 40", "primary"),
        El("button", (0.363, 0.3875, 0.2759, 0.0708), "好調+ P 40", "primary"),
        El("button", (0.6685, 0.3875, 0.2741, 0.0708), "パラメータ追加 P 70", "dim"),
        El("button", (0.3241, 0.8198, 0.3537, 0.0604), "カスタマイズ", "primary"),
        El("button", (0.787, 0.8177, 0.213, 0.0625), "×終了", "secondary"),
        *preview_lines,
        El("text", (0.3519, 0.3563, 0.2981, 0.0208), "カスタマイズメニュー"),
        El("text", (0.2444, 0.7854, 0.513, 0.0177),
           "カスタマイズ可能スキルカードあと1枚" if customized_preview else "カスタマイズ可能スキルカードあと2枚"),
        # Top preview tile
        El("tile", (0.05, 0.1427, 0.2037, 0.1146), "楽観的", tile_class="card"),
        # Grid tiles below カスタマイズメニュー
        El("tile", (0.0667, 0.6219, 0.2, 0.1125), "スポットライト", tile_class="card"),
        El("tile", (0.2889, 0.6219, 0.2019, 0.1125), "楽観的", tile_class="card"),
        El("tile", (0.513, 0.6219, 0.2, 0.1125), "エキサイト", tile_class="card"),
    ]
    if customized_preview:
        elements.extend([
            El("text", (0.6833, 0.4562, 0.2463, 0.0208), "カスタマイズ上限"),
            El("text", (0.3093, 0.6708, 0.1611, 0.0146), "カスタマイズ中"),
        ])
    return View(elements, ts)


def _make_state(*, customized: bool = True, with_cancel_history: bool = True) -> produce.ProduceState:
    variant = {
        "effects": [{"kind": "add", "to": "パラメータ+6", "after": "好調状態の場合、集中+1"}],
        "source": "master",
        "picks": ["パラメータ追加"],
        "pick_counts": [0, 0, 1],
    }
    history = []
    if customized:
        history.append({
            "ts": 90.0,
            "week": 9,
            "screen": "consult",
            "p_points": 68,
            "recommendation": {
                "best": {"kind": "ack_custom_receipt", "target": "楽観的+", "cost": 70, "balance": 68},
            },
            "planned_tap": {"label": "楽観的+をカスタマイズしました", "point": [0.44, 0.78]},
        })
    if with_cancel_history:
        history.append({
            "ts": 95.0,
            "week": 9,
            "screen": "consult",
            "p_points": 68,
            "recommendation": {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": "楽観的+",
                    "reason": "no further positive training effect" if customized else "no provable positive training option",
                },
            },
            "planned_tap": {"label": "一覧に戻る", "point": [0.30, 0.85]},
        })
    return produce.ProduceState(
        run_id="t-training-return",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=9,
        p_points=68,
        deck=["ステップの基本+", "スポットライト+", "楽観的+", "エキサイト+"],
        custom_cards={"楽観的+": variant} if customized else {},
        custom_card_slots={"楽観的+": [4, 7]} if customized else {},
        custom_receipts={
            "楽観的+": {"variant": variant, "slot": [4, 7], "copies": 1},
        } if customized else {},
        tokubetsu_customize_count=1 if customized else 0,
        tokubetsu_tried_slots=[] if customized else [[4, 7]],
        history=history,
    )


def test_training_grid_after_return_from_unmaxed_picker_selects_next_card(monkeypatch):
    """Returning via 一覧に戻る from a non-maxed customized card keeps カスタマイズメニュー
    and primary カスタマイズ visible, and カスタマイズ中 occludes the tile's + badge.
    scout_scene must recognize the card grid and select the best remaining card."""
    v = _make_return_grid_view(customized_preview=True)
    st = _make_state(customized=True, with_cancel_history=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)

    # Simulate tile_evidence on the live frame: 楽観的's + badge is occluded by カスタマイズ中.
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "楽観的" else (True, False),
    )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 985.0 if (card_name == "スポットライト+" and s["option_label"] == "元気+") else -150.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.6 if delta > 0 else 0.4,
                "se": 50.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            if delta > 0:
                scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    cs = produce.parse_consult_screen(v)
    assert training.completed_grid(v, cs, st) is True

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    best = rep["recommendation"]["best"]
    assert best["kind"] == "select_custom_card"
    assert best["target"] == "スポットライト+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "スポットライト"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_training_grid_after_return_from_unmaxed_picker_exits_when_no_positive_gain(monkeypatch):
    """If no remaining grid card has a positive training delta after returning via 一覧に戻る,
    scout_scene must tap ×終了 instead of waiting on unverified training menu context."""
    v = _make_return_grid_view(customized_preview=True)
    st = _make_state(customized=True, with_cancel_history=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)

    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "楽観的" else (True, False),
    )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        for s in steps:
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 14000.0,
                "delta_vs_base": -100.0,
                "win_rate_vs_base": 0.4,
                "se": 50.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        return None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "exit"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "×終了"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_training_grid_after_return_from_uncustomized_picker_selects_other_card(monkeypatch):
    """Returning via 一覧に戻る from an uncustomized card whose preview still shows
    カスタマイズメニュー must also be recognized as the card grid."""
    v = _make_return_grid_view(customized_preview=False)
    st = _make_state(customized=False, with_cancel_history=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)

    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        if card_name == "エキサイト+":
            s = steps[0]
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15500.0,
                "delta_vs_base": 320.0,
                "win_rate_vs_base": 0.65,
                "se": 40.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            return (s, 320.0)
        return None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    cs = produce.parse_consult_screen(v)
    assert training.completed_grid(v, cs, st) is True

    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep["recommendation"]["best"]["target"] == "エキサイト+"
    assert rep["planned_tap"]["label"] == "エキサイト"


def test_training_menu_unverified_without_prior_cancel_still_waits():
    """Without a matching prior cancel_custom_picker, a grid showing カスタマイズメニュー
    with no active tokubetsu_target_card must still wait safely."""
    v = _make_return_grid_view(customized_preview=True)
    st = _make_state(customized=True, with_cancel_history=False)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)

    cs = produce.parse_consult_screen(v)
    assert training.completed_grid(v, cs, st) is False

    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert rep["planned_tap"] is None
    assert rep["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep["recommendation"]["best"]["reason"] == "unverified training menu context"


def test_restore_training_menu_accepts_unmaxed_grid_after_cancel_picker(tmp_path):
    """Resuming a stopped run right after cancel_custom_picker on an unmaxed card grid succeeds."""
    run_id = "20261219-210510-test-return"
    st = _make_state(customized=True, with_cancel_history=True)
    st.run_id = run_id
    st.campaign_origin = run_id
    st.dry_run = False
    st.history = [
        {
            "ts": 10.0,
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "ts": 11.0,
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        *st.history,
    ]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved = st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    resumed = produce.ProduceState(
        "resumed",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    produce._restore_training_menu(
        tmp_path,
        resumed,
        run_id,
        (_make_return_grid_view(ts=100.0), _make_return_grid_view(ts=101.0)),
    )
    assert resumed.tokubetsu_customize_count == 1
    assert resumed.tokubetsu_target_card is None


def test_training_rank_cache_reuses_grid_history_and_invalidates_on_state_change(monkeypatch):
    """`_rank_training_cached` losslessly reuses grid-screen training evaluations and invalidates on any change."""
    training.clear_rank_cache()
    name = "楽観的+"
    st = produce.ProduceState(
        run_id="t-cache-reuse",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=9,
        p_points=120,
        deck=["ステップの基本+", "スポットライト+", name, "エキサイト+"],
        terminal_version=1,
    )
    steps = [
        {
            "option_index": 0,
            "option_label": "集中+",
            "step_label": "集中+1",
            "cost": 40,
            "next_picks": [1, 0, 0],
            "record": {"source": "master", "effects": [{"kind": "value", "line": "集中+1", "to": "集中+2"}]},
        },
        {
            "option_index": 2,
            "option_label": "パラメータ追加",
            "step_label": "パラメータ追加1",
            "cost": 70,
            "next_picks": [0, 0, 1],
            "record": {"source": "master", "effects": [{"kind": "add", "to": "パラメータ+6", "after": "好調状態の場合、集中+1"}]},
        },
    ]
    winner = steps[-1]
    ranked_rows = [
        {
            "target": name,
            "candidate": s["step_label"],
            "mean_score": 25000.0 + (450.0 if s is winner else 100.0),
            "delta_vs_base": 450.0 if s is winner else 100.0,
            "cost": s["cost"],
            "effects": s["record"]["effects"],
        }
        for s in steps
    ]
    st.history.append({
        "ts": 10.0,
        "week": 9,
        "screen": "consult",
        "p_points": 120,
        "recommendation": {
            "best": {
                "kind": "select_custom_card",
                "target": name,
                "option": winner["option_label"],
                "step_label": winner["step_label"],
                "cost": winner["cost"],
                "delta_vs_base": 450.0,
            },
        },
        "training": {
            "deals": 32,
            "budget": 120,
            "deck": list(st.deck),
            "ranked": ranked_rows,
            "terminal": {"kind": "batch", "deals": 32},
        },
    })

    calls = 0

    def spy_default(cfg, card_name, affordable, audit, deals, state=None):
        nonlocal calls
        calls += 1
        top = affordable[0]
        audit.setdefault("terminal", {})[card_name] = {"kind": "single", "calls": calls}
        for s in affordable:
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "delta_vs_base": 200.0 if s is top else 50.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        return top, 200.0

    # Patch BOTH _rank_training and _DEFAULT_RANK_TRAINING to the same spy so the cache path is active.
    monkeypatch.setattr(produce, "_rank_training", spy_default)
    monkeypatch.setattr(produce, "_DEFAULT_RANK_TRAINING", spy_default)

    # 1. Menu screen reuses the grid-screen history evaluation with 0 Rust sim calls!
    audit1 = {"ranked": []}
    best1 = training._rank_training_cached(st, name, steps, audit1, deals=32)
    assert calls == 0
    assert best1 == (winner, 450.0)
    assert audit1["reused_eval"] == "grid_history"
    assert audit1["terminal"][name] == {"kind": "batch", "deals": 32}
    assert len(audit1["ranked"]) == len(steps)

    # 2. Picker screen with identical state hits the in-memory cache with 0 Rust sim calls!
    audit2 = {"ranked": []}
    best2 = training._rank_training_cached(st, name, steps, audit2, deals=32)
    assert calls == 0
    assert best2 == (winner, 450.0)
    assert audit2["reused_eval"] == "cache"
    assert audit2["terminal"][name] == {"kind": "batch", "deals": 32}

    # 3. Changing budget invalidates BOTH cache and grid history -> runs fresh sim!
    st.p_points = 110
    audit3 = {"ranked": []}
    best3 = training._rank_training_cached(st, name, steps, audit3, deals=32)
    assert calls == 1
    assert best3 == (steps[0], 200.0)
    assert audit3["terminal"][name] == {"kind": "single", "calls": 1}

    # 3b. Re-running with same updated state hits cache and preserves audit["terminal"][name]!
    audit3b = {"ranked": []}
    best3b = training._rank_training_cached(st, name, steps, audit3b, deals=32)
    assert calls == 1
    assert best3b == (steps[0], 200.0)
    assert audit3b["reused_eval"] == "cache"
    assert audit3b["terminal"][name] == {"kind": "single", "calls": 1}

    # 4. Changing st.stats invalidates cache -> runs fresh sim!
    st.stats["vo"] = st.stats.get("vo", 0) + 50
    audit4 = {"ranked": []}
    best4 = training._rank_training_cached(st, name, steps, audit4, deals=32)
    assert calls == 2
    assert best4 == (steps[0], 200.0)

    # 5. Changing deck invalidates cache -> runs fresh sim!
    st.deck.append("アピールの基本")
    audit5 = {"ranked": []}
    best5 = training._rank_training_cached(st, name, steps, audit5, deals=32)
    assert calls == 3
    assert best5 == (steps[0], 200.0)

    # 6. Changing week invalidates cache -> runs fresh sim!
    st.week = 17
    audit6 = {"ranked": []}
    best6 = training._rank_training_cached(st, name, steps, audit6, deals=32)
    assert calls == 4
    assert best6 == (steps[0], 200.0)

    # 7. Changing GK_TERMINAL_EFFORT invalidates cache -> runs fresh sim!
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "fast")
    audit7 = {"ranked": []}
    best7 = training._rank_training_cached(st, name, steps, audit7, deals=32)
    assert calls == 5
    assert best7 == (steps[0], 200.0)
    monkeypatch.delenv("GK_TERMINAL_EFFORT", raising=False)

    # 8. Terminal mode refuses to reuse a legacy non-terminal grid history entry.
    training.clear_rank_cache()
    st_term = produce.ProduceState(
        run_id="t-term-only",
        week=9,
        p_points=120,
        stats={"vo": 300, "da": 300, "vi": 300},
        deck=[name],
        terminal_version=1,
    )
    st_term.history.append({
        "screen": "consult",
        "week": 9,
        "p_points": 120,
        "recommendation": {"best": {"kind": "select_custom_card", "target": name}},
        "training": {
            "deals": 32,
            "budget": 120,
            "deck": list(st_term.deck),
            "ranked": ranked_rows,
            # Intentionally missing "terminal" dict (legacy non-terminal eval)
        },
    })
    assert training._reuse_grid_history_eval(st_term, name, steps, deals=32) is None

    training.clear_rank_cache()
