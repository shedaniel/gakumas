"""P-drink rule compilation, execution, search, produce lesson mode, and gbench drink conversion."""
import json
import random

import pytest

from gk.exam import compiler, gbench, rulelang, search, sim, stage
from gk.exam.effects import Card, Cond, Gain, Score, Trigger


def _card(name: str, effects, *, cost: int = 0, card_type: str = "active", conds=(), unique: bool = False) -> Card:
    return Card(
        name=name, plan="センス", card_type=card_type, rarity="R", upgraded=name.endswith("+"),
        cost=cost, direct=False, res_costs=(), conds=tuple(conds), effects=tuple(effects),
        once=False, unique=unique, start_in_hand=False,
    )


def _state(hand: list[Card], turns: list[float], stamina: int = 30, *, filler: int = 4, lib=None, **kw):
    rng = random.Random(0)
    fill = [_card("fill", [Score(1)], cost=1) for _ in range(filler)]
    deck = hand + fill
    s = sim.new_state(deck, turns, stamina, rng, lib=lib, start=False, **kw)
    s.hand = list(range(len(hand)))
    s.deck = list(range(len(hand), len(deck)))
    return s, rng


# ── compilation & rule DB ──

def test_drinks_json_round_trips_and_coverage():
    db = rulelang.drink_db()
    loaded = rulelang.load_drinks()
    assert len(db) >= 29
    assert len(loaded) == len(db)
    ok = sum(1 for e in db.values() if e["status"] == "ok")
    assert ok >= 28
    for name, e in db.items():
        eff = rulelang.effects_of(e["rules"])
        assert rulelang.rules_of(eff) == e["rules"], name
        assert rulelang.render(eff) == e["rule_text"], name
        assert loaded[name].parsed == (e["status"] == "ok")
    for name in ("初星水", "烏龍茶", "ブーストエキス", "センブリソーダ", "初星ホエイプロテイン",
                 "初星スペシャル青汁", "初星黒酢", "特製ハツボシエキス", "初星湯"):
        assert loaded[name].parsed, name


def test_compile_master_drinks_with_zukan_aliases():
    mdrinks = [
        {"id": "pdrink_00-1-001", "name": "初星水", "plan": "フリー", "rarity": "R", "lines": ["パラメータ+10"]},
        {"id": "pdrink_01-1-003", "name": "アイスコーヒー", "plan": "センス", "rarity": "R", "lines": ["集中+3"]},
    ]
    zukan = {"kinds": {"drink": [
        {"name": "初星水", "effects": ["パラメータ+10"], "icon": "icons/drink/0000.png"},
        {"name": "アイスコーヒ一", "effects": ["集中+3"], "icon": "icons/drink/0003.png"},
    ]}}
    out = compiler.compile_master_drinks(mdrinks, zukan)
    assert out["初星水"]["status"] == "ok" and out["初星水"]["icon"] == "icons/drink/0000.png"
    assert out["アイスコーヒー"]["rules"] == [{"do": "gain", "res": "focus", "amount": 3}]
    assert out["アイスコーヒ一"]["rules"] == out["アイスコーヒー"]["rules"]


# ── P-drink execution ──

def test_drink_action_encoding_and_execution_no_play_spent():
    drinks = rulelang.load_drinks()
    for slot in range(5):
        code = sim.drink_action(slot)
        assert code == sim.DRINK_BASE - slot
        assert code != sim.REST and code < sim.REST
        assert sim.is_drink_action(code)
        assert sim.drink_slot(code) == slot
    assert not sim.is_drink_action(sim.REST)
    assert not sim.is_drink_action(0)

    s, rng = _state(
        [_card("hit", [Score(10)])], [1.0] * 4, 30,
        drinks=[drinks["初星水"], drinks["初星水"], drinks["アイスコーヒー"]],
    )
    # Direct-only trigger must NOT fire when a P-drink gains focus (direct=False)
    s.triggers.append((Trigger("gain", (Gain("genki", 50),), filter="focus", n=1, direct=True), None, None, 0, None))

    # Identical 初星水 slots deduplicate to slot 0
    assert sim.legal_actions(s) == [0, sim.drink_action(0), sim.drink_action(2), sim.REST]
    assert s.plays_left == 1

    sim.step(s, sim.drink_action(2), rng)
    assert (s.focus, s.genki, s.plays_left, s.turn_over, s.cards_used) == (3, 0, 1, False, 0)
    assert s.remaining_drinks() == 2

    sim.step(s, sim.drink_action(0), rng)
    assert (s.score, s.plays_left, s.turn_over) == (13, 1, False)
    assert sim.legal_actions(s) == [0, sim.drink_action(1), sim.REST]

    sim.step(s, 0, rng)
    assert (s.score, s.turn, s.remaining_drinks()) == (26, 2, 1)


