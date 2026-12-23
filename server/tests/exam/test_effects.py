import random

import pytest

from gk.exam.effects import (
    Cond, Delayed, Draw, ExtraPlay, Gain, If, MulRes, Score, ScorePct, Stance, Trigger, Unknown, Zone,
    load_cards, load_entries, normalise, parse_line, zukan_path,
)


def test_normalise_ocr_noise():
    assert normalise("手札をすベてレッスン中強化") == "手札をすべてレッスン中強化"
    assert normalise("消費体力削减 2") == "消費体力削減2"
    assert normalise("好印象強化+50%(3夕-)") == "好印象強化+50%(3ターン)"
    assert normalise("国 スキルカード使用数追加+1") == "スキルカード使用数追加+1"


@pytest.mark.parametrize("line,want", [
    ("元気+5", [Gain("genki", 5)]),
    ("パラメータ+4 (2回)", [Score(4, times=2)]),
    ("パラメータ+6 集中効果を1.5倍適用）", [Score(6, focus_mult=1.5)]),
    ("好調3ターン", [Gain("good", 3)]),
    ("好印象の120%分パラメータ上昇", [ScorePct("impression", 120)]),
    ("スキルカードを2枚引く", [Draw(2)]),
    ("スキルカード使用数追加+1", [ExtraPlay(1)]),
    ("強気2段階目に変更", [Stance("strength", 2)]),
    ("好印象2倍", [MulRes("impression", 2)]),
    ("眠気を山札のランダムな位置に 生成", [Zone("gen_sleepy", where="random")]),
    ("眠気を山札のランダムな位置に 0 生成", [Zone("gen_sleepy", where="random")]),
    ("集中がN以上の場合、パラメータ+3".replace("N", "4"),
     [If(Cond("res", "focus", ">=", 4), (Score(3),))]),
    ("次のターン、 元気+3", [Delayed(1, (Gain("genki", 3),))]),
])
def test_parse_lines(line, want):
    assert parse_line(line) == want


def test_lines_joined_by_a_trailing_dot_and_a_lost_comma():
    from gk.exam.compiler import compile_card
    from gk.exam.effects import parse_stage_text

    c = compile_card({"name": "x", "effects": ["手を伸ばした先にの元気値増加+5·", "パラメータ上昇回数増加+2"],
                      "card": {"card_type": "mental"}})
    assert [r["scope"] for r in c["rules"]] == ["name:手を伸ばした先に"] * 2
    t = parse_stage_text(["全力になった時、全力値が10以上の場合", "元気+6", "(レッスン内2回)"])
    assert isinstance(t[0], Trigger) and t[0].cond == Cond("res", "fullpower", ">=", 10)


def test_merged_line_splits():
    got = parse_line("体力消費6レッスン開始時手札に入る")
    assert [type(e).__name__ for e in got] == ["StaminaCostLine", "StartInHand"]


def test_trigger():
    (t,) = parse_line("以降、ターン終了時、 好印象+2")
    assert isinstance(t, Trigger) and t.event == "turn_end" and t.then == (Gain("impression", 2),)
    (t,) = parse_line("以降のNターンの間、ターン開始時、パラメータ+5".replace("N", "3"))
    assert t.turns == 3 and t.event == "turn_start"


def test_unknown_is_kept():
    assert parse_line("ふしぎな効果+3") == [Unknown("ふしぎな効果+3")]


ZUKAN = zukan_path()


@pytest.mark.skipif(not ZUKAN.exists(), reason="no P図鑑 catalogue (data/zukan/zukan.json; set GK_DATA)")
def test_parse_whole_catalogue():
    from gk.exam.compiler import parse_catalogue
    entries = load_entries()
    cards = parse_catalogue()
    assert len(entries) >= 900 and len(cards) >= 900
    for plan in ("センス", "ロジック"):
        sel = [c for c in cards.values() if c.plan == plan]
        assert sum(c.parsed for c in sel) / len(sel) >= 0.95, plan


