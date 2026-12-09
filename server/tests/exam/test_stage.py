"""Stage battle (アイドルへの道) wording, events, P items and troubles."""
import math
import random

from gk.exam.effects import (
    Buff, Cond, Delayed, ExtraPlay, Gain, If, MulRes, ScorePct, StageStart, Trigger, parse_card, parse_line,
    parse_stage_text,
)
from gk.exam.search import evaluate
from gk.exam import sim
from gk.exam.sim import apply, begin, end_turn, new_state, REST


def mk(name, lines, cost=0, card_type="active"):
    return parse_card({
        "name": name, "effects": list(lines), "tags": [], "type": "センス", "upgraded": False,
        "card": {"card_type": card_type, "cost": {"kind": "stamina", "value": cost}, "rarity": "R"},
    })


def add_stage(s, events=None, items=(), *args, **kw):
    """These tests write stage text: compile it (as compile_stage does) and load the effects."""
    sim.add_stage(s, {t: parse_stage_text(x) for t, x in (events or {}).items()},
                  [parse_stage_text(x) for x in items], *args, **kw)


FILLER = mk("filler", ["パラメータ+1"])


def state(hand, turns=(1.0,) * 8, filler=12):
    rng = random.Random(0)
    s = new_state(list(hand) + [FILLER] * filler, list(turns), 30, rng, start=False)
    s.deck = list(range(len(hand), len(hand) + filler))
    s.hand = list(range(len(hand)))
    return s, rng


def next_turn(s, rng, hand=()):
    """End the turn, then make the new hand exactly `hand` (instance ids)."""
    end_turn(s, rng)
    s.deck += [i for i in s.hand if i not in hand]
    s.hand = list(hand)
    for i in hand:
        for pile in (s.deck, s.discard):
            if i in pile:
                pile.remove(i)


# ── parsing ──

def test_battle_wording_parses_like_zukan():
    assert parse_line("好印象の30%分スコア上昇") == parse_line("好印象の30%分パラメータ上昇") == [ScorePct("impression", 30)]
    assert parse_line("スコア上昇量減少20%(4ターン)") == parse_line("パラメータ上昇量減少20%(4ターン)") \
        == [Buff("score_down", 20, 4)]


def test_event_icon_noise():
    """Stage events and items as the road agent read them (氷渡香名江 stages 10, 11)."""
    assert parse_stage_text("`集中+10") == [Gain("focus", 10)]
    assert parse_stage_text("ビジアル集中が25以上の場合、スコア+5(4回)") == parse_stage_text("集中が25以上の場合、スコア+5(4回)")
    t, = parse_stage_text("ターン開始時、M集中が25以上の場合、スコア上昇量増加100%(1ターン)")
    assert t.cond == Cond("res", "focus", ">=", 25) and t.then == (Buff("score_boost", 100, 1),)
    assert parse_stage_text("好調状態でない場合、気まぐれ1ターン三") == [If(Cond("inactive", "good"), (Buff("whim", 0, 1),))]
    assert parse_stage_text("試験・ステージ開始後、メタモルフォーゼ(支度)M集中+1(試験・ステージ内1回)") == \
        [StageStart((Buff("metamorphosis", 1), Gain("focus", 1)))]


def test_slump_and_fixed_genki_under_no_genki():
    assert parse_stage_text("集中が19以下の場合、スランプ1ターン三") == [If(Cond("res", "focus", "<=", 19), (Buff("slump", 0, 1),))]
    s, rng = state([mk("a", ["パラメータ+30"]), mk("b", ["元気+3"])])
    s.tbuff["slump"] = 1
    apply(s, 0, rng)
    assert s.score == 0
    s, rng = state([mk("a", ["元気+3"])])
    s.tbuff["no_genki"] = 2
    add_stage(s, items=["ターン開始時、固定元気+2"], now=1)
    end_turn(s, rng)
    assert s.genki == 2


def test_conditions_on_score_and_previous_card():
    assert parse_line("スコアが5000未満の場合、好印象+3") == [If(Cond("res", "score", "<", 5000), (Gain("impression", 3),))]
    assert parse_line("スコアが5000以上の場合、好印象+3")[0].cond == Cond("res", "score", ">=", 5000)
    assert parse_line("直前にアクティブスキルカードを使用した状態の場合、好印象+3")[0].cond == Cond("last_type", name="active")
    assert parse_line("好印象2倍") == [MulRes("impression", 2)]


