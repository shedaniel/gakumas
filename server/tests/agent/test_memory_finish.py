"""Wave 20A unit tests for plan/idol-aware simulated E[Eval] memory evaluation in `memory_finish.py`."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import actions, memory_finish
from gk.agent.scene import El, View
from gk.exam import produce_master


def _el(
    kind: str,
    text: str,
    x: float = 0.1,
    y: float = 0.1,
    w: float = 0.3,
    h: float = 0.05,
    state: str = "",
) -> El:
    return El(kind=kind, box=(x, y, w, h), text=text, state=state)


def _view(*els: El, ts: float = 100.0) -> View:
    return View(list(els), ts=ts)


def _make_profile(
    card: str,
    *,
    phase: str = "start",
    init_p_points: int = 0,
    param_bonuses: list[tuple[str, float]] | None = None,
    sp_lesson_rates: list[tuple[str, float]] | None = None,
    init_stats: list[tuple[str, int]] | None = None,
    abilities: list[str] | None = None,
    stage_cards: list[dict] | None = None,
) -> dict:
    return {
        "produce_card": card,
        "produce_card_rarity": "SSR" if card and "基本" not in card else "N",
        "produce_card_upgraded": card.endswith("+"),
        "phase": phase,
        "abilities": list(abilities or ()),
        "init_p_points": init_p_points,
        "param_bonuses": list(param_bonuses or ()),
        "sp_lesson_rates": list(sp_lesson_rates or ()),
        "init_stats": list(init_stats or ()),
        "triggers": [],
        "hp_bonuses": 0,
        "max_stamina_bonus": 0,
        "hp_recovery_bonus": 0,
        "stage": {
            "cards": list(stage_cards or ()),
            "power": None,
            "stats": {},
        },
    }


def test_plan_aware_scoring_sense_vs_logic_vs_anomaly():
    sense_prof = _make_profile("魅惑のパフォーマンス+")
    logic_prof = _make_profile("あふれる思い出+")
    anomaly_prof = _make_profile("総合芸術+")

    # Under Sense, Sense card is in-plan and beats off-plan Logic card.
    res_sense = memory_finish.compare_memories(
        logic_prof, sense_prof, plan="センス", deals=16
    )
    assert res_sense["plan"] == "センス"
    assert res_sense["pick"] == "after"
    assert res_sense["produce_detail_b"]["card_in_plan"] is True
    assert res_sense["produce_detail_a"]["card_in_plan"] is False
    assert res_sense["produce_diff"] > 0.0

    # Under Logic, Logic card is in-plan and beats off-plan Sense card.
    res_logic = memory_finish.compare_memories(
        sense_prof, logic_prof, plan="ロジック", deals=16
    )
    assert res_logic["plan"] == "ロジック"
    assert res_logic["pick"] == "after"
    assert res_logic["produce_detail_b"]["card_in_plan"] is True
    assert res_logic["produce_detail_a"]["card_in_plan"] is False
    assert res_logic["produce_diff"] > 0.0

    # Under Anomaly, Anomaly card is in-plan and beats off-plan Sense card.
    res_anomaly = memory_finish.compare_memories(
        sense_prof, anomaly_prof, plan="アノマリー", deals=16
    )
    assert res_anomaly["plan"] == "アノマリー"
    assert res_anomaly["pick"] == "after"
    assert res_anomaly["produce_detail_b"]["card_in_plan"] is True
    assert res_anomaly["produce_detail_a"]["card_in_plan"] is False
    assert res_anomaly["produce_diff"] > 0.0


def test_in_plan_strong_card_beats_basic_card_across_all_plans():
    basic = _make_profile("アピールの基本")
    for plan, strong_card in (
        ("センス", "魅惑のパフォーマンス+"),
        ("ロジック", "あふれる思い出+"),
        ("アノマリー", "総合芸術+"),
    ):
        strong = _make_profile(strong_card)
        res = memory_finish.compare_memories(basic, strong, plan=plan, deals=16)
        assert res["pick"] == "after", f"{strong_card} should beat basic under {plan}: {res}"
        assert res["produce_detail_b"]["exam_eval"] > res["produce_detail_a"]["exam_eval"]
        assert res["produce_score_b"] > res["produce_score_a"]


def test_plan_gated_abilities_only_apply_to_matching_plan():
    base = _make_profile("アピールの基本")
    logic_only = _make_profile(
        "アピールの基本",
        abilities=["【ロジック専用】ボーカルSPレッスン開始時、70%の確率で好印象+3"],
    )

    res_logic = memory_finish.compare_memories(base, logic_only, plan="ロジック", deals=8)
    assert res_logic["produce_detail_b"]["resource_eval"] > res_logic["produce_detail_a"]["resource_eval"]
    assert res_logic["pick"] == "after"

    res_sense = memory_finish.compare_memories(base, logic_only, plan="センス", deals=8)
    assert res_sense["produce_detail_b"]["resource_eval"] == pytest.approx(
        res_sense["produce_detail_a"]["resource_eval"]
    )
    assert res_sense["within_noise_band"] is True


def test_idol_aware_stat_planner_prefers_idol_biased_stat_bonus():
    if produce_master._rust_master(None) is None:
        pytest.skip("produce_hajime_legend.json not present in GK_DATA")

    vo_bonus = _make_profile(
        "アピールの基本",
        param_bonuses=[("ボーカル", 2.8)],
    )
    vi_bonus = _make_profile(
        "アピールの基本",
        param_bonuses=[("ビジュアル", 2.8)],
    )

    # Visual-biased idol (花海咲季【Fighting My Way】 -> Vi primary: vi=1.29, vo=0.75).
    res_vi_idol = memory_finish.compare_memories(
        vo_bonus, vi_bonus, idol="花海咲季【Fighting My Way】", deals=8
    )
    assert res_vi_idol["produce_detail_b"]["stat_eval"] > res_vi_idol["produce_detail_a"]["stat_eval"]
    assert res_vi_idol["pick"] == "after"
    assert res_vi_idol["decided_by"] == "produce_ev"

    # Vocal-biased idol (月村手毬【Luna say maybe】 -> Vo primary: vo=1.35, vi=0.75).
    res_vo_idol = memory_finish.compare_memories(
        vo_bonus, vi_bonus, idol="月村手毬【Luna say maybe】", deals=8
    )
    assert res_vo_idol["produce_detail_a"]["stat_eval"] > res_vo_idol["produce_detail_b"]["stat_eval"]
    assert res_vo_idol["pick"] == "before"
    assert res_vo_idol["decided_by"] == "produce_ev"


def test_noise_band_tiebreaker_defers_to_stage_and_clear_lead_overrides_stage():
    weak_stage = [
        {"name": "アピールの基本", "rarity": "N", "upgraded": False, "customized": False, "is_basic_or_trouble": True}
    ]
    strong_stage = [
        {"name": "魅惑のパフォーマンス+", "rarity": "SSR", "upgraded": True, "customized": True, "is_basic_or_trouble": False},
        {"name": "天真爛漫+", "rarity": "SSR", "upgraded": True, "customized": False, "is_basic_or_trouble": False},
    ]

    # 1. Identical produce profiles -> delta=0, paired_se=0, within noise band -> stage tiebreaker decides.
    a_tie = _make_profile("鳴り止まない拍手", param_bonuses=[("ビジュアル", 2.1)], stage_cards=weak_stage)
    b_tie = _make_profile("鳴り止まない拍手", param_bonuses=[("ビジュアル", 2.1)], stage_cards=strong_stage)
    res_tie = memory_finish.compare_memories(a_tie, b_tie, plan="センス", deals=12)
    assert res_tie["produce_diff"] == 0.0
    assert res_tie["paired_se"] == 0.0
    assert res_tie["within_noise_band"] is True
    assert res_tie["decided_by"] == "stage_tiebreaker"
    assert res_tie["pick"] == "after"

    # 2. Clear Produce E[Eval] lead overrides stronger ステージ cards.
    a_strong_prod = _make_profile(
        "魅惑のパフォーマンス+",
        init_p_points=40,
        param_bonuses=[("ビジュアル", 2.8)],
        stage_cards=weak_stage,
    )
    b_weak_prod = _make_profile(
        "アピールの基本",
        param_bonuses=[("ボーカル", 1.4)],
        stage_cards=strong_stage,
    )
    res_clear = memory_finish.compare_memories(a_strong_prod, b_weak_prod, plan="センス", deals=16)
    assert res_clear["within_noise_band"] is False
    assert res_clear["decided_by"] == "produce_ev"
    assert res_clear["pick"] == "before"
    assert -res_clear["produce_diff"] > res_clear["tie_band"]


def test_memory_target_config_filters_owned_produce_cards_only(tmp_path):
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)))
    assert memory_finish._memory_target_bonuses(run) == {}
    targets = tmp_path / "produce" / "memory_targets.json"
    inventory = tmp_path / "inventory" / "memories.json"
    targets.parent.mkdir()
    inventory.parent.mkdir()
    targets.write_text(json.dumps({"星屑センセーション+": 993, "脚光+": 874}))
    assert memory_finish._memory_target_bonuses(run) == {}
    inventory.write_text(json.dumps({"memories": [
        {"cards": [{"name": "脚光+", "produce": True}]},
        {"cards": [{"name": "星屑センセーション+"}, {"name": "星屑センセーション", "produce": True}]},
    ]}))
    assert memory_finish._memory_target_bonuses(run) == {"星屑センセーション+": 993}
    targets.write_text(json.dumps({"脚光+": -1}))
    assert memory_finish._memory_target_bonuses(run) == {}


def test_memory_targets_exact_bonus_both_sides_and_no_target_parity():
    base = _make_profile("星屑センセーション", init_p_points=20)
    up = _make_profile("星屑センセーション+")
    opts = dict(plan="ロジック", deals=8)
    plain = memory_finish.compare_memories(base, up, **opts)
    assert plain["pick"] == "before"
    assert plain == memory_finish.compare_memories(base, up, target_bonuses={}, **opts)
    targets = {"星屑センセーション+": 993}
    for a, b, expected, side in [(base, up, "after", "b"), (up, base, "before", "a")]:
        scored = memory_finish.compare_memories(a, b, target_bonuses=targets, **opts)
        assert scored["pick"] == expected
        assert scored[f"produce_detail_{side}"]["target_bonus"] == 993
        assert abs(scored["produce_diff"]) == pytest.approx(plain["produce_diff"] + 993)
        assert scored["paired_se"] == plain["paired_se"]
    off_plan = memory_finish.compare_memories(base, up, plan="センス", deals=8, target_bonuses=targets)
    assert "target_bonus" not in off_plan["produce_detail_b"]


def test_score_memory_produce_returns_eval_scale_and_breakdown():
    prof = _make_profile("魅惑のパフォーマンス+", init_p_points=30, param_bonuses=[("ビジュアル", 2.5)])
    score, detail = memory_finish.score_memory_produce(prof, plan="センス", deals=12)
    assert score > 5000.0
    assert detail["total"] == score
    assert detail["plan"] == "センス"
    assert detail["card_in_plan"] is True
    assert detail["card_resolved"] is True
    assert detail["stat_eval"] > 0.0
    assert detail["resource_eval"] > 0.0


def test_safety_guards_remain_fail_closed(monkeypatch):
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    # Jewel / real-money / destructive modals stay hard-blocked.
    for bad_text in (
        "無償ジュエル50個を消費して再生成しますか？",
        "¥480",
        "メモリー変換を実行しますか？",
        "再生成前のメモリーは破棄されます",
    ):
        modal = _view(
            _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
            _el("text", bad_text, 0.10, 0.50, 0.80, 0.04),
            _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
            _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        )
        allowed, _, _ = memory_finish.assess_reroll_confirm_safety(modal)
        assert allowed is False

    # Unexpected modal in run_auto_memory cancels and fails closed.
    class _Run:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = {}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point, why))

    unexpected = _view(
        _el("dialog", "確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "消費: 100", 0.10, 0.50, 0.40, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "OK", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=100.0,
    )
    run = _Run([unexpected])
    with pytest.raises(actions.Failed, match="unexpected modal"):
        asyncio.run(memory_finish.run_auto_memory(run, mode="reroll"))
    assert [lbl for lbl, _, _ in run.taps] == ["キャンセル"]


def test_seq933_memory_a_detail_with_card_cost_and_ocr_variants(monkeypatch):
    """Regression test for live seq=933 (20261221-221210): Memory A detail with `やる気消費4`,
    `kind='icon'` 再生成, and OCR variants (`メモリー変换`, `SPI .日日 メモリーー覧`)."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    seq933 = _view(
        _el("button", "メモリー変换", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "中間試験/1次オーディション後に獲得", 0.4204, 0.526, 0.5167, 0.025, state="primary"),
        _el("button", "ロジックのみ", 0.3333, 0.5969, 0.2259, 0.026, state="dim"),
        _el("button", "初期Pポイント+40", 0.0963, 0.7969, 0.8185, 0.0677, state="secondary"),
        _el("icon", "再生成", 0.1167, 0.826, 0.1222, 0.0927),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("button", "SPI .日日 メモリーー覧", 0.6019, 0.8719, 0.3204, 0.0521, state="primary"),
        _el("text", "白線", 0.1648, 0.3823, 0.0796, 0.024),
        _el("text", "プロデース履歴", 0.7222, 0.3906, 0.2352, 0.024),
        _el("text", "葛城リーリヤ", 0.163, 0.4031, 0.287, 0.0312),
        _el("text", "獲得可能スキルカード", 0.0574, 0.5208, 0.3407, 0.026),
        _el("text", "輝くキ三へ+", 0.2722, 0.5531, 0.2352, 0.0302),
        _el("text", "やる気消費4", 0.3352, 0.6323, 0.2074, 0.0271),
        _el("text", "スキルカード使用数追加+1", 0.3463, 0.6625, 0.4796, 0.0208),
        _el("text", "以降、スキルカード使用時、", 0.3093, 0.6917, 0.4537, 0.0208),
        _el("text", "好印象", 0.8389, 0.6896, 0.1148, 0.026),
        _el("text", "の50％分パラメータ上昇", 0.2759, 0.7177, 0.3833, 0.025),
        _el("text", "重複不可レッスン中1回", 0.2778, 0.7469, 0.3704, 0.024),
        _el("text", "アビリティ", 0.0574, 0.7635, 0.1741, 0.0281),
        _el("text", "あと1回可能", 0.0278, 0.8583, 0.1815, 0.025),
        _el("text", "ボーカルレッスン開始時、40％の確率で", 0.2241, 0.9521, 0.6204, 0.026),
        _el("text", "元気+2", 0.2537, 0.9812, 0.1593, 0.0177),
        ts=1797891403.0408576,
    )

    assert memory_finish.is_generated_memory_detail(seq933) is True
    assert memory_finish._has_unverified_modal_cues(seq933) is False
    reroll_btn = memory_finish._find_reroll_button(seq933)
    assert reroll_btn is not None
    assert reroll_btn.kind == "icon"
    assert reroll_btn.text == "再生成"
    assert memory_finish._reroll_remaining_count(seq933) == 1

    # OCR footer noise (`SPI .日日 メモリーー覧`) must not leak into extracted abilities.
    prof = memory_finish.extract_memory_profile({"main": seq933}, plan="ロジック")
    assert all("メモリー" not in line for line in prof["abilities"])

    # Genuine unexpected modal without `v.dialog` (e.g. generic `消費: 100` + `OK`) still aborts fail-closed.
    dialogless_spend_modal = _view(
        _el("text", "アイテムを消費して実行します", 0.10, 0.50, 0.80, 0.04),
        _el("button", "OK", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=200.0,
    )
    assert memory_finish.is_generated_memory_detail(dialogless_spend_modal) is False
    assert memory_finish._has_unverified_modal_cues(dialogless_spend_modal) is True

    # OCR variant `メモリー変换` on a real confirmation modal remains hard-blocked.
    ocr_convert_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "メモリー変换を実行しますか？", 0.10, 0.50, 0.80, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
    )
    allowed, _, _ = memory_finish.assess_reroll_confirm_safety(ocr_convert_modal)
    assert allowed is False

    # Replaying seq=933 through run_auto_memory(mode="reroll") taps 再生成 (not aborting on unexpected modal).
    class _Seq933Run:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = {"plan": "ロジック", "idol": "葛城リーリヤ【白線】"}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point, why))

    stage_tab_view = _view(
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="primary"),
        ts=1797891404.0,
    )
    seq933_after_stage = _view(*seq933.elements, ts=1797891405.0)
    jewel_modal = _view(
        _el("dialog", "メモリー再生成確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "無償ジュエル50個を消費して再生成しますか？", 0.10, 0.50, 0.80, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=1797891406.0,
    )
    home_view = _view(
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=1797891408.0,
    )
    run = _Seq933Run([seq933, stage_tab_view, seq933_after_stage, jewel_modal, seq933_after_stage, home_view])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="reroll"))
    assert res["rerolled"] is False
    assert [lbl for lbl, _, _ in run.taps] == ["ステージ", "プロデュース", "再生成", "キャンセル", "次へ"]


def test_post_memory_summary_never_taps_top_header_kanryou_and_prefers_button(monkeypatch):
    """Regression test for live loop on `プロデュース 完了`: top-right header `text '完了'`
    at y=0.0469 must never be tapped, and `kind == 'button'` must beat plain `text`."""
    summary_header_only = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "PLv", 0.5352, 0.0844, 0.0722, 0.025),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("text", "獲得アイテム", 0.5370, 0.4104, 0.2389, 0.0281),
        _el("button", "プロデュース履歴", 0.7037, 0.8896, 0.25, 0.0312, state="secondary"),
        ts=100.0,
    )
    assert (
        memory_finish._find_button(
            summary_header_only,
            ("完了", "OK", "終了", "次へ"),
            min_y=memory_finish._POST_MEMORY_ACTION_MIN_Y,
        )
        is None
    )

    # Even when plain `text '完了'` appears in the lower band, `button '次へ'` wins over plain text.
    button_over_text = _view(
        _el("text", "完了", 0.6815, 0.75, 0.1278, 0.0458),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=101.0,
    )
    picked = memory_finish._find_button(
        button_over_text,
        ("完了", "OK", "終了", "次へ"),
        min_y=memory_finish._POST_MEMORY_ACTION_MIN_Y,
    )
    assert picked is not None
    assert picked.kind == "button"
    assert picked.text == "次へ"


