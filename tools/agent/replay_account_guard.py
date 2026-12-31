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


def evidence(path: Path):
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Produce archive containing runs/ and evidence/")
    parser.add_argument("--max-denials", type=int)
    args = parser.parse_args()
    result = replay(args.root)
    if not result["runs"]:
        parser.error("no run logs found")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(args.max_denials is not None and result["denied"] > args.max_denials)


if __name__ == "__main__":
    sys.exit(main())
