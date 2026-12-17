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
import threading
import time
from collections import defaultdict
from contextlib import contextmanager


class Clock:
    def __init__(self) -> None:
        self.kinds: dict[str, float] = defaultdict(float)
        self.counts: dict[str, int] = defaultdict(int)
        self.phases: dict[str, float] = defaultdict(float)
        self._stack: list[tuple[int, str]] = []
        self._next_id = 0
        self._lock = threading.Lock()
        self.cur = "other"
        self.mark = self.start = time.perf_counter()

    def _flush_locked(self, now: float) -> None:
        self.kinds[self.cur] += now - self.mark
        self.mark = now

    def _switch(self, kind: str) -> None:
        with self._lock:
            self._flush_locked(time.perf_counter())
            self.cur = kind

    @contextmanager
    def span(self, kind: str):
        """Exclusive time of `kind` until the block ends (time in a nested span goes to that span's kind).

        Active spans are tracked by unique token on an ordered stack so concurrent `asyncio.gather` or
        background tasks exiting out of order never corrupt `self.cur` or leave it stuck on an ended span.
        """
        with self._lock:
            now = time.perf_counter()
            self._flush_locked(now)
            tok = self._next_id
            self._next_id += 1
            self._stack.append((tok, kind))
            self.cur = kind
            self.counts[kind] += 1
        try:
            yield
        finally:
            with self._lock:
                now = time.perf_counter()
                self._flush_locked(now)
                for i in range(len(self._stack) - 1, -1, -1):
                    if self._stack[i][0] == tok:
                        self._stack.pop(i)
                        break
                self.cur = self._stack[-1][1] if self._stack else "other"

    @contextmanager
    def phase(self, name: str):
        """Inclusive time of `name` (its own kinds still count as usual)."""
        t0 = time.perf_counter()
        try:
            yield
        finally:
            dt = time.perf_counter() - t0
            with self._lock:
                self.phases[name] += dt

    def line(self) -> str:
        """`total 7.12 ocr 1.20/6 sleep 2.50/4 … | statuses 3.10`, then starts over."""
        with self._lock:
            now = time.perf_counter()
            self._flush_locked(now)
            total = now - self.start
            parts = [f"total {total:.2f}"] + [
                f"{k} {v:.2f}" + (f"/{self.counts[k]}" if self.counts.get(k) else "")
                for k, v in sorted(self.kinds.items(), key=lambda kv: -kv[1]) if v >= 0.005]
            ph = [f"{k} {v:.2f}" for k, v in self.phases.items() if v >= 0.005]
            self.kinds.clear()
            self.counts.clear()
            self.phases.clear()
            self.start = self.mark = now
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
