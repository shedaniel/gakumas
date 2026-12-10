import random


from gk.exam.effects import parse_card
from gk.exam.sim import REST, apply, end_turn, legal_actions, new_state, playable, stamina_cost, step
from gk.exam.search import choose


def mk(name, lines, cost=0, kind="stamina", card_type="active", tags=(), plan="センス", rarity="R"):
    return parse_card({
        "name": name, "effects": list(lines), "tags": list(tags), "type": plan, "upgraded": name.endswith("+"),
        "card": {"card_type": card_type, "cost": {"kind": kind, "value": cost}, "rarity": rarity},
    })


FILLER = mk("filler", ["パラメータ+1"], cost=1)


def state(hand, turns=(1.0,) * 6, stamina=30, filler=10, **kw):
    """A state on turn 1 whose hand is exactly `hand` (cards) and whose deck is filler."""
    rng = random.Random(0)
    s = new_state(list(hand) + [FILLER] * filler, list(turns), stamina, rng, start=False, **kw)
    s.deck = [i for i in range(len(hand), len(hand) + filler)]
    s.hand = list(range(len(hand)))
    return s, rng


def play(s, i, rng):
    assert i in legal_actions(s) or playable(s, i)
    apply(s, i, rng)


# ── score ──

def test_score_plain_and_focus():
    s, rng = state([mk("a", ["パラメータ+10"])])
    s.focus = 5
    play(s, 0, rng)
    assert s.score == 15


def test_score_good_perfect_and_turn_multiplier():
    s, rng = state([mk("a", ["パラメータ+10"])], turns=(18.99,) * 3)
    s.good = 3
    play(s, 0, rng)
    assert s.score == 285   # ceil(10 × 1.5 × 18.99) = ceil(284.85)
    s2, rng = state([mk("a", ["パラメータ+10"])])
    s2.good, s2.perfect = 3, 1
    play(s2, 0, rng)
    assert s2.score == 18   # 10 × (1.5 + 0.3)


def test_score_focus_multiplier_and_times():
    s, rng = state([mk("a", ["パラメータ+4 (2回)", "パラメータ+6 集中効果を1.5倍適用）"])])
    s.focus = 4
    play(s, 0, rng)
    assert s.score == 2 * (4 + 4) + (6 + 6)


def test_metamorphosis_multiplies_on_top_of_score_boost():
    """氷渡香名江 stage 19 T13 (Da 6.98, 集中 143, 集中強化 20%, 好調, スコア上昇量増加 100%, 披露):
    リアクションの基本 scored 9270 = 2 × ceil(ceil(177 × 1.5 × 2 × 1.25) × 6.98); 1 + 100% + 25% gave 8350."""
    from gk.exam.sim import META_SHOW
    s, rng = state([mk("a", ["パラメータ+5(2回)"])], turns=(6.98,) * 3)
    s.focus, s.good, s.meta = 143, 8, META_SHOW
    s.pct = {"score_boost": ((100, None),), "boost_focus": ((20, 3),)}
    play(s, 0, rng)
    assert s.score == 9270


def test_focus_boost_rounds_up_before_the_focus_multiplier():
    """Stage 19 T11 (Vi 34.83, 集中 67, 集中強化 20%): コール&レスポンス+'s 集中効果を1.5倍適用 hit was
    ceil(34 + ceil(67 × 1.2) × 1.5) = 156 before the multipliers (the two hits gave 32915 with T11's 好調,
    100% boost and 披露); 34 + 67 × 1.2 × 1.5 = 154.6 → 155 gave 32811."""
    from gk.exam.sim import META_SHOW
    s, rng = state([mk("a", ["パラメータ+15", "集中が3以上の場合、パラメータ34 (集中効果を1.5倍適用）"])], turns=(34.83,) * 3)
    s.focus, s.good, s.meta = 67, 11, META_SHOW
    s.pct = {"score_boost": ((100, None),), "boost_focus": ((20, 2),)}
    play(s, 0, rng)
    assert s.score == 32915


def test_score_pct_of_genki_and_reset():
    s, rng = state([mk("a", ["元気の400％分パラメータ上昇させ、 元気を0にする"], cost=1, kind="stamina_direct")])
    s.genki = 7
    play(s, 0, rng)
    assert s.score == 28 and s.genki == 0 and s.stamina == 29


# ── costs ──

def test_cost_takes_genki_first():
    s, rng = state([mk("a", ["パラメータ+1"], cost=5)])
    s.genki = 3
    play(s, 0, rng)
    assert (s.genki, s.stamina) == (0, 28)


