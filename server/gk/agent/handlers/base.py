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