def test_post_memory_summary_uses_next_pill_fallback_when_ocr_drops_next(monkeypatch):
    """When OCR misses the bottom orange `次へ` button on `プロデュース 完了` and only reads
    the top-right header `完了`, `run_auto_memory` locates the orange pill via `produce._next_pill`."""
    import cv2
    import numpy as np
    from gk.agent import road

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    # Build a synthetic 960x540 BGR frame with an orange `次へ` pill at the real summary location.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    hsv_pill = np.full((60, 192, 3), (14, 220, 245), dtype=np.uint8)
    bgr_pill = cv2.cvtColor(hsv_pill, cv2.COLOR_HSV2BGR)
    frame[840:900, 174:366] = bgr_pill

    async def _fake_ocr_regions(r, img, regions):
        return {"next": [{"text": "次へ", "box": (174 + 64, 840, 96, 60)}]}

    monkeypatch.setattr(road, "ocr_regions", _fake_ocr_regions)

    summary_missing_next = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "PLV", 0.5352, 0.0844, 0.0722, 0.025),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("text", "獲得アイテム", 0.5370, 0.4104, 0.2389, 0.0281),
        _el("button", "プロデース履歴", 0.7037, 0.8896, 0.25, 0.0312, state="secondary"),
        ts=200.0,
    )
    home_view = _view(
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=201.0,
    )

    class _SummaryRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = {}
            self.service = SimpleNamespace(cfg=None, reader=object())

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def frame(self):
            return frame

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, el.centre, why))

    run = _SummaryRun([summary_missing_next, home_view])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="finish"))
    assert "finished produce-memory" in res["summary"]
    assert len(run.taps) == 1
    lbl, centre, why = run.taps[0]
    assert lbl == "次へ"
    assert why == "advance post-memory result"
    assert centre[1] >= 0.85


def test_run_auto_memory_aborts_on_repeated_no_progress_taps(monkeypatch):
    """Repeated taps on an unchanged (or OCR-jittering) screen abort cleanly instead of looping."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    class _LoopRun:
        def __init__(self, view_fn):
            self.view_fn = view_fn
            self.calls = 0
            self.taps = []
            self.steps = []
            self.args = {}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            self.calls += 1
            return self.view_fn(self.calls)

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point, why))

    # 1. Exact unchanged screen aborts after _MAX_UNCHANGED_TAP_STREAK taps (never 60+).
    stuck = _view(
        _el("text", "プロデュース結果", 0.30, 0.10, 0.40, 0.04),
        _el("button", "次へ", 0.335, 0.877, 0.332, 0.058, state="primary"),
        ts=300.0,
    )
    run_same = _LoopRun(lambda i: _view(*stuck.elements, ts=300.0 + i))
    with pytest.raises(actions.Failed, match="made no progress on unchanged screen"):
        asyncio.run(memory_finish.run_auto_memory(run_same, mode="finish"))
    assert len(run_same.taps) == memory_finish._MAX_UNCHANGED_TAP_STREAK

    # 2. Minor OCR jitter on the same screen still aborts after _MAX_REPEATED_TAP_STREAK taps.
    run_jitter = _LoopRun(
        lambda i: _view(
            _el("text", f"OCRノイズ{i}", 0.30, 0.10, 0.40, 0.04),
            _el("button", "次へ", 0.335, 0.877, 0.332, 0.058, state="primary"),
            ts=400.0 + i,
        )
    )
    with pytest.raises(actions.Failed, match="looped without progress"):
        asyncio.run(memory_finish.run_auto_memory(run_jitter, mode="finish"))
    assert len(run_jitter.taps) == memory_finish._MAX_REPEATED_TAP_STREAK


def _live_memory_confirm_modal(*, body: str = "再生成前の内容でメモリーを生成します。", ts: float = 500.0, active_confirm: bool = True) -> View:
    els = [
        _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
        _el("text", body, 0.10, 0.74, 0.80, 0.04),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
    ]
    if active_confirm:
        els.append(_el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"))
    else:
        els.append(_el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="dim"))
    return _view(*els, ts=ts)


def test_run_choose_confirms_button_secondary_memory_confirm_modal_and_finishes_summary(monkeypatch):
    """Regression test for Run #3: `_run_choose` handles `メモリー確定確認` parsed as
    `button secondary` (no `v.dialog`) with `生成する`, waits for it to clear, advances
    through `プロデュース 完了`, and verifies Home."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    modal_1 = _live_memory_confirm_modal(ts=500.0)
    modal_2_clearing = _live_memory_confirm_modal(ts=501.0)
    modal_3_dimmed = _live_memory_confirm_modal(ts=502.0, active_confirm=False)
    summary_view = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("text", "獲得アイテム", 0.5370, 0.4104, 0.2389, 0.0281),
        _el("button", "プロデュース履歴", 0.7037, 0.8896, 0.25, 0.0312, state="secondary"),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=503.0,
    )
    home_view = _view(
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=504.0,
    )

    assert modal_1.dialog is None
    assert memory_finish._is_memory_confirm_modal(modal_1) is True
    assert memory_finish.is_memory_generate_screen(modal_1) is False
    assert memory_finish.has_reroll_comparison(modal_1) is False

    class _ChooseRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.home_calls = 0
            self.tapped_at = 0.0
            self.args = {}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, why))

        async def home(self):
            self.home_calls += 1
            return home_view

    run = _ChooseRun([modal_1, modal_2_clearing, modal_3_dimmed, summary_view, home_view])
    res = asyncio.run(memory_finish._run_choose(run, pick="before"))
    assert "finished produce-memory (before); Home verified" in res
    assert [lbl for lbl, _ in run.taps] == ["生成する", "次へ"]
    assert run.home_calls == 0


def test_memory_confirm_modal_safety_guards_reject_spend_and_mismatch(monkeypatch):
    """`メモリー確定確認` safety checks fail closed on spend/jewel cues, missing choice cues,
    pick mismatch, or unexpected modals with `生成する`."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    # 1. Jewel / spend / price cues on メモリー確定確認 are blocked.
    for bad_body in (
        "無償ジュエル50個を消費して再生成前の内容でメモリーを生成します。",
        "50消費して再生成前の内容でメモリーを生成します。",
        "¥480で再生成前の内容でメモリーを生成します。",
        "よく分からない確認メッセージ",
    ):
        modal = _live_memory_confirm_modal(body=bad_body)
        safe, btn, _ = memory_finish._assess_memory_confirm_safety(modal, pick="before")
        assert safe is False
        assert btn is None

    # 2. Pick mismatch (requested before, modal says 再生成後) is blocked and cancels safely.
    mismatch = _live_memory_confirm_modal(body="再生成後の内容でメモリーを生成します。")
    safe, btn, reason = memory_finish._assess_memory_confirm_safety(mismatch, pick="before")
    assert safe is False
    assert btn is None
    assert "再生成後" in reason

    class _UnsafeChooseRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = {}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, why))

    spend_modal = _live_memory_confirm_modal(body="50消費して再生成前の内容でメモリーを生成します。")
    run = _UnsafeChooseRun([spend_modal])
    with pytest.raises(actions.Failed, match="aborted choose modal"):
        asyncio.run(memory_finish._run_choose(run, pick="before"))
    assert [lbl for lbl, _ in run.taps] == ["×キャンセル"]

    # 3. Unexpected modal with `生成する` + `×キャンセル` (no `メモリー確定確認`) is not treated
    #    as `is_memory_generate_screen` or `_is_memory_confirm_modal`.
    unexpected_gen = _view(
        _el("text", "メモリーを生成しますか？", 0.10, 0.70, 0.80, 0.04),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ts=510.0,
    )
    assert memory_finish._is_memory_confirm_modal(unexpected_gen) is False
    assert memory_finish.is_memory_generate_screen(unexpected_gen) is False


def test_run_auto_memory_waits_for_memory_confirm_modal_to_clear_without_double_tap_or_home_cancel(monkeypatch, tmp_path):
    """Regression test for Run #3 in `run_auto_memory`: after confirming `決定` on the comparison
    screen and tapping `生成する` on `メモリー確定確認`, `run_auto_memory` must NOT double-tap
    `生成する` or invoke `home()` (which would tap `×キャンセル`) while `メモリー確定確認` is still visible."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    compare_view = _view(
        _el("text", "獲得するメモリーを選択してください", 0.12, 0.10, 0.76, 0.04),
        _el("button", "再生成前", 0.12, 0.22, 0.30, 0.05, state="selected"),
        _el("button", "再生成後", 0.52, 0.22, 0.30, 0.05, state="secondary"),
        _el("button", "決定", 0.33, 0.87, 0.34, 0.06, state="primary"),
        ts=600.0,
    )
    modal_1 = _live_memory_confirm_modal(ts=601.0)
    modal_2_still_up = _live_memory_confirm_modal(ts=602.0)
    modal_3_dimmed = _live_memory_confirm_modal(ts=603.0, active_confirm=False)
    summary_view = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=604.0,
    )
    home_view = _view(
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=605.0,
    )

    async def _fake_ensure_bundles(r, v, bundle_a, bundle_b, guard=None):
        return v, _make_profile("星屑センセーション+"), _make_profile("星屑センセーション"), "before"

    monkeypatch.setattr(memory_finish, "_ensure_comparison_bundles", _fake_ensure_bundles)
    (tmp_path / "produce").mkdir()
    (tmp_path / "inventory").mkdir()
    (tmp_path / "produce/memory_targets.json").write_text(json.dumps({"星屑センセーション+": 993}))
    (tmp_path / "inventory/memories.json").write_text(json.dumps({"memories": []}))

    class _AutoConfirmRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.home_called_on_idx = []
            self.tapped_at = 0.0
            self.args = {"plan": "ロジック"}
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, why))

        async def home(self):
            self.home_called_on_idx.append(self.idx)
            return home_view

    run = _AutoConfirmRun([compare_view, modal_1, modal_2_still_up, modal_3_dimmed, summary_view, home_view])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="reroll", data_dir=tmp_path))
    assert res["comparison"]["produce_detail_a"]["target_bonus"] == 993
    assert "finished produce-memory (before); Home verified" in res["summary"]
    assert [lbl for lbl, _ in run.taps] == ["決定", "生成する", "次へ"]
    assert run.home_called_on_idx == []


def test_memory_confirm_modal_accepts_reroll_nth_cue_and_card_stamina_cost():
    """Regression test for Run #4: `メモリー確定確認` for Memory B (`pick='after'`) reads
    `再生成1回目の内容でメモリーを生成します。 よろしいで` alongside card effect text
    `体力消費4` on `止められない想い+`."""
    live_after_modal = _view(
        _el("text", "止められない想い+", 0.27, 0.48, 0.30, 0.03),
        _el("text", "体力消費4", 0.33, 0.52, 0.20, 0.03),
        _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
        _el("text", "再生成1回目の内容でメモリーを生成します。 よろしいで", 0.10, 0.74, 0.80, 0.04),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ts=700.0,
    )

    # pick="after" passes cleanly despite `再生成1回目` (not `再生成後`) and `体力消費4`.
    safe, btn, reason = memory_finish._assess_memory_confirm_safety(live_after_modal, pick="after")
    assert safe is True, reason
    assert btn is not None
    assert btn.text == "生成する"

    # pick="before" strictly rejects the `再生成1回目` modal.
    safe_before, btn_before, reason_before = memory_finish._assess_memory_confirm_safety(
        live_after_modal, pick="before"
    )
    assert safe_before is False
    assert btn_before is None
    assert "pick=before" in reason_before

    # Jewel / spend cues on the same `再生成1回目` modal still fail closed.
    for bad_text in (
        "無償ジュエル50個を消費して再生成1回目の内容でメモリーを生成します。",
        "50消費して再生成1回目の内容でメモリーを生成します。",
    ):
        unsafe_modal = _view(
            _el("text", "止められない想い+", 0.27, 0.48, 0.30, 0.03),
            _el("text", "体力消費4", 0.33, 0.52, 0.20, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", bad_text, 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=701.0,
        )
        safe_bad, btn_bad, _ = memory_finish._assess_memory_confirm_safety(unsafe_modal, pick="after")
        assert safe_bad is False
        assert btn_bad is None


def test_post_generate_memory_reveal_with_passive_convert_and_katakana_ka_stamina_cost(monkeypatch):
    """Regression test for live seq=55291 (Run #5, 20261223-055059): post-`生成する` generated-memory
    reveal screen with passive `メモリー変換` (`secondary`), `次へ` (`primary`), and ability OCR
    `消費体カ減少1ターン` (katakana `カ` for kanji `力`)."""
    from gk.agent import produce_guard

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    live_seq55291 = _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "中間試験/1次オーディション後に獲得", 0.4204, 0.526, 0.5167, 0.025, state="primary"),
        _el("button", "ロジックのみ", 0.3333, 0.5969, 0.2259, 0.026, state="dim"),
        _el(
            "button",
            "ビジュアルレッスン開始時、50％の確率で 消費体カ減少1ターン",
            0.0963,
            0.7969,
            0.8185,
            0.0677,
            state="secondary",
        ),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "白線", 0.1648, 0.3823, 0.0796, 0.024),
        _el("text", "プロデュース履歴", 0.7204, 0.3885, 0.237, 0.026),
        _el("text", "葛城リーリヤ", 0.163, 0.4031, 0.2852, 0.0312),
        _el("text", "獲得可能スキルカード", 0.0611, 0.524, 0.3352, 0.0208),
        _el("text", "止められない想い", 0.2741, 0.5552, 0.3259, 0.0271),
        _el("text", "体力消費4", 0.3389, 0.6312, 0.1722, 0.0302),
        _el("text", "やる気+3", 0.4056, 0.6604, 0.1574, 0.0281),
        _el("text", "好印象+3", 0.4019, 0.6917, 0.1611, 0.0219),
        _el("text", "スキルカード使用数追加+1", 0.35, 0.7177, 0.4778, 0.025),
        _el("text", "重複不可レッスン中1回", 0.2796, 0.7469, 0.3685, 0.024),
        _el("text", "アビリティ", 0.0574, 0.7635, 0.1741, 0.0281),
        _el("text", "初期术", 0.2241, 0.8917, 0.1148, 0.026),
        _el("text", "メモリーー覧", 0.7259, 0.8938, 0.1852, 0.025),
        _el("text", "ダンスパラメータボーナス+2.1％", 0.2259, 0.9667, 0.5167, 0.025),
        ts=1798006887.1946049,
    )

    # 1. Exact live screen is classified as generated-memory detail with no modal cues.
    assert memory_finish._clean("消費体カ減少1ターン") == "消費体力減少1ターン"
    assert memory_finish._clean("全体カード") == "全体カード"
    assert memory_finish.is_generated_memory_detail(live_seq55291) is True
    assert memory_finish._has_unverified_modal_cues(live_seq55291) is False
    assert produce_guard.classify_danger(live_seq55291).dangerous is False
    assert produce_guard.check_tap(live_seq55291, "次へ", "advance")["decision"] == "allow"
    with pytest.raises(produce_guard.GuardBlocked):
        produce_guard.check_tap(live_seq55291, "メモリー変換", "should never tap")

    # 2. Safety guards stay fail-closed when a modal opens or `メモリー変換` is primary/header.
    with_dialog = _view(
        *live_seq55291.elements,
        _el("dialog", "メモリー変換確認", 0.05, 0.35, 0.90, 0.55),
        ts=1798006888.0,
    )
    assert memory_finish.is_generated_memory_detail(with_dialog) is False

    primary_convert = _view(
        _el("button", "メモリー変換", 0.33, 0.87, 0.34, 0.06, state="primary"),
        _el("text", "獲得可能スキルカード", 0.0611, 0.524, 0.3352, 0.0208),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        ts=1798006889.0,
    )
    assert memory_finish.is_generated_memory_detail(primary_convert) is False

    header_convert = _view(
        _el("text", "メモリー変換", 0.04, 0.02, 0.30, 0.04),
        _el("text", "獲得可能スキルカード", 0.0611, 0.524, 0.3352, 0.0208),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        ts=1798006890.0,
    )
    assert memory_finish.is_generated_memory_detail(header_convert) is False

    # 3. Direct `produce_memory` with `mode=choose` (`pick=current`) and `mode=finish`
    #    both tap `次へ` on the parked reveal screen and return cleanly to Home.
    summary_view = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=1798006895.0,
    )
    home_view = _view(
        _el("button", "ミッション", 0.80, 0.26, 0.15, 0.05),
        _el("button", "プロデュース", 0.35, 0.76, 0.30, 0.08, state="primary"),
        ts=1798006896.0,
    )
    stage_view = _view(
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="primary"),
        ts=1798006888.5,
    )
    live_after_stage = _view(*live_seq55291.elements, ts=1798006890.0)

    class _ParkedRun:
        def __init__(self, views, args):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = args
            self.tapped_at = 0.0
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, why))

    run_choose = _ParkedRun(
        [live_seq55291, summary_view, home_view],
        {"mode": "choose", "pick": "current"},
    )
    res_choose = asyncio.run(memory_finish.produce_memory(run_choose))
    assert "finished produce-memory (current); Home verified" in res_choose
    assert [lbl for lbl, _ in run_choose.taps] == ["次へ", "次へ"]

    run_finish = _ParkedRun(
        [live_seq55291, stage_view, live_after_stage, summary_view, home_view],
        {"mode": "finish"},
    )
    res_finish = asyncio.run(memory_finish.produce_memory(run_finish))
    assert "finished produce-memory" in res_finish
    assert "Home verified" in res_finish
    assert [lbl for lbl, _ in run_finish.taps] == ["ステージ", "プロデュース", "次へ", "次へ"]
    assert all("メモリー変換" not in lbl for lbl, _ in run_finish.taps)


def _ranking_pt_update_view(ts: float = 100.0, *, extra: list[El] | None = None, ok_state: str = "primary") -> View:
    els = [
        El("button", (0.4222, 0.5531, 0.1556, 0.0333), "+131", "secondary"),
        El("icon", (0.7296, 0.6073, 0.1926, 0.0885), "3,279pt"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "OK", ok_state),
        El("text", (0.2093, 0.1313, 0.5759, 0.0594), "プロデューサー"),
        El("text", (0.1667, 0.1833, 0.6704, 0.0583), "ランキングPt更新"),
        El("text", (0.2444, 0.4542, 0.5148, 0.0281), "合計プロデューサーランキングPt"),
        El("text", (0.4037, 0.4906, 0.25, 0.05), ",428pt"),
        El("text", (0.0778, 0.6167, 0.2056, 0.0302), "プロデュース"),
        El("text", (0.65, 0.6208, 0.0815, 0.0229), "更新!"),
        El("text", (0.7278, 0.6146, 0.1963, 0.0385), "6,149pt"),
        El("text", (0.0833, 0.6635, 0.4222, 0.0271), "アイドルへの道ステージ24"),
        El("text", (0.5833, 0.7885, 0.2963, 0.025), "プロデース評価"),
    ]
    if extra:
        els.extend(extra)
    return View(els, ts=ts)


