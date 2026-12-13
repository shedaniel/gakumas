"""Whether a アイドルへの道 try can still reach its target (docs/architecture.md, Early retire).

The estimate is the simulator's own final-score samples: the memory-set ranker's (race and greedy games of the
set) before a try, the live search's rollouts during one. The engine under-predicts real finals: over the
traces with a read final, the real final was up to 1.60× the search's p90 for the best play (氷渡香名江 stage
25, 2026-12-10: 619,709 against p90 388k at T14 of 18), and the ranker's mean up to 1.7× under (362k → 619k).
So a sample counts as reaching the target when `FIDELITY` times it does:

    P(reach) = share of samples x with x × FIDELITY ≥ target

and a try is doomed when P(reach) = 0, i.e. the best sample × FIDELITY is still under the target. The rule is
one-sided: it never makes a try play differently, it only drops tries that the samples say cannot make it.
"""
from __future__ import annotations

# POLICY[ROAD-04] Fixed optimistic multiplier and minimum sample for retirement.
FIDELITY = 1.75  # the worst real ÷ predicted seen (1.60) and some room; a max sample is above p90, so safer still
MIN_SAMPLES = 32


def reach(finals: list[float], target: float, allowance: float = FIDELITY) -> float:
    """P(reach): the share of `finals` that reach `target` once scaled by `allowance`."""
    return sum(x * allowance >= target for x in finals) / len(finals) if finals else 0.0


def doomed(finals: list[float], target: float | None, allowance: float = FIDELITY, least: int = MIN_SAMPLES) -> bool:
    """No sample reaches the target even scaled by `allowance`; False without a target or with under `least`
    samples (nothing known)."""
    return bool(target) and len(finals) >= least and max(finals) * allowance < target


def set_finals(row: dict) -> list[float]:
    """A ranked memory set's final-score samples, its race and greedy games pooled (the ranker's `finals`;
    empty for a result written before they were kept)."""
    return [*((row.get("race") or {}).get("finals") or ()), *((row.get("greedy") or {}).get("finals") or ())]


def search_finals(stats) -> list[float]:
    """Every rollout final the search sampled, over all actions (`Stats.samples`)."""
    return [x for xs in (getattr(stats, "samples", None) or {}).values() for x in xs]
