"""Wave 20A unit tests for plan/idol-aware simulated E[Eval] memory evaluation in `memory_finish.py`."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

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