def test_troubles():
    assert parse_line("不調3ターン") == [Buff("bad", 0, 3)]
    assert parse_line("不安2ターン") == [Buff("anxiety", 0, 2)]


def test_item_trigger_with_period():
    t, = parse_stage_text("メンタルスキルカード使用時、直前にメンタルスキルカードを使用した状態の場合、好印象+4（開始7ターンの間有効）")
    assert t == Trigger("use", (Gain("impression", 4),), filter="mental", cond=Cond("last_type", name="mental"), until=7)


def test_item_stage_start_parts_count_from_turn_1():
    e, = parse_stage_text("試験・ステージ開始時、スコア上昇量減少20%（4ターン）3ターン後、やる気+2・スキルカード使用数追加+1 "
                          "6ターン後、好印象+4（試験・ステージ内1回）")
    assert e == StageStart((Buff("score_down", 20, 4), Delayed(3, (Gain("motivation", 2), ExtraPlay(1))),
                            Delayed(6, (Gain("impression", 4),))))
    # the P図鑑 OCR glues '+1' to '6ターン後'
    z, = parse_stage_text(["レッスン開始時、", "パラメータ上昇量減少20%(4ター)",
                           "3ター後、 やる気+2・スキルカード使用数追加+16ターン後、 好印象+4", "(レッスン内1回)"])
    assert z == e


def test_item_turn_type():
    t, = parse_stage_text("ダンスターンなら、ターン開始時、スキルカード使用数追加+1（試験・ステージ内1回）")
    assert t == Trigger("turn_start", (ExtraPlay(1),), cond=Cond("turn_type", name="da"), limit=1)
    t2, = parse_stage_text(["【ダンスレッスン・ダンスターンのみ】ター開始時、", "固定元気+4", "(レッスン内1回)"])
    assert t2.cond == Cond("turn_type", name="da") and t2.limit == 1


def test_event_later_trigger():
    t, = parse_stage_text("以降、アクティブスキルカード使用時、直前にアクティブスキルカードを使用した状態の場合、好印象の100%分スコア上昇")
    assert t == Trigger("use", (ScorePct("impression", 100),), filter="active", cond=Cond("last_type", name="active"))


# ── simulation ──

def test_score_down_multiplies():
    # live check: Vi 1905%, スコア上昇量減少20%, 好印象 33, 好印象の260%分 → previewed 1315
    s, rng = state([mk("POW", ["好印象の260%分スコア上昇"])], turns=(19.05,) * 4)
    s.impression = 33
    add_stage(s, items=["試験・ステージ開始時、スコア上昇量減少20%（4ターン）"])
    begin(s, rng)
    apply(s, 0, rng)
    # rounded up three times: ceil(33 × 2.6) = 86 → ceil(86 × 0.8) = 69 → ceil(69 × 19.05) = 1315
    assert s.score == 1315


def test_impression_scores_at_end_and_drops_at_next_start():
    s, rng = state([mk("a", ["好印象+9"])], turns=(2.0,) * 4)
    add_stage(s, events={2: "好印象が9以上の場合、好印象+5", 3: "好印象が7以上の場合、好印象+100"}, now=1)
    apply(s, 0, rng)
    end_turn(s, rng)
    assert s.score == 18            # 9 × 2 at turn 1's end
    assert s.impression == 14       # newly applied: no tick at turn 1's end, so turn 2's event (9 or more) fires
    end_turn(s, rng)                # turn 2 end scores 14 and ticks (the event's +5 came at the turn start)
    assert s.score == 18 + 28 and s.impression == 113


def test_last_type_item_and_expiry():
    m = mk("m", ["好印象+1"], card_type="mental")
    s, rng = state([m, m, m, m])
    add_stage(s, items=["メンタルスキルカード使用時、直前にメンタルスキルカードを使用した状態の場合、好印象+4（開始2ターンの間有効）"],
              now=1)
    s.plays_left = 3
    apply(s, 0, rng)
    assert s.impression == 1        # nothing played before
    apply(s, 1, rng)
    assert s.impression == 1 + 4 + 1
    s.turn = 3                      # past 開始2ターン
    apply(s, 2, rng)
    assert s.impression == 6 + 1