def test_special_drinks_hand_pick_extra_play_extra_turn_and_ssr_gen():
    lib = rulelang.load_cards()
    drinks = rulelang.load_drinks()

    pick_me = _card("pick_me", [Score(15)], cost=6, unique=True)
    s, rng = _state(
        [_card("a", [Score(5)])], [1.0] * 3, 30, filler=0, lib=lib,
        drinks=[drinks["初星ホエイプロテイン"], drinks["初星湯"], drinks["初星黒酢"]],
    )
    s.cards.append(pick_me)
    s.mods.append((0, 0, 0, 0))
    s.deck = [1]

    sim.step(s, sim.drink_action(0), rng)
    assert s.plays_left == 2

    sim.step(s, sim.drink_action(1), rng)
    assert (s.max_turns, s.stamina, s.tbuff.get("double_cost")) == (4, 28, 1)

    s.forced = ("pick_me",)
    sim.step(s, sim.drink_action(2), rng)
    assert len(s.hand) == 2 and s.cards[s.hand[1]].name == "pick_me"
    assert s.next_cost == (0, 2) and sim.stamina_cost(s, s.hand[1]) == 0 and s.stamina == 26

    # 初星スペシャル青汁 generates an upgraded SSR card into hand
    s2, rng2 = _state([_card("a", [Score(1)])], [1.0] * 3, 30, filler=2, lib=lib,
                      drinks=[drinks["初星スペシャル青汁"]])
    sim.step(s2, sim.drink_action(0), rng2)
    assert len(s2.hand) == 2
    gen = s2.cards[s2.hand[1]]
    assert gen.upgraded and gen.rarity == "SSR"

    # パワフル漢方ドリンク targets the signature even when a unique SSR comes first.
    s3, rng3 = _state([_card("a", [Score(1)])], [1.0] * 3, 30, filler=0, lib=lib,
                      drinks=[drinks["パワフル漢方ドリンク"]])
    s3.cards.extend([pick_me, lib["無自覚チャーム+"]])
    s3.mods.extend([(0, 0, 0, 0)] * 2)
    s3.deck, s3.discard = [1], [2]
    sim.step(s3, sim.drink_action(0), rng3)
    assert 2 in s3.hand and 1 in s3.deck and s3.tbuff.get("half_cost") == 3


# ── produce lesson mode ──

def test_lesson_early_exit_preserves_stamina_and_clear_pct_le():
    drinks = rulelang.load_drinks()
    big = _card("big", [Score(50)], cost=4)
    clear_gated = _card("clear_only", [Score(20)], conds=[Cond("clear_pct_le", value=100)])
    s, rng = _state([big, clear_gated], [1.0] * 5, 30,
                    drinks=[drinks["初星水"]], clear_score=40, perfect_score=80)
    assert s.is_lesson
    assert sim.playable(s, 1)

    # Play big -> score 50 (> clear 40, < perfect 80), advances turn, clear_only now blocked
    sim.step(s, 0, rng)
    assert not s.done and (s.score, s.stamina, s.turn) == (50, 26, 2)
    s.hand = [1]
    assert not sim.playable(s, 1)

    # Drink 初星水 at score 75 -> 85 >= 80 -> ends immediately, stamina preserved at 26
    s.score = 75
    sim.step(s, sim.drink_action(0), rng)
    assert s.done and s.turn_over
    assert (s.score, s.stamina, s.turn) == (85, 26, 2)
    assert sim.legal_actions(s) == []

    # Turn-end 好印象 hitting perfect_score ends lesson immediately
    s2, rng2 = _state([_card("imp", [Gain("impression", 20)])], [2.0] * 5, 25,
                      clear_score=20, perfect_score=30)
    sim.step(s2, 0, rng2)
    assert s2.done and s2.turn_over and (s2.score, s2.stamina, s2.turn) == (40, 25, 1)


def test_search_uses_drinks_and_rewards_hp_in_lessons():
    drinks = rulelang.load_drinks()
    # Last turn: drinking 初星水 (+10) before playing a 1-pt card strictly beats playing directly
    s, _ = _state([_card("tap", [Score(1)])], [1.0], 30, filler=0, drinks=[drinks["初星水"]])
    best = search.choose(s, rng=random.Random(7), max_rollouts=32, workers=1)
    assert best == sim.drink_action(0)

    # Lesson HP preservation: cheap exact hit (0 HP, 20 pts) beats expensive overkill (8 HP, 30 pts)
    expensive = _card("overkill", [Score(30)], cost=8)
    cheap = _card("exact_cheap", [Score(20)], cost=0)
    s2, _ = _state([expensive, cheap], [1.0] * 4, 30, clear_score=10, perfect_score=20)
    best2 = search.choose(s2, rng=random.Random(7), max_rollouts=32, workers=1)
    assert best2 == 1


