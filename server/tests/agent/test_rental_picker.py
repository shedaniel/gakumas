"""Unit tests for Wave 62B-1 target `rental_support` selection in `rental_picker`."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest

from gk.agent import produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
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
            {
                "id": "s_card-3-0069",
                "name": "いつまでも続けばいいのに",
                "rarity": "SSR",
                "type": "da",
                "plan": "フリー",
                "max_level": 60,
                "level_caps": [40, 45, 50, 55, 60],
                "events": [
                    {
                        "number": 1,
                        "effects": [
                            {
                                "type": "ProduceReward",
                                "rewards": [
                                    {"kind": "producecard", "id": "p_card-s-0069", "name": "夏夜に咲く思い出"}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "id": "s_card-3-0007",
                "name": "まるで王子様みたいな",
                "rarity": "SSR",
                "type": "vi",
                "plan": "フリー",
                "max_level": 60,
                "level_caps": [40, 45, 50, 55, 60],
                "events": [
                    {
                        "number": 1,
                        "effects": [
                            {
                                "type": "ProduceReward",
                                "rewards": [
                                    {"kind": "produceitem", "id": "pitem_00-3-007-0", "name": "星のリトルプリンス"}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "id": "s_card-3-0025",
                "name": "新たな挑戦の成功ですわ！",
                "rarity": "SSR",
                "type": "vi",
                "plan": "フリー",
                "max_level": 60,
                "level_caps": [40, 45, 50, 55, 60],
                "events": [
                    {
                        "number": 1,
                        "effects": [
                            {
                                "type": "ProduceReward",
                                "rewards": [
                                    {"kind": "produceitem", "id": "pitem_00-3-025-0", "name": "とうちょーのきろく"}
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


def _make_state(
    data_dir: Path,
    *,
    with_target: bool = True,
    allow_fallback: bool = False,
) -> produce.ProduceState:
    st = produce.ProduceState(
        run_id="t-rental-target",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.run_data_dir = data_dir
    st.setup_rental_allow_fallback = allow_fallback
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
    st = _make_state(tmp_path, allow_fallback=True)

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
    st = _make_state(tmp_path, allow_fallback=True)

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
    st = _make_state(tmp_path, allow_fallback=True)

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


def _add_lv_toolbar(v: View) -> View:
    """Return a copy of `v` with the live `Lv` toolbar sort/filter button present."""
    return View(
        [*v.elements, _el("button", "Lv", 0.6333, 0.8229, 0.1926, 0.0292, state="dim")],
        v.ts,
    )


def test_rental_picker_3rd_row_reward_tile_at_y0805_contradicts_and_matches(tmp_path: Path):
    """Wave 65A Bug 1: 3rd-row reward tiles at y≈0.805 (above the bottom bar at y≈0.875)
    must not be clipped at y<=0.79 — contradicting tiles skip wasted inspect taps and matching
    tiles select the 3rd row directly; tiles below the bottom bar (y≈0.98) stay excluded."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    def _three_row_live_pitch_view(third_tile: str, *, ts: float = 1.0) -> View:
        els = [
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
            # Row 0
            _el("text", "PLV 62", 0.5074, 0.4385, 0.113, 0.0219),
            _el("tile", "みずたまりスキップ", 0.363, 0.4646, 0.1185, 0.0667, tile_class="card"),
            # Row 1
            _el("text", "プロデューサー", 0.0556, 0.5594, 0.2648, 0.0302),
            _el("text", "PLV 76", 0.5093, 0.5906, 0.1093, 0.0219),
            _el("tile", "星のリトルプリンス", 0.3648, 0.6177, 0.1167, 0.0656, tile_class="item"),
            # Row 2 (3rd visible row — reward tile center at y = 0.7708 + 0.0667/2 = 0.80415)
            _el("text", "ゆずれもん", 0.0537, 0.7146, 0.2056, 0.0281),
            _el("text", "PLV78", 0.5074, 0.7438, 0.1148, 0.025),
            _el("tile", third_tile, 0.363, 0.7708, 0.1167, 0.0667, tile_class="item"),
            # Partially occluded 4th-row tile below the bottom bar (cy = 0.984) must be ignored.
            _el("tile", "夢を叶えるために", 0.3667, 0.9677, 0.1167, 0.0323, tile_class="item"),
            # Toolbar & bottom bar
            _el("text", "√プラン適正", 0.7389, 0.7771, 0.213, 0.0312),
            _el("button", "国 編成詳細", 0.0389, 0.8063, 0.2574, 0.0469, state="secondary"),
            _el("button", "Lv", 0.6333, 0.8229, 0.1926, 0.0292, state="dim"),
            _el("button", "キャンセル", 0.1259, 0.876, 0.3519, 0.0615, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ]
        return View(els, ts)

    # 1. Contradicting 3rd-row tile (`素敵なお仕事`) at y≈0.804 -> skips inspect tap, scrolls directly!
    #    Also verifies the below-footer tile (`夢を叶えるために` at y=0.984) does NOT attach to Row 2.
    st_miss = _make_state(tmp_path)
    v_miss = _three_row_live_pitch_view("素敵なお仕事", ts=1.0)
    rep_miss = produce.scout_scene(v_miss, state=st_miss, guard=guard)
    assert rep_miss["recommendation"]["action"] == "scroll_rental_picker"
    assert rep_miss["planned_tap"]["label"] == "フレンドリスト"

    # 2. Matching 3rd-row tile (`夢を叶えるために`) at y≈0.804 -> selects `ゆずれもん` directly!
    st_hit = _make_state(tmp_path)
    v_hit = _three_row_live_pitch_view("夢を叶えるために", ts=2.0)
    rep_hit = produce.scout_scene(v_hit, state=st_hit, guard=guard)
    assert rep_hit["recommendation"]["action"] == "select_rental_card"
    assert rep_hit["recommendation"]["target_match"] is True
    assert rep_hit["planned_tap"]["label"] == "ゆずれもん"
    assert guard.check_tap(v_hit, rep_hit["planned_tap"]["label"], rep_hit["planned_tap"]["reason"])["decision"] == "allow"


def test_rental_picker_viewport_sig_ignores_plv_case_jitter_and_clipped_top_edge(tmp_path: Path):
    """Wave 65A Bug 2: OCR jitter on a clipped top-edge fragment (`45x螺00` -> `45x螺20`, no PLv)
    and `PLv66`/`PLV66` case changes must not defeat bottom-of-list exhaustion detection."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    def _bottom_view(clipped_text: str, plv1: str, *, ts: float) -> View:
        els = [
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
            # Clipped top-edge fragment (y=0.4427 < 0.45, no PLv) that jitters every frame
            _el("text", clipped_text, 0.0593, 0.4427, 0.2944, 0.0281),
            _el("tile", "深呼吸", 0.363, 0.4167, 0.1185, 0.0604, tile_class="card"),
            # Row 1: `PLv66` <-> `PLV66` jitter
            _el("text", "もりぞう", 0.0556, 0.5062, 0.1611, 0.0292),
            _el("text", plv1, 0.5056, 0.5344, 0.1167, 0.025),
            _el("tile", "信頼の証", 0.363, 0.5635, 0.1185, 0.0667, tile_class="item"),
            # Row 2
            _el("text", "よッたんP", 0.0556, 0.6604, 0.1926, 0.0281),
            _el("text", "PLV62", 0.5093, 0.6885, 0.1148, 0.025),
            _el("tile", "夏夜に咲く思い出", 0.363, 0.7167, 0.1167, 0.0667, tile_class="card"),
            # Footer (no `Lv` button -> tests immediate fallback without refresh)
            _el("text", "√プラン適正", 0.7389, 0.7771, 0.213, 0.0312),
            _el("button", "国 編成詳細", 0.0407, 0.8094, 0.2537, 0.0437, state="secondary"),
            _el("text", "×キャンセル", 0.15, 0.8885, 0.2907, 0.0333),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ]
        return View(els, ts)

    v1 = _bottom_view("45x螺00", "PLv66", ts=1.0)
    rep1 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "scroll_rental_picker"
    assert rep1["recommendation"]["scroll"] == 1
    assert st.setup_rental_last_viewport == ("もりぞう|plv66", "よッたんP|plv62")

    # Next frame: clipped fragment jittered (`45x螺20`) and `PLv66` -> `PLV66`.
    # Must detect bottom exhaustion immediately (1 no-op scroll, not 5!) and fail closed by default.
    v2 = _bottom_view("45x螺20", "PLV66", ts=2.0)
    rep2 = produce.scout_scene(v2, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "stop_rental_target_not_found"
    assert rep2["planned_tap"] is None
    assert st.setup_rental_exhausted is True


def test_rental_picker_bounded_refresh_finds_target_and_fails_closed_after_three_refreshes(tmp_path: Path):
    """Wave 66B: Exhausting a pass triggers bounded `リスト更新` (anchored from `Lv`,
    up to 3x), resets scroll/inspect state, finds target on refreshed pass, and FAILS
    CLOSED (`stop_rental_target_not_found`, zero `決定` tap) after 3 refreshes if still absent."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    # --- Case A: Target found after 1st refresh ---
    st_find = _make_state(tmp_path)
    v_miss = _add_lv_toolbar(
        _rental_view(
            header_name="もうすぐ本番ですね",
            header_reward="素敵なお仕事",
            rows=[
                ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
                ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
            ],
            ts=1.0,
        )
    )
    # Pass 0: scroll 1 -> unchanged viewport -> triggers refresh 1.
    assert produce.scout_scene(v_miss, state=st_find, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_ref = produce.scout_scene(v_miss, state=st_find, guard=guard)
    assert rep_ref["recommendation"]["action"] == "refresh_rental_picker"
    assert rep_ref["recommendation"]["refresh"] == 1
    assert rep_ref["planned_tap"]["label"] == "リスト更新"
    # Anchored strictly from `Lv` (box=[0.6333, 0.8229, 0.1926, 0.0292]) -> x≈0.5518, y≈0.8375.
    rx, ry = rep_ref["planned_tap"]["point"]
    assert 0.50 < rx < 0.61
    assert abs(ry - (0.8229 + 0.0292 / 2.0)) < 0.002
    assert guard.check_tap(v_miss, rep_ref["planned_tap"]["label"], rep_ref["planned_tap"]["reason"])["decision"] == "allow"
    assert st_find.setup_rental_refreshes == 1
    assert st_find.setup_rental_scrolls == 0
    assert st_find.setup_rental_inspected_rows == []
    assert st_find.setup_rental_last_viewport == ()
    assert st_find.setup_rental_exhausted is False

    # Verify `_scout_live_scene` also accepts and re-derives `refresh_rental_picker`.
    class _FakeRun:
        service = None

    st_live = _make_state(tmp_path)
    st_live.setup_rental_scrolls = 1
    st_live.setup_rental_last_viewport = ("ひびの|plv90", "りう|plv84")
    rep_live = asyncio.run(produce._scout_live_scene(_FakeRun(), v_miss, st_live, 0, guard))
    assert rep_live["recommendation"]["action"] == "refresh_rental_picker"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "リスト更新"

    # Pass 1 (refreshed list): target appears -> selects and confirms, resetting refresh counter.
    v_found = _add_lv_toolbar(
        _rental_view(
            header_name="もうすぐ本番ですね",
            header_reward="素敵なお仕事",
            rows=[
                ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
                ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
            ],
            ts=3.0,
        )
    )
    rep_pick = produce.scout_scene(v_found, state=st_find, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    assert rep_pick["recommendation"]["target_match"] is True
    assert rep_pick["planned_tap"]["label"] == "かなで"

    v_confirm = _add_lv_toolbar(
        _rental_view(
            header_name="長旅おつかれさま！",
            header_reward="夢を叶えるために",
            rows=[
                ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
                ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
            ],
            ts=4.0,
        )
    )
    rep_confirm = produce.scout_scene(v_confirm, state=st_find, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm["recommendation"]["rental_id"] == "s_card-3-0093"
    assert st_find.terminal_setup["rental_support"]["id"] == "s_card-3-0093"
    assert st_find.setup_rental_refreshes == 0

    # --- Case B: Target absent across initial + max refreshes -> FAILS CLOSED (zero `決定` tap) ---
    st_cap = _make_state(tmp_path)
    max_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    for expected_ref in range(1, max_refreshes + 1):
        assert produce.scout_scene(v_miss, state=st_cap, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
        ref_rep = produce.scout_scene(v_miss, state=st_cap, guard=guard)
        assert ref_rep["recommendation"]["action"] == "refresh_rental_picker"
        assert ref_rep["recommendation"]["refresh"] == expected_ref
    # Final pass -> scroll -> exhausted (no extra refresh!) -> strict fail-closed stop!
    assert produce.scout_scene(v_miss, state=st_cap, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    stop_rep = produce.scout_scene(v_miss, state=st_cap, guard=guard)
    assert stop_rep["recommendation"]["action"] == "stop_rental_target_not_found"
    assert stop_rep["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert stop_rep["recommendation"]["refreshes"] == max_refreshes
    assert stop_rep["recommendation"]["max_refreshes"] == max_refreshes
    assert "s_card-3-0093" in stop_rep["recommendation"]["reason"]
    assert f"{max_refreshes} refreshes" in stop_rep["recommendation"]["reason"]
    assert stop_rep["planned_tap"] is None
    assert st_cap.setup_rental_refreshes == max_refreshes
    assert st_cap.setup_rental_exhausted is True
    assert st_cap.setup_rental_verified is False

    # Even if called again after exhaustion, stays strictly fail-closed (never taps `決定`).
    stop_rep2 = produce.scout_scene(v_miss, state=st_cap, guard=guard)
    assert stop_rep2["recommendation"]["action"] == "stop_rental_target_not_found"
    assert stop_rep2["planned_tap"] is None

    # --- Case C: Fail closed when dialog is open or `Lv` anchor is absent ---
    v_dialog = View([*v_miss.elements, _el("dialog", "確認", 0.1, 0.3, 0.8, 0.4)], v_miss.ts)
    assert v_dialog.dialog is not None
    assert produce._rental_refresh_point(v_dialog) is None
    v_no_lv = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事")],
    )
    assert produce._rental_refresh_point(v_no_lv) is None


def test_run24_saved_rental_picker_scenes_zero_guard_violations(tmp_path: Path):
    """Wave 65A: Replay Run #24's saved `rental_picker` scenes (`scene-000.jpg`, `scene-009.jpg`)
    and verify zero `ProduceGuard` violations on both scroll and refresh actions."""
    evidence_path = Path(
        "/media/gakumas/data/produce/evidence/20261228-215021-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    )
    if not evidence_path.is_file():
        pytest.skip("Run #24 evidence trace not present on this host")

    scenes_by_file: dict[str, View] = {}
    with evidence_path.open(encoding="utf-8") as fh:
        for line in fh:
            ev = json.loads(line)
            if ev.get("event") == "scene":
                fname = (ev.get("image") or {}).get("file")
                if fname in ("scene-000.jpg", "scene-009.jpg", "scene-010.jpg"):
                    scenes_by_file[fname] = View.parse(ev["scene"])
            if len(scenes_by_file) == 3:
                break

    assert "scene-000.jpg" in scenes_by_file
    assert "scene-009.jpg" in scenes_by_file
    assert "scene-010.jpg" in scenes_by_file

    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="t-run24-rental",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.setup_rental_target = _target_rental()

    # scene-000.jpg: top of friend list (with bio `ガチャ禁ができそうでできない`) -> clean scroll, zero guard violations.
    v0 = scenes_by_file["scene-000.jpg"]
    assert guard.classify(v0).dangerous is False
    rep0 = produce.scout_scene(v0, state=st, guard=guard)
    assert rep0["recommendation"]["action"] == "scroll_rental_picker"
    assert guard.check_tap(v0, rep0["planned_tap"]["label"], rep0["planned_tap"]["reason"])["decision"] == "allow"

    # scene-009.jpg -> scene-010.jpg: bottom of friend list with OCR jitter -> 1 scroll then refresh, zero guard violations.
    v9 = scenes_by_file["scene-009.jpg"]
    v10 = scenes_by_file["scene-010.jpg"]
    assert guard.classify(v9).dangerous is False
    rep9 = produce.scout_scene(v9, state=st, guard=guard)
    assert rep9["recommendation"]["action"] == "scroll_rental_picker"
    assert guard.check_tap(v9, rep9["planned_tap"]["label"], rep9["planned_tap"]["reason"])["decision"] == "allow"

    rep10 = produce.scout_scene(v10, state=st, guard=guard)
    assert rep10["recommendation"]["action"] == "refresh_rental_picker"
    assert rep10["planned_tap"]["label"] == "リスト更新"
    assert guard.check_tap(v10, rep10["planned_tap"]["label"], rep10["planned_tap"]["reason"])["decision"] == "allow"
    assert all(entry["decision"] == "allow" for entry in guard.audit_log)


def test_rental_picker_fallbacks_hydrate_and_prefer_primary_when_present(tmp_path: Path):
    """Wave 65C: Hydrate `rental_support_fallbacks` (deduped, fail-closed on invalid entries),
    round-trip in ProduceState, and ignore fallbacks when primary target is found."""
    _write_master_supports(tmp_path)
    produce_dir = tmp_path / "produce"
    produce_dir.mkdir(parents=True, exist_ok=True)
    loadout_payload = {
        "idol": "葛城リーリヤ【Agitato】",
        "idol_id": "p_card-kllk-3-004",
        "plan": "センス",
        "supports": [],
        "rental_support": _target_rental(),
        "rental_support_fallbacks": [
            "s_card-3-0093",  # duplicate of primary -> skipped
            "s_card-invalid-9999",  # invalid -> skipped fail-closed
            "s_card-3-0069",
            "s_card-3-0007",
            "s_card-3-0069",  # duplicate fallback -> skipped
            "s_card-3-0025",
            12345,  # non-string/mapping -> skipped fail-closed
        ],
        "memories": [],
    }
    (produce_dir / "loadout_agitato.json").write_text(
        json.dumps(loadout_payload, ensure_ascii=False), encoding="utf-8"
    )

    st = produce.ProduceState(
        run_id="t-rental-fb-primary",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.run_data_dir = tmp_path
    st.terminal_setup = dict(loadout_payload)
    assert produce._hydrate_state_from_loadout(st, "auto", tmp_path) is True
    # Strict fail-closed default: `allow_rental_fallback` is False unless explicitly opted in.
    assert st.setup_rental_allow_fallback is False
    assert [fb["id"] for fb in st.setup_rental_fallbacks] == [
        "s_card-3-0069",
        "s_card-3-0007",
        "s_card-3-0025",
    ]
    restored = produce.ProduceState.from_dict(st.to_dict())
    assert restored.setup_rental_allow_fallback is False
    assert [fb["id"] for fb in restored.setup_rental_fallbacks] == [
        "s_card-3-0069",
        "s_card-3-0007",
        "s_card-3-0025",
    ]

    # Explicit opt-in (`allow_rental_fallback: true`) hydrates and round-trips cleanly.
    loadout_opt_in = dict(loadout_payload, allow_rental_fallback=True)
    (produce_dir / "loadout_agitato.json").write_text(
        json.dumps(loadout_opt_in, ensure_ascii=False), encoding="utf-8"
    )
    st_opt = produce.ProduceState(
        run_id="t-rental-fb-optin",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st_opt.run_data_dir = tmp_path
    assert produce._hydrate_state_from_loadout(st_opt, "auto", tmp_path) is True
    assert st_opt.setup_rental_allow_fallback is True
    assert produce.ProduceState.from_dict(st_opt.to_dict()).setup_rental_allow_fallback is True

    # Primary target and fallback #1 both present -> selects primary immediately, ignores fallbacks.
    guard = ProduceGuard()
    v1 = _rental_view(
        header_name="いつまでも続けばいいのに",
        header_reward="夏夜に咲く思い出",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "夏夜に咲く思い出"),
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v1, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["recommendation"]["target_rental_id"] == "s_card-3-0093"
    assert rep1["recommendation"].get("fallback") is not True
    assert rep1["planned_tap"]["label"] == "かなで"

    v2 = _rental_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "夏夜に咲く思い出"),
            ("かなで", "PLV 88", "60.XxXX", "夢を叶えるために"),
        ],
        ts=2.0,
    )
    rep2 = produce.scout_scene(v2, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "confirm_rental"
    assert rep2["recommendation"]["rental_id"] == "s_card-3-0093"
    assert rep2["recommendation"].get("fallback") is not True
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0093"


def test_rental_picker_selects_highest_priority_fallback_after_refreshes_and_syncs(tmp_path: Path, caplog):
    """Wave 65C: When primary is absent after bounded refreshes, select highest-priority
    fallback present (either directly on current viewport or via bounded upward scroll),
    verify header, confirm `決定`, and sync `terminal_setup`."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    fallbacks = produce._resolve_rental_support_fallbacks(
        ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"],
        primary_id="s_card-3-0093",
        data_dir=tmp_path,
    )

    # --- Case A: Fallback #1 (`s_card-3-0069`) present on final viewport after 3 refreshes (explicit opt-in) ---
    st_a = _make_state(tmp_path, allow_fallback=True)
    st_a.setup_rental_fallbacks = list(fallbacks)
    v_fb1 = _add_lv_toolbar(
        _rental_view(
            header_name="もうすぐ本番ですね",
            header_reward="素敵なお仕事",
            rows=[
                ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
                ("よッたんP", "PLV 62", "60.XxXX", "夏夜に咲く思い出"),
            ],
            ts=1.0,
        )
    )
    # Passes 0..2 still refresh first (never settle for fallback before primary refreshes exhaust!).
    for _ in range(produce.RENTAL_PICKER_MAX_REFRESHES):
        assert produce.scout_scene(v_fb1, state=st_a, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
        assert produce.scout_scene(v_fb1, state=st_a, guard=guard)["recommendation"]["action"] == "refresh_rental_picker"
    # Final pass: scroll -> exhausted -> immediately selects fallback #1 (`s_card-3-0069`).
    assert produce.scout_scene(v_fb1, state=st_a, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_pick = produce.scout_scene(v_fb1, state=st_a, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    assert rep_pick["recommendation"]["fallback"] is True
    assert rep_pick["recommendation"]["target_match"] is True
    assert rep_pick["recommendation"]["target_rental_id"] == "s_card-3-0069"
    assert rep_pick["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert rep_pick["planned_tap"]["label"] == "よッたんP"

    v_fb1_hdr = _add_lv_toolbar(
        _rental_view(
            header_name="いつまでも続けばいいのに",
            header_reward="夏夜に咲く思い出",
            rows=[
                ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
                ("よッたんP", "PLV 62", "60.XxXX", "夏夜に咲く思い出"),
            ],
            ts=2.0,
        )
    )
    with caplog.at_level(logging.WARNING, logger="gk.agent.produce"):
        rep_confirm = produce.scout_scene(v_fb1_hdr, state=st_a, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm["recommendation"]["fallback"] is True
    assert rep_confirm["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert rep_confirm["recommendation"]["rental_id"] == "s_card-3-0069"
    assert rep_confirm["planned_tap"]["label"] == "決定"
    assert st_a.setup_rental_verified is True
    assert st_a.setup_rental_actual is not None
    assert st_a.setup_rental_actual["id"] == "s_card-3-0069"
    assert st_a.terminal_setup["rental_support"]["id"] == "s_card-3-0069"
    assert any("s_card-3-0093" in r.message and "s_card-3-0069" in r.message for r in caplog.records)

    # --- Case B: Fallback #1 absent; Fallback #2 (`0007`) seen at top, Fallback #3 (`0025`) at bottom ---
    # Must prefer higher-priority Fallback #2 (`0007`) via bounded upward scroll.
    st_b = _make_state(tmp_path, allow_fallback=True)
    st_b.setup_rental_fallbacks = list(fallbacks)
    st_b.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    v_top = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("あおい", "PLV 85", "60.XxXX", "星のリトルプリンス"),
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1.0,
    )
    v_bot = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("りう", "PLV 84", "60.XxXX", "とうちょーのきろく"),
            ("もりぞう", "PLV 66", "60.XxXX", "素敵なお仕事"),
        ],
        ts=2.0,
    )
    # Primary downward scan: sees `0007` on v_top, then `0025` on v_bot, then exhausts at v_bot.
    assert produce.scout_scene(v_top, state=st_b, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    assert produce.scout_scene(v_bot, state=st_b, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_up = produce.scout_scene(v_bot, state=st_b, guard=guard)
    assert rep_up["recommendation"]["action"] == "scroll_rental_picker"
    assert rep_up["recommendation"]["direction"] == "up"
    assert rep_up["recommendation"]["fallback"] is True
    assert rep_up["recommendation"]["target_rental_id"] == "s_card-3-0007"
    # Upward scroll drags finger downward (start_y < end_y).
    assert rep_up["planned_tap"]["point"][1] < rep_up["planned_tap"]["drag_to"][1]
    assert guard.check_tap(v_bot, rep_up["planned_tap"]["label"], rep_up["planned_tap"]["reason"])["decision"] == "allow"

    # Verify `_scout_live_scene` also re-derives upward drag_to cleanly.
    class _FakeRun:
        service = None

    st_live = _make_state(tmp_path, allow_fallback=True)
    st_live.setup_rental_fallbacks = list(fallbacks)
    st_live.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    st_live.setup_rental_fallback_target = fallbacks[1]
    rep_live = asyncio.run(produce._scout_live_scene(_FakeRun(), v_bot, st_live, 0, guard))
    assert rep_live["recommendation"]["action"] == "scroll_rental_picker"
    assert rep_live["recommendation"]["direction"] == "up"
    assert rep_live["planned_tap"]["point"][1] < rep_live["planned_tap"]["drag_to"][1]

    # Reaching v_top selects `s_card-3-0007` (`あおい`), verifies header, and confirms `決定`.
    rep_pick2 = produce.scout_scene(v_top, state=st_b, guard=guard)
    assert rep_pick2["recommendation"]["action"] == "select_rental_card"
    assert rep_pick2["recommendation"]["fallback"] is True
    assert rep_pick2["recommendation"]["target_rental_id"] == "s_card-3-0007"
    assert rep_pick2["planned_tap"]["label"] == "あおい"

    v_top_hdr = _rental_view(
        header_name="まるで王子様みたいな",
        header_reward="星のリトルプリンス",
        rows=[
            ("あおい", "PLV 85", "60.XxXX", "星のリトルプリンス"),
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
        ],
        ts=3.0,
    )
    rep_confirm2 = produce.scout_scene(v_top_hdr, state=st_b, guard=guard)
    assert rep_confirm2["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm2["recommendation"]["fallback"] is True
    assert rep_confirm2["recommendation"]["rental_id"] == "s_card-3-0007"
    assert st_b.terminal_setup["rental_support"]["id"] == "s_card-3-0007"


def test_rental_picker_all_fallbacks_absent_falls_back_cleanly_without_looping(tmp_path: Path):
    """Wave 65C: When primary AND all configured fallbacks are absent, fall back cleanly
    to the best eligible card on screen without extra reverse scrolls or infinite loops."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    fallbacks = produce._resolve_rental_support_fallbacks(
        ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"],
        primary_id="s_card-3-0093",
        data_dir=tmp_path,
    )
    st = _make_state(tmp_path, allow_fallback=True)
    st.setup_rental_fallbacks = list(fallbacks)
    st.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES

    v_only_0099 = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("りう", "PLV 84", "60.XxXX", "素敵なお仕事"),
        ],
        ts=1.0,
    )
    # 1 downward scroll -> unchanged viewport -> immediately exhausts (zero reverse scrolls!) -> picks `ひびの` -> confirms `0099`.
    assert produce.scout_scene(v_only_0099, state=st, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_pick = produce.scout_scene(v_only_0099, state=st, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    assert rep_pick["recommendation"]["fallback"] is True
    assert rep_pick["planned_tap"]["label"] == "ひびの"
    assert st.setup_rental_exhausted is True

    rep_confirm = produce.scout_scene(v_only_0099, state=st, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm["recommendation"]["fallback"] is True
    assert rep_confirm["recommendation"]["rental_id"] == "s_card-3-0099"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0099"

    # Also verify bounded reverse-scroll exhaustion when a previously seen fallback disappears on scroll-up.
    st_vanish = _make_state(tmp_path, allow_fallback=True)
    st_vanish.setup_rental_fallbacks = list(fallbacks)
    st_vanish.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    st_vanish.setup_rental_seen_fallback_ids = ["s_card-3-0007"]
    assert produce.scout_scene(v_only_0099, state=st_vanish, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    # Promotes `0007` and scrolls up once.
    rep_up = produce.scout_scene(v_only_0099, state=st_vanish, guard=guard)
    assert rep_up["recommendation"]["action"] == "scroll_rental_picker"
    assert rep_up["recommendation"]["direction"] == "up"
    # Next frame unchanged -> reverse-scroll exhausts immediately -> falls back to `ひびの` -> confirms `0099`.
    rep_fb = produce.scout_scene(v_only_0099, state=st_vanish, guard=guard)
    assert rep_fb["recommendation"]["action"] == "select_rental_card"
    assert rep_fb["recommendation"]["fallback"] is True
    assert rep_fb["planned_tap"]["label"] == "ひびの"
    assert st_vanish.setup_rental_exhausted is True
    rep_done = produce.scout_scene(v_only_0099, state=st_vanish, guard=guard)
    assert rep_done["recommendation"]["action"] == "confirm_rental"
    assert rep_done["recommendation"]["rental_id"] == "s_card-3-0099"


def test_run24_saved_rental_picker_scenes_select_top3_fallback_instead_of_0099(tmp_path: Path):
    """Wave 65C: Replay Run #24's saved `rental_picker` scenes (`scene-000.jpg`–`scene-009.jpg`)
    with `rental_support_fallbacks = ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"]` and
    verify it selects top-ranked fallback `s_card-3-0069` (`いつまでも続けばいいのに`) instead of `0099`."""
    evidence_path = Path(
        "/media/gakumas/data/produce/evidence/20261228-215021-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    )
    if not evidence_path.is_file():
        pytest.skip("Run #24 evidence trace not present on this host")

    target_files = [f"scene-{i:03d}.jpg" for i in range(10)]
    scenes_by_file: dict[str, View] = {}
    with evidence_path.open(encoding="utf-8") as fh:
        for line in fh:
            ev = json.loads(line)
            if ev.get("event") == "scene":
                fname = (ev.get("image") or {}).get("file")
                if fname in target_files:
                    scenes_by_file[fname] = View.parse(ev["scene"])
            if len(scenes_by_file) == len(target_files):
                break
    assert len(scenes_by_file) == len(target_files)

    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="t-run24-rental-fb",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.setup_rental_allow_fallback = True
    st.setup_rental_target = _target_rental()
    st.setup_rental_fallbacks = produce._resolve_rental_support_fallbacks(
        ["s_card-3-0069", "s_card-3-0007", "s_card-3-0025"],
        primary_id="s_card-3-0093",
    )
    assert [fb["id"] for fb in st.setup_rental_fallbacks] == [
        "s_card-3-0069",
        "s_card-3-0007",
        "s_card-3-0025",
    ]
    st.terminal_setup = {
        "idol": "葛城リーリヤ【Agitato】",
        "supports": [],
        "rental_support": _target_rental(),
        "memories": [],
    }
    # Simulate final pass after bounded refreshes exhausted.
    st.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES

    # Walk the distinct scrolled viewports of Run #24's friend list (omitting pre-65A static
    # inspect duplicates like scene-004.jpg which repeated scene-003.jpg's viewport).
    scroll_files = [
        "scene-000.jpg",
        "scene-001.jpg",
        "scene-003.jpg",
        "scene-005.jpg",
        "scene-007.jpg",
        "scene-009.jpg",
    ]
    for fname in scroll_files:
        v = scenes_by_file[fname]
        assert guard.classify(v).dangerous is False
        rep = produce.scout_scene(v, state=st, guard=guard)
        assert rep["recommendation"]["action"] == "scroll_rental_picker"
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Bottom of list unchanged on next frame (`scene-009.jpg`) -> selects `s_card-3-0069` (`よッたんP`), NOT `0099`!
    v_end = scenes_by_file["scene-009.jpg"]
    rep_pick = produce.scout_scene(v_end, state=st, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    assert rep_pick["recommendation"]["fallback"] is True
    assert rep_pick["recommendation"]["target_match"] is True
    assert rep_pick["recommendation"]["target_rental_id"] == "s_card-3-0069"
    assert rep_pick["planned_tap"]["label"] == "よッたんP"
    assert guard.check_tap(v_end, rep_pick["planned_tap"]["label"], rep_pick["planned_tap"]["reason"])["decision"] == "allow"
    assert all(entry["decision"] == "allow" for entry in guard.audit_log)

    # Next frame with updated header for `s_card-3-0069` -> confirms `決定` and syncs `terminal_setup`.
    v_confirm = _rental_view(
        header_name="いつまでも続けばいいのに",
        header_reward="夏夜に咲く思い出",
        rows=[("よッたんP", "PLV 62", "60.XxXX", "夏夜に咲く思い出")],
        ts=v_end.ts + 1.0,
    )
    rep_confirm = produce.scout_scene(v_confirm, state=st, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_rental"
    assert rep_confirm["recommendation"]["fallback"] is True
    assert rep_confirm["recommendation"]["rental_id"] == "s_card-3-0069"
    assert rep_confirm["planned_tap"]["label"] == "決定"
    assert st.terminal_setup["rental_support"]["id"] == "s_card-3-0069"


def test_run25_saved_rental_picker_refresh_lands_on_real_bottom_button():
    """Wave 66B: Replay Run #25's saved `rental_picker` scenes (`scene-066.jpg`, `scene-068.jpg`,
    `scene-085.jpg`, `scene-086.jpg`) and verify `_rental_refresh_point()` lands squarely on
    the real bottom circular-arrows refresh pill `[↻]` (`x in [0.4963, 0.6056]`, `y in [0.8208, 0.8531]`)
    — NOT on `[▽ Lv]` or the right-hand sort toggle `[↓≡]` — and passes `ProduceGuard.check_tap == 'allow'`."""
    evidence_path = Path(
        "/media/gakumas/data/produce/evidence/20261229-003957-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    )
    if not evidence_path.is_file():
        pytest.skip("Run #25 evidence trace not present on this host")

    target_files = ("scene-066.jpg", "scene-068.jpg", "scene-085.jpg", "scene-086.jpg")
    scenes_by_file: dict[str, View] = {}
    with evidence_path.open(encoding="utf-8") as fh:
        for line in fh:
            ev = json.loads(line)
            if ev.get("event") == "scene":
                fname = (ev.get("image") or {}).get("file")
                if fname in target_files:
                    scenes_by_file[fname] = View.parse(ev["scene"])
            if len(scenes_by_file) == len(target_files):
                break
    assert set(scenes_by_file) == set(target_files)

    guard = ProduceGuard()
    for fname in target_files:
        v = scenes_by_file[fname]
        pt = produce._rental_refresh_point(v)
        assert pt is not None, f"missing refresh point on {fname}"
        rx, ry = pt
        # Measured pixel bounds of `[↻]` refresh pill on Run #25 `scene-066.jpg` (540x960).
        assert 0.4963 <= rx <= 0.6056, f"{fname}: rx={rx} outside [↻] pill"
        assert 0.8208 <= ry <= 0.8531, f"{fname}: ry={ry} outside [↻] pill"
        assert guard.check_tap(v, "リスト更新", "refresh rental_picker friend list")["decision"] == "allow"


def test_rental_picker_scroll_settle_and_target_match_retries_once_on_inertia_miss(tmp_path: Path):
    """Wave 67G (Run #26 Step 21-22): `scroll_rental_picker` settles for `SETTLE_SETUP_TRANSITION_S`
    (0.85s) so scroll inertia stops, and a `target_match` row whose first tap misses (header
    unchanged) retries once instead of being permanently blacklisted and scrolled past."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    # 1. Post-scroll settle matches `refresh_rental_picker` (`>= 0.85s`).
    settle_s = produce._post_tap_settle_s(
        "setup_wizard",
        {"action": "scroll_rental_picker", "step": "rental_picker"},
        {"label": "フレンドリスト"},
    )
    assert settle_s >= produce.SETTLE_SETUP_TRANSITION_S

    # 2. First tap on `target_match` row misses (header stays non-target) -> retries once, then confirms.
    st = _make_state(tmp_path)
    v_miss_hdr = _rental_view(
        header_name="念入りにストレッチ",
        header_reward="",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("にし", "PLV 87", "60.XxXX", "夢を叶えるために"),
        ],
        ts=1.0,
    )
    rep1 = produce.scout_scene(v_miss_hdr, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["recommendation"]["target_match"] is True
    assert rep1["planned_tap"]["label"] == "にし"
    assert "にし|plv87" not in st.setup_rental_inspected_rows

    # Next frame: header unchanged (tap missed due to inertia) -> retries `にし` once instead of scrolling!
    v_stationary = _rental_view(
        header_name="念入りにストレッチ",
        header_reward="",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("にし", "PLV 87", "60.XxXX", "夢を叶えるために"),
        ],
        ts=2.0,
    )
    rep2 = produce.scout_scene(v_stationary, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "select_rental_card"
    assert rep2["recommendation"]["target_match"] is True
    assert rep2["recommendation"]["retry"] == 2
    assert rep2["planned_tap"]["label"] == "にし"

    # Retry succeeds: header now matches target -> confirms `決定` and syncs `terminal_setup`.
    v_confirmed = _rental_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("にし", "PLV 87", "60.XxXX", "夢を叶えるために"),
        ],
        ts=3.0,
    )
    rep3 = produce.scout_scene(v_confirmed, state=st, guard=guard)
    assert rep3["recommendation"]["action"] == "confirm_rental"
    assert rep3["recommendation"]["rental_id"] == "s_card-3-0093"
    assert st.setup_rental_verified is True

    # 3. If retry ALSO fails (2 attempts exhausted), scrolls on instead of looping forever.
    st_exhaust = _make_state(tmp_path)
    assert produce.scout_scene(v_miss_hdr, state=st_exhaust, guard=guard)["recommendation"]["action"] == "select_rental_card"
    assert produce.scout_scene(v_stationary, state=st_exhaust, guard=guard)["recommendation"]["retry"] == 2
    rep_after_2 = produce.scout_scene(v_stationary, state=st_exhaust, guard=guard)
    assert rep_after_2["recommendation"]["action"] == "scroll_rental_picker"

    # 4. If tapping a `target_match` row changes header to a DIFFERENT non-target card (false-positive tile),
    #    the selected-row guard blocks re-tapping it (never triggers confirm-on-re-tap).
    st_fp = _make_state(tmp_path)
    assert produce.scout_scene(v_miss_hdr, state=st_fp, guard=guard)["planned_tap"]["label"] == "にし"
    v_wrong_hdr = _rental_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        rows=[
            ("ひびの", "PLV 90", "60.XxXX", "素敵なお仕事"),
            ("にし", "PLV 87", "60.XxXX", "夢を叶えるために"),
        ],
        ts=4.0,
    )
    rep_fp = produce.scout_scene(v_wrong_hdr, state=st_fp, guard=guard)
    assert rep_fp["recommendation"]["action"] == "scroll_rental_picker"


def test_rental_picker_never_retaps_already_selected_row_across_refresh_or_icon_text_flip(tmp_path: Path):
    """Wave 67G (Run #26 Steps 17-30): An already-selected friend row must NEVER be re-tapped
    as an `inspecting=True` probe (which would confirm & exit `rental_picker`), including
    after `refresh_rental_picker` and when OCR toggles the friend name between `icon` and `text`."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    st = _make_state(tmp_path)

    def _pepe_view(*, header_name: str, header_reward: str, name_as_icon: bool, ts: float) -> View:
        els = [
            _el("text", "ボーカル", 0.1981, 0.0219, 0.1278, 0.024),
            _el("text", "ダンス", 0.4056, 0.0208, 0.0981, 0.025),
            _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
            _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
            _el("text", header_name, 0.0333, 0.1219, 0.3093, 0.026),
            _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0302),
            # Row 0: contradicts target (`素敵なお仕事`)
            _el("text", "番組", 0.0537, 0.5031, 0.0981, 0.0354),
            _el("text", "PLV 54", 0.5074, 0.5354, 0.1185, 0.026),
            _el("tile", "素敵なお仕事", 0.363, 0.5635, 0.1167, 0.0667, tile_class="item"),
            # Row 1: `ペーペー丸` PLV72 with no reward tile (R card) and secondary Lv button `40888x`
            _el("icon" if name_as_icon else "text", "ペーペー丸", 0.0463, 0.6542, 0.2167, 0.0354),
            _el("button", "40888x", 0.0574, 0.6885, 0.3019, 0.0969, state="secondary"),
            _el("text", "PLV72", 0.5074, 0.6885, 0.1167, 0.025),
            # Toolbar & bottom bar
            _el("text", "√プラン適正", 0.7426, 0.7802, 0.2093, 0.0281),
            _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2556, 0.0458, state="secondary"),
            _el("button", "Lv", 0.6333, 0.8229, 0.1926, 0.0292, state="dim"),
            _el("button", "キャンセル", 0.1296, 0.875, 0.35, 0.0604, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ]
        if header_reward:
            els.append(_el("tile", header_reward, 0.1259, 0.1646, 0.1778, 0.1, tile_class="item"))
        return View(els, ts)

    # Step 17: probes `ペーペー丸` (`inspecting=True`).
    v17 = _pepe_view(header_name="もうすぐ本番ですね", header_reward="素敵なお仕事", name_as_icon=False, ts=1.0)
    rep17 = produce.scout_scene(v17, state=st, guard=guard)
    assert rep17["recommendation"]["action"] == "select_rental_card"
    assert rep17["recommendation"]["inspecting"] is True
    assert rep17["planned_tap"]["label"] == "ペーペー丸"

    # Step 18: header updated to `念入りにストレッチ` -> `ペーペー丸` is now selected; scrolls down.
    v18 = _pepe_view(header_name="念入りにストレッチ", header_reward="", name_as_icon=False, ts=2.0)
    rep18 = produce.scout_scene(v18, state=st, guard=guard)
    assert rep18["recommendation"]["action"] == "scroll_rental_picker"
    assert st.setup_rental_selected_row is not None
    assert st.setup_rental_selected_row[1] == "plv72"

    # Step 19: bottom unchanged -> triggers `refresh_rental_picker`, preserving selected-row guard!
    rep19 = produce.scout_scene(v18, state=st, guard=guard)
    assert rep19["recommendation"]["action"] == "refresh_rental_picker"
    assert st.setup_rental_inspected_rows == []
    assert st.setup_rental_selected_row is not None

    # Step 29 (post-refresh): `ペーペー丸` OCR'd as `icon` (header STILL `念入りにストレッチ`) -> MUST NOT probe!
    v29 = _pepe_view(header_name="念入りにストレッチ", header_reward="", name_as_icon=True, ts=3.0)
    rep29 = produce.scout_scene(v29, state=st, guard=guard)
    assert rep29["recommendation"]["action"] == "scroll_rental_picker"

    # Step 30 (post-refresh): `ペーペー丸` flips back to `text` (header STILL `念入りにストレッチ`) -> MUST NOT probe!
    v30 = _pepe_view(header_name="念入りにストレッチ", header_reward="", name_as_icon=False, ts=4.0)
    rep30 = produce.scout_scene(v30, state=st, guard=guard)
    assert rep30["recommendation"]["action"] != "select_rental_card"

    # Different friend who happens to share `PLV72` IS still eligible for inspection.
    v_other_same_plv = _rental_view(
        header_name="念入りにストレッチ",
        header_reward="",
        rows=[("べつじん", "PLV 72", "60.XxXX", "")],
        ts=5.0,
    )
    rep_other = produce.scout_scene(v_other_same_plv, state=st, guard=guard)
    assert rep_other["recommendation"]["action"] == "select_rental_card"
    assert rep_other["recommendation"]["inspecting"] is True
    assert rep_other["planned_tap"]["label"] == "べつじん"

    # Same-pass OCR flip (`icon` -> `text`) on an inspected row also never double-taps.
    st_flip = _make_state(tmp_path)
    v_icon = _pepe_view(header_name="もうすぐ本番ですね", header_reward="素敵なお仕事", name_as_icon=True, ts=6.0)
    rep_i1 = produce.scout_scene(v_icon, state=st_flip, guard=guard)
    assert rep_i1["recommendation"]["action"] == "select_rental_card"
    assert rep_i1["recommendation"]["inspecting"] is True
    # Prefers `PLV72` over card-level `button '40888x'` when friend name is `icon`.
    assert rep_i1["planned_tap"]["label"] == "PLV72"
    v_text = _pepe_view(header_name="もうすぐ本番ですね", header_reward="素敵なお仕事", name_as_icon=False, ts=7.0)
    rep_i2 = produce.scout_scene(v_text, state=st_flip, guard=guard)
    assert rep_i2["recommendation"]["action"] == "scroll_rental_picker"


def test_step2_support_fails_closed_when_required_rental_unverified(tmp_path: Path):
    """Wave 67G (Run #26 Step 32): When a required `rental_support` is configured and
    `setup_rental_verified` is False (e.g. `rental_picker` exited unexpectedly), `step2_support`
    must NOT tap `次へ` — it re-opens `rental_picker` up to `RENTAL_PICKER_MAX_REOPENS` (2×)
    via anchor-derived slot geometry, then fails closed (`stop_rental_unverified`)."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    def _step2_populated_view(*, include_anchors: bool = True, ts: float = 1.0) -> View:
        els = [
            _el("button", "2.サポート選択", 0.0556, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("button", "三 20/20", 0.0333, 0.5083, 0.1759, 0.0292, state="dim"),
            _el("button", "lln 育成情報", 0.0315, 0.8042, 0.2611, 0.0719, state="secondary"),
            _el("button", "国 編成詳細", 0.7074, 0.8292, 0.2556, 0.0437, state="secondary"),
            _el("button", "次へ", 0.3222, 0.8094, 0.4093, 0.074, state="primary"),
            _el("text", "サポートカード編成20", 0.0352, 0.7667, 0.2981, 0.0208),
        ]
        if include_anchors:
            els.extend([
                _el("icon", "レンタル", 0.8352, 0.5802, 0.1296, 0.1021),
                _el("button", "リセット", 0.5519, 0.7604, 0.163, 0.0312, state="secondary"),
                _el("button", "おまかせ", 0.7444, 0.7604, 0.2148, 0.0312, state="secondary"),
            ])
        return View(els, ts)

    st = _make_state(tmp_path)
    st.slot20_done["step2_support"] = True
    st.setup_rental_verified = False

    v_pop = _step2_populated_view(include_anchors=True, ts=1.0)

    # Reopen attempt 1: refuses `次へ`, opens rental slot 6 via `slot20.setup_slot_grid`.
    rep1 = produce.scout_scene(v_pop, state=st, guard=guard)
    assert rep1["screen"] == "setup_wizard"
    assert rep1["parsed"]["step"] == "step2_support"
    assert rep1["parsed"]["rental_unverified"] is True
    assert rep1["recommendation"]["action"] == "open_rental_picker"
    assert rep1["recommendation"]["reopen"] == 1
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] != "次へ"
    assert guard.check_tap(v_pop, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # `_scout_live_scene` preserves the anchor-derived reopen tap instead of blanking it as unanchored.
    class _FakeRun:
        service = None

    st_live = _make_state(tmp_path)
    st_live.slot20_done["step2_support"] = True
    rep_live = asyncio.run(produce._scout_live_scene(_FakeRun(), v_pop, st_live, 0, guard))
    assert rep_live["recommendation"]["action"] == "open_rental_picker"
    assert rep_live["recommendation"]["reopen"] == 1
    assert rep_live["planned_tap"] is not None

    # Reopen attempt 2: still unverified -> reopens once more.
    rep2 = produce.scout_scene(v_pop, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "open_rental_picker"
    assert rep2["recommendation"]["reopen"] == 2

    # Attempt 3: reopen budget exhausted -> strictly fails closed (`stop_rental_unverified`, zero tap).
    rep3 = produce.scout_scene(v_pop, state=st, guard=guard)
    assert rep3["recommendation"]["action"] == "stop_rental_unverified"
    assert rep3["recommendation"]["expected_rental_id"] == "s_card-3-0093"
    assert rep3["recommendation"]["reopens"] == produce.RENTAL_PICKER_MAX_REOPENS
    assert rep3["planned_tap"] is None

    # Missing slot anchors -> fails closed immediately without hardcoded coordinates.
    st_no_anchor = _make_state(tmp_path)
    st_no_anchor.slot20_done["step2_support"] = True
    v_no_anchor = _step2_populated_view(include_anchors=False, ts=2.0)
    rep_na = produce.scout_scene(v_no_anchor, state=st_no_anchor, guard=guard)
    assert rep_na["recommendation"]["action"] == "stop_rental_unverified"
    assert rep_na["planned_tap"] is None

    # Once verified, `step2_support` advances normally via `次へ`.
    st_ok = _make_state(tmp_path)
    st_ok.slot20_done["step2_support"] = True
    st_ok.setup_rental_verified = True
    rep_ok = produce.scout_scene(v_pop, state=st_ok, guard=guard)
    assert rep_ok["recommendation"]["action"] == "setup_next"
    assert rep_ok["planned_tap"]["label"] == "次へ"


def test_wave70b_rental_picker_overlapping_stride_and_extended_refresh_cap(tmp_path: Path):
    """Wave 70B (Run #28): Raise bounded `リスト更新` cap to 8 (still strictly fail-closed)
    and tighten scroll stride to 0.44 * band_h (with max 14 scrolls) so rows near the
    frosted-glass toolbar cannot jump straight to the clipped top edge."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()
    assert produce.RENTAL_PICKER_MAX_REFRESHES == 8
    assert produce.RENTAL_PICKER_MAX_SCROLLS == 14

    v_list = _add_lv_toolbar(
        _rental_view(
            header_name="もうすぐ本番ですね",
            header_reward="素敵なお仕事",
            rows=[
                ("プロデューサー", "PLv 64", "45.X", "夏夜に咲く思い出"),
                ("番組", "PLV 54", "40", "紅葉ランニング"),
            ],
            ts=1.0,
        )
    )
    down = produce._rental_list_swipe(v_list, up=False)
    up = produce._rental_list_swipe(v_list, up=True)
    assert down is not None and up is not None
    # Tighter 0.44 * band_h drag (~0.15 of screen height, strictly smaller than old 0.56 * band_h).
    down_span = down[0][1] - down[1][1]
    up_span = up[1][1] - up[0][1]
    assert 0.12 <= down_span <= 0.17
    assert abs(down_span - up_span) < 1e-3

    # At refreshes=3 (where Run #28 previously stopped), exhausting the pass now issues refresh #4.
    st_mid = _make_state(tmp_path)
    st_mid.setup_rental_refreshes = 3
    assert produce.scout_scene(v_list, state=st_mid, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_ref4 = produce.scout_scene(v_list, state=st_mid, guard=guard)
    assert rep_ref4["recommendation"]["action"] == "refresh_rental_picker"
    assert rep_ref4["recommendation"]["refresh"] == 4
    assert rep_ref4["planned_tap"] is not None
    assert rep_ref4["planned_tap"]["label"] == "リスト更新"
    assert guard.check_tap(v_list, rep_ref4["planned_tap"]["label"], rep_ref4["planned_tap"]["reason"])["decision"] == "allow"

    # At refreshes=8 with `allow_fallback=False`, strictly fails closed (zero `決定` tap).
    st_end = _make_state(tmp_path, allow_fallback=False)
    st_end.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    assert produce.scout_scene(v_list, state=st_end, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    rep_stop = produce.scout_scene(v_list, state=st_end, guard=guard)
    assert rep_stop["recommendation"]["action"] == "stop_rental_target_not_found"
    assert rep_stop["recommendation"]["refreshes"] == 8
    assert rep_stop["recommendation"]["max_refreshes"] == 8
    assert rep_stop["planned_tap"] is None
    assert st_end.setup_rental_verified is False

    # Replay Run #28's saved paused scene when present on host.
    paused_scene = Path("/tmp/run28_meta_paused2_scene.json")
    if paused_scene.is_file():
        payload = json.loads(paused_scene.read_text(encoding="utf-8"))
        v_run28 = View.parse(payload["payload"])
        st_run28 = _make_state(tmp_path, allow_fallback=False)
        st_run28.setup_rental_refreshes = 3
        rep_s = produce.scout_scene(v_run28, state=st_run28, guard=guard)
        assert rep_s["recommendation"]["action"] == "scroll_rental_picker"
        rep_r4 = produce.scout_scene(v_run28, state=st_run28, guard=guard)
        assert rep_r4["recommendation"]["action"] == "refresh_rental_picker"
        assert rep_r4["recommendation"]["refresh"] == 4
        assert rep_r4["planned_tap"]["label"] == "リスト更新"
        assert guard.check_tap(v_run28, rep_r4["planned_tap"]["label"], rep_r4["planned_tap"]["reason"])["decision"] == "allow"


def test_wave71g_noop_inspect_preserves_selected_row_and_skips_equipped_row(tmp_path: Path):
    """Wave 71G (Run #30 Steps 28-79):
    1. A no-op `inspecting=True` tap (header unchanged) must NEVER evict the previously selected
       friend row from the confirm-on-re-tap guard.
    2. A friend row carrying `編成中` (currently equipped & pre-selected on open) must NEVER be
       probed with `inspecting=True` when `header_matches_target` is False, while still confirming
       normally via `決定` if `header_matches_target` is True.
    3. Reopening `rental_picker` from `step2_support` preserves the last pending-tap row as a
       defense-in-depth guard even if OCR drops `編成中` on the reopened frame."""
    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    def _r_row_view(
        *,
        header_name: str,
        top_row: tuple[str, str, str],
        bot_row: tuple[str, str, str],
        bot_equipped: bool = False,
        header_reward: str = "",
        ts: float = 1.0,
    ) -> View:
        els = [
            _el("text", "ボーカル", 0.1981, 0.0219, 0.1278, 0.024),
            _el("text", "ダンス", 0.4056, 0.0208, 0.0981, 0.025),
            _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
            _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
            _el("text", header_name, 0.0333, 0.1219, 0.3093, 0.026),
            _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0302),
            # Row 0
            _el("text", top_row[0], 0.0537, 0.5031, 0.16, 0.03),
            _el("text", top_row[1], 0.5074, 0.5354, 0.1185, 0.026),
            # Row 1
            _el("text", bot_row[0], 0.0519, 0.6625, 0.1667, 0.0292),
            _el("text", bot_row[1], 0.5074, 0.6885, 0.1167, 0.025),
            # Toolbar & footer
            _el("text", "√プラン適正", 0.7426, 0.7802, 0.2093, 0.0281),
            _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2556, 0.0458, state="secondary"),
            _el("button", "Lv", 0.6333, 0.8229, 0.1926, 0.0292, state="dim"),
            _el("button", "キャンセル", 0.1296, 0.875, 0.35, 0.0604, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ]
        if top_row[2]:
            els.append(_el("tile", top_row[2], 0.363, 0.5635, 0.1167, 0.0656, tile_class="item"))
        if bot_row[2]:
            els.append(_el("tile", bot_row[2], 0.363, 0.715, 0.1167, 0.0656, tile_class="item"))
        if bot_equipped:
            els.append(_el("button", "編成中 13388", 0.0574, 0.6687, 0.3019, 0.1167, state="dim"))
        if header_reward:
            els.append(_el("text", "獲得", 0.0407, 0.1573, 0.0759, 0.024))
            els.append(_el("tile", header_reward, 0.1259, 0.1646, 0.1778, 0.1, tile_class="item"))
        return View(els, ts)

    # 1. No-op inspect tap (`friend_b`) after refresh must NOT clobber selected `friend_a`.
    st = _make_state(tmp_path)
    v_probe_a = _r_row_view(
        header_name="もうすぐ本番ですね",
        header_reward="素敵なお仕事",
        top_row=("friend_top", "PLV 51", "素敵なお仕事"),
        bot_row=("friend_a", "PLV 50", ""),
        ts=1.0,
    )
    rep1 = produce.scout_scene(v_probe_a, state=st, guard=guard)
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["planned_tap"]["label"] == "friend_a"

    # Header switches to R card -> `friend_a` is now selected.
    v_a_selected = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_top", "PLV 51", "素敵なお仕事"),
        bot_row=("friend_a", "PLV 50", ""),
        ts=2.0,
    )
    rep2 = produce.scout_scene(v_a_selected, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "scroll_rental_picker"
    assert st.setup_rental_selected_row is not None

    # Refresh clears pass state but keeps `friend_a` protected.
    rep_ref = produce.scout_scene(v_a_selected, state=st, guard=guard)
    assert rep_ref["recommendation"]["action"] == "refresh_rental_picker"

    # Post-refresh: probes `friend_b`, then tap misses (header STILL `わたしのペースで`).
    v_probe_b = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_top2", "PLV 77", "素敵なお仕事"),
        bot_row=("friend_b", "PLV 50", ""),
        ts=3.0,
    )
    rep_b = produce.scout_scene(v_probe_b, state=st, guard=guard)
    assert rep_b["recommendation"]["action"] == "select_rental_card"
    assert rep_b["planned_tap"]["label"] == "friend_b"

    # Next frame still shows `わたしのペースで` with `friend_b` and `friend_a` both visible:
    # MUST NOT re-tap `friend_a` (confirm-on-re-tap hazard)!
    v_both = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_b", "PLV 50", ""),
        bot_row=("friend_a", "PLV 50", ""),
        ts=4.0,
    )
    rep_after_noop = produce.scout_scene(v_both, state=st, guard=guard)
    assert rep_after_noop["recommendation"]["action"] == "scroll_rental_picker"
    assert st.setup_rental_verified is False

    # When a later tap genuinely changes header to a different non-target card, old entries prune cleanly.
    v_other_probe = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_top3", "PLV 70", "素敵なお仕事"),
        bot_row=("friend_c", "PLV 60", ""),
        ts=5.0,
    )
    assert produce.scout_scene(v_other_probe, state=st, guard=guard)["planned_tap"]["label"] == "friend_c"
    v_other_hdr = _r_row_view(
        header_name="念入りにストレッチ",
        top_row=("friend_top3", "PLV 70", "素敵なお仕事"),
        bot_row=("friend_c", "PLV 60", ""),
        ts=6.0,
    )
    assert produce.scout_scene(v_other_hdr, state=st, guard=guard)["recommendation"]["action"] == "scroll_rental_picker"
    assert len(st.setup_rental_selected_rows) == 1
    assert st.setup_rental_selected_rows[0][2] == "friend_c"

    # 2. Fresh state on `編成中` non-target row -> never probes it, stays fail-closed.
    st_eq = _make_state(tmp_path)
    v_equipped_wrong = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_top", "PLV 52", "素敵なお仕事"),
        bot_row=("friend_a", "PLV 50", ""),
        bot_equipped=True,
        ts=7.0,
    )
    rep_eq = produce.scout_scene(v_equipped_wrong, state=st_eq, guard=guard)
    assert rep_eq["recommendation"]["action"] == "scroll_rental_picker"
    assert st_eq.setup_rental_verified is False
    # Even if `編成中` OCR drops on the next frame, `friend_a` stays guarded for this header.
    v_equipped_ocr_drop = _r_row_view(
        header_name="わたしのペースで",
        top_row=("friend_top", "PLV 52", "素敵なお仕事"),
        bot_row=("friend_a", "PLV 50", ""),
        bot_equipped=False,
        ts=8.0,
    )
    rep_eq2 = produce.scout_scene(v_equipped_ocr_drop, state=st_eq, guard=guard)
    assert rep_eq2["recommendation"]["action"] == "refresh_rental_picker"
    assert st_eq.setup_rental_verified is False

    # Positive check: if the `編成中` card IS our target (`header_matches_target=True`), confirms `決定`!
    st_eq_ok = _make_state(tmp_path)
    v_equipped_target = _r_row_view(
        header_name="長旅おつかれさま！",
        header_reward="夢を叶えるために",
        top_row=("friend_top", "PLV 52", "素敵なお仕事"),
        bot_row=("friend_target", "PLV 80", "夢を叶えるために"),
        bot_equipped=True,
        ts=9.0,
    )
    rep_ok = produce.scout_scene(v_equipped_target, state=st_eq_ok, guard=guard)
    assert rep_ok["recommendation"]["action"] == "confirm_rental"
    assert rep_ok["planned_tap"]["label"] == "決定"
    assert st_eq_ok.setup_rental_verified is True

    # 3. `step2_support` reopen preserves pending-tap identity as defense-in-depth when OCR misses `編成中`.
    st_reopen = _make_state(tmp_path)
    st_reopen.slot20_done["step2_support"] = True
    st_reopen.setup_rental_pending_tap = (("friend_a|plv50", "plv50", "friend_a"), "わたしのペースで|", True)
    v_step2 = View(
        [
            _el("button", "2.サポート選択", 0.0556, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("button", "三 20/20", 0.0333, 0.5083, 0.1759, 0.0292, state="dim"),
            _el("button", "次へ", 0.3222, 0.8094, 0.4093, 0.074, state="primary"),
            _el("icon", "レンタル", 0.8352, 0.5802, 0.1296, 0.1021),
            _el("button", "リセット", 0.5519, 0.7604, 0.163, 0.0312, state="secondary"),
            _el("button", "おまかせ", 0.7444, 0.7604, 0.2148, 0.0312, state="secondary"),
        ],
        10.0,
    )
    rep_reopen = produce.scout_scene(v_step2, state=st_reopen, guard=guard)
    assert rep_reopen["recommendation"]["action"] == "open_rental_picker"
    assert rep_reopen["recommendation"]["reopen"] == 1
    rep_after_reopen = produce.scout_scene(v_equipped_ocr_drop, state=st_reopen, guard=guard)
    assert rep_after_reopen["recommendation"]["action"] == "scroll_rental_picker"
    assert st_reopen.setup_rental_verified is False


def test_wave71g_run30_saved_rental_picker_replay():
    """Wave 71G: Replay Run #30's saved `rental_picker` scenes (steps 28-29, 51-53, 67, 78)
    when present on host and verify zero confirm-on-re-tap on `mengyu` and zero guard violations."""
    evidence_path = Path(
        "/media/gakumas/data/produce/evidence/20261230-030836-初-legend-藤田ことね_ガラクタロード_/events.jsonl"
    )
    if not evidence_path.is_file():
        pytest.skip("Run #30 evidence trace not present on this host")

    target_steps = {28, 29, 51, 52, 53, 67, 78}
    scenes: dict[int, View] = {}
    with evidence_path.open(encoding="utf-8") as fh:
        for line in fh:
            ev = json.loads(line)
            if ev.get("event") == "scene" and ev.get("step") in target_steps:
                scenes[ev["step"]] = View.parse(ev["scene"])
            if len(scenes) == len(target_steps):
                break
    assert target_steps.issubset(scenes)

    target_spec = {
        "id": "s_card-3-0105",
        "name": "私を楽しませろ",
        "rarity": "SSR",
        "type": "da",
        "plan": "ロジック",
        "level": 60,
        "limit_break": 4,
    }
    guard = ProduceGuard()

    # Sequence A: Step 28 -> 29 -> refresh 3 -> Step 51 (たける) -> Step 52 (no-op) -> Step 53 (must NOT re-tap mengyu).
    st = produce.ProduceState(
        run_id="t-run30-replay",
        idol="藤田ことね【ガラクタロード】",
        plan="ロジック",
        dry_run=False,
    )
    st.setup_rental_target = dict(target_spec)
    rep28 = produce.scout_scene(scenes[28], state=st, guard=guard)
    assert rep28["recommendation"]["action"] == "select_rental_card"
    rep29 = produce.scout_scene(scenes[29], state=st, guard=guard)
    assert rep29["recommendation"]["action"] == "scroll_rental_picker"
    produce._clear_rental_pass_state(st)
    st.setup_rental_refreshes = 3
    rep51 = produce.scout_scene(scenes[51], state=st, guard=guard)
    assert rep51["recommendation"]["action"] == "select_rental_card"
    rep52 = produce.scout_scene(scenes[52], state=st, guard=guard)
    assert rep52["recommendation"]["action"] == "scroll_rental_picker"
    rep53 = produce.scout_scene(scenes[53], state=st, guard=guard)
    assert rep53["recommendation"]["action"] != "select_rental_card"
    assert rep53["recommendation"]["action"] == "scroll_rental_picker"
    assert st.setup_rental_verified is False

    # Sequence B: Fresh state on Steps 67 & 78 (`編成中` badge visible) -> must NOT probe `mengyu`.
    for step_num in (67, 78):
        st_fresh = produce.ProduceState(
            run_id=f"t-run30-fresh-{step_num}",
            idol="藤田ことね【ガラクタロード】",
            plan="ロジック",
            dry_run=False,
        )
        st_fresh.setup_rental_target = dict(target_spec)
        rep = produce.scout_scene(scenes[step_num], state=st_fresh, guard=guard)
        assert rep["recommendation"]["action"] == "scroll_rental_picker"
        assert st_fresh.setup_rental_verified is False
        assert guard.check_tap(scenes[step_num], rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_wave71h_rental_picker_passive_gacha_bio_and_name_fail_closed(tmp_path: Path):
    """Wave 71H: Passive `ガチャ`/`ガシャ` in user-generated friend names or scrolled/OCR-clipped
    bios (e.g. `PLV /U` + `ガチャ禁ができそうでできない` from Live Run #30 Step 45) must not trigger
    `[gacha]` scene danger on a verified `rental_picker`, while all real gacha/spend/dialog/button
    and forbidden-tap cases remain strictly fail-closed."""
    from gk.agent.produce_guard import GuardBlocked

    _write_master_supports(tmp_path)
    guard = ProduceGuard()

    # Exact reproduction of Run #30 Step 45: partially scrolled top row where `PLv 70` OCR'd as `PLV /U`.
    v_scrolled_bio = View(
        [
            _el("text", "ボーカル", 0.1963, 0.0198, 0.1315, 0.0271),
            _el("text", "ダンス", 0.4074, 0.0229, 0.0963, 0.0219),
            _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
            _el("text", "体力", 0.8407, 0.0229, 0.0667, 0.0229),
            _el("text", "わたしのペースで", 0.0296, 0.1208, 0.2778, 0.0271),
            _el("button", "スキルカードサポート： ボーカルレッスン/確率小", 0.0204, 0.3198, 0.9593, 0.0458, state="secondary"),
            _el("text", "1/2", 0.4463, 0.4, 0.1074, 0.0312),
            _el("text", "PLV /U", 0.5093, 0.4365, 0.113, 0.0208),
            _el("text", "ガチャ禁ができそうでできない", 0.5111, 0.4562, 0.3981, 0.0208),
            _el("text", "デルーハ", 0.0556, 0.5563, 0.1648, 0.0292),
            _el("button", "フォロー", 0.7778, 0.5479, 0.1852, 0.025, state="primary"),
            _el("text", "サポート重複", 0.1667, 0.5854, 0.187, 0.025),
            _el("text", "PLv63", 0.5056, 0.5844, 0.1167, 0.025),
            _el("text", "よろしくお願いします!", 0.5093, 0.6083, 0.3093, 0.0208),
            _el("text", "鷹プロ", 0.0556, 0.7104, 0.1222, 0.026),
            _el("text", "PLv 71", 0.5074, 0.7385, 0.1167, 0.025),
            _el("text", "よろしくお願いします！", 0.5074, 0.7573, 0.3185, 0.0281),
            _el("text", "プラン適正", 0.7944, 0.7812, 0.1556, 0.025),
            _el("button", "国 編成詳細", 0.0389, 0.8063, 0.2593, 0.0469, state="secondary"),
            _el("button", "キャンセル", 0.1278, 0.875, 0.35, 0.0625, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ],
        45.0,
    )

    assert not guard.classify(v_scrolled_bio).dangerous
    info = produce.inspect_produce_screen(v_scrolled_bio, guard=guard)
    assert info.kind == "setup_wizard"
    assert info.setup_step == "rental_picker"
    for safe_label in ("リスト更新", "フレンドリスト", "決定"):
        assert guard.check_tap(v_scrolled_bio, safe_label, "rental picker action")["decision"] == "allow"

    # Also safe when `ガチャ禁ができそうでできない` is a player name on the left of a friend row.
    v_gacha_name = View(
        [
            _el("text", "ガチャ禁ができそうでできない", e.box[0], e.box[1], e.box[2], e.box[3])
            if e.text == "鷹プロ"
            else e
            for e in v_scrolled_bio.elements
            if e.text != "ガチャ禁ができそうでできない"
        ],
        46.0,
    )
    assert not guard.classify(v_gacha_name).dangerous
    info_name = produce.inspect_produce_screen(v_gacha_name, guard=guard)
    assert info_name.kind == "setup_wizard"
    assert info_name.setup_step == "rental_picker"

    # `_plan_rental_picker` must never emit a forbidden user-generated name as `planned_tap["label"]`.
    st_pick = produce.ProduceState(run_id="t-71h-pick")
    st_pick.run_data_dir = tmp_path
    st_pick.setup_rental_target = {"id": "s_card-3-0093", "name": "長旅おつかれさま！"}
    rep_name = produce.scout_scene(v_gacha_name, state=st_pick, guard=guard)
    assert rep_name["screen"] == "setup_wizard"
    assert rep_name["parsed"]["step"] == "rental_picker"
    assert rep_name["planned_tap"] is not None
    assert "ガチャ" not in rep_name["planned_tap"]["label"]
    assert guard.check_tap(v_gacha_name, rep_name["planned_tap"]["label"], rep_name["planned_tap"]["reason"])["decision"] == "allow"

    # Negative fail-closed tests:
    # 1. Tapping a forbidden label still blocks.
    with pytest.raises(GuardBlocked) as exc_tap:
        guard.check_tap(v_scrolled_bio, "ガチャ禁ができそうでできない", "forbidden label")
    assert exc_tap.value.category == "gacha"

    # 2. Dialog over `rental_picker` still blocks.
    v_dialog = View([*v_scrolled_bio.elements, _el("dialog", "確認", 0.1, 0.3, 0.8, 0.3)], 47.0)
    assert guard.classify(v_dialog).dangerous

    # 3. Real gacha / jewel / purchase screen cues on `rental_picker` still block.
    for cue in ("ガシャを引く", "10連", "提供割合", "有償ジュエル", "購入"):
        v_bad_cue = View([*v_scrolled_bio.elements, _el("text", cue, 0.5, 0.5, 0.25, 0.03)], 48.0)
        assert guard.classify(v_bad_cue).dangerous, f"expected danger for cue {cue!r}"

    # 4. `ガチャ` button (not `text`) still blocks.
    v_gacha_btn = View([*v_scrolled_bio.elements, _el("button", "ガチャ", 0.5, 0.5, 0.2, 0.04, state="primary")], 49.0)
    assert guard.classify(v_gacha_btn).dangerous

    # 5. `ガチャ` text outside the friend list (in top header above `1/2`) still blocks.
    v_header_gacha = View([*v_scrolled_bio.elements, _el("text", "ガチャイベント", 0.2, 0.15, 0.3, 0.03)], 50.0)
    assert guard.classify(v_header_gacha).dangerous

    # 6. Non-gacha danger (`石消費`) in a friend bio still blocks even if `ガチャ` is also present.
    v_non_gacha_bio = View([*v_scrolled_bio.elements, _el("text", "ガチャ石消費", 0.51, 0.63, 0.3, 0.02)], 51.0)
    assert guard.classify(v_non_gacha_bio).dangerous

    # 7. Missing upper header anchors (`header_bottoms` empty) fails closed even with other rental cues.
    v_no_header = View(
        [
            e
            for e in v_scrolled_bio.elements
            if e.text not in ("ボーカル", "ダンス", "ビジュアル", "体力", "1/2")
            and "スキルカードサポート" not in e.text
        ],
        51.5,
    )
    assert guard.classify(v_no_header).dangerous

    # 8. Real gacha screen still blocks.
    v_real_gacha = View(
        [
            _el("text", "プラチナガシャ", 0.2, 0.05, 0.4, 0.04),
            _el("button", "10回引く", 0.5, 0.8, 0.35, 0.06, state="primary"),
            _el("text", "提供割合", 0.1, 0.8, 0.2, 0.03),
        ],
        52.0,
    )
    assert guard.classify(v_real_gacha).dangerous


def test_wave71h_run30_paused5_and_step45_replay(tmp_path: Path):
    """Wave 71H: Replay `/tmp/run30_kotone_paused5_scene.json` (and Run #30 Step 45 evidence when
    present) and verify fresh `produce-play` starting directly on `rental_picker` cleanly continues
    searching for `s_card-3-0105` (`私を楽しませろ`) without aborting."""
    paused5_path = Path("/tmp/run30_kotone_paused5_scene.json")
    if not paused5_path.is_file():
        pytest.skip("/tmp/run30_kotone_paused5_scene.json not present on this host")

    raw = json.loads(paused5_path.read_text(encoding="utf-8"))
    v_paused5 = View.parse(raw["payload"])
    guard = ProduceGuard()
    assert not guard.classify(v_paused5).dangerous
    info5 = produce.inspect_produce_screen(v_paused5, guard=guard)
    assert info5.kind == "setup_wizard"
    assert info5.setup_step == "rental_picker"
    for safe_label in ("リスト更新", "フレンドリスト", "決定"):
        assert guard.check_tap(v_paused5, safe_label, "paused5 check")["decision"] == "allow"

    # Fresh ProduceState (no resume_campaign) starting directly on `rental_picker` continues cleanly.
    st_fresh = produce.ProduceState(
        run_id="t-71h-paused5-fresh",
        idol="藤田ことね【ガラクタロード】",
        plan="ロジック",
        dry_run=False,
    )
    st_fresh.run_data_dir = tmp_path
    st_fresh.setup_rental_target = {"id": "s_card-3-0105", "name": "私を楽しませろ"}
    rep_fresh = produce.scout_scene(v_paused5, state=st_fresh, guard=guard)
    assert rep_fresh["screen"] == "setup_wizard"
    assert rep_fresh["parsed"]["step"] == "rental_picker"
    assert rep_fresh["recommendation"]["action"] in ("scroll_rental_picker", "refresh_rental_picker", "select_rental_card")
    assert rep_fresh["planned_tap"] is not None
    assert guard.check_tap(v_paused5, rep_fresh["planned_tap"]["label"], rep_fresh["planned_tap"]["reason"])["decision"] == "allow"

    # Also replay exact Step 45 evidence frame from Run #30 if present.
    step45_path = Path(
        "/media/gakumas/data/produce/evidence/20261230-032423-初-legend-藤田ことね_ガラクタロード_/events.jsonl"
    )
    if step45_path.is_file():
        v_step45 = None
        with step45_path.open(encoding="utf-8") as fh:
            for line in fh:
                if "ガチャ禁ができそうでできない" in line:
                    ev = json.loads(line)
                    if ev.get("event") == "scene":
                        v_step45 = View.parse(ev["scene"])
                        break
        assert v_step45 is not None
        assert not guard.classify(v_step45).dangerous
        info45 = produce.inspect_produce_screen(v_step45, guard=guard)
        assert info45.kind == "setup_wizard"
        assert info45.setup_step == "rental_picker"
        rep45 = produce.scout_scene(v_step45, state=st_fresh, guard=guard)
        assert rep45["screen"] == "setup_wizard"
        assert rep45["recommendation"]["action"] in ("scroll_rental_picker", "refresh_rental_picker", "select_rental_card")
        assert guard.check_tap(v_step45, rep45["planned_tap"]["label"], rep45["planned_tap"]["reason"])["decision"] == "allow"


def test_wave71i_sort_filter_modal_cancels_and_fresh_entry_recovers(tmp_path: Path, monkeypatch):
    """Wave 71I (Run #30 `/tmp/run30_kotone_paused7_scene.json`): unexpected `ソート・フィルタ`
    dialog is dismissed with `キャンセル` (`allow_cancel=True`) instead of `決定`, fresh
    `produce_play` (no `resume_campaign`) starting directly on `dialog 「ソート・フィルタ」`
    dismisses it and proceeds to `rental_picker`, and `ProduceGuard` + fail-closed entry checks
    remain intact."""
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    paused7_path = Path("/tmp/run30_kotone_paused7_scene.json")
    if paused7_path.is_file():
        v_sort = View.parse(json.loads(paused7_path.read_text(encoding="utf-8"))["payload"])
    else:
        v_sort = View(
            [
                _el("dialog", "ソート・フィルタ", 0.037, 0.2604, 0.9259, 0.6458),
                _el("button", "ソート・フィルタ", 0.037, 0.2604, 0.7667, 0.05, state="dim"),
                _el("text", "表示順", 0.063, 0.3375, 0.1574, 0.0375),
                _el("button", ")LV", 0.0741, 0.3854, 0.4148, 0.0458, state="secondary"),
                _el("button", "フィルタ", 0.0759, 0.776, 0.85, 0.0573, state="secondary"),
                _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
                _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ],
            1798602497.0,
        )

    guard = ProduceGuard()
    st = _make_state(tmp_path)

    # 1. `scout_scene()` plans `キャンセル` (NOT `決定`) with `allow_cancel=True`, passing guard.
    rep = produce.scout_scene(v_sort, state=st, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"] == {"action": "dismiss_setup_modal", "modal": "ソート・フィルタ", "capability": {"kind": "cancel"}}
    planned = rep["planned_tap"]
    assert planned is not None
    assert "キャンセル" in planned["label"]
    assert "決定" not in planned["label"]
    assert planned.get("allow_cancel") is True
    assert guard.check_tap(v_sort, planned["label"], planned["reason"], allow_cancel=True)["decision"] == "allow"

    # 2. Negative fail-closed: `決定` on `ソート・フィルタ` STILL blocks as `unexpected_popup`.
    with pytest.raises(GuardBlocked) as exc_confirm:
        guard.check_tap(v_sort, "決定", "confirm setup modal (confirm_dialog)")
    assert exc_confirm.value.category == "unexpected_popup"

    # 3. Negative fail-closed: real spend/jewel/destructive dialog STILL blocks.
    v_jewel = View(
        [
            _el("dialog", "ソート・フィルタ", 0.037, 0.2604, 0.9259, 0.6458),
            _el("text", "ジュエルを100消費して解放しますか？", 0.1, 0.45, 0.8, 0.05),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ],
        1798602498.0,
    )
    assert guard.classify(v_jewel).dangerous
    with pytest.raises(GuardBlocked):
        guard.check_tap(v_jewel, "決定", "confirm jewel dialog")

    # 4. Fresh `produce_play` (no `resume_campaign`, with `idol` arg + prior run file so
    #    `verify_entry=True`) starting directly on `dialog 「ソート・フィルタ」` dismisses it
    #    via `×キャンセル` and proceeds to `rental_picker`.
    _write_master_supports(tmp_path)
    (tmp_path / "produce" / "runs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "produce" / "runs" / "prior.json").write_text("{}", encoding="utf-8")

    paused6_path = Path("/tmp/run30_kotone_paused6_scene.json")
    if paused6_path.is_file():
        v_rental = View.parse(json.loads(paused6_path.read_text(encoding="utf-8"))["payload"])
        v_rental = View(v_rental.elements, v_sort.ts + 2.0, v_rental.size)
    else:
        v_rental = _make_rental_picker_scene(
            header_name="王子様のひと呼吸",
            rows=[("瀬波", "PLv60", 0.46), ("レイ", "PLv63", 0.61)],
            ts=v_sort.ts + 2.0,
        )

    class _FakePlayRun:
        def __init__(self, screens: list[View], args: dict[str, str]):
            self._screens = list(screens)
            self._idx = 0
            self.args = dict(args)
            self.data_dir = tmp_path
            self.taps: list[tuple[str, tuple[float, float]]] = []
            self.drags: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
            self.steps: list[tuple[str, str]] = []
            self.tapped_at = 0.0

        async def scene(self, pred=None, what="", *, timeout=20.0):
            while self._idx < len(self._screens):
                v = self._screens[self._idx]
                self._idx += 1
                if pred is None or pred(v):
                    return v
            return self._screens[-1]

        async def tap(self, el: El, reason: str = "", *, point=None, **_kw):
            pt = tuple(point) if point is not None else el.centre
            self.taps.append((el.text, pt))
            self.tapped_at = self._screens[min(self._idx, len(self._screens) - 1)].ts - 0.1

        async def drag(self, start, end, reason: str = "", *, label: str = "", **_kw):
            self.drags.append((label or reason, tuple(start), tuple(end)))
            self.tapped_at = self._screens[min(self._idx, len(self._screens) - 1)].ts - 0.1

        async def step(self, msg: str, kind: str = "info"):
            self.steps.append((kind, msg))

        async def emit(self, *_a, **_kw):
            pass

        async def sleep(self, *_a, **_kw):
            pass

    run_ok = _FakePlayRun(
        [v_sort, v_rental],
        args={"dry_run": "0", "max_steps": "2", "idol": "藤田ことね【ガラクタロード】"},
    )
    summary = asyncio.run(produce.produce_play(run_ok))
    assert "ambiguous entry" not in summary
    assert "guard_blocked" not in summary.lower()
    assert len(run_ok.taps) >= 1
    assert "キャンセル" in run_ok.taps[0][0]
    assert "決定" not in run_ok.taps[0][0]
    saved_runs = sorted(
        p for p in (tmp_path / "produce" / "runs").glob("*.json") if p.name != "prior.json"
    )
    assert len(saved_runs) == 1
    saved = json.loads(saved_runs[0].read_text(encoding="utf-8"))
    assert len(saved["history"]) >= 2
    assert saved["history"][0]["screen"] == "setup_modal"
    assert saved["history"][0]["recommendation"] == {
        "action": "dismiss_setup_modal",
        "modal": "ソート・フィルタ",
        "capability": {"kind": "cancel"},
    }
    assert saved["history"][1]["screen"] == "setup_wizard"
    assert saved["history"][1]["recommendation"]["step"] == "rental_picker"

    # 5. Negative fail-closed: an unknown non-sort-filter `setup_modal` on fresh entry STILL stops.
    v_other_modal = View(
        [
            _el("dialog", "不明な確認", 0.05, 0.30, 0.90, 0.45),
            _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
            _el("button", "決定", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ],
        1798602505.0,
    )
    run_other = _FakePlayRun(
        [v_other_modal],
        args={"dry_run": "0", "max_steps": "2", "idol": "藤田ことね【ガラクタロード】"},
    )
    other_summary = asyncio.run(produce.produce_play(run_other))
    assert "ambiguous entry" in other_summary
    assert run_other.taps == []


def test_wave71i_run30_paused6_split_lv_funnel_refresh_point():
    """Wave 71I root-cause fix: when OCR splits `[funnel] Lv` into abutting `Y` + `LV` buttons
    (as in Run #30 `/tmp/run30_kotone_paused6_scene.json`), `_rental_refresh_point()` must merge
    the abutting funnel icon into `Lv` and aim at the real circular-arrows `[↻]` refresh pill
    (`x in [0.4963, 0.6056]`), never tapping the `Y` funnel icon (`x=0.6694`) that opens
    `ソート・フィルタ`."""
    guard = ProduceGuard()
    v_synth = View(
        [
            _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2593, 0.0458, state="secondary"),
            _el("button", "Y", 0.6296, 0.8208, 0.0796, 0.0333, state="dim"),
            _el("button", "LV", 0.7093, 0.8208, 0.1204, 0.0333, state="dim"),
            _el("button", "キャンセル", 0.1296, 0.876, 0.3481, 0.0604, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ],
        10.0,
    )
    views = [("synthetic", v_synth)]
    paused6_path = Path("/tmp/run30_kotone_paused6_scene.json")
    if paused6_path.is_file():
        views.append(("paused6", View.parse(json.loads(paused6_path.read_text(encoding="utf-8"))["payload"])))

    for name, v in views:
        pt = produce._rental_refresh_point(v)
        assert pt is not None, f"{name}: missing refresh point"
        rx, ry = pt
        assert 0.4963 <= rx <= 0.6056, f"{name}: rx={rx} outside [↻] refresh pill (hit funnel?)"
        assert 0.8208 <= ry <= 0.8531, f"{name}: ry={ry} outside [↻] refresh pill"
        assert guard.check_tap(v, "リスト更新", "refresh rental_picker friend list")["decision"] == "allow"


def _wave76d_view(step: int, *, paused: bool = False) -> View:
    """Rebuild the incident's row exclusions and OCR boxes without any host files."""
    v = _add_lv_toolbar(_rental_view(
        header_name="別のサポート", header_reward="別の報酬",
        rows=[(f"friend{step}-{i}", f"PLv {level}", "", "別の報酬")
              for i, level in enumerate({14: (59, 71), 16: (84, 77), 17: (90, 61),
                                         19: (63, 86), 20: (90, 90)}.get(step, (70, 80)))],
        ts=float(step),
    ))
    v.elements = [e for e in v.elements if "適正" not in e.text]
    if step == 20:
        label = _el("text", "ラ適正" if paused else "プラン適正", 0.787, 0.7812, 0.163, 0.025)
        badge = "プラン不一致" if paused else "プラン不ー致"
    else:
        label = _el("text", "プラン適正", 0.7981, 0.7823, 0.15, 0.0219)
        badge = "サポート重複"
    # In both states the OCR button contains the same checkmark.
    v.elements.extend([_el("button", "✔", 0.737, 0.7771, 0.2241, 0.0323, state="secondary"), label])
    levels = [e for e in v.elements if e.text.startswith("PLv")]
    for plv in levels[:{14: 1, 19: 2, 20: 2}.get(step, 0)]:
        v.elements.append(_el("text", badge, 0.16, plv.y0, 0.19, plv.h))
    return v


def _wave76d_replay(v, st, fill, *, scale=1):
    """Paint only the checkbox at its detected pill, then use the real live planner."""
    import numpy as np

    class Replay:
        service = None

        async def frame(self):
            h, w = 960 * scale, 540 * scale
            frame = np.full((h, w, 3), 255, dtype=np.uint8)
            pill = next(e for e in v.elements if e.text == "✔")
            side = round(pill.h * h * 0.65)
            left, top = round(pill.x0 * w + side / 2), round(pill.cy * h - side / 2)
            frame[top:top + side, left:left + side] = fill
            return frame

    guard = ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(Replay(), v, st, 0, guard))
    assert rep["parsed"]["step"] == "rental_picker"
    if tap := rep["planned_tap"]:
        assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"
    return rep


def test_wave76d_checked_duplicate_viewport_continues_then_refreshes(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    _write_master_supports(tmp_path)
    st = _make_state(tmp_path)
    orange = (0, 120, 255)
    # Steps 15 and 18 have recorded drags but no scene. Model distinct intervening pages.
    for step in range(14, 20):
        v = _wave76d_view(step)
        rep = _wave76d_replay(v, st, orange)
        assert rep["recommendation"]["action"] == "scroll_rental_picker"
        assert rep["recommendation"]["scroll"] == step - 13
    assert rep["parsed"]["candidates"] == []
    assert not st.setup_rental_filter_toggled
    assert st.setup_rental_last_viewport
    repeated = _wave76d_replay(v, st, orange)
    assert repeated["recommendation"]["action"] == "refresh_rental_picker"
    assert repeated["planned_tap"]["point"] == list(produce._rental_refresh_point(v))
    assert st.setup_rental_refreshes == 1 and st.setup_rental_scrolls == 0
    assert not st.setup_rental_verified

    # With the budget spent, neither the active preselection nor an excluded row is legal.
    st.setup_rental_refreshes = produce.RENTAL_PICKER_MAX_REFRESHES
    st.setup_rental_scrolls = produce.RENTAL_PICKER_MAX_SCROLLS
    for fallback, expected in [(False, "stop_rental_target_not_found"), (True, "stop_no_rental_card")]:
        st.setup_rental_allow_fallback = fallback
        st.setup_rental_picked = True
        result = produce.scout_scene(v, st)
        assert result["recommendation"]["action"] == expected
        assert result["planned_tap"] is None


@pytest.mark.parametrize("paused", [False, True], ids=["step20", "live_paused2"])
def test_wave76d_recover_gray_filter_once(tmp_path, monkeypatch, paused):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    _write_master_supports(tmp_path)
    v = _wave76d_view(20, paused=paused)
    saved = _make_state(tmp_path).to_dict()
    saved["setup_rental_filter_toggled"] = True  # old step 19 tapped the filter OFF
    st = produce.ProduceState.from_dict(saved)
    st.run_data_dir = tmp_path
    st.setup_rental_scrolls = 5
    st.setup_rental_refreshes = 2
    gray = (202, 202, 202)
    rep = _wave76d_replay(v, st, gray, scale=2)
    assert rep["recommendation"]["action"] == "filter_rental_plan"
    label = next(e for e in v.elements if "適正" in e.text)
    assert rep["planned_tap"]["point"] == list(label.centre)
    assert rep["planned_tap"]["label"] == label.text
    assert st.setup_rental_scrolls == 0 and st.setup_rental_refreshes == 2
    assert _wave76d_replay(v, st, gray)["recommendation"]["action"] == "scroll_rental_picker"
    assert _wave76d_replay(v, st, gray)["recommendation"]["action"] == "refresh_rental_picker"

    # Even contradictory mismatch OCR cannot override an orange or unreadable checkbox.
    for fill in [(0, 120, 255), (255, 255, 255)]:
        assert _wave76d_replay(v, _make_state(tmp_path), fill)["recommendation"]["action"] == "scroll_rental_picker"
    v.elements.append(label)
    assert _wave76d_replay(v, _make_state(tmp_path), gray)["recommendation"]["action"] == "scroll_rental_picker"


def test_wave76d_no_readable_friend_rows_cannot_start_a_search(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    _write_master_supports(tmp_path)
    v = _add_lv_toolbar(_rental_view(header_name="別のサポート", header_reward="別の報酬", rows=[]))
    v.elements.append(_el("button", "フォロー", 0.7778, 0.4542, 0.1759, 0.025, state="primary"))
    rep = produce.scout_scene(v, _make_state(tmp_path))
    assert rep["parsed"]["step"] == "rental_picker"
    assert rep["recommendation"]["action"] == "stop_no_rental_card"
    assert rep["planned_tap"] is None


def test_account_guard_rebinds_rental_layout_and_rejects_follow():
    from gk.agent import account_guard

    view = _rental_view(header_name="サポート", header_reward="特典",
                        rows=[("候補A", "PLv 80", "", ""), ("候補B", "PLv 81", "", "")])
    swipe = produce._rental_list_swipe(view)
    start, end = swipe
    drag = El("text", (0, 0, 0, 0), "フレンドリスト")
    friend = next(e for e in view.elements if e.text == "候補B")
    follow = next(e for e in view.elements if e.text == "フォロー")
    plan = produce._find_rental_plan_filter_el(view)

    def allowed(el, point=None, drag_to=None):
        return account_guard.authorize(view, el, point or el.centre, drag_to,
                                       {"kind": "navigate_setup"}, "setup")["allowed"]

    assert allowed(drag, start, end) and allowed(drag, end, start)
    assert allowed(friend) and allowed(plan)
    assert not allowed(follow) and not allowed(friend, follow.centre)
    assert not allowed(drag, start, follow.centre) and not allowed(drag, start)
    view.elements.append(El("button", (start[0] - 0.05, (start[1] + end[1]) / 2, 0.1, 0.03),
                            "フォローする", "primary"))
    assert not allowed(drag, start, end)
    view.elements.pop()
    view.elements.append(El("dialog", (0.1, 0.5, 0.8, 0.4), "確認"))
    assert not allowed(drag, start, end) and not allowed(friend) and not allowed(plan)
