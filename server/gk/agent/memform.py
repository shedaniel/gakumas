"""Form アイドルへの道 memory sets by the set ranker (gk.exam.memsets) instead of by ステージ総合力.

For an (idol, stage): the memory catalogue (road-memories; scraped first when missing) is ranked by
tools/exam/memsets.py in a subprocess (3–22 min on 4 cores of the loaded box at 128 rollouts), cached under
$GK_DATA/road/memsets/ per (idol, stage, catalogue mtime, race depth): a cache whose `rollouts` is not the
ranker's ROLLOUTS is ranked again (its preview reads are kept). Every finalist, and the ステージ総合力 top set as a
baseline, is formed in the picker and its preview read (the set's Vo/Da/Vi %, 体力); the finalists are re-ranked
with those reads (`--rerank`), and the winner is formed. Tiles are picked by key (group + index under the
picker's ステージ総合力 sort), checked against the catalogue's power or thumb. docs/architecture.md, アイドルへの道 battles: Memory sets in road-clear.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent import doom, road
from gk.agent import memories as M
from gk.exam import deals, memsets
from gk.exam.memsets import RACE_Z, ROLLOUTS

if TYPE_CHECKING:
    from gk.agent.actions import Run

ROOT = Path(__file__).resolve().parents[3]
RANKER = ROOT / "tools" / "exam" / "memsets.py"
RANK_TIMEOUT = 5400  # s, one ranking or re-ranking run: up to about 22 min at 128 rollouts on the loaded box


class MainOnly(Exception):
    """The picker showed the main-only notice under `main`: its plan gets no Subs on this stage."""

    def __init__(self, main: str):
        super().__init__(f"{main} as Main forms the Main only")
        self.main = main


class SubSlots(Exception):
    """The picker closed back to the stage setup after `subs` Subs: the stage has only that many Sub slots."""

    def __init__(self, subs: int):
        super().__init__(f"the stage has {subs} Sub slot(s)")
        self.subs = subs


def record_sub_slots(cat: dict, stage: int, subs: int) -> bool:
    """Record the stage's observed Sub slot count in `cat["subs_by_stage"]`. Returns whether it changed."""
    by_stage = cat.setdefault("subs_by_stage", {})
    key = str(stage)
    if by_stage.get(key) == subs:
        return False
    by_stage[key] = subs
    return True


def mark_main_only(cat: dict, main: str) -> bool:
    """Record in the catalogue that `main`'s plan forms the Main only (no Sub slot), so the ranker enumerates
    only Main-only sets for it (`answers.sub_groups[plan] = []`). Returns whether anything changed."""
    plan = next((m.get("plan") for m in cat.get("memories", []) if m.get("key") == main), None)
    if not plan:
        return False
    groups = cat.setdefault("answers", {}).setdefault("sub_groups", {})
    seen = cat.setdefault("main_only", [])
    changed = groups.get(plan) != [] or main not in seen
    groups[plan] = []
    if main not in seen:
        seen.append(main)
    return changed


def keyed(headers: list[dict], tiles: list[dict], names: list[str], key: str) -> bool:
    """Whether the tiles mapped so far include `key`. A tile's key (group + index) depends only on the headers
    above it and the tiles before it in its group, which a walk from the top has all mapped by the screen that
    shows it whole (each row shows whole once, a header on a screen before its tiles): so it is final then,
    and form_set's map can stop there. Works on copies (assign_keys writes into what it is given)."""
    return any(t["key"] == key for t in M.assign_keys([dict(h) for h in headers], [dict(t) for t in tiles], names))


def split_key(key: str) -> list[str]:
    """`Main + Sub + …` → [Main, Sub, …]."""
    return [x.strip() for x in key.split(" + ") if x.strip()]


def thumb_matches(crop: np.ndarray | None, thumb: np.ndarray | None) -> bool:
    """The tile on screen looks like the catalogue's crop of it (same art; a bracket or dimming aside)."""
    if crop is None or thumb is None or crop.shape != thumb.shape:
        return False
    a = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.int16)[10:-10, 10:-10]
    b = cv2.cvtColor(thumb, cv2.COLOR_BGR2GRAY).astype(np.int16)[10:-10, 10:-10]
    return float(np.abs(a - b).mean()) < 22


