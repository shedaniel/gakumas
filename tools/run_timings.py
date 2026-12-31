#!/usr/bin/env python3
"""Analyze Active Game Time vs Raw IRL Time across completed live produce runs.

Reads `$GK_DATA/produce/runs/*.json` (and companion `*.jsonl` as fallback) in
read-only mode, chains resumed campaign segments via `campaign_sources` /
`campaign_parent` / `campaign_origin`, and computes:

- Active Game Time (`active_s` / `active_min`): sum of active controller
  execution durations (`updated_at - started_at`, bounded by step timestamps)
  across all chained segments of a campaign, excluding offline wall-clock pauses
  between resumed segments.
- Active-time breakdown (mutually exclusive, summing to `active_s`):
  - `battle`: lesson / exam battle sub-loop execution (`lesson_or_exam` -> next)
  - `think`: in-run solver / MC lookahead steps (`terminal`, `training`, `final_retry`)
  - `setup`: pre-produce lobby / scenario / setup wizard (including `terminal_setup`)
  - `wait`: loading / transition waits (`wait_kind` set)
  - `scene`: regular scene capture, OCR, and UI navigation steps
  - `mem`: post-result memory generation / finish tail
- `wait_detail_s` and `scene_detail_s` partition Wait and Scene using recorded
  transitions and decisions. These are step intervals, not isolated sleep or OCR times.
- Raw IRL Time (`irl_s` / `irl_min`): total wall-clock elapsed time from the
  first segment's start timestamp to the final segment's completion timestamp.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from statistics import median, quantiles
from typing import Any

DEFAULT_RUNS_DIR = "/media/gakumas/data/produce/runs"
DEFAULT_SERIES_SINCE = "20261221-180000"

SETUP_SCREENS = frozenset({"setup_wizard", "setup_modal", "lobby", "scenario_select"})


@dataclass
class RunTiming:
    run_number: int | None
    final_run_id: str
    origin_run_id: str
    local_date: str
    idol: str
    plan: str
    final_rank: str
    final_score: int
    segments: int
    active_s: float
    irl_s: float
    battle_s: float
    think_s: float
    setup_s: float
    wait_s: float
    scene_s: float
    mem_s: float
    terminal_setup_s: float
    status: str
    memory_generated: bool
    wait_detail_s: dict[str, float]
    scene_detail_s: dict[str, float]
    dialogue_waits_s: list[float]

    @property
    def active_min(self) -> float:
        return self.active_s / 60.0

    @property
    def irl_min(self) -> float:
        return self.irl_s / 60.0

    @property
    def active_pct(self) -> float:
        return (100.0 * self.active_s / self.irl_s) if self.irl_s > 0 else 0.0


def _read_jsonl_last_ts(jsonl_path: str) -> float | None:
    if not os.path.exists(jsonl_path):
        return None
    last_ts: float | None = None
    try:
        with open(jsonl_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = row.get("ts")
                if isinstance(ts, (int, float)):
                    last_ts = float(ts)
    except OSError:
        return None
    return last_ts


def _read_jsonl_history(jsonl_path: str) -> list[dict[str, Any]]:
    if not os.path.exists(jsonl_path):
        return []
    rows: list[dict[str, Any]] = []
    try:
        with open(jsonl_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


def load_runs(runs_dir: str) -> dict[str, dict[str, Any]]:
    runs: dict[str, dict[str, Any]] = {}
    pattern = os.path.join(runs_dir, "*.json")
    for path in sorted(glob.glob(pattern)):
        run_id = os.path.basename(path)[:-5]
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        jsonl_path = path + "l"
        if not data.get("history"):
            jsonl_rows = _read_jsonl_history(jsonl_path)
            if jsonl_rows:
                data["history"] = jsonl_rows
        jsonl_last_ts = _read_jsonl_last_ts(jsonl_path)
        if jsonl_last_ts is not None:
            upd = data.get("updated_at")
            if not isinstance(upd, (int, float)) or jsonl_last_ts > float(upd):
                data["updated_at"] = jsonl_last_ts
        runs[run_id] = data
    return runs


def _chain_segments(
    final_id: str,
    all_runs: dict[str, dict[str, Any]],
    children_by_parent: dict[str, list[str]],
) -> list[str]:
    """Collect all chained segment run_ids for a completed campaign."""
    seen: list[str] = []
    seen_set: set[str] = set()

    def add(rid: str | None) -> None:
        if rid and rid in all_runs and rid not in seen_set:
            seen_set.add(rid)
            seen.append(rid)

    def walk_ancestors(rid: str) -> None:
        stack = [rid]
        while stack:
            cur = stack.pop()
            if cur not in all_runs or cur in seen_set:
                continue
            add(cur)
            doc = all_runs[cur]
            for src in doc.get("campaign_sources") or []:
                if isinstance(src, str) and src in all_runs and src not in seen_set:
                    stack.append(src)
            for key in ("campaign_parent", "parent_run", "source_run", "resume_campaign"):
                parent = doc.get(key)
                if isinstance(parent, str) and parent in all_runs and parent not in seen_set:
                    stack.append(parent)

    walk_ancestors(final_id)

    # Also include any follow-up child segments chained after final_id (e.g. post-result memory).
    queue = [final_id]
    while queue:
        cur = queue.pop(0)
        for child in children_by_parent.get(cur, []):
            if child not in seen_set:
                add(child)
                queue.append(child)

    seen.sort(key=lambda r: (float(all_runs[r].get("started_at") or 0.0), r))
    return seen


def _segment_bounds(doc: dict[str, Any]) -> tuple[float | None, float | None]:
    history = doc.get("history") or []
    ts_values = [float(step["ts"]) for step in history if isinstance(step.get("ts"), (int, float))]
    st = doc.get("started_at")
    en = doc.get("updated_at")
    seg_start = float(st) if isinstance(st, (int, float)) else (ts_values[0] if ts_values else None)
    seg_end = float(en) if isinstance(en, (int, float)) else (ts_values[-1] if ts_values else None)
    if seg_start is not None and ts_values and ts_values[0] < seg_start:
        seg_start = ts_values[0]
    if seg_end is not None and ts_values and ts_values[-1] > seg_end:
        seg_end = ts_values[-1]
    return seg_start, seg_end


def _classify_step_interval(step: dict[str, Any]) -> str:
    scr = step.get("screen")
    if scr in SETUP_SCREENS:
        return "setup"
    if step.get("terminal") or step.get("training") or step.get("final_retry"):
        return "think"
    if step.get("wait_kind"):
        return "wait"
    return "scene"


def _scene_detail(step: dict[str, Any]) -> str:
    # Structured activity recommendations also use a dict as their action.
    recommendation = step.get("recommendation")
    action = recommendation.get("action") if isinstance(recommendation, dict) else None
    if isinstance(action, str) and action.startswith("wait_"):
        return action
    return step.get("screen") or step.get("event") or "unlabelled"


def _dialogue_skip(step: dict[str, Any]) -> bool:
    tap = step.get("planned_tap")
    return (step.get("screen") == "event_choice" and isinstance(tap, dict)
            and str(tap.get("reason")).startswith("skip dialogue"))


def analyze_runs(
    runs_dir: str,
    since: str | None = DEFAULT_SERIES_SINCE,
    include_all: bool = False,
) -> list[RunTiming]:
    all_runs = load_runs(runs_dir)

    children_by_parent: dict[str, list[str]] = {}
    superseded: set[str] = set()
    for rid, doc in all_runs.items():
        for key in ("campaign_parent", "parent_run", "source_run", "resume_campaign"):
            parent = doc.get(key)
            if isinstance(parent, str) and parent in all_runs:
                children_by_parent.setdefault(parent, []).append(rid)
        if doc.get("final_score") is not None:
            for src in doc.get("campaign_sources") or []:
                if isinstance(src, str):
                    superseded.add(src)
            parent = doc.get("campaign_parent")
            if isinstance(parent, str):
                superseded.add(parent)

    final_ids = [
        rid
        for rid, doc in sorted(all_runs.items())
        if doc.get("final_score") is not None
        and rid not in superseded
        and (include_all or since is None or rid >= since)
    ]

    results: list[RunTiming] = []
    for idx, fid in enumerate(final_ids, 1):
        chain = _chain_segments(fid, all_runs, children_by_parent)
        final_doc = all_runs[fid]
        buckets = {
            "active": 0.0,
            "battle": 0.0,
            "think": 0.0,
            "setup": 0.0,
            "mem": 0.0,
        }
        wait_detail: Counter[str] = Counter()
        scene_detail: Counter[str] = Counter()
        dialogue_waits: list[float] = []
        terminal_setup_s = 0.0
        first_start: float | None = None
        last_end: float | None = None

        for rid in chain:
            sd = all_runs[rid]
            tsetup = sd.get("terminal_setup")
            if isinstance(tsetup, dict) and isinstance(tsetup.get("elapsed_secs"), (int, float)):
                terminal_setup_s = max(terminal_setup_s, float(tsetup["elapsed_secs"]))

            seg_start, seg_end = _segment_bounds(sd)
            if seg_start is None or seg_end is None:
                continue
            if first_start is None or seg_start < first_start:
                first_start = seg_start
            if last_end is None or seg_end > last_end:
                last_end = seg_end

            seg_dur = max(0.0, seg_end - seg_start)
            buckets["active"] += seg_dur

            history = [step for step in sd.get("history") or [] if isinstance(step.get("ts"), (int, float))]
            if not history:
                scene_detail["no_history"] += seg_dur
                continue

            previous_ts = seg_start
            previous_screen = None
            after_skip = False
            for step in history:
                ts = max(previous_ts, min(seg_end, step["ts"]))
                dt = ts - previous_ts
                # A battle is logged at handoff. Other decisions are timestamped
                # after planning, so the arriving row owns the preceding interval.
                kind = "battle" if previous_screen == "lesson_or_exam" else _classify_step_interval(step)
                if kind == "wait" and after_skip:
                    dialogue_waits[-1] += dt
                elif kind == "wait":
                    wait_detail[step["wait_kind"]] += dt
                elif kind == "scene":
                    scene_detail[_scene_detail(step)] += dt
                else:
                    buckets[kind] += dt
                # Count consecutive wait rows only. Never charge the next solver
                # decision or an intervening battle to a dialogue tap.
                if _dialogue_skip(step):
                    dialogue_waits.append(0.0)
                    after_skip = True
                elif kind != "wait" or step.get("planned_tap"):
                    after_skip = False
                previous_ts = ts
                previous_screen = step.get("screen")

            dt_tail = max(0.0, seg_end - previous_ts)
            last_scr = history[-1].get("screen")
            if last_scr == "lesson_or_exam":
                buckets["battle"] += dt_tail
            elif rid == fid and (
                sd.get("final_score") is not None
                or last_scr == "result"
                or history[-1].get("memory_outcome")
            ):
                buckets["mem"] += dt_tail
            else:
                scene_detail["segment_tail"] += dt_tail

        irl_s = max(0.0, last_end - first_start) if (first_start is not None and last_end is not None) else 0.0
        local_date = (
            datetime.fromtimestamp(last_end).strftime("%Y-%m-%d")
            if last_end is not None
            else fid[:8]
        )
        origin_id = str(final_doc.get("campaign_origin") or chain[0])
        run_num = idx if (not include_all and since == DEFAULT_SERIES_SINCE) else None

        if dialogue_waits:
            wait_detail["skip_dialogue_wait"] = sum(dialogue_waits)
        results.append(
            RunTiming(
                run_number=run_num,
                final_run_id=fid,
                origin_run_id=origin_id,
                local_date=local_date,
                idol=str(final_doc.get("idol") or ""),
                plan=str(final_doc.get("plan") or final_doc.get("known_plan") or ""),
                final_rank=str(final_doc.get("final_rank") or "?"),
                final_score=int(final_doc.get("final_score") or 0),
                segments=len(chain),
                active_s=buckets["active"],
                irl_s=irl_s,
                battle_s=buckets["battle"],
                think_s=buckets["think"],
                setup_s=buckets["setup"],
                wait_s=sum(wait_detail.values()),
                scene_s=sum(scene_detail.values()),
                wait_detail_s=dict(wait_detail),
                scene_detail_s=dict(scene_detail),
                dialogue_waits_s=dialogue_waits,
                mem_s=buckets["mem"],
                terminal_setup_s=terminal_setup_s,
                status=str(final_doc.get("status") or ""),
                memory_generated=bool(final_doc.get("memory_generated")),
            )
        )

    return results


def format_hm(seconds: float) -> str:
    total_min = int(round(seconds / 60.0))
    hours, mins = divmod(total_min, 60)
    if hours > 0:
        return f"{hours}h {mins:02d}m"
    return f"{mins}m"


def format_seg_label(n: int) -> str:
    return "1 seg" if n == 1 else f"{n} segs"


def short_idol(idol: str) -> str:
    if "Agitato" in idol:
        return "Agitato"
    if "白線" in idol:
        return "白線"
    if "Rolling Riceball" in idol or "花海佑芽" in idol:
        return "佑芽(Riceball)"
    return idol or "?"


def render_table(rows: list[RunTiming], markdown: bool = False) -> str:
    headers = [
        "Run #",
        "Date",
        "Idol",
        "Grade / Eval",
        "Segs",
        "Active",
        "IRL",
        "Act%",
        "Battle",
        "Think",
        "Setup",
        "Wait",
        "Scene",
        "Mem",
    ]
    data_rows: list[list[str]] = []
    for r in rows:
        num = f"#{r.run_number}" if r.run_number is not None else r.final_run_id[:15]
        data_rows.append(
            [
                num,
                r.local_date,
                short_idol(r.idol),
                f"{r.final_rank} / {r.final_score:,}",
                format_seg_label(r.segments),
                f"{r.active_min:.1f}m",
                format_hm(r.irl_s),
                f"{r.active_pct:.0f}%",
                f"{r.battle_s / 60.0:.1f}m",
                f"{r.think_s / 60.0:.1f}m",
                f"{r.setup_s / 60.0:.1f}m",
                f"{r.wait_s / 60.0:.1f}m",
                f"{r.scene_s / 60.0:.1f}m",
                f"{r.mem_s / 60.0:.1f}m",
            ]
        )

    if markdown:
        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
        for row in data_rows:
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines)

    widths = [max(len(h), *(len(row[i]) for row in data_rows)) for i, h in enumerate(headers)] if data_rows else [len(h) for h in headers]
    right_cols = {4, 5, 6, 7, 8, 9, 10, 11, 12, 13}

    def fmt_row(vals: list[str]) -> str:
        parts = []
        for i, val in enumerate(vals):
            parts.append(val.rjust(widths[i]) if i in right_cols else val.ljust(widths[i]))
        return "  ".join(parts)

    lines = [fmt_row(headers), "  ".join("-" * w for w in widths)]
    for row in data_rows:
        lines.append(fmt_row(row))
    return "\n".join(lines)


def render_summary(rows: list[RunTiming]) -> str:
    if not rows:
        return "No completed runs found."
    n = len(rows)
    avg_act = sum(r.active_min for r in rows) / n
    avg_irl = sum(r.irl_min for r in rows) / n
    avg_segs = sum(r.segments for r in rows) / n
    min_act = min(rows, key=lambda r: r.active_s)
    max_act = max(rows, key=lambda r: r.active_s)
    min_irl = min(rows, key=lambda r: r.irl_s)
    max_irl = max(rows, key=lambda r: r.irl_s)
    single_seg = sum(1 for r in rows if r.segments == 1)

    lines = [
        f"Summary ({n} completed runs; {single_seg} single-seg, {n - single_seg} multi-seg, avg {avg_segs:.1f} segs):",
        f"  Active Game Time : avg {avg_act:.1f}m | min {min_act.active_min:.1f}m (#{min_act.run_number or min_act.final_run_id[:15]}) | max {max_act.active_min:.1f}m (#{max_act.run_number or max_act.final_run_id[:15]})",
        f"  Raw IRL Time     : avg {format_hm(avg_irl * 60)} ({avg_irl:.1f}m) | min {format_hm(min_irl.irl_s)} (#{min_irl.run_number or min_irl.final_run_id[:15]}) | max {format_hm(max_irl.irl_s)} (#{max_irl.run_number or max_irl.final_run_id[:15]})",
    ]
    for label, field in (("Wait", "wait_detail_s"), ("Scene", "scene_detail_s")):
        totals: Counter[str] = Counter()
        for row in rows:
            totals.update(getattr(row, field))
        lines.append(f"  {label} breakdown (all runs, minutes)")
        lines.extend(f"    {key:<32} {seconds / 60:7.2f}" for key, seconds in totals.most_common() if seconds)
    waits = [seconds for row in rows for seconds in row.dialogue_waits_s]
    if waits:
        p90 = quantiles(waits, n=10, method="inclusive")[-1] if len(waits) > 1 else waits[0]
        lines.append(f"  Dialogue skip waits (n={len(waits)}) median {median(waits):.2f}s, p90 {p90:.2f}s")
    if n >= 8:
        early = rows[:4]
        recent = rows[-4:]
        e_act = sum(r.active_min for r in early) / len(early)
        r_act = sum(r.active_min for r in recent) / len(recent)
        e_think = sum(r.think_s for r in early) / (60.0 * len(early))
        r_think = sum(r.think_s for r in recent) / (60.0 * len(recent))
        e_setup = sum(r.setup_s for r in early) / (60.0 * len(early))
        r_setup = sum(r.setup_s for r in recent) / (60.0 * len(recent))
        e_battle = sum(r.battle_s for r in early) / (60.0 * len(early))
        r_battle = sum(r.battle_s for r in recent) / (60.0 * len(recent))
        lines.append(
            f"  Trend (first 4 vs last 4): Active {e_act:.1f}m -> {r_act:.1f}m ({r_act - e_act:+.1f}m) | "
            f"Think {e_think:.1f}m -> {r_think:.1f}m | Setup {e_setup:.1f}m -> {r_setup:.1f}m | Battle {e_battle:.1f}m -> {r_battle:.1f}m"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze Active Game Time vs Raw IRL Time for live produce runs.")
    parser.add_argument("--runs-dir", default=DEFAULT_RUNS_DIR, help=f"Directory of produce run JSON/JSONL files (default: {DEFAULT_RUNS_DIR})")
    parser.add_argument("--since", default=DEFAULT_SERIES_SINCE, help=f"Minimum final run_id prefix (default: {DEFAULT_SERIES_SINCE} for Live Runs #1–#16)")
    parser.add_argument("--all", action="store_true", help="Include pre-series historical completed runs too")
    parser.add_argument("--reverse", action="store_true", help="Reverse-chronological order (newest first)")
    parser.add_argument("--markdown", action="store_true", help="Output GitHub-flavored Markdown table")
    parser.add_argument("--json", action="store_true", help="Output raw JSON array")
    args = parser.parse_args(argv)

    rows = analyze_runs(args.runs_dir, since=args.since, include_all=args.all)
    if args.reverse:
        rows = list(reversed(rows))

    if args.json:
        payload = [
            {
                **asdict(r),
                "active_min": round(r.active_min, 2),
                "irl_min": round(r.irl_min, 2),
                "active_pct": round(r.active_pct, 1),
            }
            for r in rows
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(render_table(rows, markdown=args.markdown))
    print()
    print(render_summary(rows if not args.reverse else list(reversed(rows))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
