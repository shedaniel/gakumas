"""Fixed deals (gk.exam.deals) on made-up traces: the draw order read off hands, merged over tries, kept on the
mirror's pile under the search, and the equivalent-play exploration across retries."""
import json
import random

from gk.exam import deals, search, sim

DECK = ["A", "B", "C", "D", "E", "F", "G", "H"]


def row(turn, hand, play, **kw):
    return {"turn": turn, "hand": hand, "play": play, "hud": {}, **kw}


def test_pile_draws_follows_turns_and_draw_effects_and_stops_at_the_reshuffle():
    rows = [row(1, ["A", "B", "C"], "A"),
            row(1, ["B", "C", "D"], "B"),            # A's draw: D came on the right
            row(2, ["E", "F", "G"], "E"),
            row(3, ["H", "A", "B"], "H")]            # the pile (8) ran out after H: A, B are reshuffled
    assert deals.pile_draws(rows, DECK) == ["A", "B", "C", "D", "E", "F", "G", "H"]


def test_pile_draws_marks_a_short_read_and_skips_made_cards():
    rows = [row(1, ["A", "B"], "A"),                  # 3 drawn, 2 read
            row(1, ["B", "X"], "B"),                  # X: made by the play, not in the deck
            row(2, ["D", "E", "F"], "D")]
    assert deals.pile_draws(rows, DECK) == ["A", "B", None, "D", "E", "F"]


def test_pile_draws_keeps_a_trouble_card_a_turn_drew():
    rows = [row(1, ["A", "B", "C"], "A"), row(2, ["眠気", "D", "E"], "D"), row(3, ["F", "G", "眠気"], "F")]
    assert deals.pile_draws(rows, DECK) == ["A", "B", "C", "眠気", "D", "E", "F", "G", "眠気"]


def test_pile_draws_needs_turn_one_and_whole_reads():
    assert deals.pile_draws([row(2, ["A", "B", "C"], "A")], DECK) == []
    rows = [row(1, ["A", "B", "C"], "A"), row(2, ["D", "E"], "D", hand_partial=True)]
    assert deals.pile_draws(rows, DECK) == ["A", "B", "C"]


def test_merge_fills_a_card_one_try_missed():
    one = ["A", "B", "C", "D", None, "F"]        # missed E
    two = ["A", "B", "C", None, "E", "F"]        # missed D
    assert deals.merge([one, two], DECK) == ["A", "B", "C", "D", "E", "F"]
    assert deals.merge([["A", "B", "B"]], DECK) == ["A", "B"]   # capped at the deck's count


def test_deal_key_spells_a_set_one_way():
    assert deals.deal_key("M#0 + S#2 + S#1", DECK) == deals.deal_key("M#0 + S#1 + S#2", ["Z"])
    assert deals.deal_key(None, ["B", "A"]) == deals.deal_key(None, ["A", "B"])


def write_trace(d, name, rows, config, final=None):
    p = d / f"{name}.jsonl"
    lines = [json.dumps({**r, "t": i}) for i, r in enumerate(rows)]
    if final:
        lines.append(json.dumps({"kind": "final", **final}))
    p.write_text("\n".join(lines) + "\n")
    (d / f"{name}.config.json").write_text(json.dumps(config))
    return p


def test_record_files_tries_by_set_and_finds_them(tmp_path):
    cfg = {"idol": "I", "stage": 12, "deck": DECK}
    ms = {"key": "M#0 + S#1"}
    one = [row(1, ["A", "B", "C"], "A", memset=ms), row(2, ["D", "E", "F"], "D")]
    two = [row(1, ["A", "B", "C"], "B", memset=ms), row(2, ["D", "E", "F"], "E")]
    root = tmp_path / "deals"
    k1 = deals.record(root, "I", 12, write_trace(tmp_path, "I-12-1", one, cfg, {"score": 900, "rank": 4}))
    k2 = deals.record(root, "I", 12, write_trace(tmp_path, "I-12-2", two, cfg, {"score": 1200, "rank": 3}))
    assert k1 == k2 == "set:M#0 + S#1"
    rec = deals.load(root, "I", 12)
    d = rec["deals"][k1]
    assert d["order"] == ["A", "B", "C", "D", "E", "F"]
    assert [t["plays"] for t in d["tries"]] == [[[1, "A"], [2, "D"]], [[1, "B"], [2, "E"]]]
    assert [deals.outcome(t) for t in d["tries"]] == [900, 1200]
    assert deals.find(rec, "M#0 + S#1", []) is d
    deals.record(root, "I", 12, write_trace(tmp_path, "I-12-1", one, cfg, {"score": 950}))
    assert len(deals.load(root, "I", 12)["deals"][k1]["tries"]) == 2


def test_find_without_a_set_matches_a_near_deck_by_its_opening(tmp_path):
    rec = {"deals": {"deck:x": {"deck": DECK, "order": ["A", "B", "C", "D"], "tries": []}}}
    assert deals.find(rec, None, DECK[:-1], ["A", "B", "C"]) is rec["deals"]["deck:x"]
    assert deals.find(rec, None, DECK[:-1], ["B", "C", "D"]) is None


def mirror(names):
    from gk.agent import road
    from gk.exam.effects import load_cards
    return road.Mirror(names, [10.0] * 10, 30, load_cards())


NAMES = ["私がスター", "目線の基本", "ラブリーウインク", "盛り上げの基本", "止められない想い", "冒険心", "がむしゃら"]