def _finals(row: dict, kind: str) -> list[float]:
    return list((row.get(kind) or {}).get("finals") or ())


# POLICY[ROAD-03] Treat statistically close sets as interchangeable for retries.
def equivalent_sets(rows: list[dict], target: float | None, max_score: bool, z: float = RACE_Z) -> list[int]:
    """Indexes of the sets the ranker cannot tell from its best one: the best by mean utility (memsets.utility:
    P(target) first, then the mean) over its race games (greedy games when no set has race ones), and every set
    whose utility is below it by at most `z` standard errors (Welch: the stored finals are sorted, so unpaired).
    The ranker's own z, not a fixed share."""
    kind = "race" if any(_finals(x, "race") for x in rows) else "greedy"
    us = [[memsets.utility(v, target, max_score) for v in _finals(x, kind)] for x in rows]

    def mv(u):
        if len(u) < 2:
            return None
        m = statistics.mean(u)
        return m, statistics.variance(u, m) / len(u)
    st = [mv(u) for u in us]
    have = [i for i, x in enumerate(st) if x]
    if not have:
        return [0] if rows else []
    top = max(have, key=lambda i: st[i][0])
    out = []
    for i in have:
        d, var = st[top][0] - st[i][0], st[top][1] + st[i][1]
        if i == top or d * d <= z * z * var:
            out.append(i)
    return out


def deal_class(row: dict, rec: dict) -> tuple[int, float]:
    """(class, value) of a set by what its deal did on this stage (deals file `rec`): 0 a known-good deal (a try
    reached the set's predicted mean), 1 untried, 2 a known-bad deal (every try below it); value: best try."""
    deal = (rec.get("deals") or {}).get(deals.deal_key(row["key"], row.get("deck")))
    tries = (deal or {}).get("tries") or []
    if not tries:
        return 1, 0.0
    best = max(deals.outcome(t) for t in tries)
    mean = (row.get("race") or {}).get("mean") or (row.get("greedy") or {}).get("mean") or 0
    return (0 if best >= mean else 2), best


# POLICY[ROAD-03] Rotate after two misses, preferring favorable deal histories.
def next_set(state: dict, chosen: dict | list, max_score: bool, rec: dict | None = None) -> bool:
    """After a miss: which set to play next. A set is played twice in a row (the second try explores other
    plays on the same deal, road.play_battle); then the run moves among the sets `equivalent_sets` cannot tell
    from the best, in the order known-good deal (best try first), untried deal (ranker order), known-bad deal
    (`deal_class` with the stage's deals file `rec`), taking the first with fewer than 2 misses this run (all
    spent: they start again). A different set is a different deck, so a different deal. Returns whether to
    re-form."""
    rows = chosen["order"] if isinstance(chosen, dict) else chosen
    res = (chosen.get("result") or {}) if isinstance(chosen, dict) else {}
    i = state.get("idx", 0)
    misses = state.setdefault("set_misses", {})
    misses[str(i)] = misses.get(str(i), 0) + 1
    state["misses"] = misses[str(i)]
    if misses[str(i)] < 2 or len(rows) < 2:
        return False
    eq = equivalent_sets(rows, res.get("target"), bool(res.get("max_score", max_score)))
    if len(eq) < 2:
        return False
    rec = rec or {}
    order = sorted(eq, key=lambda j: (deal_class(rows[j], rec)[0], -deal_class(rows[j], rec)[1], j))
    left = [j for j in order if misses.get(str(j), 0) < 2]
    if not left:
        for j in eq:
            misses[str(j)] = 0
        left = order
    nxt = left[0]
    if nxt == i:
        return False
    state["idx"], state["misses"] = nxt, misses.get(str(nxt), 0)
    return True


def current(result: dict) -> bool:
    """Whether a cached ranking (or re-ranking) was raced at the ranker's depth: one from an older default (32
    rollouts) scored 集中 decks far too low, so it is ranked again."""
    return result.get("rollouts") == ROLLOUTS


