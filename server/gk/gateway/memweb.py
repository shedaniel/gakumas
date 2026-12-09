"""Read-only views of the アイドルへの道 memory catalogues and the set ranker's caches, for the console's Memories view.

Everything here reads `<data>/road/memories/` (gk.agent.memories) and `<data>/road/memsets/` (gk.agent.memform)
and never writes. No starlette import, so the logic is testable without the gateway's deps; app.py wraps it.
docs/architecture.md, Console (Memories) and the routes table.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from gk.exam import customs
from gk.exam.memsets import resolve_card

TOP = 30  # ranked sets per stage sent to the console (the cache holds ~1000)
CACHE_SUFFIXES = ("asked", "chosen", "reads", "reads-only", "rerank")
NAME = re.compile(r"^(?P<idol>.+)-(?P<stage>\d+)-(?P<mtime>\d+)(?:-(?P<kind>" + "|".join(CACHE_SUFFIXES) + r"))?\.json$")
ROW_KEYS = ("key", "main", "subs", "plan", "power", "deck", "mults", "stamina", "stats", "pct_source", "pct_how",
            "pct_beyond",
            "extrapolated", "pct_unresolved", "missing_pct", "greedy", "greedy_held_out", "race", "notes", "items",
            "same_battle")
META_KEYS = ("max_score", "target", "subs", "cross_plan", "sub_groups", "seeds", "n0", "race_seeds", "rollouts",
             "solver", "objective", "play_objective", "beyond_limit", "pct_read_stage", "stage_table", "stability",
             "bases",
             "warnings", "memories_not_main", "memories_not_sub", "implausible_power", "unknown_sub_groups")

_json_cache: dict[Path, tuple[tuple[int, int], object]] = {}


def _load(p: Path):
    """JSON of `p`, parsed once per (mtime, size): the ranking caches run to 2.5 MB."""
    st = p.stat()
    sig = (st.st_mtime_ns, st.st_size)
    hit = _json_cache.get(p)
    if hit and hit[0] == sig:
        return hit[1]
    data = json.loads(p.read_text())
    _json_cache[p] = (sig, data)
    return data


def _idol_file(road: Path, idol: str) -> Path | None:
    """The catalogue of `idol`, only when it is one of the files in road/memories (no path built from input)."""
    d = road / "memories"
    if not d.is_dir():
        return None
    return next((p for p in d.glob("*.json") if p.is_file() and p.stem == idol), None)


def idols(road: Path) -> list[dict]:
    """Every idol with a catalogue: counts, groups, scrape time and stage, and the stages with a cached ranking."""
    d = road / "memories"
    ranked = _ranked_files(road)
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            c = _load(p)
        except (OSError, ValueError):
            continue
        out.append({"idol": c.get("idol") or p.stem, "file": p.stem, "memories": len(c.get("memories") or []),
                    "groups": [{"p_idol": g.get("p_idol"), "plan": g.get("plan")} for g in c.get("groups") or []],
                    "scraped": c.get("scraped"), "stage": c.get("stage"), "mtime": int(p.stat().st_mtime),
                    "ranked_stages": sorted(ranked.get(p.stem, {}))})
    return out


def catalogue(road: Path, idol: str) -> dict | None:
    """One idol's catalogue as stored, plus `mtime` and each memory's `preview` (the preview panel as read, a path
    under road/ like `thumb`, or null)."""
    p = _idol_file(road, idol)
    if p is None:
        return None
    c = dict(_load(p))
    c["mtime"] = int(p.stat().st_mtime)
    mems = []
    for m in c.get("memories") or []:
        m = dict(m)
        thumb = m.get("thumb")
        pv = None
        if thumb:
            t = Path(thumb)
            cand = t.parent / "preview" / t.name
            pv = str(cand) if (road / cand).is_file() else None
            if not (road / t).is_file():
                m["thumb"] = None
        m["preview"] = pv
        cards = []
        for card in m.get("cards") or []:
            if isinstance(card.get("custom"), dict):
                card = {**card, "custom_effects": card["custom"],
                        "custom": customs.card_lines(resolve_card(card)[0] or card.get("name") or "", card["custom"])}
            cards.append(card)
        m["cards"] = cards
        mems.append(m)
    c["memories"] = mems
    return c


def _ranked_files(road: Path) -> dict[str, dict[int, dict[int, dict[str, Path]]]]:
    """idol → stage → catalogue mtime → {kind ('' for the ranking): path}."""
    d = road / "memsets"
    out: dict = {}
    for p in d.glob("*.json") if d.is_dir() else []:
        m = NAME.match(p.name)
        if not m:
            continue
        out.setdefault(m["idol"], {}).setdefault(int(m["stage"]), {}).setdefault(int(m["mtime"]), {})[
            m["kind"] or ""] = p
    return out


def _deck_diff(deck: list, base: list | None) -> dict | None:
    if base is None or deck is None:
        return None
    a, b = Counter(deck), Counter(base)
    return {"in": sorted((a - b).elements()), "out": sorted((b - a).elements())}


def _row(x: dict, base_deck: list | None, rank: int | None = None) -> dict:
    r = {k: x.get(k) for k in ROW_KEYS}
    r["rank"] = rank
    r["deck_vs_baseline"] = _deck_diff(x.get("deck"), base_deck)
    r["pct_other_stage"] = any("@stage" in str(v) for v in (x.get("pct_source") or {}).values())
    return r


def _stage(files: dict[str, Path], top: int) -> dict:
    res = _load(files[""]) if "" in files else None
    rer = _load(files["rerank"]) if "rerank" in files else None
    chosen = _load(files["chosen"]) if "chosen" in files else None
    reads = _load(files["reads"]) if "reads" in files else None
    src = res or rer or {}
    baseline = (res or {}).get("baseline") or ((chosen or {}).get("result") or {}).get("baseline")
    base_deck = (baseline or {}).get("deck")
    sets = (res or {}).get("sets") or []
    shown = {x["key"] for x in sets[:top]}
    want = set((res or {}).get("finalists") or [])
    out = {
        "meta": {k: src.get(k) for k in META_KEYS} | {"total_sets": len(sets)},
        "baseline": _row(baseline, base_deck) if baseline else None,
        "finalists": (res or {}).get("finalists") or [],
        "sets": [_row(x, base_deck, i) for i, x in enumerate(sets) if i < top or (x["key"] in want - shown)],
        "rerank": None,
        "measured": reads,
        "chosen": None,
    }
    if rer:
        out["rerank"] = {"sets": [_row(x, base_deck, i) for i, x in enumerate(rer.get("sets") or [])],
                         "stability": rer.get("stability"), "warnings": rer.get("warnings"),
                         "finalists": rer.get("finalists")}
    if chosen:
        out["chosen"] = {"order": [x.get("key") for x in chosen.get("order") or []],
                         "baseline": chosen.get("baseline"), "at": int(files["chosen"].stat().st_mtime)}
        if reads is None:
            out["measured"] = chosen.get("measured")
    return out


def rankings(road: Path, idol: str, top: int = TOP) -> dict | None:
    """The cached rankings of an idol, newest catalogue mtime per stage. `current` says whether that ranking was made
    from the catalogue as it is now (memform reranks when the catalogue changes)."""
    p = _idol_file(road, idol)
    if p is None:
        return None
    cur = int(p.stat().st_mtime)
    stages = []
    for st, by_m in sorted(_ranked_files(road).get(idol, {}).items()):
        mtime = cur if cur in by_m else max(by_m)
        files = by_m[mtime]
        row = {"stage": st, "mtime": mtime, "current": mtime == cur, "older": sorted(m for m in by_m if m != mtime),
               "files": sorted(f.name for f in files.values())}
        try:
            row |= _stage(files, top)
        except (OSError, ValueError, KeyError, TypeError) as e:  # a cache being written right now, or an old format
            row["error"] = f"{type(e).__name__}: {e}"
        stages.append(row)
    return {"idol": idol, "catalogue_mtime": cur, "stages": stages}


def image(road: Path, rel: str) -> Path | None:
    """A PNG under road/memories (thumbs and preview panels), or None: no traversal, no other file types."""
    base = (road / "memories").resolve()
    target = (base / rel).resolve()
    if target.suffix != ".png" or base not in target.parents or not target.is_file():
        return None
    return target
