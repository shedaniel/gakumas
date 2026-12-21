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


def _evidence_dir(data: Path) -> Path:
    return data / "produce" / "evidence"


def _evidence_events_file(data: Path, run_id: str) -> Path | None:
    """Resolve `<data>/produce/evidence/<run_id>/events.jsonl` safely, rejecting traversal."""
    if not _valid_run_id(run_id):
        return None
    d = _evidence_dir(data)
    if not d.is_dir():
        return None
    root = d.resolve()
    target = (d / run_id / "events.jsonl").resolve()
    if target.parent.parent != root or target.parent.name != run_id or not target.is_file():
        return None
    return target


def compact_terminal_report(
    report: Any,
    *,
    deck: list[str] | tuple[str, ...] | None = None,
    drinks: list[str] | tuple[str, ...] | None = None,
    shop_options: list[dict[str, Any]] | None = None,
    training_ranked: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return a compact, self-contained terminal evaluation summary for the web Decisions panel.

    Preserves every evaluated choice and its ranked stats (`mean_grade`, `delta_vs_base`,
    `paired_se_vs_base`, `win_rate_vs_base`, `seeds_evaluated`, `eliminated`), strips bulky
    per-seed `grades` arrays, and resolves `index`-based deck/drink references into names.
    """
    if not isinstance(report, dict):
        return None
    raw_choices = report.get("choices")
    raw_ranked = report.get("ranked")
    if not isinstance(raw_choices, list) or not isinstance(raw_ranked, list) or not raw_choices or not raw_ranked:
        return None

    deck_list = [str(x) for x in deck] if isinstance(deck, (list, tuple)) else []
    drinks_list = [str(x) for x in drinks] if isinstance(drinks, (list, tuple)) else []
    opts_list = shop_options if isinstance(shop_options, list) and len(shop_options) == len(raw_choices) else None

    # Build lookup for training step_label by (card_name, cost, rounded mean_grade) when available.
    ranked_by_idx: dict[int, dict[str, Any]] = {}
    for row in raw_ranked:
        if isinstance(row, dict):
            idx = _safe_int(row.get("index"))
            if idx is not None:
                ranked_by_idx[idx] = row

    training_lookup: dict[tuple[str | None, int | None, float | None], list[str]] = {}
    if isinstance(training_ranked, list):
        for tr in training_ranked:
            if not isinstance(tr, dict):
                continue
            tgt = tr.get("target")
            cand = tr.get("candidate")
            if isinstance(tgt, str) and isinstance(cand, str) and cand:
                cost = _safe_int(tr.get("cost"))
                mean_s = _safe_float(tr.get("mean_score"))
                key = (tgt, cost, round(mean_s, 1) if mean_s is not None else None)
                training_lookup.setdefault(key, []).append(cand)

    choices_out: list[dict[str, Any]] = []
    for i, raw_ch in enumerate(raw_choices):
        if not isinstance(raw_ch, dict):
            choices_out.append({"kind": "unknown"})
            continue
        ch = dict(raw_ch)
        kind = str(ch.get("kind") or "")
        idx = _safe_int(ch.get("index"))
        if kind in ("upgrade", "delete", "change", "training"):
            card_name = ch.get("card_name") or ch.get("name") or ch.get("card")
            if not card_name and opts_list is not None and isinstance(opts_list[i], dict):
                card_name = opts_list[i].get("target")
            if not card_name and idx is not None and 0 <= idx < len(deck_list):
                card_name = deck_list[idx]
            if isinstance(card_name, str) and card_name:
                ch["card_name"] = card_name
            if kind == "training" and not ch.get("step_label"):
                r_row = ranked_by_idx.get(i) or {}
                mean_g = _safe_float(r_row.get("mean_grade"))
                price = _safe_int(ch.get("price"))
                key = (
                    str(card_name) if isinstance(card_name, str) and card_name else None,
                    price,
                    round(mean_g, 1) if mean_g is not None else None,
                )
                matches = training_lookup.get(key)
                if matches:
                    ch["step_label"] = matches.pop(0)
        elif kind == "drink":
            if idx is not None and not ch.get("replaced") and 0 <= idx < len(drinks_list):
                ch["replaced"] = drinks_list[idx]
        choices_out.append(ch)

    ranked_out: list[dict[str, Any]] = []
    for row in raw_ranked:
        if not isinstance(row, dict):
            continue
        idx = _safe_int(row.get("index"))
        mean_g = _safe_float(row.get("mean_grade"))
        delta = _safe_float(row.get("delta_vs_base"))
        if idx is None or mean_g is None or delta is None or not (0 <= idx < len(choices_out)):
            continue
        entry: dict[str, Any] = {
            "index": idx,
            "mean_grade": round(mean_g, 2),
            "delta_vs_base": round(delta, 2),
        }
        se = _safe_float(row.get("paired_se_vs_base"))
        if se is not None:
            entry["paired_se_vs_base"] = round(se, 2)
        wr = _safe_float(row.get("win_rate_vs_base"))
        if wr is not None:
            entry["win_rate_vs_base"] = round(wr, 4)
        seeds = _safe_int(row.get("seeds_evaluated"))
        if seeds is not None:
            entry["seeds_evaluated"] = seeds
        if row.get("eliminated"):
            entry["eliminated"] = True
        ranked_out.append(entry)

    if not ranked_out:
        return None
    best_index = _safe_int(report.get("best_index"))
    if best_index is None or not (0 <= best_index < len(choices_out)):
        best_index = ranked_out[0]["index"]
    out: dict[str, Any] = {
        "best_index": best_index,
        "choices": choices_out,
        "ranked": ranked_out,
    }
    if isinstance(report.get("effort"), str):
        out["effort"] = report["effort"]
    return out


def _read_evidence_terminals(data: Path, run_id: str) -> dict[int, dict[str, Any]]:
    """Index compact terminal reports by step from `<data>/produce/evidence/<run_id>/events.jsonl`."""
    ev_path = _evidence_events_file(data, run_id)
    if ev_path is None:
        return {}
    by_step: dict[int, dict[str, Any]] = {}
    try:
        with ev_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"decision"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict) or obj.get("event") != "decision":
                    continue
                step = _safe_int(obj.get("step"))
                if step is None:
                    continue
                parsed = obj.get("parsed") if isinstance(obj.get("parsed"), dict) else {}
                rec = obj.get("recommendation") if isinstance(obj.get("recommendation"), dict) else {}
                before = obj.get("before_dispatch") if isinstance(obj.get("before_dispatch"), dict) else {}
                training = parsed.get("training") if isinstance(parsed.get("training"), dict) else {}
                raw_term = (
                    parsed.get("terminal")
                    or training.get("terminal")
                    or parsed.get("shop_forecast")
                    or rec.get("shop_forecast")
                )
                compact = compact_terminal_report(
                    raw_term,
                    deck=before.get("deck"),
                    drinks=before.get("drinks"),
                    shop_options=rec.get("options") if isinstance(rec.get("options"), list) else None,
                    training_ranked=training.get("ranked") if isinstance(training.get("ranked"), list) else None,
                )
                if compact is not None:
                    by_step[step] = {
                        "screen": obj.get("screen"),
                        "terminal": compact,
                    }
    except OSError:
        return {}
    return by_step


def _enrich_events_with_terminal(
    events: list[dict[str, Any]],
    evidence_by_step: dict[int, dict[str, Any]],
    snapshot: dict[str, Any],
) -> list[dict[str, Any]]:
    """Attach compact `terminal` summaries onto events from evidence or inline fields."""
    snap_deck = snapshot.get("deck") if isinstance(snapshot.get("deck"), list) else None
    snap_drinks = snapshot.get("drinks") if isinstance(snapshot.get("drinks"), list) else None
    out: list[dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if isinstance(ev.get("terminal"), dict) and ev["terminal"].get("choices") and ev["terminal"].get("ranked"):
            out.append(ev)
            continue
        term: dict[str, Any] | None = None
        step = _safe_int(ev.get("step"))
        if step is not None and step in evidence_by_step:
            ev_rec = evidence_by_step[step]
            ev_screen = ev_rec.get("screen")
            if not ev_screen or not ev.get("screen") or ev_screen == ev.get("screen"):
                term = ev_rec["terminal"]
        if term is None:
            rec = ev.get("recommendation") if isinstance(ev.get("recommendation"), dict) else {}
            training = ev.get("training") if isinstance(ev.get("training"), dict) else {}
            raw_term = training.get("terminal") or rec.get("shop_forecast")
            if raw_term is not None:
                deck = ev.get("offer_deck") if isinstance(ev.get("offer_deck"), list) else snap_deck
                term = compact_terminal_report(
                    raw_term,
                    deck=deck,
                    drinks=snap_drinks,
                    shop_options=rec.get("options") if isinstance(rec.get("options"), list) else None,
                    training_ranked=training.get("ranked") if isinstance(training.get("ranked"), list) else None,
                )
        if term is not None:
            out.append({**ev, "terminal": term})
        else:
            out.append(ev)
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
    evidence_by_step = _read_evidence_terminals(data, p.stem)
    events = _enrich_events_with_terminal(events, evidence_by_step, snap)
    summary = _summarize(p, snap, events)
    snap = with_weekly(data, snap)
    if isinstance(snap.get("history"), list):
        snap = {**snap, "history": _enrich_events_with_terminal(snap["history"], evidence_by_step, snap)}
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
        "terminal": None,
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
        live.update(screen=last.get("screen"), recommendation=last.get("recommendation"),
                    terminal=last.get("terminal"))
    return live
