"""Read-only views of M4 produce runs (`$GK_DATA/produce/runs/`), for the console's `#/produce` view.

Everything here reads `<data>/produce/runs/*.json` and `<data>/produce/runs/*.jsonl` written by
`gk.agent.produce` and never writes. No starlette import, so the logic is testable without the
gateway's deps; `app.py` wraps it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def runs_dir(data: Path) -> Path:
    return data / "produce" / "runs"


def _valid_run_id(run_id: str) -> bool:
    if not run_id or run_id.startswith("."):
        return False
    if "/" in run_id or "\\" in run_id or ".." in run_id or "\x00" in run_id:
        return False
    return not any(ord(ch) < 32 for ch in run_id)


def _run_file(data: Path, run_id: str) -> Path | None:
    """Resolve `<data>/produce/runs/<run_id>.json` safely, rejecting any path traversal."""
    if not _valid_run_id(run_id):
        return None
    d = runs_dir(data)
    if not d.is_dir():
        return None
    root = d.resolve()
    target = (d / f"{run_id}.json").resolve()
    if target.parent != root or not target.is_file() or target.stem != run_id:
        return None
    return target


def _safe_float(val: Any, fallback: float | None = None) -> float | None:
    if isinstance(val, bool) or val is None:
        return fallback
    if isinstance(val, (int, float)):
        return float(val)
    return fallback


def _safe_int(val: Any, fallback: int | None = None) -> int | None:
    if isinstance(val, bool) or val is None:
        return fallback
    if isinstance(val, (int, float)):
        return int(val)
    return fallback


def _count_guard_blocks(snap: dict[str, Any], events: list[dict[str, Any]] | None = None) -> int:
    audit = snap.get("guard_audit")
    audit_blocks = 0
    if isinstance(audit, list):
        for entry in audit:
            if isinstance(entry, dict) and (
                entry.get("decision") == "block" or entry.get("event") == "guard_blocked"
            ):
                audit_blocks += 1
    ev_blocks = 0
    if events is not None:
        for ev in events:
            if isinstance(ev, dict) and ev.get("event") == "guard_blocked":
                ev_blocks += 1
    flag_block = 1 if (snap.get("guard_block") or snap.get("status") == "guard_blocked") else 0
    return max(audit_blocks, ev_blocks, flag_block)


def _summarize(path: Path, snap: dict[str, Any], events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    mtime = path.stat().st_mtime
    started = _safe_float(snap.get("started_at"), _safe_float(snap.get("started"), mtime))
    updated = _safe_float(snap.get("updated_at"), _safe_float(snap.get("updated"), mtime))

    raw_stats = snap.get("stats") if isinstance(snap.get("stats"), dict) else {}
    stats = {
        "vo": _safe_int(raw_stats.get("vo"), 0) or 0,
        "da": _safe_int(raw_stats.get("da"), 0) or 0,
        "vi": _safe_int(raw_stats.get("vi"), 0) or 0,
    }

    deck = snap.get("deck") if isinstance(snap.get("deck"), list) else []
    drinks_raw = snap.get("drinks") if isinstance(snap.get("drinks"), list) else []
    drinks = [str(d) for d in drinks_raw if d is not None]

    history = snap.get("history") if isinstance(snap.get("history"), list) else []
    step_events = [e for e in (events or []) if isinstance(e, dict) and e.get("event") != "guard_blocked"]
    steps_count = max(len(history), len(step_events))

    return {
        "run_id": str(snap.get("run_id") or path.stem),
        "started": started,
        "updated": updated,
        "status": str(snap.get("status") or "unknown"),
        "scenario": str(snap.get("scenario") or "初"),
        "difficulty": str(snap.get("difficulty") or "legend"),
        "idol": str(snap.get("idol") or ""),
        "plan": str(snap.get("plan") or ""),
        "dry_run": bool(snap.get("dry_run", False)),
        "week": _safe_int(snap.get("week"), 0) or 0,
        "max_weeks": _safe_int(snap.get("total_weeks"), _safe_int(snap.get("max_weeks"), 18)) or 18,
        "stats": stats,
        "stamina": _safe_int(snap.get("stamina")),
        "max_stamina": _safe_int(snap.get("max_stamina")),
        "p_points": _safe_int(snap.get("p_points")),
        "deck_size": len(deck),
        "drinks": drinks,
        "guard_blocks": _count_guard_blocks(snap, events),
        "steps_count": steps_count,
        "final_rank": snap.get("final_rank") if isinstance(snap.get("final_rank"), str) else None,
        "final_score": _safe_int(snap.get("final_score")),
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def list_runs(data: Path) -> list[dict[str, Any]]:
    """List persisted produce runs from `<data>/produce/runs/*.json`, newest first."""
    d = runs_dir(data)
    if not d.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in d.glob("*.json"):
        if p.name.startswith(".") or not p.is_file():
            continue
        try:
            snap = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(snap, dict):
            continue
        out.append(_summarize(p, snap))
    out.sort(key=lambda r: (r["updated"] or 0.0, r["started"] or 0.0, r["run_id"]), reverse=True)
    return out


def run_detail(data: Path, run_id: str) -> dict[str, Any] | None:
    """Return full snapshot `.json` + parsed event stream from `{run_id}.jsonl`, or None if missing/invalid."""
    p = _run_file(data, run_id)
    if p is None:
        return None
    try:
        snap = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(snap, dict):
        return None
    root = runs_dir(data).resolve()
    jsonl_path = (p.parent / f"{p.stem}.jsonl").resolve()
    events = _read_jsonl(jsonl_path) if jsonl_path.parent == root else []
    summary = _summarize(p, snap, events)
    snap = with_weekly(data, snap)
    return {
        "weekly_forecasts": snap["weekly_forecasts"],
        "run_id": summary["run_id"],
        "summary": summary,
        "snapshot": snap,
        "events": events,
    }


def with_weekly(data: Path, snapshot: dict[str, Any]) -> dict[str, Any]:
    from gk.agent import weekly
    return {**snapshot, "weekly_forecasts": weekly.read_saved(data, snapshot)}


def idle_live() -> dict[str, Any]:
    """What GET /api/produce/live returns before any produce run has broadcast on the bus."""
    return {
        "active": False,
        "updated": None,
        "run_id": None,
        "status": "idle",
        "dry_run": False,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "",
        "plan": "",
        "specialty": "",
        "week": 0,
        "total_weeks": 18,
        "midterm_week": 10,
        "weeks_remaining": None,
        "weeks_to_exam": None,
        "stats": {"vo": 0, "da": 0, "vi": 0},
        "stat_weights": {"vo": 1.0, "da": 1.0, "vi": 1.0},
        "stamina": None,
        "max_stamina": None,
        "p_points": None,
        "deck": [],
        "items": [],
        "drinks": [],
        "guard_blocks": 0,
        "guard_block": None,
        "in_battle": False,
        "screen": None,
        "step": 0,
        "recommendation": None,
        "planned_tap": None,
        "recent_steps": [],
        "weekly_forecasts": [],
        "final_rank": None,
        "final_score": None,
    }


def latest_weekly(data: Path) -> dict[str, Any]:
    """After a gateway reconnect show the last run as inactive until a new live broadcast arrives."""
    latest = next((r for r in list_runs(data) if not r["dry_run"]), None)
    detail = run_detail(data, latest["run_id"]) if latest else None
    if not detail or not detail["weekly_forecasts"]:
        return idle_live()
    snap = detail["snapshot"]
    live = idle_live()
    live.update({k: snap[k] for k in live if k in snap})
    live.update(active=False, in_battle=False, planned_tap=None, updated=latest["updated"],
                guard_blocks=latest["guard_blocks"], step=latest["steps_count"],
                recent_steps=detail["events"][-25:])
    if detail["events"]:
        last = detail["events"][-1]
        live.update(screen=last.get("screen"), recommendation=last.get("recommendation"))
    return live
