"""Read-only aggregation of アイドルへの道 progress across all idols and stages 1–27, for the console's Road view.

Everything here reads `<data>/road/` (`scout/`, `stages/`, `deals/`, `traces/`, `memories/`, `memsets/`,
`current.json`) and optional master `road.json`, and never writes. No starlette import, so the logic is
testable without the gateway's deps; app.py wraps it.
"""
from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from gk.exam import master, memsets, traces
from gk.gateway import memweb

IDOLS: tuple[str, ...] = (
    "花海咲季", "月村手毬", "藤田ことね", "有村麻央", "葛城リーリヤ", "倉本千奈", "紫雲清夏", "篠澤広",
    "姫崎莉波", "花海佑芽", "秦谷美鈴", "十王星南", "雨夜燕", "氷渡香名江",
)
STAGES = 27
MAX_SCORE_STAGES = frozenset({24})
RECENT_TRACES_PER_STAGE = 10

_STAGE_FILE = re.compile(r"^(?P<idol>.+)-(?P<stage>\d+)\.json$")
_json_cache: dict[Path, tuple[tuple[int, int], object]] = {}


def _load_json(p: Path):
    """Cached JSON read keyed by (mtime_ns, size), returning None when missing or malformed."""
    try:
        st = p.stat()
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    hit = _json_cache.get(p)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    _json_cache[p] = (sig, data)
    return data


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def match_idol(name: str | None) -> str | None:
    """Resolve an idol name (including OCR variants such as 永渡香名江) to canonical IDOLS."""
    n = _norm(name or "")
    if not n:
        return None
    if n in IDOLS:
        return n
    best = max(IDOLS, key=lambda x: SequenceMatcher(None, x, n).ratio())
    return best if SequenceMatcher(None, best, n).ratio() >= 0.75 else n


def _int_or_none(v) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _rivals_targets(rivals: list | None) -> tuple[int | None, int | None]:
    """(rank1_target, rank3_target) from master rival dicts [{place, min, max}] or raw score lists."""
    if not rivals or not isinstance(rivals, list):
        return None, None
    if isinstance(rivals[0], dict):
        by_place = {r.get("place"): r for r in rivals if isinstance(r, dict)}
        r1 = _int_or_none((by_place.get(1) or {}).get("max"))
        r3 = _int_or_none((by_place.get(3) or {}).get("max"))
        return (r1 + 1 if r1 is not None else None), (r3 + 1 if r3 is not None else None)
    r1 = _int_or_none(rivals[0]) if len(rivals) >= 1 else None
    r3 = _int_or_none(rivals[2]) if len(rivals) >= 3 else None
    return (r1 + 1 if r1 is not None else None), (r3 + 1 if r3 is not None else None)


def _memory_index(road: Path) -> dict[str, dict]:
    """idol -> {count, scraped, plans, ranked_stages} from road/memories/*.json, road/memories.json and road/memsets/."""
    out: dict[str, dict] = {}
    for row in memweb.idols(road):
        idol = match_idol(row.get("idol") or row.get("file"))
        if not idol:
            continue
        plans = sorted({g["plan"] for g in (row.get("groups") or []) if g.get("plan")})
        out[idol] = {
            "count": int(row.get("memories") or 0),
            "scraped": row.get("scraped"),
            "file": row.get("file"),
            "plans": plans,
            "ranked_stages": list(row.get("ranked_stages") or []),
        }
    # Support optional flat road/memories.json summary if present and idol not already populated.
    flat = _load_json(road / "memories.json")
    if isinstance(flat, dict):
        for raw_idol, val in flat.items():
            idol = match_idol(raw_idol)
            if not idol or idol in out:
                continue
            if isinstance(val, list):
                out[idol] = {"count": len(val), "scraped": None, "file": None, "plans": [], "ranked_stages": []}
            elif isinstance(val, dict):
                mems = val.get("memories")
                cnt = len(mems) if isinstance(mems, list) else _int_or_none(mems) or 0
                out[idol] = {"count": cnt, "scraped": val.get("scraped"), "file": None, "plans": [], "ranked_stages": []}
    # Merge ranked_stages for any idol that has memsets even without a memory catalogue file.
    for raw_idol, by_stage in memweb._ranked_files(road).items():
        idol = match_idol(raw_idol)
        if not idol:
            continue
        entry = out.setdefault(idol, {"count": 0, "scraped": None, "file": None, "plans": [], "ranked_stages": []})
        entry["ranked_stages"] = sorted(set(entry["ranked_stages"]) | set(by_stage.keys()))
    return out


