"""The game's master data (gakumasu-diff, fetched by tools/exam/masterdata.py into $GK_DATA/master/) as a check on
what the road agent reads: the アイドルへの道 stage schedules and the rivals' scores.

    load_road()                          → the extract (road.json), or None when it was never fetched
    schedule(road, key, stage)           → {turn: event text}: the master events of one schedule, one per turn
    match_stage(config, road, prefer=)   → the schedule that fits the events read, or None
    apply_master(config, match, road)    → the config with its events from master data (the read kept aside)

The schedules are keyed by plan family and variant ("exam_lesson_buff-0002"), not by idol, and the public dump
does not say which one an idol's stage uses, so the events read off the schedule popup pick it. The popup only
lists later turns (「Nターン後」), so turn 1's event (and the current turn's) is never read; master data fills it.
"""
from __future__ import annotations

import json
import os
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from .effects import normalise


def master_dir() -> Path:
    root = Path(os.environ["GK_DATA"]) if os.environ.get("GK_DATA") else Path(__file__).resolve().parents[3] / "data"
    return root / "master"


@lru_cache(maxsize=2)
def _load(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text())


def load_road(path: str | Path | None = None) -> dict | None:
    p = Path(path) if path else master_dir() / "road.json"
    if not p.is_file():
        return None
    return _load(str(p), p.stat().st_mtime)


def idol_id(road: dict, idol: str | None) -> str | None:
    """The master id (hkne) of an idol name as read (OCR reads 氷 as 永)."""
    if not idol:
        return None
    best = max(road["towers"].items(), key=lambda kv: SequenceMatcher(None, kv[1], idol).ratio(), default=None)
    return best[0] if best and SequenceMatcher(None, best[1], idol).ratio() >= 0.75 else None


def schedule(road: dict, key: str, stage: int) -> dict[int, str]:
    """{turn: text}: at most one event a turn, the lowest priority (the game's rule)."""
    out: dict[int, tuple[int, str]] = {}
    for e in road["schedules"].get(key, {}).get(str(stage), []):
        if e["turn"] not in out or e["priority"] < out[e["turn"]][0]:
            out[e["turn"]] = (e["priority"], e["text"])
    return {t: txt for t, (_, txt) in sorted(out.items())}


def _key(text: str) -> str:
    return normalise(text).replace("スコア", "パラメータ")


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _key(a), _key(b)).ratio()


def compare(read: dict[int, str], master: dict[int, str], from_turn: int = 1) -> tuple[float, list[str]]:
    """How well a schedule read fits a master one (0–1), and what differs. The read can only hold turns after
    `from_turn`; each read event is scored against the master event on its turn or a neighbour (OCR numbers a
    row off by one), each master event after `from_turn` by whether a read matched it."""
    total, n, notes, hit = 0.0, 0, [], set()
    for t, text in sorted(read.items()):
        best, bt = 0.0, None
        for dt, w in ((0, 1.0), (-1, 0.85), (1, 0.85)):
            if t + dt in master:
                s = similarity(text, master[t + dt]) * w
                if s > best:
                    best, bt = s, t + dt
        total += best ** 4  # sharp: the families' events differ in a word or two (集中 / 好印象 / やる気)
        n += 1
        if bt is None or best < 0.6:
            notes.append(f"T{t} read 「{text}」, not in master data")
            continue
        hit.add(bt)
        if bt != t:
            notes.append(f"T{t} read 「{text}」 is master T{bt}")
        elif best < 0.9:
            notes.append(f"T{t} read 「{text}」, master 「{master[bt]}」")
    for t, text in master.items():
        if t > from_turn:
            n += 1
            if t in hit:
                total += 1
            else:
                notes.append(f"T{t} 「{text}」 was not read")
    return (total / n if n else 0.0), notes


def match_stage(config: dict, road: dict | None = None, prefer: str | None = None) -> dict | None:
    """The master schedule for a saved or live stage config: {key, stage, score, notes, events}. Every family and
    variant with this stage number (every stage, when the number is not known) is compared with the events read
    (`events_ocr` when the config was already back-filled); the best must score ≥ 0.6 and beat the next by 0.1.
    With nothing read, `prefer` (the schedule the idol's other stages matched) is taken as it is."""
    road = road or load_road()
    if not road:
        return None
    try:
        stages = [int(config.get("stage"))]
    except (TypeError, ValueError):   # the stage number was not known (a replay picked on the map): try them all
        stages = sorted({int(n) for st in road["schedules"].values() for n in st})
    read = {int(t): v for t, v in (config.get("events_ocr", config.get("events")) or {}).items()}
    if len(stages) > 1 and not read:
        return None
    start = int(config.get("from_turn") or 1)
    scored = []
    for key in road["schedules"]:
        for stage in stages:
            master = schedule(road, key, stage)
            if not master:
                continue
            score, notes = compare(read, master, start)
            scored.append((score + (0.05 if key == prefer else 0), score, key, notes, master, stage))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None
    top = scored[0]
    if not read:
        pick = next((s for s in scored if s[2] == prefer), None)
        if pick is None:
            return None
        top = pick
    elif top[1] < 0.6 or (len(scored) > 1 and top[0] - scored[1][0] < 0.1):
        return None
    return {"key": top[2], "stage": top[5], "score": round(top[1], 3), "notes": top[3], "events": top[4]}


def rivals(road: dict, idol: str | None, key: str, stage: int) -> list[dict]:
    """The rivals' score ranges for an idol's stage, 1st place first: [{place, min, max}]."""
    iid = idol_id(road, idol)
    fam = key.rsplit("-", 1)[0]
    return list(road["rivals"].get(iid or "", {}).get(fam, {}).get(str(stage), []))


def apply_master(config: dict, match: dict, road: dict | None = None) -> dict:
    """The config with its events taken from master data: `events_ocr` keeps the read, `master` says where the
    events came from and how the read differed, `rivals` the rivals' score ranges, and `target` 1st place's
    maximum + 1 (what 3★ needs). The `rules` section is stale afterwards; compile again."""
    road = road or load_road() or {}
    out = {k: v for k, v in config.items() if k != "rules"}
    out.setdefault("events_ocr", dict(config.get("events") or {}))
    out["events"] = {str(t): v for t, v in match["events"].items()}
    out["master"] = {"source": f"gakumasu-diff {road.get('commit', '')[:8]}", "schedule": match["key"],
                     "stage": match["stage"], "score": match["score"], "notes": match["notes"]}
    if items := road.get("stage_items", {}).get(match["key"], {}).get(str(match["stage"])):
        out["master"]["items"] = items
    if rv := rivals(road, config.get("idol"), match["key"], match["stage"]):
        out["rivals"] = rv
        out["target"] = rv[0]["max"] + 1
    return out


def idol_binding(stages: Path, idol: str | None) -> str | None:
    """The schedule most of an idol's saved stages matched (to use when a stage read no events)."""
    from collections import Counter

    keys = Counter()
    for p in Path(stages).glob(f"{idol}-*.json") if idol else ():
        try:
            k = (json.loads(p.read_text()).get("master") or {}).get("schedule")
        except (OSError, ValueError):
            continue
        if k:
            keys[k] += 1
    return keys.most_common(1)[0][0] if keys else None