def _plain_home_view(ts: float = 101.0) -> View:
    return View(
        [
            El("text", (0.04, 0.92, 0.14, 0.03), "ホーム"),
            El("text", (0.22, 0.92, 0.14, 0.03), "コミュ"),
            El("text", (0.40, 0.92, 0.18, 0.03), "アイドル"),
            El("text", (0.60, 0.92, 0.18, 0.03), "コンテスト"),
            El("text", (0.80, 0.92, 0.14, 0.03), "ガシャ"),
            El("text", (0.04, 0.72, 0.18, 0.03), "お仕事"),
            El("text", (0.04, 0.62, 0.18, 0.03), "ミッション"),
            El("button", (0.35, 0.78, 0.30, 0.08), "プロデュース", "primary"),
        ],
        ts=ts,
    )


def test_home_dismisses_producer_ranking_pt_update_celebration(monkeypatch):
    """`Run.home()` cleanly dismisses the post-produce `プロデューサーランキングPt更新` screen via its
    OCR-detected `OK` button without falling into `no way home from 「?」`."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    class _HomeRun(actions.Run):
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.taps: list[tuple[str, tuple[float, float]]] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0)

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append((el.text, el.centre))

        async def round_close(self) -> bool:
            return False

    popup = _ranking_pt_update_view(ts=10.0)
    ok_btn = actions._ranking_pt_update_ok_button(popup)
    assert ok_btn is not None
    assert ok_btn.text == "OK"
    assert memory_finish.is_post_memory_completion(popup) is True

    run = _HomeRun([popup, _plain_home_view(ts=11.0)])
    got = asyncio.run(run.home())
    assert got.is_home
    assert len(run.taps) == 1
    assert run.taps[0][0] == "OK"
    assert run.taps[0][1] == ok_btn.centre


def test_ranking_pt_update_guard_rejects_spend_confirm_and_destructive_cues():
    """`_ranking_pt_update_ok_button` must refuse to tap `OK` if any dialog, spend, confirm,
    cancel, or destructive cue is present, or if `OK` is dimmed."""
    for cue in ("ジュエル消費", "購入確認", "メモリー削除", "変換しますか", "キャンセル"):
        v = _ranking_pt_update_view(extra=[El("text", (0.2, 0.4, 0.6, 0.04), cue)])
        assert actions._ranking_pt_update_ok_button(v) is None, f"expected guard rejection for {cue!r}"

    with_cancel_btn = _ranking_pt_update_view(
        extra=[El("button", (0.10, 0.87, 0.30, 0.06), "キャンセル", "secondary")]
    )
    assert actions._ranking_pt_update_ok_button(with_cancel_btn) is None

    with_dialog = _ranking_pt_update_view(
        extra=[El("dialog", (0.10, 0.20, 0.80, 0.60), "確認")]
    )
    assert actions._ranking_pt_update_ok_button(with_dialog) is None

    dim_ok = _ranking_pt_update_view(ok_state="dim")
    assert actions._ranking_pt_update_ok_button(dim_ok) is None


def test_produce_memory_finish_from_parked_ranking_pt_update_returns_home(monkeypatch):
    """`produce_memory` (`mode=finish`) started while parked on `プロデューサーランキングPt更新`
    taps the OCR-detected `OK` button and verifies idle Home."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    class _FinishRun(actions.Run):
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.args = {"mode": "finish", "pick": "current"}
            self.taps: list[str] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def round_close(self) -> bool:
            return False

    run = _FinishRun([_ranking_pt_update_view(ts=20.0), _plain_home_view(ts=21.0)])
    res = asyncio.run(memory_finish.produce_memory(run))
    assert "finished produce-memory" in res
    assert "Home verified" in res
    assert run.taps == ["OK"]


def _memory_generate_reveal_view(ts: float = 800.0, *, extra: list[El] | None = None) -> View:
    els = [
        _el("button", "生成", 0.387, 0.699, 0.2259, 0.1281, state="secondary"),
        _el("text", "MEMORY", 0.4444, 0.1375, 0.1093, 0.0177),
        _el("text", "葛城リーリヤ", 0.3444, 0.475, 0.313, 0.0573),
        _el("text", "■", 0.48, 0.54, 0.04, 0.02),
    ]
    if extra:
        els.extend(extra)
    return _view(*els, ts=ts)


def _memory_a_detail_view(ts: float = 800.0) -> View:
    return _view(
        _el("button", "メモリー変換", 0.0, 0.3167, 1.0, 0.0573, state="secondary"),
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("icon", "再生成", 0.1167, 0.826, 0.1222, 0.0927),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        _el("text", "獲得可能スキルカード", 0.0574, 0.5208, 0.3407, 0.026),
        _el("text", "輝くキミへ+", 0.2722, 0.5531, 0.2352, 0.0302),
        _el("text", "アビリティ", 0.0574, 0.7635, 0.1741, 0.0281),
        _el("text", "あと1回可能", 0.0278, 0.8583, 0.1815, 0.025),
        ts=ts,
    )


def _reroll_ticket_modal_view(ts: float = 801.0) -> View:
    return _view(
        _el("button", "メモリー再生成確認", 0.037, 0.3958, 0.7667, 0.049, state="secondary"),
        _el("text", "メモリー再生成チケットを消費して再生成しますか？", 0.08, 0.52, 0.84, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "再生成する", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=ts,
    )


def _comparison_view(ts: float = 810.0, *, selected: str = "after") -> View:
    return _view(
        _el("text", "獲得するメモリーを選択してください", 0.12, 0.10, 0.76, 0.04),
        _el("button", "再生成前", 0.12, 0.22, 0.30, 0.05, state="selected" if selected == "before" else "secondary"),
        _el("button", "再生成後", 0.52, 0.22, 0.30, 0.05, state="selected" if selected == "after" else "secondary"),
        _el("button", "決定", 0.33, 0.87, 0.34, 0.06, state="primary"),
        ts=ts,
    )


def test_memory_generate_reveal_screen_detection_and_safety_guards():
    """`MEMORY / 生成` reveal screen is recognized when clean and strictly rejected on any danger/spend cue."""
    clean = _memory_generate_reveal_view()
    assert memory_finish.is_memory_generate_screen(clean) is True

    for bad_cue in ("ジュエル50消費", "¥480", "メモリー変換", "確認しますか", "AP回復"):
        unsafe = _memory_generate_reveal_view(extra=[_el("text", bad_cue, 0.10, 0.30, 0.80, 0.04)])
        assert memory_finish.is_memory_generate_screen(unsafe) is False, f"expected rejection for {bad_cue!r}"

    with_cancel = _memory_generate_reveal_view(
        extra=[_el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary")]
    )
    assert memory_finish.is_memory_generate_screen(with_cancel) is False

    with_dialog = _memory_generate_reveal_view(
        extra=[_el("dialog", "確認", 0.05, 0.35, 0.90, 0.55)]
    )
    assert memory_finish.is_memory_generate_screen(with_dialog) is False


@pytest.mark.parametrize(("pick", "side"), [("before", "前"), ("after", "後")], ids=["before", "after"])
def test_post_reroll_transient_detail_waits_for_reveal_and_preserves_pick(monkeypatch, tmp_path, pick, side):
    """Regression test for Run #11: after confirming `再生成する` (`メモリー再生成チケット`),
    a transient Memory A detail frame before `MEMORY / 生成` must NOT fail with
    `could not find 次へ on generated memory detail (「?」)` — both `run_auto_memory` and
    `_run_reroll` wait for `MEMORY / 生成`, tap OCR-detected `生成`, and reach comparison."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    async def _fake_ensure_bundles(r, v, bundle_a, bundle_b, guard=None):
        return v, {"main": v}, {"main": v}, pick

    monkeypatch.setattr(memory_finish, "_ensure_comparison_bundles", _fake_ensure_bundles)
    monkeypatch.setattr(
        memory_finish,
        "compare_memories",
        lambda a, b, **kw: {"pick": pick, "reason": f"test pick {pick}"},
    )

    class _ReplayRun:
        def __init__(self, views, args):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = args
            self.tapped_at = 0.0
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point, why))

    stage_tab = _view(
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="primary"),
        ts=800.5,
    )
    mem_a = _memory_a_detail_view(ts=800.0)
    mem_a_after_stage = _memory_a_detail_view(ts=801.0)
    ticket_modal = _reroll_ticket_modal_view(ts=802.0)
    # Transient old Memory A detail visible right after tapping 再生成する before MEMORY/生成 appears.
    transient_mem_a = _memory_a_detail_view(ts=803.0)
    gen_reveal = _memory_generate_reveal_view(ts=804.0)
    compare = _comparison_view(ts=805.0, selected=pick)
    confirm = _live_memory_confirm_modal(body=f"再生成{side}の内容でメモリーを生成します。", ts=806.0)
    # Wave 76G: the selected memory can reappear as a detail page after confirmation.
    detail = _memory_a_detail_view(ts=806.5)
    summary = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=807.0,
    )
    home = _plain_home_view(ts=808.0)

    # 1. `run_auto_memory(mode="reroll")`: waits past transient Memory A, taps `生成`, finishes to Home.
    auto_run = _ReplayRun(
        [mem_a, stage_tab, mem_a_after_stage, ticket_modal, transient_mem_a, gen_reveal,
         compare, confirm, detail, summary, home],
        {"mode": "auto", "plan": "ロジック"},
    )
    res_auto = asyncio.run(memory_finish.run_auto_memory(auto_run, mode="reroll", data_dir=tmp_path))
    assert res_auto["rerolled"] is True
    assert res_auto["picked"] == res_auto["comparison"]["pick"] == pick
    assert f"finished produce-memory ({pick}); Home verified" in res_auto["summary"]
    assert auto_run.taps[-3][2] == f"confirm {pick} memory selection modal"
    assert auto_run.taps[-2][2] == f"keep {pick} memory and continue"
    assert [lbl for lbl, _, _ in auto_run.taps] == [
        "ステージ",
        "プロデュース",
        "再生成",
        "再生成する",
        "生成",
        "決定",
        "生成する",
        "次へ",
        "次へ",
    ]

    # 2. `produce_memory(mode="reroll")`: waits past transient Memory A, taps `生成`, pauses on comparison.
    reroll_run = _ReplayRun(
        [mem_a, stage_tab, mem_a_after_stage, ticket_modal, transient_mem_a, gen_reveal, compare],
        {"mode": "reroll"},
    )
    res_reroll = asyncio.run(memory_finish.produce_memory(reroll_run))
    assert "paused on 再生成前/再生成後 choice screen" in res_reroll
    assert [lbl for lbl, _, _ in reroll_run.taps] == [
        "ステージ",
        "プロデュース",
        "再生成",
        "再生成する",
        "生成",
    ]


def test_produce_memory_started_from_parked_memory_generate_screen_all_modes(monkeypatch):
    """Starting `produce_memory` directly from the parked `MEMORY / 生成` reveal screen taps
    OCR-detected `生成` cleanly in `mode=reroll`, `mode=choose`, and `mode=finish`."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    async def _fake_ensure_bundles(r, v, bundle_a, bundle_b, guard=None):
        return v, {"main": v}, {"main": v}, "after"

    monkeypatch.setattr(memory_finish, "_ensure_comparison_bundles", _fake_ensure_bundles)
    monkeypatch.setattr(
        memory_finish,
        "compare_memories",
        lambda a, b, **kw: {"pick": "after", "reason": "test pick after"},
    )

    class _ParkedGenRun:
        def __init__(self, views, args):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = args
            self.tapped_at = 0.0
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point, why))

    gen_reveal = _memory_generate_reveal_view(ts=900.0)
    compare = _comparison_view(ts=901.0)
    confirm_after = _live_memory_confirm_modal(body="再生成後の内容でメモリーを生成します。", ts=902.0)
    summary = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=903.0,
    )
    home = _plain_home_view(ts=904.0)

    # 1. mode=reroll -> taps 生成 and pauses on comparison screen.
    r_reroll = _ParkedGenRun([gen_reveal, compare], {"mode": "reroll", "pick": "current"})
    out_reroll = asyncio.run(memory_finish.produce_memory(r_reroll))
    assert "paused on 再生成前/再生成後 choice screen" in out_reroll
    assert [lbl for lbl, _, _ in r_reroll.taps] == ["生成"]

    # 2. mode=choose (pick=after) -> taps 生成, confirms after, finishes to Home.
    r_choose = _ParkedGenRun([gen_reveal, compare, confirm_after, summary, home], {"mode": "choose", "pick": "after"})
    out_choose = asyncio.run(memory_finish.produce_memory(r_choose))
    assert "finished produce-memory (after); Home verified" in out_choose
    assert [lbl for lbl, _, _ in r_choose.taps] == ["生成", "決定", "生成する", "次へ"]

    # 3. mode=finish -> taps 生成, compares, confirms, finishes to Home.
    r_finish = _ParkedGenRun([gen_reveal, compare, confirm_after, summary, home], {"mode": "finish"})
    out_finish = asyncio.run(memory_finish.produce_memory(r_finish))
    assert "finished produce-memory (after); Home verified" in out_finish
    assert [lbl for lbl, _, _ in r_finish.taps] == ["生成", "決定", "生成する", "次へ"]


