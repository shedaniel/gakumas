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
            row(2, ["D", "E", "F"], "F"),
            row(3, ["C", "D", "A"], "C")]
    assert deals.reshuffles(rows, order, once={"F"}) == [
        {"turn": 3, "src": ["B", "A", "C", "D", "E"], "got": ["C", "D", "A"]}]


def test_reshuffles_takes_a_card_back_from_the_discard_as_a_reshuffle():
    order = ["A", "B", "C", "D", "E", "F", "X"]
    rows = [row(1, ["A", "B", "C"], "SKIP"), row(2, ["D", "E", "F"], "SKIP"), row(3, ["B", "A", "F"], "SKIP")]
    r = deals.reshuffles(rows, order)
    assert [(x["turn"], x["src"], x["got"]) for x in r] == [(3, list("ABCDEF"), ["B", "A", "F"])]


def test_predict_reshuffle_same_pile_then_same_size_permutation():
    tries = [{"reshuffles": [{"turn": 5, "src": ["A", "B", "C"], "got": ["C", "A", "B"]}]}]
    assert deals.predict_reshuffle(tries, 0, ["A", "B", "C"]) == ["C", "A", "B"]
    assert deals.predict_reshuffle(tries, 0, ["X", "B", "C"]) == ["C", "X", "B"]
    assert deals.predict_reshuffle(tries, 0, ["X", "B", "C"], same_pile=True) is None
    assert deals.predict_reshuffle(tries, 0, ["A", "B"]) is None
    assert deals.predict_reshuffle(tries, 1, ["A", "B", "C"]) is None
    assert deals.permutation(["A", "A", "B"], ["A", "B", "A"]) == [0, 2, 1]


def test_backward_fy_intervals_and_intersection_match_stage12_live_data():
    # Live 氷渡香名江-12 E0 (n=12), E0-swapped-tail, E1a (n=12), E3a (n=11), E3b (n=11)
    src12 = [f"C{i}" for i in range(12)]
    p12 = [9, 6, 2, 5, 7, 1, 10, 11, 8, 3, 0, 4]
    p11 = [5, 8, 6, 3, 1, 9, 10, 7, 2, 0, 4]
    got12 = [src12[i] for i in p12]
    got12_swap = got12[:-2] + [got12[-1], got12[-2]]
    src11_a = [c for c in src12 if c != "C4"]
    got11_a = [src11_a[i] for i in p11]
    src11_b = [c for c in src12 if c != "C5"]
    got11_b = [src11_b[i] for i in p11]

    iv12 = deals.backward_fy_intervals(src12, got12)
    iv11 = deals.backward_fy_intervals(src11_a, got11_a)
    assert iv12 is not None and len(iv12) == 11
    assert iv11 is not None and len(iv11) == 10
    merged = deals.intersect_intervals(iv12, iv11)
    assert merged is not None and len(merged) == 11
    # 1-card-short draw completes uniquely
    assert deals.backward_fy_intervals(src12, got12[:-1]) == iv12

    # infer_reshuffle_u handles swapped last-2 hand order (7287) and intersects cleanly
    tries = [
        {"reshuffles": [{"turn": 5, "src": src12, "got": got12}]},
        {"reshuffles": [{"turn": 5, "src": src12, "got": got12_swap}]},
        {"reshuffles": [{"turn": 5, "src": src11_a, "got": got11_a}]},
    ]
    ru = deals.infer_reshuffle_u(tries)
    assert len(ru) == 11
    assert deals.reshuffle_pin_stats(ru, 12, pos=0) == (11, 11)
    assert deals.reshuffle_pin_stats(ru, 11, pos=0) == (10, 10)
    # Reordered E1 and swapped E3b are predicted 100% deterministically across all RNG seeds
    src12_reord = src12[:6] + [src12[8], src12[6], src12[7]] + src12[9:]
    for seed in range(10):
        rng = random.Random(seed)
        assert deals.sample_reshuffle_u(ru, src12_reord, 0, rng) == [src12_reord[i] for i in p12]
        assert deals.sample_reshuffle_u(ru, src11_b, 0, rng) == got11_b


def test_infer_reshuffle_u_continuous_stream_across_r1_and_r2_rejects_shifted_r2():
    # True continuous uniform stream across R1 and R2
    u = [0.38, 0.04, 0.31, 0.92, 0.59, 0.08, 0.25, 0.85, 0.41, 0.72, 0.22,
         0.81, 0.14, 0.63, 0.48, 0.91, 0.05, 0.36, 0.77, 0.18, 0.55]
    # Try A: R1 n=12 (11 calls u[0..10]), R2 n=9 (8 calls u[11..18])
    r1_a_src = [f"A{i}" for i in range(12)]
    r1_a_got = deals.backward_fy_shuffle(r1_a_src, u[0:11])
    r2_a_src = [f"B{i}" for i in range(9)]
    r2_a_got = deals.backward_fy_shuffle(r2_a_src, u[11:19])
    # Try B: R1 n=13 (12 calls u[0..11]), R2 n=8 (7 calls u[12..18])
    r1_b_src = [f"A{i}" for i in range(13)]
    r1_b_got = deals.backward_fy_shuffle(r1_b_src, u[0:12])
    r2_b_src = [f"B{i}" for i in range(8)]
    r2_b_got = deals.backward_fy_shuffle(r2_b_src, u[12:19])
    # Try C: same R1 n=12, but shifted R2 (e.g. random-effect card consumed extra RNG)
    r2_c_src = [f"B{i}" for i in range(9)]
    r2_c_got = deals.backward_fy_shuffle(r2_c_src, [0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95])

    ru = deals.infer_reshuffle_u([
        {"reshuffles": [{"turn": 5, "src": r1_a_src, "got": r1_a_got}, {"turn": 10, "src": r2_a_src, "got": r2_a_got}]},
        {"reshuffles": [{"turn": 5, "src": r1_b_src, "got": r1_b_got}, {"turn": 10, "src": r2_b_src, "got": r2_b_got}]},
        {"reshuffles": [{"turn": 5, "src": r1_a_src, "got": r1_a_got}, {"turn": 10, "src": r2_c_src, "got": r2_c_got}]},
    ])
    assert len(ru) == 19
    for uk, (lo, hi) in zip(u[:19], ru):
        assert lo <= uk < hi
    # Predicting Try B's R2 at pos=12 from Try A alone pins all 7 steps!
    ru_a = deals.infer_reshuffle_u([
        {"reshuffles": [{"turn": 5, "src": r1_a_src, "got": r1_a_got}, {"turn": 10, "src": r2_a_src, "got": r2_a_got}]},
    ])
    assert deals.reshuffle_pin_stats(ru_a, 8, pos=12) == (7, 7)
    assert deals.sample_reshuffle_u(ru_a, r2_b_src, pos=12, rng=random.Random(7)) == r2_b_got