def test_known_order_sits_on_top_of_the_mirror_pile_and_survives_the_search_shuffle():
    m = mirror(NAMES)
    order = [NAMES[i] for i in (3, 0, 6, 1, 5, 2)]
    m.known = deals.Known(order, len(NAMES))
    m.sync_hand(order[:3])
    s = m.s
    assert s.known == 3 and [s.cards[i].name for i in s.deck[::-1][:3]] == order[3:]
    for seed in range(5):
        c = s.copy()
        sim.shuffle_pile(c, random.Random(seed))
        assert [c.cards[i].name for i in c.deck[::-1][:3]] == order[3:]
    m.end_turn()
    m.sync_hand(order[3:5])
    assert s.known == 1 and s.cards[s.deck[-1]].name == order[5]


def test_known_order_turns_off_on_another_deal_or_a_reshuffle():
    m = mirror(NAMES)
    m.known = deals.Known(NAMES[:6], len(NAMES))
    m.sync_hand(NAMES[3:6])
    assert m.s.known == 0 and not m.known.on
    deck = NAMES + NAMES[:5]
    m = mirror(deck)
    m.known = deals.Known(deck, len(deck))
    m.sync_hand(deck[:3])
    assert m.s.known == 9
    m.s.deck, m.s.hand, m.s.discard = list(range(len(deck))), [], []
    m.sync_hand(deck[6:9])
    assert m.s.known == 0 and m.known.why == "the pile was reshuffled"


def stats(samples):
    st = search.Stats({a: (sum(v) / len(v), len(v)) for a, v in samples.items()}, samples=samples)
    return st


def test_equivalent_uses_the_search_own_test():
    rng = random.Random(1)
    base = [rng.gauss(1000, 100) for _ in range(40)]
    st = stats({0: base, 1: [x - 5 for x in base], 2: [x - 300 for x in base], 3: [rng.gauss(990, 100) for _ in range(20)]})
    eq = deals.equivalent(st, 0, search.RACE_Z)
    assert 0 in eq and 1 not in eq and 2 not in eq
    assert 3 in eq
    noisy = stats({0: base, 1: [x + (40 if i % 2 else -44) for i, x in enumerate(base)]})
    assert deals.equivalent(noisy, 0, search.RACE_Z) == [0, 1]


def test_explore_takes_an_untried_equivalent_play_on_a_known_deal():
    rng = random.Random(2)
    base = [rng.gauss(1000, 100) for _ in range(40)]
    st = stats({0: base, 1: [x + (40 if i % 2 else -44) for i, x in enumerate(base)], 2: [x - 300 for x in base]})
    names = {0: "A", 1: "B", 2: "C"}.get
    deal = {"tries": [{"plays": [[1, "A"], [2, "D"]], "score": 900}, {"plays": [[1, "C"]], "score": 950}]}
    assert deals.explore(st, 0, names, None, [], search.RACE_Z)[0] == 0
    a, why = deals.explore(st, 0, names, deal, [], search.RACE_Z)
    assert a == 1 and "not tried" in why
    deal["tries"].append({"plays": [[1, "B"]], "score": 1100})
    assert deals.explore(st, 0, names, deal, [], search.RACE_Z)[0] == 1
    assert deals.explore(st, 0, names, deal, [[1, "E"]], search.RACE_Z)[0] == 0


def test_reshuffles_reads_the_discard_order_and_the_draws_after():
    order = ["A", "B", "C", "D", "E", "F"]
    rows = [row(1, ["A", "B", "C"], "B"),            # B played (to the discard first), then A C at turn end
            row(2, ["D", "E", "F"], "F"),            # F is once: to 除外, not the discard
            row(3, ["C", "D", "A"], "C")]            # pile empty: B A C D E reshuffled
    assert deals.reshuffles(rows, order, once={"F"}) == [
        {"turn": 3, "src": ["B", "A", "C", "D", "E"], "got": ["C", "D", "A"]}]


def test_reshuffles_takes_a_card_back_from_the_discard_as_a_reshuffle():
    order = ["A", "B", "C", "D", "E", "F", "X"]       # X: in the order but not in the real pile (a misread)
    rows = [row(1, ["A", "B", "C"], "SKIP"), row(2, ["D", "E", "F"], "SKIP"), row(3, ["B", "A", "F"], "SKIP")]
    r = deals.reshuffles(rows, order)
    assert [(x["turn"], x["src"], x["got"]) for x in r] == [(3, list("ABCDEF"), ["B", "A", "F"])]


def test_predict_reshuffle_same_pile_then_same_size_permutation():
    tries = [{"reshuffles": [{"turn": 5, "src": ["A", "B", "C"], "got": ["C", "A", "B"]}]}]
    assert deals.predict_reshuffle(tries, 0, ["A", "B", "C"]) == ["C", "A", "B"]
    assert deals.predict_reshuffle(tries, 0, ["X", "B", "C"]) == ["C", "X", "B"]     # same positions
    assert deals.predict_reshuffle(tries, 0, ["X", "B", "C"], same_pile=True) is None
    assert deals.predict_reshuffle(tries, 0, ["A", "B"]) is None
    assert deals.predict_reshuffle(tries, 1, ["A", "B", "C"]) is None
    assert deals.permutation(["A", "A", "B"], ["A", "B", "A"]) == [0, 2, 1]
