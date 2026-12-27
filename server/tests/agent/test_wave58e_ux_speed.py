"""Wave 58E unit tests: smart step1_idol carousel direction, 1-choice week_schedule MC skip,
and per-idol `loadout="auto"` resolution."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from gk.agent import produce, terminal
from gk.agent.scene import El, View
from gk.exam import produce_pick


def _step1_view(card_bracket: str, char_name: str, *, include_next: bool = True, ts: float = 1.0) -> View:
    els = [
        El("text", (0.04, 0.02, 0.36, 0.04), "1.アイドル選択", "normal"),
        El("text", (0.44, 0.09, 0.44, 0.04), card_bracket, "normal"),
        El("text", (0.44, 0.14, 0.44, 0.04), char_name, "normal"),
        El("button", (0.08, 0.62, 0.14, 0.08), "前のアイドル", "secondary"),
        El("button", (0.76, 0.62, 0.14, 0.08), "次のアイドル", "secondary"),
    ]
    if include_next:
        els.append(El("button", (0.56, 0.89, 0.36, 0.06), "次へ", "primary"))
    return View(els, ts=ts)


def _week_schedule_view(
    options: list[El],
    *,
    week_text: str = "中間まであと5週",
    stamina_text: str = "40/45",
    p_points_text: str = "120",
    stats: tuple[int, int, int] = (200, 180, 160),
    ts: float = 10.0,
) -> View:
    vo, da, vi = stats
    els = [
        El("text", (0.04, 0.02, 0.28, 0.03), week_text, "normal"),
        El("text", (0.04, 0.06, 0.20, 0.03), "審査基準", "normal"),
        El("button", (0.82, 0.02, 0.14, 0.04), "P手帳", "secondary"),
        El("text", (0.12, 0.09, 0.14, 0.03), str(vo), "normal"),
        El("text", (0.12, 0.12, 0.14, 0.025), "12.5%", "normal"),
        El("text", (0.42, 0.09, 0.14, 0.03), str(da), "normal"),
        El("text", (0.42, 0.12, 0.14, 0.025), "12.5%", "normal"),
        El("text", (0.72, 0.09, 0.14, 0.03), str(vi), "normal"),
        El("text", (0.72, 0.12, 0.14, 0.025), "12.5%", "normal"),
        El("text", (0.06, 0.80, 0.30, 0.03), "行動を選択", "normal"),
    ]
    if stamina_text:
        els.append(El("text", (0.04, 0.15, 0.22, 0.03), f"体力 {stamina_text}", "normal"))
    if p_points_text:
        els.append(El("text", (0.64, 0.15, 0.22, 0.03), f"Pポイント {p_points_text}", "normal"))
    els.extend(options)
    return View(els, ts=ts)


# ───────────────────────── 1. Smart step1_idol carousel direction ─────────────────────────


def test_step1_idol_carousel_order_cache_picks_shorter_direction(tmp_path: Path):
    # Pre-seed carousel order: Agitato (0) -> 白線 (1) -> 極光 (2)
    id_agitato = produce.exact_idol("葛城リーリヤ【Agitato】").id
    id_hakusen = produce.exact_idol("葛城リーリヤ【白線】").id
    id_kyokko = produce.exact_idol("葛城リーリヤ【極光】").id
    order_path = tmp_path / "produce" / "idol_carousel_order.json"
    order_path.parent.mkdir(parents=True, exist_ok=True)
    order_path.write_text(
        json.dumps(
            {
                "version": 1,
                "order": {
                    id_agitato: 0,
                    id_hakusen: 1,
                    id_kyokko: 2,
                },
            }
        ),
        encoding="utf-8",
    )

    # Same-rarity SSR -> SSR 1 slot to the left: must immediately step "prev"!
    st_left = produce.ProduceState(
        run_id="t-w58e-left",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st_left.run_data_dir = tmp_path
    rep_left = produce.scout_scene(_step1_view("[白線]", "葛城リーリヤ", ts=1.0), st_left)
    assert rep_left["recommendation"]["action"] == "prev_idol"
    assert rep_left["planned_tap"]["label"] == "前のアイドル"
    assert st_left.setup_idol_dir == "prev"

    # Stepping 1 slot left lands on Agitato -> exact ID verified -> taps 次へ!
    rep_match = produce.scout_scene(_step1_view("[Agitato]", "葛城リーリヤ", ts=2.0), st_left)
    assert rep_match["recommendation"]["action"] == "setup_next"
    assert rep_match["planned_tap"]["label"] == "次へ"
    assert rep_match["parsed"]["detected_card_id"] == "i_card-kllj-3-022"

    # Same-rarity SSR -> SSR to the right: must immediately step "next"!
    st_right = produce.ProduceState(
        run_id="t-w58e-right",
        idol="葛城リーリヤ【極光】",
        dry_run=False,
    )
    st_right.run_data_dir = tmp_path
    rep_right = produce.scout_scene(_step1_view("[白線]", "葛城リーリヤ", ts=1.0), st_right)
    assert rep_right["recommendation"]["action"] == "next_idol"
    assert rep_right["planned_tap"]["label"] == "次のアイドル"


def test_step1_idol_carousel_persists_observed_order_and_handles_corrupt_or_unwritable(tmp_path: Path):
    # Corrupt cache file must never crash and must fall back cleanly to default rarity logic.
    order_path = tmp_path / "produce" / "idol_carousel_order.json"
    order_path.parent.mkdir(parents=True, exist_ok=True)
    order_path.write_text("{not valid json", encoding="utf-8")
    assert produce._load_idol_carousel_order(tmp_path) == {}

    st = produce.ProduceState(
        run_id="t-w58e-persist",
        idol="葛城リーリヤ【極光】",
        dry_run=False,
    )
    st.run_data_dir = tmp_path

    # Walk right: Agitato -> 白線 -> 極光
    rep1 = produce.scout_scene(_step1_view("[Agitato]", "葛城リーリヤ", ts=1.0), st)
    assert rep1["recommendation"]["action"] == "next_idol"
    rep2 = produce.scout_scene(_step1_view("[白線]", "葛城リーリヤ", ts=2.0), st)
    assert rep2["recommendation"]["action"] == "next_idol"
    rep3 = produce.scout_scene(_step1_view("[極光]", "葛城リーリヤ", ts=3.0), st)
    assert rep3["recommendation"]["action"] == "setup_next"

    id_agitato = produce.exact_idol("葛城リーリヤ【Agitato】").id
    id_hakusen = produce.exact_idol("葛城リーリヤ【白線】").id
    id_kyokko = produce.exact_idol("葛城リーリヤ【極光】").id
    saved = produce._load_idol_carousel_order(tmp_path)
    assert saved[id_agitato] < saved[id_hakusen] < saved[id_kyokko]

    # Now a subsequent run starting at 極光 targeting Agitato goes straight left ("prev")!
    st2 = produce.ProduceState(
        run_id="t-w58e-reuse",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st2.run_data_dir = tmp_path
    rep_back = produce.scout_scene(_step1_view("[極光]", "葛城リーリヤ", ts=4.0), st2)
    assert rep_back["recommendation"]["action"] == "prev_idol"

    # Unwritable path must return False without raising.
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    assert produce._save_idol_carousel_order(blocker, {"a": 0, "b": 1}) is False


def test_step1_idol_stale_cache_reverses_and_updates_order(tmp_path: Path):
    # Stale cache claims Agitato is LEFT of 白線, but in reality Agitato moved RIGHT of 白線.
    order_path = tmp_path / "produce" / "idol_carousel_order.json"
    order_path.parent.mkdir(parents=True, exist_ok=True)
    order_path.write_text(
        json.dumps({"version": 1, "order": {"i_card-kllj-3-022": 0, "i_card-kllj-3-000": 1}}),
        encoding="utf-8",
    )

    st = produce.ProduceState(
        run_id="t-w58e-stale",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.run_data_dir = tmp_path

    # Step 1: trusts cache and tries "prev"
    rep = produce.scout_scene(_step1_view("[白線]", "葛城リーリヤ", ts=1.0), st)
    assert rep["recommendation"]["action"] == "prev_idol"

    # Left boundary: 白線 repeats STEP1_IDOL_SETTLE_WAITS times, then reverses to "next"
    for i in range(produce.STEP1_IDOL_SETTLE_WAITS):
        rep_w = produce.scout_scene(_step1_view("[白線]", "葛城リーリヤ", ts=2.0 + i), st)
        assert rep_w["recommendation"]["action"] == "wait_idol"
    rep_rev = produce.scout_scene(
        _step1_view("[白線]", "葛城リーリヤ", ts=2.0 + produce.STEP1_IDOL_SETTLE_WAITS), st
    )
    assert rep_rev["recommendation"]["action"] == "next_idol"
    assert st.setup_idol_reversed is True

    # Moving right finds Agitato and updates cached order so 白線 < Agitato!
    rep_found = produce.scout_scene(_step1_view("[Agitato]", "葛城リーリヤ", ts=10.0), st)
    assert rep_found["recommendation"]["action"] == "setup_next"
    assert rep_found["planned_tap"]["label"] == "次へ"

    updated = produce._load_idol_carousel_order(tmp_path)
    assert updated["i_card-kllj-3-000"] < updated["i_card-kllj-3-022"]


# ───────────────────── 2. Skip terminal MC on forced 1-choice week_schedule ─────────────────────


def test_week_schedule_forced_single_option_skips_terminal_mc():
    st = produce.ProduceState(
        run_id="t-w58e-1choice",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=2,
        terminal_version=1,
    )
    st.stats = {"vo": 200, "da": 180, "vi": 160}
    st.growth_reading = {
        "source": "week_schedule",
        "idol_id": "i_card-kllj-3-022",
        "growth_pct": {"vo": 12.5, "da": 12.5, "vi": 12.5},
    }
    v_class = _week_schedule_view([
        El("button", (0.35, 0.85, 0.30, 0.08), "授業", "secondary"),
    ])

    with patch.object(terminal, "activity", side_effect=AssertionError("must skip terminal MC on 1 choice")):
        rep = produce.scout_scene(v_class, st, deals=16)

    assert rep["screen"] == "week_schedule"
    assert rep["recommendation"]["kind"] == "class"
    assert rep["planned_tap"]["label"] == "授業"
    assert rep["parsed"]["terminal"]["skipped"] is True
    assert rep["parsed"]["terminal"]["reason"] == "sole_legal_option"
    assert st.last_week_pick is not None and st.last_week_pick["kind"] == "class"

    # Incomplete HUD safety guard must still block even when only 1 legal option exists!
    st_hud = produce.ProduceState(
        run_id="t-w58e-1choice-hud",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=2,
        terminal_version=1,
    )
    v_missing_hud = _week_schedule_view(
        [El("button", (0.35, 0.85, 0.30, 0.08), "授業", "secondary")],
        stamina_text="",
        p_points_text="",
    )
    with patch.object(terminal, "activity", side_effect=AssertionError("must hold on incomplete HUD")):
        rep_hud = produce.scout_scene(v_missing_hud, st_hud, deals=16)
    assert rep_hud["recommendation"]["kind"] == "wait_activity"
    assert rep_hud["recommendation"]["reason"] == "incomplete week_schedule HUD"
    assert rep_hud["planned_tap"] is None


def test_week_schedule_multi_choice_still_calls_terminal_mc():
    st = produce.ProduceState(
        run_id="t-w58e-2choice",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=1,
        terminal_version=1,
    )
    st.stats = {"vo": 200, "da": 180, "vi": 160}
    st.growth_reading = {
        "source": "week_schedule",
        "idol_id": "i_card-kllj-3-022",
        "growth_pct": {"vo": 12.5, "da": 12.5, "vi": 12.5},
    }
    v_two = _week_schedule_view([
        El("button", (0.12, 0.85, 0.24, 0.08), "Vo.レッスン", "secondary"),
        El("button", (0.40, 0.85, 0.24, 0.08), "Da.レッスン", "secondary"),
    ])

    called: list[list[dict]] = []

    def fake_activity(state, options, deals):
        called.append(list(options))
        opt = options[1]
        s0 = produce_pick.WeekActionScore(options[0], options[0]["kind"], options[0].get("stat"), False, 14000.0, "mc")
        s1 = produce_pick.WeekActionScore(opt, opt["kind"], opt.get("stat"), False, 15000.0, "mc")
        return (
            produce_pick.WeekRecommendation(opt, opt["kind"], opt.get("stat"), 15000.0, "mc", (s1, s0)),
            {"best_index": 1, "ranked": [{"index": 1, "mean_grade": 15000.0, "seeds_evaluated": deals}]},
        )

    with patch.object(terminal, "activity", side_effect=fake_activity):
        rep = produce.scout_scene(v_two, st, deals=16)

    assert len(called) == 1
    assert len(called[0]) == 2
    assert rep["recommendation"]["kind"] == "lesson"
    assert rep["recommendation"]["stat"] == "da"
    assert rep["planned_tap"]["label"] == "Da.レッスン"


# ─────────────────────── 3. Per-idol loadout="auto" resolution ───────────────────────


def test_loadout_auto_resolves_newest_matching_non_bak_json(tmp_path: Path):
    pdir = tmp_path / "produce"
    pdir.mkdir(parents=True, exist_ok=True)

    # Stale default loadout.json (Agitato, old mtime)
    f_default = pdir / "loadout.json"
    f_default.write_text(
        json.dumps({"idol": "葛城リーリヤ【Agitato】", "idol_id": "i_card-kllj-3-022", "plan": "センス", "supports": [], "memories": []}),
        encoding="utf-8",
    )
    os.utime(f_default, (1700000000, 1700000000))

    # Newer per-idol Agitato loadout
    f_agitato = pdir / "loadout_agitato.json"
    f_agitato.write_text(
        json.dumps({"idol": "葛城リーリヤ【Agitato】", "idol_id": "i_card-kllj-3-022", "plan": "センス", "supports": [], "memories": []}),
        encoding="utf-8",
    )
    os.utime(f_agitato, (1700001000, 1700001000))

    # Even newer .bak.json MUST be ignored!
    f_agitato_bak = pdir / "loadout_agitato.new.bak.json"
    f_agitato_bak.write_text(
        json.dumps({"idol": "葛城リーリヤ【Agitato】", "idol_id": "i_card-kllj-3-022", "plan": "センス", "supports": [], "memories": []}),
        encoding="utf-8",
    )
    os.utime(f_agitato_bak, (1700009000, 1700009000))

    # Per-idol 白線 loadout (matched by idol_id even if idol field omitted)
    f_hakusen = pdir / "loadout_hakusen.json"
    f_hakusen.write_text(
        json.dumps({"idol_id": "i_card-kllj-3-000", "plan": "ロジック", "supports": [], "memories": []}),
        encoding="utf-8",
    )
    os.utime(f_hakusen, (1700002000, 1700002000))

    # Corrupt loadout JSON must be skipped safely
    f_corrupt = pdir / "loadout_broken.json"
    f_corrupt.write_text("{broken", encoding="utf-8")
    os.utime(f_corrupt, (1700010000, 1700010000))

    # 1. Agitato resolves to newer loadout_agitato.json (not stale loadout.json, not .bak.json)
    assert produce._loadout_path("auto", tmp_path, idol="葛城リーリヤ【Agitato】") == f_agitato
    # 2. 白線 resolves to loadout_hakusen.json via idol_id
    assert produce._loadout_path("auto", tmp_path, idol="葛城リーリヤ【白線】") == f_hakusen
    # 3. Unmatched idol falls back to loadout.json
    assert produce._loadout_path("auto", tmp_path, idol="花海佑芽【The Rolling Riceball】") == f_default
    # 4. Empty idol falls back to loadout.json
    assert produce._loadout_path("auto", tmp_path, idol="") == f_default
    # 5. keep -> None; explicit path -> preserved
    assert produce._loadout_path("keep", tmp_path, idol="葛城リーリヤ【白線】") is None
    assert produce._loadout_path("produce/loadout.json", tmp_path, idol="葛城リーリヤ【白線】") == f_default
