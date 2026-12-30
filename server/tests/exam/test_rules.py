"""The rule language (gk.exam.rulelang), the compiled rule DB (rules/*.json) and the compiler."""
import json
import random

import pytest

from gk.exam import compiler, effects, rulelang, search, sim, stage
from gk.exam.effects import Buff, Cond, Delayed, Gain, If, Score, Trigger, parse_card, parse_stage_text
from gk.exam.rulelang import (
    card_from_rule, card_to_rule, from_rule, load_cards, render, render_card, to_rule,
)

DB = json.loads((rulelang.RULES_DIR / "cards.json").read_text())
OVERRIDES = json.loads((rulelang.RULES_DIR / "overrides.json").read_text())
ITEMS = json.loads((rulelang.RULES_DIR / "items.json").read_text())


def _zukan_entry(name: str, e: dict) -> dict:
    """The P図鑑 entry a DB entry was compiled from, rebuilt from its source text and metadata."""
    ent = compiler._entry_from_rule(name, e, e["source_text"])
    rk, v = _res_ja(e)
    if rk:
        ent["card"]["cost"] = {"kind": "resource", "value": v, "resource": rk}
    return ent


_RES_JA = {v: k for k, v in effects.RES.items()}


def _res_ja(e):
    res = (e.get("cost") or {}).get("resources") or {}
    if res and not e["cost"].get("stamina"):
        k, v = next(iter(res.items()))
        return _RES_JA[k], v
    return None, 0


# ── the language ──

def test_round_trip_examples():
    e = If(Cond("res", "focus", ">=", 3), (Score(2, times=3), Gain("focus", 4)))
    r = to_rule(e)
    assert r == {"do": "if", "cond": {"test": "res", "res": "focus", "value": 3},
                 "then": [{"do": "score", "value": 2, "times": 3}, {"do": "gain", "res": "focus", "amount": 4}]}
    assert from_rule(json.loads(json.dumps(r))) == e
    assert render([e]) == "if focus>=3: [score 2x3; gain focus +4]"
    assert render([Delayed(2, (Score(5),), True)]) == "in 2 turns at turn end: score 5"
    t = Trigger("turn_start", (Gain("impression", 2),), limit=1, cond=Cond("active", "good"))
    assert from_rule(to_rule(t)) == t
    assert render([t]) == "whenever turn start, if good>0 (max 1): gain impression +2"
    assert from_rule(to_rule(Buff("whim", 0, 1))) == Buff("whim", 0, 1)   # any kind, any new field


def test_bad_rules_are_errors():
    with pytest.raises(rulelang.RuleError):
        from_rule({"do": "nope"})
    with pytest.raises(rulelang.RuleError):
        from_rule({"do": "score", "valu": 3})


@pytest.mark.parametrize("name", sorted(DB))
def test_every_card_round_trips(name):
    c = card_from_rule(name, DB[name])
    again = card_from_rule(name, json.loads(json.dumps(card_to_rule(c))))
    assert again == c
    assert [to_rule(e) for e in c.effects] == DB[name]["rules"]
    assert render_card(c) == DB[name]["rule_text"]


def test_every_item_round_trips():
    for name, e in ITEMS.items():
        eff = rulelang.effects_of(e["rules"])
        assert rulelang.rules_of(eff) == e["rules"], name
        assert render(eff) == e["rule_text"], name


def test_db_matches_the_parser():
    """cards.json is what the parser makes of each card's source text today: recompile
    (tools/exam/compile_rules.py) after a parser change."""
    stale = []
    for name, e in DB.items():
        if e["status"] == "override":
            continue
        got = compiler.compile_card(_zukan_entry(name, e))
        if got["rules"] != e["rules"] or got.get("use_if") != e.get("use_if"):
            stale.append(name)
    assert not stale, f"rules/cards.json is stale for {len(stale)} cards (e.g. {stale[:5]}): run compile_rules.py"


def test_counts():
    st = [e["status"] for e in DB.values()]
    assert len(DB) >= 1000 and st.count("partial") <= 26
    assert st.count("override") == len([k for k in OVERRIDES if not k.startswith("_")])


# ── overrides ──

def test_overrides_are_applied():
    lib = load_cards()
    for name, ov in OVERRIDES.items():
        if name.startswith("_"):
            continue
        assert DB[name]["status"] == "override"
        if isinstance(ov, list) or "rules" in ov:
            assert [to_rule(e) for e in lib[name].effects] == (ov if isinstance(ov, list) else ov["rules"])
        if isinstance(ov, dict) and "cost" in ov:
            assert lib[name].cost == ov["cost"]["stamina"]
        assert lib[name].parsed
    # applied at load too: a fresh override in another rules dir wins without a recompile
    assert lib["ハッスル"].effects[0] == effects.Stance("strength")


def test_override_at_load(tmp_path):
    (tmp_path / "cards.json").write_text(json.dumps({"x": {"type": "active", "cost": {"stamina": 1},
                                                           "rules": [{"do": "score", "value": 1}]}}))
    (tmp_path / "overrides.json").write_text(json.dumps({"x": [{"do": "score", "value": 9, "times": 2}]}))
    c = load_cards(tmp_path)["x"]
    assert c.effects == (Score(9, times=2),) and rulelang.card_db(tmp_path)["x"]["status"] == "override"


# ── the engine runs the same from rules as from the old parse ──