def test_direct_cost_ignores_genki_and_blocks_play():
    c = mk("a", ["体力消費6", "パラメータ+1"], cost=6, kind="stamina_direct")
    s, rng = state([c], stamina=5)
    s.genki = 50
    assert not playable(s, 0)
    s.stamina = 6
    play(s, 0, rng)
    assert (s.genki, s.stamina) == (50, 0)


def test_cost_exceeding_stamina_plus_genki_is_illegal():
    s, rng = state([mk("a", ["パラメータ+1"], cost=8)], stamina=5)
    s.genki = 2
    assert 0 not in legal_actions(s)
    assert legal_actions(s) == [REST]


def test_half_double_and_flat_cost():
    s, rng = state([mk("a", ["パラメータ+1"], cost=5)])
    s.tbuff["half_cost"] = 2
    assert stamina_cost(s, 0) == 3
    s.cost_cut = 1
    assert stamina_cost(s, 0) == 2
    s.tbuff = {"double_cost": 1}
    s.cost_cut = 0
    assert stamina_cost(s, 0) == 10


def test_resource_cost_and_condition():
    c = mk("a", ["やる気消費3", "好印象+5"], cost=3, kind="resource")
    s, rng = state([c])
    assert c.res_costs == (("motivation", 3),)
    assert not playable(s, 0)
    s.motivation = 3
    play(s, 0, rng)
    assert (s.motivation, s.impression) == (0, 5)
    c2 = mk("b", ["好調状態の場合、使用可", "パラメータ+2"])
    s, rng = state([c2])
    assert not playable(s, 0)
    s.good = 1
    assert playable(s, 0)


# ── resources ──

def test_motivation_adds_to_genki():
    s, rng = state([mk("a", ["元気+4", "元気+3（ やる気効果を2倍適用）"])])
    s.motivation = 3
    play(s, 0, rng)
    assert s.genki == (4 + 3) + (3 + 6)


def test_impression_scores_at_turn_end_then_decays():
    """好印象 scores at turn end, then ticks down like a turn status: not on the turn it was newly applied."""
    s, rng = state([mk("a", ["好印象+5"])], turns=(2.0,) * 4)
    play(s, 0, rng)
    assert s.turn_over
    end_turn(s, rng)
    assert s.score == 10 and s.impression == 5
    step(s, REST, rng)
    assert s.score == 20 and s.impression == 4
    step(s, REST, rng)
    assert s.score == 28 and s.impression == 3


def test_impression_boost():
    s, rng = state([mk("a", ["好印象+4", "好印象強化+50%"])])
    play(s, 0, rng)
    end_turn(s, rng)
    assert s.score == 6


def test_buff_turns_tick_from_the_next_turn():
    s, rng = state([mk("a", ["好調2ターン", "消費体力減少2ターン"])])
    play(s, 0, rng)
    end_turn(s, rng)
    assert s.good == 2 and s.tbuff["half_cost"] == 2
    step(s, REST, rng)
    assert s.good == 1 and s.tbuff["half_cost"] == 1
    step(s, REST, rng)
    assert s.good == 0 and "half_cost" not in s.tbuff


def test_turns_added_to_a_running_status_tick_that_turn():
    """Road trace 氷渡香名江-11 T5: 好調 1 at the turn start, +8 and +4 → 12 at the next turn."""
    s, rng = state([mk("a", ["好調3ターン", "消費体力減少2ターン", "スキルカード使用数追加+1"], card_type="mental"),
                    mk("b", ["好調3ターン"])])
    s.good = 1
    s.tbuff["half_cost"] = 1
    play(s, 0, rng)
    play(s, 1, rng)
    end_turn(s, rng)
    assert s.good == 6 and s.tbuff["half_cost"] == 2


# ── turn flow ──

def test_one_play_per_turn_and_extra_play():
    s, rng = state([mk("a", ["パラメータ+1"]), mk("b", ["スキルカード使用数追加+1"], card_type="mental")])
    play(s, 1, rng)
    assert not s.turn_over and s.plays_left == 1
    play(s, 0, rng)
    assert s.turn_over


def test_rest_heals_two_and_ends_turn():
    s, rng = state([mk("a", ["パラメータ+1"])], stamina=30)
    s.stamina = 20
    apply(s, REST, rng)
    assert s.stamina == 22 and s.turn_over


def test_draw_discard_and_hand_limit():
    s, rng = state([mk("a", ["スキルカードを3枚引く"]), FILLER, FILLER, FILLER], filler=6)
    play(s, 0, rng)
    assert len(s.hand) == 5 and len(s.discard) == 2   # the played card + one overflow draw
    end_turn(s, rng)
    assert len(s.hand) == 3 and s.turn == 2


