"""Speculative search for the emulator: rank the next decision before the player gets there.

After a recommendation, the decision that follows the best play (and the runner-up) is often already
known: a play that leaves the turn open and draws nothing, or a turn end whose draw takes the whole draw
pile. `next_decision` finds those by playing the action on copies under several rngs and comparing the
`decision_key` of what follows; one background thread (`SPECULATOR`) then searches that state in short
chunks, and the session serves the result from its cache the moment the real state's key matches.

    key = decision_key(state)                     # canonical, hashable; equal keys rank the same
    nxt = next_decision(state, action)            # the next decision's state, or None if it depends on luck
    with SPECULATOR.user_search(): ...            # a player-requested search: speculation pauses for it

The cache is keyed by the real state's `decision_key`, so a wrong guess is only a miss, never a wrong answer.
"""
from __future__ import annotations

import random
import threading
import time
from contextlib import contextmanager

from .search import evaluate, evaluate_spread, pool
from .sim import State, apply, end_turn, legal_actions, shuffle_pile

_UNORDERED = frozenset(("deck", "hand", "discard", "removed", "held"))
_SKIP = frozenset(("lib", "skipped", "forced", "chosen"))
SEEDS = 6          # rngs the determinism test tries
CHUNK = 0.2        # seconds per speculative search slice: the longest a player's search waits for one
MAX_CACHE = 16     # specs kept per session


def _canon(v):
    if isinstance(v, (list, tuple)):
        return tuple(_canon(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted(((k, _canon(x)) for k, x in v.items()), key=lambda kv: repr(kv[0])))
    if isinstance(v, (set, frozenset)):
        return tuple(sorted(v))
    try:
        hash(v)
    except TypeError:   # a Card: shared library objects within a battle, so identity is content
        return ("@", id(v))
    return v


def decision_key(s: State) -> tuple:
    """Everything a search depends on, hashable: every State slot but `lib`, `skipped` and the choice log
    (`forced`, `chosen`), the piles as
    sorted instance ids (the same card instances, any order), plus the draw pile's known top (`known`) in order
    and discard order when `reshuffle_u` is active. Card instances keep their ids, so a ranking
    (actions are instance ids) cached under a key is valid for any state with that key."""
    extra = ()
    if s.known:
        extra += (tuple(s.deck[-s.known:]),)
    if s.reshuffle_u and s.reshuffle_pos < len(s.reshuffle_u):
        extra += (tuple(s.discard),)
    return tuple(tuple(sorted(getattr(s, k))) if k in _UNORDERED else _canon(getattr(s, k))
                 for k in State.__slots__ if k not in _SKIP) + extra


def next_decision(s: State, action: int, seeds: int = SEEDS) -> State | None:
    """The state at the next decision after `action` (its turn end and the next turn's start included, as
    Session.play does), if `seeds` different rngs, each also shuffling the draw pile (its order is unknown,
    as in the solver; the emulator's stored order is not peeked at), all reach the same `decision_key`; None when any differ
    (a draw from a pile larger than the draw, a random card generated or moved into the hand, a random
    status) or the battle ends. A random effect whose outcome the key ignores (where a card is inserted
    into the draw pile when nothing is drawn before the decision) passes, as the search ignores it too."""
    key = out = None
    for i in range(seeds):
        c = s.copy()
        r = random.Random(0x5eed + 7919 * i)
        shuffle_pile(c, r)
        apply(c, action, r)
        if c.turn_over and not c.done:
            end_turn(c, r)
        if c.done:
            return None
        k = decision_key(c)
        if key is None:
            key, out = k, c
        elif k != key:
            return None
    return out


class Spec:
    """One state's speculative (or player-requested) search: the pooled stats of its slices so far."""

    def __init__(self, owner: object, key: tuple, state: State, target: float):
        self.owner, self.key, self.state = owner, key, state
        self.target = target          # seconds of search wanted in all
        self.searched = 0.0           # seconds searched so far
        self.parts: list = []         # evaluate() stats per slice
        self.rows: dict | None = None # evaluate_spread rows (a forced move) instead of parts
        self.at = 0.0                 # time.time() of the last slice
        self.cancelled = False
        self.done = threading.Event() # set whenever searched reaches target

    def stats(self):
        return self.rows if self.rows is not None else pool(self.parts)

    @property
    def ready(self) -> bool:
        return self.rows is not None or bool(self.parts)


class Speculator:
    """One background thread for all sessions: runs queued Specs a CHUNK at a time, never while a
    player's search runs (`user_search`), and a player's search waits at most for the slice in flight."""

    def __init__(self):
        self.cv = threading.Condition()
        self.queue: list[Spec] = []
        self.busy = 0
        self.slicing = False
        self.thread: threading.Thread | None = None

    @contextmanager
    def user_search(self):
        with self.cv:
            self.busy += 1
            while self.slicing:
                self.cv.wait()
        try:
            yield
        finally:
            with self.cv:
                self.busy -= 1
                self.cv.notify_all()

    def submit(self, spec: Spec, first: bool = False) -> None:
        with self.cv:
            spec.cancelled = False
            spec.done.clear()
            if spec in self.queue:
                self.queue.remove(spec)
            self.queue.insert(0, spec) if first else self.queue.append(spec)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="exam-speculate", daemon=True)
                self.thread.start()
            self.cv.notify_all()

    def queued(self, spec: Spec) -> bool:
        with self.cv:
            return spec in self.queue

    def retarget(self, owner: object, keep: tuple | None) -> None:
        """Stop `owner`'s queued specs except the one for `keep` (the state the player is now at). What they
        searched so far stays: a spec that reached a budget still serves it, one that did not is a miss."""
        with self.cv:
            for sp in [x for x in self.queue if x.owner is owner and x.key != keep]:
                self.queue.remove(sp)
                sp.target = sp.searched
                sp.done.set()

    def _run(self) -> None:
        while True:
            with self.cv:
                while not self.queue or self.busy:
                    if not self.cv.wait(timeout=60) and not self.queue:
                        self.thread = None
                        return
                sp = self.queue[0]
                self.slicing = True
            try:
                self._slice(sp)
            except Exception:   # noqa: BLE001 (a failed speculation is only a cache miss)
                sp.cancelled = True
            finally:
                with self.cv:
                    self.slicing = False
                    if sp.cancelled or sp.searched >= sp.target - 1e-6:
                        if sp in self.queue:
                            self.queue.remove(sp)
                        sp.done.set()
                    self.cv.notify_all()

    @staticmethod
    def _slice(sp: Spec) -> None:
        if len(legal_actions(sp.state)) <= 1:
            sp.rows = evaluate_spread(sp.state.copy(), min(sp.target, 0.3), random.Random())
            sp.searched = sp.target
        else:
            t = min(CHUNK, max(0.05, sp.target - sp.searched))
            sp.parts.append(evaluate(sp.state.copy(), t, random.Random()))
            sp.searched += t
        sp.at = time.time()


SPECULATOR = Speculator()
