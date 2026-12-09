"""Search ahead: start a battle's next search on the state the next read is expected to confirm.

A play's search used to start only after the next read had settled. Between a play and that read the game
animates for about 2 s, and the CPU sits idle. `Ahead` runs the search in that gap on a guess of the state,
and keeps its answer only when the state the loop then really builds is the same in everything the search
reads (`search_key`), with the same budget, target and objective. Otherwise the answer is dropped and the
loop searches as before. So a used answer is a search of the same state with the same settings, only
started earlier: a wrong guess costs a search, never a different decision (docs/architecture.md, Battle
timing).

    ahead.start(guess, (budget, goal, objective))   # no-op while one runs
    stats = await ahead.take(m.s, (budget, goal, objective))   # the answer, or None: search now
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from gk.exam.sim import State
from gk.exam.speculate import decision_key

log = logging.getLogger("gk.road")

_PILES = ("deck", "hand", "discard", "removed", "held")


def search_key(s: State) -> tuple:
    """decision_key (every State slot the search can read, cards by identity) plus each pile in its
    order, so two states with equal keys are the same input to the search, down to the pile order."""
    return decision_key(s) + tuple(tuple(getattr(s, k)) for k in _PILES)


class Ahead:
    """One search ahead at a time, in a thread like the loop's own (`run(state, budget, goal, objective)`).
    It holds the search helpers while it runs, so `take` always waits for it to end before the loop
    searches: the loop's search never runs beside it with fewer helpers."""

    def __init__(self, run: Callable):
        self.run = run
        self.task: asyncio.Task | None = None
        self.key: tuple | None = None
        self.params: tuple | None = None
        self.hits = self.misses = 0

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, guess: State | None, params: tuple) -> bool:
        """Search `guess` now (a copy of it), unless a search ahead is still running. Whether it started."""
        if guess is None or self.busy:
            return False
        self.drop_done()
        g = guess.copy()
        g.mults = list(g.mults)  # restage changes these lists in place, and copies share them
        g.turn_types = list(g.turn_types) if g.turn_types is not None else None
        self.key, self.params = search_key(g), params
        self.task = asyncio.create_task(asyncio.to_thread(self.run, g, *params))
        return True

    def drop_done(self) -> None:
        if self.task is not None and self.task.done():
            if not self.task.cancelled():
                self.task.exception()  # retrieved: an unused answer
            self.task = None

    async def take(self, s: State, params: tuple):
        """The answer for `s` when the search ahead was for this very state and settings (waiting for it to
        end), else None after the search ahead has ended (it holds the helpers)."""
        task, self.task = self.task, None
        if task is None:
            return None
        hit = self.key == search_key(s) and self.params == params
        await asyncio.wait([task])  # unlike `await task`, a cancel of the caller (Stop) still propagates
        if task.cancelled() or task.exception() is not None:
            return None
        if hit:
            self.hits += 1
            return task.result()
        self.misses += 1
        return None

    async def drop(self) -> None:
        """Let a running search ahead end and forget it (at the battle's end or on an error)."""
        task, self.task = self.task, None
        if task is not None:
            await asyncio.wait([task])
            if not task.cancelled():
                task.exception()