def test_reshuffle_when_deck_runs_out():
    s, rng = state([FILLER], filler=2)
    step(s, REST, rng)   # hand (1) discarded; draw 3 from a deck of 2 → reshuffles the discard
    assert len(s.hand) == 3 and not s.deck


def test_once_cards_are_removed():
    s, rng = state([mk("a", ["パラメータ+1"], tags=["レッスン中1回"]), mk("b", ["パラメータ+1"])])
    assert s.cards[0].once and not s.cards[1].once
    play(s, 0, rng)
    assert 0 in s.removed


def test_start_in_hand_cards_are_drawn_first():
    innate = mk("x", ["体力消費2レッスン開始時手札に入る", "パラメータ+1"], cost=2, kind="stamina_direct")
    for seed in range(5):
        s = new_state([innate] + [FILLER] * 10, [1.0] * 6, 30, random.Random(seed))
        assert 0 in s.hand and len(s.hand) == 3


def test_exam_ends_after_last_turn():
    s, rng = state([FILLER], turns=(1.0, 1.0))
    step(s, REST, rng)
    step(s, REST, rng)
    assert s.done and legal_actions(s) == []


# ── delayed and persistent ──

def test_next_turn_and_n_turns_later():
    s, rng = state([mk("a", ["次のターン、 元気+5", "2ターン後、パラメータ+7"])])
    play(s, 0, rng)
    assert s.genki == 0
    end_turn(s, rng)
    assert s.genki == 5 and s.score == 0
    step(s, REST, rng)
    assert s.score == 7


def test_persistent_turn_end_trigger():
    s, rng = state([mk("a", ["以降、ターン終了時、 好印象+2"])], turns=(1.0,) * 4)
    play(s, 0, rng)
    end_turn(s, rng)            # +2 (newly applied: no decay) then scores 2
    assert s.score == 2 and s.impression == 2
    step(s, REST, rng)          # +2 → 4, scores 4, → 3
    assert s.score == 6 and s.impression == 3


def test_conditional_effect():
    s, rng = state([mk("a", ["集中が3以上の場合、パラメータ+10", "パラメータ+1"])])
    play(s, 0, rng)
    assert s.score == 1
    s, rng = state([mk("a", ["集中が3以上の場合、パラメータ+10", "パラメータ+1"])])
    s.focus = 3
    play(s, 0, rng)
    assert s.score == 13 + 4


def test_upgrade_hand_uses_plus_version():
    base, plus = mk("c", ["パラメータ+5"]), mk("c+", ["パラメータ+9"])
    s, rng = state([mk("a", ["手札をすべてレッスン中強化"], card_type="mental"), base], lib={"c": base, "c+": plus})
    s.plays_left = 2
    play(s, 0, rng)
    play(s, 1, rng)
    assert s.score == 9


# ── search ──

def test_search_prefers_the_obvious_card():
    big, small = mk("big", ["パラメータ+30"], cost=2), mk("small", ["パラメータ+2"], cost=2)
    s, rng = state([small, big], turns=(1.0,))
    assert choose(s, budget=0.2, rng=random.Random(1)) == 1


def test_search_respects_budget():
    import time
    cards = [mk(f"c{i}", [f"パラメータ+{i + 2}", "好調2ターン"], cost=3) for i in range(5)]
    s, rng = state(cards, turns=(5.0,) * 10, filler=10)
    t = time.perf_counter()
    a = choose(s, budget=0.3, rng=random.Random(0))
    assert time.perf_counter() - t < 0.6
    assert a in legal_actions(s)


# ── rules from master data / hiro-gakumas-hero ──

def test_bad_condition_is_667_permil():
    s, rng = state([mk("a", ["パラメータ+1000"])])
    s.tbuff["bad"] = 2
    play(s, 0, rng)
    assert s.score == 667   # 0.668 gave 668


def test_unremove_moves_every_removed_card_to_the_deck_bottom():
    from gk.exam.effects import Zone
    from gk.exam.sim import run
    s, rng = state([mk("a", ["パラメータ+1"])])
    s.removed = [3, 5, 7]
    s.deck = [1, 2]
    run(s, (Zone("unremove"),), rng)
    assert s.removed == [] and s.deck == [3, 5, 7, 1, 2]