def test_stage_item_parts_already_past_are_dropped():
    s, rng = state([])
    add_stage(s, items=["試験・ステージ開始時、スコア上昇量減少20%（4ターン）3ターン後、やる気+2・スキルカード使用数追加+1 "
                        "6ターン後、好印象+4（試験・ステージ内1回）"], now=4)
    assert [(t, e) for t, _, e in s.delayed] == [(7, (Gain("impression", 4),))]
    assert "score_down" not in s.pct
    s2, rng = state([])
    add_stage(s2, items=["試験・ステージ開始時、スコア上昇量減少20%（4ターン）3ターン後、やる気+2・スキルカード使用数追加+1"])
    begin(s2, rng)
    assert s2.pct["score_down"] == ((20, 4),)
    for _ in range(3):
        end_turn(s2, rng)
    assert s2.turn == 4 and s2.motivation == 2 and s2.plays_left == 2


def test_dance_turn_item_once():
    s, rng = state([])
    add_stage(s, items=["ダンスターンなら、ターン開始時、スキルカード使用数追加+1（試験・ステージ内1回）"],
              turn_types=["vo", "da", "da", "vi"])
    begin(s, rng)
    assert s.plays_left == 1
    end_turn(s, rng)
    assert s.plays_left == 2
    end_turn(s, rng)
    assert s.plays_left == 1        # 1回 only


def test_later_event_installs_trigger():
    a = mk("a", ["好印象+10"])
    s, rng = state([a, a, a])
    s.plays_left = 3
    add_stage(s, events={1: "以降、アクティブスキルカード使用時、直前にアクティブスキルカードを使用した状態の場合、好印象の100%分スコア上昇"},
              now=1)
    apply(s, 0, rng)
    assert s.score == 0
    apply(s, 1, rng)
    assert s.score == 10


def test_extra_draw():
    s, rng = state([])
    add_stage(s, extra_draw=1)
    begin(s, rng)
    assert len(s.hand) == 4


def test_impression_extra_scores_again():
    s, rng = state([mk("a", ["好印象追加発動+1(2ターン)"])])
    s.impression = 10
    apply(s, 0, rng)
    end_turn(s, rng)
    assert s.score == 20


def test_troubles_and_immunity():
    s, rng = state([mk("a", ["パラメータ+30"])])
    add_stage(s, events={2: "スコアが100未満の場合、不調3ターン"}, now=1)
    end_turn(s, rng)
    assert s.tbuff.get("bad") == 3
    s.hand = [0]
    s.plays_left = 1
    apply(s, 0, rng)
    assert s.score == 21            # ceil(30 × 0.668)
    s2, rng = state([mk("g", ["元気+10"])])
    add_stage(s2, events={1: "不安2ターン"})
    begin(s2, rng)
    s2.hand = [0]
    apply(s2, 0, rng)
    assert s2.genki == 7            # 不安: 元気 gains ×0.67, rounded up
    s3, rng = state([])
    s3.debuff_immune = 1
    add_stage(s3, events={1: "不調2ターン"})
    begin(s3, rng)
    assert "bad" not in s3.tbuff and s3.debuff_immune == 0


def test_search_sees_event_thresholds():
    imp, hit = mk("imp", ["好印象+5"]), mk("hit", ["パラメータ+40"])
    s, rng = state([imp, hit], turns=(1.0, 1.0), filler=6)
    add_stage(s, events={2: "好印象が4以上の場合、スコア+500"}, now=1)
    stats = evaluate(s, rng=random.Random(1), max_rollouts=40)
    assert stats[0][0] > stats[1][0] and stats[0][0] > stats[REST][0]


def test_stage_rules_recompile_after_a_parser_change(monkeypatch):
    from gk.exam import rulelang
    from gk.exam.compiler import compile_stage
    c = compile_stage({"events": {"3": "集中+10"}, "items": [], "deck": ["x"], "turns": [{"mult": 1}]})
    assert rulelang.is_compiled(c)
    monkeypatch.setattr(rulelang, "_PARSER", "changed")
    assert not rulelang.is_compiled(c)


def test_more_stage_event_wording():
    """Events as read on 氷渡香名江 stages 4–10 (OCR noise included)."""
    hc = Cond("buff", name="half_cost")
    assert parse_stage_text("G消費体力減少状態の場合、消費体力减少4ターン") == [If(hc, (Buff("half_cost", 0, 4),))]
    assert parse_stage_text("消費体力減少状態の場合、`集中2倍") == [If(hc, (MulRes("focus", 2),))]
    assert parse_stage_text("直前にMメンタルスキルカードを使用していた場合、好調5ターン") == \
        [If(Cond("last_type", name="mental"), (Gain("good", 5),))]
    assert parse_stage_text("集中が2以下の場合、手札减少1(3タ-)")[0].then == (Buff("hand_down", 1, 3),)
    assert parse_stage_text("集中が2以下の場合、弱気2")[0].then == (Buff("timid", 2),)
    assert parse_stage_text("体力が20%以上の場合、絶好調9タン三")[0].then == (Gain("perfect", 9),)
    assert parse_stage_text("ビジュアルターンなら、ターン開始時、C固定元気+2") == \
        parse_stage_text("ビジュアルターンなら、ターン開始時、固定元気+2")


