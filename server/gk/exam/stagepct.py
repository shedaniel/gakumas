"""The アイドルへの道 stage multiplier (%) of a memory set, computed as the game does from master data.

A road stage plays one exam config ("<Vo>_<Da>_<Vi>-<VoEx>_<DaEx>_<ViEx>", tools/exam/masterdata.py
`exam_configs`): the 審査基準 criteria [Vo, Da, Vi] and a curve of (parameter, Vo‰, Da‰, Vi‰) points. For a set's
stats (the Main's + floor(each Sub's / 5)), in integers:

    base_t   = ceil(linear interpolation of the curve's t‰ at stat_t)   (clamped to the first and last point)
    short    = Σ over the types with stat_t < criteria_t of floor(250 − 150 · stat_t / criteria_t)
    factor   = 1000 − short
    %_t      = ceil((floor(base_t · factor / 1000) + 1000) / 10)

Checked on 2026-12-09 against every catalogue read (藤田ことね stage 26, 葛城リーリヤ and 氷渡香名江 stage 25:
130 Main and Main + Sub previews), 4 whole-set previews and a battle read on ことね stage 24/26, and the setup
read of 16 saved stages: all exact (tools/exam/stagepct_check.py). hiro's version (no floor or ceil inside) is 1%
low on most of them.

Which config a stage uses is not in the public master data (TowerLayerExam is empty), so `resolve` finds it:

1. `identified`: the one config whose % reproduces the reads taken on that stage (catalogue previews, the agent's
   measured reads);
2. `capture`: gakumas-bench's captured road problems ($GK_DATA/gbench/idolroad.json, tower_001-<idol>, layer);
3. `derived`: the configs come in a few ladders shared by idols, each idol with its own order of Vo/Da/Vi (13
   idols, 0 exceptions in the captures). An idol's config on one stage (1 or 2) names its ladder and order; another
   idol of the same ladder captured on the wanted stage gives that stage's config, in this idol's order.

    road = master.load_road()
    t = resolve(road, "氷渡香名江", 24, samples={25: [((1449, 1082, 2510), (650, 392, 1630)), …]})
    t.pct((2285, 1596, 3988))   → (1737, 832, 3737)
"""
from __future__ import annotations

import itertools
import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import master

TYPES = ("vo", "da", "vi")
SUB_SHARE = 5       # a Sub adds floor(stat / 5) of each stat (as_sub reads: every one of 65 agrees)
MISMATCH_OK = 0.1   # identification tolerates this share of reads off (OCR slips), and lists them

Sample = tuple[tuple[int, int, int], tuple[int, int, int]]


def sub_share(stat: int) -> int:
    return stat // SUB_SHARE


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