def test_debuff_immunity_blocks_by_type_whatever_the_source():
    from gk.exam.effects import Buff
    from gk.exam.sim import run
    own = mk("own", ["元気+15", "元気増加無効2ターン"])
    s, rng = state([own])
    s.debuff_immune = 1
    play(s, 0, rng)
    assert s.debuff_immune == 0 and not s.tbuff.get("no_genki")   # our own card's debuff spends a stack
    s.debuff_immune = 3
    run(s, (Buff("no_active", 0, 1), Buff("cost_add", 2), Buff("no_tag:motivation", 0, 2)), rng)
    assert s.debuff_immune == 0 and not s.tbuff and s.cost_cut == 0
    run(s, (Buff("cost_add", 2),), rng)
    assert s.cost_cut == -2   # 消費体力追加 2


def test_family_card_ban():
    from gk.exam.effects import Buff
    from gk.exam.sim import run
    mot = mk("m", ["やる気+3"], card_type="mental")
    s, rng = state([mot, mk("a", ["パラメータ+1"])])
    run(s, (Buff("no_tag:motivation", 0, 1),), rng)
    assert not playable(s, 0) and playable(s, 1)


def test_turn_start_after_runs_after_the_draw():
    from gk.exam.effects import Trigger, Zone
    from gk.exam.sim import begin
    lib = {"filler+": mk("filler+", ["パラメータ+2"], cost=1)}
    for event in ("turn_drawn", "turn_start"):
        s, rng = state([], filler=10, lib=lib)
        s.hand = []
        s.triggers.append((Trigger(event, (Zone("upgrade_hand"),)), None, None, 0, None))
        begin(s, rng)
        ups = sum(s.cards[i].upgraded for i in s.hand)
        assert ups == (3 if event == "turn_drawn" else 0), event


def test_whim_draws_each_hand_card_a_cost_from_turn_two():
    from gk.exam.sim import WHIM_COSTS, begin
    s, rng = state([], filler=12)
    s.hand = []
    s.tbuff["whim"] = 3
    begin(s, rng)
    assert s.whim == {}
    end_turn(s, rng)
    assert set(s.whim) == set(s.hand) and all(c in WHIM_COSTS for c in s.whim.values())
    i = s.hand[0]
    assert stamina_cost(s, i) == s.whim[i]
    assert sorted(set(WHIM_COSTS)) == list(range(1, 16)) and len(WHIM_COSTS) == 18


def test_last_turn_does_not_tick():
    s, rng = state([], turns=(1.0, 1.0), filler=10)
    s.hand = []
    s.good, s.tbuff["half_cost"] = 3, 2
    end_turn(s, rng)
    assert s.good == 2 and s.tbuff["half_cost"] == 1
    end_turn(s, rng)
    assert s.done and s.good == 2 and s.tbuff["half_cost"] == 1


def test_focus_double_skips_gain_buffs_and_metamorphosis():
    from gk.exam.effects import MulRes
    from gk.exam.sim import META_PREP, run
    s, rng = state([])
    s.focus, s.meta = 10, META_PREP
    s.pct["gain_focus"] = ((50, None),)
    run(s, (MulRes("focus", 2),), rng)
    assert s.focus == 20


def test_every_n_uses_counts_after_the_card_that_installs_it():
    cards = [mk("夏夜", ["以降、スキルカードを5回使用するごとに、パラメータ+4"])] + [mk(f"c{i}", ["元気+1"]) for i in range(5)]
    s, rng = state(cards)
    s.plays_left = 6
    play(s, 0, rng)
    for i in range(1, 5):
        play(s, i, rng)
        assert s.score == 0, i
    play(s, 5, rng)
    assert s.score == 4


def test_every_n_uses_skips_its_card_when_another_trigger_runs_out():
    # a one-use trigger fires and is dropped while the card runs; the card's new trigger must not pass for it
    import dataclasses
    for _ in range(20):
        cards = [mk("夏夜", ["元気+1", "以降、スキルカードを2回使用するごとに、パラメータ+4"]), mk("c", ["元気+1"])]
        s, rng = state(cards)
        s.plays_left = 2
        base = mk("x", ["以降、スキルカードを2回使用するごとに、パラメータ+4"]).effects[0]
        s.triggers.append((dataclasses.replace(base, event="gain", filter="genki", n=1), 1, None, 0, None))
        play(s, 0, rng)
        assert s.score == 4 and len(s.triggers) == 1
        play(s, 1, rng)
        assert s.score == 4


