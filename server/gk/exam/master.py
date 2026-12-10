"""The game's master data (gakumasu-diff, fetched by tools/exam/masterdata.py into $GK_DATA/master/) as a check on
what the road agent reads: the アイドルへの道 stage schedules and the rivals' scores.

With data/master absent nothing breaks and the live agent plays from what it reads on screen. When the extract is
present and matches the pinned commit (not stale), high-confidence stage matches (`fit >= 0.85` and stage number
agreement) may substitute clean master events via `apply_stage_events`, preserving the raw OCR read in `events_ocr`
so diffs and game patches stay visible. Offline tools may also use it to find parser and engine faults.

    pin()                                → the pinned gakumasu-diff commit (master_pin.json, the one place it is set)
    stale(road)                          → why the extract is not the pin's, or None
    load_road()                          → the extract (road.json), or None when it was never fetched
    schedule(road, key, stage)           → {turn: event text}: the master events of one schedule, one per turn
    match_stage(config, road, prefer=)   → the schedule that fits the events read, or None
    reference(config, match, road)       → the `reference` block: what master data says about the stage
    apply_stage_events(config, road)     → (config with clean master events + `events_ocr`, diff notes)
    with_reference(config)               → a saved config with its reference events (offline studies only)

The schedules are keyed by plan family and variant ("exam_lesson_buff-0002"), not by idol, and the public dump
does not say which one an idol's stage uses, so the events read off the schedule popup pick it.
"""
from __future__ import annotations

import json
import os
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from .effects import normalise


PIN_FILE = Path(__file__).with_name("master_pin.json")


def pin() -> dict:
    """{repo, commit, date, note}: the gakumasu-diff commit every fetcher reads. tools/exam/masterdata.py --update
    bumps it; nothing else may hard-code a SHA."""
    return json.loads(PIN_FILE.read_text())


def stale(road: dict | None) -> str | None:
    """None when the extract is the pinned commit's; else what to run."""
    want = pin()["commit"]
    if not road:
        return f"no master extract: run tools/exam/masterdata.py (pin {want[:8]})"
    if road.get("commit") != want:
        return (f"master extract is gakumasu-diff {str(road.get('commit'))[:8]}, the pin is {want[:8]}: "
                "rerun tools/exam/masterdata.py")
    return None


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
    read = {int(t): v for t, v in (config.get("events_ocr", config.get("events")) or {}).items()}  # events_ocr: old files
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


def reference(config: dict, match: dict, road: dict | None = None) -> dict:
    """What master data says about a stage, to keep beside the read as `config["reference"]`: `source`
    (gakumasu-diff commit), `schedule`, `stage`, `score` (the fit), `notes` (each disagreement with the read),
    `missing` (master events on turns the read cannot hold: turn 1 and the current turn), `events` (master text,
    absolute turns), `items` (the stage's P item lines), `rivals` ([{place, min, max}], 1st first) and `target`
    (1st's maximum + 1). Nothing the live agent plays from."""
    road = road or load_road() or {}
    read = config.get("events_ocr", config.get("events")) or {}
    now = int(config.get("from_turn") or 1)
    out = {"source": f"gakumasu-diff {road.get('commit', '')[:8]}", "schedule": match["key"],
           "stage": match["stage"], "score": match["score"], "notes": match["notes"],
           "missing": {str(t): e for t, e in match["events"].items() if t <= now and str(t) not in read},
           "events": {str(t): v for t, v in match["events"].items()}}
    if items := road.get("stage_items", {}).get(match["key"], {}).get(str(match["stage"])):
        out["items"] = items
    if rv := rivals(road, config.get("idol"), match["key"], match["stage"]):
        out["rivals"] = rv
        out["target"] = rv[0]["max"] + 1
    return out


EVENT_SUBSTITUTE_MIN_FIT = 0.85


def _canon_event(text: str) -> str:
    return text.replace("スコア", "パラメータ").replace("（", "(").replace("）", ")")


def apply_stage_events(config: dict, road: dict | None, *,
                       min_fit: float = EVENT_SUBSTITUTE_MIN_FIT) -> tuple[dict, list[str]]:
    """Replace OCR-read `events` with clean master `reference["events"]` when `road` matches the pinned commit
    (not stale), `config["stage"] == reference["stage"]`, and `reference["score"] >= min_fit`. Keeps the raw
    OCR read in `events_ocr` (so `match_stage` and `reference` still compare against what was read on screen)
    and returns `(updated_config, notes)` detailing replaced, filled, and dropped turns."""
    ref = config.get("reference") or {}
    master_events = ref.get("events") or {}
    if not master_events or stale(road):
        return config, []
    if float(ref.get("score") or 0.0) < min_fit:
        return config, []
    try:
        cfg_stage = int(config["stage"])
        ref_stage = int(ref["stage"])
    except (KeyError, TypeError, ValueError):
        return config, []
    if cfg_stage != ref_stage:
        return config, []
    raw_src = config["events_ocr"] if "events_ocr" in config else (config.get("events") or {})
    ocr = {str(k): v for k, v in raw_src.items()}
    clean = {str(k): v for k, v in sorted(master_events.items(), key=lambda kv: int(kv[0]))}
    notes: list[str] = []
    for t, mv in clean.items():
        if t not in ocr:
            notes.append(f"T{t} filled from master 「{mv}」")
        elif _canon_event(ocr[t]) != _canon_event(mv):
            notes.append(f"T{t} replaced OCR 「{ocr[t]}」 with master 「{mv}」")
    for t, ov in sorted(ocr.items(), key=lambda kv: int(kv[0])):
        if t not in clean:
            notes.append(f"T{t} dropped OCR-only 「{ov}」 (not in master)")
    out = {**config, "events": clean, "events_ocr": ocr}
    if clean != config.get("events"):
        out.pop("rules", None)
    return out, notes


def with_reference(config: dict) -> dict:
    """A saved config with the events of its `reference` block (offline studies: replay, fidelity). The
    `rules` section is dropped; compile again."""
    ref = config.get("reference") or {}
    if not ref.get("events"):
        return config
    out = {k: v for k, v in config.items() if k != "rules"}
    out["events"] = dict(ref["events"])
    return out


def idol_binding(stages: Path, idol: str | None) -> str | None:
    """The schedule most of an idol's saved stages matched (to use when a stage read no events)."""
    from collections import Counter

    keys = Counter()
    for p in Path(stages).glob(f"{idol}-*.json") if idol else ():
        try:
            d = json.loads(p.read_text())
            k = (d.get("reference") or d.get("master") or {}).get("schedule")
        except (OSError, ValueError):
            continue
        if k:
            keys[k] += 1
    return keys.most_common(1)[0][0] if keys else None