def _scout_index(road: Path) -> tuple[float | None, dict[str, dict]]:
    """(read_ts, idol -> {cleared, stars, locked, schedule, recommended, scout_stage})."""
    scout_dir = road / "scout"
    list_data = _load_json(scout_dir / "list.json")
    read_ts = list_data.get("read") if isinstance(list_data, dict) else None
    out: dict[str, dict] = {}
    if isinstance(list_data, dict) and isinstance(list_data.get("idols"), dict):
        for raw_name, card in list_data["idols"].items():
            idol = match_idol(raw_name)
            if not idol or not isinstance(card, dict):
                continue
            out[idol] = {
                "cleared": _int_or_none(card.get("cleared")),
                "stars": _int_or_none(card.get("stars")),
                "locked": bool(card.get("locked")),
                "schedule": None,
                "recommended": None,
                "scout_stage": None,
            }
    if scout_dir.is_dir():
        for p in sorted(scout_dir.glob("*.json")):
            if p.name == "list.json":
                continue
            data = _load_json(p)
            if not isinstance(data, dict):
                continue
            idol = match_idol(data.get("idol") or p.stem)
            if not idol:
                continue
            entry = out.setdefault(idol, {
                "cleared": None, "stars": None, "locked": False,
                "schedule": None, "recommended": None, "scout_stage": None,
            })
            prog = data.get("progress") if isinstance(data.get("progress"), dict) else {}
            if entry["cleared"] is None:
                entry["cleared"] = _int_or_none(prog.get("cleared"))
            if entry["stars"] is None:
                entry["stars"] = _int_or_none(prog.get("stars"))
            ref = data.get("reference") if isinstance(data.get("reference"), dict) else {}
            if ref.get("schedule"):
                entry["schedule"] = ref["schedule"]
            setup = data.get("setup") if isinstance(data.get("setup"), dict) else {}
            if setup.get("recommended"):
                entry["recommended"] = setup["recommended"]
            entry["scout_stage"] = _int_or_none(data.get("stage"))
    return read_ts, out


def _stages_index(road: Path) -> dict[tuple[str, int], dict]:
    """(idol, stage) -> stage config dict from road/stages/*.json."""
    d = road / "stages"
    out: dict[tuple[str, int], dict] = {}
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.json")):
        m = _STAGE_FILE.match(p.name)
        if not m:
            continue
        data = _load_json(p)
        if not isinstance(data, dict):
            continue
        idol = match_idol(data.get("idol") or m["idol"])
        stage = _int_or_none(data.get("stage")) or int(m["stage"])
        if idol and 1 <= stage <= STAGES:
            out[(idol, stage)] = data
    return out


def _deals_index(road: Path) -> tuple[dict[tuple[str, int], dict], int]:
    """((idol, stage) -> parsed deal file, total deal file count) from road/deals/*.json."""
    d = road / "deals"
    out: dict[tuple[str, int], dict] = {}
    if not d.is_dir():
        return out, 0
    files = 0
    for p in sorted(d.glob("*.json")):
        m = _STAGE_FILE.match(p.name)
        if not m:
            continue
        data = _load_json(p)
        if not isinstance(data, dict):
            continue
        idol = match_idol(data.get("idol") or m["idol"])
        stage = _int_or_none(data.get("stage")) or int(m["stage"])
        if idol and 1 <= stage <= STAGES:
            out[(idol, stage)] = data
            files += 1
    return out, files