def test_timid_hand_down_and_buff_condition():
    s, rng = state([mk("g", ["元気+3"])])
    s.pct["timid"] = ((2, None),)
    apply(s, 0, rng)
    assert s.genki == 1                       # 弱気2: 元気 gains −2
    s, rng = state([])
    s.pct["hand_down"] = ((1, 2),)
    end_turn(s, rng)
    assert len(s.hand) == 2                   # 手札減少1: draws 3 − 1
    s, rng = state([mk("a", ["消費体力減少状態の場合、パラメータ+10"])])
    apply(s, 0, rng)
    assert s.score == 0


# The events of 氷渡香名江 stages 4–12 that compiled to unknown text before the stage-event normaliser,
# as the road agent saved them. Each legible one must compile in full.
KANAE_EVENTS = [
    "ボーカルボーカル集中が17以上の場合、除外にあるスキルカードを山札の一番下に移動",
    "集中が17以上の場合、除外にあるスキルカドを山札の一番下に移動",
    "体力が20%以上の場合、絶好調9タン三",
    "集中が3以上の場合、`集中+10",
    "`集中が20以上の場合、スコア+5(3回)",
    "好調状態でない場合、気まぐれ1ターン三",
    "ビジアル集中が25以上の場合、スコア+5(4回)",
    "好調状態でない場合、気まぐれ1ターン",
    "集中が4以上の場合、`集中+10",
    "集中が19以下の場合、スランプ1ターン三",
    "集中が2以下の場合、弱気2",
    "消費体力減少状態の場合、消費体力减少5ターン",
    "`集中が8以下の場合、元気増加無効3ターン",
    "`集中が2以下の場合、不調5ターン",
    "G消費体力減少状態の場合、消費体力减少4ターン",
    "消費体力減少状態の場合、`集中+7",
    "消費体力減少状態の場合、`集中2倍",
    "集中が2以下の場合、手札减少1(3タ-)",
    "スキカー用数追加+1",
    "直前にMメンタルスキルカードを使用していた場合、好調5ターン",
    "直前にァクティブスキルカードを使用していた場合、体力回復15",
    "`集中が3以上の場合、消費体力削減1",
    "集中が13以上の場合、`集中2倍",
]
# cut off or garbled on screen: these stay unknown (and are listed in the stage's `partial`)
KANAE_UNREADABLE = [
    "ボーカル集中が17以上の場合、除外にあるスキル", "集中が12以上の場合、消費体力減少三", "集中が30以上の場合、スコア",
    "好调状能了合スランプ", "以咚勺级了二",
]


def test_kanae_stage_events_compile():
    from gk.exam.compiler import compile_text
    for text in KANAE_EVENTS:
        rules, shown, status = compile_text(text)
        assert status == "ok" and "?" not in shown, (text, shown)
    for text in KANAE_UNREADABLE:
        assert compile_text(text)[2] == "partial", text
    assert parse_stage_text("集中が17以上の場合、除外にあるスキルカドを山札の一番下に移動")[0].then[0].op == "unremove"
    assert parse_stage_text("スキカー用数追加+1") == [ExtraPlay(1)]
    assert parse_stage_text("`集中が20以上の場合、スコア+5(3回)")[0].then == tuple(parse_line("パラメータ+5(3回)"))


def test_sleepy_is_playable_and_removed():
    from gk.exam.sim import SLEEPY, _new_card, legal_actions
    s, rng = state([mk("a", ["パラメータ+30"])])
    i = _new_card(s, SLEEPY)
    s.trouble = 1
    s.hand = [i]
    s.plays_left = 1
    assert i in legal_actions(s)
    apply(s, i, rng)
    assert i in s.removed and s.trouble == 0 and s.score == 0 and s.turn_over


