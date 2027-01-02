"""Replay archived Produce planned taps through AccountGuard, without dispatching input."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import account_guard, slot20
from gk.agent.scene import El, View


def rows(path: Path):
    with path.open("rb", buffering=1024 * 1024) as stream:
        for line in stream:
            # Checkpoints dominate archive size. Only the phase bit is needed.
            # Decode uncommon layouts normally, including ambiguous nested matches.
            if (b'"event":"checkpoint"' in line[:64] and b'"post_produce":false' in line
                    and line.count(b'"post_produce"') == 1):
                yield {"event": "checkpoint", "snapshot": {"post_produce": False}}
            elif line.strip():
                yield json.loads(line)


def evidence(path: Path, inputs: list | None = None):
    scenes = {}
    decisions = defaultdict(list)
    post_produce = False
    if path.exists():
        for row in rows(path):
            event = row.get("event")
            if event == "scene":
                scene = row["scene"]
                ts = scene.get("ts")
                if ts is not None:
                    # A timestamp reused for different frames is not an exact join.
                    if ts in scenes and scenes[ts] != scene:
                        scenes[ts] = None
                    else:
                        scenes[ts] = scene
            elif event == "checkpoint":
                post_produce = row["snapshot"].get("post_produce", False)
            elif event == "input" and inputs is not None:
                inputs.append(row)
            elif event == "decision":
                decisions[row.get("step"), row.get("screen")].append((row, post_produce))
    return scenes, decisions


def replay(root: Path) -> dict:
    groups = {}
    unscored = Counter()
    classes = Counter()
    allowed = runs = 0
    for path in sorted((root / "runs").glob("*.jsonl")):
        runs += 1
        log = list(rows(path))
        taps = Counter((r.get("step"), r.get("screen")) for r in log if r.get("planned_tap"))
        if not taps:
            continue
        scenes, decisions = evidence(root / "evidence" / path.stem / "events.jsonl")
        state = SimpleNamespace(history=[], prior_history=[], post_produce=False)
        for row in log:
            state.history.append(row)
            tap = row.get("planned_tap")
            if not tap:
                continue
            step, screen = key = row.get("step"), row.get("screen")
            matches = decisions.get(key, [])
            if step is None or not screen or not matches:
                unscored["missing_decision"] += 1
                continue
            if taps[key] != 1 or len(matches) != 1:
                unscored["ambiguous_join"] += 1
                continue
            (report, state.post_produce), = matches
            scene = scenes.get(report.get("scene_ts"))
            if scene is None:
                unscored["no_exact_scene"] += 1
                continue
            if not isinstance(tap, dict) or not isinstance(tap.get("label"), str) or not tap.get("point"):
                unscored["missing_target"] += 1
                continue
            view = slot20.sanitize_challenge_badge_view(View.parse(scene))
            cap = account_guard.capability_for(report, state)
            lease = account_guard.lease_for(state, screen)
            # Only the label is carried by El. Rust must bind it to real geometry in view.
            el = El("button", (0, 0, 0, 0), tap["label"])
            decision = account_guard.authorize(view, el, tap["point"], tap.get("drag_to"), cap, lease)
            if decision["allowed"]:
                allowed += 1
                continue
            deny, reason = decision["deny"], decision["reason"]
            classes[deny] += 1
            action = account_guard.action_for(report)
            group = groups.setdefault((deny, screen, action, reason), dict(
                deny=deny, screen=screen, action=action, reason=reason, count=0,
                example=dict(run=path.stem, step=step, scene_ts=scene["ts"], label=el.text,
                             point=tap["point"], capability=cap, lease=lease)))
            group["count"] += 1
    checked = allowed + classes.total()
    return dict(runs=runs, taps=checked + unscored.total(), checked=checked, allowed=allowed,
                denied=classes.total(), deny_classes=classes, unscored=unscored.total(),
                unscored_reasons=unscored, groups=sorted(groups.values(), key=lambda g: -g["count"]))


def shadow_checks(root: Path, run: str, include_allowed: bool) -> list[dict]:
    """Join one saved audit to actual inputs, including internal memory taps."""
    files = [f for f in (root / "runs").glob("*.json") if f.stem.startswith(run)]
    if len(files) != 1:
        raise ValueError(f"expected one snapshot for {run}, found {len(files)}")
    path, = files
    log = [row for row in rows(path.with_suffix(".jsonl")) if row.get("step") is not None]
    steps = Counter(row["step"] for row in log)
    intervals = {r["step"]: (r, log[i + 1]["ts"] if i + 1 < len(log) else float("inf"))
                 for i, r in enumerate(log)}
    inputs = []
    scenes, decisions = evidence(root / "evidence" / path.stem / "events.jsonl", inputs)
    joined = {}
    results = []
    for audit in json.loads(path.read_text()).get("guard_audit", []):
        check = audit.get("account_guard", {})
        if check.get("mode") != "shadow" or not isinstance(check.get("allowed"), bool):
            continue
        if check["allowed"] and not include_allowed:
            continue
        label = audit["label"]
        entry = dict(run=path.stem, ts=audit["ts"], phase=check["lease"], deny=check["deny"],
                     reason=check["reason"], capability_requested=check["capability"],
                     tap_reason=audit.get("reason"), label=label)
        results.append(entry)
        event = next((e for e in inputs if e["sent_at"] >= audit["ts"]), None)
        if not event or steps[event.get("step")] != 1 or event.get("seq") is None:
            entry["unscored"] = "missing_or_reused_input"
            continue
        if previous := joined.get(event["seq"]):
            previous.pop("replay_deny", None)
            previous["unscored"] = entry["unscored"] = "missing_or_reused_input"
            continue
        joined[event["seq"]] = entry
        target = event.get("target") or {}
        row, end = intervals[event["step"]]
        if (not row["ts"] <= audit["ts"] <= event["sent_at"] < end
                or target.get("text", label) != label):
            entry["unscored"] = "ambiguous_input"
            continue
        action = account_guard.action_for(row)
        plan = row.get("planned_tap") or {}
        entry.update(step=row["step"], screen=row["screen"], action=action, target=target,
                     planned_tap=plan, input_seq=event["seq"])
        cap, lease = check["capability"], check["lease"]
        if action == "auto_memory_finish":
            # The outer plan is unrelated to each internal tap. Reconstruct
            # only controls whose actual input recorded an exact scene and box.
            scene = scenes.get(event.get("scene_ts"))
            if not scene or not target.get("box") or label == "生成":
                entry["unscored"] = "missing_internal_target"
                continue
            view = View.parse(scene)
            el = El(target["kind"], tuple(target["box"]), label)
            point, drag = el.centre, None
            if label == "自動撮影":
                from gk.agent.memory_finish import find_photo_cells

                points = [pt for badge, pt in find_photo_cells(view)
                          if badge.text == label and badge.box == el.box]
                if len(points) != 1:
                    entry["unscored"] = "ambiguous_photo"
                    continue
                point, = points
        else:
            matches = decisions[row["step"], row["screen"]]
            scene = scenes.get(matches[0][0].get("scene_ts")) if len(matches) == 1 else None
            if not scene or plan.get("label") != label or not plan.get("point"):
                entry["unscored"] = "missing_exact_plan_or_scene"
                continue
            report, post_produce = matches[0]
            hist = [r for r in log if r["step"] < row["step"]]
            state = SimpleNamespace(history=hist, prior_history=[], post_produce=post_produce)
            cap = account_guard.capability_for(report, state)
            lease = account_guard.lease_for(state, row["screen"])
            if (lease == "none" and row["screen"] in ("unknown", "setup_modal")
                    and not any(r.get("screen") not in ("unknown", "setup_modal") for r in hist)):
                lease = check["lease"]
            view = slot20.sanitize_challenge_badge_view(View.parse(scene))
            el = El("button", (0, 0, 0, 0), label)
            point, drag = plan["point"], plan.get("drag_to")
        decision = account_guard.authorize(view, el, point, drag, cap, lease)
        entry.update(scene_ts=view.ts, point=point, replay_capability=cap, replay_lease=lease,
                     replay_deny=decision["deny"])
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Produce archive containing runs/ and evidence/")
    parser.add_argument("--max-denials", type=int)
    parser.add_argument("--shadow-run", action="append", help="audit recorded denials by unique run prefix")
    parser.add_argument("--include-allowed", action="store_true",
                        help="also replay recorded shadow approvals to identify new denials")
    args = parser.parse_args()
    if args.include_allowed and not args.shadow_run:
        parser.error("--include-allowed requires --shadow-run")
    if args.shadow_run:
        try:
            entries = [entry for run in args.shadow_run for entry in shadow_checks(args.root, run, args.include_allowed)]
        except ValueError as exc:
            parser.error(str(exc))
        denied = sum(bool(entry.get("replay_deny")) for entry in entries)
        unscored = Counter(entry["unscored"] for entry in entries if "unscored" in entry)
        print(json.dumps(dict(recorded=len(entries), recorded_denials=sum(bool(e["deny"]) for e in entries),
                              checked=len(entries) - unscored.total(),
                              denied=denied, unscored=unscored, entries=entries), ensure_ascii=False, indent=2))
        return int(args.max_denials is not None and denied > args.max_denials)
    result = replay(args.root)
    if not result["runs"]:
        parser.error("no run logs found")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(args.max_denials is not None and result["denied"] > args.max_denials)


if __name__ == "__main__":
    sys.exit(main())
