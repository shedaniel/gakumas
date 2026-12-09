"""Where a procedure's wall-clock goes: exclusive time per kind of wait, flushed as one log line per play.

Kinds are exclusive (a nested span pauses the one around it): `ocr` (an OCR call on regions or a popup page),
`scene` (waiting for perception's full-frame read), `sleep` (fixed sleeps), `still` (waits that end on a frame
difference), `think` (search), `tap` (the console ring delay of a logged tap), and `other` (everything else:
frame grabs, image work, the mirror, logging). Phases (`statuses`, `settle`, `landed`, `choice`) are inclusive
totals on top. `tools/agent/stage_time.py` turns the lines into a per-turn breakdown (docs/architecture.md,
Battle timing).
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from contextlib import contextmanager


class Clock:
    def __init__(self) -> None:
        self.kinds: dict[str, float] = defaultdict(float)
        self.counts: dict[str, int] = defaultdict(int)
        self.phases: dict[str, float] = defaultdict(float)
        self.cur = "other"
        self.mark = self.start = time.perf_counter()

    def _switch(self, kind: str) -> None:
        now = time.perf_counter()
        self.kinds[self.cur] += now - self.mark
        self.cur, self.mark = kind, now

    @contextmanager
    def span(self, kind: str):
        """Exclusive time of `kind` until the block ends (time in a nested span goes to that span's kind)."""
        prev = self.cur
        self._switch(kind)
        self.counts[kind] += 1
        try:
            yield
        finally:
            self._switch(prev)

    @contextmanager
    def phase(self, name: str):
        """Inclusive time of `name` (its own kinds still count as usual)."""
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.phases[name] += time.perf_counter() - t0

    def line(self) -> str:
        """`total 7.12 ocr 1.20/6 sleep 2.50/4 … | statuses 3.10`, then starts over."""
        self._switch(self.cur)
        total = time.perf_counter() - self.start
        parts = [f"total {total:.2f}"] + [
            f"{k} {v:.2f}" + (f"/{self.counts[k]}" if self.counts.get(k) else "")
            for k, v in sorted(self.kinds.items(), key=lambda kv: -kv[1]) if v >= 0.005]
        ph = [f"{k} {v:.2f}" for k, v in self.phases.items() if v >= 0.005]
        self.kinds.clear()
        self.counts.clear()
        self.phases.clear()
        self.start = self.mark = time.perf_counter()
        return " ".join(parts) + (" | " + " ".join(ph) if ph else "")


def clock(r) -> Clock:
    """The run's clock (made on first use)."""
    c = getattr(r, "clock", None)
    if c is None:
        c = Clock()
        try:
            r.clock = c
        except AttributeError:  # an object that takes no attributes: an unshared clock
            pass
    return c


async def nap(r, seconds: float) -> None:
    """asyncio.sleep, counted as `sleep` on the run's clock."""
    with clock(r).span("sleep"):
        await asyncio.sleep(seconds)
