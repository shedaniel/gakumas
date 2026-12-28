"""Unit tests for Wave 62B-1 target `rental_support` selection in `rental_picker`."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest

from gk.agent import produce
from gk.agent.produce_guard import ProduceGuard
from gk.agent.scene import El, View


def _el(
    kind: str,
    text: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    state: str = "",
    tile_class: str = "",
) -> El:
    return El(kind, (x, y, w, h), text, state, False, tile_class)


def _write_master_supports(data_dir: Path) -> None:
    master_dir = data_dir / "master"
    master_dir.mkdir(parents=True, exist_ok=True)
    supports = {
        "supports": [
            {
                "id": "s_card-3-0093",
                "name": "長旅おつかれさま！",
                "rarity": "SSR",
                "type": "vi",
                "plan": "センス",
                "max_level": 60,
                "level_caps": [40, 45, 50, 55, 60],
                "events": [
                    {
                        "number": 1,
                        "effects": [
                            {
                                "type": "ProduceReward",
                                "rewards": [
                                    {"kind": "produceitem", "id": "pitem_00-3-346-0", "name": "夢を叶えるために"}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "id": "s_card-3-0099",
                "name": "もうすぐ本番ですね",
                "rarity": "SSR",
                "type": "vi",
                "plan": "センス",
                "max_level": 60,
                "level_caps": [40, 45, 50, 55, 60],
                "events": [
                    {
                        "number": 1,
                        "effects": [
                            {
                                "type": "ProduceReward",
                                "rewards": [
                                    {"kind": "produceitem", "id": "pitem_00-3-352-0", "name": "素敵なお仕事"}
                                ],
                            }
                        ],
                    }
                ],
            },
        ]
    }
    (master_dir / "supports.json").write_text(json.dumps(supports, ensure_ascii=False), encoding="utf-8")


def _rental_view(
    *,
    header_name: str,
    header_reward: str,
    rows: list[tuple[str, str, str, str]],
    mismatch_rows: set[int] | None = None,
    confirm_state: str = "primary",
    ts: float = 1.0,
) -> View:
    """Build a realistic live-layout `rental_picker` View.

    Each entry in `rows` is `(friend_name, plv_text, lv_lb_text, reward_tile_name)`.
    """
    els: list[El] = [
        _el("text", "ボーカル", 0.1981, 0.0219, 0.1278, 0.024),
        _el("text", "ダンス", 0.4056, 0.0208, 0.0981, 0.025),
        _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
        _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
        _el("text", header_name, 0.0333, 0.1219, 0.3093, 0.026),
        _el("text", "獲得", 0.0407, 0.1573, 0.0759, 0.024),
        _el("tile", header_reward, 0.1259, 0.1646, 0.1778, 0.1, tile_class="item"),
        _el("button", header_reward, 0.0241, 0.2646, 0.3815, 0.0448, state="secondary"),
        _el("button", "スキルカードサポート：ビジュアルレッスン/確率大", 0.0204, 0.3198, 0.9593, 0.0458, state="secondary"),
        _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0302),
    ]
    # Compact pitch (0.105) fits 3 full rows cleanly in [0.45, 0.76] above the footer.
    pitch = 0.105 if len(rows) >= 3 else 0.153
    for i, (friend, plv, lv_lb, reward_tile) in enumerate(rows):
        y0 = 0.460 + i * pitch
        els.append(_el("text", friend, 0.05, y0, 0.12, 0.028))
        els.append(_el("button", "フォロー", 0.7778, y0 - 0.008, 0.1852, 0.025, state="primary"))
        els.append(_el("text", plv, 0.5093, y0 + 0.026, 0.1111, 0.022))
        if lv_lb:
            els.append(_el("button", lv_lb, 0.0574, y0 + 0.032, 0.25, 0.045, state="dim"))
        if reward_tile:
            els.append(_el("tile", reward_tile, 0.3648, y0 + 0.030, 0.1167, 0.062, tile_class="item"))
        if mismatch_rows and i in mismatch_rows:
            els.append(_el("text", "プラン不一致", 0.5093, y0 + 0.052, 0.18, 0.022))

    els.extend(
        [
            _el("text", "√プラン適正", 0.7426, 0.7802, 0.2093, 0.0281),
            _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2556, 0.0458, state="secondary"),
            _el("button", "キャンセル", 0.1296, 0.875, 0.35, 0.0604, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state=confirm_state),
        ]
    )
    return View(els, ts)


def _target_rental() -> dict:
    return {
        "id": "s_card-3-0093",
        "name": "長旅おつかれさま！",
        "rarity": "SSR",
        "type": "vi",
        "plan": "センス",
        "level": 60,
        "limit_break": 4,
    }


def _make_state(data_dir: Path, *, with_target: bool = True) -> produce.ProduceState:
    st = produce.ProduceState(
        run_id="t-rental-target",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.run_data_dir = data_dir
    if with_target:
        st.setup_rental_target = _target_rental()
        st.terminal_setup = {
            "idol": "葛城リーリヤ【Agitato】",
            "supports": [],
            "rental_support": _target_rental(),
            "memories": [],
        }
    return st


def test_rental_picker_selects_target_at_index_2_instead_of_top(tmp_path: Path):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    v1 = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
    )
    rep1 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep1["screen"] == "setup_wizard"
    assert rep1["parsed"]["step"] == "rental_picker"
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["recommendation"]["target_match"] is True
    assert rep1["planned_tap"]["label"] == "かなで"
    assert guard.check_tap(v1, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # Next frame: header updated to target support -> confirms `決定` and keeps `terminal_setup` synced.
    v2 = _rental_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
        ts=2.0,
    )
    rep2 = produce.scout_scene(v2, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "confirm_rental"
    assert rep2["recommendation"]["rental_id"] == "s_card-3-0093"
    assert rep2["planned_tap"]["label"] == "決定"
    assert st.setup_rental_verified is True
    assert st.setup_rental_actual is not None
    assert st.setup_rental_actual["id"] == "s_card-3-0093"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0093"


def test_rental_picker_prefers_higher_level_and_lb_when_multiple_match(tmp_path: Path):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    v = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("あおい", "PLV 72", "50.XX", "夢を叶えるために"),
            ("まひろ", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
    )
    rep = produce.scout_scene(v, state=st, guard=guard)
    assert rep["recommendation"]["action"] == "select_rental_card"
    assert rep["recommendation"]["target_match"] is True
    assert rep["planned_tap"]["label"] == "まひろ"


def test_rental_picker_scrolls_below_fold_using_anchor_geometry_then_selects(tmp_path: Path):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # Viewport 1: all visible rows show `素敵なお仕事` (contradicts `夢を叶えるために`).
    # Must scroll immediately without wasting taps on mismatched rows.
    v1 = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "scroll_rental_picker"
    assert rep1["recommendation"]["scroll"] == 1
    tap1 = rep1["planned_tap"]
    assert tap1 is not None and "drag_to" in tap1
    # Drag moves upward (start_y > end_y) strictly inside the detected list band (0.43..0.78).
    assert 0.43 < tap1["drag_to"][1] < tap1["point"][1] < 0.78
    assert abs(tap1["point"][0] - tap1["drag_to"][0]) < 1e-4

    # Verify `_scout_live_scene` also accepts and re-derives `scroll_rental_picker` drag_to.
    class _FakeRun:
        service = None

    st_live = _make_state(tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(_FakeRun(), v1, st_live, 0, guard))
    assert rep_live["recommendation"]["action"] == "scroll_rental_picker"
    assert rep_live["planned_tap"] is not None
    assert "drag_to" in rep_live["planned_tap"]

    # Viewport 2 (after scroll): target `夢を叶えるために` appears -> selects it.
    v2 = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("そら", "PLV 81", "60.XxXX", "夢を叶えるために"),
            ("はる", "PLV 79", "60.XxXX", "素敵なお仕事"),
        ],
        ts=2.0,
    )
    rep2 = produce.scout_scene(v2, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["target_match"] is True
    assert rep2["planned_tap"]["label"] == "そら"

    # Viewport 3 (after tap): header confirms `長旅おつかれさま！` -> confirms `決定`.
    v3 = _rental_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        rows=[
            ("そら", "PLV 81", "60.XxXX", "夢を叶えるために"),
            ("はる", "PLV 79", "60.XxXX", "素敵なお仕事"),
        ],
        ts=3.0,
    )
    rep3 = produce.scout_scene(v3, state=st, guard=guard)
    assert rep3["recommendation"]["action"] == "confirm_rental"
    assert rep3["planned_tap"]["label"] == "決定"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0093"


def test_rental_picker_absent_target_falls_back_and_syncs_terminal_setup(tmp_path: Path, caplog):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # Viewport 1: no target -> scrolls down.
    v_end = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v_end, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "scroll_rental_picker"

    # Next frame: viewport unchanged (reached bottom of friend list) -> selects best eligible fallback first.
    rep2 = produce.scout_scene(v_end, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["fallback"] is True
    assert rep2["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert rep2["planned_tap"]["label"] == "ひびの"
    assert st.setup_rental_picked is True

    # Next frame: confirms the selected fallback, logs WARNING, and updates `state.terminal_setup['rental_support']`.
    with caplog.at_level(logging.WARNING, logger="gk.agent.produce"):
        rep3 = produce.scout_scene(v_end, state=st, guard=guard)

    assert rep3["recommendation"]["action"] == "confirm_rental"
    assert rep3["recommendation"]["fallback"] is True
    assert rep3["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert rep3["recommendation"]["rental_id"] == "s_card-3-0099"
    assert rep3["planned_tap"]["label"] == "決定"
    assert st.setup_rental_verified is True
    assert st.setup_rental_actual is not None
    assert st.setup_rental_actual["id"] == "s_card-3-0099"
    assert st.setup_rental_actual["name"] == "もうすぐ本番ですね"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0099"
    assert any("s_card-3-0093" in rec.message and "s_card-3-0099" in rec.message for rec in caplog.records)


def test_rental_picker_absent_unresolved_fallback_clears_stale_terminal_setup(tmp_path: Path, caplog):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    v_unknown = _rental_view(
        header_name="未知のサポートカード",
        header_reward="未知のアイテム",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v_unknown, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "scroll_rental_picker"

    # Scroll exhaustion selects an eligible fallback row before confirming.
    rep2 = produce.scout_scene(v_unknown, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["fallback"] is True
    assert rep2["planned_tap"]["label"] == "ひびの"

    with caplog.at_level(logging.WARNING, logger="gk.agent.produce"):
        rep3 = produce.scout_scene(v_unknown, state=st, guard=guard)

    assert rep3["recommendation"]["action"] == "confirm_rental"
    assert rep3["recommendation"]["fallback"] is True
    assert st.setup_rental_verified is True
    assert st.setup_rental_actual is None
    assert st.terminal_setup["rental_support"] is None
    assert any("s_card-3-0093" in rec.message for rec in caplog.records)


def test_rental_picker_exhausted_fallback_does_not_confirm_preselected_plan_mismatch(tmp_path: Path, caplog):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # Row 0 is preselected in the header with `プラン不一致`; row 1 is eligible but not the target.
    v_mismatch_preselected = _rental_view(
        header_name="未知のサポートカード",
        header_reward="未知のアイテム",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
        ],
        mismatch_rows={0},
        ts=1.0,
    )
    rep1 = produce.scout_scene(v_mismatch_preselected, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "scroll_rental_picker"

    # Scroll exhausted: MUST NOT confirm preselected mismatched row 0; must select eligible row 1 first.
    rep2 = produce.scout_scene(v_mismatch_preselected, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["fallback"] is True
    assert rep2["planned_tap"]["label"] == "りう"
    assert st.setup_rental_picked is True

    # Next frame: header updated to eligible row 1's card -> confirms `決定` and syncs its verified header.
    v_after_pick = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
        ],
        mismatch_rows={0},
        ts=2.0,
    )
    with caplog.at_level(logging.WARNING, logger="gk.agent.produce"):
        rep3 = produce.scout_scene(v_after_pick, state=st, guard=guard)

    assert rep3["recommendation"]["action"] == "confirm_rental"
    assert rep3["recommendation"]["fallback"] is True
    assert rep3["recommendation"]["rental_id"] == "s_card-3-0099"
    assert rep3["planned_tap"]["label"] == "決定"
    assert st.setup_rental_verified is True
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0099"


def test_rental_picker_state_roundtrip_and_no_target_preserves_legacy_behavior(tmp_path: Path):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    # Without `rental_support` configured, legacy first-row selection is preserved.
    st_legacy = _make_state(tmp_path, with_target=False)
    v = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
    )
    rep1 = produce.scout_scene(v, state=st_legacy, guard=guard)
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["planned_tap"]["label"] == "ひびの"
    rep2 = produce.scout_scene(v, state=st_legacy, guard=guard)
    assert rep2["recommendation"]["action"] == "confirm_rental"
    assert rep2["planned_tap"]["label"] == "決定"

    # State round-trip preserves `setup_rental_target`, `setup_rental_actual`, `setup_rental_verified`.
    st = _make_state(tmp_path, with_target=True)
    st.setup_rental_actual = _target_rental()
    st.setup_rental_verified = True
    restored = produce.ProduceState.from_dict(st.to_dict())
    assert restored.setup_rental_target == _target_rental()
    assert restored.setup_rental_actual == _target_rental()
    assert restored.setup_rental_verified is True


def test_rental_picker_inspects_rows_when_reward_tiles_absent_and_guard_allows_scroll(tmp_path: Path):
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # Reward tiles omitted (e.g. perception missed tile icons): probes uninspected rows one by one.
    v1 = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", ""),
            ("かなで", "PLV 88", "60.XxXX", ""),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["recommendation"]["inspecting"] is True
    assert rep1["planned_tap"]["label"] == "ひびの"

    # Still non-target after tapping `ひびの` -> probes `かなで` next.
    rep2 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["inspecting"] is True
    assert rep2["planned_tap"]["label"] == "かなで"

    # If still non-target after inspecting all visible rows -> scrolls down (and ProduceGuard allows it).
    rep3 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep3["recommendation"]["action"] == "scroll_rental_picker"
    assert guard.check_tap(v1, rep3["planned_tap"]["label"], rep3["planned_tap"]["reason"])["decision"] == "allow"


def _run23_step16_view(ts: float = 1798482110.0103533) -> View:
    """Exact scene structure from Run #23 (`20261228-182039-初-legend-葛城リーリヤ_Agitato_`) Step 16."""
    els = [
        _el("button", "ビジアル上昇+20", 0.4278, 0.1521, 0.5481, 0.074, state="secondary"),
        _el("button", "素敵なお仕事", 0.0241, 0.2646, 0.3815, 0.0448, state="secondary"),
        _el("button", "スキルカードサポート：ビジアルレッスン/確率大", 0.0204, 0.3198, 0.9593, 0.0458, state="secondary"),
        _el("button", "フォロー", 0.7778, 0.4542, 0.1852, 0.025, state="primary"),
        _el("button", "フォロ-", 0.7778, 0.6073, 0.1852, 0.025, state="primary"),
        _el("button", "603", 0.0574, 0.6448, 0.3019, 0.0969, state="dim"),
        _el("button", "フォロ", 0.7778, 0.7604, 0.1852, 0.024, state="primary"),
        _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2556, 0.0458, state="secondary"),
        _el("button", "Y キャンセル", 0.1296, 0.875, 0.35, 0.0604, state="secondary"),
        _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        _el("text", "ボーカル", 0.1981, 0.0219, 0.1278, 0.024),
        _el("text", "ダンス", 0.4056, 0.0208, 0.0981, 0.025),
        _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
        _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
        _el("text", "もうすぐ本番ですね", 0.0333, 0.1219, 0.3074, 0.026),
        _el("text", "獲得", 0.0407, 0.1573, 0.0759, 0.024),
        _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0302),
        _el("text", "安楽椅子ニート", 0.0537, 0.4646, 0.2796, 0.025),
        _el("text", "PLV 76", 0.5074, 0.4938, 0.1111, 0.0219),
        _el("text", "ひびの", 0.0519, 0.6156, 0.1296, 0.0292),
        _el("text", "PLV 90", 0.5093, 0.6469, 0.1111, 0.0219),
        _el("text", "holo", 0.0481, 0.7667, 0.1056, 0.0323),
        _el("text", "√プラン適正", 0.7426, 0.7802, 0.2093, 0.0281),
        _el("text", "PLV80", 0.5093, 0.8, 0.1111, 0.0219),
        _el("tile", "素敵なお仕事", 0.1259, 0.1646, 0.1778, 0.1, tile_class="item"),
        _el("tile", "素敵なお仕事", 0.3648, 0.6729, 0.1167, 0.0667, tile_class="item"),
        _el("tile", "素敵なお仕事", 0.3648, 0.5198, 0.1167, 0.0656, tile_class="item"),
    ]
    return View(els, ts)