def test_scripted_drink_and_lesson_parity_matches_rust():
    # Exact mirror of crates/gk-exam/tests/parity.rs::scripted_drink_and_lesson_parity_sequence
    drinks = rulelang.load_drinks()
    strike = _card("strike", [Score(12)], cost=3)
    buff = _card("buff", [Gain("focus", 4)], cost=2)
    s, rng = _state(
        [strike, buff], [2.0, 2.0, 2.0, 2.0], 30, filler=2,
        drinks=[drinks["ブーストエキス"], drinks["初星水"]], clear_score=40, perfect_score=80,
    )

    sim.step(s, sim.drink_action(0), rng)
    assert (s.stamina, s.plays_left, s.turn, s.done) == (28, 1, 1, False)

    sim.step(s, 0, rng)
    assert (s.score, s.stamina, s.turn, s.done) == (32, 26, 2, False)

    sim.step(s, sim.drink_action(1), rng)
    assert (s.score, s.stamina, s.plays_left, s.turn, s.done) == (58, 26, 1, 2, False)

    s.hand = [0]
    sim.step(s, 0, rng)
    assert (s.score, s.stamina, s.turn, s.done, s.remaining_drinks()) == (90, 24, 2, True, 0)


# ── stage.Session & gbench integration ──

def test_session_plays_drink_and_undoes():
    cfg = compiler.compile_stage({
        "idol": "テスト", "stage": 1, "stamina": 30,
        "turns": [{"type": "vo", "mult": 1.0}, {"type": "da", "mult": 1.0}],
        "events": {}, "items": [], "extra_draw": 0,
        "deck": ["アピールの基本"] * 6,
        "drinks": ["初星水", "烏龍茶"],
        "is_lesson": True, "clear_score": 5, "perfect_score": 50,
    })
    sess = stage.Session(cfg, seed=1)
    assert sess.state.remaining_drinks() == 2 and sess.state.is_lesson
    sess.play("drink:0")
    assert sess.state.score == 10 and sess.state.plays_left == 1 and sess.state.remaining_drinks() == 1
    sess.undo()
    assert sess.state.score == 0 and sess.state.remaining_drinks() == 2


def test_gbench_converts_drinks(tmp_path, monkeypatch):
    m = tmp_path / "master"
    m.mkdir()
    (m / "cards.json").write_text(json.dumps([
        {"id": "p_card-01-act-0_001", "name": "リアクションの基本", "upgrade": 0, "plan": "センス", "type": "active"},
    ], ensure_ascii=False))
    (m / "items.json").write_text(json.dumps([], ensure_ascii=False))
    (m / "drinks.json").write_text(json.dumps([
        {"id": "pdrink_00-1-001", "name": "初星水", "plan": "フリー", "rarity": "R", "lines": ["パラメータ+10"]},
        {"id": "pdrink_00-3-001", "name": "初星ホエイプロテイン", "plan": "フリー", "rarity": "Ssr",
         "lines": ["スキルカード使用数追加+1"]},
    ], ensure_ascii=False))
    (m / "road.json").write_text(json.dumps({"commit": "0" * 40, "towers": {}, "schedules": {}, "rivals": {}}, ensure_ascii=False))
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    gbench._master.cache_clear()
    gbench._INDEX.clear()
    try:
        prob = {
            "id": "AS-DRINK01", "name": "drink-test", "scene": {"plan": "PLAN1"}, "meta": {"turns": 2},
            "loadout": {
                "deck_cards": ["p_card-01-act-0_001"] * 4,
                "drink_ids": ["pdrink_00-1-001", "pdrink_00-3-001"],
                "score_bonus_permils": [1000, 1000, 1000],
                "starting_stamina": 30, "max_stamina": 30,
            },
        }
        data = {"set": "hajime", "best_known": {"episodes": {"AS-DRINK01": {"0": [100, [1, 2]]}}}}
        res = gbench.convert(prob, 0, data)
        assert res["status"] == "ok", res["reasons"]
        assert res["config"]["drinks"] == ["初星水", "初星ホエイプロテイン"]
        st, _ = stage.build(compiler.ensure_compiled(res["config"]), 0)
        assert st.remaining_drinks() == 2
    finally:
        gbench._master.cache_clear()
        gbench._INDEX.clear()
