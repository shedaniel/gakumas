"""Searching ahead is decision-neutral: an answer is used only for the very state and settings it searched,
and a guess built from a read that agrees with the mirror is that state."""
import asyncio
import threading

from gk.agent import road
from gk.agent.ahead import Ahead, search_key
from gk.exam import sim

from tests.agent.test_road_resume import config, fresh_mirror  # noqa: F401 (a fixture)


def loop_read(m: road.Mirror, hud: dict, total: int, turn_seen: int) -> None:
    """What play_battle does to the mirror on a read within a turn (the branch the guess follows)."""
    m.sync_status(None, hud["hp"], hud["genki"])
    m.s.score = hud["score"]
    m.s.turn = total - hud["turns_left"] + 1
    m.sync_hand([n for n, _ in hud["hand"]])
    m.s.turn_over, m.s.done = False, False
    m.s.plays_left = max(1, m.s.plays_left)


def read_of(m: road.Mirror, turns_left: int, **over) -> dict:
    s = m.s
    hud = {"hp": s.stamina, "genki": s.genki, "score": s.score, "turns_left": turns_left,
           "hand": [(s.cards[i].name, 100 + 80 * k) for k, i in enumerate(s.hand)]}
    return {**hud, **over}


def two_play_mirror(config):  # noqa: F811
    m = fresh_mirror(config, 1)
    m.sync_hand(["hit", "imp", "hit", "genki"])
    loop_read(m, read_of(m, 4), 4, 4)
    m.s.plays_left = 2  # a turn with a second play
    return m


def test_after_play_guess_is_the_state_the_next_agreeing_read_builds(config):  # noqa: F811
    m = two_play_mirror(config)
    pre = m.s.copy()
    sim.apply(m.s, m.s.hand[1], m.rng)  # imp; two hits stay, so sync_hand picks instances by name
    assert not m.s.turn_over
    guess = road.after_play_guess(pre, m.s, 4, 4)
    loop_read(m, read_of(m, 4), 4, 4)
    assert search_key(guess) == search_key(m.s)


def test_a_read_that_differs_from_the_mirror_misses(config):  # noqa: F811
    m = two_play_mirror(config)
    pre = m.s.copy()
    sim.apply(m.s, m.s.hand[1], m.rng)
    guess = road.after_play_guess(pre, m.s, 4, 4)
    loop_read(m, read_of(m, 4, score=m.s.score + 1), 4, 4)
    assert search_key(guess) != search_key(m.s)


def test_no_guess_once_the_turn_is_over_or_after_a_draw(config):  # noqa: F811
    m = two_play_mirror(config)
    pre = m.s.copy()
    m.s.plays_left = 1
    sim.apply(m.s, m.s.hand[0], m.rng)
    assert m.s.turn_over and road.after_play_guess(pre, m.s, 4, 4) is None
    m = two_play_mirror(config)
    pre = m.s.copy()
    sim.apply(m.s, m.s.hand[0], m.rng)
    m.s.hand.append(m.s.deck.pop())  # a card the play drew
    assert road.after_play_guess(pre, m.s, 4, 4) is None


def test_turn_change_guess_is_the_state_after_the_list_and_an_equal_second_read(config):  # noqa: F811
    m = two_play_mirror(config)
    m.s.plays_left = 1
    sim.apply(m.s, m.s.hand[0], m.rng)
    m.end_turn()
    hud = {"hp": m.s.stamina - 2, "genki": 3, "score": m.s.score + 40, "turns_left": 3,
           "hand": [("imp", 100), ("hit", 180), ("genki", 260)]}
    guess = road.turn_change_guess(m.s, hud, 4, statuses=True)
    st = {}  # the list shows nothing the mirror lacks
    m.s.plays_left = 1
    m.sync_status(st, hud["hp"], hud["genki"])
    loop_read(m, hud, 4, 3)
    assert search_key(guess) == search_key(m.s)


def test_search_key_counts_pile_order(config):  # noqa: F811
    s = two_play_mirror(config).s
    t = s.copy()
    assert search_key(s) == search_key(t)
    t.hand = t.hand[::-1]
    assert search_key(s) != search_key(t)
    t = s.copy()
    t.deck = t.deck[::-1]
    assert search_key(s) != search_key(t)


def test_ahead_answers_only_the_state_and_settings_it_searched(config):  # noqa: F811
    m = two_play_mirror(config)
    calls = []

    def run(s, budget, goal, objective):
        calls.append((budget, goal, objective))
        return {"stats": len(calls)}

    async def go():
        a = Ahead(run)
        assert a.start(m.s, (2.0, None, "mean"))
        hit = await a.take(m.s.copy(), (2.0, None, "mean"))
        a.start(m.s, (2.0, None, "mean"))
        other = m.s.copy()
        other.score += 1
        miss_state = await a.take(other, (2.0, None, "mean"))
        a.start(m.s, (2.0, None, "mean"))
        miss_params = await a.take(m.s, (1.0, None, "mean"))
        nothing = await a.take(m.s, (2.0, None, "mean"))
        return hit, miss_state, miss_params, nothing, a

    hit, miss_state, miss_params, nothing, a = asyncio.run(go())
    assert hit == {"stats": 1} and miss_state is None and miss_params is None and nothing is None
    assert (a.hits, a.misses) == (1, 2) and len(calls) == 3


def test_ahead_runs_one_search_and_take_waits_for_it_on_a_miss(config):  # noqa: F811
    m = two_play_mirror(config)
    gate, ended = threading.Event(), threading.Event()

    def run(s, *params):
        gate.wait(2)
        ended.set()
        return {}

    async def go():
        a = Ahead(run)
        assert a.start(m.s, (2.0, None, "mean"))
        assert not a.start(m.s, (2.0, None, "mean"))  # busy: the first keeps the helpers
        other = m.s.copy()
        other.turn += 1
        asyncio.get_running_loop().call_later(0.1, gate.set)
        got = await a.take(other, (2.0, None, "mean"))
        return got, ended.is_set()

    got, ended_first = asyncio.run(go())
    assert got is None and ended_first  # the loop's own search starts only after it


def test_the_guess_does_not_share_the_multipliers_the_loop_restages(config):  # noqa: F811
    s = two_play_mirror(config).s
    before = list(s.mults)
    seen = []

    async def go():
        a = Ahead(lambda g, *p: seen.append(g))
        a.start(s, ())
        s.mults[0] = 9.0  # restage, in place, while the search ahead runs
        await a.drop()

    asyncio.run(go())
    assert seen[0].mults == before != s.mults


def test_no_search_ahead_while_gk_actions_reads_locally():
    from types import SimpleNamespace

    from gk.agent.reader import Reader

    def run_with(reader):
        return SimpleNamespace(service=SimpleNamespace(reader=reader))

    remote = Reader("http://ocr")
    assert road.ocr_remote(run_with(remote))
    remote.remote_down_until = float("inf")  # a remote read failed: local for a while
    assert not road.ocr_remote(run_with(remote))
    assert not road.ocr_remote(run_with(Reader("")))  # no helper: always local
    assert not road.ocr_remote(SimpleNamespace(service=SimpleNamespace()))


def test_rollouts_sums_every_action():
    assert road.rollouts({1: (10.0, 40), 2: (9.0, 12, 0.5)}) == 52
