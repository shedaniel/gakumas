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


def test_restore_training_menu_accepts_unselected_grid_with_nonzero_count(tmp_path):
    """Resuming onto an unselected 特別指導 card grid succeeds for tokubetsu_customize_count > 0
    when the remaining count matches, and fails closed on count/modal/state mismatch."""
    run_id = "20261222-042754-test-unselected"
    st = _make_state(customized=True, with_cancel_history=False)
    st.run_id = run_id
    st.campaign_origin = run_id
    st.dry_run = False
    st.p_points = 490
    st.tokubetsu_customize_count = 1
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
        {
            "ts": 20.0,
            "week": 9,
            "screen": "consult",
            "p_points": 490,
            "dry_run": False,
            "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "楽観的+", "cost": 40, "balance": 490}},
            "planned_tap": {"label": "楽観的+をカスタマイズしました", "point": [0.44, 0.77]},
        },
        {
            "ts": 30.0,
            "week": 9,
            "screen": "lobby",
            "dry_run": False,
            "planned_tap": {"label": "プロデュース中 9週目", "point": [0.44, 0.79]},
        },
        {
            "ts": 31.0,
            "week": 9,
            "screen": "setup_modal",
            "dry_run": False,
            "planned_tap": {"label": "再開する", "point": [0.70, 0.91]},
        },
    ]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved = st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    def unselected_grid(
        ts: float,
        *,
        remaining_text: str = "カスタマイズ可能スキルカード あと1枚",
        p_text: str = "490",
        customize_state: str = "dim",
        extra_elements: list[dict] | None = None,
    ):
        els = [
            {"kind": "button", "box": [0.04, 0.02, 0.22, 0.09], "text": "特別指導", "state": "secondary"},
            {"kind": "text", "box": [0.40, 0.07, 0.19, 0.03], "text": p_text},
            {"kind": "text", "box": [0.11, 0.29, 0.78, 0.02], "text": "カスタマイズするスキルカードを1つ選んでください"},
            {"kind": "tile", "box": [0.10, 0.35, 0.20, 0.14], "text": "スポットライト+", "tile_class": "card", "state": "primary"},
            {"kind": "text", "box": [0.24, 0.78, 0.52, 0.02], "text": remaining_text},
            {"kind": "button", "box": [0.32, 0.82, 0.35, 0.06], "text": "カスタマイズ", "state": customize_state},
            {"kind": "button", "box": [0.72, 0.90, 0.20, 0.06], "text": "×終了", "state": "secondary"},
        ]
        if extra_elements:
            els.extend(extra_elements)
        return produce._as_view({"ts": ts, "elements": els})

    def fresh_state(name: str) -> produce.ProduceState:
        s = produce.ProduceState(
            name,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        s.tokubetsu_target_card = "stale"
        s.tokubetsu_selected_slot = [1, 2]
        s.tokubetsu_target_option = "stale_opt"
        s.tokubetsu_pending_variant = {"effects": []}
        s.tokubetsu_pending_cost = 40
        return s

    resumed = fresh_state("resumed-ok")
    produce._restore_training_menu(tmp_path, resumed, run_id, (unselected_grid(100.0), unselected_grid(101.0)))
    assert resumed.tokubetsu_customize_count == 1
    assert resumed.tokubetsu_target_card is None
    assert resumed.tokubetsu_selected_slot is None
    assert resumed.tokubetsu_target_option is None
    assert resumed.tokubetsu_pending_variant is None
    assert resumed.tokubetsu_pending_cost is None

    # Mismatch: HUD claims あと2枚 while state has tokubetsu_customize_count == 1 -> must fail closed.
    with pytest.raises(ValueError):
        produce._restore_training_menu(
            tmp_path,
            fresh_state("resumed-mismatch"),
            run_id,
            (
                unselected_grid(100.0, remaining_text="カスタマイズ可能スキルカード あと2枚"),
                unselected_grid(101.0, remaining_text="カスタマイズ可能スキルカード あと2枚"),
            ),
        )

    # Active customize button or modal/menu present must still fail closed.
    for tag, bad_kwargs in (
        ("primary", {"customize_state": "primary"}),
        ("points", {"p_text": "450"}),
        ("menu", {"extra_elements": [{"kind": "text", "box": [0.35, 0.35, 0.30, 0.02], "text": "カスタマイズメニュー"}]}),
        ("exit_confirm", {"extra_elements": [{"kind": "text", "box": [0.30, 0.35, 0.40, 0.03], "text": "特別指導終了確認"}]}),
    ):
        with pytest.raises(ValueError):
            produce._restore_training_menu(
                tmp_path,
                fresh_state(f"resumed-{tag}"),
                run_id,
                (unselected_grid(100.0), unselected_grid(101.0, **bad_kwargs)),
            )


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


def _make_post_receipt_omoidashi_picker_view(*, ts: float = 200.0, with_second_preview: bool = False) -> View:
    """Build the live Week 9 post-receipt picker for 思い出し笑い+ (0,0,1) from run 20261222-000910.

    After adding 好印象分パラメータ追加, the 3rd effect line sits below tile.box[1] + tile.box[3]
    (0.2500) with no restriction line (重複不可 / レッスン中1回).
    """
    elements = [
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特别指導", "secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "200", "dim"),
        El("text", (0.4519, 0.0396, 0.1481, 0.0292), "45/45"),
        El("text", (0.263, 0.1302, 0.2722, 0.0281), "思い出し笑い+"),
        El("text", (0.2944, 0.1719, 0.0407, 0.0219), "↓"),
        El("text", (0.3852, 0.1677, 0.1685, 0.0281), "好印象+4"),
        El("text", (0.2963, 0.2, 0.0333, 0.0208), "↓"),
        El("text", (0.3889, 0.1969, 0.3556, 0.0281), "好印象が3以上の場合、"),
        El("text", (0.8111, 0.1958, 0.1222, 0.0292), "やる気"),
        El("text", (0.263, 0.226, 0.0574, 0.026), "+3"),
        # 3rd effect line sits below tile bottom (0.1354 + 0.1146 = 0.2500) with no restriction line.
        El("text", (0.3907, 0.2542, 0.4889, 0.024), "好印象の60％分パラメータ上昇"),
        El("tile", (0.05, 0.1354, 0.2037, 0.1146), "思い出し笑い", tile_class="card"),
        El("text", (0.3519, 0.5917, 0.2981, 0.0208), "カスタマイズメニュー"),
        El("text", (0.1296, 0.6115, 0.1333, 0.0219), "あと3回"),
        El("text", (0.1259, 0.6385, 0.1389, 0.0292), "好印象+"),
        El("text", (0.1833, 0.6781, 0.0611, 0.024), "40"),
        El("text", (0.437, 0.6125, 0.1333, 0.0208), "あと3回"),
        El("button", (0.363, 0.6281, 0.2741, 0.0708), "やる気+", "primary"),
        El("text", (0.4889, 0.6781, 0.0593, 0.024), "40"),
        El("button", (0.6667, 0.6281, 0.2741, 0.0708), "好印象分パラメー 夕追加 ? 70", "dim"),
        El("text", (0.6704, 0.6958, 0.2648, 0.0208), "カスタマイズ上限"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
        El("button", (0.513, 0.8167, 0.3537, 0.0625), "実行する", "primary" if with_second_preview else "dim"),
    ]
    if with_second_preview:
        elements.extend([
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "思い出し笑い", tile_class="card"),
            El("text", (0.2611, 0.3594, 0.2759, 0.0302), "思い出し笑い+"),
            El("text", (0.3852, 0.399, 0.1685, 0.0292), "好印象+5"),
            El("text", (0.3926, 0.4281, 0.3519, 0.0271), "好印象が3以上の場合、"),
            El("text", (0.813, 0.4271, 0.1204, 0.0292), "やる気"),
            El("text", (0.263, 0.4573, 0.0574, 0.025), "+3"),
            El("text", (0.3907, 0.485, 0.4889, 0.024), "好印象の60％分パラメータ上昇"),
        ])
    else:
        elements.append(El("text", (0.2833, 0.4562, 0.4352, 0.0208), "メニューを選択してください"))
    return View(elements, ts)


@pytest.mark.parametrize("via_prior_history", [False, True])
@pytest.mark.parametrize("positive_delta", [False, True])
def test_post_receipt_picker_matches_below_tile_effect_without_restriction(
    monkeypatch, via_prior_history, positive_delta
):
    """After ack_custom_receipt on 思い出し笑い+ (0,0,1), its new 3rd effect line sits below
    tile.box[1] + tile.box[3] with no restriction line. _picker must verify the updated
    (0,0,1) level instead of stalling on 'training original level changed', including when
    resumed via prior_history."""
    variant = {
        "effects": [{"kind": "add", "to": "好印象の60%分パラメータ上昇", "after": "好印象が3以上の場合、やる気+3"}],
        "source": "master",
        "picks": ["好印象分パラメータ追加"],
        "pick_counts": [0, 0, 1],
    }
    ack_event = {
        "ts": 190.0,
        "week": 9,
        "screen": "consult",
        "p_points": 200,
        "recommendation": {
            "best": {"kind": "ack_custom_receipt", "target": "思い出し笑い+", "cost": 70, "balance": 200},
        },
        "planned_tap": {"label": "思い出し笑い+をカスタマイズしました", "point": [0.49, 0.77]},
    }
    st = produce.ProduceState(
        run_id="t-post-receipt-below-tile",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=200,
        deck=["笑顔の基本", "思い出し笑い+", "思い出し笑い+", "思い出し笑い+"],
        custom_cards={"思い出し笑い+": variant},
        custom_card_slots={"思い出し笑い+": [8, 6]},
        custom_receipts={"思い出し笑い+": {"variant": variant, "slot": [8, 6], "copies": 3}},
        tokubetsu_customize_count=2,
        tokubetsu_target_card=None if via_prior_history else "思い出し笑い+",
        tokubetsu_selected_slot=None if via_prior_history else [8, 6],
        prior_history=[ack_event] if via_prior_history else [],
        history=[] if via_prior_history else [ack_event],
    )
    v = _make_post_receipt_omoidashi_picker_view(with_second_preview=False)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))

    def fake_rank(_cfg, _card_name, steps, audit, _deals, **_kwargs):
        if positive_delta:
            s = steps[0]
            audit["ranked"].append({
                "target": "思い出し笑い+",
                "candidate": s["step_label"],
                "mean_score": 16000.0,
                "delta_vs_base": 250.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            return (s, 250.0)
        return None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert rep["planned_tap"] is not None
    if positive_delta:
        assert best["kind"] == "select_custom_option"
        assert best["target"] == "思い出し笑い+"
        assert rep["planned_tap"]["label"] == "好印象+"
    else:
        assert best["kind"] == "cancel_custom_picker"
        assert best["target"] == "思い出し笑い+"
        assert rep["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_post_receipt_picker_two_previews_excludes_second_preview_title(monkeypatch):
    """When two stacked card previews are visible and the top card has an effect line below
    its tile artwork with no restriction line, _picker verifies the top card cleanly without
    bleeding into the second preview's title."""
    variant = {
        "effects": [{"kind": "add", "to": "好印象の60%分パラメータ上昇", "after": "好印象が3以上の場合、やる気+3"}],
        "source": "master",
        "picks": ["好印象分パラメータ追加"],
        "pick_counts": [0, 0, 1],
    }
    st = produce.ProduceState(
        run_id="t-post-receipt-two-previews",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=200,
        deck=["笑顔の基本", "思い出し笑い+"],
        custom_cards={"思い出し笑い+": variant},
        custom_card_slots={"思い出し笑い+": [8, 6]},
        custom_receipts={"思い出し笑い+": {"variant": variant, "slot": [8, 6], "copies": 1}},
        tokubetsu_customize_count=2,
        tokubetsu_target_card="思い出し笑い+",
        tokubetsu_selected_slot=[8, 6],
    )
    v = _make_post_receipt_omoidashi_picker_view(with_second_preview=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))
    monkeypatch.setattr(produce, "_rank_training", lambda *_a, **_kw: None)

    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["reason"] != "training original level changed"
    assert best["kind"] == "cancel_custom_picker"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "一覧に戻る"


def _make_auto_preview_omoidashi_picker_view(*, ts: float = 200.0, back_state: str = "secondary") -> View:
    """Build the live Week 9 post-receipt 思い出し笑い+ (1,0,1) picker with auto-previewed 好印象+.

    Matches `20261222-002154` seq=48: two card previews (好印象+5 current -> 好印象+6 auto-previewed),
    primary 実行する, no -XXP debit overlay, 合計あと1回, 160P, 一覧に戻る and ×終了 visible.
    """
    return View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "160", "dim"),
        El("tile", (0.05, 0.1354, 0.2037, 0.1146), "思い出し笑い", tile_class="card"),
        El("text", (0.2648, 0.1302, 0.2704, 0.0281), "思い出し笑い+"),
        El("text", (0.3852, 0.1677, 0.1685, 0.0281), "好印象+5"),
        El("text", (0.3889, 0.1969, 0.3556, 0.0271), "好印象が3以上の場合、"),
        El("text", (0.8111, 0.1958, 0.1222, 0.0292), "やる気"),
        El("text", (0.263, 0.226, 0.0574, 0.026), "+3"),
        El("text", (0.387, 0.2542, 0.4926, 0.024), "好印象の60％分パラメータ上昇"),
        El("tile", (0.05, 0.3667, 0.2037, 0.1146), "思い出し笑い", tile_class="card"),
        El("text", (0.2611, 0.3594, 0.2759, 0.0302), "思い出し笑い+"),
        El("text", (0.3352, 0.3979, 0.2204, 0.0323), "好印象+6"),
        El("text", (0.3907, 0.4281, 0.3537, 0.0281), "好印象が3以上の場合、"),
        El("text", (0.813, 0.4271, 0.1204, 0.0292), "やる気"),
        El("text", (0.2593, 0.4531, 0.063, 0.0312), "+3"),
        El("text", (0.3407, 0.4833, 0.5426, 0.0281), "好印象の60％分パラメータ上昇"),
        El("text", (0.35, 0.5917, 0.3, 0.0208), "カスタマイズメニュー"),
        El("text", (0.1278, 0.6115, 0.1352, 0.0219), "あと2回"),
        El("text", (0.1241, 0.6365, 0.1407, 0.0312), "好印象+"),
        El("text", (0.1852, 0.6781, 0.0574, 0.024), "40"),
        El("text", (0.437, 0.6125, 0.1333, 0.0208), "あと3回"),
        El("button", (0.363, 0.6281, 0.2741, 0.0708), "やる気+", "primary"),
        El("text", (0.4889, 0.6781, 0.0593, 0.024), "40"),
        El("button", (0.6667, 0.6281, 0.2741, 0.0708), "好印象分パラメー 夕追加 ? 70", "dim"),
        El("text", (0.6722, 0.6969, 0.2648, 0.0208), "カスタマイズ上限"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", back_state),
        El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
    ], ts)


def _make_auto_preview_omoidashi_state() -> produce.ProduceState:
    variant = {
        "effects": [
            {"kind": "value", "line": "好印象+4", "to": "好印象+5"},
            {"kind": "add", "to": "好印象の60%分パラメータ上昇", "after": "好印象が3以上の場合、やる気+3"},
        ],
        "source": "master",
        "picks": ["好印象+ Lv1 + 好印象分パラメータ追加"],
        "pick_counts": [1, 0, 1],
    }
    return produce.ProduceState(
        run_id="t-auto-preview-no-positive",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=160,
        deck=["笑顔の基本", "思い出し笑い+", "思い出し笑い+", "思い出し笑い+"],
        custom_cards={"思い出し笑い+": variant},
        custom_card_slots={"思い出し笑い+": [8, 6]},
        custom_receipts={"思い出し笑い+": {"variant": variant, "slot": [8, 6], "copies": 3}},
        tokubetsu_customize_count=2,
        tokubetsu_target_card="思い出し笑い+",
        tokubetsu_selected_slot=[8, 6],
    )


def test_post_receipt_auto_preview_picker_returns_to_grid_when_no_positive_option(monkeypatch):
    """When the picker auto-previews an option after receipt (two previews, primary 実行する,
    no pending debit) and no remaining option has positive gain, tap 一覧に戻る instead of
    deadlocking on wait_training_grid."""
    st = _make_auto_preview_omoidashi_state()
    v = _make_auto_preview_omoidashi_picker_view()
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))

    def fake_rank(_cfg, _card_name, steps, audit, _deals, **_kwargs):
        for s in steps:
            audit["ranked"].append({
                "target": "思い出し笑い+",
                "candidate": s["step_label"],
                "mean_score": 14043.38,
                "delta_vs_base": -11.94,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        return None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["kind"] == "cancel_custom_picker"
    assert best["target"] == "思い出し笑い+"
    assert best["reason"] == "no further positive training effect"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_post_receipt_auto_preview_picker_falls_back_to_exit_when_back_unavailable(monkeypatch):
    """If 一覧に戻る is unavailable (dim) when no remaining picker option has positive gain,
    fall back to ×終了 instead of stalling."""
    st = _make_auto_preview_omoidashi_state()
    v = _make_auto_preview_omoidashi_picker_view(back_state="dim")
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))

    def fake_rank(_cfg, _card_name, steps, audit, _deals, **_kwargs):
        for s in steps:
            audit["ranked"].append({
                "target": "思い出し笑い+",
                "candidate": s["step_label"],
                "mean_score": 14043.38,
                "delta_vs_base": -11.94,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        return None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["kind"] == "exit"
    assert best["target"] == "思い出し笑い+"
    assert best["scored"] is True
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "×終了"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_post_receipt_auto_preview_picker_still_waits_with_pending_debit_overlay(monkeypatch):
    """If a -40P debit overlay is visible on the picker, keep waiting rather than cancelling."""
    st = _make_auto_preview_omoidashi_state()
    v = _make_auto_preview_omoidashi_picker_view()
    v.elements.append(El("text", (0.52, 0.08, 0.08, 0.03), "-40P"))
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))
    monkeypatch.setattr(produce, "_rank_training", lambda *_a, **_kw: None)

    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert rep["planned_tap"] is None
    assert rep["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep["recommendation"]["best"]["reason"] == "no verified positive training option"


def _make_training_exit_confirm_view(ts: float = 1797899555.8) -> View:
    """Live Run #2 Week 9 `特別指導終了確認` dialog with remaining-customization warning."""
    return View(
        ts=ts,
        elements=[
            El("button", (0.037, 0.7073, 0.7667, 0.049), "特別指導終了確認", state="dim"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "キャンセル", state="secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "終了する", state="primary"),
            El("text", (0.5241, 0.0875, 0.0741, 0.024), "160"),
            El("text", (0.2815, 0.149, 0.2463, 0.024), "思い出し笑い+"),
            El("text", (0.0852, 0.7854, 0.7315, 0.0208), "まだカスタマイズ可能なスキルカードがあります"),
            El("text", (0.0815, 0.8135, 0.563, 0.0208), "特別指導を終了してよろしいですか?"),
        ],
    )


def _make_declined_exit_state(*, include_exit: bool = True, scored: bool | None = None,
                              cancel_reason: str = "no further positive training effect") -> produce.ProduceState:
    st = _make_auto_preview_omoidashi_state()
    st.tokubetsu_target_card = None
    st.tokubetsu_selected_slot = None
    st.tokubetsu_target_option = None
    st.tokubetsu_pending_variant = None
    st.tokubetsu_pending_cost = None
    st.prior_history = [
        {
            "ts": 1797899547.2,
            "step": 1,
            "screen": "consult",
            "week": 9,
            "p_points": 160,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": "思い出し笑い+",
                    "reason": cancel_reason,
                },
            },
            "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
        },
    ]
    if include_exit:
        exit_best = {
            "kind": "exit",
            "reason": "both customizations acknowledged and no further cards available",
        }
        if scored is not None:
            exit_best["scored"] = scored
        st.prior_history.append({
            "ts": 1797899550.2,
            "step": 2,
            "screen": "consult",
            "week": 9,
            "p_points": 160,
            "dry_run": False,
            "recommendation": {"best": exit_best},
            "planned_tap": {"label": "× 終了", "point": [0.893, 0.848]},
        })
    return st


def test_exhausted_grid_marks_exit_scored_after_declined_picker_and_confirms():
    """After intentionally declining negative-EV sub-customization, exhausted_grid marks exit scored
    and `特別指導終了確認` with remaining-cards warning cleanly confirms `終了する`."""
    st = _make_declined_exit_state(include_exit=False)
    grid = View(
        ts=1797899550.0,
        elements=[
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "160"),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "× 終了", state="secondary"),
            El("text", (0.2444, 0.7833, 0.5167, 0.0208), "カスタマイズ可能スキルカードあと0枚"),
        ],
    )
    guard = ProduceGuard()
    rep_grid = produce.scout_scene(grid, st, guard=guard)
    assert rep_grid["recommendation"]["best"]["kind"] == "exit"
    assert rep_grid["recommendation"]["best"]["scored"] is True
    assert rep_grid["planned_tap"]["label"] == "× 終了"

    st.tokubetsu_pending_confirm = ("exit_scored", grid.ts, st.p_points)
    confirm_v = _make_training_exit_confirm_view(ts=grid.ts + 2.0)
    rep_confirm = produce.scout_scene(confirm_v, st, guard=guard)
    assert rep_confirm["recommendation"]["best"]["kind"] == "confirm_exit"
    assert rep_confirm["planned_tap"] is not None
    assert rep_confirm["planned_tap"]["label"] == "終了する"
    assert guard.check_tap(
        confirm_v, rep_confirm["planned_tap"]["label"], rep_confirm["planned_tap"]["reason"]
    )["decision"] == "allow"


def test_resumed_declined_training_exit_confirmation_allowed():
    """Resumed campaign whose `prior_history` ends with `cancel_custom_picker` + `exit`
    cleanly confirms `特別指導終了確認` via `終了する` even without `tokubetsu_pending_confirm`."""
    st = _make_declined_exit_state(include_exit=True, scored=None)
    confirm_v = _make_training_exit_confirm_view(ts=1797901000.0)
    guard = ProduceGuard()
    rep = produce.scout_scene(confirm_v, st, guard=guard)
    assert rep["recommendation"]["best"]["kind"] == "confirm_exit"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "終了する"
    assert guard.check_tap(
        confirm_v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"]
    )["decision"] == "allow"


def test_resumed_scored_training_exit_confirmation_allowed():
    """Resumed campaign whose `prior_history` ends with a `scored=True` exit cleanly confirms `終了する`."""
    st = _make_declined_exit_state(include_exit=True, scored=True)
    st.prior_history = [st.prior_history[-1]]
    confirm_v = _make_training_exit_confirm_view(ts=1797901000.0)
    guard = ProduceGuard()
    rep = produce.scout_scene(confirm_v, st, guard=guard)
    assert rep["recommendation"]["best"]["kind"] == "confirm_exit"
    assert rep["planned_tap"]["label"] == "終了する"
    assert guard.check_tap(
        confirm_v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"]
    )["decision"] == "allow"


def test_unverified_training_exit_confirmation_still_blocked():
    """Unverified `特別指導終了確認` with remaining-cards warning must never confirm `終了する`;
    when an unscored exit reached the modal, cancel back to the grid (or wait if cancel is missing)."""
    confirm_v = _make_training_exit_confirm_view(ts=1797899555.8)
    guard = ProduceGuard()

    # 1. No prior exit at all -> missing or stale training confirmation evidence.
    st_none = _make_declined_exit_state(include_exit=False)
    rep_none = produce.scout_scene(confirm_v, st_none)
    assert rep_none["planned_tap"] is None
    assert rep_none["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_none["recommendation"]["best"]["reason"] == "missing or stale training confirmation evidence"

    # 2. Unscored pending exit with no declined customization -> cancel back to grid (never 終了する).
    st_unscored = _make_auto_preview_omoidashi_state()
    st_unscored.tokubetsu_pending_confirm = ("exit", confirm_v.ts - 1.0, st_unscored.p_points)
    rep_unscored = produce.scout_scene(confirm_v, st_unscored, guard=guard)
    assert rep_unscored["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert rep_unscored["planned_tap"] is not None
    assert rep_unscored["planned_tap"]["label"] == "キャンセル"
    assert guard.check_tap(
        confirm_v, rep_unscored["planned_tap"]["label"], rep_unscored["planned_tap"]["reason"]
    )["decision"] == "allow"

    # 3. Prior cancel for maxed card (not declined) + unscored exit -> cancel back to grid.
    st_maxed = _make_declined_exit_state(
        include_exit=True, scored=False, cancel_reason="verified maximum levels on this card",
    )
    rep_maxed = produce.scout_scene(confirm_v, st_maxed, guard=guard)
    assert rep_maxed["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert rep_maxed["planned_tap"] is not None
    assert rep_maxed["planned_tap"]["label"] == "キャンセル"

    # 3b. Same unscored exit when キャンセル button is absent -> fail closed on wait_training_grid.
    no_cancel_v = View(
        ts=confirm_v.ts,
        elements=[e for e in confirm_v.elements if "キャンセル" not in e.text],
    )
    rep_no_cancel = produce.scout_scene(no_cancel_v, st_maxed)
    assert rep_no_cancel["planned_tap"] is None
    assert rep_no_cancel["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_no_cancel["recommendation"]["best"]["reason"] == "training exit conflicts with remaining choices"

    # 4. Stale in-run history exit (>30s old) -> missing or stale training confirmation evidence.
    st_stale = _make_declined_exit_state(include_exit=True, scored=True)
    st_stale.history = list(st_stale.prior_history)
    st_stale.prior_history = []
    rep_stale = produce.scout_scene(_make_training_exit_confirm_view(ts=1797899600.0), st_stale)
    assert rep_stale["planned_tap"] is None
    assert rep_stale["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_stale["recommendation"]["best"]["reason"] == "missing or stale training confirmation evidence"


def _make_seq315_lovely_wink_picker_view(
    *,
    ts: float = 1797908413.933947,
    fee_text: str = "-40",
    after_effect_text: str = "好印象の115％分パラメータ上昇",
) -> View:
    """Exact Run #3 Week 9 seq=315 特別指導 picker after `cancel_superseded_training`."""
    return View(
        ts=ts,
        elements=[
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特别指導", state="secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", state="secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "270", state="dim"),
            El("button", (0.0593, 0.6281, 0.2741, 0.0708), "好印象+ ?", state="primary"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "好印象分パラメー タ+", state="primary"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "コスト値-", state="primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", state="secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", state="dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", state="secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", state="primary"),
            El("button", (0.7185, 0.9167, 0.1111, 0.0625), "+", state="dim"),
            El("text", (0.1333, 0.0469, 0.0259, 0.0135), "1"),
            El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
            El("text", (0.263, 0.0729, 0.0889, 0.0312), fee_text),
            El("text", (0.2667, 0.1302, 0.3444, 0.0281), "ラブリーウインク+"),
            El("text", (0.3352, 0.1656, 0.2204, 0.0323), "好印象+5"),
            El("text", (0.3889, 0.1969, 0.4926, 0.0271), "好印象の80％分パラメータ上昇"),
            El("text", (0.2667, 0.3615, 0.3463, 0.0281), "ラブリーウインク+"),
            El("text", (0.3333, 0.3958, 0.2241, 0.0354), "好印象+5"),
            El("text", (0.3926, 0.4281, 0.5111, 0.0271), after_effect_text),
            El("text", (0.3519, 0.5917, 0.2981, 0.0208), "カスタマイズメニュー"),
            El("text", (0.1296, 0.6115, 0.1315, 0.0219), "あと2回"),
            El("text", (0.4389, 0.6135, 0.137, 0.0177), "あと2回"),
            El("text", (0.737, 0.6115, 0.137, 0.0219), "あと1回"),
            El("text", (0.1833, 0.6781, 0.0611, 0.024), "40"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "40"),
            El("text", (0.7093, 0.6781, 0.0407, 0.0229), "?"),
            El("text", (0.7907, 0.6781, 0.0611, 0.025), "20"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ラブリーウインク", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ラブリーウインク", tile_class="card"),
        ],
    )


def _make_seq315_state(*, include_cancel: bool = True, cancel_option: str = "好印象分パラメータ+") -> produce.ProduceState:
    name = "ラブリーウインク+"
    variant_done = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
        "source": "master",
        "picks": ["好印象+"],
        "pick_counts": [0, 1],
    }
    variant_param = {
        "effects": [{"kind": "value", "line": "好印象の80%分パラメータ上昇", "to": "好印象の115%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1"],
        "pick_counts": [0, 1, 0],
    }
    deck = ["笑顔の基本", "止められない想い+", name]
    stale_ranked = [
        {
            "target": name,
            "candidate": "好印象分パラメータ+ Lv1",
            "mean_score": 14322.38,
            "delta_vs_base": 36.56,
            "win_rate_vs_base": 0.5,
            "se": 192.49,
            "cost": 40,
            "effects": variant_param["effects"],
        },
        {
            "target": name,
            "candidate": "好印象+ Lv1",
            "mean_score": 14108.17,
            "delta_vs_base": -167.0,
            "win_rate_vs_base": 0.6667,
            "se": 481.62,
            "cost": 40,
            "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+6"}],
        },
    ]
    history = [
        {
            "ts": 1797908300.0,
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "ts": 1797908302.0,
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "ts": 1797908385.0,
            "week": 9,
            "screen": "consult",
            "p_points": 270,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "select_custom_card",
                    "target": name,
                    "slot": [2, 7],
                    "option": "好印象分パラメータ+",
                    "step_label": "好印象分パラメータ+ Lv1",
                    "cost": 40,
                    "delta_vs_base": 36.56,
                },
            },
            "planned_tap": {"label": "ラブリーウインク", "point": [0.1667, 0.6771]},
            "training": {
                "deals": 16,
                "budget": 270,
                "deck": list(deck),
                "ranked": stale_ranked,
                "terminal": {name: {"best_index": 8, "effort": "semifast"}},
            },
        },
        {
            "ts": 1797908390.0,
            "week": 9,
            "screen": "consult",
            "p_points": 270,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "tap_customize",
                    "target": name,
                    "slot": [2, 7],
                    "option": "好印象分パラメータ+",
                    "step_label": "好印象分パラメータ+ Lv1",
                    "cost": 40,
                    "delta_vs_base": 36.56,
                },
            },
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.8479]},
        },
    ]
    if include_cancel:
        history.extend([
            {
                "ts": 1797908391.9,
                "week": 9,
                "screen": "consult",
                "p_points": 270,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": name,
                        "option": "好印象分パラメータ+",
                        "step_label": "好印象分パラメータ+ Lv1",
                        "cost": 40,
                        "variant": variant_param,
                        "delta_vs_base": 36.56,
                    },
                },
                "planned_tap": {"label": "好印象分パラメー タ+", "point": [0.5001, 0.6635]},
            },
            {
                "ts": 1797908394.5,
                "week": 9,
                "screen": "consult",
                "p_points": 270,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "tap_customize_confirm",
                        "target": name,
                        "option": "好印象分パラメータ+",
                        "step_label": "好印象分パラメータ+ Lv1",
                        "cost": 40,
                        "variant": variant_param,
                        "delta_vs_base": 36.56,
                    },
                },
                "planned_tap": {"label": "実行する", "point": [0.6899, 0.8469]},
            },
            {
                "ts": 1797908408.6,
                "week": 9,
                "screen": "consult",
                "p_points": 270,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "cancel_superseded_training",
                        "target": name,
                        "option": cancel_option,
                        "reason": f"cancel superseded training {name} {cancel_option}",
                    },
                },
                "planned_tap": {"label": "×キャンセル", "point": [0.3037, 0.9063], "allow_cancel": True},
            },
        ])
    return produce.ProduceState(
        run_id="20261222-025700-seq315",
        campaign_origin="20261222-025700-seq315",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=270,
        deck=deck,
        custom_cards={"止められない想い+": variant_done},
        custom_card_slots={"止められない想い+": [8, 6]},
        custom_receipts={"止められない想い+": {"variant": variant_done, "slot": [8, 6], "copies": 1}},
        tokubetsu_customize_count=1,
        tokubetsu_target_card=name,
        tokubetsu_selected_slot=[2, 7],
        terminal_version=1,
        dry_run=False,
        history=history,
    )