def _play(lib, deck_names, seed, events=None, items=()):
    rng = random.Random(seed)
    s = sim.new_state([lib[n] for n in deck_names], [2.0, 3.0, 2.5, 4.0, 3.0, 5.0, 4.0, 6.0], 40, rng, lib=lib,
                      start=False)
    sim.add_stage(s, events or {}, list(items), ["vo", "da", "vi", "vo", "da", "vi", "vo", "da"])
    sim.begin(s, rng)
    trace = []
    while not s.done:
        a = search.greedy(s, rng, eps=0.2)
        trace.append((s.turn, a, s.score))
        sim.step(s, a, rng)
    return s.score, trace


def test_rules_play_like_the_parse():
    rules_lib = load_cards()
    parsed_lib = {n: parse_card(_zukan_entry(n, e)) for n, e in DB.items() if e["status"] != "override"}
    # overrides differ from the parse on purpose: both sides use the rule version of those
    parsed_lib.update({n: rules_lib[n] for n in DB if DB[n]["status"] == "override"})
    events_text = {2: "好印象が3以上の場合、好印象+5", 4: "以降、ターン開始時、集中+1"}
    items_text = ["試験・ステージ開始時、スコア上昇量減少20%（4ターン）3ターン後、やる気+2"]
    ev_rules = {t: rulelang.effects_of(compiler.compile_text(x)[0]) for t, x in events_text.items()}
    it_rules = [rulelang.effects_of(compiler.compile_text(x)[0]) for x in items_text]
    for plan in ("センス", "ロジック", "アノマリー"):
        pool = sorted(n for n, c in rules_lib.items() if c.plan in (plan, "フリー") and c.card_type != "trouble")
        for seed in range(4):
            deck = random.Random(seed).sample(pool, 12)
            a = _play(rules_lib, deck, seed, ev_rules, it_rules)
            b = _play(parsed_lib, deck, seed, {t: parse_stage_text(x) for t, x in events_text.items()},
                      [parse_stage_text(x) for x in items_text])
            assert a == b, (plan, seed, deck)


# ── stages ──

CONFIG = {
    "idol": "テスト", "stage": 1, "stamina": 30, "pass_rank": 3, "from_turn": 1,
    "turns": [{"type": "vi", "mult": 2.0}, {"type": "da", "mult": 3.0}, {"type": "vo", "mult": 4.0},
              {"type": "vi", "mult": 5.0}],
    "events": {"2": "好印象が3以上の場合、好印象+5", "3": "ふしぎな効果+3"},
    "items": ["ビジュアルターンなら、ターン開始時、固定元気+2"], "extra_draw": 0,
    "deck": ["リアクションの基本", "ハッスル", "存在感+", "ひと呼吸+", "表情の基本", "立ち位置チェック+"] * 2,
    "custom": {"表情の基本": ["パラメータ+9"]},
}


def test_compile_stage_and_play(monkeypatch):
    c = compiler.compile_stage(CONFIG)
    r = c["rules"]
    assert rulelang.is_compiled(c) and not rulelang.is_compiled({**c, "events": {"2": "集中+1"}})
    assert r["events"]["2"] == [to_rule(If(Cond("res", "impression", ">=", 3), (Gain("impression", 5),)))]
    assert r["event_text"]["2"] == "if impression>=3: gain impression +5"
    assert r["partial"] == ["イベント T3: ふしぎな効果+3"]
    assert r["custom"]["表情の基本"]["rules"] == [{"do": "score", "value": 9}]
    assert r["custom"]["表情の基本"]["type"] == DB["表情の基本"]["type"]
    c = json.loads(json.dumps(c, ensure_ascii=False))   # as saved to disk

    # the play path never parses: break every parser entry point, then load and play
    def boom(*a, **k):
        raise AssertionError("text parsed at runtime")
    for f in ("parse_card", "parse_stage_text", "parse_line", "normalise", "_seq", "_cond"):
        monkeypatch.setattr(effects, f, boom)
    monkeypatch.setattr(compiler, "parse_stage_text", boom)
    monkeypatch.setattr(compiler, "parse_card", boom)
    s = stage.Session(c, seed=1)
    big = [x for x in s.state.cards if x.name == "表情の基本"][0]
    assert big.effects == (Score(9),) and big.lines == ("パラメータ+9",)
    v = s.view()
    assert v["unparsed"] == ["イベント T3: ふしぎな効果+3"]
    assert v["events_ahead"][0]["rule_text"] == "if impression>=3: gain impression +5"
    assert all("rules" in h and "rule_text" in h for h in v["hand"])
    s.autoplay(0.02)
    assert s.state.done and s.state.score > 0
    assert any(x["name"] == "ハッスル" and x["rule_text"] and x["status"] == "ok" for x in stage.card_list())


def test_uncompiled_stage_is_refused():
    with pytest.raises(stage.ConfigError):
        stage.Session(CONFIG, seed=1)
    with pytest.raises(TypeError):
        sim.add_stage(sim.new_state([], [1.0], 30, random.Random(0), start=False), {1: "集中+1"})


def test_repeat_next_filter_rules():
    items = rulelang.item_db()
    for name in ("夢中にさせる輝き", "夢中にさせる輝き+"):
        assert items[name]["status"] == "ok"
        assert "[name:伝われ～～～っ！]" in items[name]["rule_text"]
    r_named = effects.RepeatNext(1, False, 1, None, filter="name:伝われ～～～っ！")
    assert from_rule(to_rule(r_named)) == r_named
    assert rulelang.render_effect(r_named) == "repeat next card [name:伝われ～～～っ！] +1"
    r_mental = effects.RepeatNext(1, False, 1, 1, filter="mental")
    assert from_rule(to_rule(r_mental)) == r_mental
    assert rulelang.render_effect(r_mental) == "repeat next card [mental] +1 (1 turns)"
