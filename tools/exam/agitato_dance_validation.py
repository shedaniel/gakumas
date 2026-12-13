"""Matched Dance policy validation. Keep development pilots separate from confirmation."""
import hashlib

from agitato_validation import SIZES, require, seeds as prior_seeds

PHASES = {"timing": 4, "pilot": 32, "confirmation": 512}


def seeds(phase):
    return [int.from_bytes(hashlib.sha256(f"agitato-dance-v2/{phase}/{i}".encode()).digest()[:8], "big")
            for i in range(PHASES[phase])]


def freeze():
    schedule = {phase: seeds(phase) for phase in PHASES}
    fresh = sum(schedule.values(), [])
    prior = {s for phase in SIZES for s in prior_seeds(phase)}
    require(len(set(fresh)) == len(fresh) and prior.isdisjoint(fresh), "overlapping schedules")
    return schedule