def _summarize_deal(deal_file: dict) -> tuple[dict, list[dict]]:
    """Build compact deal summary for a stage plus the raw try dicts for score/rank aggregation."""
    deals_map = deal_file.get("deals") if isinstance(deal_file.get("deals"), dict) else {}
    records: list[dict] = []
    all_tries: list[dict] = []
    total_tries = 0
    best_score: int | None = None
    best_rank: int | None = None
    for key, rec in deals_map.items():
        if not isinstance(rec, dict):
            continue
        tries = [t for t in (rec.get("tries") or []) if isinstance(t, dict)]
        all_tries.extend(tries)
        total_tries += len(tries)
        deck = rec.get("deck") if isinstance(rec.get("deck"), list) else []
        order = rec.get("order") if isinstance(rec.get("order"), list) else []
        order_known = sum(1 for x in order if x is not None)
        rec_best_score: int | None = None
        rec_best_rank: int | None = None
        rec_best_result: str | None = None
        latest_trace: str | None = None
        latest_t = -1.0
        for tr in tries:
            sc = _int_or_none(tr.get("score"))
            rk = _int_or_none(tr.get("rank"))
            res = tr.get("result")
            if sc is not None and (rec_best_score is None or sc > rec_best_score):
                rec_best_score = sc
            if rk is not None and (rec_best_rank is None or rk < rec_best_rank):
                rec_best_rank = rk
            if res == "合格":
                rec_best_result = "合格"
            elif rec_best_result is None and isinstance(res, str):
                rec_best_result = res
            tt = float(tr.get("t") or 0)
            if tt >= latest_t and tr.get("trace"):
                latest_t = tt
                latest_trace = str(tr["trace"])
        if rec_best_score is not None and (best_score is None or rec_best_score > best_score):
            best_score = rec_best_score
        if rec_best_rank is not None and (best_rank is None or rec_best_rank < best_rank):
            best_rank = rec_best_rank
        records.append({
            "key": key,
            "memset": rec.get("memset"),
            "tries": len(tries),
            "order_known": order_known,
            "deck_size": len(deck),
            "best_score": rec_best_score,
            "best_rank": rec_best_rank,
            "best_result": rec_best_result,
            "latest_trace": latest_trace,
        })
    records.sort(key=lambda r: (-(r["best_score"] or -1), -r["tries"], r["key"]))
    return {
        "count": len(records),
        "tries": total_tries,
        "best_score": best_score,
        "best_rank": best_rank,
        "records": records,
    }, all_tries


