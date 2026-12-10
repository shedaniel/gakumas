"""Read-only diagnostics summary for the console's Lab view (`#/lab`, `GET /api/lab/summary`).

Combines:
- master_pin.json + master_values.check(road) (35 engine/master constants)
- Rule DB coverage (cards total/ok/partial/override, items total/ok/partial + partial lists)
- gakumas-bench cached sets conversion counts and solver vs hiro ratios (cached by file mtimes)
- Recent trace counts and lightweight HUD-vs-mirror fidelity stats

No starlette import; app.py wraps it with asyncio.to_thread.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from gk.exam import gbench, master, master_values, rulelang, traces

RECENT_TRACES = 15

_gbench_cache: dict[tuple, list[dict]] = {}
_rules_cache: dict[tuple, dict] = {}


def _stat_sig(paths: list[Path]) -> tuple:
    out = []
    for p in paths:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), 0, 0))
    return tuple(out)


def _json_val(v):
    if isinstance(v, tuple):
        return [_json_val(x) for x in v]
    if isinstance(v, list):
        return [_json_val(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _json_val(val) for k, val in v.items()}
    return v


def _master_section(data_dir: Path) -> dict:
    pin = master.pin()
    road_path = data_dir / "master" / "road.json"
    road = master.load_road(road_path) if road_path.is_file() else None
    stale_msg = master.stale(road)
    rows = master_values.check(road or {})
    constants = []
    ok_cnt = known_cnt = diff_cnt = 0
    for r in rows:
        if r["ok"]:
            status = "ok"
            ok_cnt += 1
        elif r["known"]:
            status = "known"
            known_cnt += 1
        else:
            status = "diff"
            diff_cnt += 1
        constants.append({
            "name": r["name"],
            "code": _json_val(r["code"]),
            "master": _json_val(r["master"]),
            "field": r["field"],
            "ok": bool(r["ok"]),
            "known": r["known"] or "",
            "note": r["note"] or "",
            "status": status,
        })
    return {
        "pin": {
            "repo": pin.get("repo"),
            "commit": pin.get("commit"),
            "date": pin.get("date"),
            "note": pin.get("note"),
        },
        "loaded": road is not None,
        "extract_commit": (road or {}).get("commit"),
        "stale": stale_msg,
        "counts": {"total": len(constants), "ok": ok_cnt, "known": known_cnt, "diff": diff_cnt},
        "constants": constants,
    }


def _rules_section(rules_dir: Path | None = None) -> dict:
    rdir = Path(rules_dir) if rules_dir is not None else rulelang.rules_dir()
    sig = _stat_sig([rdir / "cards.json", rdir / "overrides.json", rdir / "items.json"])
    hit = _rules_cache.get(sig)
    if hit is not None:
        return hit

    cards_path = rdir / "cards.json"
    overrides_path = rdir / "overrides.json"
    items_path = rdir / "items.json"

    overrides_raw = {}
    if overrides_path.is_file():
        try:
            overrides_raw = json.loads(overrides_path.read_text())
        except (OSError, ValueError):
            overrides_raw = {}
    override_names = sorted(k for k in overrides_raw if not k.startswith("_"))

    if cards_path.is_file():
        cdb = rulelang.card_db(rdir)
        c_ok = c_partial = c_override = 0
        c_partials = []
        for name, entry in sorted(cdb.items()):
            st = entry.get("status")
            if st == "override":
                c_override += 1
            elif st == "partial":
                c_partial += 1
                c_partials.append({
                    "name": name,
                    "plan": entry.get("plan") or "",
                    "rarity": entry.get("rarity") or "",
                    "type": entry.get("type") or "",
                    "source_text": list(entry.get("source_text") or []),
                })
            else:
                c_ok += 1
        cards_out = {
            "available": True,
            "total": len(cdb),
            "ok": c_ok,
            "partial": c_partial,
            "override": c_override,
            "overrides": override_names,
            "partials": c_partials,
        }
    else:
        cards_out = {
            "available": False,
            "total": 0,
            "ok": 0,
            "partial": 0,
            "override": 0,
            "overrides": override_names,
            "partials": [],
        }

    if items_path.is_file():
        idb = rulelang.item_db(rdir)
        i_ok = i_partial = 0
        i_partials = []
        for name, entry in sorted(idb.items()):
            if entry.get("status") == "partial":
                i_partial += 1
                i_partials.append({
                    "name": name,
                    "source_text": list(entry.get("source_text") or []),
                })
            else:
                i_ok += 1
        items_out = {
            "available": True,
            "total": len(idb),
            "ok": i_ok,
            "partial": i_partial,
            "partials": i_partials,
        }
    else:
        items_out = {"available": False, "total": 0, "ok": 0, "partial": 0, "partials": []}

    out = {"cards": cards_out, "items": items_out}
    _rules_cache.clear()
    _rules_cache[sig] = out
    return out


def _gbench_section(data_dir: Path, rules_dir: Path | None = None) -> dict:
    gb_dir = data_dir / "gbench"
    m_dir = data_dir / "master"
    r_dir = Path(rules_dir) if rules_dir is not None else rulelang.rules_dir()
    watched = [
        *(gb_dir / f"{s}.json" for s in gbench.SETS),
        gb_dir / "results.json",
        m_dir / "cards.json",
        m_dir / "items.json",
        m_dir / "customs.json",
        m_dir / "road.json",
        r_dir / "cards.json",
        r_dir / "overrides.json",
        r_dir / "items.json",
    ]
    sig = _stat_sig(watched)
    has_results = (gb_dir / "results.json").is_file()
    hit = _gbench_cache.get(sig)
    if hit is not None:
        return {"has_results": has_results, "sets": hit}

    # If the requested data_dir matches gbench.root(), use gbench.sets() directly.
    # Otherwise inspect data_dir/gbench read-only without crossing into another GK_DATA dir.
    same_root = gb_dir.resolve() == gbench.root().resolve() and m_dir.resolve() == master.master_dir().resolve()
    if same_root:
        rows = gbench.sets()
    else:
        res_file = gb_dir / "results.json"
        try:
            res = json.loads(res_file.read_text()) if res_file.is_file() else {}
        except (OSError, ValueError):
            res = {}
        rows = []
        for s in gbench.SETS:
            p = gb_dir / f"{s}.json"
            if not p.is_file():
                rows.append({"set": s, "title": gbench.TITLES[s], "cached": False})
                continue
            try:
                data = json.loads(p.read_text())
            except (OSError, ValueError):
                rows.append({"set": s, "title": gbench.TITLES[s], "cached": False})
                continue
            counts = {"ok": 0, "approx": 0, "no": 0}
            for prob in data.get("problems") or []:
                counts[gbench.convert(prob, 0, data)["status"]] += 1
            rows.append({
                "set": s,
                "title": gbench.TITLES[s],
                "cached": True,
                "fetched": data.get("fetched"),
                "problems": len(data.get("problems") or []),
                "convertible": counts,
                "best_known_run": (data.get("best_known") or {}).get("run"),
                "hiro_run": (data.get("hiro") or {}).get("run"),
                **gbench._figures(data, res),
            })

    _gbench_cache.clear()
    _gbench_cache[sig] = rows
    return {"has_results": has_results, "sets": rows}


def _traces_section(data_dir: Path) -> dict:
    listing = traces.listing(data_dir / "road" / "traces")
    complete = with_final = passed = resumes = misplays = missed_taps = 0
    compared = exact = within_1pct = within_5pct = 0
    abs_errs: list[float] = []
    rel_errs: list[float] = []
    recent: list[dict] = []

    for idx, t in enumerate(listing):
        if t.get("complete"):
            complete += 1
        resumes += int(t.get("resumes") or 0)
        misplays += int(t.get("misplays") or 0)
        missed_taps += int(t.get("missed") or 0)

        fin = t.get("final") if isinstance(t.get("final"), dict) else None
        if fin:
            with_final += 1
            if fin.get("result") == "合格":
                passed += 1

        hud = t.get("last_hud")
        mir = t.get("last_mirror")
        hud_diff: int | None = None
        if isinstance(hud, (int, float)) and isinstance(mir, (int, float)):
            compared += 1
            diff = int(round(mir - hud))
            hud_diff = diff
            adiff = abs(diff)
            abs_errs.append(float(adiff))
            if adiff == 0:
                exact += 1
            if hud > 0:
                rel = adiff / hud
                rel_errs.append(rel)
                if rel <= 0.01:
                    within_1pct += 1
                if rel <= 0.05:
                    within_5pct += 1

        if idx < RECENT_TRACES:
            recent.append({
                "name": t.get("name") or "",
                "idol": t.get("idol") or "",
                "stage": t.get("stage"),
                "started": t.get("started") or 0,
                "complete": bool(t.get("complete")),
                "turns": int(t.get("turns") or 0),
                "rows": int(t.get("rows") or 0),
                "score": fin.get("score") if fin else None,
                "rank": fin.get("rank") if fin else None,
                "result": fin.get("result") if fin else None,
                "last_hud": hud,
                "last_mirror": mir,
                "hud_diff": hud_diff,
                "misplays": int(t.get("misplays") or 0),
                "missed": int(t.get("missed") or 0),
            })

    return {
        "total": len(listing),
        "complete": complete,
        "with_final": with_final,
        "passed": passed,
        "resumes": resumes,
        "misplays": misplays,
        "missed_taps": missed_taps,
        "fidelity": {
            "compared": compared,
            "exact": exact,
            "within_1pct": within_1pct,
            "within_5pct": within_5pct,
            "median_abs_err": round(statistics.median(abs_errs)) if abs_errs else None,
            "median_rel_err": round(statistics.median(rel_errs), 4) if rel_errs else None,
        },
        "recent": recent,
    }


def summary(data_dir: Path, rules_dir: Path | None = None) -> dict:
    """Build the full read-only diagnostics payload for GET /api/lab/summary."""
    return {
        "master": _master_section(data_dir),
        "rules": _rules_section(rules_dir),
        "gbench": _gbench_section(data_dir, rules_dir),
        "traces": _traces_section(data_dir),
    }