def test_every_card_simulates():   # from the rule DB (rules/cards.json), so no scrape needed
    from gk.exam.sim import legal_actions, new_state, step
    lib = load_cards()
    rng = random.Random(0)
    cards = list(lib.values())
    for k in range(0, len(cards), 12):
        deck = cards[k:k + 12]
        s = new_state(deck, [3.0] * 8, 40, rng, lib=lib)
        while not s.done:
            step(s, rng.choice(legal_actions(s)), rng)
        assert s.score >= 0


def test_mental_ban_event_with_an_icon_read():
    """Stage 16's T7 event as read (2026-12-10): the M icon before メンタル read as 「M)」, 「ターン」 as 「ター」."""
    got = parse_line("体力が20%以下の場合、M)メンタルスキルカード使用不可(2ター)")
    assert not any(isinstance(e, Unknown) for e in got[0].then)
    assert got[0].then[0].kind == "no_mental" and got[0].then[0].turns == 2


def test_overnight_stage_event_and_item_ocr_fixes():
    from gk.exam.effects import parse_stage_text

    # 2026-12-10, 倉本千奈 stage 15: 「元気1.5倍」 read as 「元気15倍X閉じる」 compiled as ×15 instead of ×1.5
    assert parse_line("元気15倍X閉じる") == [MulRes("genki", 1.5)]
    got = parse_line("やる気が40以上の場合元気15倍")
    assert got == [If(Cond("res", "motivation", ">=", 40), (MulRes("genki", 1.5),))]
    # 私がスター must not be corrupted to 私がスターン by the ター→ターン rule
    (item,) = parse_stage_text(["私がスター使用後、Tトラブルカードを除外に移動"])
    assert isinstance(item, Trigger) and item.event == "used" and item.filter == "name:私がスター"
    # T13 resume misread (「以降アクティブ…使用C時」), T8 icon/next-header noise, T15/T20 icon noise
    (t13,) = parse_line("以降アクティブスキルカード使用C時、元気の50%分スコア上昇")
    assert isinstance(t13, Trigger) and t13.event == "use" and t13.filter == "active"
    (t8a,) = parse_line("鸿やる気が25以上の場合、以降、夕ン開始後、スキルカードを引く")
    (t8b,) = parse_line("やる気が25以上の場合、以降、タン開始後、スキルカードを引く11タ-目")
    assert isinstance(t8a, If) and t8a == t8b and not any(isinstance(x, Unknown) for x in t8a.then[0].then)
    (t15,) = parse_line("元気が299以下の場合、回気まぐれ1ターン")
    assert isinstance(t15, If) and t15.then[0].kind == "whim"
    (t20,) = parse_line("日体力が50%以上の場合、スコア上昇量増加100%(2夕ーン)三X")
    assert isinstance(t20, If) and len(t20.then) == 1 and t20.then[0].kind == "score_boost" and t20.then[0].turns == 2


def test_live_garbled_stage_events_normalise_and_compile():
    from gk.exam.compiler import compile_text
    from gk.exam.effects import Buff, parse_stage_text

    cases = [
        ("6好印象が24以上の場合、スキルカード使用数追加+1三",
         [If(Cond("res", "impression", ">=", 24), (ExtraPlay(1),))]),
        ("に好印象が33以上の場合、スキルカード使用数追加+1",
         [If(Cond("res", "impression", ">=", 33), (ExtraPlay(1),))]),
        ("好印象が43以上の場合、←スコア上昇量増加80%",
         [If(Cond("res", "impression", ">=", 43), (Buff("score_boost", 80, None),))]),
        ("アクティブス好印象が6以下の場合、(Aキルカード使用不可(5ターン)",
         [If(Cond("res", "impression", "<=", 6), (Buff("no_active", 0, 5),))]),
        ("スランプ好調状態でない場合、1ターン",
         [If(Cond("inactive", "good"), (Buff("slump", 0, 1),))]),
        ("気まぐれスコアが10000未満の場合、1ターン",
         [If(Cond("res", "score", "<", 10000), (Buff("whim", 0, 1),))]),
        ("+1好印象が20以上の場合、スキルカード使用数追加+1E",
         [If(Cond("res", "impression", ">=", 20), (ExtraPlay(1),))]),
        ("好印象が60以上の場合、好印象2倍三",
         [If(Cond("res", "impression", ">=", 60), (MulRes("impression", 2),))]),
        ("やる気が21以下の場合、元気増加無効1ターン=",
         [If(Cond("res", "motivation", "<=", 21), (Buff("no_genki", 0, 1),))]),
    ]
    for raw, want in cases:
        assert parse_stage_text(raw) == want, raw
        _, _, status = compile_text(raw)
        assert status == "ok", raw

    # Valid text must not be broken by leading-glyph or trailing-noise rules
    assert normalise("非好調状態の場合、元気+5") == "非好調状態の場合、元気+5"
    assert normalise("3ターン目以降、元気+5") == "3ターン目以降、元気+5"
    assert normalise("体力消費3やる気が3以上の場合、使用可") == "体力消費3やる気が3以上の場合、使用可"
    assert normalise("除外にあるスキルカード(SSR)が1枚以上の場合、元気+5") == "除外にあるスキルカード(SSR)が1枚以上の場合、元気+5"