def test_picker_after_cancel_superseded_training_invalidates_stale_cache_and_switches(monkeypatch):
    """Exact Run #3 seq=315: after `cancel_superseded_training`, `_rank_training_cached` must
    not reuse the superseded pre-cancel cache/grid history; when fresh ranking picks `好印象+`,
    `_picker` switches to it cleanly instead of stalling on preview/debit mismatch."""
    from gk.agent import vision

    training.clear_rank_cache()
    v = _make_seq315_lovely_wink_picker_view()
    st_before = _make_seq315_state(include_cancel=False)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    # Middle button (`好印象分パラメー タ+`, x=196) is selected; left button (`好印象+ ?`, x=32) is not.
    monkeypatch.setattr(vision, "tile_selected", lambda _f, box, **_kw: box[0] > 150)

    calls = 0

    def spy_rank(_cfg, card_name, steps, audit, _deals, state=None):
        nonlocal calls
        calls += 1
        winner = next(s for s in steps if s["option_label"] == "好印象+")
        for s in steps:
            delta = 80.56 if s is winner else 36.56
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 14285.81 + delta,
                "delta_vs_base": delta,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        audit.setdefault("terminal", {})[card_name] = {"calls": calls}
        return (winner, 80.56)

    monkeypatch.setattr(produce, "_rank_training", spy_rank)
    monkeypatch.setattr(produce, "_DEFAULT_RANK_TRAINING", spy_rank)

    # Prime the cache BEFORE cancel_superseded_training using the stale grid history (+36.56 ± 192.49 SE).
    # Under Wave 62B-2 LCB gating (delta - 0.5 * se = -59.69 <= 0), this low-SNR entry caches None.
    steps = [s for s in produce._training_steps("ラブリーウインク+", st_before) if s["option_label"] != "コスト値-"]
    pre_audit = {"ranked": []}
    pre_best = training._rank_training_cached(st_before, "ラブリーウインク+", steps, pre_audit, deals=16)
    assert calls == 0
    assert pre_best is None
    assert pre_audit["reused_eval"] == "grid_history"

    # Now replay exact seq=315 right after cancel_superseded_training.
    st_after = _make_seq315_state(include_cancel=True)
    guard = ProduceGuard()
    rep = produce.scout_scene(v, st_after, deals=16, guard=guard, training_frame=frame)
    assert calls == 1, "must bypass stale pre-cancel cache and grid history"
    best = rep["recommendation"]["best"]
    assert best["kind"] == "select_custom_option"
    assert best["target"] == "ラブリーウインク+"
    assert best["option"] == "好印象+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "好印象+ ?"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"
    training.clear_rank_cache()


def test_picker_after_cancel_superseded_training_same_winner_confirms_and_keeps_safety_checks(monkeypatch):
    """When fresh ranking after `cancel_superseded_training` still selects the already-previewed
    option (`好印象分パラメータ+`), `_picker` plans `実行する` only if debit, preview effect,
    bracket, and cancelled option all match."""
    from gk.agent import vision

    training.clear_rank_cache()
    v = _make_seq315_lovely_wink_picker_view()
    st = _make_seq315_state(include_cancel=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(vision, "tile_selected", lambda _f, box, **_kw: 150 < box[0] < 300)

    def same_winner(_cfg, card_name, steps, audit, _deals, **_kw):
        winner = next(s for s in steps if s["option_label"] == "好印象分パラメータ+")
        audit["ranked"].append({
            "target": card_name,
            "candidate": winner["step_label"],
            "mean_score": 15423.69,
            "delta_vs_base": 555.12,
            "cost": winner["cost"],
            "effects": winner["record"]["effects"],
        })
        return (winner, 555.12)

    monkeypatch.setattr(produce, "_rank_training", same_winner)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["kind"] == "tap_customize_confirm"
    assert best["target"] == "ラブリーウインク+"
    assert best["option"] == "好印象分パラメータ+"
    assert best["cost"] == 40
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Negative 1: wrong debit bubble (-20 vs 40) -> blocked.
    bad_fee = produce.scout_scene(
        _make_seq315_lovely_wink_picker_view(fee_text="-20"), st, deals=16, training_frame=frame,
    )
    assert bad_fee["planned_tap"] is None
    assert bad_fee["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # Negative 2: wrong preview effect text -> blocked.
    bad_eff = produce.scout_scene(
        _make_seq315_lovely_wink_picker_view(after_effect_text="好印象の110％分パラメータ上昇"),
        st,
        deals=16,
        training_frame=frame,
    )
    assert bad_eff["planned_tap"] is None
    assert bad_eff["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # Negative 3: wrong cancelled option in history -> blocked.
    st_wrong_opt = _make_seq315_state(include_cancel=True, cancel_option="好印象+")
    bad_opt = produce.scout_scene(v, st_wrong_opt, deals=16, training_frame=frame)
    assert bad_opt["planned_tap"] is None
    assert bad_opt["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # Negative 4: missing orange selection bracket -> blocked.
    monkeypatch.setattr(vision, "tile_selected", lambda *_a, **_kw: False)
    bad_bracket = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert bad_bracket["planned_tap"] is None
    assert bad_bracket["recommendation"]["best"]["reason"] == "training option bracket missing"


def test_picker_after_cancel_superseded_training_no_positive_returns_to_grid(monkeypatch):
    """If fresh re-ranking after `cancel_superseded_training` finds no positive option,
    `_picker` returns to the grid via `一覧に戻る` despite the residual `-40` preview bubble."""
    training.clear_rank_cache()
    v = _make_seq315_lovely_wink_picker_view()
    st = _make_seq315_state(include_cancel=True)
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(produce, "_rank_training", lambda *_a, **_kw: None)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "cancel_custom_picker"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_restore_training_menu_after_cancel_superseded_training_with_primary_execute(tmp_path):
    """Resuming a stopped run on exact seq=315 (primary `実行する` retained after
    `cancel_superseded_training`) restores the picker selection cleanly, while a plain
    `tap_customize` without a cancelled preview still rejects primary `実行する`."""
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    v1 = _make_seq315_lovely_wink_picker_view(ts=1797908412.3)
    v2 = _make_seq315_lovely_wink_picker_view(ts=1797908413.9)

    st_cancelled = _make_seq315_state(include_cancel=True)
    saved = st_cancelled.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{st_cancelled.run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    resumed = produce.ProduceState(
        "resumed",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    produce._restore_training_menu(tmp_path, resumed, st_cancelled.run_id, (v1, v2))
    assert resumed.tokubetsu_target_card == "ラブリーウインク+"
    assert resumed.tokubetsu_selected_slot == [2, 7]
    assert resumed.tokubetsu_target_option is None
    assert resumed.tokubetsu_pending_variant is None
    assert resumed.tokubetsu_pending_cost is None

    # Negative: plain [select_custom_card, tap_customize] without cancelled preview still rejects primary 実行する.
    st_plain = _make_seq315_state(include_cancel=False)
    st_plain.run_id = "20261222-025700-plain"
    st_plain.campaign_origin = st_plain.run_id
    saved_plain = st_plain.to_dict()
    saved_plain["status"] = "stopped"
    (runs_dir / f"{st_plain.run_id}.json").write_text(json.dumps(saved_plain, ensure_ascii=False))

    resumed_plain = produce.ProduceState(
        "resumed-plain",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    with pytest.raises(ValueError, match="unexpected training execution state"):
        produce._restore_training_menu(tmp_path, resumed_plain, st_plain.run_id, (v1, v2))


def _make_seq37_tebyoushi_picker_view(
    *,
    ts: float = 1797911661.8415651,
    preview_kouinshou_add: bool = False,
    fee_text: str | None = None,
) -> View:
    """Exact Run #3 Week 17 seq=37–39 特別指導 picker on 手拍子+ after 1st customization.

    Slot 1 (`好印象分パラメータ+`) is auto-previewed (`235% -> 270%`, `実行する` primary, no fee
    overlay), while slot 3 (`好印象追加`, `70`) is detected as plain `text` elements.
    """
    elements = [
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特别指導", state="secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 950", state="secondary"),
        El("button", (0.0593, 0.6281, 0.2741, 0.0708), "好印象分パラメー タ+ ?", state="primary"),
        El("button", (0.363, 0.6281, 0.2741, 0.0708), "コスト値- ?", state="primary"),
        El("text", (0.713, 0.6802, 0.0352, 0.0198), "?"),
        El("text", (0.7148, 0.6406, 0.1778, 0.025), "好印象追加"),
        El("text", (0.7926, 0.6781, 0.0593, 0.024), "70"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", state="secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", state="dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", state="secondary"),
        El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", state="primary"),
        El("text", (0.45, 0.0385, 0.15, 0.0312), "45/45"),
        El("text", (0.5056, 0.0708, 0.1074, 0.0344), "490"),
        El("text", (0.2611, 0.1281, 0.1593, 0.0323), "手拍子+"),
        El("text", (0.3889, 0.1698, 0.513, 0.024), "好印象の235％分パラメータ上昇"),
        El("text", (0.2685, 0.199, 0.2278, 0.024), "レッスン中1回"),
        El("text", (0.263, 0.3594, 0.1574, 0.0323), "手拍子+"),
        El("text", (0.3519, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
        El("text", (0.1352, 0.6135, 0.1241, 0.0177), "あと2回"),
        El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと1回"),
        El("text", (0.7389, 0.6115, 0.1333, 0.0219), "あと1回"),
        El("text", (0.1889, 0.6792, 0.0519, 0.0219), "40"),
        El("text", (0.4889, 0.6781, 0.0593, 0.024), "20"),
        El("tile", (0.05, 0.1354, 0.2037, 0.1146), "手拍子", tile_class="card"),
        El("tile", (0.05, 0.3667, 0.2037, 0.1146), "手拍子", tile_class="card"),
    ]
    if preview_kouinshou_add:
        elements.extend([
            El("text", (0.3907, 0.4, 0.513, 0.026), "好印象の235％分パラメータ上昇"),
            El("text", (0.3907, 0.43, 0.2, 0.026), "好印象+2"),
            El("text", (0.2667, 0.46, 0.2259, 0.024), "レッスン中1回"),
        ])
    else:
        elements.extend([
            El("text", (0.3907, 0.4, 0.513, 0.026), "好印象の270％分パラメータ上昇"),
            El("text", (0.2667, 0.4302, 0.2259, 0.024), "レッスン中1回"),
        ])
    if fee_text is not None:
        elements.append(El("text", (0.263, 0.0729, 0.0889, 0.0312), fee_text))
    return View(elements, ts)


def _make_seq37_tebyoushi_state() -> produce.ProduceState:
    variant_lv1 = {
        "effects": [{"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1"],
        "pick_counts": [1, 0, 0],
    }
    return produce.ProduceState(
        run_id="20261222-035357-seq39",
        campaign_origin="20261222-035357-seq39",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        p_points=490,
        deck=["笑顔の基本+", "手拍子+"],
        custom_cards={"手拍子+": variant_lv1},
        custom_card_slots={"手拍子+": [2, 6]},
        custom_receipts={"手拍子+": {"variant": variant_lv1, "slot": [2, 6], "copies": 1}},
        tokubetsu_customize_count=1,
        tokubetsu_target_card="手拍子+",
        tokubetsu_selected_slot=[2, 6],
        terminal_version=1,
        dry_run=False,
        prior_history=[
            {
                "ts": 1797911645.0,
                "week": 17,
                "screen": "consult",
                "p_points": 530,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "confirm_customize",
                        "target": "手拍子+",
                        "cost": 40,
                        "variant": variant_lv1,
                    },
                },
                "planned_tap": {"label": "実行する", "point": [0.69, 0.85]},
            },
            {
                "ts": 1797911653.6,
                "week": 17,
                "screen": "consult",
                "p_points": 490,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "ack_custom_receipt",
                        "target": "手拍子+",
                        "cost": 40,
                        "balance": 490,
                        "reason": "training completed",
                    },
                },
                "planned_tap": {"label": "手拍子+をカスタマイズしました", "point": [0.437, 0.772]},
            },
        ],
    )


def _make_swallowed_orange_picker_frame(selected_col: int | None) -> np.ndarray:
    """Synthetic 540x960 picker frame whose selected column's orange ring is swallowed by col segmentation."""
    frame = np.full((960, 540, 3), 210, dtype=np.uint8)
    # Three bright white option cards at the exact live column positions.
    cards = [
        (32, 603, 148, 68),
        (196, 603, 148, 68),
        (360, 603, 148, 68),
    ]
    for x, y, w, h in cards:
        frame[y:y + h, x:x + w] = (250, 250, 250)
    if selected_col is not None:
        # Draw a 4px orange selection border (HSV hue ~14, sat=255, val=255 -> BGR (0, 120, 255))
        # right around the selected card body. `_detect_training_picker_columns` expands the
        # selected column box to include this border, so raw `tile_selected(col_box)` is False
        # while `_picker_column_selected` (inset body) and `tile_selected(button_box)` are True.
        x, y, w, h = cards[selected_col]
        b = 4
        orange_bgr = (0, 120, 255)
        frame[y - b:y, x - b:x + w + b] = orange_bgr
        frame[y + h:y + h + b, x - b:x + w + b] = orange_bgr
        frame[y:y + h, x - b:x] = orange_bgr
        frame[y:y + h, x + w:x + w + b] = orange_bgr
    return frame


def test_seq39_auto_preview_switches_to_text_only_option_when_column_swallows_orange_ring(monkeypatch):
    """Exact Run #3 Week 17 seq=37–39 regression: after 1st customization on 手拍子+, slot 1
    (好印象分パラメータ+) is auto-previewed while ranked #1 is text-only slot 3 (好印象追加).
    Even when `_detect_training_picker_columns` swallows slot 1's orange border into its column
    box (so raw `tile_selected(col_box)` is False), `_picker` switches cleanly to 好印象追加
    instead of stalling on preview/debit mismatch, and never taps 実行する on a mismatched preview."""
    from gk.agent import vision

    training.clear_rank_cache()
    v = _make_seq37_tebyoushi_picker_view()
    st = _make_seq37_tebyoushi_state()
    frame = _make_swallowed_orange_picker_frame(selected_col=0)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    # Confirm the synthetic frame reproduces the exact column-swallowing geometry:
    # raw segmented col 0 returns False, while inset `_picker_column_selected` returns True.
    detected = produce._detect_training_picker_columns(v, frame)
    assert detected is not None
    col_boxes = detected[0]
    assert len(col_boxes) == 3
    assert vision.tile_selected(frame, col_boxes[0][:4], margin=max(1, round(0.09 * col_boxes[0][2]))) is False
    assert training._picker_column_selected(frame, col_boxes[0][:4], ref_h=min(c[3] for c in col_boxes)) is True
    assert training._picker_column_selected(frame, col_boxes[2][:4], ref_h=min(c[3] for c in col_boxes)) is False

    def rank_kouinshou_add(_cfg, card_name, steps, audit, _deals, **_kw):
        winner = next(s for s in steps if s["option_label"] == "好印象追加")
        for s in steps:
            delta = 881.19 if s is winner else 840.06
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 14517.19 + delta,
                "delta_vs_base": delta,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
        return (winner, 881.19)

    monkeypatch.setattr(produce, "_rank_training", rank_kouinshou_add)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["kind"] == "select_custom_option"
    assert best["target"] == "手拍子+"
    assert best["option"] == "好印象追加"
    assert best["cost"] == 70
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "好印象追加"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Safety negative: if no other column carries the orange bracket, never tap 実行する or switch.
    frame_none = _make_swallowed_orange_picker_frame(selected_col=None)
    rep_none = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame_none)
    assert rep_none["planned_tap"] is None
    assert rep_none["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_none["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # Follow-up: once 好印象追加 (text-only slot 3) IS selected with matching preview & -70 fee,
    # `_picker` confirms 実行する cleanly even when slot 3's segmented column swallows its orange ring.
    st_selected = _make_seq37_tebyoushi_state()
    st_selected.tokubetsu_target_option = "好印象追加"
    st_selected.tokubetsu_pending_cost = 70
    st_selected.tokubetsu_pending_variant = dict(best["variant"])
    v_after = _make_seq37_tebyoushi_picker_view(preview_kouinshou_add=True, fee_text="-70")
    frame_slot3 = _make_swallowed_orange_picker_frame(selected_col=2)
    rep_confirm = produce.scout_scene(v_after, st_selected, deals=16, guard=guard, training_frame=frame_slot3)
    assert rep_confirm["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_confirm["planned_tap"] is not None
    assert rep_confirm["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v_after, rep_confirm["planned_tap"]["label"], rep_confirm["planned_tap"]["reason"])["decision"] == "allow"
    training.clear_rank_cache()


def _make_seq60_w17_tokubetsu_grid_view(*, badge_text: str | None = "カスタマイ中") -> View:
    """Build the live Run #3 Week 17 seq=60 特別指導 grid where 手拍子+ has a green カスタマイズ中 banner."""
    elements = [
        El("button", (0.0444, 0.0292, 0.2222, 0.0917), "特別指導 Lワ", "secondary"),
        El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基准 950", "secondary"),
        El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", "dim"),
        El("button", (0.7852, 0.8167, 0.2148, 0.0625), "×終了", "secondary"),
        El("text", (0.4519, 0.05, 0.1481, 0.0292), "45/45"),
        El("text", (0.5056, 0.0813, 0.1074, 0.0344), "490"),
        El("text", (0.1074, 0.2917, 0.787, 0.0208), "カスタマイズするスキルカードを1つ選んでください"),
        El("text", (0.2444, 0.7833, 0.5148, 0.0208), "カスタマイズ可能スキルカードあと1枚"),
        El("tile", (0.0667, 0.4958, 0.2019, 0.1125), "手拍子", tile_class="card"),
        El("tile", (0.2889, 0.4958, 0.2, 0.1125), "ゆるふわおしゃべり", tile_class="card"),
        El("tile", (0.5111, 0.4958, 0.2, 0.1125), "みんな大好き", tile_class="card"),
        El("tile", (0.7333, 0.4958, 0.2, 0.1125), "オトメゴコロ", tile_class="card"),
    ]
    if badge_text is not None:
        elements.append(El("text", (0.0796, 0.5417, 0.1815, 0.0208), badge_text))
    return View(elements, 200.0)


def _make_seq60_w17_state(*, deck: list[str], with_slot: bool = True) -> produce.ProduceState:
    variant = {
        "effects": [{"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1"],
        "pick_counts": [1, 0, 0],
    }
    return produce.ProduceState(
        run_id="t-seq60-tebyoushi-occluded",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=490,
        deck=list(deck),
        custom_cards={"手拍子+": variant},
        custom_card_slots={"手拍子+": [2, 6]} if with_slot else {},
        custom_receipts={"手拍子+": {"variant": variant, "slot": [2, 6], "copies": 1}} if with_slot else {},
        tokubetsu_customize_count=1,
        final_visit_confirmed=True,
    )


def test_tokubetsu_shido_occluded_upgrade_mark_resolves_tebyoushi_customizing_banner(monkeypatch):
    """Live Run #3 Week 17 seq=60 regression: 手拍子+ has the green カスタマイズ中 banner
    (OCR'd as カスタマイ中) covering its red + mark. When 手拍子 is absent from st.deck and
    手拍子+ is in st.deck + st.custom_cards (or has the banner), scout_scene resolves it to
    手拍子+ and selects the winning remaining grid card instead of stalling."""
    training.clear_rank_cache()
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "手拍子" else (True, False),
    )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 650.0 if (card_name == "みんな大好き+" and s is steps[0]) else -50.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15000.0 + delta,
                "delta_vs_base": delta,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            if delta > 0:
                scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    deck = ["手拍子+", "ゆるふわおしゃべり+", "みんな大好き+", "オトメゴコロ+"]
    guard = ProduceGuard()

    # Case 1: exact seq=60 OCR drop ("カスタマイ中") + confirmed slot.
    v_noisy = _make_seq60_w17_tokubetsu_grid_view(badge_text="カスタマイ中")
    st_slot = _make_seq60_w17_state(deck=deck, with_slot=True)
    rep = produce.scout_scene(v_noisy, st_slot, deals=16, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert "手拍子+" in rep["parsed"]["training"]["visible"]
    assert rep["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep["recommendation"]["best"]["target"] == "みんな大好き+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "みんな大好き"
    assert guard.check_tap(v_noisy, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Case 2: banner OCR missed completely and no slot binding, but 手拍子 is absent from deck
    # while 手拍子+ is unambiguously in st.deck and st.custom_cards.
    v_no_badge = _make_seq60_w17_tokubetsu_grid_view(badge_text=None)
    st_no_slot = _make_seq60_w17_state(deck=deck, with_slot=False)
    rep2 = produce.scout_scene(v_no_badge, st_no_slot, deals=16, guard=guard, training_frame=frame)
    assert "手拍子+" in rep2["parsed"]["training"]["visible"]
    assert rep2["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep2["recommendation"]["best"]["target"] == "みんな大好き+"
    assert rep2["planned_tap"] is not None
    assert guard.check_tap(v_no_badge, rep2["planned_tap"]["label"], rep2["planned_tap"]["reason"])["decision"] == "allow"
    training.clear_rank_cache()


def test_tokubetsu_shido_ambiguous_upgrade_mark_fails_closed_when_base_and_upgraded_in_deck(monkeypatch):
    """When BOTH base (手拍子) and upgraded (手拍子+) exist in st.deck without a confirmed
    slot binding, an occluded + mark is genuinely ambiguous and must fail closed."""
    training.clear_rank_cache()
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "手拍子" else (True, False),
    )

    v = _make_seq60_w17_tokubetsu_grid_view(badge_text="カスタマイ中")
    st = _make_seq60_w17_state(
        deck=["手拍子", "手拍子+", "ゆるふわおしゃべり+", "みんな大好き+", "オトメゴコロ+"],
        with_slot=False,
    )
    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert rep["planned_tap"] is None
    assert rep["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep["recommendation"]["best"]["reason"] == "unresolved upgrade mark for 手拍子"

    # Also verify an uncustomized card without a banner still fails closed even if only '+' is in deck.
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "ゆるふわおしゃべり" else (True, False),
    )
    st_unambig = _make_seq60_w17_state(
        deck=["手拍子+", "ゆるふわおしゃべり+", "みんな大好き+", "オトメゴコロ+"],
        with_slot=True,
    )
    rep_uncustom = produce.scout_scene(v, st_unambig, deals=16, training_frame=frame)
    assert rep_uncustom["planned_tap"] is None
    assert rep_uncustom["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_uncustom["recommendation"]["best"]["reason"] == "unresolved upgrade mark for ゆるふわおしゃべり"
    training.clear_rank_cache()


def _make_w17_open_slot_state(*, include_exit: bool = False, declined_tebyoushi: bool = False) -> produce.ProduceState:
    tebyoushi_var = {
        "effects": [{"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1"],
        "pick_counts": [1, 0, 0],
    }
    minna_var = {
        "effects": [{"kind": "value", "line": "好印象の120%分パラメータ上昇", "to": "好印象の200%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+"],
        "pick_counts": [1, 0],
    }
    prior = [
        {
            "ts": 1797914800.0,
            "step": 1,
            "screen": "consult",
            "week": 17,
            "p_points": 530,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_customize",
                    "target": "手拍子+",
                    "option": "好印象分パラメータ+",
                    "variant": tebyoushi_var,
                    "cost": 40,
                }
            },
            "planned_tap": {"label": "実行する", "point": [0.7, 0.9]},
        },
        {
            "ts": 1797914810.0,
            "step": 2,
            "screen": "consult",
            "week": 17,
            "p_points": 490,
            "dry_run": False,
            "recommendation": {
                "best": {"kind": "ack_custom_receipt", "target": "手拍子+", "cost": 40, "balance": 490}
            },
            "planned_tap": {"label": "手拍子+をカスタマイズしました", "point": [0.5, 0.77]},
        },
        {
            "ts": 1797914923.0,
            "step": 6,
            "screen": "consult",
            "week": 17,
            "p_points": 490,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_customize",
                    "target": "みんな大好き+",
                    "option": "好印象分パラメータ+",
                    "variant": minna_var,
                    "cost": 70,
                }
            },
            "planned_tap": {"label": "実行する", "point": [0.7, 0.9]},
        },
        {
            "ts": 1797914933.7,
            "step": 9,
            "screen": "consult",
            "week": 17,
            "p_points": 420,
            "dry_run": False,
            "recommendation": {
                "best": {"kind": "ack_custom_receipt", "target": "みんな大好き+", "cost": 70, "balance": 420}
            },
            "planned_tap": {"label": "みんな大好き+をカスタマイズしました", "point": [0.5, 0.77]},
        },
        {
            "ts": 1797914940.6,
            "step": 11,
            "screen": "consult",
            "week": 17,
            "p_points": 420,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": "みんな大好き+",
                    "reason": "verified maximum levels on this card",
                }
            },
            "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
        },
    ]
    if declined_tebyoushi:
        prior.append({
            "ts": 1797914942.0,
            "step": 12,
            "screen": "consult",
            "week": 17,
            "p_points": 420,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": "手拍子+",
                    "reason": "no further positive training effect",
                }
            },
            "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
        })
    if include_exit:
        prior.append({
            "ts": 1797914945.9,
            "step": 12,
            "screen": "consult",
            "week": 17,
            "p_points": 420,
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "exit",
                    "reason": "both customizations acknowledged and no further cards available",
                    "scored": False,
                }
            },
            "planned_tap": {"label": "× 終了", "point": [0.893, 0.848]},
        })
    return produce.ProduceState(
        run_id="t-w17-open-slot",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        p_points=420,
        stamina=45,
        max_stamina=45,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["手拍子+", "ゆるふわおしゃべり+", "みんな大好き+", "オトメゴコロ+"],
        custom_cards={"手拍子+": tebyoushi_var, "みんな大好き+": minna_var},
        custom_card_slots={"手拍子+": [2, 6], "みんな大好き+": [6, 6]},
        custom_receipts={
            "手拍子+": {"variant": tebyoushi_var, "slot": [2, 6], "copies": 1},
            "みんな大好き+": {"variant": minna_var, "slot": [6, 6], "copies": 1},
        },
        tokubetsu_customize_count=2,
        final_visit_confirmed=True,
        campaign_origin="t-w17-open-slot",
        prior_history=prior,
        dry_run=False,
    )


def _make_w17_step12_grid_view(ts: float = 1797914941.3) -> View:
    """Week 17 grid after みんな大好き+ hits カスタマイズ上限 while 手拍子+ still has カスタマイズ中."""
    return View(
        ts=ts,
        elements=[
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "420", "dim"),
            El("tile", (0.0593, 0.145, 0.2037, 0.1146), "みんな大好き", tile_class="card"),
            El("text", (0.2759, 0.145, 0.2519, 0.025), "みんな大好き+"),
            El("text", (0.33, 0.175, 0.20, 0.024), "やる気消費2"),
            El("text", (0.33, 0.205, 0.50, 0.024), "好印象の200%分パラメータ上昇"),
            El("text", (0.33, 0.235, 0.42, 0.024), "スキルカード使用数追加+1"),
            El("text", (0.35, 0.355, 0.30, 0.0208), "カスタマイズメニュー"),
            El("text", (0.08, 0.455, 0.26, 0.0208), "カスタマイズ上限"),
            El("text", (0.37, 0.455, 0.26, 0.0208), "カスタマイズ上限"),
            El("tile", (0.0759, 0.4969, 0.1815, 0.1104), "手拍子", tile_class="card"),
            El("text", (0.085, 0.545, 0.16, 0.02), "カスタマイズ中"),
            El("tile", (0.2926, 0.4969, 0.1926, 0.1104), "ゆるふわおしゃべり", "dim", tile_class="card"),
            El("tile", (0.5148, 0.4969, 0.1926, 0.1104), "オトメゴコロ", "dim", tile_class="card"),
            El("text", (0.2444, 0.7833, 0.5167, 0.0208), "カスタマイズ可能スキルカードあと0枚"),
            El("button", (0.3222, 0.8208, 0.3556, 0.0625), "カスタマイズ", "dim"),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "× 終了", "secondary"),
        ],
    )


def _make_w17_live_exit_confirm_view(ts: float = 1797914951.7, *, include_cancel: bool = True) -> View:
    """Live Week 17 `特別指導終了確認` modal with `X キャンセル` OCR prefix."""
    els = [
        El("button", (0.037, 0.7073, 0.7667, 0.049), "特別指導終了確認", state="dim"),
        El("button", (0.5222, 0.8771, 0.3519, 0.0583), "終了する", state="primary"),
        El("text", (0.2759, 0.15, 0.2519, 0.024), "みんな大好き+"),
        El("text", (0.0833, 0.7854, 0.7315, 0.0208), "まだカスタマイズ可能なスキルカードがあります"),
        El("text", (0.0815, 0.8135, 0.563, 0.0208), "特別指導を終了してよろしいですか?"),
    ]
    if include_cancel:
        els.insert(1, El("button", (0.1259, 0.875, 0.3556, 0.0625), "X キャンセル", state="secondary"))
    return View(ts=ts, elements=els)


def test_exhausted_grid_false_when_visit_card_still_has_open_slot(monkeypatch):
    """With 2 distinct cards customized (あと0枚), exhausted_grid must return False and
    the grid must select the remaining カスタマイズ中 card (手拍子+) instead of tapping × 終了."""
    training.clear_rank_cache()
    st = _make_w17_open_slot_state(include_exit=False)
    grid = _make_w17_step12_grid_view()
    cs = produce.parse_consult_screen(grid)

    assert training.has_remaining_customizing_target(grid, cs, st) is True
    assert training.exhausted_grid(grid, cs, st) is False

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "手拍子" else (True, True),
    )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 330.0 if (card_name == "手拍子+" and s["step_label"] == "好印象追加") else 40.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15000.0 + delta,
                "delta_vs_base": delta,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(grid, st, deals=16, guard=guard, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep["recommendation"]["best"]["target"] == "手拍子+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "手拍子"
    assert guard.check_tap(grid, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Once 手拍子+ has been explicitly declined, exhausted_grid becomes True and exits scored=True.
    st_declined = _make_w17_open_slot_state(include_exit=False, declined_tebyoushi=True)
    assert training.has_remaining_customizing_target(grid, cs, st_declined) is False
    assert training.exhausted_grid(grid, cs, st_declined) is True
    rep_exit = produce.scout_scene(grid, st_declined, deals=16, guard=guard, training_frame=frame)
    assert rep_exit["recommendation"]["best"]["kind"] == "exit"
    assert rep_exit["recommendation"]["best"]["scored"] is True
    assert rep_exit["planned_tap"]["label"] == "× 終了"
    training.clear_rank_cache()


def test_restore_and_cancel_premature_exit_confirm_returns_to_grid(tmp_path):
    """Resuming onto `特別指導終了確認` after an unscored `exit` with `まだカスタマイズ可能`
    must be accepted by `_restore_training_menu`, tap `X キャンセル` (`allow`), and keep
    `completed_grid` valid on return to the card grid."""
    from gk.agent import campaign_state

    st_src = _make_w17_open_slot_state(include_exit=True)
    # Persist a minimal campaign checkpoint for _restore_training_menu.
    run_id = st_src.run_id
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    snap = st_src.to_dict()
    snap["history"] = list(st_src.prior_history)
    snap["updated_at"] = 1797914950.0
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in st_src.prior_history) + "\n"
    )

    v1 = _make_w17_live_exit_confirm_view(ts=1797914951.7)
    v2 = _make_w17_live_exit_confirm_view(ts=1797914953.5)
    resumed = produce.ProduceState(
        "resumed-w17",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2))
    assert resumed.tokubetsu_pending_confirm is not None
    assert resumed.tokubetsu_pending_confirm[0] == "exit"

    guard = ProduceGuard()
    rep = produce.scout_scene(v2, resumed, guard=guard)
    assert rep["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "X キャンセル"
    assert guard.check_tap(v2, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # After tapping cancel, returning to the step 12 grid still recognizes completed_grid.
    resumed.history.append({
        "ts": v2.ts,
        "step": 1,
        "screen": "consult",
        "week": resumed.week,
        "p_points": resumed.p_points,
        "dry_run": False,
        "recommendation": rep["recommendation"],
        "planned_tap": rep["planned_tap"],
    })
    grid = _make_w17_step12_grid_view(ts=1797914955.0)
    assert training.completed_grid(grid, produce.parse_consult_screen(grid), resumed) is True

    # Without a cancel button on the modal, _restore_training_menu must still reject unscored exit.
    v1_bad = _make_w17_live_exit_confirm_view(ts=1797914951.7, include_cancel=False)
    v2_bad = _make_w17_live_exit_confirm_view(ts=1797914953.5, include_cancel=False)
    resumed_bad = produce.ProduceState(
        "resumed-w17-bad",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    with pytest.raises(ValueError, match="unverified training exit confirmation"):
        produce._restore_training_menu(tmp_path, resumed_bad, run_id, (v1_bad, v2_bad))


def _make_w17_tebyoshi_selected_menu_view(
    ts: float = 1797915608.0,
    *,
    include_badge: bool = True,
) -> View:
    """Live Week 17 `カスタマイズメニュー` with `手拍子+` selected and `カスタマイズ中` occluding `+`."""
    els = [
        El("button", (0.0444, 0.0292, 0.2222, 0.0917), "特別指導", "secondary"),
        El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基準 950", "secondary"),
        El("button", (0.3889, 0.0833, 0.2222, 0.0333), "420", "dim"),
        El("button", (0.0593, 0.3865, 0.2741, 0.0708), "好印象分パラメー タ+ P 40", "primary"),
        El("button", (0.363, 0.3865, 0.2741, 0.0708), "コスト値- P 20", "primary"),
        El("button", (0.6667, 0.3865, 0.2741, 0.0708), "好印象追加 70", "primary"),
        El("button", (0.3259, 0.8187, 0.35, 0.0583), "カスタマイズ", "primary"),
        El("button", (0.7852, 0.8167, 0.2148, 0.0625), "×終了", "secondary"),
        El("text", (0.263, 0.1365, 0.1556, 0.0292), "手拍子+"),
        El("text", (0.3944, 0.175, 0.5074, 0.026), "好印象の235％分パラメータ上昇"),
        El("text", (0.2685, 0.2052, 0.2259, 0.024), "レッスン中1回"),
        El("text", (0.3519, 0.3552, 0.2981, 0.0208), "カスタマイズメニュー"),
        El("text", (0.2463, 0.7854, 0.5111, 0.0177), "カスタマイズ可能スキルカード あと0枚"),
        El("tile", (0.05, 0.1417, 0.2037, 0.1146), "手拍子", tile_class="card"),
        El("tile", (0.0667, 0.4969, 0.2, 0.1125), "手拍子", tile_class="card"),
        El("tile", (0.2889, 0.4958, 0.2, 0.1125), "ゆるふわおしゃべり", tile_class="card"),
        El("tile", (0.5111, 0.4958, 0.2, 0.1125), "オトメゴコロ", tile_class="card"),
    ]
    if include_badge:
        els.append(El("text", (0.0833, 0.5437, 0.1704, 0.0177), "カスタマイズ中"))
    return View(ts=ts, elements=els)


def test_training_menu_accepts_customizing_occluded_selected_tile_and_restore(tmp_path, monkeypatch):
    """Live Run #3 Week 17 (`20261222-045957`): when `手拍子+` is selected in `カスタマイズメニュー`
    for a repeated customization and `カスタマイズ中` occludes its `+` mark (`tile_evidence == (False, False)`),
    both `_restore_training_menu` and `training.menu` must accept it and plan `カスタマイズ` (`allow`),
    while still rejecting dimmed tiles `(False, True)` and ambiguous base+upgraded decks."""
    from gk.agent import vision
    import copy

    training.clear_rank_cache()
    st_src = _make_w17_open_slot_state(include_exit=False)
    st_src.prior_history.append({
        "screen": "consult",
        "week": 17,
        "p_points": 420,
        "planned_tap": {
            "label": "手拍子",
            "point": [0.1667, 0.55315],
            "reason": "特別指導 select 手拍子+ (好印象追加)",
        },
        "recommendation": {
            "best": {
                "kind": "select_custom_card",
                "reason": "特別指導 select 手拍子+ (好印象追加)",
                "target": "手拍子+",
                "option": "好印象追加",
                "step_label": "好印象追加",
                "cost": 70,
                "delta_vs_base": 620.1875,
                "slot": [2, 6],
            }
        },
    })
    run_id = st_src.run_id
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    snap = st_src.to_dict()
    snap["history"] = list(st_src.prior_history)
    snap["updated_at"] = 1797915605.0
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in st_src.prior_history) + "\n"
    )

    v1 = _make_w17_tebyoshi_selected_menu_view(ts=1797915608.0)
    v2 = _make_w17_tebyoshi_selected_menu_view(ts=1797915610.35)
    resumed = produce.ProduceState(
        "resumed-w17-tebyoshi",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2))
    assert resumed.tokubetsu_target_card == "手拍子+"
    assert resumed.tokubetsu_selected_slot == [2, 6]
    assert resumed.tokubetsu_customize_count == 2

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(
        vision,
        "tile_selected",
        lambda _f, box, margin=0: box[0] < 100 and box[1] > 400,
    )
    # Preview tile (y < 0.35) shows +, grid tile (y > 0.35) has + occluded by カスタマイズ中.
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (True, False) if tile.centre[1] < 0.35 else (False, False),
    )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 620.19 if (card_name == "手拍子+" and s["step_label"] == "好印象追加") else 40.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15000.0 + delta,
                "delta_vs_base": delta,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    guard = ProduceGuard()
    rep = produce.scout_scene(v1, resumed, deals=16, guard=guard, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "tap_customize"
    assert rep["recommendation"]["best"]["target"] == "手拍子+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "カスタマイズ"
    assert guard.check_tap(v1, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Dimmed/unavailable tile (False, True) must still be rejected.
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (True, False) if tile.centre[1] < 0.35 else (False, True),
    )
    rep_dim = produce.scout_scene(v1, resumed, deals=16, guard=guard, training_frame=frame)
    assert rep_dim["planned_tap"] is None
    assert rep_dim["recommendation"]["best"]["reason"] == "training menu bracket does not match the selected slot"

    # Ambiguous deck containing both base 手拍子 and 手拍子+ must still fail closed.
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (True, False) if tile.centre[1] < 0.35 else (False, False),
    )
    resumed_ambig = copy.deepcopy(resumed)
    resumed_ambig.deck.append("手拍子")
    rep_ambig = produce.scout_scene(v1, resumed_ambig, deals=16, guard=guard, training_frame=frame)
    assert rep_ambig["planned_tap"] is None
    assert rep_ambig["recommendation"]["best"]["reason"] == "training menu bracket does not match the selected slot"
    training.clear_rank_cache()


