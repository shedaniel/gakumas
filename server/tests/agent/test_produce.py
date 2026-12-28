"""Unit tests for M4 定期公演『初』 レジェンド produce controller (`gk.agent.produce`)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.agent import actions, produce
from gk.exam import produce_pick
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View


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


class FakeProduceRun:
    """Minimal async `Run` stub for `produce-scout` and `produce-play` tests."""

    def __init__(self, views: list[View], *, args: dict[str, str] | None = None, data_dir: Path | None = None):
        self.views = list(views)
        self.idx = 0
        self.args = dict(args or {})
        self.taps: list[tuple[str, str, tuple[float, float] | None]] = []
        self.drags: list[tuple[str, str, tuple[float, float], tuple[float, float]]] = []
        self.steps: list[tuple[str, str]] = []
        self.service = SimpleNamespace(cfg=SimpleNamespace(data=data_dir)) if data_dir is not None else SimpleNamespace(cfg=None)

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        v = self.views[min(self.idx, len(self.views) - 1)]
        if self.idx < len(self.views) - 1:
            self.idx += 1
        return v

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append((kind, text))

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        self.taps.append((el.text, why, point or el.centre))

    async def drag(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        why: str,
        *,
        label: str = "",
        steps: int = 12,
        duration: float = 0.22,
        hold: float = 0.04,
    ) -> None:
        self.drags.append((label, why, start, end))
        self.taps.append((label, why, start))


# ───────────────────────────── screen classification (all 12+ types) ─────────────────────────────

@pytest.mark.parametrize("expected,view", [
    (
        "lobby",
        _view(
            _el("button", "プロデュース", 0.5, 0.78),
            _el("button", "ミッション", 0.8, 0.12),
            _el("button", "プレゼント", 0.8, 0.20),
        ),
    ),
    (
        "scenario_select",
        _view(
            _el("text", "シナリオ選択", 0.1, 0.04),
            _el("button", "定期公演『初』", 0.2, 0.35),
            _el("button", "レジェンド", 0.6, 0.55),
        ),
    ),
    (
        "week_schedule",
        _view(
            _el("text", "中間試験まであと4週", 0.05, 0.05),
            _el("text", "体力 32/40", 0.65, 0.05),
            _el("button", "ボーカルレッスン", 0.1, 0.72),
            _el("button", "休む", 0.7, 0.72),
        ),
    ),
    (
        "card_pick",
        _view(
            _el("dialog", "スキルカード獲得", 0.1, 0.10),
            _el("button", "国民的アイドル+", 0.1, 0.45),
            _el("button", "魅惑の視線+", 0.4, 0.45),
            _el("button", "アピールの基本", 0.7, 0.45),
            _el("button", "スキップ", 0.2, 0.84),
            _el("button", "再抽選", 0.6, 0.84),
        ),
    ),
    (
        "drink_pick",
        _view(
            _el("dialog", "Pドリンク獲得", 0.1, 0.10),
            _el("button", "ブーストエキス", 0.1, 0.45),
            _el("button", "センブリソーダ", 0.4, 0.45),
            _el("button", "初星水", 0.7, 0.45),
            _el("button", "スキップ", 0.4, 0.84),
        ),
    ),
    (
        "consult",
        _view(
            _el("text", "相談", 0.05, 0.04),
            _el("text", "所持Pポイント 240", 0.6, 0.04),
            _el("button", "スキルカード強化", 0.1, 0.60),
            _el("button", "スキルカード削除", 0.5, 0.60),
            _el("button", "Pドリンク購入", 0.1, 0.70),
            _el("button", "相談を終了", 0.6, 0.88),
        ),
    ),
    (
        "upgrade_pick",
        _view(
            _el("text", "スキルカード強化", 0.1, 0.05),
            _el("text", "強化するスキルカードを選択", 0.1, 0.12),
            _el("button", "アピールの基本", 0.1, 0.40),
            _el("button", "ポーズの基本", 0.5, 0.40),
            _el("button", "強化する", 0.4, 0.85),
        ),
    ),
    (
        "delete_pick",
        _view(
            _el("text", "スキルカード削除", 0.1, 0.05),
            _el("text", "削除するスキルカードを選択", 0.1, 0.12),
            _el("button", "アピールの基本", 0.1, 0.40),
            _el("button", "ポーズの基本", 0.5, 0.40),
            _el("button", "削除する", 0.4, 0.85),
        ),
    ),
    (
        "event_choice",
        _view(
            _el("button", "スキップ", 0.82, 0.04),
            _el("button", "早送り", 0.66, 0.04),
            _el("button", "体力+10 休んで整える", 0.2, 0.45),
            _el("button", "Vo+30 自主練習する", 0.2, 0.58),
        ),
    ),
    (
        "lesson_or_exam",
        _view(
            _el("text", "残りターン 8", 0.05, 0.05),
            _el("text", "スコア 1250", 0.4, 0.08),
            _el("button", "SKIP", 0.84, 0.58),
        ),
    ),
    (
        "result",
        _view(
            _el("text", "プロデュース完了", 0.2, 0.08),
            _el("text", "最終評価 S+", 0.2, 0.30),
            _el("text", "総合評価 18420", 0.2, 0.40),
            _el("text", "メモリー生成", 0.2, 0.55),
            _el("button", "完了", 0.35, 0.86),
        ),
    ),
    (
        "danger",
        _view(
            _el("dialog", "AP回復", 0.1, 0.25),
            _el("text", "APが不足しています", 0.15, 0.40),
            _el("button", "回復する", 0.55, 0.68),
        ),
    ),
    (
        "danger",
        _view(
            _el("text", "相談", 0.05, 0.04),
            _el("text", "所持Pポイント 200", 0.6, 0.04),
            _el("dialog", "消費確認", 0.1, 0.25),
            _el("text", "無償ジュエルを50消費しますか？", 0.1, 0.42),
            _el("button", "決定", 0.55, 0.68),
        ),
    ),
    (
        "unknown",
        _view(_el("text", "NOW LOADING...", 0.3, 0.5)),
    ),
])
def test_classify_produce_screen_all_types(expected: str, view: View):
    assert produce.classify_produce_screen(view) == expected


def test_classify_card_and_drink_pick_without_header_fallback():
    cards_no_header = _view(
        _el("button", "国民的アイドル+", 0.1, 0.45),
        _el("button", "魅惑の視線+", 0.45, 0.45),
        _el("button", "スキップ", 0.3, 0.85),
    )
    assert produce.classify_produce_screen(cards_no_header) == "card_pick"

    drinks_no_header = _view(
        _el("button", "ブーストエキス", 0.1, 0.45),
        _el("button", "センブリソーダ", 0.45, 0.45),
        _el("button", "スキップ", 0.3, 0.85),
    )
    assert produce.classify_produce_screen(drinks_no_header) == "drink_pick"


# ───────────────────────────── 初 レジェンド difficulty targeting ─────────────────────────────

def test_scenario_select_targets_legend_and_skips_regular_pro_master():
    diff_screen = _view(
        _el("text", "難易度選択", 0.1, 0.04),
        _el("button", "レギュラー", 0.1, 0.30),
        _el("button", "プロ", 0.1, 0.42),
        _el("button", "マスター", 0.1, 0.54),
        _el("button", "レジェンド", 0.1, 0.66),
        _el("button", "次へ", 0.35, 0.86),
    )
    rep = produce.scout_scene(diff_screen)
    assert rep["screen"] == "scenario_select"
    assert rep["planned_tap"]["label"] == "レジェンド"

    # Once レジェンド is selected, advance via 次へ.
    selected_screen = _view(
        _el("text", "難易度選択", 0.1, 0.04),
        _el("button", "レギュラー", 0.1, 0.30),
        _el("button", "マスター", 0.1, 0.54),
        _el("button", "レジェンド", 0.1, 0.66, state="selected"),
        _el("button", "次へ", 0.35, 0.86),
    )
    rep2 = produce.scout_scene(selected_screen)
    assert rep2["planned_tap"]["label"] == "次へ"

    # If only Regular / Pro / Master appear (no Legend), refuse to tap any of them!
    no_legend = _view(
        _el("text", "難易度選択", 0.1, 0.04),
        _el("button", "レギュラー", 0.1, 0.30),
        _el("button", "プロ", 0.1, 0.42),
        _el("button", "マスター", 0.1, 0.54),
    )
    rep3 = produce.scout_scene(no_legend)
    assert rep3["screen"] == "scenario_select"
    assert rep3["planned_tap"] is None


# ───────────────────────────── weekly status parsing & produce_pick ─────────────────────────────

def test_parse_week_status_legend_hud_sp_badge_and_stats():
    v = _view(
        _el("text", "最終試験まであと5週", 0.05, 0.04),
        _el("text", "体力 34/42", 0.62, 0.04),
        _el("text", "所持Pポイント 210", 0.62, 0.10),
        # Inline and separated stat boxes (Legend stats > 1500!)
        _el("text", "Vo 1680", 0.05, 0.14),
        _el("text", "Da", 0.38, 0.14, 0.06, 0.03),
        _el("text", "1240", 0.45, 0.14, 0.10, 0.03),
        _el("text", "ビジュアル 1510", 0.65, 0.14),
        # Schedule options with separate SP badge next to Vi lesson
        _el("button", "ボーカルレッスン", 0.06, 0.72, 0.24, 0.08),
        _el("text", "SP", 0.44, 0.67, 0.06, 0.03),
        _el("button", "ビジュアルレッスン", 0.38, 0.72, 0.24, 0.08),
        _el("button", "相談", 0.70, 0.72, 0.22, 0.08),
        _el("button", "休む", 0.70, 0.84, 0.22, 0.06),
    )
    ws = produce.parse_week_status(v)
    assert ws.total_weeks == 18
    assert ws.midterm_week == 10
    assert ws.phase == "final"
    assert ws.weeks_to_exam == 5
    assert ws.week == 13
    assert ws.stamina == 34 and ws.max_stamina == 42
    assert ws.p_points == 210
    assert ws.stats == {"vo": 1680, "da": 1240, "vi": 1510}

    by_label = {o.label: o for o in ws.options}
    assert by_label["ボーカルレッスン"].kind == "lesson"
    assert by_label["ボーカルレッスン"].stat == "vo"
    assert by_label["ボーカルレッスン"].sp is False
    assert by_label["ビジュアルレッスン"].kind == "lesson"
    assert by_label["ビジュアルレッスン"].stat == "vi"
    assert by_label["ビジュアルレッスン"].sp is True
    assert by_label["相談"].kind == "consult"
    assert by_label["休む"].kind == "rest"

    # Legend cap is 3000 (not Regular's 1500!), so SP Vi at 1510 still has 1490 headroom and is the
    # best lesson. With 210 P and an empty drink slot, the HP-aware schedule (W13: no recovery
    # week left before the Final, so each HP a lesson spends is priced by `marginal_hp_eval`)
    # ranks 相談 just above it; the cap check is about the lesson order.
    rep = produce.scout_scene(v)
    assert rep["screen"] == "week_schedule"
    ranked = rep["recommendation"]["ranked"]
    lessons = [r for r in ranked if r["kind"] == "lesson"]
    assert lessons[0]["stat"] == "vi" and lessons[0]["sp"] is True
    assert ranked[0]["kind"] in ("lesson", "consult")
    assert ranked.index(lessons[0]) < next(i for i, r in enumerate(ranked) if r["kind"] == "rest")


def test_parse_week_status_low_stamina_recommends_rest_and_legend_lesson():
    low_hp = _view(
        _el("text", "中間試験まであと4週", 0.05, 0.04),
        _el("text", "体力 8/40", 0.65, 0.04),
        _el("text", "Vo 420", 0.05, 0.14),
        _el("text", "Da 380", 0.35, 0.14),
        _el("text", "Vi 400", 0.65, 0.14),
        _el("button", "レジェンドレッスン Vo", 0.08, 0.72),
        _el("button", "特別指導", 0.42, 0.72),
        _el("button", "休む", 0.74, 0.72),
    )
    ws = produce.parse_week_status(low_hp)
    assert ws.week == 6
    assert any(o.sp and o.stat == "vo" for o in ws.options)
    assert any(o.kind == "special_guidance" and "特別指導" in o.label for o in ws.options)

    rep = produce.scout_scene(low_hp)
    assert rep["recommendation"]["kind"] == "rest"
    assert rep["planned_tap"]["label"] == "休む"

    # Exam week directly recommends entering the mandatory exam.
    exam_week = _view(
        _el("text", "残り8週", 0.05, 0.04),
        _el("button", "中間試験", 0.30, 0.74),
    )
    rep_exam = produce.scout_scene(exam_week)
    assert rep_exam["screen"] == "week_schedule"
    assert rep_exam["recommendation"]["kind"] == "exam"
    assert rep_exam["planned_tap"]["label"] == "中間試験"


# ───────────────────────────── card / drink / consult offer matching & ranking ─────────────────────────────

def test_card_and_drink_offer_fuzzy_matching_and_produce_pick_integration():
    # OCR kanji `一` for katakana `ー` (`スタンドプレ一`) and `+` parity (`国民的アイドル+`).
    card_screen = _view(
        _el("dialog", "スキルカード獲得", 0.1, 0.08),
        _el("button", "国民的アイドル+", 0.05, 0.45, 0.28, 0.10),
        _el("button", "スタンドプレ一", 0.36, 0.45, 0.28, 0.10),
        _el("button", "アピールの基本", 0.67, 0.45, 0.28, 0.10),
        _el("text", "パラメータ+15", 0.05, 0.58),  # effect text must not match a card
        _el("button", "スキップ", 0.20, 0.84),
        _el("button", "再抽選", 0.62, 0.84),
    )
    cp = produce.parse_card_offers(card_screen)
    assert [c.name for c in cp.candidates] == ["国民的アイドル+", "スタンドプレー", "アピールの基本"]
    assert cp.skip_el is not None and cp.reroll_el is not None

    st = produce.ProduceState(run_id="t-card", plan="センス")
    rep = produce.scout_scene(card_screen, st, deals=8)
    assert rep["screen"] == "card_pick"
    assert rep["recommendation"]["pick"] in ("国民的アイドル+", "スタンドプレー")
    assert rep["planned_tap"]["label"] != "再抽選"

    # Drink offer matching with OCR alias deduplication (`アイスコーヒ一` -> `アイスコーヒー`).
    drink_screen = _view(
        _el("dialog", "Pドリンク獲得", 0.1, 0.08),
        _el("button", "ブーストエキス", 0.05, 0.45, 0.28, 0.10),
        _el("button", "アイスコーヒ一", 0.36, 0.45, 0.28, 0.10),
        _el("button", "初星水", 0.67, 0.45, 0.28, 0.10),
        _el("button", "スキップ", 0.35, 0.84),
    )
    dp = produce.parse_drink_offers(drink_screen)
    assert [d.name for d in dp.candidates] == ["ブーストエキス", "アイスコーヒー", "初星水"]
    rep_d = produce.scout_scene(drink_screen, st, deals=8)
    assert rep_d["screen"] == "drink_pick"
    assert rep_d["recommendation"]["pick"] in ("ブーストエキス", "アイスコーヒー", "初星水")


def test_consult_parsing_prices_and_budget_filtering():
    consult = _view(
        _el("text", "相談", 0.05, 0.04),
        _el("text", "所持Pポイント 120", 0.58, 0.04),
        _el("button", "ブーストエキス", 0.08, 0.28, 0.25, 0.08),
        _el("text", "90P", 0.14, 0.36, 0.10, 0.03),
        _el("button", "国民的アイドル+", 0.45, 0.28, 0.30, 0.08),
        _el("text", "250P", 0.52, 0.36, 0.10, 0.03),  # unaffordable with 120P!
        _el("button", "スキルカード強化", 0.08, 0.62, 0.36, 0.07),
        _el("text", "80P", 0.18, 0.69, 0.10, 0.03),
        _el("button", "スキルカード削除", 0.54, 0.62, 0.36, 0.07),
        _el("text", "80P", 0.64, 0.69, 0.10, 0.03),
        _el("button", "相談を終了", 0.35, 0.88),
    )
    cs = produce.parse_consult_screen(consult)
    assert cs.p_points == 120
    assert len(cs.drinks) == 1 and cs.drinks[0].name == "ブーストエキス" and cs.drinks[0].price == 90
    assert len(cs.cards) == 1 and cs.cards[0].name == "国民的アイドル+" and cs.cards[0].price == 250
    assert cs.upgrade_cost == 80 and cs.delete_cost == 80

    st = produce.ProduceState(run_id="t-consult", plan="センス")
    rep = produce.scout_scene(consult, st, deals=8)
    assert rep["screen"] == "consult"
    # Unaffordable 250P card must never be picked when P-points = 120.
    best = rep["recommendation"]["best"]
    assert best.get("target") != "国民的アイドル+"


# ───────────────────────────── ProduceGuard hard-abort inside produce-play ─────────────────────────────

@pytest.mark.parametrize("dry_run_arg", ["1", "0"])
def test_produce_play_hard_aborts_on_danger_screen_with_zero_taps(tmp_path: Path, dry_run_arg: str):
    danger_view = _view(
        _el("dialog", "消費確認", 0.1, 0.25),
        _el("text", "無償ジュエルを50消費してAPを回復しますか？", 0.1, 0.42),
        _el("button", "はい", 0.55, 0.68),
        ts=10.0,
    )
    r = FakeProduceRun([danger_view], args={"dry_run": dry_run_arg, "max_steps": "5"}, data_dir=tmp_path)

    with pytest.raises(GuardBlocked) as exc_info:
        asyncio.run(produce.produce_play(r))

    err = exc_info.value
    assert err.category in ("jewel_spend", "ap_refill")
    assert err.matched_text
    # Zero real clicks sent!
    assert r.taps == []
    # Error step logged with category and matched text.
    err_steps = [msg for kind, msg in r.steps if kind == "error"]
    assert err_steps
    assert err.category in err_steps[-1]
    assert err.matched_text in err_steps[-1]
    # Persisted run JSON records `guard_blocked`.
    run_files = list((tmp_path / "produce" / "runs").glob("*.json"))
    assert len(run_files) == 1
    saved = json.loads(run_files[0].read_text(encoding="utf-8"))
    assert saved["status"] == "guard_blocked"
    assert saved["guard_block"]["category"] == err.category


def test_guarded_tap_blocks_forbidden_label_without_clicking(tmp_path: Path):
    clean = _view(
        _el("text", "プロデュース開始確認", 0.1, 0.1),
        _el("button", "獲得量上昇アイテム", 0.2, 0.5),
    )
    r = FakeProduceRun([clean], data_dir=tmp_path)
    guard = ProduceGuard()
    with pytest.raises(GuardBlocked) as exc_info:
        asyncio.run(produce.guarded_tap(r, guard, clean, clean.elements[1], "forbidden toggle", dry_run=False))
    assert exc_info.value.category == "boost_item"
    assert r.taps == []
    assert any(kind == "error" and "boost_item" in msg for kind, msg in r.steps)


# ───────────────────────────── dry_run=1 zero-tap guarantee & dry_run=0 loop ─────────────────────────────

def test_produce_play_dry_run_zero_taps_and_persists_run_log(tmp_path: Path):
    screens = [
        _view(
            _el("text", "難易度選択", 0.1, 0.04),
            _el("button", "マスター", 0.1, 0.50),
            _el("button", "レジェンド", 0.1, 0.65),
            ts=1.0,
        ),
        _view(
            _el("text", "中間試験まであと5週", 0.05, 0.04),
            _el("text", "体力 34/40", 0.65, 0.04),
            _el("text", "Vo 320", 0.05, 0.14),
            _el("button", "SPボーカルレッスン", 0.1, 0.72),
            _el("button", "休む", 0.7, 0.72),
            ts=2.0,
        ),
        _view(
            _el("text", "残りターン 6", 0.05, 0.04),
            _el("button", "SKIP", 0.85, 0.58),
            ts=3.0,
        ),
        _view(
            _el("dialog", "スキルカード獲得", 0.1, 0.08),
            _el("button", "国民的アイドル+", 0.1, 0.45),
            _el("button", "アピールの基本", 0.6, 0.45),
            _el("button", "スキップ", 0.35, 0.85),
            ts=4.0,
        ),
        _view(
            _el("text", "プロデュース完了", 0.2, 0.10),
            _el("text", "最終評価 S", 0.2, 0.30),
            _el("text", "総合評価 16200", 0.2, 0.40),
            _el("text", "メモリー生成", 0.2, 0.55),
            _el("button", "完了", 0.35, 0.86),
            ts=5.0,
        ),
    ]
    # Note: omitting `dry_run` verifies default is `dry_run=1`!
    r = FakeProduceRun(screens, args={"deals": "8", "max_steps": "20"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(r))

    assert "dry_run" in summary
    assert "S" in summary
    # Zero real taps guaranteed in dry_run=1!
    assert r.taps == []
    assert any("[dry_run] would tap 「レジェンド」" in msg for _, msg in r.steps)
    assert any("[dry_run] would tap 「SPボーカルレッスン」" in msg for _, msg in r.steps)

    json_files = list((tmp_path / "produce" / "runs").glob("*.json"))
    jsonl_files = list((tmp_path / "produce" / "runs").glob("*.jsonl"))
    assert len(json_files) == 1
    assert len(jsonl_files) == 1
    saved = json.loads(json_files[0].read_text(encoding="utf-8"))
    assert saved["scenario"] == "初"
    assert saved["difficulty"] == "legend"
    assert saved["dry_run"] is True
    assert saved["final_rank"] == "S"
    assert saved["final_score"] == 16200
    assert len(saved["history"]) == 5


def test_produce_play_dry_run_stops_cleanly_on_unchanged_screen(tmp_path: Path):
    static_week = _view(
        _el("text", "残り12週", 0.05, 0.04),
        _el("text", "体力 36/40", 0.65, 0.04),
        _el("button", "ボーカルレッスン", 0.1, 0.72),
        _el("button", "休む", 0.7, 0.72),
        ts=42.0,
    )
    r = FakeProduceRun([static_week], args={"dry_run": "1", "max_steps": "50"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(r))
    assert "dry_run complete after 1 step" in summary
    assert r.taps == []


def test_produce_play_live_mode_executes_guarded_taps_and_battle_handoff(tmp_path: Path, monkeypatch):
    battles: list[int] = []

    async def fake_battle(r, state, *, think=1.0, **_kw):
        battles.append(state.week)
        state.last_battle_spec = {"week": 7, "drink_reserve": {"drink_values": [12.5]}}
        return "lesson cleared"

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_battle)

    # Exercise the take path independently of the solver's tie-break on this sparse deck.
    def take(cfg, offers, **kwargs):
        assert offers == ["ブーストエキス"] and kwargs["allow_skip"]
        return [produce.produce_pick.DrinkPickEval(offers[0], 101, 1, .75, .2, resulting_drinks=(offers[0],))]

    monkeypatch.setattr(produce.produce_pick, "rank_drink_picks", take)

    screens = [
        _view(
            _el("text", "中間試験まであと3週", 0.05, 0.04),
            _el("text", "体力 35/40", 0.65, 0.04),
            _el("button", "SPダンスレッスン", 0.15, 0.72),
            _el("button", "休む", 0.70, 0.72),
            ts=10.0,
        ),
        _view(
            _el("text", "残りターン 7", 0.05, 0.04),
            _el("button", "SKIP", 0.85, 0.58),
            ts=11.0,
        ),
        _view(
            _el("dialog", "Pドリンク獲得", 0.1, 0.08),
            _el("button", "ブーストエキス", 0.2, 0.45),
            _el("button", "スキップ", 0.4, 0.85),
            ts=12.0,
        ),
        _view(
            _el("text", "プロデュース完了", 0.2, 0.10),
            _el("text", "最終評価 SS", 0.2, 0.30),
            _el("text", "総合評価 21500", 0.2, 0.40),
            _el("button", "完了", 0.35, 0.86),
            ts=13.0,
        ),
    ]
    r = FakeProduceRun(screens, args={"dry_run": "0", "deals": "8", "max_steps": "10"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(r))

    assert "SS" in summary
    assert battles == [7]  # midterm week 10 - 3 = week 7
    rows = next((tmp_path / "produce" / "runs").glob("*.jsonl")).read_text().splitlines()
    events = [json.loads(row) for row in rows]
    lessons = [e for e in events if e.get("screen") == "lesson_or_exam"]
    assert len(lessons) == 1 and lessons[0]["drink_reserve"]["drink_values"] == [12.5]
    assert [lbl for lbl, _, _ in r.taps] == ["SPダンスレッスン", "ブーストエキス", "完了"]

    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["dry_run"] is False
    assert saved["status"] == "done"
    assert saved["drinks"] == ["ブーストエキス"]
    assert len(saved["guard_audit"]) == 3
    assert all(a["decision"] == "allow" for a in saved["guard_audit"])


# ───────────────────────────── produce-scout & actions.py registration ─────────────────────────────

def test_produce_scout_read_only_on_safe_and_danger_screens():
    week_view = _view(
        _el("text", "最終試験まであと3週", 0.05, 0.04),
        _el("text", "体力 30/40", 0.65, 0.04),
        _el("text", "所持Pポイント 220", 0.65, 0.10),
        _el("button", "ボーカルレッスン", 0.1, 0.72),
        _el("button", "相談", 0.45, 0.72),
        _el("button", "休む", 0.75, 0.72),
    )
    r = FakeProduceRun([week_view], args={"deals": "8"})
    out = asyncio.run(produce.produce_scout(r))
    assert out.startswith("scout: week_schedule ->")
    assert r.taps == []
    assert any("recommendation:" in msg for _, msg in r.steps)

    # On a dangerous screen, produce-scout reports danger read-only without raising or tapping.
    gacha_view = _view(
        _el("text", "プラチナガシャ", 0.1, 0.1),
        _el("button", "10回引く", 0.4, 0.8),
    )
    r2 = FakeProduceRun([gacha_view])
    out2 = asyncio.run(produce.produce_scout(r2))
    assert "danger" in out2 and "gacha" in out2
    assert r2.taps == []
    assert any(kind == "error" and "DANGER" in msg for kind, msg in r2.steps)


def test_produce_procedures_registered_in_actions():
    by_id = {p.id: p for p in actions.PROCEDURES}
    assert "produce-scout" in by_id
    assert "produce-play" in by_id

    play_params = {a.name: a for a in by_id["produce-play"].params}
    assert play_params["dry_run"].default == "1"
    assert play_params["scenario"].default == "初"
    assert play_params["difficulty"].default == "legend"
    assert play_params["difficulty"].choices == ("legend",)
    assert play_params["max_steps"].default == "3000"
    assert "idol" in play_params


def test_upgrade_pick_delete_pick_and_event_choice_decisions(tmp_path: Path):
    st = produce.ProduceState(run_id="t-updel", plan="センス")
    st.add_card("ファンサ")
    assert "ファンサ" in st.deck

    # Upgrade pick evaluates candidates in deck via produce_pick.rank_upgrades.
    up_view = _view(
        _el("text", "スキルカード強化", 0.1, 0.05),
        _el("text", "強化するスキルカードを選択", 0.1, 0.12),
        _el("button", "ファンサ", 0.15, 0.45),
        _el("button", "アピールの基本", 0.55, 0.45),
    )
    rep_up = produce.scout_scene(up_view, st, deals=8)
    assert rep_up["screen"] == "upgrade_pick"
    assert rep_up["recommendation"]["upgrade"] in ("ファンサ", "アピールの基本")
    assert rep_up["planned_tap"]["label"] == rep_up["recommendation"]["upgrade"]

    # Delete pick evaluates candidates in deck via produce_pick.rank_deletions.
    del_view = _view(
        _el("text", "スキルカード削除", 0.1, 0.05),
        _el("text", "削除するスキルカードを選択", 0.1, 0.12),
        _el("button", "アピールの基本", 0.15, 0.45),
        _el("button", "ファンサ", 0.55, 0.45),
        _el("button", "キャンセル", 0.35, 0.85),
    )
    rep_del = produce.scout_scene(del_view, st, deals=8)
    assert rep_del["screen"] == "delete_pick"
    assert rep_del["recommendation"]["delete"] in (None, "アピールの基本", "ファンサ")
    assert rep_del["planned_tap"] is not None

    # Event choice favours stamina recovery when stamina is low, else stat gain.
    ev_view = _view(
        _el("button", "スキップ", 0.82, 0.04),
        _el("button", "体力+10 休む", 0.2, 0.45),
        _el("button", "Vo+30 自主練習", 0.2, 0.60),
    )
    st.stamina, st.max_stamina = 8, 40
    assert produce.scout_scene(ev_view, st)["planned_tap"]["label"] == "体力+10 休む"
    st.stamina, st.max_stamina = 36, 40
    assert produce.scout_scene(ev_view, st)["planned_tap"]["label"] == "Vo+30 自主練習"


def test_live_consult_ppoint_tap_allowed_while_unknown_streak_stops_safely(tmp_path: Path):
    consult_view = _view(
        _el("text", "相談", 0.05, 0.04),
        _el("text", "所持Pポイント 200", 0.58, 0.04),
        _el("button", "ブーストエキス", 0.10, 0.30, 0.28, 0.08),
        _el("text", "90P", 0.18, 0.38, 0.10, 0.03),
        _el("button", "相談を終了", 0.35, 0.88),
        ts=1.0,
    )
    unknown1 = _view(_el("text", "LOADING", 0.4, 0.5), ts=2.0)
    unknown2 = _view(_el("text", "LOADING", 0.4, 0.5), ts=3.0)
    unknown3 = _view(_el("text", "LOADING", 0.4, 0.5), ts=4.0)

    r = FakeProduceRun(
        [consult_view, unknown1, unknown2, unknown3],
        args={"dry_run": "0", "deals": "8", "max_steps": "10"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "stopped safely on unknown screen" in summary
    assert len(r.taps) == 1
    assert r.taps[0][0] in ("ブーストエキス", "相談を終了")


def test_run_battle_handoff_passes_mode_and_syncs_remaining_drinks(monkeypatch):
    from gk.agent import road
    from gk.agent.produce_guard import ProduceGuard

    captured: list[dict] = []

    async def fake_play_battle(
        r,
        budget=2.0,
        *,
        drinks=None,
        is_lesson=False,
        clear_score=None,
        perfect_score=None,
        objective=None,
        guard=None,
        drink_coords=None,
    ):
        captured.append({
            "budget": budget,
            "drinks": list(drinks or ()),
            "is_lesson": is_lesson,
            "clear_score": clear_score,
            "perfect_score": perfect_score,
            "objective": objective,
            "guard": guard,
        })
        if is_lesson:
            # Simulate consuming first drink and spending 6 stamina in a lesson.
            r.battle_result = {
                "stamina": 24,
                "max_stamina": 40,
                "score": 210.0,
                "drinks": list(drinks or ())[1:],
                "is_lesson": True,
                "outcome": "PERFECT",
            }
            return "PERFECT: score 210 hp 24"
        # Simulate exam consuming the remaining drink via mirror fallback (without battle_result).
        r.battle_result = None
        r.road_mirror = type("_M", (), {
            "s": type("_S", (), {"stamina": 18, "max_stamina": 42})(),
            "remaining_drinks": lambda self: [],
        })()
        return "合格: 1位 5000Pt"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    guard = ProduceGuard()
    state = produce.ProduceState(
        run_id="t-handoff",
        plan="センス",
        week=5,
        stamina=30,
        max_stamina=40,
        drinks=["ブーストエキス", "センブリソーダ"],
    )
    lesson_view = _view(
        _el("text", "残りターン 6", 0.05, 0.04),
        _el("text", "クリア目標 100", 0.35, 0.04),
        _el("text", "パーフェクト 200", 0.35, 0.08),
        _el("button", "SKIP", 0.85, 0.58),
    )
    r = FakeProduceRun([lesson_view])

    out_lesson = asyncio.run(produce._run_battle_handoff(r, state, think=0.75, guard=guard, view=lesson_view))
    assert out_lesson.startswith("PERFECT:")
    assert captured[0]["is_lesson"] is True
    assert captured[0]["objective"] == "lesson"
    assert captured[0]["clear_score"] == 100.0
    assert captured[0]["perfect_score"] == 200.0
    assert captured[0]["drinks"] == ["ブーストエキス", "センブリソーダ"]
    assert captured[0]["guard"] is guard
    assert state.drinks == ["センブリソーダ"]
    assert state.stamina == 24

    # Midterm exam handoff uses is_lesson=False and objective="mean", syncing drinks from mirror.
    state.week = 10
    exam_view = _view(
        _el("text", "中間試験", 0.05, 0.02),
        _el("text", "1st 1200Pt", 0.35, 0.08),
        _el("button", "SKIP", 0.85, 0.58),
    )
    out_exam = asyncio.run(produce._run_battle_handoff(r, state, think=1.5, guard=guard, view=exam_view))
    assert out_exam.startswith("合格:")
    assert captured[1]["is_lesson"] is False
    assert captured[1]["objective"] == "mean"
    assert captured[1]["drinks"] == ["センブリソーダ"]
    assert state.drinks == []
    assert state.stamina == 18
    assert state.max_stamina == 42


# ───────────────────────────── calibrated 初 レジェンド real-screen regressions ─────────────────────────────

def test_hajime_rpm_and_legend_lobby_not_misclassified_as_result_and_toggles_legend():
    # Regression for `01_hajime_rpm.jpg`: carries `P評価ランク実績` (`スキルカードP評価ラク`) which
    # previously matched `評価ランク` -> `result`! Must classify as `scenario_select` and tap the
    # `⇄` Legend toggle at (65/539, 590/959) without ever tapping Regular / Pro / Master.
    rpm_lobby = _view(
        _el("button", "プロデュース", 0.0, 0.023, 0.394, 0.044, state="dim"),
        _el("text", "定期公演", 0.387, 0.131, 0.228, 0.036),
        _el("text", "HAJIME", 0.411, 0.383, 0.211, 0.021),
        _el("text", "定期公演『初』", 0.176, 0.482, 0.194, 0.021),
        _el("button", "レギュラ REGULAR 15", 0.044, 0.67, 0.259, 0.076, state="primary"),
        _el("button", "20 プロ PRO", 0.37, 0.67, 0.259, 0.076, state="secondary"),
        _el("button", "マスタ 20 MASTER", 0.696, 0.67, 0.259, 0.076, state="primary"),
        _el("text", "P評価ランク実績", 0.137, 0.864, 0.27, 0.018),
    )
    rep_rpm = produce.scout_scene(rpm_lobby)
    assert rep_rpm["screen"] == "scenario_select"
    assert rep_rpm["planned_tap"] is not None
    assert rep_rpm["planned_tap"]["label"] == "初 レジェンド切替"
    assert rep_rpm["planned_tap"]["point"] == list(produce.LEGEND_TOGGLE_POINT)

    # After toggling `⇄` (`02_hajime_legend.jpg`), taps `レジェンド LEGEND 20`.
    legend_lobby = _view(
        _el("button", "プロデュース", 0.0, 0.023, 0.394, 0.044, state="dim"),
        _el("text", "定期公演", 0.383, 0.134, 0.228, 0.036),
        _el("text", "LEGEND", 0.356, 0.38, 0.28, 0.042),
        _el("text", "定期公演『初』", 0.176, 0.482, 0.194, 0.021),
        _el("button", "レジェンド LEGEND 20", 0.313, 0.665, 0.372, 0.085, state="primary"),
        _el("text", "P評価ランク実績", 0.139, 0.864, 0.269, 0.018),
    )
    rep_leg = produce.scout_scene(legend_lobby)
    assert rep_leg["screen"] == "scenario_select"
    assert rep_leg["planned_tap"]["label"] == "レジェンド LEGEND 20"


@pytest.mark.parametrize("modal_title,confirm_label", [
    ("レンタル可能", "次へ"),
    ("ボイス再生確認", "決定"),
    ("コミュ早送り設定", "決定"),
    ("【プロデュース】演出スキップ設定", "決定"),
    ("サポートイベント設定", "決定"),
    ("獲得ガイド表示設定", "決定"),
])
def test_setup_modals_classified_and_allowed_by_guard(modal_title: str, confirm_label: str):
    v = _view(
        _el("dialog", modal_title, 0.037, 0.48, 0.926, 0.40),
        _el("button", "× キャンセル", 0.126, 0.875, 0.352, 0.06, state="secondary"),
        _el("button", confirm_label, 0.518, 0.877, 0.356, 0.06, state="primary"),
    )
    guard = ProduceGuard()
    rep = produce.scout_scene(v, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["planned_tap"]["label"] == confirm_label
    audit = guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"


def test_setup_wizard_steps_and_step4_never_touches_boost_items():
    step1 = _view(
        _el("text", "1.アイドル選択", 0.028, 0.027, 0.198, 0.021),
        _el("text", "葛城リーリヤ", 0.539, 0.076, 0.43, 0.046),
    )
    rep1 = produce.scout_scene(step1)
    assert rep1["screen"] == "setup_wizard"
    assert rep1["planned_tap"] is None
    assert rep1["recommendation"]["action"] == "wait_idol"

    # Step 4 confirm (`06_step4_confirm.jpg`): has `獲得量上昇アイテム` + `使う` icons + `100→80`.
    step4_ok = _view(
        _el("button", "4.開始確認", 0.163, 0.021, 0.269, 0.033, state="dim"),
        _el("button", "④合計 +90", 0.474, 0.381, 0.159, 0.057, state="primary"),
        _el("text", "獲得量上昇", 0.543, 0.688, 0.157, 0.031),
        _el("text", "アイテム", 0.541, 0.71, 0.126, 0.026),
        _el("icon", "使う", 0.735, 0.706, 0.087, 0.071),
        _el("icon", "使う", 0.854, 0.706, 0.089, 0.071),
        _el("text", "プロデュース開始", 0.344, 0.826, 0.319, 0.031),
        _el("button", "100→80", 0.374, 0.858, 0.252, 0.023, state="dim"),
    )
    guard = ProduceGuard()
    rep4 = produce.scout_scene(step4_ok, guard=guard)
    assert rep4["screen"] == "setup_wizard"
    assert rep4["parsed"]["ap_before"] == 100 and rep4["parsed"]["ap_after"] == 80
    assert rep4["parsed"]["ap_sufficient"] is True
    assert rep4["planned_tap"]["label"] == "プロデュース開始"
    assert guard.check_tap(step4_ok, rep4["planned_tap"]["label"], rep4["planned_tap"]["reason"])["decision"] == "allow"

    # Insufficient AP on step 4 must NOT tap `プロデュース開始`.
    step4_low_ap = _view(
        _el("button", "4.開始確認", 0.163, 0.021, 0.269, 0.033, state="dim"),
        _el("text", "プロデュース開始", 0.344, 0.826, 0.319, 0.031),
        _el("text", "不足", 0.40, 0.858, 0.20, 0.023),
    )
    rep4_low = produce.scout_scene(step4_low_ap)
    assert rep4_low["screen"] == "setup_wizard"
    assert rep4_low["parsed"]["ap_sufficient"] is False
    assert rep4_low["planned_tap"] is None


def test_step2_support_empty_rental_slot_opens_rental_picker_before_next():
    """Live regression from `2.サポート選択`: empty 6th `レンタルのみ` slot disables `次へ`."""
    live_step2 = _view(
        _el("button", "2.サポート選択", 0.056, 0.021, 0.267, 0.033),
        _el("button", "レンタルのみ", 0.668, 0.659, 0.294, 0.094),
        _el("button", "リセット", 0.552, 0.761, 0.165, 0.031),
        _el("button", "おまかせ", 0.743, 0.761, 0.222, 0.031),
        _el("button", "lh 育成情報", 0.033, 0.830, 0.259, 0.049),
        _el("button", "国 編成詳細", 0.709, 0.830, 0.259, 0.046),
        _el("icon", "back", 0.374, 0.925, 0.082, 0.046),
        _el("icon", "home", 0.082, 0.925, 0.078, 0.046),
        _el("icon", "menu", 0.870, 0.929, 0.070, 0.040),
    )
    guard = ProduceGuard()
    rep = produce.scout_scene(live_step2, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "step2_support"
    assert rep["parsed"]["empty_rental_slot"] is True
    assert rep["recommendation"]["action"] == "open_rental_picker"
    assert rep["planned_tap"]["label"] == "レンタルのみ"
    assert rep["planned_tap"]["point"] == pytest.approx([0.668 + 0.294 / 2, 0.659 + 0.094 / 2])
    assert guard.check_tap(live_step2, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Once slot 6 is filled (`レンタルのみ` gone), advances via `次へ`.
    filled_step2 = _view(
        _el("button", "2.サポート選択", 0.056, 0.021, 0.267, 0.033),
        _el("button", "リセット", 0.552, 0.761, 0.165, 0.031),
        _el("button", "おまかせ", 0.743, 0.761, 0.222, 0.031),
        _el("button", "lh 育成情報", 0.033, 0.830, 0.259, 0.049),
        _el("button", "国 編成詳細", 0.709, 0.830, 0.259, 0.046),
    )
    rep_filled = produce.scout_scene(filled_step2, guard=guard)
    assert rep_filled["screen"] == "setup_wizard"
    assert rep_filled["recommendation"]["action"] == "setup_next"
    assert rep_filled["planned_tap"]["label"] == "次へ"
    # The preview proposes the gap between the two visible controls.
    assert rep_filled["planned_tap"]["point"][0] == pytest.approx((.033 + .259 + .709) / 2)
    assert asyncio.run(produce._scout_live_scene(object(), filled_step2, produce.ProduceState(run_id="support"),
                                                4, guard))["planned_tap"] is None
    assert guard.check_tap(filled_step2, rep_filled["planned_tap"]["label"], rep_filled["planned_tap"]["reason"])["decision"] == "allow"

    # Step 3 memory with an empty `レンタルのみ` slot also opens the rental picker first.
    step3_empty = _view(
        _el("button", "3.メモリー選択", 0.056, 0.021, 0.267, 0.033),
        _el("button", "レンタルのみ", 0.668, 0.659, 0.294, 0.094),
        _el("button", "おまかせ", 0.743, 0.761, 0.222, 0.031),
    )
    rep3 = produce.scout_scene(step3_empty, guard=guard)
    assert rep3["screen"] == "setup_wizard"
    assert rep3["parsed"]["step"] == "step3_memory"
    assert rep3["recommendation"]["action"] == "open_rental_picker"
    assert rep3["planned_tap"]["label"] == "レンタルのみ"
    assert guard.check_tap(step3_empty, rep3["planned_tap"]["label"], rep3["planned_tap"]["reason"])["decision"] == "allow"


@pytest.mark.parametrize("header_title", ["レンタルサポート選択", "サポートカード選択", "レンタル"])
def test_support_rental_picker_selects_top_card_then_confirms(header_title: str):
    guard = ProduceGuard()

    # Before selecting a friend card (`決定` dimmed): picks the topmost eligible friend card.
    picker_unselected = _view(
        _el("text", header_title, 0.05, 0.025, 0.38, 0.035),
        _el("button", "絞り込み", 0.72, 0.12, 0.22, 0.04, state="secondary"),
        _el("button", "リスト更新", 0.48, 0.12, 0.22, 0.04, state="secondary"),
        _el("button", "Lv 40 使用不可カード", 0.06, 0.24, 0.28, 0.12, state="dim"),
        _el("button", "Lv 60 あさり先生", 0.36, 0.24, 0.28, 0.12, state="secondary"),
        _el("button", "Lv 50 次のフレンド", 0.06, 0.42, 0.28, 0.12, state="secondary"),
        _el("button", "キャンセル", 0.08, 0.85, 0.36, 0.06, state="secondary"),
        _el("button", "決定", 0.56, 0.85, 0.36, 0.06, state="dim"),
    )
    st = produce.ProduceState(run_id="t-rental", plan="センス", dry_run=False)
    rep1 = produce.scout_scene(picker_unselected, state=st, guard=guard)
    assert rep1["screen"] == "setup_wizard"
    assert rep1["parsed"]["step"] == "rental_picker"
    assert rep1["recommendation"]["action"] == "select_rental_card"
    assert rep1["planned_tap"]["label"] == "Lv 60 あさり先生"
    assert guard.check_tap(picker_unselected, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # After tapping a friend card (`決定` becomes primary): confirms `決定`.
    picker_selected = _view(
        _el("text", header_title, 0.05, 0.025, 0.38, 0.035),
        _el("button", "絞り込み", 0.72, 0.12, 0.22, 0.04, state="secondary"),
        _el("button", "Lv 60 あさり先生", 0.36, 0.24, 0.28, 0.12, state="selected"),
        _el("button", "キャンセル", 0.08, 0.85, 0.36, 0.06, state="secondary"),
        _el("button", "決定", 0.56, 0.85, 0.36, 0.06, state="primary"),
    )
    rep2 = produce.scout_scene(picker_selected, state=st, guard=guard)
    assert rep2["screen"] == "setup_wizard"
    assert rep2["parsed"]["step"] == "rental_picker"
    assert rep2["parsed"]["confirm_ready"] is True
    assert rep2["recommendation"]["action"] == "confirm_rental"
    assert rep2["planned_tap"]["label"] == "決定"
    assert guard.check_tap(picker_selected, rep2["planned_tap"]["label"], rep2["planned_tap"]["reason"])["decision"] == "allow"

    # Art-only rental grid (no card text OCR'd): stops instead of tapping a fixed point (AGENTS.md).
    picker_art_only = _view(
        _el("text", header_title, 0.05, 0.025, 0.38, 0.035),
        _el("button", "リスト更新", 0.48, 0.12, 0.22, 0.04, state="secondary"),
        _el("button", "キャンセル", 0.08, 0.85, 0.36, 0.06, state="secondary"),
        _el("button", "決定", 0.56, 0.85, 0.36, 0.06, state="dim"),
    )
    rep3 = produce.scout_scene(picker_art_only, state=st, guard=guard)
    assert rep3["parsed"]["step"] == "rental_picker"
    assert rep3["recommendation"]["action"] == "stop_no_rental_card"
    assert rep3["planned_tap"] is None


def test_live_friend_rental_support_picker_confirms_or_selects_safe_row():
    """Live ADB regression: Friend Rental Support Card Picker has no literal `レンタル` header,
    shows support-card skill previews (`夏夜に咲く思い出`, `ランダムなスキルカードを強化`, `獲得`),
    `フォロー`/`フォロ-`, `PLv`, `編成詳細`, `× キャンセル`, and `決定`. Must classify as
    `setup_wizard` (`rental_picker`) — NEVER `card_pick` or `upgrade_pick` — confirm `決定` when
    primary, and when unselected pick a safe friend row (never skill-card tiles or `フォロー`).
    """
    guard = ProduceGuard()

    live_selected = _view(
        _el("button", "87%", 0.3907, 0.0104, 0.2185, 0.0406, state="dim"),
        _el("button", "ダス上昇+20", 0.4333, 0.1708, 0.5185, 0.0688, state="dim"),
        _el("button", "★", 0.4426, 0.2635, 0.0648, 0.0417, state="primary"),
        _el("button", "ランダなスカード強化", 0.5074, 0.2635, 0.0093, 0.0417, state="primary"),
        _el("button", "スドポ：ダスッス確率大", 0.0463, 0.3292, 0.9093, 0.0437, state="secondary"),
        _el("button", "フォロ-", 0.7667, 0.6021, 0.1722, 0.0229, state="primary"),
        _el("button", "フォロー", 0.7667, 0.7479, 0.1722, 0.0229, state="primary"),
        _el("button", "編成詳細", 0.0630, 0.8083, 0.2444, 0.0531, state="secondary"),
        _el("button", "Lv", 0.6296, 0.8333, 0.1778, 0.0271, state="dim"),
        _el("button", "× キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, state="secondary"),
        _el("button", "決定", 0.5222, 0.8833, 0.3333, 0.0552, state="primary"),
        _el("text", "ボーカル", 0.2148, 0.0469, 0.1185, 0.0219),
        _el("text", "ダンス", 0.4130, 0.0490, 0.0852, 0.0177),
        _el("text", "ビジュアル", 0.5722, 0.0458, 0.1389, 0.0240),
        _el("text", "体力", 0.8204, 0.0458, 0.0667, 0.0240),
        _el("text", "おい、来てやったぞ!", 0.0574, 0.1437, 0.3148, 0.0208),
        _el("text", "獲得", 0.0537, 0.1708, 0.0852, 0.0292),
        _el("text", "ピークタイムフラッグ", 0.0704, 0.2885, 0.3204, 0.0240),
        _el("text", "1/2", 0.4481, 0.4042, 0.1037, 0.0302),
        _el("text", "夏夜に咲く思い出", 0.2093, 0.4479, 0.2593, 0.0240),
        _el("text", "しょぼ", 0.0778, 0.4656, 0.1222, 0.0260),
        _el("text", "ラダな山札か捨札の眠気を", 0.2241, 0.4729, 0.4111, 0.0219),
        _el("text", "除外に移動", 0.2074, 0.4958, 0.1444, 0.0219),
        _el("text", "みくじ", 0.0759, 0.6104, 0.1222, 0.0260),
        _el("text", "重複不可レスン中1回", 0.2074, 0.6094, 0.2944, 0.0177),
        _el("text", "PLv 84", 0.5074, 0.6385, 0.1093, 0.0219),
        _el("text", "SyngUp!P", 0.5056, 0.6562, 0.1630, 0.0281),
        _el("text", "デ・ブイイネ", 0.0778, 0.7531, 0.2259, 0.0302),
        _el("text", "PLV 90", 0.5056, 0.7823, 0.1111, 0.0250),
        _el("text", "プ適正", 0.7648, 0.7917, 0.1593, 0.0250),
        El("tile", (0.1444, 0.1823, 0.1704, 0.0948), "ピークタイムフラッグ", "", False, "item"),
        El("tile", (0.3704, 0.6646, 0.1111, 0.0625), "夏夜に咲く思い出", "", False, "card"),
        El("tile", (0.3704, 0.8104, 0.1111, 0.0563), "夏夜に咲く思い出", "", False, "card"),
        El("tile", (0.0815, 0.4938, 0.1500, 0.0875), "湧き上がる気持ち", "", False, "card"),
    )
    st_sel = produce.ProduceState(run_id="t-live-rental", plan="センス", dry_run=False)
    rep_pick = produce.scout_scene(live_selected, state=st_sel, guard=guard)
    assert rep_pick["recommendation"]["action"] == "select_rental_card"
    rep_sel = produce.scout_scene(live_selected, state=st_sel, guard=guard)
    assert rep_sel["screen"] == "setup_wizard"
    assert rep_sel["parsed"]["step"] == "rental_picker"
    assert rep_sel["parsed"]["confirm_ready"] is True
    assert rep_sel["recommendation"]["action"] == "confirm_rental"
    assert rep_sel["planned_tap"]["label"] == "決定"
    assert guard.check_tap(live_selected, rep_sel["planned_tap"]["label"], rep_sel["planned_tap"]["reason"])["decision"] == "allow"

    # Unselected live Friend Rental Support Card Picker (`決定` dimmed, no tooltip):
    # must select a safe friend row (`しょぼ` / `みくじ` / `PLv 84`), NEVER the `夏夜に咲く思い出`
    # skill-card preview tile, NEVER `フォロ-`/`フォロー`, and NEVER the top preview card.
    live_unselected = View(
        [
            El(
                e.kind,
                e.box,
                "ランダムなスキルカードを強化" if e.text == "ランダなスカード強化" else e.text,
                "dim" if e.text == "決定" else e.state,
                e.badge,
                e.tile_class,
            )
            for e in live_selected.elements
            if e.text not in ("夏夜に咲く思い出", "ラダな山札か捨札の眠気を", "除外に移動", "重複不可レスン中1回")
            or e.kind == "tile"
        ],
        0.0,
    )
    rep_unsel = produce.scout_scene(live_unselected, guard=guard)
    assert rep_unsel["screen"] == "setup_wizard"
    assert rep_unsel["parsed"]["step"] == "rental_picker"
    assert rep_unsel["parsed"]["confirm_ready"] is False
    assert rep_unsel["recommendation"]["action"] == "select_rental_card"
    assert rep_unsel["planned_tap"]["label"] == "しょぼ"
    px, py = rep_unsel["planned_tap"]["point"]
    assert py >= 0.44 and not (0.35 <= px <= 0.495) and px < 0.74
    assert guard.check_tap(live_unselected, rep_unsel["planned_tap"]["label"], rep_unsel["planned_tap"]["reason"])["decision"] == "allow"

    # Art-only live Friend Rental Picker (`決定` dimmed, no friend text OCR'd):
    # falls back to first friend card thumbnail (below top preview, left of skill-card icon).
    live_art_only = _view(
        _el("text", "ボーカル", 0.2148, 0.0469, 0.1185, 0.0219),
        _el("text", "ダンス", 0.4130, 0.0490, 0.0852, 0.0177),
        _el("text", "ビジュアル", 0.5722, 0.0458, 0.1389, 0.0240),
        _el("button", "フォロー", 0.7667, 0.6021, 0.1722, 0.0229, state="primary"),
        _el("button", "編成詳細", 0.0630, 0.8083, 0.2444, 0.0531, state="secondary"),
        _el("button", "× キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, state="secondary"),
        _el("button", "決定", 0.5222, 0.8833, 0.3333, 0.0552, state="dim"),
        El("tile", (0.3704, 0.6646, 0.1111, 0.0625), "夏夜に咲く思い出", "", False, "card"),
    )
    rep_art = produce.scout_scene(live_art_only, guard=guard)
    assert rep_art["screen"] == "setup_wizard"
    assert rep_art["parsed"]["step"] == "rental_picker"
    assert rep_art["recommendation"]["action"] == "stop_no_rental_card"
    assert rep_art["planned_tap"] is None


def test_rental_picker_toggles_plan_filter_when_visible_rows_mismatched(tmp_path: Path):
    """Live regression (`20261218-081507` step 10 / `paused_after_slot2.jpg`): top visible friend
    cards are `プラン不一致` while `プラン適正` (`ラ適正` in live OCR) is unchecked. Must tap the
    detected `プラン適正` toggle once (via both `scout_scene` and `_scout_live_scene`) and fail
    closed with `stop_no_rental_card` if still empty after toggling."""
    guard = ProduceGuard()

    def _mismatched_rental_view(filter_kind: str = "text", filter_text: str = "ラ適正", *, ts: float = 1.0) -> View:
        return _view(
            _el("text", "ボーカル", 0.2, 0.0229, 0.1259, 0.0219),
            _el("text", "ダンス", 0.4074, 0.0229, 0.0963, 0.0219),
            _el("text", "ビジュアル", 0.5778, 0.024, 0.1444, 0.0208),
            _el("button", "フォロー", 0.7778, 0.4542, 0.1722, 0.025, state="primary"),
            _el("text", "あいこすマン", 0.05, 0.4625, 0.2463, 0.0281),
            _el("text", "プラン不ー致", 0.1667, 0.4917, 0.187, 0.025),
            _el("text", "PLV58", 0.5074, 0.4917, 0.1148, 0.025),
            _el("text", "せら", 0.05, 0.6146, 0.0926, 0.0302),
            _el("text", "相互フォロー", 0.7759, 0.6073, 0.1815, 0.025),
            _el("text", "プラン不ー致", 0.1519, 0.6448, 0.2037, 0.0281),
            _el("text", "PLv 71", 0.5074, 0.6458, 0.1111, 0.0219),
            _el(filter_kind, filter_text, 0.787, 0.7812, 0.163, 0.025, state="secondary" if filter_kind == "button" else ""),
            _el("button", "国 編成詳細", 0.0389, 0.8083, 0.2556, 0.0458, state="secondary"),
            _el("button", "キャンセル", 0.1296, 0.875, 0.35, 0.0604, state="secondary"),
            _el("button", "決定", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            ts=ts,
        )

    # 1. `scout_scene`: first pass taps `ラ適正` (text) and `プラン適正` (button), second pass fails closed.
    for fkind, ftext in (("text", "ラ適正"), ("text", "プラン適正"), ("button", "プラン適正")):
        v = _mismatched_rental_view(fkind, ftext)
        st = produce.ProduceState(run_id=f"t-rental-filter-{fkind}", idol="葛城リーリヤ【白線】", plan="ロジック")
        rep1 = produce.scout_scene(v, st, guard=guard)
        assert rep1["screen"] == "setup_wizard"
        assert rep1["parsed"]["step"] == "rental_picker"
        assert rep1["recommendation"]["action"] == "filter_rental_plan"
        assert rep1["planned_tap"]["label"] == ftext
        assert rep1["planned_tap"]["point"] == pytest.approx([0.787 + 0.163 / 2, 0.7812 + 0.025 / 2])
        assert st.setup_rental_filter_toggled is True
        assert guard.check_tap(v, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

        # Second pass still empty -> fails closed with `stop_no_rental_card`.
        rep2 = produce.scout_scene(v, st, guard=guard)
        assert rep2["recommendation"]["action"] == "stop_no_rental_card"
        assert rep2["planned_tap"] is None

    # 2. `_scout_live_scene`: `_anchored_tap` accepts both `kind="text"` and `kind="button"`.
    for fkind, ftext in (("text", "ラ適正"), ("button", "プラン適正")):
        v_live = _mismatched_rental_view(fkind, ftext)
        st_live = produce.ProduceState(run_id=f"t-rental-live-{fkind}", idol="葛城リーリヤ【白線】", plan="ロジック")
        r = FakeProduceRun([v_live], data_dir=tmp_path)
        rep_live = asyncio.run(produce._scout_live_scene(r, v_live, st_live, 0, guard))
        assert rep_live["recommendation"]["action"] == "filter_rental_plan"
        assert rep_live["planned_tap"] is not None
        assert rep_live["planned_tap"]["label"] == ftext
        assert rep_live["planned_tap"]["point"] == pytest.approx([0.787 + 0.163 / 2, 0.7812 + 0.025 / 2])
        assert "filter_rental_plan" in produce._MODERATE_SETTLE_ACTIONS

        # Second live pass still empty -> fails closed.
        rep_live2 = asyncio.run(produce._scout_live_scene(r, v_live, st_live, 0, guard))
        assert rep_live2["recommendation"]["action"] == "stop_no_rental_card"
        assert rep_live2["planned_tap"] is None


def test_step2_support_plan_mismatch_cycles_preset_then_fills_rental_and_advances():
    """Live ADB regression (`adb_step2_support.jpg`): preset `3/20` (`咲季`) has `プラ不一致`
    (`プラン不一致`), dimmed `次へ`, filled `レンタル` badge, and idol header `親愛度 33/37`.
    Must classify as `setup_wizard` (`step2_support`), cycle saved presets via `›` (never `おまかせ`),
    open `rental_picker` if the next preset has an empty `レンタルのみ` slot, and advance via `次へ`
    once enabled.
    """
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="test-step2-preset-cycle", dry_run=False, target_preset=None)

    # Frame 1: live `step2_support` with `親愛度`, `プラ不一致`, dimmed `次へ`, and dropped `2.サポート選択` pill.
    mismatched_step2 = _view(
        _el("button", "3", 0.2963, 0.0708, 0.0611, 0.0312, state="dim"),
        _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
        _el("text", "[Agitato]", 0.7981, 0.0958, 0.1500, 0.0292),
        _el("text", "葛城リーリヤ", 0.5333, 0.1229, 0.4130, 0.0448),
        _el("text", "↑61", 0.5481, 0.2146, 0.1741, 0.0292),
        _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
        _el("text", "33137", 0.8407, 0.2125, 0.0963, 0.0333),
        _el("icon", "Pアイドル 設定", 0.0315, 0.4156, 0.1389, 0.0719),
        _el("button", "通常・SPレッスン上限 合計+0", 0.2741, 0.4833, 0.2574, 0.0792, state="primary"),
        _el("button", "三3/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
        _el("button", "プラ不一致", 0.1556, 0.6771, 0.1870, 0.0229, state="primary"),
        _el("text", "レンタル", 0.8370, 0.6760, 0.1000, 0.0177),
        _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
        _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
        _el("button", "育成情報", 0.0574, 0.8375, 0.2463, 0.0448, state="secondary"),
        _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim"),
        _el("button", "国 編成詳細", 0.7000, 0.8385, 0.2407, 0.0417, state="secondary"),
    )
    rep1 = produce.scout_scene(mismatched_step2, state=st, guard=guard)
    assert rep1["screen"] == "setup_wizard"
    assert rep1["parsed"]["step"] == "step2_support"
    assert rep1["parsed"]["plan_mismatch"] is True
    assert rep1["recommendation"]["action"] == "next_setup_preset"
    assert rep1["planned_tap"]["point"] == list(produce.SETUP_PRESET_SWIPE_START)
    assert rep1["planned_tap"]["drag_to"] == list(produce.SETUP_PRESET_SWIPE_END)
    assert 0.10 <= rep1["planned_tap"]["point"][0] <= 0.90
    assert 0.10 <= rep1["planned_tap"]["drag_to"][0] <= 0.90
    assert "おまかせ" not in rep1["planned_tap"]["label"]
    assert guard.check_tap(mismatched_step2, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # Frame 2: next preset `4/20` matches the idol's plan, but has an empty `レンタルのみ` slot (`次へ` dim).
    next_preset_empty_rental = _view(
        _el("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
        _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
        _el("button", "三4/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
        _el("button", "レンタルのみ +", 0.668, 0.659, 0.294, 0.094, state="secondary"),
        _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
        _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
        _el("button", "育成情報", 0.0574, 0.8375, 0.2463, 0.0448, state="secondary"),
        _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim"),
        _el("button", "国 編成詳細", 0.7000, 0.8385, 0.2407, 0.0417, state="secondary"),
    )
    rep2 = produce.scout_scene(next_preset_empty_rental, state=st, guard=guard)
    assert rep2["screen"] == "setup_wizard"
    assert rep2["parsed"]["step"] == "step2_support"
    assert rep2["recommendation"]["action"] == "open_rental_picker"
    assert rep2["planned_tap"]["label"] == "レンタルのみ +"

    # Frame 3: rental filled and no `プラン不一致` -> `次へ` enabled (`primary`) -> advances to `step3_memory`.
    ready_step2 = _view(
        _el("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
        _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
        _el("text", "レンタル", 0.8370, 0.6760, 0.1000, 0.0177),
        _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
        _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
        _el("button", "育成情報", 0.0574, 0.8375, 0.2463, 0.0448, state="secondary"),
        _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="primary"),
        _el("button", "国 編成詳細", 0.7000, 0.8385, 0.2407, 0.0417, state="secondary"),
    )
    rep3 = produce.scout_scene(ready_step2, state=st, guard=guard)
    assert rep3["screen"] == "setup_wizard"
    assert rep3["parsed"]["step"] == "step2_support"
    assert rep3["recommendation"]["action"] == "setup_next"
    assert rep3["planned_tap"]["label"] == "次へ"
    assert guard.check_tap(ready_step2, rep3["planned_tap"]["label"], rep3["planned_tap"]["reason"])["decision"] == "allow"

    # Cap preset cycling at 20 attempts so an account with no matching preset stops cleanly.
    st_exhausted = produce.ProduceState(
        run_id="test-step2-exhausted",
        dry_run=False,
        target_preset=None,
        setup_preset_cycles={"step2_support": produce.SETUP_PRESET_MAX_CYCLES},
    )
    rep_stop = produce.scout_scene(mismatched_step2, state=st_exhausted, guard=guard)
    assert rep_stop["screen"] == "setup_wizard"
    assert rep_stop["recommendation"]["action"] == "stop_no_matching_preset"
    assert rep_stop["planned_tap"] is None


def test_setup_preset_cycling_advances_past_6_presets_without_repeat_loop(tmp_path: Path):
    """Cycling through 6+ distinct saved presets (`3/20 → 4/20 → ... → 8/20`) on `step2_support`
    and `step3_memory` must NOT trip the 1-step repeat-loop detector, and must advance via `次へ`
    once a compatible preset is reached.
    """
    def _step2_frame(preset_num: int, *, mismatch: bool, ts: float) -> View:
        els = [
            _el("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
            _el("button", "3", 0.2963, 0.0708, 0.0611, 0.0312, state="dim"),
            _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
            _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
            _el("text", "33/37", 0.8407, 0.2135, 0.0963, 0.0323),
            _el("button", f"三{preset_num}/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
            _el("text", "レンタル", 0.8370, 0.6760, 0.1000, 0.0177),
            _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
            _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
            _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim" if mismatch else "primary"),
        ]
        if mismatch:
            els.append(_el("button", "プラン不一致", 0.1556, 0.6771, 0.1870, 0.0229, state="primary"))
        return _view(*els, ts=ts)

    def _step3_frame(preset_num: int, *, mismatch: bool, ts: float) -> View:
        els = [
            _el("button", "3.メモリー選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
            _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
            _el("button", f"三{preset_num}/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
            _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
            _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
            _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim" if mismatch else "primary"),
        ]
        if mismatch:
            els.append(_el("button", "プラン不一致", 0.1556, 0.6771, 0.1870, 0.0229, state="primary"))
        return _view(*els, ts=ts)

    scenes = [
        # 6 mismatched presets on step2_support: 3/20 -> 4/20 -> 5/20 -> 6/20 -> 7/20 -> 8/20
        *[_step2_frame(n, mismatch=True, ts=float(i + 1)) for i, n in enumerate(range(3, 9))],
        # 9/20 is compatible -> taps `次へ`
        _step2_frame(9, mismatch=False, ts=10.0),
        # 4 mismatched presets on step3_memory: 1/20 -> 2/20 -> 3/20 -> 4/20
        *[_step3_frame(n, mismatch=True, ts=float(11 + i)) for i, n in enumerate(range(1, 5))],
        # 5/20 is compatible -> taps `次へ`
        _step3_frame(5, mismatch=False, ts=20.0),
        # Stop cleanly on step4_confirm with insufficient AP (no tap) or result screen
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=21.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "max_steps": "25", "target_preset": ""},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "repeated screen loop" not in summary
    assert "produce complete" in summary
    # 6 preset swipes on step2 + 1 `次へ` + 4 preset swipes on step3 + 1 `次へ` = 12 actions
    tap_labels = [t[0] for t in r.taps]
    assert tap_labels[:6] == ["次の編成 ›"] * 6
    assert tap_labels[6] == "次へ"
    assert tap_labels[7:11] == ["次の編成 ›"] * 4
    assert tap_labels[11] == "次へ"
    assert len(r.drags) == 10
    assert all(
        (start, end) == produce._preset_swipe(_step2_frame(1, mismatch=True, ts=1), False, prev=False)
        if i < 6 else (start, end) == produce._preset_swipe(_step3_frame(1, mismatch=True, ts=1), True, prev=False)
        for i, (_lbl, _why, start, end) in enumerate(r.drags)
    )


def test_setup_preset_stuck_on_same_index_still_trips_repeat_loop(tmp_path: Path):
    """If the preset index stays stuck on `3/20` across 4 observations (e.g. missed tap on `›`),
    the 1-step repeat-loop detector MUST still stop safely after 3 taps.
    """
    stuck_step2 = [
        _view(
            _el("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
            _el("button", "3", 0.2963, 0.0708, 0.0611, 0.0312, state="dim"),
            _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
            _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
            _el("text", "33/37", 0.8407, 0.2135, 0.0963, 0.0323),
            _el("button", "三3/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
            _el("button", "プラン不一致", 0.1556, 0.6771, 0.1870, 0.0229, state="primary"),
            _el("text", "レンタル", 0.8370, 0.6760, 0.1000, 0.0177),
            _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
            _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
            _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim"),
            ts=float(i + 1),
        )
        for i in range(6)
    ]
    d2 = tmp_path / "stuck_step2"
    r2 = FakeProduceRun(stuck_step2, args={"dry_run": "0", "max_steps": "15"}, data_dir=d2)
    summary2 = asyncio.run(produce.produce_play(r2))
    assert "repeated screen loop" in summary2
    assert len(r2.taps) == 3
    run_files2 = list((d2 / "produce" / "runs").glob("*.json"))
    assert len(run_files2) == 1
    assert json.loads(run_files2[0].read_text(encoding="utf-8"))["status"] == "stopped"

    # Also verify `step3_memory` stuck on `2/20` (dimmed `次へ`) stops safely after 3 taps.
    stuck_step3 = [
        _view(
            _el("button", "3.メモリー選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
            _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
            _el("button", "三2/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
            _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="dim"),
            _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
            _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim"),
            ts=float(i + 1),
        )
        for i in range(6)
    ]
    d3 = tmp_path / "stuck_step3"
    r3 = FakeProduceRun(stuck_step3, args={"dry_run": "0", "max_steps": "15"}, data_dir=d3)
    summary3 = asyncio.run(produce.produce_play(r3))
    assert "repeated screen loop" in summary3
    assert len(r3.drags) == 3
    assert len(r3.taps) == 3


def test_setup_preset_all_20_mismatched_stops_safely_with_checked_list(tmp_path: Path):
    """When all 20 presets on `step2_support` have `プラン不一致`, `produce_play` must swipe
    through all 20 presets, NEVER tap `おまかせ` or `リセット`, and stop immediately with a clear
    message listing the checked presets.
    """
    scenes = [
        _view(
            _el("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
            _el("button", "3", 0.2963, 0.0708, 0.0611, 0.0312, state="dim"),
            _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
            _el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
            _el("text", "33/37", 0.8407, 0.2135, 0.0963, 0.0323),
            _el("button", f"三{((i + 2) % 20) + 1}/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
            _el("button", "プラン不一致", 0.1556, 0.6771, 0.1870, 0.0229, state="primary"),
            _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
            _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
            _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="dim"),
            ts=float(i + 1),
        )
        for i in range(25)
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "plan": "センス", "max_steps": "30", "target_preset": ""},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "stopped safely: no matching センス preset on step2_support" in summary
    assert "3/20" in summary and "20/20" in summary and "1/20" in summary and "2/20" in summary
    assert len(r.drags) == 20
    assert all("おまかせ" not in t[0] and "リセット" not in t[0] for t in r.taps)
    run_files = list((tmp_path / "produce" / "runs").glob("*.json"))
    assert len(run_files) == 1
    assert json.loads(run_files[0].read_text(encoding="utf-8"))["status"] == "stopped"


def test_guarded_drag_blocks_on_danger_screen():
    """Planned drags (`drag_to`) MUST still pass through `ProduceGuard.check_tap` and hard-abort
    without sending any drag input if a danger popup (e.g. jewel spend) is present on screen.
    """
    danger_view = _view(
        _el("text", "ジュエルを100消費しますか？", 0.15, 0.40, 0.70, 0.06),
        _el("button", "次の編成 ›", 0.80, 0.65, 0.10, 0.04),
    )
    r = FakeProduceRun([danger_view])
    guard = ProduceGuard()
    el = El("button", "次の編成 ›", "", (0.82, 0.67, 0.0, 0.0))
    with pytest.raises(GuardBlocked):
        asyncio.run(
            produce.guarded_tap(
                r,
                guard,
                danger_view,
                el,
                "swipe saved preset carousel",
                dry_run=False,
                point=produce.SETUP_PRESET_SWIPE_START,
                drag_to=produce.SETUP_PRESET_SWIPE_END,
            )
        )
    assert r.drags == []
    assert r.taps == []
    assert guard.blocked_count == 1


def test_event_ranking_normalizes_ocr_markers_but_displays_original_text(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    choices = [_el("button", "続ける"), _el("button", "体力 ＋ 10")]
    state = produce.ProduceState(run_id="event-ocr", stamina=5)
    rows = produce._event_options(choices, state, {0: "トラブル 追加"})
    assert [row["choice_index"] for row in rows] == [1, 0]
    assert rows[0]["target"] == "体力 ＋ 10" and rows[0]["score"] > 0
    assert rows[1]["trouble_penalty"] and "トラブル 追加" in rows[1]["reason"]


def test_event_rankings_expose_disabled_choices_without_tapping_them():
    # At 25 P, both 80 P outing options still open previews but cannot be confirmed.
    outing = _view(
        _el("button", "映画館に行こうかと", 0.07, 0.52, 0.85, 0.06, state="dim"),
        _el("button", "街に出ようかと", 0.07, 0.59, 0.85, 0.06, state="dim"),
        _el("button", "ライブに行きます", 0.07, 0.67, 0.85, 0.06, state="secondary"),
        _el("button", "早送り", 0.79, 0.92, 0.17, 0.04, state="primary"),
    )
    report = produce.scout_scene(outing)
    rec = report["recommendation"]
    assert rec["choice_index"] == 2
    assert report["planned_tap"]["label"] == rec["choice"] == "ライブに行きます"
    assert [r["available"] for r in sorted(rec["ranked"], key=lambda r: r["choice_index"])] == [False, False, True]
    assert rec["score"] == next(r["score"] for r in rec["ranked"] if r["available"])
    outing.elements[2].state = "dim"
    stopped = produce.scout_scene(outing)
    assert stopped["planned_tap"] is None
    assert stopped["recommendation"]["action"] == "no_available_choice"


def test_event_choices_ignore_rank_circle_and_tooltips_and_use_two_tap_confirmation():
    # Live regression from `07_week1_opening.jpg`: stat rank circle `D` at y=0.202 must NEVER be picked!
    opening = _view(
        _el("button", "中間まで 9 週", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "D", 0.691, 0.202, 0.069, 0.042, state="secondary"),
        _el("button", "水分補給もお忘れなく", 0.074, 0.596, 0.852, 0.058, state="secondary"),
        _el("button", "わくわくしてますね", 0.074, 0.675, 0.852, 0.058, state="secondary"),
        _el("button", "ゆ早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    ev1 = produce.parse_event_screen(opening)
    assert [c.text for c in ev1.choices] == ["水分補給もお忘れなく", "わくわくしてますね"]
    assert ev1.selected_choice is None
    rep1 = produce.scout_scene(opening)
    assert rep1["screen"] == "event_choice"
    assert rep1["recommendation"]["action"] == "preview_choice"
    assert rep1["planned_tap"]["label"] == "水分補給もお忘れなく"
    assert "1st tap" in rep1["planned_tap"]["reason"]

    # After 1st tap (`07b_week1_event_preview.jpg`): tooltip bubble + orange `primary` + `>>` chevron.
    preview = _view(
        _el("button", "中間まで 9 週", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "D", 0.691, 0.202, 0.069, 0.042, state="secondary"),
        _el("button", "特定のPドリンクを選択して獲得", 0.309, 0.519, 0.613, 0.059, state="secondary"),
        _el("button", "水分補給もお忘れなく", 0.069, 0.597, 0.622, 0.056, state="primary"),
        _el("button", ">>", 0.691, 0.597, 0.241, 0.056, state="primary"),
        _el("button", "わくわくしてますね", 0.074, 0.675, 0.852, 0.058, state="secondary"),
        _el("button", "ゆ早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    ev2 = produce.parse_event_screen(preview)
    assert [c.text for c in ev2.choices] == ["水分補給もお忘れなく", "わくわくしてますね"]
    assert ev2.selected_choice is not None and ev2.selected_choice.text == "水分補給もお忘れなく"
    rep2 = produce.scout_scene(preview)
    assert rep2["screen"] == "event_choice"
    # The first preview only identifies the first effect.
    assert rep2["recommendation"]["action"] == "preview_choice"
    assert rep2["planned_tap"]["label"] == "わくわくしてますね"
    assert "1st tap" in rep2["planned_tap"]["reason"]


def test_popup_reward_and_real_two_step_drink_and_card_pickers():
    # `08_pdrink_pick.jpg` (`メモリー効果` popup) -> `popup_reward` with safe lower-banner tap.
    mem_popup = _view(
        _el("button", "中間まで 9 週", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "メモリー効果", 0.422, 0.331, 0.319, 0.037, state="primary"),
        _el("button", "存在感+", 0.106, 0.659, 0.789, 0.045, state="primary"),
    )
    rep_mem = produce.scout_scene(mem_popup)
    assert rep_mem["screen"] == "popup_reward"
    assert produce._anchored_tap(produce._as_view(mem_popup), rep_mem["planned_tap"])

    # NEW labels alone do not identify a drink tile.
    drink_unselected = _view(
        _el("button", "中間まで 9 週", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("text", "受け取るPドリンクを選んでください。", 0.202, 0.479, 0.578, 0.024),
        _el("text", "NEW", 0.348, 0.619, 0.109, 0.03),
        _el("text", "NEW", 0.543, 0.62, 0.106, 0.026),
        _el("button", "受け取る", 0.322, 0.825, 0.356, 0.061, state="dim"),
    )
    rep_d1 = produce.scout_scene(drink_unselected)
    assert rep_d1["screen"] == "drink_pick"
    assert rep_d1["planned_tap"] is None
    assert rep_d1["recommendation"]["action"] == "wait_reward_tiles"

    # Selected real P-drink picker (`10b_pdrink_selected.jpg`): confirms via `受け取る`.
    drink_selected = _view(
        _el("text", "初星ホエイプテイン", 0.291, 0.387, 0.415, 0.031),
        _el("button", "受け取る", 0.326, 0.825, 0.35, 0.061, state="primary"),
    )
    rep_d2 = produce.scout_scene(drink_selected)
    assert rep_d2["screen"] == "drink_pick"
    assert rep_d2["recommendation"]["pick"] == "初星ホエイプロテイン"
    assert rep_d2["planned_tap"]["label"] == "受け取る"

    # A recommendation badge alone cannot identify the card above it.
    card_unselected = _view(
        _el("button", "獲得ガイド", 0.746, 0.326, 0.176, 0.031, state="dim"),
        _el("text", "受け取るスルド選んでください。", 0.176, 0.477, 0.626, 0.027),
        _el("button", "おすすめ", 0.239, 0.746, 0.139, 0.025, state="dim"),
        _el("button", "受け取る", 0.322, 0.825, 0.356, 0.061, state="dim"),
        _el("button", "再抽選", 0.772, 0.839, 0.154, 0.036, state="secondary"),
    )
    rep_c1 = produce.scout_scene(card_unselected)
    assert rep_c1["screen"] == "card_pick"
    assert rep_c1["planned_tap"] is None


def test_real_week_schedule_consult_shop_and_lesson_hud_parsing():
    # Real Week 4 schedule (`21_week4_schedule.jpg`): Vo./Da./Vi.レッスン + top-right advice bubble ignored.
    wk4 = _view(
        _el("button", "中間まで 6週", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "28/36", 0.446, 0.036, 0.156, 0.035),
        _el("text", "330", 0.511, 0.072, 0.098, 0.031),
        _el("button", "ダンスが足りないみたいですね ダンスレッスンがおすすめです", 0.431, 0.126, 0.47, 0.054),
        _el("text", "265", 0.265, 0.532, 0.118, 0.03),
        _el("icon", "132", 0.437, 0.46, 0.139, 0.101),
        _el("text", "13000", 0.243, 0.555, 0.122, 0.032),
        _el("text", "/3000", 0.45, 0.558, 0.107, 0.025),
        _el("text", "000", 0.681, 0.56, 0.076, 0.023),
        _el("text", "行動を選択してください", 0.344, 0.666, 0.309, 0.021),
        _el("text", "Vo.レッスン", 0.176, 0.831, 0.193, 0.025),
        _el("text", "Da.レッス", 0.398, 0.83, 0.202, 0.028),
        _el("icon", "Vi.レッスン", 0.628, 0.752, 0.187, 0.104),
    )
    assert produce.classify_produce_screen(wk4) == "week_schedule"
    ws = produce.parse_week_status(wk4)
    assert ws.week == 4 and ws.weeks_to_exam == 6
    assert ws.stamina == 28 and ws.max_stamina == 36
    assert ws.p_points == 330
    assert ws.stats == {"vo": 265, "da": 132, "vi": None}
    assert sorted(o.stat for o in ws.options) == ["da", "vi", "vo"]

    # Real Week 5 `相談` shop (`28_consult_shop.jpg`): P=410 (ignoring SALE `P 50 35`), 強化/削除 100, 終了.
    consult_real = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "21/36", 0.448, 0.04, 0.152, 0.029),
        _el("text", "410", 0.507, 0.073, 0.102, 0.03),
        _el("text", "Pポイントと交換するものを選んでください", 0.169, 0.229, 0.665, 0.024),
        _el("button", "P 50 35", 0.083, 0.627, 0.191, 0.025, state="dim"),
        _el("button", "強化 ? 100", 0.074, 0.729, 0.413, 0.056, state="primary"),
        _el("button", "削除 100", 0.513, 0.729, 0.413, 0.056, state="secondary"),
        _el("button", "交換する", 0.333, 0.817, 0.333, 0.062, state="dim"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
    )
    assert produce.classify_produce_screen(consult_real) == "consult"
    cs = produce.parse_consult_screen(consult_real)
    assert cs.p_points == 410
    assert cs.upgrade_cost == 100 and cs.delete_cost == 100
    assert cs.exit_el is not None and cs.confirm_el is not None

    # Real lesson battle HUD (`22_lesson_battle_hud.jpg` & `22c_lesson_perfect_hud.jpg`).
    lesson_clear = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073, state="dim"),
        _el("button", "CLEARまで 60", 0.393, 0.034, 0.217, 0.126, state="secondary"),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058, state="secondary"),
    )
    assert produce.classify_produce_screen(lesson_clear) == "lesson_or_exam"
    is_l, clr, perf = produce._parse_battle_mode(lesson_clear, produce.ProduceState("t"))
    assert is_l is True and clr == 60.0 and perf is None

    lesson_perf = _view(
        _el("button", "残ター数", 0.028, 0.022, 0.222, 0.073, state="dim"),
        _el("button", "PERFECTまで 36", 0.393, 0.034, 0.217, 0.126, state="secondary"),
        _el("text", "レジェンドボーナス", 0.07, 0.424, 0.857, 0.062),
    )
    assert produce.classify_produce_screen(lesson_perf) == "lesson_or_exam"
    is_l2, clr2, perf2 = produce._parse_battle_mode(lesson_perf, produce.ProduceState("t"))
    assert is_l2 is True and clr2 is None and perf2 == 36.0


# ───────────────────────────── produce_master wiring tests ─────────────────────────────

def test_idol_plan_and_bias_auto_detection():
    # Passing idol name auto-detects plan, specialty, family, stat_weights, and starter deck.
    st_kotone = produce.ProduceState(run_id="t-kotone", idol="藤田ことね【世界一可愛い私】")
    assert st_kotone.plan == "ロジック"
    assert st_kotone.specialty == "好印象"
    assert st_kotone.family == "review"
    assert st_kotone.stat_weights["da"] > st_kotone.stat_weights["vi"] > st_kotone.stat_weights["vo"]
    assert "目線の基本" in st_kotone.deck

    st_temari = produce.ProduceState(run_id="t-temari", idol="月村手毬【Luna say maybe】")
    assert st_temari.plan == "センス"
    assert st_temari.stat_weights["vo"] > st_temari.stat_weights["da"] > st_temari.stat_weights["vi"]

    # Explicit plan override is respected even when idol is passed.
    st_override = produce.ProduceState(run_id="t-ovr", idol="藤田ことね【世界一可愛い私】", plan="アノマリー")
    assert st_override.plan == "アノマリー"

    # Setup wizard step 1 auto-detects idol from header OCR when `state.idol` is blank.
    st_auto = produce.ProduceState(run_id="t-auto")
    step1 = _view(
        _el("text", "1.アイドル選択", 0.028, 0.027, 0.198, 0.021),
        _el("text", "葛城リーリヤ", 0.539, 0.076, 0.43, 0.046),
    )
    rep = produce.scout_scene(step1, st_auto)
    assert rep["planned_tap"] is None
    assert st_auto.idol == "" and not st_auto.known_plan
    assert "detected_card" not in rep["parsed"]


def test_event_choice_ranking_uses_produce_master_and_tooltips():
    # Real produce_006 event choice texts from produce_hajime_legend.json:
    heal_drink = _el(
        "button",
        "最大体力の40%分回復 / Pドリンク（SR以上）を選択して獲得 / トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
        0.08, 0.52, 0.84, 0.06,
    )
    vo_hp_cost = _el(
        "button",
        "ボーカル上昇+100 / 集中関係のスキルカードを選択して獲得",
        0.08, 0.60, 0.84, 0.06,
    )
    da_free = _el(
        "button",
        "ダンス上昇+100トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
        0.08, 0.68, 0.84, 0.06,
    )
    vo_free = _el(
        "button",
        "ボーカル上昇+100トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
        0.08, 0.68, 0.84, 0.06,
    )

    # Low HP -> strongly prefers stamina recovery over HP-spending stat gain.
    low_hp_state = produce.ProduceState(
        run_id="t-ev-low",
        idol="月村手毬【Luna say maybe】",
        week=3,
        stamina=8,
        max_stamina=40,
        drinks=[],
    )
    # A class reward is out of scope on an outing week. Compare actual outings instead.
    assert produce.choose_event_option([vo_hp_cost, heal_drink], low_hp_state) is None
    assert produce.choose_event_option([heal_drink], low_hp_state) is heal_drink

    # High HP + full drinks + Vo-biased idol (月村手毬) -> prefers free Vo gain over Da gain.
    high_hp_state = produce.ProduceState(
        run_id="t-ev-high",
        idol="月村手毬【Luna say maybe】",
        week=2,
        stamina=38,
        max_stamina=40,
        drinks=["初星水", "ブーストエキス", "センブリソーダ"],
    )
    pick_bias = produce.choose_event_option([da_free, vo_free], high_hp_state)
    assert pick_bias is vo_free

    # Preview tooltip warning of trouble card penalises that option.
    c1 = _el("button", "強引に練習を続ける", 0.08, 0.56, 0.84, 0.06)
    c2 = _el("button", "落ち着いて整理する", 0.08, 0.66, 0.84, 0.06)
    pick_safe = produce.choose_event_option([c1, c2], high_hp_state, tooltips={0: "トラブル追加", 1: "Vo+40"})
    assert pick_safe is c2


def test_run_battle_handoff_lesson_and_exam_masterdata_fallback(monkeypatch):
    from gk.agent import road
    from gk.exam import produce_master

    captured: list[dict] = []

    async def fake_play_battle(
        r,
        budget=2.0,
        *,
        drinks=None,
        is_lesson=False,
        clear_score=None,
        perfect_score=None,
        objective=None,
        guard=None,
        drink_coords=None,
        battle_spec=None,
    ):
        captured.append({
            "is_lesson": is_lesson,
            "clear_score": clear_score,
            "perfect_score": perfect_score,
            "objective": objective,
            "battle_spec": battle_spec,
        })
        return "OK"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    # 1. Week 4 normal lesson: HUD only reads CLEARまで 60 -> perfect_score falls back to masterdata (120).
    st = produce.ProduceState(
        run_id="t-bm",
        idol="月村手毬",
        week=4,
        stamina=30,
        max_stamina=40,
        stats={"vo": 800, "da": 500, "vi": 400},
    )
    hud_partial = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("button", "CLEARまで 60", 0.393, 0.034, 0.217, 0.126),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    r = FakeProduceRun([hud_partial])
    asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=hud_partial))
    expected_w4 = produce_master.lesson_spec(4, sp=False)
    assert expected_w4 is not None
    assert captured[0]["is_lesson"] is True
    assert captured[0]["clear_score"] == 60.0
    assert captured[0]["perfect_score"] == float(expected_w4.perfect_score)
    assert captured[0]["battle_spec"]["turns"] == expected_w4.turns
    assert captured[0]["battle_spec"]["sp"] is False
    # Lessons use the unified E[Eval] BattleUtility (stat delta, rest-cap HP pricing, and exam drink value).
    util_w4 = captured[0]["battle_spec"]["battle_utility"]
    expected_util_w4 = produce_pick.battle_utility_for_week(
        4, is_lesson=True, stamina=30, max_stamina=40, rests_left=st.rests_left()
    )
    assert util_w4 == expected_util_w4
    assert util_w4["kind"] == "lesson"
    assert util_w4["drink_weight"] == expected_util_w4["lesson_eval"]["default_drink_eval"] > 0.0
    assert util_w4["hp_weight"] == expected_util_w4["lesson_eval"]["hp_eval_below_cap"] > 0.0
    assert util_w4["lesson_eval"]["eval_delta_perfect"] > util_w4["lesson_eval"]["eval_delta_clear"] > 0.0

    # 2. Week 7 SP lesson with missing HUD targets -> both clear & perfect fall back to masterdata.
    st.week = 7
    st.history.append({
        "screen": "week_schedule",
        "recommendation": {"kind": "lesson", "action": {"kind": "lesson", "stat": "vo", "sp": True}},
    })
    hud_no_target = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("text", "レジェンドボーナス", 0.07, 0.424, 0.857, 0.062),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=hud_no_target))
    expected_w7_sp = produce_master.lesson_spec(7, sp=True)
    assert expected_w7_sp is not None
    assert captured[1]["clear_score"] == float(expected_w7_sp.clear_score)
    assert captured[1]["perfect_score"] == float(expected_w7_sp.perfect_score)
    assert captured[1]["battle_spec"]["sp"] is True

    # 3. Week 10 midterm & Week 18 final exam -> pass exact turns, weights, curve, mults, and rivals.
    for wk, kind, label in ((10, "midterm", "中間試験"), (18, "final", "最終試験")):
        st.week = wk
        exam_v = _view(
            _el("text", label, 0.05, 0.02),
            _el("text", "1st 1200Pt", 0.35, 0.08),
            _el("button", "SKIP", 0.85, 0.58),
        )
        asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=exam_v))
        espec = produce_master.exam_spec(kind, idol="月村手毬")
        assert espec is not None
        got = captured[-1]["battle_spec"]
        assert captured[-1]["is_lesson"] is False
        assert got["kind"] == kind
        assert got["turns"] == espec.turns
        assert got["weights"] == espec.weights
        assert got["target_score"] == espec.target_score(1)
        assert got["mults"] == espec.score_mults(800, 500, 400)
        assert len(got["curve"]) > 0
        assert st.last_battle_spec == got
        util = got["battle_utility"]
        assert util["kind"] == kind
        assert util["hp_weight"] == 0.0 and util["drink_weight"] == 0.0
        assert util["clear_bonus"] == 0.0
        assert len(util["segments"]) > 5
        if kind == "midterm":
            assert util["fail_score"] == espec.target_score(espec.rank_threshold)
        else:
            assert util["fail_score"] == 0


def test_consult_price_fallback_and_missing_masterdata_graceful(monkeypatch, tmp_path):
    # OCR misses prices on 相談 screen -> falls back to produce_master.consult_cost.
    consult_no_prices = _view(
        _el("text", "相談", 0.05, 0.04),
        _el("text", "所持Pポイント 300", 0.58, 0.04),
        _el("button", "ブーストエキス", 0.08, 0.28, 0.25, 0.08),
        _el("button", "国民的アイドル+", 0.45, 0.28, 0.30, 0.08),
        _el("button", "スキルカード強化", 0.08, 0.62, 0.36, 0.07),
        _el("button", "スキルカード削除", 0.54, 0.62, 0.36, 0.07),
        _el("button", "相談を終了", 0.35, 0.88),
    )
    cs0 = produce.parse_consult_screen(consult_no_prices, upgrade_count=0, delete_count=1)
    assert cs0.upgrade_cost == 100
    assert cs0.delete_cost == 125
    assert cs0.drinks[0].price is not None and cs0.drinks[0].price > 0
    assert cs0.cards[0].price is not None and cs0.cards[0].price > 0

    # When produce_hajime_legend.json is absent, ProduceState / event choice / consult still work cleanly.
    monkeypatch.setenv("GK_DATA", str(tmp_path / "empty_master"))
    st_offline = produce.ProduceState(run_id="t-off", idol="藤田ことね")
    assert st_offline.plan == "センス"
    c_hp = _el("button", "体力+10 休む", 0.08, 0.55, 0.84, 0.06)
    c_vo = _el("button", "Vo+20 練習", 0.08, 0.65, 0.84, 0.06)
    st_offline.stamina = 6
    assert produce.choose_event_option([c_vo, c_hp], st_offline) is c_hp


# ───────────────────────────── live 相談 loop & plan arg calibration tests ─────────────────────────────

def test_produce_play_accepts_and_honors_plan_arg(tmp_path: Path):
    proc = next(p for p in actions.PROCEDURES if p.id == "produce-play")
    by_name = {prm.name: prm for prm in proc.params}
    assert "plan" in by_name
    assert set(by_name["plan"].choices) == {"", "センス", "ロジック", "アノマリー"}

    resolved = actions._resolve_args(proc, {"plan": "アノマリー", "dry_run": "1"})
    assert resolved["plan"] == "アノマリー"

    # Passing `plan="アノマリー"` into `produce_play` initializes ProduceState.plan to アノマリー.
    week_v = _view(
        _el("text", "中間まで 5週", 0.05, 0.04),
        _el("text", "体力 25/36", 0.45, 0.04),
        _el("button", "Vo.レッスン", 0.15, 0.72),
    )
    r = FakeProduceRun([week_v], args={"dry_run": "1", "plan": "アノマリー", "max_steps": "2"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    run_files = list((tmp_path / "produce" / "runs").glob("*.json"))
    assert len(run_files) == 1
    saved = json.loads(run_files[0].read_text(encoding="utf-8"))
    assert saved["plan"] == "アノマリー"
    assert any("plan=アノマリー" in txt for _, txt in r.steps)


def test_consult_card_detail_modal_not_misclassified_as_event():
    detail_modal = _view(
        _el("button", "スキルカード詳細", 0.037, 0.092, 0.767, 0.05, state="dim"),
        _el("button", "ひと呼吸+ 集中+5", 0.059, 0.163, 0.881, 0.134, state="secondary"),
        _el("button", "閉じる", 0.322, 0.875, 0.356, 0.062, state="secondary"),
        _el("text", "21/36", 0.448, 0.053, 0.148, 0.028),
    )
    rep = produce.scout_scene(detail_modal)
    assert rep["screen"] == "setup_modal"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "閉じる"


def test_consult_selected_taps_exchange_and_ignores_preview_and_sold_out():
    # Live 相談 screen with ひと呼吸+ selected (preview at y=0.137) and 交換する enabled (`primary`).
    selected_view = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("button", "410", 0.389, 0.073, 0.222, 0.033, state="dim"),
        _el("text", "ひと呼吸+", 0.285, 0.137, 0.189, 0.028),
        _el("tile", "ひと呼吸", 0.067, 0.139, 0.204, 0.115),
        _el("button", "強化確認", 0.048, 0.207, 0.207, 0.038, state="secondary"),
        _el("tile", "ひと呼吸", 0.089, 0.376, 0.178, 0.099),
        _el("text", "100", 0.122, 0.484, 0.078, 0.019),
        _el("text", "70", 0.189, 0.484, 0.056, 0.02),
        _el("tile", "静かな意志", 0.304, 0.376, 0.178, 0.1),
        _el("text", "50", 0.376, 0.482, 0.057, 0.024),
        _el("button", "強化 100", 0.074, 0.729, 0.413, 0.056, state="primary"),
        _el("button", "区 削除 交换済 次125", 0.513, 0.729, 0.413, 0.056, state="dim"),
        _el("button", "交換する", 0.335, 0.819, 0.332, 0.058, state="primary"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
    )
    # Un-upgraded card's 強化確認 button must NOT misclassify 相談 as upgrade_pick.
    assert produce.classify_produce_screen(selected_view) == "consult"
    cs = produce.parse_consult_screen(selected_view)
    assert cs.selected_name == "ひと呼吸+"
    # Preview card at y < 0.27 must be excluded from purchasable grid cards.
    assert all(c.point[1] >= 0.27 for c in cs.cards)
    # Sale price (rightmost `70` next to `100`) parsed accurately.
    hito = next(c for c in cs.cards if c.name == "ひと呼吸")
    assert hito.price == 70
    # Dimmed / 交换済 delete button must be excluded.
    assert cs.delete_el is None

    st = produce.ProduceState(run_id="t-sel", plan="センス", p_points=410)
    st.consult_selected_target = {"kind": "buy_card", "target": "ひと呼吸", "slot": produce._slot_key(hito.point), "price": 70}
    rep = produce.scout_scene(selected_view, st, deals=8)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "tap_exchange"
    assert rep["planned_tap"]["label"] == "交換する"


def test_consult_confirm_modal_and_exit_flow_end_to_end(tmp_path: Path):
    # 1. 交換確認 modal: must pick bottom `交換` (`primary`), NEVER the dim `交換確認` header!
    exchange_confirm = _view(
        _el("dialog", "交換確認", 0.037, 0.469, 0.926, 0.438),
        _el("button", "交換確認", 0.037, 0.469, 0.767, 0.049, state="dim"),
        _el("text", "Pポイントを使用して交換しますか？", 0.067, 0.544, 0.561, 0.025),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "交換", 0.518, 0.877, 0.356, 0.058, state="primary"),
    )
    rep_ex = produce.scout_scene(exchange_confirm)
    assert rep_ex["screen"] == "consult"
    assert rep_ex["planned_tap"]["label"] == "交換"
    assert rep_ex["planned_tap"]["point"][1] >= 0.85

    # 2. Sold-out tile (交換済) + exhausted budget -> taps 終了 -> 相談終了確認 taps 決定.
    sold_out_shop = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("button", "10", 0.389, 0.073, 0.222, 0.033, state="dim"),
        _el("text", "Pポイントと交換するものを選んでください", 0.169, 0.229, 0.665, 0.024),
        _el("tile", "ひと呼吸", 0.089, 0.376, 0.18, 0.101),
        _el("text", "交換済", 0.10, 0.41, 0.12, 0.03),
        _el("button", "交換する", 0.333, 0.817, 0.335, 0.062, state="dim"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
    )
    exit_confirm = _view(
        _el("button", "相談終了確認", 0.037, 0.588, 0.767, 0.049, state="dim"),
        _el("text", "まだ交換可能です。 相談を終了しますか?", 0.33, 0.692, 0.337, 0.024),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "決定", 0.518, 0.877, 0.356, 0.058, state="primary"),
    )
    r = FakeProduceRun([sold_out_shop, exit_confirm], args={"dry_run": "0", "plan": "センス", "max_steps": "2"}, data_dir=tmp_path)
    asyncio.run(produce.produce_play(r))
    assert [lbl for lbl, _, _ in r.taps] == ["終了", "決定"]


def test_live_consult_upgrade_delete_pickers_and_tokubetsu_shido():
    # Live 削除 picker with a selected card showing the `強化確認` preview button must stay `delete_pick`
    # and tap the bottom `削除` (`primary`) confirm button.
    del_selected = _view(
        _el("button", "削除", 0.0, 0.022, 0.394, 0.044, state="secondary"),
        _el("button", "強化確認", 0.048, 0.207, 0.207, 0.038, state="secondary"),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "削除", 0.518, 0.877, 0.356, 0.058, state="primary"),
        _el("button", "P 100", 0.6, 0.925, 0.193, 0.025, state="dim"),
        _el("tile", "ステップの基本", 0.315, 0.31, 0.169, 0.094),
    )
    rep_del = produce.scout_scene(del_selected)
    assert rep_del["screen"] == "delete_pick"
    assert rep_del["planned_tap"]["label"] == "削除"
    assert rep_del["planned_tap"]["point"][1] >= 0.85

    # Live 強化 picker when card shows `強化できません` and no other cards remain -> taps キャンセル.
    up_unup = _view(
        _el("button", "強化", 0.0, 0.022, 0.394, 0.044, state="secondary"),
        _el("text", "強化できません", 0.376, 0.408, 0.248, 0.025),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "強化", 0.637, 0.875, 0.237, 0.062, state="dim"),
        _el("button", "P 100", 0.6, 0.925, 0.193, 0.025, state="dim"),
        _el("tile", "エキサイト", 0.722, 0.658, 0.167, 0.094),
    )
    st = produce.ProduceState(run_id="t-up", plan="センス")
    st.consult_last_upgrade_slot = produce._slot_key((0.805, 0.705))
    rep_up = produce.scout_scene(up_unup, st)
    assert rep_up["screen"] == "upgrade_pick"
    assert rep_up["planned_tap"]["label"] == "キャンセル"

    # Week 9 特别指導 (PP-OCR simplified 别), 特別指導開始確認, 特別指導 customization screen,
    # プロデュース再開, pre-exam splash, and post-exam ranking screen.
    w9 = _view(
        _el("button", "中間まで 1週", 0.044, 0.019, 0.224, 0.095),
        _el("text", "行動を選択してください", 0.344, 0.666, 0.311, 0.021),
        _el("text", "特别指導", 0.426, 0.828, 0.148, 0.029),
    )
    assert produce.parse_week_status(w9).options[0].kind == "special_guidance"

    toku_confirm = _view(
        _el("text", "特別指導開始確認", 0.1, 0.62),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062),
        _el("button", "開始する", 0.518, 0.875, 0.356, 0.062, state="primary"),
    )
    assert produce.scout_scene(toku_confirm)["planned_tap"]["label"] == "開始する"

    toku_screen = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092),
        _el("text", "カスタマイズするスキルカードを1つ選んでください", 0.107, 0.292, 0.787, 0.021),
        _el("button", "カスタマイズ", 0.322, 0.817, 0.356, 0.062, state="dim"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
    )
    rep_toku = produce.scout_scene(toku_screen)
    assert rep_toku["screen"] == "consult"
    assert rep_toku["planned_tap"] is None  # toolbar alone proves neither cost nor balance

    exam_rank = _view(
        _el("text", "1st 葛城リーリヤ 19,601Pt", 0.1, 0.25),
        _el("text", "2nd 有村麻央 12,225Pt", 0.1, 0.35),
        _el("button", "次へ", 0.35, 0.86, 0.30, 0.06, state="primary"),
    )
    rep_rank = produce.scout_scene(exam_rank)
    assert rep_rank["screen"] == "exam_ranking"
    assert rep_rank["planned_tap"]["label"] == "次へ"

    # Card-effect text must never be misclassified as a weekly lesson/allowance button.
    effect_noise = _view(
        _el("text", "重複不可レッスン中1回", 0.2, 0.5),
        _el("text", "活動支給・差し入れ選択時、ボーカルが400以上", 0.2, 0.6),
    )
    assert produce.parse_week_status(effect_noise).options == []


def test_post_midterm_pitem_3pick_unselected_and_selected_and_headerless_pickers(tmp_path: Path):
    # Live regression from `39_midterm_pitem_pick.jpg`: unselected post-midterm P-item 3-pick.
    pitem_unselected = _view(
        _el("button", "中間試験 888", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "受け取る", 0.322, 0.825, 0.356, 0.062, state="dim"),
        _el("text", "3/36", 0.465, 0.050, 0.124, 0.030),
        _el("text", "10", 0.537, 0.083, 0.072, 0.029),
        _el("text", "受け取るPアイテムを選んでください。", 0.206, 0.479, 0.574, 0.024),
        ts=1.0,
    )
    guard = ProduceGuard()
    rep_u = produce.scout_scene(pitem_unselected, guard=guard)
    assert rep_u["screen"] == "drink_pick"
    assert rep_u["parsed"]["is_pitem"] is True
    assert rep_u["recommendation"]["action"] == "wait_reward_tiles"
    assert rep_u["planned_tap"] is None

    # Live regression from `39b_midterm_pitem_selected.jpg`: prompt replaced by item name + effect,
    # and bottom `受け取る` button turns `primary`.
    pitem_selected = _view(
        _el("button", "中間試験 888", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "受け取る", 0.324, 0.826, 0.354, 0.059, state="primary"),
        _el("text", "3/36", 0.463, 0.050, 0.126, 0.030),
        _el("text", "10", 0.539, 0.083, 0.070, 0.029),
        _el("text", "はつぼしメダル(橙)", 0.298, 0.389, 0.385, 0.028),
        _el("text", "レッスン開始時、スド（R以上）が", 0.157, 0.430, 0.668, 0.028),
        _el("text", "21枚以上の場合、", 0.152, 0.458, 0.272, 0.029),
        _el("text", "好調5ターン", 0.285, 0.488, 0.202, 0.025),
        ts=2.0,
    )
    rep_s = produce.scout_scene(pitem_selected, guard=guard)
    assert rep_s["screen"] == "drink_pick"
    assert rep_s["parsed"]["is_pitem"] is True
    assert rep_s["parsed"]["selected_name"] == "はつぼしメダル(橙)"
    assert rep_s["recommendation"]["action"] == "confirm_pitem"
    assert rep_s["recommendation"]["pick"] == "はつぼしメダル(橙)"
    assert "resulting_drinks" not in rep_s["recommendation"]
    assert rep_s["planned_tap"]["label"] == "受け取る"
    assert guard.check_tap(pitem_selected, rep_s["planned_tap"]["label"], rep_s["planned_tap"]["reason"])["decision"] == "allow"

    # Selected P-item whose effect mentions `ターン開始時` / `レッスン終了時` must NOT be misclassified as `popup_reward`.
    pitem_turn_start = _view(
        _el("button", "中間試験 888", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "受け取る", 0.324, 0.826, 0.354, 0.059, state="primary"),
        _el("text", "はつぼしブレス", 0.298, 0.389, 0.385, 0.028),
        _el("text", "ターン開始時、好調2ターン", 0.157, 0.430, 0.668, 0.028),
    )
    rep_ts = produce.scout_scene(pitem_turn_start)
    assert rep_ts["screen"] == "drink_pick"
    assert rep_ts["planned_tap"]["label"] == "受け取る"

    # A picker without an observed slot gets no tap. A subsequent visible confirmation can proceed.
    r = FakeProduceRun(
        [pitem_unselected, pitem_selected],
        args={"dry_run": "0", "plan": "センス", "max_steps": "2"},
        data_dir=tmp_path,
    )
    asyncio.run(produce.produce_play(r))
    assert [lbl for lbl, _, _ in r.taps] == ["受け取る"]
    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["drinks"] == []

    # Headerless selected skill card picker (prompt replaced by card name, no 獲得ガイド/カード除去/再抽選)
    # still classifies as `card_pick` and confirms via `受け取る`.
    card_selected_headerless = _view(
        _el("button", "中間まで 6週", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("text", "静かな意志+", 0.380, 0.390, 0.239, 0.031),
        _el("text", "集中+4", 0.304, 0.462, 0.109, 0.025),
        _el("button", "受け取る", 0.324, 0.826, 0.354, 0.059, state="primary"),
    )
    rep_ch = produce.scout_scene(card_selected_headerless)
    assert rep_ch["screen"] == "card_pick"
    assert rep_ch["recommendation"]["pick"] == "静かな意志+"
    assert rep_ch["planned_tap"]["label"] == "受け取る"

    # Kanji `力ード除去` (PP-OCR `力` for katakana `カ`) still classifies as `card_pick`.
    card_kanji_ka = _view(
        _el("button", "力ード除去", 0.074, 0.834, 0.209, 0.040, state="dim"),
        _el("button", "受け取る", 0.293, 0.823, 0.391, 0.066, state="secondary"),
    )
    assert produce.classify_produce_screen(card_kanji_ka) == "card_pick"


def test_post_midterm_card_selected_never_misclassified_as_battle_and_confirms_acquire():
    # Live regression from `40_post_midterm_card_selected.jpg`: post-midterm `SELECT 獲得`
    # with `王者の風格` selected whose description mentions `ターンスキップ時` & `2ターン後` & `集中+3`.
    for skip_line, turn_line in (
        ("以降、タースップ時、", "2夕ーン後、…"),
        ("以降、ターンスキップ時、", "2ターン後、…"),
    ):
        selected_select_acquire = _view(
            _el("button", "SELECT 獲得", 0.000, 0.022, 0.396, 0.044, state="secondary"),
            _el("icon", "王者の風格", 0.263, 0.022, 0.217, 0.091),
            _el("button", "-6", 0.880, 0.083, 0.074, 0.037, state="dim"),
            _el("text", "好調3ターン", 0.319, 0.118, 0.209, 0.027),
            _el("text", "集中+3", 0.319, 0.141, 0.154, 0.028),
            _el("text", "スキルカード使用数追加+1", 0.317, 0.165, 0.387, 0.023),
            _el("text", skip_line, 0.283, 0.185, 0.343, 0.026),
            _el("text", "次のターン、", 0.265, 0.210, 0.156, 0.022),
            _el("text", "パラメータ上昇量増加", 0.422, 0.209, 0.326, 0.024),
            _el("text", "110%（1タ）・スド使用数追加+1・", 0.263, 0.231, 0.659, 0.024),
            _el("text", "スキルカードを2枚引く", 0.267, 0.255, 0.287, 0.021),
            _el("text", turn_line, 0.261, 0.274, 0.189, 0.028),
            _el("button", "SELECT", 0.324, 0.878, 0.124, 0.058, state="primary"),
            _el("button", "獲得", 0.448, 0.878, 0.230, 0.058, state="primary"),
        )
        rep = produce.scout_scene(selected_select_acquire)
        assert rep["screen"] == "card_pick"
        assert rep["recommendation"]["action"] == "confirm_card"
        assert rep["recommendation"]["pick"] == "王者の風格"
        assert rep["planned_tap"]["label"] == "獲得"
        assert rep["planned_tap"]["point"][1] >= 0.85

    # Selected 3-pick card modal with bottom `受け取る` (`primary`) + battle-sounding card text
    # must NEVER trigger `lesson_or_exam` and must confirm via `受け取る`.
    receive_card_selected = _view(
        _el("button", "獲得ガイド", 0.746, 0.326, 0.176, 0.031, state="dim"),
        _el("text", "王者の風格", 0.360, 0.385, 0.280, 0.030),
        _el("text", "以降、ターンスキップ時、2ターン後、パラメータ上昇", 0.150, 0.440, 0.700, 0.030),
        _el("text", "レッスン中1回 好調3ターン", 0.180, 0.480, 0.600, 0.028),
        _el("button", "受け取る", 0.324, 0.825, 0.354, 0.060, state="primary"),
        _el("button", "再抽選", 0.772, 0.839, 0.154, 0.036, state="secondary"),
    )
    rep_recv = produce.scout_scene(receive_card_selected)
    assert rep_recv["screen"] == "card_pick"
    assert rep_recv["recommendation"]["action"] == "confirm_card"
    assert rep_recv["recommendation"]["pick"] == "王者の風格"
    assert rep_recv["planned_tap"]["label"] == "受け取る"


def test_dialogue_speaker_name_not_treated_as_event_choice_vs_real_choices():
    # Commu dialogue screen with speaker pill `リーリヤ` at y ≈ 0.72 and dialogue text below:
    # must NOT treat `リーリヤ` as a choice pill; must advance via `早送り` / `スキップ`.
    dialogue_ff = _view(
        _el("button", "リーリヤ", 0.052, 0.708, 0.389, 0.036, state="secondary"),
        _el("text", "……はい。これからも、", 0.172, 0.761, 0.319, 0.030),
        _el("text", "よろしくお願いします……！", 0.104, 0.793, 0.378, 0.028),
        _el("button", "ゆ早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    ev_ff = produce.parse_event_screen(dialogue_ff)
    assert ev_ff.choices == []
    rep_ff = produce.scout_scene(dialogue_ff)
    assert rep_ff["screen"] == "event_choice"
    assert rep_ff["recommendation"]["action"] == "fast_forward"
    assert rep_ff["planned_tap"]["label"] == "ゆ早送り"

    # Same dialogue screen with top-right `スキップ` button -> skips dialogue cleanly.
    dialogue_skip = _view(
        _el("button", "スキップ", 0.820, 0.040, 0.150, 0.040, state="secondary"),
        _el("button", "リーリヤ", 0.052, 0.708, 0.389, 0.036, state="secondary"),
        _el("text", "……はい。これからも、よろしくお願いします……！", 0.104, 0.770, 0.650, 0.030),
        _el("button", "ゆ早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    ev_skip = produce.parse_event_screen(dialogue_skip)
    assert ev_skip.choices == []
    rep_skip = produce.scout_scene(dialogue_skip)
    assert rep_skip["screen"] == "event_choice"
    assert rep_skip["recommendation"]["action"] == "skip"
    assert rep_skip["planned_tap"]["label"] == "スキップ"

    # Real full-width choice pills (even one at y ≈ 0.70) remain recognised as choices.
    real_choices = _view(
        _el("button", "水分補給もお忘れなく", 0.074, 0.596, 0.852, 0.058, state="secondary"),
        _el("button", "わくわくしてますね", 0.074, 0.675, 0.852, 0.058, state="secondary"),
        _el("button", "ゆ早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    ev_real = produce.parse_event_screen(real_choices)
    assert [c.text for c in ev_real.choices] == ["水分補給もお忘れなく", "わくわくしてますね"]


def test_live_week6_commu_primary_speaker_and_merged_skip(tmp_path: Path):
    """Live Week 6 commu: primary-colored speaker nameplate + merged `SKIPDD AUTO` taps SKIP, not speaker."""
    guard = produce.ProduceGuard()
    live_commu = _view(
        _el("button", "怒りの理由一手毬の場合 こいつらめんどくさ", 0.0222, 0.075, 0.4019, 0.0542, state="dim"),
        _el("button", "ことね", 0.0556, 0.7073, 0.3926, 0.0344, state="primary"),
        _el("text", "ヘビって、あのヘビ?", 0.1019, 0.7625, 0.3685, 0.0271),
        _el("text", "SKIPDD AUTO", 0.2222, 0.9167, 0.5278, 0.0365),
        _el("text", "早送り", 0.8056, 0.925, 0.1278, 0.025),
        ts=1.0,
    )
    ev = produce.parse_event_screen(live_commu)
    assert ev.choices == []
    assert ev.selected_choice is None
    assert ev.skip_el is not None
    assert ev.skip_el.centre[0] < 0.36

    rep = produce.scout_scene(live_commu, guard=guard)
    assert rep["screen"] == "event_choice"
    assert rep["recommendation"]["action"] == "skip"
    assert rep["planned_tap"]["label"] == "SKIP"
    assert rep["planned_tap"]["point"][0] < 0.36
    audit = guard.check_tap(live_commu, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Fallback when OCR drops SKIP but keeps bottom-bar AUTO/ログ.
    dropped_skip = _view(
        _el("button", "手毬", 0.0556, 0.7073, 0.3926, 0.0344, state="primary"),
        _el("text", "なによ、それ", 0.1019, 0.7625, 0.30, 0.0271),
        _el("text", "AUTO", 0.62, 0.92, 0.12, 0.03),
    )
    rep_fb = produce.scout_scene(dropped_skip, guard=guard)
    assert rep_fb["recommendation"]["action"] == "skip"
    assert rep_fb["planned_tap"]["point"][0] < 0.36

    # Advancing dialogue lines across alternating speakers must NOT trip 2-step loop detection.
    lines = [
        _view(
            _el("button", "ことね" if i % 2 == 0 else "手毬", 0.0556, 0.7073, 0.3926, 0.0344, state="primary"),
            _el("text", f"セリフ{i}", 0.1019, 0.7625, 0.30, 0.0271),
            _el("text", "SKIPDD AUTO", 0.2222, 0.9167, 0.5278, 0.0365),
            ts=float(i + 1),
        )
        for i in range(6)
    ]
    r = FakeProduceRun(lines, args={"dry_run": "0", "deals": "8", "max_steps": "6"}, data_dir=tmp_path)
    out = asyncio.run(produce.produce_play(r))
    assert "repeated screen loop" not in out


def test_produce_play_persists_terminal_status_on_battle_failure_and_cancel(tmp_path: Path, monkeypatch):
    from gk.agent import road

    async def failing_play_battle(*_args, **_kwargs):
        raise RuntimeError("wait_ready gave up")

    monkeypatch.setattr(road, "play_battle", failing_play_battle)

    battle_view = _view(
        _el("text", "残りターン 7", 0.05, 0.04),
        _el("button", "SKIP", 0.85, 0.58),
        ts=11.0,
    )
    r = FakeProduceRun([battle_view], args={"dry_run": "0", "deals": "8", "max_steps": "5"}, data_dir=tmp_path)
    with pytest.raises(RuntimeError, match="wait_ready gave up"):
        asyncio.run(produce.produce_play(r))

    run_files = list((tmp_path / "produce" / "runs").glob("*.json"))
    assert len(run_files) == 1
    saved = json.loads(run_files[0].read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    jsonl_lines = [
        json.loads(ln)
        for ln in run_files[0].with_suffix(".jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert jsonl_lines[-1]["event"] == "failed"
    assert "wait_ready gave up" in jsonl_lines[-1]["error"]

    # Cancellation during battle handoff persists `stopped` instead of leaving `running`.
    async def cancelled_play_battle(*_args, **_kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(road, "play_battle", cancelled_play_battle)
    tmp_cancel = tmp_path / "cancel_run"
    r_cancel = FakeProduceRun([battle_view], args={"dry_run": "0", "deals": "8", "max_steps": "5"}, data_dir=tmp_cancel)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(produce.produce_play(r_cancel))

    cancel_files = list((tmp_cancel / "produce" / "runs").glob("*.json"))
    assert len(cancel_files) == 1
    saved_cancel = json.loads(cancel_files[0].read_text(encoding="utf-8"))
    assert saved_cancel["status"] == "stopped"


def test_post_midterm_select_loop_skip_text_detail_modal_and_preview_pane(tmp_path: Path):
    # 1. Live regression from `41_post_midterm_select_loop.jpg`: `スキルカード詳細` modal
    #    with dimmed background `X キャンセル` / `決定` at y=0.027 and active `閉じる` at y=0.906.
    #    Must close via `閉じる` (NEVER the dimmed top `決定`) and NEVER match `以降、ターンスキップ時、`
    #    or top `X キャンセル` as `skip_el`.
    detail_modal = _view(
        _el("button", "X キャンセル", 0.126, 0.000, 0.356, 0.054, state="dim"),
        _el("button", "決定", 0.520, 0.000, 0.356, 0.054, state="dim"),
        _el("button", "スキルカード詳細", 0.037, 0.093, 0.763, 0.049, state="dim"),
        _el("button", "閉じる", 0.324, 0.876, 0.354, 0.060, state="secondary"),
        _el("text", "SELECT", 0.011, 0.029, 0.083, 0.025),
        _el("text", "王者の風格", 0.291, 0.171, 0.211, 0.031),
        _el("text", "以降、ターンスキップ時、", 0.324, 0.287, 0.418, 0.024),
        ts=1.0,
    )
    cp_detail = produce.parse_card_offers(detail_modal)
    assert cp_detail.skip_el is None
    rep_detail = produce.scout_scene(detail_modal)
    assert rep_detail["screen"] == "setup_modal"
    assert rep_detail["planned_tap"]["label"] == "閉じる"
    assert rep_detail["planned_tap"]["point"][1] >= 0.85

    # 2. Mandatory `SELECT 獲得` with `王者の風格` in the top preview box (`y < 0.30`) and
    #    `以降、ターンスキップ時、` in its description:
    #    - `skip_el` must be None (effect text NEVER matched as skip button).
    #    - Top preview title (`y < 0.30`) must NEVER be exposed as a tappable candidate.
    #    - Even when the bottom button is merged (`SELECT 獲得`) or read as `secondary`, AND
    #      even if `王者の風格` is already in `state.deck`, it must confirm cleanly via bottom confirm.
    for btn_label, btn_state in (("獲得", "primary"), ("SELECT 獲得", "primary"), ("獲得", "secondary")):
        select_acquire = _view(
            _el("button", "SELECT 獲得", 0.000, 0.022, 0.396, 0.044, state="secondary"),
            _el("icon", "王者の風格", 0.263, 0.022, 0.217, 0.091),
            _el("text", "好調3ターン", 0.319, 0.118, 0.209, 0.027),
            _el("text", "以降、ターンスキップ時、", 0.283, 0.185, 0.343, 0.026),
            _el("button", btn_label, 0.448, 0.878, 0.230, 0.058, state=btn_state),
            ts=2.0,
        )
        cp = produce.parse_card_offers(select_acquire)
        assert cp.skip_el is None
        assert cp.selected_name == "王者の風格"
        assert cp.candidates == []
        assert cp.confirm_el is not None and cp.confirm_el.centre[1] >= 0.85

        st = produce.ProduceState(run_id="t-select-loop", plan="センス")
        st.add_card("王者の風格")
        rep = produce.scout_scene(select_acquire, st, deals=8)
        assert rep["screen"] == "card_pick"
        assert rep["recommendation"]["action"] == "confirm_card"
        assert rep["recommendation"]["pick"] == "王者の風格"
        assert rep["planned_tap"]["label"] == btn_label
        assert rep["planned_tap"]["point"][1] >= 0.85

    # 3. Without a verified grid tile, never tap the preview or guess a slot.
    select_dim = _view(
        _el("button", "SELECT 獲得", 0.000, 0.022, 0.396, 0.044, state="secondary"),
        _el("icon", "王者の風格", 0.263, 0.022, 0.217, 0.091),
        _el("text", "以降、ターンスキップ時、", 0.283, 0.185, 0.343, 0.026),
        _el("button", "獲得", 0.448, 0.878, 0.230, 0.058, state="dim"),
    )
    rep_dim = produce.scout_scene(select_dim)
    assert rep_dim["screen"] == "card_pick"
    assert rep_dim["recommendation"]["action"] == "wait_reward_tiles"
    assert rep_dim["planned_tap"] is None

    # 4. Live `produce_play` stops cleanly if an identical screen/tap or 2-step cycle repeats.
    loop_a = _view(
        _el("button", "スキルカード詳細", 0.037, 0.093, 0.763, 0.049, state="dim"),
        _el("button", "閉じる", 0.324, 0.876, 0.354, 0.060, state="secondary"),
        ts=10.0,
    )
    loop_b = _view(
        _el("button", "Pドリンク詳細", 0.037, 0.093, 0.763, 0.049, state="dim"),
        _el("button", "閉じる", 0.324, 0.876, 0.354, 0.060, state="secondary"),
        ts=11.0,
    )
    r_loop = FakeProduceRun(
        [loop_a, loop_b, loop_a, loop_b, loop_a, loop_b, loop_a],
        args={"dry_run": "0", "max_steps": "20"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r_loop))
    assert "repeated screen loop" in summary
    assert len(r_loop.taps) == 5
    log = next(produce.runs_dir(tmp_path).glob("*.jsonl"))
    last = json.loads(log.read_text().splitlines()[-1])
    assert last["reason"] == "Repeated plan for 「閉じる」"
    assert produce._compact_recent_step(last)["reason"] == last["reason"]


def test_select_acquire_confirm_modal_picker_skip_and_jittery_cycle_breaker(tmp_path: Path):
    # 1. Live regression from `42_select_acquire_modal.jpg`: `レジェンドスキルカード獲得確認`
    #    confirmation modal rendered over `SELECT 獲得` with `X キャンセル` (left) and primary
    #    `決定` (right). Must classify as `setup_modal` and confirm via `決定` (NEVER `X キャンセル`).
    acquire_modal = _view(
        _el("button", "SELECT獲得", 0.000, 0.022, 0.396, 0.044, state="dim"),
        _el("icon", "王者の風格", 0.263, 0.022, 0.217, 0.090),
        _el("button", "レジェンドスキルカード獲得確認", 0.037, 0.139, 0.767, 0.050, state="dim"),
        _el("text", "獲得しますか?", 0.072, 0.280, 0.259, 0.024),
        _el("text", "王者の風格", 0.280, 0.366, 0.217, 0.031),
        _el("text", "レジェンドスキルカド所持可能枚数あと1枚", 0.078, 0.716, 0.806, 0.024),
        _el("text", "次回以降表示しない", 0.354, 0.772, 0.319, 0.024),
        _el("button", "X キャンセル", 0.126, 0.876, 0.352, 0.060, state="secondary"),
        _el("button", "決定", 0.520, 0.877, 0.354, 0.059, state="primary"),
        ts=20.0,
    )
    st = produce.ProduceState(run_id="t-acquire-modal", plan="センス")
    st.add_card("王者の風格")
    rep = produce.scout_scene(acquire_modal, st, deals=8)
    assert rep["screen"] == "setup_modal"
    assert rep["planned_tap"]["label"] == "決定"
    assert rep["planned_tap"]["point"][0] >= 0.50
    assert rep["planned_tap"]["point"][1] >= 0.85

    # Even if OCR corrupts the modal title, side-by-side `X キャンセル` + primary `決定` over
    # `SELECT 獲得` must still classify as `setup_modal` and tap `決定`.
    acquire_modal_noisy_title = _view(
        _el("button", "SELECT獲得", 0.000, 0.022, 0.396, 0.044, state="dim"),
        _el("button", "レジェンドスルド確認", 0.037, 0.139, 0.767, 0.050, state="dim"),
        _el("text", "王者の風格", 0.280, 0.366, 0.217, 0.031),
        _el("button", "X キャンセル", 0.126, 0.876, 0.352, 0.060, state="secondary"),
        _el("button", "決定", 0.520, 0.877, 0.354, 0.059, state="primary"),
        ts=21.0,
    )
    rep_noisy = produce.scout_scene(acquire_modal_noisy_title, st, deals=8)
    assert rep_noisy["screen"] == "setup_modal"
    assert rep_noisy["planned_tap"]["label"] == "決定"

    # 2. `_find_picker_skip()` must NEVER match `キャンセル` or `X キャンセル` (modal cancels),
    #    while still matching real picker skip buttons (`スキップ`, `受け取らない`, `獲得しない`).
    cancel_only = _view(
        _el("button", "X キャンセル", 0.126, 0.876, 0.352, 0.060, state="secondary"),
        _el("button", "キャンセル", 0.126, 0.800, 0.352, 0.060, state="secondary"),
    )
    assert produce._find_picker_skip(cancel_only) is None
    assert produce.parse_card_offers(acquire_modal).skip_el is None

    for valid_skip in ("スキップ", "SKIP", "受け取らない", "獲得しない"):
        v_skip = _view(_el("button", valid_skip, 0.126, 0.876, 0.352, 0.060, state="secondary"))
        found = produce._find_picker_skip(v_skip)
        assert found is not None and found.text == valid_skip

    # 3. `produce_play()` loop breaker must stop a 2-step alternating cycle cleanly within <= 8
    #    steps even when background OCR elements jitter on every single frame, and persist
    #    `state.status = "stopped"`.
    jitter_scenes = []
    for i in range(12):
        if i % 2 == 0:
            jitter_scenes.append(_view(
                _el("button", "SELECT 獲得", 0.000, 0.022, 0.396, 0.044, state="secondary"),
                _el("icon", "王者の風格", 0.263, 0.022, 0.217, 0.091),
                _el("text", f"好調3ターン jitter_{i}", 0.319, 0.118, 0.209, 0.027),
                _el("button", "獲得", 0.448 + (i % 3) * 0.002, 0.878, 0.230, 0.058, state="primary"),
                ts=100.0 + i,
            ))
        else:
            jitter_scenes.append(_view(
                _el("button", "レジェンドスキルカード獲得確認", 0.037, 0.139, 0.767, 0.050, state="dim"),
                _el("text", f"獲得しますか? noise_{i}", 0.072, 0.280, 0.259, 0.024),
                _el("button", "X キャンセル", 0.126, 0.876, 0.352, 0.060, state="secondary"),
                _el("button", "決定", 0.520 + (i % 3) * 0.002, 0.877, 0.354, 0.059, state="primary"),
                ts=100.0 + i,
            ))
    tmp_2step = tmp_path / "cycle_2step"
    r_2step = FakeProduceRun(
        jitter_scenes,
        args={"dry_run": "0", "max_steps": "30"},
        data_dir=tmp_2step,
    )
    summary_2 = asyncio.run(produce.produce_play(r_2step))
    assert "repeated screen loop" in summary_2
    assert len(r_2step.taps) <= 7
    run_files_2 = list((tmp_2step / "produce" / "runs").glob("*.json"))
    assert len(run_files_2) == 1
    saved_2 = json.loads(run_files_2[0].read_text(encoding="utf-8"))
    assert saved_2["status"] == "stopped"

    # 4. 3-step repeating cycle (A, B, C, A, B, C, A, B, C) also stops cleanly with `stopped`.
    scenes_3 = []
    titles = ("スキルカード詳細", "Pドリンク詳細", "Pアイテム詳細")
    for i in range(12):
        scenes_3.append(_view(
            _el("button", titles[i % 3], 0.037, 0.093, 0.763, 0.049, state="dim"),
            _el("text", f"frame_noise_{i}", 0.20, 0.30, 0.30, 0.03),
            _el("button", "閉じる", 0.324, 0.876, 0.354, 0.060, state="secondary"),
            ts=200.0 + i,
        ))
    tmp_3step = tmp_path / "cycle_3step"
    r_3step = FakeProduceRun(
        scenes_3,
        args={"dry_run": "0", "max_steps": "30"},
        data_dir=tmp_3step,
    )
    summary_3 = asyncio.run(produce.produce_play(r_3step))
    assert "repeated screen loop" in summary_3
    assert len(r_3step.taps) <= 8
    run_files_3 = list((tmp_3step / "produce" / "runs").glob("*.json"))
    assert len(run_files_3) == 1
    saved_3 = json.loads(run_files_3[0].read_text(encoding="utf-8"))
    assert saved_3["status"] == "stopped"


def test_week11_rest_confirm_modal_and_late_produce_flow(tmp_path: Path):
    # 1. Exact live regression from `43_week11_rest_confirm.jpg` (Week 11 rest confirmation modal):
    #    must classify as `setup_modal`, pass `ProduceGuard`, and tap primary `休む` (never `休み確認`
    #    header or `× キャンセル`).
    rest_modal = _view(
        _el("dialog", "休み確認", 0.037, 0.477, 0.928, 0.430),
        _el("button", "休み確認", 0.037, 0.477, 0.767, 0.050, state="secondary"),
        _el("button", "残り回数", 0.087, 0.784, 0.207, 0.029, state="primary"),
        _el("button", "× キャンセル", 0.130, 0.876, 0.352, 0.060, state="secondary"),
        _el("button", "休む", 0.520, 0.877, 0.354, 0.059, state="primary"),
        _el("text", "休んで体力を回復させますか?", 0.083, 0.554, 0.469, 0.024),
        _el("text", "（体力が25回復し、1週経過します）", 0.098, 0.580, 0.541, 0.027),
        _el("text", "28/36", 0.444, 0.721, 0.161, 0.032),
        _el("text", "プロデス中にあと4回", 0.413, 0.786, 0.391, 0.024),
        ts=43.0,
    )
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="t-week11-rest", plan="センス", week=11, stamina=3, max_stamina=36)
    rep = produce.scout_scene(rest_modal, st, deals=8, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "休む"
    assert rep["planned_tap"]["point"][0] >= 0.50
    assert rep["planned_tap"]["point"][1] >= 0.85
    assert guard.check_tap(rest_modal, "休む", "confirm rest")["decision"] == "allow"
    assert guard.check_tap(rest_modal, "決定", "confirm rest modal")["decision"] == "allow"

    # Even with a corrupted modal title, side-by-side `× キャンセル` (left) + primary confirm
    # (`休む` / `開始する` / `交換` / `進む` / `はい`) on the right must classify as `setup_modal`.
    for confirm_label in ("休む", "開始する", "交換", "進む", "はい"):
        noisy = _view(
            _el("dialog", "確認モーダル", 0.037, 0.477, 0.928, 0.430),
            _el("button", "× キャンセル", 0.130, 0.876, 0.352, 0.060, state="secondary"),
            _el("button", confirm_label, 0.520, 0.877, 0.354, 0.059, state="primary"),
            ts=44.0,
        )
        rep_n = produce.scout_scene(noisy, st, deals=8)
        assert rep_n["screen"] == "setup_modal", f"confirm_label={confirm_label}"
        assert rep_n["planned_tap"]["label"] == confirm_label

    # 2. Safe in-produce confirm modals for Weeks 11-18 (`お出かけ確認`, `追い込みレッスン確認`,
    #    `最終試験開始確認`, `中間試験開始確認`, `スキルカード強化確認`, `スキルカード削除確認`).
    for title, btn in (
        ("お出かけ確認", "決定"),
        ("追い込みレッスン確認", "開始する"),
        ("最終試験開始確認", "開始する"),
        ("中間試験開始確認", "開始する"),
        ("スキルカード強化確認", "決定"),
        ("スキルカード削除確認", "決定"),
    ):
        modal = _view(
            _el("dialog", title, 0.04, 0.45, 0.92, 0.45),
            _el("button", "キャンセル", 0.13, 0.88, 0.35, 0.06, state="secondary"),
            _el("button", btn, 0.52, 0.88, 0.35, 0.06, state="primary"),
        )
        rep_m = produce.scout_scene(modal, st, deals=8)
        assert rep_m["screen"] == "setup_modal", f"title={title}"
        assert rep_m["planned_tap"]["label"] == btn

    # 3. Weeks 11-18 schedule + Week 17 追い込みレッスン + Week 18 最終試験 + post-Final-Exam result.
    w11_view = _view(
        _el("text", "最終まで 7週", 0.05, 0.04),
        _el("text", "体力 28/36", 0.65, 0.04),
        _el("button", "ボーカルレッスン", 0.10, 0.72),
        _el("button", "休む", 0.72, 0.72),
    )
    ws11 = produce.parse_week_status(w11_view)
    assert ws11.week == 11
    assert ws11.phase == "final"
    assert ws11.weeks_to_exam == 7

    w17_oikomi = _view(
        _el("text", "最終まで 1週", 0.05, 0.04),
        _el("text", "体力 26/36", 0.65, 0.04),
        _el("button", "ボーカル 追い込みレッスン", 0.10, 0.72),
        _el("button", "ダンス 追い込みレッスン", 0.40, 0.72),
        _el("button", "ビジュアル 追い込みレッスン", 0.70, 0.72),
    )
    ws17 = produce.parse_week_status(w17_oikomi)
    assert ws17.week == 17
    assert ws17.next_is_exam is True
    assert len([o for o in ws17.options if o.kind == "oikomi"]) == 3
    rep17 = produce.scout_scene(w17_oikomi, st, deals=8)
    assert rep17["screen"] == "week_schedule"
    assert rep17["recommendation"]["kind"] == "oikomi"

    w18_exam = _view(
        _el("text", "体力 30/36", 0.65, 0.04),
        _el("button", "最終試験", 0.30, 0.75, 0.40, 0.08, state="primary"),
    )
    rep18 = produce.scout_scene(w18_exam, st, deals=8)
    assert rep18["screen"] == "week_schedule"
    assert rep18["recommendation"]["kind"] == "exam"
    assert rep18["planned_tap"]["label"] == "最終試験"

    # End-to-end `produce_play` from Week 11 rest confirm -> Final exam ranking -> Produce result.
    ranking_view = _view(
        _el("text", "1st 18,450 Pt", 0.15, 0.32),
        _el("text", "2nd 14,200 Pt", 0.15, 0.40),
        _el("button", "次へ", 0.35, 0.88, 0.30, 0.06, state="primary"),
        ts=45.0,
    )
    result_view = _view(
        _el("text", "プロデュース結果", 0.20, 0.06),
        _el("text", "評価ランク S+", 0.25, 0.24),
        _el("text", "最終評価 14,520", 0.25, 0.34),
        _el("text", "メモリー生成", 0.25, 0.56),
        _el("button", "完了", 0.35, 0.88, 0.30, 0.06, state="primary"),
        ts=46.0,
    )
    r = FakeProduceRun(
        [rest_modal, ranking_view, result_view],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "week11_to_result",
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete: rank S+, score 14,520" in summary
    assert [t[0] for t in r.taps] == ["休む", "次へ", "完了"]


def test_in_produce_heal_transition_waits_while_non_hud_unknown_stops(tmp_path: Path, monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)

    # 1. Exact live regression: 5-frame `休む` heal animation (`3/36 -> 28/36` with `審查基準`)
    #    followed by Week 12 schedule must wait cleanly without stopping, sleeping >= 1.0s per frame.
    heal_frames = [
        _view(
            _el("text", "950 審查基準", 0.05, 0.04),
            _el("text", "三", 0.90, 0.04),
            _el("text", "休む", 0.72, 0.80),
            _el("text", "3/36", 0.44, 0.72),
            ts=100.0,
        ),
        _view(
            _el("text", "950 審查基準", 0.05, 0.04),
            _el("text", "雪", 0.50, 0.50),
            _el("text", "三", 0.90, 0.04),
            _el("text", "休む", 0.72, 0.80),
            _el("text", "28/36", 0.44, 0.72),
            ts=101.0,
        ),
        _view(
            _el("text", "950 審查基準", 0.05, 0.04),
            _el("text", "+'", 0.52, 0.50),
            _el("text", "三", 0.90, 0.04),
            _el("text", "休む", 0.72, 0.80),
            _el("text", "28/36", 0.44, 0.72),
            ts=102.0,
        ),
        _view(
            _el("text", "950 審査基準", 0.05, 0.04),
            _el("text", "最終まで", 0.08, 0.08),
            _el("text", "28/36", 0.44, 0.72),
            ts=103.0,
        ),
        _view(
            _el("text", "950 審査基準", 0.05, 0.04),
            _el("text", "28/36", 0.44, 0.72),
            ts=104.0,
        ),
    ]
    for hf in heal_frames:
        assert produce.classify_produce_screen(hf) == "unknown"
        assert produce._is_produce_hud_transition(hf) is True

    week12_view = _view(
        _el("text", "最終試験まであと6週", 0.05, 0.04),
        _el("text", "体力 28/36", 0.65, 0.04),
        _el("text", "Vo 820", 0.05, 0.14),
        _el("button", "SPボーカルレッスン", 0.10, 0.72),
        _el("button", "休む", 0.72, 0.72),
        ts=105.0,
    )
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=106.0,
    )

    r_heal = FakeProduceRun(
        [*heal_frames, week12_view, result_view],
        args={"dry_run": "0", "deals": "8", "max_steps": "15"},
        data_dir=tmp_path / "heal_ok",
    )
    summary_heal = asyncio.run(produce.produce_play(r_heal))
    assert "produce complete: rank S, score 16,000" in summary_heal
    assert [t[0] for t in r_heal.taps] == ["SPボーカルレッスン", "完了"]
    saved = json.loads(next((tmp_path / "heal_ok" / "produce" / "runs").glob("*.json")).read_text())
    assert [produce._compact_recent_step(e)["wait_kind"] for e in saved["history"][:5]] == ["in-produce transition"] * 5
    assert sleeps == [produce.UNKNOWN_RETRY_SLEEP_S] * 5

    # 2. Genuinely stuck non-HUD unknown screen stops safely after 4 retries with UNKNOWN_RETRY_SLEEP_S pauses.
    sleeps.clear()
    stuck_unknown = _view(_el("text", "予期しない画面", 0.3, 0.5), ts=200.0)
    assert produce.classify_produce_screen(stuck_unknown) == "unknown"
    assert produce._is_produce_hud_transition(stuck_unknown) is False

    r_stuck = FakeProduceRun(
        [stuck_unknown],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "stuck_non_hud",
    )
    summary_stuck = asyncio.run(produce.produce_play(r_stuck))
    assert summary_stuck == "stopped safely on unknown screen after 4 step(s)"
    assert r_stuck.taps == []
    assert sleeps == [produce.UNKNOWN_RETRY_SLEEP_S] * 3

    saved_stuck = json.loads(next((tmp_path / "stuck_non_hud" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved_stuck["status"] == "stopped"
    last = produce._compact_recent_step(saved_stuck["history"][-1])
    assert last["wait_kind"] == "unknown screen" and "limit reached" in last["reason"]

    # 3. A static HUD without controls receives no taps.
    sleeps.clear()
    r_stuck_hud = FakeProduceRun(
        [heal_frames[0]],
        args={"dry_run": "0", "max_steps": str(produce.IN_PRODUCE_TRANSITION_MAX_RETRIES + 6)},
        data_dir=tmp_path / "stuck_hud",
    )
    summary_stuck_hud = asyncio.run(produce.produce_play(r_stuck_hud))
    assert summary_stuck_hud == f"stopped safely on unknown screen after {produce.IN_PRODUCE_TRANSITION_MAX_RETRIES} step(s)"
    assert r_stuck_hud.taps == []
    assert sleeps == [produce.UNKNOWN_RETRY_SLEEP_S] * (produce.IN_PRODUCE_TRANSITION_MAX_RETRIES - 1)


def test_pdrink_overflow_modal_and_post_lesson_stat_transition(tmp_path: Path):
    """Regression for live `44_pdrink_overflow.jpg` (Pドリンク所持上限) and post-lesson `UP! /3000` transition."""
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="t-pdrink-overflow", plan="センス", week=12, stamina=20, max_stamina=36)

    # 1. Exact OCR elements from `44_pdrink_overflow.jpg`:
    #    1 drink already selected (`好調3ターン`, wide button), `残す` dimmed, `あと2個選択`.
    overflow_step1 = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("button", "固定体力消費2", 0.239, 0.663, 0.280, 0.058, state="secondary"),
        _el("button", "好調3ターン", 0.076, 0.743, 0.850, 0.083, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.067, 0.170, 0.611, 0.027),
        _el("text", "保持しておくドンク選んでください。", 0.072, 0.200, 0.617, 0.024),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "札か捨札にあるアイドル固有スル", 0.226, 0.327, 0.574, 0.024),
        _el("text", "カード1枚を手札に移動", 0.224, 0.353, 0.367, 0.027),
        _el("text", "消費体力減少3夕ーン", 0.291, 0.383, 0.328, 0.024),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        _el("text", "スド使用数追加+1", 0.233, 0.528, 0.476, 0.024),
        _el("text", "パラメータ上昇量增加", 0.293, 0.605, 0.343, 0.027),
        _el("text", "30%(3ターン)", 0.222, 0.634, 0.256, 0.025),
        _el("text", "消費体力減少3ターン", 0.289, 0.662, 0.332, 0.027),
        _el("text", "あと2個選択", 0.383, 0.902, 0.567, 0.070),
        ts=44.0,
    )
    rep1 = produce.scout_scene(overflow_step1, st, deals=8, guard=guard)
    assert rep1["screen"] == "drink_pick"
    assert rep1["parsed"]["is_overflow"] is True
    assert rep1["parsed"]["remaining_select"] == 2
    assert rep1["parsed"]["confirm_enabled"] is False
    rows1 = rep1["parsed"]["overflow_rows"]
    assert len(rows1) == 4
    assert [r["section"] for r in rows1] == ["received", "held", "held", "held"]
    assert [r["selected"] for r in rows1] == [False, False, False, True]
    assert rep1["recommendation"]["action"] == "select_overflow_drink"
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] != "残す"
    assert rep1["planned_tap"]["label"] != "好調3ターン"
    assert guard.check_tap(overflow_step1, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # 2. After selecting row 0 (`受け取ったドリンク`), `あと1個選択` remains; must pick next unselected row.
    overflow_step2 = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("button", "札か捨札にあるアイドル固有スル カード1枚を手札に移動", 0.076, 0.318, 0.850, 0.095, state="dim"),
        _el("button", "好調3ターン", 0.076, 0.743, 0.850, 0.083, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.067, 0.170, 0.611, 0.027),
        _el("text", "保持しておくドリンクを選んでください。", 0.072, 0.200, 0.617, 0.024),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        _el("text", "スド使用数追加+1", 0.233, 0.528, 0.476, 0.024),
        _el("text", "パラメータ上昇量增加", 0.293, 0.605, 0.343, 0.027),
        _el("text", "30%(3ターン)", 0.222, 0.634, 0.256, 0.025),
        _el("text", "消費体力減少3ターン", 0.289, 0.662, 0.332, 0.027),
        _el("text", "あと1個選択", 0.383, 0.902, 0.567, 0.070),
        ts=45.0,
    )
    rep2 = produce.scout_scene(overflow_step2, st, deals=8, guard=guard)
    assert rep2["screen"] == "drink_pick"
    assert rep2["parsed"]["is_overflow"] is True
    assert rep2["parsed"]["remaining_select"] == 1
    assert rep2["recommendation"]["action"] == "select_overflow_drink"
    assert rep2["recommendation"]["row_index"] in (1, 2)
    assert rep2["planned_tap"]["point"][1] != rep1["planned_tap"]["point"][1]

    # 3. Once 3 drinks are selected, `残す` turns `primary` and `あとN個選択` disappears -> tap `残す`.
    overflow_step3 = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("button", "札か捨札にあるアイドル固有スル", 0.076, 0.318, 0.850, 0.095, state="dim"),
        _el("button", "スド使用数追加+1", 0.076, 0.498, 0.850, 0.085, state="dim"),
        _el("button", "好調3ターン", 0.076, 0.743, 0.850, 0.083, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="primary"),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.067, 0.170, 0.611, 0.027),
        _el("text", "保持しておくドリンクを選んでください。", 0.072, 0.200, 0.617, 0.024),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        _el("text", "パラメータ上昇量增加", 0.293, 0.605, 0.343, 0.027),
        ts=46.0,
    )
    rep3 = produce.scout_scene(overflow_step3, st, deals=8, guard=guard)
    assert rep3["screen"] == "drink_pick"
    assert rep3["parsed"]["is_overflow"] is True
    assert rep3["parsed"]["confirm_enabled"] is True
    assert rep3["parsed"]["remaining_select"] is None
    assert rep3["recommendation"]["action"] == "confirm_overflow"
    assert rep3["planned_tap"]["label"] == "残す"
    assert guard.check_tap(overflow_step3, "残す", "confirm P-drink overflow (残す)")["decision"] == "allow"

    # 4. Post-lesson stat-gain animation (`155 UP! | 771 | 616 | /3000`, `PERFECT`, `CLEAR`)
    #    must be treated as a produce HUD transition so `produce_play` waits cleanly for `次へ`.
    stat_anim = _view(
        _el("text", "155 UP!", 0.40, 0.45),
        _el("text", "771", 0.35, 0.50),
        _el("text", "616", 0.55, 0.50),
        _el("text", "/3000", 0.65, 0.50),
        ts=47.0,
    )
    assert produce.classify_produce_screen(stat_anim) == "unknown"
    assert produce._is_produce_hud_transition(stat_anim) is True

    for marker in ("PERFECT", "CLEAR", "155 UP!", "/3000"):
        v_mark = _view(_el("text", marker, 0.40, 0.40), ts=48.0)
        assert produce._is_produce_hud_transition(v_mark) is True, f"marker={marker}"


def test_katsudo_shikyu_and_sashiire_reward_tap_screen_and_overlay_guards(tmp_path: Path):
    """Regression for live `45_week13_katsudo_shikyu.jpg` (`活動支給` / `差し入れ` gift-box tap screen)."""
    guard = ProduceGuard()

    # 1. Exact OCR elements from `45_week13_katsudo_shikyu.jpg` (Week 13 `活動支給` with 2 glowing gift boxes).
    katsudo_view = _view(
        _el("button", "950 審查基準", 0.7352, 0.0167, 0.2222, 0.1104, state="secondary"),
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.45, 0.0385, 0.1611, 0.0312),
        _el("text", "270", 0.5093, 0.0719, 0.1, 0.0312),
        ts=130.0,
    )
    rep = produce.scout_scene(katsudo_view, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["screen_info"]["cues"] == ["活動支給"]
    assert rep["planned_tap"] is None

    # 2. `差し入れ` variant with standard `審査基準` + stamina HUD.
    sashiire_view = _view(
        _el("button", "950 審査基準", 0.7352, 0.0167, 0.2222, 0.1104, state="secondary"),
        _el("text", "差し入れ", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "25/36", 0.45, 0.0385, 0.1611, 0.0312),
        _el("text", "190", 0.5093, 0.0719, 0.1, 0.0312),
        ts=131.0,
    )
    rep_s = produce.scout_scene(sashiire_view, guard=guard)
    assert rep_s["screen"] == "popup_reward"
    assert rep_s["screen_info"]["cues"] == ["差し入れ"]
    assert rep_s["planned_tap"] is None

    # 3. Overlay picker opened FROM `活動支給` must NOT be misclassified as `popup_reward`.
    katsudo_drink_picker = _view(
        _el("button", "950 審查基準", 0.7352, 0.0167, 0.2222, 0.1104, state="secondary"),
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.45, 0.0385, 0.1611, 0.0312),
        _el("text", "受け取るPドリンクを選んでください", 0.12, 0.22, 0.76, 0.03),
        _el("button", "ブーストエキス", 0.20, 0.65, 0.20, 0.08),
        _el("button", "受け取る", 0.35, 0.85, 0.30, 0.06, state="primary"),
        ts=132.0,
    )
    assert produce.classify_produce_screen(katsudo_drink_picker) == "drink_pick"

    # 4. Danger cue over `活動支給` still hard-blocks as `danger`.
    katsudo_danger = _view(
        _el("button", "950 審查基準", 0.7352, 0.0167, 0.2222, 0.1104, state="secondary"),
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.45, 0.0385, 0.1611, 0.0312),
        _el("dialog", "消費確認", 0.15, 0.25, 0.70, 0.05),
        _el("text", "無償ジュエルを50消費しますか？", 0.15, 0.42, 0.70, 0.04),
        ts=133.0,
    )
    assert produce.classify_produce_screen(katsudo_danger) == "danger"

    # 5. If tapping `活動支給` doesn't change the screen, the loop breaker stops cleanly.
    r_loop = FakeProduceRun(
        [katsudo_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "katsudo_loop",
    )
    summary_loop = asyncio.run(produce.produce_play(r_loop))
    assert "stopped safely" in summary_loop
    assert r_loop.taps == []


def test_static_in_produce_hud_tap_to_advance_and_loop_breaker(tmp_path: Path, monkeypatch):
    """Static HUD content never supplies a skip target."""
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)

    static_banner = _view(
        _el("text", "155 UP!", 0.40, 0.45),
        _el("text", "771", 0.35, 0.50),
        _el("text", "/3000", 0.65, 0.50),
        _el("text", "23/36", 0.45, 0.04),
        ts=200.0,
    )
    assert produce.classify_produce_screen(static_banner) == "unknown"
    assert produce._is_produce_hud_transition(static_banner) is True

    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 17200", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=205.0,
    )

    # 1. Only the resulting 完了 control gets tapped.
    r_adv = FakeProduceRun(
        [static_banner, static_banner, static_banner, static_banner, result_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "static_hud_advance",
    )
    summary = asyncio.run(produce.produce_play(r_adv))
    assert "produce complete: rank S, score 17,200" in summary
    assert [t[0] for t in r_adv.taps] == ["完了"]
    saved = json.loads(next((tmp_path / "static_hud_advance" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["status"] == "done"
    assert len(saved["guard_audit"]) == 1
    assert all(a["decision"] == "allow" for a in saved["guard_audit"])

    # 2. Static HUD frame containing a modal `dialog` must NOT perform any skip/fallback tap.
    sleeps.clear()
    static_with_dialog = _view(
        _el("dialog", "確認中", 0.20, 0.30),
        _el("text", "950 審査基準", 0.74, 0.05),
        _el("text", "23/36", 0.45, 0.05),
        ts=210.0,
    )
    assert produce.classify_produce_screen(static_with_dialog) == "unknown"
    assert produce._is_produce_hud_transition(static_with_dialog) is True
    r_dlg = FakeProduceRun(
        [static_with_dialog],
        args={"dry_run": "0", "max_steps": str(produce.IN_PRODUCE_TRANSITION_MAX_RETRIES + 6)},
        data_dir=tmp_path / "static_hud_dialog",
    )
    summary_dlg = asyncio.run(produce.produce_play(r_dlg))
    assert summary_dlg == f"stopped safely on unknown screen after {produce.IN_PRODUCE_TRANSITION_MAX_RETRIES} step(s)"
    assert r_dlg.taps == []

    # 3. Permanently stuck static HUD screen caps skip taps at ANIMATION_SKIP_MAX_STREAK and stops cleanly.
    sleeps.clear()
    r_stuck = FakeProduceRun(
        [static_banner],
        args={"dry_run": "0", "max_steps": str(produce.IN_PRODUCE_TRANSITION_MAX_RETRIES + 6)},
        data_dir=tmp_path / "static_hud_stuck",
    )
    summary_stuck = asyncio.run(produce.produce_play(r_stuck))
    assert summary_stuck == f"stopped safely on unknown screen after {produce.IN_PRODUCE_TRANSITION_MAX_RETRIES} step(s)"
    assert r_stuck.taps == []
    saved_stuck = json.loads(next((tmp_path / "static_hud_stuck" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved_stuck["status"] == "stopped"
    assert all(a["decision"] == "allow" for a in saved_stuck["guard_audit"])


def test_pdrink_overflow_checkbox_x_and_picker_warning_pill():
    """Regression for `46_pdrink_overflow_2.jpg` and `44_pdrink_overflow.jpg`:
    1. Real `Pドリンク所持上限` overflow rows tap the right-side checkbox (`x = 0.875`),
       well clear of the left drink icon (`x <= 0.21`) that opens `Pドリンク詳細`.
    2. On the 2-step `受け取るPドリンク` picker, a bottom red `Pドリンク所持上限` warning pill
       next to the primary `受け取る` button must NOT trigger overflow-row fallback (`Pドリンク2`)
       and must instead confirm via `受け取る`.
    """
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="t-pdrink-overflow-2",
        plan="センス",
        week=13,
        stamina=23,
        max_stamina=36,
        drinks=["初星ホエイプロテイン", "初星ブーストエキス", "初星ミックススムージー"],
    )

    # 1. Real `Pドリンク所持上限` overflow modal (`44_pdrink_overflow.jpg`): every row's tap X
    #    must land in the right checkbox zone (x >= 0.80, well clear of the left icon x <= 0.21).
    real_overflow = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("button", "好調3ターン", 0.076, 0.743, 0.850, 0.083, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.067, 0.170, 0.611, 0.027),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "以降、ターン終了時、集中+1", 0.226, 0.340, 0.500, 0.026),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        _el("text", "スキルカード使用数追加+1", 0.233, 0.528, 0.476, 0.024),
        _el("text", "パラメータ上昇量増加 30%（3ターン）", 0.222, 0.634, 0.450, 0.026),
        _el("text", "あと2個選択", 0.383, 0.902, 0.567, 0.070),
        ts=146.0,
    )
    rep_ov = produce.scout_scene(real_overflow, st, deals=8, guard=guard)
    assert rep_ov["screen"] == "drink_pick"
    assert rep_ov["parsed"]["is_overflow"] is True
    assert rep_ov["recommendation"]["action"] == "select_overflow_drink"
    for row in rep_ov["parsed"]["overflow_rows"]:
        assert row["point"][0] == pytest.approx(.875)
        assert 0.80 <= row["point"][0] <= 0.91
    assert rep_ov["planned_tap"] is not None
    assert rep_ov["planned_tap"]["point"][0] == pytest.approx(.875)
    band = real_overflow.find("好調3ターン")
    band.box = (.10, band.box[1], .75, band.box[3])
    shifted = produce.scout_scene(real_overflow, st, deals=8, guard=guard)
    assert shifted["planned_tap"]["point"][0] == pytest.approx(.10 + .75 * .94)

    # Bind a fully recognized replacement to the shifted row in the live scout.
    real_overflow.find("パラメータ上昇量増加").text = "集中+3"
    held = ["初星ホエイプロテイン", "アイスコーヒー", "ビタミンドリンク"]
    received = "厳選初星マキアート"
    full = produce.ProduceState("replacement", drinks=held, terminal_version=1)
    produce._remember_replacement(full, dict(pick=received, replaced=held[1], replace_slot=1,
                                             resulting_drinks=[held[0], received, held[2]]))
    live = asyncio.run(produce._scout_live_scene(object(), real_overflow, full, 8, guard))
    assert live["planned_tap"]["overflow_row"] == 0
    assert produce._anchored_tap(real_overflow, live["planned_tap"])
    band.box = (.08, band.box[1], .80, band.box[3])
    assert not produce._anchored_tap(real_overflow, live["planned_tap"])

    # 2. 2-step `受け取るPドリンク` picker after selecting `厳選初星マキアート` while holding 3 drinks:
    #    a bottom red `Pドリンク所持上限` warning pill appears near `受け取る` (y ≈ 0.86).
    #    Must NOT enter overflow mode (which previously tapped fallback `Pドリンク2` at y=0.54 and
    #    opened `Pドリンク詳細` as seen in `46_pdrink_overflow_2.jpg`).
    picker_selected_with_pill = _view(
        _el("text", "活動支給", 0.098, 0.029, 0.118, 0.021),
        _el("text", "23/36", 0.450, 0.039, 0.161, 0.031),
        _el("text", "厳選初星マキアート", 0.310, 0.395, 0.380, 0.028),
        _el("text", "以降、ターン終了時、集中+1", 0.230, 0.440, 0.420, 0.026),
        _el("text", "Pドリンク所持上限", 0.320, 0.855, 0.360, 0.024),
        _el("button", "受け取る", 0.320, 0.822, 0.360, 0.062, state="primary"),
        ts=147.0,
    )
    rep_pick = produce.scout_scene(picker_selected_with_pill, st, deals=8, guard=guard)
    assert rep_pick["screen"] == "drink_pick"
    assert rep_pick["parsed"]["is_overflow"] is False
    assert rep_pick["recommendation"]["action"] == "confirm_drink"
    assert rep_pick["planned_tap"] is not None
    assert rep_pick["planned_tap"]["label"] == "受け取る"

    # 3. Same 2-step picker when OCR merges the warning pill text onto the `受け取る` button.
    picker_merged_btn = _view(
        _el("text", "活動支給", 0.098, 0.029, 0.118, 0.021),
        _el("text", "23/36", 0.450, 0.039, 0.161, 0.031),
        _el("text", "厳選初星マキアート", 0.310, 0.395, 0.380, 0.028),
        _el("text", "以降、ターン終了時、集中+1", 0.230, 0.440, 0.420, 0.026),
        _el("button", "受け取る Pドリンク所持上限", 0.320, 0.822, 0.360, 0.068, state="primary"),
        ts=148.0,
    )
    rep_merged = produce.scout_scene(picker_merged_btn, st, deals=8, guard=guard)
    assert rep_merged["screen"] == "drink_pick"
    assert rep_merged["parsed"]["is_overflow"] is False
    assert rep_merged["recommendation"]["action"] == "confirm_drink"
    assert rep_merged["planned_tap"] is not None
    assert "受け取る" in rep_merged["planned_tap"]["label"]

    # 4. Exact `46_pdrink_overflow_2.jpg` (`Pドリンク詳細` modal for `厳選初星マキアート`):
    #    dismisses cleanly via `閉じる`.
    detail_46 = _view(
        _el("button", "Pドリンク詳細", 0.037, 0.093, 0.763, 0.049, state="dim"),
        _el("text", "厳選初星マキアート", 0.298, 0.176, 0.350, 0.027),
        _el("text", "以降、ターン終了時、集中+1", 0.298, 0.206, 0.505, 0.027),
        _el("button", "閉じる", 0.320, 0.876, 0.360, 0.062, state="secondary"),
        ts=149.0,
    )
    rep_detail = produce.scout_scene(detail_46, st, deals=8, guard=guard)
    assert rep_detail["screen"] == "setup_modal"
    assert rep_detail["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep_detail["planned_tap"] is not None
    assert rep_detail["planned_tap"]["label"] == "閉じる"


def test_pdrink_3pick_full_and_two_step_confirm_no_preview_retap(tmp_path: Path, monkeypatch):
    """Regression for live `47_pdrink_3pick_full.jpg` and 2-step `受け取るPドリンク` picker:

    1. When `[✓] 受け取らない` is checked on `47_pdrink_3pick_full.jpg`, two `受け取らない`
       buttons appear: the `secondary` checkbox at y≈0.788 and the `primary` orange confirm
       button at y≈0.857. Skipping MUST tap the `primary` confirm button (y≈0.857), never
       toggle the checkbox forever.
    2. Even with local OCR (no `tile` elements, `Pドリン受け取らないで次へ進みます`),
       `47_pdrink_3pick_full.jpg` classifies as `drink_pick` (never `unknown`).
    3. When a drink is ALREADY selected (preview title at y≈0.402 + `受け取る` enabled) —
       even with all 3 `tile` elements visible, `[ ] 受け取らない` checkbox present, and
       `len(state.drinks) == 3` — `scout_scene()` confirms via `受け取る` directly and NEVER
       re-taps the preview title into `Pドリンク詳細`!
    4. Selecting a drink on the 2-step picker (1st tap on a tile) NEVER mutates `state.drinks`;
       only confirming `受け取る` updates `state.drinks`.
    """
    guard = ProduceGuard()

    # 1. Exact live `/api/scene` from `47_pdrink_3pick_full.jpg` (3 tiles + checked skip).
    full_47_remote = _view(
        _el("button", "950 審查基準", 0.7352, 0.0187, 0.2241, 0.1083, state="secondary"),
        _el("button", "受け取らない", 0.2926, 0.7646, 0.4167, 0.0458, state="secondary"),
        _el("button", "受け取らない", 0.3241, 0.8260, 0.3537, 0.0615, state="primary"),
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.4519, 0.0396, 0.1593, 0.0281),
        _el("text", "270", 0.5093, 0.0719, 0.1000, 0.0312),
        _el("text", "Pドリンクを受け取らないで次へ進みます", 0.1833, 0.4792, 0.6296, 0.0240),
        _el("text", "NEW", 0.2574, 0.6208, 0.1019, 0.0260),
        _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
        _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
        _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
        ts=150.0,
    )
    dp_47 = produce.parse_drink_offers(full_47_remote)
    assert dp_47.skip_el is not None
    assert dp_47.skip_el.state == "primary"
    assert dp_47.skip_el.centre[1] > 0.82

    st_full_strong = produce.ProduceState(
        run_id="t-47-full",
        plan="センス",
        week=1,
        stamina=30,
        max_stamina=40,
        drinks=["アイスコーヒー", "初星ホエイプロテイン", "初星ホエイプロテイン"],
    )
    # Keep the skip-confirmation check independent of which replacement wins a fresh simulation.
    def skip(cfg, offers, **kwargs):
        assert len(offers) == 3 and kwargs["allow_skip"] and len(cfg["drinks"]) == 3
        return [produce.produce_pick.DrinkPickEval(None, 100, 0, .5, 0, resulting_drinks=tuple(cfg["drinks"]))]

    with monkeypatch.context() as patch:
        patch.setattr(produce.produce_pick, "rank_drink_picks", skip)
        rep_skip = produce.scout_scene(full_47_remote, st_full_strong, deals=32, guard=guard)
    assert rep_skip["screen"] == "drink_pick"
    assert rep_skip["recommendation"]["action"] == "confirm_skip_drink"
    assert rep_skip["planned_tap"] is not None
    assert rep_skip["planned_tap"]["label"] == "受け取らない"
    # Must tap the bottom orange confirm button (y ≈ 0.857), NOT the checkbox (y ≈ 0.788)!
    assert rep_skip["planned_tap"]["point"][1] > 0.82

    # With 3 weak drinks held, `47_pdrink_3pick_full.jpg` selects the stronger tile (`厳選初星マキアート`).
    st_full_weak = produce.ProduceState(
        run_id="t-47-weak",
        plan="センス",
        week=13,
        stamina=23,
        max_stamina=36,
        drinks=["初星水", "初星水", "初星水"],
    )
    rep_upgrade = produce.scout_scene(full_47_remote, st_full_weak, deals=8, guard=guard)
    assert rep_upgrade["screen"] == "drink_pick"
    assert rep_upgrade["recommendation"]["action"] == "select_drink"
    assert rep_upgrade["planned_tap"] is not None
    assert rep_upgrade["planned_tap"]["label"] in ("厳選初星マキアート", "アイスコーヒ一", "初星ホエイプロテイン")
    assert rep_upgrade["planned_tap"]["point"][1] > 0.60

    # 2. Local OCR on `47_pdrink_3pick_full.jpg` (no `tile` elements, truncated `Pドリン受け取らない`).
    full_47_local = _view(
        _el("button", "活動支給", 0.000, 0.000, 0.267, 0.127, state="secondary"),
        _el("button", "受け取らない", 0.293, 0.765, 0.418, 0.047, state="secondary"),
        _el("button", "受け取らない", 0.324, 0.826, 0.354, 0.059, state="primary"),
        _el("text", "審查基準", 0.783, 0.024, 0.124, 0.025),
        _el("text", "23/36", 0.450, 0.040, 0.163, 0.029),
        _el("text", "270", 0.507, 0.072, 0.102, 0.031),
        _el("text", "950", 0.748, 0.067, 0.063, 0.020),
        _el("text", "Pドリン受け取らないで次へ進みます", 0.183, 0.479, 0.630, 0.024),
        _el("text", "NEW", 0.257, 0.621, 0.102, 0.026),
        ts=151.0,
    )
    rep_local_full = produce.scout_scene(full_47_local, st_full_strong, deals=8, guard=guard)
    assert rep_local_full["screen"] == "drink_pick"
    assert rep_local_full["recommendation"]["action"] == "wait_reward_tiles"
    assert rep_local_full["planned_tap"] is None

    st_empty = produce.ProduceState(run_id="t-47-empty", plan="センス", week=13, stamina=23, max_stamina=36)
    rep_local_empty = produce.scout_scene(full_47_local, st_empty, deals=8, guard=guard)
    assert rep_local_empty["screen"] == "drink_pick"
    assert rep_local_empty["recommendation"]["action"] == "wait_reward_tiles"
    assert rep_local_empty["planned_tap"] is None

    # 3. 2-step picker with `厳選初星マキアート` ALREADY selected in preview (y≈0.402) + all 3 tiles
    #    + `[ ] 受け取らない` checkbox + `受け取る` enabled (`secondary` or `primary` with warning pill):
    #    MUST confirm via `受け取る` even when `len(state.drinks) == 3`, NEVER re-tap y≈0.402!
    for btn_state in ("primary", "secondary"):
        selected_with_tiles = _view(
            _el("text", "活動支給", 0.098, 0.029, 0.118, 0.021),
            _el("text", "23/36", 0.450, 0.040, 0.160, 0.028),
            _el("text", "厳選初星マキアート", 0.310, 0.388, 0.380, 0.029),
            _el("text", "以降、ターン終了時、集中+1", 0.230, 0.435, 0.420, 0.026),
            _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
            _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
            _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
            _el("button", "受け取らない", 0.2926, 0.7646, 0.4167, 0.0458, state="secondary"),
            _el("button", "受け取る", 0.3241, 0.8260, 0.3537, 0.0615, state=btn_state),
            ts=152.0,
        )
        dp_sel = produce.parse_drink_offers(selected_with_tiles)
        assert dp_sel.selected_name == "厳選初星マキアート"
        assert all(c.point[1] >= 0.58 for c in dp_sel.candidates)
        for st_case in (st_empty, st_full_strong):
            rep_sel = produce.scout_scene(selected_with_tiles, st_case, deals=8, guard=guard)
            assert rep_sel["screen"] == "drink_pick"
            assert rep_sel["recommendation"]["action"] == "confirm_drink"
            assert rep_sel["recommendation"]["pick"] == "厳選初星マキアート"
            assert rep_sel["planned_tap"] is not None
            assert rep_sel["planned_tap"]["label"] == "受け取る"
            assert rep_sel["planned_tap"]["point"][1] > 0.82

    # 4. Live `produce_play`: 1st tap (select tile) MUST NOT mutate `state.drinks`;
    #    only 2nd tap (`受け取る`) appends to `state.drinks` (once, not twice!).
    unselected_3tile = _view(
        _el("text", "活動支給", 0.098, 0.029, 0.118, 0.021),
        _el("text", "23/36", 0.450, 0.040, 0.160, 0.028),
        _el("text", "受け取るPドリンクを選んでください。", 0.202, 0.479, 0.578, 0.024),
        _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
        _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
        _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
        _el("button", "受け取らない", 0.2926, 0.7646, 0.4167, 0.0458, state="secondary"),
        _el("button", "受け取る", 0.3241, 0.8260, 0.3537, 0.0615, state="dim"),
        ts=153.0,
    )
    selected_3tile = _view(
        _el("text", "活動支給", 0.098, 0.029, 0.118, 0.021),
        _el("text", "23/36", 0.450, 0.040, 0.160, 0.028),
        _el("text", "厳選初星マキアート", 0.310, 0.388, 0.380, 0.029),
        _el("text", "以降、ターン終了時、集中+1", 0.230, 0.435, 0.420, 0.026),
        _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
        _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
        _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
        _el("button", "受け取らない", 0.2926, 0.7646, 0.4167, 0.0458, state="secondary"),
        _el("button", "受け取る", 0.3241, 0.8260, 0.3537, 0.0615, state="primary"),
        ts=154.0,
    )
    original = list(st_full_weak.drinks)
    chosen = "厳選初星マキアート"
    expected = [original[0], chosen, original[2]]
    produce._remember_replacement(st_full_weak, dict(pick=chosen, replace_slot=1, replaced=original[1],
                                                     resulting_drinks=expected))
    confirm = produce.scout_scene(selected_3tile, st_full_weak, deals=8, guard=guard)
    assert confirm["recommendation"]["resulting_drinks"] == expected
    assert st_full_weak.drinks == original
    st_full_weak.pending_drink_replace["pick"] = "アイスコーヒー"
    assert produce.scout_scene(selected_3tile, st_full_weak, guard=guard)["planned_tap"] is None

    # 1st tap only: `state.drinks` must still be empty!
    r1 = FakeProduceRun(
        [unselected_3tile],
        args={"dry_run": "0", "plan": "センス", "max_steps": "1"},
        data_dir=tmp_path / "step1",
    )
    asyncio.run(produce.produce_play(r1))
    assert len(r1.taps) == 1
    assert r1.taps[0][0] in ("厳選初星マキアート", "アイスコーヒ一", "初星ホエイプロテイン")
    saved1 = json.loads(next((tmp_path / "step1" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved1["drinks"] == []

    # 1st tap (select tile) + 2nd tap (`受け取る` confirm): `state.drinks` has exactly 1 drink!
    r2 = FakeProduceRun(
        [unselected_3tile, selected_3tile],
        args={"dry_run": "0", "plan": "センス", "max_steps": "2"},
        data_dir=tmp_path / "step2",
    )
    asyncio.run(produce.produce_play(r2))
    assert len(r2.taps) == 2
    assert r2.taps[0][0] in ("厳選初星マキアート", "アイスコーヒ一", "初星ホエイプロテイン")
    assert r2.taps[1][0] == "受け取る"
    saved2 = json.loads(next((tmp_path / "step2" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert saved2["drinks"] == ["厳選初星マキアート"]


def test_pdrink_receive_blocked_by_cap_two_step_decline(tmp_path: Path):
    """Regression for live 2-step `受け取るPドリンク` when all 3 P-drink slots are full:

    Step 1: `受け取る` is `state="dim"` with a red `Pドリンク所持上限` warning pill at y≈0.885
    and an unchecked `受け取らない` checkbox (`kind="text"` at y≈0.788). Tapping drink tiles
    cannot enable `受け取る`; must tap the `受け取らない` checkbox at y≈0.788.
    Step 2: Next frame (`47_pdrink_3pick_full.jpg`) turns the bottom button into `primary`
    orange `受け取らない` at y≈0.857; must tap it to confirm and proceed cleanly.
    """
    guard = ProduceGuard()
    step1_cap_blocked = _view(
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.4519, 0.0396, 0.1593, 0.0281),
        _el("text", "厳選初星マキアート", 0.3148, 0.3885, 0.3722, 0.0281),
        _el("text", "受け取らない", 0.3963, 0.775, 0.213, 0.025),
        _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
        _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
        _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
        _el("button", "受け取る", 0.3241, 0.825, 0.3537, 0.0615, state="dim"),
        _el("button", "Pドリンク所持上限", 0.3648, 0.8729, 0.2722, 0.025, state="primary"),
        ts=160.0,
    )
    step2_47_full = _view(
        _el("button", "950 審查基準", 0.7352, 0.0187, 0.2241, 0.1083, state="secondary"),
        _el("button", "受け取らない", 0.2926, 0.7646, 0.4167, 0.0458, state="secondary"),
        _el("button", "受け取らない", 0.3241, 0.8260, 0.3537, 0.0615, state="primary"),
        _el("text", "活動支給", 0.0981, 0.0292, 0.1185, 0.0208),
        _el("text", "23/36", 0.4519, 0.0396, 0.1593, 0.0281),
        _el("text", "270", 0.5093, 0.0719, 0.1000, 0.0312),
        _el("text", "Pドリンクを受け取らないで次へ進みます", 0.1833, 0.4792, 0.6296, 0.0240),
        _el("text", "NEW", 0.2574, 0.6208, 0.1019, 0.0260),
        _el("tile", "初星ホエイプロテイン", 0.6056, 0.6417, 0.1778, 0.1000),
        _el("tile", "アイスコーヒ一", 0.4111, 0.6417, 0.1796, 0.1000),
        _el("tile", "厳選初星マキアート", 0.2185, 0.6427, 0.1778, 0.1000),
        ts=161.0,
    )

    missing = _view(*(e for e in step1_cap_blocked.elements if e.text != "受け取らない"))
    assert produce.scout_scene(missing, produce.ProduceState("missing"))["planned_tap"] is None
    dp1 = produce.parse_drink_offers(step1_cap_blocked)
    assert dp1.is_overflow is False
    assert dp1.receive_blocked_by_cap is True
    assert dp1.skip_el is not None
    assert dp1.skip_el.kind == "text"
    assert dp1.skip_el.text == "受け取らない"
    assert abs(dp1.skip_el.centre[1] - 0.7875) < 0.005

    # Step 1: even with weak/empty tracked drinks, never re-tap tiles; tap `受け取らない` checkbox.
    for drinks in ([], ["初星水", "初星水", "初星水"]):
        st = produce.ProduceState(
            run_id="t-cap-blocked",
            plan="センス",
            week=13,
            stamina=23,
            max_stamina=36,
            drinks=drinks,
        )
        rep1 = produce.scout_scene(step1_cap_blocked, st, deals=8, guard=guard)
        assert rep1["screen"] == "drink_pick"
        assert rep1["parsed"]["receive_blocked_by_cap"] is True
        assert rep1["recommendation"]["action"] == "skip_drink"
        assert rep1["recommendation"]["reason"] == "receive_blocked_by_cap"
        assert rep1["planned_tap"] is not None
        assert rep1["planned_tap"]["label"] == "受け取らない"
        assert 0.74 <= rep1["planned_tap"]["point"][1] <= 0.81

    # End-to-end 2-step `produce_play`: step 1 checkbox (y≈0.788) -> step 2 primary confirm (y≈0.857).
    run = FakeProduceRun(
        [step1_cap_blocked, step2_47_full],
        args={"dry_run": "0", "plan": "センス", "max_steps": "2"},
        data_dir=tmp_path / "cap_2step",
    )
    asyncio.run(produce.produce_play(run))
    assert [lbl for lbl, _, _ in run.taps] == ["受け取らない", "受け取らない"]
    assert abs(run.taps[0][2][1] - 0.7875) < 0.005
    assert abs(run.taps[1][2][1] - 0.8568) < 0.005


def test_week14_turn_end_confirm_modal_and_garbled_clear_hud():
    """Regression for live Week-14 lesson:
    1. `夕ーン終了` modal + `172 CLEARIで` classifies as `setup_modal`, passes `ProduceGuard`
       (`decision == "allow"`), and taps `はい` at `(0.697, 0.907)`.
    2. Top-HUD garbled `172 CLEARIで` / `240 PERFECTIで` is recognized by `_has_battle_signal()`
       and `_parse_battle_mode()` when no modal is open.
    """
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="t-week14-turn-end", plan="センス", week=14, stamina=20, max_stamina=36)

    live_turn_end_modal = _view(
        _el("dialog", "夕ーン終了", 0.037, 0.5865, 0.9278, 0.3208),
        _el("button", "172 CLEARIで", 0.3852, 0.0448, 0.2333, 0.1323, state="secondary"),
        _el("button", "夕ーン終了", 0.037, 0.5865, 0.7667, 0.049, state="dim"),
        _el("button", "いいえ", 0.2407, 0.876, 0.2407, 0.0625, state="secondary"),
        _el("button", "はい", 0.5204, 0.8781, 0.3537, 0.0583, state="primary"),
        _el("text", "まだスキルカードを使用することができますが", 0.10, 0.66, 0.80, 0.03),
        _el("text", "本当にターン終了しますか?", 0.10, 0.70, 0.80, 0.03),
        _el("text", "(体力が2回復します)", 0.10, 0.74, 0.50, 0.03),
        ts=200.0,
    )
    rep = produce.scout_scene(live_turn_end_modal, st, deals=8, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "はい"
    assert abs(rep["planned_tap"]["point"][0] - 0.697) < 0.005
    assert abs(rep["planned_tap"]["point"][1] - 0.907) < 0.005
    assert guard.check_tap(live_turn_end_modal, "はい", "confirm turn end")["decision"] == "allow"

    # Prompt-only turn-end modal (even if title OCR dropped) still classifies as `setup_modal` and taps `はい`.
    prompt_only_modal = _view(
        _el("button", "172 CLEARIで", 0.3852, 0.0448, 0.2333, 0.1323, state="secondary"),
        _el("text", "本当にターン終了しますか?", 0.10, 0.70, 0.80, 0.03),
        _el("button", "いいえ", 0.2407, 0.876, 0.2407, 0.0625, state="secondary"),
        _el("button", "はい", 0.5204, 0.8781, 0.3537, 0.0583, state="primary"),
        ts=201.0,
    )
    rep_prompt = produce.scout_scene(prompt_only_modal, st, deals=8, guard=guard)
    assert rep_prompt["screen"] == "setup_modal"
    assert rep_prompt["planned_tap"] is not None
    assert rep_prompt["planned_tap"]["label"] == "はい"

    # Active lesson HUD with garbled `172 CLEARIで` + `SKIP` -> `lesson_or_exam` and parses clear_score=172.
    garbled_lesson = _view(
        _el("button", "172 CLEARIで", 0.3852, 0.0448, 0.2333, 0.1323, state="secondary"),
        _el("button", "SKIP", 0.86, 0.61, 0.11, 0.04),
        ts=202.0,
    )
    info = produce.inspect_produce_screen(garbled_lesson, guard=guard)
    assert info.kind == "lesson_or_exam"
    is_lesson, clear_score, perfect_score = produce._parse_battle_mode(garbled_lesson, st)
    assert is_lesson is True
    assert clear_score == 172.0
    assert perfect_score is None


def test_week17_delete_pick_syncs_visible_deck_and_confirms_bottom_delete():
    """Regression for live `48_week17_delete_pick.jpg`:
    1. Mid-run resumed `ProduceState` with a stale synthetic starter deck (`アピールの基本` x2)
       must sync `st.deck` from compatible candidates among the 20 visible `tile` cards,
       exclude conflicting icon matches, and select a real visible
       card to delete (not `キャンセル`).
    2. Once a card is selected and bottom `削除` becomes enabled (`state != "dim"`), tap bottom
       `削除` to confirm; any follow-up `スキルカード削除確認` modal is confirmed via `setup_modal`.
    """
    st = produce.ProduceState(
        run_id="t-week17-del",
        plan="センス",
        week=17,
        stats={"vo": 100, "da": 100, "vi": 1670},
        stamina=31,
        max_stamina=36,
        p_points=350,
    )
    st.deck = [
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
        "願いのカ+",
        "願いの力+",
    ]

    visible_tiles = (
        _el("tile", "ステージングの基本", 0.113, 0.3104, 0.1648, 0.0927),
        _el("tile", "ステップの基本", 0.3148, 0.3104, 0.1667, 0.0927),
        _el("tile", "軽い足取り", 0.5204, 0.3104, 0.1648, 0.0927),
        _el("tile", "トークタイム", 0.7241, 0.3104, 0.1667, 0.0927),
        _el("tile", "エキサイト", 0.1111, 0.426, 0.1667, 0.0938),
        _el("tile", "シュプレヒコール", 0.313, 0.426, 0.1685, 0.0927),
        _el("tile", "成長痛+", 0.5204, 0.426, 0.1667, 0.0938),
        _el("tile", "成就", 0.7241, 0.426, 0.1667, 0.0927),
        _el("tile", "至高のエンタメ", 0.113, 0.5417, 0.1648, 0.0927),
        _el("tile", "花萌ゆ季節", 0.313, 0.5385, 0.1685, 0.0958),
        _el("tile", "待ち望んだ瞬間", 0.5204, 0.5229, 0.1685, 0.1115),
        _el("tile", "思考の基本", 0.7259, 0.5323, 0.1667, 0.1021),
        _el("tile", "ポーズの基本", 0.113, 0.6552, 0.1667, 0.0938),
        _el("tile", "ひと呼吸", 0.3167, 0.6562, 0.1648, 0.0938),
        _el("tile", "静かな意志", 0.5222, 0.6552, 0.1648, 0.0938),
        _el("tile", "静かな意志", 0.7241, 0.6552, 0.1667, 0.0938),
        _el("tile", "存在感", 0.113, 0.7698, 0.1648, 0.0938),
        _el("tile", "願いのカ+", 0.3167, 0.7698, 0.1648, 0.0927),
        _el("tile", "スリリング", 0.5222, 0.7698, 0.1648, 0.0927),
        _el("tile", "大胆不敵", 0.7259, 0.7698, 0.1648, 0.0938),
    )

    step1_unselected = _view(
        _el("button", "区削除", 0.0, 0.0219, 0.3963, 0.0437, state="secondary"),
        _el("button", "キャンセル", 0.1278, 0.876, 0.3537, 0.0625, state="secondary"),
        _el("button", "削除", 0.5204, 0.876, 0.3556, 0.0625, state="dim"),
        _el("button", "125", 0.6019, 0.926, 0.1926, 0.025, state="dim"),
        _el("text", "スキルカードが選択されていません", 0.2315, 0.174, 0.5426, 0.026),
        *visible_tiles,
        ts=300.0,
    )
    rep1 = produce.scout_scene(step1_unselected, st, deals=16)
    assert rep1["screen"] == "delete_pick"
    assert len(rep1["parsed"]["candidates"]) == 20
    # Two low-confidence icons are impossible for this plan. Neither can become a tap.
    assert set(rep1["parsed"]["incompatible_tiles"]) == {"成長痛+", "待ち望んだ瞬間"}
    assert len(st.deck) == 18
    assert not {"成長痛+", "待ち望んだ瞬間"}.intersection(st.deck)
    assert not {"成長痛+", "待ち望んだ瞬間"}.intersection(r["candidate"] for r in rep1["recommendation"]["ranked"])
    assert "アピールの基本" not in st.deck
    assert rep1["recommendation"]["delete"] is not None
    assert rep1["recommendation"]["delete"] != "待ち望んだ瞬間"
    assert rep1["recommendation"]["delta_vs_base"] > 0
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] != "キャンセル"
    assert rep1["planned_tap"]["label"] == rep1["recommendation"]["delete"]

    picked = rep1["recommendation"]["delete"]
    step2_selected = _view(
        _el("button", "区削除", 0.0, 0.0219, 0.3963, 0.0437, state="secondary"),
        _el("text", picked, 0.35, 0.14, 0.30, 0.03),
        _el("button", "キャンセル", 0.1278, 0.876, 0.3537, 0.0625, state="secondary"),
        _el("button", "削除", 0.5204, 0.876, 0.3556, 0.0625, state="secondary"),
        _el("button", "125", 0.6019, 0.926, 0.1926, 0.025, state="dim"),
        *visible_tiles,
        ts=301.0,
    )
    rep2 = produce.scout_scene(step2_selected, st, deals=8)
    assert rep2["screen"] == "delete_pick"
    assert rep2["recommendation"]["action"] == "confirm_delete"
    assert rep2["recommendation"]["delete"] == picked
    assert rep2["planned_tap"]["label"] == "削除"
    assert rep2["planned_tap"]["point"][1] >= 0.85

    step3_modal = _view(
        _el("dialog", "スキルカード削除確認", 0.05, 0.30, 0.90, 0.45),
        _el("text", "スキルカード削除確認", 0.25, 0.33, 0.50, 0.04),
        _el("button", "キャンセル", 0.12, 0.80, 0.35, 0.06, state="secondary"),
        _el("button", "削除", 0.52, 0.80, 0.35, 0.06, state="primary"),
        ts=302.0,
    )
    rep3 = produce.scout_scene(step3_modal, st, deals=8)
    assert rep3["screen"] == "setup_modal"
    assert rep3["planned_tap"]["label"] == "削除"


def test_consult_cancel_delete_and_upgrade_prevents_reentry_loop(tmp_path: Path):
    """Cancelling `delete_pick` or `upgrade_pick` back to `相談` marks that action skipped for
    the current `相談` visit so `相談` moves on to the next best option instead of looping, and
    leaving `相談` resets the skipped set.
    """
    consult_view = _view(
        _el("text", "相談", 0.05, 0.03, 0.20, 0.04),
        _el("text", "所持Pポイント 350", 0.60, 0.03, 0.30, 0.04),
        _el("text", "Pポイントと交換", 0.20, 0.12, 0.50, 0.04),
        _el("tile", "烏龍茶", 0.74, 0.52, 0.16, 0.10),
        _el("text", "50P", 0.78, 0.63, 0.08, 0.03),
        _el("button", "強化 100", 0.10, 0.73, 0.36, 0.06, state="secondary"),
        _el("button", "区 削除 125", 0.54, 0.73, 0.36, 0.06, state="secondary"),
        _el("button", "交換する", 0.32, 0.84, 0.36, 0.06, state="dim"),
        _el("button", "終了", 0.76, 0.84, 0.20, 0.06, state="secondary"),
        ts=400.0,
    )
    # Empty delete picker (no visible candidates) -> taps `キャンセル` and marks `delete` skipped.
    del_cancel_view = _view(
        _el("button", "区削除", 0.0, 0.0219, 0.3963, 0.0437, state="secondary"),
        _el("button", "キャンセル", 0.1278, 0.876, 0.3537, 0.0625, state="secondary"),
        _el("button", "削除", 0.5204, 0.876, 0.3556, 0.0625, state="dim"),
        _el("text", "スキルカードが選択されていません", 0.2315, 0.174, 0.5426, 0.026),
        ts=401.0,
    )
    # Unupgradeable picker -> taps `キャンセル` and marks `upgrade` skipped.
    up_cancel_view = _view(
        _el("button", "強化", 0.0, 0.022, 0.394, 0.044, state="secondary"),
        _el("text", "強化できません", 0.376, 0.408, 0.248, 0.025),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "強化", 0.637, 0.875, 0.237, 0.062, state="dim"),
        ts=402.0,
    )

    st = produce.ProduceState(run_id="t-consult-skip", plan="センス", week=17, p_points=350)
    # 1. Cancel `delete_pick` -> `delete` is skipped on return to `consult`.
    rep_del = produce.scout_scene(del_cancel_view, st, deals=8)
    assert rep_del["screen"] == "delete_pick"
    assert rep_del["planned_tap"]["label"] == "キャンセル"
    assert "delete" in st.consult_skip_actions

    rep_c1 = produce.scout_scene(consult_view, st, deals=8)
    assert rep_c1["screen"] == "consult"
    assert rep_c1["recommendation"]["best"]["kind"] != "delete"

    # 2. Cancel `upgrade_pick` -> both `delete` and `upgrade` are skipped -> moves on to buy_drink or exit.
    rep_up = produce.scout_scene(up_cancel_view, st, deals=8)
    assert rep_up["screen"] == "upgrade_pick"
    assert rep_up["planned_tap"]["label"] == "キャンセル"
    assert "upgrade" in st.consult_skip_actions

    rep_c2 = produce.scout_scene(consult_view, st, deals=8)
    assert rep_c2["screen"] == "consult"
    assert rep_c2["recommendation"]["best"]["kind"] not in ("delete", "upgrade")

    # 3. Leaving `consult` clears `consult_skip_actions`.
    st.clear_consult_visit()
    assert not st.consult_skip_actions

    # 4. End-to-end `produce_play`: consult -> delete_pick (cancel) -> consult does NOT tap 削除 again.
    run = FakeProduceRun(
        [consult_view, del_cancel_view, consult_view],
        args={"dry_run": "0", "plan": "センス", "max_steps": "3"},
        data_dir=tmp_path / "consult_no_loop",
    )
    asyncio.run(produce.produce_play(run))
    tapped = [lbl for lbl, _, _ in run.taps]
    assert len(tapped) == 3
    assert tapped[1] == "キャンセル"
    assert "削除" not in tapped[2]


def test_final_exam_fail_ranking_advances_next_never_retry_or_rank_row(tmp_path: Path):
    """Live regression from `49_final_exam_fail_ranking.jpg` (Week 18 最終試験 不合格):
    1. Even when remote OCR drops the orange bottom-center `次へ` button, `不合格` + ranking
       markers (`1st`..`5th`/`Pt`/`再挑戦`/`ログ`) MUST classify as `exam_ranking` (NEVER
       `event_choice`), and wait for a verified advance control (never `再挑戦` or `3rd`).
    2. When OCR detects `次へ`, it taps the detected button centre directly.
    3. End-to-end `produce_play` transitions cleanly from `49_final_exam_fail_ranking` ->
       post-exam `result` (`メモリー獲得` / `終了`) and exits with `status == "done"`.
    """
    # Exact live `/api/scene` elements from `49_final_exam_fail_ranking.jpg` (remote OCR missed `次へ`).
    fail_ranking_no_next = _view(
        _el("button", "体力不足になってしまったみたいですね 体力配分に気をつけてみましょう", 0.3222, 0.0979, 0.5833, 0.0542, state="secondary"),
        _el("button", "1st 紫雲 清夏 175,340Pt", 0.037, 0.2062, 0.9278, 0.1125, state="dim"),
        _el("button", "有村麻央 112,375Pt", 0.037, 0.3187, 0.9278, 0.1042, state="dim"),
        _el("button", "3rd", 0.037, 0.4313, 0.2074, 0.1042, state="dim"),
        _el("button", "56,626Pt 篠澤広", 0.2444, 0.4313, 0.7204, 0.1042, state="dim"),
        _el("button", "4th", 0.037, 0.5437, 0.2, 0.1042, state="dim"),
        _el("button", "赤羽 カオリ 54,570Pt", 0.237, 0.5437, 0.7278, 0.1042, state="dim"),
        _el("button", "5th", 0.037, 0.6562, 0.2056, 0.1042, state="dim"),
        _el("button", "春野 しおり 47,614Pt", 0.2426, 0.6562, 0.7222, 0.1042, state="dim"),
        _el("button", "葛城リーリヤ", 0.037, 0.7688, 0.6519, 0.0656, state="dim"),
        _el("button", "ログ", 0.6889, 0.7688, 0.2759, 0.0656, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2593, 0.0469, state="secondary"),
        _el("text", "不合格", 0.0426, 0.1031, 0.2019, 0.0437),
        _el("text", "本日あと1回無料", 0.0315, 0.8396, 0.2259, 0.024),
        ts=500.0,
    )
    guard = ProduceGuard()
    rep = produce.scout_scene(fail_ranking_no_next, guard=guard)
    assert rep["screen"] == "exam_ranking"
    assert rep["parsed"]["failed"] is True
    assert rep["planned_tap"] is None

    # With local `Reader` detecting the orange `次へ` button explicitly.
    fail_ranking_with_next = _view(
        *fail_ranking_no_next.elements,
        _el("button", "次へ", 0.3241, 0.8552, 0.3537, 0.0604, state="primary"),
        ts=501.0,
    )
    rep_with_btn = produce.scout_scene(fail_ranking_with_next, guard=guard)
    assert rep_with_btn["screen"] == "exam_ranking"
    assert rep_with_btn["planned_tap"]["label"] == "次へ"
    assert abs(rep_with_btn["planned_tap"]["point"][0] - 0.501) < 0.01
    assert abs(rep_with_btn["planned_tap"]["point"][1] - 0.885) < 0.01

    # End-to-end `produce_play`: `49_final_exam_fail_ranking` -> post-exam result (`メモリー獲得` + `終了`).
    result_view = _view(
        _el("text", "プロデュース結果", 0.20, 0.06),
        _el("text", "評価ランク B+", 0.25, 0.24),
        _el("text", "最終評価 9,840", 0.25, 0.34),
        _el("text", "メモリー獲得", 0.25, 0.56),
        _el("button", "終了", 0.35, 0.88, 0.30, 0.06, state="primary"),
        ts=502.0,
    )
    run = FakeProduceRun(
        [fail_ranking_no_next, fail_ranking_with_next, result_view],
        args={"dry_run": "0", "max_steps": "5"},
        data_dir=tmp_path / "fail_exam_to_result",
    )
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank B+, score 9,840" in summary
    assert [lbl for lbl, _, _ in run.taps] == ["次へ", "終了"]
    saved = json.loads(next((tmp_path / "fail_exam_to_result" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "done"
    assert saved["final_rank"] == "B+"
    assert saved["final_score"] == 9840


def test_bottom_bar_tile_pdrink_sync_populates_state_and_passes_to_battle(monkeypatch):
    """Bottom-bar `/api/scene` `tile` elements sync held P-drinks into `state.drinks` when empty
    (e.g. mid-run resume on Week 18 最終試験) and forward them to `road.play_battle`.
    """
    battle_scene = {
        "ts": 600.0,
        "elements": [
            {"kind": "text", "box": [0.05, 0.05, 0.30, 0.04], "text": "残りターン 12"},
            {"kind": "text", "box": [0.40, 0.08, 0.25, 0.04], "text": "1st 1200Pt"},
            {"kind": "button", "box": [0.80, 0.58, 0.14, 0.05], "text": "SKIP", "state": "secondary"},
            # Held bottom-bar P-drinks (deliberately out of x-order to verify left-to-right sorting).
            {"kind": "tile", "box": [0.27, 0.91, 0.10, 0.07], "text": "アイスコーヒー", "class": "drink"},
            {"kind": "tile", "box": [0.03, 0.91, 0.10, 0.07], "text": "初星ホエイプロテイン", "class": "drink"},
            {"kind": "tile", "box": [0.15, 0.91, 0.10, 0.07], "text": "ブーストエキス", "class": "drink"},
            # Non-drink tile in bottom bar & mid-screen drink tile must both be ignored.
            {"kind": "tile", "box": [0.35, 0.91, 0.05, 0.07], "text": "初星水", "class": "card"},
            {"kind": "tile", "box": [0.20, 0.65, 0.10, 0.08], "text": "センブリソーダ", "class": "drink"},
        ],
    }

    st = produce.ProduceState(run_id="t-drink-sync", plan="センス", week=18, drinks=[])
    rep = produce.scout_scene(battle_scene, st)
    assert rep["screen"] == "lesson_or_exam"
    assert st.drinks == ["初星ホエイプロテイン", "ブーストエキス", "アイスコーヒー"]

    # Partial noisy frame (only 1 of 3 tiles detected) must not clobber the 3 known held drinks.
    noisy_scene = {
        "ts": 601.0,
        "elements": [
            {"kind": "tile", "box": [0.03, 0.91, 0.10, 0.07], "text": "初星ホエイプロテイン", "class": "drink"},
        ],
    }
    produce.sync_bottom_bar_drinks(st, noisy_scene)
    assert st.drinks == ["初星ホエイプロテイン", "ブーストエキス", "アイスコーヒー"]

    # Mid-run resume directly into `_run_battle_handoff` with `state.drinks == []` syncs drinks before `play_battle`.
    captured: list[dict[str, Any]] = []

    async def fake_play_battle(r, think=1.0, *, drinks=None, **kwargs):
        captured.append({"drinks": list(drinks or ()), **kwargs})
        r.battle_result = {"drinks": list(drinks or ())[1:], "stamina": 20, "max_stamina": 36}
        return "done"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle)
    st_resume = produce.ProduceState(run_id="t-resume-exam", plan="センス", week=18, drinks=[])
    r = FakeProduceRun([])
    asyncio.run(produce._run_battle_handoff(r, st_resume, view=produce._as_view(battle_scene)))
    assert captured[0]["drinks"] == ["初星ホエイプロテイン", "ブーストエキス", "アイスコーヒー"]
    assert st_resume.drinks == ["ブーストエキス", "アイスコーヒー"]


def test_retry_confirm_modal_over_failed_exam_ranking_taps_end_produce_never_retry():
    """Live `再挑戦確認` modal over blurred `不合格` Final Exam ranking must classify as
    `setup_modal` before `exam_ranking`, tap `プロデュース 終了` (NEVER `再挑戦` or
    `本日あと1回無料`), and pass `ProduceGuard.check_tap`.
    """
    live_scene = {
        "ts": 700.0,
        "elements": [
            {"kind": "text", "box": [0.20, 0.12, 0.30, 0.05], "text": "不合格"},
            {"kind": "text", "box": [0.08, 0.24, 0.12, 0.04], "text": "1st"},
            {"kind": "text", "box": [0.55, 0.24, 0.24, 0.04], "text": "56.626Pt"},
            {"kind": "text", "box": [0.08, 0.36, 0.12, 0.04], "text": "3rd"},
            {"kind": "text", "box": [0.08, 0.42, 0.12, 0.04], "text": "4th"},
            {
                "kind": "button",
                "state": "dim",
                "box": [0.037, 0.651, 0.7667, 0.049],
                "text": "再挑戦確認",
            },
            {
                "kind": "text",
                "box": [0.08, 0.72, 0.84, 0.04],
                "text": "再挑戦が可能ですが本当に終了しますか?",
            },
            {
                "kind": "text",
                "box": [0.08, 0.76, 0.84, 0.04],
                "text": "プロデュース終了を選択した場合は失敗となります",
            },
            {"kind": "text", "box": [0.62, 0.80, 0.18, 0.03], "text": "あと3回"},
            {
                "kind": "button",
                "state": "primary",
                "box": [0.563, 0.8313, 0.2833, 0.0458],
                "text": "本日あと1回無料",
            },
            {
                "kind": "button",
                "state": "secondary",
                "box": [0.1278, 0.876, 0.3537, 0.0625],
                "text": "プロデュース 終了",
            },
            {
                "kind": "button",
                "state": "secondary",
                "box": [0.5204, 0.876, 0.3537, 0.0625],
                "text": "再挑戦",
            },
        ],
    }

    guard = ProduceGuard()
    rep = produce.scout_scene(live_scene, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["recommendation"]["modal"] == "再挑戦確認"
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "プロデュース 終了"
    assert "再挑戦" not in tap["label"]
    assert "無料" not in tap["label"]
    assert abs(tap["point"][0] - 0.305) < 0.002
    assert abs(tap["point"][1] - 0.907) < 0.002

    audit = guard.check_tap(live_scene, tap["label"], tap["reason"])
    assert audit["decision"] == "allow"

    # Fallback when OCR drops the dimmed `再挑戦確認` title: body copy + `プロデュース 終了` still classifies cleanly.
    no_title_scene = {
        "ts": 701.0,
        "elements": [e for e in live_scene["elements"] if e["text"] != "再挑戦確認"],
    }
    rep_no_title = produce.scout_scene(no_title_scene, guard=guard)
    assert rep_no_title["screen"] == "setup_modal"
    assert rep_no_title["planned_tap"]["label"] == "プロデュース 終了"
    assert abs(rep_no_title["planned_tap"]["point"][0] - 0.305) < 0.002
    assert abs(rep_no_title["planned_tap"]["point"][1] - 0.907) < 0.002


def test_retry_confirm_modal_live_android_split_ocr_taps_end_produce_and_guard_blocks_retry():
    """Exact live Android ADB `/api/scene` after tapping `次へ` on `中間試験` `不合格`:
    RapidOCR splits `[X プロデュース\\n終了]` into `button("X")`, `text("プロデュース")`,
    and `button("終了")`, and drops `ー` in `プロデュス終了を選択した場合は失敗となります`.
    Must tap the bottom-left `終了` pill as `プロデュース終了` (NEVER `再挑戦` or
    `本日あと1回無料`), pass `ProduceGuard.check_tap`, and keep `再挑戦` / mid-run
    `プロデュース中断` / `あきらめる` strictly blocked.
    """
    live_android_scene = {
        "ts": 1796971744.6895046,
        "elements": [
            {"kind": "button", "box": [0.3907, 0.0104, 0.2185, 0.0406], "text": "83%", "state": "dim"},
            {"kind": "button", "box": [0.063, 0.6687, 0.8759, 0.0458], "text": "再挑戦確認", "state": "dim"},
            {"kind": "button", "box": [0.5593, 0.8396, 0.2667, 0.0417], "text": "本日あと1回無料", "state": "primary"},
            {"kind": "button", "box": [0.1463, 0.8823, 0.113, 0.0563], "text": "X", "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.8823, 0.2185, 0.0563], "text": "終了", "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.8823, 0.3352, 0.0583], "text": "再挑戦", "state": "secondary"},
            {"kind": "text", "box": [0.1019, 0.2844, 0.0852, 0.0375], "text": "Le"},
            {"kind": "text", "box": [0.1, 0.7531, 0.6037, 0.0208], "text": "再挑戦が可能ですが本当に終了しますか?"},
            {"kind": "text", "box": [0.1019, 0.7781, 0.7296, 0.024], "text": "プロデュス終了を選択した場合は失敗となります"},
            {"kind": "text", "box": [0.2222, 0.8792, 0.2407, 0.0344], "text": "プロデュース"},
            {"kind": "text", "box": [0.6259, 0.9375, 0.1204, 0.0219], "text": "あと3回"},
        ],
    }

    guard = ProduceGuard()
    rep = produce.scout_scene(live_android_scene, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["recommendation"]["modal"] == "再挑戦確認"
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "プロデュース終了"
    assert "再挑戦" not in tap["label"]
    assert "無料" not in tap["label"]
    assert tap["point"][0] == pytest.approx(0.2593 + 0.2185 / 2, abs=1e-4)
    assert tap["point"][1] == pytest.approx(0.8823 + 0.0563 / 2, abs=1e-4)
    assert tap["point"][0] < 0.50

    audit = guard.check_tap(live_android_scene, tap["label"], tap["reason"])
    assert audit["decision"] == "allow"

    # Dropped-title fallback with `プロデュス終了` OCR typo + split button still works.
    no_title_scene = {
        "ts": 1796971745.0,
        "elements": [e for e in live_android_scene["elements"] if e["text"] != "再挑戦確認"],
    }
    rep_nt = produce.scout_scene(no_title_scene, guard=guard)
    assert rep_nt["screen"] == "setup_modal"
    assert rep_nt["planned_tap"] is not None
    assert rep_nt["planned_tap"]["label"] == "プロデュース終了"
    assert rep_nt["planned_tap"]["point"][0] < 0.50

    # Week 17 live `/api/scene` variant: `プロデース` + `text("終了")` (not `button`),
    # or `終了` dropped completely with only `プロデース` / `X` on the left footer.
    w17_text_end_scene = {
        "ts": 1796992296.6094701,
        "elements": [
            {"kind": "button", "box": [0.063, 0.6687, 0.8759, 0.0458], "text": "再挑戦確認", "state": "dim"},
            {"kind": "button", "box": [0.5593, 0.8396, 0.2667, 0.0417], "text": "本日あと1回無料", "state": "primary"},
            {"kind": "button", "box": [0.1463, 0.8823, 0.113, 0.0563], "text": "X", "state": "secondary"},
            {"kind": "text", "box": [0.2593, 0.8823, 0.2185, 0.0563], "text": "終了", "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.8823, 0.3352, 0.0573], "text": "再挑戦", "state": "secondary"},
            {"kind": "text", "box": [0.5481, 0.0177, 0.0519, 0.026], "text": "43%"},
            {"kind": "text", "box": [0.0981, 0.751, 0.6056, 0.0229], "text": "再挑戦が可能ですが本当に終了しますか?"},
            {"kind": "text", "box": [0.1019, 0.7781, 0.7296, 0.024], "text": "プロデュス終了を選択した場合は失敗となります"},
            {"kind": "text", "box": [0.2222, 0.8792, 0.2407, 0.0344], "text": "プロデース"},
            {"kind": "text", "box": [0.6241, 0.9365, 0.1259, 0.025], "text": "あと3回"},
        ],
    }
    rep_w17 = produce.scout_scene(w17_text_end_scene, guard=guard)
    assert rep_w17["screen"] == "setup_modal"
    assert rep_w17["planned_tap"] is not None
    assert rep_w17["planned_tap"]["label"] == "プロデュース終了"
    assert rep_w17["planned_tap"]["point"][0] < 0.50

    w17_no_end_scene = {
        "ts": 1796992297.0,
        "elements": [e for e in w17_text_end_scene["elements"] if e["text"] != "終了"],
    }
    rep_w17_no_end = produce.scout_scene(w17_no_end_scene, guard=guard)
    assert rep_w17_no_end["screen"] == "setup_modal"
    assert rep_w17_no_end["planned_tap"] is not None
    assert rep_w17_no_end["planned_tap"]["label"] == "プロデュース終了"
    assert rep_w17_no_end["planned_tap"]["point"][0] < 0.50

    # `再挑戦` and mid-run `プロデュース中断` / `あきらめる` remain strictly blocked.
    with pytest.raises(GuardBlocked):
        guard.check_tap(live_android_scene, "再挑戦", "retry")
    for title, body, btn in (
        ("プロデュース中断", "プロデュースを中断しますか？", "はい"),
        ("プロデュース中断", "プロデュースを中断しますか？", "中断する"),
        ("あきらめる", "プロデュースをあきらめますか？", "あきらめる"),
    ):
        mid_run = {
            "ts": 1796971746.0,
            "elements": [
                {"kind": "button", "box": [0.06, 0.30, 0.88, 0.05], "text": title, "state": "dim"},
                {"kind": "text", "box": [0.10, 0.45, 0.80, 0.04], "text": body},
                {"kind": "button", "box": [0.52, 0.82, 0.33, 0.06], "text": btn, "state": "primary"},
            ],
        }
        with pytest.raises(GuardBlocked):
            guard.check_tap(mid_run, btn, "test")


def test_post_exam_judgement_tap_to_next_banners_classify_as_popup_reward():
    """Exact live `判定 | 不合格 | TAPで次へ` banner (plus `判定 | 合格 | TAPで次へ`,
    dropped-prompt fallback, and `タップで次へ` / `タップして次へ` / `TAP TO NEXT` variants)
    must classify as `popup_reward` (NEVER `event_choice`), tap the prompt or observed verdict,
    and pass `ProduceGuard.check_tap`.
    """
    live_fail_banner = {
        "ts": 800.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.1944, 0.4542, 0.2093, 0.074], "text": "判定"},
            {"kind": "button", "state": "secondary", "box": [0.4037, 0.4542, 0.4037, 0.074], "text": "不合格"},
            {"kind": "text", "box": [0.4444, 0.5917, 0.113, 0.026], "text": "Agitato"},
            {"kind": "text", "box": [0.3407, 0.6146, 0.3167, 0.0375], "text": "葛城リーリヤ"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }
    guard = ProduceGuard()
    rep_fail = produce.scout_scene(live_fail_banner, guard=guard)
    assert rep_fail["screen"] == "popup_reward"
    assert rep_fail["planned_tap"] is not None
    assert rep_fail["planned_tap"]["label"] == "TAPで次へ"
    assert abs(rep_fail["planned_tap"]["point"][0] - 0.50095) < 0.002
    assert abs(rep_fail["planned_tap"]["point"][1] - 0.89525) < 0.002
    assert guard.check_tap(live_fail_banner, rep_fail["planned_tap"]["label"], rep_fail["planned_tap"]["reason"])["decision"] == "allow"

    # Fallback when OCR drops `TAPで次へ`: `判定` + `不合格` still has a visible anchor.
    fail_no_prompt = {
        "ts": 801.0,
        "elements": [e for e in live_fail_banner["elements"] if e["text"] != "TAPで次へ"],
    }
    rep_no_prompt = produce.scout_scene(fail_no_prompt, guard=guard)
    assert rep_no_prompt["screen"] == "popup_reward"
    assert produce._anchored_tap(produce._as_view(fail_no_prompt), rep_no_prompt["planned_tap"])
    assert guard.check_tap(fail_no_prompt, rep_no_prompt["planned_tap"]["label"], rep_no_prompt["planned_tap"]["reason"])["decision"] == "allow"

    # `判定 | 合格 | TAPで次へ` pass banner.
    pass_banner = {
        "ts": 802.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.1944, 0.4542, 0.2093, 0.074], "text": "判定"},
            {"kind": "button", "state": "secondary", "box": [0.4037, 0.4542, 0.4037, 0.074], "text": "合格"},
            {"kind": "text", "box": [0.3407, 0.6146, 0.3167, 0.0375], "text": "葛城リーリヤ"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }
    rep_pass = produce.scout_scene(pass_banner, guard=guard)
    assert rep_pass["screen"] == "popup_reward"
    assert rep_pass["planned_tap"]["label"] == "TAPで次へ"
    assert abs(rep_pass["planned_tap"]["point"][0] - 0.50095) < 0.002
    assert abs(rep_pass["planned_tap"]["point"][1] - 0.89525) < 0.002

    # Variants: `タップで次へ`, `タップして次へ`, `TAP TO NEXT` (even with top-right `スキップ`).
    for prompt_text in ("タップで次へ", "タップして次へ", "TAP TO NEXT"):
        v = _view(
            _el("button", "スキップ", 0.82, 0.03, 0.14, 0.04, state="secondary"),
            _el("text", prompt_text, 0.35, 0.87, 0.30, 0.04),
            ts=803.0,
        )
        rep_var = produce.scout_scene(v, guard=guard)
        assert rep_var["screen"] == "popup_reward"
        assert rep_var["planned_tap"]["label"] == prompt_text
        assert abs(rep_var["planned_tap"]["point"][0] - 0.50) < 0.01
        assert abs(rep_var["planned_tap"]["point"][1] - 0.89) < 0.01


def test_post_produce_result_sequence_records_rank_score_memory_and_advances_banners(tmp_path: Path):
    """Full post-produce sequence (`判定 | 不合格 | TAPで次へ` -> `評価ランク`/`最終評価` ->
    `メモリー獲得` -> `親愛度` -> `プロデューサーLv` -> `ミッション達成` -> `獲得報酬` -> `完了`)
    advances cleanly without falling into `event_choice`, records `final_rank`, `final_score`,
    and `memory_generated` on `ProduceState`, and persists `status == "done"`.
    """
    judgement_view = produce._as_view({
        "ts": 900.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.1944, 0.4542, 0.2093, 0.074], "text": "判定"},
            {"kind": "button", "state": "secondary", "box": [0.4037, 0.4542, 0.4037, 0.074], "text": "不合格"},
            {"kind": "text", "box": [0.4444, 0.5917, 0.113, 0.026], "text": "Agitato"},
            {"kind": "text", "box": [0.3407, 0.6146, 0.3167, 0.0375], "text": "葛城リーリヤ"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    })
    eval_rank_view = _view(
        _el("text", "評価ランク D+", 0.25, 0.22, 0.50, 0.06),
        _el("text", "最終評価 4,120", 0.25, 0.32, 0.50, 0.05),
        _el("text", "TAPで次へ", 0.37, 0.876, 0.26, 0.038),
        ts=901.0,
    )
    memory_view = _view(
        _el("text", "メモリー獲得", 0.25, 0.12, 0.50, 0.05),
        _el("text", "葛城リーリヤ", 0.30, 0.52, 0.40, 0.04),
        _el("button", "次へ", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=902.0,
    )
    affection_view = _view(
        _el("button", "スキップ", 0.82, 0.03, 0.14, 0.04, state="secondary"),
        _el("text", "親愛度", 0.35, 0.20, 0.30, 0.05),
        _el("text", "Lv 9 -> 10", 0.35, 0.30, 0.30, 0.04),
        _el("text", "TAPで次へ", 0.37, 0.876, 0.26, 0.038),
        ts=903.0,
    )
    plv_view = _view(
        _el("text", "プロデューサーLv", 0.25, 0.22, 0.50, 0.05),
        _el("text", "EXP +250", 0.35, 0.35, 0.30, 0.04),
        _el("button", "次へ", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=904.0,
    )
    mission_view = _view(
        _el("text", "ミッション達成", 0.25, 0.20, 0.50, 0.05),
        _el("text", "プロデュースを完了しよう", 0.20, 0.35, 0.60, 0.04),
        _el("button", "閉じる", 0.35, 0.85, 0.30, 0.06, state="secondary"),
        ts=905.0,
    )
    reward_view = _view(
        _el("text", "獲得報酬", 0.30, 0.20, 0.40, 0.05),
        _el("text", "レッスンノート x5", 0.35, 0.35, 0.30, 0.04),
        _el("button", "OK", 0.35, 0.85, 0.30, 0.06, state="primary"),
        ts=906.0,
    )
    final_done_view = _view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=907.0,
    )

    # Verify individual banner classifications never fall into `event_choice`.
    for banner in (affection_view, plv_view, mission_view, reward_view):
        assert produce.classify_produce_screen(banner) == "popup_reward"

    # Verify `eval_rank_view` parses `D+` and `4120`, and `memory_view` sets `memory_generated=True`.
    parsed_eval = produce.parse_result_screen(eval_rank_view)
    assert parsed_eval["rank"] == "D+"
    assert parsed_eval["score"] == 4120
    assert parsed_eval["done_el"] is not None and parsed_eval["done_el"].text == "TAPで次へ"
    parsed_mem = produce.parse_result_screen(memory_view)
    assert parsed_mem["memory_generated"] is True
    assert parsed_mem["done_el"] is not None and parsed_mem["done_el"].text == "次へ"

    run = FakeProduceRun(
        [judgement_view, eval_rank_view, memory_view, affection_view, plv_view, mission_view, reward_view, final_done_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "full_post_produce",
    )
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank D+, score 4,120" in summary
    assert [lbl for lbl, _, _ in run.taps] == [
        "TAPで次へ",
        "TAPで次へ",
        "次へ",
        "TAPで次へ",
        "次へ",
        "閉じる",
        "OK",
        "完了",
    ]
    saved = json.loads(next((tmp_path / "full_post_produce" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "done"
    assert saved["final_rank"] == "D+"
    assert saved["final_score"] == 4120
    assert saved["memory_generated"] is True

    # If post-produce banners exit directly back to `lobby` / `scenario_select` after `result`,
    # `produce_play` finishes cleanly with `status == "done"` without starting a new run!
    lobby_after = _view(
        _el("button", "プロデュース", 0.5, 0.78),
        _el("button", "ミッション", 0.8, 0.12),
        _el("button", "プレゼント", 0.8, 0.20),
        ts=910.0,
    )
    run2 = FakeProduceRun(
        [eval_rank_view, memory_view, affection_view, lobby_after],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "post_produce_to_lobby",
    )
    summary2 = asyncio.run(produce.produce_play(run2))
    assert "produce complete: rank D+, score 4,120" in summary2
    assert [lbl for lbl, _, _ in run2.taps] == ["TAPで次へ", "次へ", "TAPで次へ"]
    saved2 = json.loads(next((tmp_path / "post_produce_to_lobby" / "produce" / "runs").glob("*.json")).read_text())
    assert saved2["status"] == "done"
    assert saved2["final_rank"] == "D+"
    assert saved2["final_score"] == 4120
    assert saved2["memory_generated"] is True


def test_final_produce_eval_screen_classifies_as_result_and_parses_rank_score():
    """Exact live `最終プロデュース評価 | 8453 | A | TAPで次へ` scene must classify as `result`
    BEFORE `popup_reward`, capture `rank="A"` and `score=8453`, and tap `TAPで次へ`.
    """
    live_eval_scene = {
        "ts": 920.0,
        "elements": [
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "8453"},
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "A"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_eval_scene, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["rank"] == "A"
    assert rep["parsed"]["score"] == 8453
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "TAPで次へ"
    assert guard.check_tap(live_eval_scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Reordered elements (score and rank appearing before header) still parse standalone score and rank.
    reordered_eval_scene = {
        "ts": 921.0,
        "elements": [
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "S+"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "14820"},
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }
    rep2 = produce.scout_scene(reordered_eval_scene, guard=guard)
    assert rep2["screen"] == "result"
    assert rep2["parsed"]["rank"] == "S+"
    assert rep2["parsed"]["score"] == 14820
    assert rep2["planned_tap"]["label"] == "TAPで次へ"


def test_memory_photo_select_screen_classifies_as_result_and_taps_next():
    """Exact live `メモリーにするフォトを選んでください` scene must classify as `result` with
    `memory_generated=True` and tap the active `次へ` button (NEVER `端末保存` or `アルバム保存`).
    """
    live_photo_scene = {
        "ts": 930.0,
        "elements": [
            {"kind": "button", "state": "dim", "box": [0.0981, 0.2594, 0.3907, 0.0365], "text": "このフォトをアルバムに保存"},
            {"kind": "button", "state": "secondary", "box": [0.5315, 0.8146, 0.1611, 0.0302], "text": "端末保存"},
            {"kind": "button", "state": "secondary", "box": [0.7148, 0.8115, 0.2259, 0.0385], "text": "アルバム保存"},
            {"kind": "button", "state": "primary", "box": [0.3352, 0.8771, 0.3315, 0.0583], "text": "次へ"},
            {"kind": "text", "box": [0.2019, 0.3365, 0.6019, 0.0208], "text": "メモリーにするフォトを選んでください"},
            {"kind": "text", "box": [0.2259, 0.3854, 0.0963, 0.0177], "text": "自動撮影"},
            {"kind": "text", "box": [0.5204, 0.3854, 0.1, 0.0177], "text": "自動撮影"},
            {"kind": "text", "box": [0.5037, 0.5146, 0.0222, 0.0083], "text": "9"},
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_photo_scene, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["memory_generated"] is True
    assert rep["parsed"]["rank"] is None
    assert rep["parsed"]["score"] is None
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "次へ"
    assert "保存" not in rep["planned_tap"]["label"]
    assert abs(rep["planned_tap"]["point"][0] - 0.50095) < 0.002
    assert abs(rep["planned_tap"]["point"][1] - 0.90625) < 0.002
    assert guard.check_tap(live_photo_scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_memory_photo_select_missing_next_ocr_waits_for_visual_proof():
    """A text-only read cannot invent the missing orange button."""
    live_photo_no_next = {
        "ts": 931.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.531, 0.815, 0.161, 0.03], "text": "端末保存"},
            {"kind": "button", "state": "secondary", "box": [0.715, 0.811, 0.226, 0.038], "text": "アルバム保存"},
            {"kind": "text", "box": [0.096, 0.264, 0.382, 0.027], "text": "このフォトをアルバムに保存"},
            {"kind": "text", "box": [0.202, 0.337, 0.602, 0.021], "text": "メモリーにするフォトを選んでください"},
            {"kind": "text", "box": [0.226, 0.385, 0.096, 0.018], "text": "自動撮影"},
            {"kind": "text", "box": [0.522, 0.385, 0.098, 0.018], "text": "自動撮影"},
            {"kind": "text", "box": [0.822, 0.385, 0.083, 0.018], "text": "自動撮影"},
        ],
    }
    guard = ProduceGuard()
    info = produce.inspect_produce_screen(live_photo_no_next, guard=guard)
    assert info.kind == "result"
    assert info.is_memory_photo_select is True
    assert info.danger.dangerous is False

    rep = produce.scout_scene(live_photo_no_next, guard=guard)
    assert rep["screen"] == "result"
    assert rep["recommendation"]["action"] == "wait_result"
    assert rep["parsed"]["needs_next"] and rep["planned_tap"] is None


def test_ending_cutscene_25_blank_frames_with_ocr_glitches_does_not_abort(tmp_path: Path, monkeypatch):
    """A 25+ frame blank ending cutscene (with brief 1-2 frame OCR glitches like `SeP2`, `5er3`)
    must NOT prematurely stop `produce_play` before `最終プロデュース評価` and photo selection appear.
    """
    assert produce.UNKNOWN_LOADING_MAX_RETRIES * produce.UNKNOWN_LOADING_RETRY_SLEEP_S >= 45.0
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    views: list[View] = []
    ts = 1000.0
    # 10 blank frames -> 2 OCR glitch frames -> 10 blank frames -> 2 OCR glitch frames -> 5 blank frames (25 blank total).
    for _ in range(10):
        views.append(_view(ts=ts))
        ts += 1.0
    views.append(_view(_el("text", "SeP2", 0.42, 0.50, 0.12, 0.04), ts=ts))
    ts += 1.0
    views.append(_view(_el("text", "5er3", 0.42, 0.50, 0.12, 0.04), ts=ts))
    ts += 1.0
    for _ in range(10):
        views.append(_view(ts=ts))
        ts += 1.0
    views.append(_view(_el("text", "Step 3", 0.42, 0.50, 0.14, 0.04), ts=ts))
    ts += 1.0
    views.append(_view(_el("text", "5er3", 0.42, 0.50, 0.12, 0.04), ts=ts))
    ts += 1.0
    for _ in range(5):
        views.append(_view(ts=ts))
        ts += 1.0

    # Followed by exact live ending screens: 最終プロデュース評価 -> メモリーにするフォト -> 完了.
    views.append(produce._as_view({
        "ts": ts,
        "elements": [
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "8453"},
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "A"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }))
    ts += 1.0
    views.append(produce._as_view({
        "ts": ts,
        "elements": [
            {"kind": "button", "state": "dim", "box": [0.0981, 0.2594, 0.3907, 0.0365], "text": "このフォトをアルバムに保存"},
            {"kind": "button", "state": "secondary", "box": [0.5315, 0.8146, 0.1611, 0.0302], "text": "端末保存"},
            {"kind": "button", "state": "secondary", "box": [0.7148, 0.8115, 0.2259, 0.0385], "text": "アルバム保存"},
            {"kind": "button", "state": "primary", "box": [0.3352, 0.8771, 0.3315, 0.0583], "text": "次へ"},
            {"kind": "text", "box": [0.2019, 0.3365, 0.6019, 0.0208], "text": "メモリーにするフォトを選んでください"},
            {"kind": "text", "box": [0.2259, 0.3854, 0.0963, 0.0177], "text": "自動撮影"},
        ],
    }))
    ts += 1.0
    views.append(_view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=ts,
    ))

    run = FakeProduceRun(views, args={"dry_run": "0", "max_steps": "60"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank A, score 8,453" in summary
    assert [lbl for lbl, _, _ in run.taps] == ["TAPで次へ", "次へ", "完了"]

    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "done"
    assert saved["final_rank"] == "A"
    assert saved["final_score"] == 8453
    # The sparse control ends immediately after photo selection, without a reveal.
    assert saved["memory_generated"] is False


def test_memory_photo_save_confirm_modal_classifies_setup_modal_and_allows_decide():
    """Live end-of-produce memory-photo save confirmation modal (`確認` -> `決定`) must classify as
    `setup_modal` (not `result`/`event_choice`), tap the active `決定` button, and pass `ProduceGuard`,
    while generic `確認` dialogs and real `メモリー削除`/`メモリーを変換`/`プロデュースデータの破棄`
    remain hard-blocked.
    """
    live_save_confirm = {
        "ts": 935.0,
        "elements": [
            {"kind": "button", "state": "dim", "box": [0.0981, 0.2594, 0.3907, 0.0365], "text": "このフトを7ルバムに"},
            {"kind": "dialog", "box": [0.037, 0.477, 0.928, 0.430], "text": "確認"},
            {"kind": "text", "box": [0.083, 0.554, 0.834, 0.030], "text": "選択したフォトをメモリーとして保存しますか？"},
            {"kind": "text", "box": [0.098, 0.590, 0.720, 0.027], "text": "保存していないフォトは削除されます"},
            {"kind": "button", "state": "secondary", "box": [0.130, 0.876, 0.352, 0.060], "text": "×キャンセル"},
            {"kind": "button", "state": "primary", "box": [0.520, 0.877, 0.354, 0.059], "text": "決定"},
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_save_confirm, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "決定"
    audit = guard.check_tap(live_save_confirm, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Even when background `このフォトをアルバムに保存` + `次へ` peek through, `setup_modal` wins and taps `決定`.
    save_confirm_over_result = {
        "ts": 936.0,
        "elements": [
            {"kind": "button", "state": "dim", "box": [0.0981, 0.2594, 0.3907, 0.0365], "text": "このフォトをアルバムに保存"},
            {"kind": "button", "state": "secondary", "box": [0.3352, 0.8771, 0.3315, 0.0583], "text": "次へ"},
            {"kind": "dialog", "box": [0.037, 0.477, 0.928, 0.430], "text": "確認"},
            {"kind": "text", "box": [0.083, 0.554, 0.834, 0.030], "text": "選択したフォトをメモリーとして保存しますか？"},
            {"kind": "text", "box": [0.098, 0.590, 0.720, 0.027], "text": "保存していないフォトは削除されます"},
            {"kind": "button", "state": "secondary", "box": [0.130, 0.876, 0.352, 0.060], "text": "×キャンセル"},
            {"kind": "button", "state": "primary", "box": [0.520, 0.877, 0.354, 0.059], "text": "決定"},
        ],
    }
    rep_bg = produce.scout_scene(save_confirm_over_result, guard=guard)
    assert rep_bg["screen"] == "setup_modal"
    assert rep_bg["planned_tap"]["label"] == "決定"
    assert guard.check_tap(save_confirm_over_result, "決定", "confirm memory photo save")["decision"] == "allow"

    # Generic `確認` dialog without `フォトをメモリーとして保存` must still block as `unexpected_popup`.
    generic_confirm = _view(
        _el("dialog", "確認", 0.04, 0.48, 0.92, 0.42),
        _el("text", "本当に実行しますか？", 0.08, 0.56, 0.80, 0.04),
        _el("button", "×キャンセル", 0.13, 0.88, 0.35, 0.06, state="secondary"),
        _el("button", "決定", 0.52, 0.88, 0.35, 0.06, state="primary"),
    )
    with pytest.raises(GuardBlocked) as exc_generic:
        guard.check_tap(generic_confirm, "決定", "blind confirm on generic 確認")
    assert exc_generic.value.category == "unexpected_popup"

    # Real destructive screens remain hard-blocked (`destructive_action`).
    for text in (
        "メモリー削除を実行しますか？",
        "選択したメモリーを変換しますか？",
        "プロデュースデータの破棄",
    ):
        destructive = _view(
            _el("dialog", "確認", 0.04, 0.48, 0.92, 0.42),
            _el("text", text, 0.08, 0.56, 0.80, 0.04),
            _el("button", "×キャンセル", 0.13, 0.88, 0.35, 0.06, state="secondary"),
            _el("button", "決定", 0.52, 0.88, 0.35, 0.06, state="primary"),
        )
        assert produce.classify_produce_screen(destructive, guard=guard) == "danger"
        with pytest.raises(GuardBlocked) as exc_dest:
            guard.check_tap(destructive, "決定", "must block destructive action")
        assert exc_dest.value.category == "destructive_action"


def test_memory_generate_screen_classifies_as_result_and_taps_generate():
    """Exact live `MEMORY` + `生成` screen must classify as `result` (never `event_choice`),
    return `action="generate_memory"` (never `"finish"`), tap `生成` in a single tap,
    and pass `ProduceGuard`.
    """
    live_memory_gen = {
        "ts": 940.0,
        "elements": [
            {"kind": "button", "state": "primary", "box": [0.387, 0.699, 0.226, 0.128], "text": "生成"},
            {"kind": "text", "box": [0.444, 0.138, 0.109, 0.018], "text": "MEMORY"},
            {"kind": "text", "box": [0.35, 0.477, 0.306, 0.054], "text": "葛城リーパ"},
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_memory_gen, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["memory_generated"] is True
    assert rep["recommendation"]["action"] == "generate_memory"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "生成"
    assert abs(rep["planned_tap"]["point"][0] - 0.500) < 0.002
    assert 0.699 < rep["planned_tap"]["point"][1] < produce.COLOROS_HOMEGESTURE_DEAD_BAND_Y[0]
    assert guard.check_tap(live_memory_gen, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Variant with `メモリー生成` header + active `生成` button also taps `生成` without finishing.
    jp_memory_gen = {
        "ts": 941.0,
        "elements": [
            {"kind": "text", "box": [0.30, 0.12, 0.40, 0.04], "text": "メモリー生成"},
            {"kind": "button", "state": "primary", "box": [0.387, 0.699, 0.226, 0.128], "text": "生成"},
        ],
    }
    rep_jp = produce.scout_scene(jp_memory_gen, guard=guard)
    assert rep_jp["screen"] == "result"
    assert rep_jp["recommendation"]["action"] == "generate_memory"
    assert rep_jp["planned_tap"]["label"] == "生成"
    assert guard.check_tap(jp_memory_gen, "生成", "generate produce memory")["decision"] == "allow"

    # Mid-transition `メモリー生成` / `MEMORY` frame (no active `生成` button yet) must wait, NOT finish!
    transition_no_btn = {
        "ts": 942.0,
        "elements": [
            {"kind": "text", "box": [0.30, 0.12, 0.40, 0.04], "text": "メモリー生成"},
        ],
    }
    rep_wait = produce.scout_scene(transition_no_btn, guard=guard)
    assert rep_wait["screen"] == "result"
    assert rep_wait["recommendation"]["action"] == "wait_result"
    assert rep_wait["planned_tap"] is None


def test_memory_card_reveal_screen_with_bottom_tap_classifies_as_result():
    """Exact live memory-card reveal screen (ability rows detected as `button` + bottom `TAP`)
    must classify as `result` BEFORE `week_schedule` / `event_choice`, never tap ability rows,
    and tap the bottom `TAP` prompt (allowed by `ProduceGuard`).
    """
    live_memory_reveal = {
        "ts": 950.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.089, 0.352, 0.822, 0.067], "text": "時、70％の確率で 【センス専用】 1ビジュアルSPレッスン開始 好調2ターン"},
            {"kind": "button", "state": "secondary", "box": [0.089, 0.429, 0.822, 0.067], "text": "時、50％の確率で 【センス専用】 ダンスSPレッスン開始 好調2ターン"},
            {"kind": "button", "state": "secondary", "box": [0.109, 0.51, 0.1, 0.057], "text": "日 初期ボーカル上昇+10"},
            {"kind": "button", "state": "secondary", "box": [0.089, 0.581, 0.822, 0.067], "text": "ビジュアルパラメータボーナス+1.4％"},
            {"kind": "text", "box": [0.33, 0.177, 0.074, 0.043], "text": "■"},
            {"kind": "text", "box": [0.454, 0.846, 0.096, 0.027], "text": "TAP"},
            {"kind": "tile", "box": [0.111, 0.511, 0.096, 0.054], "text": ""},
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_memory_reveal, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["memory_generated"] is True
    assert rep["recommendation"]["action"] == "advance_result"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "TAP"
    assert abs(rep["planned_tap"]["point"][0] - 0.502) < 0.002
    assert abs(rep["planned_tap"]["point"][1] - 0.8595) < 0.002
    assert guard.check_tap(live_memory_reveal, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Even if an ability row contains `終了` (e.g. `レッスン終了時、体力回復+2`), must still tap `TAP`.
    reveal_with_end_ability = {
        "ts": 951.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.089, 0.429, 0.822, 0.067], "text": "レッスン終了時、体力回復+2"},
            {"kind": "button", "state": "secondary", "box": [0.089, 0.581, 0.822, 0.067], "text": "ビジュアルパラメータボーナス+1.4％"},
            {"kind": "text", "box": [0.454, 0.846, 0.096, 0.027], "text": "TAP"},
        ],
    }
    rep2 = produce.scout_scene(reveal_with_end_ability, guard=guard)
    assert rep2["screen"] == "result"
    assert rep2["recommendation"]["action"] == "advance_result"
    assert rep2["planned_tap"]["label"] == "TAP"

    # Terminal completion screen with `プロデュース終了` and no actionable advance button returns `finish`.
    terminal_only = _view(_el("text", "プロデュース終了", 0.30, 0.40, 0.40, 0.05), ts=952.0)
    rep_term = produce.scout_scene(terminal_only, guard=guard)
    assert rep_term["screen"] == "result"
    assert rep_term["recommendation"]["action"] == "finish"
    assert rep_term["planned_tap"] is None


def test_full_memory_generation_and_reveal_sequence_completes_without_restarting(tmp_path: Path, monkeypatch):
    """End-to-end Run #1 regression: `最終プロデュース評価` -> `メモリーにするフォト` ->
    `メモリーフォト保存確認` (`決定`) -> transition frames (no premature finish) -> `MEMORY` + `生成` ->
    18 animation frames (`■`, `759 | 479 | 1703`, `SPレッスン | ■`, no abort on `unknown_streak`) ->
    memory-card reveal (`TAP`) -> post-produce banners -> `lobby` (finishes Run #1 cleanly without
    tapping `プロデュース` to start a 2nd run).
    """
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    eval_view = produce._as_view({
        "ts": 1100.0,
        "elements": [
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "8453"},
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "A"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    })
    photo_select_view = produce._as_view({
        "ts": 1101.0,
        "elements": [
            {"kind": "button", "state": "dim", "box": [0.0981, 0.2594, 0.3907, 0.0365], "text": "このフォトをアルバムに保存"},
            {"kind": "button", "state": "primary", "box": [0.3352, 0.8771, 0.3315, 0.0583], "text": "次へ"},
            {"kind": "text", "box": [0.2019, 0.3365, 0.6019, 0.0208], "text": "メモリーにするフォトを選んでください"},
        ],
    })
    photo_save_confirm = produce._as_view({
        "ts": 1102.0,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.477, 0.928, 0.430], "text": "確認"},
            {"kind": "text", "box": [0.083, 0.554, 0.834, 0.030], "text": "選択したフォトをメモリーとして保存しますか？"},
            {"kind": "text", "box": [0.098, 0.590, 0.720, 0.027], "text": "保存していないフォトは削除されます"},
            {"kind": "button", "state": "secondary", "box": [0.130, 0.876, 0.352, 0.060], "text": "×キャンセル"},
            {"kind": "button", "state": "primary", "box": [0.520, 0.877, 0.354, 0.059], "text": "決定"},
        ],
    })
    mem_transition_1 = _view(_el("text", "メモリー生成", 0.30, 0.14, 0.40, 0.04), ts=1103.0)
    mem_transition_2 = _view(
        _el("text", "MEMORY", 0.444, 0.138, 0.109, 0.018),
        _el("text", "葛城リーパ", 0.35, 0.477, 0.306, 0.054),
        ts=1104.0,
    )
    memory_generate_view = produce._as_view({
        "ts": 1105.0,
        "elements": [
            {"kind": "button", "state": "primary", "box": [0.387, 0.699, 0.226, 0.128], "text": "生成"},
            {"kind": "text", "box": [0.444, 0.138, 0.109, 0.018], "text": "MEMORY"},
            {"kind": "text", "box": [0.35, 0.477, 0.306, 0.054], "text": "葛城リーパ"},
        ],
    })

    # 18 frames of memory-card reveal animation (must wait without aborting or blind-tapping).
    anim_templates = [
        [_el("text", "■", 0.30, 0.40, 0.05, 0.04), _el("text", "■", 0.50, 0.40, 0.05, 0.04), _el("text", "■", 0.70, 0.40, 0.05, 0.04)],
        [_el("text", "759", 0.25, 0.40, 0.08, 0.04), _el("text", "479", 0.45, 0.40, 0.08, 0.04), _el("text", "1703", 0.65, 0.40, 0.10, 0.04), _el("text", "■", 0.50, 0.55, 0.05, 0.04)],
        [_el("text", "SPレッスン", 0.30, 0.45, 0.20, 0.04), _el("text", "■", 0.55, 0.45, 0.05, 0.04), _el("text", "■", 0.70, 0.45, 0.05, 0.04)],
    ]
    anim_views = [
        _view(*anim_templates[i % len(anim_templates)], ts=1106.0 + i)
        for i in range(18)
    ]

    memory_reveal_view = produce._as_view({
        "ts": 1130.0,
        "elements": [
            {"kind": "button", "state": "secondary", "box": [0.089, 0.352, 0.822, 0.067], "text": "時、70％の確率で 【センス専用】 1ビジュアルSPレッスン開始 好調2ターン"},
            {"kind": "button", "state": "secondary", "box": [0.089, 0.429, 0.822, 0.067], "text": "時、50％の確率で 【センス専用】 ダンスSPレッスン開始 好調2ターン"},
            {"kind": "button", "state": "secondary", "box": [0.109, 0.51, 0.1, 0.057], "text": "日 初期ボーカル上昇+10"},
            {"kind": "button", "state": "secondary", "box": [0.089, 0.581, 0.822, 0.067], "text": "ビジュアルパラメータボーナス+1.4％"},
            {"kind": "text", "box": [0.33, 0.177, 0.074, 0.043], "text": "■"},
            {"kind": "text", "box": [0.454, 0.846, 0.096, 0.027], "text": "TAP"},
            {"kind": "tile", "box": [0.111, 0.511, 0.096, 0.054], "text": ""},
        ],
    })
    affection_view = _view(
        _el("text", "親愛度", 0.35, 0.20, 0.30, 0.05),
        _el("text", "TAPで次へ", 0.37, 0.876, 0.26, 0.038),
        ts=1131.0,
    )
    reward_view = _view(
        _el("text", "獲得報酬", 0.30, 0.20, 0.40, 0.05),
        _el("button", "OK", 0.35, 0.85, 0.30, 0.06, state="primary"),
        ts=1132.0,
    )
    lobby_after = _view(
        _el("button", "プロデュース", 0.50, 0.78, 0.30, 0.07, state="primary"),
        _el("button", "ミッション", 0.80, 0.12, 0.15, 0.04),
        _el("button", "プレゼント", 0.80, 0.20, 0.15, 0.04),
        ts=1133.0,
    )

    views = [
        eval_view,
        photo_select_view,
        photo_save_confirm,
        mem_transition_1,
        mem_transition_2,
        memory_generate_view,
        *anim_views,
        memory_reveal_view,
        affection_view,
        reward_view,
        lobby_after,
    ]
    run = FakeProduceRun(views, args={"dry_run": "0", "max_steps": "60"}, data_dir=tmp_path / "run1_memory_reveal")
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank A, score 8,453" in summary
    assert [lbl for lbl, _, _ in run.taps] == ["TAPで次へ", "次へ", "決定", "生成", "TAP", "TAPで次へ", "OK"]

    saved = json.loads(next((tmp_path / "run1_memory_reveal" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "done"
    assert saved["final_rank"] == "A"
    assert saved["final_score"] == 8453
    assert saved["memory_generated"] is True
    assert saved["post_produce"] is True
    assert len(saved["guard_audit"]) == 7
    assert all(a["decision"] == "allow" for a in saved["guard_audit"])

    # Also verify `scout_scene` on `lobby` after `post_produce=True` recommends `finish` with `planned_tap=None`.
    st_done = produce.ProduceState(run_id="after", final_rank="A", final_score=8453, memory_generated=True, post_produce=True)
    rep_lobby = produce.scout_scene(lobby_after, st_done)
    assert rep_lobby["screen"] == "lobby"
    assert rep_lobby["recommendation"]["action"] == "finish"
    assert rep_lobby["planned_tap"] is None

    # Resuming `produce_play` directly on `メモリーフォト保存確認` sets `post_produce=True` and
    # survives the transition + 18-frame reveal animation cleanly without restarting on `lobby`.
    resume_views = [
        photo_save_confirm,
        mem_transition_1,
        memory_generate_view,
        *anim_views,
        memory_reveal_view,
        lobby_after,
    ]
    run_resume = FakeProduceRun(resume_views, args={"dry_run": "0", "max_steps": "60"}, data_dir=tmp_path / "resume_save_confirm")
    summary_resume = asyncio.run(produce.produce_play(run_resume))
    assert "produce complete" in summary_resume
    assert [lbl for lbl, _, _ in run_resume.taps] == ["決定", "生成", "TAP"]
    saved_resume = json.loads(next((tmp_path / "resume_save_confirm" / "produce" / "runs").glob("*.json")).read_text())
    assert saved_resume["status"] == "done"
    assert saved_resume["memory_generated"] is True
    assert saved_resume["post_produce"] is True


def test_generated_memory_detail_classified_as_result_and_targets_bottom_next():
    raw_items = [
        ("button", "10", [0.002, 0.202, 0.144, 0.053]),
        ("button", "メモリー変換", [0.032, 0.327, 0.243, 0.038]),
        ("button", "プロデュース", [0.132, 0.467, 0.367, 0.04]),
        ("button", "ステージ", [0.504, 0.467, 0.367, 0.04]),
        ("button", "中間試験/1次オーディション後に獲得", [0.42, 0.526, 0.517, 0.025]),
        ("button", "センスのみ", [0.328, 0.597, 0.232, 0.026]),
        ("icon", "再生成", [0.111, 0.83, 0.126, 0.088]),
        ("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
        ("text", "B+", [0.03, 0.019, 0.169, 0.083]),
        ("text", "Agitato", [0.161, 0.381, 0.135, 0.026]),
        ("text", "プロデュース履歴", [0.72, 0.389, 0.235, 0.026]),
        ("text", "葛城リーリヤ", [0.163, 0.403, 0.287, 0.031]),
        ("text", "獲得可能スキルカード", [0.061, 0.524, 0.335, 0.021]),
        ("text", "エキサイト+", [0.274, 0.555, 0.23, 0.028]),
        ("text", "アビリティ", [0.057, 0.714, 0.174, 0.027]),
        ("text", "あと1回可能", [0.03, 0.86, 0.174, 0.022]),
        ("text", "メモリーー覧", [0.726, 0.894, 0.183, 0.025]),
    ]
    v = View(
        [El(kind=k, text=t, box=tuple(b), state="") for k, t, b in raw_items],
        ts=2000.0,
    )
    info = produce.inspect_produce_screen(v)
    assert info.kind == "result"
    assert info.danger.dangerous is False

    st = produce.ProduceState(run_id="gen-mem-detail")
    rep = produce.scout_scene(v, st)
    assert rep["screen"] == "result"
    assert rep["recommendation"]["action"] == "advance_result"
    assert rep["recommendation"]["rank"] == "B+"
    assert rep["recommendation"]["memory_generated"] is True
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "次へ"
    assert rep["planned_tap"]["point"][1] >= 0.82


def test_tomorrow_exam_week_inference_and_infer_exam_kind_final():
    # Week 17 resume showing `明日は最終試験だ。` without `最終まで残りN週`.
    w17_view = _view(
        _el("text", "明日は最終試験だ。", 0.10, 0.20, 0.60, 0.04),
        _el("text", "体力 28/40", 0.08, 0.04, 0.22, 0.03),
        _el("button", "追い込みレッスン", 0.20, 0.70, 0.30, 0.08),
        _el("button", "休む", 0.65, 0.70, 0.25, 0.08),
        ts=2100.0,
    )
    ws17 = produce.parse_week_status(w17_view)
    assert ws17.week == 17
    assert ws17.phase == "final"
    assert ws17.weeks_to_exam == 1

    st17 = produce.ProduceState(run_id="resume-w17", week=1)
    rep17 = produce.scout_scene(w17_view, st17)
    assert rep17["screen"] == "week_schedule"
    assert st17.week == 17

    # Week 9 resume showing `明日は中間試験だ。` without `中間まで残りN週`.
    w9_view = _view(
        _el("text", "明日は中間試験だ。", 0.10, 0.20, 0.60, 0.04),
        _el("text", "体力 28/40", 0.08, 0.04, 0.22, 0.03),
        _el("button", "追い込みレッスン", 0.20, 0.70, 0.30, 0.08),
        _el("button", "休む", 0.65, 0.70, 0.25, 0.08),
        ts=2101.0,
    )
    st9 = produce.ProduceState(run_id="resume-w9", week=1)
    produce.scout_scene(w9_view, st9)
    assert st9.week == 9

    # `_infer_exam_kind` returns "final" even when `state.week == 1`:
    st_default = produce.ProduceState(run_id="default-w1", week=1)
    # 1) Explicit `最終試験` text
    v_final_txt = _view(_el("text", "最終試験", 0.30, 0.05, 0.30, 0.04))
    assert produce._infer_exam_kind(v_final_txt, st_default) == "final"
    # 2) `turns_left >= 12` (inline or split top-right turn dial)
    v_turns_inline = _view(_el("text", "残り12ターン", 0.72, 0.05, 0.22, 0.04))
    assert produce._infer_exam_kind(v_turns_inline, st_default) == "final"
    v_turns_split = _view(
        _el("text", "残りターン", 0.72, 0.04, 0.20, 0.03),
        _el("text", "12", 0.78, 0.08, 0.10, 0.05),
    )
    assert produce._infer_exam_kind(v_turns_split, st_default) == "final"
    # 3) HUD rival score >= 30,000
    v_rival_high = _view(
        _el("text", "1st", 0.10, 0.06, 0.10, 0.03),
        _el("text", "42,500", 0.10, 0.10, 0.18, 0.03),
    )
    assert produce._infer_exam_kind(v_rival_high, st_default) == "final"
    # 4) `last_battle_spec` target_score >= 30,000
    st_spec = produce.ProduceState(
        run_id="spec-final",
        week=1,
        last_battle_spec={"kind": "exam", "target_score": 45000},
    )
    assert produce._infer_exam_kind(None, st_spec) == "final"
    # Sanity check: midterm with 10 turns and low rival score still infers "midterm".
    v_midterm = _view(
        _el("text", "残り10ターン", 0.72, 0.05, 0.22, 0.04),
        _el("text", "13,185", 0.10, 0.10, 0.18, 0.03),
    )
    assert produce._infer_exam_kind(v_midterm, st_default) == "midterm"


@pytest.mark.usefixtures("no_masterdata_snapping")  # made-up names
def test_run_battle_handoff_syncs_deck_and_items_from_battle_result(monkeypatch):
    async def fake_play_battle(r, think, **kwargs):
        r.battle_result = {
            "drinks": ["センブリソーダ"],
            "stamina": 22,
            "max_stamina": 45,
            "deck": ["国民的アイドル+", "エキサイト+", "魅惑の視線"],
            "items": ["初星ブレス", "思い出のペンライト"],
        }
        return "victory"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle)

    class _DummyRun:
        async def step(self, msg, level="info"):
            pass

    st = produce.ProduceState(
        run_id="sync-deck-items",
        week=5,
        drinks=["ウーロン茶"],
        stamina=30,
        max_stamina=40,
        deck=["アピールの基本"],
        items=[],
    )
    outcome = asyncio.run(produce._run_battle_handoff(_DummyRun(), st, is_lesson=True))
    assert outcome == "victory"
    assert st.drinks == ["センブリソーダ"]
    assert st.stamina == 22
    assert st.max_stamina == 45
    assert st.deck == ["国民的アイドル+", "エキサイト+", "魅惑の視線"]
    assert st.items == ["初星ブレス", "思い出のペンライト"]

    # Empty deck/items in battle_result must NOT clobber existing state.
    async def fake_play_battle_empty(r, think, **kwargs):
        r.battle_result = {"drinks": [], "stamina": 18, "deck": [], "items": []}
        return "victory"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle_empty)
    asyncio.run(produce._run_battle_handoff(_DummyRun(), st, is_lesson=True))
    assert st.deck == ["国民的アイドル+", "エキサイト+", "魅惑の視線"]
    assert st.items == ["初星ブレス", "思い出のペンライト"]


def test_live_clipped_home_screen_classifies_as_lobby_and_plans_resume_produce():
    """Exact live Home-screen OCR capture with clipped `ホー` / `ガシ` bottom nav and `親爱度` / `TAP` / `完了`."""
    raw_items = [
        ("button", "B 100/100", [0.415, 0.023, 0.269, 0.029]),
        ("button", "60 PI", [0.037, 0.021, 0.148, 0.083]),
        ("icon", "親爱度", [0.048, 0.327, 0.096, 0.075]),
        ("icon", "プレゼント", [0.832, 0.327, 0.143, 0.075]),
        ("button", "68%", [0.048, 0.449, 0.098, 0.02]),
        ("icon", "ミッション", [0.837, 0.418, 0.133, 0.076]),
        ("button", "完了", [0.048, 0.542, 0.098, 0.019]),
        ("button", "TAP", [0.235, 0.629, 0.118, 0.042]),
        ("icon", "NEW", [0.05, 0.604, 0.117, 0.09]),
        ("button", "×50", [0.667, 0.698, 0.104, 0.022]),
        ("button", "プロデュース中", [0.259, 0.747, 0.374, 0.086]),
        ("icon", "ショップ", [0.809, 0.69, 0.144, 0.101]),
        ("text", "38,390+", [0.78, 0.025, 0.176, 0.025]),
        ("text", "1回きりお得!", [0.631, 0.104, 0.22, 0.024]),
        ("text", "增量！", [0.631, 0.139, 0.154, 0.042]),
        ("text", "ジュエル", [0.639, 0.13, 0.128, 0.018]),
        ("text", "活動費", [0.044, 0.469, 0.098, 0.025]),
        ("text", "お仕事", [0.046, 0.56, 0.104, 0.025]),
        ("text", "パス", [0.807, 0.603, 0.135, 0.027]),
        ("text", "期間限定", [0.82, 0.645, 0.109, 0.022]),
        ("text", "18週目", [0.435, 0.808, 0.132, 0.03]),
        ("text", "ガシ", [0.819, 0.863, 0.08, 0.04]),
        ("text", "アイドル", [0.248, 0.9, 0.124, 0.04]),
        ("text", "ホー", [0.459, 0.926, 0.056, 0.016]),
        ("text", "コンテスト", [0.615, 0.898, 0.15, 0.043]),
        ("icon", "menu", [0.87, 0.929, 0.07, 0.04]),
    ]
    live_home = View([El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items], ts=3000.0)

    info = produce.inspect_produce_screen(live_home)
    assert info.danger.dangerous is False
    assert info.kind == "lobby"

    rep = produce.scout_scene(live_home)
    assert rep["screen"] == "lobby"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "プロデュース中"
    assert rep["planned_tap"]["point"] == pytest.approx([0.259 + 0.374 / 2, 0.747 + 0.086 / 2], abs=1e-3)


def test_live_produce_complete_screen_needs_verified_next(tmp_path: Path):
    """Wait for an actual Next control and never read the fan count as score."""
    raw_items = [
        ("text", "プロデュース", [0.541, 0.008, 0.385, 0.066]),
        ("text", "完了", [0.683, 0.047, 0.135, 0.044]),
        ("text", "PLv", [0.541, 0.085, 0.069, 0.023]),
        ("text", "60", [0.572, 0.11, 0.08, 0.032]),
        ("text", "あと51,730", [0.796, 0.135, 0.174, 0.029]),
        ("text", "961,452", [0.739, 0.208, 0.194, 0.031]),
        ("text", "獲得アイテム", [0.539, 0.41, 0.237, 0.028]),
        ("text", "イベント", [0.544, 0.466, 0.144, 0.028]),
        ("text", "プロデュース", [0.552, 0.581, 0.2, 0.024]),
        ("text", "プロデース履歴", [0.713, 0.895, 0.239, 0.025]),
    ]
    live_complete = View([El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items], ts=3100.0)

    guard = ProduceGuard()
    info = produce.inspect_produce_screen(live_complete, guard=guard)
    assert info.kind == "result"
    assert info.danger.dangerous is False

    st = produce.ProduceState(run_id="live-complete", final_rank="A", final_score=8453)
    rep = produce.scout_scene(live_complete, st, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["score"] is None
    assert rep["recommendation"]["action"] == "wait_result"
    assert rep["parsed"]["needs_next"] and rep["planned_tap"] is None

    # Layout fallback without the split header (`PLv` + `獲得アイテム` + `プロデース履歴`).
    no_header = View(
        [El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items[2:]],
        ts=3101.0,
    )
    rep_layout = produce.scout_scene(no_header, guard=ProduceGuard())
    assert rep_layout["screen"] == "result"
    assert rep_layout["planned_tap"] is None
    assert rep_layout["parsed"]["needs_next"]

    with_explicit_btn = View(
        [
            *[El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items],
            El(kind="button", box=(0.33, 0.87, 0.34, 0.06), text="ホームへ"),
        ],
        ts=3102.0,
    )
    rep_btn = produce.scout_scene(with_explicit_btn, guard=ProduceGuard())
    assert rep_btn["screen"] == "result"
    assert rep_btn["planned_tap"] is not None
    assert rep_btn["planned_tap"]["label"] == "ホームへ"
    assert rep_btn["planned_tap"]["point"] == pytest.approx([0.50, 0.90], abs=1e-3)

    # End-to-end `produce_play`: tapping `次へ` on `プロデュース完了` -> `lobby` finishes Run #1
    # cleanly (`post_produce=True`, `status="done"`) without tapping `プロデュース` for a 2nd run.
    lobby_after = _view(
        _el("button", "プロデュース", 0.50, 0.78, 0.30, 0.07, state="primary"),
        _el("button", "ミッション", 0.80, 0.12, 0.15, 0.04),
        _el("button", "プレゼント", 0.80, 0.20, 0.15, 0.04),
        ts=3105.0,
    )
    run = FakeProduceRun(
        [live_complete, _view(*live_complete.elements, _el("button", "次へ", .2, .83, .34, .08, state="primary")), lobby_after],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "live_complete_to_lobby",
    )
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete" in summary
    assert len(run.taps) == 1
    assert run.taps[0][0] == "次へ"
    assert list(run.taps[0][2]) == pytest.approx([.37, .87])

    saved = json.loads(next((tmp_path / "live_complete_to_lobby" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "done"
    assert saved["post_produce"] is True
    assert saved["final_score"] is None
    assert len(saved["guard_audit"]) == 1
    assert saved["guard_audit"][0]["decision"] == "allow"

    # `scout_scene` on `lobby` with `post_produce=True` returns `action="finish"` and no tap.
    rep_lobby = produce.scout_scene(lobby_after, produce.ProduceState(run_id="done", post_produce=True))
    assert rep_lobby["screen"] == "lobby"
    assert rep_lobby["recommendation"]["action"] == "finish"
    assert rep_lobby["planned_tap"] is None


def test_setup_modal_symmetric_right_button_fallback_rental_and_exclusions():
    """Live `レンタル可能` modal after `step3_memory` where RapidOCR misses the bright
    white-on-orange right confirm button (`次へ`) but detects left `X キャンセル` must
    emit the mirrored right-side tap `(0.695, 0.907)` with label `次へ` and pass real
    `ProduceGuard`. Non-allowlisted / excluded modals (`再挑戦確認`, `スキルカード詳細`,
    unknown modals) must NEVER use the symmetric fallback.
    """
    raw_rental = [
        ("dialog", "レンタル可能", None, [0.037, 0.654, 0.928, 0.253]),
        ("button", "レンタル可能", "dim", [0.037, 0.654, 0.767, 0.049]),
        ("button", "本日残りレンタル回数", "primary", [0.263, 0.805, 0.32, 0.029]),
        ("button", "X キャンセル", "secondary", [0.128, 0.876, 0.354, 0.062]),
        ("text", "メモリーレンタル回数が残っています。", None, [0.087, 0.73, 0.58, 0.024]),
        ("text", "レンタルメモリーを編成せず次へ進みますか？", None, [0.087, 0.757, 0.7, 0.025]),
        ("text", "3/3", None, [0.635, 0.804, 0.085, 0.031]),
    ]
    rental_view = View(
        [El(kind=k, box=tuple(b), text=t, state=s or "") for k, t, s, b in raw_rental],
        ts=4000.0,
    )

    guard = ProduceGuard()
    rep = produce.scout_scene(rental_view, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["screen_info"]["danger"]["dangerous"] is False
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["recommendation"]["fallback"] == "symmetric_right_button"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "次へ"
    assert rep["planned_tap"]["point"] == pytest.approx([0.695, 0.907], abs=1e-4)

    # Real ProduceGuard must allow tapping `次へ` on the exact live `レンタル可能` OCR scene.
    audit = guard.check_tap(rental_view, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Other allowlisted confirm modal (`休み確認` with left `いいえ`) -> label `決定`.
    rest_modal = _view(
        _el("dialog", "休み確認", 0.04, 0.65, 0.92, 0.25),
        _el("text", "休んで体力を回復しますか？", 0.10, 0.74, 0.70, 0.03),
        _el("button", "いいえ", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        ts=4001.0,
    )
    rep_rest = produce.scout_scene(rest_modal, guard=guard)
    assert rep_rest["screen"] == "setup_modal"
    assert rep_rest["planned_tap"] is not None
    assert rep_rest["planned_tap"]["label"] == "決定"
    assert rep_rest["planned_tap"]["point"] == pytest.approx([0.695, 0.907], abs=1e-4)
    assert guard.check_tap(rest_modal, rep_rest["planned_tap"]["label"], rep_rest["planned_tap"]["reason"])["decision"] == "allow"

    # `メモリーフォト保存確認` allowlisted confirm modal -> label `決定`.
    mem_photo_modal = _view(
        _el("dialog", "確認", 0.04, 0.65, 0.92, 0.25),
        _el("text", "選択したフォトをメモリーとして保存しますか？", 0.10, 0.74, 0.75, 0.03),
        _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        ts=4002.0,
    )
    rep_mem = produce.scout_scene(mem_photo_modal, guard=guard)
    assert rep_mem["screen"] == "setup_modal"
    assert rep_mem["planned_tap"] is not None
    assert rep_mem["planned_tap"]["label"] == "決定"
    assert rep_mem["planned_tap"]["point"] == pytest.approx([0.695, 0.907], abs=1e-4)
    assert guard.check_tap(mem_photo_modal, rep_mem["planned_tap"]["label"], rep_mem["planned_tap"]["reason"])["decision"] == "allow"

    # Explicit confirm button detected by OCR takes precedence over symmetric fallback.
    rental_with_explicit = View(
        [
            *rental_view.elements,
            El(kind="button", box=(0.52, 0.876, 0.354, 0.062), text="次へ", state="primary"),
        ],
        ts=4003.0,
    )
    rep_explicit = produce.scout_scene(rental_with_explicit, guard=guard)
    assert rep_explicit["planned_tap"] is not None
    assert rep_explicit["planned_tap"]["label"] == "次へ"
    assert "fallback" not in rep_explicit["recommendation"]
    assert rep_explicit["planned_tap"]["point"] == pytest.approx([0.52 + 0.354 / 2, 0.876 + 0.062 / 2], abs=1e-4)

    # NEVER apply symmetric fallback on `再挑戦確認`.
    retry_modal = _view(
        _el("dialog", "再挑戦確認", 0.04, 0.65, 0.92, 0.25),
        _el("text", "再挑戦が可能ですが本当に終了しますか？", 0.10, 0.74, 0.75, 0.03),
        _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        ts=4004.0,
    )
    rep_retry = produce.scout_scene(retry_modal, guard=guard)
    assert rep_retry["screen"] == "setup_modal"
    assert rep_retry["planned_tap"] is None

    # NEVER apply symmetric fallback on `スキルカード詳細`.
    detail_modal = _view(
        _el("dialog", "スキルカード詳細", 0.04, 0.65, 0.92, 0.25),
        _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        ts=4005.0,
    )
    rep_detail = produce.scout_scene(detail_modal, guard=guard)
    assert rep_detail["screen"] == "setup_modal"
    assert rep_detail["planned_tap"] is None

    # NEVER apply symmetric fallback on unknown/generic modals.
    generic_modal = _view(
        _el("dialog", "謎の確認ダイアログ", 0.04, 0.65, 0.92, 0.25),
        _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        ts=4006.0,
    )
    rep_generic = produce.scout_scene(generic_modal, guard=guard)
    assert rep_generic["planned_tap"] is None

    # Cancel button outside bottom-left (`cx >= 0.45` or `y < 0.80`) must not trigger fallback.
    bad_pos_modal = _view(
        _el("dialog", "レンタル可能", 0.04, 0.40, 0.92, 0.25),
        _el("button", "キャンセル", 0.128, 0.55, 0.354, 0.062, state="secondary"),
        ts=4007.0,
    )
    rep_bad_pos = produce.scout_scene(bad_pos_modal, guard=guard)
    assert rep_bad_pos["screen"] == "setup_modal"
    assert rep_bad_pos["planned_tap"] is None


def test_produce_play_stops_safely_after_four_consecutive_no_planned_tap(tmp_path: Path, monkeypatch):
    """`produce_play` must stop safely after 4 consecutive non-waiting steps with
    `planned_tap is None` instead of burning `max_steps`, and must reset the streak
    whenever a planned tap executes.
    """
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _no_tap_detail(ts: float) -> View:
        return _view(
            _el("dialog", "スキルカード詳細", 0.04, 0.65, 0.92, 0.25),
            _el("text", "アピールの基本", 0.10, 0.73, 0.50, 0.03),
            ts=ts,
        )

    # 1. 10 consecutive no-tap frames -> stops cleanly on step 4 with status="stopped".
    frames = [_no_tap_detail(5000.0 + i) for i in range(10)]
    run = FakeProduceRun(
        frames,
        args={"dry_run": "0", "max_steps": "50"},
        data_dir=tmp_path / "no_tap_stop",
    )
    summary = asyncio.run(produce.produce_play(run))
    assert summary == "stopped safely: screen=setup_modal had no planned tap 4 times"
    assert run.taps == []
    saved = json.loads(next((tmp_path / "no_tap_stop" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "stopped"
    assert len(saved["history"]) == 4

    # 2. A planned tap resets `no_tap_streak` (3 no-tap + 1 tapped + 4 no-tap = 8 steps total).
    tapped_modal = _view(
        _el("dialog", "スキルカード詳細", 0.04, 0.65, 0.92, 0.25),
        _el("button", "閉じる", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=5103.0,
    )
    mixed_frames = [
        _no_tap_detail(5100.0),
        _no_tap_detail(5101.0),
        _no_tap_detail(5102.0),
        tapped_modal,
        _no_tap_detail(5104.0),
        _no_tap_detail(5105.0),
        _no_tap_detail(5106.0),
        _no_tap_detail(5107.0),
        _no_tap_detail(5108.0),
    ]
    run_mixed = FakeProduceRun(
        mixed_frames,
        args={"dry_run": "0", "max_steps": "50"},
        data_dir=tmp_path / "no_tap_reset",
    )
    summary_mixed = asyncio.run(produce.produce_play(run_mixed))
    assert summary_mixed == "stopped safely: screen=setup_modal had no planned tap 4 times"
    assert len(run_mixed.taps) == 1
    assert run_mixed.taps[0][0] == "閉じる"
    saved_mixed = json.loads(next((tmp_path / "no_tap_reset" / "produce" / "runs").glob("*.json")).read_text())
    assert saved_mixed["status"] == "stopped"
    assert len(saved_mixed["history"]) == 8


def test_week1_live_pitem_reveal_classifies_as_popup_reward_and_records_item():
    """Exact live Week 1 support-event P-item reveal (`?美鈴からの贈り物`, whose effect text
    mentions `ボーカルSPレッスン終了時`) must classify as `popup_reward` (`pitem_popup`),
    NEVER `week_schedule`, tap a visible reward line (allowed by `ProduceGuard`), and
    record `美鈴からの贈り物` into `state.items`.
    """
    raw_items = [
        ("button", "中間まで 9 週", [0.044, 0.029, 0.222, 0.092]),
        ("button", "300 審查基準", [0.735, 0.029, 0.222, 0.092]),
        ("button", "の場合、", [0.106, 0.66, 0.189, 0.045]),
        ("button", "?美鈴からの贈り物", [0.294, 0.66, 0.602, 0.045]),
        ("button", "国", [0.72, 0.907, 0.111, 0.062]),
        ("text", "36/36", [0.45, 0.051, 0.159, 0.028]),
        ("text", "150", [0.509, 0.08, 0.107, 0.034]),
        ("text", "ボーカルSPレッスン終了時、ボーカルが400以上", [0.111, 0.713, 0.761, 0.027]),
        ("text", "ランダムなスキルカードを強化", [0.143, 0.771, 0.517, 0.024]),
        ("text", "寺叩の時小てんななの", [0.137, 0.802, 0.437, 0.017]),
    ]
    live_pitem = View(
        [El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items],
        ts=6000.0,
    )

    guard = ProduceGuard()
    state = produce.ProduceState(run_id="w1-pitem-live")
    rep = produce.scout_scene(live_pitem, state, guard=guard)

    assert rep["screen"] == "popup_reward"
    assert "pitem_popup" in rep["screen_info"]["cues"]
    assert rep["parsed"]["item"] == "美鈴からの贈り物"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["item"] == "美鈴からの贈り物"
    assert state.items == ["美鈴からの贈り物"]
    assert rep["planned_tap"] is not None
    assert produce._anchored_tap(live_pitem, rep["planned_tap"])

    # ProduceGuard must allow the planned dismissal tap cleanly.
    audit = guard.check_tap(live_pitem, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Re-scouting the same reveal popup must not duplicate the recorded item.
    produce.scout_scene(live_pitem, state, guard=guard)
    assert state.items == ["美鈴からの贈り物"]

    # P-item reveal whose effect lacks a standard `〜終了時` / `〜開始時` phrase still
    # classifies as `popup_reward` via HUD + known P-item banner name.
    no_trigger_pitem = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="中間まで 9 週"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.45, 0.051, 0.159, 0.028), text="36/36"),
            El(kind="button", box=(0.294, 0.66, 0.602, 0.045), text="?美鈴からの贈り物"),
            El(kind="text", box=(0.143, 0.771, 0.517, 0.024), text="スキルカード使用時、スコア+5"),
        ],
        ts=6001.0,
    )
    st2 = produce.ProduceState(run_id="w1-pitem-name-only")
    rep_name_only = produce.scout_scene(no_trigger_pitem, st2, guard=ProduceGuard())
    assert rep_name_only["screen"] == "popup_reward"
    assert "pitem_popup" in rep_name_only["screen_info"]["cues"]
    assert st2.items == ["美鈴からの贈り物"]
    assert produce._anchored_tap(no_trigger_pitem, rep_name_only["planned_tap"])


def test_hud_only_screen_without_schedule_actions_is_not_week_schedule():
    """A screen with top HUD (`中間まで N 週`, `審査基準`, `N/M` stamina) and non-action text
    mentioning `レッスン` / `試験` / `体力` but ZERO weekly schedule action buttons must
    NEVER be classified as `week_schedule`.
    """
    hud_only = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="中間まで 9 週"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.45, 0.051, 0.159, 0.028), text="36/36"),
            El(kind="text", box=(0.509, 0.08, 0.107, 0.034), text="150"),
            El(kind="text", box=(0.12, 0.74, 0.75, 0.03), text="次のレッスンに向けて体力を整えよう"),
        ],
        ts=6010.0,
    )
    assert produce.classify_produce_screen(hud_only) != "week_schedule"


@pytest.mark.usefixtures("no_masterdata_snapping")  # made-up names
def test_week1_live_trouble_card_reveal_classifies_as_popup_reward_and_records_card():
    """Exact live Week 1 `授業` trouble-card (`眠気`) acquisition reveal overlay must
    classify as `popup_reward` (`card_popup`), append `"眠気"` to `state.deck`, plan a
    `ProduceGuard`-approved tap at a visible reward line, and never fall through to `unknown`.
    """
    raw_items = [
        ("button", "授業", [0.044, 0.029, 0.222, 0.092]),
        ("button", "300 審查基準", [0.735, 0.029, 0.222, 0.092]),
        ("button", "レッスン中1回", [0.102, 0.658, 0.294, 0.092]),
        ("button", "眠気", [0.396, 0.658, 0.504, 0.092]),
        ("text", "36/36", [0.446, 0.051, 0.154, 0.028]),
        ("text", "150", [0.513, 0.082, 0.1, 0.031]),
        ("text", "NEW", [0.1, 0.629, 0.107, 0.029]),
        ("text", "眠気", [0.461, 0.621, 0.08, 0.027]),
        ("text", "……もしかしたら、新選組にも", [0.111, 0.766, 0.517, 0.024]),
        ("text", "詳しいかもしれませんね？", [0.104, 0.793, 0.446, 0.026]),
        ("tile", None, [0.344, 0.42, 0.317, 0.212]),
    ]
    live_trouble = View(
        [El(kind=k, box=tuple(b), text=t or "") for k, t, b in raw_items],
        ts=6100.0,
    )

    guard = ProduceGuard()
    state = produce.ProduceState(run_id="w1-trouble-nemuke-live")
    deck_before = len(state.deck)
    rep = produce.scout_scene(live_trouble, state, guard=guard)

    assert rep["screen"] == "popup_reward"
    assert "card_popup" in rep["screen_info"]["cues"]
    assert rep["parsed"]["acquired_card"] == "眠気"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["acquired_card"] == "眠気"
    assert len(state.deck) == deck_before + 1
    assert state.deck[-1] == "眠気"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["reason"] == "dismiss reward popup (card_popup)"
    assert produce._anchored_tap(live_trouble, rep["planned_tap"])

    audit = guard.check_tap(live_trouble, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Trouble-card reveal whose name is outside `rulelang.card_db()` (e.g. `・ハプニング`).
    happening = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="お出かけ"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.446, 0.051, 0.154, 0.028), text="28/36"),
            El(kind="text", box=(0.45, 0.62, 0.14, 0.03), text="・ハプニング"),
            El(kind="text", box=(0.12, 0.68, 0.50, 0.03), text="使用時、消去"),
            El(kind="tile", box=(0.344, 0.42, 0.317, 0.212), text=""),
        ],
        ts=6101.0,
    )
    st_hap = produce.ProduceState(run_id="w1-trouble-happening")
    rep_hap = produce.scout_scene(happening, st_hap, guard=ProduceGuard())
    assert rep_hap["screen"] == "popup_reward"
    assert "card_popup" in rep_hap["screen_info"]["cues"]
    assert rep_hap["parsed"]["acquired_card"] == "ハプニング"
    assert st_hap.deck[-1] == "ハプニング"


def test_skill_card_reveal_overlay_classifies_as_popup_reward_without_stealing_pickers():
    """Regular skill-card reveal overlays (e.g. `魅惑の視線` + `レッスン中1回` + top HUD)
    classify as `popup_reward` (`card_popup`), while real `card_pick`, `event_choice`,
    and `lesson_or_exam` screens keep their original classifications.
    """
    skill_reveal = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="中間まで 9 週"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.446, 0.051, 0.154, 0.028), text="36/36"),
            El(kind="text", box=(0.513, 0.082, 0.1, 0.031), text="150"),
            El(kind="tile", box=(0.344, 0.42, 0.317, 0.212), text=""),
            El(kind="text", box=(0.10, 0.629, 0.107, 0.029), text="NEW"),
            El(kind="text", box=(0.40, 0.621, 0.24, 0.030), text="?魅惑の視線"),
            El(kind="text", box=(0.12, 0.680, 0.60, 0.030), text="レッスン中1回 好調+4"),
        ],
        ts=6102.0,
    )
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="w1-skill-reveal")
    rep = produce.scout_scene(skill_reveal, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert "card_popup" in rep["screen_info"]["cues"]
    assert rep["parsed"]["acquired_card"] == "魅惑の視線"
    assert rep["recommendation"]["acquired_card"] == "魅惑の視線"
    assert st.deck[-1] == "魅惑の視線"
    assert produce._anchored_tap(skill_reveal, rep["planned_tap"])
    assert guard.check_tap(skill_reveal, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Real `card_pick` with `受け取る` button + HUD + single highlighted card must remain `card_pick`.
    real_card_pick = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="中間まで 9 週"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.446, 0.051, 0.154, 0.028), text="36/36"),
            El(kind="tile", box=(0.344, 0.42, 0.317, 0.212), text=""),
            El(kind="text", box=(0.40, 0.621, 0.24, 0.030), text="魅惑の視線"),
            El(kind="text", box=(0.12, 0.680, 0.60, 0.030), text="レッスン中1回 好調+4"),
            El(kind="button", box=(0.35, 0.84, 0.30, 0.07), text="受け取る", state="primary"),
        ],
        ts=6103.0,
    )
    assert produce.classify_produce_screen(real_card_pick) == "card_pick"

    # Real `event_choice` with `早送り` and choice buttons must remain `event_choice`.
    real_event = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="授業"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="300 審査基準"),
            El(kind="text", box=(0.446, 0.051, 0.154, 0.028), text="36/36"),
            El(kind="button", box=(0.82, 0.03, 0.14, 0.05), text="早送り"),
            El(kind="button", box=(0.10, 0.56, 0.80, 0.07), text="眠気を受け入れてVo+30"),
            El(kind="button", box=(0.10, 0.66, 0.80, 0.07), text="体力-6でDa+40"),
        ],
        ts=6104.0,
    )
    assert produce.classify_produce_screen(real_event) == "event_choice"

    # Real `lesson_or_exam` with battle HUD must remain `lesson_or_exam`.
    real_battle = View(
        [
            El(kind="text", box=(0.05, 0.03, 0.30, 0.05), text="残り8ターン"),
            El(kind="text", box=(0.35, 0.03, 0.30, 0.05), text="CLEARまで 240"),
            El(kind="text", box=(0.446, 0.051, 0.154, 0.028), text="36/36"),
            El(kind="text", box=(0.40, 0.621, 0.24, 0.030), text="魅惑の視線"),
            El(kind="text", box=(0.12, 0.680, 0.60, 0.030), text="レッスン中1回 好調+4"),
            El(kind="button", box=(0.82, 0.60, 0.14, 0.07), text="SKIP"),
        ],
        ts=6105.0,
    )
    assert produce.classify_produce_screen(real_battle) == "lesson_or_exam"


def test_live_change_picker_2step_deck_sync_and_confirm_modal():
    """Regression for live in-produce `チェンジ` (Skill Card Exchange / Change) 2-step picker:
    1. Unselected picker (bottom `チェンジ` dim + `スキルカードが選択されていません`) classifies as
       `change_pick`, syncs all 9 visible deck tiles into `st.deck`, ranks via `rank_deletions`,
       plans a tap on the top-ranked (weakest) card tile, and is allowed by `ProduceGuard`.
    2. If a different card is previewed at the top while bottom `チェンジ` is active, re-taps the
       top-ranked card tile instead of confirming the wrong card.
    3. Selected picker (active bottom `チェンジ` button) plans a tap on bottom `チェンジ`
       and is allowed by `ProduceGuard`.
    4. Follow-up `スキルカードチェンジ確認` / `チェンジ確認` modals classify as `setup_modal`,
       plan a tap on `決定`, and are allowed by `ProduceGuard`.
    """
    st = produce.ProduceState(
        run_id="t-live-change",
        plan="アノマリー",
        week=5,
        stats={"vo": 300, "da": 320, "vi": 280},
        stamina=28,
        max_stamina=36,
        p_points=120,
    )
    st.deck = ["アピールの基本", "ポーズの基本"]

    live_tiles = (
        _el("tile", "眠気", 0.113, 0.541, 0.165, 0.094),
        _el("tile", "ステップの基本", 0.317, 0.311, 0.165, 0.093),
        _el("tile", "思考の基本", 0.113, 0.426, 0.165, 0.094),
        _el("tile", "ステップの基本", 0.522, 0.311, 0.165, 0.093),
        _el("tile", "無自覚チャーム", 0.724, 0.426, 0.167, 0.093),
        _el("tile", "ステージングの基本", 0.113, 0.311, 0.165, 0.093),
        _el("tile", "存在感", 0.522, 0.426, 0.165, 0.094),
        _el("tile", "視線の基本", 0.726, 0.31, 0.165, 0.093),
        _el("tile", "タイミングの基本", 0.317, 0.426, 0.165, 0.094),
    )

    step1_unselected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "スキルカードが選択されていません", 0.233, 0.177, 0.537, 0.021),
        *live_tiles,
        ts=6200.0,
    )
    guard = ProduceGuard()
    rep1 = produce.scout_scene(step1_unselected, st, deals=8, guard=guard)
    assert rep1["screen"] == "change_pick"
    assert len(rep1["parsed"]["candidates"]) == 9
    assert len(st.deck) == 9
    assert "眠気" in st.deck
    assert "アピールの基本" not in st.deck
    picked = rep1["recommendation"]["change"]
    assert picked is not None
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] == picked
    assert rep1["planned_tap"]["point"][1] >= 0.30
    guard.check_tap(
        step1_unselected,
        rep1["planned_tap"]["label"],
        reason=rep1["planned_tap"]["reason"],
    )

    # Wrong (protected) card previewed at top while bottom `チェンジ` is active -> re-taps `picked` tile.
    other_card = "無自覚チャーム"
    step1b_wrong_selected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", other_card, 0.35, 0.14, 0.30, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        *live_tiles,
        ts=6200.5,
    )
    rep1b = produce.scout_scene(step1b_wrong_selected, st, deals=8, guard=guard)
    assert rep1b["screen"] == "change_pick"
    assert rep1b["planned_tap"]["label"] == picked
    assert rep1b["planned_tap"]["point"][1] >= 0.30

    # Step 2: top-ranked card selected + bottom `チェンジ` active -> taps bottom `チェンジ`.
    step2_selected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", picked, 0.35, 0.14, 0.30, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        *live_tiles,
        ts=6201.0,
    )
    rep2 = produce.scout_scene(step2_selected, st, deals=8, guard=guard)
    assert rep2["screen"] == "change_pick"
    assert rep2["recommendation"]["action"] == "confirm_change"
    assert rep2["recommendation"]["change"] == picked
    assert rep2["planned_tap"]["label"] == "チェンジ"
    assert rep2["planned_tap"]["point"][1] >= 0.85
    guard.check_tap(
        step2_selected,
        rep2["planned_tap"]["label"],
        reason=rep2["planned_tap"]["reason"],
    )

    # Step 3: follow-up confirmation modal (`スキルカードチェンジ確認` / `チェンジ確認`) -> taps `決定`.
    for title in ("スキルカードチェンジ確認", "チェンジ確認"):
        step3_modal = _view(
            _el("dialog", title, 0.037, 0.350, 0.928, 0.560),
            _el("text", "スキルカードをチェンジしますか？", 0.083, 0.450, 0.780, 0.030),
            _el("button", "キャンセル", 0.130, 0.876, 0.352, 0.060, state="secondary"),
            _el("button", "決定", 0.520, 0.877, 0.354, 0.059, state="primary"),
            ts=6202.0,
        )
        rep3 = produce.scout_scene(step3_modal, st, deals=8, guard=guard)
        assert rep3["screen"] == "setup_modal"
        assert rep3["planned_tap"]["label"] == "決定"
        guard.check_tap(
            step3_modal,
            rep3["planned_tap"]["label"],
            reason=rep3["planned_tap"]["reason"],
        )


def test_change_pick_upgraded_preview_confirms_without_looping():
    """Upgraded card preview (`無自覚チャーム+`) matching base tile (`無自覚チャーム`)
    must immediately confirm bottom `チェンジ` instead of re-tapping the tile."""
    st = produce.ProduceState(
        run_id="t-change-plus-confirm",
        plan="センス",
        week=2,
        stats={"vo": 100, "da": 120, "vi": 140},
        stamina=36,
        max_stamina=36,
        p_points=80,
    )
    # Single selectable tile (`無自覚チャーム`) + unselectable `眠気` so `無自覚チャーム` is ranked #1,
    # while top preview shows the upgraded `無自覚チャーム+`.
    view_selected_plus = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", "無自覚チャーム+", 0.27, 0.09, 0.32, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        _el("tile", "無自覚チャーム", 0.113, 0.541, 0.165, 0.094),
        _el("tile", "眠気", 0.317, 0.541, 0.165, 0.094),
        ts=6300.0,
    )
    rep = produce.scout_scene(view_selected_plus, st, deals=8, guard=ProduceGuard())
    assert rep["screen"] == "change_pick"
    assert rep["recommendation"]["action"] == "confirm_change"
    assert rep["recommendation"]["change"] == "無自覚チャーム+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "チェンジ"
    assert rep["planned_tap"]["point"][1] >= 0.85


def test_week2_change_pick_protects_unique_ssr_and_skips_dimmed_trouble():
    """Week 2 センス `チェンジ` with `無自覚チャーム`, Basic cards, and dimmed `眠気` tiles:
    picks a Basic card, NEVER `無自覚チャーム` (unique SSR signature), and NEVER `眠気` (dimmed)."""
    st = produce.ProduceState(
        run_id="t-w2-change-agitato",
        plan="センス",
        week=2,
        stats={"vo": 100, "da": 120, "vi": 140},
        stamina=36,
        max_stamina=36,
        p_points=80,
    )
    w2_tiles = (
        _el("tile", "ステージングの基本", 0.113, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.317, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.522, 0.311, 0.165, 0.093),
        _el("tile", "視線の基本", 0.113, 0.426, 0.165, 0.094),
        _el("tile", "思考の基本", 0.317, 0.426, 0.165, 0.094),
        _el("tile", "無自覚チャーム", 0.113, 0.541, 0.165, 0.094),
        _el("tile", "眠気", 0.317, 0.541, 0.165, 0.094),
        _el("tile", "眠気", 0.520, 0.541, 0.165, 0.094),
    )

    # Unselected state: must pick a Basic card (not 無自覚チャーム, not dimmed 眠気).
    unselected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "スキルカードが選択されていません", 0.233, 0.177, 0.537, 0.021),
        *w2_tiles,
        ts=6310.0,
    )
    rep1 = produce.scout_scene(unselected, st, deals=16, guard=ProduceGuard())
    assert rep1["screen"] == "change_pick"
    assert "眠気" in st.deck
    picked = rep1["recommendation"]["change"]
    assert picked is not None
    assert picked != "無自覚チャーム"
    assert picked != "眠気"
    assert "の基本" in picked
    assert rep1["planned_tap"]["label"] == picked

    # If `無自覚チャーム+` was mistakenly selected, switch to the Basic card instead of confirming.
    wrong_selected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", "無自覚チャーム+", 0.27, 0.09, 0.32, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        *w2_tiles,
        ts=6311.0,
    )
    rep2 = produce.scout_scene(wrong_selected, st, deals=16, guard=ProduceGuard())
    assert rep2["screen"] == "change_pick"
    assert rep2["planned_tap"]["label"] == picked
    assert rep2["planned_tap"]["point"][1] < 0.85


def test_change_pick_glow_misread_tile_confirms_without_looping(monkeypatch):
    """Regression for Run #3 Week 6 steps 100-104:
    1. Step 1 taps `タイミングの基本` at `(0.8065, 0.4723)`.
    2. Step 2 has `selected_name="タイミングの基本"`, `confirm_enabled=True`, bottom `チェンジ`
       primary, and the highlighted tile at `(0.8075, 0.4713)` misread as `ポーズの基本`.
       Must immediately confirm `チェンジ` (NOT re-tap `(0.8075, 0.4713)`) and clear
       transient `last_change_pick_*` state.
    3. Same-tile guard: even if top preview OCR reads a different non-protected card while
       `rank_deletions` points back to the exact tile we just tapped (`(0.8075, 0.4713)`),
       confirms `チェンジ` instead of re-tapping the same tile.
    """
    st = produce.ProduceState(
        run_id="t-w6-glow-misread",
        plan="アノマリー",
        week=6,
        stats={"vo": 300, "da": 320, "vi": 280},
        stamina=28,
        max_stamina=36,
        p_points=120,
    )
    base_tiles = (
        _el("tile", "ステージングの基本", 0.113, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.317, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.522, 0.311, 0.165, 0.093),
        _el("tile", "視線の基本", 0.726, 0.310, 0.165, 0.093),
        _el("tile", "思考の基本", 0.113, 0.426, 0.165, 0.094),
        _el("tile", "存在感", 0.317, 0.426, 0.165, 0.094),
        _el("tile", "無自覚チャーム", 0.522, 0.426, 0.165, 0.094),
    )
    step1_tiles = (*base_tiles, _el("tile", "タイミングの基本", 0.724, 0.4253, 0.165, 0.094))
    step2_tiles_misread = (*base_tiles, _el("tile", "ポーズの基本", 0.725, 0.4243, 0.165, 0.094))

    step1 = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "スキルカードが選択されていません", 0.233, 0.177, 0.537, 0.021),
        *step1_tiles,
        ts=6320.0,
    )
    guard = ProduceGuard()
    with monkeypatch.context() as mp:
        mp.setattr(
            produce.produce_pick,
            "rank_deletions",
            lambda *a, **kw: [
                produce.produce_pick.PickEval("タイミングの基本", 4200.0, 120.0, 0.60, 100.0),
                produce.produce_pick.PickEval("視線の基本", 4120.0, 40.0, 0.52, 100.0),
            ],
        )
        rep1 = produce.scout_scene(step1, st, deals=8, guard=guard)
    assert rep1["screen"] == "change_pick"
    assert rep1["recommendation"]["change"] == "タイミングの基本"
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] == "タイミングの基本"
    assert abs(rep1["planned_tap"]["point"][0] - 0.8065) < 0.005
    assert abs(rep1["planned_tap"]["point"][1] - 0.4723) < 0.005
    assert st.last_change_pick_base == "タイミングの基本"
    assert st.last_change_pick_point is not None

    # Step 2: selected preview matches our Step-1 pick, while the glowing tile is misread as ポーズの基本.
    # Confirm immediately without even re-running `rank_deletions`.
    def _fail_rank(*args, **kwargs):
        raise AssertionError("rank_deletions should not be re-run when sel_base == last_change_pick_base")

    with monkeypatch.context() as mp:
        mp.setattr(produce.produce_pick, "rank_deletions", _fail_rank)
        step2 = _view(
            _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
            _el("text", "タイミングの基本", 0.35, 0.14, 0.30, 0.03),
            _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
            *step2_tiles_misread,
            ts=6321.0,
        )
        rep2 = produce.scout_scene(step2, st, deals=8, guard=guard)
    assert rep2["screen"] == "change_pick"
    assert rep2["recommendation"]["action"] == "confirm_change"
    assert rep2["recommendation"]["change"] == "タイミングの基本"
    assert rep2["planned_tap"] is not None
    assert rep2["planned_tap"]["label"] == "チェンジ"
    assert rep2["planned_tap"]["point"][1] >= 0.85
    assert st.last_change_pick_base is None
    assert st.last_change_pick_point is None

    # Same-tile guard: even if selected preview was misread to a different non-protected card
    # (`視線の基本`, meaningfully worse than `ポーズの基本`), if `ranked[0]` resolves to the exact
    # tile coordinate we just tapped (`(0.8075, 0.4713)`), confirm instead of looping.
    st.last_change_pick_base = "タイミングの基本"
    st.last_change_pick_point = (0.8065, 0.4723)
    with monkeypatch.context() as mp:
        mp.setattr(
            produce.produce_pick,
            "rank_deletions",
            lambda *a, **kw: [
                produce.produce_pick.PickEval("ポーズの基本", 4200.0, 120.0, 0.60, 100.0),
                produce.produce_pick.PickEval("視線の基本", 3800.0, -280.0, 0.30, 100.0),
            ],
        )
        step2_same_tile = _view(
            _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
            _el("text", "視線の基本", 0.35, 0.14, 0.30, 0.03),
            _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
            *step2_tiles_misread,
            ts=6322.0,
        )
        rep_same = produce.scout_scene(step2_same_tile, st, deals=8, guard=guard)
    assert rep_same["screen"] == "change_pick"
    assert rep_same["recommendation"]["action"] == "confirm_change"
    assert rep_same["planned_tap"]["label"] == "チェンジ"
    assert rep_same["planned_tap"]["point"][1] >= 0.85
    assert st.last_change_pick_base is None
    assert st.last_change_pick_point is None


def test_change_pick_fresh_state_includes_missing_selected_and_confirms(monkeypatch):
    """Fresh/restarted `ProduceState` (`last_change_pick_base=None`) with
    `selected_name="タイミングの基本"` missing from `cand_names` (due to glow-misread tile):
    `タイミングの基本` is injected into `rank_deletions` (and eval deck), and when it is
    top-ranked or within Monte Carlo noise of `ranked[0]`, confirms `チェンジ`."""
    st = produce.ProduceState(
        run_id="t-w6-fresh-selected",
        plan="アノマリー",
        week=6,
        stats={"vo": 300, "da": 320, "vi": 280},
        stamina=28,
        max_stamina=36,
        p_points=120,
    )
    assert st.last_change_pick_base is None
    assert st.last_change_pick_point is None

    # Grid lacks `タイミングの基本` (the selected tile was misread as `ポーズの基本`).
    misread_tiles = (
        _el("tile", "ステージングの基本", 0.113, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.317, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.522, 0.311, 0.165, 0.093),
        _el("tile", "視線の基本", 0.726, 0.310, 0.165, 0.093),
        _el("tile", "思考の基本", 0.113, 0.426, 0.165, 0.094),
        _el("tile", "存在感", 0.317, 0.426, 0.165, 0.094),
        _el("tile", "無自覚チャーム", 0.522, 0.426, 0.165, 0.094),
        _el("tile", "ポーズの基本", 0.725, 0.4243, 0.165, 0.094),
    )
    seen_removable: list[list[str]] = []
    real_rank = produce.produce_pick.rank_deletions

    def _spy_rank(cfg, removable=None, **kwargs):
        seen_removable.append(list(removable or ()))
        return real_rank(cfg, removable, **kwargs)

    monkeypatch.setattr(produce.produce_pick, "rank_deletions", _spy_rank)

    view_selected = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", "タイミングの基本", 0.35, 0.14, 0.30, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        *misread_tiles,
        ts=6330.0,
    )
    rep = produce.scout_scene(view_selected, st, deals=8, guard=ProduceGuard())
    assert rep["screen"] == "change_pick"
    assert seen_removable and "タイミングの基本" in seen_removable[0]
    assert rep["recommendation"]["action"] == "confirm_change"
    assert rep["recommendation"]["change"] == "タイミングの基本"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "チェンジ"
    assert rep["planned_tap"]["point"][1] >= 0.85


def test_change_pick_preselected_protected_card_redirects_to_basic():
    """Protection check preserved: when the game pre-selects a strong/protected card
    (`無自覚チャーム+`) on a fresh state while basic cards (`ポーズの基本` / `視線の基本`)
    are available, `wrong_selected` redirects to a weak basic card instead of confirming
    `無自覚チャーム+` — and leaving `change_pick` clears `last_change_pick_*`."""
    st = produce.ProduceState(
        run_id="t-preselected-protected",
        plan="センス",
        week=6,
        stats={"vo": 300, "da": 320, "vi": 280},
        stamina=30,
        max_stamina=36,
        p_points=100,
    )
    tiles = (
        _el("tile", "ポーズの基本", 0.113, 0.311, 0.165, 0.093),
        _el("tile", "視線の基本", 0.317, 0.311, 0.165, 0.093),
        _el("tile", "思考の基本", 0.522, 0.311, 0.165, 0.093),
        _el("tile", "ステップの基本", 0.726, 0.310, 0.165, 0.093),
        _el("tile", "ステージングの基本", 0.113, 0.426, 0.165, 0.094),
        _el("tile", "無自覚チャーム", 0.317, 0.426, 0.165, 0.094),
    )
    preselected_ssr = _view(
        _el("button", "チェンジ", 0.0, 0.022, 0.396, 0.044, state="secondary"),
        _el("text", "無自覚チャーム+", 0.27, 0.09, 0.32, 0.03),
        _el("button", "チェンジ", 0.324, 0.876, 0.354, 0.062, state="primary"),
        *tiles,
        ts=6340.0,
    )
    rep = produce.scout_scene(preselected_ssr, st, deals=8, guard=ProduceGuard())
    assert rep["screen"] == "change_pick"
    assert rep["recommendation"].get("action") != "confirm_change"
    picked = rep["recommendation"]["change"]
    assert picked is not None
    assert picked != "無自覚チャーム"
    assert "の基本" in picked
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == picked
    assert rep["planned_tap"]["point"][1] < 0.85
    assert st.last_change_pick_base == picked
    assert st.last_change_pick_point is not None

    # Leaving `change_pick` (e.g. confirm modal) clears transient `last_change_pick_*`.
    modal = _view(
        _el("dialog", "チェンジ確認", 0.037, 0.350, 0.928, 0.560),
        _el("text", "スキルカードをチェンジしますか？", 0.083, 0.450, 0.780, 0.030),
        _el("button", "キャンセル", 0.130, 0.876, 0.352, 0.060, state="secondary"),
        _el("button", "決定", 0.520, 0.877, 0.354, 0.059, state="primary"),
        ts=6341.0,
    )
    rep_modal = produce.scout_scene(modal, st, deals=8, guard=ProduceGuard())
    assert rep_modal["screen"] == "setup_modal"
    assert st.last_change_pick_base is None
    assert st.last_change_pick_point is None


def test_week5_katsudo_shikyu_gift_box_taps_center_banner_not_header():
    """Regression for live Week 5 `活動支給` gift screen with `Pドリンク獲得` banner."""
    guard = ProduceGuard()
    live_view = _view(
        _el("button", "300 審查基準", 0.735, 0.019, 0.224, 0.108, state="secondary"),
        _el("text", "活動支給", 0.094, 0.028, 0.12, 0.021),
        _el("text", "35/36", 0.452, 0.04, 0.161, 0.031),
        _el("text", "590", 0.509, 0.071, 0.102, 0.034),
        _el("text", "Pドリンク獲得", 0.306, 0.553, 0.382, 0.042),
        _el("tile", "ミックススムージー", 0.181, 0.929, 0.067, 0.044),
        ts=6400.0,
    )
    rep = produce.scout_scene(live_view, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["planned_tap"] is not None
    pt = rep["planned_tap"]["point"]
    assert pt[1] >= 0.15
    assert pt == pytest.approx([0.497, 0.574], abs=1e-4)
    assert rep["planned_tap"]["label"] == "Pドリンク獲得"

    el = produce._el_for_planned_tap(live_view, rep["planned_tap"])
    assert el.centre[1] >= 0.15
    assert el.centre == pytest.approx((0.497, 0.574), abs=1e-4)

    audit = guard.check_tap(live_view, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"

    # Without a body banner, fallback still targets the main body and `_el_for_planned_tap`
    # must NOT snap back to the top-left `活動支給` header (`cy < 0.15`).
    no_banner_view = _view(
        _el("button", "300 審查基準", 0.735, 0.019, 0.224, 0.108, state="secondary"),
        _el("text", "活動支給", 0.094, 0.028, 0.12, 0.021),
        _el("text", "35/36", 0.452, 0.04, 0.161, 0.031),
        _el("text", "590", 0.509, 0.071, 0.102, 0.034),
        ts=6401.0,
    )
    rep_fb = produce.scout_scene(no_banner_view, guard=guard)
    assert rep_fb["screen"] == "popup_reward"
    assert rep_fb["planned_tap"] is None


def test_live_tokubetsu_shido_exit_confirm_needs_prior_decision():
    """A fresh controller cannot accept an unexplained training exit or ignore a remaining-card warning."""
    live_view = _view(
        _el("button", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049, state="dim"),
        _el("button", "メキャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        _el("button", "終了する", 0.52, 0.878, 0.354, 0.058, state="primary"),
        _el("text", "670", 0.518, 0.086, 0.08, 0.022),
        _el("text", "まだカスタマイズ可能なスキルカードがあります", 0.083, 0.784, 0.737, 0.024),
        _el("text", "特別指導を終了してよろしいですか？", 0.08, 0.812, 0.569, 0.024),
        _el("tile", "パンプアップ", 0.511, 0.497, 0.196, 0.109),
        _el("tile", "花萌ゆ季節", 0.293, 0.497, 0.196, 0.108),
        _el("tile", "願いのカ+", 0.728, 0.497, 0.196, 0.109),
        _el("tile", "存在感", 0.078, 0.497, 0.194, 0.109),
        _el("tile", "楽観的", 0.078, 0.619, 0.196, 0.091),
        _el("tile", "無自覚チャーム", 0.294, 0.62, 0.194, 0.088),
        _el("tile", "思考の基本", 0.726, 0.619, 0.196, 0.091),
        ts=6500.0,
    )
    guard = ProduceGuard()
    rep = produce.scout_scene(live_view, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["parsed"]["is_exit_confirm"] is True
    assert rep["planned_tap"] is None
    st = produce.ProduceState(run_id="training", p_points=670, tokubetsu_pending_confirm=("exit", 6499., 670))
    assert produce.scout_scene(live_view, st)["planned_tap"] is None

    # `_find_consult_exit` must never match a dimmed `…終了確認` modal header as an exit button.
    header_only = _view(
        _el("button", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049, state="dim"),
        _el("button", "相談終了確認", 0.037, 0.588, 0.767, 0.049, state="dim"),
    )
    assert produce._find_consult_exit(header_only) is None

    # A verified exit without a contradictory warning can use the real control.
    dialog_view = _view(
        _el("dialog", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049),
        _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
        _el("button", "終了する", 0.52, 0.878, 0.354, 0.058, state="primary"),
        _el("text", "特別指導を終了してよろしいですか？", 0.08, 0.812, 0.569, 0.024),
    )
    st.tokubetsu_pending_confirm = ("exit", dialog_view.ts-1, 670)
    rep_dialog = produce.scout_scene(dialog_view, st, guard=guard)
    assert rep_dialog["planned_tap"] is not None
    assert rep_dialog["planned_tap"]["label"] == "終了する"
    assert rep_dialog["planned_tap"]["point"] == pytest.approx([0.697, 0.907], abs=1e-4)


def test_bare_home_missing_produce_btn_and_oshigoto_subscreen_never_popup_reward():
    """Live regression: bare Home when `プロデュース中` is missed by OCR must classify as `lobby`
    (never `popup_reward` via `親愛度`, never tapping `完了` on `お仕事`), and the `お仕事` sub-screen
    must classify as `unknown` (never `popup_reward`)."""
    guard = ProduceGuard()
    bare_home_missing_produce = _view(
        _el("button", "B 100/100", 0.415, 0.023, 0.269, 0.029),
        _el("icon", "親爱度", 0.048, 0.327, 0.096, 0.075),
        _el("icon", "プレゼント", 0.832, 0.327, 0.143, 0.075),
        _el("icon", "ミッション", 0.837, 0.418, 0.133, 0.076),
        _el("button", "完了", 0.048, 0.542, 0.098, 0.019),
        _el("text", "活動費", 0.044, 0.469, 0.098, 0.025),
        _el("text", "お仕事", 0.046, 0.560, 0.104, 0.025),
        _el("text", "アイドル", 0.248, 0.900, 0.124, 0.040),
        _el("text", "コンテスト", 0.615, 0.898, 0.150, 0.043),
        ts=6600.0,
    )
    rep = produce.scout_scene(bare_home_missing_produce, guard=guard)
    assert rep["screen"] == "lobby"
    assert rep["planned_tap"] is None  # Must NOT tap `完了` (`お仕事`)!

    # `お仕事` sub-screen (top-left header y < 0.10 + `home`/`back` bottom nav) -> `unknown`, no tap.
    oshigoto_subscreen = _view(
        _el("text", "お仕事", 0.050, 0.025, 0.180, 0.035),
        _el("text", "親愛度", 0.120, 0.380, 0.160, 0.030),
        _el("button", "完了", 0.650, 0.520, 0.220, 0.050),
        _el("icon", "home", 0.082, 0.925, 0.078, 0.046),
        _el("icon", "back", 0.374, 0.925, 0.082, 0.046),
        ts=6601.0,
    )
    rep_work = produce.scout_scene(oshigoto_subscreen, guard=guard)
    assert rep_work["screen"] == "unknown"
    assert rep_work["planned_tap"] is None

    # Genuine post-produce `親愛度` banner still classifies as `popup_reward`.
    affection_banner = _view(
        _el("text", "親愛度 Lv.8 → Lv.9", 0.20, 0.42, 0.60, 0.05),
        _el("button", "次へ", 0.35, 0.86, 0.30, 0.06),
        ts=6602.0,
    )
    rep_aff = produce.scout_scene(affection_banner, guard=guard)
    assert rep_aff["screen"] == "popup_reward"
    assert rep_aff["planned_tap"] is not None
    assert rep_aff["planned_tap"]["label"] == "次へ"


def test_week15_live_nemuke_card_popup_and_ocr_icon_prefix_variant():
    """Exact live Week 15 `眠気` reveal overlay (with `日本の授業って` subtitle and split
    `レッスン中1回` / `眠気` buttons) AND the `因眠気` OCR icon-prefix variant must
    classify as `popup_reward` (`card_popup`), record `acquired_card == "眠気"`, plan
    a `ProduceGuard`-approved tap at a visible reward line, and never steal real
    `event_choice` screens.
    """
    live_w15 = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="授業", state="secondary"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="950 審查基準", state="secondary"),
            El(kind="button", box=(0.37, 0.606, 0.261, 0.027), text="眠気", state="dim"),
            El(kind="button", box=(0.102, 0.658, 0.294, 0.092), text="レッスン中1回", state="secondary"),
            El(kind="button", box=(0.396, 0.658, 0.504, 0.092), text="眠気", state="secondary"),
            El(kind="text", box=(0.45, 0.05, 0.152, 0.029), text="36/36"),
            El(kind="text", box=(0.511, 0.083, 0.102, 0.03), text="400"),
            El(kind="text", box=(0.104, 0.762, 0.267, 0.028), text="日本の授業って"),
            El(kind="text", box=(0.1, 0.786, 0.631, 0.04), text="こういうのも聞かれるんだなあ……。"),
            El(kind="tile", box=(0.367, 0.438, 0.27, 0.171), text=""),
        ],
        ts=6700.0,
    )
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="w15-nemuke-live")
    rep = produce.scout_scene(live_w15, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert "card_popup" in rep["screen_info"]["cues"]
    assert rep["parsed"]["acquired_card"] == "眠気"
    assert rep["recommendation"]["acquired_card"] == "眠気"
    assert st.deck[-1] == "眠気"
    assert rep["planned_tap"] is not None
    assert produce._anchored_tap(live_w15, rep["planned_tap"])
    assert (
        guard.check_tap(live_w15, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"]
        == "allow"
    )

    # Alternate frame where RapidOCR reads the small trouble icon before `眠気` as `因眠気`.
    live_w15_prefix = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="授業", state="secondary"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="950 審查基準", state="secondary"),
            El(kind="button", box=(0.102, 0.658, 0.294, 0.092), text="レッスン中1回", state="secondary"),
            El(kind="button", box=(0.396, 0.658, 0.504, 0.092), text="因眠気", state="secondary"),
            El(kind="text", box=(0.45, 0.05, 0.152, 0.029), text="36/36"),
            El(kind="text", box=(0.511, 0.083, 0.102, 0.03), text="400"),
            El(kind="text", box=(0.104, 0.762, 0.267, 0.028), text="日本の授業って"),
            El(kind="text", box=(0.1, 0.786, 0.631, 0.04), text="こういうのも聞かれるんだなあ……。"),
            El(kind="tile", box=(0.367, 0.438, 0.27, 0.171), text=""),
        ],
        ts=6701.0,
    )
    st_prefix = produce.ProduceState(run_id="w15-nemuke-ocr-prefix")
    rep_prefix = produce.scout_scene(live_w15_prefix, st_prefix, guard=ProduceGuard())
    assert rep_prefix["screen"] == "popup_reward"
    assert "card_popup" in rep_prefix["screen_info"]["cues"]
    assert rep_prefix["parsed"]["acquired_card"] == "眠気"
    assert rep_prefix["recommendation"]["acquired_card"] == "眠気"
    assert st_prefix.deck[-1] == "眠気"
    assert rep_prefix["planned_tap"] is not None
    assert produce._anchored_tap(live_w15_prefix, rep_prefix["planned_tap"])
    assert (
        guard.check_tap(
            live_w15_prefix,
            rep_prefix["planned_tap"]["label"],
            rep_prefix["planned_tap"]["reason"],
        )["decision"]
        == "allow"
    )

    # Real `event_choice` screens must never be stolen by `card_popup`.
    real_event = View(
        [
            El(kind="button", box=(0.044, 0.029, 0.222, 0.092), text="授業", state="secondary"),
            El(kind="button", box=(0.735, 0.029, 0.222, 0.092), text="950 審查基準", state="secondary"),
            El(kind="text", box=(0.45, 0.05, 0.152, 0.029), text="36/36"),
            El(kind="button", box=(0.10, 0.50, 0.80, 0.06), text="楽しい戦国時代を", state="secondary"),
            El(kind="button", box=(0.10, 0.59, 0.80, 0.06), text="携帯電話投げ", state="secondary"),
            El(kind="button", box=(0.10, 0.68, 0.80, 0.06), text="水分補給もお忘れなく", state="secondary"),
        ],
        ts=6702.0,
    )
    assert produce.classify_produce_screen(real_event) == "event_choice"


def test_week2_live_nemuke_merged_banner_card_popup_plans_tap_without_double_add():
    """Regression (`20261223-110125` Run #7 Week 2 `授業` step 64): when the trouble-card
    `眠気` reveal emits `button '眠気' state=dim` plus a single merged secondary banner
    `button '眠気 レッスン中1回' state=secondary` (with no `primary` button), `dismiss_popup`
    must anchor onto the detected banner button, pass `ProduceGuard`, and add `眠気` once
    without double-adding on a subsequent frame of the same popup.
    """
    live_w2 = View(
        [
            El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="授業 三", state="secondary"),
            El(kind="button", box=(0.7333, 0.0292, 0.2222, 0.0917), text="審查基准 300", state="secondary"),
            El(kind="button", box=(0.3685, 0.6062, 0.263, 0.0271), text="眠気", state="dim"),
            El(kind="button", box=(0.1, 0.6573, 0.7981, 0.0917), text="眠気 レッスン中1回", state="secondary"),
            El(kind="text", box=(0.4481, 0.051, 0.1519, 0.0281), text="40/45"),
            El(kind="text", box=(0.5111, 0.0833, 0.1, 0.0302), text="100"),
            El(kind="text", box=(0.1074, 0.7625, 0.5611, 0.0271), text="そんな現場に当たらないのが一番"),
            El(kind="text", box=(0.1056, 0.7917, 0.5741, 0.0281), text="ですけど、頼りにしてますからね。"),
            El(kind="tile", box=(0.363, 0.4365, 0.2667, 0.1771), text="", tile_class="card"),
        ],
        ts=6710.0,
    )
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="w2-nemuke-merged-banner", week=2, deck=["ステップの基本", "眠気"])
    rep = produce.scout_scene(live_w2, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert "card_popup" in rep["screen_info"]["cues"]
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "cues": ["card_popup"],
        "acquired_card": "眠気",
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "眠気 レッスン中1回"
    assert produce._anchored_tap(live_w2, rep["planned_tap"])
    assert (
        guard.check_tap(live_w2, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"]
        == "allow"
    )
    assert st.deck.count("眠気") == 2

    # A second frame of the same popup must keep planning the tap without double-adding `眠気`.
    live_w2_next = View(list(live_w2.elements), ts=6710.8)
    rep_next = produce.scout_scene(live_w2_next, st, guard=guard)
    assert rep_next["planned_tap"] is not None
    assert rep_next["planned_tap"]["label"] == "眠気 レッスン中1回"
    assert st.deck.count("眠気") == 2

    # OCR 1-char icon prefix on the merged banner (`因眠気 レッスン中1回`).
    live_w2_prefix = View(
        [
            El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="授業 三", state="secondary"),
            El(kind="button", box=(0.7333, 0.0292, 0.2222, 0.0917), text="審查基准 300", state="secondary"),
            El(kind="button", box=(0.3685, 0.6062, 0.263, 0.0271), text="眠気", state="dim"),
            El(kind="button", box=(0.1, 0.6573, 0.7981, 0.0917), text="因眠気 レッスン中1回", state="secondary"),
            El(kind="text", box=(0.4481, 0.051, 0.1519, 0.0281), text="40/45"),
            El(kind="text", box=(0.5111, 0.0833, 0.1, 0.0302), text="100"),
            El(kind="tile", box=(0.363, 0.4365, 0.2667, 0.1771), text="", tile_class="card"),
        ],
        ts=6711.0,
    )
    st_prefix = produce.ProduceState(run_id="w2-nemuke-merged-prefix", week=2, deck=["ステップの基本", "眠気"])
    rep_prefix = produce.scout_scene(live_w2_prefix, st_prefix, guard=ProduceGuard())
    assert rep_prefix["screen"] == "popup_reward"
    assert rep_prefix["planned_tap"] is not None
    assert rep_prefix["planned_tap"]["label"] == "因眠気 レッスン中1回"
    assert produce._anchored_tap(live_w2_prefix, rep_prefix["planned_tap"])
    assert (
        ProduceGuard().check_tap(
            live_w2_prefix,
            rep_prefix["planned_tap"]["label"],
            rep_prefix["planned_tap"]["reason"],
        )["decision"]
        == "allow"
    )
    assert st_prefix.deck.count("眠気") == 2


def test_post_produce_ending_mv_60_empty_frames_waits_and_finishes_cleanly(tmp_path: Path, monkeypatch):
    """During the post-Final-Exam ending live concert MV (`state.post_produce=True`), 60+ empty OCR
    frames must wait cleanly using `UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES` (130) instead of
    timing out at `UNKNOWN_LOADING_MAX_RETRIES` (45), then finish cleanly on `最終プロデュース評価`.
    """
    assert produce.UNKNOWN_LOADING_MAX_RETRIES * produce.UNKNOWN_LOADING_RETRY_SLEEP_S >= 45.0
    assert produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES * produce.UNKNOWN_LOADING_RETRY_SLEEP_S >= 130.0
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    views: list[View] = []
    ts = 2000.0
    # 1. Intermediate post-exam result screen sets `state.post_produce = True` before the ending MV.
    views.append(_view(
        _el("text", "最終試験結果", 0.25, 0.08, 0.50, 0.05),
        _el("text", "1位", 0.42, 0.28, 0.16, 0.06),
        _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
        ts=ts,
    ))
    ts += 1.0
    # 2. 60 empty landscape MV frames (> UNKNOWN_LOADING_MAX_RETRIES=45).
    for _ in range(60):
        views.append(_view(ts=ts))
        ts += 1.0
    # 3. Portrait `最終プロデュース評価` -> terminal `完了`.
    views.append(produce._as_view({
        "ts": ts,
        "elements": [
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "12500"},
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "S"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    }))
    ts += 1.0
    views.append(_view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=ts,
    ))

    run = FakeProduceRun(views, args={"dry_run": "0", "max_steps": "90"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank S, score 12,500" in summary
    assert [lbl for lbl, _, _ in run.taps] == ["TAPで次へ", "TAPで次へ", "完了"]
    assert any(f"(60/{produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES})" in msg for _, msg in run.steps)


def test_run_battle_handoff_rejects_implausible_ocr_clear_and_perfect_scores(monkeypatch):
    """Truncated or implausible OCR `CLEARまで`/`PERFECTまで` values (e.g. `4.0` vs masterdata `60.0`)
    must fall back to `produce_master.lesson_spec` thresholds in `_run_battle_handoff`.
    """
    from gk.agent import road
    from gk.exam import produce_master

    captured: list[dict] = []

    async def fake_play_battle(
        r,
        budget=2.0,
        *,
        drinks=None,
        is_lesson=False,
        clear_score=None,
        perfect_score=None,
        objective=None,
        guard=None,
        drink_coords=None,
        battle_spec=None,
    ):
        captured.append({
            "clear_score": clear_score,
            "perfect_score": perfect_score,
            "battle_spec": battle_spec,
        })
        return "OK"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    st = produce.ProduceState(
        run_id="t-ocr-clamp",
        idol="月村手毬",
        week=4,
        stamina=30,
        max_stamina=40,
        stats={"vo": 800, "da": 500, "vi": 400},
    )
    expected_w4 = produce_master.lesson_spec(4, sp=False)
    assert expected_w4 is not None
    assert expected_w4.clear_score == 60
    assert expected_w4.perfect_score == 120

    # 1. Truncated OCR `CLEARまで 4` -> falls back to 60.0 (and perfect falls back to 120.0).
    hud_truncated = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("button", "CLEARまで 4", 0.393, 0.034, 0.217, 0.126),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    r = FakeProduceRun([hud_truncated])
    asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=hud_truncated))
    assert captured[0]["clear_score"] == 60.0
    assert captured[0]["perfect_score"] == 120.0
    assert captured[0]["battle_spec"]["clear_score"] == 60
    assert captured[0]["battle_spec"]["perfect_score"] == 120

    # 2. Out-of-range high clear (`600`) and low perfect (`9`) -> both fall back to masterdata.
    hud_wild = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("button", "CLEARまで 600", 0.393, 0.034, 0.217, 0.126),
        _el("button", "PERFECTまで 9", 0.393, 0.16, 0.217, 0.08),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=hud_wild))
    assert captured[1]["clear_score"] == 60.0
    assert captured[1]["perfect_score"] == 120.0
    assert captured[1]["battle_spec"]["clear_score"] == 60
    assert captured[1]["battle_spec"]["perfect_score"] == 120

    # 3. Plausible OCR values within [0.5x, 1.5x] of masterdata are preserved.
    hud_plausible = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("button", "CLEARまで 65", 0.393, 0.034, 0.217, 0.126),
        _el("button", "PERFECTまで 125", 0.393, 0.16, 0.217, 0.08),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    asyncio.run(produce._run_battle_handoff(r, st, think=0.5, view=hud_plausible))
    assert captured[2]["clear_score"] == 65.0
    assert captured[2]["perfect_score"] == 125.0


def test_drinks_preserved_without_bottom_bar_and_recorded_on_confirm(tmp_path: Path, monkeypatch):
    """`sync_bottom_bar_drinks` must never clear `state.drinks` on screens without a bottom drink bar
    (`相談` / `特別指導`), and confirming a P-drink in `drink_pick` (`受け取る`) or `consult` (`交換`)
    must record it cleanly into `state.drinks` up to max 3 drinks.
    """
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)
    # This test is about recording drinks, not valuing them: the consult buys the first drink offered.
    from types import SimpleNamespace

    def _first_drink_wins(_cfg, names, **_kw):
        return [SimpleNamespace(candidate=n, delta_vs_base=1.0 - i, mean_score=1.0, win_rate_vs_base=1.0, se=0.0)
                for i, n in enumerate(names)]

    monkeypatch.setattr(produce.produce_pick, "rank_drink_picks", _first_drink_wins)

    # 1. `sync_bottom_bar_drinks` on `相談` and `特別指導` (no bottom drink bar) preserves existing drinks.
    st = produce.ProduceState(
        run_id="t-drinks-keep",
        p_points=250,
        drinks=["ブーストエキス", "センブリソーダ"],
    )
    consult_no_bar = _view(
        _el("text", "相談", 0.05, 0.04),
        _el("text", "所持Pポイント 250", 0.60, 0.04),
        _el("button", "スキルカード強化", 0.10, 0.60),
        _el("button", "相談を終了", 0.60, 0.88),
    )
    special_guidance_no_bar = _view(
        _el("text", "特別指導", 0.05, 0.04),
        _el("text", "所持Pポイント 250", 0.60, 0.04),
        _el("button", "スキルカード強化", 0.10, 0.60),
        _el("button", "特別指導を終了", 0.60, 0.88),
    )
    assert produce.sync_bottom_bar_drinks(st, consult_no_bar) == ["ブーストエキス", "センブリソーダ"]
    assert st.drinks == ["ブーストエキス", "センブリソーダ"]
    assert produce.sync_bottom_bar_drinks(st, special_guidance_no_bar) == ["ブーストエキス", "センブリソーダ"]
    assert st.drinks == ["ブーストエキス", "センブリソーダ"]

    # 2. `drink_pick` (`受け取る`) records the confirmed drink cleanly into `state.drinks`.
    drink_confirm_view = _view(
        _el("text", "受け取るPドリンクを選択してください", 0.15, 0.12, 0.70, 0.04),
        _el("text", "センブリソーダ", 0.20, 0.42, 0.40, 0.04),
        _el("button", "受け取る", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ts=100.0,
    )
    # 3. `consult` 3-step drink purchase (`select` -> `交換する` -> `交換確認` `交換`) records drink cleanly.
    consult_select_view = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 300", 0.55, 0.04, 0.40, 0.04),
        _el("tile", "ブーストエキス", 0.089, 0.56, 0.178, 0.10),
        _el("text", "50", 0.14, 0.67, 0.08, 0.02),
        _el("button", "交換する", 0.335, 0.819, 0.332, 0.058, state="dim"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
        ts=101.0,
    )
    consult_tap_exchange_view = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 300", 0.55, 0.04, 0.40, 0.04),
        _el("text", "ブーストエキス", 0.285, 0.137, 0.25, 0.028),
        _el("tile", "ブーストエキス", 0.089, 0.56, 0.178, 0.10),
        _el("text", "50", 0.14, 0.67, 0.08, 0.02),
        _el("button", "交換する", 0.335, 0.819, 0.332, 0.058, state="primary"),
        _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
        ts=102.0,
    )
    consult_confirm_modal = _view(
        _el("dialog", "交換確認", 0.037, 0.469, 0.926, 0.438),
        _el("button", "交換確認", 0.037, 0.469, 0.767, 0.049, state="dim"),
        _el("text", "Pポイントを使用して交換しますか？", 0.067, 0.544, 0.561, 0.025),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "交換", 0.518, 0.877, 0.356, 0.058, state="primary"),
        ts=103.0,
    )
    # 4. Third drink via `drink_pick`, then a fourth `drink_pick` confirmation must respect max 3 cap.
    drink_confirm_3 = _view(
        _el("text", "受け取るPドリンクを選択してください", 0.15, 0.12, 0.70, 0.04),
        _el("text", "初星水", 0.20, 0.42, 0.40, 0.04),
        _el("button", "受け取る", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ts=104.0,
    )
    drink_confirm_4_cap = _view(
        _el("text", "受け取るPドリンクを選択してください", 0.15, 0.12, 0.70, 0.04),
        _el("text", "烏龍茶", 0.20, 0.42, 0.40, 0.04),
        _el("button", "受け取る", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ts=105.0,
    )

    run = FakeProduceRun(
        [
            drink_confirm_view,
            consult_select_view,
            consult_tap_exchange_view,
            consult_confirm_modal,
            drink_confirm_3,
            drink_confirm_4_cap,
        ],
        args={"dry_run": "0", "max_steps": "6"},
        data_dir=tmp_path,
    )
    asyncio.run(produce.produce_play(run))
    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text())
    assert [lbl for lbl, _, _ in run.taps] == ["受け取る", "ブーストエキス", "交換する", "交換", "受け取る", "受け取る"]
    assert saved["drinks"] == ["センブリソーダ", "ブーストエキス", "初星水"]
    assert len(saved["drinks"]) == produce.produce_pick.DEFAULT_MAX_DRINK_SLOTS


    # At capacity, 相談 cannot purchase drinks (所持数上限のため交換できません), so the shop skips
    # buy_drink and exits without spending points; a reward drink_pick at capacity still records
    # pending_drink_replace while leaving held drinks unchanged until overflow resolves.
    from dataclasses import replace
    held = ["センブリソーダ", "初星水", "烏龍茶"]
    resulting = [held[0], "ブーストエキス", held[2]]
    choice = produce.produce_pick.DrinkPickEval(resulting[1], 2, 1, 1, 0, 1, held[1], tuple(resulting))
    monkeypatch.setattr(produce.produce_pick, "rank_drink_picks", lambda *_a, **_kw: [choice])
    drink_pick_overflow_select = _view(
        _el("text", "受け取るPドリンクを選択してください", 0.15, 0.12, 0.70, 0.04),
        El("tile", (0.20, 0.56, 0.18, 0.10), "ブーストエキス", "", False, "drink"),
        _el("button", "受け取る", 0.35, 0.86, 0.30, 0.06, state="dim"),
        ts=204.0,
    )
    drink_pick_overflow_confirm = _view(
        _el("text", "受け取るPドリンクを選択してください", 0.15, 0.12, 0.70, 0.04),
        _el("text", "ブーストエキス", 0.20, 0.42, 0.40, 0.04),
        _el("button", "受け取る", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ts=205.0,
    )
    views = [drink_confirm_view, drink_confirm_3, drink_confirm_4_cap, consult_select_view,
             drink_pick_overflow_select, drink_pick_overflow_confirm]
    full = FakeProduceRun([replace(v, ts=200+i) for i, v in enumerate(views)],
                          args={"dry_run": "0", "max_steps": "6"}, data_dir=tmp_path / "full")
    asyncio.run(produce.produce_play(full))
    saved = json.loads(next((tmp_path / "full/produce/runs").glob("*.json")).read_text())
    assert [row[0] for row in full.taps][-3:] == ["終了", "ブーストエキス", "受け取る"]
    assert saved["p_points"] == 300
    assert saved["drinks"] == held
    assert saved["pending_drink_replace"] == dict(pick=resulting[1], replace_slot=1, replaced=held[1],
                                                  resulting_drinks=resulting)


def test_run_battle_handoff_fills_master_targets_when_ocr_misses_or_sees_stamina(monkeypatch):
    """Run #3 Week 4 (`31/36`) and Week 7 (`36/36`) regression:
    when OCR misses clear/perfect targets next to `クリア` (leaving stamina `31/36` / `36/36`),
    Rust `parse_battle_hud` returns `None` instead of stamina, and `_run_battle_handoff` fills
    real targets from `produce_master.lesson_spec` for known lesson weeks (4/7/12/14/16) without
    fabricating a tier for stale/non-lesson weeks (e.g. `week=1`).
    """
    from gk.agent import road
    from gk.exam import produce_master

    captured: list[dict] = []

    async def fake_play_battle(
        r,
        budget=2.0,
        *,
        drinks=None,
        is_lesson=False,
        clear_score=None,
        perfect_score=None,
        objective=None,
        guard=None,
        drink_coords=None,
        battle_spec=None,
    ):
        captured.append({
            "is_lesson": is_lesson,
            "clear_score": clear_score,
            "perfect_score": perfect_score,
            "battle_spec": battle_spec,
        })
        return "OK"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    # 1. Week 4 normal lesson with `クリア` + stamina `31/36` (no clear/perfect targets).
    hud_w4 = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("text", "クリア", 0.39, 0.03, 0.14, 0.04),
        _el("text", "31/36", 0.55, 0.03, 0.14, 0.04),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    info_w4 = produce.inspect_produce_screen(hud_w4)
    assert info_w4.lesson_clear_target is None
    assert info_w4.lesson_perfect_target is None

    st_w4 = produce.ProduceState(
        run_id="t-w4-stamina",
        idol="月村手毬",
        week=4,
        stamina=31,
        max_stamina=36,
        stats={"vo": 500, "da": 400, "vi": 300},
    )
    w4_spec = produce_master.lesson_spec(4, sp=False)
    assert w4_spec is not None
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([hud_w4]), st_w4, think=0.5, view=hud_w4))
    assert captured[0]["is_lesson"] is True
    assert captured[0]["clear_score"] == float(w4_spec.clear_score)
    assert captured[0]["perfect_score"] == float(w4_spec.perfect_score)
    assert captured[0]["battle_spec"]["clear_score"] == w4_spec.clear_score
    assert captured[0]["battle_spec"]["perfect_score"] == w4_spec.perfect_score

    # 2. Week 7 normal lesson with `クリア` + stamina `36/36` -> fills Tier 2 targets from produce_master.
    hud_w7 = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("text", "クリア", 0.39, 0.03, 0.14, 0.04),
        _el("text", "36/36", 0.55, 0.03, 0.14, 0.04),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    st_w7 = produce.ProduceState(
        run_id="t-w7-stamina",
        idol="月村手毬",
        week=7,
        stamina=36,
        max_stamina=36,
        stats={"vo": 700, "da": 500, "vi": 400},
    )
    w7_spec = produce_master.lesson_spec(7, sp=False)
    assert w7_spec is not None
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([hud_w7]), st_w7, think=0.5, view=hud_w7))
    assert captured[1]["clear_score"] == float(w7_spec.clear_score)
    assert captured[1]["perfect_score"] == float(w7_spec.perfect_score)
    assert captured[1]["battle_spec"]["clear_score"] == w7_spec.clear_score
    assert captured[1]["battle_spec"]["perfect_score"] == w7_spec.perfect_score

    # 3. Stale/non-lesson week (`week=1` after mid-run resume) must NOT fabricate a wrong tier
    # and must NOT pass stamina `36.0`.
    st_w1 = produce.ProduceState(
        run_id="t-w1-stale",
        idol="月村手毬",
        week=1,
        stamina=36,
        max_stamina=36,
        stats={"vo": 700, "da": 500, "vi": 400},
    )
    assert produce_master.lesson_spec(1, sp=False) is None
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([hud_w7]), st_w1, think=0.5, view=hud_w7))
    assert captured[2]["clear_score"] is None
    assert captured[2]["perfect_score"] is None
    unknown = captured[2]["battle_spec"]
    assert "tier" not in unknown and "week" not in unknown
    assert unknown["drink_exam_cfg"]["week"] == 0
    assert unknown["battle_utility"]["kind"] == "lesson"


def test_battle_handoff_stale_week_recovers_perfect_from_hud_clear(monkeypatch):
    """When `state.week` is stale (e.g. `6` on entering week-7 Tier 2 SP Lesson), HUD `CLEARまで 120`
    recovers exact Legend Lesson `perfect_score=210.0`, `battle_spec`, and `turn_type` from `history`."""
    from gk.agent import road
    from gk.exam import produce_master

    captured: list[dict] = []

    async def fake_play_battle(r, think, **kw):
        captured.append(dict(kw))
        return "PERFECT: score 220 hp 24"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    hud_tier2_sp = _view(
        _el("button", "残りターン数 10", 0.028, 0.022, 0.222, 0.073),
        _el("text", "CLEARまで 120", 0.34, 0.03, 0.28, 0.04),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
    )
    st_stale = produce.ProduceState(
        run_id="t-w6-stale-w7",
        idol="葛城リーリヤ【Agitato】",
        week=6,
        stamina=32,
        max_stamina=40,
        stats={"vo": 500, "da": 650, "vi": 400},
        history=[
            {
                "screen": "week_schedule",
                "recommendation": {
                    "kind": "lesson",
                    "stat": "da",
                    "label": "Da.レッスン",
                    "action": {"kind": "lesson", "stat": "da", "sp": True},
                },
            }
        ],
    )
    assert produce_master.lesson_spec(6, sp=False) is None
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([hud_tier2_sp]), st_stale, think=0.5, view=hud_tier2_sp))
    assert len(captured) == 1
    assert captured[0]["is_lesson"] is True
    assert captured[0]["clear_score"] == 120.0
    assert captured[0]["perfect_score"] == 210.0
    assert captured[0]["battle_spec"] is not None
    assert captured[0]["battle_spec"]["tier"] == 2
    assert captured[0]["battle_spec"]["drink_exam_cfg"]["week"] == 7
    assert captured[0]["battle_spec"]["sp"] is True
    assert captured[0]["battle_spec"]["perfect_score"] == 210
    assert captured[0]["battle_spec"]["turn_type"] == "da"


def test_animation_skip_tap_policy_guard_and_blocked_frames(tmp_path: Path, monkeypatch):
    """Verify safe animation-skip tapping fires through ProduceGuard on HUD transitions,
    caps consecutive taps, and NEVER fires on loading/network/post_produce/danger/dialog/data-update frames.
    """
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    guard = ProduceGuard()

    safe_hud = _view(
        _el("text", "155 UP!", 0.40, 0.45),
        _el("text", "/3000", 0.65, 0.50),
        _el("text", "24/36", 0.45, 0.04),
        ts=100.0,
    )
    assert produce._animation_control(safe_hud, danger=guard.classify(safe_hud), post_produce=False) is None

    # Never fires when post_produce=True (e.g. ending concert MV / save screens).
    assert produce._animation_control(safe_hud, danger=guard.classify(safe_hud), post_produce=True) is None

    # Never fires on empty, loading, connecting, downloading, dialog, danger, or system interrupt frames.
    blocked_views = [
        _view(ts=101.0),
        _view(_el("text", "NOW LOADING", 0.40, 0.85), _el("text", "24/36", 0.45, 0.04), ts=102.0),
        _view(_el("text", "CONNECTING", 0.40, 0.85), _el("text", "24/36", 0.45, 0.04), ts=103.0),
        _view(_el("text", "データダウンロード中", 0.30, 0.50), _el("text", "24/36", 0.45, 0.04), ts=104.0),
        _view(_el("text", "通信中", 0.40, 0.50), _el("text", "24/36", 0.45, 0.04), ts=105.0),
        _view(_el("dialog", "確認", 0.20, 0.30), _el("text", "24/36", 0.45, 0.04), ts=106.0),
        _view(_el("text", "データ更新", 0.30, 0.40), _el("text", "24/36", 0.45, 0.04), ts=107.0),
        _view(_el("text", "デタ更新", 0.30, 0.40), _el("text", "24/36", 0.45, 0.04), ts=108.0),
        _view(_el("text", "通信エラー", 0.30, 0.40), _el("text", "24/36", 0.45, 0.04), ts=109.0),
        _view(_el("text", "日付変更", 0.30, 0.40), _el("text", "24/36", 0.45, 0.04), ts=110.0),
        _view(_el("text", "無償ジュエルを50消費", 0.20, 0.45), _el("text", "24/36", 0.45, 0.04), ts=111.0),
    ]
    for bv in blocked_views:
        assert produce._animation_control(bv, danger=guard.classify(bv), post_produce=False) is None

    # An explicit enabled button can be used. A plain HUD cannot.
    control = _el("button", "演出スキップ", .21, .34, .23, .09, state="secondary")
    visible = _view(*safe_hud.elements, control)
    assert produce._animation_control(visible, danger=guard.classify(visible), post_produce=False) is control
    r_cap = FakeProduceRun(
        [safe_hud],
        args={"dry_run": "0", "max_steps": str(produce.IN_PRODUCE_TRANSITION_MAX_RETRIES + 6)},
        data_dir=tmp_path / "cap",
    )
    summary = asyncio.run(produce.produce_play(r_cap))
    assert summary == f"stopped safely on unknown screen after {produce.IN_PRODUCE_TRANSITION_MAX_RETRIES} step(s)"
    assert not r_cap.taps
    saved = json.loads(next((tmp_path / "cap" / "produce" / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert not saved["guard_audit"]
    assert all(a["decision"] == "allow" for a in saved["guard_audit"])


def test_action_aware_settle_durations_and_loading_budgets():
    """Verify dialogue/fast/moderate settle durations, tapped_at alignment, and full loading/MV budgets."""
    # Dialogue fast-advance
    assert produce._post_tap_settle_s("event_choice", {"action": "advance"}, {"label": "次へ"}) == produce.SETTLE_DIALOGUE_S
    assert produce._post_tap_settle_s("event_choice", {"action": "skip"}, {"label": "スキップ"}) == produce.SETTLE_DIALOGUE_S
    assert produce._post_tap_settle_s("event_choice", {"action": "fast_forward"}, {"label": "早送り"}) == produce.SETTLE_DIALOGUE_S

    # Fast lightweight taps (dismiss_popup including 獲得Pポイント / card-change receipts, advance_result, 1st-tap previews, setup_step)
    assert produce._post_tap_settle_s("popup_reward", {"action": "dismiss_popup"}, {"label": "次へ"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("popup_reward", {"action": "dismiss_popup", "cues": ["獲得Pポイント"]}, {"label": "獲得Pポイント"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("popup_reward", {"action": "dismiss_popup", "cues": ["にチェンジ"]}, {"label": "チェンジ完了"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("popup_reward", {"action": "dismiss_popup", "cues": ["活動支給"]}, {"label": "支給ボックス"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("popup_reward", {"action": "dismiss_popup", "cues": ["差し入れ"]}, {"label": "差し入れ"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("result", {"action": "advance_result"}, {"label": "TAPで次へ"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("event_choice", {"action": "choose"}, {"label": "休む", "reason": "preview event choice (1st tap)"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("week_schedule", {"kind": "lesson"}, {"label": "Vo.レッスン", "reason": "best lesson"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("card_pick", {"action": "select_card_slot"}, {"label": "カード1"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("drink_pick", {"action": "select_drink_slot"}, {"label": "ドリンク1"}) == produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("scenario_select", {"action": "setup_step"}, {"label": "レジェンド"}) == produce.SETTLE_FAST_S

    # Moderate heavier screen transitions
    assert produce._post_tap_settle_s("week_schedule", {"kind": "confirm_selected"}, {"label": "SELECT", "reason": "confirm schedule action (2nd tap)"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("card_pick", {"action": "confirm_card"}, {"label": "受け取る"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("consult", {"best": {"kind": "confirm_exchange"}}, {"label": "交換"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("change_pick", {"action": "confirm_change"}, {"label": "チェンジ"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("consult", {"best": {"kind": "confirm_exit"}}, {"label": "終了"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("lobby", {"action": "enter_produce"}, {"label": "プロデュース"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("setup_wizard", {"action": "start_produce"}, {"label": "プロデュース開始"}) == produce.SETTLE_MODERATE_S

    # Alignment of `r.tapped_at` enforces exact target settle in `Run._scene()` without double-sleeping.
    fake_run = SimpleNamespace(tapped_at=100.0)
    produce._apply_post_tap_settle(fake_run, produce.SETTLE_FAST_S)
    assert fake_run.tapped_at + actions.SETTLE_AFTER_TAP == pytest.approx(100.0 + produce.SETTLE_FAST_S)

    fake_run_mod = SimpleNamespace(tapped_at=100.0)
    produce._apply_post_tap_settle(fake_run_mod, produce.SETTLE_MODERATE_S)
    assert fake_run_mod.tapped_at + actions.SETTLE_AFTER_TAP == pytest.approx(100.0 + produce.SETTLE_MODERATE_S)

    # Settle floors must never drop below `actions.MIN_SETTLE_AFTER_TAP`.
    assert produce.SETTLE_DIALOGUE_S >= actions.MIN_SETTLE_AFTER_TAP
    assert produce.SETTLE_FAST_S >= actions.MIN_SETTLE_AFTER_TAP

    # Loading, transition, setup-wait & post-produce ending-MV wall-clock budgets preserved.
    assert 0.20 <= produce.UNKNOWN_LOADING_RETRY_SLEEP_S <= 0.35
    assert produce.UNKNOWN_LOADING_MAX_RETRIES * produce.UNKNOWN_LOADING_RETRY_SLEEP_S >= 45.0
    assert produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES * produce.UNKNOWN_LOADING_RETRY_SLEEP_S >= 130.0
    assert produce.IN_PRODUCE_TRANSITION_MAX_RETRIES * produce.UNKNOWN_RETRY_SLEEP_S >= 10.8
    assert produce.UNKNOWN_STRICT_MAX_RETRIES == 4
    assert produce.UNKNOWN_POST_LOADING_MIN_ELAPSED_S >= 8.0
    assert produce.UNKNOWN_POST_LOADING_MAX_RETRIES * produce.UNKNOWN_RETRY_SLEEP_S >= 5.4
    assert produce.UNKNOWN_HUD_MAX_RETRIES * produce.SETTLE_MODERATE_S >= produce.SETUP_NEXT_TRANSITION_WAIT_S
    assert produce.STEP4_CHALLENGE_PANEL_MAX_WAITS * produce.SETTLE_MODERATE_S >= 1.8


def test_actions_close_dialog_handles_data_update_to_title(monkeypatch):
    """`actions.Run.close_dialog` cleanly taps `× タイトルへ` on `データ更新` / `デタ更新` popups."""
    async def _noop(_secs: float) -> None:
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _noop)

    class StubRun:
        def __init__(self):
            self.taps: list[tuple[str, str]] = []

        async def tap(self, el: El, why: str, point=None) -> None:
            self.taps.append((el.text, why))

    for title_txt in ("データ更新", "デタ更新"):
        v = _view(
            _el("dialog", title_txt, 0.15, 0.30, 0.70, 0.06),
            _el("text", "新しいデータがあります。タイトルへ戻ります。", 0.15, 0.44, 0.70, 0.05),
            _el("button", "× タイトルへ", 0.30, 0.62, 0.40, 0.06, state="primary"),
            ts=300.0,
        )
        r = StubRun()
        handled = asyncio.run(actions.Run.close_dialog(r, v))
        assert handled is True
        assert len(r.taps) == 1
        assert "タイトルへ" in r.taps[0][0]


def test_system_interrupt_comm_error_hyphen_never_misclassifies_as_event_choice():
    """Live regression (`20261217-105937`): `通信エラ-` (hyphen lookalike) with `× タイトルヘ`
    must be recognized as a system interrupt and classify as `unknown` with no planned tap, never `event_choice`.
    """
    v = _view(
        _el("dialog", "通信エラ-", 0.037, 0.7073, 0.9259, 0.199),
        _el("button", "通信エラ-", 0.037, 0.7073, 0.7667, 0.049, state="secondary"),
        _el("button", "× タイトルヘ", 0.3222, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("text", "別の端末でログインされたか、アクセストークンの有効", 0.0759, 0.7812, 0.8426, 0.0271),
        _el("text", "期限が切れたため、タイトルへ戻ります。", 0.0741, 0.8104, 0.6278, 0.0271),
        ts=100.0,
    )
    assert produce._has_system_interrupt_text(v) is True
    info = produce.inspect_produce_screen(v)
    assert info.kind == "unknown"
    assert info.cues == ("system_interrupt",)
    assert info.summary == "system interruption modal"
    rep = produce.scout_scene(v)
    assert rep["screen"] == "unknown"
    assert rep["planned_tap"] is None
    for dash in ("-", "−", "―", "ｰ", "─", "—"):
        assert produce._has_system_interrupt_text(_view(_el("text", f"通信エラ{dash}", 0.2, 0.4))) is True


def test_hif_and_nia_scenario_carousel_switches_toward_hajime_never_taps_header():
    """Live ADB regression: H.I.F (`初星アイドルフェスティバル`) and N.I.A scenario carousel
    screens with top-left `プロデュース` header must classify as `scenario_select` (never `lobby`)
    and tap the left `<` carousel arrow toward `定期公演『初』` instead of tapping the header or
    entering H.I.F / N.I.A.
    """
    hif_carousel = _view(
        _el("button", "プロデュース", 0.0, 0.0729, 0.3741, 0.0417, state="dim"),
        _el("button", "B", 0.4204, 0.0729, 0.0796, 0.0271, state="dim"),
        _el("button", "遊び方", 0.8167, 0.2292, 0.1315, 0.0281, state="dim"),
        _el("icon", "初星アイドル", 0.5148, 0.2771, 0.2259, 0.0979),
        _el("icon", "フェステイ", 0.5185, 0.3083, 0.1704, 0.0979),
        _el("icon", "H.I.F", 0.0611, 0.5677, 0.1296, 0.0719),
        _el("button", "イベントモード OFF", 0.363, 0.601, 0.3426, 0.0312, state="dim"),
        _el("icon", "ーナス", 0.0796, 0.5729, 0.1296, 0.0802),
        _el("button", "20 選抜試験", 0.1222, 0.6813, 0.2852, 0.0833, state="primary"),
        _el("button", "20 本戦", 0.5926, 0.6813, 0.287, 0.0833, state="primary"),
        _el("text", "ロテュースセ", 0.7241, 0.1437, 0.1593, 0.0281),
        _el("text", "HATSUBOSHI IDOLFESTIVAL", 0.5148, 0.4031, 0.2519, 0.0187),
        _el("text", "スキルカードP評価ランク", 0.1556, 0.8698, 0.2574, 0.0177),
    )
    st = produce.ProduceState(run_id="test-hif", scenario="初", difficulty="legend")
    rep_hif = produce.scout_scene(hif_carousel, st)
    assert rep_hif["screen"] == "scenario_select"
    assert "H.I.F" in rep_hif["screen_info"]["cues"]
    assert rep_hif["recommendation"]["action"] == "switch_scenario"
    assert rep_hif["recommendation"]["from_scenario"] == "H.I.F"
    assert rep_hif["planned_tap"] is not None
    assert rep_hif["planned_tap"]["point"] == list(produce.SCENARIO_PREV_ARROW_POINT)
    assert rep_hif["planned_tap"]["label"] != "プロデュース"
    assert "選抜試験" not in rep_hif["planned_tap"]["label"]
    assert "本戦" not in rep_hif["planned_tap"]["label"]

    nia_carousel = _view(
        _el("button", "プロデュース", 0.0, 0.0729, 0.3741, 0.0417, state="dim"),
        _el("button", "遊び方", 0.8167, 0.2292, 0.1315, 0.0281, state="dim"),
        _el("text", "N.I.A", 0.38, 0.28, 0.24, 0.08),
        _el("text", "NEXT IDOL AUDITION", 0.25, 0.40, 0.50, 0.03),
        _el("button", "イベントモード OFF", 0.363, 0.601, 0.3426, 0.0312, state="dim"),
        _el("button", "プロ PRO 20", 0.15, 0.68, 0.30, 0.08, state="primary"),
        _el("button", "マスター MASTER 20", 0.55, 0.68, 0.30, 0.08, state="primary"),
    )
    rep_nia = produce.scout_scene(nia_carousel, st)
    assert rep_nia["screen"] == "scenario_select"
    assert "N.I.A" in rep_nia["screen_info"]["cues"]
    assert rep_nia["recommendation"]["action"] == "switch_scenario"
    assert rep_nia["recommendation"]["from_scenario"] == "N.I.A"
    assert rep_nia["planned_tap"] is not None
    assert rep_nia["planned_tap"]["point"] == list(produce.SCENARIO_PREV_ARROW_POINT)
    assert rep_nia["planned_tap"]["label"] != "プロデュース"
    assert "プロ" not in rep_nia["planned_tap"]["label"]
    assert "マスター" not in rep_nia["planned_tap"]["label"]


def test_lesson_download_waits_then_applies_strict_unknown_limit(tmp_path: Path, monkeypatch):
    """X11 lesson start, steps 36–39. A percentage can look like a button."""
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    progress = [
        _view(_el("text", "J一NO"), _el("button", "53.00%"), _el("text", "データダウンロード中")),
        _view(_el("text", "J一NO"), _el("text", "76.50%"), _el("button", "データダウロード中")),
    ]
    unknown_frames = [_view(_el("text", "予期しない画面")), _view(_el("text", "UNKNOWN_UI"))]
    for frame in progress:
        assert produce._is_loading_or_transition_scene(frame)
        for obstacle in (_el("button", "決定"), _el("dialog", "確認"), _el("text", "通信エラー")):
            assert not produce._is_loading_or_transition_scene(_view(*frame.elements, obstacle))
    for frame in unknown_frames:
        assert not produce._is_loading_or_transition_scene(frame)

    # Two unknown frames alone are below the existing four-frame safety limit.
    run = FakeProduceRun([*progress, *unknown_frames], args={"dry_run": "0", "max_steps": "4"}, data_dir=tmp_path / "ok")
    assert "reached max_steps=4" in asyncio.run(produce.produce_play(run))
    assert not run.taps
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 2 + [produce.UNKNOWN_RETRY_SLEEP_S] * 2

    # A stuck unknown frame still stops at four unknown frames and saves one final event.
    run = FakeProduceRun([*progress, *unknown_frames], args={"dry_run": "0", "max_steps": "8"}, data_dir=tmp_path / "stuck")
    assert "unknown screen after 6 step(s)" in asyncio.run(produce.produce_play(run))
    assert not run.taps
    logs = produce.runs_dir(tmp_path / "stuck")
    events = [json.loads(line) for line in next(logs.glob("*.jsonl")).read_text().splitlines()]
    snapshot = json.loads(next(logs.glob("*.json")).read_text())
    assert len(events) == 6
    assert events[-1] == snapshot["history"][-1]
    assert "Unknown screen limit reached (4/4)" in events[-1]["reason"]
    assert "UNKNOWN_UI" in events[-1]["reason"]


def test_post_midterm_now_loading_fragment_waits_as_loading_transition(tmp_path: Path, monkeypatch):
    """Regression (Run #20 `20261227-230943` W10 post-midterm steps 276–279):
    sparse `NOW LOADING` OCR fragments (`-NO`, `—NO`, `-NO.`, `J-NO`, `J一NO`, `NOW`, `LOAD`)
    with zero buttons, tiles, dialogs, or danger cues must wait as `loading/transition`
    (bounded by `UNKNOWN_LOADING_MAX_RETRIES`, never tapping), while any screen with
    buttons, tiles, dialogs, danger cues, system interrupts, `OK`, or extra text stays False.
    """
    loading_views = [
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=276.0),
        _view(_el("text", "—NO", 0.42, 0.85, 0.12, 0.03), ts=277.0),
        _view(_el("text", "-NO.", 0.42, 0.85, 0.12, 0.03), ts=278.0),
        _view(_el("text", "J-NO", 0.40, 0.85, 0.16, 0.03), ts=279.0),
        _view(_el("text", "J一NO", 0.40, 0.85, 0.16, 0.03), ts=280.0),
        _view(_el("text", "NOW", 0.42, 0.85, 0.12, 0.03), ts=281.0),
        _view(_el("text", "NOW L", 0.40, 0.85, 0.16, 0.03), ts=282.0),
        _view(_el("text", "LOAD", 0.42, 0.85, 0.14, 0.03), ts=283.0),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("text", "96%", 0.85, 0.02, 0.08, 0.02),
            ts=284.0,
        ),
    ]
    for lv in loading_views:
        assert produce._is_loading_or_transition_scene(lv) is True

    non_loading_views = [
        _view(_el("button", "-NO", 0.42, 0.85, 0.12, 0.04, state="secondary")),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("button", "決定", 0.35, 0.85, 0.30, 0.05, state="primary"),
        ),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("tile", "楽観的", 0.20, 0.50, 0.20, 0.12),
        ),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("dialog", "確認", 0.15, 0.30, 0.70, 0.06),
        ),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("text", "無償ジュエルを50消費", 0.20, 0.45, 0.60, 0.04),
        ),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("text", "通信エラー", 0.25, 0.45, 0.50, 0.05),
        ),
        _view(
            _el("text", "-NO", 0.42, 0.85, 0.12, 0.03),
            _el("text", "予期しない画面", 0.25, 0.45, 0.50, 0.04),
        ),
        _view(_el("text", "-OK", 0.45, 0.70, 0.10, 0.04)),
        _view(_el("text", "OK.", 0.45, 0.70, 0.10, 0.04)),
        _view(_el("text", "O-K", 0.45, 0.70, 0.10, 0.04)),
        _view(_el("text", "A-B", 0.45, 0.70, 0.10, 0.04)),
        _view(_el("text", "N.I.A", 0.45, 0.70, 0.14, 0.04)),
        _view(_el("text", "YES", 0.45, 0.70, 0.12, 0.04)),
        _view(_el("text", "ERROR", 0.40, 0.50, 0.20, 0.04)),
        _view(_el("text", "-10", 0.45, 0.70, 0.10, 0.04)),
        _view(_el("text", "---", 0.45, 0.70, 0.10, 0.04)),
    ]
    for nlv in non_loading_views:
        assert produce._is_loading_or_transition_scene(nlv) is False

    # Replay Run #20 steps 276–279 (five consecutive `-NO` frames > UNKNOWN_STRICT_MAX_RETRIES=4):
    # must wait as `loading/transition` with zero taps and continue once the next screen arrives.
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=290.0,
    )
    seq = [
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=276.0),
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=277.0),
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=278.0),
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=279.0),
        _view(_el("text", "-NO", 0.42, 0.85, 0.12, 0.03), ts=280.0),
        result_view,
    ]
    run = FakeProduceRun(seq, args={"dry_run": "0", "max_steps": "10"}, data_dir=tmp_path / "run20_no_loading")
    run.tapped_at = 0.0
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank S, score 16,000" in summary
    assert [t[0] for t in run.taps] == ["完了"]
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 5
    log_file = next(produce.runs_dir(tmp_path / "run20_no_loading").glob("*.jsonl"))
    events = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert [ev.get("wait_kind") for ev in events[:5]] == ["loading/transition"] * 5


def test_android_status_bar_pill_and_notebook_transition_do_not_trip_unknown_streak(tmp_path: Path, monkeypatch):
    """Regression for live Android ADB Run #1 Week 2 -> 3 transition:
    ColorOS top-center charging pill (`96%`, `967%`, `100%`, `100`, `13:17` at `y < 0.06`)
    and between-week `notebook` / `rotebook` transition art must be treated as loading/transition
    frames (NOT tripping the 4-frame `unknown_streak` stop), while real unknown screens with
    main-viewport (`y >= 0.06`) buttons/text MUST still stop safely.
    """
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    guard = ProduceGuard()

    # 1. Exact live Android ColorOS charging-pill & notebook-transition frames.
    loading_views = [
        _view(ts=10.0),
        _view(_el("text", "96%", 0.46, 0.02, 0.08, 0.025), ts=11.0),
        _view(_el("text", "967%", 0.46, 0.02, 0.08, 0.025), ts=12.0),
        _view(_el("text", "100%", 0.46, 0.02, 0.08, 0.025), ts=13.0),
        _view(_el("text", "100", 0.46, 0.02, 0.08, 0.025), ts=14.0),
        _view(_el("text", "13:17", 0.06, 0.02, 0.10, 0.025), ts=15.0),
        _view(_el("button", "96%", 0.46, 0.02, 0.08, 0.025), ts=16.0),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "rotebook", 0.36, 0.44, 0.28, 0.05),
            ts=17.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "notebook", 0.36, 0.44, 0.28, 0.05),
            ts=18.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "NOW LOADING", 0.35, 0.85, 0.30, 0.04),
            ts=19.0,
        ),
    ]
    for lv in loading_views:
        assert produce._is_loading_or_transition_scene(lv) is True
        assert produce._animation_control(lv, danger=guard.classify(lv), post_produce=False) is None

    # 2. Exact live 4-frame sequence (steps 57-60: `96% | rotebook`, `96% | notebook`, `96%`, `967%`)
    #    followed by two more fade frames and then a normal result screen must NOT stop on unknown_streak.
    live_transition_seq = [
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "rotebook", 0.36, 0.44, 0.28, 0.05),
            ts=100.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "notebook", 0.36, 0.44, 0.28, 0.05),
            ts=101.0,
        ),
        _view(_el("text", "96%", 0.46, 0.02, 0.08, 0.025), ts=102.0),
        _view(_el("text", "967%", 0.46, 0.02, 0.08, 0.025), ts=103.0),
        _view(_el("text", "95%", 0.46, 0.02, 0.08, 0.025), ts=104.0),
        _view(_el("text", "100%", 0.46, 0.02, 0.08, 0.025), ts=105.0),
    ]
    result_view = _view(
        _el("text", "95%", 0.46, 0.02, 0.08, 0.025),
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=106.0,
    )
    r_ok = FakeProduceRun(
        [*live_transition_seq, result_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "android_loading_ok",
    )
    summary_ok = asyncio.run(produce.produce_play(r_ok))
    assert "produce complete: rank S, score 16,000" in summary_ok
    assert [t[0] for t in r_ok.taps] == ["完了"]
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * len(live_transition_seq)

    # 3. Safety check: real unknown screens with buttons, dialogs, system interrupts, danger text,
    #    or arbitrary main-viewport text (`y >= 0.06`) MUST NOT be treated as loading/transition.
    non_loading_views = [
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("button", "決定", 0.35, 0.78, 0.30, 0.06),
            ts=200.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "notebook", 0.36, 0.44, 0.28, 0.05),
            _el("button", "閉じる", 0.35, 0.82, 0.30, 0.06),
            ts=201.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "予期しない画面", 0.30, 0.50, 0.40, 0.04),
            ts=202.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.50, 0.08, 0.03),  # main viewport, NOT status bar
            ts=203.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("dialog", "確認", 0.15, 0.30, 0.70, 0.06),
            ts=204.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "データ更新", 0.30, 0.40, 0.40, 0.04),
            ts=205.0,
        ),
        _view(
            _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
            _el("text", "無償ジュエルを50消費", 0.20, 0.45, 0.60, 0.04),
            ts=206.0,
        ),
    ]
    for nlv in non_loading_views:
        assert produce._is_loading_or_transition_scene(nlv) is False

    # 4. End-to-end: real unknown screen with buttons/text in main viewport (`y >= 0.06`) plus
    #    ColorOS `96%` pill STILL trips `unknown_streak` (4/4) and stops safely without tapping.
    sleeps.clear()
    stuck_with_pill = _view(
        _el("text", "96%", 0.46, 0.02, 0.08, 0.025),
        _el("text", "予期しない画面", 0.30, 0.50, 0.40, 0.04),
        _el("button", "不明なボタン", 0.35, 0.78, 0.30, 0.06),
        ts=300.0,
    )
    r_stuck = FakeProduceRun(
        [stuck_with_pill],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "android_stuck_unknown",
    )
    summary_stuck = asyncio.run(produce.produce_play(r_stuck))
    assert summary_stuck == "stopped safely on unknown screen after 4 step(s)"
    assert r_stuck.taps == []
    assert sleeps == [produce.UNKNOWN_RETRY_SLEEP_S] * 3


def test_loading_markers_handle_pill_buttons_and_comic_truncations(tmp_path: Path, monkeypatch):
    """Regression (`20261217-125643` W4): `移動中` tagged as `button` and truncated `CONNECTI` /
    `NOWLOAD` on comic tip cards must be recognized as loading/transition scenes, while active
    non-loading buttons, dialogs, tiles, or system interrupts alongside loading text return False.
    """
    loading_views = [
        _view(_el("button", "移動中", 0.35, 0.85, 0.30, 0.04)),
        _view(
            _el("text", "……ふふ、明日は筋肉痛で動けないね。", 0.15, 0.60, 0.70, 0.05),
            _el("text", "CONNECTI", 0.78, 0.94, 0.18, 0.03),
        ),
        _view(
            _el("button", "移動中", 0.35, 0.85, 0.30, 0.04),
            _el("text", "NOWLOAD", 0.35, 0.90, 0.30, 0.03),
        ),
    ]
    for lv in loading_views:
        assert produce._is_loading_or_transition_scene(lv) is True

    non_loading_views = [
        _view(
            _el("text", "CONNECTI", 0.78, 0.94, 0.18, 0.03),
            _el("button", "次へ", 0.35, 0.85, 0.30, 0.05, state="primary"),
        ),
        _view(
            _el("text", "NOWLOAD", 0.35, 0.90, 0.30, 0.03),
            _el("button", "決定", 0.35, 0.85, 0.30, 0.05, state="primary"),
        ),
        _view(
            _el("text", "CONNECTI", 0.78, 0.94, 0.18, 0.03),
            _el("button", "スキップ", 0.75, 0.04, 0.20, 0.04, state="secondary"),
        ),
        _view(
            _el("text", "NOWLOAD", 0.35, 0.90, 0.30, 0.03),
            _el("button", "SKIP", 0.80, 0.58, 0.15, 0.05, state="primary"),
        ),
        _view(
            _el("button", "移動中", 0.35, 0.85, 0.30, 0.04),
            _el("dialog", "確認", 0.15, 0.30, 0.70, 0.06),
        ),
        _view(
            _el("button", "移動中", 0.35, 0.85, 0.30, 0.04),
            _el("text", "通信エラー", 0.25, 0.45, 0.50, 0.05),
        ),
        _view(
            _el("text", "CONNECTI", 0.78, 0.94, 0.18, 0.03),
            _el("tile", "アピールの基本", 0.20, 0.50, 0.20, 0.12),
        ),
    ]
    for nlv in non_loading_views:
        assert produce._is_loading_or_transition_scene(nlv) is False

    # Five consecutive loading frames (4+ > UNKNOWN_STRICT_MAX_RETRIES) do not trip unknown limit.
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=110.0,
    )
    seq = [
        _view(*loading_views[0].elements, ts=100.0),
        _view(*loading_views[1].elements, ts=101.0),
        _view(*loading_views[2].elements, ts=102.0),
        _view(*loading_views[0].elements, ts=103.0),
        _view(*loading_views[1].elements, ts=104.0),
        result_view,
    ]
    run = FakeProduceRun(seq, args={"dry_run": "0", "max_steps": "10"}, data_dir=tmp_path / "loading_ok")
    run.tapped_at = 0.0
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank S, score 16,000" in summary
    assert [t[0] for t in run.taps] == ["完了"]
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 5


def test_truncated_idochu_loading_transition_does_not_trip_unknown_limit(tmp_path: Path, monkeypatch):
    """Regression (`20261219-195313` W9 steps 46-49): OCR-truncated `移動中` (`動中`, `移中`, `移動`)
    on sparse loading-only frames must count as `loading/transition` instead of burning `unknown screen (4/4)`,
    while non-sparse screens, interactive controls, dialogs, tiles, or substrings like `行動中` remain False.
    """
    loading_views = [
        _view(_el("text", "動中", 0.42, 0.85, 0.16, 0.04)),
        _view(_el("button", "動中", 0.42, 0.85, 0.16, 0.04)),
        _view(_el("text", "移中", 0.42, 0.85, 0.16, 0.04)),
        _view(_el("text", "移動", 0.42, 0.85, 0.16, 0.04)),
        _view(_el("text", "動中...", 0.42, 0.85, 0.18, 0.04)),
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("text", "96%", 0.85, 0.02, 0.08, 0.02),
            _el("badge", "", 0.50, 0.50, 0.02, 0.02),
        ),
    ]
    for lv in loading_views:
        assert produce._is_loading_or_transition_scene(lv) is True

    non_loading_views = [
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("button", "決定", 0.35, 0.85, 0.30, 0.05, state="primary"),
        ),
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("button", "", 0.85, 0.04, 0.08, 0.04, state="secondary"),
        ),
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("dialog", "確認", 0.15, 0.30, 0.70, 0.06),
        ),
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("tile", "楽観的", 0.20, 0.50, 0.20, 0.12),
        ),
        _view(
            _el("text", "動中", 0.42, 0.85, 0.16, 0.04),
            _el("text", "通信エラー", 0.25, 0.45, 0.50, 0.05),
        ),
        _view(
            _el("text", "移動", 0.42, 0.85, 0.16, 0.04),
            _el("text", "カスタマイズするスキルカードを1つ選んでください", 0.10, 0.29, 0.80, 0.03),
        ),
        _view(_el("text", "行動中", 0.40, 0.50, 0.20, 0.04)),
        _view(_el("text", "移動する", 0.40, 0.50, 0.20, 0.04)),
    ]
    for nlv in non_loading_views:
        assert produce._is_loading_or_transition_scene(nlv) is False

    # Five consecutive `動中` transition frames (> UNKNOWN_STRICT_MAX_RETRIES=4) wait as loading/transition.
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=110.0,
    )
    seq = [
        _view(_el("text", "動中", 0.42, 0.85, 0.16, 0.04), ts=100.0 + i)
        for i in range(5)
    ] + [result_view]
    run = FakeProduceRun(seq, args={"dry_run": "0", "max_steps": "10"}, data_dir=tmp_path / "idochu_ok")
    run.tapped_at = 0.0
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank S, score 16,000" in summary
    assert [t[0] for t in run.taps] == ["完了"]
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 5


def test_katsudo_shikyu_and_sashiire_sequential_gifts_do_not_false_loop(tmp_path: Path):
    """Live ADB Week 3 regression (`20261211-042616`, `/tmp/adb_katsudo_shikyu.jpg`):
    sequential `活動支給` and `差し入れ` gift openings (Pポイント -> Pドリンク獲得 -> スキルカード獲得)
    must NOT trip the 1-step repeat-loop detector while progressing, yet MUST still stop safely
    if truly stuck on an unchanged frame (even with noisy chrome OCR flicker) or exceeding the cap.
    """
    # 1. Exact live Android ADB Week 3 `活動支給` progression (6 sequential taps -> card_pick / done).
    katsudo_seq = [
        # Step 11: initial gift screen (P=180)
        _view(
            _el("button", "300 審查基准", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "180", 0.5056, 0.1177, 0.12, 0.0312),
            _el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
            ts=100.0,
        ),
        # Step 12: mid-animation, P still 180, bottom-right `+` icon flickers in
        _view(
            _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("button", "+", 0.7333, 0.9333, 0.0556, 0.0354, state="dim"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "180", 0.5056, 0.1177, 0.12, 0.0312),
            ts=101.0,
        ),
        # Step 13: first gift box opens (`+180` Pポイント)
        _view(
            _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("button", "+", 0.7333, 0.9333, 0.0556, 0.0354, state="dim"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "+180", 0.5056, 0.1177, 0.14, 0.0312),
            ts=102.0,
        ),
        # Step 14: exact `/api/scene` frame (`Pドリンク獲得` banner + P=3601)
        _view(
            _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("button", "+", 0.7333, 0.9333, 0.0556, 0.0354, state="dim"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "3601", 0.5056, 0.1177, 0.15, 0.0312),
            _el("text", "Pドリンク獲得", 0.3111, 0.55, 0.3722, 0.0406),
            _el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
            ts=103.0,
        ),
        # Step 15: after drink banner dismissed, 3rd gift box still on screen (P=360)
        _view(
            _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "360", 0.5056, 0.1177, 0.12, 0.0312),
            _el("tile", "ミックススムージー", 0.05, 0.92, 0.08, 0.05),
            ts=104.0,
        ),
        # Step 16: 3rd gift box opens (`スキルカード獲得`)
        _view(
            _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
            _el("text", "活動支給", 0.1167, 0.0781, 0.1148, 0.0208),
            _el("text", "28/36", 0.4537, 0.0854, 0.1444, 0.0333),
            _el("text", "360", 0.5056, 0.1177, 0.12, 0.0312),
            _el("text", "スキルカード獲得", 0.28, 0.55, 0.44, 0.04),
            _el("tile", "ミックススムージー", 0.05, 0.92, 0.08, 0.05),
            ts=105.0,
        ),
        # Step 17: transitions to card_pick (stops at max_steps=6 or advances cleanly)
        _view(
            _el("text", "受け取るスキルカードを選んでください", 0.12, 0.20, 0.76, 0.04),
            _el("button", "静かな意志", 0.20, 0.65, 0.22, 0.08),
            _el("button", "受け取る", 0.35, 0.85, 0.30, 0.06, state="primary"),
            ts=106.0,
        ),
    ]
    r_katsudo = FakeProduceRun(
        katsudo_seq,
        args={"dry_run": "0", "max_steps": "7"},
        data_dir=tmp_path / "katsudo_seq",
    )
    summary_k = asyncio.run(produce.produce_play(r_katsudo))
    assert "repeated screen loop" not in summary_k
    assert [label for label, _, _ in r_katsudo.taps] == ["Pドリンク獲得", "スキルカード獲得", "受け取る"]

    # 2. Same sequential gift progression on `差し入れ` (stamina + P-points + drink + card).
    sashiire_seq = [
        _view(
            _el("button", "500 審査基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "20/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "190", 0.51, 0.118, 0.12, 0.03),
            ts=200.0,
        ),
        _view(
            _el("button", "500 審査基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "32/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "190", 0.51, 0.118, 0.12, 0.03),
            ts=201.0,
        ),
        _view(
            _el("button", "500 審査基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "32/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "+120", 0.51, 0.118, 0.14, 0.03),
            ts=202.0,
        ),
        _view(
            _el("button", "500 審査基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "32/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "310", 0.51, 0.118, 0.12, 0.03),
            _el("text", "Pドリンク獲得", 0.31, 0.55, 0.38, 0.04),
            ts=203.0,
        ),
        _view(
            _el("button", "500 審査基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "32/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "310", 0.51, 0.118, 0.12, 0.03),
            _el("text", "スキルカード獲得", 0.28, 0.55, 0.44, 0.04),
            ts=204.0,
        ),
    ]
    r_sashiire = FakeProduceRun(
        sashiire_seq,
        args={"dry_run": "0", "max_steps": "5"},
        data_dir=tmp_path / "sashiire_seq",
    )
    summary_s = asyncio.run(produce.produce_play(r_sashiire))
    assert "repeated screen loop" not in summary_s
    assert [label for label, _, _ in r_sashiire.taps] == ["Pドリンク獲得", "スキルカード獲得"]

    # 3. Truly stuck `活動支給` / `差し入れ` with noisy chrome flicker (`審査基準`/`審查基准`, `menu`, `+`, `95%`/`94%`)
    #    MUST STILL stop safely after 3 taps on the 4th unchanged observation.
    stuck_chrome_flicker = [
        _view(
            _el("text", f"{95 - i}%", 0.50, 0.02, 0.08, 0.025),
            _el("button", "300 審查基準" if i % 2 == 0 else "300 審查基准", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "差し入れ", 0.11, 0.08, 0.12, 0.02),
            _el("text", "28/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", "180", 0.51, 0.118, 0.12, 0.03),
            *(
                [_el("icon", "menu", 0.85, 0.93, 0.07, 0.04)]
                if i % 2 == 0
                else [_el("button", "+", 0.73, 0.93, 0.06, 0.04, state="dim")]
            ),
            ts=300.0 + i,
        )
        for i in range(6)
    ]
    r_stuck_flicker = FakeProduceRun(
        stuck_chrome_flicker,
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "sashiire_stuck_flicker",
    )
    summary_stuck = asyncio.run(produce.produce_play(r_stuck_flicker))
    assert "stopped safely" in summary_stuck
    assert not r_stuck_flicker.taps

    # 4. Hard cap (`SUPPLY_GIFT_MAX_STREAK`): even if P-points OCR mutates every single frame on a
    #    stuck supply-gift screen, `produce_play` stops safely at `SUPPLY_GIFT_MAX_STREAK` taps.
    noisy_cap_frames = [
        _view(
            _el("button", "300 審查基準", 0.63, 0.07, 0.30, 0.09, state="secondary"),
            _el("text", "活動支給", 0.11, 0.08, 0.12, 0.02),
            _el("text", "28/36", 0.45, 0.085, 0.14, 0.03),
            _el("text", str(180 + i), 0.51, 0.118, 0.12, 0.03),
            _el("text", "Pドリンク獲得", 0.31, 0.55, 0.38, 0.04),
            ts=400.0 + i,
        )
        for i in range(produce.SUPPLY_GIFT_MAX_STREAK + 4)
    ]
    r_cap = FakeProduceRun(
        noisy_cap_frames,
        args={"dry_run": "0", "max_steps": "25"},
        data_dir=tmp_path / "katsudo_cap",
    )
    summary_cap = asyncio.run(produce.produce_play(r_cap))
    assert "stopped safely on repeated screen loop" in summary_cap
    assert len(r_cap.taps) == produce.SUPPLY_GIFT_MAX_STREAK

    # 5. Supply-gift taps use moderate post-tap settle (`SETTLE_MODERATE_S`) so box animations reveal.
    assert (
        produce._post_tap_settle_s(
            "popup_reward",
            {"action": "dismiss_popup", "cues": ["活動支給"]},
            {"label": "活動支給"},
        )
        == produce.SETTLE_MODERATE_S
    )
    assert (
        produce._post_tap_settle_s(
            "popup_reward",
            {"action": "dismiss_popup", "cues": ["差し入れ"]},
            {"label": "Pドリンク獲得"},
        )
        == produce.SETTLE_MODERATE_S
    )


def test_produce_live_payload_and_bus_emit(tmp_path: Path):
    st = produce.ProduceState(
        run_id="20261211-120000-初-legend-花海咲季",
        idol="花海咲季",
        plan="センス",
        dry_run=False,
        week=5,
        weeks_to_exam=5,
        stamina=24,
        max_stamina=40,
        p_points=190,
        stats={"vo": 520, "da": 410, "vi": 330},
        drinks=["初星ブレンド", "プロテイン"],
        items=["初星ブレス"],
    )
    heavy_rec = {
        "pick": "国民的アイドル",
        "delta_vs_base": 385.5,
        "mean_score": 11800.0,
        "ranked": [
            {"candidate": "国民的アイドル", "delta_vs_base": 385.5, "mean_score": 11800.0},
            {"candidate": "ハイタッチ", "delta_vs_base": 110.0, "mean_score": 11524.5},
        ],
    }
    st.history.append({
        "ts": 1796805000.0,
        "step": 12,
        "screen": "card_pick",
        "week": 5,
        "recommendation": heavy_rec,
        "planned_tap": {"label": "国民的アイドル", "point": [0.5, 0.5], "reason": "top pick"},
    })
    st.guard_audit.append({"ts": 1796805001.0, "decision": "allow", "label": "国民的アイドル"})

    payload = produce.build_live_payload(
        st,
        active=True,
        screen="card_pick",
        step=12,
        recommendation=heavy_rec,
        planned_tap={"label": "国民的アイドル", "point": [0.5, 0.5], "reason": "top pick"},
        in_battle=False,
    )
    assert payload["active"] is True
    assert payload["run_id"] == st.run_id
    assert payload["week"] == 5
    assert payload["total_weeks"] == 18
    assert payload["weeks_to_exam"] == 5
    assert payload["stats"] == {"vo": 520, "da": 410, "vi": 330}
    assert payload["stamina"] == 24
    assert payload["max_stamina"] == 40
    assert payload["p_points"] == 190
    assert payload["drinks"] == ["初星ブレンド", "プロテイン"]
    assert payload["guard_blocks"] == 0
    assert payload["in_battle"] is False
    # Top-level recommendation preserves full ranked options; recent_steps strips heavy nested arrays.
    assert len(payload["recommendation"]["ranked"]) == 2
    assert len(payload["recent_steps"]) == 1
    assert "ranked" not in payload["recent_steps"][0]["recommendation"]
    assert payload["recent_steps"][0]["recommendation"]["delta_vs_base"] == 385.5

    # _emit_produce_live sends a valid `produce` bus envelope and never raises on send errors.
    sent: list[dict] = []

    class _FakeSvc:
        async def send(self, text: str) -> None:
            sent.append(json.loads(text))

    class _FakeRun:
        service = _FakeSvc()

    asyncio.run(produce._emit_produce_live(_FakeRun(), st, active=True, screen="card_pick", step=12))
    assert len(sent) == 1
    assert sent[0]["topic"] == "produce"
    assert sent[0]["payload"]["run_id"] == st.run_id
    assert sent[0]["payload"]["active"] is True

    class _BrokenSvc:
        async def send(self, _text: str) -> None:
            raise RuntimeError("socket closed")

    class _BrokenRun:
        service = _BrokenSvc()

    # Must not raise even when bus send fails.
    res = asyncio.run(produce._emit_produce_live(_BrokenRun(), st, active=False))
    assert res["active"] is False


def test_adb_memory_generate_secondary_button_uses_longer_hold_and_escalates(tmp_path):
    """Exact live Android ADB `/api/scene` from `/tmp/adb_memory_gen.jpg`:
    glowing circular `生成` button detected with `state="secondary"` and `fill=[202, 221, 224]`
    must classify as `result` (`action="generate_memory"`), aim at the upper interior outside the
    ColorOS `homegesture_displayid_0` dead band (`y_norm in [0.744, 0.782]`), plan `retry_point`
    in the lower interior, plan `hold=MEMORY_GENERATE_TAP_HOLD_S` (0.35s), pass `ProduceGuard`,
    forward `hold` through `guarded_tap` / `Run.tap`, and escalate to `MEMORY_GENERATE_RETRY_HOLD_S`
    (0.50s) + `retry_point` on retry.
    """
    live_adb_memory_gen = {
        "ts": 1796967353.3611364,
        "elements": [
            {
                "kind": "button",
                "box": [0.3815, 0.6969, 0.2315, 0.1302],
                "text": "生成",
                "score": 1.0,
                "fill": [202, 221, 224],
                "state": "secondary",
            },
            {
                "kind": "text",
                "box": [0.4444, 0.1375, 0.1093, 0.0177],
                "text": "MEMORY",
                "score": 0.995,
            },
            {
                "kind": "text",
                "box": [0.3463, 0.476, 0.3111, 0.0563],
                "text": "葛城ソーバ",
                "score": 0.781,
            },
        ],
    }
    guard = ProduceGuard()
    rep = produce.scout_scene(live_adb_memory_gen, guard=guard)
    assert rep["screen"] == "result"
    assert rep["parsed"]["memory_generated"] is True
    assert rep["recommendation"]["action"] == "generate_memory"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "生成"
    dead_lo, dead_hi = produce.COLOROS_HOMEGESTURE_DEAD_BAND_Y
    px, py = rep["planned_tap"]["point"]
    rx, ry = rep["planned_tap"]["retry_point"]
    assert abs(px - 0.49725) < 1e-4
    assert abs(rx - 0.49725) < 1e-4
    # Primary point clears the dead band above while staying comfortably inside the circle [0.6969, 0.8271]
    assert 0.6969 < py < dead_lo
    # Retry point clears the dead band below while staying comfortably inside the circle
    assert dead_hi < ry < 0.6969 + 0.1302
    assert rep["planned_tap"]["hold"] == pytest.approx(produce.MEMORY_GENERATE_TAP_HOLD_S)
    assert guard.check_tap(live_adb_memory_gen, "生成", rep["planned_tap"]["reason"])["decision"] == "allow"

    # Verify `guarded_tap` forwards `hold` when `Run.tap` supports it, and degrades cleanly otherwise.
    holds_seen: list[float | None] = []
    points_seen: list[tuple[float, float] | None] = []

    class _HoldRun(FakeProduceRun):
        async def tap(
            self,
            el: El,
            why: str,
            point: tuple[float, float] | None = None,
            *,
            hold: float | None = None,
        ) -> None:
            holds_seen.append(hold)
            points_seen.append(point)
            await super().tap(el, why, point=point)

    v = produce._as_view(live_adb_memory_gen)
    el = produce._el_for_planned_tap(v, rep["planned_tap"])
    r_hold = _HoldRun([], data_dir=tmp_path)
    asyncio.run(
        produce.guarded_tap(
            r_hold,
            guard,
            v,
            el,
            rep["planned_tap"]["reason"],
            dry_run=False,
            point=tuple(rep["planned_tap"]["point"]),
            hold=rep["planned_tap"]["hold"],
        )
    )
    assert holds_seen == [pytest.approx(produce.MEMORY_GENERATE_TAP_HOLD_S)]

    # Mock Run without `hold` parameter still succeeds without TypeError.
    r_legacy = FakeProduceRun([], data_dir=tmp_path)
    asyncio.run(
        produce.guarded_tap(
            r_legacy,
            guard,
            v,
            el,
            rep["planned_tap"]["reason"],
            dry_run=False,
            point=tuple(rep["planned_tap"]["point"]),
            hold=rep["planned_tap"]["hold"],
        )
    )
    assert len(r_legacy.taps) == 1

    # End-to-end `produce_play`: first `生成` tap uses upper interior + 0.35s hold,
    # retry alternates to lower interior + 0.50s hold, and once lobby is reached it finishes cleanly.
    holds_seen.clear()
    points_seen.clear()
    lobby_after = {
        "ts": 1796967360.0,
        "elements": [
            {"kind": "text", "box": [0.18, 0.05, 0.64, 0.05], "text": "定期公演『初』"},
            {"kind": "button", "state": "primary", "box": [0.25, 0.80, 0.50, 0.09], "text": "プロデュース開始"},
        ],
    }
    views = [
        produce._as_view(dict(live_adb_memory_gen, ts=1796967353.36)),
        produce._as_view(dict(live_adb_memory_gen, ts=1796967355.36)),
        produce._as_view(lobby_after),
    ]
    r_play = _HoldRun(views, args={"dry_run": "0", "max_steps": "6"}, data_dir=tmp_path)
    out = asyncio.run(produce.produce_play(r_play))
    assert "produce complete" in out
    assert holds_seen == [
        pytest.approx(produce.MEMORY_GENERATE_TAP_HOLD_S),
        pytest.approx(produce.MEMORY_GENERATE_RETRY_HOLD_S),
    ]
    assert len(points_seen) == 2
    assert points_seen[0] == pytest.approx((px, py))
    assert points_seen[1] == pytest.approx((rx, ry))


def test_memory_generate_tight_ocr_box_also_clears_coloros_dead_band():
    """Even when OCR matches only the tight `生成` text glyph (`h < 0.08`) inside the circular button,
    both primary and retry tap points must clear the ColorOS `homegesture_displayid_0` dead band.
    """
    tight_box_el = _el("text", "生成", 0.45, 0.75, 0.10, 0.026)
    primary, retry = produce._memory_generate_tap_points(tight_box_el)
    dead_lo, dead_hi = produce.COLOROS_HOMEGESTURE_DEAD_BAND_Y
    assert primary[0] == pytest.approx(0.5)
    assert retry[0] == pytest.approx(0.5)
    assert 0.70 < primary[1] < dead_lo
    assert dead_hi < retry[1] < 0.82


# ───────────────────────────── step1_idol selection & step3_memory empty preset ─────────────────────────────

def _step1_idol_view(card_bracket: str, char_name: str, *, ts: float = 1.0) -> View:
    """Build a realistic `step1_idol` view matching `03_idol_select.jpg` header & chrome."""
    els = [
        _el("button", "次のアイドル", .71, .605, .16, .09, state="secondary"),
        _el("button", "前のアイドル", .07, .61, .18, .1, state="secondary"),
        _el("text", "1.アイドル選択", 0.028, 0.027, 0.198, 0.021),
        _el("text", "2", 0.27, 0.027, 0.03, 0.021),
        _el("text", "3", 0.33, 0.027, 0.03, 0.021),
        _el("text", "4", 0.39, 0.027, 0.03, 0.021),
        _el("text", card_bracket, 0.78, 0.052, 0.18, 0.026),
        _el("text", char_name, 0.54, 0.082, 0.42, 0.044),
        _el("text", "親愛度", 0.77, 0.175, 0.09, 0.022),
        _el("text", "33/37", 0.87, 0.175, 0.09, 0.026),
        _el("button", "プラン ALL", 0.45, 0.568, 0.18, 0.032, state="secondary"),
        _el("button", "育成情報", 0.033, 0.830, 0.259, 0.049, state="secondary"),
        _el("button", "次へ", 0.325, 0.822, 0.350, 0.062, state="primary"),
        _el("button", "編成詳細", 0.709, 0.830, 0.259, 0.046, state="secondary"),
    ]
    return _view(*els, ts=ts)


def test_step1_idol_header_parsing_separate_bracketed_card_and_character_boxes():
    guard = ProduceGuard()

    # Separate `[キミとセミブルー]` + `紫雲 清夏` boxes resolve to exact card `i_card-ssmk-3-001` (ロジック / やる気).
    v_sumika = _step1_idol_view("[キミとセミブルー]", "紫雲 清夏")
    st_auto = produce.ProduceState(run_id="t-step1-hdr-sumika")
    rep = produce.scout_scene(v_sumika, st_auto, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "step1_idol"
    assert rep["parsed"]["detected_idol"] == "紫雲清夏"
    assert rep["parsed"]["detected_card"] == "紫雲清夏【キミとセミブルー】"
    assert rep["parsed"]["detected_card_id"] == "i_card-ssmk-3-001"
    assert rep["parsed"]["detected_plan"] == "ロジック"
    assert st_auto.plan == "ロジック"
    assert st_auto.specialty == "やる気"
    assert st_auto.family == "card_play_aggressive"
    assert "距離感の基本" in st_auto.deck
    assert "カエル印の扇風機" in st_auto.items
    assert rep["recommendation"]["action"] == "setup_next"
    assert rep["planned_tap"]["label"] == "次へ"

    # Separate `[Agitato]` + `葛城 リーリヤ` resolves to `i_card-kllj-3-022` (センス / 好調), NOT default `白線` (ロジック).
    v_lilja = _step1_idol_view("[Agitato]", "葛城 リーリヤ")
    st_lilja = produce.ProduceState(run_id="t-step1-hdr-lilja")
    rep_l = produce.scout_scene(v_lilja, st_lilja, guard=guard)
    assert rep_l["parsed"]["detected_card_id"] == "i_card-kllj-3-022"
    assert rep_l["parsed"]["detected_plan"] == "センス"
    assert st_lilja.plan == "センス"
    assert st_lilja.specialty == "好調"


def test_step1_idol_steps_next_idol_instead_of_falling_through_to_next():
    guard = ProduceGuard()
    v_lilja = _step1_idol_view("[Agitato]", "葛城 リーリヤ")

    # 1. Bare character request `紫雲清夏` on `葛城リーリヤ【Agitato】` MUST step `next_idol`, never `次へ`.
    st_bare = produce.ProduceState(run_id="t-step1-bare", idol="紫雲清夏")
    rep1 = produce.scout_scene(v_lilja, st_bare, guard=guard)
    assert rep1["recommendation"]["action"] == "next_idol"
    assert rep1["planned_tap"]["label"] == "次のアイドル"
    assert rep1["planned_tap"]["point"] == pytest.approx([0.79, 0.65])
    assert guard.check_tap(v_lilja, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    # When carousel lands on `紫雲清夏【キミとセミブルー】` (ロジック), bare `紫雲清夏` (no explicit plan)
    # matches, refreshes plan/deck/specialty/signature_item, and advances via `次へ`.
    v_semi = _step1_idol_view("[キミとセミブルー]", "紫雲 清夏", ts=2.0)
    rep2 = produce.scout_scene(v_semi, st_bare, guard=guard)
    assert rep2["recommendation"]["action"] == "setup_next"
    assert rep2["planned_tap"]["label"] == "次へ"
    assert st_bare.plan == "ロジック"
    assert st_bare.specialty == "やる気"
    assert "距離感の基本" in st_bare.deck
    assert "カエル印の扇風機" in st_bare.items
    assert "ゲーセンの戦利品" not in st_bare.items

    # 2. Exact card request `紫雲清夏【キミとセミブルー】` rejects `葛城リーリヤ【Agitato】` AND
    # also rejects `紫雲清夏【Tame-Lie-One-Step】`, only advancing on exact card ID match.
    st_exact = produce.ProduceState(run_id="t-step1-exact", idol="紫雲清夏【キミとセミブルー】")
    rep_e1 = produce.scout_scene(v_lilja, st_exact, guard=guard)
    assert rep_e1["recommendation"]["action"] == "next_idol"
    v_tame = _step1_idol_view("[Tame-Lie-One-Step]", "紫雲 清夏", ts=2.0)
    rep_e2 = produce.scout_scene(v_tame, st_exact, guard=guard)
    assert rep_e2["recommendation"]["action"] == "next_idol"
    assert rep_e2["planned_tap"]["label"] != "次へ"
    rep_e3 = produce.scout_scene(v_semi, st_exact, guard=guard)
    assert rep_e3["recommendation"]["action"] == "setup_next"
    assert rep_e3["planned_tap"]["label"] == "次へ"


def test_step1_idol_wrap_around_and_cap_stop_safely(tmp_path: Path):
    # Wrap-around: carousel visits 3 non-matching idols and wraps back to the first -> `stop_idol_not_found`.
    scenes = [
        _step1_idol_view("[Agitato]", "葛城 リーリヤ", ts=1.0),
        _step1_idol_view("[白線]", "葛城 リーリヤ", ts=2.0),
        _step1_idol_view("[極光]", "葛城 リーリヤ", ts=3.0),
        _step1_idol_view("[Agitato]", "葛城 リーリヤ", ts=4.0),  # wrapped back to first seen!
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "紫雲清夏", "max_steps": "10"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "stopped safely: requested idol 「紫雲清夏」" in summary
    assert "carousel_wrapped" in summary
    # Only stepped `次のアイドル` 3 times; NEVER tapped `次へ`!
    assert [lbl for lbl, _, _ in r.taps] == ["次のアイドル"] * 3

    # Step cap: once `setup_idol_steps >= STEP1_IDOL_MAX_STEPS`, stops safely with `stop_idol_not_found`.
    st_capped = produce.ProduceState(
        run_id="t-step1-cap",
        idol="紫雲清夏",
        setup_idol_steps=produce.STEP1_IDOL_MAX_STEPS,
        setup_idol_seen=["i_card-kllj-3-022"],
    )
    rep_cap = produce.scout_scene(_step1_idol_view("[白線]", "葛城 リーリヤ"), st_capped)
    assert rep_cap["recommendation"]["action"] == "stop_idol_not_found"
    assert rep_cap["recommendation"]["reason"] == "max_steps"
    assert rep_cap["planned_tap"] is None


def test_step1_idol_carousel_stepping_past_5_distinct_idols_avoids_loop_detector(tmp_path: Path):
    # 6 distinct non-matching idols followed by the requested `紫雲清夏【キミとセミブルー】`.
    scenes = [
        _step1_idol_view("[Agitato]", "葛城 リーリヤ", ts=1.0),
        _step1_idol_view("[白線]", "葛城 リーリヤ", ts=2.0),
        _step1_idol_view("[冠菊]", "葛城 リーリヤ", ts=3.0),
        _step1_idol_view("[極光]", "葛城 リーリヤ", ts=4.0),
        _step1_idol_view("[Atmosphere]", "葛城 リーリヤ", ts=5.0),
        _step1_idol_view("[Tame-Lie-One-Step]", "紫雲 清夏", ts=6.0),  # wrong plan for explicit ロジック
        _step1_idol_view("[キミとセミブルー]", "紫雲 清夏", ts=7.0),   # match!
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=8.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "紫雲清夏", "plan": "ロジック", "max_steps": "15"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "repeated screen loop" not in summary
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["次のアイドル"] * 6 + ["次へ"]


def test_produce_state_bare_idol_with_different_explicit_plan_defers_wrong_ssr_metadata():
    # Bare `紫雲清夏` defaults to `Tame-Lie-One-Step` (`センス` / `集中` / `ゲーセンの戦利品`).
    # When explicit `plan="ロジック"` is given, must NOT pollute specialty/family/items from `Tame-Lie-One-Step`.
    st = produce.ProduceState(run_id="t-bare-plan", idol="紫雲清夏", plan="ロジック")
    assert st.plan == "ロジック"
    assert st.plan_explicit is True
    assert st.specialty == ""
    assert st.family == ""
    assert st.items == []
    assert "目線の基本" in st.deck

    # Once `step1_idol` resolves `紫雲清夏【キミとセミブルー】` (`ロジック`), metadata is populated cleanly.
    v_semi = _step1_idol_view("[キミとセミブルー]", "紫雲 清夏")
    rep = produce.scout_scene(v_semi, st)
    assert rep["recommendation"]["action"] == "setup_next"
    assert st.plan == "ロジック"
    assert st.specialty == "やる気"
    assert st.family == "card_play_aggressive"
    assert st.items == ["カエル印の扇風機"]


def _android_step1_idol_view(
    card_header: str | None,
    char_name: str = "葛城リーリヤ",
    *,
    sig_card: str | None = None,
    sig_item: str | None = None,
    song_line: str = "d初(はじめ)",
    ts: float = 1.0,
) -> View:
    """Build a real Android `540x960` SafeArea-shifted `1. アイドル選択` OCR snapshot."""
    els = [
        _el("button", "次のアイドル", .71, .605, .16, .09, state="secondary"),
        _el("button", "前のアイドル", .07, .61, .18, .1, state="secondary"),
        _el("button", "1.アイドル選択", 0.0, 0.0708, 0.2537, 0.0312, state="secondary"),
        _el("button", "2", 0.2426, 0.0708, 0.063, 0.0323, state="dim"),
        _el("button", "3", 0.2981, 0.0708, 0.0593, 0.0323, state="dim"),
        _el("button", "4", 0.3426, 0.0708, 0.0667, 0.0323, state="dim"),
    ]
    if card_header is not None:
        els.append(_el("text", card_header, 0.7833, 0.0969, 0.163, 0.0281))
    els.extend([
        _el("text", char_name, 0.5352, 0.1229, 0.4111, 0.0448),
        _el("text", song_line, 0.5611, 0.1667, 0.2111, 0.0312),
        _el("text", "1:0", 0.5796, 0.2146, 0.1407, 0.0292),
        _el("text", "親爱度", 0.7537, 0.2177, 0.0944, 0.0229),
        _el("text", "33/37", 0.8463, 0.2146, 0.0852, 0.0292),
        _el("text", "プランALL", 0.4444, 0.5917, 0.15, 0.025),
        _el("button", "レアリティ", 0.6259, 0.5917, 0.2056, 0.0271, state="dim"),
        _el("button", "育成情報", 0.0574, 0.8375, 0.2463, 0.0448, state="secondary"),
        _el("button", "次へ", 0.4519, 0.8313, 0.2185, 0.0563, state="primary"),
        _el("button", "国 編成詳細", 0.7, 0.8385, 0.2426, 0.0417, state="secondary"),
    ])
    if sig_card:
        els.append(El("tile", (0.6204, 0.4208, 0.0833, 0.0469), sig_card, tile_class="card"))
    if sig_item:
        els.append(El("tile", (0.7204, 0.4219, 0.0778, 0.0458), sig_item, tile_class="item"))
    return _view(*els, ts=ts)


def test_step1_idol_android_safearea_header_and_signature_tiles():
    guard = ProduceGuard()

    # Live Android `[学園生活]` 葛城リーリヤ snapshot resolves cleanly to `i_card-kllj-1-000`.
    v_gakuen = _android_step1_idol_view(
        "[学園生活]",
        "葛城リーリヤ",
        sig_card="内気系少女",
        sig_item="緑のお揃いブレス",
    )
    st_gakuen = produce.ProduceState(run_id="t-android-gakuen", idol="葛城リーリヤ【学園生活】")
    rep_g = produce.scout_scene(v_gakuen, st_gakuen, guard=guard)
    assert rep_g["parsed"]["detected_card_id"] == "i_card-kllj-1-000"
    assert rep_g["recommendation"]["action"] == "setup_next"
    assert rep_g["planned_tap"]["label"] == "次へ"

    # Android step-5 `葛城リーリヤ【Agitato】` resolves to `i_card-kllj-3-022` -> `次へ` even when
    # PP-OCR drops/mangles `[Agitato]` brackets or drops the header completely (signature tiles).
    cases = [
        ("[Agitato]", "無自覚チャーム", "天性の才能"),
        ("Agitato", None, None),
        ("[Agitato", None, None),
        ("Agitato]", None, None),
        ("IAgitato]", None, None),
        (None, "無自覚チャーム", "天性の才能"),
        ("[Ag1tat0]", "無自覚チャーム", "天性の才能"),
    ]
    for card_hdr, sig_c, sig_i in cases:
        v_ag = _android_step1_idol_view(card_hdr, "葛城リーリヤ", sig_card=sig_c, sig_item=sig_i)
        st_ag = produce.ProduceState(run_id="t-android-ag", idol="葛城リーリヤ【Agitato】", plan="センス")
        rep = produce.scout_scene(v_ag, st_ag, guard=guard)
        assert rep["parsed"]["detected_card_id"] == "i_card-kllj-3-022", (card_hdr, rep)
        assert rep["recommendation"]["action"] == "setup_next", (card_hdr, rep)
        assert rep["planned_tap"]["label"] == "次へ", (card_hdr, rep)


def test_step1_idol_linear_carousel_reverses_at_right_end_and_stops_at_left_end(tmp_path: Path):
    # Linear carousel starting at the right end on a same-rarity card (`[白線]` SSR -> `[Agitato]` SSR):
    # first right-tap is a no-op, reverses to `前のアイドル`, and walks left to `[Agitato]`.
    scenes = [
        _android_step1_idol_view("[白線]", "葛城リーリヤ", ts=1.0),
        _android_step1_idol_view("[白線]", "葛城リーリヤ", ts=2.0),  # settle wait 1
        _android_step1_idol_view("[白線]", "葛城リーリヤ", ts=3.0),  # settle wait 2
        _android_step1_idol_view("[白線]", "葛城リーリヤ", ts=4.0),  # right boundary -> reverse
        _android_step1_idol_view("[初心]", "葛城リーリヤ", ts=5.0),
        _android_step1_idol_view("[一つ踏み出した先に]", "葛城リーリヤ", ts=6.0),
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=7.0),
        _android_step1_idol_view("[Agitato]", "葛城リーリヤ", sig_card="無自覚チャーム", ts=8.0),
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=9.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "葛城リーリヤ【Agitato】", "plan": "センス", "max_steps": "15"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == [
        "次のアイドル",
        "前のアイドル",
        "前のアイドル",
        "前のアイドル",
        "前のアイドル",
        "次へ",
    ]
    assert r.taps[0][2] == pytest.approx((.79, .65))
    assert r.taps[1][2] == pytest.approx((.16, .66))

    # Linear carousel where target is absent: reverses at right end, stops safely at left end.
    absent_scenes = [
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=1.0),
        _android_step1_idol_view("[学園生活]", "葛城リーリヤ", ts=2.0),
        _android_step1_idol_view("[学園生活]", "葛城リーリヤ", ts=3.0),  # settle wait 1
        _android_step1_idol_view("[学園生活]", "葛城リーリヤ", ts=4.0),  # settle wait 2
        _android_step1_idol_view("[学園生活]", "葛城リーリヤ", ts=5.0),  # right end -> reverse
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=6.0),
        _android_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=7.0),
        _android_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=8.0),  # settle wait 1
        _android_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=9.0),  # settle wait 2
        _android_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=10.0),  # left end -> exhausted
    ]
    r_absent = FakeProduceRun(
        absent_scenes,
        args={"dry_run": "0", "idol": "紫雲清夏【キミとセミブルー】", "max_steps": "15"},
        data_dir=tmp_path,
    )
    summary_absent = asyncio.run(produce.produce_play(r_absent))
    assert "stopped safely: requested idol 「紫雲清夏【キミとセミブルー】」" in summary_absent
    assert "carousel_exhausted" in summary_absent
    assert "次へ" not in [lbl for lbl, _, _ in r_absent.taps]


def test_step1_idol_starts_prev_from_low_rarity_and_scans_past_40_idols(tmp_path: Path):
    """When `step1_idol` starts parked on an R/SR card while targeting an SSR (e.g. `[初恋]` 篠澤広
    57+ cards right of `葛城リーリヤ【Agitato】`), immediately walk `prev_idol` left toward SSRs and
    allow scanning past 40 idols without hitting `max_steps` prematurely."""
    assert produce.STEP1_IDOL_MAX_STEPS >= 180

    # 1. Both R (`[初恋]` 篠澤広) and SR (`[はじまりはカッコよく]` 有村麻央) start scanning `"prev"` for SSR target.
    st_r = produce.ProduceState(run_id="t-step1-r-prev", idol="葛城リーリヤ【Agitato】", plan="センス")
    rep_r = produce.scout_scene(_live_step1_idol_view("[初恋]", "篠澤広", ts=1.0), st_r)
    assert rep_r["recommendation"]["action"] == "prev_idol"
    assert rep_r["planned_tap"]["label"] == "前のアイドル"
    assert st_r.setup_idol_dir == "prev"

    st_sr = produce.ProduceState(run_id="t-step1-sr-prev", idol="葛城リーリヤ【Agitato】", plan="センス")
    rep_sr = produce.scout_scene(_live_step1_idol_view("[はじまりはカッコよく]", "有村麻央", ts=1.0), st_sr)
    assert rep_sr["recommendation"]["action"] == "prev_idol"
    assert rep_sr["planned_tap"]["label"] == "前のアイドル"
    assert st_sr.setup_idol_dir == "prev"

    # 2. Walk 60 distinct idols left from `[初恋]` 篠澤広 to `葛城リーリヤ【Agitato】` (> old 40-step cap).
    from gk.exam import produce_master

    master = produce_master.load_hajime_legend()
    target_id = "i_card-kllj-3-022"
    filler_cards: list[tuple[str, str]] = [("[初恋]", "篠澤広")]
    seen_ids = {"i_card-shro-1-001", target_id}
    for card_id, entry in sorted(master["idols"].items()):
        if card_id in seen_ids:
            continue
        card_name = entry.get("card_name") or ""
        char_name = entry.get("character_name") or ""
        if not card_name or not char_name:
            continue
        v_probe = _live_step1_idol_view(f"[{card_name}]", char_name, ts=1.0)
        parsed = produce._parse_step1_idol_header(v_probe)
        if parsed is None or parsed.id != card_id:
            continue
        seen_ids.add(card_id)
        filler_cards.append((f"[{card_name}]", char_name))
        if len(filler_cards) >= 60:
            break
    assert len(filler_cards) == 60

    st_long = produce.ProduceState(run_id="t-step1-60", idol="葛城リーリヤ【Agitato】", plan="センス")
    for idx, (card_bracket, char_name) in enumerate(filler_cards, start=1):
        rep = produce.scout_scene(_live_step1_idol_view(card_bracket, char_name, ts=float(idx)), st_long)
        assert rep["recommendation"]["action"] == "prev_idol", (idx, card_bracket, char_name, rep)
        assert rep["planned_tap"]["label"] == "前のアイドル"
    assert st_long.setup_idol_steps == 60
    rep_found = produce.scout_scene(
        _live_step1_idol_view("[Agitato]", "葛城リーリヤ", include_next=True, ts=61.0),
        st_long,
    )
    assert rep_found["recommendation"]["action"] == "setup_next"
    assert rep_found["planned_tap"]["label"] == "次へ"

    # 3. Starting `"prev"` from an R card still reverses to `"next"` at the left boundary and stops safely.
    reverse_scenes = [
        _android_step1_idol_view("[初恋]", "篠澤広", ts=1.0),
        _android_step1_idol_view("[初恋]", "篠澤広", ts=2.0),  # settle wait 1
        _android_step1_idol_view("[初恋]", "篠澤広", ts=3.0),  # settle wait 2
        _android_step1_idol_view("[初恋]", "篠澤広", ts=4.0),  # left boundary -> reverse to next
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=5.0),
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=6.0),  # settle wait 1
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=7.0),  # settle wait 2
        _android_step1_idol_view("[極光]", "葛城リーリヤ", ts=8.0),  # right boundary -> exhausted
    ]
    r_rev = FakeProduceRun(
        reverse_scenes,
        args={"dry_run": "0", "idol": "葛城リーリヤ【Agitato】", "plan": "センス", "max_steps": "15"},
        data_dir=tmp_path,
    )
    summary_rev = asyncio.run(produce.produce_play(r_rev))
    assert "stopped safely: requested idol 「葛城リーリヤ【Agitato】」" in summary_rev
    assert "carousel_exhausted" in summary_rev
    assert [lbl for lbl, _, _ in r_rev.taps] == ["前のアイドル", "次のアイドル", "次のアイドル"]


def _live_step1_idol_view(
    card_bracket: str,
    char_name: str,
    *,
    include_tile: bool = True,
    include_next: bool = False,
    dy: float = 0.0,
    ts: float = 1.0,
) -> View:
    """Real `paused_step1_idol.jpg` / `20261218-072055` OCR + tile snapshot (no fake arrow buttons)."""
    els = [
        _el("text", "1.アイドル選択", 0.0278, 0.0271 + dy, 0.1981, 0.0208),
        _el("text", card_bracket, 0.8148, 0.0490 + dy, 0.1556, 0.0281),
        _el("text", char_name, 0.5389, 0.0760 + dy, 0.4296, 0.0458),
        _el("text", "親愛度", 0.7685, 0.1771 + dy, 0.0963, 0.0229),
        _el("text", "一覧", 0.0241, 0.5677 + dy, 0.1463, 0.0333),
        _el("button", "プラン ALL", 0.4574, 0.5698 + dy, 0.1778, 0.0281, state="dim"),
        _el("button", "特訓段階", 0.6574, 0.5698 + dy, 0.1926, 0.0281, state="dim"),
        _el("text", "育成情報", 0.1130, 0.8385 + dy, 0.1481, 0.0281),
        _el("button", "国 編成詳細", 0.7074, 0.8292 + dy, 0.2556, 0.0437, state="secondary"),
    ]
    if include_next:
        els.append(_el("button", "次へ", 0.3250, 0.8220 + dy, 0.3500, 0.0620, state="primary"))
    if include_tile:
        els.append(El("tile", (0.2056, 0.6094 + dy, 0.2389, 0.1781), "", tile_class="card"))
    return _view(*els, ts=ts)


def test_step1_idol_anchor_derived_carousel_real_live_frame(tmp_path: Path):
    """Live regression (`20261218-072055` / `paused_step1_idol.jpg`): no fake `次のアイドル`/`前のアイドル`
    buttons exist on real frames. `produce_play` must derive the next/prev card slot from detected
    toolbar + bottom-action (+ selected tile) anchors and step `[Agitato]` -> `【白線】` -> `次へ`."""
    v_with_tile = _live_step1_idol_view("[Agitato]", "葛城リーリヤ", include_tile=True, ts=1.0)
    pt_next = produce._step1_idol_carousel_point(v_with_tile, prev=False)
    pt_prev = produce._step1_idol_carousel_point(v_with_tile, prev=True)
    assert pt_next == pytest.approx((0.5281, 0.6895), abs=1e-3)
    assert pt_prev == pytest.approx((0.1220, 0.6895), abs=1e-3)

    # Without the detected selected tile, OCR anchors (`プラン ALL`, `一覧`, `育成情報`, `編成詳細`) still resolve cleanly.
    v_ocr_only = _live_step1_idol_view("[Agitato]", "葛城リーリヤ", include_tile=False, ts=1.0)
    pt_next_ocr = produce._step1_idol_carousel_point(v_ocr_only, prev=False)
    pt_prev_ocr = produce._step1_idol_carousel_point(v_ocr_only, prev=True)
    assert pt_next_ocr == pytest.approx((0.5463, 0.7037), abs=1e-3)
    assert pt_prev_ocr == pytest.approx((0.1338, 0.7037), abs=1e-3)

    # Shifted layout shifts the resolved points by the exact same delta (no hardcoded coordinates).
    v_shifted = _live_step1_idol_view("[Agitato]", "葛城リーリヤ", include_tile=False, dy=0.04, ts=1.0)
    pt_shifted = produce._step1_idol_carousel_point(v_shifted, prev=False)
    assert pt_shifted is not None
    assert pt_shifted[0] == pytest.approx(pt_next_ocr[0], abs=1e-3)
    assert pt_shifted[1] == pytest.approx(pt_next_ocr[1] + 0.04, abs=1e-3)

    # End-to-end `produce_play` through `_scout_live_scene` switches from `[Agitato]` to `葛城リーリヤ【白線】`.
    scenes = [
        _live_step1_idol_view("[Agitato]", "葛城リーリヤ", include_tile=True, ts=1.0),
        _live_step1_idol_view("[世界一可愛い私]", "藤田ことね", include_tile=False, ts=2.0),
        _live_step1_idol_view("[白線]", "葛城リーリヤ", include_tile=True, include_next=True, ts=3.0),
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=4.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "plan": "ロジック", "max_steps": "10"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert "carousel_exhausted" not in summary
    assert [lbl for lbl, _, _ in r.taps] == ["次のアイドル", "次のアイドル", "次へ"]
    assert r.taps[0][2] == pytest.approx((0.5281, 0.6895), abs=1e-3)
    assert r.taps[1][2] == pytest.approx((0.5463, 0.7037), abs=1e-3)


def test_step1_idol_missing_anchors_waits_without_false_exhaustion():
    """When carousel anchors are absent (transient OCR miss), wait without mutating carousel state
    or falsely declaring `carousel_exhausted`."""
    v_missing = _view(
        _el("text", "1.アイドル選択", 0.0278, 0.0271, 0.1981, 0.0208),
        _el("text", "[Agitato]", 0.8148, 0.0490, 0.1556, 0.0281),
        _el("text", "葛城リーリヤ", 0.5389, 0.0760, 0.4296, 0.0458),
        ts=1.0,
    )
    assert produce._step1_idol_carousel_point(v_missing, prev=False) is None
    assert produce._step1_idol_carousel_point(v_missing, prev=True) is None

    st = produce.ProduceState(run_id="t-step1-missing", idol="葛城リーリヤ【白線】")
    for tick in range(3):
        rep = produce.scout_scene(v_missing, st)
        assert rep["recommendation"]["action"] == "wait_idol"
        assert rep["planned_tap"] is None
        assert st.setup_idol_steps == 0
        assert st.setup_idol_last_key == ""
        assert st.setup_idol_reversed is False

    # Once anchors reappear, carousel stepping works normally on the very first step.
    v_ok = _live_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=4.0)
    rep_ok = produce.scout_scene(v_ok, st)
    assert rep_ok["recommendation"]["action"] == "next_idol"
    assert rep_ok["planned_tap"]["point"] == pytest.approx([0.5281, 0.6895], abs=1e-3)


def test_step1_idol_carousel_anchors_without_next_and_with_edge_tile():
    """Live regression (`20261219-081714` step 55, `[見て] 有村麻央`): when sparkles drop `次へ`,
    icon-prefixed `只一覧` / `国 編成詳細` + `プランALL` / `特訓段階` / `育成情報` must still resolve
    both `prev_idol` and `next_idol` cleanly—including when a left-edge strip tile or narrow `只一覧`
    box would otherwise push the first candidate out of bounds."""
    base_els = [
        _el("text", "1.アイドル選択", 0.0296, 0.0271, 0.1981, 0.0208),
        _el("text", "[見て]", 0.8148, 0.0490, 0.1556, 0.0281),
        _el("text", "有村麻央", 0.6704, 0.0760, 0.3019, 0.0469),
        _el("text", "親愛度", 0.7685, 0.1771, 0.0963, 0.0229),
        _el("text", "只一覧", 0.0185, 0.5656, 0.1481, 0.0323),
        _el("button", "プランALL", 0.4574, 0.5698, 0.1759, 0.0281, state="dim"),
        _el("button", "特訓段階", 0.6574, 0.5698, 0.1926, 0.0281, state="dim"),
        _el("button", "育成情報", 0.0333, 0.8292, 0.2593, 0.0437, state="secondary"),
        _el("button", "国 編成詳細", 0.7074, 0.8292, 0.2556, 0.0437, state="secondary"),
    ]
    v_no_next = _view(*base_els, ts=55.0)
    pt_prev = produce._step1_idol_carousel_point(v_no_next, prev=True)
    pt_next = produce._step1_idol_carousel_point(v_no_next, prev=False)
    assert pt_prev == pytest.approx((0.1296, 0.7020), abs=1e-3)
    assert pt_next == pytest.approx((0.5454, 0.7020), abs=1e-3)

    # Left-neighbor strip tile or left-shifted wide tile must NOT fail with `None`; falls back to OCR anchors.
    v_left_tile = _view(*base_els, El("tile", (0.0050, 0.6100, 0.1950, 0.1700), "", tile_class="card"), ts=55.0)
    assert produce._step1_idol_carousel_point(v_left_tile, prev=True) == pytest.approx(pt_prev, abs=1e-3)
    assert produce._step1_idol_carousel_point(v_left_tile, prev=False) == pytest.approx(pt_next, abs=1e-3)

    v_wide_tile = _view(*base_els, El("tile", (0.1200, 0.6100, 0.2600, 0.1700), "", tile_class="card"), ts=55.0)
    assert produce._step1_idol_carousel_point(v_wide_tile, prev=True) == pytest.approx(pt_prev, abs=1e-3)

    # Narrow `只一覧` box (`x <= 0.06`) falls back to `育成情報` for `prev`; dropping `プランALL` too
    # falls back to the midpoint of `育成情報` and `国 編成詳細` for `next`.
    v_narrow = _view(
        _el("text", "1.アイドル選択", 0.0296, 0.0271, 0.1981, 0.0208),
        _el("text", "[見て]", 0.8148, 0.0490, 0.1556, 0.0281),
        _el("text", "有村麻央", 0.6704, 0.0760, 0.3019, 0.0469),
        _el("text", "只一覧", 0.0185, 0.5656, 0.0500, 0.0323),
        _el("button", "特訓段階", 0.6574, 0.5698, 0.1926, 0.0281, state="dim"),
        _el("button", "育成情報", 0.0333, 0.8292, 0.2593, 0.0437, state="secondary"),
        _el("button", "国 編成詳細", 0.7074, 0.8292, 0.2556, 0.0437, state="secondary"),
        ts=55.0,
    )
    assert produce._step1_idol_carousel_point(v_narrow, prev=True) == pytest.approx((0.1241, 0.7020), abs=1e-3)
    assert produce._step1_idol_carousel_point(v_narrow, prev=False) == pytest.approx((0.4991, 0.7020), abs=1e-3)

    # End-to-end `scout_scene` while walking left toward `葛城リーリヤ【Agitato】` keeps stepping `prev_idol`.
    st = produce.ProduceState(
        run_id="t-step1-step55",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        setup_idol_dir="prev",
        setup_idol_steps=27,
    )
    rep = produce.scout_scene(v_left_tile, st)
    assert rep["recommendation"]["action"] == "prev_idol"
    assert rep["planned_tap"]["label"] == "前のアイドル"
    assert rep["planned_tap"]["point"] == pytest.approx(list(pt_prev), abs=1e-3)


def test_step1_idol_waits_for_3d_swap_animation_before_reversing(tmp_path: Path):
    """Live regression (`20261218-073217`): 3D idol swap animation takes ~2.5s, so the next poll
    still shows `i_card-kllj-3-022`. Must emit `wait_idol` instead of immediately reversing to
    `prev_idol`, then continue forward once `i_card-hume-3-000` appears and advance on `【白線】`."""
    st = produce.ProduceState(run_id="t-step1-swap-delay", idol="葛城リーリヤ【白線】", plan="ロジック")
    r1 = produce.scout_scene(_live_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=1.0), st)
    assert r1["recommendation"]["action"] == "next_idol"
    assert r1["planned_tap"]["label"] == "次のアイドル"

    # +1.46s: old idol still on screen during 3D swap -> wait_idol (do NOT flip to prev_idol).
    r2 = produce.scout_scene(_live_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=2.5), st)
    assert r2["recommendation"]["action"] == "wait_idol"
    assert r2["planned_tap"] is None
    assert st.setup_idol_dir == "next"
    assert st.setup_idol_reversed is False
    assert st.setup_idol_unchanged_streak == 1

    # +2.94s: `i_card-hume-3-000` now appears -> resets streak and continues stepping `next_idol`.
    r3 = produce.scout_scene(_live_step1_idol_view("[The Rolling Riceball]", "花海佑芽", ts=4.0), st)
    assert r3["recommendation"]["action"] == "next_idol"
    assert r3["planned_tap"]["label"] == "次のアイドル"
    assert st.setup_idol_unchanged_streak == 0

    # Target `葛城リーリヤ【白線】` (`i_card-kllj-3-000`) appears -> advances via `次へ`.
    r4 = produce.scout_scene(_live_step1_idol_view("[白線]", "葛城リーリヤ", include_next=True, ts=5.5), st)
    assert r4["recommendation"]["action"] == "setup_next"
    assert r4["planned_tap"]["label"] == "次へ"
    assert st.setup_idol_unchanged_streak == 0

    # End-to-end `produce_play` verification of the exact same sequence.
    scenes = [
        _live_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=1.0),
        _live_step1_idol_view("[Agitato]", "葛城リーリヤ", ts=2.5),  # mid-swap wait
        _live_step1_idol_view("[The Rolling Riceball]", "花海佑芽", ts=4.0),
        _live_step1_idol_view("[白線]", "葛城リーリヤ", include_next=True, ts=5.5),
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=7.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "plan": "ロジック", "max_steps": "10"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["次のアイドル", "次のアイドル", "次へ"]


def _another_ver_modal_view(decline_label: str = "×切り替えない", *, ts: float = 1.0) -> View:
    """Exact live OCR boxes from `20261218-075334` (`scene-005.png`) Another ver. switch modal."""
    return _view(
        _el("button", "E", 0.8389, 0.2927, 0.0778, 0.0615, state="dim"),
        _el("text", "20.0%", 0.6796, 0.3604, 0.087, 0.0177),
        _el("text", "100", 0.6815, 0.3344, 0.0963, 0.0271),
        _el("button", "プロデュースアイドル変更", 0.037, 0.4365, 0.7667, 0.049, state="dim"),
        _el("button", decline_label, 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "切り替える", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
        _el("text", "17イドル通", 0.0463, 0.0406, 0.1833, 0.0208),
        _el("text", "葛城リーリヤ", 0.5352, 0.0854, 0.4241, 0.049),
        _el("text", "新しく切り替え可能なプロデュースアイドルを入手して", 0.0685, 0.5135, 0.8352, 0.024),
        _el("text", "います。", 0.0648, 0.5344, 0.1278, 0.0271),
        _el("text", "切り替えますか?", 0.0722, 0.5604, 0.2667, 0.0208),
        _el("text", "ライブ楽曲が変更になります", 0.0704, 0.7688, 0.4741, 0.025),
        _el("text", "アナザーver.のプロデュースアイドルをプロデュース", 0.0704, 0.7927, 0.8222, 0.0229),
        _el("text", "する場合、プロデュースアイドルコミュは発生しません", 0.0722, 0.8156, 0.8333, 0.024),
        ts=ts,
    )


def test_setup_another_ver_idol_switch_modal_declines_and_proceeds(tmp_path: Path):
    """Live regression (`20261218-075334`): `プロデュースアイドル変更` Another ver. modal after
    `step1_idol` `次へ` must classify as `setup_wizard` (not `event_choice`) and tap `切り替えない`."""
    guard = ProduceGuard()
    for lbl in ("切り替えない", "×切り替えない", "X切り替えない", "メ切り替えない"):
        v = _another_ver_modal_view(lbl)
        assert produce.classify_produce_screen(v) == "setup_wizard"
        st = produce.ProduceState(run_id="t-another-ver", idol="葛城リーリヤ【白線】", plan="ロジック")
        rep = produce.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "setup_wizard"
        assert rep["parsed"]["step"] == "another_ver_modal"
        assert rep["recommendation"]["action"] == "dismiss_another_ver_modal"
        assert rep["planned_tap"]["label"] == lbl
        assert rep["planned_tap"]["point"] == pytest.approx([0.1259 + 0.3556 / 2, 0.875 + 0.0625 / 2])
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # End-to-end `produce_play`: `step1_idol` `次へ` -> Another ver. modal -> taps `×切り替えない`.
    scenes = [
        _live_step1_idol_view("[白線]", "葛城リーリヤ", include_next=True, ts=1.0),
        _another_ver_modal_view("×切り替えない", ts=2.0),
        _view(
            _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
            _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
            _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
            ts=3.0,
        ),
    ]
    r = FakeProduceRun(
        scenes,
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "plan": "ロジック", "max_steps": "10"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["次へ", "×切り替えない"]


def test_step3_memory_empty_preset_swipes_until_populated_or_exhausted():
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="t-step3-empty", dry_run=False, target_preset=None)

    # Empty preset 1/20 (`リセット` dimmed, empty `+` slots, no memory ranks) -> swipes to next preset.
    empty_step3 = _view(
        _el("button", "3.メモリー選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
        _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
        _el("button", "三1/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
        _el("button", "+", 0.25, 0.60, 0.08, 0.04, state="secondary"),
        _el("button", "+", 0.72, 0.60, 0.08, 0.04, state="secondary"),
        _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="dim"),
        _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
        _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="primary"),
    )
    rep1 = produce.scout_scene(empty_step3, state=st, guard=guard)
    assert rep1["parsed"]["empty_memory_preset"] is True
    assert rep1["recommendation"]["action"] == "next_setup_preset"
    assert rep1["recommendation"]["reason"] == "empty_preset"
    assert rep1["planned_tap"]["drag_to"] == list(produce.SETUP_PRESET_SWIPE_END)

    # Populated preset 2/20 (has `SS+` rank badge on memory slot) -> advances via `次へ`.
    populated_step3 = _view(
        _el("button", "3.メモリー選択", 0.0537, 0.0708, 0.2519, 0.0312, state="dim"),
        _el("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, state="dim"),
        _el("button", "三2/20", 0.0556, 0.5333, 0.1685, 0.0271, state="dim"),
        _el("text", "SS+", 0.52, 0.58, 0.06, 0.03),
        _el("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, state="secondary"),
        _el("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, state="secondary"),
        _el("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, state="primary"),
    )
    rep2 = produce.scout_scene(populated_step3, state=st, guard=guard)
    assert rep2["recommendation"]["action"] == "setup_next"
    assert rep2["planned_tap"]["label"] == "次へ"

    # Exhausted all presets with none populated -> falls back to advancing via `次へ`.
    st_exhausted = produce.ProduceState(
        run_id="t-step3-exhausted",
        dry_run=False,
        target_preset=None,
        setup_preset_cycles={"step3_memory": produce.SETUP_PRESET_MAX_CYCLES},
    )
    rep3 = produce.scout_scene(empty_step3, state=st_exhausted, guard=guard)
    assert rep3["recommendation"]["action"] == "setup_next"
    assert rep3["planned_tap"]["label"] == "次へ"


def test_android_week3_katsudo_pdrink_banner_and_drink_pick_fallback():
    """Live Android ADB Week 3 `活動支給` `Pドリンク獲得` reveal banner must always yield a safe planned_tap."""
    guard = produce.ProduceGuard()
    live_els = [
        _el("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, state="secondary"),
        _el("text", "活動支給", 0.1148, 0.0760, 0.1148, 0.0219),
        _el("text", "31/36", 0.4500, 0.0823, 0.1481, 0.0396),
        _el("text", "Y", 0.1481, 0.1031, 0.0519, 0.0375),
        _el("text", "3601", 0.5056, 0.1198, 0.1481, 0.0281),
        _el("text", "Pドリンク獲得", 0.3130, 0.5500, 0.3685, 0.0406),
        _el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
    ]

    # 1. Exact live `/api/scene` -> popup_reward targeting `Pドリンク獲得` banner.
    v_live = _view(*live_els)
    rep = produce.scout_scene(v_live, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "Pドリンク獲得"
    assert abs(rep["planned_tap"]["point"][0] - 0.49725) < 1e-3
    assert abs(rep["planned_tap"]["point"][1] - 0.5703) < 1e-3
    assert guard.check_tap(v_live, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Missing `活動支給` header (or non-活動支給 P-drink splash) -> popup_reward tapping banner.
    v_no_hdr = _view(*[e for e in live_els if e.text != "活動支給"])
    rep_nh = produce.scout_scene(v_no_hdr, guard=guard)
    assert rep_nh["screen"] == "popup_reward"
    assert rep_nh["planned_tap"] is not None
    assert rep_nh["planned_tap"]["label"] == "Pドリンク獲得"
    assert abs(rep_nh["planned_tap"]["point"][1] - 0.5703) < 1e-3
    assert guard.check_tap(v_no_hdr, rep_nh["planned_tap"]["label"], rep_nh["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Missing `31/36` or `300 審查基準` -> still popup_reward tapping banner.
    for drop_text in ("31/36", "300 審查基準"):
        v_part = _view(*[e for e in live_els if e.text != drop_text])
        rep_p = produce.scout_scene(v_part, guard=guard)
        assert rep_p["screen"] == "popup_reward"
        assert rep_p["planned_tap"] is not None
        assert rep_p["planned_tap"]["label"] == "Pドリンク獲得"
        assert guard.check_tap(v_part, rep_p["planned_tap"]["label"], rep_p["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Bare centered `Pドリンク獲得` banner with NO HUD at all -> defense-in-depth fallback in `drink_pick`.
    v_bare = _view(
        _el("text", "Pドリンク獲得", 0.3130, 0.5500, 0.3685, 0.0406),
        _el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
    )
    rep_b = produce.scout_scene(v_bare, guard=guard)
    assert rep_b["screen"] == "drink_pick"
    assert rep_b["recommendation"]["action"] == "open_drink_banner"
    assert rep_b["planned_tap"] is not None
    assert rep_b["planned_tap"]["label"] == "Pドリンク獲得"
    assert abs(rep_b["planned_tap"]["point"][0] - 0.49725) < 1e-3
    assert abs(rep_b["planned_tap"]["point"][1] - 0.5703) < 1e-3
    assert guard.check_tap(v_bare, rep_b["planned_tap"]["label"], rep_b["planned_tap"]["reason"])["decision"] == "allow"


def test_battle_pdrink_detail_modal_resume_taps_cancel_not_use():
    """When `produce-play` resumes mid-battle onto an open `Pドリンク詳細` modal (`X キャンセル` + `使う`,
    as captured on live Android Week 10 中間試験 T2), `scout_scene` must close it via `X キャンセル`
    so the next tick immediately hands off to `road.play_battle`."""
    guard = ProduceGuard()
    # Exact `/api/scene` payload from live Android `/tmp/midterm_t2_stuck.jpg`.
    v_modal = _view(
        _el("button", "Pドリンク詳細", 0.063, 0.6667, 0.8759, 0.0479, state="dim"),
        _el("button", "捨てる", 0.7463, 0.7302, 0.1574, 0.0323, state="dim"),
        _el("button", "初星水", 0.0963, 0.7354, 0.1611, 0.0906, state="secondary"),
        _el("button", "X キャンセル", 0.1463, 0.8823, 0.3352, 0.0563, state="secondary"),
        _el("button", "使う", 0.5185, 0.8833, 0.3352, 0.0583, state="primary"),
        _el("text", "初星水", 0.2704, 0.7354, 0.1296, 0.0302),
        _el("text", "スコア+10", 0.2759, 0.7792, 0.163, 0.0208),
        ts=1796970963.88,
    )
    rep = produce.scout_scene(v_modal, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["planned_tap"] is not None
    assert "キャンセル" in rep["planned_tap"]["label"]
    assert "使う" not in rep["planned_tap"]["label"]
    assert guard.check_tap(v_modal, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_to_state_cfg_matches_upcoming_exam_inputs():
    st = produce.ProduceState(
        run_id="t-cfg-w7", idol="葛城リーリヤ【Agitato】", week=7, stamina=11,
        max_stamina=40, stats={"vo": 250, "da": 320, "vi": 450},
    )
    cfg = st.to_state_cfg()
    assert cfg["stamina"] == 39 and cfg["max_stamina"] == 40
    assert "好調" in " ".join(cfg["events"].values())
    assert cfg["exam_kind"] == "midterm" and cfg["turn_count"] == 10
    assert cfg["stats"] == st.stats
    mid = produce.produce_master.exam_spec("midterm", idol=st.idol)
    assert cfg["mults"] == mid.score_mults(250, 320, 450)
    ranked = produce.produce_pick.rank_card_picks(cfg, ["気合十分！", "楽観的"], deals=16)
    assert ranked[0].candidate == "楽観的"
    assert st.to_state_cfg(lesson_week=3)["stats"] == st.stats


def test_to_state_cfg_agitato_w17_preserves_shortfall_and_explicit_challenge():
    st = produce.ProduceState(
        run_id="w17", idol="葛城リーリヤ【Agitato】", week=17, stamina=32, max_stamina=45,
        stats={"vo": 1361, "da": 928, "vi": 2422}, challenge_triggers={"every3": 1},
        setup_challenge_equipped=["初星名刺ケース（橙）"],
    )
    cfg = produce.produce_pick.normalize_state_cfg(st.to_state_cfg())
    assert cfg["stats"] == st.stats and cfg["stamina"] == 45
    assert cfg["mults"] == {"vo": 11.30, "da": 9.24, "vi": 19.85}
    assert cfg["turn_count"] == 12 and "turns" not in cfg
    assert cfg["challenge_triggers"] == {"every3": 1}
    assert cfg["challenge_items"] == ["初星名刺ケース（橙）"]
    observed = ["vi", "vi", "vi", "vo", "da", "vo", "da", "vi", "da", "vo", "vi", "vi"]
    assert produce.produce_pick.normalize_state_cfg(dict(st.to_state_cfg(), turns=observed))["turns"] == observed


def test_to_state_cfg_sparse_resume_uses_only_this_runs_valid_stats():
    st = produce.ProduceState(
        run_id="partial", week=17, stamina=2, max_stamina=45, stats={"vo": 1361, "da": 3186},
        history=[{"stats": {"da": 928}}, {"stats": {"da": 3186}}],
        items=["ガラスはつみ（橙）"],
    )
    st._accept_stat("vo", 4200)
    st._accept_stat("vo", 16)
    cfg = st.to_state_cfg()
    assert cfg["stats"] == {"vo": 1361, "da": 928, "vi": 100}
    assert cfg["stamina"] == 33 and cfg["max_stamina"] == 45
    assert "ガラスはつみ（橙）" in cfg["items"]
    assert cfg["challenge_items"] == []  # ordinary midterm reward
    assert st.stats == {"vo": 1361, "da": 3186}
    st.difficulty = "pro"
    assert st.to_state_cfg()["challenge_items"] == []


@pytest.mark.usefixtures("no_masterdata_snapping")  # made-up names
def test_run_battle_handoff_preserves_full_deck_and_signature_item(monkeypatch):
    """Fix 2: `_run_battle_handoff` never wipes a full deck on a partial read, union-preserves
    the idol's signature P-item (preferring `+`), and passes `state.items` inside `battle_spec`.
    """
    captured_specs: list[dict | None] = []
    next_result: dict = {}

    async def fake_play_battle(r, think, **kwargs):
        captured_specs.append(kwargs.get("battle_spec"))
        r.battle_result = dict(next_result)
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle)

    class _DummyRun:
        async def step(self, msg, level="info"):
            pass

    full_deck = [
        "ステップの基本", "ステップの基本", "視線の基本", "思考の基本",
        "タイミングの基本", "ステージングの基本", "眠気", "無自覚チャーム",
        "楽観的", "魅惑の視線", "国民的アイドル", "エキサイト",
    ]
    st = produce.ProduceState(
        run_id="t-handoff-preserve",
        idol="葛城リーリヤ【Agitato】",
        week=7,
        stamina=30,
        max_stamina=40,
        deck=list(full_deck),
        items=["天性の才能", "初星ブレス"],
    )

    # 1. Partial 5-card deck read + missed signature item in P-item tab must NOT wipe deck or drop `天性の才能`.
    next_result = {
        "drinks": [],
        "stamina": 22,
        "max_stamina": 40,
        "deck": full_deck[:5],
        "items": ["思い出のペンライト"],
    }
    asyncio.run(produce._run_battle_handoff(_DummyRun(), st, is_lesson=True))
    assert captured_specs[0] is not None
    assert "天性の才能" in captured_specs[0]["items"]
    assert len(st.deck) == 12
    assert st.deck == full_deck
    assert "天性の才能" in st.items
    assert "思い出のペンライト" in st.items

    # 2. Full deck read (>= len - 1) updates deck; upgraded `天性の才能+` replaces base `天性の才能`.
    updated_deck = [*full_deck[:-1], "エキサイト+"]
    next_result = {
        "drinks": [],
        "stamina": 18,
        "max_stamina": 40,
        "deck": updated_deck,
        "items": ["天性の才能+", "思い出のペンライト"],
    }
    asyncio.run(produce._run_battle_handoff(_DummyRun(), st, is_lesson=True))
    assert st.deck == updated_deck
    assert "天性の才能+" in st.items
    assert "天性の才能" not in st.items

    # 3. Subsequent read seeing un-upgraded `天性の才能` still preserves `天性の才能+`.
    next_result = {
        "drinks": [],
        "stamina": 16,
        "max_stamina": 40,
        "deck": updated_deck[:4],
        "items": ["天性の才能", "初星ブレス"],
    }
    asyncio.run(produce._run_battle_handoff(_DummyRun(), st, is_lesson=True))
    assert st.deck == updated_deck
    assert "天性の才能+" in st.items
    assert "天性の才能" not in st.items


def test_card_pick_two_step_preview_does_not_duplicate_add_card(tmp_path: Path):
    """Fix 3: 2-step `card_pick` preview taps must NOT call `state.add_card()` until confirm."""
    preview_tap_view = _view(
        _el("text", "スキルカード獲得", 0.25, 0.08, 0.50, 0.04),
        _el("tile", "気合十分！", 0.22, 0.64, 0.18, 0.10),
        _el("button", "受け取る", 0.32, 0.84, 0.36, 0.06, state="dim"),
        ts=100.0,
    )
    confirm_tap_view = _view(
        _el("text", "スキルカード獲得", 0.25, 0.08, 0.50, 0.04),
        _el("text", "気合十分！", 0.25, 0.40, 0.50, 0.04),
        _el("tile", "気合十分！", 0.22, 0.64, 0.18, 0.10),
        _el("button", "受け取る", 0.32, 0.84, 0.36, 0.06, state="primary"),
        ts=101.0,
    )
    done_view = _view(
        _el("text", "プロデュース完了", 0.2, 0.10),
        _el("text", "最終評価 A+", 0.2, 0.30),
        _el("text", "総合評価 12500", 0.2, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=102.0,
    )
    run = FakeProduceRun(
        [preview_tap_view, confirm_tap_view, done_view],
        args={"dry_run": "0", "deals": "8", "max_steps": "6"},
        data_dir=tmp_path / "card_pick_nodup",
    )
    asyncio.run(produce.produce_play(run))
    saved = json.loads(next((tmp_path / "card_pick_nodup" / "produce" / "runs").glob("*.json")).read_text())
    assert saved["deck"].count("気合十分！") == 1


def test_legend_sense_starter_deck_and_non_legend_preserved():
    """Fix 4: `初 レジェンド` センス seeds real Legend starter cards + idol signature card;
    non-Legend センス keeps `DEFAULT_STARTER_DECKS["センス"]`.
    """
    st_leg = produce.ProduceState(
        run_id="t-leg-starter",
        idol="葛城リーリヤ【Agitato】",
        difficulty="legend",
    )
    assert st_leg.plan == "センス"
    for card in ("ステップの基本", "視線の基本", "思考の基本", "タイミングの基本", "眠気", "無自覚チャーム"):
        assert card in st_leg.deck
    for old_card in ("表情の基本", "アピールの基本", "ポーズの基本"):
        assert old_card not in st_leg.deck

    st_non_leg = produce.ProduceState(
        run_id="t-non-leg-starter",
        plan="センス",
        difficulty="master",
    )
    assert "表情の基本" in st_non_leg.deck
    assert "アピールの基本" in st_non_leg.deck
    assert "ポーズの基本" in st_non_leg.deck


def test_week_schedule_two_tap_confirmation_resists_stat_ocr_flicker():
    """Fix 5: Once tap 1 highlights a lesson/activity on `week_schedule`, minor stat OCR flicker
    on the next frame must confirm that activity instead of flipping to a different lesson.
    """
    st = produce.ProduceState(
        run_id="t-wk-2tap",
        idol="葛城リーリヤ【Agitato】",
        week=7,
        stamina=32,
        max_stamina=40,
        stats={"vo": 350, "da": 350, "vi": 200},
    )
    frame1 = _view(
        _el("text", "中間試験まであと3週", 0.05, 0.04),
        _el("text", "体力 32/40", 0.65, 0.04),
        _el("text", "Vo 350", 0.10, 0.12),
        _el("text", "Da 350", 0.40, 0.12),
        _el("text", "Vi 200", 0.70, 0.12),
        _el("button", "Vo.レッスン", 0.10, 0.72, 0.24, 0.08),
        _el("button", "Da.レッスン", 0.38, 0.72, 0.24, 0.08),
        _el("button", "Vi.レッスン", 0.66, 0.72, 0.24, 0.08),
        ts=200.0,
    )
    rep1 = produce.scout_scene(frame1, st)
    assert rep1["screen"] == "week_schedule"
    assert rep1["recommendation"]["kind"] == "lesson"
    first_stat = rep1["recommendation"]["stat"]
    first_label = rep1["planned_tap"]["label"]
    # Vi (the top criterion) or Da (lowest vs its midterm criterion); the StatPlanner decides.
    assert first_stat in ("da", "vi")

    # Frame 2: stat OCR flickers so Da looks much lower than Vi, and `SELECT` badge is missed.
    frame2_flicker = _view(
        _el("text", "中間試験まであと3週", 0.05, 0.04),
        _el("text", "体力 32/40", 0.65, 0.04),
        _el("text", "Vo 600", 0.10, 0.12),
        _el("text", "Da 100", 0.40, 0.12),
        _el("text", "Vi 800", 0.70, 0.12),
        _el("button", "Vo.レッスン", 0.10, 0.72, 0.24, 0.08),
        _el("button", "Da.レッスン", 0.38, 0.72, 0.24, 0.08),
        _el("button", "Vi.レッスン", 0.66, 0.72, 0.24, 0.08),
        ts=201.0,
    )
    rep2 = produce.scout_scene(frame2_flicker, st)
    assert rep2["screen"] == "week_schedule"
    assert rep2["recommendation"]["kind"] == "confirm_selected"
    assert rep2["recommendation"]["stat"] == first_stat
    assert rep2["planned_tap"]["label"] == first_label

    # Explicit `state="selected"` on a tile also confirms directly without flipping.
    st_fresh = produce.ProduceState(run_id="t-wk-sel", week=7, stamina=32, max_stamina=40)
    frame_sel = _view(
        _el("text", "中間試験まであと3週", 0.05, 0.04),
        _el("text", "体力 32/40", 0.65, 0.04),
        _el("button", "Da.レッスン", 0.38, 0.72, 0.24, 0.08),
        _el("button", "Vi.レッスン", 0.66, 0.72, 0.24, 0.08, state="selected"),
        ts=202.0,
    )
    rep_sel = produce.scout_scene(frame_sel, st_fresh)
    assert rep_sel["recommendation"]["kind"] == "confirm_selected"
    assert rep_sel["planned_tap"]["label"] == "Vi.レッスン"


def test_generated_memory_detail_excludes_conversion_and_unverified_next(monkeypatch):
    """A generated memory can advance only on a verified control."""
    guard = ProduceGuard()

    for bad in ("メモリー変換", "メモリーー覧 / メモリ変換", "メモリー一覧", "メモリーー覧", "削除", "お気に入り"):
        assert produce._is_forbidden_result_button(bad) is True
    for ok in ("次へ", "完了", "ホームへ"):
        assert produce._is_forbidden_result_button(ok) is False

    # 1. Generated memory detail screen where OCR misses `次へ` and sees `メモリーー覧` + `再生成`.
    no_next_mem_detail = View(
        [
            El(kind="button", text="プロデュース", box=(0.132, 0.467, 0.367, 0.040), state=""),
            El(kind="button", text="ステージ", box=(0.504, 0.467, 0.367, 0.040), state=""),
            El(kind="icon", text="再生成", box=(0.111, 0.830, 0.126, 0.088), state=""),
            El(kind="text", text="メモリー獲得", box=(0.250, 0.050, 0.500, 0.040), state=""),
            El(kind="text", text="B+", box=(0.030, 0.019, 0.169, 0.083), state=""),
            El(kind="text", text="プロデュース履歴", box=(0.720, 0.389, 0.235, 0.026), state=""),
            El(kind="text", text="葛城リーリヤ", box=(0.163, 0.403, 0.287, 0.031), state=""),
            El(kind="text", text="獲得可能スキルカード", box=(0.061, 0.524, 0.335, 0.021), state=""),
            El(kind="text", text="アビリティ", box=(0.057, 0.714, 0.174, 0.027), state=""),
            El(kind="button", text="メモリーー覧", box=(0.726, 0.894, 0.183, 0.025), state=""),
        ],
        ts=2500.0,
    )
    st = produce.ProduceState(run_id="t-mem-detail-fallback", post_produce=True)
    rep = produce.scout_scene(no_next_mem_detail, st, guard=guard)
    assert rep["screen"] == "result"
    assert rep["recommendation"]["action"] == "wait_result"
    assert rep["parsed"]["needs_next"] and rep["planned_tap"] is None

    # 2. Live generated memory detail screen with `メモリー変換` + `メモリーー覧` + `次へ`:
    #    even if Rust `parse_result_screen` returns `メモリー変換` as `done_el`,
    #    `parse_result_screen` rejects it and picks the bottom `次へ` button instead.
    with_next_mem_detail = View(
        [
            El(kind="button", text="メモリー変換", box=(0.032, 0.327, 0.243, 0.038), state=""),
            El(kind="button", text="プロデュース", box=(0.132, 0.467, 0.367, 0.040), state=""),
            El(kind="button", text="ステージ", box=(0.504, 0.467, 0.367, 0.040), state=""),
            El(kind="icon", text="再生成", box=(0.111, 0.830, 0.126, 0.088), state=""),
            El(kind="button", text="次へ", box=(0.335, 0.877, 0.332, 0.058), state="primary"),
            El(kind="text", text="B+", box=(0.030, 0.019, 0.169, 0.083), state=""),
            El(kind="text", text="プロデュース履歴", box=(0.720, 0.389, 0.235, 0.026), state=""),
            El(kind="text", text="葛城リーリヤ", box=(0.163, 0.403, 0.287, 0.031), state=""),
            El(kind="text", text="獲得可能スキルカード", box=(0.061, 0.524, 0.335, 0.021), state=""),
            El(kind="text", text="アビリティ", box=(0.057, 0.714, 0.174, 0.027), state=""),
            El(kind="text", text="メモリーー覧", box=(0.726, 0.894, 0.183, 0.025), state=""),
        ],
        ts=2501.0,
    )
    real_mod = produce._rust.load()

    class _PoisonedRust:
        def __getattr__(self, name):
            return getattr(real_mod, name)

        def parse_result_screen(self, v):
            out = dict(real_mod.parse_result_screen(v))
            out["done_el"] = {"element_index": 0, "text": "メモリー変換"}
            return out

    monkeypatch.setattr(produce._rust, "load", lambda: _PoisonedRust())
    parsed = produce.parse_result_screen(with_next_mem_detail)
    assert parsed["done_el"] is not None
    assert parsed["done_el"].text == "次へ"
    rep2 = produce.scout_scene(with_next_mem_detail, st, guard=guard)
    assert rep2["planned_tap"]["label"] == "次へ"
    assert guard.check_tap(
        with_next_mem_detail,
        rep2["planned_tap"]["label"],
        rep2["planned_tap"]["reason"],
    )["decision"] == "allow"


def test_post_produce_friend_follow_modal_cancels_and_never_misclassifies_as_rental_picker():
    """Live regression right after `プロデュース完了`: the `フォロー確認` modal for the borrowed
    rental support card friend (`しょぼぼ`) contains `レンタル`, `サポートカード`, `PLv 90`,
    and `フォロー` text. It must classify as `setup_modal` (`フォロー確認`), NEVER as
    `setup_wizard` (`rental_picker`), tap `キャンセル` (NEVER `フォローする`), set
    `st.post_produce = True`, and pass `ProduceGuard.check_tap -> allow`.
    """
    guard = ProduceGuard()
    st = produce.ProduceState(run_id="test-post-produce-follow")
    live_follow_modal = _view(
        _el("dialog", "フォロー確認", 0.0611, 0.1417, 0.8778, 0.7688),
        _el("button", "フォロー確認", 0.063, 0.1417, 0.7222, 0.0458, state="dim"),
        _el("icon", "GRADE", 0.7315, 0.5656, 0.1296, 0.0958),
        _el("button", "13 国", 0.6074, 0.751, 0.287, 0.0917, state="secondary"),
        _el("button", "キャンセル", 0.1481, 0.8823, 0.3333, 0.0563, state="secondary"),
        _el("button", "フォローする", 0.5167, 0.8833, 0.3389, 0.0563, state="primary"),
        _el("text", "火香", 0.0, 0.0156, 0.2889, 0.0979),
        _el("text", "サポートカードをレンタルしたプロデーサーを", 0.0944, 0.2146, 0.6981, 0.0208),
        _el("text", "フォローしますか?", 0.0944, 0.2406, 0.287, 0.024),
        _el("text", "しよぼぼ", 0.1241, 0.4667, 0.1574, 0.0281),
        _el("text", "のんびり~", 0.1241, 0.501, 0.1019, 0.0187),
        _el("text", "PLv 90", 0.1037, 0.5531, 0.1296, 0.025),
        _el("text", "TOP500D", 0.5426, 0.5729, 0.1333, 0.025),
        _el("text", "合計ファン数", 0.1056, 0.5865, 0.1704, 0.0208),
        _el("text", "4562万人", 0.1037, 0.6073, 0.1759, 0.025),
        _el("text", "所属サークル", 0.1056, 0.6406, 0.1685, 0.0219),
        _el("text", "まじかる*すたー!", 0.1074, 0.6615, 0.3296, 0.0271),
        _el("text", "サポートカード", 0.2907, 0.726, 0.1907, 0.0208),
        _el("text", "メモリー", 0.6074, 0.726, 0.1, 0.0187),
        _el("text", "レンタル", 0.1056, 0.7833, 0.1352, 0.025),
        El(kind="tile", box=(0.6111, 0.7771, 0.1093, 0.0615), text="アイドルになります", tile_class="card"),
    )

    rep = produce.scout_scene(live_follow_modal, st, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"]["action"] == "dismiss_setup_modal"
    assert rep["recommendation"]["modal"] == "フォロー確認"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "キャンセル"
    assert "フォローする" not in rep["planned_tap"]["label"]
    assert st.post_produce is True
    assert guard.check_tap(
        live_follow_modal,
        rep["planned_tap"]["label"],
        rep["planned_tap"]["reason"],
    )["decision"] == "allow"

    # Variant with OCR-prefixed `× キャンセル` and dropped `フォロー確認` header still cancels safely.
    dropped_header = _view(
        *(
            _el("button", "× キャンセル", 0.1481, 0.8823, 0.3333, 0.0563, state="secondary")
            if e.text == "キャンセル"
            else e
            for e in live_follow_modal.elements
            if e.kind != "dialog" and e.text != "フォロー確認"
        )
    )
    rep_dropped = produce.scout_scene(
        dropped_header,
        produce.ProduceState(run_id="test-post-produce-follow-dropped"),
        guard=guard,
    )
    assert rep_dropped["screen"] == "setup_modal"
    assert rep_dropped["planned_tap"] is not None
    assert "キャンセル" in rep_dropped["planned_tap"]["label"]
    assert "フォロー" not in rep_dropped["planned_tap"]["label"]
    assert guard.check_tap(
        dropped_header,
        rep_dropped["planned_tap"]["label"],
        rep_dropped["planned_tap"]["reason"],
    )["decision"] == "allow"


def test_card_pick_ignores_bottom_bar_boost_ekisu_drink_tile():
    """Regression for Week 2 `葛城リーリヤ【Agitato】` card_pick loop where held P-drink
    `ブーストエキス` in the bottom HUD (`[0.1074, 0.94165]`, `class="drink"`) fuzzy-matched
    skill card `ブースト` (ratio 0.7273) and repeatedly opened `Pドリンク詳細`.
    """
    guard = ProduceGuard()
    card_pick_view = _view(
        _el("text", "受け取るスキルカードを選んでください。", 0.16, 0.49, 0.68, 0.03),
        El("tile", (0.14, 0.67, 0.20, 0.11), "ひと呼吸", "", False, "card"),
        El("tile", (0.40, 0.67, 0.20, 0.11), "飛躍+", "", False, "card"),
        El("tile", (0.66, 0.67, 0.20, 0.11), "成功への道筋", "", False, "card"),
        El("tile", (0.0648, 0.9083, 0.0852, 0.0667), "ブーストエキス", "", False, "drink"),
        _el("button", "受け取る", 0.52, 0.84, 0.34, 0.05, state="dim"),
        ts=7600.0,
    )
    cp = produce.parse_card_offers(card_pick_view)
    assert [c.name for c in cp.candidates] == ["ひと呼吸", "飛躍+", "成功への道筋"]

    st = produce.ProduceState(run_id="test-card-pick-boost-ekisu", week=2, stamina=33, max_stamina=36)
    rep = produce.scout_scene(card_pick_view, st, guard=guard)
    assert rep["screen"] == "card_pick"
    ranked_names = [r["candidate"] for r in rep["recommendation"]["ranked"]]
    assert "ブースト" not in ranked_names
    assert set(ranked_names) == {"ひと呼吸", "飛躍+", "成功への道筋"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] in ("ひと呼吸", "飛躍+", "成功への道筋")
    assert rep["planned_tap"]["label"] != "ブーストエキス"
    assert rep["planned_tap"]["point"][1] < 0.88

    # Even if `ブーストエキス` appeared mid-screen without `tile_class`, cross-catalog
    # filtering prevents it from substring-matching `ブースト`.
    no_class_view = _view(
        _el("text", "受け取るスキルカードを選んでください。", 0.16, 0.49, 0.68, 0.03),
        _el("text", "ブーストエキス", 0.10, 0.56, 0.28, 0.04),
        El("tile", (0.14, 0.67, 0.20, 0.11), "ひと呼吸", "", False, "card"),
        El("tile", (0.40, 0.67, 0.20, 0.11), "飛躍+", "", False, "card"),
        El("tile", (0.66, 0.67, 0.20, 0.11), "成功への道筋", "", False, "card"),
        _el("button", "受け取る", 0.52, 0.84, 0.34, 0.05, state="dim"),
        ts=7601.0,
    )
    cp2 = produce.parse_card_offers(no_class_view)
    assert [c.name for c in cp2.candidates] == ["ひと呼吸", "飛躍+", "成功への道筋"]


def test_android_week5_consult_dimmed_exit_button_plans_exit_tap_and_passes_guard():
    """Live Android ADB Week 5 `相談` regression: after spending down to 18 P-points on
    `パワフル漢方ドリンク`, the post-purchase fanfare overlay scrim dims `×終了` to `state="dim"`.
    `parse_consult_screen` / `scout_scene` must still find `×終了` and pass `ProduceGuard`.
    """
    live_view = _view(
        _el("button", "相談", 0.0704, 0.0688, 0.2093, 0.0865, state="secondary"),
        _el("button", "300 審查基準", 0.7222, 0.0688, 0.2093, 0.0865, state="secondary"),
        _el("button", "ザパワフル漢方ドリンク", 0.1259, 0.6521, 0.7481, 0.0417, state="primary"),
        _el(
            "button",
            "山札か捨札にあるアイドル固有スキルカード1枚を 手札に移動 消費体力減少3ターン",
            0.1222,
            0.6937,
            0.7593,
            0.0969,
            state="secondary",
        ),
        _el("button", "リフレッシュ", 0.05, 0.8385, 0.2407, 0.0333, state="secondary"),
        _el("button", "交換する", 0.3407, 0.8271, 0.3185, 0.0583, state="dim"),
        _el("button", "×終了", 0.7963, 0.8271, 0.2037, 0.0573, state="dim"),
        _el("text", "23/36", 0.45, 0.0875, 0.1463, 0.0292),
        _el("text", "18", 0.5352, 0.1198, 0.0685, 0.0292),
        _el("text", "パワフル漢方ドリンク", 0.2963, 0.1812, 0.3704, 0.024),
        _el("text", "山札か捨札にあるアイドル固有スキル", 0.2981, 0.2177, 0.5407, 0.0208),
        _el("text", "カード1枚を手札に移動", 0.2907, 0.2417, 0.3519, 0.026),
        _el("text", "消费体力減少3夕ーン", 0.3574, 0.2698, 0.3074, 0.024),
        _el("text", "SALE", 0.1556, 0.6333, 0.0759, 0.0177),
        _el("text", "あと1回", 0.1111, 0.8146, 0.1241, 0.025),
        _el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
        El("tile", (0.0889, 0.1823, 0.1944, 0.1094), "パワフル漢方ドリンク", "", False, "drink"),
        El("tile", (0.7204, 0.4083, 0.1704, 0.0938), "静かな意志", "", False, "card"),
        El("tile", (0.1074, 0.4073, 0.1722, 0.0938), "", "", False, "card"),
        ts=7650.0,
    )
    st = produce.ProduceState(run_id="t-android-consult-exit", plan="センス", p_points=18)
    guard = produce.ProduceGuard()
    rep = produce.scout_scene(live_view, st, guard=guard, deals=8)

    assert rep["screen"] == "consult"
    assert rep["parsed"]["p_points"] == 18
    assert rep["parsed"]["can_exit"] is True
    assert rep["recommendation"]["best"]["kind"] == "exit"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "×終了"
    assert rep["planned_tap"]["point"] == pytest.approx([0.89815, 0.85575], abs=1e-4)

    audit = guard.check_tap(live_view, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"
    assert audit["in_consult_shop"] is True


def test_tokubetsu_shido_stops_at_untyped_confirmation(tmp_path: Path):
    """A price-only modal cannot debit even the correct, selected master option."""
    from gk.exam import compiler

    hub_unselected = _view(
        _el("button", "特别指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        _el("text", "カスタマイズするスキルカードを1つ選んでください", 0.107, 0.292, 0.787, 0.021),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ+", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "アピールの基本", "", False, "card"),
        El("tile", (0.60, 0.45, 0.19, 0.10), "ポーズの基本", "", False, "card"),
        _el("button", "カスタマイズ", 0.36, 0.82, 0.34, 0.06, state="dim"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8000.0,
    )
    hub_selected = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        _el("text", "ファンサ+", 0.30, 0.18, 0.30, 0.04),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ+", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "アピールの基本", "", False, "card"),
        El("tile", (0.60, 0.45, 0.19, 0.10), "ポーズの基本", "", False, "card"),
        _el("button", "→カスタマイズ", 0.36, 0.82, 0.34, 0.06, state="primary"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8001.0,
    )
    # Determine which option rank_customs prefers for ファンサ+ on the Sense deck.
    probe_st = produce.ProduceState(run_id="probe", plan="センス", p_points=200)
    probe_st.deck += ["ファンサ+", "アピールの基本", "ポーズの基本"]
    picker_unselected = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        _el("text", "ファンサ+", 0.15, 0.18, 0.35, 0.04),
        _el("button", "好調追加", 0.10, 0.43, 0.55, 0.07, state="secondary"),
        _el("text", "P 70", 0.72, 0.45, 0.16, 0.03),
        _el("button", "絶好調追加", 0.10, 0.53, 0.55, 0.07, state="secondary"),
        _el("text", "P 70", 0.72, 0.55, 0.16, 0.03),
        _el("button", "パラメータ+", 0.10, 0.63, 0.55, 0.07, state="secondary"),
        _el("text", "P 40", 0.72, 0.65, 0.16, 0.03),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, state="dim"),
        ts=8002.0,
    )
    probe_rep = produce.scout_scene(picker_unselected, probe_st, deals=8)
    best_opt_1 = probe_rep["planned_tap"]["label"]
    best_cost_1 = int(probe_rep["recommendation"]["best"]["cost"])
    rem_p_1 = 200 - best_cost_1

    picker_selected = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        _el("text", "ファンサ+", 0.15, 0.18, 0.35, 0.04),
        _el("button", "好調追加", 0.10, 0.43, 0.55, 0.07, state="primary" if best_opt_1 == "好調追加" else "secondary"),
        _el("text", "P 70", 0.72, 0.45, 0.16, 0.03),
        _el("button", "絶好調追加", 0.10, 0.53, 0.55, 0.07, state="primary" if best_opt_1 == "絶好調追加" else "secondary"),
        _el("text", "P 70", 0.72, 0.55, 0.16, 0.03),
        _el("button", "パラメータ+", 0.10, 0.63, 0.55, 0.07, state="primary" if best_opt_1 == "パラメータ+" else "secondary"),
        _el("text", "P 40", 0.72, 0.65, 0.16, 0.03),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, state="primary"),
        ts=8003.0,
    )
    confirm_modal_1 = _view(
        _el("dialog", "スキルカードカスタマイズ確認", 0.10, 0.62, 0.80, 0.05),
        _el("text", f"Pポイントを{best_cost_1}消費してカスタマイズしますか？", 0.10, 0.72, 0.80, 0.04),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, state="primary"),
        ts=8004.0,
    )

    run = FakeProduceRun(
        [hub_unselected, hub_selected, picker_unselected, picker_selected, confirm_modal_1],
        args={"dry_run": "0", "plan": "センス", "deals": "8", "max_steps": "5"},
        data_dir=tmp_path / "toku_e2e",
    )
    asyncio.run(produce.produce_play(run))
    assert [lbl for lbl, _, _ in run.taps] == ["ファンサ+", "→カスタマイズ", best_opt_1, "カスタマイズする"]
    saved_path = next((tmp_path / "toku_e2e" / "produce" / "runs").glob("*.json"))
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert not saved["custom_cards"] and saved["p_points"] == 200
    assert all(a["decision"] == "allow" for a in saved["guard_audit"])

    # Separately verify persistence and second-level ranking from an existing record.
    probe_st_2 = produce.ProduceState(
        run_id="probe2",
        plan="センス",
        p_points=rem_p_1,
        custom_cards={"ファンサ+": dict(probe_rep["recommendation"]["best"]["variant"])},
    )
    probe_st_2.deck = probe_st.deck.copy()
    picker_unselected_2 = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", f"所持Pポイント {rem_p_1}", 0.52, 0.08, 0.35, 0.03),
        _el("text", "ファンサ+", 0.15, 0.18, 0.35, 0.04),
        _el("button", "好調追加", 0.10, 0.43, 0.55, 0.07, state="secondary"),
        _el("text", "P 70", 0.72, 0.45, 0.16, 0.03),
        _el("button", "絶好調追加", 0.10, 0.53, 0.55, 0.07, state="secondary"),
        _el("text", "P 70", 0.72, 0.55, 0.16, 0.03),
        _el("button", "パラメータ+", 0.10, 0.63, 0.55, 0.07, state="secondary"),
        _el("text", "P 40", 0.72, 0.65, 0.16, 0.03),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, state="dim"),
        ts=8007.0,
    )
    # Single-use effects from the first pick are disabled on the next visit to the picker.
    if best_opt_1.endswith("追加"):
        picker_unselected_2.find(best_opt_1).state = "dim"
    probe_rep_2 = produce.scout_scene(picker_unselected_2, probe_st_2, deals=8)
    assert probe_rep_2["planned_tap"]["label"] != best_opt_1 or not best_opt_1.endswith("追加")
    restored = produce.ProduceState.from_dict(probe_st_2.to_dict())
    assert restored.custom_cards == probe_st_2.custom_cards
    cfg = restored.to_state_cfg()
    assert "ファンサ+" in cfg["custom"]
    compiled = compiler.compile_stage(cfg)
    assert "ファンサ+" in compiled["rules"]["custom"]
    assert compiled["rules"]["partial"] == []


def test_tokubetsu_shido_waits_on_stale_and_partial_rows():
    """A settling hub or incomplete picker never excludes a card or authorizes leaving."""
    hub_dim_after_tap = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 150", 0.52, 0.08, 0.35, 0.03),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ+", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "前途洋々+", "", False, "card"),
        _el("button", "カスタマイズ", 0.36, 0.82, 0.34, 0.06, state="dim"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8100.0,
    )
    st = produce.ProduceState(
        run_id="t-toku-stuck",
        plan="センス",
        p_points=150,
        deck=["ファンサ+", "前途洋々+"],
    )
    st.tokubetsu_selected_slot = produce._slot_key((0.195, 0.50))
    st.tokubetsu_target_card = "ファンサ+"
    rep1 = produce.scout_scene(hub_dim_after_tap, st, deals=8)
    assert not st.tokubetsu_tried_slots and rep1["planned_tap"] is None

    # Two rows of three and a conflicting price are inconclusive even on a low balance.
    picker_unaffordable = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 30", 0.52, 0.08, 0.35, 0.03),
        _el("text", "前途洋々+", 0.15, 0.18, 0.35, 0.04),
        _el("button", "パラメータ+11", 0.10, 0.43, 0.55, 0.07, state="secondary"),
        _el("text", "P 40", 0.72, 0.45, 0.16, 0.03),
        _el("button", "元気+13", 0.10, 0.53, 0.55, 0.07, state="secondary"),
        _el("text", "P 70", 0.72, 0.55, 0.16, 0.03),
        _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, state="secondary"),
        _el("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, state="dim"),
        ts=8101.0,
    )
    st.tokubetsu_selected_slot = produce._slot_key((0.445, 0.50))
    st.tokubetsu_target_card = "前途洋々+"
    rep_cancel = produce.scout_scene(picker_unaffordable, st, deals=8)
    assert rep_cancel["planned_tap"] is None and not st.tokubetsu_tried_slots

    # A new, complete hub can establish unaffordability.
    st.clear_consult_visit()
    hub_low_p = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 10", 0.52, 0.08, 0.35, 0.03),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ+", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "前途洋々+", "", False, "card"),
        _el("button", "カスタマイズ", 0.36, 0.82, 0.34, 0.06, state="dim"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8102.0,
    )
    rep_exit = produce.scout_scene(hub_low_p, st, deals=8)
    assert rep_exit["recommendation"]["best"]["kind"] == "exit"
    assert rep_exit["planned_tap"]["label"] == "×終了"

    # 4. clear_consult_visit resets all tokubetsu_* per-visit fields.
    st.tokubetsu_customize_count = 2
    st.tokubetsu_target_card = "ファンサ+"
    st.tokubetsu_target_option = "パラメータ+"
    st.clear_consult_visit()
    assert st.tokubetsu_customize_count == 0
    assert st.tokubetsu_tried_slots == []
    assert st.tokubetsu_target_card is None
    assert st.tokubetsu_target_option is None


def test_tokubetsu_shido_compares_upgrade_vs_customize_delta():
    """When `強化` is active and affordable on 特別指導 hub, compare `rank_upgrades` vs `rank_customs`."""
    # Case A: No customizable card is available (only unupgraded base cards) -> chooses `スキルカードを強化`.
    hub_upgrade_wins = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "アピールの基本", "", False, "card"),
        _el("button", "スキルカードを強化", 0.05, 0.76, 0.32, 0.05, state="secondary"),
        _el("text", "P 100", 0.12, 0.815, 0.15, 0.025),
        _el("button", "カスタマイズ", 0.38, 0.82, 0.32, 0.06, state="dim"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8200.0,
    )
    st_a = produce.ProduceState(run_id="t-toku-up", plan="センス", p_points=200, deck=["ファンサ", "アピールの基本"])
    rep_a = produce.scout_scene(hub_upgrade_wins, st_a, deals=8)
    assert rep_a["screen"] == "consult"
    assert rep_a["recommendation"]["best"]["kind"] == "upgrade"
    assert rep_a["planned_tap"]["label"] == "スキルカードを強化"

    # Case B: `ファンサ+` customization (+66.4) beats upgrading starter cards (+27.9) -> selects `ファンサ+`.
    hub_custom_wins = _view(
        _el("button", "特別指導", 0.044, 0.019, 0.222, 0.092, state="secondary"),
        _el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        El("tile", (0.10, 0.45, 0.19, 0.10), "ファンサ+", "", False, "card"),
        El("tile", (0.35, 0.45, 0.19, 0.10), "視線の基本", "", False, "card"),
        _el("button", "スキルカードを強化", 0.05, 0.76, 0.32, 0.05, state="secondary"),
        _el("text", "P 100", 0.12, 0.815, 0.15, 0.025),
        _el("button", "カスタマイズ", 0.38, 0.82, 0.32, 0.06, state="dim"),
        _el("button", "×終了", 0.76, 0.82, 0.20, 0.06, state="secondary"),
        ts=8201.0,
    )
    st_b = produce.ProduceState(run_id="t-toku-cust", plan="センス", p_points=200)
    st_b.add_card("ファンサ+")
    rep_b = produce.scout_scene(hub_custom_wins, st_b, deals=8)
    assert rep_b["screen"] == "consult"
    assert rep_b["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep_b["planned_tap"]["label"] == "ファンサ+"


def test_recommend_challenge_p_items_exposed_to_python():
    from gk.exam import produce_master
    assert produce_master.recommend_challenge_p_items("葛城リーリヤ【Agitato】") == [
        "メイクアップミラー",
        "はつぼし手鏡（紫）",
        "初星名刺ケース（橙）",
    ]
    other = produce_master.recommend_challenge_p_items("月村手毬")
    assert len(other) == 3
    assert all(isinstance(x, str) and x for x in other)

    fallback = produce_master.recommend_challenge_p_items(
        "",
        plan="ロジック",
        specialty="好印象",
        family="review",
        primary_stat="vo",
    )
    assert fallback == ["ボイスレコーダー", "初星チャーム（黄）", "初星名刺ケース（白）"]


def test_formation_detail_overlay_classifies_setup_modal_and_taps_back():
    """Live `編成詳細` overlay (`プロデュース開始時から所持`) must NOT misclassify as `step4_confirm`."""
    guard = produce.ProduceGuard()
    st = produce.ProduceState(run_id="t-formation-detail", scenario="hajime", difficulty="legend", dry_run=False)
    live_payload = {
        "ms": 247,
        "size": [540, 960],
        "misses": 3,
        "elements": [
            {"kind": "button", "box": [0.7704, 0.0833, 0.1667, 0.0292], "text": "獲得ガイド", "score": 0.956, "fill": [121, 202, 13], "state": "dim"},
            {"kind": "text", "box": [0.0722, 0.076, 0.1667, 0.0323], "text": "編成詳細", "score": 0.995},
            {"kind": "text", "box": [0.2852, 0.1365, 0.3111, 0.0312], "text": "タイミングの基本", "score": 0.995},
            {"kind": "text", "box": [0.2222, 0.15, 0.0259, 0.0156], "text": "5", "score": 0.994},
            {"kind": "text", "box": [0.337, 0.1708, 0.1519, 0.0281], "text": "元気+5", "score": 0.972},
            {"kind": "text", "box": [0.3389, 0.1938, 0.2333, 0.025], "text": "絶好調1タン", "score": 0.887},
            {"kind": "text", "box": [0.2833, 0.2177, 0.1889, 0.024], "text": "レッスン中1回", "score": 0.891},
            {"kind": "text", "box": [0.1185, 0.2625, 0.1185, 0.0219], "text": "強化確認", "score": 0.971},
            {"kind": "text", "box": [0.063, 0.3531, 0.4852, 0.0271], "text": "プロデュース開始時から所持", "score": 0.955},
            {"kind": "text", "box": [0.0574, 0.3844, 0.0537, 0.024], "text": "10", "score": 0.979},
            {"kind": "text", "box": [0.7685, 0.4354, 0.0315, 0.0135], "text": "0", "score": 0.593},
            {"kind": "text", "box": [0.063, 0.5604, 0.337, 0.0302], "text": "プデス中獲得", "score": 0.981},
            {"kind": "text", "box": [0.0741, 0.776, 0.3667, 0.0271], "text": "スドスッチ設定", "score": 0.829},
            {"kind": "text", "box": [0.087, 0.8417, 0.2463, 0.024], "text": "カード/アイテム", "score": 0.911},
            {"kind": "text", "box": [0.4111, 0.8406, 0.1778, 0.025], "text": "アビリティ", "score": 0.976},
            {"kind": "text", "box": [0.7204, 0.8406, 0.1407, 0.026], "text": "イベント", "score": 0.958},
            {"kind": "icon", "box": [0.0704, 0.9271, 0.0815, 0.0458], "text": "back", "score": 0.94},
        ],
    }
    rep = produce.scout_scene(live_payload, state=st, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["screen_info"]["cues"] == ["編成詳細"]
    assert rep["recommendation"] == {"action": "dismiss_setup_modal", "modal": "編成詳細"}
    assert rep["planned_tap"]["label"] == "戻る"
    assert rep["planned_tap"]["point"] == pytest.approx([0.1112, 0.95], abs=1e-3)
    assert guard.check_tap(live_payload, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_update_from_week_rejects_one_off_stat_drop():
    # Live run 20261211-115758: week_schedule HUD read Vi 938 -> 16 (steps 167-203) while the real stat stayed 938+.
    st = produce.ProduceState(run_id="t-stat-drop", idol="葛城リーリヤ【Agitato】")
    st.stats.update({"vo": 767, "da": 356, "vi": 938})

    def ws(vi: int) -> produce.WeekStatus:
        return produce.WeekStatus(stats={"vo": 767, "da": 356, "vi": vi})

    st.update_from_week(ws(16))
    assert st.stats["vi"] == 938  # a lone drop is OCR noise
    st.update_from_week(ws(1284))
    assert st.stats["vi"] == 1284 and not st.stats_suspect
    st.update_from_week(ws(17))
    st.update_from_week(ws(1300))  # the glitch did not repeat: the suspect is cleared
    st.update_from_week(ws(17))
    assert st.stats["vi"] == 1300
    st.update_from_week(ws(17))  # 2 consecutive drops still held (DOWN_CONFIRM_READS = 3)
    assert st.stats["vi"] == 1300
    st.update_from_week(ws(17))  # 3 consecutive lower reads confirm the drop
    assert st.stats["vi"] == 17


def test_rest_weeks_feed_rests_left_and_battle_utility_round_trips():
    """A confirmed 休む tile is counted once per week (persisted), `rests_left` reaches the week
    recommender, and a `battle_utility` dict set on a sim state survives copies (the road mirror)."""
    from gk.exam import sim

    st = produce.ProduceState(run_id="t-rest", week=5, stamina=8, max_stamina=40)
    full = st.rests_left()
    assert full >= 1
    frame = _view(
        _el("text", "中間試験まであと5週", 0.05, 0.04),
        _el("text", "体力 8/40", 0.65, 0.04),
        _el("button", "Vo.レッスン", 0.10, 0.72, 0.24, 0.08),
        _el("button", "休む", 0.66, 0.72, 0.24, 0.08, state="selected"),
    )
    rep = produce.scout_scene(frame, st)
    assert rep["recommendation"]["kind"] == "confirm_selected"
    produce.scout_scene(frame, st)  # a repeated confirm in the same week counts once
    assert st.rest_weeks == [st.week]
    assert st.rests_left() == full - 1
    restored = produce.ProduceState.from_dict(json.loads(json.dumps(st.to_dict())))
    assert restored.rest_weeks == st.rest_weeks
    ws = produce.parse_week_status(frame)
    assert ws.to_status_dict(st)["rests_left"] == full - 1

    util = produce_pick.battle_utility_for_week(12, is_lesson=True, stamina=10, max_stamina=36, rests_left=1)
    s = sim.new_state([], [1.0] * 8, 20, __import__("random").Random(0), start=False)
    assert sim.battle_utility(s) is None
    sim.set_battle_utility(s, util)
    got = sim.battle_utility(s.copy())
    assert got is not None and got["kind"] == "lesson"
    assert got["hp_weight"] == util["hp_weight"] and got["drink_weight"] == util["drink_weight"]
    assert got["lesson_eval"] == util["lesson_eval"]
    sim.set_battle_utility(s, None)
    assert sim.battle_utility(s) is None


_CHALLENGE_ITEMS = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]


def test_challenge_triggers_count_cards_and_school_weeks_and_round_trip():
    st = produce.ProduceState(run_id="t-chal", idol="月村手毬", week=3)
    st.setup_challenge_equipped = list(_CHALLENGE_ITEMS)
    assert st.rival_mult() == 1.0
    st.deck = ["アピールの基本"] * 15
    for _ in range(3):  # 16, 17, 18 cards: the 17-card item fires on the last two, the 3-card one on the third
        st.deck.append("アピールの基本")
        st.note_card_acquired()
    assert st.challenge_triggers["cards_acquired"] == 3
    assert (st.challenge_triggers["slot1"], st.challenge_triggers["every3"]) == (2, 1)
    st.note_rest("class")
    st.note_rest("class")  # a repeated confirm in the same week counts once
    assert st.challenge_triggers["school_end"] == 1
    assert st.rival_mult() == pytest.approx(1.0 + 0.08 * 2 + 0.15 + 0.08)
    restored = produce.ProduceState.from_dict(json.loads(json.dumps(st.to_dict())))
    assert restored.challenge_triggers == st.challenge_triggers and restored.school_weeks == st.school_weeks
    # caps: 5 / 3 / 5 triggers -> +125 %
    for wk in range(4, 12):
        st.week = wk
        st.note_rest("class")
    for _ in range(40):
        st.deck.append("アピールの基本")
        st.note_card_acquired()
    assert st.rival_mult() == pytest.approx(2.25)
    # no Challenge items outside Legend: no boost
    st.difficulty = "regular"
    assert st.rival_mult() == 1.0


def test_exam_pass_line_follows_the_challenge_rival_boost(monkeypatch):
    from gk.agent import road
    from gk.exam import produce_master

    captured: list[dict] = []

    async def fake_play_battle(r, budget=2.0, **kw):
        captured.append(kw["battle_spec"])
        return "OK"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)
    st = produce.ProduceState(run_id="t-pass", idol="月村手毬", week=10, stamina=30, max_stamina=40)
    st.setup_challenge_equipped = list(_CHALLENGE_ITEMS)
    st.challenge_triggers = {"cards_acquired": 9, "slot1": 3, "school_end": 2, "every3": 3}
    mult = 1.0 + 0.08 * 3 + 0.15 * 2 + 0.08 * 3
    frame = _view(
        _el("text", "中間試験", 0.05, 0.02),
        _el("text", "1st 1200Pt", 0.35, 0.08),
        _el("button", "SKIP", 0.85, 0.58),
    )
    asyncio.run(produce._run_battle_handoff(FakeProduceRun([frame]), st, think=0.5, view=frame))
    espec = produce_master.exam_spec("midterm", idol="月村手毬")
    got = captured[-1]
    base = espec.target_score(espec.rank_threshold)
    assert got["rival_mult"] == pytest.approx(mult, abs=1e-4)
    assert got["pass_target_base"] == base
    assert got["pass_target_score"] == int(base * mult + 0.5) > base
    assert got["target_score"] == int(espec.target_score(1) * mult + 0.5)
    assert got["battle_utility"]["fail_score"] == got["pass_target_score"]
    r3 = next(rv for rv in got["rivals"] if rv.get("place") == espec.rank_threshold)
    base_r3 = next(rv for rv in espec.rivals if rv.get("place") == espec.rank_threshold)
    assert r3["max"] == int(base_r3["max"] * mult + 0.5)


def _schedule_pair(week: int, kind: str, *, sp=False):
    return [
        {"screen": "week_schedule", "week": week, "planned_tap": {"label": kind},
         "recommendation": {"kind": kind, "action": {"kind": kind, "stat": "vi", "sp": sp}}},
        {"screen": "week_schedule", "week": week, "planned_tap": {"label": "SELECT"},
         "recommendation": {"kind": "confirm_selected"}},
    ]


def test_lesson_resume_after_stopped_download_requires_matching_run(tmp_path, monkeypatch):
    async def battle(r, think, **kw):
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", battle)
    prior = produce.ProduceState(run_id="prior", week=12, idol="葛城リーリヤ【Agitato】", dry_run=False, status="stopped",
                                 stamina=45, max_stamina=45, setup_challenge_equipped=_CHALLENGE_ITEMS,
                                 history=[*_schedule_pair(12, "lesson"), {"screen": "unknown"}])
    produce.save_run(tmp_path, prior)
    r = FakeProduceRun([], data_dir=tmp_path)
    for idol, age, expected in [("葛城リーリヤ【Agitato】", 58, True), ("葛城リーリヤ【Agitato】", 3600, False), ("月村手毬", 58, False)]:
        st = produce.ProduceState(run_id="new", idol=idol, dry_run=False, started_at=prior.updated_at + age,
                                  history=[{"screen": "event_choice"}, {"screen": "unknown"},
                                           {"screen": "lesson_or_exam"}])
        asyncio.run(produce._run_battle_handoff(r, st, is_lesson=True, clear_score=45))
        spec = st.last_battle_spec
        if expected:
            assert (st.week, spec["clear_score"], spec["perfect_score"]) == (12, 155, 330)
            assert (spec["stamina"], spec["max_stamina"], spec["turn_type"]) == (45, 45, "vi")
        else:
            assert st.week == 1 and "tier" not in spec and "perfect_score" not in spec


def test_lesson_intro_corrects_stale_week_and_sp_without_double_counting(monkeypatch):
    async def battle(r, think, **kw):
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", battle)
    intro = _view(_el("text", "残り夕", .12, .19), _el("text", "280", .45, .34))
    hints = produce._lesson_intro_hint(intro)
    assert hints == [280]
    st = produce.ProduceState(run_id="stale", week=13, dry_run=False, items=_CHALLENGE_ITEMS,
                              history=[*_schedule_pair(13, "allowance"), {"screen": "popup_reward"},
                                       *_schedule_pair(13, "lesson"), {"screen": "unknown", "lesson_clear_hints": hints},
                                       {"screen": "lesson_or_exam"}])
    r = FakeProduceRun([])
    asyncio.run(produce._run_battle_handoff(r, st, is_lesson=True, clear_score=12))
    spec = st.last_battle_spec
    assert (st.week, spec["sp"], spec["clear_score"], spec["perfect_score"]) == (14, True, 280, 550)
    st.week = 16
    st.history = [*_schedule_pair(16, "lesson"),
                  {"screen": "event_choice", "recommendation": {"choice": "PERFECT上限UP 710→ 800"}},
                  {"screen": "lesson_or_exam"}]
    asyncio.run(produce._run_battle_handoff(r, st, is_lesson=True))
    spec = st.last_battle_spec
    assert (spec["sp"], spec["clear_score"], spec["perfect_score"]) == (True, 455, 800)
    assert not spec["perfect_from_master"]
    st.week = 13
    st.history = [*_schedule_pair(13, "lesson"), {"screen": "lesson_or_exam"}]
    asyncio.run(produce._run_battle_handoff(r, st, is_lesson=True, clear_score=12))
    assert st.week == 13 and "tier" not in st.last_battle_spec
    assert st.last_battle_spec["drink_exam_cfg"]["week"] == 0
    assert st.last_battle_spec["drink_exam_cfg"]["exam_kind"] == "final"


def test_drink_ranker_prefers_skip_on_exact_tie():
    # No attack can use the boost. Equal coupled scores retain the inventory.
    state = produce.ProduceState(run_id="tie", week=7, stamina=35, max_stamina=40, deck=["眠気"] * 8)
    ranked = produce.produce_pick.rank_drink_picks(state.to_state_cfg(), ["ブーストエキス"], deals=8)
    assert [r.candidate for r in ranked] == [None, "ブーストエキス"]
    assert ranked[0].mean_score == ranked[1].mean_score
    assert ranked[1].delta_vs_base == ranked[1].se == 0


def test_drink_ranker_scores_each_distinct_replacement_in_full_inventory():
    held = ["アイスコーヒー", "初星ホエイプロテイン", "初星ホエイプロテイン"]
    state = produce.ProduceState(run_id="full", week=1, plan="センス", stamina=30, max_stamina=40, drinks=held)
    offers = ["厳選初星マキアート", "アイスコーヒー", "初星ホエイプロテイン"]
    ranked = produce.produce_pick.rank_drink_picks(state.to_state_cfg(), offers, deals=32)
    skip = next(r for r in ranked if r.candidate is None)
    assert len(ranked) == 5
    assert len({tuple(sorted(r.resulting_drinks)) for r in ranked}) == 5
    assert [r.delta_vs_base for r in ranked] == sorted((r.delta_vs_base for r in ranked), reverse=True)
    assert ranked[0].mean_score >= skip.mean_score
    for pick in ranked:
        assert pick.delta_vs_base == pytest.approx(pick.mean_score - skip.mean_score)
        expected = held.copy()
        if pick.candidate is not None:
            assert held[pick.replace_slot] == pick.replaced
            expected[pick.replace_slot] = pick.candidate
        assert list(pick.resulting_drinks) == expected


def test_delete_requires_matching_preview_and_immediate_confirmation(tmp_path, monkeypatch):
    def rank(cfg, candidates, **kwargs):
        assert "待ち望んだ瞬間" not in candidates
        assert "成長痛+" not in candidates
        assert "思考の基本" not in candidates  # dim
        return [produce_pick.PickEval("ステップの基本", 110, 10, .75, 1)]

    monkeypatch.setattr(produce_pick, "rank_deletions", rank)
    def grid(preview, ts):
        return _view(
            _el("button", "削除", .01, .02),
            _el("button", "キャンセル", .12, .88, state="secondary"),
            _el("button", "削除", .52, .88, state="secondary" if preview else "dim"),
            _el("text", preview or "スキルカードが選択されていません", .3, .14),
            _el("tile", "ステップの基本", .11, .35, .16, .09),
            _el("tile", "待ち望んだ瞬間", .31, .35, .16, .09),
            _el("tile", "成長痛+", .52, .35, .16, .09),
            _el("tile", "思考の基本", .72, .35, .16, .09, state="dim"),
            ts=ts,
        )
    def modal(name):
        return _view(
            _el("dialog", "スキルカード削除確認", .05, .3, .9, .45),
            _el("text", name, .2, .42),
            _el("text", "相談 所持Pポイント 350", .2, .58),
            _el("button", "キャンセル", .12, .8, state="secondary"),
            _el("button", "削除", .52, .8, state="primary"),
            ts=3,
        )
    good = grid("ステップの基本", 2)
    valid = modal("ステップの基本")
    for i, (screens, expected) in enumerate([
        ([grid(None, 1), good, valid], ["ステップの基本", "削除", "削除"]),
        # Free delete_pick accepts `ステップの基本+` preview when deck has no `ステップの基本+` (4d4b4552).
        ([grid(None, 1), grid("ステップの基本+", 2)], ["ステップの基本", "削除"]),
        ([grid(None, 1), grid("待ち望んだ瞬間", 2)], ["ステップの基本"]),
        ([grid(None, 1), grid("ステップの基本", 1)], ["ステップの基本"]),
        ([grid(None, 1), good, modal("思考の基本")], ["ステップの基本", "削除"]),
        ([good, valid], []),
        ([valid], []),
    ]):
        run = FakeProduceRun(screens, args={"dry_run": "0", "plan": "センス", "max_steps": str(len(screens))},
                             data_dir=tmp_path / str(i))
        asyncio.run(produce.produce_play(run))
        assert [tap[0] for tap in run.taps] == expected, i
        saved = json.loads(next((tmp_path / str(i) / "produce/runs").glob("*.json")).read_text())
        assert saved["consult_delete_count"] == (1 if i == 0 else 0)

    # Safety: when both `ステップの基本` and `ステップの基本+` exist in deck, `ステップの基本+` preview must still reject.
    st_both = produce.ProduceState(
        run_id="delete-both",
        plan="センス",
        dry_run=False,
        deck=["ステップの基本", "ステップの基本+", "視線の基本", "思考の基本"],
    )
    st_both.pending_delete = ("ステップの基本", "preview", 1.0)
    rep_both = asyncio.run(
        produce._scout_live_scene(SimpleNamespace(), grid("ステップの基本+", 2), st_both, 1, produce.ProduceGuard())
    )
    assert rep_both["recommendation"]["action"] == "stop_unverified_delete"
    assert rep_both["planned_tap"] is None


def test_projected_deck_still_protects_the_matching_signature_card():
    cards = ["ステージングの基本", "ステップの基本", "ステップの基本", "視線の基本", "思考の基本", "無自覚チャーム"]
    st = produce.ProduceState(run_id="early", week=2, plan="センス", deck=cards)
    ranked = produce_pick.rank_deletions(st.to_state_cfg(), cards, allow_skip=False, deals=24)
    assert "の基本" in ranked[0].candidate
    assert next(r for r in ranked if r.candidate == "無自覚チャーム").delta_vs_base < 0


def test_result_tap_to_next_distinct_cards_do_not_false_loop_but_stuck_screen_breaks(tmp_path, monkeypatch):
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    # 5 consecutive distinct post-result screens sharing the exact same TAPで次へ button coordinates
    # must advance all 5 without triggering a false 1-step loop exit before the final terminal screen.
    distinct_views = [
        _view(
            _el("text", "最終プロデュース評価", 0.22, 0.14, 0.56, 0.045),
            _el("text", "15893", 0.36, 0.36, 0.28, 0.06),
            _el("text", "S+", 0.43, 0.25, 0.14, 0.08),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=500.0,
        ),
        _view(
            _el("text", "ファン数獲得", 0.22, 0.14, 0.56, 0.045),
            _el("text", "ファン数 +2,450", 0.25, 0.40, 0.50, 0.05),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=501.0,
        ),
        _view(
            _el("text", "獲得報酬", 0.22, 0.14, 0.56, 0.045),
            _el("text", "報酬アイテム獲得", 0.20, 0.40, 0.60, 0.05),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=502.0,
        ),
        _view(
            _el("text", "親愛度アップ", 0.22, 0.14, 0.56, 0.045),
            _el("text", "親愛度 Lv.10", 0.30, 0.40, 0.40, 0.05),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=503.0,
        ),
        _view(
            _el("text", "ミッション達成", 0.22, 0.14, 0.56, 0.045),
            _el("text", "アチーブメント達成", 0.20, 0.40, 0.60, 0.05),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=504.0,
        ),
        _view(
            _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
            _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
            ts=505.0,
        ),
    ]
    run_ok = FakeProduceRun(distinct_views, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "distinct")
    summary_ok = asyncio.run(produce.produce_play(run_ok))
    assert "produce complete: rank S+, score 15,893" in summary_ok
    assert [lbl for lbl, _, _ in run_ok.taps] == ["TAPで次へ", "TAPで次へ", "TAPで次へ", "TAPで次へ", "TAPで次へ", "完了"]

    # 6 genuinely stuck identical `TAPで次へ` screens spanning >= 4s MUST still loop-break safely
    # after benign advance settle grace (5 taps, breaking on the 6th identical screen).
    stuck_views = [
        _view(
            _el("text", "最終プロデュース評価", 0.22, 0.14, 0.56, 0.045),
            _el("text", "15893", 0.36, 0.36, 0.28, 0.06),
            _el("text", "S+", 0.43, 0.25, 0.14, 0.08),
            _el("text", f"12:0{i}", 0.02, 0.01, 0.10, 0.02),
            _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
            ts=600.0 + i,
        )
        for i in range(7)
    ]
    monkeypatch.setattr(produce, "BENIGN_REPEAT_SETTLE_S", 0.0)
    run_stuck = FakeProduceRun(stuck_views, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "stuck")
    summary_stuck = asyncio.run(produce.produce_play(run_stuck))
    assert "produce complete: rank S+, score 15,893" in summary_stuck
    assert len(run_stuck.taps) == 5  # 6th identical screen (>= 4s) breaks after benign grace


def test_setup_and_rental_settle_durations():
    """`setup_next` and non-post-produce `dismiss_setup_modal` use >=0.85s settle; rental picker uses moderate; `setup_step` stays fast."""
    assert produce._post_tap_settle_s("setup_wizard", {"action": "setup_next", "step": "step2_support"}, {"label": "次へ"}) >= 0.85
    assert produce._post_tap_settle_s("setup_wizard", {"action": "setup_next", "step": "step2_support"}, {"label": "次へ"}) > produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("setup_modal", {"action": "dismiss_setup_modal", "modal": "レンタル可能"}, {"label": "× キャンセル"}) >= 0.85
    assert produce._post_tap_settle_s("setup_modal", {"action": "dismiss_setup_modal", "modal": "レンタル可能"}, {"label": "× キャンセル"}) > produce.SETTLE_FAST_S
    assert produce._post_tap_settle_s("setup_modal", {"action": "dismiss_setup_modal", "modal": "再挑戦確認"}, {"label": "プロデュース終了"}, post_produce=True) == produce.SETTLE_MODERATE_S

    assert produce._post_tap_settle_s("setup_wizard", {"action": "open_rental_picker"}, {"label": "レンタルのみ"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("setup_wizard", {"action": "select_rental_card"}, {"label": "フレンド"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("setup_wizard", {"action": "confirm_rental"}, {"label": "決定"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("scenario_select", {"action": "setup_step"}, {"label": "レジェンド"}) == produce.SETTLE_FAST_S


def test_rental_modal_cancels_until_step3_memory_done():
    """On `setup_modal` `レンタル可能` when `target_preset=20` and `step3_memory` is not done,
    must cancel via `× キャンセル` (never `次へ`, never symmetric right-button fallback);
    once `step3_memory` is done (or `target_preset=None`), confirms `次へ`.
    """
    guard = ProduceGuard()
    modal_both = _view(
        _el("dialog", "レンタル可能", 0.037, 0.653, 0.926, 0.253),
        _el("button", "レンタル可能", 0.037, 0.653, 0.767, 0.049, state="dim"),
        _el("text", "メモリーレンタル回数が残っています。", 0.085, 0.728, 0.582, 0.026),
        _el("text", "レンタルメモリーを編成せず次へ進みますか？", 0.087, 0.757, 0.698, 0.024),
        _el("button", "× キャンセル", 0.126, 0.875, 0.356, 0.063, state="secondary"),
        _el("button", "次へ", 0.522, 0.877, 0.352, 0.058, state="primary"),
        ts=100.0,
    )
    modal_no_next = _view(
        *(e for e in modal_both.elements if e.text != "次へ"),
        ts=101.0,
    )
    modal_no_cancel_no_next = _view(
        _el("dialog", "レンタル可能", 0.037, 0.653, 0.926, 0.253),
        _el("button", "いいえ", 0.126, 0.875, 0.356, 0.063, state="secondary"),
        ts=102.0,
    )

    st_pending = produce.ProduceState(run_id="rental-pending", target_preset=20, slot20_done={})
    rep_both = produce.scout_scene(modal_both, state=st_pending, guard=guard)
    assert rep_both["screen"] == "setup_modal"
    assert rep_both["recommendation"] == {"action": "dismiss_setup_modal", "modal": "レンタル可能"}
    assert rep_both["planned_tap"] is not None
    assert rep_both["planned_tap"]["label"] == "× キャンセル"
    assert guard.check_tap(modal_both, rep_both["planned_tap"]["label"], rep_both["planned_tap"]["reason"])["decision"] == "allow"

    rep_no_next = produce.scout_scene(modal_no_next, state=st_pending, guard=guard)
    assert rep_no_next["planned_tap"] is not None
    assert rep_no_next["planned_tap"]["label"] == "× キャンセル"
    assert "fallback" not in rep_no_next["recommendation"]

    rep_blocked_fallback = produce.scout_scene(modal_no_cancel_no_next, state=st_pending, guard=guard)
    assert rep_blocked_fallback["planned_tap"] is None

    st_done = produce.ProduceState(run_id="rental-done", target_preset=20, slot20_done={"step3_memory": True})
    rep_done = produce.scout_scene(modal_both, state=st_done, guard=guard)
    assert rep_done["planned_tap"] is not None
    assert rep_done["planned_tap"]["label"] == "次へ"

    rep_done_fb = produce.scout_scene(modal_no_next, state=st_done, guard=guard)
    assert rep_done_fb["planned_tap"] is not None
    assert rep_done_fb["planned_tap"]["label"] == "次へ"
    assert rep_done_fb["recommendation"].get("fallback") == "symmetric_right_button"

    st_no_preset = produce.ProduceState(run_id="rental-no-preset", target_preset=None, slot20_done={})
    rep_no_preset = produce.scout_scene(modal_both, state=st_no_preset, guard=guard)
    assert rep_no_preset["planned_tap"] is not None
    assert rep_no_preset["planned_tap"]["label"] == "次へ"


def test_produce_play_waits_passively_on_connecting_overlay_over_setup_wizard(tmp_path: Path, monkeypatch):
    """Live regression (`20261217-110831` steps 22-24): `CONNECTING` overlay over `setup_wizard`
    with `planned_tap is None` must wait passively (resetting `no_tap_streak`, sleeping
    `UNKNOWN_LOADING_RETRY_SLEEP_S`) instead of tripping the 4-tick `no_tap_streak` stop.
    """
    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)

    def _step3_no_tap(*, connecting: bool, ts: float) -> View:
        els = [
            _el("button", "3.メモリー選択", 0.109, 0.021, 0.267, 0.033, state="dim"),
            _el("button", "国 編成詳細", 0.707, 0.829, 0.256, 0.044, state="secondary"),
            _el("text", "育成情報", 0.111, 0.838, 0.148, 0.029),
            _el("icon", "back", 0.374, 0.925, 0.082, 0.046),
            _el("icon", "home", 0.082, 0.925, 0.078, 0.046),
            _el("icon", "menu", 0.870, 0.929, 0.070, 0.040),
        ]
        if connecting:
            els.append(_el("text", "CONNECTING", 0.813, 0.978, 0.154, 0.015))
        return _view(*els, ts=ts)

    step4_ok = _view(
        _el("button", "4.開始確認", 0.163, 0.021, 0.269, 0.033, state="dim"),
        _el("button", "④合計 +90", 0.474, 0.381, 0.159, 0.057, state="primary"),
        _el("text", "プロデュース開始", 0.344, 0.826, 0.319, 0.031),
        _el("button", "100→80", 0.374, 0.858, 0.252, 0.023, state="dim"),
        ts=210.0,
    )
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=211.0,
    )

    # 2 non-loading no-tap frames + 6 CONNECTING overlay frames (> NO_PLANNED_TAP_MAX_STREAK=4) -> 4.開始確認 -> 完了.
    views = [
        _step3_no_tap(connecting=False, ts=200.0),
        _step3_no_tap(connecting=False, ts=201.0),
        *(_step3_no_tap(connecting=True, ts=202.0 + i) for i in range(6)),
        step4_ok,
        result_view,
    ]
    run = FakeProduceRun(views, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "connecting_ok")
    run.tapped_at = 0.0
    summary = asyncio.run(produce.produce_play(run))
    assert "produce complete: rank S, score 16,000" in summary
    assert [t[0] for t in run.taps] == ["プロデュース開始", "完了"]
    assert sleeps == [produce.SETTLE_FAST_S] * 2 + [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 6
    assert any("waiting for loading overlay on setup_wizard (6/" in msg for _, msg in run.steps)

    # Bounded by UNKNOWN_LOADING_MAX_RETRIES if CONNECTING never clears.
    sleeps.clear()
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_MAX_RETRIES", 5)
    run_cap = FakeProduceRun(
        [_step3_no_tap(connecting=True, ts=300.0 + i) for i in range(10)],
        args={"dry_run": "0", "max_steps": "20"},
        data_dir=tmp_path / "connecting_cap",
    )
    run_cap.tapped_at = 0.0
    summary_cap = asyncio.run(produce.produce_play(run_cap))
    assert summary_cap.startswith("stopped safely on loading overlay")
    assert not run_cap.taps
    assert sleeps == [produce.UNKNOWN_LOADING_RETRY_SLEEP_S] * 4


def test_confirm_card_linger_ocr_drift_and_20261217_120530_resume(tmp_path: Path, monkeypatch):
    """Regression for live `20261217-120530` Week 3 step 84->85:
    After confirming `confirm_card` (`勢い任せ+`), a fading `card_pick` frame where OCR
    misreads `受け取る` as `受け取者` (causing `cp.confirm_el is None`) must return
    `wait_reward_transition` (`screen="popup_reward"`, `planned_tap=None`) WITHOUT calling
    `terminal.rewards`, and the following single-card reveal (`受け取る` dim + `勢い任せ+`)
    must resolve to `dismiss_popup` (`receipt_only=True`).
    """
    from unittest.mock import patch
    from gk.agent import campaign_state, terminal
    from gk.config import CONFIG

    def _s85_0_syn(ts: float) -> View:
        return View(
            [
                El("button", (0.7333, 0.0, 0.2222, 0.126), "審查基准", "secondary"),
                El("button", (0.7463, 0.326, 0.1759, 0.0312), "獲得ガイド", "dim"),
                El("button", (0.8019, 0.3865, 0.0759, 0.0344), "-4", "dim"),
                El("button", (0.1093, 0.8146, 0.1389, 0.025), "あと1回", "primary"),
                El("button", (0.3204, 0.824, 0.3593, 0.0615), "受け取者", "primary"),
                El("button", (0.0759, 0.8365, 0.2093, 0.0396), "カード除去", "secondary"),
                El("button", (0.7704, 0.8385, 0.1556, 0.0375), "再抽選", "secondary"),
                El("text", (0.0963, 0.0281, 0.1204, 0.0219), "活動支給"),
                El("text", (0.45, 0.0406, 0.1611, 0.0281), "26/36"),
                El("text", (0.5056, 0.0708, 0.1056, 0.0344), "290"),
                El("text", (0.7481, 0.0667, 0.063, 0.0187), "300"),
                El("text", (0.3963, 0.3865, 0.2074, 0.0312), "勢い任せ+"),
                El("text", (0.1833, 0.4323, 0.2593, 0.025), "パラメータ+9"),
                El("text", (0.2833, 0.4594, 0.2648, 0.0281), "好調状態の場合、"),
                El("text", (0.6241, 0.4604, 0.1204, 0.026), "集中+4"),
                El("text", (0.7852, 0.8125, 0.1241, 0.0292), "あと3回"),
                El("tile", (0.2185, 0.6406, 0.1778, 0.1), "パンプアップ", tile_class="card"),
                El("tile", (0.4111, 0.6406, 0.1778, 0.1), "楽観的", tile_class="card"),
                El("tile", (0.6037, 0.6406, 0.1778, 0.1), "勢い任せ", tile_class="card"),
            ],
            ts=ts,
        )

    def _s85_1_syn(ts: float) -> View:
        return View(
            [
                El("button", (0.7333, 0.0187, 0.2241, 0.1083), "審查基准", "secondary"),
                El("button", (0.7444, 0.326, 0.1778, 0.0312), "獲得ガイド", "dim"),
                El("button", (0.3667, 0.5948, 0.263, 0.0375), "勢い任せ+", "secondary"),
                El("text", (0.1426, 0.7125, 0.2574, 0.024), "パラメータ+9"),
                El("text", (0.2444, 0.7406, 0.2611, 0.0281), "好調状態の場合、"),
                El("text", (0.4037, 0.6687, 0.2074, 0.025), "勢い任せ+"),
                El("text", (0.5759, 0.7385, 0.1315, 0.0312), "集中+4"),
                El("button", (0.1093, 0.8146, 0.1389, 0.025), "あと1回", "dim"),
                El("button", (0.0759, 0.8365, 0.2093, 0.0396), "カード除去", "dim"),
                El("button", (0.3222, 0.825, 0.3556, 0.0615), "受け取る", "dim"),
                El("button", (0.7704, 0.8385, 0.1556, 0.0375), "再抽選", "secondary"),
                El("text", (0.0963, 0.0281, 0.1204, 0.0219), "活動支給"),
                El("text", (0.4519, 0.0406, 0.1611, 0.0281), "26/36"),
                El("text", (0.5074, 0.0719, 0.1019, 0.0312), "290"),
                El("text", (0.7481, 0.0667, 0.063, 0.0187), "300"),
                El("text", (0.7833, 0.8125, 0.1259, 0.0292), "あと3回"),
                El("tile", (0.3667, 0.4375, 0.2685, 0.1698), "勢い任せ", tile_class="card"),
            ],
            ts=ts,
        )

    # 1. Synthetic self-contained test (no external archive needed).
    prior_deck = ["ステップの基本", "眠気", "無自覚チャーム"]
    st_syn = produce.ProduceState(
        run_id="syn-120530",
        idol="葛城リーリヤ【Agitato】",
        scenario="初",
        difficulty="legend",
        plan="センス",
        dry_run=False,
        week=3,
        deck=[*prior_deck, "勢い任せ+"],
        terminal_version=1,
        campaign_origin="syn-origin",
        prior_history=[
            {
                "ts": 100.0,
                "step": 84,
                "screen": "card_pick",
                "week": 3,
                "dry_run": False,
                "recommendation": {"pick": "勢い任せ+", "action": "confirm_card"},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.855]},
                "offer_deck": list(prior_deck),
            }
        ],
    )
    with patch.object(terminal, "rewards", side_effect=AssertionError("must NOT rank fading confirmed offer")):
        rep0 = produce.scout_scene(_s85_0_syn(100.5), st_syn, deals=4, guard=ProduceGuard())
        assert rep0["screen"] == "popup_reward"
        assert rep0["recommendation"]["action"] == "wait_reward_transition"
        assert rep0["planned_tap"] is None
        st_syn.history.append({**rep0, "week": 3, "ts": 100.5})
        rep1 = produce.scout_scene(_s85_1_syn(101.5), st_syn, deals=4, guard=ProduceGuard())
        assert rep1["screen"] == "popup_reward"
        assert rep1["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "勢い任せ+",
        }
        assert rep1["planned_tap"] is not None
        assert rep1["planned_tap"]["label"] == "勢い任せ+"

    # Guard must NOT fire if >10s elapsed or if prior action was `select_card` (not `confirm_card`).
    st_stale = produce.ProduceState.from_dict(st_syn.to_dict())
    st_stale.prior_history = list(st_syn.prior_history)
    with patch.object(
        terminal,
        "rewards",
        return_value=([produce.produce_pick.PickEval("パンプアップ", 12000.0, 100.0, 0.55, 10.0)], {"choices": [{"kind": "card"}], "best_index": 0}),
    ) as mocked_rewards:
        rep_stale = produce.scout_scene(_s85_0_syn(120.0), st_stale, deals=4, guard=ProduceGuard())
        assert mocked_rewards.call_count == 1
        assert rep_stale["recommendation"]["pick"] == "パンプアップ"
        assert rep_stale["planned_tap"] is not None
        assert rep_stale["planned_tap"]["label"] == "パンプアップ"

    st_select = produce.ProduceState.from_dict(st_syn.to_dict())
    st_select.prior_history = [
        {
            "ts": 100.0,
            "step": 83,
            "screen": "card_pick",
            "week": 3,
            "dry_run": False,
            "recommendation": {"pick": "勢い任せ+", "action": "select_card"},
            "planned_tap": {"label": "勢い任せ", "point": [0.6926, 0.6906]},
            "offer_deck": list(prior_deck),
        }
    ]
    with patch.object(
        terminal,
        "rewards",
        return_value=([produce.produce_pick.PickEval("パンプアップ", 12000.0, 100.0, 0.55, 10.0)], {"choices": [{"kind": "card"}], "best_index": 0}),
    ) as mocked_rewards_sel:
        rep_sel = produce.scout_scene(_s85_0_syn(100.5), st_select, deals=4, guard=ProduceGuard())
        assert mocked_rewards_sel.call_count == 1
        assert rep_sel["recommendation"]["pick"] == "パンプアップ"

    # Guard must NOT fire on a fresh consecutive 3-card unselected offer (`受け取る` `dim`, no preview)
    # even within 10s of a prior `confirm_card` in the same week.
    fresh_3card = View(
        [
            El("button", (0.7463, 0.326, 0.1759, 0.0312), "獲得ガイド", "dim"),
            El("button", (0.3222, 0.825, 0.3556, 0.0594), "受け取る", "dim"),
            El("text", (0.0963, 0.0281, 0.1204, 0.0219), "活動支給"),
            El("text", (0.45, 0.0406, 0.1611, 0.0281), "26/36"),
            El("text", (0.28, 0.48, 0.44, 0.03), "スキルカードを選んでください"),
            El("tile", (0.2185, 0.6406, 0.1778, 0.1), "パンプアップ", tile_class="card"),
            El("tile", (0.4111, 0.6406, 0.1778, 0.1), "楽観的", tile_class="card"),
            El("tile", (0.6037, 0.6406, 0.1778, 0.1), "深呼吸", tile_class="card"),
        ],
        ts=102.0,
    )
    st_fresh = produce.ProduceState.from_dict(st_syn.to_dict())
    st_fresh.prior_history = list(st_syn.prior_history)
    with patch.object(
        terminal,
        "rewards",
        return_value=([produce.produce_pick.PickEval("深呼吸", 12200.0, 200.0, 0.6, 10.0)], {"choices": [{"kind": "card"}], "best_index": 0}),
    ) as mocked_rewards_fresh:
        rep_fresh = produce.scout_scene(fresh_3card, st_fresh, deals=4, guard=ProduceGuard())
        assert mocked_rewards_fresh.call_count == 1
        assert rep_fresh["screen"] == "card_pick"
        assert rep_fresh["recommendation"]["action"] == "select_card"
        assert rep_fresh["recommendation"]["pick"] == "深呼吸"
        assert rep_fresh["planned_tap"] is not None
        assert rep_fresh["planned_tap"]["label"] == "深呼吸"

    # 2. Exact archived `20261217-120530` resume + read-only `s85[0] -> s85[1]` replay via `produce_play`.
    origin_id = "20261217-113652-初-legend-葛城リーリヤ_Agitato_"
    failed_id = "20261217-120530-初-legend-葛城リーリヤ_Agitato_"
    src_origin = CONFIG.data / "produce" / "runs" / f"{origin_id}.json"
    src_failed = CONFIG.data / "produce" / "runs" / f"{failed_id}.json"
    src_ev = CONFIG.data / "produce" / "evidence" / failed_id / "events.jsonl"
    if src_origin.is_file() and src_failed.is_file() and src_ev.is_file():
        archive_dir = tmp_path / "archive_replay"
        runs_dir = produce.runs_dir(archive_dir)
        (runs_dir / src_origin.name).symlink_to(src_origin.resolve())
        (runs_dir / src_failed.name).symlink_to(src_failed.resolve())
        events = [json.loads(ln) for ln in src_ev.read_text(encoding="utf-8").splitlines() if ln.strip()]
        s85_0 = produce._as_view(next(ev["scene"] for ev in events if ev.get("seq") == 440))
        s85_1 = produce._as_view(next(ev["scene"] for ev in events if ev.get("seq") == 444))

        # Verify restore directly and full `produce_play` resume end-to-end.
        restored = produce.ProduceState(
            run_id="check-restore",
            idol="葛城リーリヤ【Agitato】",
            scenario="初",
            difficulty="legend",
            plan="センス",
            dry_run=False,
        )
        campaign_state.restore(archive_dir, restored, expected_id=failed_id)
        assert restored.prior_history[-1]["recommendation"] == {"pick": "勢い任せ+", "action": "confirm_card"}

        async def _noop_sleep(_s: float) -> None:
            return None

        monkeypatch.setattr(produce.asyncio, "sleep", _noop_sleep)
        r_live = FakeProduceRun(
            [s85_0, s85_1],
            args={
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "resume_campaign": failed_id,
                "dry_run": "0",
                "deals": "4",
                "max_steps": "2",
            },
            data_dir=archive_dir,
        )
        with patch.object(terminal, "rewards", side_effect=AssertionError("must NOT call terminal.rewards on s85[0]")):
            out = asyncio.run(produce.produce_play(r_live))
        assert "reached max_steps=2" in out
        assert [t[0] for t in r_live.taps] == ["勢い任せ+"]
        resumed_files = [p for p in runs_dir.glob("*.json") if p.stem not in (origin_id, failed_id)]
        assert len(resumed_files) == 1
        saved = json.loads(resumed_files[0].read_text(encoding="utf-8"))
        assert saved["deck"].count("勢い任せ+") == 1
        assert saved["history"][0]["recommendation"]["action"] == "wait_reward_transition"
        assert saved["history"][0]["planned_tap"] is None
        assert saved["history"][1]["screen"] == "popup_reward"
        assert saved["history"][1]["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "勢い任せ+",
        }


def test_unreceipted_paid_upgrade_pick_never_confirms_while_free_upgrade_pick_still_works():
    """Defense-in-depth in `scout_scene`: without `consult_upgrade_request`, paid `upgrade_pick`
    (preview price pill, `in_consult_shop`, or `debit_prompt`) never emits `confirm_upgrade` or mutates
    `deck`, whereas a genuinely free non-consult `upgrade_pick` still works normally.
    """
    from gk.agent import upgrade_receipt

    # 1. Paid preview (`20261217-173200` Step 5 shape, split `P` + `100`) without `consult_upgrade_request`.
    paid_preview = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        _el("button", "強化確認", 0.0481, 0.2073, 0.2074, 0.0385, state="secondary"),
        _el("button", "カスタマイズ確認", 0.0463, 0.249, 0.2093, 0.0385, state="secondary"),
        _el("button", "カスタマイズ確認", 0.0463, 0.4406, 0.2093, 0.0385, state="secondary"),
        _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "強化", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
        _el("button", "P", 0.6, 0.925, 0.1926, 0.025, state="dim"),
        _el("text", "100", 0.6389, 0.9229, 0.1204, 0.0292),
        _el("text", "魅惑のパフォーマンス", 0.2611, 0.0802, 0.4148, 0.0312),
        _el("text", "魅惑のパフォーマンス+", 0.2611, 0.3146, 0.4426, 0.0281),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "魅惑のパフォーマンス", "", False, "card"),
        El("tile", (0.7241, 0.5448, 0.163, 0.0927), "魅惑のパフォーマンス", "", False, "card"),
        El("tile", (0.1111, 0.5448, 0.1667, 0.0938), "ステップの基本", "", False, "card"),
        ts=100.0,
    )
    assert upgrade_receipt._preview_prices(paid_preview, produce.parse_upgrade_pick(paid_preview).confirm_el) == [100]

    # Narrow split `P` + `100` on tile phase (`confirm_el=None`) also reads `[100]`.
    narrow_split_tile = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "+ 強化", 0.5185, 0.875, 0.3556, 0.0625, state="dim"),
        _el("button", "P", 0.602, 0.925, 0.040, 0.025, state="dim"),
        _el("text", "100", 0.648, 0.923, 0.120, 0.029),
        El("tile", (0.7241, 0.5448, 0.163, 0.0927), "魅惑のパフォーマンス", "", False, "card"),
        El("tile", (0.1111, 0.5448, 0.1667, 0.0938), "ステップの基本", "", False, "card"),
        ts=100.5,
    )
    assert upgrade_receipt._preview_prices(narrow_split_tile, None) == [100]

    # `debit_prompt` modal without `consult_upgrade_request`.
    paid_debit = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3963, 0.0437, state="dim"),
        _el("button", "スキルカード強化", 0.037, 0.2479, 0.7667, 0.049, state="dim"),
        _el("button", "キャンセル", 0.1278, 0.876, 0.3537, 0.0625, state="secondary"),
        _el("button", "強化", 0.5204, 0.8781, 0.3556, 0.0583, state="primary"),
        _el("text", "Pポイントを使用してスキルカードを強化しますか?", 0.0722, 0.325, 0.787, 0.0208),
        _el("text", "魅惑のパフォーマンス", 0.2815, 0.3802, 0.4148, 0.0281),
        _el("text", "魅惑のパフォーマンス+", 0.2833, 0.5896, 0.4426, 0.0271),
        ts=101.0,
    )

    for v in (paid_preview, narrow_split_tile, paid_debit):
        st = produce.ProduceState(run_id="t-unreceipted-paid", plan="センス", p_points=580, deck=["ステップの基本", "魅惑のパフォーマンス"])
        deck_before = list(st.deck)
        rep = produce.scout_scene(v, st, deals=4)
        assert rep["screen"] == "upgrade_pick"
        assert rep["recommendation"] == {"action": "wait_upgrade", "reason": "unreceipted paid upgrade_pick"}
        assert rep["planned_tap"] is None
        assert st.deck == deck_before

    # 2. Free non-consult `upgrade_pick` (no price pill / no Pポイント / not in_consult_shop) still confirms normally!
    free_preview = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "強化", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
        _el("text", "魅惑のパフォーマンス", 0.2611, 0.0802, 0.4148, 0.0312),
        _el("text", "魅惑のパフォーマンス+", 0.2611, 0.3146, 0.4426, 0.0281),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "魅惑のパフォーマンス", "", False, "card"),
        El("tile", (0.7241, 0.5448, 0.163, 0.0927), "魅惑のパフォーマンス", "", False, "card"),
        El("tile", (0.1111, 0.5448, 0.1667, 0.0938), "ステップの基本", "", False, "card"),
        ts=102.0,
    )
    st_free = produce.ProduceState(run_id="t-free-up", plan="センス", p_points=580, deck=["ステップの基本", "魅惑のパフォーマンス"])
    rep_free = produce.scout_scene(free_preview, st_free, deals=4)
    assert rep_free["screen"] == "upgrade_pick"
    assert rep_free["recommendation"]["action"] == "confirm_upgrade"
    assert rep_free["planned_tap"] is not None and rep_free["planned_tap"]["label"] == "強化"


def test_event_choice_dim_fast_forward_dialogue_kept_and_guarded():
    """Week 11 20261217-222202 shape: translucent dark `早送り` (`state="dim"`) stays anchored and passes guard."""
    v = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("text", "イトマト", 0.12, 0.72, 0.25, 0.03),
        _el("text", "さっきの電話、", 0.12, 0.76, 0.45, 0.03),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        _el("button", "早送り", 0.80, 0.90, 0.16, 0.05, state="dim"),
        ts=200.0,
    )
    assert not produce._anchored_tap(v, {"label": "早送り", "point": list(v.find("早送り").centre)})
    assert produce._anchored_dialogue_control(v, {"label": "早送り", "point": list(v.find("早送り").centre)})

    st = produce.ProduceState(run_id="w11-ff", week=11)
    guard = ProduceGuard()
    report = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 8, guard))
    assert report["screen"] == "event_choice"
    assert report["recommendation"] == {"action": "fast_forward"}
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "早送り"
    assert not report.get("target_unreadable")
    el = produce._el_for_planned_tap(v, tap)
    assert el.text == "早送り" and el.state == "dim"
    audit = guard.check_tap(v, tap["label"], tap["reason"])
    assert audit["decision"] == "allow"


def test_event_choice_non_choice_dialogue_replaces_unanchored_skip_with_text_line():
    """When `早送り`/`SKIP` are absent (only `AUTO` or no bottom bar), advance via verified dialogue body text."""
    # 1. Legacy unanchored SKIP fallback from `AUTO` bottom bar is replaced by longest body text line.
    with_auto = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("text", "イトマト", 0.12, 0.70, 0.25, 0.03),
        _el("text", "さっきの電話、", 0.12, 0.75, 0.45, 0.03),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        _el("button", "AUTO", 0.78, 0.90, 0.16, 0.05, state="dim"),
        ts=201.0,
    )
    st = produce.ProduceState(run_id="w11-auto", week=11)
    guard = ProduceGuard()
    rep_auto = asyncio.run(produce._scout_live_scene(SimpleNamespace(), with_auto, st, 8, guard))
    assert rep_auto["screen"] == "event_choice"
    assert rep_auto["recommendation"] == {"action": "advance"}
    assert not rep_auto.get("target_unreadable")
    tap = rep_auto["planned_tap"]
    assert tap is not None and tap["label"] == "側で聞いていたでしょう？"
    assert produce._anchored_tap(with_auto, tap)
    assert produce._el_for_planned_tap(with_auto, tap).text == "側で聞いていたでしょう？"
    assert guard.check_tap(with_auto, tap["label"], tap["reason"])["decision"] == "allow"

    # 2. Top-bar `AUTO` (y < 0.88, where `scout_scene` returns `planned_tap=None`) also advances via body text.
    top_auto = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("button", "AUTO", 0.78, 0.03, 0.16, 0.05, state="dim"),
        _el("text", "イトマト", 0.12, 0.70, 0.25, 0.03),
        _el("text", "さっきの電話、", 0.12, 0.75, 0.45, 0.03),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        ts=202.0,
    )
    assert produce.scout_scene(top_auto, st, deals=8)["planned_tap"] is None
    rep_plain = asyncio.run(produce._scout_live_scene(SimpleNamespace(), top_auto, st, 8, guard))
    assert rep_plain["screen"] == "event_choice"
    assert rep_plain["recommendation"] == {"action": "advance"}
    assert rep_plain["planned_tap"] is not None
    assert rep_plain["planned_tap"]["label"] == "側で聞いていたでしょう？"
    assert produce._anchored_tap(top_auto, rep_plain["planned_tap"])


def test_dialogue_control_and_advance_never_bypass_dim_or_danger_outside_safe_dialogue():
    """Dim buttons on choice events, non-dialogue screens, dialogs, and danger screens remain strictly blocked."""
    st = produce.ProduceState(run_id="w11-neg", week=11, p_points=200)
    guard = ProduceGuard()

    # 1. Event screen WITH choices (`ev.choices` non-empty) and a dim choice button -> blocked.
    choice_with_dim = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("button", "体力回復+10", 0.12, 0.45, 0.76, 0.07, state="dim"),
        _el("button", "好調+2", 0.12, 0.55, 0.76, 0.07, state="primary"),
        _el("text", "どうする？", 0.12, 0.76, 0.40, 0.03),
        ts=210.0,
    )
    dim_choice = choice_with_dim.find("体力回復+10")
    assert not produce._anchored_tap(choice_with_dim, {"label": dim_choice.text, "point": list(dim_choice.centre)})
    assert not produce._anchored_dialogue_control(choice_with_dim, {"label": dim_choice.text, "point": list(dim_choice.centre)})

    only_dim_choice = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("button", "体力回復+10", 0.12, 0.45, 0.76, 0.07, state="dim"),
        _el("button", "早送り", 0.80, 0.90, 0.16, 0.05, state="dim"),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        ts=210.5,
    )
    rep_dim_choice = asyncio.run(produce._scout_live_scene(SimpleNamespace(), only_dim_choice, st, 8, guard))
    assert rep_dim_choice["screen"] == "event_choice"
    assert rep_dim_choice["parsed"]["choices"]
    assert rep_dim_choice["planned_tap"] is None

    # 2. Non-dialogue screens (`consult`, `setup_wizard`, `upgrade_pick`) with `state="dim"` buttons -> blocked.
    consult_dim = _view(
        _el("button", "相談", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("text", "所持Pポイント 200", 0.50, 0.06, 0.30, 0.03),
        _el("button", "交換する", 0.55, 0.85, 0.30, 0.06, state="dim"),
        _el("button", "早送り", 0.80, 0.90, 0.16, 0.05, state="dim"),
        ts=211.0,
    )
    setup_dim = _view(
        _el("text", "シナリオ選択", 0.10, 0.04, 0.30, 0.04),
        _el("button", "定期公演『初』", 0.20, 0.35, 0.50, 0.06, state="secondary"),
        _el("button", "次へ", 0.50, 0.88, 0.30, 0.06, state="dim"),
        ts=212.0,
    )
    upgrade_dim = _view(
        _el("button", "強化", 0.0, 0.02, 0.39, 0.04, state="secondary"),
        _el("button", "キャンセル", 0.13, 0.88, 0.35, 0.06, state="dim"),
        _el("button", "強化する", 0.52, 0.88, 0.35, 0.06, state="dim"),
        ts=213.0,
    )
    for view, label in ((consult_dim, "交換する"), (consult_dim, "早送り"), (setup_dim, "次へ"), (upgrade_dim, "強化する")):
        btn = next(e for e in view.elements if e.text == label)
        assert not produce._anchored_tap(view, {"label": btn.text, "point": list(btn.centre)})
    assert asyncio.run(produce._scout_live_scene(SimpleNamespace(), upgrade_dim, st, 8, guard))["planned_tap"] is None
    assert asyncio.run(produce._scout_live_scene(SimpleNamespace(), consult_dim, st, 8, guard))["planned_tap"] is None

    # 3. Dialogue screen with `v.dialog` open or danger text -> never bypasses `dim` or dialogue-line advance.
    with_dialog = _view(
        _el("dialog", "確認", 0.10, 0.25, 0.80, 0.30),
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        _el("button", "早送り", 0.80, 0.90, 0.16, 0.05, state="dim"),
        ts=214.0,
    )
    rep_dialog = asyncio.run(produce._scout_live_scene(SimpleNamespace(), with_dialog, st, 8, guard))
    assert rep_dialog["planned_tap"] is None

    with_danger = _view(
        _el("button", "おでかけ", 0.04, 0.02, 0.22, 0.06, state="secondary"),
        _el("text", "ジュエルを消費して回復しますか？", 0.12, 0.76, 0.65, 0.03),
        _el("text", "側で聞いていたでしょう？", 0.12, 0.80, 0.55, 0.03),
        _el("button", "早送り", 0.80, 0.90, 0.16, 0.05, state="dim"),
        ts=215.0,
    )
    rep_danger = asyncio.run(produce._scout_live_scene(SimpleNamespace(), with_danger, st, 8, guard))
    assert rep_danger["screen"] == "danger"
    assert rep_danger["planned_tap"] is None
    assert produce._dialogue_line(_view(_el("text", "ジュエルを消費", 0.12, 0.76, 0.45, 0.03))) is None


@pytest.mark.parametrize("drifted_first", ["县お金を『取る』から", "』お金を『取る』から"])
def test_review_event_converges_circular_icon_prefix_drift_across_taps(drifted_first):
    """Week 15 20261217-230257 shape: icon prefix drift (`日」`->`县`/`』`, `2`->``) converges across taps."""
    st = produce.ProduceState(
        run_id="w15-icon-drift",
        week=15,
        plan="センス",
        family="parameter_buff",
        stamina=36,
        max_stamina=36,
        p_points=190,
        stats={"vo": 1161, "da": 775, "vi": 1720},
        stat_weights={"vo": 0.7497, "da": 0.9603, "vi": 1.29},
    )
    prev_labels = ["日」お金を『取る』から", "立つ鳥跡を濁さずから", "2Lastly(最後に)から"]
    step0 = _view(
        _el("button", "授業", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "早送", 0.789, 0.919, 0.174, 0.037, state="primary"),
        _el("button", prev_labels[0], 0.074, 0.520, 0.852, 0.058, state="secondary"),
        _el("button", prev_labels[1], 0.074, 0.600, 0.852, 0.058, state="secondary"),
        _el("button", prev_labels[2], 0.074, 0.680, 0.852, 0.058, state="secondary"),
        ts=100.0,
    )
    rep0 = produce.scout_scene(step0, st)
    assert rep0["recommendation"]["action"] == "preview_choice"
    assert rep0["recommendation"]["choice_index"] == 0
    assert rep0["recommendation"]["review"]["labels"] == prev_labels
    st.history.append(rep0)

    tip = "ボーカル上昇+200トラブルカード以外のスキルカードを選択して異なる好調関係のスキルカードにチェンジ"
    cur_labels = [drifted_first, "」立つ鳥跡を濁さずから", "Lastly（最後に）から"]
    step1 = _view(
        _el("button", "授業", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "早送", 0.789, 0.919, 0.174, 0.037, state="primary"),
        _el("button", tip, 0.309, 0.440, 0.613, 0.059, state="secondary"),
        _el("button", cur_labels[0], 0.069, 0.520, 0.622, 0.056, state="primary"),
        _el("button", ">>", 0.691, 0.520, 0.241, 0.056, state="primary"),
        _el("button", cur_labels[1], 0.074, 0.600, 0.852, 0.058, state="secondary"),
        _el("button", cur_labels[2], 0.074, 0.680, 0.852, 0.058, state="secondary"),
        ts=101.0,
    )
    rep1 = produce.scout_scene(step1, st)
    rec = rep1["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert rec["review"]["labels"] == ["お金を『取る』から", "立つ鳥跡を濁さずから", "Lastly(最後に)から"]
    assert rec["ranked"][0]["effect_source"] == "master"
    assert rec["ranked"][0]["score"] is not None and rec["ranked"][0]["score"] > 0
    assert rep1["planned_tap"] is not None and rep1["planned_tap"]["label"] == "」立つ鳥跡を濁さずから"
    assert produce._anchored_tap(step1, rep1["planned_tap"])


@pytest.mark.parametrize("prev_text,cur_text,rust_expected_reject", [
    ("右を選ぶこと", "左を選ぶこと", False),  # Rust ocr_similar allows d<=1 on len 5..8; Python prefix guard still returns None.
    ("赤にする", "青にする", True),
    ("負けないアイドルにする", "勝てるアイドルにする", True),
    ("今日のレッスンメニューです", "別の選択肢です", True),
    ("1位を目指す", "2位を目指す", True),
    ("3回挑戦する", "挑戦する", True),
    ("-80大丈夫ですよ", "-50大丈夫ですよ", True),
    ("-80点獲得する", "点獲得する", True),
    ("-80pt獲得する", "pt獲得する", True),
    ("80大丈夫ですよ", "大丈夫ですよ", True),
    ("-80abc", "abc", True),
])
def test_converge_choice_icon_prefix_rejects_genuine_or_numeric_changes(prev_text, cur_text, rust_expected_reject):
    """Genuine semantic/word changes and numeric quantity/rank differences are never converged."""
    assert produce._converge_choice_icon_prefix(prev_text, cur_text) is None

    st = produce.ProduceState(run_id="w15-neg-drift", week=15, plan="センス", family="parameter_buff")
    step0 = _view(
        _el("button", "授業", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "早送", 0.789, 0.919, 0.174, 0.037, state="primary"),
        _el("button", prev_text, 0.074, 0.520, 0.852, 0.058, state="secondary"),
        _el("button", "無難にこなす", 0.074, 0.600, 0.852, 0.058, state="secondary"),
        _el("button", "休んでおく", 0.074, 0.680, 0.852, 0.058, state="secondary"),
        ts=110.0,
    )
    rep0 = produce.scout_scene(step0, st)
    assert rep0["recommendation"]["action"] == "preview_choice"
    st.history.append(rep0)

    step1 = _view(
        _el("button", "授業", 0.044, 0.029, 0.222, 0.092, state="secondary"),
        _el("button", "早送", 0.789, 0.919, 0.174, 0.037, state="primary"),
        _el("button", "ボーカル上昇+200 / 好調関係のスキルカードを選択して獲得", 0.309, 0.440, 0.613, 0.059, state="secondary"),
        _el("button", cur_text, 0.069, 0.520, 0.622, 0.056, state="primary"),
        _el("button", ">>", 0.691, 0.520, 0.241, 0.056, state="primary"),
        _el("button", "無難にこなす", 0.074, 0.600, 0.852, 0.058, state="secondary"),
        _el("button", "休んでおく", 0.074, 0.680, 0.852, 0.058, state="secondary"),
        ts=111.0,
    )
    prior_review = rep0["recommendation"]["review"]
    assert produce._stabilize_event_review(step1, produce.parse_event_screen(step1), prior_review) == (step1, prior_review)
    if rust_expected_reject:
        rep1 = produce.scout_scene(step1, st)
        assert rep1["recommendation"]["action"] == "wait_event_effects"
        assert rep1["recommendation"]["reason"] == "Event or selection changed unexpectedly"
        assert rep1["planned_tap"] is None


@pytest.mark.parametrize(
    "cur_labels",
    [
        ("且 崇拝される人", "遊んでいる", "私は人形"),
        ("崇拝される人", "』遊んでいる", "私は人形"),
        ("日 崇拝される人", "ß遊んでいる", "私は人形"),
        ("日 崇拝される人", "』遊んでいる", "私は人形"),
    ],
)
def test_event_choice_review_converges_vo_da_vi_icon_ocr_drift(cur_labels):
    """Week 6 20261219-192641 shape: Vo/Da/Vi icon drift (`月`/`且`/`日`, `ß`/`』`, `2`/``) converges."""
    st = produce.ProduceState(
        run_id="w6-vo-da-vi-drift",
        week=6,
        plan="センス",
        family="parameter_buff",
        stamina=45,
        max_stamina=45,
        p_points=58,
        stats={"vo": 258, "da": 4, "vi": 823},
    )
    step0 = _view(
        _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "以早送り", 0.7907, 0.9198, 0.1741, 0.0375, state="primary"),
        _el("button", "月 崇拝される人", 0.0741, 0.5167, 0.8537, 0.0583, state="secondary"),
        _el("button", "ß 遊んでいる", 0.0741, 0.5969, 0.8537, 0.0583, state="secondary"),
        _el("button", "2私は人形", 0.0741, 0.676, 0.8537, 0.0583, state="secondary"),
        ts=200.0,
    )
    rep0 = produce.scout_scene(step0, st)
    assert rep0["recommendation"]["action"] == "preview_choice"
    assert rep0["recommendation"]["choice_index"] == 0
    assert rep0["recommendation"]["review"]["labels"] == ["月崇拝される人", "ß遊んでいる", "2私は人形"]
    st.history.append(rep0)

    tip = "ボーカル上昇+150 集中関係のスキルカードを選択して獲得"
    step1 = _view(
        _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "以早送り", 0.7907, 0.9198, 0.1741, 0.0375, state="primary"),
        _el("button", tip, 0.1796, 0.4073, 0.7444, 0.0917, state="secondary"),
        _el("button", "6", 0.8259, 0.501, 0.1204, 0.0323, state="dim"),
        _el("button", cur_labels[0], 0.0574, 0.5167, 0.887, 0.0583, state="primary"),
        _el("button", cur_labels[1], 0.0741, 0.5969, 0.8537, 0.0583, state="secondary"),
        _el("button", cur_labels[2], 0.0741, 0.676, 0.8537, 0.0583, state="secondary"),
        ts=201.0,
    )
    rep1 = produce.scout_scene(step1, st)
    rec = rep1["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert rec["review"]["labels"] == ["崇拝される人", "遊んでいる", "私は人形"]
    assert rec["ranked"][0]["effect_source"] == "master"
    assert rec["ranked"][0]["score"] is not None and rec["ranked"][0]["score"] > 0
    assert rep1["planned_tap"] is not None and rep1["planned_tap"]["label"] == cur_labels[1]
    assert produce._anchored_tap(step1, rep1["planned_tap"])

    # Direct resume onto a screen where choice 0 is already highlighted with its preview bubble open.
    fresh_st = produce.ProduceState(
        run_id="w6-vo-da-vi-resume",
        week=6,
        plan="センス",
        family="parameter_buff",
        stamina=45,
        max_stamina=45,
        p_points=58,
        stats={"vo": 258, "da": 4, "vi": 823},
    )
    rep_resume = produce.scout_scene(step1, fresh_st)
    assert rep_resume["recommendation"]["action"] == "preview_choice"
    assert rep_resume["recommendation"]["choice_index"] == 1
    assert rep_resume["recommendation"]["ranked"][0]["effect_source"] == "master"
    assert rep_resume["planned_tap"] is not None and rep_resume["planned_tap"]["label"] == cur_labels[1]


@pytest.mark.parametrize(
    "different_labels,expected_reason",
    [
        (("別のイベント選択肢", "全然違う話をする", "まったく別物"), "Event or selection changed unexpectedly"),
        (("日 崇拝される人", "』遊んでいる"), "Event does not match the scheduled activity"),
    ],
)
def test_event_choice_review_rejects_unrelated_option_lists(different_labels, expected_reason):
    """Genuinely different event option lists or option counts must still be rejected."""
    st = produce.ProduceState(
        run_id="w6-unrelated-event",
        week=6,
        plan="センス",
        family="parameter_buff",
        stamina=45,
        max_stamina=45,
        p_points=58,
        stats={"vo": 258, "da": 4, "vi": 823},
    )
    step0 = _view(
        _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "以早送り", 0.7907, 0.9198, 0.1741, 0.0375, state="primary"),
        _el("button", "月 崇拝される人", 0.0741, 0.5167, 0.8537, 0.0583, state="secondary"),
        _el("button", "ß 遊んでいる", 0.0741, 0.5969, 0.8537, 0.0583, state="secondary"),
        _el("button", "2私は人形", 0.0741, 0.676, 0.8537, 0.0583, state="secondary"),
        ts=210.0,
    )
    rep0 = produce.scout_scene(step0, st)
    assert rep0["recommendation"]["action"] == "preview_choice"
    st.history.append(rep0)

    els = [
        _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "以早送り", 0.7907, 0.9198, 0.1741, 0.0375, state="primary"),
        _el("button", "ボーカル上昇+150 集中関係のスキルカードを選択して獲得", 0.1796, 0.4073, 0.7444, 0.0917, state="secondary"),
    ]
    for idx, lbl in enumerate(different_labels):
        els.append(_el("button", lbl, 0.0741, 0.5167 + idx * 0.08, 0.8537, 0.0583, state="primary" if idx == 0 else "secondary"))
    step1 = _view(*els, ts=211.0)

    rep1 = produce.scout_scene(step1, st)
    assert rep1["recommendation"]["action"] == "wait_event_effects"
    assert rep1["recommendation"]["reason"] == expected_reason
    assert rep1["planned_tap"] is None


@pytest.mark.parametrize(
    "prev_choice1,cur_choice1,cur_choice2",
    [
        ("-80 大丈夫ですよ", "大丈夫ですよ", "少し不安もありますが……"),
        ("-80大丈夫ですよ", "大丈夫ですよ", "少し不安もありますが…"),
        ("-80大丈夫ですよ", "大丈夫ですよ", "少し不安もありますが"),
        ("P-80大丈夫ですよ", "大丈夫ですよ", "少し不安もありますが……"),
        ("−80大丈夫ですよ", "大丈夫ですよ", "少し不安もありますが…"),
        ("大丈夫ですよ", "-80大丈夫ですよ", "少し不安もありますが……"),
    ],
)
def test_event_choice_review_converges_merged_cost_badge_prefix(prev_choice1, cur_choice1, cur_choice2):
    """Live Run #10 W3 おでかけ step 174-178: merged cost badge (`-80`/`P-80`) on choice [1]
    and trailing ellipsis drift on choice [2] converge cleanly instead of tripping
    `Event or selection changed unexpectedly`."""
    assert produce._converge_choice_icon_prefix(prev_choice1, cur_choice1) == "大丈夫ですよ"

    st = produce.ProduceState(
        run_id="w3-odekake-cost-badge",
        week=3,
        plan="センス",
        family="parameter_buff",
        stamina=35,
        max_stamina=45,
        p_points=70,
        stats={"vo": 315, "da": 279, "vi": 330},
    )
    step0 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        _el("button", "前向きに行きましょう", 0.0741, 0.5167, 0.8519, 0.0583, state="dim"),
        _el("button", prev_choice1, 0.0741, 0.5958, 0.8519, 0.0583, state="dim"),
        _el("button", "少し不安もありますが……", 0.0741, 0.675, 0.8519, 0.0583, state="secondary"),
        ts=300.0,
    )
    rep0 = produce.scout_scene(step0, st)
    assert rep0["recommendation"]["action"] == "preview_choice"
    assert rep0["recommendation"]["choice_index"] == 2
    st.history.append(rep0)

    step1 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        _el("text", "最大体力の40%分回復", 0.1074, 0.3573, 0.3907, 0.0271),
        _el("text", "Pドリンク(SR以上）を選択して獲得", 0.1074, 0.3906, 0.637, 0.024),
        _el("text", "トラブルカード以外のスキルカードを選択し", 0.1167, 0.424, 0.7556, 0.024),
        _el("text", "て異なる集中関係のスキルカードにチェンジ", 0.1148, 0.4562, 0.75, 0.024),
        _el("button", "前向きに行きましょう", 0.0741, 0.5167, 0.8519, 0.0583, state="dim"),
        _el("icon", "-80", 0.813, 0.5135, 0.1111, 0.0938),
        _el("button", cur_choice1, 0.0741, 0.5958, 0.8519, 0.0583, state="dim"),
        _el("button", cur_choice2, 0.0648, 0.675, 0.8704, 0.0573, state="primary"),
        ts=301.0,
    )
    _, decide_prior = produce._stabilize_event_review(step1, produce.parse_event_screen(step1), rep0["recommendation"]["review"])
    assert decide_prior is not None and decide_prior["labels"][1] == "大丈夫ですよ"

    rep1 = produce.scout_scene(step1, st)
    rec = rep1["recommendation"]
    assert rec["action"] == "confirm_choice"
    assert rec["choice_index"] == 2
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] == cur_choice2
    assert produce._anchored_tap(step1, rep1["planned_tap"])


def test_event_choice_short_primary_pill_reconciles_live_w13_outing():
    """Wave 53D (Run #14 W13 おでかけ): when the selected `primary` pill OCRs as 1 char
    (`'キ'` for `'ケーキ'`), reconcile it structurally + against `prior.review` so all 3
    choices and the preview tooltip are read and the next unscored choice is previewed."""
    w13_selected_scene = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基準 950", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "最大体力の60％分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得", 0.1778, 0.374, 0.7444, 0.125, state="secondary"),
        _el("button", "シュークリーム", 0.0741, 0.5167, 0.8519, 0.0583, state="secondary"),
        _el("button", "P -80", 0.8, 0.5781, 0.1389, 0.0344, state="dim"),
        _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"),
        _el("button", "プリン", 0.0741, 0.675, 0.8519, 0.0583, state="secondary"),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        _el("text", "16/45", 0.4444, 0.049, 0.1556, 0.0323),
        _el("text", "480", 0.5093, 0.0823, 0.1019, 0.0312),
        ts=1798276193.0,
    )
    prior_event = {
        "screen": "event_choice",
        "recommendation": {
            "action": "preview_choice",
            "choice_index": 1,
            "review": {
                "enabled": [True, True, True],
                "expected": 1,
                "labels": ["シュークリーム", "ケーキ", "プリン"],
                "plan": "センス",
                "previews": [
                    "最大体力の60%分回復Pドリンク(SR以上)を選択して獲得好調関係のスキルカードを選択して獲得",
                    None,
                    None,
                ],
                "week": 13,
            },
        },
    }

    for use_prior_history in (False, True):
        st = produce.ProduceState(
            run_id="w13-short-primary-pill",
            week=13,
            plan="センス",
            known_plan="センス",
            family="parameter_buff",
            stamina=16,
            max_stamina=45,
            p_points=480,
            stats={"vo": 1039, "da": 803, "vi": 1023},
        )
        if use_prior_history:
            st.prior_history.append(prior_event)
        else:
            st.history.append(prior_event)

        guard = produce.ProduceGuard()
        rep = produce.scout_scene(w13_selected_scene, st, guard=guard)
        assert rep["screen"] == "event_choice"
        assert rep["parsed"]["choices"] == ["シュークリーム", "ケーキ", "プリン"]
        assert rep["parsed"]["selected_choice"] == "ケーキ"
        rec = rep["recommendation"]
        assert rec["action"] == "preview_choice"
        assert rec["choice_index"] == 2
        assert rec["choice"] == "プリン"
        assert rec["review"]["expected"] == 2
        assert rec["review"]["previews"][1] is not None
        by_idx = {r["choice_index"]: r for r in rec["ranked"]}
        assert by_idx[1]["effect_source"] == "master"
        assert by_idx[1]["score"] is not None
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "プリン"
        assert produce._anchored_tap(w13_selected_scene, rep["planned_tap"])
        audit = guard.check_tap(w13_selected_scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
        assert audit["decision"] == "allow"


def test_event_choice_short_primary_pill_confirm_tap_anchors_raw_label():
    """Confirming a 1-char `primary` choice pill must keep the raw scene label (`'キ'`) on
    `planned_tap` so `_anchored_tap` and `ProduceGuard.check_tap` validate against the live view."""
    scene = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "最大体力の60％分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得", 0.1778, 0.374, 0.7444, 0.125, state="secondary"),
        _el("button", "シュークリーム", 0.0741, 0.5167, 0.8519, 0.0583, state="dim"),
        _el("button", "P -80", 0.8, 0.5781, 0.1389, 0.0344, state="dim"),
        _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"),
        _el("button", "プリン", 0.0741, 0.675, 0.8519, 0.0583, state="dim"),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        ts=1798276200.0,
    )
    st = produce.ProduceState(
        run_id="w13-short-primary-confirm",
        week=13,
        plan="センス",
        known_plan="センス",
        family="parameter_buff",
        stamina=16,
        max_stamina=45,
        p_points=480,
        stats={"vo": 1039, "da": 803, "vi": 1023},
    )
    st.history.append({
        "screen": "event_choice",
        "recommendation": {
            "action": "preview_choice",
            "choice_index": 1,
            "review": {
                "enabled": [False, True, False],
                "expected": 1,
                "labels": ["シュークリーム", "ケーキ", "プリン"],
                "plan": "センス",
                "previews": [None, None, None],
                "week": 13,
            },
        },
    })

    guard = produce.ProduceGuard()
    rep = produce.scout_scene(scene, st, guard=guard)
    rec = rep["recommendation"]
    assert rec["action"] == "confirm_choice"
    assert rec["choice_index"] == 1
    assert rec["choice"] == "ケーキ"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "キ"
    assert produce._anchored_tap(scene, rep["planned_tap"])
    audit = guard.check_tap(scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert audit["decision"] == "allow"


@pytest.mark.parametrize(
    "case_name,cand_el,expected_idx,sibling0,include_prior",
    [
        ("narrow_hud_button", _el("button", "キ", 0.80, 0.5958, 0.12, 0.04, state="primary"), 1, "シュークリーム", True),
        ("non_primary_pill", _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="secondary"), 1, "シュークリーム", True),
        ("unrelated_char", _el("button", "あ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"), 1, "シュークリーム", True),
        ("wrong_expected_slot", _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"), 0, "シュークリーム", True),
        ("mismatched_sibling", _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"), 1, "別イベント選択肢", True),
        ("no_prior_review", _el("button", "キ", 0.063, 0.5958, 0.8741, 0.0573, state="primary"), 1, "シュークリーム", False),
    ],
)
def test_event_choice_short_primary_pill_fail_closed(case_name, cand_el, expected_idx, sibling0, include_prior):
    """Random 1-char HUD/non-primary/mismatched buttons or missing prior review must still fail closed."""
    scene = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "最大体力の60％分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得", 0.1778, 0.374, 0.7444, 0.125, state="secondary"),
        _el("button", sibling0, 0.0741, 0.5167, 0.8519, 0.0583, state="secondary"),
        cand_el,
        _el("button", "プリン", 0.0741, 0.675, 0.8519, 0.0583, state="secondary"),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        ts=1798276210.0,
    )
    st = produce.ProduceState(
        run_id=f"w13-fail-closed-{case_name}",
        week=13,
        plan="センス",
        known_plan="センス",
        family="parameter_buff",
        stamina=16,
        max_stamina=45,
        p_points=480,
        stats={"vo": 1039, "da": 803, "vi": 1023},
    )
    if include_prior:
        st.history.append({
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "choice_index": expected_idx,
                "review": {
                    "enabled": [True, True, True],
                    "expected": expected_idx,
                    "labels": ["シュークリーム", "ケーキ", "プリン"],
                    "plan": "センス",
                    "previews": [None, None, None],
                    "week": 13,
                },
            },
        })

    rep = produce.scout_scene(scene, st)
    assert rep["recommendation"]["action"] == "wait_event_effects", case_name
    assert rep["planned_tap"] is None, case_name


def test_outing_unaffordable_dimmed_text_choices_preview_and_confirm_sole_enabled():
    """Run #8 Week 3 `おでかけ` at 70 P < 80 P: both `-80 P` choices emitted as `text`
    (or flickering between `text` and `button state='dim'`) recover as disabled rows so
    the sole enabled choice (`上手くやれているようですね`) previews and confirms safely."""
    st = produce.ProduceState(
        run_id="w3-outing-dimmed-text",
        week=3,
        plan="センス",
        known_plan="センス",
        family="parameter_buff",
        stamina=35,
        max_stamina=45,
        p_points=70,
        stats={"vo": 315, "da": 245, "vi": 308},
    )
    step0 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "35/45", 0.4, 0.0479, 0.2, 0.0323),
        _el("text", "70", 0.5333, 0.0813, 0.0796, 0.0333),
        _el("button", "P", 0.7926, 0.5, 0.1352, 0.0344, state="dim"),
        _el("text", "-80", 0.85, 0.5031, 0.0741, 0.0271),
        _el("text", "切磋琢磨できていますね", 0.1278, 0.5302, 0.4944, 0.0281),
        _el("text", "P", 0.8, 0.5833, 0.0463, 0.0219),
        _el("text", "仲良しなんですね", 0.1315, 0.6104, 0.3574, 0.0281),
        _el("text", "トラブル追加", 0.6907, 0.6594, 0.2352, 0.0312),
        _el("button", "上手くやれているようですね", 0.0741, 0.675, 0.8519, 0.0583, state="secondary"),
        _el("text", "いいですね。葛城さんは、", 0.1019, 0.7635, 0.4315, 0.0271),
        _el("text", "クラスの皆さんと-", 0.1, 0.7896, 0.3111, 0.0302),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        ts=1000.0,
    )

    ev0 = produce.parse_event_screen(step0)
    assert [(c.text, c.state) for c in ev0.choices] == [
        ("切磋琢磨できていますね", "dim"),
        ("仲良しなんですね", "dim"),
        ("上手くやれているようですね", "secondary"),
    ]

    guard = produce.ProduceGuard()
    rep0 = produce.scout_scene(step0, st, deals=32, guard=guard)
    assert rep0["screen"] == "event_choice"
    assert rep0["recommendation"]["action"] == "preview_choice"
    assert rep0["recommendation"]["choice_index"] == 2
    assert rep0["recommendation"]["review"]["enabled"] == [False, False, True]
    assert rep0["planned_tap"] is not None
    assert rep0["planned_tap"]["label"] == "上手くやれているようですね"
    assert guard.check_tap(step0, rep0["planned_tap"]["label"], rep0["planned_tap"]["reason"])["decision"] == "allow"

    st.history.append(rep0)
    # Step 1: choice 2 selected with 5-line loose tooltip, while choice 1 flickers to `button state='dim'`.
    step1 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "35/45", 0.4, 0.0479, 0.2, 0.0323),
        _el("text", "70", 0.5333, 0.0813, 0.0796, 0.0333),
        _el("text", "最大体力の40%分回復", 0.1074, 0.324, 0.3926, 0.0271),
        _el("text", "Pドリンク（SR以上）を選択して獲得", 0.1074, 0.3573, 0.6352, 0.024),
        _el("text", "トラブルカード以外のスキルカードを選択し", 0.1167, 0.3906, 0.7556, 0.024),
        _el("text", "て異なる好調関係のスキルカードにチェン", 0.113, 0.4229, 0.7519, 0.025),
        _el("text", "ジ", 0.1074, 0.4542, 0.05, 0.0271),
        _el("button", "P", 0.7926, 0.5, 0.1352, 0.0344, state="dim"),
        _el("text", "-80", 0.85, 0.5031, 0.0741, 0.0271),
        _el("text", "切磋琢磨できていますね", 0.1278, 0.5302, 0.4944, 0.0281),
        _el("button", "仲良しなんですね", 0.0741, 0.5833, 0.8519, 0.0708, state="dim"),
        _el("text", "トラブル追加", 0.6907, 0.6594, 0.2352, 0.0312),
        _el("button", "上手くやれているようですね", 0.0556, 0.675, 0.8889, 0.0583, state="primary"),
        _el("text", "いいですね。葛城さんは、", 0.1019, 0.7635, 0.4315, 0.0271),
        _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
        ts=1002.0,
    )
    rep1 = produce.scout_scene(step1, st, deals=32, guard=guard)
    assert rep1["screen"] == "event_choice"
    assert rep1["recommendation"]["action"] == "confirm_choice"
    assert rep1["recommendation"]["choice_index"] == 2
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] == "上手くやれているようですね"
    assert guard.check_tap(step1, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"


def test_studio_fade_in_scenario_select_reclassifies_stat_gain_and_gauge_without_scenario_ui(monkeypatch):
    """Studio fade-in frames falsely tagged `scenario_select` without real scenario chrome must reclassify."""
    # 1. Studio fade-in stat gain (`Vo.が138上昇した!`, `Da.が734上昇した!`, `/3000`, whiteboard) -> `popup_reward` (`stat_gain`).
    fade_stat_gain = _view(
        _el("text", "定期公演『初』", 0.15, 0.25, 0.30, 0.04),
        _el("text", "/3000", 0.18, 0.45, 0.20, 0.03),
        _el("text", "Vo.が138上昇した!", 0.18, 0.65, 0.45, 0.04),
        _el("text", "Da.が734上昇した!", 0.18, 0.72, 0.45, 0.04),
        ts=10.0,
    )
    real_rust = produce._rust.load()

    class _FakeRustScenarioSelect:
        def __getattr__(self, name):
            return getattr(real_rust, name)

        def inspect_produce_screen(self, v, **kwargs):
            raw = real_rust.inspect_produce_screen(v, **kwargs)
            return {
                **raw,
                "kind": "scenario_select",
                "cues": ["定期公演『初』"],
                "summary": "scenario/setup (定期公演『初』)",
            }

    with monkeypatch.context() as mp:
        mp.setattr(produce._rust, "load", lambda: _FakeRustScenarioSelect())
        info_gain = produce.inspect_produce_screen(fade_stat_gain)
    assert info_gain.kind == "popup_reward"
    assert info_gain.cues == ("stat_gain",)
    assert info_gain.summary == "reward popup (stat_gain)"

    # 2. Studio stat gauge fade-in (`UP!`, `/3000`) without stat-gain text yet -> `unknown` (`in_produce_transition`).
    fade_gauge = _view(
        _el("text", "定期公演『初』", 0.15, 0.25, 0.30, 0.04),
        _el("text", "UP!", 0.20, 0.38, 0.15, 0.04),
        _el("text", "/3000", 0.18, 0.45, 0.20, 0.03),
        ts=11.0,
    )
    assert real_rust.inspect_produce_screen(fade_gauge)["kind"] == "scenario_select"
    info_gauge = produce.inspect_produce_screen(fade_gauge)
    assert info_gauge.kind == "unknown"
    assert info_gauge.cues == ("in_produce_transition",)
    assert info_gauge.summary == "transient stat gauge transition"

    # 3. Negative safety: genuine `scenario_select` with real scenario chrome MUST stay `scenario_select`.
    for chrome_el in (
        _el("text", "シナリオ選択", 0.10, 0.04, 0.30, 0.04),
        _el("text", "難易度選択", 0.10, 0.04, 0.30, 0.04),
        _el("button", "プロデュース", 0.02, 0.03, 0.28, 0.05, state="dim"),
    ):
        real_scen = _view(
            chrome_el,
            _el("text", "定期公演『初』", 0.15, 0.25, 0.30, 0.04),
            _el("text", "UP!", 0.20, 0.38, 0.15, 0.04),
            _el("text", "/3000", 0.18, 0.45, 0.20, 0.03),
            ts=12.0,
        )
        assert produce.inspect_produce_screen(real_scen).kind == "scenario_select"


def test_resume_unexpected_lobby_streak_decoupled_from_no_tap_streak_and_resets(tmp_path: Path, monkeypatch):
    """Prior `no_tap_streak` must not eat into `unexpected_lobby_streak` (3 retries + reset on non-lobby screen)."""
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(produce, "SETTLE_FAST_S", 0.12)

    idol = "葛城リーリヤ【Agitato】"
    prior = produce.ProduceState(
        run_id="first",
        idol=idol,
        dry_run=False,
        campaign_origin="first",
        week=10,
        stamina=20,
        max_stamina=36,
        history=[{"week": 10, "screen": "week_schedule"}],
    )
    produce.save_run(tmp_path, prior)

    stat_entry = _view(
        _el("text", "Vo.が64上昇した!", 0.17, 0.74, 0.45, 0.04),
        _el("text", "Da.が66上昇した!", 0.27, 0.81, 0.45, 0.04),
        _el("text", "Vi.が165上昇した!", 0.17, 0.86, 0.45, 0.04),
        ts=100.0,
    )
    wait_popup = _view(_el("text", "獲得待機", 0.2, 0.5), ts=101.0)
    transient_scen = _view(_el("text", "シナリオ選択", 0.10, 0.04, 0.30, 0.04), ts=102.0)
    setup_wiz = _view(_el("text", "1.アイドル選択", 0.10, 0.04, 0.30, 0.04), ts=103.0)

    seen_views: list[object] = []

    async def fake_scout_live_scene(r, v, state, deals, guard):
        seen_views.append(v)
        if v is wait_popup:
            return {
                "screen": "popup_reward",
                "screen_info": {"cues": ["stat_gain"], "summary": "wait popup", "danger": {"dangerous": False}},
                "parsed": {},
                "recommendation": {"action": "wait_stat_gain"},
                "planned_tap": None,
            }
        if v is transient_scen:
            return {
                "screen": "scenario_select",
                "screen_info": {"cues": ["シナリオ選択"], "summary": "scenario_select", "danger": {"dangerous": False}},
                "parsed": {},
                "recommendation": {"action": "select_scenario"},
                "planned_tap": None,
            }
        if v is setup_wiz:
            return {
                "screen": "setup_wizard",
                "screen_info": {"cues": ["step1_idol"], "summary": "setup_wizard", "danger": {"dangerous": False}},
                "parsed": {},
                "recommendation": None,
                "planned_tap": None,
            }
        return {
            "screen": "popup_reward",
            "screen_info": {"cues": ["stat_gain"], "summary": "stat_gain", "danger": {"dangerous": False}},
            "parsed": {},
            "recommendation": {"action": "dismiss_popup"},
            "planned_tap": None,
        }

    monkeypatch.setattr(produce, "_scout_live_scene", fake_scout_live_scene)

    # Sequence: entry (no_tap_streak=1) -> wait_popup (no_tap_streak=2) -> 3 transient scenario_select retries
    # -> 1 non-lobby wait_popup (resets unexpected_lobby_streak=0) -> 4 scenario_select frames (3 retries + stop on 4th).
    views = [
        stat_entry,
        wait_popup,
        transient_scen,
        transient_scen,
        transient_scen,
        wait_popup,
        transient_scen,
        transient_scen,
        transient_scen,
        transient_scen,
    ]
    run = FakeProduceRun(
        views,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior.run_id, "max_steps": "20"},
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(run))
    assert out == "stopped safely: cannot resume a lesson on scenario_select"
    assert seen_views == views
    # 3 no_tap sleeps + 3 retries before reset + 3 retries after reset = 9 total SETTLE_FAST_S sleeps.
    assert sleeps == [0.12] * 9
    assert not run.taps

    # `setup_wizard` still stops immediately without retrying.
    sleeps.clear()
    prior2 = produce.ProduceState(
        run_id="first2",
        idol=idol,
        dry_run=False,
        campaign_origin="first2",
        week=10,
        stamina=20,
        max_stamina=36,
        history=[{"week": 10, "screen": "week_schedule"}],
    )
    d2 = tmp_path / "wiz"
    produce.save_run(d2, prior2)
    run_wiz = FakeProduceRun(
        [stat_entry, setup_wiz],
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior2.run_id, "max_steps": "10"},
        data_dir=d2,
    )
    seen_views.clear()
    out_wiz = asyncio.run(produce.produce_play(run_wiz))
    assert out_wiz == "stopped safely: cannot resume a lesson on setup_wizard"
    assert seen_views == [stat_entry, setup_wiz]
    assert sleeps == [0.12]
    assert not run_wiz.taps


def test_pdrink_overflow_week16_split_dim_kana_fold_and_terminal_plans(monkeypatch):
    """Week 16 `20261217-233517` Step 6 `Pドリンク所持上限` (21 elements):
    split `dim` row buttons (`以降、ターン終了時、` + `集中+1`), katakana `すベて`,
    and 4 drink tiles with `terminal_version=1` keep-held and swap-in plans."""
    from gk.agent import terminal

    guard = ProduceGuard()
    held = ["初星ホエイプロテイン", "厳選初星マキアート", "アイスコーヒー"]
    received = "フレッシュビネガー"
    st = produce.ProduceState(
        run_id="t-w16-overflow",
        plan="センス",
        week=16,
        stamina=24,
        max_stamina=36,
        drinks=list(held),
        terminal_version=1,
    )

    v = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("icon", "?", 0.818, 0.098, 0.055, 0.032),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.067, 0.170, 0.611, 0.027),
        _el("text", "保持しておくドリンクを選んでください。", 0.072, 0.200, 0.617, 0.024),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        El("tile", (0.096, 0.318, 0.112, 0.080), received, tile_class="drink"),
        _el("text", "手札をすベてレッスン中強化", 0.226, 0.333, 0.440, 0.024),
        _el("text", "体力回復3", 0.226, 0.362, 0.180, 0.024),
        _el("badge", "", 0.875, 0.350, 0.040, 0.024),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        El("tile", (0.096, 0.498, 0.112, 0.080), held[0], tile_class="drink"),
        _el("button", "スキルカード使用数追加+1", 0.076, 0.495, 0.850, 0.088, state="dim"),
        _el("badge", "", 0.875, 0.530, 0.040, 0.024),
        El("tile", (0.096, 0.608, 0.112, 0.080), held[1], tile_class="drink"),
        _el("button", "以降、ターン終了時、", 0.076, 0.605, 0.430, 0.088, state="dim"),
        _el("button", "集中+1", 0.500, 0.605, 0.426, 0.088, state="dim"),
        _el("badge", "", 0.875, 0.640, 0.040, 0.024),
        El("tile", (0.096, 0.718, 0.112, 0.080), held[2], tile_class="drink"),
        _el("button", "集中+3", 0.076, 0.715, 0.850, 0.088, state="dim"),
        _el("badge", "", 0.875, 0.750, 0.040, 0.024),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="primary"),
        ts=233.5,
    )
    assert len(v.elements) == 21

    # Rust alone misses Row 2's split dim buttons (`box[0] < 0.15` dropped and width < 0.65).
    raw_dp = produce.parse_drink_offers(v)
    assert [r.selected for r in raw_dp.overflow_rows] == [False, True, False, True]
    produce._bind_overflow_rows(v, raw_dp)
    produce._resolve_overflow_names(raw_dp.overflow_rows)
    assert [r.selected for r in raw_dp.overflow_rows] == [False, True, True, True]
    assert [r.drink_name for r in raw_dp.overflow_rows] == [received, *held]

    # 1. Terminal ranks keep-held -> immediate `confirm_overflow` on `残す`.
    monkeypatch.setattr(
        terminal,
        "rewards",
        lambda trial, new, deals, kind, skip: (
            [SimpleNamespace(resulting_drinks=tuple(held))],
            {"mode": "keep-held"},
        ),
    )
    rep_keep = produce.scout_scene(v, st, deals=8, guard=guard)
    assert rep_keep["screen"] == "drink_pick"
    assert rep_keep["recommendation"]["action"] == "confirm_overflow"
    assert rep_keep["planned_tap"] is not None
    assert rep_keep["planned_tap"]["label"] == "残す"
    assert produce._anchored_tap(v, rep_keep["planned_tap"]) is True
    assert guard.check_tap(v, rep_keep["planned_tap"]["label"], rep_keep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Terminal ranks swapping `厳選初星マキアート` out for `フレッシュビネガー`:
    #    first deselect Row 2 (`厳選初星マキアート`), then select Row 0 (`フレッシュビネガー`).
    desired_swap = [received, held[0], held[2]]
    monkeypatch.setattr(
        terminal,
        "rewards",
        lambda trial, new, deals, kind, skip: (
            [SimpleNamespace(resulting_drinks=tuple(desired_swap))],
            {"mode": "swap-in"},
        ),
    )
    rep_desel = produce.scout_scene(v, st, deals=8, guard=guard)
    assert rep_desel["recommendation"]["action"] == "select_overflow_drink"
    assert rep_desel["recommendation"]["pick"] == held[1]
    assert rep_desel["recommendation"]["deselect"] is True
    assert rep_desel["planned_tap"]["overflow_row"] == 2
    assert rep_desel["planned_tap"]["label"] == held[1]
    assert produce._anchored_tap(v, rep_desel["planned_tap"]) is True
    assert guard.check_tap(v, rep_desel["planned_tap"]["label"], rep_desel["planned_tap"]["reason"])["decision"] == "allow"

    v_select_recv = _view(
        *[
            e for e in v.elements
            if e.text not in ("以降、ターン終了時、", "集中+1", "残す")
        ],
        _el("text", "以降、ターン終了時、", 0.226, 0.625, 0.280, 0.024),
        _el("text", "集中+1", 0.226, 0.652, 0.140, 0.024),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "あと1個選択", 0.383, 0.902, 0.567, 0.070),
        ts=234.0,
    )
    rep_sel = produce.scout_scene(v_select_recv, st, deals=8, guard=guard)
    assert rep_sel["recommendation"]["action"] == "select_overflow_drink"
    assert rep_sel["recommendation"]["pick"] == received
    assert rep_sel["recommendation"]["deselect"] is False
    assert rep_sel["planned_tap"]["overflow_row"] == 0
    assert rep_sel["planned_tap"]["label"] == received
    assert produce._anchored_tap(v_select_recv, rep_sel["planned_tap"]) is True
    assert guard.check_tap(v_select_recv, rep_sel["planned_tap"]["label"], rep_sel["planned_tap"]["reason"])["decision"] == "allow"


def test_pdrink_overflow_tile_fallback_and_negative_isolation():
    """Garbled row effect text falls back to 1-to-1 vertically aligned modal drink tiles,
    while bottom HUD tiles (`y > footer.box[1]`) and ambiguous/overlapping tiles are rejected."""
    # Positive: garbled effect text on Row 0 and Row 2 resolved purely by unique aligned drink tiles.
    v_ok = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        El("tile", (0.096, 0.318, 0.112, 0.080), "フレッシュビネガー", tile_class="drink"),
        _el("text", "読取不能な効果テキスト0", 0.226, 0.340, 0.440, 0.026),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        El("tile", (0.096, 0.498, 0.112, 0.080), "初星ホエイプロテイン", tile_class="drink"),
        _el("text", "スキルカード使用数追加+1", 0.226, 0.525, 0.440, 0.026),
        El("tile", (0.096, 0.608, 0.112, 0.080), "厳選初星マキアート", tile_class="drink"),
        _el("text", "読取不能な効果テキスト2", 0.226, 0.635, 0.440, 0.026),
        _el("button", "集中+3", 0.076, 0.715, 0.850, 0.088, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "あと2個選択", 0.383, 0.902, 0.567, 0.070),
    )
    dp_ok = produce.parse_drink_offers(v_ok)
    produce._bind_overflow_rows(v_ok, dp_ok)
    produce._resolve_overflow_names(dp_ok.overflow_rows)
    assert [r.drink_name for r in dp_ok.overflow_rows] == [
        "フレッシュビネガー",
        "初星ホエイプロテイン",
        "厳選初星マキアート",
        "アイスコーヒー",
    ]

    # Negative 1: bottom HUD drink tile (`y > footer.box[1]`) must NOT bind to Row 0.
    v_hud = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "読取不能な効果テキスト0", 0.226, 0.340, 0.440, 0.026),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        _el("text", "スキルカード使用数追加+1", 0.226, 0.525, 0.440, 0.026),
        _el("text", "集中+3", 0.226, 0.635, 0.440, 0.026),
        _el("button", "絶好調2ターン 手札をすべてレッスン中強化", 0.076, 0.715, 0.850, 0.088, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        El("tile", (0.060, 0.900, 0.080, 0.050), "烏龍茶", tile_class="drink"),
    )
    dp_hud = produce.parse_drink_offers(v_hud)
    produce._bind_overflow_rows(v_hud, dp_hud)
    produce._resolve_overflow_names(dp_hud.overflow_rows)
    assert dp_hud.overflow_rows[0].drink_name is None

    # Negative 2: ambiguous tiles (2 tiles matching Row 0, and 1 tall tile spanning Row 1 + Row 2) must NOT bind.
    v_ambig = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        El("tile", (0.096, 0.318, 0.090, 0.080), "フレッシュビネガー", tile_class="drink"),
        El("tile", (0.120, 0.318, 0.090, 0.080), "烏龍茶", tile_class="drink"),
        _el("text", "読取不能な効果テキスト0", 0.226, 0.340, 0.440, 0.026),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        El("tile", (0.096, 0.500, 0.112, 0.180), "厳選初星マキアート", tile_class="drink"),
        _el("text", "読取不能な効果テキスト1", 0.226, 0.525, 0.440, 0.026),
        _el("text", "読取不能な効果テキスト2", 0.226, 0.635, 0.440, 0.026),
        _el("button", "集中+3", 0.076, 0.715, 0.850, 0.088, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
    )
    dp_ambig = produce.parse_drink_offers(v_ambig)
    produce._bind_overflow_rows(v_ambig, dp_ambig)
    produce._resolve_overflow_names(dp_ambig.overflow_rows)
    assert dp_ambig.overflow_rows[0].drink_name is None
    assert dp_ambig.overflow_rows[1].drink_name is None
    assert dp_ambig.overflow_rows[2].drink_name is None


def test_pdrink_overflow_disconnected_buttons_and_kana_fold_without_tiles():
    """Small disconnected buttons on unselected rows must not set `selected=True`,
    and katakana `すベて` resolves cleanly without drink tiles."""
    v = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.096, 0.767, 0.049, state="secondary"),
        _el("text", "受け取ったドリンク", 0.082, 0.267, 0.393, 0.028),
        _el("text", "手札をすベてレッスン中強化 体力回復3", 0.226, 0.340, 0.550, 0.026),
        _el("text", "手持ちのドリンク", 0.082, 0.445, 0.348, 0.028),
        # Narrow pair (`span_w = 0.46 < 0.65`) on Row 1 -> must remain unselected.
        _el("button", "スキルカード使用数", 0.220, 0.505, 0.200, 0.055, state="secondary"),
        _el("button", "追加+1", 0.480, 0.505, 0.200, 0.055, state="secondary"),
        # Wide-gap sparse pair (`span_w = 0.74`, `covered_w = 0.32 < 0.80 * 0.74`) on Row 2 -> must remain unselected.
        _el("button", "以降、ターン", 0.080, 0.615, 0.160, 0.055, state="secondary"),
        _el("button", "終了時、集中+1", 0.660, 0.615, 0.160, 0.055, state="secondary"),
        _el("button", "集中+3", 0.076, 0.715, 0.850, 0.088, state="dim"),
        _el("button", "残す", 0.324, 0.876, 0.354, 0.062, state="dim"),
        _el("text", "あと2個選択", 0.383, 0.902, 0.567, 0.070),
    )
    dp = produce.parse_drink_offers(v)
    produce._bind_overflow_rows(v, dp)
    produce._resolve_overflow_names(dp.overflow_rows)
    assert [r.selected for r in dp.overflow_rows] == [False, False, False, True]
    assert dp.overflow_rows[0].drink_name == "フレッシュビネガー"

    # Direct `_resolve_overflow_names` unit check with katakana `ベ` and no tiles.
    row = produce.OverflowDrinkRow(0, "received", "手札をすベてレッスン中強化 体力回復3", (0.875, 0.36), False, None)
    produce._resolve_overflow_names([row])
    assert row.drink_name == "フレッシュビネガー"


def test_post_final_exam_mv_uses_240_retry_budget_without_setting_persisted_post_produce(tmp_path: Path, monkeypatch):
    """Passing W18 `exam_ranking` grants the 240-retry MV budget in memory (surviving 95 blank MV frames
    into `event_choice`) while keeping persisted `state.post_produce` False until `result`;
    W10 and failed W18 `exam_ranking` stay bounded at `UNKNOWN_LOADING_MAX_RETRIES` (85)."""
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    idol = "葛城リーリヤ【Agitato】"
    saved_snapshots: list[tuple[str, bool, str | None]] = []
    orig_save_run = produce.save_run

    def spy_save_run(data_dir: Path, st: produce.ProduceState, event=None):
        p = orig_save_run(data_dir, st, event)
        payload = json.loads(p.read_text())
        saved_snapshots.append((st.run_id, bool(payload.get("post_produce")), (event or {}).get("screen")))
        return p

    monkeypatch.setattr(produce, "save_run", spy_save_run)

    def _exam_pass(ts: float) -> View:
        return _view(
            _el("text", "1st 葛城リーリヤ 19,601Pt", 0.1, 0.25, 0.6, 0.04),
            _el("text", "2nd 有村麻央 12,225Pt", 0.1, 0.35, 0.6, 0.04),
            _el("button", "次へ", 0.35, 0.86, 0.30, 0.06, state="primary"),
            ts=ts,
        )

    def _exam_fail(ts: float) -> View:
        return _view(
            _el("text", "不合格", 0.04, 0.10, 0.20, 0.04),
            _el("text", "1st 葛城リーリヤ 19,601Pt", 0.1, 0.25, 0.6, 0.04),
            _el("text", "4th 葛城リーリヤ 5,000Pt", 0.1, 0.35, 0.6, 0.04),
            _el("button", "次へ", 0.35, 0.86, 0.30, 0.06, state="primary"),
            ts=ts,
        )

    def _story(ts: float) -> View:
        return _view(
            _el("button", "SKIP", 0.78, 0.04, 0.18, 0.05, state="primary"),
            _el("text", "リーリヤ", 0.12, 0.72, 0.40, 0.04),
            _el("text", "最高のステージでした！", 0.12, 0.78, 0.76, 0.04),
            ts=ts,
        )

    def _result_eval(ts: float) -> View:
        return produce._as_view({
            "ts": ts,
            "elements": [
                {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
                {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "12500"},
                {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "S"},
                {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
            ],
        })

    def _result_done(ts: float) -> View:
        return _view(
            _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
            _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
            ts=ts,
        )

    # 1. Passing W18 `exam_ranking` -> 95 empty MV frames -> `event_choice` (`post_produce` stays False) -> `result`.
    d1 = tmp_path / "w18_pass"
    prior1 = produce.ProduceState(
        run_id="prior-w18-pass",
        idol=idol,
        dry_run=False,
        campaign_origin="prior-w18-pass",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=20,
        max_stamina=36,
        history=[{"week": 18, "screen": "week_schedule"}],
    )
    produce.save_run(d1, prior1)
    saved_snapshots.clear()

    ts = 3000.0
    views1: list[View] = [_exam_pass(ts)]
    for _ in range(95):
        ts += 1.0
        views1.append(_view(ts=ts))
    views1.extend([_story(ts + 1.0), _result_eval(ts + 2.0), _result_done(ts + 3.0)])

    run1 = FakeProduceRun(
        views1,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior1.run_id, "max_steps": "120"},
        data_dir=d1,
    )
    summary1 = asyncio.run(produce.produce_play(run1))
    assert "produce complete: rank S, score 12,500" in summary1
    assert [lbl for lbl, _, _ in run1.taps] == ["次へ", "SKIP", "TAPで次へ", "完了"]
    assert any(f"(95/{produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES})" in msg for _, msg in run1.steps)
    pre_result_saves = [(pp, scr) for rid, pp, scr in saved_snapshots if rid != prior1.run_id and scr != "result"]
    assert pre_result_saves
    assert all(pp is False for pp, _ in pre_result_saves)
    assert any(pp is True and scr == "result" for rid, pp, scr in saved_snapshots if rid != prior1.run_id)

    # 2. Resumed checkpoint whose `prior_history` already contains a passing W18 `exam_ranking`
    #    also initializes `post_final_mv_budget=True` cleanly and survives 95 MV frames.
    d2 = tmp_path / "w18_resumed_mv"
    prior2 = produce.ProduceState(
        run_id="prior-w18-mv",
        idol=idol,
        dry_run=False,
        campaign_origin="prior-w18-mv",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=20,
        max_stamina=36,
        post_produce=False,
        history=[{"week": 18, "screen": "exam_ranking", "recommendation": {"failed": False}}],
    )
    produce.save_run(d2, prior2)
    ts = 4000.0
    views2: list[View] = [_story(ts)]
    for _ in range(95):
        ts += 1.0
        views2.append(_view(ts=ts))
    views2.extend([_result_eval(ts + 1.0), _result_done(ts + 2.0)])
    run2 = FakeProduceRun(
        views2,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior2.run_id, "max_steps": "120"},
        data_dir=d2,
    )
    summary2 = asyncio.run(produce.produce_play(run2))
    assert "produce complete: rank S, score 12,500" in summary2
    assert any(f"(95/{produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES})" in msg for _, msg in run2.steps)

    # 3. Negative checks: W10 passing `exam_ranking` AND failed W18 `exam_ranking` still stop at 85.
    for tag, week, first in (("w10_pass", 10, _exam_pass(5000.0)), ("w18_fail", 18, _exam_fail(6000.0))):
        d_neg = tmp_path / tag
        p_neg = produce.ProduceState(
            run_id=f"prior-{tag}",
            idol=idol,
            dry_run=False,
            campaign_origin=f"prior-{tag}",
            week=week,
            total_weeks=18,
            midterm_week=10,
            stamina=20,
            max_stamina=36,
            history=[{"week": week, "screen": "week_schedule"}],
        )
        produce.save_run(d_neg, p_neg)
        t_cur = first.ts
        v_neg: list[View] = [first]
        for _ in range(95):
            t_cur += 1.0
            v_neg.append(_view(ts=t_cur))
        v_neg.append(_story(t_cur + 1.0))
        r_neg = FakeProduceRun(
            v_neg,
            args={"dry_run": "0", "idol": idol, "resume_campaign": p_neg.run_id, "max_steps": "120"},
            data_dir=d_neg,
        )
        out_neg = asyncio.run(produce.produce_play(r_neg))
        assert out_neg == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_LOADING_MAX_RETRIES} step(s)"
        assert [lbl for lbl, _, _ in r_neg.taps] == ["次へ"]
        assert any(f"({produce.UNKNOWN_LOADING_MAX_RETRIES}/{produce.UNKNOWN_LOADING_MAX_RETRIES})" in msg for _, msg in r_neg.steps)


def test_keep_final_arms_post_final_mv_budget_normal_and_review_resume(tmp_path: Path, monkeypatch):
    """Passing Final Exam `keep_final` (both on a normal run after battle handoff AND after
    `review_resume.recover`) arms `post_final_mv_budget` past 85 empty and `960x540` landscape MV
    frames (including stray stage-text OCR frames), while a failed `keep_final` stays bounded at 85."""
    from gk.agent import final_retry, review_resume

    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    idol = "葛城リーリヤ【白線】"

    def _exam_ranking(ts: float, *, failed: bool = False) -> View:
        els = [
            _el("text", "1st 有村麻央 386,351Pt", 0.1, 0.25, 0.6, 0.04),
            _el("text", "2nd 葛城リーリヤ 267,673Pt", 0.1, 0.35, 0.6, 0.04),
            _el("button", "再挑戦", 0.12, 0.86, 0.30, 0.06, state="secondary"),
            _el("button", "次へ", 0.55, 0.86, 0.30, 0.06, state="primary"),
        ]
        if failed:
            els.insert(0, _el("text", "不合格", 0.04, 0.10, 0.20, 0.04))
        return View(els, ts=ts, size=(540, 960))

    def _mv_frames(start_ts: float, count: int = 95) -> tuple[list[View], float]:
        frames: list[View] = []
        ts = start_ts
        for i in range(count):
            ts += 1.0
            if i % 15 == 5:
                # Landscape 960x540 MV frame with stray OCR text from stage graphics/lyrics
                frames.append(View([_el("text", "♪", 0.45, 0.82, 0.10, 0.05)], ts=ts, size=(960, 540)))
            elif i % 3 == 0:
                frames.append(View([], ts=ts, size=(960, 540)))
            else:
                frames.append(View([], ts=ts))
        return frames, ts

    def _story(ts: float) -> View:
        return View(
            [
                _el("button", "SKIP", 0.78, 0.04, 0.18, 0.05, state="primary"),
                _el("text", "リーリヤ", 0.12, 0.72, 0.40, 0.04),
                _el("text", "最高のステージでした！", 0.12, 0.78, 0.76, 0.04),
            ],
            ts=ts,
            size=(540, 960),
        )

    def _result_eval(ts: float) -> View:
        return produce._as_view({
            "ts": ts,
            "size": [540, 960],
            "elements": [
                {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
                {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "17128"},
                {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "SS"},
                {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
            ],
        })

    def _result_done(ts: float) -> View:
        return View(
            [
                _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
                _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
            ],
            ts=ts,
            size=(540, 960),
        )

    def _make_fake_review(*, rank: int = 2):
        async def fake_review(r, root, state, guard, view, report):
            assert state.retry_context is not None
            state.retry_context = None
            nxt = next(b for b in view.all("button") if produce._clean(b.text) == "次へ")
            report["retry_review"] = {
                "payment": {"currency": "free", "amount": 0, "display": "本日あと1回無料"},
                "forecast": {"retry": False, "reason": "keep: lower net gain < 0"},
                "observed": {"score": 267673, "rank": rank, "rivals": [386351, 258746, 136225, 129624]},
                "summary": "keep: lower net gain < 0",
            }
            report["recommendation"] = {"action": "keep_final", "reason": "keep: lower net gain < 0"}
            report["planned_tap"] = {"label": nxt.text, "point": list(nxt.centre), "reason": "keep: lower net gain < 0"}
            return view
        return fake_review

    monkeypatch.setattr(final_retry, "review", _make_fake_review(rank=2))

    # 1. `review_resume.recover` path (Run #4 exact bug: `retry_context` armed at startup,
    #    then `keep_final` taps `次へ` on W18 `exam_ranking` -> 95 empty/landscape 960x540 MV frames).
    d1 = tmp_path / "keep_final_review_resume"
    prior1 = produce.ProduceState(
        run_id="prior-keep-resume",
        idol=idol,
        dry_run=False,
        campaign_origin="prior-keep-resume",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=20,
        max_stamina=36,
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        history=[{"week": 18, "screen": "lesson_or_exam"}],
    )
    produce.save_run(d1, prior1)

    async def fake_recover(run, root, state, source, first, guard):
        state.retry_context = {"origin": state.campaign_origin, "idol": state.idol, "outcome": "合格"}
        return first

    monkeypatch.setattr(review_resume, "recover", fake_recover)
    mv1, ts1 = _mv_frames(5000.0, 95)
    views1 = [_exam_ranking(5000.0), *mv1, _story(ts1 + 1.0), _result_eval(ts1 + 2.0), _result_done(ts1 + 3.0)]
    run1 = FakeProduceRun(
        views1,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior1.run_id, "max_steps": "120"},
        data_dir=d1,
    )
    summary1 = asyncio.run(produce.produce_play(run1))
    assert "produce complete: rank SS, score 17,128" in summary1
    assert [lbl for lbl, _, _ in run1.taps] == ["次へ", "SKIP", "TAPで次へ", "完了"]
    assert any(f"(95/{produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES})" in msg for _, msg in run1.steps)

    # 2. Normal in-run path (battle handoff sets `state.retry_context`, then W18 `exam_ranking`
    #    `keep_final` taps `次へ` -> 95 empty/landscape 960x540 MV frames -> result).
    d2 = tmp_path / "keep_final_normal"
    prior2 = produce.ProduceState(
        run_id="prior-keep-normal",
        idol=idol,
        dry_run=False,
        campaign_origin="prior-keep-normal",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=20,
        max_stamina=36,
        history=[{"week": 18, "screen": "week_schedule"}],
    )
    produce.save_run(d2, prior2)

    async def fake_handoff(run, state, *, think, guard, view):
        state.last_battle_spec = {"kind": "final", "week": 18, "turns": 12}
        state.retry_context = {"origin": state.campaign_origin, "idol": state.idol, "outcome": "合格"}
        return {"is_lesson": False, "outcome": "合格"}

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_handoff)
    battle_view = View(
        [
            _el("text", "最終試験", 0.05, 0.04, 0.25, 0.04),
            _el("text", "残り12ターン", 0.72, 0.04, 0.24, 0.04),
            _el("text", "目標 10,000", 0.35, 0.08, 0.30, 0.04),
            _el("text", "元気 0", 0.10, 0.62, 0.20, 0.04),
            _el("text", "体力 20/36", 0.10, 0.67, 0.25, 0.04),
        ],
        ts=6000.0,
        size=(540, 960),
    )
    mv2, ts2 = _mv_frames(6005.0, 95)
    views2 = [_story(5999.0), battle_view, _exam_ranking(6005.0), *mv2, _story(ts2 + 1.0), _result_eval(ts2 + 2.0), _result_done(ts2 + 3.0)]
    run2 = FakeProduceRun(
        views2,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior2.run_id, "max_steps": "125"},
        data_dir=d2,
    )
    summary2 = asyncio.run(produce.produce_play(run2))
    assert "produce complete: rank SS, score 17,128" in summary2
    assert [lbl for lbl, _, _ in run2.taps] == ["SKIP", "次へ", "SKIP", "TAPで次へ", "完了"]
    assert any(f"(95/{produce.UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES})" in msg for _, msg in run2.steps)

    # 3. Negative check: failed W18 `keep_final` (rank 4) on portrait empty frames stays bounded at 85.
    monkeypatch.setattr(final_retry, "review", _make_fake_review(rank=4))
    d3 = tmp_path / "keep_final_failed"
    prior3 = produce.ProduceState(
        run_id="prior-keep-failed",
        idol=idol,
        dry_run=False,
        campaign_origin="prior-keep-failed",
        week=18,
        total_weeks=18,
        midterm_week=10,
        stamina=20,
        max_stamina=36,
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        history=[{"week": 18, "screen": "lesson_or_exam"}],
    )
    produce.save_run(d3, prior3)
    ts3 = 7000.0
    views3: list[View] = [_exam_ranking(ts3, failed=True)]
    for _ in range(95):
        ts3 += 1.0
        views3.append(View([], ts=ts3, size=(540, 960)))
    run3 = FakeProduceRun(
        views3,
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior3.run_id, "max_steps": "120"},
        data_dir=d3,
    )
    summary3 = asyncio.run(produce.produce_play(run3))
    assert summary3 == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_LOADING_MAX_RETRIES} step(s)"
    assert any(f"({produce.UNKNOWN_LOADING_MAX_RETRIES}/{produce.UNKNOWN_LOADING_MAX_RETRIES})" in msg for _, msg in run3.steps)


def test_retryable_comm_error_in_loop_and_resume_preflight_with_safety_guards(tmp_path: Path, monkeypatch):
    """Transient `通信エラー` dialogs tap `リトライ` max 3 times in-loop and recover `resume_campaign`
    behind `通信エラー`, while fatal/update/dim/title-only interrupts never tap `タイトルへ` or retry."""
    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    def _comm_err(ts: float, title: str = "通信エラー", msg: str = "通信中にエラーが発生しました。", btn: str = "リトライ", btn_state: str = "primary") -> View:
        return _view(
            _el("dialog", title, 0.037, 0.7073, 0.9259, 0.199),
            _el("button", title, 0.037, 0.7073, 0.7667, 0.049, state="secondary"),
            _el("text", msg, 0.0759, 0.7812, 0.8426, 0.0271),
            _el("button", "メタイトルヘ", 0.12, 0.875, 0.35, 0.0625, state="secondary"),
            _el("button", btn, 0.52, 0.875, 0.35, 0.0625, state=btn_state),
            ts=ts,
        )

    # 1. Helper positive & classifier preservation checks.
    pos_v = _comm_err(10.0)
    assert produce.inspect_produce_screen(pos_v).kind == "unknown"
    assert produce.inspect_produce_screen(pos_v).cues == ("system_interrupt",)
    btn_pos = produce._retryable_comm_error_btn(pos_v)
    assert btn_pos is not None and btn_pos.text == "リトライ"
    btn_alt = produce._retryable_comm_error_btn(_comm_err(11.0, title="通信エラ-", msg="通信に失敗しました。", btn="再試行"))
    assert btn_alt is not None and btn_alt.text == "再試行"

    # Negative helper safety checks: fatal, update, maintenance, date change, dim, missing msg, title-only.
    fatal_v = _view(
        _el("dialog", "通信エラ-", 0.037, 0.7073, 0.9259, 0.199),
        _el("text", "別の端末でログインされたか、アクセストークンの有効", 0.0759, 0.7812, 0.8426, 0.0271),
        _el("text", "期限が切れたため、タイトルへ戻ります。", 0.0741, 0.8104, 0.6278, 0.0271),
        _el("button", "× タイトルヘ", 0.3222, 0.875, 0.3556, 0.0625, state="primary"),
        _el("button", "リトライ", 0.52, 0.875, 0.35, 0.0625, state="primary"),
        ts=12.0,
    )
    assert produce._retryable_comm_error_btn(fatal_v) is None
    for bad in (
        _comm_err(13.0, msg="メンテナンス中です。"),
        _comm_err(14.0, title="日付変更", msg="日付が変わりました。通信中にエラーが発生しました。"),
        _comm_err(15.0, title="データ更新", msg="通信中にエラーが発生しました。"),
        _comm_err(16.0, title="デタ更新", msg="通信中にエラーが発生しました。"),
        _comm_err(17.0, btn_state="dim"),
        _comm_err(18.0, msg="エラーコード: 500"),
        _view(
            _el("dialog", "通信エラー", 0.037, 0.7073, 0.9259, 0.199),
            _el("text", "通信中にエラーが発生しました。", 0.0759, 0.7812, 0.8426, 0.0271),
            _el("button", "タイトルへ", 0.32, 0.875, 0.35, 0.0625, state="primary"),
            ts=19.0,
        ),
    ):
        assert produce._retryable_comm_error_btn(bad) is None

    # 2. In-loop: 3 consecutive retries recover into `story` -> `完了`; 4th+ stops safely after max 3 taps.
    idol = "葛城リーリヤ【Agitato】"
    story_v = _view(
        _el("button", "SKIP", 0.78, 0.04, 0.18, 0.05, state="primary"),
        _el("text", "リーリヤ", 0.12, 0.72, 0.40, 0.04),
        _el("text", "最高のステージでした！", 0.12, 0.78, 0.76, 0.04),
        ts=200.0,
    )
    res_eval = produce._as_view({
        "ts": 201.0,
        "elements": [
            {"kind": "text", "box": [0.22, 0.14, 0.56, 0.045], "text": "最終プロデュース評価"},
            {"kind": "text", "box": [0.36, 0.36, 0.28, 0.06], "text": "12500"},
            {"kind": "text", "box": [0.43, 0.25, 0.14, 0.08], "text": "S"},
            {"kind": "text", "box": [0.3741, 0.876, 0.2537, 0.0385], "text": "TAPで次へ"},
        ],
    })
    res_done = _view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=202.0,
    )

    d_loop3 = tmp_path / "loop3"
    prior_loop3 = produce.ProduceState(
        run_id="prior-loop3", idol=idol, dry_run=False, campaign_origin="prior-loop3",
        week=17, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 17, "screen": "week_schedule"}],
    )
    produce.save_run(d_loop3, prior_loop3)
    run3 = FakeProduceRun(
        [story_v, _comm_err(200.1), _comm_err(200.2), _comm_err(200.3), story_v, res_eval, res_done],
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior_loop3.run_id, "max_steps": "20"},
        data_dir=d_loop3,
    )
    out3 = asyncio.run(produce.produce_play(run3))
    assert "produce complete: rank S, score 12,500" in out3
    assert [lbl for lbl, _, _ in run3.taps] == ["SKIP", "リトライ", "リトライ", "リトライ", "SKIP", "TAPで次へ", "完了"]

    d_loop4 = tmp_path / "loop4"
    prior_loop4 = produce.ProduceState(
        run_id="prior-loop4", idol=idol, dry_run=False, campaign_origin="prior-loop4",
        week=17, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 17, "screen": "week_schedule"}],
    )
    produce.save_run(d_loop4, prior_loop4)
    run4 = FakeProduceRun(
        [story_v, *(_comm_err(300.0 + i) for i in range(10))],
        args={"dry_run": "0", "idol": idol, "resume_campaign": prior_loop4.run_id, "max_steps": "20"},
        data_dir=d_loop4,
    )
    out4 = asyncio.run(produce.produce_play(run4))
    assert out4.startswith("stopped safely on unknown screen")
    assert [lbl for lbl, _, _ in run4.taps] == ["SKIP", "リトライ", "リトライ", "リトライ"]

    # 3. `resume_campaign` preflight behind `通信エラー`: settles onto `event_choice` AND post-final `result`,
    #    while fatal `別の端末` stops cleanly without tapping anything.
    class PredicateRun(FakeProduceRun):
        async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
            while True:
                v = self.views[min(self.idx, len(self.views) - 1)]
                if self.idx < len(self.views) - 1:
                    self.idx += 1
                if want(v):
                    return v
                if self.idx >= len(self.views) - 1 and not want(v):
                    raise TimeoutError(what)

    d_pre_ev = tmp_path / "preflight_ev"
    p_pre_ev = produce.ProduceState(
        run_id="p-pre-ev", idol=idol, dry_run=False, campaign_origin="p-pre-ev",
        week=17, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 17, "screen": "week_schedule"}],
    )
    produce.save_run(d_pre_ev, p_pre_ev)
    def _with_ts(view: View, ts: float) -> View:
        return produce._as_view({
            "ts": ts,
            "elements": [
                {"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state}
                for e in view.elements
            ],
        })

    run_pre_ev = PredicateRun(
        [_comm_err(400.0), _comm_err(401.0), _view(ts=402.0), _with_ts(story_v, 403.0), _with_ts(res_eval, 404.0), _with_ts(res_done, 405.0)],
        args={"dry_run": "0", "idol": idol, "resume_campaign": p_pre_ev.run_id, "max_steps": "20"},
        data_dir=d_pre_ev,
    )
    out_pre_ev = asyncio.run(produce.produce_play(run_pre_ev))
    assert "produce complete: rank S, score 12,500" in out_pre_ev
    assert [lbl for lbl, _, _ in run_pre_ev.taps] == ["リトライ", "SKIP", "TAPで次へ", "完了"]

    d_pre_res = tmp_path / "preflight_res"
    p_pre_res = produce.ProduceState(
        run_id="p-pre-res", idol=idol, dry_run=False, campaign_origin="p-pre-res",
        week=18, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 18, "screen": "exam_ranking", "recommendation": {"failed": False}}],
    )
    produce.save_run(d_pre_res, p_pre_res)
    run_pre_res = PredicateRun(
        [_comm_err(500.0), _comm_err(501.0), _view(ts=502.0), produce._as_view({**res_eval.__dict__, "ts": 503.0, "elements": [{"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state} for e in res_eval.elements]}), produce._as_view({**res_done.__dict__, "ts": 504.0, "elements": [{"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state} for e in res_done.elements]})],
        args={"dry_run": "0", "idol": idol, "resume_campaign": p_pre_res.run_id, "max_steps": "20"},
        data_dir=d_pre_res,
    )
    out_pre_res = asyncio.run(produce.produce_play(run_pre_res))
    assert "produce complete: rank S, score 12,500" in out_pre_res
    assert [lbl for lbl, _, _ in run_pre_res.taps] == ["リトライ", "TAPで次へ", "完了"]

    d_fatal = tmp_path / "preflight_fatal"
    p_fatal = produce.ProduceState(
        run_id="p-fatal", idol=idol, dry_run=False, campaign_origin="p-fatal",
        week=17, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 17, "screen": "week_schedule"}],
    )
    produce.save_run(d_fatal, p_fatal)
    run_fatal = FakeProduceRun(
        [fatal_v],
        args={"dry_run": "0", "idol": idol, "resume_campaign": p_fatal.run_id, "max_steps": "20"},
        data_dir=d_fatal,
    )
    out_fatal = asyncio.run(produce.produce_play(run_fatal))
    assert out_fatal.startswith("stopped safely: unverified receipt")
    assert not run_fatal.taps

    # 4. Occluded `リトライ` fallback (`_resolve_retryable_comm_error_btn`):
    #    4-element scene (`dialog`, `通信エラー`, `通信中にエラーが発生しました`, left secondary `メタイトルヘ`)
    #    with NO `リトライ` element in `View` recovers `El('button', (0.5184, 0.875, 0.3556, 0.0625), 'リトライ', 'primary')`
    #    when frame has orange primary fill + OCR confirms `リトライ`, and rejects centered/grey/wrong-text cases.
    import cv2
    import numpy as np

    def _occluded_comm(ts: float, title_x: float = 0.1259, title_txt: str = "メタイトルヘ") -> View:
        return _view(
            _el("dialog", "通信エラー", 0.037, 0.7073, 0.9259, 0.199),
            _el("button", "通信エラー", 0.037, 0.7073, 0.7667, 0.049, state="secondary"),
            _el("text", "通信中にエラーが発生しました。", 0.0759, 0.7812, 0.8426, 0.0271),
            _el("button", title_txt, title_x, 0.875, 0.3556, 0.0625, state="secondary"),
            ts=ts,
        )

    orange_frame = np.zeros((960, 540, 3), dtype=np.uint8)
    rx0, ry0 = int(0.5184 * 540), int(0.875 * 960)
    rx1, ry1 = int((0.5184 + 0.3556) * 540), int((0.875 + 0.0625) * 960)
    cv2.rectangle(orange_frame, (rx0, ry0), (rx1, ry1), (10, 140, 255), -1)
    cv2.putText(orange_frame, "RETRY", (rx0 + 20, ry0 + 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)

    grey_frame = np.full((960, 540, 3), 120, dtype=np.uint8)
    ocr_calls: list[tuple[int, int, bool]] = []

    def _make_reader(text: str):
        def _reader(img, *, ocr_only: bool = False):
            ocr_calls.append((img.shape[0], img.shape[1], ocr_only))
            return {"elements": [{"kind": "text", "box": [0.1, 0.2, 0.8, 0.6], "text": text}]}
        return _reader

    def _frame_fn(img):
        async def _get():
            return img
        return _get

    occ_v = _occluded_comm(600.0)
    assert produce._is_retryable_comm_error_view(occ_v) is True
    assert produce._retryable_comm_error_btn(occ_v) is None
    r_occ = SimpleNamespace(
        frame=_frame_fn(orange_frame),
        service=SimpleNamespace(reader=_make_reader("リトライ")),
    )
    resolved = asyncio.run(produce._resolve_retryable_comm_error_btn(r_occ, occ_v))
    assert resolved is not None
    assert resolved.kind == "button" and resolved.text == "リトライ" and resolved.state == "primary"
    assert resolved.box == pytest.approx((0.5184, 0.875, 0.3556, 0.0625))
    assert len(ocr_calls) == 1 and ocr_calls[0][2] is True

    # Negative (a): centered `× タイトルへ` fails left-half guard before touching frame or OCR.
    ocr_calls.clear()
    centered_v = _occluded_comm(601.0, title_x=0.3222, title_txt="× タイトルへ")
    r_fail_frame = SimpleNamespace(
        frame=lambda: (_ for _ in ()).throw(AssertionError("frame must not be read on centered button")),
        service=SimpleNamespace(reader=_make_reader("リトライ")),
    )
    assert asyncio.run(produce._resolve_retryable_comm_error_btn(r_fail_frame, centered_v)) is None
    assert ocr_calls == []

    # Negative (b): non-orange/grey right half returns None before calling OCR.
    ocr_calls.clear()
    r_grey = SimpleNamespace(
        frame=_frame_fn(grey_frame),
        service=SimpleNamespace(reader=_make_reader("リトライ")),
    )
    assert asyncio.run(produce._resolve_retryable_comm_error_btn(r_grey, occ_v)) is None
    assert ocr_calls == []

    # Negative (c): orange right half whose OCR reads `"決定"` / `"購入"` instead of `"リトライ"`/`"再試行"` returns None.
    for wrong_lbl in ("決定", "購入"):
        ocr_calls.clear()
        r_wrong = SimpleNamespace(
            frame=_frame_fn(orange_frame),
            service=SimpleNamespace(reader=_make_reader(wrong_lbl)),
        )
        assert asyncio.run(produce._resolve_retryable_comm_error_btn(r_wrong, occ_v)) is None
        assert len(ocr_calls) == 2  # padded canvas + raw crop fallback both checked

    # End-to-end `resume_campaign` preflight with occluded `通信エラー`, verifying post-retry `settled` wait
    # rejects BOTH another occluded `通信エラー` frame (`not _is_retryable_comm_error_view`) and loading frames.
    class OccludedPredicateRun(PredicateRun):
        def __init__(self, views: list[View], *, args: dict[str, str], data_dir: Path, reader):
            super().__init__(views, args=args, data_dir=data_dir)
            self.service = SimpleNamespace(cfg=SimpleNamespace(data=data_dir), reader=reader)

        async def frame(self):
            return orange_frame

    d_pre_occ = tmp_path / "preflight_occluded"
    p_pre_occ = produce.ProduceState(
        run_id="p-pre-occ", idol=idol, dry_run=False, campaign_origin="p-pre-occ",
        week=17, total_weeks=18, midterm_week=10, stamina=20, max_stamina=36,
        history=[{"week": 17, "screen": "week_schedule"}],
    )
    produce.save_run(d_pre_occ, p_pre_occ)
    run_pre_occ = OccludedPredicateRun(
        [
            _occluded_comm(600.0),
            _occluded_comm(601.0),
            _occluded_comm(602.0),  # must be rejected by `not _is_retryable_comm_error_view(v)`
            _view(ts=603.0),        # must be rejected by `not _is_loading_or_transition_scene(v)`
            _with_ts(story_v, 604.0),
            _with_ts(res_eval, 605.0),
            _with_ts(res_done, 606.0),
        ],
        args={"dry_run": "0", "idol": idol, "resume_campaign": p_pre_occ.run_id, "max_steps": "20"},
        data_dir=d_pre_occ,
        reader=_make_reader("リトライ"),
    )
    out_pre_occ = asyncio.run(produce.produce_play(run_pre_occ))
    assert "produce complete: rank S, score 12,500" in out_pre_occ
    assert [lbl for lbl, _, _ in run_pre_occ.taps] == ["リトライ", "SKIP", "TAPで次へ", "完了"]


def test_popup_reward_memory_card_unmatched_tile_and_icon_prefix(tmp_path: Path):
    """Live regression (`20261218-082905` steps 20–23 / `paused_w1_popup_reward.jpg`):
    when a `メモリー効果` popup's card `tile` is detected with empty `text` (`ゆるふわおしゃべり`),
    both `scout_scene` and `_scout_live_scene` must resolve `memory_card` from the anchored card
    caption / icon-prefixed detail banner (`困 ゆるふわおしゃべり`), record the card in `st.deck`,
    and emit an anchored `planned_tap` on `メモリー効果` even right after an earlier `手拍子+` popup."""
    guard = ProduceGuard()

    def _yurufuwa_view(*, include_caption: bool = True, ts: float = 20.0) -> View:
        els = [
            _el("button", "中間まで 週", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("button", "メモリー効果", 0.4222, 0.3312, 0.3185, 0.0375, state="primary"),
            _el("button", "困 ゆるふわおしゃべり", 0.1056, 0.6594, 0.7889, 0.0448, state="secondary"),
            _el("text", "45/45", 0.4519, 0.05, 0.1481, 0.0281),
            _el("text", "80", 0.5389, 0.0833, 0.0704, 0.0281),
            _el("text", "体力消費4", 0.1815, 0.7125, 0.1685, 0.0281),
            _el("text", "やる気+3", 0.2407, 0.7396, 0.163, 0.0281),
            _el("text", "元気の60%分パラメータ上昇", 0.2389, 0.7688, 0.4611, 0.026),
            _el("text", "レッスン中1回", 0.1204, 0.799, 0.2296, 0.024),
            El("tile", (0.3667, 0.4375, 0.2685, 0.1719), "", tile_class="card"),
        ]
        if include_caption:
            els.append(_el("text", "ゆるふわおしゃべり", 0.3722, 0.6083, 0.2556, 0.0208))
        return _view(*els, ts=ts)

    # 1. `scout_scene`: exact live step-20 frame and icon-prefix-only frame both resolve `ゆるふわおしゃべり`.
    for include_caption in (True, False):
        v = _yurufuwa_view(include_caption=include_caption)
        st = produce.ProduceState(run_id=f"t-mem-yurufuwa-{include_caption}", idol="葛城リーリヤ【白線】", week=1)
        rep = produce.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["parsed"]["acquired_card"] == "ゆるふわおしゃべり"
        assert rep["recommendation"] == {
            "action": "dismiss_popup",
            "cues": ["メモリー効果"],
            "memory_card": "ゆるふわおしゃべり",
        }
        assert rep["planned_tap"]["label"] == "メモリー効果"
        assert rep["planned_tap"]["point"] == pytest.approx([0.4222 + 0.3185 / 2, 0.3312 + 0.0375 / 2])
        assert "ゆるふわおしゃべり" in st.deck
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. `_scout_live_scene`: immediately after step-18 `手拍子+` `メモリー効果`, step-20 `ゆるふわおしゃべり`
    # is NOT blocked by `same_receipt` and passes `_anchored_tap`.
    v_live = _yurufuwa_view(include_caption=True, ts=20.0)
    st_live = produce.ProduceState(
        run_id="t-mem-yurufuwa-live",
        idol="葛城リーリヤ【白線】",
        week=1,
        history=[{
            "ts": 18.0,
            "step": 18,
            "week": 1,
            "screen": "popup_reward",
            "recommendation": {"action": "dismiss_popup", "cues": ["メモリー効果"], "memory_card": "手拍子+"},
            "planned_tap": {"label": "メモリー効果", "point": [0.58145, 0.34995], "reason": "advance verified memory effect"},
        }],
    )
    r = FakeProduceRun([v_live], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r, v_live, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"]["action"] == "dismiss_popup"
    assert rep_live["recommendation"]["memory_card"] == "ゆるふわおしゃべり"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "メモリー効果"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.4222 + 0.3185 / 2, 0.3312 + 0.0375 / 2])


def test_popup_reward_memory_effect_ignores_header_thumbnail_tile(tmp_path: Path):
    """Live regression (`20261219-212126` steps 47–50 / `stop_step50_memory_effect_scene.json`):
    when the small memory photo thumbnail next to the `メモリー効果` header is detected as a
    card `tile` (`プライドの塊`), `scout_scene` and `_scout_live_scene` must ignore the header
    thumbnail, resolve the centered revealed card (`鳴り止まない拍手`), and emit a
    `ProduceGuard`-approved `planned_tap` on `メモリー効果`."""
    guard = ProduceGuard()

    def _step50_view(*, include_revealed_tile: bool = True, ts: float = 50.0) -> View:
        els = [
            _el("button", "メモリー効果", 0.4241, 0.3312, 0.3185, 0.0385, state="primary"),
            _el("icon", "鳴り止まない拍手", 0.3648, 0.5427, 0.2722, 0.101),
            _el("button", "鳴り止まない拍手", 0.1056, 0.6604, 0.7907, 0.0448, state="primary"),
            _el("text", "集中+4", 0.2463, 0.7146, 0.1241, 0.025),
            _el("text", "好調2ターン", 0.2481, 0.7427, 0.1926, 0.025),
            _el("text", "消費体力減少2ターン", 0.2481, 0.7698, 0.3315, 0.0271),
            _el("text", "重複不可 試験・ステージ中1回", 0.1185, 0.799, 0.4722, 0.024),
            El("tile", (0.2407, 0.325, 0.1333, 0.0583), "プライドの塊", tile_class="card"),
        ]
        if include_revealed_tile:
            els.append(El("tile", (0.3481, 0.424, 0.3074, 0.1927), "鳴り止まない拍手", tile_class="card"))
        return _view(*els, ts=ts)

    # 1. Exact step-50 scene: resolves `鳴り止まない拍手` and emits a guard-approved tap on `メモリー効果`.
    v = _step50_view(include_revealed_tile=True)
    st = produce.ProduceState(run_id="t-mem-thumb", idol="葛城リーリヤ【Agitato】", week=10)
    rep = produce.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"]["acquired_card"] == "鳴り止まない拍手"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "cues": ["メモリー効果"],
        "memory_card": "鳴り止まない拍手",
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "メモリー効果"
    assert rep["planned_tap"]["point"] == pytest.approx([0.4241 + 0.3185 / 2, 0.3312 + 0.0385 / 2])
    assert "鳴り止まない拍手" in st.deck
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. `_scout_live_scene`: immediately after step-46 `アイドル魂+` `メモリー効果`, step-50 advances cleanly.
    st_live = produce.ProduceState(
        run_id="t-mem-thumb-live",
        idol="葛城リーリヤ【Agitato】",
        week=10,
        history=[{
            "ts": 46.0,
            "step": 46,
            "week": 10,
            "screen": "popup_reward",
            "recommendation": {"action": "dismiss_popup", "cues": ["メモリー効果"], "memory_card": "アイドル魂+"},
            "planned_tap": {"label": "メモリー効果", "point": [0.58335, 0.35045], "reason": "advance verified memory effect"},
        }],
    )
    r = FakeProduceRun([v], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r, v, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"]["memory_card"] == "鳴り止まない拍手"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "メモリー効果"

    # 3. Even if the revealed card tile is missed and only the header thumbnail tile is detected,
    # `_popup_dismiss_target` still ignores the thumbnail and allows dismissing via `メモリー効果`.
    v_no_card_tile = _step50_view(include_revealed_tile=False)
    rep_fallback = produce.scout_scene(v_no_card_tile, guard=guard)
    assert rep_fallback["screen"] == "popup_reward"
    assert rep_fallback["planned_tap"] is not None
    assert rep_fallback["planned_tap"]["label"] == "メモリー効果"

    # 4. Safety guard: two real card tiles below the `メモリー効果` header must still refuse to tap.
    v_two_cards = _view(
        _el("button", "メモリー効果", 0.4241, 0.3312, 0.3185, 0.0385, state="primary"),
        _el("button", "鳴り止まない拍手", 0.1056, 0.6604, 0.7907, 0.0448, state="primary"),
        El("tile", (0.15, 0.424, 0.30, 0.1927), "鳴り止まない拍手", tile_class="card"),
        El("tile", (0.55, 0.424, 0.30, 0.1927), "アイドル魂+", tile_class="card"),
    )
    rep_two = produce.scout_scene(v_two_cards, guard=guard)
    assert rep_two["planned_tap"] is None


def test_card_pick_stale_reroll_modal_cancels_safely_and_holds_pre_modal_frame(tmp_path: Path):
    """Live regression (`20261218-102030` steps 9–14):
    1) A stale `スキルカード再抽選確認` modal with no fresh `pending_reroll` cancels via `キャンセル`
       (never `再抽選する`) in both `scout_scene` and `_scout_live_scene`.
    2) A stale pre-modal `card_pick` frame right after `reroll_offer` with unchanged `rerolls_left`
       holds `wait_reroll` and preserves `pending_reroll` until the modal appears.
    3) Both `reroll_offer` and `cancel_reroll` use `SETTLE_MODERATE_S`."""
    guard = ProduceGuard()

    def _step14_reroll_modal(*, cancel_state: str = "secondary", ts: float = 101.2) -> View:
        return _view(
            _el("button", "80", 0.3907, 0.0938, 0.2204, 0.0365, state="dim"),
            _el("button", "スキルカード再抽選確認", 0.037, 0.4938, 0.7667, 0.049, state="dim"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state=cancel_state),
            _el("button", "再抽選する", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", "40/45", 0.413, 0.0615, 0.1852, 0.0302),
            _el("text", "獲得可能なスキルカードの候補を再抽選しますか?", 0.0852, 0.5719, 0.7667, 0.0208),
            _el("text", "再抽選可能回数", 0.0833, 0.6917, 0.213, 0.024),
            _el("text", "プロデュース中にあと4回", 0.4148, 0.6937, 0.3852, 0.0177),
            ts=ts,
        )

    # 1. Stale modal (no fresh reroll request): taps `キャンセル`, never `再抽選する`.
    v_modal = _step14_reroll_modal(ts=200.0)
    st = produce.ProduceState(run_id="t-stale-reroll", idol="葛城リーリヤ【白線】", week=1)
    rep = produce.scout_scene(v_modal, st, guard=guard)
    assert rep["screen"] == "card_pick"
    assert rep["recommendation"]["action"] == "cancel_reroll"
    assert rep["planned_tap"]["label"] == "キャンセル"
    assert rep["planned_tap"]["point"] == pytest.approx([0.1259 + 0.3556 / 2, 0.875 + 0.0625 / 2])
    assert guard.check_tap(v_modal, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    r = FakeProduceRun([v_modal], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r, v_modal, st, 0, guard))
    assert rep_live["recommendation"]["action"] == "cancel_reroll"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "キャンセル"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.1259 + 0.3556 / 2, 0.875 + 0.0625 / 2])

    # If `キャンセル` is dimmed, fail closed (`wait_reroll`, `planned_tap: None`), never tap `再抽選する`.
    v_dim = _step14_reroll_modal(cancel_state="dim", ts=201.0)
    rep_dim = produce.scout_scene(v_dim, st, guard=guard)
    assert rep_dim["recommendation"]["action"] == "wait_reroll"
    assert rep_dim["planned_tap"] is None

    # 2. Stale pre-modal `card_pick` frame 0.6s after `reroll_offer` with unchanged `あと4回`:
    # preserves `pending_reroll` and waits, then confirms `再抽選する` once the modal appears.
    v_pre_modal = _view(
        _el("text", "スキルカードを選んでください", 0.25, 0.25, 0.50, 0.03),
        _el("button", "止められない想い", 0.35, 0.60, 0.30, 0.14, state="secondary"),
        _el("button", "受け取る", 0.35, 0.84, 0.30, 0.06, state="dim"),
        _el("button", "再抽選", 0.78, 0.83, 0.14, 0.05, state="secondary"),
        _el("text", "あと4回", 0.78, 0.80, 0.12, 0.025),
        ts=100.6,
    )
    st_pending = produce.ProduceState(
        run_id="t-reroll-hold",
        idol="葛城リーリヤ【白線】",
        week=1,
        pending_reroll=(100.0, 4),
    )
    rep_hold = produce.scout_scene(v_pre_modal, st_pending, guard=guard)
    assert rep_hold["recommendation"]["action"] == "wait_reroll"
    assert rep_hold["planned_tap"] is None
    assert st_pending.pending_reroll == (100.0, 4)

    # Next frame: modal arrives at t=101.2 -> `pending_reroll` is still intact -> confirms `再抽選する`.
    rep_confirm = produce.scout_scene(_step14_reroll_modal(ts=101.2), st_pending, guard=guard)
    assert rep_confirm["recommendation"]["action"] == "confirm_reroll"
    assert rep_confirm["planned_tap"]["label"] == "再抽選する"

    # 3. Settle timing: `reroll_offer` and `cancel_reroll` both use `SETTLE_MODERATE_S`.
    assert produce._post_tap_settle_s("card_pick", {"action": "reroll_offer"}, {"label": "再抽選"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("card_pick", {"action": "cancel_reroll"}, {"label": "キャンセル"}) == produce.SETTLE_MODERATE_S


def test_wide_dim_speaker_nameplate_never_misclassifies_as_event_choice():
    """Live regression (`20261218-103024` steps 65–67): post-choice dialogue where perception
    merges Asari-sensei's speaker nameplate with its grey horizontal rule (`w=0.6759`, `h=0.0344`,
    `state='dim'`) must NOT be parsed as an `event_choice` button or halt on `no_available_choice`."""
    guard = ProduceGuard()
    v = _view(
        _el("button", "授業 。三", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "あさり先生", 0.0556, 0.7083, 0.6759, 0.0344, state="dim"),
        _el("text", "35/45", 0.45, 0.051, 0.1481, 0.0281),
        _el("text", "80", 0.5389, 0.0833, 0.0722, 0.0292),
        _el("text", "-5", 0.4944, 0.5083, 0.1222, 0.0531),
        _el("text", "その調子ですよ。", 0.1037, 0.7635, 0.2833, 0.0281),
        _el("text", "二人三脚で、頑張ってください。", 0.1037, 0.7906, 0.5389, 0.0292),
        El("tile", (0.0389, 0.9104, 0.0926, 0.0531), "ブーストエキス", tile_class="drink"),
        ts=65.0,
    )
    ev = produce.parse_event_screen(v)
    assert ev.choices == []
    assert produce.classify_produce_screen(v, guard=guard) == "unknown"

    # Even when `早送り` is visible alongside the wide dim speaker nameplate, it advances dialogue
    # rather than emitting `no_available_choice`.
    v_ff = _view(*v.elements, _el("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"), ts=66.0)
    st = produce.ProduceState(run_id="t-speaker-bar", idol="葛城リーリヤ【白線】", week=2)
    rep = produce.scout_scene(v_ff, st, guard=guard)
    assert rep["screen"] == "event_choice"
    assert rep["parsed"]["choices"] == []
    assert rep["recommendation"]["action"] == "fast_forward"
    assert rep["planned_tap"]["label"] == "早送り"


def test_odekake_selected_drink_pick_and_standalone_drink_reveal(tmp_path: Path):
    """Live regression (`20261218-104532` steps 81 & 82–91 / `frame_step91.jpg`):
    1) Step 81: selected `drink_pick` (`リカバリドリンク` + `厳選初星ブレンド` + enabled `受け取る`)
       must classify as `drink_pick` (NOT `card_pick` via `受け取る...ド...選` false match) and
       confirm via `confirm_drink`.
    2) Step 91: standalone P-drink acquisition reveal banner (`ザリカバリドリンク` + `体力回復6`
       over `おでかけ` dialogue) must resolve to `popup_reward` (`リカバリドリンク`), record the
       drink, and emit an anchored `planned_tap` on `ザリカバリドリンク` in both `scout_scene` and
       `_scout_live_scene` even on a fresh resume with no prior `confirm_drink` history."""
    guard = ProduceGuard()

    # 1. Exact Step 81 OCR + tile elements.
    v_step81 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基準 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0594, state="primary"),
        _el("text", "45/45", 0.45, 0.0479, 0.15, 0.0302),
        _el("text", "リカバリドリンク", 0.337, 0.3885, 0.3241, 0.0281),
        _el("text", "NEW", 0.6389, 0.6198, 0.1037, 0.0271),
        El("tile", (0.4111, 0.6406, 0.1778, 0.1), "初星ホエイプロテイン", tile_class="drink"),
        El("tile", (0.2185, 0.6406, 0.1796, 0.1), "リカバリドリンク", tile_class="drink"),
        El("tile", (0.6037, 0.6417, 0.1778, 0.1), "厳選初星ブレンド", tile_class="drink"),
        ts=81.0,
    )
    assert produce.classify_produce_screen(v_step81, guard=guard) == "drink_pick"

    # 2. Exact Step 91 OCR + tile elements (fresh state with NO prior `confirm_drink` history).
    v_step91 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "体力回復6", 0.1796, 0.7125, 0.1704, 0.0281),
        _el("text", "ザリカバリドリンク", 0.3444, 0.6646, 0.3222, 0.0312),
        _el("text", "45/45", 0.4463, 0.0479, 0.1537, 0.0302),
        _el("text", "お節介かもしれませんけど·", 0.1037, 0.7625, 0.4593, 0.0271),
        _el("text", "……", 0.5426, 0.7667, 0.087, 0.0177),
        _el("text", "元気でいてほしいですから。", 0.1037, 0.7937, 0.4685, 0.024),
        El("tile", (0.4426, 0.5135, 0.1148, 0.0917), "", tile_class="item"),
        ts=91.0,
    )
    st = produce.ProduceState(
        run_id="t-odekake-drink-reveal",
        idol="葛城リーリヤ【白線】",
        week=3,
        drinks=["ブーストエキス"],
    )
    rep = produce.scout_scene(v_step91, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "リカバリドリンク"}
    assert rep["planned_tap"]["label"] == "ザリカバリドリンク"
    assert rep["planned_tap"]["point"] == pytest.approx([0.3444 + 0.3222 / 2, 0.6646 + 0.0312 / 2])
    assert "リカバリドリンク" in st.drinks
    assert guard.check_tap(v_step91, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    st_live = produce.ProduceState(
        run_id="t-odekake-drink-reveal-live",
        idol="葛城リーリヤ【白線】",
        week=3,
        drinks=["ブーストエキス"],
    )
    r = FakeProduceRun([v_step91], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r, v_step91, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {"action": "dismiss_popup", "drink": "リカバリドリンク"}
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "ザリカバリドリンク"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.3444 + 0.3222 / 2, 0.6646 + 0.0312 / 2])
    assert "リカバリドリンク" in st_live.drinks


def test_resume_campaign_verifies_standalone_drink_reveal_after_legacy_receive(tmp_path: Path):
    """Live regression (`20261218-104532` resume): parent campaign had step 80 `select_drink`
    (`リカバリドリンク`), step 81 legacy `card_pick`/`confirm_card` (`受け取る`), and steps 82–91
    `unknown`. Resuming onto `frame_step91` (`ザリカバリドリンク` + `体力回復6`) must pass startup
    receipt verification, dismiss the banner cleanly, and record `リカバリドリンク` — while an
    unmatched drink still halts safely with `unverified receipt`."""
    origin_id = "20261218-104532-test-origin"
    parent_state = produce.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=3,
        stamina=45,
        max_stamina=45,
        p_points=0,
        stats={"vo": 145, "da": 152, "vi": 498},
        drinks=["ブーストエキス"],
        campaign_origin=origin_id,
        history=[
            {
                "ts": 80.0,
                "step": 80,
                "week": 3,
                "screen": "drink_pick",
                "dry_run": False,
                "recommendation": {"action": "select_drink", "pick": "リカバリドリンク"},
                "planned_tap": {"label": "リカバリドリンク", "point": [0.3083, 0.6906]},
            },
            {
                "ts": 81.0,
                "step": 81,
                "week": 3,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"action": "confirm_card", "pick": None},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
            },
            {
                "ts": 82.0,
                "step": 82,
                "week": 3,
                "screen": "unknown",
                "dry_run": False,
                "recommendation": None,
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(tmp_path, parent_state)

    v_step91 = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "体力回復6", 0.1796, 0.7125, 0.1704, 0.0281),
        _el("text", "ザリカバリドリンク", 0.3444, 0.6646, 0.3222, 0.0312),
        _el("text", "45/45", 0.4463, 0.0479, 0.1537, 0.0302),
        _el("text", "お節介かもしれませんけど·", 0.1037, 0.7625, 0.4593, 0.0271),
        _el("text", "元気でいてほしいですから。", 0.1037, 0.7937, 0.4685, 0.024),
        El("tile", (0.4426, 0.5135, 0.1148, 0.0917), "", tile_class="item"),
        ts=91.0,
    )
    v_done = _view(
        _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
        _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
        _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
        ts=92.0,
    )
    r = FakeProduceRun(
        [v_step91, v_done],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": origin_id, "max_steps": "5"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "unverified receipt" not in summary
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["ザリカバリドリンク"]

    # Unmatched drink (`select_drink` was a different drink) must STILL halt with `unverified receipt`.
    bad_dir = tmp_path / "mismatch"
    bad_id = "20261218-104532-bad-origin"
    bad_parent = produce.ProduceState(
        run_id=bad_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=3,
        drinks=["ブーストエキス"],
        campaign_origin=bad_id,
        history=[
            {
                "ts": 80.0,
                "step": 80,
                "week": 3,
                "screen": "drink_pick",
                "dry_run": False,
                "recommendation": {"action": "select_drink", "pick": "厳選初星ブレンド"},
                "planned_tap": {"label": "厳選初星ブレンド", "point": [0.6926, 0.6917]},
            },
            {
                "ts": 81.0,
                "step": 81,
                "week": 3,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"action": "confirm_card", "pick": None},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
            },
        ],
    )
    produce.save_run(bad_dir, bad_parent)
    r_bad = FakeProduceRun(
        [v_step91],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": bad_id, "max_steps": "5"},
        data_dir=bad_dir,
    )
    bad_summary = asyncio.run(produce.produce_play(r_bad))
    assert "unverified receipt" in bad_summary
    assert r_bad.taps == []


def test_mid_produce_download_and_loading_emblem_classify_as_loading(tmp_path: Path):
    """Live regression (`20261218-110803` steps 9–16): first-time asset download (`データダウンロード中`
    with `36.65%` and loading crest `M`, plus `M`-only emblem frames) must classify as
    `loading/transition` without burning the 4-step `unknown screen` limit or tapping anything."""
    v_now_loading = _view(_el("text", "NOW LOADING.", 0.35, 0.88, 0.30, 0.03), ts=9.0)
    v_emblem_1 = _view(_el("text", "M", 0.48, 0.48, 0.04, 0.03), ts=13.0)
    v_download = _view(
        _el("text", "36.65%", 0.42, 0.56, 0.16, 0.03),
        _el("text", "M", 0.48, 0.48, 0.04, 0.03),
        _el("text", "データダウンロード中", 0.30, 0.52, 0.40, 0.03),
        ts=14.0,
    )
    v_setup = _view(
        _el("text", "セットアップ中", 0.34, 0.52, 0.32, 0.03),
        _el("text", "52.0%", 0.42, 0.56, 0.16, 0.03),
        ts=14.5,
    )
    v_emblem_2 = _view(_el("text", "M", 0.48, 0.48, 0.04, 0.03), ts=15.0)
    v_emblem_3 = _view(_el("text", "M", 0.48, 0.48, 0.04, 0.03), ts=16.0)

    for v in (v_now_loading, v_emblem_1, v_download, v_setup, v_emblem_2, v_emblem_3):
        assert produce._is_loading_or_transition_scene(v) is True

    # Safety: a dialog or confirm button (`OK`) is NEVER treated as a loading/download frame.
    v_ok = _view(
        _el("text", "データダウンロード中", 0.30, 0.52, 0.40, 0.03),
        _el("button", "OK", 0.35, 0.70, 0.30, 0.06, state="primary"),
        ts=17.0,
    )
    assert produce._is_loading_or_transition_scene(v_ok) is False
    v_ok_only = _view(_el("text", "OK", 0.45, 0.70, 0.10, 0.04), ts=17.5)
    assert produce._is_loading_or_transition_scene(v_ok_only) is False

    # End-to-end `produce_play`: mid-run transition through 5 consecutive loading/download/emblem frames
    # waits cleanly without burning the 4-step unknown limit or tapping anything during download.
    v_start = _live_step1_idol_view("[白線]", "葛城リーリヤ", include_next=True, ts=8.0)
    v_done = _view(
        _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
        _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
        _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
        ts=18.0,
    )
    r = FakeProduceRun(
        [v_start, v_now_loading, v_emblem_1, v_download, v_emblem_2, v_emblem_3, v_done],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "max_steps": "12"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["次へ"]


def test_week_schedule_rereads_dropped_single_digit_p_points_from_stamina_anchor(tmp_path: Path):
    """Live regression (`20261218-111648` / `frame_w4_sched.jpg`): full-frame OCR dropped single-digit
    `p_points = 0` inside the merged top-center stamina/P-point HUD pill (`45/45`). `_reread_week_p_points`
    must derive the P-point crop purely from the detected stamina anchor, recover `p_points = 0`
    (and non-zero values like `215`), clear `incomplete week_schedule HUD`, and pick a lesson."""
    import numpy as np
    from types import SimpleNamespace
    from gk.agent import growth

    def _w4_sched_view(stamina_box: tuple[float, float, float, float] = (0.3667, 0.0094, 0.2667, 0.1)) -> View:
        return _view(
            _el("button", "中間まで 6週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("button", "45/45", *stamina_box, state="secondary"),
            _el("icon", "110", 0.2352, 0.4583, 0.1444, 0.1031),
            _el("icon", "?552", 0.6093, 0.4719, 0.1667, 0.0906),
            _el("icon", "P手帳", 0.8222, 0.4844, 0.1296, 0.0896),
            _el("icon", "18.0%", 0.2519, 0.5188, 0.1037, 0.0854),
            _el("text", "審查基準", 0.7833, 0.026, 0.1204, 0.0219),
            _el("text", "300", 0.7481, 0.0667, 0.063, 0.0198),
            _el("text", "192", 0.4833, 0.5344, 0.0889, 0.0177),
            _el("text", "22.1%", 0.4278, 0.5875, 0.1278, 0.0177),
            _el("text", "35.2%", 0.6241, 0.5854, 0.1352, 0.0208),
            _el("text", "行動を選択してください", 0.3426, 0.6646, 0.3111, 0.0219),
            _el("text", "Vo.レッスン", 0.1759, 0.8313, 0.1926, 0.025),
            _el("text", "Da.レッスン", 0.3981, 0.8302, 0.2019, 0.0281),
            _el("text", "Vi.レッスン", 0.6278, 0.8292, 0.187, 0.0271),
            ts=1.0,
        )

    v_tall = _w4_sched_view((0.3667, 0.0094, 0.2667, 0.1))
    ws_before = produce.parse_week_status(v_tall)
    assert ws_before.stamina == 45 and ws_before.max_stamina == 45 and ws_before.p_points is None

    st = produce.ProduceState(
        run_id="t-w4-pp0",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=4,
        stamina=45,
        max_stamina=45,
        p_points=0,
        stats={"vo": 110, "da": 192, "vi": 552},
        growth_reading={
            "idol_id": "i_card-kllj-3-000",
            "source": "week_schedule",
            "growth_pct": {"vo": 18.0, "da": 22.1, "vi": 35.2},
        },
        terminal_version=1,
    )
    assert growth.incomplete_schedule_hud(v_tall, st, ws_before) is True

    class _PPointRun(FakeProduceRun):
        def __init__(self, views: list[View], ocr_text: str):
            super().__init__(views, data_dir=tmp_path)
            self._frame = np.zeros((960, 540, 3), dtype=np.uint8)
            self.crop_shapes: list[tuple[int, int]] = []

            def _reader(img):
                self.crop_shapes.append(img.shape[:2])
                return {"elements": [{"kind": "text", "text": ocr_text, "box": [0.2, 0.2, 0.6, 0.6]}]}

            self.service = SimpleNamespace(reader=_reader)

        async def frame(self):
            return self._frame

    # 1. Tall merged pill (`bh = 0.10`): recovers `p_points == 0` and clears `incomplete_schedule_hud`.
    r0 = _PPointRun([v_tall], "0")
    v_fixed = asyncio.run(produce._reread_week_p_points(r0, v_tall))
    ws_after = produce.parse_week_status(v_fixed)
    assert ws_after.p_points == 0
    assert r0.crop_shapes  # actually cropped from frame
    v_corroborated = View([*v_fixed.elements, _el("text", "552", 0.6241, 0.5344, 0.0889, 0.0177)], v_fixed.ts)
    assert growth.incomplete_schedule_hud(v_corroborated, st, produce.parse_week_status(v_corroborated)) is False

    # 2. Compact stamina text (`bh = 0.03`): recovers non-zero `p_points == 215` cleanly.
    v_compact = _w4_sched_view((0.45, 0.048, 0.15, 0.030))
    r215 = _PPointRun([v_compact], "215")
    v_fixed_215 = asyncio.run(produce._reread_week_p_points(r215, v_compact))
    assert produce.parse_week_status(v_fixed_215).p_points == 215

    # 3. End-to-end `_scout_live_scene` recovers `p_points = 0` and picks a lesson (not `incomplete week_schedule HUD`).
    st_live = produce.ProduceState(
        run_id="t-w4-pp0-live",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=4,
        stamina=45,
        max_stamina=45,
        p_points=0,
        stats={"vo": 110, "da": 192, "vi": 552},
    )
    rep = asyncio.run(produce._scout_live_scene(_PPointRun([v_tall], "0"), v_tall, st_live, 0, ProduceGuard()))
    assert rep["screen"] == "week_schedule"
    assert rep["parsed"]["p_points"] == 0
    assert (rep["recommendation"] or {}).get("reason") != "incomplete week_schedule HUD"
    assert rep["planned_tap"] is not None


def test_consult_delete_confirmation_toast_dismisses_and_resumes_cleanly(tmp_path: Path):
    """Live regression (`20261218-112710` steps 199–203): after `confirm_delete_payment` for
    `えいえいおー+`, the toast `えいえいお一+を削除しました` (`一` U+4E00 instead of `ー` U+30FC)
    over the dimmed `相談` shop backdrop (which still shows `カスタマイズ確認`) must resolve
    `delete_receipt = "えいえいおー+"`, tap `えいえいお一+を削除しました` in `scout_scene` and
    `_scout_live_scene`, and resume cleanly via `produce_play` without `unverified receipt`."""
    guard = ProduceGuard()
    v_step200 = _view(
        _el("button", "相談", 0.0444, 0.0187, 0.2222, 0.0917, state="dim"),
        _el("button", "審查基準 300", 0.7333, 0.0187, 0.2222, 0.0917, state="dim"),
        _el("button", "100", 0.2352, 0.075, 0.1519, 0.0292, state="dim"),
        _el("button", "初星水", 0.737, 0.5229, 0.1704, 0.0958, state="dim"),
        _el("button", "持っているスキルカードの強化や削除ができます。", 0.1296, 0.6813, 0.7407, 0.0375, state="dim"),
        _el("text", "45/45", 0.45, 0.0385, 0.1481, 0.0312),
        _el("text", "240", 0.5093, 0.074, 0.0981, 0.0271),
        _el("text", "アイドル宣言+", 0.287, 0.1385, 0.263, 0.025),
        _el("text", "カスタマイズ確認", 0.0759, 0.2667, 0.1926, 0.024),
        _el("text", "えいえいお一+を削除しました", 0.163, 0.7583, 0.5111, 0.0271),
        El("tile", (0.0667, 0.1385, 0.2037, 0.1146), "アイドル宣言", tile_class="card"),
        El("tile", (0.7333, 0.376, 0.1778, 0.1), "前途洋々", tile_class="card"),
        El("tile", (0.5185, 0.376, 0.1778, 0.099), "励まし", tile_class="card"),
        ts=200.0,
    )

    # 1. `scout_scene`: resolves `delete_receipt == "えいえいおー+"` and taps `えいえいお一+を削除しました`.
    st = produce.ProduceState(
        run_id="t-delete-toast",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=8,
        deck=["笑顔の基本", "えいえいおー+"],
    )
    rep = produce.scout_scene(v_step200, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["delete_receipt"] == "えいえいおー+"
    assert rep["planned_tap"]["label"] == "えいえいお一+を削除しました"
    assert rep["planned_tap"]["point"] == pytest.approx([0.163 + 0.5111 / 2, 0.7583 + 0.0271 / 2])
    assert guard.check_tap(v_step200, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. `_scout_live_scene`: passes `_anchored_tap` cleanly right after `confirm_delete_payment`.
    st_live = produce.ProduceState(
        run_id="t-delete-toast-live",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=8,
        deck=["笑顔の基本"],
        history=[{
            "ts": 199.0,
            "step": 199,
            "week": 8,
            "screen": "setup_modal",
            "recommendation": {"action": "confirm_delete_payment", "modal": "スキルカード削除確認", "delete_cost": 100, "delete": "えいえいおー+"},
            "planned_tap": {"label": "削除", "point": [0.69815, 0.90625]},
        }],
    )
    rep_live = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_step200], data_dir=tmp_path), v_step200, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"]["delete_receipt"] == "えいえいおー+"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "えいえいお一+を削除しました"

    # 3. `produce_play` resuming from `20261218-112710` (step 199 `confirm_delete_payment`, steps 200–203 `popup_reward`)
    # directly onto `v_step200` dismisses cleanly without `unverified receipt`.
    origin_id = "20261218-112710-delete-origin"
    parent_state = produce.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=8,
        stamina=45,
        max_stamina=45,
        p_points=240,
        stats={"vo": 343, "da": 329, "vi": 1242},
        deck=["笑顔の基本"],
        campaign_origin=origin_id,
        history=[
            {
                "ts": 199.0,
                "step": 199,
                "week": 8,
                "screen": "setup_modal",
                "dry_run": False,
                "recommendation": {"action": "confirm_delete_payment", "modal": "スキルカード削除確認", "delete_cost": 100, "delete": "えいえいおー+"},
                "planned_tap": {"label": "削除", "point": [0.69815, 0.90625]},
            },
            {
                "ts": 200.0,
                "step": 200,
                "week": 8,
                "screen": "popup_reward",
                "dry_run": False,
                "recommendation": {"action": "dismiss_popup", "cues": ["を削除しました"]},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(tmp_path, parent_state)
    v_done = _view(
        _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
        _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
        _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
        ts=205.0,
    )
    r = FakeProduceRun(
        [v_step200, v_done],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": origin_id, "max_steps": "5"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "unverified receipt" not in summary
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["えいえいお一+を削除しました"]


def test_paid_upgrade_payment_modal_without_arrow_confirms_and_resumes_cleanly(tmp_path: Path):
    """Live regression (`20261218-115223` steps 5–9 / `frame_step9_upgrade.jpg`): PaddleOCR drops
    the thin light-grey `→` glyph between `240` and `140` on the paid `スキルカード強化` modal.
    Must still verify exact card transition (`星屑センセーション` -> `星屑センセーション+`) and
    aligned P-point transition (`240` -> `140`), confirm `強化` (`pay_upgrade`) in `scout_scene` /
    `_scout_live_scene`, pass `ProduceGuard`, and resume cleanly from `preview_upgrade` while
    cancelling on mismatch and rejecting unverified payment prompts on resume."""
    guard = ProduceGuard()

    def _step6_modal(*, after_points: str = "140", ts: float = 6.0) -> View:
        return _view(
            _el("button", "☃強化", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("button", "スキルカード強化", 0.037, 0.1062, 0.7667, 0.05, state="dim"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "強化", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", "星屑センセーション", 0.2463, 0.0771, 0.4019, 0.0302),
            _el("text", "Pポイントを使用してスキルカードを強化しますか？", 0.0722, 0.1833, 0.7852, 0.0208),
            _el("text", "星屑センセーション", 0.2833, 0.2396, 0.3667, 0.0271),
            _el("text", "星屑センセーション+", 0.2852, 0.5062, 0.3944, 0.024),
            _el("text", "240", 0.4315, 0.7823, 0.0889, 0.026),
            _el("text", after_points, 0.6444, 0.7844, 0.0815, 0.0229),
            El("tile", (0.0944, 0.2385, 0.1778, 0.1), "星屑センセーション", tile_class="card"),
            El("tile", (0.0944, 0.5042, 0.1778, 0.1), "星屑センセーション", tile_class="card"),
            ts=ts,
        )

    v6 = _step6_modal(ts=6.0)
    st = produce.ProduceState(
        run_id="t-paid-upgrade-no-arrow",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=8,
        p_points=240,
        deck=["笑顔の基本", "星屑センセーション"],
        consult_upgrade_request={"kind": "upgrade", "target": "星屑センセーション", "price": 100, "ts": 5.0, "phase": "payment"},
    )
    rep = produce.scout_scene(v6, st, guard=guard)
    assert rep["screen"] == "upgrade_pick"
    assert rep["recommendation"]["action"] == "pay_upgrade"
    assert rep["planned_tap"]["label"] == "強化"
    assert rep["planned_tap"]["point"] == pytest.approx([0.5222 + 0.3519 / 2, 0.8771 + 0.0583 / 2])
    assert guard.check_tap(v6, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    rep_live = asyncio.run(produce._scout_live_scene(FakeProduceRun([v6], data_dir=tmp_path), v6, st, 0, guard))
    assert rep_live["recommendation"]["action"] == "pay_upgrade"
    assert rep_live["planned_tap"]["label"] == "強化"

    # Mismatched debit (`240 -> 90` instead of `140`) must cancel, never tap `強化`.
    rep_bad = produce.scout_scene(_step6_modal(after_points="90", ts=6.5), st, guard=guard)
    assert rep_bad["recommendation"]["action"] == "cancel_upgrade"
    assert rep_bad["planned_tap"]["label"] == "キャンセル"

    # Resume from `20261218-115223` (consult -> select_upgrade -> preview_upgrade -> wait_upgrade)
    # directly onto the paid modal confirms `強化` cleanly.
    origin_id = "20261218-115223-upgrade-origin"
    parent_state = produce.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=8,
        stamina=45,
        max_stamina=45,
        p_points=240,
        stats={"vo": 343, "da": 329, "vi": 1242},
        deck=["笑顔の基本", "星屑センセーション"],
        campaign_origin=origin_id,
        history=[
            {
                "ts": 3.0,
                "step": 3,
                "week": 8,
                "p_points": 240,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {"best": {"kind": "upgrade", "target": "星屑センセーション", "price": 100}},
                "planned_tap": {"label": "強化", "point": [0.25, 0.72]},
            },
            {
                "ts": 4.0,
                "step": 4,
                "week": 8,
                "p_points": 240,
                "screen": "upgrade_pick",
                "dry_run": False,
                "recommendation": {"upgrade": "星屑センセーション", "action": "select_upgrade", "price": 100},
                "planned_tap": {"label": "星屑センセーション", "point": [0.8065, 0.7052]},
            },
            {
                "ts": 5.0,
                "step": 5,
                "week": 8,
                "p_points": 240,
                "screen": "upgrade_pick",
                "dry_run": False,
                "recommendation": {"upgrade": "星屑センセーション", "action": "preview_upgrade", "price": 100},
                "planned_tap": {"label": "強化", "point": [0.69815, 0.90625]},
            },
            {
                "ts": 6.0,
                "step": 6,
                "week": 8,
                "p_points": 240,
                "screen": "upgrade_pick",
                "dry_run": False,
                "recommendation": {"action": "wait_upgrade", "target": "星屑センセーション"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(tmp_path, parent_state)
    v_done = _view(
        _el("text", "プロデュース完了", 0.28, 0.08, 0.44, 0.05),
        _el("text", "評価 S", 0.35, 0.28, 0.30, 0.06),
        _el("text", "最終評価 12000", 0.25, 0.38, 0.50, 0.05),
        ts=12.0,
    )
    r = FakeProduceRun(
        [_step6_modal(ts=10.0), _step6_modal(ts=11.0), v_done],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": origin_id, "max_steps": "5"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["強化"]

    # Unverified resume (missing `preview_upgrade` in prior history) still fails closed.
    bad_dir = tmp_path / "unverified_payment"
    bad_id = "20261218-115223-bad-origin"
    bad_parent = produce.ProduceState(
        run_id=bad_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=8,
        p_points=240,
        deck=["笑顔の基本", "星屑センセーション"],
        campaign_origin=bad_id,
        history=parent_state.history[:2],
    )
    produce.save_run(bad_dir, bad_parent)
    r_bad = FakeProduceRun(
        [_step6_modal(ts=10.0), _step6_modal(ts=11.0)],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": bad_id, "max_steps": "5"},
        data_dir=bad_dir,
    )
    bad_summary = asyncio.run(produce.produce_play(r_bad))
    assert "interrupted payment prompt" in bad_summary
    assert r_bad.taps == []


def test_w1_logic_class_event_choice_wrapped_preview_advances_to_choice_1(tmp_path: Path):
    """Live regression (`20261218-085541-初-legend-葛城リーリヤ_白線_` steps 24–25):
    Logic `授業` preview text wraps the 40-char `好印象`/`やる気` change line onto a 4th line
    containing only `ジ` (`て異なる好印象関係のスキルカードにチェン` + `ジ`). Both `scout_scene`
    and `_scout_live_scene` must include the trailing single Japanese char, match the master
    effect with `trouble_penalty=True`, populate `review.previews[0]`, and advance to preview
    choice 1 (`幕末の動乱を`)."""
    guard = ProduceGuard()

    def _step25_view(*, line3: str = "て異なる好印象関係のスキルカードにチェン", line4: str = "ジ",
                     line2: str = "トラブルカード以外のスキルカードを選択し",
                     badge: str = "T トラブル追加", ts: float = 1797584201.9704363) -> View:
        return _view(
            _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("icon", "110", 0.213, 0.1865, 0.1463, 0.1031),
            _el("icon", "192", 0.4333, 0.1865, 0.1463, 0.1062),
            _el("text", "/3000", 0.6685, 0.2854, 0.1167, 0.0281),
            _el("text", "257", 0.6778, 0.2562, 0.1241, 0.0375),
            _el("button", badge, 0.6944, 0.5, 0.25, 0.0323, state="dim"),
            _el("button", "楽しい戦国時代を", 0.0574, 0.5167, 0.8852, 0.0583, state="primary"),
            _el("button", "幕末の動乱を", 0.0741, 0.5958, 0.8519, 0.0583, state="secondary"),
            _el("button", "阿国の逸話を", 0.0741, 0.675, 0.8519, 0.0583, state="secondary"),
            _el("button", "Ⅷ早送り", 0.7889, 0.9187, 0.1741, 0.0375, state="primary"),
            _el("text", "45/45", 0.4519, 0.05, 0.1481, 0.0281),
            _el("text", "80", 0.5389, 0.0833, 0.0704, 0.0292),
            _el("text", "+100", 0.213, 0.1427, 0.1333, 0.0302),
            _el("text", "/3000", 0.2204, 0.2865, 0.1241, 0.026),
            _el("text", "/3000", 0.45, 0.2865, 0.1148, 0.025),
            _el("text", "ボーカル上昇+100", 0.1056, 0.3573, 0.3222, 0.024),
            _el("text", line2, 0.1167, 0.3906, 0.7537, 0.024),
            _el("text", line3, 0.1148, 0.4229, 0.75, 0.025),
            _el("text", line4, 0.1074, 0.4542, 0.05, 0.0271),
            _el("text", "それを教えてもらえたら、", 0.1074, 0.7635, 0.4222, 0.024),
            _el("text", "と思います。", 0.1019, 0.7896, 0.2111, 0.0302),
            El("tile", (0.2481, 0.2, 0.0574, 0.0458), "", tile_class="drink"),
            El("tile", (0.4722, 0.2, 0.0574, 0.0469), "", tile_class="drink"),
            ts=ts,
        )

    def _prior_state(run_id: str, *, plan: str = "ロジック", family: str = "review") -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan=plan,
            known_plan=plan,
            family=family,
            week=1,
            stamina=45,
            max_stamina=45,
            p_points=80,
            stats={"vo": 110, "da": 192, "vi": 257},
            history=[{
                "ts": 1797584200.0192592,
                "step": 24,
                "screen": "event_choice",
                "week": 1,
                "recommendation": {
                    "action": "preview_choice",
                    "choice_index": 0,
                    "review": {
                        "enabled": [True, True, True],
                        "expected": 0,
                        "labels": ["楽しい戦国時代を", "ß幕末の動乱を", "阿国の逸話を"],
                        "plan": plan,
                        "previews": [None, None, None],
                        "week": 1,
                    },
                },
                "planned_tap": {
                    "label": "楽しい戦国時代を",
                    "point": [0.50005, 0.54585],
                    "reason": "preview event choice (1st tap)",
                },
            }],
        )

    # 1. `scout_scene` on exact live step-25 frame.
    v25 = _step25_view()
    st_scout = _prior_state("t-w1-class-scout")
    rep = produce.scout_scene(v25, st_scout, guard=guard)
    assert rep["screen"] == "event_choice"
    rec = rep["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert rec["review"]["previews"][0] is not None
    assert rec["review"]["previews"][0].endswith("チェンジ")
    row0 = next(r for r in rec["ranked"] if r["choice_index"] == 0)
    assert row0["effect_source"] == "master"
    assert row0["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-school-early-plan2-vocal-change_review"
    assert row0["trouble_penalty"] is True
    assert row0["score"] is not None
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "幕末の動乱を"

    # 2. `_scout_live_scene` on the same live step-25 frame.
    st_live = _prior_state("t-w1-class-live")
    r = FakeProduceRun([v25], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r, v25, st_live, 0, guard))
    assert rep_live["screen"] == "event_choice"
    assert rep_live["recommendation"]["action"] == "preview_choice"
    assert rep_live["recommendation"]["choice_index"] == 1
    assert rep_live["recommendation"]["review"]["previews"][0] is not None
    assert rep_live["recommendation"]["review"]["previews"][0].endswith("チェンジ")
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "幕末の動乱を"

    # 3. Other Logic (`やる気` + `トラプル` OCR) and Anomaly (`強気` / `全力`) wrapped variants.
    for plan, family, line2, line3, expected_id in [
        (
            "ロジック", "card_play_aggressive",
            "トラプルカード以外のスキルカードを選択し",
            "て異なるやる気関係のスキルカードにチェン",
            "p_s_e_s-event-detail-produce_006-school-early-plan2-vocal-change_card_play_aggressive",
        ),
        (
            "アノマリー", "concentration",
            "トラブルカード以外のスキルカードを選択し",
            "て異なる強気関係のスキルカードにチェン",
            "p_s_e_s-event-detail-produce_006-school-early-plan3-vocal-change_concentration",
        ),
        (
            "アノマリー", "full_power",
            "トラブルカード以外のスキルカードを選択し",
            "て異なる全力関係のスキルカードにチェン",
            "p_s_e_s-event-detail-produce_006-school-early-plan3-vocal-change_full_power",
        ),
    ]:
        v_var = _step25_view(line2=line2, line3=line3, badge="トラプル追加")
        st_var = _prior_state(f"t-w1-class-{family}", plan=plan, family=family)
        rep_var = produce.scout_scene(v_var, st_var, guard=guard)
        assert rep_var["recommendation"]["action"] == "preview_choice"
        assert rep_var["recommendation"]["choice_index"] == 1
        row0_var = next(r for r in rep_var["recommendation"]["ranked"] if r["choice_index"] == 0)
        assert row0_var["matched_effect_id"] == expected_id
        assert row0_var["trouble_penalty"] is True


def test_week_counter_reread_combined_badge_w12_step88(tmp_path: Path):
    """Combined top-left badge `最終まで 週` (digit dropped) re-reads `6週` -> W12 and picks a lesson cleanly.

    Uses the exact step-88 live OCR boxes from `20261218-131002-初-legend-葛城リーリヤ_白線_`.
    """
    import numpy as np

    v88 = _view(
        _el("button", "最終まで 週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基準 950", 0.6259, 0.0146, 0.3315, 0.0969, state="dim"),
        _el("button", "ダンスが足りないみたいですね ダンスレッスンがおすすめです", 0.4315, 0.126, 0.4722, 0.0542, state="secondary"),
        _el("button", "日", 0.213, 0.5323, 0.0519, 0.0292, state="primary"),
        _el("icon", "423", 0.2593, 0.4729, 0.113, 0.0854),
        _el("icon", "1468", 0.6296, 0.4583, 0.1667, 0.1062),
        _el("icon", "P手帳", 0.8222, 0.4844, 0.1296, 0.0896),
        _el("button", "且y", 0.1796, 0.7333, 0.1889, 0.0938, state="primary"),
        _el("icon", "Vi.レッスン", 0.6241, 0.751, 0.1963, 0.1073),
        _el("text", "27/45", 0.4463, 0.0406, 0.1537, 0.0281),
        _el("text", "180", 0.513, 0.074, 0.0944, 0.0271),
        _el("text", "56", 0.4889, 0.5281, 0.087, 0.0323),
        _el("text", "/3000", 0.2537, 0.5583, 0.1074, 0.025),
        _el("text", "73000", 0.4148, 0.5573, 0.1426, 0.0271),
        _el("text", "73000", 0.663, 0.5604, 0.0944, 0.0219),
        _el("text", "18.0%", 0.2296, 0.5854, 0.1296, 0.0219),
        _el("text", "22.1%", 0.4278, 0.5854, 0.1278, 0.0208),
        _el("text", "35.2%", 0.6278, 0.5844, 0.1333, 0.0219),
        _el("text", "行動を選択してください", 0.3426, 0.6646, 0.313, 0.0219),
        _el("text", "Vo.レッスン", 0.1722, 0.8292, 0.1981, 0.0292),
        _el("text", "Da.レッスン", 0.3981, 0.8302, 0.2037, 0.0281),
        produce.El("tile", (0.1685, 0.725, 0.213, 0.1156), "", "", False, "item"),
        ts=88.0,
    )

    frame = np.full((960, 540, 3), 240, dtype=np.uint8)

    def _fake_reader(img, *, ocr_only: bool = False):
        h, w = img.shape[:2]
        # `_reread_week_banner` crops the lower 60% of the badge (120x53 -> +48px border = 168x101).
        if h <= 220 and w <= 300:
            return {"elements": [{"kind": "text", "box": [0.2, 0.2, 0.6, 0.6], "text": "6週"}]}
        # Shelf-packed canvas from `growth.missing_map_stats` (`road.ocr_regions`): return `456` inside each cell.
        return {"elements": [{"kind": "text", "box": [0.05, 0.05, 0.1, 0.1], "text": "456"}]}

    async def _frame():
        return frame

    r = SimpleNamespace(
        frame=_frame,
        service=SimpleNamespace(reader=_fake_reader, cfg=SimpleNamespace(data=tmp_path)),
    )
    st = produce.ProduceState(
        run_id="t-w12-week-counter",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        week=11,
        total_weeks=18,
        midterm_week=10,
        stamina=27,
        max_stamina=45,
        p_points=180,
        stats={"vo": 423, "da": 456, "vi": 1468},
        growth_reading={"source": "week_schedule", "idol_id": "i_card-kllj-3-000", "growth_pct": {"vo": 18.0, "da": 22.1, "vi": 35.2}},
        terminal_version=0,
    )

    # 1. `_reread_week_banner` recovers `最終まで 6週` -> `week == 12`, `phase == "final"`.
    ws_before = produce.parse_week_status(v88, total_weeks=18, midterm_week=10)
    assert ws_before.week is None
    updated = asyncio.run(produce._reread_week_banner(r, v88, st))
    ws_after = produce.parse_week_status(updated, total_weeks=18, midterm_week=10)
    assert ws_after.week == 12
    assert ws_after.weeks_remaining == 6
    assert ws_after.phase == "final"

    # 2. `_scout_live_scene` advances `state.week` from 11 -> 12 and plans a W12 lesson tap.
    guard = ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(r, v88, st, 0, guard))
    assert st.week == 12
    assert rep["screen"] == "week_schedule"
    assert rep["recommendation"]["kind"] == "lesson"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] in ("Vo.レッスン", "Da.レッスン", "Vi.レッスン")


def test_lesson_drink_reveal_pitem_popup_split_effect_line(tmp_path: Path):
    """Post-lesson P-drink reveal (`厳選初星ブレンド`) whose effect splits across inline icon (`以降、ターン終了時、` + `やる気+1`)
    and classifies as `popup_reward` (`cues: ['pitem_popup']`) resolves and resumes cleanly.

    Uses the exact step-19 live OCR boxes from `20261218-140022-初-legend-葛城リーリヤ_白線_`.
    """
    v19 = _view(
        _el("text", "以降、ターン終了時、", 0.1167, 0.7125, 0.3222, 0.0281),
        _el("text", "厳選初星ブレンド", 0.3444, 0.6677, 0.3204, 0.0281),
        _el("text", "やる気+1", 0.513, 0.7125, 0.1556, 0.0271),
        _el("text", "Vi.レッスン", 0.0778, 0.0281, 0.1519, 0.0208),
        _el("text", "30/45", 0.4167, 0.0375, 0.1944, 0.0323),
        _el("text", "審查基準", 0.7833, 0.0271, 0.1204, 0.0208),
        _el("text", "09", 0.1278, 0.0573, 0.0667, 0.024),
        _el("text", "260", 0.5074, 0.0719, 0.1019, 0.0302),
        _el("text", "950", 0.7481, 0.0667, 0.063, 0.0187),
        _el("text", "PER", 0.0889, 0.4875, 0.1759, 0.05),
        _el("text", "獲得Pポ", 0.1037, 0.5833, 0.1593, 0.0281),
        _el("text", "80", 0.8074, 0.5833, 0.0722, 0.0281),
        produce.El("tile", (0.113, 0.7188, 0.1722, 0.0833), "", "", False, "drink"),
        ts=200.0,
    )

    def _prior_state(run_id: str) -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            idol="i_card-kllj-3-000",
            plan="ロジック",
            dry_run=False,
            week=12,
            total_weeks=18,
            midterm_week=10,
            stamina=30,
            max_stamina=45,
            p_points=260,
            stats={"vo": 491, "da": 526, "vi": 1623},
            drinks=["特製ハツボシエキス"],
            history=[
                {
                    "ts": 150.0, "step": 14, "week": 12, "screen": "popup_reward", "dry_run": False,
                    "recommendation": {"action": "dismiss_popup", "cues": ["stat_gain"]},
                    "planned_tap": {"label": "Da.が70上昇した!", "point": [0.5296, 0.812]},
                },
                {
                    "ts": 160.0, "step": 15, "week": 12, "screen": "popup_reward", "dry_run": False,
                    "recommendation": {"action": "dismiss_popup", "cues": ["獲得Pポイント"]},
                    "planned_tap": {"label": "獲得Pポイント", "point": [0.2334, 0.5973]},
                },
                {
                    "ts": 170.0, "step": 17, "week": 12, "screen": "popup_reward", "dry_run": False,
                    "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"]},
                    "planned_tap": None,
                },
            ],
        )

    guard = ProduceGuard()

    # 1. `scout_scene` resolves `厳選初星ブレンド` cleanly despite split effect line (`centre[1]` 0.0005 jitter).
    rep = produce.scout_scene(v19, _prior_state("t-w12-drink-scout"), guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "厳選初星ブレンド"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "厳選初星ブレンド"

    # 2. `_scout_live_scene` resolves the exact same anchored tap.
    st_live = _prior_state("t-w12-drink-live")
    r_live = FakeProduceRun([v19], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r_live, v19, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"]["action"] == "dismiss_popup"
    assert rep_live["recommendation"]["drink"] == "厳選初星ブレンド"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "厳選初星ブレンド"

    # 3. `produce_play` resuming from `20261218-140022`-like state passes `_matched_receipt` and dismisses cleanly.
    d = tmp_path / "resume_lesson_drink"
    parent = _prior_state("20261218-140022-lesson-drink")
    produce.save_run(d, parent)
    r_resume = FakeProduceRun(
        [v19],
        args={"dry_run": "0", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "1"},
        data_dir=d,
    )
    out = asyncio.run(produce.produce_play(r_resume))
    assert not out.startswith("stopped safely: unverified receipt"), out
    assert len(r_resume.taps) == 1
    tap_label, _why, (tx, ty) = r_resume.taps[0]
    assert tap_label == "厳選初星ブレンド"
    assert abs(tx - 0.5046) < 0.01 and abs(ty - 0.6818) < 0.01


def test_card_pick_drink_reveal_overlay_w12_step11(tmp_path: Path):
    """Foreground P-drink reveal (`初星ホエイプロテイン`) over a dimmed `card_pick` resolves cleanly
    (including dropped-katakana `スルカド使用数追加+1`) and resumes without `unverified receipt`.

    Uses the exact step-11 live OCR boxes from `20261218-141539-初-legend-葛城リーリヤ_白線_`.
    """
    def _v11(effect_text: str = "スルカド使用数追加+1") -> View:
        return _view(
            _el("button", "初星ホエイプロテイン", 0.1056, 0.6594, 0.7889, 0.0448, state="primary"),
            _el("button", "あと1回", 0.1093, 0.8146, 0.1389, 0.025, state="dim"),
            _el("button", "あと1回", 0.7796, 0.8146, 0.137, 0.025, state="dim"),
            _el("button", "カード除去", 0.0778, 0.8365, 0.2037, 0.0385, state="dim"),
            _el("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0615, state="dim"),
            _el("button", "再抽選", 0.7741, 0.8385, 0.1519, 0.0365, state="secondary"),
            _el("text", "Vi.レッスン", 0.0778, 0.0281, 0.1519, 0.0208),
            _el("text", "30/45", 0.4167, 0.0375, 0.1926, 0.0323),
            _el("text", "審查基準", 0.7833, 0.0271, 0.1204, 0.0208),
            _el("text", "260", 0.5093, 0.0719, 0.1, 0.0302),
            _el("text", "950", 0.7481, 0.0667, 0.063, 0.0187),
            _el("text", "国", 0.1352, 0.7177, 0.0481, 0.0167),
            _el("text", effect_text, 0.1759, 0.7146, 0.4259, 0.024),
            _el("text", "おすすめ", 0.237, 0.7469, 0.137, 0.0219),
            _el("text", "おすすめ", 0.4333, 0.749, 0.1315, 0.0208),
            ts=300.0,
        )

    def _prior_state(run_id: str) -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            idol="i_card-kllj-3-000",
            plan="ロジック",
            dry_run=False,
            week=12,
            total_weeks=18,
            midterm_week=10,
            stamina=30,
            max_stamina=45,
            p_points=260,
            stats={"vo": 491, "da": 526, "vi": 1623},
            drinks=["特製ハツボシエキス", "厳選初星ブレンド"],
            history=[
                {
                    "ts": 250.0, "step": 6, "week": 12, "screen": "card_pick", "dry_run": False,
                    "recommendation": {"pick": "ふれあい", "action": "confirm_card"},
                    "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
                },
                {
                    "ts": 260.0, "step": 7, "week": 12, "screen": "popup_reward", "dry_run": False,
                    "recommendation": {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "ふれあい"},
                    "planned_tap": {"label": "ふれあい", "point": [0.5009, 0.6219]},
                },
                {
                    "ts": 270.0, "step": 11, "week": 12, "screen": "card_pick", "dry_run": False,
                    "recommendation": {"pick": None, "action": "wait_reward_tiles", "reason": "no verified skill card tile"},
                    "planned_tap": None,
                },
            ],
        )

    guard = ProduceGuard()

    # 1. `scout_scene` resolves both dropped-katakana (`スルカド使用数追加+1`) and exact effect text.
    for eff in ("スルカド使用数追加+1", "スキルカード使用数追加+1"):
        st = _prior_state("t-w12-overlay-scout")
        rep = produce.scout_scene(_v11(eff), st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "初星ホエイプロテイン"}
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "初星ホエイプロテイン"
        assert "初星ホエイプロテイン" in st.drinks

    # 2. `_scout_live_scene` resolves the exact same anchored tap.
    st_live = _prior_state("t-w12-overlay-live")
    v11_drop = _v11("スルカド使用数追加+1")
    r_live = FakeProduceRun([v11_drop], data_dir=tmp_path)
    rep_live = asyncio.run(produce._scout_live_scene(r_live, v11_drop, st_live, 0, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"]["action"] == "dismiss_popup"
    assert rep_live["recommendation"]["drink"] == "初星ホエイプロテイン"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "初星ホエイプロテイン"

    # 3. `produce_play` resuming from `20261218-141539`-like state dismisses cleanly (no `unverified receipt`).
    d = tmp_path / "resume_card_pick_drink_overlay"
    parent = _prior_state("20261218-141539-drink-overlay")
    produce.save_run(d, parent)
    r_resume = FakeProduceRun(
        [v11_drop],
        args={"dry_run": "0", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "1"},
        data_dir=d,
    )
    out = asyncio.run(produce.produce_play(r_resume))
    assert not out.startswith("stopped safely"), out
    assert len(r_resume.taps) == 1
    tap_label, _why, (tx, ty) = r_resume.taps[0]
    assert tap_label == "初星ホエイプロテイン"
    assert abs(tx - 0.50005) < 0.01 and abs(ty - 0.6818) < 0.01


def test_card_pick_drink_reveal_overlay_centered_tile_run16_w7(tmp_path: Path):
    """Exact Live Run #16 W7 (`20261226-162901-初-legend-葛城リーリヤ_Agitato_`, seq=183108):
    P-drink acquisition reveal (`フレッシュビネガー`, `kind="text"` + split `手札をすべて` /
    `ロレッスン中強化` / `体力回復3`) overlaid on dimmed `card_pick` (`受け取る` dim, `カード除去`
    dim, `再抽選` secondary), where the tile detector emits the centered P-drink bottle artwork
    above the drink banner as a single unnamed `tile` (`class="card"`).

    Must resolve as `popup_reward` (`dismiss_popup`) both with the fading support toast (steps
    168/170/171) and without it (steps 167/169/172/173), while remaining fail-closed against
    real `card_pick`, `drink_pick`, `drink_overflow`, named/multi/off-center tiles, and modals.
    """
    from gk.agent import campaign_state

    def _run16_w7_view(
        ts: float = 1798303815.607129,
        *,
        include_toast: bool = True,
        tile_class: str = "card",
        extra_elements: tuple[produce.El, ...] = (),
    ) -> produce.View:
        els: list[produce.El] = [
            _el("button", "Da.レッスン asP", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("button", "審查基準 300", 0.7333, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("text", "手札をすべて", 0.113, 0.7094, 0.2222, 0.0312),
            _el("text", "体力回復3", 0.1815, 0.7396, 0.1685, 0.0292),
            _el("text", "ロレッスン中強化", 0.3148, 0.7125, 0.3111, 0.0271),
            _el("text", "フレッシュビネガー", 0.3241, 0.6635, 0.3593, 0.0344),
            _el("button", "あと1回", 0.1093, 0.8146, 0.1389, 0.025, state="dim"),
            _el("button", "カード除去", 0.0759, 0.8365, 0.2093, 0.0385, state="dim"),
            _el("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0615, state="dim"),
            _el("button", "再抽選", 0.7722, 0.8385, 0.1537, 0.0365, state="secondary"),
            _el("text", "42/45", 0.4537, 0.0406, 0.1426, 0.0271),
            _el("text", "150", 0.513, 0.074, 0.0963, 0.0271),
            _el("text", "eP3", 0.0, 0.4604, 0.0444, 0.0167),
            _el("text", "あと2回", 0.7852, 0.8125, 0.1296, 0.0292),
            produce.El("tile", (0.4296, 0.4781, 0.1407, 0.124), "", "", False, tile_class),
        ]
        if include_toast:
            els.append(_el("text", "好調効果のスキルカード獲得時、ダスが200以上の場", 0.2444, 0.349, 0.6407, 0.0177))
        els.extend(extra_elements)
        return _view(*els, ts=ts)

    def _run16_state(run_id: str) -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
            status="stopped",
            week=7,
            stamina=34,
            max_stamina=45,
            p_points=70,
            stats={"vo": 253, "da": 805, "vi": 853},
            drinks=["フレッシュビネガー", "厳選初星マキアート", "リカバリドリンク"],
            campaign_origin=run_id,
            terminal_version=1,
            started_at=1798302541.0,
            updated_at=1798303756.0,
            history=[
                {
                    "ts": 1798303745.23, "step": 166, "week": 7, "screen": "drink_pick", "dry_run": False,
                    "recommendation": {
                        "action": "confirm_overflow", "pick": None, "selected_count": 3,
                        "resulting_drinks": ["フレッシュビネガー", "厳選初星マキアート", "リカバリドリンク"],
                    },
                    "planned_tap": {"label": "残す", "point": [0.50185, 0.90625]},
                },
                {
                    "ts": 1798303747.66, "step": 167, "week": 7, "screen": "card_pick", "dry_run": False,
                    "recommendation": {"pick": None, "action": "wait_reward_tiles", "reason": "no verified skill card tile"},
                    "planned_tap": None,
                },
                {
                    "ts": 1798303749.50, "step": 168, "week": 7, "screen": "popup_reward", "dry_run": False,
                    "recommendation": {"action": "wait_reward_transition"},
                    "planned_tap": None,
                },
                {
                    "ts": 1798303756.35, "step": 173, "week": 7, "screen": "card_pick", "dry_run": False,
                    "recommendation": {"pick": None, "action": "wait_reward_tiles", "reason": "no verified skill card tile"},
                    "planned_tap": None,
                },
            ],
        )

    guard = ProduceGuard()

    # 1. Both exact paused scene (with fading support toast) and no-toast frames (steps 167/169/172/173),
    #    plus `tile_class="drink"` bottle detection, classify as `popup_reward` and allow tap on banner.
    for include_toast, tile_class in ((True, "card"), (False, "card"), (True, "drink")):
        v = _run16_w7_view(include_toast=include_toast, tile_class=tile_class)
        st = _run16_state("t-run16-w7-scout")
        rep = produce.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["parsed"] == {"drink": "フレッシュビネガー"}
        assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "フレッシュビネガー"}
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "フレッシュビネガー"
        assert rep["planned_tap"]["point"] == pytest.approx([0.50375, 0.6807], abs=1e-4)
        assert st.drinks == ["フレッシュビネガー", "厳選初星マキアート", "リカバリドリンク"]
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Self-contained `campaign_state.restore` + `_scout_live_scene` + `produce_play` resume replay.
    syn_root = tmp_path / "run16_w7_drink_reveal_resume"
    syn_id = "20261226-162901-初-legend-葛城リーリヤ_Agitato_"
    produce.save_run(syn_root, _run16_state(syn_id))

    restored = produce.ProduceState(
        run_id="resume-verify",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
    )
    campaign_state.restore(syn_root, restored, expected_id=syn_id)
    v_live = _run16_w7_view(ts=1798303820.0, include_toast=True)
    r_live = FakeProduceRun([v_live], data_dir=syn_root)
    rep_live = asyncio.run(produce._scout_live_scene(r_live, v_live, restored, 8, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {"action": "dismiss_popup", "drink": "フレッシュビネガー"}
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "フレッシュビネガー"
    assert guard.check_tap(v_live, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    r_resume = FakeProduceRun(
        [_run16_w7_view(ts=1798303825.0, include_toast=False)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(produce.produce_play(r_resume))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r_resume.taps] == ["フレッシュビネガー"]

    # 3. Fail-closed negative safety tests:
    #    a) Named card tile, multiple card tiles, off-center tile, or tile below banner must reject.
    base_no_tile = [e for e in _run16_w7_view().elements if e.kind != "tile"]
    for bad_tiles in (
        (produce.El("tile", (0.4296, 0.4781, 0.1407, 0.124), "スポットライト", "", False, "card"),),
        (
            produce.El("tile", (0.12, 0.48, 0.18, 0.14), "", "", False, "card"),
            produce.El("tile", (0.42, 0.48, 0.18, 0.14), "", "", False, "card"),
        ),
        (produce.El("tile", (0.10, 0.48, 0.14, 0.12), "", "", False, "card"),),
        (produce.El("tile", (0.4296, 0.70, 0.1407, 0.12), "", "", False, "card"),),
    ):
        v_bad = _view(*base_no_tile, *bad_tiles, ts=1798303815.6)
        assert produce._card_pick_drink_overlay(v_bad, produce.parse_card_offers(v_bad)) is None

    #    b) Real 3-choice `card_pick` with card tiles must stay `card_pick` (never `popup_reward`).
    v_card_pick = _view(
        _el("button", "Da.レッスン asP", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("text", "獲得するスキルカードを選んでください", 0.15, 0.14, 0.70, 0.03),
        produce.El("tile", (0.07, 0.56, 0.24, 0.19), "エキサイト", "", False, "card"),
        produce.El("tile", (0.38, 0.56, 0.24, 0.19), "スポットライト", "", False, "card"),
        produce.El("tile", (0.69, 0.56, 0.24, 0.19), "演出計画", "", False, "card"),
        _el("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0615, state="dim"),
        _el("button", "再抽選", 0.7722, 0.8385, 0.1537, 0.0365, state="secondary"),
        ts=1798303815.6,
    )
    assert produce.inspect_produce_screen(v_card_pick, guard=guard).kind == "card_pick"
    assert produce._card_pick_drink_overlay(v_card_pick, produce.parse_card_offers(v_card_pick)) is None

    #    c) Real 3-choice `drink_pick` must stay `drink_pick` (never `popup_reward`).
    v_drink_pick = _view(
        _el("button", "受け取るPドリンク", 0.18, 0.06, 0.64, 0.05, state="secondary"),
        _el("text", "受け取るPドリンクを選んでください", 0.15, 0.14, 0.70, 0.03),
        produce.El("tile", (0.10, 0.58, 0.22, 0.12), "フレッシュビネガー", "", False, "drink"),
        produce.El("tile", (0.39, 0.58, 0.22, 0.12), "ブーストエキス", "", False, "drink"),
        produce.El("tile", (0.68, 0.58, 0.22, 0.12), "初星ホエイプロテイン", "", False, "drink"),
        _el("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0615, state="dim"),
        ts=1798303815.6,
    )
    assert produce.inspect_produce_screen(v_drink_pick, guard=guard).kind == "drink_pick"
    assert produce._card_pick_drink_overlay(v_drink_pick, produce.parse_card_offers(v_drink_pick)) is None

    #    d) Real `drink_overflow` must stay `drink_pick` (never `popup_reward`).
    v_overflow = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.0625, 0.7667, 0.049, state="secondary"),
        _el("text", "Pドリンク所持数が上限に達しています。", 0.0667, 0.1375, 0.6074, 0.025),
        _el("text", "保持しておくドリンクを選んでください。", 0.0704, 0.1656, 0.6167, 0.025),
        _el("text", "フレッシュビネガー", 0.3241, 0.6635, 0.3593, 0.0344),
        _el("button", "残す", 0.3259, 0.8771, 0.35, 0.0583, state="primary"),
        ts=1798303815.6,
    )
    assert produce.inspect_produce_screen(v_overflow, guard=guard).kind == "drink_pick"
    assert produce._card_pick_drink_overlay(v_overflow, produce.parse_card_offers(v_overflow)) is None

    #    e) Modal dialog, spend/confirm buttons, or missing effect lines must block dismiss.
    v_dialog = _run16_w7_view(extra_elements=(_el("dialog", "確認", 0.1, 0.3, 0.8, 0.4),))
    assert produce._card_pick_drink_overlay(v_dialog, produce.parse_card_offers(v_dialog)) is None
    for blocker in ("決定", "キャンセル", "交換する", "購入", "使う", "捨てる", "再抽選する"):
        v_blk = _run16_w7_view(extra_elements=(_el("button", blocker, 0.35, 0.88, 0.30, 0.05, state="secondary"),))
        assert produce._card_pick_drink_overlay(v_blk, produce.parse_card_offers(v_blk)) is None
    v_no_eff = _view(*[e for e in _run16_w7_view().elements if not (0.70 <= e.centre[1] <= 0.76)], ts=1798303815.6)
    assert produce._card_pick_drink_overlay(v_no_eff, produce.parse_card_offers(v_no_eff)) is None


def test_overflow_drink_w14_step20_tile_reconstruct_and_checkbox_verify(tmp_path: Path):
    """Pドリンク所持上限 with tall multi-line row missing a button + kanji `夕ーン` / icon prefix
    reconstructs all 4 rows cleanly from detected drink tiles and verifies checkboxes.

    Uses the exact step-20 live OCR boxes from `20261218-143810-初-legend-葛城リーリヤ_白線_`.
    """
    import cv2
    import numpy as np

    # 1. `_fold_overflow_effect` folds kanji `夕` -> `た` and strips leading icon glyphs / `A` before `アクティブ`.
    assert "3たーん" in produce._fold_overflow_effect("30% (3夕ーン)")
    assert "たーん終了時" in produce._fold_overflow_effect("以降、夕ーン終了時、やる気+1")
    assert produce._fold_overflow_effect("回 スキルカード使用数追加+1") == produce._fold_overflow_effect("スキルカード使用数追加+1")
    assert produce._fold_overflow_effect("次に使用する Aアクティブスキル") == produce._fold_overflow_effect("次に使用する アクティブスキル")

    v20 = _view(
        _el("button", "Pドリンク所持上限", 0.037, 0.0625, 0.7667, 0.049, state="secondary"),
        _el("button", "以降、夕ーン終了時、", 0.0741, 0.6625, 0.5111, 0.0833, state="dim"),
        _el("button", "やる気+1", 0.5852, 0.6625, 0.3407, 0.0833, state="dim"),
        _el("button", "回 スキルカード使用数追加+1", 0.0741, 0.7646, 0.8519, 0.0688, state="dim"),
        _el("button", "残す", 0.3259, 0.8771, 0.35, 0.0583, state="primary"),
        _el("text", "Ｐドリンク所持数が上限に達しています。", 0.0667, 0.1375, 0.6074, 0.025),
        _el("text", "保持しておくドリンクを選んでください。", 0.0704, 0.1656, 0.6167, 0.025),
        _el("text", "受け取ったドリンク", 0.0815, 0.2333, 0.3889, 0.0271),
        _el("text", "パラメータ上昇量増加", 0.2926, 0.2906, 0.3407, 0.0271),
        _el("text", "30% (3夕ーン)", 0.2204, 0.3187, 0.2556, 0.0271),
        _el("text", "消費体力減少3ターン", 0.2889, 0.3479, 0.3315, 0.0271),
        _el("text", "固定体力消費2", 0.2926, 0.3781, 0.2296, 0.024),
        _el("text", "手持ちのドリンク", 0.0815, 0.4396, 0.3463, 0.0281),
        _el("text", "次に使用する", 0.2241, 0.5, 0.2167, 0.024),
        _el("text", "Aアクティブスキル", 0.4259, 0.4979, 0.3407, 0.0271),
        _el("text", "カードの効果をもう1回発動（1回・", 0.2222, 0.5271, 0.5407, 0.024),
        _el("text", "1ターン)", 0.2222, 0.5531, 0.1463, 0.0281),
        _el("text", "固定体力消費2", 0.2889, 0.5833, 0.2315, 0.024),
        _el("text", "消費体力増加1ターン", 0.2926, 0.6125, 0.3241, 0.024),
        _el("text", "あと0個選択", 0.4074, 0.9323, 0.1981, 0.025),
        produce.El("tile", (0.0833, 0.5354, 0.1185, 0.0667), "特製ハツボシエキス", "", False, "drink"),
        produce.El("tile", (0.0833, 0.3146, 0.1185, 0.0667), "ブーストエキス", "", False, "drink"),
        produce.El("tile", (0.0833, 0.6708, 0.1185, 0.0667), "厳選初星ブレンド", "", False, "drink"),
        produce.El("tile", (0.0852, 0.7729, 0.1167, 0.0604), "初星ホエイプロテイン", "", False, "drink"),
        ts=400.0,
    )

    def _state() -> produce.ProduceState:
        return produce.ProduceState(
            run_id="t-w14-overflow-step20",
            idol="i_card-kllj-3-000",
            plan="ロジック",
            week=14,
            total_weeks=18,
            midterm_week=10,
            stamina=30,
            max_stamina=45,
            p_points=260,
            stats={"vo": 597, "da": 635, "vi": 2323},
            drinks=["特製ハツボシエキス", "厳選初星ブレンド", "初星ホエイプロテイン"],
            deck=["もう怖くないから", "みんな大好き+", "オトメゴコロ+", "星屑センセーション+"],
        )

    guard = ProduceGuard()

    # 2. `scout_scene` resolves all 4 identities unambiguously and plans an anchored tap.
    st1 = _state()
    rep = produce.scout_scene(v20, st1, deals=2, guard=guard)
    assert rep["screen"] == "drink_pick"
    rows = rep["parsed"]["overflow_rows"]
    assert [(r["section"], r["drink_name"]) for r in rows] == [
        ("received", "ブーストエキス"),
        ("held", "特製ハツボシエキス"),
        ("held", "厳選初星ブレンド"),
        ("held", "初星ホエイプロテイン"),
    ]
    assert rep["recommendation"]["action"] in ("select_overflow_drink", "confirm_overflow")
    assert rep["planned_tap"] is not None
    assert produce._anchored_tap(v20, rep["planned_tap"]) is True

    # 3. `_scout_live_scene` with frame orange checkboxes at held rows 1, 2, 3 and grey at received row 0.
    frame = np.full((960, 540, 3), 210, dtype=np.uint8)
    cx = int(round((0.0741 + 0.8519 * 0.94) * 540))
    for cy_n in (0.5354 + 0.0667 / 2, 0.6708 + 0.0667 / 2, 0.7729 + 0.0604 / 2):
        cy = int(round(cy_n * 960))
        cv2.rectangle(frame, (cx - 12, cy - 12), (cx + 12, cy + 12), (40, 140, 252), -1)

    async def _frame():
        return frame

    r_live = SimpleNamespace(
        frame=_frame,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    st2 = _state()
    rep_live = asyncio.run(produce._scout_live_scene(r_live, v20, st2, 2, guard))
    assert rep_live["screen"] == "drink_pick"
    assert [r["selected"] for r in rep_live["parsed"]["overflow_rows"]] == [False, True, True, True]
    assert rep_live["recommendation"]["action"] in ("select_overflow_drink", "confirm_overflow")
    assert rep_live["planned_tap"] is not None
    assert produce._anchored_tap(v20, rep_live["planned_tap"]) is True


def test_overflow_drink_w13_step214_clipped_bottom_row_tile_checkbox_anchor(tmp_path: Path, monkeypatch):
    """Pドリンク所持上限 where Row 2 misses its wide button and Row 3 is scroll-clipped
    (button centre y=0.7797 is 19px above the actual checkbox at tile midline y=0.8005)
    anchors checkbox Y to the 1-to-1 drink tile midline, verifies all 3 selected rows,
    and confirms `残す` (or toggles the missing row when unchecked).

    Uses the exact step-214 live scene from `20261223-044802-初-legend-葛城リーリヤ_白線_`.
    """
    import cv2
    import numpy as np

    def _scene(remaining_text: str, confirm_state: str):
        return _view(
            _el("button", "Pドリンク所持上限", 0.037, 0.0625, 0.7667, 0.049, state="dim"),
            _el("button", "回 スキルカード使用数追加+1", 0.0741, 0.2875, 0.8519, 0.0833, state="dim"),
            _el("button", "ć", 0.0926, 0.6042, 0.1, 0.0563, state="secondary"),
            _el("button", "次に使用する Aアクティブスキル カードの効果をもう1回発動（1回・ 1ターン)", 0.0741, 0.726, 0.8519, 0.1073, state="dim"),
            _el("button", "残す", 0.3259, 0.8771, 0.3519, 0.0583, state=confirm_state),
            _el("text", "Ｐドリンク所持数が上限に達しています。", 0.0685, 0.1375, 0.6056, 0.024),
            _el("text", "保持しておくドリンクを選んでください。", 0.0704, 0.1656, 0.6204, 0.025),
            _el("text", "受け取ったドリンク", 0.0796, 0.2333, 0.3926, 0.0271),
            _el("text", "手持ちのドリンク", 0.0815, 0.401, 0.3481, 0.0281),
            _el("text", "好印象+3", 0.2889, 0.4823, 0.1574, 0.0281),
            _el("text", "次に使用するアクティブスキル", 0.2241, 0.5625, 0.5444, 0.0271),
            _el("text", "カードの効果をもう1回発動（1回・", 0.2204, 0.5885, 0.5444, 0.0281),
            _el("text", "1ターン)", 0.2241, 0.6188, 0.1444, 0.025),
            _el("text", "固定体力消費2", 0.2907, 0.6479, 0.2315, 0.024),
            _el("text", "消費体力増加1ターン", 0.2907, 0.674, 0.3278, 0.0271),
            _el("text", "固定休力消费2", 0.2907, 0.8177, 0.2278, 0.0177),
            _el("text", remaining_text, 0.4074, 0.9333, 0.187, 0.024),
            produce.El("tile", (0.0833, 0.2958, 0.1167, 0.0656), "初星ホエイプロテイン", "", False, "drink"),
            produce.El("tile", (0.0833, 0.4635, 0.1185, 0.0667), "ルイボスティ一", "", False, "drink"),
            produce.El("tile", (0.0833, 0.599, 0.1185, 0.0667), "特製ハツボシエキス", "", False, "drink"),
            produce.El("tile", (0.0833, 0.7677, 0.1185, 0.0656), "特製ハツボシエキス", "", False, "drink"),
            produce.El("tile", (0.1667, 0.9073, 0.0907, 0.0531), "特製ハツボシエキス", "", False, "drink"),
            ts=414.0,
        )

    def _frame_with_checked(checked_ys: tuple[float, ...]):
        # Cream/light background everywhere (including Row 3's clipped button centre y=0.7797),
        # with orange checkboxes ONLY at the actual tile midlines.
        img = np.full((960, 540, 3), (195, 238, 255), dtype=np.uint8)
        cx = int(round((0.0741 + 0.8519 * 0.94) * 540))
        for cy_n in checked_ys:
            cy = int(round(cy_n * 960))
            cv2.rectangle(img, (cx - 10, cy - 10), (cx + 10, cy + 10), (55, 146, 253), -1)
        return img

    def _state() -> produce.ProduceState:
        return produce.ProduceState(
            run_id="t-w13-overflow-step214",
            idol="i_card-kllj-3-000",
            plan="ロジック",
            week=13,
            total_weeks=18,
            midterm_week=10,
            stamina=40,
            max_stamina=45,
            p_points=200,
            stats={"vo": 525, "da": 818, "vi": 888},
            drinks=["ルイボスティー", "特製ハツボシエキス", "特製ハツボシエキス"],
            deck=["もう怖くないから+", "みんな大好き+", "星屑センセーション", "キラメキ+"],
        )

    desired = ["初星ホエイプロテイン", "特製ハツボシエキス", "特製ハツボシエキス"]
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=list(desired))],
    )

    # 1. Exact step 214: rows 0, 2, 3 are checked at their tile midlines -> confirms `残す`.
    v214 = _scene("あと0個選択", "primary")
    frame214 = _frame_with_checked((0.2958 + 0.0656 / 2, 0.599 + 0.0667 / 2, 0.7677 + 0.0656 / 2))

    async def _get_frame214():
        return frame214

    r214 = SimpleNamespace(
        frame=_get_frame214,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    guard = ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(r214, v214, _state(), 2, guard))
    assert rep["screen"] == "drink_pick"
    rows = rep["parsed"]["overflow_rows"]
    assert [r["selected"] for r in rows] == [True, False, True, True]
    assert abs(rows[3]["point"][1] - (0.7677 + 0.0656 / 2)) < 1e-4
    assert rep["recommendation"]["action"] == "confirm_overflow"
    assert rep["recommendation"]["resulting_drinks"] == desired
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "残す"
    assert produce._anchored_tap(v214, rep["planned_tap"]) is True
    assert guard.check_tap(v214, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Step 210 state: rows 0 and 3 checked, row 2 unchecked (`あと1個選択`) -> toggles row 2.
    v210 = _scene("あと1個選択", "dim")
    frame210 = _frame_with_checked((0.2958 + 0.0656 / 2, 0.7677 + 0.0656 / 2))

    async def _get_frame210():
        return frame210

    r210 = SimpleNamespace(
        frame=_get_frame210,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep210 = asyncio.run(produce._scout_live_scene(r210, v210, _state(), 2, guard))
    assert [r["selected"] for r in rep210["parsed"]["overflow_rows"]] == [True, False, False, True]
    assert rep210["recommendation"]["action"] == "select_overflow_drink"
    assert rep210["recommendation"]["row_index"] == 2
    assert rep210["planned_tap"]["overflow_row"] == 2
    assert produce._anchored_tap(v210, rep210["planned_tap"]) is True


def test_overflow_drink_w14_step40_scroll_clipped_checkbox_and_held_reconcile(tmp_path: Path, monkeypatch):
    """Run #5 W14 Step 40 `Pドリンク所持上限` (`drink_pick`):
    Row 3 (`烏龍茶`) is scroll-clipped at `y_px=799` (white modal margin below):
    - Its tile box `[0.0852, 0.8021, 0.1167, 0.0708]` has midline `cy=804` (5px below the
      scroll clip edge), so a symmetric `[cy-10:cy+10]` patch is 75% white margin and drops
      below 0.25 orange even though the checkbox sliver (`y_px=791..798`) is solid orange.
    - Its clipped bottle icon is misread as `ブーストエキス` with no OCR effect text, while
      Rows 1 & 2 are effect-verified as `特製ハツボシエキス` and `st.drinks` tracks `烏龍茶`.
    Verify:
    1. Trimming trailing solid-white margin rows detects Row 3's orange sliver, reconciles Row 3
       to `烏龍茶`, and plans `confirm_overflow` (`残す`) passing `_anchored_tap` and `ProduceGuard`.
    2. Wrong selection (Row 0 received checked, Row 2 held unchecked) is NOT blindly confirmed;
       it toggles Row 0 off instead.
    3. Completely clipped bottom checkbox (`vis_end == 0`) with `あと0個選択` + primary `残す` and
       rows 0..2 verified `[False, True, True]` infers Row 3 checked via pigeonhole.
    4. Partially visible UNCHECKED bottom sliver (`vis_end > 0`, grey) is NOT overridden.
    """
    import cv2
    import numpy as np
    from gk.agent.produce_guard import ProduceGuard

    def _scene() -> produce.View:
        return _view(
            _el("button", "Pドリンク所持上限", 0.037, 0.0625, 0.7667, 0.049, state="dim"),
            _el("button", "五", 0.0926, 0.5021, 0.1, 0.0563, state="secondary"),
            _el("button", "残す", 0.3259, 0.8771, 0.35, 0.0583, state="primary"),
            _el("text", "Ｐドリンク所持数が上限に達しています。", 0.0667, 0.1375, 0.6074, 0.025),
            _el("text", "保持しておくドリンクを選んでください。", 0.0704, 0.1656, 0.6167, 0.025),
            _el("text", "受け取ったドリンク", 0.0815, 0.2333, 0.3907, 0.0271),
            _el("text", "ランダムな強化済みスキルカード", 0.2296, 0.3031, 0.4981, 0.0208),
            _el("text", "(SSR）を、手札に生成", 0.2444, 0.3302, 0.4222, 0.024),
            _el("text", "手持ちのドリンク", 0.0815, 0.401, 0.3481, 0.0281),
            _el("text", "次に使用するアクティブスキル", 0.2241, 0.4615, 0.5426, 0.024),
            _el("text", "カードの効果をもう1回発動（1回・", 0.2204, 0.4885, 0.5444, 0.025),
            _el("text", "1ターン)", 0.2222, 0.5167, 0.1463, 0.025),
            _el("text", "固定体力消費2", 0.2907, 0.5458, 0.2315, 0.024),
            _el("text", "消費体力増加1ターン", 0.2926, 0.574, 0.3222, 0.024),
            _el("text", "次に使用する", 0.2259, 0.6302, 0.2222, 0.024),
            _el("text", "Aァクティブスキル", 0.4259, 0.6292, 0.3407, 0.024),
            _el("text", "カードの効果をもう1回発動（1回・", 0.2222, 0.6583, 0.5444, 0.024),
            _el("text", "1ターン)", 0.2222, 0.6844, 0.1463, 0.0271),
            _el("text", "固定体力消費2", 0.2907, 0.7146, 0.2296, 0.024),
            _el("text", "消費体力増加1ターン", 0.2907, 0.7406, 0.3278, 0.0271),
            _el("text", "あと0個選択", 0.4074, 0.9333, 0.187, 0.024),
            produce.El("tile", (0.0833, 0.2958, 0.1185, 0.0656), "初星スペシャル青汁", "", False, "drink"),
            produce.El("tile", (0.0833, 0.4969, 0.1167, 0.0667), "特製ハツボシエキス", "", False, "drink"),
            produce.El("tile", (0.0833, 0.6656, 0.1167, 0.0667), "特製ハツボシエキス", "", False, "drink"),
            produce.El("tile", (0.0852, 0.8021, 0.1167, 0.0708), "ブーストエキス", "", False, "drink"),
            produce.El("tile", (0.0537, 0.9073, 0.0926, 0.0542), "特製ハツボシエキス", "", False, "drink"),
            produce.El("tile", (0.1667, 0.9083, 0.0926, 0.0521), "特製ハツボシエキス", "", False, "drink"),
            ts=440.0,
        )

    def _frame(checked_rows: tuple[int, ...], *, clip_y: int = 799) -> np.ndarray:
        # Cream row background above `clip_y`, pure white modal margin at/below `clip_y`.
        img = np.full((960, 540, 3), (206, 243, 255), dtype=np.uint8)
        cx = int(round(0.87 * 540))
        box_tops = {0: 305, 1: 499, 2: 661, 3: 791}
        for idx in checked_rows:
            top = box_tops[idx]
            cv2.rectangle(img, (cx - 10, top), (cx + 10, top + 20), (20, 120, 253), -1)
        img[clip_y:, :] = (255, 255, 255)
        return img

    def _state() -> produce.ProduceState:
        return produce.ProduceState(
            run_id="t-w14-overflow-step40",
            idol="i_card-kllj-3-000",
            plan="ロジック",
            week=14,
            total_weeks=18,
            midterm_week=10,
            stamina=45,
            max_stamina=45,
            p_points=380,
            stats={"vo": 525, "da": 818, "vi": 942},
            drinks=["特製ハツボシエキス", "特製ハツボシエキス", "烏龍茶"],
            deck=["もう怖くないから+", "みんな大好き+", "星屑センセーション", "キラメキ+"],
        )

    desired = ["特製ハツボシエキス", "特製ハツボシエキス", "烏龍茶"]
    seen_held: list[list[str]] = []

    def _fake_rank(cfg, new_names, **kw):
        seen_held.append(list(cfg["drinks"]))
        return [SimpleNamespace(resulting_drinks=list(desired))]

    monkeypatch.setattr(produce.produce_pick, "rank_drink_picks", _fake_rank)
    guard = ProduceGuard()

    # 1. Exact W14 Step 40: rows 1, 2, 3 checked (row 3 clipped at y=799) -> confirms `残す`.
    v40 = _scene()
    f40 = _frame((1, 2, 3), clip_y=799)

    async def _get_f40():
        return f40

    r40 = SimpleNamespace(
        frame=_get_f40,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep = asyncio.run(produce._scout_live_scene(r40, v40, _state(), 2, guard))
    assert rep["screen"] == "drink_pick"
    rows = rep["parsed"]["overflow_rows"]
    assert [r["selected"] for r in rows] == [False, True, True, True]
    assert [r["drink_name"] for r in rows] == [
        "初星スペシャル青汁",
        "特製ハツボシエキス",
        "特製ハツボシエキス",
        "烏龍茶",
    ]
    assert seen_held[-1] == ["特製ハツボシエキス", "特製ハツボシエキス", "烏龍茶"]
    assert rep["recommendation"]["action"] == "confirm_overflow"
    assert rep["recommendation"]["resulting_drinks"] == desired
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "残す"
    assert produce._anchored_tap(v40, rep["planned_tap"]) is True
    assert guard.check_tap(v40, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Wrong drinks checked (received row 0 checked, held row 2 unchecked) -> toggles row 0, never confirms `残す`.
    f_wrong = _frame((0, 1, 3), clip_y=799)

    async def _get_f_wrong():
        return f_wrong

    r_wrong = SimpleNamespace(
        frame=_get_f_wrong,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep_wrong = asyncio.run(produce._scout_live_scene(r_wrong, _scene(), _state(), 2, guard))
    assert [r["selected"] for r in rep_wrong["parsed"]["overflow_rows"]] == [True, True, False, True]
    assert rep_wrong["recommendation"]["action"] == "select_overflow_drink"
    assert rep_wrong["recommendation"]["row_index"] == 0
    assert rep_wrong["recommendation"]["deselect"] is True
    assert rep_wrong["planned_tap"]["overflow_row"] == 0
    assert produce._anchored_tap(v40, rep_wrong["planned_tap"]) is True

    # 3. Completely clipped bottom checkbox (`clip_y=790`, vis_end == 0) with rows 0..2 verified `[False, True, True]`
    #    + `あと0個選択` + primary `残す` -> pigeonhole verifies row 3 checked and confirms `残す`.
    f_full_clip = _frame((1, 2), clip_y=790)

    async def _get_f_full_clip():
        return f_full_clip

    r_full_clip = SimpleNamespace(
        frame=_get_f_full_clip,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep_fc = asyncio.run(produce._scout_live_scene(r_full_clip, _scene(), _state(), 2, guard))
    assert [r["selected"] for r in rep_fc["parsed"]["overflow_rows"]] == [False, True, True, True]
    assert rep_fc["recommendation"]["action"] == "confirm_overflow"
    assert rep_fc["planned_tap"]["label"] == "残す"

    # 4. Partially visible UNCHECKED bottom sliver (`vis_end > 0`, no orange on row 3) with only 2 checked
    #    -> does NOT override observed unchecked sliver; stays `wait_drink: unverified overflow selection`.
    f_uncheck = _frame((1, 2), clip_y=799)

    async def _get_f_uncheck():
        return f_uncheck

    r_uncheck = SimpleNamespace(
        frame=_get_f_uncheck,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep_uc = asyncio.run(produce._scout_live_scene(r_uncheck, _scene(), _state(), 2, guard))
    assert rep_uc["recommendation"] == {"action": "wait_drink", "reason": "unverified overflow selection"}
    assert rep_uc["planned_tap"] is None


def test_overflow_drink_w5_step16_text_confirm_and_missing_row_buttons(tmp_path: Path, monkeypatch):
    """Pドリンク所持上限 where `残す` is detected as `text` (no button wrapper),
    rows 0 and 1 lack row buttons, Row 0 has `夕ーン` + y-jitter (`集中+1` above `以降、夕ーン終了時、`),
    and Row 2 has icon glyph `G` before `消費体力減少3ターン`.

    Uses the exact Week 5 step-16 live scene from `20261223-194432-初-legend-auto`.
    """
    import cv2
    import numpy as np

    def _scene(remaining_text: str = "あと0個選択"):
        return _view(
            _el("button", "Pドリンク所持上限", 0.037, 0.0958, 0.7667, 0.049, state="dim"),
            _el("text", "30％ (3夕ーン)", 0.2222, 0.5229, 0.2537, 0.024),
            _el("text", "消費体力減少3ターン", 0.2852, 0.549, 0.3352, 0.0271),
            _el("text", "固定体力消費2", 0.2907, 0.5781, 0.2296, 0.024),
            _el("text", "パラメータ上昇量増加", 0.2944, 0.4948, 0.337, 0.024),
            _el("button", "山札か捨札にあるアイドル固有スキル カード1枚を手札に移動 G 消費体力減少3ターン", 0.0741, 0.6292, 0.8519, 0.0938, state="dim"),
            _el("button", "絶好調1ターン 元気+9", 0.0741, 0.7417, 0.8519, 0.0833, state="dim"),
            _el("text", "→", 0.3667, 0.8896, 0.0352, 0.0292),
            _el("text", remaining_text, 0.4056, 0.9323, 0.1907, 0.025),
            _el("text", "残す", 0.4833, 0.8896, 0.0963, 0.0323),
            _el("text", "Ｐドリンク所持数が上限に達しています。", 0.0667, 0.1708, 0.6093, 0.025),
            _el("text", "保持しておくドリンクを選んでください。", 0.0704, 0.2, 0.6204, 0.024),
            _el("text", "受け取ったドリンク", 0.0815, 0.2667, 0.3907, 0.0271),
            _el("text", "以降、夕ーン終了時、", 0.2222, 0.3479, 0.3278, 0.0271),
            _el("text", "集中+1", 0.6185, 0.3469, 0.1259, 0.0292),
            _el("text", "手持ちのドリンク", 0.0815, 0.4344, 0.3481, 0.0281),
            produce.El("tile", (0.0833, 0.6427, 0.1185, 0.0667), "パワフル漢方ドリンク", "", False, "drink"),
            produce.El("tile", (0.0833, 0.5156, 0.1185, 0.0667), "ブーストエキス", "", False, "drink"),
            produce.El("tile", (0.0833, 0.3281, 0.1185, 0.0667), "厳選初星マキアート", "", False, "drink"),
            produce.El("tile", (0.0833, 0.751, 0.1185, 0.0667), "スタミナ爆発ドリンク", "", False, "drink"),
            ts=516.0,
        )

    def _frame(checked_indices: tuple[int, ...], *, confirm_orange: bool = True):
        img = np.full((960, 540, 3), 235, dtype=np.uint8)
        cx = int(round((0.0741 + 0.8519 * 0.94) * 540))
        tile_ys = (0.3281 + 0.0667 / 2, 0.5156 + 0.0667 / 2, 0.6427 + 0.0667 / 2, 0.751 + 0.0667 / 2)
        for idx in checked_indices:
            cy = int(round(tile_ys[idx] * 960))
            cv2.rectangle(img, (cx - 10, cy - 10), (cx + 10, cy + 10), (45, 145, 252), -1)
        if confirm_orange:
            cv2.rectangle(img, (int(0.35 * 540), int(0.875 * 960)), (int(0.65 * 540), int(0.935 * 960)), (45, 145, 252), -1)
        return img

    def _state() -> produce.ProduceState:
        return produce.ProduceState(
            run_id="t-w5-overflow-step16",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            week=5,
            total_weeks=18,
            midterm_week=10,
            stamina=45,
            max_stamina=45,
            p_points=153,
            stats={"vo": 375, "da": 357, "vi": 524},
            drinks=["ブーストエキス", "パワフル漢方ドリンク", "スタミナ爆発ドリンク"],
            deck=["国民的アイドル", "魅惑の視線", "存在感", "成就"],
        )

    guard = ProduceGuard()
    v16 = _scene()

    # 1. Keeping all 3 held drinks -> identifies all 4 drinks and confirms `残す`.
    keep_held = ["ブーストエキス", "パワフル漢方ドリンク", "スタミナ爆発ドリンク"]
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=list(keep_held))],
    )
    rep_keep = produce.scout_scene(v16, _state(), deals=2, guard=guard)
    assert rep_keep["screen"] == "drink_pick"
    rows = rep_keep["parsed"]["overflow_rows"]
    assert [(r["section"], r["drink_name"]) for r in rows] == [
        ("received", "厳選初星マキアート"),
        ("held", "ブーストエキス"),
        ("held", "パワフル漢方ドリンク"),
        ("held", "スタミナ爆発ドリンク"),
    ]
    assert rep_keep["recommendation"]["action"] == "confirm_overflow"
    assert rep_keep["planned_tap"] is not None
    assert rep_keep["planned_tap"]["label"] == "残す"
    assert produce._anchored_tap(v16, rep_keep["planned_tap"]) is True
    assert guard.check_tap(v16, rep_keep["planned_tap"]["label"], rep_keep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Replacing a held drink with `厳選初星マキアート` on live frame -> toggles deselected held row.
    take_new = ["厳選初星マキアート", "ブーストエキス", "パワフル漢方ドリンク"]
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=list(take_new))],
    )
    f_live = _frame((1, 2, 3), confirm_orange=True)

    async def _get_f_live():
        return f_live

    r_live = SimpleNamespace(
        frame=_get_f_live,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep_swap = asyncio.run(produce._scout_live_scene(r_live, v16, _state(), 2, guard))
    assert [r["selected"] for r in rep_swap["parsed"]["overflow_rows"]] == [False, True, True, True]
    assert rep_swap["recommendation"]["action"] == "select_overflow_drink"
    assert rep_swap["recommendation"]["pick"] == "スタミナ爆発ドリンク"
    assert rep_swap["recommendation"]["deselect"] is True
    assert rep_swap["planned_tap"]["overflow_row"] == 3
    assert produce._anchored_tap(v16, rep_swap["planned_tap"]) is True

    # 3. Grey (non-orange) `残す` pill on live frame must NOT confirm_overflow.
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=list(keep_held))],
    )
    f_dim = _frame((1, 2, 3), confirm_orange=False)

    async def _get_f_dim():
        return f_dim

    r_dim = SimpleNamespace(
        frame=_get_f_dim,
        service=SimpleNamespace(reader=None, cfg=SimpleNamespace(data=tmp_path)),
    )
    rep_dim = asyncio.run(produce._scout_live_scene(r_dim, v16, _state(), 2, guard))
    assert rep_dim["recommendation"] == {"action": "wait_drink", "reason": "unverified overflow selection"}
    assert rep_dim["planned_tap"] is None


def test_stale_delete_pick_after_confirm_delete_payment_waits_for_toast(tmp_path: Path):
    """A stale closing `delete_pick` frame 1.8s after `confirm_delete_payment` emits `wait_delete_confirm`
    (`planned_tap: None`) instead of hard-stopping with `stop_unverified_delete`; unrelated delete modals
    still hard-stop, and resuming onto `元気な挨拶+を削除しました` dismisses cleanly.
    """
    stale_v = _view(
        _el("text", "スキルカードを削除しますか？", 0.14, 0.35, 0.72, 0.03),
        _el("text", "スキルカード削除", 0.10, 0.08, 0.40, 0.03),
        _el("button", "削除", 0.56, 0.88, 0.28, 0.06, state="primary"),
        _el("button", "キャンセル", 0.16, 0.88, 0.28, 0.06, state="secondary"),
        ts=1001.84,
    )
    toast_v = _view(
        _el("button", "相談", 0.0444, 0.0187, 0.2222, 0.0917, state="dim"),
        _el("button", "持っているスキルカードの強化や削除ができます。", 0.1296, 0.6813, 0.7407, 0.0375, state="dim"),
        _el("text", "元気な挨拶+を削除しました", 0.18, 0.76, 0.64, 0.03),
        _el("text", "35/45", 0.42, 0.04, 0.16, 0.03),
        _el("text", "90", 0.50, 0.07, 0.10, 0.03),
        ts=1005.0,
    )

    def _state(run_id: str, *, with_confirm: bool) -> produce.ProduceState:
        hist = []
        if with_confirm:
            hist.append({
                "ts": 1000.0,
                "step": 121,
                "week": 17,
                "screen": "setup_modal",
                "dry_run": False,
                "recommendation": {
                    "action": "confirm_delete_payment",
                    "modal": "スキルカード削除確認",
                    "delete_cost": 125,
                    "delete": "元気な挨拶+",
                },
                "planned_tap": {"label": "削除", "point": [0.6982, 0.9062]},
            })
        return produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            idol="i_card-kllj-3-000",
            plan="ロジック",
            dry_run=False,
            week=17,
            total_weeks=18,
            midterm_week=10,
            stamina=35,
            max_stamina=45,
            p_points=90,
            stats={"vo": 1269, "da": 775, "vi": 2736},
            history=hist,
        )

    guard = ProduceGuard()

    # 1. Stale `delete_pick` 1.84s after `confirm_delete_payment` -> `wait_delete_confirm`, no tap.
    st_recent = _state("t-w17-delete-stale", with_confirm=True)
    r_recent = FakeProduceRun([stale_v], data_dir=tmp_path)
    rep_recent = asyncio.run(produce._scout_live_scene(r_recent, stale_v, st_recent, 0, guard))
    assert rep_recent["planned_tap"] is None
    assert rep_recent["recommendation"]["action"] == "wait_delete_confirm"

    # 2. Unrelated `delete_pick` (no prior `confirm_delete_payment`) -> STILL hard-stops with `stop_unverified_delete`.
    st_unexp = _state("t-w17-delete-unexp", with_confirm=False)
    r_unexp = FakeProduceRun([stale_v], data_dir=tmp_path)
    rep_unexp = asyncio.run(produce._scout_live_scene(r_unexp, stale_v, st_unexp, 0, guard))
    assert rep_unexp["planned_tap"] is None
    assert rep_unexp["recommendation"]["action"] == "stop_unverified_delete"

    # 3. Past the 5s window -> ALSO still hard-stops with `stop_unverified_delete`.
    late_v = _view(*stale_v.elements, ts=1008.0)
    st_late = _state("t-w17-delete-late", with_confirm=True)
    rep_late = asyncio.run(produce._scout_live_scene(FakeProduceRun([late_v], data_dir=tmp_path), late_v, st_late, 0, guard))
    assert rep_late["planned_tap"] is None
    assert rep_late["recommendation"]["action"] == "stop_unverified_delete"

    # 4. Resuming from `20261218-145101`-like state directly onto `元気な挨拶+を削除しました` dismisses cleanly.
    d = tmp_path / "resume_w17_delete_toast"
    parent = _state("20261218-145101-w17-del", with_confirm=True)
    parent.history.append({
        "ts": 1001.84,
        "step": 122,
        "week": 17,
        "screen": "delete_pick",
        "dry_run": False,
        "recommendation": {"action": "stop_unverified_delete", "reason": "Unexpected deletion confirmation"},
        "planned_tap": None,
    })
    produce.save_run(d, parent)
    r_resume = FakeProduceRun(
        [toast_v],
        args={"dry_run": "0", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "1"},
        data_dir=d,
    )
    out = asyncio.run(produce.produce_play(r_resume))
    assert not out.startswith("stopped safely"), out
    assert len(r_resume.taps) == 1
    assert r_resume.taps[0][0] == "元気な挨拶+を削除しました"


def test_stale_delete_pick_preview_after_confirm_delete_waits_for_modal_and_resumes(tmp_path: Path):
    """Wave 58H: A stale pre-modal `delete_pick` preview frame within 5s of `confirm_delete`
    waits (`wait_delete_modal`, `planned_tap=None`, preserving `pending_delete`) instead of
    hard-stopping with `stop_unverified_delete`, then confirms the subsequent verified
    `スキルカード削除` modal (`330 → 230`, `100P`). Mismatched preview cards, expired wait
    windows, partial modal headers, wrong modal card/`+`/debit/prompt, or danger cues still
    fail closed (`stop_unverified_delete` / `GuardBlocked`). Post-`campaign_state.restore`
    resume on a parked `スキルカード削除` modal also recovers cleanly.
    """
    from copy import deepcopy

    target = "軌道修正+"

    def _stale_preview(*, selected_text: str = target, with_modal_header: bool = False, ts: float = 1001.9) -> View:
        els = [
            _el("button", "削除", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("text", selected_text, 0.263, 0.0813, 0.2, 0.0281),
            _el("text", "パラメータ+6", 0.2907, 0.1187, 0.2611, 0.0271),
            _el("text", "削除するスキルカードを選んでください", 0.12, 0.27, 0.76, 0.025),
            _el("tile", selected_text, 0.05, 0.0854, 0.2, 0.1125),
            _el("tile", "ステージングの基本", 0.1111, 0.3104, 0.1667, 0.0938),
            _el("tile", "ステップの基本", 0.3148, 0.3104, 0.1667, 0.0927),
            _el("tile", target, 0.7222, 0.3104, 0.1648, 0.0938),
            _el("button", "X キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
        ]
        if with_modal_header:
            els.append(_el("button", "スキルカード削除", 0.037, 0.4281, 0.7667, 0.049, state="dim"))
        return _view(*els, ts=ts)

    def _confirm_modal(
        *,
        card_text: str = target,
        before_p: str = "330",
        arrow_text: str = "→",
        after_p: str = "230",
        prompt_text: str = "Pポイントを使用してスキルカードを削除しますか?",
        extra_els: tuple = (),
        ts: float = 1003.4,
    ) -> View:
        els = [
            _el("button", "削除", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("button", "スキルカード削除", 0.037, 0.4281, 0.7667, 0.049, state="dim"),
            _el("button", "X キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", target, 0.263, 0.0813, 0.2, 0.0281),
            _el("text", card_text, 0.2796, 0.5604, 0.2019, 0.0281),
            _el("text", "パラメータ+6", 0.3074, 0.5969, 0.2574, 0.025),
            _el("text", "集中+3", 0.4093, 0.626, 0.1259, 0.026),
            _el("text", before_p, 0.4296, 0.7823, 0.0907, 0.026),
            _el("text", after_p, 0.6426, 0.7844, 0.0833, 0.0229),
            _el("badge", "", 0.2315, 0.6, 0.0204, 0.0115),
            _el("tile", target, 0.05, 0.0854, 0.2, 0.1125),
            _el("tile", "軌道修正", 0.0944, 0.5604, 0.1778, 0.1),
            _el("tile", "ステップの基本", 0.3148, 0.3104, 0.1667, 0.0927),
            _el("tile", target, 0.7222, 0.3104, 0.1648, 0.0938),
        ]
        if prompt_text:
            els.append(_el("text", prompt_text, 0.0704, 0.5052, 0.7889, 0.0208))
        if arrow_text:
            els.append(_el("text", arrow_text, 0.55, 0.7854, 0.0481, 0.0198))
        els.extend(extra_els)
        return _view(*els, ts=ts)

    def _state(run_id: str) -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
            week=5,
            total_weeks=18,
            midterm_week=10,
            stamina=38,
            max_stamina=45,
            p_points=330,
            stats={"vo": 281, "da": 452, "vi": 74},
            deck=["ステップの基本", "ステージングの基本", target, "無自覚チャーム"],
            consult_delete_count=0,
            consult_delete_request={"kind": "delete", "target": target, "price": 100},
            pending_delete=(target, "modal", 1000.0),
        )

    guard = ProduceGuard()

    # 1. Positive live-in-session: stale pre-modal preview waits and preserves `pending_delete`,
    #    then the next frame with the open confirmation modal confirms `削除` (100P) and passes guard.
    st_live = _state("t-w5-delete-modal-wait")
    v_stale = _stale_preview(ts=1001.9)
    rep_wait = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_stale], data_dir=tmp_path), v_stale, st_live, 0, guard))
    assert rep_wait["planned_tap"] is None
    assert rep_wait["recommendation"]["action"] == "wait_delete_modal"
    assert rep_wait["recommendation"]["delete"] == target
    assert st_live.pending_delete == (target, "modal", 1000.0)

    v_modal = _confirm_modal(ts=1003.4)
    rep_modal = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_modal], data_dir=tmp_path), v_modal, st_live, 0, guard))
    assert rep_modal["screen"] == "setup_modal"
    assert rep_modal["recommendation"]["action"] == "confirm_delete_payment"
    assert rep_modal["recommendation"]["delete"] == target
    assert rep_modal["recommendation"]["delete_cost"] == 100
    assert rep_modal["planned_tap"] is not None
    assert rep_modal["planned_tap"]["label"] == "削除"
    verdict = guard.check_tap(v_modal, rep_modal["planned_tap"]["label"], reason=rep_modal["planned_tap"]["reason"])
    assert verdict["decision"] == "allow"

    # 2. Fail-closed negatives on stale preview:
    # (a) Different selected card on stale preview
    st_wrong_sel = _state("t-w5-delete-wrong-sel")
    v_wrong_sel = _stale_preview(selected_text="ステップの基本", ts=1001.9)
    rep_wrong_sel = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_wrong_sel], data_dir=tmp_path), v_wrong_sel, st_wrong_sel, 0, guard))
    assert rep_wrong_sel["planned_tap"] is None
    assert rep_wrong_sel["recommendation"]["action"] == "stop_unverified_delete"
    assert st_wrong_sel.pending_delete is None

    # (b) Past the 5s settling window
    st_expired = _state("t-w5-delete-expired")
    v_expired = _stale_preview(ts=1006.0)
    rep_expired = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_expired], data_dir=tmp_path), v_expired, st_expired, 0, guard))
    assert rep_expired["planned_tap"] is None
    assert rep_expired["recommendation"]["action"] == "stop_unverified_delete"
    assert st_expired.pending_delete is None

    # (c) Partial `スキルカード削除` header present without verified prompt/debit
    st_partial = _state("t-w5-delete-partial-hdr")
    v_partial = _stale_preview(with_modal_header=True, ts=1001.9)
    rep_partial = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_partial], data_dir=tmp_path), v_partial, st_partial, 0, guard))
    assert rep_partial["planned_tap"] is None
    assert rep_partial["recommendation"]["action"] == "stop_unverified_delete"
    assert st_partial.pending_delete is None

    # 3. Fail-closed negatives on confirmation modal: wrong card, wrong `+`, wrong debit, missing arrow, missing prompt, danger cue
    for bad_label, bad_modal in (
        ("wrong_card", _confirm_modal(card_text="ステップの基本")),
        ("missing_plus", _confirm_modal(card_text="軌道修正")),
        ("wrong_debit", _confirm_modal(after_p="250")),
        ("missing_arrow", _confirm_modal(arrow_text="")),
        ("missing_prompt", _confirm_modal(prompt_text="")),
    ):
        st_bad = _state(f"t-w5-delete-bad-{bad_label}")
        rep_bad = asyncio.run(produce._scout_live_scene(FakeProduceRun([bad_modal], data_dir=tmp_path), bad_modal, st_bad, 0, guard))
        assert rep_bad["planned_tap"] is None, bad_label
        assert rep_bad["recommendation"]["action"] == "stop_unverified_delete", bad_label
        assert st_bad.pending_delete is None, bad_label

    v_danger = _confirm_modal(extra_els=(_el("text", "ジュエルを消費して購入", 0.2, 0.74, 0.6, 0.025),))
    assert guard.classify(v_danger).dangerous
    with pytest.raises(produce.GuardBlocked):
        guard.check_tap(v_danger, "削除", reason="test danger")

    # 4. Post-`campaign_state.restore` resume on parked `スキルカード削除` modal recovers cleanly.
    d = tmp_path / "resume_w5_paid_delete"
    parent_id = "20261227-014056-初-legend-test-agitato"
    parent = produce.ProduceState(
        run_id=parent_id,
        campaign_origin=parent_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=5,
        total_weeks=18,
        midterm_week=10,
        stamina=38,
        max_stamina=45,
        p_points=330,
        stats={"vo": 281, "da": 452, "vi": 74},
        deck=["ステップの基本", "ステージングの基本", target, "無自覚チャーム"],
        items=["天性の才能"],
        drinks=["リカバリドリンク"],
        consult_delete_count=0,
        started_at=900.0,
        updated_at=1001.3,
        history=[
            {
                "ts": 993.6,
                "week": 5,
                "p_points": 330,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": target, "price": 100, "delta_vs_base": 215.7}},
                "planned_tap": {"label": "削除 100"},
            },
            {
                "ts": 996.7,
                "week": 5,
                "p_points": 330,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": target, "price": 100},
                "planned_tap": {"label": "軌道修正"},
            },
            {
                "ts": 999.4,
                "week": 5,
                "p_points": 330,
                "screen": "delete_pick",
                "recommendation": {"action": "confirm_delete", "delete": target},
                "planned_tap": {"label": "削除"},
            },
            {
                "ts": 1001.3,
                "week": 5,
                "p_points": 330,
                "screen": "delete_pick",
                "recommendation": {"action": "stop_unverified_delete", "reason": "Unverified card deletion target or debit"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(d, parent)
    m1 = _confirm_modal(ts=1031.4)
    m2 = deepcopy(m1)
    m2.ts = m1.ts + 1.0
    r_resume = FakeProduceRun(
        [m1, m2],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "",
            "plan": "",
            "resume_campaign": parent_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=d,
    )
    out_resume = asyncio.run(produce.produce_play(r_resume))
    assert not out_resume.startswith("stopped safely"), out_resume
    assert len(r_resume.taps) == 1
    assert r_resume.taps[0][0] == "削除"


def test_skip_dialogue_uses_moderate_settle():
    """`skip_dialogue` uses `SETTLE_MODERATE_S` so pre-MV / cutscene skip fade-outs don't trip 1-step repeat-tap."""
    assert produce._post_tap_settle_s("dialogue", {"action": "skip_dialogue"}, {"label": "DSKIP"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("event_choice", {"action": "skip_dialogue"}, {"label": "SKIP"}) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s("event_choice", {"action": "fast_forward"}, {"label": "早送り"}) == produce.SETTLE_DIALOGUE_S


def test_resume_campaign_allows_post_produce_final_eval(tmp_path: Path):
    """`resume_campaign` on a W18 final-exam run (or `post_produce=True`) resumes cleanly onto
    `最終プロデュース評価` (`16543`, `TAPで次へ`) without `expected an in-Produce map or reward`;
    mid-produce runs (e.g. W5) still fail closed.
    """
    v_eval = _view(
        _el("text", "最終プロデュース評価", 0.20, 0.12, 0.60, 0.04),
        _el("text", "16543", 0.35, 0.45, 0.30, 0.06),
        _el("text", "TAPで次へ", 0.32, 0.88, 0.36, 0.03),
        ts=500.0,
    )

    # 1. W18 final run (`20261218-152539`-like) resumes cleanly and taps `TAPで次へ`.
    d_ok = tmp_path / "resume_final_eval_ok"
    parent_ok = produce.ProduceState(
        run_id="20261218-152539-final-eval",
        campaign_origin="20261218-152539-final-eval",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        dry_run=False,
        week=18,
        total_weeks=18,
        midterm_week=10,
        post_produce=False,
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        stats={"vo": 1309, "da": 832, "vi": 2820},
        history=[{"ts": 450.0, "week": 18, "screen": "event_choice", "recommendation": {"action": "skip"}}],
    )
    produce.save_run(d_ok, parent_ok)
    r_ok = FakeProduceRun(
        [v_eval],
        args={"dry_run": "0", "idol": parent_ok.idol, "resume_campaign": parent_ok.run_id, "max_steps": "1"},
        data_dir=d_ok,
    )
    out_ok = asyncio.run(produce.produce_play(r_ok))
    assert not out_ok.startswith("stopped safely"), out_ok
    assert len(r_ok.taps) == 1
    assert r_ok.taps[0][0] == "TAPで次へ"

    # 2. Negative: mid-produce W5 run still refuses `result` on resume.
    d_mid = tmp_path / "resume_final_eval_mid"
    parent_mid = produce.ProduceState(
        run_id="20261218-w5-mid",
        campaign_origin="20261218-w5-mid",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        dry_run=False,
        week=5,
        total_weeks=18,
        midterm_week=10,
        post_produce=False,
        history=[{"ts": 450.0, "week": 5, "screen": "week_schedule"}],
    )
    produce.save_run(d_mid, parent_mid)
    r_mid = FakeProduceRun(
        [v_eval],
        args={"dry_run": "0", "idol": parent_mid.idol, "resume_campaign": parent_mid.run_id, "max_steps": "1"},
        data_dir=d_mid,
    )
    out_mid = asyncio.run(produce.produce_play(r_mid))
    assert out_mid == "stopped safely: expected an in-Produce map or reward"
    assert not r_mid.taps


def test_step1_idol_setup_next_transition_waits_for_step2_support_and_writes_slot20(tmp_path: Path):
    """Live regression (`20261219-084108-初-legend-葛城リーリヤ_Agitato_` steps 263–267):
    After tapping `次へ` on `1.アイドル選択`, the DMM/Wine transition to `2.サポート選択` can hold
    a cached/frozen `step1_idol` frame for >2s while support presets and rentals load.
    1) Consecutive frozen `step1_idol` frames (even without readable `次へ`, and exceeding
       `NO_PLANNED_TAP_MAX_STREAK=4`) must wait via `wait_setup_transition` without re-tapping
       or stopping safely.
    2) Once `2.サポート選択` arrives on preset `20/20` with 3x `プラン不一致`, empty `レンタルのみ +`,
       and dimmed `次`, it must clear the pending transition and enter `write_slot20` instead of
       stopping on `プラン不一致` or dimmed `次へ`.
    3) If `setup_next` was genuinely dropped and `step1_idol` stays past `SETUP_NEXT_TRANSITION_WAIT_S`,
       the pending transition expires and retries `setup_next` cleanly.
    """
    def _frozen_step1_view(ts: float, *, with_next: bool = False) -> View:
        els = [
            _el("button", "1.アイドル選択", 0.01, 0.02, 0.25, 0.03, state="dim"),
            _el("text", "[Agitato]", 0.8148, 0.0479, 0.1556, 0.0281),
            _el("text", "葛城リーリヤ", 0.5389, 0.076, 0.4296, 0.0458),
            _el("text", "d Agitato", 0.5667, 0.126, 0.1685, 0.0281),
            _el("button", "育成情報", 0.04, 0.825, 0.24, 0.055, state="secondary"),
            _el("button", "編成詳細", 0.72, 0.825, 0.24, 0.055, state="secondary"),
            El("tile", (0.7296, 0.3917, 0.0833, 0.0469), "天性の才能", tile_class="item"),
            El("tile", (0.6259, 0.3906, 0.087, 0.049), "無自覚チャーム", tile_class="card"),
        ]
        if with_next:
            els.append(_el("button", "次へ", 0.32, 0.81, 0.36, 0.075, state="primary"))
        return _view(*els, ts=ts)

    def _live_step2_mismatch_view(ts: float) -> View:
        # Exact live `/api/scene` elements from `setup_step2_stop.jpg` (preset 20/20 with 3x プラン不一致).
        return _view(
            _el("button", "2.サポート選択", 0.0556, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("text", "[Agitato]", 0.8148, 0.0479, 0.1556, 0.0281),
            _el("text", "葛城リーリヤ", 0.5389, 0.076, 0.4296, 0.0458),
            _el("button", "通常・SPレッスン上限 合計+90", 0.2593, 0.4552, 0.2741, 0.0844, state="primary"),
            _el("text", "三20/20", 0.0315, 0.5073, 0.1667, 0.0323),
            _el("button", "ラ不 一致", 0.4519, 0.5552, 0.1963, 0.024, state="primary"),
            _el("button", "プラン不ー 一致", 0.137, 0.6583, 0.1963, 0.025, state="primary"),
            _el("button", "プラン不ー 一致", 0.4519, 0.6583, 0.1963, 0.025, state="primary"),
            _el("button", "レンタルのみ +", 0.6667, 0.6583, 0.2963, 0.0948, state="dim"),
            _el("button", "リセット", 0.5519, 0.7604, 0.163, 0.0312, state="secondary"),
            _el("button", "おまかせ", 0.7444, 0.7604, 0.2148, 0.0312, state="secondary"),
            _el("text", "サポートカード編成20", 0.0352, 0.7667, 0.2981, 0.0208),
            _el("button", "次", 0.3222, 0.8042, 0.3574, 0.0802, state="dim"),
            _el("button", "国 編成詳細", 0.7074, 0.8292, 0.2556, 0.0437, state="secondary"),
            _el("text", "育成情報", 0.1111, 0.8385, 0.1481, 0.0281),
            ts=ts,
        )

    # 1. End-to-end `produce_play`: tap `次へ` on step 1, survive 5 frozen/unreadable step1_idol frames
    # (> NO_PLANNED_TAP_MAX_STREAK=4), then land on live `2.サポート選択` with プラン不一致 and enter write_slot20.
    t0 = 1797669942.0
    views = [
        _frozen_step1_view(t0, with_next=True),
        _frozen_step1_view(t0 + 0.85, with_next=False),
        _frozen_step1_view(t0 + 1.30, with_next=False),
        _frozen_step1_view(t0 + 1.75, with_next=False),
        _frozen_step1_view(t0 + 2.20, with_next=False),
        _frozen_step1_view(t0 + 2.65, with_next=True),  # even if 次へ is readable, do not double-tap during settle
        _live_step2_mismatch_view(t0 + 3.10),
    ]
    import numpy as np

    r = FakeProduceRun(
        views,
        args={"dry_run": "0", "idol": "葛城リーリヤ【Agitato】", "loadout": "keep", "max_steps": "7"},
        data_dir=tmp_path / "run_transition",
    )

    async def _blank_frame():
        return np.full((960, 540, 3), 210, dtype=np.uint8)

    r.frame = _blank_frame
    out = asyncio.run(produce.produce_play(r))
    assert not out.startswith("stopped safely"), out
    # Exactly one tap on `次へ` (step 1); the 5 frozen frames waited via `wait_setup_transition`.
    assert len(r.taps) == 1
    assert r.taps[0][0] == "次へ"
    runs_dir = tmp_path / "run_transition" / "produce" / "runs"
    run_json = json.loads(next(runs_dir.glob("*.json")).read_text())
    wait_steps = [h for h in run_json["history"] if (h.get("recommendation") or {}).get("action") == "wait_setup_transition"]
    assert len(wait_steps) == 5
    assert all(h["planned_tap"] is None for h in wait_steps)

    # 2. Direct `scout_scene`: live `2.サポート選択` with 3x `プラン不一致`, dimmed `次`, and preset `20/20`
    # clears `setup_next_pending` and routes to `write_slot20` before mismatch/dimmed-next checks.
    st = produce.ProduceState(
        run_id="t-step2-mismatch",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        known_plan="センス",
    )
    st.setup_next_pending = ("step1_idol", t0)
    rep_step2 = produce.scout_scene(_live_step2_mismatch_view(t0 + 2.0), st)
    assert st.setup_next_pending is None
    assert rep_step2["screen"] == "setup_wizard"
    assert rep_step2["parsed"]["step"] == "step2_support"
    assert rep_step2["parsed"]["preset"] == "20/20"
    assert rep_step2["parsed"]["plan_mismatch"] is True
    assert rep_step2["recommendation"] == {"action": "write_slot20", "step": "step2_support", "preset": "20/20"}

    # 3. Dropped-tap expiry: if `step1_idol` is still present past `SETUP_NEXT_TRANSITION_WAIT_S`,
    # `setup_next_pending` clears and `setup_next` is re-planned.
    st_drop = produce.ProduceState(
        run_id="t-step1-dropped",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        known_plan="センス",
    )
    st_drop.setup_next_pending = ("step1_idol", t0)
    rep_wait = produce.scout_scene(_frozen_step1_view(t0 + 2.0, with_next=True), st_drop)
    assert rep_wait["recommendation"]["action"] == "wait_setup_transition"
    assert rep_wait["planned_tap"] is None
    rep_retry = produce.scout_scene(
        _frozen_step1_view(t0 + produce.SETUP_NEXT_TRANSITION_WAIT_S + 0.5, with_next=True),
        st_drop,
    )
    assert st_drop.setup_next_pending is None
    assert rep_retry["recommendation"] == {"action": "setup_next", "step": "step1_idol"}
    assert rep_retry["planned_tap"] is not None
    assert rep_retry["planned_tap"]["label"] == "次へ"


def test_dismiss_setup_modal_rental_transition_waits_for_step4_confirm(tmp_path: Path):
    """Live regression (`20261219-093446-初-legend-葛城リーリヤ_Agitato_` steps 4–8):
    After `dismiss_setup_modal` taps `次へ` on `レンタル可能` over `step3_memory`, frozen
    `step3_memory` frames without a readable `次へ` must wait via `wait_setup_transition`
    until `4.最終確認` (`step4_confirm`) arrives instead of tripping `NO_PLANNED_TAP_MAX_STREAK=4`.
    Non-advancing dismissals (such as cancelling `レンタル可能` back to `step3_memory`) must NOT
    set `setup_next_pending`.
    """
    def _rental_modal_view(ts: float) -> View:
        return _view(
            _el("dialog", "レンタル可能", 0.037, 0.654, 0.928, 0.253),
            _el("button", "レンタル可能", 0.037, 0.654, 0.767, 0.049, state="dim"),
            _el("text", "メモリーレンタル回数が残っています。", 0.087, 0.73, 0.58, 0.024),
            _el("text", "レンタルメモリーを編成せず次へ進みますか？", 0.087, 0.757, 0.7, 0.025),
            _el("button", "X キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
            _el("button", "次へ", 0.518, 0.876, 0.354, 0.062, state="primary"),
            ts=ts,
        )

    def _frozen_step3_view(ts: float, *, with_next: bool = False) -> View:
        els = [
            _el("button", "3.メモリー選択", 0.0556, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("text", "20/20", 0.0315, 0.5073, 0.1667, 0.0323),
            _el("text", "メモリー編成", 0.0352, 0.7667, 0.2981, 0.0208),
            _el("button", "育成情報", 0.04, 0.825, 0.24, 0.055, state="secondary"),
            _el("button", "編成詳細", 0.72, 0.825, 0.24, 0.055, state="secondary"),
        ]
        if with_next:
            els.append(_el("button", "次へ", 0.32, 0.81, 0.36, 0.075, state="primary"))
        return _view(*els, ts=ts)

    def _step4_confirm_view(ts: float) -> View:
        return _view(
            _el("button", "4.最終確認", 0.0556, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("text", "消費AP 20", 0.38, 0.76, 0.24, 0.03),
            _el("text", "AP 100/100", 0.68, 0.02, 0.24, 0.03),
            _el("button", "プロデュース開始", 0.32, 0.81, 0.36, 0.075, state="primary"),
            ts=ts,
        )

    # 1. Advancing `dismiss_setup_modal` (`次へ` on `レンタル可能`) after `step3_memory` `setup_next`
    #    re-arms `setup_next_pending` for `step3_memory`, survives 5 frozen `step3_memory` frames
    #    (> NO_PLANNED_TAP_MAX_STREAK=4), and clears cleanly on `step4_confirm`.
    t0 = 1797672946.0
    views = [
        _frozen_step3_view(t0 - 3.0, with_next=True),
        _frozen_step3_view(t0 - 2.0, with_next=True),
        _rental_modal_view(t0),
        _frozen_step3_view(t0 + 0.90, with_next=False),
        _frozen_step3_view(t0 + 1.35, with_next=False),
        _frozen_step3_view(t0 + 1.80, with_next=False),
        _frozen_step3_view(t0 + 2.25, with_next=False),
        _frozen_step3_view(t0 + 2.70, with_next=True),
        _step4_confirm_view(t0 + 3.15),
    ]
    r = FakeProduceRun(
        views,
        args={
            "dry_run": "0",
            "difficulty": "regular",
            "idol": "葛城リーリヤ【Agitato】",
            "loadout": "keep",
            "max_steps": "9",
        },
        data_dir=tmp_path / "run_rental_transition",
    )
    out = asyncio.run(produce.produce_play(r))
    assert not out.startswith("stopped safely"), out
    assert [t[0] for t in r.taps] == ["次へ", "次へ", "プロデュース開始"]
    runs_dir = tmp_path / "run_rental_transition" / "produce" / "runs"
    run_json = json.loads(next(runs_dir.glob("*.json")).read_text())
    wait_steps = [
        h for h in run_json["history"]
        if (h.get("recommendation") or {}).get("action") == "wait_setup_transition"
    ]
    assert len(wait_steps) == 5
    assert all(h["recommendation"]["step"] == "step3_memory" for h in wait_steps)
    assert all(h["planned_tap"] is None for h in wait_steps)

    # 2. Non-advancing modal dismissals (`キャンセル`, `OK`, `閉じる`, or post-produce modals)
    #    must not trigger `setup_next_pending`.
    st = produce.ProduceState(run_id="t-modal-non-advancing", scenario="初", difficulty="legend")
    st.history.append({
        "screen": "setup_wizard",
        "recommendation": {"action": "setup_next", "step": "step3_memory"},
        "planned_tap": {"label": "次へ"},
    })
    assert produce._setup_modal_advancing_step(
        {"action": "dismiss_setup_modal", "modal": "レンタル可能"},
        {"label": "X キャンセル"},
        st,
    ) is None
    assert produce._setup_modal_advancing_step(
        {"action": "dismiss_setup_modal", "modal": "キャンセル確認"},
        {"label": "OK"},
        st,
    ) is None
    assert produce._setup_modal_advancing_step(
        {"action": "dismiss_setup_modal", "modal": "編成詳細"},
        {"label": "閉じる"},
        st,
    ) is None
    assert produce._setup_modal_advancing_step(
        {"action": "dismiss_setup_modal", "modal": "メモリー編成確認"},
        {"label": "完了する"},
        st,
    ) == "step3_memory"
    st.post_produce = True
    assert produce._setup_modal_advancing_step(
        {"action": "dismiss_setup_modal", "modal": "フォロー確認"},
        {"label": "次へ"},
        st,
    ) is None


def test_w3_forced_event_upgrade_pick_without_cancel_picks_lit_card_and_confirms():
    """Live regression (`20261219-094421-初-legend-葛城リーリヤ_Agitato_` step 197):
    Forced event Skill Card Upgrade (`強化`) has short top-left `'強化'`, two
    `'スキルカードが選択されていません'` panes when unselected, lit unupgraded + dimmed upgraded
    deck tiles, bottom `'+ 強化'` button, and NO `'キャンセル'` button. Both unselected and
    selected states must classify as `upgrade_pick` (not `unknown`), select a lit unupgraded
    card by scoring, and confirm `'+ 強化'` on the next step without tripping `ProduceGuard`."""
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="t-w3-forced-upgrade",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=3,
        stamina=35,
        max_stamina=45,
        p_points=110,
        stats={"vo": 192, "da": 216, "vi": 94},
        deck=[
            "ステップの基本+", "ステップの基本", "視線の基本", "思考の基本",
            "タイミングの基本", "ステージングの基本", "シュプレヒコール+", "存在感+",
        ],
    )

    # 1. Unselected state (exact W3 layout): 5 lit unupgraded tiles + dimmed tiles (including a
    #    dimmed tile whose label lacks `+` to ensure lit tiles are strictly preferred).
    v_unselected = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        _el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        _el("text", "スキルカードが選択されていません", 0.23, 0.18, 0.54, 0.025),
        _el("text", "スキルカードが選択されていません", 0.23, 0.41, 0.54, 0.025),
        El("tile", (0.11, 0.54, 0.17, 0.095), "ステップの基本", state="", tile_class="card"),
        El("tile", (0.31, 0.54, 0.17, 0.095), "視線の基本", state="", tile_class="card"),
        El("tile", (0.51, 0.54, 0.17, 0.095), "思考の基本", state="", tile_class="card"),
        El("tile", (0.71, 0.54, 0.17, 0.095), "タイミングの基本", state="", tile_class="card"),
        El("tile", (0.11, 0.65, 0.17, 0.095), "ステージングの基本", state="", tile_class="card"),
        El("tile", (0.31, 0.65, 0.17, 0.095), "ステップの基本", state="dim", tile_class="card"),
        El("tile", (0.51, 0.65, 0.17, 0.095), "シュプレヒコール+", state="dim", tile_class="card"),
        El("tile", (0.71, 0.65, 0.17, 0.095), "存在感+", state="dim", tile_class="card"),
        _el("button", "+ 強化", 0.32, 0.875, 0.36, 0.06, state="dim"),
    )
    info_unsel = produce.inspect_produce_screen(v_unselected, guard=guard)
    assert info_unsel.kind == "upgrade_pick"
    assert not info_unsel.danger.dangerous
    assert not info_unsel.danger.in_consult_shop

    res_unsel = produce.scout_scene(v_unselected, state=st, guard=guard, deals=4)
    assert res_unsel["screen"] == "upgrade_pick"
    assert res_unsel["parsed"]["confirm_enabled"] is False
    assert res_unsel["planned_tap"] is not None
    picked_name = res_unsel["recommendation"]["upgrade"]
    assert picked_name in {"ステップの基本", "視線の基本", "思考の基本", "タイミングの基本", "ステージングの基本"}
    # Must tap one of the lit tiles (never the dimmed row-2 tile at x=0.31, y=0.65).
    px, py = res_unsel["planned_tap"]["point"]
    assert not (abs(px - 0.395) < 0.02 and abs(py - 0.6975) < 0.02)
    dec_pick = guard.check_tap(v_unselected, res_unsel["planned_tap"]["label"], "pick forced upgrade")
    assert dec_pick["decision"] == "allow", dec_pick.get("block_reason")

    # 2. Selected state: before/after previews appear (with preview tile + customizable toggle)
    #    and `+ 強化` is enabled.
    v_selected = _view(
        _el("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), picked_name, state="", tile_class="card"),
        _el("text", picked_name, 0.27, 0.11, 0.30, 0.03),
        _el("icon", "カスタマイズ確認", 0.0537, 0.1323, 0.1944, 0.1052),
        _el("text", f"{picked_name}+", 0.27, 0.34, 0.32, 0.03),
        El("tile", (0.11, 0.54, 0.17, 0.095), "ステップの基本", state="", tile_class="card"),
        El("tile", (0.31, 0.54, 0.17, 0.095), "視線の基本", state="", tile_class="card"),
        El("tile", (0.51, 0.65, 0.17, 0.095), "シュプレヒコール+", state="dim", tile_class="card"),
        _el("button", "+ 強化", 0.32, 0.875, 0.36, 0.06, state="primary"),
    )
    info_sel = produce.inspect_produce_screen(v_selected, guard=guard)
    assert info_sel.kind == "upgrade_pick"
    assert not info_sel.danger.dangerous
    assert not info_sel.danger.in_consult_shop

    res_sel = produce.scout_scene(v_selected, state=st, guard=guard, deals=4)
    assert res_sel["screen"] == "upgrade_pick"
    assert res_sel["parsed"]["confirm_enabled"] is True
    assert res_sel["recommendation"]["action"] == "confirm_upgrade"
    assert res_sel["planned_tap"]["label"] == "+ 強化"
    assert abs(res_sel["planned_tap"]["point"][0] - 0.50) < 1e-3
    assert abs(res_sel["planned_tap"]["point"][1] - 0.905) < 1e-3
    dec_confirm = guard.check_tap(v_selected, res_sel["planned_tap"]["label"], "confirm forced upgrade")
    assert dec_confirm["decision"] == "allow", dec_confirm.get("block_reason")


def test_popup_reward_wait_reward_transition_and_no_planned_tap_streak(tmp_path: Path, monkeypatch):
    """Regression for live `20261219-191400` Week 4 steps 47-50:
    1. End-of-lesson support-card stat-up banners (`ビジュアルSPレッスン終了時、ビジュアル上昇+13`
       over `獲得アイテム` with checked tiles and no dismiss button, even with a spurious
       top-stat `日` primary button) must return `wait_reward_transition`.
    2. Intentional `settling` waits (`wait_reward_transition`) must NOT carry over into
       `NO_PLANNED_TAP_MAX_STREAK=4` and trigger an immediate 1-frame abort when followed
       by a `dismiss_popup` (`planned_tap=None`) frame before W5 `week_schedule`.
    3. Four consecutive non-waiting `dismiss_popup` (`planned_tap=None`) frames after
       `wait_reward_transition` must still stop safely at 4/4.
    """
    async def _fast_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _lesson_end_stat_banner_view(ts: float) -> View:
        return View(
            [
                El("icon", (0.6444, 0.1104, 0.113, 0.1187), "B"),
                El("button", (0.1963, 0.2458, 0.0519, 0.0292), "日", "primary"),
                El("icon", (0.237, 0.1865, 0.1222, 0.0906), "258"),
                El("icon", (0.6315, 0.1719, 0.1741, 0.1062), "789"),
                El("icon", (0.4574, 0.1844, 0.1259, 0.1115), "/3000"),
                El("button", (0.037, 0.3417, 0.6315, 0.0938), "ビジュアルSPレッスン終了 時、ビジュアル上昇+13", "secondary"),
                El("button", (0.037, 0.4448, 0.6315, 0.0927), "ビジュアルレッスン終了時、ビ ジュアル上昇+4", "secondary"),
                El("button", (0.037, 0.5469, 0.6333, 0.0938), "ビジュアルSPレッスン終了 時、ビジュアル上昇+13", "secondary"),
                El("text", (0.0778, 0.0385, 0.1537, 0.0208), "Vi.レッスン"),
                El("text", (0.3981, 0.0437, 0.213, 0.0396), "45/45"),
                El("text", (0.7833, 0.0354, 0.1241, 0.024), "審查基準"),
                El("text", (0.4574, 0.0833, 0.1556, 0.0292), "110"),
                El("text", (0.7481, 0.0771, 0.063, 0.0198), "300"),
                El("text", (0.6611, 0.1281, 0.1278, 0.0302), "+30"),
                El("text", (0.2241, 0.1531, 0.3944, 0.0979), "DD"),
                El("text", (0.4611, 0.2437, 0.1407, 0.0333), "290"),
                El("text", (0.2278, 0.2729, 0.1148, 0.025), "/3000"),
                El("text", (0.6722, 0.274, 0.1148, 0.0219), "/3000"),
                El("text", (0.1093, 0.6542, 0.2222, 0.025), "獲得アイテム"),
                El("tile", (0.3148, 0.7042, 0.1759, 0.099), "大胆不敵", tile_class="card"),
                El("tile", (0.1148, 0.7052, 0.1741, 0.0969), "ブーストエキス", tile_class="drink"),
            ],
            ts=ts,
        )

    def _card_pick_passive_toast_view(ts: float) -> View:
        return View(
            [
                El("button", (0.037, 0.3417, 0.6315, 0.0938), "メンタルスキルカード獲得 時、 ビジュアル上昇+2", "secondary"),
                El("button", (0.1093, 0.8146, 0.1389, 0.025), "あと1回", "dim"),
                El("button", (0.0759, 0.8365, 0.2093, 0.0396), "カード除去", "dim"),
                El("button", (0.3222, 0.825, 0.3556, 0.0615), "受け取る", "dim"),
                El("text", (0.0778, 0.0385, 0.1537, 0.0208), "Vi.レッスン"),
                El("text", (0.3981, 0.0437, 0.213, 0.0396), "45/45"),
                El("tile", (0.2185, 0.6406, 0.1778, 0.1), "大胆不敵", tile_class="card"),
                El("tile", (0.4111, 0.6406, 0.1778, 0.1), "楽観的", tile_class="card"),
                El("tile", (0.6037, 0.6406, 0.1778, 0.1), "ハイタッチ", tile_class="card"),
            ],
            ts=ts,
        )

    def _unactionable_dismiss_popup_view(ts: float) -> View:
        return View(
            [
                El("text", (0.0778, 0.0385, 0.1537, 0.0208), "Vi.レッスン"),
                El("text", (0.3981, 0.0437, 0.213, 0.0396), "45/45"),
                El("text", (0.1093, 0.50, 0.50, 0.03), "ターン開始時、集中+1"),
                El("text", (0.1093, 0.6542, 0.2222, 0.025), "獲得アイテム"),
                El("tile", (0.3148, 0.7042, 0.1759, 0.099), "大胆不敵", tile_class="card"),
                El("tile", (0.1148, 0.7052, 0.1741, 0.0969), "ブーストエキス", tile_class="drink"),
            ],
            ts=ts,
        )

    def _w5_schedule_view(ts: float) -> View:
        return _view(
            _el("text", "残り13週", 0.06, 0.03, 0.18, 0.025),
            _el("text", "45/45", 0.42, 0.04, 0.16, 0.03),
            _el("text", "110", 0.46, 0.08, 0.10, 0.03),
            _el("text", "258", 0.22, 0.19, 0.10, 0.03),
            _el("text", "290", 0.45, 0.19, 0.10, 0.03),
            _el("text", "789", 0.68, 0.19, 0.10, 0.03),
            _el("button", "ボーカルレッスン", 0.08, 0.68, 0.25, 0.10, state="secondary"),
            _el("button", "ビジュアルレッスン", 0.37, 0.68, 0.25, 0.10, state="secondary"),
            _el("button", "休む", 0.66, 0.68, 0.25, 0.10, state="secondary"),
            ts=ts,
        )

    # 1. Exact scene-098 end-of-lesson support-card stat-up banner returns wait_reward_transition.
    rep_banner = produce.scout_scene(_lesson_end_stat_banner_view(6000.0), guard=ProduceGuard())
    assert rep_banner["screen"] == "popup_reward"
    assert rep_banner["recommendation"]["action"] == "wait_reward_transition"
    assert rep_banner["recommendation"]["reason"] == "end-of-lesson support stat-up banner"
    assert rep_banner["planned_tap"] is None

    # Sanity check: _unactionable_dismiss_popup_view produces dismiss_popup with planned_tap=None.
    rep_dismiss = produce.scout_scene(_unactionable_dismiss_popup_view(6001.0), guard=ProduceGuard())
    assert rep_dismiss["screen"] == "popup_reward"
    assert rep_dismiss["recommendation"]["action"] == "dismiss_popup"
    assert rep_dismiss["planned_tap"] is None

    # 2. 3x wait_reward_transition + 1x dismiss_popup(planned_tap=None) + W5 week_schedule
    #    must NOT abort on step 4 and must proceed to tap W5 week_schedule.
    frames_ok = [
        _card_pick_passive_toast_view(6100.0),
        _card_pick_passive_toast_view(6101.0),
        _card_pick_passive_toast_view(6102.0),
        _unactionable_dismiss_popup_view(6103.0),
        _w5_schedule_view(6104.0),
    ]
    run_ok = FakeProduceRun(
        frames_ok,
        args={"dry_run": "0", "max_steps": "5"},
        data_dir=tmp_path / "wait_then_w5",
    )
    summary_ok = asyncio.run(produce.produce_play(run_ok))
    assert not summary_ok.startswith("stopped safely")
    assert len(run_ok.taps) == 1
    saved_ok = json.loads(next((tmp_path / "wait_then_w5" / "produce" / "runs").glob("*.json")).read_text())
    assert len(saved_ok["history"]) == 5
    assert [ev["recommendation"]["action"] for ev in saved_ok["history"][:4]] == [
        "wait_reward_transition",
        "wait_reward_transition",
        "wait_reward_transition",
        "dismiss_popup",
    ]
    assert saved_ok["history"][4]["screen"] == "week_schedule"
    assert saved_ok["history"][4]["planned_tap"] is not None

    # 3. 3x wait_reward_transition + 4x consecutive dismiss_popup(planned_tap=None)
    #    must still stop safely after 4 non-waiting frames (step 7, not step 4).
    frames_stop = [
        _card_pick_passive_toast_view(6200.0),
        _card_pick_passive_toast_view(6201.0),
        _card_pick_passive_toast_view(6202.0),
        _unactionable_dismiss_popup_view(6203.0),
        _unactionable_dismiss_popup_view(6204.0),
        _unactionable_dismiss_popup_view(6205.0),
        _unactionable_dismiss_popup_view(6206.0),
        _unactionable_dismiss_popup_view(6207.0),
    ]
    run_stop = FakeProduceRun(
        frames_stop,
        args={"dry_run": "0", "max_steps": "20"},
        data_dir=tmp_path / "wait_then_stop",
    )
    summary_stop = asyncio.run(produce.produce_play(run_stop))
    assert summary_stop == "stopped safely: screen=popup_reward had no planned tap 4 times"
    assert run_stop.taps == []
    saved_stop = json.loads(next((tmp_path / "wait_then_stop" / "produce" / "runs").glob("*.json")).read_text())
    assert saved_stop["status"] == "stopped"
    assert len(saved_stop["history"]) == 7


def test_in_produce_transition_multi_stat_rankup_animation_and_cap(tmp_path: Path, monkeypatch):
    """Regression for live run 20261219-193950 steps 59–72:
    1. A post-lesson multi-stat + rank-up animation (PERFECT -> loading/transition ->
       12 consecutive in-produce transition ticking frames -> dismissible stat-gain banner)
       must NOT abort prematurely and must dismiss the stat-gain banner cleanly.
    2. Exceeding IN_PRODUCE_TRANSITION_MAX_RETRIES still stops safely, while genuinely
       unclassified `unknown` screens remain tightly capped at UNKNOWN_STRICT_MAX_RETRIES (4).
    """
    async def _noop_nap(_r, _s: float) -> None:
        return None

    monkeypatch.setattr(produce, "nap", _noop_nap)

    def _perfect_frame(ts: float) -> View:
        return _view(
            _el("text", "PERFECT", 0.30, 0.42),
            _el("text", "32/45", 0.45, 0.05),
            ts=ts,
        )

    def _loading_frame(ts: float) -> View:
        return _view(ts=ts)

    def _stat_tick_frame(ts: float, da_val: int) -> View:
        return _view(
            _el("text", "330", 0.13, 0.54),
            _el("text", "/3000", 0.13, 0.66),
            _el("text", str(da_val), 0.44, 0.62),
            _el("text", "/3000", 0.45, 0.66),
            _el("text", "1116", 0.69, 0.62),
            _el("text", "20.0%", 0.44, 0.69),
            ts=ts,
        )

    stat_gain_banner = _view(
        _el("icon", "330", 0.128, 0.544, 0.146, 0.121),
        _el("text", "510", 0.444, 0.621, 0.159, 0.045),
        _el("text", "@1116", 0.687, 0.623, 0.257, 0.043),
        _el("text", "/3000", 0.132, 0.660, 0.113, 0.025),
        _el("text", "/3000", 0.446, 0.660, 0.124, 0.025),
        _el("text", "/3000", 0.772, 0.660, 0.115, 0.025),
        _el("text", "Vo.が72上昇した!", 0.315, 0.758, 0.385, 0.035),
        _el("text", "Da.が216上昇した!", 0.352, 0.799, 0.357, 0.028),
        _el("text", "Vi.が70上昇した!", 0.319, 0.834, 0.374, 0.028),
        ts=7020.0,
    )
    result_view = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=7021.0,
    )

    assert produce.classify_produce_screen(_stat_tick_frame(7000.0, 420)) == "unknown"
    assert produce._is_produce_hud_transition(_stat_tick_frame(7000.0, 420)) is True
    assert produce.classify_produce_screen(stat_gain_banner) == "popup_reward"

    # 1. PERFECT -> 2x loading -> 12 consecutive in-produce transition frames -> stat_gain banner -> result
    frames_ok = [
        _perfect_frame(7000.0),
        _loading_frame(7000.6),
        _loading_frame(7001.2),
        *[_stat_tick_frame(7002.0 + i * 0.8, 390 + i * 10) for i in range(12)],
        stat_gain_banner,
        result_view,
    ]
    r_ok = FakeProduceRun(
        frames_ok,
        args={"dry_run": "0", "max_steps": "30"},
        data_dir=tmp_path / "rankup_ok",
    )
    summary_ok = asyncio.run(produce.produce_play(r_ok))
    assert "produce complete: rank S, score 16,000" in summary_ok
    assert [t[0] for t in r_ok.taps] == ["Da.が216上昇した!", "完了"]
    saved_ok = json.loads(next((tmp_path / "rankup_ok" / "produce" / "runs").glob("*.json")).read_text())
    assert saved_ok["status"] == "done"
    wait_kinds = [produce._compact_recent_step(e)["wait_kind"] for e in saved_ok["history"][:15]]
    assert wait_kinds == (
        ["in-produce transition"]
        + ["loading/transition"] * 2
        + ["in-produce transition"] * 12
    )

    # 2. Exceeding IN_PRODUCE_TRANSITION_MAX_RETRIES still stops safely.
    r_cap = FakeProduceRun(
        [_stat_tick_frame(8000.0, 510)],
        args={"dry_run": "0", "max_steps": str(produce.IN_PRODUCE_TRANSITION_MAX_RETRIES + 10)},
        data_dir=tmp_path / "rankup_cap",
    )
    summary_cap = asyncio.run(produce.produce_play(r_cap))
    assert summary_cap == f"stopped safely on unknown screen after {produce.IN_PRODUCE_TRANSITION_MAX_RETRIES} step(s)"
    assert r_cap.taps == []
    saved_cap = json.loads(next((tmp_path / "rankup_cap" / "produce" / "runs").glob("*.json")).read_text())
    assert saved_cap["status"] == "stopped"
    last_cap = produce._compact_recent_step(saved_cap["history"][-1])
    assert last_cap["wait_kind"] == "in-produce transition"
    assert f"({produce.IN_PRODUCE_TRANSITION_MAX_RETRIES}/{produce.IN_PRODUCE_TRANSITION_MAX_RETRIES})" in last_cap["reason"]

    # 3. Genuinely unclassified unknown screen still stops tightly at UNKNOWN_STRICT_MAX_RETRIES (4).
    r_unknown = FakeProduceRun(
        [_view(_el("text", "謎の画面", 0.30, 0.50), ts=9000.0)],
        args={"dry_run": "0", "max_steps": "20"},
        data_dir=tmp_path / "strict_unknown",
    )
    summary_unknown = asyncio.run(produce.produce_play(r_unknown))
    assert summary_unknown == f"stopped safely on unknown screen after {produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert produce.UNKNOWN_STRICT_MAX_RETRIES == 4


def test_daily_reset_modal_over_consult_and_midrun_resume(tmp_path, monkeypatch):
    """05:00 JST `日付変更` modal over blurred `特別指導` wins classification, is guard-approved,
    bypasses `training_debit.transition_wait`, clears stale pending training state, and resumes
    through Title -> login bonus -> notice -> Home `プロデュース中` -> `プロデュース再開` -> W9 `特別指導`."""
    from gk.agent import day_reset, training_debit

    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "SETTLE_FAST_S", 0.0)

    def _daily_reset_over_consult(ts: float) -> View:
        return _view(
            _el("dialog", "日付変更", 0.037, 0.7365, 0.9278, 0.1708),
            _el("button", "-70", 0.0556, 0.025, 0.3963, 0.099, state="secondary"),
            _el("button", "好圆+", 0.3722, 0.6271, 0.2593, 0.0656, state="dim"),
            _el("button", "バラメーク油加", 0.6685, 0.6281, 0.2556, 0.0635, state="primary"),
            _el("button", "日付変更", 0.037, 0.7365, 0.7667, 0.049, state="secondary"),
            _el("button", "日付が変わりました。", 0.037, 0.7906, 0.9278, 0.1167, state="secondary"),
            _el("button", "タイトルへ", 0.3241, 0.876, 0.3537, 0.0625, state="secondary"),
            _el("text", "45/45", 0.4667, 0.0573, 0.1259, 0.0219),
            _el("text", "P", 0.413, 0.0948, 0.0259, 0.0146),
            _el("text", "138", 0.5037, 0.0813, 0.1019, 0.0354),
            _el("tile", "楽観的", 0.0574, 0.1469, 0.2056, 0.1125),
            ts=ts,
        )

    v_reset = _daily_reset_over_consult(100.0)
    guard = ProduceGuard()

    # 1. Classification, scout_scene, ProduceGuard, and training_debit.transition_wait
    info = produce.inspect_produce_screen(v_reset, guard=guard, in_consult=True)
    assert info.kind == "unknown"
    assert "日付変更" in info.cues
    assert info.modal_title == "日付変更"
    assert info.danger.dangerous is False
    assert info.danger.in_consult_shop is False

    st = produce.ProduceState(
        run_id="test-reset",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ",
        plan="sense",
        week=9,
        p_points=68,
        campaign_origin="origin-w9",
    )
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", 99.0, 138)
    st.history.append({
        "step": 5,
        "screen": "consult",
        "week": 9,
        "recommendation": {"best": {"kind": "confirm_customize", "target": "楽観的+", "cost": 70}},
        "planned_tap": {"label": "実行する", "point": [0.697, 0.908], "reason": "confirm verified training"},
        "training": {"budget": 138, "deck_size": 20},
    })
    assert training_debit.transition_wait(st, v_reset) is None

    report = produce.scout_scene(v_reset, st, guard=guard)
    assert report["screen"] == "unknown"
    assert report["recommendation"]["action"] == "return_to_title"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "タイトルへ"
    dec = guard.check_tap(v_reset, report["planned_tap"]["label"], report["planned_tap"]["reason"])
    assert dec["decision"] == "allow"

    # 2. In-run unreceipted confirm_customize rollback on reopened W9 特別指導
    st.custom_cards["楽観的+"] = {"effects": [{"kind": "add", "to": "パラメータ+6"}], "source": "master"}
    st.custom_card_slots["楽観的+"] = [4, 7]
    st.tokubetsu_customize_count = 1
    st._unreceipted_confirm_snap = {
        "week": 9,
        "name": "楽観的+",
        "p_points": 138,
        "custom_cards": {},
        "custom_card_slots": {},
        "tokubetsu_customize_count": 0,
    }
    st._reopened_from_title = True

    reopened_consult = _view(
        _el("text", "特別指導", 0.06, 0.02, 0.22, 0.03),
        _el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        _el("text", "P", 0.41, 0.09, 0.03, 0.02),
        _el("text", "138", 0.48, 0.08, 0.10, 0.03),
        _el("text", "カスタマイズ可能 あと3枚", 0.30, 0.15, 0.40, 0.03),
        _el("button", "カスタマイズ", 0.35, 0.84, 0.30, 0.06, state="dim"),
        _el("button", "終了", 0.05, 0.84, 0.22, 0.06, state="secondary"),
        ts=110.0,
    )
    assert produce._reconcile_unreceipted_training_after_reopen(tmp_path, st, reopened_consult) is True
    assert st.p_points == 138
    assert st.custom_cards == {}
    assert st.custom_card_slots == {}
    assert st.tokubetsu_customize_count == 0
    assert st.tokubetsu_pending_confirm is None
    assert st._reopened_from_title is False

    # 3. Full mid-campaign produce_play recovery: 日付変更 -> Title -> Login -> Notice -> Home プロデュース中 -> プロデュース再開 -> W9 特別指導
    title_v = _view(
        _el("text", "VER.3.7.1", 0.05, 0.02, 0.20, 0.03),
        _el("text", "BANDAI NAMCO", 0.25, 0.94, 0.50, 0.03),
        _el("text", "TAP TO START", 0.30, 0.72, 0.40, 0.04),
        ts=203.0,
    )
    login_v = _view(
        _el("text", "LOGIN BONUS", 0.25, 0.12, 0.50, 0.04),
        _el("text", "ログインボーナス", 0.30, 0.18, 0.40, 0.04),
        ts=205.0,
    )
    notice_v = _view(
        _el("dialog", "お知らせ", 0.05, 0.10, 0.90, 0.80),
        _el("text", "開催期間 12/19", 0.15, 0.25, 0.50, 0.04),
        _el("button", "閉じる", 0.35, 0.86, 0.30, 0.06, state="secondary"),
        ts=207.0,
    )
    home_resume_v = _view(
        _el("icon", "プレゼント", 0.85, 0.16, 0.12, 0.05),
        _el("icon", "ミッション", 0.85, 0.24, 0.12, 0.05),
        _el("icon", "お仕事", 0.85, 0.32, 0.12, 0.05),
        _el("text", "活動費", 0.85, 0.40, 0.12, 0.03),
        _el("text", "ホーム", 0.05, 0.93, 0.16, 0.04),
        _el("button", "プロデュース中 9週目", 0.65, 0.76, 0.30, 0.08, state="primary"),
        ts=209.0,
    )
    resume_modal_v = _view(
        _el("dialog", "プロデュース再開", 0.05, 0.30, 0.90, 0.40),
        _el("text", "中断したプロデュースを再開しますか？", 0.12, 0.45, 0.76, 0.04),
        _el("button", "再開する", 0.55, 0.62, 0.34, 0.06, state="primary"),
        _el("button", "閉じる", 0.11, 0.62, 0.34, 0.06, state="secondary"),
        ts=210.0,
    )
    result_v = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=211.0,
    )

    # Start on a valid W9 screen, then hit 日付変更 mid-loop -> recovers all the way through Title -> Home -> プロデュース再開 -> result.
    w9_popup = _view(
        _el("text", "9/18週目", 0.05, 0.03, 0.22, 0.03),
        _el("text", "Vo.が20上昇した!", 0.28, 0.78, 0.44, 0.04),
        ts=200.0,
    )
    frames = [
        w9_popup,
        _daily_reset_over_consult(201.0),
        _daily_reset_over_consult(202.0),  # fresh verify inside day_reset.recover
        title_v,
        _view(*title_v.elements, ts=204.0),
        login_v,
        _view(*login_v.elements, ts=206.0),
        notice_v,
        _view(*notice_v.elements, ts=208.0),
        home_resume_v,
        resume_modal_v,
        result_v,
    ]
    r_mid = FakeProduceRun(
        frames,
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "midrun_daily_reset",
    )
    res_mid = asyncio.run(produce.produce_play(r_mid))
    assert "produce complete: rank S, score 16,000" in res_mid
    assert [t[0] for t in r_mid.taps] == [
        "Vo.が20上昇した!",
        "タイトルへ",
        "TAP TO START",
        "ログインボーナス",
        "閉じる",
        "プロデュース中 9週目",
        "再開する",
        "完了",
    ]


def test_login_bonus_split_header_scout_and_play_recovery(tmp_path, monkeypatch):
    """Post-05:00-JST `LOGIN` + `BONUS` / `ログインボーナス` screen must NOT classify as `event_choice`;
    `scout_scene` returns a guard-approved `planned_tap` and `produce_play` dismisses it cleanly."""
    from gk.agent import day_reset

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)

    def _split_login(ts: float):
        return _view(
            _el("button", "150日ログインまで あとろ日 1,000", 0.487, 0.5406, 0.4778, 0.0917, state="secondary"),
            _el("icon", "1,500", 0.7574, 0.6823, 0.1222, 0.0917),
            _el("text", "LOGIN", 0.3222, 0.0542, 0.1889, 0.0323),
            _el("text", "BONUS", 0.4963, 0.0542, 0.187, 0.0312),
            _el("text", "ログインボーナス", 0.1204, 0.0833, 0.7537, 0.0625),
            _el("text", "5,000", 0.6889, 0.4, 0.1093, 0.025),
            _el("text", "再挑戦", 0.2352, 0.8198, 0.1333, 0.0437),
            ts=ts,
        )

    v = _split_login(300.0)
    guard = produce.ProduceGuard()
    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "unknown"
    assert info.kind != "event_choice"
    assert "ログインボーナス" in info.cues
    assert not info.danger.dangerous

    scout = produce.scout_scene(v, guard=guard)
    assert scout["screen"] == "unknown"
    assert scout["recommendation"] == {
        "action": "dismiss_login_bonus",
        "reason": "login bonus (ログインボーナス)",
    }
    assert scout["planned_tap"] is not None
    assert scout["planned_tap"]["label"] == "ログインボーナス"
    chk = guard.check_tap(v, scout["planned_tap"]["label"], scout["planned_tap"]["reason"])
    assert chk["decision"] == "allow"

    # End-to-end `produce_play` encountering the split LOGIN BONUS screen mid-run recovers
    # cleanly to Home -> プロデュース中 9週目 -> 再開する -> result.
    w9_popup = _view(
        _el("text", "9/18週目", 0.05, 0.03, 0.22, 0.03),
        _el("text", "Vo.が20上昇した!", 0.28, 0.78, 0.44, 0.04),
        ts=299.0,
    )
    home_resume_v = _view(
        _el("text", "ホーム", 0.04, 0.92, 0.14, 0.03),
        _el("text", "アイドル", 0.22, 0.92, 0.16, 0.03),
        _el("text", "コンテスト", 0.60, 0.92, 0.18, 0.03),
        _el("button", "プロデュース中 9週目", 0.252, 0.740, 0.380, 0.104, state="secondary"),
        ts=302.0,
    )
    resume_modal_v = _view(
        _el("dialog", "プロデュース再開", 0.05, 0.30, 0.90, 0.40),
        _el("text", "中断したプロデュースを再開しますか？", 0.12, 0.45, 0.76, 0.04),
        _el("button", "再開する", 0.55, 0.62, 0.34, 0.06, state="primary"),
        _el("button", "閉じる", 0.11, 0.62, 0.34, 0.06, state="secondary"),
        ts=303.0,
    )
    result_v = _view(
        _el("text", "プロデュース完了", 0.20, 0.10),
        _el("text", "最終評価 S", 0.20, 0.30),
        _el("text", "総合評価 16000", 0.20, 0.40),
        _el("button", "完了", 0.35, 0.86),
        ts=304.0,
    )
    r_login = FakeProduceRun(
        [w9_popup, _split_login(300.0), _split_login(301.0), home_resume_v, resume_modal_v, result_v],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "split_login_midrun",
    )
    res = asyncio.run(produce.produce_play(r_login))
    assert "produce complete: rank S, score 16,000" in res
    assert [t[0] for t in r_login.taps] == [
        "Vo.が20上昇した!",
        "ログインボーナス",
        "プロデュース中 9週目",
        "再開する",
        "完了",
    ]


def test_final_ranking_laurel_digit_dropped_and_merged_player_row_verified(monkeypatch):
    """Live regression from W18 Final Exam 1st-place `exam_ranking` (step 43 of
    `20261219-225218-初-legend-葛城リーリヤ_Agitato_`):

    1. When the decorative top-left `1位` laurel wreath is OCR'd as `'位'` (dropping `'1'`)
       and the player's own row (`ログ` + character name) explicitly shows `1st` — whether
       merged into a single button (`'葛城リーリヤ 1st 418,105Pt ログ'`) or split across
       separate text boxes — `final_retry._ranking` verifies rank=1 (`418,105Pt`).
    2. When remote OCR drops `次へ` on the merged-row frame, `produce._ranking_next` still
       anchors on the merged `ログ` row and recovers `次へ` via HSV + cropped OCR (never
       hardcoded coordinates, never `再挑戦`), approved by `ProduceGuard`.
    3. Contradictory or missing rank/wreath/outcome signals stay fail-closed (`None`).
    """
    import cv2
    import numpy as np
    from types import SimpleNamespace
    from gk.agent import final_retry

    ctx = {"character": "葛城リーリヤ", "outcome": "合格", "stats": [1153, 1254, 2458]}
    guard = ProduceGuard()

    # Exact merged-row scene (`stop_step43_final_ranking_scene.json`, `次へ` dropped by OCR).
    v_merged = _view(
        _el("button", "葛城リーリヤ 1st 418,105Pt ログ", 0.037, 0.2062, 0.9278, 0.1042, state="dim"),
        _el("button", "2nd 紫雲 清夏 398,572Pt", 0.037, 0.3187, 0.9278, 0.1042, state="dim"),
        _el("button", "3rd", 0.037, 0.4313, 0.2074, 0.1042, state="dim"),
        _el("button", "256,755Pt 有村 麻央", 0.2444, 0.4313, 0.7204, 0.1042, state="dim"),
        _el("button", "4th 赤羽カオリ 120,307Pt", 0.037, 0.5437, 0.9278, 0.1042, state="dim"),
        _el("button", "春野 しおり", 0.037, 0.7688, 0.9278, 0.0646, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2593, 0.0469, state="secondary"),
        _el("text", "位", 0.1741, 0.126, 0.0444, 0.0208),
        _el("text", "5th", 0.0389, 0.676, 0.1519, 0.0646),
        _el("text", "篠澤広", 0.2963, 0.6729, 0.137, 0.0333),
        _el("text", "115,807Pt", 0.2981, 0.7146, 0.1981, 0.025),
        _el("text", "本日あと1回無料", 0.0296, 0.8396, 0.2296, 0.024),
        ts=100.0,
    )
    obs_merged = final_retry._ranking(v_merged, ctx)
    assert obs_merged is not None
    assert obs_merged["rank"] == 1
    assert obs_merged["score"] == 418105
    assert obs_merged["rivals"] == [398572, 256755, 120307, 115807]

    # `_ranking_next` recovers the orange `次へ` pill below the merged `ログ` row.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    cv2.rectangle(frame, (175, 821), (366, 881), (66, 109, 255), -1)

    async def _fake_frame():
        return frame

    async def _fake_ocr(r, img, boxes):
        return {"next": [{"text": "次へ"}]}

    monkeypatch.setattr(produce.road, "ocr_regions", _fake_ocr)
    recovered = asyncio.run(produce._ranking_next(SimpleNamespace(frame=_fake_frame), v_merged))
    assert recovered is not None
    assert recovered.text == "次へ" and recovered.state == "primary"
    assert guard.check_tap(v_merged, recovered, "advance exam ranking")["decision"] == "allow"

    # Exact split-row scene (live `/api/scene` with separate `1st` / name / Pt / `ログ` + `次へ`).
    v_split = _view(
        _el("text", "1st", 0.0444, 0.2292, 0.1463, 0.0635),
        _el("text", "葛城リーリヤ", 0.2963, 0.224, 0.2463, 0.0312),
        _el("text", "418,105Pt", 0.2981, 0.2635, 0.1963, 0.025),
        _el("text", "ログ", 0.8426, 0.2458, 0.0741, 0.026),
        _el("text", "紫雲 清夏", 0.2944, 0.3354, 0.1722, 0.0333),
        _el("text", "398,572Pt", 0.2944, 0.374, 0.2, 0.0281),
        _el("button", "3rd", 0.037, 0.4313, 0.2074, 0.1042, state="dim"),
        _el("button", "有村 麻央 256,755Pt", 0.2444, 0.4313, 0.7204, 0.1042, state="dim"),
        _el("button", "4th 赤羽カオリ 120,307Pt", 0.037, 0.5437, 0.9278, 0.1042, state="dim"),
        _el("button", "春野 しおり", 0.037, 0.7688, 0.9278, 0.0646, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2593, 0.0469, state="secondary"),
        _el("button", "次へ", 0.3241, 0.8552, 0.3537, 0.0625, state="primary"),
        _el("text", "位", 0.1741, 0.126, 0.0463, 0.0208),
        _el("text", "5th", 0.0389, 0.676, 0.1519, 0.0646),
        _el("text", "篠澤広", 0.2963, 0.6729, 0.137, 0.0333),
        _el("text", "115,807Pt", 0.2981, 0.7146, 0.1981, 0.025),
        _el("text", "本日あと1回無料", 0.0296, 0.8396, 0.2296, 0.024),
        ts=101.0,
    )
    obs_split = final_retry._ranking(v_split, ctx)
    assert obs_split == obs_merged
    rep = produce.scout_scene(v_split, guard=guard)
    assert rep["screen"] == "exam_ranking"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "次へ"
    next_btn = next(e for e in v_split.all("button") if e.text == "次へ")
    assert guard.check_tap(v_split, next_btn, rep["planned_tap"]["reason"])["decision"] == "allow"

    # Negative / fail-closed checks:
    # (a) Contradictory top-left laurel badge (`2位` vs 1st place player row) -> refused.
    v_bad_badge = _view(*[_el("text", "2位", *e.box) if e.text == "位" else e for e in v_merged.elements], ts=102.0)
    assert final_retry._ranking(v_bad_badge, ctx) is None

    # (b) Contradictory player-row ordinal (`2nd` on highest-scoring 418,105Pt row) -> refused.
    v_bad_ord = _view(
        *[_el("button", "葛城リーリヤ 2nd 418,105Pt ログ", *e.box, state="dim") if "ログ" in e.text else e
          for e in v_merged.elements],
        ts=103.0,
    )
    assert final_retry._ranking(v_bad_ord, ctx) is None

    # (c) Missing player-row ordinal (`葛城リーリヤ 418,105Pt ログ` without `1st`) -> refused.
    v_no_ord = _view(
        *[_el("button", "葛城リーリヤ 418,105Pt ログ", *e.box, state="dim") if "ログ" in e.text else e
          for e in v_merged.elements],
        ts=104.0,
    )
    assert final_retry._ranking(v_no_ord, ctx) is None

    # (d) Missing both `"合格"` and top-left `"位"` laurel badge:
    #     - Complete 5-row monotonically descending table (`1st`..`5th`) is verified.
    #     - Incomplete table (e.g. dropped rival ordinal without badge) stays refused.
    v_no_badge = _view(*[e for e in v_merged.elements if e.text != "位"], ts=105.0)
    assert final_retry._ranking(v_no_badge, ctx) == obs_merged
    v_no_badge_missing_ord = _view(*[e for e in v_no_badge.elements if e.text != "5th"], ts=105.5)
    assert final_retry._ranking(v_no_badge_missing_ord, ctx) is None

    # (e) Ambiguous duplicate `ログ` rows -> refused.
    v_dup_log = _view(*v_merged.elements, _el("text", "ログ", 0.84, 0.35, 0.07, 0.026), ts=106.0)
    assert final_retry._ranking(v_dup_log, ctx) is None

    # (f) Outcome mismatch (`不合格` expected vs passing 1st-place screen) -> refused.
    assert final_retry._ranking(v_merged, dict(ctx, outcome="不合格")) is None


def test_final_ranking_dropped_wreath_and_nd_ordinal_seq1649(monkeypatch):
    """Live regression from Run #2 W18 Final Exam 3rd-place `exam_ranking` (`seq=1649` of
    `20261222-012549-初-legend-葛城リーリヤ_白線_`):

    1. OCR dropped both the glowing top-left `3位` laurel wreath (no `'位'` element) and
       the `'2'` in `2nd` (read as `'nd'` between `1st` and `3rd`). `final_retry._ranking`
       verifies rank=3 (`143,261Pt`) and rivals `[388630, 258947, 137401, 122890]` without
       needing `passing_trace`, while failing closed if rival scores/ordinals are missing
       or non-monotonic.
    2. `scout_scene` classifies `seq=1649` as `exam_ranking`; `produce._ranking_next`
       recovers the orange `次へ` button when OCR drops it (so `keep_final` can advance),
       and `ProduceGuard` allows tapping the recovered `次へ` button.
    """
    import cv2
    import numpy as np
    from types import SimpleNamespace
    from gk.agent import final_retry

    ctx = {"character": "葛城リーリヤ", "outcome": "合格", "stats": [817, 1562, 1962]}
    guard = ProduceGuard()

    # Exact `seq=1649` scene from `20261222-012549-初-legend-葛城リーリヤ_白線_/events.jsonl`.
    v_seq1649 = _view(
        _el("button", "3rd 葛城リーリヤ 143,261pt", 0.037, 0.4302, 0.6333, 0.1042, state="dim"),
        _el("button", "ログ", 0.6704, 0.4302, 0.2926, 0.1042, state="dim"),
        _el("button", "4th 篠澤広 137,401pt", 0.037, 0.5427, 0.9259, 0.1042, state="dim"),
        _el("button", "5th", 0.037, 0.6552, 0.2056, 0.1042, state="dim"),
        _el("button", "122,890Pt 春野 しおり", 0.2426, 0.6552, 0.7204, 0.1042, state="dim"),
        _el("button", "赤羽カオリ", 0.037, 0.7677, 0.9259, 0.0656, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2556, 0.0437, state="secondary"),
        _el("text", "1st", 0.037, 0.2281, 0.1556, 0.0656),
        _el("text", "紫雲 清夏", 0.2926, 0.2219, 0.1741, 0.0344),
        _el("text", "388,630Pt", 0.2944, 0.2615, 0.1981, 0.0271),
        _el("text", "有村麻央", 0.2963, 0.3375, 0.1704, 0.0292),
        _el("text", "nd", 0.1056, 0.3677, 0.0759, 0.024),
        _el("text", "258,947Pt", 0.2963, 0.376, 0.1963, 0.025),
        _el("text", "本日あと1回無料", 0.0296, 0.8385, 0.2259, 0.024),
        ts=1797903285.7425346,
    )

    obs = final_retry._ranking(v_seq1649, ctx)
    assert obs is not None
    assert obs["rank"] == 3
    assert obs["score"] == 143261
    assert obs["rivals"] == [388630, 258947, 137401, 122890]
    assert final_retry._payment(v_seq1649) == {"currency": "free", "amount": 0, "display": final_retry.FREE}
    retry_btn = final_retry._control(v_seq1649, False)
    assert retry_btn is not None and retry_btn.text == "再挑戦"

    # `scout_scene` classifies cleanly, and `_ranking_next` recovers the orange `次へ` pill.
    rep = produce.scout_scene(v_seq1649, guard=guard)
    assert rep["screen"] == "exam_ranking"
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    cv2.rectangle(frame, (174, 820), (366, 880), (66, 109, 255), -1)

    async def _fake_frame():
        return frame

    async def _fake_ocr(r, img, boxes):
        return {"next": [{"text": "次へ"}]}

    monkeypatch.setattr(produce.road, "ocr_regions", _fake_ocr)
    recovered = asyncio.run(produce._ranking_next(SimpleNamespace(frame=_fake_frame), v_seq1649))
    assert recovered is not None
    assert recovered.text == "次へ" and recovered.state == "primary"
    assert guard.check_tap(v_seq1649, recovered, "keep final exam ranking")["decision"] == "allow"

    # Fail-closed checks without wreath:
    # (a) Dropping `'nd'` completely leaves row 2 uncorroborated -> refused.
    v_missing_nd = _view(*[e for e in v_seq1649.elements if e.text != "nd"], ts=200.0)
    assert final_retry._ranking(v_missing_nd, ctx) is None

    # (b) Non-monotonic rival scores (`258,947Pt` -> `458,947Pt` above `1st` 388,630Pt) -> refused.
    v_non_mono = _view(
        *[_el("text", "458,947Pt", *e.box) if e.text == "258,947Pt" else e for e in v_seq1649.elements],
        ts=201.0,
    )
    assert final_retry._ranking(v_non_mono, ctx) is None

    # (c) Wrong suffix on row 2 (`th` instead of `nd`) -> refused.
    v_bad_suffix = _view(
        *[_el("text", "th", *e.box) if e.text == "nd" else e for e in v_seq1649.elements],
        ts=202.0,
    )
    assert final_retry._ranking(v_bad_suffix, ctx) is None

    # (d) Contradictory top-left laurel badge (`2位` vs 3rd place) -> refused.
    v_bad_wreath = _view(*v_seq1649.elements, _el("text", "2位", 0.14, 0.11, 0.08, 0.04), ts=203.0)
    assert final_retry._ranking(v_bad_wreath, ctx) is None

    # (e) Missing 5th row score (only 4 rows visible) -> refused.
    v_four_rows = _view(
        *[e for e in v_seq1649.elements if "122,890Pt" not in e.text and e.text != "5th"],
        ts=204.0,
    )
    assert final_retry._ranking(v_four_rows, ctx) is None


def test_final_ranking_dropped_2nd_digit_player_row_step74():
    """Live regression from Run #4 W18 Final Exam 2nd-place `exam_ranking` (`seq=1891` and
    `seq=1894` of `20261222-234458-初-legend-葛城リーリヤ_白線_`, step 74):

    PP-OCR dropped the top-left `2位` laurel wreath and read the highlighted 2nd-place
    player row as `'葛城リーリヤ nd 267,673 Pt ログ'` (`seq=1891`) or
    `'葛城リーリヤ Znd 267,673 Pt ログ'` (`seq=1894`) directly between exact `1st`
    (`386,351Pt`) and exact `3rd` (`258,746Pt`). `final_retry._ranking` must verify
    `rank=2, score=267673` both with and without `passing_trace`, while failing closed
    if the suffix is dropped, scores are not strictly ordered, or neighbor ordinals/wreaths
    disagree.
    """
    from gk.agent import final_retry

    ctx = {"character": "葛城リーリヤ", "outcome": "合格", "stats": [891, 1517, 2277]}
    trace = {"result": "合格", "rank": 2, "score": 267673, "rivals": [386351, 258746, 136225, 129624]}
    ctx_trace = dict(ctx, passing_trace=trace)

    # Exact `seq=1891` (`nd`) and `seq=1894` (`Znd`) scenes from step 74.
    v_seq1891 = _view(
        _el("button", "1st", 0.037, 0.2052, 0.2056, 0.1104, state="dim"),
        _el("button", "紫雲 清夏 386,351Pt", 0.2426, 0.2052, 0.7204, 0.1104, state="dim"),
        _el("button", "葛城リーリヤ nd 267,673 Pt ログ", 0.037, 0.3177, 0.9259, 0.1042, state="dim"),
        _el("button", "3rd", 0.037, 0.4302, 0.2074, 0.1042, state="dim"),
        _el("button", "258,746Pt 有村 麻央", 0.2444, 0.4302, 0.7185, 0.1042, state="dim"),
        _el("button", "4th 篠澤広 136,225 Pt", 0.037, 0.5427, 0.9259, 0.1042, state="dim"),
        _el("button", "5th", 0.037, 0.6552, 0.2037, 0.1042, state="dim"),
        _el("button", "赤羽カオリ 129,624Pt", 0.2407, 0.6552, 0.7222, 0.1042, state="dim"),
        _el("button", "春野 しおり", 0.037, 0.7677, 0.9259, 0.0656, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2556, 0.0437, state="secondary"),
        _el("button", "次", 0.3259, 0.8562, 0.3519, 0.0583, state="primary"),
        _el("text", "本日あと1回無料", 0.0296, 0.8385, 0.2278, 0.024),
        ts=1797983635.0,
    )
    v_seq1894 = _view(
        _el("button", "1st 紫雲 清夏 386,351Pt", 0.037, 0.2052, 0.9259, 0.1104, state="dim"),
        _el("button", "葛城リーリヤ Znd 267,673 Pt ログ", 0.037, 0.3177, 0.9259, 0.1042, state="dim"),
        _el("button", "3rd", 0.037, 0.4302, 0.2074, 0.1042, state="dim"),
        _el("button", "有村麻央 258,746Pt", 0.2444, 0.4302, 0.7185, 0.1042, state="dim"),
        _el("button", "4th 篠澤広 136,225 Pt", 0.037, 0.5427, 0.9259, 0.1042, state="dim"),
        _el("button", "5th", 0.037, 0.6552, 0.2037, 0.1042, state="dim"),
        _el("button", "赤羽カオリ 129,624Pt", 0.2407, 0.6552, 0.7222, 0.1042, state="dim"),
        _el("button", "春野 しおり", 0.037, 0.7677, 0.9259, 0.0656, state="dim"),
        _el("button", "再挑戦", 0.0278, 0.8625, 0.2556, 0.0437, state="secondary"),
        _el("text", "本日あと1回無料", 0.0296, 0.8385, 0.2278, 0.024),
        ts=1797983636.2,
    )

    for view in (v_seq1891, v_seq1894):
        for context in (ctx, ctx_trace):
            obs = final_retry._ranking(view, context)
            assert obs is not None
            assert obs["rank"] == 2
            assert obs["score"] == 267673
            assert obs["rivals"] == [386351, 258746, 136225, 129624]
        assert final_retry._payment(view) == {"currency": "free", "amount": 0, "display": final_retry.FREE}
        assert final_retry._control(view, False).text == "再挑戦"

    # Matching top-left laurel badge (`2位` or dropped-digit `位`) still verifies.
    for badge in ("2位", "位"):
        v_badge = _view(*v_seq1891.elements, _el("text", badge, 0.14, 0.11, 0.08, 0.04), ts=300.0)
        assert final_retry._ranking(v_badge, ctx)["rank"] == 2

    # Fail-closed checks:
    # (a) Dropping `nd` completely from player row -> refused (both without and with passing_trace).
    v_no_suffix = _view(
        *[_el("button", "葛城リーリヤ 267,673 Pt ログ", *e.box, state=e.state)
          if "267,673" in e.text else e for e in v_seq1891.elements],
        ts=301.0,
    )
    assert final_retry._ranking(v_no_suffix, ctx) is None
    assert final_retry._ranking(v_no_suffix, ctx_trace) is None

    # (b) Wrong suffix (`th` instead of `nd`) on player row -> refused.
    v_bad_suffix = _view(
        *[_el("button", "葛城リーリヤ th 267,673 Pt ログ", *e.box, state=e.state)
          if "267,673" in e.text else e for e in v_seq1891.elements],
        ts=302.0,
    )
    assert final_retry._ranking(v_bad_suffix, ctx) is None

    # (c) Non-strict score tie with 3rd (`258,746 Pt`) when player row uses suffix -> refused.
    v_tied = _view(
        *[_el("button", "葛城リーリヤ nd 258,746 Pt ログ", *e.box, state=e.state)
          if "267,673" in e.text else e for e in v_seq1891.elements],
        ts=303.0,
    )
    assert final_retry._ranking(v_tied, ctx) is None

    # (d) Missing neighbor exact ordinal (`3rd` dropped) -> refused.
    v_no_3rd = _view(*[e for e in v_seq1891.elements if e.text != "3rd"], ts=304.0)
    assert final_retry._ranking(v_no_3rd, ctx) is None

    # (e) Contradictory top-left laurel badge (`3位` vs 2nd place) -> refused.
    v_bad_wreath = _view(*v_seq1891.elements, _el("text", "3位", 0.14, 0.11, 0.08, 0.04), ts=305.0)
    assert final_retry._ranking(v_bad_wreath, ctx) is None


def test_victory_live_mv_tap_to_start_post_produce():
    """Post-Final landscape Victory Live MV pre-start screen taps OCR-anchored TAP TO START."""
    v = _view(
        _el("button", "AUTO 才ート", 0.4646, 0.7, 0.2094, 0.1056, state="dim"),
        _el("text", "Agitato", 0.3792, 0.2333, 0.1073, 0.0741),
        _el("text", "葛城リーリヤ", 0.3823, 0.3167, 0.1396, 0.0593),
        _el("text", "作詞：Ryo'LEFTY'Miyata", 0.3833, 0.3963, 0.1885, 0.0426),
        _el("text", "作曲：Ryo'LEFTY'Miyata", 0.3823, 0.4278, 0.1917, 0.0463),
        _el("text", "編曲：Ryo'LEFTY'Miyata", 0.3823, 0.4611, 0.1917, 0.0463),
        _el("text", "初期カメラ：", 0.3219, 0.7259, 0.1323, 0.05),
        _el("text", "カメラ設定はライブ撮影中でも切り替えられます", 0.3146, 0.8204, 0.3771, 0.037),
        _el("text", "TAP TO START", 0.4281, 0.8889, 0.1448, 0.0426),
        ts=200.0,
    )
    tap_el = next(e for e in v.elements if e.text == "TAP TO START")

    for post_produce in (False, True):
        st = produce.ProduceState(run_id="victory-live-mv", week=18, total_weeks=18, post_produce=post_produce)
        info = produce.inspect_produce_screen(v, post_produce=post_produce)
        assert info.kind == "popup_reward"
        assert "TAP TO START" in info.cues
        assert "victory_live_start" in info.cues

        guard = produce.ProduceGuard()
        rep = produce.scout_scene(v, state=st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"]["action"] == "start_victory_live"
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "TAP TO START"
        assert rep["planned_tap"]["point"] == list(tap_el.centre)
        verdict = guard.check_tap(v, tap_el, rep["planned_tap"]["reason"])
        assert verdict["decision"] == "allow"

    # Pulsing frame where `TAP TO START` momentarily disappears waits instead of tapping `AUTO 才ート`.
    v_pulse = _view(*[e for e in v.elements if e.text != "TAP TO START"], ts=201.0)
    st_pulse = produce.ProduceState(run_id="victory-live-mv-pulse", week=18, total_weeks=18, post_produce=True)
    rep_pulse = produce.scout_scene(v_pulse, state=st_pulse, guard=produce.ProduceGuard())
    assert rep_pulse["screen"] == "popup_reward"
    assert rep_pulse["recommendation"]["action"] == "wait_reward_transition"
    assert rep_pulse["planned_tap"] is None

    # Hard Danger still overrides Victory Live MV pre-start.
    v_danger = _view(
        *v.elements,
        _el("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, state="primary"),
        ts=202.0,
    )
    rep_danger = produce.scout_scene(v_danger, state=st_pulse, guard=produce.ProduceGuard())
    assert rep_danger["screen"] == "danger"
    assert rep_danger["planned_tap"] is None


def test_popup_reward_memory_effect_distinct_cards_no_loop_but_same_card_stops(tmp_path: Path, monkeypatch):
    """Live regression (`20261220-100854` W1 steps 20–26): 4 consecutive distinct
    `メモリー効果` popups must NOT trip the 1-step repeat-loop guard, while 4 repeated
    identical `メモリー効果` popups for the same card (or empty card) MUST still stop."""

    def _mem_view(card: str, ts: float) -> View:
        return _view(
            _el("button", "メモリー効果", 0.4222, 0.3312, 0.3185, 0.0375, state="primary"),
            _el("button", card, 0.1056, 0.6604, 0.7907, 0.0448, state="primary"),
            El("tile", (0.3481, 0.424, 0.3074, 0.1927), card, tile_class="card"),
            ts=ts,
        )

    # 1. 4 distinct W1 `メモリー効果` cards advance cleanly without tripping 1-step loop detection.
    distinct_cards = ["手拍子+", "ゆるふわおしゃべり", "みんな大好き+", "オトメゴコロ+"]
    distinct_views = [_mem_view(card, ts=100.0 + i) for i, card in enumerate(distinct_cards)]
    r_distinct = FakeProduceRun(
        distinct_views,
        args={"dry_run": "0", "max_steps": "4"},
        data_dir=tmp_path / "distinct_memory_effects",
    )
    summary_distinct = asyncio.run(produce.produce_play(r_distinct))
    assert "repeated screen loop" not in summary_distinct
    assert [label for label, _, _ in r_distinct.taps] == ["メモリー効果"] * 4

    # 2. 4 repeated identical `メモリー効果` popups (same card or empty card) still trip 1-step loop.
    for tag, card in (("same_card", "手拍子+"), ("empty_card", "")):
        stuck_views = [_mem_view("手拍子+", ts=200.0 + i) for i in range(4)]

        async def _fake_scout_live_scene(r, v, state, deals, guard, *, _card=card):
            rec = {"action": "dismiss_popup", "cues": ["メモリー効果"]}
            parsed = {}
            if _card:
                rec["memory_card"] = _card
                parsed["acquired_card"] = _card
            return {
                "screen": "popup_reward",
                "screen_info": {"cues": ["メモリー効果"], "danger": {"dangerous": False, "categories": [], "matches": [], "in_consult_shop": False}},
                "parsed": parsed,
                "recommendation": rec,
                "planned_tap": {"label": "メモリー効果", "point": [0.58145, 0.34995], "reason": "advance verified memory effect"},
            }

        monkeypatch.setattr(produce, "_scout_live_scene", _fake_scout_live_scene)
        r_stuck = FakeProduceRun(
            stuck_views,
            args={"dry_run": "0", "max_steps": "4"},
            data_dir=tmp_path / f"stuck_{tag}",
        )
        summary_stuck = asyncio.run(produce.produce_play(r_stuck))
        assert "stopped safely on repeated screen loop" in summary_stuck
        assert len(r_stuck.taps) == 3


def test_popup_reward_memory_effect_resume_after_aborted_plan_does_not_wait_reward():
    """Live regression (`20261220-100854` step 26 -> `20261220-102034` steps 1–10):
    an aborted `planned_tap` event with `reason` (stopped before `guarded_tap`)
    must not count as a sent reward input in `_last_reward_input`, so resuming
    onto the untapped `メモリー効果` popup returns `dismiss_popup` with a
    guard-approved `planned_tap` and does not double-add the card to `st.deck`."""
    st = produce.ProduceState(
        run_id="resume-mem-effect",
        scenario="初",
        difficulty="legend",
        week=1,
        deck=["手拍子+", "ゆるふわおしゃべり", "みんな大好き+", "オトメゴコロ+"],
    )
    st.prior_history = [
        {
            "ts": 100.0,
            "step": 24,
            "screen": "popup_reward",
            "week": 1,
            "dry_run": False,
            "recommendation": {"action": "dismiss_popup", "cues": ["メモリー効果"], "memory_card": "みんな大好き+"},
            "planned_tap": {"label": "メモリー効果", "point": [0.58145, 0.34995], "reason": "advance verified memory effect"},
        },
        {
            "ts": 101.0,
            "step": 25,
            "screen": "unknown",
            "week": 1,
            "dry_run": False,
            "recommendation": None,
            "planned_tap": None,
        },
        {
            "ts": 102.0,
            "step": 26,
            "screen": "popup_reward",
            "week": 1,
            "dry_run": False,
            "recommendation": {"action": "dismiss_popup", "cues": ["メモリー効果"], "memory_card": "オトメゴコロ+"},
            "planned_tap": {"label": "メモリー効果", "point": [0.58145, 0.34995], "reason": "advance verified memory effect"},
            "reason": "Repeated plan for 「メモリー効果」",
        },
    ]
    v = _view(
        _el("button", "メモリー効果", 0.4222, 0.3312, 0.3185, 0.0375, state="primary"),
        _el("button", "オトメゴコロ+", 0.1056, 0.6594, 0.7889, 0.0448, state="primary"),
        _el("text", "オトメゴコロ+", 0.3907, 0.6208, 0.2204, 0.0208),
        El("tile", (0.3463, 0.4229, 0.3093, 0.1948), "オトメゴコロ", tile_class="card"),
        ts=200.0,
    )
    guard = produce.ProduceGuard()

    class _DummyRun:
        pass

    assert produce._last_reward_input(st)["step"] == 24
    rep = asyncio.run(produce._scout_live_scene(_DummyRun(), v, st, 1, guard))
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["memory_card"] == "オトメゴコロ+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "メモリー効果"
    assert st.deck.count("オトメゴコロ+") == 1
    el = produce._el_for_planned_tap(v, rep["planned_tap"])
    guard.check_tap(v, el, rep["planned_tap"]["reason"])


def test_card_pick_support_toast_waits_for_reward_transition():
    """Live regression (scene-082): transient support passive trigger toast must settle, not burn no-tap streak."""
    st = produce.ProduceState(
        run_id="r-support-toast",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        specialty="好印象",
        week=1,
        stamina=40,
        max_stamina=45,
        p_points=80,
        stats={"vo": 210, "da": 192, "vi": 311},
        deck=["笑顔の基本", "ゆるふわおしゃべり", "オトメゴコロ+"],
    )
    scene_082 = _view(
        _el("button", "中間まで 週", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "C", 0.687, 0.1865, 0.0722, 0.0417, state="secondary"),
        _el("icon", "210", 0.237, 0.1865, 0.1241, 0.0906),
        _el("icon", "192", 0.413, 0.1688, 0.1704, 0.1083),
        _el("icon", "311", 0.6556, 0.1719, 0.1407, 0.1042),
        _el(
            "button",
            "名前に「基本」を含むスキル カードチェンジ時、ビジュアル 上昇+39(プロデュース中3回)",
            0.037,
            0.3417,
            0.6315,
            0.0938,
            state="secondary",
        ),
        _el("text", "40/45", 0.4537, 0.051, 0.1426, 0.0271),
        _el("text", "80", 0.5407, 0.0854, 0.0667, 0.025),
        El("tile", (0.0426, 0.9115, 0.0907, 0.051), "ブーストエキス", tile_class="drink"),
    )
    rep = produce.scout_scene(scene_082, st)
    assert rep["screen"] == "card_pick"
    assert rep["planned_tap"] is None
    assert rep["recommendation"] == {
        "action": "wait_reward_transition",
        "reason": "support passive trigger toast",
    }

    # Fullwidth parentheses variant + deck-removal/upgrade picker helpers with zero tiles.
    fullwidth_toast = _view(
        _el("button", "中間まで 週", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el(
            "text",
            "名前に「基本」を含むスキルカードチェンジ時、ビジュアル上昇+39（プロデュース中3回）",
            0.037,
            0.3417,
            0.6315,
            0.0938,
        ),
        _el("text", "40/45", 0.4537, 0.051, 0.1426, 0.0271),
    )
    assert produce._is_support_passive_toast(fullwidth_toast)
    for mode in ("change", "delete"):
        res = {"parsed": {}, "recommendation": None, "planned_tap": None}
        produce._plan_deck_removal_pick(fullwidth_toast, st, res, mode=mode, deals=1)
        assert res["planned_tap"] is None
        assert res["recommendation"] == {
            "action": "wait_reward_transition",
            "reason": "support passive trigger toast",
        }

    upgrade_toast = _view(
        _el("button", "中間まで 週", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "スキルカード強化", 0.30, 0.28, 0.40, 0.04),
        _el("text", "スキルカード強化時、ビジュアル上昇+10", 0.037, 0.3417, 0.6315, 0.0938),
        _el("text", "40/45", 0.4537, 0.051, 0.1426, 0.0271),
    )
    rep_up = produce.scout_scene(upgrade_toast, st)
    assert rep_up["screen"] == "upgrade_pick"
    assert rep_up["planned_tap"] is None
    assert rep_up["recommendation"] == {
        "action": "wait_reward_transition",
        "reason": "support passive trigger toast",
    }


def test_resume_campaign_allows_fresh_turn1_lesson_entry_and_hands_off(tmp_path: Path, monkeypatch):
    """Live regression (`20261220-123525-初-legend-葛城リーリヤ_白線_`):
    When a campaign stopped on `unknown` after confirming a W12 lesson (or exam) before
    `handoff_battle`, `resume_campaign` accepts fresh Turn 1 `lesson_or_exam` and immediately
    proceeds into `_run_battle_handoff`, while mid-battle / already-handed-off / unconfirmed
    entries still fail closed.
    """
    v_turn1_lesson = _view(
        _el("button", "残りターン数 8", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
        _el("button", "383", 0.7537, 0.0229, 0.2185, 0.0521, state="primary"),
        _el("button", "155", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
        _el("button", "SKIP", 0.8704, 0.5813, 0.1037, 0.0583, state="secondary"),
        _el("text", "CLEARまで", 0.4222, 0.0729, 0.1574, 0.0208),
        _el("tile", "キセキの魔法", 0.0648, 0.6896, 0.2667, 0.1698),
        _el("tile", "幸せのおまじない", 0.3648, 0.6896, 0.2685, 0.1688),
        _el("tile", "幸せのおまじない", 0.6667, 0.6896, 0.2685, 0.1688),
        ts=1000.0,
    )
    w12_entry_history = [
        {
            "ts": 900.0,
            "week": 12,
            "screen": "week_schedule",
            "recommendation": {
                "kind": "lesson",
                "stat": "da",
                "action": {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン"},
            },
            "planned_tap": {"label": "Da.レッスン", "point": [0.499, 0.8443]},
        },
        {
            "ts": 904.0,
            "week": 12,
            "screen": "week_schedule",
            "recommendation": {"kind": "confirm_selected", "reason": "locate tile above SELECT"},
            "planned_tap": {"label": "SELECT", "point": [0.5, 0.7677]},
        },
        {"ts": 908.0, "week": 12, "screen": "unknown", "wait_kind": "unknown screen"},
    ]

    # 1. Positive: W12 fresh Turn 1 lesson (even with stale W10 midterm in last_battle_spec) hands off.
    d_ok = tmp_path / "resume_w12_lesson_ok"
    parent_ok = produce.ProduceState(
        run_id="20261220-123525-w12-entry",
        campaign_origin="20261220-123525-w12-entry",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        specialty="好印象",
        family="review",
        dry_run=False,
        status="stopped",
        week=12,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=110,
        stats={"vo": 449, "da": 383, "vi": 1230},
        drinks=["厳選初星ブレンド"],
        last_battle_spec={"kind": "midterm", "week": 10, "turns": 10},
        history=w12_entry_history,
    )
    produce.save_run(d_ok, parent_ok)
    captured: list[dict[str, object]] = []

    async def fake_handoff(r, st, **kwargs):
        captured.append({
            "week": st.week,
            "resume_lesson": dict(st.resume_lesson or {}),
            "drinks": list(st.drinks),
        })
        return "battle_ok"

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_handoff)
    r_ok = FakeProduceRun(
        [v_turn1_lesson],
        args={"dry_run": "0", "idol": parent_ok.idol, "resume_campaign": parent_ok.run_id, "max_steps": "1"},
        data_dir=d_ok,
    )
    out_ok = asyncio.run(produce.produce_play(r_ok))
    assert not out_ok.startswith("stopped safely"), out_ok
    assert len(captured) == 1
    assert captured[0]["week"] == 12
    assert captured[0]["drinks"] == ["厳選初星ブレンド"]
    assert captured[0]["resume_lesson"]["pre_lesson"] is True
    assert captured[0]["resume_lesson"]["stat"] == "da"
    assert captured[0]["resume_lesson"]["sp"] is False

    # 2. Negative: mid-battle (turns_left=4 != W12 8 turns) still fails closed.
    v_mid_battle = _view(
        _el("button", "残りターン数 4", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
        _el("button", "105", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
        _el("button", "SKIP", 0.8704, 0.5813, 0.1037, 0.0583, state="secondary"),
        _el("text", "CLEARまで", 0.4222, 0.0729, 0.1574, 0.0208),
        _el("tile", "キセキの魔法", 0.0648, 0.6896, 0.2667, 0.1698),
        ts=1001.0,
    )
    d_mid = tmp_path / "resume_w12_mid_battle"
    produce.save_run(d_mid, parent_ok)
    r_mid = FakeProduceRun(
        [v_mid_battle],
        args={"dry_run": "0", "idol": parent_ok.idol, "resume_campaign": parent_ok.run_id, "max_steps": "1"},
        data_dir=d_mid,
    )
    out_mid = asyncio.run(produce.produce_play(r_mid))
    assert out_mid == "stopped safely: expected an in-Produce map or reward"

    # 3. Negative: prior segment already handed off to `lesson_or_exam` fails closed.
    d_handed = tmp_path / "resume_w12_already_handed_off"
    parent_handed = produce.ProduceState.from_dict({
        **parent_ok.to_dict(),
        "run_id": "20261220-123525-handed",
        "campaign_origin": "20261220-123525-handed",
        "history": [
            *w12_entry_history,
            {"ts": 910.0, "week": 12, "screen": "lesson_or_exam", "recommendation": {"action": "handoff_battle"}},
        ],
    })
    produce.save_run(d_handed, parent_handed)
    r_handed = FakeProduceRun(
        [v_turn1_lesson],
        args={"dry_run": "0", "idol": parent_handed.idol, "resume_campaign": parent_handed.run_id, "max_steps": "1"},
        data_dir=d_handed,
    )
    out_handed = asyncio.run(produce.produce_play(r_handed))
    assert out_handed == "stopped safely: expected an in-Produce map or reward"

    # 4. Negative: prior segment confirmed a non-battle activity (`outing`) fails closed.
    d_outing = tmp_path / "resume_w12_outing"
    parent_outing = produce.ProduceState.from_dict({
        **parent_ok.to_dict(),
        "run_id": "20261220-123525-outing",
        "campaign_origin": "20261220-123525-outing",
        "history": [
            {
                "ts": 900.0,
                "week": 12,
                "screen": "week_schedule",
                "recommendation": {"kind": "outing", "action": {"kind": "outing", "label": "おでかけ"}},
                "planned_tap": {"label": "おでかけ", "point": [0.38, 0.84]},
            },
            {
                "ts": 904.0,
                "week": 12,
                "screen": "week_schedule",
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "SELECT", "point": [0.38, 0.83]},
            },
        ],
    })
    produce.save_run(d_outing, parent_outing)
    r_outing = FakeProduceRun(
        [v_turn1_lesson],
        args={"dry_run": "0", "idol": parent_outing.idol, "resume_campaign": parent_outing.run_id, "max_steps": "1"},
        data_dir=d_outing,
    )
    out_outing = asyncio.run(produce.produce_play(r_outing))
    assert out_outing == "stopped safely: expected an in-Produce map or reward"

    # 5. Positive: fresh Turn 1 midterm exam entry also accepted and hands off.
    d_exam = tmp_path / "resume_w10_exam_ok"
    parent_exam = produce.ProduceState.from_dict({
        **parent_ok.to_dict(),
        "run_id": "20261220-w10-exam-entry",
        "campaign_origin": "20261220-w10-exam-entry",
        "week": 10,
        "history": [
            {
                "ts": 900.0,
                "week": 10,
                "screen": "week_schedule",
                "recommendation": {"kind": "exam", "label": "中間試験"},
                "planned_tap": {"label": "中間試験", "point": [0.5, 0.84]},
            },
            {"ts": 904.0, "week": 10, "screen": "unknown", "wait_kind": "unknown screen"},
        ],
    })
    produce.save_run(d_exam, parent_exam)
    v_turn1_exam = _view(
        _el("button", "残りターン数 10", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
        _el("text", "中間試験", 0.35, 0.04, 0.30, 0.03),
        _el("text", "1位", 0.42, 0.08, 0.16, 0.03),
        _el("button", "SKIP", 0.8704, 0.5813, 0.1037, 0.0583, state="secondary"),
        _el("tile", "キセキの魔法", 0.0648, 0.6896, 0.2667, 0.1698),
        ts=1002.0,
    )
    captured.clear()
    r_exam = FakeProduceRun(
        [v_turn1_exam],
        args={"dry_run": "0", "idol": parent_exam.idol, "resume_campaign": parent_exam.run_id, "max_steps": "1"},
        data_dir=d_exam,
    )
    out_exam = asyncio.run(produce.produce_play(r_exam))
    assert not out_exam.startswith("stopped safely"), out_exam
    assert len(captured) == 1
    assert captured[0]["week"] == 10


def test_lesson_intro_battle_entry_frames_wait_as_in_produce_transition(tmp_path: Path, monkeypatch):
    """Live regression (`20261220-123525` steps 61–64):
    Battle-entry intro frames (`目標 155`, `残りターン数 8 | 383 | 155 | 3↑ | 4ターン後`, `CLEARまで`)
    after a confirmed lesson/exam selection wait as `in-produce transition` (cap 24) rather than
    tripping `UNKNOWN_STRICT_MAX_RETRIES = 4`. Without a confirmed battle selection, they stay strict.
    """
    guard = produce.ProduceGuard()
    intro_frames = [
        _view(_el("text", "目標 155", 0.36, 0.44, 0.28, 0.05), ts=2001.0),
        _view(_el("text", "目標 155", 0.36, 0.44, 0.28, 0.05), ts=2002.0),
        _view(
            _el("button", "残りターン数 8", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
            _el("button", "383", 0.7537, 0.0229, 0.2185, 0.0521, state="primary"),
            _el("button", "155", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
            _el("text", "3↑", 0.12, 0.11, 0.07, 0.03),
            _el("text", "4ターン後", 0.20, 0.11, 0.12, 0.03),
            ts=2003.0,
        ),
        _view(
            _el("button", "残り夕ーン数 8", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
            _el("button", "155", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
            ts=2004.0,
        ),
        _view(
            _el("text", "CLEARまで", 0.4222, 0.0729, 0.1574, 0.0208),
            _el("button", "155", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
            ts=2005.0,
        ),
    ]
    v_ready = _view(
        _el("button", "残りターン数 8", 0.0278, 0.0219, 0.2222, 0.0729, state="dim"),
        _el("button", "155", 0.3815, 0.0333, 0.2352, 0.1323, state="secondary"),
        _el("button", "SKIP", 0.8704, 0.5813, 0.1037, 0.0583, state="secondary"),
        _el("text", "CLEARまで", 0.4222, 0.0729, 0.1574, 0.0208),
        _el("tile", "キセキの魔法", 0.0648, 0.6896, 0.2667, 0.1698),
        ts=2006.0,
    )

    # 1. Unit checks: no prior battle selection -> False; with confirmed lesson -> True; with dialog -> False.
    empty_state = produce.ProduceState(run_id="empty", week=12)
    danger_ok = guard.classify(intro_frames[0])
    assert produce._is_battle_entry_transition(intro_frames[0], empty_state, danger=danger_ok) is False
    assert produce._is_battle_entry_transition(intro_frames[2], empty_state, danger=danger_ok) is False

    confirmed_state = produce.ProduceState(
        run_id="after-lesson-confirm",
        week=12,
        history=[
            {
                "ts": 1995.0,
                "week": 12,
                "screen": "week_schedule",
                "recommendation": {
                    "kind": "lesson",
                    "stat": "da",
                    "action": {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン"},
                },
                "planned_tap": {"label": "Da.レッスン", "point": [0.5, 0.84]},
            },
            {
                "ts": 1998.0,
                "week": 12,
                "screen": "week_schedule",
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "SELECT", "point": [0.5, 0.77]},
            },
        ],
    )
    for frame in intro_frames:
        assert produce._is_battle_entry_transition(frame, confirmed_state, danger=guard.classify(frame)) is True
    v_with_dialog = _view(
        _el("dialog", "確認", 0.1, 0.3, 0.8, 0.4),
        _el("text", "目標 155", 0.36, 0.44, 0.28, 0.05),
        ts=2007.0,
    )
    assert produce._is_battle_entry_transition(v_with_dialog, confirmed_state, danger=guard.classify(v_with_dialog)) is False

    # 2. End-to-end loop: 5 consecutive lesson-intro frames (> UNKNOWN_STRICT_MAX_RETRIES=4)
    # after confirmed lesson wait as `in-produce transition` and reach `_run_battle_handoff`.
    d_loop = tmp_path / "lesson_intro_transition_loop"
    parent = produce.ProduceState(
        run_id="20261220-lesson-intro-parent",
        campaign_origin="20261220-lesson-intro-parent",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        specialty="好印象",
        family="review",
        dry_run=False,
        status="stopped",
        week=12,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=110,
        stats={"vo": 449, "da": 383, "vi": 1230},
        drinks=["厳選初星ブレンド"],
        history=confirmed_state.history,
    )
    produce.save_run(d_loop, parent)
    # Start on a valid `week_schedule`? Better: run from a 2-step schedule confirm into 5 intro frames + ready!
    v_sched_pick = _view(
        _el("button", "最終まで 6週", 0.04, 0.02, 0.22, 0.08, state="secondary"),
        _el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        _el("button", "Da.レッスン", 0.40, 0.83, 0.20, 0.03, state="secondary"),
        ts=1999.0,
    )
    v_sched_sel = _view(
        _el("button", "最終まで 6週", 0.04, 0.02, 0.22, 0.08, state="secondary"),
        _el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        _el("button", "Da.レッスン", 0.40, 0.83, 0.20, 0.03, state="selected"),
        ts=2000.0,
    )
    handoffs = 0

    async def fake_handoff(r, st, **kwargs):
        nonlocal handoffs
        handoffs += 1
        return "battle_ok"

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_handoff)
    r_loop = FakeProduceRun(
        [v_sched_pick, v_sched_sel, *intro_frames, v_ready],
        args={"dry_run": "0", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "8"},
        data_dir=d_loop,
    )
    out_loop = asyncio.run(produce.produce_play(r_loop))
    assert not out_loop.startswith("stopped safely"), out_loop
    assert handoffs == 1
    child_files = [p for p in sorted((d_loop / "produce" / "runs").glob("*.json")) if p.stem != parent.run_id]
    assert len(child_files) == 1
    latest_saved = json.loads(child_files[0].read_text())
    intro_events = [ev for ev in latest_saved["history"] if ev.get("screen") == "unknown"]
    assert len(intro_events) == len(intro_frames)
    assert all(ev.get("wait_kind") == "in-produce transition" for ev in intro_events)


def test_full_hp_event_recovery_modal_confirms_and_resumes(tmp_path):
    """W13 live capture: full-HP event recovery warning modal must confirm `選択する`, not misclassify as `consult`."""
    select_btn = _el("button", "選択する", 0.5222, 0.8771, 0.3519, 0.0583, state="primary")
    v_modal = _view(
        _el("dialog", "+", 0.037, 0.7073, 0.9259, 0.199),
        _el("button", "80", 0.2444, 0.0979, 0.1444, 0.0292, state="secondary"),
        _el("icon", "641", 0.4315, 0.1938, 0.1407, 0.1021),
        _el("icon", "1306", 0.6481, 0.1948, 0.1648, 0.1031),
        _el(
            "button",
            "最大体力の60％分国覆 Pドリンク （SR以上）を退択て得 好印象関保の力一ドを択て得",
            0.1519,
            0.3781,
            0.7574,
            0.1208,
            state="secondary",
        ),
        _el("button", "新しいお仕事の話ですか？", 0.0815, 0.5177, 0.8389, 0.0583, state="primary"),
        _el("button", "紫雲さん係でしよ", 0.0852, 0.5865, 0.8315, 0.0688, state="dim"),
        _el("button", "確認", 0.037, 0.7073, 0.7667, 0.049, state="dim"),
        _el("button", "X キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        select_btn,
        _el("text", "45/45", 0.4556, 0.0635, 0.1407, 0.0271),
        _el("text", "P", 0.413, 0.1052, 0.0241, 0.0135),
        _el("text", "190", 0.5111, 0.0938, 0.0944, 0.0302),
        _el("text", "513", 0.2722, 0.2677, 0.087, 0.0271),
        _el("text", "体力が最大なので回復効果は発動しません。", 0.0778, 0.7823, 0.6593, 0.026),
        _el("text", "次に進みますか?", 0.0778, 0.8115, 0.2741, 0.024),
        ts=1797772273.48,
    )

    guard = ProduceGuard()
    info = produce.inspect_produce_screen(v_modal, guard=guard)
    assert info.kind == "setup_modal"
    assert info.modal_title == "体力最大回復確認"
    assert not info.danger.dangerous

    st = produce.ProduceState(
        run_id="20261220-full-hp-test",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        specialty="好印象",
        family="review",
        week=13,
        total_weeks=18,
        stamina=45,
        max_stamina=45,
        p_points=190,
        stats={"vo": 513, "da": 641, "vi": 1306},
    )
    report = produce.scout_scene(v_modal, st, guard=guard)
    assert report["screen"] == "setup_modal"
    assert report["recommendation"] == {"action": "dismiss_setup_modal", "modal": "体力最大回復確認"}
    planned = report["planned_tap"]
    assert planned is not None
    assert planned["label"] == "選択する"
    assert planned["point"] == list(select_btn.centre)

    decision = guard.check_tap(v_modal, planned["label"], reason=planned["reason"])
    assert decision["decision"] == "allow"

    # Billing danger ALWAYS overrides and blocks.
    v_danger = _view(
        *v_modal.elements,
        _el("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, state="primary"),
        ts=1797772274.0,
    )
    assert produce.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    with pytest.raises(GuardBlocked):
        guard.check_tap(v_danger, "選択する", reason="confirm full-HP event recovery modal")

    # End-to-end campaign resume directly on the full-HP event recovery modal.
    d_resume = tmp_path / "full_hp_resume"
    parent = produce.ProduceState(
        run_id="20261220-full-hp-parent",
        campaign_origin="20261220-full-hp-parent",
        idol="i_card-kllj-3-000",
        plan="ロジック",
        specialty="好印象",
        family="review",
        dry_run=False,
        status="stopped",
        week=13,
        total_weeks=18,
        midterm_week=10,
        stamina=45,
        max_stamina=45,
        p_points=190,
        stats={"vo": 513, "da": 641, "vi": 1306},
        drinks=["厳選初星ブレンド", "リカバリドリンク"],
        history=[
            {
                "ts": 1797772263.76,
                "step": 21,
                "screen": "event_choice",
                "week": 13,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 190,
                "stats": {"vo": 513, "da": 641, "vi": 1306},
                "dry_run": False,
                "recommendation": {"action": "confirm_choice", "choice_index": 0},
                "planned_tap": {"label": "新しいお仕事の話ですか？", "point": [0.5, 0.54], "reason": "confirm event choice (2nd tap)"},
            },
            {
                "ts": 1797772271.98,
                "step": 25,
                "screen": "consult",
                "week": 13,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 190,
                "stats": {"vo": 513, "da": 641, "vi": 1306},
                "dry_run": False,
                "recommendation": {"best": {"kind": "wait_training_grid", "reason": "unresolved training dialog"}, "options": []},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(d_resume, parent)

    r_dry = FakeProduceRun(
        [v_modal],
        args={"dry_run": "1", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "1"},
        data_dir=d_resume,
    )
    assert asyncio.run(produce.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"

    r_live = FakeProduceRun(
        [v_modal],
        args={"dry_run": "0", "idol": parent.idol, "resume_campaign": parent.run_id, "max_steps": "1"},
        data_dir=d_resume,
    )
    out_live = asyncio.run(produce.produce_play(r_live))
    assert not out_live.startswith("stopped safely"), out_live
    assert any(tap[0] == "選択する" for tap in r_live.taps), r_live.taps


def test_dskip_and_tap_to_next_1step_repeat_settle_grace(tmp_path, monkeypatch):
    """Wave 19C: `DSKIP` / `SKIP` / `TAPで次へ` allow brief settle grace across transient
    animation delays (4-5 fast frames) before live concerts / auto `produce-memory`,
    while permanently stuck screens still break safely after grace."""
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)
    naps: list[float] = []

    async def fake_nap(r, seconds):
        naps.append(float(seconds))

    monkeypatch.setattr(produce, "nap", fake_nap)

    # 1. 4 fast identical `DSKIP` frames (0.35s apart = 1.05s total) right before post-exam result:
    #    previously aborted on frame 4! With grace it settles, taps through, and completes cleanly.
    dskip_then_done = [
        *[
            _view(
                _el("text", "葛城リーリヤ", 0.10, 0.72, 0.25, 0.03),
                _el("text", "ライブ、頑張ります！", 0.10, 0.77, 0.55, 0.03),
                _el("button", "DSKIP", 0.79, 0.92, 0.17, 0.04, state="secondary"),
                ts=100.0 + i * 0.35,
            )
            for i in range(4)
        ],
        _view(
            _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
            _el("text", "SS+", 0.43, 0.25, 0.14, 0.08),
            _el("text", "19200", 0.36, 0.36, 0.28, 0.06),
            _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
            ts=102.0,
        ),
    ]
    r_dskip = FakeProduceRun(dskip_then_done, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "dskip_ok")
    out_dskip = asyncio.run(produce.produce_play(r_dskip))
    assert "produce complete" in out_dskip, out_dskip
    assert "repeated screen loop" not in out_dskip
    assert [lbl for lbl, _, _ in r_dskip.taps] == ["DSKIP", "DSKIP", "DSKIP", "DSKIP", "完了"]
    assert naps and all(s >= 0.8 for s in naps)

    # 2. 4 fast identical `TAPで次へ` frames (0.35s apart) right before `完了` / memory generation:
    #    does NOT trip 1-step loop prematurely!
    naps.clear()
    tap_next_then_done = [
        *[
            _view(
                _el("text", "最終プロデュース評価", 0.22, 0.14, 0.56, 0.045),
                _el("text", "18500", 0.36, 0.36, 0.28, 0.06),
                _el("text", "SS+", 0.43, 0.25, 0.14, 0.08),
                _el("text", "TAPで次へ", 0.37, 0.88, 0.26, 0.04),
                ts=200.0 + i * 0.35,
            )
            for i in range(4)
        ],
        _view(
            _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
            _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
            ts=202.0,
        ),
    ]
    r_next = FakeProduceRun(tap_next_then_done, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "next_ok")
    out_next = asyncio.run(produce.produce_play(r_next))
    assert "produce complete: rank SS+, score 18,500" in out_next, out_next
    assert [lbl for lbl, _, _ in r_next.taps] == ["TAPで次へ", "TAPで次へ", "TAPで次へ", "TAPで次へ", "完了"]
    assert naps and all(s >= 0.8 for s in naps)

    # 3. Permanently stuck `DSKIP` (8 identical frames spanning >= 4s) STILL breaks safely.
    stuck_dskip = [
        _view(
            _el("text", "葛城リーリヤ", 0.10, 0.72, 0.25, 0.03),
            _el("text", "ライブ、頑張ります！", 0.10, 0.77, 0.55, 0.03),
            _el("button", "DSKIP", 0.79, 0.92, 0.17, 0.04, state="secondary"),
            ts=300.0 + i * 1.0,
        )
        for i in range(8)
    ]
    r_stuck = FakeProduceRun(stuck_dskip, args={"dry_run": "0", "max_steps": "20"}, data_dir=tmp_path / "dskip_stuck")
    out_stuck = asyncio.run(produce.produce_play(r_stuck))
    assert "stopped safely on repeated screen loop" in out_stuck
    assert len(r_stuck.taps) == 5


def test_upgrade_pick_retires_blind_first_candidate_fallback():
    """Wave 19C: `upgrade_pick` with no upgradeable cards never blindly taps `pick_cands[0]`."""
    st = produce.ProduceState(
        run_id="t-no-blind-upgrade",
        plan="センス",
        deck=["ステップの基本+", "視線の基本+"],
        terminal_version=0,
    )
    v = _view(
        _el("text", "スキルカード強化", 0.1, 0.05),
        _el("text", "強化するスキルカードを選択", 0.1, 0.12),
        _el("tile", "ステップの基本+", 0.15, 0.45, 0.16, 0.09),
        _el("tile", "視線の基本+", 0.55, 0.45, 0.16, 0.09),
        _el("button", "キャンセル", 0.35, 0.85, state="secondary"),
    )
    rep = produce.scout_scene(v, st, deals=4)
    assert rep["screen"] == "upgrade_pick"
    assert rep["recommendation"]["action"] == "cancel_upgrade"
    assert rep["planned_tap"]["label"] == "キャンセル"


def test_post_loading_unknown_fade_in_waits_for_min_elapsed_before_stopping(tmp_path: Path, monkeypatch):
    """Regression (`20261221-230544` W5->6): 4 rapid classroom fade-in `unknown` frames within
    2.5s right after `NOW LOADING..` must not stop prematurely; prolonged post-loading `unknown`
    spanning >= 8.0s (or hitting the 12-frame ceiling) and non-post-loading `unknown` still stop safely."""
    async def _no_nap(_r, _secs: float) -> None:
        return None

    monkeypatch.setattr(produce, "nap", _no_nap)

    def _loading(ts: float) -> View:
        return _view(_el("text", "NOW LOADING..", 0.35, 0.88, 0.30, 0.04), ts=ts)

    def _classroom_fade(ts: float) -> View:
        return _view(
            _el("text", "明日までに", 0.12, 0.28, 0.22, 0.03),
            _el("text", "提出！", 0.14, 0.32, 0.15, 0.03),
            _el("text", "16:00", 0.68, 0.30, 0.12, 0.03),
            _el("text", "17:00", 0.68, 0.35, 0.12, 0.03),
            ts=ts,
        )

    week_view = _view(
        _el("text", "中間試験まであと5週", 0.05, 0.04),
        _el("text", "体力 26/36", 0.65, 0.04),
        _el("text", "Pポイント 120", 0.65, 0.08),
        _el("text", "Vo 320", 0.08, 0.12),
        _el("text", "Da 260", 0.38, 0.12),
        _el("text", "Vi 240", 0.68, 0.12),
        _el("button", "SPボーカルレッスン", 0.08, 0.72),
        _el("button", "ダンスレッスン", 0.40, 0.72),
        _el("button", "休む", 0.72, 0.72),
        ts=103.1,
    )
    result_view = _view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("text", "S+", 0.43, 0.25, 0.14, 0.08),
        _el("text", "14,520", 0.36, 0.36, 0.28, 0.06),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=104.0,
    )

    # 1. 4 rapid classroom fade-in frames in 2.5s right after `NOW LOADING..` do NOT stop,
    #    and proceed cleanly when frame 5 is `week_schedule`.
    r_ok = FakeProduceRun(
        [
            _loading(99.5),
            _classroom_fade(100.0),
            _classroom_fade(100.8),
            _classroom_fade(101.6),
            _classroom_fade(102.5),
            week_view,
            result_view,
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "fade_in_ok",
    )
    r_ok.tapped_at = 0.0
    summary_ok = asyncio.run(produce.produce_play(r_ok))
    assert "produce complete: rank S+, score 14,520" in summary_ok, summary_ok
    assert [lbl for lbl, _, _ in r_ok.taps] == ["SPボーカルレッスン", "完了"]

    # 2. Prolonged post-loading unknown frames spanning >= 8.0s stop safely once >= 4 frames & >= 8s.
    r_prolonged = FakeProduceRun(
        [
            _loading(199.0),
            _classroom_fade(200.0),
            _classroom_fade(202.5),
            _classroom_fade(205.0),
            _classroom_fade(207.5),
            _classroom_fade(208.5),  # 5th unknown, elapsed=8.5s >= 8.0s -> stops here
            _classroom_fade(209.5),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_loading_prolonged",
    )
    r_prolonged.tapped_at = 0.0
    summary_prolonged = asyncio.run(produce.produce_play(r_prolonged))
    assert summary_prolonged == "stopped safely on unknown screen after 6 step(s)"
    assert r_prolonged.taps == []

    # 3. Rapidly advancing post-loading unknown frames (< 8s total) still hit the post-loading ceiling.
    r_ceiling = FakeProduceRun(
        [_loading(299.0), *(_classroom_fade(300.0 + i * 0.25) for i in range(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 3))],
        args={"dry_run": "0", "max_steps": str(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 8)},
        data_dir=tmp_path / "post_loading_ceiling",
    )
    r_ceiling.tapped_at = 0.0
    summary_ceiling = asyncio.run(produce.produce_play(r_ceiling))
    assert summary_ceiling == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_POST_LOADING_MAX_RETRIES} step(s)"
    assert r_ceiling.taps == []

    # 4. Without recent `loading`, 4 rapid unknown frames within 2.5s still stop tightly at 4.
    r_no_load = FakeProduceRun(
        [
            _classroom_fade(400.0),
            _classroom_fade(400.8),
            _classroom_fade(401.6),
            _classroom_fade(402.5),
            week_view,
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "no_loading_strict",
    )
    r_no_load.tapped_at = 0.0
    summary_no_load = asyncio.run(produce.produce_play(r_no_load))
    assert summary_no_load == f"stopped safely on unknown screen after {produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert r_no_load.taps == []


def test_post_skip_support_commu_splash_waits_within_grace_and_keeps_guards(tmp_path: Path, monkeypatch):
    """Regression (`20261222-004232` step 91 & `20261222-031345` step 134): immediately after
    `tap 「SKIP」 · skip dialogue`, a 2.0-2.1s 4-frame support-commu title splash (`盛り上げ上手`)
    must wait within the 8.0s / 12-frame grace window and resume on `week_schedule`, while still
    stopping at >= 8.0s, at 12 frames, on non-advancing timestamps, or immediately on
    `danger.dangerous` / `v.dialog`."""
    async def _no_nap(_r, _secs: float) -> None:
        return None

    monkeypatch.setattr(produce, "nap", _no_nap)

    def _commu_skip(ts: float) -> View:
        return _view(
            _el("text", "葛城リーリヤ", 0.10, 0.72, 0.25, 0.03),
            _el("text", "今日もレッスン頑張ろうね！", 0.10, 0.77, 0.65, 0.04),
            _el("button", "SKIP", 0.24, 0.92, 0.14, 0.05),
            _el("button", "AUTO", 0.44, 0.92, 0.14, 0.05),
            ts=ts,
        )

    def _splash(ts: float, *, dialog: str | None = None) -> View:
        els = [_el("text", "盛り上げ上手", 0.32, 0.46, 0.36, 0.05)]
        if dialog is not None:
            els.append(_el("dialog", dialog, 0.10, 0.25, 0.80, 0.40))
        return _view(*els, ts=ts)

    def _week_view(ts: float) -> View:
        return _view(
            _el("text", "最終試験まであと7週", 0.05, 0.04),
            _el("text", "体力 26/36", 0.65, 0.04),
            _el("text", "Pポイント 120", 0.65, 0.08),
            _el("text", "Vo 320", 0.08, 0.12),
            _el("text", "Da 260", 0.38, 0.12),
            _el("text", "Vi 240", 0.68, 0.12),
            _el("button", "SPボーカルレッスン", 0.08, 0.72),
            _el("button", "ダンスレッスン", 0.40, 0.72),
            _el("button", "休む", 0.72, 0.72),
            ts=ts,
        )

    result_view = _view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("text", "S+", 0.43, 0.25, 0.14, 0.08),
        _el("text", "14,520", 0.36, 0.36, 0.28, 0.06),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=104.0,
    )

    # 1. Exact 2.1s 4-frame `盛り上げ上手` splash right after `SKIP` does NOT stop,
    #    and resumes cleanly when frame 5 settles onto `week_schedule`.
    r_ok = FakeProduceRun(
        [
            _commu_skip(99.4),
            _splash(100.0),
            _splash(100.7),
            _splash(101.4),
            _splash(102.1),
            _week_view(102.8),
            result_view,
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_splash_ok",
    )
    r_ok.tapped_at = 0.0
    summary_ok = asyncio.run(produce.produce_play(r_ok))
    assert "produce complete: rank S+, score 14,520" in summary_ok, summary_ok
    assert [lbl for lbl, _, _ in r_ok.taps] == ["SKIP", "SPボーカルレッスン", "完了"]

    # 2. Grace flag clears once a non-unknown screen (`week_schedule`) is reached:
    #    subsequent 4 rapid unknown frames stop tightly at 4.
    r_cleared = FakeProduceRun(
        [
            _commu_skip(150.0),
            _week_view(151.0),
            _splash(152.0),
            _splash(152.7),
            _splash(153.4),
            _splash(154.1),
            _week_view(154.8),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_cleared",
    )
    r_cleared.tapped_at = 0.0
    summary_cleared = asyncio.run(produce.produce_play(r_cleared))
    assert summary_cleared == f"stopped safely on unknown screen after {2 + produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert [lbl for lbl, _, _ in r_cleared.taps] == ["SKIP", "SPボーカルレッスン"]

    # 3. Prolonged post-SKIP unknown frames spanning >= 8.0s stop safely once >= 4 frames & >= 8.0s.
    r_prolonged = FakeProduceRun(
        [
            _commu_skip(199.0),
            _splash(200.0),
            _splash(202.5),
            _splash(205.0),
            _splash(207.5),
            _splash(208.5),  # 5th unknown, elapsed=8.5s >= 8.0s -> stops here
            _splash(209.5),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_prolonged",
    )
    r_prolonged.tapped_at = 0.0
    summary_prolonged = asyncio.run(produce.produce_play(r_prolonged))
    assert summary_prolonged == "stopped safely on unknown screen after 6 step(s)"
    assert [lbl for lbl, _, _ in r_prolonged.taps] == ["SKIP"]

    # 4. Rapidly advancing post-SKIP unknown frames (< 8.0s total) still hit the post-loading ceiling.
    r_ceiling = FakeProduceRun(
        [_commu_skip(299.0), *(_splash(300.0 + i * 0.25) for i in range(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 3))],
        args={"dry_run": "0", "max_steps": str(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 8)},
        data_dir=tmp_path / "post_skip_ceiling",
    )
    r_ceiling.tapped_at = 0.0
    summary_ceiling = asyncio.run(produce.produce_play(r_ceiling))
    assert summary_ceiling == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_POST_LOADING_MAX_RETRIES} step(s)"
    assert [lbl for lbl, _, _ in r_ceiling.taps] == ["SKIP"]

    # 5. Non-advancing timestamps after `SKIP` never extend past strict 4.
    r_stale_ts = FakeProduceRun(
        [_commu_skip(399.0), _splash(400.0), _splash(400.0), _splash(400.0), _splash(400.0), _week_view(401.0)],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_stale_ts",
    )
    r_stale_ts.tapped_at = 0.0
    summary_stale = asyncio.run(produce.produce_play(r_stale_ts))
    assert summary_stale == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert [lbl for lbl, _, _ in r_stale_ts.taps] == ["SKIP"]

    # 6. `v.dialog` appearing on frame 5 (after 4 splash frames) stops immediately on that frame.
    r_dialog = FakeProduceRun(
        [
            _commu_skip(499.0),
            _splash(500.0),
            _splash(500.7),
            _splash(501.4),
            _splash(502.1),
            _splash(502.8, dialog="確認"),
            _week_view(503.5),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_dialog",
    )
    r_dialog.tapped_at = 0.0
    summary_dialog = asyncio.run(produce.produce_play(r_dialog))
    assert summary_dialog == "stopped safely on unknown screen after 6 step(s)"
    assert [lbl for lbl, _, _ in r_dialog.taps] == ["SKIP"]

    # 7. `danger.dangerous` after `SKIP` still raises `GuardBlocked` immediately.
    danger_view = _view(
        _el("text", "ジュエル購入", 0.30, 0.30, 0.40, 0.05),
        _el("button", "購入する", 0.35, 0.70, 0.30, 0.06, state="primary"),
        ts=600.0,
    )
    r_danger = FakeProduceRun(
        [_commu_skip(599.0), danger_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_danger",
    )
    r_danger.tapped_at = 0.0
    with pytest.raises(produce.GuardBlocked):
        asyncio.run(produce.produce_play(r_danger))
    assert [lbl for lbl, _, _ in r_danger.taps] == ["SKIP"]

    # 8. `dry_run=1` after `SKIP` never extends past strict 4.
    r_dry = FakeProduceRun(
        [
            _commu_skip(699.0),
            _view(_el("text", "盛り上げ上手 1", 0.32, 0.46, 0.36, 0.05), ts=700.0),
            _view(_el("text", "盛り上げ上手 2", 0.32, 0.46, 0.36, 0.05), ts=700.7),
            _view(_el("text", "盛り上げ上手 3", 0.32, 0.46, 0.36, 0.05), ts=701.4),
            _view(_el("text", "盛り上げ上手 4", 0.32, 0.46, 0.36, 0.05), ts=702.1),
            _week_view(702.8),
        ],
        args={"dry_run": "1", "max_steps": "15"},
        data_dir=tmp_path / "post_skip_dry_run",
    )
    r_dry.tapped_at = 0.0
    summary_dry = asyncio.run(produce.produce_play(r_dry))
    assert summary_dry == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert r_dry.taps == []


def test_post_reward_classroom_transition_waits_within_grace_and_keeps_guards(tmp_path: Path, monkeypatch):
    """Regression (`20261223-070323` Run #6 W3->4 step 191): dismissing `popup_reward` (`活動支給`
    `card_popup`) followed by 4 rapid buttonless 3D classroom whiteboard frames (`明日までに | 提出！
    | 16:00 | 17:00`) within 2.5s must wait within the 8.0s / 12-frame passive grace window (zero
    taps) and resume on `week_schedule`, while interactive buttons, dialogs, danger, prolonged
    >= 8.0s stalls, 12-frame ceiling, stale timestamps, and `dry_run=1` still stop safely."""
    async def _no_nap(_r, _secs: float) -> None:
        return None

    monkeypatch.setattr(produce, "nap", _no_nap)

    def _card_popup(ts: float) -> View:
        return _view(
            _el("button", "審查基準", 0.7333, 0.0187, 0.2241, 0.1083, state="secondary"),
            _el("button", "獲得ガイド", 0.7463, 0.326, 0.1759, 0.0312, state="dim"),
            _el("text", "活動支給", 0.0963, 0.0281, 0.1204, 0.0219),
            _el("text", "35/45", 0.4537, 0.0406, 0.1574, 0.0281),
            _el("text", "280", 0.5074, 0.0719, 0.1019, 0.0312),
            _el("text", "スキルカード獲得", 0.30, 0.34, 0.40, 0.04),
            _el("text", "スポットライト+", 0.3852, 0.6062, 0.2333, 0.0271),
            ts=ts,
        )

    def _classroom_fade(ts: float, *, button: str | None = None, dialog: str | None = None) -> View:
        els = [
            _el("text", "明日までに", 0.12, 0.28, 0.22, 0.03),
            _el("text", "提出！", 0.14, 0.32, 0.15, 0.03),
            _el("text", "16:00", 0.68, 0.30, 0.12, 0.03),
            _el("text", "17:00", 0.68, 0.35, 0.12, 0.03),
        ]
        if button is not None:
            els.append(_el("button", button, 0.35, 0.80, 0.30, 0.06, state="primary"))
        if dialog is not None:
            els.append(_el("dialog", dialog, 0.10, 0.25, 0.80, 0.40))
        return _view(*els, ts=ts)

    def _week_view(ts: float) -> View:
        return _view(
            _el("text", "中間試験まであと6週", 0.05, 0.04),
            _el("text", "体力 35/45", 0.65, 0.04),
            _el("text", "Pポイント 280", 0.65, 0.08),
            _el("text", "Vo 200", 0.08, 0.12),
            _el("text", "Da 334", 0.38, 0.12),
            _el("text", "Vi 350", 0.68, 0.12),
            _el("button", "SPボーカルレッスン", 0.08, 0.72),
            _el("button", "ダンスレッスン", 0.40, 0.72),
            _el("button", "休む", 0.72, 0.72),
            ts=ts,
        )

    result_view = _view(
        _el("text", "プロデュース結果", 0.25, 0.08, 0.50, 0.05),
        _el("text", "S+", 0.43, 0.25, 0.14, 0.08),
        _el("text", "14,520", 0.36, 0.36, 0.28, 0.06),
        _el("button", "完了", 0.35, 0.87, 0.30, 0.06, state="primary"),
        ts=104.0,
    )

    # 1. Exact Run #6 pattern: 4 rapid buttonless classroom frames in 2.3s right after
    #    `popup_reward` dismissal wait passively (zero taps) and resume on Week 4 `week_schedule`.
    r_ok = FakeProduceRun(
        [
            _card_popup(99.5),
            _classroom_fade(100.0),
            _classroom_fade(100.9),
            _classroom_fade(101.6),
            _classroom_fade(102.3),
            _week_view(103.0),
            result_view,
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_ok",
    )
    r_ok.tapped_at = 0.0
    summary_ok = asyncio.run(produce.produce_play(r_ok))
    assert "produce complete: rank S+, score 14,520" in summary_ok, summary_ok
    assert [lbl for lbl, _, _ in r_ok.taps][1:] == ["SPボーカルレッスン", "完了"]
    assert len(r_ok.taps) == 3

    # 2. Interactive button on unclassified frames after `popup_reward` still stops tightly at 4.
    r_btn = FakeProduceRun(
        [
            _card_popup(149.5),
            _classroom_fade(150.0, button="謎のボタン"),
            _classroom_fade(150.7, button="謎のボタン"),
            _classroom_fade(151.4, button="謎のボタン"),
            _classroom_fade(152.1, button="謎のボタン"),
            _week_view(152.8),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_button_strict",
    )
    r_btn.tapped_at = 0.0
    summary_btn = asyncio.run(produce.produce_play(r_btn))
    assert summary_btn == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert len(r_btn.taps) == 1

    # 3. `v.dialog` appearing on frame 5 stops immediately on that frame.
    r_dialog = FakeProduceRun(
        [
            _card_popup(199.5),
            _classroom_fade(200.0),
            _classroom_fade(200.7),
            _classroom_fade(201.4),
            _classroom_fade(202.1),
            _classroom_fade(202.8, dialog="確認"),
            _week_view(203.5),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_dialog",
    )
    r_dialog.tapped_at = 0.0
    summary_dialog = asyncio.run(produce.produce_play(r_dialog))
    assert summary_dialog == "stopped safely on unknown screen after 6 step(s)"
    assert len(r_dialog.taps) == 1

    # 4. Prolonged buttonless transition >= 8.0s stops safely once >= 4 frames & >= 8.0s.
    r_prolonged = FakeProduceRun(
        [
            _card_popup(249.0),
            _classroom_fade(250.0),
            _classroom_fade(252.5),
            _classroom_fade(255.0),
            _classroom_fade(257.5),
            _classroom_fade(258.5),
            _classroom_fade(259.5),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_prolonged",
    )
    r_prolonged.tapped_at = 0.0
    summary_prolonged = asyncio.run(produce.produce_play(r_prolonged))
    assert summary_prolonged == "stopped safely on unknown screen after 6 step(s)"
    assert len(r_prolonged.taps) == 1

    # 5. Rapidly advancing buttonless frames (< 8.0s) still hit the post-loading ceiling.
    r_ceiling = FakeProduceRun(
        [_card_popup(299.0), *(_classroom_fade(300.0 + i * 0.25) for i in range(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 3))],
        args={"dry_run": "0", "max_steps": str(produce.UNKNOWN_POST_LOADING_MAX_RETRIES + 8)},
        data_dir=tmp_path / "post_reward_ceiling",
    )
    r_ceiling.tapped_at = 0.0
    summary_ceiling = asyncio.run(produce.produce_play(r_ceiling))
    assert summary_ceiling == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_POST_LOADING_MAX_RETRIES} step(s)"
    assert len(r_ceiling.taps) == 1

    # 6. Non-advancing timestamps never extend past strict 4.
    r_stale = FakeProduceRun(
        [
            _card_popup(399.0),
            _classroom_fade(400.0),
            _classroom_fade(400.0),
            _classroom_fade(400.0),
            _classroom_fade(400.0),
            _week_view(401.0),
        ],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_stale_ts",
    )
    r_stale.tapped_at = 0.0
    summary_stale = asyncio.run(produce.produce_play(r_stale))
    assert summary_stale == f"stopped safely on unknown screen after {1 + produce.UNKNOWN_STRICT_MAX_RETRIES} step(s)"
    assert len(r_stale.taps) == 1

    # 7. `danger.dangerous` still raises `GuardBlocked` immediately.
    danger_view = _view(
        _el("text", "ジュエル購入", 0.30, 0.30, 0.40, 0.05),
        _el("button", "購入する", 0.35, 0.70, 0.30, 0.06, state="primary"),
        ts=500.0,
    )
    r_danger = FakeProduceRun(
        [_card_popup(499.0), danger_view],
        args={"dry_run": "0", "max_steps": "15"},
        data_dir=tmp_path / "post_reward_danger",
    )
    r_danger.tapped_at = 0.0
    with pytest.raises(produce.GuardBlocked):
        asyncio.run(produce.produce_play(r_danger))
    assert len(r_danger.taps) == 1


def test_training_confirmed_visit_allows_skip_confirm_modal_and_resumes_modal(tmp_path):
    """Run #6 W9 regression: unread support commu `スキップ確認` modal before `特別指導`
    must not break `confirmed_visit`, debit verification, or `resume_campaign` on
    a parked `カスタマイズ実行確認` modal, while unrelated setup modals remain blocked."""
    import numpy as np
    from unittest.mock import patch
    from gk.agent import training, training_debit

    run_id = "20261223-075645-synthetic-skip-confirm"
    st = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=305,
        stats={"vo": 482, "da": 596, "vi": 799},
        deck=["アドリブ", "スリリング+", "スポットライト+"],
        items=["包まれるやさしさ"],
        drinks=["初星水"],
    )
    st.campaign_origin = run_id
    st.final_visit_confirmed = False
    step, = (
        s for s in produce._training_steps("スリリング+", st)
        if s["option_label"] == "パラメータ追加"
    )
    w9_history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8427]},
        },
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特别指導", "point": [0.5009, 0.7818]},
        },
        {
            "week": 9,
            "screen": "event_choice",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"action": "skip"},
            "planned_tap": {"label": "SKIP", "point": [0.32125, 0.93855]},
        },
        {
            "week": 9,
            "screen": "setup_modal",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"action": "dismiss_setup_modal", "modal": "スキップ確認"},
            "planned_tap": {"label": "決定", "point": [0.6963, 0.90725]},
        },
        {
            "week": 9,
            "screen": "popup_reward",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"action": "dismiss_popup", "item": "包まれるやさしさ"},
            "planned_tap": {"label": "🎉包まれるやさしさ", "point": [0.5, 0.6818]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"best": {
                "kind": "select_custom_card",
                "target": "スリリング+",
                "option": "パラメータ追加",
                "cost": 70,
                "slot": [6, 6],
            }},
            "planned_tap": {"label": "スリリング", "point": [0.6111, 0.55205]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"best": {
                "kind": "tap_customize",
                "target": "スリリング+",
                "slot": [6, 6],
                "option": "パラメータ追加",
                "cost": 70,
            }},
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"best": {
                "kind": "select_custom_option",
                "target": "スリリング+",
                "option": "パラメータ追加",
                "cost": 70,
                "variant": step["record"],
            }},
            "planned_tap": {"label": "パラメータ追加 ?", "point": [0.50005, 0.6635]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 305,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm",
                "target": "スリリング+",
                "option": "パラメータ追加",
                "cost": 70,
                "variant": step["record"],
            }},
            "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
        },
    ]
    st.prior_history = list(w9_history)
    assert training_debit.confirmed_visit(st) is True

    # Unrelated setup modals between `特別指導` and `consult` must still fail closed.
    for bad_modal in ("報酬スキップ確認", "購入確認", "confirm_dialog", ""):
        bad = produce.ProduceState.from_dict(st.to_dict())
        bad.prior_history = [
            {
                **ev,
                "recommendation": {"action": "dismiss_setup_modal", "modal": bad_modal},
            }
            if ev.get("screen") == "setup_modal"
            else ev
            for ev in w9_history
        ]
        assert training_debit.confirmed_visit(bad) is False, f"unexpectedly allowed modal={bad_modal!r}"

    # Verify `_restore_training_menu` + `training_debit.verify` on the exact parked modal scene.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved = st.to_dict()
    saved["status"] = "stopped"
    saved["history"] = list(w9_history)
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False))

    def _modal_view(ts: float):
        return produce._as_view({
            "ts": ts,
            "elements": [
                {"kind": "button", "box": [0.0556, 0.025, 0.3963, 0.099], "text": "-70", "state": "secondary"},
                {"kind": "button", "box": [0.037, 0.1417, 0.7667, 0.049], "text": "カスタマイズ実行確認", "state": "secondary"},
                {"kind": "text", "box": [0.3759, 0.2792, 0.25, 0.025], "text": "パラメータ追加"},
                {"kind": "text", "box": [0.4889, 0.3167, 0.0593, 0.024], "text": "70"},
                {"kind": "button", "box": [0.0741, 0.6604, 0.4852, 0.075], "text": "305", "state": "secondary"},
                {"kind": "button", "box": [0.5593, 0.6604, 0.3667, 0.075], "text": "235", "state": "secondary"},
                {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "state": "secondary"},
                {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "実行する", "state": "primary"},
                {"kind": "text", "box": [0.4556, 0.0531, 0.1389, 0.0271], "text": "45/45"},
                {"kind": "text", "box": [0.5056, 0.0844, 0.1, 0.0302], "text": "305"},
                {"kind": "text", "box": [0.0852, 0.2188, 0.8222, 0.0208], "text": "Pポイントを消費して以下のカスタマイズを実行します"},
                {"kind": "text", "box": [0.0759, 0.3573, 0.1204, 0.0302], "text": "実行後"},
                {"kind": "text", "box": [0.2926, 0.4021, 0.2296, 0.0281], "text": "スリリング+"},
                {"kind": "text", "box": [0.3611, 0.424, 0.263, 0.0344], "text": "好調7ターン"},
                {"kind": "text", "box": [0.3667, 0.4573, 0.4778, 0.024], "text": "スキルカード使用数追加+1"},
                {"kind": "text", "box": [0.3222, 0.4854, 0.3426, 0.024], "text": "スキルカードを引く"},
                {"kind": "text", "box": [0.3519, 0.5135, 0.4815, 0.024], "text": "眠気を山札のランダムな位置に"},
                {"kind": "text", "box": [0.2889, 0.5396, 0.0852, 0.0281], "text": "生成"},
                {"kind": "text", "box": [0.3204, 0.5698, 0.2593, 0.025], "text": "パラメータ+6"},
                {"kind": "text", "box": [0.2907, 0.5948, 0.3741, 0.0292], "text": "重複不可レッスン中1回"},
                {"kind": "text", "box": [0.3593, 0.7729, 0.3111, 0.0208], "text": "次回以降表示しない"},
                {"kind": "text", "box": [0.187, 0.8094, 0.6278, 0.025], "text": "「メニュ>設定」からいつでも変更できます。"},
                {"kind": "badge", "box": [0.237, 0.45, 0.0204, 0.0115], "text": ""},
                {"kind": "tile", "box": [0.0778, 0.4031, 0.2, 0.1125], "class": "card", "text": "スリリング"},
            ],
        })

    resumed = produce.ProduceState(
        run_id="20261223-080500-resumed",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
    )
    v1, v2 = _modal_view(100.0), _modal_view(101.0)
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2))
    assert resumed.tokubetsu_target_card == "スリリング+"
    assert resumed.tokubetsu_target_option == "パラメータ追加"
    assert resumed.tokubetsu_pending_cost == 70
    assert resumed.tokubetsu_selected_slot == [6, 6]

    fake_frame = np.zeros((960, 540, 3), dtype=np.uint8)
    with patch.object(training, "tile_evidence", return_value=(True, False)):
        exec_el = training_debit.verify(v2, resumed, step, fake_frame)
    assert exec_el is not None and exec_el.text == "実行する"


def test_training_lv1_lv2_lv3_repeated_customize_does_not_false_loop_but_stuck_stops():
    """Run #6 W9 regression: customizing the same card Lv1 -> Lv2 -> Lv3 repeats
    (実行する -> 実行する -> <card>をカスタマイズしました) 3 times while advancing P-points
    and pick_counts, so it must NOT trip the 3-step loop detector; a truly stuck loop
    with unchanging P-points/pick_counts must still trip safely."""
    st = produce.ProduceState(
        run_id="20261223-lv123-loop",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=235,
        deck=["トークタイム+"],
    )
    recent_strict: list[tuple[str, tuple[str, ...], str, tuple[int, int]]] = []
    recent_coarse: list[tuple[str, str, tuple[int, int]]] = []

    def _record(cues: tuple[str, ...], label: str, pt: tuple[int, int], rec: dict) -> str | None:
        tag = produce._consult_training_progress_tag(rec, st)
        assert tag is not None
        label_clean = produce._clean(label)
        recent_strict.append(("consult", (*cues, f"training:{tag}"), label_clean, pt))
        recent_coarse.append(("consult", f"{label_clean}@{tag}", pt))
        return produce._detect_action_loop(recent_strict, recent_coarse)

    # 3 consecutive Lv1 -> Lv2 -> Lv3 cycles (235P -> 195P -> 155P -> 85P).
    cycles = [
        (235, 195, 40, "パラメータ+ Lv1", [1, 0, 0]),
        (195, 155, 40, "パラメータ+ Lv2", [2, 0, 0]),
        (155, 85, 70, "パラメータ+ Lv3", [3, 0, 0]),
    ]
    for before_p, after_p, cost, step_label, picks in cycles:
        st.p_points = before_p
        variant = {"source": "master", "picks": [step_label], "pick_counts": picks}
        assert _record(
            ("特別指導",), "実行する", (14, 17),
            {"best": {"kind": "tap_customize_confirm", "target": "トークタイム+", "option": "パラメータ+",
                      "step_label": step_label, "cost": cost, "variant": variant}},
        ) is None
        assert _record(
            ("特別指導",), "実行する", (14, 18),
            {"best": {"kind": "confirm_customize", "target": "トークタイム+", "option": "パラメータ+",
                      "cost": cost, "variant": variant}},
        ) is None
        st.p_points = after_p
        st.custom_receipts["トークタイム+"] = {"variant": variant, "slot": [2, 6], "copies": 1}
        assert _record(
            ("をカスタマイズしました",), "トークタイム+をカスタマイズしました", (10, 15),
            {"best": {"kind": "ack_custom_receipt", "target": "トークタイム+", "cost": cost, "balance": after_p}},
        ) is None

    # Truly stuck 1-step loop on ack_custom_receipt (no state change) must still stop on 4th repeat.
    stuck_strict: list[tuple[str, tuple[str, ...], str, tuple[int, int]]] = []
    stuck_coarse: list[tuple[str, str, tuple[int, int]]] = []
    ack_rec = {"best": {"kind": "ack_custom_receipt", "target": "トークタイム+", "cost": 70, "balance": 85}}
    for i in range(4):
        tag = produce._consult_training_progress_tag(ack_rec, st)
        assert tag is not None
        lbl = produce._clean("トークタイム+をカスタマイズしました")
        stuck_strict.append(("consult", ("をカスタマイズしました", f"training:{tag}"), lbl, (10, 15)))
        stuck_coarse.append(("consult", f"{lbl}@{tag}", (10, 15)))
        loop = produce._detect_action_loop(stuck_strict, stuck_coarse)
        assert loop == ("1-step" if i == 3 else None)

    # Truly stuck 3-step loop (same P-points and same pick_counts repeating 3x) must still stop.
    st.p_points = 155
    stuck3_strict: list[tuple[str, tuple[str, ...], str, tuple[int, int]]] = []
    stuck3_coarse: list[tuple[str, str, tuple[int, int]]] = []
    same_variant = {"source": "master", "picks": ["パラメータ+ Lv3"], "pick_counts": [3, 0, 0]}
    for cycle_idx in range(3):
        for cues, lbl, pt, rec in (
            (("特別指導",), "実行する", (14, 17),
             {"best": {"kind": "tap_customize_confirm", "target": "トークタイム+", "option": "パラメータ+",
                       "step_label": "パラメータ+ Lv3", "cost": 70, "variant": same_variant}}),
            (("特別指導",), "実行する", (14, 18),
             {"best": {"kind": "confirm_customize", "target": "トークタイム+", "option": "パラメータ+",
                       "cost": 70, "variant": same_variant}}),
            (("をカスタマイズしました",), "トークタイム+をカスタマイズしました", (10, 15),
             {"best": {"kind": "ack_custom_receipt", "target": "トークタイム+", "cost": 70, "balance": 85}}),
        ):
            tag = produce._consult_training_progress_tag(rec, st)
            assert tag is not None
            lc = produce._clean(lbl)
            stuck3_strict.append(("consult", (*cues, f"training:{tag}"), lc, pt))
            stuck3_coarse.append(("consult", f"{lc}@{tag}", pt))
    assert produce._detect_action_loop(stuck3_strict, stuck3_coarse) == "3-step"


def test_training_custom_receipt_resume_after_stopped_ack_event(tmp_path):
    """Run #6 W9 regression: resuming while parked on `トークタイム+をカスタマイズしました`
    after a pre-tap stop on `ack_custom_receipt` (which logged `planned_tap` + `reason`)
    must ignore the unexecuted stop event, verify the receipt against the preceding
    `confirm_customize`, and plan tapping the receipt overlay cleanly."""
    from gk.agent import campaign_state, produce_guard, training_debit

    run_id = "20261223-081438-synthetic-receipt-resume"
    lv3_variant = {
        "effects": [{"kind": "value", "line": "パラメータ+38", "to": "パラメータ+68"}],
        "source": "master",
        "picks": ["パラメータ+ Lv3"],
        "pick_counts": [3, 0, 0],
    }
    st = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=85,
        stats={"vo": 482, "da": 596, "vi": 799},
        deck=["アドリブ", "トークタイム+", "スポットライト+"],
        items=["包まれるやさしさ"],
        drinks=["フレッシュビネガー"],
        custom_cards={"トークタイム+": lv3_variant},
        custom_card_slots={"トークタイム+": [2, 6]},
        custom_receipts={"トークタイム+": {"variant": lv3_variant, "slot": [2, 6], "copies": 1}},
        tokubetsu_customize_count=2,
        status="stopped",
    )
    st.campaign_origin = run_id
    st.history = [
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "p_points": 235,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8427]},
        },
        {
            "week": 9,
            "screen": "week_schedule",
            "dry_run": False,
            "p_points": 235,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特別指導", "point": [0.5009, 0.7818]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 155,
            "recommendation": {"best": {
                "kind": "tap_customize_confirm",
                "target": "トークタイム+",
                "option": "パラメータ+",
                "step_label": "パラメータ+ Lv3",
                "cost": 70,
                "variant": lv3_variant,
                "automatic_preview": True,
            }},
            "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 155,
            "recommendation": {"best": {
                "kind": "confirm_customize",
                "target": "トークタイム+",
                "option": "パラメータ+",
                "cost": 70,
                "variant": lv3_variant,
                "automatic_preview": True,
            }},
            "planned_tap": {"label": "実行する", "point": [0.6972, 0.90625]},
        },
        {
            "week": 9,
            "screen": "consult",
            "dry_run": False,
            "p_points": 85,
            "recommendation": {"best": {
                "kind": "ack_custom_receipt",
                "target": "トークタイム+",
                "cost": 70,
                "balance": 85,
                "reason": "training completed",
            }},
            "planned_tap": {"label": "トークタイム+をカスタマイズしました", "point": [0.49445, 0.7724]},
            "reason": "Repeated 3-step sequence ending at 「トークタイム+をカスタマイズしました」",
        },
    ]
    produce.save_run(tmp_path, st)

    receipt_view = View.parse({
        "ts": 100.0,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "特別指導", "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基準 300", "state": "secondary"},
            {"kind": "button", "box": [0.6667, 0.6281, 0.2741, 0.0708], "text": "集中追加", "state": "secondary"},
            {"kind": "text", "box": [0.45, 0.0385, 0.15, 0.0292], "text": "45/45"},
            {"kind": "text", "box": [0.5074, 0.0698, 0.1056, 0.0344], "text": "155"},
            {"kind": "text", "box": [0.1685, 0.7583, 0.65, 0.026], "text": "トークタイム+をカスタマイズしました"},
            {"kind": "tile", "box": [0.3407, 0.4177, 0.3204, 0.2031], "class": "card", "text": "トークタイム"},
        ],
    })
    assert training_debit.success(receipt_view) is True

    resumed = produce.ProduceState(run_id="20261223-082000-resumed", dry_run=False)
    campaign_state.restore(tmp_path, resumed, expected_id=run_id)
    report = training_debit.collect(receipt_view, resumed)
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "トークタイム+をカスタマイズしました"
    assert report["recommendation"]["best"]["kind"] == "ack_custom_receipt"
    assert report["recommendation"]["best"]["target"] == "トークタイム+"
    assert report["recommendation"]["best"]["balance"] == 85
    assert resumed.p_points == 85

    guard = produce_guard.ProduceGuard()
    el = produce._el_for_planned_tap(receipt_view, report["planned_tap"])
    assert guard.check_tap(receipt_view, el, report["planned_tap"]["reason"])["decision"] == "allow"


def test_passive_memory_trigger_toast_with_thumbnail_waits_as_popup_reward():
    """Run #6 post-Midterm steps 40-44 passive memory-effect toasts with an enclosed thumbnail
    tile must classify as `popup_reward` and return `wait_reward_transition`, never `event_choice`."""
    step_44 = View.parse({
        "ts": 1798014825.31,
        "size": [540, 960],
        "elements": [
            {"kind": "text", "box": [0.2407, 0.3417, 0.1185, 0.0177], "text": "【高難易度】"},
            {"kind": "text", "box": [0.2296, 0.3594, 0.5944, 0.0177], "text": "スキルカード得時、所持スキルカードが17枚以上の場合、"},
            {"kind": "text", "box": [0.2463, 0.3781, 0.2333, 0.0187], "text": "+ピジュアル上昇+15"},
            {"kind": "button", "box": [0.037, 0.4437, 0.6296, 0.0938], "text": "アクティブスキルカード獲 得時、ダンス上昇+2", "state": "secondary"},
            {"kind": "text", "box": [0.2389, 0.5448, 0.1204, 0.0198], "text": "【高難易度】"},
            {"kind": "button", "box": [0.037, 0.6479, 0.6315, 0.0938], "text": "メンタルスキルカード獲得 時、 ビジュアル上昇+2", "state": "secondary"},
            {"kind": "tile", "box": [0.0593, 0.4656, 0.0889, 0.05], "class": "card", "text": ""},
        ],
    })
    rep = produce.scout_scene(step_44)
    assert rep["screen"] == "popup_reward"
    assert rep["planned_tap"] is None
    assert rep["recommendation"]["action"] == "wait_reward_transition"
    assert rep["recommendation"]["reason"] == "passive P-item trigger toast"


def test_legend_confirm_modal_after_wait_and_campaign_resume(tmp_path: Path):
    """Run #6 Week 10 regression: intervening wait_legend frames (or restart into prior_history)
    between confirm_card and レジェンドスキルカード獲得確認 must still verify 最高傑作 and plan 決定."""
    from gk.agent import campaign_state, legend_reward, produce_guard

    modal_payload = {
        "ts": 1798016042.0,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0, 0.0219, 0.3944, 0.0437], "text": "SELECT 獲得", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.1667, 0.7667, 0.049], "text": "レジェンドスキルカード獲得確認", "state": "dim"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.3519, 0.0583], "text": "決定", "state": "primary"},
            {"kind": "text", "box": [0.2611, 0.0792, 0.1796, 0.0344], "text": "最高傑作"},
            {"kind": "text", "box": [0.0722, 0.3083, 0.2593, 0.024], "text": "獲得しますか？"},
            {"kind": "text", "box": [0.2815, 0.3948, 0.1741, 0.0292], "text": "最高傑作"},
            {"kind": "text", "box": [0.2815, 0.6583, 0.1426, 0.025], "text": "重複不可"},
            {"kind": "text", "box": [0.0778, 0.7177, 0.8037, 0.0208], "text": "レェンドスキルカード所持可能枚数 あと1枚"},
            {"kind": "tile", "box": [0.0944, 0.3958, 0.1778, 0.099], "class": "card", "text": "最高傑作"},
            {"kind": "tile", "box": [0.0481, 0.0865, 0.2019, 0.0802], "class": "card", "text": "最高傑作"},
        ],
    }
    modal_view = View.parse(modal_payload)
    guard = produce_guard.ProduceGuard()

    run_id = "20261223-085143-初-legend-葛城リーリヤ_Agitato_"
    st = produce.ProduceState(
        run_id=run_id,
        campaign_origin=run_id,
        idol="葛城リーリヤ【Agitato】",
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=10,
        midterm_result={"midterm_score": 45012, "midterm_rank": 1},
        dry_run=False,
        status="stopped",
    )
    st.history = [
        {
            "week": 10,
            "screen": "card_pick",
            "dry_run": False,
            "recommendation": {"action": "select_card", "legend": True, "pick": "最高傑作"},
            "planned_tap": {"label": "最高傑作", "point": [0.38705, 0.37295]},
        },
        {
            "week": 10,
            "screen": "card_pick",
            "dry_run": False,
            "recommendation": {"action": "confirm_card", "legend": True, "pick": "最高傑作"},
            "planned_tap": {"label": "獲得", "point": [0.5629, 0.90625]},
        },
        {
            "week": 10,
            "screen": "card_pick",
            "dry_run": False,
            "recommendation": {"action": "wait_legend", "reason": "preview does not match calculated Legend card"},
            "planned_tap": None,
        },
        {
            "week": 10,
            "screen": "setup_modal",
            "dry_run": False,
            "recommendation": {"action": "wait_legend", "reason": "unverified Legend acquisition confirmation"},
            "planned_tap": None,
        },
    ]

    # 1. Same-run confirmation after intervening wait_legend frames plans 決定 and passes ProduceGuard.
    rep = produce.scout_scene(modal_view, st, deals=8, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"] == {
        "action": "receive_legend",
        "pick": "最高傑作",
        "modal": legend_reward.MODAL,
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "決定"
    el = produce._el_for_planned_tap(modal_view, rep["planned_tap"])
    assert guard.check_tap(modal_view, el, rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Clean resume across restart via campaign_state.restore + produce_play entry gate.
    produce.save_run(tmp_path, st)
    resumed = produce.ProduceState(
        run_id="20261223-090000-resumed",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
    )
    campaign_state.restore(tmp_path, resumed, expected_id=run_id)
    assert legend_reward.verify_pending_confirm(modal_view, resumed) is True
    assert produce._campaign_week_matches(modal_view, "verified_legend_confirm_modal", resumed) is True
    rep_resumed = produce.scout_scene(modal_view, resumed, deals=8, guard=guard)
    assert rep_resumed["recommendation"]["action"] == "receive_legend"
    assert rep_resumed["planned_tap"]["label"] == "決定"

    fake_run = FakeProduceRun(
        [modal_view],
        args={"dry_run": "1", "resume_campaign": run_id, "idol": "葛城リーリヤ【Agitato】"},
        data_dir=tmp_path,
    )
    assert asyncio.run(produce.produce_play(fake_run)) == "dry_run: matching campaign checkpoint"

    # 3. Safety checks preserved: mismatched card, missing キャンセル, or non-transparent intervening screen.
    wrong_card_payload = {
        **modal_payload,
        "elements": [
            {**e, "text": "天下無双"} if e.get("text") == "最高傑作" and e["box"][1] > 0.2 else e
            for e in modal_payload["elements"]
        ],
    }
    wrong_card_view = View.parse(wrong_card_payload)
    assert legend_reward.verify_pending_confirm(wrong_card_view, resumed) is False
    assert produce.scout_scene(wrong_card_view, resumed, deals=8, guard=guard)["planned_tap"] is None

    no_cancel_view = View.parse({
        **modal_payload,
        "elements": [e for e in modal_payload["elements"] if e.get("text") != "キャンセル"],
    })
    assert legend_reward.verify_pending_confirm(no_cancel_view, resumed) is False
    assert produce.scout_scene(no_cancel_view, resumed, deals=8, guard=guard)["planned_tap"] is None

    broken_st = produce.ProduceState.from_dict(resumed.to_dict())
    broken_st.prior_history = list(resumed.prior_history) + [
        {"week": 10, "screen": "week_schedule", "dry_run": False, "planned_tap": None}
    ]
    assert legend_reward.verify_pending_confirm(modal_view, broken_st) is False
    assert produce.scout_scene(modal_view, broken_st, deals=8, guard=guard)["planned_tap"] is None


def test_consult_delete_pick_missing_plus_badge_selects_unique_tile_and_verifies_preview():
    """Live regression (Run #6 W17 `20261223-090045` step 240-243):
    When perception drops the small `+` badge on a `delete_pick` grid tile (e.g. an icon overlaps
    `+` on `至高のエンタメ+`), `plan_delete` must still tap the unique base-name tile to open the
    top detail preview when only the `+` copy is in the deck, while strictly verifying exact
    `至高のエンタメ+` on the preview before `confirm_delete` ever taps `削除`. Also verifies
    OCR-prefixed `くキャンセル` is matched by `shop_target.cancel` when cancelling.
    """
    guard = produce.ProduceGuard()

    def _w17_delete_view(*, preview_title: str | None = None, ts: float = 1798017692.6) -> View:
        return _view(
            _el("button", "区削除", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
            _el("button", "くキャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5185, 0.875, 0.3556, 0.0625, state="primary" if preview_title else "dim"),
            _el("button", "125", 0.6, 0.925, 0.1926, 0.025, state="dim"),
            _el("text", preview_title or "スキルカードが選択されていません", 0.2315, 0.175, 0.5407, 0.024),
            _el("badge", "", 0.6444, 0.3469, 0.0204, 0.0115),
            _el("badge", "", 0.237, 0.4615, 0.0204, 0.0115),
            _el("badge", "", 0.4407, 0.4615, 0.0204, 0.0115),
            _el("tile", "トークタイム", 0.5185, 0.3104, 0.1648, 0.0938),
            _el("tile", "魅惑のパフォーマンス", 0.113, 0.426, 0.1648, 0.0927),
            _el("tile", "成就", 0.313, 0.426, 0.1667, 0.0927),
            _el("tile", "至高のエンタメ", 0.7241, 0.426, 0.1648, 0.0917),
            ts=ts,
        )

    st = produce.ProduceState(
        run_id="t-w17-delete-missing-badge",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=140,
        deck=["トークタイム+", "魅惑のパフォーマンス+", "成就+", "至高のエンタメ+"],
        dry_run=False,
        campaign_origin="20261223-090045-初-legend-葛城リーリヤ_Agitato_",
    )
    st.consult_delete_request = {
        "kind": "delete",
        "target": "至高のエンタメ+",
        "price": 125,
        "delta_vs_base": 1192.875,
    }

    # 1. Tile phase with missing `+` badge selects the unique `至高のエンタメ` tile to preview it.
    v_tile = _w17_delete_view()
    rep_sel = produce.scout_scene(v_tile, st, guard=guard)
    assert rep_sel["screen"] == "delete_pick"
    assert rep_sel["recommendation"]["action"] == "select_delete"
    assert rep_sel["recommendation"]["delete"] == "至高のエンタメ+"
    assert rep_sel["planned_tap"] is not None
    assert rep_sel["planned_tap"]["label"] == "至高のエンタメ"
    el_sel = produce._el_for_planned_tap(v_tile, rep_sel["planned_tap"])
    assert guard.check_tap(v_tile, el_sel, rep_sel["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Preview phase with exact `至高のエンタメ+` title confirms deletion.
    v_ok = _w17_delete_view(preview_title="至高のエンタメ+", ts=1798017695.0)
    rep_ok = produce.scout_scene(v_ok, st, guard=guard)
    assert rep_ok["recommendation"] == {"action": "confirm_delete", "delete": "至高のエンタメ+"}
    assert rep_ok["planned_tap"]["label"] == "削除"

    # 3. Preview phase with un-upgraded `至高のエンタメ` title refuses to confirm and cancels via `くキャンセル`.
    v_wrong = _w17_delete_view(preview_title="至高のエンタメ", ts=1798017696.0)
    rep_wrong = produce.scout_scene(v_wrong, st, guard=guard)
    assert rep_wrong["recommendation"]["action"] == "cancel_delete"
    assert rep_wrong["planned_tap"] is not None
    assert rep_wrong["planned_tap"]["label"] == "くキャンセル"

    # 4. Ambiguous deck owning both `至高のエンタメ` and `至高のエンタメ+` does not guess without a badge.
    st_amb = produce.ProduceState.from_dict(st.to_dict())
    st_amb.deck.append("至高のエンタメ")
    st_amb.consult_delete_request = {
        "kind": "delete",
        "target": "至高のエンタメ+",
        "price": 125,
        "delta_vs_base": 1192.875,
    }
    rep_wait = produce.scout_scene(v_tile, st_amb, guard=guard)
    assert rep_wait["recommendation"]["action"] == "wait_delete"
    assert rep_wait["planned_tap"] is None
    rep_cancel = produce.scout_scene(v_tile, st_amb, guard=guard)
    assert rep_cancel["recommendation"]["action"] == "cancel_delete"
    assert rep_cancel["recommendation"]["missing_target"] is True
    assert rep_cancel["planned_tap"]["label"] == "くキャンセル"


def test_w17_delete_confirm_modal_ocr_drop_and_clean_resume(tmp_path: Path):
    """Live regression (Run #6 W17 `20261223-092929` step 3, `seq=59370`):
    1. `_verified_delete_receipt` verifies the `スキルカード削除` confirmation modal when OCR drops
       a character from the card title (`至高のエタメ+` for `至高のエンタメ+`) only when the unique
       modal card tile (`至高のエンタメ`), its `+` badge, the printed `+` suffix, name-based master
       resolution, and exact debit (`140 -> 15`, `-125P`) all agree; strict negative guards reject
       missing `+`, missing badge, mismatched tile, or wrong debit.
    2. `produce_play(..., resume_campaign=...)` parked on that `スキルカード削除` modal cleanly
       restores the verified paid deletion and confirms `削除` (`ProduceGuard -> allow`) instead of
       stopping with `expected an in-Produce map or reward` or cancelling.
    """
    from copy import deepcopy

    def _w17_delete_modal(
        *,
        title: str = "至高のエタメ+",
        tile_name: str = "至高のエンタメ",
        with_badge: bool = True,
        after_p: str = "15",
        ts: float = 1798018302.9,
    ) -> View:
        els = [
            _el("button", "削除", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("button", "スキルカード削除", 0.037, 0.4281, 0.7667, 0.049, state="dim"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", "至高のエンタメ+", 0.2611, 0.0781, 0.3259, 0.0333),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", 0.0704, 0.5052, 0.787, 0.0208),
            _el("text", title, 0.2815, 0.5604, 0.3185, 0.0281),
            _el("text", "集中消費2", 0.3426, 0.5969, 0.1741, 0.0281),
            _el("text", "次のターン、スキルカードを引く", 0.3093, 0.6271, 0.537, 0.024),
            _el("text", "140", 0.4315, 0.7823, 0.0889, 0.026),
            _el("text", "→", 0.5481, 0.7854, 0.05, 0.0208),
            _el("text", after_p, 0.6556, 0.7823, 0.0593, 0.025),
            _el("tile", "至高のエンタメ", 0.05, 0.0854, 0.2, 0.1125),
            _el("tile", tile_name, 0.0944, 0.5604, 0.1778, 0.1),
        ]
        if with_badge:
            els.append(_el("badge", "", 0.2315, 0.6, 0.0204, 0.0115))
        return _view(*els, ts=ts)

    target = "至高のエンタメ+"
    st = produce.ProduceState(
        run_id="t-w17-delete-confirm-ocr-drop",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=140,
        consult_delete_count=1,
        deck=["ステップの基本", target],
        dry_run=False,
        consult_delete_request={"kind": "delete", "target": target, "price": 125},
    )

    # 1. Exact live OCR drop + tile + badge + exact debit verifies.
    modal = _w17_delete_modal()
    assert produce._verified_delete_receipt(modal, target, st, "削除") == 125

    # Strict negative guards:
    assert produce._verified_delete_receipt(_w17_delete_modal(title="至高のエタメ"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_delete_modal(with_badge=False), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_delete_modal(tile_name="立ち位置チェック"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_delete_modal(after_p="20"), target, st, "削除") is None

    st_base = produce.ProduceState.from_dict(st.to_dict())
    st_base.deck = ["ステップの基本", "至高のエンタメ"]
    st_base.consult_delete_request = {"kind": "delete", "target": "至高のエンタメ", "price": 125}
    assert produce._verified_delete_receipt(modal, "至高のエンタメ", st_base, "削除") is None
    assert produce._verified_delete_receipt(
        _w17_delete_modal(title="至高のエタメ", with_badge=True), "至高のエンタメ", st_base, "削除"
    ) is None

    # 2. Clean `resume_campaign` while parked on the `スキルカード削除` modal.
    origin_id = "20261223-092929-初-legend-葛城リーリヤ_Agitato_"
    origin = produce.ProduceState(
        run_id=origin_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=17,
        p_points=140,
        consult_delete_count=1,
        deck=["ステップの基本", target],
        campaign_origin=origin_id,
        started_at=100.0,
        updated_at=200.0,
        history=[
            {
                "ts": 150.0,
                "week": 17,
                "p_points": 140,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": target, "price": 125, "delta_vs_base": 1192.875}},
                "planned_tap": {"label": "削除 125"},
            },
            {
                "ts": 155.0,
                "week": 17,
                "p_points": 140,
                "screen": "delete_pick",
                "recommendation": {"action": "wait_delete", "target": target},
                "planned_tap": None,
            },
            {
                "ts": 160.0,
                "week": 17,
                "p_points": 140,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": target, "price": 125},
                "planned_tap": {"label": "至高のエンタメ"},
            },
            {
                "ts": 170.0,
                "week": 17,
                "p_points": 140,
                "screen": "delete_pick",
                "recommendation": {"action": "confirm_delete", "delete": target},
                "planned_tap": {"label": "削除"},
            },
            {
                "ts": 180.0,
                "week": 17,
                "p_points": 140,
                "screen": "setup_modal",
                "recommendation": {"action": "stop_unverified_delete", "reason": "Unverified card deletion target or debit"},
                "planned_tap": None,
            },
        ],
    )
    (produce.runs_dir(tmp_path) / f"{origin_id}.json").write_text(
        json.dumps(origin.to_dict(), ensure_ascii=False), encoding="utf-8"
    )

    m1 = _w17_delete_modal(ts=1798018302.9)
    m2 = deepcopy(m1)
    m2.ts = m1.ts + 1.5

    class _FakeRun:
        def __init__(self, scenes, args):
            self.scenes = list(scenes)
            self.args = args
            self.taps = []
            self.steps = []
            self.service = type("Svc", (), {"cfg": type("Cfg", (), {"data": tmp_path})()})()

        async def scene(self, pred=None, what="", timeout=10):
            while self.scenes:
                v = self.scenes.pop(0)
                if pred is None or pred(v):
                    return v
            raise StopAsyncIteration(what)

        async def tap(self, target_el, reason="", **kw):
            self.taps.append((target_el, reason, kw))

        async def step(self, msg):
            self.steps.append(msg)

    # 2a. dry_run=1 verifies checkpoint cleanly with zero taps.
    run_dry = _FakeRun(
        [deepcopy(m1), deepcopy(m2)],
        {
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "1",
            "max_steps": "1",
        },
    )
    assert asyncio.run(produce.produce_play(run_dry)) == "dry_run: matching campaign checkpoint"
    assert run_dry.taps == []

    # 2b. dry_run=0 enters cleanly, verifies `至高のエンタメ+` + `140 -> 15`, and taps `削除`.
    run_live = _FakeRun(
        [deepcopy(m1), deepcopy(m2)],
        {
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "1",
        },
    )
    out_live = asyncio.run(produce.produce_play(run_live))
    assert "stopped safely" not in out_live
    assert len(run_live.taps) == 1
    assert run_live.taps[0][0].text == "削除"
    assert "至高のエンタメ+" in run_live.taps[0][1]


def test_consult_selected_target_waits_for_detail_transition_before_marking_bought():
    """Run #6 W13 regression: tapping a 相談 shelf item must wait 1-2 frames for 交換する to turn primary."""
    def _consult_view(ts: float, *, selected: bool) -> produce.View:
        els = [
            _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
            _el("button", "85", 0.389, 0.073, 0.222, 0.033, state="dim"),
            _el("tile", "覚醒", 0.519, 0.376, 0.178, 0.099),
            _el("text", "38", 0.580, 0.484, 0.056, 0.020),
            _el("tile", "ミックススムージー", 0.304, 0.521, 0.178, 0.099),
            _el("text", "75", 0.365, 0.629, 0.056, 0.020),
            _el("button", "交換する", 0.335, 0.819, 0.332, 0.058, state="primary" if selected else "dim"),
            _el("button", "終了", 0.785, 0.817, 0.215, 0.062, state="secondary"),
        ]
        if selected:
            els.append(_el("text", "ミックススムージー", 0.285, 0.137, 0.260, 0.028))
        return produce.View(els, ts)

    v0 = _consult_view(100.0, selected=False)
    cs = produce.parse_consult_screen(v0)
    drink = next(d for d in cs.drinks if d.name == "ミックススムージー")
    slot = produce._slot_key(drink.point)

    # 1. One-frame transition delay: first dim frame waits; next primary frame taps 交換する.
    st = produce.ProduceState(run_id="t-consult-wait", plan="ロジック", week=13, p_points=85)
    st.consult_selected_target = {
        "kind": "buy_drink",
        "target": "ミックススムージー",
        "slot": slot,
        "price": 75,
        "ts": 100.0,
        "wait_frames": 0,
    }
    rep1 = produce.scout_scene(_consult_view(100.2, selected=False), st, deals=4)
    assert rep1["recommendation"]["action"] == "wait_shop_transition"
    assert rep1["planned_tap"] is None
    assert st.consult_selected_target is not None
    assert st.consult_selected_target["wait_frames"] == 1
    assert list(slot) not in st.consult_bought_slots

    rep2 = produce.scout_scene(_consult_view(100.4, selected=True), st, deals=4)
    assert rep2["recommendation"]["best"]["kind"] == "tap_exchange"
    assert rep2["planned_tap"]["label"] == "交換する"

    # 2. Genuinely unselectable/sold-out tile: waits 2 frames, then marks bought on frame 3 and re-plans.
    st2 = produce.ProduceState(run_id="t-consult-sold", plan="ロジック", week=13, p_points=85)
    st2.consult_selected_target = {
        "kind": "buy_drink",
        "target": "ミックススムージー",
        "slot": slot,
        "price": 75,
        "ts": 200.0,
        "wait_frames": 0,
    }
    for idx, ts in enumerate((200.2, 200.4), start=1):
        rep_w = produce.scout_scene(_consult_view(ts, selected=False), st2, deals=4)
        assert rep_w["recommendation"]["action"] == "wait_shop_transition"
        assert rep_w["planned_tap"] is None
        assert st2.consult_selected_target["wait_frames"] == idx
        assert list(slot) not in st2.consult_bought_slots

    rep3 = produce.scout_scene(_consult_view(200.6, selected=False), st2, deals=4)
    assert rep3["recommendation"].get("action") != "wait_shop_transition"
    assert st2.consult_selected_target is None
    assert list(slot) in st2.consult_bought_slots

    # 3. Stale timestamp (> 2.5s after tap): does not wait further, marks bought immediately.
    st3 = produce.ProduceState(run_id="t-consult-stale", plan="ロジック", week=13, p_points=85)
    st3.consult_selected_target = {
        "kind": "buy_drink",
        "target": "ミックススムージー",
        "slot": slot,
        "price": 75,
        "ts": 300.0,
        "wait_frames": 0,
    }
    rep_stale = produce.scout_scene(_consult_view(303.0, selected=False), st3, deals=4)
    assert rep_stale["recommendation"].get("action") != "wait_shop_transition"
    assert st3.consult_selected_target is None
    assert list(slot) in st3.consult_bought_slots


def test_resume_campaign_mid_consult_hub_verification(tmp_path: Path, monkeypatch):
    """Mid-`相談` parked hub resumes cleanly with replayed shop bookkeeping and fails closed on mismatches."""
    from gk.agent import terminal

    idol = "葛城リーリヤ【Agitato】"
    run_id = "20261223-115836-初-legend-葛城リーリヤ_Agitato_"

    def _base_history() -> list[dict]:
        return [
            {
                "step": 236,
                "ts": 100.0,
                "week": 17,
                "screen": "week_schedule",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 700,
                "recommendation": {"kind": "confirm_selected", "label": "相談"},
                "planned_tap": {"label": "相談", "point": [0.39, 0.83], "reason": "confirm schedule action (相談, 2nd tap)"},
            },
            {
                "step": 247,
                "ts": 110.0,
                "week": 17,
                "screen": "setup_modal",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 700,
                "recommendation": {"action": "confirm_delete_payment", "modal": "スキルカード削除確認", "delete": "深呼吸+", "delete_cost": 100},
                "planned_tap": {"label": "削除", "point": [0.70, 0.90], "reason": "confirm matched shop deletion 深呼吸+"},
            },
            {
                "step": 249,
                "ts": 112.0,
                "week": 17,
                "screen": "popup_reward",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 600,
                "recommendation": {"action": "dismiss_popup", "cues": ["を削除しました"]},
                "planned_tap": {"label": "深呼吸+を削除しました", "point": [0.50, 0.68], "reason": "dismiss reward popup (を削除しました)"},
            },
            {
                "step": 253,
                "ts": 120.0,
                "week": 17,
                "screen": "consult",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 600,
                "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "鳴り止まない拍手+", "slot": [8, 4], "price": 150}},
                "planned_tap": {"label": "交換", "point": [0.70, 0.91], "reason": "confirm 相談 P-point exchange (鳴り止まない拍手+)"},
            },
            {
                "step": 262,
                "ts": 130.0,
                "week": 17,
                "screen": "upgrade_pick",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 450,
                "recommendation": {"action": "cancel_upgrade"},
                "planned_tap": {"label": "キャンセル", "point": [0.25, 0.85], "reason": "cancel unverified upgrade"},
            },
            {
                "step": 283,
                "ts": 140.0,
                "week": 17,
                "screen": "consult",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 188,
                "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "軽い足取り+", "slot": [2, 4], "price": 70}},
                "planned_tap": {"label": "交換", "point": [0.70, 0.91], "reason": "confirm 相談 P-point exchange (軽い足取り+)"},
            },
            {
                "step": 285,
                "ts": 145.0,
                "week": 17,
                "screen": "popup_reward",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 118,
                "recommendation": {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "軽い足取り+"},
                "planned_tap": {"label": "軽い足取り+", "point": [0.51, 0.68], "reason": "acknowledge confirmed 相談 card 軽い足取り+"},
            },
            {
                "step": 289,
                "ts": 150.0,
                "week": 17,
                "screen": "consult",
                "stamina": 11,
                "max_stamina": 45,
                "p_points": 118,
                "recommendation": {"action": "wait_shop", "reason": "campaign forecast unavailable: unresolved trained card"},
                "planned_tap": None,
            },
        ]

    def _write_checkpoint(base: Path, *, history: list[dict], week: int = 17, p_points: int = 118, stamina: int = 11) -> str:
        st = produce.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol=idol,
            plan="センス",
            dry_run=False,
            status="stopped",
            week=week,
            total_weeks=18,
            stamina=stamina,
            max_stamina=45,
            p_points=p_points,
            stats={"vo": 1063, "da": 1971, "vi": 1971},
            deck=["ステップの基本", "軽い足取り+", "鳴り止まない拍手+"],
            drinks=["ブーストエキス", "スタミナ爆発ドリンク", "初星スペシャル青汁"],
            consult_upgrade_count=0,
            consult_delete_count=1,
            campaign_origin=run_id,
            started_at=90.0,
            updated_at=150.0,
        )
        st.history = history
        produce.save_run(base, st)
        return run_id

    def _hub(
        ts: float,
        *,
        p_points: int = 118,
        stamina: str = "11/45",
        upgrade_cost: int = 100,
        delete_text: str = "区 削除 交换済 次125",
        delete_state: str = "dim",
        dangerous: bool = False,
    ) -> produce.View:
        els = [
            _el("button", "相談", 0.044, 0.019, 0.222, 0.092, state="secondary"),
            _el("button", "審查基准 950", 0.733, 0.019, 0.222, 0.092, state="secondary"),
            _el("text", stamina, 0.450, 0.040, 0.150, 0.029),
            _el("button", str(p_points), 0.389, 0.073, 0.222, 0.033, state="dim"),
            _el("text", "Pポイントと交換するものを選んでください", 0.169, 0.229, 0.665, 0.024),
            _el("tile", "アイドル宣言", 0.519, 0.376, 0.178, 0.100),
            _el("button", "110", 0.511, 0.482, 0.193, 0.025, state="secondary"),
            _el("button", f"強化 {upgrade_cost}", 0.074, 0.729, 0.413, 0.056, state="primary"),
            _el("button", delete_text, 0.513, 0.729, 0.413, 0.056, state=delete_state),
            _el("button", "交換する", 0.333, 0.817, 0.335, 0.063, state="dim"),
            _el("button", "終了", 0.785, 0.817, 0.215, 0.063, state="secondary"),
        ]
        if dangerous:
            els.append(_el("dialog", "+", 0.05, 0.20, 0.90, 0.60))
            els.append(_el("text", "ジュエルを消費しますか", 0.15, 0.40, 0.70, 0.05))
        return produce.View(els, ts)

    monkeypatch.setattr(terminal, "shop", lambda *a, **kw: ([], {}, []))

    # 1. Exact Run #7 W17 parked mid-相談: dry_run=1 succeeds with matching campaign checkpoint.
    d_ok = tmp_path / "ok"
    _write_checkpoint(d_ok, history=_base_history())
    run_dry = FakeProduceRun(
        [_hub(200.0), _hub(201.0)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_ok,
    )
    assert asyncio.run(produce.produce_play(run_dry)) == "dry_run: matching campaign checkpoint"
    assert run_dry.taps == []

    # 2. Live resume (dry_run=0) restores consult_bought_slots, consult_skip_actions, and delete/upgrade counts.
    seen: list[tuple] = []
    orig_scout = produce.scout_scene

    def _spy(view, state, **kwargs):
        seen.append((
            state.p_points,
            state.stamina,
            state.max_stamina,
            state.consult_delete_count,
            state.consult_upgrade_count,
            list(state.consult_bought_slots),
            set(state.consult_skip_actions),
        ))
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(produce, "scout_scene", _spy)
    run_live = FakeProduceRun(
        [_hub(202.0), _hub(203.0)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "0", "max_steps": "1"},
        data_dir=d_ok,
    )
    out_live = asyncio.run(produce.produce_play(run_live))
    assert "reached max_steps=1" in out_live
    assert seen[0] == (118, 11, 45, 1, 0, [[8, 4], [2, 4]], {"upgrade"})

    # 3. Negative safety checks: all must fail closed with zero taps.
    # (a) Mismatched P-points.
    run_bad_pp = FakeProduceRun(
        [_hub(210.0, p_points=120), _hub(211.0, p_points=120)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_ok,
    )
    assert asyncio.run(produce.produce_play(run_bad_pp)).startswith("stopped safely: untouched shop verification failed")
    assert run_bad_pp.taps == []

    # (b) Mismatched stamina.
    run_bad_hp = FakeProduceRun(
        [_hub(212.0, stamina="15/45"), _hub(213.0, stamina="15/45")],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_ok,
    )
    assert asyncio.run(produce.produce_play(run_bad_hp)).startswith("stopped safely: untouched shop verification failed")
    assert run_bad_hp.taps == []

    # (c) Upgrade cost disagrees with checkpoint consult_upgrade_count=0 (expected 100, saw 125).
    run_bad_cost = FakeProduceRun(
        [_hub(214.0, upgrade_cost=125), _hub(215.0, upgrade_cost=125)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_ok,
    )
    assert asyncio.run(produce.produce_play(run_bad_cost)).startswith("stopped safely: untouched shop verification failed")
    assert run_bad_cost.taps == []

    # (d) Wrong week in checkpoint history.
    d_week = tmp_path / "bad_week"
    _write_checkpoint(d_week, history=_base_history(), week=16)
    run_bad_week = FakeProduceRun(
        [_hub(216.0), _hub(217.0)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_week,
    )
    assert asyncio.run(produce.produce_play(run_bad_week)).startswith("stopped safely: untouched shop verification failed")
    assert run_bad_week.taps == []

    # (e) Non-consult last tap (already exited 相談 via confirm_exit).
    d_exited = tmp_path / "exited"
    exited_hist = _base_history()[:-1] + [
        {
            "step": 286,
            "ts": 146.0,
            "week": 17,
            "screen": "consult",
            "stamina": 11,
            "max_stamina": 45,
            "p_points": 118,
            "recommendation": {"best": {"kind": "confirm_exit"}},
            "planned_tap": {"label": "終了", "point": [0.70, 0.90], "reason": "confirm exit 相談"},
        }
    ]
    _write_checkpoint(d_exited, history=exited_hist)
    run_exited = FakeProduceRun(
        [_hub(218.0), _hub(219.0)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_exited,
    )
    assert asyncio.run(produce.produce_play(run_exited)).startswith("stopped safely: untouched shop verification failed")
    assert run_exited.taps == []

    # (f) Dangerous screen on second observation.
    run_danger = FakeProduceRun(
        [_hub(220.0), _hub(221.0, dangerous=True)],
        args={"idol": idol, "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "dry_run": "1", "max_steps": "1"},
        data_dir=d_ok,
    )
    assert asyncio.run(produce.produce_play(run_danger)).startswith("stopped safely: untouched shop verification failed")
    assert run_danger.taps == []


def test_benign_repeat_bare_tap_result_advance_grace():
    """Wave 32C Bug 1: OCR-clipped bare `TAP` on `result` `advance_result` gets full benign grace."""
    assert produce._is_benign_advance_repeat_label("TAP", screen="result", rec_action="advance_result") is True
    assert produce._is_benign_advance_repeat_label("tap", screen="result", rec_action="advance_result") is True
    assert produce._is_benign_advance_repeat_label("TAP", screen="week_schedule", rec_action="advance_result") is False
    assert produce._is_benign_advance_repeat_label("TAP", screen="result", rec_action="generate_memory") is False
    assert produce._is_benign_advance_repeat_label("TAP") is False

    # Reproduce Run #7 steps 96-100: 4 bare `TAP` taps in 1.07s must receive grace, not trip 1-step loop.
    strict = [("result", ("result", "res:SS+"), "TAP", (10, 18))] * 4
    coarse = [("result", "TAP@SS+", (10, 18))] * 4
    ts_fast = [1000.0, 1000.38, 1000.73, 1001.07]
    eff, settle, nap_flag = produce._benign_repeat_grace(
        "1-step",
        "TAP",
        strict,
        coarse,
        ts_fast,
        screen="result",
        rec_action="advance_result",
    )
    assert eff is None
    assert settle is True
    assert nap_flag is True

    # Once past the hard cap and elapsed window, loop detection still triggers safely.
    strict_cap = [("result", ("result", "res:SS+"), "TAP", (10, 18))] * produce.BENIGN_REPEAT_HARD_CAP
    coarse_cap = [("result", "TAP@SS+", (10, 18))] * produce.BENIGN_REPEAT_HARD_CAP
    ts_slow = [1000.0 + i * 1.0 for i in range(produce.BENIGN_REPEAT_HARD_CAP)]
    eff_cap, settle_cap, nap_cap = produce._benign_repeat_grace(
        "1-step",
        "TAP",
        strict_cap,
        coarse_cap,
        ts_slow,
        screen="result",
        rec_action="advance_result",
    )
    assert eff_cap == "1-step"
    assert settle_cap is True
    assert nap_cap is False


def test_result_advance_loop_not_done_before_memory_generated(tmp_path: Path, monkeypatch):
    """Wave 32C Bug 1: result advance loop must stop as `stopped` (not `done`) when `produce-memory` has not run."""
    async def _no_nap(_r, _s):
        return None

    monkeypatch.setattr(produce, "nap", _no_nap)
    monkeypatch.setattr(produce, "_apply_post_tap_settle", lambda _r, _s: None)

    def _bare_tap_result(ts: float) -> View:
        return View(
            [
                El("text", (0.20, 0.10, 0.60, 0.05), "プロデュース結果"),
                El("text", (0.35, 0.25, 0.30, 0.08), "SS+"),
                El("text", (0.25, 0.36, 0.50, 0.05), "評価値 17850"),
                El("button", (0.35, 0.88, 0.30, 0.05), "TAP"),
            ],
            ts,
        )

    # Space timestamps by 1.0s so the 8th bare TAP exceeds both BENIGN_REPEAT_STRICT_LIMIT and 4.0s grace.
    scenes = [_bare_tap_result(2000.0 + i * 1.0) for i in range(produce.BENIGN_REPEAT_HARD_CAP + 2)]
    run = FakeProduceRun(
        scenes,
        args={
            "idol": "葛城リーリヤ(Agitato)",
            "scenario": "初",
            "difficulty": "legend",
            "dry_run": "0",
            "memory": "reroll",
            "max_steps": "20",
        },
        data_dir=tmp_path,
    )
    msg = asyncio.run(produce.produce_play(run))
    assert msg.startswith("stopped safely on repeated screen loop"), msg
    # Bare `TAP` got grace for the first 5 repeats before tripping at the 6th (>= 4.0s elapsed).
    assert len(run.taps) >= produce.BENIGN_REPEAT_STRICT_LIMIT - 1

    saved = list((tmp_path / "produce" / "runs").glob("*.json"))
    assert len(saved) == 1
    payload = json.loads(saved[0].read_text())
    assert payload["status"] == "stopped"
    assert payload["memory_generated"] is False
    assert payload["final_rank"] == "SS+"
    assert "before produce-memory completed" in str(payload["history"][-1].get("reason") or "")


def test_parse_week_status_stat_column_does_not_overwrite_da_with_vi():
    """Wave 32C Bug 2: Run #7 W17 HUD OCR must never assign Vi's `1971` to Da."""
    # Case A: Da label present at x=0.50, Da number missed by OCR, Vi=1971 at x=0.70.
    v_missing_da = View(
        [
            El("button", (0.044, 0.019, 0.222, 0.092), "最終まで 1週"),
            El("text", (0.456, 0.040, 0.143, 0.029), "11/45"),
            El("text", (0.480, 0.073, 0.132, 0.033), "700"),
            El("text", (0.25, 0.52, 0.10, 0.03), "1063"),
            El("text", (0.25, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.47, 0.49, 0.06, 0.03), "Da"),
            El("text", (0.45, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.65, 0.52, 0.10, 0.03), "1971"),
            El("text", (0.65, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.23, 0.59, 0.12, 0.02), "20.1%"),
            El("text", (0.43, 0.59, 0.12, 0.02), "24.9%"),
            El("text", (0.63, 0.59, 0.12, 0.02), "30.8%"),
        ],
        10.0,
    )
    ws_a = produce.parse_week_status(v_missing_da)
    assert ws_a.stats == {"vo": 1063, "da": None, "vi": 1971}

    # Updating ProduceState across repeated W17 frames must preserve prior Da=1290, never jump to 1971.
    st = produce.ProduceState(
        run_id="test-w17-da",
        difficulty="legend",
        stats={"vo": 1063, "da": 1290, "vi": 1971},
    )
    st.update_from_week(ws_a)
    st.update_from_week(ws_a)
    assert st.stats == {"vo": 1063, "da": 1290, "vi": 1971}

    # Case B: Da label + merged `1312/3000` (not pure int) + Vi=1971 must never assign 1971 to Da.
    v_merged_da = View(
        [
            El("button", (0.044, 0.019, 0.222, 0.092), "最終まで 1週"),
            El("text", (0.25, 0.52, 0.10, 0.03), "1063"),
            El("text", (0.25, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.47, 0.49, 0.06, 0.03), "Da"),
            El("text", (0.45, 0.53, 0.10, 0.05), "1312/3000"),
            El("text", (0.65, 0.52, 0.10, 0.03), "1971"),
            El("text", (0.65, 0.56, 0.10, 0.02), "/3000"),
        ],
        11.0,
    )
    ws_b = produce.parse_week_status(v_merged_da)
    assert ws_b.stats["vo"] == 1063
    assert ws_b.stats["da"] != 1971
    assert ws_b.stats["vi"] == 1971

    # Case C: Genuinely equal Da=1290 and Vi=1290 in separate columns are both preserved.
    v_equal = View(
        [
            El("button", (0.044, 0.019, 0.222, 0.092), "最終まで 2週"),
            El("text", (0.25, 0.52, 0.10, 0.03), "1025"),
            El("text", (0.25, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.45, 0.52, 0.10, 0.03), "1290"),
            El("text", (0.45, 0.56, 0.10, 0.02), "/3000"),
            El("text", (0.65, 0.52, 0.10, 0.03), "1290"),
            El("text", (0.65, 0.56, 0.10, 0.02), "/3000"),
        ],
        12.0,
    )
    ws_c = produce.parse_week_status(v_equal)
    assert ws_c.stats == {"vo": 1025, "da": 1290, "vi": 1290}

    # Case D: Label-only layout (no `/3000` or `%`) with Da label + missing Da num + Vi label + Vi 1971.
    v_labels_only = View(
        [
            El("button", (0.044, 0.019, 0.222, 0.092), "最終まで 1週"),
            El("text", (0.47, 0.49, 0.06, 0.03), "Da"),
            El("text", (0.67, 0.49, 0.06, 0.03), "Vi"),
            El("text", (0.65, 0.52, 0.10, 0.03), "1971"),
        ],
        13.0,
    )
    ws_d = produce.parse_week_status(v_labels_only)
    assert ws_d.stats["da"] is None
    assert ws_d.stats["vi"] == 1971


def test_p_points_truncation_guard_blocks_50_to_5_on_training_grid(tmp_path: Path):
    """Live Run #8 Week 9 step 289 regression: OCR truncating HUD P-points `50` -> `5`
    must not overwrite `state.p_points` or tap `×終了` when affordable cards lack `Pポイント不足`,
    and `_reread_week_p_points` must re-read the full `50` from the stamina-anchored crop."""
    import numpy as np
    from types import SimpleNamespace

    # 1. `update_from_week` ignores same-week prefix truncation (`50` -> `5`) while keeping legitimate updates.
    st_week = produce.ProduceState(run_id="t-pp-trunc-week", week=9, p_points=50)
    st_week.update_from_week(produce.WeekStatus(week=9, p_points=5))
    assert st_week.p_points == 50
    st_week.update_from_week(produce.WeekStatus(week=10, p_points=5))
    assert st_week.p_points == 5

    # 2. `特別指導` grid with `50` truncated to `5` and non-dim cards lacking `Pポイント不足`.
    def _w9_training_grid(pp_text: str = "5", *, all_insufficient: bool = False, ts: float = 289.0) -> View:
        els = [
            _el("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("text", "29/45", 0.45, 0.052, 0.14, 0.024),
            _el("text", pp_text, 0.54, 0.088, 0.04, 0.022),
            _el("button", "審查基准 500", 0.7333, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("text", "カスタマイズするスキルカードを1つ選んでください", 0.12, 0.28, 0.76, 0.024),
            El("tile", (0.0778, 0.4969, 0.1944, 0.1094), "シュプレヒコール+", tile_class="card"),
            El("tile", (0.2926, 0.4969, 0.1963, 0.1083), "魅惑の視線+", tile_class="card"),
            El("tile", (0.2944, 0.6188, 0.1944, 0.0875), "バズワード+", tile_class="card"),
            _el("text", "Pポイント不足", 0.30, 0.618, 0.18, 0.018),
            _el("text", "カスタマイズ可能スキルカード あと2枚", 0.2463, 0.7854, 0.5111, 0.0177),
            _el("button", "カスタマイズ", 0.3222, 0.8167, 0.3556, 0.0625, state="dim"),
            _el("button", "×終了", 0.7889, 0.8177, 0.2111, 0.0604, state="secondary"),
        ]
        if all_insufficient:
            els.append(_el("text", "Pポイント不足", 0.08, 0.496, 0.18, 0.018))
            els.append(_el("text", "Pポイント不足", 0.295, 0.496, 0.18, 0.018))
        return _view(*els, ts=ts)

    v_trunc = _w9_training_grid("5")
    deck = ["シュプレヒコール+", "魅惑の視線+", "バズワード+"]

    # 2a. With verified `state.p_points = 50`, `scout_scene` rejects `50 -> 5` truncation and waits.
    st_50 = produce.ProduceState(
        run_id="t-pp-trunc-50",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=9,
        p_points=50,
        deck=list(deck),
    )
    rep_50 = produce.scout_scene(v_trunc, st_50, deals=16, guard=ProduceGuard())
    assert st_50.p_points == 50
    assert rep_50["planned_tap"] is None
    assert (rep_50["recommendation"] or {}).get("best", {}).get("kind") == "wait_training_grid"
    assert "truncat" in ((rep_50["recommendation"] or {}).get("best", {}).get("reason") or "")

    # 2b. Even if `state.p_points` was already corrupted to `5` (resumed checkpoint),
    #     non-dim cards without `Pポイント不足` prevent tapping `×終了` (`all verified training prices exceed balance`).
    st_5 = produce.ProduceState(
        run_id="t-pp-trunc-5",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=9,
        p_points=5,
        deck=list(deck),
    )
    rep_5 = produce.scout_scene(v_trunc, st_5, deals=16, guard=ProduceGuard())
    assert rep_5["planned_tap"] is None
    assert (rep_5["recommendation"] or {}).get("best", {}).get("kind") == "wait_training_grid"
    assert "affordable cards" in ((rep_5["recommendation"] or {}).get("best", {}).get("reason") or "")

    # 2c. When every eligible card genuinely has `Pポイント不足` and `p_points == 5`, exit is still allowed.
    v_all_low = _w9_training_grid("5", all_insufficient=True)
    rep_low = produce.scout_scene(v_all_low, st_5, deals=16, guard=ProduceGuard())
    assert (rep_low["recommendation"] or {}).get("best", {}).get("kind") == "exit"
    assert rep_low["planned_tap"] is not None
    assert rep_low["planned_tap"]["label"] == "×終了"

    # 3. `_reread_week_p_points` re-reads `50` on a truncated `5` HUD (both when `st.p_points == 50` and `st.p_points == 5`).
    class _Reread50Run(FakeProduceRun):
        def __init__(self, views: list[View]):
            super().__init__(views, data_dir=tmp_path)
            self._frame = np.zeros((960, 540, 3), dtype=np.uint8)
            self.calls = 0

            def _reader(_img):
                self.calls += 1
                return {"elements": [{"kind": "text", "text": "50", "box": [0.2, 0.2, 0.6, 0.6]}]}

            self.service = SimpleNamespace(reader=_reader)

        async def frame(self):
            return self._frame

    r_50 = _Reread50Run([v_trunc])
    v_fixed_50 = asyncio.run(produce._reread_week_p_points(r_50, v_trunc, state=st_50))
    assert r_50.calls >= 1
    assert produce.parse_consult_screen(v_fixed_50).p_points == 50

    r_5 = _Reread50Run([v_trunc])
    v_fixed_5 = asyncio.run(produce._reread_week_p_points(r_5, v_trunc, state=st_5))
    assert r_5.calls >= 1
    assert produce.parse_consult_screen(v_fixed_5).p_points == 50


def test_training_exit_confirm_resume_after_loop_stopped_cancel(tmp_path: Path):
    """Live Run #8 Week 9 step 293/294 regression: resuming onto `特別指導終了確認` after a
    2-step loop stop (step 293 executed `×終了`, step 294 aborted `×キャンセル` with `reason`)
    must verify the exit confirmation, tap `×キャンセル` (`ProduceGuard -> allow`), and not loop."""
    from gk.agent import training

    run_id = "20261223-150629-初-legend-葛城リーリヤ_Agitato_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    prior_events = [
        {
            "ts": 1798039850.0,
            "step": 281,
            "screen": "week_schedule",
            "week": 9,
            "p_points": 50,
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8427]},
        },
        {
            "ts": 1798039854.0,
            "step": 283,
            "screen": "week_schedule",
            "week": 9,
            "p_points": 50,
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8427]},
        },
        {
            "ts": 1798039875.4,
            "step": 293,
            "screen": "consult",
            "week": 9,
            "p_points": 5,
            "dry_run": False,
            "recommendation": {
                "best": {"kind": "exit", "reason": "all verified training prices exceed balance", "scored": False},
                "options": [],
            },
            "planned_tap": {"label": "×終了", "point": [0.8926, 0.84795]},
        },
        {
            "ts": 1798039877.4,
            "step": 294,
            "screen": "consult",
            "week": 9,
            "p_points": 5,
            "dry_run": False,
            "reason": "Repeated 2-step sequence ending at 「×キャンセル」",
            "recommendation": {
                "best": {"kind": "cancel_exit_confirm", "reason": "cancel premature 特別指導 exit confirmation"},
                "options": [],
            },
            "planned_tap": {"label": "×キャンセル", "point": [0.3037, 0.90625]},
        },
    ]
    st_src = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=9,
        stamina=29,
        max_stamina=45,
        p_points=5,
        deck=["シュプレヒコール+", "魅惑の視線+", "軽い足取り+", "スポットライト+"],
        campaign_origin=run_id,
    )
    snap = st_src.to_dict()
    snap["history"] = list(prior_events)
    snap["updated_at"] = 1798039877.4
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in prior_events) + "\n"
    )

    def _live_exit_confirm(ts: float) -> View:
        return _view(
            _el("button", "特別指導終了確認", 0.037, 0.7073, 0.7667, 0.049, state="dim"),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "終了する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            _el("text", "まだカスタマイズ可能なスキルカードがあります", 0.0815, 0.7833, 0.737, 0.024),
            _el("text", "特別指導を終了してよろしいですか？", 0.0796, 0.8115, 0.5667, 0.024),
            El("tile", (0.0778, 0.4969, 0.1944, 0.1094), "シュプレヒコール", tile_class="card"),
            El("tile", (0.2926, 0.4969, 0.1963, 0.1083), "魅惑の視線", tile_class="card"),
            ts=ts,
        )

    v1 = _live_exit_confirm(1798040402.0)
    v2 = _live_exit_confirm(1798040403.0)
    resumed = produce.ProduceState(
        "resumed-w9-exit-confirm",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    produce._restore_training_menu(tmp_path, resumed, run_id, (v1, v2))
    assert training.verified_exit_confirm_proof(resumed) == "exit"
    assert resumed.tokubetsu_pending_confirm is not None
    assert resumed.tokubetsu_pending_confirm[0] == "exit"

    guard = ProduceGuard()
    rep = produce.scout_scene(v2, resumed, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "×キャンセル"
    assert guard.check_tap(v2, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_training_exit_confirm_resume_no_await_transition_and_ppoints_recovery(tmp_path: Path):
    """Full `produce_play` resume onto `特別指導終了確認` after a loop-aborted `×キャンセル`
    (with `"training"` metadata and top-level `"reason"`) must not emit
    `wait_training_grid: await transition after training action`; step 1 must tap `×キャンセル`
    (`ProduceGuard -> allow`), and returning to the grid with the true pre-visit P-points (50)
    must recover from the prior truncated balance (5)."""
    from gk.agent import training_debit

    run_id = "20261223-150629-初-legend-葛城リーリヤ_Agitato_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    prior_events = [
        {
            "ts": 1798039850.0,
            "step": 281,
            "screen": "week_schedule",
            "week": 9,
            "p_points": 50,
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8427]},
        },
        {
            "ts": 1798039854.0,
            "step": 283,
            "screen": "week_schedule",
            "week": 9,
            "p_points": 50,
            "dry_run": False,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "特别指導", "point": [0.5, 0.8427]},
        },
        {
            "ts": 1798039875.4,
            "step": 293,
            "screen": "consult",
            "week": 9,
            "p_points": 5,
            "dry_run": False,
            "recommendation": {
                "best": {"kind": "exit", "reason": "all verified training prices exceed balance", "scored": False},
                "options": [],
            },
            "planned_tap": {"label": "×終了", "point": [0.8926, 0.84795]},
            "training": {"deals": 16, "budget": 5, "visible": ["シュプレヒコール+"], "candidates": ["シュプレヒコール+"]},
        },
        {
            "ts": 1798039877.4,
            "step": 294,
            "screen": "consult",
            "week": 9,
            "p_points": 5,
            "dry_run": False,
            "reason": "Repeated 2-step sequence ending at 「×キャンセル」",
            "recommendation": {
                "best": {"kind": "cancel_exit_confirm", "reason": "cancel premature 特別指導 exit confirmation"},
                "options": [],
            },
            "planned_tap": {"label": "×キャンセル", "point": [0.3037, 0.90625]},
            "training": {"deals": 16, "budget": 5, "visible": [], "candidates": []},
        },
    ]
    st_src = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=9,
        stamina=29,
        max_stamina=45,
        p_points=5,
        stats={"vo": 684, "da": 502, "vi": 593},
        deck=["シュプレヒコール+", "魅惑の視線+", "軽い足取り+", "スポットライト+"],
        campaign_origin=run_id,
    )
    snap = st_src.to_dict()
    snap["history"] = list(prior_events)
    snap["updated_at"] = 1798039877.4
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in prior_events) + "\n"
    )

    def _live_exit_confirm(ts: float) -> View:
        return _view(
            _el("button", "特別指導終了確認", 0.037, 0.7073, 0.7667, 0.049, state="dim"),
            _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "終了する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
            _el("text", "まだカスタマイズ可能なスキルカードがあります", 0.0815, 0.7833, 0.737, 0.024),
            _el("text", "特別指導を終了してよろしいですか？", 0.0796, 0.8115, 0.5667, 0.024),
            El("tile", (0.0778, 0.4969, 0.1944, 0.1094), "シュプレヒコール", tile_class="card"),
            El("tile", (0.2926, 0.4969, 0.1963, 0.1083), "魅惑の視線", tile_class="card"),
            ts=ts,
        )

    class _FakeRun:
        def __init__(self) -> None:
            self.args = {
                "resume_campaign": run_id,
                "dry_run": "0",
                "max_steps": "1",
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【Agitato】",
                "think": "0.25",
            }
            self.taps: list[tuple[object, object, dict]] = []
            self.steps: list[str] = []
            self._idx = 0
            self.service = type("Svc", (), {"cfg": type("Cfg", (), {"data": tmp_path})()})()

        async def scene(self, pred=None, what="", timeout=10):
            for _ in range(10):
                v = _live_exit_confirm(1798040800.0 + self._idx)
                self._idx += 1
                if pred is None or pred(v):
                    return v
            raise AssertionError(f"no scene matched {what}")

        async def tap(self, x, y=None, **kw):
            self.taps.append((x, y, kw))

        async def sleep(self, _sec):
            pass

        async def step(self, msg):
            self.steps.append(msg)

    fake_run = _FakeRun()
    outcome = asyncio.run(produce.produce_play(fake_run))
    assert outcome.startswith("reached max_steps=1")
    assert len(fake_run.taps) == 1
    tapped_el, tapped_reason, _ = fake_run.taps[0]
    assert isinstance(tapped_el, El)
    assert tapped_el.text == "×キャンセル"
    assert tapped_reason == "cancel premature 特別指導 exit confirmation"

    new_jsonls = [p for p in runs_dir.glob("*.jsonl") if p.name != f"{run_id}.jsonl"]
    assert len(new_jsonls) == 1
    ev1 = json.loads(new_jsonls[0].read_text().splitlines()[0])
    assert ev1["recommendation"]["best"]["kind"] == "cancel_exit_confirm"
    assert ev1["planned_tap"]["label"] == "×キャンセル"
    assert ev1.get("reason") is None
    st_saved = json.loads(new_jsonls[0].with_suffix(".json").read_text())
    assert any(a.get("decision") == "allow" and a.get("label") == "×キャンセル" for a in st_saved["guard_audit"])

    # Direct unit check: last_training_action skips the aborted step 294 and sees step 293 (`exit`).
    st_check = produce.ProduceState(
        "check-last-action",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=9,
        p_points=5,
        prior_history=list(prior_events),
    )
    assert training_debit.last_training_action(st_check)["kind"] == "exit"

    # After `×キャンセル` executes, returning to the 特別指導 grid with true balance 50 must recover.
    st_check.history.append(ev1)
    assert training_debit.last_training_action(st_check)["kind"] == "cancel_exit_confirm"
    assert produce._recovered_truncated_training_ppoints(st_check, 50) is True
    assert produce._recovered_truncated_training_ppoints(st_check, 75) is False
    st_check.tokubetsu_customize_count = 1
    assert produce._recovered_truncated_training_ppoints(st_check, 50) is False


def test_training_grid_resume_ignores_shortfall_badge_and_recovers_p_points(
    tmp_path: Path,
):
    """Run #8 Week 9 regression: `5Pポイント不足` on an unaffordable card tile must not
    override the top HUD balance `50`, and resuming on the 特別指導 grid with stale
    `p_points=5` (after `cancel_exit_confirm` and zero debits) must recover `budget=50`
    inside `_restore_training_menu` and plan a guarded card selection or scored exit."""

    def _live_training_grid(ts: float) -> View:
        return View(
            ts=ts,
            size=(540, 960),
            elements=[
                _el("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
                _el("button", "審査基準 300", 0.7333, 0.0187, 0.2222, 0.0917, state="secondary"),
                _el("button", "50", 0.3889, 0.0729, 0.2222, 0.0333, state="dim"),
                _el("text", "29/45", 0.4574, 0.0417, 0.1389, 0.026),
                _el("text", "カスタマイズするスキルカードを1つ選んでください", 0.1074, 0.2917, 0.787, 0.0208),
                _el("text", "5Pポイント不足", 0.2926, 0.6219, 0.1815, 0.0208),
                _el("text", "カスタマイズ可能スキルカードあと2枚", 0.2444, 0.7833, 0.5148, 0.0208),
                _el("button", "カスタマイズ", 0.3222, 0.8167, 0.3556, 0.0625, state="dim"),
                _el("button", "×終了", 0.7852, 0.8167, 0.2148, 0.0625, state="secondary"),
                _el("tile", "深呼吸+", 0.7333, 0.6208, 0.2, 0.1125),
                _el("tile", "バズワード+", 0.2889, 0.6219, 0.2, 0.1125),
            ],
        )

    v0 = _live_training_grid(1798041426.0)
    assert produce.parse_week_status(v0).p_points == 50
    cs0 = produce.parse_consult_screen(v0)
    assert cs0.is_tokubetsu_shido is True
    assert cs0.p_points == 50

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    run_id = "20261223-155411-初-legend-葛城リーリヤ_Agitato_"
    deck = [
        "スポットライト+", "ステップの基本", "視線の基本+", "思考の基本", "タイミングの基本+",
        "眠気", "無自覚チャーム", "シュプレヒコール+", "バズワード+", "深呼吸",
        "魅惑の視線+", "軽い足取り+", "楽観的", "ひと呼吸+", "眠気",
        "軽い足取り", "なりきりデビル+", "深呼吸+", "意地+", "スリリング",
    ]
    prior_events = [
        {
            "ts": 1798039850.0,
            "step": 270,
            "screen": "week_schedule",
            "week": 9,
            "stamina": 29,
            "max_stamina": 45,
            "p_points": 50,
            "stats": {"vo": 684, "da": 502, "vi": 593},
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.7, 0.8], "reason": "enter 特別指導"},
        },
        {
            "ts": 1798041255.8,
            "step": 1,
            "screen": "consult",
            "week": 9,
            "stamina": 29,
            "max_stamina": 45,
            "p_points": 5,
            "stats": {"vo": 684, "da": 502, "vi": 593},
            "dry_run": False,
            "recommendation": {
                "best": {"kind": "cancel_exit_confirm", "reason": "cancel premature 特別指導 exit confirmation"},
                "options": [],
            },
            "planned_tap": {
                "label": "×キャンセル",
                "point": [0.3037, 0.90625],
                "reason": "cancel premature 特別指導 exit confirmation",
            },
        },
    ]
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in prior_events) + "\n"
    )
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【Agitato】",
                "plan": "センス",
                "known_plan": "センス",
                "specialty": "好調",
                "family": "parameter_buff",
                "dry_run": False,
                "status": "stopped",
                "started_at": 1798041251.5,
                "updated_at": 1798041260.6,
                "week": 9,
                "total_weeks": 18,
                "midterm_week": 10,
                "weeks_remaining": 9,
                "weeks_to_exam": 1,
                "stamina": 29,
                "max_stamina": 45,
                "p_points": 5,
                "stats": {"vo": 684, "da": 502, "vi": 593},
                "deck": deck,
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "custom_cards": {},
                "custom_card_slots": {},
                "custom_receipts": {},
                "tokubetsu_customize_count": 0,
                "consult_upgrade_count": 1,
                "consult_delete_count": 1,
                "campaign_origin": run_id,
                "history": prior_events,
            },
            ensure_ascii=False,
        )
    )

    class _FakeRun:
        def __init__(self):
            self.args = {
                "resume_campaign": run_id,
                "dry_run": "0",
                "max_steps": "1",
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【Agitato】",
                "think": "0.25",
            }
            self.taps: list[tuple[object, object, dict]] = []
            self.steps: list[str] = []
            self._idx = 0
            self.service = type("Svc", (), {"cfg": type("Cfg", (), {"data": tmp_path})()})()

        async def scene(self, pred=None, what="", timeout=10):
            for _ in range(10):
                v = _live_training_grid(1798041426.0 + self._idx)
                self._idx += 1
                if pred is None or pred(v):
                    return v
            raise AssertionError(f"no scene matched {what}")

        async def tap(self, x, y=None, **kw):
            self.taps.append((x, y, kw))

        async def sleep(self, _sec):
            pass

        async def step(self, msg):
            self.steps.append(msg)

    fake_run = _FakeRun()
    outcome = asyncio.run(produce.produce_play(fake_run))
    assert outcome.startswith("reached max_steps=1")
    assert len(fake_run.taps) == 1
    tapped_el, _, _ = fake_run.taps[0]
    assert isinstance(tapped_el, El)
    assert tapped_el.text in ("深呼吸+", "×終了")

    new_jsonls = [p for p in runs_dir.glob("*.jsonl") if p.name != f"{run_id}.jsonl"]
    assert len(new_jsonls) == 1
    ev1 = json.loads(new_jsonls[0].read_text().splitlines()[0])
    assert ev1["p_points"] == 50
    assert ev1["training"]["budget"] == 50
    assert ev1["recommendation"]["best"]["kind"] in ("select_custom_card", "exit")
    st_saved = json.loads(new_jsonls[0].with_suffix(".json").read_text())
    assert any(a.get("decision") == "allow" and a.get("label") == tapped_el.text for a in st_saved["guard_audit"])


def test_post_battle_handoff_arms_post_action_transition_for_buttonless_fade_in(tmp_path: Path, monkeypatch):
    """Live Run #8 W12 step 127 regression: after `_run_battle_handoff` completes, buttonless
    post-battle fade-in frames (`P3`/`CP3` edge artifacts) over <8s must use the
    `post-action transition` grace window instead of stopping at `unknown screen (4/4)`."""
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    lesson_v = _view(
        _el("button", "残ター数 8", 0.028, 0.022, 0.222, 0.073),
        _el("button", "CLEARまで 190", 0.393, 0.034, 0.217, 0.126),
        _el("button", "SKIP", 0.87, 0.581, 0.104, 0.058),
        ts=1798044330.0,
    )
    assert produce.classify_produce_screen(lesson_v) == "lesson_or_exam"
    fade_frames = [
        _view(_el("text", "P3", 0.0, 0.46, 0.04, 0.02), ts=1798044530.9),
        _view(_el("text", "CP3", 0.0, 0.46, 0.04, 0.02), ts=1798044531.8),
        _view(_el("text", "CP3", 0.0, 0.46, 0.04, 0.02), ts=1798044532.5),
        _view(_el("text", "CP3", 0.0, 0.46, 0.04, 0.02), ts=1798044533.2),
        _view(_el("text", "eP3", 0.0, 0.46, 0.04, 0.02), ts=1798044534.0),
    ]
    stat_gain_v = _view(
        _el("button", "D", 0.7704, 0.5448, 0.0796, 0.0552, state="secondary"),
        _el("icon", "/3000", 0.1241, 0.6, 0.1185, 0.0865),
        _el("button", "22.8%", 0.4333, 0.6865, 0.1333, 0.0208, state="dim"),
        _el("text", "eP3", 0.0, 0.4604, 0.0444, 0.0167),
        _el("text", "848", 0.1278, 0.624, 0.1426, 0.0385),
        _el("text", "941", 0.4444, 0.6177, 0.1574, 0.049),
        _el("text", "807", 0.7778, 0.6229, 0.1389, 0.0417),
        _el("text", "/3000", 0.4481, 0.6615, 0.1204, 0.0219),
        _el("text", "/3000", 0.7796, 0.6604, 0.1074, 0.025),
        _el("text", "20.1%", 0.1315, 0.6854, 0.1056, 0.0219),
        _el("text", "28.0%", 0.7444, 0.6854, 0.1407, 0.0208),
        _el("text", "县Vo.が84上昇した!", 0.3111, 0.7562, 0.3907, 0.0385),
        _el("text", "ßDa.が319上昇した!", 0.2944, 0.7958, 0.4148, 0.0312),
        _el("text", "Vi.が89上昇した!", 0.3148, 0.8302, 0.3796, 0.0344),
        ts=1798044535.0,
    )

    async def fake_handoff(r, st, **kw):
        st.week = 12
        st.stamina = 19
        st.max_stamina = 45
        st.stats = {"vo": 764, "da": 622, "vi": 718}
        return "PERFECT: score 548 hp 19"

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_handoff)

    r_ok = FakeProduceRun(
        [lesson_v, *fade_frames, stat_gain_v],
        args={"dry_run": "0", "max_steps": "7"},
        data_dir=tmp_path / "post_battle_ok",
    )
    summary = asyncio.run(produce.produce_play(r_ok))
    assert summary.startswith("reached max_steps=7")
    assert [t[0] for t in r_ok.taps] == ["ßDa.が319上昇した!"]
    saved = json.loads(next((tmp_path / "post_battle_ok" / "produce" / "runs").glob("*.json")).read_text())
    assert [e.get("wait_kind") for e in saved["history"][1:6]] == ["post-action transition"] * 5
    assert saved["stamina"] == 19
    assert saved["stats"] == {"vo": 848, "da": 941, "vi": 807}

    # Prolonged post-battle unknown fade-in (>= 8.0s) still stops safely.
    prolonged = [
        _view(_el("text", "CP3", 0.0, 0.46, 0.04, 0.02), ts=1798044600.0 + i * 3.0)
        for i in range(5)
    ]
    r_stop = FakeProduceRun(
        [lesson_v, *prolonged],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "post_battle_stop",
    )
    summary_stop = asyncio.run(produce.produce_play(r_stop))
    assert "stopped safely on unknown screen" in summary_stop


def test_resume_campaign_parked_w12_stat_gain_banner_advances_and_applies_stats(tmp_path: Path):
    """Resuming a stopped campaign parked on the W12 post-lesson stat-up banner must classify as
    `popup_reward (stat_gain)`, emit the dismiss tap, preserve HP, and apply verified stat gains
    idempotently."""
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = "20261223-163141-初-legend-葛城リーリヤ_Agitato_"
    prior_events = [
        {
            "ts": 1798044533.4,
            "step": 127,
            "screen": "unknown",
            "week": 12,
            "stamina": 19,
            "max_stamina": 45,
            "p_points": 190,
            "stats": {"vo": 764, "da": 622, "vi": 718},
            "dry_run": False,
            "recommendation": None,
            "planned_tap": None,
            "wait_kind": "unknown screen",
            "reason": "Unknown screen limit reached (4/4) · unclassified scene (CP3)",
        }
    ]
    (runs_dir / f"{run_id}.jsonl").write_text(json.dumps(prior_events[0], ensure_ascii=False) + "\n")
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【Agitato】",
                "plan": "センス",
                "known_plan": "センス",
                "specialty": "好調",
                "family": "parameter_buff",
                "dry_run": False,
                "status": "stopped",
                "started_at": 1798043501.8,
                "updated_at": 1798044533.4,
                "week": 12,
                "total_weeks": 18,
                "midterm_week": 10,
                "weeks_remaining": 6,
                "weeks_to_exam": 6,
                "stamina": 19,
                "max_stamina": 45,
                "p_points": 190,
                "stats": {"vo": 764, "da": 622, "vi": 718},
                "deck": ["スポットライト+", "深呼吸", "王者の風格"],
                "items": ["天性の才能"],
                "drinks": [],
                "campaign_origin": run_id,
                "history": prior_events,
            },
            ensure_ascii=False,
        )
    )

    parked_banner = _view(
        _el("button", "D", 0.7704, 0.5448, 0.0796, 0.0552, state="secondary"),
        _el("icon", "/3000", 0.1241, 0.6, 0.1185, 0.0865),
        _el("button", "22.8%", 0.4333, 0.6865, 0.1333, 0.0208, state="dim"),
        _el("text", "eP3", 0.0, 0.4604, 0.0444, 0.0167),
        _el("text", "848", 0.1278, 0.624, 0.1426, 0.0385),
        _el("text", "941", 0.4444, 0.6177, 0.1574, 0.049),
        _el("text", "807", 0.7778, 0.6229, 0.1389, 0.0417),
        _el("text", "/3000", 0.4481, 0.6615, 0.1204, 0.0219),
        _el("text", "/3000", 0.7796, 0.6604, 0.1074, 0.025),
        _el("text", "20.1%", 0.1315, 0.6854, 0.1056, 0.0219),
        _el("text", "28.0%", 0.7444, 0.6854, 0.1407, 0.0208),
        _el("text", "县Vo.が84上昇した!", 0.3111, 0.7562, 0.3907, 0.0385),
        _el("text", "ßDa.が319上昇した!", 0.2944, 0.7958, 0.4148, 0.0312),
        _el("text", "Vi.が89上昇した!", 0.3148, 0.8302, 0.3796, 0.0344),
        ts=1798044663.9,
    )

    info = produce.inspect_produce_screen(parked_banner)
    assert info.kind == "popup_reward"
    assert "stat_gain" in info.cues

    r = FakeProduceRun(
        [parked_banner, parked_banner],
        args={
            "resume_campaign": run_id,
            "dry_run": "0",
            "max_steps": "1",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
        },
        data_dir=tmp_path,
    )
    outcome = asyncio.run(produce.produce_play(r))
    assert outcome.startswith("reached max_steps=1")
    assert len(r.taps) == 1
    assert r.taps[0][0] == "ßDa.が319上昇した!"
    assert r.taps[0][1] == "dismiss observed stat gain banner"

    new_jsonls = [p for p in runs_dir.glob("*.jsonl") if p.name != f"{run_id}.jsonl"]
    assert len(new_jsonls) == 1
    saved = json.loads(new_jsonls[0].with_suffix(".json").read_text())
    assert saved["week"] == 12
    assert saved["stamina"] == 19
    assert saved["stats"] == {"vo": 848, "da": 941, "vi": 807}

    # Idempotency check: evaluating the same banner again does not double-apply stats.
    st_again = produce.ProduceState.from_dict(saved)
    assert produce._apply_observed_stat_gain(st_again, parked_banner) == {}
    assert st_again.stats == {"vo": 848, "da": 941, "vi": 807}


def test_w1_pdrink_reveal_prefixed_primary_banner_merged_desc_step28(tmp_path: Path):
    """Live Run #9 W1 (`20261223-191819-初-legend-auto`, step 28):
    `授業` P-drink reveal shows primary banner `ザパワフル漢方ドリンク` (1-char leading icon
    glyph `ザ` + canonical `パワフル漢方ドリンク`) above a single merged `secondary` button
    containing both lines of `source_text` (with trailing `ン` clipped to `消費体力減少3ター`).
    Classified as `popup_reward` (`cues: ["pitem_popup"]`), it must match `_standalone_drink_reveal`,
    plan an allowed tap on `ザパワフル漢方ドリンク`, record `パワフル漢方ドリンク` in `state.drinks`,
    and resume cleanly via `resume_campaign`."""
    guard = produce.ProduceGuard()

    def _step_28_view(ts: float = 1798053677.1403208) -> View:
        return _view(
            _el("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
            _el("button", "黄", 0.4444, 0.4698, 0.113, 0.1333, state="dim"),
            _el("icon", "lowerful", 0.4593, 0.5302, 0.0926, 0.0646),
            _el("button", "ザパワフル漢方ドリンク", 0.1056, 0.6594, 0.7889, 0.0448, state="primary"),
            _el(
                "button",
                "山札か捨札にあるアイドル固有スキルカード1枚を 手札に移動 消費体力減少3ター",
                0.0981,
                0.7042,
                0.8019,
                0.099,
                state="secondary",
            ),
            _el("text", "40/45", 0.4481, 0.051, 0.1519, 0.0281),
            _el("text", "70", 0.5389, 0.0833, 0.0722, 0.0292),
            _el("text", "【高難易度】", 0.2407, 0.3417, 0.1185, 0.0177),
            _el("text", "授業終了時、", 0.2259, 0.3583, 0.1259, 0.0208),
            _el("text", "0以上の場", 0.7704, 0.5521, 0.1148, 0.0177),
            _el("text", "9", 0.3333, 0.8052, 0.0241, 0.0083),
            ts=ts,
        )

    v = _step_28_view()
    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "pitem_popup" in info.cues

    st = produce.ProduceState(
        run_id="w1-pdrink-reveal-28",
        plan="センス",
        difficulty="legend",
        week=1,
        drinks=["ブーストエキス"],
    )
    rep = produce.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "パワフル漢方ドリンク"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "パワフル漢方ドリンク"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "ザパワフル漢方ドリンク"
    assert rep["planned_tap"]["point"] == pytest.approx([0.1056 + 0.7889 / 2, 0.6594 + 0.0448 / 2], abs=1e-4)
    assert st.drinks == ["ブーストエキス", "パワフル漢方ドリンク"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Negative safety: missing effect description below banner must block `_standalone_drink_reveal`.
    v_no_desc = View([e for e in v.elements if e.centre[1] <= 0.70], ts=v.ts)
    assert produce._standalone_drink_reveal(v_no_desc) is None

    # End-to-end `resume_campaign` replay.
    runs_dir = produce.runs_dir(tmp_path)
    run_id = "20261223-191819-初-legend-auto"
    saved = produce.ProduceState(
        run_id=run_id,
        plan="センス",
        difficulty="legend",
        dry_run=False,
        status="stopped",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=70,
        drinks=["ブーストエキス"],
        items=["ほっこりまんぷく"],
        started_at=1798053499.0,
        updated_at=1798053542.0,
    )
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved.to_dict(), ensure_ascii=False), encoding="utf-8")

    r = FakeProduceRun(
        [_step_28_view(ts=1798053680.0)],
        args={
            "resume_campaign": run_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(r))
    assert out.startswith("reached max_steps=1")
    assert [t[0] for t in r.taps] == ["ザパワフル漢方ドリンク"]
    new_jsonls = [p for p in runs_dir.glob("*.jsonl") if p.name != f"{run_id}.jsonl"]
    assert len(new_jsonls) == 1
    resumed_saved = json.loads(new_jsonls[0].with_suffix(".json").read_text(encoding="utf-8"))
    assert resumed_saved["drinks"] == ["ブーストエキス", "パワフル漢方ドリンク"]


def test_w5_delete_confirm_single_token_panel_and_loadout_hydration(tmp_path: Path):
    """Live regression (Run #9 W5 `20261223-192743-初-legend-auto` step 175, `seq=73548`):
    1. `_verified_delete_receipt` verifies a `スキルカード削除` modal when the secondary card panel
       `button` holds only the single-token card title (`エキサイト+`) with its description emitted
       as separate `text` elements and split debit (`330`, `→`, `230`), while rejecting un-upgraded
       titles, mismatched card tiles, and wrong debit balances.
    2. `produce_play(..., loadout=..., resume_campaign=..., dry_run="0", max_steps="1")` parked on
       that modal cleanly confirms `削除` without `stop_unverified_delete` AND hydrates blank
       `idol`, `plan`, `specialty`, `family`, `stat_weights`, `campaign_origin`, `terminal_setup`,
       and `terminal_version=1` from the loadout so subsequent weeks use full terminal simulation.
    3. Fresh auto-start with blank `idol` and a valid `loadout` hydrates `idol` and `plan` up front.
    """
    from copy import deepcopy
    from gk.agent import terminal

    def _w5_delete_modal(
        *,
        panel_text: str = "エキサイト+",
        tile_name: str = "エキサイト",
        after_p: str = "230",
        ts: float = 1798054530.88,
    ) -> View:
        return _view(
            _el("button", "削除", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("icon", "エキサイト+", 0.2648, 0.0229, 0.2352, 0.0844),
            _el("button", "カスタマイズ確認", 0.0481, 0.2083, 0.2056, 0.0375, state="dim"),
            _el("button", "スキルカード削除", 0.037, 0.4844, 0.7667, 0.049, state="dim"),
            _el("button", panel_text, 0.0778, 0.6073, 0.8444, 0.1406, state="secondary"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", 0.0722, 0.5615, 0.7852, 0.0208),
            _el("text", "パラメータ+10", 0.3074, 0.6521, 0.2815, 0.0271),
            _el("text", "絶好調4ターン", 0.3519, 0.6823, 0.287, 0.025),
            _el("text", "レッスン中1回", 0.287, 0.7115, 0.2241, 0.025),
            _el("text", "330", 0.4315, 0.7823, 0.087, 0.026),
            _el("text", "→", 0.5519, 0.7865, 0.0444, 0.0187),
            _el("text", after_p, 0.6444, 0.7844, 0.0796, 0.0229),
            _el("badge", "", 0.2315, 0.6562, 0.0204, 0.0115),
            _el("tile", tile_name, 0.0944, 0.6167, 0.1778, 0.1),
            ts=ts,
        )

    target = "エキサイト+"
    st = produce.ProduceState(
        run_id="t-w5-delete-panel",
        scenario="初",
        difficulty="legend",
        idol="",
        plan="センス",
        week=5,
        p_points=330,
        consult_delete_count=0,
        deck=["ステップの基本", target, target],
        dry_run=False,
        consult_delete_request={"kind": "delete", "target": target, "price": 100},
    )

    modal = _w5_delete_modal()
    assert produce._verified_delete_receipt(modal, target, st, "削除") == 100
    assert produce._verified_delete_receipt(_w5_delete_modal(panel_text="エキサイト"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w5_delete_modal(tile_name="視線の基本"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w5_delete_modal(after_p="250"), target, st, "削除") is None

    loadout_path = tmp_path / "produce" / "loadout_agitato.json"
    loadout_path.parent.mkdir(parents=True, exist_ok=True)
    loadout_payload = {
        "idol": "葛城リーリヤ【Agitato】",
        "idol_id": "i_card-kllj-3-022",
        "plan": "センス",
        "supports": [
            {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "plan": "フリー", "level": 40, "limit_break": 0},
        ],
        "rental_support": None,
        "memories": [
            {
                "idx": 9,
                "idol_card_id": "i_card-kllj-3-022",
                "plan": "センス",
                "card": {"id": "p_card-01-act-3_049", "name": "至高のエンタメ+", "after_midterm": True},
            },
        ],
    }
    loadout_path.write_text(json.dumps(loadout_payload, ensure_ascii=False), encoding="utf-8")

    runs_dir = produce.runs_dir(tmp_path)
    origin_id = "20261223-190647-初-legend-auto"
    origin = produce.ProduceState(
        run_id=origin_id,
        scenario="初",
        difficulty="legend",
        idol="",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=1,
        p_points=70,
        deck=["ステップの基本", target],
        started_at=1798052807.0,
        updated_at=1798052900.0,
        history=[
            {
                "ts": 1798052850.0,
                "week": 1,
                "screen": "setup_wizard",
                "recommendation": {"action": "start_produce"},
                "planned_tap": {"label": "プロデュース開始", "point": [0.5, 0.84]},
            },
        ],
    )
    (runs_dir / f"{origin_id}.json").write_text(json.dumps(origin.to_dict(), ensure_ascii=False), encoding="utf-8")

    resume_id = "20261223-192743-初-legend-auto"
    parked = produce.ProduceState(
        run_id=resume_id,
        scenario="初",
        difficulty="legend",
        idol="",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=5,
        stamina=45,
        max_stamina=45,
        p_points=330,
        stats={"vo": 375, "da": 357, "vi": 524},
        deck=["ステップの基本", "視線の基本", target, "無自覚チャーム+", target],
        items=["天性の才能", "ほっこりまんぷく"],
        drinks=["ブーストエキス"],
        consult_delete_count=0,
        campaign_parent=origin_id,
        campaign_sources=[origin_id],
        started_at=1798054063.0,
        updated_at=1798054439.0,
        history=[
            {
                "ts": 1798054430.97,
                "week": 5,
                "p_points": 330,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": target, "price": 100, "delta_vs_base": 13501.6}},
                "planned_tap": {"label": "削除 100"},
            },
            {
                "ts": 1798054434.27,
                "week": 5,
                "p_points": 330,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": target, "price": 100},
                "planned_tap": {"label": "エキサイト"},
            },
            {
                "ts": 1798054436.68,
                "week": 5,
                "p_points": 330,
                "screen": "delete_pick",
                "recommendation": {"action": "confirm_delete", "delete": target},
                "planned_tap": {"label": "削除"},
            },
            {
                "ts": 1798054439.76,
                "week": 5,
                "p_points": 330,
                "screen": "setup_modal",
                "recommendation": {"action": "stop_unverified_delete", "reason": "Unverified card deletion target or debit"},
                "planned_tap": None,
            },
        ],
    )
    (runs_dir / f"{resume_id}.json").write_text(json.dumps(parked.to_dict(), ensure_ascii=False), encoding="utf-8")

    m1 = _w5_delete_modal(ts=1798054530.88)
    m2 = deepcopy(m1)
    m2.ts = m1.ts + 1.5
    r = FakeProduceRun(
        [m1, m2],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "",
            "plan": "",
            "loadout": str(loadout_path),
            "resume_campaign": resume_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(r))
    assert out.startswith("reached max_steps=1"), out
    assert [t[0] for t in r.taps] == ["削除"]

    new_files = [p for p in runs_dir.glob("*.json") if p.stem not in {origin_id, resume_id}]
    assert len(new_files) == 1
    saved = json.loads(new_files[0].read_text(encoding="utf-8"))
    assert saved["idol"] == "葛城リーリヤ【Agitato】"
    assert saved["plan"] == "センス"
    assert saved["specialty"] == "好調"
    assert saved["family"] == "parameter_buff"
    assert saved["campaign_origin"] == origin_id
    assert saved["terminal_setup"]["idol"] == "葛城リーリヤ【Agitato】"
    assert saved["history"][0]["recommendation"]["action"] == "confirm_delete_payment"
    assert saved["history"][0]["recommendation"]["delete_cost"] == 100
    assert saved["history"][0]["recommendation"]["delete"] == target

    restored_st = produce.ProduceState.from_dict(saved)
    restored_st.run_data_dir = tmp_path
    loaded_setup = terminal.setup_for(restored_st)
    assert loaded_setup["idol"] == "葛城リーリヤ【Agitato】"

    # 3. Fresh auto-start with blank `idol` hydrates `idol` and `plan` from `loadout` immediately.
    fresh_dir = tmp_path / "fresh"
    fresh_loadout = fresh_dir / "produce" / "loadout_agitato.json"
    fresh_loadout.parent.mkdir(parents=True, exist_ok=True)
    fresh_loadout.write_text(json.dumps(loadout_payload, ensure_ascii=False), encoding="utf-8")
    r_fresh = FakeProduceRun(
        [_view(_el("text", "行動を選択", 0.2, 0.1, 0.4, 0.04), ts=100.0)],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "",
            "plan": "",
            "loadout": str(fresh_loadout),
            "dry_run": "1",
            "max_steps": "1",
        },
        data_dir=fresh_dir,
    )
    out_fresh = asyncio.run(produce.produce_play(r_fresh))
    assert "葛城リーリヤ" in out_fresh
    fresh_files = list(produce.runs_dir(fresh_dir).glob("*.json"))
    assert len(fresh_files) == 1
    fresh_saved = json.loads(fresh_files[0].read_text(encoding="utf-8"))
    assert fresh_saved["idol"] == "葛城リーリヤ【Agitato】"
    assert fresh_saved["plan"] == "センス"
    assert not fresh_saved["run_id"].endswith("-auto")


def test_christmas_login_bonus_gacha_ticket_overlay_dismiss_and_real_gacha_block(tmp_path, monkeypatch):
    """Run #9 05:00 JST daily reset (`MERRY CHRISTMAS ログインボーナス` with passive reward
    `プラチナ10連ガシャチケット`): dismissed cleanly via OCR-anchored `ログインボーナス` in both
    return-to-title recovery and direct `resume_campaign` entry, while real Gacha pull screens
    (even with `ガシャチケット` or `10連ガシャ`) remain 100% blocked."""
    from gk.agent import day_reset

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(day_reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _christmas_login_view(ts: float) -> View:
        return View(
            [
                El("icon", (0.5611, 0.7521, 0.1259, 0.0813), "2,500"),
                El("text", (0.037, 0.0302, 0.513, 0.0979), "MERRYC"),
                El("text", (0.5074, 0.051, 0.4407, 0.0688), "HRISTMAS"),
                El("text", (0.437, 0.1021, 0.4574, 0.0531), "ログインボーナス"),
                El("text", (0.2333, 0.1646, 0.5352, 0.0292), "開催期間:2027/01/0104:59まで"),
                El("text", (0.2778, 0.5927, 0.4407, 0.024), "プラチナ10連ガシャチケット"),
                El("badge", (0.6611, 0.0479, 0.0315, 0.0146), ""),
            ],
            ts=ts,
        )

    guard = produce.ProduceGuard()
    v0 = _christmas_login_view(1.0)
    assert not guard.classify(v0).dangerous
    info = produce.inspect_produce_screen(v0, guard=guard)
    assert info.kind == "unknown"
    assert "ログインボーナス" in info.cues
    ev = day_reset.step(v0)
    assert ev is not None and ev[0] == "login" and ev[1].text == "ログインボーナス"
    assert guard.check_tap(v0, ev[1].text, "return from daily reset to Produce")["decision"] == "allow"

    # Negative safety: real Gacha screens (with `ガシャチケット`, `10連ガシャ`, or pull/spend controls)
    # MUST remain 100% blocked by both guard.classify and day_reset.step.
    real_gacha_cases = [
        View(
            [
                El("text", (0.25, 0.15, 0.50, 0.04), "プラチナ10連ガシャチケット"),
                El("button", (0.52, 0.85, 0.36, 0.06), "10回引く", "primary"),
                El("button", (0.10, 0.85, 0.25, 0.05), "提供割合", "secondary"),
            ],
            ts=2.0,
        ),
        View(
            [
                El("text", (0.25, 0.15, 0.50, 0.04), "10連ガシャ"),
                El("text", (0.23, 0.22, 0.53, 0.03), "開催期間:2027/01/0104:59まで"),
            ],
            ts=2.1,
        ),
        View(
            [
                El("text", (0.437, 0.1021, 0.4574, 0.0531), "ログインボーナス"),
                El("text", (0.2778, 0.5927, 0.4407, 0.024), "10連ガシャ"),
            ],
            ts=2.2,
        ),
        View(
            list(_christmas_login_view(2.3).elements)
            + [El("button", (0.52, 0.85, 0.36, 0.06), "1回引く", "primary")],
            ts=2.3,
        ),
        View(
            list(_christmas_login_view(2.4).elements)
            + [El("text", (0.20, 0.70, 0.60, 0.04), "ジュエル")],
            ts=2.4,
        ),
    ]
    for bad_view in real_gacha_cases:
        assert guard.classify(bad_view).dangerous
        assert day_reset.step(bad_view) is None

    # 1. Return-to-title recovery path (日付変更 -> タイトルへ -> TAP TO START -> MERRY CHRISTMAS ログインボーナス -> プロデュース再開確認).
    reset_v1 = View(
        [
            El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
            El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
            El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
            El("button", (0.3241, 0.876, 0.3537, 0.0625), "タイトルヘ", "secondary"),
        ],
        ts=10.0,
    )
    reset_v2 = View(list(reset_v1.elements), ts=11.0)
    title_v1 = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=12.0,
    )
    title_v2 = View(list(title_v1.elements), ts=13.0)
    reopen_v = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("icon", (0.8333, 0.4167, 0.1407, 0.0792), "ミッション"),
            El("button", (0.2407, 0.7375, 0.3889, 0.1104), "プロデュース中 5週目", "primary"),
        ],
        ts=16.0,
    )
    home_run = FakeProduceRun(
        [reset_v2, title_v1, title_v2, _christmas_login_view(14.0), _christmas_login_view(15.0), reopen_v],
        data_dir=tmp_path,
    )
    st_home = produce.ProduceState(
        run_id="in-flight",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    recovered = asyncio.run(day_reset.recover(home_run, tmp_path, st_home, guard, None, reset_v1))
    assert recovered is reopen_v
    assert [t[0] for t in home_run.taps] == ["タイトルヘ", "TAP TO START", "ログインボーナス"]

    # 2. Direct `resume_campaign` entry while parked on `MERRY CHRISTMAS ログインボーナス` -> dismisses -> `再開する`.
    runs_dir = produce.runs_dir(tmp_path)
    runs_dir.mkdir(parents=True, exist_ok=True)
    source = "20261223-201516-初-legend-auto"
    (runs_dir / f"{source}.json").write_text(
        json.dumps(
            {
                "run_id": source,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 5,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 153,
                "stats": {"vo": 375, "da": 357, "vi": 524},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["ブーストエキス", "パワフル漢方ドリンク", "スタミナ爆発ドリンク"],
                "campaign_origin": "20261223-190647-初-legend-auto",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 5}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    resume_run = FakeProduceRun(
        [
            _christmas_login_view(20.0),
            _christmas_login_view(21.0),
            View(list(reopen_v.elements), ts=22.0),
            View(list(reopen_v.elements), ts=23.0),
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "plan": "センス",
            "resume_campaign": source,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(resume_run))
    assert "stopped safely" not in out, out
    assert [t[0] for t in resume_run.taps] == ["ログインボーナス", "プロデュース中 5週目"]


def _live_merged_panel_upgrade_modal(
    ts: float = 100.0,
    *,
    before_panel_text: str = "思考の基本 好調2ターン 集中+2",
    after_panel_text: str = "思考の基本+ 好調3ターン 集中+3 レッスン中1回",
    before_tile_text: str = "思考の基本",
    after_tile_text: str = "思考の基本",
    before_badge: bool = False,
    after_badge: bool = True,
    p_before: str = "153",
    p_after: str = "53",
    include_arrow: bool = True,
    cancel_text: str = "×: キャンセル",
    swap_panels: bool = False,
    include_after_panel: bool = True,
) -> View:
    """Reproduce the Run #9 W5 live `スキルカード強化` payment modal with merged secondary card panels."""
    before_box = (0.0778, 0.4271, 0.8444, 0.1396)
    after_box = (0.0778, 0.6073, 0.8444, 0.1406)
    before_tile_box = (0.0944, 0.4354, 0.1778, 0.1)
    after_tile_box = (0.0944, 0.6167, 0.1796, 0.1)
    if swap_panels:
        before_box, after_box = after_box, before_box
        before_tile_box, after_tile_box = after_tile_box, before_tile_box
    els: list[El] = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "強化", state="dim"),
        El("button", (0.0481, 0.2083, 0.2056, 0.0375), "強化確認", state="dim"),
        El("button", (0.037, 0.3031, 0.7667, 0.05), "スキルカード強化", state="dim"),
        El("button", before_box, before_panel_text, state="secondary", badge=before_badge),
        El("button", (0.1259, 0.875, 0.3556, 0.0625), cancel_text, state="secondary"),
        El("button", (0.5222, 0.8771, 0.3519, 0.0583), "強化", state="primary"),
        El("text", (0.2611, 0.0802, 0.2204, 0.0323), "思考の基本"),
        El("text", (0.3889, 0.1208, 0.2019, 0.025), "好調2ターン"),
        El("text", (0.3889, 0.1469, 0.1315, 0.0292), "集中+2"),
        El("text", (0.2648, 0.176, 0.2296, 0.025), "レッスン中1回"),
        El("text", (0.0704, 0.3802, 0.787, 0.0208), "Pポイントを使用してスキルカードを強化しますか?"),
        El("text", (0.2852, 0.5302, 0.2259, 0.025), "レッスン中1回"),
        El("text", (0.4796, 0.5781, 0.0426, 0.0198), "-"),
        El("text", (0.4296, 0.7812, 0.0889, 0.0271), p_before),
        El("text", (0.6556, 0.7833, 0.0593, 0.024), p_after),
        El("tile", before_tile_box, before_tile_text, tile_class="card"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "思考の基本", tile_class="card"),
        El("tile", (0.0407, 0.9073, 0.0889, 0.0563), "", tile_class="drink"),
    ]
    if include_arrow:
        els.append(El("text", (0.55, 0.7854, 0.0481, 0.0208), "→"))
    if include_after_panel:
        els.append(El("button", after_box, after_panel_text, state="secondary", badge=after_badge))
        els.append(El("tile", after_tile_box, after_tile_text, tile_class="card"))
        if after_badge:
            els.append(El("badge", (after_tile_box[0] + 0.137, after_tile_box[1] + 0.04, 0.0204, 0.0115), ""))
    if before_badge:
        els.append(El("badge", (before_tile_box[0] + 0.137, before_tile_box[1] + 0.04, 0.0204, 0.0115), ""))
    return View(els, ts=ts)


def test_paid_upgrade_modal_merged_panels_verify_and_guard_mismatches():
    """Run #9 W5 `スキルカード強化` modal with merged secondary card panels and `×: キャンセル`:
    verifies exact target + debit (`153 -> 53`) and strictly cancels any card or debit mismatch."""
    from gk.agent import shop_cancel, upgrade_receipt

    # Positive: arrow present + arrow dropped by OCR.
    for include_arrow in (True, False):
        v = _live_merged_panel_upgrade_modal(ts=100.0, include_arrow=include_arrow)
        st = produce.ProduceState(
            "t-upgrade-merged",
            week=5,
            p_points=153,
            deck=["ステップの基本", "思考の基本", "視線の基本"],
        )
        st.consult_upgrade_request = {"target": "思考の基本", "phase": "payment", "ts": 99.0, "price": 100}
        status, btn = upgrade_receipt.verified_payment_button(v, st, "思考の基本", 100)
        assert status == "ok" and btn is not None and btn.text == "強化"
        result: dict[str, Any] = {}
        upgrade_receipt.plan(v, st, produce.parse_upgrade_pick(v), result)
        assert result["recommendation"] == {"upgrade": "思考の基本", "action": "pay_upgrade", "price": 100}
        assert result["planned_tap"] is not None
        assert result["planned_tap"]["label"] == "強化"
        upgrade_receipt.record(st, result["recommendation"], v.ts)
        assert st.p_points == 53
        assert st.consult_upgrade_count == 1
        assert "思考の基本+" in st.deck and "思考の基本" not in st.deck

    # `shop_cancel.cancel_button` recognizes `×: キャンセル` and rejects non-cancel labels.
    v_cancel = _live_merged_panel_upgrade_modal(cancel_text="×: キャンセル")
    assert shop_cancel.cancel_button(v_cancel) is not None
    assert shop_cancel.cancel_button(v_cancel).text == "×: キャンセル"
    v_bad_cancel = _live_merged_panel_upgrade_modal(cancel_text="キャンセル確認")
    assert shop_cancel.cancel_button(v_bad_cancel) is None

    # Strict negative guards: every mismatch must refuse `pay_upgrade` and cancel via `×: キャンセル`.
    mismatch_cases = [
        ("wrong_target", "視線の基本", 0, {}),
        ("swapped_panels", "思考の基本", 0, {"swap_panels": True}),
        ("tile_disagrees", "思考の基本", 0, {"before_tile_text": "視線の基本"}),
        ("before_has_badge", "思考の基本", 0, {"before_badge": True}),
        ("wrong_after_p", "思考の基本", 0, {"p_after": "52"}),
        ("wrong_before_p", "思考の基本", 0, {"p_before": "152"}),
        ("wrong_upgrade_count_cost", "思考の基本", 1, {}),
        ("missing_after_panel", "思考の基本", 0, {"include_after_panel": False}),
    ]
    for label, target, up_count, kwargs in mismatch_cases:
        v_bad = _live_merged_panel_upgrade_modal(ts=100.0, **kwargs)
        st_bad = produce.ProduceState(
            f"t-bad-{label}",
            week=5,
            p_points=153,
            deck=["ステップの基本", "思考の基本", "視線の基本"],
            consult_upgrade_count=up_count,
        )
        st_bad.consult_upgrade_request = {"target": target, "phase": "payment", "ts": 99.0, "price": 100}
        status, btn = upgrade_receipt.verified_payment_button(v_bad, st_bad, target, 100)
        assert status == "mismatch" and btn is None, (label, status, btn)
        res_bad: dict[str, Any] = {}
        upgrade_receipt.plan(v_bad, st_bad, produce.parse_upgrade_pick(v_bad), res_bad)
        assert res_bad["recommendation"]["action"] == "cancel_upgrade", (label, res_bad)
        assert res_bad["planned_tap"] is not None and res_bad["planned_tap"]["label"] == "×: キャンセル", (label, res_bad)


def test_resume_campaign_parked_on_merged_panel_upgrade_payment_modal(tmp_path):
    """`resume_campaign` on a parked Run #9 W5 merged-panel `スキルカード強化` modal recovers cleanly,
    confirms `強化`, debits 100 P (`153 -> 53`), and upgrades `思考の基本` -> `思考の基本+`."""
    runs_dir = produce.runs_dir(tmp_path)
    runs_dir.mkdir(parents=True, exist_ok=True)
    source = "20261223-203358-初-legend-auto"
    (runs_dir / f"{source}.json").write_text(
        json.dumps(
            {
                "run_id": source,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 5,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 153,
                "stats": {"vo": 375, "da": 357, "vi": 524},
                "deck": ["ステップの基本", "視線の基本", "思考の基本"],
                "items": ["天性の才能"],
                "drinks": ["ブーストエキス", "パワフル漢方ドリンク", "スタミナ爆発ドリンク"],
                "consult_upgrade_count": 0,
                "consult_delete_count": 1,
                "campaign_origin": "20261223-190647-初-legend-auto",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [
                    {
                        "step": 14,
                        "week": 5,
                        "screen": "consult",
                        "p_points": 153,
                        "recommendation": {
                            "best": {"kind": "upgrade", "target": "思考の基本", "price": 100},
                        },
                        "planned_tap": {"label": "☃ 強化 100", "point": [0.28, 0.76], "reason": "consult upgrade"},
                    },
                    {
                        "step": 15,
                        "week": 5,
                        "screen": "upgrade_pick",
                        "p_points": 153,
                        "recommendation": {"upgrade": "思考の基本", "action": "select_upgrade", "price": 100},
                        "planned_tap": {"label": "思考の基本", "point": [0.20, 0.71], "reason": "select_upgrade"},
                    },
                    {
                        "step": 16,
                        "week": 5,
                        "screen": "upgrade_pick",
                        "p_points": 153,
                        "recommendation": {"upgrade": "思考の基本", "action": "preview_upgrade", "price": 100},
                        "planned_tap": {"label": "強化", "point": [0.76, 0.91], "reason": "preview_upgrade"},
                    },
                    {
                        "step": 17,
                        "week": 5,
                        "screen": "upgrade_pick",
                        "p_points": 153,
                        "recommendation": {"action": "wait_upgrade", "target": "思考の基本"},
                        "planned_tap": None,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    resume_run = FakeProduceRun(
        [
            _live_merged_panel_upgrade_modal(ts=300.0),
            _live_merged_panel_upgrade_modal(ts=301.2),
            _live_merged_panel_upgrade_modal(ts=302.4),
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "plan": "センス",
            "resume_campaign": source,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(resume_run))
    assert "reached max_steps=1" in out, out
    assert [t[0] for t in resume_run.taps] == ["強化"]
    saved_files = [f for f in sorted(runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime) if f.stem != source]
    saved = json.loads(saved_files[-1].read_text(encoding="utf-8"))
    assert saved["p_points"] == 53
    assert saved["consult_upgrade_count"] == 1
    assert "思考の基本+" in saved["deck"] and "思考の基本" not in saved["deck"]


def test_training_preview_matches_icon_classified_effect_fragment_and_rejects_mismatch():
    """Live Run #9 W9 特別指導 shape: `次のターン、` emitted as tall `kind='icon'` joins `好調4ターン`."""
    from gk.agent import training
    from gk.exam import customs

    entry = customs.master_customs()[customs.fold("なりきりデビル+")]
    v_genki = next(v for v in entry["variants"] if v["picks"] == [0, 1])
    v_cost = next(v for v in entry["variants"] if v["picks"] == [1, 0])
    tile = El("tile", (0.05, 0.3667, 0.2037, 0.1146), "なりきりデビル", "", False, "card")

    def _scene(icon_el: El, *, extra: tuple[El, ...] = ()) -> View:
        return View(
            [
                tile,
                _el("text", "なりきりデビル+", 0.2648, 0.3625, 0.3074, 0.0271),
                _el("text", "`", 0.2778, 0.4021, 0.0574, 0.024),
                _el("text", "集中消費2", 0.3278, 0.401, 0.1667, 0.025),
                _el("text", "3ターン目以降の場合、使用可", 0.2611, 0.4281, 0.4648, 0.0271),
                _el("text", "好調增加量追加+2(3夕ーン)", 0.3389, 0.4573, 0.5093, 0.024),
                icon_el,
                _el("text", "好調4ターン", 0.5889, 0.4854, 0.1944, 0.025),
                _el("text", "元気+9", 0.3333, 0.5083, 0.1852, 0.0344),
                _el("text", "重複不可レッスン中1回", 0.2667, 0.5437, 0.3667, 0.0208),
                *extra,
            ],
            ts=100.0,
        )

    good = _scene(El("icon", (0.2944, 0.4375, 0.2296, 0.0729), "次のターン、"))
    assert training._preview_matches(good, tile, "なりきりデビル+", v_genki["lines"], 0.5917)
    # Wrong variant / base lines must still fail.
    assert not training._preview_matches(good, tile, "なりきりデビル+", v_cost["lines"], 0.5917)
    assert not training._preview_matches(good, tile, "なりきりデビル+", entry["lines"], 0.5917)

    # Decorative symbol/empty icons must not break preview matching.
    with_decor = _scene(
        El("icon", (0.2944, 0.4375, 0.2296, 0.0729), "次のターン、"),
        extra=(
            El("icon", (0.26, 0.48, 0.03, 0.03), ""),
            El("icon", (0.26, 0.51, 0.03, 0.03), "?"),
        ),
    )
    assert training._preview_matches(with_decor, tile, "なりきりデビル+", v_genki["lines"], 0.5917)

    # Mismatched icon text or styled interactive icon must be rejected.
    bad_text = _scene(El("icon", (0.2944, 0.4375, 0.2296, 0.0729), "集中+9"))
    assert not training._preview_matches(bad_text, tile, "なりきりデビル+", v_genki["lines"], 0.5917)
    styled_icon = _scene(El("icon", (0.2944, 0.4375, 0.2296, 0.0729), "次のターン、", state="primary"))
    assert not training._preview_matches(styled_icon, tile, "なりきりデビル+", v_genki["lines"], 0.5917)


def test_training_debit_receipt_lines_promotes_catalogued_icon_effect_and_blocks_bogus_icon():
    """`receipt_lines` promotes a preview `icon` fragment only when it joins a catalogued effect."""
    import os
    from gk.agent import training_debit
    from gk.exam import _rust, customs

    entry = customs.master_customs()[customs.fold("なりきりデビル+")]

    def _modal(*extra: El) -> View:
        return View(
            [
                _el("text", "-70", 0.26, 0.07, 0.09, 0.03),
                _el("text", "P", 0.41, 0.08, 0.02, 0.015),
                _el("text", "133", 0.51, 0.07, 0.10, 0.03),
                _el("button", training_debit.HEADER, 0.20, 0.15, 0.60, 0.05, state="secondary"),
                _el("text", training_debit.PROMPT, 0.10, 0.23, 0.80, 0.03),
                _el("button", "元気追加", 0.35, 0.29, 0.30, 0.05, state="primary"),
                _el("text", "70", 0.47, 0.35, 0.06, 0.025),
                _el("text", "実行後", 0.42, 0.40, 0.16, 0.025),
                El("tile", (0.05, 0.44, 0.20, 0.12), "なりきりデビル", "", False, "card"),
                _el("text", "なりきりデビル+", 0.27, 0.44, 0.30, 0.025),
                _el("text", "集中消費2", 0.32, 0.47, 0.16, 0.022),
                _el("text", "3ターン目以降の場合、使用可", 0.27, 0.495, 0.46, 0.022),
                _el("text", "好調增加量追加+2(3夕ーン)", 0.33, 0.52, 0.50, 0.022),
                El("icon", (0.29, 0.50, 0.22, 0.068), "次のターン、"),
                _el("text", "好調4ターン", 0.58, 0.545, 0.19, 0.022),
                _el("text", "元気+9", 0.33, 0.57, 0.18, 0.025),
                _el("text", "重複不可レッスン中1回", 0.27, 0.60, 0.36, 0.02),
                _el("button", "133", 0.25, 0.68, 0.15, 0.04, state="secondary"),
                _el("button", "→", 0.45, 0.68, 0.08, 0.04, state="secondary"),
                _el("button", "63", 0.58, 0.68, 0.15, 0.04, state="secondary"),
                _el("button", "キャンセル", 0.12, 0.82, 0.35, 0.06, state="secondary"),
                _el("button", "実行する", 0.52, 0.82, 0.35, 0.06, state="primary"),
                *extra,
            ],
            ts=200.0,
        )

    cleaned = training_debit.receipt_lines(_modal())
    promoted = [e for e in cleaned.elements if e.text == "次のターン、好調4ターン"]
    assert len(promoted) == 1 and promoted[0].kind == "text"
    assert abs(promoted[0].box[1] - 0.545) < 1e-6

    quote = {
        "name": "なりきりデビル+",
        "card_id": entry["id"],
        "previous": [0, 0],
        "option": "元気追加",
        "next": [0, 1],
        "cost": 70,
        "balance": 133,
    }
    reason = "confirm verified training at 70P なりきりデビル+ 元気追加 0,1"
    rust_mod = _rust.load()
    if hasattr(rust_mod, "guard_check_training"):
        customs_path = (
            Path(os.environ.get("GK_DATA") or Path(__file__).resolve().parents[3] / "data")
            / "master"
            / "customs.json"
        )
        quote_json = json.dumps(quote, ensure_ascii=False)
        ok = rust_mod.guard_check_training(cleaned, "実行する", reason, str(customs_path), quote_json)
        assert ok["decision"] == "allow", ok

        bad_cleaned = training_debit.receipt_lines(
            _modal(El("icon", (0.60, 0.57, 0.18, 0.025), "勝手な効果"))
        )
        assert any(e.kind == "icon" and e.text == "勝手な効果" for e in bad_cleaned.elements)
        blocked = rust_mod.guard_check_training(bad_cleaned, "実行する", reason, str(customs_path), quote_json)
        assert blocked["decision"] == "block", blocked


def test_training_picker_leaves_own_unpaid_preview_when_reevaluation_is_nonpositive(monkeypatch):
    """If resuming on our own `select_custom_option` preview re-evaluates non-positive, tap `一覧に戻る`."""
    import numpy as np
    from gk.agent import training
    from gk.exam import customs

    entry = customs.master_customs()[customs.fold("なりきりデビル+")]
    v_genki = next(v for v in entry["variants"] if v["picks"] == [0, 1])
    pending_record = {
        "effects": [{"kind": "add", "to": "元気+9", "after": "次のターン、好調4ターン"}],
        "source": "master",
        "picks": ["元気追加"],
        "pick_counts": [0, 1],
    }

    def _picker_view(fee_text: str = "-70") -> View:
        return View(
            [
                _el("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
                _el("text", "P", 0.413, 0.0802, 0.0241, 0.0146),
                _el("text", "133", 0.5093, 0.0719, 0.1, 0.0312),
                _el("text", fee_text, 0.2593, 0.0729, 0.0907, 0.0312),
                El("tile", (0.05, 0.1354, 0.2037, 0.1135), "なりきりデビル", "", False, "card"),
                _el("text", "なりきりデビル+", 0.2648, 0.1313, 0.3056, 0.0281),
                _el("text", "集中消費2", 0.3278, 0.1698, 0.1667, 0.025),
                _el("text", "3ターン目以降の場合、使用可", 0.2611, 0.1969, 0.4648, 0.0271),
                _el("text", "好調增加量追加+2(3夕ン)", 0.337, 0.224, 0.513, 0.0281),
                _el("text", "次のターン、", 0.2944, 0.2542, 0.2278, 0.024),
                _el("text", "好調4ターン", 0.587, 0.2542, 0.1963, 0.025),
                _el("text", "重複不可レッスン中1回", 0.2667, 0.2844, 0.3667, 0.0208),
                El("tile", (0.05, 0.3667, 0.2037, 0.1146), "なりきりデビル", "", False, "card"),
                _el("text", "なりきりデビル+", 0.2648, 0.3625, 0.3074, 0.0271),
                _el("text", "集中消費2", 0.3278, 0.401, 0.1667, 0.025),
                _el("text", "3ターン目以降の場合、使用可", 0.2611, 0.4281, 0.4648, 0.0271),
                _el("text", "好調增加量追加+2(3夕ーン)", 0.3389, 0.4573, 0.5093, 0.024),
                El("icon", (0.2944, 0.4375, 0.2296, 0.0729), "次のターン、"),
                _el("text", "好調4ターン", 0.5889, 0.4854, 0.1944, 0.025),
                _el("text", "元気+9", 0.3333, 0.5083, 0.1852, 0.0344),
                _el("text", "重複不可レッスン中1回", 0.2667, 0.5437, 0.3667, 0.0208),
                _el("text", "カスタマイズメニュー", 0.3519, 0.5917, 0.2981, 0.0208),
                _el("text", "あと1回", 0.1315, 0.6115, 0.1278, 0.0219),
                _el("text", "あと1回", 0.4333, 0.6115, 0.1426, 0.0208),
                _el("button", "集中コスト値- ?", 0.0593, 0.6281, 0.2741, 0.0708, state="primary"),
                _el("button", "元気追加 ?", 0.363, 0.6281, 0.2741, 0.0708, state="primary"),
                _el("text", "40", 0.1889, 0.6792, 0.0519, 0.0219),
                _el("text", "70", 0.4907, 0.6802, 0.0556, 0.0208),
                _el("button", "合計あと1回", 0.5833, 0.7844, 0.213, 0.0396, state="dim"),
                _el("button", "一覧に戻る", 0.1204, 0.8167, 0.3537, 0.0625, state="secondary"),
                _el("button", "実行する", 0.513, 0.8167, 0.3537, 0.0604, state="primary"),
            ],
            ts=300.0,
        )

    def _state() -> produce.ProduceState:
        st = produce.ProduceState(
            run_id="w9-superseded-preview",
            week=9,
            midterm_week=10,
            total_weeks=18,
            p_points=133,
            deck=["なりきりデビル+"],
            tokubetsu_target_card="なりきりデビル+",
            tokubetsu_target_option="元気追加",
            tokubetsu_selected_slot=[8, 7],
            tokubetsu_pending_cost=70,
            tokubetsu_pending_variant=dict(pending_record),
        )
        st.prior_history = [
            {
                "week": 9,
                "screen": "consult",
                "p_points": 133,
                "recommendation": {
                    "best": {
                        "kind": "select_custom_option",
                        "target": "なりきりデビル+",
                        "option": "元気追加",
                        "cost": 70,
                        "variant": dict(pending_record),
                    }
                },
                "planned_tap": {"label": "元気追加", "point": [0.5, 0.66], "reason": "preview"},
            }
        ]
        return st

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))
    monkeypatch.setattr(produce, "_rank_training", lambda *_a, **_kw: None)

    v = _picker_view("-70")
    cs = produce.parse_consult_screen(v)
    header = v.find("カスタマイズメニュー")
    execute = [e for e in v.all("button") if produce._clean(e.text) == "実行する"]
    res = training._picker(v, cs, _state(), {"parsed": {"training": {"ranked": []}}}, frame, 16, header, execute)
    assert res["recommendation"]["best"]["kind"] == "cancel_custom_picker"
    assert res["planned_tap"]["label"] == "一覧に戻る"

    # Negative guard: mismatched fee overlay must NOT leave.
    v_bad_fee = _picker_view("-40")
    cs_bad = produce.parse_consult_screen(v_bad_fee)
    res_bad = training._picker(
        v_bad_fee, cs_bad, _state(), {"parsed": {"training": {"ranked": []}}}, frame, 16,
        v_bad_fee.find("カスタマイズメニュー"),
        [e for e in v_bad_fee.all("button") if produce._clean(e.text) == "実行する"],
    )
    assert res_bad["planned_tap"] is None
    assert res_bad["recommendation"]["best"]["reason"] == "no verified positive training option"


def test_rank_training_cached_bypasses_local_cache_during_terminal_fresh_recheck(monkeypatch):
    """During `terminal.scout` post-sim `fresh=True` verification, `_rank_training_cached`
    must delegate to `produce._rank_training` so `session['keys']` matches pass 1."""
    from gk.agent import terminal, training

    st = produce.ProduceState(
        run_id="w9-fresh-recheck",
        week=9,
        midterm_week=10,
        total_weeks=18,
        p_points=133,
        deck=["なりきりデビル+"],
        terminal_version=1,
    )
    steps = produce._training_steps("なりきりデビル+", st)
    calls = []

    def stub_rank(cfg, name, affordable, audit, deals, *, state=None):
        calls.append(name)
        sess = terminal._session.get()
        if sess is not None:
            sess["keys"].append(("training", name))
        return None

    monkeypatch.setattr(produce, "_rank_training", stub_rank)
    monkeypatch.setattr(produce, "_DEFAULT_RANK_TRAINING", stub_rank)
    training._RANK_CACHE.clear()

    sess1 = {"cache": {}, "keys": [], "fresh": False, "miss": False}
    tok = terminal._session.set(sess1)
    try:
        training._rank_training_cached(st, "なりきりデビル+", steps, {"ranked": []}, 16)
        assert len(calls) == 1
        assert sess1["keys"] == [("training", "なりきりデビル+")]

        # Pass 2: fresh post-simulation recheck must still record session["keys"]!
        sess1.update(fresh=True, keys=[])
        training._rank_training_cached(st, "なりきりデビル+", steps, {"ranked": []}, 16)
        assert len(calls) == 2
        assert sess1["keys"] == [("training", "なりきりデビル+")]
    finally:
        terminal._session.reset(tok)
        training._RANK_CACHE.clear()


def test_w9_narikiri_devil_blurred_hud_153_and_tall_icon_genki9_modal_verify(monkeypatch):
    """Live Run #9 W9 (`20261223-212628-初-legend-auto` step 5): `カスタマイズ実行確認` modal
    with blurred background HUD `'153'` (for `p_points=133`) and tall merged `icon '元気+9'`
    spanning `y=0.4646..0.5688` must verify in Python + Rust while keeping all foreground
    modal debit/effect/card guards strict.
    """
    import os
    from dataclasses import replace
    from gk.agent import produce_guard, training, training_debit
    from gk.exam import customs

    entry = customs.master_customs()[customs.fold("なりきりデビル+")]
    variant_record = {
        "effects": [{"kind": "add", "to": "元気+9", "after": "次のターン、好調4ターン"}],
        "source": "master",
        "picks": ["元気追加"],
        "pick_counts": [0, 1],
    }

    st = produce.ProduceState(
        run_id="run9-w9-narikiri",
        campaign_origin="20261223-190647-初-legend-auto",
        week=9,
        midterm_week=10,
        total_weeks=18,
        p_points=133,
        deck=["なりきりデビル+", "無自覚チャーム+", "願いの力+"],
        tokubetsu_target_card="なりきりデビル+",
        tokubetsu_selected_slot=[4, 7],
        tokubetsu_target_option="元気追加",
        tokubetsu_pending_cost=70,
        tokubetsu_pending_variant=variant_record,
    )
    st.prior_history = [
        {"week": 9, "screen": "week_schedule", "dry_run": False,
         "recommendation": {"kind": "special_guidance"},
         "planned_tap": {"label": "特別指導", "point": [0.5, 0.7]}},
    ]

    raw_elements = [
        _el("button", "-70", 0.0556, 0.025, 0.3963, 0.099, state="secondary"),
        _el("button", "カスタマイズ実行確認", 0.037, 0.1417, 0.7667, 0.049, state="secondary"),
        _el("text", "P", 0.4111, 0.3219, 0.0278, 0.0146),
        _el("text", "元気追加", 0.4241, 0.2781, 0.1519, 0.0281),
        _el("text", "70", 0.4889, 0.3167, 0.0593, 0.025),
        El("icon", (0.3648, 0.4646, 0.1833, 0.1042), "元気+9"),
        _el("button", "133", 0.0741, 0.6604, 0.4148, 0.075, state="secondary"),
        _el("button", "→", 0.4889, 0.6604, 0.1519, 0.075, state="secondary"),
        _el("button", "63", 0.6407, 0.6604, 0.2852, 0.075, state="secondary"),
        _el("button", "×キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "実行する", 0.5222, 0.8771, 0.35, 0.0583, state="primary"),
        _el("text", "45/45", 0.4574, 0.0521, 0.137, 0.0281),
        _el("text", "P", 0.413, 0.0938, 0.0259, 0.0146),
        _el("text", "153", 0.5074, 0.0844, 0.0981, 0.0312),
        _el("text", "Pポイントを消費して以下のカスタマイズを実行します", 0.0852, 0.2188, 0.8204, 0.0208),
        _el("text", "実行後", 0.0759, 0.3573, 0.1204, 0.0302),
        _el("text", "9", 0.2278, 0.4125, 0.0278, 0.0135),
        _el("text", "なりきりデビル+", 0.2926, 0.4031, 0.3074, 0.0271),
        _el("text", "M", 0.3093, 0.4323, 0.0463, 0.0208),
        _el("text", "集中消費2", 0.3556, 0.4281, 0.1704, 0.0281),
        El("text", (0.2907, 0.4573, 0.463, 0.024), "3夕ーン目以降の場合、使用可", "", True),
        _el("text", "好調增加量追加+2(3夕一)", 0.3667, 0.4854, 0.5093, 0.024),
        _el("text", "次のターン、", 0.3241, 0.5135, 0.2333, 0.025),
        _el("text", "好調4ターン", 0.6148, 0.5135, 0.1981, 0.025),
        _el("text", "重複不可レッスン中1回", 0.2944, 0.5698, 0.3685, 0.024),
        _el("text", "次回以降表示しない", 0.3593, 0.7729, 0.3111, 0.0208),
        _el("text", "「メニュー>設定」からいつでも変更できます。", 0.1889, 0.8104, 0.6241, 0.0229),
        El("badge", (0.237, 0.45, 0.0204, 0.0115), ""),
        El("tile", (0.0778, 0.4031, 0.2, 0.1125), "なりきりデビル", "", False, "card"),
        El("tile", (0.0519, 0.9062, 0.0889, 0.0552), "ブーストエキス", "", False, "drink"),
    ]
    view = View(raw_elements, ts=1798061371.73)

    # 1. `receipt_lines` trims tall `icon '元気+9'` to its unoccupied bottom band after `次のターン、好調4ターン`.
    cleaned = training_debit.receipt_lines(view)
    genki = [e for e in cleaned.elements if e.text == "元気+9"]
    next_turn = [e for e in cleaned.elements if e.text == "次のターン、好調4ターン"]
    assert len(genki) == 1 and genki[0].kind == "text"
    assert len(next_turn) == 1
    assert next_turn[0].centre[1] < genki[0].centre[1] < 0.5818
    assert genki[0].box[3] <= 0.04

    # 2. Blurred top-center HUD `'153'` is not treated as incomplete, and both Python verify + Rust guard allow.
    assert not training_debit._incomplete_debit(view, st)
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))
    step = training_debit.quoted_step(st)
    btn = training_debit.verify(view, st, step, object())
    assert btn is not None and btn.text == "実行する"

    reason = "confirm verified training at 70P なりきりデビル+ 元気追加 0,1"
    st.training_execution = (view.ts, btn.centre, reason)
    data_dir = Path(os.environ.get("GK_DATA") or Path(__file__).resolve().parents[3] / "data")
    guard = produce_guard.ProduceGuard()
    audit = guard.check_training(view, "実行する", reason, btn.centre, st, data_dir)
    assert audit["decision"] == "allow", audit

    # 3. Foreground modal tamper and off-center / non-numeric HUD anomalies remain strictly blocked.
    mutations = [
        ("modal_from_153", lambda els: [replace(e, text="153") if e.kind == "button" and e.text == "133" else e for e in els]),
        ("modal_to_83", lambda els: [replace(e, text="83") if e.kind == "button" and e.text == "63" else e for e in els]),
        ("modal_cost_40", lambda els: [replace(e, text="40") if e.kind == "text" and e.text == "70" else e for e in els]),
        ("projection_40", lambda els: [replace(e, text="-40") if e.text == "-70" else e for e in els]),
        ("option_mismatch", lambda els: [replace(e, text="集中コスト値-") if e.text == "元気追加" else e for e in els]),
        ("effect_mismatch", lambda els: [replace(e, text="元気+8") if e.text == "元気+9" else e for e in els]),
        ("card_mismatch", lambda els: [replace(e, text="楽観的") if e.tile_class == "card" else e for e in els]),
        ("hud_off_center", lambda els: [replace(e, box=(0.80, 0.0844, 0.0981, 0.0312)) if e.text == "153" else e for e in els]),
        ("hud_garbled", lambda els: [replace(e, text="1?3") if e.text == "153" else e for e in els]),
        ("hud_single_S", lambda els: [replace(e, text="S") if e.text == "153" else e for e in els]),
        ("hud_leading_zero", lambda els: [replace(e, text="0153") if e.text == "153" else e for e in els]),
    ]
    for label_mut, mut in mutations:
        bad_view = replace(view, elements=mut(view.elements))
        assert training_debit.verify(bad_view, st, step, object()) is None, f"verify allowed {label_mut}"
        st.training_execution = (bad_view.ts, btn.centre, reason)
        with pytest.raises(produce_guard.GuardBlocked):
            guard.check_training(bad_view, "実行する", reason, btn.centre, st, data_dir)


def test_week_schedule_heart_prefixed_stamina_and_reread(monkeypatch) -> None:
    """Heart-prefixed slash-misread stamina (`❤37145`) parses cleanly and triggers zoomed reread fallback."""
    from dataclasses import replace
    from types import SimpleNamespace

    base_elements = [
        _el("button", "審查基准 300", 0.7333, 0.0187, 0.2222, 0.0917),
        _el("button", "150", 0.3889, 0.0729, 0.2222, 0.0333),
        _el("text", "中間まで", 0.0944, 0.0281, 0.1222, 0.0219),
        _el("text", "5週", 0.0907, 0.0552, 0.1315, 0.0563),
        _el("text", "❤37145", 0.4019, 0.0385, 0.2000, 0.0323),
        _el("text", "498", 0.6722, 0.5240, 0.1130, 0.0396),
        _el("text", "73000", 0.2611, 0.5594, 0.0963, 0.0229),
        _el("text", "3000", 0.4667, 0.5604, 0.0889, 0.0219),
        _el("text", "20.1%", 0.2296, 0.5854, 0.1296, 0.0208),
        _el("text", "22.8%", 0.4278, 0.5854, 0.1352, 0.0219),
        _el("text", "28.0%", 0.6259, 0.5854, 0.1352, 0.0208),
        _el("text", "行動を選択してくださ", 0.3426, 0.6625, 0.2815, 0.0240),
        _el("text", "おでかけ", 0.1981, 0.8292, 0.1537, 0.0281),
        _el("text", "相談", 0.4556, 0.8271, 0.0889, 0.0312),
        _el("text", "活動支給", 0.6481, 0.8271, 0.1556, 0.0323),
    ]
    ws = produce.parse_week_status(View(base_elements, ts=1.0))
    assert ws.week == 5
    assert ws.stamina == 37
    assert ws.max_stamina == 45
    assert ws.p_points == 150

    # Heart icon shifted slightly left (x=0.38) still parses cleanly.
    shifted = [replace(e, box=(0.38, 0.0385, 0.20, 0.0323)) if e.text == "❤37145" else e for e in base_elements]
    ws_shifted = produce.parse_week_status(View(shifted, ts=1.0))
    assert (ws_shifted.stamina, ws_shifted.max_stamina) == (37, 45)

    # Unparseable heart-prefixed stamina (`❤37!45`) is still picked up by `_reread_week_stamina`.
    garbled = [replace(e, text="❤37!45") if e.text == "❤37145" else e for e in base_elements]
    seen_boxes: list[tuple[float, float, float, float]] = []

    async def fake_reread_crop_text(frame, box, reader, *, scale=2):
        seen_boxes.append(box)
        return "37/45"

    class FakeRun:
        service = SimpleNamespace(reader=object())

        async def frame(self):
            return object()

    monkeypatch.setattr(produce, "_reread_crop_text", fake_reread_crop_text)
    updated = asyncio.run(produce._reread_week_stamina(FakeRun(), View(garbled, ts=1.0)))
    ws_updated = produce.parse_week_status(updated)
    assert seen_boxes == [(0.4019, 0.0385, 0.2000, 0.0323)]
    assert (ws_updated.stamina, ws_updated.max_stamina, ws_updated.p_points) == (37, 45, 150)

    # `_reread_week_p_points` still locates the stamina anchor when prefixed with `❤`.
    no_pp = [e for e in base_elements if e.text != "150"]

    async def fake_reread_pp(frame, box, reader, *, scale=2):
        return "150"

    monkeypatch.setattr(produce, "_reread_crop_text", fake_reread_pp)
    updated_pp = asyncio.run(produce._reread_week_p_points(FakeRun(), View(no_pp, ts=1.0)))
    ws_pp = produce.parse_week_status(updated_pp)
    assert (ws_pp.stamina, ws_pp.max_stamina, ws_pp.p_points) == (37, 45, 150)


def test_w17_delete_confirm_split_panel_adjacent_tile():
    """Live regression (Run #10 W17 `20261224-035601-初-legend-葛城リーリヤ_Agitato_` step 116):
    `_verified_delete_receipt` verifies the `スキルカード削除` modal when the white card panel is
    split into a left icon companion button (`38`) + right card panel (`トークタイム+`) or when the
    tile sits immediately to the left of the right card panel on the same vertical row, while
    strictly rejecting name/`+`/tile/debit/geometry mismatches and stray buttons.
    """

    def _w17_split_modal(
        *,
        panel_text: str = "トークタイム+",
        tile_name: str = "トークタイム",
        tile_box: tuple[float, float, float, float] = (0.0944, 0.6167, 0.1778, 0.1),
        before_p: str = "300",
        after_p: str = "200",
        with_left_panel: bool = True,
        left_panel_text: str = "38",
        left_panel_box: tuple[float, float, float, float] = (0.0778, 0.6073, 0.15, 0.1406),
        ts: float = 1798085312.51,
    ) -> View:
        els = [
            _el("button", "削除", 0.0, 0.0219, 0.3944, 0.0437, state="dim"),
            _el("icon", "38", 0.0259, 0.0146, 0.1037, 0.1031),
            _el("button", "カスタマイズ確認", 0.0481, 0.2083, 0.2056, 0.0375, state="dim"),
            _el("button", "スキルカード削除", 0.037, 0.4844, 0.7667, 0.049, state="dim"),
            _el("button", panel_text, 0.2278, 0.6073, 0.6944, 0.1406, state="secondary"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("text", "トークタイム+", 0.2759, 0.0833, 0.2667, 0.025),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", 0.0704, 0.5615, 0.787, 0.0208),
            _el("text", "好調状態の場合、使用可", 0.3444, 0.6542, 0.3796, 0.024),
            _el("text", "パラメータ+38", 0.3056, 0.6823, 0.2815, 0.024),
            _el("text", "レッスン中1回", 0.287, 0.7115, 0.2241, 0.024),
            _el("text", before_p, 0.4296, 0.7823, 0.0889, 0.026),
            _el("text", "→", 0.55, 0.7854, 0.0481, 0.0208),
            _el("text", after_p, 0.6444, 0.7844, 0.0796, 0.0229),
            _el("badge", "", 0.2315, 0.6562, 0.0204, 0.0115),
            _el("tile", tile_name, *tile_box),
            _el("tile", "トークタイム", 0.05, 0.0854, 0.2, 0.1125),
            _el("tile", "ステップの基本", 0.1111, 0.3104, 0.1667, 0.0927),
        ]
        if with_left_panel:
            els.insert(4, _el("button", left_panel_text, *left_panel_box, state="secondary"))
        return _view(*els, ts=ts)

    target = "トークタイム+"
    st = produce.ProduceState(
        run_id="t-w17-split-delete-panel",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=300,
        consult_delete_count=0,
        deck=["ステップの基本", target],
        dry_run=False,
        consult_delete_request={"kind": "delete", "target": target, "price": 100},
    )

    # Positive: exact live split-panel modal and single right-panel with left-adjacent tile.
    assert produce._verified_delete_receipt(_w17_split_modal(), target, st, "削除") == 100
    assert produce._verified_delete_receipt(_w17_split_modal(with_left_panel=False), target, st, "削除") == 100

    # Negative guards: card name / `+` suffix / tile / debit / geometry / stray companion.
    assert produce._verified_delete_receipt(_w17_split_modal(panel_text="トークタイム"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_split_modal(tile_name="ステップの基本"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_split_modal(after_p="180"), target, st, "削除") is None
    assert produce._verified_delete_receipt(_w17_split_modal(before_p="290", after_p="190"), target, st, "削除") is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(with_left_panel=False, tile_box=(0.0944, 0.57, 0.1778, 0.03)), target, st, "削除"
    ) is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(with_left_panel=False, tile_box=(0.01, 0.6167, 0.08, 0.1)), target, st, "削除"
    ) is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(left_panel_text="ステップの基本"), target, st, "削除"
    ) is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(left_panel_box=(0.0778, 0.72, 0.15, 0.04)), target, st, "削除"
    ) is None

    # Un-upgraded target must reject `+` panel or `+` tile.
    st_base = produce.ProduceState.from_dict(st.to_dict())
    st_base.deck = ["ステップの基本", "トークタイム"]
    st_base.consult_delete_request = {"kind": "delete", "target": "トークタイム", "price": 100}
    assert produce._verified_delete_receipt(_w17_split_modal(), "トークタイム", st_base, "削除") is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(panel_text="トークタイム", tile_name="トークタイム+"), "トークタイム", st_base, "削除"
    ) is None
    assert produce._verified_delete_receipt(
        _w17_split_modal(panel_text="トークタイム", tile_name="トークタイム"), "トークタイム", st_base, "削除"
    ) == 100


def test_week_schedule_tooltip_anchored_reread_confirms_class_and_guards_mismatches():
    import numpy as np
    from types import SimpleNamespace

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    tooltip_box = (0.1926, 0.6062, 0.6148, 0.0823)
    class_tooltip = "選択肢により様々な効果が発生します。 主に体力を消費しパラメータを獲得します。"

    def _w1_occluded_view(tooltip_text: str = class_tooltip, *extra) -> View:
        return _view(
            _el("button", "中間まで 9週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("button", "45/45 100", 0.3667, 0.0094, 0.2667, 0.1, state="secondary"),
            _el("text", "審査基準", 0.7833, 0.026, 0.1204, 0.0219),
            _el("text", "300", 0.7481, 0.0667, 0.063, 0.0198),
            _el("icon", "P手帳", 0.8148, 0.4813, 0.1296, 0.0906),
            _el("text", "/3000", 0.25, 0.5563, 0.113, 0.0292),
            _el("text", "/3000", 0.4537, 0.5615, 0.1019, 0.0187),
            _el("icon", "19.4%", 0.2315, 0.5177, 0.1259, 0.0875),
            _el("button", "21.4%", 0.3611, 0.5729, 0.2704, 0.05, state="dim"),
            _el("text", "36.6%", 0.6556, 0.5865, 0.1019, 0.0187),
            _el("button", tooltip_text, *tooltip_box, state="secondary"),
            *extra,
            ts=100.0,
        )

    def _crop_reader(elements):
        """Fake reader mapping normalized full-frame element boxes into padded 2x crop coordinates."""
        fh, fw = frame.shape[:2]
        bx, by, bw, bh = tooltip_box
        x0 = int(bx * fw)
        y0 = int((by + bh) * fh)
        scale = 2
        pad = 24

        def _read(padded):
            ph, pw = padded.shape[:2]
            out = []
            for kind, text, (gx, gy, gw, gh) in elements:
                ex = ((gx * fw - x0) * scale + pad) / pw
                ey = ((gy * fh - y0) * scale + pad) / ph
                ew = (gw * fw * scale) / pw
                eh = (gh * fh * scale) / ph
                out.append({"kind": kind, "text": text, "box": [ex, ey, ew, eh], "score": 0.99})
            return {"elements": out}

        return _read

    class _FakeRun:
        def __init__(self, reader):
            self.service = SimpleNamespace(reader=reader)

        async def frame(self):
            return frame

    recovered_class = [
        ("text", "授業", (0.4621, 0.8177, 0.0759, 0.0255)),
        ("text", "SELECT", (0.4370, 0.8542, 0.1213, 0.0240)),
    ]

    # 1. Positive (active last_week_pick, e.g. Live Run #11 step 51): confirms 授業 instead of wait_week_confirm.
    st_active = produce.ProduceState(
        run_id="w1-active-class",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=100,
        dry_run=False,
    )
    st_active.last_week_pick = {
        "week": 1,
        "kind": "class",
        "stat": None,
        "label": "授業",
        "point": [0.5, 0.8427],
        "box": [0.4574, 0.8271, 0.0852, 0.0312],
        "waits": 0,
    }
    v_active = _w1_occluded_view()
    guard = ProduceGuard()
    rep_active = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_class)), v_active, st_active, 8, guard)
    )
    assert rep_active["screen"] == "week_schedule"
    assert rep_active["recommendation"]["kind"] == "confirm_selected"
    assert rep_active["planned_tap"] is not None
    assert rep_active["planned_tap"]["label"] == "授業"
    assert produce._anchored_tap(v_active, rep_active["planned_tap"])
    assert guard.check_tap(v_active, rep_active["planned_tap"]["label"], rep_active["planned_tap"]["reason"])["decision"] == "allow"
    assert st_active.last_week_pick is None

    # 2. Positive (parked/resumed W1 with last_week_pick=None, e.g. resume_campaign on step 54): confirms 授業.
    st_resume = produce.ProduceState(
        run_id="w1-resume-class",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=100,
        dry_run=False,
    )
    v_resume = _w1_occluded_view()
    rep_resume = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_class)), v_resume, st_resume, 8, guard)
    )
    assert rep_resume["screen"] == "week_schedule"
    assert rep_resume["recommendation"]["kind"] == "confirm_selected"
    assert rep_resume["planned_tap"] is not None
    assert rep_resume["planned_tap"]["label"] == "授業"
    assert produce._anchored_tap(v_resume, rep_resume["planned_tap"])

    # 3. Negative mismatch guard: tooltip says 相談 while crop shows 授業 + SELECT -> must NOT confirm.
    st_mismatch_tip = produce.ProduceState.from_dict(st_active.to_dict())
    st_mismatch_tip.last_week_pick = {
        "week": 1, "kind": "class", "stat": None, "label": "授業", "point": [0.5, 0.8427], "waits": 0,
    }
    v_mismatch_tip = _w1_occluded_view(
        "様々なメリット効果を得られます。 Pポイントを消費し、",
        _el("icon", "休む", 0.8556, 0.6281, 0.0778, 0.0771),
    )
    rep_mismatch_tip = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_class)), v_mismatch_tip, st_mismatch_tip, 8, guard)
    )
    assert rep_mismatch_tip["screen"] == "week_schedule"
    assert rep_mismatch_tip["planned_tap"] is None
    assert rep_mismatch_tip["recommendation"]["kind"] == "wait_week_confirm"

    # 4. Negative mismatch guard: last_week_pick was 相談 while crop + tooltip show 授業 -> must NOT confirm.
    st_mismatch_pick = produce.ProduceState.from_dict(st_active.to_dict())
    st_mismatch_pick.last_week_pick = {
        "week": 1, "kind": "consult", "stat": None, "label": "相談", "point": [0.5, 0.8427], "waits": 0,
    }
    v_mismatch_pick = _w1_occluded_view()
    rep_mismatch_pick = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_class)), v_mismatch_pick, st_mismatch_pick, 8, guard)
    )
    assert rep_mismatch_pick["screen"] == "week_schedule"
    assert rep_mismatch_pick["planned_tap"] is None
    assert rep_mismatch_pick["recommendation"]["kind"] == "wait_week_confirm"

    # 5. Negative guard: missing SELECT badge in 2x OCR -> must NOT confirm.
    st_no_select = produce.ProduceState.from_dict(st_resume.to_dict())
    v_no_select = _w1_occluded_view()
    rep_no_select = asyncio.run(
        produce._scout_live_scene(
            _FakeRun(_crop_reader([("text", "授業", (0.4621, 0.8177, 0.0759, 0.0255))])),
            v_no_select,
            st_no_select,
            8,
            guard,
        )
    )
    assert rep_no_select["screen"] == "week_schedule"
    assert rep_no_select["planned_tap"] is None

    # 6. Negative guard: unrecognized tooltip text -> must NOT confirm 授業.
    st_unknown_tip = produce.ProduceState.from_dict(st_active.to_dict())
    st_unknown_tip.last_week_pick = {
        "week": 1, "kind": "class", "stat": None, "label": "授業", "point": [0.5, 0.8427], "waits": 0,
    }
    v_unknown_tip = _w1_occluded_view(
        "お知らせをご確認ください。",
        _el("icon", "休む", 0.8556, 0.6281, 0.0778, 0.0771),
    )
    rep_unknown_tip = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_class)), v_unknown_tip, st_unknown_tip, 8, guard)
    )
    assert rep_unknown_tip["screen"] == "week_schedule"
    assert rep_unknown_tip["planned_tap"] is None
    assert rep_unknown_tip["recommendation"]["kind"] == "wait_week_confirm"


def test_w1_class_restart_card_reveal_dismisses_without_double_add():
    """Live Run #11 Week 1 step 28 regression: `リスタート` card reveal overlaid on `授業`
    dialogue with `好印象+3` effect text must classify as `popup_reward` (`card_popup`),
    emit a clean dismiss tap on the reveal banner, and NOT double-add `リスタート` when
    the prior `card_pick` `confirm_card` step already added it to `state.deck`."""
    v = _view(
        _el("button", "授業 0三", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("text", "元気+2", 0.2407, 0.7115, 0.1315, 0.0292),
        _el("text", "好印象+3", 0.2463, 0.7417, 0.1556, 0.025),
        _el("text", "田リスタート", 0.3944, 0.6667, 0.2167, 0.0281),
        _el("text", "40/45", 0.4481, 0.051, 0.1519, 0.0281),
        _el("text", "100", 0.5111, 0.0833, 0.1, 0.0302),
        _el("text", "リスタート", 0.4167, 0.6135, 0.1648, 0.0281),
        _el("text", "つかししてるなっ、", 0.3333, 0.7729, 0.3074, 0.0167),
        _el("text", "大丈夫そうですね♪", 0.1, 0.7896, 0.3407, 0.0312),
        El("tile", (0.3519, 0.4281, 0.2981, 0.1854), "リスタート", tile_class="card"),
        ts=280.0,
    )

    # Case 1: Receipt right after `card_pick` `confirm_card` for `リスタート` (with intervening
    # no-tap `unknown` / `event_choice` frames) -> must dismiss cleanly with `receipt_only=True`
    # and keep `deck.count("リスタート") == 1`.
    st_receipt = produce.ProduceState(
        run_id="t-w1-restart-receipt",
        week=1,
        difficulty="legend",
        plan="ロジック",
        deck=["笑顔の基本", "リスタート"],
        prior_history=[
            {
                "step": 23,
                "week": 1,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"pick": "リスタート", "action": "confirm_card"},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
            },
            {"step": 24, "week": 1, "screen": "unknown", "dry_run": False, "planned_tap": None},
            {"step": 25, "week": 1, "screen": "event_choice", "dry_run": False, "planned_tap": None},
        ],
    )
    rep_receipt = produce.scout_scene(v, st_receipt)
    assert rep_receipt["screen"] == "popup_reward"
    assert "card_popup" in rep_receipt["screen_info"]["cues"]
    assert rep_receipt["parsed"]["acquired_card"] == "リスタート"
    assert rep_receipt["recommendation"]["action"] == "dismiss_popup"
    assert rep_receipt["recommendation"]["acquired_card"] == "リスタート"
    assert rep_receipt["recommendation"].get("receipt_only") is True
    assert rep_receipt["planned_tap"] is not None
    assert "リスタート" in rep_receipt["planned_tap"]["label"]
    assert produce._anchored_tap(v, rep_receipt["planned_tap"])
    assert st_receipt.deck.count("リスタート") == 1

    # Case 2: Genuine passive `リスタート` card reveal (no prior `confirm_card`) -> adds once.
    st_passive = produce.ProduceState(
        run_id="t-w1-restart-passive",
        week=1,
        difficulty="legend",
        plan="ロジック",
        deck=["笑顔の基本"],
    )
    rep_passive = produce.scout_scene(v, st_passive)
    assert rep_passive["screen"] == "popup_reward"
    assert rep_passive["recommendation"]["action"] == "dismiss_popup"
    assert not rep_passive["recommendation"].get("receipt_only")
    assert rep_passive["planned_tap"] is not None
    assert st_passive.deck.count("リスタート") == 1


def test_consult_confirm_exit_arms_post_action_transition_for_support_trigger_animation(
    tmp_path: Path, monkeypatch
):
    """Live Run #11 W8->W9 step 361 regression: confirming exit from `相談`/`特別指導`
    (`confirm_exit` / `決定`) must arm `post_action_transition = True` so ~3.5s buttonless
    support/P-item trigger animations (`水も滴る王子様` / `盛り上げ上手`) wait cleanly in the
    `post-action transition` grace window instead of stopping at `unknown screen (4/4)`, while
    prolonged unknown screens (>= 8.0s) still stop safely."""
    monkeypatch.setattr(produce, "UNKNOWN_RETRY_SLEEP_S", 0.0)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_RETRY_SLEEP_S", 0.0)

    confirm_exit_v = _view(
        _el("text", "相談終了確認", 0.35, 0.28, 0.30, 0.04),
        _el("text", "相談を終了してもよろしいですか？", 0.15, 0.42, 0.70, 0.04),
        _el("button", "キャンセル", 0.08, 0.88, 0.38, 0.06, state="secondary"),
        _el("button", "決定", 0.54, 0.88, 0.38, 0.06, state="primary"),
        ts=1798092451.7,
    )
    assert produce.classify_produce_screen(confirm_exit_v) == "consult"

    trigger_frames = [
        _view(_el("text", "水も滴る王子様", 0.25, 0.48, 0.50, 0.04), ts=1798092454.8),
        _view(_el("text", "水も滴る王子様", 0.25, 0.48, 0.50, 0.04), ts=1798092455.6),
        _view(_el("text", "盛り上げ上手", 0.28, 0.48, 0.44, 0.04), ts=1798092456.4),
        _view(_el("text", "盛り上げ上手", 0.28, 0.48, 0.44, 0.04), ts=1798092457.1),
        _view(_el("text", "盛り上げ上手", 0.28, 0.48, 0.44, 0.04), ts=1798092457.9),
    ]
    w9_schedule_v = _view(
        _el("text", "中間まで 1週", 0.05, 0.03, 0.22, 0.04),
        _el("text", "45/45", 0.42, 0.05, 0.14, 0.03),
        _el("text", "360", 0.52, 0.08, 0.10, 0.03),
        _el("text", "241", 0.14, 0.62, 0.10, 0.03),
        _el("text", "706", 0.45, 0.62, 0.10, 0.03),
        _el("text", "930", 0.77, 0.62, 0.10, 0.03),
        _el("text", "行動を選択してください", 0.28, 0.70, 0.44, 0.03),
        _el("button", "特別指導", 0.36, 0.78, 0.28, 0.10, state="primary"),
        ts=1798092458.6,
    )
    assert produce.classify_produce_screen(w9_schedule_v) == "week_schedule"

    r_ok = FakeProduceRun(
        [confirm_exit_v, *trigger_frames, w9_schedule_v],
        args={"dry_run": "0", "max_steps": "7"},
        data_dir=tmp_path / "consult_exit_ok",
    )
    summary = asyncio.run(produce.produce_play(r_ok))
    assert summary.startswith("reached max_steps=7"), summary
    assert [t[0] for t in r_ok.taps] == ["決定", "特別指導"]
    saved = json.loads(next((tmp_path / "consult_exit_ok" / "produce" / "runs").glob("*.json")).read_text())
    assert [e.get("wait_kind") for e in saved["history"][1:6]] == ["post-action transition"] * 5
    assert saved["history"][6]["screen"] == "week_schedule"

    # Prolonged post-confirm_exit unknown animation (>= 8.0s) still stops safely.
    prolonged = [
        _view(_el("text", "盛り上げ上手", 0.28, 0.48, 0.44, 0.04), ts=1798092500.0 + i * 3.0)
        for i in range(5)
    ]
    r_stop = FakeProduceRun(
        [confirm_exit_v, *prolonged],
        args={"dry_run": "0", "max_steps": "10"},
        data_dir=tmp_path / "consult_exit_stop",
    )
    summary_stop = asyncio.run(produce.produce_play(r_stop))
    assert "stopped safely on unknown screen" in summary_stop


def test_w17_schedule_select_badge_without_label_rereads_below_tooltip(tmp_path):
    """W17 SELECT badge with 1x-dropped tile label triggers 2x OCR below tooltip and guards mismatches."""
    import numpy as np
    from types import SimpleNamespace

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    tooltip_box = (0.1926, 0.6062, 0.6148, 0.0792)
    consult_tooltip = "Pポイントを消費し、 様々なメリット効果を得られます。"
    training_tooltip = "スキルカードをカスタマイズできます。"

    def _w17_view(tooltip_text: str = consult_tooltip) -> View:
        return _view(
            _el("button", "最終まで 1週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
            _el("button", "審査基準 950", 0.6259, 0.0146, 0.3315, 0.0969, state="dim"),
            _el("text", "38/45", 0.4093, 0.0396, 0.1907, 0.0292),
            _el("text", "440", 0.5074, 0.0729, 0.1019, 0.0302),
            _el("icon", "842", 0.2296, 0.4583, 0.1537, 0.1042),
            _el("text", "1373", 0.4352, 0.5271, 0.2315, 0.0385),
            _el("icon", "2658", 0.6296, 0.4583, 0.1648, 0.1062),
            _el("icon", "P手帳", 0.8222, 0.4844, 0.1296, 0.0896),
            _el("text", "19.4%", 0.2296, 0.5854, 0.1296, 0.0219),
            _el("button", "/3000 21.4%", 0.3389, 0.5604, 0.3, 0.0625, state="dim"),
            _el("icon", "36.6%", 0.6241, 0.549, 0.1352, 0.0563),
            _el("button", tooltip_text, *tooltip_box, state="secondary"),
            _el("icon", "休む", 0.8259, 0.6146, 0.1296, 0.0896),
            _el("text", "特別指導", 0.5352, 0.8271, 0.1556, 0.0323),
            _el("text", "SELECT", 0.3185, 0.8427, 0.1204, 0.0240),
            ts=1798095225.5,
        )

    def _crop_reader(elements):
        fh, fw = frame.shape[:2]
        bx, by, bw, bh = tooltip_box
        x0 = int(bx * fw)
        y0 = int((by + bh) * fh)
        scale = 2
        pad = 24

        def _read(padded):
            ph, pw = padded.shape[:2]
            out = []
            for kind, text, (gx, gy, gw, gh) in elements:
                ex = ((gx * fw - x0) * scale + pad) / pw
                ey = ((gy * fh - y0) * scale + pad) / ph
                ew = (gw * fw * scale) / pw
                eh = (gh * fh * scale) / ph
                out.append({"kind": kind, "text": text, "box": [ex, ey, ew, eh], "score": 0.99})
            return {"elements": out}

        return _read

    class _FakeRun:
        def __init__(self, reader):
            self.service = SimpleNamespace(reader=reader)

        async def frame(self):
            return frame

    recovered_consult = [
        ("text", "相談", (0.3482, 0.8177, 0.0778, 0.0255)),
        ("text", "特别指導", (0.5426, 0.8318, 0.1417, 0.0234)),
        ("text", "SELECT", (0.3250, 0.8463, 0.1231, 0.0203)),
    ]

    guard = ProduceGuard()

    # 1. Positive (in-session W17 with final_visit_pick="consult"): recovers 相談 and confirms.
    st_active = produce.ProduceState(
        run_id="w17-active-consult",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        stamina=38,
        max_stamina=45,
        p_points=440,
        stats={"vo": 842, "da": 1373, "vi": 2658},
        dry_run=False,
    )
    st_active.final_visit_pick = "consult"
    v_active = _w17_view()
    rep_active = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_consult)), v_active, st_active, 8, guard)
    )
    assert rep_active["screen"] == "week_schedule"
    assert rep_active["recommendation"]["kind"] == "confirm_selected"
    assert rep_active["planned_tap"] is not None
    assert rep_active["planned_tap"]["label"] == "相談"
    assert produce._anchored_tap(v_active, rep_active["planned_tap"])
    assert guard.check_tap(v_active, rep_active["planned_tap"]["label"], rep_active["planned_tap"]["reason"])["decision"] == "allow"
    assert st_active.final_visit_confirmed is True
    assert sum(1 for e in v_active.elements if e.text == "SELECT") == 1

    # 2. Positive (resumed W17 with final_visit_pick=None): recovers prior pick from parent JSON + 相談.
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    parent_id = "20261224-061457-parent"
    (runs_dir / f"{parent_id}.json").write_text(json.dumps({
        "run_id": parent_id,
        "campaign_origin": "origin-1",
        "idol": "葛城リーリヤ【白線】",
        "dry_run": False,
        "history": [
            {
                "step": 357,
                "screen": "week_schedule",
                "week": 17,
                "dry_run": False,
                "recommendation": {"kind": "consult", "action": {"kind": "consult", "label": "相談"}},
                "planned_tap": {"label": "相談", "point": [0.3879, 0.8427]},
            },
            {
                "step": 358,
                "screen": "week_schedule",
                "week": 17,
                "dry_run": False,
                "recommendation": {"kind": "wait_visit", "reason": "unverified schedule badge"},
                "planned_tap": None,
            },
        ],
    }, ensure_ascii=False))
    st_resume = produce.ProduceState(
        run_id="w17-resume-consult",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        stamina=38,
        max_stamina=45,
        p_points=440,
        stats={"vo": 842, "da": 1373, "vi": 2658},
        dry_run=False,
        campaign_origin="origin-1",
        campaign_parent=parent_id,
    )
    st_resume.run_data_dir = tmp_path
    v_resume = _w17_view()
    rep_resume = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_consult)), v_resume, st_resume, 8, guard)
    )
    assert rep_resume["screen"] == "week_schedule"
    assert rep_resume["recommendation"]["kind"] == "confirm_selected"
    assert rep_resume["planned_tap"] is not None
    assert rep_resume["planned_tap"]["label"] == "相談"
    assert st_resume.final_visit_pick == "consult"
    assert st_resume.final_visit_confirmed is True

    # 3. Negative mismatch guard: tooltip describes 特別指導 while 2x OCR above SELECT shows 相談.
    st_mismatch_tip = produce.ProduceState.from_dict(st_active.to_dict())
    st_mismatch_tip.final_visit_confirmed = False
    st_mismatch_tip.final_visit_pick = "consult"
    v_mismatch_tip = _w17_view(tooltip_text=training_tooltip)
    rep_mismatch_tip = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_consult)), v_mismatch_tip, st_mismatch_tip, 8, guard)
    )
    assert rep_mismatch_tip["screen"] == "week_schedule"
    assert rep_mismatch_tip["planned_tap"] is None
    assert rep_mismatch_tip["recommendation"]["kind"] == "wait_visit"
    assert rep_mismatch_tip["recommendation"]["reason"] == "unverified schedule badge"

    # 4. Negative mismatch guard: final_visit_pick="special_guidance" while tooltip + 2x OCR show 相談.
    st_mismatch_pick = produce.ProduceState.from_dict(st_active.to_dict())
    st_mismatch_pick.final_visit_confirmed = False
    st_mismatch_pick.final_visit_pick = "special_guidance"
    v_mismatch_pick = _w17_view()
    rep_mismatch_pick = asyncio.run(
        produce._scout_live_scene(_FakeRun(_crop_reader(recovered_consult)), v_mismatch_pick, st_mismatch_pick, 8, guard)
    )
    assert rep_mismatch_pick["screen"] == "week_schedule"
    assert rep_mismatch_pick["planned_tap"] is None
    assert rep_mismatch_pick["recommendation"]["kind"] == "wait_visit"
    assert rep_mismatch_pick["recommendation"]["reason"] == "waiting for matching venue selection"


def _w17_consult_fresh_vinegar_reveal_view(
    *,
    ts: float = 1798096200.0,
    include_effects: bool = True,
    exit_state: str = "dim",
    exchange_state: str = "dim",
) -> View:
    els = [
        _el("button", "相談", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基準 950", 0.7333, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("icon", "SALE", 0.1185, 0.5396, 0.1111, 0.0948),
        _el("button", "100", 0.0815, 0.6271, 0.1926, 0.025, state="dim"),
        _el("text", "フレッシュビネガー", 0.3241, 0.6635, 0.3593, 0.0344),
        _el("button", "あと1回", 0.0815, 0.8063, 0.1407, 0.025, state="dim"),
        _el("button", "リフレッシュ", 0.0259, 0.8313, 0.2537, 0.0312, state="secondary"),
        _el("button", "交換する", 0.3333, 0.8167, 0.3333, 0.0625, state=exchange_state),
        _el("button", "終了", 0.7852, 0.8167, 0.2148, 0.0625, state=exit_state),
        _el("text", "38/45", 0.45, 0.0396, 0.1481, 0.0292),
        _el("text", "340", 0.5093, 0.0719, 0.1, 0.0312),
        _el("text", "パステル気分+", 0.2833, 0.1354, 0.2667, 0.0281),
        _el("text", "元気+7", 0.4111, 0.174, 0.1259, 0.026),
        _el("text", "75", 0.8241, 0.6302, 0.0333, 0.0167),
        El("tile", (0.0667, 0.1385, 0.2037, 0.1146), "パステル気分", tile_class="card"),
        El("tile", (0.737, 0.5292, 0.1741, 0.0917), "おしゃれハーブティー", tile_class="drink"),
    ]
    if include_effects:
        els.extend([
            _el("text", "手札をすべて", 0.1148, 0.7115, 0.2185, 0.0281),
            _el("text", "レッスン中強化", 0.3148, 0.7125, 0.3111, 0.0271),
            _el("text", "体力回復3", 0.1815, 0.7406, 0.1685, 0.0281),
        ])
    return _view(*els, ts=ts)


def test_consult_bonus_pdrink_reveal_and_resume(tmp_path: Path):
    """Live regression (Run #11 W17 `相談` step 16 `20261224-070629-初-legend-葛城リーリヤ_白線_`):
    A bonus P-drink acquisition reveal (`フレッシュビネガー` + catalogued effect text) over a dimmed
    `相談` shop must be dismissed (not stalled in `wait_shop`), record `フレッシュビネガー` in
    `state.drinks` without double-adding, and resume cleanly via `resume_campaign`."""
    guard = produce.ProduceGuard()
    v = _w17_consult_fresh_vinegar_reveal_view()
    assert produce.inspect_produce_screen(v, guard=guard).kind == "consult"
    assert produce._standalone_drink_reveal(v) is None
    reveal = produce._standalone_drink_reveal(v, allow_dim_consult=True)
    assert reveal is not None and reveal[1] == "フレッシュビネガー"

    st = produce.ProduceState(
        run_id="w17-consult-bonus-drink",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        stamina=38,
        max_stamina=45,
        p_points=340,
        stats={"vo": 842, "da": 1373, "vi": 2658},
        drinks=["ブーストエキス"],
    )
    rep = produce.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "フレッシュビネガー"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "フレッシュビネガー"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "フレッシュビネガー"
    assert rep["planned_tap"]["point"] == pytest.approx([0.3241 + 0.3593 / 2, 0.6635 + 0.0344 / 2], abs=1e-4)
    assert st.drinks == ["ブーストエキス", "フレッシュビネガー"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Re-evaluating the same reveal frame must not double-add the drink.
    rep2 = produce.scout_scene(v, st, guard=guard)
    assert rep2["recommendation"] == {"action": "dismiss_popup", "drink": "フレッシュビネガー"}
    assert st.drinks == ["ブーストエキス", "フレッシュビネガー"]

    # End-to-end `resume_campaign` replay parked on the dimmed `相談` + `フレッシュビネガー` overlay.
    runs_dir = produce.runs_dir(tmp_path)
    run_id = "20261224-070629-初-legend-葛城リーリヤ_白線_"
    saved = produce.ProduceState(
        run_id=run_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=17,
        stamina=38,
        max_stamina=45,
        p_points=340,
        stats={"vo": 842, "da": 1373, "vi": 2658},
        deck=["パステル気分+", "元気な挨拶"],
        drinks=["ブーストエキス"],
        items=["ほっこりまんぷく"],
        consult_delete_count=1,
        consult_upgrade_count=1,
        campaign_origin=run_id,
        started_at=1798096000.0,
        updated_at=1798096049.0,
    )
    saved.history = [
        {
            "ts": 1798096005.0,
            "step": 1,
            "screen": "week_schedule",
            "week": 17,
            "p_points": 440,
            "recommendation": {"kind": "confirm_selected"},
            "planned_tap": {"label": "相談", "point": [0.387, 0.791]},
        },
        {
            "ts": 1798096030.0,
            "step": 9,
            "screen": "consult",
            "week": 17,
            "p_points": 440,
            "recommendation": {
                "best": {
                    "kind": "confirm_exchange",
                    "item_kind": "buy_card",
                    "target": "パステル気分+",
                    "slot": [4, 4],
                    "price": 100,
                }
            },
            "planned_tap": {"label": "交換", "point": [0.7, 0.85]},
        },
        {
            "ts": 1798096038.0,
            "step": 12,
            "screen": "popup_reward",
            "week": 17,
            "stamina": 38,
            "max_stamina": 45,
            "p_points": 340,
            "recommendation": {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "パステル気分+"},
            "planned_tap": {"label": "パステル気分+", "point": [0.5, 0.68], "reason": "acknowledge confirmed 相談 card パステル気分+"},
        },
        {
            "ts": 1798096049.0,
            "step": 16,
            "screen": "consult",
            "week": 17,
            "stamina": 38,
            "max_stamina": 45,
            "p_points": 340,
            "recommendation": {"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"},
            "planned_tap": None,
        },
    ]
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved.to_dict(), ensure_ascii=False), encoding="utf-8")

    r = FakeProduceRun(
        [
            _w17_consult_fresh_vinegar_reveal_view(ts=1798096200.0),
            _w17_consult_fresh_vinegar_reveal_view(ts=1798096201.0),
        ],
        args={
            "idol": "葛城リーリヤ【白線】",
            "plan": "ロジック",
            "resume_campaign": run_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(produce.produce_play(r))
    assert out.startswith("reached max_steps=1")
    assert [t[0] for t in r.taps] == ["フレッシュビネガー"]
    new_jsons = [p for p in runs_dir.glob("*.json") if p.stem != run_id]
    assert len(new_jsons) == 1
    resumed_saved = json.loads(new_jsons[0].read_text(encoding="utf-8"))
    assert resumed_saved["drinks"] == ["ブーストエキス", "フレッシュビネガー"]


def test_consult_shelf_drink_items_not_treated_as_reveal():
    """Negative safety: normal `相談` shelf drink items (active `終了` or missing catalogued effect text
    below a drink title) must NEVER be treated as a bonus P-drink acquisition reveal."""
    guard = produce.ProduceGuard()

    # 1. Normal active `相談` shelf (`終了` is `secondary`, drink name on shelf with price only).
    v_active_shelf = _w17_consult_fresh_vinegar_reveal_view(include_effects=False, exit_state="secondary")
    assert produce._standalone_drink_reveal(v_active_shelf, allow_dim_consult=True) is None

    # 2. Even if `終了` is `secondary` AND effect text happens to be present, active `終了` blocks reveal.
    v_active_exit = _w17_consult_fresh_vinegar_reveal_view(include_effects=True, exit_state="secondary")
    assert produce._standalone_drink_reveal(v_active_exit, allow_dim_consult=True) is None

    # 3. Even if `終了` is `dim`, missing catalogued effect text below the drink title blocks reveal.
    v_no_effects = _w17_consult_fresh_vinegar_reveal_view(include_effects=False, exit_state="dim")
    assert produce._standalone_drink_reveal(v_no_effects, allow_dim_consult=True) is None

    st = produce.ProduceState(
        run_id="w17-consult-no-effects",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=17,
        stamina=38,
        max_stamina=45,
        p_points=340,
        drinks=["ブーストエキス"],
        campaign_origin="origin-1",
    )
    rep = produce.scout_scene(v_no_effects, st, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["planned_tap"] is None
    assert rep["recommendation"] == {"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"}
    assert st.drinks == ["ブーストエキス"]


def test_wave58n_produce_play_step4_challenge_panel_settles_and_fails_closed(tmp_path: Path):
    """Wave 58N: in `produce_play`, a transient missing Challenge P-item panel on `4.開始確認`
    settles via `wait_step4_challenge_panel` and proceeds to `プロデュース開始`, whereas a
    persistently missing panel stops safely with `stop_challenge_items_missing`."""
    def _unsettled_step4(ts: float) -> View:
        return _view(
            _el("button", "4.開始確認", 0.1648, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("text", "獲得量上昇", 0.5463, 0.7292, 0.15, 0.0219),
            _el("text", "アイテム", 0.5463, 0.7479, 0.1222, 0.025),
            _el("icon", "使う", 0.7315, 0.7438, 0.0889, 0.0688),
            _el("icon", "使う", 0.8537, 0.7427, 0.087, 0.0698),
            _el("text", "100→80", 0.42, 0.78, 0.16, 0.025),
            _el("button", "プロデュース開始", 0.3222, 0.8208, 0.3556, 0.0625, state="primary"),
            ts=ts,
        )

    def _settled_step4(ts: float) -> View:
        return _view(
            _el("button", "4.開始確認", 0.1648, 0.0208, 0.2667, 0.0333, state="dim"),
            _el("button", "④合計 +90", 0.4704, 0.349, 0.1704, 0.0573, state="primary"),
            _el("text", "獲得量上昇", 0.5463, 0.7292, 0.15, 0.0219),
            _el("text", "アイテム", 0.5463, 0.7479, 0.1222, 0.025),
            _el("icon", "使う", 0.7315, 0.7438, 0.0889, 0.0688),
            _el("icon", "使う", 0.8537, 0.7427, 0.087, 0.0698),
            _el("text", "100→80", 0.42, 0.78, 0.16, 0.025),
            _el("button", "プロデュース開始", 0.3222, 0.8208, 0.3556, 0.0625, state="primary"),
            ts=ts,
        )

    # 1. Positive: 2 transient transition frames (`None`) -> settled `④合計 +90` (`0`) taps `プロデュース開始`.
    t0 = 1797673000.0
    r_ok = FakeProduceRun(
        [_unsettled_step4(t0), _unsettled_step4(t0 + 0.5), _settled_step4(t0 + 1.0)],
        args={
            "dry_run": "0",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "loadout": "keep",
            "max_steps": "3",
        },
        data_dir=tmp_path / "run_step4_settle_ok",
    )
    out_ok = asyncio.run(produce.produce_play(r_ok))
    assert not out_ok.startswith("stopped safely"), out_ok
    assert [t[0] for t in r_ok.taps] == ["プロデュース開始"]

    # 2. Negative: persistent missing panel stops cleanly after STEP4_CHALLENGE_PANEL_MAX_WAITS waits with 0 taps.
    n_frames = produce.STEP4_CHALLENGE_PANEL_MAX_WAITS + 1
    r_stop = FakeProduceRun(
        [_unsettled_step4(t0 + i * 0.5) for i in range(n_frames)],
        args={
            "dry_run": "0",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "loadout": "keep",
            "max_steps": str(n_frames + 1),
        },
        data_dir=tmp_path / "run_step4_settle_stop",
    )
    out_stop = asyncio.run(produce.produce_play(r_stop))
    assert out_stop == "stopped safely on step4_confirm: Challenge P-item panel not found on 開始確認"
    assert r_stop.taps == []


def test_wave62e_run23_icon_prefixed_change_pick_and_dimmed_speaker_transition(tmp_path: Path):
    """Wave 62E (Run #23 W2 Step 114–117):
    1. Exact inlined Run #23 `二 チェンジ` scene classifies as `change_pick`, parses all 11 tiles
       (10 selectable + `眠気` trouble), plans a legal tap, and passes `ProduceGuard.check_tap`.
    2. A lone dimmed wide speaker nameplate (`あさり先生`) during the post-`眠気` / pre-`チェンジ`
       transition is filtered from `parse_event_screen().choices`, demotes control-less frames to
       `unknown` (`in_produce_transition`) so `produce_play` waits >4 frames instead of aborting,
       and taps `早送り` when dialogue controls are present.
    3. Fail-closed negatives: genuine 2–3 choice menus (including all-dimmed 3-choice menus),
       active (`secondary`) buttons, delta/effect buttons, and chevron-marked buttons are never
       stripped or misclassified.
    """
    def _run23_change_pick_view(ts: float) -> View:
        return _view(
            _el("button", "二 チェンジ", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
            _el("button", "チェンジ", 0.3222, 0.875, 0.3556, 0.0625, state="dim"),
            _el("text", "スキルカードが選択されていません", 0.2333, 0.1771, 0.5352, 0.0208),
            _el("text", "ンがしかて", 0.1037, 0.7646, 0.5278, 0.024),
            _el("text", "大丈夫そでね", 0.1037, 0.7937, 0.3111, 0.024),
            _el("badge", "", 0.4407, 0.576, 0.0204, 0.0115),
            _el("tile", "無自覚チャーム", 0.3167, 0.5406, 0.1648, 0.0927),
            _el("tile", "エキサイト", 0.7222, 0.3115, 0.1667, 0.0938),
            _el("tile", "眠気", 0.5204, 0.5396, 0.1667, 0.0938),
            _el("tile", "ステップの基本", 0.3167, 0.3104, 0.1648, 0.0927),
            _el("tile", "視線の基本", 0.3167, 0.426, 0.1667, 0.0927),
            _el("tile", "思考の基本", 0.5204, 0.425, 0.1648, 0.0927),
            _el("tile", "シュプレヒコール", 0.113, 0.426, 0.1648, 0.0927),
            _el("tile", "ステップの基本", 0.5204, 0.3104, 0.1667, 0.0927),
            _el("tile", "スポットライト", 0.113, 0.5396, 0.1648, 0.0927),
            _el("tile", "ステージングの基本", 0.113, 0.3115, 0.1648, 0.0927),
            _el("tile", "タイミングの基本", 0.7241, 0.426, 0.1667, 0.0927),
            ts=ts,
        )

    def _dim_speaker_transition(ts: float) -> View:
        return _view(
            _el("button", "あさり先生", 0.06, 0.70, 0.88, 0.14, state="dim"),
            _el("text", "ンがしかて", 0.1037, 0.7646, 0.5278, 0.024),
            _el("text", "大丈夫そでね", 0.1037, 0.7937, 0.3111, 0.024),
            ts=ts,
        )

    # 1. Positive: Run #23 `二 チェンジ` scene classifies as `change_pick`, plans a tap, and passes guard.
    v_chg = _run23_change_pick_view(1798482488.25)
    info_chg = produce.inspect_produce_screen(v_chg)
    assert info_chg.kind == "change_pick"
    dp = produce.parse_change_pick(v_chg)
    assert len(dp.candidates) == 11
    assert len(dp.selectable_candidates) == 10
    assert dp.trouble_candidates == ["眠気"]
    guard = produce.ProduceGuard()
    st = produce.ProduceState(run_id="wave62e-run23", week=2, plan="センス")
    rep_chg = produce.scout_scene(v_chg, st, guard=guard)
    assert rep_chg["screen"] == "change_pick"
    assert rep_chg["planned_tap"] is not None
    tap_el = produce._el_for_planned_tap(v_chg, rep_chg["planned_tap"])
    assert guard.check_tap(v_chg, tap_el, rep_chg["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Positive: dimmed wide speaker nameplate without controls demotes to `unknown` (`in_produce_transition`).
    v_dim = _dim_speaker_transition(1798482455.2)
    assert produce.parse_event_screen(v_dim).choices == []
    info_dim = produce.inspect_produce_screen(v_dim)
    assert info_dim.kind == "unknown"
    assert info_dim.cues == ("in_produce_transition",)

    # 2b. End-to-end `produce_play`: 5 dimmed speaker transition frames (> NO_PLANNED_TAP_MAX_STREAK=4)
    # settle cleanly without aborting and then tap a card once `二 チェンジ` appears.
    t0 = 1798482455.0
    frames = [_dim_speaker_transition(t0 + i * 0.5) for i in range(5)] + [_run23_change_pick_view(t0 + 3.0)]
    r = FakeProduceRun(
        frames,
        args={"dry_run": "0", "max_steps": "6"},
        data_dir=tmp_path / "wave62e_transition_to_change",
    )
    out = asyncio.run(produce.produce_play(r))
    assert not out.startswith("stopped safely"), out
    assert len(r.taps) == 1

    # 2c. Positive: dimmed speaker nameplate WITH `早送り` stays `event_choice` and taps `早送り`.
    v_dim_ff = _view(
        _el("button", "あさり先生", 0.06, 0.70, 0.88, 0.14, state="dim"),
        _el("text", "ンがしかて", 0.1037, 0.7646, 0.5278, 0.024),
        _el("button", "早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    rep_ff = produce.scout_scene(v_dim_ff)
    assert rep_ff["screen"] == "event_choice"
    assert rep_ff["recommendation"]["action"] == "fast_forward"
    assert rep_ff["planned_tap"]["label"] == "早送り"

    # 3. Negative (fail-closed): genuine 3-choice all-dimmed menu stays `event_choice` (`no_available_choice`).
    v_all_dim = _view(
        _el("button", "映画館に行こうかと", 0.07, 0.52, 0.85, 0.06, state="dim"),
        _el("button", "街に出ようかと", 0.07, 0.59, 0.85, 0.06, state="dim"),
        _el("button", "ライブに行きます", 0.07, 0.67, 0.85, 0.06, state="dim"),
        _el("button", "早送り", 0.79, 0.92, 0.17, 0.04, state="primary"),
    )
    rep_dim = produce.scout_scene(v_all_dim)
    assert rep_dim["screen"] == "event_choice"
    assert rep_dim["planned_tap"] is None
    assert rep_dim["recommendation"]["action"] == "no_available_choice"

    # 3b. Negative (fail-closed): genuine 2-choice `event_choice` never misclassifies as `change_pick` or `unknown`.
    v_real_event = _view(
        _el("button", "水分補給もお忘れなく", 0.074, 0.596, 0.852, 0.058, state="secondary"),
        _el("button", "わくわくしてますね", 0.074, 0.675, 0.852, 0.058, state="secondary"),
        _el("button", "早送り", 0.789, 0.919, 0.174, 0.037, state="primary"),
    )
    assert produce.inspect_produce_screen(v_real_event).kind == "event_choice"
    assert len(produce.parse_event_screen(v_real_event).choices) == 2

    # 3c. Negative (fail-closed): active (`secondary`) or delta-bearing (`体力+10`) single buttons are NOT stripped.
    v_active_single = _view(
        _el("button", "確認する", 0.06, 0.70, 0.88, 0.06, state="secondary"),
    )
    assert [c.text for c in produce.parse_event_screen(v_active_single).choices] == ["確認する"]
    v_delta_single = _view(
        _el("button", "体力+10", 0.06, 0.70, 0.88, 0.06, state="dim"),
    )
    assert [c.text for c in produce.parse_event_screen(v_delta_single).choices] == ["体力+10"]


def test_stale_delete_pick_grid_after_select_delete_waits_for_preview_and_resumes(tmp_path: Path):
    """Wave 63F (Run #23 W17 step 150): A stale pre-preview `delete_pick` grid frame
    within 5s of `select_delete` waits (`wait_delete_preview`, `planned_tap=None`,
    preserving `pending_delete`) instead of hard-stopping with `stop_unverified_delete`,
    then confirms the subsequent verified `delete_pick` preview (`存在感`, `削除 P 125`).
    Expired wait windows, unexpected confirmation modals, unverified previews without
    `pending_delete`, and wrong prices still fail closed. Post-`campaign_state.restore`
    resume on the parked `delete_pick` preview also recovers cleanly.
    """
    from copy import deepcopy

    target = "存在感"

    def _pre_preview_grid(*, with_modal_header: bool = False, ts: float = 1001.01) -> View:
        els = [
            _el("button", "区削除", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
            _el("text", "削除するスキルカードを選んでください", 0.12, 0.27, 0.76, 0.025),
            _el("tile", "ステップの基本", 0.1111, 0.3104, 0.1648, 0.0938),
            _el("tile", "深呼吸", 0.3167, 0.6552, 0.1667, 0.0927),
            _el("tile", target, 0.7241, 0.7688, 0.1667, 0.0938),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="dim"),
            _el("button", "P 125", 0.6, 0.925, 0.1926, 0.025, state="dim"),
        ]
        if with_modal_header:
            els.append(_el("button", "スキルカード削除", 0.037, 0.4281, 0.7667, 0.049, state="dim"))
        return _view(*els, ts=ts)

    def _run23_preview(*, price_text: str = "P 125", ts: float = 1002.0) -> View:
        """Inlined Run #23 W17 `delete_pick` preview (`存在感` selected, `削除 P 125`)."""
        return _view(
            _el("button", "区削除", 0.0, 0.0219, 0.3944, 0.0437, state="secondary"),
            _el("button", "強化確認", 0.0481, 0.2073, 0.2074, 0.0385, state="secondary"),
            _el("button", "カスタマイズ確認", 0.0463, 0.249, 0.2093, 0.0385, state="secondary"),
            _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
            _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
            _el("button", price_text, 0.6, 0.925, 0.1926, 0.025, state="dim"),
            _el("text", target, 0.2593, 0.0802, 0.1407, 0.0323),
            _el("text", "好調消費2ターン", 0.3259, 0.1208, 0.2611, 0.025),
            _el("text", "集中+4", 0.3907, 0.149, 0.1278, 0.026),
            _el("text", "スキルカード使用数追加+1", 0.3389, 0.1781, 0.4759, 0.024),
            _el("text", "重複不可", 0.263, 0.2062, 0.1444, 0.025),
            _el("tile", target, 0.05, 0.0854, 0.2, 0.1125),
            _el("tile", "ステップの基本", 0.1111, 0.3104, 0.1648, 0.0938),
            _el("tile", "深呼吸", 0.3167, 0.6552, 0.1667, 0.0927),
            _el("tile", target, 0.7241, 0.7688, 0.1667, 0.0938),
            ts=ts,
        )

    def _state(run_id: str, *, pending: tuple[str, str, float] | None = (target, "preview", 1000.0)) -> produce.ProduceState:
        return produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
            week=17,
            total_weeks=18,
            midterm_week=10,
            stamina=38,
            max_stamina=45,
            p_points=235,
            stats={"vo": 1227, "da": 1509, "vi": 1890},
            deck=["深呼吸", "ステップの基本+", target],
            consult_delete_count=1,
            consult_delete_request={"kind": "delete", "target": target, "price": 125, "delta_vs_base": 1848.3},
            pending_delete=pending,
        )

    guard = ProduceGuard()

    # 1. Positive live-in-session: stale pre-preview grid 1.01s after `select_delete` waits
    #    (`wait_delete_preview`, preserving `pending_delete`), then next frame with Run #23
    #    preview confirms `削除` (`125P`) and passes `ProduceGuard.check_tap == "allow"`.
    st_live = _state("t-w17-delete-preview-wait")
    v_stale = _pre_preview_grid(ts=1001.01)
    rep_wait = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_stale], data_dir=tmp_path), v_stale, st_live, 0, guard))
    assert rep_wait["planned_tap"] is None
    assert rep_wait["recommendation"]["action"] == "wait_delete_preview"
    assert rep_wait["recommendation"]["delete"] == target
    assert st_live.pending_delete == (target, "preview", 1000.0)

    v_preview = _run23_preview(ts=1002.0)
    rep_confirm = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_preview], data_dir=tmp_path), v_preview, st_live, 0, guard))
    assert rep_confirm["screen"] == "delete_pick"
    assert rep_confirm["recommendation"]["action"] == "confirm_delete"
    assert rep_confirm["recommendation"]["delete"] == target
    assert rep_confirm["planned_tap"] is not None
    assert rep_confirm["planned_tap"]["label"] == "削除"
    verdict = guard.check_tap(v_preview, rep_confirm["planned_tap"]["label"], reason=rep_confirm["planned_tap"]["reason"])
    assert verdict["decision"] == "allow"

    # 2. Fail-closed negatives:
    # (a) Past the 5s settling window -> hard-stop `stop_unverified_delete`.
    st_expired = _state("t-w17-delete-preview-expired")
    v_expired = _pre_preview_grid(ts=1006.0)
    rep_expired = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_expired], data_dir=tmp_path), v_expired, st_expired, 0, guard))
    assert rep_expired["planned_tap"] is None
    assert rep_expired["recommendation"]["action"] == "stop_unverified_delete"
    assert st_expired.pending_delete is None

    # (b) Unexpected deletion confirmation modal (prompt present while expecting preview or with no pending_delete) -> hard-stop.
    v_unexpected_modal = _view(
        _el("button", "スキルカード削除", 0.037, 0.4281, 0.7667, 0.049, state="dim"),
        _el("text", "Pポイントを使用してスキルカードを削除しますか?", 0.0704, 0.5052, 0.7889, 0.0208),
        _el("text", target, 0.2796, 0.5604, 0.2019, 0.0281),
        _el("text", "235", 0.4296, 0.7823, 0.0907, 0.026),
        _el("text", "→", 0.55, 0.7854, 0.0481, 0.0198),
        _el("text", "110", 0.6426, 0.7844, 0.0833, 0.0229),
        _el("tile", target, 0.0944, 0.5604, 0.1778, 0.1),
        _el("button", "キャンセル", 0.1259, 0.875, 0.3556, 0.0625, state="secondary"),
        _el("button", "削除", 0.5222, 0.8771, 0.3519, 0.0583, state="primary"),
        ts=1001.5,
    )
    for label, pending in (("during_preview", (target, "preview", 1000.0)), ("no_pending", None)):
        st_modal = _state(f"t-w17-delete-unexpected-modal-{label}", pending=pending)
        rep_modal = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_unexpected_modal], data_dir=tmp_path), v_unexpected_modal, st_modal, 0, guard))
        assert rep_modal["planned_tap"] is None, label
        assert rep_modal["recommendation"]["action"] == "stop_unverified_delete", label
        assert st_modal.pending_delete is None, label

    # (c) Partial `スキルカード削除` header on pre-preview grid -> hard-stop.
    st_partial = _state("t-w17-delete-partial-hdr")
    v_partial = _pre_preview_grid(with_modal_header=True, ts=1001.01)
    rep_partial = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_partial], data_dir=tmp_path), v_partial, st_partial, 0, guard))
    assert rep_partial["planned_tap"] is None
    assert rep_partial["recommendation"]["action"] == "stop_unverified_delete"
    assert st_partial.pending_delete is None

    # (d) Unverified `delete_pick` preview with no `pending_delete` -> hard-stop.
    st_unauth = _state("t-w17-delete-unauth-preview", pending=None)
    rep_unauth = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_preview], data_dir=tmp_path), v_preview, st_unauth, 0, guard))
    assert rep_unauth["planned_tap"] is None
    assert rep_unauth["recommendation"]["action"] == "stop_unverified_delete"

    # (e) Wrong price (`P 200` instead of `P 125`) -> never confirms.
    st_bad_price = _state("t-w17-delete-wrong-price")
    v_bad_price = _run23_preview(price_text="P 200", ts=1002.0)
    rep_bad_price = asyncio.run(produce._scout_live_scene(FakeProduceRun([v_bad_price], data_dir=tmp_path), v_bad_price, st_bad_price, 0, guard))
    assert rep_bad_price["recommendation"]["action"] != "confirm_delete"

    # 3. Post-`campaign_state.restore` resume on parked Run #23 `delete_pick` preview recovers cleanly.
    d = tmp_path / "resume_w17_paid_delete_preview"
    parent_id = "20261228-202431-初-legend-test-agitato"
    parent = produce.ProduceState(
        run_id=parent_id,
        campaign_origin=parent_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=17,
        total_weeks=18,
        midterm_week=10,
        stamina=38,
        max_stamina=45,
        p_points=235,
        stats={"vo": 1227, "da": 1509, "vi": 1890},
        deck=["深呼吸", "ステップの基本+", target],
        items=["天性の才能"],
        drinks=["厳選初星マキアート"],
        consult_delete_count=1,
        started_at=900.0,
        updated_at=1001.58,
        history=[
            {
                "ts": 999.0,
                "week": 17,
                "p_points": 235,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": target, "price": 125, "delta_vs_base": 1848.3}},
                "planned_tap": {"label": "削除 125"},
            },
            {
                "ts": 1000.5,
                "week": 17,
                "p_points": 235,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": target, "price": 125},
                "planned_tap": {"label": target},
            },
            {
                "ts": 1001.58,
                "week": 17,
                "p_points": 235,
                "screen": "delete_pick",
                "recommendation": {"action": "stop_unverified_delete", "reason": "Unexpected deletion confirmation"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(d, parent)
    p1 = _run23_preview(ts=1026.5)
    p2 = deepcopy(p1)
    p2.ts = p1.ts + 1.0
    r_resume = FakeProduceRun(
        [p1, p2],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "",
            "plan": "",
            "resume_campaign": parent_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=d,
    )
    out_resume = asyncio.run(produce.produce_play(r_resume))
    assert not out_resume.startswith("stopped safely"), out_resume
    assert len(r_resume.taps) == 1
    assert r_resume.taps[0][0] == "削除"
