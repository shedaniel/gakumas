"""Hand card previews (gk.exam.stage.preview): the immediate score_gain and turn_end_gain against スキップ."""
import random

from gk.exam import sim
from gk.exam.effects import parse_card, parse_stage_text
from gk.exam.sim import REST, apply, close_turn, end_turn, new_state
from gk.exam.stage import preview, skip_turn_end


def mk(name, lines, cost=0, card_type="active"):
    return parse_card({
        "name": name, "effects": list(lines), "tags": [], "type": "センス", "upgraded": False,
        "card": {"card_type": card_type, "cost": {"kind": "stamina", "value": cost}, "rarity": "R"},
    })


FILLER = mk("filler", ["パラメータ+1"])


def state(hand, turns=(2.0,) * 4, filler=12):
    s = new_state(list(hand) + [FILLER] * filler, list(turns), 30, random.Random(0), start=False)
    s.deck = list(range(len(hand), len(hand) + filler))
    s.hand = list(range(len(hand)))
    return s


def test_impression_card_scores_at_turn_end_only():
    s = state([mk("imp", ["好印象+5"])])
    p = preview(s, 0)
    assert p["score_gain"] == 0
    assert p["turn_end_gain"] == 10        # 好印象 5 × 2.0 at this turn's end


def test_score_card_with_impression_held():
    s = state([mk("hit", ["パラメータ+10"]), mk("imp", ["好印象+3", "パラメータ+4"])])
    s.impression = 3
    hit, imp = preview(s, 0), preview(s, 1)
    assert hit["score_gain"] == 20 and hit["turn_end_gain"] == 20   # 好印象 scores in both branches
    assert imp["score_gain"] == 8 and imp["turn_end_gain"] == 8 + 6  # +3 好印象 more at the end
    assert all(p["turn_end_gain"] >= p["score_gain"] for p in (hit, imp))


def test_skip_baseline_is_turn_end_without_next_turn_start():
    s = state([mk("hit", ["パラメータ+10"])])
    s.impression = 4
    sim.add_stage(s, {2: parse_stage_text("パラメータ+100")}, [parse_stage_text("ターン開始時、パラメータ+50")])
    before = (s.score, s.turn, list(s.hand), s.impression)
    base = skip_turn_end(s)
    assert base == 8                                  # 好印象 4 × 2.0; no turn-2 event or turn-start item
    assert (s.score, s.turn, list(s.hand), s.impression) == before
    c, r = s.copy(), random.Random(0)
    apply(c, REST, r)
    end_turn(c, r)
    assert c.score > base
    assert preview(s, 0)["turn_end_gain"] == preview(s, 0, base)["turn_end_gain"] == 20


def test_extra_play_card_still_ends_the_turn_after_it():
    s = state([mk("more", ["スキルカード使用数追加+1", "好印象+2"]), mk("hit", ["パラメータ+10"])])
    p = preview(s, 0)
    assert p["score_gain"] == 0 and p["turn_end_gain"] == 4


def test_close_turn_on_the_last_turn():
    s = state([mk("imp", ["好印象+5"])], turns=(2.0,))
    assert preview(s, 0)["turn_end_gain"] == 10
    c = s.copy()
    assert close_turn(c, random.Random(0)) is False and c.done


def test_preview_is_deterministic():
    draw = mk("draw", ["スキルカードを2枚引く", "好印象+1"])
    hand = [draw, mk("imp", ["好印象+5"]), mk("hit", ["パラメータ+10"])]
    s = new_state(hand + [mk(f"f{i}", [f"パラメータ+{i}"]) for i in range(10)], [2.0] * 4, 30,
                  random.Random(0), start=False)
    s.deck = list(range(3, 13))
    s.hand = [0, 1, 2]
    a = [preview(s, i) for i in s.hand]
    b = [preview(s.copy(), i) for i in s.hand]
    assert a == b