def _make_w17_tachiichi_picker_view(
    *,
    ts: float = 1798066983.22,
    ta_y: float = 0.6438,
    ta_text: str = "タ+",
    price_left: str = "40",
    price_mid: str = "100",
    include_p_coin: bool = True,
    mid_box: tuple[float, float, float, float] = (0.363, 0.6281, 0.2741, 0.0708),
) -> View:
    """Live Run #9 Week 17 `立ち位置チェック+` customize preview (`パラメータ上昇回数+`, 100P).

    Left column splits `パラメータ+` horizontally into `パラメー` + `タ+` (whose centre x=0.2621
    sits past `あと2回`'s narrow `centre ± 0.5*width`), and middle column emits separate `P` + `100`.
    """
    els = [
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
        El("button", (0.2352, 0.075, 0.1519, 0.0292), "-100", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "223", "dim"),
        El("text", (0.0981, 0.6406, 0.1426, 0.025), "パラメー"),
        El("text", (0.2315, ta_y, 0.0611, 0.0187), ta_text),
        El("text", (0.1852, 0.6781, 0.0574, 0.024), price_left),
        El("button", mid_box, "パラメータ 上昇回数+", "primary"),
        El("text", (0.4815, 0.6792, 0.0759, 0.0229), price_mid),
        El("button", (0.6667, 0.6281, 0.2741, 0.0708), "元気+", "primary"),
        El("text", (0.7926, 0.6781, 0.0593, 0.024), "40"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
        El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
        El("text", (0.4519, 0.0396, 0.1463, 0.0292), "45/45"),
        # Top (current) preview
        El("text", (0.263, 0.1281, 0.3463, 0.0302), "立ち位置チェック+"),
        El("text", (0.3296, 0.1698, 0.1648, 0.025), "集中消費3"),
        El("text", (0.3389, 0.1969, 0.2019, 0.0281), "元気+15"),
        El("text", (0.2926, 0.226, 0.3185, 0.024), "パラメータ+40（"),
        El("text", (0.5944, 0.225, 0.3315, 0.0271), "好調効果を2倍適"),
        El("text", (0.2611, 0.2531, 0.0667, 0.0281), "用）"),
        El("text", (0.3907, 0.2823, 0.3315, 0.024), "元気增加無効2ターン"),
        El("text", (0.2685, 0.3104, 0.2259, 0.024), "レッスン中1回"),
        # Bottom (changed) preview
        El("text", (0.2648, 0.3625, 0.3463, 0.0271), "立ち位置チェック+"),
        El("text", (0.3278, 0.401, 0.1685, 0.025), "集中消費3"),
        El("text", (0.3352, 0.426, 0.2056, 0.0312), "元気+15"),
        El("text", (0.2926, 0.4573, 0.3185, 0.024), "パラメータ+40（"),
        El("text", (0.5981, 0.4594, 0.3241, 0.0208), "好調効果を2倍適"),
        El("text", (0.263, 0.4854, 0.0648, 0.025), "用）"),
        El("text", (0.35, 0.4865, 0.0926, 0.0229), "(2回)"),
        El("text", (0.387, 0.5135, 0.337, 0.0271), "元気增加無効2ターン"),
        El("icon", (0.2685, 0.4604, 0.2259, 0.1062), "レッスン中1回"),
        El("text", (0.35, 0.5917, 0.3, 0.0208), "カスタマイズメニュー"),
        El("text", (0.1333, 0.6115, 0.1278, 0.0208), "あと2回"),
        El("text", (0.4352, 0.6104, 0.1444, 0.0229), "あと1回"),
        El("text", (0.7389, 0.6125, 0.1352, 0.0208), "あと2回"),
        El("tile", (0.05, 0.1354, 0.2056, 0.1146), "立ち位置チェック", tile_class="card"),
        El("tile", (0.05, 0.3667, 0.2037, 0.1146), "立ち位置チェック", tile_class="card"),
    ]
    if include_p_coin:
        els.append(El("text", (0.413, 0.6823, 0.0259, 0.0156), "P"))
    return View(els, ts)


def _make_w17_tachiichi_state() -> produce.ProduceState:
    st = produce.ProduceState(
        run_id="t-w17-tachiichi",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=223,
        deck=["立ち位置チェック+"],
        tokubetsu_target_card="立ち位置チェック+",
        tokubetsu_selected_slot=[8, 6],
        tokubetsu_target_option="パラメータ上昇回数+",
        tokubetsu_pending_cost=100,
    )
    steps = produce._training_steps("立ち位置チェック+", st)
    st.tokubetsu_pending_variant = next(
        s["record"] for s in steps if s["option_label"] == "パラメータ上昇回数+"
    )
    return st


def test_picker_horizontal_split_label_and_p_coin_corroboration(monkeypatch):
    """Live Run #9 W17 (`立ち位置チェック+`): horizontally split `パラメー` + `タ+` and
    separate `P` + `100` (or `P100`) must corroborate against master options even when
    `タ+` lies outside `あと2回`'s narrow width or has slight upward y-jitter, while
    swapped/corrupted labels or prices still fail closed."""
    from gk.agent import vision

    training.clear_rank_cache()
    st = _make_w17_tachiichi_state()
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(vision, "tile_selected", lambda _f, box, margin=0: 180 <= box[0] <= 210)

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        chosen = next(s for s in steps if s["option_label"] == "パラメータ上昇回数+")
        audit["ranked"].append({
            "target": card_name,
            "candidate": chosen["step_label"],
            "mean_score": 18742.5,
            "delta_vs_base": 743.19,
            "cost": chosen["cost"],
            "effects": chosen["record"]["effects"],
        })
        return chosen, 743.19

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    # Exact live layout + upward y-jitter on right fragment + merged P100 price token.
    for kwargs in (
        {},
        {"ta_y": 0.6395},
        {"price_mid": "P100", "include_p_coin": False},
    ):
        v = _make_w17_tachiichi_picker_view(**kwargs)
        rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
        assert rep["recommendation"]["best"]["kind"] == "tap_customize_confirm"
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "実行する"

    # Negative guards: swapped prices or corrupted fragment must still wait.
    for bad_kwargs in (
        {"price_left": "100", "price_mid": "40"},
        {"ta_text": "チ+"},
        {"price_left": "??"},
    ):
        v_bad = _make_w17_tachiichi_picker_view(**bad_kwargs)
        rep_bad = produce.scout_scene(v_bad, st, deals=16, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["reason"] == "training price or label not corroborated"
    training.clear_rank_cache()


def test_picker_option_selected_enriched_button_fallback_and_unselected_guard(monkeypatch):
    """Live Run #9 W17 step 55: an enriched button box expanded upward by
    `_detect_training_picker_columns` can dip raw `vision.tile_selected` below 0.04 on dim
    pulse frames. `_picker_option_selected` must fall back to `_picker_column_selected` with
    sibling `ref_h` while keeping unselected red-to-orange cards rejected."""
    from gk.agent import vision

    training.clear_rank_cache()
    st = _make_w17_tachiichi_state()
    frame = np.full((960, 540, 3), (232, 232, 232), dtype=np.uint8)
    # Draw 3 option cards matching live geometry: left & middle red-to-orange, right cyan-blue.
    cols = [(28, 599, 156, 77), (192, 589, 156, 87), (356, 599, 156, 77)]
    for idx, (cx, cy, cw, ch) in enumerate(cols):
        # Card body inside a 4px white rim
        bx0, by0, bx1, by1 = cx + 4, cy + (14 if idx == 1 else 4), cx + cw - 4, cy + ch - 4
        if idx < 2:
            # Red-to-orange horizontal gradient (BGR)
            for x in range(bx0, bx1):
                t = (x - bx0) / max(1, bx1 - bx0 - 1)
                frame[by0:by1, x] = (
                    round(110 * (1 - t) + 10 * t),
                    round(60 * (1 - t) + 145 * t),
                    250,
                )
        else:
            frame[by0:by1, bx0:bx1] = (230, 185, 10)
    # Draw orange selection bracket corners around the middle card's inset body (197, 599, 146, 74).
    # Pure vivid orange in BGR (~hue 14, sat > 200, val > 240).
    orange = (20, 140, 255)
    frame[591:597, 188:218] = orange
    frame[591:620, 188:194] = orange
    frame[591:597, 326:356] = orange
    frame[591:620, 350:356] = orange
    frame[674:680, 188:218] = orange
    frame[652:680, 188:194] = orange
    frame[674:680, 326:356] = orange
    frame[652:680, 350:356] = orange

    # Enriched middle button uses the expanded segmented box (192, 589, 156, 87).
    v = _make_w17_tachiichi_picker_view(mid_box=(192 / 540, 589 / 960, 156 / 540, 87 / 960))
    detected_cols = [(cx, cy, cw, ch, "primary") for cx, cy, cw, ch in cols]
    monkeypatch.setattr(
        produce,
        "_detect_training_picker_columns",
        lambda _v, _f: (detected_cols, (0, 589, 540, 703), []),
    )
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        chosen = next(s for s in steps if s["option_label"] == "パラメータ上昇回数+")
        audit["ranked"].append({
            "target": card_name,
            "candidate": chosen["step_label"],
            "mean_score": 18742.5,
            "delta_vs_base": 743.19,
            "cost": chosen["cost"],
            "effects": chosen["record"]["effects"],
        })
        return chosen, 743.19

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    # Simulate dim pulse phase where raw tile_selected on the un-inset expanded box (192, 589, 156, 87)
    # dips below 0.04, while inset _picker_column_selected still sees the orange bracket.
    real_tile_selected = vision.tile_selected

    def dim_pulse_tile_selected(f, box, margin=7):
        if box == (192, 589, 156, 87):
            return False
        return real_tile_selected(f, box, margin=margin)

    monkeypatch.setattr(vision, "tile_selected", dim_pulse_tile_selected)

    mid_btn = next(e for e in v.all("button") if "上昇回数" in e.text)
    left_el = next(e for e in v.all("text") if e.text == "パラメー")
    right_btn = next(e for e in v.all("button") if e.text == "元気+")
    assert training._picker_option_selected(v, frame, mid_btn) is True
    assert training._picker_option_selected(v, frame, left_el) is False
    assert training._picker_option_selected(v, frame, right_btn) is False

    rep = produce.scout_scene(v, st, deals=16, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "実行する"

    # Wiped frame (no bracket) must still fail closed with "training option bracket missing".
    blank = np.zeros_like(frame)
    rep_blank = produce.scout_scene(v, st, deals=16, training_frame=blank)
    assert rep_blank["planned_tap"] is None
    assert rep_blank["recommendation"]["best"]["reason"] == "training option bracket missing"
    training.clear_rank_cache()


def _make_w17_hitokokyu_picker_view(
    *,
    ts: float = 1798069627.54,
    p_points: int = 43,
    price_left: str | None = "20",
    mid_label: str | None = "元気追加",
    price_mid: str | None = None,
    price_right: str | None = "40",
) -> View:
    """Live Run #9 Week 17 `ひと呼吸+` post-receipt customize picker (`PP 43`, `[0, 0, 1]`).

    Option 1 (`コスト値-`, 20P, affordable) has a `text` label without a button box;
    Option 2 (`元気追加`, 70P, unaffordable at 43P) renders its price in red and 1x OCR
    can drop the `"70"` token; Option 3 (`集中+ ?`, 40P, affordable) is auto-previewed.
    """
    els = [
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特别指導", "secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 950", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), str(p_points), "dim"),
        El("text", (0.1167, 0.6396, 0.1593, 0.0281), "コスト値-"),
        El("button", (0.6667, 0.6281, 0.2741, 0.0708), "集中+ ?", "primary"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
        El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
        El("text", (0.4519, 0.0406, 0.1481, 0.0281), "45/45"),
        # Top (current) preview: ひと呼吸+ [0, 0, 1]
        El("text", (0.2611, 0.1292, 0.1926, 0.0281), "ひと呼吸+"),
        El("text", (0.3241, 0.1677, 0.2685, 0.0281), "好調4ターン"),
        El("text", (0.2926, 0.199, 0.0426, 0.0219), "↓"),
        El("text", (0.387, 0.1958, 0.1352, 0.0292), "集中+6"),
        El("text", (0.2648, 0.226, 0.3704, 0.024), "重複不可レッスン中1回"),
        # Bottom (auto-previewed) preview: ひと呼吸+ [0, 0, 2]
        El("text", (0.263, 0.3615, 0.1944, 0.0281), "ひと呼吸+"),
        El("text", (0.3852, 0.399, 0.2074, 0.0281), "好調4ターン"),
        El("text", (0.3907, 0.4271, 0.1278, 0.0292), "集中+7"),
        El("text", (0.2667, 0.4573, 0.3685, 0.024), "重複不可レッスン中1回"),
        El("text", (0.3519, 0.5917, 0.2944, 0.0208), "カスタマイズメニュー"),
        El("text", (0.1278, 0.6115, 0.1333, 0.0219), "あと1回"),
        El("text", (0.4352, 0.6125, 0.1333, 0.0208), "あと1回"),
        El("text", (0.7352, 0.6115, 0.1407, 0.0219), "あと2回"),
        El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ひと呼吸", tile_class="card"),
        El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ひと呼吸", tile_class="card"),
    ]
    if price_left is not None:
        els.append(El("text", (0.1852, 0.6781, 0.0574, 0.024), price_left))
    if mid_label is not None:
        els.append(El("button", (0.363, 0.6281, 0.2741, 0.0708), mid_label, "primary"))
    if price_mid is not None:
        els.append(El("text", (0.4907, 0.6781, 0.0574, 0.024), price_mid))
    if price_right is not None:
        els.append(El("text", (0.7963, 0.6802, 0.0537, 0.0208), price_right))
    return View(els, ts)


def _make_w17_hitokokyu_state(*, p_points: int = 43) -> produce.ProduceState:
    variant = {
        "effects": [{"kind": "value", "line": "集中+5", "to": "集中+6"}],
        "source": "master",
        "picks": ["集中+ Lv1"],
        "pick_counts": [0, 0, 1],
    }
    ack_event = {
        "ts": 1798069610.0,
        "week": 17,
        "screen": "consult",
        "p_points": p_points,
        "recommendation": {
            "best": {
                "kind": "ack_custom_receipt",
                "target": "ひと呼吸+",
                "cost": 40,
                "balance": p_points,
            },
        },
        "planned_tap": {"label": "ひと呼吸+をカスタマイズしました", "point": [0.4556, 0.7724]},
    }
    return produce.ProduceState(
        run_id="t-w17-hitokokyu",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=p_points,
        deck=["ひと呼吸+"],
        custom_cards={"ひと呼吸+": variant},
        custom_card_slots={"ひと呼吸+": [6, 6]},
        custom_receipts={"ひと呼吸+": {"variant": variant, "slot": [6, 6], "copies": 1}},
        tokubetsu_customize_count=2,
        tokubetsu_target_card="ひと呼吸+",
        tokubetsu_selected_slot=[6, 6],
        history=[ack_event],
    )


def test_picker_allows_missing_red_price_on_unaffordable_option_and_rejects_violations(monkeypatch):
    """Live Run #9 W17 (`ひと呼吸+`, PP 43): unaffordable `元気追加` (70P > 43P) renders its
    price in red and 1x OCR may miss `"70"`. Allow missing price ONLY when the option label
    is corroborated and its catalog cost strictly exceeds `st.p_points`; still fail closed on
    missing price for any affordable option, wrong OCR price on an unaffordable option, or
    missing/mismatched label."""
    from gk.agent import vision

    training.clear_rank_cache()
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(vision, "tile_selected", lambda _f, box, margin=0: box[0] >= 350)

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        chosen = next(s for s in steps if s["option_label"] == "集中+")
        audit["ranked"].append({
            "target": card_name,
            "candidate": chosen["step_label"],
            "mean_score": 19500.0,
            "delta_vs_base": 420.0,
            "cost": chosen["cost"],
            "effects": chosen["record"]["effects"],
        })
        return chosen, 420.0

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    # Positive: unaffordable Option 2 (70P > 43P) with missing red price corroborates cleanly
    # alongside text-only Option 1 (コスト値- 20P) and button Option 3 (集中+ ? 40P).
    st = _make_w17_hitokokyu_state(p_points=43)
    v_missing_red = _make_w17_hitokokyu_picker_view(p_points=43, price_mid=None)
    rep = produce.scout_scene(v_missing_red, st, deals=16, training_frame=frame)
    assert rep["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep["recommendation"]["best"]["option"] == "集中+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "実行する"

    # Positive: unaffordable Option 2 with exact corroborated price ("70") still works.
    v_exact_red = _make_w17_hitokokyu_picker_view(p_points=43, price_mid="70")
    rep_exact = produce.scout_scene(v_exact_red, st, deals=16, training_frame=frame)
    assert rep_exact["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_exact["planned_tap"]["label"] == "実行する"

    # Negative 1: missing price on an affordable option (コスト値- 20P or 集中+ 40P at PP 43) must fail closed.
    for bad_kwargs in (
        {"price_left": None},
        {"price_right": None},
    ):
        v_bad = _make_w17_hitokokyu_picker_view(p_points=43, **bad_kwargs)
        rep_bad = produce.scout_scene(v_bad, st, deals=16, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["reason"] == "training price or label not corroborated"

    # Negative 2: once PP >= 70 makes 元気追加 affordable, missing its price must fail closed.
    st_rich = _make_w17_hitokokyu_state(p_points=70)
    v_rich_missing = _make_w17_hitokokyu_picker_view(p_points=70, price_mid=None)
    rep_rich = produce.scout_scene(v_rich_missing, st_rich, deals=16, training_frame=frame)
    assert rep_rich["planned_tap"] is None
    assert rep_rich["recommendation"]["best"]["reason"] == "training price or label not corroborated"

    # Negative 3: wrong OCR price on an unaffordable option (e.g. "40" instead of "70") must fail closed.
    v_wrong_price = _make_w17_hitokokyu_picker_view(p_points=43, price_mid="40")
    rep_wrong = produce.scout_scene(v_wrong_price, st, deals=16, training_frame=frame)
    assert rep_wrong["planned_tap"] is None
    assert rep_wrong["recommendation"]["best"]["reason"] == "training price or label not corroborated"

    # Negative 4: missing or mismatched label on an unaffordable option must fail closed.
    for bad_label in (None, "元気+"):
        v_bad_lbl = _make_w17_hitokokyu_picker_view(p_points=43, mid_label=bad_label, price_mid=None)
        rep_bad_lbl = produce.scout_scene(v_bad_lbl, st, deals=16, training_frame=frame)
        assert rep_bad_lbl["planned_tap"] is None
        assert rep_bad_lbl["recommendation"]["best"]["reason"] == "training price or label not corroborated"

    training.clear_rank_cache()


def test_w17_rainbow_dreamer_preview_matches_unchanged_eot_trigger():
    """Replay Run #12 W17 特別指導 (`虹色ドリーマー+` -> `好印象+` `-70 P`):
    the live game preview grows only the direct play effect (`好印象+4 -> +7`)
    and leaves the persistent ExamStatusEnchant EoT trigger (`好印象+3`) unchanged."""
    v = View(
        [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
            El("button", (0.0593, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "好印象+ ?", "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.2593, 0.0719, 0.0907, 0.0323), "-70"),
            El("text", (0.5056, 0.0698, 0.1074, 0.0344), "355"),
            El("text", (0.2611, 0.1302, 0.3111, 0.0281), "虹色ドリーマー+"),
            El("text", (0.3407, 0.1698, 0.063, 0.024), "😊"),
            El("text", (0.3833, 0.1698, 0.1685, 0.025), "好印象+4"),
            El("text", (0.2907, 0.1969, 0.363, 0.0271), "以降、ターン終了時、"),
            El("text", (0.7204, 0.1958, 0.1537, 0.0281), "好印象が"),
            El("text", (0.263, 0.226, 0.2148, 0.025), "3以上の場合、"),
            El("text", (0.5481, 0.226, 0.1574, 0.025), "好印象+3"),
            El("text", (0.2667, 0.2562, 0.3667, 0.0208), "重複不可レッスン中1回"),
            El("text", (0.263, 0.3625, 0.3111, 0.0271), "虹色ドリーマー+"),
            El("text", (0.3407, 0.401, 0.0667, 0.025), "😊"),
            El("text", (0.3852, 0.399, 0.1667, 0.0281), "好印象+7"),
            El("text", (0.2926, 0.4281, 0.3574, 0.0271), "以降、ターン終了時、"),
            El("text", (0.7241, 0.4292, 0.15, 0.025), "好印象が"),
            El("text", (0.2593, 0.4531, 0.2167, 0.0312), "3以上の場合、"),
            El("text", (0.5463, 0.4573, 0.1593, 0.025), "好印象+3"),
            El("text", (0.2648, 0.4865, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.5938, 0.2963, 0.0177), "カスタマイズメニュー"),
            El("text", (0.1259, 0.6104, 0.1333, 0.0219), "あと1回"),
            El("text", (0.4352, 0.6125, 0.1407, 0.0208), "あと1回"),
            El("text", (0.1852, 0.6781, 0.0574, 0.024), "20"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "70"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "虹色ドリーマー+", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "虹色ドリーマー+", tile_class="card"),
        ],
        1798189042.2,
    )
    header = next(e for e in v.elements if e.text == "カスタマイズメニュー")
    previews = sorted((e for e in v.all("tile") if e.tile_class == "card"), key=lambda e: e.centre[1])
    base_lines = ["好印象+4", "以降、ターン終了時、好印象が3以上の場合、好印象+3"]
    fixed_lines = ["好印象+7", "以降、ターン終了時、好印象が3以上の場合、好印象+3"]
    buggy_lines = ["好印象+7", "以降、ターン終了時、好印象が3以上の場合、好印象+6"]

    assert training._changed_preview(v, previews[1], "虹色ドリーマー+", base_lines, fixed_lines, header.box[1]) is True
    assert training._changed_preview(v, previews[1], "虹色ドリーマー+", base_lines, buggy_lines, header.box[1]) is False


def test_w17_rainbow_dreamer_stale_master_variant_resume_returns_to_grid(tmp_path, monkeypatch):
    """Replay Run #12 W17 `resume_campaign` stop (`20261225-084421-初-legend-葛城リーリヤ_白線_`):
    when a parked unpaid preview (`chosen == 2`) has a saved `select_custom_option` variant whose
    master `effects` changed (e.g. Wave 41B `虹色ドリーマー+` `[0, 1]` `好印象+6 -> 好印象+3`),
    `_restore_training_menu` restores into `tokubetsu_stale_preview=True` (no spend authority)
    and `scout_scene` taps `一覧に戻る` (`cancel_custom_picker`, `re_evaluate=True`) to re-rank
    all cards on the grid under current master data.

    Confirmation modals (`chosen == 3`), cost/pick_counts mismatches, and missing `一覧に戻る`
    controls must still fail closed with `ValueError("training option changed")`."""
    def _parked_view(ts: float, *, include_back: bool = True) -> View:
        els = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
            El("button", (0.0593, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "好印象+ ?", "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
            El("text", (0.2593, 0.0719, 0.0907, 0.0323), "-70"),
            El("text", (0.5056, 0.0698, 0.1074, 0.0344), "355"),
            El("text", (0.2611, 0.1302, 0.3111, 0.0281), "虹色ドリーマー+"),
            El("text", (0.2963, 0.1729, 0.0352, 0.0198), "↓"),
            El("text", (0.3407, 0.1698, 0.063, 0.024), "😊"),
            El("text", (0.3833, 0.1698, 0.1685, 0.025), "好印象+4"),
            El("text", (0.2907, 0.1969, 0.363, 0.0271), "以降、ターン終了時、"),
            El("text", (0.7204, 0.1958, 0.1537, 0.0281), "好印象が"),
            El("text", (0.263, 0.226, 0.2148, 0.025), "3以上の場合、"),
            El("text", (0.5481, 0.226, 0.1574, 0.025), "好印象+3"),
            El("text", (0.2667, 0.2562, 0.3667, 0.0208), "重複不可レッスン中1回"),
            El("text", (0.263, 0.3625, 0.3111, 0.0271), "虹色ドリーマー+"),
            El("text", (0.3407, 0.401, 0.0667, 0.025), "😊"),
            El("text", (0.3852, 0.399, 0.1667, 0.0281), "好印象+7"),
            El("text", (0.2926, 0.4281, 0.3574, 0.0271), "以降、ターン終了時、"),
            El("text", (0.7241, 0.4292, 0.15, 0.025), "好印象が"),
            El("text", (0.2593, 0.4531, 0.2167, 0.0312), "3以上の場合、"),
            El("text", (0.5463, 0.4573, 0.1593, 0.025), "好印象+3"),
            El("text", (0.2648, 0.4865, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.35, 0.5917, 0.3, 0.0208), "カスタマイズメニュー"),
            El("text", (0.1259, 0.6104, 0.1333, 0.0219), "あと1回"),
            El("text", (0.4352, 0.6125, 0.1444, 0.0208), "あと1回"),
            El("text", (0.1852, 0.6781, 0.0574, 0.024), "20"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "70"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "虹色ドリーマー+", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "虹色ドリーマー+", tile_class="card"),
        ]
        if include_back:
            els.append(El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"))
        return View(els, ts)

    stale_variant = {
        "effects": [
            {"kind": "value", "line": "好印象+4", "to": "好印象+7"},
            {
                "kind": "value",
                "line": "以降、ターン終了時、好印象が3以上の場合、好印象+3",
                "to": "以降、ターン終了時、好印象が3以上の場合、好印象+6",
            },
        ],
        "source": "master",
        "picks": ["好印象+"],
        "pick_counts": [0, 1],
    }

    def _save_run(
        run_id: str,
        *,
        variant: dict = stale_variant,
        cost: int = 70,
        include_confirm: bool = False,
    ) -> None:
        runs_dir = tmp_path / "produce" / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        st = produce.ProduceState(
            run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
        )
        st.campaign_origin = run_id
        st.week = 17
        st.total_weeks = 18
        st.midterm_week = 10
        st.final_visit_confirmed = True
        st.p_points = 355
        st.deck = ["虹色ドリーマー+", "ラブリーウインク+"]
        history = [
            {
                "screen": "week_schedule",
                "week": 17,
                "p_points": 355,
                "planned_tap": {"label": "特別指導", "point": [0.614, 0.782], "reason": "confirm schedule action"},
                "recommendation": {"best": {"kind": "schedule", "action": "特別指導"}},
            },
            {
                "screen": "consult",
                "week": 17,
                "p_points": 355,
                "planned_tap": {"label": "虹色ドリーマー+", "point": [0.8333, 0.67705], "reason": "select"},
                "recommendation": {
                    "best": {
                        "kind": "select_custom_card",
                        "target": "虹色ドリーマー+",
                        "option": "好印象+",
                        "step_label": "好印象+",
                        "cost": cost,
                        "slot": [8, 7],
                    }
                },
            },
            {
                "screen": "consult",
                "week": 17,
                "p_points": 355,
                "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785], "reason": "open"},
                "recommendation": {
                    "best": {
                        "kind": "tap_customize",
                        "target": "虹色ドリーマー+",
                        "slot": [8, 7],
                        "option": "好印象+",
                        "step_label": "好印象+",
                        "cost": cost,
                    }
                },
            },
            {
                "screen": "consult",
                "week": 17,
                "p_points": 355,
                "planned_tap": {"label": "好印象+", "point": [0.50005, 0.6635], "reason": "preview"},
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": "虹色ドリーマー+",
                        "option": "好印象+",
                        "step_label": "好印象+",
                        "cost": cost,
                        "variant": variant,
                    }
                },
            },
        ]
        if include_confirm:
            history.append(
                {
                    "screen": "consult",
                    "week": 17,
                    "p_points": 355,
                    "planned_tap": {"label": "実行する", "point": [0.6898, 0.8469], "reason": "review"},
                    "recommendation": {
                        "best": {
                            "kind": "tap_customize_confirm",
                            "target": "虹色ドリーマー+",
                            "option": "好印象+",
                            "step_label": "好印象+",
                            "cost": cost,
                            "variant": variant,
                        }
                    },
                }
            )
        st.history = history
        saved = st.to_dict()
        saved["status"] = "stopped"
        (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    # Positive: unpaid preview with stale master effects restores into stale-preview mode
    # and scout_scene cleanly returns to the card grid via 一覧に戻る (`re_evaluate=True`).
    run_id = "20261225-084421-stale-master"
    _save_run(run_id)
    v1, v2 = _parked_view(1798189042.2), _parked_view(1798189043.4)
    resumed = produce.ProduceState(
        "resumed",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2))
    assert resumed.tokubetsu_target_card == "虹色ドリーマー+"
    assert resumed.tokubetsu_selected_slot == [8, 7]
    assert resumed.tokubetsu_target_option is None
    assert resumed.tokubetsu_pending_variant is None
    assert resumed.tokubetsu_pending_cost is None
    assert resumed.tokubetsu_stale_preview is True

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    guard = ProduceGuard()
    rep = produce.scout_scene(v2, resumed, deals=16, guard=guard, training_frame=frame)
    best = rep["recommendation"]["best"]
    assert best["kind"] == "cancel_custom_picker"
    assert best["target"] == "虹色ドリーマー+"
    assert best["re_evaluate"] is True
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v2, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Recording this re-evaluation cancel must NOT mark 虹色ドリーマー+ as declined.
    resumed.history.append(
        {
            "screen": "consult",
            "week": 17,
            "p_points": 355,
            "planned_tap": rep["planned_tap"],
            "recommendation": rep["recommendation"],
        }
    )
    assert "虹色ドリーマー+" not in training.declined_targets(resumed)

    # Negative 1: missing 一覧に戻る button on the parked preview must fail closed.
    v1_no_back, v2_no_back = _parked_view(1798189042.2, include_back=False), _parked_view(1798189043.4, include_back=False)
    with pytest.raises(ValueError, match="training option changed"):
        produce._restore_training_menu(
            tmp_path,
            produce.ProduceState("r-noback", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            run_id,
            (v1_no_back, v2_no_back),
        )

    # Negative 2: confirmation modal (chosen == 3) with stale variant must still fail closed.
    run_modal = "20261225-084421-stale-modal"
    _save_run(run_modal, include_confirm=True)
    modal_v1 = View(
        [
            El("text", (0.2, 0.2, 0.6, 0.04), "カスタマイズ実行確認"),
            El("button", (0.5, 0.7, 0.3, 0.06), "実行する", "primary"),
        ],
        1798189042.2,
    )
    modal_v2 = View(list(modal_v1.elements), 1798189043.4)
    monkeypatch.setattr("gk.agent.training_debit.present", lambda _v: True)
    with pytest.raises(ValueError, match="training option changed"):
        produce._restore_training_menu(
            tmp_path,
            produce.ProduceState("r-modal", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            run_modal,
            (modal_v1, modal_v2),
        )
    monkeypatch.undo()

    # Negative 3: mismatched pick_counts or cost must still fail closed.
    bad_picks = dict(stale_variant, pick_counts=[1, 0])
    run_bad_picks = "20261225-084421-bad-picks"
    _save_run(run_bad_picks, variant=bad_picks)
    with pytest.raises(ValueError, match="training option changed"):
        produce._restore_training_menu(
            tmp_path,
            produce.ProduceState("r-picks", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            run_bad_picks,
            (v1, v2),
        )

    run_bad_cost = "20261225-084421-bad-cost"
    _save_run(run_bad_cost, cost=40)
    with pytest.raises(ValueError, match="training option changed"):
        produce._restore_training_menu(
            tmp_path,
            produce.ProduceState("r-cost", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            run_bad_cost,
            (v1, v2),
        )


def test_w9_post_receipt_max_custom_returns_to_list_and_fails_closed(tmp_path, monkeypatch):
    """Wave 53C: replay Run #14 W9 `特別指導` (`シュプレヒコール+` after `スキルカード強化追加` 70P).

    After `ack_custom_receipt` dismisses the completion banner, the game stays on the card's
    customization picker with both options at `カスタマイズ上限`, `実行する` dim, and `あと1枚` /
    `一覧に戻る` ready. PP-OCR reads the bullet + inline upgrade icon on the newly added 5th line
    as `🌟手札をすべてû！` + `レッスン中強化`. Stripping Unicode symbol/emoji icon glyphs in
    `_preview_matches` verifies the customized card and returns to the training list via `一覧に戻る`
    (both live-step and after `campaign_state.restore()`), while keeping unpaid pending debits,
    active `実行する`, unconfirmed receipts, fee overlays, and wrong effect lines fail-closed.
    """
    import copy

    from gk.agent import campaign_state

    def _run14_w9_view(
        ts: float = 1798273189.83,
        *,
        execute_state: str = "dim",
        fifth_line_left: str = "🌟手札をすべてû！",
        fifth_line_right: str = "レッスン中強化",
        param_line: str = "パラメータ+6",
        extra_elements: list[El] = (),
    ) -> View:
        els = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "340", "dim"),
            El("button", (0.0593, 0.6281, 0.2741, 0.0708), "集中コスト値- ? 40", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "スキルカード強化 追加 P 70", "dim"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.213, 0.7844, 0.1667, 0.0396), "あと1枚", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0625), "実行する", execute_state),
            El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
            El("text", (0.2648, 0.1313, 0.3444, 0.0271), "シュプレヒコール+"),
            El("text", (0.3278, 0.1677, 0.1704, 0.0281), "集中消費2"),
            El("text", (0.2722, 0.1635, 0.0667, 0.0375), "M", badge=True),
            El("text", (0.2907, 0.1979, 0.2593, 0.025), param_line),
            El("text", (0.2981, 0.2292, 0.0333, 0.0187), "↓"),
            El("text", (0.3352, 0.2229, 0.2574, 0.0302), "好調3ターン"),
            El("text", (0.2907, 0.2521, 0.5278, 0.0281), "スキルカード使用数追加+1"),
            El("text", (0.2944, 0.2833, 0.3167, 0.024), fifth_line_left),
            El("text", (0.587, 0.2802, 0.2519, 0.0271), fifth_line_right),
            El("text", (0.2611, 0.3104, 0.1444, 0.025), "重複不可"),
            El("text", (0.2815, 0.4562, 0.4352, 0.0208), "メニューを選択してください"),
            El("text", (0.3537, 0.5938, 0.2926, 0.0177), "カスタマイズメニュー"),
            El("text", (0.0722, 0.6969, 0.2556, 0.0208), "カスタマイズ上限"),
            El("text", (0.3722, 0.6969, 0.2556, 0.0208), "カスタマイズ上限"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "シュプレヒコール", tile_class="card"),
            *extra_elements,
        ]
        return View(els, ts)

    variant = {
        "effects": [{"kind": "add", "to": "手札をすべてレッスン中強化", "after": "スキルカード使用数追加+1"}],
        "source": "master",
        "picks": ["スキルカード強化追加"],
        "pick_counts": [0, 1],
    }

    def _make_state(run_id: str = "run14-w9", *, with_target: bool = True) -> produce.ProduceState:
        st = produce.ProduceState(
            run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        st.campaign_origin = run_id
        st.week = 9
        st.total_weeks = 18
        st.midterm_week = 10
        st.stamina = 45
        st.max_stamina = 45
        st.p_points = 340
        st.deck = ["シュプレヒコール+", "エキサイト+", "楽観的+"]
        st.custom_cards = {"シュプレヒコール+": copy.deepcopy(variant)}
        st.custom_card_slots = {"シュプレヒコール+": [2, 6]}
        st.custom_receipts = {
            "シュプレヒコール+": {"variant": copy.deepcopy(variant), "slot": [2, 6], "copies": 1}
        }
        st.tokubetsu_customize_count = 1
        if with_target:
            st.tokubetsu_target_card = "シュプレヒコール+"
            st.tokubetsu_selected_slot = [2, 6]
        st.history = [
            {
                "step": 268,
                "screen": "consult",
                "week": 9,
                "p_points": 340,
                "planned_tap": {
                    "label": "シュプレヒコール+をカスタマイズしました",
                    "point": [0.49075, 0.77085],
                    "reason": "advance verified training result",
                },
                "recommendation": {
                    "best": {
                        "kind": "ack_custom_receipt",
                        "target": "シュプレヒコール+",
                        "cost": 70,
                        "balance": 340,
                        "reason": "training completed",
                    }
                },
            },
            {
                "step": 270,
                "screen": "consult",
                "week": 9,
                "p_points": 340,
                "planned_tap": None,
                "recommendation": {
                    "best": {"kind": "wait_training_grid", "reason": "training original level changed"}
                },
            },
        ]
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    v = _run14_w9_view()
    guard = ProduceGuard()

    # Positive 1 (live step): plans tapping 一覧に戻る and passes ProduceGuard.check_tap.
    st_live = _make_state(with_target=True)
    rep_live = produce.scout_scene(v, st_live, deals=16, guard=guard, training_frame=frame)
    best_live = rep_live["recommendation"]["best"]
    assert best_live["kind"] == "cancel_custom_picker"
    assert best_live["target"] == "シュプレヒコール+"
    assert best_live["reason"] == "verified maximum levels on this card"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "一覧に戻る"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.29725, 0.84795], abs=1e-4)
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # Positive 2 (post-restore resume): campaign_state.restore clears tokubetsu_target_card,
    # plan_menu recovers it from step 268 ack_custom_receipt, and scout_scene taps 一覧に戻る.
    run_id = "20261226-074216-run14-w9-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_target=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState("resumed-run14")
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "cancel_custom_picker"
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # Negative 1: unpaid pending debit must NOT blindly tap 一覧に戻る.
    st_pending = _make_state(with_target=True)
    st_pending.tokubetsu_pending_cost = 70
    st_pending.tokubetsu_pending_variant = copy.deepcopy(variant)
    rep_pending = produce.scout_scene(v, st_pending, deals=16, guard=guard, training_frame=frame)
    assert rep_pending["planned_tap"] is None
    assert rep_pending["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_pending["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Negative 2: active primary 実行する must NOT tap 一覧に戻る.
    rep_active = produce.scout_scene(
        _run14_w9_view(execute_state="primary"), _make_state(with_target=True), deals=16, guard=guard, training_frame=frame
    )
    assert rep_active["planned_tap"] is None
    assert rep_active["recommendation"]["best"]["reason"] == "await completed training menu"

    # Negative 3: unconfirmed custom_receipts must NOT tap 一覧に戻る.
    st_unconfirmed = _make_state(with_target=True)
    st_unconfirmed.custom_receipts.clear()
    rep_unconfirmed = produce.scout_scene(v, st_unconfirmed, deals=16, guard=guard, training_frame=frame)
    assert rep_unconfirmed["planned_tap"] is None
    assert rep_unconfirmed["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Negative 4: mismatched fee badge (-40P when ack_custom_receipt.cost == 70) must NOT tap 一覧に戻る.
    v_fee = _run14_w9_view(extra_elements=[El("text", (0.2593, 0.0719, 0.0907, 0.0323), "-40P")])
    rep_fee = produce.scout_scene(v_fee, _make_state(with_target=True), deals=16, guard=guard, training_frame=frame)
    assert rep_fee["planned_tap"] is None
    assert rep_fee["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Negative 5: wrong digit, wrong kanji, or stray uppercase ASCII in preview must still fail closed.
    for bad_view in (
        _run14_w9_view(param_line="🌟パラメータ+7"),
        _run14_w9_view(fifth_line_right="レッスン中削除"),
        _run14_w9_view(fifth_line_left="🌟手札をすべてA！"),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_target=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["reason"] == "training original level changed"


def test_run15_w17_wakuwaku_preview_matches_inline_icons_and_resumes_fail_closed(monkeypatch, tmp_path):
    """Wave 55D: exact Live Run #15 W17 `ワクワクが止まらない+` -> `開始時手札に入る` (-70P)
    preview must verify on live and post-restore resume while keeping wrong digits, effects,
    uppercase ASCII, debits, and uncorroborated resume contexts strictly fail-closed."""
    import copy
    from gk.agent import campaign_state, training_debit

    def _run15_w17_view(
        *,
        fee_text: str = "-70",
        first_effect: str = "レッスン開始時手札に入る",
        second_effect: str = "'やる気+5",
        third_right: str = "Mメンタルスキルカード使用",
        fourth_right: str = "今ゃる気+1",
    ) -> View:
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "710", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "やる気+ ? 40", "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.4093, 0.0385, 0.1907, 0.0292), "32/44"),
            El("text", (0.263, 0.1281, 0.4241, 0.0302), "ワクワクが止まらない+"),
            El("text", (0.3352, 0.1677, 0.2185, 0.0281), "やる気+5"),
            El("text", (0.2907, 0.1948, 0.6148, 0.0302), "以降、メンタルスキルカド使用"),
            El("text", (0.263, 0.225, 0.0611, 0.026), "時、"),
            El("text", (0.337, 0.224, 0.213, 0.0281), "ゃる気+1"),
            El("text", (0.2667, 0.2562, 0.3667, 0.0208), "重複不可レッスン中1回"),
            El("text", (0.263, 0.3604, 0.4259, 0.0292), "ワクワクが止まらない+"),
            El("text", (0.2685, 0.4021, 0.4019, 0.024), first_effect, badge=True),
            El("text", (0.337, 0.4292, 0.2148, 0.025), second_effect),
            El("text", (0.2, 0.4552, 0.0444, 0.0187), "3"),
            El("text", (0.2926, 0.4583, 0.1574, 0.0219), "★以降、"),
            El("text", (0.4333, 0.4573, 0.4704, 0.024), third_right),
            El("text", (0.263, 0.4844, 0.0815, 0.0271), "時、"),
            El("text", (0.3241, 0.4833, 0.2259, 0.0271), fourth_right),
            El("text", (0.2648, 0.5135, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.1259, 0.6125, 0.1352, 0.0208), "あと1回"),
            El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと1回"),
            El("text", (0.737, 0.6104, 0.137, 0.025), "あと2回"),
            El("text", (0.0574, 0.6396, 0.2778, 0.0281), "開始時手札に入る"),
            El("text", (0.113, 0.6823, 0.0241, 0.0156), "P"),
            El("text", (0.1889, 0.6792, 0.0519, 0.0219), "70"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "20"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ワクワクが止まらない", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ワクワクが止まらない", tile_class="card"),
        ]
        if fee_text:
            elements.append(El("text", (0.2593, 0.0729, 0.0907, 0.0312), fee_text))
        return View(elements, 1798290212.0)

    # 1. Unit-level checks for group_preview_rows and strip_leading_stat_icon.
    same_row_pair = [
        El("text", (0.263, 0.4844, 0.0815, 0.0271), "時、"),
        El("text", (0.3241, 0.4833, 0.2259, 0.0271), "今ゃる気+1"),
    ]
    grouped = training.group_preview_rows(same_row_pair)
    assert [[e.text for e in row] for row in grouped] == [["時、", "今ゃる気+1"]]

    assert training.strip_leading_stat_icon("Mメンタルスキルカード使用") == "メンタルスキルカード使用"
    assert training.strip_leading_stat_icon("Aアクティブスキルカード使用") == "アクティブスキルカード使用"
    assert training.strip_leading_stat_icon("Tトラブルカードが2枚以上") == "トラブルカードが2枚以上"
    for untouched in (
        "非メンタルスキルカード使用",
        "非アクティブスキルカード使用",
        "非トラブルカード",
        "2メンタルスキルカード使用",
        "Pメンタルスキルカード使用",
        "+メンタルスキルカード使用",
    ):
        assert training.strip_leading_stat_icon(untouched) == untouched

    variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }

    def _make_state(run_id: str = "run15-w17", *, with_live_context: bool = True, with_slot_history: bool = True):
        history = []
        if with_slot_history:
            history.extend([
                {
                    "step": 220,
                    "screen": "consult",
                    "week": 17,
                    "p_points": 710,
                    "dry_run": False,
                    "planned_tap": {"label": "ワクワクが止まらない", "point": [0.1667, 0.5521]},
                    "recommendation": {
                        "best": {
                            "kind": "select_custom_card",
                            "target": "ワクワクが止まらない+",
                            "option": "開始時手札に入る",
                            "step_label": "開始時手札に入る",
                            "cost": 70,
                            "slot": [2, 6],
                        }
                    },
                },
                {
                    "step": 221,
                    "screen": "consult",
                    "week": 17,
                    "p_points": 710,
                    "dry_run": False,
                    "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.8479]},
                    "recommendation": {
                        "best": {
                            "kind": "tap_customize",
                            "target": "ワクワクが止まらない+",
                            "slot": [2, 6],
                            "option": "開始時手札に入る",
                            "step_label": "開始時手札に入る",
                            "cost": 70,
                        }
                    },
                },
            ])
        history.append({
            "step": 222,
            "screen": "consult",
            "week": 17,
            "p_points": 710,
            "dry_run": False,
            "planned_tap": {"label": "開始時手札に入る", "point": [0.1972, 0.6531]},
            "recommendation": {
                "best": {
                    "kind": "select_custom_option",
                    "target": "ワクワクが止まらない+",
                    "option": "開始時手札に入る",
                    "step_label": "開始時手札に入る",
                    "cost": 70,
                    "variant": copy.deepcopy(variant),
                    "delta_vs_base": 1091.81,
                }
            },
        })
        st = produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="花海佑芽【The Rolling Riceball】",
            plan="ロジック",
            dry_run=False,
            week=17,
            p_points=710,
            stamina=32,
            max_stamina=44,
            stats={"vo": 1050, "da": 950, "vi": 950},
            deck=["ワクワクが止まらない+", "届いて！+"],
            drinks=[],
            items=[],
            tokubetsu_customize_count=1,
            tokubetsu_target_card="ワクワクが止まらない+" if with_live_context else None,
            tokubetsu_selected_slot=[2, 6] if with_live_context else None,
            tokubetsu_target_option="開始時手札に入る" if with_live_context else None,
            tokubetsu_pending_cost=70 if with_live_context else None,
            tokubetsu_pending_variant=copy.deepcopy(variant) if with_live_context else None,
            history=history,
        )
        return st

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 1091.81 if (card_name == "ワクワクが止まらない+" and s["option_label"] == "開始時手札に入る") else 200.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 16000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.7,
                "se": 50.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, _el, **_kw: True)
    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v = _run15_w17_view()
    guard = ProduceGuard()

    # 2. Positive live step: verifies preview and plans tapping 実行する.
    rep_live = produce.scout_scene(v, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    best_live = rep_live["recommendation"]["best"]
    assert best_live["kind"] == "tap_customize_confirm"
    assert best_live["target"] == "ワクワクが止まらない+"
    assert best_live["option"] == "開始時手札に入る"
    assert best_live["cost"] == 70
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Positive post-restore resume: restore() clears ephemeral tokubetsu_* fields,
    # plan_menu recovers them from prior_history, and scout_scene plans tapping 実行する.
    run_id = "20261226-123655-run15-w17-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_live_context=False, with_slot_history=True)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState("resumed-run15", scenario="初", difficulty="legend", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    assert restored.tokubetsu_pending_cost is None
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Receipt cleanup also merges the wrapped inline-icon fragments cleanly.
    receipt_view = View([e for e in v.elements if e.box[1] >= 0.35 and e.box[1] < 0.55], v.ts)
    cleaned_receipt = training_debit.receipt_lines(receipt_view)
    assert "以降、メンタルスキルカード使用時、やる気+1" in [e.text for e in cleaned_receipt.elements if e.kind == "text"]

    # 5. Negative fail-closed checks: wrong digit, wrong effect, extra ASCII, wrong debit.
    for bad_view in (
        _run15_w17_view(fourth_right="今ゃる気+2"),
        _run15_w17_view(second_effect="'やる気+6"),
        _run15_w17_view(third_right="Aアクティブスキルカード使用"),
        _run15_w17_view(third_right="MMメンタルスキルカード使用"),
        _run15_w17_view(third_right="Pメンタルスキルカード使用"),
        _run15_w17_view(first_effect="レッスン中強化"),
        _run15_w17_view(fee_text="-40"),
        _run15_w17_view(fee_text=""),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # 6. Negative resume: missing slot provenance in prior history must fail closed.
    st_no_slot = _make_state("run15-no-slot", with_live_context=False, with_slot_history=False)
    rep_no_slot = produce.scout_scene(v, st_no_slot, deals=16, guard=guard, training_frame=frame)
    assert rep_no_slot["planned_tap"] is None
    assert rep_no_slot["recommendation"]["best"]["reason"] == "training picker lacks a matching prior selection"


def test_run15_w17_wakuwaku_second_custom_short_cardtype_icon_prefix_and_resume(monkeypatch, tmp_path):
    """Wave 55F: exact Live Run #15 W17 `ワクワクが止まらない+` -> `やる気+` (-40P) after
    `開始時手札に入る` must verify `_verified_current` when PP-OCR drops chars from
    `メンタルスキルカード使用` (`以降、Mメンタルスルカド使用` + `時、` + `'やる気+1`),
    both live and post-`restore()`, while keeping fail-closed negative guards intact."""
    import copy
    from gk.agent import campaign_state, supply

    def _run15_w17_second_view(
        *,
        top_third_line: str = "以降、Mメンタルスルカド使用",
        top_fourth_right: str = "'やる気+1",
        fee_text: str = "-40",
    ) -> View:
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "640", "dim"),
            El("button", (0.05, 0.6229, 0.2944, 0.0958), "開始時手札に入る 70", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "やる気+ ?", "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.4463, 0.0396, 0.1537, 0.0292), "32/44"),
            El("text", (0.263, 0.1281, 0.4259, 0.0302), "ワクワクが止まらない+"),
            El("text", (0.2704, 0.1698, 0.4, 0.024), "レッスン開始時手札に入る", badge=True),
            El("text", (0.287, 0.1958, 0.2648, 0.0281), "ゃる気+5"),
            El("text", (0.2889, 0.224, 0.6167, 0.0271), top_third_line),
            El("text", (0.2648, 0.2531, 0.0778, 0.0271), "時、"),
            El("text", (0.337, 0.2542, 0.213, 0.025), top_fourth_right),
            El("text", (0.263, 0.2802, 0.3741, 0.0271), "重複不可レッスン中1回"),
            El("text", (0.263, 0.3604, 0.4259, 0.0292), "ワクワクが止まらない+"),
            El("text", (0.2685, 0.4021, 0.4019, 0.024), "レッスン開始時手札に入る", badge=True),
            El("text", (0.337, 0.4292, 0.2148, 0.025), "'やる気+6"),
            El("text", (0.1963, 0.4531, 0.0481, 0.0208), "3"),
            El("text", (0.2907, 0.4562, 0.6148, 0.0271), "以降、Mメンタルスキルカード使用"),
            El("text", (0.2648, 0.4844, 0.0796, 0.0271), "時、"),
            El("text", (0.3241, 0.4833, 0.2259, 0.0271), "今ゃる気+1"),
            El("text", (0.2648, 0.5135, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと1回"),
            El("text", (0.737, 0.6115, 0.137, 0.0219), "あと2回"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "20"),
            El("text", (0.7963, 0.6802, 0.0519, 0.0208), "40"),
            El("text", (0.0704, 0.6969, 0.2537, 0.0208), "カスタマイズ上限"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ワクワクが止まらない", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ワクワクが止まらない", tile_class="card"),
        ]
        if fee_text:
            elements.append(El("button", (0.2352, 0.075, 0.1519, 0.0292), fee_text, "secondary"))
        return View(elements, 1798294482.0)

    # 1. Unit-level checks for shortened card-type icon prefixes, protected prefixes, and effect_matches.
    assert training.strip_leading_stat_icon("Mメンタルスルカド使用") == "メンタルスルカド使用"
    assert training.strip_inline_stat_icons("以降、Mメンタルスルカド使用") == "以降、メンタルスルカド使用"
    assert training.strip_inline_stat_icons("以降、Aアクティブスルカド使用") == "以降、アクティブスルカド使用"
    assert training.strip_inline_stat_icons("以降、Tトラブルカドが2枚以上") == "以降、トラブルカドが2枚以上"
    for untouched in (
        "非メンタルスルカド使用",
        "非アクティブスルカド使用",
        "非トラブルカド",
        "以降の5ターンの間、ターン開始時、非強気状態の場合、強気に変更",
        "2メンタルスルカド使用",
        "Pメンタルスルカド使用",
        "+メンタルスルカド使用",
        "以降、MMメンタルスルカド使用",
    ):
        assert training.strip_inline_stat_icons(untouched) == untouched

    assert supply.effect_matches("以降、メンタルスルカド使用時、やる気+1", "以降、メンタルスキルカード使用時、やる気+1")
    assert not supply.effect_matches("以降、Mメンタルスルカド使用時、やる気+1", "以降、メンタルスキルカード使用時、やる気+1")
    assert not supply.effect_matches("以降、メンタルスカド使用時、やる気+1", "以降、メンタルスキルカード使用時、やる気+1")
    assert not supply.effect_matches("以降、メンタルスルカド使用時、やる気+2", "以降、メンタルスキルカード使用時、やる気+1")

    base_variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }
    next_variant = {
        "effects": [
            {"kind": "change", "line": "やる気+5", "to": "レッスン開始時手札に入る"},
            {"kind": "add", "to": "やる気+6", "after": "レッスン開始時手札に入る"},
        ],
        "source": "master",
        "picks": ["開始時手札に入る + やる気+ Lv1"],
        "pick_counts": [1, 0, 1],
    }

    def _make_state(run_id: str = "run15-w17-second", *, with_live_context: bool = True):
        history = [
            {
                "step": 3,
                "screen": "consult",
                "week": 17,
                "p_points": 640,
                "dry_run": False,
                "planned_tap": {"label": "ワクワクが止まらない+をカスタマイズしました", "point": [0.49265, 0.7724]},
                "recommendation": {
                    "best": {
                        "kind": "ack_custom_receipt",
                        "target": "ワクワクが止まらない+",
                        "cost": 70,
                        "balance": 640,
                        "reason": "training completed",
                    }
                },
            },
            {
                "step": 5,
                "screen": "consult",
                "week": 17,
                "p_points": 640,
                "dry_run": False,
                "planned_tap": {"label": "やる気+", "point": [0.80275, 0.6521]},
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": "ワクワクが止まらない+",
                        "option": "やる気+",
                        "step_label": "やる気+ Lv1",
                        "cost": 40,
                        "variant": copy.deepcopy(next_variant),
                        "delta_vs_base": 990.67,
                    }
                },
            },
        ]
        return produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="花海佑芽【The Rolling Riceball】",
            plan="ロジック",
            dry_run=False,
            week=17,
            p_points=640,
            stamina=32,
            max_stamina=44,
            stats={"vo": 1823, "da": 1372, "vi": 1116},
            deck=["ワクワクが止まらない+", "届いて！+"],
            drinks=[],
            items=[],
            custom_cards={"ワクワクが止まらない+": copy.deepcopy(base_variant)},
            custom_card_slots={"ワクワクが止まらない+": [2, 6]},
            custom_receipts={
                "ワクワクが止まらない+": {
                    "variant": copy.deepcopy(base_variant),
                    "slot": [2, 6],
                    "copies": 1,
                }
            },
            tokubetsu_customize_count=2,
            tokubetsu_target_card="ワクワクが止まらない+" if with_live_context else None,
            tokubetsu_selected_slot=[2, 6] if with_live_context else None,
            tokubetsu_target_option="やる気+" if with_live_context else None,
            tokubetsu_pending_cost=40 if with_live_context else None,
            tokubetsu_pending_variant=copy.deepcopy(next_variant) if with_live_context else None,
            history=history,
        )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 990.67 if (card_name == "ワクワクが止まらない+" and s["option_label"] == "やる気+") else 100.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 16000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.83,
                "se": 50.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, _el, **_kw: True)
    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v = _run15_w17_second_view()
    guard = ProduceGuard()

    # 2. Positive live step: verifies _verified_current and plans tapping 実行する.
    rep_live = produce.scout_scene(v, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    best_live = rep_live["recommendation"]["best"]
    assert best_live["kind"] == "tap_customize_confirm"
    assert best_live["target"] == "ワクワクが止まらない+"
    assert best_live["option"] == "やる気+"
    assert best_live["cost"] == 40
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Positive post-restore resume: restore() + plan_menu recovers context and plans tapping 実行する.
    run_id = "20261226-141354-run15-w17-second-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_live_context=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState("resumed-run15-second", scenario="初", difficulty="legend", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    assert restored.tokubetsu_pending_cost is None
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_resumed["recommendation"]["best"]["option"] == "やる気+"
    assert rep_resumed["recommendation"]["best"]["cost"] == 40
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Fail-closed negative checks on top-card _verified_current.
    for bad_view in (
        _run15_w17_second_view(top_third_line="以降、MMメンタルスルカド使用"),
        _run15_w17_second_view(top_third_line="以降、Pメンタルスルカド使用"),
        _run15_w17_second_view(top_third_line="以降、2メンタルスルカド使用"),
        _run15_w17_second_view(top_third_line="以降、Aアクティブスルカド使用"),
        _run15_w17_second_view(top_third_line="以降、非メンタルスルカド使用"),
        # Wave 58O allows 3-char katakana-only drops on >=20-char lines; 4-char drops still fail closed.
        _run15_w17_second_view(top_third_line="以降、Mメンタルスド使用"),
        _run15_w17_second_view(top_fourth_right="'やる気+2"),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "training original level changed"


def test_completed_grid_and_restore_verify_zero_cost_preview(monkeypatch, tmp_path):
    """Wave 57D: After returning via 一覧に戻る from a zero-cost customized card (好調消費0ターン),
    completed_grid and _restore_training_menu must verify the preview via _verified_current
    (zero_cost_glyph + remaining lines) and fail closed when the frame or glyph is missing."""
    from pathlib import Path
    import copy
    import cv2
    from gk.agent import campaign_state, produce

    def _make_grid_view(ts: float = 1798307191.94, *, focus_line: str = "集中+5") -> View:
        return View(
            [
                El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
                El("button", (0.3889, 0.0729, 0.2222, 0.0333), "110", "dim"),
                El("tile", (0.05, 0.1417, 0.2037, 0.1146), "存在感", tile_class="card"),
                El("text", (0.2611, 0.1354, 0.1593, 0.0302), "存在感+"),
                El("text", (0.3963, 0.176, 0.1241, 0.026), focus_line),
                El("text", (0.3407, 0.2062, 0.4722, 0.0208), "スキルカード使用数追加+1"),
                El("text", (0.2056, 0.2313, 0.0241, 0.0156), "0"),
                El("text", (0.263, 0.2323, 0.1444, 0.025), "重複不可"),
                El("text", (0.3537, 0.3573, 0.2944, 0.0177), "カスタマイズメニュー"),
                El("button", (0.0593, 0.3865, 0.2741, 0.0708), "好調コスト値- 40", "dim"),
                El("button", (0.363, 0.3865, 0.2741, 0.0708), "スキルカード強化 追加 P 70", "dim"),
                El("text", (0.0704, 0.4552, 0.2648, 0.0208), "カスタマイズ上限"),
                El("text", (0.3722, 0.4552, 0.2537, 0.0208), "カスタマイズ上限"),
                El("tile", (0.0667, 0.4958, 0.2, 0.1125), "シュプレヒコール", tile_class="card"),
                El("tile", (0.2889, 0.4958, 0.2019, 0.1125), "成功への道筋", tile_class="card"),
                El("tile", (0.5111, 0.4958, 0.2, 0.1125), "魅惑の視線", tile_class="card"),
                El("tile", (0.7333, 0.4958, 0.2, 0.1125), "軽い足取り", tile_class="card"),
                El("text", (0.2463, 0.7854, 0.5111, 0.0177), "カスタマイズ可能スキルカードあと1枚"),
                El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", "dim"),
                El("button", (0.7852, 0.8167, 0.2148, 0.0625), "×終了", "secondary"),
            ],
            ts=ts,
            size=(540, 960),
        )

    # Synthesize a 540x960 frame with the free-cost '0' glyph inside the preview tile (27, 136, 110, 110).
    ref_path = Path(training.__file__).parent / "refs/training/free-cost.png"
    shape = cv2.imread(str(ref_path), cv2.IMREAD_GRAYSCALE)
    assert shape is not None
    tile_hi = np.full((220, 220), 140, dtype=np.uint8)
    glyph_hi = cv2.resize(shape, (shape.shape[1] * 2, shape.shape[0] * 2), interpolation=cv2.INTER_CUBIC)
    tile_hi[174:174 + glyph_hi.shape[0], 168:168 + glyph_hi.shape[1]] = glyph_hi
    tile_lo = cv2.resize(tile_hi, (110, 110), interpolation=cv2.INTER_AREA)
    frame = np.full((960, 540, 3), 140, dtype=np.uint8)
    frame[136:136 + 110, 27:27 + 110] = cv2.cvtColor(tile_lo, cv2.COLOR_GRAY2BGR)
    blank_frame = np.full_like(frame, 140)

    def _make_run16_state(run_id: str = "20261226-174520-test-zero-grid") -> produce.ProduceState:
        st = produce.ProduceState(run_id, scenario="初", difficulty="legend", dry_run=False)
        st.campaign_origin = run_id
        st.idol = "葛城リーリヤ【Agitato】"
        st.plan = "センス"
        st.week = 9
        st.midterm_week = 10
        st.total_weeks = 18
        st.p_points = 110
        st.stamina = 45
        st.max_stamina = 45
        st.stats = {"vo": 253, "da": 841, "vi": 906}
        st.items = ["思い出のノート"]
        st.drinks = ["ミックススムージー"]
        st.deck = ["存在感+", "シュプレヒコール+", "成功への道筋+", "魅惑の視線+", "軽い足取り+"]
        variant = {
            "effects": [{"kind": "value", "line": "好調消費1ターン", "to": "好調消費0ターン"}],
            "source": "master",
            "picks": ["好調コスト値-"],
            "pick_counts": [1, 0],
        }
        st.custom_cards = {"存在感+": copy.deepcopy(variant)}
        st.custom_card_slots = {"存在感+": [6, 6]}
        st.custom_receipts = {"存在感+": {"variant": copy.deepcopy(variant), "slot": [6, 6], "copies": 1}}
        st.tokubetsu_customize_count = 1
        st.tokubetsu_target_card = None
        st.tokubetsu_selected_slot = None
        st.history = [
            {
                "ts": 100.0,
                "week": 9,
                "screen": "week_schedule",
                "p_points": 150,
                "dry_run": False,
                "recommendation": {"kind": "special_guidance"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
            },
            {
                "ts": 100.5,
                "week": 9,
                "screen": "week_schedule",
                "p_points": 150,
                "dry_run": False,
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
            },
            {
                "ts": 101.0,
                "week": 9,
                "screen": "consult",
                "p_points": 150,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "confirm_customize",
                        "target": "存在感+",
                        "option": "好調コスト値-",
                        "variant": copy.deepcopy(variant),
                        "cost": 40,
                    }
                },
                "planned_tap": {"label": "実行する", "point": [0.7, 0.9]},
            },
            {
                "ts": 102.0,
                "week": 9,
                "screen": "consult",
                "p_points": 110,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "ack_custom_receipt",
                        "target": "存在感+",
                        "cost": 40,
                        "balance": 110,
                    }
                },
                "planned_tap": {"label": "存在感+をカスタマイズしました", "point": [0.44, 0.77]},
            },
            {
                "ts": 103.0,
                "week": 9,
                "screen": "consult",
                "p_points": 110,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "cancel_custom_picker",
                        "target": "存在感+",
                        "reason": "verified maximum levels on this card",
                    }
                },
                "planned_tap": {"label": "一覧に戻る", "point": [0.3, 0.85]},
            },
        ]
        return st

    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _tile: (True, False))

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 420.0 if (card_name == "成功への道筋+" and s["option_label"] == "好調コスト値-") else -50.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 16000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.7 if delta > 0 else 0.4,
                "se": 40.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            if delta > 0:
                scored.append((s, delta))
        return max(scored, key=lambda x: x[1]) if scored else None

    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v1 = _make_grid_view(ts=1798307191.94)
    v2 = _make_grid_view(ts=1798307192.94)
    cs1 = produce.parse_consult_screen(v1)
    st = _make_run16_state()

    # 1. Positive: completed_grid verifies zero-cost preview with frame and scout_scene selects next card.
    assert training.completed_grid(v1, cs1, st, frame=frame) is True
    guard = ProduceGuard()
    rep = produce.scout_scene(v1, st, deals=16, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep["recommendation"]["best"]["target"] == "成功への道筋+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "成功への道筋"
    assert guard.check_tap(v1, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Negative fail-closed: missing frame, blank frame (no '0' glyph), or mismatched remaining line all fail.
    assert training.completed_grid(v1, cs1, st, frame=None) is False
    assert training.completed_grid(v1, cs1, st, frame=blank_frame) is False
    bad_v = _make_grid_view(focus_line="集中+4")
    assert training.completed_grid(bad_v, produce.parse_consult_screen(bad_v), st, frame=frame) is False

    rep_blank = produce.scout_scene(v1, _make_run16_state(), deals=16, guard=guard, training_frame=blank_frame)
    assert rep_blank["planned_tap"] is None
    assert rep_blank["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_blank["recommendation"]["best"]["reason"] == "unverified training menu context"

    # 3. Positive + fail-closed negative on _restore_training_menu with saved campaign checkpoint.
    run_id = "20261226-174520-test-zero-grid"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_run16_state(run_id)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    resumed = produce.ProduceState("resumed-zero-grid", scenario="初", difficulty="legend", dry_run=False)
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2), frames=(frame, frame))
    assert resumed.tokubetsu_customize_count == 1
    rep_resumed = produce.scout_scene(v1, resumed, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep_resumed["recommendation"]["best"]["target"] == "成功への道筋+"
    assert rep_resumed["planned_tap"]["label"] == "成功への道筋"

    for bad_frames in (None, (blank_frame, blank_frame), (frame, blank_frame)):
        neg_st = produce.ProduceState("resumed-zero-neg", scenario="初", difficulty="legend", dry_run=False)
        with pytest.raises(ValueError, match="unverified completed training grid"):
            produce._restore_training_menu(tmp_path, neg_st, run_id, (v1, v2), frames=bad_frames)


def test_w17_run16_preview_mid_clause_card_type_badge_and_prior_history_reuse(monkeypatch):
    """Wave 57K: strip mid-clause circular card-type badges (`A`/`M`/`T`) before their matching
    keyword in 特別指導 previews and reuse `prior_history` grid evaluations after restore."""
    from gk.agent import produce, training
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View

    training.clear_rank_cache()

    # 1. Unit-level checks for mid-clause card-type badge stripping.
    assert training.strip_inline_stat_icons("除外以外にあるＴトラブルカードが") == "除外以外にあるトラブルカードが"
    assert (
        training.strip_inline_stat_icons("除外以外にあるTトラブルカードが2枚以上の場合、パラメータ+3")
        == "除外以外にあるトラブルカードが2枚以上の場合、パラメータ+3"
    )
    assert (
        training.strip_inline_stat_icons("次に使用するAアクティブスキルカードの効果をもう1回発動（1回・1ターン）")
        == "次に使用するアクティブスキルカードの効果をもう1回発動(1回・1ターン)"
    )
    assert training.strip_inline_stat_icons("除外以外にあるMメンタルスキルカード") == "除外以外にあるメンタルスキルカード"
    assert training.strip_inline_stat_icons("除外以外にあるTトラフルカドが") == "除外以外にあるトラフルカドが"

    for untouched in (
        "除外以外にあるTTトラブルカードが",
        "以降、MMメンタルスルカド使用",
        "次に使用するAAアクティブスキルカード",
        "除外以外にあるAトラブルカードが",
        "除外以外にあるMトラブルカードが",
        "次に使用するTアクティブスキルカード",
        "除外以外にある非トラブルカードが",
        "非Tトラブルカード",
        "除外以外にある2トラブルカードが",
        "除外以外にある+トラブルカードが",
        "除外以外にあるPトラブルカードが",
    ):
        assert training.strip_inline_stat_icons(untouched) == untouched

    def _make_view(
        *,
        top_title: str = "軌道修正+",
        top_focus: str = "集中+3",
        top_trouble: str = "除外以外にあるＴトラブルカードが",
        top_cond: str = "2枚以上の場合、パラメータ+3",
        bot_focus: str = "集中+4",
        bot_trouble: str = "除外以外にあるＴトラブルカードが",
        bot_cond: str = "2枚以上の場合、パラメータ+3",
        fee_text: str = "-40",
    ) -> View:
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 950", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "450", "dim"),
            El("text", (0.4481, 0.0396, 0.1519, 0.0292), "45/45"),
            El("text", (0.263, 0.0729, 0.087, 0.0312), fee_text),
            # Top preview (current card)
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "軌道修正", tile_class="card"),
            El("text", (0.2611, 0.1292, 0.1926, 0.0281), top_title),
            El("text", (0.2907, 0.1688, 0.2574, 0.024), "パラメータ+6"),
            El("text", (0.3889, 0.1969, 0.1315, 0.026), top_focus),
            El("text", (0.2907, 0.226, 0.6148, 0.024), top_trouble),
            El("text", (0.2685, 0.2542, 0.4685, 0.024), top_cond),
            El("text", (0.2722, 0.2844, 0.2222, 0.0208), "レッスン中1回"),
            # Bottom preview (after customization)
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "軌道修正", tile_class="card"),
            El("text", (0.2611, 0.3604, 0.1944, 0.0281), "軌道修正+"),
            El("text", (0.2926, 0.401, 0.2593, 0.025), "パラメータ+6"),
            El("text", (0.3889, 0.4271, 0.1315, 0.0292), bot_focus),
            El("text", (0.2926, 0.4573, 0.613, 0.024), bot_trouble),
            El("text", (0.2667, 0.4854, 0.4722, 0.024), bot_cond),
            El("text", (0.2704, 0.5156, 0.2259, 0.0208), "レッスン中1回"),
            # Picker header + options + action buttons
            El("text", (0.35, 0.5917, 0.2981, 0.0208), "カスタマイズメニュー"),
            El("text", (0.1315, 0.6115, 0.1296, 0.0219), "あと1回"),
            El("text", (0.4352, 0.6125, 0.1444, 0.0208), "あと3回"),
            El("text", (0.737, 0.6115, 0.1352, 0.0219), "あと1回"),
            El("text", (0.1222, 0.6396, 0.15, 0.0281), "好調追加"),
            El("text", (0.1852, 0.6781, 0.0593, 0.024), "70"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "集中+", "primary"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "40"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "元気追加", "primary"),
            El("text", (0.7907, 0.6781, 0.0611, 0.024), "70"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと3回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
        ]
        return View(elements, 1798324009.6)

    variant = {
        "effects": [{"kind": "value", "line": "集中+3", "to": "集中+4"}],
        "source": "master",
        "picks": ["集中+ Lv1"],
        "pick_counts": [0, 1, 0],
    }
    deck = ["軌道修正+", "シュプレヒコール+", "準備運動+"]
    stats = {"vo": 1184, "da": 1372, "vi": 2370}
    ranked_rows = [
        {
            "target": "軌道修正+",
            "candidate": "集中+ Lv1",
            "mean_score": 20711.62,
            "delta_vs_base": 551.81,
            "win_rate_vs_base": 0.625,
            "se": 582.91,
            "cost": 40,
            "effects": [{"kind": "value", "line": "集中+3", "to": "集中+4"}],
        },
        {
            "target": "軌道修正+",
            "candidate": "好調追加",
            "mean_score": 18788.25,
            "delta_vs_base": 389.5,
            "win_rate_vs_base": 0.75,
            "se": 442.0,
            "cost": 70,
            "effects": [
                {
                    "kind": "add",
                    "to": "好調2ターン",
                    "after": "除外以外にあるトラブルカードが2枚以上の場合、パラメータ+3",
                }
            ],
        },
        {
            "target": "軌道修正+",
            "candidate": "元気追加",
            "mean_score": 18531.42,
            "delta_vs_base": 132.67,
            "win_rate_vs_base": 0.8333,
            "se": 473.74,
            "cost": 70,
            "effects": [
                {
                    "kind": "add",
                    "to": "元気+9",
                    "after": "除外以外にあるトラブルカードが2枚以上の場合、パラメータ+3",
                }
            ],
        },
    ]

    def _make_state(*, post_restore: bool = False):
        prior_events = [
            {
                "step": 7,
                "screen": "consult",
                "week": 17,
                "p_points": 450,
                "stats": dict(stats),
                "dry_run": False,
                "planned_tap": {"label": "軌道修正", "point": [0.8333, 0.67705]},
                "recommendation": {
                    "best": {
                        "kind": "select_custom_card",
                        "target": "軌道修正+",
                        "option": "集中+",
                        "step_label": "集中+ Lv1",
                        "cost": 40,
                        "slot": [8, 7],
                    }
                },
                "training": {
                    "deals": 16,
                    "budget": 450,
                    "deck": list(deck),
                    "ranked": ranked_rows,
                    "terminal": {"policy": "distill"},
                },
            },
            {
                "step": 8,
                "screen": "consult",
                "week": 17,
                "p_points": 450,
                "stats": dict(stats),
                "dry_run": False,
                "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785]},
                "recommendation": {
                    "best": {
                        "kind": "tap_customize",
                        "target": "軌道修正+",
                        "slot": [8, 7],
                        "option": "集中+",
                        "step_label": "集中+ Lv1",
                        "cost": 40,
                    }
                },
            },
            {
                "step": 9,
                "screen": "consult",
                "week": 17,
                "p_points": 450,
                "stats": dict(stats),
                "dry_run": False,
                "planned_tap": {"label": "集中+", "point": [0.50005, 0.6635]},
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": "軌道修正+",
                        "option": "集中+",
                        "step_label": "集中+ Lv1",
                        "cost": 40,
                        "variant": dict(variant),
                    }
                },
            },
        ]
        st = produce.ProduceState("run16-w17-test", scenario="初", difficulty="legend", idol="葛城リーリヤ", plan="sense", dry_run=False)
        st.week = 17
        st.total_weeks = 18
        st.midterm_week = 10
        st.p_points = 450
        st.stamina = 45
        st.max_stamina = 45
        st.stats = dict(stats)
        st.deck = list(deck)
        st.terminal_version = 1
        st.tokubetsu_customize_count = 1
        if post_restore:
            st.prior_history = prior_events
            st.history = []
        else:
            st.prior_history = []
            st.history = prior_events
            st.tokubetsu_target_card = "軌道修正+"
            st.tokubetsu_selected_slot = [8, 7]
            st.tokubetsu_target_option = "集中+"
            st.tokubetsu_pending_cost = 40
            st.tokubetsu_pending_variant = dict(variant)
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, el, **_kw: el.text == "集中+")

    # Verify default _rank_training is NEVER invoked when grid_history reuse hits (including via prior_history).
    def _must_not_rerank(*_args, **_kwargs):
        raise AssertionError("_rank_training should have been satisfied by grid_history reuse")

    monkeypatch.setattr(produce, "_DEFAULT_RANK_TRAINING", _must_not_rerank)
    monkeypatch.setattr(produce, "_rank_training", _must_not_rerank)

    v = _make_view()
    guard = ProduceGuard()

    # 2. Positive: live-in-session & post-restore both plan 実行する and pass ProduceGuard.
    for post_restore in (False, True):
        training.clear_rank_cache()
        st = _make_state(post_restore=post_restore)
        rep = produce.scout_scene(v, st, deals=16, guard=guard, training_frame=frame)
        best = rep["recommendation"]["best"]
        assert best["kind"] == "tap_customize_confirm"
        assert best["target"] == "軌道修正+"
        assert best["option"] == "集中+"
        assert best["cost"] == 40
        assert rep["parsed"]["training"].get("reused_eval") == "grid_history"
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "実行する"
        assert rep["planned_tap"]["reason"] == "review 軌道修正+ 集中+ for 40P"
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Fail-closed negatives: wrong card, wrong level, wrong effect digits/badges, wrong preview, wrong debit.
    for overrides, expected_reason in (
        ({"top_title": "準備運動+"}, "training picker lacks a matching prior selection"),
        ({"top_focus": "集中+4"}, "training original level changed"),
        ({"top_cond": "3枚以上の場合、パラメータ+3"}, "training original level changed"),
        ({"top_cond": "2枚以上の場合、パラメータ+4"}, "training original level changed"),
        ({"top_trouble": "除外以外にあるAトラブルカードが"}, "training original level changed"),
        ({"top_trouble": "除外以外にあるTTトラブルカードが"}, "training original level changed"),
        ({"bot_focus": "集中+5"}, "training preview does not match the requested effect and debit"),
        ({"bot_trouble": "除外以外にあるAトラブルカードが"}, "training preview does not match the requested effect and debit"),
        ({"fee_text": "-70"}, "training preview does not match the requested effect and debit"),
    ):
        training.clear_rank_cache()
        bad_v = _make_view(**overrides)
        rep = produce.scout_scene(bad_v, _make_state(post_restore=False), deals=16, guard=guard, training_frame=frame)
        assert rep["planned_tap"] is None, f"expected wait for {overrides}"
        assert rep["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep["recommendation"]["best"]["reason"] == expected_reason


def test_has_insufficient_pp_badge_tolerates_ocr_drops_and_rejects_unrelated():
    """Wave 58J: `has_insufficient_pp_badge` must recognize minor dropped-char and
    dakuten OCR variants of `Pポイント不足` on the tile while rejecting unrelated
    `不足` strings and badges belonging to neighbouring tiles."""
    tile = El("tile", (0.0667, 0.4958, 0.2, 0.1125), "シュプレヒコール", tile_class="card")

    for text in (
        "Pポイント不足",
        "Pポント不足",
        "Pポイト不足",
        "Pポイン不足",
        "Pイント不足",
        "ポイント不足",
        "ポント不足",
        "ポイト不足",
        "5Pポイント不足",
        "6Pポント不足",
        "Pホイント不足",
        "Pボイント不足",
    ):
        v = View([tile, El("text", (0.0741, 0.4969, 0.1796, 0.0208), text, badge=True)], 100.0)
        assert training.has_insufficient_pp_badge(v, tile), f"should match {text!r}"

    for text in (
        "不足",
        "P不足",
        "ポ不足",
        "Pポ不足",
        "体力不足",
        "スタミナ不足",
        "元気不足",
        "コスト不足",
        "カスタマイズ中",
        "Pポイント",
        "P40",
    ):
        v = View([tile, El("text", (0.0741, 0.4969, 0.1796, 0.0208), text, badge=True)], 100.0)
        assert not training.has_insufficient_pp_badge(v, tile), f"must reject {text!r}"

    # Badge positioned on the neighbouring tile must not count for `tile`.
    v_neighbor = View([tile, El("text", (0.3037, 0.4969, 0.1722, 0.0219), "Pポイント不足", badge=True)], 100.0)
    assert not training.has_insufficient_pp_badge(v_neighbor, tile)


def test_training_grid_zero_budget_ocr_dropped_badges_exits_and_missing_badge_fails_closed(monkeypatch):
    """Wave 58J (Run #17 W9 step 35): when `p_points=0` and all customizable cards show
    `Pポイント不足` (including OCR-dropped `Pポント不足` / `Pポイト不足`), `scout_scene`
    exits cleanly via `×終了` and passes `ProduceGuard`. Removing any tile's badge (or
    replacing it with an unrelated `不足` string) must still fail closed."""
    card_tiles = [
        ("シュプレヒコール", (0.0667, 0.4958, 0.2, 0.1125), (0.0741, 0.4969, 0.1796, 0.0208), "Pポント不足"),
        ("存在感", (0.2889, 0.4969, 0.2, 0.1125), (0.3037, 0.4969, 0.1722, 0.0219), "Pポイント不足"),
        ("なりきりデビル", (0.5111, 0.4969, 0.2, 0.1115), (0.5241, 0.4969, 0.1741, 0.0208), "Pポイント不足"),
        ("スリリング", (0.7333, 0.4969, 0.2, 0.1125), (0.7481, 0.4969, 0.1722, 0.0208), "Pポイト不足"),
        ("成功への道筋", (0.0667, 0.6219, 0.2019, 0.1125), (0.0815, 0.6219, 0.1685, 0.0208), "Pポイト不足"),
    ]
    dim_tiles = [
        ("無自覚チャーム", (0.2889, 0.6208, 0.2, 0.1125)),
        ("ステージングの基本", (0.5111, 0.6208, 0.2, 0.1125)),
        ("ステップの基本", (0.7333, 0.6208, 0.2, 0.1125)),
    ]

    def _make_view(*, override_badge: dict[str, str | None] | None = None) -> View:
        overrides = override_badge or {}
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", "dim"),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "×終了", "secondary"),
            El("text", (0.4444, 0.0385, 0.1537, 0.0323), "37/45"),
            El("text", (0.56, 0.078, 0.04, 0.028), "0"),
            El("text", (0.1074, 0.2917, 0.787, 0.0208), "カスタマイズするスキルカードを1つ選んでください"),
            El("text", (0.2444, 0.7833, 0.5148, 0.0208), "カスタマイズ可能スキルカードあと2枚"),
        ]
        for name, tbox, bbox, default_badge in card_tiles:
            elements.append(El("tile", tbox, name, tile_class="card"))
            badge_text = overrides[name] if name in overrides else default_badge
            if badge_text is not None:
                elements.append(El("text", bbox, badge_text, badge=True))
        for name, tbox in dim_tiles:
            elements.append(El("tile", tbox, name, tile_class="card"))
        return View(elements, 100.0)

    def _make_state(*, post_restore: bool) -> produce.ProduceState:
        prior_event = {
            "ts": 90.0,
            "week": 9,
            "screen": "week_schedule",
            "p_points": 0,
            "recommendation": {"best": {"kind": "activity", "target": "特別指導"}},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]},
        }
        st = produce.ProduceState(
            "run17-w9-zero-pp",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        st.week = 9
        st.total_weeks = 18
        st.midterm_week = 10
        st.p_points = 0
        st.stamina = 37
        st.max_stamina = 45
        st.stats = {"vo": 453, "da": 555, "vi": 963}
        st.deck = [
            "ステップの基本",
            "ステージングの基本",
            "無自覚チャーム+",
            "シュプレヒコール+",
            "存在感+",
            "なりきりデビル+",
            "スリリング+",
            "成功への道筋+",
        ]
        st.terminal_version = 1
        if post_restore:
            st.prior_history = [prior_event]
            st.history = []
        else:
            st.prior_history = []
            st.history = [prior_event]
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    dim_names = {name for name, _ in dim_tiles}
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (tile.text == "無自覚チャーム", True) if tile.text in dim_names else (True, False),
    )

    guard = ProduceGuard()
    v = _make_view()

    # Positive: both live-in-session and post-restore exit cleanly via ×終了.
    for post_restore in (False, True):
        training.clear_rank_cache()
        rep = produce.scout_scene(v, _make_state(post_restore=post_restore), deals=16, guard=guard, training_frame=frame)
        best = rep["recommendation"]["best"]
        assert best["kind"] == "exit"
        assert best["reason"] == "all verified training prices exceed balance"
        assert best["scored"] is False
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "×終了"
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Fail-closed negatives: removing a badge or replacing with unrelated text must wait.
    for bad_override in (
        {"シュプレヒコール": None},
        {"スリリング": None},
        {"シュプレヒコール": "不足"},
        {"スリリング": "P不足"},
        {"成功への道筋": "体力不足"},
    ):
        training.clear_rank_cache()
        bad_v = _make_view(override_badge=bad_override)
        rep = produce.scout_scene(bad_v, _make_state(post_restore=False), deals=16, guard=guard, training_frame=frame)
        assert rep["planned_tap"] is None, f"must fail closed for {bad_override}"
        assert rep["recommendation"]["best"] == {
            "kind": "wait_training_grid",
            "reason": "training balance conflicts with affordable cards on grid",
        }


