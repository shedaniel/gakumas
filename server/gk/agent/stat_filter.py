"""Bounded-step + multi-read stat OCR filter for produce runs.

Prevents two live OCR failure modes without adding lag to real stat gains:
1. Single-frame downward OCR dips (e.g. Vi 428 -> 128 -> 542, or post-resume
   W5 Vi 540 -> 10 -> 1 -> 10): ignored immediately and only self-corrected
   downward once >= 3 consecutive independent frames agree within bounded
   tolerance (<= +/-15 and <= 10% of the smaller reading).
2. Upward OCR spikes: gains of 451–950 need two agreeing reads. Repeated
   reads of the same badge can reproduce a spurious thousands digit, so a
   larger single-step jump stays suspect until corrected or independently
   verified (e.g. a reward banner and matching total). Initial seeds and
   plausible gains through 450 commit immediately.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

AXES = ("vo", "da", "vi")
MAX_PLAUSIBLE_STEP = 450
MAX_SINGLE_STEP_JUMP = 950
UP_CONFIRM_READS = 2
EXTREME_UP_CONFIRM_READS = 5
DOWN_CONFIRM_READS = 3
AGREE_TOLERANCE = 15
DEFAULT_MAX_STAT = 3000
PLACEHOLDER_STAT = 100


@dataclass
class _AxisState:
    confirmed: int | None = None
    pending_dir: str | None = None  # "up" | "down" | None
    pending_value: int | None = None
    pending_count: int = 0

    def clear_pending(self) -> None:
        self.pending_dir = None
        self.pending_value = None
        self.pending_count = 0


class StatFilter:
    """Per-axis bounded-step + multi-read stat filter for Vo / Da / Vi."""

    def __init__(
        self,
        initial: Mapping[str, int] | None = None,
        *,
        max_step: int = MAX_PLAUSIBLE_STEP,
        max_jump: int = MAX_SINGLE_STEP_JUMP,
        up_reads: int = UP_CONFIRM_READS,
        extreme_up_reads: int = EXTREME_UP_CONFIRM_READS,
        down_reads: int = DOWN_CONFIRM_READS,
        agree_tol: int = AGREE_TOLERANCE,
        max_stat: int = DEFAULT_MAX_STAT,
    ) -> None:
        self.max_step = int(max_step)
        self.max_jump = max(self.max_step, int(max_jump))
        self.up_reads = max(2, int(up_reads))
        self.extreme_up_reads = max(self.up_reads, int(extreme_up_reads))
        self.down_reads = max(2, int(down_reads))
        self.agree_tol = max(0, int(agree_tol))
        self.max_stat = int(max_stat)
        self._axes: dict[str, _AxisState] = {k: _AxisState() for k in AXES}
        if isinstance(initial, Mapping):
            for k in AXES:
                val = initial.get(k)
                if type(val) is int and 0 < val <= self.max_stat:
                    self._axes[k].confirmed = val

    def _state(self, axis: str) -> _AxisState:
        st = self._axes.get(axis)
        if st is None:
            st = _AxisState()
            self._axes[axis] = st
        return st

    def seeded(self, axis: str) -> bool:
        return self._state(axis).confirmed is not None

    def confirmed(self, axis: str) -> int | None:
        return self._state(axis).confirmed

    def exceeds_jump_limit(self, axis: str, value: int) -> bool:
        cur = self.confirmed(axis)
        return cur is not None and value - cur > self.max_jump

    def pending(self, axis: str) -> dict[str, int | str] | None:
        st = self._state(axis)
        if st.pending_dir is None or st.pending_value is None:
            return None
        return {
            "dir": st.pending_dir,
            "value": st.pending_value,
            "count": st.pending_count,
        }

    def reset(self) -> None:
        self._axes = {k: _AxisState() for k in AXES}

    def seed(self, axis: str, value: int, *, max_stat: int | None = None) -> None:
        cap = self.max_stat if max_stat is None else int(max_stat)
        if type(value) is not int or not (0 < value <= cap):
            return
        st = self._state(axis)
        st.confirmed = value
        st.clear_pending()

    def seed_all(
        self,
        stats: Mapping[str, int] | None,
        *,
        max_stat: int | None = None,
        ignore_placeholder: bool = False,
    ) -> dict[str, int]:
        """Reset and seed axes from committed stats, skipping invalid/zero values."""
        self.reset()
        if not isinstance(stats, Mapping):
            return {}
        if ignore_placeholder and all(
            type(stats.get(k)) is int and stats.get(k) == PLACEHOLDER_STAT for k in AXES
        ):
            return {}
        cap = self.max_stat if max_stat is None else int(max_stat)
        seeded: dict[str, int] = {}
        for k in AXES:
            val = stats.get(k)
            if type(val) is int and 0 < val <= cap:
                self.seed(k, val, max_stat=cap)
                seeded[k] = val
        return seeded

    def _agrees(self, a: int, b: int) -> bool:
        tol = min(self.agree_tol, min(a, b) // 10)
        return abs(a - b) <= tol

    def update(
        self,
        axis: str,
        raw_value: int,
        *,
        max_stat: int | None = None,
        current: int | None = None,
        previous_week: int | None = None,
        max_step: int | None = None,
    ) -> tuple[int | None, str]:
        """Process one raw OCR reading for `axis`.

        Returns `(effective_value, status)` where `status` is one of:
        `"invalid"`, `"seed"`, `"unchanged"`, `"accepted"`, `"pending_jump"`,
        `"confirmed_jump"`, `"pending_drop"`, `"confirmed_drop"`.
        """
        cap = self.max_stat if max_stat is None else int(max_stat)
        step_limit = self.max_step if max_step is None else max(self.max_step, int(max_step))
        st = self._state(axis)
        if current is not None and type(current) is int and 0 < current <= cap:
            if st.confirmed is None or st.confirmed != current:
                st.confirmed = current
                st.clear_pending()

        if type(raw_value) is not int or not (0 < raw_value <= cap):
            return st.confirmed, "invalid"

        if st.confirmed is None:
            st.confirmed = raw_value
            st.clear_pending()
            return raw_value, "seed"

        cur = st.confirmed
        if raw_value == cur:
            st.clear_pending()
            return cur, "unchanged"

        delta = raw_value - cur
        if 0 < delta <= step_limit:
            st.confirmed = raw_value
            st.clear_pending()
            return raw_value, "accepted"

        if delta > step_limit:
            extreme = self.exceeds_jump_limit(axis, raw_value)
            needed = self.extreme_up_reads if extreme else self.up_reads
            # A saved downward misread can make a genuine recovery look like
            # a jump. Require the last week's total to corroborate that drop.
            can_confirm = not extreme or (
                type(previous_week) is int
                and self.exceeds_jump_limit(axis, previous_week)
                and 0 <= raw_value - previous_week <= self.max_step
            )
            if (
                st.pending_dir == "up"
                and st.pending_value is not None
                and self.exceeds_jump_limit(axis, st.pending_value) == extreme
                and self._agrees(raw_value, st.pending_value)
            ):
                st.pending_count += 1
                st.pending_value = raw_value
            else:
                st.pending_dir = "up"
                st.pending_value = raw_value
                st.pending_count = 1
            if can_confirm and st.pending_count >= needed:
                st.confirmed = raw_value
                st.clear_pending()
                return raw_value, "confirmed_jump"
            return cur, "pending_jump"

        # raw_value < cur: downward drop
        if (
            st.pending_dir == "down"
            and st.pending_value is not None
            and self._agrees(raw_value, st.pending_value)
        ):
            st.pending_count += 1
            st.pending_value = raw_value
        else:
            st.pending_dir = "down"
            st.pending_value = raw_value
            st.pending_count = 1
        if st.pending_count >= self.down_reads:
            st.confirmed = raw_value
            st.clear_pending()
            return raw_value, "confirmed_drop"
        return cur, "pending_drop"

    def update_all(
        self,
        stats: Mapping[str, int],
        *,
        max_stat: int | None = None,
        max_step: int | None = None,
    ) -> tuple[dict[str, int], list[str]]:
        """Update vo/da/vi together; return `(filtered_stats, assumption_notes)`."""
        out: dict[str, int] = {}
        notes: list[str] = []
        for k in AXES:
            raw = stats.get(k)
            val, status = self.update(k, raw, max_stat=max_stat, max_step=max_step)
            if val is not None:
                out[k] = val
            if status == "pending_drop":
                notes.append("filtered_drop_" + k)
            elif status == "pending_jump":
                notes.append("filtered_jump_" + k)
        return out, notes
