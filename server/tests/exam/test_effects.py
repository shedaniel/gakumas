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