def test_run23_step16_fresh_explicit_idol_hydrates_rental_target_and_matches(tmp_path: Path):
    """Wave 62F regression (Run #23 Step 16): a fresh run started with explicit `--idol` and
    `loadout=auto` must hydrate `state.setup_rental_target` from `loadout_*.json` so `rental_picker`
    runs Wave 62B-1's target matcher (`s_card-3-0093`) instead of blindly tapping row 0 (`安楽椅子ニート`)."""
    _write_master_supports(tmp_path)
    produce_dir = tmp_path / "produce"
    produce_dir.mkdir(parents=True, exist_ok=True)
    loadout_payload = {
        "idol": "葛城リーリヤ【Agitato】",
        "idol_id": "p_card-kllk-3-004",
        "plan": "センス",
        "supports": [],
        "rental_support": _target_rental(),
        "memories": [],
    }
    (produce_dir / "loadout_agitato.json").write_text(
        json.dumps(loadout_payload, ensure_ascii=False), encoding="utf-8"
    )

    # 1. Verify fresh `produce.produce_play` startup with explicit idol hydrates `setup_rental_target`
    #    and runs Wave 62B-1's target matcher on Run #23's exact Step 16 scene (never tapping `安楽椅子ニート`).
    class _FakeCfg:
        data = tmp_path

    class _FakeSvc:
        cfg = _FakeCfg()
        scene_raw = None

    class _FakeRun:
        service = _FakeSvc()
        args = {
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "plan": "センス",
            "loadout": "auto",
            "dry_run": "1",
            "max_steps": "1",
        }
        steps: list[str] = []

        def __init__(self, views: list[View]) -> None:
            self._views = list(views)
            self._idx = 0

        async def step(self, msg: str) -> None:
            self.steps.append(msg)

        async def scene(self, *_a, **_kw) -> View:
            v = self._views[min(self._idx, len(self._views) - 1)]
            self._idx += 1
            return v

        async def emit(self, *_a, **_kw) -> None:
            return None

    r = _FakeRun([_run23_step16_view()])
    asyncio.run(produce.produce_play(r))

    run_files = sorted((tmp_path / "produce" / "runs").glob("*.json"))
    assert run_files, "expected play() to save a run checkpoint"
    saved = json.loads(run_files[-1].read_text(encoding="utf-8"))
    assert saved["setup_rental_target"] == _target_rental()
    assert len(saved["history"]) == 1
    step1 = saved["history"][0]
    assert step1["screen"] == "setup_wizard"
    assert step1["recommendation"]["step"] == "rental_picker"
    assert step1["recommendation"]["action"] == "scroll_rental_picker"
    assert step1["recommendation"]["target_rental_id"] == "s_card-3-0093"
    assert step1["planned_tap"]["label"] == "フレンドリスト"
    assert "drag_to" in step1["planned_tap"]

    # 2. Verify following the scroll to a viewport containing `s_card-3-0093` selects and confirms it,
    #    syncing `terminal_setup["rental_support"]`.
    guard = ProduceGuard()
    st = produce.ProduceState.from_dict(saved)
    st.run_data_dir = tmp_path
    st.terminal_setup = dict(loadout_payload)
    v_scrolled = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1798482112.0,
    )
    rep_pick = produce.scout_scene(v_scrolled, state=st, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    assert rep_pick["recommendation"]["target_match"] is True
    assert rep_pick["planned_tap"]["label"] == "かなで"

    v_confirm = _rental_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        rows=[
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1798482113.0,
    )
    rep_confirm = produce.scout_scene(v_confirm, state=st, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm["recommendation"]["rental_id"] == "s_card-3-0093"
    assert rep_confirm["planned_tap"]["label"] == "決定"
    assert st.setup_rental_verified is True
    assert st.setup_rental_actual is not None
    assert st.setup_rental_actual["id"] == "s_card-3-0093"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0093"


def test_rental_picker_never_taps_forbidden_bio_and_prefers_plv_when_name_missing(tmp_path: Path):
    """Friend row with forbidden bio (`ガチャ禁ができそうでできない`) and missing/forbidden name
    must tap `PLv` (never the bio) and pass `ProduceGuard.check_tap` cleanly."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # Row 0 has no left-column text friend name (e.g. OCR'd as icon) and a forbidden bio right below `PLv 70`.
    # Row 1 has a forbidden friend name (`ガチャ勢`) and a normal `PLV 69`.
    els: list[El] = [
        _el("text", "ボーカル", 0.1963, 0.0198, 0.1315, 0.0271),
        _el("text", "ダンス", 0.4056, 0.0208, 0.0981, 0.025),
        _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
        _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
        _el("text", "もうすぐ本番ですね", 0.0315, 0.1219, 0.3111, 0.026),
        _el("text", "獲得", 0.0389, 0.1562, 0.0815, 0.0271),
        _el("tile", "素敵なお仕事", 0.1259, 0.1646, 0.1778, 0.1, tile_class="item"),
        _el("button", "素敵なお仕事", 0.0241, 0.2646, 0.3815, 0.0448, state="secondary"),
        _el("button", "スキルカードサポート：ビジュアルレッスン/確率大", 0.0204, 0.3198, 0.9593, 0.0458, state="secondary"),
        _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0302),
        # Row 0: missing text name (icon only), matching reward tile, `PLv 70` + forbidden bio.
        _el("icon", "あち", 0.0519, 0.45, 0.0907, 0.0312),
        _el("button", "フォロー", 0.7778, 0.4448, 0.1852, 0.0229, state="primary"),
        _el("text", "PLv 70", 0.5093, 0.4823, 0.1111, 0.0219),
        _el("text", "ガチャ禁ができそうでできない", 0.5111, 0.5042, 0.3981, 0.0208),
        _el("tile", "夢を叶えるために", 0.363, 0.5083, 0.1185, 0.0656, tile_class="item"),
        # Bottom controls
        _el("text", "√プラン適正", 0.7444, 0.7812, 0.2056, 0.025),
        _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2593, 0.0458, state="secondary"),
        _el("button", "キャンセル", 0.1296, 0.875, 0.3481, 0.0615, state="secondary"),
        _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
    ]
    v = View(els, 10.0)
    rep = produce.scout_scene(v, state=st, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "rental_picker"
    assert rep["recommendation"]["action"] == "select_rental_card"
    assert rep["planned_tap"]["label"] == "PLv 70"
    assert "ガチャ" not in rep["planned_tap"]["label"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"