def test_direct_trigger_ignores_indirect_gains():
    """Stage 19 スランプ: 直接効果で好印象が増加後 fires on a card's direct gain, NOT on an 以降 trigger."""
    from gk.exam.compiler import compile_text
    from gk.exam.rulelang import effects_of
    from gk.exam.sim import add_stage, begin

    trig_card = mk("輝く", ["以降、スキルカード使用時、好印象+1"])
    plain_card = mk("plain", ["元気+2"])
    direct_card = mk("direct", ["好印象+2"])
    s, rng = state([trig_card, plain_card, direct_card])
    ev, _, st = compile_text("以降、直接効果で好印象が増加後、スランプ1ターン")
    assert st == "ok"
    add_stage(s, events={1: effects_of(ev)})
    begin(s, rng)
    s.hand = [0, 1, 2]
    s.plays_left = 3
    play(s, 0, rng)          # installs trigger; no impression gained yet
    assert "slump" not in s.tbuff
    play(s, 1, rng)          # trigger gains impression +1 (indirect!) -> must NOT trigger slump
    assert s.impression == 1 and "slump" not in s.tbuff
    play(s, 2, rng)          # direct card gains impression +2 -> MUST trigger slump
    assert s.tbuff.get("slump", 0) >= 1


def test_debuff_count_lifo_cure_and_nervous_no_heal():
    """Stage 23/26/27 debuff mechanics: debuff_count, LIFO 低下状態回復, 緊張, 体力回復無効, すべての低下状態回復."""
    from gk.exam.compiler import compile_text
    from gk.exam.rulelang import effects_of
    from gk.exam.sim import run

    s, rng = state([mk("hit", ["パラメータ+10", "体力回復5"])])
    s.stamina = 10
    setup, _, st = compile_text(
        "レッスン開始時、スランプ パラメータ上昇量減少100% 不調∞ターン 緊張4 体力回復無効 不安∞ターン 消費体力追加2 アクティブスキルカード使用不可"
    )
    assert st == "ok"
    run(s, effects_of(setup), rng)
    assert s.tbuff.get("no_active") == 99 and s.tbuff.get("no_heal") == 99
    cond_r, _, st2 = compile_text("低下状態が4個以上の場合、パラメータ上昇量増加100%")
    assert st2 == "ok"
    run(s, effects_of(cond_r), rng)
    assert s.pct.get("score_boost")
    # 低下状態回復1 cures the most recently applied debuff (no_active) first, keeping score_down
    cure1, _, _ = compile_text("低下状態回復1")
    run(s, effects_of(cure1), rng)
    assert "no_active" not in s.tbuff and "score_down" in s.pct
    # 体力回復無効 blocks heal; すべての低下状態回復 clears all debuffs including nervous & no_heal
    cure_all, _, st3 = compile_text("すべての低下状態回復")
    assert st3 == "ok"
    run(s, effects_of(cure_all), rng)
    assert not s.tbuff and not s.pct.get("score_down") and not s.pct.get("nervous") and s.cost_cut == 0


def test_rarity_triggers_removed_rarity_and_cost_buff():
    from gk.exam.compiler import compile_text
    from gk.exam.rulelang import effects_of
    from gk.exam.sim import add_stage, begin

    r_card = mk("r1", ["元気+1"], rarity="R")
    ssr_card = mk("s1", ["パラメータ+5"], rarity="SSR", tags=("レッスン中1回",))
    cost_card = mk("c1", ["集中消費2", "パラメータ+5"])
    s, rng = state([r_card, ssr_card, cost_card])
    s.focus = 15
    ev1, _, st1 = compile_text("以降、スキルカード（R）使用時、やる気+4")
    it1, _, st2 = compile_text("スキルカードコストで強化状態を消費した時、集中が13以上の場合、集中+2")
    it2, _, st3 = compile_text("ターン開始時、除外にあるスキルカード（SSR）1枚につき、パラメータ上昇量減少5%（1ターン）")
    assert st1 == st2 == st3 == "ok"
    add_stage(s, events={1: effects_of(ev1)}, items=[effects_of(it1), effects_of(it2)])
    begin(s, rng)
    s.hand = [0, 1, 2]
    s.plays_left = 3
    play(s, 0, rng)
    assert s.motivation == 4
    play(s, 1, rng)
    assert s.motivation == 4 and len(s.removed) == 1
    play(s, 2, rng)
    assert s.focus == 15  # 15 - 2 cost + 2 trigger
    end_turn(s, rng)
    assert sum(v for v, _ in s.pct.get("score_down", ())) == 5



def test_upgrade_finds_the_plus_card_of_a_base_spelt_with_kanji_one():
    from gk.exam.sim import _upgrade
    base, plus = mk("ドリーマ一", ["好印象+1"]), mk("ドリーマー+", ["好印象+4"])
    s, _ = state([base], lib={"ドリーマ一": base, "ドリーマー+": plus})
    _upgrade(s, 0)
    assert s.cards[0].name == "ドリーマー+"
