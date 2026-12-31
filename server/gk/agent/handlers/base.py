"""Shared contract for planning one classified Produce screen."""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class HandlerContext:
    deals: int
    guard: Any  # ProduceGuard | None
    persist: bool  # True when the caller supplied the run state.


@runtime_checkable
class ScreenHandler(Protocol):
    screen: str

    def plan(self, view, info, state, result: dict, ctx: HandlerContext) -> dict: ...

    async def reread(self, r, view, state, why):
        return view

    def fallback(self, rung, view, info, state, why):
        return None


def empty_report(info):
    return dict(screen=info.kind, screen_info=info.to_dict(), parsed={}, recommendation=None, planned_tap=None)