def test_agitato_hand_named_and_trouble_conds():
    from gk.exam.effects import Gain, ScorePct, parse_stage_text
    from gk.exam.rulelang import RULES_DIR, render_effect

    # 天性の才能 & 天性の才能+ parse with zero Unknowns
    base = parse_stage_text(["スキルカード使用後、手札の眠気が1枚以上の場合、", "好調の30%分パラメータ上昇"])
    assert base == [
        Trigger(
            "used",
            (ScorePct("good", 30),),
            cond=Cond("hand_named_ge", name="眠気", value=1),
        )
    ]
    assert render_effect(base[0]) == "whenever after card use, if hand has 1x 眠気: score 30% of good"

    plus = parse_stage_text(["スキルカード使用後、手札の眠気が1枚以上の場合、", "元気+1", "好調の50%分パラメータ上昇"])
    assert plus == [
        Trigger(
            "used",
            (Gain("genki", 1), ScorePct("good", 50)),
            cond=Cond("hand_named_ge", name="眠気", value=1),
        )
    ]
    assert render_effect(plus[0]) == "whenever after card use, if hand has 1x 眠気: [gain genki +1; score 50% of good]"

    # Sibling trouble-card-in-hand and <= / < hand_named_ge patterns
    assert parse_line("手札のトラブルカードが1枚以上の場合、元気+2") == [
        If(Cond("hand_trouble_ge", op=">=", value=1), (Gain("genki", 2),))
    ]
    assert parse_line("手札にあるトラブルカードが2枚以下の場合、元気+2") == [
        If(Cond("hand_trouble_ge", op="<=", value=2), (Gain("genki", 2),))
    ]
    assert parse_line("手札の眠気が2枚未満の場合、元気+1") == [
        If(Cond("hand_named_ge", name="眠気", op="<", value=2), (Gain("genki", 1),))
    ]

    # Compiled rules DB has both items ok with zero unknowns
    import json

    items = json.loads((RULES_DIR / "items.json").read_text())
    for name in ("天性の才能", "天性の才能+"):
        item = items[name]
        assert item["status"] == "ok", name
        assert not any(r.get("do") == "unknown" for r in item["rules"])