def test_memory_confirm_modal_scrubs_dimmed_card_cost_ocr_variants_and_blocks_real_spend():
    """Regression test for live `メモリー確定確認` with dimmed background `オトメゴコロ+`
    (`やる気消費3`, OCR'd as `や消費3`) and other battle card-cost cues, while preserving
    strict fail-closed blocks on real spend cues."""
    # Exact live OCR payload that tripped `spend/cost cue (消費)`.
    live_otomegokoro_modal = _view(
        _el("text", "ロリックの", 0.05, 0.40, 0.18, 0.03),
        _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        _el("text", "得モ択てい", 0.10, 0.44, 0.25, 0.03),
        _el("text", "中国記種/次オーアィンコン隆に国牌", 0.10, 0.47, 0.75, 0.03),
        _el("text", "オトメゴコロ+", 0.27, 0.50, 0.30, 0.03),
        _el("text", "や消費3", 0.33, 0.53, 0.18, 0.03),
        _el("text", "ス丰ルカ一ド使用数通加+1", 0.30, 0.56, 0.45, 0.03),
        _el("text", "好印象が10以上の通合、 好0拿 ピルレスン地 元+2 期上舞+15", 0.10, 0.59, 0.80, 0.03),
        _el("text", "再生成1回目の内容でメモリーを生成します。 よろしいで", 0.10, 0.74, 0.80, 0.04),
        ts=1000.0,
    )
    safe, btn, reason = memory_finish._assess_memory_confirm_safety(live_otomegokoro_modal, pick="after")
    assert safe is True, reason
    assert btn is not None
    assert btn.text == "生成する"

    # Additional battle card-cost cues on dimmed background cards are allowed.
    for card_cost in ("や消費3", "やる気消費3", "集中消費2", "好調消費2", "固定体力消費3", "消費体カ減少1ターン"):
        modal = _view(
            _el("text", "オトメゴコロ+", 0.27, 0.50, 0.30, 0.03),
            _el("text", card_cost, 0.33, 0.53, 0.25, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", "再生成1回目の内容でメモリーを生成します。よろしいですか？", 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=1001.0,
        )
        ok, ok_btn, ok_reason = memory_finish._assess_memory_confirm_safety(modal, pick="after")
        assert ok is True, f"expected {card_cost!r} to be allowed, got: {ok_reason}"
        assert ok_btn is not None and ok_btn.text == "生成する"

    # Real spend cues remain strictly blocked even alongside a valid card-cost cue.
    for bad_cue in (
        "ジュエルを消費して再生成1回目の内容でメモリーを生成します。",
        "チケット消費で再生成1回目の内容でメモリーを生成します。",
        "消費して再生成1回目の内容でメモリーを生成します。",
        "石消費して再生成1回目の内容でメモリーを生成します。",
    ):
        unsafe = _view(
            _el("text", "オトメゴコロ+", 0.27, 0.50, 0.30, 0.03),
            _el("text", "や消費3", 0.33, 0.53, 0.18, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", bad_cue, 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=1002.0,
        )
        ok, ok_btn, _ = memory_finish._assess_memory_confirm_safety(unsafe, pick="after")
        assert ok is False, f"expected {bad_cue!r} to be blocked"
        assert ok_btn is None


def test_memory_confirm_modal_allows_garbled_card_desc_cost_and_blocks_real_spend():
    """Wave 50H regression (Run #13 Memory B): `メモリー確定確認` with dimmed card description
    `书消費3` / `やる気消費3` / `体力消費2` / bare `消費3` above the modal header is allowed,
    while real currency/ticket/jewel spend cues and any `消費` inside the modal body strictly block."""
    # Positive: Run #13 Memory B card-description OCR (`书消費3`) and other card-effect costs
    # strictly above the `メモリー確定確認` header anchor are allowed.
    for card_cost in (
        "书消費3",
        "やる気消費3",
        "体力消費2",
        "好調消費2",
        "好印象消費3",
        "元気消費2",
        "全力値消費5",
        "消費体力減少1ターン",
        "消費3",
    ):
        modal = _view(
            _el("text", "スキルカード説明", 0.27, 0.50, 0.30, 0.03),
            _el("text", card_cost, 0.33, 0.53, 0.25, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", "再生成1回目の内容でメモリーを生成します。よろしいですか？", 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=1100.0,
        )
        ok, btn, reason = memory_finish._assess_memory_confirm_safety(modal, pick="after")
        assert ok is True, f"expected {card_cost!r} in card area to be allowed, got: {reason}"
        assert btn is not None and btn.text == "生成する"

    # Positive: generated memory detail / unverified modal cue check also tolerates `书消費3`.
    detail_view = _view(
        _el("text", "獲得可能スキルカード", 0.10, 0.45, 0.40, 0.03),
        _el("text", "书消費3", 0.33, 0.53, 0.18, 0.03),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=1101.0,
    )
    assert memory_finish._has_unverified_modal_cues(detail_view) is False
    assert memory_finish.is_generated_memory_detail(detail_view) is True

    # Negative 1: real currency/ticket/jewel/verb spend cues in the modal body strictly block.
    for bad_body in (
        "ジュエルを消費して再生成1回目の内容でメモリーを生成します。",
        "ジュエルを消費",
        "チケットを消費して再生成1回目の内容でメモリーを生成します。",
        "無償ジュエルで再生成1回目の内容でメモリーを生成します。",
        "100ジュエルで再生成1回目の内容でメモリーを生成します。",
        "有償50で再生成1回目の内容でメモリーを生成します。",
        "無償50で再生成1回目の内容でメモリーを生成します。",
        "再生成1回目の購入を確認します。",
        "ガチャで再生成1回目のメモリーを生成します。",
        "160円で再生成1回目のメモリーを生成します。",
        "¥480で再生成1回目のメモリーを生成します。",
        "アイテムを消費して再生成1回目のメモリーを生成します。",
        "再生成1回目の内容でメモリーを生成します。书消費3",
        "再生成1回目の内容でメモリーを生成します。消費3",
    ):
        unsafe = _view(
            _el("text", "书消費3", 0.33, 0.53, 0.18, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", bad_body, 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=1102.0,
        )
        ok, btn, _ = memory_finish._assess_memory_confirm_safety(unsafe, pick="after")
        assert ok is False, f"expected modal body {bad_body!r} to be blocked"
        assert btn is None

    # Negative 2: real spend cues even above the modal header still strictly block.
    for bad_above in (
        "ジュエルを消費",
        "チケットを消費して",
        "チケット消費1",
        "無償ジュエル",
        "100ジュエル",
        "石消費3",
        "アイテムを消費",
        "50消費して",
        "消費100",
        "消費1枚",
        "消費1個",
    ):
        unsafe_above = _view(
            _el("text", bad_above, 0.33, 0.53, 0.35, 0.03),
            _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
            _el("text", "再生成1回目の内容でメモリーを生成します。よろしいですか？", 0.10, 0.74, 0.80, 0.04),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=1103.0,
        )
        ok, btn, _ = memory_finish._assess_memory_confirm_safety(unsafe_above, pick="after")
        assert ok is False, f"expected above-header {bad_above!r} to be blocked"
        assert btn is None


def _run14_scenario_event_pt_scene(ts: float = 1798280197.8, *, extra: list[El] | None = None) -> View:
    """Exact replay of Run #14 `/tmp/run14_agitato_w14_scene.json` post-produce Scenario Event Pt summary."""
    payload = {
        "elements": [
            {"kind": "dialog", "box": [0.0, 0.3448, 0.963, 0.174], "text": "シナリオイベントコミュ", "score": 1.0},
            {"kind": "button", "box": [0.0741, 0.2781, 0.3185, 0.0292], "text": "累計イベントPt", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.3448, 0.9259, 0.0333], "text": "シナリオイベントコミュ", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.6111, 0.449, 0.1481, 0.0292], "text": "解放数", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.5167, 0.7444, 0.0375], "text": "イベント報酬進抄", "score": 0.912, "state": "primary"},
            {"kind": "button", "box": [0.2556, 0.5542, 0.7074, 0.051], "text": "300", "score": 0.998, "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.6021, 0.7019, 0.1], "text": "ベテランノート 100", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.0444, 0.7479, 0.2074, 0.0375], "text": "20,000", "score": 0.99, "state": "primary"},
            {"kind": "button", "box": [0.2593, 0.7083, 0.3481, 0.1156], "text": "件酒", "score": 0.58, "state": "secondary"},
            {"kind": "button", "box": [0.6074, 0.7083, 0.3556, 0.1156], "text": "第3話", "score": 0.88, "state": "secondary"},
            {"kind": "text", "box": [0.4, 0.151, 0.2056, 0.025], "text": "イベントPt", "score": 0.999},
            {"kind": "text", "box": [0.0759, 0.199, 0.2074, 0.0208], "text": "獲得イベントPt", "score": 0.994},
            {"kind": "text", "box": [0.6963, 0.1938, 0.2222, 0.0312], "text": "21,763pt", "score": 0.95},
            {"kind": "text", "box": [0.0778, 0.2354, 0.2574, 0.0208], "text": "イベントPtボーナス", "score": 0.976},
            {"kind": "text", "box": [0.8519, 0.2344, 0.0667, 0.0229], "text": "0%", "score": 0.991},
            {"kind": "text", "box": [0.613, 0.2656, 0.3167, 0.0542], "text": "23.763pt", "score": 0.96},
            {"kind": "text", "box": [0.05, 0.3792, 0.1, 0.026], "text": "NEW", "score": 0.991},
            {"kind": "text", "box": [0.5333, 0.3844, 0.2074, 0.024], "text": "次のコミ解放", "score": 0.923},
            {"kind": "text", "box": [0.6519, 0.4042, 0.287, 0.0375], "text": "あと11,237pt", "score": 0.982},
            {"kind": "text", "box": [0.7889, 0.4479, 0.1185, 0.0292], "text": "3/5", "score": 0.931},
            {"kind": "text", "box": [0.0815, 0.6427, 0.1296, 0.0271], "text": "25,000", "score": 0.965},
            {"kind": "text", "box": [0.0926, 0.8677, 0.1167, 0.0177], "text": "15.000", "score": 0.997},
        ],
        "ts": ts,
    }
    v = View.parse(payload)
    if extra:
        v = View([*v.elements, *extra], ts=ts)
    return v


def _synthetic_orange_pill_frame() -> np.ndarray:
    """Synthetic 960x540 BGR frame with a vivid-orange bottom pill matching `contest.orange_button`."""
    frame = np.full((960, 540, 3), 240, dtype=np.uint8)
    # Vivid orange in BGR (H~12, S>220, V>240) at the bottom pill region.
    frame[820:880, 174:366] = (20, 130, 255)
    return frame


def _reward_received_popup(ts: float = 1798280200.0, *, with_dialog: bool = True, extra: list[El] | None = None) -> View:
    els = [
        _el("text", "イベント報酬を獲得しました", 0.15, 0.42, 0.70, 0.04),
        _el("text", "ベテランノート ×100", 0.25, 0.50, 0.50, 0.04),
        _el("button", "閉じる", 0.32, 0.86, 0.36, 0.06, state="secondary"),
    ]
    if with_dialog:
        els.insert(0, _el("dialog", "受取完了", 0.05, 0.30, 0.90, 0.62))
    else:
        els.insert(0, _el("text", "受取完了", 0.35, 0.32, 0.30, 0.04))
    if extra:
        els.extend(extra)
    return View(els, ts=ts)


def test_home_and_produce_memory_dismiss_run14_scenario_event_pt_summary(monkeypatch):
    """Exact Run #14 Scenario Event Pt summary (`イベントPt` / `イベント報酬進抄` + `シナリオイベントコミュ`
    banner parsed as `v.dialog`) advances via `次へ` (both OCR and orange-pill detector) and closes
    any follow-up `受取完了` / `閉じる` popup cleanly back to idle Home."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    run14_scene = _run14_scenario_event_pt_scene()
    assert actions._is_scenario_event_pt_summary(run14_scene) is True
    assert memory_finish.is_post_memory_completion(run14_scene) is True
    # Without OCR `次へ`, the OCR-only helper returns None (never invents fixed coordinates).
    assert actions._scenario_event_pt_next_button(run14_scene) is None

    # With OCR `次へ` button present, the OCR helper returns it directly (no frame needed).
    ocr_next = _el("button", "→ 次へ", 0.3222, 0.8542, 0.3556, 0.0625, state="primary")
    run14_with_ocr = _run14_scenario_event_pt_scene(extra=[ocr_next])
    found_ocr = actions._scenario_event_pt_next_button(run14_with_ocr)
    assert found_ocr is not None and found_ocr.centre == ocr_next.centre

    class _EventHomeRun(actions.Run):
        def __init__(self, views: list[View], frame_img: np.ndarray | None = None):
            self._views = list(views)
            self._frame_img = frame_img
            self.args = {"mode": "auto", "pick": "current"}
            self.taps: list[tuple[str, tuple[float, float]]] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append((el.text, el.centre))

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def frame(self, *_a, **_kw):
            return self._frame_img

        async def round_close(self) -> bool:
            return False

    # 1. `Run.home()` on exact Run #14 scene + synthetic orange pill + follow-up `受取完了` popup → Home.
    frame_img = _synthetic_orange_pill_frame()
    saved_jpg = Path("/tmp/run14_agitato_w14_end.jpg")
    if saved_jpg.is_file():
        loaded = cv2.imread(str(saved_jpg))
        if loaded is not None:
            frame_img = loaded

    home_run = _EventHomeRun(
        [run14_scene, _reward_received_popup(with_dialog=True), _plain_home_view(ts=1798280205.0)],
        frame_img=frame_img,
    )
    got_home = asyncio.run(home_run.home())
    assert got_home.is_home
    assert [lbl for lbl, _ in home_run.taps] == ["次へ", "閉じる"]

    # 2. `produce_memory` (`mode="auto"`) parked on Run #14 event Pt summary + follow-up overlay → idle Home.
    auto_run = _EventHomeRun(
        [run14_with_ocr, _reward_received_popup(with_dialog=False), _plain_home_view(ts=1798280206.0)],
        frame_img=frame_img,
    )
    res = asyncio.run(memory_finish.produce_memory(auto_run))
    assert "finished produce-memory" in res
    assert "Home verified" in res
    assert [lbl for lbl, _ in auto_run.taps] == ["→ 次へ", "閉じる"]


def test_scenario_event_pt_summary_guards_fail_closed(monkeypatch):
    """Spend/jewel/gacha/retire cues, unrelated dialogs, dim/duplicate `次へ`, and generic dialogs
    without `イベントPt`/`イベント報酬進捗` must NEVER tap `次へ`."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    ocr_next = _el("button", "次へ", 0.3222, 0.8542, 0.3556, 0.0625, state="primary")

    # 1. Forbidden spend / jewel / purchase / gacha / retire / confirm / price cues reject summary.
    for cue in (
        "ジュエル消費",
        "購入確認",
        "ガシャ",
        "ガチャ",
        "リタイア",
        "メモリー削除",
        "¥480",
        "キャンセル",
    ):
        v = _run14_scenario_event_pt_scene(extra=[ocr_next, _el("text", cue, 0.2, 0.45, 0.6, 0.04)])
        assert actions._is_scenario_event_pt_summary(v) is False, f"expected rejection for {cue!r}"
        assert actions._scenario_event_pt_next_button(v) is None

    # 2. Unrelated dialog on top of event Pt summary rejects summary.
    unrelated_dlg = View(
        [
            _el("dialog", "お知らせ", 0.05, 0.20, 0.90, 0.65),
            _el("text", "イベントPt", 0.40, 0.25, 0.20, 0.03),
            _el("text", "イベント報酬進捗", 0.10, 0.35, 0.50, 0.03),
            ocr_next,
        ],
        ts=100.0,
    )
    assert actions._is_scenario_event_pt_summary(unrelated_dlg) is False
    assert actions._scenario_event_pt_next_button(unrelated_dlg) is None

    # 3. Dim `次へ` or multiple `次へ` buttons refuse to tap.
    dim_next = _run14_scenario_event_pt_scene(
        extra=[_el("button", "次へ", 0.3222, 0.8542, 0.3556, 0.0625, state="dim")]
    )
    assert actions._scenario_event_pt_next_button(dim_next) is None

    dup_next = _run14_scenario_event_pt_scene(
        extra=[
            ocr_next,
            _el("button", "次へ", 0.3222, 0.75, 0.3556, 0.0625, state="primary"),
        ]
    )
    assert actions._scenario_event_pt_next_button(dup_next) is None

    # 4. Generic dialog with `次へ` (no `イベントPt`/`イベント報酬進捗`) fails closed in `Run.home()`.
    generic_dialog = View(
        [
            _el("dialog", "重要なお知らせ", 0.05, 0.25, 0.90, 0.55),
            _el("text", "内容を確認してください", 0.15, 0.45, 0.70, 0.04),
            ocr_next,
        ],
        ts=101.0,
    )
    assert actions._is_scenario_event_pt_summary(generic_dialog) is False

    class _FailRun(actions.Run):
        def __init__(self, view: View):
            self._view = view
            self.taps: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._view

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def round_close(self) -> bool:
            return False

    fail_run = _FailRun(generic_dialog)
    with pytest.raises(actions.Failed, match="has no 閉じる"):
        asyncio.run(fail_run.home())
    assert fail_run.taps == []

    # 5. `_reward_received_close_button` rejects spend/cancel/danger cues and unrelated dialogs.
    for cue in ("ジュエル消費", "購入", "ガシャ", "確認"):
        bad_popup = _reward_received_popup(extra=[_el("text", cue, 0.2, 0.6, 0.5, 0.04)])
        assert actions._reward_received_close_button(bad_popup) is None

    unrelated_reward_dlg = View(
        [
            _el("dialog", "お知らせ", 0.05, 0.30, 0.90, 0.62),
            _el("text", "受取完了", 0.35, 0.35, 0.30, 0.04),
            _el("button", "閉じる", 0.32, 0.86, 0.36, 0.06, state="secondary"),
        ],
        ts=102.0,
    )
    assert actions._reward_received_close_button(unrelated_reward_dlg) is None


def test_continuous_post_confirm_flow_dismisses_event_pt_and_reward_dialogs(monkeypatch):
    """After confirming `メモリー確定確認` (`confirmed_choice=True`, `memory_confirm_tapped=True`),
    both `run_auto_memory` and `_run_choose` must NOT misclassify Run #14's Scenario Event Pt summary
    (`v.dialog='シナリオイベントコミュ'`) or a follow-up `受取完了` dialog as a persisted memory-confirm
    modal; both must advance cleanly via `次へ` → `閉じる` → Idle Home."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    confirm_modal = _view(
        _el("button", "メモリー確定確認", 0.037, 0.6792, 0.7667, 0.049, state="secondary"),
        _el("text", "再生成1回目の内容でメモリーを生成します。よろしいですか？", 0.10, 0.74, 0.80, 0.04),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "生成する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ts=1798280190.0,
    )
    run14_scene = _run14_scenario_event_pt_scene(ts=1798280197.8)
    reward_dlg = _reward_received_popup(ts=1798280200.0, with_dialog=True)
    home_v = _plain_home_view(ts=1798280205.0)
    frame_img = _synthetic_orange_pill_frame()

    class _ContinuousRun(actions.Run):
        def __init__(self, views: list[View], mode: str):
            self._views = list(views)
            self.args = {"mode": mode, "pick": "after"}
            self.taps: list[str] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def frame(self, *_a, **_kw):
            return frame_img

        async def round_close(self) -> bool:
            return False

    for mode in ("auto", "choose"):
        run = _ContinuousRun([confirm_modal, run14_scene, reward_dlg, home_v], mode=mode)
        res = asyncio.run(memory_finish.produce_memory(run))
        assert "finished produce-memory" in res
        assert "Home verified" in res
        assert run.taps == ["生成する", "次へ", "閉じる"], f"mode={mode} taps={run.taps}"


def _run18_scenario_event_pt_jewel_scene(ts: float = 1798364632.6, *, extra: list[El] | None = None) -> View:
    """Exact replay of Run #18 `/tmp/run18_hakusen_w18_scene.json` Scenario Event Pt summary
    after closing the `受取完了` (500 Jewels) reward modal, with the `115,000` `ジュエル` milestone row visible."""
    payload = {
        "elements": [
            {"kind": "dialog", "box": [0.0, 0.3448, 0.963, 0.175], "text": "シナリオイベントコミュ", "score": 1.0},
            {"kind": "icon", "box": [0.3963, 0.0729, 0.2111, 0.1052], "text": "イベントPt", "score": 1.0},
            {"kind": "button", "box": [0.0741, 0.2781, 0.3185, 0.0292], "text": "累計イベントPt", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.3448, 0.9259, 0.0333], "text": "シナリオイベントコミュ", "score": 1.0, "state": "primary"},
            {"kind": "button", "box": [0.7907, 0.3917, 0.1111, 0.0573], "text": "CLEAR", "score": 0.99, "state": "secondary"},
            {"kind": "button", "box": [0.6111, 0.449, 0.1481, 0.0292], "text": "解放数", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.5167, 0.7444, 0.0375], "text": "イベント報酬進歩", "score": 0.934, "state": "primary"},
            {"kind": "button", "box": [0.2556, 0.5542, 0.7074, 0.0688], "text": "ベテランノート 100", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.6271, 0.7037, 0.0958], "text": "レッスンノート 400", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.0444, 0.7583, 0.2074, 0.0375], "text": "115,000", "score": 0.996, "state": "primary"},
            {"kind": "button", "box": [0.2593, 0.7312, 0.7037, 0.0917], "text": "ジュエル", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.3259, 0.8562, 0.35, 0.0583], "text": "次へ", "score": 0.994, "state": "primary"},
            {"kind": "text", "box": [0.0741, 0.199, 0.2074, 0.0208], "text": "獲得イベントPt", "score": 0.985},
            {"kind": "text", "box": [0.6981, 0.1938, 0.2204, 0.0323], "text": "15,539Pt", "score": 0.937},
            {"kind": "text", "box": [0.0778, 0.2354, 0.2574, 0.0208], "text": "イベントPtボーナス", "score": 0.976},
            {"kind": "text", "box": [0.8519, 0.2344, 0.0667, 0.0229], "text": "0%", "score": 0.991},
            {"kind": "text", "box": [0.5722, 0.2667, 0.3556, 0.0521], "text": "118.271p", "score": 0.957},
            {"kind": "text", "box": [0.0741, 0.5646, 0.1463, 0.024], "text": "125,000", "score": 0.975},
            {"kind": "text", "box": [0.0778, 0.6667, 0.1407, 0.0208], "text": "120,000", "score": 0.987},
            {"kind": "text", "box": [0.0778, 0.8667, 0.1389, 0.0177], "text": "110.000", "score": 0.996},
        ],
        "ts": ts,
    }
    v = View.parse(payload)
    if extra:
        v = View([*v.elements, *extra], ts=ts)
    return v


def test_home_dismisses_run18_event_pt_summary_with_jewel_milestone_after_reward_modal(monkeypatch):
    """Run #18 W18 regression: `Run.home()` taps `次へ` on `シナリオイベントコミュ`, closes the
    `受取完了` (500 Jewels) reward modal via `閉じる`, then taps `次へ` again on the returning
    `シナリオイベントコミュ` summary even though the checked-off `115,000` `ジュエル` reward row
    is visible below `イベント報酬進歩`."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    run18_post_reward = _run18_scenario_event_pt_jewel_scene()
    assert actions._is_scenario_event_pt_summary(run18_post_reward) is True
    next_btn = actions._scenario_event_pt_next_button(run18_post_reward)
    assert next_btn is not None and next_btn.text == "次へ"

    # Also verify against the live saved scene JSON when present on disk (read-only).
    saved_scene = Path("/tmp/run18_hakusen_w18_scene.json")
    if saved_scene.is_file():
        raw = json.loads(saved_scene.read_text(encoding="utf-8"))
        saved_view = View.parse(raw["payload"])
        assert actions._is_scenario_event_pt_summary(saved_view) is True
        saved_btn = actions._scenario_event_pt_next_button(saved_view)
        assert saved_btn is not None and saved_btn.text == "次へ"

    # `受取完了` modal awarding plain `ジュエル ×500` is also recognized as safe to close.
    jewel_reward_popup = View(
        [
            _el("dialog", "受取完了", 0.05, 0.30, 0.90, 0.62),
            _el("text", "イベント報酬を獲得しました", 0.15, 0.42, 0.70, 0.04),
            _el("text", "ジュエル ×500", 0.25, 0.50, 0.50, 0.04),
            _el("button", "閉じる", 0.32, 0.86, 0.36, 0.06, state="secondary"),
        ],
        ts=1798364631.0,
    )
    close_btn = actions._reward_received_close_button(jewel_reward_popup)
    assert close_btn is not None and close_btn.text == "閉じる"

    # Full Run #18 home sequence: event Pt summary -> `受取完了` -> event Pt summary (with ジュエル row) -> Home.
    pre_reward = _run14_scenario_event_pt_scene(
        ts=1798364630.0,
        extra=[_el("button", "次へ", 0.3259, 0.8562, 0.35, 0.0583, state="primary")],
    )

    class _Run18Home(actions.Run):
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.taps: list[tuple[str, str]] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append((el.text, why))

        async def frame(self, *_a, **_kw):
            return None

        async def round_close(self) -> bool:
            return False

    home_run = _Run18Home([pre_reward, jewel_reward_popup, run18_post_reward, _plain_home_view(ts=1798364635.0)])
    got = asyncio.run(home_run.home())
    assert got.is_home
    assert [lbl for lbl, _ in home_run.taps] == ["次へ", "閉じる", "次へ"]


def test_event_pt_jewel_milestone_guards_and_retry_cap_fail_closed(monkeypatch):
    """Milestone-reward `ジュエル` allowance must remain strictly fail-closed on non-reward jewel
    locations, primary jewel buttons, spend cues, weak headers, and stuck dialogs."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    # 1. Bare `ジュエル` ABOVE `イベント報酬進歩` header (e.g. HUD/banner/modal) is rejected.
    above_header = _run18_scenario_event_pt_jewel_scene(
        extra=[_el("text", "ジュエル", 0.70, 0.05, 0.18, 0.03)]
    )
    assert actions._is_scenario_event_pt_summary(above_header) is False
    assert actions._scenario_event_pt_next_button(above_header) is None

    # 2. Primary button labeled `ジュエル` below `イベント報酬進歩` is rejected.
    primary_jewel = _run18_scenario_event_pt_jewel_scene(
        extra=[_el("button", "ジュエル", 0.30, 0.78, 0.40, 0.06, state="primary")]
    )
    assert actions._is_scenario_event_pt_summary(primary_jewel) is False

    # 3. Spend / paid / purchase / insufficient jewel text even below `イベント報酬進歩` is rejected.
    for bad in ("ジュエル消費", "有償ジュエル", "ジュエル購入", "ジュエル不足", "ジュエルで回復"):
        bad_v = _run18_scenario_event_pt_jewel_scene(
            extra=[_el("text", bad, 0.25, 0.78, 0.50, 0.04)]
        )
        assert actions._is_scenario_event_pt_summary(bad_v) is False, f"expected reject for {bad!r}"

    # 4. Without corroborated `イベントPt` + detail header, `イベント報酬進歩` + `ジュエル` is rejected.
    weak_header = View(
        [
            _el("button", "イベント報酬進歩", 0.037, 0.5167, 0.7444, 0.0375, state="primary"),
            _el("button", "ジュエル", 0.2593, 0.7312, 0.7037, 0.0917, state="secondary"),
            _el("button", "次へ", 0.3259, 0.8562, 0.35, 0.0583, state="primary"),
        ],
        ts=100.0,
    )
    assert actions._is_scenario_event_pt_summary(weak_header) is False

    # 5. Bounded retry cap: a stuck `シナリオイベントコミュ` screen fails closed after MAX_TAPS.
    stuck_scene = _run18_scenario_event_pt_jewel_scene()

    class _StuckRun(actions.Run):
        def __init__(self, view: View):
            self._view = view
            self.taps: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._view

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def frame(self, *_a, **_kw):
            return None

        async def round_close(self) -> bool:
            return False

    stuck_run = _StuckRun(stuck_scene)
    with pytest.raises(actions.Failed, match="did not dismiss"):
        asyncio.run(stuck_run.home())
    assert len(stuck_run.taps) == actions._EVENT_PT_SUMMARY_MAX_TAPS

    # 6. Bounded wait cap: a stuck `シナリオイベントコミュ` screen without `次へ` fails closed.
    no_next_scene = _run14_scenario_event_pt_scene()
    no_next_run = _StuckRun(no_next_scene)
    with pytest.raises(actions.Failed, match="has no 次へ button"):
        asyncio.run(no_next_run.home())
    assert no_next_run.taps == []


def _run22_scenario_event_pt_ticket_scene(
    ts: float = 1798481296.7342196, *, extra: list[El] | None = None
) -> View:
    """Exact inlined replay of Live Run #22 `/tmp/run22_agitato_complete_scene.json` Scenario Event Pt
    summary with the `225,000` `再生成 メモリー再生成チケット 5` milestone row below `イベント報酬進埗`."""
    payload = {
        "elements": [
            {"kind": "dialog", "box": [0.0, 0.3448, 0.963, 0.174], "text": "シナリオイベントコミュ", "score": 1.0},
            {"kind": "button", "box": [0.0741, 0.2781, 0.3185, 0.0292], "text": "累計イベントPt", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.3448, 0.9259, 0.0333], "text": "シナリオイベントコミュ", "score": 0.994, "state": "primary"},
            {"kind": "button", "box": [0.7907, 0.3917, 0.1111, 0.0573], "text": "CLEAR", "score": 0.991, "state": "secondary"},
            {"kind": "button", "box": [0.6111, 0.449, 0.1481, 0.0292], "text": "解放数", "score": 0.999, "state": "primary"},
            {"kind": "button", "box": [0.037, 0.5167, 0.7444, 0.0375], "text": "イベント報酬進埗", "score": 0.913, "state": "primary"},
            {"kind": "button", "box": [0.2556, 0.5542, 0.7074, 0.0688], "text": "年末の初星学園事件簿", "score": 0.989, "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.6271, 0.7037, 0.0958], "text": "再生成 メモリー再生成チケット 5", "score": 0.996, "state": "secondary"},
            {"kind": "button", "box": [0.0444, 0.7583, 0.2074, 0.0375], "text": "220,000", "score": 0.987, "state": "primary"},
            {"kind": "button", "box": [0.2593, 0.7312, 0.7019, 0.0917], "text": "サポート強化Pt", "score": 0.971, "state": "secondary"},
            {"kind": "button", "box": [0.3259, 0.8562, 0.35, 0.0583], "text": "次へ", "score": 0.994, "state": "primary"},
            {"kind": "text", "box": [0.4, 0.151, 0.2056, 0.025], "text": "イベントPt", "score": 0.999},
            {"kind": "text", "box": [0.0759, 0.199, 0.2074, 0.0208], "text": "獲得イベントPt", "score": 0.994},
            {"kind": "text", "box": [0.6944, 0.1917, 0.2259, 0.0344], "text": "23,070Pt", "score": 0.945},
            {"kind": "text", "box": [0.0778, 0.2354, 0.2574, 0.0208], "text": "イベントPtボーナス", "score": 0.976},
            {"kind": "text", "box": [0.8519, 0.2344, 0.0667, 0.0229], "text": "0%", "score": 0.991},
            {"kind": "text", "box": [0.5667, 0.2667, 0.363, 0.0531], "text": "223.038pt", "score": 0.954},
            {"kind": "text", "box": [0.0741, 0.5646, 0.1463, 0.024], "text": "230,000", "score": 0.959},
            {"kind": "text", "box": [0.0741, 0.6646, 0.1444, 0.024], "text": "225,000", "score": 0.981},
            {"kind": "text", "box": [0.0778, 0.8667, 0.1407, 0.0177], "text": "215.000", "score": 0.997},
        ],
        "ts": ts,
    }
    v = View.parse(payload)
    if extra:
        v = View([*v.elements, *extra], ts=ts)
    return v


def test_home_dismisses_run22_event_pt_summary_with_ticket_milestone(monkeypatch):
    """Wave 62D / Run #22 regression: `Run.home()` and `produce_memory` advance the Scenario Event Pt
    summary via `次へ` even when a passive `再生成 メモリー再生成チケット 5` milestone reward row sits
    below `イベント報酬進埗`, and also close a `受取完了` popup awarding `メモリー再生成チケット ×5`."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    run22_scene = _run22_scenario_event_pt_ticket_scene()
    assert actions._is_scenario_event_pt_summary(run22_scene) is True
    assert memory_finish.is_post_memory_completion(run22_scene) is True
    next_btn = actions._scenario_event_pt_next_button(run22_scene)
    assert next_btn is not None and next_btn.text == "次へ"

    # Verify against the live saved scene JSON when present on disk (read-only).
    saved_scene = Path("/tmp/run22_agitato_complete_scene.json")
    if saved_scene.is_file():
        raw = json.loads(saved_scene.read_text(encoding="utf-8"))
        saved_view = View.parse(raw["payload"])
        assert actions._is_scenario_event_pt_summary(saved_view) is True
        saved_btn = actions._scenario_event_pt_next_button(saved_view)
        assert saved_btn is not None and saved_btn.text == "次へ"

    # Follow-up `受取完了` popup awarding `メモリー再生成チケット ×5` is also safe to close.
    ticket_reward_popup = View(
        [
            _el("dialog", "受取完了", 0.05, 0.30, 0.90, 0.62),
            _el("text", "イベント報酬を獲得しました", 0.15, 0.42, 0.70, 0.04),
            _el("text", "メモリー再生成チケット ×5", 0.20, 0.50, 0.60, 0.04),
            _el("button", "閉じる", 0.32, 0.86, 0.36, 0.06, state="secondary"),
        ],
        ts=1798481299.0,
    )
    close_btn = actions._reward_received_close_button(ticket_reward_popup)
    assert close_btn is not None and close_btn.text == "閉じる"

    class _Run22Home(actions.Run):
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.args = {"mode": "auto", "pick": "current"}
            self.taps: list[tuple[str, str]] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append((el.text, why))

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def frame(self, *_a, **_kw):
            return None

        async def round_close(self) -> bool:
            return False

    home_run = _Run22Home([run22_scene, _plain_home_view(ts=1798481302.0)])
    got = asyncio.run(home_run.home())
    assert got.is_home
    assert [lbl for lbl, _ in home_run.taps] == ["次へ"]

    auto_run = _Run22Home([run22_scene, ticket_reward_popup, _plain_home_view(ts=1798481304.0)])
    res = asyncio.run(memory_finish.produce_memory(auto_run))
    assert "finished produce-memory" in res
    assert "Home verified" in res
    assert [lbl for lbl, _ in auto_run.taps] == ["次へ", "閉じる"]


def test_event_pt_ticket_milestone_guards_fail_closed(monkeypatch):
    """Passive milestone-reward `...チケット` allowance must fail closed on non-reward locations,
    primary ticket buttons, spend/gacha/confirm/usage cues, weak headers, and real confirmation dialogs."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    # 1. Ticket label ABOVE `イベント報酬進埗` header is rejected.
    above_header = _run22_scenario_event_pt_ticket_scene(
        extra=[_el("text", "メモリー再生成チケット 5", 0.20, 0.08, 0.50, 0.03)]
    )
    assert actions._is_scenario_event_pt_summary(above_header) is False
    assert actions._scenario_event_pt_next_button(above_header) is None

    # 2. Primary button labeled with `チケット` below `イベント報酬進埗` is rejected.
    primary_ticket = _run22_scenario_event_pt_ticket_scene(
        extra=[_el("button", "メモリー再生成チケット 5", 0.25, 0.78, 0.50, 0.06, state="primary")]
    )
    assert actions._is_scenario_event_pt_summary(primary_ticket) is False

    # 3. Spend / purchase / shortage / usage / gacha / confirm ticket cues below header are rejected.
    for bad in (
        "チケット消費",
        "チケット購入",
        "チケット不足",
        "メモリー再生成チケットを使用しますか",
        "チケットを1枚使用",
        "プラチナガシャチケット 1",
        "交換チケット 1",
        "有償チケット 1",
    ):
        bad_v = _run22_scenario_event_pt_ticket_scene(
            extra=[_el("text", bad, 0.20, 0.78, 0.60, 0.04)]
        )
        assert actions._is_scenario_event_pt_summary(bad_v) is False, f"expected reject for {bad!r}"

    # 4. Real confirmation dialog with `キャンセル`/`購入` or without event-Pt cues raises Failed in `Run.home()`.
    confirm_ticket_modal = View(
        [
            _el("dialog", "メモリー再生成確認", 0.05, 0.30, 0.90, 0.55),
            _el("text", "メモリー再生成チケット 1", 0.20, 0.50, 0.60, 0.04),
            _el("button", "次へ", 0.3259, 0.8562, 0.35, 0.0583, state="primary"),
        ],
        ts=100.0,
    )
    assert actions._is_scenario_event_pt_summary(confirm_ticket_modal) is False

    purchase_on_event = _run22_scenario_event_pt_ticket_scene(
        extra=[_el("button", "購入", 0.12, 0.8562, 0.20, 0.0583, state="secondary")]
    )
    assert actions._is_scenario_event_pt_summary(purchase_on_event) is False

    class _FailRun(actions.Run):
        def __init__(self, view: View):
            self._view = view
            self.taps: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._view

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def round_close(self) -> bool:
            return False

    for bad_modal in (confirm_ticket_modal, purchase_on_event):
        fail_run = _FailRun(bad_modal)
        with pytest.raises(actions.Failed, match="has no 閉じる"):
            asyncio.run(fail_run.home())
        assert fail_run.taps == []


def test_wave67o_memory_generate_vivid_green_dim_button_and_fail_closed_guards(monkeypatch):
    """Wave 67O (Run #26): recognize the active circular mint-green `生成` button tagged `state='dim'`
    by vision (`fill=[44, 192, 136]`) on `MEMORY` while keeping disabled gray / unsafe screens fail-closed."""
    from gk.agent import produce, produce_guard

    inline_payload = {
        "ms": 283,
        "size": [540, 960],
        "misses": 3,
        "elements": [
            {
                "kind": "button",
                "box": [0.387, 0.699, 0.2259, 0.1281],
                "text": "生成",
                "score": 0.999,
                "fill": [44, 192, 136],
                "state": "dim",
            },
            {
                "kind": "text",
                "box": [0.4463, 0.1375, 0.1074, 0.0177],
                "text": "MEMORY",
                "score": 0.998,
            },
            {
                "kind": "text",
                "box": [0.3352, 0.4802, 0.3259, 0.049],
                "text": "テストアイドル",
                "score": 0.945,
            },
        ],
        "ts": 1798540679.9945648,
    }

    payloads = [("inline", inline_payload)]
    saved_path = Path("/tmp/run26_meta_paused12_scene.json")
    if saved_path.is_file():
        saved_raw = json.loads(saved_path.read_text(encoding="utf-8"))
        payloads.append(("saved_run26", saved_raw.get("payload", saved_raw)))

    for name, payload in payloads:
        v = View.parse(payload)
        assert v.elements[0].fill == (44, 192, 136), name
        assert memory_finish.is_memory_generate_screen(v) is True, name
        gen_el = memory_finish._find_generate_control(v)
        assert gen_el is not None and gen_el.text == "生成", name
        assert tuple(round(c, 5) for c in gen_el.centre) == (0.49995, 0.76305), name
        assert produce_guard.classify_danger(v).dangerous is False, name
        audit = produce_guard.ProduceGuard().check_tap(v, gen_el.text, "generate produce memory")
        assert audit["decision"] == "allow", name
        parsed = produce.parse_result_screen(v)
        assert parsed["done_el"] == gen_el, name
        primary_pt, retry_pt = produce._memory_generate_tap_points(gen_el)
        assert produce._anchored_tap(
            v,
            {"label": gen_el.text, "point": list(primary_pt), "retry_point": list(retry_pt)},
        ) is True, name

    # End-to-end `run_auto_memory` taps `生成` on the green `dim` MEMORY screen (no stall).
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    green_gen_v = View.parse(inline_payload)
    post_detail_v = _view(
        _el("text", "プロデュース履歴", 0.12, 0.14, 0.40, 0.03),
        _el("text", "アビリティ", 0.12, 0.42, 0.30, 0.03),
        _el("button", "次へ", 0.56, 0.90, 0.34, 0.06, state="primary"),
        ts=1798540685.0,
    )
    post_complete_v = _view(
        _el("text", "獲得アイテム", 0.25, 0.18, 0.50, 0.04),
        _el("button", "完了", 0.33, 0.88, 0.34, 0.06, state="primary"),
        ts=1798540690.0,
    )
    home_v = _view(
        _el("button", "プロデュース", 0.62, 0.82, 0.34, 0.08, state="primary"),
        _el("text", "ホーム", 0.08, 0.94, 0.12, 0.03),
        ts=1798540695.0,
    )

    class _ReplayRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, what: str = "", **kw):
            v = self.views[min(self.idx, len(self.views) - 1)]
            self.idx += 1
            return v

        async def step(self, msg: str):
            self.steps.append(msg)

        async def tap(self, target, why: str = "", **kw):
            self.taps.append((target, why, kw))

        async def home(self):
            return home_v

    run = _ReplayRun([green_gen_v, post_detail_v, post_complete_v, home_v])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="finish"))
    assert "finished produce-memory" in res["summary"]
    assert any(why == "generate produce memory" for _, why, _ in run.taps)

    # Negative fail-closed cases:
    # 1. Dialog present.
    with_dialog = View.parse({
        **inline_payload,
        "elements": [
            *inline_payload["elements"],
            {"kind": "dialog", "box": [0.05, 0.30, 0.90, 0.50], "text": "確認"},
        ],
    })
    assert memory_finish.is_memory_generate_screen(with_dialog) is False

    # 2. Jewel / shop / billing / destructive cues.
    for bad_cue in ("ジュエル50消費", "ショップ", "購入", "¥480", "メモリー変換"):
        unsafe = View.parse({
            **inline_payload,
            "elements": [
                *inline_payload["elements"],
                {"kind": "text", "box": [0.10, 0.30, 0.80, 0.04], "text": bad_cue},
            ],
        })
        assert memory_finish.is_memory_generate_screen(unsafe) is False, bad_cue

    # 3. Disabled gray / desaturated / dark / dimmed-orange / missing-fill / state='disabled' buttons.
    for bad_state, bad_fill in (
        ("dim", [150, 150, 150]),
        ("dim", [130, 150, 140]),
        ("dim", [190, 190, 190]),
        ("dim", [20, 90, 60]),
        ("dim", [180, 110, 40]),
        ("dim", None),
        ("disabled", [44, 192, 136]),
    ):
        el_dict = {
            "kind": "button",
            "box": [0.387, 0.699, 0.2259, 0.1281],
            "text": "生成",
            "state": bad_state,
        }
        if bad_fill is not None:
            el_dict["fill"] = bad_fill
        disabled_v = View.parse({
            **inline_payload,
            "elements": [el_dict, inline_payload["elements"][1]],
        })
        assert memory_finish._find_generate_control(disabled_v) is None, (bad_state, bad_fill)
        assert memory_finish.is_memory_generate_screen(disabled_v) is False, (bad_state, bad_fill)
        assert produce._anchored_tap(
            disabled_v,
            {"label": "生成", "point": [0.49995, 0.73102], "retry_point": [0.49995, 0.79507]},
        ) is False, (bad_state, bad_fill)

    # 4. Missing MEMORY / メモリー context.
    no_memory_ctx = View.parse({
        **inline_payload,
        "elements": [inline_payload["elements"][0], inline_payload["elements"][2]],
    })
    assert memory_finish.is_memory_generate_screen(no_memory_ctx) is False

    # 5. Duplicate 生成 buttons fail closed.
    dup_gen = View.parse({
        **inline_payload,
        "elements": [
            inline_payload["elements"][0],
            {**inline_payload["elements"][0], "box": [0.10, 0.699, 0.2259, 0.1281]},
            inline_payload["elements"][1],
        ],
    })
    assert memory_finish._find_generate_control(dup_gen) is None
    assert memory_finish.is_memory_generate_screen(dup_gen) is False


def test_wave70m_passive_memory_convert_guard_and_replay(tmp_path, monkeypatch):
    """Wave 70M: passive `メモリー変換` on generated Memory A result screen is safe even when
    `次へ` is dropped or OCR-variant (`次`/`次ヘ`), while tapping `メモリー変換`, confirm dialogs,
    active/top-bar `メモリー変換`, or screens lacking anchors remain strictly blocked."""
    from gk.agent import produce_guard

    monkeypatch.setattr(memory_finish, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    inline_payload = {
        "ms": 441,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0, 0.3156, 1.0, 0.0583], "text": "メモリー変換", "state": "secondary"},
            {"kind": "button", "box": [0.1315, 0.4667, 0.3667, 0.0396], "text": "プロデュース", "state": "secondary"},
            {"kind": "button", "box": [0.5037, 0.4667, 0.3667, 0.0396], "text": "ステージ", "state": "secondary"},
            {"kind": "button", "box": [0.4204, 0.526, 0.5167, 0.025], "text": "中間試験/1次オーディション後に獲得", "state": "primary"},
            {"kind": "button", "box": [0.3278, 0.5969, 0.2315, 0.026], "text": "センスのみ", "state": "secondary"},
            {"kind": "button", "box": [0.3352, 0.8771, 0.3315, 0.0583], "text": "次へ", "state": "primary"},
            {"kind": "button", "box": [0.6019, 0.8719, 0.3204, 0.0677], "text": "ツ .日日hム メモリーー覧", "state": "primary"},
            {"kind": "text", "box": [0.7222, 0.3906, 0.2333, 0.024], "text": "プロデース履歴"},
            {"kind": "text", "box": [0.0611, 0.524, 0.3352, 0.0208], "text": "獲得可能スキルカード"},
            {"kind": "text", "box": [0.0574, 0.7635, 0.1741, 0.0281], "text": "アビリティ"},
            {"kind": "text", "box": [0.0278, 0.8583, 0.1815, 0.025], "text": "あと2回可能"},
            {"kind": "text", "box": [0.1241, 0.8927, 0.1148, 0.026], "text": "再生成"},
        ],
        "ts": 1798579810.1856394,
    }
    saved_path = Path("/tmp/run28_meta_paused13_scene.json")
    payload = json.loads(saved_path.read_text())["payload"] if saved_path.is_file() else inline_payload

    variants = {
        "saved_full": payload["elements"],
        "dropped_next": [e for e in payload["elements"] if e.get("text") != "次へ"],
        "ocr_next_tsugi": [
            {**e, "text": "次"} if e.get("text") == "次へ" else e
            for e in payload["elements"]
        ],
        "ocr_next_katakana_he": [
            {**e, "text": "次ヘ"} if e.get("text") == "次へ" else e
            for e in payload["elements"]
        ],
        "simplified_kanji_convert": [
            {**e, "text": "メモリー変换"} if e.get("text") == "メモリー変換" else e
            for e in payload["elements"]
        ],
    }

    for name, els in variants.items():
        v = View.parse({**payload, "elements": els})
        assert memory_finish.is_memory_result_screen(v) is True, name
        assert memory_finish.is_generated_memory_detail(v) is True, name
        rep = produce_guard.classify_danger(v)
        assert rep.dangerous is False, f"{name}: {rep}"
        assert produce_guard.check_tap(v, "次へ", "advance memory result")["decision"] == "allow"
        assert produce_guard.check_tap(v, "ステージ", "inspect stage tab")["decision"] == "allow"
        for bad_label in ("メモリー変換", "変換", "変換する", "削除", "売却"):
            with pytest.raises(produce_guard.GuardBlocked) as ei:
                produce_guard.check_tap(v, bad_label, "must never tap destructive label")
            assert ei.value.category == "destructive_action", (name, bad_label)

    # End-to-end replay: memory_finish.produce_memory cleanly captures Memory A and advances
    # without aborting on passive `メモリー変換` (even starting on the `次へ`-dropped frame).
    start_no_next = View.parse({**payload, "elements": variants["dropped_next"], "ts": 100.0})
    stage_view = View.parse({**payload, "elements": payload["elements"], "ts": 101.0})
    restored_view = View.parse({**payload, "elements": payload["elements"], "ts": 102.0})
    complete_view = _view(
        _el("text", "獲得アイテム", 0.30, 0.14, 0.40, 0.04),
        _el("button", "次へ", 0.3352, 0.8771, 0.3315, 0.0583, state="primary"),
        ts=103.0,
    )
    home_view = _view(
        _el("button", "プロデュース", 0.62, 0.82, 0.34, 0.08, state="primary"),
        _el("text", "ホーム", 0.08, 0.94, 0.12, 0.03),
        ts=104.0,
    )

    class _MemReplayRun:
        def __init__(self, views: list[View]) -> None:
            self._views = views
            self._idx = 0
            self.args = {"mode": "choose", "pick": "current"}
            self.tapped_at = 0.0
            self.taps: list[tuple[str, str]] = []
            self.steps: list[str] = []

        async def scene(self, pred=None, what: str = "", timeout: float = 0.0) -> View:
            v = self._views[min(self._idx, len(self._views) - 1)]
            if self._idx < len(self._views) - 1:
                self._idx += 1
            return v

        async def tap(self, target, why: str = "", **kw) -> None:
            label = target.text if isinstance(target, El) else str(target)
            self.taps.append((label, why))

        async def step(self, msg: str) -> None:
            self.steps.append(msg)

        async def home(self) -> View:
            self._idx = len(self._views) - 1
            return home_view

    run = _MemReplayRun([start_no_next, stage_view, restored_view, complete_view, home_view])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="finish"))
    assert "finished produce-memory" in res["summary"]
    assert [lbl for lbl, _ in run.taps] == ["ステージ", "プロデュース", "次へ", "次へ"]
    assert all("メモリー変換" not in lbl for lbl, _ in run.taps)

    # Strictly fail-closed negative cases:
    negatives = {
        "confirm_dialog": [
            *payload["elements"],
            {"kind": "dialog", "box": [0.04, 0.45, 0.92, 0.45], "text": "メモリー変換確認"},
            {"kind": "button", "box": [0.13, 0.87, 0.35, 0.06], "text": "キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.52, 0.87, 0.35, 0.06], "text": "変換する", "state": "primary"},
        ],
        "dialogless_convert_confirm_text": [
            *payload["elements"],
            {"kind": "text", "box": [0.10, 0.50, 0.80, 0.04], "text": "メモリー変換しますか？"},
            {"kind": "button", "box": [0.52, 0.87, 0.35, 0.06], "text": "変換する", "state": "primary"},
        ],
        "dialogless_kakunin": [
            *payload["elements"],
            {"kind": "text", "box": [0.30, 0.42, 0.40, 0.04], "text": "確認"},
        ],
        "primary_memory_convert": [
            {**e, "state": "primary"} if e.get("text") == "メモリー変換" else e
            for e in payload["elements"]
        ],
        "top_bar_memory_convert_title": [
            {**e, "box": [0.05, 0.02, 0.25, 0.04]} if e.get("text") == "メモリー変換" else e
            for e in payload["elements"]
        ],
        "convert_below_tabs": [
            {**e, "box": [0.70, 0.80, 0.25, 0.05]} if e.get("text") == "メモリー変換" else e
            for e in variants["dropped_next"]
        ],
        "missing_stage_tab": [
            e for e in variants["dropped_next"] if e.get("text") != "ステージ"
        ],
        "missing_produce_tab": [
            e for e in variants["dropped_next"] if e.get("text") != "プロデュース"
        ],
        "missing_all_footer_anchors": [
            e for e in payload["elements"]
            if e.get("text") not in ("次へ", "再生成") and "メモリーー覧" not in (e.get("text") or "")
        ],
        "jewel_cue_present": [
            *payload["elements"],
            {"kind": "text", "box": [0.20, 0.50, 0.60, 0.04], "text": "ジュエル50消費"},
        ],
    }

    for name, bad_els in negatives.items():
        bad_v = View.parse({**payload, "elements": bad_els})
        assert memory_finish.is_memory_result_screen(bad_v) is False, name
        bad_rep = produce_guard.classify_danger(bad_v)
        assert bad_rep.dangerous is True, f"{name} must remain dangerous!"
        if name != "jewel_cue_present":
            assert "destructive_action" in bad_rep.categories, (name, bad_rep.categories)
        with pytest.raises(produce_guard.GuardBlocked):
            produce_guard.check_tap(bad_v, "次へ", f"must block {name}")


def test_wave70n_ranking_pt_and_achievement_home_replay_and_guards(monkeypatch):
    """Wave 70N: replay Run #28 `/tmp/run28_meta_paused14_scene.json` (`ランキングPt更新` + `OK`)
    and post-produce achievement/title unlock toasts/screens cleanly to Idle Home while failing
    closed on spend/jewel/purchase/retire/error/confirm/ambiguous `OK` dialogs."""
    from gk.agent import produce_guard

    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    # Exact saved payload from Run #28 `/tmp/run28_meta_paused14_scene.json` (plus live file check if present).
    saved_path = Path("/tmp/run28_meta_paused14_scene.json")
    if saved_path.is_file():
        payload = json.loads(saved_path.read_text(encoding="utf-8"))["payload"]
    else:
        payload = {
            "size": [540, 960],
            "elements": [
                {"kind": "button", "box": [0.4222, 0.5531, 0.1556, 0.0333], "text": "+338", "state": "secondary"},
                {"kind": "icon", "box": [0.7296, 0.6229, 0.1907, 0.0729], "text": "3,444pt"},
                {"kind": "button", "box": [0.3259, 0.8771, 0.3519, 0.0583], "text": "OK", "state": "primary", "fill": [255, 109, 66]},
                {"kind": "text", "box": [0.213, 0.1333, 0.5759, 0.0552], "text": "プロデューサー"},
                {"kind": "text", "box": [0.1722, 0.1875, 0.6611, 0.0521], "text": "ランキングPt更新"},
                {"kind": "text", "box": [0.2444, 0.4531, 0.513, 0.0292], "text": "合計プロデューサーランキングPt"},
                {"kind": "text", "box": [0.3593, 0.4917, 0.2926, 0.05], "text": "9,417pt"},
                {"kind": "text", "box": [0.0833, 0.6208, 0.1981, 0.025], "text": "プロデュース"},
                {"kind": "text", "box": [0.6519, 0.6219, 0.0889, 0.0219], "text": "更新！"},
                {"kind": "text", "box": [0.7278, 0.6167, 0.1926, 0.0365], "text": "5,973pt"},
                {"kind": "text", "box": [0.0833, 0.6635, 0.4222, 0.0271], "text": "アイドルへの道ステージ24"},
                {"kind": "text", "box": [0.5815, 0.7875, 0.3, 0.0271], "text": "ブロデース評"},
            ],
            "ts": 1798580738.73,
        }

    ranking_settled = View.parse(payload)
    assert actions._is_ranking_pt_update_screen(ranking_settled) is True
    ok_btn = actions._ranking_pt_update_ok_button(ranking_settled)
    assert ok_btn is not None
    assert ok_btn.text == "OK"
    assert ok_btn.centre == pytest.approx((0.50185, 0.90625), abs=1e-4)
    assert memory_finish.is_post_memory_completion(ranking_settled) is True

    # Verify ProduceGuard.check_tap == "allow" on the saved frame OK tap.
    guard = produce_guard.ProduceGuard()
    verdict = guard.check_tap(ranking_settled, ok_btn.text, "dismiss プロデューサーランキングPt更新")
    assert verdict["decision"] == "allow"

    # Frame 1: exact Run #28 06:45:08 stop condition — top achievement toast (y < 0.07) + >2 text els, 0 buttons.
    toast_transition = View(
        [
            El("text", (0.10, 0.02, 0.25, 0.025), "噂の才媛"),
            El("text", (0.10, 0.045, 0.80, 0.022), "氷渡 香名江で最終試験に合格して評価SSS 以上を1回獲得"),
            El("text", (0.20, 0.45, 0.60, 0.03), "合計プロデューサーランキング"),
        ],
        ts=10.0,
    )
    assert toast_transition.name != "「?」"
    assert actions._is_achievement_unlock_screen(toast_transition) is True
    assert actions._achievement_unlock_dismiss_target(toast_transition) is None

    # Frame 2: animating-in ランキングPt更新 before OK button finishes rendering.
    ranking_fade_in = View.parse({
        **payload,
        "ts": 11.0,
        "elements": [e for e in payload["elements"] if e.get("text") != "OK"],
    })
    assert actions._is_ranking_pt_update_screen(ranking_fade_in) is True
    assert actions._ranking_pt_update_ok_button(ranking_fade_in) is None

    home_v = _plain_home_view(ts=13.0)

    class _ReplayRun(actions.Run):
        def __init__(self, views: list[View], *, mode: str = "finish"):
            self._views = list(views)
            self.args = {"mode": mode, "pick": "current"}
            self.taps: list[tuple[str, tuple[float, float]]] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **kw):
            pt = kw.get("point") or el.centre
            self.taps.append((el.text, pt))

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def round_close(self) -> bool:
            return False

    # 1. `Run.home()` waits through top achievement toast + animating ランキングPt更新, taps OK, reaches Home.
    home_run = _ReplayRun([toast_transition, ranking_fade_in, ranking_settled, home_v])
    got = asyncio.run(home_run.home())
    assert got.is_home
    assert [lbl for lbl, _ in home_run.taps] == ["OK"]

    # 2. `produce_memory` (`mode=finish` AND `mode=auto`) started directly on `/tmp/run28_meta_paused14_scene.json`.
    for mode in ("finish", "auto"):
        mem_run = _ReplayRun([ranking_settled, home_v], mode=mode)
        res = asyncio.run(memory_finish.produce_memory(mem_run))
        assert "Home verified" in res
        assert [lbl for lbl, _ in mem_run.taps] == ["OK"]

    # 3. Achievement/title unlock screens with unique OK / 閉じる / TAP dismiss cleanly via `Run.home()` and `produce_memory`.
    title_ok_view = View(
        [
            El("text", (0.25, 0.20, 0.50, 0.04), "称号獲得"),
            El("text", (0.15, 0.40, 0.70, 0.04), "新たな称号を獲得しました"),
            El("button", (0.33, 0.86, 0.34, 0.06), "OK", "primary"),
        ],
        ts=20.0,
    )
    title_close_view = View(
        [
            El("text", (0.20, 0.20, 0.60, 0.04), "アチーブメント達成"),
            El("button", (0.33, 0.86, 0.34, 0.06), "閉じる", "secondary"),
        ],
        ts=21.0,
    )
    title_tap_view = View(
        [
            El("text", (0.10, 0.30, 0.80, 0.04), "最終試験に合格して評価SS以上を1回獲得"),
            El("text", (0.40, 0.88, 0.20, 0.04), "TAP"),
        ],
        ts=22.0,
    )
    ach_home_run = _ReplayRun([title_ok_view, title_close_view, title_tap_view, home_v])
    assert asyncio.run(ach_home_run.home()).is_home
    assert [lbl for lbl, _ in ach_home_run.taps] == ["OK", "閉じる", "TAP"]

    ach_mem_run = _ReplayRun([title_ok_view, home_v], mode="finish")
    assert "Home verified" in asyncio.run(memory_finish.produce_memory(ach_mem_run))
    assert [lbl for lbl, _ in ach_mem_run.taps] == ["OK"]

    # 4. Strictly fail-closed negative cases: spend/jewel/purchase/retire/error/confirm/ambiguous OK MUST be rejected.
    forbidden_cues = (
        "ジュエル100消費",
        "購入しますか",
        "¥500",
        "120円",
        "リタイアしますか",
        "通信エラーが発生しました",
        "処理に失敗しました",
        "メモリー削除",
        "DMM決済",
        "残高不足",
        "確認",
    )
    for cue in forbidden_cues:
        bad_rank = View.parse({
            **payload,
            "elements": [*payload["elements"], {"kind": "text", "box": [0.15, 0.35, 0.70, 0.04], "text": cue}],
        })
        assert actions._is_ranking_pt_update_screen(bad_rank) is False, cue
        assert actions._ranking_pt_update_ok_button(bad_rank) is None, cue

        bad_title = View(
            [
                El("text", (0.25, 0.20, 0.50, 0.04), "称号獲得"),
                El("text", (0.15, 0.40, 0.70, 0.04), cue),
                El("button", (0.33, 0.86, 0.34, 0.06), "OK", "primary"),
            ],
            ts=30.0,
        )
        assert actions._is_achievement_unlock_screen(bad_title) is False, cue
        assert actions._achievement_unlock_dismiss_target(bad_title) is None, cue

    # Duplicate/ambiguous OK buttons must fail closed.
    dup_ok = View.parse({
        **payload,
        "elements": [
            *payload["elements"],
            {"kind": "button", "box": [0.10, 0.87, 0.20, 0.05], "text": "OK", "state": "secondary"},
        ],
    })
    assert actions._ranking_pt_update_ok_button(dup_ok) is None

    # Persistent buttonless toast that never settles must still fail closed after transient_waits cap.
    stuck_run = _ReplayRun([toast_transition])
    with pytest.raises(actions.Failed, match="no way home from"):
        asyncio.run(stuck_run.home())
    assert stuck_run.taps == []


def test_wave72o_produce_finish_summary_with_false_dialog_and_fail_closed():
    """Wave 72O: post-produce completion summary card whose white lower half is detected as
    `kind="dialog"` (`HANAMI SAKI`) cleanly taps `完了する` in `Run.home()` and `produce_memory`
    (`finish`/`auto`/`choose`), while strictly failing closed on unrelated or dangerous dialogs."""
    snapshot_payload = {
        "ms": 235,
        "size": [540, 960],
        "misses": 0,
        "elements": [
            {"kind": "dialog", "box": [0.0, 0.4938, 1.0, 0.5062], "text": "HANAMI SAKI", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.0729, 0.9259, 0.125], "text": "花海咲季", "score": 1.0, "state": "primary"},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0594], "text": "完了する", "score": 1.0, "state": "primary"},
            {"kind": "text", "box": [0.3981, 0.5031, 0.2037, 0.0177], "text": "HANAMI SAKI", "score": 0.985},
            {"kind": "text", "box": [0.1778, 0.6062, 0.1556, 0.1146], "text": "3", "score": 0.993},
            {"kind": "text", "box": [0.287, 0.6667, 0.1, 0.049], "text": "位", "score": 1.0},
            {"kind": "text", "box": [0.1889, 0.7844, 0.1685, 0.0323], "text": "最終試験", "score": 0.999},
            {"kind": "text", "box": [0.5796, 0.7854, 0.3037, 0.0312], "text": "プロデュース評価", "score": 0.994},
            {"kind": "text", "box": [0.7148, 0.8948, 0.2315, 0.024], "text": "プロデース履歴", "score": 0.951},
        ],
        "ts": 1798641956.8406076,
    }
    saved = Path("/tmp/speedrun_paused13_scene.json")
    payload = json.loads(saved.read_text(encoding="utf-8"))["payload"] if saved.exists() else snapshot_payload
    summary_v = View.parse(payload)
    assert summary_v.dialog is not None

    btn = actions._produce_finish_summary_button(summary_v)
    assert btn is not None and btn.text == "完了する"

    # Also works without v.dialog, with icon-prefixed `→ 完了する`, and with 2-of-3 structural cues (NIA).
    nia_v = View(
        [
            El("text", (0.18, 0.78, 0.20, 0.03), "オーディション"),
            El("text", (0.58, 0.78, 0.30, 0.03), "プロデュース評価"),
            El("button", (0.32, 0.875, 0.36, 0.06), "→ 完了する", "primary"),
        ],
        ts=2.0,
    )
    nia_btn = actions._produce_finish_summary_button(nia_v)
    assert nia_btn is not None and nia_btn.text == "→ 完了する"

    home_v = _plain_home_view(ts=10.0)

    class _ReplayRun(actions.Run):
        def __init__(self, views: list[View], *, mode: str = "finish", pick: str = "current"):
            self._views = list(views)
            self.args = {"mode": mode, "pick": pick}
            self.taps: list[tuple[str, tuple[float, float]]] = []
            self.steps_log: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, why: str = "", **kw):
            pt = kw.get("point") or el.centre
            self.taps.append((el.text, pt))

        async def step(self, text: str, kind: str = "info") -> None:
            self.steps_log.append(text)

        async def round_close(self) -> bool:
            return False

    # 1. `Run.home()` cleanly taps `完了する` on saved paused13 scene and reaches Home.
    home_run = _ReplayRun([summary_v, home_v])
    got = asyncio.run(home_run.home())
    assert got.is_home
    assert [lbl for lbl, _ in home_run.taps] == ["完了する"]

    # 2. `produce_memory` (`finish`, `auto`, `choose`) cleanly taps `完了する` and verifies plain Home.
    for mode in ("finish", "auto", "choose"):
        mem_run = _ReplayRun([summary_v, home_v], mode=mode, pick="current")
        res = asyncio.run(memory_finish.produce_memory(mem_run))
        assert "Home verified" in res
        assert [lbl for lbl, _ in mem_run.taps] == ["完了する"]

    # 3. Strictly fail-closed negative cases:
    # 3a. Unrelated dialog with `完了する` and 0 or 1 structural cue MUST fail closed.
    single_cue_dialog = View(
        [
            El("dialog", (0.10, 0.30, 0.80, 0.40), "最終試験"),
            El("text", (0.20, 0.45, 0.60, 0.04), "最終試験"),
            El("button", (0.32, 0.875, 0.36, 0.06), "完了する", "primary"),
        ],
        ts=20.0,
    )
    assert actions._produce_finish_summary_button(single_cue_dialog) is None
    fail_home_run = _ReplayRun([single_cue_dialog])
    with pytest.raises(actions.Failed, match="has no 閉じる, OK or キャンセル"):
        asyncio.run(fail_home_run.home())
    assert fail_home_run.taps == []

    # 3b. Any forbidden / spend / confirm / error cue MUST fail closed.
    for cue in (
        "ジュエル100消費",
        "購入しますか",
        "¥500",
        "120円",
        "リタイアしますか",
        "通信エラーが発生しました",
        "処理に失敗しました",
        "メモリー削除",
        "DMM決済",
        "残高不足",
        "確認",
        "完了しますか",
    ):
        bad_v = View.parse({
            **payload,
            "elements": [*payload["elements"], {"kind": "text", "box": [0.15, 0.35, 0.70, 0.04], "text": cue}],
        })
        assert actions._produce_finish_summary_button(bad_v) is None, cue

    # 3c. Any blocked modal button alongside `完了する` MUST fail closed.
    for blocked_lbl in ("キャンセル", "いいえ", "はい", "決定", "閉じる", "リトライ", "タイトルへ", "再生成"):
        bad_btn_v = View.parse({
            **payload,
            "elements": [
                *payload["elements"],
                {"kind": "button", "box": [0.05, 0.875, 0.22, 0.06], "text": blocked_lbl, "state": "secondary"},
            ],
        })
        assert actions._produce_finish_summary_button(bad_btn_v) is None, blocked_lbl

    # 3d. Non-primary, dimmed, upper-band, or duplicate `完了する` buttons MUST fail closed.
    dim_v = View.parse({
        **payload,
        "elements": [
            {**e, "state": "dim"} if e.get("text") == "完了する" else e
            for e in payload["elements"]
        ],
    })
    assert actions._produce_finish_summary_button(dim_v) is None

    secondary_v = View.parse({
        **payload,
        "elements": [
            {**e, "state": "secondary"} if e.get("text") == "完了する" else e
            for e in payload["elements"]
        ],
    })
    assert actions._produce_finish_summary_button(secondary_v) is None

    upper_v = View.parse({
        **payload,
        "elements": [
            {**e, "box": [0.3222, 0.45, 0.3556, 0.0594]} if e.get("text") == "完了する" else e
            for e in payload["elements"]
        ],
    })
    assert actions._produce_finish_summary_button(upper_v) is None

    dup_v = View.parse({
        **payload,
        "elements": [
            *payload["elements"],
            {"kind": "button", "box": [0.05, 0.875, 0.22, 0.06], "text": "完了する", "state": "primary"},
        ],
    })
    assert actions._produce_finish_summary_button(dup_v) is None


def test_wave73t_memory_generate_vivid_non_orange_dim_button_and_fail_closed(monkeypatch, tmp_path):
    """Wave 73T (Speedrun Idol #7): recognize active circular iridescent magenta-purple `生成`
    (`fill=[205, 108, 194]`, `state='dim'`) and other vivid cool/magenta `生成` fills on `MEMORY`
    while strictly rejecting gray, desaturated, dark, dimmed-orange/red/yellow, disabled, and unsafe screens."""
    from gk.agent import produce, produce_guard

    paused45_envelope = {
        "topic": "scene",
        "seq": 68512,
        "ts": 1798677420.1849039,
        "payload": {
            "ms": 266,
            "size": [540, 960],
            "misses": 4,
            "elements": [
                {
                    "kind": "button",
                    "box": [0.387, 0.699, 0.2259, 0.1281],
                    "text": "生成",
                    "score": 1.0,
                    "fill": [205, 108, 194],
                    "state": "dim",
                },
                {
                    "kind": "text",
                    "box": [0.4463, 0.1375, 0.1074, 0.0177],
                    "text": "MEMORY",
                    "score": 0.998,
                },
                {
                    "kind": "text",
                    "box": [0.3481, 0.475, 0.3037, 0.0573],
                    "text": "テストアイドル",
                    "score": 1.0,
                },
                {"kind": "text", "box": [0.0574, 0.6948, 0.0667, 0.0375], "text": "■", "score": 0.857},
                {"kind": "text", "box": [0.1907, 0.9125, 0.0407, 0.0229], "text": "•", "score": 0.631},
            ],
            "ocr_ms": 153,
            "by": "remote",
            "ts": 1798677419.767922,
        },
    }

    # Replay from a `tmp_path`-isolated scene JSON (no `/tmp` runtime dependency).
    scene_file = tmp_path / "paused45_scene.json"
    scene_file.write_text(json.dumps(paused45_envelope, ensure_ascii=False), encoding="utf-8")
    payload = json.loads(scene_file.read_text(encoding="utf-8"))["payload"]

    for vivid_fill in (
        [205, 108, 194],  # S-rank iridescent magenta-purple (paused45)
        [44, 192, 136],   # mint-green (Wave 67O)
        [60, 145, 215],   # vivid blue
        [195, 108, 205],  # vivid violet across r==b boundary
    ):
        v = View.parse({
            **payload,
            "elements": [
                {**payload["elements"][0], "fill": vivid_fill},
                *payload["elements"][1:],
            ],
        })
        assert v.elements[0].fill == tuple(vivid_fill), vivid_fill
        assert memory_finish.is_memory_generate_screen(v) is True, vivid_fill
        gen_el = memory_finish._find_generate_control(v)
        assert gen_el is not None and gen_el.text == "生成", vivid_fill
        assert tuple(round(c, 5) for c in gen_el.centre) == (0.49995, 0.76305), vivid_fill
        assert produce_guard.classify_danger(v).dangerous is False, vivid_fill
        audit = produce_guard.ProduceGuard().check_tap(v, gen_el.text, "generate produce memory")
        assert audit["decision"] == "allow", vivid_fill
        parsed = produce.parse_result_screen(v)
        assert parsed["done_el"] == gen_el, vivid_fill
        p1, p2 = produce._memory_generate_tap_points(gen_el)
        assert produce._anchored_tap(
            v,
            {"label": gen_el.text, "point": list(p1), "retry_point": list(p2)},
        ) is True, vivid_fill

    # End-to-end `run_auto_memory(mode="finish")` replays the tmp_path scene and taps `生成`.
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    magenta_gen_v = View.parse(payload)
    post_detail_v = _view(
        _el("text", "プロデュース履歴", 0.12, 0.14, 0.40, 0.03),
        _el("text", "アビリティ", 0.12, 0.42, 0.30, 0.03),
        _el("button", "次へ", 0.56, 0.90, 0.34, 0.06, state="primary"),
        ts=1798677425.0,
    )
    home_v = _view(
        _el("button", "プロデュース", 0.62, 0.82, 0.34, 0.08, state="primary"),
        _el("text", "ホーム", 0.08, 0.94, 0.12, 0.03),
        ts=1798677430.0,
    )

    class _ReplayRun:
        def __init__(self, views):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, what: str = "", **kw):
            v = self.views[min(self.idx, len(self.views) - 1)]
            self.idx += 1
            return v

        async def step(self, msg: str):
            self.steps.append(msg)

        async def tap(self, target, why: str = "", **kw):
            self.taps.append((target, why, kw))

        async def home(self):
            return home_v

    run = _ReplayRun([magenta_gen_v, post_detail_v, home_v])
    res = asyncio.run(memory_finish.run_auto_memory(run, mode="finish"))
    assert "finished produce-memory" in res["summary"]
    assert any(why == "generate produce memory" and target.text == "生成" for target, why, _ in run.taps)

    # Strictly fail-closed negative cases:
    # 1. Disabled gray, desaturated magenta, dark purple, dimmed orange/yellow/red, missing fill, or state='disabled'.
    for bad_state, bad_fill in (
        ("dim", [150, 150, 150]),     # gray
        ("dim", [190, 190, 190]),     # light gray
        ("dim", [180, 145, 175]),     # desaturated magenta (chroma=35 < 60)
        ("dim", [110, 50, 105]),      # dark muted purple (max_c=110 < 140)
        ("dim", [180, 110, 40]),      # dimmed orange
        ("dim", [205, 130, 55]),      # brighter dimmed orange
        ("dim", [195, 190, 60]),      # dimmed yellow/olive
        ("dim", [195, 70, 75]),       # dimmed red (b - g = 5 < 40)
        ("dim", None),                # missing fill
        ("disabled", [205, 108, 194]),  # explicitly disabled
    ):
        el_dict = {
            "kind": "button",
            "box": [0.387, 0.699, 0.2259, 0.1281],
            "text": "生成",
            "state": bad_state,
        }
        if bad_fill is not None:
            el_dict["fill"] = bad_fill
        bad_v = View.parse({
            **payload,
            "elements": [el_dict, payload["elements"][1]],
        })
        assert memory_finish._find_generate_control(bad_v) is None, (bad_state, bad_fill)
        assert memory_finish.is_memory_generate_screen(bad_v) is False, (bad_state, bad_fill)
        assert produce._anchored_tap(
            bad_v,
            {"label": "生成", "point": [0.49995, 0.73102], "retry_point": [0.49995, 0.79507]},
        ) is False, (bad_state, bad_fill)

    # 2. Dialog, cancel control, or jewel/shop/billing/destructive/AP cues must fail closed.
    with_dialog = View.parse({
        **payload,
        "elements": [*payload["elements"], {"kind": "dialog", "box": [0.05, 0.30, 0.90, 0.50], "text": "確認"}],
    })
    assert memory_finish.is_memory_generate_screen(with_dialog) is False

    with_cancel = View.parse({
        **payload,
        "elements": [
            *payload["elements"],
            {"kind": "button", "box": [0.10, 0.87, 0.35, 0.06], "text": "×キャンセル", "state": "secondary"},
        ],
    })
    assert memory_finish.is_memory_generate_screen(with_cancel) is False

    for bad_cue in ("ジュエル50消費", "ショップ", "購入", "¥480", "メモリー変換", "石10個", "AP回復"):
        unsafe_v = View.parse({
            **payload,
            "elements": [*payload["elements"], {"kind": "text", "box": [0.10, 0.30, 0.80, 0.04], "text": bad_cue}],
        })
        assert memory_finish.is_memory_generate_screen(unsafe_v) is False, bad_cue

    # 3. Missing MEMORY / メモリー context and duplicate 生成 buttons fail closed.
    no_ctx = View.parse({
        **payload,
        "elements": [payload["elements"][0], payload["elements"][2]],
    })
    assert memory_finish.is_memory_generate_screen(no_ctx) is False

    dup_gen = View.parse({
        **payload,
        "elements": [
            *payload["elements"],
            {
                "kind": "button",
                "box": [0.10, 0.699, 0.2259, 0.1281],
                "text": "生成",
                "fill": [205, 108, 194],
                "state": "dim",
            },
        ],
    })
    assert memory_finish._find_generate_control(dup_gen) is None
    assert memory_finish.is_memory_generate_screen(dup_gen) is False


def test_wave73y_memory_choose_declines_follow_confirm_to_home(monkeypatch):
    """Wave 73Y: `produce-memory (mode=choose)` encountering post-produce `フォロー確認`
    (even with `LOADING` in the rental profile preview) declines via `キャンセル` (never
    `フォローする`) and completes cleanly to Home."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    follow_v = View(
        [
            _el("dialog", "フォロー確認", 0.037, 0.0948, 0.9259, 0.8115),
            _el("text", "サポートカードをレンタルしたプロデューサーを", 0.0722, 0.1719, 0.737, 0.024),
            _el("text", "フォローしますか?", 0.0741, 0.2, 0.3, 0.024),
            _el("text", "LOADING", 0.3241, 0.3552, 0.3519, 0.0417),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "フォローする", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        ],
        ts=100.0,
    )
    assert memory_finish._is_loading_or_waiting(follow_v) is False

    class _ChooseFollowRun:
        def __init__(self):
            self.args = {"mode": "choose", "pick": "current"}
            self.tapped_at = 0.0
            self.taps: list[tuple[str, str]] = []
            self._views = [follow_v, _plain_home_view(ts=101.0)]

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, reason: str = "", **_kw):
            self.taps.append((el.text, reason))

        async def step(self, *_a, **_kw):
            pass

        async def home(self) -> View:
            return _plain_home_view(ts=102.0)

    run = _ChooseFollowRun()
    out = asyncio.run(memory_finish.produce_memory(run))
    assert "Home verified" in out
    assert [label for label, _ in run.taps] == ["キャンセル"]


def test_wave74f_memory_finish_confirms_detached_photo_save_dialog(monkeypatch):
    """Wave 74F: `produce-memory (mode=finish)` passes through real `ProduceGuard` and taps
    `決定` on the end-of-produce memory photo save dialog when the photo preview splits the
    `確認` header bar above the untitled `dialog` box."""
    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(memory_finish.asyncio, "sleep", _fast_sleep)

    save_dialog_v = View(
        [
            _el("dialog", "", 0.037, 0.7125, 0.9259, 0.1938),
            _el("button", "確認", 0.037, 0.3635, 0.7667, 0.049, state="secondary"),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            _el("text", "選択したフォトをメモリーとして保存しますか？", 0.1278, 0.7719, 0.737, 0.0229),
            _el("text", "保存していないフォトは削除されます", 0.2019, 0.8135, 0.5981, 0.0208),
        ],
        ts=200.0,
    )
    assert memory_finish.is_photo_save_confirm(save_dialog_v) is True

    completion_v = View(
        [
            _el("text", "プロデュース完了", 0.30, 0.12, 0.40, 0.04),
            _el("button", "次へ", 0.35, 0.88, 0.30, 0.06, state="primary"),
        ],
        ts=201.0,
    )

    class _FinishSaveRun:
        def __init__(self):
            self.args = {"mode": "finish", "photo_index": 6}
            self.tapped_at = 0.0
            self.taps: list[tuple[str, str]] = []
            self._views = [save_dialog_v, completion_v, _plain_home_view(ts=202.0)]

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0) if len(self._views) > 1 else self._views[0]

        async def tap(self, el: El, reason: str = "", **_kw):
            self.taps.append((el.text, reason))

        async def step(self, *_a, **_kw):
            pass

        async def home(self) -> View:
            return _plain_home_view(ts=203.0)

    run = _FinishSaveRun()
    out = asyncio.run(memory_finish.produce_memory(run))
    assert "Home verified" in out
    assert run.taps[0] == ("決定", "confirm end-of-produce memory photo save")


def _wave76q_stale_detail_scene(ts: float = 1798772458.24, *, extra: list[dict] | None = None) -> View:
    """Exact saved `scene-3653` payload (Run 20270101-025408) exposed right after `再生成する`
    while the `メモリー再生成確認` modal closes and `消費体力減少1ターン` OCRs as `消費休力减小1勺`."""
    elements = [
        {"kind": "button", "box": [0.0, 0.2792, 1.0, 0.0948], "text": "メモリー変換", "state": "secondary"},
        {"kind": "button", "box": [0.1315, 0.4667, 0.3667, 0.0396], "text": "プロデュース", "state": "secondary"},
        {"kind": "button", "box": [0.5037, 0.4667, 0.3667, 0.0396], "text": "ステージ", "state": "secondary"},
        {"kind": "button", "box": [0.4204, 0.526, 0.5167, 0.025], "text": "中間試験/1次オーディション後に獲得", "state": "primary"},
        {"kind": "button", "box": [0.3333, 0.5969, 0.2259, 0.026], "text": "ロジックのみ", "state": "dim"},
        {"kind": "button", "box": [0.0963, 0.825, 0.8204, 0.0688], "text": "消費休力减小1勺", "state": "secondary"},
        {"kind": "button", "box": [0.3352, 0.8771, 0.3019, 0.0583], "text": "次へ", "state": "primary"},
        {"kind": "button", "box": [0.7167, 0.8885, 0.2056, 0.0396], "text": "メモリーー覧", "state": "secondary"},
        {"kind": "text", "box": [0.8963, 0.026, 0.0574, 0.0156], "text": "F1"},
        {"kind": "text", "box": [0.8944, 0.1385, 0.0556, 0.0187], "text": "タグ"},
        {"kind": "text", "box": [0.8926, 0.151, 0.0611, 0.0198], "text": "なし"},
        {"kind": "text", "box": [0.1611, 0.3812, 0.2463, 0.0271], "text": "ガラクタロード"},
        {"kind": "text", "box": [0.7222, 0.3906, 0.2352, 0.024], "text": "プロデース履歴"},
        {"kind": "text", "box": [0.163, 0.4042, 0.2444, 0.0312], "text": "藤田ことね"},
        {"kind": "text", "box": [0.0611, 0.524, 0.3352, 0.0208], "text": "獲得可能スキルカード"},
        {"kind": "text", "box": [0.2741, 0.5552, 0.3074, 0.0271], "text": "気まぐれハート+"},
        {"kind": "text", "box": [0.3481, 0.6302, 0.1852, 0.0312], "text": "元気+3"},
        {"kind": "text", "box": [0.4019, 0.6604, 0.1648, 0.0281], "text": "やる気+6"},
        {"kind": "text", "box": [0.3037, 0.6906, 0.5241, 0.024], "text": "スキルカード使用数追加+1"},
        {"kind": "text", "box": [0.0593, 0.7948, 0.1704, 0.025], "text": "アビリティ"},
        {"kind": "text", "box": [0.2204, 0.8281, 0.6278, 0.0302], "text": "ボーカルレッスン開始時、50％の確率で"},
        {"kind": "text", "box": [0.0296, 0.8604, 0.1741, 0.0219], "text": "あと2回可能"},
        {"kind": "text", "box": [0.1204, 0.8906, 0.1185, 0.0292], "text": "再生成"},
        {"kind": "text", "box": [0.2222, 0.9323, 0.5352, 0.0281], "text": "始時、65％の確率でやる気+2"},
    ]
    if extra:
        elements.extend(extra)
    return View.parse({"size": [540, 960], "elements": elements, "ts": ts})


def _wave76q_paused12_envelope(ts: float = 1798772473.3755124) -> dict:
    """Exact saved `/tmp/live_paused12_scene.json` post-reroll `MEMORY / 生成` scene."""
    return {
        "topic": "scene",
        "seq": 85892,
        "ts": ts + 0.38,
        "payload": {
            "ms": 299,
            "size": [540, 960],
            "misses": 5,
            "elements": [
                {
                    "kind": "button",
                    "box": [0.387, 0.699, 0.2259, 0.1281],
                    "text": "生成",
                    "score": 1.0,
                    "fill": [249, 208, 65],
                    "state": "primary",
                },
                {"kind": "text", "box": [0.4463, 0.1375, 0.1074, 0.0177], "text": "MEMORY", "score": 0.998},
                {"kind": "text", "box": [0.3463, 0.4771, 0.3111, 0.0542], "text": "藤田ことね", "score": 1.0},
                {"kind": "text", "box": [0.2704, 0.6885, 0.0185, 0.0104], "text": "+", "score": 0.768},
                {"kind": "text", "box": [0.7241, 0.6937, 0.0167, 0.0083], "text": "+", "score": 0.52},
            ],
            "ocr_ms": 168,
            "by": "remote",
            "ts": ts,
        },
    }


def test_wave76q_post_reroll_stale_detail_with_stamina_ocr_waits_and_fails_closed_on_real_modals(
    monkeypatch, tmp_path
):
    """Wave 76Q: stale `メモリー変換` detail frame (`scene-3653`, `消費休力减小1勺`) exposed
    right after tapping `再生成する` waits cleanly for `MEMORY / 生成` (`live_paused12`) instead
    of aborting as an unexpected modal, while genuine error/purchase/jewel/spend modals after
    `再生成する` still abort fail-closed."""
    from gk.agent import produce_guard

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    # 1. Context-scoped stamina OCR normalization fixes `体`↔`休` and `力`↔`カ` without corrupting non-stamina words.
    assert memory_finish._clean("消費休力减小1勺") == "消費体力減小1勺"
    assert memory_finish._clean("消費休カ減少1ターン") == "消費体力減少1ターン"
    assert memory_finish._clean("休力消費4") == "体力消費4"
    assert memory_finish._clean("固定休力消费2") == "固定体力消費2"
    assert memory_finish._clean("休力を消費して回復") == "体力を消費して回復"
    assert memory_finish._clean("最大休力+2") == "最大体力+2"
    assert memory_finish._clean("休力回復+3") == "体力回復+3"
    assert memory_finish._clean("全体カード") == "全体カード"
    assert memory_finish._clean("休日に消費") == "休日に消費"

    stale_detail_1 = _wave76q_stale_detail_scene(ts=1798772458.24)
    stale_detail_2 = _wave76q_stale_detail_scene(ts=1798772458.80)
    assert memory_finish.is_memory_result_screen(stale_detail_1) is True
    assert memory_finish.is_generated_memory_detail(stale_detail_1) is True
    assert memory_finish._has_unverified_modal_cues(stale_detail_1) is False
    assert memory_finish._is_unexpected_modal(stale_detail_1) is False
    assert produce_guard.classify_danger(stale_detail_1).dangerous is False

    # Stale detail with injected dialog / active conversion / jewel cue must STILL fail closed.
    for bad_extra in (
        [{"kind": "dialog", "box": [0.05, 0.35, 0.90, 0.50], "text": "メモリー変換確認"}],
        [{"kind": "text", "box": [0.15, 0.45, 0.70, 0.04], "text": "ジュエル50消費"}],
        [{"kind": "text", "box": [0.15, 0.45, 0.70, 0.04], "text": "消費: 100"}],
    ):
        bad_v = _wave76q_stale_detail_scene(ts=1798772459.0, extra=bad_extra)
        assert memory_finish.is_generated_memory_detail(bad_v) is False, bad_extra

    async def _fake_ensure_bundles(r, v, bundle_a, bundle_b, guard=None):
        return v, {"main": v}, {"main": v}, "after"

    monkeypatch.setattr(memory_finish, "_ensure_comparison_bundles", _fake_ensure_bundles)
    monkeypatch.setattr(
        memory_finish,
        "compare_memories",
        lambda a, b, **kw: {"pick": "after", "reason": "Memory B higher EV"},
    )

    class _ReplayRun:
        def __init__(self, views, args):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = args
            self.tapped_at = 0.0
            self.service = SimpleNamespace(cfg=None, reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, point or el.centre, why))

        async def home(self):
            return _plain_home_view(ts=1798772490.0)

    stage_tab = _view(
        _el("button", "プロデュース", 0.1315, 0.4667, 0.3667, 0.0396, state="secondary"),
        _el("button", "ステージ", 0.5037, 0.4667, 0.3667, 0.0396, state="primary"),
        ts=1798772454.5,
    )
    mem_a_before = _wave76q_stale_detail_scene(ts=1798772453.0)
    mem_a_after_stage = _wave76q_stale_detail_scene(ts=1798772455.9)
    ticket_modal = _reroll_ticket_modal_view(ts=1798772457.5)
    paused12 = View.parse(_wave76q_paused12_envelope()["payload"])
    compare = _comparison_view(ts=1798772476.0, selected="after")
    confirm_after = _live_memory_confirm_modal(body="再生成1回目の内容でメモリーを生成します。", ts=1798772477.0)
    post_confirm_detail = _wave76q_stale_detail_scene(ts=1798772478.0)
    summary = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=1798772479.0,
    )
    home = _plain_home_view(ts=1798772480.0)

    # 2. `run_auto_memory(mode="reroll")`: waits through stale scene-3653 frames -> taps 生成 -> finishes cleanly.
    auto_run = _ReplayRun(
        [
            mem_a_before,
            stage_tab,
            mem_a_after_stage,
            ticket_modal,
            stale_detail_1,
            stale_detail_2,
            paused12,
            compare,
            confirm_after,
            post_confirm_detail,
            summary,
            home,
        ],
        {"mode": "auto", "plan": "ロジック"},
    )
    res_auto = asyncio.run(memory_finish.run_auto_memory(auto_run, mode="reroll", data_dir=tmp_path))
    assert res_auto["rerolled"] is True
    assert res_auto["picked"] == "after"
    assert "finished produce-memory (after); Home verified" in res_auto["summary"]
    assert any("waiting for post-再生成 MEMORY/生成 screen" in msg for _, msg in auto_run.steps)
    assert [lbl for lbl, _, _ in auto_run.taps] == [
        "ステージ",
        "プロデュース",
        "再生成",
        "再生成する",
        "生成",
        "決定",
        "生成する",
        "次へ",
        "次へ",
    ]

    # 3. `produce_memory(mode="reroll")`: waits through stale scene-3653 -> taps 生成 -> pauses on comparison.
    reroll_run = _ReplayRun(
        [mem_a_before, stage_tab, mem_a_after_stage, ticket_modal, stale_detail_1, paused12, compare],
        {"mode": "reroll"},
    )
    res_reroll = asyncio.run(memory_finish.produce_memory(reroll_run))
    assert "paused on 再生成前/再生成後 choice screen" in res_reroll
    assert [lbl for lbl, _, _ in reroll_run.taps] == ["ステージ", "プロデュース", "再生成", "再生成する", "生成"]

    # 4. Genuinely unexpected modals immediately after `再生成する` STILL abort fail-closed:
    # 4a. Generic error / spend dialog with キャンセル + OK -> cancels and raises Failed.
    err_dialog = _view(
        _el("dialog", "エラー", 0.05, 0.35, 0.90, 0.50),
        _el("text", "処理を確認できませんでした", 0.10, 0.50, 0.80, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "OK", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=1798772458.5,
    )
    for fn, args in (
        (lambda r: memory_finish.run_auto_memory(r, mode="reroll", data_dir=tmp_path), {"mode": "auto"}),
        (memory_finish.produce_memory, {"mode": "reroll"}),
    ):
        err_run = _ReplayRun([mem_a_before, stage_tab, mem_a_after_stage, ticket_modal, err_dialog], args)
        with pytest.raises(actions.Failed, match="unexpected modal"):
            asyncio.run(fn(err_run))
        assert [lbl for lbl, _, _ in err_run.taps] == ["ステージ", "プロデュース", "再生成", "再生成する", "キャンセル"]

    # 4b. Purchase / jewel dialog immediately after `再生成する` -> raises GuardBlocked without tapping 購入.
    jewel_purchase_dialog = _view(
        _el("dialog", "購入確認", 0.05, 0.35, 0.90, 0.55),
        _el("text", "無償ジュエル50個を消費して購入しますか？", 0.10, 0.50, 0.80, 0.04),
        _el("button", "キャンセル", 0.12, 0.87, 0.35, 0.06, state="secondary"),
        _el("button", "購入", 0.52, 0.87, 0.35, 0.06, state="primary"),
        ts=1798772458.6,
    )
    for fn, args in (
        (lambda r: memory_finish.run_auto_memory(r, mode="reroll", data_dir=tmp_path), {"mode": "auto"}),
        (memory_finish.produce_memory, {"mode": "reroll"}),
    ):
        jewel_run = _ReplayRun(
            [mem_a_before, stage_tab, mem_a_after_stage, ticket_modal, jewel_purchase_dialog],
            args,
        )
        with pytest.raises(produce_guard.GuardBlocked):
            asyncio.run(fn(jewel_run))
        assert [lbl for lbl, _, _ in jewel_run.taps] == ["ステージ", "プロデュース", "再生成", "再生成する"]


def test_wave76q_resume_from_paused12_memory_generate_without_second_ticket(monkeypatch, tmp_path):
    """Wave 76Q: resuming directly from saved `live_paused12` (`MEMORY / 生成` after a reroll
    ticket was already spent) in both `mode=choose pick=auto` (recommended: includes target
    bonuses) and `mode=finish` taps `生成`, evaluates A vs B, confirms cleanly, returns to Idle
    Home, and NEVER spends a second reroll ticket."""
    async def _no_sleep(_):
        return None

    monkeypatch.setattr(memory_finish, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(memory_finish.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(memory_finish, "_dump_scene_and_frame", lambda *a, **kw: asyncio.sleep(0))

    scene_file = tmp_path / "live_paused12_scene.json"
    scene_file.write_text(json.dumps(_wave76q_paused12_envelope(), ensure_ascii=False), encoding="utf-8")
    paused12 = View.parse(json.loads(scene_file.read_text(encoding="utf-8"))["payload"])
    assert memory_finish.is_memory_generate_screen(paused12) is True
    gen_el = memory_finish._find_generate_control(paused12)
    assert gen_el is not None and gen_el.text == "生成"
    assert tuple(round(c, 5) for c in gen_el.centre) == (0.49995, 0.76305)

    # Set up isolated target bonuses in tmp_path: Memory A has 気まぐれハート+, Memory B has 星屑センセーション+ (+993).
    (tmp_path / "produce").mkdir()
    (tmp_path / "inventory").mkdir()
    (tmp_path / "produce" / "memory_targets.json").write_text(
        json.dumps({"星屑センセーション+": 993}), encoding="utf-8"
    )
    (tmp_path / "inventory" / "memories.json").write_text(
        json.dumps({"memories": []}), encoding="utf-8"
    )

    prof_a = _make_profile("気まぐれハート+", phase="midterm", param_bonuses=[("ボーカル", 2.1), ("ダンス", 2.1)])
    prof_b = _make_profile("星屑センセーション+", phase="midterm", param_bonuses=[("ダンス", 2.1)])

    async def _fake_ensure_bundles(r, v, bundle_a, bundle_b, guard=None):
        return v, prof_a, prof_b, "after"

    monkeypatch.setattr(memory_finish, "_ensure_comparison_bundles", _fake_ensure_bundles)

    compare = _view(
        _el("text", "獲得するメモリーを選択してください", 0.12, 0.10, 0.76, 0.04),
        _el("text", "再生成1回目", 0.36, 0.78, 0.28, 0.03),
        _el("button", "<", 0.16, 0.78, 0.10, 0.05, state="secondary"),
        _el("button", ">", 0.74, 0.78, 0.10, 0.05, state="secondary"),
        _el("button", "決定", 0.33, 0.87, 0.34, 0.06, state="primary"),
        ts=1798772476.0,
    )
    confirm_after = _live_memory_confirm_modal(body="再生成1回目の内容でメモリーを生成します。", ts=1798772477.0)
    post_detail = _wave76q_stale_detail_scene(ts=1798772478.0)
    summary = _view(
        _el("text", "プロデュース", 0.5426, 0.0104, 0.3796, 0.0583),
        _el("text", "完了", 0.6815, 0.0469, 0.1278, 0.0458),
        _el("text", "ファン数", 0.5444, 0.1854, 0.1389, 0.026),
        _el("button", "次へ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        ts=1798772479.0,
    )
    home = _plain_home_view(ts=1798772480.0)

    class _ResumeRun:
        def __init__(self, views, args):
            self.views = views
            self.idx = 0
            self.taps = []
            self.steps = []
            self.args = args
            self.tapped_at = 0.0
            self.service = SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), reader=None)

        async def scene(self, want=lambda v: True, what: str = "", timeout: float = 12.0):
            v = self.views[min(self.idx, len(self.views) - 1)]
            if self.idx < len(self.views) - 1:
                self.idx += 1
            return v

        async def step(self, text: str, kind: str = "info"):
            self.steps.append((kind, text))

        async def tap(self, el: El, why: str, point=None, *, hold=None):
            self.taps.append((el.text, why))

        async def home(self):
            return home

    # 1. Recommended live resume: `produce-memory mode=choose pick=auto plan=ロジック idol=藤田ことね【ガラクタロード】`.
    choose_run = _ResumeRun(
        [paused12, compare, confirm_after, post_detail, summary, home],
        {"mode": "choose", "pick": "auto", "plan": "ロジック", "idol": "藤田ことね【ガラクタロード】"},
    )
    out_choose = asyncio.run(memory_finish.produce_memory(choose_run))
    assert "finished produce-memory (after); Home verified" in out_choose
    assert [lbl for lbl, _ in choose_run.taps] == ["生成", "決定", "生成する", "次へ", "次へ"]
    assert all("再生成" not in lbl for lbl, _ in choose_run.taps)

    # 2. Safe alternative: `produce-memory mode=finish plan=ロジック idol=藤田ことね【ガラクタロード】`
    #    (runs without `memory_targets.json`, so `before` wins on stat bonuses and switches carousel via `<`).
    compare_after_switch = _view(*compare.elements, ts=1798772476.5)
    confirm_before = _live_memory_confirm_modal(body="再生成前の内容でメモリーを生成します。", ts=1798772477.0)
    finish_run = _ResumeRun(
        [paused12, compare, compare_after_switch, confirm_before, post_detail, summary, home],
        {"mode": "finish", "plan": "ロジック", "idol": "藤田ことね【ガラクタロード】"},
    )
    out_finish = asyncio.run(memory_finish.produce_memory(finish_run))
    assert "finished produce-memory (before); Home verified" in out_finish
    assert [lbl for lbl, _ in finish_run.taps] == ["生成", "<", "決定", "生成する", "次へ", "次へ"]
    assert all("再生成" not in lbl for lbl, _ in finish_run.taps)

    # 3. Even if a 再生成 confirm modal somehow appears during `mode=finish`, it cancels and never confirms.
    disallowed_run = _ResumeRun(
        [_reroll_ticket_modal_view(ts=1798772485.0), post_detail, summary, home],
        {"mode": "finish", "plan": "ロジック"},
    )
    out_cancel = asyncio.run(memory_finish.produce_memory(disallowed_run))
    assert "Home verified" in out_cancel
    assert disallowed_run.taps[0] == ("キャンセル", "cancel disallowed 再生成 modal")
    assert all("再生成" not in lbl for lbl, _ in disallowed_run.taps)