def test_sim_reshuffle_u_deterministic_pinned_and_bounded_straddling_and_speculate_key():
    from gk.exam import speculate
    from gk.exam.effects import load_cards

    lib = load_cards()
    deck_names = NAMES[:6]  # 6 distinct cards: 2 turns of 3 draws before R1
    u = [0.21, 0.77, 0.09, 0.61, 0.34, 0.88, 0.15, 0.49, 0.92, 0.11]
    ru_pinned = [[x - 0.001, x + 0.001] for x in u]
    deal = {"order": deck_names, "reshuffle_u": ru_pinned}

    # Play REST every turn across R1 and R2; every RNG seed must draw the exact backward-FY sequence
    seen_histories = set()
    for seed in range(6):
        s = sim.new_state([lib[n] for n in deck_names], [1.0] * 8, 30, random.Random(0), lib=lib, start=False)
        s.deck = list(reversed(range(len(deck_names))))  # top = 0, 1, 2, 3, 4, 5
        assert deals.apply(s, deal) == len(ru_pinned)
        sim.begin(s, random.Random(seed))
        hands = []
        for _ in range(6):
            hands.append(tuple(s.hand))
            sim.step(s, sim.REST, random.Random(seed + 100))
        seen_histories.add((tuple(hands), s.reshuffle_pos))
    assert len(seen_histories) == 1
    hands0, final_pos = next(iter(seen_histories))
    assert hands0[0] == (0, 1, 2) and hands0[1] == (3, 4, 5)
    exp_r1 = deals.backward_fy_shuffle([0, 1, 2, 3, 4, 5], u[0:5])
    assert list(hands0[2]) + list(hands0[3]) == exp_r1
    exp_r2 = deals.backward_fy_shuffle(exp_r1, u[5:10])
    assert list(hands0[4]) + list(hands0[5]) == exp_r2
    assert final_pos == 15  # T6->T7 also triggers R3 past len(reshuffle_u)

    # Straddling interval: [0.4, 0.6) for m=4 overlaps ONLY j=1 ([0.25,0.5)) and j=2 ([0.5,0.75))
    s_base = sim.new_state([lib[n] for n in deck_names[:4]], [1.0] * 4, 30, random.Random(0), lib=lib, start=False)
    s_base.deck = []
    s_base.discard = [0, 1, 2, 3]
    s_base.reshuffle_u = ((0.4, 0.6), (0.01, 0.05), (0.01, 0.05))
    s_base.reshuffle_pos = 0
    last_cards = set()
    for seed in range(80):
        c = s_base.copy()
        sim._draw(c, random.Random(seed), 4)
        last_cards.add(c.hand[3])  # arr[3] was placed at step 0 (m=4)
    assert last_cards == {1, 2}

    # speculate.decision_key distinguishes discard order when reshuffle_u is active
    s1 = s_base.copy()
    s2 = s_base.copy()
    s2.discard = [1, 0, 2, 3]
    assert speculate.decision_key(s1) != speculate.decision_key(s2)


def test_known_extends_across_pinned_reshuffle_and_turns_off_on_mismatch():
    deck = NAMES[:6]  # 6 distinct cards
    u = [0.21, 0.77, 0.09, 0.61, 0.34]
    ru = [[x - 0.001, x + 0.001] for x in u]
    exp_r1 = deals.backward_fy_shuffle(deck, u)

    m = mirror(deck)
    m.known = deals.Known(deck, len(deck), reshuffle_u=ru)
    m.sync_hand(deck[:3])
    assert m.s.known == 3 and m.s.reshuffle_u
    m.end_turn()
    m.sync_hand(deck[3:6])
    assert m.s.known == 0
    # Turn 2 -> 3 triggers a 100%-pinned R1 reshuffle inside Mirror.end_turn()
    m.end_turn()
    assert m.s.reshuffle_pos == 5
    m.sync_hand(exp_r1[:3])
    assert m.known.on and m.s.known == 3
    assert [m.s.cards[i].name for i in reversed(m.s.deck)] == exp_r1[3:]

    # Mismatched post-reshuffle hand cleanly turns off Known and clears reshuffle_u
    m2 = mirror(deck)
    m2.known = deals.Known(deck, len(deck), reshuffle_u=ru)
    m2.sync_hand(deck[:3])
    m2.end_turn()
    m2.sync_hand(deck[3:6])
    m2.end_turn()
    m2.sync_hand(exp_r1[3:])  # wrong cards for T3!
    assert not m2.known.on and m2.known.why == "reshuffle prediction mismatched"
    assert m2.s.known == 0 and m2.s.reshuffle_u == ()