def test_sumika_items_and_legend_zone_rules():
    import json
    from gk.exam.effects import CardMod, Consume, parse_stage_text
    from gk.exam.rulelang import RULES_DIR

    # Sumika Campus mode!!: 翼 / 翼+ (固定体力消費2 must NOT be swallowed into Delayed)
    tsubasa = parse_stage_text([
        "リスタート使用後、元気が7以上の場合、",
        "好印象1.5倍",
        "次のターン、除外にあるまた、飛べるを手札に移動",
        "固定体力消費2",
        "（レッスン内2回）",
    ])
    assert tsubasa == [
        Trigger(
            "used",
            (
                MulRes("impression", 1.5),
                Delayed(1, (Zone("move_named", 1, src="removed", where="hand", name="また、飛べる"),)),
                Consume("stamina", 2),
            ),
            filter="name:リスタート",
            limit=2,
            cond=Cond("res", "genki", ">=", 7),
        )
    ]

    # Sumika ときめきエモーション: あたしたちの約束 / あたしたちの約束+
    yakusoku = parse_stage_text([
        "ターン終了時、このレッスン中の累計全力値が13以上の場合、",
        "いつもあなたの隣でのパラメータ上昇回数増加+1",
        "固定体力消費1",
        "次のターン、いつもあなたの隣でを手札に移動",
        "（レッスン内2回）",
    ])
    assert yakusoku == [
        Trigger(
            "turn_end",
            (
                CardMod("name:いつもあなたの隣で", "times", 1),
                Consume("stamina", 1),
                Delayed(1, (Zone("move_named", 1, where="hand", name="いつもあなたの隣で"),)),
            ),
            limit=2,
            cond=Cond("fullpower_total_ge", op=">=", value=13),
        )
    ]

    # Compiled rules DB: all Sumika P-items, newly compiled support P-items, and Legend cards are ok
    items = json.loads((RULES_DIR / "items.json").read_text())
    for name in (
        "翼", "翼+", "あたしたちの約束", "あたしたちの約束+",
        "月刊アニメトーク♪", "恋心のゆくえ", "届けたい想い", "届けたい想い+",
        "あの頃憧れたヒーロー", "あの頃憧れたヒーロー+",
        "私の「初」の楽譜", "私の「初」の楽譜+",
        "ユートピアへの誘い", "ユートピアへの誘い+",
        "地球とランデブー！", "地球とランデブー！+",
    ):
        assert items[name]["status"] == "ok", name
        assert not any(r.get("do") == "unknown" for r in items[name]["rules"]), name

    cards = json.loads((RULES_DIR / "cards.json").read_text())
    for name in ("好きを集める一番星", "笑顔を生み出す一番星", "証明し続ける一番星"):
        assert cards[name]["status"] == "ok", name
        assert not any(r.get("do") == "unknown" for r in cards[name]["rules"]), name


def test_ouja_no_fuukaku_sibling_delayed_no_active_fires_two_turns_after_skip():
    """Run #8 W16 T8 regression: 王者の風格's `次のターン、…2ターン後、アクティブスキルカード使用不可（1ターン）`
    must compile to two sibling `Delayed` effects (T+1 and T+2), never nested (which shifted `no_active` to T+3)."""
    import random
    from gk.exam import sim
    from gk.exam.effects import Buff, Draw, ExtraPlay, load_cards

    line = (
        "以降、ターンスキップ時、次のターン、パラメータ上昇量増加110%（1ターン）・"
        "スキルカード使用数追加+1・スキルカードを2枚引く"
        "2ターン後、アクティブスキルカード使用不可（1ターン）"
    )
    parsed = parse_line(line)
    assert parsed == [
        Trigger(
            "skip",
            (
                Delayed(1, (Buff("score_boost", 110, 1), ExtraPlay(), Draw(2))),
                Delayed(2, (Buff("no_active", 0, 1),)),
            ),
        )
    ]

    # Verify the compiled rules DB AND live simulator both apply no_active exactly 2 turns after SKIP.
    db = load_cards()
    deck = [
        db["王者の風格"],
        db["深呼吸+"],
        db["深呼吸+"],
        db["シュプレヒコール+"],
        db["意地+"],
        db["スポットライト+"],
        db["立ち位置チェック+"],
        db["準備運動+"],
    ]
    rng = random.Random(0)
    s = sim.new_state(deck, [1.0] * 8, 40, rng, max_stamina=45)
    # Play 王者の風格 on T1
    ouja = next(i for i, c in enumerate(s.cards) if c.name == "王者の風格")
    if ouja not in s.hand:
        s.deck.remove(ouja)
        s.hand[0] = ouja
    sim.step(s, ouja, rng)
    # Advance to T6 and SKIP
    while s.turn < 6:
        sim.end_turn(s, rng)
    assert s.turn == 6
    sim.step(s, sim.REST, rng)
    # T7: next-turn buff active (+110%, extra play), no_active NOT yet active
    assert s.turn == 7
    assert any(pct == 110 for pct, _ in s.pct.get("score_boost", ()))
    assert not s.tbuff.get("no_active")
    # Advance to T8: 2 turns after T6 SKIP -> no_active MUST be active (1 turn)
    sim.end_turn(s, rng)
    assert s.turn == 8
    assert s.tbuff.get("no_active") == 1