def test_stage_18_event_ocr():
    from gk.exam.compiler import compile_text
    assert compile_text("集中が6以上の場合、以降、タン開始後、スキルカードを引く")[2] == "ok"           # タン → ターン
    assert compile_text("集中2倍集中が27以上の場合、`三")[1] == "if focus>=27: multiply focus x2"   # swapped lines
    assert compile_text("ターン内にスキルカードを2回使用するごとに、■低下状態無効2回")[2] == "ok"     # ■ icon


def test_every_uses_in_a_turn_resets_each_turn():
    s, rng = state([mk("a", ["パラメータ+1"]), mk("b", ["パラメータ+1"]), mk("c", ["パラメータ+1"])])
    add_stage(s, items=["ターン内にスキルカードを2回使用するごとに、低下状態無効2回"], now=1)
    begin(s, rng)
    s.hand, s.plays_left = [0], 1
    apply(s, 0, rng)                 # 1 use this turn
    end_turn(s, rng)
    s.hand, s.plays_left = [1], 2
    apply(s, 1, rng)                 # 1st use of the new turn: not a pair yet
    assert s.debuff_immune == 0
    s.hand = [2]
    apply(s, 2, rng)                 # 2nd use this turn
    assert s.debuff_immune == 2


def test_stage_20_item_ocr():
    from gk.exam.compiler import compile_text
    assert compile_text("ビジュアルターンなら、ターン開始時、固定元気+2場合、")[2] == "ok"
    r, txt, st = compile_text("アクティブスキルカード使用時、直前にメンタルスキルカードを使用した状態のターン追加+1(試験・ステージ内9回)")
    assert st == "ok" and txt == "whenever card use [active], if last card mental (max 9): turns +1"
    assert compile_text("不調19ターンボーカル")[1] == "buff bad for 19 turns"


def test_icon_glyphs_dropped():
    from gk.exam.compiler import compile_text
    assert compile_text("ターン内にスキルカードを2回使用するごとに、🙌低下状態無効2回")[2] == "ok"
    assert compile_text("スコアが30000以上の場合、スコア上昇↑量増加300%(4ターン)")[2] == "ok"


def test_icon_read_as_hi():
    from gk.exam.compiler import compile_text
    assert compile_text("集中が20以上の場合、日パラメータ上昇量増加200%")[2] == "ok"


def test_swapped_focus_factor():
    from gk.exam.effects import normalise
    assert normalise("パラメータ1.5(集中効果を34倍適用)") == "パラメータ+34(集中効果を1.5倍適用)"


def test_stray_baai_at_item_start():
    from gk.exam.compiler import compile_text
    t = "場合、アクティブスキルカード使用時、直前にメンタルスキルカードを使用した状態のターン追加+1(試験・ステージ内9回)"
    assert compile_text(t)[2] == "ok"


def test_stage21_texts():
    from gk.exam.compiler import compile_text
    assert compile_text("集中が20以上の場合、除外にある消費体カが4以上のスキルカードを山札のランダムな位置に移動ダンス")[2] == "ok"
    assert compile_text("試験・ステージ開始時、消費体力増加∞ターン(試験・ステージ内1回)")[1] == "at stage start: buff double_cost for 99 turns"
    assert compile_text("最終ターンのターン終了時、試験・ステージ中に消費した体力の500%分パラメータ上昇(試験・ステージ内1回)")[1] == \
        "last turn at turn end: score 500% of consumed_stamina"


def test_stage21_garbled_events():
    from gk.exam.compiler import compile_text
    assert compile_text("日M集中が11以上の場合、スコア上昇量増加100%")[1] == "if focus>=11: buff score_boost 100"
    assert compile_text("🌸ビジュアルスコア上昇量集中が25以上の場合、増加300%")[1] == "if focus>=25: buff score_boost 300"
    assert compile_text("集中が25以上の場合、日スコア上昇量M増加300%ボーカル")[1] == "if focus>=25: buff score_boost 300"


def test_complete_cut_items(tmp_path):
    import json
    from gk.agent.road import complete_items
    p = tmp_path / "items.json"
    p.write_text(json.dumps([{"name": "初星オブジェ（金）", "lines": ["最終ターンのターン終了時、",
                 "レッスン中に消費した体力の500%分パラメータ上昇", "（レッスン内1回）"]}], ensure_ascii=False))
    items = {"初星オブジェ(金)": "最終ターンのターン終了時、試験・ステージ中に消費した体カの", "x": "体力回復6"}
    assert [n for n, _ in complete_items(items, p)] == ["初星オブジェ(金)"]
    assert "500%" in items["初星オブジェ(金)"] and items["x"] == "体力回復6"