@dataclass(frozen=True)
class ExamConfig:
    key: str
    criteria: tuple[int, int, int]
    curve: tuple[tuple[int, int, int, int], ...]

    @classmethod
    def of(cls, key: str, row: dict) -> ExamConfig:
        return cls(key, tuple(row["criteria"]), tuple(tuple(p) for p in sorted(row["curve"])))

    def base(self, t: int, x: int) -> int:
        """The curve's ‰ of type t at stat x, interpolated and rounded up."""
        pts = self.curve
        if x <= pts[0][0]:
            return pts[0][1 + t]
        if x >= pts[-1][0]:
            return pts[-1][1 + t]
        for a, b in itertools.pairwise(pts):
            if a[0] <= x <= b[0]:
                if b[0] == a[0]:
                    return b[1 + t]
                return a[1 + t] + _ceil_div((x - a[0]) * (b[1 + t] - a[1 + t]), b[0] - a[0])
        raise ValueError(f"{self.key}: curve not sorted")

    def factor(self, stats: tuple[int, int, int]) -> int:
        """1000 less the shortfall of every stat under its criterion."""
        short = 0
        for v, c in zip(stats, self.criteria):
            if c and v < c:
                short += (250 * c - 150 * v) // c
        return 1000 - short

    def pct(self, stats) -> tuple[int, int, int]:
        stats = tuple(int(v) for v in stats)
        f = self.factor(stats)
        return tuple(_ceil_div(self.base(t, v) * f // 1000 + 1000, 10) for t, v in enumerate(stats))


@dataclass
class StageTable:
    """The config a stage uses and how it was found: `how` is identified / capture / derived, `basis` says from
    what, `notes` lists each read on the stage that disagrees with it."""
    stage: int
    config: ExamConfig
    how: str
    basis: str
    notes: list[str] = field(default_factory=list)

    def pct(self, stats) -> tuple[int, int, int]:
        return self.config.pct(stats)

    def describe(self) -> dict:
        return {"stage": self.stage, "config": self.config.key, "how": self.how, "basis": self.basis,
                "notes": self.notes}


def configs(road: dict | None) -> dict[str, ExamConfig]:
    return {k: ExamConfig.of(k, v) for k, v in ((road or {}).get("exam_configs") or {}).items()}


def gbench_path() -> Path:
    root = Path(os.environ["GK_DATA"]) if os.environ.get("GK_DATA") else Path(__file__).resolve().parents[3] / "data"
    return root / "gbench" / "idolroad.json"


@lru_cache(maxsize=4)
def _captures(path: str, mtime: float) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    for p in json.loads(Path(path).read_text()).get("problems") or []:
        lo = p.get("loadout") or {}
        cid = (lo.get("exam") or {}).get("produce_exam_battle_config_id") or ""
        tower = lo.get("tower_id") or ""
        if not cid.startswith("p_exam_battle_config-tower_001-") or "-" not in tower or lo.get("layer") is None:
            continue
        key = cid.removeprefix("p_exam_battle_config-tower_001-").rsplit("-turn_", 1)[0]
        out[(tower.split("-", 1)[1], int(lo["layer"]))] = key
    return out


def captures(path: Path | None = None) -> dict[tuple[str, int], str]:
    """(idol id, stage) → config key from gakumas-bench's captured road problems; {} without the file."""
    p = Path(path) if path else gbench_path()
    return _captures(str(p), p.stat().st_mtime) if p.is_file() else {}


def identify(cfgs: dict[str, ExamConfig], samples: list[Sample]) -> tuple[list[str], dict[str, list[Sample]]]:
    """The configs that fit the most samples, when that is all but MISMATCH_OK of them, and each one's misses."""
    if not samples:
        return [], {}
    best, misses = -1, {}
    for k, c in cfgs.items():
        bad = [s for s in samples if c.pct(s[0]) != tuple(s[1])]
        ok = len(samples) - len(bad)
        if ok > best:
            best, misses = ok, {k: bad}
        elif ok == best:
            misses[k] = bad
    if best < len(samples) * (1 - MISMATCH_OK):
        return [], {}
    return sorted(misses), misses


def _ranks(v: tuple[int, ...]) -> tuple[int, ...]:
    order = sorted(range(len(v)), key=lambda i: (v[i], i))
    out = [0] * len(v)
    for r, i in enumerate(order):
        out[i] = r
    return out


def _split(key: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    a, b = key.split("-")
    return tuple(map(int, a.split("_"))), tuple(map(int, b.split("_")))


def ladder(key: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    a, b = _split(key)
    return tuple(sorted(a)), tuple(sorted(b))


def reorder(key: str, like: str) -> str:
    """`key`'s values in the Vo/Da/Vi order of `like`."""
    (a, b), (la, lb) = ladder(key), _split(like)
    ra, rb = _ranks(la), _ranks(lb)
    return "-".join("_".join(str(s[r]) for r in rr) for s, rr in ((a, ra), (b, rb)))


def derive(cfgs: dict[str, ExamConfig], caps: dict[tuple[str, int], str], known: dict[int, str], stage: int,
           idol: str | None = None) -> tuple[str | None, str]:
    """The stage's config from the idol's config on other stages (`known`: stage → key) and the captures of idols
    on the same ladder. Returns (key, basis) or (None, why)."""
    found: dict[str, tuple[set, set]] = {}
    for s0, k0 in sorted(known.items()):
        mates = [i for (i, s), k in caps.items() if s == s0 and i != idol and ladder(k) == ladder(k0)]
        for i in mates:
            k = caps.get((i, stage))
            if k:
                who, where = found.setdefault(reorder(k, k0), (set(), set()))
                who.add(i)
                where.add(s0)
    found = {k: v for k, v in found.items() if k in cfgs}
    if len(found) == 1:
        k, (who, where) = next(iter(found.items()))
        return k, (f"ladder of {', '.join(sorted(who))} on stage {stage}, matched on stage "
                   f"{', '.join(map(str, sorted(where)))}")
    if not found:
        return None, "no idol of the same ladder captured on this stage"
    return None, f"ladder mates disagree: {sorted(found)}"


def resolve(road: dict | None, idol: str | None, stage: int, samples: dict[int, list[Sample]] | None = None,
            caps: dict[tuple[str, int], str] | None = None) -> tuple[StageTable | None, list[str]]:
    """The stage's config for this idol, or None, and warnings. `samples`: stage → [(stats, %)] read on it."""
    warn: list[str] = []
    cfgs = configs(road)
    if not cfgs:
        return None, ["no exam_configs in the master extract (rerun tools/exam/masterdata.py)"]
    iid = master.idol_id(road, idol) if road else None
    caps = captures() if caps is None else caps
    samples = {int(s): v for s, v in (samples or {}).items() if v}
    known: dict[int, str] = {}
    idents: dict[int, tuple[list[str], dict]] = {}
    for s, smp in samples.items():
        keys, misses = identify(cfgs, smp)
        idents[s] = (keys, misses)
        if len(keys) == 1:
            known[s] = keys[0]
    for (i, s), k in (caps or {}).items():
        if i == iid and k in cfgs:
            known.setdefault(s, k)
    keys, _ = idents.get(stage, ([], {}))
    if stage in samples and not keys:
        warn.append(f"stage {stage}: no exam config reproduces the {len(samples[stage])} reads")
    cap = (caps or {}).get((iid, stage)) if iid else None
    der, why = derive(cfgs, caps or {}, {s: k for s, k in known.items() if s != stage}, stage, iid)
    if len(keys) == 1:
        key, source, basis = keys[0], "identified", f"{len(samples[stage])} reads on stage {stage}"
    elif cap and (not keys or cap in keys):
        key, source, basis = cap, "capture", f"gakumas-bench tower_001-{iid} layer {stage}"
    elif der and (not keys or der in keys):
        key, source, basis = der, "derived", why
    else:
        if len(keys) > 1:
            warn.append(f"stage {stage}: {len(keys)} exam configs fit the reads equally")
        warn.append(f"stage {stage}: no exam config for {idol} ({why})")
        return None, warn
    notes = [f"read {list(s[0])} → {list(s[1])}% but computed {list(cfgs[key].pct(s[0]))}%"
             for s in samples.get(stage, []) if cfgs[key].pct(s[0]) != tuple(s[1])]
    for s, (ks, _) in idents.items():
        if s != stage and len(ks) > 1:
            notes.append(f"stage {s}: {len(ks)} configs fit its reads")
    if cap and cap != key:
        warn.append(f"stage {stage}: gakumas-bench's capture {cap} does not fit the reads; using {key}")
    return StageTable(stage, cfgs[key], source, basis, notes), warn