async def run_ranker(r: Run, args: list[str], timeout: float = RANK_TIMEOUT) -> None:
    from gk.agent.actions import Failed

    env = {"GK_DATA": str(r.service.cfg.data), "PATH": "/usr/bin:/bin"}
    proc = await asyncio.create_subprocess_exec("nice", "-n", "10", sys.executable, str(RANKER), *args, env=env,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        raise Failed(f"the set ranker ran over {timeout:.0f} s") from None
    if proc.returncode:
        tail = out.decode(errors="replace").strip().splitlines()[-3:]
        raise Failed(f"the set ranker failed: {' | '.join(tail)}")


async def ranked(r: Run, idol: str, stage: int) -> tuple[dict, Path]:
    """The ranker's result for (idol, stage), from the cache or a fresh run."""
    cat_p = r.service.cfg.data / "road" / "memories" / f"{idol}.json"
    if not cat_p.is_file():
        await r.step(f"{idol}: no memory catalogue yet; reading the picker first")
        await M.scrape(r, idol)
    mtime = int(cat_p.stat().st_mtime)
    root = r.service.cfg.data / "road" / "memsets"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{idol}-{stage}-{mtime}.json"
    stale = path.is_file() and not current(json.loads(path.read_text()))
    if stale:
        await r.step(f"{idol} stage {stage}: the cached ranking was raced at another depth; ranking again")
    if stale or not path.is_file():
        await r.step(f"{idol} stage {stage}: ranking the memory sets (3–22 min)")
        t0 = time.time()
        await run_ranker(r, ["--idol", idol, "--stage", str(stage), "--jobs", "4", "--rollouts", str(ROLLOUTS),
                             "--out", str(path)])
        await r.step(f"ranked in {time.time() - t0:.0f} s")
    return json.loads(path.read_text()), path


async def form_set(r: Run, idol: str, cat: dict, key: str, commit_last: bool = True) -> dict:
    """Form the set `key` (Main + Subs) from an emptied setup, picking each tile by its catalogue key. Returns the
    preview read with the whole set (taken as the last memory is selected): {vo_pct, da_pct, vi_pct, stamina,
    vo, da, vi}. With `commit_last` off the last memory is only previewed, and the picker is left open."""
    from gk.agent.actions import Failed

    names = [g["p_idol"] for g in cat["groups"]]
    by_key = {m["key"]: m for m in cat["memories"]}
    thumbs = r.service.cfg.data / "road"
    order = split_key(key)
    await M.back_to_setup(r)
    await M.reset_setup(r)
    await M.open_picker(r)
    read: dict = {}
    for i, k in enumerate(order):
        if i:
            v = await r.scene(lambda v: road.on_picker(v) or road.main_only(v) or road.on_setup(v), "the Sub slot")
            if road.main_only(v):
                await road.close_main_only(r, v)
                raise MainOnly(order[0])
            if road.on_setup(v) and not road.on_picker(v):
                raise SubSlots(i - 1)
        await M.open_all(r)
        h, t, crops = await M.map_list(r, idol, thumbs=True, until=lambda hs, ts, k=k: keyed(hs, ts, names, k))
        t = M.assign_keys(h, t, names)
        tile = next((x for x in t if x["key"] == k), None)
        want = by_key.get(k)
        if not tile or not want:
            raise Failed(f"{k} is not in the picker")
        thumb = cv2.imread(str(thumbs / want["thumb"])) if want.get("thumb") else None
        if tile["power"] != want["power"] and not thumb_matches(crops.get(tile["crop"]), thumb):
            raise Failed(f"{k}: the picker shows power {tile['power']}, the catalogue {want['power']}, art differs")
        last = i == len(order) - 1

        async def on_read(_t, f):
            stats, _ = await M.read_stats(r, f)
            read.update({x: stats[x] for x in ("vo", "da", "vi", "vo_pct", "da_pct", "vi_pct", "stamina")})
        if last and not commit_last:
            await M.select(r, t, k, on_read)
            return read
        await M.commit(r, t, k, "メイン決定" if i == 0 else "決定", on_read if last else None)
    for _ in range(10):  # the picker closes once the last Sub slot is filled; with free slots left, back out
        v = await r.scene()
        if road.main_only(v):  # a lone Main: OK closes the picker
            await road.close_main_only(r, v)
            continue
        if road.on_setup(v) and not road.on_picker(v):
            break
        await asyncio.sleep(0.6)
    else:
        await M.back_to_setup(r)
    return read


def row_of(result: dict, key: str) -> dict | None:
    want = sorted(split_key(key)[1:]), split_key(key)[0]
    return next((x for x in result.get("sets", []) if (sorted(x["subs"]), x["main"]) == want), None)


# POLICY[ROAD-02] Keep the power baseline unless race means favor a challenger.
def decide(rows: list[dict], base: str | None) -> list[dict]:
    """The measured sets in the order to try: by race mean (greedy where a set has no race). The ステージ総合力 top
    set (`base`) stays first unless a set beats it under race (greedy has misjudged a whole stage: 香名江's
    baseline raced 390k against the greedy top's 326–344k)."""
    def mean(x, kind):
        return (x.get(kind) or {}).get("mean")
    order = sorted(rows, key=lambda x: -(mean(x, "race") or mean(x, "greedy") or 0))
    b = next((x for x in order if base and x["key"] == base), None) if base else None
    if b is None:
        return order
    top = order[0]
    beats = top is not b and mean(top, "race") is not None and mean(b, "race") is not None \
        and mean(top, "race") > mean(b, "race")
    return order if beats else [b] + [x for x in order if x is not b]


async def choose(r: Run, idol: str, stage: int) -> dict:
    """Rank; form each finalist and the ステージ総合力 top set and read its preview (%, 体力); play those sets again
    with the read % under greedy and race (`--rerank`, every set raced); order them by `decide`. Each read and
    the outcome are cached next to the ranking. Returns {"order": rows, "result", "measured", "baseline"}."""
    result, path = await ranked(r, idol, stage)
    cat = json.loads((r.service.cfg.data / "road" / "memories" / f"{idol}.json").read_text())
    done = path.with_name(path.stem + "-chosen.json")
    if done.is_file():
        chosen = json.loads(done.read_text())
        if current(chosen.get("result") or {}) and all(doom.set_finals(x) for x in chosen["order"]):
            return chosen
        await r.step("the chosen sets are from another race depth or have no final-score samples: re-ranking from the cached reads")
    base = (result.get("baseline") or {}).get("key")
    keys = list(result["finalists"]) + ([base] if base and base not in result["finalists"] else [])
    mpath = path.with_name(path.stem + "-reads.json")
    measured: dict[str, dict] = json.loads(mpath.read_text()) if mpath.is_file() else {}
    for key in keys:
        if key in measured:
            continue
        read = await form_set(r, idol, cat, key, commit_last=False)
        measured[key] = read
        mpath.write_text(json.dumps(measured, ensure_ascii=False, indent=1))
        g = (row_of(result, key) or {}).get("greedy") or {}
        await r.step(f"set {key}: read {read.get('vo_pct')}/{read.get('da_pct')}/{read.get('vi_pct')}% "
                     f"体力 {read.get('stamina')} (predicted mean {g.get('mean', 0):,.0f})")
    await M.back_to_setup(r)
    reads = {k: {x: v[x] for x in ("vo_pct", "da_pct", "vi_pct", "stamina") if v.get(x) is not None}
             for k, v in measured.items() if k in keys and v.get("vo_pct") and v.get("da_pct") and v.get("vi_pct")}
    if not reads:
        raise RuntimeError("no preview read of any finalist")
    asked = dict(result, finalists=[k for k in keys if k in reads])  # the baseline is re-ranked with them
    src = path.with_name(path.stem + "-asked.json")
    src.write_text(json.dumps(asked, ensure_ascii=False))
    rjson = path.with_name(path.stem + "-reads-only.json")
    rjson.write_text(json.dumps(reads, ensure_ascii=False, indent=1))
    out = path.with_name(path.stem + "-rerank.json")
    await r.step(f"re-ranking {len(reads)} sets with the read % (greedy + race)")
    await run_ranker(r, ["--idol", idol, "--stage", str(stage), "--jobs", "4", "--rerank", str(src),
                         "--measured", str(rjson), "--race-seeds", "32", "--race-z", "99",
                         "--rollouts", str(ROLLOUTS), "--out", str(out)])
    rer = json.loads(out.read_text())
    order = decide(rer["sets"], base)
    for i, x in enumerate(order):
        g, ra = x.get("greedy") or {}, x.get("race") or {}
        await r.step(f"#{i + 1} {x['key']}{' (ステージ総合力 top)' if x['key'] == base else ''}: race "
                     f"{ra.get('mean', 0):,.0f} (n {ra.get('n', 0)}), greedy {g.get('mean', 0):,.0f}")
    chosen = {"order": order, "result": rer, "measured": measured, "baseline": base, "ranked": str(path)}
    done.write_text(json.dumps(chosen, ensure_ascii=False, indent=1))
    return chosen


async def form_ranked(r: Run, idol: str, stage: int, state: dict) -> dict:
    """Form the set at `state["idx"]` of the re-ranked order (choosing it first). Returns what was formed:
    {key, mean, p_target, measured, source}; also kept as r.road_memset for the battle trace."""
    from gk.agent.actions import Failed

    cat_p = r.service.cfg.data / "road" / "memories" / f"{idol}.json"
    for _ in range(4):  # each main-only notice restricts the catalogue and ranks again
        try:
            if "chosen" not in state:
                state["chosen"] = await choose(r, idol, stage)
                state["idx"], state["misses"] = 0, 0
            rows = state["chosen"]["order"]
            if not rows:
                raise Failed("the ranker returned no set")
            row = rows[min(state.get("idx", 0), len(rows) - 1)]
            cat = json.loads(cat_p.read_text())
            read = await form_set(r, idol, cat, row["key"])
            break
        except MainOnly as e:
            cat = json.loads(cat_p.read_text())
            if not mark_main_only(cat, e.main):
                raise Failed(f"{e}, though the catalogue already says so") from None
            cat_p.write_text(json.dumps(cat, ensure_ascii=False, indent=1))
            await r.step(f"{e} on stage {stage}: ranking again with Main-only sets for its plan", "warn")
            state.pop("chosen", None)
            await M.back_to_setup(r)
        except SubSlots as e:
            cat = json.loads(cat_p.read_text())
            if not record_sub_slots(cat, stage, e.subs):
                raise Failed(f"stage {stage} has {e.subs} Sub slot(s), though the catalogue already says so") from None
            cat_p.write_text(json.dumps(cat, ensure_ascii=False, indent=1))
            await r.step(f"stage {stage} has {e.subs} Sub slot(s): recorded and ranking again", "warn")
            state.pop("chosen", None)
            await M.back_to_setup(r)
    else:
        raise Failed("the main-only notice kept coming back")
    v = await r.scene(road.on_setup, "the setup with the set", timeout=20)
    await asyncio.sleep(1.0)
    v = await r.scene(road.on_setup, "the setup with the set", timeout=20)
    shown = road.setup_numbers(v).get("memory_power") or []
    if not shown or any(p not in row["power"] for p in shown):  # the read may miss the lower row
        await r.step(f"the setup shows powers {shown}, the set has {row['power']}", "warn")
    g = row.get("race") or row.get("greedy") or {}
    info = {"key": row["key"], "rank": state.get("idx", 0) + 1, "mean": g.get("mean"), "p_target": g.get("p_target"),
            "estimate_from": "race" if row.get("race") else "greedy", "measured": read,
            "measured_before": state["chosen"]["measured"].get(row["key"]), "baseline": state["chosen"]["baseline"],
            "powers_on_setup": shown}
    r.road_memset = info
    mean = f"{info['mean']:,.0f}" if info["mean"] else "-"
    await r.step(f"memory set #{info['rank']}: {row['key']}: predicted mean {mean}"
                 + (f", P(target) {info['p_target']:.2f}" if info.get("p_target") is not None else "")
                 + f"; read {read.get('vo_pct')}/{read.get('da_pct')}/{read.get('vi_pct')}% 体力 {read.get('stamina')}")
    return info