def test_stage22_texts():
    from gk.exam.compiler import compile_text
    assert compile_text("直接効果で集中が増加後、眠気を捨札に生成")[1] == "whenever focus gained: zone gen_sleepy to discard"
    assert compile_text("ターン開始時、山札か捨札にあるトラブルカードが7枚以上の場合、アイドル固有Pアイテムの発動回数+1、"
                        "トラブルカードを除外に移動(試験・ステージ内10回)")[2] == "ok"
    assert compile_text("集中がない場合、集中効果のスキルカド使用不可(3タ)")[1] == "if focus=0: buff no_tag:focus for 3 turns"
    assert compile_text("集中が7以上の場合、スキルカード使`用数追加+1×国")[1] == "if focus>=7: plays +1"
    assert compile_text("集中が10以上の場合、除外にあるスキルカード(SR,SSR)を山札の一番下に移動")[2] == "ok"


def test_stage24_texts():
    from gk.exam.compiler import compile_text
    assert compile_text("■アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製(試験・ステージ内5回)")[1] == \
        "whenever card use [active] (max 5): zone copy_hand_bottom"
    assert compile_text("M集中が18以上の場合、スキルカード使用数追加+1二")[1] == "if focus>=18: plays +1"
    assert compile_text("M集中が25以上の場合、şスキルカード使用数追加+1")[1] == "if focus>=25: plays +1"


def test_glued_turn_header():
    from gk.exam.compiler import compile_text
    assert compile_text("好印象が2以上の場合、やる気+105タ-目好印象が6以下の場合、アクティブスキルカード使用不可(5ターン)")[1] == \
        "if impression>=2: gain motivation +10"


def test_condition_mid_word():
    from gk.exam.compiler import compile_text
    assert compile_text("スキルカー好印象が24以上の場合、ド使用数追加+1")[1] == "if impression>=24: plays +1"
    assert compile_text("スキルカ好印象が24以上の場合、ド使用数追加+1")[1] == "if impression>=24: plays +1"
    assert compile_text("好印象が24以上の場合、スキルカード使用数追加+1三X")[1] == "if impression>=24: plays +1"


def test_icon_glyph_junk():
    from gk.exam.compiler import compile_text
    assert compile_text("好印象が6以下の場合、(A)アクティブスキルカード使用不可(5ターン)")[2] == "ok"
    assert compile_text("好印象が24以上の場合、@スキルカード使用数追加+1国")[1] == "if impression>=24: plays +1"
    assert compile_text("好印象が43以上の場合、←スコア上昇量増加80%国")[2] == "ok"


def test_lost_comma_after_turn_end():
    from gk.exam.compiler import compile_text
    assert compile_text("好印象が41以上の場合、以降、夕ン終了時好印象の200%分スコア上昇三")[1] == \
        "if impression>=41: whenever turn end: score 200% of impression"


def test_trailing_letter_and_type_word():
    from gk.exam.compiler import compile_text
    assert compile_text("以降、夕ン終了時、好印象が55以上の場合、元気の400%分スコア上昇Cビジュアル")[2] == "ok"
    assert compile_text("以降、夕ーン終了時、の好印象が55以上の場合、元気の400%分スコア上昇")[2] == "ok"


def test_an_added_turn_goes_after_the_schedule():
    s, rng = state([mk("extra", ["ターン追加+1"]), mk("later", ["2ターン後、パラメータ+7"])],
                   turns=(1.0, 1.0, 3.0), filler=12)
    add_stage(s, {2: "パラメータ+100", 3: "パラメータ+1000"}, (), ["vo", "da", "vi"])
    sim.begin(s, rng)
    s.hand = [0, 1]
    sim.apply(s, 0, rng)
    assert (s.max_turns, s.mults, s.turn_types) == (4, [1.0, 1.0, 3.0, 3.0], ["vo", "da", "vi", "vi"])
    sim.end_turn(s, rng)
    assert s.turn == 2 and s.score == 100       # turn 2's event on turn 2, not one early or late
    s.hand = [1]
    sim.apply(s, 1, rng)
    sim.end_turn(s, rng)
    assert s.turn == 3 and s.score == 3100
    sim.end_turn(s, rng)
    assert s.turn == 4 and not s.done and sim.turn_type(s) == "vi" and s.score == 3121   # 2ターン後 counts it
    sim.end_turn(s, rng)
    assert s.done