def _idol_schedule(idol: str, stages_map: dict[tuple[str, int], dict], scout_info: dict, mem_info: dict) -> str | None:
    """Most common master schedule key for `idol`, falling back to scout or memory plan family."""
    counts: dict[str, int] = {}
    for (i, _st), cfg in stages_map.items():
        if i != idol:
            continue
        ref = cfg.get("reference") or cfg.get("master") or {}
        if isinstance(ref, dict) and ref.get("schedule"):
            k = str(ref["schedule"])
            counts[k] = counts.get(k, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    if scout_info.get("schedule"):
        return str(scout_info["schedule"])
    rec = scout_info.get("recommended")
    if rec and rec in memsets.PLAN_FAMILY:
        return f"{memsets.PLAN_FAMILY[rec]}-0001"
    for p in mem_info.get("plans") or ():
        if p in memsets.PLAN_FAMILY:
            return f"{memsets.PLAN_FAMILY[p]}-0001"
    return None


def overview(road: Path, master_road: dict | None = None) -> dict:
    """Aggregate アイドルへの道 status across all idols and stages 1–27."""
    scout_read, scout_map = _scout_index(road)
    mem_map = _memory_index(road)
    stages_map = _stages_index(road)
    deals_map, deal_files_count = _deals_index(road)
    trace_list = traces.listing(road / "traces")
    current = _load_json(road / "current.json")
    if not isinstance(current, dict):
        current = None

    # Index traces by idol and by (idol, stage) — listing() is already newest-first.
    traces_by_idol: dict[str, list[dict]] = {}
    traces_by_cell: dict[tuple[str, int], list[dict]] = {}
    for tr in trace_list:
        idol = match_idol(tr.get("idol"))
        if not idol:
            continue
        traces_by_idol.setdefault(idol, []).append(tr)
        st = _int_or_none(tr.get("stage"))
        if st is not None and 1 <= st <= STAGES:
            traces_by_cell.setdefault((idol, st), []).append(tr)

    # Canonical idol order first, then any extra idols present in data.
    idol_order = list(IDOLS)
    extras = sorted(
        (set(scout_map) | set(mem_map) | {i for i, _ in stages_map} | {i for i, _ in deals_map} | set(traces_by_idol))
        - set(idol_order)
    )
    idol_order.extend(extras)

    idols_out: list[dict] = []
    total_unlocked = 0
    total_stars = 0

    for idol in idol_order:
        sc = scout_map.get(idol) or {}
        mm = mem_map.get(idol) or {}
        ranked_set = set(mm.get("ranked_stages") or ())
        idol_traces = traces_by_idol.get(idol) or []
        idol_sched = _idol_schedule(idol, stages_map, sc, mm)
        scout_cleared = sc.get("cleared")
        locked = bool(sc.get("locked", False))
        stars = sc.get("stars")
        if not locked:
            total_unlocked += 1
        if stars is not None:
            total_stars += stars

        max_passed_stage: int | None = None
        cells: list[dict] = []

        for st in range(1, STAGES + 1):
            cfg = stages_map.get((idol, st))
            cell_traces = traces_by_cell.get((idol, st)) or []
            deal_file = deals_map.get((idol, st))
            deal_summary, deal_tries = _summarize_deal(deal_file) if deal_file else (None, [])

            # Schedule and rival targets for this stage.
            stage_ref = (cfg.get("reference") if isinstance(cfg, dict) else None) or {}
            stage_sched = stage_ref.get("schedule") if isinstance(stage_ref, dict) else None
            sched_key = str(stage_sched or idol_sched) if (stage_sched or idol_sched) else None

            target_r1: int | None = None
            target_r3: int | None = None
            if master_road and sched_key:
                mr = master.rivals(master_road, idol, sched_key, st)
                target_r1, target_r3 = _rivals_targets(mr)
            if target_r1 is None and isinstance(stage_ref, dict):
                r1, r3 = _rivals_targets(stage_ref.get("rivals"))
                target_r1 = r1 if r1 is not None else _int_or_none(stage_ref.get("target"))
                if target_r3 is None:
                    target_r3 = r3
            if target_r1 is None and isinstance(cfg, dict):
                target_r1 = _int_or_none(cfg.get("target"))
                seen = cfg.get("rivals_seen")
                if isinstance(seen, list) and seen:
                    last_seen = seen[-1] if isinstance(seen[-1], dict) else {}
                    r1, r3 = _rivals_targets(last_seen.get("rivals"))
                    if target_r1 is None:
                        target_r1 = r1
                    if target_r3 is None:
                        target_r3 = r3

            # Score, rank, pass status, tries count across traces and deals (deduplicated by trace name).
            best_score: int | None = None
            best_rank: int | None = None
            passed = False
            pass_rank = _int_or_none(cfg.get("pass_rank")) if isinstance(cfg, dict) else None
            effective_pass_rank = pass_rank if pass_rank is not None else 3

            seen_traces: set[str] = set()
            recent_traces: list[dict] = []
            for idx, tr in enumerate(cell_traces):
                tname = str(tr.get("name") or "")
                if tname:
                    seen_traces.add(tname)
                fin = tr.get("final") if isinstance(tr.get("final"), dict) else None
                fscore = _int_or_none(fin.get("score")) if fin else None
                frank = _int_or_none(fin.get("rank")) if fin else None
                fres = fin.get("result") if fin else None
                if fin and target_r1 is None and fin.get("rivals"):
                    r1, r3 = _rivals_targets(fin.get("rivals"))
                    target_r1 = target_r1 or r1
                    target_r3 = target_r3 or r3
                if fscore is not None and (best_score is None or fscore > best_score):
                    best_score = fscore
                if frank is not None and (best_rank is None or frank < best_rank):
                    best_rank = frank
                if fres == "合格" or (frank is not None and frank <= effective_pass_rank):
                    passed = True
                if idx < RECENT_TRACES_PER_STAGE:
                    recent_traces.append({
                        "name": tname,
                        "started": tr.get("started") or 0,
                        "score": fscore,
                        "rank": frank,
                        "result": fres,
                        "complete": bool(tr.get("complete")),
                        "turns": tr.get("turns") or 0,
                        "rows": tr.get("rows") or 0,
                        "memset": tr.get("memset"),
                        "last_hud": _int_or_none(tr.get("last_hud")),
                        "last_mirror": _int_or_none(tr.get("last_mirror")),
                    })

            extra_deal_tries = 0
            for dt in deal_tries:
                tname = str(dt.get("trace") or "")
                if not tname or tname not in seen_traces:
                    extra_deal_tries += 1
                sc_val = _int_or_none(dt.get("score"))
                rk_val = _int_or_none(dt.get("rank"))
                res_val = dt.get("result")
                if sc_val is not None and (best_score is None or sc_val > best_score):
                    best_score = sc_val
                if rk_val is not None and (best_rank is None or rk_val < best_rank):
                    best_rank = rk_val
                if res_val == "合格" or (rk_val is not None and rk_val <= effective_pass_rank):
                    passed = True

            tries = len(cell_traces) + extra_deal_tries
            is_cleared = passed or (scout_cleared is not None and st <= scout_cleared)
            if passed:
                max_passed_stage = st

            if best_rank == 1:
                pass_status = "rank1"
            elif passed:
                pass_status = "pass"
            elif is_cleared:
                pass_status = "cleared"
            elif tries > 0:
                pass_status = "fail"
            else:
                pass_status = "unplayed"

            turns_cnt = len(cfg.get("turns") or []) if isinstance(cfg, dict) and cfg.get("turns") else None
            mults = cfg.get("mults") if isinstance(cfg, dict) and isinstance(cfg.get("mults"), dict) else None

            cells.append({
                "stage": st,
                "max_score": st in MAX_SCORE_STAGES,
                "cleared": is_cleared,
                "pass_status": pass_status,
                "best_score": best_score,
                "best_rank": best_rank,
                "target_rank1": target_r1,
                "target_rank3": target_r3,
                "pass_rank": pass_rank,
                "tries": tries,
                "has_stage_config": cfg is not None,
                "has_ranking": st in ranked_set,
                "turns": turns_cnt,
                "mults": mults,
                "latest_trace": cell_traces[0]["name"] if cell_traces else (
                    deal_summary["records"][0]["latest_trace"] if deal_summary and deal_summary["records"] else None
                ),
                "recent_traces": recent_traces,
                "deals": deal_summary,
            })

        best_stage_candidates = [x for x in (scout_cleared, max_passed_stage) if x is not None]
        best_stage = max(best_stage_candidates) if best_stage_candidates else None

        idols_out.append({
            "idol": idol,
            "locked": locked,
            "cleared": best_stage,
            "scout_cleared": scout_cleared,
            "best_stage": best_stage,
            "stars": stars,
            "max_stars": STAGES * 3,
            "schedule": idol_sched,
            "recommended": sc.get("recommended"),
            "memory_count": int(mm.get("count") or 0),
            "memory_file": mm.get("file"),
            "memory_scraped": mm.get("scraped"),
            "ranked_stages": sorted(ranked_set),
            "traces_count": len(idol_traces),
            "latest_trace": idol_traces[0]["name"] if idol_traces else None,
            "stages": cells,
        })

    return {
        "stages": STAGES,
        "max_score_stages": sorted(MAX_SCORE_STAGES),
        "scout_read": scout_read,
        "current": current,
        "master_commit": (master_road or {}).get("commit"),
        "totals": {
            "idols": len(idols_out),
            "unlocked": total_unlocked,
            "stars": total_stars,
            "max_stars": len(idols_out) * STAGES * 3,
            "traces": len(trace_list),
            "deals": deal_files_count,
        },
        "idols": idols_out,
    }