def test_restore_training_menu_rereads_missing_zero_p_points_from_frames_and_fails_closed(tmp_path):
    """Wave 58K (Run #17 W9): when full-frame OCR drops the `0` P-point badge on the
    initial 特別指導 card grid (`p_points is None`), `_restore_training_menu` must
    corroborate P-points from `(first_frame, later_frame)` via the stamina-anchored crop
    and succeed when both reads match `state.p_points`, while still failing closed with
    `ValueError("unmatched training selection")` when `frames` is missing/blank or the
    re-read P-points disagree with `state.p_points`."""
    run_id = "20261227-023105-test-zero-pp-resume"
    st = produce.ProduceState(
        run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.campaign_origin = run_id
    st.week = 9
    st.total_weeks = 18
    st.midterm_week = 10
    st.p_points = 0
    st.stamina = 37
    st.max_stamina = 45
    st.tokubetsu_customize_count = 0
    st.deck = ["シュプレヒコール+", "存在感+", "ステップの基本"]
    st.history = [
        {
            "ts": 10.0,
            "week": 9,
            "screen": "week_schedule",
            "p_points": 0,
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "ts": 11.0,
            "week": 9,
            "screen": "week_schedule",
            "p_points": 0,
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
    ]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved = st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    def _grid_view(ts: float, *, stamina_text: str = "37145", p_text: str | None = None) -> View:
        els = [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "特別指導", "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基准 300", "state": "secondary"},
            {"kind": "text", "box": [0.4444, 0.0375, 0.1537, 0.0344], "text": stamina_text},
            {"kind": "text", "box": [0.1074, 0.2917, 0.787, 0.0208], "text": "カスタマイズするスキルカードを1つ選んでください"},
            {"kind": "tile", "box": [0.0667, 0.4958, 0.2, 0.1125], "text": "シュプレヒコール", "class": "card"},
            {"kind": "text", "box": [0.0741, 0.4969, 0.1796, 0.0208], "text": "Pポント不足", "badge": True},
            {"kind": "text", "box": [0.2444, 0.7833, 0.5148, 0.0208], "text": "カスタマイズ可能スキルカードあと2枚"},
            {"kind": "button", "box": [0.3222, 0.8167, 0.3556, 0.0625], "text": "カスタマイズ", "state": "dim"},
            {"kind": "button", "box": [0.7963, 0.8187, 0.2037, 0.0583], "text": "×終了", "state": "secondary"},
        ]
        if p_text is not None:
            els.append({"kind": "text", "box": [0.49, 0.078, 0.08, 0.03], "text": p_text})
        return produce._as_view({"ts": ts, "elements": els})

    def _fresh_state(name: str) -> produce.ProduceState:
        s = produce.ProduceState(
            name,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        s.tokubetsu_target_card = "stale"
        s.tokubetsu_selected_slot = [0, 0]
        s.tokubetsu_target_option = "stale_opt"
        return s

    def _make_reader(outputs: list[str | None]):
        seq = iter(outputs)

        def _read(_img):
            val = next(seq, None)
            if val is None:
                return {"elements": []}
            return {"elements": [{"kind": "text", "box": [0.1, 0.1, 0.8, 0.8], "text": val}]}

        return _read

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    v1 = _grid_view(100.0, stamina_text="37145", p_text=None)
    v2 = _grid_view(101.0, stamina_text="37/45", p_text=None)
    assert produce.parse_consult_screen(v1).p_points is None
    assert produce.parse_consult_screen(v2).p_points is None

    # Positive: both frames re-read "0" -> matches state.p_points == 0 and clears stale fields.
    resumed = _fresh_state("resumed-zero-pp")
    produce._restore_training_menu(
        tmp_path,
        resumed,
        run_id,
        (v1, v2),
        frames=(frame, frame),
        reader=_make_reader(["0", "0"]),
    )
    assert resumed.p_points == 0
    assert resumed.tokubetsu_customize_count == 0
    assert resumed.tokubetsu_target_card is None
    assert resumed.tokubetsu_selected_slot is None
    assert resumed.tokubetsu_target_option is None

    # Fail-closed negative 1: p_points=None with frames=None -> unmatched training selection.
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(tmp_path, _fresh_state("neg-no-frames"), run_id, (v1, v2), frames=None)

    # Fail-closed negative 2: one missing frame -> unmatched training selection.
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(
            tmp_path,
            _fresh_state("neg-half-frames"),
            run_id,
            (v1, v2),
            frames=(frame, None),
            reader=_make_reader(["0", "0"]),
        )

    # Fail-closed negative 3: blank/unreadable frames (reader returns no text) -> unmatched training selection.
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(
            tmp_path,
            _fresh_state("neg-blank-frames"),
            run_id,
            (v1, v2),
            frames=(frame, frame),
            reader=_make_reader([None, None, None, None]),
        )

    # Fail-closed negative 4: frame reread returns 120 != 0 -> unmatched training selection.
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(
            tmp_path,
            _fresh_state("neg-mismatch-120"),
            run_id,
            (v1, v2),
            frames=(frame, frame),
            reader=_make_reader(["120", "120"]),
        )

    # Fail-closed negative 5: independent frames disagree (0 vs 120) -> unmatched training selection.
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(
            tmp_path,
            _fresh_state("neg-disagree"),
            run_id,
            (v1, v2),
            frames=(frame, frame),
            reader=_make_reader(["0", "120"]),
        )


def test_run18_w9_fancy_charm_katakana_drop_preview_and_resume(monkeypatch, tmp_path):
    """Wave 58O: Live Run #18 W9 `ファンシーチャーム+` -> `開始時手札に入る` (-70P, 360P)
    must verify `_verified_current` when PP-OCR drops 3 katakana chars from `スキルカード`
    (`以降、メンタルスルド使用` + `時、` + `😊` + `好印象+1`), both live-in-session and
    post-`campaign_state.restore()`, while keeping all fail-closed invariants intact."""
    import copy
    from gk.agent import campaign_state, supply

    # 1. Unit-level checks on `_preview_effect_matches` vs `supply.effect_matches`.
    target_line = "以降、メンタルスキルカード使用時、好印象+1"
    assert training._preview_effect_matches("以降、メンタルスルド使用時、好印象+1", target_line)
    assert training._preview_effect_matches("以降、メンタルスカド使用時、好印象+1", target_line)
    # `supply.effect_matches` remains strict at edit distance <= 2.
    assert not supply.effect_matches("以降、メンタルスルド使用時、好印象+1", target_line)
    for bad_line in (
        "以降、メンタルスド使用時、好印象+1",       # 4 katakana drops
        "以降、メンタルスアード使用時、好印象+1",   # substitution, not pure drop
        "以降、メンタルスルド使用時、好印象+2",     # wrong digit
        "以降、メンタルスルド使用時、やる気+1",     # wrong stat
        "以降、アクティブスルド使用時、好印象+1",   # wrong card type
        "以降、Mメンタルスルド使用時、好印象+1",    # unstripped uppercase ASCII
        "以降メンタルスルド使用時、好印象+1",       # dropped punctuation
        "以降、メンタルスルド使用、好印象+1",       # dropped kanji
    ):
        assert not training._preview_effect_matches(bad_line, target_line)
    # Short (< 20 folded chars) lines must NOT use the 3-char katakana-drop allowance.
    assert not training._preview_effect_matches("パタ+5", "パラメータ+5")
    assert not training._preview_effect_matches("メンタルスルド+1", "メンタルスキルカード+1")

    def _run18_w9_view(
        *,
        top_title: str = "ファンシーチャーム+",
        top_first_line: str = "好印象+5",
        top_second_line: str = "以降、メンタルスルド使用",
        top_third_right: str = "好印象+1",
        bottom_title: str = "ファンシーチャーム+",
        fee_text: str = "-70",
    ) -> View:
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.0852, 0.0333), "P", "dim"),
            El("button", (0.4741, 0.0729, 0.137, 0.0333), "360", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("text", (0.7333, 0.6396, 0.137, 0.026), "好印象+"),
            El("text", (0.7926, 0.6781, 0.0593, 0.024), "40"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.4111, 0.0385, 0.1889, 0.0292), "36/36"),
            El("text", (0.2685, 0.1302, 0.3796, 0.0271), top_title),
            El("text", (0.2944, 0.1719, 0.0426, 0.0208), "↓"),
            El("text", (0.337, 0.1677, 0.2167, 0.0281), top_first_line),
            El("text", (0.2889, 0.1948, 0.6185, 0.0302), top_second_line),
            El("text", (0.2611, 0.224, 0.0667, 0.0281), "時、"),
            El("text", (0.3407, 0.226, 0.0611, 0.024), "😊"),
            El("text", (0.3889, 0.226, 0.1611, 0.025), top_third_right),
            El("text", (0.2667, 0.2562, 0.3667, 0.0208), "重複不可レッスン中1回"),
            El("text", (0.2685, 0.3615, 0.3815, 0.0271), bottom_title),
            El("text", (0.2648, 0.401, 0.4056, 0.025), "レッスン開始時手札に入る", badge=True),
            El("text", (0.3889, 0.4271, 0.1648, 0.0281), "好印象+5"),
            El("text", (0.2889, 0.4552, 0.15, 0.0271), "以降、"),
            El("text", (0.4907, 0.4573, 0.413, 0.024), "メンタルスキルカード使用"),
            El("text", (0.2611, 0.4823, 0.2926, 0.0312), "時、好印象+1"),
            El("text", (0.2648, 0.5135, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.1278, 0.6115, 0.1315, 0.0219), "あと1回"),
            El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと1回"),
            El("text", (0.7389, 0.6115, 0.1333, 0.0219), "あと2回"),
            El("text", (0.0574, 0.6396, 0.2778, 0.0281), "開始時手札に入る"),
            El("text", (0.113, 0.6823, 0.0241, 0.0156), "P"),
            El("text", (0.1852, 0.6781, 0.0593, 0.024), "70"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "20"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ファンシーチャーム", tile_class="card"),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ファンシーチャーム", tile_class="card"),
        ]
        if fee_text:
            elements.append(El("text", (0.2593, 0.0719, 0.0926, 0.0323), fee_text))
        return View(elements, 1798349856.7)

    variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }

    def _make_state(run_id: str = "run18-w9-fancy", *, with_live_context: bool = True):
        history = [
            {
                "step": 369,
                "screen": "consult",
                "week": 9,
                "p_points": 360,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "tap_customize",
                        "target": "ファンシーチャーム+",
                        "slot": [6, 7],
                        "option": "開始時手札に入る",
                        "step_label": "開始時手札に入る",
                        "cost": 70,
                        "delta_vs_base": 770.06,
                    },
                },
                "planned_tap": {"label": "カスタマイズ", "point": [0.5, 0.85], "reason": "open"},
            },
            {
                "step": 370,
                "screen": "consult",
                "week": 9,
                "p_points": 360,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "reason": "preview ファンシーチャーム+ 開始時手札に入る for 70P",
                        "target": "ファンシーチャーム+",
                        "option": "開始時手札に入る",
                        "step_label": "開始時手札に入る",
                        "cost": 70,
                        "variant": copy.deepcopy(variant),
                        "delta_vs_base": 770.06,
                    },
                },
                "planned_tap": {
                    "label": "開始時手札に入る",
                    "point": [0.19635, 0.6531],
                    "reason": "preview ファンシーチャーム+ 開始時手札に入る for 70P",
                },
            },
        ]
        return produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=9,
            midterm_week=10,
            total_weeks=18,
            p_points=360,
            stamina=36,
            max_stamina=36,
            stats={"vo": 241, "da": 715, "vi": 869},
            deck=["ファンシーチャーム+", "アピールの基本", "ポーズの基本"],
            tokubetsu_target_card="ファンシーチャーム+" if with_live_context else None,
            tokubetsu_selected_slot=[6, 7] if with_live_context else None,
            tokubetsu_target_option="開始時手札に入る" if with_live_context else None,
            tokubetsu_pending_cost=70 if with_live_context else None,
            tokubetsu_pending_variant=copy.deepcopy(variant) if with_live_context else None,
            history=history,
        )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 770.06 if (card_name == "ファンシーチャーム+" and s["option_label"] == "開始時手札に入る") else -83.43
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 14034.63 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.75,
                "se": 288.83,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        pos = [(s, d) for s, d in scored if d > 0]
        return max(pos, key=lambda x: x[1]) if pos else None

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, _el, **_kw: True)
    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v = _run18_w9_view()
    guard = ProduceGuard()

    # 2. Positive live-in-session replay: plans 実行する and passes ProduceGuard.
    rep_live = produce.scout_scene(v, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    best_live = rep_live["recommendation"]["best"]
    assert best_live["kind"] == "tap_customize_confirm"
    assert best_live["target"] == "ファンシーチャーム+"
    assert best_live["option"] == "開始時手札に入る"
    assert best_live["cost"] == 70
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert rep_live["planned_tap"]["reason"] == "review ファンシーチャーム+ 開始時手札に入る for 70P"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Positive post-restore replay: restore() + plan_menu recovers context and plans 実行する.
    run_id = "20261227-050632-run18-w9-fancy-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_live_context=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState("resumed-run18-w9", scenario="初", difficulty="legend", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    assert restored.tokubetsu_pending_cost is None
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_resumed["recommendation"]["best"]["option"] == "開始時手札に入る"
    assert rep_resumed["recommendation"]["best"]["cost"] == 70
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert rep_resumed["planned_tap"]["reason"] == "review ファンシーチャーム+ 開始時手札に入る for 70P"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Fail-closed negative checks: wrong card, wrong level/digits, wrong stat, wrong debit, 4-char drop.
    for bad_view, expected_reason in (
        (_run18_w9_view(top_title="ワクワクが止まらない+"), "training picker lacks a matching prior selection"),
        (_run18_w9_view(top_first_line="好印象+6"), "training original level changed"),
        (_run18_w9_view(top_second_line="以降、メンタルスド使用"), "training original level changed"),
        (_run18_w9_view(top_second_line="以降、アクティブスルド使用"), "training original level changed"),
        (_run18_w9_view(top_third_right="好印象+2"), "training original level changed"),
        (_run18_w9_view(top_third_right="やる気+1"), "training original level changed"),
        (_run18_w9_view(bottom_title="ワクワクが止まらない+"), "training preview does not match the requested effect and debit"),
        (_run18_w9_view(fee_text="-40"), "training preview does not match the requested effect and debit"),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == expected_reason


def test_run18_w9_stacked_preview_in_tile_stamina_cost_badge_and_resume(monkeypatch, tmp_path):
    """Wave 58P: Live Run #18 W9 step 12 (`ファンシーチャーム+` [1,0,0] -> [1,0,1], `好印象+`
    for 40P, P=290) paused with `training preview does not match the requested effect and debit`
    because PP-OCR read the green `-4` stamina cost heart inside `previews[1]`'s bottom-right
    corner (`fees == [40, 4] != [40]`). Verify that a single verified in-tile stamina cost badge
    is excluded from P-point debit projections while all tamper/mismatch cases fail closed."""
    import copy
    from gk.agent import campaign_state

    # 1. Unit checks on `is_tile_stamina_cost_badge` and `_debit_projection_elements`.
    tile = El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ファンシーチャーム", tile_class="card")
    ok_badge = El("text", (0.2037, 0.4562, 0.037, 0.0156), "-4")
    ok_unicode_minus = El("text", (0.2037, 0.4562, 0.037, 0.0156), "−4")
    assert training.is_tile_stamina_cost_badge(ok_badge, tile, {4})
    assert training.is_tile_stamina_cost_badge(ok_unicode_minus, tile, {4})
    for bad_el in (
        El("text", (0.2037, 0.4562, 0.037, 0.0156), "-7"),          # wrong stamina cost
        El("text", (0.2037, 0.4562, 0.037, 0.0156), "-4P"),         # P suffix (debit, not stamina)
        El("text", (0.2037, 0.4562, 0.037, 0.0156), "-0"),          # zero
        El("text", (0.2037, 0.4562, 0.037, 0.0156), "-04"),         # leading zero
        El("button", (0.2037, 0.4562, 0.037, 0.0156), "-4", "secondary"),  # button kind
        El("text", (0.2037, 0.4562, 0.037, 0.0156), "-4", "dim"),   # stateful text
        El("text", (0.07, 0.38, 0.037, 0.0156), "-4"),              # top-left of tile, not cost corner
        El("text", (0.27, 0.4562, 0.037, 0.0156), "-4"),            # outside right of tile
        El("text", (0.2352, 0.075, 0.037, 0.0156), "-4"),           # HUD band
    ):
        assert not training.is_tile_stamina_cost_badge(bad_el, tile, {4})
    # Duplicate matching badges on the same tile must NOT be excluded (fail closed).
    dup_view = View([
        tile,
        El("button", (0.2352, 0.075, 0.1519, 0.0292), "-40", "secondary"),
        ok_badge,
        El("text", (0.195, 0.452, 0.037, 0.0156), "-4"),
    ], 100.0)
    assert len(training._debit_projection_elements(dup_view, [(tile, {4})])) == 3

    def _run18_w9_stacked_view(
        *,
        fee_text: str = "-40",
        stamina_el: El | None = None,
        extra_elements: list[El] = (),
        bottom_title: str = "ファンシーチャーム+",
        bottom_buff: str = "好印象+6",
    ) -> View:
        if stamina_el is None:
            stamina_el = El("text", (0.2037, 0.4562, 0.037, 0.0156), "-4")
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "290", "dim"),
            El("icon", (0.2593, 0.4167, 0.2944, 0.0979), "時、好印象+1", badge=True),
            El("button", (0.05, 0.6229, 0.2944, 0.0958), "開始時手札に入る ? 70", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "コスト値-", "primary"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "好印象+", "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.4111, 0.0385, 0.1889, 0.0292), "36/36"),
            El("text", (0.2685, 0.1302, 0.3796, 0.0271), "ファンシーチャーム+"),
            El("text", (0.2704, 0.1719, 0.3981, 0.0208), "レッスン開始時手札に入る", badge=True),
            El("text", (0.2926, 0.2, 0.0463, 0.0208), "↓"),
            El("text", (0.3333, 0.1927, 0.2204, 0.0333), "好印象+5"),
            El("text", (0.2926, 0.2271, 0.1537, 0.0219), "★以降、"),
            El("text", (0.4315, 0.226, 0.4722, 0.024), "Mメンタルスキルカード使用"),
            El("text", (0.263, 0.2521, 0.0648, 0.0281), "時、"),
            El("text", (0.3889, 0.2542, 0.1611, 0.025), "好印象+1"),
            El("text", (0.2648, 0.2823, 0.3704, 0.024), "重複不可レッスン中1回"),
            El("text", (0.2667, 0.3604, 0.3815, 0.0271), bottom_title),
            El("text", (0.2648, 0.401, 0.4056, 0.025), "レッスン開始時手札に入る"),
            El("text", (0.3889, 0.4271, 0.1648, 0.0281), bottom_buff),
            stamina_el,
            El("text", (0.2889, 0.4552, 0.1574, 0.0271), "以降、"),
            El("text", (0.4889, 0.4573, 0.4148, 0.024), "メンタルスキルカード使用"),
            El("text", (0.2648, 0.5135, 0.3722, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと1回"),
            El("text", (0.737, 0.6115, 0.137, 0.0219), "あと2回"),
            El("text", (0.4889, 0.6781, 0.0593, 0.024), "20"),
            El("text", (0.7963, 0.6802, 0.0519, 0.0208), "40"),
            El("text", (0.0685, 0.6969, 0.2556, 0.0208), "カスタマイズ上限"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ファンシーチャーム", tile_class="card", ref={"kind": "card", "id": 172}),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ファンシーチャーム", tile_class="card", ref={"kind": "card", "id": 172}),
            *extra_elements,
        ]
        if fee_text:
            elements.append(El("button", (0.2352, 0.075, 0.1519, 0.0292), fee_text, "secondary"))
        return View(elements, 1798351215.8)

    prior_variant = {
        "effects": [{"kind": "add", "to": "レッスン開始時手札に入る", "after": None}],
        "source": "master",
        "picks": ["開始時手札に入る"],
        "pick_counts": [1, 0, 0],
    }
    next_variant = {
        "effects": [
            {"kind": "change", "line": "好印象+5", "to": "レッスン開始時手札に入る"},
            {"kind": "add", "to": "好印象+6", "after": "レッスン開始時手札に入る"},
        ],
        "source": "master",
        "picks": ["開始時手札に入る + 好印象+ Lv1"],
        "pick_counts": [1, 0, 1],
    }

    def _make_state(run_id: str = "run18-w9-stacked", *, with_live_context: bool = True):
        history = [
            {
                "step": 6,
                "screen": "consult",
                "week": 9,
                "p_points": 290,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "ack_custom_receipt",
                        "target": "ファンシーチャーム+",
                        "cost": 70,
                        "balance": 290,
                    },
                },
                "planned_tap": {"label": "ファンシーチャーム+をカスタマイズしました", "point": [0.5, 0.78]},
            },
            {
                "step": 8,
                "screen": "consult",
                "week": 9,
                "p_points": 290,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "reason": "preview ファンシーチャーム+ 好印象+ for 40P",
                        "target": "ファンシーチャーム+",
                        "option": "好印象+",
                        "step_label": "好印象+ Lv1",
                        "cost": 40,
                        "variant": copy.deepcopy(next_variant),
                        "delta_vs_base": 548.75,
                    },
                },
                "planned_tap": {
                    "label": "好印象+",
                    "point": [0.80375, 0.6635],
                    "reason": "preview ファンシーチャーム+ 好印象+ for 40P",
                },
            },
        ]
        return produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=9,
            midterm_week=10,
            total_weeks=18,
            p_points=290,
            stamina=36,
            max_stamina=36,
            stats={"vo": 241, "da": 715, "vi": 869},
            deck=["ファンシーチャーム+", "アピールの基本", "ポーズの基本"],
            custom_cards={"ファンシーチャーム+": copy.deepcopy(prior_variant)},
            custom_card_slots={"ファンシーチャーム+": [6, 7]},
            custom_receipts={
                "ファンシーチャーム+": {
                    "variant": copy.deepcopy(prior_variant),
                    "slot": [6, 7],
                    "copies": 1,
                },
            },
            tokubetsu_customize_count=1,
            tokubetsu_target_card="ファンシーチャーム+" if with_live_context else None,
            tokubetsu_selected_slot=[6, 7] if with_live_context else None,
            tokubetsu_target_option="好印象+" if with_live_context else None,
            tokubetsu_pending_cost=40 if with_live_context else None,
            tokubetsu_pending_variant=copy.deepcopy(next_variant) if with_live_context else None,
            history=history,
        )

    def fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        scored = []
        for s in steps:
            delta = 548.75 if (card_name == "ファンシーチャーム+" and s["option_label"] == "好印象+") else -100.0
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 15000.0 + delta,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.72,
                "se": 210.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        pos = [(s, d) for s, d in scored if d > 0]
        return max(pos, key=lambda x: x[1]) if pos else None

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, _el, **_kw: True)
    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v = _run18_w9_stacked_view()
    guard = ProduceGuard()

    # 2. Positive live-in-session replay.
    rep_live = produce.scout_scene(v, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    best_live = rep_live["recommendation"]["best"]
    assert best_live["kind"] == "tap_customize_confirm"
    assert best_live["target"] == "ファンシーチャーム+"
    assert best_live["option"] == "好印象+"
    assert best_live["cost"] == 40
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert rep_live["planned_tap"]["reason"] == "review ファンシーチャーム+ 好印象+ for 40P"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Positive post-restore replay.
    run_id = "20261227-055907-run18-w9-stacked-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_live_context=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState("resumed-run18-w9-stacked", scenario="初", difficulty="legend", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_resumed["recommendation"]["best"]["option"] == "好印象+"
    assert rep_resumed["recommendation"]["best"]["cost"] == 40
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert rep_resumed["planned_tap"]["reason"] == "review ファンシーチャーム+ 好印象+ for 40P"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Fail-closed negative checks.
    for bad_view in (
        _run18_w9_stacked_view(fee_text="-70"),
        _run18_w9_stacked_view(bottom_title="ワクワクが止まらない+"),
        _run18_w9_stacked_view(bottom_buff="好印象+7"),
        _run18_w9_stacked_view(stamina_el=El("text", (0.28, 0.4562, 0.037, 0.0156), "-4")),
        _run18_w9_stacked_view(stamina_el=El("text", (0.2037, 0.4562, 0.037, 0.0156), "-4P")),
        _run18_w9_stacked_view(stamina_el=El("text", (0.2037, 0.4562, 0.037, 0.0156), "-7")),
        _run18_w9_stacked_view(stamina_el=El("button", (0.2037, 0.4562, 0.037, 0.0156), "-4", "secondary")),
        _run18_w9_stacked_view(extra_elements=[El("text", (0.195, 0.452, 0.037, 0.0156), "-4")]),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"


def test_run18_w9_yumemigokochi_zero_cost_omission_and_split_option_button(monkeypatch, tmp_path):
    """Wave 58R: Live Run #18 W9 `ゆめみごこち+` (`好印象コスト値-`, `40P`, `P=250`)
    generalizes zero-cost omission previews (`好印象消費1 -> 好印象消費0` omitted on after-card
    with `0` glyph on tile) and reconstructs split `'?'` option buttons strictly from contained
    text elements, while staying fail-closed on wrong cards/effects/prices/overlaps."""
    from gk.agent import campaign_state

    # 1. Generalized standalone zero-cost omission helper checks.
    assert training._zero_cost_omission_remaining(
        ["好印象消費1", "やる気+5", "スキルカード使用数追加+1"],
        ["好印象消費0", "やる気+5", "スキルカード使用数追加+1"],
    ) == ["やる気+5", "スキルカード使用数追加+1"]
    assert training._zero_cost_omission_remaining(
        ["やる気消費1", "好印象+5"],
        ["やる気消費0", "好印象+5"],
    ) == ["好印象+5"]
    assert training._zero_cost_omission_remaining(
        ["全力値消費1", "温存に変更"],
        ["全力値消費0", "温存に変更"],
    ) == ["温存に変更"]
    assert training._zero_cost_omission_remaining(
        ["好調消費1ターン", "集中+5"],
        ["好調消費0ターン", "集中+5"],
    ) == ["集中+5"]
    # Negative cases: conditional line, non-zero target, resource mismatch, remaining-line change, single line.
    assert training._zero_cost_omission_remaining(
        ["好調消費1ターン3ターン目以降の場合、使用可", "集中増加量増加+50%（3ターン）"],
        ["好調消費0ターン3ターン目以降の場合、使用可", "集中増加量増加+50%（3ターン）"],
    ) is None
    assert training._zero_cost_omission_remaining(["好印象消費2", "やる気+5"], ["好印象消費1", "やる気+5"]) is None
    assert training._zero_cost_omission_remaining(["好印象消費0", "やる気+5"], ["好印象消費0", "やる気+5"]) is None
    assert training._zero_cost_omission_remaining(["好調消費1ターン", "やる気+5"], ["好印象消費0", "やる気+5"]) is None
    assert training._zero_cost_omission_remaining(["好印象消費1", "やる気+5"], ["好印象消費0", "やる気+6"]) is None
    assert training._zero_cost_omission_remaining(["好印象消費1"], ["好印象消費0"]) is None

    def _run18_w9c_view(
        *,
        after_zero_digit: str | None = "0",
        after_extra_cost_line: str | None = None,
        after_yaruki: str = "やる気+5",
        after_title: str = "ゆめみごこち+",
        btn0_text: str = "?",
        btn0_box: tuple[float, float, float, float] = (0.0593, 0.6281, 0.2741, 0.0708),
        opt0_label: str | None = "好印象コスト値-",
        opt0_label_box: tuple[float, float, float, float] = (0.0611, 0.6375, 0.2667, 0.0312),
        opt0_price: str | None = "40",
        opt0_price_box: tuple[float, float, float, float] = (0.1852, 0.6781, 0.0574, 0.024),
        fee_text: str = "-40",
        extra_elements: list[El] | None = None,
    ) -> View:
        elements = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "250", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "元気分パラメー タ 追加 ?", "primary"),
            El("button", btn0_box, btn0_text, "primary"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
            El("text", (0.4111, 0.0396, 0.1889, 0.0292), "36/36"),
            El("text", (0.263, 0.0729, 0.087, 0.0312), fee_text),
            El("text", (0.2648, 0.1302, 0.2704, 0.0281), "ゆめみごこち+"),
            El("text", (0.3278, 0.1698, 0.2019, 0.025), "好印象消費1"),
            El("text", (0.3889, 0.1969, 0.1648, 0.0281), "やる気+5"),
            El("text", (0.3389, 0.2271, 0.4778, 0.024), "şスキルカード使用数追加+1"),
            El("text", (0.2648, 0.2542, 0.1407, 0.025), "重複不可"),
            El("text", (0.263, 0.3594, 0.2741, 0.0302), after_title),
            El("text", (0.2926, 0.4031, 0.0426, 0.0219), "↓"),
            El("text", (0.3352, 0.3979, 0.2204, 0.0312), after_yaruki),
            El("text", (0.337, 0.4281, 0.4796, 0.0271), "şスキルカード使用数追加+1"),
            El("text", (0.0704, 0.4604, 0.0148, 0.0083), "1"),
            El("text", (0.2648, 0.4594, 0.1407, 0.0219), "重複不可"),
            El("text", (0.3537, 0.5938, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.1278, 0.6115, 0.1333, 0.0219), "あと1回"),
            El("text", (0.4352, 0.6104, 0.1352, 0.0229), "あと1回"),
            El("text", (0.4889, 0.6781, 0.0593, 0.025), "70"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "ゆめみごこち", tile_class="card", ref={"kind": "card", "id": 178}),
            El("tile", (0.05, 0.3667, 0.2037, 0.1146), "ゆめみごこち", tile_class="card", ref={"kind": "card", "id": 178}),
        ]
        if after_zero_digit is not None:
            elements.append(El("text", (0.2074, 0.4573, 0.0222, 0.0146), after_zero_digit))
        if after_extra_cost_line is not None:
            elements.append(El("text", (0.3278, 0.375, 0.2019, 0.022), after_extra_cost_line))
        if opt0_label is not None:
            elements.append(El("text", opt0_label_box, opt0_label))
        if opt0_price is not None:
            elements.append(El("text", opt0_price_box, opt0_price))
        if extra_elements:
            elements.extend(extra_elements)
        return View(elements, 1798354004.67)

    variant = {
        "effects": [{"kind": "value", "line": "好印象消費1", "to": "好印象消費0"}],
        "source": "master",
        "picks": ["好印象コスト値-"],
        "pick_counts": [1, 0],
    }

    def _make_state(run_id: str = "run18-w9c-yume", *, with_live_context: bool = True):
        history = [
            {
                "step": 6,
                "screen": "consult",
                "week": 9,
                "p_points": 250,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "tap_customize",
                        "target": "ゆめみごこち+",
                        "slot": [0, 0],
                        "option": "好印象コスト値-",
                        "step_label": "好印象コスト値-",
                        "cost": 40,
                        "delta_vs_base": 880.0,
                    },
                },
                "planned_tap": {"label": "カスタマイズ", "point": [0.5, 0.85], "reason": "open"},
            },
            {
                "step": 7,
                "screen": "consult",
                "week": 9,
                "p_points": 250,
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": "ゆめみごこち+",
                        "option": "好印象コスト値-",
                        "step_label": "好印象コスト値-",
                        "cost": 40,
                        "variant": variant,
                        "delta_vs_base": 880.0,
                    },
                },
                "planned_tap": {"label": "好印象コスト値- 40", "point": [0.19725, 0.6609], "reason": "preview"},
            },
        ]
        st = produce.ProduceState(
            run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=9,
            total_weeks=18,
            midterm_week=10,
            stamina=36,
            max_stamina=36,
            p_points=250,
            stats={"vo": 241, "da": 715, "vi": 869},
            deck=["ゆめみごこち+", "ファンシーチャーム+"],
            campaign_origin=run_id,
            history=history,
        )
        if with_live_context:
            st.tokubetsu_target_card = "ゆめみごこち+"
            st.tokubetsu_selected_slot = [0, 0]
            st.tokubetsu_target_option = "好印象コスト値-"
            st.tokubetsu_pending_cost = 40
            st.tokubetsu_pending_variant = variant
        return st

    def fake_rank(_cfg, name, affordable, audit, _deals, **_kw):
        scored = []
        for s in affordable:
            delta = 880.0 if s["option_label"] == "好印象コスト値-" else 56.12
            audit["ranked"].append({
                "target": name,
                "candidate": s["step_label"],
                "mean_score": 15299.56 if delta > 500 else 12750.38,
                "delta_vs_base": delta,
                "win_rate_vs_base": 0.8125,
                "se": 263.49,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            scored.append((s, delta))
        return max(scored, key=lambda x: x[1])

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(training, "_picker_option_selected", lambda _v, _f, _el, **_kw: True)
    monkeypatch.setattr(produce, "_rank_training", fake_rank)

    v = _run18_w9c_view()
    guard = ProduceGuard()

    # 2. Positive live-in-session replay.
    rep_live = produce.scout_scene(v, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    assert rep_live["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_live["recommendation"]["best"]["option"] == "好印象コスト値-"
    assert rep_live["recommendation"]["best"]["cost"] == 40
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Positive post-restore replay.
    run_id = "20261227-064514-run18-w9c-yume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_state(run_id, with_live_context=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    restored = produce.ProduceState("resumed-run18-w9c", scenario="初", difficulty="legend", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    rep_resumed = produce.scout_scene(v, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_resumed["planned_tap"]["label"] == "実行する"
    assert guard.check_tap(v, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Positive: merged button text `"好印象コスト値- 40"` with corroborating `"40"` text.
    v_merged = _run18_w9c_view(btn0_text="好印象コスト値- 40", opt0_label=None, opt0_price="40")
    rep_merged = produce.scout_scene(v_merged, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
    assert rep_merged["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert rep_merged["planned_tap"]["label"] == "実行する"

    # 5. Fail-closed negative checks on zero-cost preview omission.
    for bad_view in (
        _run18_w9c_view(after_zero_digit=None),
        _run18_w9c_view(after_zero_digit="1"),
        _run18_w9c_view(after_extra_cost_line="好印象消費1"),
        _run18_w9c_view(after_yaruki="やる気+6"),
        _run18_w9c_view(after_title="存在感+"),
        _run18_w9c_view(fee_text="-70"),
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "training preview does not match the requested effect and debit"

    # 6. Fail-closed negative checks on split option button reconstruction.
    for bad_view in (
        _run18_w9c_view(opt0_price="70"),
        _run18_w9c_view(opt0_label="元気+"),
        _run18_w9c_view(opt0_label_box=(0.0611, 0.72, 0.2667, 0.0312)),  # outside button box
        _run18_w9c_view(extra_elements=[El("text", (0.28, 0.6781, 0.05, 0.024), "70")]),  # conflicting price inside
        _run18_w9c_view(extra_elements=[El("button", (0.08, 0.63, 0.25, 0.07), "?", "primary")]),  # overlapping button
    ):
        rep_bad = produce.scout_scene(bad_view, _make_state(with_live_context=True), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "training price or label not corroborated"


def test_training_lcb_score_matches_inner_sim():
    assert training.TRAINING_LCB_Z == 0.5
    # Clear positive gain: +2023.4 - 0.5 * 538.1 = +1754.35 > 0
    assert training.training_lcb_score(2023.4, 538.1) == pytest.approx(1754.35)
    # Run #21 W9 noise case (演出計画+ 元気追加, 70 P): +285.6 - 0.5 * 739.9 = -84.35 <= 0
    assert training.training_lcb_score(285.6, 739.9) == pytest.approx(-84.35)
    # Exact boundary delta == 0.5 * se -> 0.0 (not > 0)
    assert training.training_lcb_score(100.0, 200.0) == pytest.approx(0.0)
    # Negative gain
    assert training.training_lcb_score(-150.0, 50.0) == pytest.approx(-175.0)
    # Zero / missing / non-finite / negative SE falls back to raw delta
    assert training.training_lcb_score(120.0, 0.0) == pytest.approx(120.0)
    assert training.training_lcb_score(120.0, None) == pytest.approx(120.0)
    assert training.training_lcb_score(120.0, float("nan")) == pytest.approx(120.0)
    assert training.training_lcb_score(120.0, float("inf")) == pytest.approx(120.0)
    assert training.training_lcb_score(120.0, -25.0) == pytest.approx(120.0)


@pytest.mark.parametrize(
    "delta,se,should_buy",
    [
        (2023.4, 538.1, True),   # clear positive gain (LCB = +1754.35 > 0)
        (285.6, 739.9, False),   # Run #21 W9 0.39σ noise gain (LCB = -84.35 <= 0)
        (-120.0, 40.0, False),   # negative gain
        (150.0, 0.0, True),      # zero SE with positive delta
        (150.0, None, True),     # missing SE with positive delta
    ],
)
def test_reuse_grid_history_eval_applies_lcb_gate(delta, se, should_buy):
    name = "演出計画+"
    effects = [{"kind": "add", "to": "元気+4"}]
    step = {
        "step_label": "元気追加 Lv1",
        "option_label": "元気追加",
        "cost": 70,
        "next_picks": [0, 0, 1],
        "record": {"effects": effects, "picks": ["元気追加"], "pick_counts": [0, 0, 1]},
        "variant": {"lines": ["元気+4"], "picks": [0, 0, 1]},
    }
    row = {
        "target": name,
        "candidate": step["step_label"],
        "mean_score": 16000.0 + delta,
        "delta_vs_base": delta,
        "win_rate_vs_base": 0.6 if delta > 0 else 0.4,
        "cost": 70,
        "effects": effects,
    }
    if se is not None:
        row["se"] = se
    st = produce.ProduceState(
        run_id="t-lcb-hist",
        week=9,
        p_points=100,
        deck=["ステップの基本+", name],
        terminal_version=1,
        history=[{
            "week": 9,
            "p_points": 100,
            "screen": "consult",
            "recommendation": {
                "best": {
                    "kind": "select_custom_card",
                    "target": name,
                    "step_label": step["step_label"],
                },
            },
            "training": {
                "deals": 32,
                "budget": 100,
                "deck": ["ステップの基本+", name],
                "terminal": {name: {"best_index": 1}},
                "ranked": [row],
            },
        }],
    )
    reused = training._reuse_grid_history_eval(st, name, [step], deals=32)
    assert reused is not None
    best_label, best_delta, rows, _term = reused
    assert len(rows) == 1
    if should_buy:
        assert best_label == step["step_label"]
        assert best_delta == pytest.approx(delta)
    else:
        assert best_label is None
        assert best_delta is None


@pytest.mark.parametrize(
    "delta,se,should_buy",
    [
        (2023.4, 538.1, True),   # clear positive gain (LCB = +1754.35 > 0)
        (285.6, 739.9, False),   # Run #21 W9 0.39σ noise gain (LCB = -84.35 <= 0)
        (-250.0, 100.0, False),  # negative gain
        (180.0, 0.0, True),      # zero SE with positive delta
    ],
)
def test_rank_training_terminal_and_legacy_apply_lcb_gate(monkeypatch, delta, se, should_buy):
    from gk.agent import terminal
    from gk.exam import produce_pick

    name = "演出計画+"
    step = {
        "step_label": "元気追加 Lv1",
        "option_label": "元気追加",
        "cost": 70,
        "next_picks": [0, 0, 1],
        "record": {"effects": [{"kind": "add", "to": "元気+4"}], "picks": ["元気追加"], "pick_counts": [0, 0, 1]},
        "variant": {"lines": ["元気+4"], "picks": [0, 0, 1]},
    }
    rows = [
        produce_pick.PickEval(step["step_label"], 16000.0 + delta, delta, 0.55, se),
        produce_pick.PickEval(None, 16000.0, 0.0, 0.5, 0.0),
    ]

    # 1. Terminal path (`terminal_version = 1`)
    st_term = produce.ProduceState(
        run_id="t-lcb-term",
        week=9,
        p_points=100,
        deck=["ステップの基本+", name],
        terminal_version=1,
    )
    monkeypatch.setattr(
        terminal,
        "deck_actions",
        lambda _st, _actions, _deals, _skip: (
            rows,
            {"ranked": [{"index": 1, "eliminated": False}, {"index": 0, "eliminated": False}]},
        ),
    )
    audit_term = {"ranked": []}
    res_term = produce._rank_training(st_term.to_state_cfg(), name, [step], audit_term, 32, state=st_term)
    if should_buy:
        assert res_term is not None
        assert res_term[0]["step_label"] == step["step_label"]
        assert res_term[1] == pytest.approx(delta)
    else:
        assert res_term is None

    # 2. Legacy non-terminal path (`rank_customs`)
    monkeypatch.setattr(
        produce_pick,
        "rank_customs",
        lambda _cfg, _name, _variants, **_kw: rows,
    )
    audit_legacy = {"ranked": []}
    res_legacy = produce._rank_training({"deck": [name]}, name, [step], audit_legacy, 128, state=None)
    if should_buy:
        assert res_legacy is not None
        assert res_legacy[0]["step_label"] == step["step_label"]
        assert res_legacy[1] == pytest.approx(delta)
    else:
        assert res_legacy is None


def test_rank_training_prefers_higher_lcb_over_noisier_mean(monkeypatch):
    from gk.agent import terminal
    from gk.exam import produce_pick

    name = "演出計画+"
    noisy_step = {
        "step_label": "元気追加 Lv1",
        "option_label": "元気追加",
        "cost": 70,
        "next_picks": [0, 0, 1],
        "record": {"effects": [{"kind": "add", "to": "元気+4"}], "picks": ["元気追加"], "pick_counts": [0, 0, 1]},
        "variant": {"lines": ["元気+4"], "picks": [0, 0, 1]},
    }
    steady_step = {
        "step_label": "集中+ Lv1",
        "option_label": "集中+",
        "cost": 40,
        "next_picks": [1, 0, 0],
        "record": {"effects": [{"kind": "modify", "to": "集中+2"}], "picks": ["集中+"], "pick_counts": [1, 0, 0]},
        "variant": {"lines": ["集中+2"], "picks": [1, 0, 0]},
    }
    # noisy_step has higher mean (+400) but LCB = 400 - 0.5*700 = +50
    # steady_step has lower mean (+300) but LCB = 300 - 0.5*100 = +250
    rows = [
        produce_pick.PickEval(noisy_step["step_label"], 16400.0, 400.0, 0.55, 700.0),
        produce_pick.PickEval(steady_step["step_label"], 16300.0, 300.0, 0.75, 100.0),
        produce_pick.PickEval(None, 16000.0, 0.0, 0.5, 0.0),
    ]
    st = produce.ProduceState(run_id="t-lcb-order", week=9, p_points=100, deck=[name], terminal_version=1)
    monkeypatch.setattr(terminal, "deck_actions", lambda _s, _a, _d, _sk: (rows, {}))
    res = produce._rank_training(st.to_state_cfg(), name, [noisy_step, steady_step], {"ranked": []}, 32, state=st)
    assert res is not None
    assert res[0]["step_label"] == steady_step["step_label"]
    assert res[1] == pytest.approx(300.0)


@pytest.mark.parametrize(
    "delta,se,expected_kind",
    [
        (2023.4, 538.1, "select_custom_card"),  # clear positive gain -> select card
        (285.6, 739.9, "exit"),                 # Run #21 W9 noise gain -> exit without buying
    ],
)
def test_training_grid_batch_terminal_applies_lcb_gate(monkeypatch, delta, se, expected_kind):
    from gk.agent import terminal
    from gk.exam import produce_pick

    v = _make_return_grid_view(customized_preview=True)
    st = _make_state(customized=True, with_cancel_history=True)
    st.terminal_version = 1
    frame = np.zeros((960, 540, 3), dtype=np.uint8)

    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, False) if tile.text == "楽観的" else (True, False),
    )

    def fake_deck_actions(_state, batch_actions, _deals, _skip):
        rows = [produce_pick.PickEval(None, 16000.0, 0.0, 0.5, 0.0)]
        raw = [{"index": 0, "eliminated": False}]
        for idx, (_card, label, _act) in enumerate(batch_actions, 1):
            is_target = label[0] == "customize" and label[1] == "スポットライト+" and "元気" in label[2]
            d = delta if is_target else -150.0
            s = se if is_target else 50.0
            rows.append(produce_pick.PickEval(label, 16000.0 + d, d, 0.6 if d > 0 else 0.4, s))
            raw.append({"index": idx, "eliminated": False})
        return rows, {"ranked": raw}

    monkeypatch.setattr(terminal, "deck_actions", fake_deck_actions)

    guard = ProduceGuard()
    rep = produce.scout_scene(v, st, deals=32, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == expected_kind
    assert rep["planned_tap"] is not None
    if expected_kind == "select_custom_card":
        assert rep["recommendation"]["best"]["target"] == "スポットライト+"
        assert rep["planned_tap"]["label"] == "スポットライト"
    else:
        assert rep["planned_tap"]["label"] == "×終了"
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_option_label_matches_single_jp_ocr_edit_and_rejects_ambiguous():
    opts = ["パラメータ+", "パラメータ上昇回数+", "元気+"]
    assert training._option_label_matches("パラメータ上鼻回数+", "パラメータ上昇回数+", opts)
    assert not training._option_label_matches("パラメータ上鼻回数+", "パラメータ+", opts)
    assert not training._option_label_matches("パラメータ上鼻回教+", "パラメータ上昇回数+", opts)
    assert not training._option_label_matches("パラメータ上昇回数-", "パラメータ上昇回数+", opts)
    assert not training._option_label_matches(
        "パラメータ上降回数+",
        "パラメータ上昇回数+",
        ["パラメータ上昇回数+", "パラメータ下降回数+"],
    )


def test_w9_post_receipt_settled_debit_toast_returns_to_list_and_fails_closed(tmp_path, monkeypatch):
    """Wave 65E: replay Run #25 W9 `特別指導` (`静かな意志+`, `[1, 1, 0]` after `好調+` 40P).

    After `ack_custom_receipt` dismisses `静かな意志+をカスタマイズしました`, the game returns to
    the card detail view at `カスタマイズ上限` (`実行する` dim, `一覧に戻る` secondary, `あと1枚`,
    `メニューを選択してください`, HUD balance already updated to `270`), while leaving the
    spent `-40` speech bubble visible next to `P 270` for several seconds. `_return_to_grid()`
    must recognize that exact settled post-receipt toast and tap `一覧に戻る` instead of stalling
    in `await verified return to training list`, while staying fail-closed on open modals,
    mismatched/multiple debits, missing prompt, or non-matching history.
    """
    import copy
    from pathlib import Path

    from gk.agent import campaign_state

    variant = {
        "effects": [
            {"kind": "value", "line": "好調3ターン", "to": "好調4ターン"},
            {"kind": "add", "to": "元気+9", "after": "好調4ターン"},
        ],
        "source": "master",
        "picks": ["元気追加 + 好調+ Lv1"],
        "pick_counts": [1, 1, 0],
    }

    def _run25_w9_view(
        ts: float = 1798508644.77,
        *,
        include_prompt: bool = True,
        extra_elements: list[El] = (),
    ) -> View:
        els = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "270", "dim"),
            El("button", (0.0593, 0.6281, 0.2741, 0.0708), "元気追加 70", "dim"),
            El("button", (0.363, 0.6281, 0.2741, 0.0708), "好調+ 70", "dim"),
            El("button", (0.6667, 0.6281, 0.2741, 0.0708), "集中+ 40", "dim"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.213, 0.7844, 0.1667, 0.0396), "あと1枚", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0625), "実行する", "dim"),
            El("text", (0.4481, 0.0396, 0.1519, 0.0292), "11/36"),
            El("text", (0.2593, 0.1292, 0.237, 0.0323), "静かな意志+"),
            El("text", (0.2667, 0.1677, 0.4037, 0.0271), "レッスン開始時手札に入る", badge=True),
            El("text", (0.3889, 0.1958, 0.1333, 0.0292), "集中+4"),
            El("text", (0.387, 0.224, 0.2056, 0.0281), "好調4ターン"),
            El("text", (0.3352, 0.25, 0.187, 0.0323), "元気+9"),
            El("text", (0.2704, 0.2823, 0.2259, 0.025), "レッスン中1回"),
            El("text", (0.35, 0.5917, 0.2981, 0.0208), "カスタマイズメニュー"),
            El("text", (0.0722, 0.6969, 0.2574, 0.0208), "カスタマイズ上限"),
            El("text", (0.3704, 0.6969, 0.2648, 0.0208), "カスタマイズ上限"),
            El("text", (0.6685, 0.6937, 0.2722, 0.026), "カスタマイズ上限"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "静かな意志", tile_class="card", ref={"kind": "card", "id": 159}),
        ]
        if include_prompt:
            els.append(El("text", (0.2815, 0.4562, 0.4352, 0.0208), "メニューを選択してください"))
        els.extend(extra_elements)
        return View(els, ts)

    def _make_run25_state(
        run_id: str = "20261229-014327-run25-w9",
        *,
        with_target: bool = True,
        ack_cost: int = 40,
        ack_kind: str = "ack_custom_receipt",
    ) -> produce.ProduceState:
        st = produce.ProduceState(
            run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        st.campaign_origin = run_id
        st.week = 9
        st.total_weeks = 18
        st.midterm_week = 10
        st.stamina = 11
        st.max_stamina = 36
        st.p_points = 270
        st.deck = ["静かな意志+", "ハイタッチ+", "アピール+"]
        st.custom_cards = {"静かな意志+": copy.deepcopy(variant)}
        st.custom_card_slots = {"静かな意志+": [4, 6]}
        st.custom_receipts = {
            "静かな意志+": {"variant": copy.deepcopy(variant), "slot": [4, 6], "copies": 1}
        }
        st.tokubetsu_customize_count = 1
        if with_target:
            st.tokubetsu_target_card = "静かな意志+"
            st.tokubetsu_selected_slot = [4, 6]
        st.history = [
            {
                "step": 1,
                "screen": "consult",
                "week": 9,
                "p_points": 310,
                "dry_run": False,
                "planned_tap": {
                    "label": "実行する",
                    "point": [0.6972, 0.90625],
                    "reason": "confirm verified training at 40P 静かな意志+ 好調+ 1,1,0",
                },
                "recommendation": {
                    "best": {
                        "kind": "confirm_customize",
                        "target": "静かな意志+",
                        "option": "好調+",
                        "variant": copy.deepcopy(variant),
                        "cost": 40,
                        "reason": "verified training card, price, effect and balance",
                    }
                },
            },
            {
                "step": 4,
                "screen": "consult",
                "week": 9,
                "p_points": 270,
                "dry_run": False,
                "planned_tap": {
                    "label": "静かな意志+をカスタマイズしました",
                    "point": [0.4741, 0.7724],
                    "reason": "advance verified training result",
                },
                "recommendation": {
                    "best": {
                        "kind": ack_kind,
                        "target": "静かな意志+",
                        "cost": ack_cost,
                        "balance": 270,
                        "reason": "training completed",
                    }
                },
            },
        ]
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    guard = ProduceGuard()

    # Positive 1: live Step 6 frame with lingering `-40` HUD toast taps 一覧に戻る.
    v_toast = _run25_w9_view(extra_elements=[El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40")])
    rep_toast = produce.scout_scene(v_toast, _make_run25_state(with_target=False), deals=16, guard=guard, training_frame=frame)
    assert rep_toast["recommendation"]["best"]["kind"] == "cancel_custom_picker"
    assert rep_toast["recommendation"]["best"]["target"] == "静かな意志+"
    assert rep_toast["recommendation"]["best"]["reason"] == "verified maximum levels on this card"
    assert rep_toast["planned_tap"] is not None
    assert rep_toast["planned_tap"]["label"] == "一覧に戻る"
    assert rep_toast["planned_tap"]["point"] == pytest.approx([0.29725, 0.84795], abs=1e-4)
    assert guard.check_tap(v_toast, rep_toast["planned_tap"]["label"], rep_toast["planned_tap"]["reason"])["decision"] == "allow"

    # Positive 2: isolated tmp_path restore + replay (matches /tmp/run25_agitato_paused2_scene.json).
    run_id = "20261229-014327-run25-w9-resume"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    saved_st = _make_run25_state(run_id, with_target=False)
    saved = saved_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))
    with (runs_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
        for ev in saved_st.history:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    restored = produce.ProduceState(
        "resumed-run25",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
    )
    v_clean_2 = _run25_w9_view(ts=1798508676.47)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    assert restored.tokubetsu_target_card is None
    rep_resumed = produce.scout_scene(v_clean_2, restored, deals=16, guard=guard, training_frame=frame)
    assert rep_resumed["recommendation"]["best"]["kind"] == "cancel_custom_picker"
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "一覧に戻る"
    assert guard.check_tap(v_clean_2, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    # Negative 1: open dialog / receipt modal must NOT tap 一覧に戻る.
    v_dialog = _run25_w9_view(
        extra_elements=[
            El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40"),
            El("dialog", (0.05, 0.25, 0.90, 0.55), "カスタマイズ実行確認"),
        ]
    )
    rep_dialog = produce.scout_scene(v_dialog, _make_run25_state(), deals=16, guard=guard, training_frame=frame)
    assert rep_dialog["planned_tap"] is None or rep_dialog["planned_tap"]["label"] != "一覧に戻る"

    v_receipt = _run25_w9_view(
        extra_elements=[
            El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40"),
            El("text", (0.15, 0.76, 0.70, 0.03), "静かな意志+をカスタマイズしました"),
        ]
    )
    assert not training._is_settled_receipt_debit(
        v_receipt,
        _make_run25_state(),
        "静かな意志+",
        [El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40")],
    )

    # Negative 2: mismatched fee (-70 vs ack cost 40) or multiple fees must wait fail-closed.
    for extra in (
        [El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-70")],
        [
            El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40"),
            El("text", (0.2611, 0.1050, 0.0907, 0.0312), "-70"),
        ],
    ):
        v_bad_fee = _run25_w9_view(extra_elements=extra)
        rep_bad_fee = produce.scout_scene(v_bad_fee, _make_run25_state(), deals=16, guard=guard, training_frame=frame)
        assert rep_bad_fee["planned_tap"] is None
        assert rep_bad_fee["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Negative 3: missing メニューを選択してください prompt with -40 must wait fail-closed.
    v_no_prompt = _run25_w9_view(
        include_prompt=False,
        extra_elements=[El("text", (0.2611, 0.0729, 0.0907, 0.0312), "-40")],
    )
    rep_no_prompt = produce.scout_scene(v_no_prompt, _make_run25_state(), deals=16, guard=guard, training_frame=frame)
    assert rep_no_prompt["planned_tap"] is None
    assert rep_no_prompt["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Negative 4: non-ack_custom_receipt history with -40 must wait fail-closed.
    rep_non_ack = produce.scout_scene(
        v_toast,
        _make_run25_state(ack_kind="select_custom_option"),
        deals=16,
        guard=guard,
        training_frame=frame,
    )
    assert rep_non_ack["planned_tap"] is None
    assert rep_non_ack["recommendation"]["best"]["reason"] == "await verified return to training list"

    # Optional on-box saved-frame replay when /tmp/run25_agitato_paused2_* exists.
    saved_scene_path = Path("/tmp/run25_agitato_paused2_scene.json")
    saved_frame_path = Path("/tmp/run25_agitato_paused2.jpg")
    if saved_scene_path.exists() and saved_frame_path.exists():
        import cv2

        raw_saved = json.loads(saved_scene_path.read_text(encoding="utf-8"))
        v_saved = View.parse(raw_saved["payload"])
        frame_saved = cv2.imread(str(saved_frame_path))
        st_saved = produce.ProduceState(
            "resumed-run25-saved",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
        )
        campaign_state.restore(tmp_path, st_saved, expected_id=run_id)
        rep_saved = produce.scout_scene(v_saved, st_saved, deals=16, guard=guard, training_frame=frame_saved)
        assert rep_saved["recommendation"]["best"]["kind"] == "cancel_custom_picker"
        assert rep_saved["planned_tap"] is not None
        assert rep_saved["planned_tap"]["label"] == "一覧に戻る"
        assert guard.check_tap(v_saved, rep_saved["planned_tap"]["label"], rep_saved["planned_tap"]["reason"])["decision"] == "allow"


def test_wave72j_training_confirm_icon_prefixed_header_unit():
    """Wave 72J: `training_debit._is_header_el` / `_header_el` / `present` accept at most one
    leading non-Japanese, non-currency icon-glyph misread (e.g. `9 カスタマイズ実行確認`) on
    non-primary `button`/`text` headers, while failing closed on primary buttons, dialogs,
    multi-char/Japanese/currency/sign prefixes, trailing text, and duplicate headers."""
    from gk.agent import training_debit

    box = (0.037, 0.1417, 0.7667, 0.049)

    for el in (
        El("button", box, "カスタマイズ実行確認", "secondary"),
        El("text", box, "カスタマイズ実行確認"),
        El("button", box, "9 カスタマイズ実行確認", "secondary"),
        El("button", box, "9カスタマイズ実行確認", "secondary"),
        El("button", box, "● カスタマイズ実行確認", "secondary"),
        El("text", box, "Q カスタマイズ実行確認"),
    ):
        v = View([el], 100.0)
        assert training_debit._is_header_el(el) is True
        assert training_debit.present(v) is True
        assert training_debit._header_el(v) is el

    for bad in (
        El("button", box, "カスタマイズ実行確認", "primary"),
        El("button", box, "9 カスタマイズ実行確認", "primary"),
        El("dialog", box, "カスタマイズ実行確認"),
        El("tile", box, "カスタマイズ実行確認", tile_class="card"),
        El("button", box, "10 カスタマイズ実行確認", "secondary"),
        El("button", box, "あカスタマイズ実行確認", "secondary"),
        El("button", box, "ジュエル カスタマイズ実行確認", "secondary"),
        El("button", box, "¥ カスタマイズ実行確認", "secondary"),
        El("button", box, "￥カスタマイズ実行確認", "secondary"),
        El("button", box, "$カスタマイズ実行確認", "secondary"),
        El("button", box, "P カスタマイズ実行確認", "secondary"),
        El("button", box, "pカスタマイズ実行確認", "secondary"),
        El("button", box, "- カスタマイズ実行確認", "secondary"),
        El("button", box, "+カスタマイズ実行確認", "secondary"),
        El("button", box, "×カスタマイズ実行確認", "secondary"),
        El("button", box, "カスタマイズ実行確認テスト", "secondary"),
        El("button", box, "購入確認", "secondary"),
    ):
        v = View([bad], 100.0)
        assert training_debit._is_header_el(bad) is False, f"unexpected match for {bad}"
        assert training_debit.present(v) is False, f"unexpected present for {bad}"
        assert training_debit._header_el(v) is None

    # Duplicate headers: `present()` stays True so it never falls through to generic
    # `confirm_dialog`, while `_header_el()` fails closed (`None`).
    v_dup = View(
        [
            El("button", box, "カスタマイズ実行確認", "secondary"),
            El("button", (0.037, 0.20, 0.7667, 0.049), "9 カスタマイズ実行確認", "secondary"),
        ],
        100.0,
    )
    assert training_debit.present(v_dup) is True
    assert training_debit._header_el(v_dup) is None


def test_wave72j_saki_w9_confirm_modal_icon_prefixed_header_replay(tmp_path, monkeypatch):
    """Wave 72J: Replay Speedrun Idol #1 (`花海咲季【Agitato】`) W9 `特別指導`
    `カスタマイズ実行確認` modal (`えいえいおー+` `やる気分パラメータ追加` `70P`, `130→60`):
    when 1x OCR merges the left icon as `9 カスタマイズ実行確認`, `training_debit.present()`,
    `_restore_training_menu()`, `verify()`, `receipt_lines()`, and Rust `guard_check_training`
    must all recognize and verify the modal cleanly instead of falling through to generic
    `confirm_dialog` (`blind_confirm`), while still failing closed on forbidden prefixes or danger."""
    from dataclasses import replace
    from pathlib import Path
    from gk.agent import produce_guard, training_debit

    data_root = Path("/media/gakumas/data")
    if not (data_root / "master" / "customs.json").exists():
        pytest.skip("master customs.json not present")
    (tmp_path / "master").symlink_to(data_root / "master")

    def _make_saki_confirm_view(
        ts: float,
        *,
        header_text: str = "9 カスタマイズ実行確認",
        extra_elements: list[El] = (),
    ) -> View:
        els = [
            El("button", (0.0556, 0.025, 0.3963, 0.099), "-70", "secondary"),
            El("button", (0.037, 0.1417, 0.7667, 0.049), header_text, "secondary"),
            El("text", (0.3833, 0.2708, 0.2315, 0.025), "やる気分パラメー"),
            El("text", (0.4481, 0.2875, 0.1019, 0.025), "夕追加"),
            El("text", (0.4889, 0.3167, 0.0593, 0.025), "70"),
            El("button", (0.0741, 0.6604, 0.4185, 0.075), "130", "secondary"),
            El("button", (0.4926, 0.6604, 0.1463, 0.075), "→", "secondary"),
            El("button", (0.6389, 0.6604, 0.287, 0.075), "60", "secondary"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", "primary"),
            El("text", (0.4519, 0.051, 0.1426, 0.0292), "39/43"),
            El("text", (0.5074, 0.0844, 0.1, 0.0312), "150"),
            El("text", (0.0833, 0.2167, 0.8241, 0.024), "Pポイントを消費して以下のカスタマイズを実行します"),
            El("text", (0.0759, 0.3573, 0.1204, 0.0302), "実行後"),
            El("text", (0.2944, 0.4021, 0.2667, 0.0281), "えいえいお一+"),
            El("text", (0.2278, 0.4125, 0.0278, 0.0115), "2"),
            El("text", (0.3667, 0.424, 0.1852, 0.0344), "元気+2"),
            El("text", (0.413, 0.4552, 0.1685, 0.0281), "やる気+4"),
            El("text", (0.4185, 0.4854, 0.4722, 0.024), "やる気の110％分パラメータ上"),
            El("text", (0.2944, 0.5146, 0.0407, 0.0229), "昇"),
            El("text", (0.3574, 0.7708, 0.3148, 0.024), "次回以降表示しない"),
            El("text", (0.187, 0.8094, 0.6278, 0.025), "「メニュ>設定」からいつでも変更できます。"),
            El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            El("tile", (0.0778, 0.4031, 0.2, 0.1125), "えいえいおー", tile_class="card", ref={"kind": "card", "id": 78}),
            *extra_elements,
        ]
        return View(els, ts, (540, 960))

    run_id = "20261230-130514-wave72j-saki"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    seed_st = produce.ProduceState(
        run_id,
        scenario="初",
        difficulty="legend",
        idol="花海咲季【Agitato】",
        plan="ロジック",
        dry_run=False,
    )
    seed_st.campaign_origin = run_id
    seed_st.week = 9
    seed_st.total_weeks = 18
    seed_st.midterm_week = 10
    seed_st.p_points = 130
    seed_st.deck = ["えいえいおー+", "ワクワクが止まらない+"]
    step_master = next(
        s for s in produce._training_steps("えいえいおー+", seed_st)
        if s["option_label"] == "やる気分パラメータ追加"
    )
    variant = step_master["record"]
    cost = step_master["cost"]
    assert cost == 70
    seed_st.history = [
        {
            "screen": "week_schedule",
            "week": 9,
            "p_points": 200,
            "planned_tap": {"label": "特別指導", "point": [0.614, 0.782], "reason": "select special guidance"},
            "recommendation": {"kind": "special_guidance"},
        },
        {
            "screen": "consult",
            "week": 9,
            "p_points": 130,
            "planned_tap": {"label": "えいえいおー+", "point": [0.5, 0.677], "reason": "select"},
            "recommendation": {
                "best": {
                    "kind": "select_custom_card",
                    "target": "えいえいおー+",
                    "option": "やる気分パラメータ追加",
                    "step_label": "やる気分パラメータ追加",
                    "cost": cost,
                    "slot": [5, 7],
                }
            },
        },
        {
            "screen": "consult",
            "week": 9,
            "p_points": 130,
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785], "reason": "open"},
            "recommendation": {
                "best": {
                    "kind": "tap_customize",
                    "target": "えいえいおー+",
                    "slot": [5, 7],
                    "option": "やる気分パラメータ追加",
                    "step_label": "やる気分パラメータ追加",
                    "cost": cost,
                }
            },
        },
        {
            "screen": "consult",
            "week": 9,
            "p_points": 130,
            "planned_tap": {"label": "やる気分パラメー", "point": [0.5, 0.6635], "reason": "preview"},
            "recommendation": {
                "best": {
                    "kind": "select_custom_option",
                    "target": "えいえいおー+",
                    "option": "やる気分パラメータ追加",
                    "step_label": "やる気分パラメータ追加",
                    "cost": cost,
                    "variant": variant,
                }
            },
        },
        {
            "screen": "consult",
            "week": 9,
            "p_points": 130,
            "planned_tap": {"label": "実行する", "point": [0.6898, 0.8469], "reason": "review"},
            "recommendation": {
                "best": {
                    "kind": "tap_customize_confirm",
                    "target": "えいえいおー+",
                    "option": "やる気分パラメータ追加",
                    "step_label": "やる気分パラメータ追加",
                    "cost": cost,
                    "variant": variant,
                }
            },
        },
    ]
    saved = seed_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    # Positive: both `9 カスタマイズ実行確認` and clean `カスタマイズ実行確認` restore, verify,
    # normalize for Rust `guard_check_training`, and allow the verified `実行する` tap.
    for hdr in ("9 カスタマイズ実行確認", "カスタマイズ実行確認"):
        v1 = _make_saki_confirm_view(1798636478.0, header_text=hdr)
        v2 = _make_saki_confirm_view(1798636479.0, header_text=hdr)
        assert training_debit.present(v1) is True
        assert training_debit._incomplete_debit(v1) is False
        st = produce.ProduceState("replay-72j", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック")
        produce._restore_training_menu(tmp_path, st, run_id, (v1, v2), frames=(frame, frame))
        step = training_debit.quoted_step(st)
        ex = training_debit.verify(v2, st, step, frame)
        assert ex is not None
        assert ex.text == "実行する"
        levels = ",".join(map(str, step["record"]["pick_counts"]))
        reason = f"confirm verified training at {step['cost']}P {st.tokubetsu_target_card} {step['option_label']} {levels}"
        guard = ProduceGuard()
        st.training_execution = (v2.ts, ex.centre, reason)
        audit = guard.check_training(v2, ex.text, reason, ex.centre, st, tmp_path)
        assert audit["decision"] == "allow"

    # Negative: forbidden header prefix (`P カスタマイズ実行確認`, `10 カスタマイズ実行確認`)
    # or any danger cue (`ジュエル`) must fail closed in `verify()` and `check_training()`.
    st_neg = produce.ProduceState("replay-72j-neg", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック")
    v_ok1 = _make_saki_confirm_view(1798636478.0)
    v_ok2 = _make_saki_confirm_view(1798636479.0)
    produce._restore_training_menu(tmp_path, st_neg, run_id, (v_ok1, v_ok2), frames=(frame, frame))
    step_neg = training_debit.quoted_step(st_neg)
    levels_neg = ",".join(map(str, step_neg["record"]["pick_counts"]))
    reason_neg = f"confirm verified training at {step_neg['cost']}P {st_neg.tokubetsu_target_card} {step_neg['option_label']} {levels_neg}"
    for bad_view in (
        _make_saki_confirm_view(1798636480.0, header_text="P カスタマイズ実行確認"),
        _make_saki_confirm_view(1798636480.0, header_text="10 カスタマイズ実行確認"),
        _make_saki_confirm_view(
            1798636480.0,
            header_text="9 カスタマイズ実行確認",
            extra_elements=[El("text", (0.20, 0.24, 0.30, 0.025), "ジュエル消費")],
        ),
    ):
        assert training_debit.verify(bad_view, st_neg, step_neg, frame) is None
        guard_neg = ProduceGuard()
        exec_el = next(e for e in bad_view.all("button") if e.text == "実行する")
        st_neg.training_execution = (bad_view.ts, exec_el.centre, reason_neg)
        with pytest.raises(produce_guard.GuardBlocked):
            guard_neg.check_training(bad_view, exec_el.text, reason_neg, exec_el.centre, st_neg, tmp_path)

    # Optional on-box saved-frame replay when `/tmp/speedrun_paused7_*` exists (real `tile_evidence`).
    saved_scene = Path("/tmp/speedrun_paused7_scene.json")
    saved_frame = Path("/tmp/speedrun_paused7.jpg")
    if saved_scene.exists() and saved_frame.exists():
        import cv2

        monkeypatch.undo()
        raw_saved = json.loads(saved_scene.read_text(encoding="utf-8"))
        v_disk = View.parse(raw_saved["payload"])
        v_disk = View(v_disk.elements, raw_saved["ts"], v_disk.size)
        v_disk_prefixed = View(
            [replace(e, text="9 カスタマイズ実行確認") if e.text == "カスタマイズ実行確認" else e for e in v_disk.elements],
            v_disk.ts,
            v_disk.size,
        )
        frame_disk = cv2.imread(str(saved_frame))
        for v_live in (v_disk, v_disk_prefixed):
            v_live2 = View(v_live.elements, v_live.ts + 1.0, v_live.size)
            st_live = produce.ProduceState("replay-72j-disk", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック")
            produce._restore_training_menu(tmp_path, st_live, run_id, (v_live, v_live2), frames=(frame_disk, frame_disk))
            step_live = training_debit.quoted_step(st_live)
            ex_live = training_debit.verify(v_live2, st_live, step_live, frame_disk)
            assert ex_live is not None
            lv = ",".join(map(str, step_live["record"]["pick_counts"]))
            rsn = f"confirm verified training at {step_live['cost']}P {st_live.tokubetsu_target_card} {step_live['option_label']} {lv}"
            st_live.training_execution = (v_live2.ts, ex_live.centre, rsn)
            assert ProduceGuard().check_training(v_live2, ex_live.text, rsn, ex_live.centre, st_live, tmp_path)["decision"] == "allow"


def test_wave72m_wide_in_tile_stamina_badge_debit_verify_and_resume(monkeypatch, tmp_path):
    """Wave 72M: Speedrun Idol #1 (`花海咲季【Agitato】`) W17 `特別指導` (`気まぐれハート+`
    `元気追加` `70P`, `205→135P`) paused with `fresh training receipt required` because PP-OCR
    boxed the bottom-right in-tile stamina cost heart `-1` at `w/tw = 0.278` (exceeding `0.25`).
    Verify widening `is_tile_stamina_cost_badge` to `<= 0.32` + trimming the stripped leading `-`
    width in `receipt_lines()` passes `verify()`, `plan()`, `_restore_training_menu()`, and Rust
    `ProduceGuard.check_training()`, while all mismatch/tamper cases fail closed."""
    import asyncio
    import os
    from dataclasses import replace
    from pathlib import Path
    from types import SimpleNamespace
    from gk.agent import produce_guard, training_debit
    from gk.agent.produce_guard import ProduceGuard

    # 1. Unit checks on `is_tile_stamina_cost_badge` width bounds & fail-closed guards.
    tile = El("tile", (0.0778, 0.4031, 0.2, 0.1125), "気まぐれハート", tile_class="card", ref={"kind": "card", "id": 182})
    wide_badge = El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-1")  # w/tw = 0.278
    wide_unicode = El("text", (0.2148, 0.4875, 0.0556, 0.0208), "−1")
    two_digit = El("text", (0.212, 0.4875, 0.060, 0.0208), "-10")  # w/tw = 0.300
    narrow_badge = El("text", (0.250, 0.4875, 0.012, 0.0208), "-1")  # w/tw = 0.060
    assert training.is_tile_stamina_cost_badge(wide_badge, tile, {1})
    assert training.is_tile_stamina_cost_badge(wide_unicode, tile, {1})
    assert training.is_tile_stamina_cost_badge(two_digit, tile, {10})
    assert training.is_tile_stamina_cost_badge(narrow_badge, tile, {1})
    for bad_el in (
        El("text", (0.210, 0.4875, 0.066, 0.0208), "-1"),               # w/tw = 0.33 > 0.32
        El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-2"),             # wrong stamina cost
        El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-1P"),            # P-point debit suffix
        El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-0"),             # zero
        El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-01"),            # leading zero
        El("button", (0.2148, 0.4875, 0.0556, 0.0208), "-1", "secondary"),
        El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-1", "dim"),
        El("text", (0.200, 0.4875, 0.0556, 0.0208), "-1"),              # x <= tx + 0.65*tw
        El("text", (0.2148, 0.460, 0.0556, 0.0208), "-1"),              # y <= ty + 0.65*th
        El("text", (0.230, 0.4875, 0.0556, 0.0208), "-1"),              # x + w > tx + tw
    ):
        assert not training.is_tile_stamina_cost_badge(bad_el, tile, {1})

    # 2. Isolated `tmp_path` campaign & masterdata setup matching Saki W17 `特別指導`.
    data_root = Path(os.environ.get("GK_DATA", "/media/gakumas/data"))
    if not (data_root / "master" / "customs.json").exists():
        pytest.skip("master customs.json not present")
    (tmp_path / "master").symlink_to(data_root / "master")

    def _make_w17_confirm_view(
        ts: float,
        *,
        stamina_el: El | None = None,
        extra_elements: list[El] = (),
    ) -> View:
        els = [
            El("button", (0.0556, 0.025, 0.3963, 0.099), "-70", "secondary"),
            El("button", (0.037, 0.1417, 0.7667, 0.049), "カスタマイズ実行確認", "secondary"),
            El("text", (0.4093, 0.3198, 0.0315, 0.0177), "P"),
            El("text", (0.4241, 0.2781, 0.1519, 0.0281), "元気追加"),
            El("text", (0.4889, 0.3167, 0.0593, 0.025), "70"),
            El("button", (0.0741, 0.6604, 0.4852, 0.075), "205", "secondary"),
            El("button", (0.5593, 0.6604, 0.3667, 0.075), "135", "secondary"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "実行する", "primary"),
            El("text", (0.4648, 0.0531, 0.1278, 0.026), "43/43"),
            El("text", (0.5074, 0.0844, 0.0963, 0.0312), "205"),
            El("text", (0.0852, 0.2188, 0.8222, 0.0208), "Pポイントを消費して以下のカスタマイズを実行します"),
            El("text", (0.0759, 0.3573, 0.1204, 0.0302), "実行後"),
            El("text", (0.2204, 0.4115, 0.037, 0.0187), "3", badge=True),
            El("text", (0.2907, 0.4, 0.3074, 0.0302), "気まぐれハート+"),
            El("text", (0.4093, 0.4281, 0.1222, 0.026), "元気+3"),
            El("text", (0.4093, 0.4531, 0.1556, 0.0281), "やる気+6"),
            El("text", (0.3611, 0.4813, 0.4481, 0.024), "スキルカード使用数追加+1"),
            El("text", (0.3185, 0.5073, 0.3222, 0.024), "スキルカードを引く"),
            El("text", (0.3167, 0.5323, 0.6093, 0.0271), "眠気を山札のランダムな位置に生成"),
            El("text", (0.3574, 0.5573, 0.1759, 0.0281), "元気+4"),
            El("text", (0.2926, 0.5865, 0.3481, 0.024), "重複不可レッスン中1回"),
            El("text", (0.3593, 0.7729, 0.3111, 0.0208), "次回以降表示しない"),
            El("text", (0.1852, 0.8094, 0.6296, 0.025), "「メ二ュ>設定」からいつでも変更できます。"),
            El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
            tile,
            El("tile", (0.0519, 0.9073, 0.0852, 0.0531), "センブリソーダ", tile_class="drink", ref={"kind": "drink", "id": 13}),
        ]
        if stamina_el is not None:
            els.append(stamina_el)
        els.extend(extra_elements)
        return View(els, ts, (540, 960))

    run_id = "20261230-140344-初-legend-花海咲季_Agitato_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    seed_st = produce.ProduceState(
        run_id,
        scenario="初",
        difficulty="legend",
        idol="花海咲季【Agitato】",
        plan="ロジック",
        dry_run=False,
    )
    seed_st.week = 17
    seed_st.total_weeks = 18
    seed_st.midterm_week = 10
    seed_st.p_points = 205
    seed_st.stamina = 43
    seed_st.max_stamina = 43
    seed_st.stats = {"vo": 713, "da": 1179, "vi": 2218}
    seed_st.deck = ["気まぐれハート+"]
    seed_st.campaign_origin = run_id
    seed_st.final_visit_confirmed = True
    step_master = next(
        s for s in produce._training_steps("気まぐれハート+", seed_st)
        if s["option_label"] == "元気追加"
    )
    variant = step_master["record"]
    cost = step_master["cost"]
    assert cost == 70
    seed_st.history = [
        {
            "screen": "week_schedule",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "特别指導", "point": [0.6121, 0.8427], "reason": "go"},
            "recommendation": {"kind": "special_guidance"},
        },
        {
            "screen": "week_schedule",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "特别指導", "point": [0.6111, 0.8333], "reason": "confirm"},
            "recommendation": {"kind": "confirm_selected"},
        },
        {
            "screen": "consult",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "気まぐれハート", "point": [0.8333, 0.5532], "reason": "pick"},
            "recommendation": {
                "best": {
                    "kind": "select_custom_card",
                    "target": "気まぐれハート+",
                    "option": "元気追加",
                    "step_label": "元気追加",
                    "cost": cost,
                    "slot": [8, 6],
                }
            },
        },
        {
            "screen": "consult",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.8479], "reason": "open"},
            "recommendation": {
                "best": {
                    "kind": "tap_customize",
                    "target": "気まぐれハート+",
                    "slot": [8, 6],
                    "option": "元気追加",
                    "step_label": "元気追加",
                    "cost": cost,
                }
            },
        },
        {
            "screen": "consult",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "元気追加", "point": [0.5001, 0.6635], "reason": "preview"},
            "recommendation": {
                "best": {
                    "kind": "select_custom_option",
                    "target": "気まぐれハート+",
                    "option": "元気追加",
                    "step_label": "元気追加",
                    "cost": cost,
                    "variant": variant,
                }
            },
        },
        {
            "screen": "consult",
            "week": 17,
            "p_points": 205,
            "planned_tap": {"label": "実行する", "point": [0.6899, 0.8469], "reason": "review"},
            "recommendation": {
                "best": {
                    "kind": "tap_customize_confirm",
                    "target": "気まぐれハート+",
                    "option": "元気追加",
                    "step_label": "元気追加",
                    "cost": cost,
                    "variant": variant,
                }
            },
        },
    ]
    saved = seed_st.to_dict()
    saved["status"] = "stopped"
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    # 3. Positive: wide `-1` (`w/tw = 0.278`) and narrow `-1` (`w/tw = 0.060`) both trim into
    # Rust's `[0.04, 0.25)*tw` band, pass `verify()`, `plan()`, and `ProduceGuard.check_training()`.
    for badge in (wide_badge, narrow_badge):
        v1 = _make_w17_confirm_view(1798639900.0, stamina_el=badge)
        v2 = _make_w17_confirm_view(1798639901.0, stamina_el=badge)
        rv = training_debit.receipt_lines(v2)
        stripped = [e for e in rv.elements if e.kind == "text" and e.text == "1"]
        assert len(stripped) == 1
        assert 0.04 <= stripped[0].box[2] / tile.box[2] < 0.25
        assert stripped[0].box[0] + stripped[0].box[2] == pytest.approx(badge.box[0] + badge.box[2])
        st = produce.ProduceState("replay-72m", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック", dry_run=False)
        produce._restore_training_menu(tmp_path, st, run_id, (v1, v2), frames=(frame, frame))
        step = training_debit.quoted_step(st)
        ex = training_debit.verify(v2, st, step, frame)
        assert ex is not None and ex.text == "実行する"
        st.training_authorization = (v2.ts, ex.centre)
        rep = asyncio.run(training_debit.plan(SimpleNamespace(frame=lambda: _async_val(frame)), v2, st, {"parsed": {}}))
        tap = rep["planned_tap"]
        assert tap is not None and tap["label"] == "実行する"
        assert ProduceGuard().check_training(v2, tap["label"], tap["reason"], tuple(tap["point"]), st, tmp_path)["decision"] == "allow"

    # 4. Negative fail-closed: wrong stamina cost, oversized badge, duplicate badge, or stray `-1`
    # outside the tile corner must all be rejected by BOTH `verify()` and `ProduceGuard.check_training()`.
    st_neg = produce.ProduceState("replay-72m-neg", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック", dry_run=False)
    v_ok1 = _make_w17_confirm_view(1798639900.0, stamina_el=wide_badge)
    v_ok2 = _make_w17_confirm_view(1798639901.0, stamina_el=wide_badge)
    produce._restore_training_menu(tmp_path, st_neg, run_id, (v_ok1, v_ok2), frames=(frame, frame))
    step_neg = training_debit.quoted_step(st_neg)
    lv_neg = ",".join(map(str, step_neg["record"]["pick_counts"]))
    reason_neg = f"confirm verified training at {step_neg['cost']}P {st_neg.tokubetsu_target_card} {step_neg['option_label']} {lv_neg}"
    for bad_view in (
        _make_w17_confirm_view(1798639902.0, stamina_el=El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-2")),
        _make_w17_confirm_view(1798639902.0, stamina_el=El("text", (0.210, 0.4875, 0.066, 0.0208), "-1")),
        _make_w17_confirm_view(
            1798639902.0,
            stamina_el=wide_badge,
            extra_elements=[El("text", (0.220, 0.485, 0.045, 0.020), "-1")],
        ),
        _make_w17_confirm_view(
            1798639902.0,
            stamina_el=wide_badge,
            extra_elements=[El("text", (0.40, 0.08, 0.05, 0.025), "-1")],
        ),
    ):
        assert training_debit.verify(bad_view, st_neg, step_neg, frame) is None
        exec_el = next(e for e in bad_view.all("button") if e.text == "実行する")
        st_neg.training_execution = (bad_view.ts, exec_el.centre, reason_neg)
        with pytest.raises(produce_guard.GuardBlocked):
            ProduceGuard().check_training(bad_view, exec_el.text, reason_neg, exec_el.centre, st_neg, tmp_path)

    # 5. Optional on-box saved-frame replay when `/tmp/speedrun_paused10_*` exists (real `tile_evidence`).
    saved_scene = Path("/tmp/speedrun_paused10_scene.json")
    saved_frame = Path("/tmp/speedrun_paused10.jpg")
    if saved_scene.exists() and saved_frame.exists():
        import cv2

        monkeypatch.undo()
        raw_saved = json.loads(saved_scene.read_text(encoding="utf-8"))
        v_disk = View.parse(raw_saved["payload"])
        v_disk = View(v_disk.elements, raw_saved["ts"], v_disk.size)
        v_disk2 = replace(v_disk, ts=v_disk.ts + 0.5)
        frame_disk = cv2.imread(str(saved_frame))
        st_live = produce.ProduceState("replay-72m-disk", scenario="初", difficulty="legend", idol="花海咲季【Agitato】", plan="ロジック", dry_run=False)
        produce._restore_training_menu(tmp_path, st_live, run_id, (v_disk, v_disk2), frames=(frame_disk, frame_disk))
        step_live = training_debit.quoted_step(st_live)
        ex_live = training_debit.verify(v_disk2, st_live, step_live, frame_disk)
        assert ex_live is not None and ex_live.text == "実行する"
        st_live.training_authorization = (v_disk2.ts, ex_live.centre)
        rep_live = asyncio.run(training_debit.plan(SimpleNamespace(frame=lambda: _async_val(frame_disk)), v_disk2, st_live, {"parsed": {}}))
        tap_live = rep_live["planned_tap"]
        assert tap_live is not None and tap_live["label"] == "実行する"
        assert ProduceGuard().check_training(v_disk2, tap_live["label"], tap_live["reason"], tuple(tap_live["point"]), st_live, tmp_path)["decision"] == "allow"


async def _async_val(val):
    return val


def test_wave76v_exit_confirm_blurred_hud_ppoints_and_fail_closed(tmp_path: Path, monkeypatch):
    """Wave 76V: `特別指導終了確認` with blurred top-HUD P-point OCR misread (`430` -> `630`)
    after scored `no positive training gain` exit must confirm `終了する` in-session and on
    `resume_campaign` without corrupting `p_points`, while staying fail-closed on unrequested
    modals, unscored exits, explicit/foreground balance conflicts, and dangerous dialogs."""
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from gk.agent import account_guard, produce_guard

    def _make_blurred_exit_confirm(
        ts: float,
        *,
        hud_el: El | None = El("text", (0.5278, 0.0896, 0.0704, 0.0198), "630"),
        extra: tuple[El, ...] = (),
        y_shift: float = 0.0,
    ) -> View:
        def _shift(el: El) -> El:
            if not y_shift:
                return el
            x, y, w, h = el.box
            return replace(el, box=(x, y + y_shift, w, h))

        els = [
            _shift(El("button", (0.037, 0.7073, 0.7667, 0.049), "特別指導終了確認", state="dim")),
            _shift(El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary")),
            _shift(El("button", (0.5222, 0.8771, 0.35, 0.0583), "終了する", state="primary")),
            _shift(El("text", (0.0815, 0.7833, 0.737, 0.024), "まだカスタマイズ可能なスキルカードがあります")),
            _shift(El("text", (0.0796, 0.8115, 0.5667, 0.024), "特別指導を終了してよろしいですか？")),
            _shift(El("tile", (0.0778, 0.4969, 0.1944, 0.1083), "オトメゴコロ", tile_class="card")),
            _shift(El("tile", (0.2926, 0.4969, 0.1981, 0.1094), "手拍子", tile_class="card")),
        ]
        if hud_el is not None:
            els.append(_shift(hud_el))
        els.extend(extra)
        return View(ts=ts, elements=els, size=(540, 960))

    def _write_campaign(
        data_dir: Path, run_id: str, *, include_exit: bool = True, scored: bool = True
    ) -> produce.ProduceState:
        runs_dir = data_dir / "produce" / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        events = [
            {
                "ts": 1798776892.5,
                "step": 212,
                "screen": "week_schedule",
                "week": 9,
                "p_points": 360,
                "dry_run": False,
                "recommendation": {"kind": "special_guidance"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.8427]},
            },
            {
                "ts": 1798776894.0,
                "step": 213,
                "screen": "week_schedule",
                "week": 9,
                "p_points": 360,
                "dry_run": False,
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.8427]},
            },
        ]
        if include_exit:
            events.append({
                "ts": 1798776936.4,
                "step": 220,
                "screen": "consult",
                "week": 9,
                "p_points": 430,
                "dry_run": False,
                "recommendation": {
                    "best": {"kind": "exit", "reason": "no positive training gain", "scored": scored},
                    "options": [],
                },
                "planned_tap": {"label": "×終了", "point": [0.8926, 0.84795]},
                "training": {"deals": 16, "budget": 430, "visible": ["オトメゴコロ+"], "candidates": []},
            })
        st = produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            known_plan="ロジック",
            dry_run=False,
            status="stopped",
            week=9,
            stamina=28,
            max_stamina=36,
            p_points=430,
            stats={"vo": 379, "da": 803, "vi": 765},
            deck=["笑顔の基本+", "オトメゴコロ+", "手拍子+", "思い出し笑い+", "励まし+"],
            items=["夢へのライフログ+"],
            drinks=["厳選初星ティー"],
            campaign_origin=run_id,
        )
        snap = st.to_dict()
        snap["history"] = list(events)
        snap["updated_at"] = 1798776948.3
        (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))
        (runs_dir / f"{run_id}.jsonl").write_text(
            "\n".join(json.dumps(ev, ensure_ascii=False) for ev in events) + "\n"
        )
        st.prior_history = list(events)
        return st

    # 1. Unit checks on `training.exit_confirm_balance_ok` (positive + shifted + negatives).
    v_live = _make_blurred_exit_confirm(1798776938.4)
    cs_live = produce.parse_consult_screen(v_live)
    assert cs_live.is_exit_confirm and cs_live.is_tokubetsu_shido and cs_live.p_points == 630
    assert training.exit_confirm_balance_ok(v_live, cs_live, 430) is True
    assert training.exit_confirm_balance_ok(v_live, cs_live, None) is False

    for variant in (
        _make_blurred_exit_confirm(1798776938.4, hud_el=None),
        _make_blurred_exit_confirm(1798776938.4, hud_el=El("text", (0.5278, 0.0896, 0.0704, 0.0198), "43")),
        _make_blurred_exit_confirm(1798776938.4, hud_el=El("text", (0.5278, 0.0896, 0.0704, 0.0198), "P630")),
        _make_blurred_exit_confirm(1798776938.4, hud_el=El("text", (0.42, 0.06, 0.18, 0.04), "28/36 630")),
        _make_blurred_exit_confirm(1798776938.4, y_shift=0.03),
    ):
        assert training.exit_confirm_balance_ok(variant, produce.parse_consult_screen(variant), 430) is True

    for bad_variant in (
        _make_blurred_exit_confirm(
            1798776938.4,
            hud_el=El("text", (0.35, 0.08, 0.30, 0.024), "所持Pポイント 630"),
        ),
        _make_blurred_exit_confirm(
            1798776938.4,
            hud_el=El("button", (0.5278, 0.0896, 0.0704, 0.0198), "630", state="secondary"),
        ),
        _make_blurred_exit_confirm(
            1798776938.4,
            hud_el=El("text", (0.5278, 0.0896, 0.0704, 0.0198), "630"),
            extra=(El("text", (0.45, 0.76, 0.10, 0.022), "630"),),
        ),
    ):
        assert training.exit_confirm_balance_ok(bad_variant, produce.parse_consult_screen(bad_variant), 430) is False

    # 2. In-session replay right after step 220 (`no positive training gain`, scored=True).
    guard = ProduceGuard()
    st_in = _write_campaign(tmp_path / "in_session", "20270101-035659-初-legend-w76v-in")
    st_in.history = list(st_in.prior_history)
    st_in.prior_history = []
    st_in.tokubetsu_pending_confirm = ("exit_scored", 1798776936.4, 430)
    rep_in = produce.scout_scene(v_live, st_in, guard=guard)
    assert rep_in["recommendation"]["best"]["kind"] == "confirm_exit"
    assert rep_in["planned_tap"] is not None
    assert rep_in["planned_tap"]["label"] == "終了する"
    assert st_in.p_points == 430
    assert guard.check_tap(v_live, rep_in["planned_tap"]["label"], rep_in["planned_tap"]["reason"])["decision"] == "allow"
    cap = account_guard.capability_for(rep_in, st_in)
    lease = account_guard.lease_for(st_in, "consult")
    assert cap == {"kind": "exit_visit"} and lease == "in_produce"
    assert account_guard.authorize(v_live, cs_live.confirm_el, rep_in["planned_tap"]["point"], None, cap, lease)["allowed"] is True

    # 3. Full `produce_play` `resume_campaign` replay onto blurred `特別指導終了確認` (enforce AccountGuard).
    resume_dir = tmp_path / "resume_ok"
    run_id = "20270101-035659-初-legend-w76v-resume"
    _write_campaign(resume_dir, run_id, include_exit=True, scored=True)
    v_res_1 = _make_blurred_exit_confirm(1798776962.0)
    v_res_2 = _make_blurred_exit_confirm(1798776963.0, hud_el=None)  # blur drops on 2nd frame
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "enforce")

    class _FakeResumeRun:
        def __init__(self) -> None:
            self.args = {
                "resume_campaign": run_id,
                "dry_run": "0",
                "max_steps": "1",
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【白線】",
                "think": "0.0",
            }
            self.taps: list[tuple[str, str]] = []
            self.steps: list[str] = []
            self._views = [v_res_1, v_res_2]
            self._idx = 0
            self.service = SimpleNamespace(cfg=SimpleNamespace(data=resume_dir))

        async def scene(self, pred=None, what="", timeout=10):
            while self._idx < len(self._views):
                vw = self._views[self._idx]
                self._idx += 1
                if pred is None or pred(vw):
                    return vw
            vw = replace(v_res_2, ts=v_res_2.ts + self._idx)
            self._idx += 1
            return vw

        async def frame(self):
            return np.zeros((960, 540, 3), dtype=np.uint8)

        async def tap(self, el, reason="", **kwargs):
            self.taps.append((getattr(el, "text", str(el)), reason))

        async def step(self, msg):
            self.steps.append(msg)

    fake_run = _FakeResumeRun()
    summary = asyncio.run(produce.produce_play(fake_run))
    assert summary.startswith("reached max_steps=1"), summary
    assert fake_run.taps == [("終了する", "confirm verified 特別指導 exit")]
    resumed_snaps = sorted((resume_dir / "produce" / "runs").glob("*.json"), key=lambda p: p.stat().st_mtime)
    newest = json.loads(resumed_snaps[-1].read_text())
    assert newest["p_points"] == 430

    # 4. Negative fail-closed: unrequested `特別指導終了確認` (no prior `exit`) never confirms `終了する`.
    unreq_dir = tmp_path / "unreq"
    unreq_id = "20270101-035659-初-legend-w76v-unreq"
    st_unreq = _write_campaign(unreq_dir, unreq_id, include_exit=False)
    rep_unreq = produce.scout_scene(v_live, st_unreq, guard=guard)
    assert rep_unreq["planned_tap"] is None
    assert rep_unreq["recommendation"]["best"]["reason"] == "missing or stale training confirmation evidence"
    assert st_unreq.p_points == 430
    with pytest.raises(ValueError, match="unmatched training selection"):
        produce._restore_training_menu(
            unreq_dir,
            produce.ProduceState("r-unreq", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            unreq_id,
            (v_res_1, replace(v_res_1, ts=v_res_1.ts + 1.0)),
        )

    # 5. Negative fail-closed: unscored prior `exit` + `まだカスタマイズ可能` cancels, never confirms `終了する`.
    st_unscored = _write_campaign(tmp_path / "unscored", "20270101-035659-初-legend-w76v-unscored", include_exit=True, scored=False)
    st_unscored.history = list(st_unscored.prior_history)
    st_unscored.prior_history = []
    st_unscored.tokubetsu_pending_confirm = ("exit", 1798776936.4, 430)
    rep_unscored = produce.scout_scene(v_live, st_unscored, guard=guard)
    assert rep_unscored["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert rep_unscored["planned_tap"]["label"] == "×キャンセル"
    assert st_unscored.p_points == 430

    # 6. Negative fail-closed: explicit foreground `Pポイント 630` fails closed both in-session and on resume.
    exp_dir = tmp_path / "explicit_pp"
    exp_id = "20270101-035659-初-legend-w76v-exp"
    v_explicit_pp = _make_blurred_exit_confirm(
        1798776938.4,
        hud_el=El("text", (0.35, 0.08, 0.30, 0.024), "所持Pポイント 630"),
    )
    st_exp = _write_campaign(exp_dir, exp_id, include_exit=True, scored=True)
    st_exp.history = list(st_exp.prior_history)
    st_exp.prior_history = []
    st_exp.tokubetsu_pending_confirm = ("exit_scored", 1798776936.4, 430)
    rep_exp = produce.scout_scene(v_explicit_pp, st_exp, guard=guard)
    assert rep_exp["planned_tap"] is None
    assert rep_exp["recommendation"]["best"]["reason"] == "training balance conflicts with the latest transaction"
    with pytest.raises(ValueError, match="unverified training exit confirmation"):
        produce._restore_training_menu(
            exp_dir,
            produce.ProduceState("r-exp", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            exp_id,
            (v_explicit_pp, replace(v_explicit_pp, ts=v_explicit_pp.ts + 1.0)),
        )

    # 7. Negative fail-closed: purchase / memory-delete / jewel / abandon dialogs and
    # standalone `スキルカード削除確認` are rejected by guards & resume.
    danger_dir = tmp_path / "danger"
    danger_id = "20270101-035659-初-legend-w76v-danger"
    _write_campaign(danger_dir, danger_id, include_exit=True, scored=True)
    for danger_text in (
        "ジュエルを消費して購入しますか？",
        "アイテム購入確認",
        "メモリー削除確認",
        "リタイア確認",
    ):
        v_danger = _make_blurred_exit_confirm(
            1798776964.0,
            extra=(El("text", (0.10, 0.74, 0.80, 0.03), danger_text),),
        )
        assert produce.inspect_produce_screen(v_danger, guard=guard).danger.dangerous is True
        with pytest.raises(ValueError, match="unverified training exit confirmation"):
            produce._restore_training_menu(
                danger_dir,
                produce.ProduceState("r-danger", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
                danger_id,
                (v_danger, replace(v_danger, ts=v_danger.ts + 1.0)),
            )
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_tap(v_danger, "終了する", "confirm verified 特別指導 exit")
        ag_danger = account_guard.authorize(
            v_danger,
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "終了する", state="primary"),
            [0.6972, 0.90625],
            None,
            {"kind": "exit_visit"},
            "in_produce",
        )
        assert ag_danger["allowed"] is False

    v_card_delete = View(
        ts=1798776965.0,
        elements=[
            El("button", (0.037, 0.7073, 0.7667, 0.049), "スキルカード削除確認", state="dim"),
            El("text", (0.08, 0.78, 0.80, 0.024), "Pポイントを消費してスキルカードを削除しますか？"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", state="secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "削除する", state="primary"),
        ],
        size=(540, 960),
    )
    assert produce.inspect_produce_screen(v_card_delete, guard=guard).kind != "consult"
    assert account_guard.authorize(
        v_card_delete,
        El("button", (0.5222, 0.8771, 0.35, 0.0583), "削除する", state="primary"),
        [0.6972, 0.90625],
        None,
        {"kind": "exit_visit"},
        "in_produce",
    )["allowed"] is False
    with pytest.raises(ValueError, match="unverified training exit confirmation"):
        produce._restore_training_menu(
            danger_dir,
            produce.ProduceState("r-del", scenario="初", difficulty="legend", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False),
            danger_id,
            (v_card_delete, replace(v_card_delete, ts=v_card_delete.ts + 1.0)),
        )


def test_w17_strictly_dominating_training_accepted_despite_mc_noise(monkeypatch):
    """Wave 76T: at W17 (week + 1 == total_weeks), a strictly-dominating customization
    annotated by Rust `produce_terminal` (`strictly_dominates_base=True`) must NOT be
    rejected by MC noise (`delta=-413.56, SE=513.98`), while non-dominating edits and
    W9 visits still enforce `training_lcb_score > 0`."""
    from gk.agent import terminal
    from gk.exam import produce_pick

    name = "ワクワクが止まらない+"
    step_dom = {
        "step_label": "やる気+ Lv1",
        "option_label": "やる気+",
        "cost": 40,
        "next_picks": [1, 0, 1],
        "record": {
            "effects": [{"kind": "add", "to": "やる気+6"}],
            "picks": ["開始時手札に入る", "やる気+"],
            "pick_counts": [1, 0, 1],
        },
        "variant": {"lines": ["レッスン開始時手札に入る", "やる気+6"], "picks": [1, 0, 1]},
    }
    step_tradeoff = {
        "step_label": "開始時手札に入る",
        "option_label": "開始時手札に入る",
        "cost": 70,
        "next_picks": [1, 0, 0],
        "record": {
            "effects": [{"kind": "add", "to": "レッスン開始時手札に入る"}],
            "picks": ["開始時手札に入る"],
            "pick_counts": [1, 0, 0],
        },
        "variant": {"lines": ["レッスン開始時手札に入る", "やる気+5"], "picks": [1, 0, 0]},
    }
    rows_dom = [
        produce_pick.PickEval(None, 15190.56, 0.0, 0.5, 0.0),
        produce_pick.PickEval(step_dom["step_label"], 14777.0, -413.56, 0.5, 513.98),
    ]
    raw_dom = {
        "ranked": [
            {"index": 0, "eliminated": False},
            {"index": 1, "eliminated": False, "strictly_dominates_base": True},
        ]
    }
    raw_nondom = {
        "ranked": [
            {"index": 0, "eliminated": False},
            {"index": 1, "eliminated": False, "strictly_dominates_base": False},
        ]
    }

    # 1. W17 strictly-dominating step is ACCEPTED despite negative MC noise.
    st_w17 = produce.ProduceState(
        run_id="w76t-w17",
        week=17,
        total_weeks=18,
        p_points=320,
        deck=[name],
        terminal_version=1,
    )
    monkeypatch.setattr(terminal, "deck_actions", lambda *_a, **_kw: (rows_dom, raw_dom))
    audit_w17 = {"ranked": []}
    res_w17 = produce._rank_training(st_w17.to_state_cfg(), name, [step_dom], audit_w17, 16, state=st_w17)
    assert res_w17 is not None
    assert res_w17[0]["step_label"] == "やる気+ Lv1"
    assert audit_w17["ranked"][0].get("strictly_dominates_base") is True

    # 2. W17 non-dominating step with negative LCB is STILL REJECTED.
    rows_tradeoff = [
        produce_pick.PickEval(None, 15190.56, 0.0, 0.5, 0.0),
        produce_pick.PickEval(step_tradeoff["step_label"], 14777.0, -413.56, 0.5, 513.98),
    ]
    monkeypatch.setattr(terminal, "deck_actions", lambda *_a, **_kw: (rows_tradeoff, raw_nondom))
    res_nondom = produce._rank_training(st_w17.to_state_cfg(), name, [step_tradeoff], {"ranked": []}, 16, state=st_w17)
    assert res_nondom is None

    # 3. W9 strictly-dominating step with negative LCB is STILL REJECTED (P has continuation value).
    st_w9 = produce.ProduceState(
        run_id="w76t-w9",
        week=9,
        total_weeks=18,
        p_points=320,
        deck=[name],
        terminal_version=1,
    )
    monkeypatch.setattr(terminal, "deck_actions", lambda *_a, **_kw: (rows_dom, raw_dom))
    res_w9 = produce._rank_training(st_w9.to_state_cfg(), name, [step_dom], {"ranked": []}, 16, state=st_w9)
    assert res_w9 is None

    # 4. At W17, a positive-LCB step still beats a strictly-dominating negative-LCB fallback.
    rows_both = [
        produce_pick.PickEval(step_tradeoff["step_label"], 15800.0, 609.44, 0.75, 200.0),
        produce_pick.PickEval(None, 15190.56, 0.0, 0.5, 0.0),
        produce_pick.PickEval(step_dom["step_label"], 14777.0, -413.56, 0.5, 513.98),
    ]
    raw_both = {
        "ranked": [
            {"index": 1, "eliminated": False, "strictly_dominates_base": False},
            {"index": 0, "eliminated": False},
            {"index": 2, "eliminated": False, "strictly_dominates_base": True},
        ]
    }
    monkeypatch.setattr(terminal, "deck_actions", lambda *_a, **_kw: (rows_both, raw_both))
    res_both = produce._rank_training(
        st_w17.to_state_cfg(), name, [step_tradeoff, step_dom], {"ranked": []}, 16, state=st_w17
    )
    assert res_both is not None
    assert res_both[0]["step_label"] == "開始時手札に入る"
